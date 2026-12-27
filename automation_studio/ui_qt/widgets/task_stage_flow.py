"""Stage flow and selected-stage authoring controls for Task Space."""

from collections import Counter, defaultdict, deque
from math import atan2, cos, hypot, sin
from typing import NamedTuple

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF, QTextDocument
from PySide6.QtWidgets import (
    QFrame, QGraphicsPathItem, QGraphicsScene, QGraphicsView, QGridLayout, QHBoxLayout,
    QLabel, QPlainTextEdit, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from automation_studio.task_outline_authoring import TERMINALS

_FAILURE_PORTS = frozenset({"failure", "failed", "error", "cancelled", "cancelled_before_issue", "timeout"})


class StageCard(NamedTuple):
    title: str
    brief: str
    state: str
    is_resource_group: bool = False
    member_summary: str = ""


def _merge_links(links):
    pairs = {}
    for source, dest, label, loop in links:
        labels, is_loop = pairs.setdefault((source, dest), (Counter(), False))
        labels[label] += 1
        pairs[source, dest] = labels, is_loop or loop
    merged = []
    for (source, dest), (labels, loop) in pairs.items():
        captions = [label if count == 1 else f"{label} ×{count}" for label, count in labels.items()]
        suffix = f" +{len(captions) - 2}" if len(captions) > 2 else ""
        merged.append((source, dest, " / ".join(captions[:2]) + suffix, loop))
    return merged


def _breadth_first(roots, outgoing):
    pending = deque(roots)
    seen = set(roots)
    while pending:
        source = pending.popleft()
        yield source
        for dest in outgoing.get(source, ()):
            if dest not in seen:
                seen.add(dest)
                pending.append(dest)


def _member_summary(project, node_ids):
    nodes = {node.id: node for node in project.nodes}
    instances = {inst.instance_id: inst for inst in getattr(project, "subblueprint_instances", ())}
    node_titles, inst_titles = [], []
    for oid in node_ids:
        if oid in instances:
            inst = instances[oid]
            inst_titles.append(getattr(inst, "definition_ref", "") or inst.instance_id)
        elif oid in nodes:
            node = nodes[oid]
            if not node.ui.get("task_outline_scaffold"):
                node_titles.append(node.title or node.id)
    parts = []
    if inst_titles:
        parts.append(f"子蓝图 {len(inst_titles)} 个（{'、'.join(inst_titles[:3])}{'…' if len(inst_titles) > 3 else ''}）")
    if node_titles:
        parts.append(f"节点 {len(node_titles)} 个（{'、'.join(node_titles[:4])}{'…' if len(node_titles) > 4 else ''}）")
    return "\n".join(parts) if parts else "当前阶段尚无内部实现节点"


def _rounded_polyline(points, radius=10.0):
    path = QPainterPath(points[0])
    if len(points) == 2:
        path.lineTo(points[1])
        return path
    for index in range(1, len(points) - 1):
        prev_pt, curr_pt, next_pt = points[index - 1], points[index], points[index + 1]
        d1 = hypot(curr_pt.x() - prev_pt.x(), curr_pt.y() - prev_pt.y())
        d2 = hypot(next_pt.x() - curr_pt.x(), next_pt.y() - curr_pt.y())
        r = min(radius, d1 * 0.45, d2 * 0.45)
        if r < 1.0:
            path.lineTo(curr_pt)
            continue
        p_in = QPointF(
            curr_pt.x() - (curr_pt.x() - prev_pt.x()) * (r / d1),
            curr_pt.y() - (curr_pt.y() - prev_pt.y()) * (r / d1),
        )
        p_out = QPointF(
            curr_pt.x() + (next_pt.x() - curr_pt.x()) * (r / d2),
            curr_pt.y() + (next_pt.y() - curr_pt.y()) * (r / d2),
        )
        path.lineTo(p_in)
        path.quadTo(curr_pt, p_out)
    path.lineTo(points[-1])
    return path


def stage_flow(project, outline_stages):
    if outline_stages:
        groups_by_id = {group.id: group for group in project.groups}
        by_stage = {stage.stage_id: stage.group_id for stage in outline_stages}
        cards = {
            stage.group_id: StageCard(
                stage.title,
                stage.goal,
                "已填充" if stage.filled else "待填充",
                False,
                _member_summary(project, groups_by_id[stage.group_id].node_ids)
                if stage.group_id in groups_by_id else "",
            )
            for stage in outline_stages
        }
        entry = next(stage.group_id for stage in outline_stages if stage.entry)
        edges, side = [], {}
        for stage in outline_stages:
            for index, (_, label, destination) in enumerate(stage.exits):
                target = by_stage.get(destination, destination)
                if target == "__loop_entry__":
                    edges.append((stage.group_id, entry, label, True))
                else:
                    edges.append((stage.group_id, target, label, False))
                    if target not in TERMINALS and target != entry and index > 0:
                        side.setdefault(target, stage.group_id)
        return cards, _merge_links(edges), side

    groups = sorted(project.groups, key=lambda group: (group.position.x, group.position.y, group.id))
    exec_edges = [edge for edge in project.edges if edge.enabled and edge.kind == "exec"]
    exec_nodes = {endpoint for edge in exec_edges for endpoint in (edge.src_node, edge.dst_node)}
    resource_nodes = {node.id for node in project.nodes if node.spec.startswith("resource.")}
    resources, execution = {}, {}
    members = defaultdict(list)
    for group in groups:
        ids = set(group.node_ids)
        is_resource = ids <= resource_nodes or not (ids & exec_nodes)
        stage = StageCard(
            group.title or group.id,
            group.ui.get("stage_brief", ""),
            f"只读共享资源 · {len(ids)} 项" if is_resource else f"{len(ids)} 个节点或实例",
            is_resource,
            _member_summary(project, group.node_ids),
        )
        if is_resource:
            resources[group.id] = stage
        else:
            execution[group.id] = stage
            for node_id in ids:
                members[node_id].append(group.id)
    raw_links = [
        (source, dest, edge.src_port, False)
        for edge in exec_edges
        for source in members[edge.src_node] for dest in members[edge.dst_node] if source != dest
    ]
    pair_ports = defaultdict(set)
    for source, dest, port, _ in raw_links:
        pair_ports[(source, dest)].add(str(port or "").lower())
    links = _merge_links(raw_links)
    raw_outgoing = defaultdict(list)
    for source, dest, _, _ in links:
        raw_outgoing[source].append(dest)
    # Order each stage's outgoing neighbors so prerequisite stages (those feeding
    # another sibling) and normal happy-path transitions precede failure shortcuts.
    outgoing = {}
    for source, dests in raw_outgoing.items():
        sibling_set = set(dests)
        sibling_indegree = {
            dest: sum(1 for other in sibling_set if other != dest and dest in raw_outgoing.get(other, ()))
            for dest in dests
        }
        outgoing[source] = sorted(
            dests,
            key=lambda dest: (
                sibling_indegree[dest],
                1 if pair_ports[(source, dest)] and pair_ports[(source, dest)] <= _FAILURE_PORTS else 0,
                dests.index(dest),
            ),
        )
    roots = members[project.entry_node]
    if not roots and project.entry_node:
        node_outgoing = defaultdict(list)
        for edge in exec_edges:
            node_outgoing[edge.src_node].append(edge.dst_node)
        roots = next((members[node] for node in _breadth_first([project.entry_node], node_outgoing)
                      if members[node]), [])
    ordered = list(dict.fromkeys((*_breadth_first(roots, outgoing), *execution)))
    cards = {key: execution[key] for key in ordered} | resources
    return cards, links, {}


class _StageCardItem(QGraphicsPathItem):
    def __init__(self, path, *, active, is_resource, interactive):
        super().__init__(path)
        self._active = active
        self._is_resource = is_resource
        self._interactive = interactive
        self._hovered = False
        self._apply_style()
        if interactive:
            self.setAcceptHoverEvents(True)
            self.setCursor(Qt.PointingHandCursor)

    def _apply_style(self):
        if self._active:
            border, width, fill = "#10B981", 2.2, "#102B27"
        elif self._is_resource:
            border = "#425870" if self._hovered else "#263649"
            width, fill = 1.2, "#121C2A" if self._hovered else "#0F1724"
        else:
            border = "#4C759E" if self._hovered else "#2C4058"
            width, fill = 1.4 if self._hovered else 1.2, "#192A3F" if self._hovered else "#142234"
        self.setPen(QPen(QColor(border), width))
        self.setBrush(QColor(fill))

    def hoverEnterEvent(self, event):  # noqa: N802
        self._hovered = True
        self._apply_style()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):  # noqa: N802
        self._hovered = False
        self._apply_style()
        super().hoverLeaveEvent(event)


