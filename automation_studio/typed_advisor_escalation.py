from __future__ import annotations

"""Phase 18A typed external-advisor escalation boundary.

The advisor is deliberately *advisory only*.  It may receive a minimal,
provenance-rich projection of one unresolved Goal and return bounded suggestions,
but it may not create a Blueprint, RuntimePlan, Runner, dispatch input, execute
shell/code, write Strategy Memory, or mutate application state.

Any advice that is later used for self-authoring is passed back into the existing
Phase 16 capability-gap replanning boundary as untrusted read-only context.  The
normal capability catalog, typed candidate parser, Blueprint materializer,
validator/compiler, policy/admission and unique Runner remain authoritative.
"""

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import re
import threading
from typing import Any, Iterable, Mapping, Sequence

from automation_studio.capability_discovery import CapabilityCatalogSnapshot, CapabilityGap
from automation_studio.constrained_multi_stage_goal_decomposition import _invoke_provider_bounded
from automation_studio.natural_language_goal_adapter import (
    ConstrainedGoalModelProvider,
    ConstrainedGoalModelProviderResult,
)


TYPED_ADVISOR_REQUEST_SCHEMA = "typed_advisor_consultation_request_v0_1"
TYPED_ADVISOR_RESPONSE_SCHEMA = "typed_advisor_response_v0_1"
TYPED_CONVERSATION_RESPONSE_SCHEMA = "typed_advisor_conversation_response_v0_1"
CONVERSATION_INTENTS = (
    "CHAT", "EMOTION", "QUESTION", "DISCUSSION", "HYPOTHETICAL", "QUOTATION",
    "ACTION_REQUEST", "OBSERVATION_REQUEST", "PROHIBITION", "CANCELLATION", "UNCERTAIN",
)


@dataclass(frozen=True, slots=True)
class ConversationIntentCandidate:
    """Untrusted language interpretation; never an authorization or run receipt."""

    intent: str
    action_request: str
    action_blocked_by_context: bool

    @classmethod
    def from_dict(cls, value: Any) -> "ConversationIntentCandidate":
        if not isinstance(value, Mapping) or set(value) != {
            "intent", "action_request", "action_blocked_by_context",
        }:
            raise ValueError("CONVERSATION_INTENT_FIELDS_INVALID")
        intent = value["intent"]
        action = value["action_request"]
        blocked = value["action_blocked_by_context"]
        if intent not in CONVERSATION_INTENTS or not isinstance(intent, str):
            raise ValueError("CONVERSATION_INTENT_INVALID")
        if not isinstance(action, str) or len(action) > 1000 or any(ord(c) < 9 for c in action):
            raise ValueError("CONVERSATION_ACTION_REQUEST_INVALID")
        if type(blocked) is not bool:
            raise ValueError("CONVERSATION_CONTEXT_BLOCK_INVALID")
        if (intent == "ACTION_REQUEST") != bool(action.strip()):
            raise ValueError("CONVERSATION_ACTION_REQUEST_INCONSISTENT")
        return cls(intent, action.strip(), blocked)

    @property
    def permits_skill_search(self) -> bool:
        return self.intent == "ACTION_REQUEST" and not self.action_blocked_by_context

    @property
    def permits_observation(self) -> bool:
        return self.intent == "OBSERVATION_REQUEST" and not self.action_blocked_by_context

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "action_request": self.action_request,
            "action_blocked_by_context": self.action_blocked_by_context,
        }

    @staticmethod
    def json_schema() -> dict[str, Any]:
        # Publish the same discriminator enforced by from_dict. Cancellation and
        # prohibition describe intent, never an action request to execute.
        def branch(intents: list[str], action: dict[str, Any]) -> dict[str, Any]:
            return {"type":"object", "properties":{
                "intent":{"type":"string", "enum":intents},
                "action_request":action, "action_blocked_by_context":{"type":"boolean"}},
                "required":["intent", "action_request", "action_blocked_by_context"],
                "additionalProperties":False}
        return {"anyOf":[
            branch([i for i in CONVERSATION_INTENTS if i != "ACTION_REQUEST"], {"type":"string", "enum":[""]}),
            branch(["ACTION_REQUEST"], {"type":"string", "minLength":1, "maxLength":1000})]}


