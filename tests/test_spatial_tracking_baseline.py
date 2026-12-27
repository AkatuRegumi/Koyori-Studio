"""A0 evidence/review regression, not real-game tracking accuracy or PT2."""
from copy import deepcopy
from dataclasses import replace
import sys
import traceback
import json
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QFileDialog, QMessageBox

from automation_studio.gameplay_spatial_teaching import (
    propose_spatial_keyframes, tracking_baseline_report, tracking_baseline_fingerprint,
    tracking_candidate_fingerprint, review_tracking_baseline_range,
)
from automation_studio.gameplay_strategy_teaching import sequence_frames
from automation_studio.track_assisted_annotation import OpenCvTemplateTracker, TrackerParameters
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import BoundingBox, FrameRecord, TrainingDatasetProjectError
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import qapp, _recorded_project
from tests.test_gtw2_gameplay_teaching_qt import _begin, _draw
from tests.test_gtw2_temporal_spatial_teaching import moving_video, _wait

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_teaching", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _baseline(session, record, seed):
    evidence = {}
    proposals, reason, stop = propose_spatial_keyframes(session.store.root, record, seed,
        max_frames=8, reader=session, diagnostics=evidence)
    assert evidence["stopped_reason"] == reason and evidence["stopped_frame_id"] == stop
    return evidence


def test_original_predictions_unknown_until_independent_review_and_no_truth_write(moving_video):
    session, record, seed, boxes = moving_video
    before = session.store.path.read_bytes()
    evidence = _baseline(session, record, seed)
    frames = sequence_frames(session.project, record.sequence_id)
    report = tracking_baseline_report(session, evidence)
    assert report["metrics"]["correct_coverage_reviewed_visible"] is None
    assert report["metrics"]["unknown_frames"] == 8
    assert report["metrics"]["consecutive_confirmed_correct_frames_after_seed"] == 0
    assert len(evidence["proposals"]) == 4 and evidence["stopped_reason"] == "LOW_CONFIDENCE"
    reviews = {frames[i].frame_id: {"verdict": "correct", "reference_bbox": boxes[i].to_dict()} for i in range(1, 5)}
    reviews[frames[5].frame_id] = {"verdict": "not_visible"}
    report = tracking_baseline_report(session, evidence, reviews)
    metrics = report["metrics"]
    assert metrics["correct_coverage_reviewed_visible"] == 1 and metrics["reviewed_visible_frames"] == 4
    assert metrics["unknown_frames"] == 3 and metrics["correct_rejection_invisible_frames"] == 1
    after_stop = {**reviews, frames[6].frame_id: {"verdict": "not_visible"}}
    later = tracking_baseline_report(session, evidence, after_stop)["metrics"]
    assert later["correct_rejection_invisible_frames"] == 1 and later["invisible_not_processed_frames"] == 1
    assert metrics["confirmed_prefix_duration_us"] == 245000
    assert metrics["consecutive_confirmed_correct_frames_after_seed"] == 4
    assert metrics["automatic_reacquisition"] == "NOT_SUPPORTED_AFTER_STOP"
    assert metrics["incorrect_truth_accepted_frames"] is None
    assert max(r["bbox_center_error_px"] or 0 for r in report["frames"]) <= 2
    assert all(evidence["performance"][k] >= 0 for k in ("wall_ms", "frame_load_convert_wall_ms", "thread_cpu_ms", "tracking_compute_wall_ms"))
    assert evidence["performance"]["loaded_frames"] == 6  # seed, 4 matches, occlusion; RGB can be cached
    assert session.store.path.read_bytes() == before and not session.project.annotations
    session.close()
    assert session.replay_decode_stats()["bytes"] == 0


