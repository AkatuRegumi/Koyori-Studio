"""Actual Qt signals, source-coordinate drag and durable Store edits.

Offline deterministic recordings do not claim real Windows gameplay teaching
acceptance or verified skill learning.
"""
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QGraphicsRectItem, QMessageBox, QTabWidget, QPushButton

from automation_studio.gameplay_strategy_teaching import sequence_frames, teaching_records
from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import _panel, _pixels, _recorded_project, qapp
from tests.test_gtw11_windows_live_target_recovery import resident_live

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_teaching", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _begin(panel, qapp, sequence):
    panel.resize(1100, 800); panel.show(); qapp.processEvents()
    panel.sequence_combo.setCurrentIndex(sequence)
    panel.teaching_button.click(); qapp.processEvents()
    assert panel.teaching_editor.isEnabled() and panel.canvas._on_box_drawn is not None
    return panel.teaching_editor


def _draw(panel, qapp, start=(7, 8), end=(29, 31)):
    qapp.processEvents()
    first, last = panel.canvas.mapFromScene(*start), panel.canvas.mapFromScene(*end)
    QTest.mousePress(panel.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, first)
    QTest.mouseMove(panel.canvas.viewport(), last)
    QTest.mouseRelease(panel.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, last)
    assert panel.teaching_editor._region is not None
    box = panel.teaching_editor._region
    restored_first = panel.canvas.mapFromScene(box.x, box.y)
    restored_last = panel.canvas.mapFromScene(box.x + box.width, box.y + box.height)
    # Qt pointer positions are integer viewport pixels; verify the source box
    # maps back to those exact visible endpoints, with one-pixel rounding.
    assert abs(restored_first.x() - first.x()) <= 1 and abs(restored_first.y() - first.y()) <= 1
    assert abs(restored_last.x() - last.x()) <= 1 and abs(restored_last.y() - last.y()) <= 1
    return panel.teaching_editor._region


def _marker(panel, record):
    view = panel.teaching_editor.timeline
    return next(item for item in view.scene().items() if isinstance(item, QGraphicsRectItem)
        and item.data(0) == record.record_id)


@pytest.mark.parametrize("sequence", [1, 2])
def test_three_track_teaching_drag_save_marker_edit_reopen_delete(qapp, tmp_path, monkeypatch, sequence):
    f = _recorded_project(tmp_path)
    before_assets = (f["index"].path.read_bytes(), f["context"].path.read_bytes())
    panel = _panel(f)
    seq = panel.session.capture_sequences()[sequence - 1]
    original_annotations = panel.session.project.annotations
    try:
        editor = _begin(panel, qapp, sequence)
        editor.kind.setCurrentIndex(editor.kind.findData("observation"))
        editor.description.setPlainText("发现攻击前的视觉线索")
        box = _draw(panel, qapp)
        precision = 2 / panel.canvas.transform().m11()  # two endpoint quantizations in source units
        assert box.x == pytest.approx(7, abs=precision) and box.y == pytest.approx(8, abs=precision)
        assert box.width == pytest.approx(22, abs=precision) and box.height == pytest.approx(23, abs=precision)
        # Moving to the interval end does not propagate the anchor's box as a track.
        editor.end_frame.setValue(seq.frame_count)
        panel.timeline_slider.setValue(seq.frame_count - 1)
        editor.save_button.click()
        assert "教学已保存" in editor.status.text()
        first = teaching_records(panel.session.project)[0]
        assert first.region == box and first.region_frame_id == first.start_frame_id
        assert not any(str(item.data(0)).startswith("teaching:") for item in panel.canvas.scene().items())
        marker = _marker(panel, first)
        position = editor.timeline.mapFromScene(marker.rect().center())
        QTest.mouseClick(editor.timeline.viewport(), Qt.LeftButton, Qt.NoModifier, position)
        assert panel.timeline_slider.value() == 0 and editor._record.record_id == first.record_id
        assert any(str(item.data(0)).startswith("teaching:") for item in panel.canvas.scene().items())
        for kind, text in (("danger_action", "提前避开危险"), ("result_verification", "落地并且未受到伤害")):
            editor.new_button.click()
            editor.kind.setCurrentIndex(editor.kind.findData(kind))
            editor.start_frame.setValue(2 if kind == "danger_action" else seq.frame_count)
            editor.end_frame.setValue(seq.frame_count)
            editor.description.setPlainText(text)
            if kind == "danger_action": editor.suggestion.setText("合适时机跳跃")
            else:
                editor.success_note.setText("落地且没有受到伤害才算成功")
                editor.review_status.setCurrentIndex(editor.review_status.findData("human_reviewed"))
            editor.save_button.click()
            assert "教学已保存" in editor.status.text()
        assert len(teaching_records(panel.session.project)) == 3 and editor.records_list.count() == 3
        assert panel.session.project.annotations == original_annotations
        assert {r.kind for r in teaching_records(panel.session.project)} == {"observation", "danger_action", "result_verification"}
        final = teaching_records(panel.session.project)[-1]
        assert final.start_frame_id == final.end_frame_id and final.review_status == "human_reviewed"
        editor.description.setPlainText("补充结果判定说明")
        assert editor.review_status.currentData() == "draft"  # content changes revoke prior review
        editor.save_button.click()
        assert teaching_records(panel.session.project)[-1].revision == 2
        before = panel.session.store.path.read_bytes()
        editor.save_button.click()
        assert panel.session.store.path.read_bytes() == before
        region_before_resize = teaching_records(panel.session.project)[0].region
        panel.resize(1500, 700); qapp.processEvents()
        assert teaching_records(panel.session.project)[0].region == region_before_resize
        assert before_assets == (f["index"].path.read_bytes(), f["context"].path.read_bytes())
    finally: panel.close()
    reopened = _panel(f)
    try:
        editor = _begin(reopened, qapp, sequence)
        assert editor.records_list.count() == 3
        item = editor.records_list.item(0)
        QTest.mouseClick(editor.records_list.viewport(), Qt.LeftButton, Qt.NoModifier,
            editor.records_list.visualItemRect(item).center())
        assert editor._record.record_id == first.record_id and editor._region == first.region
        assert reopened.session.current_frame_id == first.start_frame_id
        assert _marker(reopened, first).data(0) == first.record_id
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
        editor.delete_button.click()
        assert "已删除" in editor.status.text()
        assert len(teaching_records(reopened.session.project)) == 2
        assert reopened.session.project.annotations == original_annotations
    finally: reopened.close()