TYPED_ADVISOR_CONTEXT_SCHEMA = "typed_advisor_context_v0_1"
TYPED_ADVISOR_RESULT_SCHEMA = "typed_advisor_escalation_result_v0_1"
TYPED_ADVISOR_BUDGET_SCHEMA = "typed_advisor_consultation_budget_v0_1"
TYPED_ADVISOR_CONTRACT = (
    "minimal_goal_capability_gap_and_verified_no_progress_projection_to_bounded_external_advisor_"
    "strict_typed_advisory_response_provenance_hashes_root_goal_consultation_budget_advice_only_"
    "no_blueprint_no_runtimeplan_no_runner_no_dispatch_no_input_no_shell_no_memory_write_no_"
    "direct_execution_then_existing_phase16_replanning_must_revalidate_v0_1"
)

TRIGGER_CAPABILITY_GAP = "CAPABILITY_GAP"
TRIGGER_REPLANNING_NO_PROGRESS = "REPLANNING_NO_PROGRESS"
TRIGGER_REPLANNING_CYCLE = "REPLANNING_CYCLE"
TRIGGER_REPLANNING_BUDGET_EXHAUSTED = "REPLANNING_BUDGET_EXHAUSTED"
TRIGGER_VERIFIED_NO_PROGRESS = "VERIFIED_NO_PROGRESS"
TRIGGER_LOW_CONFIDENCE = "LOW_CONFIDENCE"
ADVISOR_TRIGGERS = frozenset({
    TRIGGER_CAPABILITY_GAP,
    TRIGGER_REPLANNING_NO_PROGRESS,
    TRIGGER_REPLANNING_CYCLE,
    TRIGGER_REPLANNING_BUDGET_EXHAUSTED,
    TRIGGER_VERIFIED_NO_PROGRESS,
    TRIGGER_LOW_CONFIDENCE,
})

DEFAULT_ADVISOR_TIMEOUT_MS = 5_000
MAX_ADVISOR_TIMEOUT_MS = 120_000
DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL = 1
MAX_CONSULTATIONS_PER_ROOT_GOAL = 3
DEFAULT_BUDGET_RETENTION = 256
MAX_ADVICE_TEXT = 4_000
MAX_ADVICE_ITEMS = 12
MAX_SUGGESTED_CAPABILITIES = 16
MAX_CATALOG_CAPABILITIES = 128
MAX_ADVISOR_SUMMARY_ENUM_ITEMS = 33
MAX_ADVISOR_SUMMARY_ENUM_ITEM_CHARS = 160
ADVISOR_CAPABILITY_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")


class TypedAdvisorEscalationError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "TYPED_ADVISOR_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _bounded_text(value: Any, limit: int = MAX_ADVICE_TEXT) -> str:
    return str(value or "")[: max(0, int(limit))].strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_payload(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Any, *, length: int = 32) -> str:
    return f"{prefix}." + _sha256_payload(value)[:length]


def _bounded_string_list(value: Any, *, limit: int, item_limit: int = 512) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_LIST_INVALID")
    if len(value) > int(limit):
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_LIST_BUDGET_EXCEEDED")
    result: list[str] = []
    for item in value:
        text = _bounded_text(item, item_limit)
        if text:
            result.append(text)
    return tuple(result)


def _catalog_projection(catalog: CapabilityCatalogSnapshot) -> dict[str, Any]:
    capabilities: list[dict[str, Any]] = []
    for descriptor in catalog.descriptors[:MAX_CATALOG_CAPABILITIES]:
        capabilities.append({
            "descriptor_id": descriptor.descriptor_id,
            "capability_id": descriptor.capability_id,
            "source_kind": descriptor.source_kind,
            "display_name": descriptor.display_name,
            "description": _bounded_text(descriptor.description, 512),
            "semantic_tags": list(descriptor.semantic_tags[:16]),
            "role_tags": list(descriptor.role_tags[:16]),
            "ports": [
                {
                    "port_id": port.port_id,
                    "direction": port.direction,
                    "edge_kind": port.edge_kind,
                    "port_type": port.port_type,
                    "required": bool(port.required),
                    "multiple": bool(port.multiple),
                    **({"contract_id": port.contract_id} if port.contract_id else {}),
                }
                for port in descriptor.ports[:32]
            ],
            "side_effect_policy": descriptor.side_effect_policy,
            "revision_or_hash": descriptor.revision_or_hash,
        })
    return {
        "schema": "typed_advisor_capability_catalog_projection_v0_1",
        "catalog_revision": catalog.catalog_revision,
        "capabilities": capabilities,
        "truncated": len(catalog.descriptors) > len(capabilities),
        "source_paths_included": False,
        "read_only": True,
    }


