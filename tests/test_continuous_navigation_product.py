"""Isolated product-chain evidence, explicitly not DNF/live model acceptance."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import time

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product,RuntimeServiceBundle
from automation_studio.continuous_navigation_authoring import create_continuous_navigation_trials,inspect_navigation_observation
from automation_studio.navigation_scene_evidence import inspect_navigation_scene
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import (
    _DeterministicApplicationService,_DeterministicInputService,_request,
)
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest,APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
)
from automation_studio.services.input_service import InputService,InputBackend,InputRequest,InputResult,_run_dispatch_final_admission
from test_game_observation_g01 import saved_recognition

ROOT=Path(__file__).resolve().parents[1]


class GuardedFixtureInput(InputService):
    """Exercise InputService's actual pre-issue predicate, never a Win32 backend."""
    def __init__(self,world):
        super().__init__();self.world=world;self.rejects=[];self.mutate=None
        recording=_DeterministicInputService(world)
        class Backend(InputBackend):
            name='bound_foreground_pyautogui'
            def execute(self,request):
                if request.action not in {'key_up','mouse_up'}:
                    rejected=_run_dispatch_final_admission(request,request.metadata)
                    if rejected:
                        return InputResult(ok=False,action=request.action,backend=request.backend,
                            dry_run=False,error='OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:'+rejected['reason'],
                            metadata=dict(request.metadata))
                return recording.execute(request)
        # Keep only the genuine dry-run backend and this recording transport.
        # with_dispatch_validator/execute remain the production implementation.
        self._backends={'dry_run':self._backends['dry_run']}
        self.register_backend(Backend())

    def execute(self,request):
        if self.mutate:self.mutate(request)
        result=super().execute(request)
        rejected=result.metadata.get('output_dispatch_final_admission',{})
        if rejected.get('admitted') is False:self.rejects.append(rejected)
        return result


class ProductFixture(_DeterministicApplicationService):
    def __init__(self,**kwargs):
        super().__init__(**kwargs);self.scenes=[];self.input_service=GuardedFixtureInput(self.world)
        self.set_scene_state_projection_observer_factory(lambda _run_id:
            lambda scene:self.scenes.append(deepcopy(scene)))


@pytest.mark.parametrize('denied',['request','first_scope','second_scope'])
def test_recording_fixture_composes_all_dispatch_validators_before_issuing(denied):
    host=ProductFixture();service=host.input_service;calls=[]
    def decision(name):
        def validate(*args):
            calls.append(name)
            return dict(ok=name!=denied,admitted=name!=denied,reason=name)
        return validate
    scoped=service.with_dispatch_validator(decision('first_scope')).with_dispatch_validator(decision('second_scope'))
    assert scoped is not service and not hasattr(service,'_dispatch_validator')
    assert set(scoped._backends)=={'dry_run','bound_foreground_pyautogui'}
    result=scoped.execute(InputRequest(action='key_down',backend='bound_foreground_pyautogui',key='d',
        dispatch_final_admission=decision('request')))
    assert not result.ok and not host.world.requests
    assert calls==['request','first_scope','second_scope'][:['request','first_scope','second_scope'].index(denied)+1]
    assert service.rejects[-1]['reason']==denied


def test_recording_fixture_scope_isolation_and_cancelled_release_remain_real():
    host=ProductFixture();service=host.input_service;cancelled=[False];calls=[]
    def permission(request,moment):
        calls.append(request.action)
        return dict(ok=not cancelled[0],admitted=not cancelled[0],reason='fixture_cancelled')
    def request(action,key='d'):
        return InputRequest(action=action,backend='bound_foreground_pyautogui',key=key,
            dispatch_final_admission=lambda _:dict(ok=True,admitted=True))
    scoped=service.with_dispatch_validator(permission)
    other=service.with_dispatch_validator(lambda *_:dict(ok=False,admitted=False,reason='other_run'))
    assert scoped.execute(request('key_down')).ok
    assert not other.execute(request('key_down','a')).ok
    cancelled[0]=True;downs=len(host.world.requests)
    assert not scoped.execute(request('key_down','a')).ok and len(host.world.requests)==downs
    assert scoped.execute(request('key_up')).ok
    assert [r.action for r in host.world.requests]==['key_down','key_up']
    assert 'key_up' not in calls
    assert service.execute(request('key_down','a')).ok


