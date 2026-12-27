from __future__ import annotations

"""GTP2 typed Teaching Turn contract and one-turn admission boundary.

A Teaching Turn is one explicit user-facing intent to advance an already-existing
Guided Teaching classroom by *at most one* existing GT product operation.  This
module validates the requested operation against the exact current GTP1
classroom projection and records a bounded, process-local admission fact.

It deliberately does **not** dispatch that operation.  It is not a teaching
scheduler, workflow engine, Conversation router, Runtime, Runner, or execution
adapter.  GTP3 may later consume this contract from Resident Conversation, but
an admitted turn still requires an explicit operation submission through the
existing typed GT product surface.
"""

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
import threading
from typing import Any, Mapping, Sequence

from automation_studio.guided_teaching_product_projection import (
    GuidedTeachingProductProjectionService,
)


GUIDED_TEACHING_TURN_INTENT_SCHEMA = "guided_teaching_turn_intent_v0_1"
GUIDED_TEACHING_TURN_ADMISSION_SCHEMA = "guided_teaching_turn_admission_v0_1"
GUIDED_TEACHING_TURN_ADMISSION_CONTRACT = (
    "explicit_single_user_teaching_turn_exact_gtp1_projection_hash_and_optional_session_revision_"
    "freshness_gate_requested_operation_must_be_one_current_non_authoritative_next_step_option_"
    "one_turn_id_one_operation_idempotent_same_request_conflict_fail_closed_process_local_bounded_"
    "admission_record_only_no_operation_dispatch_no_teaching_scheduler_no_conversation_or_qt_"
    "orchestration_no_capture_model_training_blueprint_runtimeplan_runner_input_shell_mcp_strategy_"
    "or_learned_capability_authority_v0_1"
)

MAX_IDENTIFIER_CHARS = 1024
MAX_CONTEXT_REFS = 64
DEFAULT_MAX_RECENT_TURNS = 256