def _candidate_projection(candidate: Mapping[str, Any]) -> dict[str, Any]:
    stages = candidate.get("stages", [])
    connections = candidate.get("connections", [])
    return {
        "schema": "typed_advisor_current_candidate_projection_v0_1",
        "entry_stage_id": _stable_text(candidate.get("entry_stage_id")),
        "stages": [
            {
                "stage_id": _stable_text(item.get("stage_id")),
                "object_id": _stable_text(item.get("object_id")),
                "capability_id": _stable_text(item.get("capability_id")),
            }
            for item in stages
            if isinstance(item, Mapping)
        ][:32],
        "connections": [
            {
                "connection_id": _stable_text(item.get("connection_id")),
                "kind": _stable_text(item.get("kind")),
                "src_stage_id": _stable_text(item.get("src_stage_id")),
                "src_port": _stable_text(item.get("src_port")),
                "dst_stage_id": _stable_text(item.get("dst_stage_id")),
                "dst_port": _stable_text(item.get("dst_port")),
            }
            for item in connections
            if isinstance(item, Mapping)
        ][:128],
        "params_included": False,
        "runtime_state_included": False,
    }


def validate_advisor_summary_enum(values: Sequence[str]) -> tuple[str, ...]:
    """Validate caller-owned finite output vocabulary without normalizing it."""
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_ADVISOR_SUMMARY_ENUM_ITEMS:
        raise TypedAdvisorEscalationError("ADVISOR_SUMMARY_ENUM_INVALID")
    if any(not isinstance(v, str) or not v or v != v.strip()
           or len(v) > MAX_ADVISOR_SUMMARY_ENUM_ITEM_CHARS
           or any(ord(c) < 32 or ord(c) == 127 for c in v) for v in values):
        raise TypedAdvisorEscalationError("ADVISOR_SUMMARY_ENUM_INVALID")
    if len(values) != len(set(values)):
        raise TypedAdvisorEscalationError("ADVISOR_SUMMARY_ENUM_INVALID")
    return tuple(values)


def advisor_response_schema(*, conversation: bool = False, session_context: Mapping[str, Any] | None = None,
                            legacy_item_contract: bool = False,
                            summary_enum: Sequence[str] | None = None) -> dict[str, Any]:
    result = {
        "schema_id": TYPED_ADVISOR_RESPONSE_SCHEMA,
        "additional_properties": False,
        "required": [
            "schema",
            "summary",
            "recommendations",
            "suggested_capability_ids",
            "risks",
            "confidence",
            "needs_clarification",
        ],
        "max_recommendations": MAX_ADVICE_ITEMS,
        "max_suggested_capabilities": MAX_SUGGESTED_CAPABILITIES,
        "max_risks": MAX_ADVICE_ITEMS,
        "confidence_minimum": 0.0,
        "confidence_maximum": 1.0,
        "provider_may_create_blueprint": False,
        "provider_may_create_runtime_plan": False,
        "provider_may_execute": False,
        "provider_may_use_tools": False,
        "provider_may_write_memory": False,
    }
    if summary_enum is not None:
        if conversation or session_context is not None:
            raise TypedAdvisorEscalationError("ADVISOR_SUMMARY_ENUM_MODE_INVALID")
        result["summary_enum"] = list(validate_advisor_summary_enum(summary_enum))
    if conversation:
        result["schema_id"] = TYPED_CONVERSATION_RESPONSE_SCHEMA
        result["required"].append("conversation_intent")
        result["conversation_intents"] = list(CONVERSATION_INTENTS)
        result["max_action_request_chars"] = 1000
        result["conversation_intent_schema"] = ConversationIntentCandidate.json_schema()
        if session_context is not None:
            from automation_studio.conversation_session import SESSION_RESPONSE_SCHEMA, session_update_schema, semantic_update_schema
            result["schema_id"] = SESSION_RESPONSE_SCHEMA
            result["required"].append("session_update")
            result["session_update_schema"] = (session_update_schema(session_context["session_id"], session_context["base_revision"],
                session_context.get("current_turn")) if legacy_item_contract else semantic_update_schema(session_context))
    return result


