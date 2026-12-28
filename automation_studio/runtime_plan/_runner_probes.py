"""Probe values, mock observations and watcher timing."""
from __future__ import annotations

import time
from typing import Any, Callable


from ._runner_values import (
    _as_bool,
    _box_from_points,
    _capture_source_for_node,
    _color_points_for_node,
    _normalize_coordinate_space,
    _resource_ref_for_binding,
    _resource_values_for_binding,
    _source_region_for_node,
    _utc_timestamp_ms,
)
from .models import RuntimeNode, RuntimePlan, explicit_float_value


def _probe_data_outputs(recognition: dict[str, Any]) -> dict[str, Any]:
    center_raw = recognition.get("center") if recognition.get("center") is not None else recognition.get("point")
    center: dict[str, Any] | None = None
    if isinstance(center_raw, dict):
        center = center_raw
    elif isinstance(center_raw, (list, tuple)) and len(center_raw) >= 2:
        center = {"x": center_raw[0], "y": center_raw[1]}
    elif isinstance(recognition.get("point"), dict):
        center = recognition.get("point")
    center_x = center.get("x") if isinstance(center, dict) else None
    center_y = center.get("y") if isinstance(center, dict) else None
    points = list(recognition.get("points", [])) if isinstance(recognition.get("points"), list) else []
    matched_points = list(recognition.get("matched_points", [])) if isinstance(recognition.get("matched_points"), list) else []
    failed_points = list(recognition.get("failed_points", [])) if isinstance(recognition.get("failed_points"), list) else []
    return {
        "result": dict(recognition),
        "matched": _as_bool(recognition.get("matched", recognition.get("hit", False))),
        "score": recognition.get("score", 0.0),
        "center_x": center_x,
        "center_y": center_y,
        "point": dict(recognition.get("point", {})) if isinstance(recognition.get("point"), dict) else {},
        "box": dict(recognition.get("box", {})) if isinstance(recognition.get("box"), dict) else {},
        "points": points,
        "matched_points": matched_points,
        "failed_points": failed_points,
        "point_count": len(points),
        "matched_count": len(matched_points),
        "failed_count": len(failed_points),
        "coordinate_space": recognition.get("coordinate_space", "screen"),
        "capture_source": dict(recognition.get("capture_source", {})) if isinstance(recognition.get("capture_source"), dict) else {},
        "source_region": dict(recognition.get("source_region", {})) if isinstance(recognition.get("source_region"), dict) else {},
        "matched_template": recognition.get("matched_template", ""),
        "matched_index": recognition.get("matched_index", -1),
        "selection_mode": recognition.get("selection_mode", ""),
        "candidates": list(recognition.get("candidates", [])) if isinstance(recognition.get("candidates"), list) else [],
        "all_candidates_summary": list(recognition.get("all_candidates_summary", [])) if isinstance(recognition.get("all_candidates_summary"), list) else [],
        "text": str(recognition.get("text", recognition.get("raw_text", "")) or ""),
        "raw_text": str(recognition.get("raw_text", recognition.get("text", "")) or ""),
        "confidence": recognition.get("confidence", recognition.get("score", 0.0)),
        "lines": list(recognition.get("lines", [])) if isinstance(recognition.get("lines"), list) else [],
        "words": [dict(item) for item in recognition.get("words", []) if isinstance(item, dict)] if isinstance(recognition.get("words"), list) else [],
        "boxes": [dict(item) for item in recognition.get("boxes", []) if isinstance(item, dict)] if isinstance(recognition.get("boxes"), list) else [],
        "backend": str(recognition.get("backend", "") or ""),
        "predicate_reason": str(recognition.get("predicate_reason", "") or ""),
    }


def _as_candidate_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, dict)]
    return []


def _template_candidates_from_resource_bindings(plan: RuntimePlan | None, node: RuntimeNode) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for idx, (value, resource_id, binding) in enumerate(_resource_values_for_binding(plan, node, "templates")):
        raw = dict(value or {})
        resource_name = str(raw.get("__resource_name", raw.get("name", "")) or "")
        name = str(raw.get("name", resource_name or resource_id or binding.source_node or f"template_{idx}") or f"template_{idx}")
        binding_options = dict(getattr(binding, "options", {}) or {})
        candidates.append({
            "name": name,
            "path": str(raw.get("path", raw.get("template", "")) or ""),
            "threshold": raw.get("threshold"),
            "priority": binding_options.get("priority", 0),
            "enabled": raw.get("enabled", True),
            "mock_hit": raw.get("mock_hit", raw.get("hit", True)),
            "mock_score": raw.get("mock_score", raw.get("score", 1.0)),
            "mock_x": raw.get("mock_x", raw.get("x", 0)),
            "mock_y": raw.get("mock_y", raw.get("y", 0)),
            "mock_width": raw.get("mock_width", raw.get("width", 0)),
            "mock_height": raw.get("mock_height", raw.get("height", 0)),
            "coordinate_space": raw.get("coordinate_space", raw.get("space", "screen")),
            "resource_id": resource_id,
            "source_node": binding.source_node,
            "source_port": binding.source_port,
            "edge_id": binding.edge_id,
            "candidate_source": "resource_binding",
        })
    return candidates


