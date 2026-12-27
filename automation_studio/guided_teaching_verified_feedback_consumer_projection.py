from __future__ import annotations

"""GTL1 read-only consumer projection for durable Guided Teaching feedback.

GTL1 does not admit, materialize, promote, dispatch, or mutate anything.  It
reads the already-durable GT6 feedback record and projects, per exact candidate,
which existing product authority would eventually consume it, whether the
source evidence is sufficient to prepare a review payload, and which explicit
source-neutral adapter/review boundary is still missing.

This intentionally keeps source-specific learning routes (notably HD12C) from
being reused as if Guided Teaching feedback were Human Demonstration evidence.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Callable, Mapping

from automation_studio.guided_teaching_verified_learning_feedback import (
    CANDIDATE_LEARNED_CAPABILITY,
    CANDIDATE_STRATEGY,
    CANDIDATE_TRAINING_CORRECTION,
    CANDIDATE_VISUAL_EXEMPLAR,
    GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
    GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA,
    TARGET_EXEMPLAR_RESOURCE,
    TARGET_LEARNED_CAPABILITY,
    TARGET_STRATEGY_MEMORY,
    TARGET_TRAINING_WORKBENCH,
)
from automation_studio.learned_capability_package_admission import (
    LEARNED_CAPABILITY_ADMISSION_CONTRACT,
)
from automation_studio.resident_learned_capability_admission_installation import (
    RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT,
)
from automation_studio.strategy_memory import VERIFIED_STRATEGY_MEMORY_CONTRACT
from automation_studio.training_workflow_product import TRAINING_WORKFLOW_PRODUCT_CONTRACT


GUIDED_TEACHING_VERIFIED_FEEDBACK_CONSUMER_PROJECTION_SCHEMA = (
    "guided_teaching_verified_feedback_consumer_projection_v0_1"
)
GUIDED_TEACHING_VERIFIED_FEEDBACK_CONSUMER_PROJECTION_CONTRACT = (
    "readonly_exact_gt6_feedback_candidate_to_existing_downstream_consumer_contract_and_source_neutral_"
    "review_route_readiness_projection_no_review_decision_no_materialization_no_dataset_resource_strategy_"
    "capability_blueprint_runtimeplan_runner_input_shell_mcp_mutation_or_automatic_promotion_v0_1"
)

CONSUMER_VISUAL_EXEMPLAR = "visual_exemplar_resource_review"
CONSUMER_TRAINING_WORKBENCH = "training_workbench_verified_correction_review"
CONSUMER_STRATEGY_MEMORY = "verified_strategy_memory_review"
CONSUMER_LEARNED_CAPABILITY = "source_neutral_learned_capability_admission_review"

ROUTE_VISUAL_EXEMPLAR = "explicit_exemplar_or_template_resource_review_adapter"
ROUTE_TRAINING_WORKBENCH = "explicit_training_workbench_verified_correction_review_adapter"
ROUTE_STRATEGY_MEMORY = "verified_strategy_episode_review_adapter"
ROUTE_LEARNED_CAPABILITY = "source_neutral_learned_capability_admission_adapter"

READY_FOR_EXPLICIT_REVIEW_ADAPTER = "READY_FOR_EXPLICIT_REVIEW_ADAPTER"
BLOCKED_SOURCE_EVIDENCE_INCOMPLETE = "BLOCKED_SOURCE_EVIDENCE_INCOMPLETE"
BLOCKED_TARGET_CONSUMER_UNAVAILABLE = "BLOCKED_TARGET_CONSUMER_UNAVAILABLE"
BLOCKED_SOURCE_NEUTRAL_REVIEW_ADAPTER_MISSING = "BLOCKED_SOURCE_NEUTRAL_REVIEW_ADAPTER_MISSING"

StatusProvider = Callable[[], Mapping[str, Any]]
RecentFeedbackProvider = Callable[[int], Mapping[str, Any]]


class GuidedTeachingVerifiedFeedbackConsumerProjectionError(ValueError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _semantic_hash(value: Mapping[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "projection_hash"}
    return "sha256:" + sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _mapping(value: Any) -> dict[str, Any]:
    return deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _safe_status(provider: StatusProvider | None) -> dict[str, Any]:
    if provider is None:
        return {"available": False, "reason": "CONSUMER_STATUS_PROVIDER_NOT_WIRED"}
    try:
        payload = _mapping(provider())
    except Exception as exc:
        return {"available": False, "reason": f"CONSUMER_STATUS_UNAVAILABLE:{type(exc).__name__}"}
    available = bool(payload.get("available", True))
    reason = _text(payload.get("reason") or payload.get("last_error"))
    return {
        "available": available,
        "reason": reason,
        "schema": _text(payload.get("schema")),
        "contract": _text(payload.get("contract")),
        "revision": payload.get("revision", payload.get("repository_revision", "")),
    }


def _descriptor(candidate_kind: str) -> dict[str, Any]:
    table = {
        CANDIDATE_VISUAL_EXEMPLAR: {
            "target_authority": TARGET_EXEMPLAR_RESOURCE,
            "consumer_kind": CONSUMER_VISUAL_EXEMPLAR,
            "consumer_contract": "formal_resource_authoring_review_boundary",
            "admission_route": ROUTE_VISUAL_EXEMPLAR,
            "existing_source_specific_route": "",
            "existing_source_specific_route_reuse_allowed": False,
        },
        CANDIDATE_TRAINING_CORRECTION: {
            "target_authority": TARGET_TRAINING_WORKBENCH,
            "consumer_kind": CONSUMER_TRAINING_WORKBENCH,
            "consumer_contract": TRAINING_WORKFLOW_PRODUCT_CONTRACT,
            "admission_route": ROUTE_TRAINING_WORKBENCH,
            "existing_source_specific_route": "",
            "existing_source_specific_route_reuse_allowed": False,
        },
        CANDIDATE_STRATEGY: {
            "target_authority": TARGET_STRATEGY_MEMORY,
            "consumer_kind": CONSUMER_STRATEGY_MEMORY,
            "consumer_contract": VERIFIED_STRATEGY_MEMORY_CONTRACT,
            "admission_route": ROUTE_STRATEGY_MEMORY,
            "existing_source_specific_route": "",
            "existing_source_specific_route_reuse_allowed": False,
        },
        CANDIDATE_LEARNED_CAPABILITY: {
            "target_authority": TARGET_LEARNED_CAPABILITY,
            "consumer_kind": CONSUMER_LEARNED_CAPABILITY,
            "consumer_contract": LEARNED_CAPABILITY_ADMISSION_CONTRACT,
            "admission_route": ROUTE_LEARNED_CAPABILITY,
            "existing_source_specific_route": RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT,
            "existing_source_specific_route_reuse_allowed": False,
        },
    }
    if candidate_kind not in table:
        raise GuidedTeachingVerifiedFeedbackConsumerProjectionError(
            f"GTL1_CANDIDATE_KIND_UNSUPPORTED:{candidate_kind}"
        )
    return deepcopy(table[candidate_kind])


def _source_readiness(record: Mapping[str, Any], candidate_kind: str) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    refs = [str(item).strip() for item in list(record.get("source_refs", []) or []) if str(item).strip()]
    visual = _mapping(record.get("visual_verification"))
    action = _mapping(record.get("action_verification"))
    run = _mapping(action.get("run"))

    if not refs:
        reasons.append("GTL1_SOURCE_REFS_REQUIRED")
    if visual.get("verified") is not True:
        reasons.append("GTL1_VERIFIED_VISUAL_EVIDENCE_REQUIRED")

    if candidate_kind in {CANDIDATE_STRATEGY, CANDIDATE_LEARNED_CAPABILITY}:
        from automation_studio.guided_teaching_verified_learning_feedback import verified_action_learning_eligible
        if not verified_action_learning_eligible(action):
            reasons.append("GTL1_CANONICAL_TERMINAL_CAUSAL_RELEASE_REQUIRED")
        if action.get("present") is not True:
            reasons.append("GTL1_VERIFIED_ACTION_REQUIRED")
        if action.get("semantic_effect_verified") is not True:
            reasons.append("GTL1_VERIFIED_SEMANTIC_EFFECT_REQUIRED")
        if run.get("canonical_product_service") is not True or run.get("unique_runner") is not True:
            reasons.append("GTL1_CANONICAL_UNIQUE_RUN_PROVENANCE_REQUIRED")
        if run.get("second_runner") is not False:
            reasons.append("GTL1_SECOND_RUNNER_PROVENANCE_INVALID")
        if not _text(run.get("blueprint_path")):
            reasons.append("GTL1_NORMAL_SAVED_BLUEPRINT_PROVENANCE_REQUIRED")

    return not reasons, reasons


class GuidedTeachingVerifiedFeedbackConsumerProjectionService:
    """Pure GTL1 product projection; owns no downstream truth or execution authority."""

    def __init__(
        self,
        *,
        recent_feedback: RecentFeedbackProvider,
        consumer_status_providers: Mapping[str, StatusProvider] | None = None,
        review_adapter_status_providers: Mapping[str, StatusProvider] | None = None,
    ) -> None:
        if not callable(recent_feedback):
            raise GuidedTeachingVerifiedFeedbackConsumerProjectionError("GTL1_RECENT_FEEDBACK_PROVIDER_REQUIRED")
        self._recent_feedback = recent_feedback
        self._status_providers = dict(consumer_status_providers or {})
        self._review_adapter_status_providers = dict(review_adapter_status_providers or {})

    def register_review_adapter_status_provider(
        self,
        consumer_kind: str,
        provider: StatusProvider,
    ) -> None:
        key = _text(consumer_kind)
        if not key or not callable(provider):
            raise GuidedTeachingVerifiedFeedbackConsumerProjectionError(
                "GTL1_REVIEW_ADAPTER_STATUS_PROVIDER_INVALID"
            )
        self._review_adapter_status_providers[key] = provider

    def status(self) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_VERIFIED_FEEDBACK_CONSUMER_PROJECTION_SCHEMA,
            "contract": GUIDED_TEACHING_VERIFIED_FEEDBACK_CONSUMER_PROJECTION_CONTRACT,
            "available": True,
            "read_only": True,
            "exact_gt6_feedback_required": True,
            "source_neutral_projection": True,
            "review_decision_authority": False,
            "consumer_dispatch_authority": False,
            "training_dataset_mutation_authority": False,
            "resource_mutation_authority": False,
            "strategy_memory_mutation_authority": False,
            "learned_capability_mutation_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "automatic_promotion_authority": False,
        }

    def snapshot(self, *, feedback_id: str = "", candidate_id: str = "") -> dict[str, Any]:
        feedback_id = _text(feedback_id)
        candidate_id = _text(candidate_id)
        try:
            recent = _mapping(self._recent_feedback(1000))
        except Exception as exc:
            return {
                **self.status(),
                "available": False,
                "found": False,
                "reason": f"GTL1_DURABLE_FEEDBACK_UNAVAILABLE:{type(exc).__name__}",
                "feedback_id": feedback_id,
                "candidate_id": candidate_id,
                "candidate_projections": [],
            }
        records = [dict(item) for item in list(recent.get("records", []) or []) if isinstance(item, Mapping)]
        matches: list[dict[str, Any]] = []
        for record in records:
            if record.get("schema") != GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA:
                continue
            if record.get("contract") != GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT:
                continue
            if feedback_id and _text(record.get("feedback_id")) != feedback_id:
                continue
            if candidate_id:
                ids = {_text(item.get("candidate_id")) for item in list(record.get("candidates", []) or []) if isinstance(item, Mapping)}
                if candidate_id not in ids:
                    continue
            matches.append(record)
        if not matches:
            return {
                **self.status(),
                "found": False,
                "reason": "GTL1_VERIFIED_FEEDBACK_NOT_FOUND",
                "feedback_id": feedback_id,
                "candidate_id": candidate_id,
                "candidate_projections": [],
            }
        if feedback_id or candidate_id:
            if len(matches) != 1:
                raise GuidedTeachingVerifiedFeedbackConsumerProjectionError("GTL1_VERIFIED_FEEDBACK_AMBIGUOUS")
            record = matches[0]
        else:
            record = matches[-1]

        projections: list[dict[str, Any]] = []
        for raw in list(record.get("candidates", []) or []):
            if not isinstance(raw, Mapping):
                continue
            candidate = deepcopy(dict(raw))
            if candidate_id and _text(candidate.get("candidate_id")) != candidate_id:
                continue
            kind = _text(candidate.get("candidate_kind"))
            descriptor = _descriptor(kind)
            if _text(candidate.get("target_authority")) != descriptor["target_authority"]:
                raise GuidedTeachingVerifiedFeedbackConsumerProjectionError(
                    f"GTL1_CANDIDATE_TARGET_AUTHORITY_MISMATCH:{kind}"
                )
            if _text(candidate.get("source_feedback_id")) != _text(record.get("feedback_id")):
                raise GuidedTeachingVerifiedFeedbackConsumerProjectionError("GTL1_CANDIDATE_SOURCE_FEEDBACK_MISMATCH")

            source_ready, source_blockers = _source_readiness(record, kind)
            provider = self._status_providers.get(descriptor["consumer_kind"])
            consumer_status = _safe_status(provider)
            consumer_available = bool(consumer_status.get("available", False))
            adapter_provider = self._review_adapter_status_providers.get(descriptor["consumer_kind"])
            review_adapter_status = _safe_status(adapter_provider)
            source_neutral_adapter_available = bool(review_adapter_status.get("available", False))
            blockers = list(source_blockers)
            if not consumer_available:
                blockers.append("GTL1_TARGET_CONSUMER_UNAVAILABLE")
            if not source_neutral_adapter_available:
                blockers.append("GTL1_SOURCE_NEUTRAL_REVIEW_ADAPTER_NOT_IMPLEMENTED")
            if kind == CANDIDATE_LEARNED_CAPABILITY and not source_neutral_adapter_available:
                blockers.append("GTL1_HD12C_SOURCE_SPECIFIC_ROUTE_REUSE_FORBIDDEN")

            if not source_ready:
                readiness = BLOCKED_SOURCE_EVIDENCE_INCOMPLETE
            elif not consumer_available:
                readiness = BLOCKED_TARGET_CONSUMER_UNAVAILABLE
            elif not source_neutral_adapter_available:
                readiness = BLOCKED_SOURCE_NEUTRAL_REVIEW_ADAPTER_MISSING
            else:
                readiness = READY_FOR_EXPLICIT_REVIEW_ADAPTER

            action = _mapping(record.get("action_verification"))
            run = _mapping(action.get("run"))
            projection = {
                "candidate_id": _text(candidate.get("candidate_id")),
                "candidate_kind": kind,
                "target_authority": descriptor["target_authority"],
                "consumer_kind": descriptor["consumer_kind"],
                "consumer_contract": descriptor["consumer_contract"],
                "consumer_status": consumer_status,
                "consumer_available": consumer_available,
                "admission_route": descriptor["admission_route"],
                "existing_source_specific_route": descriptor["existing_source_specific_route"],
                "existing_source_specific_route_reuse_allowed": descriptor["existing_source_specific_route_reuse_allowed"],
                "review_required": candidate.get("review_required") is True,
                "candidate_only": candidate.get("candidate_only") is True,
                "authoritative": False,
                "source_feedback_exact": True,
                "source_feedback_id": _text(record.get("feedback_id")),
                "source_feedback_content_hash": _text(record.get("feedback_content_hash")),
                "source_refs": deepcopy(list(candidate.get("source_refs", []) or [])),
                "source_materialization_ready": source_ready,
                "source_neutral_review_adapter_available": source_neutral_adapter_available,
                "review_adapter_status": review_adapter_status,
                "dispatch_ready": False,
                "readiness": readiness,
                "blocking_reasons": list(dict.fromkeys(blockers)),
                "verified_action_provenance": {
                    "canonical_owner_receipt": deepcopy(action.get("canonical_owner_receipt") or {}),
                    "registered_action_evidence": deepcopy(action.get("registered_action_evidence") or {}),
                    "result_ref": _text(action.get("result_ref")),
                    "run": deepcopy(run),
                    "postcondition": deepcopy(action.get("postcondition") or {}),
                    "present": action.get("present") is True,
                    "semantic_effect_verified": action.get("semantic_effect_verified") is True,
                    "run_id": _text(run.get("run_id")),
                    "blueprint_path": _text(run.get("blueprint_path")),
                    "verified_executable_identity": deepcopy(dict(run.get("verified_executable_identity") or {})) if isinstance(run.get("verified_executable_identity"), Mapping) else {},
                    "executable_identity_pinned_before_submission": run.get("executable_identity_pinned_before_submission") is True,
                    "terminal_executable_identity_confirmed": run.get("terminal_executable_identity_confirmed") is True,
                    "terminal_blueprint_identity_schema": _text(run.get("terminal_blueprint_identity_schema")),
                    "terminal_blueprint_identity": _text(run.get("terminal_blueprint_identity")),
                    "canonical_product_service": run.get("canonical_product_service") is True,
                    "unique_runner": run.get("unique_runner") is True,
                    "second_runner": run.get("second_runner") is True,
                },
                "read_only": True,
                "review_decision_performed": False,
                "materialization_performed": False,
                "consumer_dispatch_performed": False,
                "automatic_promotion_performed": False,
            }
            projections.append(projection)

        payload = {
            **self.status(),
            "found": True,
            "reason": "",
            "feedback_id": _text(record.get("feedback_id")),
            "feedback_content_hash": _text(record.get("feedback_content_hash")),
            "repository_revision": int(recent.get("repository_revision", 0) or 0),
            "source_session_id": _text(record.get("session_id")),
            "source_session_revision": int(record.get("source_session_revision", 0) or 0),
            "source_session_content_hash": _text(record.get("source_session_content_hash")),
            "candidate_projections": projections,
            "candidate_projection_count": len(projections),
            "all_candidates_dispatch_blocked": all(not item["dispatch_ready"] for item in projections),
            "downstream_truth_mutated": False,
        }
        payload["projection_hash"] = _semantic_hash(payload)
        return payload


__all__ = [
    "GUIDED_TEACHING_VERIFIED_FEEDBACK_CONSUMER_PROJECTION_SCHEMA",
    "GUIDED_TEACHING_VERIFIED_FEEDBACK_CONSUMER_PROJECTION_CONTRACT",
    "CONSUMER_VISUAL_EXEMPLAR",
    "CONSUMER_TRAINING_WORKBENCH",
    "CONSUMER_STRATEGY_MEMORY",
    "CONSUMER_LEARNED_CAPABILITY",
    "ROUTE_VISUAL_EXEMPLAR",
    "ROUTE_TRAINING_WORKBENCH",
    "ROUTE_STRATEGY_MEMORY",
    "ROUTE_LEARNED_CAPABILITY",
    "GuidedTeachingVerifiedFeedbackConsumerProjectionError",
    "GuidedTeachingVerifiedFeedbackConsumerProjectionService",
]
