from __future__ import annotations

"""GTP1 read-only Guided Teaching product projection / classroom ViewModel.

This module projects already-existing GT1..GT6 product facts into one compact,
inspectable classroom snapshot for future Conversation/Qt/list/spatial surfaces.
It is deliberately not a teaching scheduler, planner, admission service or
workflow engine.  It never mutates TeachingSession, never invokes Capture,
models, Training Workbench, Blueprint authoring, RuntimePlan, Runner, Input,
Shell, MCP/Plugin, Strategy Memory or Learned Capability authorities.

The projection answers only human-facing questions such as:

* what is being taught now?
* which stage is the current episode in?
* what public fact explains why it is waiting/blocked?
* which existing product operations are plausible next *options*?
* what human input is currently required?

``next_step_options`` are read-only UI hints, not admission and not execution.
GTP2 owns any future one-turn admission semantics.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Callable, Mapping

from automation_studio.guided_teaching_operation_contract import (
    GUIDED_TEACHING_PRODUCT_OPERATIONS,
    OP_ACTION_ATTEMPT,
    OP_APPEND_EVIDENCE,
    OP_CORRECTION_VERIFY,
    OP_DEMONSTRATION_BEGIN,
    OP_DEMONSTRATION_HANDOFF,
    OP_LEARNING_PROGRESS,
    OP_HUMAN_REVIEW_HANDOFF,
    OP_FAILURE_CORRECTION_COMMIT,
    OP_FAILURE_INSPECTION_PREPARE,
    OP_LEARNING_FEEDBACK_COMMIT,
    OP_SESSION_FINALIZE,
    OP_START,
    OP_VISUAL_PROBE,
)
from automation_studio.teaching_session import (
    ATTEMPT_ACTION,
    ATTEMPT_OBSERVATION,
    OUTCOME_LEARNED,
    STATE_ACTIVE,
    STATE_AWAITING_CORRECTION,
    STATE_AWAITING_EVIDENCE,
    STATE_CANCELLED,
    STATE_COMPLETED,
    STATE_DIAGNOSING,
    STATE_VERIFYING,
    TeachingSessionService,
)


GUIDED_TEACHING_PRODUCT_PROJECTION_SCHEMA = "guided_teaching_product_projection_v0_1"
GUIDED_TEACHING_PRODUCT_PROJECTION_CONTRACT = (
    "read_only_deterministic_projection_of_existing_gt1_gt6_teaching_session_attempt_diagnosis_"
    "correction_verification_and_durable_feedback_facts_into_classroom_stage_blocking_reason_"
    "required_human_input_and_non_authoritative_next_step_options_no_scheduler_no_admission_no_"
    "capture_model_training_blueprint_runtimeplan_runner_input_shell_mcp_strategy_or_capability_"
    "mutation_authority_v0_1"
)

CLASSROOM_IDLE = "IDLE"
CLASSROOM_ACTIVE = "ACTIVE"
CLASSROOM_WAITING = "WAITING"
CLASSROOM_BLOCKED = "BLOCKED"
CLASSROOM_COMPLETED = "COMPLETED"
CLASSROOM_CANCELLED = "CANCELLED"

STAGE_NO_ACTIVE_SESSION = "NO_ACTIVE_SESSION"
STAGE_READY_TO_TRY = "READY_TO_TRY"
STAGE_OBSERVING_DEMONSTRATION = "OBSERVING_DEMONSTRATION"
STAGE_DEMONSTRATION_EVIDENCE_READY = "DEMONSTRATION_EVIDENCE_READY"
STAGE_AWAITING_REFERENCE_EVIDENCE = "AWAITING_REFERENCE_EVIDENCE"
STAGE_REFERENCE_GROUNDED = "REFERENCE_GROUNDED"
STAGE_DIAGNOSING_FAILURE = "DIAGNOSING_FAILURE"
STAGE_AWAITING_HUMAN_CORRECTION = "AWAITING_HUMAN_CORRECTION"
STAGE_CORRECTION_VERIFICATION_READY = "CORRECTION_VERIFICATION_READY"
STAGE_VERIFYING_CORRECTION = "VERIFYING_CORRECTION"
STAGE_VERIFIED_TARGET_READY = "VERIFIED_TARGET_READY"
STAGE_ACTION_ATTEMPT_SUCCEEDED = "ACTION_ATTEMPT_SUCCEEDED"
STAGE_ACTION_ATTEMPT_FAILED = "ACTION_ATTEMPT_FAILED"
STAGE_LEARNING_FEEDBACK_READY = "LEARNING_FEEDBACK_READY"
STAGE_LEARNING_FEEDBACK_RECORDED = "LEARNING_FEEDBACK_RECORDED"
STAGE_COMPLETED = "COMPLETED"
STAGE_CANCELLED = "CANCELLED"


StatusProvider = Callable[[], Mapping[str, Any]]
LearningProgressProvider = Callable[[str], Mapping[str, Any]]
RecentFeedbackProvider = Callable[[int], Mapping[str, Any]]


def _mapping(value: Any) -> dict[str, Any]:
    return deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _list_of_mappings(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [_mapping(item) for item in value if isinstance(item, Mapping)]


def _text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _semantic_hash(payload: Mapping[str, Any]) -> str:
    canonical = {key: value for key, value in payload.items() if key not in {"projection_hash"}}
    return "sha256:" + sha256(_canonical_json(canonical).encode("utf-8")).hexdigest()


def _option(operation: str, reason_code: str, *, human_input_required: bool = False) -> dict[str, Any]:
    return {
        "operation": operation,
        "reason_code": reason_code,
        "human_input_required": bool(human_input_required),
        "admission_authority": False,
        "execution_authority": False,
    }


def _human_input(kind: str = "", reason_code: str = "", *, required: bool = False) -> dict[str, Any]:
    return {
        "required": bool(required),
        "kind": _text(kind),
        "reason_code": _text(reason_code),
    }


def _status_payload(provider: StatusProvider | None) -> dict[str, Any]:
    if provider is None:
        return {}
    try:
        return _mapping(provider())
    except Exception:
        return {}


def _safe_status(provider: StatusProvider | None) -> dict[str, Any]:
    if provider is None:
        return {"available": False, "reason": "SERVICE_NOT_WIRED"}
    payload = _status_payload(provider)
    if not payload:
        return {"available": False, "reason": "STATUS_UNAVAILABLE"}
    return {
        "available": bool(payload.get("available", True)),
        "reason": _text(payload.get("reason")),
        "schema": _text(payload.get("schema")),
    }


def _learning_progress_payload(
    provider: LearningProgressProvider | None,
    session_id: str,
) -> dict[str, Any]:
    if provider is None or not session_id:
        return {}
    try:
        return _mapping(provider(session_id))
    except Exception:
        return {}


def _latest(items: list[dict[str, Any]]) -> dict[str, Any]:
    return items[-1] if items else {}


def _feedback_for_session(provider: RecentFeedbackProvider | None, session_id: str) -> dict[str, Any]:
    if provider is None or not session_id:
        return {}
    try:
        payload = _mapping(provider(1000))
    except Exception:
        return {}
    records = _list_of_mappings(payload.get("records"))
    matches = [record for record in records if _text(record.get("session_id")) == session_id]
    return matches[-1] if matches else {}


class GuidedTeachingProductProjectionService:
    """Pure read-only GTP1 classroom projection over existing GT authorities."""

    def __init__(
        self,
        *,
        teaching_session_service: TeachingSessionService,
        visual_probe_status: StatusProvider | None = None,
        failure_inspection_status: StatusProvider | None = None,
        correction_verification_status: StatusProvider | None = None,
        action_teaching_status: StatusProvider | None = None,
        learning_feedback_status: StatusProvider | None = None,
        demonstration_observation_status: StatusProvider | None = None,
        learning_progress_snapshot: LearningProgressProvider | None = None,
        recent_feedback: RecentFeedbackProvider | None = None,
    ) -> None:
        self._teaching = teaching_session_service
        self._visual_probe_status = visual_probe_status
        self._failure_inspection_status = failure_inspection_status
        self._correction_verification_status = correction_verification_status
        self._action_teaching_status = action_teaching_status
        self._learning_feedback_status = learning_feedback_status
        self._demonstration_observation_status = demonstration_observation_status
        self._learning_progress_snapshot = learning_progress_snapshot
        self._recent_feedback = recent_feedback

    def status(self) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_PRODUCT_PROJECTION_SCHEMA,
            "contract": GUIDED_TEACHING_PRODUCT_PROJECTION_CONTRACT,
            "available": True,
            "read_only": True,
            "deterministic_projection": True,
            "owns_teaching_state": False,
            "scheduler_authority": False,
            "admission_authority": False,
            "conversation_or_ui_orchestration_authority": False,
            "capture_authority": False,
            "model_provider_invocation_authority": False,
            "training_workbench_mutation_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "strategy_memory_mutation_authority": False,
            "learned_capability_mutation_authority": False,
            "automatic_promotion_authority": False,
            "next_step_options_are_admission": False,
        }

    def snapshot(self, *, session_id: str = "") -> dict[str, Any]:
        source = self._teaching.snapshot(session_id=session_id)
        if not bool(source.get("found", False)):
            payload = {
                "schema": GUIDED_TEACHING_PRODUCT_PROJECTION_SCHEMA,
                "contract": GUIDED_TEACHING_PRODUCT_PROJECTION_CONTRACT,
                "found": False,
                "active_session_id": _text(source.get("active_session_id")),
                "classroom_state": CLASSROOM_IDLE,
                "stage": STAGE_NO_ACTIVE_SESSION,
                "teaching_subject": "",
                "goal_ref": "",
                "cognitive_state_ref": "",
                "blocking": False,
                "blocking_reason": "",
                "required_human_input": _human_input(
                    "teaching_subject_or_goal",
                    "GTP1_NO_ACTIVE_TEACHING_SESSION",
                    required=True,
                ),
                "next_step_options": [
                    _option(OP_START, "GTP1_START_NEW_TEACHING_SESSION", human_input_required=True)
                ],
                "fact_summary": {
                    "attempt_count": 0,
                    "diagnosis_count": 0,
                    "human_correction_count": 0,
                    "verification_count": 0,
                    "durable_feedback_recorded": False,
                },
                "latest_attempt": {},
                "latest_diagnosis": {},
                "latest_human_correction": {},
                "durable_feedback": {},
                "service_availability": self._service_availability(),
                **self.status(),
            }
            payload["projection_hash"] = _semantic_hash(payload)
            return payload

        session = _mapping(source.get("session"))
        session_id_value = _text(session.get("session_id"))
        attempts = _list_of_mappings(session.get("attempts"))
        diagnoses = _list_of_mappings(session.get("diagnoses"))
        corrections = _list_of_mappings(session.get("human_corrections"))
        verification_refs = [str(item) for item in list(session.get("verification_refs", []) or []) if _text(item)]
        latest_attempt = _latest(attempts)
        latest_diagnosis = _latest(diagnoses)
        latest_correction = _latest(corrections)
        feedback = _feedback_for_session(self._recent_feedback, session_id_value)

        state = _text(session.get("state"))
        outcome = _text(session.get("outcome"))
        demonstration = _status_payload(self._demonstration_observation_status)
        learning_progress = _learning_progress_payload(
            self._learning_progress_snapshot,
            session_id_value,
        )
        stage, classroom_state, blocking, blocking_reason, required_human_input, options = self._derive(
            session=session,
            attempts=attempts,
            diagnoses=diagnoses,
            corrections=corrections,
            verification_refs=verification_refs,
            feedback=feedback,
            demonstration=demonstration,
            learning_progress=learning_progress,
        )

        candidate_kinds = [
            _text(item.get("candidate_kind"))
            for item in _list_of_mappings(feedback.get("candidates"))
            if _text(item.get("candidate_kind"))
        ]
        payload = {
            "schema": GUIDED_TEACHING_PRODUCT_PROJECTION_SCHEMA,
            "contract": GUIDED_TEACHING_PRODUCT_PROJECTION_CONTRACT,
            "found": True,
            "active_session_id": _text(source.get("active_session_id")),
            "session_id": session_id_value,
            "session_revision": int(session.get("session_revision", 0) or 0),
            "session_content_hash": _text(session.get("content_hash")),
            "session_state": state,
            "session_outcome": outcome,
            "classroom_state": classroom_state,
            "stage": stage,
            "teaching_subject": _text(session.get("teaching_subject")),
            "goal_ref": _text(session.get("goal_ref")),
            "cognitive_state_ref": _text(session.get("cognitive_state_ref")),
            "blocking": bool(blocking),
            "blocking_reason": blocking_reason,
            "required_human_input": required_human_input,
            "next_step_options": options,
            "fact_summary": {
                "reference_evidence_count": len(list(session.get("reference_evidence_refs", []) or [])),
                "attempt_count": len(attempts),
                "observation_attempt_count": sum(1 for item in attempts if item.get("attempt_kind") == ATTEMPT_OBSERVATION),
                "action_attempt_count": sum(1 for item in attempts if item.get("attempt_kind") == ATTEMPT_ACTION),
                "diagnosis_count": len(diagnoses),
                "human_correction_count": len(corrections),
                "verification_count": len(verification_refs),
                "durable_feedback_recorded": bool(feedback),
                "durable_feedback_candidate_kinds": candidate_kinds,
            },
            "latest_attempt": latest_attempt,
            "latest_diagnosis": latest_diagnosis,
            "latest_human_correction": latest_correction,
            "latest_verification_ref": verification_refs[-1] if verification_refs else "",
            "learning_progress": {
                "stage": _text(learning_progress.get("stage")),
                "assistant_message": _text(learning_progress.get("assistant_message")),
                "current_demonstration_number": int(
                    learning_progress.get("current_demonstration_number", 0) or 0
                ),
                "completed_demonstration_number": int(
                    learning_progress.get("completed_demonstration_number", 0) or 0
                ),
                "ready_recurrence_source_count": int(
                    learning_progress.get("ready_recurrence_source_count", 0) or 0
                ),
                "automatic_batch_size": int(
                    learning_progress.get("automatic_batch_size", 0) or 0
                ),
                "remaining_demonstrations_after_current": int(
                    learning_progress.get("remaining_demonstrations_after_current", 0) or 0
                ),
                "remaining_demonstrations_for_next_batch": int(
                    learning_progress.get("remaining_demonstrations_for_next_batch", 0) or 0
                ),
                "primitive_support_guidance": deepcopy(
                    _mapping(learning_progress.get("primitive_support_guidance"))
                ),
                "workflow_subject_id": _text(learning_progress.get("workflow_subject_id")),
                "grounding_review_request_id": _text(learning_progress.get("grounding_review_request_id")),
                "recommended_inspector_route": _text(learning_progress.get("recommended_inspector_route")),
                "human_review_handoff_available": bool(
                    learning_progress.get("human_review_handoff_available", False)
                ),
                "read_only": bool(learning_progress.get("read_only", False)),
            },
            "demonstration_observation": {
                "latest_teaching_session_id": _text(demonstration.get("latest_teaching_session_id")),
                "guided_teaching_demonstration_armed": bool(demonstration.get("guided_teaching_demonstration_armed", False)),
                "foreground_safe_completion_required": bool(demonstration.get("foreground_safe_completion_required", False)),
                "foreground_safe_completion_hotkey": _text(demonstration.get("foreground_safe_completion_hotkey")),
                "current_demonstration_number": int(
                    demonstration.get("current_demonstration_number", 0) or 0
                ),
                "automatic_recurrence_batch_size": int(
                    demonstration.get("automatic_recurrence_batch_size", 0) or 0
                ),
                "remaining_demonstrations_after_current": int(
                    demonstration.get("remaining_demonstrations_after_current", 0) or 0
                ),
                "recurrence_progress_from_existing_ls3": bool(
                    demonstration.get("recurrence_progress_from_existing_ls3", False)
                ),
                "committed_evidence_found": bool(demonstration.get("committed_evidence_found", False)),
                "evidence_handoff_ready": bool(demonstration.get("evidence_handoff_ready", False)),
                "evidence_handoff_completed": bool(demonstration.get("evidence_handoff_completed", False)),
                "conversation_may_stop_recording": bool(demonstration.get("conversation_may_stop_recording", False)),
            },
            "durable_feedback": {
                "present": bool(feedback),
                "feedback_id": _text(feedback.get("feedback_id")),
                "feedback_content_hash": _text(feedback.get("feedback_content_hash")),
                "downstream_review_required": bool(feedback.get("downstream_review_required", False)),
                "candidate_kinds": candidate_kinds,
                "automatic_promotion_performed": bool(feedback.get("automatic_promotion_performed", False)),
            },
            "service_availability": self._service_availability(),
            "source_authority": {
                "teaching_session_schema": _text(session.get("schema")),
                "teaching_session_contract": _text(session.get("contract")),
                "projection_owns_source_facts": False,
            },
            **self.status(),
        }
        payload["projection_hash"] = _semantic_hash(payload)
        return payload

    def _service_availability(self) -> dict[str, Any]:
        return {
            "visual_probe": _safe_status(self._visual_probe_status),
            "failure_inspection": _safe_status(self._failure_inspection_status),
            "correction_verification": _safe_status(self._correction_verification_status),
            "action_teaching": _safe_status(self._action_teaching_status),
            "learning_feedback": _safe_status(self._learning_feedback_status),
            "demonstration_observation": _safe_status(self._demonstration_observation_status),
            "learning_progress": {
                "available": self._learning_progress_snapshot is not None,
                "reason": "" if self._learning_progress_snapshot is not None else "SERVICE_NOT_WIRED",
            },
        }

    @staticmethod
    def _derive(
        *,
        session: Mapping[str, Any],
        attempts: list[dict[str, Any]],
        diagnoses: list[dict[str, Any]],
        corrections: list[dict[str, Any]],
        verification_refs: list[str],
        feedback: Mapping[str, Any],
        demonstration: Mapping[str, Any],
        learning_progress: Mapping[str, Any],
    ) -> tuple[str, str, bool, str, dict[str, Any], list[dict[str, Any]]]:
        state = _text(session.get("state"))
        outcome = _text(session.get("outcome"))
        latest_attempt = _latest(attempts)
        latest_diagnosis = _latest(diagnoses)

        if state == STATE_CANCELLED:
            return (
                STAGE_CANCELLED,
                CLASSROOM_CANCELLED,
                False,
                _text(session.get("outcome_reason_code")),
                _human_input(),
                [],
            )
        if state == STATE_COMPLETED:
            stage = STAGE_LEARNING_FEEDBACK_RECORDED if feedback and outcome == OUTCOME_LEARNED else STAGE_COMPLETED
            return stage, CLASSROOM_COMPLETED, False, "", _human_input(), []
        demonstration_matches_session = (
            _text(demonstration.get("latest_teaching_session_id"))
            == _text(session.get("session_id"))
        )
        if state == STATE_ACTIVE and demonstration_matches_session:
            if bool(demonstration.get("guided_teaching_demonstration_armed", False)):
                return (
                    STAGE_OBSERVING_DEMONSTRATION,
                    CLASSROOM_WAITING,
                    True,
                    "GTP1_FOREGROUND_SAFE_DEMONSTRATION_COMPLETION_REQUIRED",
                    _human_input(
                        "foreground_safe_completion_hotkey",
                        "GTP1_KEEP_EXACT_TARGET_FOREGROUND_AND_USE_RESERVED_COMPLETION_HOTKEY",
                        required=True,
                    ),
                    [
                        _option(
                            OP_LEARNING_PROGRESS,
                            "GTP1_READ_ONLY_LEARNING_PROGRESS_WHILE_DEMONSTRATION_ACTIVE",
                        )
                    ],
                )
            if bool(demonstration.get("evidence_handoff_ready", False)):
                return (
                    STAGE_DEMONSTRATION_EVIDENCE_READY,
                    CLASSROOM_ACTIVE,
                    False,
                    "",
                    _human_input(),
                    [
                        _option(
                            OP_DEMONSTRATION_HANDOFF,
                            "GTP1_COMMITTED_DEMONSTRATION_EVIDENCE_READY_FOR_EXISTING_LS3_HANDOFF",
                        ),
                        _option(
                            OP_LEARNING_PROGRESS,
                            "GTP1_READ_ONLY_LEARNING_PROGRESS_FOR_COMMITTED_DEMONSTRATION",
                        ),
                    ],
                )

        if state == STATE_AWAITING_EVIDENCE:
            return (
                STAGE_AWAITING_REFERENCE_EVIDENCE,
                CLASSROOM_WAITING,
                True,
                "GTP1_REFERENCE_EVIDENCE_REQUIRED",
                _human_input("reference_evidence", "GTP1_REFERENCE_EVIDENCE_REQUIRED", required=True),
                [
                    _option(OP_APPEND_EVIDENCE, "GTP1_APPEND_REFERENCE_EVIDENCE", human_input_required=True),
                    _option(OP_VISUAL_PROBE, "GTP1_TRY_REFERENCE_VISUAL_PROBE", human_input_required=True),
                ],
            )
        if state == STATE_DIAGNOSING:
            return (
                STAGE_DIAGNOSING_FAILURE,
                CLASSROOM_ACTIVE,
                False,
                _text(latest_diagnosis.get("reason_code")),
                _human_input(),
                [_option(OP_FAILURE_INSPECTION_PREPARE, "GTP1_PREPARE_EXACT_FAILURE_INSPECTION")],
            )
        if state == STATE_AWAITING_CORRECTION:
            reason = _text(latest_diagnosis.get("reason_code")) or "GTP1_HUMAN_CORRECTION_REQUIRED"
            return (
                STAGE_AWAITING_HUMAN_CORRECTION,
                CLASSROOM_WAITING,
                True,
                reason,
                _human_input("human_correction", reason, required=True),
                [_option(OP_FAILURE_CORRECTION_COMMIT, "GTP1_COMMIT_REVIEWED_HUMAN_CORRECTION", human_input_required=True)],
            )
        if state == STATE_VERIFYING:
            return (
                STAGE_VERIFYING_CORRECTION,
                CLASSROOM_ACTIVE,
                False,
                "",
                _human_input(),
                [_option(OP_CORRECTION_VERIFY, "GTP1_REOBSERVE_AND_VERIFY_CORRECTION")],
            )

        # ACTIVE is the normal GT1 inter-operation state.
        if feedback:
            return (
                STAGE_LEARNING_FEEDBACK_RECORDED,
                CLASSROOM_ACTIVE,
                False,
                "",
                _human_input(),
                [_option(OP_SESSION_FINALIZE, "GTP1_DURABLE_FEEDBACK_ALREADY_RECORDED_OPTIONAL_SESSION_FINALIZE")],
            )
        if corrections and not verification_refs:
            return (
                STAGE_CORRECTION_VERIFICATION_READY,
                CLASSROOM_ACTIVE,
                False,
                "",
                _human_input(),
                [_option(OP_CORRECTION_VERIFY, "GTP1_HUMAN_CORRECTION_REQUIRES_FRESH_REOBSERVE_VERIFICATION")],
            )
        if verification_refs:
            action_attempts = [item for item in attempts if item.get("attempt_kind") == ATTEMPT_ACTION]
            latest_action = _latest(action_attempts)
            if latest_action:
                if _text(latest_action.get("outcome")) == "SUCCEEDED":
                    return (
                        STAGE_LEARNING_FEEDBACK_READY,
                        CLASSROOM_ACTIVE,
                        False,
                        "",
                        _human_input(),
                        [_option(OP_LEARNING_FEEDBACK_COMMIT, "GTP1_VERIFIED_EVIDENCE_READY_FOR_DURABLE_FEEDBACK")],
                    )
                return (
                    STAGE_ACTION_ATTEMPT_FAILED,
                    CLASSROOM_BLOCKED,
                    True,
                    _text(latest_action.get("reason_code")) or "GTP1_ACTION_ATTEMPT_FAILED",
                    _human_input("human_correction", "GTP1_ACTION_ATTEMPT_FAILED", required=True),
                    [_option(OP_FAILURE_CORRECTION_COMMIT, "GTP1_ACTION_FAILURE_REQUIRES_HUMAN_CORRECTION", human_input_required=True)],
                )
            return (
                STAGE_VERIFIED_TARGET_READY,
                CLASSROOM_ACTIVE,
                False,
                "",
                _human_input(),
                [
                    _option(OP_ACTION_ATTEMPT, "GTP1_VERIFIED_TARGET_READY_FOR_TAUGHT_ACTION", human_input_required=True),
                    _option(OP_LEARNING_FEEDBACK_COMMIT, "GTP1_VERIFIED_VISUAL_CORRECTION_READY_FOR_VISUAL_ONLY_FEEDBACK"),
                ],
            )

        if latest_attempt:
            if latest_attempt.get("attempt_kind") == ATTEMPT_OBSERVATION and _text(latest_attempt.get("outcome")) == "SUCCEEDED":
                # Current GT5 action teaching intentionally requires a GT3/GT4
                # correction bundle.  GTP1 makes that existing product fact
                # visible instead of pretending a direct GT2 success can execute.
                return (
                    STAGE_REFERENCE_GROUNDED,
                    CLASSROOM_BLOCKED,
                    True,
                    "GTP1_GT5_ACTION_CONTEXT_REQUIRES_VERIFIED_CORRECTION_BUNDLE",
                    _human_input(
                        "followup_teaching_decision",
                        "GTP1_REFERENCE_GROUNDED_BUT_NO_VERIFIED_CORRECTION_ACTION_CONTEXT",
                        required=True,
                    ),
                    [],
                )
            if _text(latest_attempt.get("outcome")) in {"FAILED", "INCONCLUSIVE"}:
                return (
                    STAGE_DIAGNOSING_FAILURE,
                    CLASSROOM_ACTIVE,
                    False,
                    _text(latest_attempt.get("reason_code")),
                    _human_input(),
                    [_option(OP_FAILURE_INSPECTION_PREPARE, "GTP1_FAILED_ATTEMPT_READY_FOR_FAILURE_INSPECTION")],
                )

        ready_options = [
            _option(OP_VISUAL_PROBE, "GTP1_START_REFERENCE_VISUAL_PERCEPTION_PROBE", human_input_required=True),
            _option(OP_DEMONSTRATION_BEGIN, "GTP1_START_SUPERVISED_HUMAN_DEMONSTRATION", human_input_required=True),
            _option(OP_LEARNING_PROGRESS, "GTP1_READ_ONLY_LEARNING_PROGRESS"),
        ]
        progress_stage = _text(learning_progress.get("stage"))
        review_handoff_available = (
            progress_stage == "GROUNDING_REVIEW_REQUIRED"
            or (
                progress_stage == "WORKFLOW_SUBJECT_READY"
                and bool(learning_progress.get("human_review_handoff_available", False))
            )
        )
        if review_handoff_available:
            ready_options.append(
                _option(
                    OP_HUMAN_REVIEW_HANDOFF,
                    "GTP1_EXISTING_HUMAN_REVIEW_SURFACE_HANDOFF_READY",
                    human_input_required=True,
                )
            )
        return (
            STAGE_READY_TO_TRY,
            CLASSROOM_ACTIVE,
            False,
            "",
            _human_input("reference_image_or_teaching_instruction", "GTP1_READY_FOR_FIRST_TEACHING_TRY", required=True),
            ready_options,
        )


__all__ = [
    "GUIDED_TEACHING_PRODUCT_PROJECTION_SCHEMA",
    "GUIDED_TEACHING_PRODUCT_PROJECTION_CONTRACT",
    "GuidedTeachingProductProjectionService",
    "GUIDED_TEACHING_PRODUCT_OPERATIONS",
    "OP_START",
    "OP_APPEND_EVIDENCE",
    "OP_VISUAL_PROBE",
    "OP_FAILURE_INSPECTION_PREPARE",
    "OP_FAILURE_CORRECTION_COMMIT",
    "OP_CORRECTION_VERIFY",
    "OP_DEMONSTRATION_BEGIN",
    "OP_DEMONSTRATION_HANDOFF",
    "OP_LEARNING_PROGRESS",
    "OP_HUMAN_REVIEW_HANDOFF",
    "OP_ACTION_ATTEMPT",
    "OP_LEARNING_FEEDBACK_COMMIT",
    "OP_SESSION_FINALIZE",
    "STAGE_NO_ACTIVE_SESSION",
    "STAGE_READY_TO_TRY",
    "STAGE_OBSERVING_DEMONSTRATION",
    "STAGE_DEMONSTRATION_EVIDENCE_READY",
    "STAGE_AWAITING_REFERENCE_EVIDENCE",
    "STAGE_REFERENCE_GROUNDED",
    "STAGE_DIAGNOSING_FAILURE",
    "STAGE_AWAITING_HUMAN_CORRECTION",
    "STAGE_CORRECTION_VERIFICATION_READY",
    "STAGE_VERIFYING_CORRECTION",
    "STAGE_VERIFIED_TARGET_READY",
    "STAGE_ACTION_ATTEMPT_FAILED",
    "STAGE_LEARNING_FEEDBACK_READY",
    "STAGE_LEARNING_FEEDBACK_RECORDED",
]
