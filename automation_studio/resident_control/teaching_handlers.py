from __future__ import annotations

"""Guided-teaching IPC handlers extracted from resident_local_control.py."""

from typing import Any, Mapping

from automation_studio.resident_control.common import UNHANDLED
from automation_studio.resident_local_control import (
    CONTROL_TEACHING_ACTION_ATTEMPT,
    CONTROL_TEACHING_ACTION_STATUS,
    CONTROL_TEACHING_ACTUATION_CONTEXT_BIND,
    CONTROL_TEACHING_ACTUATION_CONTEXT_CLEAR,
    CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT,
    CONTROL_TEACHING_ACTUATION_CONTEXT_STATUS,
    CONTROL_TEACHING_CLASSROOM_PROJECTION,
    CONTROL_TEACHING_CONVERSATION_CANCEL,
    CONTROL_TEACHING_CONVERSATION_PREVIEW,
    CONTROL_TEACHING_CONVERSATION_STATUS,
    CONTROL_TEACHING_CONVERSATION_TURN,
    CONTROL_TEACHING_CORRECTION_VERIFICATION_STATUS,
    CONTROL_TEACHING_CORRECTION_VERIFY,
    CONTROL_TEACHING_FAILURE_CORRECTION_COMMIT,
    CONTROL_TEACHING_FAILURE_INSPECTION_PREPARE,
    CONTROL_TEACHING_FAILURE_INSPECTION_SNAPSHOT,
    CONTROL_TEACHING_FAILURE_INSPECTION_STATUS,
    CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SNAPSHOT,
    CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATUS,
    CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_SNAPSHOT,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_STATUS,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION,
    CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION_STATUS,
    CONTROL_TEACHING_LEARNING_FEEDBACK_COMMIT,
    CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT,
    CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS,
    CONTROL_TEACHING_SESSION_APPEND_EVIDENCE,
    CONTROL_TEACHING_SESSION_CANCEL,
    CONTROL_TEACHING_SESSION_FINALIZE,
    CONTROL_TEACHING_SESSION_RECORD_ATTEMPT,
    CONTROL_TEACHING_SESSION_RECORD_CORRECTION,
    CONTROL_TEACHING_SESSION_RECORD_DIAGNOSIS,
    CONTROL_TEACHING_SESSION_RECORD_VERIFICATION,
    CONTROL_TEACHING_SESSION_SNAPSHOT,
    CONTROL_TEACHING_SESSION_START,
    CONTROL_TEACHING_SESSION_STATUS,
    CONTROL_TEACHING_SESSION_TRANSITION,
    CONTROL_TEACHING_TURN_ADMIT,
    CONTROL_TEACHING_TURN_DISPATCH,
    CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT,
    CONTROL_TEACHING_TURN_DISPATCH_STATUS,
    CONTROL_TEACHING_TURN_SNAPSHOT,
    CONTROL_TEACHING_TURN_STATUS,
    CONTROL_TEACHING_VISUAL_PROBE,
    _strict_keys,
)


