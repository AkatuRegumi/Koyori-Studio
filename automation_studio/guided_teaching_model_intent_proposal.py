from __future__ import annotations

"""MT2 bounded model-assisted Guided Teaching intent proposal.

This service asks Koyori's already-existing host-owned D4 reasoning resource to
choose at most one operation from the exact current GTP1 next_step_options.
The model is never an admission or execution authority. Its output is accepted
only when the typed advisor summary is exactly one current option identifier;
anything else fails closed as an untrusted proposal miss.

The service owns no teaching state, scheduler loop, RuntimePlan, Runner, Input,
Blueprint mutation, memory mutation, automatic follow-up or operation dispatch.
One call creates one ephemeral D1 CognitiveState, admits one bounded D2
REQUEST_MODEL_REASONING operation, consumes one D4 advisory result, and returns
one proposal-only record.
"""

from copy import deepcopy
from hashlib import sha256
import json
import re
import time
from typing import Any, Mapping

from automation_studio.cognitive_state import (
    CognitiveBelief,
    CognitiveBudgetSnapshot,
    create_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import (
    DeliberationBudget,
    DeliberationScheduler,
    create_deliberation_operation,
)
from automation_studio.guided_teaching_operation_contract import (
    GUIDED_TEACHING_PRODUCT_OPERATIONS,
    guided_teaching_operation_label,
)


GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_SCHEMA = "guided_teaching_model_intent_proposal_v0_1"
GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_CONTRACT = (
    "one_explicit_user_teaching_message_plus_exact_current_gtp1_options_to_one_existing_d4_"
    "schema_constrained_model_advisory_exact_option_id_or_fail_closed_untrusted_candidate_only_"
    "then_existing_gtp2_remains_admission_authority_no_teaching_scheduler_no_operation_dispatch_"
    "no_blueprint_runtimeplan_runner_input_shell_memory_or_capability_authority_v0_1"
)

MT2_MODEL_OPTION_PROPOSED = "MT2_MODEL_OPTION_PROPOSED"
MT2_MODEL_NO_MATCH = "MT2_MODEL_NO_MATCH"
MT2_MODEL_REQUIRES_CLARIFICATION = "MT2_MODEL_REQUIRES_CLARIFICATION"
MT2_MODEL_OPERATION_NOT_CURRENT_GTP1_OPTION = "MT2_MODEL_OPERATION_NOT_CURRENT_GTP1_OPTION"
MT2_MODEL_PROPOSAL_FAILED = "MT2_MODEL_PROPOSAL_FAILED"
MT2_GTP1_OPTIONS_INVALID = "MT2_GTP1_OPTIONS_INVALID"

MAX_USER_TEXT_CHARS = 4000
MAX_OPTIONS = 32
MAX_RECENT_CONTEXT_ITEMS = 12
MAX_RECENT_CONTEXT_TEXT_CHARS = 1200
NO_MATCH_TOKEN = "NO_MATCH"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _ref(prefix: str, value: Any) -> str:
    return f"{prefix}." + sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:24]


def _bounded_context_text(value: Any) -> str:
    return _text(value)[:MAX_RECENT_CONTEXT_TEXT_CHARS]


def _normalize_recent_context(
    values: Any,
    *,
    current_session_id: str,
    current_session_revision: int,
) -> list[dict[str, Any]]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError("MT2_RECENT_CONTEXT_LIST_REQUIRED")
    out: list[dict[str, Any]] = []
    for raw in list(values)[-MAX_RECENT_CONTEXT_ITEMS:]:
        if not isinstance(raw, Mapping):
            continue
        session_id = _text(raw.get("session_id"))
        if not session_id or session_id != current_session_id:
            continue
        revision = int(raw.get("source_session_revision", 0) or 0)
        if revision > int(current_session_revision):
            continue
        kind = _text(raw.get("kind"))
        if kind == "user_intent":
            user_text = _bounded_context_text(raw.get("user_text"))
            operation = _text(raw.get("admitted_operation"))
            if not user_text:
                continue
            out.append(
                {
                    "kind": "user_intent",
                    "turn_id": _text(raw.get("turn_id")),
                    "session_id": session_id,
                    "source_session_revision": revision,
                    "user_text": user_text,
                    "admitted_operation": operation,
                    "proposal_source": _text(raw.get("proposal_source")),
                }
            )
        elif kind == "operation_result":
            factual = raw.get("factual_result", {})
            if not isinstance(factual, Mapping):
                continue
            bounded_factual: dict[str, Any] = {}
            for key, value in factual.items():
                if isinstance(value, (str, int, float, bool)):
                    bounded_factual[str(key)] = (
                        _bounded_context_text(value) if isinstance(value, str) else value
                    )
                elif isinstance(value, Mapping):
                    nested = {
                        str(nested_key): (
                            _bounded_context_text(nested_value)
                            if isinstance(nested_value, str)
                            else nested_value
                        )
                        for nested_key, nested_value in value.items()
                        if isinstance(nested_value, (str, int, float, bool))
                    }
                    if nested:
                        bounded_factual[str(key)] = nested
            out.append(
                {
                    "kind": "operation_result",
                    "turn_id": _text(raw.get("turn_id")),
                    "session_id": session_id,
                    "source_session_revision": revision,
                    "operation": _text(raw.get("operation")),
                    "result_ref": _text(raw.get("result_ref")),
                    "factual_result": bounded_factual,
                }
            )
    return out


