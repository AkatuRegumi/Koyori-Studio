from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


GRAPH_CANVAS_MINIMAP_CONTRACT = "same_scene_graphcanvas_minimap_v0_1"


class _MinimapView(QGraphicsView):
    """Read-only secondary view over the active GraphCanvas scene.

    The minimap never owns a QGraphicsScene or any graph object.  It only views
    the active canvas's existing scene and changes that canvas's camera when the
    user clicks or drags inside the minimap.
    """

    def __init__(self, owner: "GraphCanvasMinimap", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._owner = owner
        self.setObjectName("GraphCanvasMinimapView")
        self.setInteractive(False)
        self.setDragMode(QGraphicsView.NoDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.setFrameShape(QFrame.NoFrame)
        self.setBackgroundBrush(QBrush(QColor("#0b111a")))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._owner.center_main_canvas(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if event.buttons() & Qt.LeftButton:
            self._owner.center_main_canvas(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def drawForeground(self, painter: QPainter, rect) -> None:  # noqa: N802
        super().drawForeground(painter, rect)
        canvas = self._owner.canvas
        if canvas is None or canvas.scene() is not self.scene():
            return
        try:
            viewport_scene_rect = canvas.mapToScene(canvas.viewport().rect()).boundingRect()
        except RuntimeError:
            return
        pen = QPen(QColor("#35a7ff"))
        pen.setWidthF(max(0.8, 2.0 / max(0.01, self.transform().m11())))
        painter.setPen(pen)
        painter.setBrush(QBrush(QColor(53, 167, 255, 34)))
        painter.drawRect(viewport_scene_rect)


class GraphCanvasMinimap(QWidget):
    """Minimap provider backed by the active GraphCanvas's exact scene."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("GraphCanvasMinimap")
        self.setProperty("contract", GRAPH_CANVAS_MINIMAP_CONTRACT)
        self.setAccessibleName("当前蓝图小地图")
        self.canvas = None
        self._scene = None
        self._context_active = False
        self._fit_dirty = True
        self._refresh_pending = False

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        header = QHBoxLayout()
        self.status_label = QLabel("当前蓝图 · 无画布", self)
        self.status_label.setObjectName("GraphCanvasMinimapStatus")
        header.addWidget(self.status_label, 1)
        fit_button = QPushButton("适配", self)
        fit_button.setObjectName("GraphCanvasMinimapFitButton")
        fit_button.setToolTip("仅适配小地图视图，不改变主画布相机")
        fit_button.clicked.connect(self.fit_scene)
        header.addWidget(fit_button, 0)
        root.addLayout(header)

        self.view = _MinimapView(self, self)
        root.addWidget(self.view, 1)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(250)
        self._refresh_timer.timeout.connect(self.refresh)

    def set_context_active(self, active: bool) -> None:
        self._context_active = bool(active)
        if self._context_active:
            self._refresh_timer.start()
            self.refresh()
        else:
            self._refresh_timer.stop()

    def set_canvas(self, canvas) -> None:
        if canvas is self.canvas:
            self.refresh()
            return
        if self._scene is not None:
            try:
                self._scene.changed.disconnect(self._on_scene_changed)
            except (RuntimeError, TypeError):
                pass
        self.canvas = canvas
        self._scene = canvas.scene() if canvas is not None else None
        self._fit_dirty = True
        self.view.setScene(self._scene)
        if self._scene is not None:
            self._scene.changed.connect(self._on_scene_changed)
        self.refresh()

    def _on_scene_changed(self, _regions) -> None:
        self._fit_dirty = True
        if self._context_active and not self._refresh_pending:
            self._refresh_pending = True
            QTimer.singleShot(0, self._flush_scene_refresh)

    def _flush_scene_refresh(self) -> None:
        self._refresh_pending = False
        if self._context_active:
            self.refresh()

    @observe_background_work("qt.minimap.refresh")
    def refresh(self) -> None:
        canvas = self.canvas
        if canvas is None or self._scene is None:
            self.status_label.setText("当前蓝图 · 无画布")
            self.view.viewport().update()
            return
        try:
            document_name = str(getattr(getattr(canvas, "_project", None), "name", "") or "当前蓝图")
            count = len(self._scene.items())
        except RuntimeError:
            self.set_canvas(None)
            return
        self.status_label.setText(f"{document_name} · {count} 个图形项")
        if self._fit_dirty:
            self.fit_scene()
            self._fit_dirty = False
        self.view.viewport().update()

    def fit_scene(self) -> None:
        if self._scene is None:
            return
        self._fit_dirty = False
        bounds = self._scene.itemsBoundingRect()
        if bounds.isNull() or bounds.width() < 1.0 or bounds.height() < 1.0:
            bounds = self._scene.sceneRect()
        if bounds.isNull() or bounds.width() < 1.0 or bounds.height() < 1.0:
            bounds = self.view.sceneRect()
        if bounds.isNull() or bounds.width() < 1.0 or bounds.height() < 1.0:
            return
        pad_x = max(80.0, bounds.width() * 0.08)
        pad_y = max(80.0, bounds.height() * 0.08)
        self.view.fitInView(bounds.adjusted(-pad_x, -pad_y, pad_x, pad_y), Qt.KeepAspectRatio)

    def center_main_canvas(self, scene_pos: QPointF) -> None:
        canvas = self.canvas
        if canvas is None:
            return
        try:
            canvas.centerOn(scene_pos)
            canvas.viewport().update()
            self.view.viewport().update()
        except RuntimeError:
            self.set_canvas(None)


__all__ = ["GRAPH_CANVAS_MINIMAP_CONTRACT", "GraphCanvasMinimap"]
