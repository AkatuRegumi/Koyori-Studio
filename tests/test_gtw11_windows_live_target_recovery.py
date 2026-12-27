"""Formal Resident/control/capture chain with deterministic OS boundaries.

The MSS grab and WindowService boundaries are recorded doubles. Product target
metadata is produced by the real capture adapter, never injected into a frame.
These tests are not a Windows GUI/live-capture acceptance claim.
"""
from dataclasses import replace
import json
import os
import time
from types import SimpleNamespace

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QInputDialog

from automation_studio.authoritative_visual_data_plane import SharedLatestFrameDataPlane
from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.capture_backend_product import materialize_capture_backend_product
from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority, ProductWindowTargetError
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_local_control import ResidentLocalControlServer
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.services.window_service import RectInfo
from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
from tests.test_gtw1_gameplay_replay_timeline import qapp, _button
from tests.test_product_window_target_binding_wb2 import _MutableWindowService, _window, _write_target_role_project
from tests.test_v4_497_0_gameplay_io_profile_selection_diagnostics import _service

REGRESSION_META = {
    "tiers": ("focused",), "area": "gameplay_window_authority", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
}


class _GrabBoundary:
    """Replace only native MSS grab; retain the production FrameSnapshot path."""
    def __init__(self):
        self.color = (37, 89, 173)
        self.regions = []

    def __enter__(self): return self
    def __exit__(self, *_): pass
    def grab(self, monitor):
        self.regions.append(dict(monitor))
        w, h = monitor["width"], monitor["height"]
        r, g, b = self.color
        return SimpleNamespace(width=w, height=h, bgra=bytes((b, g, r, 255)) * (w * h))


class _GameplayController(KoyoriDesktopShellController):
    # Unrelated practice/learning services are idle. All target, observation,
    # authoring and visual ports use the actual authenticated control server.
    def practice_session_status(self): return {}
    def practice_episode_recent(self, **_): return []
    def practice_permission_profiles(self): return []
    def body_vocabulary_catalog(self, **_): return {}
    def learned_capability_catalog(self, **_): return {}
    def verified_gameplay_skill_binding_status(self): return {}
    def start_practice_session(self, **_): raise AssertionError("read-only trial submitted input")


