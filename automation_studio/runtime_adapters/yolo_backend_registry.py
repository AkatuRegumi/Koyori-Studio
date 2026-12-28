from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from importlib import metadata as importlib_metadata
from pathlib import Path
from threading import Lock
from typing import Any, Protocol
import importlib.util
import tempfile
import time

from automation_studio.runtime_plan.capture_contract import FrameSnapshot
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
    snapshot: FrameSnapshot | None = field(default=None, repr=False, compare=False)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.snapshot is None and (not isinstance(self.png_bytes, (bytes, bytearray)) or not self.png_bytes):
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


class _OnnxYoloSession:
    """One local, immutable detector. Both SceneState and standalone nodes use this decoder."""

    def __init__(self, path: Path, provider: str, *, sha256: str = "", class_names=None) -> None:
        import ast
        import hashlib
        import onnxruntime as ort
        from onnxruntime.capi import onnxruntime_pybind11_state as errors

        if path.suffix.lower() != ".onnx":
            raise ValueError("ONNX_YOLO_LOCAL_ONNX_REQUIRED")
        # Bind the exact bytes loaded by ORT to the approved digest. Passing bytes
        # also prevents implicit loading of unapproved external weight files.
        payload = path.read_bytes()
        if sha256 and hashlib.sha256(payload).hexdigest() != sha256:
            raise ValueError("ONNX_YOLO_MODEL_HASH_MISMATCH")
        options = ort.SessionOptions()
        # DirectML forbids simultaneous Run calls on a shared observer session.
        dml = provider == "DmlExecutionProvider"
        self._run_lock = Lock() if dml else nullcontext()
        if dml:
            options.enable_mem_pattern = False
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        try:
            session = ort.InferenceSession(payload, sess_options=options, providers=[provider])
        except (errors.Fail, errors.InvalidArgument, errors.InvalidProtobuf, errors.InvalidGraph,
                errors.NotImplemented, errors.RuntimeException, errors.EPFail, errors.NoModel,
                errors.EngineError, errors.NoSuchFile, errors.NotFound, RuntimeError) as exc:
            raise ValueError(f"ONNX_YOLO_LOAD_FAILED:{exc}") from exc
        session.disable_fallback()
        self.providers = session.get_providers()
        if self.providers[:1] != [provider]:
            raise ValueError(f"ONNX_YOLO_PROVIDER_NOT_ACTIVE:{provider}")
        inputs, outputs = session.get_inputs(), session.get_outputs()
        if len(inputs) != 1 or len(outputs) != 1:
            raise ValueError("ONNX_YOLO_SINGLE_DETECTOR_REQUIRED")
        image, output = inputs[0], outputs[0]
        shape = image.shape
        if (image.type not in {"tensor(float)", "tensor(float16)"} or len(shape) != 4
                or shape[:2] != [1, 3] or not all(isinstance(d, int) and 0 < d <= 4096 for d in shape[2:])):
            raise ValueError(f"ONNX_YOLO_INPUT_SHAPE_INVALID:{image.type}:{shape}")
        self.height, self.width = shape[2:]
        self.dtype = "float16" if image.type == "tensor(float16)" else "float32"
        self.input_name = image.name
        metadata = session.get_modelmeta().custom_metadata_map
        if metadata.get("task", "detect") != "detect":
            raise ValueError("ONNX_YOLO_DETECTION_MODEL_REQUIRED")
        if not class_names:
            # Exporters use both JSON arrays and Python integer-key dictionaries.
            try:
                class_names = ast.literal_eval(metadata.get("names", "[]"))
            except (ValueError, SyntaxError) as exc:
                raise ValueError("ONNX_YOLO_NAMES_INVALID") from exc
        self.names = OnnxRuntimeYOLOAdapter.class_names(class_names)
        if output.type not in {"tensor(float)", "tensor(float16)"}:
            raise ValueError(f"ONNX_YOLO_OUTPUT_TYPE_INVALID:{output.type}")
        self._layout(output.shape)
        self.path = str(path)
        self.session = session
        self.request_count = 0
        self.hash_verified = bool(sha256)

    def _layout(self, shape):
        # Raw xywh + class probabilities, with optional objectness (YOLOv5).
        features = 4 + len(self.names)
        axes = [i for i in (1, 2) if shape[i] in (features, features + 1)] if len(shape) == 3 else []
        if len(axes) != 1 or shape[0] != 1 or 0 in shape:
            raise ValueError(f"ONNX_YOLO_OUTPUT_SHAPE_INVALID:{shape}")
        return axes[0], shape[axes[0]] == features + 1

    def detect_rgb(self, payload, *, width, height, frame_id, pixel_format="rgb24", **params):
        import numpy as np

        if (pixel_format.lower() not in {"rgb", "rgb8", "rgb24"} or width <= 0 or height <= 0
                or len(payload) != width * height * 3):
            raise ValueError("ONNX_YOLO_RGB_FRAME_INVALID")
        rgb = np.frombuffer(payload, dtype=np.uint8).reshape(height, width, 3)
        return self.infer(rgb, frame_id=frame_id, **params)

    def infer(self, pixels, *, frame_id, confidence_threshold, iou_threshold, class_filter, max_detections, bgr=False):
        import cv2
        import numpy as np

        if self.session is None:
            raise RuntimeError("ONNX_YOLO_SESSION_CLOSED")
        if not (0 <= confidence_threshold <= 1 and 0 <= iou_threshold <= 1 and max_detections > 0):
            raise ValueError("ONNX_YOLO_DETECTION_LIMITS_INVALID")
        start = time.perf_counter()
        height, width = pixels.shape[:2]
        gain = min(self.width / width, self.height / height)
        w, h = max(1, round(width * gain)), max(1, round(height * gain))
        left, top = (self.width - w) // 2, (self.height - h) // 2
        padded = np.full((self.height, self.width, 3), 114, dtype=np.uint8)
        cv2.resize(pixels, (w, h), dst=padded[top:top + h, left:left + w])
        rgb = padded[:, :, ::-1] if bgr else padded
        tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], dtype=self.dtype)
        tensor /= 255
        ready = time.perf_counter()
        with self._run_lock:
            output, = self.session.run(None, {self.input_name: tensor})
        predicted = time.perf_counter()
        self.request_count += 1
        axis, objectness = self._layout(output.shape)
        rows = (output[0].T if axis == 1 else output[0]).astype(np.float32, copy=False)
        if not np.isfinite(rows).all() or (rows[:, 4:] < 0).any() or (rows[:, 4:] > 1).any():
            raise ValueError("ONNX_YOLO_INVALID_PREDICTIONS")
        classes = rows[:, 5 if objectness else 4:]
        ids = classes.argmax(axis=1)
        scores = classes[np.arange(len(ids)), ids]
        if objectness:
            scores *= rows[:, 4]
        keep = scores >= confidence_threshold
        if class_filter:
            allowed = {str(item) for item in class_filter}
            keep &= np.isin(ids, [i for i, name in enumerate(self.names) if str(i) in allowed or name in allowed])
        cx, cy, bw, bh = rows[keep, :4].T
        scores, ids = scores[keep], ids[keep]
        # Invert the actual rounded resize, leaving ROI origin projection to yolo_runtime.
        xs = np.clip((np.stack((cx - bw / 2, cx + bw / 2)) - left) * (width / w), 0, width)
        ys = np.clip((np.stack((cy - bh / 2, cy + bh / 2)) - top) * (height / h), 0, height)
        x1, x2 = np.rint(xs).astype(np.int32)
        y1, y2 = np.rint(ys).astype(np.int32)
        valid = (x2 > x1) & (y2 > y1)
        boxes = np.stack((x1, y1, x2 - x1, y2 - y1), axis=1)[valid].tolist()
        scores, ids = scores[valid].tolist(), ids[valid].tolist()
        picks = cv2.dnn.NMSBoxesBatched(boxes, scores, ids, 0.0, float(iou_threshold))
        detections = []
        for index in picks[:max_detections]:
            i = int(index)
            x, y, bw, bh = boxes[i]
            detections.append({
                "index": i, "label": self.names[ids[i]], "class_id": ids[i], "confidence": scores[i],
                "box": {"x": x, "y": y, "width": bw, "height": bh}, "coordinate_space": "region",
            })
        done = time.perf_counter()
        return YOLOBackendResult(
            ok=True, backend_id="onnx_yolo", model_id=self.path, detections=detections,
            detail=f"detections={len(detections)}", raw={
                "frame_id": frame_id, "provider": self.providers[0], "image_persisted": False,
                "elapsed_ms": (done - start) * 1000, "worker_metadata": {
                    "detection_count": len(detections), "model_predict_ms": (predicted - ready) * 1000,
                    "postprocess_ms": (done - predicted) * 1000, "worker_request_total_ms": (done - start) * 1000,
                },
            },
        )

    def close(self) -> None:
        self.session = None

    def summary(self):
        return {"backend_id": "onnx_yolo", "providers": self.providers, "process_start_count": 0,
                "model_load_count": 1, "request_count": self.request_count, "in_process": True,
                "model_hash_verified": self.hash_verified, "cleanup_confirmed": self.session is None}


