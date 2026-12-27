"""Real product owners with recorded OS boundaries; no Windows FPS claim."""
from dataclasses import replace
import threading
import time

import pytest

from automation_studio.authoritative_visual_data_plane import SharedLatestFrameDataPlane
from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient
from automation_studio.capture_backend_v2_runtime import CaptureBackendV2Config, CaptureBackendV2Session
from automation_studio.runtime_plan.capture_contract import FrameSnapshot, CaptureProviderTransientIdle
from tests.test_gtw11_windows_live_target_recovery import resident_live
from tests.test_product_window_target_binding_wb2 import _write_target_role_project
from tests.test_gtw12_live_recording_replay import recording_source
from tests.test_s6_2_device_health_admission import health, configure

REGRESSION_META = {"tiers": ("focused",), "area": "continuous_visual_capture", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def wait_until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(.005)
    assert predicate()


class RecordedCapture:
    """Only the OS producer boundary is replaced. Concurrency is measured."""
    def __init__(self, color=(17, 83, 151), size=(8, 6)):
        self.color, self.size = color, size
        self.calls = self.active = self.max_active = 0
        self.delay = .002
        self.idle = self.fault = self.same_timestamp = False
        self.generation = 1
        self.timestamp = time.monotonic()
        self.extra_metadata = {}

    def __call__(self, *, frame_id, region):
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(self.delay)
            if self.fault:
                raise RuntimeError("recorded_device_lost")
            if self.idle:
                raise CaptureProviderTransientIdle()
            w, h = self.size
            return FrameSnapshot(width=w, height=h, pixel_format="RGB", bytes_per_line=w*3,
                data=bytes(self.color) * w * h, frame_id=frame_id,
                source="recorded_os", provider_id="recorded_capture", coordinate_space="window_client",
                region=(0, 0, w, h), metadata={**self.extra_metadata, "captured_at_monotonic": self.timestamp if self.same_timestamp else time.monotonic(),
                    "materialization_id": "recorded-session", "window_generation": self.generation})
        finally:
            self.active -= 1


@pytest.fixture
def capture_owner():
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    handoff = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    producer = RecordedCapture()
    plane.subscribe("video")
    session = CaptureBackendV2Session(CaptureBackendV2Config(provider_mode="injected", allow_real_capture=True,
        coordinate_space="window_client"), capture_provider=producer,
        frame_data_plane_publisher=handoff.frame_data_plane_publisher_for_resident_session("recorded-session"))
    session.start()
    yield session, producer, handoff
    session.stop("test_done")
    handoff.close()


def demand(session, **kwargs):
    return session.request_continuous("video", fps=30, duration_s=kwargs.pop("duration_s", 2),
        admission_guard=kwargs.pop("guard", lambda: {"admitted": True}), **kwargs)


@pytest.mark.parametrize("size,color", [((8, 6), (17, 83, 151)), ((12, 9), (131, 53, 11))])
def test_single_provider_exact_pixels_and_slow_consumer_fresh_boundary(capture_owner, size, color):
    session, producer, handoff = capture_owner
    producer.size, producer.color = size, color
    assert session.capture_once().ok
    low_manifest = session.bus.latest().manifest()
    calls = producer.calls
    time.sleep(.08)
    assert producer.calls == calls  # No demand: no autonomous captures.
    demand(session)
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 3)
    boundary = time.monotonic()
    event, lease, reason = session.capture_and_acquire()
    assert event.ok and reason == "acquired"
    assert lease.frame.captured_at_monotonic > boundary
    assert lease.frame.payload == bytes(color) * size[0] * size[1]
    pinned = lease.frame.manifest()
    time.sleep(.12)  # Slow AI does not hold the producer or grow a frame queue.
    latest = handoff.snapshot()["latest_projection"]
    assert int(latest["frame"]["frame_id"]) > lease.frame.frame_id
    sequence = latest["publication_sequence"]
    retained = handoff.publish_resident_scene_state({"perception": {"frame_manifest": pinned}}, "recorded-session")
    assert retained.accepted
    assert handoff.snapshot()["publication_sequence"] == sequence
    assert handoff.latest_scene_state_snapshot()["scene_state"]["perception"]["frame_manifest"]["frame_id"] == lease.frame.frame_id
    # This must exercise the *converted latest descriptor*, not the incoming
    # continuous manifest branch that previously hid the missing marker.
    assert low_manifest["continuous_visual"] is False
    low_manifest["metadata"]["continuous_visual"] = True  # Untrusted metadata cannot override the typed field.
    old_scene = {"frame_id": str(low_manifest["frame_id"]), "perception": {"frame_manifest": low_manifest}}
    assert handoff.publish_resident_scene_state(old_scene, "recorded-session").accepted
    assert handoff.snapshot()["latest_projection"]["frame"]["continuous_visual"] is True
    assert handoff.snapshot()["publication_sequence"] == sequence
    foreign_manifest = {**low_manifest, "metadata": {**low_manifest["metadata"], "product_window_target_lease_id": "foreign-lease"}}
    assert not handoff.publish_resident_scene_state({"perception": {"frame_manifest": foreign_manifest}}, "recorded-session").accepted
    assert handoff.latest_scene_state_snapshot()["scene_state"] == old_scene
    assert handoff.snapshot()["publication_sequence"] == sequence
    assert session.active_lease_count == 1 and session.bus.stats()["storage_size"] == 1
    assert session.release_lease(lease.lease_id)
    assert producer.max_active == 1
    session.release_continuous("video")
    calls = producer.calls
    time.sleep(.08)
    assert producer.calls == calls and not session.continuous_snapshot()["worker_alive"]
    assert session.capture_once().ok and producer.calls == calls + 1


