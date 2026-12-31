from __future__ import annotations
import ast
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import threading
import time

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import ResidentLocalControlServer, ResidentLocalControlClient, CONTROL_HEALTH, CONTROL_HEALTH_SUMMARY

REGRESSION_META = {"tiers": ("focused",), "area": "resident_control_liveness", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def state_files(root, pid=None):
    pid = pid or os.getpid()
    root.mkdir(parents=True, exist_ok=True)
    value={"process_state":"RUNNING","process_id":pid,"started_at_ms":int(time.time()*1000),"updated_at_ms":int(time.time()*1000)}
    (root/'koyori_resident_status.json').write_text(json.dumps(value))
    (root/'koyori_resident.lock.owner.json').write_text(json.dumps(value))
    return value


def server_fixture(root, delay=0, handlers=8):
    host=ResidentApplicationHost(journal_path=root/'host.json',unresolved_work_path=root/'unfinished.json')
    inbox=SimpleNamespace(health=lambda:SimpleNamespace(to_dict=lambda:{"state":"IDLE"}))
    class SlowOwner:
        def status(self):
            time.sleep(delay)
            return {"state":"FIXTURE"}
    server=ResidentLocalControlServer(host,inbox,state_dir=root,request_process_stop=lambda r:None,
        started_at_ms=int(time.time()*1000),practice_permission_service=SlowOwner(),max_client_handlers=handlers)
    server.start()
    state_files(root)
    controller=KoyoriDesktopShellController(project_root=Path(__file__).resolve().parents[1],state_dir=root,control_timeout_s=0.1)
    return host,server,controller


def test_slow_full_health_does_not_make_stable_process_unreachable(tmp_path):
    host,server,controller=server_fixture(tmp_path,delay=0.5)
    try:
        with pytest.raises(TimeoutError):
            ResidentLocalControlClient(tmp_path,timeout_s=0.1).request(CONTROL_HEALTH)
        result=controller.status()
        assert result.connected and result.process_state=="RUNNING" and result.process_alive is True
    finally:
        server.close();host.shutdown()


@pytest.mark.parametrize("case",["timeout","endpoint_missing","dead","lock_mismatch","pid_changed"])
def test_process_and_control_are_separate_facts(tmp_path,monkeypatch,case):
    import automation_studio.koyori_desktop_shell_controller as module
    state_files(tmp_path)
    c=KoyoriDesktopShellController(project_root=Path.cwd(),state_dir=tmp_path)
    def failed(): raise TimeoutError()
    monkeypatch.setattr(c,'_client',lambda:SimpleNamespace(request=lambda *a,**k:failed()))
    monkeypatch.setattr(module,'_process_identity_alive',lambda *a:case!='dead')
    if case=='lock_mismatch':
        (tmp_path/'koyori_resident.lock.owner.json').write_text(json.dumps({"process_id":12345,"started_at_ms":2}))
    if case=='pid_changed':
        def changed():
            state_files(tmp_path,pid=54321)
            return True
        monkeypatch.setattr(c,'_control_connected',changed)
    result=c.status()
    assert not result.connected
    assert result.process_state==('STOPPED' if case=='dead' else 'IDENTITY_MISMATCH' if case in {'lock_mismatch','pid_changed'} else 'CONTROL_UNRESPONSIVE')
    if case!='dead':
        monkeypatch.setattr(c,'resident_launch_command',lambda **k:pytest.fail('must not start duplicate Resident'))
        with pytest.raises(RuntimeError,match='EXISTING_PROCESS'):c.ensure_resident_running()


def test_authenticated_summary_pid_must_match_status(tmp_path,monkeypatch):
    state_files(tmp_path)
    c=KoyoriDesktopShellController(project_root=Path.cwd(),state_dir=tmp_path)
    monkeypatch.setattr(c,'_client',lambda:SimpleNamespace(request=lambda *a:{"ok":True,"result":{"process_id":os.getpid()+1}}))
    assert not c.status().connected


def test_real_process_exit_and_missing_status_with_live_lock(tmp_path):
    from automation_studio.koyori_desktop_shell_controller import _process_identity_alive
    child=subprocess.Popen([sys.executable,'-B','-c','pass'])
    child.wait(timeout=5)
    state_files(tmp_path,pid=child.pid)
    c=KoyoriDesktopShellController(project_root=Path.cwd(),state_dir=tmp_path)
    assert _process_identity_alive(child.pid,int(time.time()*1000)) is False
    assert c.status().process_state=='STOPPED'
    state_files(tmp_path)
    c.status_path.unlink()
    status=c.status()
    assert status.process_state=='IDENTITY_MISMATCH' and status.process_alive is True
    with pytest.raises(RuntimeError,match='EXISTING_PROCESS'):c.ensure_resident_running()


def test_concurrent_readonly_requests_have_bounded_handlers_and_summary_is_independent(tmp_path):
    host,server,c=server_fixture(tmp_path,delay=0.4,handlers=8)
    try:
        def full():return ResidentLocalControlClient(tmp_path,timeout_s=2).request(CONTROL_HEALTH)
        with ThreadPoolExecutor(max_workers=4) as workers:
            futures=[workers.submit(full) for _ in range(4)]
            time.sleep(0.03)
            started=time.perf_counter();status=c.status();elapsed=time.perf_counter()-started
            assert status.connected and elapsed<0.25
            assert all(f.result()['ok'] for f in futures)
        assert len(server._client_threads)<=8
    finally:
        server.close();host.shutdown()


def test_capacity_rejects_excess_requests_without_retry_or_queue(tmp_path):
    host,server,c=server_fixture(tmp_path,delay=0.5,handlers=2)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures=[workers.submit(ResidentLocalControlClient(tmp_path,timeout_s=2).request,CONTROL_HEALTH) for _ in range(2)]
            deadline=time.monotonic()+1
            while len(server._client_threads)<2 and time.monotonic()<deadline:time.sleep(0.002)
            assert len(server._client_threads)==2
            with pytest.raises((OSError,RuntimeError)):
                ResidentLocalControlClient(tmp_path,timeout_s=0.1).request(CONTROL_HEALTH_SUMMARY)
            assert server.lifecycle_snapshot()['dropped_client_count']==1
            assert len(server._client_threads)==2
            assert all(f.result()['ok'] for f in futures)
    finally:
        server.close();host.shutdown()


def test_home_bundle_reads_do_not_refresh_learning_or_request_full_health(tmp_path,monkeypatch):
    host,server,c=server_fixture(tmp_path)
    calls=[]
    monkeypatch.setattr(c,'learning_status_for_ui',lambda **k:(calls.append(k),{})[1])
    monkeypatch.setattr(c,'foreground_context',lambda **k:{})
    monkeypatch.setattr(c,'window_target_status',lambda:{})
    monkeypatch.setattr(c,'observation_source_status',lambda **k:{})
    try:
        bundle=c.collect_home_status()
        assert bundle['status'].connected and calls==[{'refresh':False}]
        assert not bundle['errors']
    finally:
        server.close();host.shutdown()


def test_phase_diagnostics_identify_injected_owner_without_payload(tmp_path,monkeypatch):
    import automation_studio.resident_local_control as control
    from automation_studio.background_work_diagnostics import BackgroundWorkDiagnostics
    recorder=BackgroundWorkDiagnostics(enabled=True)
    monkeypatch.setattr(control,'background_work',recorder)
    host,server,c=server_fixture(tmp_path,delay=0.05)
    try:
        assert ResidentLocalControlClient(tmp_path,timeout_s=1).request(CONTROL_HEALTH)['ok']
        snapshot=recorder.snapshot();rows={r['source']:r for r in snapshot['sources']}
        assert rows['resident_control.health.practice_permission']['max_elapsed_ms']>=40
        assert rows['resident_control.client.health.recv']['max_elapsed_ms']>=40
        assert 'resident_control.server.handler_wait' in rows
        assert 'resident_control.server.project_result' in rows
        assert 'resident_control.server.encode' in rows and 'resident_control.server.send' in rows
        assert 'token' not in json.dumps(snapshot) and str(tmp_path) not in json.dumps(snapshot)
    finally:
        server.close();host.shutdown()


@pytest.mark.parametrize('delay',[0.5,2.0])
def test_real_qt_events_remain_responsive_during_ipc_read(delay):
    from PySide6.QtWidgets import QApplication,QWidget
    from PySide6.QtCore import QTimer
    from automation_studio.ui_qt.single_flight_read import SingleFlightRead
    app=QApplication.instance() or QApplication([])
    window=QWidget();reader=SingleFlightRead(window);window.show()
    ticks=[];results=[];timer=QTimer();timer.setInterval(10);timer.timeout.connect(lambda:ticks.append(time.perf_counter()));timer.start()
    reader.ready.connect(results.append)
    started=time.perf_counter()
    assert reader.request(lambda:(time.sleep(delay),{'complete':True})[1])
    assert time.perf_counter()-started<0.1
    assert not any(reader.request(lambda:pytest.fail('queued extra work')) for _ in range(20))
    deadline=time.monotonic()+delay+2
    while not results and time.monotonic()<deadline:app.processEvents();time.sleep(0.002)
    timer.stop();reader.close();window.close()
    assert results==[{'complete':True}] and len(ticks)>=delay*30
    assert reader.skipped==20


def test_qt_close_drops_late_result_and_home_apply_contains_no_ipc():
    from PySide6.QtWidgets import QApplication
    from automation_studio.ui_qt.single_flight_read import SingleFlightRead
    app=QApplication.instance() or QApplication([]);reader=SingleFlightRead();results=[];reader.ready.connect(results.append)
    reader.request(lambda:(time.sleep(0.05),42)[1]);reader.close()
    deadline=time.monotonic()+0.15
    while time.monotonic()<deadline:app.processEvents();time.sleep(0.002)
    assert not results
    source=Path('automation_studio/koyori_desktop_shell.py').read_text(encoding='utf-8');tree=ast.parse(source)
    apply=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='_apply_status_bundle')
    assert not any(isinstance(n,ast.Call) and ast.unparse(n.func).startswith('controller.') for n in ast.walk(apply))