def _template_candidates_for_node(node: RuntimeNode, plan: RuntimePlan | None = None) -> list[dict[str, Any]]:
    connected_candidates = _template_candidates_from_resource_bindings(plan, node)
    inline_candidates = _as_candidate_list(node.params.get("templates", []))
    raw_candidates = connected_candidates + inline_candidates
    candidates: list[dict[str, Any]] = []
    default_threshold = explicit_float_value(node.params.get("threshold"), 0.85)
    default_score = explicit_float_value(node.params.get("mock_score"), 1.0)
    default_hit = _as_bool(node.params.get("mock_hit", True))
    default_x = int(node.params.get("mock_x", 0) or 0)
    default_y = int(node.params.get("mock_y", 0) or 0)
    default_width = max(0, int(node.params.get("mock_width", 0) or 0))
    default_height = max(0, int(node.params.get("mock_height", 0) or 0))
    default_space = _normalize_coordinate_space(node.params.get("coordinate_space", "screen"), "screen")

    if not raw_candidates:
        template_ref = _resource_ref_for_binding(plan, node, "template")
        raw_candidates = [{
            "name": str(template_ref.get("resource_name", "") or template_ref.get("resource_id", "") or "template_0"),
            "path": str(template_ref.get("path", "") or ""),
            "threshold": default_threshold,
            "priority": 0,
            "enabled": True,
            "mock_hit": default_hit,
            "mock_score": default_score,
            "mock_x": default_x,
            "mock_y": default_y,
            "mock_width": default_width,
            "mock_height": default_height,
            "coordinate_space": default_space,
            "candidate_source": "legacy_template_port_fallback",
        }]

    for idx, raw in enumerate(raw_candidates):
        enabled = _as_bool(raw.get("enabled", True))
        threshold = explicit_float_value(raw.get("threshold"), default_threshold)
        score = float(raw.get("mock_score", raw.get("score", default_score)) or 0.0)
        mock_hit = _as_bool(raw.get("mock_hit", raw.get("hit", default_hit)))
        candidates.append({
            "index": idx,
            "name": str(raw.get("name", raw.get("template", raw.get("path", f"template_{idx}"))) or f"template_{idx}"),
            "path": str(raw.get("path", raw.get("template", "")) or ""),
            "threshold": threshold,
            "priority": int(float(raw.get("priority", 0) or 0)),
            "enabled": enabled,
            "mock_hit": mock_hit,
            "score": score,
            "matched": bool(enabled and mock_hit and score >= threshold),
            "x": int(raw.get("mock_x", raw.get("x", default_x)) or 0),
            "y": int(raw.get("mock_y", raw.get("y", default_y)) or 0),
            "width": max(0, int(raw.get("mock_width", raw.get("width", default_width)) or 0)),
            "height": max(0, int(raw.get("mock_height", raw.get("height", default_height)) or 0)),
            "coordinate_space": _normalize_coordinate_space(raw.get("coordinate_space", default_space), default_space),
            "resource_id": str(raw.get("resource_id", "") or ""),
            "source_node": str(raw.get("source_node", "") or ""),
            "edge_id": str(raw.get("edge_id", "") or ""),
            "candidate_source": str(raw.get("candidate_source", "inline_param") or "inline_param"),
            "raw": dict(raw),
        })
    return candidates


def _select_template_candidate(candidates: list[dict[str, Any]], selection_mode: str) -> dict[str, Any] | None:
    hits = [candidate for candidate in candidates if bool(candidate.get("matched"))]
    if not hits:
        return None
    mode = str(selection_mode or "priority_then_score")
    if mode == "first_hit":
        return hits[0]
    if mode == "best_score":
        return max(hits, key=lambda c: (float(c.get("score", 0.0) or 0.0), int(c.get("priority", 0) or 0), -int(c.get("index", 0) or 0)))
    return max(hits, key=lambda c: (int(c.get("priority", 0) or 0), float(c.get("score", 0.0) or 0.0), -int(c.get("index", 0) or 0)))