@pytest.mark.parametrize("cause", ["expiry", "health", "device", "generation", "timestamp", "reset"])
def test_revocation_never_republishes_cached_frames(capture_owner, cause):
    session, producer, handoff = capture_owner
    health = {"admitted": True}
    demand(session, duration_s=.15 if cause == "expiry" else 2, guard=lambda: health)
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 2)
    if cause == "health": health.update(admitted=False, reason="HEALTH_STATE_HOT")
    if cause == "device": producer.fault = True
    if cause == "generation": producer.generation += 1
    if cause == "timestamp":
        with session._capture_condition:
            producer.timestamp = session._continuous_seen_timestamp
            producer.same_timestamp = True
            count = handoff.snapshot()["publication_sequence"]
            frames = session.continuous_snapshot()["unique_frames"]
        wait_until(lambda: session.continuous_snapshot()["idle_count"] > 0)
        time.sleep(.12)
        idle = session.continuous_snapshot()
        assert idle["active"] and idle["worker_alive"] and not idle["first_terminal_cause"]
        assert idle["unique_frames"] == frames and handoff.snapshot()["publication_sequence"] == count
        assert idle["first_timestamp_anomaly"]["normalized_capture_timestamp"] == producer.timestamp
        producer.same_timestamp = False
        wait_until(lambda: session.continuous_snapshot()["unique_frames"] > frames)
        assert handoff.snapshot()["publication_sequence"] > count
        session.release_continuous("video")
        assert not session.continuous_snapshot()["active"] and producer.max_active == 1
        return
    if cause == "reset": session.reset_device_generation()
    wait_until(lambda: not session.continuous_snapshot()["worker_alive"])
    ended = session.continuous_snapshot()
    count = handoff.snapshot()["publication_sequence"]
    time.sleep(.06)
    assert handoff.snapshot()["publication_sequence"] == count
    assert not ended["active"] and not ended["demands"] and session.active_lease_count == 0
    if cause == "health": assert ended["reason"] == "HEALTH_STATE_HOT"
    if cause == "generation": assert ended["reason"] == "CONTINUOUS_VISUAL_SOURCE_CHANGED"


def test_idle_and_slow_provider_are_not_fake_fps_or_unbounded_queue(capture_owner):
    session, producer, handoff = capture_owner
    producer.delay = .06
    demand(session)
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 2)
    producer.idle = True
    wait_until(lambda: session.continuous_snapshot()["idle_count"] >= 2)
    count = handoff.snapshot()["publication_sequence"]
    time.sleep(.13)
    stats = session.continuous_snapshot()
    assert handoff.snapshot()["publication_sequence"] == count
    assert stats["cadence_overruns"] >= 2 and stats["frame_queue_depth"] == 0
    assert producer.max_active == 1


@pytest.mark.parametrize("fps,duration", [(0, 1), (31, 1), (float('nan'), 1), (30, 121), (30, 0)])
def test_invalid_budget_is_rejected_before_capture(capture_owner, fps, duration):
    session, producer, _ = capture_owner
    with pytest.raises(ValueError):
        session.request_continuous("video", fps=fps, duration_s=duration, admission_guard=lambda: {"admitted": True})
    assert producer.calls == 0


