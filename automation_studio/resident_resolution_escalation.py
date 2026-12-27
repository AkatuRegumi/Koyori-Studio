from __future__ import annotations

"""Typed terminal resolution escalation for bounded Resident clarification chains.

Phase18F creates the handoff when the local clarification root-chain budget is
exhausted.  Phase18G may consume it with at most one separately-authorized
higher-model advisory attempt.  The handoff itself remains a control-plane fact:
it never owns browser/desktop input, shell, RuntimePlan, Runner, Blueprint
mutation, or Strategy Memory.
"""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from typing import Any

RESIDENT_RESOLUTION_ESCALATION_SCHEMA = "resident_resolution_escalation_handoff_v0_2"
RESIDENT_RESOLUTION_ESCALATION_CONTRACT = (
    "clarification_chain_budget_exhaustion_to_typed_terminal_resolution_handoff_"
    "at_most_one_separately_authorized_higher_model_advisory_attempt_then_human_"
    "intervention_no_recursive_clarification_no_recursive_higher_model_no_desktop_"
    "authority_no_runtimeplan_no_runner_no_input_no_shell_no_memory_write_v0_2"
)
RESOLUTION_STATUS_PENDING = "PENDING_EXTERNAL_RESOLUTION"
RESOLUTION_STATUS_HIGHER_MODEL_NEW_REQUEST = "HIGHER_MODEL_NEW_REQUEST_CREATED"
RESOLUTION_STATUS_HUMAN_REQUIRED = "HUMAN_INTERVENTION_REQUIRED"
RESOLUTION_REASON_CLARIFICATION_BUDGET = "CLARIFICATION_CHAIN_BUDGET_EXHAUSTED"
RESOLUTION_ROUTE_HIGHER_MODEL = "HIGHER_MODEL"
RESOLUTION_ROUTE_HUMAN = "HUMAN_INTERVENTION"
DEFAULT_RESOLUTION_ROUTES = (RESOLUTION_ROUTE_HIGHER_MODEL, RESOLUTION_ROUTE_HUMAN)
MAX_HIGHER_MODEL_ATTEMPTS_PER_ESCALATION = 1


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


@dataclass(frozen=True, slots=True)
class ResidentResolutionEscalationHandoff:
    escalation_id: str
    chain_id: str
    root_request_id: str
    parent_request_id: str
    chain_depth: int
    max_chain_depth: int
    created_at_ms: int
    reason_code: str = RESOLUTION_REASON_CLARIFICATION_BUDGET
    status: str = RESOLUTION_STATUS_PENDING
    preferred_routes: tuple[str, ...] = DEFAULT_RESOLUTION_ROUTES
    higher_model_attempts_used: int = 0
    higher_model_provider_id: str = ""
    higher_model_model_id: str = ""
    higher_model_request_id: str = ""
    higher_model_request_sha256: str = ""
    higher_model_response_sha256: str = ""
    higher_model_elapsed_ms: int = 0
    higher_model_new_request_id: str = ""
    human_intervention_reason: str = ""
    resolved_at_ms: int = 0
    schema: str = RESIDENT_RESOLUTION_ESCALATION_SCHEMA
    contract: str = RESIDENT_RESOLUTION_ESCALATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        pending = self.status == RESOLUTION_STATUS_PENDING
        human_required = self.status == RESOLUTION_STATUS_HUMAN_REQUIRED
        higher_model_new_request = self.status == RESOLUTION_STATUS_HIGHER_MODEL_NEW_REQUEST
        return {
            "schema": self.schema,
            "contract": self.contract,
            "escalation_id": self.escalation_id,
            "chain_id": self.chain_id,
            "root_request_id": self.root_request_id,
            "parent_request_id": self.parent_request_id,
            "chain_depth": int(self.chain_depth),
            "max_chain_depth": int(self.max_chain_depth),
            "created_at_ms": int(self.created_at_ms),
            "reason_code": self.reason_code,
            "status": self.status,
            "preferred_routes": list(self.preferred_routes),
            "higher_model_recommended_first": self.preferred_routes[:1] == (RESOLUTION_ROUTE_HIGHER_MODEL,),
            "human_intervention_fallback": RESOLUTION_ROUTE_HUMAN in self.preferred_routes,
            "higher_model_attempts_used": int(self.higher_model_attempts_used),
            "higher_model_attempt_budget": MAX_HIGHER_MODEL_ATTEMPTS_PER_ESCALATION,
            "higher_model_attempt_remaining": max(0, MAX_HIGHER_MODEL_ATTEMPTS_PER_ESCALATION - int(self.higher_model_attempts_used)),
            "higher_model_provider_id": self.higher_model_provider_id,
            "higher_model_model_id": self.higher_model_model_id,
            "higher_model_request_id": self.higher_model_request_id,
            "higher_model_request_sha256": self.higher_model_request_sha256,
            "higher_model_response_sha256": self.higher_model_response_sha256,
            "higher_model_response_persisted": False,
            "higher_model_elapsed_ms": int(self.higher_model_elapsed_ms),
            "higher_model_new_request_id": self.higher_model_new_request_id,
            "human_intervention_required": human_required,
            "human_intervention_reason": self.human_intervention_reason,
            "resolved_at_ms": int(self.resolved_at_ms),
            "external_resolution_pending": pending or human_required,
            "higher_model_new_request_created": higher_model_new_request,
            "requires_separate_authorized_handoff": True,
            "current_loop_may_continue": False,
            "recursive_clarification_allowed": False,
            "recursive_higher_model_allowed": False,
            "desktop_browser_invoked": False,
            "desktop_authority": False,
            "blueprint_materialized": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "direct_execution": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_write": False,
            "raw_goal_text_persisted": False,
        }


