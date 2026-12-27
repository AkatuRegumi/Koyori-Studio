"""Saved structured-only product graphs; real file workers, no Capture or OS input."""
import json
from pathlib import Path
import time

import pytest

from tests.test_structured_state_input import app, CASES, fixture, run
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.structured_state_provider import SNAPSHOT_SCHEMA
from automation_studio.output_dispatch_final_admission import (
    inspect_scene_target_evidence, scene_target_final_admission_policy,
    evaluate_output_dispatch_final_admission,
)


def independent_case(tmp_path, case, *, cycles=3, update=None):
    path, product, provider, state = fixture(tmp_path, case, cycles=cycles)
    bp = load_blueprint_v2(path)
    removed = {n.id for n in bp.nodes if n.spec in {'resource.capture_source','resource.capture_transport'}}
    bp.nodes = [n for n in bp.nodes if n.id not in removed]
    bp.edges = [e for e in bp.edges if e.src_node not in removed and e.dst_node not in removed]
    bp.resources = [r for r in bp.resources if r.resource_type not in {'capture_source','capture_transport'}]
    observe = next(n for n in bp.nodes if n.id == 'observe')
    observe.params.pop('capture_source_id', None)
    observe.params['perception_profile'].pop('capture_backend', None)
    next(r for r in bp.resources if r.id == 'structured_profile').value.pop('capture_backend', None)
    save_blueprint_v2(bp, path)
    compile_saved_blueprint_product(path)
    size, container, ids, axes, space = case
    data = dict(schema=SNAPSHOT_SCHEMA, provider_id='fixture.'+container, provider_version='1.2',
        generation=1, sequence=1, produced_at_unix_ms=time.time()*1000, valid_for_ms=1000,
        coordinate_space=space, window_hwnd=product.window_service.info.hwnd,
        capture_region=[0,0,*size], content_size=list(size))
    data[container] = {sid:dict(id=sid, confidence=.96, **{axes[0]:x,axes[1]:y})
                       for sid,x,y in [(ids[0],80,120),(ids[1],300,260)]}
    def publish():
        state.write_text(json.dumps(data), encoding='utf8')
    publish()
    def projected(scene):
        product.scenes.append(dict(scene))
        if update:
            update(len(product.scenes), data)
            publish()
    product.set_scene_state_projection_observer_factory(lambda _:projected)
    def forbidden(**kwargs):
        pytest.fail('Structured-only Blueprint requested capture')
    provider.capture_frame = forbidden
    return path, product, provider


@pytest.mark.parametrize('case', CASES)
def test_saved_source_updates_without_capture_and_preserves_temporal_identity(app,tmp_path,monkeypatch,case):
    import automation_studio.unified_perception as perception
    monkeypatch.setattr(perception,'CaptureBackendV2Session',lambda *a,**k:pytest.fail('Capture session constructed'))
    def update(count,data):
        data.update(sequence=count+1, produced_at_unix_ms=time.time()*1000)
        data[case[1]][case[2][1]][case[3][0]] += 9
    path,product,provider=independent_case(tmp_path,case,update=update)
    outcome,scenes=run(path,product,provider)
    assert [s['navigation']['target_position']['x'] for s in scenes]==[300,309,318]
    assert len({s['navigation']['target_track_id'] for s in scenes})==1
    assert all(s['navigation']['control_readiness']['ok'] for s in scenes)
    assert all(s['frame_id']=='' and not s['perception']['frame_manifest'] for s in scenes)
    assert len({s['observation_id'] for s in scenes})==3
    assert not outcome.service_diagnostics['capture_backend_product']['capture_materialized']


@pytest.mark.parametrize('fault,reason',[
    ('generation','scene_generation_changed_at_issue'),
    ('identity','target_invalidated_by_newer_scene_at_issue'),
    ('position','target_moved_beyond_revalidation_budget_at_issue'),
    ('space','target_invalidated_by_newer_scene_at_issue'),
])
def test_new_source_observation_invalidates_old_action_target(app,tmp_path,fault,reason):
    case=CASES[0]
    def update(count,data):
        data.update(sequence=count+1,produced_at_unix_ms=time.time()*1000)
        if fault=='generation':data['generation']+=1
        if fault=='identity':data['actors']['goal']['id']='other'
        if fault=='position':data['actors']['goal']['px']+=20
        if fault=='space':data['coordinate_space']='screen'
    path,product,provider=independent_case(tmp_path,case,cycles=2,update=update)
    _,scenes=run(path,product,provider)
    first,latest=scenes
    now=first['observed_at_ms']
    proof=inspect_scene_target_evidence(first,now_ms=now)
    assert proof['ok'],proof
    target=dict(x=300,y=260,metadata=dict(target_identity=proof['entity']['track_id'],
        target_entity_id=proof['entity']['entity_id'],target_reference_kind='entity',
        dispatch_final_admission=scene_target_final_admission_policy(first,proof,max_age_ms=1000)))
    result=evaluate_output_dispatch_final_admission({'action_target':target},
        issue_boundary_monotonic=latest['observed_at_ms']/1000,latest_scene_state=latest)
    assert not result.admitted and result.reason==reason,result.to_dict()
    assert not product.world.key_events


def test_source_expiry_is_not_renewed_by_cached_scene(app,tmp_path):
    path,product,provider=independent_case(tmp_path,CASES[1],cycles=1)
    _,scenes=run(path,product,provider)
    scene=scenes[0];proof=inspect_scene_target_evidence(scene,now_ms=scene['observed_at_ms'])
    assert proof['ok']
    policy=scene_target_final_admission_policy(scene,proof,max_age_ms=1000)
    target=dict(x=300,y=260,metadata=dict(target_identity=proof['entity']['track_id'],
        target_entity_id=proof['entity']['entity_id'],dispatch_final_admission=policy))
    result=evaluate_output_dispatch_final_admission({'action_target':target},
        issue_boundary_monotonic=proof['expires_at_ms']/1000+.001,latest_scene_state=scene)
    assert not result.admitted and result.reason=='target_deadline_expired_at_issue'
    assert policy['position_revalidation']['blocking_wait_allowed'] is False