def test_duplicate_demand_cannot_extend_expiry_and_last_consumer_stops(capture_owner):
    session, producer, _ = capture_owner
    first = demand(session)
    original = first["demands"]["video"]["expires_at_monotonic"]
    demand(session, duration_s=120)
    assert session.continuous_snapshot()["demands"]["video"]["expires_at_monotonic"] == original
    session.request_continuous("preview", fps=15, duration_s=2, admission_guard=lambda: {"admitted": True})
    session.release_continuous("video")
    assert session.continuous_snapshot()["active"]
    session.release_continuous("preview")
    assert not session.continuous_snapshot()["worker_alive"]


def _start_resident(f, target):
    f.controller.bind_window_target_selected(hwnd=target.hwnd)
    source = _write_target_role_project(f.root)
    f.host.set_continuous_visual_admission_provider(lambda: {"admitted": True})
    f.environment.configure(mode="LOW_FREQUENCY", source_blueprint_path=source, low_frequency_interval_ms=250)
    wait_until(lambda: f.environment.snapshot().observation_count >= 1)


@pytest.mark.parametrize("index", [0, 1])
def test_formal_control_capture_live_identity_and_ai_cadence(resident_live, index):
    f = resident_live
    target = (f.first, f.second)[index]
    _start_resident(f, target)
    client = AuthoritativeVisualLiveClient(f.controller, consumer_id="video")
    try:
        client.start()
        before = f.environment.snapshot().observation_count
        subscription = f.controller.authoritative_visual_subscribe(consumer_id="video", continuous_fps=30, duration_s=2)
        assert subscription["continuous_visual"]["active"]
        frames = []
        until = time.monotonic() + .7
        while time.monotonic() < until:
            frame = client.poll_latest(window_target=f.controller.window_target_status())
            if frame.updated:
                frames.append(frame)
                assert frame.width == target.client_rect.width
                assert bytes(frame.buffer[:3]) == bytes(f.grab.color)
            time.sleep(.01)
        stats = f.controller.authoritative_visual_demand_snapshot()["continuous_visual"]
        after = f.environment.snapshot().observation_count
        assert len(frames) >= 8 and stats["unique_frames"] >= len(frames)
        assert after - before <= 4  # Existing 250 ms AI cadence, never 30 Hz.
        assert stats["frame_queue_depth"] == 0 and stats["active_frame_leases"] <= 1
        times = [x.projection["frame"]["captured_at_monotonic"] for x in frames]
        assert all(a < b for a, b in zip(times, times[1:]))
        assert all(x.projection["frame"]["metadata"]["product_window_target_lease_id"] ==
            f.authority.current_lease().lease_id for x in frames)
        assert f.windows.foreground_calls == 0 and f.host.health().active_run_id == ""
    finally:
        client.stop()
    assert not f.controller.authoritative_visual_demand_snapshot()["continuous_visual"]["active"]


@pytest.mark.parametrize("boundary", ["target", "runner", "continuity", "shutdown"])
def test_formal_lifecycle_revokes_scope_and_old_pixels(resident_live, boundary):
    f = resident_live
    _start_resident(f, f.first)
    f.controller.authoritative_visual_subscribe(consumer_id="video", continuous_fps=30, duration_s=2)
    session = f.environment._session.scene_source.capture_session
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 2)
    old = f.owner.snapshot()["authority_epoch"]
    if boundary == "target": f.controller.bind_window_target_selected(hwnd=f.second.hwnd)
    if boundary == "runner": f.host.enter_active_task_observation_handoff("exact-run")
    if boundary == "continuity": f.environment.invalidate_runtime_continuity(reason="recorded_disconnect", continuity_available=False)
    if boundary == "shutdown": f.host.shutdown(timeout=2)
    assert not session.continuous_snapshot()["worker_alive"] and session.active_lease_count == 0
    assert not f.environment.continuous_visual_snapshot()["active"]
    if boundary == "runner":
        assert f.owner.snapshot()["active_run_id"] == "exact-run"
        assert f.owner.snapshot()["authority_epoch"] > old
        f.host.exit_active_task_observation_handoff("exact-run")
        assert not f.environment.continuous_visual_snapshot()["active"]
    f.controller.authoritative_visual_unsubscribe(consumer_id="video")


