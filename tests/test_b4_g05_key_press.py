"""Real canonical/backend code; native OS ports recorded, never desktop input."""
import importlib.util
import json
from pathlib import Path
import sys
import threading
import time

import pytest

import automation_studio.canonical_application_run_service as application
import automation_studio.services.input_service as inputs
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.resident_run_journal import ResidentRunJournalRepository
from automation_studio.runtime_plan.run_control import RunControl
from tests.test_b4_g0_control_baseline import ASSETS, Window, distribution
from tests.test_current_foreground_pyautogui_broad_output import _FakePyAutoGui

REGRESSION_META = {"tiers": ("focused",), "area": "b4_g05_key_press", "serial": True,
                   "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}
CASES = ("tap_20hz", "tap_20hz_key_press")


class NativePorts(_FakePyAutoGui):
    def __init__(self):
        super().__init__()
        self.events, self.held, self.fault = [], set(), ""
        self.foreground = True
    def keyDown(self, key):
        self.events.append({"action":"key_down", "key":key, "ns":time.perf_counter_ns()})
        self.held.add(key)
        if self.fault == "down":
            raise RuntimeError("isolated uncertain keyDown return")
    def keyUp(self, key):
        self.events.append({"action":"key_up", "key":key, "ns":time.perf_counter_ns()})
        if self.fault == "up":
            raise RuntimeError("isolated keyUp refusal")
        self.held.discard(key)


def isolated_inputs(monkeypatch):
    ports = NativePorts()
    def move(x, y, *, relative, check):
        check()
        ports.moveTo(x, y)
        return x, y

    def buttons(button, phases, metadata):
        for phase in phases:
            (ports.mouseDown if phase == 0 else ports.mouseUp)(button=button)

    ports.failSafeCheck = lambda: ports.pointer_events.append(("failSafeCheck",))
    monkeypatch.setattr(inputs, "_move_windows_physical_pointer", ports.moveTo)
    monkeypatch.setattr(inputs, "_move_windows_sendinput_pointer", move)
    monkeypatch.setattr(inputs, "_send_windows_mouse_buttons", buttons)
    monkeypatch.setitem(sys.modules, "pyautogui", ports)
    monkeypatch.setattr(inputs, "_validated_target_process_id_for_integrity_check", lambda _: (9001, {}))
    monkeypatch.setattr(inputs, "project_process_integrity_parity", lambda _: {"status":"compatible"})
    monkeypatch.setattr(inputs, "_activate_foreground_window_bounded",
        lambda *a, **kw: (ports.foreground, "" if ports.foreground else "isolated foreground unavailable"))
    monkeypatch.setattr(inputs, "_exact_foreground_preissue_check",
        lambda *a, **kw: (ports.foreground, "" if ports.foreground else "isolated foreground changed"))
    class Service(inputs.InputService):
        def __init__(self):
            super().__init__()
            self.calls = []
        def execute(self, request):
            assert sys.modules["pyautogui"] is ports
            assert request.backend == "bound_foreground_pyautogui"
            started = time.perf_counter_ns()
            result = super().execute(request)
            self.calls.append({"action":request.action, "duration":request.duration,
                "started_ns":started, "finished_ns":time.perf_counter_ns(), "result":result.to_dict()})
            return result
    return Service(), ports


def request(path):
    # Fixture-only admission to the real backend with all native ports isolated.
    return application.CanonicalApplicationRunRequest(project_path=path, execution_mode="live_auto",
        operator_confirmed_real_input=True, run_timeout_ms=30000, strategy_memory_commit_authorized=False)


def saved_load(tmp_path, cycles, wait=0):
    data = json.loads((ASSETS / "tap_20hz_key_press.blueprint_v2.json").read_text())
    data["settings"].update(max_steps=20000, run_timeout_ms=120000)
    for node in data["nodes"]:
        if node["id"] == "cycle":
            node["params"].update(max_cycles=cycles, max_elapsed_ms=110000, max_dispatches=5000)
        if node["id"] == "tap_press":
            node["params"]["duration"] = 0
        if node["id"] == "tap_gap":
            node["params"]["seconds"] = wait
    for resource in data["resources"]:
        if resource["id"] == "policy":
            resource["value"].update(max_actions=5000, max_actions_per_second=240,
                max_action_burst=128, max_total_duration_ms=120000)
    path = tmp_path / "load.blueprint_v2.json"
    save_blueprint_v2(BlueprintV2Project.from_dict(data), path)
    return path


def single_tap(tmp_path, case, duration):
    d=json.loads((ASSETS/(case+".blueprint_v2.json")).read_text())
    next(n for n in d["nodes"] if n["id"]=="cycle")["params"]["max_cycles"]=1
    node = next(n for n in d["nodes"] if n["id"] == ("tap_press" if case.endswith("key_press") else "tap_hold"))
    node["params"]["duration" if case.endswith("key_press") else "seconds"] = duration
    path=tmp_path/(case+".blueprint_v2.json")
    save_blueprint_v2(BlueprintV2Project.from_dict(d),path)
    return path


def save_result(path, outcome, service, ports, **extra):
    payload={"tier":"ISOLATED NATIVE PORTS / production Backend and real duration / NOT WINDOWS REAL",
        "os_input_sent":False, "windows_received":None, "game_effect":"UNKNOWN",
        "fixture_admission_is_not_user_live_authorization":True,
        "receipt":outcome.receipt.to_dict(), "calls":service.calls, "native_events":ports.events,
        "run_control":outcome.result.run_control, "control_events":outcome.result.control_events,
        "runtime_trace":[event.to_dict() for event in outcome.result.trace], "visited":outcome.result.visited,
        "held":sorted(ports.held), "diagnostics":outcome.service_diagnostics, **extra}
    path.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")


def test_saved_keypress_resource_and_duration_contract():
    a,b=[json.loads((ASSETS/(case+".blueprint_v2.json")).read_text()) for case in CASES]
    assert a["resources"] == b["resources"] and a["settings"] == b["settings"]
    assert a["project_editing_identity"]["project_uid"] != b["project_editing_identity"]["project_uid"]
    compiled=compile_saved_blueprint_product(ASSETS/(CASES[1]+".blueprint_v2.json"))
    n=next(n for n in compiled.plan.nodes if n.op=="key_press")
    assert n.params["duration"]==.01 and n.params["key"]=="q"
    assert {"output_transport","supervised_desktop_io_policy"} <= set(n.input_bindings)


@pytest.mark.parametrize("case", CASES)
def test_full_history_comparison(tmp_path, monkeypatch, case):
    metrics = pytest.importorskip("tests.test_b4_g02_journal_performance",
                                  reason="Requires the private journal comparison fixture")
    if not metrics.SOURCE.exists():
        pytest.skip("local archived history unavailable")
    path=tmp_path/"journal.json";path.write_bytes(metrics.SOURCE.read_bytes())
    input_service,ports=isolated_inputs(monkeypatch)
    spans=[]
    with metrics.measured_storage(monkeypatch, ResidentRunJournalRepository) as (Repository,samples):
        class TimedRepository(Repository):
            def record_execution_evidence(self, **kw):
                start=time.perf_counter_ns();super().record_execution_evidence(**kw)
                spans.append({"event":kw["evidence"]["event"],"node":kw["evidence"].get("node_id"),
                    "started_ns":start,"finished_ns":time.perf_counter_ns()})
        monkeypatch.setattr(application,"ResidentRunJournalRepository",TimedRepository)
        owner=application.CanonicalApplicationRunService(journal_path=path)
        initial=path.stat().st_size
        try:
            outcome=owner.run(request(ASSETS/(case+".blueprint_v2.json")),services=RuntimeServiceBundle(
                input_service=input_service,input_window_service=Window()))
        finally:owner.close_task_journal()
    assert outcome.receipt.ok, outcome.receipt.error
    downs=[e for e in ports.events if e["action"]=="key_down"]
    ups=[e for e in ports.events if e["action"]=="key_up"]
    assert len(downs)==len(ups)==100 and not ports.held
    assert len(input_service.calls)==(100 if case.endswith("key_press") else 200)
    assert len(samples)==(607 if case.endswith("key_press") else 1007)
    assert len(samples)==len(outcome.result.visited)*2+1
    assert all(c["result"]["ok"] for c in input_service.calls)
    intervals=[(b["ns"]-a["ns"])/1e6 for a,b in zip(downs,downs[1:])]
    holds=[(up["ns"]-down["ns"])/1e6 for down,up in zip(downs,ups)]
    assert min(holds)>=10
    cleanup=outcome.receipt.terminal_cleanup_receipt
    assert cleanup["cleanup_complete"] and cleanup["terminal_input_release_confirmed"]
    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner and not outcome.receipt.second_runner
    save_result(tmp_path/"measurement.json",outcome,input_service,ports,case=case,
        actual_hz=1000/(sum(intervals)/len(intervals)),interval_ms=distribution(intervals),hold_ms=distribution(holds),
        journal_events=len(samples),journal=metrics.summary(samples),raw_journal=samples,spans=spans,
        journal_initial_bytes=initial,journal_final_bytes=path.stat().st_size)


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("duration", [.01,.2])
@pytest.mark.parametrize("command", ["stop","cancel"])
def test_hold_interruption(tmp_path,monkeypatch,case,duration,command):
    path=single_tap(tmp_path,case,duration)
    input_service,ports=isolated_inputs(monkeypatch)
    holding = threading.Event()
    control_sleep = RunControl.sleep
    wait_held = inputs.PyAutoGuiInputBackend._wait_held_input

    def backend_hold(seconds, interrupt_requested):
        if seconds == duration and ports.held:
            holding.set()
        wait_held(seconds, interrupt_requested)

    def cooperative(control,seconds,**kw):
        if kw.get("node_id")=="tap_hold":holding.set()
        return control_sleep(control,seconds,**kw)
    monkeypatch.setattr(inputs.PyAutoGuiInputBackend, "_wait_held_input", staticmethod(backend_hold))
    monkeypatch.setattr(RunControl,"sleep",cooperative)
    owner=application.CanonicalApplicationRunService(journal_path=tmp_path/"journal.json")
    ticket=owner.reserve(request(path));outcomes=[]
    thread=threading.Thread(target=lambda:outcomes.append(owner.execute(ticket,services=RuntimeServiceBundle(
        input_service=input_service,input_window_service=Window()))))
    thread.start();assert holding.wait(10)
    requested=time.perf_counter_ns();receipt=owner.command(ticket.run_id,command,reason="G05_ISOLATED_OPERATOR")
    assert receipt.accepted
    thread.join(5);assert not thread.is_alive()
    outcome=outcomes[0]
    assert outcome.receipt.run_state==("stopped" if command=="stop" else "cancelled")
    assert [e["action"] for e in ports.events]==["key_down","key_up"] and not ports.held
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert all(e["action"]=="key_up" for e in ports.events if e["ns"]>=requested)
    save_result(tmp_path/"interruption.json",outcome,input_service,ports,case=case,duration=duration,
        command=command,command_receipt=receipt.to_dict(),requested_ns=requested,release_latency_ms=(ports.events[-1]["ns"]-requested)/1e6,
        effective_hold_ms=(ports.events[-1]["ns"]-ports.events[0]["ns"])/1e6)
    owner.close_task_journal()


@pytest.mark.parametrize("fault", ["none","hold","up","foreground_before"])
def test_keypress_fault_receipts(tmp_path,monkeypatch,fault):
    path=single_tap(tmp_path,CASES[1],.01)
    input_service,ports=isolated_inputs(monkeypatch);ports.fault=fault
    if fault=="foreground_before":ports.foreground=False
    if fault=="hold":
        wait_held = inputs.PyAutoGuiInputBackend._wait_held_input

        def interrupted(seconds, interrupt_requested):
            if seconds == .01 and ports.held:
                raise RuntimeError("isolated hold exception")
            wait_held(seconds, interrupt_requested)

        monkeypatch.setattr(inputs.PyAutoGuiInputBackend, "_wait_held_input", staticmethod(interrupted))
    owner=application.CanonicalApplicationRunService(journal_path=tmp_path/"journal.json")
    try:
        outcome=owner.run(request(path),services=RuntimeServiceBundle(input_service=input_service,input_window_service=Window()))
        assert outcome.receipt.ok is (fault=="none")
        cleanup=outcome.receipt.terminal_cleanup_receipt
        assert cleanup["terminal_input_release_confirmed"] is (fault!="up")
        assert owner.application_safety_snapshot()["quarantined"] is (fault=="up")
        if fault!="foreground_before":
            evidence=input_service.calls[0]["result"]["metadata"]["key_press_release"]
            assert evidence["down_accepted"] and evidence["up_confirmed"] is (fault!="up")
            assert [e["action"] for e in ports.events]==["key_down","key_up"]
        else:assert not ports.events
        save_result(tmp_path/"fault.json",outcome,input_service,ports,fault=fault)
    finally:owner.close_task_journal()


def test_focus_lost_in_keypress_releases_then_rejects_next_press(tmp_path,monkeypatch):
    path=single_tap(tmp_path,CASES[1],.01)
    d=json.loads(path.read_text());next(n for n in d["nodes"] if n["id"]=="cycle")["params"]["max_cycles"]=2
    save_blueprint_v2(BlueprintV2Project.from_dict(d),path)
    input_service,ports=isolated_inputs(monkeypatch)
    down=ports.keyDown
    def change_focus(key):
        down(key);ports.foreground=False
    ports.keyDown=change_focus
    owner=application.CanonicalApplicationRunService(journal_path=tmp_path/"journal.json")
    try:
        outcome=owner.run(request(path),services=RuntimeServiceBundle(input_service=input_service,input_window_service=Window()))
        assert not outcome.receipt.ok and not ports.held
        assert [e["action"] for e in ports.events]==["key_down","key_up"]
        assert len(input_service.calls)==2 and input_service.calls[0]["result"]["ok"]
        assert not input_service.calls[1]["result"]["ok"]
        assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        save_result(tmp_path/"focus.json",outcome,input_service,ports)
    finally:owner.close_task_journal()


def test_keydown_exception_is_not_relabelled_as_no_input_or_released(tmp_path,monkeypatch):
    input_service,ports=isolated_inputs(monkeypatch);ports.fault="down"
    path=single_tap(tmp_path,CASES[1],.01)
    owner=application.CanonicalApplicationRunService(journal_path=tmp_path/"journal.json")
    try:
        outcome=owner.run(request(path),services=RuntimeServiceBundle(input_service=input_service,input_window_service=Window()))
        assert not outcome.receipt.ok
        assert [e["action"] for e in ports.events]==["key_down"]
        assert not outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert owner.application_safety_snapshot()["quarantined"]
        save_result(tmp_path/"down-uncertain.json",outcome,input_service,ports)
    finally:owner.close_task_journal()


def test_physical_takeover_during_keypress_uses_original_cancellation(tmp_path,monkeypatch):
    from automation_studio.player1_physical_activity import Player1PhysicalActivityService
    from tests.test_s1b_input_safety import PhysicalEvents
    events=PhysicalEvents()
    class Source(Player1PhysicalActivityService):
        def __init__(self, **kw):super().__init__(backend=events,quiet_period_ms=0,**kw)
    path=single_tap(tmp_path,CASES[1],.2)
    input_service,ports=isolated_inputs(monkeypatch)
    holding = threading.Event()
    wait_held = inputs.PyAutoGuiInputBackend._wait_held_input

    def observe_hold(seconds, interrupt_requested):
        if seconds == .2 and ports.held:
            holding.set()
        wait_held(seconds, interrupt_requested)

    monkeypatch.setattr(inputs.PyAutoGuiInputBackend, "_wait_held_input", staticmethod(observe_hold))
    owner=application.CanonicalApplicationRunService(journal_path=tmp_path/"journal.json",player1_physical_activity_factory=Source)
    ticket=owner.reserve(request(path));outcomes=[]
    worker=threading.Thread(target=lambda:outcomes.append(owner.execute(ticket,services=RuntimeServiceBundle(
        input_service=input_service,input_window_service=Window()))))
    worker.start();assert holding.wait(10)
    requested=time.perf_counter_ns();events.physical("mouse")
    worker.join(5);assert not worker.is_alive()
    outcome=outcomes[0]
    assert outcome.receipt.run_state=="cancelled" and not ports.held
    assert any(e["detail"]=="PLAYER1_PHYSICAL_INPUT_TAKEOVER:mouse" for e in outcome.result.control_events)
    assert [e["action"] for e in ports.events]==["key_down","key_up"]
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    save_result(tmp_path/"takeover.json",outcome,input_service,ports,requested_ns=requested,
        release_latency_ms=(ports.events[-1]["ns"]-requested)/1e6)
    owner.close_task_journal()


def test_receiver_keypress_case_hold_pairs_repeats_and_focus(tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location("g05_receiver","tools/b4_g0_input_receiver.py")
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    def event(kind,ms,repeat=False):return {"kind":kind,"wparam":ord("Q"),"received_ns":int(ms*1e6),"auto_repeat":repeat}
    result=module.summarize([event("key_up",0,True),event("key_down",1),event("key_down",5,True),
        event("focus_lost",8),event("key_up",11,True),event("key_down",51)],20)
    assert result["q_auto_repeat_down_count"]==1
    assert result["matched_hold_count"]==1 and result["hold_intervals_ms"]["p50"]==10
    assert result["unmatched_up_count"]==result["unmatched_down_count"]==result["hold_focus_loss_count"]==1
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from PySide6.QtWidgets import QApplication
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(module,"ROOT",tmp_path)
    receiver=module.Receiver();receiver.cases.setCurrentText(CASES[1]);receiver.events=[]
    assert CASES[1] in receiver.path.text()
    receiver.save_sample()
    saved=json.loads(next(tmp_path.glob("runs/b4-g0-windows/*/receiver.json")).read_text(encoding="utf-8"))
    assert saved["summary"]["target_hz"]==20
    receiver.close();app.processEvents()
