from __future__ import annotations

"""GTP5 explicit one-turn dispatch bridge for Conversational Guided Teaching.

The bridge consumes exactly one already-admitted GTP2/GTP3 Teaching Turn,
revalidates the exact GTP1 classroom projection that admitted it, and invokes
at most one already-existing GT product operation.  It is deliberately *not* a
Teaching Runner, workflow engine or autonomous loop.

For ``teaching_action_attempt`` the only execution-environment facts accepted
are the exact revalidated GTP4 seed Blueprint path and execution mode.  The
bridge never accepts an OutputTransport/backend override.  Real-input operator
confirmation is per dispatch call and is never persisted in GTP4.
"""

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
import threading
from typing import Any, Mapping, Sequence

from automation_studio.guided_teaching_actuation_context import (
    GuidedTeachingActuationContextBindingService,
    GuidedTeachingActuationContextError,
    teaching_execution_mode_profile,
)
from automation_studio.guided_teaching_action_teaching import GuidedTeachingActionTeachingService
from automation_studio.guided_teaching_conversation_mode import GuidedTeachingConversationModeService
from automation_studio.guided_teaching_demonstration_observation import GuidedTeachingDemonstrationObservationService
from automation_studio.guided_teaching_learning_progress import GuidedTeachingLearningProgressService
from automation_studio.guided_teaching_correction_verification import GuidedTeachingCorrectionVerificationService
from automation_studio.guided_teaching_failure_inspection import (
    GuidedTeachingFailureInspectionBridgeService,
    GuidedTeachingFailureInspectionError,
)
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
    guided_teaching_operation_spec,
)
from automation_studio.guided_teaching_product_projection import GuidedTeachingProductProjectionService
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.guided_teaching_verified_learning_feedback import GuidedTeachingVerifiedLearningFeedbackService
from automation_studio.guided_teaching_visual_perception_probe import GuidedTeachingVisualPerceptionProbeService
from automation_studio.teaching_session import TeachingSessionService


GUIDED_TEACHING_TURN_DISPATCH_SCHEMA = "guided_teaching_turn_dispatch_v0_1"
GUIDED_TEACHING_TURN_DISPATCH_CONTRACT = (
    "one_exact_gtp2_gtp3_admitted_teaching_turn_revalidate_exact_gtp1_projection_then_invoke_at_most_"
    "one_existing_gt_product_operation_action_execution_context_only_from_revalidated_gtp4_seed_and_mode_"
    "per_attempt_operator_confirmation_nonpersistent_same_turn_same_dispatch_idempotent_same_turn_different_"
    "dispatch_conflict_fail_closed_no_automatic_followup_no_teaching_runner_no_second_runtime_no_backend_guess_"
    "no_silent_fallback_no_private_chain_of_thought_no_automatic_learning_promotion_v0_1"
)

DEFAULT_MAX_DISPATCH_RECEIPTS = 256
MAX_IDENTIFIER_CHARS = 2048
MAX_OPERATION_PAYLOAD_KEYS = 64


class GuidedTeachingTurnDispatchError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "GTP5_TURN_DISPATCH_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _text(value: Any, *, code: str = "GTP5_TEXT_INVALID", allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        if value is None and allow_empty:
            return ""
        value = str(value or "")
    result = value.strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > MAX_IDENTIFIER_CHARS or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingTurnDispatchError(code)
    return result


def _strict_bool(value: Any, *, code: str) -> bool:
    if not isinstance(value, bool):
        raise GuidedTeachingTurnDispatchError(code)
    return value


def _mapping(value: Any, *, code: str = "GTP5_OPERATION_PAYLOAD_OBJECT_REQUIRED") -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise GuidedTeachingTurnDispatchError(code)
    if len(value) > MAX_OPERATION_PAYLOAD_KEYS:
        raise GuidedTeachingTurnDispatchError("GTP5_OPERATION_PAYLOAD_TOO_LARGE")
    return deepcopy(dict(value))


def _strict_keys(payload: Mapping[str, Any], *, allowed: set[str], required: set[str] | None = None) -> None:
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise GuidedTeachingTurnDispatchError("GTP5_OPERATION_PAYLOAD_KEY_UNSUPPORTED", ",".join(unknown))
    missing = sorted((required or set()) - set(payload))
    if missing:
        raise GuidedTeachingTurnDispatchError("GTP5_OPERATION_PAYLOAD_KEY_REQUIRED", ",".join(missing))


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _semantic_hash(value: Mapping[str, Any]) -> str:
    return "sha256:" + sha256(_canonical_json(dict(value)).encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Mapping[str, Any]) -> str:
    return f"{prefix}." + sha256(_canonical_json(dict(value)).encode("utf-8")).hexdigest()[:24]