@pytest.fixture
def resident_live(tmp_path):
    first = replace(_window(301, title="Canvas alpha", class_name="AlphaView", executable=r"C:\Apps\alpha.exe", pid=3001),
        client_rect=RectInfo(8, 13, 56, 45))
    second = replace(_window(602, title="Canvas beta", class_name="BetaView", executable=r"C:\Apps\beta.exe", pid=6002),
        client_rect=RectInfo(24, 17, 60, 61))
    windows = _MutableWindowService([first, second])
    authority = ProductWindowTargetAuthority(window_service=windows,
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"))
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=32768)
    owner = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    grab = _GrabBoundary()
    provider = ScreenMssHeadlessCaptureProvider()
    provider._mss_module = SimpleNamespace(mss=lambda: grab)
    environment = ResidentEnvironmentContext(capture_window_service=windows, mss_capture_provider=provider,
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease,
        window_target_snapshot_provider=authority.snapshot)
    host = ResidentApplicationHost(environment_context=environment, window_target_authority=authority,
        authoritative_visual_handoff=owner, journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unfinished.json")
    server = ResidentLocalControlServer(host, ResidentRequestInbox(host, project_root=tmp_path),
        state_dir=tmp_path / "state", request_process_stop=lambda _: None, started_at_ms=1,
        gameplay_io_profile_service=_service(tmp_path))
    server.start()
    controller = _GameplayController(project_root=tmp_path, state_dir=tmp_path / "state", control_timeout_s=2)
    yield SimpleNamespace(first=first, second=second, windows=windows, authority=authority, plane=plane,
        owner=owner, grab=grab, provider=provider, environment=environment, host=host, controller=controller,
        root=tmp_path)
    server.close()
    host.shutdown(timeout=2)


def _diag(dialog):
    return json.loads(dialog.findChild(QPlainTextEdit, "gameplayWindowTargetDiagnostics").toPlainText())


@pytest.mark.parametrize("target_index", (0, 1))
def test_home_bind_then_continuity_loss_is_current_and_explicit_recovery_observes(
    resident_live, qapp, monkeypatch, target_index,
):
    f = resident_live
    selected = (f.first, f.second)[target_index]
    bound = f.controller.bind_window_target_selected(hwnd=selected.hwnd)
    f.controller.record_window_target_diagnostic("home.display", bound, always=True)
    assert bound["status"] == "BOUND_RESOLVED" and bound["resident_pid"] == os.getpid()
    old_lease = f.authority.current_lease()
    f.authority.invalidate_runtime_continuity(reason="recorded_desktop_unavailable", block_resolution=True)
    dialog = open_gameplay_trial_workbench(None, f.controller)
    qapp.processEvents()
    canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
    recovery = dialog.findChild(QPushButton, "gameplayWindowTargetReresolve")
    try:
        current = _diag(dialog)["current_snapshot"]
        assert current["status"] == "BOUND_TARGET_UNAVAILABLE"
        assert "recorded_desktop_unavailable" in current["reason"]
        assert current["active_profile_id"] == bound["active_profile_id"]
        assert current["runtime_lease"] == {} and canvas._image is None
        assert current["resident_pid"] == bound["resident_pid"]
        assert recovery.isEnabled()
        # A request while continuity is still blocked cannot resurrect the lease.
        recovery.click()
        assert _diag(dialog)["current_snapshot"]["runtime_lease"] == {}
        f.authority.restore_runtime_continuity(reason="recorded_desktop_restored")
        recovery.click()
        resolved = _diag(dialog)["current_snapshot"]
        assert resolved["status"] == "BOUND_RESOLVED"
        assert resolved["runtime_lease"]["runtime_hwnd"] == selected.hwnd
        assert resolved["runtime_lease"]["lease_id"] != old_lease.lease_id
        with pytest.raises(ProductWindowTargetError): f.authority.validate_runtime_lease(old_lease)
        # Explicit provider choice invokes standard authoring/compilation,
        # Resident ON_DEMAND -> canonical adapter -> FrameBus -> shared Live.
        catalog = f.controller.gameplay_io_catalog()["capture_providers"]
        label = next(p["display_label"] for p in catalog if p["provider_id"] == "mss_window_client")
        monkeypatch.setattr(QInputDialog, "getItem", lambda *_a, **_k: (label, True))
        dialog.findChild(QPushButton, "gameplayBoundWindowPreview").click()
        qapp.processEvents()
        # LOW_FREQUENCY reconfiguration retires the ON_DEMAND projection;
        # wait for the actual existing worker's next cycle, without generating
        # or publishing a test frame and without issuing another observe_once.
        deadline = time.monotonic() + 2
        while canvas._image is None and time.monotonic() < deadline:
            QTest.qWait(20)
            dialog._a04_live_canvas_timer.timeout.emit()
        assert canvas._image is not None, {
            "labels": [x.text() for x in dialog.findChildren(QLabel) if "Live Canvas" in x.text() or "只读观察未启动" in x.text()],
            "environment": f.controller.environment_snapshot(), "grab_regions": f.grab.regions,
            "projection": f.owner.snapshot().get("latest_projection"),
        }
        assert f.grab.regions and f.grab.regions[0] == dict(zip(("left", "top", "width", "height"), selected.client_rect.to_xywh()))
        manifest = f.owner.snapshot()["latest_projection"]["frame"]
        assert manifest["metadata"]["product_window_target_profile_id"] == resolved["active_profile_id"]
        assert manifest["metadata"]["product_window_target_lease_id"] == resolved["runtime_lease"]["lease_id"]
        assert f.controller.koyori_project_manifest_path is None
        assert f.host.health().active_run_id == ""
        stages = [e["stage"] for e in f.controller.window_target_diagnostics()]
        for stage in ("window_target_bind_selected", "home.display", "gameplay.initialize",
                      "gameplay.start_live", "gameplay.observation.configure.before",
                      "gameplay.observation.configure.after", "gameplay.observation.once.before",
                      "gameplay.observation.once.after"):
            assert stage in stages
    finally:
        dialog.close(); qapp.processEvents()


@pytest.mark.parametrize("failure", ("destroyed", "reused", "ambiguous"))
def test_reresolve_never_chooses_foreign_or_ambiguous_window(resident_live, qapp, failure):
    f = resident_live
    bound = f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    old_lease = f.authority.current_lease()
    dialog = open_gameplay_trial_workbench(None, f.controller)
    qapp.processEvents()
    try:
        if failure == "destroyed": f.windows.windows = [f.second]
        elif failure == "reused": f.windows.windows = [replace(f.second, hwnd=f.first.hwnd)]
        else: f.windows.windows = [f.first, replace(f.first, hwnd=903, process_id=9003), f.second]
        dialog.findChild(QPushButton, "gameplayWindowTargetReresolve").click()
        current = _diag(dialog)["current_snapshot"]
        assert current["status"] == ("BOUND_TARGET_AMBIGUOUS" if failure == "ambiguous" else "BOUND_TARGET_UNAVAILABLE")
        assert current["active_profile_id"] == bound["active_profile_id"]
        assert current["runtime_lease"] == {}
        assert not dialog.findChild(QPushButton, "gameplayBoundWindowPreview").isEnabled()
        assert dialog.findChild(AuthoritativeLiveCanvasWidget)._image is None
        assert f.grab.regions == []
        with pytest.raises(ProductWindowTargetError): f.authority.validate_runtime_lease(old_lease)
    finally:
        dialog.close(); qapp.processEvents()


def test_start_live_error_uses_this_snapshot_not_old_profile_cache(resident_live, qapp):
    f = resident_live
    original = f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    dialog = open_gameplay_trial_workbench(None, f.controller)
    qapp.processEvents()
    try:
        _button(dialog, "停止画布").click()
        new = f.controller.bind_window_target_selected(hwnd=f.second.hwnd)
        f.authority.invalidate_runtime_continuity(reason="latest_actual_reason", block_resolution=True)
        # A previously enabled queued callback reads the new authority now.
        _button(dialog, "恢复实时画面").clicked.emit()
        labels = "\n".join(x.text() for x in dialog.findChildren(QLabel))
        assert "latest_actual_reason" in labels
        assert new["active_profile_id"] in labels
        assert original["active_profile_id"] not in dialog.findChild(QLabel, "gameplayCurrentWindow").text()
        assert _diag(dialog)["current_snapshot"]["runtime_lease"] == {}
    finally:
        dialog.close(); qapp.processEvents()


def test_real_adapter_frames_switch_identity_and_reject_previous_capture(resident_live, qapp):
    f = resident_live
    compiled = compile_saved_blueprint_product(_write_target_role_project(f.root))
    f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    dialog = open_gameplay_trial_workbench(None, f.controller)
    qapp.processEvents()
    runtimes = []
    try:
        frames = []
        for window, color in ((f.first, (13, 57, 101)), (f.second, (113, 157, 201))):
            f.controller.bind_window_target_selected(hwnd=window.hwnd)
            f.grab.color = color
            _button(dialog, "恢复实时画面").clicked.emit()
            session = "capture." + str(window.hwnd)
            runtime = materialize_capture_backend_product(compiled.plan, run_id=session,
                window_service=f.windows, mss_provider=f.provider,
                window_target_lease_provider=f.authority.resolve_role_lease,
                window_target_lease_validator=f.authority.validate_runtime_lease,
                frame_data_plane_publisher=f.owner.frame_data_plane_publisher_for_resident_session(session),
                scene_state_projection_observer=lambda scene, s=session: f.owner.publish_resident_scene_state(scene, s))
            runtimes.append(runtime)
            scene = runtime.scene_state_provider()
            dialog._a04_live_canvas_timer.timeout.emit()
            canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
            assert canvas._image is not None, scene
            assert (canvas._image.width(), canvas._image.height()) == (window.client_rect.width, window.client_rect.height)
            frames.append(runtime.scene_source.capture_session.bus.latest())
        # Replay the first actual adapter-produced frame into the plane. The
        # pixel consumer rejects its exact old profile/lease/generation.
        from tests.test_gameplay_live_canvas_a04_readonly_subscriber import _publish_resident_frame
        _publish_resident_frame(f.owner, "late.foreign.capture", frames[0])
        dialog._a04_live_canvas_timer.timeout.emit()
        assert canvas._image is None
        assert not _button(dialog, "冻结画面").isEnabled()
        # A previous frame rejection must not itself block explicit recovery.
        dialog.findChild(QPushButton, "gameplayWindowTargetReresolve").click()
        assert _diag(dialog)["current_snapshot"]["status"] == "BOUND_RESOLVED"
        assert dialog.findChild(QPushButton, "gameplayBoundWindowPreview").isEnabled()
        assert f.windows.foreground_calls == 0
    finally:
        for runtime in runtimes: runtime.close("test_done")
        dialog.close(); qapp.processEvents()


@pytest.mark.parametrize("operation", ("hwnd", "window", "profile", "reresolve"))
def test_bind_and_reresolve_response_is_after_observation_boundary(resident_live, monkeypatch, operation):
    f = resident_live
    f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    profile_id = f.authority.snapshot().active_profile_id
    original_notify = f.environment.notify_window_target_binding_changed
    source = _write_target_role_project(f.root)

    def window_changes_during_observation_notification(*, reason):
        original_notify(reason=reason)
        f.windows.windows = [f.first, replace(f.first, hwnd=903, process_id=9003)]
        f.environment.configure(mode="ON_DEMAND", source_blueprint_path=source)
        result = f.environment.observe_once()
        assert not result.ok
        assert f.authority.snapshot().status == "BOUND_TARGET_AMBIGUOUS"

    monkeypatch.setattr(f.environment, "notify_window_target_binding_changed", window_changes_during_observation_notification)
    if operation == "hwnd": result = f.host.bind_window_target_hwnd(f.first.hwnd)
    elif operation == "window": result = f.host.bind_window_target_window(f.first, profile_id=profile_id)
    elif operation == "profile": result = f.host.bind_window_target_profile(profile_id)
    else:
        f.authority.invalidate_runtime_continuity(reason="fresh_resolution_required", block_resolution=False)
        result = f.host.reresolve_window_target()
    assert result == f.host.window_target_snapshot()
    assert result["status"] == "BOUND_TARGET_AMBIGUOUS"
    assert "matched 2 windows" in result["reason"]
    assert result["runtime_lease"] == {} and result["resident_pid"] == os.getpid()


def test_diagnostic_trace_is_bounded_and_never_fills_from_previous_snapshot(tmp_path):
    controller = KoyoriDesktopShellController(project_root=tmp_path)
    controller.record_window_target_diagnostic("home", {"active_profile_id": "previous", "resident_pid": 123})
    controller.record_window_target_diagnostic("gameplay", {"status": "UNBOUND"})
    assert controller.window_target_diagnostics()[-1]["snapshot"]["active_profile_id"] is None
    assert controller.window_target_diagnostics()[-1]["snapshot"]["resident_pid"] is None
    for i in range(100): controller.record_window_target_diagnostic("poll", {"binding_generation": i})
    history = controller.window_target_diagnostics()
    assert len(history) == 64
    history[-1]["snapshot"]["status"] = "fabricated"
    assert controller.window_target_diagnostics()[-1]["snapshot"]["status"] is None


@pytest.mark.parametrize("change", ("destroyed", "reused", "title_changed", "replacement"))
def test_status_read_revokes_invalid_lease_without_automatically_resolving(resident_live, qapp, change):
    f = resident_live
    bound = f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    old_lease = f.authority.current_lease()
    if change == "destroyed": f.windows.windows = [f.second]
    elif change == "reused": f.windows.windows = [replace(f.second, hwnd=f.first.hwnd)]
    elif change == "title_changed": f.windows.windows = [replace(f.first, title="Changed recognition identity")]
    else: f.windows.windows = [replace(f.first, hwnd=903, process_id=9003)]
    # The Home response was real, but an unchanged cached lease is no longer
    # physical truth. Reading status must revoke it, never move to another HWND.
    current = f.controller.window_target_status()
    assert current["status"] == "BOUND_TARGET_UNAVAILABLE"
    assert "explicit re-resolve required" in current["reason"]
    assert current["runtime_lease"] == {}
    assert current["active_profile_id"] == bound["active_profile_id"]
    assert f.grab.regions == []
    dialog = open_gameplay_trial_workbench(None, f.controller)
    qapp.processEvents()
    try:
        assert current["reason"] in dialog.findChild(QLabel, "gameplayCurrentWindow").text()
        assert dialog.findChild(QPushButton, "gameplayWindowTargetReresolve").isEnabled()
        assert dialog.findChild(AuthoritativeLiveCanvasWidget)._image is None
        f.windows.windows = [f.first, f.second]
        assert f.controller.window_target_status()["runtime_lease"] == {}
        dialog.findChild(QPushButton, "gameplayWindowTargetReresolve").click()
        fresh = _diag(dialog)["current_snapshot"]
        assert fresh["status"] == "BOUND_RESOLVED"
        assert fresh["runtime_lease"]["runtime_hwnd"] == f.first.hwnd
        assert fresh["runtime_lease"]["lease_id"] != old_lease.lease_id
        with pytest.raises(ProductWindowTargetError): f.authority.validate_runtime_lease(old_lease)
    finally:
        dialog.close(); qapp.processEvents()


def test_minimized_capture_error_preserves_bound_profile_and_recovery(resident_live, qapp, monkeypatch):
    f = resident_live
    f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    normal_health = f.windows.capture_target_health
    monkeypatch.setattr(f.windows, "capture_target_health", lambda hwnd: {**normal_health(hwnd), "minimized": True})
    authored = f.controller.author_gameplay_observation_profile(provider_id="mss_window_client")
    f.controller.configure_observation(source_blueprint_path=authored["blueprint_path"], mode="ON_DEMAND")
    observed = f.controller.observe_once()
    assert observed["ok"] is False
    target = f.controller.window_target_status()
    assert target["status"] == "BOUND_RESOLVED" and target["runtime_lease"]
    assert f.grab.regions == []
    dialog = open_gameplay_trial_workbench(None, f.controller)
    qapp.processEvents()
    try:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            dialog._v490_poll_timer.timeout.emit()
            if "minimized" in dialog.findChild(QLabel, "gameplayObservationError").text(): break
            QTest.qWait(20)
        assert "minimized" in dialog.findChild(QLabel, "gameplayObservationError").text()
        assert "BOUND_RESOLVED" in dialog.findChild(QLabel, "gameplayCurrentWindow").text()
        assert dialog.findChild(AuthoritativeLiveCanvasWidget)._image is None
        monkeypatch.setattr(f.windows, "capture_target_health", normal_health)
        dialog.findChild(QPushButton, "gameplayWindowTargetReresolve").click()
        _button(dialog, "恢复实时画面").click()
        canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
        deadline = time.monotonic() + 2
        while canvas._image is None and time.monotonic() < deadline:
            QTest.qWait(20); dialog._a04_live_canvas_timer.timeout.emit()
        assert canvas._image is not None
    finally:
        dialog.close(); qapp.processEvents()


def test_late_status_validation_cannot_revoke_new_explicit_binding(resident_live, monkeypatch):
    f = resident_live
    f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    previous = f.authority.current_lease()

    def destroyed_old_hwnd_while_user_rebinds(hwnd):
        assert hwnd == f.first.hwnd
        f.authority.bind_selected_window(f.second, profile_id="independent.target")
        return None

    monkeypatch.setattr(f.windows, "window_info", destroyed_old_hwnd_while_user_rebinds)
    with pytest.raises(ProductWindowTargetError):
        f.authority.validate_runtime_lease(previous, refresh_on_failure=False)
    current = f.authority.snapshot()
    assert current.status == "BOUND_RESOLVED"
    assert current.runtime_lease["runtime_hwnd"] == f.second.hwnd