def test_wrong_identity_drift_visible_miss_and_unknown_are_not_conflated(moving_video):
    session, record, seed, boxes = moving_video
    evidence = _baseline(session, record, seed)
    frames = sequence_frames(session.project, record.sequence_id)
    reviews = {frames[1].frame_id: {"verdict": "correct"},
        frames[2].frame_id: {"verdict": "wrong_identity"},
        frames[3].frame_id: {"verdict": "wrong_position", "reference_bbox": replace(boxes[3], x=boxes[3].x + 7).to_dict()},
        frames[5].frame_id: {"verdict": "visible_missed"}}
    report = tracking_baseline_report(session, evidence, reviews)
    assert report["metrics"]["correct_coverage_reviewed_visible"] == .25
    assert report["metrics"]["confirmed_identity_switches_lower_bound"] == 1
    assert report["metrics"]["wrong_position_proposals"] == 1
    assert report["metrics"]["first_reviewed_visible_failure_frame"] == frames[2].frame_id
    assert report["frames"][2]["bbox_center_error_px"] == pytest.approx(7, abs=1)
    assert report["frames"][3]["human_verdict"] == "unknown"
    for bad in ({frames[5].frame_id: {"verdict": "correct"}}, {"foreign": {"verdict": "not_visible"}},
            {frames[1].frame_id: {"verdict": "visible_missed"}}):
        with pytest.raises(TrainingDatasetProjectError): tracking_baseline_report(session, evidence, bad)
    altered = deepcopy(evidence); altered["frames"][1]["pts_us"] += 1
    with pytest.raises(TrainingDatasetProjectError, match="PTS_CHANGED"): tracking_baseline_report(session, altered)
    altered = deepcopy(evidence); altered["project_hash"] = "changed"
    with pytest.raises(TrainingDatasetProjectError, match="SOURCE_CHANGED"): tracking_baseline_report(session, altered)
    session.close()


def test_image_sequence_keeps_timing_unknown_and_does_not_cross_recordings(tmp_path):
    from automation_studio.gameplay_spatial_teaching import SpatialTeachingKeyframe
    from automation_studio.gameplay_strategy_teaching import make_teaching_record
    data = _recorded_project(tmp_path)
    session = ReplayReviewSession(data["store"].root)
    first = session.capture_sequences()[0]
    frames = sequence_frames(session.project, first.sequence_id)
    seed = SpatialTeachingKeyframe(frames[0].frame_id, None, "player", "rectangle", BoundingBox(12, 20, 24, 18), review="human_reviewed")
    record = make_teaching_record(session.project, sequence_id=first.sequence_id,
        start_frame_id=frames[0].frame_id, end_frame_id=frames[-1].frame_id,
        kind="observation", description="screen avatar", spatial_keyframes=(seed,))
    evidence = {}; before = session.store.path.read_bytes()
    propose_spatial_keyframes(session.store.root, record, seed, reader=session, diagnostics=evidence)
    report = tracking_baseline_report(session, evidence, {f.frame_id: {"verdict": "correct"} for f in frames[1:]})
    assert len(report["frames"]) == 2 and all(f["pts_us"] is None for f in report["frames"])
    assert report["metrics"]["confirmed_prefix_duration_us"] is None
    assert session.store.path.read_bytes() == before
    stale = {"old": True}
    _, reason, _ = propose_spatial_keyframes(session.store.root, record, seed, diagnostics=stale, cancelled=lambda: True)
    assert reason == "CANCELLED" and stale == {}
    session.close()


@pytest.mark.parametrize("case", ["small_motion", "pose", "occlusion", "exit", "crossing", "scroll", "dimensions", "sequence", "cancel"])
def test_existing_a0_failure_modes_do_not_create_predictions_after_loss_or_truth(tmp_path, case):
    texture = np.random.default_rng(39).integers(50, 240, (22, 26), dtype=np.uint8)
    images, frames = [], []
    for i in range(7):
        h, w = (151, 221) if case == "dimensions" and i == 3 else (150, 220)
        image = np.full((h, w), 12, dtype=np.uint8)
        x, y = 50 + i * (8 if case == "scroll" else 3), 50
        if i != 3 or case not in {"occlusion", "exit", "pose"}:
            image[y:y+22, x:x+26] = texture
        if case == "pose" and i == 3: image[y:y+22, x:x+26] = 250 - texture
        if case == "crossing" and i >= 3:
            image[y:y+22, x:x+26] = 12
            image[y:y+22, 40:66] = texture  # visually identical distractor takes the match
        frames.append(FrameRecord(str(i), f"{i}.bmp", w, h, "sha256:" + "1"*64,
            extras={"capture_sequence": {"sequence_id": "other" if case == "sequence" and i == 3 else "a"}}))
        images.append(image)
    loaded = []
    def load(f): loaded.append(f.frame_id); return images[int(f.frame_id)]
    proposals, reason, stop = OpenCvTemplateTracker().propose_forward(project_root=tmp_path, frames=frames,
        keyframe_index=0, keyframe_bbox=BoundingBox(50, 50, 26, 22), class_id=0,
        batch_id="fixture", parameters=TrackerParameters(max_frames=6), frame_loader=load,
        stop_on_anomaly=True, cancelled=lambda: case == "cancel" and len(loaded) >= 3)
    if case in {"occlusion", "exit", "pose"}:
        assert reason == "LOW_CONFIDENCE" and stop == "3" and [p.frame_id for p in proposals] == ["1", "2"]
    elif case == "dimensions": assert reason == "FRAME_DIMENSIONS_CHANGED" and stop == "3"
    elif case == "sequence": assert reason == "SEQUENCE_BOUNDARY_REACHED" and "3" not in loaded
    elif case == "cancel": assert reason == "CANCELLED" and len(proposals) == 2
    elif case == "crossing":
        assert reason == "END_OF_SEQUENCE" and proposals[2].bbox.x == 40
        # High score demonstrably follows the wrong instance; not identity truth.
        assert proposals[2].confidence > .99 and proposals[2].decision == "pending"
    else: assert reason == "END_OF_SEQUENCE" and len(proposals) == 6
    assert all(p.decision == "pending" for p in proposals) and not list(tmp_path.iterdir())


