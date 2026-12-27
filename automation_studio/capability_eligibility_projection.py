from __future__ import annotations

"""Read-only current-context eligibility over existing learned-capability truth.

This module creates no registry, planner, execution authority, capture path, input
path, or promotion path.  It only explains whether an already-installed learned
capability is definitely incompatible with the current product-owned environment,
requires later Goal-specific context, or is currently compatible with the context
facts available before PP1 authoring.
"""

from copy import deepcopy
from typing import Any, Mapping, Sequence

CURRENT_CAPABILITY_ELIGIBILITY_SCHEMA = "current_capability_eligibility_v0_1"
CURRENT_CAPABILITY_ELIGIBILITY_CONTRACT = (
    "readonly_projection_over_existing_learned_registry_semantic_index_and_product_owned_"
    "environment_context_no_second_truth_no_planner_no_execution_no_promotion_v0_1"
)

ELIGIBILITY_AVAILABLE = "AVAILABLE_FOR_CURRENT_CONTEXT"
ELIGIBILITY_NEEDS_GOAL_CONTEXT = "NEEDS_GOAL_CONTEXT"
ELIGIBILITY_INCOMPATIBLE = "INCOMPATIBLE_CURRENT_CONTEXT"
ELIGIBILITY_CONTEXT_UNAVAILABLE = "CURRENT_CONTEXT_UNAVAILABLE"

_HARD_CONTEXT_KEYS = frozenset({"environment_contract_id", "side_effect_policy"})
_DEFERRED_CONTEXT_KEYS = frozenset(
    {"learning_scope_id", "composition_family", "goal_intent"}
)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _constraint_allows(value: Any, operator: str, expected: Any) -> bool:
    if operator == "eq":
        return value == expected
    if operator == "one_of":
        return isinstance(expected, (list, tuple)) and value in expected
    return False


