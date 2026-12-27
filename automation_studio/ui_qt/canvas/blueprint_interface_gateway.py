from __future__ import annotations

"""Same-scene authoring projection of a child Blueprint canonical interface.

The gateway items are not Blueprint nodes and never participate in RuntimePlan
compilation.  They visualize and author the saved ``BlueprintInterfaceDefinition``
and its exact bindings while canonical authoring remains a single-document operation.
"""

from typing import Mapping

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QGraphicsScene

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Project,
)
from automation_studio.ui_qt.canvas.edge_routing import (
    EDGE_ROUTING_BEZIER,
    EDGE_ROUTING_STYLES,
    build_edge_path,
)

GATEWAY_W = 210.0
GATEWAY_HEADER_H = 34.0
GATEWAY_ROW_H = 24.0
GATEWAY_PAD = 12.0
GATEWAY_PORT_R = 5.0
GATEWAY_GAP = 150.0

_KIND_COLOR = {
    "exec": QColor("#3fb950"),
    "resource": QColor("#a371f7"),
    "data": QColor("#58a6ff"),
    "event": QColor("#f0883e"),
}


def _color(kind: str) -> QColor:
    return _KIND_COLOR.get(str(kind or ""), QColor("#8b949e"))


class BlueprintInterfaceGatewayItem(QGraphicsItem):
    def __init__(
        self,
        definition: BlueprintInterfaceDefinition,
        direction: str,
    ) -> None:
        super().__init__()
        self.definition = definition
        self.direction = str(direction)
        self.ports = [
            item for item in definition.ports if str(item.direction) == self.direction
        ]
        self._hover_port_id: str = ""
        self._connect_port_id: str = ""
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.setZValue(-1.0)

    @property
    def title(self) -> str:
        return "Inputs" if self.direction == "input" else "Outputs"

    def boundingRect(self) -> QRectF:  # noqa: N802
        height = GATEWAY_HEADER_H + GATEWAY_PAD * 2 + max(1, len(self.ports)) * GATEWAY_ROW_H
        return QRectF(0.0, 0.0, GATEWAY_W, height)

    def _port_y(self, index: int) -> float:
        return GATEWAY_HEADER_H + GATEWAY_PAD + (index + 0.5) * GATEWAY_ROW_H

    def port_scene_pos(self, interface_port_id: str) -> QPointF:
        ids = [str(item.interface_port_id) for item in self.ports]
        index = ids.index(str(interface_port_id)) if str(interface_port_id) in ids else 0
        x = GATEWAY_W if self.direction == "input" else 0.0
        return self.mapToScene(QPointF(x, self._port_y(index)))

    def hit_port(self, scene_pos: QPointF, radius: float = 13.0) -> BlueprintInterfacePort | None:
        for port in self.ports:
            point = self.port_scene_pos(str(port.interface_port_id))
            dx = float(scene_pos.x() - point.x())
            dy = float(scene_pos.y() - point.y())
            if dx * dx + dy * dy <= float(radius) * float(radius):
                return port
        return None

    def set_hover_port(self, interface_port_id: str = "") -> None:
        value = str(interface_port_id or "")
        if self._hover_port_id != value:
            self._hover_port_id = value
            self.update()

    def set_connect_port(self, interface_port_id: str = "") -> None:
        value = str(interface_port_id or "")
        if self._connect_port_id != value:
            self._connect_port_id = value
            self.update()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        rect = self.boundingRect()
        painter.setRenderHint(QPainter.Antialiasing, True)
        accent = QColor("#22d3ee") if self.direction == "input" else QColor("#a78bfa")
        fill = QColor("#101923")
        fill.setAlpha(235)
        painter.setPen(QPen(accent, 1.8))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 12.0, 12.0)

        header = QColor(accent)
        header.setAlpha(52)
        painter.setPen(Qt.NoPen)
        painter.setBrush(header)
        painter.drawRoundedRect(QRectF(0.0, 0.0, rect.width(), GATEWAY_HEADER_H), 12.0, 12.0)
        painter.drawRect(QRectF(0.0, GATEWAY_HEADER_H - 12.0, rect.width(), 12.0))

        title_font = QFont()
        title_font.setBold(True)
        title_font.setPointSize(9)
        painter.setFont(title_font)
        painter.setPen(QColor("#f8fafc"))
        painter.drawText(
            QRectF(12.0, 4.0, rect.width() - 24.0, 24.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            self.title,
        )

        small = QFont()
        small.setPointSize(8)
        painter.setFont(small)
        if not self.ports:
            painter.setPen(QColor("#64748b"))
            painter.drawText(
                QRectF(12.0, GATEWAY_HEADER_H + 8.0, rect.width() - 24.0, 24.0),
                Qt.AlignLeft | Qt.AlignVCenter,
                "未公开端口",
            )
            return

        for index, port in enumerate(self.ports):
            y = self._port_y(index)
            x = GATEWAY_W if self.direction == "input" else 0.0
            color = _color(str(port.edge_kind))
            painter.setPen(QPen(color, 1.5))
            painter.setBrush(color)
            painter.drawEllipse(QPointF(x, y), GATEWAY_PORT_R, GATEWAY_PORT_R)
            if str(port.interface_port_id) in {self._hover_port_id, self._connect_port_id}:
                painter.setPen(QPen(QColor("#ffffff"), 2.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(x, y), GATEWAY_PORT_R + 4.0, GATEWAY_PORT_R + 4.0)
            label = str(port.display_name or port.interface_port_id)
            if bool(getattr(port, "multiple", False)):
                label += " *"
            type_text = f"{port.edge_kind}:{port.port_type}"
            painter.setPen(QColor("#dbe7f5"))
            if self.direction == "input":
                painter.drawText(
                    QRectF(12.0, y - 10.0, rect.width() - 28.0, 14.0),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    label,
                )
                painter.setPen(QColor("#728197"))
                painter.drawText(
                    QRectF(12.0, y + 2.0, rect.width() - 28.0, 12.0),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    type_text,
                )
            else:
                painter.drawText(
                    QRectF(16.0, y - 10.0, rect.width() - 28.0, 14.0),
                    Qt.AlignRight | Qt.AlignVCenter,
                    label,
                )
                painter.setPen(QColor("#728197"))
                painter.drawText(
                    QRectF(16.0, y + 2.0, rect.width() - 28.0, 12.0),
                    Qt.AlignRight | Qt.AlignVCenter,
                    type_text,
                )


class BlueprintInterfaceBindingGuideItem(QGraphicsPathItem):
    def __init__(
        self,
        port: BlueprintInterfacePort,
        gateway: BlueprintInterfaceGatewayItem,
        target_item,
        internal_port_id: str,
        *,
        routing_style: str = EDGE_ROUTING_BEZIER,
    ) -> None:
        super().__init__()
        self.port = port
        self.gateway = gateway
        self.target_item = target_item
        self.internal_port_id = str(internal_port_id)
        self._routing_style: str = (
            routing_style if routing_style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        )
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.setZValue(-2.0)
        self.update_path()

    def set_routing_style(self, style: str) -> None:
        next_style = style if style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        if self._routing_style != next_style:
            self._routing_style = next_style
            self.update_path()

    def update_path(self) -> None:
        if self.port.direction == "input":
            start = self.gateway.port_scene_pos(self.port.interface_port_id)
            end = self.target_item.port_scene_pos(self.internal_port_id, "input")
        else:
            start = self.target_item.port_scene_pos(self.internal_port_id, "output")
            end = self.gateway.port_scene_pos(self.port.interface_port_id)
        path = build_edge_path(
            start,
            end,
            routing_style=self._routing_style,
            min_bezier_dx=48.0,
        )
        self.setPath(path)
        color = _color(str(self.port.edge_kind))
        color.setAlpha(145)
        pen = QPen(color, 1.2, Qt.DotLine)
        pen.setCapStyle(Qt.RoundCap)
        self.setPen(pen)


class BlueprintInterfaceGatewayProjection:
    def __init__(self, scene: QGraphicsScene) -> None:
        self.scene = scene
        self.gateway_items: dict[str, BlueprintInterfaceGatewayItem] = {}
        self.binding_items: dict[str, BlueprintInterfaceBindingGuideItem] = {}
        self._routing_style: str = EDGE_ROUTING_BEZIER

    def set_routing_style(self, style: str) -> None:
        next_style = style if style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        if self._routing_style == next_style:
            return
        self._routing_style = next_style
        for guide in self.binding_items.values():
            guide.set_routing_style(next_style)

    def clear(self) -> None:
        for item in list(self.binding_items.values()) + list(self.gateway_items.values()):
            if item.scene() is self.scene:
                self.scene.removeItem(item)
        self.binding_items.clear()
        self.gateway_items.clear()

    def rebuild(
        self,
        project: BlueprintV2Project,
        node_items: Mapping[str, object],
        *,
        routing_style: str | None = None,
    ) -> None:
        if routing_style is not None:
            self._routing_style = (
                routing_style if routing_style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
            )
        self.clear()
        definition = project.blueprint_interface
        if definition is None:
            return
        for direction in ("input", "output"):
            item = BlueprintInterfaceGatewayItem(definition, direction)
            self.scene.addItem(item)
            self.gateway_items[direction] = item
        self.update_geometry(node_items)

        ports = {
            str(item.interface_port_id): item for item in definition.ports
        }
        for binding in definition.bindings:
            port = ports.get(str(binding.interface_port_id))
            target = node_items.get(str(binding.internal_node_id))
            gateway = self.gateway_items.get(str(port.direction)) if port is not None else None
            if port is None or target is None or gateway is None:
                continue
            guide = BlueprintInterfaceBindingGuideItem(
                port,
                gateway,
                target,
                str(binding.internal_port_id),
                routing_style=self._routing_style,
            )
            self.scene.addItem(guide)
            self.binding_items[str(binding.interface_port_id)] = guide

    def update_geometry(self, node_items: Mapping[str, object]) -> None:
        if not self.gateway_items:
            return
        bounds: QRectF | None = None
        for item in node_items.values():
            candidate = item.sceneBoundingRect()
            bounds = QRectF(candidate) if bounds is None else bounds.united(candidate)
        if bounds is None:
            bounds = QRectF(-120.0, -80.0, 240.0, 160.0)
        inputs = self.gateway_items.get("input")
        outputs = self.gateway_items.get("output")
        if inputs is not None:
            inputs.setPos(bounds.left() - GATEWAY_GAP - inputs.boundingRect().width(), bounds.top())
        if outputs is not None:
            outputs.setPos(bounds.right() + GATEWAY_GAP, bounds.top())
        for guide in self.binding_items.values():
            guide.update_path()


__all__ = [
    "BlueprintInterfaceGatewayItem",
    "BlueprintInterfaceBindingGuideItem",
    "BlueprintInterfaceGatewayProjection",
]