def test_missing_health_and_unbound_target_do_not_enable_demand(resident_live):
    f = resident_live
    with pytest.raises(Exception, match="RESOLVED_WINDOW_TARGET_REQUIRED"):
        f.controller.authoritative_visual_subscribe(consumer_id="video", continuous_fps=30)
    _start_resident(f, f.first)
    f.host.set_continuous_visual_admission_provider(lambda: {"admitted": False, "reason": "HEALTH_SENSOR_STALE"})
    with pytest.raises(Exception, match="HEALTH_SENSOR_STALE"):
        f.controller.authoritative_visual_subscribe(consumer_id="video", continuous_fps=30)
    assert not f.environment.continuous_visual_snapshot()["active"]


def test_recording_repeated_cancel_cannot_rewrite_terminal_before_done_signal(recording_source, tmp_path):
    from automation_studio.authoritative_visual_recording import AuthoritativeVisualRecording
    _, _, _, target, anchor = recording_source
    job = AuthoritativeVisualRecording(tmp_path / "unsaved", target=target, anchor=anchor)
    terminal, complete = threading.Event(), threading.Event()
    original_set = job._done.set
    def delayed_done():
        terminal.set()
        assert complete.wait(3)
        original_set()
    job._done.set = delayed_done
    try:
        job.abort("first cancel")
        assert terminal.wait(3)
        assert job.snapshot()["state"] == "ABORTED" and not job.snapshot()["done"]
        job.abort("duplicate cancel during final cleanup")
        assert job.snapshot()["state"] == "ABORTED"
    finally:
        complete.set()
        job._worker.join(3)
    assert job.snapshot()["done"] and not job.store.path.exists()


@pytest.mark.parametrize("state", ["HOT", "stale", "unsupported"])
def test_continuous_health_reads_exact_owner_and_never_samples_per_frame(capture_owner, health, state):
    session, _, _ = capture_owner
    owner, sensors, _ = health
    demand(session, guard=lambda: owner.new_work_admission(workload="continuous_visual"))
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 2)
    assert sensors.calls == 1
    configure(health, state)
    calls = sensors.calls
    wait_until(lambda: not session.continuous_snapshot()["worker_alive"])
    assert sensors.calls == calls and not session.continuous_snapshot()["demands"]


@pytest.mark.parametrize("cause", ["cancel", "expiry", "health"])
def test_scope_revoked_during_capture_cannot_publish_a_late_frame(capture_owner, cause):
    session, producer, handoff = capture_owner
    entered, finish = threading.Event(), threading.Event()
    original = producer.__call__
    def blocked_capture(**kwargs):
        entered.set()
        assert finish.wait(2)
        return original(**kwargs)
    session._capture_provider = blocked_capture
    health = {"admitted": True}
    try:
        demand(session, duration_s=.05 if cause == "expiry" else 2, guard=lambda: health)
        assert entered.wait(2)
        if cause == "cancel": session.signal_continuous_stop()
        if cause == "expiry": time.sleep(.06)
        if cause == "health": health.update(admitted=False, reason="HEALTH_STATE_HOT")
    finally:
        finish.set()
    wait_until(lambda: not session.continuous_snapshot()["worker_alive"])
    assert handoff.snapshot()["publication_sequence"] == 0
    assert session.continuous_snapshot()["unique_frames"] == 0


def test_gpu_only_source_is_rejected_and_uses_existing_native_release_owner():
    from tests.test_g2_native_wgc_gpu_surface_host import _provider
    provider = _provider()
    session = CaptureBackendV2Session(CaptureBackendV2Config(provider_mode="injected", allow_real_capture=True),
        capture_provider=provider.capture_frame, frame_resource_releaser=provider.release_frame_resource,
        frame_data_plane_publisher=lambda _: pytest.fail("GPU-only pixels entered the CPU shared plane"))
    try:
        session.start()
        demand(session)
        wait_until(lambda: not session.continuous_snapshot()["worker_alive"])
        assert session.continuous_snapshot()["reason"] == "CONTINUOUS_VISUAL_GPU_TRANSPORT_NOT_IMPLEMENTED"
        assert session.continuous_snapshot()["unique_frames"] == 0
        assert session.summary()["frame_resource_release"]["terminal_count"] == 1
    finally:
        session.stop("test_done")
        provider.close()


