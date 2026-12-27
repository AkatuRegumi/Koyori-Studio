from __future__ import annotations

"""Layer 6A real persistent isolated YOLO host smoke.

This is an infrastructure-only gate. It may consume the latest Layer 5H DRAFT
ModelResource because it does not connect that model to runtime approval or
product action. The product runtime path itself remains approved-only and is
covered separately by canonical integration tests.
"""

import argparse
import json
from pathlib import Path
from statistics import mean
from typing import Any

from .layer5h_real_model_roundtrip import resolve_latest_training_model
from .model_prelabeling import resolve_prelabel_model
from .persistent_yolo_inference import PersistentUltralyticsYOLOSession
from .training_dataset_project import AnnotationProjectStore

REPORT_SCHEMA = "layer6a_real_persistent_yolo_host_smoke_v0_1"
REPORT_CONTRACT = (
    "draft_modelresource_infrastructure_only_hash_pinned_persistent_isolated_yolo_"
    "model_load_once_repeated_requests_no_truth_mutation_no_runtime_approval_authority_v0_1"
)
REPORT_DEFAULT = "runs/latest/layer6a_persistent_yolo_host_smoke/report.json"


def _rgb_payload(path: Path) -> tuple[bytes, int, int]:
    import cv2  # type: ignore
    from .services.opencv_image_io import decode_cv_image_file

    image_bgr = decode_cv_image_file(path, flags=cv2.IMREAD_COLOR, cv2_module=cv2)
    if image_bgr is None:
        raise RuntimeError(f"LAYER6A_FRAME_DECODE_FAILED:{path}")
    image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    height, width = image_rgb.shape[:2]
    return image_rgb.tobytes(), int(width), int(height)


