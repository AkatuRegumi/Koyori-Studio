from __future__ import annotations

"""BE3 local typed brain-intent admission and routing.

This module is the first *local product* boundary after a replaceable brain provider.
It consumes one BE0 ``BrainTurnResponse`` together with the exact BE0 request that
was current when the provider answered, revalidates identity/freshness/grounding,
and — only when a product-owned policy allows it — materializes one detached
``BrainIntentRouteTicket`` naming the existing local product owner that may process
that advisory intent next.

A BE3 route ticket is not an execution admission.  This module deliberately does
not invoke the route owner, create a RuntimePlan, dispatch Runner/InputService,
refresh capture, write memory, mutate SceneState/CognitiveState, admit a learned
capability, open Honeycomb networking, or own a task scheduler.  In particular,
``PROPOSE_ACTION`` and ``PROPOSE_MEMORY`` remain inert downstream candidates.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import time
from typing import Any, Iterable, Mapping

from automation_studio.brain_embodiment_contract import (
    BRAIN_INTENT_KINDS,
    BrainAuthorityFence,
    BrainTurnRequest,
    BrainTurnResponse,
)
from automation_studio.brain_capability_invocation_mediation import BrainCapabilityHandleRecord


BRAIN_INTENT_ADMISSION_ROUTING_CONTRACT = (
    "be3_exact_current_be0_response_request_binding_product_owned_allowlist_grounded_"
    "evidence_constraint_and_subject_refs_one_process_local_route_ticket_per_turn_"
    "fixed_local_product_owner_mapping_no_owner_invocation_no_execution_runtimeplan_"
    "runner_input_capture_memory_write_scene_or_cognitive_truth_capability_admission_"
    "trust_network_second_scheduler_or_fallback_authority_authoritative_subject_catalog_"
    "fresh_evidence_trusted_reobservation_exact_readonly_bootstrap_and_product_owned_capability_handle_mediation_v0_4"
)
BRAIN_INTENT_ADMISSION_SCOPE_SCHEMA = "brain_intent_admission_scope_v0_4"
BRAIN_INTENT_ROUTE_POLICY_SCHEMA = "brain_intent_route_policy_v0_1"
BRAIN_INTENT_ROUTE_TICKET_SCHEMA = "brain_intent_route_ticket_v0_1"
BRAIN_INTENT_ADMISSION_RESULT_SCHEMA = "brain_intent_admission_result_v0_1"

ADMISSION_STATUS = "LOCAL_ROUTE_ADMITTED_BRAIN_INTENT_CANDIDATE"

# These are stable *local owner names*, not callable endpoints.  BE3 only chooses a
# typed destination.  Later slices decide how/when each owner is actually invoked.
ROUTE_SPECS: Mapping[str, tuple[str, str]] = {
    "RESPOND": ("resident.conversation.response_candidate", "CONVERSATION_OUTPUT_CANDIDATE"),
    "ASK_USER": ("resident.conversation.user_query_candidate", "USER_QUERY_CANDIDATE"),
    "REQUEST_OBSERVATION": ("resident.cognition.observation_request", "OBSERVATION_REQUEST_CANDIDATE"),
    "REQUEST_REASONING": ("resident.cognition.reasoning_request", "REASONING_REQUEST_CANDIDATE"),
    "REQUEST_HONEYCOMB_DELIBERATION": (
        "honeycomb.local.deliberation_request",
        "HONEYCOMB_DELIBERATION_REQUEST_CANDIDATE",
    ),
    "PROPOSE_ACTION": ("canonical_product.action_candidate_admission", "ACTION_PROPOSAL_CANDIDATE"),
    "SELECT_SKILL": ("canonical_product.action_candidate_admission", "SKILL_SELECTION_CANDIDATE"),
    "PROPOSE_MEMORY": ("memory.review_candidate", "MEMORY_PROPOSAL_CANDIDATE"),
    "PROPOSE_TASK_PLAN": ("project.task_plan.review_candidate", "TASK_PLAN_PROPOSAL_CANDIDATE"),
    "WAIT": ("brain_task.session_control_candidate", "SESSION_WAIT_CANDIDATE"),
    "CANCEL": ("brain_task.session_control_candidate", "SESSION_CANCEL_CANDIDATE"),
    "COMPLETE": ("brain_task.session_control_candidate", "SESSION_COMPLETE_CANDIDATE"),
}

# Intents that could eventually influence body state must be tied to at least one
# fact the current BE0 request actually exposed.  Conversation-only responses and
# session-control signals may be grounded by the exact request/goal binding alone.
DEFAULT_REQUIRE_GROUNDED_EVIDENCE = frozenset(
    {
        "REQUEST_OBSERVATION",
        "REQUEST_REASONING",
        "REQUEST_HONEYCOMB_DELIBERATION",
        "PROPOSE_ACTION",
        "PROPOSE_MEMORY",
    }
)


class BrainIntentAdmissionRoutingError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _ticket_id(value: Mapping[str, Any]) -> str:
    return "brain.route." + sha256(_canonical_json(dict(value)).encode("utf-8")).hexdigest()[:32]


def _stable_text(value: Any, *, code: str, allow_empty: bool = False, limit: int = 512) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise BrainIntentAdmissionRoutingError(code)
    return text


def _safe_fence(fence: BrainAuthorityFence) -> bool:
    return bool(
        fence.explicit_local_admission_required
        and fence.canonical_product_path_required
        and not fence.execution_authority
        and not fence.runtime_plan_authority
        and not fence.runner_authority
        and not fence.input_authority
        and not fence.shell_authority
        and not fence.memory_write_authority
        and not fence.capability_admission_authority
        and not fence.scene_truth_authority
        and not fence.trust_authority
        and not fence.network_authority
    )


@dataclass(frozen=True, slots=True)
class BrainIntentAdmissionScope:
    """Product-owned identity of the brain turn that is *currently* routable."""

    session_id: str
    turn_id: str
    goal_ref: str
    context_digest: str
    authoritative_subject_refs: tuple[str, ...] = ()
    authoritative_capability_pairs: tuple[tuple[str, str], ...] = ()
    authoritative_readonly_capability_pairs: tuple[tuple[str, str], ...] = ()
    authoritative_capability_handles: tuple[BrainCapabilityHandleRecord, ...] = ()
    schema: str = BRAIN_INTENT_ADMISSION_SCOPE_SCHEMA
    product_owned: bool = True
    provider_declared: bool = False

    @classmethod
    def from_request(
        cls,
        request: BrainTurnRequest,
        *,
        authoritative_subject_refs: Iterable[str] = (),
        authoritative_capability_pairs: Iterable[tuple[str, str]] = (),
        authoritative_readonly_capability_pairs: Iterable[tuple[str, str]] = (),
        authoritative_capability_handles: Iterable[BrainCapabilityHandleRecord] = (),
    ) -> "BrainIntentAdmissionScope":
        if not isinstance(request, BrainTurnRequest):
            raise BrainIntentAdmissionRoutingError("BE3_REQUEST_TYPE_INVALID")
        subjects: list[str] = []
        for raw in authoritative_subject_refs:
            value = _stable_text(raw, code="BE3_AUTHORITATIVE_SUBJECT_REF_INVALID")
            if value not in subjects:
                subjects.append(value)
        if len(subjects) > 512:
            raise BrainIntentAdmissionRoutingError("BE3_AUTHORITATIVE_SUBJECT_REF_BUDGET_EXCEEDED")
        capability_pairs: list[tuple[str, str]] = []
        for raw_pair in authoritative_capability_pairs:
            if not isinstance(raw_pair, (tuple, list)) or len(raw_pair) != 2:
                raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_PAIR_INVALID")
            subject = _stable_text(raw_pair[0], code="BE3_CAPABILITY_SUBJECT_INVALID")
            candidate = _stable_text(raw_pair[1], code="BE3_CAPABILITY_CANDIDATE_INVALID")
            pair = (subject, candidate)
            if pair not in capability_pairs:
                capability_pairs.append(pair)
        if len(capability_pairs) > 512:
            raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_PAIR_BUDGET_EXCEEDED")
        if any(subject not in subjects for subject, _ in capability_pairs):
            raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_SUBJECT_NOT_AUTHORITATIVE")
        readonly_pairs: list[tuple[str, str]] = []
        for raw_pair in authoritative_readonly_capability_pairs:
            if not isinstance(raw_pair, (tuple, list)) or len(raw_pair) != 2:
                raise BrainIntentAdmissionRoutingError("BE3_READONLY_CAPABILITY_PAIR_INVALID")
            subject = _stable_text(raw_pair[0], code="BE3_READONLY_CAPABILITY_SUBJECT_INVALID")
            candidate = _stable_text(raw_pair[1], code="BE3_READONLY_CAPABILITY_CANDIDATE_INVALID")
            pair = (subject, candidate)
            if pair not in readonly_pairs:
                readonly_pairs.append(pair)
        if len(readonly_pairs) > 512:
            raise BrainIntentAdmissionRoutingError("BE3_READONLY_CAPABILITY_PAIR_BUDGET_EXCEEDED")
        if any(subject not in subjects for subject, _ in readonly_pairs):
            raise BrainIntentAdmissionRoutingError("BE3_READONLY_CAPABILITY_SUBJECT_NOT_AUTHORITATIVE")
        if capability_pairs and any(pair not in capability_pairs for pair in readonly_pairs):
            raise BrainIntentAdmissionRoutingError("BE3_READONLY_CAPABILITY_PAIR_NOT_IN_AUTHORITATIVE_CATALOG")
        handle_records: list[BrainCapabilityHandleRecord] = []
        seen_handles: set[str] = set()
        for raw_record in authoritative_capability_handles:
            if not isinstance(raw_record, BrainCapabilityHandleRecord):
                raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_HANDLE_RECORD_INVALID")
            if raw_record.session_id != request.session_id:
                raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_HANDLE_SESSION_MISMATCH")
            if raw_record.capability_handle in seen_handles:
                raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_HANDLE_DUPLICATE")
            if capability_pairs and raw_record.authoritative_pair not in capability_pairs:
                raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_HANDLE_PAIR_NOT_IN_AUTHORITATIVE_CATALOG")
            if raw_record.read_only_bootstrap and readonly_pairs and raw_record.authoritative_pair not in readonly_pairs:
                raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_HANDLE_READONLY_PAIR_MISMATCH")
            seen_handles.add(raw_record.capability_handle)
            handle_records.append(raw_record)
        if len(handle_records) > 512:
            raise BrainIntentAdmissionRoutingError("BE3_CAPABILITY_HANDLE_BUDGET_EXCEEDED")
        return cls(
            session_id=request.session_id,
            turn_id=request.turn_id,
            goal_ref=request.goal_ref,
            context_digest=request.context_digest,
            authoritative_subject_refs=tuple(subjects),
            authoritative_capability_pairs=tuple(capability_pairs),
            authoritative_readonly_capability_pairs=tuple(readonly_pairs),
            authoritative_capability_handles=tuple(handle_records),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "goal_ref": self.goal_ref,
            "context_digest": self.context_digest,
            "authoritative_subject_refs": list(self.authoritative_subject_refs),
            "authoritative_capability_pairs": [list(item) for item in self.authoritative_capability_pairs],
            "authoritative_readonly_capability_pairs": [list(item) for item in self.authoritative_readonly_capability_pairs],
            "authoritative_capability_handles": [item.internal_dict() for item in self.authoritative_capability_handles],
            "product_owned": True,
            "provider_declared": False,
        }


@dataclass(frozen=True, slots=True)
class BrainIntentRoutePolicy:
    """Explicit product-owned route allowlist. There is no implicit fallback."""

    allowed_intent_kinds: tuple[str, ...] = tuple(sorted(BRAIN_INTENT_KINDS))
    available_route_owners: tuple[str, ...] = tuple(sorted({owner for owner, _ in ROUTE_SPECS.values()}))
    require_grounded_evidence_for: tuple[str, ...] = tuple(sorted(DEFAULT_REQUIRE_GROUNDED_EVIDENCE))
    minimum_confidence: float = 0.0
    schema: str = BRAIN_INTENT_ROUTE_POLICY_SCHEMA
    product_owned: bool = True
    provider_mutable: bool = False

    def __post_init__(self) -> None:
        intents = tuple(str(item).strip() for item in self.allowed_intent_kinds)
        if not intents or len(intents) != len(set(intents)) or any(item not in BRAIN_INTENT_KINDS for item in intents):
            raise BrainIntentAdmissionRoutingError("BE3_POLICY_INTENT_ALLOWLIST_INVALID")
        owners = tuple(str(item).strip() for item in self.available_route_owners)
        known_owners = {owner for owner, _ in ROUTE_SPECS.values()}
        if len(owners) != len(set(owners)) or any(item not in known_owners for item in owners):
            raise BrainIntentAdmissionRoutingError("BE3_POLICY_ROUTE_OWNER_ALLOWLIST_INVALID")
        grounded = tuple(str(item).strip() for item in self.require_grounded_evidence_for)
        if len(grounded) != len(set(grounded)) or any(item not in BRAIN_INTENT_KINDS for item in grounded):
            raise BrainIntentAdmissionRoutingError("BE3_POLICY_GROUNDED_EVIDENCE_SET_INVALID")
        if isinstance(self.minimum_confidence, bool) or not isinstance(self.minimum_confidence, (int, float)):
            raise BrainIntentAdmissionRoutingError("BE3_POLICY_MINIMUM_CONFIDENCE_INVALID")
        if not 0.0 <= float(self.minimum_confidence) <= 1.0:
            raise BrainIntentAdmissionRoutingError("BE3_POLICY_MINIMUM_CONFIDENCE_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "allowed_intent_kinds": list(self.allowed_intent_kinds),
            "available_route_owners": list(self.available_route_owners),
            "require_grounded_evidence_for": list(self.require_grounded_evidence_for),
            "minimum_confidence": float(self.minimum_confidence),
            "product_owned": True,
            "provider_mutable": False,
        }


@dataclass(frozen=True, slots=True)
class BrainIntentRouteTicket:
    route_ticket_id: str
    request_id: str
    session_id: str
    turn_id: str
    goal_ref: str
    context_digest: str
    provider_id: str
    model_id: str
    intent_kind: str
    route_owner: str
    route_effect: str
    summary: str
    subject_ref: str
    candidate_ref: str
    evidence_refs: tuple[str, ...]
    constraint_refs: tuple[str, ...]
    confidence: float
    admitted_at_ms: int
    arguments: Mapping[str, Any] = field(default_factory=dict)
    schema: str = BRAIN_INTENT_ROUTE_TICKET_SCHEMA
    contract: str = BRAIN_INTENT_ADMISSION_ROUTING_CONTRACT
    admission_status: str = ADMISSION_STATUS

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "admission_status": self.admission_status,
            "route_ticket_id": self.route_ticket_id,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "goal_ref": self.goal_ref,
            "context_digest": self.context_digest,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "intent_kind": self.intent_kind,
            "route_owner": self.route_owner,
            "route_effect": self.route_effect,
            "summary": self.summary,
            "subject_ref": self.subject_ref,
            "candidate_ref": self.candidate_ref,
            "evidence_refs": list(self.evidence_refs),
            "constraint_refs": list(self.constraint_refs),
            "confidence": float(self.confidence),
            "admitted_at_ms": int(self.admitted_at_ms),
            "arguments": dict(self.arguments),
            "candidate_only": True,
            "route_only": True,
            "route_owner_invoked": False,
            "downstream_effect_admitted": False,
            "automatic_submission": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "shell_authority": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "cognitive_state_write_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
            "scheduler_present": False,
            "automatic_retry": False,
            "automatic_fallback": False,
        }


@dataclass(frozen=True, slots=True)
class BrainIntentAdmissionResult:
    ok: bool
    admitted: bool
    outcome: str
    reason: str
    ticket: BrainIntentRouteTicket | None = None
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    schema: str = BRAIN_INTENT_ADMISSION_RESULT_SCHEMA
    contract: str = BRAIN_INTENT_ADMISSION_ROUTING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "admitted": bool(self.admitted),
            "outcome": self.outcome,
            "reason": self.reason,
            "ticket": self.ticket.to_dict() if self.ticket is not None else None,
            "diagnostics": dict(self.diagnostics),
            "route_owner_invoked": False,
            "downstream_effect_admitted": False,
            "execution_authority": False,
            "runtime_plan_created": False,
            "runner_dispatched": False,
            "input_authority": False,
            "capture_authority": False,
            "memory_mutated": False,
            "scene_state_mutated": False,
            "cognitive_state_mutated": False,
            "capability_admitted": False,
            "trust_authority": False,
            "network_authority": False,
            "scheduler_present": False,
            "authoritative_subject_catalog_supported": True,
            "current_prompt_visibility_is_not_subject_authority": True,
            "fresh_evidence_required_for_effectful_grounding": True,
            "trusted_reobservation_bootstrap_supported": True,
            "stale_scene_retimestamping_present": False,
        }


class BrainIntentAdmissionRouter:
    """Process-local BE3 admission ledger and fixed typed route resolver."""

    def __init__(self, policy: BrainIntentRoutePolicy | None = None) -> None:
        self._policy = policy or BrainIntentRoutePolicy()
        self._admitted_turn_keys: set[tuple[str, str, str]] = set()
        self._counters = {"attempted": 0, "admitted": 0, "rejected": 0, "replayed": 0}
        self._last_reason = ""

    @property
    def policy(self) -> BrainIntentRoutePolicy:
        return self._policy

    @staticmethod
    def _reject(reason: str, diagnostics: Mapping[str, Any] | None = None) -> BrainIntentAdmissionResult:
        return BrainIntentAdmissionResult(
            ok=True,
            admitted=False,
            outcome="REJECTED",
            reason=reason,
            diagnostics=dict(diagnostics or {}),
        )

    def admit(
        self,
        request: BrainTurnRequest,
        response: BrainTurnResponse,
        *,
        current_scope: BrainIntentAdmissionScope,
        now_ms: int | None = None,
    ) -> BrainIntentAdmissionResult:
        self._counters["attempted"] += 1
        now = int(now_ms if now_ms is not None else time.time() * 1000)

        if not isinstance(request, BrainTurnRequest) or not isinstance(response, BrainTurnResponse):
            self._counters["rejected"] += 1
            self._last_reason = "BE3_REQUEST_RESPONSE_TYPE_INVALID"
            return self._reject(self._last_reason)
        if not isinstance(current_scope, BrainIntentAdmissionScope):
            self._counters["rejected"] += 1
            self._last_reason = "BE3_CURRENT_SCOPE_INVALID"
            return self._reject(self._last_reason)
        if request.expires_at_ms < now:
            self._counters["rejected"] += 1
            self._last_reason = "BE3_REQUEST_EXPIRED"
            return self._reject(self._last_reason)
        if not _safe_fence(request.authority) or not _safe_fence(response.authority):
            self._counters["rejected"] += 1
            self._last_reason = "BE3_AUTHORITY_FENCE_INVALID"
            return self._reject(self._last_reason)

        expected = (
            ("session_id", request.session_id, response.session_id, current_scope.session_id),
            ("turn_id", request.turn_id, response.turn_id, current_scope.turn_id),
            ("goal_ref", request.goal_ref, response.goal_ref, current_scope.goal_ref),
            ("context_digest", request.context_digest, response.context_digest, current_scope.context_digest),
        )
        for field_name, request_value, response_value, current_value in expected:
            if request_value != response_value:
                self._counters["rejected"] += 1
                self._last_reason = f"BE3_RESPONSE_{field_name.upper()}_MISMATCH"
                return self._reject(self._last_reason)
            if request_value != current_value:
                self._counters["rejected"] += 1
                self._last_reason = f"BE3_CURRENT_{field_name.upper()}_SUPERSEDED"
                return self._reject(self._last_reason)
        if response.request_id != request.request_id:
            self._counters["rejected"] += 1
            self._last_reason = "BE3_RESPONSE_REQUEST_ID_MISMATCH"
            return self._reject(self._last_reason)
        if response.disposition != "CANDIDATE" or response.intent is None:
            self._counters["rejected"] += 1
            self._last_reason = "BE3_PROVIDER_RESPONSE_NOT_CANDIDATE"
            return self._reject(self._last_reason)

        intent = response.intent
        if intent.intent_kind not in ROUTE_SPECS or intent.intent_kind not in set(self._policy.allowed_intent_kinds):
            self._counters["rejected"] += 1
            self._last_reason = "BE3_INTENT_NOT_ALLOWED"
            return self._reject(self._last_reason, {"intent_kind": intent.intent_kind})
        if float(intent.confidence) < float(self._policy.minimum_confidence):
            self._counters["rejected"] += 1
            self._last_reason = "BE3_INTENT_CONFIDENCE_BELOW_LOCAL_POLICY"
            return self._reject(self._last_reason)

        route_owner, route_effect = ROUTE_SPECS[intent.intent_kind]
        if route_owner not in set(self._policy.available_route_owners):
            self._counters["rejected"] += 1
            self._last_reason = "BE3_ROUTE_OWNER_UNAVAILABLE"
            return self._reject(self._last_reason, {"route_owner": route_owner})

        context_refs = {item.ref for item in request.context_items}
        evidence_context_refs = {
            item.ref
            for item in request.context_items
            if item.kind in {"FRESH_EVIDENCE", "WORLD_STATE", "RECENT_ACTION_RESULT", "COGNITIVE_STATE", "HONEYCOMB_ADVICE"}
            and item.freshness == "FRESH"
        }
        # Re-observation remains a separate non-tool route.  It may bootstrap from
        # current body/authority facts without re-timestamping stale world evidence.
        observation_bootstrap_refs = {
            item.ref
            for item in request.context_items
            if item.kind in {"AUTHORITY", "SELF_CONTEXT", "AVAILABLE_CAPABILITY"}
            and item.freshness in {"FRESH", "NOT_APPLICABLE"}
        }
        constraint_context_refs = {item.ref for item in request.context_items if item.kind == "CONSTRAINT"}
        if request.constraints:
            constraint_context_refs.add("brain.constraints.current-turn")

        resolved_subject_ref = str(intent.subject_ref or "")
        resolved_candidate_ref = str(intent.candidate_ref or "")
        resolved_evidence_refs = tuple(intent.evidence_refs)
        resolved_constraint_refs = tuple(intent.constraint_refs)
        if intent.intent_kind == "SELECT_SKILL":
            # Selection can cite historical context, but grants no action work.
            # Exact approved Registry identity is still local product authority.
            cards = {item.ref for item in request.context_items
                if item.kind == "AVAILABLE_CAPABILITY" and item.source_schema == "learned_capability_registry_entry_v0_1"}
            if intent.subject_ref not in cards or intent.candidate_ref != intent.subject_ref or intent.arguments:
                return self._reject("BE3_SKILL_SELECTION_IDENTITY_INVALID")
        trusted_readonly_capability_bootstrap = False
        capability_handle_mediation_used = False
        resolved_capability_handle = ""

        # RTU1R product path: one opaque product-issued capability_handle is the only
        # Brain-authored capability identity.  BE3 resolves it to the exact internal
        # pair and owns grounding/provenance.  This makes a mixed capability/binding
        # candidate structurally impossible instead of asking the model to reproduce
        # Koyori-private wiring correctly.
        handle_records = {
            item.capability_handle: item for item in current_scope.authoritative_capability_handles
        }
        if intent.intent_kind == "REQUEST_REASONING" and handle_records:
            capability_handle_mediation_used = True
            resolved_capability_handle = _stable_text(
                intent.capability_handle,
                code="BE3_CAPABILITY_HANDLE_INVALID",
                allow_empty=True,
            )
            if not resolved_capability_handle:
                self._counters["rejected"] += 1
                self._last_reason = "BE3_CAPABILITY_HANDLE_REQUIRED"
                return self._reject(self._last_reason)
            if any(
                (
                    bool(intent.subject_ref),
                    bool(intent.candidate_ref),
                    bool(intent.evidence_refs),
                    bool(intent.constraint_refs),
                )
            ):
                self._counters["rejected"] += 1
                self._last_reason = "BE3_PROVIDER_INTERNAL_CAPABILITY_WIRING_FORBIDDEN"
                return self._reject(
                    self._last_reason,
                    {
                        "provider_supplied_subject_ref": bool(intent.subject_ref),
                        "provider_supplied_candidate_ref": bool(intent.candidate_ref),
                        "provider_supplied_evidence_refs": bool(intent.evidence_refs),
                        "provider_supplied_constraint_refs": bool(intent.constraint_refs),
                    },
                )
            record = handle_records.get(resolved_capability_handle)
            if record is None:
                self._counters["rejected"] += 1
                self._last_reason = "BE3_CAPABILITY_HANDLE_NOT_AUTHORIZED"
                return self._reject(self._last_reason)
            if record.session_id != request.session_id:
                self._counters["rejected"] += 1
                self._last_reason = "BE3_CAPABILITY_HANDLE_SESSION_MISMATCH"
                return self._reject(self._last_reason)
            if record.availability_state != "AVAILABLE":
                self._counters["rejected"] += 1
                self._last_reason = "BE3_CAPABILITY_HANDLE_UNAVAILABLE"
                return self._reject(
                    self._last_reason,
                    {"availability_state": record.availability_state},
                )
            resolved_subject_ref, resolved_candidate_ref = record.authoritative_pair
            # HF15 survives as a host-side invariant.  A valid handle must always
            # resolve to one exact product registration.  Never guess/correct a pair.
            if record.authoritative_pair not in set(current_scope.authoritative_capability_pairs):
                self._counters["rejected"] += 1
                self._last_reason = "BE3_RESOLVED_CAPABILITY_BINDING_PAIR_INVALID"
                return self._reject(self._last_reason)
            trusted_readonly_capability_bootstrap = bool(record.read_only_bootstrap)
            if trusted_readonly_capability_bootstrap:
                resolved_evidence_refs = ()
            else:
                if not evidence_context_refs:
                    self._counters["rejected"] += 1
                    self._last_reason = "BE3_GROUNDED_EVIDENCE_REQUIRED"
                    return self._reject(
                        self._last_reason,
                        {"fresh_evidence_count": 0, "grounding_owned_by_product": True},
                    )
                # HF16 survives as host-owned provenance parity: only current fresh
                # top-level evidence can be attached; capability descriptors never are.
                resolved_evidence_refs = tuple(sorted(evidence_context_refs))
            resolved_constraint_refs = tuple(sorted(constraint_context_refs))
        else:
            # Legacy BE3 semantics remain for historical deterministic contracts and
            # non-REQUEST_REASONING intent kinds.  The Resident product path supplies
            # handle records, so replaceable Brains do not use this identity surface.
            ungrounded_evidence = sorted(set(intent.evidence_refs) - context_refs)
            if ungrounded_evidence:
                self._counters["rejected"] += 1
                self._last_reason = "BE3_EVIDENCE_REF_NOT_IN_CURRENT_CONTEXT"
                return self._reject(self._last_reason, {"refs": ungrounded_evidence})
            ungrounded_constraints = sorted(set(intent.constraint_refs) - constraint_context_refs)
            if ungrounded_constraints:
                self._counters["rejected"] += 1
                self._last_reason = "BE3_CONSTRAINT_REF_NOT_IN_CURRENT_CONTEXT"
                return self._reject(self._last_reason, {"refs": ungrounded_constraints})

            if intent.intent_kind == "REQUEST_REASONING" and current_scope.authoritative_capability_pairs:
                if (intent.subject_ref, intent.candidate_ref) not in set(current_scope.authoritative_capability_pairs):
                    self._counters["rejected"] += 1
                    self._last_reason = "BE3_CAPABILITY_BINDING_PAIR_NOT_AUTHORIZED"
                    return self._reject(
                        self._last_reason,
                        {"authoritative_capability_pair_count": len(current_scope.authoritative_capability_pairs)},
                    )

            # HF16 legacy parity: if a provider explicitly claims evidence, it must be
            # current fresh evidence, never AVAILABLE_CAPABILITY or another descriptor.
            if intent.intent_kind == "REQUEST_REASONING" and intent.evidence_refs:
                nonfresh_reasoning_refs = sorted(set(intent.evidence_refs) - evidence_context_refs)
                if nonfresh_reasoning_refs:
                    self._counters["rejected"] += 1
                    self._last_reason = "BE3_REASONING_EVIDENCE_REF_NOT_CURRENT_FRESH"
                    return self._reject(self._last_reason, {"refs": nonfresh_reasoning_refs})

            if intent.intent_kind in set(self._policy.require_grounded_evidence_for):
                grounded_refs = evidence_context_refs
                if intent.intent_kind == "REQUEST_OBSERVATION":
                    grounded_refs = grounded_refs | observation_bootstrap_refs
                elif intent.intent_kind == "REQUEST_REASONING":
                    trusted_readonly_capability_bootstrap = (
                        (intent.subject_ref, intent.candidate_ref)
                        in set(current_scope.authoritative_readonly_capability_pairs)
                    )
                if (
                    not trusted_readonly_capability_bootstrap
                    and (not intent.evidence_refs or not set(intent.evidence_refs).intersection(grounded_refs))
                ):
                    self._counters["rejected"] += 1
                    self._last_reason = "BE3_GROUNDED_EVIDENCE_REQUIRED"
                    return self._reject(
                        self._last_reason,
                        {
                            "fresh_evidence_count": len(evidence_context_refs),
                            "observation_bootstrap_count": len(observation_bootstrap_refs),
                            "readonly_capability_bootstrap_pair_count": len(current_scope.authoritative_readonly_capability_pairs),
                        },
                    )

        # Subject/binding identity used downstream is now resolved product truth for
        # REQUEST_REASONING.  Other intents retain the existing current-context rules.
        allowed_subject_refs = context_refs | set(current_scope.authoritative_subject_refs) | {request.goal_ref}
        subject_optional = intent.intent_kind in {"RESPOND", "ASK_USER", "WAIT", "CANCEL", "COMPLETE"}
        if resolved_subject_ref:
            if resolved_subject_ref not in allowed_subject_refs:
                self._counters["rejected"] += 1
                self._last_reason = "BE3_SUBJECT_REF_NOT_IN_CURRENT_CONTEXT"
                return self._reject(self._last_reason)
        elif not subject_optional:
            self._counters["rejected"] += 1
            self._last_reason = "BE3_SUBJECT_REF_REQUIRED"
            return self._reject(self._last_reason)

        candidate_ref = _stable_text(
            resolved_candidate_ref,
            code="BE3_CANDIDATE_REF_INVALID",
            allow_empty=False,
        )
        replay_key = (request.session_id, request.turn_id, candidate_ref)
        if replay_key in self._admitted_turn_keys:
            self._counters["replayed"] += 1
            self._counters["rejected"] += 1
            self._last_reason = "BE3_ROUTE_REPLAY_REJECTED"
            return self._reject(self._last_reason)

        ticket_seed = {
            "request_id": request.request_id,
            "session_id": request.session_id,
            "turn_id": request.turn_id,
            "goal_ref": request.goal_ref,
            "context_digest": request.context_digest,
            "provider_id": response.provider_id,
            "model_id": response.model_id,
            "intent_kind": intent.intent_kind,
            "route_owner": route_owner,
            "route_effect": route_effect,
            "candidate_ref": candidate_ref,
            "capability_handle": resolved_capability_handle,
            "arguments_digest": sha256(_canonical_json(dict(intent.arguments)).encode("utf-8")).hexdigest(),
        }
        ticket = BrainIntentRouteTicket(
            route_ticket_id=_ticket_id(ticket_seed),
            request_id=request.request_id,
            session_id=request.session_id,
            turn_id=request.turn_id,
            goal_ref=request.goal_ref,
            context_digest=request.context_digest,
            provider_id=response.provider_id,
            model_id=response.model_id,
            intent_kind=intent.intent_kind,
            route_owner=route_owner,
            route_effect=route_effect,
            summary=_stable_text(intent.summary, code="BE3_INTENT_SUMMARY_INVALID", limit=2_000),
            subject_ref=resolved_subject_ref,
            candidate_ref=candidate_ref,
            evidence_refs=resolved_evidence_refs,
            constraint_refs=resolved_constraint_refs,
            confidence=float(intent.confidence),
            admitted_at_ms=now,
            arguments=dict(intent.arguments),
        )
        self._admitted_turn_keys.add(replay_key)
        self._counters["admitted"] += 1
        self._last_reason = "BE3_LOCAL_ROUTE_ADMITTED"
        return BrainIntentAdmissionResult(
            ok=True,
            admitted=True,
            outcome="ROUTED_CANDIDATE",
            reason=self._last_reason,
            ticket=ticket,
            diagnostics={
                "route_owner": route_owner,
                "route_effect": route_effect,
                "grounded_evidence_count": len(resolved_evidence_refs),
                "grounded_constraint_count": len(resolved_constraint_refs),
                "capability_handle_mediation_used": bool(capability_handle_mediation_used),
                "capability_handle": resolved_capability_handle,
                "provider_authored_binding_identity": False if capability_handle_mediation_used else bool(intent.candidate_ref),
                "host_owned_grounding_provenance": bool(capability_handle_mediation_used),
                "authoritative_subject_catalog_count": len(current_scope.authoritative_subject_refs),
                "subject_visible_in_current_turn": bool(resolved_subject_ref in context_refs),
                "subject_admitted_from_authoritative_catalog": bool(
                    resolved_subject_ref and resolved_subject_ref not in context_refs and resolved_subject_ref in current_scope.authoritative_subject_refs
                ),
                "trusted_reobservation_bootstrap_used": bool(
                    intent.intent_kind == "REQUEST_OBSERVATION"
                    and set(intent.evidence_refs).intersection(observation_bootstrap_refs)
                    and not set(intent.evidence_refs).intersection(evidence_context_refs)
                ),
                "trusted_readonly_capability_bootstrap_used": bool(trusted_readonly_capability_bootstrap),
            },
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": "brain_intent_admission_router_diagnostics_v0_1",
            "contract": BRAIN_INTENT_ADMISSION_ROUTING_CONTRACT,
            "attempted_count": int(self._counters["attempted"]),
            "admitted_count": int(self._counters["admitted"]),
            "rejected_count": int(self._counters["rejected"]),
            "replay_rejected_count": int(self._counters["replayed"]),
            "admitted_turn_key_count": len(self._admitted_turn_keys),
            "last_reason": self._last_reason,
            "route_owner_invocation_present": False,
            "execution_dispatch_present": False,
            "runtime_plan_creation_present": False,
            "runner_dispatch_present": False,
            "input_authority": False,
            "capture_authority": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "cognitive_state_write_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
            "scheduler_present": False,
            "exact_readonly_capability_bootstrap_supported": True,
            "effectful_reasoning_still_requires_fresh_evidence": True,
        }


def brain_intent_admission_routing_authority_facts() -> dict[str, Any]:
    return {
        "schema": "brain_intent_admission_routing_authority_facts_v0_1",
        "contract": BRAIN_INTENT_ADMISSION_ROUTING_CONTRACT,
        "typed_local_admission_present": True,
        "fixed_product_owner_routing_present": True,
        "route_owner_invocation_present": False,
        "downstream_effect_admission_present": False,
        "execution_authority": False,
        "runtime_plan_creation_present": False,
        "runner_dispatch_present": False,
        "input_authority": False,
        "capture_authority": False,
        "shell_authority": False,
        "memory_write_authority": False,
        "scene_truth_authority": False,
        "cognitive_state_write_authority": False,
        "capability_admission_authority": False,
        "trust_authority": False,
        "network_authority": False,
        "second_scheduler_present": False,
        "automatic_retry_present": False,
        "automatic_fallback_present": False,
        "exact_readonly_capability_bootstrap_supported": True,
        "effectful_reasoning_still_requires_fresh_evidence": True,
    }


__all__ = [
    "BRAIN_INTENT_ADMISSION_ROUTING_CONTRACT",
    "BRAIN_INTENT_ADMISSION_SCOPE_SCHEMA",
    "BRAIN_INTENT_ROUTE_POLICY_SCHEMA",
    "BRAIN_INTENT_ROUTE_TICKET_SCHEMA",
    "BRAIN_INTENT_ADMISSION_RESULT_SCHEMA",
    "ADMISSION_STATUS",
    "ROUTE_SPECS",
    "DEFAULT_REQUIRE_GROUNDED_EVIDENCE",
    "BrainIntentAdmissionRoutingError",
    "BrainIntentAdmissionScope",
    "BrainIntentRoutePolicy",
    "BrainIntentRouteTicket",
    "BrainIntentAdmissionResult",
    "BrainIntentAdmissionRouter",
    "brain_intent_admission_routing_authority_facts",
]
