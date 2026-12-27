"""Synthetic 1356-frame regression; test boxes never represent recovered user labels."""
import time,sys,traceback
from pathlib import Path
import numpy as np
import pytest
from automation_studio.authoritative_video_recording import CompressedVideoWriter,VideoRecordingOptions
from automation_studio.training_dataset_project import AnnotationProjectStore,BoundingBox
from automation_studio.gameplay_strategy_teaching import teaching_records
from automation_studio.gameplay_strategy_teaching import make_teaching_record,sequence_frames
from automation_studio.gameplay_video import video_assets
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from automation_studio.gameplay_video import VideoDecoder
from PySide6.QtWidgets import QMessageBox,QDialog,QVBoxLayout
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.test_gtw1_gameplay_replay_timeline import qapp

REGRESSION_META={'tiers':('focused',),'area':'teaching_draft_preservation','serial':True,
    'parallel_safe':False,'writes':('tmp_path',),'source_chain':True}


@pytest.fixture(autouse=True)
def isolated_explicit_discard(monkeypatch):
    # Cleanup is deliberate user-equivalent discard of test drafts, never real data.
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)


def wait_frame(panel,qapp,timeout=6):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        qapp.processEvents();time.sleep(.003)
        if panel.session is not None and panel._displayed_frame_id==panel.session.current_frame_id:return
    assert panel.session is not None and panel._displayed_frame_id==panel.session.current_frame_id, panel.empty_label.text()


@pytest.fixture
def recorded(tmp_path):
    scratch=tmp_path/'encoding';scratch.mkdir();sid='video.'+'e'*32
    writer=CompressedVideoWriter(scratch,sequence_id=sid,width=96,height=80,
        source={'authority_epoch':1,'window_target':{'lease_id':'fixture-only','profile_id':'fixture'}},
        options=VideoRecordingOptions(duration_s=600,prefer_nvenc=False,min_free_bytes=0,segment_s=1))
    for i in range(1356):
        pixels=np.full((80,96,3),24,np.uint8);x=12+i%40;pixels[20:48,x:x+18]=(210,125,65)
        writer.write(pixels.tobytes(),700+i*.04,'fixture.'+str(i),i+1)
    media,index,asset=writer.finalize();store=AnnotationProjectStore(tmp_path/'dataset')
    store.import_video_recording(media,index,asset,new_project={'project_id':'isolated.1356','display_name':'Synthetic loss regression','classes':[]})
    return store,sid


def open_panel(recorded,qapp):
    store,sid=recorded;panel=ProjectReplayReviewWidget(lambda:None);panel.resize(1200,850);panel.show()
    panel.set_active(True);panel.open_saved_sequence(store.root,sid);wait_frame(panel,qapp)
    panel.teaching_button.setChecked(True);panel._render_current();wait_frame(panel,qapp)
    panel.session.configure_video_cache(0)  # deterministic cold-frame path, independent of RAM/codec speed
    editor=panel.teaching_editor;editor.spatial_role.setCurrentIndex(editor.spatial_role.findData('player'))
    if not teaching_records(panel.session.project):
        editor.description.setPlainText('Isolated synthetic draft');editor.end_frame.setValue(1356)
    return panel,editor


def add_33(panel,editor,qapp):
    for i in range(33):
        position=i*40;panel.timeline_slider.setValue(position);wait_frame(panel,qapp)
        editor.box_drawn(BoundingBox(12+position%40,20,18,28));wait_frame(panel,qapp)
        assert len(editor._spatial)==i+1,(i,editor.status.text())
    return editor._spatial


def test_33_manual_keys_seek_first_rapid_navigation_save_and_reopen(recorded,qapp,monkeypatch):
    panel,editor=open_panel(recorded,qapp);retired=[];retire=editor.retire
    def trace_retire(*a,**k):
        retired.append((len(editor._spatial),str(sys.exc_info()[1]),traceback.format_exc()[-1500:]));return retire(*a,**k)
    monkeypatch.setattr(editor,'retire',trace_retire)
    try:
        keys=add_33(panel,editor,qapp);assert not teaching_records(panel.session.project)
        panel.timeline_slider.setValue(0);wait_frame(panel,qapp)
        assert editor._spatial==keys,retired
        for position in (900,12,1340,70,0):panel.timeline_slider.setValue(position)
        wait_frame(panel,qapp);assert editor._spatial==keys,retired
        editor.save_button.click();wait_frame(panel,qapp)
        assert len(teaching_records(panel.session.project)[0].spatial_keyframes)==33,editor.status.text()
    finally:panel.close()
    reopened,other=open_panel(recorded,qapp)
    try:
        assert other.records_list.count()==1
        other.records_list.setCurrentRow(0)
        assert len(other._spatial)==33
    finally:reopened.close()


