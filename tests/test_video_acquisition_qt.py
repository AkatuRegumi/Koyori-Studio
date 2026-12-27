"""Normal Qt entrypoints with isolated encoded clips; no real model/input or user assets."""
import time
from pathlib import Path
import pytest
from PySide6.QtCore import Qt,QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QCheckBox,QDialogButtonBox,QFileDialog,QMessageBox,QPushButton
from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.reviewed_mask_assets import prepare_candidate_batches,review_batch_paths,load_mask_bundle
from automation_studio.ui_qt.mask_asset_review import VideoMaskAcquisitionDialog,MaskAssetReviewDialog,_VideoMaskProposalTask
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_reviewed_mask_assets import masks,qualify,moving_video
from tests.test_video_dataset_acquisition import offline_source

REGRESSION_META={"tiers":("focused",),"area":"video_dataset_acquisition","serial":True,
    "parallel_safe":False,"writes":("tmp_path",),"source_chain":True}


def wait_task(dialog,qapp):
    deadline=time.monotonic()+10
    while dialog.task and dialog.task.isRunning() and time.monotonic()<deadline:
        qapp.processEvents();time.sleep(.01)  # release the GIL for the Python QThread operation
    qapp.processEvents()
    assert dialog.task is None or not dialog.task.isRunning()


def test_actual_saved_candidates_click_thread_preview_reopen_and_cancel(qapp,tmp_path,monkeypatch):
    source,out=offline_source(tmp_path/'source')
    library_root=tmp_path/'library';AnnotationProjectStore(library_root).create(project_id='lib',display_name='Independent library',classes=['controlled_entity'])
    library=TrainingAssetLibraryStore(library_root);before=library.load().library_hash
    choices=iter([str(out),str(tmp_path)])
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *a,**k:next(choices))
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    dialog=VideoMaskAcquisitionDialog(library_store=library,source_root=source.root);dialog.show();qapp.processEvents()
    assert dialog.seed.count()==1 and dialog.first.value()==1 and dialog.last.value()==9
    QTest.mouseClick(dialog.saved_button,Qt.LeftButton);wait_task(dialog,qapp)
    assert dialog.index_path and dialog.review_button.isEnabled()
    bundle=load_mask_bundle(review_batch_paths(dialog.index_path)[0]);assert all(c['status']=='UNREVIEWED' for c in bundle.candidates)
    assert library.load().library_hash==before and not library.load().assets
    reopened=MaskAssetReviewDialog(library,dialog.index_path);reopened.show();qapp.processEvents()
    reopened.items.setCurrentRow(0);assert not reopened.preview.pixmap().isNull()
    reopened.close();dialog.close()
    cancelled=VideoMaskAcquisitionDialog(library_store=library,source_root=source.root)
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *a,**k:'')
    QTest.mouseClick(cancelled.saved_button,Qt.LeftButton)
    assert cancelled.task is None and cancelled.index_path is None
    cancelled.close();assert library.load().library_hash==before


def test_batch_switch_resets_range_selection_inspection_and_seen_frames(qapp,tmp_path):
    source,out=offline_source(tmp_path/'source',count=44)
    index=prepare_candidate_batches(out,tmp_path/'batch',maximum=44,minimum_gap=1,minimum_difference=0)
    library_root=tmp_path/'library';AnnotationProjectStore(library_root).create(project_id='lib',display_name='Library',classes=['controlled_entity'])
    dialog=MaskAssetReviewDialog(TrainingAssetLibraryStore(library_root),index);dialog.show();qapp.processEvents()
    dialog.items.setCurrentRow(0);dialog.inspected.setChecked(True)
    assert dialog._full_frames_viewed
    dialog.batch_combo.setCurrentIndex(1);qapp.processEvents()
    numbers=[c['frame_one_based'] for c in dialog.bundle.candidates]
    assert dialog.first.value()==min(numbers) and dialog.last.value()==max(numbers)
    assert not dialog.inspected.isChecked() and not dialog.selected_ids() and not dialog._full_frames_viewed
    dialog.close()


