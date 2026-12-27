"""Actual owned native process reads; no capture and recording input only.

Never sends a mouse/keyboard event. Closing the owned fixture uses WM_CLOSE.
Native Host success remains zero when the recording transport reports dispatch.
"""
from copy import deepcopy
from dataclasses import replace
import ctypes as C
from ctypes import wintypes as W
import json
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from tests.test_random_target_moveto_acceptance import app,PaintedProduct,RecordingInput
from tools.random_target_tracking_host import PlanarWorld
from tools.authorized_memory_click_benchmark import build_host,find_host_window,read_grant,prepare,readonly_plan
from automation_studio.authorized_process_memory import read_published_snapshot,validate_process_config,READ_ACCESS
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest,APPLICATION_MODE_READONLY_LIVE_PERCEPTION,APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
from automation_studio.services.input_service import InputService,InputBackend,InputResult,_run_dispatch_final_admission
from automation_studio.services.window_service import WindowService
from automation_studio.runtime_plan.capture_contract import FrameSnapshot

pytestmark=pytest.mark.skipif(sys.platform!='win32',reason='Windows authorized process observation/native Host')


@pytest.fixture(scope='session')
def native_exe():return build_host()


@pytest.fixture
def native(native_exe,tmp_path):
    def launch(*extra):
        p=subprocess.Popen([str(native_exe),'--click-memory-benchmark','--readonly-fixture','--warmup','0','--samples','1',
            '--initial-delay-ms','100','--response-timeout-ms','15000','--linger-ms','250','--output',str(tmp_path/'host.json'),*extra],creationflags=0x08000000)
        hwnd=find_host_window(p.pid);time.sleep(.14)
        return p,read_grant(p.pid,hwnd)
    p,grant=launch()
    try:yield p,grant,launch
    finally:
        if p.poll() is None:
            u=C.WinDLL('user32');u.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
            u.PostMessageW(grant['window_hwnd'],0x10,0,0);p.wait(timeout=5)


def product(tmp_path,grant,*,samples=1):
    path=prepare(tmp_path/'blueprint',grant,samples=samples)
    info=WindowService().window_info(grant['window_hwnd']);assert info and info.client_rect
    world=PlanarWorld(rounds=1,width=info.client_rect.width,height=info.client_rect.height)
    p=PaintedProduct(world);p.window_service.info=info
    class Capture:
        closed=False
        def capture_frame(self,*,region,frame_id):
            raise AssertionError('Independent structured source must not start capture')
        def close(self,*a,**kw):self.closed=True
    p.capture_provider=Capture();recorder=RecordingInput(world)
    class Backend(InputBackend):
        name='bound_foreground_pyautogui'
        def execute(self,r):
            denied=_run_dispatch_final_admission(r,r.metadata)
            if denied:
                return InputResult(ok=False,action=r.action,backend=r.backend,dry_run=False,
                    error='OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:'+denied['reason'],metadata=dict(r.metadata))
            result=recorder._deliver_recorded(r)
            result.metadata.update(r.metadata)
            return result
    recorder.register_backend(Backend());p.input_service=recorder
    return path,p,recorder


def test_real_cross_process_read_only_pod_and_identity(native):
    p,grant,_=native
    value=read_published_snapshot(grant)
    data=value['snapshot'];proof=value['process_provenance']
    assert data['target']['available'] and data['target']['id']=='target.0'
    assert data['window_hwnd']==grant['window_hwnd'] and data['generation']==grant['creation_time_filetime']
    assert proof['pid']==p.pid and proof['architecture']=='x64'
    assert proof['read_access_mask']==READ_ACCESS==0x1010 and not proof['input_authority']
    assert proof['seqlock_sequence']%2==0 and proof['executable_sha256']==grant['exe_sha256']
    assert value['read_clock']['monotonic']==proof['read_completed_monotonic']
    assert value['read_clock']['unix_ms']>=data['produced_at_unix_ms']


@pytest.mark.parametrize('fault',['pid','creation','hash','architecture','layout','permission'])
def test_actual_process_identity_layout_and_permissions_fail_closed(native,fault):
    _,grant,_=native;c=deepcopy(grant)
    if fault=='pid':c['pid']+=1
    if fault=='creation':c['creation_time_filetime']+=1
    if fault=='hash':c['exe_sha256']='0'*64
    if fault=='architecture':c['architecture']='x86'
    if fault=='layout':c['layout']['abi_version']=999
    if fault=='permission':c['authorization']='WRITE_PROCESS_MEMORY'
    with pytest.raises((OSError,ValueError)):read_published_snapshot(c)