class StageFlowView(QGraphicsView):
    stage_clicked = Signal(str)
    stage_double_clicked = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("TaskStageFlowView")
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#0B111A"))
        self.setFrameShape(self.Shape.NoFrame)
        self.setAlignment(Qt.AlignCenter)
        self.setRenderHint(QPainter.Antialiasing, True)
        self.setRenderHint(QPainter.TextAntialiasing, True)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        scrollbar_style = """
            QScrollBar { background: #0C131E; border: 0; }
            QScrollBar:vertical { width: 8px; }
            QScrollBar:horizontal { height: 8px; }
            QScrollBar::handle { background: #2D4159; border-radius: 4px; }
            QScrollBar::handle:hover { background: #446282; }
            QScrollBar::handle:vertical { min-height: 24px; }
            QScrollBar::handle:horizontal { min-width: 24px; }
            QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
            QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
        """
        for scrollbar in (self.verticalScrollBar(), self.horizontalScrollBar()):
            scrollbar.setStyleSheet(scrollbar_style)
        self.title_font = QFont(self.font())
        self.title_font.setPointSizeF(10.5)
        self.title_font.setBold(True)
        self.detail_font = QFont(self.font())
        self.detail_font.setPointSizeF(8.5)
        self.badge_font = QFont(self.font())
        self.badge_font.setPointSizeF(8.0)
        self.badge_font.setBold(True)
        self.note_font = QFont(self.font())
        self.note_font.setPointSizeF(9.0)
        self.note_font.setBold(True)
        self.label_metrics = QFontMetricsF(self.detail_font)
        self._grid_pen = QPen(QColor("#172436"), 1.6)
        self._card_rects: dict[str, QRectF] = {}

    def drawBackground(self, painter, rect):  # noqa: N802
        painter.fillRect(rect, QColor("#0B111A"))
        if self.transform().m11() < 0.4:
            return
        step = 24
        left = int(rect.left()) - (int(rect.left()) % step)
        top = int(rect.top()) - (int(rect.top()) % step)
        painter.setPen(self._grid_pen)
        points = []
        x = left
        while x <= rect.right():
            y = top
            while y <= rect.bottom():
                points.append(QPointF(x, y))
                y += step
            x += step
        if points:
            painter.drawPoints(points)

    def wheelEvent(self, event):  # noqa: N802
        delta = event.angleDelta().y()
        if not delta:
            super().wheelEvent(event)
            return
        factor = 1.12 if delta > 0 else 1.0 / 1.12
        current_scale = self.transform().m11()
        target = max(0.35, min(1.8, current_scale * factor))
        if abs(target - current_scale) > 1e-4:
            ratio = target / current_scale
            self.scale(ratio, ratio)
        event.accept()

    def _stage_at(self, event):
        scene_pos = self.mapToScene(event.position().toPoint())
        for group_id, rect in self._card_rects.items():
            if rect.contains(scene_pos):
                return group_id
        return ""

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton and (group_id := self._stage_at(event)):
            self.stage_clicked.emit(group_id)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton and (group_id := self._stage_at(event)):
            self.stage_double_clicked.emit(group_id)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def _text(self, text, pos, color, *, font=None, width=None, parent=None):
        item = self.scene().addText(text)
        item.setFont(font or self.detail_font)
        item.document().setDocumentMargin(0)
        item.setDefaultTextColor(QColor(color))
        if width is not None:
            item.setTextWidth(width)
        if parent is not None:
            item.setParentItem(parent)
        item.setPos(pos)
        return item

    def _title_height(self, title, width):
        document = QTextDocument()
        document.setDefaultFont(self.title_font)
        document.setDocumentMargin(0)
        document.setPlainText(title)
        document.setTextWidth(width)
        return document.size().height()

    def _label(self, text, pos, color, *, loop=False):
        caption = self.label_metrics.elidedText(text, Qt.ElideRight, 148)
        item = self._text(caption, pos, color)
        if loop:
            item.setX(pos.x() - item.boundingRect().width())
        item.setToolTip(text)
        rect = item.boundingRect().adjusted(-6, -2, 6, 2).translated(item.pos())
        pill_path = QPainterPath()
        pill_path.addRoundedRect(rect, 5, 5)
        bg = self.scene().addPath(pill_path, QPen(QColor("#1B2A3E"), 1.0), QColor("#0D1521"))
        bg.setZValue(4)
        item.setZValue(5)

    def render_flow(self, cards, edges, side, selected, counts):
        scene = self.scene()
        scroll_x = self.horizontalScrollBar().value()
        scroll_y = self.verticalScrollBar().value()
        scene.clear()
        width, inset_left, inset_right, gap = 368, 20, 16, 56
        resource_keys = [key for key, card in cards.items() if card.is_resource_group]
        main = [key for key in cards if key not in resource_keys and (key not in side or side[key] in side)]
        rows = {key: [key] for key in main}
        for key, source in side.items():
            if key not in rows:
                rows[source].append(key)
        terminals = dict.fromkeys(dest for _, dest, _, _ in edges if dest in {"__done__", "__failed__"})
        all_cards = cards | {key: StageCard(TERMINALS[key], "", "") for key in terminals}
        text_width = width - inset_left - inset_right
        title_heights = {key: self._title_height(card.title, text_width) for key, card in all_cards.items()}
        rects, row_indices, row_extents = {}, {}, {}
        y = 26.0
        row_members = [*rows.values(), *([list(terminals)] if terminals else []),
                       *([key] for key in resource_keys)]
        for row, keys in enumerate(row_members):
            if resource_keys and keys[0] == resource_keys[0]:
                y += 8.0
                sep_path = QPainterPath(QPointF(0.0, y))
                sep_path.lineTo(QPointF(width, y))
                sep = scene.addPath(sep_path, QPen(QColor("#1A293C"), 1.0, Qt.SolidLine))
                sep.setZValue(1)
                self._text("共享资源（只读）", QPointF(0, y + 8), "#7D95B0", font=self.badge_font)
                y += 32.0
            for column, key in enumerate(keys):
                card = all_cards[key]
                has_brief = bool(card.brief.strip())
                body_h = title_heights[key] + (24.0 if has_brief else 6.0) + 46.0
                height = max(76.0, body_h)
                rects[key] = QRectF(column * (width + 196), y, width, height)
                row_indices[key] = row
            bottom = max(rects[key].bottom() for key in keys)
            row_extents[row] = (y, bottom, rects[keys[-1]].right())
            y = bottom + gap
        order = {key: index for index, key in enumerate(all_cards)}
        right_edge = max(rect.right() for rect in rects.values())
        rails = Counter()
        labels_at_source = Counter()

        def arrow(points, label, label_pos, loop=False):
            color = QColor("#2DD4BF" if loop else "#7697B8")
            path = _rounded_polyline(points, radius=10.0)
            pen = QPen(color, 1.7, Qt.DashLine if loop else Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            edge_item = scene.addPath(path, pen)
            edge_item.setZValue(1)
            end, before = points[-1], points[-2]
            angle = atan2(end.y() - before.y(), end.x() - before.x())
            triangle = QPolygonF([
                end,
                *(end - QPointF(9.5 * cos(angle + offset), 9.5 * sin(angle + offset)) for offset in (-0.46, 0.46)),
            ])
            head = scene.addPolygon(triangle, QPen(Qt.NoPen), color)
            head.setZValue(2)
            self._label(label, label_pos, color.name(), loop=loop)

        def lead(key, left, outgoing, lane):
            rect = rects[key]
            x = rect.left() if left else rect.right()
            y_pos = rect.bottom() - 16 if outgoing else rect.top() + 17
            top, bottom, end = row_extents[row_indices[key]]
            obstructed = rect.left() > 0 if left else rect.right() < end
            points = [QPointF(x, y_pos)]
            if obstructed:
                bend_x = x + (-18 if left else 18)
                gutter = 12 if left else 22
                gutter_y = bottom + gutter if outgoing else top - gutter
                points.extend((QPointF(bend_x, y_pos), QPointF(bend_x, gutter_y)))
                y_pos = gutter_y
            points.append(QPointF(lane, y_pos))
            return points

        left_total = sum(
            1 for s, d, _, lp in edges
            if lp or order[d] < order[s] or s == d
        )
        outer_left = -36 - 24 * max(0, left_total - 1)

        for source, dest, label, loop in edges:
            src, dst = rects[source], rects[dest]
            old_row, new_row = row_indices[source], row_indices[dest]
            loop = loop or order[dest] < order[source] or source == dest
            if loop:
                lane = -36 - 24 * rails["left"]
                rails["left"] += 1
                start, finish = lead(source, True, True, lane), lead(dest, True, False, lane)
                index = labels_at_source[source, "left"]
                labels_at_source[source, "left"] += 1
                arrow([*start, *reversed(finish)], label,
                      QPointF(outer_left - 12, start[-1].y() - 16 - index * 20), loop=True)
            elif old_row == new_row and side.get(dest) == source and dst.left() - src.right() == 196:
                branch_y = src.top() + min(src.height() - 22.0, 56.0)
                arrow([QPointF(src.right(), branch_y), QPointF(dst.left(), branch_y)], label,
                      QPointF(src.right() + 18, branch_y + 8))
            elif src.left() == dst.left() and new_row == old_row + 1:
                center = src.center().x()
                arrow([QPointF(center, src.bottom()), QPointF(center, dst.top())], label,
                      QPointF(center + 12, (src.bottom() + dst.top()) / 2 - 8))
            else:
                lane = right_edge + 158 + 24 * rails["right"]
                rails["right"] += 1
                start, finish = lead(source, False, True, lane), lead(dest, False, False, lane)
                index = labels_at_source[source, "right"]
                labels_at_source[source, "right"] += 1
                arrow([*start, *reversed(finish)], label,
                      QPointF(lane + 10, (start[-1].y() + finish[-1].y()) / 2 - 8 + index * 20))

        for key, rect in rects.items():
            card = all_cards[key]
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, width, rect.height()), 12, 12)
            active = key == selected
            item = _StageCardItem(path, active=active, is_resource=card.is_resource_group, interactive=key in cards)
            item.setPos(rect.topLeft())
            item.setZValue(3)
            scene.addItem(item)
            if key in cards:
                item.setData(0, key)

            # Left accent bar
            accent_color = "#10B981" if active else ("#475E78" if card.is_resource_group else "#3B82F6")
            accent_path = QPainterPath()
            accent_path.addRoundedRect(QRectF(5, 10, 3.5, rect.height() - 20), 2, 2)
            accent_item = scene.addPath(accent_path, QPen(Qt.NoPen), QColor(accent_color))
            accent_item.setParentItem(item)

            self._text(card.title, QPointF(inset_left, 12), "#F1F7FE", font=self.title_font,
                       parent=item, width=text_width)
            if card.brief.strip():
                brief = self.label_metrics.elidedText(" ".join(card.brief.split()), Qt.ElideRight, text_width)
                self._text(brief, QPointF(inset_left, 16 + title_heights[key]), "#9FB4CB", parent=item)
            state_color = "#6EE7B7" if active else "#85A0BC"
            self._text(card.state, QPointF(inset_left, rect.height() - 24), state_color, parent=item)

            if counts[key] and not card.is_resource_group:
                badge_text = f"{counts[key]} 条待审"
                badge_width = self.label_metrics.horizontalAdvance(badge_text) + 18
                badge = QPainterPath()
                badge.addRoundedRect(QRectF(width - inset_right - badge_width, rect.height() - 29, badge_width, 20), 10, 10)
                pill = scene.addPath(badge, QPen(QColor("#2DD4BF"), 1.0), QColor("#164037"))
                pill.setParentItem(item)
                self._text(badge_text, QPointF(width - inset_right - badge_width + 9, rect.height() - 26),
                           "#A7F3D0", parent=item)

            if active and not card.is_resource_group:
                branch = any(src == key and side.get(dst) == key for src, dst, _, _ in edges)
                mid = rect.top() + 28 if branch else rect.center().y()
                callout_line = scene.addLine(
                    rect.right(), mid, rect.right() + 34, mid,
                    QPen(QColor("#34D399"), 1.8, Qt.DashLine, Qt.RoundCap),
                )
                callout_line.setZValue(5)
                note = self._text("AI 编辑\n仅此阶段", QPointF(), "#34D399", font=self.note_font)
                note.setPos(rect.right() + 43, mid - note.boundingRect().height() / 2)
                note.setZValue(6)

        self._card_rects = {key: rects[key] for key in cards if key in rects}
        scene.setSceneRect(scene.itemsBoundingRect().adjusted(-44, -28, 56, 36))
        self.horizontalScrollBar().setValue(scroll_x)
        self.verticalScrollBar().setValue(scroll_y)
        self.viewport().update()

    def fit_flow(self):
        if self.scene().items():
            self.resetTransform()
            rect = self.sceneRect()
            vw = max(1, self.viewport().width() - 24)
            vh = max(1, self.viewport().height() - 24)
            scale = min(1.0, vw / max(1.0, rect.width()), vh / max(1.0, rect.height()))
            self.scale(scale, scale)
            self.centerOn(rect.center())
            self.viewport().update()


