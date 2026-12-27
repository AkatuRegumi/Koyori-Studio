from __future__ import annotations

"""GTL2 durable explicit review over exact GT6 learning candidates.

GTL2 owns only the human review/admission-*decision fact*.  It binds one
APPROVE/REJECT/DEFER decision to the immutable GT6 feedback content hash and a
stable candidate-source binding projected by GTL1.  It never dispatches the
candidate and never mutates Training Workbench, resource, Strategy Memory,
Learned Capability, Blueprint, RuntimePlan, Runner, Input, Shell, or MCP truth.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import threading
import time
from typing import Any, Mapping

from automation_studio.guided_teaching_verified_feedback_consumer_projection import (
    GuidedTeachingVerifiedFeedbackConsumerProjectionService,
)
from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    state_hash,
)


GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SCHEMA = (
    "guided_teaching_verified_feedback_candidate_review_v0_1"
)
GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATE_SCHEMA = (
    "guided_teaching_verified_feedback_candidate_review_state_v0_1"
)
GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT = (
    "durable_explicit_human_approve_reject_defer_review_fact_over_exact_gt6_feedback_content_hash_and_"
    "gtl1_candidate_source_binding_restart_safe_revisioned_history_candidate_only_no_consumer_dispatch_no_"
    "training_resource_strategy_capability_blueprint_runtimeplan_runner_input_shell_mcp_mutation_or_automatic_promotion_v0_1"
)

DECISION_APPROVE = "APPROVE"
DECISION_REJECT = "REJECT"
DECISION_DEFER = "DEFER"
DECISIONS = frozenset({DECISION_APPROVE, DECISION_REJECT, DECISION_DEFER})

REVIEW_UNREVIEWED = "UNREVIEWED"
REVIEW_APPROVED = "APPROVED"
REVIEW_REJECTED = "REJECTED"
REVIEW_DEFERRED = "DEFERRED"

MAX_REVIEWS = 4096
MAX_HISTORY_PER_REVIEW = 128
MAX_NOTE_LENGTH = 4096


class GuidedTeachingVerifiedFeedbackCandidateReviewError(ValueError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _semantic_hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _identifier(value: Any, *, code: str) -> str:
    text = _text(value)
    if not text or len(text) > 256 or any(ord(ch) < 32 for ch in text):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError(code)
    return text


def _bounded_note(value: Any) -> str:
    text = str(value or "")
    if len(text) > MAX_NOTE_LENGTH or any((ord(ch) < 32 and ch not in "\n\r\t") for ch in text):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_NOTE_INVALID")
    return text


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATE_SCHEMA,
        "contract": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT,
        "revision": 0,
        "reviews": [],
        "state_hash": "",
    }
    payload["state_hash"] = state_hash(payload)
    return payload


def _validate_event(value: Any, *, review_id: str, expected_revision: int) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_EVENT_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    if item.get("schema") != GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SCHEMA:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_EVENT_SCHEMA_UNSUPPORTED")
    if item.get("contract") != GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_EVENT_CONTRACT_UNSUPPORTED")
    if _identifier(item.get("review_id"), code="GTL2_REVIEW_ID_INVALID") != review_id:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_EVENT_REVIEW_ID_MISMATCH")
    revision = item.get("review_revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision != expected_revision:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_EVENT_REVISION_INVALID")
    decision = _text(item.get("decision"))
    if decision not in DECISIONS:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_DECISION_INVALID")
    event_id = _identifier(item.get("event_id"), code="GTL2_REVIEW_EVENT_ID_INVALID")
    note = _bounded_note(item.get("review_note"))
    if decision == DECISION_REJECT and not note.strip():
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REJECT_REVIEW_NOTE_REQUIRED")
    source_binding_hash = _identifier(item.get("source_binding_hash"), code="GTL2_REVIEW_EVENT_SOURCE_BINDING_HASH_INVALID")
    expected_event_payload = {
        "review_id": review_id,
        "review_revision": expected_revision,
        "decision": decision,
        "review_note": note,
        "source_binding_hash": source_binding_hash,
    }
    expected_event_digest = _semantic_hash(expected_event_payload)[7:31]
    expected_event_id = f"teaching.feedback.candidate.review.event.{expected_event_digest}"
    if event_id != expected_event_id:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_EVENT_ID_MISMATCH")
    decided_at = item.get("decided_at_ms")
    if isinstance(decided_at, bool) or not isinstance(decided_at, int) or decided_at < 0:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_EVENT_TIME_INVALID")
    for key in (
        "candidate_materialized",
        "consumer_dispatch_performed",
        "downstream_truth_mutated",
        "automatic_promotion_performed",
    ):
        if item.get(key) is not False:
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError(f"GTL2_REVIEW_EVENT_{key.upper()}_MUST_BE_FALSE")
    return item


def _validate_review(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    if item.get("schema") != GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SCHEMA:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_SCHEMA_UNSUPPORTED")
    if item.get("contract") != GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_CONTRACT_UNSUPPORTED")
    review_id = _identifier(item.get("review_id"), code="GTL2_REVIEW_ID_INVALID")
    for key in (
        "feedback_id",
        "feedback_content_hash",
        "candidate_id",
        "candidate_kind",
        "target_authority",
        "consumer_kind",
        "source_binding_hash",
    ):
        _identifier(item.get(key), code=f"GTL2_{key.upper()}_INVALID")
    if review_id != _review_id(_text(item.get("feedback_id")), _text(item.get("candidate_id"))):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_ID_SOURCE_MISMATCH")
    revision = item.get("review_revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_REVISION_INVALID")
    current_decision = _text(item.get("current_decision"))
    if current_decision not in DECISIONS:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_CURRENT_DECISION_INVALID")
    _bounded_note(item.get("current_review_note"))
    history = item.get("history")
    if not isinstance(history, list) or len(history) != revision or len(history) > MAX_HISTORY_PER_REVIEW:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_HISTORY_INVALID")
    normalized = [_validate_event(event, review_id=review_id, expected_revision=index) for index, event in enumerate(history, start=1)]
    if any(_text(event.get("source_binding_hash")) != _text(item.get("source_binding_hash")) for event in normalized):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_HISTORY_SOURCE_BINDING_MISMATCH")
    if normalized[-1]["decision"] != current_decision:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_CURRENT_DECISION_HISTORY_MISMATCH")
    if normalized[-1]["review_note"] != item.get("current_review_note"):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_CURRENT_NOTE_HISTORY_MISMATCH")
    for key in (
        "candidate_only",
        "human_review_fact",
        "restart_safe",
    ):
        if item.get(key) is not True:
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError(f"GTL2_REVIEW_{key.upper()}_REQUIRED")
    for key in (
        "candidate_materialized",
        "consumer_dispatch_performed",
        "downstream_truth_mutated",
        "automatic_promotion_performed",
    ):
        if item.get(key) is not False:
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError(f"GTL2_REVIEW_{key.upper()}_MUST_BE_FALSE")
    item["history"] = normalized
    return item


def _validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_STATE_OBJECT_REQUIRED")
    payload = deepcopy(dict(value))
    if payload.get("schema") != GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATE_SCHEMA:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_STATE_SCHEMA_UNSUPPORTED")
    if payload.get("contract") != GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_STATE_REVISION_INVALID")
    reviews = payload.get("reviews")
    if not isinstance(reviews, list) or len(reviews) > MAX_REVIEWS:
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_STATE_REVIEWS_INVALID")
    payload["reviews"] = [_validate_review(item) for item in reviews]
    ids = [item["review_id"] for item in payload["reviews"]]
    if len(ids) != len(set(ids)):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_STATE_DUPLICATE_REVIEW_ID")
    if _text(payload.get("state_hash")) != state_hash(payload):
        raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_STATE_HASH_MISMATCH")
    return payload


def _review_id(feedback_id: str, candidate_id: str) -> str:
    digest = _semantic_hash({"feedback_id": feedback_id, "candidate_id": candidate_id})[7:31]
    return f"teaching.feedback.candidate.review.{digest}"


def _source_binding(snapshot: Mapping[str, Any], candidate: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "feedback_id": _text(snapshot.get("feedback_id")),
        "feedback_content_hash": _text(snapshot.get("feedback_content_hash")),
        "source_session_id": _text(snapshot.get("source_session_id")),
        "source_session_revision": int(snapshot.get("source_session_revision", 0) or 0),
        "source_session_content_hash": _text(snapshot.get("source_session_content_hash")),
        "candidate_id": _text(candidate.get("candidate_id")),
        "candidate_kind": _text(candidate.get("candidate_kind")),
        "target_authority": _text(candidate.get("target_authority")),
        "consumer_kind": _text(candidate.get("consumer_kind")),
        "source_refs": deepcopy(list(candidate.get("source_refs", []) or [])),
        "verified_action_provenance": deepcopy(dict(candidate.get("verified_action_provenance") or {})),
    }


def _review_state_for_decision(decision: str) -> str:
    return {
        DECISION_APPROVE: REVIEW_APPROVED,
        DECISION_REJECT: REVIEW_REJECTED,
        DECISION_DEFER: REVIEW_DEFERRED,
    }[decision]


class GuidedTeachingVerifiedFeedbackCandidateReviewService:
    """Durable GTL2 human review fact authority; never a downstream consumer authority."""

    def __init__(
        self,
        *,
        projection_service: GuidedTeachingVerifiedFeedbackConsumerProjectionService,
        repository_root: str | Path,
        now_ms=None,
    ) -> None:
        if not isinstance(projection_service, GuidedTeachingVerifiedFeedbackConsumerProjectionService):
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_GTL1_PROJECTION_SERVICE_REQUIRED")
        self._projection = projection_service
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._repo = IdentityMemoryAuthorityRepository(
            root=Path(repository_root).expanduser().resolve(strict=False),
            authority_kind="guided_teaching_feedback_candidate_review",
            filename="candidate_reviews.json",
            state_schema=GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATE_SCHEMA,
            state_contract=GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=_validate_state,
        )
        self._lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        try:
            state = self._repo.load()
            available = True
            reason = ""
        except Exception as exc:
            state = _empty_state()
            available = False
            reason = f"GTL2_REPOSITORY_UNAVAILABLE:{type(exc).__name__}"
        reviews = list(state.get("reviews", []) or [])
        return {
            "schema": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATE_SCHEMA,
            "contract": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT,
            "available": available,
            "reason": reason,
            "durable": True,
            "restart_safe": True,
            "repository_revision": int(state.get("revision", 0) or 0),
            "review_count": len(reviews),
            "repository_path": self._repo.path.as_posix(),
            "explicit_human_review_decision_authority": True,
            "consumer_admission_authority": False,
            "candidate_materialization_authority": False,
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

    def revalidate_reviewed_admission(self, admission: Mapping[str, Any]) -> dict[str, Any]:
        review = self.snapshot(feedback_id=str(admission.get("feedback_id", "")),
            candidate_id=str(admission.get("source_subject_id", "")))
        if (review.get("review_state") != REVIEW_APPROVED
            or review.get("review_id") != admission.get("review_id")
            or review.get("review_revision") != admission.get("review_revision")
            or review.get("source_binding_hash") != admission.get("source_subject_hash")):
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_EXACT_APPROVED_REVIEW_REQUIRED")
        from automation_studio.guided_teaching_verified_learning_feedback import verified_action_learning_eligible
        action = (review.get("source_binding") or {}).get("verified_action_provenance") or {}
        if not verified_action_learning_eligible(action) or action.get("run_id") != admission.get("run_ref"):
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_CANONICAL_TERMINAL_CAUSAL_RELEASE_REQUIRED")
        pinned = (action.get("run") or {}).get("verified_executable_identity") or {}
        if admission.get("blueprint_sha256", pinned.get("blueprint_sha256")) != pinned.get("blueprint_sha256"):
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEWED_ARTIFACT_DRIFT")
        if "strategy_artifact_hash" in admission:
            from automation_studio.guided_teaching_reviewed_strategy_memory_dispatch import _saved_blueprint_artifact
            artifact = _saved_blueprint_artifact(action.get("blueprint_path"), pinned)
            if (admission.get("strategy_artifact_hash") != artifact["artifact_hash"]
                or admission.get("strategy_artifact_ref") != artifact["artifact_ref"]):
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEWED_ARTIFACT_DRIFT")
        if "semantic_contract" in admission:
            from automation_studio.guided_teaching_reviewed_learned_capability_dispatch import _guided_teaching_source
            source = _guided_teaching_source({"action_verification": action,
                "source_refs": (review.get("source_binding") or {}).get("source_refs") or []})
            if any(admission.get(k) != source.get(k) for k in ("capability_id", "semantic_contract", "blueprint_path", "run_ref")):
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEWED_CAPABILITY_SOURCE_DRIFT")
        return {"canonical_terminal_receipt": deepcopy(action["canonical_owner_receipt"]),
            "postcondition_verification": deepcopy(action["postcondition"]["verification_result"]),
            "action_result_ref": action["result_ref"], "review_id": review["review_id"],
            "review_revision": review["review_revision"], "source_binding_hash": review["source_binding_hash"]}

    def snapshot(self, *, feedback_id: str, candidate_id: str) -> dict[str, Any]:
        feedback_id = _identifier(feedback_id, code="GTL2_FEEDBACK_ID_REQUIRED")
        candidate_id = _identifier(candidate_id, code="GTL2_CANDIDATE_ID_REQUIRED")
        projection = self._projection.snapshot(feedback_id=feedback_id, candidate_id=candidate_id)
        if projection.get("found") is not True:
            return {
                **self.status(),
                "found": False,
                "reason": "GTL2_VERIFIED_FEEDBACK_CANDIDATE_NOT_FOUND",
                "feedback_id": feedback_id,
                "candidate_id": candidate_id,
                "review_state": REVIEW_UNREVIEWED,
                "review_revision": 0,
                "consumer_dispatch_ready": False,
            }
        candidates = [dict(item) for item in list(projection.get("candidate_projections", []) or []) if isinstance(item, Mapping)]
        if len(candidates) != 1:
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_EXACT_CANDIDATE_PROJECTION_REQUIRED")
        candidate = candidates[0]
        binding = _source_binding(projection, candidate)
        binding_hash = _semantic_hash(binding)
        review_id = _review_id(feedback_id, candidate_id)
        state = self._repo.load()
        record = next((item for item in state["reviews"] if item.get("review_id") == review_id), None)
        if record is not None and _text(record.get("source_binding_hash")) != binding_hash:
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_SOURCE_BINDING_DRIFT")
        current = deepcopy(record) if record is not None else {}
        review_state = REVIEW_UNREVIEWED if not current else _review_state_for_decision(_text(current.get("current_decision")))
        eligible = bool(
            candidate.get("source_feedback_exact") is True
            and candidate.get("source_materialization_ready") is True
            and candidate.get("review_required") is True
            and candidate.get("candidate_only") is True
        )
        return {
            **self.status(),
            "found": True,
            "reason": "" if eligible else "GTL2_SOURCE_NOT_REVIEW_READY",
            "feedback_id": feedback_id,
            "feedback_content_hash": _text(projection.get("feedback_content_hash")),
            "candidate_id": candidate_id,
            "candidate_kind": _text(candidate.get("candidate_kind")),
            "target_authority": _text(candidate.get("target_authority")),
            "consumer_kind": _text(candidate.get("consumer_kind")),
            "source_binding_hash": binding_hash,
            "source_binding": binding,
            "review_id": review_id,
            "review_eligible": eligible,
            "review_state": review_state,
            "review_revision": int(current.get("review_revision", 0) or 0),
            "current_decision": _text(current.get("current_decision")),
            "current_review_note": str(current.get("current_review_note", "") or ""),
            "review_record": current,
            "admission_decision_recorded": bool(current),
            "candidate_materialized": False,
            "consumer_dispatch_ready": False,
            "consumer_dispatch_performed": False,
            "downstream_truth_mutated": False,
            "automatic_promotion_performed": False,
        }

    def submit(
        self,
        *,
        feedback_id: str,
        candidate_id: str,
        decision: str,
        expected_feedback_content_hash: str,
        expected_source_binding_hash: str,
        expected_review_revision: int,
        review_note: str = "",
    ) -> dict[str, Any]:
        feedback_id = _identifier(feedback_id, code="GTL2_FEEDBACK_ID_REQUIRED")
        candidate_id = _identifier(candidate_id, code="GTL2_CANDIDATE_ID_REQUIRED")
        decision = _text(decision).upper()
        if decision not in DECISIONS:
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_DECISION_INVALID")
        note = _bounded_note(review_note)
        if decision == DECISION_REJECT and not note.strip():
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REJECT_REVIEW_NOTE_REQUIRED")
        if isinstance(expected_review_revision, bool) or not isinstance(expected_review_revision, int) or expected_review_revision < 0:
            raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_EXPECTED_REVIEW_REVISION_INVALID")
        expected_feedback_content_hash = _identifier(
            expected_feedback_content_hash, code="GTL2_EXPECTED_FEEDBACK_CONTENT_HASH_REQUIRED"
        )
        expected_source_binding_hash = _identifier(
            expected_source_binding_hash, code="GTL2_EXPECTED_SOURCE_BINDING_HASH_REQUIRED"
        )

        with self._lock:
            source = self.snapshot(feedback_id=feedback_id, candidate_id=candidate_id)
            if source.get("found") is not True or source.get("review_eligible") is not True:
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_SOURCE_NOT_REVIEW_READY")
            if _text(source.get("feedback_content_hash")) != expected_feedback_content_hash:
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_FEEDBACK_CONTENT_HASH_CONFLICT")
            if _text(source.get("source_binding_hash")) != expected_source_binding_hash:
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_SOURCE_BINDING_HASH_CONFLICT")

            state = self._repo.load()
            review_id = _text(source["review_id"])
            existing = next((item for item in state["reviews"] if item.get("review_id") == review_id), None)
            current_revision = int(existing.get("review_revision", 0) or 0) if existing else 0
            if current_revision != expected_review_revision:
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError(
                    f"GTL2_REVIEW_REVISION_CONFLICT:expected={expected_review_revision}:observed={current_revision}"
                )
            if existing is not None and _text(existing.get("source_binding_hash")) != expected_source_binding_hash:
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_SOURCE_BINDING_DRIFT")
            if (
                existing is not None
                and _text(existing.get("current_decision")) == decision
                and str(existing.get("current_review_note", "") or "") == note
            ):
                return {
                    "schema": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SCHEMA,
                    "contract": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT,
                    "ok": True,
                    "changed": False,
                    "idempotent": True,
                    "review": deepcopy(existing),
                    "repository_revision": int(state["revision"]),
                    "candidate_materialized": False,
                    "consumer_dispatch_performed": False,
                    "downstream_truth_mutated": False,
                    "automatic_promotion_performed": False,
                }
            if existing is None and len(state["reviews"]) >= MAX_REVIEWS:
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REPOSITORY_REVIEW_LIMIT_REACHED")
            new_review_revision = current_revision + 1
            if new_review_revision > MAX_HISTORY_PER_REVIEW:
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REVIEW_HISTORY_LIMIT_REACHED")
            now = int(self._now_ms())
            event_payload = {
                "review_id": review_id,
                "review_revision": new_review_revision,
                "decision": decision,
                "review_note": note,
                "source_binding_hash": expected_source_binding_hash,
            }
            event = {
                "schema": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SCHEMA,
                "contract": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT,
                "event_id": f"teaching.feedback.candidate.review.event.{_semantic_hash(event_payload)[7:31]}",
                **event_payload,
                "decided_at_ms": now,
                "candidate_materialized": False,
                "consumer_dispatch_performed": False,
                "downstream_truth_mutated": False,
                "automatic_promotion_performed": False,
            }
            if existing is None:
                review = {
                    "schema": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SCHEMA,
                    "contract": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT,
                    "review_id": review_id,
                    "feedback_id": feedback_id,
                    "feedback_content_hash": expected_feedback_content_hash,
                    "candidate_id": candidate_id,
                    "candidate_kind": _text(source.get("candidate_kind")),
                    "target_authority": _text(source.get("target_authority")),
                    "consumer_kind": _text(source.get("consumer_kind")),
                    "source_binding_hash": expected_source_binding_hash,
                    "review_revision": new_review_revision,
                    "current_decision": decision,
                    "current_review_note": note,
                    "created_at_ms": now,
                    "updated_at_ms": now,
                    "history": [event],
                    "candidate_only": True,
                    "human_review_fact": True,
                    "restart_safe": True,
                    "candidate_materialized": False,
                    "consumer_dispatch_performed": False,
                    "downstream_truth_mutated": False,
                    "automatic_promotion_performed": False,
                }
            else:
                review = deepcopy(existing)
                review["review_revision"] = new_review_revision
                review["current_decision"] = decision
                review["current_review_note"] = note
                review["updated_at_ms"] = now
                review["history"] = list(review.get("history", []) or []) + [event]
            review = _validate_review(review)

            target = deepcopy(state)
            target["revision"] = int(state["revision"]) + 1
            if existing is None:
                target["reviews"].append(review)
            else:
                target["reviews"] = [review if item.get("review_id") == review_id else item for item in target["reviews"]]
            target["reviews"].sort(key=lambda item: str(item.get("review_id", "")))
            target["state_hash"] = ""
            target["state_hash"] = state_hash(target)
            try:
                persisted = self._repo.compare_and_swap_write(target, expected_revision=int(state["revision"]))
            except IdentityMemoryRepositoryError as exc:
                raise GuidedTeachingVerifiedFeedbackCandidateReviewError("GTL2_REPOSITORY_CAS_FAILED") from exc
            return {
                "schema": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SCHEMA,
                "contract": GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT,
                "ok": True,
                "changed": True,
                "idempotent": False,
                "review": deepcopy(review),
                "review_state": _review_state_for_decision(decision),
                "repository_revision": int(persisted["revision"]),
                "candidate_materialized": False,
                "consumer_dispatch_performed": False,
                "downstream_truth_mutated": False,
                "automatic_promotion_performed": False,
            }


__all__ = [
    "GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SCHEMA",
    "GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATE_SCHEMA",
    "GUIDED_TEACHING_FEEDBACK_CANDIDATE_REVIEW_CONTRACT",
    "DECISION_APPROVE",
    "DECISION_REJECT",
    "DECISION_DEFER",
    "REVIEW_UNREVIEWED",
    "REVIEW_APPROVED",
    "REVIEW_REJECTED",
    "REVIEW_DEFERRED",
    "GuidedTeachingVerifiedFeedbackCandidateReviewError",
    "GuidedTeachingVerifiedFeedbackCandidateReviewService",
]