def test_exited_process_cannot_reuse_read_grant(native):
    p,grant,_=native
    u=C.WinDLL('user32');u.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
    u.PostMessageW(grant['window_hwnd'],0x10,0,0);p.wait(timeout=5)
    with pytest.raises((OSError,ValueError)):read_published_snapshot(grant)


def test_memory_observer_evidence_scene_and_canonical_runner_without_player(app,tmp_path,native,monkeypatch):
    import automation_studio.unified_perception as perception
    monkeypatch.setattr(perception,'CaptureBackendV2Session',lambda *a,**k:pytest.fail('Memory source created Capture session'))
    _,grant,_=native;path,p,recorder=product(tmp_path,grant)
    try:
        out=p.run(CanonicalApplicationRunRequest(project_path=readonly_plan(path),execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION))
    finally:p.capture_provider.close()
    assert out.receipt.ok,out.receipt.error
    scene=p.scenes[-1]
    (tmp_path/'scene.json').write_text(json.dumps(scene,ensure_ascii=False,indent=2),encoding='utf-8')
    # Concurrent native publication may intersect a single seqlock read. The
    # contract rejects that sample; no automatic read retry is permitted.
    if not scene['entities']:
        assert 'PROCESS_SNAPSHOT_INCONSISTENT' in scene['observations']['published_target']['reason'],scene['observations']
        assert not recorder.requests and not scene['observations']['published_target']['authoritative_absence']
        return
    assert len(scene['entities'])==1 and scene['player']['position'] is None,scene['observations']
    record=scene['perception']['resolved_evidence'][0]
    meta=record['source_provenance'][0]['structured_state']
    assert record['status']=='accepted' and record['source_types']==['structured_state_memory']
    assert meta['provider_kind']=='process_memory' and meta['process']['pid']==grant['pid']
    assert meta['process']['read_completed_monotonic']>=meta['observed_at_monotonic']
    assert not meta['synchronized_with_capture'] and not recorder.requests
    assert out.receipt.unique_runner
    assert scene['frame_id']=='' and scene['perception']['frame_manifest']=={}
    assert scene['perception']['observation_manifest']['kind']=='structured'
    assert record['frame_id']=='' and record['observation_id']==scene['observation_id']


@pytest.mark.parametrize('size',[None,(720,480)])
@pytest.mark.parametrize('temporal',[True,False])
def test_canonical_recording_click_consumes_exact_target_but_does_not_fake_host_success(app,tmp_path,native,size,temporal):
    _,grant,_=native
    if size:
        u=C.WinDLL('user32');u.SetWindowPos.argtypes=[W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT]
        assert u.SetWindowPos(grant['window_hwnd'],None,0,0,*size,0x16)
        time.sleep(.04)
    path,p,recorder=product(tmp_path,grant)
    if not temporal:
        bp=load_blueprint_v2(path)
        removed={n.id for n in bp.nodes if n.spec=='resource.temporal_scene_profile'}
        bp.nodes=[n for n in bp.nodes if n.id not in removed]
        bp.resources=[r for r in bp.resources if r.resource_type!='temporal_scene_profile']
        bp.edges=[e for e in bp.edges if e.src_node not in removed and e.dst_node not in removed]
        observe=next(n for n in bp.nodes if n.id=='observe')
        observe.params.pop('temporal_scene_profile',None)
        observe.params.pop('temporal_scene_profile_id',None)
        save_blueprint_v2(bp,path)
    try:
        out=p.run(CanonicalApplicationRunRequest(project_path=path,execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True,max_steps=200,run_timeout_ms=12000))
    finally:p.capture_provider.close()
    (tmp_path/'contract.json').write_text(json.dumps(dict(receipt=out.receipt.to_dict(),outputs=out.result.data_outputs if out.result else {},
        diagnostics=out.service_diagnostics,physical_input_count=0),default=str,indent=2),encoding='utf-8')
    assert out.receipt.ok,out.receipt.error
    assert out.receipt.unique_runner and out.result.visited.count('click')==1
    assert len(recorder.requests)==1 and recorder.requests[0].action=='mouse_click'
    target=out.result.action_targets['target'];assert target['metadata']['dispatch_final_admission']['required']
    assert target['metadata']['entity_evidence_admission']['ok']
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    final=out.service_diagnostics['supervised_desktop_io']['dispatch_final_admission']
    assert final['success_count']>=1 and final['priority_revalidation_wait_success_count']==0
    assert target['metadata']['dispatch_final_admission']['source_kind']=='observation'
    assert 'source_frame_captured_at_monotonic' not in target['metadata']
    assert not out.service_diagnostics['capture_backend_product']['capture_materialized']
    # A recording receipt is not a physical effect. Host still waits for a real click.
    assert read_published_snapshot(grant)['snapshot']['target']['available'] is True


