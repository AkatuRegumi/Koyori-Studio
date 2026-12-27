"""Real Qt queue clicks over disposable, owner-backed saved evidence only."""
from hashlib import sha256
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from automation_studio.replay_review_workbench import commit_detached_rgb_hard_sample
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.ui_qt.replay_review_workbench import ReplayReviewWorkbenchWindow
from tests.test_layer5b_replay_review_workbench import _png


REGRESSION_META = {
    "tiers": ("focused",), "area": "replay_review", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
}


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


@pytest.fixture(params=("lesson", "garden"))
def dataset(tmp_path, request):
    store = AnnotationProjectStore(tmp_path / request.param)
    store.create(project_id=f"dataset.{request.param}", display_name=request.param, classes=["object", "signal"])
    frames = []
    samples = []
    colors = [(31, 57, 93), (154, 79, 27), (18, 130, 66), (90, 24, 145)]
    if request.param == "garden":
        colors = [tuple(reversed(rgb)) for rgb in colors]
    for i, color in enumerate(colors):
        image = tmp_path / f"recorded-{i}.png"
        _png(image, width=48 + i, height=32 + i, rgb=color)
        imported = store.import_detached_frame(
            image.read_bytes(), suffix=".png", source_kind="recorded_capture",
            extras={"capture_sequence": {"sequence_id": f"recording.{i // 2}", "frame_index": i % 2}},
        )
        frames.append(imported.frame)
        if i % 2:
            samples.append(store.add_hard_sample(
                frame_id=imported.frame.frame_id, reason="wrong_detection", review_status="pending",
                hard_sample_id=f"hard_sample.same-long-visible-prefix.{i}",
            ))
    # Same formal handoff as Gameplay: a detached saved frame with no recording.
    detached = commit_detached_rgb_hard_sample(
        store.root, frame_buffer=bytes((219, 177, 51)) * (36 * 24),
        frame_width=36, frame_height=24, frame_stride=36 * 3, pixel_format="RGB",
        reason="wrong_detection", visual_provenance={"frame_id": "detached.source"},
        selected_detection={"evidence_id": "evidence.detached"},
    )
    project = store.load()
    frames.append(next(f for f in project.frames if f.frame_id == detached["frame_id"]))
    samples.append(next(s for s in project.hard_samples if s.hard_sample_id == detached["hard_sample_id"]))
    return store, frames, samples, colors


