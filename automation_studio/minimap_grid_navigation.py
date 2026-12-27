"""Memory-free minimap grid room locator and deterministic BFS route planner.

This module owns only typed resource validation, pure pixel-grid cell
classification on an immutable FrameSnapshot, deterministic 4-neighbor BFS
routing over observed/authored room topology, and canonical spatial
ActionTarget projection for directional doorways. It never captures frames,
grants input authority, or runs a second scheduler/runner.
"""

from __future__ import annotations

from collections import deque
from hashlib import sha256
import json
from math import isfinite
from statistics import median
from typing import Any, Mapping

from automation_studio.output_dispatch_final_admission import (
    OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot

MINIMAP_GRID_RESOURCE_TYPE = "minimap_grid_profile"
MINIMAP_GRID_SCHEMA = "minimap_grid_profile_v1"
MINIMAP_ROUTE_SPEC = "vision.minimap_grid_route"
MINIMAP_RESET_SPEC = "logic.reset_minimap_route_state"
MINIMAP_ROUTE_OP = "minimap_grid_route"
MINIMAP_RESET_OP = "reset_minimap_route_state"
MINIMAP_ROUTE_RESULT_SCHEMA = "minimap_grid_route_result_v1"

MINIMAP_DIRECTIONS: tuple[str, ...] = ("right", "down", "left", "up")
_DIR_DELTAS: tuple[tuple[str, int, int], ...] = (
    ("right", 0, 1),
    ("down", 1, 0),
    ("left", 0, -1),
    ("up", -1, 0),
)
_SUPPORTED_GOAL_MODES = frozenset({"target_marker", "fixed_cell", "explore_unvisited"})
_SUPPORTED_COORDINATE_SPACES = frozenset({"window_client", "screen"})


def _parse_hex_rgb(value: Any) -> tuple[int, int, int]:
    text = str(value or "").strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        raise ValueError(f"MINIMAP_COLOR_HEX_INVALID: {value!r}")
    try:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except ValueError as exc:
        raise ValueError(f"MINIMAP_COLOR_HEX_INVALID: {value!r}") from exc


def _parse_color_marker(raw: Any, label: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"MINIMAP_MARKER_INVALID: {label} entry must be an object")
    rgb = _parse_hex_rgb(raw.get("color"))
    tol_raw = raw.get("tolerance", 18)
    if isinstance(tol_raw, bool) or not isinstance(tol_raw, (int, float)):
        raise ValueError(f"MINIMAP_MARKER_TOLERANCE_INVALID: {label}")
    tolerance = int(tol_raw)
    if not 0 <= tolerance <= 255:
        raise ValueError(f"MINIMAP_MARKER_TOLERANCE_OUT_OF_RANGE: {label}")
    ratio_raw = raw.get("min_ratio", 0.05)
    if isinstance(ratio_raw, bool) or not isinstance(ratio_raw, (int, float)) or not isfinite(float(ratio_raw)):
        raise ValueError(f"MINIMAP_MARKER_MIN_RATIO_INVALID: {label}")
    min_ratio = float(ratio_raw)
    if not 0.0 < min_ratio <= 1.0:
        raise ValueError(f"MINIMAP_MARKER_MIN_RATIO_OUT_OF_RANGE: {label}")
    return {
        "color": "#%02X%02X%02X" % rgb,
        "rgb": [rgb[0], rgb[1], rgb[2]],
        "tolerance": tolerance,
        "min_ratio": min_ratio,
    }


def _parse_cell(raw: Any, *, rows: int, cols: int, label: str) -> tuple[int, int]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError(f"MINIMAP_CELL_INVALID: {label} must be [row, col]")
    r_raw, c_raw = raw[0], raw[1]
    if isinstance(r_raw, bool) or isinstance(c_raw, bool) or not isinstance(r_raw, int) or not isinstance(c_raw, int):
        raise ValueError(f"MINIMAP_CELL_NOT_INT: {label}")
    if not (0 <= r_raw < rows and 0 <= c_raw < cols):
        raise ValueError(f"MINIMAP_CELL_OUT_OF_BOUNDS: {label}=({r_raw},{c_raw}) grid={rows}x{cols}")
    return r_raw, c_raw


def _parse_edge_list(raw: Any, *, rows: int, cols: int, label: str) -> list[list[list[int]]]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"MINIMAP_EDGES_INVALID: {label} must be a list")
    edges: list[list[list[int]]] = []
    seen: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    for idx, pair in enumerate(raw):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"MINIMAP_EDGE_PAIR_INVALID: {label}[{idx}]")
        a = _parse_cell(pair[0], rows=rows, cols=cols, label=f"{label}[{idx}][0]")
        b = _parse_cell(pair[1], rows=rows, cols=cols, label=f"{label}[{idx}][1]")
        if abs(a[0] - b[0]) + abs(a[1] - b[1]) != 1:
            raise ValueError(f"MINIMAP_EDGE_NOT_ADJACENT: {label}[{idx}] {a}->{b}")
        key = (a, b) if a <= b else (b, a)
        if key not in seen:
            seen.add(key)
            edges.append([[key[0][0], key[0][1]], [key[1][0], key[1][1]]])
    return edges