def build_resolution_escalation_handoff(
    *,
    chain_id: str,
    root_request_id: str,
    parent_request_id: str,
    chain_depth: int,
    max_chain_depth: int,
    created_at_ms: int,
) -> ResidentResolutionEscalationHandoff:
    chain = str(chain_id or "").strip()
    root = str(root_request_id or "").strip()
    parent = str(parent_request_id or "").strip()
    if not chain or not root or not parent:
        raise ValueError("RESIDENT_RESOLUTION_ESCALATION_LINEAGE_INVALID")
    depth = int(chain_depth)
    maximum = int(max_chain_depth)
    if depth < maximum or maximum < 1:
        raise ValueError("RESIDENT_RESOLUTION_ESCALATION_BUDGET_STATE_INVALID")
    identity = {
        "chain_id": chain,
        "root_request_id": root,
        "parent_request_id": parent,
        "chain_depth": depth,
        "max_chain_depth": maximum,
        "reason": RESOLUTION_REASON_CLARIFICATION_BUDGET,
    }
    escalation_id = "resident.resolution_escalation." + sha256(
        _canonical_json(identity).encode("utf-8")
    ).hexdigest()[:32]
    return ResidentResolutionEscalationHandoff(
        escalation_id=escalation_id,
        chain_id=chain,
        root_request_id=root,
        parent_request_id=parent,
        chain_depth=depth,
        max_chain_depth=maximum,
        created_at_ms=int(created_at_ms),
    )


def mark_resolution_higher_model_new_request(
    handoff: ResidentResolutionEscalationHandoff,
    *,
    provider_id: str,
    model_id: str,
    request_id: str,
    request_sha256: str,
    response_sha256: str,
    elapsed_ms: int,
    new_request_id: str,
    resolved_at_ms: int,
) -> ResidentResolutionEscalationHandoff:
    if handoff.status != RESOLUTION_STATUS_PENDING:
        raise ValueError("RESIDENT_RESOLUTION_ESCALATION_NOT_PENDING")
    if int(handoff.higher_model_attempts_used) >= MAX_HIGHER_MODEL_ATTEMPTS_PER_ESCALATION:
        raise ValueError("RESIDENT_RESOLUTION_HIGHER_MODEL_BUDGET_EXHAUSTED")
    if not str(new_request_id or "").strip():
        raise ValueError("RESIDENT_RESOLUTION_HIGHER_MODEL_NEW_REQUEST_ID_EMPTY")
    return replace(
        handoff,
        status=RESOLUTION_STATUS_HIGHER_MODEL_NEW_REQUEST,
        higher_model_attempts_used=1,
        higher_model_provider_id=str(provider_id or "").strip(),
        higher_model_model_id=str(model_id or "").strip(),
        higher_model_request_id=str(request_id or "").strip(),
        higher_model_request_sha256=str(request_sha256 or "").strip(),
        higher_model_response_sha256=str(response_sha256 or "").strip(),
        higher_model_elapsed_ms=max(0, int(elapsed_ms or 0)),
        higher_model_new_request_id=str(new_request_id or "").strip(),
        human_intervention_reason="",
        resolved_at_ms=int(resolved_at_ms),
    )


def mark_resolution_human_required(
    handoff: ResidentResolutionEscalationHandoff,
    *,
    reason: str,
    resolved_at_ms: int,
    provider_id: str = "",
    model_id: str = "",
    request_id: str = "",
    request_sha256: str = "",
    response_sha256: str = "",
    elapsed_ms: int = 0,
    higher_model_attempted: bool = True,
) -> ResidentResolutionEscalationHandoff:
    if handoff.status != RESOLUTION_STATUS_PENDING:
        return handoff
    attempts = 1 if bool(higher_model_attempted) else int(handoff.higher_model_attempts_used)
    return replace(
        handoff,
        status=RESOLUTION_STATUS_HUMAN_REQUIRED,
        higher_model_attempts_used=attempts,
        higher_model_provider_id=str(provider_id or "").strip(),
        higher_model_model_id=str(model_id or "").strip(),
        higher_model_request_id=str(request_id or "").strip(),
        higher_model_request_sha256=str(request_sha256 or "").strip(),
        higher_model_response_sha256=str(response_sha256 or "").strip(),
        higher_model_elapsed_ms=max(0, int(elapsed_ms or 0)),
        human_intervention_reason=str(reason or "HIGHER_MODEL_UNRESOLVED").strip(),
        resolved_at_ms=int(resolved_at_ms),
    )


__all__ = [
    "RESIDENT_RESOLUTION_ESCALATION_SCHEMA",
    "RESIDENT_RESOLUTION_ESCALATION_CONTRACT",
    "RESOLUTION_STATUS_PENDING",
    "RESOLUTION_STATUS_HIGHER_MODEL_NEW_REQUEST",
    "RESOLUTION_STATUS_HUMAN_REQUIRED",
    "RESOLUTION_REASON_CLARIFICATION_BUDGET",
    "RESOLUTION_ROUTE_HIGHER_MODEL",
    "RESOLUTION_ROUTE_HUMAN",
    "DEFAULT_RESOLUTION_ROUTES",
    "MAX_HIGHER_MODEL_ATTEMPTS_PER_ESCALATION",
    "ResidentResolutionEscalationHandoff",
    "build_resolution_escalation_handoff",
    "mark_resolution_higher_model_new_request",
    "mark_resolution_human_required",
]