def test_unchanged_source_is_not_authoritative_target_invalidation(app,tmp_path):
    path,product,provider=independent_case(tmp_path,CASES[0],cycles=2)
    _,scenes=run(path,product,provider)
    first,latest=scenes
    proof=inspect_scene_target_evidence(first,now_ms=first['observed_at_ms'])
    target=dict(x=300,y=260,metadata=dict(target_identity=proof['target_identity'],
        target_entity_id=proof['entity']['entity_id'],
        dispatch_final_admission=scene_target_final_admission_policy(first,proof,max_age_ms=1000)))
    assert not latest['entities'] and all(not r['authoritative_absence'] for r in latest['observations'].values())
    result=evaluate_output_dispatch_final_admission({'action_target':target},
        issue_boundary_monotonic=latest['observed_at_ms']/1000,latest_scene_state=latest)
    assert result.admitted and not result.latest_scene_is_newer,result.to_dict()


def test_mixed_source_advances_when_visual_provider_has_no_new_frame(app,tmp_path):
    from automation_studio.runtime_plan.capture_contract import CaptureProviderTransientIdle
    path,product,provider,state=fixture(tmp_path,CASES[0],cycles=3)
    capture=provider.capture_frame
    def with_idle(**kwargs):
        if provider.count==1:
            provider.count+=1
            raise CaptureProviderTransientIdle('capture_provider_no_new_frame','one event-driven idle',provider_id='controlled')
        return capture(**kwargs)
    provider.capture_frame=with_idle
    def projected(scene):
        product.scenes.append(dict(scene))
        data=json.loads(state.read_text(encoding='utf8'))
        data.update(sequence=data['sequence']+1,produced_at_unix_ms=time.time()*1000)
        data['actors']['goal']['px']+=7
        state.write_text(json.dumps(data),encoding='utf8')
    product.set_scene_state_projection_observer_factory(lambda _:projected)
    _,scenes=run(path,product,provider)
    assert [s['navigation']['target_position']['x'] for s in scenes]==[300,307,314]
    assert scenes[1]['frame_id']=='' and scenes[1]['perception']['frame_manifest']=={}
    assert len({s['navigation']['target_track_id'] for s in scenes})==1
    assert all(s['navigation']['control_readiness']['ok'] for s in scenes)


def test_structured_post_action_barrier_waits_for_producer_not_capture(app,tmp_path):
    from automation_studio.unified_perception import UnifiedPerceptionSceneSource
    from automation_studio.observation_barrier import ObservationBarrierRequest,frame_identity_from_scene_state
    path,_,_=independent_case(tmp_path,CASES[0],cycles=1)
    bp=load_blueprint_v2(path);observe=next(n for n in bp.nodes if n.id=='observe')
    profile=next(r.value for r in bp.resources if r.id=='structured_profile')
    owner=UnifiedPerceptionSceneSource(profile=profile,capture_provider=None,run_id='source_barrier',
        temporal_scene_profile=next(r.value for r in bp.resources if r.resource_type=='temporal_scene_profile'))
    try:
        first=owner.observe_scene_state();anchor=time.monotonic()
        state=Path(profile['observers'][0]['params']['path'])
        data=json.loads(state.read_text(encoding='utf8'))
        time.sleep(.02)
        data.update(sequence=2,produced_at_unix_ms=time.time()*1000)
        state.write_text(json.dumps(data),encoding='utf8')
        result=owner.await_fresh_observation(request=ObservationBarrierRequest(
            anchor_monotonic=anchor,timeout_ms=1000,expected_identity=frame_identity_from_scene_state(first)))
        assert result['ok'],result
        assert result['observed_at_monotonic']>anchor and result['frame_manifest']=={}
        assert result['observation_manifest']['kind']=='structured'
        assert owner.capture_session is None
    finally:owner.close()


def test_fused_independent_sources_keep_the_shortest_producer_expiry(app,tmp_path):
    path,product,provider=independent_case(tmp_path,CASES[0],cycles=1)
    bp=load_blueprint_v2(path)
    profile=next(r.value for r in bp.resources if r.id=='structured_profile')
    source=profile['observers'][1]
    second=json.loads(json.dumps(source));second['observer_id']='second_target'
    second['params']['path']=str(tmp_path/'other_publisher.json')
    second['params']['provider_id']='independent.other'
    data=json.loads(Path(source['params']['path']).read_text(encoding='utf8'))
    data.update(provider_id='independent.other',valid_for_ms=500)
    Path(second['params']['path']).write_text(json.dumps(data),encoding='utf8')
    profile['observers'].append(second)
    observe=next(n for n in bp.nodes if n.id=='observe')
    observe.params['evidence_fusion_profile']=dict(profile_id='independent_fusion',enabled=True,position_merge_distance_px=8)
    save_blueprint_v2(bp,path)
    _,scenes=run(path,product,provider)
    scene=scenes[0]
    record=next(r for r in scene['perception']['resolved_evidence'] if r['semantic_role']=='target')
    assert record['source_count']==2
    expiries=[p['structured_state']['expires_at_monotonic'] for p in record['source_provenance']]
    assert record['expires_at_monotonic']==min(expiries)
    proof=inspect_scene_target_evidence(scene,now_ms=scene['observed_at_ms'])
    assert proof['ok'] and proof['expires_at_ms']==pytest.approx(min(expiries)*1000)