def test_home_actual_refresh_path_is_single_flight_and_fail_closed(tmp_path,monkeypatch):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QObject,Signal,QTimer
    import automation_studio.koyori_desktop_shell as shell
    import automation_studio.ui_qt.global_hotkeys as hotkeys
    from automation_studio.background_work_diagnostics import background_work
    monkeypatch.setattr(background_work,'enabled',True)
    monkeypatch.setattr(background_work,'_deadline',None)
    class NoSystemHotkeys(QObject):
        triggered=Signal(str)
        status_changed=Signal(object)
        def __init__(self,*args,**kwargs):super().__init__()
        def status_snapshot(self):return {"bindings": []}
        def register(self):return self.status_snapshot()
        def unregister(self):return True
        def close(self):pass
    monkeypatch.setattr(hotkeys,'GlobalRuntimeHotkeyManager',NoSystemHotkeys)
    monkeypatch.setattr(KoyoriDesktopShellController,'unregister_auxiliary_surface',lambda *a,**k:{})
    host,server,c=server_fixture(tmp_path/'resident',delay=2)
    count=[]
    def collect(self,**kwargs):
        count.append(time.perf_counter())
        ResidentLocalControlClient(c.state_dir,timeout_s=3).request(CONTROL_HEALTH)
        return {'status':c.status(),'project_key':''}
    monkeypatch.setattr(KoyoriDesktopShellController,'collect_home_status',collect)
    app=QApplication.instance() or QApplication([])
    ticks=[];observed=[];timer=QTimer();timer.setInterval(10)
    timer.timeout.connect(lambda:ticks.append(time.perf_counter()));timer.start()
    def finish(*_):
        window=next(w for w in app.topLevelWidgets() if type(w).__name__=='ShellWindow')
        observed.append(('online',window.connection_badge.text(),window.start_button.isEnabled()))
        window._status_read_failed(TimeoutError())
        observed.append(('error',window.connection_badge.text(),window.start_button.isEnabled()))
        window.request_real_close();app.quit()
    def attach():
        window=next(w for w in app.topLevelWidgets() if type(w).__name__=='ShellWindow')
        window._status_reader.ready.connect(finish)
    QTimer.singleShot(0,attach)
    safety=QTimer();safety.setSingleShot(True);safety.timeout.connect(app.quit);safety.start(7000)
    try:
        args=shell.build_parser().parse_args(['--state-dir',str(tmp_path/'home'),
            '--project-root',str(Path.cwd()),'--no-autostart-resident','--poll-ms','400'])
        assert shell.run_desktop_shell(args)==0
        assert len(count)==1
        assert len(ticks)>100
        assert '在线' in observed[0][1] and observed[0][2] is False
        assert '未响应' in observed[1][1] and observed[1][2] is False
        timings={row['source']:row['max_elapsed_ms'] for row in background_work.snapshot()['sources']
            if row['source'] in {'desktop_shell.status_apply',
                'koyori_desktop_shell.run_desktop_shell.ShellWindow.refresh_status'}}
        assert len(timings)==2 and all(ms<250 for ms in timings.values())
        (tmp_path/'qt_refresh_timing.json').write_text(json.dumps(timings),encoding='utf-8')
    finally:
        safety.stop();timer.stop();server.close();host.shutdown()
