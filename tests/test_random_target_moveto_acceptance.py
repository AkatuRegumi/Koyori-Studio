"""Isolated rendered-world tests. No Windows input or real WGC qualification."""
from dataclasses import replace
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest
pytest.importorskip('PySide6')
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage,QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tools.random_target_tracking_host import World,TITLE,create_window,paint_world
from tools.random_target_moveto_acceptance import prepare,summarize,timing_summary
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product,RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest,APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import _DeterministicApplicationService
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.input_service import InputBackend,InputService,InputResult,_run_dispatch_final_admission
from automation_studio.services.window_service import RectInfo


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_world_no_motion_without_input_and_release_stops_it():
    w=World();w.advance(10);x=w.player_x;w.advance(10.05);assert w.player_x==x
    w.key('a',True,10.05);w.advance(10.1);assert w.player_x<x
    w.key('a',False,10.1);x=w.player_x;w.advance(10.15);assert w.player_x==x and not w.held
    assert not w.rounds


def test_expired_native_call_never_renews_or_adds_another_hold():
    from automation_studio.controller_product import SupervisedSemanticPulseDriver
    from automation_studio.game_control_profile import default_wasd_game_control_profile,SemanticControlAction
    clock=[10.0];events=[];sleeps=[]
    class Runtime:
        real_input=True;ownership=SimpleNamespace(clean=True)
        def execute(self,node,plan):
            if node.op=='key_down':
                assert node.dispatch_final_admission(clock[0])['admitted']
                clock[0]+=.14
            events.append((node.op,clock[0]))
            return SimpleNamespace(ok=True,detail='isolated',input_result={})
        def release_all(self,reason):return True
    driver=SupervisedSemanticPulseDriver(profile=default_wasd_game_control_profile(),supervised_runtime=Runtime(),
        plan=None,owner='timing-test',monotonic_fn=lambda:clock[0],sleep_fn=sleeps.append)
    assert driver.pulse(SemanticControlAction.MOVE_LEFT,70)
    assert events==[('key_down',10.14),('key_up',10.14)] and not sleeps
    timing=driver.receipts[0]['pulse_timing']
    assert timing['deadline_monotonic']==pytest.approx(10.07)
    assert timing['hold_wait_budget_exhausted'] and not timing['deadline_renewed']
    assert driver._pulse_deadline is None and driver.input_clean


def test_timing_summary_keeps_failed_current_round_and_native_latency_separate():
    report={'receipt':{'run_state':'failed'},'external':{
        'current':{'round':3,'started_at':20.0},'key_events':[
            {'round':3,'at':20.5,'key':'a','down':True},{'round':3,'at':20.5,'key':'a','down':False}]},
        'rounds':[{'round':3,'controller':{'reason':'negative observed','elapsed_ms':525,'receipts':[
            {'dispatch_id':'move:27','status':'TIMEOUT','payload':{'input_receipts':[
                {'phase':'key_down','input_result':{'elapsed_ms':140.2}}]}}]}}],
        'trace':{'entries':[{'event':'run_started'},{'event':'product_run_terminal','attributes':{
            'result_summary':[['run_elapsed_ms',8313]]}}]}}
    before=json.dumps(report,sort_keys=True)
    timing=timing_summary(report);row=timing['rounds'][0]
    assert timing['runner_starts']==1 and timing['runner_elapsed_ms']==8313
    assert row['target_spawn_to_first_received_key_ms']==500
    assert row['first_received_key_to_contact_ms'] is None
    assert row['external_received_hold_ms']['max']==0
    assert row['key_down_call_ms']['max']==140.2 and len(row['failed_atomic_actions'])==1
    assert json.dumps(report,sort_keys=True)==before


def test_collision_latched_before_next_random_goal():
    w=World(rounds=2);w.advance(10)
    # World's geometry unit test only, never evidence of controller tracking.
    w.player_x=w.target_x;target=w.target_x;w.advance(10.02)
    assert w.current['collision'] and not w.rounds
    w.held.add('a');w.advance(11.5);assert w.target_x==target
    w.held.clear();w.advance(11.6)
    assert len(w.rounds)==1 and w.target_x!=target
    assert 'player_x' not in w.report() and 'target_x' not in w.report()