def test_actual_real_bbox_click_requires_whole_scene_confirmation_and_cancel_zero_writes(masks,qapp,tmp_path,monkeypatch):
    path,library,payload,session=masks;ids=[payload['candidates'][0]['candidate_id']];qualify(path,library,ids)
    destination=tmp_path/'real';destination.mkdir();messages=[]
    monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:messages.append(a[-1]))
    monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:None)
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *a,**k:str(destination))
    dialog=MaskAssetReviewDialog(library,path);dialog.show();qapp.processEvents();dialog.items.setCurrentRow(0)
    # Select an unseen second candidate: opening a thumbnail is not a blanket review.
    dialog.items.item(1).setSelected(True)
    QTest.mouseClick(dialog.real_frames_button,Qt.LeftButton);assert messages and not list(destination.iterdir())
    dialog.items.clearSelection();dialog.items.setCurrentRow(0);dialog.items.item(0).setSelected(True)
    def cancel():
        modal=QApplication.activeModalWidget();assert modal is not None;modal.reject()
    QTimer.singleShot(0,cancel);QTest.mouseClick(dialog.real_frames_button,Qt.LeftButton)
    assert not list(destination.iterdir())
    def confirm():
        modal=QApplication.activeModalWidget();assert modal is not None
        checkbox=modal.findChild(QCheckBox,'realFrameFullSceneReviewed')
        button=modal.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
        assert not button.isEnabled();QTest.mouseClick(checkbox,Qt.LeftButton);assert button.isEnabled()
        QTest.mouseClick(button,Qt.LeftButton)
    QTimer.singleShot(0,confirm);QTest.mouseClick(dialog.real_frames_button,Qt.LeftButton)
    project=AnnotationProjectStore(destination).load();assert len(project.frames)==len(project.annotations)==1
    assert project.annotations[0].review_status=='confirmed' and not library.load().assets
    dialog.close()


def test_acquisition_cancel_waits_for_worker_release(qapp):
    def operation(cancelled):
        while not cancelled():time.sleep(.01)
        raise InterruptedError('VIDEO_MASK_RUN_CANCELLED')
    dialog=VideoMaskAcquisitionDialog();dialog.show()
    dialog.task=_VideoMaskProposalTask(operation,dialog);dialog.task.failed.connect(dialog.failed)
    dialog.task.finished.connect(dialog._task_finished);dialog.task.start()
    dialog.reject();assert dialog._closing
    wait_task(dialog,qapp);assert 'CANCELLED' in dialog.status.text()
    dialog.close()


def test_normal_asset_importer_and_replay_buttons_share_acquisition(qapp,tmp_path,monkeypatch):
    from automation_studio.ui_qt.asset_importer import AssetImporterWindow
    from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
    source,out=offline_source(tmp_path/'source');root=tmp_path/'library'
    AnnotationProjectStore(root).create(project_id='lib',display_name='Independent library',classes=['controlled_entity'])
    seen=[]
    def preview(dialog):seen.append((dialog.source_root,dialog.library_store));return 0
    monkeypatch.setattr(VideoMaskAcquisitionDialog,'exec',preview)
    window=AssetImporterWindow(root);window.show();qapp.processEvents()
    QTest.mouseClick(window.findChild(QPushButton,'acquireVideoMaskCandidates'),Qt.LeftButton)
    assert seen[-1][1].project_root==root
    widget=ProjectReplayReviewWidget(lambda:None);widget.set_active(True);widget.open_saved_sequence(source.root,video_assets_id(source))
    widget.show();qapp.processEvents()
    QTest.mouseClick(widget.findChild(QPushButton,'replayVideoMaskAcquisition'),Qt.LeftButton)
    assert seen[-1][0]==source.root and seen[-1][1] is None
    widget.close();window.close()


def test_failed_source_change_retires_seed_and_old_review_context(qapp,tmp_path,monkeypatch):
    source,_=offline_source(tmp_path/'source')
    dialog=VideoMaskAcquisitionDialog(source_root=source.root);assert dialog.seed.count()==1
    dialog.index_path=tmp_path/'old';dialog.review_button.setEnabled(True)
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *a,**k:str(tmp_path/'missing'))
    dialog.choose_source()
    assert dialog.source_root is None and not dialog.seed.count() and dialog.index_path is None
    assert not dialog.run_button.isEnabled() and not dialog.review_button.isEnabled()
    assert 'FileNotFoundError' in dialog.status.text();dialog.close()


def video_assets_id(store):
    from automation_studio.gameplay_video import video_assets
    return video_assets(store.load())[0]['sequence_id']
