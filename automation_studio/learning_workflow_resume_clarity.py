from __future__ import annotations

"""LWX5 restart/resume selection and mutation-result clarity helpers.

This module creates no workflow truth.  Resume selection is derived from the
existing read-only LWX1 projection, and mutation reconciliation only compares
exact before/after durable lineage after an already-requested mutation.  It
never retries a mutation, never infers human judgment, and owns no Blueprint,
RuntimePlan, Runner, Capture, input, Registry, review, or admission authority.
"""

import socket
from typing import Any, Mapping

from automation_studio.learning_workflow_projection import STAGE_ORDER
from automation_studio.learning_workflow_orchestration import (
    STEP_ARM_EXISTING_HD12B_VERIFICATION,
    STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT,
)


LEARNING_WORKFLOW_RESUME_CLARITY_SCHEMA = "koyori_learning_workflow_resume_clarity_v0_1"
LEARNING_WORKFLOW_RESUME_CLARITY_CONTRACT = (
    "restart_safe_resume_selection_from_existing_lwx1_projection_exact_subject_and_first_incomplete_stage_"
    "plus_post_request_durable_mutation_reconciliation_no_automatic_retry_no_count_delta_completion_"
    "no_second_truth_store_no_semantic_judgment_no_blueprint_review_no_real_input_retry_no_admission_retry_"
    "no_blueprint_runtimeplan_runner_capture_input_registry_authority_v0_1"
)

TERMINAL_WORKFLOW_STATES = {"INSTALLED", "ADMISSION_REJECTED"}
ACTIONABLE_STAGE_STATUSES = {"PENDING_HUMAN", "READY_MECHANICAL", "REJECTED"}


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _subjects(projection: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = projection.get("subjects", []) if isinstance(projection, Mapping) else []
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def first_incomplete_stage(subject: Mapping[str, Any]) -> dict[str, Any]:
    """Return the first non-COMPLETE stage in canonical stage order.

    The result is a read-derived descriptor only.  If every stage is COMPLETE,
    the final stage is returned as a terminal resume anchor rather than inventing
    a new state.
    """

    item = _mapping(subject)
    stages = [dict(stage) for stage in list(item.get("stages", []) or []) if isinstance(stage, Mapping)]
    by_id = {str(stage.get("stage_id", "") or ""): stage for stage in stages}
    ordered = [by_id[stage_id] for stage_id in STAGE_ORDER if stage_id in by_id]
    ordered.extend(stage for stage in stages if str(stage.get("stage_id", "") or "") not in STAGE_ORDER)
    for stage in ordered:
        if str(stage.get("status", "") or "") != "COMPLETE":
            return dict(stage)
    if ordered:
        return dict(ordered[-1])
    return {}


def _subject_resume_rank(subject: Mapping[str, Any]) -> tuple[int, int, int, str]:
    item = _mapping(subject)
    workflow_state = str(item.get("workflow_state", "") or "")
    terminal = workflow_state in TERMINAL_WORKFLOW_STATES
    identity_scope = str(item.get("identity_scope", "") or "")
    created_at_ms = int(item.get("created_at_ms", 0) or 0)
    stage = first_incomplete_stage(item)
    stage_id = str(stage.get("stage_id", "") or "")
    stage_status = str(stage.get("status", "") or "")
    try:
        stage_index = STAGE_ORDER.index(stage_id)
    except ValueError:
        stage_index = len(STAGE_ORDER)
    # Fresh pre-candidate Grounding Review is the only route by which new
    # learning evidence becomes a candidate.  Prefer it over older actionable
    # candidates on a cold UI start; among multiple pending reviews, the newest
    # durable request wins deterministically.  An explicit user-selected exact
    # subject still overrides this ranking above.
    if not terminal and identity_scope == "pre_candidate_review":
        class_rank = -1
    elif terminal:
        class_rank = 3
    elif stage_status in ACTIONABLE_STAGE_STATUSES:
        class_rank = 0
    elif list(item.get("mechanical_steps_before_human_action", []) or []):
        class_rank = 0
    elif workflow_state == "ACTIVE":
        class_rank = 1
    else:
        class_rank = 2
    newest_rank = -created_at_ms if identity_scope == "pre_candidate_review" else 0
    return class_rank, stage_index, newest_rank, str(item.get("workflow_subject_id", "") or "")


def choose_learning_workflow_resume_target(
    projection: Mapping[str, Any],
    *,
    preferred_subject_id: str = "",
) -> dict[str, Any]:
    """Choose one restart-safe normal-user resume target from durable projection facts.

    A still-existing explicit user selection is preserved.  On a cold UI start,
    actionable/nonterminal subjects are preferred deterministically; no UI-local
    workflow progress is persisted or reconstructed from counters.
    """

    subjects = _subjects(projection)
    preferred = str(preferred_subject_id or "").strip()
    selected: dict[str, Any] = {}
    selection_reason = ""
    if preferred:
        matches = [item for item in subjects if str(item.get("workflow_subject_id", "") or "") == preferred]
        if len(matches) == 1:
            selected = matches[0]
            selection_reason = "preserved_explicit_subject_selection"
    if not selected and subjects:
        selected = min(subjects, key=_subject_resume_rank)
        selection_reason = "derived_restart_safe_resume_target"

    stage = first_incomplete_stage(selected)
    workflow_state = str(selected.get("workflow_state", "") or "") if selected else ""
    stage_status = str(stage.get("status", "") or "") if stage else ""
    return {
        "schema": LEARNING_WORKFLOW_RESUME_CLARITY_SCHEMA,
        "contract": LEARNING_WORKFLOW_RESUME_CLARITY_CONTRACT,
        "workflow_subject_id": str(selected.get("workflow_subject_id", "") or "") if selected else "",
        "workflow_state": workflow_state,
        "resume_stage_id": str(stage.get("stage_id", "") or "") if stage else "",
        "resume_stage_status": stage_status,
        "selection_reason": selection_reason,
        "terminal": workflow_state in TERMINAL_WORKFLOW_STATES,
        "human_authority_required": bool(stage.get("human_authority_required", False)) if stage else False,
        "mechanical_step_count": len(list(selected.get("mechanical_steps_before_human_action", []) or [])) if selected else 0,
        "derived_from_durable_projection": True,
        "persistent_resume_state_created": False,
        "count_delta_completion_used": False,
        "mutation_authority": False,
        "real_input_authority": False,
        "admission_authority": False,
    }


def is_ambiguous_learning_mutation_exception(exc: BaseException) -> bool:
    """Return True only for transport/reply failures that do not prove mutation failure."""

    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError, BrokenPipeError)):
        return True
    if isinstance(exc, OSError):
        return True
    text = f"{type(exc).__name__}: {exc}"
    # Explicit Resident rejections are authoritative failures and must not be
    # re-labelled as ambiguous transport outcomes.
    if "KOYORI_RESIDENT_CONTROL_REJECTED:" in text:
        return False
    markers = (
        "timed out",
        "timeout",
        "connection reset",
        "connection aborted",
        "broken pipe",
        "invalid control response",
    )
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