@pytest.fixture
def trials(tmp_path):
    source=tmp_path/'observation.json'
    save_blueprint_v2(load_blueprint_v2(ROOT/'examples/p2_continuous_stateful_browser_moveto_v4320.blueprint_v2.json'),source)
    original=source.read_bytes()
    # The reference's two visual markers overlap below 72px; preserve its
    # existing calibrated radius, rather than hiding missing-player evidence.
    result=create_continuous_navigation_trials(source,input_template_path=source,left_key='a',right_key='d',stop_radius=72)
    assert source.read_bytes()==original
    return source,result


def readonly_request(path):
    return CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION,max_steps=200,skip_wait=True,
        requested_run_id='navigation-readonly-fixture',event_retention=400)


def configured_movement(trials):
    _,result=trials;path=Path(result['movement']['path']);p=load_blueprint_v2(path)
    # Explicit fixture-only permission. The product author always saves NOT ARMED.
    p.settings.update(dry_run=False,real_input=True,supervised_broad_desktop=True)
    move=next(n for n in p.nodes if n.id=='move');move.params['require_scene_context']=False
    save_blueprint_v2(p,path);return path


def controller(outcome):
    return outcome.result.data_outputs.get('move',{}).get('controller_result',{}) if outcome.result else {}


def test_twenty_formal_fresh_frames_have_real_accepted_entities_no_input(trials):
    _,paths=trials;service=ProductFixture()
    outcome=service.run(readonly_request(paths['readonly']['path']))
    assert outcome.receipt.ok,(outcome.receipt.to_dict(),getattr(outcome.result,'error',''))
    assert len(service.scenes)==20,(outcome.receipt.to_dict(),getattr(outcome.result,'visited',None),outcome.service_diagnostics)
    assert len({s['frame_id'] for s in service.scenes})==20
    for scene in service.scenes:
        check=scene['navigation']['control_readiness']
        assert check['ok'],check
        assert check['player']['track_id'] and check['target']['track_id']
        assert check['player']['evidence_ids'] and check['target']['evidence_ids']
    assert service.world.requests==[]
    assert outcome.service_diagnostics['capture_backend_product']['closed']


@pytest.mark.parametrize('player,target',[(300,700),(700,300)])
def test_continuous_controller_standard_product_reaches_new_frame_arrival(trials,player,target):
    path=configured_movement(trials);service=ProductFixture()
    service.world.player_x=player;service.world.target_x=target
    outcome=service.run(_request(path,run_id='navigation-product-fixture'))
    result=controller(outcome)
    assert outcome.receipt.ok,(result.get('reason'),result.get('navigation_admission',{}).get('reason'),service.input_service.rejects)
    assert result['ok'] and result['arrival_confirmations']==2
    assert result['atomic_action_count']>=3 and result['input_clean']
    assert result['strict_entity_evidence'] and result['navigation_admission']['ok']
    assert service.input_service.rejects==[]
    assert all(r.hwnd==service.window_service.info.hwnd for r in service.world.requests)
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    assert outcome.service_diagnostics['supervised_desktop_io']['closed']


@pytest.fixture
def accepted_scene(trials):
    _,paths=trials;service=ProductFixture()
    path=Path(paths['readonly']['path']);p=load_blueprint_v2(path)
    next(n for n in p.nodes if n.id=='sample_gate').params['max_cycles']=1;save_blueprint_v2(p,path)
    service.run(readonly_request(paths['readonly']['path']))
    assert service.scenes
    return service.scenes[0]


@pytest.mark.parametrize('fault,reason',[
    ('player_missing','PLAYER_MISSING'),('target_missing','TARGET_MISSING'),
    ('ambiguous','TARGET_AMBIGUOUS'),('nonfinite','POSITION_INVALID'),
    ('old_frame','FRAME_MISMATCH'),('expired','SCENE_NOT_CURRENT'),
    ('held','ENTITY_EVIDENCE_MISSING'),('wrong_generation','ENTITY_LINEAGE_MISMATCH'),
    ('not_visible','NOT_CURRENT_TRACK'),('wrong_coordinate','COORDINATE_SPACE_MISMATCH'),
    ('missing_time','SCENE_NOT_CURRENT'),
])
def test_strict_navigation_refuses_invalid_current_facts(accepted_scene,fault,reason):
    scene=deepcopy(accepted_scene);now=scene['observed_at_ms']
    if fault=='player_missing':scene['entities']=[e for e in scene['entities'] if e['role']!='player']
    if fault=='target_missing':scene['entities']=[e for e in scene['entities'] if e['role']!='target']
    if fault=='ambiguous':scene['entities'].append(deepcopy(next(e for e in scene['entities'] if e['role']=='target')))
    if fault=='nonfinite':
        player=next(e for e in scene['entities'] if e['role']=='player');player['position']['x']=float('nan')
        scene['player']['position']=player['position']
    if fault=='old_frame':scene['frame_id']='different'
    if fault=='expired':now=scene['expires_at_ms']+1
    if fault=='held':scene['perception']['resolved_evidence'][0]['status']='held'
    if fault=='wrong_generation':scene['perception']['resolved_evidence'][0]['window_generation']+=1
    if fault=='not_visible':scene['entities'][0]['visible']=False
    if fault=='wrong_coordinate':scene['coordinate_space']='different'
    if fault=='missing_time':
        scene['observed_at_ms']=0;scene['perception']['frame_manifest']['captured_at_monotonic']=0
    result=inspect_navigation_scene(scene,now_ms=now)
    assert not result['ok'] and reason in result['reason'],result