@pytest.mark.parametrize('key',['f8','f9'])
def test_memory_condition_to_keyboard_uses_existing_input_and_target_admission(app,tmp_path,native,key):
    _,grant,_=native;path,p,recorder=product(tmp_path,grant)
    bp=load_blueprint_v2(path)
    click=next(n for n in bp.nodes if n.id=='click');click.spec='input.key_press';click.params=dict(key=key,duration=0)
    for resource in bp.resources:
        if resource.resource_type=='supervised_desktop_io_policy':resource.value['allowed_actions']=['key_press']
    save_blueprint_v2(bp,path)
    out=p.run(CanonicalApplicationRunRequest(project_path=path,execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,max_steps=200,run_timeout_ms=12000))
    assert out.receipt.ok,out.receipt.error
    assert out.receipt.unique_runner and out.result.visited.count('new')==1
    assert len(recorder.requests)==1 and recorder.requests[0].action=='key_press' and recorder.requests[0].key==key
    assert recorder.requests[0].metadata['action_target']['metadata']['dispatch_final_admission']['source_kind']=='observation'
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    assert not p.world.held  # Recording only; no OS key event is sent.


def test_absent_input_authorization_cannot_click(app,tmp_path,native):
    _,grant,_=native;path,p,recorder=product(tmp_path,grant)
    out=p.run(CanonicalApplicationRunRequest(project_path=path,execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=False))
    p.capture_provider.close();assert not out.receipt.ok and not recorder.requests


def test_stale_process_identity_is_rejected_through_saved_observer(app,tmp_path,native):
    _,grant,_=native;grant=deepcopy(grant);grant['creation_time_filetime']+=1
    path,p,recorder=product(tmp_path,grant)
    out=p.run(CanonicalApplicationRunRequest(project_path=readonly_plan(path),execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION));p.capture_provider.close()
    assert out.receipt.ok and not p.scenes[-1]['entities'] and not recorder.requests
    assert 'PROCESS_IDENTITY_CHANGED' in p.scenes[-1]['observations']['published_target']['reason']


def test_frozen_native_sequence_does_not_refresh_or_reauthorize(app,tmp_path,native_exe):
    proc=subprocess.Popen([str(native_exe),'--click-memory-benchmark','--readonly-fixture','--freeze-snapshot','--warmup','0','--samples','1','--initial-delay-ms','100','--response-timeout-ms','3000','--linger-ms','250','--output',str(tmp_path/'frozen.json')],creationflags=0x08000000)
    try:
        hwnd=find_host_window(proc.pid);grant=read_grant(proc.pid,hwnd);time.sleep(.15)
        from automation_studio.unified_perception import DeclarativeObserverProfile
        from automation_studio.structured_state_provider import FileStructuredStateObserver
        path,p,recorder=product(tmp_path,grant);bp=load_blueprint_v2(path)
        profile=DeclarativeObserverProfile.from_dict(next(n for n in bp.nodes if n.id=='observe').params['perception_profile']['observers'][0])
        from automation_studio.framebus_latest_only import FrameSnapshot as BusFrame
        data=read_published_snapshot(grant)['snapshot'];frame=BusFrame(frame_id=1,backend_id='controlled',backend_generation=1,captured_at_monotonic=time.monotonic(),
            coordinate_space='window_client',content_size=tuple(data['content_size']),capture_region=tuple(data['capture_region']),payload=b'',metadata=(('captured_window_hwnd',str(hwnd)),))
        owner=FileStructuredStateObserver();a=owner(frame,profile);b=owner(replace(frame,frame_id=2),profile)
        assert a.matched, a.reason
        assert not b.matched and b.reason=='structured_state_unchanged', b.reason
        mixed=owner(replace(frame,frame_id=4,coordinate_space='screen'),profile)
        assert not mixed.matched and 'observation_coordinate_space_mismatch' in mixed.reason
        time.sleep(.55);c=owner(replace(frame,frame_id=3),profile)
        assert not c.matched and 'snapshot_stale' in c.reason and not c.authoritative_absence
    finally:proc.wait(timeout=6)