class OnnxRuntimeYOLOAdapter:
    backend_id = "onnx_yolo"
    label = "ONNX Runtime YOLO"
    providers = {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider", "dml": "DmlExecutionProvider"}

    def __init__(self, *, model_cache_limit: int = 2) -> None:
        self.model_cache_limit = max(1, int(model_cache_limit))
        self._models: OrderedDict[tuple, _OnnxYoloSession] = OrderedDict()
        self._model_load_count = 0

    def probe(self) -> YOLOBackendStatus:
        try:
            import onnxruntime as ort
        except ImportError as exc:
            return YOLOBackendStatus(self.backend_id, self.label, False, str(exc), devices=(),
                                     error_code=YOLO_ERROR_UNAVAILABLE)
        available = ort.get_available_providers()
        devices = tuple(k for k, ep in self.providers.items() if ep in available)
        return YOLOBackendStatus(
            self.backend_id, self.label, bool(devices), "Local .onnx detection; auto selects CPU",
            version=ort.__version__, devices=devices,
            capabilities=("detect", "local_model_only", "lazy_model_cache", "in_memory_rgb"),
        )

    @staticmethod
    def class_names(names) -> tuple[str, ...]:
        if isinstance(names, dict):
            by_id = {str(key): value for key, value in names.items()}
            names = [by_id.get(str(i)) for i in range(len(names))]
        if not isinstance(names, (list, tuple)) or not names or not all(isinstance(n, str) and n for n in names):
            raise ValueError("ONNX_YOLO_CLASS_NAMES_REQUIRED")
        return tuple(names)

    @classmethod
    def open_session(cls, path: Path, *, device: str, sha256: str, class_names) -> _OnnxYoloSession:
        import onnxruntime as ort
        from automation_studio.device_health_admission import require_device_health_admission

        provider = cls.providers.get(device)
        if provider not in ort.get_available_providers():
            raise ValueError(f"ONNX_YOLO_DEVICE_UNAVAILABLE:{device}")
        require_device_health_admission(workload="model_materialization", device=device)
        return _OnnxYoloSession(path, provider, sha256=sha256, class_names=class_names)

    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        import cv2
        import numpy as np

        path = Path(request.model["path"]).expanduser().resolve()
        device = str(request.model.get("device", "auto")).strip().lower()
        if device == "auto":
            device = "cpu"
        sha256 = str(request.model.get("sha256", "")).removeprefix("sha256:")
        names = request.model.get("class_names") or request.model.get("labels")
        try:
            stat = path.stat()
            key = (path, stat.st_mtime_ns, stat.st_size, device, sha256, str(names))
            hit = key in self._models
            if not hit:
                session = self.open_session(path, device=device, sha256=sha256, class_names=names)
                self._models[key] = session
                self._model_load_count += 1
                if len(self._models) > self.model_cache_limit:
                    self._models.popitem(last=False)[1].close()
            self._models.move_to_end(key)
            if frame.snapshot is not None:
                from automation_studio.runtime_plan.headless_template_probe import _frame_to_bgr
                bgr, error = _frame_to_bgr(frame.snapshot, np, cv2)
                if error:
                    raise ValueError(error)
            else:
                bgr = cv2.imdecode(np.frombuffer(frame.png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if bgr is None or bgr.shape[:2] != (frame.height, frame.width):
                raise ValueError("ONNX_YOLO_FRAME_SIZE_MISMATCH")
            result = self._models[key].infer(
                bgr, bgr=True, frame_id=frame.frame_id,
                confidence_threshold=request.confidence_threshold, iou_threshold=request.iou_threshold,
                max_detections=request.max_detections, class_filter=request.class_filter,
            )
        except (OSError, ValueError, cv2.error) as exc:
            return YOLOBackendResult(ok=False, backend_id=self.backend_id, model_id=str(path),
                                     detail=str(exc), raw={"error_code": YOLO_ERROR_EXECUTION})
        result.raw.update(model_cache_hit=hit, model_load_count=self._model_load_count,
                          cache_size=len(self._models), auto_download=False)
        return result


class YOLOBackendRegistry:
    def __init__(self, adapters: list[YOLOBackendAdapter] | None = None) -> None:
        self._adapters: dict[str, YOLOBackendAdapter] = {}
        for adapter in adapters or [OnnxRuntimeYOLOAdapter(), UltralyticsYOLOAdapter()]:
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

    def resolve(self, backend_id: str, *, model_path: str = "") -> tuple[YOLOBackendAdapter | None, YOLOBackendStatus]:
        requested = str(backend_id or "auto").strip().lower()
        if requested in {"", "host", "auto"} and Path(model_path).suffix.lower() == ".onnx":
            requested = "onnx_yolo"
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
        if not model_path or model_path.startswith(("\\\\", "//")) or "://" in model_path:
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
        adapter, status = self.resolve(backend_id, model_path=model_path)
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
            "auto_backend_by_suffix": {".onnx": "onnx_yolo"},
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
    "OnnxRuntimeYOLOAdapter",
    "YOLOBackendRegistry",
]
