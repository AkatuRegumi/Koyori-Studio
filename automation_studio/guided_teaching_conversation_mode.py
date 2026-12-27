from __future__ import annotations

"""GTP3 Resident Conversation teaching-mode proposal/admission adapter.

One explicit user message may be interpreted as at most one existing Guided
Teaching product operation. Explicit safety stop/cancel wording and a deliberately
tiny set of whole-message trivial fast paths are deterministic; ordinary teaching
semantics are delegated to the existing MT2 proposal-only reasoning service,
which may suggest only one exact current GTP1 classroom option.
A submitted teaching turn is still recorded through the existing GTP2 admission
service, which revalidates the exact projection/session facts.

This module deliberately stops at admission. It never dispatches the admitted
GT operation or chains a follow-up turn. The optional model path is an injected,
bounded advisory resource only; it owns no Capture, Training, Blueprint,
RuntimePlan, Runner, Input, Shell, MCP, Strategy Memory or Learned Capability
authority. The exact GTP1/GTP2 gates remain the authority boundary.
"""

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
import math
import re
import threading
from typing import Any, Mapping, Sequence

from automation_studio.guided_teaching_action_contract import (
    CONVERSATIONAL_ACTION_KINDS,
    GUIDED_TEACHING_ACTION_SPECS,
    SUPPORTED_ACTION_KINDS,
)
from automation_studio.guided_teaching_operation_contract import (
    CONVERSATION_PAYLOAD_ACTION,
    CONVERSATION_PAYLOAD_EXTERNAL,
    CONVERSATION_PAYLOAD_NONE,
    CONVERSATION_PAYLOAD_START,
    GUIDED_TEACHING_CONVERSATION_DIRECT_DISPATCH_OPERATIONS,
    GUIDED_TEACHING_OPERATION_SPECS,
    GUIDED_TEACHING_PRODUCT_OPERATIONS,
    OP_ACTION_ATTEMPT,
    OP_APPEND_EVIDENCE,
    OP_CORRECTION_VERIFY,
    OP_FAILURE_CORRECTION_COMMIT,
    OP_FAILURE_INSPECTION_PREPARE,
    OP_LEARNING_FEEDBACK_COMMIT,
    OP_SESSION_FINALIZE,
    OP_START,
    OP_VISUAL_PROBE,
    guided_teaching_operation_label,
    guided_teaching_operation_spec,
)
from automation_studio.guided_teaching_product_projection import GuidedTeachingProductProjectionService
from automation_studio.guided_teaching_turn_admission import (
    GuidedTeachingTurnAdmissionError,
    GuidedTeachingTurnAdmissionService,
)


GUIDED_TEACHING_CONVERSATION_MODE_SCHEMA = "guided_teaching_conversation_mode_v0_1"
GUIDED_TEACHING_CONVERSATION_MODE_CONTRACT = (
    "resident_conversation_explicit_teaching_mode_safety_deterministic_model_first_ordinary_semantics_"
    "single_message_to_at_most_one_existing_gtp1_operation_proposal_then_exact_gtp2_admission_"
    "no_hidden_followup_"
    "no_operation_dispatch_no_teaching_scheduler_no_model_authority_no_capture_training_blueprint_"
    "runtimeplan_runner_input_shell_mcp_strategy_or_learned_capability_authority_v0_1"
)

GTP3_INTENT_UNRESOLVED = "GTP3_TEACHING_INTENT_UNRESOLVED"
GTP3_INTENT_AMBIGUOUS = "GTP3_TEACHING_INTENT_AMBIGUOUS"
GTP3_INTENT_NOT_CURRENTLY_ADMISSIBLE = "GTP3_TEACHING_INTENT_NOT_CURRENTLY_ADMISSIBLE"
GTP3_PROJECTION_UNAVAILABLE = "GTP3_CLASSROOM_PROJECTION_UNAVAILABLE"
GTP3_NEGATED_OR_CANCELLED = "GTP3_NEGATED_OR_CANCELLED"

MAX_USER_TEXT_CHARS = 4000
MAX_CONTEXT_REFS = 64
DEFAULT_MAX_SUBMITTED_TURNS = 256
DEFAULT_MAX_RECENT_CONTEXT_ITEMS = 12
MAX_RECENT_CONTEXT_TEXT_CHARS = 1200



# Product operation phrases remain owned by guided_teaching_operation_contract.
# TBS1 deliberately prevents that vocabulary from becoming the primary natural-
# language semantic owner. Deterministic handling is restricted to explicit
# safety stop/cancel language and a tiny whole-message fast path for starting an
# otherwise idle teaching session. All context-dependent language goes to MT2.
#
# These safety expressions are intentionally anchored. In particular, "算了"
# is accepted only as an actual cancel utterance, so a question such as
# "刚才那遍算了吗？" cannot be swallowed by substring matching.
_SAFETY_STOP_PATTERNS = (
    r"^(?:先)?(?:不要|别)(?:再)?(?:开始教学|继续教学|继续|开始|操作|执行|演示|教学)(?:了|吧)?(?:[，, ]*算了(?:吧)?)?[。.!！?？…]*$",
    r"^(?:取消|停止)(?:这次|当前)?(?:教学|操作|执行|演示)?(?:了|吧)?[。.!！?？…]*$",
    r"^算了(?:吧)?[。.!！?？…]*$",
    r"^(?:do\s+not|don't|dont)\s+(?:continue|start|execute|act|demonstrate|teach)(?:\s+now)?[.!?]*$",
    r"^(?:stop|cancel)(?:\s+(?:teaching|the\s+teaching|this|it))?[.!?]*$",
    r"^(?:やめて?|停止|キャンセル)(?:して)?[。.!！?？…]*$",
)

