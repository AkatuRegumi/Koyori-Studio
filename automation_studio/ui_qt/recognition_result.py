from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from automation_studio.ui_qt.capture_service import CaptureResult


BoxDict = dict[str, int]
PointDict = dict[str, int]


def _xywh_box(box: Any) -> BoxDict | None:
    if not box:
        return None
    try:
        x, y, w, h = box
        return {"x": int(x), "y": int(y), "w": int(w), "h": int(h)}
    except Exception:
        return None


def _xy_point(point: Any) -> PointDict | None:
    if not point:
        return None
    try:
        x, y = point
        return {"x": int(x), "y": int(y)}
    except Exception:
        return None


def _dedupe_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in values:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _capture_region(result: CaptureResult | None) -> BoxDict | None:
    if result is None or result.region is None:
        return None
    return _xywh_box(result.region)


def _offset_box(box: BoxDict | None, dx: int, dy: int) -> BoxDict | None:
    if box is None:
        return None
    value = dict(box)
    value["x"] = int(value.get("x", 0)) + int(dx)
    value["y"] = int(value.get("y", 0)) + int(dy)
    return value


def _offset_point(point: PointDict | None, dx: int, dy: int) -> PointDict | None:
    if point is None:
        return None
    return {"x": int(point.get("x", 0)) + int(dx), "y": int(point.get("y", 0)) + int(dy)}


def _capture_region_offset(result: CaptureResult | None) -> tuple[int, int]:
    if result is None or result.region is None:
        return 0, 0
    try:
        x, y, _w, _h = result.region
        return int(x), int(y)
    except Exception:
        return 0, 0


