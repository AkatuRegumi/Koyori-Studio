from __future__ import annotations

import hashlib
import json
import os
from multiprocessing import shared_memory
from pathlib import Path
import platform
import struct
import sys
import time
import traceback
from typing import Any

INIT_SCHEMA = "ultralytics_yolo_persistent_init_v0_1"
INFER_SCHEMA = "ultralytics_yolo_persistent_infer_v0_1"
SHUTDOWN_SCHEMA = "ultralytics_yolo_persistent_shutdown_v0_1"
READY_SCHEMA = "ultralytics_yolo_persistent_ready_v0_1"
RESULT_SCHEMA = "ultralytics_yolo_persistent_result_v0_1"
READY_MARKER = "AUTOMATION_STUDIO_PERSISTENT_YOLO_READY_JSON="
RESULT_MARKER = "AUTOMATION_STUDIO_PERSISTENT_YOLO_RESULT_JSON="
RGB_TEMPFILE_TRANSPORT = "rgb_tempfile_v0_1"
RGB_SHARED_MEMORY_TRANSPORT = "rgb_shared_memory_v0_1"


class _WindowsSharedFrame:
    """Open the host's existing mapping with only the reader's required access."""

    def __init__(self, name: str) -> None:
        import _winapi
        import ctypes

        # Python 3.11 SharedMemory attaches by reopening via mmap after this
        # read-only lookup. The training interpreter can read the existing
        # view, but that second open of the map fails with WinError 5.
        handle = _winapi.OpenFileMapping(_winapi.FILE_MAP_READ, False, name)
        try:
            address = _winapi.MapViewOfFile(handle, _winapi.FILE_MAP_READ, 0, 0, 0)
        finally:
            _winapi.CloseHandle(handle)
        try:
            self.size = _winapi.VirtualQuerySize(address)
            self.buf = memoryview((ctypes.c_ubyte * self.size).from_address(address)).toreadonly()
        except Exception:
            _winapi.UnmapViewOfFile(address)
            raise
        self.address = address

    def close(self) -> None:
        import _winapi

        self.buf.release()
        _winapi.UnmapViewOfFile(self.address)


