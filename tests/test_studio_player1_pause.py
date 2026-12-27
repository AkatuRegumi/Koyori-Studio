"""Explicit Studio controls through Saved/Compiler/unique Runner; native ports isolated."""
from dataclasses import replace
import json
import threading
import time

import pytest

import automation_studio.canonical_application_run_service as application
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import BlueprintV2Project, save_blueprint_v2
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.runtime_plan.run_control import RunControl
from tests.test_b4_g05_key_press import ASSETS, CASES, Window, isolated_inputs, request
from tests.test_s1b_input_safety import PhysicalEvents

REGRESSION_META = {"tiers": ("focused",), "area": "studio_player1_pause", "serial": True,
                   "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def until(predicate, timeout=8):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if predicate():return
        time.sleep(.002)
    assert predicate(), "isolated handoff did not reach expected boundary"


def saved(tmp_path,case,*,cycles=3,hold=.2):
    data=json.loads((ASSETS/(case+".blueprint_v2.json")).read_text())
    for node in data["nodes"]:
        if node["id"]=="cycle":node["params"]["max_cycles"]=cycles
        if node["id"] in {"tap_press","tap_hold"}:
            node["params"]["duration" if case.endswith("key_press") else "seconds"]=hold
        if node["id"]=="tap_gap":node["params"]["seconds"]=.03
    path=tmp_path/(case+".blueprint_v2.json")
    save_blueprint_v2(BlueprintV2Project.from_dict(data),path)
    return path


def start(tmp_path,monkeypatch,case,*,fault="",admission=None,initial_activity="UNKNOWN",
          cycles=3,hold=.2,emergency=None):
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT",str(tmp_path/"data"))
    events=PhysicalEvents();sources=[]
    source=Player1PhysicalActivityService(backend=events,quiet_period_ms=5000,now_ms=lambda:1000)
    source.start()
    if initial_activity=="ACTIVE":events.physical("mouse")
    assert source.snapshot().state==initial_activity
    def source_factory(**kw):
        sources.append(kw)
        raise AssertionError("Workbench must not install the physical-activity Hook")
    path=saved(tmp_path,case,cycles=cycles,hold=hold)
    service,ports=isolated_inputs(monkeypatch);ports.fault=fault
    ports.window_valid=True
    import automation_studio.services.input_service as inputs
    monkeypatch.setattr(inputs,"_exact_foreground_preissue_check",lambda *a,**kw:
        (ports.window_valid and ports.foreground,"" if ports.window_valid and ports.foreground else "isolated HWND/foreground invalid"))
    class Target(Window):
        def window_info(self,hwnd):
            return super().window_info(hwnd) if ports.window_valid else None
        def list_windows(self,**kw):
            return super().list_windows(**kw) if ports.window_valid else []
    owner=application.CanonicalApplicationRunService(journal_path=tmp_path/"journal.json",
        player1_physical_activity_factory=source_factory)
    ticket=owner.reserve(replace(request(path),player1_activity_takeover_enabled=False,
        input_dispatch_admission_check=admission))
    outcomes=[];errors=[]
    def execute():
        try:
            outcomes.append(owner.execute(ticket,services=RuntimeServiceBundle(
                input_service=service,input_window_service=Target(),
                supervised_desktop_emergency_stop_requested=emergency,
                supervised_desktop_human_takeover_requested=source.takeover_requested)))
        except Exception as exc:errors.append(exc)
        finally:source.close()
    worker=threading.Thread(target=execute,daemon=True);worker.start()
    return owner,ticket,ports,events,sources,worker,outcomes,errors


def control(owner,ticket):return owner._active[ticket.run_id].control


def finish(owner,ticket,worker,outcomes,errors):
    if worker.is_alive():owner.command(ticket.run_id,"cancel",reason="isolated test cleanup")
    worker.join(5)
    assert not worker.is_alive()
    owner.close_task_journal()
    assert not errors,errors
    return outcomes[0]


@pytest.mark.parametrize("case",CASES)
@pytest.mark.parametrize("initial_activity",["UNKNOWN","ACTIVE"])
def test_physical_activity_never_controls_workbench_run(tmp_path,monkeypatch,case,initial_activity):
    cycles=30 if case.endswith("key_press") else 3
    owner,ticket,ports,events,sources,worker,outcomes,errors=start(
        tmp_path,monkeypatch,case,initial_activity=initial_activity,cycles=cycles,
        hold=.01 if case.endswith("key_press") else .2)
    try:
        until(lambda:bool(ports.held))
        deadline=time.monotonic()+8
        while worker.is_alive() and time.monotonic()<deadline:
            events.physical("mouse",message=0x0200)  # Move, click and ESC stay ordinary physical input.
            events.physical("mouse",message=0x0201)
            events.physical("keyboard",message=0x0100)
            if owner.active_run_ids():
                snapshot=control(owner,ticket).snapshot()
                assert snapshot["state"] in {"running","completed"}
                assert not snapshot["cancel_requested"] and not snapshot["pause_requested"]
            time.sleep(.002)
        worker.join(8)
        assert not worker.is_alive()
        result=outcomes[0]
        assert result.receipt.run_state=="completed" and result.run_id==ticket.run_id
        assert result.receipt.standard_compiler and result.receipt.unique_runner and not result.receipt.second_runner
        assert len([e for e in ports.events if e["action"]=="key_down"])==cycles
        assert result.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert sources==[]
        assert not any(e["event"] in {"pause_requested","resumed","resume_requested","cancel_requested"}
                       for e in result.result.control_events)
        assert not any("PLAYER1_PHYSICAL_INPUT" in e["detail"] for e in result.result.control_events)
        (tmp_path/"receipt.json").write_text(json.dumps(result.receipt.to_dict(),indent=2),encoding="utf-8")
    finally:finish(owner,ticket,worker,outcomes,errors)


def test_explicit_emergency_stop_remains_authoritative(tmp_path,monkeypatch):
    owner,ticket,ports,events,sources,worker,outcomes,errors=start(
        tmp_path,monkeypatch,CASES[0],emergency=lambda:True)
    try:
        worker.join(8)
        assert not worker.is_alive()
        assert not outcomes[0].receipt.ok
        assert not any(e["action"]=="key_down" for e in ports.events)
        assert "EMERGENCY_STOP" in json.dumps(outcomes[0].service_diagnostics)
        assert outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert not any("PLAYER1_PHYSICAL_INPUT" in e["detail"] for e in outcomes[0].result.control_events)
    finally:finish(owner,ticket,worker,outcomes,errors)


@pytest.mark.parametrize("command",["pause","stop","cancel"])
def test_explicit_commands_release_and_keep_priority(tmp_path,monkeypatch,command):
    owner,ticket,ports,events,sources,worker,outcomes,errors=start(tmp_path,monkeypatch,CASES[0])
    try:
        until(lambda:bool(ports.held))
        assert owner.command(ticket.run_id,command).accepted
        until(lambda:not ports.held)
        if command=="pause":
            assert worker.is_alive() and control(owner,ticket).state=="paused"
            owner.command(ticket.run_id,"resume")
        worker.join(8)
        assert not worker.is_alive()
        assert outcomes[0].receipt.run_state=={"pause":"completed","stop":"stopped","cancel":"cancelled"}[command]
        assert outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    finally:finish(owner,ticket,worker,outcomes,errors)


@pytest.mark.parametrize("invalid",["foreground","window","authorization","release"])
def test_resume_cannot_restore_invalid_input_qualification(tmp_path,monkeypatch,invalid):
    revoked=[]
    def admission(*_):return {"ok":not revoked,"admitted":not revoked,"reason":"expired permission" if revoked else "admitted"}
    owner,ticket,ports,events,sources,worker,outcomes,errors=start(tmp_path,monkeypatch,CASES[0],admission=admission)
    try:
        until(lambda:bool(ports.held))
        if invalid=="release":ports.fault="up"
        assert owner.command(ticket.run_id,"pause").accepted
        if invalid=="release":
            worker.join(8)
            assert not worker.is_alive()
            assert not outcomes[0].receipt.ok
            assert not outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
            assert owner.application_safety_snapshot()["quarantined"]
        else:
            until(lambda:control(owner,ticket).state=="paused" and not ports.held)
            if invalid=="foreground":ports.foreground=False
            elif invalid=="window":ports.window_valid=False
            else:revoked.append(True)
            owner.command(ticket.run_id,"resume")
            worker.join(8)
            assert not worker.is_alive()
            assert outcomes[0].receipt.run_state=="failed"
        assert len([e for e in ports.events if e["action"]=="key_down"])==1
    finally:finish(owner,ticket,worker,outcomes,errors)


def test_fast_resume_cannot_overtake_input_release():
    control=RunControl();control.start();entered=threading.Event();allow=threading.Event();done=[]
    def release():entered.set();assert allow.wait(2);return True
    control.pause_input_release=release;control.request_pause();control.resume()
    thread=threading.Thread(target=lambda:done.append(control.checkpoint()));thread.start()
    assert entered.wait(1) and done==[]
    assert control.snapshot()["pause_input_release_pending"]
    second=threading.Thread(target=lambda:done.append(control.checkpoint()));second.start()
    time.sleep(.02);assert not done
    allow.set();thread.join(2);second.join(2);assert done==["",""]
    assert not control.snapshot()["pause_input_release_pending"]


@pytest.mark.parametrize("command", ["stop", "cancel"])
def test_terminal_command_wins_while_explicitly_paused(tmp_path, monkeypatch, command):
    owner,ticket,ports,events,sources,worker,outcomes,errors=start(tmp_path,monkeypatch,CASES[0])
    try:
        until(lambda:bool(ports.held))
        owner.command(ticket.run_id,"pause")
        until(lambda:not ports.held and control(owner,ticket).state=="paused")
        # Ordinary physical activity has no control authority, including while paused.
        events.physical("keyboard")
        assert control(owner,ticket).state=="paused"
        assert owner.command(ticket.run_id,command).accepted
        assert not owner.command(ticket.run_id,"resume").accepted
        worker.join(8)
        assert not worker.is_alive()
        result=outcomes[0]
        assert result.run_id==ticket.run_id
        assert result.receipt.run_state=={"stop":"stopped","cancel":"cancelled"}[command]
        assert result.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert len([e for e in ports.events if e["action"]=="key_down"])==1
    finally:finish(owner,ticket,worker,outcomes,errors)


def test_final_boundary_pause_rejects_not_issued_instead_of_waiting_on_old_admission(tmp_path,monkeypatch):
    import automation_studio.services.input_service as inputs
    fired=[];ready=threading.Event();allow=threading.Event();rejected=threading.Event()
    owner,ticket,ports,events,sources,worker,outcomes,errors=start(tmp_path,monkeypatch,CASES[0])
    # Reach a held input first, then install a one-shot late preissue boundary
    # on the next input. This is a safe refusal, not an action retry protocol.
    try:
        until(lambda:bool(ports.held))
        owner.command(ticket.run_id,"pause")
        until(lambda:not ports.held and control(owner,ticket).state=="paused")
        original=inputs._run_dispatch_final_admission
        def late(request,metadata,*,preparation_complete=True):
            if not fired and preparation_complete and request.action=="key_down":
                fired.append(True);owner.command(ticket.run_id,"pause");ready.set();assert allow.wait(2)
            result=original(request,metadata,preparation_complete=preparation_complete)
            if fired and result is not None:rejected.set()
            return result
        monkeypatch.setattr(inputs,"_run_dispatch_final_admission",late)
        owner.command(ticket.run_id,"resume")
        assert ready.wait(4)
        assert control(owner,ticket).state=="paused" and not control(owner,ticket).cancel_requested
        allow.set()
        assert rejected.wait(4)
        owner.command(ticket.run_id,"resume")
        worker.join(8)
        assert not worker.is_alive()
        assert outcomes[0].receipt.run_state=="failed"
        assert len([e for e in ports.events if e["action"]=="key_down"])==1
    finally:
        allow.set();finish(owner,ticket,worker,outcomes,errors)


def test_qt_pause_toggle_uses_explicit_or_projected_pause():
    from types import SimpleNamespace
    from automation_studio.ui_qt.main_window import ModularShellWindow
    calls=[]
    state=SimpleNamespace(_runtime_worker_is_running=lambda:True,_runtime_worker=object(),
        _runtime_worker_stop_requested=False,_runtime_worker_cancel_requested=False,
        _runtime_worker_pause_requested=False,_runtime_worker_ui_state="running")
    def pause():calls.append("pause");state._runtime_worker_pause_requested=True
    def resume():calls.append("resume");state._runtime_worker_pause_requested=False
    state.request_runtime_worker_pause=pause;state.request_runtime_worker_resume=resume
    ModularShellWindow.toggle_runtime_worker_pause_resume(state)
    ModularShellWindow.toggle_runtime_worker_pause_resume(state)
    assert calls==["pause","resume"]
    state._runtime_worker_ui_state="paused"
    ModularShellWindow.toggle_runtime_worker_pause_resume(state)
    assert calls[-1]=="resume"


def test_normal_workbench_activity_is_ignored_but_two_explicit_hotkey_pauses_work(tmp_path,monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    import automation_studio.ui_qt.main_window as qt
    for name,folder in [("AUTOMATION_STUDIO_DATA_ROOT","data"),("AUTOMATION_STUDIO_RUN_OUTPUT_DIR","reports"),
                        ("AUTOMATION_STUDIO_RESIDENT_STATE_DIR","resident")]:
        monkeypatch.setenv(name,str(tmp_path/folder))
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat,QSettings.UserScope,str(tmp_path/"settings"))
    monkeypatch.setattr(qt.ModularShellWindow,"_setup_global_runtime_hotkeys",lambda self:None)
    service,ports=isolated_inputs(monkeypatch);events=PhysicalEvents();outcomes=[];requests=[]
    source=Player1PhysicalActivityService(backend=events,quiet_period_ms=5000,now_ms=lambda:1000)
    source.start()
    def source_factory(**kw):raise AssertionError("Workbench installed activity Hook")
    class Owner(application.CanonicalApplicationRunService):
        def execute(self,ticket,**kw):
            requests.append(ticket.request)
            outcome=super().execute(ticket,services=RuntimeServiceBundle(input_service=service,input_window_service=Window(),
                supervised_desktop_human_takeover_requested=source.takeover_requested),**kw)
            outcomes.append(outcome);return outcome
    owner=Owner(journal_path=tmp_path/"journal.json",player1_physical_activity_factory=source_factory)
    monkeypatch.setattr(application,"_DEFAULT_APPLICATION_RUN_SERVICE",owner)
    app=QApplication.instance() or QApplication([])
    window=qt.ModularShellWindow(project_path=str(saved(tmp_path,CASES[0])))
    window._confirm_close_document=lambda *a:True
    window._confirm_close_workspace_document=lambda *a:True
    try:
        window._start_runtime_worker(label="ordinary Studio handoff",self_check=False,skip_wait=False,
            execution_mode=application.APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True)
        phase=0;deadline=time.monotonic()+15
        while time.monotonic()<deadline and window._runtime_worker_is_running():
            app.processEvents()
            events.physical("mouse");events.physical("keyboard")
            if phase in {0,2} and ports.held:
                assert owner._active[owner.active_run_ids()[0]].control.state=="running"
                window._handle_global_runtime_hotkey("runtime.pause_resume");phase+=1
            elif phase in {1,3} and not ports.held and owner.active_run_ids():
                run_id=owner.active_run_ids()[0]
                if owner._active[run_id].control.state=="paused":
                    assert source.snapshot().state=="ACTIVE"
                    window._handle_global_runtime_hotkey("runtime.pause_resume")
                    phase+=1
            time.sleep(.002)
        assert not window._runtime_worker_is_running() and phase==4
        assert not requests[0].player1_activity_takeover_enabled
        assert len(outcomes)==1 and outcomes[0].receipt.run_state=="completed"
        assert outcomes[0].run_id in window.runtime_debug.input_text.toPlainText()
        assert outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert len([e for e in ports.events if e["action"]=="key_down"])==3
    finally:
        for run_id in owner.active_run_ids():owner.command(run_id,"cancel")
        deadline=time.monotonic()+5
        while window._runtime_worker_is_running() and time.monotonic()<deadline:
            app.processEvents();time.sleep(.002)
        window.close();owner.close_task_journal();source.close();app.processEvents()