class GuidedTeachingTurnAdmissionError(ValueError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _identifier(value: Any, *, code: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise GuidedTeachingTurnAdmissionError(code)
    text = value.strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > MAX_IDENTIFIER_CHARS or any(ord(ch) < 32 for ch in text):
        raise GuidedTeachingTurnAdmissionError(code)
    return text


def _refs(values: Sequence[Any] | None, *, code: str) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise GuidedTeachingTurnAdmissionError(code)
    if len(values) > MAX_CONTEXT_REFS:
        raise GuidedTeachingTurnAdmissionError(f"{code}_LIMIT")
    result: list[str] = []
    for raw in values:
        ref = _identifier(raw, code=code)
        if ref not in result:
            result.append(ref)
    return tuple(result)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Mapping[str, Any]) -> str:
    return "sha256:" + sha256(_canonical_json(dict(value)).encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Mapping[str, Any]) -> str:
    return f"{prefix}." + sha256(_canonical_json(dict(value)).encode("utf-8")).hexdigest()[:24]


class GuidedTeachingTurnAdmissionService:
    """Process-local GTP2 admission over the exact read-only GTP1 projection."""

    def __init__(
        self,
        *,
        projection_service: GuidedTeachingProductProjectionService,
        max_recent_turns: int = DEFAULT_MAX_RECENT_TURNS,
    ) -> None:
        if isinstance(max_recent_turns, bool) or int(max_recent_turns) < 1:
            raise GuidedTeachingTurnAdmissionError("GTP2_MAX_RECENT_TURNS_INVALID")
        self._projection = projection_service
        self._max_recent_turns = int(max_recent_turns)
        self._admissions: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._admissions_lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_TURN_ADMISSION_SCHEMA,
            "contract": GUIDED_TEACHING_TURN_ADMISSION_CONTRACT,
            "available": True,
            "process_local": True,
            "bounded_recent_turns": self._max_recent_turns,
            "recorded_turn_count": self._recorded_turn_count(),
            "one_turn_one_operation": True,
            "requires_exact_projection_hash": True,
            "supports_optional_exact_session_revision": True,
            "same_turn_same_request_idempotent": True,
            "same_turn_different_request_fail_closed": True,
            "operation_dispatch_performed": False,
            "requires_explicit_operation_submission": True,
            "teaching_scheduler_authority": False,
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
        }


    def _recorded_turn_count(self) -> int:
        with self._admissions_lock:
            return len(self._admissions)

    def snapshot(self, *, turn_id: str) -> dict[str, Any]:
        normalized = _identifier(turn_id, code="GTP2_TURN_ID_INVALID")
        with self._admissions_lock:
            record = deepcopy(self._admissions.get(normalized))
            if record is not None:
                self._admissions.move_to_end(normalized)
        if record is None:
            return {
                "schema": GUIDED_TEACHING_TURN_ADMISSION_SCHEMA,
                "contract": GUIDED_TEACHING_TURN_ADMISSION_CONTRACT,
                "found": False,
                "turn_id": normalized,
                **self.status(),
            }
        return {"found": True, **record, **self.status()}

    def admit(
        self,
        *,
        turn_id: str,
        requested_operation: str,
        expected_projection_hash: str,
        session_id: str = "",
        expected_session_revision: int | None = None,
        user_intent_ref: str = "",
        context_refs: Sequence[Any] | None = None,
    ) -> dict[str, Any]:
        turn = _identifier(turn_id, code="GTP2_TURN_ID_INVALID")
        operation = _identifier(requested_operation, code="GTP2_REQUESTED_OPERATION_INVALID")
        projection_hash = _identifier(expected_projection_hash, code="GTP2_EXPECTED_PROJECTION_HASH_INVALID")
        session = _identifier(session_id, code="GTP2_SESSION_ID_INVALID", allow_empty=True)
        intent_ref = _identifier(user_intent_ref, code="GTP2_USER_INTENT_REF_INVALID", allow_empty=True)
        refs = _refs(context_refs, code="GTP2_CONTEXT_REF_INVALID")

        if expected_session_revision is not None:
            if isinstance(expected_session_revision, bool) or int(expected_session_revision) < 0:
                raise GuidedTeachingTurnAdmissionError("GTP2_EXPECTED_SESSION_REVISION_INVALID")
            expected_revision: int | None = int(expected_session_revision)
        else:
            expected_revision = None

        current = self._projection.snapshot(session_id=session)
        current_hash = _text(current.get("projection_hash"))
        if not current_hash or current_hash != projection_hash:
            raise GuidedTeachingTurnAdmissionError("GTP2_PROJECTION_STALE_OR_MISMATCH")

        found = bool(current.get("found", False))
        current_session_id = _text(current.get("session_id")) if found else ""
        current_revision = int(current.get("session_revision", 0) or 0) if found else 0
        if session and found and current_session_id != session:
            raise GuidedTeachingTurnAdmissionError("GTP2_SESSION_ID_MISMATCH")
        if expected_revision is not None:
            if not found or current_revision != expected_revision:
                raise GuidedTeachingTurnAdmissionError("GTP2_SESSION_REVISION_STALE_OR_MISMATCH")

        options = current.get("next_step_options", [])
        if not isinstance(options, list):
            raise GuidedTeachingTurnAdmissionError("GTP2_PROJECTION_OPTIONS_INVALID")
        matches = [
            dict(item)
            for item in options
            if isinstance(item, Mapping) and _text(item.get("operation")) == operation
        ]
        if len(matches) != 1:
            raise GuidedTeachingTurnAdmissionError("GTP2_OPERATION_NOT_CURRENTLY_ADMISSIBLE")
        option = matches[0]
        if bool(option.get("admission_authority", False)) or bool(option.get("execution_authority", False)):
            raise GuidedTeachingTurnAdmissionError("GTP2_PROJECTION_OPTION_AUTHORITY_INVALID")

        intent = {
            "schema": GUIDED_TEACHING_TURN_INTENT_SCHEMA,
            "turn_id": turn,
            "requested_operation": operation,
            "session_id": current_session_id or session,
            "expected_projection_hash": projection_hash,
            "expected_session_revision": expected_revision,
            "user_intent_ref": intent_ref,
            "context_refs": list(refs),
        }
        semantic = {
            "turn_id": turn,
            "requested_operation": operation,
            "session_id": intent["session_id"],
            "projection_hash": projection_hash,
            "session_revision": current_revision if found else 0,
            "user_intent_ref": intent_ref,
            "context_refs": list(refs),
        }
        admission_id = _stable_id("teaching.turn.admission", semantic)
        admission = {
            "schema": GUIDED_TEACHING_TURN_ADMISSION_SCHEMA,
            "contract": GUIDED_TEACHING_TURN_ADMISSION_CONTRACT,
            "admitted": True,
            "admission_id": admission_id,
            "turn_intent": intent,
            "admitted_operation": operation,
            "session_id": intent["session_id"],
            "source_projection_hash": projection_hash,
            "source_stage": _text(current.get("stage")),
            "source_classroom_state": _text(current.get("classroom_state")),
            "source_session_revision": current_revision if found else 0,
            "source_cognitive_state_ref": _text(current.get("cognitive_state_ref")),
            "option_reason_code": _text(option.get("reason_code")),
            "human_input_required": bool(option.get("human_input_required", False)),
            "one_turn_one_operation": True,
            "operation_dispatch_performed": False,
            "operation_invoked": False,
            "requires_explicit_operation_submission": True,
            "automatic_followup_admission": False,
            "scheduler_authority": False,
            "execution_authority": False,
        }
        admission["admission_content_hash"] = _hash(admission)

        with self._admissions_lock:
            prior = self._admissions.get(turn)
            if prior is not None:
                if prior.get("admission_content_hash") != admission["admission_content_hash"]:
                    raise GuidedTeachingTurnAdmissionError("GTP2_TURN_ID_CONFLICT")
                self._admissions.move_to_end(turn)
                return deepcopy(prior)

            self._admissions[turn] = deepcopy(admission)
            self._admissions.move_to_end(turn)
            while len(self._admissions) > self._max_recent_turns:
                self._admissions.popitem(last=False)
        return deepcopy(admission)


__all__ = [
    "GUIDED_TEACHING_TURN_INTENT_SCHEMA",
    "GUIDED_TEACHING_TURN_ADMISSION_SCHEMA",
    "GUIDED_TEACHING_TURN_ADMISSION_CONTRACT",
    "GuidedTeachingTurnAdmissionError",
    "GuidedTeachingTurnAdmissionService",
]
