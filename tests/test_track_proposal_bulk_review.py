from __future__ import annotations
from dataclasses import replace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from automation_studio.track_assisted_annotation import TrackAssistedAnnotationSession, TrackAssistedAnnotationError, TrackerParameters
from automation_studio.training_dataset_project import BoundingBox
from test_layer5d_track_assisted_annotation import _project


def _batch(tmp_path):
    root, seed = _project(tmp_path, count=13)
    session = TrackAssistedAnnotationSession(root)
    batch = session.generate_forward(seed, parameters=TrackerParameters(max_frames=12))
    assert len(batch.proposals) == 12
    # Both categories are genuine reviewable proposal states; never annotation truth.
    mixed = tuple(replace(p, recommendation="needs_review" if i % 2 else "suggested")
                  for i, p in enumerate(batch.proposals))
    batch = session._save_batch(replace(batch, proposals=mixed, batch_hash=""))
    return root, seed, session, batch


def test_bulk_review_is_atomic_durable_and_only_commit_promotes_truth(tmp_path, monkeypatch):
    root, _, session, batch = _batch(tmp_path)
    source = session.store.path.read_bytes()
    ids = [p.proposal_id for p in batch.proposals]
    saves = []
    original = session.proposal_store.save
    monkeypatch.setattr(session.proposal_store, "save", lambda value: (saves.append(value), original(value))[1])
    reviewed = session.set_decisions(ids, "accepted", expected_batch_id=batch.batch_id, expected_batch_hash=batch.batch_hash)
    assert len(saves) == 1 and len(session.accepted()) == 12
    assert session.store.path.read_bytes() == source
    assert session.set_decisions(ids, "accepted") is reviewed and len(saves) == 1
    restored = TrackAssistedAnnotationSession(root)
    assert len(restored.accepted()) == 12
    restored.set_decisions(ids[:4], "rejected")
    assert len(restored.accepted()) == 8
    project = restored.commit_track()
    assert len(project.annotations) == 9  # one manual seed plus eight explicit accepts
    assert len(project.tracks) == 1
    assert restored.active_batch is None


@pytest.mark.parametrize("failure", ["unknown", "empty", "batch", "hash", "revision", "project", "concurrent", "save"])
def test_review_validation_and_failed_save_never_partially_mutate(tmp_path, monkeypatch, failure):
    root, seed, session, batch = _batch(tmp_path)
    ids = [p.proposal_id for p in batch.proposals[:4]]
    kwargs = {}
    if failure == "unknown": ids.append("not-in-this-batch")
    elif failure == "empty": ids = []
    elif failure == "batch": kwargs["expected_batch_id"] = "other-batch"
    elif failure == "hash": kwargs["expected_batch_hash"] = "stale-hash"
    elif failure == "revision":
        session.store.add_annotation(frame_id=batch.proposals[0].frame_id, class_id=0,
                                     bbox=BoundingBox(2, 2, 10, 10), source="manual_keyframe", review_status="confirmed",
                                     expected_revision=batch.project_revision)
    elif failure == "project":
        session.active_batch = replace(batch, project_id="another-project", batch_hash="").with_hash()
    elif failure == "concurrent":
        other = TrackAssistedAnnotationSession(root)
        other.set_decisions(ids[1:], "rejected")
    elif failure == "save":
        def fail(*args): raise OSError("isolated disk failure")
        monkeypatch.setattr("automation_studio.track_assisted_annotation.os.replace", fail)
    original = session.active_batch
    path = session.proposal_store.path_for(batch.batch_id)
    proposal_bytes, source_bytes = path.read_bytes(), session.store.path.read_bytes()
    with pytest.raises((TrackAssistedAnnotationError, OSError)):
        session.set_decisions(ids, "accepted", **kwargs)
    assert session.active_batch == original
    assert path.read_bytes() == proposal_bytes
    assert session.store.path.read_bytes() == source_bytes


def test_bulk_and_single_review_have_identical_official_results(tmp_path):
    root, _, session, batch = _batch(tmp_path)
    ids = [p.proposal_id for p in batch.proposals]
    result = session.set_decisions(ids, "accepted")
    session.set_decisions(ids, "pending")
    for pid in ids:
        single = session.set_decision(pid, "accepted")
    assert single == result
    session.set_decisions(ids, "pending")
    high = session.accept_suggested()
    assert sum(p.decision == "accepted" for p in high.proposals) == 6
    assert all(p.decision == "pending" for p in high.proposals if p.recommendation == "needs_review")


def test_empty_batch_review_refuses_without_write(tmp_path):
    root, _, session, batch = _batch(tmp_path)
    session._save_batch(replace(batch, proposals=(), batch_hash=""))
    before = session.proposal_store.path_for(batch.batch_id).read_bytes()
    with pytest.raises(TrackAssistedAnnotationError, match="NOT_FOUND"):
        session.set_decisions(["missing"], "accepted")
    assert session.proposal_store.path_for(batch.batch_id).read_bytes() == before


@pytest.fixture
def review_window(tmp_path, monkeypatch):
    from automation_studio.ui_qt.track_assisted_annotation import TrackAssistedAnnotationWindow
    app = QApplication.instance() or QApplication([])
    root, _, _, batch = _batch(tmp_path)
    window = TrackAssistedAnnotationWindow(root)
    window._test_errors = []
    monkeypatch.setattr(window, "_show_error", lambda *a: window._test_errors.append(a))
    window.resize(1200, 800)
    window.show()
    app.processEvents()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.Yes)
    yield app, window, batch
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _click(window, row, modifier=Qt.NoModifier):
    widget = window.proposal_list
    widget.scrollToItem(widget.item(row))
    QTest.mouseClick(widget.viewport(), Qt.LeftButton, modifier,
                     widget.visualItemRect(widget.item(row)).center())
    QApplication.processEvents()


