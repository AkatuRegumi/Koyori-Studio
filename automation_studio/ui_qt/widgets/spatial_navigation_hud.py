from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from ..spatial_navigation_aids import (
    SpatialMinimapSnapshot,
    SpatialRectProjection,
    SpatialViewportHistorySnapshot,
)

SPATIAL_NAVIGATION_HUD_CONTRACT = (
    "readonly_minimap_and_camera_history_controls_without_route_ownership_v0_1"
)


class SpatialMinimapWidget(QWidget):
    camera_center_requested = Signal(float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SpatialMinimapWidget")
        self.setAccessibleName("空间小地图")
        self.setMinimumSize(184, 112)
        self.setMaximumHeight(132)
        self._snapshot: SpatialMinimapSnapshot | None = None
        self.setToolTip("点击小地图只移动相机，不改变项目/模块正式导航")

    @property
    def snapshot(self) -> SpatialMinimapSnapshot | None:
        return self._snapshot

    def set_snapshot(self, snapshot: SpatialMinimapSnapshot | None) -> None:
        self._snapshot = snapshot
        self.update()

    def _content_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(8.0, 8.0, -8.0, -8.0)

    def _map_scene_point(self, x: float, y: float) -> QPointF:
        snapshot = self._snapshot
        content = self._content_rect()
        if snapshot is None:
            return QPointF(content.center())
        scene = snapshot.scene_rect
        sx = content.width() / max(1.0, scene.width)
        sy = content.height() / max(1.0, scene.height)
        scale = min(sx, sy)
        drawn_w = scene.width * scale
        drawn_h = scene.height * scale
        origin_x = content.left() + (content.width() - drawn_w) * 0.5
        origin_y = content.top() + (content.height() - drawn_h) * 0.5
        return QPointF(
            origin_x + (float(x) - scene.x) * scale,
            origin_y + (float(y) - scene.y) * scale,
        )

    def _map_scene_rect(self, rect: SpatialRectProjection) -> QRectF:
        top_left = self._map_scene_point(rect.x, rect.y)
        bottom_right = self._map_scene_point(rect.right, rect.bottom)
        return QRectF(top_left, bottom_right).normalized()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        palette = self.palette()
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(palette.mid().color(), 1.0))
        base = QColor(palette.base().color())
        base.setAlpha(232)
        painter.setBrush(QBrush(base))
        painter.drawRoundedRect(outer, 10.0, 10.0)

        snapshot = self._snapshot
        if snapshot is None:
            painter.setPen(QPen(palette.mid().color()))
            painter.drawText(outer, Qt.AlignCenter, "暂无空间")
            return

        for node in snapshot.nodes:
            rect = self._map_scene_rect(node.rect)
            if node.failed:
                color = QColor("#ff5b67")
            elif node.focused:
                color = QColor("#43d7e8")
            elif node.selected:
                color = QColor(palette.highlight().color())
            else:
                color = QColor(palette.mid().color())
            fill = QColor(color)
            fill.setAlpha(72 if not node.selected else 110)
            painter.setPen(QPen(color, 2.0 if node.selected or node.focused else 1.0))
            painter.setBrush(QBrush(fill))
            painter.drawRoundedRect(rect, 3.0, 3.0)

        viewport = self._map_scene_rect(snapshot.viewport_rect)
        viewport_color = QColor(palette.highlight().color())
        viewport_fill = QColor(viewport_color)
        viewport_fill.setAlpha(28)
        painter.setPen(QPen(viewport_color, 1.8))
        painter.setBrush(QBrush(viewport_fill))
        painter.drawRect(viewport)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        snapshot = self._snapshot
        if event.button() != Qt.LeftButton or snapshot is None:
            super().mousePressEvent(event)
            return
        content = self._content_rect()
        if not content.contains(event.position()):
            super().mousePressEvent(event)
            return
        scene = snapshot.scene_rect
        sx = content.width() / max(1.0, scene.width)
        sy = content.height() / max(1.0, scene.height)
        scale = min(sx, sy)
        drawn_w = scene.width * scale
        drawn_h = scene.height * scale
        origin_x = content.left() + (content.width() - drawn_w) * 0.5
        origin_y = content.top() + (content.height() - drawn_h) * 0.5
        point = event.position()
        scene_x = scene.x + (point.x() - origin_x) / max(scale, 1e-9)
        scene_y = scene.y + (point.y() - origin_y) / max(scale, 1e-9)
        self.camera_center_requested.emit(scene_x, scene_y)
        event.accept()


