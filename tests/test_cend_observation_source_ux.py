"""Main-window source UX → real local control/resource/compiler/config Owner.

Two isolated toy window identities; no Windows capture or GPU acceptance.
"""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import threading

import pytest

from automation_studio import gameplay_io_profiles as profiles
from automation_studio import resident_local_control as control
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_application_host import ResidentApplicationHost
from test_conversation_capture_provenance import canonical_product, preview
from test_conversation_explicit_observation import confirmed_body

ROOT = Path(__file__).resolve().parents[1]


def service(tmp_path):
    return profiles.GameplayIOProfileService(project_root=tmp_path, template_root=ROOT, node_registry=default_registry())


@contextmanager
def configured_product(tmp_path, index, monkeypatch, *, observer_registry=None):
    # Dependency-only test seam; actual SDK/Windows readiness is separate.
    monkeypatch.setattr(profiles, "_capture_dependency_readiness", lambda provider: {
        "status": "READY", "reason": "ISOLATED_DEPENDENCIES_NOT_WINDOWS_PROOF"})
    with canonical_product(tmp_path, index, observer_registry=observer_registry) as (bundle, env, pixels):
        activation, state, server, client, authority, windows, captures, visual, http = bundle
        owner = ResidentApplicationHost(application_service=SimpleNamespace(application_safety_snapshot=lambda: {}), environment_context=env,
            window_target_authority=authority, journal_path=tmp_path / "journal.json",
            unresolved_work_path=tmp_path / "unresolved.json")
        server._host.configure_environment_observation = owner.configure_environment_observation
        server._host.environment_snapshot = owner.environment_snapshot
        server._host.window_target_snapshot = owner.window_target_snapshot
        server._gameplay_io_profile_service = service(tmp_path)
        controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "control")
        operations = []
        def request(op, payload=None, **kwargs):
            operations.append((op, deepcopy(payload or {})))
            response = client.request(op, payload or {})
            if not response["ok"]:
                raise RuntimeError(str(response))
            return response["result"]
        monkeypatch.setattr(controller, "_request_result", request)
        yield bundle, env, owner, controller, operations


@pytest.mark.parametrize("provider,kind", [
    ("wgc_window", "window_client"), ("mss_window_client", "window_client"),
    ("mss_virtual_desktop", "virtual_desktop"), ("native_dxgi_gpu_surface", "virtual_desktop"),
])
def test_registered_templates_author_compile_and_readback_without_starting_capture(tmp_path, provider, kind):
    from automation_studio.resident_environment_context import ResidentEnvironmentContext
    result = service(tmp_path).author_observation_profile(provider_id=provider, source_kind=kind)
    assert result["standard_validation_ok"] and result["standard_compile_preview_ok"]
    assert not result["capture_authority"]
    env = ResidentEnvironmentContext(session_factory=lambda *a: pytest.fail("configuration started Capture"))
    try:
        env.configure(mode="ON_DEMAND", source_blueprint_path=result["blueprint_path"])
        policy = env.observation_capture_policy()
        assert policy["provider_id"] == provider and policy["source_kind"] == kind
        assert policy["coordinate_space"] == ("window_client" if kind == "window_client" else "screen")
        assert policy["fallback_policy"] == "none" and not env.snapshot().active_observation_session_id
        assert service(tmp_path).author_observation_profile(provider_id=provider, source_kind=kind)["blueprint_path"] == result["blueprint_path"]
    finally:
        env.close()


def test_generated_asset_user_edits_are_not_overwritten(tmp_path):
    svc = service(tmp_path)
    path = Path(svc.author_observation_profile(provider_id="wgc_window")["blueprint_path"])
    project = load_blueprint_v2(path)
    project.name = "user edited source"
    save_blueprint_v2(project, path)
    before = path.read_bytes()
    with pytest.raises(profiles.GameplayIOProfileError, match="EXISTING_ASSET_CHANGED"):
        svc.author_observation_profile(provider_id="wgc_window")
    assert path.read_bytes() == before


