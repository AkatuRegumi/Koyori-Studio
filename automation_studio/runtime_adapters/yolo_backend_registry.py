from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any, Protocol
import importlib.util
import tempfile
import time

from automation_studio.runtime_plan.yolo_runtime import YOLOBackendRequest, YOLOBackendResult

YOLO_HOST_BACKEND_ADAPTER_CONTRACT = "yolo_host_backend_adapter_v0_1"
YOLO_BACKEND_REGISTRY_SCHEMA = "yolo_backend_registry_v0_1"
YOLO_IMAGE_FRAME_SCHEMA = "yolo_image_frame_v0_1"
YOLO_BACKEND_STATUS_SCHEMA = "yolo_backend_status_v0_1"

YOLO_ERROR_UNAVAILABLE = "backend_unavailable"
YOLO_ERROR_INVALID_FRAME = "invalid_frame"
YOLO_ERROR_MODEL_REQUIRED = "model_required"
YOLO_ERROR_MODEL_NOT_FOUND = "model_not_found"
YOLO_ERROR_EXECUTION = "backend_execution_failed"
YOLO_ERROR_PARSE = "backend_result_parse_failed"


def _json_safe_bounded(value: Any, *, depth: int = 0) -> Any:
    if depth >= 5:
        return repr(value)[:256]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value if not isinstance(value, str) else value[:4096]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 128:
                result["__truncated__"] = True
                break
            result[str(key)[:128]] = _json_safe_bounded(item, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        result = [_json_safe_bounded(item, depth=depth + 1) for item in items[:256]]
        if len(items) > 256:
            result.append("<truncated>")
        return result
    if hasattr(value, "tolist"):
        try:
            return _json_safe_bounded(value.tolist(), depth=depth + 1)
        except Exception:
            pass
    return repr(value)[:512]


@dataclass(frozen=True)
class YOLOImageFrame:
    png_bytes: bytes
    width: int
    height: int
    frame_id: str = ""
    coordinate_space: str = "screen"
    origin_x: int = 0
    origin_y: int = 0
    source_id: str = ""
    source_type: str = ""
    capture_backend: str = ""
    captured_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = YOLO_IMAGE_FRAME_SCHEMA

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not isinstance(self.png_bytes, (bytes, bytearray)) or not self.png_bytes:
            errors.append("png_bytes is empty")
        if int(self.width or 0) <= 0 or int(self.height or 0) <= 0:
            errors.append("frame dimensions must be positive")
        return errors

    def manifest(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "width": int(self.width),
            "height": int(self.height),
            "frame_id": str(self.frame_id),
            "coordinate_space": str(self.coordinate_space),
            "origin_x": int(self.origin_x),
            "origin_y": int(self.origin_y),
            "source_id": str(self.source_id),
            "source_type": str(self.source_type),
            "capture_backend": str(self.capture_backend),
            "captured_at": str(self.captured_at),
            "png_size": len(self.png_bytes),
            "metadata": _json_safe_bounded(self.metadata),
        }


@dataclass(frozen=True)
class YOLOBackendStatus:
    backend_id: str
    label: str
    available: bool
    detail: str = ""
    version: str = ""
    capabilities: tuple[str, ...] = ()
    devices: tuple[str, ...] = ("auto", "cpu", "cuda")
    error_code: str = ""
    schema_version: str = YOLO_BACKEND_STATUS_SCHEMA
    contract: str = YOLO_HOST_BACKEND_ADAPTER_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["capabilities"] = list(self.capabilities)
        data["devices"] = list(self.devices)
        return data


class YOLOBackendAdapter(Protocol):
    backend_id: str
    label: str

    def probe(self) -> YOLOBackendStatus:
        ...

    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        ...


class UltralyticsYOLOAdapter:
    backend_id = "ultralytics"
    label = "Ultralytics YOLO"

    def __init__(self, *, model_cache_limit: int = 2) -> None:
        self.model_cache_limit = max(1, int(model_cache_limit or 2))
        self._models: OrderedDict[tuple[str, str], Any] = OrderedDict()
        self._model_load_count = 0
        self._detect_count = 0

    @observe_background_work('runtime_adapters.yolo_backend_registry.UltralyticsYOLOAdapter.probe', counter='probe_calls')
    def probe(self) -> YOLOBackendStatus:
        spec = importlib.util.find_spec("ultralytics")
        if spec is None:
            return YOLOBackendStatus(
                self.backend_id,
                self.label,
                False,
                "optional dependency 'ultralytics' is not installed",
                error_code=YOLO_ERROR_UNAVAILABLE,
            )
        try:
            version = importlib_metadata.version("ultralytics")
        except Exception:
            version = ""
        return YOLOBackendStatus(
            self.backend_id,
            self.label,
            True,
            "ready; models load lazily from explicit local files only",
            version=version,
            capabilities=("detect", "local_model_only", "lazy_model_cache", "bounded_png_frame"),
        )

    def _load_model(self, model_path: Path, device: str) -> tuple[Any, bool]:
        key = (str(model_path.resolve()), str(device or "auto"))
        cached = self._models.get(key)
        if cached is not None:
            self._models.move_to_end(key)
            return cached, True
        from automation_studio.device_health_admission import require_device_health_admission
        require_device_health_admission(workload="model_materialization", device=device)
        from ultralytics import YOLO  # type: ignore

        model = YOLO(str(model_path), task="detect")
        self._models[key] = model
        self._models.move_to_end(key)
        self._model_load_count += 1
        while len(self._models) > self.model_cache_limit:
            self._models.popitem(last=False)
        return model, False

    @staticmethod
    def _tolist(value: Any) -> list[Any]:
        try:
            value = value.detach()
        except Exception:
            pass
        try:
            value = value.cpu()
        except Exception:
            pass
        try:
            return list(value.tolist())
        except Exception:
            return []

    @staticmethod
    def _names(result: Any) -> dict[int, str]:
        names = getattr(result, "names", {})
        if isinstance(names, dict):
            return {int(key): str(value) for key, value in names.items()}
        if isinstance(names, (list, tuple)):
            return {index: str(value) for index, value in enumerate(names)}
        return {}

    @observe_background_work('runtime_adapters.yolo_backend_registry.UltralyticsYOLOAdapter.detect', counter='yolo_calls')
    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        model_path_text = str(request.model.get("path", "") or "").strip()
        model_path = Path(model_path_text).expanduser()
        if not model_path_text:
            return YOLOBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{YOLO_ERROR_MODEL_REQUIRED}: explicit local model path is required",
                raw={"error_code": YOLO_ERROR_MODEL_REQUIRED, "frame": frame.manifest()},
            )
        if not model_path.is_file():
            return YOLOBackendResult(
                ok=False,
                backend_id=self.backend_id,
                model_id=model_path_text,
                detail=f"{YOLO_ERROR_MODEL_NOT_FOUND}: {model_path_text}",
                raw={"error_code": YOLO_ERROR_MODEL_NOT_FOUND, "model_path": model_path_text, "auto_download": False},
            )

        temp_path = ""
        started = time.perf_counter()
        try:
            device = str(request.model.get("device", "auto") or "auto")
            model, cache_hit = self._load_model(model_path, device)
            self._detect_count += 1
            with tempfile.NamedTemporaryFile(prefix="automation_studio_yolo_", suffix=".png", delete=False) as handle:
                handle.write(bytes(frame.png_bytes))
                temp_path = handle.name

            numeric_classes: list[int] = []
            for item in request.class_filter:
                try:
                    numeric_classes.append(int(item))
                except (TypeError, ValueError):
                    continue
            kwargs: dict[str, Any] = {
                "source": temp_path,
                "conf": float(request.confidence_threshold),
                "iou": float(request.iou_threshold),
                "max_det": int(request.max_detections),
                "verbose": False,
            }
            if numeric_classes:
                kwargs["classes"] = sorted(set(numeric_classes))
            if device and device != "auto":
                kwargs["device"] = device
            results = model.predict(**kwargs)
            first = results[0] if results else None
            boxes_obj = getattr(first, "boxes", None) if first is not None else None
            xyxy = self._tolist(getattr(boxes_obj, "xyxy", [])) if boxes_obj is not None else []
            confs = self._tolist(getattr(boxes_obj, "conf", [])) if boxes_obj is not None else []
            classes = self._tolist(getattr(boxes_obj, "cls", [])) if boxes_obj is not None else []
            names = self._names(first)
            detections: list[dict[str, Any]] = []
            for index, coords in enumerate(xyxy[: int(request.max_detections)]):
                if not isinstance(coords, (list, tuple)) or len(coords) < 4:
                    continue
                left, top, right, bottom = (float(coords[0]), float(coords[1]), float(coords[2]), float(coords[3]))
                width = max(0, int(round(right - left)))
                height = max(0, int(round(bottom - top)))
                if width <= 0 or height <= 0:
                    continue
                class_id = int(round(float(classes[index]))) if index < len(classes) else -1
                confidence = float(confs[index]) if index < len(confs) else 0.0
                detections.append({
                    "index": index,
                    "label": names.get(class_id, str(class_id) if class_id >= 0 else ""),
                    "class_id": class_id,
                    "confidence": confidence,
                    "box": {
                        "x": int(round(left)),
                        "y": int(round(top)),
                        "width": width,
                        "height": height,
                    },
                    "coordinate_space": "region",
                })
            elapsed_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
            timeout_ms = int(request.params.get("backend_timeout_ms", 0) or 0)
            return YOLOBackendResult(
                ok=True,
                detections=detections,
                backend_id=self.backend_id,
                model_id=str(model_path.resolve()),
                detail=f"detections={len(detections)} elapsed_ms={elapsed_ms:.2f}",
                raw={
                    "error_code": "",
                    "adapter_contract": YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
                    "frame": frame.manifest(),
                    "model_path": str(model_path.resolve()),
                    "model_cache_hit": bool(cache_hit),
                    "model_cache_entries": len(self._models),
                    "model_load_count": self._model_load_count,
                    "detect_count": self._detect_count,
                    "elapsed_ms": round(elapsed_ms, 3),
                    "timeout_requested_ms": timeout_ms,
                    "hard_timeout_enforced": False,
                    "timeout_budget_exceeded": bool(timeout_ms > 0 and elapsed_ms > timeout_ms),
                    "temporary_input_file": True,
                    "temporary_input_retained": False,
                    "auto_download": False,
                    "persistent_task": False,
                },
            )
        except Exception as exc:
            from automation_studio.device_health_admission import DeviceHealthAdmissionError
            if isinstance(exc, DeviceHealthAdmissionError):
                return YOLOBackendResult(ok=False, backend_id=self.backend_id, model_id=model_path_text,
                    detail=str(exc), raw={"error_code": exc.code, "health_admission": exc.decision})
            return YOLOBackendResult(
                ok=False,
                detections=[],
                backend_id=self.backend_id,
                model_id=model_path_text,
                detail=f"{YOLO_ERROR_EXECUTION}: {type(exc).__name__}: {exc}",
                raw={
                    "error_code": YOLO_ERROR_EXECUTION,
                    "exception": type(exc).__name__,
                    "frame": frame.manifest(),
                    "temporary_input_retained": False,
                    "auto_download": False,
                    "persistent_task": False,
                },
            )
        finally:
            if temp_path:
                try:
                    Path(temp_path).unlink(missing_ok=True)
                except OSError:
                    pass


