from __future__ import annotations

"""Experiment B: Tinycorder #447 source-frame stall freshness & FlashCUA shared-memory slow consumer.

Verifies two critical real-time perception invariants on Koyori's real owners
(CaptureBackendV2Session, LatestOnlyFrameBus, UnifiedPerceptionSceneSource,
SharedLatestFrameDataPlane, SharedLatestFrameReader):

B1 (Tinycorder #447 — Delivered FPS vs Distinct Source Frames):
    Under simulated GPU/render contention where capture polls at 60 Hz while
    the numbered source only produces 36 distinct frames, CaptureBackendV2Session
    separately accounts delivered_frames, distinct_source_frames, duplicate_source_frames,
    duplicate_ratio, and bounded P50/P95/Max frame ages.

B2 (Tinycorder #447 — Source Stall Must Expire SceneState Freshness):
    When the source stops updating while capture keeps returning copies of the
    frozen frame with fresh wall-clock timestamps, max_source_stall_ms fails
    closed (source_frame_stalled), discards the stale bus slot so SceneState
    cannot report fresh=True, and recovers immediately when a genuinely new
    source frame arrives.

B3 (FlashCUA — Shared-Memory Slow Semantic Consumer Coexistence):
    A slow semantic observer (~100 ms/read) reading latest-only frames via OS
    shared memory (SharedLatestFrameDataPlane + SharedLatestFrameReader) using
    a single reusable consumer buffer never queues frames, never leaks memory,
    rejects torn reads via seqlock, and does NOT backpressure the fast hot-path
    observer consuming CaptureSession / FrameBus.
"""

import struct
import threading
import time
from typing import Any

import pytest

from automation_studio.authoritative_visual_data_plane import (
    DATA_PLANE_READ_OK,
    DATA_PLANE_SLOT_STALE_OR_BUSY,
    SharedLatestFrameDataPlane,
    SharedLatestFrameReader,
)
from automation_studio.capture_backend_v2_runtime import (
    CaptureBackendV2Config,
    CaptureBackendV2Session,
)
from automation_studio.runtime_plan.capture_contract import (
    FrameSnapshot as HeadlessFrameSnapshot,
)
from automation_studio.unified_perception import (
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)


_FRAME_HEADER = struct.Struct("<II")  # magic, source_frame_number
_FRAME_MAGIC = 0x4B4F5931  # "KOY1"


def _encode_numbered_rgb_frame(
    source_frame_no: int,
    *,
    width: int = 160,
    height: int = 90,
) -> bytes:
    """Encode an unmistakable per-frame-numbered RGB payload (pixel-verifiable)."""
    total = width * height * 3
    buf = bytearray(total)
    # Encode frame number in the first 8 bytes AND vary a stripe of pixels
    # so both exact header decoding and visual observers see distinct content.
    _FRAME_HEADER.pack_into(buf, 0, _FRAME_MAGIC, int(source_frame_no))
    r = (source_frame_no * 37 + 40) % 251
    g = (source_frame_no * 73 + 80) % 251
    b = (source_frame_no * 113 + 120) % 251
    # Paint top-left 16x16 indicator block with this frame's signature color.
    for y in range(min(16, height)):
        row_start = y * width * 3
        for x in range(min(16, width)):
            idx = row_start + x * 3
            if idx >= 8:
                buf[idx] = r
                buf[idx + 1] = g
                buf[idx + 2] = b
    # Put trailing marker at the tail so any torn mid-copy read is detectable!
    _FRAME_HEADER.pack_into(buf, total - 8, _FRAME_MAGIC, int(source_frame_no))
    return bytes(buf)


def _decode_numbered_rgb_frame(buf: bytes | bytearray | memoryview, size: int) -> tuple[int, int]:
    head_magic, head_no = _FRAME_HEADER.unpack_from(buf, 0)
    tail_magic, tail_no = _FRAME_HEADER.unpack_from(buf, size - 8)
    assert head_magic == _FRAME_MAGIC and tail_magic == _FRAME_MAGIC
    return int(head_no), int(tail_no)