def test_wgc_dependency_readiness_checks_exact_hwnd_without_creating_provider(monkeypatch):
    from automation_studio.wgc_window_capture import WgcWindowCaptureProvider
    monkeypatch.setattr(profiles.sys, "platform", "win32")
    def constructor(window_hwnd=None):
        pytest.fail("readiness constructed Capture")
    monkeypatch.setattr(WgcWindowCaptureProvider, "_load_module", staticmethod(lambda: SimpleNamespace(WindowsCapture=constructor)))
    assert profiles._capture_dependency_readiness("wgc_window")["status"] == "READY"
    def old(window_name=None): pass
    monkeypatch.setattr(WgcWindowCaptureProvider, "_load_module", staticmethod(lambda: SimpleNamespace(WindowsCapture=old)))
    assert profiles._capture_dependency_readiness("wgc_window")["reason"] == "WGC_EXACT_HWND_SDK_REQUIRED"
    def missing(): raise ImportError("private path must not escape into catalog")
    monkeypatch.setattr(WgcWindowCaptureProvider, "_load_module", staticmethod(missing))
    assert profiles._capture_dependency_readiness("wgc_window") == {
        "status": "UNAVAILABLE", "reason": "WGC_DEPENDENCY_UNAVAILABLE:ImportError"}


@pytest.mark.parametrize("index", [0, 1])
def test_shared_configuration_is_exclusive_while_stop_read_controls_remain_separate(tmp_path, monkeypatch, index):
    with configured_product(tmp_path, index, monkeypatch) as (bundle, env, owner, controller, ops):
        activation, state, server, client, authority, windows, captures, visual, http = bundle
        status = controller.observation_source_status(force_refresh=True)
        authored = service(tmp_path).author_observation_profile(provider_id="mss_window_client")
        entered, release = threading.Event(), threading.Event()
        original = env._configure
        def configure(**kw):
            entered.set()
            assert release.wait(5)
            return original(**kw)
        monkeypatch.setattr(env, "_configure", configure)
        result = []
        def request():
            result.append(client.request(control.CONTROL_CONFIGURE_OBSERVATION, {
                "mode": "ON_DEMAND", "source_blueprint_path": authored["blueprint_path"],
                "expected_configuration_revision": status["configuration_revision"], "require_idle": True,
                "expected_window_lease": status["window_target"]["runtime_lease"]}))
        thread = threading.Thread(target=request)
        before = activation._sessions._file("local_owner").path.read_bytes()
        thread.start()
        try:
            assert entered.wait(5)
            # Another entry cannot materialize capture or overwrite the source mid-apply.
            blocked = preview(client, state)
            assert not blocked["ok"] and blocked["reason"] == "OBSERVATION_CONFIGURATION_BUSY"
            assert client.request(control.CONTROL_ENVIRONMENT_SNAPSHOT, {})["ok"]
            with pytest.raises(RuntimeError, match="CONFIGURATION_BUSY"):
                env.configure(mode="DISABLED")
        finally:
            release.set(); thread.join(6)
        assert not thread.is_alive() and result[0]["ok"]
        assert preview(client, state)["ok"]
        assert not captures and not http.requests
        assert activation._sessions._file("local_owner").path.read_bytes() == before


@pytest.mark.parametrize("index", [0, 1])
def test_main_adapter_applies_same_owner_readback_and_invalidates_old_preview_even_a_b_a(tmp_path, monkeypatch, index):
    with configured_product(tmp_path, index, monkeypatch) as (bundle, env, owner, controller, ops):
        activation, state, server, client, authority, windows, captures, visual, http = bundle
        before = activation._sessions._file("local_owner").path.read_bytes()
        status = controller.observation_source_status(force_refresh=True)
        assert status["capture_policy"]["provider_id"] == "wgc_window"
        assert status["target_match"] == "BOUND_PRIMARY"
        old = preview(client, state)
        assert old["ok"]
        policy = old["result"]["capture_policy"]
        for provider in ("mss_window_client", "wgc_window"):
            status = controller.observation_source_status(force_refresh=True)
            applied = controller.apply_observation_source(provider_id=provider, source_kind="window_client",
                expected_configuration_revision=status["configuration_revision"],
                expected_window_lease=status["window_target"]["runtime_lease"])
            assert applied["ok"] and not applied["capture_started"] and not applied["input_authority"]
            assert applied["actual"]["capture_policy"]["provider_id"] == provider
        assert policy != env.observation_capture_policy()
        stale = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, confirmed_body(old["result"]))
        assert not stale["ok"] and "CAPTURE_POLICY_CHANGED" in str(stale)
        fresh = preview(client, state)
        assert fresh["ok"] and fresh["result"]["capture_policy"]["provider_id"] == "wgc_window"
        assert not captures and not http.requests and env.snapshot().observation_count == 0
        assert activation._sessions._file("local_owner").path.read_bytes() == before
        assert not env.snapshot().active_observation_session_id
        assert all(op not in {control.CONTROL_INSTALLED_SKILL_INVOKE, control.CONTROL_SUBMIT_SAVED_BLUEPRINT} for op, _ in ops)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("failure", ["revision", "rebind", "closed", "active_run", "consultation", "unavailable", "readback"])
