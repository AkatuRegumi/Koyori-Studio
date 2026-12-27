"""Real Qt resource selection and saved offline candidates; no inference/input."""
import shutil,time,tempfile
from pathlib import Path
import pytest
from PySide6.QtCore import QTimer,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QFileDialog,QDialogButtonBox,QMessageBox,QPushButton,QDialog
from automation_studio.ui_qt.mask_asset_review import VideoWorkflowResourcesDialog,VideoMaskAcquisitionDialog,MaskAssetReviewDialog
from automation_studio.koyori_project_video_resources import *
from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
from automation_studio.reviewed_mask_assets import load_mask_bundle,review_batch_paths
from tests.test_project_video_resources import resources,project_at,save
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_video_dataset_acquisition import offline_source
from tests.test_video_acquisition_qt import wait_task

REGRESSION_META={'tiers':('focused',),'area':'project_video_resources_qt','serial':True,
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


def pick(form,role,path,*,cancel=False):
    errors=[]
    def respond():
        d=QApplication.activeModalWidget()
        try:
            assert isinstance(d,QFileDialog) and d.objectName()=='videoResourcePicker_'+role
            assert d.testOption(QFileDialog.DontUseNativeDialog)
            if cancel:d.reject();return
            p=Path(path);d.setDirectory(str(p.parent if p.is_file() else p))
            if p.is_file():d.selectFile(str(p))
            QTest.mouseClick(d.findChild(QDialogButtonBox).button(QDialogButtonBox.Open),Qt.LeftButton)
        except Exception as exc:
            errors.append(exc)
            if d:d.reject()
    QTimer.singleShot(0,respond)
    QTest.mouseClick(form.findChild(QPushButton,'videoResourceBrowse_'+role),Qt.LeftButton)
    assert not errors,errors

def consent_and_click(widget,button,*,yes=True):
    errors=[]
    def respond():
        d=QApplication.activeModalWidget()
        try:
            assert isinstance(d,QMessageBox)
            QTest.mouseClick(d.button(QMessageBox.Yes if yes else QMessageBox.No),Qt.LeftButton)
        except Exception as exc:
            errors.append(exc)
            if d:d.reject()
    QTimer.singleShot(0,respond);QTest.mouseClick(button,Qt.LeftButton);assert not errors,errors

@pytest.mark.parametrize('identity',['3','4'])
def test_actual_qt_configure_once_reopen_and_cancel_no_writes(qapp,tmp_path,resources,identity):
    p=project_at(tmp_path/'project',identity);s=load_project_context_store(p)
    original=(s.path.read_bytes(),s.asset_index_store.path.read_bytes())
    form=VideoWorkflowResourcesDialog(p);form.show();qapp.processEvents()
    for role,path in resources.items():pick(form,role,path)
    assert not s.load().selections
    previous=form.fields[ROLE_REPLAY_DATASET].text();pick(form,ROLE_REPLAY_DATASET,resources[ROLE_REPLAY_DATASET],cancel=True)
    assert form.fields[ROLE_REPLAY_DATASET].text()==previous
    consent_and_click(form,form.findChild(QPushButton,'saveVideoProjectResources'),yes=False)
    assert (s.path.read_bytes(),s.asset_index_store.path.read_bytes())==original
    assert not (resources[ROLE_VIDEO_CANDIDATE_ROOT]/ROOT_MARKER).exists()
    consent_and_click(form,form.findChild(QPushButton,'saveVideoProjectResources'))
    assert form.result()==QDialog.Accepted and len(s.load().selections)==4
    reopened=VideoWorkflowResourcesDialog(p)
    assert all(reopened.fields[r].text()==str(v) for r,v in resources.items())
    reopened.reject();form.close()

def test_invalid_library_directory_and_project_switch_fail_closed(qapp,tmp_path,resources,monkeypatch):
    a=project_at(tmp_path/'a','1');b=project_at(tmp_path/'b','2');current=[a]
    form=VideoWorkflowResourcesDialog(lambda:current[0]);form.show()
    for r,p in resources.items():form.fields[r].setText(str(p))
    form.fields[ROLE_REVIEWED_ASSET_LIBRARY].setText(str(resources[ROLE_VIDEO_CANDIDATE_ROOT]))
    consent_and_click(form,form.findChild(QPushButton,'saveVideoProjectResources'))
    assert 'annotation_project.json' in form.status.text() and not load_project_context_store(a).load().selections
    current[0]=b
    form.save();assert 'Project 已切换' in form.status.text()
    assert not load_project_context_store(b).load().selections
    form.close()

def test_relink_selected_location_keeps_resource_identity_without_second_prompt(qapp, tmp_path, resources, monkeypatch):
    from automation_studio.training_dataset_project import AnnotationProjectStore

    manifest = project_at(tmp_path / "project")
    save(manifest, resources)
    source = resources[ROLE_REPLAY_DATASET]
    original = AnnotationProjectStore(source).path.read_bytes()
    moved = source.rename(tmp_path / "moved-source")
    form = VideoWorkflowResourcesDialog(manifest)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytest.fail("Relink prompted again"))
    try:
        form.fields[ROLE_REPLAY_DATASET].setText(str(moved))
        form.relink(ROLE_REPLAY_DATASET)
        assert resolve_video_resource(manifest, ROLE_REPLAY_DATASET).path == moved
        assert AnnotationProjectStore(moved).path.read_bytes() == original
    finally:
        form.close()


