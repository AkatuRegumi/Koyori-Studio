from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QStyleOptionGraphicsItem

from automation_studio.hierarchical_authoring_address import HierarchicalAuthoringAddress
from automation_studio.instance_child_detail_projection import (
    CanonicalInstanceChildDetailProjection,
    DETAIL_LEVEL_NEAR,
    DETAIL_LEVEL_VERY_NEAR,
    InstanceChildObjectProjection,
)
from automation_studio.nodes import NodeRegistry, PortSpec
from automation_studio.ui_qt.canvas.edge_routing import (
    EDGE_DISPLAY_MODE_ALL,
    EDGE_DISPLAY_MODE_DIM_RESOURCES,
    EDGE_DISPLAY_MODE_SELECTED_ONLY,
    EDGE_DISPLAY_MODES,
    EDGE_ROUTING_BEZIER,
    EDGE_ROUTING_STYLES,
    build_binding_guide_path,
    build_edge_path,
    edge_waypoints,
)

CHILD_OBJECT_W = 196.0
CHILD_PORT_R = 3.5
CHILD_PORT_ROW = 16.0
CHILD_PORT_TOP = 46.0
DETAIL_HEADER_HEIGHT = 32.0

_KIND_COLOR = {
    "exec": QColor("#3fb950"),
    "resource": QColor("#a371f7"),
    "data": QColor("#58a6ff"),
    "event": QColor("#f0883e"),
}


def _edge_color(kind: str) -> QColor:
    return _KIND_COLOR.get(str(kind or ""), QColor("#8b949e"))


def paint_lod_connection(item: QGraphicsPathItem, painter: QPainter) -> None:
    # A Scene is shared with the minimap: derive device width per paint/view,
    # never store one camera's zoom in the shared EdgeItem or change its path.
    lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(painter.worldTransform())
    factor = max(1.0 / 3.6, min(1.0, lod))
    pen = QPen(item.pen())
    pen.setWidthF(max(0.6, pen.widthF() * factor))
    pen.setCosmetic(True)  # Applied after LOD, so overview highlights stay >= 1px.
    painter.setPen(pen)
    painter.setBrush(item.brush())
    painter.drawPath(item.path())


def paint_runtime_fault_port(item, painter: QPainter, point: QPointF, direction: str, name: str, radius: float) -> None:
    if getattr(item, "_runtime_fault_port", ())[:2] != (direction, name):
        return
    kind = item._runtime_fault_port[2]
    lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(painter.worldTransform())
    pen = QPen(QColor("#f59e0b" if kind == "ROUTE_TERMINATED" else "#ff334f"),
        max(1.0, 2.4 * min(1.0, lod)))
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.drawEllipse(point, radius + 3.0, radius + 3.0)


def _port_label(port: PortSpec) -> str:
    label = str(port.label or port.name)
    if bool(getattr(port, "multiple", False)):
        label += "*"
    role = str(getattr(port, "authoring_role", "connectable") or "connectable")
    suffix = {
        "terminal_observable": " [只读]",
        "diagnostic_only": " [诊断]",
        "receipt_or_result_terminal": " [结果]",
    }.get(role, "")
    return label + suffix