def _strict_response(candidate: Any) -> dict[str, Any]:
    if not isinstance(candidate, Mapping):
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_NOT_OBJECT")
    data = dict(candidate)
    allowed = {
        "schema",
        "summary",
        "recommendations",
        "suggested_capability_ids",
        "risks",
        "confidence",
        "needs_clarification",
    }
    extra = sorted(set(data) - allowed)
    if extra:
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_ADDITIONAL_FIELD", ",".join(extra))
    if _stable_text(data.get("schema")) != TYPED_ADVISOR_RESPONSE_SCHEMA:
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_SCHEMA_INVALID")
    summary = _bounded_text(data.get("summary"), MAX_ADVICE_TEXT)
    if not summary:
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_SUMMARY_REQUIRED")
    recommendations = _bounded_string_list(data.get("recommendations"), limit=MAX_ADVICE_ITEMS)
    suggested = _bounded_string_list(
        data.get("suggested_capability_ids"), limit=MAX_SUGGESTED_CAPABILITIES, item_limit=160
    )
    invalid_capability_ids = [item for item in suggested if ADVISOR_CAPABILITY_ID_PATTERN.fullmatch(item) is None]
    if invalid_capability_ids:
        raise TypedAdvisorEscalationError(
            "ADVISOR_RESPONSE_CAPABILITY_ID_INVALID",
            ",".join(invalid_capability_ids[:4]),
        )
    risks = _bounded_string_list(data.get("risks"), limit=MAX_ADVICE_ITEMS)
    raw_confidence = data.get("confidence")
    if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, (int, float)):
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_CONFIDENCE_INVALID")
    confidence = float(raw_confidence)
    if not math.isfinite(confidence) or confidence < 0.0 or confidence > 1.0:
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_CONFIDENCE_INVALID")
    needs_clarification = data.get("needs_clarification")
    if not isinstance(needs_clarification, bool):
        raise TypedAdvisorEscalationError("ADVISOR_RESPONSE_CLARIFICATION_FLAG_INVALID")
    return {
        "schema": TYPED_ADVISOR_RESPONSE_SCHEMA,
        "summary": summary,
        "recommendations": list(recommendations),
        "suggested_capability_ids": list(dict.fromkeys(suggested)),
        "risks": list(risks),
        "confidence": confidence,
        "needs_clarification": needs_clarification,
    }


@dataclass(frozen=True, slots=True)
class TypedAdvisorEscalationResult:
    ok: bool
    escalated: bool = False
    root_goal_id: str = ""
    trigger: str = ""
    consultation_index: int = 0
    max_consultations: int = DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL
    request_id: str = ""
    request_sha256: str = ""
    response_sha256: str = ""
    provider_id: str = ""
    model_id: str = ""
    provider_elapsed_ms: int = 0
    provider_timeout_ms: int = 0
    response: Mapping[str, Any] = field(default_factory=dict)
    advisory_context: Mapping[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""
    schema: str = TYPED_ADVISOR_RESULT_SCHEMA
    contract: str = TYPED_ADVISOR_CONTRACT

    @property
    def needs_clarification(self) -> bool:
        return bool(self.response.get("needs_clarification", False))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "escalated": bool(self.escalated),
            "root_goal_id": self.root_goal_id,
            "trigger": self.trigger,
            "consultation_index": int(self.consultation_index),
            "max_consultations": int(self.max_consultations),
            "request_id": self.request_id,
            "request_sha256": self.request_sha256,
            "response_sha256": self.response_sha256,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "provider_elapsed_ms": int(self.provider_elapsed_ms),
            "provider_timeout_ms": int(self.provider_timeout_ms),
            "response": deepcopy(dict(self.response)),
            "advisory_context": deepcopy(dict(self.advisory_context)),
            "needs_clarification": self.needs_clarification,
            "error_code": self.error_code,
            "detail": self.detail,
            "advisory_only": True,
            "blueprint_mutated": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "dispatch_authority": False,
            "input_authority": False,
            "shell_enabled": False,
            "memory_write": False,
            "provider_direct_execution": False,
            "raw_goal_text_persisted": False,
        }