def test_recording_switch_and_all_frames_retire_draft_and_old_marker_context(qapp, tmp_path, monkeypatch):
    panel = _panel(_recorded_project(tmp_path))
    try:
        editor = _begin(panel, qapp, 1)
        editor.description.setPlainText("仅属于第一段")
        editor.save_button.click()
        old_marker = editor.records_list.item(0).data(Qt.UserRole)
        editor.new_button.click(); editor.description.setPlainText("未保存的第一段")
        _draw(panel, qapp)
        before = panel.session.store.path.read_bytes()
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.No)
        panel.sequence_combo.setCurrentIndex(2)
        assert editor.description.toPlainText()=='未保存的第一段' and editor._region is not None
        assert panel.sequence_combo.currentIndex()==1
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
        panel.sequence_combo.setCurrentIndex(2)
        assert editor.description.toPlainText() == "" and editor._region is None
        assert not editor.save_button.isEnabled() and editor.records_list.count() == 0
        editor._select_record(*old_marker)
        assert editor._record is None and panel.timeline_slider.value() == 0
        panel.sequence_combo.setCurrentIndex(0)
        assert not editor.isEnabled() and panel.canvas._on_box_drawn is None
        assert not editor.timeline.scene().items()
        assert panel.session.store.path.read_bytes() == before
    finally: panel.close()


def test_external_revision_does_not_silently_rebase_unsaved_form(qapp, tmp_path, monkeypatch):
    f = _recorded_project(tmp_path)
    panel = _panel(f)
    try:
        editor = _begin(panel, qapp, 1)
        editor.description.setPlainText("尚未保存的说明")
        base = editor._base
        f["store"].add_hard_sample(frame_id=panel.session.current_frame_id, reason="independent review")
        before = f["store"].path.read_bytes()
        panel.refresh_source()
        assert editor._base == base and editor.description.toPlainText() == "尚未保存的说明"
        assert not editor.save_button.isEnabled() and "其他编辑器" in editor.status.text()
        editor.save_button.click(); assert f["store"].path.read_bytes() == before
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.No)
        editor.reload_button.click(); assert editor.description.toPlainText() == "尚未保存的说明"
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
        editor.reload_button.click(); assert editor.description.toPlainText() == ""
        editor.description.setPlainText("基于新修订的说明"); editor.save_button.click()
        assert teaching_records(panel.session.project)[0].description == "基于新修订的说明"
    finally: panel.close()


