from __future__ import annotations

import math
import re
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Mapping

from automation_studio.intent_arbiter import (
    BehaviorIntentCandidate,
    RETENTION_PERSISTENT_UNTIL_TERMINAL,
    RETENTION_TARGET_MUST_BE_PRESENT,
    normalize_scene_identity,
    scene_identity_from_scene_state,
)
from automation_studio.scene_condition_evaluator import _scene_is_fresh
from automation_studio.strategy_decision_projection import (
    BoundedSearchCalibration,
    bounded_parameter_variants,
    derive_partitioned_memory_scope_id,
    normalize_strategy_decision_context,
)

DECLARATIVE_CANDIDATE_EVALUATOR_OP = "declarative_candidate_evaluator"
DECLARATIVE_CANDIDATE_RULE_SCHEMA = "declarative_candidate_rule_v0_2"
DECLARATIVE_CANDIDATE_EVALUATION_SCHEMA = "declarative_candidate_evaluation_result_v0_2"
DECLARATIVE_CANDIDATE_EVALUATION_CONTRACT = "declarative_scene_entity_expansion_to_behavior_intent_candidates_v0_2"


StrategyUtilityProjector = Callable[[Any, Any | None], Any]


def _projection_result_payload(value: Any) -> dict[str, Any]:
    if hasattr(value, "to_dict") and callable(value.to_dict):
        raw = value.to_dict()
    else:
        raw = value
    return dict(raw) if isinstance(raw, Mapping) else {}


def _resolve_scene_partition(
    partition_keys: list[str] | tuple[str, ...],
    scene_state: Mapping[str, Any] | None,
) -> dict[str, str]:
    if not partition_keys or not isinstance(scene_state, Mapping):
        return {}
    scene_ctx = scene_state.get("scene_context")
    facts = scene_state.get("facts")
    resolved: dict[str, str] = {}
    for raw_key in partition_keys:
        key = str(raw_key or "").strip()
        if not key:
            continue
        raw_val = None
        if isinstance(scene_ctx, Mapping) and key in scene_ctx:
            raw_val = scene_ctx.get(key)
        elif isinstance(facts, Mapping) and key in facts:
            raw_val = facts.get(key)
        if raw_val is None or isinstance(raw_val, bool):
            continue
        if not isinstance(raw_val, (str, int)):
            continue
        text = str(raw_val).strip()
        if text:
            resolved[key] = text
    return resolved


