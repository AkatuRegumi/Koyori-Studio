from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Callable, ClassVar
import time

from .models import RuntimeInputBinding, RuntimeNode, RuntimePlan, explicit_float_value
from .capture_contract import FrameSnapshot

YOLO_RUNTIME_FOUNDATION_CONTRACT = "yolo_runtime_foundation_v0_1"
YOLO_WATCHER_MONITOR_LIMITED_CONTRACT = "yolo_watcher_monitor_limited_enablement_v0_1"
YOLO_BACKEND_REQUEST_SCHEMA = "yolo_backend_request_v0_1"
YOLO_BACKEND_RESULT_SCHEMA = "yolo_backend_result_v0_1"
YOLO_RECOGNITION_RESULT_CONTRACT = "yolo_recognition_result_v0_1"
YOLO_RUNTIME_DIAGNOSTICS_SCHEMA = "yolo_runtime_diagnostics_v0_2"
YOLO_WATCHER_MONITOR_STABILITY_CONTRACT = "yolo_watcher_monitor_stability_ui_diagnostics_v0_1"
YOLO_RUNTIME_OP = "yolo_detect"
YOLO_RUNTIME_SPEC = "vision.yolo_detect"
YOLO_WATCHER_OP = "watcher_yolo_detect"
YOLO_WATCHER_SPEC = "watcher.yolo_detect"
YOLO_MODEL_RESOURCE_TYPE = "yolo_model"


@dataclass(frozen=True)
class YOLOBackendRequest:
    node_id: str
    backend_id: str
    model: dict[str, Any]
    region: dict[str, Any]
    capture_source: dict[str, Any]
    confidence_threshold: float
    iou_threshold: float
    class_filter: tuple[str, ...]
    max_detections: int
    selection_mode: str
    coordinate_space: str
    params: dict[str, Any] = field(default_factory=dict)
    schema_version: str = YOLO_BACKEND_REQUEST_SCHEMA
    contract: str = YOLO_RUNTIME_FOUNDATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["class_filter"] = list(self.class_filter)
        return data


@dataclass
class YOLOBackendResult:
    ok: bool
    detections: list[dict[str, Any]] = field(default_factory=list)
    backend_id: str = ""
    model_id: str = ""
    detail: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    schema_version: str = YOLO_BACKEND_RESULT_SCHEMA
    frame: ClassVar[FrameSnapshot | None] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


YOLOExecutor = Callable[[YOLOBackendRequest, RuntimeNode, RuntimePlan], YOLOBackendResult | dict[str, Any]]


def _first_binding(node: RuntimeNode, port: str) -> RuntimeInputBinding | None:
    binding = node.input_bindings.get(port)
    if isinstance(binding, RuntimeInputBinding):
        return binding
    if isinstance(binding, list):
        for item in binding:
            if isinstance(item, RuntimeInputBinding):
                return item
    return None


def _resource_value(plan: RuntimePlan, node: RuntimeNode, port: str) -> tuple[dict[str, Any], str]:
    binding = _first_binding(node, port)
    if binding is None:
        return {}, ""
    resource_id = str(binding.resource_id or binding.source_node or "")
    resource = plan.resource_map().get(resource_id)
    return (dict(resource.value), resource_id) if resource is not None else ({}, resource_id)


def _normalize_region(value: dict[str, Any], fallback_space: str = "screen") -> dict[str, Any]:
    if not isinstance(value, dict) or not value:
        return {}
    try:
        x = int(float(value.get("x", 0) or 0))
        y = int(float(value.get("y", 0) or 0))
        width = max(0, int(float(value.get("width", value.get("w", 0)) or 0)))
        height = max(0, int(float(value.get("height", value.get("h", 0)) or 0)))
    except Exception:
        return {}
    space = str(value.get("space", value.get("coordinate_space", fallback_space)) or fallback_space)
    return {
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "left": x,
        "top": y,
        "right": x + width,
        "bottom": y + height,
        "center_x": x + width // 2,
        "center_y": y + height // 2,
        "coordinate_space": space,
    }