def test_keyboard_selection_and_declined_discard_keep_exact_edit_subject(qapp, tmp_path, monkeypatch):
    panel = _panel(_recorded_project(tmp_path))
    try:
        editor = _begin(panel, qapp, 1)
        for description in ("第一条教学", "第二条教学"):
            editor.new_button.click(); editor.description.setPlainText(description); editor.save_button.click()
        assert editor.records_list.currentRow() == 1 and editor._record.description == "第二条教学"
        QTest.keyClick(editor.records_list, Qt.Key_Up)
        assert editor.records_list.currentRow() == 0 and editor._record.description == "第一条教学"
        editor.description.setPlainText("尚未保存的第一条修改")
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.No)
        QTest.keyClick(editor.records_list, Qt.Key_Down)
        assert editor.records_list.currentRow() == 0 and editor._record.description == "第一条教学"
        assert editor.description.toPlainText() == "尚未保存的第一条修改"
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
        QTest.keyClick(editor.records_list, Qt.Key_Down)
        assert editor.records_list.currentRow() == 1 and editor._record.description == "第二条教学"
    finally: panel.close()


def test_invalid_teaching_can_be_explicitly_deleted_without_repairing_recording(qapp, tmp_path, monkeypatch):
    from dataclasses import replace
    panel = _panel(_recorded_project(tmp_path))
    try:
        editor = _begin(panel, qapp, 1)
        editor.description.setPlainText("原始录像上的教学"); editor.save_button.click()
        original = panel.session.project
        frames = list(original.frames)
        extras = dict(frames[0].extras)
        extras["capture_sequence"] = {**extras["capture_sequence"], "timestamp": "independently changed evidence"}
        frames[0] = replace(frames[0], extras=extras)
        panel.session.store._atomic_write_unlocked(replace(original, frames=tuple(frames)).with_commit_hash())
        panel.refresh_source(force=True)
        editor.records_list.setCurrentRow(0)
        assert editor._invalid and not editor.save_button.isEnabled() and editor.delete_button.isEnabled()
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
        editor.delete_button.click()
        assert teaching_records(panel.session.project) == ()
        assert panel.session.project.frames == tuple(frames)  # deleting never repairs or rewrites evidence
        assert "已删除" in editor.status.text()
    finally: panel.close()


def test_project_switch_before_save_never_writes_previous_or_new_dataset(qapp, tmp_path, monkeypatch):
    # Close now asks before discarding the intentionally retained dirty draft.
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    first = _recorded_project(tmp_path / "first")
    second = _recorded_project(tmp_path / "second")
    manifest = [first["manifest"].manifest_path]
    panel = ProjectReplayReviewWidget(lambda: manifest[0]); panel.set_active(True)
    try:
        editor = _begin(panel, qapp, 1)
        editor.description.setPlainText("当前录像的未保存说明")
        before = (first["store"].path.read_bytes(), second["store"].path.read_bytes())
        manifest[0] = second["manifest"].manifest_path
        # No timer refresh: the Save action itself must revalidate Project/source.
        editor.save_button.click()
        assert before == (first["store"].path.read_bytes(), second["store"].path.read_bytes())
        assert editor._record is None and editor._region is None
        assert editor.description.toPlainText() == '当前录像的未保存说明' and '未保存' in editor.status.text()
        assert editor._suspended and not editor.save_button.isEnabled()
    finally: panel.close()


