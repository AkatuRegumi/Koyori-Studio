from dataclasses import replace
from threading import Event, Thread
import time

import pytest
from PySide6.QtWidgets import QDialog

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.brain_provider_host import BrainProviderHost, BrainProviderSpec
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest, CanonicalApplicationRunService,
)
from automation_studio.computer_use_action import ComputerUsePolicy, ComputerUseRejection, WindowRule
from automation_studio.computer_use_brain_loop import ComputerUseBrainLoop
from automation_studio.device_health_body import DeviceHealthBodyService
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.provider_credentials import OPENAI_ENDPOINT, WindowsProviderCredentialStore, canonical_credential_endpoint
from automation_studio.ui_qt.dialogs import computer_use_dialog as ui
from dev_harness.recorded_desktop import CrossAppDesktop, RecordedActivityBackend
from tests.test_b1_computer_use_brain_loop import _action, _intent, provider_server
from tests.test_b2_computer_use_workbench_ui import provider
from tests.test_blueprint_debug_navigation import app, isolated, shell


def make_loop(tmp_path, desktop, host, spec, *, goal="Verified desktop exercise", **kwargs):
    policy = ComputerUsePolicy((WindowRule("ApplicationFrameHost.exe"), WindowRule("Notepad.exe")),
                               confirmed_real_input=True)
    arguments = dict(policy=policy, application=desktop.host(), capture=desktop.screen,
                     windows=desktop, services=desktop.services())
    return ComputerUseBrainLoop(goal=goal, output_dir=tmp_path / "session",
                               provider_host=host, provider_spec=spec, **(arguments | kwargs))


def test_workbench_uses_health_credential_store_and_existing_provider_dialog(shell, monkeypatch):
    from automation_studio.ui_qt import main_window

    desktop = CrossAppDesktop(monkeypatch)
    monkeypatch.setattr(main_window, "get_canonical_application_run_service", desktop.host)
    monkeypatch.setattr(ui, "WindowService", lambda: desktop)
    monkeypatch.setattr(ui, "ScreenMssHeadlessCaptureProvider", lambda: desktop.screen)
    shell.open_computer_use_dialog()
    dialog = shell._computer_use_dialog
    host = dialog.provider_host
    assert isinstance(dialog.device_health_service, DeviceHealthBodyService)
    assert host._device_health_service is dialog.device_health_service
    assert isinstance(host._credential_store, WindowsProviderCredentialStore)
    monkeypatch.setattr(host._credential_store, "exists", lambda *args: True)

    def inspect(dialog):
        assert dialog.host is host
        assert ("openai", "gpt-4.1-mini") in {(row["provider_id"], row["model_id"]) for row in dialog.identities}
        assert all("IMAGE_FRAME" in row["supported_sensory_kinds"] for row in dialog.identities)
        dialog.provider.setCurrentText("openai")
        assert dialog.key.text() == ""
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ui.BrainProviderDialog, "exec", inspect)
    dialog.provider_settings.click()
    assert dialog.providers.currentData() == ("openai", "gpt-4.1-mini")
    dialog.hide()


def test_official_openai_credentials_exact_worker_and_endpoint(monkeypatch):
    class Store:
        def __init__(self):
            self.values = {}

        def exists(self, provider_id, endpoint):
            return (provider_id, endpoint) in self.values

        def read(self, provider_id, endpoint):
            return self.values.get((provider_id, endpoint))

        def save(self, provider_id, endpoint, secret):
            self.values[(provider_id, endpoint)] = secret

        def delete(self, provider_id, endpoint):
            self.values.pop((provider_id, endpoint), None)

    assert canonical_credential_endpoint("openai", OPENAI_ENDPOINT + "/") == OPENAI_ENDPOINT
    with pytest.raises(ValueError, match="ENDPOINT_NOT_APPROVED"):
        canonical_credential_endpoint("openai", "https://api.openai.com.evil.example/v1")
    spec = BrainProviderSpec.from_dict({"provider_id": "openai", "model_id": "example",
        "worker_argv": ["{python}", "{project_root}/provider_workers/openai_brain_provider_worker.py"],
        "network_scope": "OFFICIAL_HTTPS", "env_allowlist": ["OPENAI_API_KEY"],
        "settings": {"api_base_url": OPENAI_ENDPOINT}})
    host = BrainProviderHost((spec,), credential_store=Store())
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    host.save_provider_credential("openai", "example", "isolated-secret")
    config = host.provider_configuration("openai", "example")
    assert config["credential_saved"] and "isolated-secret" not in repr(config)
    assert host._sanitized_environment(spec)["OPENAI_API_KEY"] == "isolated-secret"
    forged = replace(spec, worker_argv=("{python}", "{project_root}/provider_workers/deepseek_brain_provider_worker.py"))
    with pytest.raises(ValueError, match="WORKER_NOT_APPROVED"):
        BrainProviderHost((forged,), credential_store=Store())._sanitized_environment(forged)
    host.delete_provider_credential("openai", "example")
    assert "OPENAI_API_KEY" not in host._sanitized_environment(spec)