def _project_candidate_utility(
    resolved: Mapping[str, Any],
    *,
    base_utility: int,
    scene_state: Mapping[str, Any] | None = None,
    strategy_utility_projector: StrategyUtilityProjector | None,
    require_strategy_projection: bool,
    parameter_search: Any = None,
    authored_candidate: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """Return immutable soft-utility metadata for one already-resolved candidate.

    Strategy memory is opt-in per saved candidate record. The projector receives only
    the authored strategy decision context plus the candidate's baseline utility. It
    never receives priority, deadline, target identity, generation or freshness fields.
    When called by hard-priority-only revalidation without a projector, the baseline is
    retained and explicitly marked as not projected; the canonical Runner sets
    ``require_strategy_projection=True`` for actual candidate production.
    """

    raw_context = resolved.get("strategy_decision_context")
    if raw_context in (None, {}):
        return {
            "utility": int(base_utility),
            "strategy_id": "",
            "memory_scope_id": "",
            "strategy_set_revision": "",
            "base_utility": int(base_utility),
            "memory_utility_delta": 0,
            "calibration_deficit": 0,
            "partition_complete": True,
            "utility_provenance": {},
            "strategy_snapshot_revision": 0,
            "strategy_snapshot_hash": "",
            "strategy_projection_applied": False,
            "strategy_projection_reason": "not_requested",
        }, ""
    if not isinstance(raw_context, Mapping):
        return {}, "strategy_decision_context_must_be_dict"

    context = deepcopy(dict(raw_context))
    # Baseline utility is owned by the normal Saved Blueprint candidate rule. An
    # authored duplicate cannot override the value fed into memory projection.
    context["base_utility"] = int(base_utility)
    variants = {}
    if parameter_search is not None:
        try:
            normalized = normalize_strategy_decision_context(context)
            authored = dict(authored_candidate or {})
            saved_context = {
                **authored.get("strategy_decision_context", {}),
                "base_utility": _number(authored.get("utility", 0)),
            }
            # Use the saved parameters for variant identity. A new frame or a
            # different selected entity must not create another search budget.
            variants, revision = bounded_parameter_variants(
                parameter_search, authored.get("payload", {}),
                normalize_strategy_decision_context(saved_context).to_dict(),
            )
        except (TypeError, ValueError) as exc:
            return {}, str(exc)
        context["strategy_set_revision"] = revision
        context["approved_strategy_ids"] = list(variants)
        context["metadata"] = {
            **normalized.metadata,
            "bounded_parameter_search": BoundedSearchCalibration(parameter_search["min_trials"]),
        }
    base_scope = str(context.get("memory_scope_id", "") or "")
    raw_partition_keys = context.get("partition_keys")
    partition_complete = True
    expected_scope = base_scope
    if raw_partition_keys not in (None, [], ()):
        if not isinstance(raw_partition_keys, (list, tuple)):
            return {}, "strategy_decision_context_partition_keys_invalid"
        part_keys = [str(item or "").strip() for item in raw_partition_keys if str(item or "").strip()]
        if len(part_keys) != len(raw_partition_keys):
            return {}, "strategy_decision_context_partition_keys_invalid"
        if scene_state is not None:
            resolved_partition = _resolve_scene_partition(part_keys, scene_state)
        else:
            existing_rp = context.get("resolved_partition")
            resolved_partition = dict(existing_rp) if isinstance(existing_rp, Mapping) else {}
        try:
            derived_scope, partition_complete = derive_partitioned_memory_scope_id(
                base_scope, part_keys, resolved_partition
            )
        except Exception:
            return {}, "strategy_decision_context_partition_keys_invalid"
        context["partition_keys"] = part_keys
        context["resolved_partition"] = resolved_partition
        context["partition_complete"] = bool(partition_complete)
        expected_scope = derived_scope if partition_complete else base_scope

    policy = resolved.get("strategy_utility_policy")
    if policy not in (None, {}) and not isinstance(policy, Mapping):
        return {}, "strategy_utility_policy_must_be_dict"

    if strategy_utility_projector is None:
        if require_strategy_projection:
            return {}, "strategy_utility_projector_unavailable"
        return {
            "utility": int(base_utility),
            "strategy_id": str(context.get("strategy_id", "") or ""),
            "memory_scope_id": expected_scope,
            "strategy_set_revision": str(context.get("strategy_set_revision", "") or ""),
            "base_utility": int(base_utility),
            "memory_utility_delta": 0,
            "calibration_deficit": 0,
            "partition_complete": bool(partition_complete),
            "utility_provenance": {
                "source": "saved_blueprint_baseline_only",
                "projection_skipped": True,
            },
            "strategy_snapshot_revision": 0,
            "strategy_snapshot_hash": "",
            "strategy_projection_applied": False,
            "strategy_projection_reason": "projector_unavailable_for_revalidation",
        }, ""

    try:
        raw_result = strategy_utility_projector(context, deepcopy(dict(policy)) if isinstance(policy, Mapping) else None)
    except Exception as exc:
        return {}, f"strategy_utility_projection_exception:{type(exc).__name__}"
    result = _projection_result_payload(raw_result)
    projection = result.get("projection")
    if not bool(result.get("ok", False)) or not isinstance(projection, Mapping):
        code = str(result.get("error_code", "") or "STRATEGY_UTILITY_PROJECTION_REJECTED")
        return {}, f"strategy_utility_projection_rejected:{code}"
    projection = dict(projection)

    expected_strategy = str(context.get("strategy_id", "") or "")
    expected_set_revision = str(context.get("strategy_set_revision", "") or "")
    if int(projection.get("base_utility", base_utility) or 0) != int(base_utility):
        return {}, "strategy_utility_projection_base_mismatch"
    if str(projection.get("memory_scope_id", "") or "") != expected_scope:
        return {}, "strategy_utility_projection_scope_mismatch"
    projected_strategy = str(projection.get("strategy_id", "") or "")
    if projected_strategy != expected_strategy and (
        projected_strategy not in variants or not partition_complete
    ):
        return {}, "strategy_utility_projection_strategy_mismatch"
    if str(projection.get("strategy_set_revision", "") or "") != expected_set_revision:
        return {}, "strategy_utility_projection_set_revision_mismatch"
    if any(bool(projection.get(key, False)) for key in (
        "hard_priority_mutated",
        "deadline_mutated",
        "generation_or_freshness_mutated",
        "target_identity_mutated",
        "approval_state_mutated",
    )):
        return {}, "strategy_utility_projection_hard_constraint_mutation_rejected"
    try:
        effective_utility = int(projection.get("effective_utility", base_utility))
        memory_delta = int(projection.get("memory_utility_delta", effective_utility - int(base_utility)))
        snapshot_revision = int(projection.get("snapshot_revision", 0) or 0)
        calibration_deficit = max(0, int(projection.get("calibration_deficit", 0) or 0))
    except (TypeError, ValueError):
        return {}, "strategy_utility_projection_numeric_contract_invalid"
    if effective_utility != int(base_utility) + memory_delta:
        return {}, "strategy_utility_projection_delta_mismatch"

    proj_partition_complete = bool(projection.get("partition_complete", partition_complete))
    return {
        "utility": effective_utility,
        "strategy_id": projected_strategy,
        "parameter_overrides": variants.get(projected_strategy, {}),
        "memory_scope_id": expected_scope,
        "strategy_set_revision": expected_set_revision,
        "base_utility": int(base_utility),
        "memory_utility_delta": memory_delta,
        "calibration_deficit": calibration_deficit,
        "partition_complete": proj_partition_complete,
        "utility_provenance": deepcopy(dict(projection.get("utility_provenance", {}) or {})),
        "strategy_snapshot_revision": snapshot_revision,
        "strategy_snapshot_hash": str(projection.get("snapshot_hash", "") or ""),
        "strategy_projection_applied": True,
        "strategy_projection_reason": str(projection.get("projection_reason", "") or "projected"),
    }, ""

_TEMPLATE_RE = re.compile(r"\$\{([^{}]+)\}")
_MISSING = object()
_DEADLINE_ANCHOR_FUTURE_TOLERANCE_MS = 5


@dataclass(frozen=True)
class DeclarativeRuleDecision:
    rule_id: str
    matched: bool
    candidate_id: str = ""
    reason: str = ""
    condition_results: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    target_identity: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["condition_results"] = [dict(item) for item in self.condition_results]
        return payload


@dataclass
class DeclarativeCandidateEvaluationResult:
    ok: bool
    scene_fresh: bool
    outcome: str
    candidates: list[BehaviorIntentCandidate] = field(default_factory=list)
    decisions: list[DeclarativeRuleDecision] = field(default_factory=list)
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = DECLARATIVE_CANDIDATE_EVALUATION_SCHEMA
    contract: str = DECLARATIVE_CANDIDATE_EVALUATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "scene_fresh": bool(self.scene_fresh),
            "outcome": str(self.outcome),
            "candidates": [item.to_dict() for item in self.candidates],
            "decisions": [item.to_dict() for item in self.decisions],
            "detail": str(self.detail),
            "diagnostics": dict(self.diagnostics),
            "schema_version": self.schema_version,
            "contract": self.contract,
            "real_input": False,
        }


def _read_path(payload: Any, path: str, default: Any = _MISSING) -> Any:
    current = payload
    for part in str(path or "").split("."):
        if not part:
            continue
        if isinstance(current, Mapping) and part in current:
            current = current[part]
            continue
        if isinstance(current, (list, tuple)):
            try:
                current = current[int(part)]
                continue
            except (ValueError, IndexError):
                pass
        return default
    return current