def _refs(value: Any, *, code: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise GuidedTeachingTurnDispatchError(code)
    if len(value) > 64:
        raise GuidedTeachingTurnDispatchError(f"{code}_LIMIT")
    out: list[str] = []
    for item in value:
        ref = _text(item, code=code, allow_empty=False)
        if ref not in out:
            out.append(ref)
    return tuple(out)


class GuidedTeachingTurnDispatchBridgeService:
    """Bounded one-admitted-turn -> one-existing-GT-operation product bridge."""

    def __init__(
        self,
        *,
        projection_service: GuidedTeachingProductProjectionService,
        turn_admission_service: GuidedTeachingTurnAdmissionService,
        conversation_mode_service: GuidedTeachingConversationModeService,
        actuation_context_service: GuidedTeachingActuationContextBindingService,
        teaching_session_service: TeachingSessionService,
        visual_probe_service: GuidedTeachingVisualPerceptionProbeService,
        failure_inspection_service: GuidedTeachingFailureInspectionBridgeService,
        correction_verification_service: GuidedTeachingCorrectionVerificationService,
        action_teaching_service: GuidedTeachingActionTeachingService,
        learning_feedback_service: GuidedTeachingVerifiedLearningFeedbackService,
        demonstration_observation_service: GuidedTeachingDemonstrationObservationService | None = None,
        learning_progress_service: GuidedTeachingLearningProgressService | None = None,
        max_dispatch_receipts: int = DEFAULT_MAX_DISPATCH_RECEIPTS,
    ) -> None:
        if isinstance(max_dispatch_receipts, bool) or int(max_dispatch_receipts) < 1:
            raise GuidedTeachingTurnDispatchError("GTP5_MAX_DISPATCH_RECEIPTS_INVALID")
        self._projection = projection_service
        self._turns = turn_admission_service
        self._conversation = conversation_mode_service
        self._actuation = actuation_context_service
        self._teaching = teaching_session_service
        self._visual_probe = visual_probe_service
        self._inspection = failure_inspection_service
        self._verification = correction_verification_service
        self._action = action_teaching_service
        self._feedback = learning_feedback_service
        self._demonstration_observation = demonstration_observation_service
        self._learning_progress = learning_progress_service
        self._max_receipts = int(max_dispatch_receipts)
        self._receipts: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._lock = threading.RLock()
        self._active_turn_id = ""

    def status(self) -> dict[str, Any]:
        with self._lock:
            count = len(self._receipts)
            active = self._active_turn_id
        return {
            "schema": GUIDED_TEACHING_TURN_DISPATCH_SCHEMA,
            "contract": GUIDED_TEACHING_TURN_DISPATCH_CONTRACT,
            "available": True,
            "process_local_dispatch_receipts": True,
            "durable_dispatch_receipts": False,
            "bounded_dispatch_receipts": self._max_receipts,
            "dispatch_receipt_count": count,
            "active_turn_id": active,
            "one_turn_one_operation": True,
            "supported_product_operations": sorted(GUIDED_TEACHING_PRODUCT_OPERATIONS),
            "exact_gtp2_admission_required": True,
            "exact_gtp1_projection_revalidation_required": True,
            "action_context_from_gtp4_only": True,
            "per_attempt_real_input_confirmation_required": True,
            "operator_confirmation_persisted_in_gtp4": False,
            "automatic_backend_selection": False,
            "silent_fallback": False,
            "automatic_followup": False,
            "demonstration_observation_bridge_available": self._demonstration_observation is not None,
            "learning_progress_projection_available": self._learning_progress is not None,
            "teaching_runner_created": False,
            "second_runtime_created": False,
            "direct_runtime_plan_authority": False,
            "direct_runner_authority": False,
            "direct_input_authority": False,
            "direct_capture_authority": False,
            "direct_shell_authority": False,
            "direct_mcp_plugin_authority": False,
            "strategy_memory_mutation_authority": False,
            "learned_capability_mutation_authority": False,
            "automatic_learning_promotion_authority": False,
            "private_chain_of_thought_persisted": False,
        }

    def snapshot(self, *, turn_id: str) -> dict[str, Any]:
        turn = _text(turn_id, code="GTP5_TURN_ID_INVALID", allow_empty=False)
        with self._lock:
            receipt = deepcopy(self._receipts.get(turn))
            if receipt is not None:
                self._receipts.move_to_end(turn)
        if receipt is None:
            return {
                "schema": GUIDED_TEACHING_TURN_DISPATCH_SCHEMA,
                "contract": GUIDED_TEACHING_TURN_DISPATCH_CONTRACT,
                "found": False,
                "turn_id": turn,
                **self.status(),
            }
        return {"found": True, **receipt, **self.status()}

    def _exact_admission(
        self,
        *,
        turn_id: str,
        expected_admission_id: str,
        expected_admission_content_hash: str,
    ) -> dict[str, Any]:
        admission = self._turns.snapshot(turn_id=turn_id)
        if not bool(admission.get("found", False)) or admission.get("admitted") is not True:
            raise GuidedTeachingTurnDispatchError("GTP5_ADMITTED_TURN_REQUIRED")
        admission_id = _text(admission.get("admission_id"), code="GTP5_ADMISSION_ID_REQUIRED", allow_empty=False)
        admission_hash = _text(
            admission.get("admission_content_hash"), code="GTP5_ADMISSION_CONTENT_HASH_REQUIRED", allow_empty=False
        )
        if expected_admission_id and admission_id != expected_admission_id:
            raise GuidedTeachingTurnDispatchError("GTP5_ADMISSION_ID_MISMATCH")
        if expected_admission_content_hash and admission_hash != expected_admission_content_hash:
            raise GuidedTeachingTurnDispatchError("GTP5_ADMISSION_CONTENT_HASH_MISMATCH")

        session_id = _text(admission.get("session_id"))
        projection = self._projection.snapshot(session_id=session_id)
        if _text(projection.get("projection_hash")) != _text(admission.get("source_projection_hash")):
            raise GuidedTeachingTurnDispatchError("GTP5_ADMISSION_PROJECTION_STALE")
        source_revision = int(admission.get("source_session_revision", 0) or 0)
        if session_id:
            if not bool(projection.get("found", False)) or int(projection.get("session_revision", 0) or 0) != source_revision:
                raise GuidedTeachingTurnDispatchError("GTP5_ADMISSION_SESSION_REVISION_STALE")
        return admission

    def _conversation_record(self, *, turn_id: str, admission: Mapping[str, Any]) -> dict[str, Any]:
        try:
            record = self._conversation.turn_snapshot(turn_id=turn_id)
        except Exception as exc:
            raise GuidedTeachingTurnDispatchError(
                "GTP5_CONVERSATION_TURN_SNAPSHOT_FAILED", type(exc).__name__
            ) from exc
        if not bool(record.get("found", False)):
            return {}
        if _text(record.get("admission_id")) != _text(admission.get("admission_id")):
            raise GuidedTeachingTurnDispatchError("GTP5_CONVERSATION_TURN_ADMISSION_MISMATCH")
        if _text(record.get("admission_content_hash")) != _text(admission.get("admission_content_hash")):
            raise GuidedTeachingTurnDispatchError("GTP5_CONVERSATION_TURN_HASH_MISMATCH")
        if _text(record.get("admitted_operation")) != _text(admission.get("admitted_operation")):
            raise GuidedTeachingTurnDispatchError("GTP5_CONVERSATION_TURN_OPERATION_MISMATCH")
        if _text(record.get("source_projection_hash")) != _text(admission.get("source_projection_hash")):
            raise GuidedTeachingTurnDispatchError("GTP5_CONVERSATION_TURN_PROJECTION_MISMATCH")
        if int(record.get("source_session_revision", 0) or 0) != int(admission.get("source_session_revision", 0) or 0):
            raise GuidedTeachingTurnDispatchError("GTP5_CONVERSATION_TURN_REVISION_MISMATCH")
        return dict(record)

    def _resolve_start_payload(
        self,
        *,
        turn_id: str,
        admission: Mapping[str, Any],
        explicit: Mapping[str, Any],
    ) -> dict[str, Any]:
        data = _mapping(explicit)
        if data:
            return data
        conversation_record = self._conversation_record(turn_id=turn_id, admission=admission)
        if not conversation_record or not bool(conversation_record.get("operation_payload_ready", False)):
            return data
        proposal = _mapping(conversation_record.get("operation_payload_proposal"))
        allowed = {
            "goal_ref",
            "cognitive_state_ref",
            "teaching_subject",
            "reference_evidence_refs",
            "session_id",
        }
        return {key: deepcopy(value) for key, value in proposal.items() if key in allowed}

    def _resolve_action_payload(
        self,
        *,
        turn_id: str,
        admission: Mapping[str, Any],
        explicit: Mapping[str, Any],
    ) -> dict[str, Any]:
        conversation_record = self._conversation_record(turn_id=turn_id, admission=admission)
        proposal = _mapping(conversation_record.get("operation_payload_proposal")) if conversation_record else {}
        if conversation_record:
            if not bool(conversation_record.get("operation_payload_ready", False)):
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_CONVERSATION_ACTION_KIND_UNRESOLVED",
                    _text(proposal.get("reason")),
                )
            action_kind = _text(proposal.get("action_kind"), code="GTP5_ACTION_KIND_REQUIRED", allow_empty=False)
            if "action_kind" in explicit and _text(explicit.get("action_kind"), allow_empty=False) != action_kind:
                raise GuidedTeachingTurnDispatchError("GTP5_CONVERSATION_ACTION_KIND_OVERRIDE_FORBIDDEN")
            action_params = (
                _mapping(explicit.get("action_params"))
                if "action_params" in explicit
                else _mapping(proposal.get("action_params"))
            )
        else:
            action_kind = _text(explicit.get("action_kind"), code="GTP5_ACTION_KIND_REQUIRED", allow_empty=False)
            action_params = _mapping(explicit.get("action_params")) if "action_params" in explicit else {}
        expected_postcondition = explicit.get("expected_postcondition")
        if expected_postcondition is not None and not isinstance(expected_postcondition, Mapping):
            raise GuidedTeachingTurnDispatchError("GTP5_EXPECTED_POSTCONDITION_OBJECT_REQUIRED")
        result = {
            "action_kind": action_kind,
            "action_params": action_params,
            "expected_postcondition_ref": _text(explicit.get("expected_postcondition_ref")),
            "expected_postcondition": deepcopy(dict(expected_postcondition or {})),
        }
        if "minimum_similarity" in explicit:
            result["minimum_similarity"] = explicit.get("minimum_similarity")
        if "run_wait_timeout_ms" in explicit:
            result["run_wait_timeout_ms"] = explicit.get("run_wait_timeout_ms")
        return result

    def _invoke(
        self,
        *,
        operation: str,
        session_id: str,
        source_session_revision: int,
        admission: Mapping[str, Any],
        turn_id: str,
        payload: Mapping[str, Any],
        expected_context_revision: int | None,
        operator_confirmed_real_input: bool,
        operator_confirmed_target_preparation: bool,
        emergency_stop_armed: bool,
        human_takeover_priority: bool,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        data = _mapping(payload)
        context_used: dict[str, Any] = {}
        operation_spec = guided_teaching_operation_spec(operation)
        if operation_spec is None:
            raise GuidedTeachingTurnDispatchError("GTP5_ADMITTED_OPERATION_CONTRACT_UNKNOWN", operation)
        required_payload_fields = set(operation_spec.required_payload_fields)

        if operation == OP_START:
            data = self._resolve_start_payload(
                turn_id=turn_id,
                admission=admission,
                explicit=data,
            )
            _strict_keys(data, allowed={"goal_ref", "cognitive_state_ref", "teaching_subject", "reference_evidence_refs", "session_id"}, required=required_payload_fields)
            result = self._teaching.start(
                goal_ref=_text(data.get("goal_ref"), code="GTP5_START_GOAL_REF_REQUIRED", allow_empty=False),
                cognitive_state_ref=_text(data.get("cognitive_state_ref")),
                teaching_subject=_text(data.get("teaching_subject")),
                reference_evidence_refs=_refs(data.get("reference_evidence_refs", []), code="GTP5_START_REFERENCE_EVIDENCE_REF_INVALID"),
                session_id=_text(data.get("session_id")),
            )
            return result, context_used

        if not session_id:
            raise GuidedTeachingTurnDispatchError("GTP5_SESSION_ID_REQUIRED_FOR_OPERATION", operation)

        if operation == OP_DEMONSTRATION_BEGIN:
            _strict_keys(data, allowed=set(), required=required_payload_fields)
            if self._demonstration_observation is None:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_DEMONSTRATION_OBSERVATION_SERVICE_UNAVAILABLE"
                )
            try:
                result = self._demonstration_observation.begin(
                    session_id=session_id,
                    expected_session_revision=source_session_revision,
                    source_turn_id=turn_id,
                )
            except Exception as exc:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_DEMONSTRATION_OBSERVATION_FAILED",
                    f"{type(exc).__name__}:{exc}",
                ) from exc
            return result, context_used

        if operation == OP_DEMONSTRATION_HANDOFF:
            _strict_keys(data, allowed=set(), required=required_payload_fields)
            if self._demonstration_observation is None:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_DEMONSTRATION_OBSERVATION_SERVICE_UNAVAILABLE"
                )
            try:
                result = self._demonstration_observation.handoff_committed_evidence(
                    session_id=session_id,
                    expected_session_revision=source_session_revision,
                )
            except Exception as exc:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_DEMONSTRATION_EVIDENCE_HANDOFF_FAILED",
                    f"{type(exc).__name__}:{exc}",
                ) from exc
            return result, context_used

        if operation == OP_LEARNING_PROGRESS:
            _strict_keys(data, allowed=set(), required=required_payload_fields)
            if self._learning_progress is None:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_LEARNING_PROGRESS_SERVICE_UNAVAILABLE"
                )
            try:
                result = self._learning_progress.snapshot(
                    teaching_session_id=session_id,
                )
            except Exception as exc:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_LEARNING_PROGRESS_FAILED",
                    f"{type(exc).__name__}:{exc}",
                ) from exc
            return result, context_used

        if operation == OP_HUMAN_REVIEW_HANDOFF:
            _strict_keys(data, allowed=set(), required=required_payload_fields)
            if self._learning_progress is None:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_LEARNING_PROGRESS_SERVICE_UNAVAILABLE"
                )
            try:
                result = self._learning_progress.review_handoff(
                    teaching_session_id=session_id,
                )
            except Exception as exc:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_HUMAN_REVIEW_HANDOFF_FAILED",
                    f"{type(exc).__name__}:{exc}",
                ) from exc
            return result, context_used

        if operation == OP_APPEND_EVIDENCE:
            _strict_keys(data, allowed={"evidence_refs"}, required=required_payload_fields)
            result = self._teaching.append_reference_evidence(
                session_id=session_id,
                evidence_refs=_refs(data.get("evidence_refs"), code="GTP5_REFERENCE_EVIDENCE_REF_INVALID"),
                expected_revision=source_session_revision,
            )
            return result, context_used

        if operation == OP_VISUAL_PROBE:
            _strict_keys(data, allowed={"reference_image_path", "minimum_similarity", "artifact_role"}, required=required_payload_fields)
            probe_kwargs: dict[str, Any] = {
                "session_id": session_id,
                "reference_image_path": _text(
                    data.get("reference_image_path"),
                    code="GTP5_REFERENCE_IMAGE_PATH_REQUIRED",
                    allow_empty=False,
                ),
                "expected_session_revision": source_session_revision,
            }
            if "minimum_similarity" in data:
                probe_kwargs["minimum_similarity"] = data.get("minimum_similarity")
            if "artifact_role" in data:
                probe_kwargs["artifact_role"] = _text(
                    data.get("artifact_role"), code="GTP5_ARTIFACT_ROLE_INVALID", allow_empty=False
                )
            result = self._visual_probe.probe(**probe_kwargs)
            return result, context_used

        if operation == OP_FAILURE_INSPECTION_PREPARE:
            _strict_keys(data, allowed={"probe_result"}, required=required_payload_fields)
            probe_result = data.get("probe_result")
            if not isinstance(probe_result, Mapping):
                raise GuidedTeachingTurnDispatchError("GTP5_PROBE_RESULT_OBJECT_REQUIRED")
            result = self._inspection.prepare(
                session_id=session_id,
                probe_result=probe_result,
                expected_session_revision=source_session_revision,
            )
            return result, context_used

        if operation == OP_FAILURE_CORRECTION_COMMIT:
            # Before correction commit there is intentionally no registered correction
            # to resolve from TeachingSession.  The exact prepared GT3 inspection
            # bundle is therefore explicit turn input; guessing a bundle here would
            # create a hidden workflow edge.
            _strict_keys(
                data,
                allowed={"bundle_id", "expected_project_revision"},
                required=required_payload_fields,
            )
            bundle_id = _text(
                data.get("bundle_id"),
                code="GTP5_CORRECTION_BUNDLE_ID_REQUIRED",
                allow_empty=False,
            )
            expected_project_revision = data.get("expected_project_revision")
            result = self._inspection.commit_human_correction(
                bundle_id=bundle_id,
                expected_project_revision=expected_project_revision,
                expected_session_revision=source_session_revision,
            )
            return result, context_used

        if operation == OP_CORRECTION_VERIFY:
            _strict_keys(data, allowed={"bundle_id", "minimum_similarity", "expected_project_revision"})
            bundle_id = _text(data.get("bundle_id"))
            project_revision = data.get("expected_project_revision")
            if not bundle_id:
                try:
                    resolved = self._inspection.resolve_registered_correction_bundle(
                        session_id=session_id,
                        expected_session_revision=source_session_revision,
                    )
                except GuidedTeachingFailureInspectionError as exc:
                    raise GuidedTeachingTurnDispatchError(
                        "GTP5_REGISTERED_CORRECTION_NOT_READY", str(exc)
                    ) from exc
                bundle_id = _text(resolved.get("bundle_id"), allow_empty=False)
                project_revision = int(resolved.get("project_revision", 0) or 0)
            verify_kwargs: dict[str, Any] = {
                "bundle_id": bundle_id,
                "expected_session_revision": source_session_revision,
                "expected_project_revision": project_revision,
            }
            if "minimum_similarity" in data:
                verify_kwargs["minimum_similarity"] = data.get("minimum_similarity")
            result = self._verification.verify(**verify_kwargs)
            return result, context_used

        if operation == OP_ACTION_ATTEMPT:
            _strict_keys(
                data,
                allowed={"action_kind", "action_params", "expected_postcondition_ref", "expected_postcondition", "minimum_similarity", "run_wait_timeout_ms"},
            )
            action = self._resolve_action_payload(turn_id=turn_id, admission=admission, explicit=data)
            try:
                correction = self._inspection.resolve_registered_correction_bundle(
                    session_id=session_id,
                    expected_session_revision=source_session_revision,
                )
            except GuidedTeachingFailureInspectionError as exc:
                raise GuidedTeachingTurnDispatchError(
                    "GTP5_REGISTERED_CORRECTION_NOT_READY", str(exc)
                ) from exc
            try:
                context = self._actuation.resolve_for_action(
                    session_id=session_id,
                    expected_context_revision=expected_context_revision,
                )
            except GuidedTeachingActuationContextError as exc:
                raise GuidedTeachingTurnDispatchError("GTP5_ACTUATION_CONTEXT_NOT_READY", str(exc)) from exc
            mode = _text(context.get("execution_mode"), code="GTP5_EXECUTION_MODE_REQUIRED", allow_empty=False)
            try:
                mode_profile = teaching_execution_mode_profile(mode)
            except GuidedTeachingActuationContextError as exc:
                raise GuidedTeachingTurnDispatchError("GTP5_EXECUTION_MODE_PROFILE_INVALID", str(exc)) from exc
            if bool(mode_profile.get("real_input_confirmation_required", False)) and not operator_confirmed_real_input:
                raise GuidedTeachingTurnDispatchError("GTP5_PER_ATTEMPT_REAL_INPUT_CONFIRMATION_REQUIRED")
            context_used = {
                "context_ref": _text(context.get("context_ref")),
                "context_revision": int(context.get("context_revision", 0) or 0),
                "seed_blueprint_sha256": _text(context.get("seed_blueprint_sha256")),
                "execution_mode": mode,
                "execution_mode_profile": mode_profile,
                "output_transport": deepcopy(dict(context.get("output_transport") or {})),
                "window_context": deepcopy(dict(context.get("window_context") or {})),
                "operator_confirmation_persisted": False,
            }
            intent = admission.get("turn_intent") if isinstance(admission.get("turn_intent"), Mapping) else {}
            instruction_ref = _text(intent.get("user_intent_ref")) or _text(admission.get("admission_id"), allow_empty=False)
            action_kwargs: dict[str, Any] = {
                "session_id": session_id,
                "bundle_id": _text(correction.get("bundle_id"), allow_empty=False),
                "human_instruction_ref": instruction_ref,
                "action_kind": action["action_kind"],
                "action_params": action["action_params"],
                "seed_blueprint_path": _text(context.get("seed_blueprint_path"), allow_empty=False),
                "execution_mode": mode,
                "operator_confirmed_real_input": operator_confirmed_real_input,
                "operator_confirmed_target_preparation": operator_confirmed_target_preparation,
                "emergency_stop_armed": emergency_stop_armed,
                "human_takeover_priority": human_takeover_priority,
                "expected_project_revision": int(correction.get("project_revision", 0) or 0),
                "expected_session_revision": source_session_revision,
                "expected_postcondition_ref": action["expected_postcondition_ref"],
                "expected_postcondition": action["expected_postcondition"],
            }
            if "minimum_similarity" in action:
                action_kwargs["minimum_similarity"] = action["minimum_similarity"]
            if "run_wait_timeout_ms" in action:
                action_kwargs["run_wait_timeout_ms"] = action["run_wait_timeout_ms"]
            result = self._action.attempt(**action_kwargs)
            return result, context_used

        if operation == OP_LEARNING_FEEDBACK_COMMIT:
            _strict_keys(
                data,
                allowed={"correction_verification", "action_result", "finalize_teaching_session"},
                required=required_payload_fields,
            )
            verification = data.get("correction_verification")
            action_result = data.get("action_result")
            if not isinstance(verification, Mapping):
                raise GuidedTeachingTurnDispatchError("GTP5_CORRECTION_VERIFICATION_OBJECT_REQUIRED")
            if action_result is not None and not isinstance(action_result, Mapping):
                raise GuidedTeachingTurnDispatchError("GTP5_ACTION_RESULT_OBJECT_REQUIRED")
            finalize_teaching_session = data.get("finalize_teaching_session", True)
            finalize_teaching_session = _strict_bool(
                finalize_teaching_session, code="GTP5_FINALIZE_TEACHING_SESSION_BOOLEAN_REQUIRED"
            )
            result = self._feedback.commit(
                session_id=session_id,
                correction_verification=verification,
                action_result=action_result,
                expected_session_revision=source_session_revision,
                finalize_teaching_session=finalize_teaching_session,
            )
            return result, context_used

        if operation == OP_SESSION_FINALIZE:
            _strict_keys(data, allowed={"outcome", "reason_code"}, required=required_payload_fields)
            result = self._teaching.finalize(
                session_id=session_id,
                outcome=_text(data.get("outcome"), code="GTP5_FINALIZE_OUTCOME_REQUIRED", allow_empty=False),
                reason_code=_text(data.get("reason_code"), code="GTP5_FINALIZE_REASON_REQUIRED", allow_empty=False),
                expected_revision=source_session_revision,
            )
            return result, context_used

        raise GuidedTeachingTurnDispatchError("GTP5_ADMITTED_OPERATION_UNSUPPORTED", operation)

    def dispatch(
        self,
        *,
        turn_id: str,
        expected_admission_id: str = "",
        expected_admission_content_hash: str = "",
        operation_payload: Mapping[str, Any] | None = None,
        expected_context_revision: int | None = None,
        operator_confirmed_real_input: bool = False,
        operator_confirmed_target_preparation: bool = False,
        emergency_stop_armed: bool = False,
        human_takeover_priority: bool = False,
    ) -> dict[str, Any]:
        turn = _text(turn_id, code="GTP5_TURN_ID_INVALID", allow_empty=False)
        expected_id = _text(expected_admission_id)
        expected_hash = _text(expected_admission_content_hash)
        payload = _mapping(operation_payload)
        operator_confirmed_real_input = _strict_bool(
            operator_confirmed_real_input, code="GTP5_REAL_INPUT_CONFIRMATION_BOOLEAN_REQUIRED"
        )
        operator_confirmed_target_preparation = _strict_bool(
            operator_confirmed_target_preparation, code="GTP5_TARGET_PREPARATION_CONFIRMATION_BOOLEAN_REQUIRED"
        )
        emergency_stop_armed = _strict_bool(
            emergency_stop_armed, code="GTP5_EMERGENCY_STOP_BOOLEAN_REQUIRED"
        )
        human_takeover_priority = _strict_bool(
            human_takeover_priority, code="GTP5_HUMAN_TAKEOVER_BOOLEAN_REQUIRED"
        )

        admission = self._exact_admission(
            turn_id=turn,
            expected_admission_id=expected_id,
            expected_admission_content_hash=expected_hash,
        )
        operation = _text(admission.get("admitted_operation"), code="GTP5_ADMITTED_OPERATION_REQUIRED", allow_empty=False)
        if operation not in GUIDED_TEACHING_PRODUCT_OPERATIONS or guided_teaching_operation_spec(operation) is None:
            raise GuidedTeachingTurnDispatchError("GTP5_ADMITTED_OPERATION_CONTRACT_UNKNOWN", operation)
        session_id = _text(admission.get("session_id"))
        source_session_revision = int(admission.get("source_session_revision", 0) or 0)

        request_semantic = {
            "turn_id": turn,
            "admission_id": _text(admission.get("admission_id")),
            "admission_content_hash": _text(admission.get("admission_content_hash")),
            "operation": operation,
            "operation_payload": payload,
            "expected_context_revision": expected_context_revision,
            "operator_confirmed_real_input": bool(operator_confirmed_real_input),
            "operator_confirmed_target_preparation": bool(operator_confirmed_target_preparation),
            "emergency_stop_armed": bool(emergency_stop_armed),
            "human_takeover_priority": bool(human_takeover_priority),
        }
        request_hash = _semantic_hash(request_semantic)

        with self._lock:
            prior = self._receipts.get(turn)
            if prior is not None:
                if _text(prior.get("dispatch_request_hash")) != request_hash:
                    raise GuidedTeachingTurnDispatchError("GTP5_TURN_ALREADY_DISPATCHED_CONFLICT")
                self._receipts.move_to_end(turn)
                return deepcopy(prior)
            if self._active_turn_id:
                raise GuidedTeachingTurnDispatchError("GTP5_TURN_DISPATCH_ALREADY_ACTIVE", self._active_turn_id)
            self._active_turn_id = turn

        operation_invoked = False
        try:
            try:
                result, context_used = self._invoke(
                    operation=operation,
                    session_id=session_id,
                    source_session_revision=source_session_revision,
                    admission=admission,
                    turn_id=turn,
                    payload=payload,
                    expected_context_revision=expected_context_revision,
                    operator_confirmed_real_input=operator_confirmed_real_input,
                    operator_confirmed_target_preparation=operator_confirmed_target_preparation,
                    emergency_stop_armed=emergency_stop_armed,
                    human_takeover_priority=human_takeover_priority,
                )
                operation_invoked = True
                dispatch_ok = bool(result.get("ok", True)) if isinstance(result, Mapping) else True
                reason = _text(result.get("reason")) if isinstance(result, Mapping) else ""
                operation_result = deepcopy(dict(result)) if isinstance(result, Mapping) else {"value": result}
                error_type = ""
            except GuidedTeachingTurnDispatchError:
                raise
            except Exception as exc:
                operation_invoked = True
                dispatch_ok = False
                reason = "GTP5_EXISTING_GT_OPERATION_RAISED"
                operation_result = {"error_type": type(exc).__name__, "error": str(exc)}
                error_type = type(exc).__name__

            receipt_core = {
                "schema": GUIDED_TEACHING_TURN_DISPATCH_SCHEMA,
                "contract": GUIDED_TEACHING_TURN_DISPATCH_CONTRACT,
                "turn_id": turn,
                "admission_id": _text(admission.get("admission_id")),
                "admission_content_hash": _text(admission.get("admission_content_hash")),
                "admitted_operation": operation,
                "session_id": session_id,
                "source_projection_hash": _text(admission.get("source_projection_hash")),
                "source_session_revision": source_session_revision,
                "dispatch_request_hash": request_hash,
                "operation_invoked": operation_invoked,
                "operation_invocation_count": 1 if operation_invoked else 0,
                "dispatch_ok": dispatch_ok,
                "reason": reason or ("GTP5_EXACTLY_ONE_EXISTING_GT_OPERATION_DISPATCHED" if dispatch_ok else "GTP5_EXISTING_GT_OPERATION_FAILED"),
                "operation_result": operation_result,
                "actuation_context_used": context_used,
                "automatic_followup": False,
                "followup_operation_invoked": False,
                "operator_confirmation_persisted": False,
                "private_chain_of_thought_persisted": False,
                "error_type": error_type,
            }
            receipt_core["dispatch_receipt_id"] = _stable_id(
                "teaching.turn.dispatch", {k: v for k, v in receipt_core.items() if k != "operation_result"}
            )
            receipt_core["dispatch_receipt_hash"] = _semantic_hash(receipt_core)
            with self._lock:
                self._receipts[turn] = deepcopy(receipt_core)
                self._receipts.move_to_end(turn)
                while len(self._receipts) > self._max_receipts:
                    self._receipts.popitem(last=False)
            return deepcopy(receipt_core)
        finally:
            with self._lock:
                if self._active_turn_id == turn:
                    self._active_turn_id = ""


__all__ = [
    "GUIDED_TEACHING_TURN_DISPATCH_SCHEMA",
    "GUIDED_TEACHING_TURN_DISPATCH_CONTRACT",
    "GuidedTeachingTurnDispatchError",
    "GuidedTeachingTurnDispatchBridgeService",
]
