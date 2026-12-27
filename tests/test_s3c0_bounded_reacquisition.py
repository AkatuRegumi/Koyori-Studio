"""Controlled RGB + recording IO. Never physical input / Windows acceptance."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from dataclasses import replace
from copy import deepcopy
import json
import time
from collections import Counter
import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
from automation_studio.services.input_service import InputService, InputBackend
from tools.random_target_tracking_host import PlanarWorld
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_random_target_moveto_acceptance import app, PaintedProduct, RecordingInput, PaintedProvider


def run_case(tmp_path, *, enabled=False, fault='one', second=False):
    size=(920,620) if second else (640,480)
    world=PlanarWorld(rounds=1,width=size[0],height=size[1],speed_x=300,speed_y=300)
    world.player_x,world.player_y=80,350
    world.target_x,world.target_y=550 if second else 370,210
    world.player_rgb,world.target_rgb=((230,180,30),(60,210,120)) if second else ((40,120,230),(230,50,50))
    path=planar_plan(tmp_path,rounds=1);bp=load_blueprint_v2(path)
    node=next(n for n in bp.nodes if n.id=='move');node.params.update(max_ticks=80,max_duration_ms=10000)
    if enabled:node.params['reacquire_timeout_ms']=500
    temporal=next(r for r in bp.resources if r.resource_type=='temporal_scene_profile')
    temporal.value.update(enabled=True,loss_tolerance_frames=3,max_retained_age_ms=750)
    if fault=='identity_lost':temporal.value['loss_tolerance_frames']=0
    if fault=='persistent':
        temporal.value.update(loss_tolerance_frames=100,max_retained_age_ms=1000)
        node.params['reacquire_timeout_ms']=120
    if fault=='global_timeout':
        temporal.value.update(loss_tolerance_frames=100,max_retained_age_ms=10000)
        node.params['reacquire_timeout_ms']=5000
    if fault=='unknown_action':node.params['post_action_verify_attempts']=1
    if fault=='tick_budget':node.params['max_ticks']=4
    profile=next(n for n in bp.nodes if n.id=='observe').params['perception_profile']
    if fault=='stale':profile.update(frame_max_age_ms=200,event_ttl_ms=200,state_ttl_ms=200)
    for o,color in zip(profile['observers'],[world.player_rgb,world.target_rgb]):o['params']['target_rgb']=list(color)
    save_blueprint_v2(bp,path)
    product=PaintedProduct(world)
    scenes=[]
    issues=[]
    def on_scene(s):
        scenes.append(deepcopy(s))
        if fault=='stale' and str(s.get('frame_id'))=='7':time.sleep(.25)
    product.set_scene_state_projection_observer_factory(lambda _:on_scene)
    class Provider(PaintedProvider):
        def __init__(self):super().__init__(world);self.loss_inputs=None;self.recovery_inputs=None
        def capture_frame(self,**kw):
            n=self.count+1
            missing=(n in (6,7) if fault in {'two','moved'} else
                     n>=6 if fault in {'persistent','unknown_action','global_timeout'} else n==1 if fault=='start_missing' else
                     False if fault=='normal' else n==6)
            player_missing=missing and fault in {'player','unknown_action'}
            world.hidden_target=missing and not player_missing
            if (missing or (fault=='low_confidence' and n==6)) and self.loss_inputs is None:
                self.loss_inputs=sum(e['down'] for e in world.key_events)
            elif self.loss_inputs is not None and self.recovery_inputs is None:
                self.recovery_inputs=sum(e['down'] for e in world.key_events)
            if fault=='moved' and n in (6,7):
                world.target_x+=3
                if second:world.target_y+=2
            if fault=='replacement' and n>=7:world.target_x,world.target_y=50,60
            if fault=='ambiguous' and n>=7:world.extra_target=True
            if fault=='window_change' and n>=7:
                product.window_service.info=replace(product.window_service.info,hwnd=7322)
            if fault=='cancel' and n==7:
                assert product.command('s3c0-controlled','cancel',reason='cancel during reacquisition').accepted
            result=super().capture_frame(**kw)
            if player_missing:
                import numpy as np
                pixels=np.frombuffer(result.frame.data,dtype=np.uint8).reshape(result.frame.height,result.frame.bytes_per_line//4,4).copy()
                rgb=pixels[:,:,:3][:,:,::-1]
                pixels[(abs(rgb.astype(int)-world.player_rgb).max(axis=2)<=12)]=(25,25,25,255)
                result.frame=replace(result.frame,data=pixels.tobytes())
            if fault=='low_confidence' and n==6:
                import numpy as np
                pixels=np.frombuffer(result.frame.data,dtype=np.uint8).reshape(result.frame.height,result.frame.bytes_per_line//4,4).copy()
                rgb=pixels[:,:,:3][:,:,::-1]
                pixels[(abs(rgb.astype(int)-world.target_rgb).max(axis=2)<=12)]=(25,25,25,255)
                x,y=int(world.target_x),int(world.target_y)
                color=(*world.target_rgb[::-1],255)
                pixels[y-25:y+25,x-25:x-23]=color;pixels[y-25:y+25,x+23:x+25]=color
                pixels[y-25:y-23,x-25:x+25]=color;pixels[y+23:y+25,x-25:x+25]=color
                result.frame=replace(result.frame,data=pixels.tobytes())
            if fault=='source_change' and n>=7:
                result.frame=replace(result.frame,metadata={**result.frame.metadata,'device_generation':2})
            return result
    provider=Provider();product.capture_provider=provider;recorder=RecordingInput(world)
    class Backend(InputBackend):
        name='bound_foreground_pyautogui'
        def execute(self,r):
            s=deepcopy(scenes[-1]) if r.action=='key_down' else None
            result=recorder.execute(r)
            if s is not None and result.ok:
                issues.append(dict(key=r.key,frame_id=s['frame_id'],
                    admitted=s['navigation']['control_readiness']['ok'],
                    player=s['player']['position'],target=s['navigation']['target_position']))
            return result
    product.input_service=InputService();product.input_service.register_backend(Backend())
    try:
        outcome=product.run(CanonicalApplicationRunRequest(project_path=path,requested_run_id='s3c0-controlled',
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=fault!='unauthorized',
            max_steps=5000,run_timeout_ms=2000 if fault=='global_timeout' else 15000,event_retention=5000),detailed_view_projection=False)
    finally:provider.close()
    control=outcome.result.data_outputs.get('move',{}).get('controller_result',{}) if outcome.result else {}
    for i in issues:
        assert i['admitted']
        dx,dy=i['target']['x']-i['player']['x'],i['target']['y']-i['player']['y']
        assert dict(d=dx>0,a=dx<0,s=dy>0,w=dy<0)[i['key']],i
    if outcome.receipt.ok:
        assert Counter(e['key'] for e in world.key_events if e['down'])==Counter(e['key'] for e in world.key_events if not e['down'])
    (tmp_path/'controlled-result.json').write_text(json.dumps(dict(
        qualification='CONTROLLED_RGB_RECORDING_ONLY',physical_input_count=0,enabled=enabled,fault=fault,second=second,
        ok=outcome.receipt.ok,error=outcome.receipt.error,controller=control,scenes=scenes,
        key_events=world.key_events,issues=issues)),encoding='utf-8')
    return outcome,control,scenes,provider,world


def test_current_default_single_post_pulse_miss_terminates_cleanly_with_retained_track(app,tmp_path):
    o,c,scenes,provider,w=run_case(tmp_path)
    assert not o.receipt.ok and o.receipt.runner_started
    assert c['reason']=='NAVIGATION_TARGET_MISSING' and not c['reacquisition_records']
    assert c['receipts'][-1]['status']=='SUCCEEDED'
    assert not w.held and o.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    assert Counter(e['key'] for e in w.key_events if e['down'])==Counter(e['key'] for e in w.key_events if not e['down'])
    lost=scenes[-1]['perception']['temporal_scene_state']
    assert lost['temporarily_lost_tracks']
    assert provider.count==6 and provider.recovery_inputs is None


def test_opt_in_reacquires_same_target_after_one_post_pulse_miss(app,tmp_path):
    o,c,scenes,provider,w=run_case(tmp_path,enabled=True)
    assert o.receipt.ok,(c.get('reason'),o.receipt.error)
    assert c['reason']=='continuous_move_to_arrived'
    assert provider.loss_inputs==provider.recovery_inputs
    assert not w.held and o.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


@pytest.mark.parametrize('second',[False,True])
@pytest.mark.parametrize('fault',['normal','two','player','moved','low_confidence'])
def test_opt_in_normal_and_recovery_with_current_positions(app,tmp_path,second,fault):
    o,c,scenes,provider,w=run_case(tmp_path,enabled=True,fault=fault,second=second)
    assert o.receipt.ok,(c.get('reason'),o.receipt.error)
    assert c['reason']=='continuous_move_to_arrived' and c['arrival_confirmations']>=2
    assert o.receipt.unique_runner and o.result.visited.count('move')==1
    assert not w.held and o.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    if fault!='normal':assert provider.loss_inputs==provider.recovery_inputs
    if fault in {'two','moved'}:
        assert c['reacquisition_records'] and c['reacquisition_records'][0]['outcome']=='recovered'
    valid=[s for s in scenes if s['navigation']['control_readiness']['ok']]
    assert len({(s['navigation']['control_readiness']['identity']['player_track_id'],
                 s['navigation']['control_readiness']['identity']['target_track_id']) for s in valid})==1
    if fault=='moved':
        before=next(s for s in valid if s['frame_id']=='5')['navigation']['target_position']
        after=next(s for s in valid if s['frame_id']=='8')['navigation']['target_position']
        assert after['x']>before['x']
    if fault=='low_confidence':
        rejected=next(s for s in scenes if s['frame_id']=='6')['perception']['resolved_evidence']
        assert any(r['semantic_role']=='target' and r['status']!='accepted' for r in rejected)


@pytest.mark.parametrize('fault',['replacement','ambiguous','identity_lost','persistent','cancel',
                                'source_change','window_change','stale','unauthorized','unknown_action',
                                'start_missing','tick_budget','global_timeout'])
def test_opt_in_rejects_unsafe_recovery_and_never_replays_unknown_action(app,tmp_path,fault):
    o,c,scenes,provider,w=run_case(tmp_path,enabled=True,fault=fault)
    assert not o.receipt.ok,(fault,c)
    assert all(r['outcome']!='waiting' for r in c.get('reacquisition_records',[]))
    assert not w.held and o.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    if fault=='unauthorized':assert not o.receipt.runner_started and not w.key_events
    if provider.recovery_inputs is not None:
        assert sum(e['down'] for e in w.key_events)==provider.recovery_inputs
    if fault=='unknown_action':
        assert provider.count==6 and not c['reacquisition_records']
        r=c['receipts'][-1]
        assert r['payload']['semantic_action_result']['input_ok']
        assert not r['payload']['semantic_action_result']['verification_ok']
    if fault=='persistent':assert c['reason']=='CONTINUOUS_MOVE_TO_REACQUISITION_TIMEOUT'
    if fault=='cancel':assert o.receipt.run_state=='cancelled'
    if fault=='global_timeout':
        assert o.receipt.run_state=='timeout'
        assert c['outcome']=='timeout' and c['reason']=='RUN_CONTROL_TIMEOUT'
    if fault in {'replacement','source_change'}:assert c['reason']=='NAVIGATION_TASK_IDENTITY_CHANGED'
    if fault=='ambiguous':assert c['reason']=='NAVIGATION_TARGET_AMBIGUOUS'
    if fault=='identity_lost':assert c['reason']=='NAVIGATION_REACQUISITION_IDENTITY_LOST'
    if fault=='stale':assert c['reason']=='NAVIGATION_SCENE_NOT_CURRENT'
    if fault=='window_change':assert 'CAPTURE_SOURCE_TARGET_DESTROYED' in c['reason']


@pytest.mark.parametrize('params,reason',[
    ({'reacquire_timeout_ms':-1},'TIMEOUT_OUT_OF_RANGE'),
    ({'reacquire_timeout_ms':120001},'TIMEOUT_OUT_OF_RANGE'),
    ({'reacquire_timeout_ms':100},'REQUIRES_ENTITY_SCENE_PATH'),
    ({'reacquire_timeout_ms':100,'target_mode':'action_target'},'REQUIRES_ENTITY_SCENE_PATH'),
])
def test_reacquisition_configuration_is_bounded_and_needs_current_entity_contract(params,reason):
    from automation_studio.controller_product import _validate_authorable_continuous_move_to_params, ControllerProductError
    with pytest.raises(ControllerProductError,match=reason):
        _validate_authorable_continuous_move_to_params(params)
