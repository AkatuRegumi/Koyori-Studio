"""World XY via saved resources, real JSON workers and recording InputService.

No OS input, real game, WindowTarget or WGC qualification is claimed.
The fixture world responds only to the Runner's received keyboard requests.
"""
from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path
import time
from types import SimpleNamespace

import pytest
from tests.test_random_target_moveto_acceptance import app, PaintedProduct, RecordingInput
from tests.test_continuous_move_to_2d import planar_plan
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2, BlueprintV2Resource, BlueprintV2Node, BlueprintV2Edge
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
from automation_studio.services.input_service import InputService, InputBackend
from automation_studio.runtime_plan.capture_contract import FrameSnapshot


REFERENCES = [dict(namespace='fixture.alpha',coordinate_frame_id='courtyard',coordinate_unit='metre',axes=['x','y'],origin='south_gate'),
              dict(namespace='fixture.beta',coordinate_frame_id='upper_deck',coordinate_unit='tile',axes=['x','y'],origin='elevator')]
MAPPINGS = [dict(positive_x='move_right',negative_x='move_left',positive_y='move_down',negative_y='move_up'),
            dict(positive_x='move_up',negative_x='move_down',positive_y='move_left',negative_y='move_right')]


class World:
    def __init__(self, case):
        self.width,self.height=[(640,480),(900,600)][case]
        self.player_x,self.player_y,self.target_x,self.target_y=[(1000.,-500.,1055.,-470.),(-25.,80.,-55.,36.)][case]
        self.initial=(self.player_x,self.player_y)
        self.held=set();self.key_events=[];self.history=[];self.last=time.monotonic()
        self.vectors=[{'d':(120,0),'a':(-120,0),'s':(0,100),'w':(0,-100)},
                      {'w':(100,0),'s':(-100,0),'a':(0,160),'d':(0,-160)}][case]
    def advance(self,now):
        dt=max(0,now-self.last);self.last=now
        vx=sum(self.vectors.get(k,(0,0))[0] for k in self.held)
        vy=sum(self.vectors.get(k,(0,0))[1] for k in self.held)
        self.player_x+=vx*dt;self.player_y+=vy*dt
    def key(self,key,down,now):
        self.advance(now)
        if down:self.held.add(key)
        else:self.held.discard(key)
        self.key_events.append(dict(key=key,down=down,t=now,position=[self.player_x,self.player_y]))


class Provider:
    provider_id='controlled_world_context_pixels'
    def __init__(self, world, path, hwnd, case, fault=''):
        self.world,self.path,self.hwnd,self.case,self.fault=world,path,hwnd,case,fault
        self.count=0;self.closed=False;self.last_data=None
    def capture_frame(self,*,region,frame_id):
        from PySide6.QtGui import QImage,QPainter,QColor
        self.count+=1;w=self.world;w.advance(time.monotonic())
        data=dict(schema='structured_state_snapshot_v1',provider_id='world.'+str(self.case),provider_version='1',
            generation=1,sequence=self.count,produced_at_unix_ms=time.time()*1000,valid_for_ms=1000,
            coordinate_space='world',coordinate_reference=deepcopy(REFERENCES[self.case]),
            window_hwnd=self.hwnd,capture_region=[0,0,w.width,w.height],content_size=[w.width,w.height],
            actors=dict(actor=dict(id='actor.'+str(self.case),x=w.player_x,y=w.player_y,confidence=1.),
                        objective=dict(id='objective.'+str(self.case),x=w.target_x,y=w.target_y,confidence=1.)))
        if self.count>=4:
            if self.fault=='generation':data['generation']=2
            if self.fault=='reference':data['coordinate_reference']['origin']='another_origin'
            if self.fault=='expired':data['produced_at_unix_ms']-=10000
            if self.fault=='missing':del data['actors']['objective']
            if self.fault=='stopped':data=deepcopy(self.last_data)
        self.path.write_text(json.dumps(data),encoding='utf-8');self.last_data=deepcopy(data)
        w.history.append(dict(frame_id=frame_id,player=[w.player_x,w.player_y],target=[w.target_x,w.target_y]))
        # Only a visible context render; no positions are passed to a Controller.
        image=QImage(w.width,w.height,QImage.Format_ARGB32);image.fill(QColor(20,25,30))
        painter=QPainter(image)
        painter.fillRect(int(w.width*.3+(w.player_x-w.initial[0])*2),int(w.height*.5+(w.player_y-w.initial[1])*2),10,10,QColor('blue'))
        painter.fillRect(int(w.width*.3+(w.target_x-w.initial[0])*2),int(w.height*.5+(w.target_y-w.initial[1])*2),10,10,QColor('red'));painter.end()
        return SimpleNamespace(ok=True,captured=True,error='',frame=FrameSnapshot(
            width=w.width,height=w.height,pixel_format='BGRA',data=bytes(image.bits()),bytes_per_line=image.bytesPerLine(),
            frame_id=frame_id,source=self.provider_id,provider_id=self.provider_id,coordinate_space='window_client',region=region,
            metadata={'backend_generation':1,'device_generation':1}))
    def close(self,*args,**kwargs):self.closed=True


