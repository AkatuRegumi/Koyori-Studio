"""Typed bindings, coordinate transforms and evidence checks."""
from __future__ import annotations

import random
from datetime import datetime, timezone
from typing import Any, Mapping

from automation_studio.evidence_resolution import BBOX_ANCHORS, bbox_anchor_xy

from .models import RuntimeInputBinding, RuntimeNode, RuntimePlan


def _binding_list_for_port(node: RuntimeNode, port: str) -> list[RuntimeInputBinding]:
    binding = node.input_bindings.get(port)
    if binding is None:
        return []
    if isinstance(binding, list):
        return [item for item in binding if isinstance(item, RuntimeInputBinding)]
    if isinstance(binding, RuntimeInputBinding):
        return [binding]
    return []


def _resource_value_for_binding(plan: RuntimePlan | None, node: RuntimeNode, port: str) -> tuple[dict[str, Any] | None, str]:
    bindings = _binding_list_for_port(node, port)
    if not bindings:
        return None, ""
    binding = bindings[0]
    resource_id = binding.resource_id or binding.source_node
    if plan is None or not resource_id:
        return None, resource_id
    resource = plan.resource_map().get(resource_id)
    if resource is None:
        return None, resource_id
    return dict(resource.value), resource_id


def _resource_values_for_binding(plan: RuntimePlan | None, node: RuntimeNode, port: str) -> list[tuple[dict[str, Any] | None, str, RuntimeInputBinding]]:
    values: list[tuple[dict[str, Any] | None, str, RuntimeInputBinding]] = []
    resource_map = plan.resource_map() if plan is not None else {}
    for binding in _binding_list_for_port(node, port):
        resource_id = binding.resource_id or binding.source_node
        value: dict[str, Any] | None = None
        if plan is not None and resource_id:
            resource = resource_map.get(resource_id)
            if resource is not None:
                value = dict(resource.value)
        values.append((value, resource_id, binding))
    return values


def _resource_ref_for_binding(plan: RuntimePlan | None, node: RuntimeNode, port: str) -> dict[str, Any]:
    bindings = _binding_list_for_port(node, port)
    if not bindings:
        return {"port": port, "connected": False}
    binding = bindings[0]
    ref: dict[str, Any] = {
        "port": port,
        "connected": True,
        "source_node": binding.source_node,
        "source_port": binding.source_port,
        "source_type": binding.source_type,
    }
    resource_id = binding.resource_id or binding.source_node
    if resource_id:
        ref["resource_id"] = resource_id
    value, _ = _resource_value_for_binding(plan, node, port)
    if value is not None:
        resource = plan.resource_map().get(resource_id) if plan is not None and resource_id else None
        if resource is not None:
            ref["resource_type"] = resource.resource_type
        if "path" in value:
            ref["path"] = value.get("path")
        if "source" in value:
            ref["source"] = value.get("source")
        if "space" in value:
            ref["space"] = value.get("space")
        if "coordinate_space" in value:
            ref["coordinate_space"] = value.get("coordinate_space")
        if isinstance(value.get("points"), list):
            ref["point_count"] = len(value.get("points") or [])
    return ref


def _normalize_color_point(point: Any, default_space: str = "screen") -> dict[str, Any] | None:
    if not isinstance(point, dict):
        return None
    try:
        x = int(float(point.get("x", 0) or 0))
        y = int(float(point.get("y", 0) or 0))
    except Exception:
        return None
    return {
        "x": x,
        "y": y,
        "color": str(point.get("color", point.get("hex", "")) or ""),
        "coordinate_space": _normalize_coordinate_space(point.get("coordinate_space", point.get("space", default_space)), default_space),
    }


def _color_points_for_node(plan: RuntimePlan | None, node: RuntimeNode) -> tuple[list[dict[str, Any]], str, str]:
    value, resource_id = _resource_value_for_binding(plan, node, "color_points")
    default_space = _normalize_coordinate_space(node.params.get("coordinate_space", "screen"), "screen")
    if value is not None:
        default_space = _normalize_coordinate_space(value.get("coordinate_space", value.get("space", default_space)), default_space)
        raw_points = value.get("points", [])
    else:
        raw_points = node.params.get("points", [])
    points: list[dict[str, Any]] = []
    if isinstance(raw_points, list):
        for raw in raw_points:
            point = _normalize_color_point(raw, default_space)
            if point is not None:
                points.append(point)
    return points, default_space, resource_id