def dispatch_teaching_operation(self: Any, operation: str, payload: Mapping[str, Any]) -> Any:
    if not operation.startswith("teaching_"):
        return UNHANDLED
    if operation == CONTROL_TEACHING_SESSION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_session_service is None:
            return {
                "available": False,
                "reason": "TEACHING_SESSION_SERVICE_UNAVAILABLE",
                "execution_authority": False,
            }
        return self._teaching_session_service.status()

    if operation == CONTROL_TEACHING_SESSION_SNAPSHOT:
        _strict_keys(payload, allowed={"session_id"})
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        return self._teaching_session_service.snapshot(
            session_id=str(payload.get("session_id", "") or ""),
        )

    if operation == CONTROL_TEACHING_VISUAL_PROBE:
        _strict_keys(
            payload,
            allowed={
                "session_id",
                "reference_image_path",
                "minimum_similarity",
                "artifact_role",
                "expected_session_revision",
            },
            required={"session_id", "reference_image_path"},
        )
        if self._teaching_visual_probe_service is None:
            raise RuntimeError("TEACHING_VISUAL_PROBE_SERVICE_UNAVAILABLE")
        return self._teaching_visual_probe_service.probe(
            session_id=str(payload["session_id"]),
            reference_image_path=str(payload["reference_image_path"]),
            minimum_similarity=payload.get("minimum_similarity", 0.98),
            artifact_role=str(payload.get("artifact_role", "desktop_full") or "desktop_full"),
            expected_session_revision=payload.get("expected_session_revision"),
        )

    if operation == CONTROL_TEACHING_FAILURE_INSPECTION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_failure_inspection_service is None:
            return {
                "available": False,
                "reason": "TEACHING_FAILURE_INSPECTION_SERVICE_UNAVAILABLE",
                "execution_authority": False,
            }
        return self._teaching_failure_inspection_service.status()

    if operation == CONTROL_TEACHING_FAILURE_INSPECTION_PREPARE:
        _strict_keys(
            payload,
            allowed={"session_id", "probe_result", "expected_session_revision"},
            required={"session_id", "probe_result"},
        )
        if self._teaching_failure_inspection_service is None:
            raise RuntimeError("TEACHING_FAILURE_INSPECTION_SERVICE_UNAVAILABLE")
        probe_result = payload.get("probe_result")
        if not isinstance(probe_result, Mapping):
            raise ValueError("TEACHING_FAILURE_INSPECTION_PROBE_RESULT_OBJECT_REQUIRED")
        return self._teaching_failure_inspection_service.prepare(
            session_id=str(payload["session_id"]),
            probe_result=probe_result,
            expected_session_revision=payload.get("expected_session_revision"),
        )

    if operation == CONTROL_TEACHING_FAILURE_INSPECTION_SNAPSHOT:
        _strict_keys(payload, allowed={"bundle_id"}, required={"bundle_id"})
        if self._teaching_failure_inspection_service is None:
            raise RuntimeError("TEACHING_FAILURE_INSPECTION_SERVICE_UNAVAILABLE")
        return self._teaching_failure_inspection_service.snapshot(bundle_id=str(payload["bundle_id"]))

    if operation == CONTROL_TEACHING_FAILURE_CORRECTION_COMMIT:
        _strict_keys(
            payload,
            allowed={"bundle_id", "expected_project_revision", "expected_session_revision"},
            required={"bundle_id"},
        )
        if self._teaching_failure_inspection_service is None:
            raise RuntimeError("TEACHING_FAILURE_INSPECTION_SERVICE_UNAVAILABLE")
        return self._teaching_failure_inspection_service.commit_human_correction(
            bundle_id=str(payload["bundle_id"]),
            expected_project_revision=payload.get("expected_project_revision"),
            expected_session_revision=payload.get("expected_session_revision"),
        )

    if operation == CONTROL_TEACHING_CORRECTION_VERIFICATION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_correction_verification_service is None:
            return {
                "available": False,
                "reason": "TEACHING_CORRECTION_VERIFICATION_SERVICE_UNAVAILABLE",
                "execution_authority": False,
            }
        return self._teaching_correction_verification_service.status()

    if operation == CONTROL_TEACHING_CORRECTION_VERIFY:
        _strict_keys(
            payload,
            allowed={"bundle_id", "minimum_similarity", "expected_project_revision", "expected_session_revision"},
            required={"bundle_id"},
        )
        if self._teaching_correction_verification_service is None:
            raise RuntimeError("TEACHING_CORRECTION_VERIFICATION_SERVICE_UNAVAILABLE")
        return self._teaching_correction_verification_service.verify(
            bundle_id=str(payload["bundle_id"]),
            minimum_similarity=payload.get("minimum_similarity", 0.98),
            expected_project_revision=payload.get("expected_project_revision"),
            expected_session_revision=payload.get("expected_session_revision"),
        )

    if operation == CONTROL_TEACHING_ACTION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_action_service is None:
            return {
                "available": False,
                "reason": "TEACHING_ACTION_SERVICE_UNAVAILABLE",
                "direct_input_authority": False,
                "direct_runner_authority": False,
                "second_runner": False,
            }
        return self._teaching_action_service.status()

    if operation == CONTROL_TEACHING_ACTION_ATTEMPT:
        _strict_keys(
            payload,
            allowed={
                "session_id", "bundle_id", "human_instruction_ref", "action_kind", "action_params",
                "seed_blueprint_path", "execution_mode", "operator_confirmed_real_input",
                "operator_confirmed_target_preparation", "emergency_stop_armed", "human_takeover_priority",
                "minimum_similarity", "expected_project_revision", "expected_session_revision",
                "expected_postcondition_ref", "expected_postcondition", "run_wait_timeout_ms",
            },
            required={"session_id", "bundle_id", "human_instruction_ref", "action_kind"},
        )
        if self._teaching_action_service is None:
            raise RuntimeError("TEACHING_ACTION_SERVICE_UNAVAILABLE")
        action_params = payload.get("action_params")
        if action_params is not None and not isinstance(action_params, Mapping):
            raise ValueError("TEACHING_ACTION_PARAMS_OBJECT_REQUIRED")
        expected_postcondition = payload.get("expected_postcondition")
        if expected_postcondition is not None and not isinstance(expected_postcondition, Mapping):
            raise ValueError("TEACHING_EXPECTED_POSTCONDITION_OBJECT_REQUIRED")
        return self._teaching_action_service.attempt(
            session_id=str(payload["session_id"]),
            bundle_id=str(payload["bundle_id"]),
            human_instruction_ref=str(payload["human_instruction_ref"]),
            action_kind=str(payload["action_kind"]),
            action_params=action_params,
            seed_blueprint_path=payload.get("seed_blueprint_path"),
            execution_mode=str(payload.get("execution_mode", "dry_run") or "dry_run"),
            operator_confirmed_real_input=bool(payload.get("operator_confirmed_real_input", False)),
            operator_confirmed_target_preparation=bool(payload.get("operator_confirmed_target_preparation", False)),
            emergency_stop_armed=bool(payload.get("emergency_stop_armed", False)),
            human_takeover_priority=bool(payload.get("human_takeover_priority", False)),
            minimum_similarity=payload.get("minimum_similarity", 0.98),
            expected_project_revision=payload.get("expected_project_revision"),
            expected_session_revision=payload.get("expected_session_revision"),
            expected_postcondition_ref=str(payload.get("expected_postcondition_ref", "") or ""),
            expected_postcondition=expected_postcondition,
            run_wait_timeout_ms=payload.get("run_wait_timeout_ms", 30000),
        )

    if operation == CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_learning_feedback_service is None:
            return {
                "available": False,
                "reason": "TEACHING_LEARNING_FEEDBACK_SERVICE_UNAVAILABLE",
                "durable": True,
                "automatic_promotion_authority": False,
            }
        return self._teaching_learning_feedback_service.status()

    if operation == CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT:
        _strict_keys(payload, allowed={"limit"})
        if self._teaching_learning_feedback_service is None:
            raise RuntimeError("TEACHING_LEARNING_FEEDBACK_SERVICE_UNAVAILABLE")
        return self._teaching_learning_feedback_service.recent(limit=int(payload.get("limit", 50) or 50))

    if operation == CONTROL_TEACHING_LEARNING_FEEDBACK_COMMIT:
        _strict_keys(
            payload,
            allowed={
                "session_id", "correction_verification", "action_result",
                "expected_session_revision", "finalize_teaching_session",
            },
            required={"session_id", "correction_verification"},
        )
        if self._teaching_learning_feedback_service is None:
            raise RuntimeError("TEACHING_LEARNING_FEEDBACK_SERVICE_UNAVAILABLE")
        verification = payload.get("correction_verification")
        if not isinstance(verification, Mapping):
            raise ValueError("TEACHING_LEARNING_FEEDBACK_CORRECTION_VERIFICATION_OBJECT_REQUIRED")
        action_result = payload.get("action_result")
        if action_result is not None and not isinstance(action_result, Mapping):
            raise ValueError("TEACHING_LEARNING_FEEDBACK_ACTION_RESULT_OBJECT_REQUIRED")
        return self._teaching_learning_feedback_service.commit(
            session_id=str(payload["session_id"]),
            correction_verification=verification,
            action_result=action_result,
            expected_session_revision=payload.get("expected_session_revision"),
            finalize_teaching_session=bool(payload.get("finalize_teaching_session", True)),
        )

    if operation == CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_feedback_consumer_projection_service is None:
            return {
                "available": False,
                "reason": "TEACHING_FEEDBACK_CONSUMER_PROJECTION_SERVICE_UNAVAILABLE",
                "read_only": True,
                "consumer_dispatch_authority": False,
            }
        return self._teaching_feedback_consumer_projection_service.status()

    if operation == CONTROL_TEACHING_FEEDBACK_CONSUMER_PROJECTION:
        _strict_keys(payload, allowed={"feedback_id", "candidate_id"})
        if self._teaching_feedback_consumer_projection_service is None:
            return {
                "available": False,
                "found": False,
                "reason": "TEACHING_FEEDBACK_CONSUMER_PROJECTION_SERVICE_UNAVAILABLE",
                "read_only": True,
                "consumer_dispatch_authority": False,
            }
        return self._teaching_feedback_consumer_projection_service.snapshot(
            feedback_id=str(payload.get("feedback_id", "") or ""),
            candidate_id=str(payload.get("candidate_id", "") or ""),
        )

    if operation == CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_feedback_candidate_review_service is None:
            return {
                "available": False,
                "reason": "TEACHING_FEEDBACK_CANDIDATE_REVIEW_SERVICE_UNAVAILABLE",
                "durable": True,
                "consumer_dispatch_authority": False,
            }
        return self._teaching_feedback_candidate_review_service.status()

    if operation == CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SNAPSHOT:
        _strict_keys(payload, allowed={"feedback_id", "candidate_id"}, required={"feedback_id", "candidate_id"})
        if self._teaching_feedback_candidate_review_service is None:
            return {
                "available": False,
                "found": False,
                "reason": "TEACHING_FEEDBACK_CANDIDATE_REVIEW_SERVICE_UNAVAILABLE",
                "consumer_dispatch_authority": False,
            }
        return self._teaching_feedback_candidate_review_service.snapshot(
            feedback_id=str(payload["feedback_id"]),
            candidate_id=str(payload["candidate_id"]),
        )

    if operation == CONTROL_TEACHING_FEEDBACK_CANDIDATE_REVIEW_SUBMIT:
        _strict_keys(
            payload,
            allowed={
                "feedback_id", "candidate_id", "decision", "expected_feedback_content_hash",
                "expected_source_binding_hash", "expected_review_revision", "review_note",
            },
            required={
                "feedback_id", "candidate_id", "decision", "expected_feedback_content_hash",
                "expected_source_binding_hash", "expected_review_revision",
            },
        )
        if self._teaching_feedback_candidate_review_service is None:
            raise RuntimeError("TEACHING_FEEDBACK_CANDIDATE_REVIEW_SERVICE_UNAVAILABLE")
        return self._teaching_feedback_candidate_review_service.submit(
            feedback_id=str(payload["feedback_id"]),
            candidate_id=str(payload["candidate_id"]),
            decision=str(payload["decision"]),
            expected_feedback_content_hash=str(payload["expected_feedback_content_hash"]),
            expected_source_binding_hash=str(payload["expected_source_binding_hash"]),
            expected_review_revision=int(payload["expected_review_revision"]),
            review_note=str(payload.get("review_note", "") or ""),
        )

    if operation == CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_feedback_consumer_dispatch_service is None:
            return {
                "available": False,
                "reason": "TEACHING_FEEDBACK_CONSUMER_DISPATCH_SERVICE_UNAVAILABLE",
                "consumer_dispatch_authority": False,
            }
        return self._teaching_feedback_consumer_dispatch_service.status()

    if operation == CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH_SNAPSHOT:
        _strict_keys(payload, allowed={"feedback_id", "candidate_id"}, required={"feedback_id", "candidate_id"})
        if self._teaching_feedback_consumer_dispatch_service is None:
            return {
                "available": False,
                "found": False,
                "reason": "TEACHING_FEEDBACK_CONSUMER_DISPATCH_SERVICE_UNAVAILABLE",
                "consumer_dispatch_authority": False,
            }
        return self._teaching_feedback_consumer_dispatch_service.snapshot(
            feedback_id=str(payload["feedback_id"]),
            candidate_id=str(payload["candidate_id"]),
        )

    if operation == CONTROL_TEACHING_FEEDBACK_CONSUMER_DISPATCH:
        _strict_keys(
            payload,
            allowed={
                "feedback_id", "candidate_id", "expected_feedback_content_hash",
                "expected_source_binding_hash", "expected_review_revision",
            },
            required={
                "feedback_id", "candidate_id", "expected_feedback_content_hash",
                "expected_source_binding_hash", "expected_review_revision",
            },
        )
        if self._teaching_feedback_consumer_dispatch_service is None:
            raise RuntimeError("TEACHING_FEEDBACK_CONSUMER_DISPATCH_SERVICE_UNAVAILABLE")
        return self._teaching_feedback_consumer_dispatch_service.dispatch(
            feedback_id=str(payload["feedback_id"]),
            candidate_id=str(payload["candidate_id"]),
            expected_feedback_content_hash=str(payload["expected_feedback_content_hash"]),
            expected_source_binding_hash=str(payload["expected_source_binding_hash"]),
            expected_review_revision=int(payload["expected_review_revision"]),
        )

    if operation == CONTROL_TEACHING_CLASSROOM_PROJECTION:
        _strict_keys(payload, allowed={"session_id"})
        if self._teaching_product_projection_service is None:
            return {
                "available": False,
                "reason": "TEACHING_CLASSROOM_PROJECTION_SERVICE_UNAVAILABLE",
                "read_only": True,
                "execution_authority": False,
            }
        return self._teaching_product_projection_service.snapshot(
            session_id=str(payload.get("session_id", "") or ""),
        )

    if operation == CONTROL_TEACHING_TURN_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_turn_admission_service is None:
            return {
                "available": False,
                "reason": "TEACHING_TURN_ADMISSION_SERVICE_UNAVAILABLE",
                "read_only": True,
                "execution_authority": False,
            }
        return self._teaching_turn_admission_service.status()

    if operation == CONTROL_TEACHING_TURN_SNAPSHOT:
        _strict_keys(payload, allowed={"turn_id"}, required={"turn_id"})
        if self._teaching_turn_admission_service is None:
            return {
                "available": False,
                "reason": "TEACHING_TURN_ADMISSION_SERVICE_UNAVAILABLE",
                "read_only": True,
                "execution_authority": False,
            }
        return self._teaching_turn_admission_service.snapshot(turn_id=str(payload["turn_id"]))

    if operation == CONTROL_TEACHING_TURN_ADMIT:
        _strict_keys(
            payload,
            allowed={
                "turn_id",
                "requested_operation",
                "expected_projection_hash",
                "session_id",
                "expected_session_revision",
                "user_intent_ref",
                "context_refs",
            },
            required={"turn_id", "requested_operation", "expected_projection_hash"},
        )
        if self._teaching_turn_admission_service is None:
            raise RuntimeError("TEACHING_TURN_ADMISSION_SERVICE_UNAVAILABLE")
        refs = payload.get("context_refs", [])
        if not isinstance(refs, list):
            raise ValueError("TEACHING_TURN_CONTEXT_REFS_LIST_REQUIRED")
        return self._teaching_turn_admission_service.admit(
            turn_id=str(payload["turn_id"]),
            requested_operation=str(payload["requested_operation"]),
            expected_projection_hash=str(payload["expected_projection_hash"]),
            session_id=str(payload.get("session_id", "") or ""),
            expected_session_revision=payload.get("expected_session_revision"),
            user_intent_ref=str(payload.get("user_intent_ref", "") or ""),
            context_refs=refs,
        )

    if operation == CONTROL_TEACHING_CONVERSATION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_conversation_mode_service is None:
            return {
                "available": False,
                "reason": "TEACHING_CONVERSATION_MODE_SERVICE_UNAVAILABLE",
                "operation_dispatch_performed": False,
                "execution_authority": False,
            }
        return self._teaching_conversation_mode_service.status()

    if operation == CONTROL_TEACHING_CONVERSATION_PREVIEW:
        _strict_keys(payload, allowed={"user_text", "session_id"}, required={"user_text"})
        if self._teaching_conversation_mode_service is None:
            raise RuntimeError("TEACHING_CONVERSATION_MODE_SERVICE_UNAVAILABLE")
        return self._teaching_conversation_mode_service.preview(
            user_text=str(payload["user_text"]),
            session_id=str(payload.get("session_id", "") or ""),
        )

    if operation == CONTROL_TEACHING_CONVERSATION_TURN:
        _strict_keys(
            payload,
            allowed={"turn_id", "user_text", "session_id", "context_refs"},
            required={"turn_id", "user_text"},
        )
        if self._teaching_conversation_mode_service is None:
            raise RuntimeError("TEACHING_CONVERSATION_MODE_SERVICE_UNAVAILABLE")
        refs = payload.get("context_refs", [])
        if not isinstance(refs, list):
            raise ValueError("TEACHING_CONVERSATION_CONTEXT_REFS_LIST_REQUIRED")
        return self._teaching_conversation_mode_service.submit_turn(
            turn_id=str(payload["turn_id"]),
            user_text=str(payload["user_text"]),
            session_id=str(payload.get("session_id", "") or ""),
            context_refs=refs,
        )

    if operation == CONTROL_TEACHING_CONVERSATION_CANCEL:
        _strict_keys(payload, allowed={"reason"})
        if self._teaching_conversation_mode_service is None:
            raise RuntimeError("TEACHING_CONVERSATION_MODE_SERVICE_UNAVAILABLE")
        return self._teaching_conversation_mode_service.cancel_active(
            reason=str(payload.get("reason", "") or "resident_conversation_user_stop"),
        )

    if operation == CONTROL_TEACHING_ACTUATION_CONTEXT_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_actuation_context_service is None:
            return {
                "available": False,
                "reason": "TEACHING_ACTUATION_CONTEXT_SERVICE_UNAVAILABLE",
                "operation_dispatch_performed": False,
                "execution_authority": False,
            }
        return self._teaching_actuation_context_service.status()

    if operation == CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT:
        _strict_keys(payload, allowed={"session_id"})
        if self._teaching_actuation_context_service is None:
            return {
                "available": False,
                "reason": "TEACHING_ACTUATION_CONTEXT_SERVICE_UNAVAILABLE",
                "read_only": True,
                "operation_dispatch_performed": False,
            }
        return self._teaching_actuation_context_service.snapshot(
            session_id=str(payload.get("session_id", "") or ""),
        )

    if operation == CONTROL_TEACHING_ACTUATION_CONTEXT_BIND:
        _strict_keys(
            payload,
            allowed={
                "session_id",
                "seed_blueprint_path",
                "execution_mode",
                "expected_window_profile_id",
                "expected_context_revision",
            },
            required={"session_id", "seed_blueprint_path", "execution_mode"},
        )
        if self._teaching_actuation_context_service is None:
            raise RuntimeError("TEACHING_ACTUATION_CONTEXT_SERVICE_UNAVAILABLE")
        return self._teaching_actuation_context_service.bind(
            session_id=str(payload["session_id"]),
            seed_blueprint_path=str(payload["seed_blueprint_path"]),
            execution_mode=str(payload["execution_mode"]),
            expected_window_profile_id=str(payload.get("expected_window_profile_id", "") or ""),
            expected_context_revision=payload.get("expected_context_revision"),
        )

    if operation == CONTROL_TEACHING_ACTUATION_CONTEXT_CLEAR:
        _strict_keys(
            payload,
            allowed={"session_id", "expected_context_revision"},
            required={"session_id"},
        )
        if self._teaching_actuation_context_service is None:
            raise RuntimeError("TEACHING_ACTUATION_CONTEXT_SERVICE_UNAVAILABLE")
        return self._teaching_actuation_context_service.clear(
            session_id=str(payload["session_id"]),
            expected_context_revision=payload.get("expected_context_revision"),
        )

    if operation == CONTROL_TEACHING_TURN_DISPATCH_STATUS:
        _strict_keys(payload, allowed=set())
        if self._teaching_turn_dispatch_service is None:
            return {
                "available": False,
                "reason": "TEACHING_TURN_DISPATCH_SERVICE_UNAVAILABLE",
                "one_turn_one_operation": True,
                "automatic_followup": False,
            }
        return self._teaching_turn_dispatch_service.status()

    if operation == CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT:
        _strict_keys(payload, allowed={"turn_id"}, required={"turn_id"})
        if self._teaching_turn_dispatch_service is None:
            return {
                "available": False,
                "reason": "TEACHING_TURN_DISPATCH_SERVICE_UNAVAILABLE",
                "read_only": True,
            }
        return self._teaching_turn_dispatch_service.snapshot(turn_id=str(payload["turn_id"]))

    if operation == CONTROL_TEACHING_TURN_DISPATCH:
        _strict_keys(
            payload,
            allowed={
                "turn_id",
                "expected_admission_id",
                "expected_admission_content_hash",
                "operation_payload",
                "expected_context_revision",
                "per_attempt_confirmation",
                "operator_confirmed_real_input",
                "operator_confirmed_target_preparation",
                "emergency_stop_armed",
                "human_takeover_priority",
            },
            required={"turn_id"},
        )
        if self._teaching_turn_dispatch_service is None:
            raise RuntimeError("TEACHING_TURN_DISPATCH_SERVICE_UNAVAILABLE")
        operation_payload = payload.get("operation_payload", {})
        if not isinstance(operation_payload, Mapping):
            raise ValueError("TEACHING_TURN_DISPATCH_OPERATION_PAYLOAD_OBJECT_REQUIRED")
        confirmation = payload.get("per_attempt_confirmation", {})
        if confirmation is None:
            confirmation = {}
        if not isinstance(confirmation, Mapping):
            raise ValueError("TEACHING_TURN_DISPATCH_CONFIRMATION_OBJECT_REQUIRED")
        confirmation = dict(confirmation)
        _strict_keys(
            confirmation,
            allowed={"real_input", "target_prepared", "emergency_stop_armed", "human_takeover_priority"},
        )

        def _confirmation_bool(name: str, legacy_name: str) -> bool:
            if name in confirmation:
                value = confirmation[name]
                if legacy_name in payload and payload[legacy_name] != value:
                    raise ValueError(f"{legacy_name} conflicts with per_attempt_confirmation.{name}")
            else:
                value = payload.get(legacy_name, False)
            if not isinstance(value, bool):
                raise ValueError(f"{legacy_name} must be boolean")
            return value

        real_input = _confirmation_bool("real_input", "operator_confirmed_real_input")
        target_prepared = _confirmation_bool("target_prepared", "operator_confirmed_target_preparation")
        emergency_stop_armed = _confirmation_bool("emergency_stop_armed", "emergency_stop_armed")
        human_takeover_priority = _confirmation_bool("human_takeover_priority", "human_takeover_priority")
        dispatch_receipt = self._teaching_turn_dispatch_service.dispatch(
            turn_id=str(payload["turn_id"]),
            expected_admission_id=str(payload.get("expected_admission_id", "") or ""),
            expected_admission_content_hash=str(payload.get("expected_admission_content_hash", "") or ""),
            operation_payload=operation_payload,
            expected_context_revision=payload.get("expected_context_revision"),
            operator_confirmed_real_input=real_input,
            operator_confirmed_target_preparation=target_prepared,
            emergency_stop_armed=emergency_stop_armed,
            human_takeover_priority=human_takeover_priority,
        )
        # TBS2: mirror only a bounded factual summary into GTP3's process-local
        # semantic context. The GTP5 receipt remains the execution truth; a
        # context mirror failure cannot rewrite or invalidate an already
        # completed dispatch.
        if self._teaching_conversation_mode_service is not None:
            try:
                self._teaching_conversation_mode_service.record_dispatch_result(dispatch_receipt)
            except Exception:
                pass
        return dispatch_receipt

    if operation == CONTROL_TEACHING_SESSION_START:
        _strict_keys(
            payload,
            allowed={"session_id", "goal_ref", "cognitive_state_ref", "teaching_subject", "reference_evidence_refs"},
            required={"goal_ref"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        refs = payload.get("reference_evidence_refs", [])
        if not isinstance(refs, list):
            raise ValueError("TEACHING_SESSION_REFERENCE_EVIDENCE_REFS_LIST_REQUIRED")
        return self._teaching_session_service.start(
            session_id=str(payload.get("session_id", "") or ""),
            goal_ref=str(payload["goal_ref"]),
            cognitive_state_ref=str(payload.get("cognitive_state_ref", "") or ""),
            teaching_subject=str(payload.get("teaching_subject", "") or ""),
            reference_evidence_refs=[str(item) for item in refs],
        )

    if operation == CONTROL_TEACHING_SESSION_TRANSITION:
        _strict_keys(
            payload,
            allowed={"session_id", "to_state", "reason_code", "expected_revision"},
            required={"session_id", "to_state", "reason_code"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        return self._teaching_session_service.transition(
            session_id=str(payload["session_id"]),
            to_state=str(payload["to_state"]),
            reason_code=str(payload["reason_code"]),
            expected_revision=payload.get("expected_revision"),
        )

    if operation == CONTROL_TEACHING_SESSION_APPEND_EVIDENCE:
        _strict_keys(
            payload,
            allowed={"session_id", "evidence_refs", "expected_revision"},
            required={"session_id", "evidence_refs"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        refs = payload.get("evidence_refs")
        if not isinstance(refs, list):
            raise ValueError("TEACHING_SESSION_EVIDENCE_REFS_LIST_REQUIRED")
        return self._teaching_session_service.append_reference_evidence(
            session_id=str(payload["session_id"]),
            evidence_refs=[str(item) for item in refs],
            expected_revision=payload.get("expected_revision"),
        )

    if operation == CONTROL_TEACHING_SESSION_RECORD_ATTEMPT:
        _strict_keys(
            payload,
            allowed={
                "session_id", "attempt_id", "attempt_kind", "outcome", "subject_ref",
                "result_ref", "evidence_refs", "reason_code", "expected_revision",
            },
            required={"session_id", "attempt_kind", "outcome"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        refs = payload.get("evidence_refs", [])
        if not isinstance(refs, list):
            raise ValueError("TEACHING_SESSION_ATTEMPT_EVIDENCE_REFS_LIST_REQUIRED")
        return self._teaching_session_service.record_attempt(
            session_id=str(payload["session_id"]),
            attempt_id=str(payload.get("attempt_id", "") or ""),
            attempt_kind=str(payload["attempt_kind"]),
            outcome=str(payload["outcome"]),
            subject_ref=str(payload.get("subject_ref", "") or ""),
            result_ref=str(payload.get("result_ref", "") or ""),
            evidence_refs=[str(item) for item in refs],
            reason_code=str(payload.get("reason_code", "") or ""),
            expected_revision=payload.get("expected_revision"),
        )

    if operation == CONTROL_TEACHING_SESSION_RECORD_DIAGNOSIS:
        _strict_keys(
            payload,
            allowed={
                "session_id", "diagnosis_id", "attempt_ref", "failure_kind", "reason_code",
                "evidence_refs", "summary", "expected_revision",
            },
            required={"session_id", "attempt_ref", "failure_kind", "reason_code"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        refs = payload.get("evidence_refs", [])
        if not isinstance(refs, list):
            raise ValueError("TEACHING_SESSION_DIAGNOSIS_EVIDENCE_REFS_LIST_REQUIRED")
        return self._teaching_session_service.record_diagnosis(
            session_id=str(payload["session_id"]),
            diagnosis_id=str(payload.get("diagnosis_id", "") or ""),
            attempt_ref=str(payload["attempt_ref"]),
            failure_kind=str(payload["failure_kind"]),
            reason_code=str(payload["reason_code"]),
            evidence_refs=[str(item) for item in refs],
            summary=str(payload.get("summary", "") or ""),
            expected_revision=payload.get("expected_revision"),
        )

    if operation == CONTROL_TEACHING_SESSION_RECORD_CORRECTION:
        _strict_keys(
            payload,
            allowed={
                "session_id", "correction_id", "correction_kind", "subject_ref",
                "evidence_refs", "summary", "expected_revision",
            },
            required={"session_id", "correction_kind", "subject_ref"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        refs = payload.get("evidence_refs", [])
        if not isinstance(refs, list):
            raise ValueError("TEACHING_SESSION_CORRECTION_EVIDENCE_REFS_LIST_REQUIRED")
        return self._teaching_session_service.record_human_correction(
            session_id=str(payload["session_id"]),
            correction_id=str(payload.get("correction_id", "") or ""),
            correction_kind=str(payload["correction_kind"]),
            subject_ref=str(payload["subject_ref"]),
            evidence_refs=[str(item) for item in refs],
            summary=str(payload.get("summary", "") or ""),
            expected_revision=payload.get("expected_revision"),
        )

    if operation == CONTROL_TEACHING_SESSION_RECORD_VERIFICATION:
        _strict_keys(
            payload,
            allowed={"session_id", "verification_ref", "expected_revision"},
            required={"session_id", "verification_ref"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        return self._teaching_session_service.record_verification_reference(
            session_id=str(payload["session_id"]),
            verification_ref=str(payload["verification_ref"]),
            expected_revision=payload.get("expected_revision"),
        )

    if operation == CONTROL_TEACHING_SESSION_CANCEL:
        _strict_keys(
            payload,
            allowed={"session_id", "reason_code", "expected_revision"},
            required={"session_id"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        return self._teaching_session_service.cancel(
            session_id=str(payload["session_id"]),
            reason_code=str(payload.get("reason_code", "explicit_cancel") or "explicit_cancel"),
            expected_revision=payload.get("expected_revision"),
        )

    if operation == CONTROL_TEACHING_SESSION_FINALIZE:
        _strict_keys(
            payload,
            allowed={"session_id", "outcome", "reason_code", "expected_revision"},
            required={"session_id", "outcome", "reason_code"},
        )
        if self._teaching_session_service is None:
            raise RuntimeError("TEACHING_SESSION_SERVICE_UNAVAILABLE")
        return self._teaching_session_service.finalize(
            session_id=str(payload["session_id"]),
            outcome=str(payload["outcome"]),
            reason_code=str(payload["reason_code"]),
            expected_revision=payload.get("expected_revision"),
        )

    return UNHANDLED
