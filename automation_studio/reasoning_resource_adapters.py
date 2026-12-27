from __future__ import annotations

"""D4 bounded reasoning-resource adapters.

D4 makes two already-existing advisory resource families usable from the D2
``REQUEST_MODEL_REASONING`` / ``REQUEST_EXTERNAL_ADVICE`` operation kinds:

* a host-owned bounded goal-model provider (for local or otherwise configured
  schema-constrained models), and
* the protocol-neutral External-Agent collaboration boundary.

These adapters are deliberately *not* a deliberation loop and not a ToolRunner.
They require an already-admitted D2 operation, execute exactly one bounded
advisory request, and return one normalized, untrusted, reference-only advice
packet.  They do not mutate D1 CognitiveState, do not submit to an Arbiter, do
not create a Blueprint/RuntimePlan, and have no input or shell authority.

D3 remains the first model-free Koyori-owned deliberation loop.  D4 only adds
reasoning resources that a later bounded activation slice may explicitly call.
"""

from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import math
import re
import threading
from typing import Any, Mapping, Sequence

from automation_studio.cognitive_state import CognitiveState
from automation_studio.deliberation_operation_scheduler import DeliberationOperationAdmission
from automation_studio.external_agent_collaboration import (
    ExternalAgentCollaborationRequest,
    collaborate_external_agent,
)
from automation_studio.external_integration_host import BoundedExternalIntegrationHost
from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.typed_advisor_escalation import (
    ConversationIntentCandidate,
    TYPED_CONVERSATION_RESPONSE_SCHEMA,
    TYPED_ADVISOR_REQUEST_SCHEMA,
    TYPED_ADVISOR_RESPONSE_SCHEMA,
    advisor_response_schema,
    validate_advisor_summary_enum,
)


REASONING_RESOURCE_RESULT_SCHEMA = "reasoning_resource_advice_v0_1"
REASONING_RESOURCE_RESULT_CONTRACT = (
    "one_admitted_deliberation_operation_to_one_bounded_untrusted_schema_constrained_advisory_"
    "packet_reference_only_no_cognitive_truth_promotion_no_blueprint_runtimeplan_runner_arbiter_"
    "input_shell_memory_write_or_tool_authority_v0_1"
)
D4_MODEL_REASONING_REQUEST_SCHEMA = "d4_model_reasoning_request_v0_1"
D4_EXTERNAL_ADVICE_CONTEXT_SCHEMA = "d4_external_advice_context_v0_1"

REASONING_RESOURCE_ADAPTERS_PRESENT = True
REASONING_RESOURCE_MODEL_ADAPTER_PRESENT = True
REASONING_RESOURCE_EXTERNAL_ADAPTER_PRESENT = True
REASONING_RESOURCE_EXECUTION_AUTHORITY = False
REASONING_RESOURCE_COGNITIVE_STATE_MUTATION_AUTHORITY = False
REASONING_RESOURCE_ARBITER_SUBMISSION_PRESENT = False
REASONING_RESOURCE_AUTOMATIC_FALLBACK_PRESENT = False
REASONING_RESOURCE_RECURSIVE_CONSULTATION_PRESENT = False
REASONING_RESOURCE_BACKGROUND_THREAD_PRESENT = False

MAX_PROMPT_CHARS = 12_000
MAX_TEXT_CHARS = 8_000
MAX_LIST_ITEMS = 24
MAX_ITEM_CHARS = 2_000
MAX_CAPABILITY_IDS = 32
MAX_CONTEXT_EVIDENCE_REFS = 128
MAX_TIMEOUT_MS = 120_000


class ReasoningResourceAdapterError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _bounded_text(value: Any, *, code: str, limit: int = MAX_TEXT_CHARS, allow_empty: bool = False) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise ReasoningResourceAdapterError(code)
    return text


def _identifier(value: Any, *, code: str, allow_empty: bool = False) -> str:
    return _bounded_text(value, code=code, limit=512, allow_empty=allow_empty)


def _bounded_list(value: Any, *, code: str, limit: int = MAX_LIST_ITEMS, item_limit: int = MAX_ITEM_CHARS) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > limit:
        raise ReasoningResourceAdapterError(code)
    result: list[str] = []
    for item in value:
        text = _bounded_text(item, code=code, limit=item_limit)
        if text not in result:
            result.append(text)
    return tuple(result)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_prefixed(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Any) -> str:
    return f"{prefix}." + sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:24]


