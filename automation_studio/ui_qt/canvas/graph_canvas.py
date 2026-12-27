from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal, QSignalBlocker
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QGraphicsScene, QGraphicsView, QMenu, QStyleOptionGraphicsItem

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Group, BlueprintV2Node, BlueprintV2Project
from automation_studio.same_canvas_runtime_projection import (
    SameCanvasRuntimeProjection,
    build_same_canvas_runtime_projection,
)
from automation_studio.instance_authoring_projection import (
    CanonicalInstanceAuthoringProjection,
    project_canonical_instances_for_authoring,
)
from automation_studio.hierarchical_authoring_address import HierarchicalAuthoringAddress
from automation_studio.hierarchical_authoring_compile import normalize_blueprint_path
from automation_studio.instance_child_detail_projection import (
    DETAIL_LEVEL_FAR,
    DETAIL_LEVEL_MEDIUM,
    DETAIL_LEVEL_NEAR,
    DETAIL_LEVEL_VERY_NEAR,
    project_instance_child_detail,
    semantic_detail_level_for_scale,
)
from automation_studio.ui_qt.canvas.instance_child_detail import (
    paint_lod_connection,
    paint_runtime_fault_port,
    InstanceChildDetailController,
    InstanceChildObjectItem,
)
from automation_studio.ui_qt.canvas.blueprint_interface_gateway import (
    BlueprintInterfaceGatewayProjection,
)
from automation_studio.nodes import NodeRegistry, NodeSpec, PortSpec
from automation_studio.nodes.port_compatibility import (
    port_allows_new_authoring_edge,
    port_type_compatible,
)
from automation_studio.ui_qt.input_profile import CanvasInputProfile, get_preset
from automation_studio.ui_qt.canvas.interaction_policy import should_zoom_wheel, stable_wheel_delta
# Keep the sibling Canvas profiler dependency explicit; regression tests instantiate it directly.
from automation_studio.ui_qt.canvas.graph_canvas_performance import GraphCanvasPerformanceRecorder
from automation_studio.ui_qt.canvas.graph_canvas_grid_cache import GraphCanvasGridTileCache


GRID_MINOR = 24
MIN_PAN_SCENE_WIDTH = 12000.0
MIN_PAN_SCENE_HEIGHT = 8000.0
PAN_SCENE_PADDING = 480.0
MIN_CANVAS_SCALE = 0.05
MAX_CANVAS_SCALE = 8.0
GRID_MAJOR = 120

NODE_W = 224.0
NODE_MIN_H = 92.0
PORT_R = 4.5
PORT_HIT_R = 13.0
EDGE_PICK_RADIUS_PX = 8.0


_KIND_COLOR = {
    "exec": QColor("#3fb950"),
    "resource": QColor("#a371f7"),
    "data": QColor("#58a6ff"),
    "event": QColor("#f0883e"),
}


@dataclass(frozen=True)
class PortHit:
    node_id: str
    port_name: str
    direction: str
    layer: str
    port_type: str
    authoring_role: str
    type_policy: str
    scene_pos: QPointF


@dataclass
class ConnectDragState:
    source: PortHit
    temp_item: QGraphicsPathItem


def _edge_color(kind: str) -> QColor:
    return _KIND_COLOR.get(kind, QColor("#8b949e"))


def _safe_spec(registry: NodeRegistry, spec_id: str) -> Optional[NodeSpec]:
    try:
        return registry.get(spec_id)
    except Exception:
        return None


def _distance(a: QPointF, b: QPointF) -> float:
    dx = a.x() - b.x()
    dy = a.y() - b.y()
    return (dx * dx + dy * dy) ** 0.5


def _distance_to_segment(point: QPointF, start: QPointF, end: QPointF) -> float:
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return _distance(point, start)
    t = (
        (point.x() - start.x()) * dx
        + (point.y() - start.y()) * dy
    ) / length_sq
    t = max(0.0, min(1.0, t))
    projection = QPointF(start.x() + t * dx, start.y() + t * dy)
    return _distance(point, projection)


def _path_distance(path: QPainterPath, point: QPointF) -> float:
    """Return minimum distance to a flattened painter path in the same space."""

    best = float("inf")
    polygons = path.toSubpathPolygons()
    for polygon in polygons:
        count = len(polygon)
        if count == 1:
            best = min(best, _distance(point, polygon[0]))
            continue
        for index in range(1, count):
            best = min(
                best,
                _distance_to_segment(
                    point,
                    polygon[index - 1],
                    polygon[index],
                ),
            )
    return best


def _scope_role_short_label(role: str) -> str:
    return {
        "visual_group": "visual",
        "monitor_scope_contract": "monitor scope",
        "global_future": "global future",
    }.get(str(role or "visual_group"), "visual")


def _port_label(port: PortSpec) -> str:
    label = port.label or port.name
    if getattr(port, "multiple", False):
        label = f"{label}*"
    role = str(getattr(port, "authoring_role", "connectable") or "connectable")
    suffix = {
        "terminal_observable": " [只读]",
        "diagnostic_only": " [诊断]",
        "receipt_or_result_terminal": " [结果]",
    }.get(role, "")
    return f"{label}{suffix}"