@pytest.mark.parametrize('field',['source_generation','window_generation','backend_generation','device_generation','materialization_id','model_bindings','room_id','geometry','track'])
def test_task_pins_source_model_window_tracks_context_and_geometry(accepted_scene,field):
    scene=deepcopy(accepted_scene);now=scene['observed_at_ms']
    baseline=inspect_navigation_scene(scene,now_ms=now);assert baseline['ok'],baseline
    if field in {'source_generation','window_generation','backend_generation','device_generation','materialization_id'}:
        value='new' if field=='materialization_id' else 2
        scene['perception']['frame_manifest'][field]=value
        scene['perception']['temporal_scene_state']['source_identity'][field]=value
        for r in scene['perception']['resolved_evidence']:r[field]=value
    elif field=='model_bindings':scene['perception']['temporal_scene_state']['source_identity'][field]=[['other','revision']]
    elif field=='room_id':scene['room_id']='new-room'
    elif field=='geometry':scene['perception']['frame_manifest']['metadata']['source_full_size']='changed-size'
    else:
        entity=scene['entities'][0];entity['track_id']='recycled'
        # A newly selected identity must be internally consistent with Temporal;
        # changing only the entity is rejected earlier as an unresolved selection.
        scene['perception']['temporal_scene_state']['role_selections'][entity['role']]['track_id']='recycled'
    result=inspect_navigation_scene(scene,now_ms=now,expected_identity=baseline['identity'])
    assert not result['ok'] and result['reason']=='NAVIGATION_TASK_IDENTITY_CHANGED',result


def test_scene_source_success_is_not_position_success_and_room_unknown_blocks(trials):
    source,_=trials;p=load_blueprint_v2(source)
    node=next(n for n in p.nodes if n.spec=='orchestrator.scene_state_source')
    node.params['perception_profile']['observers']=[o for o in node.params['perception_profile']['observers']
        if o.get('output',{}).get('entity_role',o.get('entity_role'))!='player']
    # V0.1 observer metadata is intentionally left as the real original profile.
    save_blueprint_v2(p,source)
    result=create_continuous_navigation_trials(source,input_template_path=source)
    service=ProductFixture();outcome=service.run(readonly_request(result['readonly']['path']))
    assert not outcome.receipt.ok
    assert service.world.requests==[]
    assert service.scenes and not service.scenes[-1]['navigation']['control_readiness']['ok']


def test_missing_room_context_cannot_arm_new_trial(trials):
    path=configured_movement(trials);p=load_blueprint_v2(path)
    next(n for n in p.nodes if n.id=='move').params['require_scene_context']=True;save_blueprint_v2(p,path)
    service=ProductFixture();outcome=service.run(_request(path,run_id='navigation-context-unknown'))
    assert not outcome.receipt.ok and controller(outcome)['reason']=='NAVIGATION_SCENE_CONTEXT_REQUIRED'
    assert service.world.requests==[] and controller(outcome)['input_clean']


def test_exact_input_boundary_expiry_refuses_down_and_preserves_release(trials):
    path=configured_movement(trials);service=ProductFixture()
    def expire(request):
        if request.action=='key_down':
            original=request.dispatch_final_admission
            request.dispatch_final_admission=lambda issue:original(issue+10)
    service.input_service.mutate=expire
    outcome=service.run(_request(path,run_id='navigation-expired-at-issue'))
    assert not outcome.receipt.ok
    assert service.input_service.rejects and not any(r.action=='key_down' for r in service.world.requests)
    assert controller(outcome)['input_clean']


