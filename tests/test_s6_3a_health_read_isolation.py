from __future__ import annotations

from dataclasses import replace
import threading

from automation_studio.device_health_body import (
    DEVICE_TELEMETRY_PROVIDER_SCHEMA,
    HEALTH_HEALTHY,
    HEALTH_UNKNOWN,
    PROVIDER_OK,
    SUPPORT_SUPPORTED,
    DeviceHealthBodyService,
    DeviceHealthPolicy,
)


REGRESSION_META = {
    "tiers": ("focused",),
    "area": "s6_3a_health_read_isolation",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _Clock:
    def __init__(self, value: int = 100_000) -> None:
        self.value = int(value)

    def now(self) -> int:
        return int(self.value)

    def advance(self, delta_ms: int) -> None:
        self.value += int(delta_ms)


class _BlockingProvider:
    provider_id = "fixture.s6_3a"

    def __init__(self, *, block_calls: set[int] | None = None) -> None:
        self.block_calls = set(block_calls or ())
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()

    def sample(self, *, now_ms: int):
        self.calls += 1
        if self.calls in self.block_calls:
            self.entered.set()
            self.release.wait(timeout=5.0)
        return {
            "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
            "provider_id": self.provider_id,
            "provider_state": PROVIDER_OK,
            "source_generation": self.calls,
            "sampled_at_ms": int(now_ms),
            "components": [
                {
                    "component_id": "memory:fixture",
                    "component_kind": "MEMORY",
                    "identity": {"role": "fixture"},
                    "support": SUPPORT_SUPPORTED,
                    "reason": "",
                    "metrics": [
                        {
                            "metric_id": "used_pct",
                            "value": 20.0,
                            "unit": "pct",
                            "support": SUPPORT_SUPPORTED,
                            "reason": "",
                            "source": self.provider_id,
                        }
                    ],
                }
            ],
            "error": "",
            "read_only": True,
        }


def _policy() -> DeviceHealthPolicy:
    return replace(
        DeviceHealthPolicy.default(),
        sample_interval_ms=250,
        stale_after_ms=1_000,
        cooldown_min_ms=1_000,
        cooldown_healthy_samples=3,
    )


def _spawn_sample(owner: DeviceHealthBodyService):
    result: dict[str, object] = {}
    done = threading.Event()

    def run() -> None:
        try:
            result["value"] = owner.sample_if_due(force=True)
        except BaseException as exc:  # pragma: no cover - surfaced below
            result["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=run, name="s6-3a-slow-health-probe", daemon=True)
    thread.start()
    return thread, done, result


def _assert_thread_ok(thread: threading.Thread, done: threading.Event, result: dict[str, object]) -> dict:
    assert done.wait(1.0)
    thread.join(timeout=1.0)
    assert not thread.is_alive()
    assert "error" not in result
    assert isinstance(result.get("value"), dict)
    return result["value"]


def test_committed_snapshot_and_brain_projection_do_not_wait_for_slow_probe() -> None:
    clock = _Clock()
    provider = _BlockingProvider(block_calls={2})
    owner = DeviceHealthBodyService(providers=(provider,), policy=_policy(), now_ms=clock.now)

    first = owner.sample_if_due(force=True)
    assert first["state"] == HEALTH_HEALTHY
    assert first["health_generation"] == 1
    assert first["sampled_at_ms"] == 100_000

    clock.advance(250)
    sample_thread, sample_done, sample_result = _spawn_sample(owner)
    assert provider.entered.wait(1.0)
    assert sample_thread.is_alive()

    clock.advance(400)
    read_result: dict[str, object] = {}
    read_done = threading.Event()

    def read() -> None:
        read_result["snapshot"] = owner.snapshot()
        read_result["brain"] = owner.brain_projection()
        read_done.set()

    reader = threading.Thread(target=read, name="s6-3a-health-reader", daemon=True)
    reader.start()
    try:
        # The provider remains blocked.  A normal read must return the previous
        # committed generation instead of waiting for the probe.
        assert read_done.wait(0.5)
        reader.join(timeout=0.5)
        assert not reader.is_alive()
        assert sample_thread.is_alive()

        snapshot = read_result["snapshot"]
        brain = read_result["brain"]
        assert snapshot["health_generation"] == 1
        assert brain["health_generation"] == 1
        assert snapshot["sampled_at_ms"] == 100_000
        assert snapshot["projected_at_ms"] == 100_650
        assert snapshot["age_ms"] == 650
        assert snapshot["fresh"] is True
        assert brain["projected_at_ms"] == 100_650
        assert brain["age_ms"] == 650

        admission = owner.new_work_admission(workload="brain_invoke")
        assert admission["admitted"] is True
        assert admission["reason"] == "HEALTH_ADMITTED"
        assert admission["health_generation"] == 1
        assert admission["fresh"] is True
    finally:
        provider.release.set()

    second = _assert_thread_ok(sample_thread, sample_done, sample_result)
    assert second["health_generation"] == 2
    assert second["sampled_at_ms"] == 100_250
    assert second["projected_at_ms"] == 100_650
    assert second["age_ms"] == 400


def test_read_before_first_probe_commit_returns_explicit_unknown_without_waiting() -> None:
    clock = _Clock()
    provider = _BlockingProvider(block_calls={1})
    owner = DeviceHealthBodyService(providers=(provider,), policy=_policy(), now_ms=clock.now)

    sample_thread, sample_done, sample_result = _spawn_sample(owner)
    assert provider.entered.wait(1.0)

    read_result: dict[str, object] = {}
    read_done = threading.Event()

    def read() -> None:
        read_result["snapshot"] = owner.snapshot()
        read_result["brain"] = owner.brain_projection()
        read_done.set()

    reader = threading.Thread(target=read, name="s6-3a-empty-health-reader", daemon=True)
    reader.start()
    try:
        assert read_done.wait(0.5)
        reader.join(timeout=0.5)
        assert not reader.is_alive()
        assert sample_thread.is_alive()

        snapshot = read_result["snapshot"]
        brain = read_result["brain"]
        assert snapshot["health_generation"] == 0
        assert snapshot["state"] == HEALTH_UNKNOWN
        assert snapshot["fresh"] is False
        assert "HEALTH_NOT_SAMPLED" in snapshot["reason_codes"]
        assert brain["health_generation"] == 0
        assert brain["state"] == HEALTH_UNKNOWN
        assert brain["fresh"] is False

        admission = owner.new_work_admission(workload="model_materialization", device="0")
        assert admission["admitted"] is False
        assert admission["reason"] == "HEALTH_SENSOR_STALE"
        assert admission["health_generation"] == 0
        assert admission["fresh"] is False
    finally:
        provider.release.set()

    committed = _assert_thread_ok(sample_thread, sample_done, sample_result)
    assert committed["health_generation"] == 1
    assert committed["state"] == HEALTH_HEALTHY


def test_old_committed_snapshot_becomes_stale_while_next_probe_is_still_running() -> None:
    clock = _Clock()
    provider = _BlockingProvider(block_calls={2})
    owner = DeviceHealthBodyService(providers=(provider,), policy=_policy(), now_ms=clock.now)

    first = owner.sample_if_due(force=True)
    assert first["state"] == HEALTH_HEALTHY

    clock.advance(1_001)
    sample_thread, sample_done, sample_result = _spawn_sample(owner)
    assert provider.entered.wait(1.0)
    try:
        stale = owner.snapshot()
        brain = owner.brain_projection()
        assert stale["health_generation"] == 1
        assert stale["state"] == HEALTH_UNKNOWN
        assert stale["fresh"] is False
        assert stale["age_ms"] == 1_001
        assert "HEALTH_SENSOR_STALE" in stale["reason_codes"]
        assert stale["risk_coverage"]["fresh"] is False
        assert brain["state"] == HEALTH_UNKNOWN
        assert brain["fresh"] is False
    finally:
        provider.release.set()

    renewed = _assert_thread_ok(sample_thread, sample_done, sample_result)
    assert renewed["health_generation"] == 2
    assert renewed["sampled_at_ms"] == 101_001
    assert renewed["projected_at_ms"] == 101_001
    assert renewed["age_ms"] == 0
    assert renewed["fresh"] is True
