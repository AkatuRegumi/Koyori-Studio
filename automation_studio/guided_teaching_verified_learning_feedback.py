from __future__ import annotations

from automation_studio.action_effect_verification import causal_verdict_matches, terminal_receipt_truth

"""GT6 Verified Learning Feedback / Durable Learning Closure.

GT6 closes one Guided Teaching episode by persisting only *verified, public,
structured* learning feedback.  It does not promote any downstream authority.

The closure is deliberately downstream-neutral:

    GT3 human correction
    + GT4 fresh re-observe verification
    + optional GT5 canonical action success / verified postcondition
    -> durable GuidedTeachingLearningFeedback record
    -> reviewable downstream candidates only

The durable record may later be consumed by the existing Training Workbench,
Strategy Memory or Learned Capability admission flows, but GT6 itself never
writes any of those stores, never mutates a Blueprint/Model/ObserverProfile,
and never gains RuntimePlan/Runner/Input/Shell/MCP authority.

Active TeachingSession state remains process-local.  Only the verified closure
record survives Resident restart; no Runner/Input/Capture session is resumed.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import threading
import time
from typing import Any, Mapping, Sequence

from automation_studio.saved_blueprint_executable_identity import (
    SavedBlueprintExecutableIdentityError,
    validate_saved_blueprint_executable_identity,
)
from automation_studio.guided_teaching_action_teaching import (
    GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
    GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
)
from automation_studio.guided_teaching_correction_verification import (
    GUIDED_TEACHING_CORRECTION_VERIFICATION_CONTRACT,
    GUIDED_TEACHING_CORRECTION_VERIFICATION_SCHEMA,
)
from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    state_hash,
)
from automation_studio.teaching_session import (
    ATTEMPT_ACTION,
    OUTCOME_LEARNED,
    STATE_COMPLETED,
    TeachingSessionError,
    TeachingSessionService,
)


GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA = "guided_teaching_verified_learning_feedback_v0_1"
GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT = (
    "verified_gt3_human_correction_plus_gt4_fresh_reobserve_grounding_and_optional_gt5_canonical_action_"
    "verified_postcondition_to_durable_reviewable_learning_feedback_candidates_only_atomic_cas_restart_safe_"
    "no_training_dataset_observer_model_strategy_capability_blueprint_runtimeplan_runner_input_shell_mcp_mutation_"
    "or_automatic_promotion_v0_1"
)
GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_SCHEMA = "guided_teaching_verified_learning_feedback_state_v0_1"
GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_CONTRACT = (
    "append_only_durable_verified_guided_teaching_feedback_atomic_fsync_cas_exact_identity_v0_1"
)
GUIDED_TEACHING_LEARNING_FEEDBACK_STATUS_SCHEMA = "guided_teaching_verified_learning_feedback_status_v0_1"

CANDIDATE_VISUAL_EXEMPLAR = "verified_visual_exemplar_candidate"
CANDIDATE_TRAINING_CORRECTION = "verified_training_correction_candidate"
CANDIDATE_STRATEGY = "verified_strategy_candidate"
CANDIDATE_LEARNED_CAPABILITY = "verified_learned_capability_candidate"

TARGET_EXEMPLAR_RESOURCE = "exemplar_or_template_resource"
TARGET_TRAINING_WORKBENCH = "training_workbench_dataset_or_hard_sample_review"
TARGET_STRATEGY_MEMORY = "strategy_memory_review"
TARGET_LEARNED_CAPABILITY = "learned_capability_admission_review"

MAX_RECORDS = 4096
MAX_QUERY_LIMIT = 1000


class GuidedTeachingLearningFeedbackError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "GT6_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Any, *, length: int = 32) -> str:
    return f"{prefix}." + sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:length]


def _identifier(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not text or len(text) > 2048 or any(ord(ch) < 32 for ch in text):
        raise GuidedTeachingLearningFeedbackError(code)
    return text


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingLearningFeedbackError(code)
    result = deepcopy(dict(value))
    try:
        _canonical_json(result)
    except Exception as exc:
        raise GuidedTeachingLearningFeedbackError(code, type(exc).__name__) from exc
    return result


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_SCHEMA,
        "contract": GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_CONTRACT,
        "revision": 0,
        "records": [],
        "state_hash": "",
    }
    payload["state_hash"] = state_hash(payload)
    return payload


def _validate_candidate(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingLearningFeedbackError("GT6_CANDIDATE_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    required = {
        "candidate_id",
        "candidate_kind",
        "target_authority",
        "source_feedback_id",
        "source_refs",
        "review_required",
        "candidate_only",
        "authoritative",
        "automatic_promotion_performed",
    }
    if set(item) != required:
        raise GuidedTeachingLearningFeedbackError("GT6_CANDIDATE_FIELDS_INVALID")
    for key in ("candidate_id", "candidate_kind", "target_authority", "source_feedback_id"):
        _identifier(item.get(key), code=f"GT6_CANDIDATE_{key.upper()}_INVALID")
    refs = item.get("source_refs")
    if not isinstance(refs, list) or not refs:
        raise GuidedTeachingLearningFeedbackError("GT6_CANDIDATE_SOURCE_REFS_INVALID")
    for ref in refs:
        _identifier(ref, code="GT6_CANDIDATE_SOURCE_REF_INVALID")
    if item.get("review_required") is not True or item.get("candidate_only") is not True:
        raise GuidedTeachingLearningFeedbackError("GT6_CANDIDATE_REVIEW_BOUNDARY_INVALID")
    if item.get("authoritative") is not False or item.get("automatic_promotion_performed") is not False:
        raise GuidedTeachingLearningFeedbackError("GT6_CANDIDATE_AUTHORITY_BOUNDARY_INVALID")
    return item


def _validate_record(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingLearningFeedbackError("GT6_RECORD_OBJECT_REQUIRED")
    record = deepcopy(dict(value))
    if record.get("schema") != GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA:
        raise GuidedTeachingLearningFeedbackError("GT6_RECORD_SCHEMA_UNSUPPORTED")
    if record.get("contract") != GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT:
        raise GuidedTeachingLearningFeedbackError("GT6_RECORD_CONTRACT_UNSUPPORTED")
    required_text = (
        "feedback_id",
        "feedback_content_hash",
        "session_id",
        "source_session_content_hash",
        "goal_ref",
        "correction_evidence_ref",
        "correction_verification_ref",
    )
    for key in required_text:
        _identifier(record.get(key), code=f"GT6_RECORD_{key.upper()}_INVALID")
    revision = record.get("source_session_revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise GuidedTeachingLearningFeedbackError("GT6_SOURCE_SESSION_REVISION_INVALID")
    committed = record.get("committed_at_ms")
    if isinstance(committed, bool) or not isinstance(committed, int) or committed < 0:
        raise GuidedTeachingLearningFeedbackError("GT6_COMMITTED_AT_INVALID")
    candidates = record.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise GuidedTeachingLearningFeedbackError("GT6_CANDIDATES_REQUIRED")
    record["candidates"] = [_validate_candidate(item) for item in candidates]
    for key in (
        "durable_verified_learning_feedback",
        "public_structured_facts_only",
        "restart_safe_evidence_only",
        "downstream_review_required",
    ):
        if record.get(key) is not True:
            raise GuidedTeachingLearningFeedbackError(f"GT6_RECORD_{key.upper()}_REQUIRED")
    for key in (
        "private_chain_of_thought_persisted",
        "training_dataset_mutated",
        "observer_profile_mutated",
        "model_resource_mutated",
        "strategy_memory_mutated",
        "learned_capability_mutated",
        "blueprint_mutated",
        "runtime_plan_authority",
        "runner_authority",
        "input_authority",
        "shell_authority",
        "mcp_plugin_execution_authority",
        "automatic_promotion_performed",
    ):
        if record.get(key) is not False:
            raise GuidedTeachingLearningFeedbackError(f"GT6_RECORD_{key.upper()}_MUST_BE_FALSE")
    expected = _sha256_payload({key: value for key, value in record.items() if key != "feedback_content_hash"})
    if record.get("feedback_content_hash") != expected:
        raise GuidedTeachingLearningFeedbackError("GT6_RECORD_CONTENT_HASH_MISMATCH")
    return record


def _validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingLearningFeedbackError("GT6_STATE_OBJECT_REQUIRED")
    payload = deepcopy(dict(value))
    if payload.get("schema") != GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_SCHEMA:
        raise GuidedTeachingLearningFeedbackError("GT6_STATE_SCHEMA_UNSUPPORTED")
    if payload.get("contract") != GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_CONTRACT:
        raise GuidedTeachingLearningFeedbackError("GT6_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise GuidedTeachingLearningFeedbackError("GT6_STATE_REVISION_INVALID")
    records = payload.get("records")
    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        raise GuidedTeachingLearningFeedbackError("GT6_STATE_RECORDS_INVALID")
    payload["records"] = [_validate_record(item) for item in records]
    ids = [item["feedback_id"] for item in payload["records"]]
    if len(ids) != len(set(ids)):
        raise GuidedTeachingLearningFeedbackError("GT6_STATE_DUPLICATE_FEEDBACK_ID")
    if _stable_text(payload.get("state_hash")) != state_hash(payload):
        raise GuidedTeachingLearningFeedbackError("GT6_STATE_HASH_MISMATCH")
    return payload


def _session_snapshot(service: TeachingSessionService, session_id: str, expected_revision: int | None) -> dict[str, Any]:
    snapshot = service.snapshot(session_id=session_id)
    if not snapshot.get("found"):
        raise GuidedTeachingLearningFeedbackError("GT6_TEACHING_SESSION_NOT_FOUND")
    session = dict(snapshot.get("session") or {})
    if session.get("terminal"):
        if session.get("state") == STATE_COMPLETED and session.get("outcome") == OUTCOME_LEARNED:
            return session
        raise GuidedTeachingLearningFeedbackError("GT6_TEACHING_SESSION_TERMINAL")
    if expected_revision is not None:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise GuidedTeachingLearningFeedbackError("GT6_EXPECTED_SESSION_REVISION_INVALID")
        if int(session.get("session_revision", -1)) != expected_revision:
            raise GuidedTeachingLearningFeedbackError(
                "GT6_SESSION_REVISION_CONFLICT",
                f"expected={expected_revision}:observed={session.get('session_revision')}",
            )
    return session


def _verification_semantic_payload(value: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "schema",
        "contract",
        "bundle_id",
        "session_id",
        "correction_evidence_ref",
        "source_probe_result_ref",
        "corrected_reference",
        "reobserve_probe_result_ref",
        "reobserve_evidence_refs",
        "fresh_scene",
        "recognition",
        "grounding",
        "outcome",
        "verified",
        "reason",
        "fresh_observation_request_count",
        "positive_verification_requires_grounding",
        "recognition_alone_is_verification",
        "execution_authority",
        "capture_authority",
        "model_provider_invocation_authority",
        "blueprint_mutation_authority",
        "runtime_plan_authority",
        "runner_authority",
        "input_authority",
        "shell_authority",
        "mcp_plugin_execution_authority",
        "model_promotion_authority",
        "strategy_memory_mutation_authority",
        "learned_capability_promotion_authority",
        "learning_promotion_authority",
    )
    return {key: deepcopy(value.get(key)) for key in keys}


def _validate_verification(value: Any, session: Mapping[str, Any]) -> dict[str, Any]:
    item = _mapping(value, code="GT6_CORRECTION_VERIFICATION_OBJECT_REQUIRED")
    if item.get("schema") != GUIDED_TEACHING_CORRECTION_VERIFICATION_SCHEMA:
        raise GuidedTeachingLearningFeedbackError("GT6_CORRECTION_VERIFICATION_SCHEMA_UNSUPPORTED")
    if item.get("contract") != GUIDED_TEACHING_CORRECTION_VERIFICATION_CONTRACT:
        raise GuidedTeachingLearningFeedbackError("GT6_CORRECTION_VERIFICATION_CONTRACT_UNSUPPORTED")
    if item.get("verified") is not True or item.get("ok") is not True:
        raise GuidedTeachingLearningFeedbackError("GT6_POSITIVE_GT4_VERIFICATION_REQUIRED")
    if _stable_text(item.get("outcome")) != "VERIFIED":
        raise GuidedTeachingLearningFeedbackError("GT6_GT4_VERIFICATION_OUTCOME_INVALID")
    session_id = _identifier(item.get("session_id"), code="GT6_GT4_SESSION_ID_INVALID")
    if session_id != _stable_text(session.get("session_id")):
        raise GuidedTeachingLearningFeedbackError("GT6_GT4_SESSION_MISMATCH")
    verification_ref = _identifier(item.get("verification_ref"), code="GT6_GT4_VERIFICATION_REF_REQUIRED")
    expected_ref = "teaching-correction-verification:sha256:" + sha256(
        _canonical_json(_verification_semantic_payload(item)).encode("utf-8")
    ).hexdigest()
    if verification_ref != expected_ref:
        raise GuidedTeachingLearningFeedbackError("GT6_GT4_VERIFICATION_REF_MISMATCH")
    if verification_ref not in list(session.get("verification_refs", []) or []):
        raise GuidedTeachingLearningFeedbackError("GT6_GT4_VERIFICATION_NOT_REGISTERED_ON_SESSION")
    correction_ref = _identifier(item.get("correction_evidence_ref"), code="GT6_CORRECTION_EVIDENCE_REF_REQUIRED")
    registered = False
    for correction in list(session.get("human_corrections", []) or []):
        refs = list(correction.get("evidence_refs", []) or []) if isinstance(correction, Mapping) else []
        if correction_ref in refs:
            registered = True
            break
    if not registered:
        raise GuidedTeachingLearningFeedbackError("GT6_CORRECTION_NOT_REGISTERED_ON_SESSION")
    grounding = item.get("grounding") if isinstance(item.get("grounding"), Mapping) else {}
    if grounding.get("grounded") is not True:
        raise GuidedTeachingLearningFeedbackError("GT6_GT4_FRESH_GROUNDING_REQUIRED")
    return item


def _successful_action_attempt(session: Mapping[str, Any], result_ref: str) -> dict[str, Any] | None:
    matches = []
    for attempt in list(session.get("attempts", []) or []):
        if not isinstance(attempt, Mapping):
            continue
        if (
            _stable_text(attempt.get("attempt_kind")) == ATTEMPT_ACTION
            and _stable_text(attempt.get("outcome")) == "SUCCEEDED"
            and _stable_text(attempt.get("result_ref")) == result_ref
        ):
            matches.append(dict(attempt))
    if len(matches) > 1:
        raise GuidedTeachingLearningFeedbackError("GT6_ACTION_ATTEMPT_AMBIGUOUS")
    return matches[0] if matches else None


def _validate_action_result(value: Any, session: Mapping[str, Any], verification_ref: str,
                            application_run_owner: Any = None) -> tuple[dict[str, Any], bool]:
    if value is None:
        return {}, False
    item = _mapping(value, code="GT6_ACTION_RESULT_OBJECT_REQUIRED")
    if item.get("schema") != GUIDED_TEACHING_ACTION_TEACHING_SCHEMA:
        raise GuidedTeachingLearningFeedbackError("GT6_ACTION_RESULT_SCHEMA_UNSUPPORTED")
    if item.get("contract") != GUIDED_TEACHING_ACTION_TEACHING_CONTRACT:
        raise GuidedTeachingLearningFeedbackError("GT6_ACTION_RESULT_CONTRACT_UNSUPPORTED")
    if item.get("ok") is not True or _stable_text(item.get("stage")) != "completed":
        raise GuidedTeachingLearningFeedbackError("GT6_SUCCESSFUL_GT5_ACTION_REQUIRED")
    result_ref = _identifier(item.get("result_ref"), code="GT6_ACTION_RESULT_REF_REQUIRED")
    attempt = _successful_action_attempt(session, result_ref)
    if attempt is None:
        raise GuidedTeachingLearningFeedbackError("GT6_GT5_ACTION_RESULT_NOT_REGISTERED_ON_SESSION")
    registered_payload = item.get("action_evidence")
    if not isinstance(registered_payload, Mapping) or result_ref != (
        "teaching-action-attempt-result:sha256:" + sha256(_canonical_json(registered_payload).encode("utf-8")).hexdigest()
    ):
        raise GuidedTeachingLearningFeedbackError("GT6_REGISTERED_ACTION_PAYLOAD_REQUIRED")
    if (registered_payload.get("session_id") != session.get("session_id")
        or registered_payload.get("verification_ref") != verification_ref
        or registered_payload.get("run") != item.get("run")
        or registered_payload.get("postcondition") != item.get("postcondition")):
        raise GuidedTeachingLearningFeedbackError("GT6_REGISTERED_ACTION_PAYLOAD_MISMATCH")
    verification = item.get("verification") if isinstance(item.get("verification"), Mapping) else {}
    if _stable_text(verification.get("verification_ref")) != verification_ref:
        raise GuidedTeachingLearningFeedbackError("GT6_GT5_GT4_VERIFICATION_REF_MISMATCH")
    run = item.get("run") if isinstance(item.get("run"), Mapping) else {}
    if (
        run.get("canonical_product_service") is not True
        or run.get("unique_runner") is not True
        or run.get("second_runner") is not False
        or _stable_text(run.get("lifecycle_state")) != "SUCCEEDED"
    ):
        raise GuidedTeachingLearningFeedbackError("GT6_CANONICAL_ACTION_PROVENANCE_INVALID")
    if run.get("executable_identity_pinned_before_submission") is not True:
        raise GuidedTeachingLearningFeedbackError("GT6_EXECUTABLE_IDENTITY_NOT_PINNED_BEFORE_SUBMISSION")
    if run.get("terminal_executable_identity_confirmed") is not True:
        raise GuidedTeachingLearningFeedbackError("GT6_TERMINAL_EXECUTABLE_IDENTITY_NOT_CONFIRMED")
    try:
        executable_identity = validate_saved_blueprint_executable_identity(
            run.get("verified_executable_identity")
        )
    except SavedBlueprintExecutableIdentityError as exc:
        raise GuidedTeachingLearningFeedbackError(
            f"GT6_VERIFIED_EXECUTABLE_IDENTITY_INVALID:{exc.code}"
        ) from exc
    run_path = _stable_text(run.get("blueprint_path"))
    if not run_path or str(Path(run_path).expanduser().resolve(strict=False)) != executable_identity["blueprint_path"]:
        raise GuidedTeachingLearningFeedbackError("GT6_EXECUTABLE_IDENTITY_PATH_MISMATCH")
    if _stable_text(run.get("terminal_blueprint_identity_schema")) != executable_identity["blueprint_identity_schema"]:
        raise GuidedTeachingLearningFeedbackError("GT6_TERMINAL_BLUEPRINT_IDENTITY_SCHEMA_MISMATCH")
    if _stable_text(run.get("terminal_blueprint_identity")) != executable_identity["blueprint_identity"]:
        raise GuidedTeachingLearningFeedbackError("GT6_TERMINAL_BLUEPRINT_IDENTITY_MISMATCH")
    from automation_studio.saved_blueprint_executable_identity import verify_current_saved_blueprint_executable_identity
    verify_current_saved_blueprint_executable_identity(run_path, executable_identity)
    resolver = getattr(application_run_owner, "revalidate_terminal_evidence", None)
    if not callable(resolver):
        raise GuidedTeachingLearningFeedbackError("GT6_APPLICATION_RUN_OWNER_REQUIRED")
    try:
        from automation_studio.product_run_viewmodel import thaw_value
        terminal_receipt = resolver(_stable_text(run.get("run_id")), expected_receipt=thaw_value(tuple(run.get("receipt_summary") or ())))
    except Exception as exc:
        raise GuidedTeachingLearningFeedbackError("GT6_CANONICAL_OWNER_REVALIDATION_FAILED", str(exc)) from exc
    truth = terminal_receipt_truth(terminal_receipt)
    if not truth["execution_succeeded"] or not truth["body_clean"]:
        raise GuidedTeachingLearningFeedbackError("GT6_CANONICAL_TERMINAL_RELEASE_REQUIRED")
    postcondition = item.get("postcondition") if isinstance(item.get("postcondition"), Mapping) else {}
    semantic_effect_verified = bool(postcondition.get("requested")) and postcondition.get("observed") is True
    if semantic_effect_verified:
        result = postcondition.get("verification_result") or {}
        producer_receipt = getattr(application_run_owner, "revalidate_postcondition_evidence", None)
        try:
            if not callable(producer_receipt):
                raise ValueError("CAUSAL_VERIFICATION_PRODUCER_RECEIPT_REQUIRED")
            producer_receipt(_stable_text(run.get("run_id")), expected_verification=result)
        except Exception as exc:
            raise GuidedTeachingLearningFeedbackError("GT6_CAUSAL_PRODUCER_REVALIDATION_FAILED", str(exc)) from exc
        if not terminal_receipt_truth(terminal_receipt,
            postcondition_verification=result)["verified_learning_eligible"]:
            raise GuidedTeachingLearningFeedbackError("GT6_CAUSALLY_VERIFIED_EFFECT_REQUIRED")
    item["canonical_owner_receipt"] = deepcopy(terminal_receipt)
    return item, semantic_effect_verified


def verified_action_learning_eligible(action: Mapping[str, Any]) -> bool:
    """Project GT6's persisted owner-attested facts, never infer new run success.

    Consumers read this through the existing exact GT6 repository and review
    owner. Hashes bind evidence; they are not authentication signatures.
    """
    payload = action.get("registered_action_evidence")
    receipt = action.get("canonical_owner_receipt")
    post = action.get("postcondition") or {}
    run = action.get("run") or {}
    if not all(isinstance(item, Mapping) for item in (payload, receipt, post, run)):
        return False
    return bool(action.get("semantic_effect_verified") is True
        and payload.get("run") == run and payload.get("postcondition") == post
        and action.get("result_ref") == "teaching-action-attempt-result:sha256:" + sha256(
            _canonical_json(payload).encode("utf-8")).hexdigest()
        and receipt.get("run_id") == run.get("run_id")
        and receipt.get("source_blueprint_sha256") == (run.get("verified_executable_identity") or {}).get("blueprint_sha256")
        and terminal_receipt_truth(receipt,
            postcondition_verification=post.get("verification_result") or {})["verified_learning_eligible"])


def _source_refs(verification: Mapping[str, Any], action_result: Mapping[str, Any]) -> list[str]:
    refs: list[str] = []
    for candidate in (
        verification.get("correction_evidence_ref"),
        verification.get("verification_ref"),
        verification.get("source_probe_result_ref"),
        verification.get("reobserve_probe_result_ref"),
    ):
        text = _stable_text(candidate)
        if text and text not in refs:
            refs.append(text)
    for candidate in list(verification.get("reobserve_evidence_refs", []) or []):
        text = _stable_text(candidate)
        if text and text not in refs:
            refs.append(text)
    if action_result:
        text = _stable_text(action_result.get("result_ref"))
        if text and text not in refs:
            refs.append(text)
        postcondition = action_result.get("postcondition") if isinstance(action_result.get("postcondition"), Mapping) else {}
        for candidate in list(postcondition.get("evidence_refs", []) or []):
            text = _stable_text(candidate)
            if text and text not in refs:
                refs.append(text)
    return refs


def _candidate(feedback_id: str, kind: str, target: str, refs: Sequence[str]) -> dict[str, Any]:
    payload = {
        "candidate_kind": kind,
        "target_authority": target,
        "source_feedback_id": feedback_id,
        "source_refs": list(dict.fromkeys(str(item) for item in refs if str(item).strip())),
    }
    return {
        "candidate_id": _stable_id("teaching.learning.candidate", payload),
        **payload,
        "review_required": True,
        "candidate_only": True,
        "authoritative": False,
        "automatic_promotion_performed": False,
    }


class GuidedTeachingVerifiedLearningFeedbackService:
    """Durable GT6 evidence closure with no downstream mutation authority."""

    execution_authority = False
    capture_authority = False
    model_provider_invocation_authority = False
    blueprint_mutation_authority = False
    runtime_plan_authority = False
    runner_authority = False
    input_authority = False
    shell_authority = False
    mcp_plugin_execution_authority = False
    training_dataset_mutation_authority = False
    observer_profile_mutation_authority = False
    model_resource_mutation_authority = False
    strategy_memory_mutation_authority = False
    learned_capability_mutation_authority = False
    automatic_promotion_authority = False

    def __init__(
        self,
        *,
        teaching_session_service: TeachingSessionService,
        repository_root: str | Path,
        application_run_owner: Any = None,
        now_ms=None,
    ) -> None:
        self._teaching = teaching_session_service
        self._application_run_owner = application_run_owner
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._repo = IdentityMemoryAuthorityRepository(
            root=Path(repository_root).expanduser().resolve(strict=False),
            authority_kind="guided_teaching_learning_feedback",
            filename="verified_learning_feedback.json",
            state_schema=GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_SCHEMA,
            state_contract=GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_CONTRACT,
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
            reason = f"GT6_REPOSITORY_UNAVAILABLE:{type(exc).__name__}"
        return {
            "schema": GUIDED_TEACHING_LEARNING_FEEDBACK_STATUS_SCHEMA,
            "contract": GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
            "available": available,
            "reason": reason,
            "durable": True,
            "repository_revision": int(state.get("revision", 0) or 0),
            "record_count": len(list(state.get("records", []) or [])),
            "repository_path": self._repo.path.as_posix(),
            "verified_sources_only": True,
            "candidate_only_downstream_projection": True,
            "active_teaching_session_persisted": False,
            "runner_or_input_state_persisted": False,
            "private_chain_of_thought_persisted": False,
            "training_dataset_mutation_authority": False,
            "observer_profile_mutation_authority": False,
            "model_resource_mutation_authority": False,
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

    def recent(self, *, limit: int = 50) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > MAX_QUERY_LIMIT:
            raise GuidedTeachingLearningFeedbackError("GT6_QUERY_LIMIT_INVALID")
        state = self._repo.load()
        records = list(state.get("records", []) or [])[-limit:]
        return {
            "schema": GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_SCHEMA,
            "contract": GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
            "repository_revision": int(state["revision"]),
            "state_hash": state["state_hash"],
            "records": deepcopy(records),
            "count": len(records),
            "durable": True,
            "read_only": True,
        }

    def snapshot(self, *, feedback_id: str) -> dict[str, Any]:
        """Read one exact durable GT6 feedback record without a recent-window scan."""
        feedback_id = _identifier(feedback_id, code="GT6_FEEDBACK_ID_REQUIRED")
        state = self._repo.load()
        matches = [
            item
            for item in list(state.get("records", []) or [])
            if str(item.get("feedback_id", "") or "") == feedback_id
        ]
        if len(matches) > 1:
            raise GuidedTeachingLearningFeedbackError("GT6_FEEDBACK_ID_AMBIGUOUS")
        record = deepcopy(matches[0]) if matches else {}
        return {
            "schema": GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_SCHEMA,
            "contract": GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
            "repository_revision": int(state["revision"]),
            "state_hash": state["state_hash"],
            "found": bool(record),
            "feedback_id": feedback_id,
            "record": record,
            "durable": True,
            "read_only": True,
        }

    def commit(
        self,
        *,
        session_id: str,
        correction_verification: Mapping[str, Any],
        action_result: Mapping[str, Any] | None = None,
        expected_session_revision: int | None = None,
        finalize_teaching_session: bool = True,
    ) -> dict[str, Any]:
        session_id = _identifier(session_id, code="GT6_SESSION_ID_REQUIRED")
        with self._lock:
            session = _session_snapshot(self._teaching, session_id, expected_session_revision)
            if session.get("state") == STATE_COMPLETED and session.get("outcome") == OUTCOME_LEARNED:
                state = self._repo.load()
                matches = [item for item in state["records"] if item["session_id"] == session_id]
                if len(matches) != 1:
                    raise GuidedTeachingLearningFeedbackError("GT6_COMPLETED_SESSION_FEEDBACK_RECORD_MISSING_OR_AMBIGUOUS")
                existing = matches[0]
                if (_stable_text((correction_verification or {}).get("verification_ref")) != existing["correction_verification_ref"]
                    or _stable_text((action_result or {}).get("result_ref")) != existing["action_verification"]["result_ref"]
                    or (action_result is not None and ((action_result.get("run") or {}) != existing["action_verification"]["run"]
                        or (action_result.get("postcondition") or {}) != existing["action_verification"]["postcondition"]))):
                    raise GuidedTeachingLearningFeedbackError("GT6_IDEMPOTENT_SOURCE_CONFLICT")
                return {
                    "schema": GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA,
                    "contract": GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
                    "ok": True,
                    "changed": False,
                    "idempotent": True,
                    "record": deepcopy(matches[0]),
                    "repository_revision": int(state["revision"]),
                    "teaching_session": session,
                    **{key: value for key, value in self.status().items() if key.endswith("authority")},
                }

            verification = _validate_verification(correction_verification, session)
            action, semantic_effect_verified = _validate_action_result(
                action_result,
                session,
                _stable_text(verification.get("verification_ref")),
                self._application_run_owner,
            )
            refs = _source_refs(verification, action)

            identity = {
                "session_id": session_id,
                "source_session_content_hash": _stable_text(session.get("content_hash")),
                "correction_verification_ref": _stable_text(verification.get("verification_ref")),
                "action_result_ref": _stable_text(action.get("result_ref")) if action else "",
            }
            feedback_id = _stable_id("teaching.learning.feedback", identity)
            candidates = [
                _candidate(feedback_id, CANDIDATE_VISUAL_EXEMPLAR, TARGET_EXEMPLAR_RESOURCE, refs),
                _candidate(feedback_id, CANDIDATE_TRAINING_CORRECTION, TARGET_TRAINING_WORKBENCH, refs),
            ]
            if action and semantic_effect_verified:
                candidates.append(_candidate(feedback_id, CANDIDATE_STRATEGY, TARGET_STRATEGY_MEMORY, refs))
                candidates.append(_candidate(feedback_id, CANDIDATE_LEARNED_CAPABILITY, TARGET_LEARNED_CAPABILITY, refs))

            record = {
                "schema": GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA,
                "contract": GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
                "feedback_id": feedback_id,
                "feedback_content_hash": "",
                "session_id": session_id,
                "source_session_revision": int(session.get("session_revision", 0) or 0),
                "source_session_content_hash": _identifier(
                    session.get("content_hash"), code="GT6_SOURCE_SESSION_CONTENT_HASH_REQUIRED"
                ),
                "goal_ref": _identifier(session.get("goal_ref"), code="GT6_GOAL_REF_REQUIRED"),
                "cognitive_state_ref": _stable_text(session.get("cognitive_state_ref")),
                "teaching_subject": _stable_text(session.get("teaching_subject")),
                "correction_evidence_ref": _identifier(
                    verification.get("correction_evidence_ref"), code="GT6_CORRECTION_EVIDENCE_REF_REQUIRED"
                ),
                "correction_verification_ref": _identifier(
                    verification.get("verification_ref"), code="GT6_CORRECTION_VERIFICATION_REF_REQUIRED"
                ),
                "visual_verification": {
                    "bundle_id": _stable_text(verification.get("bundle_id")),
                    "source_probe_result_ref": _stable_text(verification.get("source_probe_result_ref")),
                    "reobserve_probe_result_ref": _stable_text(verification.get("reobserve_probe_result_ref")),
                    "reobserve_evidence_refs": list(verification.get("reobserve_evidence_refs", []) or []),
                    "corrected_reference": deepcopy(verification.get("corrected_reference") or {}),
                    "fresh_scene": deepcopy(verification.get("fresh_scene") or {}),
                    "recognition": deepcopy(verification.get("recognition") or {}),
                    "grounding": deepcopy(verification.get("grounding") or {}),
                    "verified": True,
                },
                "action_verification": {
                    "present": bool(action),
                    "result_ref": _stable_text(action.get("result_ref")) if action else "",
                    "human_instruction_ref": _stable_text(
                        (action.get("teaching_session") or {}).get("attempts", [{}])[-1].get("subject_ref", "")
                    ) if action and isinstance(action.get("teaching_session"), Mapping) and list((action.get("teaching_session") or {}).get("attempts", []) or []) else "",
                    "run": deepcopy(action.get("run") or {}) if action else {},
                    "postcondition": deepcopy(action.get("postcondition") or {}) if action else {},
                    "semantic_effect_verified": bool(semantic_effect_verified),
                    "canonical_owner_receipt": deepcopy(action.get("canonical_owner_receipt") or {}),
                    "registered_action_evidence": deepcopy(action.get("action_evidence") or {}),
                },
                "source_refs": refs,
                "candidates": candidates,
                "durable_verified_learning_feedback": True,
                "public_structured_facts_only": True,
                "restart_safe_evidence_only": True,
                "downstream_review_required": True,
                "private_chain_of_thought_persisted": False,
                "training_dataset_mutated": False,
                "observer_profile_mutated": False,
                "model_resource_mutated": False,
                "strategy_memory_mutated": False,
                "learned_capability_mutated": False,
                "blueprint_mutated": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_authority": False,
                "shell_authority": False,
                "mcp_plugin_execution_authority": False,
                "automatic_promotion_performed": False,
                "committed_at_ms": int(self._now_ms()),
            }
            record["feedback_content_hash"] = _sha256_payload(
                {key: value for key, value in record.items() if key != "feedback_content_hash"}
            )
            record = _validate_record(record)

            state = self._repo.load()
            same_session = [item for item in state["records"] if item["session_id"] == session_id]
            if same_session:
                if len(same_session) == 1 and same_session[0]["feedback_id"] == feedback_id and same_session[0]["feedback_content_hash"] == record["feedback_content_hash"]:
                    changed = False
                    persisted = same_session[0]
                else:
                    raise GuidedTeachingLearningFeedbackError("GT6_SESSION_ALREADY_HAS_DIFFERENT_DURABLE_FEEDBACK")
            else:
                if len(state["records"]) >= MAX_RECORDS:
                    raise GuidedTeachingLearningFeedbackError("GT6_REPOSITORY_RECORD_LIMIT_REACHED")
                target = deepcopy(state)
                target["revision"] = int(state["revision"]) + 1
                target["records"].append(record)
                target["state_hash"] = ""
                target["state_hash"] = state_hash(target)
                try:
                    persisted_state = self._repo.compare_and_swap_write(
                        target, expected_revision=int(state["revision"])
                    )
                except IdentityMemoryRepositoryError as exc:
                    raise GuidedTeachingLearningFeedbackError("GT6_REPOSITORY_CAS_FAILED", str(exc)) from exc
                state = persisted_state
                changed = True
                persisted = record

            terminal_session = session
            if finalize_teaching_session and not bool(session.get("terminal")):
                try:
                    terminal_session = self._teaching.finalize(
                        session_id=session_id,
                        outcome=OUTCOME_LEARNED,
                        reason_code="GT6_VERIFIED_LEARNING_FEEDBACK_DURABLY_COMMITTED",
                        expected_revision=int(session["session_revision"]),
                    )
                except TeachingSessionError as exc:
                    raise GuidedTeachingLearningFeedbackError(
                        "GT6_SESSION_FINALIZATION_CONFLICT_AFTER_DURABLE_COMMIT", str(exc)
                    ) from exc

            return {
                "schema": GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA,
                "contract": GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
                "ok": True,
                "changed": changed,
                "idempotent": not changed,
                "record": deepcopy(persisted),
                "repository_revision": int(state["revision"]),
                "repository_state_hash": state["state_hash"],
                "teaching_session": deepcopy(terminal_session),
                "teaching_session_finalized": bool(terminal_session.get("state") == STATE_COMPLETED),
                "learning_outcome_semantics": "durable_verified_feedback_recorded_not_downstream_truth_promoted",
                **{key: value for key, value in self.status().items() if key.endswith("authority")},
            }


__all__ = [
    "GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA",
    "GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT",
    "GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_SCHEMA",
    "GUIDED_TEACHING_LEARNING_FEEDBACK_STATE_CONTRACT",
    "CANDIDATE_VISUAL_EXEMPLAR",
    "CANDIDATE_TRAINING_CORRECTION",
    "CANDIDATE_STRATEGY",
    "CANDIDATE_LEARNED_CAPABILITY",
    "GuidedTeachingLearningFeedbackError",
    "GuidedTeachingVerifiedLearningFeedbackService",
]
