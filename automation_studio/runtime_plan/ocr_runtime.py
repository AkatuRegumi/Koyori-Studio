from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
import re
import time

from automation_studio.ocr_languages import normalize_ocr_languages

from .models import RuntimeInputBinding, RuntimeNode, RuntimePlan

OCR_RUNTIME_FOUNDATION_CONTRACT = "ocr_runtime_foundation_v0_1"
OCR_BACKEND_REQUEST_SCHEMA = "ocr_backend_request_v0_1"
OCR_BACKEND_RESULT_SCHEMA = "ocr_backend_result_v0_1"
OCR_RECOGNITION_RESULT_CONTRACT = "ocr_recognition_result_v0_1"
OCR_RUNTIME_OP = "ocr_read"
OCR_RUNTIME_SPEC = "vision.ocr_read"
OCR_WATCHER_MONITOR_LIMITED_CONTRACT = "ocr_watcher_monitor_limited_enablement_v0_1"
OCR_WATCHER_SPEC = "watcher.ocr_text"
OCR_WATCHER_OP = "watcher_ocr_text"
OCR_REGION_RESOURCE_ALIAS_CONTRACT = "ocr_region_resource_alias_hotfix_v0_1"
OCR_WATCHER_MONITOR_STABILITY_CONTRACT = "ocr_watcher_monitor_stability_ui_diagnostics_v0_1"
OCR_RUNTIME_DIAGNOSTICS_SCHEMA = "ocr_runtime_diagnostics_v0_1"


@dataclass(frozen=True)
class OCRBackendRequest:
    node_id: str
    backend_id: str
    languages: tuple[str, ...]
    region: dict[str, Any]
    capture_source: dict[str, Any]
    match_mode: str
    expected_text: str
    case_sensitive: bool
    min_confidence: float
    max_chars: int
    params: dict[str, Any] = field(default_factory=dict)
    schema_version: str = OCR_BACKEND_REQUEST_SCHEMA
    contract: str = OCR_RUNTIME_FOUNDATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["languages"] = list(self.languages)
        return data


@dataclass
class OCRBackendResult:
    ok: bool
    text: str = ""
    confidence: float = 0.0
    lines: list[str] = field(default_factory=list)
    words: list[dict[str, Any]] = field(default_factory=list)
    boxes: list[dict[str, Any]] = field(default_factory=list)
    backend_id: str = ""
    detail: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    schema_version: str = OCR_BACKEND_RESULT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


OCRExecutor = Callable[[OCRBackendRequest, RuntimeNode, RuntimePlan], OCRBackendResult | dict[str, Any]]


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
        # Blueprint v2 resource.region historically appears in two equivalent
        # UI/storage shapes. NodeSpec/demo values use width/height, while the
        # Resource Center editor persists x/y/w/h. OCR must consume the same
        # explicit region regardless of which editor produced it.
        width_value = value.get("width", value.get("w", 0))
        height_value = value.get("height", value.get("h", 0))
        width = max(0, int(float(width_value or 0)))
        height = max(0, int(float(height_value or 0)))
    except Exception:
        return {}
    space = str(value.get("space", value.get("coordinate_space", fallback_space)) or fallback_space)
    # Region authoring historically persisted "window" while RuntimePlan and
    # capture providers use the canonical "window_client" vocabulary.  Normalize
    # only this storage alias at the OCR request boundary; do not rewrite the
    # saved Blueprint or infer a capture backend here.
    if space == "window":
        space = "window_client"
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


