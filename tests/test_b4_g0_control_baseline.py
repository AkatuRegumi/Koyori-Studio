"""B4-G0 recording measurements through the ordinary Saved Blueprint product path.

Only the window boundary is isolated. InputService's real dry_run backend, the
compiler, supervised executor, ownership and terminal receipts are production.
Times below measure service calls, never Windows delivery or game effects.
"""
from __future__ import annotations

import json
import importlib.util
import platform
import threading
import time
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.services.input_service import InputService
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.runtime_plan.run_control import RunControl

REGRESSION_META = {"tiers": ("focused",), "area": "b4_g0_control_baseline", "serial": True,
                   "parallel_safe": False, "source_chain": True, "writes": ()}
ASSETS = Path("examples/b4_g0_control_baseline")
CASES = ("tap_10hz", "tap_20hz", "hold", "move_action", "mouse", "keyboard_mouse", "stop_cancel", "terminal_failure")


def distribution(values):
    ordered = sorted(values)
    def percentile(p):
        index = (len(ordered) - 1) * p
        low = int(index)
        return ordered[low] + (ordered[min(low + 1, len(ordered) - 1)] - ordered[low]) * (index - low)
    return {"samples": len(values), "min": min(ordered), "max": max(ordered),
            "p50": percentile(.5), "p95": percentile(.95), "p99": percentile(.99)}


class Window:
    """An isolated exact window identity, not a real Windows capture result."""
    info = WindowInfo(hwnd=4444, title="Koyori B4-G0 Input Receiver",
                      rect=RectInfo(0, 0, 600, 400), client_rect=RectInfo(0, 0, 600, 400))

    def list_windows(self, **kwargs): return [self.info]
    def window_info(self, hwnd): return self.info if hwnd == 4444 else None
    def is_window_minimized(self, hwnd): return False


class MeasuredInput(InputService):
    def __init__(self, *, inject_failure=False):
        super().__init__()
        self.events = []
        self.held = set()
        self.ready = threading.Event()
        self.inject_failure = inject_failure

    def execute(self, request):
        # No real backend can be reached by a faulty test setup.
        assert request.backend == "dry_run"
        row = {"started_ns": time.perf_counter_ns(), "action": request.action,
               "key": request.key, "button": request.button,
               "dispatch_id": request.metadata.get("dispatch_id", ""),
               "held_before": sorted(self.held)}
        self.events.append(row)
        if self.inject_failure and request.action == "mouse_down":
            row.update(finished_ns=time.perf_counter_ns(), injected_exception=True)
            raise RuntimeError("isolated backend exception")
        result = super().execute(request)
        if result.ok:
            identity = ("key:" + request.key) if request.action.startswith("key_") else ("mouse:" + request.button)
            if request.action.endswith("_down"): self.held.add(identity)
            if request.action.endswith("_up"): self.held.discard(identity)
        row.update(finished_ns=time.perf_counter_ns(), ok=result.ok, dry_run=result.dry_run,
                   held_after=sorted(self.held), result=result.to_dict())
        if request.action == "key_down" and request.key == "q": self.ready.set()
        return result


def run(case, *, service=None, measured=None, request_changes=None):
    service = service or CanonicalApplicationRunService()
    measured = measured or MeasuredInput()
    request = CanonicalApplicationRunRequest(
        project_path=ASSETS / (case + ".blueprint_v2.json"),
        source_surface="b4_g0_recording_test", strategy_memory_commit_authorized=False,
        **(request_changes or {}))
    return service.run(request, services=RuntimeServiceBundle(input_service=measured, input_window_service=Window())), measured