def _mock_multi_template_probe(node: RuntimeNode, plan: RuntimePlan | None = None) -> tuple[bool, str, dict[str, Any]]:
    selection_mode = str(node.params.get("selection_mode", "priority_then_score") or "priority_then_score")
    candidates = _template_candidates_for_node(node, plan)
    selected = _select_template_candidate(candidates, selection_mode)
    if selected is None:
        debug_candidate = max(candidates, key=lambda c: float(c.get("score", 0.0) or 0.0)) if candidates else None
        hit = False
    else:
        debug_candidate = selected
        hit = True

    if debug_candidate is None:
        x = int(node.params.get("mock_x", 0) or 0)
        y = int(node.params.get("mock_y", 0) or 0)
        width = max(0, int(node.params.get("mock_width", 0) or 0))
        height = max(0, int(node.params.get("mock_height", 0) or 0))
        score = float(node.params.get("mock_score", 0.0) or 0.0)
        threshold = explicit_float_value(node.params.get("threshold"), 0.85)
        coordinate_space = _normalize_coordinate_space(node.params.get("coordinate_space", "screen"), "screen")
        matched_template = ""
        matched_index = -1
        priority = 0
    else:
        x = int(debug_candidate.get("x", 0) or 0)
        y = int(debug_candidate.get("y", 0) or 0)
        width = max(0, int(debug_candidate.get("width", 0) or 0))
        height = max(0, int(debug_candidate.get("height", 0) or 0))
        score = float(debug_candidate.get("score", 0.0) or 0.0)
        threshold = explicit_float_value(debug_candidate.get("threshold"), explicit_float_value(node.params.get("threshold"), 0.85))
        coordinate_space = _normalize_coordinate_space(debug_candidate.get("coordinate_space", node.params.get("coordinate_space", "screen")), "screen")
        matched_template = str(debug_candidate.get("name", "") or "") if hit else ""
        matched_index = int(debug_candidate.get("index", -1) or 0) if hit else -1
        priority = int(debug_candidate.get("priority", 0) or 0)

    capture_source = _capture_source_for_node(plan, node)
    source_region = _source_region_for_node(plan, node)
    result_type = "watcher_multi_template_match" if node.op == "watcher_multi_template_match" else "multi_template_match"
    candidate_summary = [
        {
            "index": int(c.get("index", 0) or 0),
            "name": str(c.get("name", "") or ""),
            "path": str(c.get("path", "") or ""),
            "enabled": bool(c.get("enabled", True)),
            "matched": bool(c.get("matched", False)),
            "score": float(c.get("score", 0.0) or 0.0),
            "threshold": float(c.get("threshold", 0.0) or 0.0),
            "priority": int(c.get("priority", 0) or 0),
            "center": {"x": int(c.get("x", 0) or 0), "y": int(c.get("y", 0) or 0)},
            "resource_id": str(c.get("resource_id", "") or ""),
            "source_node": str(c.get("source_node", "") or ""),
            "candidate_source": str(c.get("candidate_source", "") or ""),
        }
        for c in candidates
    ]

    recognition: dict[str, Any] = {
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",
        "result_type": result_type,
        "evidence_origin": "mock",
        "ok": True,
        "matched": hit,
        "hit": hit,
        "score": score,
        "threshold": threshold,
        "point": {"x": x, "y": y},
        "center": {"x": x, "y": y},
        "coordinate_space": coordinate_space,
        "source_node": node.id,
        "source_port": "result",
        "op": node.op,
        "created_at": _utc_timestamp_ms(),
        "capture_source": capture_source,
        "source_region": dict(source_region) if source_region is not None else None,
        "matched_template": matched_template,
        "matched_index": matched_index,
        "selection_mode": selection_mode,
        "template_priority": priority,
        "candidates": candidate_summary,
        "all_candidates_summary": candidate_summary,
        "metadata": {
            "mock": True,
            "evidence_origin": "mock",
            "template_match_v2": True,
            "multi_template_match_v2": True,
            "selection_mode": selection_mode,
            "matched_template": matched_template,
            "matched_index": matched_index,
            "template_priority": priority,
            "candidate_count": len(candidate_summary),
            "candidates": candidate_summary,
            "capture_source_ref": capture_source,
            "source_region": dict(source_region) if source_region is not None else None,
            "coordinate_space_v1": True,
            "watcher_v2": node.op.startswith("watcher_"),
            "watcher_name": str(node.params.get("watcher_name", node.id)),
            "monitor_v2_ready": node.op.startswith("watcher_"),
        },
    }
    if width > 0 and height > 0:
        left = x - width // 2
        top = y - height // 2
        recognition["box"] = {
            "x": left,
            "y": top,
            "width": width,
            "height": height,
            "left": left,
            "top": top,
            "right": left + width,
            "bottom": top + height,
            "center_x": x,
            "center_y": y,
        }
    detail = (
        f"hit={hit} score={score:.3f} center=({x},{y}) space={coordinate_space} "
        f"matched_template={matched_template or '-'} matched_index={matched_index} "
        f"selection_mode={selection_mode} candidates={len(candidate_summary)}"
    )
    return hit, detail, recognition


