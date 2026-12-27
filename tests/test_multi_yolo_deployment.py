"""Isolated formal authoring/binding/admission/Runner; no real GPU or input."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product,run_saved_blueprint_product,RuntimeServiceBundle
from automation_studio.vision_model_deployment_product import (
    author_multi_yolo_observation_blueprint,inspect_multi_yolo_configuration,VisionModelDeploymentError)
from automation_studio.vision_model_deployment_binding_product import (
    inspect_multi_yolo_binding_plan,submit_multi_yolo_bindings,VisionModelBindingError)
from automation_studio.vision_model_deployment_admission_product import inspect_vision_model_admission_plan,submit_vision_model_admissions
from automation_studio.model_binding_readiness_product import inspect_model_binding_readiness,READY
from automation_studio.runtime_model_admission_product import inspect_runtime_model_admission_context,submit_runtime_model_admission
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from tests.test_v4_500_vd1_vision_model_deployment_authoring import _approved_model,_prepare_project_root
from tests.test_layer6b_multi_model_observer_stack_product_closure import _StackFakePersistentSession
from tests.test_product_window_target_binding_wb4 import _authority,_MutableWindowService,_window,_StaticProvider


def selections(root,count=3,reverse=False):
    _prepare_project_root(root)
    rows=[]
    for i in range(count):
        name=['actor','marker','object'][i]
        path=_approved_model(root/f'source_{i}',class_names=[name])
        p=load_blueprint_v2(path);r=p.resources[0]
        r.value.update(model_resource_id=f'model_resource:independent_{i}',resource_revision=f'rev-{i}')
        save_blueprint_v2(p,path)
        role=(['target','player','entity'] if reverse else ['player','target','entity'])[i]
        rows.append(dict(model_blueprint_path=str(path),model_resource_id=r.value['model_resource_id'],
            class_mappings=[dict(class_id=0,class_name=name,entity_role=role,entity_id=f'entity_{i}')]))
    return rows


def authored(root,count=3,reverse=False):
    rows=selections(root,count,reverse)
    result=author_multi_yolo_observation_blueprint(rows,project_root=root)
    return Path(result['blueprint_path']),rows


def bind(path):
    plan=inspect_multi_yolo_binding_plan(path)
    return submit_multi_yolo_bindings(path,human_confirmed=True,
        expected_target_blueprint_sha256=plan['target_blueprint_sha256'])


@pytest.mark.parametrize('count',[1,2,3])
def test_n_models_author_bind_admit_reload_and_portable_copies(tmp_path,count):
    path,rows=authored(tmp_path,count)
    sources={r['model_blueprint_path']:Path(r['model_blueprint_path']).read_bytes() for r in rows}
    p=load_blueprint_v2(path)
    assert len([r for r in p.resources if r.resource_type=='capture_source'])==1
    assert len([r for r in p.resources if r.resource_type=='capture_transport'])==1
    assert not [r for r in p.resources if r.resource_type=='model_resource']
    before=path.read_bytes();plan=inspect_multi_yolo_binding_plan(path)
    with pytest.raises(VisionModelBindingError,match='CONFIRMATION'):
        submit_multi_yolo_bindings(path,human_confirmed=False,expected_target_blueprint_sha256=plan['target_blueprint_sha256'])
    assert path.read_bytes()==before
    result=bind(path)
    assert result['tw6_readiness']['overall_status']==READY
    imported=[r for r in load_blueprint_v2(path).resources if r.resource_type=='model_resource']
    assert len({r.id for r in imported})==count
    assert imported[0].id=='model_metadata_vd1'
    assert len(result['final_plan']['models'])==count
    assert inspect_vision_model_admission_plan(path)['ready_unadmitted_count']==count
    before=path.read_bytes()
    admission=submit_vision_model_admissions(path,human_confirmed=True)
    assert admission['final_plan']['admitted_count']==count and path.read_bytes()==before
    assert submit_vision_model_admissions(path,human_confirmed=True)['transition_count']==0
    compiled=compile_saved_blueprint_product(path)
    scene=next(n for n in compiled.plan.nodes if n.op=='scene_state_source')
    assert len(scene.params['compiled_model_bindings'])==count
    assert len({r['model_resource_id'] for r in scene.params['compiled_model_bindings']})==count
    config=inspect_multi_yolo_configuration(path)
    assert all(Path(r['model_blueprint_path'])==path for r in config['models'])
    assert [r['class_mappings'][0]['class_name'] for r in config['models']]==['actor','marker','object'][:count]
    # Editing/removing a configuration creates a new unbound definition; all
    # previous approved assets, bindings and admission facts remain untouched.
    copy=author_multi_yolo_observation_blueprint(config['models'][:1],project_root=tmp_path)
    assert copy['blueprint_path']!=str(path) and path.read_bytes()==before
    assert not load_blueprint_v2(copy['blueprint_path']).resources[-1].value.get('model_bindings')
    assert all(Path(k).read_bytes()==v for k,v in sources.items())


@pytest.mark.parametrize('fault',['duplicate_model','draft','missing','revision'])
def test_invalid_selection_rejected_before_stack_publication(tmp_path,fault):
    rows=selections(tmp_path)
    if fault=='duplicate_model':rows.append(deepcopy(rows[0]))
    if fault=='missing':rows[1]['model_blueprint_path']=str(tmp_path/'missing.json')
    if fault=='revision':rows[1]['resource_revision']='wrong'
    if fault=='draft':
        p=load_blueprint_v2(rows[1]['model_blueprint_path']);p.resources[0].value['approval_status']='draft';save_blueprint_v2(p,rows[1]['model_blueprint_path'])
    with pytest.raises(ValueError):author_multi_yolo_observation_blueprint(rows,project_root=tmp_path)
    assert not list(tmp_path.glob('generated_blueprints/vision_model_deployment/multi_yolo.*.json'))


def test_duplicate_observer_and_stale_plan_fail_closed(tmp_path):
    path,_=authored(tmp_path)
    plan=inspect_multi_yolo_binding_plan(path)
    p=load_blueprint_v2(path);p.name+='changed';save_blueprint_v2(p,path)
    before=path.read_bytes()
    with pytest.raises(VisionModelBindingError,match='TARGET_CHANGED'):
        submit_multi_yolo_bindings(path,human_confirmed=True,expected_target_blueprint_sha256=plan['target_blueprint_sha256'])
    assert path.read_bytes()==before
    profile=next(r.value for r in p.resources if r.resource_type=='observer_profile')
    profile['observers'][1]['observer_id']=profile['observers'][0]['observer_id']
    save_blueprint_v2(p,path)
    with pytest.raises(ValueError):compile_saved_blueprint_product(path)


def test_partial_binding_is_diagnosable_and_retry_preserves_completed_models(tmp_path,monkeypatch):
    import automation_studio.vision_model_deployment_binding_product as module
    path,_=authored(tmp_path);original=module.submit_vision_model_bindings
    def fail(source,target,**kwargs):
        if kwargs['model_resource_id'].endswith('_1'):raise OSError('isolated slot failure')
        return original(source,target,**kwargs)
    monkeypatch.setattr(module,'submit_vision_model_bindings',fail)
    with pytest.raises(VisionModelBindingError,match='completed_models=1'):bind(path)
    assert inspect_multi_yolo_binding_plan(path)['exact_bound_count']==1
    with pytest.raises(ValueError):inspect_vision_model_admission_plan(path)
    monkeypatch.setattr(module,'submit_vision_model_bindings',original)
    assert bind(path)['tw6_readiness']['overall_status']==READY


def execute_stack(tmp_path,path,monkeypatch,*,fault=''):
    import automation_studio.approved_model_runtime_product as models
    from automation_studio.runtime_plan.run_control import create_run_control
    control=create_run_control(run_id='isolated-multi-yolo')
    class Session(_StackFakePersistentSession):
        instances=[]
        input_digests=[]
        def detect_rgb(self,payload,**kwargs):
            self.request_count+=1
            self.input_digests.append(sha256(payload).hexdigest())
            index=int(self.model_path.parent.parent.name.rsplit('_',1)[-1])
            if index==1 and fault=='exception':raise RuntimeError('isolated inference failed')
            if index==1 and fault=='timeout':raise TimeoutError('isolated model timeout')
            if index==1 and fault=='cancel':control.request_cancel('isolated cancellation')
            box=dict(x=20+index*80,y=60,width=15,height=30)
            return YOLOBackendResult(ok=True,detections=[dict(class_id=0,label='same_class_zero',confidence=.9,box=box)],
                backend_id='ultralytics',model_id=str(self.model_path),raw={'model_load_count':1,'process_start_count':1})
    monkeypatch.setattr(models,'PersistentUltralyticsYOLOSession',Session)
    window=_window(7001);windows=_MutableWindowService([window]);authority=_authority(tmp_path/'window_owner',windows,window)
    class Provider(_StaticProvider):
        captures=0
        def capture_frame(self,**kwargs):
            self.captures+=1
            return super().capture_frame(**kwargs)
    provider=Provider();provider.provider_id='wgc_window'
    with patch('automation_studio.capture_backend_product.create_explicit_wgc_provider',return_value=provider):
        run=run_saved_blueprint_product(path,services=RuntimeServiceBundle(capture_window_service=windows,
            window_target_lease_provider=authority.resolve_role_lease,window_target_lease_validator=authority.validate_runtime_lease),
            execution_settings={'dry_run':True,'real_input':False},run_timeout_ms=10000,max_steps=200,skip_wait=True,run_control=control)
    return run,Session.instances,provider


@pytest.mark.parametrize('count',[1,2,3])
@pytest.mark.parametrize('reverse',[False,True])
def test_shared_frame_formal_runner_independent_model_roles_and_cleanup(tmp_path,monkeypatch,count,reverse):
    path,_=authored(tmp_path,count,reverse);bind(path);submit_vision_model_admissions(path,human_confirmed=True)
    run,sessions,provider=execute_stack(tmp_path,path,monkeypatch)
    assert run.result.ok,run.result.error
    model=run.service_diagnostics['approved_model_runtime'];capture=run.service_diagnostics['capture_backend_product']
    if count>1:assert model['model_count']==model['session_count']==count
    else:assert len(sessions)==1
    assert model['inference_count']==count
    assert all(s.closed for s in sessions) and provider.closed
    assert provider.captures==1
    assert len({digest for s in sessions for digest in s.input_digests})==1
    scene=capture['perception']['last_scene_state'];ev=scene['perception']['resolved_evidence']
    provenance=[p for e in ev for p in e['source_provenance']]
    assert len({p['model_resource_id'] for p in provenance})==count
    assert {p['class_id'] for p in provenance}=={0}
    assert len({e['frame_id'] for e in ev})==1
    assert len(scene['entities'])==count
    assert {e['role'] for e in scene['entities']}==set((['target','player','entity'] if reverse else ['player','target','entity'])[:count])
    assert capture['perception']['active_lease_count']==0 and capture['closed']
    if count>=2:
        from automation_studio.navigation_scene_evidence import inspect_navigation_scene
        gate=inspect_navigation_scene(scene,now_ms=scene['observed_at_ms'])
        assert gate['ok'],gate['reason']


@pytest.mark.parametrize('fault',['exception','timeout','cancel'])
def test_one_model_inference_failure_never_becomes_current_success(tmp_path,monkeypatch,fault):
    path,_=authored(tmp_path);bind(path);submit_vision_model_admissions(path,human_confirmed=True)
    run,sessions,provider=execute_stack(tmp_path,path,monkeypatch,fault=fault)
    assert not run.result.ok
    if fault=='timeout':assert run.result.run_state!='timeout'
    assert all(s.closed for s in sessions) and provider.closed
    if fault!='cancel':
        diagnostic=str(run.result.data_outputs)
        assert 'model_resource:independent_1' in diagnostic
        assert load_blueprint_v2(path).meta['vision_model_deployment']['models'][1]['observer_ids'][0] in diagnostic


def test_reopen_reads_actual_scene_mapping_instead_of_stale_authoring_metadata(tmp_path):
    path,_=authored(tmp_path);p=load_blueprint_v2(path)
    profile=next(r.value for r in p.resources if r.resource_type=='observer_profile')
    profile['observers'][0]['output']['entity_role']='entity'
    save_blueprint_v2(p,path)
    config=inspect_multi_yolo_configuration(path)
    assert config['models'][0]['class_mappings'][0]['entity_role']=='entity'


def test_unready_model_identifies_slot_without_mutating_other_bindings(tmp_path):
    path,_=authored(tmp_path);bind(path)
    p=load_blueprint_v2(path)
    model=next(r for r in p.resources if r.resource_type=='model_resource' and r.value['model_resource_id'].endswith('_1'))
    artifact=path.parent/model.value['artifact_descriptor']['path'];artifact.write_bytes(b'isolated corrupted artifact')
    before=path.read_bytes()
    with pytest.raises(VisionModelBindingError,match='independent_1.*observers='):
        inspect_multi_yolo_binding_plan(path)
    readiness=inspect_model_binding_readiness(path)
    blocked=[r for r in readiness['bindings'] if r['status']!=READY]
    assert len(blocked)==1
    assert blocked[0]['observer_id']==p.meta['vision_model_deployment']['models'][1]['observer_ids'][0]
    assert path.read_bytes()==before


def test_ordinary_bound_blueprint_needs_no_wizard_metadata_or_binding_rewrite(tmp_path):
    path,_=authored(tmp_path,2);bind(path)
    p=load_blueprint_v2(path);p.meta.pop('vision_model_deployment');save_blueprint_v2(p,path)
    before=path.read_bytes()
    plan=inspect_multi_yolo_binding_plan(path)
    assert plan['exact_bound_count']==2 and plan['unbound_count']==0
    assert inspect_vision_model_admission_plan(path)['ready_unadmitted_count']==2
    assert submit_vision_model_admissions(path,human_confirmed=True)['final_plan']['admitted_count']==2
    assert path.read_bytes()==before


def test_two_models_with_multiple_classes_keep_per_model_slot_sets(tmp_path):
    rows=selections(tmp_path,2)
    path=Path(rows[0]['model_blueprint_path']);p=load_blueprint_v2(path)
    p.resources[0].value['artifact_descriptor']['class_map']['1']=1;save_blueprint_v2(p,path)
    job=path.parent.parent/'training_job.json'
    import json
    record=json.loads(job.read_text(encoding='utf-8'));record['class_names'].append('alternate')
    job.write_text(json.dumps(record),encoding='utf-8')
    rows[0]['class_mappings'].append(dict(class_id=1,class_name='alternate',entity_role='entity',entity_id='alternate'))
    target=Path(author_multi_yolo_observation_blueprint(rows,project_root=tmp_path)['blueprint_path'])
    result=bind(target)
    assert result['final_plan']['exact_bound_count']==3 and len(result['final_plan']['models'])==2
    assert submit_vision_model_admissions(target,human_confirmed=True)['final_plan']['admitted_count']==3
    reopened=inspect_multi_yolo_configuration(target)
    assert [len(r['class_mappings']) for r in reopened['models']]==[2,1]


def test_one_revoked_admission_blocks_model_materialization(tmp_path,monkeypatch):
    path,_=authored(tmp_path);bind(path);submit_vision_model_admissions(path,human_confirmed=True)
    c=inspect_runtime_model_admission_context(path);r=c['bindings'][1]
    submit_runtime_model_admission(path,action='revoke',observer_profile_id=r['observer_profile_id'],observer_id=r['observer_id'],
        expected_target_blueprint_sha256=c['target_blueprint_sha256'],expected_model_resource_id=r['model_resource_id'],
        expected_resource_revision=r['resource_revision'],expected_artifact_sha256=r['artifact_sha256'],expected_admission_revision=r['admission_revision'])
    from automation_studio.approved_model_runtime_product import ApprovedModelRuntimeError
    with pytest.raises(ApprovedModelRuntimeError,match='MODEL_RUNTIME_ADMISSION_REQUIRED'):
        execute_stack(tmp_path,path,monkeypatch)
    import automation_studio.approved_model_runtime_product as models
    assert not models.PersistentUltralyticsYOLOSession.instances
