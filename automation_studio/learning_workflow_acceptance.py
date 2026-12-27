from __future__ import annotations

"""Read-only LWX section-closure acceptance evaluator.

LWX6 does not create a workflow engine or a second truth store.  It evaluates
already-authoritative LWX1 projections after a human has used the normal Koyori
product surfaces.  Acceptance is exact-subject / exact-lineage based: count
changes are never used as workflow identity or completion evidence.
"""

from copy import deepcopy
from typing import Any, Mapping, Sequence

from automation_studio.learning_workflow_projection import (
    SOURCE_AMBIENT,
    SOURCE_HUMAN,
    STAGE_ORDER,
    STATUS_COMPLETE,
)


LEARNING_WORKFLOW_ACCEPTANCE_SCHEMA = "koyori_learning_workflow_section_acceptance_v0_1"
LEARNING_WORKFLOW_ACCEPTANCE_CONTRACT = (
    "read_only_lwx_section_closure_acceptance_over_existing_lwx1_projection_"
    "two_independent_exact_workflow_subjects_source_kind_independent_all_six_stages_complete_"
    "installed_library_membership_exact_durable_lineage_no_count_delta_completion_"
    "no_workflow_store_no_mutation_no_blueprint_runtimeplan_runner_capture_input_registry_or_admission_authority_v0_1"
)

REQUIRED_LINKED_DURABLE_FACTS = (
    "source_set_hash",
    "proposal_id",
    "resolution_id",
    "review_id",
    "reviewed_blueprint_sha256",
    "verification_arm_id",
    "verified_evidence_binding_id",
    "admission_id",
)