class AdvisorConsultationBudget:
    """Small process-local root-goal budget; it is not an execution queue."""

    def __init__(
        self,
        *,
        max_per_root_goal: int = DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL,
        retention: int = DEFAULT_BUDGET_RETENTION,
    ) -> None:
        max_value = int(max_per_root_goal)
        if max_value < 1 or max_value > MAX_CONSULTATIONS_PER_ROOT_GOAL:
            raise TypedAdvisorEscalationError("ADVISOR_CONSULTATION_BUDGET_INVALID")
        self._max = max_value
        self._retention = max(1, min(4096, int(retention)))
        self._counts: OrderedDict[str, int] = OrderedDict()
        self._lock = threading.RLock()

    @property
    def max_per_root_goal(self) -> int:
        return self._max

    def reserve(self, root_goal_id: str, *, max_allowed: int | None = None) -> int:
        goal_id = _stable_text(root_goal_id)
        if not goal_id:
            raise TypedAdvisorEscalationError("ADVISOR_ROOT_GOAL_ID_REQUIRED")
        effective_max = self._max if max_allowed is None else min(self._max, int(max_allowed))
        if effective_max < 1 or effective_max > MAX_CONSULTATIONS_PER_ROOT_GOAL:
            raise TypedAdvisorEscalationError("ADVISOR_CONSULTATION_BUDGET_INVALID")
        with self._lock:
            count = int(self._counts.get(goal_id, 0))
            if count >= effective_max:
                return 0
            count += 1
            self._counts[goal_id] = count
            self._counts.move_to_end(goal_id)
            while len(self._counts) > self._retention:
                self._counts.popitem(last=False)
            return count

    def used(self, root_goal_id: str) -> int:
        with self._lock:
            return int(self._counts.get(_stable_text(root_goal_id), 0))

    def health(self) -> dict[str, Any]:
        with self._lock:
            tracked = len(self._counts)
        return {
            "schema": TYPED_ADVISOR_BUDGET_SCHEMA,
            "max_per_root_goal": int(self._max),
            "tracked_root_goals": tracked,
            "retention": int(self._retention),
            "hidden_queue": False,
            "durable_execution_state": False,
            "execution_authority": False,
        }


def consultation_trigger_for_replanning_terminal(terminal_reason: str) -> str:
    reason = _stable_text(terminal_reason).upper()
    if reason == "NO_PROGRESS":
        return TRIGGER_REPLANNING_NO_PROGRESS
    if reason == "CYCLE_DETECTED":
        return TRIGGER_REPLANNING_CYCLE
    if reason == "BUDGET_EXHAUSTED":
        return TRIGGER_REPLANNING_BUDGET_EXHAUSTED
    return TRIGGER_CAPABILITY_GAP