def build_ocr_backend_request(node: RuntimeNode, plan: RuntimePlan) -> OCRBackendRequest:
    region_value, region_id = _resource_value(plan, node, "region")
    capture_value, capture_id = _resource_value(plan, node, "capture_source")
    coordinate_space = str(node.params.get("coordinate_space", "screen") or "screen")
    region = _normalize_region(region_value, coordinate_space)
    if region_id:
        region["resource_id"] = region_id
    capture_source = dict(capture_value or {})
    if capture_id:
        capture_source["resource_id"] = capture_id
    if "source" not in capture_source:
        capture_source["source"] = str(node.params.get("capture_source", "screen") or "screen")
    try:
        min_confidence = float(node.params.get("min_confidence", 0.0) or 0.0)
    except Exception:
        min_confidence = 0.0
    try:
        max_chars = max(1, int(float(node.params.get("max_chars", 4096) or 4096)))
    except Exception:
        max_chars = 4096
    match_mode = str(node.params.get("match_mode", "non_empty") or "non_empty")
    if match_mode not in {"non_empty", "contains", "equals", "regex", "always"}:
        match_mode = "non_empty"
    return OCRBackendRequest(
        node_id=str(node.id),
        backend_id=str(node.params.get("backend_id", "auto") or "auto"),
        languages=normalize_ocr_languages(node.params.get("languages", "eng")),
        region=region,
        capture_source=capture_source,
        match_mode=match_mode,
        expected_text=str(node.params.get("expected_text", "") or ""),
        case_sensitive=bool(node.params.get("case_sensitive", False)),
        min_confidence=max(0.0, min(1.0, min_confidence)),
        max_chars=max_chars,
        params=dict(node.params),
    )


def normalize_ocr_backend_result(value: OCRBackendResult | dict[str, Any]) -> OCRBackendResult:
    if isinstance(value, OCRBackendResult):
        result = value
    elif isinstance(value, dict):
        result = OCRBackendResult(
            ok=bool(value.get("ok", False)),
            text=str(value.get("text", value.get("raw_text", "")) or ""),
            confidence=float(value.get("confidence", value.get("score", 0.0)) or 0.0),
            lines=[str(item) for item in value.get("lines", [])] if isinstance(value.get("lines"), list) else [],
            words=[dict(item) for item in value.get("words", []) if isinstance(item, dict)] if isinstance(value.get("words"), list) else [],
            boxes=[dict(item) for item in value.get("boxes", []) if isinstance(item, dict)] if isinstance(value.get("boxes"), list) else [],
            backend_id=str(value.get("backend_id", value.get("backend", "")) or ""),
            detail=str(value.get("detail", "") or ""),
            raw=dict(value.get("raw", {})) if isinstance(value.get("raw"), dict) else {},
        )
    else:
        raise TypeError(f"unsupported OCR backend result type: {type(value).__name__}")
    confidence = float(result.confidence or 0.0)
    if confidence > 1.0 and confidence <= 100.0:
        confidence /= 100.0
    result.confidence = max(0.0, min(1.0, confidence))
    result.text = str(result.text or "")
    if not result.lines and result.text:
        result.lines = result.text.splitlines() or [result.text]
    return result


def evaluate_ocr_match(request: OCRBackendRequest, result: OCRBackendResult) -> tuple[bool, str]:
    if not result.ok:
        return False, "backend_failed"
    if float(result.confidence or 0.0) < float(request.min_confidence or 0.0):
        return False, "confidence_below_min"
    text = str(result.text or "")
    expected = str(request.expected_text or "")
    lhs = text if request.case_sensitive else text.casefold()
    rhs = expected if request.case_sensitive else expected.casefold()
    mode = request.match_mode
    if mode == "always":
        return True, "always"
    if mode == "non_empty":
        return bool(text.strip()), "text_non_empty" if text.strip() else "text_empty"
    if not expected:
        return False, "expected_text_empty"
    if mode == "contains":
        return rhs in lhs, "contains" if rhs in lhs else "not_contains"
    if mode == "equals":
        return lhs == rhs, "equals" if lhs == rhs else "not_equals"
    if mode == "regex":
        flags = 0 if request.case_sensitive else re.IGNORECASE
        try:
            matched = re.search(expected, text, flags) is not None
        except re.error as exc:
            return False, f"regex_error:{exc}"
        return matched, "regex_match" if matched else "regex_no_match"
    return False, "unsupported_match_mode"