def test_qt_baseline_user_review_export_cancel_correction_and_source_fence(moving_video, qapp, monkeypatch, tmp_path):
    session, record, seed, boxes = moving_video
    before = session.store.path.read_bytes()
    panel = ProjectReplayReviewWidget(lambda: None); panel.set_active(True)
    panel.open_saved_sequence(session.store.root, record.sequence_id)
    try:
        _wait(qapp, lambda: panel._displayed_frame_id == seed.frame_id)
        editor = _begin(panel, qapp, 1); editor.end_frame.setValue(9)
        _draw(panel, qapp, start=(boxes[0].x, boxes[0].y), end=(boxes[0].x+boxes[0].width, boxes[0].y+boxes[0].height))
        editor.review_region_button.click(); editor.track_frames.setValue(8); editor.track_button.click()
        _wait(qapp, lambda: editor._proposal_worker is None)
        assert editor._baseline and editor.baseline_export_button.isEnabled()
        frozen = deepcopy(editor._baseline["proposals"])
        panel.timeline_slider.setValue(1)
        _wait(qapp, lambda: panel._displayed_frame_id == editor._baseline["frames"][1]["frame_id"])
        editor.baseline_verdict.setCurrentIndex(editor.baseline_verdict.findData("wrong_position"))
        editor.baseline_review_button.click()
        assert next(iter(editor._baseline_reviews.values()))["verdict"] == "wrong_position"
        editor.box_drawn(replace(boxes[1], x=boxes[1].x+4)); editor.review_region_button.click()
        editor.baseline_review_button.click()
        assert editor._baseline["proposals"] == frozen
        original_overlay = next(item for item in panel.canvas.scene().items() if item.data(0) == "teaching:tracking-baseline")
        assert original_overlay.rect().x() == frozen[0]["region"]["x"]
        out = tmp_path / "review.json"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: ("", ""))
        editor.baseline_export_button.click(); assert not out.exists()
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(out), "JSON"))
        editor.baseline_export_button.click(); assert out.exists(), editor.spatial_status.text()
        report = json.loads(out.read_text(encoding="utf-8"))
        assert report["frames"][0]["proposal"] == frozen[0]
        assert report["metrics"]["wrong_position_proposals"] == 1 and report["metrics"]["unknown_frames"] == 7
        assert report["frames"][0]["bbox_center_error_px"] == pytest.approx(4, abs=1)
        assert session.store.path.read_bytes() == before and not panel.session.project.annotations
        previous = editor._baseline
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
        editor.track_button.click()
        assert editor._baseline is previous and editor._proposal_worker is None
        # Never overwrite an existing report or put an export inside Dataset.
        original_report = out.read_bytes(); editor.baseline_export_button.click()
        assert "NEW_FILE_REQUIRED" in editor.spatial_status.text() and out.read_bytes() == original_report
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(session.store.root / "report.json"), "JSON"))
        editor.baseline_export_button.click()
        assert "OUTSIDE_DATASET" in editor.spatial_status.text() and not (session.store.root / "report.json").exists()
        editor.baseline_stop_button.click()
        _wait(qapp, lambda: panel._displayed_frame_id == editor._baseline["stopped_frame_id"])
        editor.baseline_verdict.setCurrentIndex(editor.baseline_verdict.findData("not_visible")); editor.baseline_review_button.click()
        assert editor._baseline_reviews[editor._baseline["stopped_frame_id"]]["verdict"] == "not_visible"
        # Formal teaching save changes revision/hash: old report is no longer exportable.
        editor.description.setPlainText("manual review evidence"); editor.save_button.click()
        assert not editor.baseline_export_button.isEnabled()
    finally: panel.close(); session.close()