@pytest.fixture
def measurement_controller(monkeypatch):
    from types import SimpleNamespace
    from tools import measure_vf1_authorized_continuous_visual as measurement

    class Controller:
        target = {"status": "BOUND_RESOLVED", "resident_pid": 123,
            "active_profile_id": "explicit-window", "runtime_lease": {"runtime_hwnd": 42}}
        admission_error = "CONTINUOUS_VISUAL_HEALTH_REJECTED"
        cleanup_error = after_error = False
        capability = True
        environment_reads = 0
        subscriptions = []
        released = []

        def window_target_status(self):
            return dict(self.target)

        def environment_snapshot(self):
            self.environment_reads += 1
            if self.after_error and self.environment_reads > 1:
                raise RuntimeError("RESIDENT_CONNECTION_LOST")
            return {"effective_mode": "LOW_FREQUENCY", "observation_count": 10+4*(self.environment_reads-1)}

        def authoritative_visual_demand_snapshot(self):
            return ({"continuous_visual": {"active": False, "unique_frames": 7, "payload_bytes": 100}}
                if self.capability else {})

        def authoritative_visual_subscribe(self, **payload):
            self.subscriptions.append(payload)
            if "continuous_fps" in payload and self.admission_error:
                raise RuntimeError(self.admission_error)
            return {"subscribed": True}

        def authoritative_visual_unsubscribe(self, *, consumer_id):
            self.released.append(consumer_id)
            if self.cleanup_error:
                raise RuntimeError("UNSUBSCRIBE_UNCONFIRMED")
            return {"unsubscribed": True}

        def authoritative_visual_snapshot(self):
            if not self.admission_error and len(self.subscriptions) >= 2 and not getattr(self, "capture_failed", False):
                self.capture_failed = True
                raise RuntimeError("CAPTURE_DEVICE_LOST")
            return {}

    class Counters:
        closed = False
        cpu = 0

        def __init__(self, pid):
            assert pid == Controller.target["resident_pid"]

        def read(self):
            self.cpu += 1
            return {"available": True, "cpu_seconds": self.cpu}

        def close(self):
            self.closed = True

    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(measurement, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=lambda _: None))
    counters = Counters(123)
    monkeypatch.setattr(measurement, "ProcessCounters", lambda _: counters)
    return measurement, Controller(), clock, counters


@pytest.mark.parametrize("failure", ["admission", "capture"])
def test_measurement_zero_elapsed_preserves_original_failure_and_releases_consumer(measurement_controller, failure):
    measurement, controller, _, counters = measurement_controller
    if failure == "capture":
        controller.admission_error = ""
    result = measurement.measure(controller, controller.target, seconds=60, fps=30)
    assert result["elapsed_seconds"] == 0
    assert result["error"] == "RuntimeError:"+("CONTINUOUS_VISUAL_HEALTH_REJECTED" if failure == "admission" else "CAPTURE_DEVICE_LOST")
    assert not result["completed_duration"] and result["unique_received_frames"] == 0
    for key in ("received_fps", "scene_state_cycles_per_second", "resident_cpu_percent_one_core", "raw_payload_mib_per_second"):
        assert result[key] is None
    assert result["capture_delta"]["unique_frames"] == 0  # No fabricated negative baseline counters.
    assert controller.released == [controller.subscriptions[0]["consumer_id"]]
    assert counters.closed


def test_measurement_final_read_and_cleanup_failure_do_not_mask_admission_failure(measurement_controller):
    measurement, controller, _, counters = measurement_controller
    controller.cleanup_error = controller.after_error = True
    result = measurement.measure(controller, controller.target, seconds=60, fps=30)
    assert result["error"].startswith("RuntimeError:CONTINUOUS_VISUAL_HEALTH_REJECTED")
    assert "cleanup:RuntimeError:UNSUBSCRIBE_UNCONFIRMED" in result["error"]
    assert "environment_after:RuntimeError:RESIDENT_CONNECTION_LOST" in result["error"]
    assert result["scene_state_cycles"] is None and result["environment_after"] is None
    assert not result["completed_duration"] and counters.closed


def test_measurement_positive_elapsed_retains_actual_rate_calculation(measurement_controller):
    measurement, controller, clock, _ = measurement_controller
    original = controller.authoritative_visual_subscribe
    def delayed_rejection(**payload):
        if "continuous_fps" in payload:
            clock.now += 2
        return original(**payload)
    controller.authoritative_visual_subscribe = delayed_rejection
    result = measurement.measure(controller, controller.target, seconds=60, fps=30)
    assert result["elapsed_seconds"] == 2
    assert result["scene_state_cycles_per_second"] == 2
    assert result["resident_cpu_percent_one_core"] == 50
    assert result["received_fps"] == result["raw_payload_mib_per_second"] == 0
    assert result["timestamp_fps"] is None and not result["completed_duration"]