def test_qt_keys_and_close_release_world_state(app,tmp_path):
    w=World();report=tmp_path/'external.json';window=create_window(w,report)
    window.show();app.processEvents();start=w.player_x
    QTest.keyPress(window,Qt.Key_D);w.advance(time.monotonic()+.05)
    assert w.player_x>start
    QTest.keyRelease(window,Qt.Key_D);assert not w.held
    QTest.keyClick(window,Qt.Key_M);assert w.extra_target
    QTest.keyClick(window,Qt.Key_H);assert w.hidden_target
    QTest.keyClick(window,Qt.Key_Escape);assert w.paused and not w.held
    window.close();app.processEvents()
    assert json.loads(report.read_text(encoding='utf-8'))['closed']


def test_author_formal_wgc_pixel_only_bounded_graph(tmp_path):
    paths=prepare(tmp_path/'new')
    p=load_blueprint_v2(paths['movement']['path']);plan=compile_saved_blueprint_product(paths['movement']['path']).plan
    assert plan.meta['runtime_plan_handbuilt'] is False
    assert not p.settings['real_input'] and not p.meta['input_armed']
    assert next(r for r in p.resources if r.resource_type=='capture_transport').value['provider_id']=='wgc_window'
    assert next(r for r in p.resources if r.resource_type=='window_binding').value['title_match']==dict(mode='exact',value=TITLE)
    assert next(n for n in p.nodes if n.id=='round_gate').params['max_cycles']==20
    policy=next(r for r in p.resources if r.resource_type=='supervised_desktop_io_policy')
    assert policy.value['max_total_duration_ms']==p.settings['run_timeout_ms']==180000
    assert policy.value['max_actions']==2000
    assert next(n for n in p.nodes if n.id=='round_gate').params['max_elapsed_ms']==175000
    move=next(n for n in p.nodes if n.id=='move')
    assert move.params['require_entity_evidence'] and not move.params['require_scene_context']
    assert {e.dst_node for e in p.edges if e.src_node=='move' and e.src_port in ['failure','cancelled','timeout']}=={'failed','cancelled','timeout'}
    assert not any('external-world' in json.dumps(r.value) for r in p.resources)
    before=Path(paths['movement']['path']).read_bytes()
    with pytest.raises(ValueError,match='never overwrite'):prepare(tmp_path/'new')
    assert Path(paths['movement']['path']).read_bytes()==before
    with pytest.raises(ValueError,match='Unknown formal'):prepare(tmp_path/'invalid',backend='invented')
    assert not (tmp_path/'invalid').exists()


class PaintedProvider:
    """Rendered RGB fixture, explicitly NOT real WGC."""
    provider_id='isolated_painted_world'
    def __init__(self,world,fault=''):self.world=world;self.closed=False;self.fault=fault;self.count=0
    def capture_frame(self,*,region,frame_id):
        self.count+=1;self.world.advance(time.monotonic())
        fault=self.fault
        if fault.startswith('late_'):fault=fault[5:] if self.count>=4 else ''
        if fault=='missing':self.world.hidden_target=True
        if fault=='ambiguous':self.world.extra_target=True
        image=QImage(self.world.width,self.world.height,QImage.Format_ARGB32)
        painter=QPainter(image);paint_world(painter,self.world);painter.end()
        frame=FrameSnapshot(width=image.width(),height=image.height(),pixel_format='BGRA',
            data=bytes(image.bits()),bytes_per_line=image.bytesPerLine(),frame_id=frame_id,
            source=self.provider_id,provider_id=self.provider_id,coordinate_space='window_client',region=region,
            metadata={'backend_generation':1,'device_generation':1})
        return SimpleNamespace(ok=True,captured=True,frame=frame,error='')
    def close(self,*args,**kwargs):self.closed=True


