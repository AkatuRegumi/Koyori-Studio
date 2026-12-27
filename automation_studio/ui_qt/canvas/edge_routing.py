from __future__ import annotations

"""Shared presentation-only edge routing and waypoint geometry helpers.

These helpers read/write visual waypoints on ``BlueprintV2Edge.ui`` and build
Qt ``QPainterPath`` curves for both top-level ``EdgeItem`` and projected
``InstanceChildEdgeItem`` without introducing any second Edge or Runtime fact.
"""

from PySide6.QtCore import QPointF
from PySide6.QtGui import QPainterPath

from automation_studio.blueprint_v2 import BlueprintV2Edge

EDGE_DISPLAY_MODE_ALL = "all"
EDGE_DISPLAY_MODE_DIM_RESOURCES = "dim_resources"
EDGE_DISPLAY_MODE_SELECTED_ONLY = "selected_only"
EDGE_DISPLAY_MODES = (
    EDGE_DISPLAY_MODE_ALL,
    EDGE_DISPLAY_MODE_DIM_RESOURCES,
    EDGE_DISPLAY_MODE_SELECTED_ONLY,
)

EDGE_ROUTING_BEZIER = "bezier"
EDGE_ROUTING_ORTHOGONAL = "orthogonal"
EDGE_ROUTING_STYLES = (
    EDGE_ROUTING_BEZIER,
    EDGE_ROUTING_ORTHOGONAL,
)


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


def edge_waypoints(edge: BlueprintV2Edge) -> list[tuple[float, float]]:
    """Read presentation-only edge routing waypoints from ``edge.ui``."""
    ui = getattr(edge, "ui", None)
    if not isinstance(ui, dict):
        return []
    raw = ui.get("waypoints")
    if not isinstance(raw, (list, tuple)):
        return []
    points: list[tuple[float, float]] = []
    for item in raw:
        if isinstance(item, dict):
            try:
                points.append((float(item["x"]), float(item["y"])))
            except (KeyError, TypeError, ValueError):
                continue
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            try:
                points.append((float(item[0]), float(item[1])))
            except (TypeError, ValueError):
                continue
    return points


def set_edge_waypoints(
    edge: BlueprintV2Edge,
    points: list[tuple[float, float]] | tuple[tuple[float, float], ...],
) -> None:
    """Persist presentation-only routing waypoints in ``edge.ui`` without polluting semantics."""
    normalized = [
        {"x": round(float(pt[0]), 1), "y": round(float(pt[1]), 1)}
        for pt in (points or ())
    ]
    ui = getattr(edge, "ui", None)
    if not isinstance(ui, dict):
        ui = {}
        edge.ui = ui
    if normalized:
        ui["waypoints"] = normalized
    else:
        ui.pop("waypoints", None)


def suggest_waypoint_insert_index(
    start: QPointF,
    end: QPointF,
    waypoints: list[tuple[float, float]],
    click_pos: QPointF,
) -> int:
    """Insert a new waypoint along the segment closest to ``click_pos``."""
    chain = [start] + [QPointF(x, y) for x, y in waypoints] + [end]
    best_index = len(waypoints)
    best_dist = float("inf")
    for idx in range(len(chain) - 1):
        dist = _distance_to_segment(click_pos, chain[idx], chain[idx + 1])
        if dist < best_dist:
            best_dist = dist
            best_index = idx
    return best_index


def _rounded_polyline_path(points: list[QPointF], corner_radius: float = 8.0) -> QPainterPath:
    cleaned: list[QPointF] = []
    for pt in points:
        if not cleaned or _distance(cleaned[-1], pt) > 0.5:
            cleaned.append(pt)
    if len(cleaned) < 2:
        path = QPainterPath()
        if cleaned:
            path.moveTo(cleaned[0])
        return path
    simplified: list[QPointF] = [cleaned[0]]
    for idx in range(1, len(cleaned) - 1):
        prev_p = simplified[-1]
        cur_p = cleaned[idx]
        next_p = cleaned[idx + 1]
        if (abs(prev_p.x() - cur_p.x()) < 0.5 and abs(cur_p.x() - next_p.x()) < 0.5) or (
            abs(prev_p.y() - cur_p.y()) < 0.5 and abs(cur_p.y() - next_p.y()) < 0.5
        ):
            continue
        simplified.append(cur_p)
    simplified.append(cleaned[-1])

    path = QPainterPath(simplified[0])
    if len(simplified) == 2 or corner_radius <= 0.0:
        for pt in simplified[1:]:
            path.lineTo(pt)
        return path
    for idx in range(1, len(simplified) - 1):
        prev_p = simplified[idx - 1]
        cur_p = simplified[idx]
        next_p = simplified[idx + 1]
        len_in = _distance(prev_p, cur_p)
        len_out = _distance(cur_p, next_p)
        r = min(corner_radius, len_in * 0.45, len_out * 0.45)
        if r < 1.0:
            path.lineTo(cur_p)
            continue
        in_p = QPointF(
            cur_p.x() + (prev_p.x() - cur_p.x()) * (r / len_in),
            cur_p.y() + (prev_p.y() - cur_p.y()) * (r / len_in),
        )
        out_p = QPointF(
            cur_p.x() + (next_p.x() - cur_p.x()) * (r / len_out),
            cur_p.y() + (next_p.y() - cur_p.y()) * (r / len_out),
        )
        path.lineTo(in_p)
        path.quadTo(cur_p, out_p)
    path.lineTo(simplified[-1])
    return path