def test_b1_tinycorder_delivered_vs_distinct_source_frame_accounting() -> None:
    """Simulate 60 capture polls over a GPU-contended 36-frame numbered source."""
    clock = [5000.0]
    # Map 60 capture ticks onto 36 distinct source frame numbers (floor(i * 36 / 60) + 1)
    schedule = [(i * 36) // 60 + 1 for i in range(60)]
    payload_cache = {num: _encode_numbered_rgb_frame(num) for num in set(schedule)}
    step = {"i": 0}

    def provider(*, frame_id: int, region: Any = None) -> HeadlessFrameSnapshot:
        idx = step["i"]
        step["i"] += 1
        clock[0] += 1.0 / 60.0  # 60 Hz capture polling
        src_no = schedule[idx]
        # Deliberately omit source_sequence to test pixel-content liveness tracking
        # (exactly like MSS / DXGI duplicate texture readback under GPU contention).
        return HeadlessFrameSnapshot(
            frame_id=int(frame_id),
            width=160,
            height=90,
            pixel_format="RGB",
            bytes_per_line=160 * 3,
            data=payload_cache[src_no],
            coordinate_space="screen",
            region=(0, 0, 160, 90),
            captured_at_monotonic=clock[0] - 0.004,  # 4 ms capture age
            source="tinycorder_numbered_host",
            provider_id="injected_gpu_contention",
        )

    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="tinycorder_b1_backend",
            max_age_ms=250.0,
            coordinate_space="screen",
            provider_mode="injected",
            allow_real_capture=True,
            track_source_liveness=True,
        ),
        capture_provider=provider,
        product_clock=lambda: clock[0],
    )
    assert session.start().ok
    try:
        decoded_numbers: list[int] = []
        for _ in range(60):
            event, lease, _reason = session.capture_and_acquire()
            assert event.ok and lease is not None
            head_no, tail_no = _decode_numbered_rgb_frame(lease.frame.payload, len(lease.frame.payload))
            assert head_no == tail_no
            decoded_numbers.append(head_no)
            lease.release("b1_read_done")

        metrics = session.frame_delivery_metrics()
        assert metrics["delivered_frames"] == 60
        assert metrics["distinct_source_frames"] == 36
        assert metrics["duplicate_source_frames"] == 24
        assert abs(metrics["duplicate_ratio"] - (24.0 / 60.0)) < 1e-6
        assert len(set(decoded_numbers)) == 36
        assert metrics["frame_age_sample_count"] == 60
        assert 3.5 <= metrics["frame_age_p50_ms"] <= 4.5
        assert 3.5 <= metrics["frame_age_p95_ms"] <= 4.5
    finally:
        session.stop()


