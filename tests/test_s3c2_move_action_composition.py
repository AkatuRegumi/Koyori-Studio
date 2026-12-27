"""Controlled RGB / recording IO only. No native input or Windows qualification."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from collections import Counter
from copy import deepcopy
from dataclasses import replace
import json
import time
import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
from automation_studio.services.input_service import InputBackend, InputService, InputResult
from tools.random_target_tracking_host import PlanarWorld
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_random_target_moveto_acceptance import app, PaintedProduct, PaintedProvider, RecordingInput
from tests.test_s3a_dynamic_visual_moveto import MovingPixels


def run_case(tmp_path, *, turning=False, fault=''):
    w=PlanarWorld(rounds=1,width=920 if turning else 640,height=620 if turning else 480,
                  speed_x=320,speed_y=330)
    w.player_x,w.player_y=(120,380) if turning else (80,330)
    w.target_x,w.target_y=(760,140) if turning else (440,330)
    action,key=('interact','e') if turning else ('attack','j')
    if turning:w.player_rgb,w.target_rgb=(230,180,30),(60,210,120)
    else:w.player_rgb,w.target_rgb=(40,120,230),(230,50,50)
    path=planar_plan(tmp_path,rounds=1);bp=load_blueprint_v2(path)
    move=next(n for n in bp.nodes if n.id=='move')
    move.params.update(max_ticks=80,max_duration_ms=10000,
        concurrent_action=dict(semantic_action=action,press_ms=25,after_move_pulses=3 if fault=='gap_before' else 1,
                               verification=dict(path='ui.effect',operator='changed',required_fresh=True)))
    if not turning:move.params['movement_plane']='horizontal'
    if fault.startswith('gap'):move.params['reacquire_timeout_ms']=500
    temporal=next(r for r in bp.resources if r.resource_type=='temporal_scene_profile')
    temporal.value.update(enabled=True,loss_tolerance_frames=3,max_retained_age_ms=750)
    control=next(r for r in bp.resources if r.resource_type=='game_control_profile')
    control.value['bindings'].append(dict(semantic_action=action,device_type='keyboard',binding=key,
        action_mode='press',release_policy='after_press',simultaneous_allowed=fault!='exclusive'))
    if fault=='same_key':control.value['bindings'][-1]['binding']='d'
    profile=next(n for n in bp.nodes if n.id=='observe').params['perception_profile']
    for o,color in zip(profile['observers'],[w.player_rgb,w.target_rgb]):o['params']['target_rgb']=list(color)
    if turning:profile['observers'][0]['output'].update(position_anchor='bottom_center',position_offset_y=-2)
    profile['observers'].append(dict(observer_id='effect_indicator',observer_type='rgb_color_region',enabled=True,
        params=dict(target_rgb=[30,240,40],tolerance=8,min_pixels=30),
        output=dict(kind='presence_flag',scene_path='ui.effect',present_value=True)))
    save_blueprint_v2(bp,path)
    product=PaintedProduct(w);recorder=RecordingInput(w)
    events=[];held=set();effect=[False];action_count=[0];issue_scenes=[];interrupted=[False]
    if fault in {'takeover','emergency'}:
        build=product._build_application_services
        def services(request):
            name='supervised_desktop_human_takeover_requested' if fault=='takeover' else 'supervised_desktop_emergency_stop_requested'
            return replace(build(request),**{name:lambda:interrupted[0]})
        product._build_application_services=services
    class Provider(MovingPixels if turning else PaintedProvider):
        def capture_frame(self,**kw):
            n=self.count+1
            w.hidden_target=(n==6 if fault in {'gap_before','gap_after'} else
                             action_count[0]>0 if fault=='gap_unknown' else False)
            result=super().capture_frame(**kw)
            if effect[0]:
                pixels=bytearray(result.frame.data)
                for y in range(50,65):
                    for x in range(50,65):
                        k=y*result.frame.bytes_per_line+x*4;pixels[k:k+4]=bytes((40,240,30,255))
                result.frame=replace(result.frame,data=bytes(pixels))
            return result
    provider=Provider(w,True,'') if turning else Provider(w);product.capture_provider=provider
    class Backend(InputBackend):
        name='bound_foreground_pyautogui'
        def execute(self,r):
            if (fault=='partial' and r.key==key and r.action=='key_down') or (fault=='release_failed' and r.key==key and r.action=='key_up'):
                return InputResult(ok=False,action=r.action,backend=r.backend,error='RECORDING_REFUSED')
            result=recorder.execute(r)
            if result.ok and r.action in {'key_down','key_up'}:
                down=r.action=='key_down'
                events.append(dict(at=time.monotonic(),key=r.key,down=down,held_before=sorted(held)))
                if down:
                    held.add(r.key);issue_scenes.append(deepcopy(product.scenes[-1]))
                else:held.discard(r.key)
                if r.key==key and down:
                    action_count[0]+=1;effect[0]=fault not in {'no_effect','gap_unknown'}
                    interrupted[0]=fault in {'takeover','emergency'}
                    if fault=='cancel':assert product.command('s3c2-controlled','cancel',reason='cancel during overlap').accepted
            return result
    product.input_service=InputService();product.input_service.register_backend(Backend())
    try:
        out=product.run(CanonicalApplicationRunRequest(project_path=path,requested_run_id='s3c2-controlled',
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=fault!='unauthorized',max_steps=5000,run_timeout_ms=15000,event_retention=5000),
            detailed_view_projection=False)
    finally:provider.close()
    c=out.result.data_outputs.get('move',{}).get('controller_result',{}) if out.result else {}
    (tmp_path/'composition-result.json').write_text(json.dumps(dict(qualification='CONTROLLED_RGB_RECORDING_ONLY',
        physical_input_count=0,ok=out.receipt.ok,error=out.receipt.error,controller=c,events=events,
        held=sorted(held),scenes=product.scenes)),encoding='utf-8')
    return out,c,events,held,product.scenes,key,issue_scenes


@pytest.mark.parametrize('turning',[False,True])
def test_motion_remains_active_during_independent_action_and_consumes_fresh_feedback(app,tmp_path,turning):
    o,c,events,held,scenes,key,issues=run_case(tmp_path,turning=turning)
    assert o.receipt.ok,(o.receipt.error,c.get('reason'))
    assert o.receipt.unique_runner and o.result.visited.count('move')==1
    assert c['reason']=='continuous_move_to_arrived'
    downs=[e for e in events if e['key']==key and e['down']];assert len(downs)==1
    assert set(downs[0]['held_before']) & {'a','d','w','s'}
    up=next(e for e in events if e['key']==key and not e['down'])
    assert up['at']>downs[0]['at']
    assert set(up['held_before']) & {'a','d','w','s'}
    assert any(not e['down'] and e['key']!=key and e['at']>up['at'] for e in events)
    assert any(e['down'] and e['key']!=key and e['at']>up['at'] for e in events)
    assert not held and o.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    assert Counter(e['key'] for e in events if e['down'])==Counter(e['key'] for e in events if not e['down'])
    composite=[r for r in c['receipts'] if 'concurrent_action_result' in r['payload']];assert len(composite)==1
    a=composite[0]['payload']['concurrent_action_result'];assert a['verification_ok']
    assert a['before_value'] is False and a['after_value'] is True
    group_downs=[r for r in composite[0]['payload']['input_receipts'] if r['phase']=='key_down']
    # XY movement is deliberately one physical direction per fresh SceneState
    # (single deadline; never claim two independent downs are OS-atomic).
    # The inserted semantic action is the second, independent key.
    assert len(group_downs)==2
    assert sum(r['semantic_action']==a['semantic_action'] for r in group_downs)==1
    assert sum(r['semantic_action']!=a['semantic_action'] for r in group_downs)==1
    assert all(r['pulse_timing']['os_atomic_group'] is False for r in group_downs)
    action_down=next(r for r in group_downs if r['semantic_action']==a['semantic_action'])
    timing=action_down['pulse_timing']
    assert timing['key_release_deadline_monotonic']<=timing['deadline_monotonic']
    assert a['input_receipts'][-1]['pulse_timing']['key_up_returned_at_monotonic']>0
    assert all(s['navigation']['control_readiness']['ok'] for s in issues)
    assert len({(s['navigation']['control_readiness']['identity']['player_track_id'],s['navigation']['control_readiness']['identity']['target_track_id']) for s in issues})==1
    if turning:
        # The fixture verifies a fresh action while chasing a target; a
        # target's external turn does not guarantee that player-relative Y
        # crosses zero and needs both opposite movement inputs.
        assert {'w','s'} & {e['key'] for e in events if e['down']}
        assert any(r['source_provenance'][0].get('position_projection',{}).get('anchor')=='bottom_center'
                   for s in scenes for r in s['perception']['resolved_evidence'] if r['semantic_role']=='player')


@pytest.mark.parametrize('fault',['gap_before','gap_after'])
def test_reacquisition_never_replays_the_once_only_verified_insertion(app,tmp_path,fault):
    o,c,e,held,scenes,key,issues=run_case(tmp_path,fault=fault)
    assert o.receipt.ok,(o.receipt.error,c.get('reason'))
    assert len([v for v in e if v['key']==key and v['down']])==1
    assert c['reacquisition_records'][0]['outcome']=='recovered'
    assert all(s['navigation']['control_readiness']['ok'] for s in issues)
    assert not held


@pytest.mark.parametrize('fault',['cancel','takeover','emergency','no_effect','gap_unknown','partial','same_key','exclusive','unauthorized','release_failed'])
def test_composition_failure_is_truthful_and_never_repeats_an_uncertain_action(app,tmp_path,fault):
    o,c,e,held,scenes,key,issues=run_case(tmp_path,fault=fault)
    assert not o.receipt.ok,(fault,c)
    assert len([v for v in e if v['key']==key and v['down']])<=1
    if fault=='release_failed':
        assert not o.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
        assert key in held
    else:
        assert not held and o.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    if fault in {'same_key','exclusive','unauthorized'}:assert not e
    if fault=='cancel':assert o.receipt.run_state=='cancelled'
    if fault in {'cancel','takeover','emergency'}:
        issue=next(v for v in e if v['key']==key and v['down'])
        assert not any(v['down'] and v['at']>issue['at'] for v in e)
    if fault in {'no_effect','gap_unknown'}:
        a=next(r['payload']['concurrent_action_result'] for r in c['receipts'] if 'concurrent_action_result' in r['payload'])
        assert not a['verification_ok'] and not c['reacquisition_records']


@pytest.mark.parametrize('change,reason',[
    ({'press_ms':0},'BUDGET'),({'press_ms':71},'BUDGET'),
    ({'after_move_pulses':256},'BUDGET'),
    ({'verification':{'path':'ui.effect','required_fresh':False}},'FRESH_SCENE_EFFECT'),
    ({'verification':{}},'verification.path'),
])
def test_insertion_requires_explicit_bounded_duration_and_fresh_effect_contract(change,reason):
    from automation_studio.controller_product import _concurrent_action_from_params, ControllerProductError
    params=dict(require_entity_evidence=True,pulse_ms=70,
        concurrent_action=dict(semantic_action='interact',press_ms=25,verification=dict(path='ui.effect')))
    params['concurrent_action'].update(change)
    with pytest.raises((ControllerProductError,ValueError),match=reason):_concurrent_action_from_params(params)


@pytest.mark.parametrize('value,reason',[('invalid','OBJECT_REQUIRED'),
    ({'semantic_action':'attack','press_ms':20,'verification':{'path':'ui.effect'}},'SINK_UNSUPPORTED')])
def test_atomic_composition_configuration_rejects_before_observation_or_input(value,reason):
    from types import SimpleNamespace
    from automation_studio.semantic_action_executor import SemanticActionExecutor
    from automation_studio.game_control_profile import default_wasd_game_control_profile
    from tests.test_v4224_semantic_action_executor import _envelope
    envelope=_envelope(intent_kind='move_right',verification={'path':'player.position.x','operator':'changed'})
    envelope['payload']['concurrent_action']=value
    sink=SimpleNamespace(input_clean=True,receipts=[],real_input=False)
    executor=SemanticActionExecutor(profile=default_wasd_game_control_profile(),input_sink=sink,
        scene_state_provider=lambda **kw:pytest.fail('Invalid configuration must not start observation'))
    receipt=executor(envelope=envelope,node=None,plan=None,run_control=None)
    assert receipt.status=='FAILED' and reason in receipt.detail
    assert not receipt.real_input and not sink.receipts