@pytest.mark.parametrize("fault", ["missing_frame", "corrupt_frame", "recording_provenance"])
def test_invalid_evidence_clears_or_blocks_old_teaching_overlay(qapp, tmp_path, fault):
    from dataclasses import replace
    panel = _panel(_recorded_project(tmp_path))
    try:
        editor = _begin(panel, qapp, 1)
        editor.description.setPlainText("已有教学"); _draw(panel, qapp); editor.save_button.click()
        project = panel.session.project
        if fault == "recording_provenance":
            frames = list(project.frames)
            extras = dict(frames[0].extras)
            extras["capture_sequence"] = {**extras["capture_sequence"], "timestamp": "changed acquisition"}
            frames[0] = replace(frames[0], extras=extras)
            panel.session.store._atomic_write_unlocked(replace(project, frames=tuple(frames)).with_commit_hash())
        else:
            path = Path(panel.session.current_view().image_path)
            path.unlink() if fault == "missing_frame" else path.write_bytes(b"bad image")
        panel.refresh_source(force=True)
        assert editor._region is None and not editor.save_button.isEnabled()
        if panel.session is None:
            assert not editor.timeline.scene().items()
        else:
            assert not editor._valid
        assert not any(str(item.data(0)).startswith("teaching:") for item in panel.canvas.scene().items())
        if panel.session is not None:
            assert "来源已失效" in editor.records_list.item(0).text()
            assert editor.description.toPlainText() == ""
        else: assert panel.canvas._pixmap_item is None
    finally: panel.close()


def test_projectless_folder_open_and_disk_failure_preserve_draft_until_real_commit(qapp, tmp_path, monkeypatch):
    f = _recorded_project(tmp_path)
    panel = ProjectReplayReviewWidget(lambda: None)
    from tests.test_replay_explicit_recording_source import _choose
    panel.set_active(True); _choose(panel, f["store"].root, monkeypatch)
    try:
        editor = _begin(panel, qapp, 2)
        assert str(f["store"].path) in editor.location_label.text()
        editor.description.setPlainText("显式打开录像后的人工教学")
        store = panel.session.store
        original = store._atomic_write_unlocked
        def fail(_project): raise OSError("recorded disk failure")
        monkeypatch.setattr(store, "_atomic_write_unlocked", fail)
        before = store.path.read_bytes()
        editor.save_button.click()
        assert "教学未保存" in editor.status.text() and "disk failure" in editor.status.text()
        assert editor.description.toPlainText() == "显式打开录像后的人工教学"
        assert store.path.read_bytes() == before and teaching_records(store.load()) == ()
        monkeypatch.setattr(store, "_atomic_write_unlocked", original)
        editor.save_button.click()
        assert "教学已保存" in editor.status.text() and len(teaching_records(store.load())) == 1
        panel.set_active(False)
        assert editor._region is None and editor.records_list.count() == 0 and not editor.timeline.scene().items()
        assert panel.canvas._pixmap_item is None
    finally: panel.close()


def test_gameplay_uses_existing_right_property_pane_and_has_no_input_effect(resident_live, qapp, tmp_path, monkeypatch):
    f = resident_live
    recorded = _recorded_project(tmp_path / "recorded")
    dialog = open_gameplay_trial_workbench(None, f.controller)
    panel = dialog.findChild(ProjectReplayReviewWidget)
    try:
        from PySide6.QtWidgets import QComboBox
        dialog.findChild(QComboBox, "gameplayViewMode").setCurrentIndex(1)
        from automation_studio.replay_review_workbench import ReplayReviewSession
        session = ReplayReviewSession(recorded["store"].root)
        panel.open_saved_sequence(recorded["store"].root, session.capture_sequences()[0].sequence_id)
        panel.teaching_button.click(); qapp.processEvents()
        tabs = next(t for t in dialog.findChildren(QTabWidget) if t.indexOf(panel.teaching_dock) >= 0)
        assert tabs.tabText(tabs.currentIndex()) == "攻略教学" and panel._teaching_docked
        assert panel.canvas_splitter.count() == 1  # inspector did not squeeze in another pane
        panel.teaching_editor.description.setPlainText("当前录像的危险线索")
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
        mode = dialog.findChild(QComboBox, "gameplayViewMode")
        mode.setCurrentIndex(mode.findData("LIVE"))
        assert mode.currentData() == "REPLAY" and panel.session is not None
        assert panel.teaching_editor.description.toPlainText() == "当前录像的危险线索"
        assert tabs.isTabVisible(tabs.indexOf(panel.teaching_dock))
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        panel.teaching_editor.save_button.click()
        assert "教学已保存" in panel.teaching_editor.status.text()
        dialog.findChild(QComboBox, "gameplayViewMode").setCurrentIndex(0)
        assert not tabs.isTabVisible(tabs.indexOf(panel.teaching_dock))
        assert panel.session is None and not panel.teaching_editor.timeline.scene().items()
        assert f.host.health().active_run_id == "" and f.windows.foreground_calls == 0
    finally: dialog.close(); qapp.processEvents()