class RecordingInput(InputService):
    """Isolated fake transport only; receives formal InputRequests."""
    def __init__(self,world):
        super().__init__()
        self.world=world;self.requests=[];self.rejects=[]
        orig_backends=dict(self._backends)
        self._backends={'dry_run':self._backends['dry_run']}
        owner=self
        for backend_id,orig in orig_backends.items():
            if backend_id=='dry_run':continue
            class _Backend(InputBackend):
                name=backend_id
                def execute(self,r):return owner._deliver_recorded(r)
            backend=_Backend()
            if hasattr(orig,'preflight_transport_settings'):
                backend.preflight_transport_settings=orig.preflight_transport_settings
            self.register_backend(backend)
    def execute(self,r):
        if r.action=='key_down' and getattr(self,'_dispatch_validator',None) is None:
            denied=_run_dispatch_final_admission(r,r.metadata)
            if denied:
                self.rejects.append(denied)
                return InputResult(ok=False,action=r.action,backend=r.backend,dry_run=False,error='OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:'+denied['reason'])
        result=super().execute(r)
        rejected=(result.metadata or {}).get('output_dispatch_final_admission',{})
        if rejected.get('admitted') is False:self.rejects.append(rejected)
        return result
    def _deliver_recorded(self,r):
        if r.action=='key_down':
            self.before_native_apply(r)
        self.requests.append(r)
        if r.action in {'key_down','key_up'}:self.world.key(r.key,r.action=='key_down',time.monotonic())
        return InputResult(ok=True,action=r.action,backend=r.backend,key=r.key,hwnd=r.hwnd,
            dry_run=False,requires_foreground=True,foreground_activated=True,safety_confirmed=True,
            real_input_enabled=True,resolved_window={'hwnd':r.hwnd},metadata={'isolated_recording_transport':True})

    def before_native_apply(self,r):
        """Fixture seam AFTER final admission, like an OS call that returns late."""


class PaintedProduct(_DeterministicApplicationService):
    def __init__(self,world,fault=''):
        super().__init__();self.world=world;self.capture_provider=PaintedProvider(world,fault)
        rect=RectInfo(100,100,100+world.width,100+world.height)
        self.window_service.info=replace(self.window_service.info,title=TITLE,rect=rect,client_rect=rect)
        self.input_service=RecordingInput(world);self.scenes=[]
        self.set_scene_state_projection_observer_factory(lambda _:lambda s:self.scenes.append(dict(s)))
    def _build_application_services(self,request):
        return RuntimeServiceBundle(capture_window_service=self.window_service,input_window_service=self.window_service,
            mss_capture_provider=self.capture_provider,input_service=self.input_service,input_sleep_fn=time.sleep,
            input_now_ms=lambda:int(time.time()*1000))


def fixture_plan(tmp_path,rounds):
    r=prepare(tmp_path/'case',backend='bound_foreground_pyautogui');path=Path(r['movement']['path'])
    p=load_blueprint_v2(path)
    # ONLY this isolated fixture swaps WGC for painted image capture.
    next(x for x in p.resources if x.resource_type=='capture_transport').value['provider_id']='mss_window_client'
    next(n for n in p.nodes if n.id=='round_gate').params['max_cycles']=rounds
    save_blueprint_v2(p,path);return path


class DelayedNativeInput(RecordingInput):
    def __init__(self,world,delays):
        super().__init__(world);self.delays=delays;self.downs=0
    def before_native_apply(self,r):
        self.downs+=1
        if self.delays(self.downs):
            # No movement during the native stall. Key delivery only happens
            # when execute resumes, reproducing the real down/up coincidence.
            self.world.advance(time.monotonic())
            time.sleep(.14)
            self.world.advance(time.monotonic())


class EdgeWorld(World):
    """Deterministic external fixture, never a product perception input."""
    def _new_target(self,now):
        if not self.rounds:self.player_x=self.width-40.
        super()._new_target(now)
        self.target_x=40. if not self.rounds else self.width-40.
        self.current.update(initial_distance=abs(self.target_x-self.player_x),
                            target_side='left' if self.target_x<self.player_x else 'right')


