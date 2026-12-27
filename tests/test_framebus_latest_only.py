from __future__ import annotations

from pathlib import Path

from automation_studio.framebus_latest_only import (
    FRAMEBUS_LATEST_ONLY_CONTRACT,
    FRAMEBUS_LATEST_ONLY_SCHEMA,
    FrameSnapshot,
    LatestOnlyFrameBus,
    render_framebus_latest_only,
    run_framebus_latest_only,
    validate_framebus_latest_only,
    write_framebus_latest_only,
)


def test_framebus_latest_only_self_test_contract(tmp_path: Path) -> None:
    payload = run_framebus_latest_only(self_test=True, max_age_ms=50.0)
    valid, errors = validate_framebus_latest_only(payload)
    assert valid, errors
    assert payload["schema_version"] == FRAMEBUS_LATEST_ONLY_SCHEMA
    assert payload["contract"] == FRAMEBUS_LATEST_ONLY_CONTRACT
    assert payload["ok"] is True
    assert payload["real_capture_allowed"] is False
    assert payload["real_capture_performed"] is False
    assert payload["real_input"] is False
    assert payload["continuous_real_input"] is False
    assert payload["ordinary_runner_integration"] is False
    assert payload["live_window_required"] is False
    assert payload["ready_for_live_dispatch"] is False
    assert payload["runtime_semantics_changed"] is False
    assert payload["blueprint_v2_changed"] is False
    assert payload["runtime_plan_changed"] is False
    assert payload["runner_v2_changed"] is False
    assert payload["detection_bus_changed"] is False
    assert payload["passed_gates"] == payload["gates"]
    stats = payload["bus_stats"]
    assert stats["latest_frame_id"] == 2
    assert stats["storage_size"] == 1
    assert stats["dropped_frames"] >= 1
    results = payload["publish_results"]
    assert results["first"]["accepted"] is True
    assert results["second"]["accepted"] is True
    assert results["stale"]["reason"] == "stale_frame_id"
    assert results["expired"]["reason"] == "expired_frame"
    assert results["generation_mismatch"]["reason"] == "backend_generation_mismatch"
    assert results["backend_mismatch"]["reason"] == "backend_id_mismatch"
    assert results["coordinate_mismatch"]["reason"] == "coordinate_space_mismatch"
    assert payload["consumer_view"]["immutable_snapshot"] is True
    assert payload["preview_holds_hot_payload"] is False


def test_framebus_latest_only_bus_rejects_stale_and_mismatched_frames() -> None:
    bus = LatestOnlyFrameBus(backend_id="screen_mss", backend_generation=7, max_age_ms=20.0)
    now = 1000.0
    first = FrameSnapshot(1, now, "screen_mss", 7, "screen", (0, 0, 10, 10), (10, 10), payload=b"abc")
    assert bus.publish(first, now=now + 0.001).accepted is True
    stale = FrameSnapshot(1, now + 0.002, "screen_mss", 7, "screen", (0, 0, 10, 10), (10, 10), payload=b"def")
    assert bus.publish(stale, now=now + 0.003).reason == "stale_frame_id"
    expired = FrameSnapshot(2, now - 1.0, "screen_mss", 7, "screen", (0, 0, 10, 10), (10, 10), payload=b"ghi")
    assert bus.publish(expired, now=now + 0.004).reason == "expired_frame"
    mismatch = FrameSnapshot(3, now + 0.005, "screen_mss", 8, "screen", (0, 0, 10, 10), (10, 10), payload=b"jkl")
    assert bus.publish(mismatch, now=now + 0.006).reason == "backend_generation_mismatch"
    assert bus.latest_frame_id == 1
    assert bus.storage_size == 1


def test_framebus_latest_only_render_and_write(tmp_path: Path) -> None:
    payload = run_framebus_latest_only(self_test=True, max_age_ms=50.0)
    text = render_framebus_latest_only(payload)
    assert "FrameBus Latest-only Shared Frame Source Foundation" in text
    assert "latest_frame_id" in text
    assert "backend_generation_mismatch" in text
    json_path, txt_path = write_framebus_latest_only(payload, tmp_path)
    assert json_path.exists()
    assert txt_path.exists()
    assert FRAMEBUS_LATEST_ONLY_SCHEMA in json_path.read_text(encoding="utf-8")
    assert "Bus stats" in txt_path.read_text(encoding="utf-8")


def test_framebus_latest_only_rejects_live_dispatch_drift() -> None:
    payload = run_framebus_latest_only(self_test=True)
    payload["ready_for_live_dispatch"] = True
    valid, errors = validate_framebus_latest_only(payload)
    assert not valid
    assert "ready_for_live_dispatch_must_remain_false" in errors
