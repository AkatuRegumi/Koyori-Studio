from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Mapping

from automation_studio.environment_goal_contract import (
    EnvironmentGoalContractError,
    normalize_environment_goal_request,
    semantic_environment_goal_payload,
    semantic_goal_sha256,
)

GOAL_BIND_CANDIDATE_CONTEXT_OP = "goal_bind_candidate_context"
ROOT_GOAL_CONTEXT_SCHEMA = "root_goal_context_v0_1"
ROOT_GOAL_CONTEXT_CONTRACT = (
    "admitted_environment_goal_readonly_provenance_projection_into_saved_candidate_rules_"
    "without_priority_utility_deadline_target_or_strategy_memory_mutation_v0_1"
)


@dataclass(frozen=True)
class GoalBoundCandidateContextResult:
    ok: bool
    bound_rules: list[dict[str, Any]] = field(default_factory=list)
    root_goal_context: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""
    schema: str = "goal_bound_candidate_context_result_v0_1"
    contract: str = ROOT_GOAL_CONTEXT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "bound_rules": deepcopy(self.bound_rules),
            "root_goal_context": deepcopy(self.root_goal_context),
            "error_code": str(self.error_code or ""),
            "detail": str(self.detail or ""),
            "real_input": False,
            "memory_write": False,
            "blueprint_mutation": False,
            "hard_candidate_fields_mutated": False,
        }


def _reject(code: str, detail: str) -> GoalBoundCandidateContextResult:
    return GoalBoundCandidateContextResult(False, error_code=code, detail=detail)


def _root_goal_context(request: Mapping[str, Any]) -> dict[str, Any]:
    semantic = semantic_environment_goal_payload(dict(request))
    return {
        "schema": ROOT_GOAL_CONTEXT_SCHEMA,
        "contract": ROOT_GOAL_CONTEXT_CONTRACT,
        "goal_id": str(request.get("goal_id", "") or ""),
        "semantic_goal_sha256": semantic_goal_sha256(dict(request)),
        "intent": str(semantic.get("intent", "") or ""),
        "requested_state": str(semantic.get("requested_state", "") or ""),
        "target": deepcopy(dict(semantic.get("target", {}) or {})),
        "side_effect_policy": str(semantic.get("side_effect_policy", "") or ""),
        "constraints": deepcopy(dict(semantic.get("constraints", {}) or {})),
        "provenance_only": True,
        "grants_execution_authority": False,
        "changes_hard_priority": False,
        "changes_soft_utility": False,
        "changes_strategy_memory_scope": False,
    }


def bind_admitted_goal_to_candidate_rules(
    admitted_goal_request: Any,
    rules: Any,
) -> GoalBoundCandidateContextResult:
    """Attach one admitted root-goal provenance fact to saved candidate rules.

    This bridge deliberately does not select, filter, reorder, reprioritize, or
    otherwise reinterpret authored candidate rules.  It only projects the
    already-admitted semantic goal into each candidate payload so the same root
    goal can be traced through Candidate -> ActiveIntent -> DispatchEnvelope.
    """

    try:
        request = normalize_environment_goal_request(admitted_goal_request)
    except EnvironmentGoalContractError as exc:
        return _reject("ROOT_GOAL_CONTEXT_REQUEST_INVALID", str(exc))
    except Exception as exc:  # pragma: no cover - defensive boundary
        return _reject("ROOT_GOAL_CONTEXT_REQUEST_EXCEPTION", f"{type(exc).__name__}: {exc}")

    if not isinstance(rules, list):
        return _reject("ROOT_GOAL_CONTEXT_RULES_INVALID", "candidate rules must be a list")

    root_context = _root_goal_context(request)
    bound_rules: list[dict[str, Any]] = []
    for index, raw_rule in enumerate(rules):
        if not isinstance(raw_rule, Mapping):
            return _reject(
                "ROOT_GOAL_CONTEXT_RULE_INVALID",
                f"candidate rule at index {index} must be an object",
            )
        rule = deepcopy(dict(raw_rule))
        candidate = rule.get("candidate")
        if not isinstance(candidate, Mapping):
            return _reject(
                "ROOT_GOAL_CONTEXT_CANDIDATE_INVALID",
                f"candidate rule at index {index} requires candidate object",
            )
        candidate = deepcopy(dict(candidate))
        payload = candidate.get("payload", {})
        if payload is None:
            payload = {}
        if not isinstance(payload, Mapping):
            return _reject(
                "ROOT_GOAL_CONTEXT_CANDIDATE_PAYLOAD_INVALID",
                f"candidate payload at index {index} must be an object",
            )
        payload = deepcopy(dict(payload))
        authored = payload.get("root_goal_context")
        if authored not in (None, {}):
            return _reject(
                "ROOT_GOAL_CONTEXT_AUTHOR_SPOOF_REJECTED",
                "root_goal_context is runtime-derived and must not be authored in candidate payload",
            )
        payload["root_goal_context"] = deepcopy(root_context)
        candidate["payload"] = payload
        rule["candidate"] = candidate
        bound_rules.append(rule)

    return GoalBoundCandidateContextResult(
        True,
        bound_rules=bound_rules,
        root_goal_context=root_context,
        detail=(
            f"bound admitted root goal {root_context['goal_id']} into "
            f"{len(bound_rules)} candidate rule payloads without decision mutation"
        ),
    )


__all__ = [
    "GOAL_BIND_CANDIDATE_CONTEXT_OP",
    "ROOT_GOAL_CONTEXT_SCHEMA",
    "ROOT_GOAL_CONTEXT_CONTRACT",
    "GoalBoundCandidateContextResult",
    "bind_admitted_goal_to_candidate_rules",
]
