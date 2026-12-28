from __future__ import annotations

from dataclasses import asdict, dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any
import base64
import json
import struct
import tempfile
import time

from automation_studio.runtime_adapters import (
    YOLOBackendRegistry,
    YOLOBackendStatus,
    YOLOImageFrame,
)
from automation_studio.runtime_plan.yolo_runtime import (
    YOLOBackendRequest,
    YOLOBackendResult,
    build_yolo_recognition_result,
)

YOLO_REAL_MODEL_VALIDATION_CONTRACT = "yolo_real_model_end_to_end_validation_v0_1"
YOLO_REAL_MODEL_VALIDATION_REPORT = "yolo_real_model_end_to_end_report_v0_1"
YOLO_REAL_MODEL_VALIDATION_JSON = "yolo_real_model_validation.json"
YOLO_REAL_MODEL_VALIDATION_TEXT = "yolo_real_model_validation.txt"
YOLO_MODEL_RESOURCE_PREFLIGHT_SCHEMA = "yolo_model_resource_preflight_v0_1"

_WHITE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAAAgCAIAAAAt/+nTAAAAQElEQVR4nO3PQQ0AIBDAMMC/50MEj4ZkVbDtmVk/OzrgVQNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oD2gUyKwM953EnbgAAAABJRU5ErkJggg=="
)


@dataclass(slots=True)
class YOLORealModelScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class YOLORealModelValidationResult:
    ok: bool
    mode: str
    scenarios: list[YOLORealModelScenario]
    backend_manifest: dict[str, Any]
    resource_preflight: dict[str, Any]
    backend_result: dict[str, Any] = field(default_factory=dict)
    recognition_result: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: int = 0
    errors: list[str] = field(default_factory=list)
    schema_version: str = YOLO_REAL_MODEL_VALIDATION_REPORT
    contract: str = YOLO_REAL_MODEL_VALIDATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": self.ok,
            "mode": self.mode,
            "elapsed_ms": self.elapsed_ms,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
            "backend_manifest": dict(self.backend_manifest),
            "resource_preflight": dict(self.resource_preflight),
            "backend_result": dict(self.backend_result),
            "recognition_result": dict(self.recognition_result),
            "boundaries": {
                "default_on": False,
                "read_only": True,
                "real_input_enabled": False,
                "subblueprint_enabled": False,
                "persistent_task": False,
                "auto_download": False,
                "image_persisted": False,
                "model_object_serialized": False,
                "hard_timeout_enforced": False,
            },
        }


def _resolve_path(path_text: str, project_dir: str | Path | None = None) -> Path:
    raw = str(path_text or "").strip().strip('"')
    if not raw:
        return Path("")
    path = Path(raw).expanduser()
    if path.is_absolute():
        return path
    if project_dir:
        return Path(project_dir).expanduser() / path
    return Path.cwd() / path


def inspect_yolo_model_resource(
    path_text: str,
    *,
    backend_id: str = "auto",
    device: str = "auto",
    project_dir: str | Path | None = None,
    registry: YOLOBackendRegistry | None = None,
) -> dict[str, Any]:
    resolved = _resolve_path(path_text, project_dir)
    exists = bool(str(path_text or "").strip()) and resolved.is_file()
    suffix = resolved.suffix.lower() if str(path_text or "").strip() else ""
    size_bytes = int(resolved.stat().st_size) if exists else 0
    registry = registry or YOLOBackendRegistry()
    adapter, status = registry.resolve(backend_id, model_path=str(resolved))
    path_state = "ready" if exists else ("missing" if str(path_text or "").strip() else "required")
    backend_state = "ready" if adapter is not None and status.available else "unavailable"
    ready = bool(exists and adapter is not None and status.available)
    warnings: list[str] = []
    if status.backend_id == "onnx_yolo":
        if suffix and suffix != ".onnx":
            warnings.append("ONNX_YOLO_LOCAL_ONNX_REQUIRED")
        if (device if device != "auto" else "cpu") not in status.devices:
            warnings.append(f"ONNX_YOLO_DEVICE_UNAVAILABLE:{device}")
        ready = ready and not warnings
    if suffix and suffix not in {".pt", ".onnx", ".engine", ".torchscript", ".tflite", ".pb", ".yaml", ".yml"}:
        warnings.append(f"uncommon_model_extension:{suffix}")
    return {
        "schema_version": YOLO_MODEL_RESOURCE_PREFLIGHT_SCHEMA,
        "path": str(path_text or ""),
        "resolved_path": str(resolved) if str(path_text or "").strip() else "",
        "path_state": path_state,
        "exists": exists,
        "is_file": exists,
        "suffix": suffix,
        "size_bytes": size_bytes,
        "backend_id": str(backend_id or "auto"),
        "backend_state": backend_state,
        "backend_status": status.to_dict(),
        "device": str(device or "auto"),
        "ready": ready,
        "warnings": warnings,
        "local_model_required": True,
        "auto_download": False,
        "model_object_serialized": False,
    }


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    return 0, 0


