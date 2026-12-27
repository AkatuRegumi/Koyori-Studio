from __future__ import annotations

"""Data-side isolated Ultralytics inference worker adapter.

This adapter is intentionally scoped to Training Workbench / Model Pre-labeling.
It reuses the separate ``.venv-training`` Python environment so Torch,
Ultralytics and CUDA do not need to be installed in the Automation Studio
product environment.  It implements the existing YOLOBackendAdapter protocol
without gaining Runner, RuntimePlan, input, capture, or model-approval authority.
"""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any

from .runtime_adapters.yolo_backend_registry import (
    YOLOBackendStatus,
    YOLOImageFrame,
    YOLO_ERROR_EXECUTION,
    YOLO_ERROR_MODEL_NOT_FOUND,
    YOLO_ERROR_MODEL_REQUIRED,
)
from .process_containment import hidden_worker_creationflags
from .runtime_plan.yolo_runtime import YOLOBackendRequest, YOLOBackendResult

ISOLATED_YOLO_INFERENCE_CONTRACT = (
    "training_workbench_isolated_ultralytics_local_model_one_shot_worker_"
    "proposal_only_no_runner_no_runtimeplan_no_input_no_capture_no_approval_v0_1"
)
INFERENCE_REQUEST_SCHEMA = "ultralytics_yolo_infer_worker_request_v0_1"
INFERENCE_RESULT_SCHEMA = "ultralytics_yolo_infer_worker_result_v0_1"
INFERENCE_RESULT_MARKER = "AUTOMATION_STUDIO_INFERENCE_RESULT_JSON="


class IsolatedYOLOInferenceError(RuntimeError):
    pass


def default_training_python(project_root: str | Path | None = None) -> Path:
    root = Path(project_root or Path(__file__).resolve().parents[1]).resolve(strict=False)
    if os.name == "nt":
        return root / ".venv-training" / "Scripts" / "python.exe"
    return root / ".venv-training" / "bin" / "python"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bounded_worker_env() -> dict[str, str]:
    # Keep this aligned with the real training worker boundary. In particular,
    # retain Windows processor identity variables so native dependencies can
    # perform their normal CPU feature checks rather than seeing an
    # architecture-less process.
    env_names = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "HOME",
        "CUDA_VISIBLE_DEVICES",
        "PROCESSOR_ARCHITECTURE",
        "PROCESSOR_ARCHITEW6432",
        "PROCESSOR_IDENTIFIER",
        "PROCESSOR_LEVEL",
        "PROCESSOR_REVISION",
        "NUMBER_OF_PROCESSORS",
    }
    env = {key: value for key in env_names if (value := os.environ.get(key)) is not None}
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