def _mock_probe(node: RuntimeNode, plan: RuntimePlan | None = None) -> tuple[bool, str, dict[str, Any]]:
    if node.op in {"multi_template_match", "wait_multi_template_match", "watcher_multi_template_match"}:
        return _mock_multi_template_probe(node, plan)
    hit = bool(node.params.get("mock_hit", True))
    score = float(node.params.get("mock_score", 1.0))
    x = int(node.params.get("mock_x", 0))
    y = int(node.params.get("mock_y", 0))
    width = max(0, int(node.params.get("mock_width", 0) or 0))
    height = max(0, int(node.params.get("mock_height", 0) or 0))
    coordinate_space = _normalize_coordinate_space(node.params.get("coordinate_space", "screen"), "screen")
    capture_source = _capture_source_for_node(plan, node)
    source_region = _source_region_for_node(plan, node)
    color_points, color_points_space, color_points_resource_id = _color_points_for_node(plan, node)

    if node.op in {"multi_color_match", "wait_multi_color_match", "watcher_multi_color_match"} and color_points and x == 0 and y == 0:
        box_from_points = _box_from_points(color_points, x, y)
        x = int(box_from_points.get("center_x", x))
        y = int(box_from_points.get("center_y", y))
        coordinate_space = color_points_space
    if node.op in {"color_match", "wait_color_match", "watcher_color_match"}:
        if color_points:
            # V4.23.2.1: single-point color nodes can consume the same
            # resource.color_point_set as multi-color nodes.  The first
            # configured point is the single sample / ActionTarget point; node
            # params remain a fallback for quick/manual tests.
            color_point = dict(color_points[0])
            x = int(color_point.get("x", x))
            y = int(color_point.get("y", y))
            coordinate_space = _normalize_coordinate_space(color_point.get("coordinate_space", color_points_space), color_points_space)
            if color_point.get("color") is None:
                color_point["color"] = str(node.params.get("color", "#FFFFFF"))
            color_point["coordinate_space"] = coordinate_space
            color_points = [color_point]
        else:
            color_point = {
                "x": x,
                "y": y,
                "color": str(node.params.get("color", "#FFFFFF")),
                "coordinate_space": coordinate_space,
            }
            color_points = [color_point]

    binding_summary = ", ".join(f"{port}<-{binding.source_node}.{binding.source_port}" for port, binding in node.input_bindings.items())
    detail = f"hit={hit} score={score:.3f} center=({x},{y}) space={coordinate_space}"
    if node.op in {"color_match", "wait_color_match", "multi_color_match", "wait_multi_color_match", "watcher_color_match", "watcher_multi_color_match"}:
        detail += f" color_points={len(color_points)}"
    if binding_summary:
        detail += f" bindings=[{binding_summary}]"

    result_type = {
        "template_match": "template_match",
        "wait_template_match": "template_match",
        "multi_template_match": "multi_template_match",
        "wait_multi_template_match": "multi_template_match",
        "color_match": "color_match",
        "wait_color_match": "color_match",
        "multi_color_match": "multi_color_match",
        "wait_multi_color_match": "multi_color_match",
        "watcher_template_match": "watcher_template_match",
        "watcher_multi_template_match": "watcher_multi_template_match",
        "watcher_color_match": "watcher_color_match",
        "watcher_multi_color_match": "watcher_multi_color_match",
    }.get(node.op, node.op)
    template_ref = _resource_ref_for_binding(plan, node, "template")
    region_ref = _resource_ref_for_binding(plan, node, "region")
    capture_ref = _resource_ref_for_binding(plan, node, "capture_source")
    color_points_ref = _resource_ref_for_binding(plan, node, "color_points")
    matched_points = color_points if hit else []
    failed_points = [] if hit else color_points

    recognition: dict[str, Any] = {
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",  # compatibility marker for old readers
        "result_type": result_type,
        "evidence_origin": "mock",
        "ok": True,
        "matched": hit,
        "hit": hit,
        "score": score,
        "threshold": float(node.params.get("threshold", 0.0) or 0.0),
        "point": {"x": x, "y": y},
        "center": {"x": x, "y": y},
        "coordinate_space": coordinate_space,
        "source_node": node.id,
        "source_port": "result",
        "op": node.op,
        "created_at": _utc_timestamp_ms(),
        "capture_source": capture_source,
        "source_region": dict(source_region) if source_region is not None else None,
        "metadata": {
            "template": template_ref,
            "region": region_ref,
            "capture_source": capture_ref,
            "capture_source_ref": capture_source,
            "source_region": dict(source_region) if source_region is not None else None,
            "color_points": color_points_ref,
            "color": str(color_points[0].get("color", node.params.get("color", ""))) if color_points else str(node.params.get("color", "")),
            "tolerance": int(node.params.get("tolerance", color_points[0].get("tolerance", 0) if color_points else 0) or 0),
            "match_mode": str(node.params.get("match_mode", "")),
            "mock": True,
            "evidence_origin": "mock",
            "template_match_v2": node.op in {"template_match", "wait_template_match", "multi_template_match", "wait_multi_template_match", "watcher_template_match", "watcher_multi_template_match"},
            "multi_template_match_v2": node.op in {"multi_template_match", "wait_multi_template_match", "watcher_multi_template_match"},
            "color_match_v2": node.op in {"color_match", "wait_color_match", "multi_color_match", "wait_multi_color_match", "watcher_color_match", "watcher_multi_color_match"},
            "coordinate_space_v1": True,
            "watcher_v2": node.op.startswith("watcher_"),
            "watcher_name": str(node.params.get("watcher_name", node.id)),
            "monitor_v2_ready": node.op.startswith("watcher_"),
        },
    }
    if node.op in {"color_match", "wait_color_match", "multi_color_match", "wait_multi_color_match", "watcher_color_match", "watcher_multi_color_match"}:
        recognition["points"] = [dict(p) for p in color_points]
        recognition["matched_points"] = [dict(p) for p in matched_points]
        recognition["failed_points"] = [dict(p) for p in failed_points]
        recognition["point_count"] = len(color_points)
        recognition["matched_count"] = len(matched_points)
        recognition["failed_count"] = len(failed_points)
        recognition["metadata"]["matched_points"] = [dict(p) for p in matched_points]
        recognition["metadata"]["failed_points"] = [dict(p) for p in failed_points]
        recognition["metadata"]["point_count"] = len(color_points)
        if color_points_resource_id:
            recognition["metadata"]["color_points_resource_id"] = color_points_resource_id
        if len(color_points) > 1:
            recognition["box"] = _box_from_points(color_points, x, y)
    if width > 0 and height > 0:
        left = x - width // 2
        top = y - height // 2
        recognition["box"] = {
            "x": left,
            "y": top,
            "width": width,
            "height": height,
            "left": left,
            "top": top,
            "right": left + width,
            "bottom": top + height,
            "center_x": x,
            "center_y": y,
        }
    return hit, detail, recognition