def test_source_apply_refuses_stale_unavailable_or_busy_and_never_claims_wrong_readback(tmp_path, monkeypatch, index, failure):
    with configured_product(tmp_path, index, monkeypatch) as (bundle, env, owner, controller, ops):
        activation, state, server, client, authority, windows, captures, visual, http = bundle
        status = controller.observation_source_status(force_refresh=True)
        revision = status["configuration_revision"]
        if failure == "revision":
            # Existing advanced AP1 entry uses precisely the same configuration Owner.
            controller.configure_observation(source_blueprint_path=status["source_blueprint_path"])
        elif failure == "rebind": authority.unbind(); authority.bind_selected_hwnd(81)
        elif failure == "closed": windows.windows.clear()
        elif failure == "active_run": owner._active_run_id = "already.running"
        elif failure == "consultation": monkeypatch.setattr(server._consultation_service, "health", lambda: {"active": True})
        elif failure == "unavailable": monkeypatch.setattr(profiles, "_capture_dependency_readiness", lambda p: {
            "status": "UNAVAILABLE", "reason": "WGC_TEST_DEPENDENCY_MISSING"})
        elif failure == "readback":
            original = server._host.observation_capture_policy
            def mismatched(**kw):
                result = original(**kw)
                result["provider_id"] = "another.registered.backend"
                return result
            server._host.observation_capture_policy = mismatched
        before_source = env.snapshot().source_blueprint_path
        before_session = activation._sessions._file("local_owner").path.read_bytes()
        if failure == "readback":
            result = controller.apply_observation_source(provider_id="mss_window_client", source_kind="window_client",
                expected_configuration_revision=revision, expected_window_lease=status["window_target"]["runtime_lease"])
            assert not result["ok"] and result["reason"] == "OBSERVATION_SOURCE_READBACK_MISMATCH"
        else:
            with pytest.raises(RuntimeError):
                controller.apply_observation_source(provider_id="mss_window_client", source_kind="window_client",
                    expected_configuration_revision=revision, expected_window_lease=status["window_target"]["runtime_lease"])
            assert env.snapshot().source_blueprint_path == before_source
        assert activation._sessions._file("local_owner").path.read_bytes() == before_session
        assert not captures and not http.requests and env.snapshot().observation_count == 0


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("interaction", ["apply", "apply_wgc", "decline", "unavailable", "readback", "busy"])
def test_real_main_card_qt_dialog_configures_formal_owner_not_a_label(tmp_path, monkeypatch, index, interaction):
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QMessageBox, QPushButton, QSystemTrayIcon
    from automation_studio import koyori_desktop_shell as shell
    from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    saved = app.applicationName(), app.applicationVersion(), app.quitOnLastWindowClosed(), app.styleSheet()
    windows_ui, confirmations, warnings, images = [], [], [], []
    with configured_product(tmp_path, index, monkeypatch) as (bundle, env, owner, controller, ops):
        activation, state, server, client, authority, windows, captures, visual, http = bundle
        before = activation._sessions._file("local_owner").path.read_bytes()
        if interaction == "apply_wgc":
            authored = service(tmp_path).author_observation_profile(provider_id="mss_window_client")
            owner.configure_environment_observation(mode="ON_DEMAND", source_blueprint_path=authored["blueprint_path"])
        original_revision = env.snapshot().configuration_revision
        original_request = controller._request_result
        allowed = {control.CONTROL_WINDOW_TARGET_SNAPSHOT, control.CONTROL_ENVIRONMENT_SNAPSHOT,
                   control.CONTROL_GAMEPLAY_IO_CATALOG, control.CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
                   control.CONTROL_CONFIGURE_OBSERVATION}
        monkeypatch.setattr(controller, "_request_result", lambda op, payload=None, **kw:
            original_request(op, payload, **kw) if op in allowed else {})
        monkeypatch.setattr(shell, "KoyoriDesktopShellController", lambda **kw: controller)
        monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda self: {})
        monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
        monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)
        monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: warnings.append(text))
        monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
        def question(parent, title, text, *args):
            confirmations.append(text)
            assert "同一观察源" in text and "不会自动观察" in text
            if interaction == "busy": owner._active_run_id = "canonical.running"
            return QMessageBox.StandardButton.No if interaction == "decline" else QMessageBox.StandardButton.Yes
        monkeypatch.setattr(QMessageBox, "question", question)
        if interaction == "unavailable":
            monkeypatch.setattr(profiles, "_capture_dependency_readiness", lambda p: {
                "status": "UNAVAILABLE", "reason": "WGC_TEST_UNAVAILABLE"})
        elif interaction == "readback":
            original_policy = server._host.observation_capture_policy
            def mismatch(**kw):
                result = original_policy(**kw)
                if result["provider_id"] == "mss_window_client": result["provider_id"] = "unexpected.backend"
                return result
            server._host.observation_capture_policy = mismatch
        def dialog_exec(dialog):
            assert dialog.windowTitle() == "コヨリ · 配置观察来源"
            combo = dialog.findChild(QComboBox, "ObservationSourceChoices")
            selected_provider = "wgc_window" if interaction == "apply_wgc" else "mss_window_client"
            target_index = next(i for i in range(combo.count()) if combo.itemData(i)["descriptor"]["provider_id"] == selected_provider)
            combo.setCurrentIndex(target_index)
            apply_button = dialog.findChild(QPushButton, "ApplyObservationSource")
            assert not captures and env.snapshot().configuration_revision == original_revision
            if interaction == "unavailable": assert not apply_button.isEnabled()
            else: apply_button.click()
            dialog.reject()
            return 0
        monkeypatch.setattr(QDialog, "exec", dialog_exec)
        def application_exec(self):
            window = next(w for w in app.topLevelWidgets() if type(w).__name__ == "ShellWindow" and w.isVisible())
            windows_ui.append(window)
            for timer in window.findChildren(QTimer): timer.stop()
            window.refresh_product_window_target(show_error=True)
            assert "BOUND_RESOLVED" in window.window_target_values["status"].text()
            assert ("mss_window_client" if interaction == "apply_wgc" else "wgc_window") in window.window_target_values["observation_backend"].text()
            window.configure_observation_source_button.click()
            if interaction in {"apply", "apply_wgc"}:
                selected_provider = "wgc_window" if interaction == "apply_wgc" else "mss_window_client"
                assert env.observation_capture_policy()["provider_id"] == selected_provider
                assert ("窗口级捕获" if interaction == "apply_wgc" else "屏幕合成捕获，可能受到遮挡") in window.window_target_values["observation_backend"].text()
                assert "配置已回读" in window.window_target_values["observation_status"].text()
                card = window.configure_observation_source_button.parentWidget()
                window.home_scroll.verticalScrollBar().setValue(card.y() - 5)
                app.processEvents()
                path = tmp_path / "main_observation_source_qt.png"
                assert window.grab().save(str(path))
                images.append(path)
            elif interaction == "readback":
                assert warnings and "READBACK_MISMATCH" in warnings[-1]
                assert "unexpected.backend" in window.window_target_values["observation_backend"].text()
            else:
                assert env.snapshot().configuration_revision == original_revision
                assert env.observation_capture_policy()["provider_id"] == "wgc_window"
            return 0
        monkeypatch.setattr(QApplication, "exec", application_exec)
        args = shell.build_parser().parse_args(["--project-root", str(tmp_path), "--state-dir", str(tmp_path / "shell-state"),
                                               "--no-autostart-resident"])
        try:
            assert shell.run_desktop_shell(args) == 0
            assert activation._sessions._file("local_owner").path.read_bytes() == before
            assert not captures and not http.requests
            assert bool(confirmations) is (interaction != "unavailable")
            assert bool(warnings) is (interaction in {"readback", "busy"})
        finally:
            for window in windows_ui:
                window._status_refresh_lifetime.close()
                window.request_real_close()
                window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            app.setApplicationName(saved[0]); app.setApplicationVersion(saved[1])
            app.setQuitOnLastWindowClosed(saved[2]); app.setStyleSheet(saved[3])


def test_apply_observation_source_with_replace_confirmation_skips_gameplay_inspection_of_non_gameplay_source(tmp_path, monkeypatch):
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, env, owner, controller, ops):
        default_source = ROOT / "examples" / "koyori_resident_virtual_desktop_context.blueprint_v2.json"
        owner.configure_environment_observation(mode="ON_DEMAND", source_blueprint_path=str(default_source))
        status = controller.observation_source_status(force_refresh=True)
        applied = controller.apply_observation_source(
            provider_id="wgc_window", source_kind="window_client",
            replace_semantic_configuration=True,
            expected_configuration_revision=status["configuration_revision"],
            expected_window_lease=status["window_target"]["runtime_lease"],
        )
        assert applied["ok"] and applied["actual"]["capture_policy"]["provider_id"] == "wgc_window"
        assert not any(op == control.CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION for op, _ in ops)
