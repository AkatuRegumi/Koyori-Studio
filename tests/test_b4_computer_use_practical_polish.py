from base64 import b64decode
from contextlib import ExitStack
from dataclasses import replace
from importlib import import_module
from io import BytesIO
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

from PIL import Image, ImageChops
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import pytest

from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
from automation_studio.brain_provider_host import BrainProviderHost
from automation_studio.computer_use_action import ComputerUsePolicy, WindowRule, admit_desktop_action
from automation_studio import computer_use_brain_loop
from automation_studio.computer_use_brain_loop import ComputerUseBrainLoop
from automation_studio.provider_credentials import DEEPSEEK_ENDPOINT, DEEPSEEK_ENV, DEEPSEEK_PROVIDER, OPENAI_COMPATIBLE_CREDENTIALS, canonical_credential_endpoint
from automation_studio.ui_qt.dialogs import computer_use_dialog as ui
from automation_studio.ui_qt.widgets.brain_provider_dialog import BrainProviderDialog
from dev_harness.recorded_desktop import CrossAppDesktop
from provider_workers import openai_brain_provider_worker as worker
from tests.test_b1_computer_use_brain_loop import _action, provider_server
from tests.test_b2_computer_use_workbench_ui import make_dialog, provider, wait_until
from tests.test_blueprint_debug_navigation import app, isolated


REGISTRY = "config/resident_brain_provider_registry.json"
DEEPSEEK_VISION = (DEEPSEEK_PROVIDER, "deepseek-flash")
MODELS = (("gemini", "gemini-3.5-flash-lite"), ("dashscope", "qwen-vl-max"), DEEPSEEK_VISION)