def test_measurement_old_resident_fails_before_subscribe_and_main_saves_diagnostic(measurement_controller, monkeypatch, tmp_path):
    import json
    measurement, controller, _, counters = measurement_controller
    controller.capability = False
    monkeypatch.setattr(measurement, "ROOT", tmp_path)
    monkeypatch.setattr(measurement, "KoyoriDesktopShellController", lambda **_: controller)
    monkeypatch.setattr(measurement.sys, "argv", ["measure_vf1", "--seconds", "1", "--scenarios", "1"])
    assert measurement.main() == 1
    reports = list((tmp_path/"runs"/"vf1_continuous_visual").glob("*.json"))
    assert len(reports) == 1
    report = json.loads(reports[0].read_text(encoding="utf-8"))["scenarios"][0]
    assert "VF1_CONTINUOUS_VISUAL_UNAVAILABLE" in report["error"]
    assert "PID 123" in report["error"] and "重启 Resident" in report["error"]
    assert not report["completed_duration"] and "received_fps" not in report
    assert not controller.subscriptions and not counters.closed  # No process handle was opened.


@pytest.mark.parametrize("index", [0, 1])
def test_owner_manifest_projection_pixels_and_vf1_measurement_share_continuous_truth(resident_live, index):
    from tools.measure_vf1_authorized_continuous_visual import measure
    f = resident_live
    target = (f.first, f.second)[index]
    f.grab.color = ((37, 89, 173), (193, 47, 11))[index]
    _start_resident(f, target)
    current = f.controller.window_target_status()
    result = measure(f.controller, current, seconds=.4, fps=30)
    assert result["error"] == "" and result["completed_duration"]
    assert result["unique_received_frames"] >= 4
    assert result["successfully_read_frames"] >= result["unique_received_frames"]
    assert result["poll_reason_counts"]["DATA_PLANE_READ_OK"] == result["successfully_read_frames"]
    assert result["scene_state_cycles_per_second"] < 10
    assert all(frame["width"] == target.client_rect.width and frame["height"] == target.client_rect.height
        and frame["metadata"]["continuous_visual"] is True
        and frame["metadata"]["product_window_target_lease_id"] == current["runtime_lease"]["lease_id"]
        for frame in result["frames"])
    layers = result["publication_layers"]
    for layer in ("projection", "shared_plane"):
        assert layers[layer]["publish_count"] >= result["unique_received_frames"]
    assert layers["producer"]["unique_frames"] >= result["unique_received_frames"]
    assert layers["consumer"]["eligible_unique"] == result["unique_received_frames"]
    assert result["capture_before_release"]["shared_latest"]["descriptor_published"] is True
    assert not result["after_release"]["continuous_visual"]["active"]
    consumer_id = result["release"]["consumer_id"]
    assert consumer_id not in f.plane.snapshot()["subscribers"]
    assert result["release"]["buffer_capacity_bytes"] == 0
    assert f.host.health().active_run_id == ""
    client = AuthoritativeVisualLiveClient(f.controller, consumer_id="cross-layer-source-check")
    try:
        client.start()
        valid = client.poll_latest(window_target=current)
        assert valid.updated and bytes(valid.buffer[:3]) == bytes(f.grab.color)
        wrong_lease = {**current, "runtime_lease": {**current["runtime_lease"], "lease_id": "foreign-lease"}}
        assert client.poll_latest(window_target=wrong_lease).reason == "LIVE_CANVAS_TARGET_MISMATCH"
        switched = f.controller.bind_window_target_selected(hwnd=(f.second, f.first)[index].hwnd)
        wait_until(lambda: f.owner.snapshot().get("latest_projection", {}).get("frame", {}).get("metadata", {})
            .get("product_window_target_profile_id") == switched["active_profile_id"])
        assert client.poll_latest(window_target=current).reason == "LIVE_CANVAS_TARGET_MISMATCH"
    finally:
        client.stop()
    assert client.buffer_capacity_bytes == 0 and not client.snapshot()["last_frame_id"]