def test_strict_entity_mode_rejects_unproven_recovery_before_input(trials):
    from automation_studio.controller_product import (
        _validate_authorable_continuous_move_to_params, ControllerProductError,
    )
    path=configured_movement(trials);p=load_blueprint_v2(path)
    move=next(n for n in p.nodes if n.id=='move')
    move.params['recovery_policy']={'enabled':True}
    # Legacy recovery remains available. The new opt-in proof cannot authorize
    # a second, unguarded action after invalidating its own movement evidence.
    _validate_authorable_continuous_move_to_params(dict(move.params,require_entity_evidence=False))
    with pytest.raises(ControllerProductError,match='ENTITY_RECOVERY_NOT_PROVEN'):
        _validate_authorable_continuous_move_to_params(move.params)
    save_blueprint_v2(p,path)
    service=ProductFixture();outcome=service.run(_request(path,run_id='navigation-unproven-recovery'))
    assert not outcome.receipt.ok and service.world.requests==[]


def test_compile_save_reopen_not_armed_and_cancel_zero_assets(trials):
    source,result=trials;original=source.read_bytes()
    for role in ('readonly','movement'):
        path=Path(result[role]['path']);p=load_blueprint_v2(path)
        assert p.settings['dry_run'] is True and p.settings['real_input'] is False
        assert compile_saved_blueprint_product(path).plan
        assert p.meta['live_moveto']=='PENDING'
    assert source.read_bytes()==original