def _normalize_class_filter(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        items = [part.strip() for part in value.replace(";", ",").split(",")]
    elif isinstance(value, (list, tuple, set)):
        items = [str(part).strip() for part in value]
    else:
        items = []
    return tuple(dict.fromkeys(item for item in items if item))


def build_yolo_backend_request(node: RuntimeNode, plan: RuntimePlan) -> YOLOBackendRequest:
    model_value, model_id = _resource_value(plan, node, "model")
    region_value, region_id = _resource_value(plan, node, "region")
    capture_value, capture_id = _resource_value(plan, node, "capture_source")
    coordinate_space = str(node.params.get("coordinate_space", "screen") or "screen")
    model = dict(model_value or {})
    if model_id:
        model["resource_id"] = model_id
    if "path" not in model:
        model["path"] = str(node.params.get("model_path", "") or "")
    backend_id = str(node.params.get("backend_id") or "auto")
    if backend_id in {"auto", "host"}:
        backend_id = str(model.get("backend_id") or backend_id)
    model.setdefault("backend_id", backend_id)
    region = _normalize_region(region_value, coordinate_space)
    if region_id:
        region["resource_id"] = region_id
    capture_source = dict(capture_value or {})
    if capture_id:
        capture_source["resource_id"] = capture_id
    if "source" not in capture_source:
        capture_source["source"] = str(node.params.get("capture_source", "screen") or "screen")
    confidence_threshold = explicit_float_value(node.params.get("confidence_threshold"), 0.25)
    iou_threshold = explicit_float_value(node.params.get("iou_threshold"), 0.45)
    try:
        max_detections = max(1, int(float(node.params.get("max_detections", 100) or 100)))
    except Exception:
        max_detections = 100
    selection_mode = str(node.params.get("selection_mode", "best_confidence") or "best_confidence")
    if selection_mode not in {"best_confidence", "largest_area", "first"}:
        selection_mode = "best_confidence"
    return YOLOBackendRequest(
        node_id=str(node.id),
        backend_id=backend_id,
        model=model,
        region=region,
        capture_source=capture_source,
        confidence_threshold=max(0.0, min(1.0, confidence_threshold)),
        iou_threshold=max(0.0, min(1.0, iou_threshold)),
        class_filter=_normalize_class_filter(node.params.get("class_filter", [])),
        max_detections=max_detections,
        selection_mode=selection_mode,
        coordinate_space=coordinate_space,
        params=dict(node.params),
    )


def _normalize_box(value: Any) -> dict[str, int]:
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        value = {"x": value[0], "y": value[1], "width": value[2], "height": value[3]}
    if not isinstance(value, dict):
        return {}
    try:
        x = int(round(float(value.get("x", value.get("left", 0)) or 0)))
        y = int(round(float(value.get("y", value.get("top", 0)) or 0)))
        if "width" in value or "w" in value:
            width = max(0, int(round(float(value.get("width", value.get("w", 0)) or 0))))
        else:
            width = max(0, int(round(float(value.get("right", x) or x) - x)))
        if "height" in value or "h" in value:
            height = max(0, int(round(float(value.get("height", value.get("h", 0)) or 0))))
        else:
            height = max(0, int(round(float(value.get("bottom", y) or y) - y)))
    except Exception:
        return {}
    return {
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "left": x,
        "top": y,
        "right": x + width,
        "bottom": y + height,
        "center_x": x + width // 2,
        "center_y": y + height // 2,
    }


def normalize_yolo_backend_result(value: YOLOBackendResult | dict[str, Any]) -> YOLOBackendResult:
    if isinstance(value, YOLOBackendResult):
        result = value
    elif isinstance(value, dict):
        raw_detections = value.get("detections", value.get("objects", []))
        result = YOLOBackendResult(
            ok=bool(value.get("ok", False)),
            detections=[dict(item) for item in raw_detections if isinstance(item, dict)] if isinstance(raw_detections, list) else [],
            backend_id=str(value.get("backend_id", value.get("backend", "")) or ""),
            model_id=str(value.get("model_id", value.get("model", "")) or ""),
            detail=str(value.get("detail", "") or ""),
            raw=dict(value.get("raw", {})) if isinstance(value.get("raw"), dict) else {},
        )
    else:
        raise TypeError(f"unsupported YOLO backend result type: {type(value).__name__}")
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(result.detections):
        box = _normalize_box(item.get("box", item.get("bbox", item)))
        if not box or box["width"] <= 0 or box["height"] <= 0:
            continue
        try:
            confidence = float(item.get("confidence", item.get("score", 0.0)) or 0.0)
        except Exception:
            confidence = 0.0
        if confidence > 1.0 and confidence <= 100.0:
            confidence /= 100.0
        normalized.append({
            "index": int(item.get("index", index) or index),
            "label": str(item.get("label", item.get("name", "")) or ""),
            "class_id": int(item["class_id"]) if item.get("class_id") is not None else (int(item["class"]) if item.get("class") is not None else -1),
            "confidence": max(0.0, min(1.0, confidence)),
            "score": max(0.0, min(1.0, confidence)),
            "box": box,
            "coordinate_space": str(item.get("coordinate_space", item.get("space", "region")) or "region"),
        })
    result.detections = normalized
    return result


def _project_detection_box(request: YOLOBackendRequest, detection: dict[str, Any]) -> dict[str, Any]:
    box = dict(detection.get("box", {}))
    source_space = str(detection.get("coordinate_space", "region") or "region")
    if source_space in {"region", "capture", "local"}:
        box["x"] = int(box.get("x", 0) or 0) + int(request.region.get("x", 0) or 0)
        box["y"] = int(box.get("y", 0) or 0) + int(request.region.get("y", 0) or 0)
        box["left"] = box["x"]
        box["top"] = box["y"]
        box["right"] = box["x"] + int(box.get("width", 0) or 0)
        box["bottom"] = box["y"] + int(box.get("height", 0) or 0)
        box["center_x"] = box["x"] + int(box.get("width", 0) or 0) // 2
        box["center_y"] = box["y"] + int(box.get("height", 0) or 0) // 2
    return box


def build_yolo_recognition_result(
    request: YOLOBackendRequest,
    backend_result: YOLOBackendResult | dict[str, Any],
    *,
    created_monotonic: float | None = None,
) -> dict[str, Any]:
    result = normalize_yolo_backend_result(backend_result)
    manifest = result.raw.get("frame_manifest")
    frame_lineage = {}
    if manifest:
        width, height = manifest["width"], manifest["height"]
        x, y = (manifest["region"] or (0, 0))[:2]
        space = manifest["coordinate_space"]
        region = _normalize_region(
            {"x": x, "y": y, "width": width, "height": height, "coordinate_space": space}
        )
        if "resource_id" in request.region:
            region["resource_id"] = request.region["resource_id"]
        request = replace(request, region=region, coordinate_space=space)
        for detection in result.detections:
            box = _project_detection_box(request, detection)
            if (
                detection["coordinate_space"] not in {"region", "capture", "local", space}
                or box["left"] < x or box["top"] < y
                or box["right"] > x + width or box["bottom"] > y + height
            ):
                result = replace(result, ok=False, detections=[], detail="YOLO_DETECTION_OUTSIDE_CAPTURE")
                break
        frame_lineage = {
            "frame_manifest": manifest,
            "frame_id": str(manifest["frame_id"]),
            "captured_at_monotonic": manifest["captured_at_monotonic"],
            "evidence_origin": result.raw["evidence_origin"],
        }
    filtered: list[dict[str, Any]] = []
    allowed = set(request.class_filter)
    for item in result.detections:
        if float(item.get("confidence", 0.0) or 0.0) < request.confidence_threshold:
            continue
        label = str(item.get("label", "") or "")
        class_id = str(item.get("class_id", -1))
        if allowed and label not in allowed and class_id not in allowed:
            continue
        projected = dict(item)
        projected["box"] = _project_detection_box(request, item)
        projected["coordinate_space"] = request.coordinate_space
        filtered.append(projected)
        if len(filtered) >= request.max_detections:
            break
    selected: dict[str, Any] = {}
    if filtered:
        if request.selection_mode == "largest_area":
            selected = max(filtered, key=lambda item: int(item["box"].get("width", 0)) * int(item["box"].get("height", 0)))
        elif request.selection_mode == "first":
            selected = filtered[0]
        else:
            selected = max(filtered, key=lambda item: float(item.get("confidence", 0.0) or 0.0))
    box = dict(selected.get("box", {})) if selected else {}
    point = {"x": box.get("center_x"), "y": box.get("center_y")} if box else {}
    score = float(selected.get("confidence", 0.0) or 0.0) if selected else 0.0
    matched = bool(result.ok and selected)
    now_mono = time.monotonic() if created_monotonic is None else float(created_monotonic)
    created_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    return {
        **frame_lineage,
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",
        "result_type": "yolo",
        "source_type": "yolo",
        "ok": bool(result.ok),
        "matched": matched,
        "hit": matched,
        "score": score,
        "confidence": score,
        "threshold": float(request.confidence_threshold),
        "label": str(selected.get("label", "") or ""),
        "class_id": int(selected.get("class_id")) if selected and selected.get("class_id") is not None else -1,
        "detection_count": len(filtered),
        "detections": filtered,
        "selected_detection": selected,
        "point": point,
        "center": point,
        "box": box,
        "boxes": [dict(item.get("box", {})) for item in filtered],
        "coordinate_space": request.coordinate_space,
        "source_node": request.node_id,
        "source_port": "result",
        "op": YOLO_RUNTIME_OP,
        "created_at": created_at,
        "created_monotonic": now_mono,
        "timestamp_monotonic": now_mono,
        "capture_source": dict(request.capture_source),
        "source_region": dict(request.region),
        "model": dict(request.model),
        "backend": str(result.backend_id or request.backend_id or "host"),
        "backend_ok": bool(result.ok),
        "predicate_reason": "detection_found" if matched else ("backend_failed" if not result.ok else "no_detection"),
        "metadata": {
            "yolo_runtime_contract": YOLO_RUNTIME_FOUNDATION_CONTRACT,
            "yolo_recognition_contract": YOLO_RECOGNITION_RESULT_CONTRACT,
            "backend_request_schema": YOLO_BACKEND_REQUEST_SCHEMA,
            "backend_result_schema": YOLO_BACKEND_RESULT_SCHEMA,
            "backend_id": str(result.backend_id or request.backend_id or "host"),
            "model_id": str(result.model_id or request.model.get("resource_id", request.model.get("path", "")) or ""),
            "confidence_threshold": float(request.confidence_threshold),
            "iou_threshold": float(request.iou_threshold),
            "class_filter": list(request.class_filter),
            "max_detections": int(request.max_detections),
            "selection_mode": request.selection_mode,
            "backend_detail": str(result.detail or ""),
            "backend_raw": dict(result.raw),
            "read_only_result": True,
            "real_input_enabled": False,
            "watcher_scheduler_enabled": False,
            "subblueprint_enabled": False,
            "persistent_backend_task": False,
        },
    }


def build_self_check_yolo_backend_result(node: RuntimeNode) -> YOLOBackendResult:
    label = str(node.params.get("mock_label", "target") or "target")
    try:
        confidence = float(node.params.get("mock_confidence", 0.95) or 0.0)
    except Exception:
        confidence = 0.0
    return YOLOBackendResult(
        ok=bool(node.params.get("mock_ok", True)),
        detections=[{
            "label": label,
            "class_id": int(node.params.get("mock_class_id", 0) or 0),
            "confidence": confidence,
            "box": {
                "x": int(node.params.get("mock_x", 12) or 12),
                "y": int(node.params.get("mock_y", 18) or 18),
                "width": max(1, int(node.params.get("mock_width", 64) or 64)),
                "height": max(1, int(node.params.get("mock_height", 48) or 48)),
            },
            "coordinate_space": "region",
        }],
        backend_id="self_check_mock",
        model_id="self_check_model",
        detail="structural self-check mock only",
        raw={"self_check": True},
    )


def validate_yolo_recognition_result(recognition: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(recognition, dict):
        return ["recognition must be a dict"]
    if recognition.get("schema_version") != "recognition_result_v1":
        errors.append("schema_version must be recognition_result_v1")
    if recognition.get("result_type") != "yolo":
        errors.append("result_type must be yolo")
    if recognition.get("source_type") != "yolo":
        errors.append("source_type must be yolo")
    if recognition.get("op") != YOLO_RUNTIME_OP:
        errors.append("op must be yolo_detect")
    if not isinstance(recognition.get("detections", []), list):
        errors.append("detections must be list")
    metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    if metadata.get("yolo_runtime_contract") != YOLO_RUNTIME_FOUNDATION_CONTRACT:
        errors.append("yolo runtime contract marker missing")
    if metadata.get("read_only_result") is not True:
        errors.append("read_only_result must be true")
    if metadata.get("real_input_enabled") is not False:
        errors.append("real_input_enabled must remain false")
    return errors


__all__ = [
    "YOLO_RUNTIME_FOUNDATION_CONTRACT",
    "YOLO_WATCHER_MONITOR_LIMITED_CONTRACT",
    "YOLO_BACKEND_REQUEST_SCHEMA",
    "YOLO_BACKEND_RESULT_SCHEMA",
    "YOLO_RECOGNITION_RESULT_CONTRACT",
    "YOLO_RUNTIME_DIAGNOSTICS_SCHEMA",
    "YOLO_WATCHER_MONITOR_STABILITY_CONTRACT",
    "YOLO_RUNTIME_OP",
    "YOLO_RUNTIME_SPEC",
    "YOLO_WATCHER_OP",
    "YOLO_WATCHER_SPEC",
    "YOLO_MODEL_RESOURCE_TYPE",
    "YOLOBackendRequest",
    "YOLOBackendResult",
    "YOLOExecutor",
    "build_yolo_backend_request",
    "normalize_yolo_backend_result",
    "build_yolo_recognition_result",
    "build_self_check_yolo_backend_result",
    "validate_yolo_recognition_result",
]
