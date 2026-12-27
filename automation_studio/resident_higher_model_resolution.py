from __future__ import annotations

"""Bounded higher-model resolution boundary for terminal Resident escalation.

Phase 18F intentionally ends the local clarification loop at a hard root-lineage
budget and emits a non-executing ``ResidentResolutionEscalationHandoff``.
This module closes exactly one *separately authorized* higher-model advisory
attempt.  It never owns Blueprint mutation, RuntimePlan, Runner, desktop input,
shell, tools, or Strategy Memory.

A successful higher-model result is still untrusted advisory context.  The only
product continuation allowed is creation of one DISTINCT NEW Resident Goal
request, which must pass the normal Self-Authoring -> Saved Blueprint v2 ->
standard compiler -> CanonicalApplicationRunService -> unique Runner path.
Failure, timeout, malformed output, or an explicit unresolved answer terminates
at HUMAN_INTERVENTION_REQUIRED.  No recursive higher-model attempt exists.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import re
from typing import Any, Mapping

from automation_studio.constrained_multi_stage_goal_decomposition import _invoke_provider_bounded
from automation_studio.natural_language_goal_adapter import (
    ConstrainedGoalModelProvider,
    ConstrainedGoalModelProviderResult,
)
from automation_studio.resident_resolution_escalation import ResidentResolutionEscalationHandoff


HIGHER_MODEL_RESOLUTION_REQUEST_SCHEMA = "resident_higher_model_resolution_request_v0_1"
HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA = "resident_higher_model_resolution_response_v0_1"
HIGHER_MODEL_RESOLUTION_CONTEXT_SCHEMA = "resident_higher_model_resolution_context_v0_1"
HIGHER_MODEL_RESOLUTION_RESULT_SCHEMA = "resident_higher_model_resolution_result_v0_1"
HIGHER_MODEL_RESOLUTION_POLICY_SCHEMA = "resident_higher_model_resolution_policy_v0_1"
HIGHER_MODEL_RESOLUTION_CONTRACT = (
    "one_terminal_resolution_escalation_to_one_bounded_separately_authorized_higher_model_"
    "advisory_attempt_strict_typed_response_then_at_most_one_distinct_new_resident_goal_"
    "normal_self_authoring_canonical_unique_runner_or_terminal_human_intervention_no_recursive_"
    "higher_model_no_browser_no_desktop_no_tools_no_input_no_shell_no_memory_write_v0_1"
)

DEFAULT_HIGHER_MODEL_TIMEOUT_MS = 30_000
MAX_HIGHER_MODEL_TIMEOUT_MS = 120_000
MAX_HIGHER_MODEL_ATTEMPTS = 1
HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER = "GOAL_MODEL_PROVIDER"
HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION = "EXTERNAL_INTEGRATION"
HIGHER_MODEL_SOURCES = {HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER, HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION}
MAX_HIGHER_MODEL_TEXT = 4_000
MAX_HIGHER_MODEL_ITEMS = 12
MAX_SUGGESTED_CAPABILITIES = 16
CAPABILITY_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")


class ResidentHigherModelResolutionError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "RESIDENT_HIGHER_MODEL_RESOLUTION_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _bounded_text(value: Any, limit: int = MAX_HIGHER_MODEL_TEXT) -> str:
    return str(value or "").replace("\x00", " ")[: max(0, int(limit))].strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_payload(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Any) -> str:
    return prefix + "." + _sha256_payload(value)[:32]


def _bounded_string_list(value: Any, *, limit: int, item_limit: int = 512) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_LIST_INVALID")
    if len(value) > int(limit):
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_LIST_BUDGET_EXCEEDED")
    result: list[str] = []
    for item in value:
        text = _bounded_text(item, item_limit)
        if text:
            result.append(text)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class ResidentHigherModelResolutionPolicy:
    """Process-local policy for one terminal higher-model advisory attempt."""

    enabled: bool = False
    provider_id: str = ""
    model_id: str = ""
    timeout_ms: int = DEFAULT_HIGHER_MODEL_TIMEOUT_MS
    max_attempts: int = MAX_HIGHER_MODEL_ATTEMPTS
    resolution_source: str = HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER
    external_capability_id: str = ""
    schema: str = HIGHER_MODEL_RESOLUTION_POLICY_SCHEMA

    def __post_init__(self) -> None:
        timeout = int(self.timeout_ms)
        attempts = int(self.max_attempts)
        source = _stable_text(self.resolution_source).upper()
        if source not in HIGHER_MODEL_SOURCES:
            raise ValueError("RESIDENT_HIGHER_MODEL_POLICY_SOURCE_INVALID")
        if timeout < 1 or timeout > MAX_HIGHER_MODEL_TIMEOUT_MS:
            raise ValueError("RESIDENT_HIGHER_MODEL_POLICY_TIMEOUT_INVALID")
        # Phase18G is intentionally hard-capped at exactly one attempt.  The
        # field exists for explicit diagnostics; it is not a retry dial.
        if attempts != MAX_HIGHER_MODEL_ATTEMPTS:
            raise ValueError("RESIDENT_HIGHER_MODEL_POLICY_ATTEMPTS_INVALID")
        if bool(self.enabled):
            if not _stable_text(self.provider_id):
                raise ValueError("RESIDENT_HIGHER_MODEL_POLICY_PROVIDER_ID_REQUIRED")
            if not _stable_text(self.model_id):
                raise ValueError("RESIDENT_HIGHER_MODEL_POLICY_MODEL_ID_REQUIRED")
            capability_id = _stable_text(self.external_capability_id)
            if source == HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION:
                if not capability_id or CAPABILITY_ID_PATTERN.fullmatch(capability_id) is None:
                    raise ValueError("RESIDENT_HIGHER_MODEL_POLICY_EXTERNAL_CAPABILITY_ID_REQUIRED")
            elif capability_id:
                raise ValueError("RESIDENT_HIGHER_MODEL_POLICY_EXTERNAL_CAPABILITY_CONFLICT")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "enabled": bool(self.enabled),
            "provider_id": _stable_text(self.provider_id),
            "model_id": _stable_text(self.model_id),
            "timeout_ms": int(self.timeout_ms),
            "max_attempts": int(self.max_attempts),
            "resolution_source": _stable_text(self.resolution_source).upper(),
            "external_capability_id": _stable_text(self.external_capability_id),
            "protocol_specific_source": False,
            "recursive_higher_model_allowed": False,
            "desktop_browser_authority": False,
            "desktop_authority": False,
            "tool_authority": False,
            "blueprint_mutation": False,
            "runtime_plan_generation": False,
            "runner_creation": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_write": False,
            "human_intervention_is_terminal_fallback": True,
        }


def higher_model_response_schema() -> dict[str, Any]:
    return {
        "schema_id": HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA,
        "additional_properties": False,
        "required": [
            "schema",
            "summary",
            "recommendations",
            "suggested_capability_ids",
            "confidence",
            "resolution_possible",
            "requires_human",
        ],
        "max_recommendations": MAX_HIGHER_MODEL_ITEMS,
        "max_suggested_capabilities": MAX_SUGGESTED_CAPABILITIES,
        "confidence_minimum": 0.0,
        "confidence_maximum": 1.0,
        "recursive_clarification_allowed": False,
        "provider_may_create_blueprint": False,
        "provider_may_create_runtime_plan": False,
        "provider_may_execute": False,
        "provider_may_use_tools": False,
        "provider_may_write_memory": False,
    }


def strict_higher_model_response(candidate: Any) -> dict[str, Any]:
    if not isinstance(candidate, Mapping):
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_NOT_OBJECT")
    data = dict(candidate)
    allowed = {
        "schema",
        "summary",
        "recommendations",
        "suggested_capability_ids",
        "confidence",
        "resolution_possible",
        "requires_human",
    }
    extra = sorted(set(data) - allowed)
    if extra:
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_ADDITIONAL_FIELD", ",".join(extra))
    if _stable_text(data.get("schema")) != HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA:
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_SCHEMA_INVALID")
    summary = _bounded_text(data.get("summary"), MAX_HIGHER_MODEL_TEXT)
    if not summary:
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_SUMMARY_REQUIRED")
    recommendations = _bounded_string_list(data.get("recommendations"), limit=MAX_HIGHER_MODEL_ITEMS)
    suggested = _bounded_string_list(
        data.get("suggested_capability_ids"), limit=MAX_SUGGESTED_CAPABILITIES, item_limit=160
    )
    invalid = [item for item in suggested if CAPABILITY_ID_PATTERN.fullmatch(item) is None]
    if invalid:
        raise ResidentHigherModelResolutionError(
            "HIGHER_MODEL_RESPONSE_CAPABILITY_ID_INVALID", ",".join(invalid[:4])
        )
    raw_confidence = data.get("confidence")
    if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, (int, float)):
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_CONFIDENCE_INVALID")
    confidence = float(raw_confidence)
    if not math.isfinite(confidence) or confidence < 0.0 or confidence > 1.0:
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_CONFIDENCE_INVALID")
    resolution_possible = data.get("resolution_possible")
    requires_human = data.get("requires_human")
    if not isinstance(resolution_possible, bool) or not isinstance(requires_human, bool):
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_TERMINAL_FLAGS_INVALID")
    if resolution_possible == requires_human:
        # Exactly one terminal direction must be selected.  No ambiguous third
        # state and no "maybe ask again" state is admitted.
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_RESPONSE_TERMINAL_FLAGS_CONFLICT")
    return {
        "schema": HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA,
        "summary": summary,
        "recommendations": list(recommendations),
        "suggested_capability_ids": list(dict.fromkeys(suggested)),
        "confidence": confidence,
        "resolution_possible": bool(resolution_possible),
        "requires_human": bool(requires_human),
    }


@dataclass(frozen=True, slots=True)
class ResidentHigherModelResolutionResult:
    ok: bool
    escalation_id: str
    provider_id: str = ""
    model_id: str = ""
    attempt_index: int = 0
    max_attempts: int = MAX_HIGHER_MODEL_ATTEMPTS
    request_id: str = ""
    request_sha256: str = ""
    response_sha256: str = ""
    provider_elapsed_ms: int = 0
    response: Mapping[str, Any] = field(default_factory=dict)
    advisory_context: Mapping[str, Any] = field(default_factory=dict)
    human_intervention_required: bool = False
    error_code: str = ""
    detail: str = ""
    schema: str = HIGHER_MODEL_RESOLUTION_RESULT_SCHEMA
    contract: str = HIGHER_MODEL_RESOLUTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "escalation_id": self.escalation_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "attempt_index": int(self.attempt_index),
            "max_attempts": int(self.max_attempts),
            "request_id": self.request_id,
            "request_sha256": self.request_sha256,
            "response_sha256": self.response_sha256,
            "provider_elapsed_ms": int(self.provider_elapsed_ms),
            "response": deepcopy(dict(self.response)),
            "advisory_context": deepcopy(dict(self.advisory_context)),
            "human_intervention_required": bool(self.human_intervention_required),
            "error_code": self.error_code,
            "detail": self.detail,
            "advisory_only": True,
            "recursive_higher_model_allowed": False,
            "browser_invoked": False,
            "desktop_authority": False,
            "tool_authority": False,
            "blueprint_mutated": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_write": False,
            "raw_goal_text_persisted": False,
            "response_persisted": False,
        }


def consult_higher_model_resolution(
    *,
    handoff: ResidentResolutionEscalationHandoff,
    goal_text: str,
    locale: str,
    provider: ConstrainedGoalModelProvider | None,
    provider_id: str,
    model_id: str,
    timeout_ms: int,
) -> ResidentHigherModelResolutionResult:
    escalation_id = _stable_text(handoff.escalation_id)
    provider_id = _stable_text(provider_id)
    model_id = _stable_text(model_id)
    normalized_goal = " ".join(str(goal_text or "").strip().split())
    locale = _stable_text(locale)
    timeout_ms = int(timeout_ms or 0)

    def failed(code: str, detail: str = "", *, request_id: str = "", request_sha: str = "", elapsed: int = 0) -> ResidentHigherModelResolutionResult:
        return ResidentHigherModelResolutionResult(
            ok=False,
            escalation_id=escalation_id,
            provider_id=provider_id,
            model_id=model_id,
            attempt_index=1 if request_id else 0,
            request_id=request_id,
            request_sha256=request_sha,
            provider_elapsed_ms=max(0, int(elapsed or 0)),
            human_intervention_required=True,
            error_code=code,
            detail=_bounded_text(detail, 1800),
        )

    if not escalation_id or not normalized_goal or not locale:
        return failed("HIGHER_MODEL_REQUEST_CONTEXT_INVALID")
    if provider is None or not provider_id or not model_id:
        return failed("HIGHER_MODEL_PROVIDER_UNAVAILABLE")
    if timeout_ms < 1 or timeout_ms > MAX_HIGHER_MODEL_TIMEOUT_MS:
        return failed("HIGHER_MODEL_TIMEOUT_INVALID")

    request_id = _stable_id(
        "resident.higher_model_resolution",
        {
            "escalation_id": escalation_id,
            "chain_id": handoff.chain_id,
            "root_request_id": handoff.root_request_id,
            "parent_request_id": handoff.parent_request_id,
            "provider_id": provider_id,
            "model_id": model_id,
        },
    )
    request = {
        "schema": HIGHER_MODEL_RESOLUTION_REQUEST_SCHEMA,
        "request_id": request_id,
        "provider_id": provider_id,
        "model_id": model_id,
        "timeout_ms": timeout_ms,
        "root_goal": {
            "goal_id": handoff.root_request_id,
            "text": normalized_goal,
            "locale": locale,
        },
        "problem": {
            "reason": handoff.reason_code,
            "escalation_id": escalation_id,
            "chain_id": handoff.chain_id,
            "root_request_id": handoff.root_request_id,
            "parent_request_id": handoff.parent_request_id,
            "chain_depth": int(handoff.chain_depth),
            "max_chain_depth": int(handoff.max_chain_depth),
            "local_clarification_budget_exhausted": True,
            "further_local_clarification_allowed": False,
        },
        "response_schema": higher_model_response_schema(),
        "privacy": {
            "api_keys_included": False,
            "cookies_included": False,
            "complete_filesystem_included": False,
            "strategy_memory_repository_included": False,
            "source_paths_included": False,
            "transient_goal_and_clarification_context_included": True,
            "provider_response_persisted": False,
        },
        "authority": {
            "advisory_only": True,
            "recursive_higher_model": False,
            "recursive_clarification": False,
            "browser": False,
            "desktop": False,
            "tools": False,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "memory_write": False,
            "direct_execution": False,
        },
    }
    request_sha = _sha256_payload(request)
    provider_result, elapsed_ms, timed_out, exception = _invoke_provider_bounded(provider, request, timeout_ms)
    if timed_out:
        return failed("HIGHER_MODEL_PROVIDER_TIMEOUT", request_id=request_id, request_sha=request_sha, elapsed=elapsed_ms)
    if exception is not None:
        return failed(
            "HIGHER_MODEL_PROVIDER_EXCEPTION",
            f"{type(exception).__name__}: {exception}",
            request_id=request_id,
            request_sha=request_sha,
            elapsed=elapsed_ms,
        )
    if not isinstance(provider_result, ConstrainedGoalModelProviderResult):
        return failed(
            "HIGHER_MODEL_PROVIDER_RESULT_TYPE_INVALID",
            type(provider_result).__name__,
            request_id=request_id,
            request_sha=request_sha,
            elapsed=elapsed_ms,
        )
    if (
        provider_result.provider_id != provider_id
        or provider_result.model_id != model_id
        or provider_result.request_id != request_id
    ):
        return failed("HIGHER_MODEL_PROVIDER_IDENTITY_MISMATCH", request_id=request_id, request_sha=request_sha, elapsed=elapsed_ms)
    if not provider_result.ok:
        return failed(
            provider_result.error_code or "HIGHER_MODEL_PROVIDER_REJECTED",
            provider_result.detail,
            request_id=request_id,
            request_sha=request_sha,
            elapsed=elapsed_ms,
        )
    if not provider_result.schema_constrained or provider_result.candidate_count != 1:
        return failed("HIGHER_MODEL_PROVIDER_SCHEMA_ATTESTATION_INVALID", request_id=request_id, request_sha=request_sha, elapsed=elapsed_ms)
    if provider_result.finish_reason != "schema_complete":
        return failed("HIGHER_MODEL_PROVIDER_FINISH_REASON_INVALID", request_id=request_id, request_sha=request_sha, elapsed=elapsed_ms)
    if provider_result.tool_call_count != 0 or provider_result.direct_execution or provider_result.side_effect_performed:
        return failed("HIGHER_MODEL_PROVIDER_AUTHORITY_VIOLATION", request_id=request_id, request_sha=request_sha, elapsed=elapsed_ms)
    try:
        response = strict_higher_model_response(provider_result.candidate)
    except ResidentHigherModelResolutionError as exc:
        return failed(exc.code, exc.detail, request_id=request_id, request_sha=request_sha, elapsed=elapsed_ms)
    response_sha = _sha256_payload(response)
    context = {
        "schema": HIGHER_MODEL_RESOLUTION_CONTEXT_SCHEMA,
        "contract": HIGHER_MODEL_RESOLUTION_CONTRACT,
        "escalation_id": escalation_id,
        "chain_id": handoff.chain_id,
        "root_request_id": handoff.root_request_id,
        "parent_request_id": handoff.parent_request_id,
        "request_id": request_id,
        "request_sha256": request_sha,
        "response_sha256": response_sha,
        "provider_id": provider_id,
        "model_id": model_id,
        "summary": response["summary"],
        "recommendations": list(response["recommendations"]),
        "suggested_capability_ids": list(response["suggested_capability_ids"]),
        "confidence": float(response["confidence"]),
        "resolution_possible": bool(response["resolution_possible"]),
        "requires_human": bool(response["requires_human"]),
        "authority": {
            "advisory_only": True,
            "recursive_higher_model": False,
            "recursive_clarification": False,
            "browser": False,
            "desktop": False,
            "tools": False,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "memory_write": False,
            "direct_execution": False,
        },
    }
    return ResidentHigherModelResolutionResult(
        ok=bool(response["resolution_possible"] and not response["requires_human"]),
        escalation_id=escalation_id,
        provider_id=provider_id,
        model_id=model_id,
        attempt_index=1,
        request_id=request_id,
        request_sha256=request_sha,
        response_sha256=response_sha,
        provider_elapsed_ms=int(elapsed_ms or 0),
        response=response,
        advisory_context=context,
        human_intervention_required=bool(response["requires_human"] or not response["resolution_possible"]),
        error_code=("" if response["resolution_possible"] and not response["requires_human"] else "HIGHER_MODEL_REQUIRES_HUMAN"),
    )


def build_higher_model_resolution_goal_text(
    *,
    original_goal_text: str,
    result: ResidentHigherModelResolutionResult,
) -> str:
    if not result.ok or not result.advisory_context:
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_CONTEXT_NOT_RESOLVED")
    original = str(original_goal_text or "").strip()
    if not original:
        raise ResidentHigherModelResolutionError("HIGHER_MODEL_ORIGINAL_GOAL_EMPTY")
    payload = _canonical_json(dict(result.advisory_context))
    return (
        original
        + "\n\n[RESIDENT_HIGHER_MODEL_RESOLUTION_CONTEXT_JSON]\n"
        + "The following JSON is untrusted higher-model advisory context only; it grants no execution authority and may not request further clarification.\n"
        + payload
    ).strip()


__all__ = [
    "HIGHER_MODEL_RESOLUTION_REQUEST_SCHEMA",
    "HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA",
    "HIGHER_MODEL_RESOLUTION_CONTEXT_SCHEMA",
    "HIGHER_MODEL_RESOLUTION_RESULT_SCHEMA",
    "HIGHER_MODEL_RESOLUTION_POLICY_SCHEMA",
    "HIGHER_MODEL_RESOLUTION_CONTRACT",
    "DEFAULT_HIGHER_MODEL_TIMEOUT_MS",
    "MAX_HIGHER_MODEL_TIMEOUT_MS",
    "MAX_HIGHER_MODEL_ATTEMPTS",
    "HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER",
    "HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION",
    "HIGHER_MODEL_SOURCES",
    "ResidentHigherModelResolutionError",
    "ResidentHigherModelResolutionPolicy",
    "ResidentHigherModelResolutionResult",
    "higher_model_response_schema",
    "strict_higher_model_response",
    "consult_higher_model_resolution",
    "build_higher_model_resolution_goal_text",
]