def run_smoke(
    project_root: str | Path,
    *,
    model_blueprint: str | Path | None = None,
    model_resource_id: str = "",
    training_root: str | Path = "runs/latest/layer5h_real_training",
    request_count: int = 5,
    confidence_threshold: float = 0.01,
    output: str | Path = REPORT_DEFAULT,
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve(strict=False)
    store = AnnotationProjectStore(root)
    before = store.load(verify_frame_files=True)
    if not before.frames:
        raise RuntimeError("LAYER6A_PROJECT_HAS_NO_FRAMES")
    if model_blueprint is None:
        blueprint_path, resolved_id, training_record = resolve_latest_training_model(training_root)
        model_resource_id = model_resource_id or resolved_id
    else:
        blueprint_path = Path(model_blueprint).expanduser().resolve(strict=False)
        training_record = None
        if not model_resource_id:
            raise RuntimeError("LAYER6A_MODEL_RESOURCE_ID_REQUIRED_WITH_EXPLICIT_BLUEPRINT")
    model = resolve_prelabel_model(blueprint_path, model_resource_id)
    frames = list(before.frames[: max(1, min(int(request_count), len(before.frames)))])
    while len(frames) < max(1, int(request_count)):
        frames.append(before.frames[len(frames) % len(before.frames)])

    latencies: list[float] = []
    worker_latencies: list[float] = []
    detections_per_request: list[int] = []
    session = PersistentUltralyticsYOLOSession(
        model_path=model.artifact_path,
        model_sha256=model.artifact_sha256,
        device=model.device,
        project_root=Path(__file__).resolve().parents[1],
        startup_timeout_seconds=120.0,
        request_timeout_seconds=60.0,
    )
    try:
        for index, frame in enumerate(frames):
            payload, width, height = _rgb_payload(store.root / frame.relative_path)
            result = session.detect_rgb(
                payload,
                width=width,
                height=height,
                frame_id=f"{frame.frame_id}:layer6a:{index}",
                pixel_format="rgb24",
                confidence_threshold=confidence_threshold,
                iou_threshold=0.45,
                max_detections=100,
                class_filter=(),
            )
            if not result.ok:
                raise RuntimeError(f"LAYER6A_PERSISTENT_INFERENCE_FAILED:{result.detail}")
            raw = dict(result.raw or {})
            latencies.append(float(raw.get("host_roundtrip_ms", 0.0) or 0.0))
            metadata = dict(raw.get("worker_metadata", {}) or {})
            worker_latencies.append(float(metadata.get("inference_ms", 0.0) or 0.0))
            detections_per_request.append(len(result.detections))
        live_summary = session.summary()
    finally:
        session.close()
    terminal_summary = session.summary()

    after = store.load(verify_frame_files=True)
    truth_unchanged = (
        after.revision == before.revision
        and after.project_hash == before.project_hash
        and len(after.annotations) == len(before.annotations)
        and len(after.hard_samples) == len(before.hard_samples)
    )
    checks = {
        "draft_or_approved_model_resource_resolved_for_infrastructure_smoke": model.approval_status in {"draft", "approved"},
        "model_artifact_hash_verified_parent": True,
        "model_artifact_hash_reverified_worker": live_summary.get("worker_reverified_model_hash") is True,
        "persistent_process_started_once": int(live_summary.get("process_start_count", 0) or 0) == 1,
        "model_loaded_once": int(live_summary.get("model_load_count", 0) or 0) == 1,
        "repeated_requests_served": int(live_summary.get("request_count", 0) or 0) == len(frames) and len(frames) >= 2,
        "worker_terminal_clean": terminal_summary.get("closed") is True and terminal_summary.get("worker_alive") is False,
        "annotation_truth_not_mutated": truth_unchanged,
        "no_runner_authority": live_summary.get("runner_authority") is False,
        "no_runtime_plan_authority": live_summary.get("runtime_plan_authority") is False,
        "no_input_authority": live_summary.get("input_authority") is False,
        "no_capture_authority": live_summary.get("capture_session_authority") is False,
        "no_model_approval_authority": live_summary.get("model_approval_authority") is False,
        "no_automatic_model_promotion": live_summary.get("automatic_model_promotion") is False,
    }
    report = {
        "schema": REPORT_SCHEMA,
        "contract": REPORT_CONTRACT,
        "ok": all(checks.values()),
        "checks": checks,
        "model": {
            "model_resource_id": model.model_resource_id,
            "approval_status": model.approval_status,
            "artifact_sha256": model.artifact_sha256,
            "backend_id": model.backend_id,
            "device": model.device,
            "training_job_record": str(training_record or ""),
        },
        "persistent_host": {
            "live_summary": live_summary,
            "terminal_summary": terminal_summary,
            "request_count": len(frames),
            "host_roundtrip_ms": latencies,
            "worker_inference_ms": worker_latencies,
            "mean_host_roundtrip_ms": mean(latencies) if latencies else 0.0,
            "mean_worker_inference_ms": mean(worker_latencies) if worker_latencies else 0.0,
            "detections_per_request": detections_per_request,
        },
        "authority": {
            "runtime_model_approval_granted": False,
            "benchmark_or_training_truth_mutation": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "capture_session_authority": False,
            "model_approval_authority": False,
        },
        "note": "DRAFT is permitted here only because this is an isolated host infrastructure smoke; the canonical runtime product path remains approved-only.",
    }
    output_path = Path(output).expanduser().resolve(strict=False)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report["report_path"] = str(output_path)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 6A persistent isolated YOLO host smoke")
    parser.add_argument("project_root")
    parser.add_argument("--model-blueprint", default="")
    parser.add_argument("--model-resource-id", default="")
    parser.add_argument("--training-root", default="runs/latest/layer5h_real_training")
    parser.add_argument("--requests", type=int, default=5)
    parser.add_argument("--confidence", type=float, default=0.01)
    parser.add_argument("--output", default=REPORT_DEFAULT)
    args = parser.parse_args(argv)
    try:
        report = run_smoke(
            args.project_root,
            model_blueprint=args.model_blueprint or None,
            model_resource_id=args.model_resource_id,
            training_root=args.training_root,
            request_count=args.requests,
            confidence_threshold=args.confidence,
            output=args.output,
        )
    except Exception as exc:
        print(f"[FAILED] {type(exc).__name__}: {exc}")
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if report.get("ok"):
        print("\n[OK] Layer 6A persistent YOLO host loaded one model once and served repeated bounded requests.")
        print("This DRAFT-model smoke grants no runtime approval or action authority.")
        return 0
    print("\n[FAILED] Layer 6A persistent-host smoke contract did not pass.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