class InstanceChildObjectItem(QGraphicsItem):
    """Child object rendered through a parent instance in the same Scene.

    Ordinary child nodes are live layout-authoring objects in Revision B. Nested
    child instances remain selectable/read-only until recursive inline authoring is
    admitted by a later phase.
    """

    def __init__(
        self,
        projection: InstanceChildObjectProjection,
        registry: NodeRegistry,
        *,
        address: HierarchicalAuthoringAddress,
        on_selected: Callable[[HierarchicalAuthoringAddress], None],
        on_move_begin: Callable[[HierarchicalAuthoringAddress], None],
        on_moved: Callable[[HierarchicalAuthoringAddress, QPointF], None],
        on_move_end: Callable[[HierarchicalAuthoringAddress], None],
        on_position_changing: Callable[[], None],
        on_geometry_changed: Callable[[], None],
        parent: QGraphicsItem,
    ) -> None:
        super().__init__(parent)
        self.projection = projection
        self.address = address
        self.hierarchical_id = projection.hierarchical_id
        self.source_object_id = projection.source_object_id
        self.object_kind = projection.object_kind
        self._on_selected = on_selected
        self._on_move_begin = on_move_begin
        self._on_position_changing = on_position_changing
        self._on_moved = on_moved
        self._on_move_end = on_move_end
        self._on_position_changing = on_position_changing
        self._on_geometry_changed = on_geometry_changed
        self._origin = QPointF(
            float(projection.local_x) - float(projection.source_x),
            float(projection.local_y) - float(projection.source_y),
        )
        self._suppress_move_notify = True
        self._drag_active = False
        self._drag_changed = False
        self._detail_level = DETAIL_LEVEL_NEAR
        self._params: dict[str, object] = {}
        self._runtime_state: str = ""
        self._runtime_badge: str = ""
        self._runtime_detail: str = ""

        if projection.object_kind == "node" and projection.node is not None:
            node = projection.node
            self.title = str(node.title or node.id)
            self.subtitle = str(node.spec)
            self._params = dict(node.params or {})
            try:
                spec = registry.get(str(node.spec))
            except Exception:
                spec = None
            self._input_ports = list(spec.inputs) if spec is not None else []
            self._output_ports = list(spec.outputs) if spec is not None else []
            self._accent = QColor("#58a6ff")
        else:
            nested = projection.nested_projection
            instance = projection.instance
            self.title = (
                str(nested.display_name)
                if nested is not None
                else str(instance.instance_id if instance is not None else projection.source_object_id)
            )
            definition = (
                nested.definition_document_id
                if nested is not None
                else str(instance.resolved_definition_document_id if instance is not None else "")
            )
            self.subtitle = f"nested instance · {definition or 'unresolved'}"
            self._input_ports = list(nested.input_ports) if nested is not None else []
            self._output_ports = list(nested.output_ports) if nested is not None else []
            self._accent = QColor("#14b8a6") if nested is not None and nested.resolved else QColor("#f85149")

        self._height = max(
            78.0,
            CHILD_PORT_TOP
            + max(len(self._input_ports), len(self._output_ports), 1) * CHILD_PORT_ROW
            + 22.0,
        )
        self.setPos(float(projection.local_x), float(projection.local_y))
        self._suppress_move_notify = False
        self.setAcceptedMouseButtons(Qt.LeftButton | Qt.RightButton)
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.ItemIsMovable, bool(address.editable_in_revision_b))
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, bool(address.editable_in_revision_b))
        self.setZValue(12.0)
        authoring_line = (
            "Live child-node layout authoring; drag writes to the owning child BlueprintDocument."
            if address.editable_in_revision_b
            else "Nested child instance is selectable but remains read-only in Revision B."
        )
        self.setToolTip(
            "\n".join(
                (
                    f"Hierarchical identity: {self.hierarchical_id}",
                    f"Definition: {address.definition_document_id or address.definition_path}",
                    f"Source object: {self.source_object_id}",
                    f"Source position: ({projection.source_x:g}, {projection.source_y:g})",
                    f"Kind: {self.object_kind}",
                    authoring_line,
                )
            )
        )

    def source_position(self) -> QPointF:
        return QPointF(self.pos() - self._origin)

    def projection_origin(self) -> QPointF:
        return QPointF(self._origin)

    def set_source_position(self, x: float, y: float, *, notify: bool = False) -> bool:
        target = self._origin + QPointF(float(x), float(y))
        if self.pos() == target:
            return False
        previous = self._suppress_move_notify
        self._suppress_move_notify = not bool(notify)
        try:
            self.setPos(target)
        finally:
            self._suppress_move_notify = previous
        return True

    def translate_projection_origin(self, dx: float, dy: float) -> bool:
        """Move the whole inline detail without changing child source position."""

        delta = QPointF(float(dx), float(dy))
        if delta == QPointF():
            return False
        previous = self._suppress_move_notify
        self._suppress_move_notify = True
        try:
            self._origin = QPointF(self._origin + delta)
            self.setPos(self.pos() + delta)
        finally:
            self._suppress_move_notify = previous
        return True

    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)
        self._on_selected(self.address)
        if event.button() == Qt.LeftButton and self.address.editable_in_revision_b:
            self._drag_active = True
            self._drag_changed = False
            self._on_move_begin(self.address)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and self._drag_active:
            self._drag_active = False
            self._on_move_end(self.address)

    def itemChange(self, change, value):  # noqa: N802
        if (
            change == QGraphicsItem.ItemPositionChange
            and not self._suppress_move_notify
            and self.address.editable_in_revision_b
        ):
            self._on_position_changing()
        result = super().itemChange(change, value)
        if change == QGraphicsItem.ItemSelectedHasChanged:
            self.update()
        if change == QGraphicsItem.ItemPositionHasChanged:
            self._on_geometry_changed()
            if not self._suppress_move_notify and self.address.editable_in_revision_b:
                self._drag_changed = True
                self._on_moved(self.address, self.source_position())
        return result

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0.0, 0.0, CHILD_OBJECT_W, self._height)

    def set_detail_level(self, detail_level: str) -> None:
        if self._detail_level != detail_level:
            self._detail_level = detail_level
            self.update()

    def set_runtime_state(self, state: str = "", badge: str = "", detail: str = "") -> None:
        next_state = str(state or "")
        next_badge = str(badge or "")
        next_detail = str(detail or "")
        if (self._runtime_state, self._runtime_badge, self._runtime_detail) != (next_state, next_badge, next_detail):
            self._runtime_state = next_state
            self._runtime_badge = next_badge
            self._runtime_detail = next_detail
            self.update()

    def set_runtime_fault_port(self, port: str = "", direction: str = "", kind: str = "") -> None:
        value = (direction, port, kind)
        if getattr(self, "_runtime_fault_port", ()) != value:
            self._runtime_fault_port = value
            self.update()

    def _ports(self, direction: str) -> list[PortSpec]:
        return self._input_ports if direction == "input" else self._output_ports

    def _local_port_pos(self, port_name: str, direction: str) -> QPointF:
        ports = self._ports(direction)
        names = [str(port.name) for port in ports]
        row = names.index(str(port_name)) if str(port_name) in names else 0
        return QPointF(
            0.0 if direction == "input" else CHILD_OBJECT_W,
            CHILD_PORT_TOP + row * CHILD_PORT_ROW,
        )

    def port_parent_pos(self, port_name: str, direction: str) -> QPointF:
        return self.mapToParent(self._local_port_pos(port_name, direction))

    def paint(self, painter: QPainter, option, widget=None) -> None:
        rect = self.boundingRect()
        painter.setRenderHint(QPainter.Antialiasing, True)
        fill = QColor("#111923")
        fill.setAlpha(238)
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
            QColor("#f8fafc") if self.isSelected() else QColor(self._accent),
        )
        border.setAlpha(245 if self.isSelected() else (235 if self._runtime_state else 205))
        pen = QPen(border, 4.5 if self._runtime_state == 'fatal' else (2.4 if self.isSelected() else (2.2 if self._runtime_state else 1.4)))
        pen.setCosmetic(self._runtime_state == 'fatal')
        if self._runtime_state == 'fatal':
            lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(painter.worldTransform())
            pen.setWidthF(max(1.0, pen.widthF() * min(1.0, lod)))
        painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 9.0, 9.0)

        header = QColor(self._accent)
        header.setAlpha(48)
        painter.setPen(Qt.NoPen)
        painter.setBrush(header)
        painter.drawRoundedRect(QRectF(0.0, 0.0, rect.width(), 28.0), 9.0, 9.0)
        painter.drawRect(QRectF(0.0, 18.0, rect.width(), 10.0))

        title_font = QFont()
        title_font.setBold(True)
        title_font.setPointSize(8)
        painter.setFont(title_font)
        painter.setPen(QColor("#e5edf7"))
        painter.drawText(
            QRectF(9.0, 4.0, rect.width() - 18.0, 18.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            self.title,
        )

        small = QFont()
        small.setPointSize(7)
        painter.setFont(small)
        painter.setPen(QColor("#8492a6"))
        subtitle = self.subtitle if len(self.subtitle) <= 34 else self.subtitle[:33] + "…"
        painter.drawText(
            QRectF(9.0, 28.0, rect.width() - 18.0, 15.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            subtitle,
        )

        for direction, ports in (("input", self._input_ports), ("output", self._output_ports)):
            for port in ports:
                point = self._local_port_pos(str(port.name), direction)
                visible = bool(getattr(port, "authoring_visible", True))
                color = _edge_color(str(port.layer)) if visible else QColor("#475569")
                painter.setPen(QPen(color, 1.0))
                painter.setBrush(color if visible else Qt.NoBrush)
                painter.drawEllipse(point, CHILD_PORT_R, CHILD_PORT_R)
                paint_runtime_fault_port(self, painter, point, direction, str(port.name), CHILD_PORT_R)
                if self._detail_level == DETAIL_LEVEL_VERY_NEAR and visible:
                    painter.setPen(QColor("#aab8ca"))
                    label = _port_label(port)
                    if direction == "input":
                        painter.drawText(
                            QRectF(8.0, point.y() - 7.0, 78.0, 14.0),
                            Qt.AlignLeft | Qt.AlignVCenter,
                            label,
                        )
                    else:
                        painter.drawText(
                            QRectF(rect.width() - 86.0, point.y() - 7.0, 78.0, 14.0),
                            Qt.AlignRight | Qt.AlignVCenter,
                            label,
                        )

        footer = self._runtime_badge or self.hierarchical_id
        if not self._runtime_badge and self._detail_level == DETAIL_LEVEL_VERY_NEAR and self._params:
            key = sorted(self._params)[0]
            value = repr(self._params[key])
            footer = f"{key}={value}"
        if len(footer) > 36:
            footer = footer[:35] + "…"
        painter.setPen(QColor("#64748b"))
        painter.drawText(
            QRectF(9.0, rect.height() - 17.0, rect.width() - 18.0, 13.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            footer,
        )


class InstanceChildDetailOffsetHandleItem(QGraphicsItem):
    """Dedicated drag handle for one instance-owned inline-detail offset.

    The handle is deliberately not selectable.  Moving it changes only the parent
    instance's presentation metadata and never changes any child node position.
    """

    WIDTH = 30.0
    HEIGHT = 22.0

    def __init__(
        self,
        *,
        initial_position: QPointF,
        initial_offset: QPointF,
        on_move_begin: Callable[[], None],
        on_position_changing: Callable[[], None],
        on_moved: Callable[[QPointF], None],
        on_move_end: Callable[[], None],
        parent: QGraphicsItem,
    ) -> None:
        super().__init__(parent)
        self._base_position = QPointF(initial_position - initial_offset)
        self._on_move_begin = on_move_begin
        self._on_position_changing = on_position_changing
        self._on_moved = on_moved
        self._on_move_end = on_move_end
        self._drag_active = False
        self._suppress_notify = True
        self.setPos(initial_position)
        self._suppress_notify = False
        # E5 Hotfix1: retain the internal geometry helper for compatibility and
        # programmatic regression coverage, but remove it from the normal canvas.
        # Rare offset authoring is available from the parent instance context menu.
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)
        self.setOpacity(0.0)
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.unsetCursor()
        self.setZValue(35.0)
        self.setToolTip(
            "拖动整块展开区；只修改当前父实例的 inline_detail_offset，"
            "不会修改共享 child definition 内部节点位置。"
        )

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0.0, 0.0, self.WIDTH, self.HEIGHT)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        # Intentionally invisible: the old floating nine-dot control was visually
        # detached from the instance and appeared to chase the viewport during fast
        # motion.  The offset fact remains authorable from the instance context menu.
        return

    def hoverEnterEvent(self, event) -> None:  # noqa: N802
        self.setOpacity(0.0)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802
        self.setOpacity(0.0)
        super().hoverLeaveEvent(event)

    def current_offset(self) -> QPointF:
        return QPointF(self.pos() - self._base_position)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_active = True
            self._on_move_begin()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and self._drag_active:
            self._drag_active = False
            self._on_move_end()

    def itemChange(self, change, value):  # noqa: N802
        if (
            change == QGraphicsItem.ItemPositionChange
            and not self._suppress_notify
        ):
            self._on_position_changing()
        result = super().itemChange(change, value)
        if (
            change == QGraphicsItem.ItemPositionHasChanged
            and not self._suppress_notify
        ):
            self._on_moved(self.current_offset())
        return result


class InstanceChildEdgeItem(QGraphicsPathItem):
    def __init__(
        self,
        hierarchical_id: str,
        source_edge,
        src_item: InstanceChildObjectItem,
        dst_item: InstanceChildObjectItem,
        *,
        parent: QGraphicsItem,
        routing_style: str = EDGE_ROUTING_BEZIER,
        display_mode: str = EDGE_DISPLAY_MODE_ALL,
    ) -> None:
        super().__init__(parent)
        self.hierarchical_id = hierarchical_id
        self.source_edge = source_edge
        self.src_item = src_item
        self.dst_item = dst_item
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.setZValue(6.0)
        self._routing_style: str = routing_style if routing_style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        self._display_mode: str = display_mode if display_mode in EDGE_DISPLAY_MODES else EDGE_DISPLAY_MODE_ALL
        self._runtime_state: str = ""
        self._adjacent_selected = False
        self._selection_dimmed = False
        self._fault_context = False
        self.update_path()

    def set_routing_style(self, style: str) -> None:
        next_style = style if style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        if self._routing_style != next_style:
            self._routing_style = next_style
            self.update_path()

    def set_display_mode(self, mode: str) -> None:
        next_mode = mode if mode in EDGE_DISPLAY_MODES else EDGE_DISPLAY_MODE_ALL
        if self._display_mode != next_mode:
            self._display_mode = next_mode
            self.refresh_style()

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

    def projected_waypoints(self) -> list[tuple[float, float]]:
        """Map child-definition edge.ui waypoints into parent-instance local coords."""
        raw = edge_waypoints(self.source_edge)
        if not raw:
            return []
        origin = self.src_item.projection_origin()
        ox = float(origin.x())
        oy = float(origin.y())
        return [(ox + float(x), oy + float(y)) for x, y in raw]

    def update_path(self) -> None:
        start = self.src_item.port_parent_pos(str(self.source_edge.src_port), "output")
        end = self.dst_item.port_parent_pos(str(self.source_edge.dst_port), "input")
        path = build_edge_path(
            start,
            end,
            waypoints=self.projected_waypoints(),
            routing_style=self._routing_style,
            min_bezier_dx=42.0,
        )
        self.setPath(path)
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
        kind = str(self.source_edge.kind)
        color = runtime_palette.get(self._runtime_state, _edge_color(kind))
        fatal = self._runtime_state == "fatal" and bool(self.source_edge.enabled)
        runtime_emphasized = fatal or self._runtime_state in {"active", "failed"}
        emphasized = fatal or self._adjacent_selected
        if fatal:
            color = QColor("#ff334f")
        elif self._adjacent_selected:
            color = QColor("#ffffff")

        hidden = (
            self._display_mode == EDGE_DISPLAY_MODE_SELECTED_ONLY
            and not emphasized
            and not runtime_emphasized
        )
        dim_resource = (
            self._display_mode == EDGE_DISPLAY_MODE_DIM_RESOURCES
            and kind == "resource"
            and not emphasized
            and not runtime_emphasized
        )
        width = (
            4.8 if fatal else (
                3.6 if self._adjacent_selected else (
                    2.5 if self._runtime_state else (1.0 if dim_resource else 1.5)
                )
            )
        )
        pen = QPen(color, width)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        if not bool(self.source_edge.enabled) or self._runtime_state in {"blocked", "stale"}:
            pen.setStyle(Qt.DashLine)
        self.setPen(pen)
        self.setVisible(not hidden)
        if emphasized:
            opacity = 1.0
        elif dim_resource:
            opacity = 0.16 if not self._selection_dimmed else 0.10
        elif self._selection_dimmed:
            opacity = 0.25
        elif self._fault_context:
            opacity = 0.5
        else:
            opacity = 1.0
        self.setOpacity(opacity)
        self.setZValue(9.0 if fatal else (8.0 if self._adjacent_selected else 6.0))


class InstanceInterfaceBindingGuideItem(QGraphicsPathItem):
    """Rendering-only guide from a boundary port to its exact internal endpoint."""

    def __init__(
        self,
        hierarchical_id: str,
        interface_port_id: str,
        direction: str,
        edge_kind: str,
        internal_port_id: str,
        target_item: InstanceChildObjectItem,
        boundary_port_pos: Callable[[str, str], QPointF],
        *,
        parent: QGraphicsItem,
        display_mode: str = EDGE_DISPLAY_MODE_ALL,
        routing_style: str = EDGE_ROUTING_BEZIER,
    ) -> None:
        super().__init__(parent)
        self.hierarchical_id = hierarchical_id
        self.interface_port_id = interface_port_id
        self.direction = direction
        self.edge_kind = edge_kind
        self.internal_port_id = internal_port_id
        self.target_item = target_item
        self.boundary_port_pos = boundary_port_pos
        self._display_mode: str = display_mode if display_mode in EDGE_DISPLAY_MODES else EDGE_DISPLAY_MODE_ALL
        self._routing_style: str = routing_style if routing_style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        self._adjacent_selected = False
        self._selection_dimmed = False
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.setZValue(4.0)
        self.update_path()

    def set_routing_style(self, style: str) -> None:
        next_style = style if style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        if self._routing_style != next_style:
            self._routing_style = next_style
            self.update_path()

    def set_display_mode(self, mode: str) -> None:
        next_mode = mode if mode in EDGE_DISPLAY_MODES else EDGE_DISPLAY_MODE_ALL
        if self._display_mode != next_mode:
            self._display_mode = next_mode
            self.refresh_style()

    def set_selection_emphasis(self, adjacent: bool, dimmed: bool) -> None:
        if (adjacent, dimmed) != (self._adjacent_selected, self._selection_dimmed):
            self._adjacent_selected, self._selection_dimmed = adjacent, dimmed
            self.refresh_style()

    def update_path(self) -> None:
        start = self.boundary_port_pos(self.interface_port_id, self.direction)
        end = self.target_item.port_parent_pos(self.internal_port_id, self.direction)
        path = build_binding_guide_path(
            start,
            end,
            direction=self.direction,
            routing_style=self._routing_style,
        )
        self.setPath(path)
        self.refresh_style()

    def refresh_style(self) -> None:
        hidden = (
            self._display_mode == EDGE_DISPLAY_MODE_SELECTED_ONLY
            and not self._adjacent_selected
        )
        dim_resource = (
            self._display_mode == EDGE_DISPLAY_MODE_DIM_RESOURCES
            and str(self.edge_kind) == "resource"
            and not self._adjacent_selected
        )
        color = QColor("#e2e8f0") if self._adjacent_selected else QColor(_edge_color(self.edge_kind))
        color.setAlpha(210 if self._adjacent_selected else (45 if dim_resource else 135))
        pen = QPen(color, 1.5 if self._adjacent_selected else 1.1, Qt.DotLine)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.RoundCap)
        self.setPen(pen)
        self.setVisible(not hidden)
        if self._adjacent_selected:
            self.setOpacity(1.0)
        elif dim_resource:
            self.setOpacity(0.28)
        elif self._selection_dimmed:
            self.setOpacity(0.35)
        else:
            self.setOpacity(1.0)


