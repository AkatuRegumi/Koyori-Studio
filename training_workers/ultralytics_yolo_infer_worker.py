from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import struct
import sys
import traceback
from typing import Any

REQUEST_SCHEMA = "ultralytics_yolo_infer_worker_request_v0_1"
RESULT_SCHEMA = "ultralytics_yolo_infer_worker_result_v0_1"
RESULT_MARKER = "AUTOMATION_STUDIO_INFERENCE_RESULT_JSON="


def _phase(name: str, **facts: Any) -> None:
    sys.stderr.write("[INFERENCE_WORKER_PHASE] " + json.dumps({"phase": name, **facts}, ensure_ascii=False, sort_keys=True) + "\n")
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


def main() -> int:
    try:
        _phase("request_read_started")
        request = json.loads(sys.stdin.read())
        if not isinstance(request, dict) or request.get("schema") != REQUEST_SCHEMA:
            raise ValueError("INFERENCE_WORKER_REQUEST_SCHEMA_INVALID")
        _phase("request_validated")

        machine = platform.machine()
        pointer_bits = struct.calcsize("P") * 8
        _phase(
            "platform_probe",
            platform_machine=str(machine),
            pointer_bits=int(pointer_bits),
            processor_architecture=str(os.environ.get("PROCESSOR_ARCHITECTURE", "")),
        )
        if os.name == "nt" and not str(machine).strip():
            raise RuntimeError("INFERENCE_WORKER_WINDOWS_MACHINE_UNRESOLVED")

        _phase("imports_started")
        from ultralytics import YOLO, __version__ as ultralytics_version
        import torch
        _phase(
            "imports_completed",
            ultralytics_version=str(ultralytics_version),
            torch_version=str(torch.__version__),
            torch_cuda_runtime=str(getattr(getattr(torch, "version", None), "cuda", "") or ""),
            cuda_available=bool(torch.cuda.is_available()),
            cuda_device_count=int(torch.cuda.device_count()) if torch.cuda.is_available() else 0,
        )

        model_path = Path(str(request["model_path"])).expanduser().resolve(strict=False)
        image_path = Path(str(request["image_path"])).expanduser().resolve(strict=False)
        if not model_path.is_file():
            raise RuntimeError(f"INFERENCE_WORKER_MODEL_NOT_FOUND:{model_path}")
        if not image_path.is_file():
            raise RuntimeError(f"INFERENCE_WORKER_IMAGE_NOT_FOUND:{image_path}")
        expected_sha = str(request.get("model_sha256", "") or "").lower()
        actual_sha = _sha256_file(model_path)
        if expected_sha and expected_sha != actual_sha:
            raise RuntimeError(f"INFERENCE_WORKER_MODEL_HASH_MISMATCH:{expected_sha}:{actual_sha}")

        device = str(request.get("device", "auto") or "auto")
        if device not in {"auto", "cpu", "mps"} and not torch.cuda.is_available():
            raise RuntimeError("INFERENCE_WORKER_CUDA_REQUIRED_BUT_UNAVAILABLE")
        _phase("model_construct_started", model_path=str(model_path))
        model = YOLO(str(model_path), task="detect")
        _phase("model_construct_completed")

        kwargs: dict[str, Any] = {
            "source": str(image_path),
            "conf": float(request.get("confidence_threshold", 0.25)),
            "iou": float(request.get("iou_threshold", 0.45)),
            "max_det": int(request.get("max_detections", 100)),
            "verbose": False,
        }
        class_filter = [int(item) for item in request.get("class_filter", [])]
        if class_filter:
            kwargs["classes"] = sorted(set(class_filter))
        if device != "auto":
            kwargs["device"] = device
        _phase("predict_started", device=device, frame_id=str(request.get("frame_id", "")))
        results = model.predict(**kwargs)
        _phase("predict_completed")

        first = results[0] if results else None
        boxes_obj = getattr(first, "boxes", None) if first is not None else None
        xyxy = _tolist(getattr(boxes_obj, "xyxy", [])) if boxes_obj is not None else []
        confs = _tolist(getattr(boxes_obj, "conf", [])) if boxes_obj is not None else []
        classes = _tolist(getattr(boxes_obj, "cls", [])) if boxes_obj is not None else []
        raw_names = getattr(first, "names", {}) if first is not None else {}
        names: dict[int, str] = {}
        if isinstance(raw_names, dict):
            names = {int(key): str(value) for key, value in raw_names.items()}
        elif isinstance(raw_names, (list, tuple)):
            names = {index: str(value) for index, value in enumerate(raw_names)}

        width_bound = int(request.get("width", 0))
        height_bound = int(request.get("height", 0))
        detections: list[dict[str, Any]] = []
        for index, coords in enumerate(xyxy[: int(request.get("max_detections", 100))]):
            if not isinstance(coords, (list, tuple)) or len(coords) < 4:
                continue
            left, top, right, bottom = [float(coords[i]) for i in range(4)]
            x = max(0, int(round(left)))
            y = max(0, int(round(top)))
            right_i = min(width_bound, max(x, int(round(right))))
            bottom_i = min(height_bound, max(y, int(round(bottom))))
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

        payload = {
            "schema": RESULT_SCHEMA,
            "ok": True,
            "detections": detections,
            "metadata": {
                "ultralytics_version": str(ultralytics_version),
                "torch_version": str(torch.__version__),
                "torch_cuda_runtime": str(getattr(getattr(torch, "version", None), "cuda", "") or ""),
                "cuda_available": bool(torch.cuda.is_available()),
                "device": device,
                "model_sha256": actual_sha,
                "platform_machine": str(machine),
                "pointer_bits": int(pointer_bits),
                "detection_count": len(detections),
                "auto_download": False,
            },
        }
        _phase("result_ready", detection_count=len(detections))
        sys.stdout.write(RESULT_MARKER + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()
        return 0
    except Exception:
        _phase("failed")
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
