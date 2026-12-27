from __future__ import annotations

"""Layer 5H RC2 real-model round-trip smoke.

Loads the latest completed Training Runner draft ModelResource, verifies the
hash-pinned local artifact, and performs one real isolated inference through
``.venv-training`` against an AnnotationProject frame.  It does not mutate
annotation truth and does not auto-accept or auto-promote any model output.
"""

import argparse
import json
from pathlib import Path
from typing import Any

from .isolated_yolo_inference import IsolatedUltralyticsYOLOAdapter, isolated_yolo_inference_authority_facts
from .model_prelabeling import ModelPrelabelingSession, resolve_prelabel_model
from .model_resource_registry import ModelResourceRegistry
from .blueprint_v2.serializer import load_blueprint_v2
from .runtime_plan.yolo_runtime import YOLOBackendRequest
from .training_dataset_project import AnnotationProjectStore

REPORT_SCHEMA = "layer5h_real_model_roundtrip_report_v0_1"
REPORT_CONTRACT = (
    "training_output_draft_modelresource_hash_pinned_isolated_training_env_"
    "real_inference_smoke_without_truth_mutation_or_runtime_authority_v0_1"
)


def resolve_latest_training_model(training_root: str | Path) -> tuple[Path, str, Path]:
    root = Path(training_root).expanduser().resolve(strict=False)
    candidates: list[tuple[int, Path, dict[str, Any]]] = []
    for record in root.glob("training_jobs/*/training_job.json"):
        try:
            payload = json.loads(record.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict) or payload.get("status") != "completed":
            continue
        candidates.append((record.stat().st_mtime_ns, record, payload))
    if not candidates:
        raise RuntimeError(f"REAL_ROUNDTRIP_NO_COMPLETED_TRAINING_JOB:{root}")
    _, record_path, payload = max(candidates, key=lambda item: (item[0], str(item[1])))
    rel_blueprint = str(payload.get("model_resource_blueprint", "") or "")
    blueprint = (record_path.parent / rel_blueprint).resolve(strict=False)
    resource_id = str(payload.get("model_resource_id", "") or "").strip()
    if not blueprint.is_file() or not resource_id:
        raise RuntimeError("REAL_ROUNDTRIP_TRAINING_JOB_MODELRESOURCE_INVALID")
    return blueprint, resource_id, record_path


def _resolve_first_model_resource(blueprint_path: Path) -> str:
    project = load_blueprint_v2(blueprint_path)
    registry = ModelResourceRegistry.from_project(project)
    ids = [str(item.value.get("model_resource_id", "") or "").strip() for item in project.resources if item.resource_type == "model_resource"]
    ids = [item for item in ids if item]
    if not ids:
        raise RuntimeError("REAL_ROUNDTRIP_MODELRESOURCE_MISSING")
    # Resolve through the registry too so malformed metadata still fails closed.
    registry.resolve(ids[0])
    return ids[0]