def _load_image_as_png(path: Path) -> tuple[bytes, int, int, str]:
    data = path.read_bytes()
    width, height = _png_dimensions(data)
    if width > 0 and height > 0:
        return data, width, height, "png_passthrough"
    try:
        from PIL import Image  # type: ignore
    except Exception as exc:
        raise RuntimeError(
            "non-PNG image requires optional Pillow; install Pillow or provide a PNG screenshot"
        ) from exc
    with Image.open(path) as image:
        converted = image.convert("RGB")
        output = BytesIO()
        converted.save(output, format="PNG")
        return output.getvalue(), int(converted.width), int(converted.height), "pillow_to_png"


class _SelfTestAdapter:
    backend_id = "self_test"
    label = "Self-test YOLO Adapter"

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus(
            self.backend_id,
            self.label,
            True,
            "deterministic local-model/image contract adapter",
            capabilities=("detect", "local_model_only", "bounded_png_frame"),
        )

    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        return YOLOBackendResult(
            ok=True,
            detections=[{
                "label": "self_test_target",
                "class_id": 0,
                "confidence": 0.91,
                "box": {"x": 4, "y": 5, "width": 20, "height": 10},
                "coordinate_space": "region",
            }],
            backend_id=self.backend_id,
            model_id=str(request.model.get("path", "")),
            detail=f"frame={frame.width}x{frame.height}",
            raw={
                "error_code": "",
                "auto_download": False,
                "persistent_task": False,
                "image_persisted": False,
                "model_object_serialized": False,
            },
        )


def _execute_validation(
    *,
    model_path: Path,
    image_path: Path,
    backend_id: str,
    device: str,
    confidence: float,
    iou: float,
    max_detections: int,
    class_filter: tuple[str, ...],
    registry: YOLOBackendRegistry,
    mode: str,
) -> YOLORealModelValidationResult:
    started = time.monotonic()
    scenarios: list[YOLORealModelScenario] = []
    manifest = registry.manifest()
    preflight = inspect_yolo_model_resource(
        str(model_path),
        backend_id=backend_id,
        device=device,
        registry=registry,
    )
    scenarios.append(YOLORealModelScenario(
        "explicit_local_model_resource_preflight",
        bool(preflight.get("exists") and preflight.get("local_model_required") and preflight.get("auto_download") is False),
        detail=f"path_state={preflight.get('path_state')} backend_state={preflight.get('backend_state')}",
        metrics={"resolved_path": preflight.get("resolved_path"), "size_bytes": preflight.get("size_bytes")},
    ))
    image_exists = image_path.is_file()
    scenarios.append(YOLORealModelScenario(
        "explicit_local_image_required",
        image_exists,
        detail=str(image_path),
    ))

    backend_result: dict[str, Any] = {}
    recognition_result: dict[str, Any] = {}
    if image_exists and preflight.get("ready"):
        try:
            png_bytes, width, height, conversion = _load_image_as_png(image_path)
            frame = YOLOImageFrame(
                png_bytes=png_bytes,
                width=width,
                height=height,
                frame_id=f"{mode}:1",
                coordinate_space="screen",
                origin_x=0,
                origin_y=0,
                source_id=str(image_path),
                source_type="local_image",
                capture_backend="local_file",
                metadata={"conversion": conversion, "image_persisted": False},
            )
            request = YOLOBackendRequest(
                node_id="yolo_real_model_validation",
                backend_id=backend_id,
                model={"path": str(model_path), "backend_id": backend_id, "device": device},
                region={"x": 0, "y": 0, "width": width, "height": height, "coordinate_space": "screen"},
                capture_source={"source_type": "local_image", "path": str(image_path)},
                confidence_threshold=max(0.0, min(1.0, float(confidence))),
                iou_threshold=max(0.0, min(1.0, float(iou))),
                class_filter=tuple(class_filter),
                max_detections=max(1, int(max_detections)),
                selection_mode="best_confidence",
                coordinate_space="screen",
                params={"backend_timeout_ms": 15000},
            )
            result = registry.execute(backend_id, frame, request)
            backend_result = result.to_dict()
            recognition_result = build_yolo_recognition_result(request, result)
            scenarios.append(YOLORealModelScenario(
                "backend_execution",
                bool(result.ok),
                detail=result.detail,
                metrics={
                    "backend_id": result.backend_id,
                    "detections": len(result.detections),
                    "conversion": conversion,
                    "frame": f"{width}x{height}",
                },
            ))
            scenarios.append(YOLORealModelScenario(
                "recognition_result_projection",
                bool(
                    recognition_result.get("schema_version") == "recognition_result_v1"
                    and recognition_result.get("metadata", {}).get("read_only_result") is True
                ),
                metrics={
                    "matched": recognition_result.get("matched"),
                    "detection_count": recognition_result.get("metadata", {}).get("detection_count"),
                },
            ))
        except Exception as exc:
            scenarios.append(YOLORealModelScenario(
                "backend_execution",
                False,
                detail=f"{type(exc).__name__}: {exc}",
            ))
    else:
        scenarios.append(YOLORealModelScenario(
            "backend_execution",
            False,
            detail="preflight_not_ready",
        ))

    scenarios.append(YOLORealModelScenario(
        "security_and_lifecycle_boundaries",
        bool(
            manifest.get("default_on") is False
            and manifest.get("auto_download") is False
            and manifest.get("persistent_task") is False
            and manifest.get("real_input_enabled") is False
            and manifest.get("subblueprint_enabled") is False
        ),
        metrics={
            "default_on": manifest.get("default_on"),
            "auto_download": manifest.get("auto_download"),
            "persistent_task": manifest.get("persistent_task"),
        },
    ))
    errors = [item.name for item in scenarios if not item.ok]
    return YOLORealModelValidationResult(
        ok=not errors,
        mode=mode,
        scenarios=scenarios,
        backend_manifest=manifest,
        resource_preflight=preflight,
        backend_result=backend_result,
        recognition_result=recognition_result,
        elapsed_ms=int((time.monotonic() - started) * 1000.0),
        errors=errors,
    )