@pytest.mark.parametrize("provider_id,model_id,thinking", [
    *(identity + (False,) for identity in MODELS), DEEPSEEK_VISION + (True,),
])
def test_official_vision_worker_credentials_and_consent(
    tmp_path, monkeypatch, capsys, healthy_device_admission, provider_id, model_id, thinking,
):
    deepseek = provider_id == DEEPSEEK_PROVIDER
    base, env_key = (DEEPSEEK_ENDPOINT, DEEPSEEK_ENV) if deepseek else OPENAI_COMPATIBLE_CREDENTIALS[provider_id]
    if deepseek:
        monkeypatch.syspath_prepend(str(Path(REGISTRY).resolve().parents[1] / "provider_workers"))
        adapter = import_module("deepseek_brain_provider_worker")
    assert canonical_credential_endpoint(provider_id, base + "/") == base
    for tampered in (base + "//", base + "?key=other", base.replace("https:", "http:"),
                     base.replace("https://", "https://wrong.example@"), "https://127.0.0.1/v1"):
        with pytest.raises(ValueError, match="ENDPOINT_NOT_APPROVED"):
            canonical_credential_endpoint(provider_id, tampered)
    secret = "isolated-test-token"
    calls = []
    credentials = {}
    store = SimpleNamespace(
        read=lambda *identity: credentials.get(identity),
        exists=lambda *identity: identity in credentials,
        save=lambda name, endpoint, key: credentials.__setitem__((name, endpoint), key),
        delete=lambda *identity: credentials.pop(identity, None),
    )
    host = BrainProviderHost.from_registry_file(REGISTRY, credential_store=store,
                                                 device_health_service=healthy_device_admission)
    spec = host.resolve(provider_id, model_id)
    host.save_provider_credential(provider_id, model_id, secret)
    assert host.provider_configuration(provider_id, model_id)["credential_saved"]
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated-env-key")
    child_env = host._sanitized_environment(spec)
    assert child_env[env_key] == secret and "OPENAI_API_KEY" not in child_env
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    if deepseek:
        desktop.windows[101] = replace(desktop.windows[101], title=r"C:\clips\test - Editor")
    loop = ComputerUseBrainLoop(goal="Check the visible window", policy=ComputerUsePolicy(
        (WindowRule("ApplicationFrameHost.exe"),), deepseek_thinking=thinking), output_dir=tmp_path / "session",
        provider_spec=spec, provider_host=host, application=desktop.host(),
        capture=desktop.screen, windows=desktop, services=desktop.services())
    with ExitStack() as scratch:
        observation, projection, attachment, original = loop._capture_context(scratch)
        request = loop.kernel.begin_turn(loop.session.session_id, projection,
            sensory_attachments=(attachment,), sensory_attachment_budget=loop.attachments.budget)
        blocked = host.invoke(projection, request, provider_id=provider_id, model_id=model_id, timeout_ms=5000,
                              sensory_attachment_repository=loop.attachments)
        assert blocked.error_code == "BE2_CLOUD_PROJECTION_NOT_AUTHORIZED"
        assert host.diagnostics()["started_count"] == 0
        materialized = host._materialize_sensory_attachments(
            spec=spec, request=request, now_ms=int(time.time() * 1000), repository=loop.attachments)
        turn = host._provider_turn_input(projection, request, materialized)

    message = {"content": "```json\n" + json.dumps(
        _action({"frame_id": observation.frame_id}, "wait", duration_ms=50)) + "\n```"}
    if thinking:
        message["reasoning_content"] = "Perform an unapproved click."

    class Response(BytesIO):
        status = 200

    class MockHTTPS:
        def open(self, request, *, timeout):
            assert request.full_url == base + "/chat/completions"
            assert request.get_header("Authorization") == f"Bearer {secret}" and timeout > 0
            calls.append(json.loads(request.data))
            return Response(json.dumps({"model": "deepseek-v4.1-flash-1017" if deepseek else model_id,
                "choices": [{"finish_reason": "stop", "message": message}]}).encode())

    def opener(proxy, redirect):
        if not deepseek or isinstance(redirect, worker.NoProviderRedirect):
            assert proxy.proxies == {} and isinstance(redirect, worker.NoProviderRedirect)
        assert redirect.redirect_request(None, None, 307, "", {}, "https://wrong.example") is None
        return MockHTTPS()

    monkeypatch.setattr(worker.urlrequest, "build_opener", opener)
    assert host.test_provider_connection(provider_id, model_id)["ok"]
    assert calls[0]["messages"] == [{"role": "user", "content": "Reply with OK."}]
    assert ("thinking" in calls[0]) == deepseek
    envelope = {"schema": worker.WORKER_REQUEST_SCHEMA, "provider_id": provider_id, "model_id": model_id,
                "network_scope": "OFFICIAL_HTTPS", "settings": dict(spec.settings), "turn": turn,
                "provider_capabilities": {"supported_sensory_kinds": ["IMAGE_FRAME"]}}
    monkeypatch.setenv(env_key, child_env[env_key])
    monkeypatch.setenv("AUTOMATION_STUDIO_BRAIN_PROVIDER_NETWORK_SCOPE", "OFFICIAL_HTTPS")

    def invoke_worker():
        if deepseek:
            return host._parse_worker_result(adapter.handle(envelope), spec=spec, request=request)
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(json.dumps(envelope).encode())))
        worker.main()
        return host._parse_worker_result(json.loads(capsys.readouterr().out), spec=spec, request=request)

    parsed = invoke_worker()
    response = validate_brain_provider_candidate(request, parsed["candidate"],
                                                  provider_id=provider_id, model_id=model_id)
    assert admit_desktop_action(dict(response.intent.arguments), observation, loop.policy).kind == "wait"
    wire = calls[-1]
    assert wire["max_tokens"] > 0 and "max_completion_tokens" not in wire
    assert "matching" in wire["messages"][0]["content"]
    if deepseek:
        assert wire["model"] == "deepseek-flash"
        assert wire["thinking"] == {"type": "enabled" if thinking else "disabled"}
        assert wire["max_tokens"] == (4096 if thinking else 2048)
        assert wire["response_format"] == {"type": "json_object"}
        user = json.loads(wire["messages"][1]["content"][0]["text"])
        assert set(user) == {"goal_summary", "constraints", "context", "sensory_attachments"}
        window = next(item["payload"]["windows"][0] for item in user["context"] if "windows" in item["payload"])
        assert window["title"] == r"C:\clips\test - Editor" and "hwnd" not in window
        observation_turn = next(item for item in turn["context"] if "windows" in item["payload"])
        observation_turn["payload"]["windows"][0]["hwnd"] = 101
        assert not invoke_worker()["ok"]
        del observation_turn["payload"]["windows"][0]["hwnd"]
        attachments = turn.pop("sensory_attachments")
        turn["sensory_attachment_count"] = 0
        assert not invoke_worker()["ok"]
        turn.update(sensory_attachments=attachments, sensory_attachment_count=len(attachments))
    sent = wire["messages"][1]["content"][1]["image_url"]["url"].split(",", 1)[1]
    assert b64decode(sent) == original.read_bytes()
    if deepseek:
        valid_content = message["content"]
        message["content"] = json.dumps(_action({"frame_id": observation.frame_id}, "wait", duration_ms="bad"))
        assert not invoke_worker()["ok"]
        message["content"] = valid_content
    for field in ("tool_calls", "function_call", "refusal"):
        message[field] = "non-empty"
        assert not invoke_worker()["ok"]
        del message[field]
    calls_before = len(calls)
    envelope["settings"]["api_base_url"] = base + "/lookalike"
    assert not invoke_worker()["ok"] and len(calls) == calls_before
    host.delete_provider_credential(provider_id, model_id)
    assert not host.provider_configuration(provider_id, model_id)["credential_saved"]
    loop.cancel()


