from __future__ import annotations

"""LWX4 safe orchestration for deterministic learning-workflow plumbing.

This module plans only the mechanical steps already projected by LWX1.  It does
not discover new workflow truth, infer human judgments, approve/reject anything,
run a Blueprint, install a capability, or create an alternate execution path.
The Desktop Shell controller remains a thin consumer of existing Resident typed
controls and re-reads the authoritative projection after every mechanical step.
"""

import hashlib
import os
from pathlib import Path
import re
from typing import Any, Mapping


LEARNING_WORKFLOW_ORCHESTRATION_SCHEMA = "koyori_learning_workflow_orchestration_v0_1"
GENERATED_BLUEPRINT_ROOT_ENV = "AUTOMATION_STUDIO_GENERATED_BLUEPRINT_ROOT"
LEARNING_WORKFLOW_ORCHESTRATION_CONTRACT = (
    "safe_exact_subject_mechanical_preparation_over_existing_lwx1_projection_and_existing_resident_"
    "typed_controls_deterministic_draft_path_exact_lineage_refresh_after_each_step_no_count_delta_"
    "no_semantic_judgment_no_blueprint_review_no_real_input_run_no_admission_no_second_truth_store_"
    "no_runtimeplan_runner_capture_input_registry_authority_v0_1"
)

STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT = "materialize_normal_blueprint_draft"
STEP_ARM_EXISTING_HD12B_VERIFICATION = "arm_existing_hd12b_verification"
ALLOWED_MECHANICAL_STEPS = (
    STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT,
    STEP_ARM_EXISTING_HD12B_VERIFICATION,
)