def test_b2_stalled_source_expires_scene_state_freshness_and_recovers() -> None:
    """When source frames freeze while capture keeps returning copies with fresh wall
    clocks, max_source_stall_ms must expire SceneState freshness fail-closed and
    recover immediately once a genuinely new source frame arrives.
    """
    clock = [6000.0]
    current_source_frame = {"num": 1}
    payloads = {n: _encode_numbered_rgb_frame(n) for n in range(1, 10)}

    def provider(*, frame_id: int, region: Any = None) -> HeadlessFrameSnapshot:
        clock[0] += 0.040  # 25 Hz capture polling (40 ms/tick)
        # Provider stamps fresh wall-clock monotonic timestamp even when source froze!
        return HeadlessFrameSnapshot(
            frame_id=int(frame_id),
            width=160,
            height=90,
            pixel_format="RGB",
            bytes_per_line=160 * 3,
            data=payloads[current_source_frame["num"]],
            coordinate_space="screen",
            region=(0, 0, 160, 90),
            captured_at_monotonic=clock[0],
            source="tinycorder_stall_host",
            provider_id="injected_stall_test",
        )

    profile = UnifiedPerceptionProfile.from_dict(
        {
            "source_id": "b2_stall_source",
            "coordinate_space": "screen",
            "frame_max_age_ms": 250,
            "event_ttl_ms": 200,
            "diagnostics": {
                "track_source_liveness": True,
                "max_source_stall_ms": 100.0,
            },
            "observers": [
                {
                    "observer_id": "obs_indicator",
                    "observer_type": "rgb_region_coverage",
                    "params": {
                        "sample_region": {"x": 4, "y": 4, "width": 8, "height": 8},
                        "target_rgb": [0, 0, 0],
                        "tolerance": 255,
                    },
                    "output": {"kind": "scalar_measurement", "scene_path": "measurements.alive"},
                }
            ],
        }
    )
    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=provider,
        run_id="b2_stall_run",
        backend_id="tinycorder_b2_backend",
        product_clock=lambda: clock[0],
    )
    session = source.capture_session
    assert session is not None
    try:
        # Phase 1: Source advances normally -> SceneState is fresh.
        for num in (1, 2, 3):
            current_source_frame["num"] = num
            scene = source.observe_scene_state()
            assert scene["fresh"] is True
            assert scene["perception"]["frame_manifest"]["metadata"]["source_content_changed"] == "true"

        # Phase 2: Source freezes at frame #3 while capture keeps ticking (+40ms, +80ms, +120ms).
        # At +40ms and +80ms it is still within max_source_stall_ms=100ms, carrying honest source age.
        scene_dup1 = source.observe_scene_state()
        assert scene_dup1["perception"]["frame_manifest"]["metadata"]["source_content_changed"] == "false"
        scene_dup2 = source.observe_scene_state()
        assert scene_dup2["perception"]["frame_manifest"]["metadata"]["source_content_changed"] == "false"

        # At +120ms (> max_source_stall_ms=100ms): MUST fail closed with source_frame_stalled!
        with pytest.raises(RuntimeError, match="source_frame_stalled"):
            source.observe_scene_state()

        metrics = session.frame_delivery_metrics()
        assert metrics["source_stall_rejections"] >= 1
        assert metrics["consecutive_duplicate_frames"] == 3
        assert session._bus.latest() is None  # Stale bus slot was discarded!

        # Phase 3: Source unfreezes and produces frame #4 -> recovers immediately!
        current_source_frame["num"] = 4
        recovered = source.observe_scene_state()
        assert recovered["fresh"] is True
        assert recovered["perception"]["frame_manifest"]["metadata"]["source_content_changed"] == "true"
        assert session.frame_delivery_metrics()["consecutive_duplicate_frames"] == 0
    finally:
        session.stop()


