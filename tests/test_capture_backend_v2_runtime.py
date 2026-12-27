import time

from automation_studio.capture_backend_v2_runtime import (
    CaptureBackendV2Config,
    CaptureBackendV2Session,
    run_capture_host_lifecycle_self_test,
    run_capture_backend_v2_runtime_self_test,
    validate_capture_backend_v2_runtime,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot


def test_capture_backend_v2_runtime_self_test_is_clean() -> None:
    payload = run_capture_backend_v2_runtime_self_test()
    valid, errors = validate_capture_backend_v2_runtime(payload)
    assert valid, errors
    assert payload["passed"] is True
    assert payload["gates"]["latest_only_storage"]
    assert payload["bus_stats"]["storage_size"] == 0
    assert payload["bus_stats"]["latest_manifest"] is not None
    assert payload["device_generation"] == 2
    assert payload["real_input"] is False
    assert payload["continuous_real_input"] is False


def test_capture_backend_v2_mss_requires_explicit_real_capture_flag() -> None:
    try:
        CaptureBackendV2Config(provider_mode="mss")
    except ValueError as exc:
        assert "allow_real_capture" in str(exc)
    else:
        raise AssertionError("MSS capture must require explicit real-capture opt-in")


def test_frame_lease_release_is_idempotent_and_device_reset_releases_active_leases() -> None:
    session = CaptureBackendV2Session(CaptureBackendV2Config())
    session.start()
    assert session.capture_once().ok
    lease, reason = session.acquire_latest()
    assert reason == "acquired"
    assert lease is not None
    assert session.active_lease_count == 1
    assert session.reset_device_generation().ok
    assert lease.released is True
    assert session.active_lease_count == 0
    assert lease.release("second_release") is False


def test_capture_host_lifecycle_requires_explicit_start_and_closes_ipc() -> None:
    payload = run_capture_host_lifecycle_self_test()
    assert payload["passed"] is True
    assert payload["host_summary"]["ipc_channel_open"] is False
    assert payload["host_summary"]["capture_performed"] is False
    assert payload["real_input"] is False
    assert payload["continuous_real_input"] is False


def test_released_framelease_records_do_not_accumulate_historical_frame_payloads() -> None:
    session = CaptureBackendV2Session(CaptureBackendV2Config())
    session.start()
    lease_ids: set[str] = set()
    for _ in range(200):
        assert session.capture_once().ok
        lease, reason = session.acquire_latest()
        assert reason == "acquired"
        assert lease is not None
        assert lease.lease_id not in lease_ids
        lease_ids.add(lease.lease_id)
        assert session.release_lease(lease.lease_id, "long_lived_cycle_complete") is True
        assert session.active_lease_count == 0
        summary = session.summary()
        assert summary["retained_lease_record_count"] == 0
        assert summary["retained_lease_payload_bytes"] == 0

    assert len(lease_ids) == 200
    assert session.summary()["lease_acquire_count"] == 200
    assert session.summary()["lease_release_count"] == 200


def test_directly_released_lease_is_pruned_before_next_acquire() -> None:
    session = CaptureBackendV2Session(CaptureBackendV2Config())
    session.start()
    assert session.capture_once().ok
    first, reason = session.acquire_latest()
    assert reason == "acquired" and first is not None
    assert first.release("direct_consumer_release") is True

    # A consumer may hold the FrameLease object and release it directly. The
    # session must not retain that terminal lease as historical frame storage.
    assert session.active_lease_count == 0
    assert session.summary()["retained_lease_record_count"] == 0
    assert session.capture_once().ok
    second, reason = session.acquire_latest()
    assert reason == "acquired" and second is not None
    assert second.lease_id != first.lease_id
    assert session.release_lease(second.lease_id, "complete") is True


def test_pull_mode_honors_typed_captured_at_monotonic_without_forging_freshness() -> None:
    timestamps: list[float] = []

    def provider(*, frame_id: int, region: object) -> FrameSnapshot:
        if frame_id == 1:
            time.sleep(0.08)
            stamp = time.monotonic()
        elif frame_id == 2:
            stamp = time.monotonic() - 5.0
        else:
            stamp = time.monotonic() + 60.0
        timestamps.append(stamp)
        return FrameSnapshot(
            width=4,
            height=4,
            pixel_format="RGB",
            data=bytes(4 * 4 * 3),
            bytes_per_line=12,
            frame_id=frame_id,
            provider_id="wgc_window",
            coordinate_space="window_client",
            region=(0, 0, 4, 4),
            captured_at_monotonic=stamp,
            metadata={"window_generation": 1},
        )

    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            provider_mode="injected",
            backend_id="wgc_window",
            coordinate_space="window_client",
            max_age_ms=500.0,
            allow_real_capture=True,
        ),
        capture_provider=provider,
    )
    session.start()

    # 1) Provider waits before producing a fresh frame -> typed timestamp survives (not capture_started_monotonic).
    t_before_wait = time.monotonic()
    ev1 = session.capture_once()
    assert ev1.ok, ev1
    lease1, reason1 = session.acquire_latest()
    assert reason1 == "acquired" and lease1 is not None
    assert lease1.frame.captured_at_monotonic == timestamps[0]
    assert lease1.frame.manifest()["captured_at_monotonic"] == timestamps[0]
    assert lease1.frame.captured_at_monotonic >= t_before_wait + 0.05
    lease1.release("done")

    # 2) Provider returns a genuinely stale typed timestamp (no metadata stamp) -> rejected as expired, never forged fresh.
    ev2 = session.capture_once()
    assert not ev2.ok and ev2.reason == "expired_frame", ev2

    # 3) Provider returns a future timestamp -> clamped to <= current monotonic().
    ev3 = session.capture_once()
    assert ev3.ok, ev3
    now_after = time.monotonic()
    lease3, reason3 = session.acquire_latest()
    assert reason3 == "acquired" and lease3 is not None
    assert lease3.frame.captured_at_monotonic <= now_after
    lease3.release("done")