class YOLOBackendRegistry:
    def __init__(self, adapters: list[YOLOBackendAdapter] | None = None) -> None:
        self._adapters: dict[str, YOLOBackendAdapter] = {}
        for adapter in adapters or [UltralyticsYOLOAdapter()]:
            self.register(adapter)

    def register(self, adapter: YOLOBackendAdapter) -> None:
        backend_id = str(getattr(adapter, "backend_id", "") or "").strip().lower()
        if not backend_id:
            raise ValueError("YOLO adapter backend_id is required")
        self._adapters[backend_id] = adapter

    def backend_ids(self) -> list[str]:
        return sorted(self._adapters)

    def statuses(self) -> list[YOLOBackendStatus]:
        return [self._adapters[backend_id].probe() for backend_id in self.backend_ids()]

    def resolve(self, backend_id: str) -> tuple[YOLOBackendAdapter | None, YOLOBackendStatus]:
        requested = str(backend_id or "auto").strip().lower()
        if requested in {"", "host", "auto"}:
            for preferred in ("ultralytics",):
                adapter = self._adapters.get(preferred)
                if adapter is None:
                    continue
                status = adapter.probe()
                if status.available:
                    return adapter, status
            statuses = self.statuses()
            detail = "; ".join(f"{item.backend_id}: {item.detail}" for item in statuses) or "no YOLO adapters registered"
            return None, YOLOBackendStatus("auto", "Auto YOLO", False, detail, error_code=YOLO_ERROR_UNAVAILABLE)
        adapter = self._adapters.get(requested)
        if adapter is None:
            return None, YOLOBackendStatus(requested, requested, False, f"未注册 YOLO backend：{requested}", error_code=YOLO_ERROR_UNAVAILABLE)
        return adapter, adapter.probe()

    def execute(self, backend_id: str, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        frame_errors = frame.validate()
        requested = str(backend_id or "auto").strip().lower() or "auto"
        if frame_errors:
            return YOLOBackendResult(
                ok=False,
                backend_id=requested,
                detail=f"{YOLO_ERROR_INVALID_FRAME}: {'; '.join(frame_errors)}",
                raw={"error_code": YOLO_ERROR_INVALID_FRAME, "frame": frame.manifest(), "registry_contract": YOLO_HOST_BACKEND_ADAPTER_CONTRACT},
            )
        model_path = str(request.model.get("path", "") or "").strip()
        if not model_path:
            return YOLOBackendResult(
                ok=False,
                backend_id=requested,
                detail=f"{YOLO_ERROR_MODEL_REQUIRED}: explicit local model path is required",
                raw={"error_code": YOLO_ERROR_MODEL_REQUIRED, "registry_contract": YOLO_HOST_BACKEND_ADAPTER_CONTRACT},
            )
        if not Path(model_path).expanduser().is_file():
            return YOLOBackendResult(
                ok=False,
                backend_id=requested,
                model_id=model_path,
                detail=f"{YOLO_ERROR_MODEL_NOT_FOUND}: {model_path}",
                raw={"error_code": YOLO_ERROR_MODEL_NOT_FOUND, "model_path": model_path, "auto_download": False, "registry_contract": YOLO_HOST_BACKEND_ADAPTER_CONTRACT},
            )
        adapter, status = self.resolve(backend_id)
        if adapter is None or not status.available:
            return YOLOBackendResult(
                ok=False,
                backend_id=status.backend_id,
                model_id=model_path,
                detail=f"{YOLO_ERROR_UNAVAILABLE}: {status.detail}",
                raw={"error_code": YOLO_ERROR_UNAVAILABLE, "backend_status": status.to_dict(), "registry": self.manifest()},
            )
        try:
            result = adapter.detect(frame, request)
        except Exception as exc:
            result = YOLOBackendResult(
                ok=False,
                backend_id=status.backend_id,
                model_id=model_path,
                detail=f"{YOLO_ERROR_EXECUTION}: {type(exc).__name__}: {exc}",
                raw={"error_code": YOLO_ERROR_EXECUTION, "exception": type(exc).__name__},
            )
        result.backend_id = str(result.backend_id or status.backend_id)
        result.model_id = str(result.model_id or model_path)
        result.detections = [dict(item) for item in list(result.detections or [])[: max(1, int(request.max_detections))] if isinstance(item, dict)]
        result.raw = _json_safe_bounded(dict(result.raw or {}))
        result.raw.setdefault("backend_status", status.to_dict())
        result.raw.setdefault("registry_contract", YOLO_HOST_BACKEND_ADAPTER_CONTRACT)
        result.raw.setdefault("image_persisted", False)
        result.raw.setdefault("blueprint_contains_image", False)
        result.raw.setdefault("runtime_plan_contains_image", False)
        result.raw.setdefault("model_object_serialized", False)
        return result

    def manifest(self) -> dict[str, Any]:
        statuses = self.statuses()
        available = [item for item in statuses if item.available]
        return {
            "schema_version": YOLO_BACKEND_REGISTRY_SCHEMA,
            "contract": YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
            "backends": [item.to_dict() for item in statuses],
            "available_backends": [item.backend_id for item in available],
            "default_resolution_order": ["ultralytics"],
            "default_on": False,
            "real_input_enabled": False,
            "watcher_enabled": False,
            "subblueprint_enabled": False,
            "persistent_task": False,
            "local_model_required": True,
            "auto_download": False,
            "model_cache_scope": "ui_session_bounded_lru",
            "model_cache_limit_default": 2,
            "hard_timeout_enforced": False,
        }


__all__ = [
    "YOLO_HOST_BACKEND_ADAPTER_CONTRACT",
    "YOLO_BACKEND_REGISTRY_SCHEMA",
    "YOLO_IMAGE_FRAME_SCHEMA",
    "YOLO_BACKEND_STATUS_SCHEMA",
    "YOLO_ERROR_UNAVAILABLE",
    "YOLO_ERROR_INVALID_FRAME",
    "YOLO_ERROR_MODEL_REQUIRED",
    "YOLO_ERROR_MODEL_NOT_FOUND",
    "YOLO_ERROR_EXECUTION",
    "YOLO_ERROR_PARSE",
    "YOLOImageFrame",
    "YOLOBackendStatus",
    "YOLOBackendAdapter",
    "UltralyticsYOLOAdapter",
    "YOLOBackendRegistry",
]