def run_yolo_real_model_validation_self_test() -> YOLORealModelValidationResult:
    with tempfile.TemporaryDirectory(prefix="automation_studio_yolo_real_model_") as tmp:
        root = Path(tmp)
        model_path = root / "self_test.pt"
        image_path = root / "self_test.png"
        model_path.write_bytes(b"deterministic-local-model-placeholder")
        image_path.write_bytes(_WHITE_PNG)
        return _execute_validation(
            model_path=model_path,
            image_path=image_path,
            backend_id="self_test",
            device="cpu",
            confidence=0.25,
            iou=0.45,
            max_detections=20,
            class_filter=(),
            registry=YOLOBackendRegistry([_SelfTestAdapter()]),
            mode="self_test",
        )


def run_yolo_real_model_validation(
    *,
    model_path: str,
    image_path: str,
    backend_id: str = "auto",
    device: str = "auto",
    confidence: float = 0.25,
    iou: float = 0.45,
    max_detections: int = 100,
    class_filter: tuple[str, ...] = (),
) -> YOLORealModelValidationResult:
    return _execute_validation(
        model_path=_resolve_path(model_path),
        image_path=_resolve_path(image_path),
        backend_id=str(backend_id or "auto"),
        device=str(device or "auto"),
        confidence=confidence,
        iou=iou,
        max_detections=max_detections,
        class_filter=tuple(class_filter),
        registry=YOLOBackendRegistry(),
        mode="real_model",
    )


def validate_yolo_real_model_validation(result: YOLORealModelValidationResult) -> list[str]:
    errors = list(result.errors)
    if result.contract != YOLO_REAL_MODEL_VALIDATION_CONTRACT:
        errors.append("contract_mismatch")
    return list(dict.fromkeys(errors))


def render_yolo_real_model_validation(result: YOLORealModelValidationResult) -> str:
    lines = [
        "Automation Studio YOLO Real-model End-to-end Validation",
        "=======================================================",
        f"Contract: {result.contract}",
        f"Mode: {result.mode}",
        f"OK: {result.ok}",
        f"Elapsed: {result.elapsed_ms}ms",
        "",
        "Resource preflight:",
        f"  path_state={result.resource_preflight.get('path_state')} resolved={result.resource_preflight.get('resolved_path') or '-'}",
        f"  backend_state={result.resource_preflight.get('backend_state')} backend={result.resource_preflight.get('backend_id')}",
        f"  device={result.resource_preflight.get('device')} auto_download={result.resource_preflight.get('auto_download')}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name}: {item.detail or '-'}")
    if result.backend_result:
        lines.extend([
            "",
            "Backend result:",
            f"  backend={result.backend_result.get('backend_id') or '-'} ok={result.backend_result.get('ok')}",
            f"  detections={len(result.backend_result.get('detections') or [])}",
            f"  detail={result.backend_result.get('detail') or '-'}",
        ])
    lines.extend([
        "",
        "Boundaries:",
        "  default_on=False / read_only=True / real_input=False / SubBlueprint=False",
        "  persistent_task=False / auto_download=False / image_persisted=False",
    ])
    return "\n".join(lines) + "\n"


def write_yolo_real_model_validation(
    result: YOLORealModelValidationResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / YOLO_REAL_MODEL_VALIDATION_JSON
    text_path = root / YOLO_REAL_MODEL_VALIDATION_TEXT
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    text_path.write_text(render_yolo_real_model_validation(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "YOLO_REAL_MODEL_VALIDATION_CONTRACT",
    "YOLO_REAL_MODEL_VALIDATION_REPORT",
    "YOLO_MODEL_RESOURCE_PREFLIGHT_SCHEMA",
    "YOLORealModelScenario",
    "YOLORealModelValidationResult",
    "inspect_yolo_model_resource",
    "run_yolo_real_model_validation_self_test",
    "run_yolo_real_model_validation",
    "validate_yolo_real_model_validation",
    "render_yolo_real_model_validation",
    "write_yolo_real_model_validation",
]