@pytest.mark.parametrize('stage',['decode','projection'])
def test_one_navigation_failure_keeps_33_unsaved_keys_and_recovers_same_source(recorded,qapp,monkeypatch,stage):
    panel,editor=open_panel(recorded,qapp)
    try:
        keys=add_33(panel,editor,qapp);description=editor.description.toPlainText();failed=[]
        if stage=='decode':
            original=VideoDecoder.decode_rgb
            def fail_once(decoder,index,**kwargs):
                if index==0 and not failed:failed.append(True);raise OSError('isolated transient decode failure')
                return original(decoder,index,**kwargs)
            monkeypatch.setattr(VideoDecoder,'decode_rgb',fail_once)
        else:
            original=editor.timeline.set_records
            def fail_once(*a,**k):
                if a[2]==0 and not failed:failed.append(True);raise RuntimeError('isolated projection failure')
                return original(*a,**k)
            monkeypatch.setattr(editor.timeline,'set_records',fail_once)
        panel.timeline_slider.setValue(0)
        deadline=time.monotonic()+6
        while not failed and time.monotonic()<deadline:qapp.processEvents();time.sleep(.004)
        qapp.processEvents()
        assert failed
        assert editor._spatial==keys and editor.description.toPlainText()==description
        assert ('OSError' if stage=='decode' else 'RuntimeError') in editor._suspend_reason
        assert '33' in editor.persistence_label.text() and '未保存' in editor.persistence_label.text()
        panel.refresh_source(force=True);wait_frame(panel,qapp)
        assert editor._spatial==keys
        editor.save_button.click();wait_frame(panel,qapp)
        assert len(teaching_records(panel.session.project)[0].spatial_keyframes)==33
    finally:panel.close()


def other_source(recorded,tmp_path):
    source,sid=recorded;p=source.load();asset=video_assets(p)[0]
    store=AnnotationProjectStore(tmp_path/'other-source')
    store.import_video_recording(source.root/asset['media_path'],source.root/asset['index_path'],asset,
        new_project={'project_id':'different.source','display_name':'Another isolated scope','classes':[]})
    return store


def test_explicit_source_switch_cancel_keeps_exact_draft_and_confirm_discards(recorded,qapp,monkeypatch,tmp_path):
    panel,editor=open_panel(recorded,qapp);second=other_source(recorded,tmp_path)
    try:
        keys=add_33(panel,editor,qapp);old_source=panel._source_key
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.No)
        assert panel.open_saved_sequence(second.root,recorded[1]) is False
        assert panel._source_key==old_source and editor._spatial==keys
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
        panel.open_saved_sequence(second.root,recorded[1]);wait_frame(panel,qapp)
        assert panel.session.project.project_id=='different.source' and not editor._spatial
        assert not teaching_records(recorded[0].load())
    finally:monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes);panel.close()


def test_external_identity_change_suspends_without_rebinding_and_same_source_restores(recorded,qapp,tmp_path):
    panel,editor=open_panel(recorded,qapp);second=other_source(recorded,tmp_path)
    try:
        keys=add_33(panel,editor,qapp);context=editor._context;base=editor._base
        # Product context changes externally: no permission to retain old overlays or silently discard edits.
        panel._standalone_dataset=second.root;panel._standalone_dataset_id='';panel.refresh_source(force=True);wait_frame(panel,qapp)
        assert editor._spatial==keys and editor._context==context and editor._base==base
        assert editor._suspended and not editor.save_button.isEnabled() and panel.canvas._on_box_drawn is None
        editor._new_record(ask=False);assert editor._spatial==keys
        panel._standalone_dataset=recorded[0].root;panel._standalone_dataset_id='';panel.refresh_source(force=True);wait_frame(panel,qapp)
        assert editor._spatial==keys and editor._context==context and not editor._suspended
        assert editor.save_button.isEnabled()
    finally:panel.close()


