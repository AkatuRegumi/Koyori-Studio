from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
from typing import Any

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.layer5g_synthetic_dataset_composer_gate import run_gate as run_layer5g_gate
from automation_studio.model_prelabeling import resolve_prelabel_model
from automation_studio.model_resource_registry import ModelResourceRegistry
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.training_runner import (
    TrainingBackendResult,
    TrainingDatasetSnapshotBuilder,
    TrainingJobSpec,
    TrainingRunner,
    training_runner_authority_facts,
)

REPORT_SCHEMA = "layer5h_training_runner_gate_report_v0_1"
REPORT_CONTRACT = (
    "zero_to_synthetic_then_strict_training_snapshot_then_same_generic_training_runner_"
    "draft_model_resource_candidate_no_runtime_authority_v0_1"
)


class _GateTrainingBackend:
    def run(self, *, snapshot, spec, job_dir: Path) -> TrainingBackendResult:
        root = job_dir / "gate_backend"
        root.mkdir(parents=True, exist_ok=True)
        best = root / "best.pt"
        last = root / "last.pt"
        best.write_bytes(("gate-best:" + snapshot.snapshot_hash + ":" + json.dumps(spec.to_dict(), sort_keys=True)).encode("utf-8"))
        last.write_bytes(b"gate-last")
        return TrainingBackendResult(
            ok=True,
            best_model_path=best,
            last_model_path=last,
            metrics={"metrics/mAP50(B)": 0.5, "metrics/mAP50-95(B)": 0.25},
            backend_metadata={"backend_id": "layer5h_gate_fake", "deterministic": True},
        )


def run_gate(root: Path) -> dict[str, Any]:
    root = root.resolve(strict=False)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    checks: dict[str, bool] = {}
    details: dict[str, Any] = {}

    upstream = run_layer5g_gate(root / "upstream_zero_to_synthetic")
    checks["zero_to_synthetic_upstream_passed"] = upstream["ok"] is True
    project_root = Path(upstream["details"]["project_root"])
    project = AnnotationProjectStore(project_root).load()

    snapshot_dir = root / "training_snapshot"
    snapshot = TrainingDatasetSnapshotBuilder(project_root).build(snapshot_dir)
    checks["training_snapshot_built"] = snapshot.frame_count > 0 and snapshot.annotation_count > 0
    checks["snapshot_is_project_hash_pinned"] = snapshot.project_hash == project.project_hash
    checks["snapshot_manifest_present"] = (snapshot_dir / "training_dataset_snapshot.json").is_file()
    checks["snapshot_data_yaml_present"] = snapshot.data_yaml.is_file()
    checks["snapshot_has_train_class_coverage"] = all(count > 0 for count in snapshot.class_counts.values())

    # Exact content identities must have one split only.
    manifest = json.loads((snapshot_dir / "training_dataset_snapshot.json").read_text(encoding="utf-8"))
    checks["snapshot_file_hash_manifest_present"] = bool(manifest.get("file_hashes"))

    runner = TrainingRunner(_GateTrainingBackend())
    spec = TrainingJobSpec(epochs=2, image_size=320, batch=2, device="cpu", workers=0, timeout_seconds=120)
    result = runner.run(
        snapshot=snapshot,
        spec=spec,
        output_root=root / "training_jobs",
        class_names=[item.name for item in project.classes],
    )
    checks["training_job_completed"] = result.status == "completed"
    checks["best_model_materialized"] = (result.job_dir / "model_resource" / "models" / "best.pt").is_file()
    checks["training_job_record_present"] = (result.job_dir / "training_job.json").is_file()
    checks["draft_model_resource_blueprint_generated"] = result.model_resource_blueprint.is_file()

    model_project = load_blueprint_v2(result.model_resource_blueprint)
    registry = ModelResourceRegistry.from_project(model_project)
    metadata = registry.resolve(result.model_resource_id)
    checks["model_resource_is_draft_not_approved"] = metadata.approval_status == "draft"
    checks["model_resource_is_dataset_snapshot_pinned"] = (
        isinstance(metadata.artifact_descriptor, dict)
        and metadata.artifact_descriptor.get("dataset_snapshot_id") == snapshot.snapshot_id
        and metadata.artifact_descriptor.get("dataset_snapshot_hash") == snapshot.snapshot_hash
    )
    resolved = resolve_prelabel_model(result.model_resource_blueprint, result.model_resource_id)
    checks["layer5e_can_resolve_training_output"] = resolved.artifact_path.is_file()

    authority = training_runner_authority_facts()
    checks["no_product_runner_authority"] = authority["runner_authority"] is False
    checks["no_runtime_plan_authority"] = authority["runtime_plan_authority"] is False
    checks["no_input_authority"] = authority["input_authority"] is False
    checks["no_capture_session_authority"] = authority["capture_session_authority"] is False
    checks["no_runtime_model_approval_authority"] = authority["runtime_model_approval_authority"] is False
    checks["no_automatic_model_promotion"] = authority["automatic_model_promotion"] is False

    details.update(
        {
            "project_root": str(project_root),
            "snapshot_root": str(snapshot_dir),
            "snapshot_id": snapshot.snapshot_id,
            "snapshot_hash": snapshot.snapshot_hash,
            "snapshot_frame_count": snapshot.frame_count,
            "snapshot_annotation_count": snapshot.annotation_count,
            "snapshot_split_counts": snapshot.split_counts,
            "training_job_id": result.job_id,
            "training_job_dir": str(result.job_dir),
            "model_resource_blueprint": str(result.model_resource_blueprint),
            "model_resource_id": result.model_resource_id,
            "authority": authority,
        }
    )
    return {
        "schema": REPORT_SCHEMA,
        "contract": REPORT_CONTRACT,
        "ok": all(checks.values()),
        "checks": checks,
        "details": details,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5H Training Runner Gate")
    parser.add_argument("--root", default="runs/latest/layer5h_training_runner")
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)
    report = run_gate(Path(args.root))
    print("Automation Studio / Koyori Layer 5H Training Runner Gate")
    print("=" * 72)
    print(f"Contract: {report['contract']}")
    print(f"OK: {report['ok']}")
    print("\nChecks:")
    for name, passed in report["checks"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    output = Path(args.json).resolve(strict=False) if args.json else Path(args.root).resolve(strict=False) / "layer5h_training_runner_gate.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"\nJSON: {output}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