class LearningWorkflowOrchestrationError(RuntimeError):
    pass


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _subjects(projection: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = projection.get("subjects", []) if isinstance(projection, Mapping) else []
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def exact_workflow_subject(projection: Mapping[str, Any], workflow_subject_id: str) -> dict[str, Any]:
    subject_id = str(workflow_subject_id or "").strip()
    if not subject_id:
        raise LearningWorkflowOrchestrationError("LWX4_WORKFLOW_SUBJECT_ID_REQUIRED")
    matches = [
        item
        for item in _subjects(projection)
        if str(item.get("workflow_subject_id", "") or "") == subject_id
    ]
    if len(matches) != 1:
        raise LearningWorkflowOrchestrationError(
            "LWX4_WORKFLOW_SUBJECT_EXACT_IDENTITY_NOT_UNIQUE"
        )
    return matches[0]


def _safe_slug(value: str) -> str:
    text = re.sub(r"[^0-9A-Za-z._-]+", "_", str(value or "").strip()).strip("._-")
    return text or "learned_action"


def deterministic_workflow_draft_path(
    project_root: str | Path,
    subject: Mapping[str, Any],
) -> Path:
    """Return a stable new-draft location derived only from durable subject identity.

    Existing files are intentionally *not* silently reused.  The caller must fail
    closed if the deterministic path already exists while the projection still says
    no DR4 review exists; LWX5 handles ambiguous mutation-result recovery semantics.
    """

    item = _mapping(subject)
    semantic = _mapping(item.get("semantic_identity"))
    linked = _mapping(item.get("linked_durable_facts"))
    intent = _safe_slug(str(semantic.get("intent_family", "") or ""))
    identity_material = "|".join(
        (
            str(item.get("workflow_subject_id", "") or ""),
            str(linked.get("source_set_hash", "") or ""),
            str(linked.get("proposal_id", "") or ""),
            str(linked.get("resolution_id", "") or ""),
        )
    ).encode("utf-8")
    suffix = hashlib.sha256(identity_material).hexdigest()[:12]
    configured_root = str(os.environ.get(GENERATED_BLUEPRINT_ROOT_ENV, "") or "").strip()
    draft_root = (
        Path(configured_root).expanduser().resolve(strict=False)
        if configured_root
        else Path(project_root).expanduser().resolve(strict=False) / "generated_blueprints"
    )
    return draft_root / f"{intent}.lwx.{suffix}.blueprint_v2.json"


def build_learning_workflow_mechanical_plan(
    projection: Mapping[str, Any],
    *,
    workflow_subject_id: str,
    project_root: str | Path,
) -> dict[str, Any]:
    """Build an allowlisted exact-lineage mechanical plan from the LWX1 projection."""

    subject = exact_workflow_subject(projection, workflow_subject_id)
    raw_steps = [
        str(value or "").strip()
        for value in list(subject.get("mechanical_steps_before_human_action", []) or [])
        if str(value or "").strip()
    ]
    unknown = [step for step in raw_steps if step not in ALLOWED_MECHANICAL_STEPS]
    if unknown:
        raise LearningWorkflowOrchestrationError(
            "LWX4_UNKNOWN_MECHANICAL_STEP_FAIL_CLOSED:" + ",".join(unknown)
        )

    linked = _mapping(subject.get("linked_durable_facts"))
    source_kind = str(subject.get("source_kind", "") or "")
    planned: list[dict[str, Any]] = []

    for step_id in raw_steps:
        if step_id == STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT:
            if source_kind != "human_demonstration":
                raise LearningWorkflowOrchestrationError(
                    "LWX4_AMBIENT_CAUSAL_REALIZATION_REQUIRES_EXPLICIT_HUMAN_CORRECTION"
                )
            resolution_id = str(linked.get("resolution_id", "") or "").strip()
            source_set_hash = str(linked.get("source_set_hash", "") or "").strip()
            review_id = str(linked.get("review_id", "") or "").strip()
            if not resolution_id or not source_set_hash:
                raise LearningWorkflowOrchestrationError(
                    "LWX4_DRAFT_EXACT_GROUNDING_LINEAGE_REQUIRED"
                )
            if review_id:
                raise LearningWorkflowOrchestrationError(
                    "LWX4_DRAFT_ALREADY_HAS_REVIEW_FAIL_CLOSED"
                )
            planned.append(
                {
                    "step_id": step_id,
                    "source_set_hash": source_set_hash,
                    "resolution_id": resolution_id,
                    "target_path": deterministic_workflow_draft_path(project_root, subject).as_posix(),
                    "authority_class": "mechanical_existing_typed_control",
                }
            )
            continue

        if step_id == STEP_ARM_EXISTING_HD12B_VERIFICATION:
            review_id = str(linked.get("review_id", "") or "").strip()
            arm_id = str(linked.get("verification_arm_id", "") or "").strip()
            if not review_id:
                raise LearningWorkflowOrchestrationError(
                    "LWX4_VERIFICATION_ARM_EXACT_DR4_REVIEW_REQUIRED"
                )
            if arm_id:
                raise LearningWorkflowOrchestrationError(
                    "LWX4_VERIFICATION_ALREADY_ARMED_FAIL_CLOSED"
                )
            blueprint_stage = next(
                (
                    dict(stage)
                    for stage in list(subject.get("stages", []) or [])
                    if isinstance(stage, Mapping)
                    and str(stage.get("stage_id", "") or "") == "blueprint_review"
                ),
                {},
            )
            if str(blueprint_stage.get("status", "") or "") != "COMPLETE":
                raise LearningWorkflowOrchestrationError(
                    "LWX4_VERIFICATION_ARM_REQUIRES_EXPLICITLY_APPROVED_BLUEPRINT"
                )
            planned.append(
                {
                    "step_id": step_id,
                    "review_id": review_id,
                    "blueprint_path": str(
                        _mapping(blueprint_stage.get("details")).get("target_path", "") or ""
                    ),
                    "authority_class": "mechanical_existing_typed_control",
                }
            )

    return {
        "schema": LEARNING_WORKFLOW_ORCHESTRATION_SCHEMA,
        "contract": LEARNING_WORKFLOW_ORCHESTRATION_CONTRACT,
        "workflow_subject_id": str(subject.get("workflow_subject_id", "") or ""),
        "source_kind": source_kind,
        "steps": planned,
        "step_count": len(planned),
        "next_human_action": dict(subject.get("next_human_action", {}) or {}),
        "workflow_truth_store_created": False,
        "semantic_judgment_authority": False,
        "blueprint_review_authority": False,
        "real_input_run_authority": False,
        "admission_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "registry_mutation_authority": False,
    }


__all__ = [
    "ALLOWED_MECHANICAL_STEPS",
    "LEARNING_WORKFLOW_ORCHESTRATION_CONTRACT",
    "LEARNING_WORKFLOW_ORCHESTRATION_SCHEMA",
    "GENERATED_BLUEPRINT_ROOT_ENV",
    "LearningWorkflowOrchestrationError",
    "STEP_ARM_EXISTING_HD12B_VERIFICATION",
    "STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT",
    "build_learning_workflow_mechanical_plan",
    "deterministic_workflow_draft_path",
    "exact_workflow_subject",
]
