from __future__ import annotations

"""OC6 normal-user projection over existing installed learned-capability truth.

This module owns no Library, Registry, Semantic Index, planner, materializer,
Runner, Input, or admission authority. It only turns the already-existing
registry + current-context eligibility + semantic-index snapshots into:
1) a human-readable "what I can do" catalog, and
2) a deterministic natural-language shortlist for one explicit product request.

Exact capability identity is preserved for the existing SA1/SA2/SC4 chain, but
normal presentation should prefer display_name/description over internal ids.
"""

from copy import deepcopy
import re
from typing import Any, Mapping, Sequence
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry


INSTALLED_SKILL_PRODUCT_SCHEMA = "installed_skill_product_projection_v0_1"
INSTALLED_SKILL_PRODUCT_CONTRACT = (
    "readonly_human_projection_over_existing_learned_library_registry_semantic_index_"
    "and_current_context_eligibility_deterministic_text_shortlist_only_no_second_registry_"
    "no_planner_no_materializer_no_runner_no_input_no_admission_authority_v0_1"
)

MATCHED = "MATCHED"
AMBIGUOUS = "AMBIGUOUS"
NO_MATCH = "NO_MATCH"

_ELIGIBLE_STATUSES = frozenset(
    {"AVAILABLE_FOR_CURRENT_CONTEXT", "NEEDS_GOAL_CONTEXT"}
)
_TOKEN_RE = re.compile(r"[0-9a-zA-Z_]+|[\u3400-\u9fff]+", re.UNICODE)
_PUNCT_RE = re.compile(r"[\s\t\r\n，。！？、；：,.!?;:（）()【】\[\]{}<>《》“”‘’'\"~·…—_-]+")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _normalize(value: Any) -> str:
    return _PUNCT_RE.sub("", _text(value).casefold())


def _tokens(value: Any) -> tuple[str, ...]:
    return tuple(
        token.casefold()
        for token in _TOKEN_RE.findall(_text(value))
        if token.strip()
    )