def _box_from_points(points: list[dict[str, Any]], fallback_x: int, fallback_y: int) -> dict[str, Any]:
    if not points:
        return {"x": fallback_x, "y": fallback_y, "width": 0, "height": 0, "left": fallback_x, "top": fallback_y, "right": fallback_x, "bottom": fallback_y, "center_x": fallback_x, "center_y": fallback_y}
    xs = [int(p.get("x", 0) or 0) for p in points]
    ys = [int(p.get("y", 0) or 0) for p in points]
    left, right = min(xs), max(xs)
    top, bottom = min(ys), max(ys)
    center_x = int(round(sum(xs) / len(xs)))
    center_y = int(round(sum(ys) / len(ys)))
    return {"x": left, "y": top, "width": right - left, "height": bottom - top, "left": left, "top": top, "right": right, "bottom": bottom, "center_x": center_x, "center_y": center_y}


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "y", "on", "ok", "success", "matched", "hit"}:
            return True
        if lowered in {"false", "0", "no", "n", "off", "", "none", "null", "fail", "failure"}:
            return False
    if isinstance(value, dict):
        if "matched" in value:
            return bool(value.get("matched"))
        if "hit" in value:
            return bool(value.get("hit"))
        if "ok" in value:
            return bool(value.get("ok"))
    return bool(value)


def _coerce_typed_value(value: Any, value_type: str) -> Any:
    if value_type == "number":
        try:
            numeric = float(value)
            return int(numeric) if numeric.is_integer() else numeric
        except Exception:
            return 0
    if value_type == "bool":
        return _as_bool(value)
    return "" if value is None else str(value)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _utc_timestamp_ms() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


COORDINATE_SPACES_V1 = {"screen", "window_client", "capture", "region", "source"}


def _normalize_coordinate_space(value: Any, default: str = "screen") -> str:
    """Normalize CoordinateSpace v1 without silently collapsing capture/region.

    V4.14.7 keeps screenshot-relative spaces explicit so later real capture
    services can convert them safely.  The minimal runner only simulates simple
    region-offset transforms, but it must preserve the protocol boundary.
    """

    space = str(value or default or "screen").strip()
    if space == 'world' or str(default) == 'world':
        raise ValueError('WORLD_COORDINATES_REQUIRE_EXPLICIT_PIXEL_PROJECTION')
    if space == "window":
        space = "window_client"
    if not space:
        space = default or "screen"
    if space not in COORDINATE_SPACES_V1:
        fallback = str(default or "screen").strip()
        if fallback == "window":
            fallback = "window_client"
        space = fallback if fallback in COORDINATE_SPACES_V1 else "screen"
    return space


