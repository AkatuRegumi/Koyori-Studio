from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.training_runner import (
    TrainingDatasetSnapshotBuilder,
    TrainingJobSpec,
    TrainingRunner,
    TrainingRunnerError,
    UltralyticsLocalTrainingBackend,
)


def _training_python(project_root: Path, explicit: str) -> Path:
    raw = explicit or os.environ.get("AUTOMATION_STUDIO_TRAINING_PYTHON", "")
    if raw:
        return Path(raw).expanduser().resolve(strict=False)
    return (project_root / ".venv-training" / "Scripts" / "python.exe").resolve(strict=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5H real local Ultralytics training")
    parser.add_argument("project", help="AnnotationProject root produced by Layer 5A-5G")
    parser.add_argument("--training-python", default="")
    parser.add_argument("--base-model", default="yolo26n.yaml")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--device", default="0")
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--output", default="runs/latest/layer5h_real_training")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    project_root = Path(args.project).expanduser().resolve(strict=False)
    output_root = Path(args.output).expanduser().resolve(strict=False)
    output_root.mkdir(parents=True, exist_ok=True)
    project = AnnotationProjectStore(project_root).load()
    snapshot_root = output_root / "training_snapshot"
    if snapshot_root.exists():
        raise TrainingRunnerError("TRAINING_SNAPSHOT_OUTPUT_EXISTS", str(snapshot_root))
    snapshot = TrainingDatasetSnapshotBuilder(project_root).build(snapshot_root)
    training_python = _training_python(repo_root, args.training_python)
    spec = TrainingJobSpec(
        base_model=args.base_model,
        epochs=args.epochs,
        image_size=args.imgsz,
        batch=args.batch,
        device=args.device,
        workers=args.workers,
        amp=False,
        compile_model=False,
        pretrained=False,
    )
    backend = UltralyticsLocalTrainingBackend(training_python, project_root=repo_root)
    result = TrainingRunner(backend).run(
        snapshot=snapshot,
        spec=spec,
        output_root=output_root / "training_jobs",
        class_names=[item.name for item in project.classes],
    )
    payload = {
        "ok": True,
        "training_python": str(training_python),
        "snapshot_id": snapshot.snapshot_id,
        "snapshot_hash": snapshot.snapshot_hash,
        "job_id": result.job_id,
        "job_dir": str(result.job_dir),
        "model_resource_id": result.model_resource_id,
        "model_resource_blueprint": str(result.model_resource_blueprint),
        "best_model_sha256": result.best_model_sha256,
        "approval_status": "draft",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except TrainingRunnerError as exc:
        print(f"[FAILED] {exc}", file=sys.stderr)
        raise SystemExit(2)