def test_full_width_both_directions_survive_expired_native_pulses(app,tmp_path):
    path=fixture_plan(tmp_path,2);world=EdgeWorld(rounds=2);service=PaintedProduct(world)
    service.input_service=DelayedNativeInput(world,lambda n:world.current['key_downs']==26)
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        max_steps=5000,run_timeout_ms=30000,skip_wait=False,event_retention=16000),detailed_view_projection=False)
    world.advance(time.monotonic())
    report=summarize(outcome,world.report(),service.scenes)
    cs=[r['controller'] for r in report['rounds']]
    (tmp_path/'edge-result.json').write_text(json.dumps(report,default=str),encoding='utf-8')
    assert outcome.receipt.ok,[(c['reason'],c['atomic_action_count']) for c in cs]
    assert len(world.rounds)==len(cs)==2
    assert [r['target_side'] for r in world.rounds]==['left','right']
    assert all(r['initial_distance']>=780 and r['collision'] for r in world.rounds)
    assert [c['shortened_pulse_reobservations'] for c in cs]==[1,1]
    assert any(r['status']=='TIMEOUT' for c in cs for r in c['receipts'])
    assert all(c['verified'] and c['arrival_confirmations']==2 for c in cs)
    timing=timing_summary(report)
    assert timing['runner_starts']==1 and timing['runner_elapsed_ms']>0
    assert [r['shortened_pulse_reobservations'] for r in timing['rounds']]==[1,1]
    assert all(len(r['failed_atomic_actions'])==1 for r in timing['rounds'])
    assert timing['input_release_confirmed']
    assert not world.held and outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    assert outcome.service_diagnostics['capture_backend_product']['closed']
    service.capture_provider.close()


@pytest.mark.parametrize('fault',['missing','ambiguous','generation','target_changed','opposite_motion','release_failed','ordinary_no_motion'])
def test_no_progress_continuation_never_accepts_unproven_or_changed_facts(app,tmp_path,fault):
    path=fixture_plan(tmp_path,1);world=World();service=PaintedProduct(world)
    if fault=='ordinary_no_motion':
        world.speed=0
    else:
        service.input_service=DelayedNativeInput(world,lambda n:n==1)
    original=service.capture_provider.capture_frame
    def frame(**kwargs):
        if service.capture_provider.count>=2:
            if fault=='missing':world.hidden_target=True
            if fault=='ambiguous':world.extra_target=True
            if fault=='target_changed':world.target_x=650
            if fault=='opposite_motion':world.player_x=400
        result=original(**kwargs)
        if fault=='generation' and service.capture_provider.count==3:
            # Change the actual WindowService geometry. The outer official MSS
            # adapter owns window/backend generations and derives them itself;
            # changing the inner RGB fixture's metadata cannot impersonate it.
            info=service.window_service.info
            rect=replace(info.rect,left=info.rect.left+1,right=info.rect.right+1)
            client=replace(info.client_rect,left=info.client_rect.left+1,right=info.client_rect.right+1)
            service.window_service.info=replace(info,rect=rect,client_rect=client)
        return result
    service.capture_provider.capture_frame=frame
    if fault=='release_failed':
        execute=service.input_service.execute
        def dispatch(r):
            result=execute(r)
            if r.action=='key_up':result=replace(result,ok=False,error='isolated release unattested')
            return result
        service.input_service.execute=dispatch
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        max_steps=5000,run_timeout_ms=10000,skip_wait=False),detailed_view_projection=False)
    c=outcome.result.data_outputs['move']['controller_result']
    assert not outcome.receipt.ok and not c['verified']
    assert c['shortened_pulse_reobservations']==0
    assert sum(r.action=='key_down' for r in service.input_service.requests)==1
    assert not world.rounds and not world.held
    assert outcome.service_diagnostics['capture_backend_product']['closed']
    service.capture_provider.close()


@pytest.mark.parametrize('budget',['tick','duration','global'])
def test_shortened_pulse_continuation_cannot_renew_original_budgets(app,tmp_path,budget):
    path=fixture_plan(tmp_path,1);world=World();service=PaintedProduct(world)
    service.input_service=DelayedNativeInput(world,lambda n:True)
    p=load_blueprint_v2(path);move=next(n for n in p.nodes if n.id=='move')
    move.params.update(max_ticks=1 if budget=='tick' else 48,max_duration_ms=100 if budget=='duration' else 7000)
    save_blueprint_v2(p,path)
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        max_steps=5000,run_timeout_ms=100 if budget=='global' else 10000,skip_wait=False),detailed_view_projection=False)
    assert not outcome.receipt.ok and not world.held and not world.rounds
    assert sum(r.action=='key_down' for r in service.input_service.requests)<=1
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    assert outcome.service_diagnostics['capture_backend_product']['closed']
    service.capture_provider.close()