def _inspected(baseline, indices):
    fingerprint = tracking_baseline_fingerprint(baseline)
    return {baseline["proposals"][i]["frame_id"]: tracking_candidate_fingerprint(fingerprint, baseline["proposals"][i])
        for i in indices}


def _range_review(session, evidence, reviews, **overrides):
    options = dict(start_frame_id=evidence["frames"][1]["frame_id"], end_frame_id=evidence["frames"][-1]["frame_id"],
        verdict="correct", inspected_candidates=_inspected(evidence, range(len(evidence["proposals"]))),
        inspection_confirmed=True, expected_fingerprint=tracking_baseline_fingerprint(evidence))
    options.update(overrides)
    return review_tracking_baseline_range(session, evidence, reviews, **options)


def test_inspected_range_filters_gaps_stop_unviewed_and_preserves_manual_reference(moving_video):
    session, record, seed, boxes = moving_video
    evidence = _baseline(session, record, seed); frozen = deepcopy(evidence)
    frames = evidence["frames"]; manifest = session.store.path.read_bytes()
    old = {frames[2]["frame_id"]: {"verdict": "wrong_identity"},
        frames[4]["frame_id"]: {"verdict": "wrong_position", "reference_bbox": boxes[4].to_dict()}}
    new, result = _range_review(session, evidence, old, inspected_candidates=_inspected(evidence, [0, 2, 3]))
    assert result["changed_frame_ids"] == [frames[1]["frame_id"], frames[3]["frame_id"]]
    assert result["skipped"] == dict(no_candidate=3, stop_frame=1, not_viewed=1, identity_changed=0, corrected_reference=1)
    assert new[frames[2]["frame_id"]] == old[frames[2]["frame_id"]]
    assert new[frames[4]["frame_id"]] == old[frames[4]["frame_id"]]
    report = tracking_baseline_report(session, evidence, new)
    assert report["frames"][0]["review_basis"]["explicit_confirmation"] is True
    assert report["metrics"]["correct_frames"] == 2 and report["metrics"]["unknown_frames"] == 4
    assert evidence == frozen and old[frames[2]["frame_id"]]["verdict"] == "wrong_identity"
    assert session.store.path.read_bytes() == manifest
    session.close()


@pytest.mark.parametrize("verdict", ["incorrect", "wrong_position", "wrong_identity", "unknown"])
def test_inspected_range_explicit_errors_unknown_and_no_expansion(moving_video, verdict):
    session, record, seed, _ = moving_video
    evidence = _baseline(session, record, seed)
    frames = evidence["frames"]
    old, _ = _range_review(session, evidence, {})
    result, summary = _range_review(session, evidence, old, verdict=verdict,
        start_frame_id=frames[2]["frame_id"], end_frame_id=frames[3]["frame_id"])
    assert len(summary["changed_frame_ids"]) == 2
    assert result[frames[1]["frame_id"]] == old[frames[1]["frame_id"]]
    assert result[frames[4]["frame_id"]] == old[frames[4]["frame_id"]]
    report = tracking_baseline_report(session, evidence, result)
    assert report["metrics"]["correct_frames"] == 2
    if verdict == "incorrect": assert report["metrics"]["unclassified_incorrect_proposals"] == 2
    if verdict == "unknown": assert report["metrics"]["unknown_frames"] == 6
    assert all(row["human_verdict"] == "unknown" for row in report["frames"][4:])
    session.close()


