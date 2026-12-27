from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
from decimal import Decimal
import hashlib
from itertools import combinations, islice, zip_longest
import json
import math
from random import Random
from typing import Any, Mapping

from automation_studio.strategy_memory import (
    STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
    STRATEGY_PERFORMANCE_SCHEMA,
    resolve_successful_durations_ms,
)


STRATEGY_DECISION_CONTEXT_SCHEMA = "strategy_decision_context_v0_1"
STRATEGY_UTILITY_PROJECTION_POLICY_SCHEMA = "strategy_utility_projection_policy_v0_1"
STRATEGY_UTILITY_PROJECTION_SCHEMA = "strategy_utility_projection_v0_1"
STRATEGY_UTILITY_PROJECTION_CONTRACT = (
    "run_fixed_immutable_snapshot_explicit_saved_scope_approved_strategy_only_"
    "bounded_soft_utility_no_hard_constraint_mutation_v0_1"
)

_FORMAL_SCOPE_SOURCE_KINDS = {
    "saved_blueprint",
    "blueprint_resource",
    "behavior_profile",
}


class StrategyDecisionContractError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _snapshot_hash_payload(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    payload = deepcopy(dict(snapshot))
    payload.pop("snapshot_hash", None)
    payload.pop("snapshot_id", None)
    return payload


def _expected_snapshot_hash(snapshot: Mapping[str, Any]) -> str:
    payload = _snapshot_hash_payload(snapshot)
    return "sha256:" + hashlib.sha256(_canonical_payload(payload).encode("utf-8")).hexdigest()


def _strict_non_negative_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool):
        raise StrategyDecisionContractError(f"{field_name}_INVALID")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise StrategyDecisionContractError(f"{field_name}_INVALID") from exc
    if parsed < 0:
        raise StrategyDecisionContractError(f"{field_name}_INVALID")
    return parsed