class BlueprintNodeItem(QGraphicsItem):
    """Blueprint v2 node card.

    V4.10.0 keeps node rendering simple while adding multi-select canvas hooks. The item itself still only knows
    how to detect ports; validation and edge creation belong to MainWindow.
    """

    def __init__(
        self,
        node: BlueprintV2Node,
        spec: Optional[NodeSpec],
        on_selected: Callable[[BlueprintV2Node], None],
        on_moved: Callable[[str, QPointF], None],
        on_delete: Callable[[str], None],
        on_duplicate: Callable[[str], None],
        on_set_entry: Callable[[str], None],
        resource_display_name: str = "",
        resource_tooltip: str = "",
        connection_badges: list[str] | None = None,
    ) -> None:
        super().__init__()
        self.node = node
        self.spec = spec
        self._on_selected = on_selected
        self._on_moved = on_moved
        self._on_delete = on_delete
        self._on_duplicate = on_duplicate
        self._on_set_entry = on_set_entry
        self._resource_display_name = resource_display_name
        self._resource_tooltip = resource_tooltip
        self._connection_badges = list(connection_badges or [])
        self._runtime_state: str = ""
        self._runtime_badge: str = ""
        self._info_lines: list[tuple[str, QColor]] = []
        if self.node.spec.startswith("resource."):
            if str(self.node.params.get("resource_id", "") or ""):
                display_name = self._resource_display_name or str(self.node.params.get("resource_id", ""))
                if len(display_name) > 22:
                    display_name = display_name[:21] + "…"
                self._info_lines.append((f"资源: {display_name}", QColor("#a7f3d0")))
            else:
                self._info_lines.append(("资源: 未绑定", QColor("#fbbf24")))
        if spec is not None and "task_flow_high_level" in set(spec.capabilities):
            self._info_lines.append(("Task Flow · Blueprint v2", QColor("#67e8f9")))
        if node.spec == "subblueprint.call":
            reference_id = str(node.params.get("reference_id", "") or "")
            self._info_lines.append(
                (f"子蓝图: {reference_id or '未绑定'}", QColor("#a7f3d0") if reference_id else QColor("#fbbf24"))
            )
        for badge in self._connection_badges[:3]:
            self._info_lines.append((badge, QColor("#93c5fd")))
        if resource_tooltip or self._connection_badges:
            tooltip_parts = []
            if resource_tooltip:
                tooltip_parts.append(resource_tooltip)
            if self._connection_badges:
                tooltip_parts.append("连接摘要:\n" + "\n".join(f"- {x}" for x in self._connection_badges))
            self.setToolTip("\n\n".join(tooltip_parts))
        self._suppress_move_notify = True
        self.setPos(node.position.x, node.position.y)
        self._suppress_move_notify = False
        self.setFlags(
            QGraphicsItem.ItemIsSelectable
            | QGraphicsItem.ItemIsMovable
            | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)

        self._input_ports = list(spec.inputs) if spec else []
        self._output_ports = list(spec.outputs) if spec else []
        self._hover_port: tuple[str, str] | None = None
        self._connect_target_port: tuple[str, str] | None = None
        # Reserve one small runtime line so live execution badges never overlap ports.
        self._ports_top = 102.0 + max(0, len(self._info_lines)) * 16.0
        max_row = 0
        for direction, ports in (("input", self._input_ports), ("output", self._output_ports)):
            for port in ports:
                max_row = max(max_row, self._port_row(port.name, direction))
        self._height = max(NODE_MIN_H, self._ports_top + (max_row + 1) * 18.0 + 18.0)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0, 0, NODE_W, self._height)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        rect = self.boundingRect()
        painter.setRenderHint(QPainter.Antialiasing, True)

        runtime_state = str(getattr(self, "_runtime_state", "") or "")
        if runtime_state == "running":
            border = QColor("#fbbf24")
            fill = QColor("#2a2312")
            border_width = 3.0
        elif runtime_state == "visited":
            border = QColor("#22c55e")
            fill = QColor("#14251b")
            border_width = 2.2
        elif runtime_state in {"port_failure", "route_terminated"}:
            border = QColor("#eab308" if runtime_state == "port_failure" else "#f59e0b")
            fill = QColor("#292014")
            border_width = 2.4
        elif runtime_state in {"timeout", "failed", "fatal"}:
            border = QColor("#ff334f" if runtime_state == "fatal" else "#f59e0b")
            fill = QColor("#2a1518")
            border_width = 4.5 if runtime_state == "fatal" else 3.0
        elif runtime_state == "final":
            border = QColor("#58a6ff")
            fill = QColor("#151f2e")
            border_width = 2.5
        elif self.isSelected():
            border = QColor("#ffffff")
            fill = QColor("#18202a")
            border_width = 1.8
        else:
            border = QColor("#344154")
            fill = QColor("#151b23")
            border_width = 1.5

        border_pen = QPen(border, border_width)
        border_pen.setCosmetic(runtime_state == 'fatal')
        if runtime_state == 'fatal':
            lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(painter.worldTransform())
            border_pen.setWidthF(max(1.0, border_width * min(1.0, lod)))
        painter.setPen(border_pen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 10, 10)

        # Header
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#202a38"))
        painter.drawRoundedRect(QRectF(0, 0, NODE_W, 30), 10, 10)
        painter.drawRect(QRectF(0, 18, NODE_W, 12))

        painter.setPen(QColor("#edf4ff"))
        title_font = QFont()
        title_font.setBold(True)
        title_font.setPointSize(9)
        painter.setFont(title_font)
        title = self.node.title or self.node.id
        painter.drawText(QRectF(12, 5, NODE_W - 24, 20), Qt.AlignVCenter | Qt.AlignLeft, title)
        runtime_badge = str(getattr(self, "_runtime_badge", "") or "")
        if runtime_badge:
            painter.setPen(
                QColor("#fde68a")
                if runtime_state in {"running", "active", "waiting", "stale"}
                else QColor("#a7f3d0")
            )
            badge_font = QFont()
            badge_font.setBold(True)
            badge_font.setPointSize(8)
            painter.setFont(badge_font)
            painter.drawText(QRectF(12, 68 + len(self._info_lines) * 16, NODE_W - 24, 16), Qt.AlignLeft | Qt.AlignVCenter, runtime_badge)

        painter.setPen(QColor("#8f9bad"))
        small = QFont()
        small.setPointSize(8)
        painter.setFont(small)
        painter.drawText(QRectF(12, 34, NODE_W - 24, 18), Qt.AlignLeft | Qt.AlignVCenter, f"id: {self.node.id}")
        painter.drawText(QRectF(12, 52, NODE_W - 24, 18), Qt.AlignLeft | Qt.AlignVCenter, f"spec: {self.node.spec}")
        for idx, (line, color) in enumerate(self._info_lines):
            painter.setPen(color)
            painter.drawText(QRectF(12, 68 + idx * 16, NODE_W - 24, 16), Qt.AlignLeft | Qt.AlignVCenter, line)

        # Ports
        painter.setFont(small)
        if self.node.spec == "logic.condition_group":
            painter.setPen(QColor("#64748b"))
            painter.drawText(QRectF(12, self._ports_top - 18, NODE_W - 24, 14), Qt.AlignLeft | Qt.AlignVCenter, "data / 数据")
            route_y = self._local_port_pos("case_1_bool", "input").y() - 11
            painter.setPen(QPen(QColor("#334155"), 1.0))
            painter.drawLine(10, route_y, NODE_W - 10, route_y)
            painter.setPen(QColor("#64748b"))
            painter.drawText(QRectF(12, route_y - 14, NODE_W - 24, 14), Qt.AlignLeft | Qt.AlignVCenter, "exec / 条件路由")
        for port in self._input_ports:
            p = self._local_port_pos(port.name, "input")
            painter.setPen(QPen(_edge_color(port.layer), 1.5))
            painter.setBrush(_edge_color(port.layer))
            painter.drawEllipse(p, PORT_R, PORT_R)
            if self._hover_port == ("input", port.name) or self._connect_target_port == ("input", port.name):
                painter.setPen(QPen(QColor("#ffffff"), 2.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(p, PORT_R + 4.0, PORT_R + 4.0)
            paint_runtime_fault_port(self, painter, p, "input", port.name, PORT_R)
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(QRectF(12, p.y() - 8, 86, 16), Qt.AlignLeft | Qt.AlignVCenter, _port_label(port))

        for port in self._output_ports:
            p = self._local_port_pos(port.name, "output")
            color = _edge_color(port.layer)
            connectable = port_allows_new_authoring_edge(port)
            painter.setPen(QPen(color if connectable else QColor("#64748b"), 1.5))
            painter.setBrush(color if connectable else Qt.NoBrush)
            painter.drawEllipse(p, PORT_R, PORT_R)
            if not connectable:
                painter.drawLine(p.x() - 3.0, p.y(), p.x() + 3.0, p.y())
            if self._hover_port == ("output", port.name) or self._connect_target_port == ("output", port.name):
                painter.setPen(QPen(QColor("#ffffff"), 2.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(p, PORT_R + 4.0, PORT_R + 4.0)
            paint_runtime_fault_port(self, painter, p, "output", port.name, PORT_R)
            painter.setPen(QColor("#cbd5e1") if connectable else QColor("#94a3b8"))
            painter.drawText(QRectF(NODE_W - 118, p.y() - 8, 106, 16), Qt.AlignRight | Qt.AlignVCenter, _port_label(port))

        if self.node.enabled is False:
            painter.setPen(QPen(QColor("#f85149"), 2))
            painter.drawLine(8, rect.height() - 10, rect.width() - 8, 10)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)
        self._on_selected(self.node)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu()
        set_entry_action = menu.addAction("设为入口")
        duplicate_action = menu.addAction("复制节点")
        menu.addSeparator()
        delete_action = menu.addAction("删除节点")
        chosen = menu.exec(event.screenPos())
        if chosen == set_entry_action:
            self._on_set_entry(self.node.id)
        elif chosen == duplicate_action:
            self._on_duplicate(self.node.id)
        elif chosen == delete_action:
            self._on_delete(self.node.id)

    def itemChange(self, change, value):  # noqa: N802
        result = super().itemChange(change, value)
        if change == QGraphicsItem.ItemPositionHasChanged and not self._suppress_move_notify:
            self._on_moved(self.node.id, self.pos())
        return result

    def _port_list(self, direction: str) -> list[PortSpec]:
        return self._input_ports if direction == "input" else self._output_ports

    def _port_row(self, port_name: str, direction: str) -> int:
        if self.node.spec == "logic.condition_group":
            # V4.15.9.2 extensible route layout:
            # the top area contains fixed data/control ports, while the lower
            # route area can grow downward when Dynamic Ports v1 unlocks more cases.
            input_rows = {
                "exec_in": 0,
                "recognition": 1,
                "target": 2,
                "case_1_bool": 9,
                "case_2_bool": 10,
                "case_3_bool": 11,
                "case_4_bool": 12,
                "case_5_bool": 13,
            }
            output_rows = {
                "none_matched": 0,
                "failure": 1,
                "condition_result": 2,
                "result": 3,
                "action_target": 4,
                "matched_index": 5,
                "matched_name": 6,
                "matched_score": 7,
                "case_1": 9,
                "case_2": 10,
                "case_3": 11,
                "case_4": 12,
                "case_5": 13,
            }
            rows = input_rows if direction == "input" else output_rows
            if port_name in rows:
                return rows[port_name]
        ports = self._port_list(direction)
        names = [p.name for p in ports]
        try:
            return names.index(port_name)
        except ValueError:
            return 0

    def _local_port_pos(self, port_name: str, direction: str) -> QPointF:
        ports = self._port_list(direction)
        names = [p.name for p in ports]
        if port_name in names:
            y = self._ports_top + self._port_row(port_name, direction) * 18.0
        else:
            # Display-only robustness. This does not create a real v2 port.
            y = self._height / 2.0
        x = 0.0 if direction == "input" else NODE_W
        return QPointF(x, y)

    def port_scene_pos(self, port_name: str, direction: str) -> QPointF:
        return self.mapToScene(self._local_port_pos(port_name, direction))

    def set_hover_port(self, direction: str | None, port_name: str | None) -> None:
        next_value = (direction, port_name) if direction and port_name else None
        if self._hover_port != next_value:
            self._hover_port = next_value
            self.update()

    def set_connect_target_port(self, direction: str | None, port_name: str | None) -> None:
        next_value = (direction, port_name) if direction and port_name else None
        if self._connect_target_port != next_value:
            self._connect_target_port = next_value
            self.update()

    def set_runtime_fault_port(self, port: str = "", direction: str = "", kind: str = "") -> None:
        value = (direction, port, kind)
        if getattr(self, "_runtime_fault_port", ()) != value:
            self._runtime_fault_port = value
            self.update()

    def set_runtime_state(self, state: str = "", badge: str = "") -> None:
        next_state = str(state or "")
        next_badge = str(badge or "")
        if self._runtime_state != next_state or self._runtime_badge != next_badge:
            self._runtime_state = next_state
            self._runtime_badge = next_badge
            self.update()

    def clear_port_highlights(self) -> None:
        if self._hover_port is not None or self._connect_target_port is not None:
            self._hover_port = None
            self._connect_target_port = None
            self.update()

    def hit_port(self, scene_pos: QPointF, direction: Optional[str] = None) -> Optional[PortHit]:
        directions = [direction] if direction else ["input", "output"]
        for dir_name in directions:
            for port in self._port_list(dir_name):
                p = self.port_scene_pos(port.name, dir_name)
                if _distance(scene_pos, p) <= PORT_HIT_R:
                    return PortHit(
                        node_id=self.node.id,
                        port_name=port.name,
                        direction=dir_name,
                        layer=port.layer,
                        port_type=port.port_type,
                        authoring_role=str(getattr(port, "authoring_role", "connectable") or "connectable"),
                        type_policy=str(getattr(port, "type_policy", "strict") or "strict"),
                        scene_pos=p,
                    )
        return None


def _instance_accent(projection: CanonicalInstanceAuthoringProjection) -> QColor:
    token = str(projection.color_token or "").strip()
    if token:
        candidate = QColor(token)
        if candidate.isValid():
            return candidate
    role = str(projection.semantic_role or "").lower()
    palette = {
        "orchestrator": "#f59e0b",
        "movement": "#38bdf8",
        "combat": "#f87171",
        "items": "#a78bfa",
        "menu": "#34d399",
        "recovery": "#f472b6",
        "observers": "#22d3ee",
        "control_config": "#94a3b8",
        "model_resources": "#c084fc",
    }
    return QColor(palette.get(role, "#14b8a6"))


class SubBlueprintInstanceItem(QGraphicsItem):
    """One canonical SubBlueprintInstance rendered on the existing GraphCanvas."""

    def __init__(
        self,
        projection: CanonicalInstanceAuthoringProjection,
        registry: NodeRegistry,
        on_selected: Callable[[object], None],
        on_moved: Callable[[str, QPointF], None],
        on_toggle_expanded: Callable[[str], None],
        on_open: Callable[[str], None],
        on_child_selected: Callable[[HierarchicalAuthoringAddress], None],
        on_child_move_begin: Callable[[HierarchicalAuthoringAddress], None],
        on_child_moved: Callable[[HierarchicalAuthoringAddress, QPointF], None],
        on_child_move_end: Callable[[HierarchicalAuthoringAddress], None],
        on_detail_offset_move_begin: Callable[[str], None],
        on_detail_offset_moved: Callable[[str, QPointF], None],
        on_detail_offset_move_end: Callable[[str], None],
        on_edit_detail_offset: Callable[[str], None],
        on_repin_interface: Callable[[str], None],
        on_detach_definition: Callable[[str], None],
        on_child_geometry_changed: Callable[[], None],
    ) -> None:
        super().__init__()
        self.projection = projection
        self.instance = projection.instance
        self._registry = registry
        self._on_selected = on_selected
        self._on_moved = on_moved
        self._on_toggle_expanded = on_toggle_expanded
        self._on_open = on_open
        self._on_child_selected = on_child_selected
        self._on_child_move_begin = on_child_move_begin
        self._on_child_moved = on_child_moved
        self._on_child_move_end = on_child_move_end
        self._on_detail_offset_move_begin = on_detail_offset_move_begin
        self._on_detail_offset_moved = on_detail_offset_moved
        self._on_detail_offset_move_end = on_detail_offset_move_end
        self._on_edit_detail_offset = on_edit_detail_offset
        self._on_repin_interface = on_repin_interface
        self._on_detach_definition = on_detach_definition
        self._on_child_geometry_changed = on_child_geometry_changed
        self._input_ports = list(projection.input_ports)
        self._output_ports = list(projection.output_ports)
        self._hover_port: tuple[str, str] | None = None
        self._connect_target_port: tuple[str, str] | None = None
        self._ports_top = 116.0
        self._height = max(
            132.0,
            self._ports_top + max(len(self._input_ports), len(self._output_ports), 1) * 20.0 + 18.0,
        )
        self._semantic_detail_level = DETAIL_LEVEL_MEDIUM
        self._expanded = False
        self._runtime_state: str = ""
        self._runtime_badge: str = ""
        self._runtime_detail: str = ""
        self._shared_definition_emphasis = False
        self._shared_definition_source = False
        self._shared_definition_peer_count = 1
        self._composite_rect = QRectF(0.0, 0.0, NODE_W, self._height)
        detail_projection = project_instance_child_detail(
            projection,
            registry,
            composite_height=self._height,
        )
        self._child_detail = InstanceChildDetailController(
            parent=self,
            projection=detail_projection,
            registry=registry,
            composite_rect=self._composite_rect,
            boundary_port_pos=self._local_port_pos,
            accent=_instance_accent(projection),
            on_object_selected=self._on_child_selected,
            on_object_move_begin=self._on_child_move_begin,
            on_object_moved=self._on_child_moved,
            on_object_move_end=self._on_child_move_end,
            on_detail_offset_move_begin=lambda: self._on_detail_offset_move_begin(self.graph_object_id),
            on_detail_offset_moved=lambda offset: self._on_detail_offset_moved(self.graph_object_id, offset),
            on_detail_offset_move_end=lambda: self._on_detail_offset_move_end(self.graph_object_id),
            on_geometry_changed=self._on_child_geometry_changed,
        )
        self._suppress_move_notify = True
        self.setPos(self.instance.position.x, self.instance.position.y)
        self._suppress_move_notify = False
        self.setFlags(
            QGraphicsItem.ItemIsSelectable
            | QGraphicsItem.ItemIsMovable
            | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self._update_tooltip()

    def _update_tooltip(self) -> None:
        projection = self.projection
        tooltip = [
            f"Instance: {self.instance.instance_id}",
            f"Definition: {projection.definition_document_id or self.instance.resolved_definition_document_id}",
            f"Interface: {projection.interface_id or '-'}",
            f"Pinned: {projection.interface_revision_or_hash or '-'}",
            f"Expanded: {'yes' if self._expanded else 'no'}",
            (
                "Inline detail offset: "
                f"({float(getattr(self.instance.inline_detail_offset, 'x', 0.0)):g}, "
                f"{float(getattr(self.instance.inline_detail_offset, 'y', 0.0)):g})"
            ),
        ]
        if self._shared_definition_emphasis:
            tooltip.append(
                "Shared definition authoring: "
                f"affects {self._shared_definition_peer_count} instance projection(s)"
            )
        if projection.module is not None:
            tooltip.append(f"Module projection: {projection.module.module_id}")
        if projection.issues:
            tooltip.append("Issues:\n" + "\n".join(f"- {item}" for item in projection.issues[:8]))
        if projection.authoring_warnings:
            tooltip.append("Authoring:\n" + "\n".join(f"- {item}" for item in projection.authoring_warnings[:8]))
        self.setToolTip("\n".join(tooltip))

    def refresh_projection(self, projection: CanonicalInstanceAuthoringProjection) -> None:
        """Refresh this instance projection while preserving explicit expansion."""
        detail_level = self._semantic_detail_level
        expanded = self._expanded
        selected = self.isSelected()
        position = QPointF(self.pos())
        self.prepareGeometryChange()
        self._child_detail.destroy()
        self.projection = projection
        self.instance = projection.instance
        self._input_ports = list(projection.input_ports)
        self._output_ports = list(projection.output_ports)
        self._height = max(
            132.0,
            self._ports_top + max(len(self._input_ports), len(self._output_ports), 1) * 20.0 + 18.0,
        )
        self._composite_rect = QRectF(0.0, 0.0, NODE_W, self._height)
        detail_projection = project_instance_child_detail(
            projection,
            self._registry,
            composite_height=self._height,
        )
        self._child_detail = InstanceChildDetailController(
            parent=self,
            projection=detail_projection,
            registry=self._registry,
            composite_rect=self._composite_rect,
            boundary_port_pos=self._local_port_pos,
            accent=_instance_accent(projection),
            on_object_selected=self._on_child_selected,
            on_object_move_begin=self._on_child_move_begin,
            on_object_moved=self._on_child_moved,
            on_object_move_end=self._on_child_move_end,
            on_detail_offset_move_begin=lambda: self._on_detail_offset_move_begin(self.graph_object_id),
            on_detail_offset_moved=lambda offset: self._on_detail_offset_moved(self.graph_object_id, offset),
            on_detail_offset_move_end=lambda: self._on_detail_offset_move_end(self.graph_object_id),
            on_geometry_changed=self._on_child_geometry_changed,
        )
        self.setPos(position)
        self.setSelected(selected)
        self._update_tooltip()
        self.set_semantic_detail_level(detail_level)
        self.set_expanded(expanded)
        self.update()

    @property
    def graph_object_id(self) -> str:
        return str(self.instance.instance_id or "")

    def composite_scene_rect(self) -> QRectF:
        return self.mapRectToScene(self._composite_rect)

    def set_semantic_detail_level(self, detail_level: str) -> bool:
        self._semantic_detail_level = detail_level
        changed = self._child_detail.set_detail_level(detail_level)
        self.update()
        return changed

    @property
    def expanded(self) -> bool:
        return bool(self._expanded)

    def set_expanded(self, expanded: bool) -> bool:
        next_expanded = bool(expanded)
        changed = self._child_detail.set_expanded(next_expanded)
        self._expanded = next_expanded
        self._update_tooltip()
        self.update()
        return changed

    def set_runtime_state(self, state: str = "", badge: str = "", detail: str = "") -> None:
        next_state = str(state or "")
        next_badge = str(badge or "")
        next_detail = str(detail or "")
        if (self._runtime_state, self._runtime_badge, self._runtime_detail) != (next_state, next_badge, next_detail):
            self._runtime_state = next_state
            self._runtime_badge = next_badge
            self._runtime_detail = next_detail
            self.update()

    def set_shared_definition_emphasis(
        self,
        active: bool,
        *,
        peer_count: int = 1,
        source: bool = False,
    ) -> None:
        next_state = (
            bool(active),
            max(1, int(peer_count or 1)),
            bool(source),
        )
        current = (
            self._shared_definition_emphasis,
            self._shared_definition_peer_count,
            self._shared_definition_source,
        )
        if current == next_state:
            return
        self._shared_definition_emphasis = next_state[0]
        self._shared_definition_peer_count = next_state[1]
        self._shared_definition_source = next_state[2]
        self._update_tooltip()
        self.update()

    @property
    def child_node_items(self) -> dict[str, QGraphicsItem]:
        return dict(self._child_detail.node_items)

    @property
    def child_nested_instance_items(self) -> dict[str, QGraphicsItem]:
        return dict(self._child_detail.nested_instance_items)

    @property
    def child_edge_items(self) -> dict[str, QGraphicsPathItem]:
        return dict(self._child_detail.edge_items)

    @property
    def interface_binding_items(self) -> dict[str, QGraphicsPathItem]:
        return dict(self._child_detail.binding_items)

    @property
    def child_detail_materialized(self) -> bool:
        return bool(self._child_detail.materialized)

    @property
    def child_detail_visible(self) -> bool:
        return bool(self._child_detail.visible)

    def set_child_object_source_position(
        self,
        *,
        object_kind: str,
        object_id: str,
        x: float,
        y: float,
    ) -> bool:
        return self._child_detail.set_object_source_position(
            object_kind=object_kind,
            object_id=object_id,
            x=x,
            y=y,
        )

    def select_child_object(self, hierarchical_id: str) -> bool:
        return self._child_detail.select_object(hierarchical_id)

    def boundingRect(self) -> QRectF:  # noqa: N802
        # The paint/update envelope includes the explicitly expanded child detail.
        # It is intentionally wider than the parent's authoring hit target.
        return self._child_detail.bounding_rect()

    def shape(self) -> QPainterPath:  # noqa: N802
        """Keep parent-instance interaction on the compact node only.

        Expanded child objects are separate child QGraphicsItems and own their
        exact authoring hit regions.  The large detail envelope remains part of
        ``boundingRect()`` for painting, invalidation and scene indexing, but it
        must never become an invisible drag surface for the parent instance.
        """

        path = QPainterPath()
        path.addRoundedRect(self._composite_rect, 14.0, 14.0)
        return path

    def expansion_control_rect(self) -> QRectF:
        return QRectF(NODE_W - 30.0, 6.0, 22.0, 22.0)

    def hit_expansion_control(self, scene_pos: QPointF) -> bool:
        return self.expansion_control_rect().contains(self.mapFromScene(scene_pos))

    def paint(self, painter: QPainter, option, widget=None) -> None:
        self._child_detail.paint_background(painter)
        rect = self._composite_rect
        painter.setRenderHint(QPainter.Antialiasing, True)
        accent = _instance_accent(self.projection)
        runtime_palette = {
            "active": QColor("#22d3ee"),
            "visited": QColor("#60a5fa"),
            "waiting": QColor("#facc15"),
            "succeeded": QColor("#4ade80"),
            "failed": QColor("#f59e0b"),
            "fatal": QColor("#ff334f"),
            "port_failure": QColor("#eab308"),
            "route_terminated": QColor("#f59e0b"),
            "cancelled": QColor("#94a3b8"),
            "blocked": QColor("#64748b"),
            "stale": QColor("#fbbf24"),
        }
        border = runtime_palette.get(
            self._runtime_state,
            QColor("#f85149") if self.projection.issues else (QColor("#fbbf24") if self.projection.interface_stale else (accent if self.isSelected() else QColor(accent).darker(125))),
        )
        fill = QColor("#17212a") if not self.isSelected() else QColor("#1b2834")
        if self._shared_definition_emphasis and not self._runtime_state:
            border = QColor("#67e8f9") if self._shared_definition_source else QColor("#38bdf8")
        painter.setPen(
            QPen(
                border,
                3.2
                if self._shared_definition_source
                else (2.8 if self._shared_definition_emphasis else (3.0 if self._runtime_state else (2.6 if self.isSelected() else 2.0))),
                Qt.SolidLine if self._shared_definition_source else (Qt.DashLine if self._shared_definition_emphasis else Qt.SolidLine),
            )
        )
        if self._runtime_state == 'fatal':
            pen = painter.pen()
            lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(painter.worldTransform())
            pen.setWidthF(max(1.0, 4.5 * min(1.0, lod))); pen.setCosmetic(True)
            painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 14, 14)

        painter.setPen(Qt.NoPen)
        header = QColor(accent)
        header.setAlpha(65)
        painter.setBrush(header)
        painter.drawRoundedRect(QRectF(0, 0, NODE_W, 34), 14, 14)
        painter.drawRect(QRectF(0, 20, NODE_W, 14))

        title_font = QFont()
        title_font.setBold(True)
        title_font.setPointSize(9)
        painter.setFont(title_font)
        painter.setPen(QColor("#f8fafc"))
        painter.drawText(
            QRectF(12, 6, NODE_W - 54, 22),
            Qt.AlignLeft | Qt.AlignVCenter,
            self.projection.display_name,
        )

        control_rect = self.expansion_control_rect()
        painter.setPen(QPen(QColor(accent).lighter(135), 1.2))
        control_fill = QColor("#0f1720")
        control_fill.setAlpha(215)
        painter.setBrush(control_fill)
        painter.drawRoundedRect(control_rect, 5.0, 5.0)
        painter.setPen(QColor("#e2e8f0"))
        control_font = QFont()
        control_font.setBold(True)
        control_font.setPointSize(10)
        painter.setFont(control_font)
        painter.drawText(
            control_rect,
            Qt.AlignCenter,
            "−" if self._expanded else "+",
        )

        far_detail = self._semantic_detail_level == DETAIL_LEVEL_FAR
        small = QFont()
        small.setPointSize(8)
        painter.setFont(small)
        painter.setPen(QColor("#a7b4c6"))
        role = self.projection.semantic_role or "canonical instance"
        if far_detail:
            painter.drawText(
                QRectF(12, 42, NODE_W - 24, 18),
                Qt.AlignLeft | Qt.AlignVCenter,
                f"{self.instance.instance_id} · {role}",
            )
            painter.setPen(accent if not self.projection.issues else QColor("#fca5a5"))
            painter.drawText(
                QRectF(12, 66, NODE_W - 24, 18),
                Qt.AlignLeft | Qt.AlignVCenter,
                "定义不可用" if self.projection.issues else f"{len(self._input_ports)} in / {len(self._output_ports)} out",
            )
        else:
            painter.drawText(QRectF(12, 38, NODE_W - 24, 16), Qt.AlignLeft | Qt.AlignVCenter, f"instance: {self.instance.instance_id}")
            definition = self.projection.definition_document_id or self.instance.resolved_definition_document_id or "未解析"
            if len(definition) > 28:
                definition = definition[:27] + "…"
            painter.drawText(QRectF(12, 56, NODE_W - 24, 16), Qt.AlignLeft | Qt.AlignVCenter, f"definition: {definition}")
            painter.setPen(accent if not self.projection.issues else QColor("#fca5a5"))
            status = ("定义不可用" if self.projection.issues else ("INTERFACE_STALE · 右键显式 repin" if self.projection.interface_stale else f"{role} · {len(self._input_ports)} in / {len(self._output_ports)} out"))
            painter.drawText(QRectF(12, 76, NODE_W - 24, 18), Qt.AlignLeft | Qt.AlignVCenter, status)
            painter.setPen(QColor("#64748b"))
            painter.drawText(
                QRectF(12, 96, NODE_W - 24, 16),
                Qt.AlignLeft | Qt.AlignVCenter,
                "双击展开/收起 · 右键打开定义",
            )

        for direction, ports in (("input", self._input_ports), ("output", self._output_ports)):
            for port in ports:
                point = self._local_port_pos(port.name, direction)
                connectable = (
                    not self.projection.interface_stale
                    and port_allows_new_authoring_edge(port)
                )
                color = _edge_color(port.layer)
                painter.setPen(QPen(color if connectable else QColor("#64748b"), 1.5))
                painter.setBrush(color if connectable else Qt.NoBrush)
                painter.drawEllipse(point, PORT_R, PORT_R)
                if not connectable:
                    painter.drawLine(point.x() - 3.0, point.y(), point.x() + 3.0, point.y())
                if self._hover_port == (direction, port.name) or self._connect_target_port == (direction, port.name):
                    painter.setPen(QPen(QColor("#ffffff"), 2.0))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawEllipse(point, PORT_R + 4.0, PORT_R + 4.0)
                if not far_detail:
                    painter.setPen(QColor("#cbd5e1") if connectable else QColor("#94a3b8"))
                    if direction == "input":
                        painter.drawText(QRectF(12, point.y() - 8, 92, 16), Qt.AlignLeft | Qt.AlignVCenter, _port_label(port))
                    else:
                        painter.drawText(QRectF(NODE_W - 116, point.y() - 8, 104, 16), Qt.AlignRight | Qt.AlignVCenter, _port_label(port))

        if self._shared_definition_emphasis:
            shared_rect = QRectF(NODE_W - 84.0, 38.0, 72.0, 18.0)
            shared_fill = QColor("#0e7490" if self._shared_definition_source else "#1e3a8a")
            shared_fill.setAlpha(215 if self._shared_definition_source else 155)
            painter.setPen(QPen(QColor("#67e8f9"), 1.0))
            painter.setBrush(shared_fill)
            painter.drawRoundedRect(shared_rect, 7.0, 7.0)
            shared_font = QFont()
            shared_font.setPointSize(7)
            shared_font.setBold(True)
            painter.setFont(shared_font)
            painter.setPen(QColor("#ecfeff"))
            painter.drawText(
                shared_rect,
                Qt.AlignCenter,
                f"共享 ×{self._shared_definition_peer_count}",
            )

        if self._runtime_badge:
            painter.setPen(QColor("#fde68a") if self._runtime_state in {"active", "waiting", "stale"} else QColor("#d1fae5"))
            painter.drawText(
                QRectF(12, rect.height() - 19, NODE_W - 24, 15),
                Qt.AlignLeft | Qt.AlignVCenter,
                self._runtime_badge,
            )

        if not bool(self.instance.enabled):
            painter.setPen(QPen(QColor("#f85149"), 2))
            painter.drawLine(8, rect.height() - 10, rect.width() - 8, 10)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.expansion_control_rect().contains(event.pos()):
            self._on_toggle_expanded(self.graph_object_id)
            event.accept()
            return
        super().mousePressEvent(event)
        self._on_selected(self.instance)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._on_open(self.graph_object_id)
        event.accept()

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu()
        expansion_action = menu.addAction("收起内部定义" if self._expanded else "展开内部定义")
        open_action = menu.addAction("打开子蓝图定义")
        offset_action = menu.addAction("设置当前实例展开区偏移...")
        offset_action.setEnabled(bool(self._expanded))
        repin_action = menu.addAction("刷新/重新固定实例接口...")
        repin_action.setEnabled(bool(self.projection.interface_stale and self.projection.definition_path is not None))
        menu.addSeparator()
        detach_action = menu.addAction("复制子蓝图定义并重新绑定当前实例...")
        detach_action.setEnabled(bool(self.projection.definition_path is not None and not self.projection.issues))
        chosen = menu.exec(event.screenPos())
        if chosen == expansion_action:
            self._on_toggle_expanded(self.graph_object_id)
        elif chosen == open_action:
            self._on_open(self.graph_object_id)
        elif chosen == offset_action:
            self._on_edit_detail_offset(self.graph_object_id)
        elif chosen == repin_action:
            self._on_repin_interface(self.graph_object_id)
        elif chosen == detach_action:
            self._on_detach_definition(self.graph_object_id)

    def itemChange(self, change, value):  # noqa: N802
        result = super().itemChange(change, value)
        if change == QGraphicsItem.ItemPositionHasChanged and not self._suppress_move_notify:
            self._on_moved(self.graph_object_id, self.pos())
        return result

    def _port_list(self, direction: str) -> list[PortSpec]:
        return self._input_ports if direction == "input" else self._output_ports

    def _local_port_pos(self, port_name: str, direction: str) -> QPointF:
        ports = self._port_list(direction)
        names = [port.name for port in ports]
        row = names.index(port_name) if port_name in names else 0
        return QPointF(0.0 if direction == "input" else NODE_W, self._ports_top + row * 20.0)

    def port_scene_pos(self, port_name: str, direction: str) -> QPointF:
        return self.mapToScene(self._local_port_pos(port_name, direction))

    def set_hover_port(self, direction: str | None, port_name: str | None) -> None:
        value = (direction, port_name) if direction and port_name else None
        if self._hover_port != value:
            self._hover_port = value
            self.update()

    def set_connect_target_port(self, direction: str | None, port_name: str | None) -> None:
        value = (direction, port_name) if direction and port_name else None
        if self._connect_target_port != value:
            self._connect_target_port = value
            self.update()

    def hit_port(self, scene_pos: QPointF, direction: Optional[str] = None) -> Optional[PortHit]:
        directions = [direction] if direction else ["input", "output"]
        for current_direction in directions:
            for port in self._port_list(current_direction):
                point = self.port_scene_pos(port.name, current_direction)
                if _distance(scene_pos, point) <= PORT_HIT_R:
                    return PortHit(
                        node_id=self.graph_object_id,
                        port_name=port.name,
                        direction=current_direction,
                        layer=port.layer,
                        port_type=port.port_type,
                        authoring_role=(
                            "diagnostic_only"
                            if self.projection.interface_stale
                            else str(port.authoring_role or "connectable")
                        ),
                        type_policy=str(port.type_policy or "strict"),
                        scene_pos=point,
                    )
        return None


class EdgeItem(QGraphicsPathItem):
    def __init__(
        self,
        edge: BlueprintV2Edge,
        src_item: QGraphicsItem,
        dst_item: QGraphicsItem,
        on_selected: Callable[[BlueprintV2Edge], None],
        on_delete: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.edge = edge
        self.src_item = src_item
        self.dst_item = dst_item
        self._on_selected = on_selected
        self._on_delete = on_delete
        self._runtime_state: str = ""
        self._adjacent_selected = False
        self._selection_dimmed = False
        self._fault_context = False
        self.setZValue(-10)
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.update_path()

    def set_runtime_state(self, state: str = "") -> None:
        next_state = str(state or "")
        if self._runtime_state != next_state:
            self._runtime_state = next_state
            self.refresh_style()

    def paint(self, painter, option, widget=None) -> None:
        paint_lod_connection(self, painter)

    def set_selection_emphasis(self, adjacent: bool, dimmed: bool) -> None:
        if (adjacent, dimmed) != (self._adjacent_selected, self._selection_dimmed):
            self._adjacent_selected, self._selection_dimmed = adjacent, dimmed
            self.refresh_style()

    def set_fault_context(self, present: bool) -> None:
        if self._fault_context != present:
            self._fault_context = present
            self.refresh_style()

    def update_path(self) -> None:
        start = self.src_item.port_scene_pos(self.edge.src_port, "output")
        end = self.dst_item.port_scene_pos(self.edge.dst_port, "input")
        self.setPath(self._make_path(start, end))
        self.refresh_style()

    def refresh_style(self) -> None:
        runtime_palette = {
            "active": QColor("#22d3ee"),
            "visited": QColor("#60a5fa"),
            "succeeded": QColor("#4ade80"),
            "failed": QColor("#f59e0b"),
            "cancelled": QColor("#94a3b8"),
            "blocked": QColor("#64748b"),
            "stale": QColor("#fbbf24"),
        }
        color = runtime_palette.get(self._runtime_state, _edge_color(self.edge.kind))
        fatal = self._runtime_state == "fatal" and self.edge.enabled
        if fatal: color = QColor("#ff334f")
        elif self._adjacent_selected or self.isSelected(): color = QColor("#ffffff")
        pen = QPen(color, 4.8 if fatal else (3.6 if self._adjacent_selected or self.isSelected() else (3.4 if self._runtime_state else 2.0)))
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        if not self.edge.enabled or self._runtime_state in {"blocked", "stale"}:
            pen.setStyle(Qt.DashLine)
        self.setPen(pen)
        emphasized = fatal or self.isSelected() or self._adjacent_selected
        self.setOpacity(1.0 if emphasized else (0.25 if self._selection_dimmed else (0.5 if self._fault_context else 1.0)))
        self.setZValue(-5 if fatal else (-8 if self._adjacent_selected or self.isSelected() else -10))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)
        self._on_selected(self.edge)
        self.refresh_style()

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu()
        delete_action = menu.addAction("删除连线")
        chosen = menu.exec(event.screenPos())
        if chosen == delete_action:
            self._on_delete(self.edge.id)

    def itemChange(self, change, value):  # noqa: N802
        result = super().itemChange(change, value)
        if change == QGraphicsItem.ItemSelectedHasChanged:
            self.refresh_style()
        return result

    @staticmethod
    def _make_path(start: QPointF, end: QPointF) -> QPainterPath:
        path = QPainterPath(start)
        dx = max(abs(end.x() - start.x()) * 0.5, 80.0)
        c1 = QPointF(start.x() + dx, start.y())
        c2 = QPointF(end.x() - dx, end.y())
        path.cubicTo(c1, c2, end)
        return path


class GroupItem(QGraphicsItem):
    """Editable group / frame item for V4.10.1.

    It behaves like a lightweight comment frame:
    - selectable
    - movable
    - draws title + colored frame
    - moving it moves member nodes through BlueprintCanvasView
    """

    def __init__(
        self,
        group: BlueprintV2Group,
        on_selected: Callable[[BlueprintV2Group], None],
        on_moved: Callable[[str, QPointF], None],
        on_delete: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.group = group
        self._on_selected = on_selected
        self._on_moved = on_moved
        self._on_delete = on_delete
        self._suppress_move_notify = True
        self.setPos(group.position.x, group.position.y)
        self._suppress_move_notify = False
        self.setFlags(
            QGraphicsItem.ItemIsSelectable
            | QGraphicsItem.ItemIsMovable
            | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(-30)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0, 0, max(80.0, self.group.width), max(60.0, self.group.height))

    def paint(self, painter: QPainter, option, widget=None) -> None:
        rect = self.boundingRect()
        painter.setRenderHint(QPainter.Antialiasing, True)

        color = QColor(self.group.color or "#2D3A4A")
        fill = QColor(color)
        fill.setAlpha(42)
        border = QColor(color)
        border.setAlpha(190 if self.isSelected() else 120)

        painter.setPen(QPen(border, 2.0 if self.isSelected() else 1.2))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 10, 10)

        header_h = 28.0
        header_fill = QColor(color)
        header_fill.setAlpha(90 if self.isSelected() else 64)
        painter.setPen(Qt.NoPen)
        painter.setBrush(header_fill)
        painter.drawRoundedRect(QRectF(0, 0, rect.width(), header_h), 10, 10)
        painter.drawRect(QRectF(0, header_h - 10, rect.width(), 10))

        painter.setPen(QColor("#edf4ff"))
        font = QFont()
        font.setBold(True)
        font.setPointSize(9)
        painter.setFont(font)
        title = self.group.title or self.group.id
        painter.drawText(QRectF(10, 4, rect.width() - 20, 20), Qt.AlignVCenter | Qt.AlignLeft, title)

        painter.setPen(QColor("#8f9bad"))
        small = QFont()
        small.setPointSize(8)
        painter.setFont(small)
        ui = dict(getattr(self.group, "ui", {}) or {})
        role = str(ui.get("scope_role", ui.get("scope_type", "visual_group")) or "visual_group")
        painter.drawText(
            QRectF(10, rect.height() - 20, rect.width() - 20, 16),
            Qt.AlignVCenter | Qt.AlignLeft,
            f"scope: {_scope_role_short_label(role)}",
        )
        painter.drawText(
            QRectF(10, rect.height() - 20, rect.width() - 20, 16),
            Qt.AlignVCenter | Qt.AlignRight,
            f"{len(self.group.node_ids)} nodes",
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)
        self._on_selected(self.group)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu()
        delete_action = menu.addAction("删除分组")
        chosen = menu.exec(event.screenPos())
        if chosen == delete_action:
            self._on_delete(self.group.id)

    def itemChange(self, change, value):  # noqa: N802
        result = super().itemChange(change, value)
        if change == QGraphicsItem.ItemPositionHasChanged and not self._suppress_move_notify:
            self._on_moved(self.group.id, self.pos())
        return result



class BlueprintCanvasView(QGraphicsView):
    node_selected = Signal(object)
    node_activated = Signal(str)
    instance_selected = Signal(object)
    instance_selection_changed = Signal(object)
    instance_activated = Signal(str)
    instance_expansion_changed = Signal(str, bool)
    child_detail_activated = Signal(str, str, str, str)
    child_object_selected = Signal(object)
    child_object_move_begin_requested = Signal(object)
    child_object_moved = Signal(object, float, float)
    child_object_move_end_requested = Signal(object)
    instance_inline_detail_offset_move_begin_requested = Signal(str)
    instance_inline_detail_offset_moved = Signal(str, float, float)
    instance_inline_detail_offset_move_end_requested = Signal(str)
    instance_inline_detail_offset_edit_requested = Signal(str)
    instance_repin_requested = Signal(str)
    instance_detach_definition_requested = Signal(str)
    edge_selected = Signal(object)
    group_selected = Signal(object)
    node_moved = Signal(str, float, float)
    instance_moved = Signal(str, float, float)
    group_moved = Signal(str, float, float, float, float, object)
    node_move_begin_requested = Signal(object)
    node_move_end_requested = Signal()
    instance_move_begin_requested = Signal(str)
    instance_move_end_requested = Signal()
    node_delete_requested = Signal(str)
    instance_delete_requested = Signal(str)
    nodes_edges_delete_requested = Signal(object, object)
    graph_objects_delete_requested = Signal(object, object, object)
    group_delete_requested = Signal(str)
    group_create_requested = Signal(object)
    node_duplicate_requested = Signal(str)
    node_set_entry_requested = Signal(str)
    edge_delete_requested = Signal(str)
    edge_create_requested = Signal(object, object)
    connect_blank_requested = Signal(object, float, float)
    add_node_requested = Signal(float, float)
    connect_failed = Signal(str)
    port_hovered = Signal(str)
    selected_items_changed = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("BlueprintCanvasView")
        self.scene_obj = QGraphicsScene(self)
        self.scene_obj.selectionChanged.connect(self._handle_scene_selection_changed)
        self.setScene(self.scene_obj)
        self.setRenderHint(QPainter.Antialiasing, True)
        self.input_profile: CanvasInputProfile = get_preset("automation_default")
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.MinimalViewportUpdate)
        self.setBackgroundBrush(QColor("#0f141b"))
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._project: Optional[BlueprintV2Project] = None
        self._registry: Optional[NodeRegistry] = None
        self._project_path: Optional[Path] = None
        self._definition_overrides: dict[str, BlueprintV2Project] = {}
        self._node_items: dict[str, BlueprintNodeItem] = {}
        self._instance_items: dict[str, SubBlueprintInstanceItem] = {}
        self._instance_projections: dict[str, CanonicalInstanceAuthoringProjection] = {}
        self._expanded_instance_ids: set[str] = set()
        self._shared_definition_focus_instance_id: str = ""
        self._instance_child_node_items: dict[str, QGraphicsItem] = {}
        self._instance_child_nested_items: dict[str, QGraphicsItem] = {}
        self._instance_child_edge_items: dict[str, QGraphicsPathItem] = {}
        self._instance_binding_items: dict[str, QGraphicsPathItem] = {}
        self._semantic_detail_level: str = DETAIL_LEVEL_MEDIUM
        self._refreshing_semantic_detail: bool = False
        self._edge_items: dict[str, EdgeItem] = {}
        self._group_items: dict[str, GroupItem] = {}
        self._interface_gateway_projection = BlueprintInterfaceGatewayProjection(self.scene_obj)
        self._connect_drag: Optional[ConnectDragState] = None
        self._hover_hit: Optional[PortHit] = None
        self._connect_target_hit: Optional[PortHit] = None
        self._rubber_selecting: bool = False
        self._manual_panning: bool = False
        self._last_pan_pos: QPoint | None = None
        self._last_valid_pointer_viewport_pos: QPoint | None = None
        self._space_pressed: bool = False
        self._drag_move_candidate_nodes: list[str] = []
        self._drag_move_candidate_instances: list[str] = []
        self._move_history_started: bool = False
        self._rebuilding_scene: bool = False
        self._suppress_node_moved: bool = False
        self._suppress_instance_moved: bool = False
        self._runtime_visited_nodes: list[str] = []
        self._runtime_current_node: str = ""
        self._runtime_terminal_node: str = ""
        self._runtime_terminal_state: str = ""
        self._same_canvas_runtime_projection: SameCanvasRuntimeProjection | None = None
        self._connection_edges_by_item: dict[QGraphicsItem, set] = {}
        self._selected_connection_edges: set = set()
        self._connections_dimmed = False
        self._performance = GraphCanvasPerformanceRecorder()
        self._selection_interaction_started_ns: int = 0
        self._background_grid_cache = GraphCanvasGridTileCache(
            minor_spacing=GRID_MINOR,
            major_spacing=GRID_MAJOR,
            background=QColor("#0f141b"),
            minor_color=QColor("#1b2330"),
            major_color=QColor("#243044"),
        )
        self.horizontalScrollBar().valueChanged.connect(
            lambda _value: self._refresh_semantic_detail_visibility()
        )
        self.verticalScrollBar().valueChanged.connect(
            lambda _value: self._refresh_semantic_detail_visibility()
        )

    def set_performance_recording_enabled(self, enabled: bool) -> None:
        self._performance.set_enabled(enabled)

    def reset_performance_metrics(self) -> None:
        self._performance.reset()
        self._selection_interaction_started_ns = 0

    def begin_performance_measurement(self) -> int:
        return self._performance.begin()

    def end_performance_measurement(self, metric: str, started_ns: int) -> None:
        self._performance.end(str(metric or ""), int(started_ns or 0))

    def increment_performance_counter(self, counter: str, value: int = 1) -> None:
        self._performance.increment(str(counter or ""), int(value))

    def begin_selection_interaction(self) -> None:
        self._selection_interaction_started_ns = self._performance.begin()
        self._performance.increment("selection_mouse_presses")

    def complete_selection_interaction(self) -> None:
        started = self._selection_interaction_started_ns
        self._selection_interaction_started_ns = 0
        self._performance.end("mouse_press_to_selection_complete", started)

    def performance_snapshot(self) -> dict[str, object]:
        mode = self.viewportUpdateMode()
        mode_name = getattr(mode, "name", str(mode))
        gateway_items = len(self._interface_gateway_projection.gateway_items)
        gateway_guides = len(self._interface_gateway_projection.binding_items)
        tracked_scene_items = (
            len(self._node_items) + len(self._edge_items) + len(self._group_items)
            + len(self._instance_items) + len(self._instance_child_node_items)
            + len(self._instance_child_nested_items) + len(self._instance_child_edge_items)
            + len(self._instance_binding_items) + gateway_items + gateway_guides
        )
        grid_cache = self._background_grid_cache.snapshot().to_dict()
        return self._performance.snapshot(state={
            "document_name": str(getattr(self._project, "name", "") or ""),
            "viewport_update_mode": mode_name,
            "semantic_detail_level": self._semantic_detail_level,
            "scale": float(self.transform().m11() or 1.0),
            "nodes": len(self._node_items),
            "edges": len(self._edge_items),
            "groups": len(self._group_items),
            "instances": len(self._instance_items),
            "expanded_instances": len(self._expanded_instance_ids),
            "resident_child_nodes": len(self._instance_child_node_items),
            "resident_child_nested_instances": len(self._instance_child_nested_items),
            "resident_child_edges": len(self._instance_child_edge_items),
            "resident_interface_bindings": len(self._instance_binding_items),
            "gateway_items": gateway_items,
            "gateway_binding_guides": gateway_guides,
            "tracked_scene_items": tracked_scene_items,
            "background_grid_cache_valid": grid_cache["valid"],
            "background_grid_cache_tile_pixels": grid_cache["tile_pixels"],
            "background_grid_cache_scale": grid_cache["scale"],
            "background_grid_cache_viewport_dpr": grid_cache["viewport_dpr"],
            "background_grid_cache_effective_dpr": grid_cache["effective_dpr"],
            "background_grid_cache_line_primitives": grid_cache["line_primitives"],
        })

    def paintEvent(self, event) -> None:  # noqa: N802
        started = self._performance.begin()
        super().paintEvent(event)
        self._performance.end("paint_event", started)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:  # noqa: N802
        started = self._performance.begin()
        self._background_grid_cache.draw(
            painter,
            rect,
            scale=float(self.transform().m11() or 1.0),
            viewport_dpr=float(self.viewport().devicePixelRatioF() or 1.0),
            recorder=self._performance,
        )
        self._performance.end("draw_background", started)

    def set_input_profile(self, profile: CanvasInputProfile) -> None:
        self.input_profile = profile
        self._apply_idle_drag_mode()

    def _apply_idle_drag_mode(self) -> None:
        # Idle drag mode is deliberately conservative. Actual pan/select
        # behavior is decided on mouse press so different profiles can coexist
        # with normal node dragging.
        if self.input_profile.blank_left_drag == "pan" and self.input_profile.pan_button == "left" and self.input_profile.pan_modifier == "none":
            self.setDragMode(QGraphicsView.ScrollHandDrag)
        else:
            self.setDragMode(QGraphicsView.NoDrag)

    def _modifier_matches(self, event, modifier_name: str) -> bool:
        return shared_modifier_matches(
            event.modifiers(),
            modifier_name,
            space_pressed=self._space_pressed,
        )

    def _button_name(self, button) -> str:
        return shared_button_name(button)

    def _is_pan_gesture(self, event) -> bool:
        return shared_is_pan_gesture(
            self.input_profile,
            button=event.button(),
            modifiers=event.modifiers(),
            space_pressed=self._space_pressed,
        )

    def _is_blank_select_gesture(self, event) -> bool:
        if event.button() != Qt.LeftButton:
            return False
        if self.input_profile.blank_left_drag == "select" and self._modifier_matches(event, "none"):
            return True
        return self._modifier_matches(event, self.input_profile.select_modifier)

    def _begin_manual_pan(self, event) -> None:
        self._manual_panning = True
        self._last_pan_pos = event.pos()
        self.viewport().setCursor(Qt.ClosedHandCursor)
        self.setDragMode(QGraphicsView.NoDrag)

    def _update_manual_pan(self, event) -> None:
        if self._last_pan_pos is None:
            self._last_pan_pos = event.pos()
            return
        delta = event.pos() - self._last_pan_pos
        self._last_pan_pos = event.pos()
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())

    def _finish_manual_pan(self) -> None:
        self._manual_panning = False
        self._last_pan_pos = None
        self.viewport().unsetCursor()
        self._apply_idle_drag_mode()

    def _wheel_delta_for_zoom(self, event) -> int:
        return stable_wheel_delta(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if should_zoom_wheel(self.input_profile, event.modifiers()):
            delta = self._wheel_delta_for_zoom(event)
            if delta == 0:
                event.ignore()
                return
            if self.input_profile.zoom_invert:
                delta = -delta
            self._performance.record_interaction_tick("zoom")
            factor = 1.15 if delta > 0 else 1 / 1.15
            current_scale = max(MIN_CANVAS_SCALE, float(self.transform().m11() or 1.0))
            target_scale = max(
                MIN_CANVAS_SCALE,
                min(MAX_CANVAS_SCALE, current_scale * factor),
            )
            applied_factor = target_scale / current_scale
            if abs(applied_factor - 1.0) > 1e-9:
                self.scale(applied_factor, applied_factor)
            self._set_expansive_scene_rect(
                self.mapToScene(self.viewport().rect().center())
            )
            self._refresh_semantic_detail_visibility()
            event.accept()
            return
        super().wheelEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            child_item = self._child_detail_object_item_at(event.pos())
            if child_item is not None:
                parent_item = child_item.parentItem()
                while parent_item is not None and not isinstance(parent_item, SubBlueprintInstanceItem):
                    parent_item = parent_item.parentItem()
                if isinstance(parent_item, SubBlueprintInstanceItem):
                    self.child_detail_activated.emit(
                        parent_item.graph_object_id,
                        child_item.object_kind,
                        child_item.source_object_id,
                        child_item.hierarchical_id,
                    )
                    event.accept()
                    return
            graph_item = self._graph_object_item_at(event.pos())
            if isinstance(graph_item, SubBlueprintInstanceItem):
                self.instance_activated.emit(graph_item.graph_object_id)
                event.accept()
                return
            if isinstance(graph_item, BlueprintNodeItem) and graph_item.node.spec == "subblueprint.call":
                self.node_activated.emit(graph_item.node.id)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._remember_canvas_pointer(event.pos())
        if event.button() == Qt.LeftButton:
            self.begin_selection_interaction()
        child_item = self._child_detail_object_item_at(event.pos())
        if child_item is not None and self._is_pan_gesture(event):
            self._clear_port_hover()
            self._begin_manual_pan(event)
            event.accept()
            return
        if child_item is not None and event.button() == Qt.LeftButton:
            self._clear_port_hover()
            super().mousePressEvent(event)
            return
        if event.button() == Qt.LeftButton:
            scene_pos = self.mapToScene(event.pos())
            graph_item = self._graph_object_item_at(event.pos())
            if graph_item:
                if (
                    isinstance(graph_item, SubBlueprintInstanceItem)
                    and graph_item.hit_expansion_control(scene_pos)
                ):
                    self.toggle_instance_expanded(graph_item.graph_object_id)
                    self._clear_port_hover()
                    event.accept()
                    return
                hit = graph_item.hit_port(scene_pos, "output")
                if hit:
                    if hit.authoring_role not in {"connectable", "connectable_optional"}:
                        self.port_hovered.emit(
                            f"输出端口：{hit.node_id}.{hit.port_name} ({hit.layer}/{hit.port_type}) "
                            f"角色={hit.authoring_role}，只读或已弃用，不能创建结构连线"
                        )
                        event.accept()
                        return
                    self._begin_connect_drag(hit)
                    event.accept()
                    return

                self._drag_move_candidate_nodes = []
                self._drag_move_candidate_instances = []
                if isinstance(graph_item, BlueprintNodeItem):
                    selected = self.selected_node_ids()
                    if graph_item.node.id in selected and len(selected) > 1:
                        self._drag_move_candidate_nodes = selected
                    else:
                        self._drag_move_candidate_nodes = [graph_item.node.id]
                elif isinstance(graph_item, SubBlueprintInstanceItem):
                    self._drag_move_candidate_instances = [graph_item.graph_object_id]
                self._move_history_started = False
            else:
                nearest_edge = self._nearest_edge_item_at(event.pos())
                if nearest_edge is not None:
                    self._clear_port_hover()
                    self._select_edge_item_from_pointer(
                        nearest_edge,
                        modifiers=event.modifiers(),
                    )
                    event.accept()
                    return
                if self._is_pan_gesture(event):
                    self._clear_port_hover()
                    self._begin_manual_pan(event)
                    event.accept()
                    return
                if self._is_blank_select_gesture(event):
                    self._clear_port_hover()
                    self._rubber_selecting = True
                    self.setDragMode(QGraphicsView.RubberBandDrag)
        elif self._is_pan_gesture(event):
            self._clear_port_hover()
            self._begin_manual_pan(event)
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._remember_canvas_pointer(event.pos())
        if self._manual_panning:
            self._performance.record_interaction_tick("pan")
            self._update_manual_pan(event)
            event.accept()
            return
        scene_pos = self.mapToScene(event.pos())
        if self._connect_drag:
            self._update_connect_drag(scene_pos)
            self._update_connect_target_hover(scene_pos, event.pos())
            event.accept()
            return

        if event.buttons() & Qt.LeftButton:
            self._performance.record_interaction_tick("drag")
            self._clear_port_hover()
            super().mouseMoveEvent(event)
            return

        self._update_port_hover(scene_pos, event.pos())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._remember_canvas_pointer(event.pos())
        if self._manual_panning and self._button_name(event.button()) == self.input_profile.pan_button:
            self._finish_manual_pan()
            event.accept()
            return

        if self._connect_drag and event.button() == Qt.LeftButton:
            self._finish_connect_drag(self.mapToScene(event.pos()), event.pos())
            self._clear_connect_target_hover()
            self._update_port_hover(self.mapToScene(event.pos()), event.pos())
            event.accept()
            return
        super().mouseReleaseEvent(event)

        if event.button() == Qt.LeftButton:
            if self._rubber_selecting:
                self._rubber_selecting = False
                self._apply_idle_drag_mode()
                self._emit_selection_summary()
            if self._drag_move_candidate_nodes:
                self._drag_move_candidate_nodes = []
                self._move_history_started = False
                self.node_move_end_requested.emit()
            if self._drag_move_candidate_instances:
                self._drag_move_candidate_instances = []
                self._move_history_started = False
                self.instance_move_end_requested.emit()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Space:
            self._space_pressed = True
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_selected()
            event.accept()
            return
        if event.key() == Qt.Key_A and (event.modifiers() & Qt.ControlModifier):
            self.select_all_nodes()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Space:
            self._space_pressed = False
        super().keyReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self._remember_canvas_pointer(event.pos())
        item = self.itemAt(event.pos())
        if item is None or isinstance(item, EdgeItem):
            nearest_edge = self._nearest_edge_item_at(event.pos())
            if nearest_edge is not None:
                self._select_edge_item_from_pointer(nearest_edge)
                menu = QMenu()
                delete_action = menu.addAction("删除连线")
                chosen = menu.exec(event.globalPos())
                if chosen == delete_action:
                    self.edge_delete_requested.emit(nearest_edge.edge.id)
                event.accept()
                return
        if item is not None:
            super().contextMenuEvent(event)
            return
        menu = QMenu()
        add_action = menu.addAction("添加节点...")
        create_group_action = menu.addAction("用选中节点创建分组")
        create_group_action.setEnabled(bool(self.selected_node_ids()))
        select_all_action = menu.addAction("全选图对象")
        menu.addSeparator()
        fit_action = menu.addAction("适配全图")
        entry_action = menu.addAction("回入口")
        chosen = menu.exec(event.globalPos())
        if chosen == add_action:
            scene_pos = self.mapToScene(event.pos())
            self.add_node_requested.emit(float(scene_pos.x()), float(scene_pos.y()))
        elif chosen == create_group_action:
            self.group_create_requested.emit(self.selected_node_ids())
        elif chosen == select_all_action:
            self.select_all_nodes()
        elif chosen == fit_action:
            self.fit_all()
        elif chosen == entry_action:
            self.focus_entry()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._clear_port_hover()
        self._clear_connect_target_hover()
        super().leaveEvent(event)

    def _set_expansive_scene_rect(self, center_hint: QPointF | None = None) -> None:
        """Keep the established pan gesture useful for empty and sparse graphs.

        This changes only the QGraphicsScene camera envelope.  It does not add a
        shortcut, graph item, layout fact or Blueprint field.  The envelope also
        includes the current camera centre so a graph rebuild cannot clamp a
        deliberately panned sparse workspace before view-state restoration.
        """

        visible_bounds = self.mapToScene(self.viewport().rect()).boundingRect()
        camera_center = (
            QPointF(center_hint)
            if center_hint is not None
            else visible_bounds.center()
        )
        visible_width = max(1.0, float(visible_bounds.width()))
        visible_height = max(1.0, float(visible_bounds.height()))
        envelope = QRectF(
            camera_center.x() - visible_width * 0.5,
            camera_center.y() - visible_height * 0.5,
            visible_width,
            visible_height,
        ).adjusted(
            -PAN_SCENE_PADDING,
            -PAN_SCENE_PADDING,
            PAN_SCENE_PADDING,
            PAN_SCENE_PADDING,
        )
        bounds_started = self._performance.begin()
        item_bounds = self.scene_obj.itemsBoundingRect()
        self._performance.end("items_bounding_rect", bounds_started)
        if item_bounds.isValid() and not item_bounds.isNull() and not item_bounds.isEmpty():
            envelope = envelope.united(
                item_bounds.adjusted(
                    -PAN_SCENE_PADDING,
                    -PAN_SCENE_PADDING,
                    PAN_SCENE_PADDING,
                    PAN_SCENE_PADDING,
                )
            )
        width = max(MIN_PAN_SCENE_WIDTH, float(envelope.width()))
        height = max(MIN_PAN_SCENE_HEIGHT, float(envelope.height()))
        center = envelope.center()
        self.scene_obj.setSceneRect(
            QRectF(
                center.x() - width * 0.5,
                center.y() - height * 0.5,
                width,
                height,
            )
        )

    def set_project(
        self,
        project: BlueprintV2Project,
        project_path: Optional[Path],
        registry: NodeRegistry,
        *,
        fit_view: bool = True,
        definition_overrides: dict[str, BlueprintV2Project] | None = None,
    ) -> None:
        self._project = project
        self._project_path = project_path
        self._registry = registry
        self._definition_overrides = dict(definition_overrides or {})
        self._rebuild_scene(fit_view=fit_view)

    def expanded_instance_ids(self) -> list[str]:
        return sorted(
            instance_id
            for instance_id in self._expanded_instance_ids
            if instance_id in self._instance_items
        )

    def is_instance_expanded(self, instance_id: str) -> bool:
        return str(instance_id or "") in self._expanded_instance_ids

    def shared_definition_instance_ids(self, instance_id: str) -> list[str]:
        """Return exact same-definition projections using formal resolved identity."""

        instance_key = str(instance_id or "")
        projection = self._instance_projections.get(instance_key)
        if projection is None or projection.definition_path is None:
            return []
        target_path = normalize_blueprint_path(projection.definition_path)
        target_document_id = str(projection.definition_document_id or "")
        result: list[str] = []
        for candidate_id, candidate in self._instance_projections.items():
            if candidate.definition_path is None:
                continue
            if normalize_blueprint_path(candidate.definition_path) != target_path:
                continue
            candidate_document_id = str(candidate.definition_document_id or "")
            if (
                target_document_id
                and candidate_document_id
                and candidate_document_id != target_document_id
            ):
                continue
            result.append(str(candidate_id))
        return sorted(result)

    def _set_shared_definition_focus(self, source_instance_id: str) -> list[str]:
        source = str(source_instance_id or "")
        peer_ids = self.shared_definition_instance_ids(source)
        peer_set = set(peer_ids)
        self._shared_definition_focus_instance_id = source if source in peer_set else ""
        peer_count = max(1, len(peer_ids))
        for instance_id, item in self._instance_items.items():
            item.set_shared_definition_emphasis(
                instance_id in peer_set,
                peer_count=peer_count,
                source=(instance_id == source and instance_id in peer_set),
            )
        self.viewport().update()
        return peer_ids

    def clear_shared_definition_focus(self) -> None:
        if not self._shared_definition_focus_instance_id:
            return
        self._shared_definition_focus_instance_id = ""
        for item in self._instance_items.values():
            item.set_shared_definition_emphasis(False)
        self.viewport().update()

    def _sync_materialized_child_item_maps(self) -> None:
        self._instance_child_node_items = {
            identity: child
            for instance_item in self._instance_items.values()
            for identity, child in instance_item.child_node_items.items()
        }
        self._instance_child_nested_items = {
            identity: child
            for instance_item in self._instance_items.values()
            for identity, child in instance_item.child_nested_instance_items.items()
        }
        self._instance_child_edge_items = {
            identity: child
            for instance_item in self._instance_items.values()
            for identity, child in instance_item.child_edge_items.items()
        }
        self._instance_binding_items = {
            identity: child
            for instance_item in self._instance_items.values()
            for identity, child in instance_item.interface_binding_items.items()
        }
        self._index_connection_edges()

    def _index_connection_edges(self) -> None:
        # An index over existing GraphicsItems, not another Blueprint graph.
        self._connection_edges_by_item = {}
        for edge in (*self._edge_items.values(), *self._instance_child_edge_items.values()):
            for endpoint in (edge.src_item, edge.dst_item):
                self._connection_edges_by_item.setdefault(endpoint, set()).add(edge)
        self._selected_connection_edges = set()
        self._connections_dimmed = not any(isinstance(i, (BlueprintNodeItem, SubBlueprintInstanceItem, InstanceChildObjectItem))
            for i in self.scene_obj.selectedItems())
        self._update_connection_selection()

    def _update_connection_selection(self) -> None:
        selected = [i for i in self.scene_obj.selectedItems() if isinstance(i, (BlueprintNodeItem, SubBlueprintInstanceItem, InstanceChildObjectItem))]
        adjacent = set().union(*(self._connection_edges_by_item.get(i, ()) for i in selected)) if selected else set()
        dimmed = bool(selected)
        changed = (set(self._edge_items.values()) | set(self._instance_child_edge_items.values())
                   if dimmed != self._connections_dimmed else self._selected_connection_edges ^ adjacent)
        for edge in changed:
            edge.set_selection_emphasis(edge in adjacent, dimmed)
        self._selected_connection_edges, self._connections_dimmed = adjacent, dimmed

    def set_instance_expanded(
        self,
        instance_id: str,
        expanded: bool,
        *,
        emit_signal: bool = True,
    ) -> bool:
        instance_key = str(instance_id or "")
        item = self._instance_items.get(instance_key)
        if item is None:
            return False

        next_expanded = bool(expanded)
        already = instance_key in self._expanded_instance_ids
        if already == next_expanded and item.expanded == next_expanded:
            return False

        if next_expanded:
            self._expanded_instance_ids.add(instance_key)
        else:
            self._expanded_instance_ids.discard(instance_key)

        expansion_started = self._performance.begin()
        geometry_changed = item.set_expanded(next_expanded)
        self._sync_materialized_child_item_maps()
        self._performance.increment("instance_expand" if next_expanded else "instance_collapse")
        self._performance.end("instance_materialization", expansion_started)
        if self._same_canvas_runtime_projection is not None:
            self.apply_same_canvas_runtime_projection(self._same_canvas_runtime_projection)
        if geometry_changed:
            self._set_expansive_scene_rect(
                self.mapToScene(self.viewport().rect().center())
            )
            self._update_all_edges()
        self.viewport().update()
        if emit_signal:
            self.instance_expansion_changed.emit(instance_key, next_expanded)
        return True

    def toggle_instance_expanded(self, instance_id: str) -> bool:
        instance_key = str(instance_id or "")
        return self.set_instance_expanded(
            instance_key,
            instance_key not in self._expanded_instance_ids,
        )

    def sync_project_node_position(
        self,
        node_id: str,
        x: float,
        y: float,
    ) -> bool:
        item = self._node_items.get(str(node_id or ""))
        if item is None:
            return False
        target = QPointF(float(x), float(y))
        if item.pos() == target:
            return False
        previous = item._suppress_move_notify
        item._suppress_move_notify = True
        try:
            item.setPos(target)
        finally:
            item._suppress_move_notify = previous
        self._update_all_edges()
        self._set_expansive_scene_rect(
            self.mapToScene(self.viewport().rect().center())
        )
        self.viewport().update()
        return True

    def sync_hierarchical_object_position(
        self,
        *,
        definition_path: str | Path,
        object_kind: str,
        object_id: str,
        x: float,
        y: float,
    ) -> int:
        target_path = normalize_blueprint_path(definition_path)
        if not target_path:
            return 0
        changed = 0
        for item in self._instance_items.values():
            projection_path = getattr(item.projection, "definition_path", None)
            if normalize_blueprint_path(projection_path) != target_path:
                continue
            if item.set_child_object_source_position(
                object_kind=str(object_kind),
                object_id=str(object_id),
                x=float(x),
                y=float(y),
            ):
                changed += 1
        if changed:
            self._sync_materialized_child_item_maps()
            self._set_expansive_scene_rect(
                self.mapToScene(self.viewport().rect().center())
            )
            self.viewport().update()
        return changed

    def select_hierarchical_object(
        self,
        address: HierarchicalAuthoringAddress,
    ) -> bool:
        for scene_item in self.scene_obj.selectedItems():
            scene_item.setSelected(False)
        item = self._instance_items.get(str(address.instance_path or ""))
        selected = bool(
            item is not None
            and item.select_child_object(address.hierarchical_id)
        )
        if selected:
            self._emit_selection_summary()
            # Programmatic restoration must complete the same typed child-selection
            # dispatch as a mouse press.  Otherwise the intermediate blank Scene
            # selection clears inline-history ownership and Ctrl+Y is routed to the
            # active parent document instead of the shared child definition.
            self._handle_child_object_selected(address)
        return selected

    def export_view_state(self) -> dict[str, object]:
        """Export editor-only viewport state without mutating Blueprint v2."""
        center = self.mapToScene(self.viewport().rect().center())
        scale = float(self.transform().m11() or 1.0)
        horizontal = self.horizontalScrollBar()
        vertical = self.verticalScrollBar()
        return {
            "scale": scale,
            "center_x": float(center.x()),
            "center_y": float(center.y()),
            "viewport_width": int(self.viewport().width()),
            "viewport_height": int(self.viewport().height()),
            "horizontal_scroll_value": int(horizontal.value()),
            "horizontal_scroll_minimum": int(horizontal.minimum()),
            "horizontal_scroll_maximum": int(horizontal.maximum()),
            "vertical_scroll_value": int(vertical.value()),
            "vertical_scroll_minimum": int(vertical.minimum()),
            "vertical_scroll_maximum": int(vertical.maximum()),
            "selected_node_ids": self.selected_node_ids(),
            "selected_instance_ids": self.selected_instance_ids(),
            "selected_edge_ids": self.selected_edge_ids(),
            "selected_group_id": (self.selected_group_ids()[0] if self.selected_group_ids() else ""),
            "expanded_instance_ids": self.expanded_instance_ids(),
        }

    def restore_view_state(self, state: dict[str, object] | None) -> None:
        """Restore zoom, centre and transient selection for this canvas only."""
        payload = dict(state or {})
        target_scale = max(
            MIN_CANVAS_SCALE,
            min(MAX_CANVAS_SCALE, float(payload.get("scale", 1.0) or 1.0)),
        )
        current_scale = float(self.transform().m11() or 1.0)
        if current_scale > 0 and current_scale != target_scale:
            # View-state restore is a continuity operation rather than an
            # incremental zoom gesture. Reapplying target/current can introduce
            # a one-ULP drift, so restore the saved scale directly.
            self.setTransform(QTransform.fromScale(target_scale, target_scale))
        target_center = QPointF(
            float(payload.get("center_x", 0.0) or 0.0),
            float(payload.get("center_y", 0.0) or 0.0),
        )
        if "expanded_instance_ids" in payload:
            expanded_ids = {
                str(item)
                for item in payload.get("expanded_instance_ids", []) or []
                if str(item) in self._instance_items
            }
        else:
            expanded_ids = {
                instance_id
                for instance_id in self._expanded_instance_ids
                if instance_id in self._instance_items
            }
        self._expanded_instance_ids = set(expanded_ids)
        for instance_id, item in self._instance_items.items():
            item.set_expanded(instance_id in expanded_ids)
        self._sync_materialized_child_item_maps()
        if self._same_canvas_runtime_projection is not None:
            self.apply_same_canvas_runtime_projection(self._same_canvas_runtime_projection)
        self._set_expansive_scene_rect(target_center)
        self.centerOn(target_center)
        same_viewport = (
            int(payload.get("viewport_width", -1) or -1) == self.viewport().width()
            and int(payload.get("viewport_height", -1) or -1) == self.viewport().height()
        )
        horizontal = self.horizontalScrollBar()
        vertical = self.verticalScrollBar()
        if (
            same_viewport
            and int(payload.get("horizontal_scroll_maximum", 0) or 0)
            > int(payload.get("horizontal_scroll_minimum", 0) or 0)
            and "horizontal_scroll_value" in payload
        ):
            horizontal.setValue(
                max(
                    horizontal.minimum(),
                    min(horizontal.maximum(), int(payload["horizontal_scroll_value"])),
                )
            )
        if (
            same_viewport
            and int(payload.get("vertical_scroll_maximum", 0) or 0)
            > int(payload.get("vertical_scroll_minimum", 0) or 0)
            and "vertical_scroll_value" in payload
        ):
            vertical.setValue(
                max(
                    vertical.minimum(),
                    min(vertical.maximum(), int(payload["vertical_scroll_value"])),
                )
            )
        node_ids = [str(item) for item in payload.get("selected_node_ids", []) or []]
        instance_ids = [str(item) for item in payload.get("selected_instance_ids", []) or []]
        edge_ids = [str(item) for item in payload.get("selected_edge_ids", []) or []]
        group_id = str(payload.get("selected_group_id", "") or "")
        for item in self.scene_obj.selectedItems():
            item.setSelected(False)
        for node_id in node_ids:
            item = self._node_items.get(node_id)
            if item is not None:
                item.setSelected(True)
        for instance_id in instance_ids:
            item = self._instance_items.get(instance_id)
            if item is not None:
                item.setSelected(True)
        for edge_id in edge_ids:
            item = self._edge_items.get(edge_id)
            if item is not None:
                item.setSelected(True)
        if group_id:
            item = self._group_items.get(group_id)
            if item is not None:
                item.setSelected(True)
        self._emit_selection_summary()
        self._refresh_semantic_detail_visibility(force=True)

    def focus_entry(self) -> None:
        if self._project and self._project.entry_node in self._node_items:
            self.centerOn(self._node_items[self._project.entry_node])

    def fit_all(self) -> None:
        bounds_started = self._performance.begin()
        rect = self.scene_obj.itemsBoundingRect().adjusted(-120, -120, 120, 120)
        self._performance.end("items_bounding_rect", bounds_started)
        if rect.isValid() and not rect.isEmpty():
            self.fitInView(rect, Qt.KeepAspectRatio)
        self._refresh_semantic_detail_visibility(force=True)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh_semantic_detail_visibility()

    def _remember_canvas_pointer(self, pos: QPoint) -> None:
        point = QPoint(pos)
        if self.viewport().rect().contains(point):
            self._last_valid_pointer_viewport_pos = point

    def last_valid_canvas_pointer_position(self) -> QPoint | None:
        if self._last_valid_pointer_viewport_pos is None:
            return None
        return QPoint(self._last_valid_pointer_viewport_pos)

    def suggest_new_node_position(
        self,
        viewport_pos: QPoint | None = None,
        *,
        center_node: bool = False,
    ) -> QPointF:
        anchor = QPoint(viewport_pos) if viewport_pos is not None else None
        if anchor is None or not self.viewport().rect().contains(anchor):
            anchor = self.last_valid_canvas_pointer_position()
        if anchor is None or not self.viewport().rect().contains(anchor):
            anchor = self.viewport().rect().center()
        scene_pos = self.mapToScene(anchor)
        if center_node:
            scene_pos = QPointF(scene_pos.x() - NODE_W * 0.5, scene_pos.y() - NODE_MIN_H * 0.5)
        return QPointF(
            round(scene_pos.x() / GRID_MINOR) * GRID_MINOR,
            round(scene_pos.y() / GRID_MINOR) * GRID_MINOR,
        )

    def selected_node_ids(self) -> list[str]:
        return [item.node.id for item in self.scene_obj.selectedItems() if isinstance(item, BlueprintNodeItem)]

    def selected_instance_ids(self) -> list[str]:
        return [
            item.graph_object_id
            for item in self.scene_obj.selectedItems()
            if isinstance(item, SubBlueprintInstanceItem)
        ]

    def instance_authoring_projections(self) -> dict[str, CanonicalInstanceAuthoringProjection]:
        return dict(self._instance_projections)

    def selected_edge_ids(self) -> list[str]:
        return [item.edge.id for item in self.scene_obj.selectedItems() if isinstance(item, EdgeItem)]

    def select_node(self, node_id: str, *, center: bool = True) -> None:
        item = self._node_items.get(node_id)
        with QSignalBlocker(self.scene_obj):
            for selected in self.scene_obj.selectedItems():
                selected.setSelected(False)
            if item:
                item.setSelected(True)
        self._handle_scene_selection_changed()
        if item:
            if center:
                self.centerOn(item)
            self._handle_node_selected(item.node)

    def select_instance(self, instance_id: str) -> None:
        for item in self.scene_obj.selectedItems():
            item.setSelected(False)
        item = self._instance_items.get(str(instance_id or ""))
        if item:
            item.setSelected(True)
            self.centerOn(item)
            self.instance_selected.emit(item.instance)

    def apply_product_run_view_model(self, view_model) -> SameCanvasRuntimeProjection:
        projection = build_same_canvas_runtime_projection(view_model)
        self.apply_same_canvas_runtime_projection(projection)
        return projection

    def apply_same_canvas_runtime_projection(self, projection: SameCanvasRuntimeProjection) -> None:
        self._same_canvas_runtime_projection = projection
        object_map = projection.object_map
        instance_map = projection.instance_map

        for node_id, item in self._node_items.items():
            decoration = object_map.get(node_id)
            item.set_runtime_state(
                decoration.state if decoration else "",
                decoration.badge if decoration else "",
            )
            item.set_runtime_fault_port(decoration.fault_port if decoration else "",
                decoration.fault_direction if decoration else "", decoration.fault_kind if decoration else "")
        for instance_id, item in self._instance_items.items():
            decoration = instance_map.get(instance_id) or object_map.get(instance_id)
            item.set_runtime_state(
                decoration.state if decoration else "",
                decoration.badge if decoration else "",
                decoration.detail if decoration else "",
            )
        for hierarchical_id, item in {**self._instance_child_node_items, **self._instance_child_nested_items}.items():
            decoration = object_map.get(hierarchical_id) or instance_map.get(hierarchical_id)
            if hasattr(item, "set_runtime_state"):
                item.set_runtime_state(
                    decoration.state if decoration else "",
                    decoration.badge if decoration else "",
                    decoration.detail if decoration else "",
                )

            if hasattr(item, "set_runtime_fault_port"):
                item.set_runtime_fault_port(decoration.fault_port if decoration else "",
                    decoration.fault_direction if decoration else "", decoration.fault_kind if decoration else "")

        routes = {}
        edge_states = {}
        for item in (*self._edge_items.values(), *self._instance_child_edge_items.values()):
            edge = item.edge if isinstance(item, EdgeItem) else item.source_edge
            source = edge.src_node if isinstance(item, EdgeItem) else item.src_item.hierarchical_id
            target = edge.dst_node if isinstance(item, EdgeItem) else item.dst_item.hierarchical_id
            routes.setdefault((source, target), []).append((item, edge))
            edge_states[item] = ""
        for decoration in projection.edge_decorations:
            candidates = routes.get((decoration.source_hierarchical_id, decoration.target_hierarchical_id), [])
            exact = [pair for pair in candidates if
                (not decoration.edge_id or pair[1].id == decoration.edge_id)
                and (not decoration.source_port or pair[1].src_port == decoration.source_port)
                and (not decoration.target_port or pair[1].dst_port == decoration.target_port)]
            # Node pairs alone never prove a fatal edge or disambiguate ports.
            if len(exact) == 1 and (decoration.state != "fatal" or decoration.edge_id or
                    (decoration.source_port and decoration.target_port)):
                item, edge = exact[0]
                if edge.enabled: edge_states[item] = (decoration.state if decoration.state not in {"failed", "fatal"} else
                    ("fatal" if decoration.state == "fatal" else "visited"))
        for item, state in edge_states.items():
            item.set_fault_context(bool(projection.fault_origin_hierarchical_id))
            item.set_runtime_state(state)
        self.viewport().update()

    def focus_runtime_port(self, node_id: str, port: str, direction: str) -> bool:
        item = self._node_items.get(node_id)
        if item is None:
            return False
        ports = item._input_ports if direction == "input" else item._output_ports
        if not any(p.name == port for p in ports):
            return False
        self.centerOn(item.port_scene_pos(port, direction))
        return True

    def clear_runtime_highlights(self) -> None:
        self._runtime_visited_nodes = []
        self._runtime_current_node = ""
        self._runtime_terminal_node = ""
        self._runtime_terminal_state = ""
        self._same_canvas_runtime_projection = None
        for item in self._node_items.values():
            item.set_runtime_state("", "")
            item.set_runtime_fault_port()
        for item in self._instance_items.values():
            item.set_runtime_state("", "", "")
        for item in {**self._instance_child_node_items, **self._instance_child_nested_items}.values():
            if hasattr(item, "set_runtime_state"):
                item.set_runtime_state("", "", "")
            if hasattr(item, "set_runtime_fault_port"):
                item.set_runtime_fault_port()
        for item in self._edge_items.values():
            item.set_runtime_state("")
            item.set_fault_context(False)
        for item in self._instance_child_edge_items.values():
            if hasattr(item, "set_runtime_state"):
                item.set_runtime_state("")
                item.set_fault_context(False)

    def mark_runtime_node_enter(self, node_id: str) -> None:
        node_id = str(node_id or "")
        if not node_id:
            return
        if node_id not in self._runtime_visited_nodes:
            self._runtime_visited_nodes.append(node_id)
        self._runtime_current_node = node_id
        self._runtime_terminal_node = ""
        self._runtime_terminal_state = ""
        self._apply_runtime_highlights()
        item = self._node_items.get(node_id)
        if item:
            self.centerOn(item)

    def mark_runtime_finished(self, visited: list[str] | tuple[str, ...], final_state: str = "completed") -> None:
        self._runtime_visited_nodes = [str(x) for x in (visited or []) if str(x or "")]
        self._runtime_current_node = ""
        self._runtime_terminal_state = str(final_state or "completed")
        self._runtime_terminal_node = self._runtime_visited_nodes[-1] if self._runtime_visited_nodes else ""
        self._apply_runtime_highlights()

    def _apply_runtime_highlights(self) -> None:
        if self._same_canvas_runtime_projection is not None:
            self.apply_same_canvas_runtime_projection(self._same_canvas_runtime_projection)
            return
        visited = set(self._runtime_visited_nodes)
        for node_id, item in self._node_items.items():
            if node_id == self._runtime_current_node:
                item.set_runtime_state("running", "▶ running")
            elif node_id == self._runtime_terminal_node and self._runtime_terminal_state in {"cancelled", "stopped"}:
                label = f"■ {self._runtime_terminal_state}"
                item.set_runtime_state("cancelled", label)
            elif node_id == self._runtime_terminal_node and self._runtime_terminal_state == "completed":
                item.set_runtime_state("final", "✓ final")
            elif node_id in visited:
                item.set_runtime_state("visited", "✓ visited")
            else:
                item.set_runtime_state("", "")

    def select_nodes(self, node_ids: list[str], *, center: bool = True) -> None:
        for item in self.scene_obj.selectedItems():
            item.setSelected(False)
        visible_items = []
        for node_id in node_ids:
            item = self._node_items.get(node_id)
            if item:
                item.setSelected(True)
                visible_items.append(item)
        if center and visible_items:
            rect = visible_items[0].sceneBoundingRect()
            for item in visible_items[1:]:
                rect = rect.united(item.sceneBoundingRect())
            self.centerOn(rect.center())
        self._emit_selection_summary()

    def select_edge(self, edge_id: str) -> None:
        for item in self.scene_obj.selectedItems():
            item.setSelected(False)
        item = self._edge_items.get(edge_id)
        if item:
            item.setSelected(True)
            self._handle_edge_selected(item.edge)

    def select_group(self, group_id: str, *, center: bool = True) -> None:
        for item in self.scene_obj.selectedItems():
            item.setSelected(False)
        item = self._group_items.get(group_id)
        if item:
            item.setSelected(True)
            if center:
                self.centerOn(item)
            self._handle_group_selected(item.group)

    def select_all_nodes(self) -> None:
        for item in self.scene_obj.selectedItems():
            item.setSelected(False)
        for item in self._node_items.values():
            item.setSelected(True)
        for item in self._instance_items.values():
            item.setSelected(True)
        self._emit_selection_summary()

    def selected_group_ids(self) -> list[str]:
        return [item.group.id for item in self.scene_obj.selectedItems() if isinstance(item, GroupItem)]

    def delete_selected(self) -> None:
        group_ids = self.selected_group_ids()
        if len(group_ids) == 1 and len(self.scene_obj.selectedItems()) == 1:
            self.group_delete_requested.emit(group_ids[0])
            return
        node_ids = self.selected_node_ids()
        instance_ids = self.selected_instance_ids()
        edge_ids = self.selected_edge_ids()
        if not node_ids and not instance_ids and not edge_ids:
            return
        total = len(node_ids) + len(instance_ids) + len(edge_ids)
        if total == 1:
            if node_ids:
                self.node_delete_requested.emit(node_ids[0])
                return
            if instance_ids:
                self.instance_delete_requested.emit(instance_ids[0])
                return
            if edge_ids:
                self.edge_delete_requested.emit(edge_ids[0])
                return
        if instance_ids:
            self.graph_objects_delete_requested.emit(node_ids, instance_ids, edge_ids)
            return
        self.nodes_edges_delete_requested.emit(node_ids, edge_ids)

    def _child_detail_object_item_at(self, view_pos) -> InstanceChildObjectItem | None:
        for item in self.items(view_pos):
            current = item
            while current is not None:
                if isinstance(current, InstanceChildObjectItem):
                    return current
                current = current.parentItem()
        return None

    def _graph_object_item_at(self, view_pos) -> BlueprintNodeItem | SubBlueprintInstanceItem | None:
        item = self.itemAt(view_pos)
        while item is not None:
            if isinstance(item, (BlueprintNodeItem, SubBlueprintInstanceItem)):
                return item
            item = item.parentItem()
        return None

    def _nearest_edge_item_at(
        self,
        view_pos,
        *,
        max_distance_px: float = EDGE_PICK_RADIUS_PX,
    ) -> EdgeItem | None:
        """Pick the visually nearest root edge instead of Qt item-stack order.

        All root EdgeItems intentionally share the same z value. In dense graphs
        several Bézier hit shapes can overlap one pointer position, so relying on
        QGraphicsScene.itemAt/items order makes a nearby but visually different
        edge win based on insertion/stacking order. Distance is measured in
        viewport pixels so the pick radius stays stable across canvas zoom.
        """

        if not self._edge_items:
            return None
        pointer_view = QPointF(float(view_pos.x()), float(view_pos.y()))
        scene_pos = self.mapToScene(view_pos)
        scale = max(
            MIN_CANVAS_SCALE,
            abs(float(self.transform().m11() or 1.0)),
        )
        radius_scene = float(max_distance_px) / scale

        best_item: EdgeItem | None = None
        best_key: tuple[float, str] | None = None
        viewport_transform = self.viewportTransform()
        for item in self._edge_items.values():
            if not item.isVisible():
                continue
            expanded_bounds = item.sceneBoundingRect().adjusted(
                -radius_scene,
                -radius_scene,
                radius_scene,
                radius_scene,
            )
            if not expanded_bounds.contains(scene_pos):
                continue
            scene_path = item.mapToScene(item.path())
            view_path = viewport_transform.map(scene_path)
            distance_px = _path_distance(view_path, pointer_view)
            if distance_px > float(max_distance_px):
                continue
            key = (float(distance_px), str(item.edge.id))
            if best_key is None or key < best_key:
                best_key = key
                best_item = item
        return best_item

    def _select_edge_item_from_pointer(
        self,
        item: EdgeItem,
        *,
        modifiers=Qt.NoModifier,
    ) -> None:
        additive = bool(modifiers & Qt.ControlModifier)
        was_selected = item.isSelected()
        if not additive:
            for selected in self.scene_obj.selectedItems():
                if selected is not item:
                    selected.setSelected(False)
            item.setSelected(True)
        else:
            item.setSelected(not was_selected)
        if item.isSelected():
            self._handle_edge_selected(item.edge)
        item.update_path()

    def _graph_item_by_id(self, object_id: str) -> BlueprintNodeItem | SubBlueprintInstanceItem | None:
        return self._node_items.get(object_id) or self._instance_items.get(object_id)

    def _hit_any_port(self, scene_pos: QPointF, view_pos, direction: Optional[str] = None) -> Optional[PortHit]:
        graph_item = self._graph_object_item_at(view_pos)
        if not graph_item:
            return None
        return graph_item.hit_port(scene_pos, direction)

    def _clear_node_hover_marks(self) -> None:
        for item in tuple(self._node_items.values()) + tuple(self._instance_items.values()):
            item.set_hover_port(None, None)

    def _clear_connect_target_marks(self) -> None:
        for item in tuple(self._node_items.values()) + tuple(self._instance_items.values()):
            item.set_connect_target_port(None, None)

    def _clear_port_hover(self) -> None:
        if self._hover_hit is not None:
            self._hover_hit = None
            self._clear_node_hover_marks()
            self.viewport().unsetCursor()
            self.port_hovered.emit("")

    def _clear_connect_target_hover(self) -> None:
        if self._connect_target_hit is not None:
            self._connect_target_hit = None
            self._clear_connect_target_marks()

    def _update_port_hover(self, scene_pos: QPointF, view_pos) -> None:
        hit = self._hit_any_port(scene_pos, view_pos)
        if hit == self._hover_hit:
            return
        self._hover_hit = hit
        self._clear_node_hover_marks()
        if not hit:
            self.viewport().unsetCursor()
            self.port_hovered.emit("")
            return

        item = self._graph_item_by_id(hit.node_id)
        if item:
            item.set_hover_port(hit.direction, hit.port_name)

        if hit.direction == "output":
            if hit.authoring_role in {"connectable", "connectable_optional"}:
                self.viewport().setCursor(Qt.CrossCursor)
                self.port_hovered.emit(f"输出端口：{hit.node_id}.{hit.port_name} ({hit.layer}/{hit.port_type})，按住拖拽可创建连线")
            else:
                self.viewport().setCursor(Qt.ForbiddenCursor)
                self.port_hovered.emit(
                    f"输出端口：{hit.node_id}.{hit.port_name} ({hit.layer}/{hit.port_type})，"
                    f"角色={hit.authoring_role}，仅观察/诊断或已弃用"
                )
        else:
            self.viewport().setCursor(Qt.PointingHandCursor)
            self.port_hovered.emit(f"输入端口：{hit.node_id}.{hit.port_name} ({hit.layer}/{hit.port_type})，可接收同层级输出")

    def _update_connect_target_hover(self, scene_pos: QPointF, view_pos) -> None:
        hit = self._hit_any_port(scene_pos, view_pos, "input")
        if hit == self._connect_target_hit:
            return
        self._connect_target_hit = hit
        self._clear_connect_target_marks()
        if not hit:
            self.port_hovered.emit("松开到输入端口可创建连线")
            return
        item = self._graph_item_by_id(hit.node_id)
        if item:
            item.set_connect_target_port(hit.direction, hit.port_name)
        if hit.authoring_role not in {"connectable", "connectable_optional"}:
            self.port_hovered.emit(
                f"目标端口：{hit.node_id}.{hit.port_name}，角色={hit.authoring_role}，不能接收新连线"
            )
        elif self._connect_drag and self._connect_drag.source.layer != hit.layer:
            self.port_hovered.emit(
                f"目标端口：{hit.node_id}.{hit.port_name} ({hit.layer}/{hit.port_type})，层级不匹配"
            )
        elif self._connect_drag and not port_type_compatible(
            self._connect_drag.source.port_type,
            hit.port_type,
            source_policy=self._connect_drag.source.type_policy,
        ):
            self.port_hovered.emit(
                f"目标端口：{hit.node_id}.{hit.port_name} ({hit.layer}/{hit.port_type})，类型不匹配"
            )
        else:
            self.port_hovered.emit(f"目标端口：{hit.node_id}.{hit.port_name}，松开创建连线")

    def _begin_connect_drag(self, source: PortHit) -> None:
        pen = QPen(_edge_color(source.layer), 2.0)
        pen.setStyle(Qt.DashLine)
        pen.setCapStyle(Qt.RoundCap)
        temp = QGraphicsPathItem()
        temp.setZValue(-5)
        temp.setPen(pen)
        self.scene_obj.addItem(temp)
        self._connect_drag = ConnectDragState(source=source, temp_item=temp)
        self.setDragMode(QGraphicsView.NoDrag)
        self.viewport().setCursor(Qt.CrossCursor)
        self._clear_port_hover()
        self._update_connect_drag(source.scene_pos)
        self.port_hovered.emit(f"正在连接：{source.node_id}.{source.port_name} ({source.layer}/{source.port_type}) → 输入端口")

    def _update_connect_drag(self, current: QPointF) -> None:
        if not self._connect_drag:
            return
        start = self._connect_drag.source.scene_pos
        self._connect_drag.temp_item.setPath(EdgeItem._make_path(start, current))

    def _finish_connect_drag(self, scene_pos: QPointF, view_pos) -> None:
        drag = self._connect_drag
        self._connect_drag = None
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.viewport().unsetCursor()
        if drag:
            self.scene_obj.removeItem(drag.temp_item)

        if not drag:
            return
        graph_item = self._graph_object_item_at(view_pos)
        if not graph_item:
            self.connect_blank_requested.emit(drag.source, float(scene_pos.x()), float(scene_pos.y()))
            return
        target = graph_item.hit_port(scene_pos, "input")
        if not target:
            self.connect_failed.emit("连接失败：请松到输入端口，或拖到空白处创建兼容节点。")
            return
        self.edge_create_requested.emit(drag.source, target)


    def _connection_badges_for_node(self, node: BlueprintV2Node, spec: Optional[NodeSpec]) -> list[str]:
        if not self._project or spec is None:
            return []
        badges: list[str] = []
        incoming_by_port: dict[str, list[BlueprintV2Edge]] = {}
        for edge in self._project.edges:
            if not edge.enabled or edge.dst_node != node.id:
                continue
            incoming_by_port.setdefault(edge.dst_port, []).append(edge)
        for port in spec.inputs:
            edges = incoming_by_port.get(port.name, [])
            if not getattr(port, "multiple", False) and not (node.spec in {"vision.multi_template_match", "vision.wait_multi_template_match", "watcher.multi_template_match"} and port.name == "templates"):
                continue
            if port.name == "templates":
                inline = node.params.get("templates", [])
                try:
                    inline_count = len(inline) if isinstance(inline, list) else 0
                except Exception:
                    inline_count = 0
                label = f"templates: {len(edges)} connected"
                if inline_count:
                    label += f" + {inline_count} inline"
                if getattr(port, "multiple", False):
                    label += " [多输入]"
                badges.append(label)
            elif edges:
                suffix = " [多输入]" if getattr(port, "multiple", False) else ""
                badges.append(f"{port.name}: {len(edges)} connected{suffix}")
        if node.spec in {"vision.multi_template_match", "vision.wait_multi_template_match", "watcher.multi_template_match"}:
            mode = str(node.params.get("selection_mode", "priority_then_score") or "priority_then_score")
            badges.append(f"mode: {mode}")
        return badges


    def _resource_display_for_node(self, node: BlueprintV2Node) -> tuple[str, str]:
        if not self._project or not node.spec.startswith("resource."):
            return "", ""
        resource_id = str(node.params.get("resource_id", "") or "")
        if not resource_id:
            return "", "未绑定资源"
        resource = next((item for item in self._project.resources if item.id == resource_id), None)
        if resource is None:
            return resource_id, f"资源未找到：{resource_id}"
        display_name = resource.name or resource.id
        tooltip_lines = [
            f"资源名称: {resource.name or '-'}",
            f"资源 ID: {resource.id}",
            f"类型: {resource.resource_type}",
        ]
        value = resource.value if isinstance(resource.value, dict) else {}
        if "path" in value:
            tooltip_lines.append(f"path: {value.get('path')}")
        elif "source_type" in value:
            tooltip_lines.append(f"source_type: {value.get('source_type')}")
        elif "points" in value:
            try:
                tooltip_lines.append(f"points: {len(value.get('points') or [])}")
            except Exception:
                tooltip_lines.append("points: ?")
        return display_name, "\\n".join(tooltip_lines)

    def refresh_open_definition_projections(
        self,
        *,
        definition_overrides: dict[str, BlueprintV2Project] | None = None,
    ) -> list[str]:
        """Refresh every root instance in-place from the current open definitions.

        Nested definition edits can affect a grandchild materialized inside a root
        instance. Re-materializing the root instance items keeps one Scene and the
        exact camera/selection facts while updating the whole canonical child tree.
        """
        if not self._project or not self._registry:
            return []
        if definition_overrides is not None:
            self._definition_overrides = dict(definition_overrides)
        previous = dict(self._instance_projections)
        projections = project_canonical_instances_for_authoring(
            self._project,
            self._registry,
            source_path=self._project_path,
            definition_overrides=self._definition_overrides,
            previous_projections=previous,
        )
        refreshed: list[str] = []
        for instance_id, item in self._instance_items.items():
            projection = projections.get(instance_id)
            if projection is None:
                continue
            was_selected = bool(item.isSelected())
            item.refresh_projection(projection)
            item.setSelected(was_selected)
            refreshed.append(instance_id)
        self._instance_projections = projections
        if refreshed:
            if self._shared_definition_focus_instance_id:
                self._set_shared_definition_focus(self._shared_definition_focus_instance_id)
            self._refresh_semantic_detail_visibility(force=True)
            self._update_all_edges()
            self._set_expansive_scene_rect(self.mapToScene(self.viewport().rect().center()))
            self.viewport().update()
        return refreshed

    def refresh_child_definition_projection(
        self,
        definition_path: str | Path,
        *,
        definition_overrides: dict[str, BlueprintV2Project] | None = None,
    ) -> list[str]:
        """Refresh matching instance items in-place without changing Scene or camera."""
        if not self._project or not self._registry:
            return []
        if definition_overrides is not None:
            self._definition_overrides = dict(definition_overrides)
        previous = dict(self._instance_projections)
        projections = project_canonical_instances_for_authoring(
            self._project,
            self._registry,
            source_path=self._project_path,
            definition_overrides=self._definition_overrides,
            previous_projections=previous,
        )
        target = str(Path(definition_path).resolve(strict=False)).replace("\\", "/").casefold()
        refreshed: list[str] = []
        for instance_id, item in self._instance_items.items():
            projection = projections.get(instance_id)
            if projection is None or projection.definition_path is None:
                continue
            candidate = str(Path(projection.definition_path).resolve(strict=False)).replace("\\", "/").casefold()
            if candidate != target:
                continue
            item.refresh_projection(projection)
            refreshed.append(instance_id)
        self._instance_projections = projections
        if refreshed:
            if self._shared_definition_focus_instance_id:
                self._set_shared_definition_focus(self._shared_definition_focus_instance_id)
            self._refresh_semantic_detail_visibility(force=True)
            self._update_all_edges()
            self._set_expansive_scene_rect(self.mapToScene(self.viewport().rect().center()))
            self.viewport().update()
        return refreshed

    def semantic_detail_level(self) -> str:
        return self._semantic_detail_level

    def materialized_child_node_ids(self) -> list[str]:
        return sorted(self._instance_child_node_items)

    def visible_child_node_ids(self) -> list[str]:
        return sorted(
            identity
            for identity, item in self._instance_child_node_items.items()
            if item.isVisible()
        )

    def canonical_interface_gateway_directions(self) -> list[str]:
        return sorted(self._interface_gateway_projection.gateway_items)

    def canonical_interface_binding_guide_ids(self) -> list[str]:
        return sorted(self._interface_gateway_projection.binding_items)

    def materialized_child_edge_ids(self) -> list[str]:
        return sorted(self._instance_child_edge_items)

    def _refresh_semantic_detail_visibility(self, force: bool = False) -> None:
        refresh_started = self._performance.begin()
        self._performance.increment("semantic_refresh_requests")
        if self._refreshing_semantic_detail or not self._instance_items:
            self._performance.increment("semantic_refresh_skipped")
            self._performance.end("semantic_refresh", refresh_started)
            return
        self._refreshing_semantic_detail = True
        try:
            scale = float(self.transform().m11() or 1.0)
            next_level = semantic_detail_level_for_scale(
                self._semantic_detail_level,
                scale,
            )
            level_changed = next_level != self._semantic_detail_level
            self._semantic_detail_level = next_level
            geometry_changed = False
            for item in self._instance_items.values():
                geometry_changed = item.set_semantic_detail_level(next_level) or geometry_changed

            self._sync_materialized_child_item_maps()
            if self._same_canvas_runtime_projection is not None:
                self.apply_same_canvas_runtime_projection(self._same_canvas_runtime_projection)
            if geometry_changed:
                self._set_expansive_scene_rect()
                self._update_all_edges()
            if force or level_changed or geometry_changed:
                self.viewport().update()
        finally:
            self._refreshing_semantic_detail = False
            self._performance.end("semantic_refresh", refresh_started)

    def _rebuild_scene(self, *, fit_view: bool = True) -> None:
        camera_center_before_rebuild = self.mapToScene(self.viewport().rect().center())
        previous_instance_projections = dict(self._instance_projections)
        self._rebuilding_scene = True
        self._interface_gateway_projection.clear()
        self.scene_obj.clear()
        self._node_items.clear()
        self._instance_items.clear()
        self._instance_projections.clear()
        self._instance_child_node_items.clear()
        self._instance_child_nested_items.clear()
        self._instance_child_edge_items.clear()
        self._instance_binding_items.clear()
        self._semantic_detail_level = DETAIL_LEVEL_MEDIUM
        self._edge_items.clear()
        self._connection_edges_by_item.clear()
        self._selected_connection_edges.clear()
        self._connections_dimmed = False
        self._group_items.clear()
        self._connect_drag = None
        self._hover_hit = None
        self._connect_target_hit = None
        if not self._project or not self._registry:
            self._set_expansive_scene_rect(camera_center_before_rebuild)
            self._rebuilding_scene = False
            return

        # Group / frame boxes first
        for group in self._project.groups:
            item = GroupItem(
                group,
                self._handle_group_selected,
                self._handle_group_moved,
                self.group_delete_requested.emit,
            )
            self.scene_obj.addItem(item)
            self._group_items[group.id] = item

        self._instance_projections = project_canonical_instances_for_authoring(
            self._project,
            self._registry,
            source_path=self._project_path,
            definition_overrides=self._definition_overrides,
            previous_projections=previous_instance_projections,
        )

        # Canonical SubBlueprint instances are ordinary graph objects on this same Scene.
        for instance in self._project.subblueprint_instances:
            projection = self._instance_projections.get(str(instance.instance_id or ""))
            if projection is None:
                continue
            item = SubBlueprintInstanceItem(
                projection,
                self._registry,
                self._handle_instance_selected,
                self._handle_instance_moved,
                self.toggle_instance_expanded,
                self.instance_activated.emit,
                self._handle_child_object_selected,
                self._handle_child_object_move_begin,
                self._handle_child_object_moved,
                self._handle_child_object_move_end,
                self._handle_detail_offset_move_begin,
                self._handle_detail_offset_moved,
                self._handle_detail_offset_move_end,
                self.instance_inline_detail_offset_edit_requested.emit,
                self.instance_repin_requested.emit,
                self.instance_detach_definition_requested.emit,
                self._handle_child_geometry_changed,
            )
            self.scene_obj.addItem(item)
            self._instance_items[projection.instance_id] = item
            item.set_expanded(
                projection.instance_id in self._expanded_instance_ids
            )

        # Nodes
        for node in self._project.nodes:
            spec = _safe_spec(self._registry, node.spec)
            resource_display_name, resource_tooltip = self._resource_display_for_node(node)
            item = BlueprintNodeItem(
                node,
                spec,
                self._handle_node_selected,
                self._handle_node_moved,
                self.node_delete_requested.emit,
                self.node_duplicate_requested.emit,
                self.node_set_entry_requested.emit,
                resource_display_name,
                resource_tooltip,
                self._connection_badges_for_node(node, spec),
            )
            self.scene_obj.addItem(item)
            self._node_items[node.id] = item

        # The canonical Inputs / Outputs boundary is a read-only authoring
        # projection of BlueprintInterfaceDefinition, never an executable node.
        self._interface_gateway_projection.rebuild(self._project, self._node_items)

        # Edges
        for edge in self._project.edges:
            src = self._graph_item_by_id(edge.src_node)
            dst = self._graph_item_by_id(edge.dst_node)
            if not src or not dst:
                continue
            item = EdgeItem(edge, src, dst, self._handle_edge_selected, self.edge_delete_requested.emit)
            self.scene_obj.addItem(item)
            self._edge_items[edge.id] = item

        self._expanded_instance_ids.intersection_update(self._instance_items)
        self._sync_materialized_child_item_maps()

        self._set_expansive_scene_rect(camera_center_before_rebuild)
        if self._shared_definition_focus_instance_id in self._instance_items:
            self._set_shared_definition_focus(self._shared_definition_focus_instance_id)
        else:
            self.clear_shared_definition_focus()
        self._apply_runtime_highlights()
        self._rebuilding_scene = False
        self._index_connection_edges()
        if fit_view:
            self.fit_all()
        else:
            self._refresh_semantic_detail_visibility(force=True)
        self._emit_selection_summary()

    def _update_all_edges(self) -> None:
        started = self._performance.begin()
        self._performance.increment("edge_geometry_refreshes")
        self._performance.increment("edge_geometry_items", len(self._edge_items))
        for item in self._edge_items.values():
            item.update_path()
        self._interface_gateway_projection.update_geometry(self._node_items)
        self._performance.end("edge_geometry_refresh", started)

    def _handle_group_selected(self, group: BlueprintV2Group) -> None:
        selected = [
            item.group.id
            for item in self.scene_obj.selectedItems()
            if isinstance(item, GroupItem)
        ]
        if selected == [group.id]:
            self.group_selected.emit(group)

    def _handle_group_moved(self, group_id: str, pos: QPointF) -> None:
        if not self._project:
            return
        group = next((item for item in self._project.groups if item.id == group_id), None)
        if group is None:
            return
        dx = float(pos.x() - group.position.x)
        dy = float(pos.y() - group.position.y)
        if abs(dx) < 0.01 and abs(dy) < 0.01:
            return

        self._suppress_node_moved = True
        self._suppress_instance_moved = True
        try:
            for object_id in group.node_ids:
                item = self._node_items.get(object_id) or self._instance_items.get(object_id)
                if item:
                    item.setPos(item.pos() + QPointF(dx, dy))
            self._update_all_edges()
        finally:
            self._suppress_node_moved = False
            self._suppress_instance_moved = False

        self.group_moved.emit(group_id, float(pos.x()), float(pos.y()), dx, dy, list(group.node_ids))

    def _handle_node_selected(self, node: BlueprintV2Node) -> None:
        if (
            self.selected_node_ids() == [node.id]
            and not self.selected_edge_ids()
            and not self.selected_instance_ids()
        ):
            self.node_selected.emit(node)

    def _handle_instance_selected(self, instance) -> None:
        instance_id = str(getattr(instance, "instance_id", "") or "")
        if (
            self.selected_instance_ids() == [instance_id]
            and not self.selected_node_ids()
            and not self.selected_edge_ids()
        ):
            self.instance_selected.emit(instance)

    def _handle_child_object_selected(self, address: HierarchicalAuthoringAddress) -> None:
        self._set_shared_definition_focus(str(address.instance_path or ""))
        selected_children = [
            item.address
            for item in self.scene_obj.selectedItems()
            if isinstance(item, InstanceChildObjectItem)
        ]
        if selected_children == [address]:
            self.child_object_selected.emit(address)

    def _handle_child_object_move_begin(self, address: HierarchicalAuthoringAddress) -> None:
        self._set_shared_definition_focus(str(address.instance_path or ""))
        self.child_object_move_begin_requested.emit(address)

    def _handle_child_object_moved(
        self,
        address: HierarchicalAuthoringAddress,
        source_pos: QPointF,
    ) -> None:
        self._set_expansive_scene_rect(
            self.mapToScene(self.viewport().rect().center())
        )
        self.viewport().update()
        self.child_object_moved.emit(
            address,
            float(source_pos.x()),
            float(source_pos.y()),
        )

    def _handle_child_object_move_end(self, address: HierarchicalAuthoringAddress) -> None:
        self.child_object_move_end_requested.emit(address)

    def _handle_detail_offset_move_begin(self, instance_id: str) -> None:
        self._set_shared_definition_focus(str(instance_id or ""))
        self.instance_inline_detail_offset_move_begin_requested.emit(str(instance_id or ""))

    def _handle_detail_offset_moved(self, instance_id: str, offset: QPointF) -> None:
        self._set_expansive_scene_rect(
            self.mapToScene(self.viewport().rect().center())
        )
        self.viewport().update()
        self.instance_inline_detail_offset_moved.emit(
            str(instance_id or ""),
            float(offset.x()),
            float(offset.y()),
        )

    def _handle_detail_offset_move_end(self, instance_id: str) -> None:
        self.instance_inline_detail_offset_move_end_requested.emit(str(instance_id or ""))

    def _handle_child_geometry_changed(self) -> None:
        self._set_expansive_scene_rect(
            self.mapToScene(self.viewport().rect().center())
        )
        self.viewport().update()

    def _handle_instance_moved(self, instance_id: str, pos: QPointF) -> None:
        if self._suppress_instance_moved:
            self._update_all_edges()
            return
        if self._drag_move_candidate_instances and not self._move_history_started:
            self._move_history_started = True
            self.instance_move_begin_requested.emit(str(instance_id))
        self._update_all_edges()
        self.instance_moved.emit(str(instance_id), float(pos.x()), float(pos.y()))

    def _handle_edge_selected(self, edge: BlueprintV2Edge) -> None:
        if (
            self.selected_edge_ids() == [edge.id]
            and not self.selected_node_ids()
            and not self.selected_instance_ids()
        ):
            self.edge_selected.emit(edge)

    def _handle_scene_selection_changed(self) -> None:
        if self._rebuilding_scene:
            return
        self._update_connection_selection()
        # This signal owns only the aggregate selection summary. Typed single-
        # object dispatch remains with the item callback after QGraphicsScene has
        # completed its selection mutation. Emitting typed selections here as
        # well used to rebuild Details/Unified Inspector twice per mouse press.
        self._emit_selection_summary()
        selected_items = self.scene_obj.selectedItems()
        if not any(isinstance(item, InstanceChildObjectItem) for item in selected_items):
            self.clear_shared_definition_focus()
        if not selected_items:
            self.child_object_selected.emit(None)

    def _emit_selection_summary(self) -> None:
        self.selected_items_changed.emit(self.selected_node_ids(), self.selected_edge_ids())
        self.instance_selection_changed.emit(self.selected_instance_ids())

    def _handle_node_moved(self, node_id: str, pos: QPointF) -> None:
        if self._suppress_node_moved:
            self._update_all_edges()
            return
        if self._drag_move_candidate_nodes and not self._move_history_started:
            self._move_history_started = True
            self.node_move_begin_requested.emit(list(self._drag_move_candidate_nodes))
        self._update_all_edges()
        self.node_moved.emit(node_id, float(pos.x()), float(pos.y()))