def test_concurrent_revision_never_rebases_draft_or_writes_until_explicit_reload(recorded,qapp,monkeypatch):
    store,sid=recorded;panel,editor=open_panel(recorded,qapp)
    try:
        keys=add_33(panel,editor,qapp);base=editor._base;p=store.load();frames=sequence_frames(p,sid)
        record=make_teaching_record(p,sequence_id=sid,start_frame_id=frames[0].frame_id,end_frame_id=frames[-1].frame_id,
            kind='observation',description='Another editor committed this record')
        store.save_gameplay_teaching(record,expected_revision=p.revision,expected_project_hash=p.project_hash)
        before=store.path.read_bytes();panel.refresh_source(force=True);wait_frame(panel,qapp)
        assert editor._spatial==keys and editor._base==base and not editor.save_button.isEnabled()
        editor.save_button.click();assert store.path.read_bytes()==before
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.No)
        editor.reload_button.click();assert editor._spatial==keys
        editor.new_button.click();assert editor._spatial==keys
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
        editor.reload_button.click();wait_frame(panel,qapp)
        assert not editor._spatial and not editor._dirty and store.path.read_bytes()==before
    finally:monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes);panel.close()


def test_invalid_media_preserves_draft_and_closed_window_requires_discard(recorded,qapp,monkeypatch):
    store,sid=recorded;panel,editor=open_panel(recorded,qapp);asset=video_assets(store.load())[0]
    media=store.root/asset['media_path'];missing=media.with_suffix('.missing-test')
    try:
        keys=add_33(panel,editor,qapp);before=store.path.read_bytes()
        # Retire decoder reads first, avoiding an OS file-sharing test in place of source validation.
        panel._decode_worker.cancel_pending();panel.session.close();media.rename(missing)
        panel.refresh_source(force=True)
        assert editor._spatial==keys and editor._suspended and panel.session is None
        assert not editor.save_button.isEnabled() and store.path.read_bytes()==before
        missing.rename(media);panel.refresh_source(force=True);wait_frame(panel,qapp)
        assert editor._spatial==keys and not editor._suspended
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.No)
        assert panel.close() is False and panel.isVisible() and editor._spatial==keys
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
        assert panel.close() is True and not editor._spatial
    finally:
        if missing.exists():missing.rename(media)
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes);panel.close()


def test_cancel_exit_escape_and_clear_all_never_implicitly_discards(recorded,qapp,monkeypatch):
    panel,editor=open_panel(recorded,qapp);parent=QDialog();QVBoxLayout(parent).addWidget(panel);parent.show()
    # Reparenting into the ordinary modal Workbench installs the window close/ESC guard.
    editor.hide();editor.show();qapp.processEvents()
    try:
        keys=add_33(panel,editor,qapp);questions=[]
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:questions.append(a[2]) or QMessageBox.No)
        QTest.keyClick(parent,Qt.Key_Escape);qapp.processEvents()
        assert parent.isVisible() and editor._spatial==keys and '33' in questions[-1]
        assert panel.set_active(False) is False and panel._active
        editor.clear_region.click();assert editor._spatial==keys
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
        editor.clear_region.click();assert not editor._spatial and editor._dirty
        assert not teaching_records(recorded[0].load())
    finally:
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes);parent.close();panel.close()


def test_save_source_fence_handles_same_dataset_id_at_different_locator(recorded,qapp,tmp_path):
    # Same source bytes/hash in another directory still require explicit context handling.
    import shutil
    panel,editor=open_panel(recorded,qapp)
    try:
        keys=add_33(panel,editor,qapp);copy=tmp_path/'same-identity-copy';shutil.copytree(recorded[0].root,copy)
        before=(recorded[0].path.read_bytes(),(copy/'annotation_project.json').read_bytes())
        panel._standalone_dataset=copy;panel._standalone_dataset_id=''
        editor.save_button.click();qapp.processEvents()
        assert editor._spatial==keys and editor._suspended and not editor.save_button.isEnabled()
        assert before==(recorded[0].path.read_bytes(),(copy/'annotation_project.json').read_bytes())
    finally:panel.close()