def test_qt_ctrl_shift_all_counts_correction_and_commit(review_window):
    app, window, batch = review_window
    widget = window.proposal_list
    _click(window, 0)
    assert len(widget.selectedItems()) == 1
    _click(window, 2, Qt.ControlModifier)
    assert len(widget.selectedItems()) == 2
    _click(window, 2, Qt.ControlModifier)
    assert len(widget.selectedItems()) == 1
    _click(window, 0)
    _click(window, 3, Qt.ShiftModifier)
    assert len(widget.selectedItems()) == 4
    selected = window._selected_proposal_ids()
    window._correct_selected_proposal_bbox()
    window._box_drawn(BoundingBox(50, 40, 35, 25))
    assert window._selected_proposal_ids() == selected
    preview = window._selected_proposal_id
    assert next(p for p in window.tracker_session.active_batch.proposals if p.proposal_id == preview).bbox == BoundingBox(50, 40, 35, 25)
    widget.setFocus()
    QTest.keyClick(widget, Qt.Key_A, Qt.ControlModifier)
    assert len(widget.selectedItems()) == 12
    assert "已选择 12" in window.tracker_summary.text()
    QTest.mouseClick(window.accept_selected_button, Qt.LeftButton)
    assert not window._test_errors, window._test_errors
    assert len(window.tracker_session.accepted()) == 12
    assert len(widget.selectedItems()) == 12
    assert len(window.tracker_session.store.load().annotations) == 1
    _click(window, 0)
    for row in (3, 7, 11): _click(window, row, Qt.ControlModifier)
    assert len(widget.selectedItems()) == 4
    assert window._selected_proposal_id == batch.proposals[11].proposal_id
    QTest.mouseClick(window.reject_selected_button, Qt.LeftButton)
    assert len(window.tracker_session.accepted()) == 8
    assert "已拒绝 4" in window.tracker_summary.text()
    window._refresh_all()
    assert len(widget.selectedItems()) == 4
    window._commit_track()
    assert widget.count() == 0
    assert len(window.tracker_session.store.load().annotations) == 9
    assert "总数 0" in window.tracker_summary.text()


def test_qt_review_cancel_no_selection_and_batch_identity(review_window, monkeypatch):
    app, window, batch = review_window
    widget = window.proposal_list
    path = window.tracker_session.proposal_store.path_for(batch.batch_id)
    before = path.read_bytes()
    widget.clearSelection()
    window._accept_selected_proposal()
    assert path.read_bytes() == before
    widget.setFocus()
    QTest.keyClick(widget, Qt.Key_A, Qt.ControlModifier)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.No)
    window._accept_selected_proposal()
    assert path.read_bytes() == before
    errors = []
    monkeypatch.setattr(window, "_show_error", lambda *a: errors.append(a))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.Yes)
    other = TrackAssistedAnnotationSession(window.tracker_session.store.root)
    other.set_decision(batch.proposals[0].proposal_id, "rejected")
    window._accept_selected_proposal()
    assert errors and "REVISION_CONFLICT" in str(errors)
    assert len(window.tracker_session.accepted()) == 0
    # A different batch must clear every old selection and preview identity.
    replacement = replace(batch, batch_id="batch.isolated.replacement", batch_hash="").with_hash()
    window.tracker_session.active_batch = replacement
    window._refresh_all()
    assert widget.selectedItems() == []
    assert window._selected_proposal_id == ""



def test_simultaneous_reviewers_cannot_overwrite_each_other(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    root, _, first, batch = _batch(tmp_path)
    second = TrackAssistedAnnotationSession(root)
    before = first.store.path.read_bytes()
    barrier = Barrier(2)
    def review(session, ids, decision):
        barrier.wait(timeout=5)
        try:
            return session.set_decisions(ids, decision)
        except TrackAssistedAnnotationError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(review, first, [p.proposal_id for p in batch.proposals[:4]], "accepted"),
                   pool.submit(review, second, [p.proposal_id for p in batch.proposals[-4:]], "rejected")]
        results = [f.result(timeout=10) for f in futures]
    assert results.count("TRACK_PROPOSAL_BATCH_REVISION_CONFLICT") == 1
    saved = first.proposal_store.load(batch.batch_id)
    assert sum(p.decision != "pending" for p in saved.proposals) == 4
    assert first.store.path.read_bytes() == before


def test_confirmation_cannot_retarget_to_replacement_batch(review_window, monkeypatch):
    _, window, batch = review_window
    window.proposal_list.selectAll()
    before = window.tracker_session.proposal_store.path_for(batch.batch_id).read_bytes()
    replacement = replace(batch, batch_id="batch.replaced.during-confirm", batch_hash="").with_hash()
    def confirm(*args):
        window.tracker_session.active_batch = replacement
        window._refresh_all()
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "question", confirm)
    window._accept_selected_proposal()
    assert window._test_errors and "BATCH_ID_MISMATCH" in str(window._test_errors)
    assert window.tracker_session.active_batch == replacement
    assert window.tracker_session.proposal_store.path_for(batch.batch_id).read_bytes() == before