def _disk(root):
    return {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def window(dataset, qapp, monkeypatch):
    widget = ReplayReviewWorkbenchWindow(dataset[0].root)
    widget.errors = []
    monkeypatch.setattr(widget, "_show_error", lambda title, exc: widget.errors.append((title, str(exc))))
    widget.show()
    qapp.processEvents()
    yield widget
    widget.close()
    widget.session.close()
    qapp.processEvents()


def _item(window, sample):
    return next(window.hard_sample_list.item(i) for i in range(window.hard_sample_list.count())
                if window.hard_sample_list.item(i).data(Qt.UserRole) == sample.hard_sample_id)


def _click(window, sample, qapp):
    item = _item(window, sample)
    window.hard_sample_list.scrollToItem(item)
    QTest.mouseClick(window.hard_sample_list.viewport(), Qt.LeftButton,
                    pos=window.hard_sample_list.visualItemRect(item).center())
    qapp.processEvents()


def _assert_view(window, sample, color):
    assert window.session.current_frame_id == sample.frame_id == window._displayed_frame_id
    assert window.hard_sample_list.currentItem().data(Qt.UserRole) == sample.hard_sample_id
    assert window._selected_hard_sample_id == sample.hard_sample_id
    assert sample.hard_sample_id in window.hard_sample_view_label.text()
    assert sample.frame_id in window.hard_sample_view_label.text()
    assert sample.review_status in window.hard_sample_view_label.text()
    assert window.canvas._pixmap_item.pixmap().toImage().pixelColor(0, 0).getRgb()[:3] == color


def _assert_rejected(window, code):
    assert code in window.errors[-1][1]
    assert window.canvas._pixmap_item is None
    assert window._displayed_frame_id == window._selected_hard_sample_id == ""
    assert window.hard_sample_list.currentItem() is None
    assert "未显示其他帧" in window.hard_sample_view_label.text()
    assert window.timeline_state_label.text() == "UNKNOWN"


def test_clicks_seek_across_two_recordings_and_detached_frame_without_writes(dataset, window, qapp, monkeypatch):
    store, frames, samples, colors = dataset
    before = _disk(store.root)
    # No queue navigation may reach these durable edit paths.
    def forbidden(*args, **kwargs):
        pytest.fail("viewing a hard sample attempted a Dataset write")
    for name in ("add_hard_sample", "update_hard_sample", "delete_hard_sample", "add_annotation", "export_yolo_detect"):
        monkeypatch.setattr(window.session.store, name, forbidden)
    assert window.session.current_frame_id == frames[2].frame_id  # last recording, unrelated first frame
    for index, color in ((0, colors[1]), (1, colors[3]), (2, (219, 177, 51))):
        sample = samples[index]
        _click(window, sample, qapp)
        _assert_view(window, sample, color)
        if index < 2:
            assert window.sequence_combo.currentData() == f"recording.{index}"
            assert window.timeline_slider.value() == 1
            assert window.timeline_slider.maximum() == 1
        else:
            assert window.sequence_combo.currentData() == ""
            assert window.timeline_slider.value() == 4
        window._refresh_all()
        _assert_view(window, sample, color)
    assert not window.errors
    assert _disk(store.root) == before
    assert len(store.load().annotations) == 0
    assert all(s.review_status == "pending" for s in store.load().hard_samples)


def test_other_frame_navigation_clears_sample_selection_without_selecting_another(dataset, window, qapp):
    store, frames, samples, colors = dataset
    before = _disk(store.root)
    _click(window, samples[0], qapp)
    window.timeline_slider.setValue(0)
    qapp.processEvents()
    assert window._displayed_frame_id == frames[0].frame_id
    assert window._selected_hard_sample_id == ""
    assert window.hard_sample_list.currentItem() is None
    assert "未选择困难样本" in window.hard_sample_view_label.text()
    assert window.sequence_combo.currentData() == "recording.0"
    _click(window, samples[0], qapp)
    _assert_view(window, samples[0], colors[1])
    assert not window.errors
    assert _disk(store.root) == before


@pytest.mark.parametrize("damage", ("missing", "changed"))
def test_missing_or_changed_saved_pixels_clear_old_canvas(dataset, window, qapp, damage):
    store, frames, samples, _ = dataset
    target = store.root / frames[1].relative_path
    if damage == "missing":
        target.unlink()  # corruption simulation in pytest tmp_path only
    else:
        target.write_bytes((store.root / frames[0].relative_path).read_bytes())
    before = _disk(store.root)
    _click(window, samples[0], qapp)
    _assert_rejected(window, "FRAME_")
    assert _disk(store.root) == before


def test_deleted_sample_and_foreign_dataset_items_are_rejected(dataset, window, qapp):
    store, _, samples, _ = dataset
    item = _item(window, samples[0])
    item.setData(Qt.UserRole + 1, "dataset.foreign")
    before = _disk(store.root)
    _click(window, samples[0], qapp)
    _assert_rejected(window, "PROJECT_IDENTITY_MISMATCH")
    assert _disk(store.root) == before
    item.setData(Qt.UserRole + 1, store.load().project_id)
    store.delete_hard_sample(samples[0].hard_sample_id)
    after_external_delete = _disk(store.root)
    _click(window, samples[0], qapp)
    _assert_rejected(window, "HARD_SAMPLE_NOT_FOUND")
    assert _disk(store.root) == after_external_delete


def test_replaced_dataset_identity_does_not_show_foreign_or_previous_pixels(dataset, window, qapp, tmp_path):
    store, _, samples, _ = dataset
    other = AnnotationProjectStore(tmp_path / "other")
    other.create(project_id="dataset.replacement", display_name="Replacement", classes=["other"])
    store.path.write_bytes(other.path.read_bytes())  # replacement simulation, never a user Dataset
    before = _disk(store.root)
    _click(window, samples[0], qapp)
    _assert_rejected(window, "PROJECT_IDENTITY_MISMATCH")
    assert _disk(store.root) == before


def test_concurrent_dataset_change_between_seek_and_render_rejects_before_display(dataset, window, qapp, monkeypatch):
    store, _, samples, _ = dataset
    seek = window.session.seek_frame
    snapshots = []
    def changing_seek(frame_id):
        result = seek(frame_id)
        store.update_hard_sample(samples[1].hard_sample_id, review_status="resolved")
        snapshots.append(_disk(store.root))
        return result
    monkeypatch.setattr(window.session, "seek_frame", changing_seek)
    _click(window, samples[0], qapp)
    _assert_rejected(window, "PROJECT_CHANGED")
    assert _disk(store.root) == snapshots[0]


def test_explicit_resolve_and_delete_still_use_exact_selected_record(dataset, window, qapp):
    store, _, samples, colors = dataset
    _click(window, samples[1], qapp)
    buttons = {button.text(): button for button in window.findChildren(QPushButton)}
    QTest.mouseClick(buttons["标记已解决"], Qt.LeftButton)
    qapp.processEvents()
    actual = {s.hard_sample_id: s for s in store.load().hard_samples}
    assert actual[samples[0].hard_sample_id].review_status == "pending"
    _assert_view(window, actual[samples[1].hard_sample_id], colors[3])
    assert actual[samples[1].hard_sample_id].review_status == "resolved"
    QTest.mouseClick(buttons["删除"], Qt.LeftButton)
    qapp.processEvents()
    assert samples[1].hard_sample_id not in {s.hard_sample_id for s in store.load().hard_samples}
    assert window._selected_hard_sample_id == ""
    assert window.hard_sample_list.currentItem() is None
    assert not window.errors