def test_untrusted_metadata_cannot_promote_normal_frame_and_release_clears_local_refs(capture_owner):
    from automation_studio.authoritative_visual_handoff import frame_descriptor_from_manifest
    from automation_studio.authoritative_visual_projection import AuthoritativeVisualProjectionError
    from tests.test_gameplay_live_canvas_a04_readonly_subscriber import _CoordinatorController
    from tools.measure_vf1_authorized_continuous_visual import continuous_frame_exclusion_reason
    session, producer, handoff = capture_owner
    producer.extra_metadata["continuous_visual"] = True
    event = session.capture_once()
    raw = session.bus.latest()
    assert raw.continuous_visual is False
    manifest = event.frame_manifest
    assert manifest["continuous_visual"] is False and manifest["metadata"]["continuous_visual"] is False
    manifest["metadata"]["continuous_visual"] = True  # Even a forged mapping is not typed provenance.
    assert frame_descriptor_from_manifest(manifest).continuous_visual is False
    assert handoff.publish_resident_scene_state({"perception": {"frame_manifest": manifest}}, "recorded-session").accepted
    client = AuthoritativeVisualLiveClient(_CoordinatorController(handoff), consumer_id="noncontinuous-reader")
    try:
        client.start()
        frame = client.poll_latest()
        assert frame.updated and bytes(frame.buffer[:raw.byte_size]) == raw.payload
        assert continuous_frame_exclusion_reason(frame.projection["frame"], raw.captured_at_monotonic-1) == "NOT_OWNER_CONFIRMED_CONTINUOUS_VISUAL"
        with pytest.raises(ValueError, match="BOOL_REQUIRED"):
            replace(raw, continuous_visual="True")
        with pytest.raises(AuthoritativeVisualProjectionError, match="CONTINUOUS_BOOL_REQUIRED"):
            frame_descriptor_from_manifest({**manifest, "continuous_visual": 1})
    finally:
        client.stop()
    assert not client.snapshot()["last_frame_id"] and not client.snapshot()["last_authority_epoch"]
    assert client.buffer_capacity_bytes == 0 and client._reader._shm is None
    assert "noncontinuous-reader" not in handoff.data_plane.snapshot()["subscribers"]
    handoff.release_resident()
    assert handoff.snapshot()["latest_projection"] == {} and not handoff.snapshot()["resident_writer_present"]


@pytest.mark.parametrize("fault", ["marker", "pixel_ref", "descriptor"])
def test_measurement_reports_each_broken_layer_instead_of_silent_zero_frames(resident_live, monkeypatch, fault):
    import automation_studio.authoritative_visual_handoff as adapters
    from automation_studio.authoritative_visual_projection import AuthoritativeVisualProjectionError
    from tools.measure_vf1_authorized_continuous_visual import measure
    f = resident_live
    _start_resident(f, f.first)
    original = adapters.frame_descriptor_from_manifest
    def broken_edge(manifest):
        if manifest.get("continuous_visual") is True:
            if fault == "descriptor":
                raise AuthoritativeVisualProjectionError("RECORDED_DESCRIPTOR_REJECTED")
            descriptor = original(manifest)
            return replace(descriptor, **({"continuous_visual": False} if fault == "marker" else {"payload_ref": ""}))
        return original(manifest)
    monkeypatch.setattr(adapters, "frame_descriptor_from_manifest", broken_edge)
    result = measure(f.controller, f.controller.window_target_status(), seconds=.35, fps=30)
    assert "NO_ELIGIBLE_CONTINUOUS_FRAMES" in result["error"] and not result["completed_duration"]
    assert result["unique_received_frames"] == 0
    assert result["publication_layers"]["producer"]["unique_frames"] >= 3
    assert result["publication_layers"]["shared_plane"]["publish_count"] >= 3
    if fault == "marker":
        assert result["read_but_ineligible_counts"]["NOT_OWNER_CONFIRMED_CONTINUOUS_VISUAL"] >= 3
        assert result["successfully_read_frames"] >= 3
    elif fault == "pixel_ref":
        assert result["poll_reason_counts"]["LIVE_CANVAS_NO_PIXEL_REF"] >= 1
    else:
        latest = result["capture_before_release"]["shared_latest"]
        assert latest["accepted"] is True and latest["descriptor_published"] is False
        assert "RECORDED_DESCRIPTOR_REJECTED" in latest["descriptor_reason"]
    assert not result["after_release"]["continuous_visual"]["active"]
