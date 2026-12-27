"""Source-pixel image gestures and verified frame reuse in the Qt editors."""

import math

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QImage, QPixmap, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from automation_studio.training_dataset_project import BoundingBox
from automation_studio.ui_qt.replay_review_workbench import AnnotationCanvas, ReplayReviewWorkbenchWindow
from automation_studio.ui_qt.widgets.guided_resource_editor import CalibrationFrameView
from tests.test_layer5b_replay_review_workbench import _session
from tests.test_replay_review_hard_sample_navigation import qapp


REGRESSION_META = {
    "tiers": ("focused",), "area": "replay_review", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
}


def _wheel(canvas, position, delta, qapp):
    event = QWheelEvent(QPointF(position), QPointF(canvas.viewport().mapToGlobal(position)),
                        QPoint(), QPoint(0, delta), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    qapp.sendEvent(canvas.viewport(), event)


def _drag(canvas, start, end, button=Qt.LeftButton):
    QTest.mousePress(canvas.viewport(), button, pos=start)
    QTest.mouseMove(canvas.viewport(), end)
    QTest.mouseRelease(canvas.viewport(), button, pos=end)


@pytest.mark.parametrize("kind", ["annotation", "calibration"])
def test_zoom_pan_and_precise_pixel_gestures(qapp, kind):
    boxes, areas, points = [], [], []
    image = QImage(800, 600, QImage.Format_RGB888)
    image.fill(Qt.darkGray)
    if kind == "annotation":
        canvas = AnnotationCanvas(boxes.append)
        set_image = lambda: canvas.set_pixmap(QPixmap.fromImage(image))
    else:
        canvas = CalibrationFrameView()
        canvas.area_selected.connect(areas.append)
        canvas.point_selected.connect(points.append)
        set_image = lambda: canvas.set_image(image)
    canvas.resize(440, 360)
    canvas.show()
    try:
        qapp.processEvents()
        set_image()
        fit = canvas.transform().m11()
        position = canvas.viewport().rect().center() + QPoint(48, -30)
        anchor = canvas.mapToScene(position)
        _wheel(canvas, position, round(120 * math.log(8 / fit, 1.2)), qapp)
        scale = canvas.transform().m11()
        assert scale == pytest.approx(8, rel=.002)
        mapped = canvas.mapToScene(position)
        assert (mapped.x(), mapped.y()) == pytest.approx((anchor.x(), anchor.y()), abs=.13)

        for button, use_space in ((Qt.MiddleButton, False), (Qt.LeftButton, True)):
            centre = canvas.viewport().rect().center()
            before = canvas.mapToScene(centre)
            if use_space:
                QTest.keyPress(canvas, Qt.Key_Space)
            _drag(canvas, centre, centre + QPoint(48, -32), button)
            if use_space:
                QTest.keyRelease(canvas, Qt.Key_Space)
            after = canvas.mapToScene(centre)
            assert (after.x(), after.y()) == pytest.approx((before.x() - 48/scale, before.y() + 32/scale), abs=.13)
        assert not boxes and not areas and not points

        x, y = round(after.x()), round(after.y())
        if kind == "annotation":
            _drag(canvas, canvas.mapFromScene(QPointF(x, y)), canvas.mapFromScene(QPointF(x+2, y+6)))
            assert boxes == [BoundingBox(float(x), float(y), 2., 6.)]
            masks = []
            canvas.mask_editor.configure("brush", 3, begin=lambda: ("token", np.zeros((600, 800), np.uint8), ""),
                                         commit=lambda token, mask: masks.append(mask.labels()))
            _drag(canvas, canvas.mapFromScene(QPointF(x+.5, y+.5)), canvas.mapFromScene(QPointF(x+8.5, y+.5)))
            assert len(masks) == 1 and masks[0][y, x+4] == 1
            assert masks[0][y+4, x+4] == 0
            canvas.set_annotations([])
        else:
            _drag(canvas, canvas.mapFromScene(QPointF(x+.5, y+.5)), canvas.mapFromScene(QPointF(x+1.5, y+5.5)))
            assert areas == [QRect(x, y, 2, 6)]
            canvas.rectangle_mode = False
            QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=canvas.mapFromScene(QPointF(x+.5, y+.5)))
            assert points == [QPoint(x, y)]
            canvas.set_overlay([(QRectF(x, y, 2, 6), "#00ffff", False)])

        transform = canvas.viewportTransform()
        set_image()
        assert canvas.viewportTransform() == transform
        canvas.resize(470, 380)
        qapp.processEvents()
        assert canvas.transform().m11() == scale
        QTest.keyClick(canvas, Qt.Key_0, Qt.ControlModifier)
        assert canvas.transform().m11() < scale
        fit = canvas.transform().m11()
        canvas.resize(510, 420)
        qapp.processEvents()
        assert canvas.transform().m11() > fit
    finally:
        canvas.close()


def test_same_frame_edits_reuse_pixmap_and_timeline_drag_commits_last_frame(tmp_path, monkeypatch, qapp):
    session = _session(tmp_path)
    window = ReplayReviewWorkbenchWindow(session.store.root)
    window.show()
    try:
        qapp.processEvents()
        canvas = window.canvas
        _wheel(canvas, canvas.viewport().rect().center(), 480, qapp)
        transform = canvas.viewportTransform()
        key = canvas._pixmap_item.pixmap().cacheKey()
        reads = []
        read = window.session.current_image_bytes

        def record_read():
            reads.append(window.session.current_index)
            return read()

        monkeypatch.setattr(window.session, "current_image_bytes", record_read)
        monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
        monkeypatch.setattr(window, "_show_error", lambda title, error: pytest.fail(f"{title}: {error}"))
        window._box_drawn(BoundingBox(11., 12., 9., 8.))
        window._box_drawn(BoundingBox(21., 22., 9., 8.))
        window.annotation_list.setCurrentRow(0)
        selected = window.session.current_view().annotations[0]
        item = next(item for item in canvas.scene().items() if item.data(0) == selected.annotation_id)
        assert item.pen().isCosmetic() and item.pen().color().name() == "#ffcc66"
        window.class_combo.setCurrentIndex(1)
        window._apply_class()
        window._set_replace_mode()
        window._box_drawn(BoundingBox(31., 22., 9., 8.))
        assert window.session.current_view().annotations[0].bbox.x == 31
        window._delete_selected_annotation()
        assert len(window.session.current_view().annotations) == 1
        assert reads == [] and canvas._pixmap_item.pixmap().cacheKey() == key
        assert canvas.viewportTransform() == transform

        slider = window.timeline_slider
        slider.setSliderDown(True)
        slider.setSliderPosition(1)
        slider.setSliderPosition(2)
        assert reads == [] and window.session.current_index == 0
        slider.setSliderDown(False)
        assert reads == [2] and window.session.current_index == 2
        assert canvas.viewportTransform() == transform
        window._previous_frame()
        window._next_frame()
        assert reads == [2, 1, 2]
    finally:
        window.close()
        session.close()