class SpatialNavigationHud(QWidget):
    history_back_requested = Signal()
    history_forward_requested = Signal()
    camera_center_requested = Signal(float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SpatialNavigationHud")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(220)

        root = QVBoxLayout(self)
        root.setContentsMargins(7, 6, 7, 7)
        root.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        self.back_button = QToolButton(self)
        self.back_button.setObjectName("SpatialViewportHistoryBackButton")
        self.back_button.setText("←")
        self.back_button.setToolTip("返回上一个观察位置（Alt+Left）")
        self.back_button.clicked.connect(self.history_back_requested)
        header.addWidget(self.back_button)

        self.forward_button = QToolButton(self)
        self.forward_button.setObjectName("SpatialViewportHistoryForwardButton")
        self.forward_button.setText("→")
        self.forward_button.setToolTip("前进到下一个观察位置（Alt+Right）")
        self.forward_button.clicked.connect(self.history_forward_requested)
        header.addWidget(self.forward_button)

        self.history_label = QLabel("视口 0/0", self)
        self.history_label.setObjectName("SpatialViewportHistoryLabel")
        header.addWidget(self.history_label, 1)
        root.addLayout(header)

        self.context_label = QLabel("路由：项目空间 · 视图：L0 世界总览", self)
        self.context_label.setObjectName("SpatialSemanticContextIndicator")
        self.context_label.setWordWrap(True)
        self.context_label.setToolTip(
            "路由来自统一导航状态；视图层级只由相机缩放派生。"
        )
        self.context_label.setProperty("mismatch", False)
        root.addWidget(self.context_label)

        self.minimap = SpatialMinimapWidget(self)
        self.minimap.camera_center_requested.connect(self.camera_center_requested)
        root.addWidget(self.minimap)

        self.setStyleSheet(
            """
            QWidget#SpatialNavigationHud {
                border: 1px solid palette(mid);
                border-radius: 10px;
                background: palette(base);
            }
            QLabel#SpatialViewportHistoryLabel {
                color: palette(mid);
            }
            QLabel#SpatialSemanticContextIndicator {
                color: palette(mid);
                padding: 2px 3px;
            }
            QLabel#SpatialSemanticContextIndicator[mismatch="true"] {
                border: 1px solid palette(mid);
                border-radius: 5px;
                background: palette(alternate-base);
                color: palette(text);
            }
            """
        )

    def set_context_indicator(
        self,
        *,
        route_label: str,
        view_label: str,
        mismatch: bool,
    ) -> None:
        text = f"路由：{str(route_label or '未知')} · 视图：{str(view_label or '未知')}"
        if mismatch:
            text += " · 上下文保留"
        self.context_label.setText(text)
        self.context_label.setProperty("mismatch", bool(mismatch))
        self.context_label.style().unpolish(self.context_label)
        self.context_label.style().polish(self.context_label)

    def set_minimap_snapshot(self, snapshot: SpatialMinimapSnapshot | None) -> None:
        self.minimap.set_snapshot(snapshot)

    def set_history_snapshot(self, snapshot: SpatialViewportHistorySnapshot) -> None:
        self.back_button.setEnabled(snapshot.can_back)
        self.forward_button.setEnabled(snapshot.can_forward)
        total = len(snapshot.entries)
        current = snapshot.cursor + 1 if snapshot.cursor >= 0 else 0
        self.history_label.setText(f"视口 {current}/{total}")


__all__ = [
    "SPATIAL_NAVIGATION_HUD_CONTRACT",
    "SpatialMinimapWidget",
    "SpatialNavigationHud",
]