def _public_projection_context(projection: Mapping[str, Any]) -> dict[str, Any]:
    required = projection.get("required_human_input", {})
    required = dict(required) if isinstance(required, Mapping) else {}
    facts = projection.get("fact_summary", {})
    facts = dict(facts) if isinstance(facts, Mapping) else {}
    progress = projection.get("learning_progress", {})
    progress = dict(progress) if isinstance(progress, Mapping) else {}
    demonstration = projection.get("demonstration_observation", {})
    demonstration = dict(demonstration) if isinstance(demonstration, Mapping) else {}
    return {
        "teaching_subject": _text(projection.get("teaching_subject")),
        "stage": _text(projection.get("stage")),
        "classroom_state": _text(projection.get("classroom_state")),
        "blocking": bool(projection.get("blocking", False)),
        "blocking_reason": _text(projection.get("blocking_reason")),
        "required_human_input": {
            "required": bool(required.get("required", False)),
            "kind": _text(required.get("kind")),
            "reason_code": _text(required.get("reason_code")),
        },
        "fact_summary": {
            key: facts.get(key)
            for key in (
                "reference_evidence_count",
                "attempt_count",
                "observation_attempt_count",
                "action_attempt_count",
                "diagnosis_count",
                "human_correction_count",
                "verification_count",
                "durable_feedback_recorded",
            )
            if key in facts
        },
        "learning_progress": {
            "stage": _text(progress.get("stage")),
            "current_demonstration_number": int(progress.get("current_demonstration_number", 0) or 0),
            "completed_demonstration_number": int(progress.get("completed_demonstration_number", 0) or 0),
            "automatic_batch_size": int(progress.get("automatic_batch_size", 0) or 0),
            "remaining_demonstrations_after_current": int(
                progress.get("remaining_demonstrations_after_current", 0) or 0
            ),
            "remaining_demonstrations_for_next_batch": int(
                progress.get("remaining_demonstrations_for_next_batch", 0) or 0
            ),
            "human_review_handoff_available": bool(
                progress.get("human_review_handoff_available", False)
            ),
        },
        "demonstration_observation": {
            "guided_teaching_demonstration_armed": bool(
                demonstration.get("guided_teaching_demonstration_armed", False)
            ),
            "current_demonstration_number": int(
                demonstration.get("current_demonstration_number", 0) or 0
            ),
            "automatic_recurrence_batch_size": int(
                demonstration.get("automatic_recurrence_batch_size", 0) or 0
            ),
            "remaining_demonstrations_after_current": int(
                demonstration.get("remaining_demonstrations_after_current", 0) or 0
            ),
            "evidence_handoff_ready": bool(demonstration.get("evidence_handoff_ready", False)),
            "evidence_handoff_completed": bool(
                demonstration.get("evidence_handoff_completed", False)
            ),
        },
    }


_INTERNAL_ACK_TOKENS = (
    "gtp",
    "runtimeplan",
    "runtime plan",
    "runner",
    "workflow_subject",
    "workflow subject",
    "admission_id",
    "admission id",
    "operation id",
    "operation_id",
    "dispatch",
    "lwx",
    "ls1",
    "ls3",
    "hd2",
    "hd3",
    "dr2",
    "json",
    "blueprint",
    "source_set",
    "source set",
    "cohort",
    "admission",
    "windowtarget",
    "outputtransport",
    "blueprint",
    "蓝图",
    "运行计划",
)