def verify_mechanical_mutation_commit(
    *,
    before_subject: Mapping[str, Any],
    after_subject: Mapping[str, Any],
    step_id: str,
) -> dict[str, Any]:
    """Verify one LWX4 mechanical commit from exact durable lineage only."""

    before = _mapping(before_subject)
    after = _mapping(after_subject)
    before_id = str(before.get("workflow_subject_id", "") or "")
    after_id = str(after.get("workflow_subject_id", "") or "")
    if not before_id or before_id != after_id:
        return {
            "committed": False,
            "reason": "EXACT_WORKFLOW_SUBJECT_IDENTITY_NOT_PRESERVED",
            "step_id": str(step_id or ""),
        }

    before_linked = _mapping(before.get("linked_durable_facts"))
    after_linked = _mapping(after.get("linked_durable_facts"))
    for key in ("source_set_hash", "proposal_id", "resolution_id"):
        before_value = str(before_linked.get(key, "") or "")
        after_value = str(after_linked.get(key, "") or "")
        if before_value and after_value and before_value != after_value:
            return {
                "committed": False,
                "reason": f"EXACT_LINEAGE_CHANGED:{key}",
                "step_id": str(step_id or ""),
            }

    remaining = {
        str(value or "")
        for value in list(after.get("mechanical_steps_before_human_action", []) or [])
        if str(value or "").strip()
    }
    if str(step_id or "") in remaining:
        return {
            "committed": False,
            "reason": "PROJECTED_MECHANICAL_STEP_STILL_PENDING",
            "step_id": str(step_id or ""),
        }

    step = str(step_id or "")
    if step == STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT:
        review_id = str(after_linked.get("review_id", "") or "").strip()
        if not review_id:
            return {"committed": False, "reason": "DR4_REVIEW_ID_NOT_OBSERVED", "step_id": step}
        return {
            "committed": True,
            "reason": "DR3_DRAFT_DURABLY_VISIBLE_THROUGH_DR4_REVIEW",
            "step_id": step,
            "durable_fact_id": review_id,
        }

    if step == STEP_ARM_EXISTING_HD12B_VERIFICATION:
        arm_id = str(after_linked.get("verification_arm_id", "") or "").strip()
        if not arm_id:
            return {"committed": False, "reason": "HD12B_ARM_ID_NOT_OBSERVED", "step_id": step}
        review_before = str(before_linked.get("review_id", "") or "")
        review_after = str(after_linked.get("review_id", "") or "")
        if review_before and review_after != review_before:
            return {"committed": False, "reason": "DR4_REVIEW_LINEAGE_CHANGED", "step_id": step}
        return {
            "committed": True,
            "reason": "HD12B_ARM_DURABLY_VISIBLE",
            "step_id": step,
            "durable_fact_id": arm_id,
        }

    return {"committed": False, "reason": "UNKNOWN_MECHANICAL_STEP", "step_id": step}


__all__ = [
    "ACTIONABLE_STAGE_STATUSES",
    "LEARNING_WORKFLOW_RESUME_CLARITY_CONTRACT",
    "LEARNING_WORKFLOW_RESUME_CLARITY_SCHEMA",
    "TERMINAL_WORKFLOW_STATES",
    "choose_learning_workflow_resume_target",
    "first_incomplete_stage",
    "is_ambiguous_learning_mutation_exception",
    "verify_mechanical_mutation_commit",
]
