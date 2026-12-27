from __future__ import annotations

import threading
import time
import math

from automation_studio.runtime_plan.run_control import create_run_control


def test_relative_wait_does_not_repeat_until_coarse_monotonic_tick(monkeypatch):
    precise = [2.0]
    monkeypatch.setattr(time, "perf_counter", lambda: precise[0])
    monkeypatch.setattr(time, "monotonic", lambda: math.floor(precise[0] / .015625) * .015625)
    control = create_run_control()
    waits = []
    def wait(timeout):
        waits.append(timeout)
        precise[0] += timeout
    monkeypatch.setattr(control._cond, "wait", wait)
    assert control.sleep(.010) == ""
    assert len(waits) == 1 and math.isclose(waits[0], .010)
    assert math.isclose(precise[0]-2.0, .010)


def test_relative_wait_and_global_timeout_keep_separate_clock_origins(monkeypatch):
    clocks = {"monotonic": 10.0, "perf_counter": 1_000_000.0}
    for name in clocks:
        monkeypatch.setattr(time, name, lambda name=name: clocks[name])
    control = create_run_control(run_timeout_ms=15)
    waits = []
    def wait(timeout):
        waits.append(timeout)
        for name in clocks:
            clocks[name] += timeout
    monkeypatch.setattr(control._cond, "wait", wait)
    assert control.sleep(1) == "timeout"
    assert len(waits) == 1 and math.isclose(waits[0], .015)
    assert control._deadline_monotonic == 10.015


def test_run_control_pause_resume_blocks_and_keeps_run_id() -> None:
    control = create_run_control(run_timeout_ms=0, run_id="run_pause_resume_test")
    control.start()
    original_run_id = control.run_id
    released: list[str] = []

    control.request_pause("unit-test pause")

    def wait_on_checkpoint() -> None:
        released.append(control.checkpoint(node_id="wait_node", detail="pause_resume_test") or "continue")

    thread = threading.Thread(target=wait_on_checkpoint, daemon=True)
    thread.start()
    time.sleep(0.12)
    assert thread.is_alive(), "checkpoint should remain blocked while paused"
    assert control.snapshot()["state"] == "paused"
    assert control.snapshot()["pause_requested"] is True

    control.resume("unit-test resume")
    thread.join(timeout=1.0)
    assert not thread.is_alive(), "checkpoint should continue after resume"
    assert released == ["continue"]
    snapshot = control.snapshot()
    assert snapshot["run_id"] == original_run_id
    assert snapshot["state"] == "running"
    assert snapshot["pause_requested"] is False
    events = [event["event"] for event in control.events_as_dicts()]
    assert "pause_requested" in events
    assert "pause_wait" in events
    assert "resumed" in events


def test_run_control_stop_breaks_paused_checkpoint() -> None:
    control = create_run_control(run_timeout_ms=0, run_id="run_pause_stop_test")
    control.start()
    released: list[str] = []

    control.request_pause("unit-test pause")

    def wait_on_checkpoint() -> None:
        released.append(control.checkpoint(node_id="wait_node", detail="pause_stop_test") or "continue")

    thread = threading.Thread(target=wait_on_checkpoint, daemon=True)
    thread.start()
    time.sleep(0.08)
    assert thread.is_alive()

    control.request_stop("unit-test stop while paused")
    thread.join(timeout=1.0)
    assert not thread.is_alive(), "stop should wake a paused checkpoint"
    assert released == ["stopped"]
    snapshot = control.snapshot()
    assert snapshot["state"] == "stopping"
    assert snapshot["stop_requested"] is True
    assert snapshot["pause_requested"] is False


def test_global_timeout_still_ends_a_paused_run():
    control = create_run_control(run_timeout_ms=20)
    control.start()
    control.request_pause("operator paused")
    assert control.checkpoint(node_id="wait_node") == "timeout"