def test_repeated_expired_native_pulses_stop_at_existing_stuck_budget(app,tmp_path):
    path=fixture_plan(tmp_path,1);world=World();service=PaintedProduct(world)
    service.input_service=DelayedNativeInput(world,lambda n:True)
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        max_steps=5000,run_timeout_ms=10000,skip_wait=False),detailed_view_projection=False)
    c=outcome.result.data_outputs['move']['controller_result']
    assert not outcome.receipt.ok and not c['verified']
    assert c['reason']=='CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS'
    assert c['atomic_action_count']==c['shortened_pulse_reobservations']==3
    assert all(r['status']=='TIMEOUT' for r in c['receipts'])
    assert not world.rounds and not world.held
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    service.capture_provider.close()


def test_twenty_random_contacts_via_pixels_standard_runner_and_cleanup(app,tmp_path):
    path=fixture_plan(tmp_path,20);world=World(seed=2831);service=PaintedProduct(world)
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        skip_wait=False,max_steps=5000,run_timeout_ms=180000,event_retention=16000),detailed_view_projection=False)
    world.advance(time.monotonic())
    report=summarize(outcome,world.report(),service.scenes)
    assert report['qualified'],(outcome.receipt.to_dict(),getattr(outcome.result,'error',''),len(report['rounds']),world.report())
    assert report['validation_tier']=='ISOLATED_PRODUCT' and not report['windows_real_qualified']
    assert not summarize(outcome,world.report(),service.scenes,validation_tier='WINDOWS_REAL_INPUT')['qualified']
    unbalanced=world.report();unbalanced['key_events']=[e for e in world.key_events if e['down']]
    assert not summarize(outcome,unbalanced,service.scenes)['qualified']
    assert len(world.rounds)==20 and len(report['rounds'])==20
    assert not service.input_service.rejects and service.capture_provider.count>40
    assert {r.key for r in service.input_service.requests if r.action=='key_down'}=={'a','d'}
    assert not world.held and outcome.service_diagnostics['capture_backend_product']['closed']
    assert outcome.service_diagnostics['capture_backend_product']['perception']['active_lease_count']==0
    # MSS owns its adapter; this injected painted fixture is caller-owned.
    service.capture_provider.close();assert service.capture_provider.closed
    assert len({s['frame_id'] for s in service.scenes})>40
    (tmp_path/'isolated-result.json').write_text(json.dumps(report,default=str),encoding='utf-8')


@pytest.mark.parametrize('fault',['late_missing','late_ambiguous'])
def test_loss_after_movement_releases_and_does_not_claim_arrival(app,tmp_path,fault):
    path=fixture_plan(tmp_path,1);world=World();service=PaintedProduct(world,fault)
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        max_steps=5000,run_timeout_ms=10000,skip_wait=False))
    assert not outcome.receipt.ok
    assert any(r.action=='key_down' for r in service.input_service.requests)
    assert not world.held and not world.rounds
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    assert outcome.service_diagnostics['capture_backend_product']['closed']
    service.capture_provider.close()


def test_launcher_cancel_is_no_canonical_run_and_closes_only_its_host(tmp_path,monkeypatch):
    import tools.random_target_moveto_acceptance as tool
    import tools.layer6m_external_reactive_latency_benchmark as previous
    import automation_studio.capture_source_registry as bindings
    import automation_studio.services.window_service as windows
    import automation_studio.canonical_application_run_service as application
    r=prepare(tmp_path/'cancel',backend='bound_foreground_pyautogui')
    closed=[]
    class Process:
        returncode=None
        def poll(self):return self.returncode
        def wait(self,timeout):self.returncode=0;return 0
    process=Process()
    monkeypatch.setattr(tool.subprocess,'Popen',lambda *a,**k:process)
    monkeypatch.setattr(bindings,'resolve_window_target',lambda *a,**k:SimpleNamespace(hwnd=123))
    monkeypatch.setattr(windows,'WindowService',lambda:SimpleNamespace(window_info=lambda _:SimpleNamespace(hwnd=123)))
    monkeypatch.setattr(previous,'_request_host_close',lambda hwnd:closed.append(hwnd))
    monkeypatch.setattr('builtins.input',lambda _: 'CANCEL')
    class ReadonlyService:
        def run(self,request,**kwargs):
            assert request.execution_mode==application.APPLICATION_MODE_READONLY_LIVE_PERCEPTION
            assert not request.operator_confirmed_real_input
            return SimpleNamespace(receipt=SimpleNamespace(ok=True,to_dict=lambda:{'ok':True}),
                result=None,service_diagnostics={})
    monkeypatch.setattr(application,'CanonicalApplicationRunService',ReadonlyService)
    with pytest.raises(RuntimeError,match='Not authorized'):tool.run_live(r,tmp_path/'cancel','bound_foreground_pyautogui')
    assert closed==[123] and process.returncode==0


