from __future__ import annotations

"""Pixel matchers extracted from the existing headless color proofs.

They accept one immutable frame, never capture, dispatch or grant authority.
"""
import json
from pathlib import Path
from typing import Any
from .capture_contract import FrameSnapshot
from .models import RuntimeNode, RuntimePlan
from .runner import RuntimeProbeResult, _color_points_for_node
from .headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD, _frame_to_bgr as _decode_frame

HEADLESS_COLOR_POINT_COORDINATE_CONTRACT = "screen_point_from_frame_region_offset_v0_1"
HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT = "screen_anchor_point_from_color_point_set_region_offset_v0_1"

def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, bytes):
            return {"bytes": len(value)}
        return str(value)


def _hex_to_rgb(value: Any) -> tuple[int, int, int]:
    text = str(value or "").strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        raise ValueError(f"invalid color hex={value!r}")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def _frame_to_bgr(frame: FrameSnapshot):
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc
    bgr, error = _decode_frame(frame, np, cv2)
    if bgr is None:
        raise ValueError("COLOR_FRAME_PAYLOAD_INVALID:" + error)
    return bgr


def _screen_to_local(frame: FrameSnapshot, x: int, y: int) -> tuple[int, int]:
    if frame.region is not None:
        return int(x) - int(frame.region[0]), int(y) - int(frame.region[1])
    return int(x), int(y)


def match_color_on_headless_frame(frame: FrameSnapshot, node: RuntimeNode, plan: RuntimePlan | None = None) -> RuntimeProbeResult:
    bgr = _frame_to_bgr(frame)
    params = dict(getattr(node, "params", {}) or {})
    resource_points, resource_space, resource_id = _color_points_for_node(plan, node)
    resource_point = dict(resource_points[0]) if resource_points else {}
    x = int(resource_point.get("x", params.get("mock_x", params.get("x", 0))))
    y = int(resource_point.get("y", params.get("mock_y", params.get("y", 0))))
    coordinate_space = str(resource_point.get("coordinate_space", resource_space or params.get("coordinate_space", "screen")) or "screen")
    local_x, local_y = _screen_to_local(frame, x, y)
    if local_x < 0 or local_y < 0 or local_x >= int(frame.width) or local_y >= int(frame.height):
        raise RuntimeError(f"color sample point outside frame: screen=({x},{y}) local=({local_x},{local_y}) frame={frame.width}x{frame.height}")
    target_color = str(resource_point.get("color", params.get("color", "#FFFFFF")) or "#FFFFFF")
    target_rgb = _hex_to_rgb(target_color)
    tolerance = int(resource_point.get("tolerance", params.get("tolerance", 0)) or 0)
    threshold = float(params.get("threshold", 0.0) or 0.0)
    pixel_bgr = [int(v) for v in bgr[local_y, local_x].tolist()[:3]]
    pixel_rgb = (pixel_bgr[2], pixel_bgr[1], pixel_bgr[0])
    channel_diffs = [abs(int(pixel_rgb[i]) - int(target_rgb[i])) for i in range(3)]
    max_diff = max(channel_diffs)
    score = max(0.0, 1.0 - (float(max_diff) / 255.0))
    matched = bool(max_diff <= tolerance and score >= threshold)
    point = {"x": x, "y": y}
    color_point = {"x": x, "y": y, "color": target_color, "coordinate_space": coordinate_space, "observed_color": "#%02X%02X%02X" % pixel_rgb, "max_diff": max_diff}
    recognition = {
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",
        "result_type": "color_match",
        "ok": True,
        "matched": matched,
        "hit": matched,
        "score": score,
        "threshold": threshold,
        "point": point,
        "center": point,
        "coordinate_space": coordinate_space,
        "source_node": node.id,
        "source_port": "result",
        "op": "color_match",
        "color": target_color,
        "observed_color": "#%02X%02X%02X" % pixel_rgb,
        "tolerance": tolerance,
        "points": [color_point],
        "matched_points": [color_point] if matched else [],
        "failed_points": [] if matched else [color_point],
        "point_count": 1,
        "matched_count": 1 if matched else 0,
        "failed_count": 0 if matched else 1,
        "headless_color_action_target_v0_1": True,
        "headless_runtime_route": True,
        "headless_runtime_provider": frame.provider_id,
        "coordinate_contract": HEADLESS_COLOR_POINT_COORDINATE_CONTRACT,
        "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        "metadata": {
            "headless_color_action_target_v0_1": True,
            "headless_runtime_route": True,
            "headless_runtime_provider": frame.provider_id,
            "coordinate_contract": HEADLESS_COLOR_POINT_COORDINATE_CONTRACT,
            "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "sample_point_contract": "ActionTarget xy equals the connected color resource point when present; otherwise the configured screen color sample point when matched=True",
            "color_points_resource_id": resource_id,
            "color_point_resource_input_v0_1": bool(resource_points),
            "target_rgb": list(target_rgb),
            "observed_rgb": list(pixel_rgb),
            "channel_diffs": channel_diffs,
            "max_diff": max_diff,
            "tolerance": tolerance,
            "point_count": 1,
            "matched_points": [color_point] if matched else [],
            "failed_points": [] if matched else [color_point],
            "frame_id": frame.frame_id,
            "source_region": list(frame.region) if frame.region is not None else None,
        },
    }
    return RuntimeProbeResult(ok=True, matched=matched, detail=f"headless_color_match matched={matched} score={score:.3f} point=({x},{y}) max_diff={max_diff} tolerance={tolerance}", recognition_result=_jsonable(recognition))