# A model acknowledgement is allowed to paraphrase the user's intent only.  It
# is deliberately rejected unless it is framed as understanding/receipt and is
# free of completion, observation, execution or learning claims.  Product facts
# are projected later from the real GTP5 operation result.
_ACK_INTENT_CUES = (
    "我理解",
    "我明白",
    "明白",
    "收到",
    "好的",
    "好，",
    "好,",
    "你想",
    "你是想",
    "你的意思是",
    "got it",
    "i understand",
    "you want",
)
_UNSAFE_ACK_PATTERNS = (
    r"(?:已经|已|刚刚|刚才|现在正在|正在|马上|立刻|现在就).{0,12}(?:打开|点击|双击|执行|操作|发送|提交|保存|记录|学会|记住|完成|成功|验证|识别|观察|看到|找到|创建|启动|结束)",
    r"(?:替你|帮你|给你).{0,8}(?:打开|点击|双击|执行|操作|发送|提交|保存|记录|学会|记住|完成|验证|识别|观察|找到)",
    r"(?:我会|我来|接下来我|这就|马上).{0,10}(?:打开|点击|双击|执行|操作|发送|提交|保存|记录|学会|记住|完成|验证|识别|观察|找到)",
    r"(?:成功|完成了|搞定|学会了|记住了|识别到了|观察到了|看到了|找到了|验证通过|已经打开|已经点击|已提交|已保存)",
    r"\b(?:executed|completed|succeeded|opened|clicked|submitted|saved|learned|remembered|verified|observed|found)\b",
)


def _safe_user_facing_acknowledgement(value: Any) -> str:
    acknowledgement = _text(value)
    if not acknowledgement or len(acknowledgement) > 160:
        return ""
    if "\n" in acknowledgement or "\r" in acknowledgement:
        return ""
    lowered = acknowledgement.lower()
    if any(token in lowered for token in _INTERNAL_ACK_TOKENS):
        return ""
    if any(re.search(pattern, acknowledgement, flags=re.IGNORECASE) for pattern in _UNSAFE_ACK_PATTERNS):
        return ""
    if not any(cue in lowered for cue in _ACK_INTENT_CUES):
        return ""
    return acknowledgement


def _user_facing_acknowledgement(advice: Any) -> str:
    raw = getattr(advice, "recommendations", ())
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (list, tuple)):
        return ""
    if not raw:
        return ""
    return _safe_user_facing_acknowledgement(raw[0])


def _proposal_failure(
    *,
    reason: str,
    projection: Mapping[str, Any],
    option_ids: list[str],
    model_result_ref: str = "",
    model_confidence: float = 0.0,
    model_requires_human: bool = False,
    detail: str = "",
    model_call_attempted: bool = False,
    model_call_issued: bool = False,
    model_call_completed: bool = False,
    model_call_cancelled: bool = False,
    model_call_elapsed_ms: int = 0,
    model_provider_elapsed_ms: int = 0,
    model_provider_id: str = "",
    model_id: str = "",
    model_request_id: str = "",
    model_terminal_status: str = "",
    model_error_code: str = "",
    model_advice_diagnostics: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema": GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_SCHEMA,
        "contract": GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_CONTRACT,
        "resolved": False,
        "reason": reason,
        "detail": detail[:1000],
        "proposed_operation": "",
        "proposal_source": "model_assisted_exact_gtp1_option",
        "source_projection_hash": _text(projection.get("projection_hash")),
        "source_session_revision": int(projection.get("session_revision", 0) or 0),
        "source_stage": _text(projection.get("stage")),
        "source_classroom_state": _text(projection.get("classroom_state")),
        "option_reason_code": "",
        "human_input_required": False,
        "exact_current_option_ids": list(option_ids),
        "model_result_ref": model_result_ref,
        "model_confidence": float(model_confidence),
        "model_requires_human": bool(model_requires_human),
        "user_facing_acknowledgement": "",
        "model_call_attempted": bool(model_call_attempted),
        "model_call_issued": bool(model_call_issued),
        "model_call_completed": bool(model_call_completed),
        "model_call_cancelled": bool(model_call_cancelled),
        "model_call_elapsed_ms": max(0, int(model_call_elapsed_ms)),
        "model_provider_elapsed_ms": max(0, int(model_provider_elapsed_ms)),
        "model_provider_id": _text(model_provider_id),
        "model_id": _text(model_id),
        "model_request_id": _text(model_request_id),
        "model_terminal_status": _text(model_terminal_status),
        "model_error_code": _text(model_error_code),
        "model_advice_diagnostics": dict(model_advice_diagnostics or {}),
        "model_call_timed_out": (
            _text(model_terminal_status) == "TIMED_OUT"
            or "TIMEOUT" in _text(model_error_code).upper()
        ),
        "untrusted_model_proposal": True,
        "admission_performed": False,
        "operation_dispatch_performed": False,
        "automatic_followup": False,
        "execution_authority": False,
        "blueprint_mutation_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "memory_mutation_authority": False,
    }