class InstanceChildDetailController:
    """Lazy child materialization owned by one instance graphics item.

    Expansion is an explicit editor-view fact.  Semantic detail level controls
    only rendering density and must never materialize or hide the child graph.
    """

    def __init__(
        self,
        *,
        parent: QGraphicsItem,
        projection: CanonicalInstanceChildDetailProjection | None,
        registry: NodeRegistry,
        composite_rect: QRectF,
        boundary_port_pos: Callable[[str, str], QPointF],
        accent: QColor,
        on_object_selected: Callable[[HierarchicalAuthoringAddress], None],
        on_object_move_begin: Callable[[HierarchicalAuthoringAddress], None],
        on_object_moved: Callable[[HierarchicalAuthoringAddress, QPointF], None],
        on_object_move_end: Callable[[HierarchicalAuthoringAddress], None],
        on_detail_offset_move_begin: Callable[[], None],
        on_detail_offset_moved: Callable[[QPointF], None],
        on_detail_offset_move_end: Callable[[], None],
        on_geometry_changed: Callable[[], None],
        title: str = "",
        edge_display_mode: str = EDGE_DISPLAY_MODE_ALL,
        edge_routing_style: str = EDGE_ROUTING_BEZIER,
    ) -> None:
        self.parent = parent
        self.projection = projection
        self.registry = registry
        self.composite_rect = QRectF(composite_rect)
        self.boundary_port_pos = boundary_port_pos
        self.accent = QColor(accent)
        self.title = str(title or "").strip()
        self.on_object_selected = on_object_selected
        self.on_object_move_begin = on_object_move_begin
        self.on_object_moved = on_object_moved
        self.on_object_move_end = on_object_move_end
        self.on_detail_offset_move_begin = on_detail_offset_move_begin
        self.on_detail_offset_moved = on_detail_offset_moved
        self.on_detail_offset_move_end = on_detail_offset_move_end
        self.on_geometry_changed = on_geometry_changed
        self.inline_offset = QPointF(
            float(getattr(projection, "inline_offset_x", 0.0) or 0.0),
            float(getattr(projection, "inline_offset_y", 0.0) or 0.0),
        )
        self.edge_display_mode = (
            edge_display_mode if edge_display_mode in EDGE_DISPLAY_MODES else EDGE_DISPLAY_MODE_ALL
        )
        self.edge_routing_style = (
            edge_routing_style if edge_routing_style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        )
        self.detail_level = "medium"
        self.expanded = False
        self.materialized = False
        self.object_items: dict[str, InstanceChildObjectItem] = {}
        self.node_items: dict[str, InstanceChildObjectItem] = {}
        self.nested_instance_items: dict[str, InstanceChildObjectItem] = {}
        self.edge_items: dict[str, InstanceChildEdgeItem] = {}
        self.binding_items: dict[str, InstanceInterfaceBindingGuideItem] = {}
        self.offset_handle: InstanceChildDetailOffsetHandleItem | None = None
        self._detail_rect = QRectF()

    @property
    def visible(self) -> bool:
        return bool(self.expanded)

    @property
    def detail_rect(self) -> QRectF:
        return QRectF(self._detail_rect)

    def header_rect(self) -> QRectF:
        if not self.visible or not self.materialized or not self._detail_rect.isValid():
            return QRectF()
        return QRectF(
            self._detail_rect.left(),
            self._detail_rect.top(),
            self._detail_rect.width(),
            min(DETAIL_HEADER_HEIGHT, self._detail_rect.height()),
        )

    def set_edge_display_mode(self, mode: str) -> None:
        next_mode = mode if mode in EDGE_DISPLAY_MODES else EDGE_DISPLAY_MODE_ALL
        if self.edge_display_mode == next_mode:
            return
        self.edge_display_mode = next_mode
        for item in self.edge_items.values():
            item.set_display_mode(next_mode)
        for item in self.binding_items.values():
            item.set_display_mode(next_mode)

    def set_edge_routing_style(self, style: str) -> None:
        next_style = style if style in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        if self.edge_routing_style == next_style:
            return
        self.edge_routing_style = next_style
        for item in self.edge_items.values():
            item.set_routing_style(next_style)
        for item in self.binding_items.values():
            item.set_routing_style(next_style)

    def _all_items(self) -> tuple[QGraphicsItem, ...]:
        handle = (self.offset_handle,) if self.offset_handle is not None else ()
        return (
            tuple(self.binding_items.values())
            + tuple(self.edge_items.values())
            + tuple(self.object_items.values())
            + handle
        )

    def _prepare_geometry_change(self) -> None:
        self.parent.prepareGeometryChange()

    def _update_paths(self) -> None:
        for item in self.edge_items.values():
            item.update_path()
        for item in self.binding_items.values():
            item.update_path()

    def _recompute_detail_rect(self) -> None:
        object_rects = [
            item.mapRectToParent(item.boundingRect())
            for item in self.object_items.values()
        ]
        if object_rects:
            detail_rect = QRectF(object_rects[0])
            for rect in object_rects[1:]:
                detail_rect = detail_rect.united(rect)
            self._detail_rect = detail_rect.adjusted(-26.0, -52.0, 26.0, 28.0)
        elif self.projection is not None:
            y = self.projection.origin_y + (self.inline_offset.y() - self.projection.inline_offset_y)
            x = self.projection.origin_x + (self.inline_offset.x() - self.projection.inline_offset_x)
            self._detail_rect = QRectF(x - 26.0, y - 52.0, 320.0, 116.0)
        else:
            self._detail_rect = QRectF()

    def _handle_object_geometry_changed(self) -> None:
        self._update_paths()
        self._recompute_detail_rect()
        self.parent.update()
        self.on_geometry_changed()

    def apply_detail_offset(self, offset: QPointF, *, notify: bool = True) -> bool:
        """Apply per-instance presentation offset without mutating child node coordinates."""
        next_offset = QPointF(float(offset.x()), float(offset.y()))
        delta = QPointF(next_offset - self.inline_offset)
        if abs(delta.x()) <= 1e-9 and abs(delta.y()) <= 1e-9:
            return False
        self._prepare_geometry_change()
        self.inline_offset = next_offset
        for item in self.object_items.values():
            item.translate_projection_origin(delta.x(), delta.y())
        self._update_paths()
        self._recompute_detail_rect()
        self.parent.update()
        self.on_geometry_changed()
        if notify:
            self.on_detail_offset_moved(QPointF(next_offset))
        return True

    def _handle_detail_offset_moved(self, offset: QPointF) -> None:
        self.apply_detail_offset(offset, notify=True)

    def set_object_source_position(
        self,
        *,
        object_kind: str,
        object_id: str,
        x: float,
        y: float,
    ) -> bool:
        item = next(
            (
                candidate
                for candidate in self.object_items.values()
                if candidate.object_kind == str(object_kind)
                and candidate.source_object_id == str(object_id)
            ),
            None,
        )
        if item is None:
            return False
        self._prepare_geometry_change()
        return item.set_source_position(float(x), float(y), notify=False)

    def select_object(self, hierarchical_id: str) -> bool:
        item = self.object_items.get(str(hierarchical_id or ""))
        if item is None:
            return False
        item.setSelected(True)
        return True

    def materialize(self) -> None:
        if self.materialized or self.projection is None:
            self.materialized = True
            return

        for object_projection in self.projection.objects:
            address = HierarchicalAuthoringAddress(
                definition_document_id=self.projection.definition_document_id,
                definition_path=self.projection.definition_path,
                instance_path=self.projection.instance_path,
                object_kind=object_projection.object_kind,
                object_id=object_projection.source_object_id,
                hierarchical_id=object_projection.hierarchical_id,
            )
            item = InstanceChildObjectItem(
                object_projection,
                self.registry,
                address=address,
                on_selected=self.on_object_selected,
                on_move_begin=self.on_object_move_begin,
                on_moved=self.on_object_moved,
                on_move_end=self.on_object_move_end,
                on_position_changing=self._prepare_geometry_change,
                on_geometry_changed=self._handle_object_geometry_changed,
                parent=self.parent,
            )
            self.object_items[object_projection.hierarchical_id] = item
            if object_projection.object_kind == "node":
                self.node_items[object_projection.hierarchical_id] = item
            else:
                self.nested_instance_items[object_projection.hierarchical_id] = item

        for edge_projection in self.projection.edges:
            src = self.object_items.get(edge_projection.src_hierarchical_id)
            dst = self.object_items.get(edge_projection.dst_hierarchical_id)
            if src is None or dst is None:
                continue
            item = InstanceChildEdgeItem(
                edge_projection.hierarchical_id,
                edge_projection.source_edge,
                src,
                dst,
                parent=self.parent,
                routing_style=self.edge_routing_style,
                display_mode=self.edge_display_mode,
            )
            self.edge_items[edge_projection.hierarchical_id] = item

        for binding_projection in self.projection.bindings:
            target = self.object_items.get(binding_projection.target_hierarchical_id)
            if target is None:
                continue
            binding = binding_projection.source_binding
            item = InstanceInterfaceBindingGuideItem(
                binding_projection.hierarchical_id,
                binding_projection.interface_port_id,
                binding_projection.direction,
                binding_projection.edge_kind,
                str(binding.internal_port_id),
                target,
                self.boundary_port_pos,
                parent=self.parent,
                display_mode=self.edge_display_mode,
                routing_style=self.edge_routing_style,
            )
            self.binding_items[binding_projection.hierarchical_id] = item

        # Re-apply any live inline_offset delta accumulated before materialization
        delta_x = float(self.inline_offset.x()) - float(self.projection.inline_offset_x)
        delta_y = float(self.inline_offset.y()) - float(self.projection.inline_offset_y)
        if abs(delta_x) > 1e-9 or abs(delta_y) > 1e-9:
            for item in self.object_items.values():
                item.translate_projection_origin(delta_x, delta_y)
            self._update_paths()

        self._recompute_detail_rect()
        self.offset_handle = None

        for item in self.object_items.values():
            item.set_detail_level(self.detail_level)
            item.setVisible(self.expanded)
        for item in self.edge_items.values():
            if self.expanded:
                item.refresh_style()
            else:
                item.setVisible(False)
        for item in self.binding_items.values():
            if self.expanded:
                item.refresh_style()
            else:
                item.setVisible(False)
        self.materialized = True

    def destroy(self) -> None:
        """Remove only this instance's materialization from the same Scene."""
        for item in self._all_items():
            scene = item.scene()
            if scene is not None:
                scene.removeItem(item)
        self.object_items.clear()
        self.node_items.clear()
        self.nested_instance_items.clear()
        self.edge_items.clear()
        self.binding_items.clear()
        self.offset_handle = None
        self._detail_rect = QRectF()
        self.materialized = False

    def set_expanded(self, expanded: bool) -> bool:
        """Apply explicit expansion and release all graphics items on collapse."""

        next_expanded = bool(expanded)
        if self.expanded == next_expanded and (
            not next_expanded or self.materialized
        ):
            return False

        self.parent.prepareGeometryChange()
        self.expanded = next_expanded
        if next_expanded:
            self.materialize()
            for item in self.object_items.values():
                item.set_detail_level(self.detail_level)
                item.setVisible(True)
            for item in self.edge_items.values():
                item.refresh_style()
            for item in self.binding_items.values():
                item.refresh_style()
        else:
            self.destroy()
        self.parent.update()
        return True

    def set_detail_level(self, detail_level: str) -> bool:
        """Update presentation density without changing expansion/materialization."""

        self.detail_level = detail_level
        for item in self.object_items.values():
            item.set_detail_level(detail_level)
        self.parent.update()
        return False

    def bounding_rect(self) -> QRectF:
        if self.visible and self.materialized and self._detail_rect.isValid():
            return self.composite_rect.united(self._detail_rect)
        return QRectF(self.composite_rect)

    def paint_background(self, painter: QPainter) -> None:
        if not self.visible or not self.materialized or not self._detail_rect.isValid():
            return
        painter.setRenderHint(QPainter.Antialiasing, True)
        fill = QColor("#0b1118")
        fill.setAlpha(216)
        border = QColor(self.accent)
        border.setAlpha(118)
        painter.setPen(QPen(border, 1.3, Qt.DashLine))
        painter.setBrush(fill)
        painter.drawRoundedRect(self._detail_rect, 14.0, 14.0)

        header = self.header_rect()
        if header.isValid():
            header_fill = QColor(self.accent)
            header_fill.setAlpha(44)
            painter.save()
            clip_path = QPainterPath()
            clip_path.addRoundedRect(self._detail_rect, 14.0, 14.0)
            painter.setClipPath(clip_path)
            painter.setPen(Qt.NoPen)
            painter.setBrush(header_fill)
            painter.drawRect(header)
            divider = QColor(self.accent)
            divider.setAlpha(95)
            painter.setPen(QPen(divider, 1.0))
            painter.drawLine(
                QPointF(header.left(), header.bottom()),
                QPointF(header.right(), header.bottom()),
            )
            painter.restore()

        connector_start = QPointF(
            self.composite_rect.center().x(),
            self.composite_rect.bottom(),
        )
        connector_end = QPointF(
            min(max(connector_start.x(), self._detail_rect.left() + 18.0), self._detail_rect.right() - 18.0),
            self._detail_rect.top(),
        )
        painter.setPen(QPen(border, 1.2, Qt.DotLine))
        painter.drawLine(connector_start, connector_end)

        title_label = (
            self.title
            or (self.projection.definition_document_id if self.projection is not None else "")
            or "子蓝图"
        )
        summary = f"子蓝图展开 · {title_label} · {len(self.object_items)} 节点 / {len(self.edge_items)} 连线"
        has_offset = (
            abs(float(self.inline_offset.x())) > 0.5
            or abs(float(self.inline_offset.y())) > 0.5
        )
        hint_text = "拖动标题栏调整 · 已偏移" if has_offset else "拖动标题栏调整位置"

        title_font = QFont()
        title_font.setPointSize(8)
        title_font.setBold(True)
        hint_font = QFont()
        hint_font.setPointSize(7)
        hint_metrics = QFontMetrics(hint_font)
        hint_width = hint_metrics.horizontalAdvance(hint_text) + 12.0 if header.width() >= 280.0 else 0.0

        text_rect = QRectF(
            header.left() + 12.0,
            header.top() + 2.0,
            max(40.0, header.width() - 24.0 - hint_width),
            max(16.0, header.height() - 4.0),
        )
        painter.setFont(title_font)
        painter.setPen(QColor("#e2e8f0"))
        elided = QFontMetrics(title_font).elidedText(summary, Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)

        if hint_width > 0.0:
            hint_rect = QRectF(
                header.right() - hint_width - 8.0,
                header.top() + 2.0,
                hint_width,
                max(16.0, header.height() - 4.0),
            )
            painter.setFont(hint_font)
            painter.setPen(QColor("#94a3b8"))
            painter.drawText(hint_rect, Qt.AlignRight | Qt.AlignVCenter, hint_text)


__all__ = [
    "InstanceChildDetailController",
    "InstanceChildObjectItem",
    "InstanceChildDetailOffsetHandleItem",
    "InstanceChildEdgeItem",
    "InstanceInterfaceBindingGuideItem",
]