def setup(tmp_path,case,fault=''):
    path=planar_plan(tmp_path,rounds=1);bp=load_blueprint_v2(path)
    state=tmp_path/'state.json';obs=next(n for n in bp.nodes if n.id=='observe');p=obs.params['perception_profile']
    p.update(profile_id='world_profile',coordinate_space='world',coordinate_reference=deepcopy(REFERENCES[case]),observation_coordinate_space='window_client')
    p['observers']=[dict(observer_id='state_'+role,observer_type='structured_state_file',
        params=dict(path=str(state),provider_id='world.'+str(case),provider_version='1',
            source_entity_id=source_id+'.'+str(case),entity_path='actors.'+key,
            id_path='id',x_path='x',y_path='y',confidence_path='confidence',coordinate_space='world',
            coordinate_reference=deepcopy(REFERENCES[case])),
        output=dict(kind='entity_position',entity_id=role,entity_role=role))
        for role,key,source_id in [('player','actor','actor'),('target','objective','objective')]]
    obs.params['evidence_resolution_profile'].update(required_coordinate_space='world',required_coordinate_reference=deepcopy(REFERENCES[case]))
    bp.resources.append(BlueprintV2Resource('world_profile','observer_profile',value=deepcopy(p)))
    bp.nodes.append(BlueprintV2Node('world_profile','resource.observer_profile',params={'resource_id':'world_profile'}))
    bp.edges.append(BlueprintV2Edge('world_profile_edge','resource','world_profile','observer_profile','observe','observer_profile'))
    control=next(r for r in bp.resources if r.resource_type=='game_control_profile')
    control.value['world_movement']=dict(coordinate_reference=deepcopy(REFERENCES[case]),**MAPPINGS[case])
    move=next(n for n in bp.nodes if n.id=='move')
    move.params.update(stop_radius=3.,axis_deadzone=.5,minimum_progress=.1,max_duration_ms=15000,max_ticks=80,max_direction_changes=12)
    temporal=next(r for r in bp.resources if r.resource_type=='temporal_scene_profile')
    temporal.value['identity_reacquisition']={}
    if fault=='mapping_missing':del control.value['world_movement']
    if fault=='mapping_reference':control.value['world_movement']['coordinate_reference']=deepcopy(REFERENCES[1-case])
    if fault=='mapping_invalid':control.value['world_movement']['negative_x']='move_up'
    if fault=='mixed_space':p['observers'][1]['params'].update(coordinate_space='screen');bp.resources[-1].value=deepcopy(p)
    save_blueprint_v2(bp,path)
    world=World(case);product=PaintedProduct(world)
    provider=Provider(world,state,product.window_service.info.hwnd,case,fault);product.capture_provider=provider
    recorder=RecordingInput(world)
    class Backend(InputBackend):
        name='bound_foreground_pyautogui'
        def execute(self,request):return recorder.execute(request)
    product.input_service=InputService();product.input_service.register_backend(Backend())
    return path,product,provider,world,recorder


def execute(path,product,provider,authorized=True):
    try:
        out=product.run(CanonicalApplicationRunRequest(project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=authorized,max_steps=1000,run_timeout_ms=25000),detailed_view_projection=False)
    finally:provider.close()
    return out


@pytest.mark.parametrize('case',[0,1])
def test_canonical_world_navigation_converges_with_independent_axis_mapping(app,tmp_path,case):
    path,product,provider,world,recorder=setup(tmp_path,case)
    compiled=compile_saved_blueprint_product(path)
    assert next(n for n in compiled.plan.nodes if n.id=='observe').params['perception_profile']['coordinate_space']=='world'
    out=execute(path,product,provider)
    control=out.result.data_outputs.get('move',{}).get('controller_result',{}) if out.result else {}
    (tmp_path/'world-closure.json').write_text(json.dumps(dict(qualification='CONTROLLED_WORLD_RECORDING_ONLY',
        physical_input_count=0,receipt=out.receipt.to_dict(),controller=control,scenes=product.scenes,external=world.history,
        key_events=world.key_events),default=str,indent=2),encoding='utf-8')
    assert out.receipt.ok,(out.receipt.error,control)
    assert out.receipt.unique_runner and not out.second_runner and out.result.visited.count('move')==1
    assert control['reason']=='continuous_move_to_arrived' and control['atomic_action_count']>1
    assert math.hypot(world.target_x-world.player_x,world.target_y-world.player_y)<=3
    assert not world.held and out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    assert sum(e['down'] for e in world.key_events)==sum(not e['down'] for e in world.key_events)
    assert {e['key'] for e in world.key_events if e['down']}<=set(world.vectors)
    assert world.history[0]['player']!=world.history[-1]['player']
    for scene in product.scenes:
        assert scene['coordinate_space']=='world' and scene['coordinate_reference']==REFERENCES[case]
        assert scene['perception']['frame_manifest']['coordinate_space']=='window_client'
        assert scene['navigation']['control_readiness']['ok'],scene['navigation']['control_readiness']
        for record in scene['perception']['resolved_evidence']:
            assert record['status']=='accepted' and record['coordinate_reference']==REFERENCES[case]
            assert record['source_provenance'][0]['structured_state']['synchronized_with_capture'] is False


