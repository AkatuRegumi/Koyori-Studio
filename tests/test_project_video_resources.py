"""Project-only references; isolated resources, no real SAM2 or GPU inference."""
import hashlib,json,shutil,venv,tempfile
from pathlib import Path
import pytest
from automation_studio.koyori_project_manifest import create_koyori_project_manifest
from automation_studio.koyori_project_asset_index import KoyoriProjectAssetIndexStore
from automation_studio.koyori_project_context import KoyoriProjectContextStore,KoyoriProjectContext,ROLE_TRAINING_DATASET
from automation_studio.koyori_project_video_resources import *
from automation_studio.gameplay_spatial_teaching import CONFIG,inspect_sam2_environment
from automation_studio.training_dataset_project import AnnotationProjectStore

REGRESSION_META={'tiers':('focused',),'area':'project_video_resources','serial':True,
    'parallel_safe':False,'writes':('tmp_path',),'source_chain':True}
# Product paths under Windows %LOCALAPPDATA%/Temp are intentionally rejected.
# Use a genuinely non-OS-temp, pytest-owned workspace for persisted-resource
# acceptance, while retaining normal pytest lifecycle cleanup and isolation.
@pytest.fixture(name="tmp_path")
def _persistent_video_resource_workspace():
    root = Path(__file__).resolve().parents[1] / "runs" / "pytest_video_resource_workspaces"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="video_resources_", dir=root) as directory:
        yield Path(directory)


@pytest.fixture
def resources(tmp_path,monkeypatch):
    # Simulate persistent data beside a distinct OS temporary area.
    for name in ('TEMP','TMP','TMPDIR'):monkeypatch.setenv(name,str(tmp_path/'os-temp'))
    env=tmp_path/'environment';venv.EnvBuilder(with_pip=False).create(env)
    import sysconfig
    package=env/('Lib/site-packages' if __import__('os').name=='nt' else 'lib/python3.11/site-packages')/'sam2'
    package.mkdir(parents=True,exist_ok=True)
    (package/'__init__.py').write_text("raise RuntimeError('preflight must not import SAM2')",'utf-8')
    (package/CONFIG).parent.mkdir(parents=True);(package/CONFIG).write_bytes(b'isolated config')
    (package/'sam2_video_predictor.py').write_bytes(b'# isolated fixture; no model')
    checkpoint=tmp_path/'weights.pt';checkpoint.write_bytes(b'isolated fixture weights')
    h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    descriptor=tmp_path/'assets.json'
    descriptor.write_text(json.dumps({'python':str(env/('Scripts/python.exe' if __import__('os').name=='nt' else 'bin/python')),
        'checkpoint':str(checkpoint),'checkpoint_sha256':h(checkpoint),'config':CONFIG,
        'config_sha256':h(package/CONFIG),'predictor_sha256':h(package/'sam2_video_predictor.py'),'official_commit':'f'*40}),'utf-8')
    source=tmp_path/'source';library=tmp_path/'library';output=tmp_path/'output';output.mkdir()
    AnnotationProjectStore(source).create(project_id='source',display_name='Source',classes=['controlled_entity'])
    AnnotationProjectStore(library).create(project_id='library',display_name='Reviewed assets',classes=['controlled_entity'])
    return {ROLE_REPLAY_DATASET:source,ROLE_REVIEWED_ASSET_LIBRARY:library,
        ROLE_VIDEO_MASK_ENVIRONMENT:descriptor,ROLE_VIDEO_CANDIDATE_ROOT:output}

def project_at(root,identity='1'):
    d=create_koyori_project_manifest(root,display_name='Isolated Project',project_id_factory=lambda:'kproj_'+identity*32)
    KoyoriProjectAssetIndexStore(d).create();KoyoriProjectContextStore(d).create()
    return d.manifest_path

def save(manifest,paths):
    s=load_project_context_store(manifest);c=s.load()
    return save_video_resources(manifest,paths,expected_project_id=c.project_id,
        expected_context_revision=c.context_revision,expected_index_revision=s.asset_index_store.load().index.index_revision)

def test_persist_reopen_identity_and_old_serialization_unchanged(tmp_path,resources):
    p=project_at(tmp_path/'project');store=load_project_context_store(p)
    before=store.load().to_dict();assert KoyoriProjectContext.from_dict(before).to_dict()==before
    old=store.path.read_bytes();assert not store.load().selections
    save(p,resources);c=store.load();assert c.context_revision==1
    assert ROLE_TRAINING_DATASET not in c.selections
    for r,path in resources.items():assert resolve_video_resource(p,r).path==path
    assert len(store.asset_index_store.load().index.assets)==4
    revision=c.context_revision;save(p,resources);assert store.load().context_revision==revision
    # Clearing the new optional fields from a constructed snapshot preserves old wire shape.
    assert set(c.to_dict())==set(before)

