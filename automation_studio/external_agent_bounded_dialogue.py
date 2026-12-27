from __future__ import annotations

"""Protocol-neutral bounded external-agent dialogue service.

Phase18K extends the sealed Phase18J one-shot collaboration boundary with one
*explicit* follow-up turn.  It is deliberately application-level and does not
model MCP sessions/tasks.  The first external advisory call may return a typed
``FOLLOWUP_REQUIRED`` fact.  Koyori stores only a bounded process-local pending
fact; nothing continues until a separate authenticated Resident control request
supplies follow-up context.  The reply consumes the pending fact before issuing
exactly one second advisory call.  A second follow-up request is terminalized to
human intervention, so there is no recursive agent loop or hidden retry.

This module has no MCP, Blueprint, RuntimePlan, Runner, input, shell, or Strategy
Memory dependency.  External-agent output remains untrusted advisory context.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import threading
import time
import uuid
from typing import Any, Callable, Mapping

from automation_studio.external_integration import (
    EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
    EXTERNAL_RESULT_INPUT_REQUIRED,
    EXTERNAL_RESULT_SUCCEEDED,
    ExternalInvocationRequest,
)
from automation_studio.external_integration_host import BoundedExternalIntegrationHost


EXTERNAL_AGENT_DIALOGUE_START_SCHEMA = "external_agent_dialogue_start_v0_1"
EXTERNAL_AGENT_DIALOGUE_REPLY_SCHEMA = "external_agent_dialogue_reply_v0_1"
EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA = "external_agent_dialogue_response_v0_1"
EXTERNAL_AGENT_DIALOGUE_RESULT_SCHEMA = "external_agent_dialogue_result_v0_1"
EXTERNAL_AGENT_DIALOGUE_PENDING_SCHEMA = "external_agent_dialogue_pending_v0_1"
EXTERNAL_AGENT_DIALOGUE_HEALTH_SCHEMA = "external_agent_dialogue_health_v0_1"
EXTERNAL_AGENT_DIALOGUE_CONTRACT = (
    "protocol_neutral_external_agent_dialogue_at_most_two_explicit_turns_first_turn_may_emit_"
    "bounded_process_local_followup_fact_second_turn_consumes_fact_before_invoke_no_recursive_"
    "followup_no_hidden_retry_no_automatic_resident_request_no_blueprint_runtimeplan_runner_"
    "input_shell_memory_authority_v0_1"
)

EXTERNAL_AGENT_DIALOGUE_ADVICE = "ADVICE_AVAILABLE"
EXTERNAL_AGENT_DIALOGUE_FOLLOWUP = "FOLLOWUP_REQUIRED"
EXTERNAL_AGENT_DIALOGUE_HUMAN = "HUMAN_INTERVENTION_REQUIRED"
EXTERNAL_AGENT_DIALOGUE_STATUSES = {
    EXTERNAL_AGENT_DIALOGUE_ADVICE,
    EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
    EXTERNAL_AGENT_DIALOGUE_HUMAN,
}

PENDING_FOLLOWUP = "PENDING_FOLLOWUP"
MAX_TURNS = 2
MAX_GOAL_TEXT = 16_000
MAX_CONTEXT_BYTES = 64 * 1024
MAX_TEXT = 8_000
MAX_LIST_ITEMS = 24
MAX_ITEM_TEXT = 2_000
MAX_TIMEOUT_MS = 120_000
DEFAULT_PENDING_TTL_MS = 5 * 60 * 1000

NowMs = Callable[[], int]


class ExternalAgentDialogueError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = str(code)
        self.detail = str(detail)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _bounded_text(value: Any, limit: int = MAX_TEXT) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_TEXT_TOO_LONG")
    return text


def _bounded_string_list(value: Any, *, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
        raise ExternalAgentDialogueError(f"EXTERNAL_AGENT_DIALOGUE_{field_name.upper()}_INVALID")
    items: list[str] = []
    for raw in value:
        text = _bounded_text(raw, MAX_ITEM_TEXT)
        if not text:
            raise ExternalAgentDialogueError(f"EXTERNAL_AGENT_DIALOGUE_{field_name.upper()}_ITEM_INVALID")
        items.append(text)
    return tuple(items)


def _json_object(value: Any, *, code: str, max_bytes: int = MAX_CONTEXT_BYTES) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ExternalAgentDialogueError(code)
    data = {str(key): deepcopy(item) for key, item in value.items()}
    try:
        encoded = json.dumps(
            data,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ExternalAgentDialogueError(code, str(exc)) from exc
    if len(encoded) > max_bytes:
        raise ExternalAgentDialogueError(code, "payload too large")
    return data


def _sha256_payload(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(payload),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def external_agent_dialogue_response_schema() -> dict[str, Any]:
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
            "followup_prompt",
            "confidence",
            "requires_human",
        ],
        "properties": {
            "schema": {"const": EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA},
            "status": {"enum": sorted(EXTERNAL_AGENT_DIALOGUE_STATUSES)},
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
            "followup_prompt": {"type": "string", "maxLength": MAX_ITEM_TEXT},
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "requires_human": {"type": "boolean"},
        },
    }


def strict_external_agent_dialogue_response(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_NOT_OBJECT")
    data = {str(key): deepcopy(value) for key, value in payload.items()}
    allowed = {
        "schema",
        "status",
        "summary",
        "recommendations",
        "suggested_capability_ids",
        "evidence_requests",
        "followup_prompt",
        "confidence",
        "requires_human",
    }
    extra = sorted(set(data) - allowed)
    if extra:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_ADDITIONAL_FIELD", ",".join(extra))
    missing = sorted(allowed - set(data))
    if missing:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_FIELD_MISSING", ",".join(missing))
    if data.get("schema") != EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA_INVALID")

    status = str(data.get("status", "") or "").strip().upper()
    if status not in EXTERNAL_AGENT_DIALOGUE_STATUSES:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_STATUS_INVALID", status)
    if type(data.get("requires_human")) is not bool:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_REQUIRES_HUMAN_INVALID")
    requires_human = bool(data["requires_human"])
    if requires_human != (status == EXTERNAL_AGENT_DIALOGUE_HUMAN):
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_STATUS_HUMAN_MISMATCH")

    followup_prompt = _bounded_text(data.get("followup_prompt"), MAX_ITEM_TEXT)
    if status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP and not followup_prompt:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_FOLLOWUP_PROMPT_REQUIRED")
    if status != EXTERNAL_AGENT_DIALOGUE_FOLLOWUP and followup_prompt:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_FOLLOWUP_PROMPT_UNEXPECTED")

    confidence = data.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_CONFIDENCE_INVALID")
    confidence_value = float(confidence)
    if confidence_value < 0.0 or confidence_value > 1.0:
        raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_RESPONSE_CONFIDENCE_INVALID")

    return {
        "schema": EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA,
        "status": status,
        "summary": _bounded_text(data.get("summary")),
        "recommendations": list(_bounded_string_list(data.get("recommendations"), field_name="recommendations")),
        "suggested_capability_ids": list(
            _bounded_string_list(data.get("suggested_capability_ids"), field_name="suggested_capability_ids")
        ),
        "evidence_requests": list(_bounded_string_list(data.get("evidence_requests"), field_name="evidence_requests")),
        "followup_prompt": followup_prompt,
        "confidence": confidence_value,
        "requires_human": requires_human,
    }


@dataclass(frozen=True)
class ExternalAgentDialogueStartRequest:
    request_id: str
    provider_id: str
    capability_id: str
    goal_text: str
    locale: str
    context: dict[str, Any] = field(default_factory=dict)
    constraints: tuple[str, ...] = field(default_factory=tuple)
    timeout_ms: int = 15_000

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalAgentDialogueStartRequest":
        if not isinstance(payload, Mapping):
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_START_NOT_OBJECT")
        data = {str(key): deepcopy(value) for key, value in payload.items()}
        allowed = {"request_id", "provider_id", "capability_id", "goal_text", "locale", "context", "constraints", "timeout_ms"}
        extra = sorted(set(data) - allowed)
        if extra:
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_START_ADDITIONAL_FIELD", ",".join(extra))
        request_id = str(data.get("request_id", "") or "").strip()
        provider_id = str(data.get("provider_id", "") or "").strip()
        capability_id = str(data.get("capability_id", "") or "").strip()
        goal_text = str(data.get("goal_text", "") or "").strip()
        locale = str(data.get("locale", "") or "").strip()
        if not request_id or not provider_id or not capability_id:
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_START_IDENTITY_INVALID")
        if not goal_text or len(goal_text) > MAX_GOAL_TEXT:
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_START_GOAL_INVALID")
        if not locale or len(locale) > 64:
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_START_LOCALE_INVALID")
        context = _json_object(data.get("context", {}), code="EXTERNAL_AGENT_DIALOGUE_START_CONTEXT_INVALID")
        constraints = _bounded_string_list(data.get("constraints", []), field_name="constraints")
        timeout_ms = int(data.get("timeout_ms", 15_000) or 0)
        if timeout_ms < 1 or timeout_ms > MAX_TIMEOUT_MS:
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_START_TIMEOUT_INVALID")
        return cls(request_id, provider_id, capability_id, goal_text, locale, context, constraints, timeout_ms)


@dataclass(frozen=True)
class ExternalAgentDialogueReplyRequest:
    dialogue_id: str
    reply_request_id: str
    followup_context: dict[str, Any]
    timeout_ms: int = 15_000

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalAgentDialogueReplyRequest":
        if not isinstance(payload, Mapping):
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_REPLY_NOT_OBJECT")
        data = {str(key): deepcopy(value) for key, value in payload.items()}
        allowed = {"dialogue_id", "reply_request_id", "followup_context", "timeout_ms"}
        extra = sorted(set(data) - allowed)
        if extra:
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_REPLY_ADDITIONAL_FIELD", ",".join(extra))
        dialogue_id = str(data.get("dialogue_id", "") or "").strip()
        reply_request_id = str(data.get("reply_request_id", "") or "").strip()
        if not dialogue_id or not reply_request_id:
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_REPLY_IDENTITY_INVALID")
        followup_context = _json_object(
            data.get("followup_context", {}),
            code="EXTERNAL_AGENT_DIALOGUE_REPLY_CONTEXT_INVALID",
        )
        timeout_ms = int(data.get("timeout_ms", 15_000) or 0)
        if timeout_ms < 1 or timeout_ms > MAX_TIMEOUT_MS:
            raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_REPLY_TIMEOUT_INVALID")
        return cls(dialogue_id, reply_request_id, followup_context, timeout_ms)


@dataclass(frozen=True)
class PendingExternalAgentDialogue:
    dialogue_id: str
    initial_request: ExternalAgentDialogueStartRequest
    initial_request_sha256: str
    first_response_sha256: str
    followup_prompt: str
    evidence_requests: tuple[str, ...]
    suggested_capability_ids: tuple[str, ...]
    created_at_ms: int
    expires_at_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_AGENT_DIALOGUE_PENDING_SCHEMA,
            "contract": EXTERNAL_AGENT_DIALOGUE_CONTRACT,
            "dialogue_id": self.dialogue_id,
            "root_request_id": self.initial_request.request_id,
            "provider_id": self.initial_request.provider_id,
            "capability_id": self.initial_request.capability_id,
            "status": PENDING_FOLLOWUP,
            "turn_count": 1,
            "max_turns": MAX_TURNS,
            "initial_request_sha256": self.initial_request_sha256,
            "first_response_sha256": self.first_response_sha256,
            "followup_prompt": self.followup_prompt,
            "evidence_requests": list(self.evidence_requests),
            "suggested_capability_ids": list(self.suggested_capability_ids),
            "created_at_ms": self.created_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "reply_requires_explicit_control": True,
            "automatic_followup": False,
            "pending_execution_queue": False,
            "runtime_authority": False,
        }


@dataclass(frozen=True)
class ExternalAgentDialogueResult:
    dialogue_id: str
    request_id: str
    provider_id: str
    capability_id: str
    ok: bool
    status: str
    turn_count: int
    terminal: bool
    request_sha256: str
    response_sha256: str = ""
    advisory: dict[str, Any] = field(default_factory=dict)
    pending_followup: dict[str, Any] = field(default_factory=dict)
    human_intervention_required: bool = False
    error_code: str = ""
    detail: str = ""
    protocol_metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_AGENT_DIALOGUE_RESULT_SCHEMA,
            "contract": EXTERNAL_AGENT_DIALOGUE_CONTRACT,
            "dialogue_id": self.dialogue_id,
            "request_id": self.request_id,
            "provider_id": self.provider_id,
            "capability_id": self.capability_id,
            "ok": self.ok,
            "status": self.status,
            "turn_count": self.turn_count,
            "max_turns": MAX_TURNS,
            "terminal": self.terminal,
            "request_sha256": self.request_sha256,
            "response_sha256": self.response_sha256,
            "advisory": deepcopy(self.advisory),
            "pending_followup": deepcopy(self.pending_followup),
            "human_intervention_required": self.human_intervention_required,
            "error_code": self.error_code,
            "detail": self.detail,
            "protocol_metadata": deepcopy(self.protocol_metadata),
            "reply_requires_explicit_control": self.status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
            "automatic_followup": False,
            "automatic_retry": False,
            "recursive_followup_allowed": False,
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


class ExternalAgentDialogueService:
    """Owns only bounded process-local follow-up facts for external advice."""

    def __init__(
        self,
        host: BoundedExternalIntegrationHost,
        *,
        now_ms: NowMs | None = None,
        pending_ttl_ms: int = DEFAULT_PENDING_TTL_MS,
    ) -> None:
        self._host = host
        self._now_ms = now_ms or _now_ms
        self._pending_ttl_ms = max(1_000, min(int(pending_ttl_ms), 60 * 60 * 1000))
        self._lock = threading.RLock()
        self._pending: dict[str, PendingExternalAgentDialogue] = {}
        self._started_count = 0
        self._replied_count = 0
        self._terminal_count = 0
        self._followup_required_count = 0
        self._expired_count = 0

    def _prune_expired_locked(self, now: int) -> None:
        expired = [key for key, value in self._pending.items() if value.expires_at_ms <= now]
        for key in expired:
            self._pending.pop(key, None)
        self._expired_count += len(expired)

    @staticmethod
    def _wire_start(request: ExternalAgentDialogueStartRequest, *, dialogue_id: str) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_AGENT_DIALOGUE_START_SCHEMA,
            "dialogue_id": dialogue_id,
            "turn_index": 1,
            "max_turns": MAX_TURNS,
            "request_id": request.request_id,
            "goal_text": request.goal_text,
            "locale": request.locale,
            "context": deepcopy(request.context),
            "constraints": list(request.constraints),
            "response_schema": external_agent_dialogue_response_schema(),
            "authority": {
                "advisory_only": True,
                "automatic_followup": False,
                "create_or_resume_resident_request": False,
                "blueprint_mutation": False,
                "runtime_plan_generation": False,
                "runner_creation": False,
                "direct_input": False,
                "shell_execution": False,
                "strategy_memory_write": False,
            },
        }

    @staticmethod
    def _wire_reply(
        pending: PendingExternalAgentDialogue,
        reply: ExternalAgentDialogueReplyRequest,
    ) -> dict[str, Any]:
        request = pending.initial_request
        return {
            "schema": EXTERNAL_AGENT_DIALOGUE_REPLY_SCHEMA,
            "dialogue_id": pending.dialogue_id,
            "turn_index": 2,
            "max_turns": MAX_TURNS,
            "request_id": reply.reply_request_id,
            "root_request_id": request.request_id,
            "goal_text": request.goal_text,
            "locale": request.locale,
            "context": deepcopy(request.context),
            "constraints": list(request.constraints),
            "prior_request_sha256": pending.initial_request_sha256,
            "prior_response_sha256": pending.first_response_sha256,
            "followup_prompt": pending.followup_prompt,
            "evidence_requests": list(pending.evidence_requests),
            "followup_context": deepcopy(reply.followup_context),
            "response_schema": external_agent_dialogue_response_schema(),
            "authority": {
                "advisory_only": True,
                "third_turn_allowed": False,
                "create_or_resume_resident_request": False,
                "blueprint_mutation": False,
                "runtime_plan_generation": False,
                "runner_creation": False,
                "direct_input": False,
                "shell_execution": False,
                "strategy_memory_write": False,
            },
        }

    def _invoke(
        self,
        *,
        dialogue_id: str,
        request_id: str,
        provider_id: str,
        capability_id: str,
        wire_request: Mapping[str, Any],
        timeout_ms: int,
        turn_count: int,
    ) -> tuple[ExternalAgentDialogueResult, dict[str, Any] | None]:
        request_sha = _sha256_payload(wire_request)
        invocation = self._host.invoke(
            ExternalInvocationRequest(
                request_id=request_id,
                run_id="",
                provider_id=provider_id,
                capability_id=capability_id,
                invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
                arguments={"request": deepcopy(dict(wire_request))},
                timeout_ms=timeout_ms,
            )
        )
        if invocation.status == EXTERNAL_RESULT_INPUT_REQUIRED:
            result = ExternalAgentDialogueResult(
                dialogue_id,
                request_id,
                provider_id,
                capability_id,
                False,
                EXTERNAL_AGENT_DIALOGUE_HUMAN,
                turn_count,
                True,
                request_sha,
                human_intervention_required=True,
                error_code="EXTERNAL_AGENT_PROTOCOL_INPUT_REQUIRED_UNSUPPORTED",
                detail=(
                    "Protocol-level INPUT_REQUIRED is not resumed by the protocol-neutral dialogue service; "
                    "use the declared application-level FOLLOWUP_REQUIRED response instead."
                ),
                protocol_metadata=deepcopy(invocation.protocol_metadata),
            )
            return result, None
        if invocation.status != EXTERNAL_RESULT_SUCCEEDED or invocation.is_error:
            result = ExternalAgentDialogueResult(
                dialogue_id,
                request_id,
                provider_id,
                capability_id,
                False,
                EXTERNAL_AGENT_DIALOGUE_HUMAN,
                turn_count,
                True,
                request_sha,
                human_intervention_required=True,
                error_code=invocation.error_code or "EXTERNAL_AGENT_DIALOGUE_INVOCATION_FAILED",
                detail=_bounded_text(invocation.detail),
                protocol_metadata=deepcopy(invocation.protocol_metadata),
            )
            return result, None
        try:
            advisory = strict_external_agent_dialogue_response(invocation.structured_content)
        except ExternalAgentDialogueError as exc:
            result = ExternalAgentDialogueResult(
                dialogue_id,
                request_id,
                provider_id,
                capability_id,
                False,
                EXTERNAL_AGENT_DIALOGUE_HUMAN,
                turn_count,
                True,
                request_sha,
                human_intervention_required=True,
                error_code=exc.code,
                detail=exc.detail,
                protocol_metadata=deepcopy(invocation.protocol_metadata),
            )
            return result, None

        response_sha = _sha256_payload(advisory)
        return ExternalAgentDialogueResult(
            dialogue_id,
            request_id,
            provider_id,
            capability_id,
            advisory["status"] == EXTERNAL_AGENT_DIALOGUE_ADVICE,
            str(advisory["status"]),
            turn_count,
            advisory["status"] != EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
            request_sha,
            response_sha256=response_sha,
            advisory=advisory,
            human_intervention_required=bool(advisory["requires_human"]),
            error_code=("EXTERNAL_AGENT_DIALOGUE_REQUIRES_HUMAN" if advisory["requires_human"] else ""),
            protocol_metadata=deepcopy(invocation.protocol_metadata),
        ), advisory

    def start(self, request: ExternalAgentDialogueStartRequest) -> ExternalAgentDialogueResult:
        dialogue_id = "resident.external_agent_dialogue." + uuid.uuid4().hex
        wire_request = self._wire_start(request, dialogue_id=dialogue_id)
        result, advisory = self._invoke(
            dialogue_id=dialogue_id,
            request_id=request.request_id,
            provider_id=request.provider_id,
            capability_id=request.capability_id,
            wire_request=wire_request,
            timeout_ms=request.timeout_ms,
            turn_count=1,
        )
        with self._lock:
            self._started_count += 1
            now = int(self._now_ms())
            self._prune_expired_locked(now)
            if advisory is not None and advisory["status"] == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP:
                pending = PendingExternalAgentDialogue(
                    dialogue_id=dialogue_id,
                    initial_request=request,
                    initial_request_sha256=result.request_sha256,
                    first_response_sha256=result.response_sha256,
                    followup_prompt=str(advisory["followup_prompt"]),
                    evidence_requests=tuple(str(item) for item in advisory["evidence_requests"]),
                    suggested_capability_ids=tuple(str(item) for item in advisory["suggested_capability_ids"]),
                    created_at_ms=now,
                    expires_at_ms=now + self._pending_ttl_ms,
                )
                self._pending[dialogue_id] = pending
                self._followup_required_count += 1
                return ExternalAgentDialogueResult(
                    **{
                        **result.__dict__,
                        "pending_followup": pending.to_dict(),
                    }
                )
            self._terminal_count += 1
        return result

    def reply(self, request: ExternalAgentDialogueReplyRequest) -> ExternalAgentDialogueResult:
        now = int(self._now_ms())
        with self._lock:
            self._prune_expired_locked(now)
            pending = self._pending.pop(request.dialogue_id, None)
            if pending is None:
                raise ExternalAgentDialogueError("EXTERNAL_AGENT_DIALOGUE_NOT_PENDING", request.dialogue_id)
            self._replied_count += 1

        wire_request = self._wire_reply(pending, request)
        result, advisory = self._invoke(
            dialogue_id=pending.dialogue_id,
            request_id=request.reply_request_id,
            provider_id=pending.initial_request.provider_id,
            capability_id=pending.initial_request.capability_id,
            wire_request=wire_request,
            timeout_ms=request.timeout_ms,
            turn_count=2,
        )

        if advisory is not None and advisory["status"] == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP:
            # The pending fact was already consumed before this invocation.  A
            # third turn is never materialized, even if the collaborator asks.
            result = ExternalAgentDialogueResult(
                pending.dialogue_id,
                request.reply_request_id,
                pending.initial_request.provider_id,
                pending.initial_request.capability_id,
                False,
                EXTERNAL_AGENT_DIALOGUE_HUMAN,
                2,
                True,
                result.request_sha256,
                response_sha256=result.response_sha256,
                advisory=advisory,
                human_intervention_required=True,
                error_code="EXTERNAL_AGENT_DIALOGUE_FOLLOWUP_BUDGET_EXHAUSTED",
                detail="The collaborator requested a third turn; Phase18K allows at most two explicit turns.",
                protocol_metadata=deepcopy(result.protocol_metadata),
            )
        with self._lock:
            self._terminal_count += 1
        return result

    def pending_for(self, dialogue_id: str) -> dict[str, Any]:
        """Return one detached pending fact without consuming it.

        Phase18L uses this read-only projection so host-owned evidence policy can
        inspect an external proposal before the existing explicit reply consumes
        the pending fact.
        """
        key = str(dialogue_id or "").strip()
        if not key:
            return {}
        now = int(self._now_ms())
        with self._lock:
            self._prune_expired_locked(now)
            item = self._pending.get(key)
            return item.to_dict() if item is not None else {}

    def pending(self) -> list[dict[str, Any]]:
        now = int(self._now_ms())
        with self._lock:
            self._prune_expired_locked(now)
            return [self._pending[key].to_dict() for key in sorted(self._pending)]

    def health(self) -> dict[str, Any]:
        now = int(self._now_ms())
        with self._lock:
            self._prune_expired_locked(now)
            return {
                "schema": EXTERNAL_AGENT_DIALOGUE_HEALTH_SCHEMA,
                "contract": EXTERNAL_AGENT_DIALOGUE_CONTRACT,
                "enabled": True,
                "max_turns": MAX_TURNS,
                "pending_count": len(self._pending),
                "started_count": self._started_count,
                "replied_count": self._replied_count,
                "terminal_count": self._terminal_count,
                "followup_required_count": self._followup_required_count,
                "expired_count": self._expired_count,
                "automatic_followup": False,
                "recursive_followup_allowed": False,
                "pending_execution_queue": False,
                "runtime_authority": False,
            }

    def close(self) -> None:
        with self._lock:
            self._pending.clear()


__all__ = [
    "EXTERNAL_AGENT_DIALOGUE_START_SCHEMA",
    "EXTERNAL_AGENT_DIALOGUE_REPLY_SCHEMA",
    "EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA",
    "EXTERNAL_AGENT_DIALOGUE_RESULT_SCHEMA",
    "EXTERNAL_AGENT_DIALOGUE_PENDING_SCHEMA",
    "EXTERNAL_AGENT_DIALOGUE_HEALTH_SCHEMA",
    "EXTERNAL_AGENT_DIALOGUE_CONTRACT",
    "EXTERNAL_AGENT_DIALOGUE_ADVICE",
    "EXTERNAL_AGENT_DIALOGUE_FOLLOWUP",
    "EXTERNAL_AGENT_DIALOGUE_HUMAN",
    "PENDING_FOLLOWUP",
    "MAX_TURNS",
    "ExternalAgentDialogueError",
    "ExternalAgentDialogueStartRequest",
    "ExternalAgentDialogueReplyRequest",
    "PendingExternalAgentDialogue",
    "ExternalAgentDialogueResult",
    "ExternalAgentDialogueService",
    "external_agent_dialogue_response_schema",
    "strict_external_agent_dialogue_response",
]
