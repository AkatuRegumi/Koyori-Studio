from __future__ import annotations

from pathlib import Path
import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
import threading
import time

import pytest

from automation_studio.authoritative_visual_data_plane import SharedLatestFrameDataPlane
from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.unified_perception import UnifiedPerceptionSceneSource, ObserverRuntimeRegistry, ObserverResult


ROOT = Path(__file__).resolve().parents[1]


class _NeverReacquireCaptureSession:
    def __init__(self) -> None:
        self.acquire_latest_calls = 0

    def acquire_latest(self):
        self.acquire_latest_calls += 1
        raise AssertionError("paired visual path must not reacquire latest frame")


class _PairedSceneSource:
    def __init__(self) -> None:
        self.capture_session = _NeverReacquireCaptureSession()
        self.paired_calls = 0

    def provider_with_detached_frame(self):
        self.paired_calls += 1
        manifest = {
            "frame_id": "frame-42",
            "materialization_id": "materialization-1",
            "coordinate_space": "window_client",
        }
        return (
            {
                "ok": True,
                "scene_state": {
                    "fresh": True,
                    "frame_id": "frame-42",
                    "coordinate_space": "window_client",
                    "perception": {"frame_manifest": dict(manifest)},
                },
            },
            {
                "frame_manifest": dict(manifest),
                "payload": bytes([1, 2, 3, 4, 5, 6]),
                "pixel_format": "RGB",
                "content_size": (2, 1),
            },
        )


class _Runtime:
    def __init__(self) -> None:
        self.scene_source = _PairedSceneSource()


def test_resident_exact_visual_pair_uses_observation_owned_frame_copy() -> None:
    runtime = _Runtime()
    context = ResidentEnvironmentContext(session_factory=lambda _path, _session_id: runtime)

    scene, detached = context._observe_runtime_with_detached_visual_frame(
        runtime,
        session_id="session-1",
        detached_at_ms=1234,
    )

    assert scene["frame_id"] == "frame-42"
    assert detached.ok is True
    assert detached.reason == "VISUAL_FRAME_OK"
    assert detached.observation_session_id == "session-1"
    assert detached.frame_manifest["frame_id"] == "frame-42"
    assert detached.payload == bytes([1, 2, 3, 4, 5, 6])
    assert runtime.scene_source.paired_calls == 1
    assert runtime.scene_source.capture_session.acquire_latest_calls == 0


def test_unified_perception_pairing_copies_frame_before_post_inference_reacquire() -> None:
    source = (ROOT / "automation_studio" / "unified_perception.py").read_text(
        encoding="utf-8"
    )
    environment = (
        ROOT / "automation_studio" / "resident_environment_context.py"
    ).read_text(encoding="utf-8")

    assert "def provider_with_detached_frame(" in source
    provider_start = source.index("def provider_with_detached_frame(")
    provider_end = source.index("def provider(", provider_start)
    provider_method = source[provider_start:provider_end]
    assert "self.observe_scene_state(_detached_frame_sink=detached, require_fresh_frame=True)" in provider_method
    assert "self.observe(_detached_frame_sink=detached)" not in provider_method
    assert '"payload": bytes(getattr(frame, "payload", b"") or b"")' in source
    assert '"frame_manifest": dict(frame_manifest)' in source

    paired_method = environment.index(
        "def _observe_runtime_with_detached_visual_frame("
    )
    fallback_acquire = environment.index(
        "detached = self._detach_frame_from_runtime(",
        paired_method,
    )
    paired_call = environment.index(
        "paired = getattr(scene_source, \"provider_with_detached_frame\", None)",
        paired_method,
    )
    assert paired_call < fallback_acquire
    assert "Product UnifiedPerceptionSceneSource exposes the paired seam above" in environment


def test_visual_pairing_does_not_weaken_global_frame_freshness_or_add_capture() -> None:
    source = (ROOT / "automation_studio" / "unified_perception.py").read_text(
        encoding="utf-8"
    )
    environment = (
        ROOT / "automation_studio" / "resident_environment_context.py"
    ).read_text(encoding="utf-8")

    # The normal capture session freshness gate remains intact.
    assert "max_age_ms=float(self.profile.frame_max_age_ms)" in source
    # VF1 makes capture admission and lease acquisition atomic at the existing
    # Capture Owner. Separate calls here would reintroduce the interleaving race.
    cycle = source[
        source.index("def _observe_cycle_snapshot("):
        source.index("def observe(", source.index("def _observe_cycle_snapshot("))
    ]
    assert cycle.count("self.capture_session.capture_and_acquire()") == 1
    assert "self.capture_session.capture_once()" not in cycle
    assert "self.capture_session.acquire_latest()" not in cycle
    assert "validate_lease(lease, expected_manifest=frame_manifest)" in cycle
    assert 'self.capture_session.release_lease(lease.lease_id, "unified_perception_cycle_complete")' in cycle

    # Pairing is a CPU copy from the already-owned lease, not a retry capture,
    # second producer, or freshness-policy relaxation.
    assert "_detached_frame_sink" in source
    assert "capture_once()" not in environment[
        environment.index("def _observe_runtime_with_detached_visual_frame("):
        environment.index("def _invalidate_cached_observation_truth_locked(")
    ]


