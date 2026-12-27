from __future__ import annotations

"""TW2 human-controlled training workflow over the sealed Layer 5H sidecar.

This module is product orchestration, not a second runtime. It owns only the
explicit DatasetSnapshot -> TrainingJob transition used by the detachable
Training & Models surface. All training semantics remain in ``training_runner``.

Hard boundary:
- no RuntimePlan / product Runner / input / capture authority;
- no ModelResource approval or automatic promotion;
- no ObserverProfile binding;
- training ends at a durable draft ModelResource.
"""

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Mapping
import uuid

from automation_studio.training_runner import (
    DEFAULT_TRAINING_MODEL_ROLE,
    TrainingBackend,
    TrainingDatasetSnapshot,
    TrainingDatasetSnapshotBuilder,
    TrainingJobResult,
    TrainingJobSpec,
    TrainingPreparedJob,
    TrainingRunner,
    TrainingRunnerError,
    UltralyticsLocalTrainingBackend,
    load_training_snapshot,
)

TRAINING_WORKFLOW_PRODUCT_SCHEMA = "koyori_human_controlled_training_workflow_v0_1"
TRAINING_WORKFLOW_PRODUCT_CONTRACT = (
    "explicit_human_dataset_snapshot_freeze_and_exact_training_spec_to_durable_queued_running_terminal_training_job_"
    "existing_layer5h_training_runner_only_draft_model_resource_stop_no_model_approval_no_observer_binding_"
    "no_runtimeplan_no_product_runner_no_input_no_capture_no_auto_promotion_v0_1"
)


@dataclass(frozen=True, slots=True)
class ProductTrainingJob:
    snapshot: TrainingDatasetSnapshot
    prepared: TrainingPreparedJob
    training_python: Path
    project_root: Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TRAINING_WORKFLOW_PRODUCT_SCHEMA,
            "contract": TRAINING_WORKFLOW_PRODUCT_CONTRACT,
            "job_id": self.prepared.job_id,
            "job_dir": str(self.prepared.job_dir),
            "submission_id": self.prepared.submission_id,
            "status": "queued",
            "snapshot_id": self.snapshot.snapshot_id,
            "snapshot_hash": self.snapshot.snapshot_hash,
            "snapshot_root": str(self.snapshot.root),
            "class_names": list(self.prepared.class_names),
            "spec": self.prepared.spec.to_dict(),
            "model_role": self.prepared.model_role,
            "scope": dict(self.prepared.scope),
            "training_python": str(self.training_python),
            "approval_status": "draft",
        }


def resolve_training_python(project_root: str | Path, explicit: str | Path | None = None) -> Path:
    root = Path(project_root).expanduser().resolve(strict=False)
    raw = str(explicit or os.environ.get("AUTOMATION_STUDIO_TRAINING_PYTHON", "") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve(strict=False)
    if os.name == "nt":
        return (root / ".venv-training" / "Scripts" / "python.exe").resolve(strict=False)
    return (root / ".venv-training" / "bin" / "python").resolve(strict=False)


def freeze_training_snapshot(
    project_root: str | Path,
    snapshot_root: str | Path,
) -> TrainingDatasetSnapshot:
    """Explicitly freeze the currently reviewed AnnotationProject into one immutable snapshot."""

    return TrainingDatasetSnapshotBuilder(project_root).build(snapshot_root)


def inspect_training_snapshot(snapshot_root: str | Path) -> dict[str, Any]:
    snapshot = load_training_snapshot(snapshot_root)
    return {
        "schema": "training_snapshot_product_projection_v0_1",
        "snapshot_id": snapshot.snapshot_id,
        "snapshot_hash": snapshot.snapshot_hash,
        "snapshot_root": str(snapshot.root),
        "project_id": snapshot.project_id,
        "project_revision": snapshot.project_revision,
        "project_hash": snapshot.project_hash,
        "frame_count": snapshot.frame_count,
        "annotation_count": snapshot.annotation_count,
        "split_counts": dict(snapshot.split_counts),
        "class_counts": dict(snapshot.class_counts),
        "class_names": list(snapshot.class_names),
        "source_counts": dict(snapshot.source_counts),
        "excluded_annotation_count": snapshot.excluded_annotation_count,
        "exact_duplicate_group_count": snapshot.exact_duplicate_group_count,
        "policy": snapshot.policy.to_dict(),
    }


def prepare_human_training_job(
    *,
    snapshot_root: str | Path,
    jobs_root: str | Path,
    spec: TrainingJobSpec,
    training_python: str | Path | None,
    product_project_root: str | Path,
    model_role: str = DEFAULT_TRAINING_MODEL_ROLE,
    scope: Mapping[str, Any] | None = None,
) -> ProductTrainingJob:
    """Commit one exact QUEUED job after an explicit human Start Training action."""

    snapshot = load_training_snapshot(snapshot_root)
    training_py = resolve_training_python(product_project_root, training_python)
    if not training_py.is_file():
        raise TrainingRunnerError("TRAINING_PYTHON_NOT_FOUND", str(training_py))
    backend = UltralyticsLocalTrainingBackend(training_py, project_root=product_project_root)
    # Every explicit human Start Training action is its own durable submission.
    # This preserves prior FAILED/COMPLETED evidence while allowing an exact-spec
    # retry without deleting runs or mutating the old TrainingJob.
    submission_id = "training_submission." + uuid.uuid4().hex
    prepared = TrainingRunner(backend).prepare(
        snapshot=snapshot,
        spec=spec,
        output_root=jobs_root,
        class_names=snapshot.class_names,
        model_role=model_role,
        scope=scope,
        submission_id=submission_id,
    )
    return ProductTrainingJob(
        snapshot=snapshot,
        prepared=prepared,
        training_python=training_py,
        project_root=Path(product_project_root).expanduser().resolve(strict=False),
    )


def run_human_training_job(
    job: ProductTrainingJob,
    *,
    backend: TrainingBackend | None = None,
) -> TrainingJobResult:
    """Execute the already-queued exact job through the existing TrainingRunner."""

    active_backend: TrainingBackend = backend or UltralyticsLocalTrainingBackend(
        job.training_python,
        project_root=job.project_root,
    )
    return TrainingRunner(active_backend).run_prepared(snapshot=job.snapshot, prepared=job.prepared)


def training_workflow_product_authority_facts() -> dict[str, bool]:
    return {
        "normal_user_training_workflow": True,
        "explicit_snapshot_freeze_authority": True,
        "explicit_human_training_start_authority": True,
        "explicit_model_resource_role_scope_intent_authority": True,
        "training_runner_reuse": True,
        "training_backend_implementation_authority": False,
        "product_runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_approval_authority": False,
        "observer_profile_binding_authority": False,
        "registry_mutation_authority": False,
        "automatic_model_promotion": False,
    }


__all__ = [
    "TRAINING_WORKFLOW_PRODUCT_SCHEMA",
    "TRAINING_WORKFLOW_PRODUCT_CONTRACT",
    "ProductTrainingJob",
    "resolve_training_python",
    "freeze_training_snapshot",
    "inspect_training_snapshot",
    "prepare_human_training_job",
    "run_human_training_job",
    "training_workflow_product_authority_facts",
]