def _watcher_timing_params(node: RuntimeNode) -> tuple[float, float, int]:
    """Return Watcher v2 lifecycle parameters.

    timeout=0 keeps the V4.15.1 one-shot behavior.  interval=0 also means
    one-shot, because the minimal runner has no background observer loop yet.
    """

    def as_float(name: str, default: float) -> float:
        try:
            return max(0.0, float(node.params.get(name, default) or 0.0))
        except Exception:
            return default

    def as_int(name: str, default: int) -> int:
        try:
            return max(1, int(float(node.params.get(name, default) or default)))
        except Exception:
            return default

    return as_float("timeout", 0.0), as_float("interval", 0.0), as_int("stable_hits", 1)


def _watcher_control_params(node: RuntimeNode) -> tuple[float, bool]:
    """Return Watcher v2 repeat-trigger control parameters.

    These are deliberately local to the minimal runner.  They model the
    lifecycle of a named Watcher node without introducing DetectionBus, a
    background observer loop, or global event delivery semantics.
    """

    try:
        cooldown_s = max(0.0, float(node.params.get("cooldown", 0.0) or 0.0))
    except Exception:
        cooldown_s = 0.0
    return cooldown_s, _as_bool(node.params.get("rearm_on_disappear", False))


def _normalize_scope_value(value: Any) -> str:
    return str(value or "").strip()