def _semantic_entries_by_key(snapshot: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    source = dict(snapshot or {})
    result: dict[str, dict[str, Any]] = {}
    for raw in list(source.get("entries", []) or []):
        if not isinstance(raw, Mapping):
            continue
        item = deepcopy(dict(raw))
        key = _stable_text(item.get("entry_key"))
        if key:
            result[key] = item
    return result


def project_current_capability_eligibility(
    *,
    registry_matches: Sequence[Mapping[str, Any]],
    semantic_index_snapshot: Mapping[str, Any] | None,
    current_context: Mapping[str, Any] | None,
    requested_side_effect_policy: str = "",
) -> dict[str, Any]:
    """Classify exact installed capabilities without claiming final SA1 eligibility.

    Only context facts already owned by the product before Goal authoring are used
    as hard checks.  Goal/scoped constraints remain explicitly deferred and are
    still enforced later by SA1/SA2.
    """

    context = deepcopy(dict(current_context or {}))
    environment_contract_id = _stable_text(context.get("environment_contract_id"))
    side_effect_policy = _stable_text(requested_side_effect_policy)
    semantic_entries = _semantic_entries_by_key(semantic_index_snapshot)
    items: list[dict[str, Any]] = []

    for raw_match in registry_matches:
        if not isinstance(raw_match, Mapping):
            continue
        match = dict(raw_match)
        raw_entry = match.get("entry")
        if not isinstance(raw_entry, Mapping):
            continue
        entry = deepcopy(dict(raw_entry))
        entry_key = _stable_text(entry.get("entry_key"))
        capability_id = _stable_text(entry.get("capability_id"))
        semantic = deepcopy(dict(semantic_entries.get(entry_key, {})))

        blockers: list[str] = []
        deferred: list[dict[str, Any]] = []
        matched: list[dict[str, Any]] = []

        if not semantic:
            blockers.append("SEMANTIC_INDEX_ENTRY_MISSING")
        else:
            if not bool(semantic.get("planning_eligible", False)):
                reasons = [
                    _stable_text(item)
                    for item in list(semantic.get("ineligibility_reasons", []) or [])
                    if _stable_text(item)
                ]
                blockers.append(
                    "SEMANTIC_NOT_PLANNING_ELIGIBLE"
                    + (":" + ",".join(reasons) if reasons else "")
                )
            dependency_blockers = [
                _stable_text(item)
                for item in list(semantic.get("dependency_blockers", []) or [])
                if _stable_text(item)
            ]
            if dependency_blockers:
                blockers.append(
                    "DEPENDENCY_BLOCKED:" + ",".join(dependency_blockers)
                )
            if not bool(semantic.get("semantic_relationship_eligible", False)):
                if not dependency_blockers and bool(semantic.get("planning_eligible", False)):
                    blockers.append("SEMANTIC_RELATIONSHIP_NOT_ELIGIBLE")

        entry_side_effect = _stable_text(entry.get("side_effect_policy"))
        if side_effect_policy and entry_side_effect and entry_side_effect != side_effect_policy:
            blockers.append(
                f"SIDE_EFFECT_MISMATCH:{entry_side_effect}!={side_effect_policy}"
            )

        constraints = (
            list(semantic.get("context_constraints", []) or [])
            if semantic
            else []
        )
        for raw_constraint in constraints:
            if not isinstance(raw_constraint, Mapping):
                blockers.append("INVALID_CONTEXT_CONSTRAINT")
                continue
            constraint = deepcopy(dict(raw_constraint))
            key = _stable_text(constraint.get("key"))
            operator = _stable_text(constraint.get("operator"))
            expected = deepcopy(constraint.get("expected"))

            if key == "environment_contract_id":
                if not environment_contract_id:
                    blockers.append("CURRENT_ENVIRONMENT_ID_UNAVAILABLE")
                    continue
                if not _constraint_allows(
                    environment_contract_id, operator, expected
                ):
                    blockers.append(
                        "ENVIRONMENT_CONTRACT_MISMATCH:"
                        f"{environment_contract_id}!={expected}"
                    )
                else:
                    matched.append(constraint)
                continue

            if key == "side_effect_policy":
                if not side_effect_policy:
                    blockers.append("CURRENT_SIDE_EFFECT_UNAVAILABLE")
                    continue
                if not _constraint_allows(side_effect_policy, operator, expected):
                    blockers.append(
                        "SIDE_EFFECT_CONTEXT_MISMATCH:"
                        f"{side_effect_policy}!={expected}"
                    )
                else:
                    matched.append(constraint)
                continue

            if key in _DEFERRED_CONTEXT_KEYS:
                deferred.append(constraint)
                continue

            # Unknown context constraints are never guessed.  They remain deferred
            # to the authoritative planner/admission layers.
            deferred.append(constraint)

        hard_environment_required = any(
            isinstance(item, Mapping)
            and _stable_text(item.get("key")) == "environment_contract_id"
            for item in constraints
        )

        if any(
            reason.startswith("CURRENT_ENVIRONMENT_ID_UNAVAILABLE")
            for reason in blockers
        ) and hard_environment_required:
            status = ELIGIBILITY_CONTEXT_UNAVAILABLE
        elif blockers:
            status = ELIGIBILITY_INCOMPATIBLE
        elif deferred:
            status = ELIGIBILITY_NEEDS_GOAL_CONTEXT
        else:
            status = ELIGIBILITY_AVAILABLE

        selectable_for_pp1 = status in {
            ELIGIBILITY_AVAILABLE,
            ELIGIBILITY_NEEDS_GOAL_CONTEXT,
        }

        items.append(
            {
                "entry_key": entry_key,
                "capability_id": capability_id,
                "revision": _stable_text(entry.get("revision")),
                "status": status,
                "selectable_for_pp1": selectable_for_pp1,
                "blocking_reasons": blockers,
                "deferred_constraints": deferred,
                "matched_current_constraints": matched,
                "current_environment_contract_id": environment_contract_id,
                "requested_side_effect_policy": side_effect_policy,
                "final_goal_admission_required": True,
            }
        )

    order = {
        ELIGIBILITY_AVAILABLE: 0,
        ELIGIBILITY_NEEDS_GOAL_CONTEXT: 1,
        ELIGIBILITY_CONTEXT_UNAVAILABLE: 2,
        ELIGIBILITY_INCOMPATIBLE: 3,
    }
    items.sort(
        key=lambda item: (
            order.get(_stable_text(item.get("status")), 99),
            _stable_text(item.get("capability_id")).casefold(),
            _stable_text(item.get("revision")),
        )
    )

    counts = {
        status: sum(1 for item in items if item["status"] == status)
        for status in (
            ELIGIBILITY_AVAILABLE,
            ELIGIBILITY_NEEDS_GOAL_CONTEXT,
            ELIGIBILITY_CONTEXT_UNAVAILABLE,
            ELIGIBILITY_INCOMPATIBLE,
        )
    }

    return {
        "schema": CURRENT_CAPABILITY_ELIGIBILITY_SCHEMA,
        "contract": CURRENT_CAPABILITY_ELIGIBILITY_CONTRACT,
        "current_context": context,
        "requested_side_effect_policy": side_effect_policy,
        "items": items,
        "counts": counts,
        "read_only": True,
        "second_registry_truth": False,
        "planner_authority": False,
        "capability_promotion_authority": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
    }


__all__ = [
    "CURRENT_CAPABILITY_ELIGIBILITY_SCHEMA",
    "CURRENT_CAPABILITY_ELIGIBILITY_CONTRACT",
    "ELIGIBILITY_AVAILABLE",
    "ELIGIBILITY_NEEDS_GOAL_CONTEXT",
    "ELIGIBILITY_INCOMPATIBLE",
    "ELIGIBILITY_CONTEXT_UNAVAILABLE",
    "project_current_capability_eligibility",
]