# Only OP_START is allowed as a deterministic semantic fast path, and only when
# one of its shared product phrases matches the whole normalized message.
# This keeps "开始教学" responsive without letting broad substring regexes own
# ordinary teaching semantics such as repeat/progress/continuation questions.
_DETERMINISTIC_FAST_PATH_OPERATIONS = frozenset({OP_START})


def _text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _semantic_hash(value: Mapping[str, Any]) -> str:
    return "sha256:" + sha256(_canonical_json(dict(value)).encode("utf-8")).hexdigest()


def _normalize_user_text(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("GTP3_USER_TEXT_INVALID")
    text = value.strip()
    if not text or len(text) > MAX_USER_TEXT_CHARS or any(ord(ch) == 0 for ch in text):
        raise ValueError("GTP3_USER_TEXT_INVALID")
    return text


_TEACHING_START_PREFIX_REGEXES = (
    r"^(?:好[，, ]*)?(?:(?:那|那么)[，, ]*)?(?:我(?:来)?)?(?:开始)?(?:教你一下|教你这个|教你|开始教学|开始教)(?:怎么|如何|一下|这个)?[：:\s]*",
    r"^(?:let\s+me\s+)?(?:teach\s+you|start\s+teaching)(?:\s+how\s+to)?[：:\s]*",
)


def _conversation_start_payload(user_text: str) -> dict[str, Any]:
    normalized = re.sub(r"\s+", " ", user_text.strip())
    subject = normalized
    for pattern in _TEACHING_START_PREFIX_REGEXES:
        stripped = re.sub(pattern, "", normalized, count=1, flags=re.IGNORECASE).strip(" ：:，,。.!！?")
        if stripped != normalized:
            subject = stripped or normalized
            break
    digest = sha256(subject.encode("utf-8")).hexdigest()[:24]
    return {
        "goal_ref": f"resident.teaching.goal.{digest}",
        "teaching_subject": subject[:512],
    }


def _normalize_refs(values: Sequence[Any] | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError("GTP3_CONTEXT_REFS_LIST_REQUIRED")
    if len(values) > MAX_CONTEXT_REFS:
        raise ValueError("GTP3_CONTEXT_REFS_LIMIT")
    out: list[str] = []
    for raw in values:
        ref = _text(raw)
        if not ref or len(ref) > 1024 or any(ord(ch) < 32 for ch in ref):
            raise ValueError("GTP3_CONTEXT_REF_INVALID")
        if ref not in out:
            out.append(ref)
    return out


def _current_options(projection: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = projection.get("next_step_options", [])
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping) and _text(item.get("operation"))]


def _matches(pattern: str, normalized: str) -> bool:
    return re.search(pattern, normalized, flags=re.IGNORECASE) is not None


def _bounded_text(value: Any, limit: int = MAX_RECENT_CONTEXT_TEXT_CHARS) -> str:
    text = _text(value)
    return text[: max(0, int(limit))]


def _model_call_outcome(model_proposal: Mapping[str, Any], *, model_service_available: bool) -> str:
    if not model_proposal:
        return "MODEL_NOT_NEEDED" if model_service_available else "MODEL_SERVICE_UNAVAILABLE"
    if not bool(model_proposal.get("model_call_attempted", False)):
        return "MODEL_NOT_ISSUED"
    error_code = _text(model_proposal.get("model_error_code"))
    reason = _text(model_proposal.get("reason"))
    if bool(model_proposal.get("model_call_cancelled", False)):
        return "MODEL_CANCELLED"
    if bool(model_proposal.get("model_call_timed_out", False)):
        return "MODEL_TIMEOUT"
    if error_code and (
        "UNAVAILABLE" in error_code or "HEALTH" in error_code or "REJECT" in error_code
    ):
        return "MODEL_PROVIDER_UNAVAILABLE"
    if not bool(model_proposal.get("model_call_issued", False)):
        return "MODEL_NOT_ISSUED"
    if not bool(model_proposal.get("model_call_completed", False)):
        return "MODEL_INCOMPLETE"
    # D4 may mark a valid, completed advisory as HUMAN_REQUIRED and attach
    # D4_MODEL_REQUIRES_HUMAN. This is a clarification outcome, not provider
    # failure. Preserve all actual provider/transport errors as failures.
    if reason == "MT2_MODEL_REQUIRES_CLARIFICATION" and error_code in {
        "", "D4_MODEL_REQUIRES_HUMAN",
    }:
        return "MODEL_CLARIFICATION_REQUIRED"
    if error_code:
        return "MODEL_FAILED"
    if reason == "MT2_MODEL_NO_MATCH":
        return "MODEL_NO_MATCH"
    if not bool(model_proposal.get("resolved", False)):
        return "MODEL_INVALID_OR_REJECTED_RESULT"
    return "MODEL_RESULT_AVAILABLE"


def _model_advice_diagnostics(proposal: Mapping[str, Any], options: list[dict[str, Any]]) -> dict[str, Any]:
    """Whitelist MT2's diagnostic scalars; never expose a free-text advisory."""
    raw = proposal.get("model_advice_diagnostics")
    if not isinstance(raw, Mapping):
        return {}
    kind = raw.get("summary_kind")
    option = raw.get("summary_option")
    current = {_text(item.get("operation")) for item in options}
    confidence = raw.get("confidence")
    out = {
        "typed_response_accepted": raw.get("typed_response_accepted") is True,
        "summary_kind": kind if isinstance(kind, str) and kind in {"CURRENT_OPTION", "NO_MATCH", "OTHER", "UNAVAILABLE"} else "UNAVAILABLE",
        "summary_option": option if isinstance(option, str) and option in current else "",
        "needs_clarification": raw.get("needs_clarification") if type(raw.get("needs_clarification")) is bool else None,
        "confidence": confidence if type(confidence) in {int, float} and 0 <= confidence <= 1 and math.isfinite(confidence) else None,
    }
    for key in ("summary_sha256", "request_sha256", "response_sha256", "context_sha256"):
        value = raw.get(key)
        if isinstance(value, str) and re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", value):
            out[key] = value
    for key, limit in (("option_count", 32), ("recent_context_count", 12)):
        value = raw.get(key)
        if type(value) is int and 0 <= value <= limit:
            out[key] = value
    return out


def _dispatch_result_summary(receipt: Mapping[str, Any]) -> dict[str, Any]:
    operation_result = receipt.get("operation_result", {})
    operation_result = dict(operation_result) if isinstance(operation_result, Mapping) else {}
    summary: dict[str, Any] = {
        "admitted_operation": _text(receipt.get("admitted_operation")),
        "dispatch_ok": bool(receipt.get("dispatch_ok", False)),
        "dispatch_reason": _bounded_text(receipt.get("reason"), 256),
        "operation_invoked": bool(receipt.get("operation_invoked", False)),
    }
    assistant_message = _bounded_text(operation_result.get("assistant_message"))
    if assistant_message:
        summary["assistant_message"] = assistant_message
    for key in (
        "stage",
        "classroom_state",
        "reason",
        "current_demonstration_number",
        "completed_demonstration_number",
        "automatic_batch_size",
        "remaining_demonstrations_after_current",
        "remaining_demonstrations_for_next_batch",
        "human_review_handoff_available",
        "evidence_handoff_ready",
        "evidence_handoff_completed",
    ):
        if key in operation_result and isinstance(operation_result[key], (str, int, float, bool)):
            summary[key] = operation_result[key]
    for nested_key in ("learning_progress", "demonstration_observation"):
        nested = operation_result.get(nested_key, {})
        if not isinstance(nested, Mapping):
            continue
        bounded_nested: dict[str, Any] = {}
        for key in (
            "stage",
            "current_demonstration_number",
            "completed_demonstration_number",
            "automatic_batch_size",
            "remaining_demonstrations_after_current",
            "remaining_demonstrations_for_next_batch",
            "human_review_handoff_available",
            "evidence_handoff_ready",
            "evidence_handoff_completed",
        ):
            if key in nested and isinstance(nested[key], (str, int, float, bool)):
                bounded_nested[key] = nested[key]
        if bounded_nested:
            summary[nested_key] = bounded_nested
    return summary


def _interpret_explicit_operation(user_text: str, options: list[dict[str, Any]]) -> dict[str, Any]:
    normalized = re.sub(r"\s+", " ", user_text.strip().lower())

    if any(_matches(pattern, normalized) for pattern in _SAFETY_STOP_PATTERNS):
        return {
            "resolved": False,
            "reason": GTP3_NEGATED_OR_CANCELLED,
            "matched_operations": [],
            "proposal_source": "deterministic_safety_stop",
        }

    admissible = {_text(item.get("operation")) for item in options}
    matched: list[str] = []
    for operation in _DETERMINISTIC_FAST_PATH_OPERATIONS:
        operation_spec = GUIDED_TEACHING_OPERATION_SPECS.get(operation)
        if operation_spec is None or operation not in admissible:
            continue
        if any(
            re.fullmatch(pattern, normalized, flags=re.IGNORECASE) is not None
            for pattern in operation_spec.conversation_patterns
        ):
            matched.append(operation)

    matched = list(dict.fromkeys(matched))
    if len(matched) == 1:
        operation = matched[0]
        option = next(item for item in options if _text(item.get("operation")) == operation)
        return {
            "resolved": True,
            "reason": "GTP3_DETERMINISTIC_TRIVIAL_FAST_PATH_RESOLVED",
            "matched_operations": [operation],
            "proposed_operation": operation,
            "proposal_source": "deterministic_trivial_fast_path",
            "option_reason_code": _text(option.get("reason_code")),
            "human_input_required": bool(option.get("human_input_required", False)),
        }

    # Ordinary teaching language is intentionally not guessed from stage shape,
    # option count, or substring phrase matches. Even if GTP1 exposes exactly one
    # current option, that proves what is legal, not what the user meant.
    return {
        "resolved": False,
        "reason": GTP3_INTENT_UNRESOLVED,
        "matched_operations": [],
        "proposal_source": "model_first_ordinary_semantics",
    }



def _operation_payload_proposal(user_text: str, operation: str) -> tuple[dict[str, Any], bool, tuple[str, ...]]:
    spec = guided_teaching_operation_spec(operation)
    if spec is None:
        return {}, False, ()
    if spec.conversation_payload_mode == CONVERSATION_PAYLOAD_NONE:
        return {}, True, spec.required_payload_fields
    if spec.conversation_payload_mode == CONVERSATION_PAYLOAD_START:
        return _conversation_start_payload(user_text), True, spec.required_payload_fields
    if spec.conversation_payload_mode == CONVERSATION_PAYLOAD_EXTERNAL:
        return {}, False, spec.required_payload_fields
    if spec.conversation_payload_mode != CONVERSATION_PAYLOAD_ACTION:
        return {}, False, spec.required_payload_fields

    normalized = re.sub(r"\s+", " ", user_text.strip().lower())
    matched_action_kinds = [
        action_kind
        for action_kind, action_spec in GUIDED_TEACHING_ACTION_SPECS.items()
        if action_spec.conversation_patterns
        and any(_matches(pattern, normalized) for pattern in action_spec.conversation_patterns)
    ]
    if len(matched_action_kinds) == 1:
        action_kind = matched_action_kinds[0]
        return (
            {
                "action_kind": action_kind,
                "action_params": {},
                "resolved": True,
                "reason": GUIDED_TEACHING_ACTION_SPECS[action_kind].conversation_reason_code,
            },
            True,
            spec.required_payload_fields,
        )
    reason = (
        "GTP3_ACTION_KIND_AMBIGUOUS"
        if len(matched_action_kinds) > 1
        else "GTP3_ACTION_KIND_REQUIRES_EXPLICIT_CLICK_OR_DOUBLE_CLICK"
    )
    return (
        {
            "action_kind": "",
            "action_params": {},
            "resolved": False,
            "reason": reason,
            "matched_action_kinds": matched_action_kinds,
        },
        False,
        spec.required_payload_fields,
    )


def _user_failure_category(preview: Mapping[str, Any]) -> str:
    if bool(preview.get("resolved", preview.get("ok", False))):
        return ""
    outcome = _text(preview.get("model_invocation_outcome"))
    reason = _text(preview.get("reason"))
    if reason == GTP3_NEGATED_OR_CANCELLED or outcome == "MODEL_CANCELLED":
        return "CANCELLED"
    if outcome in {
        "MODEL_SERVICE_UNAVAILABLE",
        "MODEL_NOT_ISSUED",
        "MODEL_PROVIDER_UNAVAILABLE",
        "MODEL_TIMEOUT",
        "MODEL_INCOMPLETE",
        "MODEL_FAILED",
    }:
        return "MODEL_AVAILABILITY"
    if reason == GTP3_INTENT_NOT_CURRENTLY_ADMISSIBLE:
        return "ADMISSION"
    return "UNDERSTANDING"


def _assistant_message(preview: Mapping[str, Any], *, admitted: bool) -> str:
    if bool(preview.get("resolved", preview.get("ok", False))):
        operation = _text(preview.get("proposed_operation"))
        label = guided_teaching_operation_label(operation) or "当前教学步骤"
        if admitted:
            suffix = "这一轮只是确认了你的教学意图，还没有实际操作，也不会自动继续下一步。"
            if not bool(preview.get("operation_payload_ready", False)):
                suffix += " 还需要你在对应页面补充这一步所需的信息。"
            elif bool(preview.get("conversation_direct_dispatch", False)):
                suffix += " 这一步已经具备继续处理的条件，真正处理前仍会重新确认当前教学状态。"
            elif bool(preview.get("human_input_required", False)):
                suffix += " 还需要你明确补充当前要求的信息。"
            return f"我理解你想“{label}”。{suffix}"
        return f"我理解你想“{label}”。目前只是理解你的意思，还没有推进教学状态。"

    category = _user_failure_category(preview)
    outcome = _text(preview.get("model_invocation_outcome"))
    if category == "CANCELLED":
        return "这轮教学理解已经停止；没有推进任何教学操作。"
    if category == "MODEL_AVAILABILITY":
        if outcome == "MODEL_TIMEOUT":
            return "这句话需要语义判断，但教学模型这一轮超时了；我没有猜，也没有推进教学状态。"
        return "这句话需要语义判断，但教学模型这一轮没有正常返回；我没有猜，也没有推进教学状态。"
    if outcome == "MODEL_CLARIFICATION_REQUIRED":
        # The current GTP1 options are hints, not execution authority. Only
        # present available choices; never silently dispatch one on behalf of
        # the model or pretend the model understood the user's exact meaning.
        options = preview.get("current_options", [])
        labels = [
            guided_teaching_operation_label(_text(item.get("operation")))
            for item in options
            if isinstance(item, Mapping) and _text(item.get("operation"))
        ] if isinstance(options, list) else []
        choices = "、".join(dict.fromkeys(label for label in labels if label))
        hint = f"当前可选择：{choices}。" if choices else ""
        return (
            "我还不确定你指的是哪一步，需要你再说明一下；"
            "没有执行任何教学操作，也没有自动继续。"
            + hint
        )
    if category == "ADMISSION":
        operation = _text(preview.get("proposed_operation"))
        label = guided_teaching_operation_label(operation) or "这一步"
        return f"我理解你想“{label}”，但当前教学状态还不允许这样做；这一轮没有推进。"
    return "这句话我还不能唯一理解成当前可做的一步；我没有猜，也没有推进教学状态。"


class GuidedTeachingConversationModeService:
    """Stage-aware Resident Conversation teaching intent proposal + GTP2 admission."""

    def __init__(
        self,
        *,
        projection_service: GuidedTeachingProductProjectionService,
        turn_admission_service: GuidedTeachingTurnAdmissionService,
        model_intent_proposal_service: Any | None = None,
        max_submitted_turns: int = DEFAULT_MAX_SUBMITTED_TURNS,
        max_recent_context_items: int = DEFAULT_MAX_RECENT_CONTEXT_ITEMS,
    ) -> None:
        if isinstance(max_submitted_turns, bool) or int(max_submitted_turns) < 1:
            raise ValueError("GTP3_MAX_SUBMITTED_TURNS_INVALID")
        if isinstance(max_recent_context_items, bool) or int(max_recent_context_items) < 2:
            raise ValueError("GTP3_MAX_RECENT_CONTEXT_ITEMS_INVALID")
        self._projection = projection_service
        self._turns = turn_admission_service
        self._model_intent_proposal = model_intent_proposal_service
        if self._model_intent_proposal is not None and not callable(
            getattr(self._model_intent_proposal, "propose", None)
        ):
            raise ValueError("GTP3_MODEL_INTENT_PROPOSAL_SERVICE_INVALID")
        self._max_submitted_turns = int(max_submitted_turns)
        self._max_recent_context_items = int(max_recent_context_items)
        self._submitted_turns: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._submitted_turns_lock = threading.RLock()
        # TBS2: bounded process-local semantic context only. This is not a
        # durable transcript, memory writer, workflow authority, or execution
        # source. Raw user text is kept only in this in-memory ring and is
        # discarded with the Resident process.
        self._recent_context: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._recent_context_lock = threading.RLock()
        self._last_model_call: dict[str, Any] = {
            "outcome": "NO_TEACHING_MODEL_CALL_YET",
            "attempted": False,
            "issued": False,
            "completed": False,
            "timed_out": False,
            "cancelled": False,
        }
        self._last_model_call_lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        with self._last_model_call_lock:
            last_model_call = deepcopy(self._last_model_call)
        model_service_status: dict[str, Any] = {}
        if self._model_intent_proposal is not None:
            status_reader = getattr(self._model_intent_proposal, "status", None)
            if callable(status_reader):
                try:
                    raw_status = status_reader()
                except Exception:
                    raw_status = {}
                if isinstance(raw_status, Mapping):
                    model_service_status = deepcopy(dict(raw_status))
        teaching_reasoning_resource = (
            deepcopy(dict(model_service_status.get("reasoning_resource", {})))
            if isinstance(model_service_status.get("reasoning_resource"), Mapping)
            else {}
        )
        return {
            "schema": GUIDED_TEACHING_CONVERSATION_MODE_SCHEMA,
            "contract": GUIDED_TEACHING_CONVERSATION_MODE_CONTRACT,
            "available": True,
            "conversation_mode": True,
            "deterministic_explicit_phrase_interpretation": False,
            "deterministic_safety_stop_interpretation": True,
            "deterministic_trivial_fast_path_operations": sorted(_DETERMINISTIC_FAST_PATH_OPERATIONS),
            "model_first_ordinary_teaching_semantics": True,
            "single_current_option_is_not_user_intent": True,
            "conversation_start_payload_materialization": True,
            "conversation_start_payload_is_execution_authority": False,
            "model_invocation_performed": False,
            "model_invocation_completed": False,
            "model_invocation_truth_is_per_turn": True,
            "model_invocation_issue_truth_from_provider_host": True,
            "model_invocation_cancellation_supported": bool(
                self._model_intent_proposal is not None
                and callable(getattr(self._model_intent_proposal, "cancel_active", None))
            ),
            "teaching_reasoning_resource": teaching_reasoning_resource,
            "teaching_reasoning_resource_visible": bool(teaching_reasoning_resource),
            "teaching_reasoning_resource_source": str(
                model_service_status.get("reasoning_resource_source", "") or ""
            ),
            "consultation_preference_applies": False,
            "consultation_model_selector_applies": False,
            "subsystem_model_override": False,
            "future_shared_resident_reasoning_profile_recommended": bool(
                model_service_status.get(
                    "future_shared_resident_reasoning_profile_recommended",
                    False,
                )
            ),
            "last_model_call": last_model_call,
            "model_assisted_intent_proposal_available": self._model_intent_proposal is not None,
            "model_assisted_contextual_resolution_for_unresolved_or_ambiguous": True,
            "model_proposal_authority": False,
            "one_message_at_most_one_operation": True,
            "product_operation_contract_complete": all(
                bool(guided_teaching_operation_spec(operation))
                and bool(guided_teaching_operation_label(operation))
                for operation in GUIDED_TEACHING_PRODUCT_OPERATIONS
            ),
            "conversation_phrase_operations": sorted(
                operation
                for operation, spec in GUIDED_TEACHING_OPERATION_SPECS.items()
                if spec.conversation_patterns
            ),
            "conversation_direct_dispatch_operations": sorted(GUIDED_TEACHING_CONVERSATION_DIRECT_DISPATCH_OPERATIONS),
            "supported_action_kinds": sorted(SUPPORTED_ACTION_KINDS),
            "conversation_action_kinds": sorted(CONVERSATIONAL_ACTION_KINDS),
            "conversation_action_kind_contract_complete": all(
                bool(GUIDED_TEACHING_ACTION_SPECS[action_kind].conversation_reason_code)
                for action_kind in CONVERSATIONAL_ACTION_KINDS
            ),
            "uses_exact_gtp1_projection": True,
            "uses_gtp2_admission": True,
            "submitted_turn_records_process_local": True,
            "submitted_turn_records_public_structured_only": True,
            "submitted_turn_record_count": self._submitted_turn_record_count(),
            "latest_submitted_turn": self._latest_submitted_turn_summary(),
            "latest_submitted_turn_raw_user_text_exposed": False,
            "latest_submitted_turn_diagnostics_only": True,
            "recent_teaching_context_process_local": True,
            "recent_teaching_context_durable": False,
            "recent_teaching_context_memory_authority": False,
            "recent_teaching_context_max_items": self._max_recent_context_items,
            "recent_teaching_context_count": self._recent_context_count(),
            "operation_dispatch_performed": False,
            "automatic_followup": False,
            "teaching_scheduler_authority": False,
            "capture_authority": False,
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

    def cancel_active(self, *, reason: str = "resident_conversation_user_stop") -> dict[str, Any]:
        """Cancel only an in-flight MT2 teaching advisory request."""

        if self._model_intent_proposal is None:
            return {
                "cancel_requested": False,
                "active_run_count": 0,
                "terminated_worker_count": 0,
                "reason": "TEACHING_MODEL_SERVICE_UNAVAILABLE",
                "operation_dispatch_performed": False,
                "execution_authority": False,
            }
        cancel = getattr(self._model_intent_proposal, "cancel_active", None)
        if not callable(cancel):
            return {
                "cancel_requested": False,
                "active_run_count": 0,
                "terminated_worker_count": 0,
                "reason": "TEACHING_MODEL_CANCEL_UNAVAILABLE",
                "operation_dispatch_performed": False,
                "execution_authority": False,
            }
        result = cancel(reason=str(reason or "resident_conversation_user_stop"))
        payload = dict(result) if isinstance(result, Mapping) else {}
        return {
            **payload,
            "operation_dispatch_performed": False,
            "automatic_followup": False,
            "execution_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }

    def _recent_context_count(self) -> int:
        with self._recent_context_lock:
            return len(self._recent_context)

    def _append_recent_context(self, event: Mapping[str, Any]) -> None:
        event_id = _text(event.get("event_id"))
        session_id = _text(event.get("session_id"))
        if not event_id or not session_id:
            return
        record = deepcopy(dict(event))
        record["process_local"] = True
        record["durable"] = False
        record["private_chain_of_thought_persisted"] = False
        with self._recent_context_lock:
            self._recent_context[event_id] = record
            self._recent_context.move_to_end(event_id)
            while len(self._recent_context) > self._max_recent_context_items:
                self._recent_context.popitem(last=False)

    def recent_context_snapshot(
        self,
        *,
        session_id: str,
        max_session_revision: int | None = None,
    ) -> list[dict[str, Any]]:
        session = _text(session_id)
        if not session:
            return []
        revision_limit = None if max_session_revision is None else int(max_session_revision)
        with self._recent_context_lock:
            items = []
            for record in self._recent_context.values():
                if _text(record.get("session_id")) != session:
                    continue
                revision = int(record.get("source_session_revision", 0) or 0)
                if revision_limit is not None and revision > revision_limit:
                    continue
                items.append(deepcopy(record))
        return items[-self._max_recent_context_items :]

    def record_dispatch_result(self, receipt: Mapping[str, Any]) -> bool:
        if not isinstance(receipt, Mapping):
            return False
        turn = _text(receipt.get("turn_id"))
        session = _text(receipt.get("session_id"))
        if not turn or not session:
            return False
        with self._submitted_turns_lock:
            submitted = self._submitted_turns.get(turn)
            if submitted is None:
                return False
            if _text(submitted.get("session_id")) != session:
                return False
            admitted_operation = _text(submitted.get("admitted_operation"))
        if admitted_operation != _text(receipt.get("admitted_operation")):
            return False
        result_ref = _text(receipt.get("dispatch_receipt_id")) or _text(receipt.get("dispatch_receipt_hash"))
        event_id = f"dispatch:{turn}:{result_ref or _semantic_hash(dict(receipt))[:24]}"
        self._append_recent_context(
            {
                "event_id": event_id,
                "kind": "operation_result",
                "turn_id": turn,
                "session_id": session,
                "source_session_revision": int(receipt.get("source_session_revision", 0) or 0),
                "operation": admitted_operation,
                "result_ref": result_ref,
                "factual_result": _dispatch_result_summary(receipt),
            }
        )
        return True

    def preview(self, *, user_text: str, session_id: str = "") -> dict[str, Any]:
        text = _normalize_user_text(user_text)
        session = _text(session_id)
        projection = self._projection.snapshot(session_id=session)
        if not bool(projection.get("available", True)):
            return {
                "schema": GUIDED_TEACHING_CONVERSATION_MODE_SCHEMA,
                "ok": False,
                "reason": GTP3_PROJECTION_UNAVAILABLE,
                "assistant_message": "当前教学状态暂时读取不到；这一轮没有推进任何操作。",
                "user_failure_category": "ADMISSION",
                "operation_dispatch_performed": False,
                **self.status(),
            }
        options = _current_options(projection)
        effective_session = _text(projection.get("session_id")) or session
        source_revision = int(projection.get("session_revision", 0) or 0)
        recent_context = self.recent_context_snapshot(
            session_id=effective_session,
            max_session_revision=source_revision,
        )
        interpretation = _interpret_explicit_operation(text, options)
        model_proposal: dict[str, Any] = {}
        if (
            not bool(interpretation.get("resolved", False))
            and _text(interpretation.get("reason")) in {GTP3_INTENT_UNRESOLVED, GTP3_INTENT_AMBIGUOUS}
            and self._model_intent_proposal is not None
        ):
            try:
                candidate = self._model_intent_proposal.propose(
                    user_text=text,
                    projection=projection,
                    recent_context=recent_context,
                )
                if isinstance(candidate, Mapping):
                    model_proposal = deepcopy(dict(candidate))
            except Exception as exc:
                model_proposal = {
                    "resolved": False,
                    "reason": "GTP3_MODEL_INTENT_PROPOSAL_UNAVAILABLE",
                    "detail": f"{type(exc).__name__}: {exc}"[:1000],
                    "proposal_source": "model_assisted_exact_gtp1_option",
                    "admission_performed": False,
                    "operation_dispatch_performed": False,
                }
            if bool(model_proposal.get("resolved", False)):
                selected = _text(model_proposal.get("proposed_operation"))
                option = next(
                    (_item for _item in options if _text(_item.get("operation")) == selected),
                    None,
                )
                if option is not None:
                    interpretation = {
                        "resolved": True,
                        "reason": "GTP3_MODEL_ASSISTED_TEACHING_INTENT_RESOLVED",
                        "matched_operations": [selected],
                        "proposed_operation": selected,
                        "proposal_source": _text(model_proposal.get("proposal_source"))
                        or "model_assisted_exact_gtp1_option",
                        "option_reason_code": _text(option.get("reason_code")),
                        "human_input_required": bool(option.get("human_input_required", False)),
                        "user_facing_acknowledgement": _text(
                            model_proposal.get("user_facing_acknowledgement")
                        ),
                    }
        proposed_operation = _text(interpretation.get("proposed_operation"))
        operation_payload, operation_payload_ready, required_payload_fields = _operation_payload_proposal(
            text, proposed_operation
        )
        operation_spec = guided_teaching_operation_spec(proposed_operation)
        result = {
            "schema": GUIDED_TEACHING_CONVERSATION_MODE_SCHEMA,
            "ok": bool(interpretation.get("resolved", False)),
            "reason": _text(interpretation.get("reason")),
            "session_id": _text(projection.get("session_id")) or session,
            "source_projection_hash": _text(projection.get("projection_hash")),
            "source_session_revision": int(projection.get("session_revision", 0) or 0),
            "source_stage": _text(projection.get("stage")),
            "source_classroom_state": _text(projection.get("classroom_state")),
            "proposed_operation": proposed_operation,
            "proposal_source": _text(interpretation.get("proposal_source")),
            "human_input_required": bool(interpretation.get("human_input_required", False)),
            "option_reason_code": _text(interpretation.get("option_reason_code")),
            "operation_payload_proposal": operation_payload,
            "operation_payload_ready": bool(operation_payload_ready),
            "operation_payload_required_fields": list(required_payload_fields),
            "conversation_direct_dispatch": bool(
                operation_spec is not None and operation_spec.conversation_direct_dispatch and operation_payload_ready
            ),
            "actuation_context_required": bool(
                operation_spec is not None and operation_spec.actuation_context_required
            ),
            "matched_operations": list(interpretation.get("matched_operations", []) or []),
            "model_assisted_proposal": model_proposal,
            "user_facing_acknowledgement": _text(
                interpretation.get("user_facing_acknowledgement")
            ),
            "current_options": [
                {
                    "operation": _text(item.get("operation")),
                    "reason_code": _text(item.get("reason_code")),
                    "human_input_required": bool(item.get("human_input_required", False)),
                }
                for item in options
            ],
            "recent_context_count": len(recent_context),
            "recent_context_session_id": effective_session,
            "required_human_input": dict(projection.get("required_human_input", {}))
            if isinstance(projection.get("required_human_input"), Mapping)
            else {},
            "operation_dispatch_performed": False,
            "operation_invoked": False,
            "automatic_followup": False,
        }
        model_call_outcome = _model_call_outcome(
            model_proposal,
            model_service_available=self._model_intent_proposal is not None,
        )
        model_call_diag = {
            "current_user_sha256": sha256(text.encode("utf-8")).hexdigest(),
            "source_projection_hash": _text(projection.get("projection_hash")),
            "source_stage": _text(projection.get("stage")),
            "advice": _model_advice_diagnostics(model_proposal, options),
            "outcome": model_call_outcome,
            "attempted": bool(model_proposal.get("model_call_attempted", False)),
            "issued": bool(model_proposal.get("model_call_issued", False)),
            "completed": bool(model_proposal.get("model_call_completed", False)),
            "timed_out": bool(model_proposal.get("model_call_timed_out", False)),
            "cancelled": bool(model_proposal.get("model_call_cancelled", False)),
            "elapsed_ms": int(model_proposal.get("model_call_elapsed_ms", 0) or 0),
            "provider_elapsed_ms": int(model_proposal.get("model_provider_elapsed_ms", 0) or 0),
            "provider_id": _text(model_proposal.get("model_provider_id")),
            "model_id": _text(model_proposal.get("model_id")),
            "request_id": _text(model_proposal.get("model_request_id")),
            "result_ref": _text(model_proposal.get("model_result_ref")),
            "terminal_status": _text(model_proposal.get("model_terminal_status")),
            "error_code": _text(model_proposal.get("model_error_code")),
            # MT2's invalid-option detail may contain the rejected free-text
            # summary. Status keeps its hash above, not the candidate text.
            "detail": "" if model_proposal.get("reason") == "MT2_MODEL_OPERATION_NOT_CURRENT_GTP1_OPTION"
            else _bounded_text(model_proposal.get("detail"), 1000),
        }
        result["model_invocation_outcome"] = model_call_outcome
        result["user_failure_category"] = _user_failure_category(result)
        result["assistant_message"] = _assistant_message(result, admitted=False)
        result["proposal_hash"] = _semantic_hash(result)
        with self._last_model_call_lock:
            self._last_model_call = deepcopy(model_call_diag)
        result.update(self.status())
        result["model_assisted_proposal_attempted"] = bool(model_proposal)
        result["model_invocation_performed"] = bool(
            model_proposal.get("model_call_attempted", False)
        )
        result["model_invocation_issued"] = bool(
            model_proposal.get("model_call_issued", False)
        )
        result["model_invocation_completed"] = bool(
            model_proposal.get("model_call_completed", False)
        )
        result["model_invocation_elapsed_ms"] = int(
            model_proposal.get("model_call_elapsed_ms", 0) or 0
        )
        result["model_provider_elapsed_ms"] = int(
            model_proposal.get("model_provider_elapsed_ms", 0) or 0
        )
        result["model_provider_id"] = _text(model_proposal.get("model_provider_id"))
        result["model_id"] = _text(model_proposal.get("model_id"))
        result["model_request_id"] = _text(model_proposal.get("model_request_id"))
        result["model_result_ref"] = _text(model_proposal.get("model_result_ref"))
        result["model_terminal_status"] = _text(model_proposal.get("model_terminal_status"))
        result["model_error_code"] = _text(model_proposal.get("model_error_code"))
        result["model_invocation_timed_out"] = bool(
            model_proposal.get("model_call_timed_out", False)
        )
        result["model_invocation_cancelled"] = bool(
            model_proposal.get("model_call_cancelled", False)
        )
        result["model_invocation_outcome"] = model_call_outcome
        return result

    def _submitted_turn_record_count(self) -> int:
        with self._submitted_turns_lock:
            return len(self._submitted_turns)

    def _latest_submitted_turn_summary(self) -> dict[str, Any]:
        """Diagnostics-only summary of the newest admitted Conversation turn.

        Raw user text remains excluded.  This summary exists so live product
        acceptance can correlate one ordinary Conversation turn with its exact
        GTP2/GTP5 facts without teaching the examiner any mutation path.
        """

        with self._submitted_turns_lock:
            if not self._submitted_turns:
                return {}
            _turn_id, raw = next(reversed(self._submitted_turns.items()))
            record = deepcopy(raw)
        allowed = (
            "turn_id",
            "admitted",
            "admission_id",
            "admission_content_hash",
            "admitted_operation",
            "session_id",
            "source_projection_hash",
            "source_session_revision",
            "proposal_hash",
            "user_text_hash",
            "operation_payload_ready",
            "operation_payload_required_fields",
            "conversation_direct_dispatch",
            "actuation_context_required",
            "raw_user_text_persisted",
            "private_chain_of_thought_persisted",
        )
        return {key: deepcopy(record.get(key)) for key in allowed if key in record}

    def turn_snapshot(self, *, turn_id: str) -> dict[str, Any]:
        turn = _text(turn_id)
        if not turn or len(turn) > 1024 or any(ord(ch) < 32 for ch in turn):
            raise ValueError("GTP3_TURN_ID_INVALID")
        with self._submitted_turns_lock:
            record = self._submitted_turns.get(turn)
            if record is None:
                return {
                    "schema": GUIDED_TEACHING_CONVERSATION_MODE_SCHEMA,
                    "found": False,
                    "turn_id": turn,
                    "process_local": True,
                    "operation_dispatch_performed": False,
                }
            self._submitted_turns.move_to_end(turn)
            stored = deepcopy(record)
        return {"found": True, **stored, "process_local": True, "operation_dispatch_performed": False}

    def submit_turn(
        self,
        *,
        turn_id: str,
        user_text: str,
        session_id: str = "",
        context_refs: Sequence[Any] | None = None,
    ) -> dict[str, Any]:
        turn = _text(turn_id)
        if not turn or len(turn) > 1024 or any(ord(ch) < 32 for ch in turn):
            raise ValueError("GTP3_TURN_ID_INVALID")
        refs = _normalize_refs(context_refs)
        # Keep only a one-way hash of the normalized public user utterance in
        # the process-local submitted-turn record.  The raw conversational
        # text remains owned by the Conversation surface and is not persisted
        # into Guided Teaching provenance.
        text = _text(user_text)
        preview = self.preview(user_text=text, session_id=session_id)
        if not bool(preview.get("ok", False)):
            return {
                **preview,
                "turn_id": turn,
                "admitted": False,
                "admission": {},
                "operation_dispatch_performed": False,
                "requires_explicit_operation_submission": True,
            }

        operation = _text(preview.get("proposed_operation"))
        projection_hash = _text(preview.get("source_projection_hash"))
        session = _text(preview.get("session_id"))
        revision = int(preview.get("source_session_revision", 0) or 0)
        intent_ref = f"resident.conversation.teaching_turn:{turn}"
        try:
            admission = self._turns.admit(
                turn_id=turn,
                requested_operation=operation,
                expected_projection_hash=projection_hash,
                session_id=session,
                expected_session_revision=(revision if session else None),
                user_intent_ref=intent_ref,
                context_refs=refs,
            )
        except GuidedTeachingTurnAdmissionError as exc:
            return {
                **preview,
                "ok": False,
                "reason": str(exc),
                "turn_id": turn,
                "admitted": False,
                "admission": {},
                "assistant_message": "我理解了你的意思，但教学状态刚刚发生了变化，所以这一步没有开始处理。请按当前状态再说一次。",
                "user_failure_category": "ADMISSION",
                "operation_dispatch_performed": False,
                "requires_explicit_operation_submission": True,
            }

        result = {
            **preview,
            "ok": True,
            "reason": "GTP3_TEACHING_TURN_ADMITTED",
            "turn_id": turn,
            "admitted": True,
            "admission": admission,
            "admission_id": _text(admission.get("admission_id")),
            "admitted_operation": _text(admission.get("admitted_operation")),
            "operation_dispatch_performed": False,
            "operation_invoked": False,
            "requires_explicit_operation_submission": True,
            "automatic_followup": False,
        }
        result["assistant_message"] = _assistant_message(result, admitted=True)
        record = {
            "schema": GUIDED_TEACHING_CONVERSATION_MODE_SCHEMA,
            "turn_id": turn,
            "admitted": True,
            "admission_id": _text(admission.get("admission_id")),
            "admission_content_hash": _text(admission.get("admission_content_hash")),
            "admitted_operation": _text(admission.get("admitted_operation")),
            "session_id": _text(admission.get("session_id")),
            "source_projection_hash": _text(admission.get("source_projection_hash")),
            "source_session_revision": int(admission.get("source_session_revision", 0) or 0),
            "proposal_hash": _text(preview.get("proposal_hash")),
            "user_text_hash": "sha256:" + sha256(text.encode("utf-8")).hexdigest(),
            "operation_payload_proposal": deepcopy(dict(preview.get("operation_payload_proposal") or {})),
            "operation_payload_ready": bool(preview.get("operation_payload_ready", False)),
            "operation_payload_required_fields": list(preview.get("operation_payload_required_fields", []) or []),
            "conversation_direct_dispatch": bool(preview.get("conversation_direct_dispatch", False)),
            "actuation_context_required": bool(preview.get("actuation_context_required", False)),
            "raw_user_text_persisted": False,
            "private_chain_of_thought_persisted": False,
        }
        with self._submitted_turns_lock:
            prior = self._submitted_turns.get(turn)
            if prior is not None and prior != record:
                raise ValueError("GTP3_TURN_RECORD_CONFLICT")
            self._submitted_turns[turn] = deepcopy(record)
            self._submitted_turns.move_to_end(turn)
            while len(self._submitted_turns) > self._max_submitted_turns:
                self._submitted_turns.popitem(last=False)
        if session:
            self._append_recent_context(
                {
                    "event_id": f"user:{turn}",
                    "kind": "user_intent",
                    "turn_id": turn,
                    "session_id": session,
                    "source_session_revision": revision,
                    "user_text": _bounded_text(text),
                    "admitted_operation": _text(admission.get("admitted_operation")),
                    "proposal_source": _text(preview.get("proposal_source")),
                }
            )
        return result


__all__ = [
    "GUIDED_TEACHING_CONVERSATION_MODE_SCHEMA",
    "GUIDED_TEACHING_CONVERSATION_MODE_CONTRACT",
    "GTP3_INTENT_UNRESOLVED",
    "GTP3_INTENT_AMBIGUOUS",
    "GTP3_INTENT_NOT_CURRENTLY_ADMISSIBLE",
    "GTP3_NEGATED_OR_CANCELLED",
    "GuidedTeachingConversationModeService",
]