def _scope_gate_for_runtime_node(
    node: RuntimeNode,
    *,
    active_scope: str,
    incoming_scope: str = "",
) -> dict[str, Any]:
    """Evaluate V4.17.3 local Watcher/Monitor scope gate.

    This intentionally stays separate from EventBus.consumer_guard.  Watcher /
    Monitor v0.1 are still synchronous local nodes, so the gate is a small
    active-scope compatibility layer instead of a background scheduler or
    DetectionBus rewrite.
    """

    declared_scope = _normalize_scope_value(node.params.get("scope", ""))
    policy = _normalize_scope_value(node.params.get("scope_policy", "explicit_or_any")) or "explicit_or_any"
    if policy not in {"explicit_or_any", "active_scope", "active_scope_or_global", "global_only"}:
        policy = "explicit_or_any"
    active = _normalize_scope_value(active_scope) or "inline"
    incoming = _normalize_scope_value(incoming_scope)
    effective = declared_scope or incoming
    accepted = True
    reason = ""

    if policy == "explicit_or_any":
        # Backward-compatible default: no declared/incoming scope means no gate.
        if effective and effective != "global" and effective != active:
            accepted = False
            reason = "scope_mismatch"
    elif policy == "active_scope":
        expected = declared_scope or active
        effective = effective or expected
        if effective != active:
            accepted = False
            reason = "scope_mismatch"
    elif policy == "active_scope_or_global":
        expected = declared_scope or active
        effective = effective or expected
        if effective not in {active, "global"}:
            accepted = False
            reason = "scope_mismatch"
    elif policy == "global_only":
        effective = effective or declared_scope
        if effective != "global":
            accepted = False
            reason = "scope_mismatch"

    return {
        "schema_version": "runtime_scope_gate_v0_1",
        "declared_scope": declared_scope,
        "incoming_scope": incoming,
        "effective_scope": effective,
        "active_scope": active,
        "scope_policy": policy,
        "accepted": bool(accepted),
        "rejection_reason": reason,
    }


def _apply_scope_gate_to_recognition(recognition: dict[str, Any], gate: dict[str, Any]) -> dict[str, Any]:
    recognition["scope"] = gate.get("effective_scope", "")
    recognition["declared_scope"] = gate.get("declared_scope", "")
    recognition["incoming_scope"] = gate.get("incoming_scope", "")
    recognition["effective_scope"] = gate.get("effective_scope", "")
    recognition["active_scope"] = gate.get("active_scope", "")
    recognition["scope_policy"] = gate.get("scope_policy", "explicit_or_any")
    recognition["scope_gate_accepted"] = bool(gate.get("accepted", True))
    recognition["scope_gate_rejection_reason"] = str(gate.get("rejection_reason", "") or "")
    metadata = recognition.setdefault("metadata", {})
    if isinstance(metadata, dict):
        metadata["scope_gate_v1"] = dict(gate)
    return recognition


def _make_scope_mismatch_recognition(node: RuntimeNode, gate: dict[str, Any]) -> dict[str, Any]:
    now = _utc_timestamp_ms()
    recognition = {
        "schema_version": "recognition_result_v1",
        "result_type": "watcher_scope_gate",
        "ok": True,
        "matched": False,
        "hit": False,
        "score": 0.0,
        "point": {},
        "center": {},
        "box": {},
        "coordinate_space": str(node.params.get("coordinate_space", "screen") or "screen"),
        "source_node": node.id,
        "source_port": "result",
        "source": node.op,
        "op": node.op,
        "created_at": now,
        "watcher_name": str(node.params.get("watcher_name", node.id) or node.id),
        "watcher_v2": True,
        "watcher_outcome": "scope_mismatch",
        "watcher_attempts": 0,
        "watcher_elapsed_ms": 0,
        "stable_hits_required": 1,
        "stable_hits_current": 0,
        "metadata": {
            "watcher_v2": True,
            "watcher_scope_gate_v1": dict(gate),
            "watcher_outcome": "scope_mismatch",
        },
    }
    return _apply_scope_gate_to_recognition(recognition, gate)


def _max_watcher_attempts(timeout_s: float, interval_s: float) -> int:
    if timeout_s <= 0.0 or interval_s <= 0.0:
        return 1
    # Attempt at t=0 plus every interval while t <= timeout.
    return max(1, int(timeout_s / interval_s) + 1)


