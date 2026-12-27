"""Isolated authoring and canonical recording runs; no DNF/GPU/OS input."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest

from tests.test_game_observation_g01 import saved_recognition
from tests.test_navigation_safety_and_training_free import training_free_rgb_frame
from tests.test_s2_move_then_verified_action import EffectFixture,make_trials,ACTION
from automation_studio.continuous_navigation_authoring import (
    inspect_navigation_observation,create_training_free_navigation_trials,create_continuous_navigation_trials,
)
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import _request


@pytest.mark.parametrize('with_action',[False,True])
def test_mixed_template_player_keeps_exact_approved_yolo_target(saved_recognition,with_action):
    _,model,source,_=saved_recognition
    info=inspect_navigation_observation(source);before=source.read_bytes(),model.read_bytes()
    target=next(o for o in info['profile'].observers if o.entity_role=='target')
    bindings=info['profile'].to_dict()['model_bindings']
    frame,selections=training_free_rgb_frame();selections.pop('target')
    action=dict(ACTION,verification_operator='gt_before') if with_action else None
    result=create_training_free_navigation_trials(source,frozen_frame=frame,selections=selections,
        current_visual_projection=frame.projection,human_confirmed=True,methods=dict(player='template',target='yolo'),
        movement_plane='xy',movement_scope='window_relative_xy',left_key='a',right_key='d',up_key='w',down_key='s',
        reacquire_timeout_ms=500,after_arrival_action=action,
        position_options=dict(player=dict(position_anchor='bottom_center',position_offset_x=2,position_offset_y=-3),
                              target=dict(position_anchor='center',position_offset_y=7)))
    assert before==(source.read_bytes(),model.read_bytes())
    for kind in ('observation','readonly','movement'):
        p=load_blueprint_v2(result[kind]['path']);compiled=compile_saved_blueprint_product(result[kind]['path'])
        assert compiled.plan.meta['runtime_plan_handbuilt'] is False
        profile=next(n for n in compiled.plan.nodes if n.op=='scene_state_source').params['perception_profile']
        kept=next(o for o in profile['observers'] if o['observer_id']==target.observer_id)
        assert kept['observer_type']=='yolo_detect' and kept['params']==target.to_dict()['params']
        assert profile['model_bindings']==bindings
        assert kept['output']['position_anchor']=='center' and kept['output']['position_offset_y']==7
        player=next(o for o in profile['observers'] if o['output']['kind']=='entity_position' and o['output']['entity_role']=='player')
        assert player['observer_type']=='rgb_patch_template'
        assert player['output']['position_anchor']=='bottom_center' and player['output']['position_offset_x']==2
        old_models=[r for r in info['project'].resources if r.resource_type=='model_resource']
        assert [r for r in p.resources if r.resource_type=='model_resource']==old_models
        assert not p.settings['real_input']
    movement=load_blueprint_v2(result['movement']['path']);move=next(n for n in movement.nodes if n.id=='move')
    assert move.params['movement_plane']=='xy' and not move.params['require_scene_context']
    assert move.params['reacquire_timeout_ms']==500 and not move.params['recovery_policy']['enabled']
    controls=next(r for r in movement.resources if r.resource_type=='game_control_profile').value
    assert {b['binding'] for b in controls['bindings'] if b['semantic_action'].startswith('move_')}=={'a','d','w','s'}
    assert bool([n for n in movement.nodes if n.id=='after_arrival'])==with_action


def test_existing_yolo_player_can_be_preserved_without_a_player_box(saved_recognition):
    _,model,source,_=saved_recognition
    p=load_blueprint_v2(source)
    profile=next(r for r in p.resources if r.resource_type=='observer_profile').value
    profile['observers'][0]['output']['entity_role']='player'
    save_blueprint_v2(p,source)
    info=inspect_navigation_observation(source);before=source.read_bytes(),model.read_bytes()
    kept=info['profile'].observers[0].to_dict()
    frame,selections=training_free_rgb_frame();selections.pop('player')
    paths=create_training_free_navigation_trials(source,frozen_frame=frame,selections=selections,
        current_visual_projection=frame.projection,human_confirmed=True,methods=dict(player='yolo',target='template'))
    for kind in ('observation','readonly','movement'):
        plan=compile_saved_blueprint_product(paths[kind]['path']).plan
        profile=next(n for n in plan.nodes if n.op=='scene_state_source').params['perception_profile']
        assert next(o for o in profile['observers'] if o['observer_id']==kept['observer_id'])==kept
        assert profile['model_bindings']==info['profile'].to_dict()['model_bindings']
        assert next(o for o in profile['observers'] if o['output'].get('entity_role')=='target')['observer_type']=='rgb_patch_template'
    assert before==(source.read_bytes(),model.read_bytes())


@pytest.mark.parametrize('fault',['missing_yolo','ambiguous_yolo','bad_method','invalid_scope','invalid_anchor'])
def test_mixed_failure_keeps_source_assets_and_no_partial_products(saved_recognition,fault):
    _,model,source,_=saved_recognition;frame,selections=training_free_rgb_frame();selections.pop('target')
    if fault=='ambiguous_yolo':
        p=load_blueprint_v2(source)
        profile=next(r for r in p.resources if r.resource_type=='observer_profile').value
        duplicate=deepcopy(profile['observers'][0]);duplicate['observer_id']='second_target'
        profile['observers'].append(duplicate)
        binding=deepcopy(profile['model_bindings'][0]);binding['observer_id']='second_target'
        profile['model_bindings'].append(binding)
        save_blueprint_v2(p,source)
    before={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    methods=dict(player='template',target='yolo');options={}
    if fault=='missing_yolo':methods=dict(player='yolo',target='yolo');selections.pop('player')
    elif fault=='bad_method':methods['player']='unregistered'
    elif fault=='invalid_scope':options['after_arrival_action']=dict(ACTION,verification_scope='bound_target')
    elif fault=='invalid_anchor':options['position_options']=dict(target=dict(position_anchor='physical_feet'))
    with pytest.raises(ValueError):
        create_training_free_navigation_trials(source,frozen_frame=frame,selections=selections,
            current_visual_projection=frame.projection,human_confirmed=True,methods=methods,**options)
    assert before=={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}


def test_mixed_observers_run_under_exact_admission_and_canonical_runner(saved_recognition,monkeypatch,tmp_path):
    """SDK/model transport doubles only; no injected SceneState or real GPU/input."""
    from dataclasses import replace
    from automation_studio import approved_model_runtime_product as models
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
    from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions
    from tests.test_continuous_navigation_product import readonly_request
    from tests.test_product_window_target_binding_wb4 import _MutableWindowService,_window,_authority
    from tests.test_v4357_rm2_runtime_model_admission_enforcement import _FakePersistentSession
    from automation_studio.explicit_wgc_window_capture_product_v4244 import _FakeWindowsCaptureModule
    from automation_studio.services.window_service import RectInfo
    from tests.test_gameplay_live_canvas_a09_qt_authoring_actions import _interaction
    _,model,source,_=saved_recognition;original=source.read_bytes(),model.read_bytes()
    frame,selections=training_free_rgb_frame()
    projection=deepcopy(frame.projection)
    projection['frame']['capture_region']=[0,0,frame.width,frame.height]
    frame=replace(frame,projection=projection)
    selections={r:_interaction(projection,rect=(x,12,8,8)) for r,x in [('player',4),('context',160)]}
    # Keep only the selected unique patches in an otherwise empty external image.
    pixels=bytearray(frame.width*frame.height*3)
    for x0 in (4,160):
        for y in range(12,20):
            k=y*frame.stride+x0*3;pixels[k:k+24]=frame.buffer[k:k+24]
    frame=replace(frame,buffer=pixels)
    paths=create_training_free_navigation_trials(source,frozen_frame=frame,selections=selections,
        current_visual_projection=frame.projection,human_confirmed=True,methods=dict(player='template',target='yolo'),
        movement_scope='window_relative_horizontal',
        position_options=dict(player=dict(position_anchor='bottom_center',position_offset_y=-2),
                              target=dict(position_anchor='bottom_center',position_offset_y=3)))
    path=Path(paths['readonly']['path']);p=load_blueprint_v2(path)
    next(n for n in p.nodes if n.id=='sample_gate').params['max_cycles']=2;save_blueprint_v2(p,path)
    # This is a new, disposable saved identity. Old model approval never substitutes
    # for exact Runtime Admission of the new authored copy.
    submit_vision_model_admissions(path,human_confirmed=True)
    monkeypatch.setattr(models,'PersistentUltralyticsYOLOSession',_FakePersistentSession)
    _FakePersistentSession.instances.clear()
    window=replace(_window(510),client_rect=RectInfo(108,131,108+frame.width,131+frame.height))
    windows=_MutableWindowService([window]);authority=_authority(tmp_path,windows,window)
    scenes=[]
    service=CanonicalApplicationRunService()
    service.set_scene_state_projection_observer_factory(lambda _:lambda s:scenes.append(deepcopy(s)))
    out=service.run(readonly_request(path),services=RuntimeServiceBundle(capture_window_service=windows,
        windows_capture_module=_FakeWindowsCaptureModule(bytes(pixels),frame.width,frame.height),
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease))
    import json
    (tmp_path/'mixed-runtime.json').write_text(json.dumps(dict(receipt=out.receipt.to_dict(),scenes=scenes),default=str),encoding='utf-8')
    assert out.receipt.ok,(out.receipt.error,[s['navigation']['control_readiness'] for s in scenes])
    assert out.receipt.unique_runner and out.receipt.runner_started and not out.second_runner
    assert scenes and all(s['navigation']['control_readiness']['ok'] for s in scenes)
    for s in scenes:
        assert s['player']['position']==dict(x=8.0,y=18.0)
        assert s['navigation']['target_position']==dict(x=4.5,y=12.0)
        assert s['perception']['resolved_evidence']
    assert _FakePersistentSession.instances and all(s.closed for s in _FakePersistentSession.instances)
    assert original==(source.read_bytes(),model.read_bytes())
    assert out.receipt.execution_settings['real_input'] is False


@pytest.mark.parametrize('operator,key',[('gt_before','d'),('lt_before','a')])
def test_fixed_relative_verification_runs_through_compiler_and_unique_runner(tmp_path,operator,key):
    paths=make_trials(tmp_path,dict(ACTION,key=key,verification_path='player.position.x',verification_operator=operator))
    path=Path(paths['movement']['path']);p=load_blueprint_v2(path)
    next(n for n in p.nodes if n.id=='move').params['stop_radius']=200
    p.settings.update(dry_run=False,real_input=True,supervised_broad_desktop=True);save_blueprint_v2(p,path)
    host=EffectFixture(key=key)
    execute=host.input_service.execute
    def record_action(request):
        result=execute(request)
        if result.ok and request.action=='key_press' and request.key==key:
            # This external recording world originally only reacts to held
            # movement keys. Render the delivered one-shot action's displacement
            # as well; the product must rediscover it from the next RGB frame.
            host.world.player_x+=24 if key=='d' else -24
        return result
    host.input_service.execute=record_action
    out=host.run(_request(path,run_id='g1-relative-'+operator))
    c=out.result.data_outputs.get('after_arrival',{}).get('controller_result',{})
    assert out.receipt.ok,(out.receipt.error,c)
    assert out.receipt.unique_runner and not out.second_runner
    assert sum(r.action=='key_press' and r.key==key for r in host.world.requests)==1
    assert c['atomic_action_count']==1
    effect=c['attempts'][0]['receipt']['payload']['semantic_action_result']
    assert effect['verification_ok'] and effect['input_ok']
    assert (effect['after_value']>effect['before_value']) if operator=='gt_before' else (effect['after_value']<effect['before_value'])
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


def test_already_satisfied_scene_condition_is_not_an_executed_hit(tmp_path):
    paths=make_trials(tmp_path,dict(ACTION,verification_operator='eq',verification_expected=False))
    path=Path(paths['movement']['path']);p=load_blueprint_v2(path)
    p.settings.update(dry_run=False,real_input=True,supervised_broad_desktop=True);save_blueprint_v2(p,path)
    host=EffectFixture(key='e');out=host.run(_request(path,run_id='g1-already-satisfied'))
    c=out.result.data_outputs['after_arrival']['controller_result']
    assert out.receipt.ok and host.acted==0 and c['atomic_action_count']==0
    assert 'precheck_already_satisfied' in c['reason']