def _phase(name: str, **facts: Any) -> None:
    sys.stderr.write("[PERSISTENT_YOLO_PHASE] " + json.dumps({"phase": name, **facts}, ensure_ascii=False, sort_keys=True) + "\n")
    sys.stderr.flush()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def _emit(marker: str, payload: dict[str, Any]) -> None:
    sys.stdout.write(marker + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _read_json_line() -> dict[str, Any] | None:
    line = sys.stdin.readline()
    if line == "":
        return None
    payload = json.loads(line)
    if not isinstance(payload, dict):
        raise ValueError("PERSISTENT_YOLO_REQUEST_MUST_BE_OBJECT")
    return payload


def main() -> int:
    try:
        _phase("init_wait")
        init = _read_json_line()
        if init is None or init.get("schema") != INIT_SCHEMA:
            raise ValueError("PERSISTENT_YOLO_INIT_SCHEMA_INVALID")

        machine = platform.machine()
        pointer_bits = struct.calcsize("P") * 8
        if os.name == "nt" and not str(machine).strip():
            raise RuntimeError("PERSISTENT_YOLO_WINDOWS_MACHINE_UNRESOLVED")

        from ultralytics import YOLO, __version__ as ultralytics_version
        import numpy as np
        import torch

        model_path = Path(str(init.get("model_path", ""))).expanduser().resolve(strict=False)
        if not model_path.is_file():
            raise RuntimeError(f"PERSISTENT_YOLO_MODEL_NOT_FOUND:{model_path}")
        expected_sha = str(init.get("model_sha256", "") or "").strip().lower()
        actual_sha = _sha256_file(model_path)
        if expected_sha and expected_sha != actual_sha:
            raise RuntimeError(f"PERSISTENT_YOLO_MODEL_HASH_MISMATCH:{expected_sha}:{actual_sha}")
        device = str(init.get("device", "auto") or "auto")
        if device not in {"auto", "cpu", "mps"} and not torch.cuda.is_available():
            raise RuntimeError("PERSISTENT_YOLO_CUDA_REQUIRED_BUT_UNAVAILABLE")

        _phase("model_construct_started", model_path=str(model_path))
        model = YOLO(str(model_path), task="detect")
        _phase("model_construct_completed")
        _emit(
            READY_MARKER,
            {
                "schema": READY_SCHEMA,
                "ok": True,
                "metadata": {
                    "model_sha256": actual_sha,
                    "device": device,
                    "platform_machine": str(machine),
                    "pointer_bits": int(pointer_bits),
                    "ultralytics_version": str(ultralytics_version),
                    "torch_version": str(torch.__version__),
                    "torch_cuda_runtime": str(getattr(getattr(torch, "version", None), "cuda", "") or ""),
                    "cuda_available": bool(torch.cuda.is_available()),
                    "cuda_device_count": int(torch.cuda.device_count()) if torch.cuda.is_available() else 0,
                    "model_load_count": 1,
                    "auto_download": False,
                },
            },
        )

        infer_count = 0
        # One worker belongs to one persistent model session, so at most one
        # host-owned shared-memory segment should remain attached at a time.
        # A host resize/reallocation uses a new segment name; close the old
        # worker-side mapping before attaching the replacement so resolution
        # changes cannot accumulate stale handles for the life of the model.
        shared_segment_name = ""
        shared_segment: _WindowsSharedFrame | shared_memory.SharedMemory | None = None

        def close_shared_segment() -> None:
            nonlocal shared_segment_name, shared_segment
            segment = shared_segment
            shared_segment_name = ""
            shared_segment = None
            if segment is not None:
                try:
                    segment.close()
                except Exception:
                    pass
        while True:
            request = _read_json_line()
            if request is None:
                _phase("stdin_closed", infer_count=infer_count)
                close_shared_segment()
                return 0
            schema = str(request.get("schema", "") or "")
            request_id = str(request.get("request_id", "") or "")
            if schema == SHUTDOWN_SCHEMA:
                close_shared_segment()
                _emit(
                    RESULT_MARKER,
                    {
                        "schema": RESULT_SCHEMA,
                        "ok": True,
                        "request_id": request_id,
                        "terminal": True,
                        "reason": "shutdown_acknowledged",
                        "metadata": {"infer_count": infer_count, "model_load_count": 1},
                    },
                )
                return 0
            if schema != INFER_SCHEMA:
                raise ValueError(f"PERSISTENT_YOLO_INFER_SCHEMA_INVALID:{schema}")

            request_started = time.perf_counter()
            width = int(request.get("width", 0) or 0)
            height = int(request.get("height", 0) or 0)
            pixel_format = str(request.get("pixel_format", "rgb24") or "rgb24").lower()
            if width <= 0 or height <= 0:
                raise RuntimeError("PERSISTENT_YOLO_FRAME_DIMENSIONS_INVALID")
            if pixel_format not in {"rgb", "rgb8", "rgb24"}:
                raise RuntimeError(f"PERSISTENT_YOLO_PIXEL_FORMAT_UNSUPPORTED:{pixel_format}")
            expected_size = width * height * 3
            transport_kind = str(request.get("transport_kind", RGB_TEMPFILE_TRANSPORT) or RGB_TEMPFILE_TRANSPORT).lower()
            file_read_ms = 0.0
            shared_memory_access_ms = 0.0
            if transport_kind == RGB_TEMPFILE_TRANSPORT:
                image_path = Path(str(request.get("image_path", ""))).expanduser().resolve(strict=False)
                if not image_path.is_file():
                    raise RuntimeError(f"PERSISTENT_YOLO_IMAGE_NOT_FOUND:{image_path}")
                file_read_started = time.perf_counter()
                raw = image_path.read_bytes()
                file_read_ms = (time.perf_counter() - file_read_started) * 1000.0
                if len(raw) < expected_size:
                    raise RuntimeError(f"PERSISTENT_YOLO_FRAME_PAYLOAD_TOO_SMALL:{len(raw)}:{expected_size}")
                image_rgb = np.frombuffer(raw, dtype=np.uint8, count=expected_size).reshape((height, width, 3))
            elif transport_kind == RGB_SHARED_MEMORY_TRANSPORT:
                access_started = time.perf_counter()
                segment_name = str(request.get("shared_memory_name", "") or "")
                segment_size = int(request.get("shared_memory_size", 0) or 0)
                if not segment_name or segment_size < expected_size:
                    raise RuntimeError("PERSISTENT_YOLO_SHARED_MEMORY_DESCRIPTOR_INVALID")
                if shared_segment is None or shared_segment_name != segment_name:
                    close_shared_segment()
                    shared_segment = (_WindowsSharedFrame(segment_name) if os.name == "nt"
                                      else shared_memory.SharedMemory(name=segment_name, create=False))
                    shared_segment_name = segment_name
                if int(shared_segment.size) < expected_size:
                    raise RuntimeError(f"PERSISTENT_YOLO_SHARED_MEMORY_TOO_SMALL:{shared_segment.size}:{expected_size}")
                image_rgb = np.ndarray((height, width, 3), dtype=np.uint8, buffer=shared_segment.buf)
                shared_memory_access_ms = (time.perf_counter() - access_started) * 1000.0
            else:
                raise RuntimeError(f"PERSISTENT_YOLO_TRANSPORT_UNSUPPORTED:{transport_kind}")

            rgb_prepare_started = time.perf_counter()
            # Ultralytics accepts numpy/OpenCV-style BGR arrays; the canonical
            # FrameBus CPU payload is RGB, so convert explicitly here.
            image_bgr = image_rgb[:, :, ::-1].copy()
            # The model consumes the private BGR copy.  Drop the numpy view of
            # the host-owned shared buffer before the next request so a future
            # resolution-driven segment replacement can close the old mapping
            # without an exported-buffer reference keeping it alive.
            del image_rgb
            rgb_prepare_ms = (time.perf_counter() - rgb_prepare_started) * 1000.0

            kwargs: dict[str, Any] = {
                "source": image_bgr,
                "conf": float(request.get("confidence_threshold", 0.25)),
                "iou": float(request.get("iou_threshold", 0.45)),
                "max_det": int(request.get("max_detections", 100) or 100),
                "verbose": False,
            }
            class_filter = [int(item) for item in list(request.get("class_filter", []) or [])]
            if class_filter:
                kwargs["classes"] = sorted(set(class_filter))
            if device != "auto":
                kwargs["device"] = device

            started = time.perf_counter()
            results = model.predict(**kwargs)
            inference_ms = (time.perf_counter() - started) * 1000.0
            infer_count += 1

            postprocess_started = time.perf_counter()
            first = results[0] if results else None
            boxes_obj = getattr(first, "boxes", None) if first is not None else None
            xyxy = _tolist(getattr(boxes_obj, "xyxy", [])) if boxes_obj is not None else []
            confs = _tolist(getattr(boxes_obj, "conf", [])) if boxes_obj is not None else []
            classes = _tolist(getattr(boxes_obj, "cls", [])) if boxes_obj is not None else []
            raw_names = getattr(first, "names", {}) if first is not None else {}
            if isinstance(raw_names, dict):
                names = {int(key): str(value) for key, value in raw_names.items()}
            elif isinstance(raw_names, (list, tuple)):
                names = {index: str(value) for index, value in enumerate(raw_names)}
            else:
                names = {}

            detections: list[dict[str, Any]] = []
            limit = max(1, int(request.get("max_detections", 100) or 100))
            for index, coords in enumerate(xyxy[:limit]):
                if not isinstance(coords, (list, tuple)) or len(coords) < 4:
                    continue
                left, top, right, bottom = [float(coords[i]) for i in range(4)]
                x = max(0, int(round(left)))
                y = max(0, int(round(top)))
                right_i = min(width, max(x, int(round(right))))
                bottom_i = min(height, max(y, int(round(bottom))))
                box_w = max(0, right_i - x)
                box_h = max(0, bottom_i - y)
                if box_w <= 0 or box_h <= 0:
                    continue
                class_id = int(round(float(classes[index]))) if index < len(classes) else -1
                confidence = float(confs[index]) if index < len(confs) else 0.0
                detections.append(
                    {
                        "label": names.get(class_id, str(class_id)),
                        "class_id": class_id,
                        "confidence": confidence,
                        "box": {"x": x, "y": y, "width": box_w, "height": box_h},
                        "coordinate_space": "region",
                    }
                )

            postprocess_ms = (time.perf_counter() - postprocess_started) * 1000.0
            worker_request_total_ms = (time.perf_counter() - request_started) * 1000.0
            _emit(
                RESULT_MARKER,
                {
                    "schema": RESULT_SCHEMA,
                    "ok": True,
                    "request_id": request_id,
                    "terminal": False,
                    "detections": detections,
                    "metadata": {
                        "frame_id": str(request.get("frame_id", "") or ""),
                        "detection_count": len(detections),
                        "inference_ms": inference_ms,
                        "model_predict_ms": inference_ms,
                        "transport_kind": transport_kind,
                        "file_read_ms": file_read_ms,
                        "shared_memory_access_ms": shared_memory_access_ms,
                        "shared_memory_attached_segment_count": (1 if shared_segment is not None else 0),
                        "rgb_prepare_ms": rgb_prepare_ms,
                        "postprocess_ms": postprocess_ms,
                        "worker_request_total_ms": worker_request_total_ms,
                        "frame_payload_bytes": expected_size,
                        "infer_count": infer_count,
                        "model_load_count": 1,
                        "model_sha256": actual_sha,
                        "device": device,
                        "auto_download": False,
                    },
                },
            )
    except Exception:
        _phase("failed")
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
