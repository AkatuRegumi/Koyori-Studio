from __future__ import annotations

from copy import deepcopy
from typing import Any


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return deepcopy(value) if isinstance(value, list) else []


def build_watcher_color_detection_bus_publish_fields(
    *,
    recognition: dict[str, Any],
    legacy_event: Any,
    legacy_event_dict: dict[str, Any],
    provider_id: str,
) -> dict[str, Any]:
    """Build the publish-only DetectionBus mirror for watcher.color_match.

    The adapter intentionally mirrors only fields already produced by the
    authoritative legacy watcher/color result.  It does not define a new color
    schema and it does not participate in Monitor query/claim/ack routing.
    """

    metadata = _dict(recognition.get("metadata"))
    point = _dict(getattr(legacy_event, "point", {}))
    box = _dict(getattr(legacy_event, "box", {}))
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
        "color": str(recognition.get("color", "") or ""),
        "observed_color": str(recognition.get("observed_color", "") or ""),
        "tolerance": int(recognition.get("tolerance", metadata.get("tolerance", 0)) or 0),
        "points": _list(recognition.get("points")),
        "matched_points": _list(recognition.get("matched_points")),
        "failed_points": _list(recognition.get("failed_points")),
        "point_count": int(recognition.get("point_count", metadata.get("point_count", 0)) or 0),
        "matched_count": int(recognition.get("matched_count", len(_list(recognition.get("matched_points")))) or 0),
        "failed_count": int(recognition.get("failed_count", len(_list(recognition.get("failed_points")))) or 0),
        "color_points_resource_id": str(metadata.get("color_points_resource_id", "") or ""),
        "color_point_resource_input_v0_1": bool(metadata.get("color_point_resource_input_v0_1", False)),
        "legacy_event_id": legacy_event_id,
        "legacy_schema_version": str(legacy_event_dict.get("schema_version", "") or ""),
    }
    target_provenance = {
        "anchor": "box.center" if box else ("point" if point else ""),
        "legacy_event_id": legacy_event_id,
        "frame_id": frame_id,
        "capture_provider": str(provider_id or ""),
        "coordinate_space": coordinate_space,
        "point": point,
        "box": box,
        "color": payload["color"],
        "observed_color": payload["observed_color"],
        "color_points_resource_id": payload["color_points_resource_id"],
    }
    return {
        "source": "watcher.color_match",
        "payload": payload,
        "target_provenance": target_provenance,
    }
