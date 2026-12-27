"""Restricted candidate deletion; real Store/Composer/Qt, disposable data only."""
from dataclasses import replace
import hashlib
import io
import os
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QListWidget, QMessageBox, QPushButton

from automation_studio.synthetic_dataset_composer import SyntheticDatasetComposer, SyntheticCompositionProfile
from automation_studio.training_dataset_project import AnnotationProjectStore, TrainingDatasetProjectError, TARGET_FREE_BACKGROUND_REVIEW_KEY
from automation_studio.ui_qt.synthetic_dataset_composer import SyntheticDatasetComposerWindow
from tests.test_reviewed_asset_composer_ui import scene, masks, moving_video, qapp, import_backgrounds, approve

REGRESSION_META = {"tiers": ("focused",), "area": "background_candidates", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def image_bytes(n):
    out = io.BytesIO()
    Image.new("RGB", (80 + n, 64), (20 + n * 17, 40, 70)).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def dataset(tmp_path):
    store = AnnotationProjectStore(tmp_path / "dataset")
    store.create(project_id="disposable.backgrounds", display_name="Independent dataset", classes=["controlled_entity"])
    frames = [store.import_detached_frame(image_bytes(i), suffix=".png", source_kind="user_background_candidate",
        source_name=f"candidate-{i}.png", expected_revision=store.load().revision).frame for i in range(3)]
    return store, frames


def preview(store, frames):
    p = store.load()
    return store.preview_background_candidate_removal([f.frame_id for f in frames],
        expected_revision=p.revision, expected_project_hash=p.project_hash)


def contents(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*") if p.is_file()}


def extension(store, key, value):
    # Preserved extension references must remain blocking even without an
    # extension-specific interpreter. This does not invent teaching evidence.
    with store._thread_lock, store._exclusive_file_lock():
        store._atomic_write_unlocked(store._committed_project(store._load_unlocked(), **{key: value}))


def test_revoked_self_review_removed_without_dangling_records_and_repeat_refused(dataset):
    store, frames = dataset
    approve(store, frames[:1], target_free=False, inspected=False)
    before = store.load()
    plan = preview(store, frames[:2])
    assert plan.can_remove and store.load().project_hash == before.project_hash
    result = store.remove_background_candidates(plan)
    assert result.committed and not result.orphaned_files and not result.removed_annotations
    assert result.project.revision == before.revision + 1
    assert result.project.frames == (frames[2],)
    assert not result.project.extras[TARGET_FREE_BACKGROUND_REVIEW_KEY]
    assert all(not (store.root / f.relative_path).exists() for f in frames[:2])
    assert (store.root / frames[2].relative_path).exists()
    after = contents(store.root)
    with pytest.raises(TrainingDatasetProjectError, match="REVISION_CONFLICT"):
        store.remove_background_candidates(plan)
    with pytest.raises(TrainingDatasetProjectError, match="NOT_FOUND"):
        preview(store, frames[:1])
    assert contents(store.root) == after


@pytest.mark.parametrize("kind", ["captured_image", "synthetic_composite", "reviewed_mask_asset"])
def test_non_candidate_frames_cannot_use_restricted_removal(dataset, kind):
    store, _ = dataset
    f = store.import_detached_frame(image_bytes(4), suffix=".png", source_kind=kind, source_name="protected.png").frame
    before = contents(store.root)
    with pytest.raises(TrainingDatasetProjectError, match="SOURCE_KIND"):
        preview(store, [f])
    assert contents(store.root) == before


@pytest.mark.parametrize("key", ["gameplay_strategy_teaching", "gameplay_mechanic_teaching",
    "future_formal_references", "dataset_version_reference"])
def test_preserved_formal_references_block_removal(dataset, key):
    store, frames = dataset
    value = {"records": [{"source_frame_id": frames[0].frame_id}]}
    if key == "gameplay_strategy_teaching":
        from automation_studio.gameplay_strategy_teaching import GameplayTeachingRecord, TEACHING_SCHEMA
        record = GameplayTeachingRecord("teaching." + "a" * 32, store.load().project_id,
            "historical.source", "sha256:" + "a" * 64, frames[0].frame_id, frames[0].frame_id,
            "observation", "Historical reference, source validity unproven")
        value = {"schema": TEACHING_SCHEMA, "records": [record.to_dict()]}
    elif key == "gameplay_mechanic_teaching":
        from automation_studio.gameplay_mechanic_teaching import (
            GameplayMechanicTeaching, MechanicPhase, MechanicFrameReference, MECHANIC_SCHEMA,
        )
        ref = MechanicFrameReference(frames[0].frame_id, None)
        record = GameplayMechanicTeaching("mechanic." + "b" * 32, store.load().project_id,
            "historical.source", "sha256:" + "b" * 64, "Historical reference",
            phases=(MechanicPhase("phase." + "b" * 32, "Unknown phase", ref, ref),))
        value = {"schema": MECHANIC_SCHEMA, "mechanics": [record.to_dict()]}
    extension(store, key, value)
    plan = preview(store, frames[:1]);before = contents(store.root)
    assert not plan.can_remove and frames[0].frame_id in repr(plan.references)
    assert {"gameplay_strategy_teaching": "教学", "gameplay_mechanic_teaching": "机制"}.get(key, key) in repr(plan.references)
    with pytest.raises(TrainingDatasetProjectError, match="REFERENCED"):
        store.remove_background_candidates(plan)
    assert contents(store.root) == before


def test_annotations_tracks_hard_samples_and_reviews_are_checked(dataset):
    store, frames = dataset
    annotation = store.add_annotation(frame_id=frames[0].frame_id, class_id=0,
        bbox={"x": 1, "y": 2, "width": 20, "height": 25})
    store.add_track(track_id="track.protected", class_id=0, annotation_ids=[annotation.annotation_id])
    store.add_hard_sample(frame_id=frames[0].frame_id, reason="wrong_detection")
    plan = preview(store, frames[:1]);labels = repr(plan.references)
    assert all(label in labels for label in ("标注", "AnnotationTrack", "HardSample"))
    before = contents(store.root)
    with pytest.raises(TrainingDatasetProjectError, match="REFERENCED"):
        store.remove_background_candidates(plan)
    assert contents(store.root) == before
    approve(store, frames[1:2])
    assert not preview(store, frames[1:2]).can_remove


def test_other_review_and_shared_file_reference_are_not_cascaded(dataset):
    store, frames = dataset
    extension(store, "other_review", {"frame_id": frames[0].frame_id})
    assert not preview(store, frames[:1]).can_remove
    p = store.load()
    other = replace(frames[1], extras={"source_background_path": frames[2].relative_path})
    store._atomic_write_unlocked(store._committed_project(p,
        frames=[(other if f.frame_id == other.frame_id else f).to_dict() for f in p.frames]))
    assert not preview(store, frames[2:]).can_remove


def test_cas_identity_fingerprint_and_file_hash_fail_closed(dataset):
    store, frames = dataset;plan = preview(store, frames[:1]);before = contents(store.root)
    with pytest.raises(TrainingDatasetProjectError, match="PROJECT_CHANGED"):
        store.remove_background_candidates(replace(plan, project_id="another.dataset"))
    with pytest.raises(TrainingDatasetProjectError, match="PREVIEW_CHANGED"):
        store.remove_background_candidates(replace(plan, fingerprint="wrong"))
    assert contents(store.root) == before
    store.import_detached_frame(image_bytes(5), suffix=".png", source_kind="user_background_candidate")
    after = contents(store.root)
    with pytest.raises(TrainingDatasetProjectError, match="REVISION_CONFLICT"):
        store.remove_background_candidates(plan)
    assert contents(store.root) == after
    fresh = preview(store, frames[:1])
    (store.root / frames[0].relative_path).write_bytes(b"tampered disposable file")
    with pytest.raises(TrainingDatasetProjectError):
        store.remove_background_candidates(fresh)
    assert len(store.load(verify_frame_files=False).frames) == 4


def test_hardlinked_candidate_is_not_exclusive(dataset, tmp_path):
    store, frames = dataset
    original = store.root / frames[0].relative_path
    outside = tmp_path / "must-not-affect.png"
    os.link(original, outside)
    before = outside.read_bytes()
    with pytest.raises(TrainingDatasetProjectError, match="NOT_EXCLUSIVE"):
        preview(store, frames[:1])
    assert outside.read_bytes() == before and original.read_bytes() == before


def test_candidate_metadata_cannot_delete_files_outside_frame_directory(dataset):
    store, frames = dataset
    protected = store.root / "asset_library" / "must-stay.png"
    protected.parent.mkdir();protected.write_bytes((store.root / frames[0].relative_path).read_bytes())
    moved = replace(frames[0], relative_path="asset_library/must-stay.png")
    p = store.load()
    store._atomic_write_unlocked(store._committed_project(p,
        frames=[(moved if f.frame_id == moved.frame_id else f).to_dict() for f in p.frames]))
    before = contents(store.root)
    with pytest.raises(TrainingDatasetProjectError, match="PATH_NOT_OWNED"):
        preview(store, [moved])
    assert contents(store.root) == before


@pytest.mark.parametrize("after_commit", [False, True])
def test_atomic_commit_failure_reports_durable_truth(dataset, monkeypatch, after_commit):
    store, frames = dataset;plan = preview(store, frames[:1]);before = contents(store.root)
    original = store._atomic_write_unlocked
    def fail(project):
        if after_commit: original(project)
        raise OSError("isolated commit failure")
    monkeypatch.setattr(store, "_atomic_write_unlocked", fail)
    if after_commit:
        result = store.remove_background_candidates(plan)
        assert result.committed and result.orphaned_files == (frames[0].relative_path,)
        assert frames[0].frame_id not in {f.frame_id for f in store.load().frames}
        assert (store.root / frames[0].relative_path).is_file()
    else:
        with pytest.raises(OSError, match="commit failure"):
            store.remove_background_candidates(plan)
        assert contents(store.root) == before


def test_file_cleanup_failure_is_an_orphan_not_false_complete_success(dataset, monkeypatch):
    store, frames = dataset;plan = preview(store, frames[:2]);original = Path.unlink
    failed = store.root / frames[1].relative_path
    def unlink(path, *a, **k):
        if path == failed: raise PermissionError("isolated sharing violation")
        return original(path, *a, **k)
    monkeypatch.setattr(Path, "unlink", unlink)
    result = store.remove_background_candidates(plan)
    assert result.committed and result.orphaned_files == (frames[1].relative_path,)
    assert result.project.frames == (frames[2],)
    assert failed.is_file() and not (store.root / frames[0].relative_path).exists()


def test_replaced_file_after_commit_is_preserved_as_orphan(dataset, monkeypatch):
    store, frames = dataset;plan = preview(store, frames[:1]);original = store._atomic_write_unlocked
    target = store.root / frames[0].relative_path
    def commit_then_replace(project):
        original(project);target.write_bytes(b"replacement is not authorized for cleanup")
    monkeypatch.setattr(store, "_atomic_write_unlocked", commit_then_replace)
    result = store.remove_background_candidates(plan)
    assert result.orphaned_files == (frames[0].relative_path,) and target.read_bytes().startswith(b"replacement")


def test_recipe_reference_survives_revoking_the_background_review(scene):
    store, library, assets, paths = scene
    good = import_backgrounds(store, paths[:1])[0];approve(store, [good])
    SyntheticDatasetComposer(store.root).compose(background_frame_ids=[good.frame_id],
        asset_class_map={a.asset_id: 1 for a in assets}, profile=SyntheticCompositionProfile(sample_count=16))
    approve(store, [good], target_free=False, inspected=False)
    before = contents(store.root);library_before = contents(library.root)
    plan = preview(store, [good])
    assert not plan.can_remove and "Recipe" in repr(plan.references)
    with pytest.raises(TrainingDatasetProjectError, match="REFERENCED"):
        store.remove_background_candidates(plan)
    assert contents(store.root) == before and contents(library.root) == library_before
    assert sum(f.source_kind == "synthetic_composite" for f in store.load().frames) == 16


def test_qt_real_modal_confirmation_cancel_delete_and_export_preserve_sixteen_samples(scene, qapp, monkeypatch, tmp_path):
    store, library, assets, paths = scene
    good = import_backgrounds(store, paths[:1])[0];approve(store, [good])
    generated = SyntheticDatasetComposer(store.root).compose(background_frame_ids=[good.frame_id],
        asset_class_map={a.asset_id: 1 for a in assets}, profile=SyntheticCompositionProfile(sample_count=16))
    samples = tuple(f.to_dict() for f in generated.commit.frames)
    bad_paths = []
    for i in range(3):
        p = tmp_path / f"unwanted-{i}.png";p.write_bytes(image_bytes(i));bad_paths.append(p)
    bad = import_backgrounds(store, bad_paths);approve(store, bad[:1], target_free=False, inspected=False)
    library_before = contents(library.root);external_before = {p: p.read_bytes() for p in bad_paths}
    window = SyntheticDatasetComposerWindow(store.root);window.show();qapp.processEvents()
    window.class_combo.setCurrentIndex(window.class_combo.findData(1));window._select_all_assets()
    warnings, infos, errors, criticals = [], [], [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(str(a[-1])))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: infos.append(str(a[-1])))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: criticals.append(str(a[-1])))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))
    QTest.mouseClick(window.export_button, Qt.LeftButton)
    assert warnings and "未确认" in warnings[-1] and not (tmp_path / "synthetic_yolo_dataset").exists()
    before = contents(store.root);old_revision = store.load().revision
    def drive():
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, QDialog)
            items = dialog.findChild(QListWidget, "background_candidates")
            button = dialog.findChild(QPushButton, "background_candidate_remove")
            def select(ids):
                for i in range(items.count()):
                    items.item(i).setCheckState(Qt.Checked if items.item(i).data(Qt.UserRole) in ids else Qt.Unchecked)
            select({good.frame_id});QTest.mouseClick(button, Qt.LeftButton)
            assert good.source_name in warnings[-1] and "Recipe" in warnings[-1]
            assert contents(store.root) == before  # even the used background's review survives
            select({f.frame_id for f in bad})
            for answer in (QMessageBox.No, QMessageBox.Yes):
                def confirm(answer=answer):
                    box = QApplication.activeModalWidget()
                    try:
                        assert isinstance(box, QMessageBox)
                        assert "3 个" in box.text() and all(f.source_name in box.text() for f in bad)
                        QTest.mouseClick(box.button(answer), Qt.LeftButton)
                    except BaseException as exc:
                        errors.append(exc);box.reject()
                QTimer.singleShot(0, confirm);QTest.mouseClick(button, Qt.LeftButton)
                if answer == QMessageBox.No: assert contents(store.root) == before
            assert items.count() == 1 and items.item(0).data(Qt.UserRole) == good.frame_id
            assert window.project.revision == old_revision + 1
            assert str(window.project.revision) in window.root_label.text()
        except BaseException as exc:
            errors.append(exc)
        finally:
            dialog.reject()  # cancelling selection does not undo the separately confirmed removal
    QTimer.singleShot(0, drive)
    choose = next(b for b in window.findChildren(QPushButton) if b.text() == "选择 / 审核背景…")
    QTest.mouseClick(choose, Qt.LeftButton)
    assert not errors, repr(errors)
    current = store.load()
    assert tuple(f.to_dict() for f in current.frames if f.source_kind == "synthetic_composite") == samples
    assert len(current.frames) == 17 and all(not (store.root / f.relative_path).exists() for f in bad)
    assert contents(library.root) == library_before and all(p.read_bytes() == data for p, data in external_before.items())
    QTest.mouseClick(window.export_button, Qt.LeftButton)
    assert infos and "17 images" in infos[-1], repr(criticals)
    assert len(list((tmp_path / "synthetic_yolo_dataset" / "images").rglob("*.png"))) == 17
    window.close()