SCENES = [((8, 6), (21, 87, 143)), ((13, 9), (171, 59, 17))]


class _RecordedPixels:
    """Replace only the OS capture boundary; use the real owner and FrameBus."""
    def __init__(self, size, color):
        self.size, self.color = size, color
        self.calls = self.active = self.max_active = 0
        self.failure = ""

    def payload(self, frame_id):
        rgb = bytes((value + frame_id) % 256 for value in self.color)
        return rgb * self.size[0] * self.size[1]

    def __call__(self, *, frame_id, region):
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.failure == "provider":
                raise RuntimeError("recorded capture unavailable")
            width, height = self.size
            return FrameSnapshot(
                width=width, height=height, pixel_format="RGB", bytes_per_line=width * 3,
                data=self.payload(frame_id), frame_id=frame_id, source="recorded_window",
                provider_id="recorded_pairing", coordinate_space="window_client",
                region=(0, 0, width, height), metadata={
                    "captured_at_monotonic": time.monotonic() - (5 if self.failure == "stale" else 0),
                    "window_generation": 1, "materialization_id": "pairing-session",
                    "product_window_target_profile_id": f"window-{width}-{height}",
                    "product_window_target_lease_id": f"lease-{width}-{height}",
                },
            )
        finally:
            self.active -= 1


@contextmanager
def _real_pairing_source(scene, observer=None):
    producer = _RecordedPixels(*scene)
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    plane.subscribe("pairing.visual")
    handoff = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    observers = [] if observer is None else [{
        "observer_id": "observed_region", "observer_type": "rgb_color_region", "enabled": True,
        "params": {"target_rgb": [21, 87, 143], "tolerance": 5, "min_pixels": 1},
        "output": {"entity_role": "target", "entity_id": "observed_region"},
    }]
    source = UnifiedPerceptionSceneSource(
        profile={"schema_version": "unified_perception_profile_v0_2", "source_id": "pairing-source",
                 "observation_mode": "observer_scene" if observers else "frame_probe_only",
                 "coordinate_space": "window_client", "frame_max_age_ms": 1000,
                 "event_ttl_ms": 1000, "state_ttl_ms": 1000, "observers": observers},
        capture_provider=producer, run_id="pairing-session", backend_id="recorded_pairing",
        observer_registry=ObserverRuntimeRegistry(handlers={"rgb_color_region": observer}) if observer else None,
        frame_data_plane_publisher=handoff.frame_data_plane_publisher_for_resident_session("pairing-session"),
    )
    try:
        yield source, producer
    finally:
        source.close()
        handoff.close()


def _observe_pair(source):
    context = ResidentEnvironmentContext(session_factory=lambda _path, _id: None)
    return context._observe_runtime_with_detached_visual_frame(
        SimpleNamespace(scene_source=source), session_id="pairing-session", detached_at_ms=1234,
    )


@pytest.mark.parametrize("scene", SCENES)
def test_atomic_observation_detaches_exact_lease_once_and_releases(scene, monkeypatch):
    with _real_pairing_source(scene) as (source, producer):
        session = source.capture_session
        atomic = session.capture_and_acquire
        captured = []
        def record_atomic(**kwargs):
            assert kwargs == {"require_fresh_frame": True}
            result = atomic(**kwargs)
            captured.append(result)
            return result
        monkeypatch.setattr(session, "capture_and_acquire", record_atomic)
        state, detached = _observe_pair(source)
        event, lease, reason = captured[0]
        assert len(captured) == producer.calls == producer.max_active == 1
        assert event.ok and reason == "acquired" and detached.ok and state["fresh"]
        assert event.frame_id == detached.frame_manifest["frame_id"] == int(state["frame_id"])
        assert detached.frame_manifest == state["perception"]["frame_manifest"]
        assert detached.payload == producer.payload(event.frame_id)
        assert detached.frame_manifest["metadata"]["product_window_target_lease_id"] == f"lease-{scene[0][0]}-{scene[0][1]}"
        assert lease.released and session.active_lease_count == 0
        assert session.lease_acquire_count == session.lease_release_count == 1