def _unique_string_tuple(value: Any, *, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise StrategyDecisionContractError(f"{field_name}_REQUIRED")
    result: list[str] = []
    for item in value:
        text = _stable_text(item)
        if not text:
            raise StrategyDecisionContractError(f"{field_name}_EMPTY_ITEM")
        if text not in result:
            result.append(text)
    if not result:
        raise StrategyDecisionContractError(f"{field_name}_REQUIRED")
    return tuple(result)


_PARTITION_FORBIDDEN_CHARS = ("|", ";", "=")


def _strict_unit_float(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool):
        raise StrategyDecisionContractError(f"{field_name}_INVALID")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise StrategyDecisionContractError(f"{field_name}_INVALID") from exc
    if parsed < 0.0 or parsed > 1.0:
        raise StrategyDecisionContractError(f"{field_name}_INVALID")
    return parsed


def _normalize_partition_keys(value: Any) -> tuple[str, ...]:
    if value in (None, (), []):
        return ()
    if not isinstance(value, (list, tuple)):
        raise StrategyDecisionContractError("PARTITION_KEYS_INVALID")
    result: list[str] = []
    for item in value:
        if isinstance(item, bool):
            raise StrategyDecisionContractError("PARTITION_KEYS_INVALID")
        text = _stable_text(item)
        if not text or any(ch in text for ch in _PARTITION_FORBIDDEN_CHARS):
            raise StrategyDecisionContractError("PARTITION_KEYS_INVALID")
        if text not in result:
            result.append(text)
    return tuple(result)


def _normalize_resolved_partition(value: Any) -> dict[str, str]:
    if value in (None, {}):
        return {}
    if not isinstance(value, Mapping):
        raise StrategyDecisionContractError("RESOLVED_PARTITION_INVALID")
    result: dict[str, str] = {}
    for raw_k, raw_v in value.items():
        k = _stable_text(raw_k)
        if not k or any(ch in k for ch in _PARTITION_FORBIDDEN_CHARS):
            continue
        if raw_v is None or isinstance(raw_v, bool):
            continue
        if not isinstance(raw_v, (str, int)):
            continue
        v = str(raw_v).strip()
        if not v or any(ch in v for ch in _PARTITION_FORBIDDEN_CHARS):
            continue
        result[k] = v
    return result


def derive_partitioned_memory_scope_id(
    base_scope_id: str,
    partition_keys: tuple[str, ...] | list[str] | None,
    resolved_partition: Mapping[str, Any] | None,
) -> tuple[str, bool]:
    """Derive a canonical partitioned memory scope ID or fail closed when incomplete."""
    base = _stable_text(base_scope_id)
    keys = _normalize_partition_keys(partition_keys)
    if not keys:
        return base, bool(base)
    if not base:
        return "", False
    resolved = _normalize_resolved_partition(resolved_partition)
    parts: list[str] = []
    for key in sorted(keys):
        val = resolved.get(key, "")
        if not val:
            return "", False
        parts.append(f"{key}={val}")
    return f"{base}::part:" + ";".join(parts), True


def project_contextual_bandit(
    strategy_ids, snapshot, *, memory_scope_id, strategy_set_revision, context_partition=None,
    policy="ucb1", seed=None, min_warmup_trials=1, min_trials=3, exploration_c=math.sqrt(2),
    reliability_floor=0.8, min_reward_gain=0.025, minimum_duration_gain=0.15,
    training_enabled: bool | None = None,
):
    """Select from one admitted arm set and one verified StrategyMemory partition."""
    if policy not in {"ucb1", "thompson_beta"}:
        raise StrategyDecisionContractError("BANDIT_POLICY_UNSUPPORTED")
    min_warmup_trials = _strict_non_negative_int(min_warmup_trials, field_name="min_warmup_trials")
    min_trials = _strict_non_negative_int(min_trials, field_name="min_trials")
    if min_warmup_trials < 1 or min_trials < 3 or not math.isfinite(exploration_c) or exploration_c < 0:
        raise StrategyDecisionContractError("BANDIT_POLICY_BOUNDS_INVALID")
    reliability_floor = _strict_unit_float(reliability_floor, field_name="reliability_floor")
    min_reward_gain = _strict_unit_float(min_reward_gain, field_name="min_reward_gain")
    minimum_duration_gain = _strict_unit_float(minimum_duration_gain, field_name="minimum_duration_gain")
    partition = {} if context_partition is None else context_partition
    scope, complete = derive_partitioned_memory_scope_id(memory_scope_id, list(partition), partition)
    ids = sorted(set(strategy_ids))
    if not complete or "baseline" not in ids:
        raise StrategyDecisionContractError("BANDIT_CONTEXT_OR_BASELINE_REQUIRED")
    performance = {row["strategy_id"]: row for row in snapshot["performance"]
                   if row.get("memory_scope_id") == scope and row.get("strategy_set_revision") == strategy_set_revision}
    baseline = performance.get("baseline", {})
    reference = baseline.get("reward_reference_duration_ms") or baseline.get("success_p50_duration_ms") or None
    base_trials = baseline.get("reward_count", 0)
    base_mean = baseline.get("mean_reward", 0.0)
    base_reliability = baseline.get("reliability", 0.0)
    base_duration = baseline.get("success_p50_duration_ms", 0)
    rows = {}
    for arm in ids:
        facts = performance.get(arm, {})
        trials = facts.get("reward_count", 0)
        state = facts.get("optimization_state", "neutral")
        if state == "demoted" or facts.get("current_failure_streak", 0) >= 2:
            state = "demoted"
        mean = facts.get("mean_reward", 0.0)
        reliability = facts.get("reliability", 0.0)
        duration = facts.get("success_p50_duration_ms", 0)
        promotes = (
            arm != "baseline" and state != "demoted" and base_trials >= min_warmup_trials and trials >= min_trials
            and reliability >= max(reliability_floor, base_reliability)
            and (mean >= base_mean + min_reward_gain
                 or (0 < duration <= (1 - minimum_duration_gain) * base_duration and mean >= base_mean))
        )
        rows[arm] = {
            "trials": trials, "reliability": reliability, "mean_reward": mean, "success_p50_duration_ms": duration,
            "reward_beta_alpha": facts.get("reward_beta_alpha", 1.0), "reward_beta_beta": facts.get("reward_beta_beta", 1.0),
            "optimization_state": state, "promotable": promotes, "ucb_score": None, "selection_score": None,
            "selected_reason": "demoted" if state == "demoted" else "",
        }
    active = [arm for arm, row in rows.items() if row["optimization_state"] != "demoted"]
    pulls = sum(rows[arm]["trials"] for arm in active)
    random = Random(0 if seed is None else seed)
    for arm in active:
        row = rows[arm]
        if row["trials"]:
            row["ucb_score"] = row["mean_reward"] + exploration_c * math.sqrt(math.log(pulls) / row["trials"])
        if training_enabled is False:
            row["selection_score"] = row["mean_reward"]
        else:
            row["selection_score"] = row["ucb_score"] if policy == "ucb1" else random.betavariate(
                row["reward_beta_alpha"], row["reward_beta_beta"])
    warmup = sorted((arm for arm in active if rows[arm]["trials"] < min_warmup_trials),
                    key=lambda arm: (arm != "baseline", rows[arm]["trials"], arm))
    selected = warmup[0] if warmup else min(active, key=lambda arm: (-rows[arm]["selection_score"], arm), default=None)
    reason = "warmup" if warmup else policy if selected else "all_demoted"
    if selected:
        rows[selected]["selected_reason"] = reason
    winner = min((arm for arm in active if rows[arm]["promotable"]),
                 key=lambda arm: (-rows[arm]["mean_reward"], -rows[arm]["reliability"], arm), default=None)
    if training_enabled is False:
        if winner is not None:
            selected, reason = winner, "training_disabled_verified_winner"
        elif "baseline" in active:
            selected, reason = "baseline", "training_disabled_baseline"
        else:
            best_active = min(
                active,
                key=lambda arm: (-rows[arm]["mean_reward"], -rows[arm]["reliability"], arm),
                default=None,
            )
            selected = best_active
            reason = "training_disabled_fallback" if best_active else "all_demoted"
        for arm in active:
            rows[arm]["selected_reason"] = reason if arm == selected else ""
    return {"strategy_id": selected, "memory_scope_id": scope, "strategy_set_revision": strategy_set_revision,
            "baseline_duration_ms": reference, "recommended_winner": winner, "selected_reason": reason,
            "training_enabled": training_enabled, "arms": rows}


def _median_float(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(x) for x in values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _project_corridor(
    performance: list[dict[str, Any]], *, scope: str, strategy_set_revision: str, max_spread_px: float,
) -> dict[str, Any]:
    records = [record for record in performance
               if record.get("memory_scope_id") == scope and record.get("strategy_set_revision") == strategy_set_revision]
    blocked_at = max((record.get("corridor_blocked_at_ns", 0) for record in records), default=0)
    samples = {
        sample["evidence_ref"]: sample
        for record in records
        for sample in record.get("corridor_samples", [])
        if sample["completed_at_ns"] > blocked_at
    }
    recent = sorted(samples.values(), key=lambda sample: sample["completed_at_ns"])[-8:]
    result = {"sample_count": len(recent), "promoted": False, "max_spread_px": max_spread_px}
    if len(recent) < 3:
        return {**result, "reason": "corridor_demoted_after_stall" if blocked_at else "insufficient_verified_samples"}
    axes = list(zip(*(sample["displacement_px"] for sample in recent)))
    spread = [max(axis) - min(axis) for axis in axes]
    if max(spread) > max_spread_px:
        return {**result, "spread_px": spread, "reason": "corridor_spread_exceeded"}
    return {
        **result, "spread_px": spread,
        "promoted": True, "reason": "verified_corridor_converged",
        "displacement_px": [_median_float(list(axis)) for axis in axes],
        "sample_refs": [sample["evidence_ref"] for sample in recent],
    }


@dataclass(frozen=True)
class StrategyDecisionContext:
    memory_scope_id: str
    strategy_id: str
    strategy_set_revision: str
    approved_strategy_ids: tuple[str, ...]
    base_utility: int
    scope_source_kind: str
    scope_source_id: str
    scope_source_revision: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    partition_keys: tuple[str, ...] = ()
    resolved_partition: dict[str, str] = field(default_factory=dict)
    partition_complete: bool = True
    schema: str = STRATEGY_DECISION_CONTEXT_SCHEMA

    @property
    def strategy_approved(self) -> bool:
        return self.strategy_id in self.approved_strategy_ids

    @property
    def effective_memory_scope_id(self) -> str:
        if not self.partition_keys:
            return self.memory_scope_id
        if not self.partition_complete:
            return ""
        derived, ok = derive_partitioned_memory_scope_id(
            self.memory_scope_id,
            self.partition_keys,
            self.resolved_partition,
        )
        return derived if ok else ""

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": self.schema,
            "memory_scope_id": self.memory_scope_id,
            "strategy_id": self.strategy_id,
            "strategy_set_revision": self.strategy_set_revision,
            "approved_strategy_ids": list(self.approved_strategy_ids),
            "base_utility": int(self.base_utility),
            "scope_source": {
                "kind": self.scope_source_kind,
                "source_id": self.scope_source_id,
                "revision": self.scope_source_revision,
            },
            "metadata": deepcopy(self.metadata),
        }
        if self.partition_keys:
            payload["partition_keys"] = list(self.partition_keys)
            payload["resolved_partition"] = dict(self.resolved_partition)
            payload["partition_complete"] = bool(self.partition_complete)
            payload["effective_memory_scope_id"] = self.effective_memory_scope_id
        return payload


@dataclass(frozen=True)
class StrategyUtilityProjectionResult:
    ok: bool
    projection: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "projection": deepcopy(self.projection),
            "error_code": self.error_code,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class BoundedSearchCalibration:
    min_trials: int


def bounded_parameter_variants(search, baseline, context):
    """Validate a saved search domain and enumerate bounded one-coordinate perturbations."""
    required = {"max_variants", "min_trials", "domains"}
    if (not isinstance(search, Mapping) or not required <= set(search)
            or set(search) - required - {"combine"} or type(search.get("combine", False)) is not bool):
        raise StrategyDecisionContractError("G3_PARAMETER_SEARCH_FIELDS_INVALID")
    maximum, trials = search["max_variants"], search["min_trials"]
    if type(maximum) is not int or not 1 <= maximum <= 32 or type(trials) is not int or not 2 <= trials <= 32:
        raise StrategyDecisionContractError("G3_PARAMETER_SEARCH_BUDGET_INVALID")
    if set(context.get("partition_keys", ())) != {"role_slot", "scene_id"}:
        raise StrategyDecisionContractError("G3_PARAMETER_SEARCH_REQUIRES_ROLE_AND_SCENE")
    domains = search["domains"]
    if not isinstance(domains, Mapping) or not 1 <= len(domains) <= 32:
        raise StrategyDecisionContractError("G3_PARAMETER_SEARCH_DOMAINS_INVALID")
    from automation_studio.nodes.task_flow import resolve_timed_directional_controller_params
    from automation_studio.weighted_action_pool import ENGAGEMENT_RADIUS_FIELDS, normalize_engagement_overrides

    candidates = []
    for path, domain in sorted(domains.items()):
        parts = path.split(".")
        is_movement = parts[0] == "movement_params" and len(parts) == 2 and parts[1] in ENGAGEMENT_RADIUS_FIELDS
        if parts[0] == "controller_params" and len(parts) == 2 and parts[1] in {
            "hold_ms", "action_mode", "tap_hold_ms", "tap_gap_ms",
        }:
            is_weight = False
            original = baseline.get(parts[0], {}).get(parts[1])
        elif is_movement:
            is_weight = False
            original = baseline.get(parts[0], {}).get(parts[1])
        elif parts[:2] == ["action_pool_params", "weight_overrides"] and len(parts) == 3:
            is_weight = True
            original = baseline.get(parts[0], {}).get(parts[1], {}).get(parts[2])
        else:
            raise StrategyDecisionContractError(f"G3_PARAMETER_SEARCH_PATH_UNSUPPORTED:{path}")
        if original is None or not isinstance(domain, Mapping):
            raise StrategyDecisionContractError(f"G3_PARAMETER_SEARCH_BASELINE_REQUIRED:{path}")
        if set(domain) == {"choices"} and isinstance(domain["choices"], list) and 1 <= len(domain["choices"]) <= 32:
            values = domain["choices"]
        elif set(domain) == {"min", "max", "step"}:
            raw = [domain[key] for key in ("min", "max", "step")]
            if any(type(value) not in {int, float} or not math.isfinite(value) for value in raw) or (
                not is_weight and not is_movement and any(type(value) is not int for value in raw)
            ):
                raise StrategyDecisionContractError(f"G3_PARAMETER_SEARCH_RANGE_INVALID:{path}")
            lower, upper, step = (Decimal(str(value)) for value in raw)
            if lower > upper or step <= 0 or (upper - lower) % step != 0:
                raise StrategyDecisionContractError(f"G3_PARAMETER_SEARCH_RANGE_INVALID:{path}")
            last = int((upper - lower) / step)
            # Deterministically spread the bounded samples across the full interval.
            segments = min(last, maximum)
            indices = [0, last] if last else [0]
            if segments:
                indices.extend(index * last // segments for index in range(1, segments))
            lattice = [lower + index * step for index in indices]
            values = [int(value) if value == value.to_integral_value() else float(value) for value in lattice]
        else:
            raise StrategyDecisionContractError(f"G3_PARAMETER_SEARCH_DOMAIN_INVALID:{path}")
        options = []
        for value in [original, *values]:
            if is_weight:
                if type(value) not in {int, float} or not math.isfinite(value) or value < 0:
                    raise StrategyDecisionContractError(f"G3_PARAMETER_SEARCH_WEIGHT_INVALID:{path}")
            elif is_movement:
                normalize_engagement_overrides({parts[1]: value})
            else:
                resolve_timed_directional_controller_params({}, {parts[1]: value})
            if value != original and value not in options:
                options.append(value)
        candidates.append([(path, value) for value in options])
    coordinates = [item for row in zip_longest(*candidates) for item in row if item is not None][:maximum]
    if not coordinates:
        raise StrategyDecisionContractError("G3_PARAMETER_SEARCH_HAS_NO_VARIANTS")
    identity = hashlib.sha256(_canonical_payload([search, baseline, context]).encode()).hexdigest()[:24]
    variants = {context["strategy_id"]: {}}
    proposals = [(item,) for item in coordinates]
    if search.get("combine"):
        cross_group = (pair for pair in combinations(coordinates, 2)
                       if pair[0][0].split(".", 1)[0] != pair[1][0].split(".", 1)[0])
        proposals.extend(islice(cross_group, maximum - len(proposals)))
    for index, coordinates in enumerate(proposals, 1):
        overrides = {}
        for path, value in coordinates:
            group, *keys = path.split(".")
            if group not in overrides:
                overrides[group] = deepcopy(baseline[group])
            target = overrides[group]
            for key in keys[:-1]:
                target = target[key]
            target[keys[-1]] = value
        variants[f"{context['strategy_id']}:g3:{identity}:{index}"] = overrides
    return variants, f"{context['strategy_set_revision']}:g3:{identity}"


def normalize_strategy_decision_context(value: Any) -> StrategyDecisionContext:
    if isinstance(value, StrategyDecisionContext):
        return value
    if not isinstance(value, Mapping):
        raise StrategyDecisionContractError("STRATEGY_DECISION_CONTEXT_REQUIRED")
    schema = _stable_text(value.get("schema", STRATEGY_DECISION_CONTEXT_SCHEMA))
    if schema != STRATEGY_DECISION_CONTEXT_SCHEMA:
        raise StrategyDecisionContractError("STRATEGY_DECISION_CONTEXT_SCHEMA_UNSUPPORTED")
    memory_scope_id = _stable_text(value.get("memory_scope_id"))
    strategy_id = _stable_text(value.get("strategy_id"))
    strategy_set_revision = _stable_text(value.get("strategy_set_revision"))
    if not memory_scope_id:
        raise StrategyDecisionContractError("STRATEGY_MEMORY_SCOPE_ID_REQUIRED")
    if not strategy_id:
        raise StrategyDecisionContractError("STRATEGY_ID_REQUIRED")
    if not strategy_set_revision:
        raise StrategyDecisionContractError("STRATEGY_SET_REVISION_REQUIRED")
    approved_strategy_ids = _unique_string_tuple(
        value.get("approved_strategy_ids"), field_name="APPROVED_STRATEGY_IDS"
    )
    source = value.get("scope_source")
    if not isinstance(source, Mapping):
        raise StrategyDecisionContractError("STRATEGY_SCOPE_SOURCE_REQUIRED")
    source_kind = _stable_text(source.get("kind"))
    source_id = _stable_text(source.get("source_id"))
    source_revision = _stable_text(source.get("revision"))
    if source_kind not in _FORMAL_SCOPE_SOURCE_KINDS:
        raise StrategyDecisionContractError("STRATEGY_SCOPE_SOURCE_KIND_UNSUPPORTED")
    if not source_id:
        raise StrategyDecisionContractError("STRATEGY_SCOPE_SOURCE_ID_REQUIRED")
    base_utility = int(value.get("base_utility", 0) or 0)
    metadata = deepcopy(value.get("metadata", {})) if isinstance(value.get("metadata", {}), Mapping) else {}
    partition_keys = _normalize_partition_keys(value.get("partition_keys"))
    resolved_partition = _normalize_resolved_partition(value.get("resolved_partition"))
    if partition_keys:
        _, derived_complete = derive_partitioned_memory_scope_id(
            memory_scope_id, partition_keys, resolved_partition
        )
        explicit_complete = value.get("partition_complete")
        partition_complete = False if explicit_complete is False else bool(derived_complete)
    else:
        partition_complete = True
    return StrategyDecisionContext(
        memory_scope_id=memory_scope_id,
        strategy_id=strategy_id,
        strategy_set_revision=strategy_set_revision,
        approved_strategy_ids=approved_strategy_ids,
        base_utility=base_utility,
        scope_source_kind=source_kind,
        scope_source_id=source_id,
        scope_source_revision=source_revision,
        metadata=metadata,
        partition_keys=partition_keys,
        resolved_partition=resolved_partition,
        partition_complete=partition_complete,
    )


def normalize_strategy_utility_projection_policy(value: Any | None) -> dict[str, Any]:
    raw = dict(value or {}) if isinstance(value, Mapping) else {}
    schema = _stable_text(raw.get("schema", STRATEGY_UTILITY_PROJECTION_POLICY_SCHEMA))
    if schema != STRATEGY_UTILITY_PROJECTION_POLICY_SCHEMA:
        raise StrategyDecisionContractError("STRATEGY_UTILITY_PROJECTION_POLICY_SCHEMA_UNSUPPORTED")
    max_abs_delta = _strict_non_negative_int(raw.get("max_abs_delta", 25), field_name="MAX_ABS_DELTA")
    min_verified_episodes = _strict_non_negative_int(
        raw.get("min_verified_episodes", 2), field_name="MIN_VERIFIED_EPISODES"
    )
    evidence_saturation_episodes = _strict_non_negative_int(
        raw.get("evidence_saturation_episodes", 8), field_name="EVIDENCE_SATURATION_EPISODES"
    )
    state_bias = _strict_non_negative_int(raw.get("state_bias", 5), field_name="STATE_BIAS")
    if max_abs_delta > 10_000:
        raise StrategyDecisionContractError("MAX_ABS_DELTA_INVALID")
    if min_verified_episodes > 100_000:
        raise StrategyDecisionContractError("MIN_VERIFIED_EPISODES_INVALID")
    if evidence_saturation_episodes < 1 or evidence_saturation_episodes > 100_000:
        raise StrategyDecisionContractError("EVIDENCE_SATURATION_EPISODES_INVALID")
    if state_bias > max_abs_delta:
        raise StrategyDecisionContractError("STATE_BIAS_EXCEEDS_MAX_ABS_DELTA")
    enable_peer_calibration = bool(raw.get("enable_peer_calibration", False))
    enable_duration_efficiency = bool(raw.get("enable_duration_efficiency", False))
    max_efficiency_cap = max_abs_delta // 2
    if "max_efficiency_delta" in raw and raw.get("max_efficiency_delta") is not None:
        max_efficiency_delta = _strict_non_negative_int(
            raw.get("max_efficiency_delta"), field_name="MAX_EFFICIENCY_DELTA"
        )
        if max_efficiency_delta > max_efficiency_cap:
            raise StrategyDecisionContractError("MAX_EFFICIENCY_DELTA_EXCEEDS_HALF_MAX_ABS_DELTA")
    else:
        max_efficiency_delta = min(12, max_efficiency_cap)
    min_efficiency_reliability_floor = _strict_unit_float(
        raw.get("min_efficiency_reliability_floor", 0.75),
        field_name="MIN_EFFICIENCY_RELIABILITY_FLOOR",
    )
    efficiency_deadband_ratio = _strict_unit_float(
        raw.get("efficiency_deadband_ratio", 0.10),
        field_name="EFFICIENCY_DEADBAND_RATIO",
    )
    return {
        "schema": STRATEGY_UTILITY_PROJECTION_POLICY_SCHEMA,
        "policy_id": _stable_text(raw.get("policy_id", "strategy.utility.default"))
        or "strategy.utility.default",
        "max_abs_delta": max_abs_delta,
        "min_verified_episodes": min_verified_episodes,
        "evidence_saturation_episodes": evidence_saturation_episodes,
        "state_bias": state_bias,
        "enable_peer_calibration": enable_peer_calibration,
        "enable_duration_efficiency": enable_duration_efficiency,
        "max_efficiency_delta": max_efficiency_delta,
        "min_efficiency_reliability_floor": min_efficiency_reliability_floor,
        "efficiency_deadband_ratio": efficiency_deadband_ratio,
    }


class StrategyUtilityProjectionService:
    """Read-only soft utility projection over one immutable run snapshot.

    The service never receives a memory Store and therefore cannot observe commits that
    occur after construction.  Generic Behavior memory is matched only by the explicit
    Saved Blueprint / BehaviorProfile scope contract.  Legacy Desktop Operator records
    that only carry goal/environment signatures are deliberately not treated as generic
    Behavior history.
    """

    def __init__(self, run_snapshot: Mapping[str, Any], *, training_enabled: bool | None = None) -> None:
        if not isinstance(run_snapshot, Mapping):
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_REQUIRED")
        snapshot = deepcopy(dict(run_snapshot))
        if _stable_text(snapshot.get("schema")) != STRATEGY_MEMORY_SNAPSHOT_SCHEMA:
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_SCHEMA_UNSUPPORTED")
        revision = _strict_non_negative_int(snapshot.get("revision"), field_name="SNAPSHOT_REVISION")
        snapshot_hash = _stable_text(snapshot.get("snapshot_hash"))
        if not snapshot_hash or snapshot_hash != _expected_snapshot_hash(snapshot):
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_HASH_MISMATCH")
        performance = snapshot.get("performance", [])
        if not isinstance(performance, list):
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_PERFORMANCE_INVALID")
        self._snapshot = snapshot
        self._snapshot_revision = revision
        self._snapshot_hash = snapshot_hash
        self._training_enabled = training_enabled
        self._perf_index: dict[tuple[str, str, str], list[dict[str, Any]]] = self._build_perf_index(performance)

    @staticmethod
    def _build_perf_index(performance: list[Any]) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
        index: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for raw in list(performance):
            if not isinstance(raw, Mapping):
                continue
            if _stable_text(raw.get("schema")) != STRATEGY_PERFORMANCE_SCHEMA:
                continue
            key = (
                _stable_text(raw.get("memory_scope_id")),
                _stable_text(raw.get("strategy_set_revision")),
                _stable_text(raw.get("strategy_id")),
            )
            if not all(key):
                continue
            index.setdefault(key, []).append(deepcopy(dict(raw)))
        return index

    @property
    def training_enabled(self) -> bool | None:
        return self._training_enabled

    @property
    def snapshot_revision(self) -> int:
        return self._snapshot_revision

    @property
    def snapshot_hash(self) -> str:
        return self._snapshot_hash

    def advance_snapshot(self, new_snapshot: Mapping[str, Any]) -> None:
        """Advance to a newer verified immutable snapshot at a clean episode boundary."""
        if not isinstance(new_snapshot, Mapping):
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_REQUIRED")
        snapshot = deepcopy(dict(new_snapshot))
        if _stable_text(snapshot.get("schema")) != STRATEGY_MEMORY_SNAPSHOT_SCHEMA:
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_SCHEMA_UNSUPPORTED")
        revision = _strict_non_negative_int(snapshot.get("revision"), field_name="SNAPSHOT_REVISION")
        if revision < self._snapshot_revision:
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_REVISION_REGRESSION")
        snapshot_hash = _stable_text(snapshot.get("snapshot_hash"))
        if not snapshot_hash or snapshot_hash != _expected_snapshot_hash(snapshot):
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_HASH_MISMATCH")
        performance = snapshot.get("performance", [])
        if not isinstance(performance, list):
            raise StrategyDecisionContractError("STRATEGY_MEMORY_SNAPSHOT_PERFORMANCE_INVALID")
        self._snapshot = snapshot
        self._snapshot_revision = revision
        self._snapshot_hash = snapshot_hash
        self._perf_index = self._build_perf_index(performance)

    def _matching_scope_performances(
        self,
        *,
        memory_scope_id: str,
        strategy_set_revision: str,
        approved_strategy_ids: tuple[str, ...],
    ) -> dict[str, list[dict[str, Any]]]:
        by_strategy: dict[str, list[dict[str, Any]]] = {}
        for sid in approved_strategy_ids:
            rows = self._perf_index.get((memory_scope_id, strategy_set_revision, sid), [])
            by_strategy[sid] = [deepcopy(item) for item in rows]
        return by_strategy

    def _matching_performance(self, context: StrategyDecisionContext) -> list[dict[str, Any]]:
        target_scope = context.effective_memory_scope_id
        if not target_scope:
            return []
        by_strategy = self._matching_scope_performances(
            memory_scope_id=target_scope,
            strategy_set_revision=context.strategy_set_revision,
            approved_strategy_ids=(context.strategy_id,),
        )
        return by_strategy.get(context.strategy_id, [])

    def _project_parameter_search(self, context, policy, search: BoundedSearchCalibration):
        pool = self._matching_scope_performances(
            memory_scope_id=context.effective_memory_scope_id,
            strategy_set_revision=context.strategy_set_revision,
            approved_strategy_ids=context.approved_strategy_ids,
        )
        if any(len(rows) > 1 for rows in pool.values()):
            return StrategyUtilityProjectionResult(False, error_code="STRATEGY_MEMORY_SCOPE_AMBIGUOUS")
        profiles = {sid: rows[0] if rows else {} for sid, rows in pool.items()}
        baseline = profiles[context.strategy_id]
        minimum = search.min_trials
        minimum_gain = max(0.10, policy["efficiency_deadband_ratio"])
        baseline_p50 = baseline.get("success_p50_duration_ms", 0)
        baseline_reliability = baseline.get("reliability", 0)
        selected = context.strategy_id
        reason = "baseline_calibration"
        assessments = {}
        if baseline.get("verified_episode_count", 0) >= minimum:
            calibrating = []
            promoted = []
            for sid, row in profiles.items():
                if sid == context.strategy_id:
                    continue
                p50 = row.get("success_p50_duration_ms", 0)
                reliability = row.get("reliability", 0)
                count = row.get("verified_episode_count", 0)
                if row.get("optimization_state") == "demoted":
                    state = "demoted"
                elif count < minimum:
                    state = "calibrating"
                    calibrating.append(sid)
                elif row.get("optimization_state") == "promoted" and reliability >= baseline_reliability:
                    state = "promoted"
                    promoted.append((p50, -reliability, sid))
                else:
                    state = "retained"
                assessments[sid] = {"state": state, "verified_trials": count, "reliability": reliability, "success_p50_ms": p50}
            if self._training_enabled is False:
                if promoted:
                    selected, reason = min(promoted)[2], "training_disabled_promoted_variant"
                else:
                    selected, reason = context.strategy_id, "training_disabled_retained_baseline"
            elif calibrating:
                selected, reason = calibrating[0], "variant_calibration"
            elif promoted:
                selected, reason = min(promoted)[2], "promoted_variant"
            else:
                reason = "retained_baseline"
        elif self._training_enabled is False:
            selected, reason = context.strategy_id, "training_disabled_retained_baseline"
        metadata = {key: value for key, value in context.metadata.items() if key != "bounded_parameter_search"}
        result = self.project(replace(context, strategy_id=selected, metadata=metadata), policy)
        if not result.ok:
            return result
        result.projection["projection_reason"] = reason
        result.projection["calibration_deficit"] = (
            0
            if self._training_enabled is False
            else max(0, minimum - profiles[selected].get("verified_episode_count", 0))
        )
        result.projection["utility_provenance"]["bounded_parameter_search"] = {
            "selection_reason": reason,
            "baseline_strategy_id": context.strategy_id,
            "baseline_success_p50_ms": baseline_p50,
            "baseline_reliability": baseline_reliability,
            "minimum_relative_gain": minimum_gain,
            "reliability_floor": policy["min_efficiency_reliability_floor"],
            "min_trials": minimum,
            "variants": assessments,
        }
        return result

    def project(
        self,
        context_value: Any,
        policy_value: Any | None = None,
    ) -> StrategyUtilityProjectionResult:
        try:
            context = normalize_strategy_decision_context(context_value)
            policy = normalize_strategy_utility_projection_policy(policy_value)
        except StrategyDecisionContractError as exc:
            return StrategyUtilityProjectionResult(
                False, error_code=str(exc), detail="strategy decision contract rejected"
            )
        if not context.strategy_approved:
            return StrategyUtilityProjectionResult(
                False,
                error_code="STRATEGY_NOT_APPROVED_FOR_DECISION_CONTEXT",
                detail="memory cannot admit an unapproved strategy",
            )
        search = context.metadata.get("bounded_parameter_search")
        if isinstance(search, BoundedSearchCalibration) and context.partition_complete:
            return self._project_parameter_search(context, policy, search)

        if context.partition_keys and not context.partition_complete:
            projection = {
                "schema": STRATEGY_UTILITY_PROJECTION_SCHEMA,
                "contract": STRATEGY_UTILITY_PROJECTION_CONTRACT,
                "memory_scope_id": context.memory_scope_id,
                "base_memory_scope_id": context.memory_scope_id,
                "effective_memory_scope_id": "",
                "partition_complete": False,
                "strategy_id": context.strategy_id,
                "strategy_set_revision": context.strategy_set_revision,
                "strategy_approved": True,
                "base_utility": int(context.base_utility),
                "memory_utility_delta": 0,
                "reliability_utility_delta": 0,
                "efficiency_utility_delta": 0,
                "calibration_deficit": 0,
                "candidate_success_p50_ms": 0.0,
                "peer_reference_p50_ms": 0.0,
                "effective_utility": int(context.base_utility),
                "snapshot_revision": self._snapshot_revision,
                "snapshot_hash": self._snapshot_hash,
                "evidence_count": 0,
                "reliability": 0.0,
                "optimization_state": "neutral",
                "projection_reason": "partition_context_incomplete",
                "utility_provenance": {
                    "source": "verified_strategy_memory_immutable_snapshot",
                    "policy_id": policy["policy_id"],
                    "performance_key": "",
                    "scope_source_kind": context.scope_source_kind,
                    "scope_source_id": context.scope_source_id,
                    "scope_source_revision": context.scope_source_revision,
                    "partition_keys": list(context.partition_keys),
                    "resolved_partition": dict(context.resolved_partition),
                    "partition_complete": False,
                    "calibration_deficit": 0,
                    "reliability_utility_delta": 0,
                    "efficiency_utility_delta": 0,
                    "peer_reference_p50_ms": 0.0,
                },
                "hard_priority_mutated": False,
                "deadline_mutated": False,
                "generation_or_freshness_mutated": False,
                "target_identity_mutated": False,
                "approval_state_mutated": False,
                "store_read_during_projection": False,
                "runner_write_enabled": False,
                "blueprint_mutation_enabled": False,
            }
            return StrategyUtilityProjectionResult(
                True,
                projection=projection,
                detail="partition context incomplete; fail-closed to baseline utility",
            )

        target_scope = context.effective_memory_scope_id
        by_strategy = self._matching_scope_performances(
            memory_scope_id=target_scope,
            strategy_set_revision=context.strategy_set_revision,
            approved_strategy_ids=context.approved_strategy_ids,
        )
        matches = by_strategy.get(context.strategy_id, [])
        if len(matches) > 1:
            return StrategyUtilityProjectionResult(
                False,
                error_code="STRATEGY_MEMORY_SCOPE_AMBIGUOUS",
                detail="multiple performance records matched one strategy decision context",
            )

        record = matches[0] if matches else {}
        episode_count = int(record.get("verified_episode_count", 0) or 0)
        reliability = max(0.0, min(1.0, float(record.get("reliability", 0.0) or 0.0)))
        optimization_state = _stable_text(record.get("optimization_state", "neutral")) or "neutral"
        if optimization_state not in {"neutral", "promoted", "demoted"}:
            optimization_state = "neutral"

        min_verified_episodes = int(policy["min_verified_episodes"])
        calibration_deficit = 0
        if (
            self._training_enabled is not False
            and bool(policy["enable_peer_calibration"])
            and optimization_state != "demoted"
        ):
            if episode_count < min_verified_episodes:
                calibration_deficit = max(0, min_verified_episodes - episode_count)

        reason = "no_matching_memory"
        reliability_state_delta = 0
        if record and episode_count < min_verified_episodes:
            reason = "insufficient_verified_evidence"
        elif record:
            evidence_factor = min(
                1.0,
                episode_count / float(max(1, int(policy["evidence_saturation_episodes"]))),
            )
            centered_reliability = (2.0 * reliability) - 1.0
            reliability_delta = int(
                round(float(policy["max_abs_delta"]) * centered_reliability * evidence_factor)
            )
            state_delta = 0
            if optimization_state == "promoted":
                state_delta = int(policy["state_bias"])
            elif optimization_state == "demoted":
                state_delta = -int(policy["state_bias"])
            unclamped = reliability_delta + state_delta
            bound = int(policy["max_abs_delta"])
            reliability_state_delta = max(-bound, min(bound, unclamped))
            reason = "verified_historical_performance"

        efficiency_delta = 0
        candidate_success_p50_ms = 0.0
        peer_reference_p50_ms = 0.0
        self_succ_durs = resolve_successful_durations_ms(record)
        if self_succ_durs:
            candidate_success_p50_ms = float(record.get("success_p50_duration_ms", 0.0) or 0.0)
            if candidate_success_p50_ms <= 0.0:
                candidate_success_p50_ms = _median_float([float(x) for x in self_succ_durs])

        if (
            bool(policy["enable_duration_efficiency"])
            and int(policy["max_efficiency_delta"]) > 0
            and len(context.approved_strategy_ids) >= 2
        ):
            min_succ_samples = max(1, min_verified_episodes)
            reliability_floor = float(policy["min_efficiency_reliability_floor"])
            eligible_peer_p50s: dict[str, float] = {}
            for peer_sid in context.approved_strategy_ids:
                peer_matches = by_strategy.get(peer_sid, [])
                if len(peer_matches) != 1:
                    continue
                peer_rec = peer_matches[0]
                peer_ep_count = int(peer_rec.get("verified_episode_count", 0) or 0)
                if peer_ep_count < min_verified_episodes:
                    continue
                peer_state = _stable_text(peer_rec.get("optimization_state", "neutral")) or "neutral"
                if peer_state == "demoted":
                    continue
                peer_rel = max(0.0, min(1.0, float(peer_rec.get("reliability", 0.0) or 0.0)))
                if peer_rel < reliability_floor:
                    continue
                peer_succ_durs = resolve_successful_durations_ms(peer_rec)
                if len(peer_succ_durs) < min_succ_samples:
                    continue
                peer_p50 = float(peer_rec.get("success_p50_duration_ms", 0.0) or 0.0)
                if peer_p50 <= 0.0:
                    peer_p50 = _median_float([float(x) for x in peer_succ_durs])
                if peer_p50 > 0.0:
                    eligible_peer_p50s[peer_sid] = peer_p50

            if len(eligible_peer_p50s) >= 2 and context.strategy_id in eligible_peer_p50s:
                peer_reference_p50_ms = _median_float(list(eligible_peer_p50s.values()))
                if peer_reference_p50_ms > 0.0:
                    rel_gain = (
                        peer_reference_p50_ms - eligible_peer_p50s[context.strategy_id]
                    ) / peer_reference_p50_ms
                    if abs(rel_gain) >= float(policy["efficiency_deadband_ratio"]):
                        scaled = max(-1.0, min(1.0, rel_gain / 0.50))
                        eff_bound = int(policy["max_efficiency_delta"])
                        efficiency_delta = max(
                            -eff_bound,
                            min(eff_bound, int(round(float(eff_bound) * scaled))),
                        )
                        if efficiency_delta != 0:
                            reason = "verified_historical_performance_and_efficiency"

        delta = int(reliability_state_delta) + int(efficiency_delta)
        effective_utility = int(context.base_utility) + int(delta)
        utility_provenance: dict[str, Any] = {
            "source": "verified_strategy_memory_immutable_snapshot",
            "policy_id": policy["policy_id"],
            "performance_key": _stable_text(record.get("performance_key")),
            "training_enabled": self._training_enabled,
            "scope_source_kind": context.scope_source_kind,
            "scope_source_id": context.scope_source_id,
            "scope_source_revision": context.scope_source_revision,
            "calibration_deficit": int(calibration_deficit),
            "reliability_utility_delta": int(reliability_state_delta),
            "efficiency_utility_delta": int(efficiency_delta),
            "candidate_success_p50_ms": round(float(candidate_success_p50_ms), 3),
            "peer_reference_p50_ms": round(float(peer_reference_p50_ms), 3),
        }
        if context.partition_keys:
            utility_provenance["partition_keys"] = list(context.partition_keys)
            utility_provenance["resolved_partition"] = dict(context.resolved_partition)
            utility_provenance["partition_complete"] = True
        corridor_spread = context.metadata.get("corridor_max_spread_px")
        if (
            set(context.partition_keys) == {"scene_id", "layout_id", "room_cell", "next_direction"}
            and type(corridor_spread) in (int, float) and 0 < corridor_spread < float("inf")
        ):
            utility_provenance["corridor"] = _project_corridor(
                self._snapshot["performance"], scope=target_scope,
                strategy_set_revision=context.strategy_set_revision, max_spread_px=float(corridor_spread),
            )
        projection = {
            "schema": STRATEGY_UTILITY_PROJECTION_SCHEMA,
            "contract": STRATEGY_UTILITY_PROJECTION_CONTRACT,
            "memory_scope_id": target_scope,
            "base_memory_scope_id": context.memory_scope_id,
            "effective_memory_scope_id": target_scope,
            "partition_complete": True,
            "strategy_id": context.strategy_id,
            "strategy_set_revision": context.strategy_set_revision,
            "strategy_approved": True,
            "base_utility": int(context.base_utility),
            "memory_utility_delta": int(delta),
            "reliability_utility_delta": int(reliability_state_delta),
            "efficiency_utility_delta": int(efficiency_delta),
            "calibration_deficit": int(calibration_deficit),
            "candidate_success_p50_ms": round(float(candidate_success_p50_ms), 3),
            "peer_reference_p50_ms": round(float(peer_reference_p50_ms), 3),
            "effective_utility": int(effective_utility),
            "snapshot_revision": self._snapshot_revision,
            "snapshot_hash": self._snapshot_hash,
            "evidence_count": int(episode_count),
            "reliability": float(reliability),
            "optimization_state": optimization_state,
            "projection_reason": reason,
            "utility_provenance": utility_provenance,
            "hard_priority_mutated": False,
            "deadline_mutated": False,
            "generation_or_freshness_mutated": False,
            "target_identity_mutated": False,
            "approval_state_mutated": False,
            "store_read_during_projection": False,
            "runner_write_enabled": False,
            "blueprint_mutation_enabled": False,
        }
        return StrategyUtilityProjectionResult(
            True,
            projection=projection,
            detail=f"strategy soft utility projected from snapshot revision {self._snapshot_revision}",
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "strategy_utility_projection_service_snapshot_v0_1",
            "contract": STRATEGY_UTILITY_PROJECTION_CONTRACT,
            "snapshot_revision": self._snapshot_revision,
            "snapshot_hash": self._snapshot_hash,
            "performance_record_count": len(self._snapshot.get("performance", [])),
            "training_enabled": self._training_enabled,
            "store_reference_held": False,
            "runner_write_enabled": False,
            "blueprint_mutation_enabled": False,
        }


PORTFOLIO_ARCHIVE_MAX_ELITES_LIMIT = 5


def wilson_lower_confidence_bound(
    success_sum: float,
    trials: int,
    *,
    z: float = 1.959964,
) -> float:
    """Compute conservative Wilson lower confidence bound in [0.0, 1.0]."""

    if trials <= 0:
        return 0.0
    p = max(0.0, min(1.0, float(success_sum) / float(trials)))
    n = float(trials)
    z2 = float(z) * float(z)
    denom = 1.0 + (z2 / n)
    center = p + (z2 / (2.0 * n))
    margin = float(z) * math.sqrt((p * (1.0 - p) + (z2 / (4.0 * n))) / n)
    return round(max(0.0, min(1.0, (center - margin) / denom)), 6)


def portfolio_weight_distance(
    left: Mapping[str, float] | None,
    right: Mapping[str, float] | None,
) -> float:
    """Euclidean distance between two bounded portfolio weight vectors."""

    a = dict(left or {})
    b = dict(right or {})
    keys = set(a) | set(b)
    if not keys:
        return 0.0
    sq = sum((float(a.get(k, 0.0)) - float(b.get(k, 0.0))) ** 2 for k in keys)
    return round(math.sqrt(sq), 6)


def portfolio_strategy_set_revision(
    family_id: str,
    reward_contract_version: str,
    feature_schema_version: str = "v1",
) -> str:
    fam = _stable_text(family_id)
    rew = _stable_text(reward_contract_version)
    feat = _stable_text(feature_schema_version) or "v1"
    if not fam or not rew:
        raise StrategyDecisionContractError("PORTFOLIO_FAMILY_AND_REWARD_CONTRACT_REQUIRED")
    return f"portfolio:{fam}::{rew}::{feat}"


def _portfolio_slot_ids(max_elites: int) -> tuple[str, ...]:
    k = max(1, min(PORTFOLIO_ARCHIVE_MAX_ELITES_LIMIT, int(max_elites)))
    return ("baseline", *[f"elite_{i}" for i in range(1, k + 1)], "challenger")


def _normalize_weight_vector(
    raw: Mapping[str, Any] | None,
    *,
    weight_bounds: tuple[float, float] = (-50.0, 50.0),
) -> dict[str, float]:
    lo, hi = float(weight_bounds[0]), float(weight_bounds[1])
    if lo > hi:
        raise StrategyDecisionContractError("PORTFOLIO_WEIGHT_BOUNDS_INVALID")
    out: dict[str, float] = {}
    for k, v in dict(raw or {}).items():
        key = _stable_text(k)
        if not key:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise StrategyDecisionContractError("PORTFOLIO_WEIGHT_VALUE_INVALID")
        out[key] = round(max(lo, min(hi, float(v))), 6)
    return out


def _portfolio_signature(weights: Mapping[str, float]) -> str:
    return hashlib.sha256(_canonical_payload({k: round(float(weights[k]), 4) for k in sorted(weights)}).encode("utf-8")).hexdigest()[:16]


def _extract_portfolio_rows(
    snapshot: Mapping[str, Any],
    *,
    memory_scope_id: str,
    set_revision: str,
    slot_ids: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    allowed = set(slot_ids)
    rows: dict[str, dict[str, Any]] = {}
    for raw in list(snapshot.get("performance", []) or []):
        if not isinstance(raw, Mapping):
            continue
        if _stable_text(raw.get("schema")) != STRATEGY_PERFORMANCE_SCHEMA:
            continue
        if _stable_text(raw.get("memory_scope_id")) != memory_scope_id:
            continue
        if _stable_text(raw.get("strategy_set_revision")) != set_revision:
            continue
        sid = _stable_text(raw.get("strategy_id"))
        if sid in allowed:
            rows[sid] = deepcopy(dict(raw))
    return rows


def select_portfolio_for_episode(
    snapshot: Mapping[str, Any],
    *,
    memory_scope_id: str,
    family_id: str,
    reward_contract_version: str,
    feature_schema_version: str = "v1",
    training_enabled: bool = False,
    max_elites: int = 5,
    baseline_weights: Mapping[str, float] | None = None,
    challenger_weights: Mapping[str, float] | None = None,
    min_paired_trials: int = 5,
    min_evidence_coverage: float = 0.75,
    min_reliability_floor: float = 0.80,
    weight_bounds: tuple[float, float] = (-50.0, 50.0),
) -> dict[str, Any]:
    """Select one whole-portfolio weight vector from fixed bounded archive slots.

    - ``training_enabled=False`` (default): zero exploration; deterministically selects
      the highest Wilson-LCB verified elite meeting coverage and reliability floors,
      or falls back to the non-evictable ``baseline``.
    - ``training_enabled=True``: pairs ``baseline`` calibration and ``challenger``
      trials cleanly within fixed bounded slots (``baseline``, ``elite_1..K``, ``challenger``).
    """

    scope = _stable_text(memory_scope_id)
    if not scope:
        raise StrategyDecisionContractError("PORTFOLIO_MEMORY_SCOPE_REQUIRED")
    set_rev = portfolio_strategy_set_revision(family_id, reward_contract_version, feature_schema_version)
    slot_ids = _portfolio_slot_ids(max_elites)
    elite_slots = [sid for sid in slot_ids if sid.startswith("elite_")]
    rows = _extract_portfolio_rows(snapshot, memory_scope_id=scope, set_revision=set_rev, slot_ids=slot_ids)
    base_vec = _normalize_weight_vector(baseline_weights, weight_bounds=weight_bounds)

    def _slot_summary(sid: str) -> dict[str, Any]:
        row = rows.get(sid, {})
        meta = dict(row.get("portfolio_archive", {}) or {})
        trials = int(row.get("reward_count", 0) or 0)
        reward_sum = float(row.get("reward_sum", 0.0) or 0.0)
        mean_fit = float(row.get("mean_reward", 0.0) or 0.0)
        rel = float(row.get("reliability", 0.0) or 0.0)
        lcb = wilson_lower_confidence_bound(reward_sum, trials)
        cov = float(meta.get("evidence_coverage_mean", 1.0 if trials == 0 else 0.0) or 0.0)
        vec = _normalize_weight_vector(
            meta.get("weight_vector", base_vec if sid == "baseline" else {}),
            weight_bounds=weight_bounds,
        )
        return {
            "slot_id": sid,
            "trials": trials,
            "mean_fitness": round(mean_fit, 6),
            "wilson_lcb": lcb,
            "reliability": round(rel, 6),
            "evidence_coverage_mean": round(cov, 6),
            "paired_scenarios": list(meta.get("paired_scenarios", []) or []),
            "weight_vector": vec,
            "portfolio_signature": str(meta.get("portfolio_signature") or _portfolio_signature(vec)),
            "populated": bool(row),
        }

    base_summary = _slot_summary("baseline")
    elite_summaries = [_slot_summary(sid) for sid in elite_slots if sid in rows]
    verified_elites = [
        item for item in elite_summaries
        if item["trials"] >= max(1, int(min_paired_trials))
        and item["reliability"] >= float(min_reliability_floor)
        and item["evidence_coverage_mean"] >= float(min_evidence_coverage)
        and (base_summary["trials"] == 0 or item["wilson_lcb"] >= base_summary["wilson_lcb"])
    ]
    verified_elites.sort(key=lambda item: (-item["wilson_lcb"], -item["mean_fitness"], item["slot_id"]))

    if not training_enabled:
        if verified_elites:
            chosen = verified_elites[0]
            return {
                "slot_id": chosen["slot_id"],
                "weight_vector": dict(chosen["weight_vector"]),
                "selection_reason": "training_disabled_top_verified_elite",
                "training_enabled": False,
                "strategy_set_revision": set_rev,
                "elites": verified_elites,
                "baseline": base_summary,
            }
        return {
            "slot_id": "baseline",
            "weight_vector": dict(base_vec),
            "selection_reason": "training_disabled_baseline_fallback",
            "training_enabled": False,
            "strategy_set_revision": set_rev,
            "elites": verified_elites,
            "baseline": base_summary,
        }

    # training_enabled == True: calibrate baseline first, then evaluate challenger
    if base_summary["trials"] < max(1, int(min_paired_trials)):
        return {
            "slot_id": "baseline",
            "weight_vector": dict(base_vec),
            "selection_reason": "training_baseline_calibration",
            "training_enabled": True,
            "strategy_set_revision": set_rev,
            "elites": verified_elites,
            "baseline": base_summary,
        }
    challenger_summary = _slot_summary("challenger")
    if challenger_weights is not None:
        chall_vec = _normalize_weight_vector(challenger_weights, weight_bounds=weight_bounds)
    elif challenger_summary["populated"]:
        chall_vec = dict(challenger_summary["weight_vector"])
    else:
        chall_vec = dict(verified_elites[0]["weight_vector"] if verified_elites else base_vec)
    return {
        "slot_id": "challenger",
        "weight_vector": chall_vec,
        "selection_reason": "training_challenger_evaluation",
        "training_enabled": True,
        "strategy_set_revision": set_rev,
        "elites": verified_elites,
        "baseline": base_summary,
    }


def evaluate_and_commit_portfolio_episode(
    store: Any,
    *,
    expected_revision: int,
    memory_scope_id: str,
    family_id: str,
    reward_contract_version: str,
    feature_schema_version: str = "v1",
    slot_id: str,
    weight_vector: Mapping[str, float],
    scenario_id: str,
    episode_id: str,
    episode_fitness_result: Mapping[str, Any],
    training_enabled: bool = False,
    commit_authorized: bool = True,
    max_elites: int = 5,
    min_paired_trials: int = 5,
    min_evidence_coverage: float = 0.75,
    min_reliability_floor: float = 0.80,
    min_lcb_gain: float = 0.02,
    similarity_l2_threshold: float = 0.15,
    weight_bounds: tuple[float, float] = (-50.0, 50.0),
    step_episodes: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    max_history_per_signature: int = 32,
) -> dict[str, Any]:
    """Commit one whole-portfolio episode and run automatic bounded Top-K promotion/eviction.

    - Fail-closed when ``training_enabled`` is False or ``commit_authorized`` is False.
    - Immediately aborts training round on any safety fault (``invalidated_by_safety``).
    - Never evicts ``baseline``.
    - Uses fixed bounded slot IDs (``baseline``, ``elite_1..K``, ``challenger``) and atomic
      single-write batch CAS with slot reset so StrategyMemory storage stays strictly O(K).
    """

    from automation_studio.strategy_memory import (
        PORTFOLIO_ARCHIVE_EPISODE_KIND,
        STRATEGY_EPISODE_SCHEMA,
    )

    if training_enabled is not True:
        return {
            "ok": True,
            "committed": False,
            "training_enabled": False,
            "promotion_action": "none",
            "reason": "TRAINING_DISABLED",
        }
    if commit_authorized is not True:
        return {
            "ok": False,
            "committed": False,
            "training_enabled": True,
            "promotion_action": "none",
            "reason": "STRATEGY_COMMIT_NOT_AUTHORIZED",
        }
    if not isinstance(episode_fitness_result, Mapping):
        return {
            "ok": False,
            "committed": False,
            "training_enabled": True,
            "promotion_action": "none",
            "reason": "EPISODE_FITNESS_RESULT_REQUIRED",
        }
    if episode_fitness_result.get("invalidated_by_safety") is True:
        return {
            "ok": False,
            "committed": False,
            "training_enabled": True,
            "training_round_aborted": True,
            "promotion_action": "aborted_by_safety",
            "reason": str(episode_fitness_result.get("reason") or "SAFETY_FAULT_ABORTED_TRAINING_ROUND"),
        }
    if episode_fitness_result.get("eligible") is not True:
        return {
            "ok": True,
            "committed": False,
            "training_enabled": True,
            "promotion_action": "none",
            "reason": str(episode_fitness_result.get("reason") or "EPISODE_NOT_ELIGIBLE"),
        }
    actual_rc = _stable_text(episode_fitness_result.get("reward_contract_version"))
    expected_rc = _stable_text(reward_contract_version)
    if not actual_rc or actual_rc != expected_rc:
        return {
            "ok": False,
            "committed": False,
            "training_enabled": True,
            "promotion_action": "none",
            "reason": "REWARD_CONTRACT_VERSION_MISMATCH",
        }
    scope = _stable_text(memory_scope_id)
    set_rev = portfolio_strategy_set_revision(family_id, reward_contract_version, feature_schema_version)
    slot_ids = _portfolio_slot_ids(max_elites)
    if slot_id not in slot_ids:
        return {
            "ok": False,
            "committed": False,
            "training_enabled": True,
            "promotion_action": "none",
            "reason": "PORTFOLIO_SLOT_ID_INVALID",
        }
    if slot_id not in {"baseline", "challenger"}:
        return {
            "ok": False,
            "committed": False,
            "training_enabled": True,
            "promotion_action": "none",
            "reason": "PORTFOLIO_DIRECT_ELITE_WRITE_FORBIDDEN",
        }
    raw_fit_in = episode_fitness_result.get("episode_fitness")
    raw_cov_in = episode_fitness_result.get("evidence_coverage_ratio")
    raw_env_in = episode_fitness_result.get("raw_fitness", 0.0)
    if (
        isinstance(raw_fit_in, bool) or not isinstance(raw_fit_in, (int, float)) or not math.isfinite(float(raw_fit_in))
        or isinstance(raw_cov_in, bool) or not isinstance(raw_cov_in, (int, float)) or not math.isfinite(float(raw_cov_in))
        or (raw_env_in is not None and (isinstance(raw_env_in, bool) or not isinstance(raw_env_in, (int, float)) or not math.isfinite(float(raw_env_in))))
    ):
        return {
            "ok": False,
            "committed": False,
            "training_enabled": True,
            "promotion_action": "none",
            "reason": "EPISODE_FITNESS_NOT_FINITE",
        }
    clean_weights = _normalize_weight_vector(weight_vector, weight_bounds=weight_bounds)
    sig = _portfolio_signature(clean_weights)
    fit = max(0.0, min(1.0, float(raw_fit_in)))
    cov = max(0.0, min(1.0, float(raw_cov_in)))
    raw_env_clean = float(raw_env_in) if raw_env_in is not None else 0.0
    ep_success = bool(fit >= 0.5)

    snapshot = store.immutable_snapshot()
    rows = _extract_portfolio_rows(snapshot, memory_scope_id=scope, set_revision=set_rev, slot_ids=slot_ids)
    reset_slots: list[tuple[str, str, str]] = []
    promote_slots: list[tuple[tuple[str, str, str], tuple[str, str, str], str]] = []
    # If baseline or challenger switches to a different portfolio signature, reset old slot cleanly
    if slot_id in {"baseline", "challenger"} and slot_id in rows:
        prev_sig = _stable_text(dict(rows[slot_id].get("portfolio_archive", {}) or {}).get("portfolio_signature"))
        if prev_sig and prev_sig != sig:
            reset_slots.append((scope, set_rev, slot_id))
            rows.pop(slot_id, None)

    portfolio_ep = {
        "schema": STRATEGY_EPISODE_SCHEMA,
        "episode_kind": PORTFOLIO_ARCHIVE_EPISODE_KIND,
        "episode_id": _stable_text(episode_id),
        "memory_scope_id": scope,
        "strategy_set_revision": set_rev,
        "strategy_id": slot_id,
        "verified": True,
        "success": ep_success,
        "outcome": "verified_success" if ep_success else "verified_failure",
        "reward": round(fit, 6),
        "raw_env_reward": raw_env_clean,
        "reward_contract_version": expected_rc,
        "portfolio_archive_entry": {
            "slot_role": "baseline" if slot_id == "baseline" else "challenger",
            "portfolio_signature": sig,
            "weight_vector": clean_weights,
            "reward_contract_version": expected_rc,
            "feature_schema_version": _stable_text(feature_schema_version) or "v1",
            "scenario_id": _stable_text(scenario_id),
            "evidence_coverage_ratio": round(cov, 6),
        },
        "completed_at_ns": int(episode_fitness_result.get("completed_at_ns", 0) or 0),
    }

    batch_episodes: list[dict[str, Any]] = [*list(step_episodes or []), portfolio_ep]
    promotion_action = "recorded"
    promoted_target_slot = ""

    # Check automatic Top-K promotion/eviction when challenger reaches paired trial gate
    if slot_id == "challenger":
        prev_c = rows.get("challenger", {})
        prev_c_meta = dict(prev_c.get("portfolio_archive", {}) or {})
        c_trials = int(prev_c.get("reward_count", 0) or 0) + 1
        c_sum = float(prev_c.get("reward_sum", 0.0) or 0.0) + fit
        c_succ = int(prev_c.get("verified_successes", 0) or 0) + (1 if ep_success else 0)
        c_rel = c_succ / float(c_trials)
        c_lcb = wilson_lower_confidence_bound(c_sum, c_trials)
        c_cov_n = int(prev_c_meta.get("evidence_coverage_count", 0) or 0) + 1
        c_cov_sum = float(prev_c_meta.get("evidence_coverage_sum", 0.0) or 0.0) + cov
        c_cov_mean = c_cov_sum / float(c_cov_n)
        c_scenarios = set(prev_c_meta.get("paired_scenarios", []) or [])
        sc_clean = _stable_text(scenario_id)
        if sc_clean:
            c_scenarios.add(sc_clean)

        base_row = rows.get("baseline", {})
        base_meta = dict(base_row.get("portfolio_archive", {}) or {})
        base_trials = int(base_row.get("reward_count", 0) or 0)
        base_lcb = wilson_lower_confidence_bound(float(base_row.get("reward_sum", 0.0) or 0.0), base_trials)
        base_scenarios = set(base_meta.get("paired_scenarios", []) or [])
        paired_ids = c_scenarios & base_scenarios
        paired_overlap = len(paired_ids)

        c_sc_rewards = deepcopy(dict(prev_c_meta.get("scenario_rewards", {}) or {}))
        if sc_clean:
            cur_sr = dict(c_sc_rewards.get(sc_clean, {}) or {})
            sr_n = int(cur_sr.get("count", 0) or 0) + 1
            sr_sum = float(cur_sr.get("sum", 0.0) or 0.0) + fit
            c_sc_rewards[sc_clean] = {"count": sr_n, "sum": sr_sum, "mean": sr_sum / float(sr_n)}
        base_sc_rewards = dict(base_meta.get("scenario_rewards", {}) or {})
        paired_c_sum = sum(float(dict(c_sc_rewards.get(sid, {}) or {}).get("sum", 0.0) or 0.0) for sid in paired_ids)
        paired_c_n = sum(int(dict(c_sc_rewards.get(sid, {}) or {}).get("count", 0) or 0) for sid in paired_ids)
        paired_base_sum = sum(float(dict(base_sc_rewards.get(sid, {}) or {}).get("sum", 0.0) or 0.0) for sid in paired_ids)
        paired_base_n = sum(int(dict(base_sc_rewards.get(sid, {}) or {}).get("count", 0) or 0) for sid in paired_ids)
        paired_lcb_beats_baseline = (
            paired_c_n >= int(min_paired_trials)
            and paired_base_n >= int(min_paired_trials)
            and wilson_lower_confidence_bound(paired_c_sum, paired_c_n)
            >= (wilson_lower_confidence_bound(paired_base_sum, paired_base_n) + float(min_lcb_gain))
        )

        meets_gate = (
            base_trials >= int(min_paired_trials)
            and c_trials >= int(min_paired_trials)
            and paired_overlap >= int(min_paired_trials)
            and c_cov_mean >= float(min_evidence_coverage)
            and c_rel >= float(min_reliability_floor)
            and c_lcb >= (base_lcb + float(min_lcb_gain))
            and paired_lcb_beats_baseline
        )
        if meets_gate:
            elite_slots = [sid for sid in slot_ids if sid.startswith("elite_")]
            existing_elites: list[dict[str, Any]] = []
            for esid in elite_slots:
                erow = rows.get(esid)
                if not erow:
                    continue
                emeta = dict(erow.get("portfolio_archive", {}) or {})
                etrials = int(erow.get("reward_count", 0) or 0)
                esum = float(erow.get("reward_sum", 0.0) or 0.0)
                existing_elites.append({
                    "slot_id": esid,
                    "wilson_lcb": wilson_lower_confidence_bound(esum, etrials),
                    "mean_fitness": float(erow.get("mean_reward", 0.0) or 0.0),
                    "weight_vector": dict(emeta.get("weight_vector", {}) or {}),
                })
            similar = [
                item for item in existing_elites
                if portfolio_weight_distance(clean_weights, item["weight_vector"]) <= float(similarity_l2_threshold)
            ]
            target_slot = ""
            if similar:
                similar.sort(key=lambda item: (item["wilson_lcb"], item["slot_id"]))
                if c_lcb >= similar[0]["wilson_lcb"] + float(min_lcb_gain):
                    target_slot = similar[0]["slot_id"]
                    promotion_action = "refreshed_similar_elite"
                else:
                    promotion_action = "retained_similar_elite"
            elif len(existing_elites) < len(elite_slots):
                used = {item["slot_id"] for item in existing_elites}
                target_slot = next(esid for esid in elite_slots if esid not in used)
                promotion_action = "promoted_new_elite"
            else:
                existing_elites.sort(key=lambda item: (item["wilson_lcb"], item["mean_fitness"], item["slot_id"]))
                weakest = existing_elites[0]
                if c_lcb >= weakest["wilson_lcb"] + float(min_lcb_gain):
                    target_slot = weakest["slot_id"]
                    promotion_action = "evicted_weakest_elite"
                else:
                    promotion_action = "challenger_below_weakest_elite"

            if target_slot:
                promoted_target_slot = target_slot
                promote_slots.append(((scope, set_rev, "challenger"), (scope, set_rev, target_slot), "elite"))

    commit_receipt = store.compare_and_swap_commit_batch(
        batch_episodes,
        expected_revision=expected_revision,
        max_history_per_signature=max_history_per_signature,
        reset_slots=reset_slots,
        promote_slots=promote_slots,
    )
    return {
        "ok": bool(commit_receipt.get("ok", False)),
        "committed": bool(commit_receipt.get("committed", False)),
        "training_enabled": True,
        "slot_id": slot_id,
        "promotion_action": promotion_action,
        "promoted_target_slot": promoted_target_slot,
        "strategy_set_revision": set_rev,
        "commit_receipt": commit_receipt,
        "reason": str(commit_receipt.get("error_code") or promotion_action),
    }


__all__ = [
    "STRATEGY_DECISION_CONTEXT_SCHEMA",
    "STRATEGY_UTILITY_PROJECTION_POLICY_SCHEMA",
    "STRATEGY_UTILITY_PROJECTION_SCHEMA",
    "STRATEGY_UTILITY_PROJECTION_CONTRACT",
    "PORTFOLIO_ARCHIVE_MAX_ELITES_LIMIT",
    "StrategyDecisionContractError",
    "StrategyDecisionContext",
    "StrategyUtilityProjectionResult",
    "StrategyUtilityProjectionService",
    "derive_partitioned_memory_scope_id",
    "normalize_strategy_decision_context",
    "normalize_strategy_utility_projection_policy",
    "project_contextual_bandit",
    "wilson_lower_confidence_bound",
    "portfolio_weight_distance",
    "portfolio_strategy_set_revision",
    "select_portfolio_for_episode",
    "evaluate_and_commit_portfolio_episode",
]