@dataclass
class RecognitionResult:
    """Unified v0 recognition result for UI preview probes.

    V4.12.10 still keeps recognition execution in preview/debug tooling.  This
    schema is the bridge that later Runner v2, ActionTarget, Watcher/Monitor and
    failure artifacts can consume without reading ad-hoc UI text.
    """

    schema_version: str = "recognition_result_v0"
    ok: bool = False
    matched: bool = False
    kind: str = "unknown"
    source: str = "preview"
    score: float | None = None
    threshold: float | None = None
    match_mode: str = ""
    ratio_threshold: float | None = None
    match_ratio: float | None = None
    box: BoxDict | None = None
    center: PointDict | None = None
    points: list[dict[str, Any]] = field(default_factory=list)
    coordinate_space: str = ""
    capture_source: str = ""
    capture_backend: str = ""
    capture_final_backend: str = ""
    capture_policy: str = ""
    occlusion_risk: str = ""
    capture_size: BoxDict | None = None
    capture_region: BoxDict | None = None
    frame_id: int | None = None
    timestamp: str = ""
    elapsed_ms: float = 0.0
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_image_match(
        cls,
        image_result: Any,
        capture_result: CaptureResult | None,
        *,
        kind: str = "template_match",
        source: str = "preview",
    ) -> "RecognitionResult":
        capture_size = None
        if capture_result is not None:
            capture_size = {"w": int(capture_result.width), "h": int(capture_result.height)}
        elif getattr(image_result, "capture_size", None):
            w, h = image_result.capture_size
            capture_size = {"w": int(w), "h": int(h)}
        local_box = _xywh_box(getattr(image_result, "box", None))
        local_center = _xy_point(getattr(image_result, "center", None))
        region_dx, region_dy = _capture_region_offset(capture_result)
        # ImageMatchService matches against the pixels of the captured pixmap.
        # When CaptureService has cropped a region, OpenCV returns coordinates
        # local to that cropped pixmap. Runtime targets, DetectionEvents and
        # click actions, however, must remain in the capture result's declared
        # coordinate space (screen/window_client/capture). Apply the capture
        # region offset here so a region-limited TemplateMatch does not click
        # as if the crop started at 0,0. Keep local coordinates in metadata for
        # debugging.
        absolute_box = _offset_box(local_box, region_dx, region_dy)
        absolute_center = _offset_point(local_center, region_dx, region_dy)
        metadata = {
            "template_path": str(getattr(image_result, "template_path", "") or ""),
            "template_size": _size_dict(getattr(image_result, "template_size", None)),
        }
        if region_dx or region_dy:
            metadata.update({
                "local_box": local_box,
                "local_center": local_center,
                "capture_region_offset_applied": True,
                "capture_region_offset": {"x": region_dx, "y": region_dy},
            })
        return cls(
            ok=bool(getattr(image_result, "ok", False)),
            matched=bool(getattr(image_result, "matched", False)),
            kind=kind,
            source=source,
            score=float(getattr(image_result, "score", 0.0) or 0.0),
            threshold=float(getattr(image_result, "threshold", 0.0) or 0.0),
            box=absolute_box,
            center=absolute_center,
            coordinate_space=getattr(capture_result, "coordinate_space", "") if capture_result is not None else "",
            capture_source=str(getattr(image_result, "capture_source", "") or ""),
            capture_backend=str(getattr(image_result, "capture_backend", "") or getattr(capture_result, "backend", "") or ""),
            capture_final_backend=str(
                getattr(image_result, "capture_final_backend", "")
                or getattr(capture_result, "final_backend", "")
                or getattr(capture_result, "backend", "")
                or ""
            ),
            capture_policy=str(getattr(capture_result, "capture_policy", "") or "") if capture_result is not None else "",
            occlusion_risk=str(getattr(capture_result, "occlusion_risk", "") or "") if capture_result is not None else "",
            capture_size=capture_size,
            capture_region=_capture_region(capture_result),
            frame_id=int(capture_result.frame_id) if capture_result is not None else None,
            timestamp=str(capture_result.timestamp) if capture_result is not None else "",
            elapsed_ms=float(getattr(image_result, "elapsed_ms", 0.0) or 0.0),
            warnings=_dedupe_strings(
                list(getattr(image_result, "warnings", []) or [])
                + (list(capture_result.warnings or []) if capture_result is not None else [])
            ),
            error=str(getattr(image_result, "error", "") or ""),
            metadata=metadata,
        )

    @classmethod
    def from_color_match(
        cls,
        color_result: Any,
        capture_result: CaptureResult | None,
        *,
        kind: str = "color_points",
        source: str = "preview",
    ) -> "RecognitionResult":
        capture_size = None
        if capture_result is not None:
            capture_size = {"w": int(capture_result.width), "h": int(capture_result.height)}
        elif getattr(color_result, "capture_size", None):
            w, h = color_result.capture_size
            capture_size = {"w": int(w), "h": int(h)}
        points: list[dict[str, Any]] = []
        for item in list(getattr(color_result, "point_results", []) or []):
            points.append(
                {
                    "index": int(getattr(item, "index", 0) or 0),
                    "enabled": bool(getattr(item, "enabled", False)),
                    "matched": bool(getattr(item, "matched", False)),
                    "in_bounds": bool(getattr(item, "in_bounds", False)),
                    "x": int(getattr(item, "x", 0) or 0),
                    "y": int(getattr(item, "y", 0) or 0),
                    "local_x": int(getattr(item, "local_x", 0) or 0),
                    "local_y": int(getattr(item, "local_y", 0) or 0),
                    "target_color": str(getattr(item, "target_color", "") or ""),
                    "actual_color": str(getattr(item, "actual_color", "") or ""),
                    "tolerance": float(getattr(item, "tolerance", 0.0) or 0.0),
                    "delta": list(getattr(item, "delta", []) or []),
                    "max_delta": getattr(item, "max_delta", None),
                    "note": str(getattr(item, "note", "") or ""),
                    "warning": str(getattr(item, "warning", "") or ""),
                }
            )
        return cls(
            ok=bool(getattr(color_result, "ok", False)),
            matched=bool(getattr(color_result, "matched", False)),
            kind=kind,
            source=source,
            match_mode=str(getattr(color_result, "match_mode", "") or ""),
            ratio_threshold=float(getattr(color_result, "ratio_threshold", 0.0) or 0.0),
            match_ratio=float(getattr(color_result, "match_ratio", 0.0) or 0.0),
            points=points,
            coordinate_space=str(getattr(color_result, "coordinate_space", "") or ""),
            capture_source=str(getattr(color_result, "capture_source", "") or ""),
            capture_backend=str(getattr(color_result, "capture_backend", "") or getattr(capture_result, "backend", "") or ""),
            capture_final_backend=str(
                getattr(color_result, "capture_final_backend", "")
                or getattr(capture_result, "final_backend", "")
                or getattr(capture_result, "backend", "")
                or ""
            ),
            capture_policy=str(getattr(capture_result, "capture_policy", "") or "") if capture_result is not None else "",
            occlusion_risk=str(getattr(capture_result, "occlusion_risk", "") or "") if capture_result is not None else "",
            capture_size=capture_size,
            capture_region=_capture_region(capture_result),
            frame_id=int(capture_result.frame_id) if capture_result is not None else None,
            timestamp=str(capture_result.timestamp) if capture_result is not None else "",
            elapsed_ms=float(getattr(color_result, "elapsed_ms", 0.0) or 0.0),
            warnings=_dedupe_strings(
                list(getattr(color_result, "warnings", []) or [])
                + (list(capture_result.warnings or []) if capture_result is not None else [])
            ),
            error=str(getattr(color_result, "error", "") or ""),
            metadata={
                "total_points": int(getattr(color_result, "total_points", 0) or 0),
                "enabled_points": int(getattr(color_result, "enabled_points", 0) or 0),
                "matched_points": int(getattr(color_result, "matched_points", 0) or 0),
                "failed_points": int(getattr(color_result, "failed_points", 0) or 0),
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "ok": self.ok,
            "matched": self.matched,
            "kind": self.kind,
            "source": self.source,
            "score": self.score,
            "threshold": self.threshold,
            "match_mode": self.match_mode,
            "ratio_threshold": self.ratio_threshold,
            "match_ratio": self.match_ratio,
            "box": self.box,
            "center": self.center,
            "points": self.points,
            "coordinate_space": self.coordinate_space,
            "capture_source": self.capture_source,
            "capture_backend": self.capture_backend,
            "capture_final_backend": self.capture_final_backend,
            "capture_policy": self.capture_policy,
            "occlusion_risk": self.occlusion_risk,
            "capture_size": self.capture_size,
            "capture_region": self.capture_region,
            "frame_id": self.frame_id,
            "timestamp": self.timestamp,
            "elapsed_ms": self.elapsed_ms,
            "warnings": self.warnings,
            "error": self.error,
            "metadata": self.metadata,
        }


def _size_dict(value: Any) -> dict[str, int] | None:
    if not value:
        return None
    try:
        w, h = value
        return {"w": int(w), "h": int(h)}
    except Exception:
        return None