@pytest.mark.parametrize("scene", SCENES)
def test_competing_capture_cannot_replace_atomic_lease_or_paired_pixels(scene, monkeypatch):
    with _real_pairing_source(scene) as (source, producer):
        session = source.capture_session
        acquire, atomic = session.acquire_latest, session.capture_and_acquire
        attempted, finished = threading.Event(), threading.Event()
        competing, captured = [], []
        def capture_elsewhere():
            attempted.set()
            competing.append(session.capture_once())
            finished.set()
        thread = threading.Thread(target=capture_elsewhere)
        def acquire_with_competitor():
            thread.start()
            assert attempted.wait(1)
            assert not finished.is_set()  # The real Owner lock is still held.
            return acquire()
        def pin_then_allow_competitor(**kwargs):
            assert kwargs == {"require_fresh_frame": True}
            result = atomic(**kwargs)
            captured.append(result)
            assert finished.wait(1)  # Newer frame arrives before inference/detach.
            return result
        monkeypatch.setattr(session, "acquire_latest", acquire_with_competitor)
        monkeypatch.setattr(session, "capture_and_acquire", pin_then_allow_competitor)
        try:
            state, detached = _observe_pair(source)
        finally:
            thread.join(timeout=1)
        assert not thread.is_alive() and competing[0].ok
        assert captured[0][0].frame_id == int(state["frame_id"]) == detached.frame_manifest["frame_id"]
        assert session.bus.latest().frame_id > int(state["frame_id"])
        assert detached.payload == producer.payload(int(state["frame_id"]))
        assert producer.calls == 2 and producer.max_active == 1
        assert session.lease_acquire_count == session.lease_release_count == 1
        assert session.active_lease_count == 0


@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize("failure", ["provider", "stale", "generation", "stop", "observer", "cancel"])
def test_atomic_observation_failure_or_cancellation_never_leaks_or_commits(scene, failure, monkeypatch):
    def observer(frame, profile):
        if failure == "observer":
            raise RuntimeError("recorded inference failure")
        if failure == "cancel":
            raise asyncio.CancelledError("observation cancelled")
        return ObserverResult(matched=False, observer_id=profile.observer_id,
                              observer_type=profile.observer_type, output=profile.output, reason="absent")
    with _real_pairing_source(scene, observer if failure in {"observer", "cancel"} else None) as (source, producer):
        session = source.capture_session
        producer.failure = failure
        if failure == "generation":
            acquire = session.acquire_latest
            def invalidate_lease():
                result = acquire()
                session.reset_device_generation("source revoked while lease held")
                return result
            monkeypatch.setattr(session, "acquire_latest", invalidate_lease)
        if failure == "stop":
            capture = session.capture_once
            def stop_after_capture(**kwargs):
                assert kwargs == {"require_fresh_frame": True}
                result = capture(**kwargs)
                session.stop("observation cancelled before acquire")
                return result
            monkeypatch.setattr(session, "capture_once", stop_after_capture)
        expected = asyncio.CancelledError if failure == "cancel" else RuntimeError
        reason = {
            "provider": "recorded capture unavailable", "stale": "expired",
            "generation": "CAPTURE_SOURCE_LEASE_INVALIDATED_BEFORE_COMMIT: lease_not_owned_by_session",
            "stop": "session_status=stopped",
            "observer": "recorded inference failure", "cancel": "observation cancelled",
        }[failure]
        with pytest.raises(expected, match=reason):
            _observe_pair(source)
        assert source.last_scene_state == {}
        assert producer.calls == 1 and producer.max_active == 1
        assert session.active_lease_count == 0
        summary = session.summary()
        # Generation invalidation is a distinct terminal lease fact, not a
        # successful consumer release. Both must retire the pinned payload.
        assert session.lease_acquire_count == session.lease_release_count + summary["lease_invalidation_count"]
        assert summary["retained_lease_record_count"] == 0
        assert summary["retained_lease_payload_bytes"] == 0


@pytest.mark.parametrize("scene", SCENES)
def test_continuous_observation_uses_same_producer_fresh_barrier_and_exact_pair(scene):
    with _real_pairing_source(scene) as (source, producer):
        session = source.capture_session
        session.request_continuous("pairing.visual", fps=30, duration_s=3,
                                   admission_guard=lambda: {"admitted": True})
        deadline = time.monotonic() + 2
        while session.continuous_snapshot()["unique_frames"] < 2 and time.monotonic() < deadline:
            time.sleep(.005)
        assert session.continuous_snapshot()["unique_frames"] >= 2
        before = time.monotonic()
        state, detached = _observe_pair(source)
        assert detached.ok and detached.frame_manifest == state["perception"]["frame_manifest"]
        assert detached.frame_manifest["captured_at_monotonic"] > before
        assert detached.payload == producer.payload(int(state["frame_id"]))
        assert source.cycle_count == 1 and producer.max_active == 1
        assert session.active_lease_count == 0
        session.release_continuous("pairing.visual")
        assert not session.continuous_snapshot()["worker_alive"]


def test_legacy_unpaired_scene_source_is_the_only_reacquire_fallback():
    scene = SCENES[0]
    with _real_pairing_source(scene) as (source, producer):
        legacy = SimpleNamespace(provider=source.provider, capture_session=source.capture_session)
        state, detached = _observe_pair(legacy)
        assert producer.calls == 1 and detached.ok
        assert int(state["frame_id"]) == detached.frame_manifest["frame_id"]
        assert source.capture_session.lease_acquire_count == source.capture_session.lease_release_count == 2
        assert source.capture_session.active_lease_count == 0
