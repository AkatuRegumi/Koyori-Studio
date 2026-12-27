from __future__ import annotations

"""BE0 provider-neutral brain embodiment contract.

This module defines the narrow, typed boundary between an interchangeable reasoning
"brain" and the Koyori product body.  It deliberately does not invoke a model,
assemble product context, schedule deliberation, mutate CognitiveState, create a
RuntimePlan, dispatch Runner work, own InputService, write memory, or speak to the
network.  A brain turn can only return an unadmitted typed intent *candidate*.

BE1+ may project existing Koyori facts into this contract and later provider-host
slices may call local or remote reasoning resources, but this file remains the
stable authority fence: provider output is advisory and cannot grant itself body
control.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
import time
import uuid
from typing import Any, Mapping, Sequence

from automation_studio.brain_sensory_attachment import (
    BrainSensoryAttachmentBudget,
    BrainSensoryAttachmentManifest,
    BrainSensoryAttachmentRef,
    build_attachment_manifest,
)


BRAIN_EMBODIMENT_CONTRACT = (
    "provider_neutral_bounded_brain_turn_contract_reference_or_fact_context_to_"
    "unadmitted_typed_intent_candidate_no_chain_of_thought_no_execution_memory_"
    "admission_runtimeplan_runner_input_shell_network_or_trust_authority_v0_1"
)
BRAIN_CONTEXT_ITEM_SCHEMA = "brain_context_item_v0_1"
BRAIN_TURN_REQUEST_SCHEMA = "brain_turn_request_v0_1"
BRAIN_PROVIDER_CANDIDATE_SCHEMA = "brain_provider_candidate_v0_1"
BRAIN_INTENT_CANDIDATE_SCHEMA = "brain_intent_candidate_v0_1"
BRAIN_TURN_RESPONSE_SCHEMA = "brain_turn_response_v0_1"

BRAIN_CONTEXT_KINDS = frozenset(
    {
        "GOAL",
        "WORLD_STATE",
        "FRESH_EVIDENCE",
        "RELEVANT_MEMORY",
        "AVAILABLE_CAPABILITY",
        "AUTHORITY",
        "CONSTRAINT",
        "HONEYCOMB_ADVICE",
        "OUTSTANDING_WORK",
        "RECENT_ACTION_RESULT",
        "COGNITIVE_STATE",
        "SELF_CONTEXT",
        "USER_CONTEXT",
    }
)
BRAIN_FRESHNESS_VALUES = frozenset({"FRESH", "STALE", "UNKNOWN", "NOT_APPLICABLE"})
BRAIN_INTENT_KINDS = frozenset(
    {
        "RESPOND",
        "ASK_USER",
        "REQUEST_OBSERVATION",
        "REQUEST_REASONING",
        "REQUEST_HONEYCOMB_DELIBERATION",
        "PROPOSE_ACTION",
        "SELECT_SKILL",
        "PROPOSE_MEMORY",
        "PROPOSE_TASK_PLAN",
        "WAIT",
        "CANCEL",
        "COMPLETE",
    }
)
BRAIN_RESPONSE_DISPOSITIONS = frozenset({"CANDIDATE", "NO_ACTION", "UNAVAILABLE"})

MAX_IDENTIFIER_CHARS = 512
MAX_SUMMARY_CHARS = 2_000
MAX_GOAL_SUMMARY_CHARS = 4_000
MAX_CONTEXT_ITEMS = 96
MAX_CONTEXT_ITEM_SUMMARY_CHARS = 1_500
MAX_CONTEXT_PROVENANCE_REFS = 16
MAX_REQUEST_CONSTRAINTS = 32
MAX_REQUEST_CONSTRAINT_CHARS = 1_000
MAX_INTENT_EVIDENCE_REFS = 32
MAX_INTENT_CONSTRAINT_REFS = 16
MAX_INTENT_ARGUMENTS_BYTES = 64 * 1024

_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class BrainEmbodimentContractError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, *, code: str, limit: int, allow_empty: bool = False) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > limit or any(ord(ch) < 9 for ch in result):
        raise BrainEmbodimentContractError(code)
    return result


def _identifier(value: Any, *, code: str, allow_empty: bool = False) -> str:
    return _text(value, code=code, limit=MAX_IDENTIFIER_CHARS, allow_empty=allow_empty)


def _hash(value: Any, *, code: str) -> str:
    result = _identifier(value, code=code)
    if not _HASH_RE.fullmatch(result):
        raise BrainEmbodimentContractError(code)
    return result


def _timestamp(value: Any, *, code: str, allow_zero: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BrainEmbodimentContractError(code)
    if value < 0 or (value == 0 and not allow_zero):
        raise BrainEmbodimentContractError(code)
    return int(value)


def _confidence(value: Any, *, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BrainEmbodimentContractError(code)
    result = float(value)
    if not 0.0 <= result <= 1.0:
        raise BrainEmbodimentContractError(code)
    return result


def _strict_mapping(value: Any, *, allowed: set[str], required: set[str], code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise BrainEmbodimentContractError(f"{code}_OBJECT_REQUIRED")
    data = dict(value)
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise BrainEmbodimentContractError(f"{code}_ADDITIONAL_FIELD:{','.join(extra)}")
    missing = sorted(str(key) for key in required - set(data))
    if missing:
        raise BrainEmbodimentContractError(f"{code}_FIELD_MISSING:{','.join(missing)}")
    return data


def _bounded_arguments(value: Any, *, code: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise BrainEmbodimentContractError(f"{code}_OBJECT_REQUIRED")
    data = dict(value)
    try:
        encoded = _canonical_json(data).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise BrainEmbodimentContractError(f"{code}_JSON_INVALID") from exc
    if len(encoded) > MAX_INTENT_ARGUMENTS_BYTES:
        raise BrainEmbodimentContractError(f"{code}_BUDGET_EXCEEDED")
    return data


def _identifier_refs(values: Any, *, code: str, limit: int) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, (list, tuple)) or len(values) > limit:
        raise BrainEmbodimentContractError(code)
    result: list[str] = []
    for value in values:
        ref = _identifier(value, code=code)
        if ref not in result:
            result.append(ref)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class BrainAuthorityFence:
    explicit_local_admission_required: bool = True
    canonical_product_path_required: bool = True
    execution_authority: bool = False
    runtime_plan_authority: bool = False
    runner_authority: bool = False
    input_authority: bool = False
    shell_authority: bool = False
    memory_write_authority: bool = False
    capability_admission_authority: bool = False
    scene_truth_authority: bool = False
    trust_authority: bool = False
    network_authority: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "explicit_local_admission_required": True,
            "canonical_product_path_required": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_write_authority": False,
            "capability_admission_authority": False,
            "scene_truth_authority": False,
            "trust_authority": False,
            "network_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BrainContextItem:
    kind: str
    ref: str
    source_schema: str
    content_hash: str
    freshness: str
    summary: str
    created_at_ms: int
    expires_at_ms: int = 0
    provenance_refs: tuple[str, ...] = ()
    schema: str = BRAIN_CONTEXT_ITEM_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "kind": self.kind,
            "ref": self.ref,
            "source_schema": self.source_schema,
            "content_hash": self.content_hash,
            "freshness": self.freshness,
            "summary": self.summary,
            "created_at_ms": self.created_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "provenance_refs": list(self.provenance_refs),
        }


@dataclass(frozen=True, slots=True)
class BrainTurnRequest:
    request_id: str
    session_id: str
    turn_id: str
    goal_ref: str
    goal_summary: str
    context_items: tuple[BrainContextItem, ...]
    constraints: tuple[str, ...]
    sensory_attachments: tuple[BrainSensoryAttachmentRef, ...]
    sensory_attachment_digest: str
    sensory_attachment_budget: BrainSensoryAttachmentBudget
    context_digest: str
    created_at_ms: int
    expires_at_ms: int
    authority: BrainAuthorityFence = BrainAuthorityFence()
    schema: str = BRAIN_TURN_REQUEST_SCHEMA
    contract: str = BRAIN_EMBODIMENT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "goal_ref": self.goal_ref,
            "goal_summary": self.goal_summary,
            "context_items": [item.to_dict() for item in self.context_items],
            "constraints": list(self.constraints),
            "sensory_attachments": [item.to_dict() for item in self.sensory_attachments],
            "sensory_attachment_digest": self.sensory_attachment_digest,
            "sensory_attachment_budget": self.sensory_attachment_budget.to_dict(),
            "raw_media_embedded": False,
            "context_digest": self.context_digest,
            "created_at_ms": self.created_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "authority": self.authority.to_dict(),
            "provider_invoked": False,
            "context_assembled_by_be0": False,
            "session_scheduler_present": False,
        }


@dataclass(frozen=True, slots=True)
class BrainIntentCandidate:
    intent_kind: str
    summary: str
    subject_ref: str
    candidate_ref: str
    evidence_refs: tuple[str, ...]
    constraint_refs: tuple[str, ...]
    confidence: float
    arguments: Mapping[str, Any] = field(default_factory=dict)
    capability_handle: str = ""
    schema: str = BRAIN_INTENT_CANDIDATE_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "intent_kind": self.intent_kind,
            "summary": self.summary,
            "capability_handle": self.capability_handle,
            "subject_ref": self.subject_ref,
            "candidate_ref": self.candidate_ref,
            "evidence_refs": list(self.evidence_refs),
            "constraint_refs": list(self.constraint_refs),
            "confidence": self.confidence,
            "arguments": dict(self.arguments),
            "candidate_only": True,
            "local_truth_admitted": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "memory_write_authority": False,
            "capability_admission_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BrainTurnResponse:
    request_id: str
    session_id: str
    turn_id: str
    goal_ref: str
    context_digest: str
    provider_id: str
    model_id: str
    disposition: str
    summary: str
    intent: BrainIntentCandidate | None
    error_code: str
    received_at_ms: int
    authority: BrainAuthorityFence = BrainAuthorityFence()
    schema: str = BRAIN_TURN_RESPONSE_SCHEMA
    contract: str = BRAIN_EMBODIMENT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "goal_ref": self.goal_ref,
            "context_digest": self.context_digest,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "disposition": self.disposition,
            "summary": self.summary,
            "intent": self.intent.to_dict() if self.intent is not None else None,
            "error_code": self.error_code,
            "received_at_ms": self.received_at_ms,
            "authority": self.authority.to_dict(),
            "status": "UNADMITTED_BRAIN_INTENT_CANDIDATE" if self.intent is not None else "BRAIN_ADVISORY_NO_CANDIDATE",
            "chain_of_thought_persisted": False,
            "direct_body_control": False,
        }


def create_brain_context_item(
    *,
    kind: str,
    ref: str,
    source_schema: str,
    content_hash: str,
    freshness: str,
    summary: str,
    created_at_ms: int,
    expires_at_ms: int = 0,
    provenance_refs: Sequence[str] = (),
) -> BrainContextItem:
    normalized_kind = _identifier(kind, code="BE0_CONTEXT_KIND_INVALID")
    if normalized_kind not in BRAIN_CONTEXT_KINDS:
        raise BrainEmbodimentContractError("BE0_CONTEXT_KIND_UNSUPPORTED")
    normalized_freshness = _identifier(freshness, code="BE0_CONTEXT_FRESHNESS_INVALID")
    if normalized_freshness not in BRAIN_FRESHNESS_VALUES:
        raise BrainEmbodimentContractError("BE0_CONTEXT_FRESHNESS_UNSUPPORTED")
    created = _timestamp(created_at_ms, code="BE0_CONTEXT_CREATED_AT_INVALID")
    expires = _timestamp(expires_at_ms, code="BE0_CONTEXT_EXPIRES_AT_INVALID", allow_zero=True)
    if expires and expires <= created:
        raise BrainEmbodimentContractError("BE0_CONTEXT_EXPIRY_INVALID")
    return BrainContextItem(
        kind=normalized_kind,
        ref=_identifier(ref, code="BE0_CONTEXT_REF_INVALID"),
        source_schema=_identifier(source_schema, code="BE0_CONTEXT_SOURCE_SCHEMA_INVALID"),
        content_hash=_hash(content_hash, code="BE0_CONTEXT_CONTENT_HASH_INVALID"),
        freshness=normalized_freshness,
        summary=_text(summary, code="BE0_CONTEXT_SUMMARY_INVALID", limit=MAX_CONTEXT_ITEM_SUMMARY_CHARS),
        created_at_ms=created,
        expires_at_ms=expires,
        provenance_refs=_identifier_refs(
            provenance_refs,
            code="BE0_CONTEXT_PROVENANCE_REFS_INVALID",
            limit=MAX_CONTEXT_PROVENANCE_REFS,
        ),
    )


def _request_digest_payload(
    *,
    goal_ref: str,
    goal_summary: str,
    context_items: Sequence[BrainContextItem],
    constraints: Sequence[str],
    sensory_manifest: BrainSensoryAttachmentManifest,
) -> dict[str, Any]:
    return {
        "goal_ref": goal_ref,
        "goal_summary": goal_summary,
        "context_items": [item.to_dict() for item in context_items],
        "constraints": list(constraints),
        "sensory_attachment_manifest": sensory_manifest.to_dict(),
        "authority": BrainAuthorityFence().to_dict(),
    }


def create_brain_turn_request(
    *,
    session_id: str,
    goal_ref: str,
    goal_summary: str,
    context_items: Sequence[BrainContextItem],
    constraints: Sequence[str] = (),
    sensory_attachments: Sequence[BrainSensoryAttachmentRef] = (),
    sensory_attachment_budget: BrainSensoryAttachmentBudget | None = None,
    turn_id: str | None = None,
    request_id: str | None = None,
    created_at_ms: int | None = None,
    ttl_ms: int = 30_000,
) -> BrainTurnRequest:
    if len(context_items) > MAX_CONTEXT_ITEMS:
        raise BrainEmbodimentContractError("BE0_CONTEXT_ITEM_LIMIT")
    if isinstance(ttl_ms, bool) or not isinstance(ttl_ms, int) or ttl_ms <= 0 or ttl_ms > 10 * 60 * 1000:
        raise BrainEmbodimentContractError("BE0_REQUEST_TTL_INVALID")
    normalized_constraints: list[str] = []
    if len(constraints) > MAX_REQUEST_CONSTRAINTS:
        raise BrainEmbodimentContractError("BE0_REQUEST_CONSTRAINT_LIMIT")
    for item in constraints:
        text = _text(item, code="BE0_REQUEST_CONSTRAINT_INVALID", limit=MAX_REQUEST_CONSTRAINT_CHARS)
        if text not in normalized_constraints:
            normalized_constraints.append(text)
    now = int(created_at_ms if created_at_ms is not None else time.time() * 1000)
    _timestamp(now, code="BE0_REQUEST_CREATED_AT_INVALID")
    normalized_goal_ref = _identifier(goal_ref, code="BE0_GOAL_REF_INVALID")
    normalized_goal_summary = _text(goal_summary, code="BE0_GOAL_SUMMARY_INVALID", limit=MAX_GOAL_SUMMARY_CHARS)
    items = tuple(context_items)
    if any(not isinstance(item, BrainContextItem) for item in items):
        raise BrainEmbodimentContractError("BE0_CONTEXT_ITEM_TYPE_INVALID")
    try:
        sensory_manifest = build_attachment_manifest(
            tuple(sensory_attachments),
            budget=sensory_attachment_budget,
        )
    except Exception as exc:
        raise BrainEmbodimentContractError(f"BE0_SENSORY_ATTACHMENT_INVALID:{exc}") from exc
    digest = _stable_hash(
        _request_digest_payload(
            goal_ref=normalized_goal_ref,
            goal_summary=normalized_goal_summary,
            context_items=items,
            constraints=normalized_constraints,
            sensory_manifest=sensory_manifest,
        )
    )
    return BrainTurnRequest(
        request_id=_identifier(request_id or f"brain.request.{uuid.uuid4().hex}", code="BE0_REQUEST_ID_INVALID"),
        session_id=_identifier(session_id, code="BE0_SESSION_ID_INVALID"),
        turn_id=_identifier(turn_id or f"brain.turn.{uuid.uuid4().hex}", code="BE0_TURN_ID_INVALID"),
        goal_ref=normalized_goal_ref,
        goal_summary=normalized_goal_summary,
        context_items=items,
        constraints=tuple(normalized_constraints),
        sensory_attachments=sensory_manifest.attachments,
        sensory_attachment_digest=sensory_manifest.digest,
        sensory_attachment_budget=sensory_manifest.budget,
        context_digest=digest,
        created_at_ms=now,
        expires_at_ms=now + ttl_ms,
    )


def validate_brain_provider_candidate(
    request: BrainTurnRequest,
    payload: Mapping[str, Any],
    *,
    provider_id: str,
    model_id: str,
    received_at_ms: int | None = None,
) -> BrainTurnResponse:
    if not isinstance(request, BrainTurnRequest):
        raise BrainEmbodimentContractError("BE0_REQUEST_TYPE_INVALID")
    now = int(received_at_ms if received_at_ms is not None else time.time() * 1000)
    _timestamp(now, code="BE0_RESPONSE_RECEIVED_AT_INVALID")
    if now > request.expires_at_ms:
        raise BrainEmbodimentContractError("BE0_REQUEST_EXPIRED")

    data = _strict_mapping(
        payload,
        allowed={
            "schema",
            "request_id",
            "session_id",
            "turn_id",
            "goal_ref",
            "context_digest",
            "disposition",
            "summary",
            "intent",
            "error_code",
        },
        required={
            "schema",
            "request_id",
            "session_id",
            "turn_id",
            "goal_ref",
            "context_digest",
            "disposition",
            "summary",
            "intent",
            "error_code",
        },
        code="BE0_PROVIDER_CANDIDATE",
    )
    if data["schema"] != BRAIN_PROVIDER_CANDIDATE_SCHEMA:
        raise BrainEmbodimentContractError("BE0_PROVIDER_CANDIDATE_SCHEMA_INVALID")
    bindings = (
        ("request_id", request.request_id, "BE0_RESPONSE_REQUEST_ID_MISMATCH"),
        ("session_id", request.session_id, "BE0_RESPONSE_SESSION_ID_MISMATCH"),
        ("turn_id", request.turn_id, "BE0_RESPONSE_TURN_ID_MISMATCH"),
        ("goal_ref", request.goal_ref, "BE0_RESPONSE_GOAL_REF_MISMATCH"),
        ("context_digest", request.context_digest, "BE0_RESPONSE_CONTEXT_DIGEST_MISMATCH"),
    )
    for key, expected, code in bindings:
        if _identifier(data[key], code=code) != expected:
            raise BrainEmbodimentContractError(code)

    disposition = _identifier(data["disposition"], code="BE0_RESPONSE_DISPOSITION_INVALID")
    if disposition not in BRAIN_RESPONSE_DISPOSITIONS:
        raise BrainEmbodimentContractError("BE0_RESPONSE_DISPOSITION_UNSUPPORTED")
    summary = _text(data["summary"], code="BE0_RESPONSE_SUMMARY_INVALID", limit=MAX_SUMMARY_CHARS)
    error_code = _identifier(data["error_code"], code="BE0_RESPONSE_ERROR_CODE_INVALID", allow_empty=True)

    intent: BrainIntentCandidate | None = None
    raw_intent = data["intent"]
    if disposition == "CANDIDATE":
        intent_data = _strict_mapping(
            raw_intent,
            allowed={
                "schema",
                "intent_kind",
                "summary",
                "capability_handle",
                "subject_ref",
                "candidate_ref",
                "evidence_refs",
                "constraint_refs",
                "confidence",
                "arguments",
            },
            required={
                "schema",
                "intent_kind",
                "summary",
                "confidence",
            },
            code="BE0_INTENT_CANDIDATE",
        )
        if intent_data["schema"] != BRAIN_INTENT_CANDIDATE_SCHEMA:
            raise BrainEmbodimentContractError("BE0_INTENT_SCHEMA_INVALID")
        intent_kind = _identifier(intent_data["intent_kind"], code="BE0_INTENT_KIND_INVALID")
        if intent_kind not in BRAIN_INTENT_KINDS:
            raise BrainEmbodimentContractError("BE0_INTENT_KIND_UNSUPPORTED")
        intent = BrainIntentCandidate(
            intent_kind=intent_kind,
            summary=_text(intent_data["summary"], code="BE0_INTENT_SUMMARY_INVALID", limit=MAX_SUMMARY_CHARS),
            subject_ref=_identifier(intent_data.get("subject_ref", ""), code="BE0_INTENT_SUBJECT_REF_INVALID", allow_empty=True),
            candidate_ref=_identifier(intent_data.get("candidate_ref", ""), code="BE0_INTENT_CANDIDATE_REF_INVALID", allow_empty=True),
            evidence_refs=_identifier_refs(
                intent_data.get("evidence_refs", []), code="BE0_INTENT_EVIDENCE_REFS_INVALID", limit=MAX_INTENT_EVIDENCE_REFS
            ),
            constraint_refs=_identifier_refs(
                intent_data.get("constraint_refs", []), code="BE0_INTENT_CONSTRAINT_REFS_INVALID", limit=MAX_INTENT_CONSTRAINT_REFS
            ),
            confidence=_confidence(intent_data["confidence"], code="BE0_INTENT_CONFIDENCE_INVALID"),
            arguments=_bounded_arguments(intent_data.get("arguments", {}), code="BE0_INTENT_ARGUMENTS"),
            capability_handle=_identifier(
                intent_data.get("capability_handle", ""),
                code="BE0_INTENT_CAPABILITY_HANDLE_INVALID",
                allow_empty=True,
            ),
        )
        if error_code:
            raise BrainEmbodimentContractError("BE0_CANDIDATE_ERROR_CODE_MUST_BE_EMPTY")
    else:
        if raw_intent is not None:
            raise BrainEmbodimentContractError("BE0_NONCANDIDATE_INTENT_MUST_BE_NULL")
        if disposition == "UNAVAILABLE" and not error_code:
            raise BrainEmbodimentContractError("BE0_UNAVAILABLE_ERROR_CODE_REQUIRED")

    return BrainTurnResponse(
        request_id=request.request_id,
        session_id=request.session_id,
        turn_id=request.turn_id,
        goal_ref=request.goal_ref,
        context_digest=request.context_digest,
        provider_id=_identifier(provider_id, code="BE0_PROVIDER_ID_INVALID"),
        model_id=_identifier(model_id, code="BE0_MODEL_ID_INVALID"),
        disposition=disposition,
        summary=summary,
        intent=intent,
        error_code=error_code,
        received_at_ms=now,
    )


def brain_embodiment_authority_facts() -> dict[str, Any]:
    return {
        "schema": BRAIN_TURN_RESPONSE_SCHEMA,
        "contract": BRAIN_EMBODIMENT_CONTRACT,
        "status": "UNADMITTED_BRAIN_INTENT_CANDIDATE",
        "authority": BrainAuthorityFence().to_dict(),
        "provider_invocation_present": False,
        "context_projection_present": False,
        "cognitive_session_loop_present": False,
        "execution_dispatch_present": False,
        "memory_mutation_present": False,
        "honeycomb_dispatch_present": False,
    }


__all__ = [
    "BRAIN_EMBODIMENT_CONTRACT",
    "BRAIN_CONTEXT_ITEM_SCHEMA",
    "BRAIN_TURN_REQUEST_SCHEMA",
    "BRAIN_PROVIDER_CANDIDATE_SCHEMA",
    "BRAIN_INTENT_CANDIDATE_SCHEMA",
    "BRAIN_TURN_RESPONSE_SCHEMA",
    "BRAIN_CONTEXT_KINDS",
    "BRAIN_INTENT_KINDS",
    "BRAIN_RESPONSE_DISPOSITIONS",
    "BrainEmbodimentContractError",
    "BrainAuthorityFence",
    "BrainContextItem",
    "BrainTurnRequest",
    "BrainIntentCandidate",
    "BrainTurnResponse",
    "create_brain_context_item",
    "create_brain_turn_request",
    "validate_brain_provider_candidate",
    "brain_embodiment_authority_facts",
]