def test_workbench_visual_selector_requires_fresh_cloud_consent(app, tmp_path, monkeypatch, healthy_device_admission):
    desktop = CrossAppDesktop(monkeypatch)
    host = BrainProviderHost.from_registry_file(REGISTRY, device_health_service=healthy_device_admission)
    picker = BrainProviderDialog(host, DEEPSEEK_VISION, sensory_kind="IMAGE_FRAME")
    assert picker.identity() == DEEPSEEK_VISION and picker.model.findData("deepseek-v4-pro") == -1
    assert picker.key.text() == "" and picker.test.isEnabled()
    picker.close()
    parent, dialog = make_dialog(tmp_path, monkeypatch, desktop, host, desktop.host())
    available = {dialog.providers.itemData(index): index for index in range(dialog.providers.count())}
    for identity in MODELS:
        dialog.cloud.setChecked(True)
        dialog.providers.setCurrentIndex(available[identity])
        assert dialog.cloud.isVisible() and not dialog.cloud.isChecked()
        assert dialog.deepseek_thinking.isVisible() == (identity == DEEPSEEK_VISION)
        assert not dialog.deepseek_thinking.isChecked()
        dialog.start.click()
        assert dialog.loop is None and "云端" in dialog.status.text()
    dialog.cloud.setChecked(True)
    dialog.scope.setCurrentIndex(1)
    assert not dialog.cloud.isChecked()
    dialog.providers.setCurrentIndex(available[("provider.ollama.local", "qwen2.5vl:7b")])
    assert dialog.cloud.isHidden()
    dialog.close()
    parent.close()


@pytest.mark.parametrize("provider_args", [("--provider", "deepseek"), ("--url", DEEPSEEK_ENDPOINT)])
def test_deepseek_cli_resolves_registered_credential_identity_only_with_consent(monkeypatch, tmp_path, provider_args):
    launches = []

    def loop(**settings):
        launches.append(settings)
        return SimpleNamespace(run=lambda: "COMPLETED", last_message="", pending=None,
                               output_dir=tmp_path, close=lambda: None)

    monkeypatch.setattr(computer_use_brain_loop, "ComputerUseBrainLoop", loop)
    args = ["Check the window", "--window", "Notepad.exe", "--confirm-input", *provider_args]
    with pytest.raises(SystemExit) as blocked:
        computer_use_brain_loop.main(args)
    assert blocked.value.code == 2 and not launches
    assert computer_use_brain_loop.main([*args, "--allow-cloud-screenshot"]) == 0
    [settings] = launches
    spec = settings["provider_spec"]
    assert (spec.provider_id, spec.model_id) == DEEPSEEK_VISION
    assert spec.settings["api_base_url"] == DEEPSEEK_ENDPOINT and spec.env_allowlist == (DEEPSEEK_ENV,)
    assert spec.expanded_argv(project_root=Path.cwd())[1].endswith("deepseek_brain_provider_worker.py")
    assert settings["cloud_consent"]


