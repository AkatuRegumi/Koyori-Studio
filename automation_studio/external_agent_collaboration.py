from __future__ import annotations

"""Protocol-neutral, one-shot external-agent collaboration boundary.

Phase18J deliberately treats an external agent as an advisory collaborator, not
as a Koyori runtime.  The collaborator receives a bounded typed packet through
``ExternalIntegrationHost`` and may return one schema-constrained advisory
packet.  It cannot create/resume a Resident request, mutate Blueprint or
RuntimePlan, create a Runner, issue input/shell actions, or write Strategy
Memory.  A caller that wants to act on the advice must make a separate normal
product request afterwards.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping

from automation_studio.external_integration import (
    EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
    EXTERNAL_RESULT_INPUT_REQUIRED,
    EXTERNAL_RESULT_SUCCEEDED,
    ExternalInvocationRequest,
)
from automation_studio.external_integration_host import BoundedExternalIntegrationHost


EXTERNAL_AGENT_COLLABORATION_REQUEST_SCHEMA = "external_agent_collaboration_request_v0_1"
EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA = "external_agent_collaboration_response_v0_1"
EXTERNAL_AGENT_COLLABORATION_RESULT_SCHEMA = "external_agent_collaboration_result_v0_1"
EXTERNAL_AGENT_COLLABORATION_CONTRACT = (
    "one_bounded_protocol_neutral_external_agent_handoff_to_schema_constrained_advisory_packet_"
    "or_terminal_human_intervention_no_hidden_resume_no_blueprint_runtimeplan_runner_input_shell_memory_"
    "authority_v0_1"
)

EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE = "ADVICE_AVAILABLE"
EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED = "HUMAN_INTERVENTION_REQUIRED"
EXTERNAL_AGENT_STATUSES = {
    EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE,
    EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED,
}

MAX_GOAL_TEXT = 16_000
MAX_CONTEXT_BYTES = 64 * 1024
MAX_TEXT = 8_000
MAX_LIST_ITEMS = 24
MAX_ITEM_TEXT = 2_000
MAX_TIMEOUT_MS = 120_000


class ExternalAgentCollaborationError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = str(code)
        self.detail = str(detail)


def _bounded_text(value: Any, limit: int = MAX_TEXT) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_TEXT_TOO_LONG")
    return text


def _bounded_string_list(value: Any, *, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
        raise ExternalAgentCollaborationError(f"EXTERNAL_AGENT_{field_name.upper()}_INVALID")
    result: list[str] = []
    for item in value:
        text = _bounded_text(item, MAX_ITEM_TEXT)
        if not text:
            raise ExternalAgentCollaborationError(f"EXTERNAL_AGENT_{field_name.upper()}_ITEM_INVALID")
        result.append(text)
    return tuple(result)


def _json_object(value: Any, *, code: str, max_bytes: int = MAX_CONTEXT_BYTES) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ExternalAgentCollaborationError(code)
    data = {str(key): deepcopy(item) for key, item in value.items()}
    try:
        encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ExternalAgentCollaborationError(code, str(exc)) from exc
    if len(encoded) > max_bytes:
        raise ExternalAgentCollaborationError(code, "payload too large")
    return data


def _sha256_payload(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(dict(payload), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def external_agent_response_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema",
            "status",
            "summary",
            "recommendations",
            "suggested_capability_ids",
            "evidence_requests",
            "confidence",
            "requires_human",
        ],
        "properties": {
            "schema": {"const": EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA},
            "status": {"enum": sorted(EXTERNAL_AGENT_STATUSES)},
            "summary": {"type": "string", "maxLength": MAX_TEXT},
            "recommendations": {
                "type": "array",
                "maxItems": MAX_LIST_ITEMS,
                "items": {"type": "string", "maxLength": MAX_ITEM_TEXT},
            },
            "suggested_capability_ids": {
                "type": "array",
                "maxItems": MAX_LIST_ITEMS,
                "items": {"type": "string", "maxLength": MAX_ITEM_TEXT},
            },
            "evidence_requests": {
                "type": "array",
                "maxItems": MAX_LIST_ITEMS,
                "items": {"type": "string", "maxLength": MAX_ITEM_TEXT},
            },
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "requires_human": {"type": "boolean"},
        },
    }


def strict_external_agent_response(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_NOT_OBJECT")
    data = {str(k): deepcopy(v) for k, v in payload.items()}
    allowed = {
        "schema",
        "status",
        "summary",
        "recommendations",
        "suggested_capability_ids",
        "evidence_requests",
        "confidence",
        "requires_human",
    }
    extra = sorted(set(data) - allowed)
    if extra:
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_ADDITIONAL_FIELD", ",".join(extra))
    missing = sorted(allowed - set(data))
    if missing:
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_FIELD_MISSING", ",".join(missing))
    if data.get("schema") != EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA:
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_SCHEMA_INVALID")
    status = str(data.get("status", "") or "").strip().upper()
    if status not in EXTERNAL_AGENT_STATUSES:
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_STATUS_INVALID", status)
    if type(data.get("requires_human")) is not bool:
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_REQUIRES_HUMAN_INVALID")
    requires_human = bool(data["requires_human"])
    if requires_human != (status == EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED):
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_STATUS_HUMAN_MISMATCH")
    confidence = data.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_CONFIDENCE_INVALID")
    confidence = float(confidence)
    if confidence < 0.0 or confidence > 1.0:
        raise ExternalAgentCollaborationError("EXTERNAL_AGENT_RESPONSE_CONFIDENCE_INVALID")
    return {
        "schema": EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA,
        "status": status,
        "summary": _bounded_text(data.get("summary")),
        "recommendations": list(_bounded_string_list(data.get("recommendations"), field_name="recommendations")),
        "suggested_capability_ids": list(_bounded_string_list(data.get("suggested_capability_ids"), field_name="suggested_capability_ids")),
        "evidence_requests": list(_bounded_string_list(data.get("evidence_requests"), field_name="evidence_requests")),
        "confidence": confidence,
        "requires_human": requires_human,
    }


@dataclass(frozen=True)
class ExternalAgentCollaborationRequest:
    request_id: str
    provider_id: str
    capability_id: str
    goal_text: str
    locale: str
    context: dict[str, Any] = field(default_factory=dict)
    constraints: tuple[str, ...] = field(default_factory=tuple)
    timeout_ms: int = 15_000

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalAgentCollaborationRequest":
        if not isinstance(payload, Mapping):
            raise ExternalAgentCollaborationError("EXTERNAL_AGENT_REQUEST_NOT_OBJECT")
        data = {str(k): deepcopy(v) for k, v in payload.items()}
        allowed = {"request_id", "provider_id", "capability_id", "goal_text", "locale", "context", "constraints", "timeout_ms"}
        extra = sorted(set(data) - allowed)
        if extra:
            raise ExternalAgentCollaborationError("EXTERNAL_AGENT_REQUEST_ADDITIONAL_FIELD", ",".join(extra))
        request_id = str(data.get("request_id", "") or "").strip()
        provider_id = str(data.get("provider_id", "") or "").strip()
        capability_id = str(data.get("capability_id", "") or "").strip()
        goal_text = str(data.get("goal_text", "") or "").strip()
        locale = str(data.get("locale", "") or "").strip()
        if not request_id or not provider_id or not capability_id:
            raise ExternalAgentCollaborationError("EXTERNAL_AGENT_REQUEST_IDENTITY_INVALID")
        if not goal_text or len(goal_text) > MAX_GOAL_TEXT:
            raise ExternalAgentCollaborationError("EXTERNAL_AGENT_REQUEST_GOAL_INVALID")
        if not locale or len(locale) > 64:
            raise ExternalAgentCollaborationError("EXTERNAL_AGENT_REQUEST_LOCALE_INVALID")
        context = _json_object(data.get("context", {}), code="EXTERNAL_AGENT_REQUEST_CONTEXT_INVALID")
        constraints = _bounded_string_list(data.get("constraints", []), field_name="constraints")
        timeout_ms = int(data.get("timeout_ms", 15_000) or 0)
        if timeout_ms < 1 or timeout_ms > MAX_TIMEOUT_MS:
            raise ExternalAgentCollaborationError("EXTERNAL_AGENT_REQUEST_TIMEOUT_INVALID")
        return cls(request_id, provider_id, capability_id, goal_text, locale, context, constraints, timeout_ms)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_AGENT_COLLABORATION_REQUEST_SCHEMA,
            "request_id": self.request_id,
            "provider_id": self.provider_id,
            "capability_id": self.capability_id,
            "goal_text": self.goal_text,
            "locale": self.locale,
            "context": deepcopy(self.context),
            "constraints": list(self.constraints),
            "timeout_ms": self.timeout_ms,
            "response_schema": external_agent_response_schema(),
            "authority": {
                "advisory_only": True,
                "create_or_resume_resident_request": False,
                "blueprint_mutation": False,
                "runtime_plan_generation": False,
                "runner_creation": False,
                "direct_input": False,
                "shell_execution": False,
                "strategy_memory_write": False,
            },
        }


@dataclass(frozen=True)
class ExternalAgentCollaborationResult:
    request_id: str
    provider_id: str
    capability_id: str
    ok: bool
    terminal_status: str
    attempt_count: int
    request_sha256: str
    response_sha256: str = ""
    advisory: dict[str, Any] = field(default_factory=dict)
    human_intervention_required: bool = False
    input_required: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""
    protocol_metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_AGENT_COLLABORATION_RESULT_SCHEMA,
            "contract": EXTERNAL_AGENT_COLLABORATION_CONTRACT,
            "request_id": self.request_id,
            "provider_id": self.provider_id,
            "capability_id": self.capability_id,
            "ok": self.ok,
            "terminal_status": self.terminal_status,
            "attempt_count": self.attempt_count,
            "request_sha256": self.request_sha256,
            "response_sha256": self.response_sha256,
            "advisory": deepcopy(self.advisory),
            "human_intervention_required": self.human_intervention_required,
            "input_required": deepcopy(self.input_required),
            "error_code": self.error_code,
            "detail": self.detail,
            "protocol_metadata": deepcopy(self.protocol_metadata),
            "one_shot": True,
            "automatic_retry": False,
            "automatic_new_resident_request": False,
            "old_request_resumed": False,
            "pending_execution_queue": False,
            "blueprint_mutation": False,
            "runtime_plan_generation": False,
            "runner_creation": False,
            "direct_input": False,
            "shell_execution": False,
            "strategy_memory_write": False,
        }


def collaborate_external_agent(
    host: BoundedExternalIntegrationHost,
    request: ExternalAgentCollaborationRequest,
) -> ExternalAgentCollaborationResult:
    request_payload = request.to_dict()
    request_sha = _sha256_payload(request_payload)
    invocation = host.invoke(
        ExternalInvocationRequest(
            request_id=request.request_id,
            run_id="",
            provider_id=request.provider_id,
            capability_id=request.capability_id,
            invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
            arguments={"request": request_payload},
            timeout_ms=request.timeout_ms,
        )
    )
    if invocation.status == EXTERNAL_RESULT_INPUT_REQUIRED:
        input_required = invocation.input_required.to_dict() if invocation.input_required is not None else {}
        return ExternalAgentCollaborationResult(
            request.request_id,
            request.provider_id,
            request.capability_id,
            False,
            EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED,
            1,
            request_sha,
            human_intervention_required=True,
            input_required=input_required,
            error_code="EXTERNAL_AGENT_INPUT_REQUIRED",
            detail="External collaborator requested additional input; Phase18J does not auto-resume or recurse.",
            protocol_metadata=deepcopy(invocation.protocol_metadata),
        )
    if invocation.status != EXTERNAL_RESULT_SUCCEEDED or invocation.is_error:
        return ExternalAgentCollaborationResult(
            request.request_id,
            request.provider_id,
            request.capability_id,
            False,
            EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED,
            1,
            request_sha,
            human_intervention_required=True,
            error_code=invocation.error_code or "EXTERNAL_AGENT_INVOCATION_FAILED",
            detail=_bounded_text(invocation.detail),
            protocol_metadata=deepcopy(invocation.protocol_metadata),
        )
    try:
        advisory = strict_external_agent_response(invocation.structured_content)
    except ExternalAgentCollaborationError as exc:
        return ExternalAgentCollaborationResult(
            request.request_id,
            request.provider_id,
            request.capability_id,
            False,
            EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED,
            1,
            request_sha,
            human_intervention_required=True,
            error_code=exc.code,
            detail=exc.detail,
            protocol_metadata=deepcopy(invocation.protocol_metadata),
        )
    response_sha = _sha256_payload(advisory)
    requires_human = bool(advisory["requires_human"])
    return ExternalAgentCollaborationResult(
        request.request_id,
        request.provider_id,
        request.capability_id,
        not requires_human,
        str(advisory["status"]),
        1,
        request_sha,
        response_sha256=response_sha,
        advisory=advisory,
        human_intervention_required=requires_human,
        error_code="" if not requires_human else "EXTERNAL_AGENT_REQUIRES_HUMAN",
        protocol_metadata=deepcopy(invocation.protocol_metadata),
    )


__all__ = [
    "EXTERNAL_AGENT_COLLABORATION_REQUEST_SCHEMA",
    "EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA",
    "EXTERNAL_AGENT_COLLABORATION_RESULT_SCHEMA",
    "EXTERNAL_AGENT_COLLABORATION_CONTRACT",
    "EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE",
    "EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED",
    "ExternalAgentCollaborationError",
    "ExternalAgentCollaborationRequest",
    "ExternalAgentCollaborationResult",
    "external_agent_response_schema",
    "strict_external_agent_response",
    "collaborate_external_agent",
]