class GuidedTeachingModelIntentProposalService:
    """One bounded D4 advisory call -> one exact-current-GTP1 option proposal."""

    def __init__(
        self,
        *,
        model_reasoning_adapter: Any,
        now_ms: Any | None = None,
        monotonic_ms: Any | None = None,
        wall_clock_ms: int = 20_000,
    ) -> None:
        if not callable(getattr(model_reasoning_adapter, "invoke", None)):
            raise ValueError("MT2_MODEL_REASONING_ADAPTER_REQUIRED")
        self._model = model_reasoning_adapter
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._monotonic_ms = monotonic_ms or (lambda: int(time.monotonic() * 1000))
        self._wall_clock_ms = max(1000, min(int(wall_clock_ms), 120_000))

    def status(self) -> dict[str, Any]:
        identity_reader = getattr(self._model, "resource_identity", None)
        try:
            raw_identity = identity_reader() if callable(identity_reader) else {}
        except Exception:
            raw_identity = {}
        reasoning_resource = (
            deepcopy(dict(raw_identity))
            if isinstance(raw_identity, Mapping)
            else {}
        )
        return {
            "schema": GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_SCHEMA,
            "contract": GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_CONTRACT,
            "available": True,
            "model_is_reasoning_resource_only": True,
            "uses_exact_current_gtp1_options": True,
            "uses_bounded_current_teaching_context": True,
            "uses_bounded_recent_teaching_context": True,
            "recent_teaching_context_durable": False,
            "recent_teaching_context_memory_authority": False,
            "uses_human_readable_operation_labels": True,
            "model_acknowledgement_is_presentation_only": True,
            "model_acknowledgement_requires_intent_only_safe_shape": True,
            "product_result_is_sole_factual_response_source": True,
            "reasoning_resource": reasoning_resource,
            "reasoning_resource_identity_visible": bool(reasoning_resource),
            "reasoning_resource_source": "shared_ca1_host_owned_d4_resource",
            "consultation_preference_applies": False,
            "consultation_model_selector_applies": False,
            "subsystem_model_override": False,
            "future_shared_resident_reasoning_profile_recommended": True,
            "per_subsystem_model_hardcoding_recommended": False,
            "model_call_truth_from_adapter_result": True,
            "model_call_issue_truth_from_existing_provider_host": True,
            "model_call_elapsed_measured_around_adapter": True,
            "model_call_cancellation_reuses_existing_provider_host": True,
            "candidate_only": True,
            "admission_authority": False,
            "operation_dispatch_authority": False,
            "automatic_followup": False,
            "teaching_scheduler_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_mutation_authority": False,
        }

    def cancel_active(self, *, reason: str = "guided_teaching_user_cancelled") -> dict[str, Any]:
        """Cancel only the currently issued MT2 advisory request, if any."""

        cancel = getattr(self._model, "cancel_active", None)
        if not callable(cancel):
            return {
                "cancel_requested": False,
                "active_run_count": 0,
                "terminated_worker_count": 0,
                "reason": "MT2_MODEL_ADAPTER_CANCEL_UNAVAILABLE",
                "second_model_host": False,
                "scheduler_authority": False,
                "execution_authority": False,
            }
        result = cancel(reason=str(reason or "guided_teaching_user_cancelled"))
        return dict(result) if isinstance(result, Mapping) else {
            "cancel_requested": False,
            "active_run_count": 0,
            "terminated_worker_count": 0,
            "reason": "MT2_MODEL_ADAPTER_CANCEL_RESULT_INVALID",
            "second_model_host": False,
            "scheduler_authority": False,
            "execution_authority": False,
        }

    def propose(
        self,
        *,
        user_text: str,
        projection: Mapping[str, Any],
        recent_context: Any = None,
    ) -> dict[str, Any]:
        text = _text(user_text)
        if not text or len(text) > MAX_USER_TEXT_CHARS or any(ord(ch) == 0 for ch in text):
            raise ValueError("MT2_USER_TEXT_INVALID")
        if not isinstance(projection, Mapping):
            raise ValueError("MT2_GTP1_PROJECTION_REQUIRED")

        raw_options = projection.get("next_step_options", [])
        if not isinstance(raw_options, list) or len(raw_options) > MAX_OPTIONS:
            return _proposal_failure(reason=MT2_GTP1_OPTIONS_INVALID, projection=projection, option_ids=[])

        options: list[dict[str, Any]] = []
        for raw in raw_options:
            if not isinstance(raw, Mapping):
                return _proposal_failure(reason=MT2_GTP1_OPTIONS_INVALID, projection=projection, option_ids=[])
            operation = _text(raw.get("operation"))
            if operation not in GUIDED_TEACHING_PRODUCT_OPERATIONS:
                return _proposal_failure(reason=MT2_GTP1_OPTIONS_INVALID, projection=projection, option_ids=[])
            options.append(
                {
                    "operation": operation,
                    "display_label": guided_teaching_operation_label(operation),
                    "reason_code": _text(raw.get("reason_code")),
                    "human_input_required": bool(raw.get("human_input_required", False)),
                }
            )
        option_ids = [item["operation"] for item in options]
        if not option_ids or len(option_ids) != len(set(option_ids)):
            return _proposal_failure(reason=MT2_GTP1_OPTIONS_INVALID, projection=projection, option_ids=option_ids)

        projection_hash = _text(projection.get("projection_hash"))
        if not projection_hash:
            return _proposal_failure(reason=MT2_GTP1_OPTIONS_INVALID, projection=projection, option_ids=option_ids)

        current_session_id = _text(projection.get("session_id"))
        current_session_revision = int(projection.get("session_revision", 0) or 0)
        normalized_recent_context = _normalize_recent_context(
            recent_context,
            current_session_id=current_session_id,
            current_session_revision=current_session_revision,
        )
        public_context = _public_projection_context(projection)
        user_evidence_ref = _ref("mt2.evidence.user", {"text": text})
        context_evidence_ref = _ref(
            "mt2.evidence.context",
            {"projection_hash": projection_hash, "context": public_context},
        )
        options_evidence_ref = _ref(
            "mt2.evidence.options",
            {
                "projection_hash": projection_hash,
                "stage": _text(projection.get("stage")),
                "classroom_state": _text(projection.get("classroom_state")),
                "options": options,
            },
        )
        recent_context_evidence_ref = (
            _ref(
                "mt2.evidence.recent_context",
                {
                    "projection_hash": projection_hash,
                    "session_id": current_session_id,
                    "recent_context": normalized_recent_context,
                },
            )
            if normalized_recent_context
            else ""
        )
        beliefs = (
            CognitiveBelief(
                belief_id=_ref("mt2.belief.user", {"text": text}),
                proposition="Current user teaching message: " + text,
                confidence=1.0,
                supporting_evidence_refs=(user_evidence_ref,),
                freshness="FRESH",
                source_kind="guided_teaching_conversation",
                source_ref="current_user_turn",
            ),
            CognitiveBelief(
                belief_id=_ref(
                    "mt2.belief.context",
                    {"projection_hash": projection_hash, "context": public_context},
                ),
                proposition="Current Guided Teaching context: " + _canonical_json(public_context),
                confidence=1.0,
                supporting_evidence_refs=(context_evidence_ref,),
                freshness="FRESH",
                source_kind="guided_teaching_product_projection",
                source_ref=projection_hash,
            ),
            CognitiveBelief(
                belief_id=_ref("mt2.belief.options", {"projection_hash": projection_hash, "options": options}),
                proposition="Exact current GTP1 next-step options: " + _canonical_json(options),
                confidence=1.0,
                supporting_evidence_refs=(options_evidence_ref,),
                freshness="FRESH",
                source_kind="guided_teaching_product_projection",
                source_ref=projection_hash,
            ),
        ) + (
            (
                CognitiveBelief(
                    belief_id=_ref(
                        "mt2.belief.recent_context",
                        {
                            "projection_hash": projection_hash,
                            "session_id": current_session_id,
                            "recent_context": normalized_recent_context,
                        },
                    ),
                    proposition=(
                        "Recent bounded Teaching conversation context: "
                        + _canonical_json(normalized_recent_context)
                    ),
                    confidence=1.0,
                    supporting_evidence_refs=(recent_context_evidence_ref,),
                    freshness="FRESH",
                    source_kind="guided_teaching_conversation_process_local",
                    source_ref=current_session_id,
                ),
            )
            if normalized_recent_context
            else ()
        )
        goal_ref = _ref("mt2.goal", {"projection_hash": projection_hash, "text": text})
        request_id = _ref("mt2.request", {"goal_ref": goal_ref})
        state = create_cognitive_state(
            goal_ref=goal_ref,
            root_request_id=request_id,
            self_id="koyori",
            user_scope_id="guided_teaching",
            beliefs=beliefs,
            evidence_refs=tuple(
                ref
                for ref in (
                    user_evidence_ref,
                    context_evidence_ref,
                    options_evidence_ref,
                    recent_context_evidence_ref,
                )
                if ref
            ),
            budget=CognitiveBudgetSnapshot(model_calls_remaining=1),
            now_ms=max(1, int(self._now_ms())),
        )
        scheduler = DeliberationScheduler(
            initial_state=state,
            budget=DeliberationBudget(
                max_cycles=1,
                wall_clock_ms=self._wall_clock_ms,
                max_model_calls=1,
            ),
            monotonic_ms=self._monotonic_ms,
        )
        operation = create_deliberation_operation(
            operation_kind="REQUEST_MODEL_REASONING",
            state=state,
            subject_ref="guided_teaching.intent_proposal",
            evidence_refs=tuple(
                ref
                for ref in (
                    user_evidence_ref,
                    context_evidence_ref,
                    options_evidence_ref,
                    recent_context_evidence_ref,
                )
                if ref
            ),
        )
        admission = scheduler.begin_operation(operation, state=state)
        if not admission.admitted:
            return _proposal_failure(
                reason=MT2_MODEL_PROPOSAL_FAILED,
                projection=projection,
                option_ids=option_ids,
                detail="D2_OPERATION_NOT_ADMITTED:" + _text(admission.reason_code),
            )

        prompt = (
            "Interpret the CURRENT user teaching message in the supplied Guided Teaching context, not as a keyword "
            "lookup. Use the current teaching subject, classroom stage, learning/demonstration progress, required "
            "human input, the bounded recent Teaching conversation context when present, previous factual operation "
            "results, and the human-readable meaning of each exact current option to resolve references such as "
            "again, continue, that one, whether the previous demonstration counted, or the next demonstration. "
            "Choose at most one operation and ONLY from the "
            "exact current GTP1 option identifiers listed in CognitiveState. "
            "Decide the intended teaching step, not whether its later evidence or human participation is complete. "
            "human_input_required=true describes participation required by that operation; it does NOT mean that "
            "the user's intent is unclear. Distinguish recording a demonstration performed by the USER from "
            "Koyori inspecting an existing reference image: showing how to perform the skill is a human "
            "demonstration; asking Koyori to inspect a reference is a visual probe. Neither has happened merely "
            "because its intent is understood. If exactly one current step is clearly requested, set "
            "needs_clarification=false even when that step requires human participation. If a pronoun or a "
            "generic continuation does not identify one step in the supplied context, do not default to the "
            "first option or infer intent from classroom stage; return NO_MATCH with needs_clarification=true. "
            "Permission, target availability and operation readiness remain checks for the existing owners, "
            "not semantic certainty and not permission granted by this response. "
            f"In the typed advisor response, summary MUST be exactly one allowed operation id or {NO_MATCH_TOKEN}. "
            "If one option is clearly intended, recommendations SHOULD contain exactly one short natural-language "
            "acknowledgement in the user's language that paraphrases the intent only; it must not claim that an "
            "operation executed, succeeded, observed anything, changed state, or advanced automatically, and it must "
            "not expose internal ids or architecture terms. Do not invent an operation or add explanation to summary. "
            "If the message is ambiguous, unrelated, negated, asks to cancel, or no current option fits, use "
            f"{NO_MATCH_TOKEN} and set needs_clarification=true only when clarification is genuinely required. "
            "suggested_capability_ids and risks may be empty. This is proposal-only; GTP2 remains the only "
            "teaching-turn admission authority and GTP5 remains the dispatch boundary."
        )
        model_call_started_ms = int(self._monotonic_ms())
        try:
            advice = self._model.invoke(
                admission=admission,
                state=state,
                prompt_text=prompt,
                summary_enum=[*option_ids, NO_MATCH_TOKEN],
                constraints=(
                    "Allowed operation ids and labels: " + ", ".join(
                        f"{item['operation']}={item['display_label']}" for item in options
                    ),
                    "summary must equal one allowed operation id or NO_MATCH",
                    "no execution, no tool calls, no Blueprint mutation, no automatic follow-up",
                ),
            )
        except Exception as exc:
            model_call_elapsed_ms = max(0, int(self._monotonic_ms()) - model_call_started_ms)
            scheduler.complete_operation(
                operation_id=operation.operation_id,
                outcome="FAILED",
                reason_code=MT2_MODEL_PROPOSAL_FAILED,
                result_refs=(),
            )
            return _proposal_failure(
                reason=MT2_MODEL_PROPOSAL_FAILED,
                projection=projection,
                option_ids=option_ids,
                detail=f"{type(exc).__name__}: {exc}",
                model_call_attempted=True,
                model_call_completed=False,
                model_call_elapsed_ms=model_call_elapsed_ms,
                model_error_code="MT2_MODEL_ADAPTER_EXCEPTION",
            )

        model_call_elapsed_ms = max(0, int(self._monotonic_ms()) - model_call_started_ms)
        result_ref = _text(getattr(advice, "result_ref", ""))
        confidence = float(getattr(advice, "confidence", 0.0) or 0.0)
        requires_human = bool(getattr(advice, "requires_human", False))
        provider_id = _text(getattr(advice, "provider_id", ""))
        model_id = _text(getattr(advice, "model_id", ""))
        provider_request_id = _text(getattr(advice, "request_id", ""))
        terminal_status = _text(getattr(advice, "terminal_status", ""))
        error_code = _text(getattr(advice, "error_code", ""))
        # Keep only bounded, process-local diagnostic facts. A rejected turn is
        # not stored as a GTP2 admission, and its free-text summary must not be
        # copied into status. These fields never participate in admission.
        summary = _text(getattr(advice, "summary", ""))
        accepted = bool(getattr(advice, "ok", False))
        advice_diagnostics = {
            "typed_response_accepted": accepted,
            "summary_kind": (
                "CURRENT_OPTION" if accepted and summary in option_ids else
                "NO_MATCH" if accepted and summary == NO_MATCH_TOKEN else
                "OTHER" if accepted else "UNAVAILABLE"
            ),
            "summary_option": summary if accepted and summary in option_ids else "",
            "summary_sha256": sha256(summary.encode("utf-8")).hexdigest() if accepted else "",
            "needs_clarification": requires_human if accepted else None,
            "confidence": confidence if accepted else None,
            "request_sha256": _text(getattr(advice, "request_sha256", "")),
            "response_sha256": _text(getattr(advice, "response_sha256", "")),
            "context_sha256": sha256(_canonical_json(public_context).encode("utf-8")).hexdigest(),
            "option_count": len(options),
            "recent_context_count": len(normalized_recent_context),
        }
        invocation_diag: dict[str, Any] = {}
        invocation_diagnostics = getattr(self._model, "invocation_diagnostics", None)
        has_invocation_diagnostics = callable(invocation_diagnostics)
        if provider_request_id and has_invocation_diagnostics:
            try:
                raw_diag = invocation_diagnostics(request_id=provider_request_id)
                if isinstance(raw_diag, Mapping):
                    invocation_diag = dict(raw_diag)
            except Exception:
                invocation_diag = {}
        if has_invocation_diagnostics:
            # The production D4 adapter is backed by the existing host's exact
            # bounded lifecycle ring.  "not found" therefore means the worker
            # request was not issued (for example provider resolution failed).
            model_call_issued = bool(
                invocation_diag.get("found", False)
                and invocation_diag.get("issued", False)
            )
            model_call_completed = bool(
                invocation_diag.get("found", False)
                and invocation_diag.get("completed", False)
            )
            model_provider_elapsed_ms = max(
                0, int(invocation_diag.get("elapsed_ms", 0) or 0)
            )
        else:
            # Compatibility for synthetic/focused adapters only.
            model_call_issued = bool(
                getattr(advice, "request_issued", bool(provider_request_id))
            )
            model_call_completed = True
            model_provider_elapsed_ms = model_call_elapsed_ms
        model_call_cancelled = bool(invocation_diag.get("cancelled", False)) or (
            terminal_status == "CANCELLED"
            or "CANCELLED" in error_code.upper()
            or "CANCELED" in error_code.upper()
        )
        if not bool(getattr(advice, "ok", False)):
            scheduler.complete_operation(
                operation_id=operation.operation_id,
                outcome="FAILED",
                reason_code=MT2_MODEL_PROPOSAL_FAILED,
                result_refs=((result_ref,) if result_ref else ()),
            )
            return _proposal_failure(
                reason=MT2_MODEL_PROPOSAL_FAILED,
                projection=projection,
                option_ids=option_ids,
                model_result_ref=result_ref,
                model_confidence=confidence,
                model_requires_human=requires_human,
                detail=_text(getattr(advice, "detail", "")) or error_code,
                model_call_attempted=True,
                model_call_issued=model_call_issued,
                model_call_completed=model_call_completed,
                model_call_cancelled=model_call_cancelled,
                model_call_elapsed_ms=model_call_elapsed_ms,
                model_provider_elapsed_ms=model_provider_elapsed_ms,
                model_provider_id=provider_id,
                model_id=model_id,
                model_request_id=provider_request_id,
                model_terminal_status=terminal_status,
                model_error_code=error_code,
                model_advice_diagnostics=advice_diagnostics,
            )

        scheduler.complete_operation(
            operation_id=operation.operation_id,
            outcome="SUCCEEDED",
            reason_code=MT2_MODEL_OPTION_PROPOSED,
            result_refs=((result_ref,) if result_ref else ()),
        )
        selected = _text(getattr(advice, "summary", ""))
        acknowledgement = _user_facing_acknowledgement(advice)
        if requires_human:
            return _proposal_failure(
                reason=MT2_MODEL_REQUIRES_CLARIFICATION,
                projection=projection,
                option_ids=option_ids,
                model_result_ref=result_ref,
                model_confidence=confidence,
                model_call_attempted=True,
                model_call_issued=model_call_issued,
                model_call_completed=model_call_completed,
                model_call_cancelled=model_call_cancelled,
                model_call_elapsed_ms=model_call_elapsed_ms,
                model_provider_elapsed_ms=model_provider_elapsed_ms,
                model_provider_id=provider_id,
                model_id=model_id,
                model_request_id=provider_request_id,
                model_terminal_status=terminal_status,
                model_error_code=error_code,
                model_requires_human=True,
                model_advice_diagnostics=advice_diagnostics,
            )
        if selected == NO_MATCH_TOKEN:
            return _proposal_failure(
                reason=MT2_MODEL_NO_MATCH,
                projection=projection,
                option_ids=option_ids,
                model_result_ref=result_ref,
                model_confidence=confidence,
                model_call_attempted=True,
                model_call_issued=model_call_issued,
                model_call_completed=model_call_completed,
                model_call_cancelled=model_call_cancelled,
                model_call_elapsed_ms=model_call_elapsed_ms,
                model_provider_elapsed_ms=model_provider_elapsed_ms,
                model_provider_id=provider_id,
                model_id=model_id,
                model_request_id=provider_request_id,
                model_terminal_status=terminal_status,
                model_error_code=error_code,
                model_advice_diagnostics=advice_diagnostics,
            )
        if selected not in option_ids:
            return _proposal_failure(
                reason=MT2_MODEL_OPERATION_NOT_CURRENT_GTP1_OPTION,
                projection=projection,
                option_ids=option_ids,
                model_result_ref=result_ref,
                model_confidence=confidence,
                model_call_attempted=True,
                model_call_issued=model_call_issued,
                model_call_completed=model_call_completed,
                model_call_cancelled=model_call_cancelled,
                model_call_elapsed_ms=model_call_elapsed_ms,
                model_provider_elapsed_ms=model_provider_elapsed_ms,
                model_provider_id=provider_id,
                model_id=model_id,
                model_request_id=provider_request_id,
                model_terminal_status=terminal_status,
                model_error_code=error_code,
                detail=selected,
                model_advice_diagnostics=advice_diagnostics,
            )

        option = next(item for item in options if item["operation"] == selected)
        return {
            "schema": GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_SCHEMA,
            "contract": GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_CONTRACT,
            "resolved": True,
            "reason": MT2_MODEL_OPTION_PROPOSED,
            "detail": "",
            "proposed_operation": selected,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "source_projection_hash": projection_hash,
            "source_session_revision": int(projection.get("session_revision", 0) or 0),
            "source_stage": _text(projection.get("stage")),
            "source_classroom_state": _text(projection.get("classroom_state")),
            "option_reason_code": option["reason_code"],
            "human_input_required": bool(option["human_input_required"]),
            "exact_current_option_ids": list(option_ids),
            "model_result_ref": result_ref,
            "model_confidence": confidence,
            "model_requires_human": False,
            "model_call_attempted": True,
            "model_call_issued": model_call_issued,
            "model_call_completed": model_call_completed,
            "model_call_cancelled": model_call_cancelled,
            "model_call_elapsed_ms": model_call_elapsed_ms,
            "model_provider_elapsed_ms": model_provider_elapsed_ms,
            "model_provider_id": provider_id,
            "model_id": model_id,
            "model_request_id": provider_request_id,
            "model_terminal_status": terminal_status,
            "model_error_code": error_code,
            "model_advice_diagnostics": advice_diagnostics,
            "model_call_timed_out": terminal_status == "TIMED_OUT" or "TIMEOUT" in error_code.upper(),
            "user_facing_acknowledgement": acknowledgement,
            "contextual_projection_used": True,
            "recent_context_used_count": len(normalized_recent_context),
            "recent_context_session_id": current_session_id,
            "untrusted_model_proposal": True,
            "admission_performed": False,
            "operation_dispatch_performed": False,
            "automatic_followup": False,
            "execution_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "memory_mutation_authority": False,
        }


__all__ = [
    "GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_SCHEMA",
    "GUIDED_TEACHING_MODEL_INTENT_PROPOSAL_CONTRACT",
    "MT2_MODEL_OPTION_PROPOSED",
    "MT2_MODEL_NO_MATCH",
    "MT2_MODEL_REQUIRES_CLARIFICATION",
    "MT2_MODEL_OPERATION_NOT_CURRENT_GTP1_OPTION",
    "MT2_MODEL_PROPOSAL_FAILED",
    "MT2_GTP1_OPTIONS_INVALID",
    "GuidedTeachingModelIntentProposalService",
]
