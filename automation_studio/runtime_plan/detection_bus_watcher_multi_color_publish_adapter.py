from __future__ import annotations

from copy import deepcopy
from typing import Any


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return deepcopy(value) if isinstance(value, list) else []


def build_watcher_multi_color_detection_bus_publish_fields(
    *,
    recognition: dict[str, Any],
    legacy_event: Any,
    legacy_event_dict: dict[str, Any],
    provider_id: str,
) -> dict[str, Any]:
    """Build the publish-only DetectionBus mirror for watcher.multi_color_match.

    Only fields already emitted by the authoritative legacy multi-color watcher
    result are mirrored.  This adapter does not query, claim, acknowledge,
    project or route DetectionBus events.
    """

    metadata = _dict(recognition.get("metadata"))
    point = _dict(getattr(legacy_event, "point", {}))
    box = _dict(getattr(legacy_event, "box", {}))
    anchor_point = _dict(recognition.get("anchor_point")) or point
    frame_id = str(getattr(legacy_event, "frame_id", "") or "")
    coordinate_space = str(getattr(legacy_event, "coordinate_space", "screen") or "screen")
    legacy_event_id = str(getattr(legacy_event, "event_id", "") or "")

    payload = {
        "matched": bool(getattr(legacy_event, "matched", False)),
        "score": float(getattr(legacy_event, "score", 0.0) or 0.0),
        "threshold": float(getattr(legacy_event, "threshold", 0.0) or 0.0),
        "point": point,
        "box": box,
        "result_type": str(getattr(legacy_event, "result_type", "") or recognition.get("result_type", "")),
        "watcher_outcome": str(recognition.get("watcher_outcome", "") or ""),
        "match_mode": str(recognition.get("match_mode", metadata.get("match_mode", "")) or ""),
        "anchor_name": str(recognition.get("anchor_name", "") or ""),
        "anchor_index": int(recognition.get("anchor_index", 0) or 0),
        "anchor_point": anchor_point,
        "points": _list(recognition.get("points")),
        "matched_points": _list(recognition.get("matched_points")),
        "failed_points": _list(recognition.get("failed_points")),
        "point_count": int(recognition.get("point_count", metadata.get("point_count", 0)) or 0),
        "matched_count": int(recognition.get("matched_count", len(_list(recognition.get("matched_points")))) or 0),
        "failed_count": int(recognition.get("failed_count", len(_list(recognition.get("failed_points")))) or 0),
        "tolerance": int(metadata.get("tolerance", 0) or 0),
        "color_points_resource_id": str(metadata.get("color_points_resource_id", "") or ""),
        "color_point_resource_input_v0_1": bool(metadata.get("color_point_resource_input_v0_1", False)),
        "legacy_event_id": legacy_event_id,
        "legacy_schema_version": str(legacy_event_dict.get("schema_version", "") or ""),
    }
    target_provenance = {
        "anchor": "anchor_point" if anchor_point else ("box.center" if box else ("point" if point else "")),
        "legacy_event_id": legacy_event_id,
        "frame_id": frame_id,
        "capture_provider": str(provider_id or ""),
        "coordinate_space": coordinate_space,
        "point": point,
        "box": box,
        "match_mode": payload["match_mode"],
        "anchor_name": payload["anchor_name"],
        "anchor_index": payload["anchor_index"],
        "anchor_point": anchor_point,
        "color_points_resource_id": payload["color_points_resource_id"],
    }
    return {
        "source": "watcher.multi_color_match",
        "payload": payload,
        "target_provenance": target_provenance,
    }
