"""S1: real file/UTF-8 worker + controlled RGB Capture, canonical Runner, zero OS input."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import time

import pytest

from tests.test_random_target_moveto_acceptance import app, PaintedProduct, PaintedProvider
from tests.test_continuous_move_to_2d import planar_plan
from tools.random_target_tracking_host import PlanarWorld
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
)
from automation_studio.continuous_navigation_authoring import create_continuous_navigation_trials
from automation_studio.structured_state_provider import SNAPSHOT_SCHEMA, OBSERVER_TYPE


CASES = [((640, 480), 'actors', ('hero', 'goal'), ('px', 'py'), 'window_client'),
         ((920, 620), 'objects', ('pilot', 'beacon'), ('east', 'south'), 'window_client')]


def fixture(tmp_path, case, cycles=3, mutate=None, visual=False):
    size, container, ids, axes, space = case
    path = planar_plan(tmp_path, rounds=1)
    trial = create_continuous_navigation_trials(path, input_template_path=path,
        movement_plane='xy', movement_scope='window_relative_xy')
    path = Path(trial['readonly']['path'])
    bp = load_blueprint_v2(path)
    next(e for e in bp.edges if e.src_node == 'observe' and e.src_port == 'success').dst_node = 'wait'
    bp.nodes = [n for n in bp.nodes if n.id != 'check']
    bp.edges = [e for e in bp.edges if e.src_node != 'check' and e.dst_node != 'check']
    next(n for n in bp.nodes if n.id == 'sample_gate').params['max_cycles'] = cycles
    next(n for n in bp.nodes if n.id == 'wait').params['seconds'] = .01
    observe = next(n for n in bp.nodes if n.id == 'observe')
    profile = observe.params['perception_profile']
    profile['profile_id']='structured_profile'
    old_observers = deepcopy(profile['observers'])
    state_path = tmp_path/'状态_日本語.json'
    profile['coordinate_space'] = space
    profile['observers'] = [dict(observer_id='external_'+role, observer_type=OBSERVER_TYPE,
        params=dict(path=str(state_path), provider_id='fixture.'+container, provider_version='1.2',
            source_entity_id=source_id, entity_path=container+'.'+source_id,
            x_path=axes[0], y_path=axes[1], id_path='id', confidence_path='confidence',
            coordinate_space=space, max_age_ms=1000),
        output=dict(kind='entity_position', entity_role=role, entity_id=role))
        for role, source_id in zip(('player','target'), ids)]
    if visual:
        for o in old_observers:o['params']['multi_instance']=False
        profile['observers'].extend(old_observers)
    next(r for r in bp.resources if r.resource_type=='temporal_scene_profile').value['loss_tolerance_frames']=2
    # Exercise resource-node authoring, persistence, validation and compilation.
    from automation_studio.blueprint_v2 import BlueprintV2Resource, BlueprintV2Node, BlueprintV2Edge
    bp.resources.append(BlueprintV2Resource('structured_profile', 'observer_profile', value=deepcopy(profile)))
    bp.nodes.append(BlueprintV2Node('structured_profile', 'resource.observer_profile',
        params={'resource_id':'structured_profile'}))
    bp.edges.append(BlueprintV2Edge('structured_profile_edge','resource','structured_profile','observer_profile',
                                  'observe','observer_profile'))
    if visual:
        next(n for n in bp.nodes if n.id == 'observe').params['evidence_fusion_profile'] = dict(
            profile_id='mixed', enabled=True, position_merge_distance_px=8, position_conflict_mode='held')
    if space=='screen':
        observe.params['evidence_resolution_profile']['required_coordinate_space']='screen'
        source=next(r for r in bp.resources if r.resource_type=='capture_source')
        source.value.update(source_kind='virtual_desktop',window_binding_id='',target_role='',coordinate_space='screen')
        next(r for r in bp.resources if r.resource_type=='capture_transport').value['provider_id']='mss_virtual_desktop'
        next(r for r in bp.resources if r.resource_type=='temporal_scene_profile').value['enabled']=False
    save_blueprint_v2(bp, path)
    compiled = compile_saved_blueprint_product(path)
    assert any(n.op == 'scene_state_source' for n in compiled.plan.nodes)
    world = PlanarWorld(rounds=1, width=size[0], height=size[1])
    product = PaintedProduct(world)
    class Provider(PaintedProvider):
        def capture_frame(self, **kw):
            result = super().capture_frame(**kw)
            # This fixture is only a source/publisher. It never writes SceneState.
            if space == 'screen':
                result.frame = replace(result.frame, coordinate_space=space,region=(-80,25,*size))
            if not state_path.exists():
                data = dict(schema=SNAPSHOT_SCHEMA, provider_id='fixture.'+container, provider_version='1.2',
                    generation=1, sequence=1, produced_at_unix_ms=time.time()*1000,
                    valid_for_ms=1000, coordinate_space=space,
                    window_hwnd=product.window_service.info.hwnd if space=='window_client' else 0,
                    capture_region=[0,0,*size] if space=='window_client' else [-80,25,*size], content_size=list(size))
                data[container] = {source_id:dict(id=source_id, confidence=.96,
                    **{axes[0]:x,axes[1]:y}) for source_id,x,y in [(ids[0],80,120),(ids[1],300,260)]}
            else:
                data = json.loads(state_path.read_text(encoding='utf-8'))
            if mutate:
                mutate(self.count, data)
            state_path.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
            self.data = deepcopy(data)
            return result
    provider=Provider(world);product.capture_provider=provider
    return path, product, provider, state_path


def run(path, product, provider):
    try:
        out=product.run(CanonicalApplicationRunRequest(project_path=path,
            execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
            max_steps=200, run_timeout_ms=15000), detailed_view_projection=False)
    finally:
        provider.close()
    assert out.receipt.ok, out.receipt.error
    assert out.receipt.unique_runner and not out.second_runner
    assert not product.world.key_events and not out.result.input_results
    (path.parent/'structured-evidence.json').write_text(json.dumps(product.scenes,indent=2),encoding='utf-8')
    return out, product.scenes


@pytest.mark.parametrize('case', CASES)
def test_saved_profile_file_worker_to_evidence_temporal_scene_and_unique_runner(app,tmp_path,case):
    def update(count,data):
        data.update(sequence=count,produced_at_unix_ms=time.time()*1000)
        data[case[1]][case[2][1]][case[3][0]]+=count
    path,product,provider,_=fixture(tmp_path,case,mutate=update)
    out,scenes=run(path,product,provider)
    assert len(scenes)==3
    tracks=[];points=[]
    for scene in scenes:
        assert len(scene['entities'])==2, [r['reason'] for r in scene['observations'].values()]
        assert scene['navigation']['control_readiness']['ok'], scene['navigation']['control_readiness']
        assert scene['coordinate_space']==case[4]
        records=scene['perception']['resolved_evidence']
        assert len(records)==2 and all(r['status']=='accepted' for r in records)
        for r in records:
            p=r['source_provenance'][0]['structured_state']
            assert p['provider_id']=='fixture.'+case[1] and p['provider_version']=='1.2'
            assert p['origin_kind']=='external_provider' and p['provider_kind']=='file_json'
            assert p['input_authority'] is False and p['synchronized_with_capture'] is False
            assert p['invocation_purpose']=='READ_ONLY_EVIDENCE'
            assert r['frame_id']=='' and r['source_types']==[OBSERVER_TYPE]
            assert r['observation_id']==scene['observation_id']
            assert r['observed_at_monotonic']==p['observed_at_monotonic']
        tracks.append(tuple(e['track_id'] for e in scene['entities']))
        points.append(scene['navigation']['target_position']['x'])
    assert len(set(tracks))==1 and len(set(points))==3
    assert points==[301,303,306]
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


@pytest.mark.parametrize('case', CASES)
def test_unchanged_snapshot_is_not_a_new_observation_or_authoritative_absence(app,tmp_path,case):
    path,p,provider,_=fixture(tmp_path,case)
    _,scenes=run(path,p,provider)
    assert len(scenes[0]['entities'])==2,scenes[0]['observations']
    for scene in scenes[1:]:
        assert not scene['entities'] and scene['player']['position'] is None
        assert not scene['navigation']['control_readiness']['ok']
        assert not scene['perception']['resolved_evidence']
        assert all(r['reason']=='structured_state_unchanged' for r in scene['observations'].values())
        assert all(not r['authoritative_absence'] for r in scene['observations'].values())
        assert 'target_visible' not in scene['navigation']
    assert scenes[1]['perception']['temporal_scene_state']['temporarily_lost_tracks']


@pytest.mark.parametrize('fault',['stale','future','space','window','geometry','identity','version','nan','timestamp_missing','generation_missing'])
def test_invalid_source_cannot_project_entities(app,tmp_path,fault):
    def corrupt(count,data):
        if fault=='stale': data['produced_at_unix_ms']-=10000
        if fault=='future': data['produced_at_unix_ms']+=10000
        if fault=='space': data['coordinate_space']='world'
        if fault=='window': data['window_hwnd']+=1
        if fault=='geometry': data['content_size'][0]+=1
        if fault=='identity': data['actors']['hero']['id']='other'
        if fault=='version': data['provider_version']='unreviewed'
        if fault=='nan': data['actors']['hero']['px']=float('nan')
        if fault=='timestamp_missing': data.pop('produced_at_unix_ms',None)
        if fault=='generation_missing': data.pop('generation',None)
    path,p,provider,_=fixture(tmp_path,CASES[0],cycles=1,mutate=corrupt)
    _,scenes=run(path,p,provider)
    if fault in {'identity','nan'}:
        assert not scenes[0]['player']['position']
    else:
        assert not scenes[0]['entities']
    assert not scenes[0]['navigation']['control_readiness']['ok']


def test_expired_repeat_and_generation_reset_do_not_revive_old_identity(app,tmp_path):
    def update(count,data):
        if count==2:
            data['produced_at_unix_ms']-=10000  # changed file, same revision, expired producer data
        if count==3:
            data.update(generation=2,sequence=1,produced_at_unix_ms=time.time()*1000)
    path,p,provider,_=fixture(tmp_path,CASES[0],mutate=update)
    _,scenes=run(path,p,provider)
    assert not scenes[1]['entities'] and not scenes[1]['navigation']['control_readiness']['ok']
    assert len(scenes[2]['entities'])==2
    assert {e['track_id'] for e in scenes[0]['entities']}.isdisjoint(e['track_id'] for e in scenes[2]['entities'])
    assert scenes[2]['perception']['temporal_scene_state']['diagnostics']['source_identity_reset']


def test_same_revision_changed_content_rejected(app,tmp_path):
    def update(count,data):
        if count==2:data['actors']['goal']['px']+=20
    path,p,provider,_=fixture(tmp_path,CASES[0],cycles=2,mutate=update)
    _,scenes=run(path,p,provider)
    assert not scenes[1]['entities']
    assert all('revision_reused_or_regressed' in r['reason'] for r in scenes[1]['observations'].values())


def test_visual_and_structured_positions_use_original_fusion_conflict_owner(app,tmp_path):
    path,p,provider,_=fixture(tmp_path,CASES[0],cycles=1,visual=True)
    _,scenes=run(path,p,provider)
    assert not scenes[0]['entities'], scenes[0]['perception']['resolved_evidence']
    assert any(r['status']=='held' for r in scenes[0]['perception']['resolved_evidence'])
    assert not scenes[0]['navigation']['control_readiness']['ok']


def test_world_without_reference_rejected_by_saved_profile_compilation(app,tmp_path):
    path,_,_,_=fixture(tmp_path,CASES[0],cycles=1)
    bp=load_blueprint_v2(path)
    resource=next(r for r in bp.resources if r.id=='structured_profile')
    resource.value['coordinate_space']='world'
    for o in resource.value['observers']:o['params']['coordinate_space']='world'
    save_blueprint_v2(bp,path)
    with pytest.raises(ValueError,match='coordinate_reference'):
        compile_saved_blueprint_product(path)


def test_screen_source_uses_actual_desktop_frame_without_double_origin_projection_or_navigation_bypass(app,tmp_path):
    case=(*CASES[1][:4],'screen')
    path,p,provider,_=fixture(tmp_path,case,cycles=1)
    _,scenes=run(path,p,provider)
    scene=scenes[0]
    assert len(scene['entities'])==2,scene['observations']
    assert scene['coordinate_space']=='screen'
    assert scene['player']['position']=={'x':80,'y':120}
    assert scene['navigation']['target_position']=={'x':300,'y':260}
    assert scene['perception']['frame_manifest']['capture_region']==[-80,25,920,620]
    assert not scene['navigation']['control_readiness']['ok']
    assert all(r['status']=='accepted' and r['coordinate_space']=='screen'
               for r in scene['perception']['resolved_evidence'])


@pytest.mark.parametrize('fault',['missing','malformed'])
def test_read_failure_retains_only_temporal_wait_identity_never_absence_or_positions(app,tmp_path,fault):
    path,p,provider,state=fixture(tmp_path,CASES[0],cycles=2)
    capture=provider.capture_frame
    def read_failure(**kw):
        result=capture(**kw)
        if provider.count==2:
            if fault=='missing':state.unlink()  # This test's own newly created JSON only.
            else:state.write_text('{broken',encoding='utf-8')
        return result
    provider.capture_frame=read_failure
    _,scenes=run(path,p,provider)
    assert len(scenes[0]['entities'])==2
    scene=scenes[1]
    assert not scene['entities'] and not scene['navigation']['control_readiness']['ok']
    assert 'target_visible' not in scene['navigation']
    assert all('FILE_READ_FAILED' in r['reason'] for r in scene['observations'].values())
    assert scene['perception']['temporal_scene_state']['temporarily_lost_tracks']
    assert not scene['perception']['temporal_scene_state']['diagnostics']['source_identity_reset']


def test_data_expires_without_producer_update_even_in_new_observer_instance(app,tmp_path):
    from automation_studio.unified_perception import ObserverRuntimeRegistry, DeclarativeObserverProfile
    from automation_studio.framebus_latest_only import FrameSnapshot
    from automation_studio.structured_state_provider import FileStructuredStateObserver
    path,p,provider,state=fixture(tmp_path,CASES[0],cycles=1)
    _,scenes=run(path,p,provider)
    data=json.loads(state.read_text(encoding='utf-8'))
    old_produced=data['produced_at_unix_ms']
    data['produced_at_unix_ms']-=10000
    state.write_text(json.dumps(data),encoding='utf-8')
    # A new runtime must not turn file mtime or its new start time into freshness.
    bp=load_blueprint_v2(path)
    raw=next(r for r in bp.resources if r.id=='structured_profile').value['observers'][0]
    manifest=scenes[0]['perception']['frame_manifest']
    frame=FrameSnapshot(frame_id=99,backend_id=manifest['backend_id'],backend_generation=1,
        captured_at_monotonic=time.monotonic(),content_size=(640,480),capture_region=(0,0,640,480),
        coordinate_space='window_client',payload=b'',metadata=(('captured_window_hwnd','4320'),))
    result=FileStructuredStateObserver()(frame,DeclarativeObserverProfile.from_dict(raw))
    assert not result.matched and 'snapshot_stale' in result.reason
    assert not result.authoritative_absence
    assert scenes[0]['perception']['resolved_evidence'][0]['source_provenance'][0]['structured_state']['produced_at_unix_ms']==old_produced


def test_builtin_reader_cannot_be_promoted_to_input_authority():
    from automation_studio.structured_state_provider import FileStructuredStateObserver,READER_ID,READ_CAPABILITY
    from automation_studio.external_integration import ExternalInvocationRequest
    reader=FileStructuredStateObserver()
    result=reader.host.invoke(ExternalInvocationRequest('no_authority','isolated',READER_ID,
        READ_CAPABILITY,'AUTHORIZED_ACTUATION',{},1000))
    assert result.status=='FAILED' and result.error_code=='EXTERNAL_INTEGRATION_ACTUATION_ADMISSION_REQUIRED'
    assert reader.host.active_worker_count()==0
    assert reader.host.diagnostics()['started_count']==0


def test_producer_expiry_blocks_navigation_before_scene_state_ttl(app,tmp_path):
    from automation_studio.navigation_scene_evidence import inspect_navigation_scene
    def short_validity(count,data):data['valid_for_ms']=500
    path,p,provider,_=fixture(tmp_path,CASES[0],cycles=1,mutate=short_validity)
    _,scenes=run(path,p,provider)
    scene=scenes[0]
    expiry=min(r['expires_at_monotonic']*1000 for r in scene['perception']['resolved_evidence'])
    assert expiry+1 < scene['expires_at_ms']
    admission=inspect_navigation_scene(scene,now_ms=expiry+1)
    assert not admission['ok'] and admission['reason']=='NAVIGATION_ENTITY_EVIDENCE_EXPIRED'


def _reader_clock_case(tmp_path,monkeypatch,kind):
    """Deterministic reproduction of precise producer UTC vs GetTickCount64 phase."""
    from types import SimpleNamespace
    import hashlib
    from automation_studio.structured_state_provider import FileStructuredStateObserver
    from automation_studio.unified_perception import DeclarativeObserverProfile
    from automation_studio.framebus_latest_only import FrameSnapshot
    clock={'mono':1000.0}
    monkeypatch.setattr(time,'time',lambda:1000.0)
    monkeypatch.setattr(time,'monotonic',lambda:clock['mono'])
    owner=FileStructuredStateObserver()
    clock['mono']=1000.010
    snapshot=dict(schema=SNAPSHOT_SCHEMA,provider_id='clock.case',provider_version='1',
        generation=1,sequence=1,produced_at_unix_ms=1000012.,valid_for_ms=500,
        coordinate_space='window_client',window_hwnd=37,capture_region=[0,0,640,480],content_size=[640,480],
        entity=dict(id='one',x=20.,y=30.,confidence=1.))
    read_clock=dict(unix_ms=1000014.,monotonic=1000.010)
    params=dict(provider_id='clock.case',provider_version='1',source_entity_id='one',entity_path='entity',
        id_path='id',x_path='x',y_path='y',confidence_path='confidence',coordinate_space='window_client',max_age_ms=500)
    if kind=='structured_state_file':params['path']=str(tmp_path/'snapshot.json')
    else:params['process']=dict(pid=1,creation_time_filetime=1,exe_path=str(tmp_path/'owner.exe'),exe_sha256='0'*64,
        architecture='x64',window_hwnd=37,locator_property='owner.optin',authorization='READ_ONLY_PUBLISHED_SNAPSHOT',
        layout=dict(schema='seqlock_utf8_json_v1',magic='OWNER_V1',abi_version=1,capacity=1024))
    profile=DeclarativeObserverProfile.from_dict(dict(observer_id='clock',observer_type=kind,params=params,
        output=dict(kind='entity_position',entity_role='target',entity_id='one')))
    def read(_):
        return SimpleNamespace(status='SUCCEEDED',structured_content=dict(snapshot=deepcopy(snapshot),
            sha256=hashlib.sha256(json.dumps(snapshot).encode()).hexdigest(),read_clock=dict(read_clock),process_provenance={}))
    monkeypatch.setattr(owner.host,'invoke',read)
    frame=FrameSnapshot(frame_id=1,backend_id='controlled',backend_generation=1,captured_at_monotonic=1000.,
        coordinate_space='window_client',content_size=(640,480),capture_region=(0,0,640,480),payload=b'',
        metadata=(('captured_window_hwnd','37'),))
    return owner,profile,frame,snapshot,read_clock,clock


@pytest.mark.parametrize('kind',['structured_state_file','structured_state_memory'])
def test_reader_clock_pair_accepts_past_data_despite_tick_phase(tmp_path,monkeypatch,kind):
    owner,profile,frame,_,read_clock,_=_reader_clock_case(tmp_path,monkeypatch,kind)
    result=owner(frame,profile)
    assert result.matched,result.reason
    assert result.observed_at_monotonic==pytest.approx(1000.008)
    assert (read_clock['monotonic']-result.observed_at_monotonic)*1000==pytest.approx(2.)


@pytest.mark.parametrize('kind',['structured_state_file','structured_state_memory'])
@pytest.mark.parametrize('age_ms,reason',[(-.5,'timestamp_in_future'),(501.,'snapshot_stale')])
def test_reader_clock_keeps_future_and_expiry_rejections(tmp_path,monkeypatch,kind,age_ms,reason):
    owner,profile,frame,data,read_clock,_=_reader_clock_case(tmp_path,monkeypatch,kind)
    data['produced_at_unix_ms']=read_clock['unix_ms']-age_ms
    result=owner(frame,profile)
    assert not result.matched and reason in result.reason
    assert not result.authoritative_absence


@pytest.mark.parametrize('kind',['structured_state_file','structured_state_memory'])
def test_reader_clock_repeat_cannot_renew_original_expiry(tmp_path,monkeypatch,kind):
    owner,profile,frame,_,read_clock,clock=_reader_clock_case(tmp_path,monkeypatch,kind)
    first=owner(frame,profile);assert first.matched,first.reason
    read_clock.update(unix_ms=1000020.,monotonic=1000.020);clock['mono']=1000.020
    repeat=owner(replace(frame,frame_id=2),profile)
    assert not repeat.matched and repeat.reason=='structured_state_unchanged'
    assert repeat.source_metadata['structured_state']['expires_at_monotonic']==first.source_metadata['structured_state']['expires_at_monotonic']
    read_clock.update(unix_ms=1000510.,monotonic=1000.510);clock['mono']=1000.510
    expired=owner(replace(frame,frame_id=3),profile)
    assert not expired.matched and 'snapshot_stale' in expired.reason