def _points_from_node(node: RuntimeNode, plan: RuntimePlan | None = None) -> list[dict[str, Any]]:
    params = dict(getattr(node, "params", {}) or {})
    raw_points = params.get("points", params.get("color_points", []))
    if (not isinstance(raw_points, list) or not raw_points) and plan is not None:
        binding = node.input_bindings.get("color_points")
        resource_id = str(getattr(binding, "resource_id", "") or getattr(binding, "source_node", "") or "") if binding else ""
        for resource in getattr(plan, "resources", []) or []:
            if str(getattr(resource, "id", "") or "") != resource_id:
                continue
            value = getattr(resource, "value", {})
            if isinstance(value, dict) and isinstance(value.get("points"), list):
                raw_points = value.get("points") or []
                break
    if not isinstance(raw_points, list):
        raw_points = []
    points: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_points):
        if not isinstance(raw, dict):
            continue
        points.append({
            "index": index,
            "name": str(raw.get("name", f"point_{index}")),
            "x": int(raw.get("x", 0) or 0),
            "y": int(raw.get("y", 0) or 0),
            "color": str(raw.get("color", "#FFFFFF")),
            "coordinate_space": str(raw.get("coordinate_space", params.get("coordinate_space", "screen")) or "screen"),
        })
    return points


def match_multi_color_on_headless_frame(frame: FrameSnapshot, node: RuntimeNode, plan: RuntimePlan | None = None) -> RuntimeProbeResult:
    bgr = _frame_to_bgr(frame)
    params = dict(getattr(node, "params", {}) or {})
    tolerance = int(params.get("tolerance", 0) or 0)
    threshold = float(params.get("threshold", 0.0) or 0.0)
    match_mode = str(params.get("match_mode", "all") or "all").lower()
    points = _points_from_node(node, plan)
    if not points:
        raise RuntimeError("multi_color_match requires at least one color point")
    evaluated: list[dict[str, Any]] = []
    matched_count = 0
    scores: list[float] = []
    for point in points:
        x = int(point["x"]); y = int(point["y"])
        local_x, local_y = _screen_to_local(frame, x, y)
        if local_x < 0 or local_y < 0 or local_x >= int(frame.width) or local_y >= int(frame.height):
            raise RuntimeError(f"multi_color sample point outside frame: screen=({x},{y}) local=({local_x},{local_y}) frame={frame.width}x{frame.height}")
        target_rgb = _hex_to_rgb(point.get("color", "#FFFFFF"))
        pixel_bgr = [int(v) for v in bgr[local_y, local_x].tolist()[:3]]
        pixel_rgb = (pixel_bgr[2], pixel_bgr[1], pixel_bgr[0])
        diffs = [abs(int(pixel_rgb[i]) - int(target_rgb[i])) for i in range(3)]
        max_diff = max(diffs)
        score = max(0.0, 1.0 - (float(max_diff) / 255.0))
        point_matched = bool(max_diff <= tolerance and score >= threshold)
        if point_matched:
            matched_count += 1
        scores.append(score)
        enriched = dict(point)
        enriched.update({
            "observed_color": "#%02X%02X%02X" % pixel_rgb,
            "target_rgb": list(target_rgb),
            "observed_rgb": list(pixel_rgb),
            "channel_diffs": diffs,
            "max_diff": max_diff,
            "score": score,
            "matched": point_matched,
        })
        evaluated.append(enriched)
    point_count = len(evaluated)
    if match_mode == "any":
        matched = matched_count >= 1
    else:
        matched = matched_count == point_count
    aggregate_score = (matched_count / point_count) if point_count else 0.0
    if scores:
        aggregate_score = min(scores) if match_mode == "all" else max(scores)
    anchor = dict(evaluated[0])
    point = {"x": int(anchor["x"]), "y": int(anchor["y"])}
    matched_points = [dict(p) for p in evaluated if p.get("matched")]
    failed_points = [dict(p) for p in evaluated if not p.get("matched")]
    recognition = {
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",
        "result_type": "multi_color_match",
        "ok": True,
        "matched": matched,
        "hit": matched,
        "score": aggregate_score,
        "threshold": threshold,
        "point": point,
        "center": point,
        "coordinate_space": str(frame.coordinate_space),
        "source_node": node.id,
        "source_port": "result",
        "op": "multi_color_match",
        "match_mode": match_mode,
        "anchor_name": str(anchor.get("name", "anchor")),
        "anchor_index": int(anchor.get("index", 0) or 0),
        "anchor_point": point,
        "points": evaluated,
        "matched_points": matched_points,
        "failed_points": failed_points,
        "point_count": point_count,
        "matched_count": matched_count,
        "failed_count": point_count - matched_count,
        "headless_multi_color_action_target_v0_1": True,
        "headless_runtime_route": True,
        "headless_runtime_provider": frame.provider_id,
        "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
        "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        "metadata": {
            "headless_multi_color_action_target_v0_1": True,
            "headless_runtime_route": True,
            "headless_runtime_provider": frame.provider_id,
            "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
            "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "anchor_point_contract": "ActionTarget xy equals the first configured color point when matched=True",
            "match_mode": match_mode,
            "tolerance": tolerance,
            "point_count": point_count,
            "matched_points": matched_points,
            "failed_points": failed_points,
            "frame_id": frame.frame_id,
            "source_region": list(frame.region) if frame.region is not None else None,
        },
    }
    return RuntimeProbeResult(ok=True, matched=matched, detail=f"headless_multi_color_match matched={matched} points={matched_count}/{point_count} score={aggregate_score:.3f} anchor=({point['x']},{point['y']})", recognition_result=_jsonable(recognition))