def test_range_confirmation_source_candidate_identity_and_stop_with_candidate(moving_video):
    session, record, seed, _ = moving_video
    evidence = _baseline(session, record, seed); before = session.store.path.read_bytes()
    for overrides, code in [({"inspection_confirmed": False}, "INSPECTION_NOT_CONFIRMED"),
            ({"expected_fingerprint": "old"}, "IDENTITY_CHANGED"),
            ({"start_frame_id": "foreign"}, "RANGE_INVALID"),
            ({"start_frame_id": evidence["frames"][-1]["frame_id"], "end_frame_id": seed.frame_id}, "RANGE_INVALID")]:
        with pytest.raises(TrainingDatasetProjectError, match=code): _range_review(session, evidence, {}, **overrides)
    viewed = _inspected(evidence, [0, 1]); viewed[evidence["proposals"][1]["frame_id"]] = "different-candidate"
    changed, summary = _range_review(session, evidence, {}, inspected_candidates=viewed)
    assert len(changed) == 1 and summary["skipped"]["identity_changed"] == 1
    # A stop/budget boundary can name an extant candidate: never bulk bless it.
    boundary = deepcopy(evidence); boundary["stopped_frame_id"] = boundary["proposals"][-1]["frame_id"]
    stopped, summary = _range_review(session, boundary, {})
    assert boundary["stopped_frame_id"] not in stopped and summary["skipped"]["stop_frame"] == 1
    duplicate = deepcopy(evidence); duplicate["proposals"].append(deepcopy(duplicate["proposals"][0]))
    with pytest.raises(TrainingDatasetProjectError, match="IDENTITY_INVALID"):
        _range_review(session, duplicate, {})
    # Integrity of exported range provenance is checked, not just displayed.
    forged = deepcopy(changed); next(iter(forged.values()))["basis"]["candidate_fingerprint"] = "forged"
    with pytest.raises(TrainingDatasetProjectError, match="REVIEW_IDENTITY_INVALID"):
        tracking_baseline_report(session, evidence, forged)
    assert session.store.path.read_bytes() == before
    session.close()


def _open_player_baseline(session, record, seed, boxes, qapp):
    panel = ProjectReplayReviewWidget(lambda: None); panel.set_active(True)
    panel.open_saved_sequence(session.store.root, record.sequence_id)
    _wait(qapp, lambda: panel._displayed_frame_id == seed.frame_id)
    editor = _begin(panel, qapp, 1); editor.end_frame.setValue(9)
    editor.spatial_role.setCurrentIndex(editor.spatial_role.findData("player"))
    _draw(panel, qapp, start=(boxes[0].x, boxes[0].y), end=(boxes[0].x+boxes[0].width, boxes[0].y+boxes[0].height))
    editor.review_region_button.click(); editor.track_frames.setValue(8); editor.track_button.click()
    _wait(qapp, lambda: editor._proposal_worker is None)
    assert editor._baseline and not editor._baseline_viewed
    return panel, editor


def test_qt_inspected_range_user_confirmation_undo_redo_and_single_correction(moving_video, qapp, monkeypatch):
    session, record, seed, boxes = moving_video
    manifest = session.store.path.read_bytes()
    panel, editor = _open_player_baseline(session, record, seed, boxes, qapp)
    try:
        frozen = deepcopy(editor._baseline)
        # Jump over frame 2: decoded/prefetched neighbors are not viewed proof.
        for index in (1, 3):
            panel.timeline_slider.setValue(index)
            _wait(qapp, lambda: panel._displayed_frame_id == editor._baseline["frames"][index]["frame_id"])
        assert len(editor._baseline_viewed) == 2
        assert not editor.baseline_range_button.isEnabled()
        editor.baseline_range_inspected.setChecked(True)
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
        editor.baseline_range_button.click(); assert editor._baseline_reviews == {}
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
        editor.baseline_range_button.click()
        batch = deepcopy(editor._baseline_reviews)
        assert set(batch) == {editor._baseline["frames"][i]["frame_id"] for i in (1, 3)}
        assert all(v["verdict"] == "correct" for v in batch.values())
        assert len(editor._baseline_undo) == 1 and not editor.baseline_range_inspected.isChecked()
        editor.baseline_undo_button.click(); assert editor._baseline_reviews == {}
        editor.baseline_redo_button.click(); assert editor._baseline_reviews == batch
        # One-frame correction overrides the bulk judgement and is itself undoable.
        editor.baseline_verdict.setCurrentIndex(editor.baseline_verdict.findData("wrong_position"))
        editor.box_drawn(replace(boxes[3], x=boxes[3].x + 4)); editor.review_region_button.click()
        editor.baseline_review_button.click()
        individual = deepcopy(editor._baseline_reviews)
        corrected_id = editor._baseline["frames"][3]["frame_id"]
        assert individual[corrected_id]["verdict"] == "wrong_position" and "reference_bbox" in individual[corrected_id]
        spatial = deepcopy(editor._spatial)
        editor.baseline_undo_button.click(); assert editor._baseline_reviews == batch
        editor.baseline_redo_button.click(); assert editor._baseline_reviews == individual
        # UNKNOWN applies only to seen, uncorrected candidates, not gaps or references.
        editor.baseline_range_verdict.setCurrentIndex(editor.baseline_range_verdict.findData("unknown"))
        editor.baseline_range_inspected.setChecked(True); editor.baseline_range_button.click()
        assert editor._baseline_reviews[corrected_id] == individual[corrected_id]
        assert editor._baseline_reviews[editor._baseline["frames"][1]["frame_id"]]["verdict"] == "unknown"
        assert editor._baseline == frozen and editor._spatial == spatial
        assert session.store.path.read_bytes() == manifest
        editor.baseline_range_inspected.setChecked(True)
        editor.baseline_range_end.setValue(editor.baseline_range_end.value() - 1)
        assert not editor.baseline_range_inspected.isChecked()
        # Source change fences both a new range action and undo restoration.
        panel.session.store.save_gameplay_teaching(record, expected_revision=panel.session.project.revision,
            expected_project_hash=panel.session.project.project_hash)
        old_reviews = deepcopy(editor._baseline_reviews)
        editor._restore_baseline_reviews()
        assert editor._baseline_reviews == old_reviews and "SOURCE_CHANGED" in editor.spatial_status.text()
    finally: panel.close(); session.close()


