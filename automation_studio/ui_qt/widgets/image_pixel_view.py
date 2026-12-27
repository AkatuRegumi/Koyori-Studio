"""Viewport controls shared by image annotation and calibration."""

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtWidgets import QGraphicsView, QHBoxLayout, QLabel, QPushButton, QWidget


class ImagePixelView(QGraphicsView):
    zoom_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image_rect = QRectF()
        self._fit_mode = True
        self._space_pressed = False
        self._pan_button = Qt.NoButton
        self._pan_position = None
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def set_image_extent(self, rect: QRectF) -> None:
        if rect != self._image_rect:
            self._image_rect = rect
            self.scene().setSceneRect(rect)
            self.fit_image()

    def fit_image(self) -> None:
        self._fit_mode = True
        self.resetTransform()
        if not self._image_rect.isEmpty():
            self.fitInView(self._image_rect, Qt.KeepAspectRatio)
        self.zoom_changed.emit(self._zoom_scale())

    def _zoom_scale(self) -> float:
        return 0.0 if self._image_rect.isEmpty() else self.transform().m11()

    def zoom_controls(self, parent=None) -> QWidget:
        controls = QWidget(parent)
        layout = QHBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        fit = QPushButton("适应窗口", controls)
        fit.setToolTip("Ctrl+0 或中键双击复位。滚轮缩放，中键或空格 + 左键平移。")
        fit.clicked.connect(self.fit_image)
        label = QLabel(controls)

        def update_scale(scale):
            label.setText(f"{scale:.0%}" if scale else "—")

        self.zoom_changed.connect(update_scale)
        update_scale(self._zoom_scale())
        layout.addWidget(fit)
        layout.addWidget(label)
        return controls

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fit_mode and not self._image_rect.isEmpty():
            self.fit_image()

    def wheelEvent(self, event):
        if self._image_rect.isEmpty():
            return super().wheelEvent(event)
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if not delta:
            return
        viewport = self.viewport().rect().adjusted(2, 2, -2, -2)
        fit = min(viewport.width() / self._image_rect.width(), viewport.height() / self._image_rect.height())
        current = self._zoom_scale()
        target = min(max(fit, current * 1.2 ** (delta / 120)), max(fit, 16.0))
        if target <= fit:
            self.fit_image()
        elif target != current:
            position = event.position().toPoint()
            pixel = self.mapToScene(position)
            self._fit_mode = False
            self.scale(target / current, target / current)
            self._scroll_by(self.mapFromScene(pixel) - position)
            self.zoom_changed.emit(target)
        event.accept()

    def _scroll_by(self, delta):
        horizontal = self.horizontalScrollBar()
        vertical = self.verticalScrollBar()
        horizontal.setValue(horizontal.value() + delta.x())
        vertical.setValue(vertical.value() + delta.y())

    def viewportEvent(self, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and not self._image_rect.isEmpty():
            if event.button() == Qt.MiddleButton or (self._space_pressed and event.button() == Qt.LeftButton):
                self._pan_button = event.button()
                self._pan_position = event.position().toPoint()
                self.viewport().setCursor(Qt.ClosedHandCursor)
                return True
        if self._pan_button != Qt.NoButton:
            if kind == QEvent.Type.MouseMove:
                position = event.position().toPoint()
                self._scroll_by(self._pan_position - position)
                self._pan_position = position
                return True
            if kind == QEvent.Type.MouseButtonRelease and event.button() == self._pan_button:
                self._end_pan()
                return True
        if kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MiddleButton:
            self.fit_image()
            return True
        return super().viewportEvent(event)

    def _end_pan(self):
        self._pan_button = Qt.NoButton
        self._pan_position = None
        self.viewport().unsetCursor()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space:
            self._space_pressed = True
        elif event.key() == Qt.Key_0 and event.modifiers() == Qt.ControlModifier:
            self.fit_image()
        else:
            return super().keyPressEvent(event)
        event.accept()

    def keyReleaseEvent(self, event):
        if event.key() != Qt.Key_Space:
            return super().keyReleaseEvent(event)
        if not event.isAutoRepeat():
            self._space_pressed = False
        event.accept()

    def focusOutEvent(self, event):
        self._space_pressed = False
        self._end_pan()
        super().focusOutEvent(event)
