"""Old adoption -> new roles, without changing a real Project or model environment."""
from dataclasses import replace
from pathlib import Path
import json,shutil,tempfile
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton,QDialog
from automation_studio.koyori_project_manifest import create_koyori_project_manifest
from automation_studio.koyori_project_asset_index import KoyoriProjectAssetIndexStore,KoyoriProjectStableIdentity
from automation_studio.koyori_project_context import KoyoriProjectContextStore,ROLE_TRAINING_DATASET
from automation_studio.koyori_project_asset_adoption import adopt_annotation_project,_adopt_entry,KoyoriProjectAssetAdoptionError
from automation_studio.koyori_project_video_resources import *
from automation_studio.training_dataset_project import AnnotationProjectStore
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_project_video_resources_qt import consent_and_click

REGRESSION_META={'tiers':('focused',),'area':'project_adoption_hint','serial':True,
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
def fixture(tmp_path,monkeypatch):
    for key in ('TEMP','TMP','TMPDIR'):monkeypatch.setenv(key,str(tmp_path/'os-temp'))
    root=tmp_path/'project';manifest=create_koyori_project_manifest(root,display_name='Isolated',project_id_factory=lambda:'kproj_'+'a'*32)
    index=KoyoriProjectAssetIndexStore(manifest);index.create();context=KoyoriProjectContextStore(manifest);context.create()
    source=root/'Assets/recording';library=tmp_path/'reviewed-library';output=tmp_path/'candidates';output.mkdir()
    AnnotationProjectStore(source).create(project_id='source',display_name='Recorded source',classes=['controlled_entity'])
    AnnotationProjectStore(library).create(project_id='library',display_name='Reviewed library',classes=['controlled_entity'])
    first=adopt_annotation_project(manifest.manifest_path,source)
    second=adopt_annotation_project(manifest.manifest_path,library,replace_selection=True)
    paths={ROLE_REPLAY_DATASET:source,ROLE_REVIEWED_ASSET_LIBRARY:library,
        ROLE_VIDEO_MASK_ENVIRONMENT:'',ROLE_VIDEO_CANDIDATE_ROOT:output}
    return manifest,context,index,paths,first,second

def save(f):
    manifest,context,index,paths,*_=f;c=context.load()
    return save_video_resources(manifest.manifest_path,paths,expected_project_id=c.project_id,
        expected_context_revision=c.context_revision,expected_index_revision=index.load().index.index_revision)

def test_old_adoption_same_dataset_two_roles_reuses_original_locator(fixture):
    m,c,i,paths,first,second=fixture;old=i.load().index
    library_entry=next(a for a in old.assets if a.asset_id==second.asset_id)
    assert library_entry.locator.repository_hint=='annotation_project_store'
    training=c.load().selections[ROLE_TRAINING_DATASET];source_bytes=(paths[ROLE_REPLAY_DATASET]/'annotation_project.json').read_bytes()
    saved=save(fixture);after=i.load().index
    assert saved.selections[ROLE_REVIEWED_ASSET_LIBRARY]==second.asset_id==training
    assert saved.selections[ROLE_REPLAY_DATASET]==first.asset_id
    assert ROLE_VIDEO_MASK_ENVIRONMENT not in saved.selections
    assert len(after.assets)==3 and next(a for a in after.assets if a.asset_id==second.asset_id)==library_entry
    assert saved.selections[ROLE_TRAINING_DATASET]==training and (paths[ROLE_REPLAY_DATASET]/'annotation_project.json').read_bytes()==source_bytes
    versions=(after.index_revision,saved.context_revision);save(fixture)
    assert (i.load().index.index_revision,c.load().context_revision)==versions

@pytest.mark.parametrize('conflict',['authority','fingerprint','identity','position'])
def test_hint_difference_cannot_hide_conflicting_source_or_position(fixture,tmp_path,conflict):
    m,c,i,paths,_first,second=fixture;entry=next(a for a in i.load().index.assets if a.asset_id==second.asset_id)
    candidate=replace(entry,locator=replace(entry.locator,repository_hint='another_product_entry'))
    if conflict=='authority':candidate=replace(candidate,authority='untrusted_source')
    if conflict=='fingerprint':candidate=replace(candidate,fingerprint={'sha256':'sha256:'+'f'*64})
    if conflict=='identity':candidate=replace(candidate,stable_identity=KoyoriProjectStableIdentity('annotation_project',{'project_id':'forged'}))
    if conflict=='position':
        copy=tmp_path/'same-id-other-location';shutil.copytree(paths[ROLE_REVIEWED_ASSET_LIBRARY],copy)
        candidate=replace(candidate,locator=replace(candidate.locator,location_hint=copy.as_posix()))
    before=(i.path.read_bytes(),c.path.read_bytes())
    with pytest.raises(KoyoriProjectAssetAdoptionError):
        _adopt_entry(m.manifest_path,role=ROLE_REVIEWED_ASSET_LIBRARY,entry=candidate,register_only=True)
    assert (i.path.read_bytes(),c.path.read_bytes())==before

def test_hint_only_result_reports_original_index_locator(fixture):
    m,c,i,_paths,_first,second=fixture;entry=next(a for a in i.load().index.assets if a.asset_id==second.asset_id)
    before=i.path.read_bytes();result=_adopt_entry(m.manifest_path,role=ROLE_REVIEWED_ASSET_LIBRARY,
        entry=replace(entry,locator=replace(entry.locator,repository_hint='new_ui')),register_only=True)
    assert result.locator==entry.locator.to_dict() and not result.asset_added and i.path.read_bytes()==before

def test_partial_registration_and_marker_retry_is_safe_and_idempotent(fixture,monkeypatch):
    import automation_studio.koyori_project_video_resources as vr
    m,c,i,paths,first,second=fixture
    index=i.load().index
    i.compare_and_swap_write(replace(index,index_revision=index.index_revision+1,
        assets=tuple(a for a in index.assets if a.asset_id!=first.asset_id)),expected_revision=index.index_revision)
    assert len(i.load().index.assets)==1
    before=c.path.read_bytes();real=vr._adopt_entry;calls=[]
    # One valid source registration, then the next registration fails, as in the real workflow.
    def fail_second(*a,**k):
        calls.append(k['role'])
        if len(calls)==2:raise KoyoriProjectAssetAdoptionError('isolated interrupted Save')
        return real(*a,**k)
    monkeypatch.setattr(vr,'_adopt_entry',fail_second)
    with pytest.raises(KoyoriProjectAssetAdoptionError,match='interrupted'):save(fixture)
    assert c.path.read_bytes()==before and len(i.load().index.assets)==2
    marker=paths[ROLE_VIDEO_CANDIDATE_ROOT]/ROOT_MARKER;marker_before=marker.read_bytes()
    monkeypatch.setattr(vr,'_adopt_entry',real);save(fixture)
    assert marker.read_bytes()==marker_before and len(i.load().index.assets)==3
    revision=i.load().index.index_revision;save(fixture);assert i.load().index.index_revision==revision

def test_project_identity_and_cas_fail_before_any_registration(fixture):
    m,c,i,paths,*_=fixture;before=(i.path.read_bytes(),c.path.read_bytes())
    with pytest.raises(ValueError,match='PROJECT_CHANGED'):
        save_video_resources(m.manifest_path,paths,expected_project_id='kproj_'+'b'*32,
            expected_context_revision=c.load().context_revision,expected_index_revision=i.load().index.index_revision)
    with pytest.raises(ValueError,match='CONFIGURATION_CHANGED'):
        save_video_resources(m.manifest_path,paths,expected_project_id=c.load().project_id,
            expected_context_revision=99,expected_index_revision=i.load().index.index_revision)
    assert (i.path.read_bytes(),c.path.read_bytes())==before

def test_real_qt_save_reopen_three_resolved_one_optional_unset(qapp,fixture):
    from automation_studio.ui_qt.mask_asset_review import VideoWorkflowResourcesDialog
    m,c,i,paths,first,second=fixture;form=VideoWorkflowResourcesDialog(m.manifest_path);form.show();qapp.processEvents()
    for role,path in paths.items():form.fields[role].setText(str(path))
    consent_and_click(form,form.findChild(QPushButton,'saveVideoProjectResources'))
    assert form.result()==QDialog.Accepted,form.status.text()
    reopened=VideoWorkflowResourcesDialog(m.manifest_path)
    assert 'UNSET' in reopened.labels[ROLE_VIDEO_MASK_ENVIRONMENT].text()
    for role in (ROLE_REPLAY_DATASET,ROLE_REVIEWED_ASSET_LIBRARY,ROLE_VIDEO_CANDIDATE_ROOT):
        assert 'RESOLVED' in reopened.labels[role].text()
    assert reopened.fields[ROLE_VIDEO_MASK_ENVIRONMENT].text()==''
    reopened.reject();form.close()