def consult_typed_advisor(
    *,
    root_goal_id: str,
    goal_text: str,
    locale: str,
    trigger: str,
    current_plan_id: str,
    current_candidate: Mapping[str, Any],
    gaps: Iterable[CapabilityGap],
    catalog: CapabilityCatalogSnapshot,
    provider: ConstrainedGoalModelProvider | None,
    provider_id: str,
    model_id: str,
    timeout_ms: int = DEFAULT_ADVISOR_TIMEOUT_MS,
    consultation_budget: AdvisorConsultationBudget | None = None,
    max_consultations: int = DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL,
    prior_replanning_summary: Mapping[str, Any] | None = None,
) -> TypedAdvisorEscalationResult:
    root_goal_id = _stable_text(root_goal_id)
    trigger = _stable_text(trigger).upper()
    provider_id = _stable_text(provider_id)
    model_id = _stable_text(model_id)
    locale = _stable_text(locale)
    normalized_goal = " ".join(str(goal_text or "").strip().split())
    timeout_ms = int(timeout_ms or 0)
    max_consultations = int(max_consultations or 0)
    if max_consultations < 1 or max_consultations > MAX_CONSULTATIONS_PER_ROOT_GOAL:
        max_consultations = 0
    budget = consultation_budget or AdvisorConsultationBudget(
        max_per_root_goal=(max_consultations or DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL)
    )

    def failed(
        code: str,
        detail: str = "",
        *,
        index: int = 0,
        request_id_value: str = "",
        request_sha_value: str = "",
        provider_elapsed_value: int = 0,
    ) -> TypedAdvisorEscalationResult:
        return TypedAdvisorEscalationResult(
            ok=False,
            escalated=bool(index),
            root_goal_id=root_goal_id,
            trigger=trigger,
            consultation_index=index,
            max_consultations=(max_consultations or budget.max_per_root_goal),
            request_id=_stable_text(request_id_value),
            request_sha256=_stable_text(request_sha_value),
            provider_id=provider_id,
            model_id=model_id,
            provider_elapsed_ms=max(0, int(provider_elapsed_value or 0)),
            provider_timeout_ms=timeout_ms,
            error_code=code,
            detail=_bounded_text(detail, 1800),
        )

    if not root_goal_id or not normalized_goal or not locale:
        return failed("ADVISOR_REQUEST_GOAL_CONTEXT_INVALID")
    if trigger not in ADVISOR_TRIGGERS:
        return failed("ADVISOR_TRIGGER_INVALID", trigger)
    if timeout_ms < 1 or timeout_ms > MAX_ADVISOR_TIMEOUT_MS:
        return failed("ADVISOR_TIMEOUT_INVALID")
    if max_consultations < 1 or max_consultations > MAX_CONSULTATIONS_PER_ROOT_GOAL:
        return failed("ADVISOR_CONSULTATION_BUDGET_INVALID")
    gap_items = tuple(gaps)
    if not gap_items and trigger in {
        TRIGGER_CAPABILITY_GAP,
        TRIGGER_REPLANNING_NO_PROGRESS,
        TRIGGER_REPLANNING_CYCLE,
        TRIGGER_REPLANNING_BUDGET_EXHAUSTED,
    }:
        return failed("ADVISOR_CAPABILITY_GAP_EVIDENCE_REQUIRED")
    if provider is None or not provider_id or not model_id:
        return failed("ADVISOR_PROVIDER_UNAVAILABLE")

    consultation_index = budget.reserve(root_goal_id, max_allowed=max_consultations)
    if consultation_index <= 0:
        return failed("ADVISOR_CONSULTATION_BUDGET_EXHAUSTED")

    prior = dict(prior_replanning_summary or {})
    safe_prior = {
        "terminal_reason": _stable_text(prior.get("terminal_reason")),
        "revisions_used": int(prior.get("revisions_used", 0) or 0),
        "revision_ids": [
            _bounded_text(item, 160)
            for item in list(prior.get("revision_ids", []) or [])[:8]
            if _bounded_text(item, 160)
        ],
        "remaining_gap_codes": [
            _bounded_text(item, 160)
            for item in list(prior.get("remaining_gap_codes", []) or [])[:16]
            if _bounded_text(item, 160)
        ],
    }
    request_id = _stable_id(
        "typed_advisor_consultation",
        {
            "root_goal_id": root_goal_id,
            "trigger": trigger,
            "consultation_index": consultation_index,
            "current_plan_id": _stable_text(current_plan_id),
            "candidate_sha256": _sha256_payload(_candidate_projection(current_candidate)),
            "gap_signature": [(item.requirement_id, item.code, item.detail) for item in gap_items],
            "catalog_revision": catalog.catalog_revision,
            "provider_id": provider_id,
            "model_id": model_id,
        },
    )
    request = {
        "schema": TYPED_ADVISOR_REQUEST_SCHEMA,
        "request_id": request_id,
        "provider_id": provider_id,
        "model_id": model_id,
        "timeout_ms": timeout_ms,
        "root_goal": {
            "goal_id": root_goal_id,
            "text": normalized_goal,
            "locale": locale,
        },
        "problem": {
            "trigger": trigger,
            "current_plan_id": _stable_text(current_plan_id),
            "current_candidate": _candidate_projection(current_candidate),
            "capability_gaps": [item.to_dict() for item in gap_items],
            "prior_replanning": safe_prior,
        },
        "catalog": _catalog_projection(catalog),
        "consultation": {
            "index": consultation_index,
            "max_for_root_goal": max_consultations,
            "recursive_consultation_allowed": False,
        },
        "response_schema": advisor_response_schema(),
        "privacy": {
            "api_keys_included": False,
            "cookies_included": False,
            "complete_filesystem_included": False,
            "private_chat_history_included": False,
            "strategy_memory_repository_included": False,
            "raw_blueprint_files_included": False,
            "source_paths_included": False,
        },
        "authority": {
            "advisory_only": True,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "memory_write": False,
            "direct_execution": False,
            "tool_calls": False,
        },
    }
    request_sha = _sha256_payload(request)
    provider_result, elapsed_ms, timed_out, exception = _invoke_provider_bounded(provider, request, timeout_ms)
    if timed_out:
        return failed(
            "ADVISOR_PROVIDER_TIMEOUT",
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )
    if exception is not None:
        return failed(
            "ADVISOR_PROVIDER_EXCEPTION",
            f"{type(exception).__name__}: {exception}",
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )
    if not isinstance(provider_result, ConstrainedGoalModelProviderResult):
        return failed(
            "ADVISOR_PROVIDER_RESULT_TYPE_INVALID",
            type(provider_result).__name__,
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )
    if (
        provider_result.provider_id != provider_id
        or provider_result.model_id != model_id
        or provider_result.request_id != request_id
    ):
        return failed(
            "ADVISOR_PROVIDER_IDENTITY_MISMATCH",
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )
    if not provider_result.ok:
        return failed(
            provider_result.error_code or "ADVISOR_PROVIDER_REJECTED",
            provider_result.detail,
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )
    if not provider_result.schema_constrained or provider_result.candidate_count != 1:
        return failed(
            "ADVISOR_PROVIDER_SCHEMA_ATTESTATION_INVALID",
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )
    if provider_result.finish_reason != "schema_complete":
        return failed(
            "ADVISOR_PROVIDER_FINISH_REASON_INVALID",
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )
    if provider_result.tool_call_count != 0 or provider_result.direct_execution or provider_result.side_effect_performed:
        return failed(
            "ADVISOR_PROVIDER_AUTHORITY_VIOLATION",
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )
    try:
        response = _strict_response(provider_result.candidate)
    except TypedAdvisorEscalationError as exc:
        return failed(
            exc.code,
            exc.detail,
            index=consultation_index,
            request_id_value=request_id,
            request_sha_value=request_sha,
            provider_elapsed_value=elapsed_ms,
        )

    response_sha = _sha256_payload(response)
    context = {
        "schema": TYPED_ADVISOR_CONTEXT_SCHEMA,
        "contract": TYPED_ADVISOR_CONTRACT,
        "root_goal_id": root_goal_id,
        "trigger": trigger,
        "consultation_index": consultation_index,
        "request_id": request_id,
        "request_sha256": request_sha,
        "response_sha256": response_sha,
        "provider_id": provider_id,
        "model_id": model_id,
        "summary": response["summary"],
        "recommendations": list(response["recommendations"]),
        "suggested_capability_ids": list(response["suggested_capability_ids"]),
        "risks": list(response["risks"]),
        "confidence": float(response["confidence"]),
        "needs_clarification": bool(response["needs_clarification"]),
        "authority": {
            "advisory_only": True,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "memory_write": False,
            "direct_execution": False,
            "tool_calls": False,
        },
    }
    return TypedAdvisorEscalationResult(
        ok=True,
        escalated=True,
        root_goal_id=root_goal_id,
        trigger=trigger,
        consultation_index=consultation_index,
        max_consultations=max_consultations,
        request_id=request_id,
        request_sha256=request_sha,
        response_sha256=response_sha,
        provider_id=provider_id,
        model_id=model_id,
        provider_elapsed_ms=int(elapsed_ms or 0),
        provider_timeout_ms=timeout_ms,
        response=response,
        advisory_context=context,
    )


__all__ = [
    "TYPED_ADVISOR_REQUEST_SCHEMA",
    "TYPED_ADVISOR_RESPONSE_SCHEMA",
    "TYPED_ADVISOR_CONTEXT_SCHEMA",
    "TYPED_ADVISOR_RESULT_SCHEMA",
    "TYPED_ADVISOR_CONTRACT",
    "TRIGGER_CAPABILITY_GAP",
    "TRIGGER_REPLANNING_NO_PROGRESS",
    "TRIGGER_REPLANNING_CYCLE",
    "TRIGGER_REPLANNING_BUDGET_EXHAUSTED",
    "TRIGGER_VERIFIED_NO_PROGRESS",
    "TRIGGER_LOW_CONFIDENCE",
    "DEFAULT_ADVISOR_TIMEOUT_MS",
    "DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL",
    "MAX_CONSULTATIONS_PER_ROOT_GOAL",
    "TypedAdvisorEscalationError",
    "TypedAdvisorEscalationResult",
    "AdvisorConsultationBudget",
    "advisor_response_schema",
    "validate_advisor_summary_enum",
    "consultation_trigger_for_replanning_terminal",
    "consult_typed_advisor",
]