def _canonical_frame_manifest_from_backend_raw(raw: Any) -> dict[str, Any]:
    """Return canonical capture lineage already attached by the OCR product.

    Runtime OCR adapters may expose arbitrary backend diagnostics in ``raw``.
    Only the canonical OCR product is allowed to promote one of those payloads
    into RecognitionResult frame lineage used by ActionTarget freshness gates.
    This keeps target/Runner code independent of RapidOCR/WGC/MSS internals and
    avoids treating injected/mock backend diagnostics as authoritative capture
    lineage.
    """

    if not isinstance(raw, dict):
        return {}
    contract = str(raw.get("canonical_ocr_product_contract", "") or "").strip()
    schema = str(raw.get("canonical_ocr_product_schema", "") or "").strip()
    if not contract or not schema:
        return {}
    manifest = raw.get("frame_manifest")
    if not isinstance(manifest, dict) or not manifest:
        return {}
    return dict(manifest)


def build_ocr_recognition_result(
    request: OCRBackendRequest,
    backend_result: OCRBackendResult | dict[str, Any],
    *,
    created_monotonic: float | None = None,
) -> dict[str, Any]:
    result = normalize_ocr_backend_result(backend_result)
    text = result.text[: request.max_chars]
    truncated = len(result.text) > request.max_chars
    result.text = text
    matched, predicate_reason = evaluate_ocr_match(request, result)
    region = dict(request.region or {})
    frame_manifest = _canonical_frame_manifest_from_backend_raw(result.raw)
    if request.params.get("active_target_client") and frame_manifest.get("region"):
        x, y, width, height = frame_manifest["region"]
        region = _normalize_region({"x": x, "y": y, "width": width, "height": height}, "screen")
    coordinate_space = str(region.get("coordinate_space", request.params.get("coordinate_space", "screen")) or "screen")
    point: dict[str, Any] = {}
    box: dict[str, Any] = {}
    if region and int(region.get("width", 0) or 0) > 0 and int(region.get("height", 0) or 0) > 0:
        box = {
            "x": int(region.get("x", 0) or 0),
            "y": int(region.get("y", 0) or 0),
            "width": int(region.get("width", 0) or 0),
            "height": int(region.get("height", 0) or 0),
            "left": int(region.get("left", region.get("x", 0)) or 0),
            "top": int(region.get("top", region.get("y", 0)) or 0),
            "right": int(region.get("right", 0) or 0),
            "bottom": int(region.get("bottom", 0) or 0),
            "center_x": int(region.get("center_x", 0) or 0),
            "center_y": int(region.get("center_y", 0) or 0),
        }
        point = {"x": box["center_x"], "y": box["center_y"]}
    now_mono = time.monotonic() if created_monotonic is None else float(created_monotonic)
    created_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    recognition: dict[str, Any] = {
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",
        "result_type": "ocr",
        "source_type": "ocr",
        "ok": bool(result.ok),
        "matched": bool(matched),
        "hit": bool(matched),
        "score": float(result.confidence or 0.0),
        "confidence": float(result.confidence or 0.0),
        "threshold": float(request.min_confidence or 0.0),
        "text": text,
        "raw_text": text,
        "lines": list(result.lines),
        "words": [dict(item) for item in result.words],
        "boxes": [dict(item) for item in result.boxes],
        "backend": str(result.backend_id or request.backend_id or "host"),
        "backend_ok": bool(result.ok),
        "predicate_reason": predicate_reason,
        "coordinate_space": coordinate_space,
        "point": point,
        "center": point,
        "box": box,
        "source_node": request.node_id,
        "source_port": "result",
        "op": OCR_RUNTIME_OP,
        "created_at": created_at,
        "created_monotonic": now_mono,
        "timestamp_monotonic": now_mono,
        "capture_source": dict(request.capture_source),
        "source_region": region or None,
        "metadata": {
            "ocr_runtime_contract": OCR_RUNTIME_FOUNDATION_CONTRACT,
            "ocr_recognition_contract": OCR_RECOGNITION_RESULT_CONTRACT,
            "backend_request_schema": OCR_BACKEND_REQUEST_SCHEMA,
            "backend_result_schema": OCR_BACKEND_RESULT_SCHEMA,
            "backend_id": str(result.backend_id or request.backend_id or "host"),
            "languages": list(request.languages),
            "match_mode": request.match_mode,
            "expected_text": request.expected_text,
            "case_sensitive": bool(request.case_sensitive),
            "min_confidence": float(request.min_confidence),
            "max_chars": int(request.max_chars),
            "text_truncated": bool(truncated),
            "predicate_reason": predicate_reason,
            "backend_detail": str(result.detail or ""),
            "backend_raw": dict(result.raw),
            "read_only_result": True,
            "real_input_enabled": False,
            "watcher_scheduler_enabled": False,
        },
    }
    if frame_manifest:
        recognition["frame_manifest"] = frame_manifest
    return recognition