class LearningWorkflowAcceptanceError(ValueError):
    pass


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _subjects(projection: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = projection.get("subjects", []) if isinstance(projection, Mapping) else []
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _stage_map(subject: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    raw = subject.get("stages", [])
    if not isinstance(raw, list):
        return result
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        stage_id = str(item.get("stage_id", "") or "")
        if stage_id:
            result[stage_id] = dict(item)
    return result


def evaluate_learning_workflow_subject_acceptance(
    subject: Mapping[str, Any],
    *,
    expected_source_kind: str = "",
    expected_intent_family: str = "",
    baseline_subject_ids: Sequence[str] = (),
) -> dict[str, Any]:
    """Evaluate one exact durable subject without mutating product state."""

    value = dict(subject or {})
    subject_id = str(value.get("workflow_subject_id", "") or "")
    source_kind = str(value.get("source_kind", "") or "")
    semantic = _mapping(value.get("semantic_identity"))
    intent_family = str(semantic.get("intent_family", "") or "")
    stages = _stage_map(value)
    linked = _mapping(value.get("linked_durable_facts"))
    next_action = _mapping(value.get("next_human_action"))

    failures: list[str] = []
    if not subject_id:
        failures.append("WORKFLOW_SUBJECT_ID_REQUIRED")
    if str(value.get("identity_scope", "") or "") != "candidate_workflow":
        failures.append("CANDIDATE_WORKFLOW_IDENTITY_SCOPE_REQUIRED")
    baseline_set = {str(item or "") for item in baseline_subject_ids if str(item or "")}
    if subject_id and subject_id in baseline_set:
        failures.append("SUBJECT_MUST_BE_NEW_RELATIVE_TO_ACCEPTANCE_BASELINE")
    if expected_source_kind and source_kind != expected_source_kind:
        failures.append("SOURCE_KIND_MISMATCH")
    if expected_intent_family and intent_family != expected_intent_family:
        failures.append("INTENT_FAMILY_MISMATCH")

    missing_stages = [stage_id for stage_id in STAGE_ORDER if stage_id not in stages]
    if missing_stages:
        failures.append("MISSING_CANONICAL_STAGES:" + ",".join(missing_stages))
    incomplete_stages = [
        stage_id
        for stage_id in STAGE_ORDER
        if stage_id in stages and str(stages[stage_id].get("status", "") or "") != STATUS_COMPLETE
    ]
    if incomplete_stages:
        failures.append("INCOMPLETE_CANONICAL_STAGES:" + ",".join(incomplete_stages))

    if str(value.get("workflow_state", "") or "") != "INSTALLED":
        failures.append("WORKFLOW_STATE_NOT_INSTALLED")
    if str(next_action.get("action_id", "") or "") not in {"", "none"}:
        failures.append("NEXT_HUMAN_ACTION_REMAINS")
    if list(value.get("mechanical_steps_before_human_action", []) or []):
        failures.append("MECHANICAL_STEPS_REMAIN")
    if list(value.get("blocking_reasons", []) or []):
        failures.append("BLOCKERS_REMAIN")

    missing_lineage: list[str] = []
    for field in REQUIRED_LINKED_DURABLE_FACTS:
        raw = str(linked.get(field, "") or "")
        if field in {"source_set_hash", "reviewed_blueprint_sha256"}:
            if not raw.startswith("sha256:"):
                missing_lineage.append(field)
        elif not raw:
            missing_lineage.append(field)
    if missing_lineage:
        failures.append("DURABLE_LINEAGE_INCOMPLETE:" + ",".join(missing_lineage))

    return {
        "schema": LEARNING_WORKFLOW_ACCEPTANCE_SCHEMA,
        "contract": LEARNING_WORKFLOW_ACCEPTANCE_CONTRACT,
        "ok": not failures,
        "workflow_subject_id": subject_id,
        "source_kind": source_kind,
        "intent_family": intent_family,
        "workflow_state": str(value.get("workflow_state", "") or ""),
        "canonical_stage_order": list(STAGE_ORDER),
        "completed_stage_ids": [
            stage_id
            for stage_id in STAGE_ORDER
            if stage_id in stages and str(stages[stage_id].get("status", "") or "") == STATUS_COMPLETE
        ],
        "linked_durable_facts": deepcopy(linked),
        "failures": failures,
        "exact_subject_identity_used": True,
        "exact_durable_lineage_used": True,
        "count_delta_completion_used": False,
        "workflow_truth_store_created": False,
        "mutation_authority": False,
        "blueprint_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "registry_mutation_authority": False,
        "admission_authority": False,
    }


def find_new_exact_subject(
    projection: Mapping[str, Any],
    *,
    baseline_subject_ids: Sequence[str],
    expected_source_kind: str,
    expected_intent_family: str,
) -> dict[str, Any]:
    baseline_set = {str(item or "") for item in baseline_subject_ids if str(item or "")}
    matches: list[dict[str, Any]] = []
    for subject in _subjects(projection):
        subject_id = str(subject.get("workflow_subject_id", "") or "")
        if not subject_id or subject_id in baseline_set:
            continue
        if str(subject.get("source_kind", "") or "") != str(expected_source_kind or ""):
            continue
        semantic = _mapping(subject.get("semantic_identity"))
        if str(semantic.get("intent_family", "") or "") != str(expected_intent_family or ""):
            continue
        matches.append(subject)
    if not matches:
        return {}
    if len(matches) > 1:
        raise LearningWorkflowAcceptanceError(
            "LWX6_EXACT_SUBJECT_AMBIGUOUS:" + ",".join(
                sorted(str(item.get("workflow_subject_id", "") or "") for item in matches)
            )
        )
    return matches[0]


def evaluate_learning_workflow_pair_acceptance(
    projection: Mapping[str, Any],
    *,
    baseline_subject_ids: Sequence[str],
    human_intent_family: str,
    ambient_intent_family: str,
) -> dict[str, Any]:
    """Close LWX only when two independent exact subjects complete the same shape."""

    human = find_new_exact_subject(
        projection,
        baseline_subject_ids=baseline_subject_ids,
        expected_source_kind=SOURCE_HUMAN,
        expected_intent_family=human_intent_family,
    )
    ambient = find_new_exact_subject(
        projection,
        baseline_subject_ids=baseline_subject_ids,
        expected_source_kind=SOURCE_AMBIENT,
        expected_intent_family=ambient_intent_family,
    )
    failures: list[str] = []
    if not human:
        failures.append("NEW_HUMAN_DEMONSTRATION_SUBJECT_NOT_FOUND")
    if not ambient:
        failures.append("NEW_AMBIENT_LEARNING_SUBJECT_NOT_FOUND")

    human_eval = evaluate_learning_workflow_subject_acceptance(
        human,
        expected_source_kind=SOURCE_HUMAN,
        expected_intent_family=human_intent_family,
        baseline_subject_ids=baseline_subject_ids,
    ) if human else {}
    ambient_eval = evaluate_learning_workflow_subject_acceptance(
        ambient,
        expected_source_kind=SOURCE_AMBIENT,
        expected_intent_family=ambient_intent_family,
        baseline_subject_ids=baseline_subject_ids,
    ) if ambient else {}
    if human_eval and not bool(human_eval.get("ok", False)):
        failures.append("HUMAN_SUBJECT_NOT_ACCEPTED")
    if ambient_eval and not bool(ambient_eval.get("ok", False)):
        failures.append("AMBIENT_SUBJECT_NOT_ACCEPTED")

    human_id = str(human_eval.get("workflow_subject_id", "") or "") if human_eval else ""
    ambient_id = str(ambient_eval.get("workflow_subject_id", "") or "") if ambient_eval else ""
    if human_id and ambient_id and human_id == ambient_id:
        failures.append("INDEPENDENT_SUBJECT_IDS_REQUIRED")
    if human_intent_family == ambient_intent_family:
        failures.append("INDEPENDENT_SEMANTIC_INTENTS_REQUIRED")

    facet_health = _mapping(projection.get("facet_health"))
    failed_facets = [
        str(name)
        for name, raw in facet_health.items()
        if isinstance(raw, Mapping) and not bool(raw.get("ok", False))
    ]
    if failed_facets:
        failures.append("READ_FACETS_FAILED:" + ",".join(sorted(failed_facets)))

    return {
        "schema": LEARNING_WORKFLOW_ACCEPTANCE_SCHEMA,
        "contract": LEARNING_WORKFLOW_ACCEPTANCE_CONTRACT,
        "ok": not failures,
        "human_demonstration": human_eval,
        "ambient_learning": ambient_eval,
        "failures": failures,
        "independent_subject_ids": bool(human_id and ambient_id and human_id != ambient_id),
        "independent_source_kinds": bool(
            human_eval.get("source_kind") == SOURCE_HUMAN
            and ambient_eval.get("source_kind") == SOURCE_AMBIENT
        ) if human_eval and ambient_eval else False,
        "same_canonical_stage_shape": bool(
            human_eval.get("canonical_stage_order") == ambient_eval.get("canonical_stage_order") == list(STAGE_ORDER)
        ) if human_eval and ambient_eval else False,
        "all_six_stages_complete": bool(
            len(human_eval.get("completed_stage_ids", [])) == len(STAGE_ORDER)
            and len(ambient_eval.get("completed_stage_ids", [])) == len(STAGE_ORDER)
        ) if human_eval and ambient_eval else False,
        "exact_subject_identity_used": True,
        "exact_durable_lineage_used": True,
        "count_delta_completion_used": False,
        "workflow_truth_store_created": False,
        "mutation_authority": False,
        "blueprint_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "registry_mutation_authority": False,
        "admission_authority": False,
    }


__all__ = [
    "LEARNING_WORKFLOW_ACCEPTANCE_SCHEMA",
    "LEARNING_WORKFLOW_ACCEPTANCE_CONTRACT",
    "LearningWorkflowAcceptanceError",
    "REQUIRED_LINKED_DURABLE_FACTS",
    "evaluate_learning_workflow_subject_acceptance",
    "find_new_exact_subject",
    "evaluate_learning_workflow_pair_acceptance",
]