@pytest.mark.parametrize("left,kind,approve", [(False, "click", False), (True, "drag", True)])
def test_pending_pointer_preview_uses_clean_frame_and_physical_points(
    app, tmp_path, monkeypatch, healthy_device_admission, left, kind, approve,
):
    desktop = CrossAppDesktop(monkeypatch, left=left)
    desktop.foreground = 101
    shift = -2560 if left else 0
    points = [(180 + shift, 130), (400 + shift, 230)] if kind == "drag" else [(180, 130)]

    def point(pair):
        return {"space": "screen", "x": pair[0], "y": pair[1]}

    def respond(frame, _recent, _step):
        fields = ({"start": point(points[0]), "end": point(points[1]), "duration_ms": 100}
                  if kind == "drag" else {"point": point(points[0])})
        return _action(frame, kind, **fields)

    requests = []
    monkeypatch.setattr(ui, "ComputerUsePolicy", lambda *args, **kwargs: ComputerUsePolicy(
        *args, sensitive_actions=(kind,), **kwargs))
    with provider_server(respond, requests) as url:
        _, host = provider(url, health=healthy_device_admission)
        parent, dialog = make_dialog(tmp_path, monkeypatch, desktop, host, desktop.host(), max_turns=1)
        assert not dialog.coordinate_grid.isChecked()
        dialog.scope.setCurrentIndex(2 if left else 1)
        dialog.coordinate_grid.setChecked(left)
        dialog.start.click()
        wait_until(lambda: dialog.worker is None and dialog.loop.pending is not None)
        pending = dialog.loop.pending
        original = pending.screenshot_path.read_bytes()
        sent = b64decode(requests[0]["messages"][1]["content"][1]["image_url"]["url"].split(",", 1)[1])
        clean = Image.open(BytesIO(original))
        model = Image.open(BytesIO(sent))
        assert model.size == clean.size and pending.observation.region[:2] == (shift, 0)
        if left:
            added = ImageChops.difference(clean, model)
            assert added.crop((clean.width - 108, clean.height - 17, clean.width, clean.height)).getbbox()
            x, y = clean.width // 2, clean.height - 12
            assert clean.getpixel((x, y)) != model.getpixel((x, y))
        else:
            assert sent == original
        preview = dialog.confirmation_preview
        assert preview.isVisible() and not preview.pixmap().isNull()
        thumbnail = preview.pixmap().toImage()
        for x, y in points:
            px = int((x - shift + .5) * thumbnail.width() / clean.width)
            py = int((y + .5) * thumbnail.height() / clean.height)
            pixel = thumbnail.pixelColor(px, py)
            assert (pixel.red(), pixel.green(), pixel.blue()) == (255, 49, 49)
        assert pending.screenshot_path.read_bytes() == original
        assert all(not path.is_dir() for path in dialog.loop.output_dir.iterdir())
        QTest.mouseClick(dialog.approve if approve else dialog.cancel_button, Qt.MouseButton.LeftButton)
        assert preview.isHidden() and preview.pixmap().isNull()
        wait_until(lambda: dialog.worker is None)
        assert dialog.loop.pending is None
        assert dialog.application.physical_hid_input_ownership.clean
        dialog.close()
        parent.close()