class StageFlowWorkbench(QWidget):
    locate_requested = Signal(str)
    brief_saved = Signal(str, str)
    edit_requested = Signal(str)
    export_requested = Signal(str)
    ai_requested = Signal(str)
    review_requested = Signal(str)
    replay_requested = Signal()
    first_stage_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.current = ""
        self.cards, self.edges, self.side = {}, [], {}
        self.counts = Counter()
        self.setObjectName("StageFlowWorkbench")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("""
            QWidget#StageFlowWorkbench { background: #0B111A; }
            QWidget#StageFlowDock { background: #0F1825; border-left: 1px solid #1E2D40; }
            QWidget#StageFlowDock QLabel { color: #DCE8F6; }
            QWidget#StageFlowDock QLabel#StageFlowHint { color: #7B92AC; font-size: 8.5pt; }
            QWidget#StageFlowDock QLabel#StageFlowSection {
                color: #7D97B4; font-size: 8.5pt; font-weight: 600; letter-spacing: 0.4px;
            }
            QWidget#StageFlowDock QLabel#StageFlowPill {
                background: #123631; color: #5EEAD4; border: 1px solid #1E6B5E;
                border-radius: 10px; padding: 2px 9px; font-size: 8pt; font-weight: 600;
            }
            QWidget#StageFlowDock QLabel#StageFlowPillResource {
                background: #1A2535; color: #94ACC5; border: 1px solid #30455D;
                border-radius: 10px; padding: 2px 9px; font-size: 8pt; font-weight: 600;
            }
            QFrame#StageFlowMembersCard {
                background: #0B121D; border: 1px solid #1D2D42; border-radius: 8px;
            }
            QWidget#StageFlowDock QPlainTextEdit {
                background: #0B111A; color: #E8F0F9; border: 1px solid #2A3D53;
                border-radius: 8px; padding: 8px; font-size: 9.5pt;
            }
            QWidget#StageFlowDock QPlainTextEdit:focus { border-color: #34D399; }
            QWidget#StageFlowDock QPushButton, QWidget#StageFlowDock QToolButton {
                background: #162436; color: #DAE7F4; border: 1px solid #2D425B;
                border-radius: 7px; padding: 8px 12px; font-size: 9pt;
            }
            QWidget#StageFlowDock QPushButton:hover, QWidget#StageFlowDock QToolButton:hover {
                background: #1F334B; border-color: #4E81AA;
            }
            QWidget#StageFlowDock QPushButton#StageFlowPrimary, QPushButton#StageFlowFirstStage {
                background: #114039; color: #B8F7E0; border: 1px solid #23866B;
                border-radius: 7px; padding: 8px 12px; font-weight: 600; font-size: 9pt;
            }
            QWidget#StageFlowDock QPushButton#StageFlowPrimary:hover, QPushButton#StageFlowFirstStage:hover {
                background: #16554B; border-color: #34D399;
            }
            QWidget#StageFlowDock QPushButton:disabled, QWidget#StageFlowDock QPushButton#StageFlowPrimary:disabled,
            QPushButton#StageFlowFirstStage:disabled {
                background: #121D2B; color: #5D748D; border-color: #1F3044;
            }
        """)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.view = StageFlowView(self)
        root.addWidget(self.view, 1)
        self.view.stage_clicked.connect(self._select)
        self.view.stage_double_clicked.connect(self.edit_requested)

        self.empty = QWidget(self)
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setAlignment(Qt.AlignCenter)
        empty_layout.setSpacing(10)
        empty_title = QLabel("从第一个阶段开始规划任务", self.empty)
        empty_title.setAlignment(Qt.AlignCenter)
        empty_title.setStyleSheet("color:#E8F0F9;font-size:15pt;font-weight:600")
        empty_layout.addWidget(empty_title)
        empty_hint = QLabel("先画出大致阶段与分支，再按单个阶段交给 AI 填充或原地微调。", self.empty)
        empty_hint.setStyleSheet("color:#8EA7C2;font-size:9.5pt")
        empty_hint.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(empty_hint)
        self.first_stage_btn = QPushButton("+ 添加第一个阶段", self.empty)
        self.first_stage_btn.setObjectName("StageFlowFirstStage")
        self.first_stage_btn.setMinimumHeight(38)
        self.first_stage_btn.clicked.connect(self.first_stage_requested)
        empty_layout.addWidget(self.first_stage_btn, 0, Qt.AlignHCenter)
        self.empty.hide()
        root.addWidget(self.empty, 1)

        # Right docked Stage Workbench (keeps Flowchart full-height and buttons well-proportioned)
        self.dock = QWidget(self)
        self.dock.setObjectName("StageFlowDock")
        self.dock.setMinimumWidth(380)
        self.dock.setMaximumWidth(440)
        dock_outer = QVBoxLayout(self.dock)
        dock_outer.setContentsMargins(0, 0, 0, 0)
        dock_outer.setSpacing(0)

        scroll = QScrollArea(self.dock)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        content = QWidget(scroll)
        controls = QVBoxLayout(content)
        controls.setContentsMargins(18, 18, 18, 16)
        controls.setSpacing(12)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        self.scope_pill = QLabel("AI 编辑 · 仅此阶段", content)
        self.scope_pill.setObjectName("StageFlowPill")
        badge_row.addWidget(self.scope_pill, 0)
        badge_row.addStretch(1)
        self.outline_menu = QToolButton(content)
        self.outline_menu.setText("大纲操作")
        self.outline_menu.setPopupMode(QToolButton.InstantPopup)
        self.outline_menu.hide()
        badge_row.addWidget(self.outline_menu)
        controls.addLayout(badge_row)

        self.heading = QLabel(content)
        self.heading.setTextFormat(Qt.PlainText)
        self.heading.setWordWrap(True)
        self.heading.setStyleSheet("font-size:11.5pt;font-weight:600;color:#F1F7FE")
        controls.addWidget(self.heading)

        members_card = QFrame(content)
        members_card.setObjectName("StageFlowMembersCard")
        members_layout = QVBoxLayout(members_card)
        members_layout.setContentsMargins(12, 10, 12, 10)
        members_layout.setSpacing(4)
        members_title = QLabel("本阶段包含内容", members_card)
        members_title.setObjectName("StageFlowSection")
        members_layout.addWidget(members_title)
        self.members_label = QLabel(members_card)
        self.members_label.setTextFormat(Qt.PlainText)
        self.members_label.setWordWrap(True)
        self.members_label.setStyleSheet("color:#A4BAD0;font-size:8.5pt")
        members_layout.addWidget(self.members_label)
        controls.addWidget(members_card)

        self.resource_hint = QLabel("共享资源组在阶段锁定模式下为只读，如需编辑请前往节点画布或资源面板。", content)
        self.resource_hint.setObjectName("StageFlowHint")
        self.resource_hint.setWordWrap(True)
        controls.addWidget(self.resource_hint)

        self.editor = QWidget(content)
        editor = QVBoxLayout(self.editor)
        editor.setContentsMargins(0, 0, 0, 0)
        editor.setSpacing(10)

        brief_header = QHBoxLayout()
        brief_title = QLabel("阶段目标与任务说明", self.editor)
        brief_title.setObjectName("StageFlowSection")
        brief_header.addWidget(brief_title, 1)
        self.save_brief = QPushButton("保存说明", self.editor)
        self.save_brief.clicked.connect(lambda: self.brief_saved.emit(self.current, self.brief.toPlainText()))
        brief_header.addWidget(self.save_brief)
        editor.addLayout(brief_header)

        self.brief = QPlainTextEdit(self.editor)
        self.brief.setPlaceholderText("例如：保持 X 按下，循环使用技能池，每轮检查匹配标志，满足结束条件后释放 X 并返回主流程。")
        self.brief.setMinimumHeight(104)
        self.brief.setMaximumHeight(140)
        editor.addWidget(self.brief)

        actions_title = QLabel("AI 阶段协作与验证", self.editor)
        actions_title.setObjectName("StageFlowSection")
        editor.addWidget(actions_title)

        buttons = QGridLayout()
        buttons.setSpacing(8)
        buttons.setColumnStretch(0, 1)
        buttons.setColumnStretch(1, 1)
        for index, (title, signal) in enumerate((
            ("导出阶段上下文", self.export_requested), ("交给外部 AI 修改", self.ai_requested),
            ("审阅当前阶段补丁", self.review_requested),
        )):
            button = QPushButton(title, self.editor)
            button.setMinimumHeight(38)
            if index in (1, 2):
                button.setObjectName("StageFlowPrimary")
            button.clicked.connect(lambda _checked=False, target=signal: target.emit(self.current))
            buttons.addWidget(button, index // 2, index % 2)
            if index == 2:
                self.review_button = button
        replay = QPushButton("L2 回放验证", self.editor)
        replay.setMinimumHeight(38)
        replay.clicked.connect(self.replay_requested)
        buttons.addWidget(replay, 1, 1)
        editor.addLayout(buttons)

        hint = QLabel("其他阶段、人工调参、共享资源以及主流程保持原样。", self.editor)
        hint.setObjectName("StageFlowHint")
        hint.setWordWrap(True)
        editor.addWidget(hint)
        controls.addWidget(self.editor)

        locate = QPushButton("在节点画布定位此分组 ↗", content)
        locate.setMinimumHeight(34)
        locate.clicked.connect(lambda: self.locate_requested.emit(self.current))
        controls.addWidget(locate)
        controls.addStretch(1)

        scroll.setWidget(content)
        dock_outer.addWidget(scroll, 1)
        root.addWidget(self.dock, 0)

    def refresh(self, project, outline_stages, running, *, preferred="", allow_empty=False):
        cards, edges, side = stage_flow(project, outline_stages)
        self.empty.setVisible(not cards and allow_empty)
        self.view.setVisible(bool(cards))
        self.dock.setVisible(bool(cards))
        self.outline_menu.setVisible(bool(outline_stages))
        self.first_stage_btn.setEnabled(not running)
        if not cards:
            self.current = ""
            self.cards, self.edges, self.side = cards, edges, side
            return allow_empty
        before = self.cards.get(self.current)
        redraw = (cards, edges, side) != (self.cards, self.edges, self.side)
        self.cards, self.edges, self.side = cards, edges, side
        chosen = preferred if preferred in cards else self.current if self.current in cards else next(iter(cards))
        changed = chosen != self.current or before != cards[chosen]
        self.current = chosen
        self.save_brief.setEnabled(not running)
        if changed:
            self.brief.setPlainText(cards[chosen].brief)
        if redraw or changed:
            self._render()
        return True

    def set_pending(self, records):
        counts = Counter(row.get("scope_group_id") for row in records)
        if counts != self.counts:
            self.counts = counts
            if self.current:
                self._render()

    def _select(self, group_id):
        if group_id != self.current:
            self.current = group_id
            self.brief.setPlainText(self.cards[group_id].brief)
            self._render()

    def _render(self):
        card = self.cards[self.current]
        resource = card.is_resource_group
        count = self.counts[self.current]
        pending = f" · {count} 条待审" if count and not resource else ""
        self.scope_pill.setText("只读共享资源" if resource else "AI 编辑 · 仅此阶段")
        self.scope_pill.setObjectName("StageFlowPillResource" if resource else "StageFlowPill")
        self.scope_pill.style().unpolish(self.scope_pill)
        self.scope_pill.style().polish(self.scope_pill)
        self.heading.setText(f"{'共享资源' if resource else '当前任务'}：{card.title} · {card.state}{pending}")
        self.members_label.setText(card.member_summary or card.state)
        self.editor.setEnabled(not resource)
        self.editor.setVisible(not resource)
        self.resource_hint.setVisible(resource)
        self.review_button.setText(f"审阅当前阶段补丁 ({count})" if count else "审阅当前阶段补丁")
        self.review_button.setEnabled(count > 0)
        self.view.render_flow(self.cards, self.edges, self.side, self.current, self.counts)