def run_smoke(
    project_root: str | Path,
    *,
    model_blueprint: str | Path | None = None,
    model_resource_id: str = "",
    training_root: str | Path = "runs/latest/layer5h_real_training",
    confidence_threshold: float = 0.01,
    output: str | Path = "runs/latest/layer5h_real_model_roundtrip/report.json",
) -> dict[str, Any]:
    project_root = Path(project_root).expanduser().resolve(strict=False)
    store = AnnotationProjectStore(project_root)
    project_before = store.load(verify_frame_files=True)
    if not project_before.frames:
        raise RuntimeError("REAL_ROUNDTRIP_PROJECT_HAS_NO_FRAMES")

    training_record = None
    if model_blueprint is None:
        blueprint_path, resolved_id, training_record = resolve_latest_training_model(training_root)
        model_resource_id = model_resource_id or resolved_id
    else:
        blueprint_path = Path(model_blueprint).expanduser().resolve(strict=False)
        model_resource_id = model_resource_id or _resolve_first_model_resource(blueprint_path)
    model = resolve_prelabel_model(blueprint_path, model_resource_id)

    frame = project_before.frames[0]
    yolo_frame = ModelPrelabelingSession._png_frame(
        store.root / frame.relative_path,
        frame_id=frame.frame_id,
        width=frame.width,
        height=frame.height,
    )
    request = YOLOBackendRequest(
        node_id="training_workbench_real_model_roundtrip",
        backend_id="ultralytics",
        model={
            "path": str(model.artifact_path),
            "sha256": model.artifact_sha256,
            "device": model.device,
            "resource_id": model.model_resource_id,
        },
        region={"x": 0, "y": 0, "width": frame.width, "height": frame.height, "coordinate_space": "image"},
        capture_source={"source_type": "annotation_project_frame"},
        confidence_threshold=max(0.0, min(1.0, float(confidence_threshold))),
        iou_threshold=0.45,
        class_filter=(),
        max_detections=100,
        selection_mode="first",
        coordinate_space="image",
        params={"training_workbench": True, "real_model_roundtrip": True},
    )
    adapter = IsolatedUltralyticsYOLOAdapter()
    status = adapter.probe()
    if not status.available:
        raise RuntimeError(f"REAL_ROUNDTRIP_INFERENCE_ENV_UNAVAILABLE:{status.detail}")
    result = adapter.detect(yolo_frame, request)
    if not result.ok:
        raise RuntimeError(f"REAL_ROUNDTRIP_INFERENCE_FAILED:{result.detail}")

    project_after = store.load(verify_frame_files=True)
    no_truth_mutation = (
        project_after.revision == project_before.revision
        and project_after.project_hash == project_before.project_hash
        and len(project_after.annotations) == len(project_before.annotations)
        and len(project_after.hard_samples) == len(project_before.hard_samples)
    )
    authority = isolated_yolo_inference_authority_facts()
    checks = {
        "draft_model_resource_resolved": model.approval_status == "draft",
        "model_artifact_hash_verified": bool(result.raw.get("model_hash_verified")),
        "isolated_training_environment_used": bool(result.raw.get("worker_metadata")),
        "real_inference_completed": result.ok,
        "annotation_truth_not_mutated": no_truth_mutation,
        "no_runner_authority": authority["runner_authority"] is False,
        "no_runtime_plan_authority": authority["runtime_plan_authority"] is False,
        "no_input_authority": authority["input_authority"] is False,
        "no_capture_authority": authority["capture_session_authority"] is False,
        "no_model_approval_authority": authority["model_approval_authority"] is False,
        "no_automatic_model_promotion": authority["automatic_model_promotion"] is False,
    }
    report = {
        "schema": REPORT_SCHEMA,
        "contract": REPORT_CONTRACT,
        "ok": all(checks.values()),
        "checks": checks,
        "details": {
            "project_root": str(project_root),
            "frame_id": frame.frame_id,
            "model_blueprint": str(blueprint_path),
            "model_resource_id": model.model_resource_id,
            "model_artifact_sha256": model.artifact_sha256,
            "training_job_record": str(training_record or ""),
            "detection_count": len(result.detections),
            "detections": result.detections[:20],
            "backend": result.backend_id,
            "worker_metadata": result.raw.get("worker_metadata", {}),
            "authority": authority,
        },
    }
    output_path = Path(output).expanduser().resolve(strict=False)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report["report_path"] = str(output_path)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Layer 5H RC2 real model round-trip smoke")
    parser.add_argument("project_root")
    parser.add_argument("--model-blueprint", default="")
    parser.add_argument("--model-resource-id", default="")
    parser.add_argument("--training-root", default="runs/latest/layer5h_real_training")
    parser.add_argument("--confidence", type=float, default=0.01)
    parser.add_argument("--output", default="runs/latest/layer5h_real_model_roundtrip/report.json")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = run_smoke(
            args.project_root,
            model_blueprint=args.model_blueprint or None,
            model_resource_id=args.model_resource_id,
            training_root=args.training_root,
            confidence_threshold=args.confidence,
            output=args.output,
        )
    except Exception as exc:
        print(f"[FAILED] {type(exc).__name__}: {exc}")
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if report["ok"]:
        print("\n[OK] Real trained ModelResource loaded and completed isolated inference without mutating truth.")
        print("Detection count may be zero for a 3-epoch scratch smoke; backend execution itself is the gate here.")
        return 0
    print("\n[FAILED] Real model round-trip contract did not pass.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