def test_actual_python_probe_no_model_import_and_drift(tmp_path,resources):
    descriptor=resources[ROLE_VIDEO_MASK_ENVIRONMENT]
    info=inspect_sam2_environment(descriptor);assert info['package_sha256'] and info['python_sha256']
    data=json.loads(descriptor.read_text('utf-8'));weights=Path(data['checkpoint']);weights.write_bytes(b'corrupt')
    with pytest.raises(ValueError,match='CHECKPOINT_IDENTITY'):inspect_sam2_environment(descriptor)

def test_temporary_dependency_rejected_even_descriptor_is_persistent(tmp_path,resources,monkeypatch):
    descriptor=resources[ROLE_VIDEO_MASK_ENVIRONMENT];data=json.loads(descriptor.read_text('utf-8'))
    monkeypatch.setenv('TMP',str(Path(data['python']).parents[1]))
    with pytest.raises(ValueError,match='TEMPORARY_DEPENDENCY'):inspect_sam2_environment(descriptor)

def test_persistent_python_cannot_hide_temporary_package_and_missing_path(resources,tmp_path):
    descriptor=resources[ROLE_VIDEO_MASK_ENVIRONMENT]
    info=inspect_sam2_environment(descriptor);package=Path(info['package'])
    temporary=tmp_path/'os-temp/vendor';temporary.mkdir(parents=True)
    package.rename(temporary/'sam2');(package.parent/'vendor.pth').write_text(str(temporary),'utf-8')
    with pytest.raises(ValueError,match='TEMPORARY_DEPENDENCY'):inspect_sam2_environment(descriptor)

def test_marker_publication_failure_does_not_save_partial_context(tmp_path,resources,monkeypatch):
    import automation_studio.koyori_project_video_resources as vr
    p=project_at(tmp_path/'project');store=load_project_context_store(p);before=store.path.read_bytes()
    monkeypatch.setattr(vr.os,'link',lambda *a:(_ for _ in ()).throw(OSError('isolated filesystem failure')))
    with pytest.raises(OSError,match='filesystem'):save(p,resources)
    assert store.path.read_bytes()==before and not list(resources[ROLE_VIDEO_CANDIDATE_ROOT].iterdir())

def test_environment_dependency_drift_and_missing_media_do_not_fall_back(tmp_path,resources):
    p=project_at(tmp_path/'project');save(p,resources)
    info=inspect_sam2_environment(resources[ROLE_VIDEO_MASK_ENVIRONMENT])
    code=Path(info['package'])/'sam2_video_predictor.py';code.write_text('# changed implementation','utf-8')
    assert resolve_video_resource(p,ROLE_VIDEO_MASK_ENVIRONMENT).status=='BLOCKED'
    source=resources[ROLE_REPLAY_DATASET];(source/'annotation_project.json').rename(source/'missing.json')
    from automation_studio.replay_review_workbench import resolve_replay_dataset_from_koyori_project
    with pytest.raises(Exception):resolve_replay_dataset_from_koyori_project(p)

def test_wrong_folder_and_cas_reject_without_selection_change(tmp_path,resources):
    p=project_at(tmp_path/'project');s=load_project_context_store(p);before=s.path.read_bytes()
    wrong=dict(resources);wrong[ROLE_REVIEWED_ASSET_LIBRARY]=resources[ROLE_VIDEO_CANDIDATE_ROOT]
    with pytest.raises(ValueError,match='素材库'):save(p,wrong)
    assert s.path.read_bytes()==before
    with pytest.raises(ValueError,match='CONFIGURATION_CHANGED'):
        save_video_resources(p,resources,expected_project_id=s.load().project_id,expected_context_revision=99,expected_index_revision=0)
    assert s.path.read_bytes()==before and not (resources[ROLE_VIDEO_CANDIDATE_ROOT]/ROOT_MARKER).exists()

def test_two_projects_never_share_defaults_or_output_ownership(tmp_path,resources):
    a=project_at(tmp_path/'a','1');b=project_at(tmp_path/'b','2');save(a,resources)
    assert all(x.status=='UNSET' for x in resource_form_paths(b).values())
    with pytest.raises(ValueError,match='PROJECT_IDENTITY'):save(b,resources)
    assert not load_project_context_store(b).load().selections
    other=dict(resources);other[ROLE_VIDEO_CANDIDATE_ROOT]=tmp_path/'other-output';other[ROLE_VIDEO_CANDIDATE_ROOT].mkdir()
    save(b,other)
    assert resolve_video_resource(a,ROLE_VIDEO_CANDIDATE_ROOT).path!=resolve_video_resource(b,ROLE_VIDEO_CANDIDATE_ROOT).path