def _eligibility_by_key(payload: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for raw in list(dict(payload or {}).get("items", []) or []):
        if not isinstance(raw, Mapping):
            continue
        item = deepcopy(dict(raw))
        key = _text(item.get("entry_key"))
        if key:
            result[key] = item
    return result


def _semantic_by_key(payload: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for raw in list(dict(payload or {}).get("entries", []) or []):
        if not isinstance(raw, Mapping):
            continue
        item = deepcopy(dict(raw))
        key = _text(item.get("entry_key"))
        if key:
            result[key] = item
    return result


def _composition_family(entry: Mapping[str, Any], semantic: Mapping[str, Any]) -> str:
    applicability = entry.get("applicability")
    if isinstance(applicability, Mapping):
        value = _text(applicability.get("composition_family"))
        if value:
            return value
    candidates: set[str] = set()
    for raw in list(semantic.get("context_constraints", []) or []):
        if not isinstance(raw, Mapping):
            continue
        if _text(raw.get("key")) != "composition_family":
            continue
        operator = _text(raw.get("operator"))
        expected = raw.get("expected")
        if operator == "eq" and _text(expected):
            candidates.add(_text(expected))
        elif operator == "one_of" and isinstance(expected, (list, tuple)):
            candidates.update(_text(item) for item in expected if _text(item))
    return next(iter(candidates)) if len(candidates) == 1 else ""


def _human_blocking_summary(status: str, blockers: Sequence[Any]) -> str:
    normalized = [_text(item) for item in blockers if _text(item)]
    if status in _ELIGIBLE_STATUSES:
        return ""
    if any("ENVIRONMENT_CONTRACT_MISMATCH" in item for item in normalized):
        return "当前环境与这个技能学习时确认的适用环境不一致。"
    if any("CURRENT_ENVIRONMENT_ID_UNAVAILABLE" in item for item in normalized):
        return "目前还无法确认游戏环境，因此不能安全复用这个技能。"
    if any("DEPENDENCY_BLOCKED" in item for item in normalized):
        return "这个技能依赖的能力目前缺失、冲突或不可用。"
    if any("SEMANTIC_NOT_PLANNING_ELIGIBLE" in item for item in normalized):
        return "这个技能的已验证语义目前不满足复用条件。"
    if any("SIDE_EFFECT" in item for item in normalized):
        return "当前动作权限与这个技能需要的操作类型不一致。"
    if normalized:
        return "这个技能当前不能安全复用，需要先处理现有适用性条件。"
    return "这个技能当前不能安全复用。"


def project_installed_skill_catalog(
    *,
    registry_matches: Sequence[Mapping[str, Any]],
    eligibility: Mapping[str, Any] | None,
    semantic_index_snapshot: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Build a detached normal-user catalog from existing authority snapshots."""

    eligibility_by_key = _eligibility_by_key(eligibility)
    semantic_by_key = _semantic_by_key(semantic_index_snapshot)
    items: list[dict[str, Any]] = []

    for raw_match in registry_matches:
        if not isinstance(raw_match, Mapping):
            continue
        raw_entry = raw_match.get("entry")
        if not isinstance(raw_entry, Mapping):
            continue
        entry = deepcopy(dict(raw_entry))
        key = _text(entry.get("entry_key"))
        if not key:
            continue
        current = eligibility_by_key.get(key, {})
        semantic = semantic_by_key.get(key, {})
        display_name = (
            _text(entry.get("display_name"))
            or _text(entry.get("description"))
            or _text(entry.get("intent_family"))
            or _text(entry.get("capability_id"))
        )
        description = _text(entry.get("description"))
        status = _text(current.get("status")) or "UNKNOWN"
        blockers = list(current.get("blocking_reasons", []) or [])
        effects = [
            deepcopy(dict(item))
            for item in list(semantic.get("provided_effects", []) or [])
            if isinstance(item, Mapping)
        ]
        item = {
            "registry_entry": deepcopy(entry),
            "entry_key": key,
            "capability_id": _text(entry.get("capability_id")),
            "revision": _text(entry.get("revision")),
            "content_hash": _text(entry.get("content_hash")),
            "display_name": display_name,
            "description": description,
            "intent_family": _text(entry.get("intent_family")),
            "semantic_tags": [
                _text(value)
                for value in list(entry.get("semantic_tags", []) or [])
                if _text(value)
            ],
            "side_effect_policy": _text(entry.get("side_effect_policy")),
            "composition_family": _composition_family(entry, semantic),
            "status": status,
            "currently_reusable_candidate": status in _ELIGIBLE_STATUSES,
            "blocking_reasons": blockers,
            "blocking_summary": _human_blocking_summary(status, blockers),
            "deferred_constraints": deepcopy(
                list(current.get("deferred_constraints", []) or [])
            ),
            "provided_effects": effects,
            "semantic_planning_eligible": bool(
                semantic.get("planning_eligible", False)
            ),
            "semantic_relationship_eligible": bool(
                semantic.get("semantic_relationship_eligible", False)
            ),
            "human_label": display_name,
            "normal_user_internal_identity_hidden": True,
        }
        items.append(item)

    items.sort(
        key=lambda item: (
            0 if item["currently_reusable_candidate"] else 1,
            _text(item["display_name"]).casefold(),
            _text(item["capability_id"]).casefold(),
            _text(item["revision"]),
        )
    )
    return {
        "schema": INSTALLED_SKILL_PRODUCT_SCHEMA,
        "contract": INSTALLED_SKILL_PRODUCT_CONTRACT,
        "count": len(items),
        "reusable_candidate_count": sum(
            1 for item in items if item["currently_reusable_candidate"]
        ),
        "items": items,
        "read_only": True,
        "source_of_truth": "existing_learned_behavior_library_registry_semantic_index",
        "second_registry_truth": False,
        "planner_authority": False,
        "materialization_authority": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "admission_authority": False,
    }


def _score_request(user_text: str, item: Mapping[str, Any]) -> tuple[int, tuple[str, ...]]:
    query = _normalize(user_text)
    if not query:
        return 0, ()
    reasons: list[str] = []
    score = 0
    labels = [
        ("display_name", _text(item.get("display_name"))),
        ("intent_family", _text(item.get("intent_family"))),
        *[
            ("semantic_tag", _text(value))
            for value in list(item.get("semantic_tags", []) or [])
            if _text(value)
        ],
    ]
    description = _text(item.get("description"))
    if description:
        labels.append(("description", description))

    for kind, raw in labels:
        normalized = _normalize(raw)
        if not normalized:
            continue
        weight = 0
        if query == normalized:
            weight = 1000 if kind == "display_name" else 850
        elif len(normalized) >= 2 and normalized in query:
            weight = 800 + min(120, len(normalized))
        elif len(query) >= 2 and query in normalized:
            weight = 650 + min(100, len(query))
        else:
            q_tokens = set(_tokens(user_text))
            l_tokens = set(_tokens(raw))
            overlap = q_tokens & l_tokens
            if overlap and l_tokens and overlap == l_tokens:
                weight = 500 + 20 * len(overlap)
            elif overlap:
                weight = 220 + 15 * len(overlap)
        if weight > score:
            score = weight
            reasons = [kind]
        elif weight == score and weight:
            reasons.append(kind)
    return score, tuple(sorted(set(reasons)))


def match_installed_skill_request(
    user_text: str,
    catalog: Mapping[str, Any],
) -> dict[str, Any]:
    """Deterministically shortlist an installed skill without selecting by model."""

    ranked: list[dict[str, Any]] = []
    for raw in list(dict(catalog or {}).get("items", []) or []):
        if not isinstance(raw, Mapping):
            continue
        item = deepcopy(dict(raw))
        score, reasons = _score_request(user_text, item)
        # Normal chat is allowed to contain arbitrary prose.  Only strong matches
        # may divert it into the installed-skill confirmation card; weak token
        # overlap stays ordinary conversation rather than becoming surprise action.
        if score < 500:
            continue
        ranked.append(
            {
                "score": score,
                "reasons": list(reasons),
                "skill": item,
            }
        )
    ranked.sort(
        key=lambda row: (
            -int(row["score"]),
            _text(row["skill"].get("display_name")).casefold(),
            _text(row["skill"].get("entry_key")),
        )
    )

    if not ranked:
        status = NO_MATCH
        selected: dict[str, Any] = {}
    else:
        top = int(ranked[0]["score"])
        tied = [row for row in ranked if int(row["score"]) == top]
        if len(tied) != 1:
            status = AMBIGUOUS
            selected = {}
        else:
            status = MATCHED
            selected = deepcopy(dict(ranked[0]["skill"]))

    return {
        "schema": "installed_skill_natural_language_match_v0_1",
        "status": status,
        "user_text": _text(user_text),
        "selected": selected,
        "candidates": ranked[:8],
        "candidate_count": len(ranked),
        "deterministic_matching": True,
        "model_selected_capability": False,
        "automatic_execution": False,
        "planner_authority": False,
        "execution_authority": False,
        "input_authority": False,
    }


def exact_skill_goal_request(skill: Mapping[str, Any]) -> dict[str, Any]:
    """Derive existing SA1 inputs only from one exact installed skill fact."""

    item = deepcopy(dict(skill or {}))
    effects = [
        dict(raw)
        for raw in list(item.get("provided_effects", []) or [])
        if isinstance(raw, Mapping)
    ]
    if len(effects) != 1:
        raise ValueError(
            "INSTALLED_SKILL_EXACTLY_ONE_PROVIDED_EFFECT_REQUIRED"
        )
    effect = effects[0]
    scene_path = _text(effect.get("scene_path"))
    operator = _text(effect.get("operator"))
    if not scene_path or not operator:
        raise ValueError("INSTALLED_SKILL_PROVIDED_EFFECT_INVALID")
    intent = _text(item.get("intent_family"))
    composition = _text(item.get("composition_family"))
    side_effect = _text(item.get("side_effect_policy"))
    if not intent:
        raise ValueError("INSTALLED_SKILL_INTENT_FAMILY_REQUIRED")
    if not composition:
        raise ValueError("INSTALLED_SKILL_COMPOSITION_FAMILY_REQUIRED")
    if not side_effect:
        raise ValueError("INSTALLED_SKILL_SIDE_EFFECT_POLICY_REQUIRED")
    entry = LearnedCapabilityRegistryEntry.from_dict(item.get("registry_entry"))
    if any(_text(item.get(key)) != getattr(entry, key) for key in (
        "entry_key", "capability_id", "revision", "content_hash",
    )):
        raise ValueError("INSTALLED_SKILL_EXACT_ENTRY_IDENTITY_MISMATCH")
    return {
        "goal_predicate": {
            "kind": "scene_state_predicate",
            "scene_path": scene_path,
            "operator": operator,
            "expected": deepcopy(effect.get("expected")),
            "require_fresh": True,
        },
        "goal_intent": intent,
        "composition_family": composition,
        "side_effect_policy": side_effect,
        "target_capability_id": _text(item.get("capability_id")),
        "target_entry_key": _text(item.get("entry_key")),
        "target_revision": _text(item.get("revision")),
        "target_content_hash": _text(item.get("content_hash")),
        "confirmed_entry": entry.to_dict(),
    }


__all__ = [
    "INSTALLED_SKILL_PRODUCT_SCHEMA",
    "INSTALLED_SKILL_PRODUCT_CONTRACT",
    "MATCHED",
    "AMBIGUOUS",
    "NO_MATCH",
    "project_installed_skill_catalog",
    "match_installed_skill_request",
    "exact_skill_goal_request",
]
