from __future__ import annotations

"""Source-neutral Training Workbench ingress for verified correction review.

This is a consumer-owned ingress, not a Guided Teaching authority.  It accepts
one already-verified, explicitly admitted correction provenance envelope and
queues a deterministic pending HardSample in the existing Layer 5A
AnnotationProject.  It never changes annotation truth, freezes a dataset
snapshot, starts training, approves a model, binds an observer, or touches the
product RuntimePlan / Runner / Input path.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping

from automation_studio.training_dataset_project import (
    AnnotationProjectStore,
    TrainingDatasetProjectError,
)


TRAINING_VERIFIED_CORRECTION_REVIEW_INGRESS_SCHEMA = (
    "training_verified_correction_review_ingress_v0_1"
)
TRAINING_VERIFIED_CORRECTION_REVIEW_INGRESS_CONTRACT = (
    "source_neutral_exact_verified_correction_provenance_to_existing_layer5a_annotation_project_pending_"
    "hard_sample_review_ingress_only_no_annotation_truth_mutation_no_dataset_snapshot_no_training_job_no_model_"
    "approval_no_observer_binding_no_runtimeplan_no_runner_no_input_no_capture_no_automatic_promotion_v0_1"
)

SOURCE_KIND_GUIDED_TEACHING = "guided_teaching_verified_feedback"
REASON_VERIFIED_CORRECTION_REVIEW = "verified_correction_review_candidate"
FAILURE_REASON_VERIFIED_HUMAN_CORRECTION = "verified_human_correction_candidate_for_training_review"
MAX_PROVENANCE_JSON_BYTES = 128 * 1024


class TrainingVerifiedCorrectionReviewIngressError(ValueError):
    pass


def _text(value: Any, *, code: str, max_chars: int = 2048) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise TrainingVerifiedCorrectionReviewIngressError(code)
    return result


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _semantic_hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _bounded_mapping(value: Mapping[str, Any] | None) -> dict[str, Any]:
    payload = deepcopy(dict(value or {}))
    try:
        raw = _canonical_json(payload).encode("utf-8")
    except Exception as exc:
        raise TrainingVerifiedCorrectionReviewIngressError(
            "TRAINING_VERIFIED_CORRECTION_PROVENANCE_INVALID"
        ) from exc
    if len(raw) > MAX_PROVENANCE_JSON_BYTES:
        raise TrainingVerifiedCorrectionReviewIngressError(
            "TRAINING_VERIFIED_CORRECTION_PROVENANCE_TOO_LARGE"
        )
    return payload


def _hard_sample_id(
    *,
    project_id: str,
    frame_id: str,
    annotation_id: str,
    source_kind: str,
    source_ref: str,
) -> str:
    identity = {
        "project_id": project_id,
        "frame_id": frame_id,
        "annotation_id": annotation_id,
        "source_kind": source_kind,
        "source_ref": source_ref,
    }
    return "hard_sample.verified_correction." + _semantic_hash(identity)[7:39]


class TrainingVerifiedCorrectionReviewIngressService:
    """Queue one deterministic pending HardSample in an existing project."""

    def status(self) -> dict[str, Any]:
        return {
            "schema": TRAINING_VERIFIED_CORRECTION_REVIEW_INGRESS_SCHEMA,
            "contract": TRAINING_VERIFIED_CORRECTION_REVIEW_INGRESS_CONTRACT,
            "available": True,
            "source_neutral": True,
            "existing_annotation_project_required": True,
            "pending_hard_sample_review_ingress_authority": True,
            "annotation_truth_mutation_authority": False,
            "dataset_snapshot_authority": False,
            "training_job_authority": False,
            "model_approval_authority": False,
            "observer_profile_binding_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "automatic_promotion_authority": False,
        }

    def submit(
        self,
        *,
        project_root: str | Path,
        frame_id: str,
        annotation_id: str,
        source_kind: str,
        source_ref: str,
        provenance: Mapping[str, Any] | None = None,
        expected_project_revision: int | None = None,
    ) -> dict[str, Any]:
        root = Path(project_root).expanduser().resolve(strict=False)
        frame_id = _text(frame_id, code="TRAINING_VERIFIED_CORRECTION_FRAME_ID_REQUIRED")
        annotation_id = _text(
            annotation_id,
            code="TRAINING_VERIFIED_CORRECTION_ANNOTATION_ID_REQUIRED",
        )
        source_kind = _text(source_kind, code="TRAINING_VERIFIED_CORRECTION_SOURCE_KIND_REQUIRED")
        source_ref = _text(source_ref, code="TRAINING_VERIFIED_CORRECTION_SOURCE_REF_REQUIRED")
        metadata_provenance = _bounded_mapping(provenance)
        if expected_project_revision is not None:
            if (
                isinstance(expected_project_revision, bool)
                or not isinstance(expected_project_revision, int)
                or expected_project_revision < 0
            ):
                raise TrainingVerifiedCorrectionReviewIngressError(
                    "TRAINING_VERIFIED_CORRECTION_EXPECTED_PROJECT_REVISION_INVALID"
                )

        store = AnnotationProjectStore(root)
        try:
            project = store.load(verify_frame_files=True)
        except TrainingDatasetProjectError as exc:
            raise TrainingVerifiedCorrectionReviewIngressError(
                "TRAINING_VERIFIED_CORRECTION_PROJECT_UNAVAILABLE"
            ) from exc

        if expected_project_revision is not None and project.revision != expected_project_revision:
            raise TrainingVerifiedCorrectionReviewIngressError(
                "TRAINING_VERIFIED_CORRECTION_PROJECT_REVISION_CONFLICT"
            )
        frame = next((item for item in project.frames if item.frame_id == frame_id), None)
        if frame is None:
            raise TrainingVerifiedCorrectionReviewIngressError(
                "TRAINING_VERIFIED_CORRECTION_FRAME_NOT_FOUND"
            )
        annotation = next(
            (item for item in project.annotations if item.annotation_id == annotation_id),
            None,
        )
        if annotation is None:
            raise TrainingVerifiedCorrectionReviewIngressError(
                "TRAINING_VERIFIED_CORRECTION_ANNOTATION_NOT_FOUND"
            )
        if annotation.frame_id != frame_id:
            raise TrainingVerifiedCorrectionReviewIngressError(
                "TRAINING_VERIFIED_CORRECTION_ANNOTATION_FRAME_MISMATCH"
            )
        if annotation.review_status != "confirmed":
            raise TrainingVerifiedCorrectionReviewIngressError(
                "TRAINING_VERIFIED_CORRECTION_ANNOTATION_NOT_CONFIRMED"
            )

        hard_sample_id = _hard_sample_id(
            project_id=project.project_id,
            frame_id=frame_id,
            annotation_id=annotation_id,
            source_kind=source_kind,
            source_ref=source_ref,
        )
        existing = next(
            (item for item in project.hard_samples if item.hard_sample_id == hard_sample_id),
            None,
        )
        metadata = {
            "source_kind": source_kind,
            "source_ref": source_ref,
            "verified_correction": True,
            "human_review_required": True,
            "source_provenance": metadata_provenance,
        }
        try:
            sample = store.add_hard_sample(
                frame_id=frame_id,
                reason=REASON_VERIFIED_CORRECTION_REVIEW,
                annotation_ids=(annotation_id,),
                review_status="pending",
                failure_reason=FAILURE_REASON_VERIFIED_HUMAN_CORRECTION,
                metadata=metadata,
                hard_sample_id=hard_sample_id,
                expected_revision=project.revision,
            )
        except TrainingDatasetProjectError as exc:
            raise TrainingVerifiedCorrectionReviewIngressError(
                "TRAINING_VERIFIED_CORRECTION_INGRESS_COMMIT_FAILED"
            ) from exc

        after = store.load(verify_frame_files=True)
        changed = existing is None
        return {
            **self.status(),
            "ok": True,
            "changed": changed,
            "idempotent": not changed,
            "project_root": str(root),
            "project_id": after.project_id,
            "project_revision_before": int(project.revision),
            "project_revision_after": int(after.revision),
            "project_hash_after": after.project_hash,
            "frame_id": frame_id,
            "annotation_id": annotation_id,
            "hard_sample_id": sample.hard_sample_id,
            "hard_sample_review_status": sample.review_status,
            "training_workbench_review_queue_mutated": changed,
            "annotation_truth_mutated": False,
            "dataset_snapshot_mutated": False,
            "training_job_started": False,
            "model_approved": False,
            "observer_profile_bound": False,
            "automatic_promotion_performed": False,
        }


__all__ = [
    "TRAINING_VERIFIED_CORRECTION_REVIEW_INGRESS_SCHEMA",
    "TRAINING_VERIFIED_CORRECTION_REVIEW_INGRESS_CONTRACT",
    "SOURCE_KIND_GUIDED_TEACHING",
    "REASON_VERIFIED_CORRECTION_REVIEW",
    "FAILURE_REASON_VERIFIED_HUMAN_CORRECTION",
    "TrainingVerifiedCorrectionReviewIngressError",
    "TrainingVerifiedCorrectionReviewIngressService",
]