def test_external_relink_uses_same_identity_and_wrong_candidate_rejected(tmp_path,resources):
    from automation_studio.koyori_project_recovery import commit_project_asset_relink
    p=project_at(tmp_path/'project');save(p,resources)
    old=resources[ROLE_REPLAY_DATASET];moved=tmp_path/'moved-source';old.rename(moved)
    assert resolve_video_resource(p,ROLE_REPLAY_DATASET).status=='BLOCKED'
    wrong=relink_video_resource(p,ROLE_REPLAY_DATASET,resources[ROLE_REVIEWED_ASSET_LIBRARY]);assert not wrong.can_commit
    preview=relink_video_resource(p,ROLE_REPLAY_DATASET,moved);assert preview.can_commit
    commit_project_asset_relink(p,ROLE_REPLAY_DATASET,moved,confirmed_preview=preview)
    assert resolve_video_resource(p,ROLE_REPLAY_DATASET).path==moved

def test_project_move_internal_resources_resolve_without_path_rewrite(tmp_path,resources):
    root=tmp_path/'project';p=project_at(root)
    source=root/'source';library=root/'library';output=root/'data';output.mkdir()
    shutil.copytree(resources[ROLE_REPLAY_DATASET],source);shutil.copytree(resources[ROLE_REVIEWED_ASSET_LIBRARY],library)
    paths={**resources,ROLE_REPLAY_DATASET:source,ROLE_REVIEWED_ASSET_LIBRARY:library,ROLE_VIDEO_CANDIDATE_ROOT:output}
    save(p,paths);moved=tmp_path/'relocated';root.rename(moved)
    for role,folder in ((ROLE_REPLAY_DATASET,'source'),(ROLE_REVIEWED_ASSET_LIBRARY,'library'),(ROLE_VIDEO_CANDIDATE_ROOT,'data')):
        assert resolve_video_resource(moved/p.name,role).path==moved/folder

def test_relocated_source_keeps_original_bundle_review_identity_and_strict_proof(tmp_path,resources):
    from tests.test_video_dataset_acquisition import offline_source
    from automation_studio.reviewed_mask_assets import prepare_candidate_batches,review_batch_paths,load_mask_bundle
    from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
    from automation_studio.koyori_project_recovery import commit_project_asset_relink
    source,offline=offline_source(tmp_path/'recording');p=project_at(tmp_path/'project')
    save(p,{**resources,ROLE_REPLAY_DATASET:source.root,ROLE_VIDEO_MASK_ENVIRONMENT:''})
    index=prepare_candidate_batches(offline,tmp_path/'initial-candidates',maximum=2,minimum_difference=0)
    batch=review_batch_paths(index)[0];original=batch.read_bytes();bundle=load_mask_bundle(batch)
    moved=tmp_path/'moved-recording';source.root.rename(moved)
    preview=relink_video_resource(p,ROLE_REPLAY_DATASET,moved)
    commit_project_asset_relink(p,ROLE_REPLAY_DATASET,moved,confirmed_preview=preview)
    rebound=resolve_video_resource(p,ROLE_REPLAY_DATASET).path
    assert rebound==moved
    with pytest.raises(Exception):load_mask_bundle(batch)
    with pytest.raises(Exception):load_mask_bundle(batch,source_root=resources[ROLE_REVIEWED_ASSET_LIBRARY])
    restored=load_mask_bundle(batch,source_root=rebound)
    assert restored.payload['bundle_hash']==bundle.payload['bundle_hash'] and batch.read_bytes()==original
    library=TrainingAssetLibraryStore(resources[ROLE_REVIEWED_ASSET_LIBRARY]);ids=[restored.candidates[0]['candidate_id']]
    with pytest.raises(Exception,match='INSPECTION_REQUIRED'):
        library.review_mask_candidates(batch,ids,decision='QUALIFIED',visibility='COMPLETE',class_name='controlled_entity',source_root=rebound)
    library.review_mask_candidates(batch,ids,decision='QUALIFIED',visibility='COMPLETE',class_name='controlled_entity',inspected=True,source_root=rebound)
    result=library.import_reviewed_masks(batch,ids,source_root=rebound)
    assert len(result.imported_assets)==1 and batch.read_bytes()==original
    # Reuse the original offline reports after Relink without editing their locator.
    report_before=(offline/'window.json').read_bytes()
    again=prepare_candidate_batches(offline,tmp_path/'post-relink',maximum=2,source_root=rebound)
    assert again.is_file() and (offline/'window.json').read_bytes()==report_before