def test_b3_flashcua_shared_memory_slow_semantic_consumer_does_not_backpressure_hot_path() -> None:
    """Fast hot-path observer + slow semantic consumer (~60ms/read) sharing
    SharedLatestFrameDataPlane:
    - Slow consumer reads latest-only into one reusable bytearray (zero queue growth).
    - Seqlock guarantees zero torn/corrupted frames.
    - Producer & fast hot-path observer are never blocked by the slow consumer.
    """
    width, height = 320, 180
    frame_bytes = width * height * 3
    payloads = [_encode_numbered_rgb_frame(n, width=width, height=height) for n in range(1, 65)]

    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=frame_bytes + 4096)
    writer = plane.activate_writer(authority_epoch=1, writer_id="b3_producer")
    plane.subscribe("slow_semantic_vlm_consumer")

    latest_ref_lock = threading.Lock()
    latest_ref_state = {"ref": ""}

    def publish_to_plane(bus_frame: Any) -> dict[str, Any]:
        result = plane.publish_frame(writer, bus_frame)
        if result.accepted:
            with latest_ref_lock:
                latest_ref_state["ref"] = result.payload_ref
        return result.to_dict()

    frame_counter = {"n": 0}

    def provider(*, frame_id: int, region: Any = None) -> HeadlessFrameSnapshot:
        idx = frame_counter["n"] % len(payloads)
        frame_counter["n"] += 1
        now = time.monotonic()
        return HeadlessFrameSnapshot(
            frame_id=int(frame_id),
            width=width,
            height=height,
            pixel_format="RGB",
            bytes_per_line=width * 3,
            data=payloads[idx],
            coordinate_space="screen",
            region=(0, 0, width, height),
            captured_at_monotonic=now,
            source="flashcua_shm_host",
            provider_id="injected_shm_bench",
            metadata={"source_sequence": frame_counter["n"]},
        )

    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="flashcua_b3_backend",
            max_age_ms=500.0,
            coordinate_space="screen",
            provider_mode="injected",
            allow_real_capture=True,
            track_source_liveness=True,
        ),
        capture_provider=provider,
        frame_data_plane_publisher=publish_to_plane,
    )
    assert session.start().ok

    stop_slow = threading.Event()
    slow_stats: dict[str, Any] = {
        "ok_reads": 0,
        "transient_contention": 0,
        "torn_frames": 0,
        "decoded_numbers": [],
    }

    def slow_semantic_worker() -> None:
        reader = SharedLatestFrameReader()
        reusable_buf = bytearray(frame_bytes)
        try:
            while not stop_slow.is_set():
                with latest_ref_lock:
                    ref = latest_ref_state["ref"]
                if not ref:
                    time.sleep(0.002)
                    continue
                res = reader.read_latest_into(ref, reusable_buf)
                if res.ok and res.reason == DATA_PLANE_READ_OK:
                    head_no, tail_no = _decode_numbered_rgb_frame(reusable_buf, res.payload_byte_size)
                    if head_no != tail_no:
                        slow_stats["torn_frames"] += 1
                    slow_stats["ok_reads"] += 1
                    slow_stats["decoded_numbers"].append(head_no)
                    # Simulate slow VLM semantic inference (~55 ms) — must NOT stall producer!
                    time.sleep(0.055)
                elif res.reason == DATA_PLANE_SLOT_STALE_OR_BUSY and res.transient:
                    slow_stats["transient_contention"] += 1
                else:
                    time.sleep(0.002)
        finally:
            reader.close()

    slow_thread = threading.Thread(target=slow_semantic_worker, daemon=True)
    slow_thread.start()
    try:
        fast_cycle_durations_ms: list[float] = []
        for _ in range(48):
            t0 = time.perf_counter()
            event, lease, _reason = session.capture_and_acquire()
            assert event.ok and lease is not None
            # Simulate fast local YOLO / hot observer consuming the leased frame (~2 ms).
            head_no, tail_no = _decode_numbered_rgb_frame(lease.frame.payload, len(lease.frame.payload))
            assert head_no == tail_no
            lease.release("fast_hot_done")
            fast_cycle_durations_ms.append((time.perf_counter() - t0) * 1000.0)
            time.sleep(0.004)
    finally:
        stop_slow.set()
        slow_thread.join(timeout=2.0)
        plane.deactivate_writer(writer)
        plane.unsubscribe("slow_semantic_vlm_consumer")
        snap = plane.snapshot()
        plane.close()
        session.stop()

    # 1. Slow consumer read valid latest frames and skipped stale intermediate ones (latest-only, no queue).
    assert slow_stats["ok_reads"] >= 2
    assert slow_stats["torn_frames"] == 0
    assert slow_stats["ok_reads"] < 48  # Skipped intermediate frames instead of queuing all 48!
    assert slow_stats["decoded_numbers"] == sorted(slow_stats["decoded_numbers"])
    # 2. Shared memory remained strictly fixed-capacity with zero frame queue.
    assert snap["frame_queue_depth"] == 0
    assert snap["subscriber_queue_count"] == 0
    assert snap["allocated_bytes"] == snap["maximum_allocated_bytes"]
    # 3. Fast hot-path cycles were NEVER blocked by the 55 ms slow semantic consumer!
    fast_cycle_durations_ms.sort()
    fast_p95_ms = fast_cycle_durations_ms[int(len(fast_cycle_durations_ms) * 0.95) - 1]
    assert fast_p95_ms < 25.0, f"fast hot path backpressured by slow consumer: p95={fast_p95_ms:.2f}ms"
    metrics = session.frame_delivery_metrics()
    assert metrics["delivered_frames"] == 48
    assert metrics["distinct_source_frames"] == 48
    assert metrics["duplicate_source_frames"] == 0