def test_configured_saved_capture_review_and_history_need_no_output_or_library_picker(qapp,tmp_path,resources,monkeypatch):
    source,offline=offline_source(tmp_path/'recording');p=project_at(tmp_path/'project')
    paths={**resources,ROLE_REPLAY_DATASET:source.root,ROLE_VIDEO_MASK_ENVIRONMENT:''};save(p,paths)
    store=TrainingAssetLibraryStore(resources[ROLE_REVIEWED_ASSET_LIBRARY]);before=store.load().library_hash
    chosen=[]
    def locate(*args,**kwargs):chosen.append(args[1]);return str(offline)
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',locate)
    dialog=VideoMaskAcquisitionDialog(source_root=source.root,project_manifest=p);dialog.show();qapp.processEvents()
    assert dialog.source_root==source.root and dialog.library_store.project_root==store.project_root
    consent_and_click(dialog,dialog.saved_button);wait_task(dialog,qapp)
    assert len(chosen)==1 and '离线结果' in chosen[0]
    assert dialog.index_path and dialog.index_path.is_relative_to(resources[ROLE_VIDEO_CANDIDATE_ROOT])
    index=dialog.index_path
    assert all(c['status']=='UNREVIEWED' for c in load_mask_bundle(review_batch_paths(index)[0]).candidates)
    opened=[]
    monkeypatch.setattr(MaskAssetReviewDialog,'exec',lambda self:opened.append((self.store.project_root,self.bundle.directory)) or 0)
    # Existing Review owner receives the selected Project library; it does not import anything.
    QTest.mouseClick(dialog.review_button,Qt.LeftButton)
    assert opened and opened[-1][0]==store.project_root and len(chosen)==1,dialog.status.text()
    dialog.close();reopened=VideoMaskAcquisitionDialog(project_manifest=p)
    assert reopened.source_root==source.root and reopened.history.count()==2
    reopened.history.activated.emit(1)
    assert len(opened)==2 and len(chosen)==1 and store.load().library_hash==before
    other=project_at(tmp_path/'other','2');different={**paths,ROLE_VIDEO_CANDIDATE_ROOT:tmp_path/'other-data'}
    different[ROLE_VIDEO_CANDIDATE_ROOT].mkdir();save(other,different)
    shutil.copytree(index.parent, different[ROLE_VIDEO_CANDIDATE_ROOT]/index.parent.name)
    assert candidate_history(other,source.root)==[]
    reopened.close()

def test_replay_and_asset_importer_carry_project_context_and_reopen_recording(qapp,tmp_path,resources,monkeypatch):
    from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
    from automation_studio.ui_qt.asset_importer import AssetImporterWindow
    source,_=offline_source(tmp_path/'recording');p=project_at(tmp_path/'project')
    save(p,{**resources,ROLE_REPLAY_DATASET:source.root,ROLE_VIDEO_MASK_ENVIRONMENT:''})
    seen=[]
    monkeypatch.setattr(VideoMaskAcquisitionDialog,'exec',lambda self:seen.append((self.source_root,self.library_store.project_root,self.manifest())) or 0)
    replay=ProjectReplayReviewWidget(lambda:p);replay.set_active(True);replay.show();qapp.processEvents()
    assert replay.session.store.root==source.root
    assert 'Project 录像 Dataset' in replay.source_label.text()
    QTest.mouseClick(replay.mask_candidates_button,Qt.LeftButton)
    assert seen[-1]==(source.root,resources[ROLE_REVIEWED_ASSET_LIBRARY],p)
    replay.close();window=AssetImporterWindow(resources[ROLE_REPLAY_DATASET],koyori_project_manifest_path=p)
    window.show();QTest.mouseClick(window.findChild(QPushButton,'acquireVideoMaskCandidates'),Qt.LeftButton)
    assert seen[-1]==(source.root,resources[ROLE_REVIEWED_ASSET_LIBRARY],p)
    window.close()

def test_acquisition_project_switch_stops_even_advanced_override(qapp,tmp_path,resources):
    source,_=offline_source(tmp_path/'recording');a=project_at(tmp_path/'a','1');b=project_at(tmp_path/'b','2')
    save(a,{**resources,ROLE_REPLAY_DATASET:source.root,ROLE_VIDEO_MASK_ENVIRONMENT:''});current=[a]
    dialog=VideoMaskAcquisitionDialog(project_manifest=lambda:current[0]);dialog.show();qapp.processEvents()
    dialog.advanced.setChecked(True);current[0]=b
    QTest.mouseClick(dialog.run_button,Qt.LeftButton)
    assert dialog.task is None and 'Project 已切换' in dialog.status.text()
    assert not load_project_context_store(b).load().selections
    dialog.close()

def test_advanced_library_override_is_explicit_temporary_and_cancel_keeps_selection(qapp,tmp_path,resources,monkeypatch):
    from automation_studio.training_dataset_project import AnnotationProjectStore
    source,_=offline_source(tmp_path/'recording');p=project_at(tmp_path/'project')
    save(p,{**resources,ROLE_REPLAY_DATASET:source.root,ROLE_VIDEO_MASK_ENVIRONMENT:''})
    context=load_project_context_store(p);before=context.path.read_bytes()
    other=tmp_path/'temporary-library';AnnotationProjectStore(other).create(project_id='other',display_name='Other library',classes=['controlled_entity'])
    dialog=VideoMaskAcquisitionDialog(project_manifest=p);dialog.show();qapp.processEvents()
    assert not dialog.library_override_button.isEnabled()
    dialog.advanced.setChecked(True);monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *a,**k:str(other))
    QTest.mouseClick(dialog.library_override_button,Qt.LeftButton)
    assert dialog.library_store.project_root==other and context.path.read_bytes()==before
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *a,**k:'')
    QTest.mouseClick(dialog.library_override_button,Qt.LeftButton);assert dialog.library_store.project_root==other
    dialog.advanced.setChecked(False);assert dialog.require_resources()
    assert dialog.library_store.project_root==resources[ROLE_REVIEWED_ASSET_LIBRARY] and context.path.read_bytes()==before
    dialog.close()