def _confidence(value: Any, *, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReasoningResourceAdapterError(code)
    result = float(value)
    if not math.isfinite(result) or result < 0.0 or result > 1.0:
        raise ReasoningResourceAdapterError(code)
    return result


def _state_projection(state: CognitiveState) -> dict[str, Any]:
    """Bounded structured cognition facts; no private reasoning or runtime objects."""

    return {
        "schema": "d4_cognitive_state_projection_v0_1",
        "cognitive_state_id": state.cognitive_state_id,
        "root_request_id": state.root_request_id,
        "self_id": state.self_id,
        "user_scope_id": state.user_scope_id,
        "goal_ref": state.goal_ref,
        "state_revision": int(state.state_revision),
        "cycle_id": int(state.cycle_id),
        "beliefs": [
            {
                "belief_id": item.belief_id,
                "proposition": item.proposition,
                "confidence": float(item.confidence),
                "supporting_evidence_refs": list(item.supporting_evidence_refs),
                "conflicting_evidence_refs": list(item.conflicting_evidence_refs),
                "freshness": item.freshness,
                "source_kind": item.source_kind,
                **({"source_ref": item.source_ref} if item.source_kind in {"resident_self_context", "conversation_session"} else {}),
            }
            for item in state.beliefs
        ],
        "hypotheses": [
            {
                "hypothesis_id": item.hypothesis_id,
                "proposition": item.proposition,
                "confidence": float(item.confidence),
                "evidence_refs": list(item.evidence_refs),
            }
            for item in state.hypotheses
        ],
        "open_questions": [
            {
                "question_id": item.question_id,
                "question": item.question,
                "reason_code": item.reason_code,
                "required_evidence_kinds": list(item.required_evidence_kinds),
            }
            for item in state.open_questions
        ],
        "capability_candidates": [item.to_dict() for item in state.capability_candidates],
        "plan_candidates": [item.to_dict() for item in state.plan_candidates],
        "rejected_candidates": [item.to_dict() for item in state.rejected_candidates],
        "uncertainties": [item.to_dict() for item in state.uncertainties],
        "contradictions": [item.to_dict() for item in state.contradictions],
        "active_investigation": None if state.active_investigation is None else state.active_investigation.to_dict(),
        "confidence_summary": state.confidence_summary.to_dict(),
        "evidence_refs": list(state.evidence_refs[:MAX_CONTEXT_EVIDENCE_REFS]),
        "private_reasoning_included": False,
        "conversation_history_included": False,
        "runtime_state_included": any(item.source_kind == "resident_self_context" for item in state.beliefs),
        "execution_authority": False,
    }


def _validate_admission(
    admission: DeliberationOperationAdmission,
    *,
    state: CognitiveState,
    expected_kind: str,
) -> None:
    if not isinstance(admission, DeliberationOperationAdmission):
        raise ReasoningResourceAdapterError("D4_DELIBERATION_ADMISSION_REQUIRED")
    if not admission.admitted or admission.reason_code != "ADMITTED":
        raise ReasoningResourceAdapterError("D4_DELIBERATION_OPERATION_NOT_ADMITTED")
    operation = admission.operation
    if operation.operation_kind != expected_kind:
        raise ReasoningResourceAdapterError("D4_DELIBERATION_OPERATION_KIND_MISMATCH")
    if operation.cognitive_state_id != state.cognitive_state_id:
        raise ReasoningResourceAdapterError("D4_COGNITIVE_STATE_ID_MISMATCH")
    if operation.goal_ref != state.goal_ref:
        raise ReasoningResourceAdapterError("D4_GOAL_REF_MISMATCH")
    if operation.expected_state_revision != state.state_revision:
        raise ReasoningResourceAdapterError("D4_COGNITIVE_STATE_REVISION_STALE")
    if operation.cycle_id != state.cycle_id + 1:
        raise ReasoningResourceAdapterError("D4_COGNITIVE_CYCLE_NOT_NEXT")
    missing = [ref for ref in operation.evidence_refs if ref not in set(state.evidence_refs)]
    if missing:
        raise ReasoningResourceAdapterError("D4_OPERATION_EVIDENCE_NOT_DECLARED")


def _strict_typed_advisor_response(value: Any, *, conversation: bool = False, continuity: bool = False,
                                   summary_enum: Sequence[str] | None = None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ReasoningResourceAdapterError("D4_MODEL_RESPONSE_NOT_OBJECT")
    data = dict(value)
    allowed = {
        "schema",
        "summary",
        "recommendations",
        "suggested_capability_ids",
        "risks",
        "confidence",
        "needs_clarification",
    }
    if conversation:
        allowed.add("conversation_intent")
    if continuity:
        allowed.add("session_update")
    extra = sorted(set(data) - allowed)
    missing = sorted(allowed - set(data))
    if extra:
        raise ReasoningResourceAdapterError("D4_MODEL_RESPONSE_ADDITIONAL_FIELD:" + ",".join(extra))
    if missing:
        raise ReasoningResourceAdapterError("D4_MODEL_RESPONSE_FIELD_MISSING:" + ",".join(missing))
    expected_schema = TYPED_CONVERSATION_RESPONSE_SCHEMA if conversation else TYPED_ADVISOR_RESPONSE_SCHEMA
    session_update = None
    if continuity:
        from automation_studio.conversation_session import SESSION_RESPONSE_SCHEMA, validate_session_update
        expected_schema = SESSION_RESPONSE_SCHEMA
        try:
            session_update = validate_session_update(data.get("session_update"))
        except ValueError as exc:
            raise ReasoningResourceAdapterError(str(exc)) from exc
        # Clarifying a general question need not mutate semantic state. CLARIFY
        # still mandates clarification; UNCHANGED may also ask a normal question.
        if ((set(session_update) == {"changes"} and session_update["changes"] and data.get("needs_clarification") is True)
                or ("mode" in session_update and (
                    (session_update["mode"] == "CLARIFY" and data.get("needs_clarification") is not True)
                    or (session_update["mode"] == "UPDATE" and data.get("needs_clarification") is True)))):
            raise ReasoningResourceAdapterError("C2_CLARIFICATION_CONTRACT_INVALID")
    if _stable_text(data.get("schema")) != expected_schema:
        raise ReasoningResourceAdapterError("D4_MODEL_RESPONSE_SCHEMA_INVALID")
    if type(data.get("needs_clarification")) is not bool:
        raise ReasoningResourceAdapterError("D4_MODEL_RESPONSE_NEEDS_CLARIFICATION_INVALID")
    if summary_enum is not None:
        if conversation or continuity:
            raise ReasoningResourceAdapterError("D4_MODEL_SUMMARY_ENUM_MODE_INVALID")
        values = validate_advisor_summary_enum(summary_enum)
        if not isinstance(data.get("summary"), str) or data["summary"] not in values:
            raise ReasoningResourceAdapterError("D4_MODEL_RESPONSE_SUMMARY_NOT_IN_ENUM")
    semantic_candidate = None
    if conversation:
        if not isinstance(data.get("summary"), str):
            raise ReasoningResourceAdapterError("D4_MODEL_RESPONSE_SUMMARY_INVALID")
        if isinstance(data.get("confidence"), bool) or not isinstance(data.get("confidence"), (int, float)):
            raise ReasoningResourceAdapterError("D4_MODEL_RESPONSE_CONFIDENCE_INVALID")
        try:
            semantic_candidate = ConversationIntentCandidate.from_dict(data["conversation_intent"])
        except ValueError as exc:
            raise ReasoningResourceAdapterError(str(exc)) from exc
    return {
        "session_update": session_update,
        "conversation_intent": semantic_candidate,
        "summary": _bounded_text(data.get("summary"), code="D4_MODEL_RESPONSE_SUMMARY_INVALID", limit=4000 if conversation else MAX_TEXT_CHARS),
        "recommendations": _bounded_list(data.get("recommendations"), code="D4_MODEL_RESPONSE_RECOMMENDATIONS_INVALID"),
        "suggested_capability_ids": _bounded_list(
            data.get("suggested_capability_ids"),
            code="D4_MODEL_RESPONSE_CAPABILITY_IDS_INVALID",
            limit=MAX_CAPABILITY_IDS,
            item_limit=160,
        ),
        "risks": _bounded_list(data.get("risks"), code="D4_MODEL_RESPONSE_RISKS_INVALID"),
        "confidence": _confidence(data.get("confidence"), code="D4_MODEL_RESPONSE_CONFIDENCE_INVALID"),
        "requires_human": bool(data.get("needs_clarification")),
    }


@dataclass(frozen=True, slots=True)
class ReasoningResourceAdvice:
    ok: bool
    source_kind: str
    result_ref: str
    operation_id: str
    cognitive_state_id: str
    state_revision: int
    cycle_id: int
    goal_ref: str
    request_id: str
    request_sha256: str
    response_sha256: str
    provider_id: str = ""
    model_id: str = ""
    capability_id: str = ""
    summary: str = ""
    recommendations: tuple[str, ...] = ()
    suggested_capability_ids: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    evidence_requests: tuple[str, ...] = ()
    confidence: float = 0.0
    requires_human: bool = False
    terminal_status: str = "ADVICE_AVAILABLE"
    error_code: str = ""
    detail: str = ""
    schema: str = REASONING_RESOURCE_RESULT_SCHEMA
    contract: str = REASONING_RESOURCE_RESULT_CONTRACT
    untrusted: bool = True
    candidate_only: bool = True
    execution_authority: bool = False
    cognitive_state_mutation_authority: bool = False
    arbiter_submission: bool = False
    runtime_plan_created: bool = False
    input_authority: bool = False
    shell_authority: bool = False
    memory_write_authority: bool = False
    automatic_retry: bool = False
    recursive_consultation: bool = False
    conversation_intent: ConversationIntentCandidate | None = None
    session_update: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "source_kind": self.source_kind,
            "result_ref": self.result_ref,
            "operation_id": self.operation_id,
            "cognitive_state_id": self.cognitive_state_id,
            "state_revision": int(self.state_revision),
            "cycle_id": int(self.cycle_id),
            "goal_ref": self.goal_ref,
            "request_id": self.request_id,
            "request_sha256": self.request_sha256,
            "response_sha256": self.response_sha256,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            **({"conversation_intent": self.conversation_intent.to_dict()} if self.conversation_intent else {}),
            **({"session_update": deepcopy(dict(self.session_update))} if self.session_update is not None else {}),
            "capability_id": self.capability_id,
            "summary": self.summary,
            "recommendations": list(self.recommendations),
            "suggested_capability_ids": list(self.suggested_capability_ids),
            "risks": list(self.risks),
            "evidence_requests": list(self.evidence_requests),
            "confidence": float(self.confidence),
            "requires_human": bool(self.requires_human),
            "terminal_status": self.terminal_status,
            "error_code": self.error_code,
            "detail": self.detail,
            "untrusted": True,
            "candidate_only": True,
            "execution_authority": False,
            "cognitive_state_mutation_authority": False,
            "arbiter_submission": False,
            "runtime_plan_created": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_write_authority": False,
            "automatic_retry": False,
            "recursive_consultation": False,
        }


def _advice_result_ref(payload: Mapping[str, Any]) -> str:
    semantic = {
        key: value
        for key, value in dict(payload).items()
        if key not in {"result_ref", "detail"}
    }
    candidate = semantic.get("conversation_intent")
    if isinstance(candidate, ConversationIntentCandidate):
        semantic["conversation_intent"] = candidate.to_dict()
    return "reasoning:" + sha256(_canonical_json(semantic).encode("utf-8")).hexdigest()


class LocalModelReasoningAdapter:
    """One exact host-owned schema-constrained model consultation per admitted D2 op."""

    source_kind = "MODEL"
    execution_authority = False
    cognitive_state_mutation_authority = False
    automatic_retry = False
    recursive_consultation = False

    def __init__(
        self,
        *,
        host: BoundedGoalModelProviderHost,
        provider_id: str,
        model_id: str,
        locale: str = "zh-CN",
        timeout_ms: int = 15_000,
    ) -> None:
        if not hasattr(host, "resolve"):
            raise ReasoningResourceAdapterError("D4_MODEL_PROVIDER_HOST_REQUIRED")
        self._host = host
        self._provider_id = _identifier(provider_id, code="D4_MODEL_PROVIDER_ID_INVALID")
        self._model_id = _identifier(model_id, code="D4_MODEL_ID_INVALID")
        self._locale = _identifier(locale, code="D4_MODEL_LOCALE_INVALID")
        timeout = int(timeout_ms)
        if timeout < 1 or timeout > MAX_TIMEOUT_MS:
            raise ReasoningResourceAdapterError("D4_MODEL_TIMEOUT_INVALID")
        self._timeout_ms = timeout
        self._active_lock = threading.RLock()
        self._active_run_ids: set[str] = set()
        self._conversation_trace: dict[str, Any] = {}

    def conversation_diagnostics(self) -> dict[str, Any]:
        return deepcopy(self._conversation_trace)

    def resource_identity(self) -> dict[str, Any]:
        """Expose the exact host-owned provider/model resource used by this adapter."""

        reader = getattr(self._host, "resource_identity", None)
        if callable(reader):
            try:
                value = reader(self._provider_id, self._model_id)
            except Exception:
                value = {}
            if isinstance(value, Mapping):
                return {
                    **deepcopy(dict(value)),
                    "adapter_kind": "local_model_reasoning_adapter",
                    "adapter_reuses_provider_host": True,
                    "subsystem_model_override": False,
                    "process_local": True,
                    "durable": False,
                    "execution_authority": False,
                }
        return {
            "schema": "goal_model_provider_resource_identity_v0_1",
            "provider_id": self._provider_id,
            "model_id": self._model_id,
            "registry_path": "",
            "provider_registered": self._host.resolve(self._provider_id, self._model_id) is not None,
            "provider_host_kind": type(self._host).__name__,
            "provider_host_instance_ref": f"process-local:{id(self._host):x}",
            "provider_host_owned": True,
            "adapter_kind": "local_model_reasoning_adapter",
            "adapter_reuses_provider_host": True,
            "subsystem_model_override": False,
            "process_local": True,
            "durable": False,
            "execution_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }

    def invocation_diagnostics(self, *, request_id: str) -> dict[str, Any]:
        """Read exact provider issue evidence from the existing bounded host."""

        request_id = str(request_id or "").strip()
        lifecycle = getattr(self._host, "request_lifecycle", None)
        if not request_id or not callable(lifecycle):
            return {
                "request_id": request_id,
                "found": False,
                "issued": False,
                "process_local": True,
                "durable": False,
            }
        try:
            snapshot = lifecycle(request_id)
        except Exception:
            snapshot = {}
        if not isinstance(snapshot, Mapping):
            snapshot = {}
        return {
            "request_id": request_id,
            "found": bool(snapshot.get("found", False)),
            "issued": bool(snapshot.get("issued", False)),
            "completed": bool(snapshot.get("completed", False)),
            "timed_out": bool(snapshot.get("timed_out", False)),
            "cancelled": bool(snapshot.get("cancelled", False)),
            "elapsed_ms": max(0, int(snapshot.get("elapsed_ms", 0) or 0)),
            "terminal_status": _stable_text(snapshot.get("terminal_status")),
            "error_code": _stable_text(snapshot.get("error_code")),
            "provider_id": _stable_text(snapshot.get("provider_id")),
            "model_id": _stable_text(snapshot.get("model_id")),
            "run_id": _stable_text(snapshot.get("run_id")),
            "process_local": True,
            "durable": False,
        }

    def cancel_active(self, *, reason: str = "d4_model_reasoning_cancelled") -> dict[str, Any]:
        """Cancel only this adapter's currently issued host-owned requests."""

        with self._active_lock:
            run_ids = tuple(self._active_run_ids)
        cancel_run = getattr(self._host, "cancel_run", None)
        terminated = 0
        if callable(cancel_run):
            for run_id in run_ids:
                try:
                    terminated += int(cancel_run(run_id, reason=str(reason or "d4_model_reasoning_cancelled")) or 0)
                except Exception:
                    continue
        return {
            "cancel_requested": bool(run_ids),
            "active_run_count": len(run_ids),
            "terminated_worker_count": int(terminated),
            "provider_host_reused": True,
            "second_model_host": False,
            "scheduler_authority": False,
            "execution_authority": False,
        }

    def invoke(
        self,
        *,
        admission: DeliberationOperationAdmission,
        state: CognitiveState,
        prompt_text: str,
        constraints: Sequence[str] | None = None,
        conversation: bool = False,
        conversation_messages: Sequence[Mapping[str, str]] | None = None,
        diagnose_conversation: bool = False,
        session_context: Mapping[str, Any] | None = None,
        capture_item_diagnostics: bool = False,
        legacy_item_contract: bool = False,
        summary_enum: Sequence[str] | None = None,
    ) -> ReasoningResourceAdvice:
        _validate_admission(admission, state=state, expected_kind="REQUEST_MODEL_REASONING")
        prompt = _bounded_text(prompt_text, code="D4_MODEL_PROMPT_INVALID", limit=MAX_PROMPT_CHARS)
        constraint_items = _bounded_list(
            constraints,
            code="D4_MODEL_CONSTRAINTS_INVALID",
            limit=16,
            item_limit=1_000,
        ) if constraints is not None else ()
        if constraint_items:
            prompt = prompt + "\n\nBounded constraints:\n" + "\n".join(f"- {item}" for item in constraint_items)
            if len(prompt) > MAX_PROMPT_CHARS:
                raise ReasoningResourceAdapterError("D4_MODEL_PROMPT_INVALID")
        response_contract = advisor_response_schema(
            conversation=conversation, session_context=session_context,
            **({"legacy_item_contract": True} if legacy_item_contract else {}),
            **({"summary_enum": summary_enum} if summary_enum is not None else {}),
        )
        operation = admission.operation
        request_id = _stable_id(
            "d4.model.reasoning",
            {
                "operation_id": operation.operation_id,
                "state_revision": state.state_revision,
                "cycle_id": operation.cycle_id,
                "provider_id": self._provider_id,
                "model_id": self._model_id,
                "prompt": prompt,
                **({"conversation": True} if conversation else {}),
                **({"summary_enum": response_contract["summary_enum"]} if "summary_enum" in response_contract else {}),
            },
        )
        context = _state_projection(state)
        if conversation:
            context["conversation_history_included"] = True
        messages = None
        if conversation_messages is not None:
            if (not conversation or not isinstance(conversation_messages, (list, tuple))
                    or not 1 <= len(conversation_messages) <= 9
                    or not isinstance(conversation_messages[-1], Mapping)
                    or conversation_messages[-1].get("role") != "user"):
                raise ReasoningResourceAdapterError("D4_CONVERSATION_MESSAGES_INVALID")
            messages = []
            for item in conversation_messages:
                if (not isinstance(item, Mapping) or set(item) != {"role", "content"} or item.get("role") not in {"user", "assistant"}
                        or not isinstance(item.get("content"), str) or not 0 < len(item["content"]) <= 4000):
                    raise ReasoningResourceAdapterError("D4_CONVERSATION_MESSAGES_INVALID")
                messages.append(dict(item))
        request = {
            "schema": D4_MODEL_REASONING_REQUEST_SCHEMA,
            "request_id": request_id,
            "run_id": "cognition:" + state.cognitive_state_id,
            "provider_id": self._provider_id,
            "model_id": self._model_id,
            "timeout_ms": self._timeout_ms,
            # Existing schema-constrained Ollama/OpenAI goal workers accept
            # ``root_goal`` plus ``typed_advisor_response_v0_1`` as a bounded
            # advisory mode.  D4 keeps that worker/host isolation and supplies
            # cognition facts as read-only evidence, never as runtime objects.
            "root_goal": {
                "goal_id": state.goal_ref,
                "text": prompt,
                "locale": self._locale,
            },
            "problem": {
                "trigger": "D4_REQUEST_MODEL_REASONING",
                "subject_ref": operation.subject_ref,
                "cognitive_state": context,
                "operation_evidence_refs": list(operation.evidence_refs),
                **({"conversation_messages": messages} if messages is not None else {}),
            },
            "catalog": {
                "schema": "d4_cognitive_capability_candidate_projection_v0_1",
                "capabilities": [
                    {
                        "candidate_id": item.candidate_id,
                        "capability_ref": item.source_ref,
                        "confidence": float(item.confidence),
                        "applicability": item.applicability,
                    }
                    for item in state.capability_candidates[:MAX_CAPABILITY_IDS]
                ],
                "source_paths_included": False,
                "blueprint_bodies_included": False,
            },
            "consultation": {
                "index": 1,
                "max_for_root_goal": 1,
                "recursive_consultation_allowed": False,
            },
            "response_schema": response_contract,
            "privacy": {
                "conversation_history_included": conversation,
                "raw_blueprint_files_included": False,
                "strategy_memory_repository_included": False,
                "api_keys_in_prompt": False,
                "source_paths_included": False,
            },
            "authority": {
                "advisory_only": True,
                "blueprint_mutation": False,
                "runtime_plan": False,
                "runner": False,
                "arbiter_submission": False,
                "dispatch": False,
                "real_input": False,
                "shell": False,
                "memory_write": False,
                "direct_execution": False,
                "tool_calls": False,
            },
        }
        if conversation and diagnose_conversation:
            request["diagnose_conversation"] = True
        self._conversation_trace = {}
        if conversation and diagnose_conversation:
            self._conversation_trace = {"d4_request_id": request_id, "worker_trace_verified": False,
                "current_user_sha256": sha256(messages[-1]["content"].encode()).hexdigest() if messages else "",
                "d1_belief_count": len(state.beliefs), "d1_max_belief_chars": max((len(b.proposition) for b in state.beliefs), default=0),
                "belief_counts_by_source": {kind: sum(b.source_kind == kind for b in state.beliefs)
                    for kind in ("resident_self_context", "conversation_session", "persona_profile", "self_knowledge", "user_memory", "conversation_ephemeral")},
                "d1_evidence_count": len(state.evidence_refs), "operation_evidence_count": len(operation.evidence_refs)}
        request_sha = _sha256_prefixed(request)
        proxy = self._host.resolve(self._provider_id, self._model_id)
        if proxy is None:
            return self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_MODEL_PROVIDER_UNAVAILABLE",
            )
        run_id = str(request["run_id"])
        with self._active_lock:
            self._active_run_ids.add(run_id)
        try:
            result, _elapsed_ms, timed_out, exception = proxy.invoke_bounded(request, self._timeout_ms)
        finally:
            with self._active_lock:
                self._active_run_ids.discard(run_id)
        if conversation and diagnose_conversation:
            self._conversation_trace["provider_invocation"] = self.invocation_diagnostics(request_id=request_id)
        if timed_out:
            return self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_MODEL_PROVIDER_TIMEOUT",
                terminal_status="TIMED_OUT",
            )
        if exception is not None:
            return self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_MODEL_PROVIDER_EXCEPTION",
                detail=f"{type(exception).__name__}: {exception}"[:1800],
            )
        if not isinstance(result, ConstrainedGoalModelProviderResult):
            return self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_MODEL_PROVIDER_RESULT_TYPE_INVALID",
            )
        if (
            result.provider_id != self._provider_id
            or result.model_id != self._model_id
            or result.request_id != request_id
        ):
            return self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_MODEL_PROVIDER_IDENTITY_MISMATCH",
            )
        if not result.ok:
            failure = self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code=result.error_code or "D4_MODEL_PROVIDER_REJECTED",
                detail=result.detail,
            )
            if (conversation and session_context is not None
                    and result.error_code == "C2_TYPED_RESPONSE_INVALID"
                    and result.finish_reason == "typed_response_invalid"
                    and result.schema_constrained and result.candidate_count == 0
                    and not result.tool_call_count and not result.direct_execution and not result.side_effect_performed):
                raw = result.candidate if isinstance(result.candidate, Mapping) else {}
                if diagnose_conversation:
                    from automation_studio.conversation_session import source_candidate_diagnostics
                    self._conversation_trace["source_candidate"] = source_candidate_diagnostics(
                        raw.get("session_update"), session_context.get("current_turn", {}),
                        str(conversation_messages[-1]["content"]) if conversation_messages else "", str(raw.get("summary", "")))
                if capture_item_diagnostics:
                    from automation_studio.conversation_session import item_candidate_diagnostics
                    self._conversation_trace["item_candidate"] = item_candidate_diagnostics(raw.get("session_update"), session_context)
                    intent = raw.get("conversation_intent")
                    intent = intent if isinstance(intent, Mapping) else {}
                    action = intent.get("action_request")
                    known_intents = request["response_schema"].get("conversation_intents", [])
                    self._conversation_trace["response_candidate"] = {
                        "worker_mismatch": result.detail if re.fullmatch(r"C2_WORKER_[A-Z_]{1,80}", result.detail or "") else "C2_TYPED_RESPONSE_INVALID",
                        "intent": intent.get("intent") if isinstance(intent.get("intent"), str) and intent["intent"] in known_intents else "INVALID",
                        "action_request_is_string": isinstance(action, str),
                        "action_request_chars": min(len(action), 1001) if isinstance(action, str) else None,
                        "action_request_nonempty": bool(action.strip()) if isinstance(action, str) else None,
                        "needs_clarification": raw.get("needs_clarification") if type(raw.get("needs_clarification")) is bool else None,
                        "text_redacted": True}
                from automation_studio.conversation_session import SESSION_RESPONSE_SCHEMA
                if raw.get("schema") == SESSION_RESPONSE_SCHEMA and isinstance(raw.get("summary"), str):
                    try:
                        reply = _bounded_text(raw["summary"], code="D4_MODEL_RESPONSE_SUMMARY_INVALID", limit=4000)
                    except ReasoningResourceAdapterError:
                        pass
                    else:
                        failure = replace(failure, summary=reply)
            return failure
        if (
            not result.schema_constrained
            or result.candidate_count != 1
            or result.finish_reason != "schema_complete"
        ):
            return self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_MODEL_PROVIDER_SCHEMA_ATTESTATION_INVALID",
            )
        if result.tool_call_count != 0 or result.direct_execution or result.side_effect_performed:
            return self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_MODEL_PROVIDER_AUTHORITY_VIOLATION",
            )
        if conversation and session_context is not None and diagnose_conversation:
            from automation_studio.conversation_session import source_candidate_diagnostics
            candidate = result.candidate if isinstance(result.candidate, Mapping) else {}
            self._conversation_trace["source_candidate"] = source_candidate_diagnostics(
                candidate.get("session_update"), session_context.get("current_turn", {}),
                str(conversation_messages[-1]["content"]) if conversation_messages else "",
                str(candidate.get("summary", "")))
        if conversation and session_context is not None and capture_item_diagnostics:
            from automation_studio.conversation_session import item_candidate_diagnostics
            raw = result.candidate if isinstance(result.candidate, Mapping) else {}
            self._conversation_trace["item_candidate"] = item_candidate_diagnostics(raw.get("session_update"), session_context)
        try:
            advisory = _strict_typed_advisor_response(
                result.candidate, conversation=conversation, continuity=session_context is not None,
                summary_enum=response_contract.get("summary_enum"),
            )
        except ReasoningResourceAdapterError as exc:
            failure = self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_MODEL_ADVISORY_INVALID",
                detail=str(exc),
            )
            if conversation and session_context is not None:
                # A separately bounded, read-only reply may survive a rejected typed
                # update. The advisory remains failed: no intent or semantic authority.
                from automation_studio.conversation_session import SESSION_RESPONSE_SCHEMA
                raw = result.candidate
                if isinstance(raw, Mapping) and raw.get("schema") == SESSION_RESPONSE_SCHEMA and isinstance(raw.get("summary"), str):
                    try:
                        reply = _bounded_text(raw["summary"], code="D4_MODEL_RESPONSE_SUMMARY_INVALID", limit=4000)
                    except ReasoningResourceAdapterError:
                        pass
                    else:
                        failure = replace(failure, summary=reply)
            return failure

        response_sha = _sha256_prefixed(result.candidate)
        if conversation and diagnose_conversation:
            intent = advisory["conversation_intent"]
            self._conversation_trace["response_candidate"] = {
                "intent": intent.intent,
                "action_request_chars": len(intent.action_request),
                "action_request_sha256": sha256(intent.action_request.encode()).hexdigest(),
                "action_blocked_by_context": intent.action_blocked_by_context,
                "needs_clarification": advisory["requires_human"], "text_redacted": True}
            # Only worker-produced bounded scalars; never persist arbitrary detail.
            try:
                worker_trace = json.loads(result.detail)
            except (ValueError, TypeError):
                worker_trace = {}
            verified = (isinstance(worker_trace, dict) and worker_trace.get("schema") == "ca1_worker_trace_v1"
                        and worker_trace.get("request_id") == request_id
                        and worker_trace.get("root_request_id") == state.root_request_id
                        and worker_trace.get("model_id") == self._model_id)
            safe = {}
            if verified:
                for key in ("belief_count", "fact_belief_count", "history_message_count", "history_duplicate_assistant_messages_removed", "self_context_section_count",
                            "self_context_parse_errors", "input_chars", "prompt_eval_count", "eval_count", "http_call_count"):
                    value = worker_trace.get(key)
                    if type(value) is int and 0 <= value <= 1_000_000:
                        safe[key] = value
                    elif value is None and key in {"prompt_eval_count", "eval_count"}:
                        safe[key] = None
                for key in ("input_sha256", "summary_sha256", "current_user_sha256"):
                    digest = worker_trace.get(key)
                    if isinstance(digest, str) and len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest):
                        safe["worker_" + key] = digest
                        if key == "input_sha256": safe[key] = digest
                safe["current_user_matches_worker"] = worker_trace.get("current_user_sha256") == self._conversation_trace["current_user_sha256"]
                safe["summary_matches_worker"] = worker_trace.get("summary_sha256") == sha256(advisory["summary"].encode()).hexdigest()
            self._conversation_trace.update(worker_trace_verified=verified, **safe)
        base = {
            "ok": True,
            "source_kind": self.source_kind,
            "operation_id": operation.operation_id,
            "cognitive_state_id": state.cognitive_state_id,
            "state_revision": state.state_revision,
            "cycle_id": operation.cycle_id,
            "goal_ref": state.goal_ref,
            "request_id": request_id,
            "request_sha256": request_sha,
            "response_sha256": response_sha,
            "provider_id": self._provider_id,
            "model_id": self._model_id,
            "capability_id": "",
            "summary": advisory["summary"],
            "recommendations": advisory["recommendations"],
            "suggested_capability_ids": advisory["suggested_capability_ids"],
            "risks": advisory["risks"],
            "evidence_requests": (),
            "confidence": advisory["confidence"],
            "requires_human": advisory["requires_human"],
            **({"conversation_intent": advisory["conversation_intent"]} if advisory["conversation_intent"] else {}),
            **({"session_update": advisory["session_update"]} if advisory["session_update"] is not None else {}),
            "terminal_status": "HUMAN_REQUIRED" if advisory["requires_human"] else "ADVICE_AVAILABLE",
            "error_code": "D4_MODEL_REQUIRES_HUMAN" if advisory["requires_human"] else "",
            "detail": "",
        }
        base["result_ref"] = _advice_result_ref(base)
        return ReasoningResourceAdvice(**base)

    def _failure(
        self,
        *,
        admission: DeliberationOperationAdmission,
        state: CognitiveState,
        request_id: str,
        request_sha: str,
        error_code: str,
        detail: str = "",
        terminal_status: str = "FAILED",
    ) -> ReasoningResourceAdvice:
        operation = admission.operation
        base = {
            "ok": False,
            "source_kind": self.source_kind,
            "operation_id": operation.operation_id,
            "cognitive_state_id": state.cognitive_state_id,
            "state_revision": state.state_revision,
            "cycle_id": operation.cycle_id,
            "goal_ref": state.goal_ref,
            "request_id": request_id,
            "request_sha256": request_sha,
            "response_sha256": "",
            "provider_id": self._provider_id,
            "model_id": self._model_id,
            "capability_id": "",
            "summary": "",
            "recommendations": (),
            "suggested_capability_ids": (),
            "risks": (),
            "evidence_requests": (),
            "confidence": 0.0,
            "requires_human": False,
            "terminal_status": terminal_status,
            "error_code": _identifier(error_code, code="D4_MODEL_ERROR_CODE_INVALID"),
            "detail": str(detail or "")[:1800],
        }
        base["result_ref"] = _advice_result_ref(base)
        return ReasoningResourceAdvice(**base)


