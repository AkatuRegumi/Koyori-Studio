"""Bind standalone YOLO nodes to the canonical capture and backend owners."""

from dataclasses import dataclass, replace
from pathlib import Path
import time

from automation_studio.approved_model_runtime_product import _load_yolo_artifact
from automation_studio.canonical_ocr_product import frame_snapshot_to_png_bytes
from automation_studio.classic_vision_product import CanonicalVisionCapture
from automation_studio.runtime_adapters.yolo_backend_registry import (
    YOLOBackendRegistry, YOLOImageFrame,
)
from automation_studio.runtime_plan.headless_template_probe import _frame_evidence_origin
from automation_studio.runtime_plan.yolo_runtime import (
    YOLO_RUNTIME_OP, YOLO_WATCHER_OP, YOLOExecutor, build_yolo_backend_request,
)
from automation_studio.wgc_window_capture import WGC_PROVIDER_ID


@dataclass
class CanonicalYoloProductRuntime:
    executor: YOLOExecutor
    node_ids: tuple[str, ...]
    capture: CanonicalVisionCapture | None
    requested_backends: tuple[str, ...]
    closed: bool = False

    def close(self) -> None:
        self.closed = True
        if self.capture is not None:
            self.capture.close()

    def summary(self) -> dict:
        capture = self.capture
        return {
            "schema": "canonical_yolo_product_v0_1",
            "node_ids": list(self.node_ids),
            "requested_backends": list(self.requested_backends),
            "capture_count": capture.capture_count if capture is not None else 0,
            "owned_capture_provider_count": len(capture.owned) if capture is not None else 0,
            "shared_capture": capture is not None and capture.capture_provider is not None,
            "host_executor_injected": capture is None,
            "closed": self.closed,
        }


def _local_model_path(source_blueprint_path: Path, value: str) -> Path:
    if not value:
        raise ValueError("YOLO_RUNTIME_MODEL_PATH_REQUIRED")
    root = source_blueprint_path.parent.resolve()
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise ValueError("YOLO_RUNTIME_MODEL_PATH_OUTSIDE_BLUEPRINT")
    if not path.is_file():
        raise ValueError("YOLO_RUNTIME_MODEL_NOT_FOUND")
    return path


def materialize_canonical_yolo_product(
    compiled, services, *, source_blueprint_path: Path,
    existing_executor: YOLOExecutor | None = None,
    backend_registry: YOLOBackendRegistry | None = None,
    capture_provider=None,
    active_target_client=None,
) -> CanonicalYoloProductRuntime | None:
    plan = compiled.plan
    requests = [
        build_yolo_backend_request(node, plan)
        for node in plan.nodes
        if node.enabled and node.op in {YOLO_RUNTIME_OP, YOLO_WATCHER_OP}
    ]
    if not requests:
        return None

    models = {}
    backends_by_node = {}
    resolved_models = {}
    for request in requests:
        model = request.model
        model_id = str(model.get("model_resource_id", "") or "").strip()
        model_path = str(model.get("path", "") or "").strip()
        key = (model_id, "" if model_id else model_path)
        if key not in resolved_models:
            if model_id:
                artifact = _load_yolo_artifact(
                    compiled.project, {"model_resource_id": model_id},
                    source_blueprint_path=source_blueprint_path,
                )
                resolved_models[key] = {
                    "path": str(artifact.artifact_path), "device": artifact.device,
                    "backend_id": artifact.backend_id, "sha256": artifact.artifact_sha256,
                    "class_names": artifact.class_names, "labels": [],
                }
            else:
                resolved_models[key] = {"path": str(_local_model_path(source_blueprint_path, model_path))}
        models[request.node_id] = {**model, **resolved_models[key]}
        backend = request.backend_id
        if model_id:
            approved_backend = resolved_models[key]["backend_id"]
            if backend not in {"auto", "host", approved_backend}:
                raise ValueError("CANONICAL_YOLO_APPROVED_BACKEND_MISMATCH")
            backend = approved_backend
        backends_by_node[request.node_id] = backend

    backends = tuple(dict.fromkeys(backends_by_node.values()))
    capture = None
    registry = None
    if existing_executor is None:
        registry = backend_registry or YOLOBackendRegistry()
        for node_id, backend_id in backends_by_node.items():
            adapter, status = registry.resolve(backend_id, model_path=models[node_id]["path"])
            if adapter is None or not status.available:
                raise ValueError(f"CANONICAL_YOLO_BACKEND_UNAVAILABLE: {backend_id}: {status.detail}")
            backends_by_node[node_id] = status.backend_id
        capture = CanonicalVisionCapture(compiled, services, capture_provider=capture_provider)

    def execute(request, node, runtime_plan):
        request = replace(request, model=models[request.node_id], backend_id=backends_by_node[request.node_id])
        if existing_executor is not None:
            return existing_executor(request, node, runtime_plan)

        started = time.monotonic()
        frame = capture._capture(node, runtime_plan, fresh=True, active_target_client=active_target_client)
        # WGC proves freshness on the producer QPC. Its projected monotonic
        # timestamp is a conservative lower bound used for subsequent frame age.
        fresh_wgc_sample = (
            frame.provider_id == WGC_PROVIDER_ID
            and frame.metadata.get("capture_health", {}).get("fresh_capture") is True
        )
        if not fresh_wgc_sample and frame.captured_at_monotonic < started:
            raise ValueError("CANONICAL_YOLO_STALE_CAPTURE")
        x, y = frame.region[:2] if frame.region is not None else (0, 0)
        raw_frame = request.backend_id == "onnx_yolo"
        image = YOLOImageFrame(
            png_bytes=b"" if raw_frame else frame_snapshot_to_png_bytes(frame),
            snapshot=frame if raw_frame else None,
            width=frame.width, height=frame.height,
            frame_id=str(frame.frame_id), coordinate_space=frame.coordinate_space,
            origin_x=x, origin_y=y,
            source_id=str(frame.metadata.get("capture_source_id") or request.capture_source.get("source_id")
                          or request.capture_source.get("resource_id") or frame.provider_id),
            source_type=frame.source, capture_backend=frame.provider_id, captured_at=frame.timestamp,
        )
        result = registry.execute(request.backend_id, image, request)
        captured_result = replace(result, raw={
            **result.raw,
            "frame_manifest": frame.to_manifest(include_data=False),
            "evidence_origin": _frame_evidence_origin(frame),
        })
        captured_result.frame = frame
        return captured_result

    return CanonicalYoloProductRuntime(
        execute, tuple(request.node_id for request in requests), capture, backends,
    )