def test_failed_readonly_preflight_never_requests_input_authorization(tmp_path,monkeypatch):
    import tools.random_target_moveto_acceptance as tool
    import tools.layer6m_external_reactive_latency_benchmark as previous
    import automation_studio.capture_source_registry as bindings
    import automation_studio.services.window_service as windows
    import automation_studio.canonical_application_run_service as application
    r=prepare(tmp_path/'fail',backend='bound_foreground_pyautogui')
    class Process:
        returncode=None
        def poll(self):return self.returncode
        def wait(self,timeout):self.returncode=0
    process=Process();closed=[]
    monkeypatch.setattr(tool.subprocess,'Popen',lambda *a,**k:process)
    monkeypatch.setattr(bindings,'resolve_window_target',lambda *a,**k:SimpleNamespace(hwnd=123))
    monkeypatch.setattr(windows,'WindowService',lambda:SimpleNamespace(window_info=lambda _:SimpleNamespace(hwnd=123)))
    monkeypatch.setattr(previous,'_request_host_close',lambda hwnd:closed.append(hwnd))
    monkeypatch.setattr('builtins.input',lambda _:pytest.fail('No ARM prompt before WGC preflight succeeds'))
    class Service:
        def run(self,request,**kwargs):
            assert not request.operator_confirmed_real_input
            return SimpleNamespace(receipt=SimpleNamespace(ok=False,to_dict=lambda:{'ok':False}),result=None,service_diagnostics={})
    monkeypatch.setattr(application,'CanonicalApplicationRunService',Service)
    with pytest.raises(RuntimeError,match='preflight rejected'):tool.run_live(r,tmp_path/'fail','bound_foreground_pyautogui')
    assert closed==[123] and process.returncode==0


def test_near_goal_overshoot_reverses_from_new_pixel_observation(app,tmp_path):
    path=fixture_plan(tmp_path,1);world=World();world.speed=0
    # Isolated response fixture: an initial large displacement, then a smaller
    # reverse displacement. No coordinates are supplied to SceneState/Controller.
    world.target_x=world.player_x+22
    service=PaintedProduct(world)
    class Response(RecordingInput):
        moves=0
        def execute(self,r):
            result=super().execute(r)
            if result.ok and r.action=='key_down':
                distance=44 if self.moves==0 else 22
                self.world.player_x+=distance*(1 if r.key=='d' else -1)
                self.moves+=1
            return result
    service.input_service=Response(world)
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        max_steps=5000,run_timeout_ms=10000,skip_wait=False))
    c=outcome.result.data_outputs['move']['controller_result']
    assert outcome.receipt.ok,c
    assert c['direction_changes']>=1 and c['arrival_confirmations']==2 and c['input_clean']
    assert [r.key for r in service.input_service.requests if r.action=='key_down'][:2]==['d','a']
    assert not world.held and outcome.service_diagnostics['capture_backend_product']['closed']
    service.capture_provider.close()


@pytest.mark.parametrize('fault,reason',[('missing','TARGET_MISSING'),('ambiguous','TARGET_AMBIGUOUS')])
def test_pixel_loss_multi_instance_zero_dispatch(app,tmp_path,fault,reason):
    path=fixture_plan(tmp_path,1);world=World();service=PaintedProduct(world,fault)
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        max_steps=5000,run_timeout_ms=10000,skip_wait=False))
    assert not outcome.receipt.ok
    assert not service.input_service.requests and not world.rounds
    assert any(reason in s.get('navigation',{}).get('control_readiness',{}).get('reason','') for s in service.scenes)
    assert outcome.service_diagnostics['capture_backend_product']['closed'] and not world.held
    assert outcome.service_diagnostics['capture_backend_product']['perception']['active_lease_count']==0
    service.capture_provider.close();assert service.capture_provider.closed