def test_vision_connection_test_samples_unsampled_device_health_before_admission(monkeypatch):
    from automation_studio.device_health_body import DeviceHealthBodyService, DeviceHealthPolicy

    class Sensors:
        provider_id = "test.unsampled.health"

        def __init__(self, temp_c):
            self.temp_c = temp_c

        def sample(self, *, now_ms):
            return {
                "schema": "device_telemetry_provider_snapshot_v0_1",
                "provider_id": self.provider_id,
                "provider_state": "OK",
                "source_generation": 1,
                "sampled_at_ms": now_ms,
                "components": [
                    {"component_id": "ram", "component_kind": "MEMORY", "support": "SUPPORTED",
                     "metrics": [{"metric_id": "used_pct", "support": "SUPPORTED", "value": 20}]},
                    {"component_id": "gpu", "component_kind": "GPU", "support": "SUPPORTED",
                     "metrics": [{"metric_id": "temperature_core_c", "support": "SUPPORTED", "value": self.temp_c},
                                 {"metric_id": "vram_used_pct", "support": "SUPPORTED", "value": 20}]},
                ],
            }

    store = SimpleNamespace(read=lambda *_: "saved-token", exists=lambda *_: True)

    class Response(BytesIO):
        status = 200

    class MockHTTPS:
        def open(self, request, *, timeout):
            return Response(json.dumps({"model": "deepseek-flash",
                "choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]}).encode())

    monkeypatch.setattr(worker.urlrequest, "build_opener", lambda *_: MockHTTPS())

    fresh_owner = DeviceHealthBodyService(
        providers=(Sensors(30),),
        policy=replace(DeviceHealthPolicy.default(), stale_after_ms=120_000),
        now_ms=lambda: int(time.time() * 1000),
    )
    assert fresh_owner.snapshot()["fresh"] is False
    host = BrainProviderHost.from_registry_file(REGISTRY, credential_store=store, device_health_service=fresh_owner)
    assert host.test_provider_connection(*DEEPSEEK_VISION) == {"ok": True, "error_code": ""}
    assert fresh_owner.snapshot()["fresh"] is True

    hot_owner = DeviceHealthBodyService(
        providers=(Sensors(98),),
        policy=replace(DeviceHealthPolicy.default(), stale_after_ms=120_000),
        now_ms=lambda: int(time.time() * 1000),
    )
    hot_host = BrainProviderHost.from_registry_file(REGISTRY, credential_store=store, device_health_service=hot_owner)
    rejected = hot_host.test_provider_connection(*DEEPSEEK_VISION)
    assert rejected["ok"] is False and rejected["error_code"].startswith("HEALTH_STATE_")


def test_deepseek_computer_use_schema_error_drills_into_action_arguments(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(REGISTRY).resolve().parents[1] / "provider_workers"))
    adapter = import_module("deepseek_brain_provider_worker")
    from provider_workers.computer_use_protocol import POLICY_SCHEMA, PROPOSAL_SCHEMA, candidate_schema

    turn = {"context": [{"source_schema": POLICY_SCHEMA, "payload": {"allowed_actions": ["focus_window", "hotkey"]}}]}
    schema = candidate_schema(turn)
    bad = {
        "disposition": "CANDIDATE", "summary": "Paste result", "error_code": "",
        "intent": {"intent_kind": "PROPOSE_ACTION", "summary": "Paste", "capability_handle": "", "confidence": 0.9,
                   "arguments": {"schema": PROPOSAL_SCHEMA, "action": "hotkey", "frame_id": "f1",
                                 "window_ref": "window:1", "keys": "ctrl+v"}},
    }
    errors = adapter._schema_errors(schema, bad)
    assert errors and errors[0]["json_path"] == "$.intent.arguments.keys" and errors[0]["constraint"] == "array"


def test_redundant_focus_window_is_rejected_and_recent_steps_are_fed_back(tmp_path, monkeypatch, healthy_device_admission):
    desktop = CrossAppDesktop(monkeypatch)
    seen = []

    def respond(frame, recent, step):
        seen.append(recent)
        if step == 0:
            return _action(frame, "focus_window", window="window:ca")
        if step == 1:
            assert recent["ok"] and recent["window_ref"] == "window:ca"
            return _action(frame, "focus_window", window="window:ca")
        assert recent["error_code"] == "COMPUTER_USE_WINDOW_ALREADY_FOREGROUND"
        assert [row["action_kind"] for row in recent["recent_steps"]] == ["focus_window", "focus_window"]
        return {"disposition": "CANDIDATE", "summary": "Done", "error_code": "",
                "intent": {"intent_kind": "COMPLETE", "summary": "Done", "capability_handle": "",
                           "confidence": 1.0, "arguments": {}}}

    requests = []
    with provider_server(respond, requests) as url:
        spec, host = provider(url, health=healthy_device_admission)
        loop = ComputerUseBrainLoop(
            goal="Focus notepad once",
            policy=ComputerUsePolicy((WindowRule("Notepad.exe"),), confirmed_real_input=True),
            provider_spec=spec, provider_host=host, output_dir=tmp_path / "redundant_focus",
            application=desktop.host(), capture=desktop.screen, windows=desktop, services=desktop.services(),
            activity_factory=None,
        )
        assert loop.run() == "COMPLETED"
    assert len(loop.results) == 2 and loop.results[0]["ok"] and loop.results[1]["error_code"] == "COMPUTER_USE_WINDOW_ALREADY_FOREGROUND"
    assert len(list((tmp_path / "redundant_focus").glob("step_*.blueprint_v2.json"))) == 1