class ExternalAgentReasoningAdapter:
    """One protocol-neutral External-Agent advisory call per admitted D2 op."""

    source_kind = "EXTERNAL"
    execution_authority = False
    cognitive_state_mutation_authority = False
    automatic_retry = False
    recursive_consultation = False

    def __init__(
        self,
        *,
        host: BoundedExternalIntegrationHost,
        provider_id: str,
        capability_id: str,
        locale: str = "zh-CN",
        timeout_ms: int = 15_000,
    ) -> None:
        if not hasattr(host, "invoke"):
            raise ReasoningResourceAdapterError("D4_EXTERNAL_INTEGRATION_HOST_REQUIRED")
        self._host = host
        self._provider_id = _identifier(provider_id, code="D4_EXTERNAL_PROVIDER_ID_INVALID")
        self._capability_id = _identifier(capability_id, code="D4_EXTERNAL_CAPABILITY_ID_INVALID")
        self._locale = _identifier(locale, code="D4_EXTERNAL_LOCALE_INVALID")
        timeout = int(timeout_ms)
        if timeout < 1 or timeout > MAX_TIMEOUT_MS:
            raise ReasoningResourceAdapterError("D4_EXTERNAL_TIMEOUT_INVALID")
        self._timeout_ms = timeout

    def invoke(
        self,
        *,
        admission: DeliberationOperationAdmission,
        state: CognitiveState,
        prompt_text: str,
        constraints: Sequence[str] | None = None,
    ) -> ReasoningResourceAdvice:
        _validate_admission(admission, state=state, expected_kind="REQUEST_EXTERNAL_ADVICE")
        prompt = _bounded_text(prompt_text, code="D4_EXTERNAL_PROMPT_INVALID", limit=MAX_PROMPT_CHARS)
        operation = admission.operation
        constraint_values = _bounded_list(
            list(constraints or ()), code="D4_EXTERNAL_CONSTRAINT_INVALID", limit=16, item_limit=1_000
        )
        request_id = _stable_id(
            "d4.external.advice",
            {
                "operation_id": operation.operation_id,
                "state_revision": state.state_revision,
                "cycle_id": operation.cycle_id,
                "provider_id": self._provider_id,
                "capability_id": self._capability_id,
                "prompt": prompt,
                "constraints": constraint_values,
            },
        )
        context = {
            "schema": D4_EXTERNAL_ADVICE_CONTEXT_SCHEMA,
            "operation": {
                "operation_id": operation.operation_id,
                "operation_kind": operation.operation_kind,
                "subject_ref": operation.subject_ref,
                "evidence_refs": list(operation.evidence_refs),
            },
            "cognitive_state": _state_projection(state),
            "authority": {
                "advisory_only": True,
                "cognitive_truth": False,
                "blueprint_mutation": False,
                "runtime_plan": False,
                "runner": False,
                "arbiter_submission": False,
                "input": False,
                "shell": False,
                "memory_write": False,
            },
        }
        request = ExternalAgentCollaborationRequest(
            request_id=request_id,
            provider_id=self._provider_id,
            capability_id=self._capability_id,
            goal_text=prompt,
            locale=self._locale,
            context=context,
            constraints=constraint_values
            + (
                "Return advisory context only; do not claim execution or mutate Koyori state.",
                "Do not request recursive delegation; insufficient evidence must remain bounded.",
            ),
            timeout_ms=self._timeout_ms,
        )
        request_sha = _sha256_prefixed(request.to_dict())
        try:
            result = collaborate_external_agent(self._host, request)
        except Exception as exc:
            return self._failure(
                admission=admission,
                state=state,
                request_id=request_id,
                request_sha=request_sha,
                error_code="D4_EXTERNAL_ADAPTER_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}"[:1800],
            )

        advisory = dict(result.advisory) if isinstance(result.advisory, Mapping) else {}
        summary = _stable_text(advisory.get("summary"))
        recommendations = tuple(str(item) for item in advisory.get("recommendations", []) if str(item or "").strip())
        suggested = tuple(str(item) for item in advisory.get("suggested_capability_ids", []) if str(item or "").strip())
        evidence_requests = tuple(str(item) for item in advisory.get("evidence_requests", []) if str(item or "").strip())
        confidence_value = advisory.get("confidence", 0.0)
        try:
            confidence = _confidence(confidence_value, code="D4_EXTERNAL_CONFIDENCE_INVALID") if advisory else 0.0
        except ReasoningResourceAdapterError:
            confidence = 0.0
        response_sha = ("sha256:" + result.response_sha256) if result.response_sha256 else ""
        ok = bool(result.ok and advisory and not result.human_intervention_required)
        terminal_status = "ADVICE_AVAILABLE" if ok else (
            "HUMAN_REQUIRED" if result.human_intervention_required else "FAILED"
        )
        error_code = "" if ok else (result.error_code or "D4_EXTERNAL_ADVICE_UNAVAILABLE")
        base = {
            "ok": ok,
            "source_kind": self.source_kind,
            "operation_id": operation.operation_id,
            "cognitive_state_id": state.cognitive_state_id,
            "state_revision": state.state_revision,
            "cycle_id": operation.cycle_id,
            "goal_ref": state.goal_ref,
            "request_id": request_id,
            "request_sha256": request_sha,
            "response_sha256": response_sha,
            "provider_id": self._provider_id,
            "model_id": "",
            "capability_id": self._capability_id,
            "summary": summary,
            "recommendations": recommendations,
            "suggested_capability_ids": suggested,
            "risks": (),
            "evidence_requests": evidence_requests,
            "confidence": confidence,
            "requires_human": bool(result.human_intervention_required),
            "terminal_status": terminal_status,
            "error_code": error_code,
            "detail": str(result.detail or "")[:1800],
        }
        base["result_ref"] = _advice_result_ref(base)
        return ReasoningResourceAdvice(**base)

    def _failure(
        self,
        *,
        admission: DeliberationOperationAdmission,
        state: CognitiveState,
        request_id: str,
        request_sha: str,
        error_code: str,
        detail: str = "",
    ) -> ReasoningResourceAdvice:
        operation = admission.operation
        base = {
            "ok": False,
            "source_kind": self.source_kind,
            "operation_id": operation.operation_id,
            "cognitive_state_id": state.cognitive_state_id,
            "state_revision": state.state_revision,
            "cycle_id": operation.cycle_id,
            "goal_ref": state.goal_ref,
            "request_id": request_id,
            "request_sha256": request_sha,
            "response_sha256": "",
            "provider_id": self._provider_id,
            "model_id": "",
            "capability_id": self._capability_id,
            "summary": "",
            "recommendations": (),
            "suggested_capability_ids": (),
            "risks": (),
            "evidence_requests": (),
            "confidence": 0.0,
            "requires_human": False,
            "terminal_status": "FAILED",
            "error_code": _identifier(error_code, code="D4_EXTERNAL_ERROR_CODE_INVALID"),
            "detail": str(detail or "")[:1800],
        }
        base["result_ref"] = _advice_result_ref(base)
        return ReasoningResourceAdvice(**base)


__all__ = [
    "REASONING_RESOURCE_RESULT_SCHEMA",
    "REASONING_RESOURCE_RESULT_CONTRACT",
    "D4_MODEL_REASONING_REQUEST_SCHEMA",
    "D4_EXTERNAL_ADVICE_CONTEXT_SCHEMA",
    "REASONING_RESOURCE_ADAPTERS_PRESENT",
    "REASONING_RESOURCE_MODEL_ADAPTER_PRESENT",
    "REASONING_RESOURCE_EXTERNAL_ADAPTER_PRESENT",
    "REASONING_RESOURCE_EXECUTION_AUTHORITY",
    "REASONING_RESOURCE_COGNITIVE_STATE_MUTATION_AUTHORITY",
    "REASONING_RESOURCE_ARBITER_SUBMISSION_PRESENT",
    "REASONING_RESOURCE_AUTOMATIC_FALLBACK_PRESENT",
    "REASONING_RESOURCE_RECURSIVE_CONSULTATION_PRESENT",
    "REASONING_RESOURCE_BACKGROUND_THREAD_PRESENT",
    "ReasoningResourceAdapterError",
    "ReasoningResourceAdvice",
    "LocalModelReasoningAdapter",
    "ExternalAgentReasoningAdapter",
]