def _coord_int(value: Any, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except Exception:
        return default


def _normalize_capture_source_value(value: dict[str, Any] | None, *, resource_id: str = "") -> dict[str, Any]:
    raw = dict(value or {})
    source = str(raw.get("source", raw.get("capture_source", "screen")) or "screen")
    return {
        "schema_version": "capture_source_ref_v1",
        "source": source,
        "resource_id": resource_id or str(raw.get("__resource_id", "") or ""),
        "resource_name": str(raw.get("__resource_name", raw.get("name", "")) or ""),
        "raw": raw,
    }


def _normalize_region_value(value: dict[str, Any] | None, *, resource_id: str = "") -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    space = _normalize_coordinate_space(value.get("coordinate_space", value.get("space", "screen")), "screen")
    if space == "source":
        space = "screen"
    return {
        "schema_version": "region_ref_v1",
        "x": _coord_int(value.get("x", 0)),
        "y": _coord_int(value.get("y", 0)),
        "width": max(0, _coord_int(value.get("width", value.get("w", 0)))),
        "height": max(0, _coord_int(value.get("height", value.get("h", 0)))),
        "coordinate_space": space,
        "resource_id": resource_id or str(value.get("__resource_id", "") or ""),
        "resource_name": str(value.get("__resource_name", value.get("name", "")) or ""),
        "raw": dict(value),
    }


def _capture_source_for_node(plan: RuntimePlan | None, node: RuntimeNode) -> dict[str, Any]:
    value, resource_id = _resource_value_for_binding(plan, node, "capture_source")
    return _normalize_capture_source_value(value, resource_id=resource_id)


def _source_region_for_node(plan: RuntimePlan | None, node: RuntimeNode) -> dict[str, Any] | None:
    value, resource_id = _resource_value_for_binding(plan, node, "region")
    return _normalize_region_value(value, resource_id=resource_id)


def _target_source_region(target: dict[str, Any]) -> dict[str, Any] | None:
    value = target.get("source_region")
    if isinstance(value, dict):
        return _normalize_region_value(value, resource_id=str(value.get("resource_id", "") or ""))
    metadata = target.get("metadata")
    if isinstance(metadata, dict):
        value = metadata.get("source_region")
        if isinstance(value, dict):
            return _normalize_region_value(value, resource_id=str(value.get("resource_id", "") or ""))
        recognition = metadata.get("recognition")
        if isinstance(recognition, dict) and isinstance(recognition.get("source_region"), dict):
            region = recognition.get("source_region")
            return _normalize_region_value(region, resource_id=str(region.get("resource_id", "") or ""))
    return None


def _target_capture_source(target: dict[str, Any]) -> dict[str, Any] | None:
    value = target.get("capture_source")
    if isinstance(value, dict):
        return _normalize_capture_source_value(value, resource_id=str(value.get("resource_id", "") or ""))
    metadata = target.get("metadata")
    if isinstance(metadata, dict):
        value = metadata.get("capture_source")
        if isinstance(value, dict):
            return _normalize_capture_source_value(value, resource_id=str(value.get("resource_id", "") or ""))
        recognition = metadata.get("recognition")
        if isinstance(recognition, dict) and isinstance(recognition.get("capture_source"), dict):
            cap = recognition.get("capture_source")
            return _normalize_capture_source_value(cap, resource_id=str(cap.get("resource_id", "") or ""))
    return None


def _convert_xy_between_spaces(
    x: int,
    y: int,
    *,
    from_space: str,
    to_space: str,
    source_region: dict[str, Any] | None = None,
) -> tuple[int, int, str, dict[str, Any]]:
    source_space = _normalize_coordinate_space(from_space, "screen")
    target_space = _normalize_coordinate_space(to_space, source_space)
    if target_space == "source":
        target_space = source_space
    transform: dict[str, Any] = {
        "schema_version": "coordinate_transform_v1",
        "from_space": source_space,
        "to_space": target_space,
        "input": {"x": x, "y": y, "coordinate_space": source_space},
        "applied_region_offset": False,
        "simulated": True,
        "note": "minimal runner transform; real window/capture conversion belongs to service layer",
    }
    if source_space == target_space:
        transform["mode"] = "identity"
        transform["output"] = {"x": x, "y": y, "coordinate_space": target_space}
        return x, y, target_space, transform

    region = _normalize_region_value(source_region) if isinstance(source_region, dict) else None
    if source_space in {"region", "capture"} and target_space in {"screen", "window_client"} and region is not None:
        region_space = _normalize_coordinate_space(region.get("coordinate_space", target_space), target_space)
        nx = x + _coord_int(region.get("x", 0))
        ny = y + _coord_int(region.get("y", 0))
        transform.update({
            "mode": "region_offset",
            "applied_region_offset": True,
            "region_coordinate_space": region_space,
            "region_offset": {"x": _coord_int(region.get("x", 0)), "y": _coord_int(region.get("y", 0))},
            "source_region": dict(region),
        })
        # If the caller asks for a different absolute space than the region is
        # declared in, keep the requested target_space but mark it simulated.
        if region_space != target_space:
            transform["space_mismatch"] = True
            transform["note"] = "region offset applied; window/screen conversion is deferred to service layer"
        transform["output"] = {"x": nx, "y": ny, "coordinate_space": target_space}
        return nx, ny, target_space, transform

    transform.update({"mode": "no_service_transform", "space_mismatch": True})
    transform["output"] = {"x": x, "y": y, "coordinate_space": target_space}
    return x, y, target_space, transform


def _make_action_target(
    *,
    node_id: str,
    x: Any,
    y: Any,
    coordinate_space: str = "screen",
    source_kind: str = "manual",
    source_node: str = "",
    source_port: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    space = _normalize_coordinate_space(coordinate_space, "screen")
    meta = dict(metadata or {})
    target = {
        "schema_version": "action_target_v1",
        "ok": True,
        "target_type": "point",
        "coordinate_space": space,
        "x": int(float(x or 0)),
        "y": int(float(y or 0)),
        "source_node": source_node or node_id,
        "source_port": source_port,
        "source_kind": source_kind,
        "created_by": node_id,
        "created_at": _utc_timestamp_ms(),
        "metadata": meta,
    }
    if isinstance(meta.get("capture_source"), dict):
        target["capture_source"] = _normalize_capture_source_value(meta.get("capture_source"), resource_id=str(meta.get("capture_source", {}).get("resource_id", "") or ""))
    if isinstance(meta.get("source_region"), dict):
        target["source_region"] = _normalize_region_value(meta.get("source_region"), resource_id=str(meta.get("source_region", {}).get("resource_id", "") or ""))
    return target


def _recognition_frame_lineage(recognition: Mapping[str, Any]) -> dict[str, Any]:
    """Project bounded frame identity facts already carried by RecognitionResult.

    No capture occurs here. This only normalizes lineage from the recognition
    payload so target.from_recognition can opt into the existing exact-issue
    Output Final Admission contract.
    """

    recognition_meta = (
        recognition.get("metadata")
        if isinstance(recognition.get("metadata"), Mapping)
        else {}
    )
    manifest = (
        recognition.get("frame_manifest")
        if isinstance(recognition.get("frame_manifest"), Mapping)
        else recognition_meta.get("frame_manifest")
        if isinstance(recognition_meta.get("frame_manifest"), Mapping)
        else {}
    )
    manifest_meta = (
        manifest.get("metadata")
        if isinstance(manifest.get("metadata"), Mapping)
        else {}
    )

    def pick(key: str, default: Any = None) -> Any:
        for source in (manifest, manifest_meta, recognition, recognition_meta):
            if isinstance(source, Mapping) and source.get(key) not in (None, ""):
                return source.get(key)
        return default

    try:
        captured_at = float(pick("captured_at_monotonic", 0.0) or 0.0)
    except (TypeError, ValueError):
        captured_at = 0.0

    def integer(key: str) -> int:
        try:
            return int(pick(key, 0) or 0)
        except (TypeError, ValueError):
            return 0

    identity = {
        "materialization_id": str(pick("materialization_id", "") or ""),
        "source_generation": integer("source_generation"),
        "backend_generation": integer("backend_generation"),
        "device_generation": integer("device_generation"),
        "window_generation": integer("window_generation"),
        "coordinate_space": str(
            pick("coordinate_space", recognition.get("coordinate_space", "")) or ""
        ),
        "frame_id": str(pick("frame_id", "") or ""),
    }
    return {
        "frame_manifest": dict(manifest),
        "captured_at_monotonic": captured_at,
        "scene_identity": identity,
        "lineage_present": bool(
            captured_at > 0.0
            or identity["frame_id"]
            or identity["materialization_id"]
        ),
    }


def _recognition_target_identity_components(
    recognition: Mapping[str, Any],
) -> dict[str, str]:
    """Project only stable target identity facts already carried by recognition."""

    recognition_meta = (
        recognition.get("metadata")
        if isinstance(recognition.get("metadata"), Mapping)
        else {}
    )
    nested_target = (
        recognition.get("target")
        if isinstance(recognition.get("target"), Mapping)
        else {}
    )
    nested_meta = (
        nested_target.get("metadata")
        if isinstance(nested_target.get("metadata"), Mapping)
        else {}
    )

    def pick(*keys: str) -> str:
        for source in (recognition, recognition_meta, nested_target, nested_meta):
            if not isinstance(source, Mapping):
                continue
            for key in keys:
                value = source.get(key)
                if value not in (None, ""):
                    return str(value)
        return ""

    track_id = pick("track_id", "stable_identity", "target_track_id")
    entity_id = pick("entity_id", "target_entity_id")
    target_identity = pick("target_identity") or track_id or entity_id
    return {
        "target_identity": target_identity,
        "track_id": track_id,
        "entity_id": entity_id,
    }


def _recognition_target_final_admission_policy(
    recognition: Mapping[str, Any],
    *,
    max_issue_source_frame_age_ms: float,
    revalidate_position_on_newer_scene: bool = False,
    max_target_revalidation_delta_px: float = 0.0,
) -> dict[str, Any]:
    lineage = _recognition_frame_lineage(recognition)
    target_identity = _recognition_target_identity_components(recognition)
    budget = max(0.0, float(max_issue_source_frame_age_ms or 0.0))
    delta_budget = max(0.0, float(max_target_revalidation_delta_px or 0.0))
    position_revalidation_configured = bool(revalidate_position_on_newer_scene)
    return {
        "schema_version": "output_dispatch_final_admission_policy_v0_1",
        "contract": "transport_neutral_exact_pre_issue_source_age_deadline_generation_target_guard_v0_1",
        "required": bool(budget > 0.0 or position_revalidation_configured),
        "max_source_frame_age_ms": budget,
        "max_revalidated_source_frame_age_ms": 0.0,
        "max_scene_observation_age_ms": 0.0,
        "max_target_revalidation_delta_px": delta_budget,
        "source_frame_captured_at_monotonic": float(
            lineage["captured_at_monotonic"]
        ),
        "deadline_at_monotonic_ms": 0,
        "arbitration_revision": "",
        "target_identity": str(target_identity["target_identity"]),
        "scene_identity": dict(lineage["scene_identity"]),
        "position_revalidation": {
            "schema_version": "output_dispatch_position_revalidation_policy_v0_1",
            "configured": position_revalidation_configured,
            "trigger": "newer_cached_scene",
            "max_delta_px": delta_budget,
            "blocking_wait_allowed": False,
            "automatic_coordinate_refresh": False,
        },
        "priority_revalidation": {
            "schema_version": "output_dispatch_priority_revalidation_policy_v0_1",
            "configured": False,
            "required": False,
            "trigger": "not_configured",
            "blocking_wait_allowed": False,
        },
    }


def _resolve_resource_value(plan: RuntimePlan, node: RuntimeNode, port: str) -> tuple[dict[str, Any] | None, str]:
    binding = node.input_bindings.get(port)
    if binding is None:
        return None, ""
    resource_id = binding.resource_id or binding.source_node
    resource = plan.resource_map().get(resource_id)
    if resource is None:
        return None, resource_id
    return dict(resource.value), resource_id


def _target_xy(target: dict[str, Any]) -> tuple[int | None, int | None]:
    if not isinstance(target, dict):
        return None, None
    if "x" in target and "y" in target:
        return int(float(target.get("x", 0) or 0)), int(float(target.get("y", 0) or 0))
    point = target.get("point")
    if isinstance(point, dict) and "x" in point and "y" in point:
        return int(float(point.get("x", 0) or 0)), int(float(point.get("y", 0) or 0))
    resolved_xy = target.get("resolved_xy")
    if isinstance(resolved_xy, dict) and "x" in resolved_xy and "y" in resolved_xy:
        return int(float(resolved_xy.get("x", 0) or 0)), int(float(resolved_xy.get("y", 0) or 0))
    return None, None


def _recognition_anchor_xy(recognition: dict[str, Any], anchor: str = "center") -> tuple[int | None, int | None, str]:
    """Resolve an anchor point from RecognitionResult v0-ish data.

    The minimal runner supports both the current mock probe shape
    (point={x,y}) and future richer detection shapes (box / bbox).
    """

    box = recognition.get("box")
    if isinstance(box, dict):
        left = box.get("left", box.get("x"))
        top = box.get("top", box.get("y"))
        right = box.get("right")
        bottom = box.get("bottom")
        width = box.get("width", box.get("w"))
        height = box.get("height", box.get("h"))
        try:
            left_f = float(left)
            top_f = float(top)
            if right is None and width is not None:
                right = left_f + float(width)
            if bottom is None and height is not None:
                bottom = top_f + float(height)
            right_f = float(right)
            bottom_f = float(bottom)
            if anchor in BBOX_ANCHORS and anchor != 'center':
                if anchor == 'bottom_center' and not (right_f > left_f and bottom_f > top_f):
                    return None, None, 'box.bottom_center_unavailable'
                x, y = bbox_anchor_xy(left_f, top_f, right_f, bottom_f, anchor)
                return int(x), int(y), 'box.' + anchor
            center_x = box.get("center_x", (left_f + right_f) / 2.0)
            center_y = box.get("center_y", (top_f + bottom_f) / 2.0)
            return int(float(center_x)), int(float(center_y)), "box.center"
        except Exception:
            pass

    if anchor == 'bottom_center':
        return None, None, 'box.bottom_center_unavailable'
    # Qt real vision probes return RecognitionResult.center as {x, y}.
    # Older/mock probes also expose point={x,y}.  Strict Port conversion must
    # consume both shapes explicitly; otherwise target.from_recognition fails
    # even when the recognition log clearly contains center=(x,y).
    center = recognition.get("center")
    if isinstance(center, dict) and "x" in center and "y" in center:
        try:
            return int(float(center.get("x", 0) or 0)), int(float(center.get("y", 0) or 0)), "center"
        except Exception:
            pass
    if isinstance(center, (list, tuple)) and len(center) >= 2:
        try:
            return int(float(center[0])), int(float(center[1])), "center"
        except Exception:
            pass

    bbox = recognition.get("bbox")
    if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
        try:
            left_f, top_f, right_f, bottom_f = [float(v) for v in bbox[:4]]
            if anchor == "top_left":
                return int(left_f), int(top_f), "bbox.top_left"
            if anchor == "top_right":
                return int(right_f), int(top_f), "bbox.top_right"
            if anchor == "bottom_left":
                return int(left_f), int(bottom_f), "bbox.bottom_left"
            if anchor == "bottom_right":
                return int(right_f), int(bottom_f), "bbox.bottom_right"
            return int((left_f + right_f) / 2.0), int((top_f + bottom_f) / 2.0), "bbox.center"
        except Exception:
            pass

    x, y = _target_xy(recognition)
    if x is not None and y is not None:
        return x, y, "point"
    return None, None, "missing"


def _recognition_box_bounds(recognition: dict[str, Any]) -> tuple[int, int, int, int] | None:
    box = recognition.get("box")
    if isinstance(box, dict):
        left = box.get("left", box.get("x"))
        top = box.get("top", box.get("y"))
        right = box.get("right")
        bottom = box.get("bottom")
        width = box.get("width", box.get("w"))
        height = box.get("height", box.get("h"))
        try:
            left_i = int(float(left))
            top_i = int(float(top))
            if right is None and width is not None:
                right = left_i + int(float(width))
            if bottom is None and height is not None:
                bottom = top_i + int(float(height))
            right_i = int(float(right))
            bottom_i = int(float(bottom))
            if right_i < left_i:
                left_i, right_i = right_i, left_i
            if bottom_i < top_i:
                top_i, bottom_i = bottom_i, top_i
            return left_i, top_i, right_i, bottom_i
        except Exception:
            return None
    bbox = recognition.get("bbox")
    if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
        try:
            left_i, top_i, right_i, bottom_i = [int(float(v)) for v in bbox[:4]]
            if right_i < left_i:
                left_i, right_i = right_i, left_i
            if bottom_i < top_i:
                top_i, bottom_i = bottom_i, top_i
            return left_i, top_i, right_i, bottom_i
        except Exception:
            return None
    return None


def _target_coordinate_space_from_param(params: dict[str, Any], recognition: dict[str, Any], *, default: str = "screen") -> str:
    coordinate_space = str(params.get("coordinate_space", default) or default)
    if coordinate_space == "source":
        coordinate_space = str(recognition.get("coordinate_space", default) or default)
    return _normalize_coordinate_space(coordinate_space, default)


def _apply_offset_and_random_to_xy(
    x: int,
    y: int,
    *,
    offset_x: int = 0,
    offset_y: int = 0,
    random_radius: int = 0,
) -> tuple[int, int, dict[str, Any]]:
    before = {"x": int(x), "y": int(y)}
    after_offset = {"x": int(x) + int(offset_x), "y": int(y) + int(offset_y)}
    dx = 0
    dy = 0
    if random_radius > 0:
        dx = random.randint(-random_radius, random_radius)
        dy = random.randint(-random_radius, random_radius)
    after_random = {"x": after_offset["x"] + dx, "y": after_offset["y"] + dy}
    return after_random["x"], after_random["y"], {
        "target_before_offset": before,
        "target_after_offset": after_offset,
        "target_after_random": after_random,
        "random_radius": int(random_radius),
        "random_delta": {"x": dx, "y": dy},
        "random_applied": bool(random_radius > 0),
    }


def _resolve_action_target_for_node(
    node: RuntimeNode,
    port: str,
    data_outputs: dict[str, dict[str, Any]],
    recognition_results: dict[str, dict[str, Any]],
    input_results: dict[str, dict[str, Any]],
    resolution: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    value = _resolve_bound_value(node, port, data_outputs, recognition_results, input_results, resolution)
    if resolution is not None:
        resolution["actual_type"] = type(value).__name__ if resolution.get("value_provided") else "MISSING"
    if not isinstance(value, dict):
        return None, f"missing ActionTarget input port={port}"
    if value.get("schema_version") != "action_target_v1" or not bool(value.get("ok", True)):
        return None, f"invalid ActionTarget input port={port}"
    x, y = _target_xy(value)
    if x is None or y is None:
        return None, f"ActionTarget input port={port} has no xy"
    return dict(value), ""


_FATAL_REAL_OBS_PREFIXES = (
    "CONDITION_REAL_PROBE_REQUIRED",
    "CONDITION_REAL_RECOGNITION_REQUIRED",
    "CONDITION_FRESH_RECOGNITION_REQUIRED",
    "CONDITION_REAL_TARGET_REQUIRED",
    "CONDITION_FRESH_TARGET_REQUIRED",
    "CONDITION_GROUP_INLINE_MOCK_FORBIDDEN_IN_REAL_OBSERVATION",
)


def _is_fatal_real_obs_error(detail: Any) -> bool:
    text = str(detail or "").strip()
    return any(text.startswith(prefix) for prefix in _FATAL_REAL_OBS_PREFIXES)


def _evidence_mock_or_stale_kind(payload: dict[str, Any]) -> str:
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    origin = str(payload.get("evidence_origin", metadata.get("evidence_origin", "")) or "").strip().lower()
    if (
        origin in {"mock", "self_check", "mock_probe"}
        or bool(payload.get("mock"))
        or bool(metadata.get("mock"))
        or bool(payload.get("forced_success_by_self_check"))
        or bool(metadata.get("forced_success_by_self_check"))
    ):
        return "mock"
    if (
        payload.get("fresh") is False
        or metadata.get("fresh") is False
        or payload.get("stale") is True
        or metadata.get("stale") is True
    ):
        return "stale"
    return ""


def _recognition_evidence_rejection(recognition: Any) -> str:
    if not isinstance(recognition, dict):
        return "CONDITION_REAL_RECOGNITION_REQUIRED"
    status = _evidence_mock_or_stale_kind(recognition)
    if status == "mock":
        return "CONDITION_REAL_RECOGNITION_REQUIRED"
    if status == "stale":
        return "CONDITION_FRESH_RECOGNITION_REQUIRED"
    return ""


def _action_target_evidence_rejection(target: Any) -> str:
    if not isinstance(target, dict):
        return "CONDITION_REAL_TARGET_REQUIRED"
    status = _evidence_mock_or_stale_kind(target)
    if status == "mock":
        return "CONDITION_REAL_TARGET_REQUIRED"
    if status == "stale":
        return "CONDITION_FRESH_TARGET_REQUIRED"
    metadata = target.get("metadata")
    if isinstance(metadata, dict) and isinstance(metadata.get("recognition"), dict):
        rec_rejection = _recognition_evidence_rejection(metadata.get("recognition"))
        if rec_rejection == "CONDITION_REAL_RECOGNITION_REQUIRED":
            return "CONDITION_REAL_TARGET_REQUIRED"
        if rec_rejection == "CONDITION_FRESH_RECOGNITION_REQUIRED":
            return "CONDITION_FRESH_TARGET_REQUIRED"
    return ""


def _resolve_bound_value(
    node: RuntimeNode,
    port: str,
    data_outputs: dict[str, dict[str, Any]],
    recognition_results: dict[str, dict[str, Any]],
    input_results: dict[str, dict[str, Any]],
    resolution: dict[str, Any] | None = None,
) -> Any:
    binding = node.input_bindings.get(port)
    if resolution is not None:
        resolution.update(value_provided=False, declared_output=False)
    if binding is None:
        return None
    if binding.source_node in data_outputs:
        source_outputs = data_outputs[binding.source_node]
        if binding.source_port in source_outputs:
            if resolution is not None:
                resolution.update(value_provided=True, declared_output=True, resolved_output_port=binding.source_port)
            return source_outputs[binding.source_port]
        if "result" in source_outputs:
            if resolution is not None:
                resolution.update(value_provided=True, declared_output=False, resolved_output_port="result")
            return source_outputs["result"]
    if binding.source_type == "recognition_result":
        if resolution is not None:
            resolution.update(value_provided=binding.source_node in recognition_results, declared_output=True)
        return recognition_results.get(binding.source_node)
    if binding.source_type == "input_result":
        if resolution is not None:
            resolution.update(value_provided=binding.source_node in input_results, declared_output=True)
        return input_results.get(binding.source_node)
    return None


def _runner_failure_fact(node: RuntimeNode, kind: str, **facts: Any) -> dict[str, Any]:
    """Facts recorded at a proven terminal branch, not inferred from visit order."""
    return {**dict(node.provenance or {}), "node_id": node.id, "node_op": node.op,
            "kind": kind, **facts}


def _action_target_failure_fact(node: RuntimeNode, resolution: dict[str, Any], *, dispatch: str) -> dict[str, Any]:
    bindings = _binding_list_for_port(node, "target")
    provided = bool(resolution.get("value_provided"))
    exact = len(bindings) == 1 and provided and bool(resolution.get("declared_output"))
    binding = bindings[0] if len(bindings) == 1 else None
    relation = "UNCONNECTED" if not bindings else ("AMBIGUOUS" if len(bindings) > 1 else
        ("INVALID_VALUE" if exact else "UPSTREAM_NOT_PROVIDED"))
    return _runner_failure_fact(node, "EDGE_DATA_FAILURE" if exact and binding.edge_id else "PORT_INPUT_FAILURE",
        target_port="target", expected_type="ActionTarget", actual_type=resolution.get("actual_type", "MISSING"),
        binding_status=relation, binding_count=len(bindings),
        source_node=binding.source_node if binding else "", source_port=binding.source_port if binding else "",
        edge_id=binding.edge_id if exact else "", binding_edge_id=binding.edge_id if binding else "",
        resolved_output_port=resolution.get("resolved_output_port", ""),
        value_provided=provided, declared_output=bool(resolution.get("declared_output")),
        binding_provenance=dict(binding.provenance or {}) if binding else {}, dispatch_state=dispatch)


def _action_detail(node: RuntimeNode) -> str:
    if node.op in {"key_press", "key_down", "key_up"}:
        return f"key={node.params.get('key', '')}"
    if node.op == "mouse_click" and str(node.params.get("target_mode", "") or "") == "current_pointer":
        return f"target=current_pointer button={node.params.get('button', '')}"
    if node.op in {"mouse_move", "mouse_click"}:
        return f"x={node.params.get('x', 0)} y={node.params.get('y', 0)} button={node.params.get('button', '')}"
    return ""


def _next_node_for_outcome(plan: RuntimePlan, node_id: str, outcome: str) -> str | None:
    """Resolve one deterministic Runtime endpoint, including virtual call sites.

    SubBlueprint call sites remain separate RuntimePlan v4 records instead of
    ordinary RuntimeNodes.  The controlled prototype may nevertheless route
    into and out of them using the snapshotted explicit exec routes.
    """

    next_edges = plan.outgoing_exec_edges(node_id, outcome)
    if next_edges:
        return next_edges[0].dst_node

    for call in list(getattr(plan, "subblueprint_calls", []) or []):
        if str(getattr(call, "id", "") or "") == str(node_id):
            routes = call.success_routes if outcome == "success" else call.failure_routes
            for route in routes:
                if route.enabled:
                    return route.dst_node
            return None
        for route in call.incoming_exec_routes:
            if (
                route.enabled
                and route.src_node == node_id
                and route.src_port == outcome
            ):
                return call.id
    return None


def _sequence_next_nodes(plan: RuntimePlan, node_id: str) -> list[str]:
    ordered: list[str] = []
    for port in ("then_1", "then_2", "then_3", "then_4"):
        for edge in plan.outgoing_exec_edges(node_id, port):
            if edge.dst_node not in ordered:
                ordered.append(edge.dst_node)
    return ordered