def test_publication_failure_removes_only_new_owned_files(trials,monkeypatch):
    source,_=trials;before={p.name:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    import automation_studio.continuous_navigation_authoring as module
    original=module.compile_saved_blueprint_product
    def compile_failure(path):
        if Path(path).name.startswith('navigation_moveto_'):raise ValueError('isolated publish failure')
        return original(path)
    monkeypatch.setattr(module,'compile_saved_blueprint_product',compile_failure)
    with pytest.raises(ValueError,match='isolated publish failure'):
        create_continuous_navigation_trials(source,input_template_path=source)
    assert {p.name:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}==before


@pytest.mark.parametrize('failure',['lost','replaced','stuck','takeover','timeout'])
def test_controller_terminal_paths_release_and_do_not_reuse_identity(trials,failure):
    path=configured_movement(trials)
    if failure=='timeout':
        p=load_blueprint_v2(path);next(n for n in p.nodes if n.id=='move').params['max_duration_ms']=1
        save_blueprint_v2(p,path)
    service=ProductFixture(move_on_input=failure!='stuck',human_takeover=failure=='takeover')
    if failure in {'lost','replaced'}:
        def change(request):
            if request.action=='key_down':
                if failure=='lost':service.world.target_visible=False
                else:service.world.target_x=450
        service.input_service.mutate=change
    outcome=service.run(_request(path,run_id='navigation-terminal-'+failure))
    assert not outcome.receipt.ok
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    assert outcome.service_diagnostics['capture_backend_product']['closed']
    assert controller(outcome)['input_clean']
    downs=sum(r.action=='key_down' for r in service.world.requests)
    ups=sum(r.action=='key_up' for r in service.world.requests)
    assert ups>=downs
    if failure in {'lost','replaced'}:assert downs==1


def test_multiple_output_transports_require_explicit_consumer_choice(trials):
    source,_=trials;p=load_blueprint_v2(source)
    output=deepcopy(next(r for r in p.resources if r.resource_type=='output_transport'))
    output.id='other_output';output.value['transport_id']='other_transport';p.resources.append(output)
    save_blueprint_v2(p,source)
    with pytest.raises(ValueError,match='OUTPUT_SELECTION_REQUIRED'):
        create_continuous_navigation_trials(source,input_template_path=source)
    result=create_continuous_navigation_trials(source,input_template_path=source,output_transport_resource_id=output.id)
    movement=load_blueprint_v2(result['movement']['path'])
    assert [r.id for r in movement.resources if r.resource_type=='output_transport']==[output.id]


def test_source_change_at_compile_end_rolls_back_only_own_new_files(trials,monkeypatch):
    source,_=trials;before=set(source.parent.iterdir())
    import automation_studio.continuous_navigation_authoring as module
    original=module.compile_saved_blueprint_product
    def change(path):
        result=original(path)
        if Path(path).name.startswith('navigation_moveto_'):
            p=load_blueprint_v2(source);p.name='Externally edited';save_blueprint_v2(p,source)
        return result
    monkeypatch.setattr(module,'compile_saved_blueprint_product',change)
    with pytest.raises(ValueError,match='OBSERVATION_CHANGED'):
        create_continuous_navigation_trials(source,input_template_path=source)
    assert set(source.parent.iterdir())==before
    assert load_blueprint_v2(source).name=='Externally edited'


def test_approved_yolo_only_target_stays_unknown_no_fake_player(saved_recognition,monkeypatch,tmp_path):
    """Two class/model fixtures; SDK/inference boundaries doubled, not SceneState."""
    from automation_studio import approved_model_runtime_product as models
    from automation_studio.resident_environment_context import ResidentEnvironmentContext
    from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings
    from automation_studio.explicit_wgc_window_capture_product_v4244 import _FakeWindowsCaptureModule
    from test_v4357_rm2_runtime_model_admission_enforcement import _FakePersistentSession
    from test_product_window_target_binding_wb4 import _MutableWindowService,_window,_authority
    _,model,source,name=saved_recognition
    original=(source.read_bytes(),model.read_bytes())
    result=create_continuous_navigation_trials(source)
    readonly=Path(result['readonly']['path'])
    assert result['declaration_gaps']==['player']
    admit_all_ready_runtime_model_bindings(readonly)
    monkeypatch.setattr(models,'PersistentUltralyticsYOLOSession',_FakePersistentSession)
    _FakePersistentSession.instances.clear()
    target=_window(501,title=name,class_name='IsolatedApp',executable=r'C:\Synthetic\App.exe')
    windows=_MutableWindowService([target]);authority=_authority(tmp_path,windows,target)
    sdk=_FakeWindowsCaptureModule(bytes((21,37,53))*320*180,320,180)
    env=ResidentEnvironmentContext(capture_window_service=windows,windows_capture_module=sdk,
        window_target_lease_provider=authority.resolve_role_lease,window_target_lease_validator=authority.validate_runtime_lease,
        window_target_snapshot_provider=authority.snapshot)
    try:
        env.configure(mode='ON_DEMAND',source_blueprint_path=readonly)
        observation=env.observe_fresh_once()
        assert observation.ok,observation.to_dict()
        scene=observation.scene_state
        assert scene['entities'] and scene['perception']['resolved_evidence']
        assert scene['perception']['frame_manifest']['backend_id']=='wgc_window'
        check=scene['navigation']['control_readiness']
        assert not check['ok'] and check['reason']=='NAVIGATION_PLAYER_MISSING',check
        assert scene['player']['position'] is None
        assert _FakePersistentSession.instances[0].request_count==1
        assert original==(source.read_bytes(),model.read_bytes())
    finally:env.close()
    assert all(s.closed for s in _FakePersistentSession.instances)


def test_primary_windowtarget_lease_replaces_legacy_matcher_in_standard_controller(tmp_path):
    from test_product_window_target_binding_wb4 import _MutableWindowService,_window,_authority
    from automation_studio.services.window_service import RectInfo
    source=tmp_path/'primary.json'
    p=load_blueprint_v2(ROOT/'examples/p2_continuous_stateful_browser_moveto_v4320.blueprint_v2.json')
    removed={n.id for n in p.nodes if n.spec=='resource.window_binding'}
    p.nodes=[n for n in p.nodes if n.id not in removed]
    p.edges=[e for e in p.edges if e.src_node not in removed and e.dst_node not in removed]
    p.resources=[r for r in p.resources if r.resource_type!='window_binding']
    for r in p.resources:
        if r.resource_type=='capture_source':r.value.update(window_binding_id='',target_role='primary')
        if r.resource_type=='supervised_desktop_io_policy':r.value.update(window_binding_id='',capture_scope='virtual_desktop')
    save_blueprint_v2(p,source)
    paths=create_continuous_navigation_trials(source,input_template_path=source,left_key='a',right_key='d',stop_radius=72)
    path=configured_movement((source,paths))
    target=replace(_window(923,title='Independent reference window'),rect=RectInfo(100,100,1100,700),
                   client_rect=RectInfo(100,100,1100,700),dpi=96)
    windows=_MutableWindowService([target]);authority=_authority(tmp_path,windows,target)
    service=ProductFixture();service.window_service=windows
    outcome=service.run(_request(path,run_id='navigation-primary-lease'),services=RuntimeServiceBundle(
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease))
    assert outcome.receipt.ok,(outcome.receipt.error,controller(outcome))
    assert all(r.hwnd==target.hwnd for r in service.world.requests)
    capture=outcome.service_diagnostics['capture_backend_product']
    output=outcome.service_diagnostics['supervised_desktop_io']
    assert capture['product_window_target_authority_consumed']
    assert output['product_window_target_role']=='primary' and output['input_clean']
    assert not any(r.resource_type=='window_binding' for r in load_blueprint_v2(path).resources)