def _resolve_value(value: Any, context: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        if "$scene" in value:
            resolved = _read_path(context, str(value.get("$scene", "")), _MISSING)
            if resolved is _MISSING:
                return deepcopy(value.get("default"))
            return deepcopy(resolved)
        return {str(key): _resolve_value(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_value(item, context) for item in value]
    if isinstance(value, tuple):
        return tuple(_resolve_value(item, context) for item in value)
    if isinstance(value, str):
        full = _TEMPLATE_RE.fullmatch(value)
        if full:
            resolved = _read_path(context, full.group(1).strip(), _MISSING)
            return None if resolved is _MISSING else deepcopy(resolved)

        def replace(match: re.Match[str]) -> str:
            resolved = _read_path(context, match.group(1).strip(), "")
            if resolved is _MISSING or resolved is None:
                return ""
            return str(resolved)

        return _TEMPLATE_RE.sub(replace, value)
    return deepcopy(value)


def _number(value: Any, *, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(default)
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return int(default)
    if not math.isfinite(numeric):
        return int(default)
    return int(round(numeric))


def _safe_finite_float(value: Any, *, default: float | None = None) -> tuple[float | None, bool]:
    if value is None:
        return default, True
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, False
    numeric = float(value)
    if not math.isfinite(numeric):
        return None, False
    return numeric, True


def _strict_number(value: Any) -> int | None:
    """Return a finite authored integer without silently converting bad data.

    Candidate priorities and utilities retain their historical permissive
    coercion.  Deadline sources are safety boundaries, so malformed values must
    be distinguishable from an intentionally absent deadline.
    """

    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    return int(round(numeric))


def _deadline_source_present(payload: Mapping[str, Any], key: str) -> bool:
    return key in payload and payload.get(key) not in (None, "")


def _resolve_candidate_deadline(
    resolved: Mapping[str, Any],
    context: Mapping[str, Any],
    *,
    now_ms: int,
    observed_at_ms: int,
) -> tuple[int, str, dict[str, Any]]:
    """Resolve one immutable absolute deadline from authored candidate data.

    Precedence is deliberately explicit and auditable:

    1. ``deadline_at_monotonic_ms`` / legacy alias ``deadline_at_ms``
    2. ``deadline_anchor_path`` + ``deadline_offset_ms``
    3. legacy sliding ``deadline_in_ms``
    4. no deadline

    An authored but invalid higher-priority source fails closed rather than
    silently becoming ``now + offset``.  A non-required missing anchor may fall
    through to an explicitly authored legacy source, but the fallback is
    recorded in diagnostics.
    """

    explicit_key = ""
    if _deadline_source_present(resolved, "deadline_at_monotonic_ms"):
        explicit_key = "deadline_at_monotonic_ms"
    elif _deadline_source_present(resolved, "deadline_at_ms"):
        explicit_key = "deadline_at_ms"

    anchor_path_authored = _deadline_source_present(resolved, "deadline_anchor_path")
    anchor_offset_authored = _deadline_source_present(resolved, "deadline_offset_ms")
    anchor_required = bool(resolved.get("deadline_anchor_required", False))
    anchor_family_authored = bool(anchor_path_authored or anchor_offset_authored or anchor_required)
    legacy_authored = _deadline_source_present(resolved, "deadline_in_ms")

    authored_sources: list[str] = []
    if explicit_key:
        authored_sources.append("absolute")
    if anchor_family_authored:
        authored_sources.append("anchored")
    if legacy_authored:
        authored_sources.append("legacy_relative")

    diagnostics: dict[str, Any] = {
        "authored_sources": authored_sources,
        "selected_source": "none",
        "deadline_at_monotonic_ms": 0,
        "deadline_anchor_path": str(resolved.get("deadline_anchor_path", "") or ""),
        "deadline_anchor_required": anchor_required,
        "deadline_anchor_value_ms": 0,
        "deadline_offset_ms": 0,
        "ignored_sources": [],
        "fallback_reason": "",
    }

    if explicit_key:
        explicit = _strict_number(resolved.get(explicit_key))
        if explicit is None or explicit <= 0:
            diagnostics["error"] = "deadline_absolute_invalid"
            diagnostics["invalid_value"] = resolved.get(explicit_key)
            return 0, "deadline_absolute_invalid", diagnostics
        diagnostics.update({
            "selected_source": "absolute",
            "selected_field": explicit_key,
            "deadline_at_monotonic_ms": explicit,
            "ignored_sources": [item for item in authored_sources if item != "absolute"],
        })
        return explicit, "", diagnostics

    if anchor_family_authored:
        anchor_path = str(resolved.get("deadline_anchor_path", "") or "").strip()
        if not anchor_path:
            if anchor_required or anchor_offset_authored:
                diagnostics["error"] = "deadline_anchor_path_missing"
                return 0, "deadline_anchor_path_missing", diagnostics
            diagnostics["fallback_reason"] = "optional_deadline_anchor_path_missing"
        else:
            anchor_raw = _read_path(context, anchor_path, _MISSING)
            anchor = None if anchor_raw is _MISSING else _strict_number(anchor_raw)
            if anchor is None or anchor <= 0:
                if anchor_required:
                    reason = "deadline_anchor_missing" if anchor_raw is _MISSING else "deadline_anchor_invalid"
                    diagnostics["error"] = reason
                    diagnostics["anchor_value"] = None if anchor_raw is _MISSING else deepcopy(anchor_raw)
                    return 0, reason, diagnostics
                diagnostics["fallback_reason"] = (
                    "optional_deadline_anchor_missing"
                    if anchor_raw is _MISSING
                    else "optional_deadline_anchor_invalid"
                )
            else:
                reference_now = max(int(now_ms), int(observed_at_ms))
                if reference_now > 0 and anchor > reference_now + _DEADLINE_ANCHOR_FUTURE_TOLERANCE_MS:
                    if anchor_required:
                        diagnostics.update({
                            "error": "deadline_anchor_time_domain_invalid",
                            "anchor_value": anchor,
                            "reference_now_ms": reference_now,
                        })
                        return 0, "deadline_anchor_time_domain_invalid", diagnostics
                    diagnostics["fallback_reason"] = "optional_deadline_anchor_time_domain_invalid"
                else:
                    offset = _strict_number(resolved.get("deadline_offset_ms", 0))
                    if offset is None or offset < 0:
                        diagnostics.update({
                            "error": "deadline_offset_invalid",
                            "invalid_value": resolved.get("deadline_offset_ms"),
                        })
                        return 0, "deadline_offset_invalid", diagnostics
                    deadline = anchor + offset
                    if deadline <= 0:
                        diagnostics["error"] = "deadline_anchor_result_invalid"
                        return 0, "deadline_anchor_result_invalid", diagnostics
                    diagnostics.update({
                        "selected_source": "anchored",
                        "deadline_at_monotonic_ms": deadline,
                        "deadline_anchor_path": anchor_path,
                        "deadline_anchor_value_ms": anchor,
                        "deadline_offset_ms": offset,
                        "ignored_sources": [item for item in authored_sources if item != "anchored"],
                    })
                    return deadline, "", diagnostics

    if legacy_authored:
        relative = _strict_number(resolved.get("deadline_in_ms"))
        if relative is None or relative <= 0:
            diagnostics.update({
                "error": "legacy_deadline_in_ms_invalid",
                "invalid_value": resolved.get("deadline_in_ms"),
            })
            return 0, "legacy_deadline_in_ms_invalid", diagnostics
        deadline = int(now_ms) + relative
        diagnostics.update({
            "selected_source": "legacy_relative",
            "deadline_at_monotonic_ms": deadline,
            "legacy_deadline_in_ms": relative,
            "ignored_sources": [],
        })
        return deadline, "", diagnostics

    return 0, "", diagnostics


def _confidence(value: Any, *, default: float = 0.0) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return max(0.0, min(1.0, float(default)))


def _compare(actual: Any, operator: str, expected: Any = None) -> bool:
    op = str(operator or "eq").strip().lower()
    if op == "exists":
        return actual is not _MISSING
    if op == "not_exists":
        return actual is _MISSING
    if actual is _MISSING:
        return False
    if op == "truthy":
        return bool(actual)
    if op == "falsy":
        return not bool(actual)
    if op == "empty":
        return actual in (None, "", [], {}, ())
    if op == "not_empty":
        return actual not in (None, "", [], {}, ())
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        try:
            return actual in expected
        except TypeError:
            return False
    if op == "not_in":
        try:
            return actual not in expected
        except TypeError:
            return False
    if op == "contains":
        try:
            return expected in actual
        except TypeError:
            return False
    try:
        left = float(actual)
        right = float(expected)
    except (TypeError, ValueError):
        return False
    if op == "gt":
        return left > right
    if op == "gte":
        return left >= right
    if op == "lt":
        return left < right
    if op == "lte":
        return left <= right
    return False


def _evaluate_condition(condition: Any, context: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    if not isinstance(condition, dict):
        return False, {"matched": False, "reason": "condition_must_be_dict"}
    path = str(condition.get("path", "") or "")
    operator = str(condition.get("operator", condition.get("op", "eq")) or "eq")
    expected = _resolve_value(condition.get("value", condition.get("expected")), context)
    actual = _read_path(context, path, _MISSING)
    matched = _compare(actual, operator, expected)
    return matched, {
        "path": path,
        "operator": operator,
        "expected": expected,
        "actual": None if actual is _MISSING else deepcopy(actual),
        "matched": bool(matched),
    }


def _rule_matches(rule: dict[str, Any], context: dict[str, Any]) -> tuple[bool, list[dict[str, Any]], str]:
    conditions = rule.get("conditions", rule.get("all", []))
    if not isinstance(conditions, list):
        return False, [], "rule_conditions_must_be_list"
    results: list[dict[str, Any]] = []
    for condition in conditions:
        matched, payload = _evaluate_condition(condition, context)
        results.append(payload)
        if not matched:
            return False, results, "condition_not_matched"

    any_conditions = rule.get("any", [])
    if any_conditions:
        if not isinstance(any_conditions, list):
            return False, results, "rule_any_conditions_must_be_list"
        any_results: list[dict[str, Any]] = []
        any_match = False
        for condition in any_conditions:
            matched, payload = _evaluate_condition(condition, context)
            any_results.append(payload)
            any_match = any_match or matched
        results.extend(any_results)
        if not any_match:
            return False, results, "no_any_condition_matched"

    none_conditions = rule.get("none", [])
    if none_conditions:
        if not isinstance(none_conditions, list):
            return False, results, "rule_none_conditions_must_be_list"
        for condition in none_conditions:
            matched, payload = _evaluate_condition(condition, context)
            payload = {**payload, "negated": True}
            results.append(payload)
            if matched:
                return False, results, "forbidden_condition_matched"
    return True, results, "matched"


def _for_each_contexts(
    rule: dict[str, Any],
    scene: dict[str, Any],
) -> tuple[list[tuple[str, dict[str, Any], dict[str, Any] | None]], str]:
    spec = rule.get("for_each", rule.get("for_each_entity"))
    if spec in (None, {}, ""):
        return [("", scene, None)], "single_context"
    if spec is True:
        spec = {"path": "entities", "as": "entity"}
    if isinstance(spec, str):
        spec = {"path": spec, "as": "entity"}
    if not isinstance(spec, dict):
        return [], "for_each_must_be_dict"
    path = str(spec.get("path", "entities") or "entities")
    alias = str(spec.get("as", "entity") or "entity")
    items = _read_path(scene, path, _MISSING)
    if not isinstance(items, (list, tuple)):
        return [], "for_each_path_not_list"
    where = spec.get("where", [])
    if where and not isinstance(where, list):
        return [], "for_each_where_must_be_list"
    contexts: list[tuple[str, dict[str, Any], dict[str, Any] | None]] = []
    for index, raw_item in enumerate(items):
        if not isinstance(raw_item, Mapping):
            continue
        item = dict(raw_item)
        context = dict(scene)
        context[alias] = item
        context["current_entity"] = item
        accepted = True
        for condition in list(where or []):
            matched, _payload = _evaluate_condition(condition, context)
            if not matched:
                accepted = False
                break
        if not accepted:
            continue
        identity = str(
            item.get("track_id")
            or item.get("stable_identity")
            or item.get("entity_id")
            or index
        )
        contexts.append((identity, context, item))
    return contexts, "expanded"


def _target_ref_from_entity(
    entity: Mapping[str, Any],
    *,
    scene_identity: Mapping[str, Any],
    frame_id: str,
    observed_at_ms: int,
    semantic_kind: str,
) -> dict[str, Any]:
    return {
        "entity_id": str(entity.get("entity_id", "") or ""),
        "track_id": str(entity.get("track_id", entity.get("stable_identity", "")) or ""),
        "semantic_kind": str(semantic_kind or entity.get("role", "entity") or "entity"),
        "entity_role": str(entity.get("role", "entity") or "entity"),
        "frame_id": str(frame_id),
        "observed_at_ms": int(entity.get("last_seen_ms", observed_at_ms) or observed_at_ms),
        "scene_identity": normalize_scene_identity(scene_identity),
    }


def _evidence_ids(entity: Mapping[str, Any] | None, scene: Mapping[str, Any], resolved: Mapping[str, Any]) -> tuple[str, ...]:
    evidence = resolved.get("source_evidence_ids")
    if evidence is None and entity is not None:
        evidence = entity.get("evidence_ids", entity.get("source_evidence_ids"))
    if evidence is None:
        evidence = scene.get("evidence_ids", [])
    if isinstance(evidence, str):
        evidence = [evidence]
    return tuple(str(item) for item in (evidence or []) if str(item))


def _lookup_portfolio_weight_override(
    overrides: Mapping[str, Any] | None,
    *,
    binding_id: str,
    rule_id: str,
    namespace: str,
    term_id: str,
    path: str,
) -> tuple[bool, float, str]:
    if not isinstance(overrides, Mapping) or not overrides:
        return False, 0.0, ""
    keys: list[str] = []
    if binding_id and rule_id and term_id:
        keys.append(f"{binding_id}:{rule_id}:{term_id}")
    if binding_id and rule_id:
        keys.append(f"{binding_id}:{rule_id}:{path}")
    if namespace and term_id:
        keys.append(f"{namespace}:{term_id}")
    if namespace:
        keys.append(f"{namespace}:{path}")
    if rule_id and term_id:
        keys.append(f"{rule_id}:{term_id}")
    if rule_id:
        keys.append(f"{rule_id}:{path}")
    if binding_id:
        keys.append(f"{binding_id}:{path}")
    if term_id:
        keys.append(term_id)
    keys.append(path)
    for key in keys:
        if key in overrides:
            raw = overrides[key]
            if not isinstance(raw, bool) and isinstance(raw, (int, float)) and math.isfinite(float(raw)):
                return True, float(raw), key
    return False, 0.0, ""


def compute_continuous_feature_utility(
    resolved: Mapping[str, Any],
    context: Mapping[str, Any],
    *,
    binding_id: str = "",
    rule_id: str = "",
    portfolio_weight_overrides: Mapping[str, Any] | None = None,
) -> tuple[int, dict[str, Any], str]:
    """Compute bounded continuous feature utility without touching hard constraints.

    Strictly separates genuinely missing / ``None`` facts from numeric ``0``:
    unless a term explicitly sets ``missing_policy='zero'``, a missing fact is
    never silently coerced to ``0.0``.
    """

    authored_base = _number(resolved.get("utility", 0))
    raw_scoring = resolved.get("utility_scoring")
    if raw_scoring in (None, [], {}):
        return authored_base, {}, ""
    if isinstance(raw_scoring, list):
        terms = raw_scoring
        min_utility = -10000
        max_utility = 10000
        namespace = ""
    elif isinstance(raw_scoring, Mapping):
        terms = raw_scoring.get("terms", [])
        raw_min_u = raw_scoring.get("min_utility")
        raw_max_u = raw_scoring.get("max_utility")
        min_u_val, min_u_ok = _safe_finite_float(raw_min_u, default=-10000.0)
        max_u_val, max_u_ok = _safe_finite_float(raw_max_u, default=10000.0)
        if not min_u_ok or not max_u_ok or min_u_val is None or max_u_val is None:
            return authored_base, {}, "utility_scoring_bounds_invalid"
        min_utility = int(round(min_u_val))
        max_utility = int(round(max_u_val))
        namespace = str(raw_scoring.get("portfolio_feature_namespace", "") or "").strip()
    else:
        return authored_base, {}, "utility_scoring_must_be_list_or_dict"
    if not isinstance(terms, list):
        return authored_base, {}, "utility_scoring_terms_must_be_list"
    if min_utility > max_utility:
        return authored_base, {}, "utility_scoring_bounds_invalid"

    feature_delta_total = 0.0
    portfolio_delta_total = 0.0
    missing_features: list[str] = []
    term_breakdowns: list[dict[str, Any]] = []

    for index, raw_term in enumerate(terms):
        if not isinstance(raw_term, Mapping):
            return authored_base, {}, f"utility_scoring_term_invalid:{index}"
        path = str(raw_term.get("path", "") or "").strip()
        if not path:
            return authored_base, {}, f"utility_scoring_term_path_missing:{index}"
        term_id = str(raw_term.get("term_id", "") or "").strip()
        base_weight_val, weight_ok = _safe_finite_float(raw_term.get("weight", 0.0))
        if not weight_ok or base_weight_val is None:
            return authored_base, {}, f"utility_scoring_weight_invalid:{path}"
        base_weight = base_weight_val
        wmin_val, wmin_ok = _safe_finite_float(raw_term.get("weight_min"), default=-1000.0)
        wmax_val, wmax_ok = _safe_finite_float(raw_term.get("weight_max"), default=1000.0)
        if not (wmin_ok and wmax_ok and wmin_val is not None and wmax_val is not None and wmin_val <= wmax_val):
            return authored_base, {}, f"utility_scoring_weight_bounds_invalid:{path}"
        wmin, wmax = wmin_val, wmax_val
        has_override, weight_delta, override_key = _lookup_portfolio_weight_override(
            portfolio_weight_overrides,
            binding_id=binding_id,
            rule_id=rule_id,
            namespace=namespace,
            term_id=term_id,
            path=path,
        )
        effective_weight = max(wmin, min(wmax, base_weight + (weight_delta if has_override else 0.0)))
        missing_policy = str(raw_term.get("missing_policy", "skip") or "skip").strip().lower()
        if missing_policy not in {"skip", "zero", "reject_candidate"}:
            return authored_base, {}, f"utility_scoring_missing_policy_invalid:{path}"

        raw_val = _read_path(context, path, _MISSING)
        observed = False
        numeric_val = 0.0
        if raw_val is _MISSING or raw_val is None:
            observed = False
        elif isinstance(raw_val, bool):
            observed = True
            numeric_val = 1.0 if raw_val else 0.0
        elif isinstance(raw_val, (int, float)) and math.isfinite(float(raw_val)):
            observed = True
            numeric_val = float(raw_val)
        else:
            observed = False

        if not observed:
            missing_features.append(path)
            if missing_policy == "reject_candidate":
                return authored_base, {
                    "authored_base_utility": authored_base,
                    "missing_features": list(missing_features),
                    "terms": term_breakdowns,
                }, f"utility_feature_missing:{path}"
            if missing_policy == "skip":
                missing_contrib_val, missing_contrib_ok = _safe_finite_float(
                    raw_term.get("when_missing_contribution"), default=0.0
                )
                if not missing_contrib_ok or missing_contrib_val is None:
                    return authored_base, {}, f"utility_scoring_missing_contribution_invalid:{path}"
                missing_contrib = missing_contrib_val
                feature_delta_total += missing_contrib
                term_breakdowns.append({
                    "path": path,
                    "term_id": term_id,
                    "observed": False,
                    "missing_policy": "skip",
                    "coerced_missing_to_zero": False,
                    "missing_applied": missing_contrib != 0.0,
                    "contribution": round(missing_contrib, 6),
                })
                continue
            # Explicit missing_policy == "zero"
            numeric_val = 0.0

        baseline_val, baseline_ok = _safe_finite_float(raw_term.get("baseline"), default=0.0)
        scale_val, scale_ok = _safe_finite_float(raw_term.get("scale"), default=1.0)
        if not baseline_ok or not scale_ok or baseline_val is None or scale_val is None or scale_val <= 0.0:
            return authored_base, {}, f"utility_scoring_scale_invalid:{path}"
        baseline, scale = baseline_val, scale_val
        transform = str(raw_term.get("transform", "linear") or "linear").strip().lower()
        if transform not in {"linear", "tanh", "clamp"}:
            return authored_base, {}, f"utility_scoring_transform_invalid:{path}"
        scaled = (numeric_val - baseline) / scale
        if not math.isfinite(scaled):
            return authored_base, {}, f"utility_scoring_overflow:{path}"
        if transform == "tanh":
            transformed = math.tanh(scaled)
        else:
            transformed = scaled
        cmin_val, cmin_ok = _safe_finite_float(raw_term.get("clamp_min"), default=None)
        cmax_val, cmax_ok = _safe_finite_float(raw_term.get("clamp_max"), default=None)
        if not cmin_ok or not cmax_ok or (cmin_val is not None and cmax_val is not None and cmin_val > cmax_val):
            return authored_base, {}, f"utility_scoring_clamp_invalid:{path}"
        if cmin_val is not None:
            transformed = max(cmin_val, transformed)
        if cmax_val is not None:
            transformed = min(cmax_val, transformed)

        base_contrib = base_weight * transformed
        eff_contrib = effective_weight * transformed
        if not (math.isfinite(base_contrib) and math.isfinite(eff_contrib)):
            return authored_base, {}, f"utility_scoring_overflow:{path}"
        feature_delta_total += eff_contrib
        portfolio_delta_total += (eff_contrib - base_contrib)
        term_breakdowns.append({
            "path": path,
            "term_id": term_id,
            "observed": observed,
            "coerced_missing_to_zero": (not observed and missing_policy == "zero"),
            "raw_value": numeric_val if observed else None,
            "transformed_value": round(transformed, 6),
            "authored_weight": round(base_weight, 6),
            "effective_weight": round(effective_weight, 6),
            "portfolio_override_key": override_key if has_override else "",
            "contribution": round(eff_contrib, 6),
        })

    if not math.isfinite(feature_delta_total):
        return authored_base, {}, "utility_scoring_overflow"
    unclamped = int(round(float(authored_base) + feature_delta_total))
    effective_base = max(min_utility, min(max_utility, unclamped))
    provenance = {
        "authored_base_utility": int(authored_base),
        "feature_utility_delta": int(effective_base - authored_base),
        "portfolio_weight_delta": round(portfolio_delta_total, 6),
        "effective_base_utility": int(effective_base),
        "min_utility": int(min_utility),
        "max_utility": int(max_utility),
        "missing_features": list(missing_features),
        "terms": term_breakdowns,
    }
    return effective_base, provenance, ""


def evaluate_declarative_candidate_rules(
    scene_state: Any,
    rules: Iterable[Any],
    *,
    now_ms: int = 0,
    default_candidate_ttl_ms: int = 800,
    strategy_utility_projector: StrategyUtilityProjector | None = None,
    require_strategy_projection: bool = False,
    binding_id: str = "",
    portfolio_weight_overrides: Mapping[str, Any] | None = None,
    default_abstain_below: float | None = None,
) -> DeclarativeCandidateEvaluationResult:
    """Expand saved declarative rules into strongly bound intent candidates.

    One rule may iterate any saved SceneState list (normally ``entities``) and
    produce one candidate per entity. The evaluator remains pure and has no
    knowledge of games, colors, executors, controllers, input backends or Qt.
    """

    if not isinstance(scene_state, dict):
        return DeclarativeCandidateEvaluationResult(
            ok=False,
            scene_fresh=False,
            outcome="failure",
            detail="scene_state_must_be_dict",
            diagnostics={"real_input": False, "malformed_scene_state": True},
        )
    rule_list = list(rules) if isinstance(rules, (list, tuple)) else None
    if rule_list is None:
        return DeclarativeCandidateEvaluationResult(
            ok=False,
            scene_fresh=False,
            outcome="failure",
            detail="declarative_rules_must_be_list",
            diagnostics={"real_input": False, "malformed_rules": True},
        )

    scene = dict(scene_state)
    fresh, fresh_reason = _scene_is_fresh(scene, now_ms=int(now_ms))
    frame_id = str(scene.get("frame_id", "frame:unknown") or "frame:unknown")
    if not fresh:
        return DeclarativeCandidateEvaluationResult(
            ok=True,
            scene_fresh=False,
            outcome="no_candidate",
            detail=fresh_reason,
            diagnostics={
                "real_input": False,
                "frame_id": frame_id,
                "rule_count": len(rule_list),
                "candidate_count": 0,
            },
        )

    created_at_ms = int(scene.get("observed_at_ms", now_ms) or now_ms)
    scene_identity = scene_identity_from_scene_state(scene)
    candidates: list[BehaviorIntentCandidate] = []
    decisions: list[DeclarativeRuleDecision] = []
    malformed_count = 0
    expanded_context_count = 0
    deadline_resolutions: list[dict[str, Any]] = []
    deadline_rejection_count = 0
    strategy_projection_records: list[dict[str, Any]] = []
    strategy_projection_rejection_count = 0
    abstained_candidates: list[dict[str, Any]] = []

    for index, raw_rule in enumerate(rule_list):
        if not isinstance(raw_rule, dict):
            malformed_count += 1
            decisions.append(DeclarativeRuleDecision(
                rule_id=f"rule:{index}", matched=False, reason="rule_must_be_dict"
            ))
            continue
        rule = dict(raw_rule)
        base_rule_id = str(rule.get("rule_id", f"rule:{index}") or f"rule:{index}")
        if not bool(rule.get("enabled", True)):
            decisions.append(DeclarativeRuleDecision(rule_id=base_rule_id, matched=False, reason="rule_disabled"))
            continue
        contexts, context_reason = _for_each_contexts(rule, scene)
        if not contexts and context_reason not in {"expanded", "single_context"}:
            malformed_count += 1
            decisions.append(DeclarativeRuleDecision(
                rule_id=base_rule_id, matched=False, reason=context_reason
            ))
            continue
        expanded_context_count += len(contexts)
        for context_index, (context_identity, context, entity) in enumerate(contexts):
            rule_id = base_rule_id if not context_identity else f"{base_rule_id}:{context_identity}"
            matched, condition_results, reason = _rule_matches(rule, context)
            if not matched:
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id,
                    matched=False,
                    reason=reason,
                    condition_results=tuple(condition_results),
                    target_identity=context_identity,
                ))
                continue
            candidate_spec = rule.get("candidate")
            if not isinstance(candidate_spec, dict):
                malformed_count += 1
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id,
                    matched=False,
                    reason="matched_rule_missing_candidate_spec",
                    condition_results=tuple(condition_results),
                    target_identity=context_identity,
                ))
                continue
            resolved = _resolve_value(candidate_spec, context)
            if not isinstance(resolved, dict):
                malformed_count += 1
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id, matched=False, reason="candidate_spec_must_resolve_to_dict"
                ))
                continue
            intent_kind = str(resolved.get("intent_kind", "") or "").strip()
            if not intent_kind:
                malformed_count += 1
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id,
                    matched=False,
                    reason="candidate_missing_intent_kind",
                    condition_results=tuple(condition_results),
                    target_identity=context_identity,
                ))
                continue
            semantic_kind = str(resolved.get("semantic_kind", intent_kind) or intent_kind)
            ttl_ms = max(1, _number(
                resolved.get("ttl_ms", default_candidate_ttl_ms),
                default=default_candidate_ttl_ms,
            ))
            target_ref = dict(resolved.get("target_ref", {}) or {})
            if entity is not None and not target_ref:
                target_ref = _target_ref_from_entity(
                    entity,
                    scene_identity=scene_identity,
                    frame_id=frame_id,
                    observed_at_ms=created_at_ms,
                    semantic_kind=semantic_kind,
                )
            if target_ref:
                target_ref.setdefault("scene_identity", dict(scene_identity))
                target_ref.setdefault("frame_id", frame_id)
            target_identity = str(
                target_ref.get("track_id")
                or target_ref.get("stable_identity")
                or target_ref.get("entity_id")
                or context_identity
                or ""
            )
            default_candidate_id = f"candidate:{base_rule_id}:{frame_id}"
            if target_identity:
                default_candidate_id += f":{target_identity}"
            candidate_id = str(resolved.get("candidate_id", default_candidate_id) or default_candidate_id)
            observed_at_ms = _number(
                resolved.get(
                    "observed_at_ms",
                    entity.get("last_seen_ms", created_at_ms) if entity is not None else created_at_ms,
                ),
                default=created_at_ms,
            )
            deadline, deadline_error, deadline_diagnostics = _resolve_candidate_deadline(
                resolved,
                context,
                now_ms=int(now_ms),
                observed_at_ms=observed_at_ms,
            )
            deadline_resolutions.append({
                "rule_id": rule_id,
                "candidate_id": candidate_id,
                "target_identity": target_identity,
                **deadline_diagnostics,
            })
            if deadline_error:
                deadline_rejection_count += 1
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id,
                    matched=False,
                    reason=deadline_error,
                    condition_results=tuple(condition_results),
                    target_identity=target_identity,
                ))
                continue
            base_utility, scoring_provenance, scoring_error = compute_continuous_feature_utility(
                resolved,
                context,
                binding_id=binding_id,
                rule_id=base_rule_id,
                portfolio_weight_overrides=portfolio_weight_overrides,
            )
            if scoring_error:
                if not scoring_error.startswith("utility_feature_missing:"):
                    malformed_count += 1
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id,
                    matched=False,
                    reason=scoring_error,
                    condition_results=tuple(condition_results),
                    target_identity=target_identity,
                ))
                continue
            utility_contract, utility_error = _project_candidate_utility(
                resolved,
                base_utility=base_utility,
                scene_state=scene,
                strategy_utility_projector=strategy_utility_projector,
                require_strategy_projection=bool(require_strategy_projection),
                parameter_search=rule.get("parameter_search"),
                authored_candidate=candidate_spec,
            )
            merged_provenance = deepcopy(dict(utility_contract.get("utility_provenance", {}) or {}))
            if scoring_provenance:
                merged_provenance["continuous_feature_scoring"] = deepcopy(scoring_provenance)
            strategy_projection_records.append({
                "rule_id": rule_id,
                "candidate_id": candidate_id,
                "strategy_id": str(utility_contract.get("strategy_id", "") or ""),
                "memory_scope_id": str(utility_contract.get("memory_scope_id", "") or ""),
                "base_utility": int(utility_contract.get("base_utility", base_utility) or 0),
                "memory_utility_delta": int(utility_contract.get("memory_utility_delta", 0) or 0),
                "calibration_deficit": int(utility_contract.get("calibration_deficit", 0) or 0),
                "partition_complete": bool(utility_contract.get("partition_complete", True)),
                "effective_utility": int(utility_contract.get("utility", base_utility) or 0),
                "projection_applied": bool(utility_contract.get("strategy_projection_applied", False)),
                "projection_reason": str(utility_contract.get("strategy_projection_reason", "") or ""),
                "error": utility_error,
            })
            if utility_error:
                strategy_projection_rejection_count += 1
                malformed_count += 1
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id,
                    matched=False,
                    reason=utility_error,
                    condition_results=tuple(condition_results),
                    target_identity=target_identity,
                ))
                continue
            effective_utility = int(utility_contract["utility"])
            raw_scoring_cfg = resolved.get("utility_scoring")
            rule_abstain_raw = (
                raw_scoring_cfg.get("abstain_below")
                if isinstance(raw_scoring_cfg, Mapping)
                else None
            )
            rule_abstain_val, rule_abstain_ok = _safe_finite_float(rule_abstain_raw, default=None)
            default_abstain_val, default_abstain_ok = _safe_finite_float(default_abstain_below, default=None)
            if not rule_abstain_ok or not default_abstain_ok:
                malformed_count += 1
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id,
                    matched=False,
                    candidate_id=candidate_id,
                    reason="utility_abstain_below_invalid",
                    condition_results=tuple(condition_results),
                    target_identity=target_identity,
                ))
                continue
            effective_abstain_below: float | None
            if rule_abstain_val is not None and default_abstain_val is not None:
                effective_abstain_below = max(rule_abstain_val, default_abstain_val)
            elif rule_abstain_val is not None:
                effective_abstain_below = rule_abstain_val
            else:
                effective_abstain_below = default_abstain_val
            if (
                effective_abstain_below is not None
                and float(effective_utility) < float(effective_abstain_below)
            ):
                abstained_candidates.append({
                    "rule_id": rule_id,
                    "candidate_id": candidate_id,
                    "intent_kind": intent_kind,
                    "effective_utility": effective_utility,
                    "abstain_below": float(effective_abstain_below),
                    "reason": "utility_abstained_below_threshold",
                })
                decisions.append(DeclarativeRuleDecision(
                    rule_id=rule_id,
                    matched=False,
                    candidate_id=candidate_id,
                    reason="utility_abstained_below_threshold",
                    condition_results=tuple(condition_results),
                    target_identity=target_identity,
                ))
                continue
            candidate_payload = {
                **dict(resolved.get("payload", {}) or {}),
                **utility_contract.get("parameter_overrides", {}),
            }
            raw_effect_assertion = resolved.get("effect_assertion")
            if isinstance(raw_effect_assertion, Mapping) and raw_effect_assertion:
                candidate_payload["effect_assertion"] = deepcopy(dict(raw_effect_assertion))
            candidate = BehaviorIntentCandidate(
                candidate_id=candidate_id,
                intent_kind=intent_kind,
                priority=_number(resolved.get("priority", 0)),
                utility=effective_utility,
                strategy_id=str(utility_contract.get("strategy_id", "") or ""),
                memory_scope_id=str(utility_contract.get("memory_scope_id", "") or ""),
                strategy_set_revision=str(utility_contract.get("strategy_set_revision", "") or ""),
                base_utility=int(utility_contract.get("base_utility", base_utility) or 0),
                memory_utility_delta=int(utility_contract.get("memory_utility_delta", 0) or 0),
                utility_provenance=merged_provenance,
                strategy_snapshot_revision=int(utility_contract.get("strategy_snapshot_revision", 0) or 0),
                strategy_snapshot_hash=str(utility_contract.get("strategy_snapshot_hash", "") or ""),
                calibration_deficit=int(utility_contract.get("calibration_deficit", 0) or 0),
                partition_complete=bool(utility_contract.get("partition_complete", True)),
                payload=candidate_payload,
                source_evidence_ids=_evidence_ids(entity, scene, resolved),
                dedupe_key=str(
                    resolved.get(
                        "dedupe_key",
                        f"{semantic_kind}:{target_identity}" if target_identity else candidate_id,
                    )
                    or candidate_id
                ),
                created_at_ms=created_at_ms,
                expires_at_ms=int(now_ms) + ttl_ms,
                valid=bool(resolved.get("valid", True)),
                enabled=bool(resolved.get("enabled", True)),
                rejection_reason=str(resolved.get("rejection_reason", "") or ""),
                interruptible=bool(resolved.get("interruptible", True)),
                semantic_kind=semantic_kind,
                target_ref=target_ref,
                scene_identity=dict(scene_identity),
                observed_at_ms=observed_at_ms,
                deadline_at_monotonic_ms=deadline,
                confidence=_confidence(
                    resolved.get(
                        "confidence",
                        entity.get("confidence", 0.0) if entity is not None else 0.0,
                    )
                ),
                retention_policy=str(
                    resolved.get(
                        "retention_policy",
                        RETENTION_TARGET_MUST_BE_PRESENT if target_identity else RETENTION_PERSISTENT_UNTIL_TERMINAL,
                    )
                    or RETENTION_PERSISTENT_UNTIL_TERMINAL
                ),
            )
            candidates.append(candidate)
            decisions.append(DeclarativeRuleDecision(
                rule_id=rule_id,
                matched=True,
                candidate_id=candidate_id,
                reason="matched",
                condition_results=tuple(condition_results),
                target_identity=target_identity,
            ))

    return DeclarativeCandidateEvaluationResult(
        ok=malformed_count == 0,
        scene_fresh=True,
        outcome="candidates" if candidates else "no_candidate",
        candidates=candidates,
        decisions=decisions,
        detail="declarative_rules_evaluated" if malformed_count == 0 else "declarative_rules_malformed",
        diagnostics={
            "real_input": False,
            "frame_id": frame_id,
            "rule_count": len(rule_list),
            "expanded_context_count": expanded_context_count,
            "candidate_count": len(candidates),
            "target_bound_candidate_count": sum(1 for item in candidates if item.target_bound),
            "malformed_rule_count": malformed_count,
            "deadline_rejection_count": deadline_rejection_count,
            "deadline_resolutions": deadline_resolutions,
            "strategy_projection_count": sum(1 for item in strategy_projection_records if item.get("projection_applied")),
            "strategy_projection_rejection_count": strategy_projection_rejection_count,
            "strategy_projection_records": strategy_projection_records,
            "abstained_candidate_count": len(abstained_candidates),
            "abstained_candidates": abstained_candidates,
            "strategy_projection_required": bool(require_strategy_projection),
            "strategy_utility_projector_available": strategy_utility_projector is not None,
            "deadline_resolution_precedence": [
                "absolute",
                "anchored",
                "legacy_relative",
                "none",
            ],
            "anchored_absolute_deadline_supported": True,
            "business_intent_names_hardcoded": False,
            "entity_expansion_supported": True,
            "scene_identity": dict(scene_identity),
        },
    )


__all__ = [
    "DECLARATIVE_CANDIDATE_EVALUATION_CONTRACT",
    "DECLARATIVE_CANDIDATE_EVALUATION_SCHEMA",
    "DECLARATIVE_CANDIDATE_EVALUATOR_OP",
    "DECLARATIVE_CANDIDATE_RULE_SCHEMA",
    "DeclarativeCandidateEvaluationResult",
    "DeclarativeRuleDecision",
    "compute_continuous_feature_utility",
    "evaluate_declarative_candidate_rules",
]