@pytest.mark.parametrize("response", ["slow", "question", "approval"])
def test_thinking_takeover_cancels_worker_and_closes_before_interaction(tmp_path, monkeypatch, healthy_device_admission, response):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    backends = []
    requests = []
    entered, unblock = Event(), Event()

    def activity(**kwargs):
        backend = RecordedActivityBackend()
        backends.append(backend)
        return Player1PhysicalActivityService(backend=backend, quiet_period_ms=0, **kwargs)

    def respond(frame, _recent, _step):
        entered.set()
        if response == "question":
            return _intent("ASK_USER", {"question": "继续吗？"})
        if response == "approval":
            return _action(frame, "hotkey", keys=["alt", "f4"])
        unblock.wait(8)
        return _action(frame, "key_sequence", keys=["esc"])

    with provider_server(respond, requests) as url:
        spec, host = provider(url, health=healthy_device_admission)
        loop = make_loop(tmp_path, desktop, host, spec, activity_factory=activity)
        if response == "slow":
            thread = Thread(target=loop.run)
            thread.start()
            try:
                assert entered.wait(8) and host.active_worker_count() == 1
                backends[-1].emit_physical("mouse")
                thread.join(4)
                assert not thread.is_alive()
                assert loop.session.status == "CANCELLED"
            finally:
                unblock.set()
                thread.join(8)
        else:
            assert loop.run() == "PAUSED"
            assert backends[-1].closed
            backends[-1].emit_physical("mouse")
            assert loop.session.status == "PAUSED"
            assert loop.pending or loop.interaction.snapshot()["pending_user_query"]
            loop.cancel()
        assert len(requests) == 1 and not loop.results and host.active_worker_count() == 0
        assert all(backend.closed for backend in backends)


def test_approved_application_launch_requires_exact_one_time_confirmation(tmp_path, monkeypatch, healthy_device_admission):
    from automation_studio.canonical_post_p_services import _window_environment

    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    notepad = desktop.windows.pop(202)
    launches = []
    requests = []

    def prepare(request, _profile):
        launches.append(request["target"]["application_id"])
        desktop.windows[202] = notepad
        environment = _window_environment(desktop)
        environment["windows"] = [item for item in environment["windows"] if item["hwnd"] == 202]
        return environment

    application = CanonicalApplicationRunService(approved_application_ids=("windows_notepad",), operator_armed=True,
        prepare_environment=prepare, player1_physical_activity_factory=lambda **kwargs:
            Player1PhysicalActivityService(backend=desktop.activity, quiet_period_ms=0, **kwargs))

    def respond(frame, recent, step):
        if step == 0:
            return _action(frame, "launch_application", application_id="unknown")
        if step == 1:
            assert recent["error_code"] == "APPROVED_APPLICATION_ID_NOT_ALLOWLISTED"
            return _action(frame, "launch_application", application_id="windows_notepad")
        assert recent["ok"] and any(w["window_ref"] == "window:ca" and w["eligible"] for w in frame["windows"])
        return _intent("COMPLETE")

    with provider_server(respond, requests) as url:
        spec, host = provider(url, health=healthy_device_admission)
        policy = ComputerUsePolicy((WindowRule("ApplicationFrameHost.exe"),), confirmed_real_input=True,
                                   approved_application_ids=("windows_notepad",))
        loop = make_loop(tmp_path, desktop, host, spec, application=application, policy=policy)
        assert loop.run() == "PAUSED" and not launches
        assert not list(loop.output_dir.glob("*.blueprint_v2.json"))
        with pytest.raises(ComputerUseRejection, match="CONFIRMATION_NOT_CURRENT"):
            loop.confirm("forged")
        assert not launches
        digest = loop.pending.digest
        loop.confirm(digest)
        assert launches == ["windows_notepad"], loop.results
        assert ("activate", 202) in desktop.events
        path = next(loop.output_dir.glob("*.blueprint_v2.json"))
        assert not guard_blueprint_file(path).issues
        with pytest.raises(ComputerUseRejection, match="CONFIRMATION_NOT_CURRENT"):
            loop.confirm(digest)
        assert loop.run() == "COMPLETED" and not loop.can_export()
    unapproved = application.run(CanonicalApplicationRunRequest(path, execution_mode=APPLICATION_MODE_LIVE_AUTO,
        operator_confirmed_real_input=True), services=desktop.services())
    assert not unapproved.receipt.ok and launches == ["windows_notepad"]