def test_same_target_id_is_not_clicked_again_when_snapshot_sequence_advances(app,tmp_path,native):
    _,grant,_=native;path,p,recorder=product(tmp_path,grant,samples=2)
    bp=load_blueprint_v2(path);next(n for n in bp.nodes if n.id=='gate').params['max_cycles']=3
    save_blueprint_v2(bp,path)
    out=p.run(CanonicalApplicationRunRequest(project_path=path,execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,max_steps=200,run_timeout_ms=12000));p.capture_provider.close()
    assert not out.receipt.ok  # Fixture never received a real click/new target.
    assert len(recorder.requests)==1 and out.result.visited.count('click')==1
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


def test_process_exit_between_target_and_issue_cancels_and_cleans(app,tmp_path,native):
    proc,grant,_=native;path,p,recorder=product(tmp_path,grant)
    def project(scene):
        p.scenes.append(dict(scene))
        if scene['entities'] and proc.poll() is None:
            u=C.WinDLL('user32');u.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
            u.PostMessageW(grant['window_hwnd'],0x10,0,0);proc.wait(timeout=5)
    p.set_scene_state_projection_observer_factory(lambda _:project)
    out=p.run(CanonicalApplicationRunRequest(project_path=path,execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,max_steps=200,run_timeout_ms=12000));p.capture_provider.close()
    assert not out.receipt.ok and not recorder.requests
    assert recorder.rejects and not recorder.rejects[0]['admitted']
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


def test_actual_memory_seqlock_disagreement_is_rejected_without_retry(native,monkeypatch):
    from automation_studio.authorized_process_memory import WindowsReadProcess,HEADER
    _,grant,_=native;original=WindowsReadProcess.read;headers=[]
    def inconsistent(self,handle,address,size):
        raw=original(self,handle,address,size)
        if size==HEADER.size:
            headers.append(raw)
            if len(headers)==2:
                fields=list(HEADER.unpack(raw));fields[3]+=2;raw=HEADER.pack(*fields)
        return raw
    monkeypatch.setattr(WindowsReadProcess,'read',inconsistent)
    with pytest.raises(ValueError,match='SNAPSHOT_INCONSISTENT'):read_published_snapshot(grant)
    assert len(headers)==2


def test_benchmark_reports_each_timing_boundary_and_unknowns_without_inventing_samples():
    from tools.authorized_memory_click_benchmark import timing_report
    native=dict(samples=[dict(ordinal=0,warmup=True,responded=True,latency_ms=12,input_qpc=1012),
        dict(ordinal=1,warmup=False,responded=True,latency_ms=30,input_qpc=1030),
        dict(ordinal=2,warmup=False,responded=False,latency_ms=0,input_qpc=0)],wrong_click_count=1,duplicate_click_count=0,warmup_count=1,sample_count=2)
    meta=dict(action_target=dict(metadata=dict(target_id='target:target.1',scene_observed_at_ms=100000)),
        input_dispatch_started_at_monotonic=100.02)
    diagnostics=dict(supervised_desktop_io=dict(receipts=[dict(input_result=dict(ok=True,metadata=meta))]))
    result=timing_report(native,diagnostics,[dict(entity_id='target.1',matched=True,production_to_read_ms=4)],
        dict(qpc=1000,frequency=1000,monotonic=100.,uncertainty_ms=16))
    assert result['end_to_end_ms']['count']==1 and result['end_to_end_ms']['p50']==30
    assert result['production_to_read_ms']['p50']==4
    assert result['scene_publish_to_dispatch_ms']['p50']==pytest.approx(20)
    assert result['dispatch_start_to_host_ms_estimate']['p50']==pytest.approx(10)
    assert result['timeout_rate']==.5 and result['wrong_clicks_per_requested_trial']==pytest.approx(1/3)
    assert timing_report({}, {}, [], {})['end_to_end_ms']['count']==0