def test_qt_range_revalidates_source_after_confirmation_without_partial_apply(moving_video, qapp, monkeypatch):
    session, record, seed, boxes = moving_video
    panel, editor = _open_player_baseline(session, record, seed, boxes, qapp)
    try:
        panel.timeline_slider.setValue(1)
        _wait(qapp, lambda: panel._displayed_frame_id == editor._baseline["frames"][1]["frame_id"])
        editor.baseline_range_inspected.setChecked(True)
        def change_source(*args):
            panel.session.store.save_gameplay_teaching(record, expected_revision=panel.session.project.revision,
                expected_project_hash=panel.session.project.project_hash)
            return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox, "question", change_source)
        editor.baseline_range_button.click()
        assert editor._baseline_reviews == {} and not editor._baseline_undo
        assert "SOURCE_CHANGED" in editor.spatial_status.text()
    finally:
        # A closed Qt top-level widget is only hidden, not destroyed. Its
        # Replay decoder's shutdown is asynchronous. Finish the active native
        # decoder before deleting its QObject parent or ending QApplication.
        worker = panel._decode_worker
        # The test's source-change confirmation monkeypatch is still in force
        # during teardown. A plain QWidget.close() can return true without
        # dispatching this embedded Replay panel's active-state retirement.
        # Explicitly acknowledge discarding the test-owned unsaved draft and
        # run the existing product's authoritative deactivation path.
        monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.Yes)
        assert panel.set_active(False)
        assert panel._decode_worker is None
        assert panel.close()
        if worker is not None:
            assert worker._closing and worker.session._decode_retired.is_set()
            worker.thread.join(timeout=2)
            if worker.thread.is_alive():
                # A native decoder and an unrequested shutdown have different
                # owners. Capture the exact in-flight worker frame before
                # deciding which one needs repair.
                frame = sys._current_frames().get(worker.thread.ident)
                stack = "".join(traceback.format_stack(frame)) if frame else "NO_PYTHON_FRAME"
                pytest.fail(
                    "REPLAY_DECODER_NOT_RELEASED_AT_QT_TEARDOWN"
                    + f" closing={worker._closing} retired={worker.session._decode_retired.is_set()}"
                    + f" widget_worker_is_none={panel._decode_worker is None}"
                    + f" pending={worker._pending is not None}"
                    + "\\nworker_stack:\\n" + stack,
                    pytrace=False,
                )
        session.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qapp.processEvents()


def test_qt_new_trial_retires_viewed_proof_range_confirmation_and_history(moving_video, qapp, monkeypatch):
    session, record, seed, boxes = moving_video
    panel, editor = _open_player_baseline(session, record, seed, boxes, qapp)
    try:
        panel.timeline_slider.setValue(1)
        _wait(qapp, lambda: panel._displayed_frame_id == editor._baseline["frames"][1]["frame_id"])
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
        editor.baseline_range_inspected.setChecked(True); editor.baseline_range_button.click()
        assert editor._baseline_reviews and editor._baseline_undo and editor._baseline_viewed
        panel.timeline_slider.setValue(0)
        _wait(qapp, lambda: panel._displayed_frame_id == seed.frame_id)
        previous = editor._baseline
        editor.track_button.click()
        _wait(qapp, lambda: editor._proposal_worker is None)
        assert editor._baseline is not previous
        assert editor._baseline_reviews == {} and editor._baseline_viewed == {}
        assert not editor._baseline_undo and not editor._baseline_redo
        assert not editor.baseline_range_inspected.isChecked() and not editor.baseline_range_button.isEnabled()
    finally: panel.close(); session.close()