def build_self_check_ocr_backend_result(node: RuntimeNode) -> OCRBackendResult:
    text = str(node.params.get("mock_text", "Automation Studio OCR") or "")
    try:
        confidence = float(node.params.get("mock_confidence", 0.98) or 0.0)
    except Exception:
        confidence = 0.0
    return OCRBackendResult(
        ok=bool(node.params.get("mock_ok", True)),
        text=text,
        confidence=confidence,
        lines=text.splitlines() or ([text] if text else []),
        backend_id="self_check_mock",
        detail="structural self-check mock only",
        raw={"self_check": True},
    )


def validate_ocr_recognition_result(recognition: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(recognition, dict):
        return ["recognition must be a dict"]
    if recognition.get("schema_version") != "recognition_result_v1":
        errors.append("schema_version must be recognition_result_v1")
    if recognition.get("result_type") != "ocr":
        errors.append("result_type must be ocr")
    if recognition.get("source_type") != "ocr":
        errors.append("source_type must be ocr")
    if recognition.get("op") != OCR_RUNTIME_OP:
        errors.append("op must be ocr_read")
    if not isinstance(recognition.get("text", ""), str):
        errors.append("text must be string")
    try:
        score = float(recognition.get("score", 0.0) or 0.0)
        if not 0.0 <= score <= 1.0:
            errors.append("score must be in [0,1]")
    except Exception:
        errors.append("score must be numeric")
    metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    if metadata.get("ocr_runtime_contract") != OCR_RUNTIME_FOUNDATION_CONTRACT:
        errors.append("ocr runtime contract marker missing")
    if metadata.get("read_only_result") is not True:
        errors.append("read_only_result must be true")
    if metadata.get("real_input_enabled") is not False:
        errors.append("real_input_enabled must remain false")
    return errors


__all__ = [
    "OCR_RUNTIME_FOUNDATION_CONTRACT",
    "OCR_BACKEND_REQUEST_SCHEMA",
    "OCR_BACKEND_RESULT_SCHEMA",
    "OCR_RECOGNITION_RESULT_CONTRACT",
    "OCR_RUNTIME_OP",
    "OCR_RUNTIME_SPEC",
    "OCR_WATCHER_MONITOR_LIMITED_CONTRACT",
    "OCR_WATCHER_SPEC",
    "OCR_WATCHER_OP",
    "OCR_REGION_RESOURCE_ALIAS_CONTRACT",
    "OCR_WATCHER_MONITOR_STABILITY_CONTRACT",
    "OCR_RUNTIME_DIAGNOSTICS_SCHEMA",
    "OCRBackendRequest",
    "OCRBackendResult",
    "OCRExecutor",
    "build_ocr_backend_request",
    "normalize_ocr_backend_result",
    "evaluate_ocr_match",
    "build_ocr_recognition_result",
    "build_self_check_ocr_backend_result",
    "validate_ocr_recognition_result",
]