def test_original_keyboard_host_mode_remains_non_click_and_can_timeout_without_input(native_exe,tmp_path):
    report=tmp_path/'keyboard.json'
    proc=subprocess.Popen([str(native_exe),'--readonly-fixture','--warmup','0','--samples','1',
        '--initial-delay-ms','50','--response-timeout-ms','100','--linger-ms','250','--output',str(report)],creationflags=0x08000000)
    assert proc.wait(timeout=6)==0
    result=json.loads(report.read_text(encoding='utf-8'))
    assert not result['click_memory_mode'] and result['timeout_count']==1 and result['response_count']==0
    assert result['calibration_sendinput_failures']==0 and result['wm_keydown_count']==0
    assert result['input_boundary']=='wm_keydown_queryperformancecounter_on_host_message_thread'


def test_benchmark_authors_zero_pause_via_formal_transport(native,tmp_path):
    _,grant,_=native;path=prepare(tmp_path,grant)
    project=load_blueprint_v2(path)
    transport=next(r.value for r in project.resources if r.resource_type=='output_transport')
    assert transport['backend_id']=='bound_foreground_pyautogui'
    assert transport['settings']['post_action_pause_ms']==0
    from automation_studio.services.input_service import _pyautogui_pause_scope
    pyauto=SimpleNamespace(PAUSE=.1,FAILSAFE=True)
    with _pyautogui_pause_scope(pyauto,{'output_transport_settings':transport['settings']}):
        assert pyauto.PAUSE==0 and pyauto.FAILSAFE is True
    assert pyauto.PAUSE==.1 and pyauto.FAILSAFE is True


def test_benchmark_rejects_unsupported_pynput_before_starting_host(monkeypatch):
    import tools.authorized_memory_click_benchmark as tool
    monkeypatch.setattr(sys,'argv',['benchmark','--backend','bound_foreground_pynput'])
    monkeypatch.setattr(tool,'build_host',lambda:pytest.fail('unsupported backend started Host'))
    with pytest.raises(SystemExit) as stopped:tool.main()
    assert stopped.value.code==2


def test_memory_worker_reused_within_run_but_not_across_runs(native):
    _, grant, _ = native
    from automation_studio.structured_state_provider import FileStructuredStateObserver
    from automation_studio.external_integration import ExternalInvocationRequest, EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE
    observer = FileStructuredStateObserver()
    try:
        for index, run_id in enumerate(("memory_session_one", "memory_session_one", "memory_session_two")):
            result = observer.host.invoke(ExternalInvocationRequest(
                request_id=f"memory_reuse_{index}",
                run_id=run_id,
                provider_id="koyori.structured_state_memory",
                capability_id="snapshot.read",
                invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
                arguments={"process": grant},
                timeout_ms=1000,
            ))
            assert result.status == "SUCCEEDED", (result.error_code, result.detail)
            assert result.structured_content["snapshot"]["window_hwnd"] == grant["window_hwnd"]
        diag = observer.host.diagnostics()
        assert diag["started_count"] == 2, diag
        assert diag["reused_count"] == 1, diag
        assert diag["reused_worker_count"] == 2, diag
        assert observer.host.cancel_run("memory_session_one") == 1
        assert observer.host.diagnostics()["reused_worker_count"] == 1
        # Unscoped observations have no canonical Run lifetime to own a reused worker.
        # They must keep the original one-shot worker behavior.
        for index in range(2):
            result = observer.host.invoke(ExternalInvocationRequest(
                request_id=f"memory_unscoped_{index}",
                run_id="",
                provider_id="koyori.structured_state_memory",
                capability_id="snapshot.read",
                invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
                arguments={"process": grant},
                timeout_ms=1000,
            ))
            assert result.status == "SUCCEEDED", (result.error_code, result.detail)
        diag = observer.host.diagnostics()
        assert diag["started_count"] == 4, diag
        assert diag["reused_count"] == 1, diag
        assert diag["reused_worker_count"] == 1, diag
    finally:
        observer.close()
    assert observer.host.diagnostics()["reused_worker_count"] == 0