def _run_watcher_probe(
    node: RuntimeNode,
    plan: RuntimePlan | None,
    *,
    observation: Callable[[], tuple[bool, str, dict[str, Any]]] | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    wait: Callable[[float], Any] = time.sleep,
    self_check: bool = False,
    skip_wait: bool = False,
    watcher_states: dict[str, dict[str, Any]] | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    observe = observation or (lambda: _mock_probe(node, plan))
    timeout_s, interval_s, stable_required = _watcher_timing_params(node)
    cooldown_s, rearm_on_disappear = _watcher_control_params(node)
    watcher_name = str(node.params.get("watcher_name", node.id))
    now_before_probe = time.monotonic()
    state = watcher_states.setdefault(watcher_name, {}) if watcher_states is not None else {}
    last_triggered_at = state.get("last_triggered_at")
    armed = bool(state.get("armed", True))
    if "armed" not in state:
        state["armed"] = True
        armed = True

    cooldown_remaining_ms = 0
    if not self_check and cooldown_s > 0.0 and isinstance(last_triggered_at, (int, float)):
        remaining = cooldown_s - max(0.0, now_before_probe - float(last_triggered_at))
        if remaining > 0.0:
            cooldown_remaining_ms = int(round(remaining * 1000))

    attempts = 0
    stable_count = 0
    started = time.monotonic()
    max_attempts = _max_watcher_attempts(timeout_s, interval_s)
    recognition: dict[str, Any] = {}
    last_detail = ""
    final_state = "timeout"
    suppressed_by_cooldown = False
    suppressed_by_disarmed = False
    rearmed_by_disappear = False
    observed_present = False

    # Cooldown suppresses repeated triggers immediately.  We still perform a
    # single mock observation so reports can show what was seen while the event
    # was suppressed, but matched/hit remain false and no success edge is taken.
    if cooldown_remaining_ms > 0:
        attempts = 1
        raw_hit, last_detail, recognition = observe()
        observed_present = bool(raw_hit)
        final_state = "cooldown"
        suppressed_by_cooldown = True
    else:
        while True:
            if cancelled():
                final_state = "cancelled"
                last_detail = "WATCHER_CANCELLED"
                break
            attempts += 1
            hit, detail, recognition = observe()
            if self_check:
                hit = True
                recognition["matched"] = True
                recognition["hit"] = True
                recognition["forced_success_by_self_check"] = True

            observed_present = bool(hit)
            if (not self_check) and rearm_on_disappear and not armed:
                if hit:
                    stable_count = 0
                    final_state = "disarmed_waiting_disappear"
                    suppressed_by_disarmed = True
                    last_detail = detail
                    break
                armed = True
                state["armed"] = True
                rearmed_by_disappear = True
                final_state = "rearmed_by_disappear"
                stable_count = 0
                last_detail = detail
                break

            stable_count = stable_count + 1 if hit else 0
            elapsed_ms = int(round((time.monotonic() - started) * 1000))
            metadata = recognition.setdefault("metadata", {})
            if not isinstance(metadata, dict):
                metadata = {}
                recognition["metadata"] = metadata
            metadata.update(
                {
                    "watcher_lifecycle_v1": True,
                    "watcher_timeout": timeout_s,
                    "watcher_interval": interval_s,
                    "stable_hits_required": stable_required,
                    "stable_hits_current": stable_count,
                    "watcher_attempts": attempts,
                    "watcher_elapsed_ms": elapsed_ms,
                    "watcher_cooldown": cooldown_s,
                    "cooldown_ms": int(round(cooldown_s * 1000)),
                    "cooldown_remaining_ms": cooldown_remaining_ms,
                    "rearm_on_disappear": rearm_on_disappear,
                    "armed": armed,
                    "suppressed_by_cooldown": False,
                    "suppressed_by_disarmed": False,
                    "rearmed_by_disappear": False,
                }
            )
            recognition["watcher_timeout"] = timeout_s
            recognition["watcher_interval"] = interval_s
            recognition["stable_hits_required"] = stable_required
            recognition["stable_hits_current"] = stable_count
            recognition["watcher_attempts"] = attempts
            recognition["watcher_elapsed_ms"] = elapsed_ms
            recognition["watcher_cooldown"] = cooldown_s
            recognition["cooldown_ms"] = int(round(cooldown_s * 1000))
            recognition["cooldown_remaining_ms"] = cooldown_remaining_ms
            recognition["rearm_on_disappear"] = rearm_on_disappear
            recognition["armed"] = armed
            recognition["suppressed_by_cooldown"] = False
            recognition["suppressed_by_disarmed"] = False
            recognition["rearmed_by_disappear"] = False

            if hit and stable_count >= stable_required:
                final_state = "found"
                last_detail = detail
                break

            if timeout_s <= 0.0:
                final_state = "unstable" if hit else "timeout"
                last_detail = detail
                break
            if interval_s <= 0.0:
                final_state = "unstable" if hit else "timeout"
                last_detail = detail
                break
            if skip_wait:
                if attempts >= max_attempts:
                    final_state = "unstable" if stable_count > 0 else "timeout"
                    last_detail = detail
                    break
                last_detail = detail
                continue

            now = time.monotonic()
            deadline = started + timeout_s
            if now >= deadline or attempts >= max_attempts:
                final_state = "unstable" if stable_count > 0 else "timeout"
                last_detail = detail
                break
            sleep_for = min(interval_s, max(0.0, deadline - now))
            if sleep_for <= 0.0:
                final_state = "unstable" if stable_count > 0 else "timeout"
                last_detail = detail
                break
            wait(sleep_for)
            last_detail = detail

    final_hit = final_state == "found"
    recognition["matched"] = bool(final_hit)
    recognition["hit"] = bool(final_hit)
    recognition["watcher_outcome"] = final_state
    elapsed_ms = int(round((time.monotonic() - started) * 1000))
    recognition["watcher_elapsed_ms"] = elapsed_ms
    recognition["watcher_attempts"] = attempts
    recognition["stable_hits_current"] = stable_count
    recognition["watcher_timeout"] = timeout_s
    recognition["watcher_interval"] = interval_s
    recognition["stable_hits_required"] = stable_required
    recognition["watcher_cooldown"] = cooldown_s
    recognition["cooldown_ms"] = int(round(cooldown_s * 1000))
    recognition["cooldown_remaining_ms"] = cooldown_remaining_ms
    recognition["rearm_on_disappear"] = rearm_on_disappear
    recognition["armed"] = armed
    recognition["suppressed_by_cooldown"] = suppressed_by_cooldown
    recognition["suppressed_by_disarmed"] = suppressed_by_disarmed
    recognition["rearmed_by_disappear"] = rearmed_by_disappear
    recognition["observed_present"] = observed_present

    if not self_check and watcher_states is not None:
        state["last_seen"] = bool(observed_present)
        state["last_outcome"] = final_state
        if final_hit:
            state["last_triggered_at"] = time.monotonic()
            if rearm_on_disappear:
                state["armed"] = False
                armed = False
            else:
                state["armed"] = True
                armed = True
        elif rearmed_by_disappear:
            state["armed"] = True
            armed = True
        elif suppressed_by_disarmed:
            state["armed"] = False
            armed = False
        else:
            state["armed"] = armed
        recognition["armed"] = armed

    metadata = recognition.setdefault("metadata", {})
    if isinstance(metadata, dict):
        metadata.update(
            {
                "watcher_lifecycle_v1": True,
                "watcher_outcome": final_state,
                "watcher_timeout": timeout_s,
                "watcher_interval": interval_s,
                "stable_hits_required": stable_required,
                "stable_hits_current": stable_count,
                "watcher_attempts": attempts,
                "watcher_elapsed_ms": elapsed_ms,
                "watcher_cooldown": cooldown_s,
                "cooldown_ms": int(round(cooldown_s * 1000)),
                "cooldown_remaining_ms": cooldown_remaining_ms,
                "rearm_on_disappear": rearm_on_disappear,
                "armed": armed,
                "suppressed_by_cooldown": suppressed_by_cooldown,
                "suppressed_by_disarmed": suppressed_by_disarmed,
                "rearmed_by_disappear": rearmed_by_disappear,
                "observed_present": observed_present,
            }
        )

    detail = (
        f"{last_detail} timeout={timeout_s:.3f}s interval={interval_s:.3f}s "
        f"stable_hits={stable_count}/{stable_required} attempts={attempts} "
        f"cooldown={cooldown_s:.3f}s cooldown_remaining_ms={cooldown_remaining_ms} "
        f"rearm_on_disappear={rearm_on_disappear} armed={armed} "
        f"suppressed_by_cooldown={suppressed_by_cooldown} suppressed_by_disarmed={suppressed_by_disarmed} "
        f"rearmed_by_disappear={rearmed_by_disappear} elapsed_ms={elapsed_ms} outcome={final_state}"
    ).strip()
    return final_hit, detail, recognition


def _run_mock_watcher_probe(node, plan, *, self_check=False, skip_wait=False, watcher_states=None):
    return _run_watcher_probe(node, plan, self_check=self_check,
                              skip_wait=skip_wait, watcher_states=watcher_states)