def parse_minimap_grid_profile(value: Any) -> dict[str, Any]:
    """Validate and normalize a minimap_grid_profile_v1 resource payload."""
    if not isinstance(value, Mapping):
        raise ValueError("MINIMAP_PROFILE_INVALID: profile must be an object")
    if value.get("schema_version") != MINIMAP_GRID_SCHEMA:
        raise ValueError(f"MINIMAP_PROFILE_SCHEMA_UNSUPPORTED: {value.get('schema_version')!r}")

    rows = value.get("rows")
    cols = value.get("cols")
    if isinstance(rows, bool) or not isinstance(rows, int) or not 1 <= rows <= 16:
        raise ValueError("MINIMAP_GRID_ROWS_OUT_OF_RANGE: must be int in 1..16")
    if isinstance(cols, bool) or not isinstance(cols, int) or not 1 <= cols <= 16:
        raise ValueError("MINIMAP_GRID_COLS_OUT_OF_RANGE: must be int in 1..16")

    raw_roi = value.get("roi")
    if not isinstance(raw_roi, Mapping):
        raise ValueError("MINIMAP_ROI_REQUIRED: roi must be an object")
    roi_unit = str(raw_roi.get("unit", "pixel") or "pixel").strip().lower()
    if roi_unit not in {"pixel", "normalized"}:
        raise ValueError(f"MINIMAP_ROI_UNIT_UNSUPPORTED: {roi_unit!r}")
    roi_space = str(raw_roi.get("coordinate_space", raw_roi.get("space", "window_client")) or "window_client").strip()
    if roi_space not in _SUPPORTED_COORDINATE_SPACES:
        raise ValueError(f"MINIMAP_ROI_COORDINATE_SPACE_UNSUPPORTED: {roi_space!r}")
    try:
        rx = float(raw_roi["x"])
        ry = float(raw_roi["y"])
        rw = float(raw_roi["width"])
        rh = float(raw_roi["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("MINIMAP_ROI_GEOMETRY_INVALID: x/y/width/height required") from exc
    if not all(isfinite(v) for v in (rx, ry, rw, rh)) or rw <= 0.0 or rh <= 0.0 or rx < 0.0 or ry < 0.0:
        raise ValueError("MINIMAP_ROI_GEOMETRY_OUT_OF_RANGE")
    if roi_unit == "normalized" and (rx + rw > 1.0001 or ry + rh > 1.0001):
        raise ValueError("MINIMAP_ROI_NORMALIZED_OUT_OF_BOUNDS")

    inset_raw = value.get("cell_inset_ratio", 0.15)
    if isinstance(inset_raw, bool) or not isinstance(inset_raw, (int, float)) or not isfinite(float(inset_raw)):
        raise ValueError("MINIMAP_CELL_INSET_INVALID")
    cell_inset_ratio = float(inset_raw)
    if not 0.0 <= cell_inset_ratio < 0.45:
        raise ValueError("MINIMAP_CELL_INSET_OUT_OF_RANGE: must be in [0.0, 0.45)")

    raw_player = value.get("player_markers")
    if not isinstance(raw_player, (list, tuple)) or not raw_player:
        raise ValueError("MINIMAP_PLAYER_MARKERS_REQUIRED")
    player_markers = [_parse_color_marker(item, "player_markers") for item in raw_player]

    raw_target = value.get("target_markers") or []
    if not isinstance(raw_target, (list, tuple)):
        raise ValueError("MINIMAP_TARGET_MARKERS_INVALID")
    target_markers = [_parse_color_marker(item, "target_markers") for item in raw_target]
    raw_waypoints = value.get("waypoint_markers") or []
    if not isinstance(raw_waypoints, (list, tuple)):
        raise ValueError("MINIMAP_WAYPOINT_MARKERS_INVALID")
    waypoint_markers = [_parse_color_marker(item, "waypoint_markers") for item in raw_waypoints]

    raw_room = value.get("room_markers") or []
    if not isinstance(raw_room, (list, tuple)):
        raise ValueError("MINIMAP_ROOM_MARKERS_INVALID")
    room_markers = [_parse_color_marker(item, "room_markers") for item in raw_room]

    raw_explicit_cells = value.get("explicit_cells") or []
    if not isinstance(raw_explicit_cells, (list, tuple)):
        raise ValueError("MINIMAP_EXPLICIT_CELLS_INVALID")
    explicit_cells: list[list[int]] = []
    seen_cells: set[tuple[int, int]] = set()
    for idx, item in enumerate(raw_explicit_cells):
        cell = _parse_cell(item, rows=rows, cols=cols, label=f"explicit_cells[{idx}]")
        if cell not in seen_cells:
            seen_cells.add(cell)
            explicit_cells.append([cell[0], cell[1]])

    explicit_edges = _parse_edge_list(value.get("explicit_edges"), rows=rows, cols=cols, label="explicit_edges")
    blocked_edges = _parse_edge_list(value.get("blocked_edges"), rows=rows, cols=cols, label="blocked_edges")

    goal_mode = str(value.get("goal_mode", "target_marker") or "target_marker").strip().lower()
    if goal_mode not in _SUPPORTED_GOAL_MODES:
        raise ValueError(f"MINIMAP_GOAL_MODE_UNSUPPORTED: {goal_mode!r}")

    fixed_target_cell: list[int] | None = None
    if value.get("fixed_target_cell") is not None:
        ft = _parse_cell(value.get("fixed_target_cell"), rows=rows, cols=cols, label="fixed_target_cell")
        fixed_target_cell = [ft[0], ft[1]]
    if goal_mode == "fixed_cell" and fixed_target_cell is None:
        raise ValueError("MINIMAP_FIXED_TARGET_CELL_REQUIRED")
    if goal_mode == "target_marker" and not target_markers:
        raise ValueError("MINIMAP_TARGET_MARKERS_REQUIRED_FOR_TARGET_MARKER_MODE")

    raw_variants = value.get("layout_variants", [])
    if not isinstance(raw_variants, (list, tuple)):
        raise ValueError("MINIMAP_LAYOUT_VARIANTS_INVALID")
    if raw_variants and (not room_markers or goal_mode == "explore_unvisited"):
        raise ValueError("MINIMAP_LAYOUT_VARIANTS_REQUIRE_ROOM_MARKERS_AND_EXPLICIT_GOAL")
    layout_variants = []
    layout_signatures: set[str] = set()
    for index, variant in enumerate(raw_variants):
        if not isinstance(variant, Mapping):
            raise ValueError(f"MINIMAP_LAYOUT_VARIANT_INVALID:{index}")
        raw_cells = variant.get("occupied_cells")
        if not isinstance(raw_cells, (list, tuple)) or not raw_cells:
            raise ValueError(f"MINIMAP_LAYOUT_OCCUPIED_CELLS_REQUIRED:{index}")
        cells = {
            _parse_cell(cell, rows=rows, cols=cols, label=f"layout_variants[{index}].occupied_cells")
            for cell in raw_cells
        }
        target = _parse_cell(
            variant.get("target_cell"), rows=rows, cols=cols, label=f"layout_variants[{index}].target_cell"
        )
        if target not in cells or (fixed_target_cell is not None and tuple(fixed_target_cell) != target):
            raise ValueError(f"MINIMAP_LAYOUT_TARGET_CELL_MISMATCH:{index}")
        layout_id = _layout_fingerprint(rows, cols, cells, target)
        if layout_id in layout_signatures:
            raise ValueError(f"MINIMAP_LAYOUT_VARIANTS_VISUALLY_AMBIGUOUS:{index}")
        layout_signatures.add(layout_id)
        topology = {}
        for edge_kind in ("explicit_edges", "blocked_edges"):
            edges = _parse_edge_list(
                variant.get(edge_kind), rows=rows, cols=cols, label=f"layout_variants[{index}].{edge_kind}"
            )
            if any(tuple(endpoint) not in cells for edge in edges for endpoint in edge):
                raise ValueError(f"MINIMAP_LAYOUT_EDGE_OUTSIDE_OCCUPIED_CELLS:{index}:{edge_kind}")
            topology[edge_kind] = sorted(edges)
        layout_variants.append({
            "layout_id": layout_id,
            "occupied_cells": [list(cell) for cell in sorted(cells)],
            "target_cell": list(target),
            **topology,
        })

    fallback_explore = bool(value.get("fallback_explore_unvisited", False))

    raw_doors = value.get("door_targets_by_direction") or {}
    if not isinstance(raw_doors, Mapping):
        raise ValueError("MINIMAP_DOOR_TARGETS_INVALID: must be an object")
    door_targets: dict[str, dict[str, Any]] = {}
    for direction, spec in raw_doors.items():
        dkey = str(direction or "").strip().lower()
        if dkey not in MINIMAP_DIRECTIONS:
            raise ValueError(f"MINIMAP_DOOR_DIRECTION_UNSUPPORTED: {direction!r}")
        if not isinstance(spec, Mapping):
            raise ValueError(f"MINIMAP_DOOR_TARGET_INVALID: {dkey}")
        try:
            dx = float(spec["x"])
            dy = float(spec["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"MINIMAP_DOOR_TARGET_XY_REQUIRED: {dkey}") from exc
        if not (isfinite(dx) and isfinite(dy)):
            raise ValueError(f"MINIMAP_DOOR_TARGET_XY_NONFINITE: {dkey}")
        dspace = str(spec.get("coordinate_space", roi_space) or roi_space).strip()
        if dspace not in _SUPPORTED_COORDINATE_SPACES:
            raise ValueError(f"MINIMAP_DOOR_TARGET_SPACE_UNSUPPORTED: {dkey}:{dspace!r}")
        door_targets[dkey] = {"x": dx, "y": dy, "coordinate_space": dspace}

    max_age_raw = value.get("door_target_max_age_ms", 2500)
    if isinstance(max_age_raw, bool) or not isinstance(max_age_raw, int) or not 50 <= max_age_raw <= 30000:
        raise ValueError("MINIMAP_DOOR_TARGET_MAX_AGE_OUT_OF_RANGE: must be int in 50..30000")

    corridor_reference = None
    if value.get("corridor_reference") is not None:
        raw_reference = value["corridor_reference"]
        if not isinstance(raw_reference, Mapping):
            raise ValueError("MINIMAP_CORRIDOR_REFERENCE_INVALID")
        corridor_reference = {
            name: _parse_color_marker(raw_reference.get(name), f"corridor_reference.{name}")
            for name in ("player", "landmark")
        }
        for name, marker in corridor_reference.items():
            min_pixels = raw_reference[name].get("min_pixels")
            if type(min_pixels) is not int or min_pixels < 1:
                raise ValueError(f"MINIMAP_CORRIDOR_REFERENCE_MIN_PIXELS_REQUIRED:{name}")
            marker["min_pixels"] = min_pixels
        offset_y = raw_reference["player"].get("offset_y", 0)
        if type(offset_y) not in (int, float) or not isfinite(offset_y):
            raise ValueError("MINIMAP_CORRIDOR_PLAYER_OFFSET_INVALID")
        corridor_reference["player"]["offset_y"] = float(offset_y)

    return {
        "schema_version": MINIMAP_GRID_SCHEMA,
        "rows": rows,
        "cols": cols,
        "roi": {
            "x": rx,
            "y": ry,
            "width": rw,
            "height": rh,
            "unit": roi_unit,
            "coordinate_space": roi_space,
        },
        "cell_inset_ratio": cell_inset_ratio,
        "player_markers": player_markers,
        "target_markers": target_markers,
        "waypoint_markers": waypoint_markers,
        "visit_waypoint_markers_first": bool(value.get("visit_waypoint_markers_first", False)),
        "room_markers": room_markers,
        "explicit_cells": explicit_cells,
        "explicit_edges": explicit_edges,
        "blocked_edges": blocked_edges,
        "layout_variants": layout_variants,
        "goal_mode": goal_mode,
        "fixed_target_cell": fixed_target_cell,
        "fallback_explore_unvisited": fallback_explore,
        "door_targets_by_direction": door_targets,
        "door_target_max_age_ms": max_age_raw,
        **({"corridor_reference": corridor_reference} if corridor_reference else {}),
    }


def _layout_fingerprint(
    rows: int, cols: int, cells: set[tuple[int, int]], target: tuple[int, int]
) -> str:
    topology = json.dumps([rows, cols, sorted(cells), target], separators=(",", ":"))
    return f"layout.{sha256(topology.encode('ascii')).hexdigest()}"


def _marker_match_ratio(cell_bgr: Any, markers: list[dict[str, Any]], np: Any) -> float:
    if not markers or cell_bgr.size == 0:
        return 0.0
    best = 0.0
    b = cell_bgr[:, :, 0].astype(np.int16)
    g = cell_bgr[:, :, 1].astype(np.int16)
    r = cell_bgr[:, :, 2].astype(np.int16)
    total = float(b.size)
    for marker in markers:
        mr, mg, mb = marker["rgb"]
        tol = int(marker["tolerance"])
        mask = (np.abs(r - mr) <= tol) & (np.abs(g - mg) <= tol) & (np.abs(b - mb) <= tol)
        ratio = float(np.count_nonzero(mask)) / total
        if ratio >= float(marker["min_ratio"]) and ratio > best:
            best = ratio
    return best


def minimap_grid_axis_spans(origin: int, extent: int, count: int, inset: float = 0.0) -> list[tuple[int, int]]:
    step = extent / count
    spans = []
    for index in range(count):
        start = origin + round((index + inset) * step)
        end = origin + round((index + 1.0 - inset) * step)
        spans.append((start, end if end > start else min(origin + extent, start + 1)))
    return spans


def classify_minimap_grid_on_frame(
    frame: FrameSnapshot,
    profile: Mapping[str, Any],
) -> dict[str, Any]:
    """Classify every cell of the configured minimap grid on an immutable FrameSnapshot."""
    import numpy as np  # type: ignore
    from automation_studio.runtime_plan.headless_color_probe import _frame_to_bgr

    bgr = _frame_to_bgr(frame)
    frame_h, frame_w = int(bgr.shape[0]), int(bgr.shape[1])
    roi = profile["roi"]
    if roi["unit"] == "normalized":
        x0 = int(round(float(roi["x"]) * frame_w))
        y0 = int(round(float(roi["y"]) * frame_h))
        rw = int(round(float(roi["width"]) * frame_w))
        rh = int(round(float(roi["height"]) * frame_h))
    else:
        origin_x = int(frame.region[0]) if frame.region else 0
        origin_y = int(frame.region[1]) if frame.region else 0
        x0 = int(round(float(roi["x"]))) - origin_x
        y0 = int(round(float(roi["y"]))) - origin_y
        rw = int(round(float(roi["width"])))
        rh = int(round(float(roi["height"])))

    if x0 < 0 or y0 < 0 or rw <= 0 or rh <= 0 or x0 + rw > frame_w or y0 + rh > frame_h:
        raise ValueError(
            f"MINIMAP_ROI_OUTSIDE_FRAME: roi=({x0},{y0},{rw},{rh}) frame={frame_w}x{frame_h}"
        )

    rows = int(profile["rows"])
    cols = int(profile["cols"])
    inset = float(profile["cell_inset_ratio"])
    row_spans = minimap_grid_axis_spans(y0, rh, rows, inset)
    col_spans = minimap_grid_axis_spans(x0, rw, cols, inset)

    player_markers = list(profile.get("player_markers") or [])
    target_markers = list(profile.get("target_markers") or [])
    waypoint_markers = list(profile.get("waypoint_markers") or [])
    room_markers = list(profile.get("room_markers") or [])
    explicit_cells = {(int(c[0]), int(c[1])) for c in (profile.get("explicit_cells") or [])}
    explicit_edge_cells: set[tuple[int, int]] = set()
    for a, b in (profile.get("explicit_edges") or []):
        explicit_edge_cells.add((int(a[0]), int(a[1])))
        explicit_edge_cells.add((int(b[0]), int(b[1])))

    player_cells: list[tuple[int, int]] = []
    target_cells: list[tuple[int, int]] = []
    waypoint_cells: list[tuple[int, int]] = []
    occupied_cells: set[tuple[int, int]] = set(explicit_cells) | explicit_edge_cells
    visible_cells: set[tuple[int, int]] = set()
    cell_states: list[dict[str, Any]] = []

    for r, (cy0, cy1) in enumerate(row_spans):
        for c, (cx0, cx1) in enumerate(col_spans):
            patch = bgr[cy0:cy1, cx0:cx1]
            p_ratio = _marker_match_ratio(patch, player_markers, np)
            t_ratio = _marker_match_ratio(patch, target_markers, np)
            rm_ratio = _marker_match_ratio(patch, room_markers, np)

            is_player = p_ratio > 0.0
            is_target = t_ratio > 0.0
            is_waypoint = bool(waypoint_markers and _marker_match_ratio(patch, waypoint_markers, np))
            if is_player or is_target or is_waypoint or rm_ratio > 0.0:
                visible_cells.add((r, c))
            if room_markers:
                is_room = is_player or is_target or rm_ratio > 0.0 or (r, c) in occupied_cells
            elif explicit_cells or explicit_edge_cells:
                is_room = (r, c) in occupied_cells or is_player or is_target
            else:
                is_room = True

            if is_player:
                player_cells.append((r, c))
            if is_target:
                target_cells.append((r, c))
            if is_waypoint:
                waypoint_cells.append((r, c))
            if is_room or is_waypoint:
                occupied_cells.add((r, c))

            role = "player" if is_player else "target" if is_target else "room" if is_room else "void"
            cell_states.append(
                {
                    "cell": [r, c],
                    "cell_id": f"r{r}_c{c}",
                    "role": role,
                    "player_ratio": round(p_ratio, 4),
                    "target_ratio": round(t_ratio, 4),
                    "room_ratio": round(rm_ratio, 4),
                }
            )

    relative_position = None
    player_position = None
    reference = profile.get("corridor_reference")
    if reference and len(player_cells) == 1:
        from automation_studio.unified_perception import _component_instances_from_mask

        points = {}
        color_pixels = bgr.astype(np.int16)
        for name, marker in reference.items():
            color = np.asarray(marker["rgb"][::-1], dtype=np.int16)
            mask = (np.abs(color_pixels - color) <= marker["tolerance"]).all(axis=2)
            instances, complete, _ = _component_instances_from_mask(
                mask, min_pixels=marker["min_pixels"], max_instances=2, connectivity=8,
            )
            if not complete or len(instances) != 1:
                break
            points[name] = (instances[0].point_x, instances[0].point_y)
        if len(points) == 2:
            px, py = points["player"]
            py += reference["player"]["offset_y"]
            relative_position = [px - points["landmark"][0], py - points["landmark"][1]]
            origin = frame.region or (0, 0)
            player_position = [px + origin[0], py + origin[1]]

    return {
        "player_cells": [[r, c] for r, c in player_cells],
        "target_cells": [[r, c] for r, c in target_cells],
        "waypoint_cells": [[r, c] for r, c in waypoint_cells],
        "occupied_cells": [[r, c] for r, c in sorted(occupied_cells)],
        "visible_cells": [[r, c] for r, c in sorted(visible_cells)],
        "cell_states": cell_states,
        "roi_pixels": {"x": x0, "y": y0, "width": rw, "height": rh},
        **({"corridor_relative_position_px": relative_position} if relative_position is not None else {}),
        **({"corridor_player_position_px": player_position} if player_position is not None else {}),
    }


def _direction_between(a: tuple[int, int], b: tuple[int, int]) -> str:
    dr = b[0] - a[0]
    dc = b[1] - a[1]
    for name, d_r, d_c in _DIR_DELTAS:
        if (dr, dc) == (d_r, d_c):
            return name
    raise ValueError(f"MINIMAP_NON_ADJACENT_STEP: {a}->{b}")


def _bfs_shortest_path(
    start: tuple[int, int],
    goals: set[tuple[int, int]],
    *,
    occupied: set[tuple[int, int]],
    explicit_edges: set[tuple[tuple[int, int], tuple[int, int]]] | None,
    blocked_edges: set[tuple[tuple[int, int], tuple[int, int]]],
    preferred_target: tuple[int, int] | None = None,
) -> list[tuple[int, int]] | None:
    if not goals:
        return None
    reached = start if start in goals else None
    queue: deque[tuple[int, int]] = deque([start])
    parent: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
    while queue and reached is None:
        cur = queue.popleft()
        for _name, dr, dc in _DIR_DELTAS:
            nxt = (cur[0] + dr, cur[1] + dc)
            if nxt in parent or nxt not in occupied:
                continue
            edge_key = (cur, nxt) if cur <= nxt else (nxt, cur)
            if edge_key in blocked_edges:
                continue
            if explicit_edges is not None and edge_key not in explicit_edges:
                continue
            parent[nxt] = cur
            if preferred_target is None and nxt in goals:
                reached = nxt
                break
            queue.append(nxt)
    if preferred_target is not None:
        target_row, target_col = preferred_target
        reached = min(
            goals.intersection(parent),
            key=lambda cell: (abs(cell[0] - target_row) + abs(cell[1] - target_col), cell),
            default=None,
        )
    if reached is None:
        return None
    path = []
    while reached is not None:
        path.append(reached)
        reached = parent[reached]
    return path[::-1]


def plan_minimap_route(
    observed: Mapping[str, Any],
    profile: Mapping[str, Any],
    *,
    previous_cell: tuple[int, int] | None = None,
    visited_cells: set[tuple[int, int]] | None = None,
    previous_layout_id: str = "",
) -> dict[str, Any]:
    """Compute next doorway direction from classified minimap cells using BFS."""
    player_cells = [(int(c[0]), int(c[1])) for c in (observed.get("player_cells") or [])]
    target_cells = [(int(c[0]), int(c[1])) for c in (observed.get("target_cells") or [])]
    occupied = {(int(c[0]), int(c[1])) for c in (observed.get("occupied_cells") or [])}
    visited = set(visited_cells or set())

    base_out = {
        "schema_version": MINIMAP_ROUTE_RESULT_SCHEMA,
        "layout_id": "",
        "route_stage": "target",
        "previous_cell": [previous_cell[0], previous_cell[1]] if previous_cell is not None else None,
        "occupied_cells": [[r, c] for r, c in sorted(occupied)],
        "cell_states": list(observed.get("cell_states") or []),
        "roi_pixels": dict(observed.get("roi_pixels") or {}),
        **({"corridor_relative_position_px": list(observed["corridor_relative_position_px"])}
           if "corridor_relative_position_px" in observed else {}),
    }

    if len(player_cells) == 0:
        return {
            **base_out,
            "ok": False,
            "status": "player_missing",
            "detail": "MINIMAP_PLAYER_MARKER_NOT_FOUND",
            "current_cell": None,
            "current_cell_id": "",
            "target_cell": [target_cells[0][0], target_cells[0][1]] if len(target_cells) == 1 else None,
            "target_cell_id": f"r{target_cells[0][0]}_c{target_cells[0][1]}" if len(target_cells) == 1 else "",
            "room_changed": False,
            "at_target": False,
            "next_direction": "none",
            "next_cell": None,
            "remaining_hops": -1,
            "planned_path": [],
            "visited_cells": [[r, c] for r, c in sorted(visited)],
        }
    if len(player_cells) > 1:
        return {
            **base_out,
            "ok": False,
            "status": "player_ambiguous",
            "detail": f"MINIMAP_PLAYER_MARKER_AMBIGUOUS: count={len(player_cells)}",
            "current_cell": None,
            "current_cell_id": "",
            "target_cell": [target_cells[0][0], target_cells[0][1]] if len(target_cells) == 1 else None,
            "target_cell_id": f"r{target_cells[0][0]}_c{target_cells[0][1]}" if len(target_cells) == 1 else "",
            "room_changed": False,
            "at_target": False,
            "next_direction": "none",
            "next_cell": None,
            "remaining_hops": -1,
            "planned_path": [],
            "visited_cells": [[r, c] for r, c in sorted(visited)],
        }

    current_cell = player_cells[0]
    occupied.add(current_cell)
    visited.add(current_cell)
    room_changed = previous_cell is not None and current_cell != previous_cell
    current_cell_id = f"r{current_cell[0]}_c{current_cell[1]}"

    goal_mode = str(profile.get("goal_mode", "target_marker"))
    fallback_explore = bool(profile.get("fallback_explore_unvisited", False))
    waypoints = ({tuple(cell) for cell in observed.get("waypoint_cells", [])} - visited
                 if profile.get("visit_waypoint_markers_first") else set())
    if waypoints:
        base_out["route_stage"] = "waypoint"
    goals: set[tuple[int, int]] = set()
    explicit_goal_cell: tuple[int, int] | None = None

    if goal_mode == "fixed_cell":
        ft = profile["fixed_target_cell"]
        explicit_goal_cell = (int(ft[0]), int(ft[1]))
        goals = {explicit_goal_cell}
    elif goal_mode == "target_marker":
        if len(target_cells) == 1:
            explicit_goal_cell = target_cells[0]
            goals = {explicit_goal_cell}
        elif waypoints:
            pass  # The eventual target is only required once the waypoint stage ends.
        elif len(target_cells) > 1:
            return {
                **base_out,
                "ok": False,
                "status": "target_ambiguous",
                "detail": f"MINIMAP_TARGET_MARKER_AMBIGUOUS: count={len(target_cells)}",
                "current_cell": [current_cell[0], current_cell[1]],
                "current_cell_id": current_cell_id,
                "target_cell": None,
                "target_cell_id": "",
                "room_changed": room_changed,
                "at_target": False,
                "next_direction": "none",
                "next_cell": None,
                "remaining_hops": -1,
                "planned_path": [],
                "visited_cells": [[r, c] for r, c in sorted(visited)],
            }
        elif fallback_explore:
            base_out["route_stage"] = "explore"
            goals = occupied - visited
            if not goals:
                return {
                    **base_out,
                    "ok": False,
                    "status": "target_missing",
                    "detail": "MINIMAP_TARGET_MARKER_NOT_FOUND_AND_NO_UNVISITED_ROOMS",
                    "current_cell": [current_cell[0], current_cell[1]],
                    "current_cell_id": current_cell_id,
                    "target_cell": None,
                    "target_cell_id": "",
                    "room_changed": room_changed,
                    "at_target": False,
                    "next_direction": "none",
                    "next_cell": None,
                    "remaining_hops": -1,
                    "planned_path": [],
                    "visited_cells": [[r, c] for r, c in sorted(visited)],
                }
        else:
            return {
                **base_out,
                "ok": False,
                "status": "target_missing",
                "detail": "MINIMAP_TARGET_MARKER_NOT_FOUND",
                "current_cell": [current_cell[0], current_cell[1]],
                "current_cell_id": current_cell_id,
                "target_cell": None,
                "target_cell_id": "",
                "room_changed": room_changed,
                "at_target": False,
                "next_direction": "none",
                "next_cell": None,
                "remaining_hops": -1,
                "planned_path": [],
                "visited_cells": [[r, c] for r, c in sorted(visited)],
            }
    else:  # explore_unvisited
        if not waypoints:
            base_out["route_stage"] = "explore"
        goals = occupied - visited
        if not goals and not waypoints:
            return {
                **base_out,
                "ok": True,
                "status": "arrived",
                "detail": "MINIMAP_ALL_OCCUPIED_ROOMS_VISITED",
                "current_cell": [current_cell[0], current_cell[1]],
                "current_cell_id": current_cell_id,
                "target_cell": [current_cell[0], current_cell[1]],
                "target_cell_id": current_cell_id,
                "room_changed": room_changed,
                "at_target": True,
                "next_direction": "arrived",
                "next_cell": None,
                "remaining_hops": 0,
                "planned_path": [[current_cell[0], current_cell[1]]],
                "visited_cells": [[r, c] for r, c in sorted(visited)],
            }

    topology = profile
    visible = {tuple(cell) for cell in observed.get("visible_cells", [])}
    variants = profile.get("layout_variants") or []
    layout_id = ""
    if profile.get("room_markers") and explicit_goal_cell in visible:
        layout_id = _layout_fingerprint(profile["rows"], profile["cols"], visible, explicit_goal_cell)
    if variants:
        matched = next((variant for variant in variants if variant["layout_id"] == layout_id), None)
        layout_changed = bool(previous_layout_id and layout_id != previous_layout_id)
        if matched is None or layout_changed:
            return {
                **base_out,
                "ok": False,
                "status": "layout_changed" if matched is not None else "layout_unmatched",
                "detail": (
                    "MINIMAP_LAYOUT_CHANGED_WITHIN_ROUTE_SCOPE"
                    if matched is not None else "MINIMAP_LAYOUT_VARIANT_NOT_MATCHED"
                ),
                "current_cell": list(current_cell),
                "current_cell_id": current_cell_id,
                "target_cell": list(explicit_goal_cell) if explicit_goal_cell is not None else None,
                "target_cell_id": "",
                "room_changed": room_changed,
                "at_target": False,
                "next_direction": "none",
                "next_cell": None,
                "remaining_hops": -1,
                "planned_path": [],
                "visited_cells": [list(cell) for cell in sorted(visited)],
            }
        topology = matched
        occupied = visible
        base_out["occupied_cells"] = sorted([list(cell) for cell in occupied])
    base_out["layout_id"] = layout_id

    if not waypoints and explicit_goal_cell is not None and current_cell == explicit_goal_cell:
        return {
            **base_out,
            "ok": True,
            "status": "arrived",
            "detail": "MINIMAP_TARGET_CELL_REACHED",
            "current_cell": [current_cell[0], current_cell[1]],
            "current_cell_id": current_cell_id,
            "target_cell": [explicit_goal_cell[0], explicit_goal_cell[1]],
            "target_cell_id": current_cell_id,
            "room_changed": room_changed,
            "at_target": True,
            "next_direction": "arrived",
            "next_cell": None,
            "remaining_hops": 0,
            "planned_path": [[current_cell[0], current_cell[1]]],
            "visited_cells": [[r, c] for r, c in sorted(visited)],
        }

    explicit_edges = {tuple(sorted((tuple(a), tuple(b)))) for a, b in topology.get("explicit_edges", [])}
    blocked_edges = {tuple(sorted((tuple(a), tuple(b)))) for a, b in topology.get("blocked_edges", [])}
    path = _bfs_shortest_path(
        current_cell,
        waypoints or goals,
        occupied=occupied,
        explicit_edges=explicit_edges or None,
        blocked_edges=blocked_edges,
    )
    preferred = (min(waypoints, key=lambda cell: (abs(cell[0] - current_cell[0]) + abs(cell[1] - current_cell[1]), cell))
                 if waypoints else explicit_goal_cell if goal_mode == "target_marker" else None)
    if path is None and fallback_explore and preferred is not None:
        path = _bfs_shortest_path(
            current_cell,
            occupied - visited,
            occupied=occupied,
            explicit_edges=explicit_edges or None,
            blocked_edges=blocked_edges,
            preferred_target=preferred,
        )
        if path is not None:
            base_out["route_stage"] = "explore"
    if not path or len(path) < 2:
        t_cell = preferred if waypoints else explicit_goal_cell
        return {
            **base_out,
            "ok": False,
            "status": "unreachable",
            "detail": "MINIMAP_ROUTE_UNREACHABLE",
            "current_cell": [current_cell[0], current_cell[1]],
            "current_cell_id": current_cell_id,
            "target_cell": [t_cell[0], t_cell[1]] if t_cell is not None else None,
            "target_cell_id": f"r{t_cell[0]}_c{t_cell[1]}" if t_cell is not None else "",
            "room_changed": room_changed,
            "at_target": False,
            "next_direction": "none",
            "next_cell": None,
            "remaining_hops": -1,
            "planned_path": [],
            "visited_cells": [[r, c] for r, c in sorted(visited)],
        }

    next_cell = path[1]
    resolved_goal = path[-1]
    next_direction = _direction_between(current_cell, next_cell)
    return {
        **base_out,
        "ok": True,
        "status": "route_ready",
        "detail": f"MINIMAP_ROUTE_READY:{next_direction}",
        "current_cell": [current_cell[0], current_cell[1]],
        "current_cell_id": current_cell_id,
        "target_cell": [resolved_goal[0], resolved_goal[1]],
        "target_cell_id": f"r{resolved_goal[0]}_c{resolved_goal[1]}",
        "room_changed": room_changed,
        "at_target": False,
        "next_direction": next_direction,
        "next_cell": [next_cell[0], next_cell[1]],
        "remaining_hops": len(path) - 1,
        "planned_path": [[r, c] for r, c in path],
        "visited_cells": [[r, c] for r, c in sorted(visited)],
    }


def plan_corridor_hold(
    route: Mapping[str, Any],
    corridor: Mapping[str, Any],
    partition: Mapping[str, Any],
    velocities: Mapping[str, list[float]],
    directions: tuple[str, ...],
    max_hold_ms: int,
) -> dict[str, Any] | None:
    direction = route.get("next_direction")
    if (
        corridor.get("promoted") is not True or directions != (f"move_{direction}",)
        or not route.get("corridor_relative_position_px")
        or route.get("layout_id") != partition.get("layout_id")
        or route.get("current_cell_id") != partition.get("room_cell")
        or direction != partition.get("next_direction")
    ):
        return None
    axis = "x" if direction in {"left", "right"} else "y"
    samples = velocities.get(axis, [])
    if len(samples) < 3:
        return None
    speed = median(samples)
    distance = abs(corridor["displacement_px"]["xy".index(axis)])
    hold_ms = min(max_hold_ms, int(880 * distance / speed))
    if hold_ms <= 0:
        return None
    return {
        "hold_ms": hold_ms, "axis": axis, "direction": direction, "speed_px_per_s": speed,
        "sample_count": len(samples), "origin": route["current_cell"], "expected": route["next_cell"],
        "layout_id": route["layout_id"], "displacement_px": corridor["displacement_px"],
        "sample_refs": list(corridor["sample_refs"]),
    }


def measure_corridor_displacement(
    entry: Mapping[str, Any],
    approach: Mapping[str, Any],
    confirmed_exit: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Bind two room-relative visual positions to one confirmed adjacent hop."""
    observations = (entry, approach, confirmed_exit)
    routes = [observation.get("minimap_route", {}) for observation in observations]
    if not all(route.get("ok") for route in routes):
        return None
    start, near_door, exit_room = routes
    layout_id = start.get("layout_id")
    if (
        not layout_id or any(route.get("layout_id") != layout_id for route in routes)
        or start.get("scope") != near_door.get("scope") or start.get("scope") != exit_room.get("scope")
        or near_door["current_cell"] != start["current_cell"]
        or exit_room["current_cell"] != start["next_cell"]
    ):
        return None

    frame_ids = [observation.get("frame_id") for observation in observations]
    times = [float(observation.get("captured_at_monotonic") or 0) for observation in observations]
    if not all(frame_ids) or len(set(frame_ids)) != 3 or not 0 < times[0] < times[1] < times[2]:
        return None
    manifests = [observation.get("metadata", {}).get("frame_manifest", {}) for observation in observations]
    frame_identity = []
    for manifest in manifests:
        meta = manifest.get("metadata", {})
        if manifest.get("coordinate_space") != "window_client" or not meta.get("materialization_id"):
            return None
        frame_identity.append((
            manifest.get("provider_id"), manifest.get("region"),
            *(meta.get(field) for field in (
                "materialization_id", "captured_window_hwnd", "source_generation",
                "backend_generation", "device_generation", "window_generation",
            )),
        ))
    if not frame_identity[0] == frame_identity[1] == frame_identity[2]:
        return None
    positions = [route.get("corridor_relative_position_px") for route in (start, near_door)]
    if any(not isinstance(point, list) or len(point) != 2 for point in positions):
        return None
    displacement = [b - a for a, b in zip(*positions)]
    direction = start["next_direction"]
    _, row_delta, col_delta = next(delta for delta in _DIR_DELTAS if delta[0] == direction)
    if not all(isfinite(value) for value in displacement) or col_delta * displacement[0] + row_delta * displacement[1] <= 0:
        return None
    return {
        "layout_id": layout_id,
        "room_cell": start["current_cell_id"],
        "next_direction": direction,
        "frame_ids": frame_ids,
        "displacement_px": displacement,
    }


def build_minimap_door_action_target(
    *,
    scope: str,
    current_cell_id: str,
    next_direction: str,
    door_spec: Mapping[str, Any],
    frame_manifest: Mapping[str, Any],
    captured_at_monotonic: float,
    max_age_ms: int,
) -> dict[str, Any]:
    """Project an authored directional doorway point into a fresh spatial action_target_v1."""
    manifest = dict(frame_manifest or {})
    manifest_meta = dict(manifest.get("metadata") or {}) if isinstance(manifest.get("metadata"), Mapping) else {}

    def _pick_int(key: str) -> int:
        val = manifest.get(key)
        if val in (None, ""):
            val = manifest_meta.get(key, 0)
        try:
            return int(val or 0)
        except (TypeError, ValueError):
            return 0

    coordinate_space = str(door_spec.get("coordinate_space", "window_client") or "window_client")
    scene_identity = {
        "materialization_id": str(manifest.get("materialization_id", manifest_meta.get("materialization_id", "")) or ""),
        "source_generation": _pick_int("source_generation"),
        "backend_generation": _pick_int("backend_generation"),
        "device_generation": _pick_int("device_generation"),
        "window_generation": _pick_int("window_generation"),
        "coordinate_space": coordinate_space,
        "frame_id": str(manifest.get("frame_id", "") or ""),
    }
    waypoint_id = f"minimap_door:{scope}:{current_cell_id}:{next_direction}"
    return {
        "schema_version": "action_target_v1",
        "ok": True,
        "target_type": "point",
        "x": float(door_spec["x"]),
        "y": float(door_spec["y"]),
        "coordinate_space": coordinate_space,
        "metadata": {
            "source_kind": "minimap_grid_route",
            "target_reference_kind": "spatial",
            "target_waypoint_id": waypoint_id,
            "minimap_scope": scope,
            "current_cell_id": current_cell_id,
            "next_direction": next_direction,
            "dispatch_final_admission": {
                "contract": OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
                "required": True,
                "target_identity": "",
                "source_frame_captured_at_monotonic": float(captured_at_monotonic),
                "max_source_frame_age_ms": int(max_age_ms),
                "scene_identity": scene_identity,
                "position_revalidation": {
                    "configured": False,
                    "blocking_wait_allowed": False,
                    "automatic_coordinate_refresh": False,
                },
            },
        },
    }