def save_evidence(tmp_path, outcome, measured, **extra):
    receipt = outcome.receipt.to_dict()
    assert receipt["runner_started"] and receipt["standard_compiler"] and receipt["identity_match"]
    assert receipt["unique_runner"] and not receipt["second_runner"]
    cleanup = receipt["terminal_cleanup_receipt"]
    assert cleanup["cleanup_complete"] and cleanup["terminal_input_release_confirmed"]
    assert not measured.held
    assert all(e.get("dry_run", True) for e in measured.events)
    payload = {"tier": "RECORDING_ONLY / isolated window / real dry_run backend",
               "platform": platform.platform(), "python": platform.python_version(),
               "clock": vars(time.get_clock_info("perf_counter")),
               "windows_received": None, "game_effect": "UNKNOWN", "performance_tolerance": "UNSPECIFIED",
               "receipt": receipt, "events": measured.events,
               "supervised": outcome.service_diagnostics.get("supervised_desktop_io"), **extra}
    (tmp_path / "measurement.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


@pytest.mark.parametrize("case", CASES)
def test_saved_assets_standard_compile(case):
    compiled = compile_saved_blueprint_product(ASSETS / (case + ".blueprint_v2.json"))
    assert compiled.plan.meta["runtime_plan_handbuilt"] is False
    inputs = [n for n in compiled.plan.nodes if n.spec.startswith("input.")]
    assert inputs and all("output_transport" in n.input_bindings and "supervised_desktop_io_policy" in n.input_bindings for n in inputs)
    assert compiled.project.settings["real_input"] is False


@pytest.mark.parametrize("hz", [10, 20])
def test_hundred_taps_actual_service_intervals(tmp_path, hz, monkeypatch):
    waits = []
    original_sleep = RunControl.sleep
    def observed_sleep(control, seconds, **kwargs):
        started = time.perf_counter_ns()
        result = original_sleep(control, seconds, **kwargs)
        waits.append({"node": kwargs.get("node_id"), "requested_ms": seconds * 1000,
                      "actual_ms": (time.perf_counter_ns() - started) / 1e6})
        return result
    monkeypatch.setattr(RunControl, "sleep", observed_sleep)
    outcome, measured = run("tap_" + str(hz) + "hz")
    assert outcome.receipt.ok, outcome.receipt.error
    downs = [e for e in measured.events if e["action"] == "key_down"]
    ups = [e for e in measured.events if e["action"] == "key_up"]
    assert len(downs) == len(ups) == 100
    assert all(e["ok"] for e in measured.events)
    intervals = [(b["started_ns"] - a["started_ns"]) / 1e6 for a, b in zip(downs, downs[1:])]
    holds = [(up["started_ns"] - down["started_ns"]) / 1e6 for down, up in zip(downs, ups)]
    target = 1000 / hz
    save_evidence(tmp_path, outcome, measured, target_hz=hz, tap_count=len(downs),
                  actual_service_hz=1000 / (sum(intervals) / len(intervals)),
                  intervals_ms=distribution(intervals), signed_jitter_ms=distribution([v - target for v in intervals]),
                  absolute_jitter_ms=distribution([abs(v - target) for v in intervals]),
                  hold_ms=distribution(holds), early=sum(v < target for v in intervals),
                  late=sum(v > target for v in intervals), missing=0, rejected=0, errors=0,
                  wait_spans=waits,
                  service_duration_ms=distribution([(e["finished_ns"]-e["started_ns"])/1e6 for e in measured.events]))


@pytest.mark.parametrize("case", ["hold", "move_action", "mouse", "keyboard_mouse", "terminal_failure"])
def test_composition_and_terminal_release(tmp_path, case):
    outcome, measured = run(case)
    assert outcome.receipt.ok is (case != "terminal_failure"), outcome.receipt.error
    if case == "move_action":
        assert "key:d" in next(e for e in measured.events if e["key"] == "q")["held_before"]
    if case in ("keyboard_mouse", "terminal_failure"):
        assert "key:q" in next(e for e in measured.events if e["action"] == "mouse_down")["held_before"]
        assert {"key:q", "mouse:left"} <= set(next(e for e in measured.events if e["action"] == "mouse_down")["held_after"])
    save_evidence(tmp_path, outcome, measured)


@pytest.mark.parametrize("command", ["stop", "cancel"])
def test_command_during_loop_releases_both_keys(tmp_path, command):
    service, measured, outputs = CanonicalApplicationRunService(journal_path=tmp_path / "qt-journal.json"), MeasuredInput(), []
    request = CanonicalApplicationRunRequest(project_path=ASSETS / "stop_cancel.blueprint_v2.json", strategy_memory_commit_authorized=False)
    ticket = service.reserve(request)
    worker = threading.Thread(target=lambda: outputs.append(service.execute(ticket, services=RuntimeServiceBundle(input_service=measured, input_window_service=Window()))))
    worker.start()
    assert measured.ready.wait(10), "canonical loop never dispatched first q down"
    requested_ns = time.perf_counter_ns()
    receipt = service.command(ticket.run_id, command, reason="B4_G0_OPERATOR_COMMAND")
    assert receipt.accepted
    worker.join(10)
    assert not worker.is_alive()
    outcome = outputs[0]
    assert outcome.receipt.run_state == ("stopped" if command == "stop" else "cancelled")
    post_command = [e for e in measured.events if e["started_ns"] >= requested_ns]
    assert all(e["action"].endswith("_up") for e in post_command)
    assert {e["key"] for e in post_command} >= {"d", "q"}
    save_evidence(tmp_path, outcome, measured, command=receipt.to_dict(), requested_ns=requested_ns,
                  stop_to_last_actuation_ms=(max(e["started_ns"] for e in measured.events if not e["action"].endswith("_up")) - requested_ns) / 1e6,
                  stop_to_release_confirmed_ms=(max(e["finished_ns"] for e in measured.events) - requested_ns) / 1e6)
    service.close_task_journal()


def test_backend_exception_keeps_failed_receipt_and_releases(tmp_path):
    outcome, measured = run("keyboard_mouse", measured=MeasuredInput(inject_failure=True))
    assert not outcome.receipt.ok
    assert any("SUPERVISED_DESKTOP_IO_INPUT_SERVICE_ERROR" in str(e) for e in outcome.result.input_results.values())
    save_evidence(tmp_path, outcome, measured)


def test_live_without_permission_never_dispatches():
    measured = MeasuredInput()
    with pytest.raises(ValueError, match="LIVE_EXECUTION_OPERATOR_PERMISSION_REQUIRED"):
        run("hold", measured=measured, request_changes={"execution_mode": "live_auto"})
    assert not measured.events


def test_passive_receiver_counts_delivery_without_inferring_effect(tmp_path, monkeypatch):
    # Explicit synthetic message data; not a Windows input experiment.
    spec = importlib.util.spec_from_file_location("b4_receiver", "tools/b4_g0_input_receiver.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    events = [{"kind": "key_down", "wparam": ord("Q"), "auto_repeat": False, "received_ns": n * 50_000_000} for n in range(100)]
    events += [{"kind": "key_down", "wparam": ord("Q"), "auto_repeat": True, "received_ns": 51_000_000}]
    result = module.summarize(events, 20)
    assert result["q_down_count"] == 100 and result["q_up_count"] == 0
    assert result["actual_received_hz"] == 20 and result["effect"] == "UNKNOWN"
    assert result["sample_count_complete"] is False
    # Ordinary Qt fixture opens without creating any Canonical service or input.
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, "ROOT", tmp_path)
    receiver = module.Receiver()
    receiver.events = events
    receiver.save_sample()
    files = list(tmp_path.glob("runs/b4-g0-windows/*/receiver.json"))
    assert len(files) == 1
    receiver.save_sample()
    assert len(list(tmp_path.glob("runs/b4-g0-windows/*/receiver.json"))) == 2
    receiver.close()
    app.processEvents()


def test_elapsed_budget_is_not_a_complete_hundred_tap_sample(tmp_path):
    project = json.loads((ASSETS / "tap_20hz.blueprint_v2.json").read_text("utf-8"))
    next(n for n in project["nodes"] if n["id"] == "cycle")["params"]["max_elapsed_ms"] = 1
    source = tmp_path / "short-budget.blueprint_v2.json"
    source.write_text(json.dumps(project), encoding="utf-8")
    measured = MeasuredInput()
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(
        project_path=source, strategy_memory_commit_authorized=False),
        services=RuntimeServiceBundle(input_service=measured, input_window_service=Window()))
    # Preserve the generic gate's completed-on-budget control-flow meaning.
    # Measurement qualification is a distinct count comparison, not Run state.
    assert outcome.receipt.run_state == "completed"
    gate = outcome.result.variable_store["__bounded_cycle_gate__:cycle"]
    assert gate["detail"] == "bounded_elapsed_budget_completed"
    assert gate["started_cycles"] < 100
    assert len([e for e in measured.events if e["action"] == "key_down"]) < 100
    save_evidence(tmp_path, outcome, measured)