def test_qt_root_change_during_confirmation_refuses_old_dataset(dataset, qapp, monkeypatch, tmp_path):
    store, frames = dataset;window = SyntheticDatasetComposerWindow(store.root)
    window._selected_background_ids_state = {frames[0].frame_id};before = contents(store.root);notices = []
    other = AnnotationProjectStore(tmp_path / "other");other.create(project_id="other", display_name="Other", classes=["controlled_entity"])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: notices.append(str(a[-1])))
    def change_source(*a, **k):
        window.annotation_store = other;window.project_root = other.root;window.project = other.load()
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "question", change_source)
    def drive(dialog):
        QTest.mouseClick(dialog.findChild(QPushButton, "background_candidate_remove"), Qt.LeftButton)
        return QDialog.Rejected
    monkeypatch.setattr(QDialog, "exec", drive)
    window._choose_backgrounds()
    assert notices and "DATASET_CHANGED" in notices[-1] and contents(store.root) == before
    assert not other.load().frames;window.close()


def test_qt_cleanup_warning_and_candidate_refresh(dataset, qapp, monkeypatch):
    store, frames = dataset;window = SyntheticDatasetComposerWindow(store.root)
    window._selected_background_ids_state = {frames[0].frame_id};notices = []
    original = Path.unlink;target = store.root / frames[0].relative_path
    def fail(path, *a, **k):
        if path == target: raise PermissionError("isolated cleanup failure")
        return original(path, *a, **k)
    monkeypatch.setattr(Path, "unlink", fail)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: notices.append((a[-2], str(a[-1]))))
    def drive(dialog):
        QTest.mouseClick(dialog.findChild(QPushButton, "background_candidate_remove"), Qt.LeftButton)
        assert dialog.findChild(QListWidget, "background_candidates").count() == 2
        return QDialog.Rejected
    monkeypatch.setattr(QDialog, "exec", drive);window._choose_backgrounds()
    assert notices and "文件待清理" in notices[-1][0] and "orphaned_files" in window.status.text()
    assert target.exists() and len(store.load().frames) == 2;window.close()