@dataclass(slots=True)
class IsolatedUltralyticsYOLOAdapter:
    """Existing YOLOBackendAdapter protocol backed by ``.venv-training``."""

    training_python: Path | str | None = None
    project_root: Path | str | None = None
    timeout_seconds: int = 120

    backend_id: str = "ultralytics"
    label: str = "Ultralytics YOLO (isolated training env)"

    def __post_init__(self) -> None:
        self.project_root = Path(self.project_root or Path(__file__).resolve().parents[1]).resolve(strict=False)
        self.training_python = Path(self.training_python or default_training_python(self.project_root)).expanduser().resolve(strict=False)
        self.timeout_seconds = max(5, min(int(self.timeout_seconds), 3600))

    @property
    def worker_path(self) -> Path:
        return Path(self.project_root) / "training_workers" / "ultralytics_yolo_infer_worker.py"

    def probe(self) -> YOLOBackendStatus:
        python_ok = Path(self.training_python).is_file()
        worker_ok = self.worker_path.is_file()
        available = python_ok and worker_ok
        if available:
            detail = "ready; one-shot local inference worker in .venv-training; explicit local model only"
            code = ""
        else:
            missing = []
            if not python_ok:
                missing.append(f"training python missing: {self.training_python}")
            if not worker_ok:
                missing.append(f"worker missing: {self.worker_path}")
            detail = "; ".join(missing)
            code = "backend_unavailable"
        return YOLOBackendStatus(
            backend_id=self.backend_id,
            label=self.label,
            available=available,
            detail=detail,
            capabilities=("detect", "isolated_process", "local_model_only", "proposal_only"),
            devices=("auto", "cpu", "0"),
            error_code=code,
        )

    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        model_text = str(request.model.get("path", "") or "").strip()
        if not model_text:
            return YOLOBackendResult(ok=False, backend_id=self.backend_id, detail=f"{YOLO_ERROR_MODEL_REQUIRED}: explicit local model path is required")
        model_path = Path(model_text).expanduser().resolve(strict=False)
        if not model_path.is_file():
            return YOLOBackendResult(ok=False, backend_id=self.backend_id, model_id=model_text, detail=f"{YOLO_ERROR_MODEL_NOT_FOUND}: {model_path}")
        status = self.probe()
        if not status.available:
            return YOLOBackendResult(ok=False, backend_id=self.backend_id, model_id=model_text, detail=f"backend_unavailable: {status.detail}")

        expected_model_sha = str(request.model.get("sha256", "") or "").strip().lower()
        if expected_model_sha.startswith("sha256:"):
            expected_model_sha = expected_model_sha.split(":", 1)[1]
        actual_model_sha = _sha256_file(model_path)
        if expected_model_sha and actual_model_sha != expected_model_sha:
            return YOLOBackendResult(
                ok=False,
                backend_id=self.backend_id,
                model_id=model_text,
                detail=f"model_hash_mismatch: expected={expected_model_sha}; actual={actual_model_sha}",
                raw={"error_code": "model_hash_mismatch"},
            )

        from automation_studio.device_health_admission import DeviceHealthAdmissionError, require_device_health_admission
        try:
            health_admission = require_device_health_admission(workload="model_materialization",
                device=str(request.model.get("device", "auto") or "auto"))
        except DeviceHealthAdmissionError as exc:
            return YOLOBackendResult(ok=False, backend_id=self.backend_id, model_id=model_text,
                detail=str(exc), raw={"error_code": exc.code, "health_admission": exc.decision})
        image_path = ""
        try:
            with tempfile.NamedTemporaryFile(prefix="automation_studio_prelabel_", suffix=".png", delete=False) as handle:
                handle.write(bytes(frame.png_bytes))
                image_path = handle.name
            numeric_classes: list[int] = []
            for item in request.class_filter:
                try:
                    numeric_classes.append(int(item))
                except (TypeError, ValueError):
                    continue
            worker_request = {
                "schema": INFERENCE_REQUEST_SCHEMA,
                "model_path": str(model_path),
                "model_sha256": actual_model_sha,
                "image_path": image_path,
                "frame_id": str(frame.frame_id),
                "width": int(frame.width),
                "height": int(frame.height),
                "device": str(request.model.get("device", "auto") or "auto"),
                "confidence_threshold": float(request.confidence_threshold),
                "iou_threshold": float(request.iou_threshold),
                "max_detections": int(request.max_detections),
                "class_filter": sorted(set(numeric_classes)),
            }
            try:
                completed = subprocess.run(
                    [str(self.training_python), str(self.worker_path)],
                    input=json.dumps(worker_request, ensure_ascii=False),
                    text=True,
                    capture_output=True,
                    timeout=self.timeout_seconds,
                    cwd=str(self.project_root),
                    env=_bounded_worker_env(),
                    creationflags=hidden_worker_creationflags(),
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                return YOLOBackendResult(
                    ok=False,
                    backend_id=self.backend_id,
                    model_id=str(model_path),
                    detail=f"{YOLO_ERROR_EXECUTION}: isolated inference timeout ({self.timeout_seconds}s)",
                    raw={"error_code": "backend_timeout"},
                )
            if completed.returncode != 0:
                diagnostic = (completed.stderr or completed.stdout or f"exit={completed.returncode}")[-16000:]
                return YOLOBackendResult(
                    ok=False,
                    backend_id=self.backend_id,
                    model_id=str(model_path),
                    detail=f"{YOLO_ERROR_EXECUTION}: {diagnostic}",
                    raw={"error_code": YOLO_ERROR_EXECUTION, "worker_returncode": completed.returncode},
                )
            protocol_line = next(
                (line[len(INFERENCE_RESULT_MARKER):] for line in reversed((completed.stdout or "").splitlines()) if line.startswith(INFERENCE_RESULT_MARKER)),
                "",
            )
            if not protocol_line:
                return YOLOBackendResult(
                    ok=False,
                    backend_id=self.backend_id,
                    model_id=str(model_path),
                    detail="backend_result_parse_failed: result marker missing",
                    raw={"error_code": "backend_result_parse_failed"},
                )
            payload = json.loads(protocol_line)
            if not isinstance(payload, dict) or payload.get("schema") != INFERENCE_RESULT_SCHEMA or not payload.get("ok"):
                return YOLOBackendResult(
                    ok=False,
                    backend_id=self.backend_id,
                    model_id=str(model_path),
                    detail="backend_result_parse_failed: invalid worker payload",
                    raw={"error_code": "backend_result_parse_failed"},
                )
            detections = [dict(item) for item in payload.get("detections", []) if isinstance(item, dict)]
            return YOLOBackendResult(
                ok=True,
                detections=detections[: max(1, int(request.max_detections))],
                backend_id=self.backend_id,
                model_id=str(model_path),
                detail="isolated .venv-training inference completed",
                raw={
                    "contract": ISOLATED_YOLO_INFERENCE_CONTRACT,
                    "health_admission": health_admission,
                    "worker_metadata": dict(payload.get("metadata", {})) if isinstance(payload.get("metadata"), dict) else {},
                    "worker_stderr_tail": (completed.stderr or "")[-4000:],
                    "image_persisted": False,
                    "model_hash_verified": True,
                    "auto_download": False,
                },
            )
        except Exception as exc:
            return YOLOBackendResult(
                ok=False,
                backend_id=self.backend_id,
                model_id=str(model_path),
                detail=f"{YOLO_ERROR_EXECUTION}: {type(exc).__name__}: {exc}",
                raw={"error_code": YOLO_ERROR_EXECUTION, "exception": type(exc).__name__},
            )
        finally:
            if image_path:
                try:
                    Path(image_path).unlink(missing_ok=True)
                except OSError:
                    pass


def isolated_yolo_inference_authority_facts() -> dict[str, bool]:
    return {
        "training_workbench_sidecar": True,
        "separate_python_environment": True,
        "local_model_only": True,
        "model_hash_verified": True,
        "proposal_only": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_approval_authority": False,
        "automatic_model_promotion": False,
    }


__all__ = [
    "ISOLATED_YOLO_INFERENCE_CONTRACT",
    "INFERENCE_REQUEST_SCHEMA",
    "INFERENCE_RESULT_SCHEMA",
    "INFERENCE_RESULT_MARKER",
    "IsolatedUltralyticsYOLOAdapter",
    "default_training_python",
    "isolated_yolo_inference_authority_facts",
]