@pytest.mark.parametrize('case',[0,1])
@pytest.mark.parametrize('fault',['generation','reference','expired','missing','stopped','mapping_missing','mapping_reference'])
def test_world_rejection_never_blindly_continues_or_holds_input(app,tmp_path,case,fault):
    path,p,provider,world,_=setup(tmp_path,case,fault)
    out=execute(path,p,provider)
    (tmp_path/'world-rejection.json').write_text(json.dumps(dict(fault=fault,
        receipt=out.receipt.to_dict(),controller=out.result.data_outputs.get('move',{}).get('controller_result',{}),
        events=world.key_events,physical_input_count=0),default=str,indent=2),encoding='utf-8')
    assert not out.receipt.ok
    assert not world.held and out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    if fault.startswith('mapping'):
        assert not world.key_events
        assert 'WORLD_MOVEMENT' in str(out.result.data_outputs.get('move',{}))
    else:
        assert world.key_events
        assert out.result.data_outputs['move']['controller_result']['reason']!='continuous_move_to_arrived'


@pytest.mark.parametrize('fault',['mapping_invalid','mixed_space'])
def test_invalid_saved_world_contract_is_rejected_before_input(app,tmp_path,fault):
    path,p,provider,world,_=setup(tmp_path,0,fault)
    with pytest.raises(ValueError):compile_saved_blueprint_product(path)
    assert not world.key_events


def test_world_scene_does_not_authorize_input(app,tmp_path):
    path,p,provider,world,_=setup(tmp_path,0)
    out=execute(path,p,provider,authorized=False)
    assert not out.receipt.ok and not world.key_events and not world.held


def test_two_producers_cannot_mix_different_world_frames_for_player_and_target(app,tmp_path):
    path,p,provider,world,_=setup(tmp_path,0)
    second=tmp_path/'other_reference.json'
    bp=load_blueprint_v2(path)
    profile=next(r for r in bp.resources if r.id=='world_profile')
    profile.value['observers'][1]['params']['path']=str(second)
    save_blueprint_v2(bp,path)
    capture=provider.capture_frame
    def publish_second(**kwargs):
        result=capture(**kwargs)
        other=deepcopy(provider.last_data);other['coordinate_reference']=deepcopy(REFERENCES[1])
        second.write_text(json.dumps(other),encoding='utf-8')
        return result
    provider.capture_frame=publish_second
    out=execute(path,p,provider)
    assert not out.receipt.ok and not world.key_events and not world.held
    scene=p.scenes[0]
    assert scene['player']['position'] is not None and scene['navigation']['target_position'] is None
    assert 'coordinate_reference_mismatch' in scene['observations']['state_target']['reason']


@pytest.mark.parametrize('to_space',['screen','window_client','capture','source','world'])
def test_pixel_conversion_never_treats_world_values_as_pixels(to_space):
    from automation_studio.runtime_plan.runner import _convert_xy_between_spaces
    with pytest.raises(ValueError,match='EXPLICIT_PIXEL_PROJECTION'):
        _convert_xy_between_spaces(1,2,from_space='world',to_space=to_space)


@pytest.mark.parametrize('case',[0,1])
def test_world_axis_mapping_also_preserves_horizontal_plane_and_direction_verification(app,tmp_path,case):
    path,p,provider,world,_=setup(tmp_path,case)
    world.target_y=world.player_y  # Initial scene configuration; never a movement command.
    bp=load_blueprint_v2(path)
    next(n for n in bp.nodes if n.id=='move').params.update(movement_plane='horizontal',stop_radius=6.)
    save_blueprint_v2(bp,path)
    out=execute(path,p,provider)
    control=out.result.data_outputs.get('move',{}).get('controller_result',{})
    assert out.receipt.ok,(out.receipt.error,control)
    assert control['reason']=='continuous_move_to_arrived' and abs(world.target_x-world.player_x)<=6
    assert {e['key'] for e in world.key_events}==({'d'} if case==0 else {'s'})
    assert not world.held and out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