def build_edge_path(
    start: QPointF,
    end: QPointF,
    waypoints: list[tuple[float, float]] | tuple[tuple[float, float], ...] = (),
    routing_style: str = EDGE_ROUTING_BEZIER,
    *,
    min_bezier_dx: float = 80.0,
) -> QPainterPath:
    """Build either smooth Bezier or basic 90-degree orthogonal edge geometry."""
    wps = [QPointF(float(x), float(y)) for x, y in (waypoints or ())]
    if routing_style == EDGE_ROUTING_ORTHOGONAL:
        stub = 24.0
        s1 = QPointF(start.x() + stub, start.y())
        e1 = QPointF(end.x() - stub, end.y())
        if not wps:
            if e1.x() >= s1.x():
                mid_x = (s1.x() + e1.x()) * 0.5
                pts = [start, s1, QPointF(mid_x, start.y()), QPointF(mid_x, end.y()), e1, end]
            else:
                mid_y = (start.y() + end.y()) * 0.5
                if abs(end.y() - start.y()) < 48.0:
                    mid_y = start.y() + 64.0
                pts = [start, s1, QPointF(s1.x(), mid_y), QPointF(e1.x(), mid_y), e1, end]
            return _rounded_polyline_path(pts, corner_radius=8.0)
        pts = [start, s1]
        cur = s1
        for target in (*wps, e1):
            if abs(target.x() - cur.x()) >= abs(target.y() - cur.y()):
                pts.append(QPointF(target.x(), cur.y()))
            else:
                pts.append(QPointF(cur.x(), target.y()))
            pts.append(target)
            cur = target
        pts.append(end)
        return _rounded_polyline_path(pts, corner_radius=8.0)

    if not wps:
        path = QPainterPath(start)
        dx = max(abs(end.x() - start.x()) * 0.5, float(min_bezier_dx))
        c1 = QPointF(start.x() + dx, start.y())
        c2 = QPointF(end.x() - dx, end.y())
        path.cubicTo(c1, c2, end)
        return path

    chain = [start, *wps, end]
    path = QPainterPath(chain[0])
    last_seg = len(chain) - 2
    for idx in range(len(chain) - 1):
        p0 = chain[idx]
        p1 = chain[idx + 1]
        seg_len = max(1.0, _distance(p0, p1))
        if idx == 0:
            t0 = QPointF(max(abs(p1.x() - p0.x()) * 0.45, min(64.0, seg_len * 0.45)), 0.0)
        else:
            prev_p = chain[idx - 1]
            t0 = QPointF((p1.x() - prev_p.x()) * 0.25, (p1.y() - prev_p.y()) * 0.25)
        if idx == last_seg:
            t1 = QPointF(max(abs(p1.x() - p0.x()) * 0.45, min(64.0, seg_len * 0.45)), 0.0)
        else:
            next_p = chain[idx + 2]
            t1 = QPointF((next_p.x() - p0.x()) * 0.25, (next_p.y() - p0.y()) * 0.25)
        path.cubicTo(p0 + t0, p1 - t1, p1)
    return path


def build_binding_guide_path(
    start: QPointF,
    end: QPointF,
    *,
    direction: str,
    routing_style: str = EDGE_ROUTING_BEZIER,
) -> QPainterPath:
    """Build smooth Bezier or 90-degree orthogonal geometry for an instance binding guide."""
    is_input = str(direction) == "input"
    if routing_style == EDGE_ROUTING_ORTHOGONAL:
        stub = 22.0
        sign = -1.0 if is_input else 1.0
        s1 = QPointF(start.x() + sign * stub, start.y())
        e1 = QPointF(end.x() + sign * stub, end.y())
        if abs(s1.x() - e1.x()) < 1.0:
            pts = [start, s1, e1, end]
        else:
            mid_y = (start.y() + end.y()) * 0.5
            pts = [start, s1, QPointF(s1.x(), mid_y), QPointF(e1.x(), mid_y), e1, end]
        return _rounded_polyline_path(pts, corner_radius=8.0)

    path = QPainterPath(start)
    dx = max(abs(end.x() - start.x()) * 0.3, 28.0)
    direction_sign = 1.0 if is_input else -1.0
    path.cubicTo(
        QPointF(start.x() + direction_sign * dx, start.y()),
        QPointF(end.x() - direction_sign * dx, end.y()),
        end,
    )
    return path


__all__ = [
    "EDGE_DISPLAY_MODE_ALL",
    "EDGE_DISPLAY_MODE_DIM_RESOURCES",
    "EDGE_DISPLAY_MODE_SELECTED_ONLY",
    "EDGE_DISPLAY_MODES",
    "EDGE_ROUTING_BEZIER",
    "EDGE_ROUTING_ORTHOGONAL",
    "EDGE_ROUTING_STYLES",
    "build_binding_guide_path",
    "build_edge_path",
    "edge_waypoints",
    "set_edge_waypoints",
    "suggest_waypoint_insert_index",
]