@pytest.mark.parametrize("application_id,hwnd,expected", [
    ("windows_calculator", 101, "ms-calculator:"),
    ("windows_notepad", 202, r"C:\Windows\System32\notepad.exe"),
])
def test_windows_host_issues_only_fixed_applications(monkeypatch, application_id, hwnd, expected):
    from automation_studio import approved_target_preparation as owner

    desktop = CrossAppDesktop(monkeypatch)
    target = desktop.windows.pop(hwnd)
    calls = []

    def start(value):
        calls.append(value)
        desktop.windows[hwnd] = target

    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    monkeypatch.setattr(owner.os, "startfile", start)
    monkeypatch.setattr("automation_studio.services.window_service.WindowService", lambda: desktop)
    request = {"target": {"application_id": application_id}}
    assert [item["hwnd"] for item in owner.prepare_windows_computer_use_application(request, {})["windows"]] == [hwnd]
    assert calls == [expected]
    owner.prepare_windows_computer_use_application(request, {})
    with pytest.raises(ValueError, match="NOT_ALLOWLISTED"):
        owner.prepare_windows_computer_use_application({"target": {"application_id": "cmd.exe"}}, {})
    assert calls == [expected]


def test_export_verified_multi_app_replays_without_provider_and_opens_in_workbench(shell, tmp_path, monkeypatch, healthy_device_admission):
    desktop = CrossAppDesktop(monkeypatch)
    requests = []

    def respond(frame, _recent, step):
        actions = [
            ("focus_window", {"window": "window:65"}),
            ("click", {"point": {"space": "screen", "x": 9000, "y": 80}}),
            ("click", {"point": {"space": "screen", "x": 300, "y": 190}}),
            ("key_sequence", {"keys": ["esc", "6", "*", "7", "enter"]}),
            ("ocr_read", {"region": None, "expected_text": "42"}),
            ("focus_window", {"window": "window:ca"}),
            ("type_text", {"text": "验收结果 42"}),
            ("ocr_read", {"region": None, "expected_text": "验收结果 42"}),
            ("wait", {"duration_ms": 10}),
        ]
        if step < len(actions):
            kind, params = actions[step]
            return _action(frame, kind, **params)
        return _intent("COMPLETE")

    with provider_server(respond, requests) as url:
        spec, host = provider(url, health=healthy_device_admission)
        loop = make_loop(tmp_path, desktop, host, spec)
        assert loop.run() == "COMPLETED", loop.results
    assert loop.can_export() and not loop.results[1]["ok"]
    monkeypatch.setattr(host, "invoke", lambda *args, **kwargs: pytest.fail("replay must not invoke Brain"))
    monkeypatch.setattr(ui, "WindowService", lambda: desktop)
    monkeypatch.setattr(ui, "ScreenMssHeadlessCaptureProvider", lambda: desktop.screen)
    dialog = ui.ComputerUseDialog(shell, application=loop.application, provider_host=host)
    dialog.loop = loop
    dialog.render_session()
    assert dialog.export.isEnabled()
    dialog.export.click()
    path = loop.output_dir / "verified_replay.blueprint_v2.json"
    assert shell.document_manager.find_by_path(path) is not None
    assert not guard_blueprint_file(path).issues
    payload = load_blueprint_v2(path)
    assert len([r for r in payload.resources if r.resource_type == "supervised_desktop_io_policy"]) == 1
    assert all("expected_identity" not in n.params["value"]["target"] for n in payload.nodes if n.id.endswith("_goal"))
    assert all(n.params.get("value", {}).get("x") != 9000 for n in payload.nodes if "_point_" in n.id)

    desktop.foreground = None
    desktop.calc = desktop.note = ""
    desktop.events.clear()
    window = desktop.windows[101]
    shift = 30
    desktop.windows[101] = replace(window,
        rect=replace(window.rect, left=window.rect.left + shift, right=window.rect.right + shift),
        client_rect=replace(window.client_rect, left=window.client_rect.left + shift, right=window.client_rect.right + shift))
    outcome = desktop.run(loop.application, path)
    assert outcome.receipt.ok and outcome.receipt.unique_runner, (
        outcome.receipt.error, outcome.result.logs[-35:] if outcome.result else outcome.service_diagnostics,
    )
    assert desktop.calc == "42" and desktop.note == "验收结果 42"
    assert [(item["text"], item["matched"]) for node_id, item in outcome.result.recognition_results.items()
            if node_id in {"step_004_ocr", "step_007_ocr"}] == [("42", True), ("验收结果 42", True)]
    assert ("move", 330, 190) in desktop.events
    assert loop.application.physical_hid_input_ownership.clean and not outcome.second_runner
    assert [receipt["hwnd"] for receipt in outcome.result.target_consumption_receipts if "foreground_activation" in receipt] == [101, 202] or [
        event for event in desktop.events if event[0] == "activate"] == [("activate", 101), ("activate", 202)]
