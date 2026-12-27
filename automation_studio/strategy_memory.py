from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import math
import threading
import time
from typing import Any, Callable, Mapping

from automation_studio.deterministic_desktop_operator import (
    ENVIRONMENT_GOAL_REQUEST_SCHEMA,
    RESOLVED_TARGET_BINDING_SCHEMA,
    TARGET_CONSUMPTION_RECEIPT_SCHEMA,
    TARGET_HEALTH_SNAPSHOT_SCHEMA,
    TARGET_READY_RECEIPT_SCHEMA,
    TARGET_UNAVAILABLE_SIGNAL_SCHEMA,
    normalize_desktop_operator_profile,
    normalize_environment_goal_request,
)

ENVIRONMENT_CONTEXT_SIGNATURE_SCHEMA = "environment_context_signature_v0_1"
GOAL_SIGNATURE_SCHEMA = "goal_signature_v0_1"
STRATEGY_OPTIMIZATION_POLICY_SCHEMA = "strategy_optimization_policy_v0_1"
STRATEGY_MEMORY_SNAPSHOT_SCHEMA = "strategy_memory_snapshot_v0_1"
STRATEGY_SELECTION_RECEIPT_SCHEMA = "strategy_selection_receipt_v0_1"
STRATEGY_EPISODE_SCHEMA = "strategy_episode_v0_1"
STRATEGY_EPISODE_RECEIPT_SCHEMA = "strategy_episode_receipt_v0_1"
STRATEGY_PERFORMANCE_SCHEMA = "strategy_performance_v0_1"
STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA = "strategy_memory_commit_receipt_v0_1"
STRATEGY_MEMORY_CONFIRMATION_SCHEMA = "strategy_memory_confirmation_v0_1"
BANDIT_EPISODE_KIND = "bandit_parameter_trial"
PORTFOLIO_ARCHIVE_EPISODE_KIND = "portfolio_archive_evaluation"


def _wilson_lower_bound(success_sum: float, trials: int, *, z: float = 1.959964) -> float:
    if trials <= 0:
        return 0.0
    p = max(0.0, min(1.0, float(success_sum) / float(trials)))
    n = float(trials)
    z2 = float(z) * float(z)
    denom = 1.0 + (z2 / n)
    center = p + (z2 / (2.0 * n))
    margin = float(z) * math.sqrt((p * (1.0 - p) + (z2 / (4.0 * n))) / n)
    return round(max(0.0, min(1.0, (center - margin) / denom)), 6)
VERIFIED_STRATEGY_MEMORY_SCHEMA = "verified_strategy_memory_snapshot_v0_1"
VERIFIED_STRATEGY_MEMORY_CONTRACT = (
    "immutable_snapshot_reliability_first_approved_strategy_selection_verified_episode_"
    "terminal_cas_commit_no_blueprint_mutation_no_runner_write_v0_1"
)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def compute_verifiable_proxy_reward(receipt, result, *, baseline_duration_ms=None, run_timeout_ms=None):
    """Score verified completion, speed and navigation from canonical terminal evidence."""
    from automation_studio.run_health_summary import summarize_canonical_run

    metrics = summarize_canonical_run(receipt, result)["metrics"]
    if (metrics["terminal_input_release_confirmed"] is not True or metrics["cleanup_complete"] is not True
            or metrics["run_state"] not in {"completed", "failed", "timeout"}):
        return None
    ok = receipt.get("ok") if isinstance(receipt, Mapping) else receipt.ok
    success = ok is True and metrics["run_state"] == "completed"
    elapsed = metrics["elapsed_ms"]
    reference = next((value for value in (baseline_duration_ms, run_timeout_ms) if value and value > 0), None)
    speed = reference / (reference + elapsed) if success and reference and elapsed is not None else 0.0
    target_lost = metrics["move_branches"].get("target_lost", 0)
    stuck = metrics["move_stuck"]
    minimap = metrics["navigation"].get("minimap_route", {})
    failure_rate = minimap.get("failures", 0) / max(1, minimap.get("total", 0))
    completion = 0.72 if success else 0.10
    stability_penalty = min(0.15, 0.03 * target_lost + 0.05 * stuck) + 0.10 * failure_rate
    reward = round(min(1.0, max(0.0, completion + 0.28 * speed - stability_penalty)), 6)
    return {"reward": reward, "reward_breakdown": {
        "completed": success, "completion": completion, "efficiency": 0.28 * speed,
        "navigation_penalty": stability_penalty, "elapsed_ms": elapsed,
        "speed_reference_ms": reference, "target_lost": target_lost, "stuck": stuck,
        "minimap_failure_rate": failure_rate,
    }}


def _canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _sha256(prefix: str, value: Any, *, length: int = 24) -> str:
    digest = hashlib.sha256(_canonical_payload(value).encode("utf-8")).hexdigest()
    return f"{prefix}.{digest[:length]}"


def _sha256_full(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_payload(value).encode("utf-8")).hexdigest()


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = _stable_text(item)
        if text and text not in result:
            result.append(text)
    return result


class StrategyMemoryContractError(ValueError):
    pass


def _strict_revision(value: Any, *, field: str) -> int:
    """Parse a non-negative strategy-memory revision without coercing zero away."""
    if value is None or isinstance(value, bool):
        raise StrategyMemoryContractError(f"{field}_INVALID")
    if isinstance(value, int):
        revision = value
    elif isinstance(value, str):
        text = value.strip()
        if not text or not text.isdigit():
            raise StrategyMemoryContractError(f"{field}_INVALID")
        revision = int(text)
    else:
        raise StrategyMemoryContractError(f"{field}_INVALID")
    if revision < 0:
        raise StrategyMemoryContractError(f"{field}_INVALID")
    return revision


def normalize_strategy_optimization_policy(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StrategyMemoryContractError("STRATEGY_OPTIMIZATION_POLICY_REQUIRED")
    schema = _stable_text(value.get("schema", STRATEGY_OPTIMIZATION_POLICY_SCHEMA))
    if schema != STRATEGY_OPTIMIZATION_POLICY_SCHEMA:
        raise StrategyMemoryContractError(
            f"STRATEGY_OPTIMIZATION_POLICY_SCHEMA_UNSUPPORTED: {schema or '<empty>'}"
        )
    min_verified_episodes = int(value.get("min_verified_episodes", 1) or 0)
    minimum_stable_window_ms = int(value.get("minimum_stable_window_ms", 100) or 0)
    max_history_per_signature = int(value.get("max_history_per_signature", 64) or 0)
    recent_window_size = int(value.get("recent_window_size", 4) or 0)
    promotion_min_recent_successes = int(
        value.get("promotion_min_recent_successes", 2) or 0
    )
    promotion_recent_reliability_floor = float(
        value.get("promotion_recent_reliability_floor", 0.75) or 0.0
    )
    demotion_consecutive_failures = int(
        value.get("demotion_consecutive_failures", 2) or 0
    )
    rehabilitation_consecutive_successes = int(
        value.get("rehabilitation_consecutive_successes", 2) or 0
    )
    if min_verified_episodes < 0 or min_verified_episodes > 1000:
        raise StrategyMemoryContractError("STRATEGY_MIN_VERIFIED_EPISODES_INVALID")
    if minimum_stable_window_ms < 0 or minimum_stable_window_ms > 3_600_000:
        raise StrategyMemoryContractError("STRATEGY_MINIMUM_STABLE_WINDOW_INVALID")
    if max_history_per_signature < 1 or max_history_per_signature > 100_000:
        raise StrategyMemoryContractError("STRATEGY_MAX_HISTORY_INVALID")
    if recent_window_size < 1 or recent_window_size > 256:
        raise StrategyMemoryContractError("STRATEGY_RECENT_WINDOW_INVALID")
    if (
        promotion_min_recent_successes < 1
        or promotion_min_recent_successes > recent_window_size
    ):
        raise StrategyMemoryContractError("STRATEGY_PROMOTION_SUCCESS_THRESHOLD_INVALID")
    if not 0.0 <= promotion_recent_reliability_floor <= 1.0:
        raise StrategyMemoryContractError("STRATEGY_PROMOTION_RELIABILITY_FLOOR_INVALID")
    if (
        demotion_consecutive_failures < 1
        or demotion_consecutive_failures > recent_window_size
    ):
        raise StrategyMemoryContractError("STRATEGY_DEMOTION_FAILURE_THRESHOLD_INVALID")
    if (
        rehabilitation_consecutive_successes < 1
        or rehabilitation_consecutive_successes > recent_window_size
    ):
        raise StrategyMemoryContractError("STRATEGY_REHABILITATION_SUCCESS_THRESHOLD_INVALID")
    return {
        "schema": STRATEGY_OPTIMIZATION_POLICY_SCHEMA,
        "policy_id": _stable_text(value.get("policy_id", "strategy.memory.default")),
        "min_verified_episodes": min_verified_episodes,
        "minimum_stable_window_ms": minimum_stable_window_ms,
        "max_history_per_signature": max_history_per_signature,
        "reliability_first": bool(value.get("reliability_first", True)),
        "reject_user_correction": bool(value.get("reject_user_correction", True)),
        "require_downstream_consumption": bool(
            value.get("require_downstream_consumption", True)
        ),
        "require_binding_verified": bool(value.get("require_binding_verified", True)),
        "cas_commit_required": bool(value.get("cas_commit_required", True)),
        "bounded_promotion_demotion": bool(
            value.get("bounded_promotion_demotion", False)
        ),
        "recent_window_size": recent_window_size,
        "promotion_min_recent_successes": promotion_min_recent_successes,
        "promotion_recent_reliability_floor": promotion_recent_reliability_floor,
        "demotion_consecutive_failures": demotion_consecutive_failures,
        "rehabilitation_consecutive_successes": rehabilitation_consecutive_successes,
        "metadata": deepcopy(value.get("metadata", {}))
        if isinstance(value.get("metadata", {}), dict)
        else {},
    }


def build_goal_signature(request_value: Any) -> dict[str, Any]:
    request = normalize_environment_goal_request(request_value)
    target = dict(request.get("target", {}) or {})
    payload = {
        "goal_id": request.get("goal_id", ""),
        "target_kind": target.get("kind", ""),
        "binding_key": target.get("binding_key", ""),
        "resource_key": target.get("resource_key", ""),
        "application_id": target.get("application_id", ""),
        "process_name": target.get("process_name", ""),
        "title_contains": target.get("title_contains", ""),
        "expected_identity": target.get("expected_identity", ""),
        "side_effect_policy": request.get("side_effect_policy", ""),
    }
    return {
        "schema": GOAL_SIGNATURE_SCHEMA,
        "goal_signature_id": _sha256("goal.signature", payload),
        **payload,
    }


def build_environment_context_signature(request_value: Any) -> dict[str, Any]:
    request = normalize_environment_goal_request(request_value)
    constraints = dict(request.get("constraints", {}) or {})
    metadata = dict(request.get("metadata", {}) or {})
    payload = {
        "environment_identity": _stable_text(
            constraints.get("environment_identity", metadata.get("environment_identity", ""))
        )
        or "environment.unspecified",
        "operator_presence_required": bool(
            constraints.get("operator_presence_required", False)
        ),
        "target_kind": str(request.get("target", {}).get("kind", "") or ""),
        "side_effect_policy": request.get("side_effect_policy", ""),
    }
    return {
        "schema": ENVIRONMENT_CONTEXT_SIGNATURE_SCHEMA,
        "environment_context_signature_id": _sha256(
            "environment.context.signature", payload
        ),
        **payload,
    }


def _performance_key(
    goal_signature_id: str,
    environment_context_signature_id: str,
    strategy_id: str,
) -> str:
    return "|".join(
        [
            _stable_text(goal_signature_id),
            _stable_text(environment_context_signature_id),
            _stable_text(strategy_id),
        ]
    )


def _median_duration_ms(durations: list[int]) -> float:
    if not durations:
        return 0.0
    ordered = sorted(int(x) for x in durations)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _p95_duration_ms(durations: list[int]) -> float:
    if not durations:
        return 0.0
    ordered = sorted(int(x) for x in durations)
    p95_index = min(len(ordered) - 1, max(0, int(round(0.95 * len(ordered) - 1))))
    return float(ordered[p95_index])


def resolve_successful_durations_ms(
    perf_record: Mapping[str, Any] | None,
    episodes: list[dict[str, Any]] | None = None,
) -> list[int]:
    """Return verified-success-only durations without mutating persisted disk state.

    Backward compatible with pre-A-3 durable records that lack `successful_durations_ms`:
    - If `successful_durations_ms` is present, return it directly.
    - Else if `verified_failures == 0` and `verified_successes > 0`, all `verified_durations_ms`
      are provably verified successes.
    - Else recover strictly `verified=True and success=True` entries from matching retained
      episodes; never fall back to failure-contaminated `verified_durations_ms`.
    """
    if not isinstance(perf_record, Mapping) or not perf_record:
        return []
    raw_success = perf_record.get("successful_durations_ms")
    if isinstance(raw_success, list):
        return [max(0, int(item or 0)) for item in raw_success][-256:]
    verified_failures = int(perf_record.get("verified_failures", 0) or 0)
    verified_successes = int(perf_record.get("verified_successes", 0) or 0)
    if verified_failures == 0 and verified_successes > 0:
        raw_all = perf_record.get("verified_durations_ms", [])
        if isinstance(raw_all, list):
            return [max(0, int(item or 0)) for item in raw_all][-256:]
    if episodes is not None:
        target_key = _stable_text(perf_record.get("performance_key"))
        recovered: list[int] = []
        for ep in episodes:
            if not isinstance(ep, Mapping):
                continue
            if ep.get("verified") is not True or ep.get("success") is not True:
                continue
            try:
                ep_key = _episode_performance_key(dict(ep))
            except StrategyMemoryContractError:
                continue
            if target_key and ep_key != target_key:
                continue
            recovered.append(max(0, int(ep.get("duration_ms", 0) or 0)))
        return recovered[-256:]
    return []


def _episode_performance_key(episode: dict[str, Any]) -> str:
    """Return one stable memory bucket without mixing generic Behavior and P6 goals."""
    memory_scope_id = _stable_text(episode.get("memory_scope_id"))
    strategy_set_revision = _stable_text(episode.get("strategy_set_revision"))
    strategy_id = _stable_text(episode.get("strategy_id"))
    if memory_scope_id or strategy_set_revision:
        if not memory_scope_id or not strategy_set_revision or not strategy_id:
            raise StrategyMemoryContractError("GENERIC_STRATEGY_EPISODE_SCOPE_INCOMPLETE")
        return "|".join(["generic", memory_scope_id, strategy_set_revision, strategy_id])
    return _performance_key(
        str(episode.get("goal_signature_id", "")),
        str(episode.get("environment_context_signature_id", "")),
        strategy_id,
    )


@dataclass(frozen=True)
class StrategySelectionResult:
    ok: bool
    optimized_goal_request: dict[str, Any] = field(default_factory=dict)
    selection_receipt: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "optimized_goal_request": deepcopy(self.optimized_goal_request),
            "selection_receipt": deepcopy(self.selection_receipt),
            "error_code": self.error_code,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class StrategyEpisodeCommitResult:
    ok: bool
    episode_receipt: dict[str, Any] = field(default_factory=dict)
    commit_receipt: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "episode_receipt": deepcopy(self.episode_receipt),
            "commit_receipt": deepcopy(self.commit_receipt),
            "error_code": self.error_code,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class StrategyMemoryConfirmationResult:
    ok: bool
    episode_id: str = ""
    commit_id: str = ""
    committed_revision: int = 0
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": STRATEGY_MEMORY_CONFIRMATION_SCHEMA,
            "ok": self.ok,
            "episode_id": self.episode_id,
            "commit_id": self.commit_id,
            "committed_revision": self.committed_revision,
            "error_code": self.error_code,
            "detail": self.detail,
            "runner_write_enabled": False,
            "blueprint_mutation_enabled": False,
        }


class VerifiedStrategyMemoryStore:
    """Host-owned verified strategy history with immutable snapshots and CAS commits.

    The store never receives a RuntimePlan, never executes a Blueprint node and never
    mutates a Saved Blueprint.  A run reads one immutable snapshot.  Only a verified
    terminal episode may request a compare-and-swap commit against that snapshot's
    revision.
    """

    def __init__(
        self,
        *,
        clock_ns: Callable[[], int] | None = None,
        seed_episodes: list[dict[str, Any]] | None = None,
        durable_repository: Any | None = None,
    ) -> None:
        self._clock_ns = clock_ns or time.monotonic_ns
        self._lock = threading.RLock()
        self._revision = 0
        self._episodes: list[dict[str, Any]] = []
        self._performance: dict[str, dict[str, Any]] = {}
        self._commit_receipts: list[dict[str, Any]] = []
        self._durable_repository = durable_repository
        self._durable_repository_blocked = False
        self._durable_repository_status: dict[str, Any] = {
            "enabled": durable_repository is not None,
            "load_ok": True,
            "found": False,
            "blocked": False,
            "revision": 0,
            "error_code": "",
            "detail": "",
            "candidate_hot_path_disk_reads": False,
            "startup_restore": durable_repository is not None,
            "terminal_commit_only": durable_repository is not None,
        }
        if durable_repository is not None and seed_episodes:
            raise StrategyMemoryContractError(
                "STRATEGY_DURABLE_REPOSITORY_AND_SEED_EPISODES_MUTUALLY_EXCLUSIVE"
            )
        if durable_repository is not None:
            self._restore_from_durable_repository()
        else:
            for raw in list(seed_episodes or []):
                episode = deepcopy(raw)
                if episode.get("schema") != STRATEGY_EPISODE_SCHEMA:
                    raise StrategyMemoryContractError("STRATEGY_SEED_EPISODE_INVALID")
                self._apply_episode(episode)
                self._revision += 1


    def _restore_from_durable_repository(self) -> None:
        result = self._durable_repository.load()
        location_diagnostics = getattr(self._durable_repository, "location_diagnostics", None)
        location = location_diagnostics() if callable(location_diagnostics) else {}
        self._durable_repository_status = {
            "enabled": True,
            "load_ok": bool(result.ok),
            "found": bool(result.found),
            "blocked": bool(result.blocked),
            "revision": int(result.state.get("revision", 0) or 0)
            if result.ok and result.found
            else 0,
            "error_code": str(result.error_code or ""),
            "detail": str(result.detail or ""),
            "path": str(result.path or ""),
            "location": deepcopy(location) if isinstance(location, dict) else {},
            "candidate_hot_path_disk_reads": False,
            "startup_restore": True,
            "terminal_commit_only": True,
        }
        if not result.ok:
            self._durable_repository_blocked = True
            return
        if not result.found:
            return
        try:
            state = dict(result.state or {})
            revision = _strict_revision(
                state.get("revision"), field="STRATEGY_DURABLE_REPOSITORY_REVISION"
            )
            episodes = list(state.get("episodes", []))
            performance_items = list(state.get("performance", []))
            receipts = list(state.get("commit_receipts", []))
            if not all(
                isinstance(item, dict) and item.get("schema") == STRATEGY_EPISODE_SCHEMA
                for item in episodes
            ):
                raise StrategyMemoryContractError(
                    "STRATEGY_DURABLE_REPOSITORY_EPISODE_INVALID"
                )
            if not all(
                isinstance(item, dict) and item.get("schema") == STRATEGY_PERFORMANCE_SCHEMA
                for item in performance_items
            ):
                raise StrategyMemoryContractError(
                    "STRATEGY_DURABLE_REPOSITORY_PERFORMANCE_INVALID"
                )
            if not all(isinstance(item, dict) for item in receipts):
                raise StrategyMemoryContractError(
                    "STRATEGY_DURABLE_REPOSITORY_RECEIPT_INVALID"
                )
            performance: dict[str, dict[str, Any]] = {}
            for item in performance_items:
                key = _stable_text(item.get("performance_key"))
                if not key or key in performance:
                    raise StrategyMemoryContractError(
                        "STRATEGY_DURABLE_REPOSITORY_PERFORMANCE_KEY_INVALID"
                    )
                performance[key] = deepcopy(item)
            self._revision = revision
            self._episodes = [deepcopy(item) for item in episodes]
            self._performance = performance
            self._commit_receipts = [deepcopy(item) for item in receipts]
        except Exception as exc:
            self._revision = 0
            self._episodes = []
            self._performance = {}
            self._commit_receipts = []
            self._durable_repository_blocked = True
            self._durable_repository_status.update(
                {
                    "load_ok": False,
                    "blocked": True,
                    "revision": 0,
                    "error_code": str(exc).split(":", 1)[0],
                    "detail": str(exc),
                }
            )

    def _durable_state(self) -> dict[str, Any]:
        from automation_studio.strategy_memory_repository import (
            _build_durable_strategy_state,
        )

        # Called under the store lock. The repository detaches rows at its CAS boundary.
        return _build_durable_strategy_state(
            revision=self._revision,
            episodes=self._episodes,
            performance=[self._performance[key] for key in sorted(self._performance)],
            commit_receipts=self._commit_receipts,
            copy_rows=False,
        )

    def durable_repository_status(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._durable_repository_status)

    @property
    def runner_write_enabled(self) -> bool:
        return False

    @property
    def blueprint_mutation_enabled(self) -> bool:
        return False

    def _apply_episode(
        self,
        episode: dict[str, Any],
        *,
        optimization_policy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._episodes.append(deepcopy(episode))
        key = _episode_performance_key(episode)
        existing = dict(self._performance.get(key, {}))
        verified_successes = int(existing.get("verified_successes", 0) or 0)
        verified_failures = int(existing.get("verified_failures", 0) or 0)
        downstream_admission_successes = int(
            existing.get("downstream_admission_successes", 0) or 0
        )
        target_consumption_successes = int(
            existing.get("target_consumption_successes", 0) or 0
        )
        immediate_loss_failures = int(existing.get("immediate_loss_failures", 0) or 0)
        user_corrections = int(existing.get("user_corrections", 0) or 0)
        dispatch_issued_count = int(existing.get("dispatch_issued_count", 0) or 0)
        dispatch_successes = int(existing.get("dispatch_successes", 0) or 0)
        dispatch_verified_failures = int(existing.get("dispatch_verified_failures", 0) or 0)
        durations = list(existing.get("verified_durations_ms", []))
        successful_durations = resolve_successful_durations_ms(
            existing, episodes=self._episodes[:-1]
        )
        recent_outcomes = [
            bool(item) for item in list(existing.get("recent_verified_outcomes", []))
        ]
        verified = bool(episode.get("verified", False))
        success = bool(episode.get("success", False))
        if verified and success:
            verified_successes += 1
        elif verified:
            verified_failures += 1
        if episode.get("downstream_admitted") is True:
            downstream_admission_successes += 1
        if episode.get("binding_consumed") is True:
            target_consumption_successes += 1
        if episode.get("immediate_target_loss") is True:
            immediate_loss_failures += 1
        if episode.get("user_correction_detected") is True:
            user_corrections += 1
        if episode.get("dispatch_issued") is True:
            dispatch_issued_count += 1
            if verified and success:
                dispatch_successes += 1
            elif verified:
                dispatch_verified_failures += 1
        if verified:
            dur_ms = max(0, int(episode.get("duration_ms", 0) or 0))
            durations.append(dur_ms)
            if success:
                successful_durations.append(dur_ms)
            recent_outcomes.append(success)
        durations = durations[-256:]
        successful_durations = successful_durations[-256:]

        policy: dict[str, Any] | None = None
        if optimization_policy is not None:
            policy = normalize_strategy_optimization_policy(optimization_policy)
        recent_window_size = int((policy or {}).get("recent_window_size", 4) or 4)
        recent_outcomes = recent_outcomes[-recent_window_size:]
        recent_successes = sum(1 for item in recent_outcomes if item)
        recent_failures = len(recent_outcomes) - recent_successes
        recent_reliability = (
            recent_successes / len(recent_outcomes) if recent_outcomes else 0.0
        )

        current_success_streak = 0
        for item in reversed(recent_outcomes):
            if not item:
                break
            current_success_streak += 1
        current_failure_streak = 0
        for item in reversed(recent_outcomes):
            if item:
                break
            current_failure_streak += 1

        previous_state = _stable_text(existing.get("optimization_state", "neutral")) or "neutral"
        if previous_state not in {"neutral", "promoted", "demoted"}:
            previous_state = "neutral"
        optimization_state = previous_state
        transition = "held"
        if policy and policy["bounded_promotion_demotion"] and verified:
            if previous_state == "promoted":
                if current_failure_streak >= int(policy["demotion_consecutive_failures"]):
                    optimization_state = "demoted"
                    transition = "demoted_after_verified_degradation"
                else:
                    transition = "promotion_held"
            elif previous_state == "demoted":
                if (
                    current_success_streak
                    >= int(policy["rehabilitation_consecutive_successes"])
                    and recent_reliability
                    >= float(policy["promotion_recent_reliability_floor"])
                ):
                    optimization_state = "neutral"
                    transition = "rehabilitated_to_neutral"
                else:
                    transition = "demotion_held"
            else:
                if current_failure_streak >= int(policy["demotion_consecutive_failures"]):
                    optimization_state = "demoted"
                    transition = "demoted_after_verified_degradation"
                elif (
                    recent_successes >= int(policy["promotion_min_recent_successes"])
                    and recent_reliability
                    >= float(policy["promotion_recent_reliability_floor"])
                ):
                    optimization_state = "promoted"
                    transition = "promoted_after_verified_evidence"
                else:
                    transition = "neutral_held"

        total_verified = verified_successes + verified_failures
        reliability = verified_successes / total_verified if total_verified else 0.0
        avg_duration = sum(durations) / len(durations) if durations else 0.0
        p95_duration = _p95_duration_ms(durations)
        success_avg_duration = (
            sum(successful_durations) / len(successful_durations)
            if successful_durations
            else 0.0
        )
        success_p50_duration = _median_duration_ms(successful_durations)
        success_p95_duration = _p95_duration_ms(successful_durations)
        search = None
        if verified and episode.get("checkpoint_commit") is True and ":g3:" in episode.get("strategy_set_revision", ""):
            search = (episode.get("utility_provenance") or {}).get("bounded_parameter_search")
        if search and episode["strategy_id"] != search["baseline_strategy_id"]:
            minimum = search["min_trials"]
            baseline_p50 = search["baseline_success_p50_ms"]
            baseline_reliability = search["baseline_reliability"]
            gain = search["minimum_relative_gain"]
            if previous_state == "demoted":
                optimization_state, transition = "demoted", "parameter_search_demotion_held"
            elif current_failure_streak >= 2 or (
                total_verified >= minimum and (
                    reliability < baseline_reliability
                    or (baseline_p50 > 0 and success_p50_duration > baseline_p50 * (1 + gain))
                )
            ):
                optimization_state, transition = "demoted", "parameter_search_demoted"
            elif (
                verified_successes >= minimum and success_p50_duration > 0
                and reliability >= max(baseline_reliability, search["reliability_floor"])
                and (not baseline_p50 or success_p50_duration <= baseline_p50 * (1 - gain))
            ):
                optimization_state, transition = "promoted", "parameter_search_promoted"
            else:
                optimization_state, transition = "neutral", "parameter_search_no_proven_gain"
        rewards = {field: existing[field] for field in (
            "reward_count", "reward_sum", "mean_reward", "reward_beta_alpha", "reward_beta_beta",
            "reward_reference_duration_ms", "wilson_lcb",
        ) if field in existing}
        if verified and "reward" in episode:
            reward = episode["reward"]
            count = rewards.get("reward_count", 0) + 1
            total = rewards.get("reward_sum", 0.0) + reward
            rewards.update(reward_count=count, reward_sum=total, mean_reward=total / count,
                           reward_beta_alpha=1.0 + total, reward_beta_beta=1.0 + count - total,
                           wilson_lcb=_wilson_lower_bound(total, count))
            if episode.get("episode_kind") == BANDIT_EPISODE_KIND:
                baseline = self._performance.get(_episode_performance_key({**episode, "strategy_id": "baseline"}), {})
                has_baseline = episode["strategy_id"] != "baseline" and baseline.get("reward_count", 0) >= 3
                degraded = has_baseline and count >= 3 and rewards["mean_reward"] < baseline["mean_reward"] - 0.10
                if previous_state == "demoted" or current_failure_streak >= 2 or degraded:
                    optimization_state = "demoted"
                    transition = "bandit_demotion_held" if previous_state == "demoted" else "bandit_demoted"
                if episode["strategy_id"] == "baseline" and success and dur_ms > 0:
                    rewards.setdefault("reward_reference_duration_ms", dur_ms)
        portfolio_meta: dict[str, Any] = {}
        existing_portfolio = existing.get("portfolio_archive")
        incoming_portfolio = episode.get("portfolio_archive_entry")
        if isinstance(existing_portfolio, dict) or isinstance(incoming_portfolio, dict):
            merged_p = deepcopy(existing_portfolio) if isinstance(existing_portfolio, dict) else {}
            if isinstance(incoming_portfolio, dict):
                if "weight_vector" in incoming_portfolio and isinstance(incoming_portfolio["weight_vector"], dict):
                    merged_p["weight_vector"] = {
                        str(k): round(float(v), 6)
                        for k, v in incoming_portfolio["weight_vector"].items()
                        if not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(float(v))
                    }
                for text_key in ("portfolio_signature", "reward_contract_version", "feature_schema_version", "slot_role"):
                    if incoming_portfolio.get(text_key):
                        merged_p[text_key] = str(incoming_portfolio[text_key])
                scenarios = list(merged_p.get("paired_scenarios", []) or [])
                sc_id = _stable_text(incoming_portfolio.get("scenario_id"))
                if sc_id:
                    if sc_id in scenarios:
                        scenarios.remove(sc_id)
                    scenarios.append(sc_id)
                scenarios = scenarios[-64:]
                merged_p["paired_scenarios"] = scenarios
                sc_rewards = dict(merged_p.get("scenario_rewards", {}) or {})
                if sc_id and verified and "reward" in episode:
                    raw_ep_r = episode["reward"]
                    if not isinstance(raw_ep_r, bool) and isinstance(raw_ep_r, (int, float)) and math.isfinite(float(raw_ep_r)):
                        ep_r = max(0.0, min(1.0, float(raw_ep_r)))
                        cur_sr = dict(sc_rewards.get(sc_id, {}) or {})
                        sr_n = int(cur_sr.get("count", 0) or 0) + 1
                        sr_sum = float(cur_sr.get("sum", 0.0) or 0.0) + ep_r
                        sc_rewards[sc_id] = {
                            "count": sr_n,
                            "sum": round(sr_sum, 6),
                            "mean": round(sr_sum / float(sr_n), 6),
                        }
                active_sc = set(scenarios)
                if sc_rewards:
                    merged_p["scenario_rewards"] = {
                        k: v for k, v in sc_rewards.items() if k in active_sc
                    }
                if "evidence_coverage_ratio" in incoming_portfolio:
                    raw_cov = incoming_portfolio["evidence_coverage_ratio"]
                    if not isinstance(raw_cov, bool) and isinstance(raw_cov, (int, float)) and math.isfinite(float(raw_cov)):
                        cov = max(0.0, min(1.0, float(raw_cov)))
                        cov_count = int(merged_p.get("evidence_coverage_count", 0) or 0) + 1
                        cov_sum = float(merged_p.get("evidence_coverage_sum", 0.0) or 0.0) + cov
                        merged_p["evidence_coverage_count"] = cov_count
                        merged_p["evidence_coverage_sum"] = round(cov_sum, 6)
                        merged_p["evidence_coverage_mean"] = round(cov_sum / float(cov_count), 6)
                if "wilson_lcb" in rewards:
                    merged_p["wilson_lcb"] = float(rewards["wilson_lcb"])
            portfolio_meta["portfolio_archive"] = merged_p
        transition_count = int(existing.get("optimization_transition_count", 0) or 0)
        if optimization_state != previous_state:
            transition_count += 1
        performance = {
            "schema": STRATEGY_PERFORMANCE_SCHEMA,
            "performance_key": key,
            "memory_scope_id": episode.get("memory_scope_id", ""),
            "strategy_set_revision": episode.get("strategy_set_revision", ""),
            "goal_signature_id": episode.get("goal_signature_id", ""),
            "environment_context_signature_id": episode.get(
                "environment_context_signature_id", ""
            ),
            "strategy_id": episode.get("strategy_id", ""),
            "verified_successes": verified_successes,
            "verified_failures": verified_failures,
            "verified_episode_count": total_verified,
            "reliability": reliability,
            "downstream_admission_successes": downstream_admission_successes,
            "target_consumption_successes": target_consumption_successes,
            "immediate_loss_failures": immediate_loss_failures,
            "user_corrections": user_corrections,
            "dispatch_issued_count": dispatch_issued_count,
            "dispatch_successes": dispatch_successes,
            "dispatch_verified_failures": dispatch_verified_failures,
            "verified_durations_ms": durations,
            "average_duration_ms": round(avg_duration, 3),
            "p95_duration_ms": round(p95_duration, 3),
            "successful_durations_ms": successful_durations,
            "success_average_duration_ms": round(success_avg_duration, 3),
            "success_p50_duration_ms": round(success_p50_duration, 3),
            "success_p95_duration_ms": round(success_p95_duration, 3),
            "recent_window_size": recent_window_size,
            "recent_verified_outcomes": list(recent_outcomes),
            "recent_successes": recent_successes,
            "recent_failures": recent_failures,
            "recent_reliability": round(recent_reliability, 6),
            "current_success_streak": current_success_streak,
            "current_failure_streak": current_failure_streak,
            "optimization_state": optimization_state,
            "previous_optimization_state": previous_state,
            "last_optimization_transition": transition,
            "optimization_transition_count": transition_count,
            "last_completed_at_ns": int(episode.get("completed_at_ns", 0) or 0),
            **rewards,
            **portfolio_meta,
        }
        corridor_samples = list(existing.get("corridor_samples", []))
        blocked_at = existing.get("corridor_blocked_at_ns", 0)
        if verified and success and episode.get("corridor_stall"):
            blocked_at = episode["completed_at_ns"]
        elif verified and success and episode.get("corridor_displacement"):
            corridor_samples.append({
                **episode["corridor_displacement"],
                "evidence_ref": episode["causal_evidence_ref"],
                "completed_at_ns": episode["completed_at_ns"],
            })
        if corridor_samples:
            performance["corridor_samples"] = corridor_samples[-8:]
        if blocked_at:
            performance["corridor_blocked_at_ns"] = blocked_at
        self._performance[key] = performance
        return performance

    def immutable_snapshot(self) -> dict[str, Any]:
        with self._lock:
            performance_rows: list[dict[str, Any]] = []
            for key in sorted(self._performance):
                item = deepcopy(self._performance[key])
                if "successful_durations_ms" not in item:
                    succ = resolve_successful_durations_ms(item, episodes=self._episodes)
                    item["successful_durations_ms"] = succ
                    item["success_average_duration_ms"] = round(
                        (sum(succ) / len(succ)) if succ else 0.0, 3
                    )
                    item["success_p50_duration_ms"] = round(_median_duration_ms(succ), 3)
                    item["success_p95_duration_ms"] = round(_p95_duration_ms(succ), 3)
                performance_rows.append(item)
            payload = {
                "schema": STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
                "revision": self._revision,
                "captured_at_ns": int(self._clock_ns()),
                "performance": performance_rows,
                "episode_count": len(self._episodes),
            }
            payload["snapshot_hash"] = _sha256_full(payload)
            payload["snapshot_id"] = _sha256("strategy.memory.snapshot", payload)
            return payload

    def compare_and_swap_commit(
        self,
        episode: dict[str, Any],
        *,
        expected_revision: int,
        max_history_per_signature: int,
        optimization_policy: dict[str, Any] | None = None,
        replay_only: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            try:
                exact_expected_revision = _strict_revision(
                    expected_revision, field="STRATEGY_MEMORY_EXPECTED_REVISION"
                )
            except StrategyMemoryContractError as exc:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "episode_id": _stable_text(episode.get("episode_id"))
                    if isinstance(episode, dict)
                    else "",
                    "error_code": str(exc),
                    "expected_revision": None,
                    "observed_revision": self._revision,
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            episode_id = _stable_text(episode.get("episode_id")) if isinstance(episode, dict) else ""
            duplicates = [item for item in self._episodes if item.get("episode_id") == episode_id] if episode_id else []
            if duplicates:
                receipts = [item for item in self._commit_receipts if item.get("episode_id") == episode_id]
                same_payload = len(duplicates) == 1 and (
                    duplicates[0] == episode
                    or (
                        {k: v for k, v in duplicates[0].items() if k != "completed_at_ns"}
                        == {k: v for k, v in episode.items() if k != "completed_at_ns"}
                    )
                )
                if same_payload and len(receipts) == 1:
                    prior_expected = receipts[0].get("expected_revision")
                    if exact_expected_revision in {self._revision, prior_expected}:
                        return {**deepcopy(receipts[0]), "idempotent": True, "cas_applied": False}
                if exact_expected_revision == self._revision:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "episode_id": episode_id,
                        "error_code": "STRATEGY_EPISODE_ID_CONFLICT",
                    }
            if replay_only or exact_expected_revision != self._revision:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "episode_id": episode_id,
                    "error_code": (
                        "STRATEGY_EPISODE_REPLAY_NOT_FOUND" if replay_only else "STRATEGY_MEMORY_CAS_REVISION_MISMATCH"
                    ),
                    "expected_revision": exact_expected_revision,
                    "observed_revision": self._revision,
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            if episode.get("schema") != STRATEGY_EPISODE_SCHEMA:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "error_code": "STRATEGY_EPISODE_SCHEMA_INVALID",
                    "expected_revision": exact_expected_revision,
                    "observed_revision": self._revision,
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            if episode.get("verified") is not True:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "error_code": "STRATEGY_EPISODE_NOT_VERIFIED",
                    "expected_revision": exact_expected_revision,
                    "observed_revision": self._revision,
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            if "reward" in episode and (
                type(episode["reward"]) not in (int, float)
                or not math.isfinite(float(episode["reward"]))
                or not 0 <= episode["reward"] <= 1
            ):
                return {"schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA, "ok": False, "committed": False,
                        "error_code": "STRATEGY_EPISODE_REWARD_INVALID"}
            if "raw_env_reward" in episode and episode["raw_env_reward"] is not None and (
                type(episode["raw_env_reward"]) not in (int, float)
                or not math.isfinite(float(episode["raw_env_reward"]))
            ):
                return {"schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA, "ok": False, "committed": False,
                        "error_code": "STRATEGY_EPISODE_REWARD_INVALID"}
            try:
                key = _episode_performance_key(episode)
            except StrategyMemoryContractError as exc:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "episode_id": _stable_text(episode.get("episode_id")),
                    "error_code": str(exc),
                    "expected_revision": exact_expected_revision,
                    "observed_revision": self._revision,
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            if self._durable_repository is not None and self._durable_repository_blocked:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "episode_id": _stable_text(episode.get("episode_id")),
                    "error_code": "STRATEGY_DURABLE_REPOSITORY_BLOCKED",
                    "expected_revision": exact_expected_revision,
                    "observed_revision": self._revision,
                    "durable_repository": deepcopy(self._durable_repository_status),
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            # Historical rows are read-only. Applying the episode replaces one performance row.
            previous_episodes = list(self._episodes)
            previous_receipts = list(self._commit_receipts)
            previous_revision = self._revision
            previous_performance = self._performance.get(key)

            def rollback() -> None:
                self._episodes = previous_episodes
                self._commit_receipts = previous_receipts
                self._revision = previous_revision
                if previous_performance is None:
                    del self._performance[key]
                else:
                    self._performance[key] = previous_performance

            updated_performance = self._apply_episode(
                episode, optimization_policy=optimization_policy
            )
            matching_indexes = [
                index
                for index, item in enumerate(self._episodes)
                if _episode_performance_key(item) == key
            ]
            overflow = max(0, len(matching_indexes) - int(max_history_per_signature))
            for index in reversed(matching_indexes[:overflow]):
                self._episodes.pop(index)
            self._revision += 1
            commit_id = _sha256(
                "strategy.memory.commit",
                {
                    "episode_id": episode.get("episode_id"),
                    "previous_revision": previous_revision,
                    "committed_revision": self._revision,
                },
            )
            receipt = {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": True,
                "committed": True,
                "commit_id": commit_id,
                "episode_id": episode.get("episode_id", ""),
                "expected_revision": exact_expected_revision,
                "previous_revision": previous_revision,
                "committed_revision": self._revision,
                "committed_at_ns": int(self._clock_ns()),
                "performance_key": key,
                "optimization_state_before": _stable_text(
                    (previous_performance or {}).get("optimization_state", "neutral")
                )
                or "neutral",
                "optimization_state_after": _stable_text(
                    updated_performance.get("optimization_state", "neutral")
                )
                or "neutral",
                "optimization_transition": _stable_text(
                    updated_performance.get("last_optimization_transition", "held")
                )
                or "held",
                "recent_reliability": float(
                    updated_performance.get("recent_reliability", 0.0) or 0.0
                ),
                "current_success_streak": int(
                    updated_performance.get("current_success_streak", 0) or 0
                ),
                "current_failure_streak": int(
                    updated_performance.get("current_failure_streak", 0) or 0
                ),
                "bounded_promotion_demotion": bool(
                    (optimization_policy or {}).get("bounded_promotion_demotion", False)
                ),
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
                "cas_applied": True,
                "durable_repository_required": self._durable_repository is not None,
                "durable_persisted": self._durable_repository is not None,
            }
            self._commit_receipts.append(deepcopy(receipt))
            retained_episode_ids = {
                _stable_text(item.get("episode_id"))
                for item in self._episodes
                if _stable_text(item.get("episode_id"))
            }
            recent_receipt_floor = max(64, int(max_history_per_signature))
            cutoff = max(0, len(self._commit_receipts) - recent_receipt_floor)
            if cutoff > 0:
                self._commit_receipts = [
                    item
                    for idx, item in enumerate(self._commit_receipts)
                    if idx >= cutoff or _stable_text(item.get("episode_id")) in retained_episode_ids
                ]
            if self._durable_repository is not None:
                try:
                    durable_result = self._durable_repository.compare_and_swap_write(
                        self._durable_state(), expected_revision=previous_revision)
                except Exception as exc:
                    rollback()
                    self._durable_repository_blocked = True
                    return {"schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA, "ok": False,
                        "committed": False, "episode_id": episode.get("episode_id", ""),
                        "error_code": "STRATEGY_DURABLE_REPOSITORY_COMMIT_FAILED", "detail": str(exc),
                        "durable_persisted": False, "observed_revision": previous_revision}
                if not durable_result.ok or not durable_result.committed:
                    rollback()
                    self._durable_repository_blocked = True
                    self._durable_repository_status.update(
                        {
                            "load_ok": False,
                            "blocked": True,
                            "revision": previous_revision,
                            "error_code": durable_result.error_code,
                            "detail": durable_result.detail,
                            "path": durable_result.path,
                        }
                    )
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "episode_id": episode.get("episode_id", ""),
                        "error_code": durable_result.error_code
                        or "STRATEGY_DURABLE_REPOSITORY_COMMIT_FAILED",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": previous_revision,
                        "durable_repository": durable_result.to_dict(),
                        "durable_persisted": False,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                        "cas_applied": True,
                    }
                self._durable_repository_status.update(
                    {
                        "load_ok": True,
                        "found": True,
                        "blocked": False,
                        "revision": self._revision,
                        "error_code": "",
                        "detail": "",
                        "path": durable_result.path,
                    }
                )
            return receipt

    def compare_and_swap_commit_batch(
        self,
        episodes: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        *,
        expected_revision: int,
        max_history_per_signature: int,
        optimization_policy: dict[str, Any] | None = None,
        reset_slots: list[tuple[str, str, str]] | tuple[tuple[str, str, str], ...] = (),
        promote_slots: list[tuple[tuple[str, str, str], tuple[str, str, str], str]]
        | tuple[tuple[tuple[str, str, str], tuple[str, str, str], str], ...] = (),
    ) -> dict[str, Any]:
        """Atomically commit a batch of verified episodes (and optional fixed-slot resets/promotions) in one CAS write.

        Performs at most one durable file write / fsync for the entire episode
        boundary, keeping StrategyMemory bounded and off the hot decision path.
        """

        with self._lock:
            try:
                exact_expected_revision = _strict_revision(
                    expected_revision, field="STRATEGY_MEMORY_EXPECTED_REVISION"
                )
            except StrategyMemoryContractError as exc:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "error_code": str(exc),
                    "expected_revision": None,
                    "observed_revision": self._revision,
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            if exact_expected_revision != self._revision:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "error_code": "STRATEGY_MEMORY_CAS_CONFLICT",
                    "expected_revision": exact_expected_revision,
                    "observed_revision": self._revision,
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            if self._durable_repository is not None and self._durable_repository_blocked:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "error_code": "STRATEGY_DURABLE_REPOSITORY_BLOCKED",
                    "expected_revision": exact_expected_revision,
                    "observed_revision": self._revision,
                    "durable_repository": deepcopy(self._durable_repository_status),
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            batch = [deepcopy(item) for item in list(episodes or [])]
            if not batch and not reset_slots and not promote_slots:
                return {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": True,
                    "committed": False,
                    "episode_count": 0,
                    "expected_revision": exact_expected_revision,
                    "committed_revision": self._revision,
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
            seen_batch_ids: set[str] = set()
            reset_keys: set[str] = set()
            for slot in list(reset_slots or []):
                if not isinstance(slot, (list, tuple)) or len(slot) != 3:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_RESET_SLOT_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                scope_id, set_rev, strat_id = (_stable_text(slot[0]), _stable_text(slot[1]), _stable_text(slot[2]))
                if not scope_id or not set_rev or not strat_id:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_RESET_SLOT_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                reset_keys.add(
                    _episode_performance_key({
                        "memory_scope_id": scope_id,
                        "strategy_set_revision": set_rev,
                        "strategy_id": strat_id,
                    })
                )
            validated_promotions: list[tuple[str, str, str, str]] = []
            for promo in list(promote_slots or []):
                if not isinstance(promo, (list, tuple)) or len(promo) != 3:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_PROMOTE_SLOT_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                src_slot, dst_slot, new_role = promo
                if (
                    not isinstance(src_slot, (list, tuple)) or len(src_slot) != 3
                    or not isinstance(dst_slot, (list, tuple)) or len(dst_slot) != 3
                ):
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_PROMOTE_SLOT_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                s_scope, s_rev, s_strat = (_stable_text(src_slot[0]), _stable_text(src_slot[1]), _stable_text(src_slot[2]))
                d_scope, d_rev, d_strat = (_stable_text(dst_slot[0]), _stable_text(dst_slot[1]), _stable_text(dst_slot[2]))
                if not (s_scope and s_rev and s_strat and d_scope and d_rev and d_strat):
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_PROMOTE_SLOT_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                src_key = _episode_performance_key({
                    "memory_scope_id": s_scope,
                    "strategy_set_revision": s_rev,
                    "strategy_id": s_strat,
                })
                dst_key = _episode_performance_key({
                    "memory_scope_id": d_scope,
                    "strategy_set_revision": d_rev,
                    "strategy_id": d_strat,
                })
                if src_key == dst_key:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_PROMOTE_SLOT_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                validated_promotions.append((src_key, dst_key, d_strat, _stable_text(new_role)))

            existing_ids = {
                _stable_text(item.get("episode_id"))
                for item in self._episodes
                if _episode_performance_key(item) not in reset_keys
            }
            for ep in batch:
                if not isinstance(ep, dict) or ep.get("schema") != STRATEGY_EPISODE_SCHEMA:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_EPISODE_SCHEMA_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                if ep.get("verified") is not True:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_EPISODE_NOT_VERIFIED",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                if "reward" in ep and (
                    type(ep["reward"]) not in (int, float)
                    or not math.isfinite(float(ep["reward"]))
                    or not 0 <= ep["reward"] <= 1
                ):
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_EPISODE_REWARD_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                if "raw_env_reward" in ep and ep["raw_env_reward"] is not None and (
                    type(ep["raw_env_reward"]) not in (int, float)
                    or not math.isfinite(float(ep["raw_env_reward"]))
                ):
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_EPISODE_REWARD_INVALID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                pa_entry = ep.get("portfolio_archive_entry")
                if isinstance(pa_entry, dict) and "evidence_coverage_ratio" in pa_entry:
                    raw_cov = pa_entry["evidence_coverage_ratio"]
                    if (
                        type(raw_cov) not in (int, float)
                        or not math.isfinite(float(raw_cov))
                        or not 0.0 <= float(raw_cov) <= 1.0
                    ):
                        return {
                            "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                            "ok": False,
                            "committed": False,
                            "error_code": "STRATEGY_EPISODE_REWARD_INVALID",
                            "expected_revision": exact_expected_revision,
                            "observed_revision": self._revision,
                            "blueprint_mutated": False,
                            "runner_wrote_memory": False,
                        }
                ep_id = _stable_text(ep.get("episode_id"))
                if not ep_id or ep_id in seen_batch_ids or ep_id in existing_ids:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "episode_id": ep_id,
                        "error_code": "STRATEGY_EPISODE_DUPLICATE_ID",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                seen_batch_ids.add(ep_id)
                try:
                    _episode_performance_key(ep)
                except StrategyMemoryContractError as exc:
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "episode_id": ep_id,
                        "error_code": str(exc),
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }

            previous_episodes = deepcopy(self._episodes)
            previous_receipts = deepcopy(self._commit_receipts)
            previous_revision = self._revision
            previous_performance = deepcopy(self._performance)

            def rollback() -> None:
                self._episodes = previous_episodes
                self._commit_receipts = previous_receipts
                self._revision = previous_revision
                self._performance = previous_performance

            if reset_keys:
                self._episodes = [
                    item for item in self._episodes
                    if _episode_performance_key(item) not in reset_keys
                ]
                for rkey in reset_keys:
                    self._performance.pop(rkey, None)

            touched_keys: set[str] = set()
            for ep in batch:
                key = _episode_performance_key(ep)
                self._apply_episode(ep, optimization_policy=optimization_policy)
                touched_keys.add(key)

            for src_key, dst_key, dst_strat, new_role in validated_promotions:
                src_perf = self._performance.pop(src_key, None)
                if src_perf is None:
                    rollback()
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_PROMOTE_SOURCE_MISSING",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": self._revision,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                    }
                src_perf["performance_key"] = dst_key
                src_perf["strategy_id"] = dst_strat
                if isinstance(src_perf.get("portfolio_archive"), dict) and new_role:
                    src_perf["portfolio_archive"]["slot_role"] = new_role
                self._performance[dst_key] = src_perf
                retagged_episodes: list[dict[str, Any]] = []
                for item in self._episodes:
                    ikey = _episode_performance_key(item)
                    if ikey == dst_key:
                        continue
                    if ikey == src_key:
                        item["strategy_id"] = dst_strat
                        if isinstance(item.get("portfolio_archive_entry"), dict) and new_role:
                            item["portfolio_archive_entry"]["slot_role"] = new_role
                    retagged_episodes.append(item)
                self._episodes = retagged_episodes
                touched_keys.add(dst_key)

            for key in touched_keys:
                matching_indexes = [
                    index for index, item in enumerate(self._episodes)
                    if _episode_performance_key(item) == key
                ]
                overflow = max(0, len(matching_indexes) - int(max_history_per_signature))
                for index in reversed(matching_indexes[:overflow]):
                    self._episodes.pop(index)

            self._revision += 1
            batch_commit_id = _sha256(
                "strategy.memory.batch_commit",
                {
                    "episode_ids": [ep.get("episode_id", "") for ep in batch],
                    "reset_keys": sorted(reset_keys),
                    "promote_keys": [(s, d) for s, d, _, _ in validated_promotions],
                    "previous_revision": previous_revision,
                    "committed_revision": self._revision,
                },
            )
            receipt = {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": True,
                "committed": True,
                "batch_commit": True,
                "commit_id": batch_commit_id,
                "episode_ids": [ep.get("episode_id", "") for ep in batch],
                "episode_count": len(batch),
                "reset_slot_count": len(reset_keys),
                "promoted_slot_count": len(validated_promotions),
                "expected_revision": exact_expected_revision,
                "previous_revision": previous_revision,
                "committed_revision": self._revision,
                "committed_at_ns": int(self._clock_ns()),
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
                "cas_applied": True,
                "durable_repository_required": self._durable_repository is not None,
                "durable_persisted": self._durable_repository is not None,
                "durable_write_count": 1 if self._durable_repository is not None else 0,
            }
            self._commit_receipts.append(deepcopy(receipt))
            recent_receipt_floor = max(64, int(max_history_per_signature))
            if len(self._commit_receipts) > recent_receipt_floor:
                retained_episode_ids = {
                    _stable_text(item.get("episode_id"))
                    for item in self._episodes
                    if _stable_text(item.get("episode_id"))
                }
                cutoff = len(self._commit_receipts) - recent_receipt_floor
                self._commit_receipts = [
                    item
                    for idx, item in enumerate(self._commit_receipts)
                    if idx >= cutoff or _stable_text(item.get("episode_id")) in retained_episode_ids
                ]
            if self._durable_repository is not None:
                try:
                    durable_result = self._durable_repository.compare_and_swap_write(
                        self._durable_state(), expected_revision=previous_revision
                    )
                except Exception as exc:
                    rollback()
                    self._durable_repository_blocked = True
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": "STRATEGY_DURABLE_REPOSITORY_COMMIT_FAILED",
                        "detail": str(exc),
                        "durable_persisted": False,
                        "observed_revision": previous_revision,
                    }
                if not durable_result.ok or not durable_result.committed:
                    rollback()
                    self._durable_repository_blocked = True
                    self._durable_repository_status.update({
                        "load_ok": False,
                        "blocked": True,
                        "revision": previous_revision,
                        "error_code": durable_result.error_code,
                        "detail": durable_result.detail,
                        "path": durable_result.path,
                    })
                    return {
                        "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                        "ok": False,
                        "committed": False,
                        "error_code": durable_result.error_code or "STRATEGY_DURABLE_REPOSITORY_COMMIT_FAILED",
                        "expected_revision": exact_expected_revision,
                        "observed_revision": previous_revision,
                        "durable_repository": durable_result.to_dict(),
                        "durable_persisted": False,
                        "blueprint_mutated": False,
                        "runner_wrote_memory": False,
                        "cas_applied": True,
                    }
                self._durable_repository_status.update({
                    "load_ok": True,
                    "found": True,
                    "blocked": False,
                    "revision": self._revision,
                    "error_code": "",
                    "detail": "",
                    "path": durable_result.path,
                })
            return receipt

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": VERIFIED_STRATEGY_MEMORY_SCHEMA,
                "contract": VERIFIED_STRATEGY_MEMORY_CONTRACT,
                "host_owned": True,
                "immutable_snapshot_reads": True,
                "cas_commit_only": True,
                "runner_write_enabled": False,
                "blueprint_mutation_enabled": False,
                "revision": self._revision,
                "episode_count": len(self._episodes),
                "episodes": deepcopy(self._episodes),
                "performance": [
                    deepcopy(self._performance[key]) for key in sorted(self._performance)
                ],
                "commit_receipts": [deepcopy(item) for item in self._commit_receipts],
                "durable_repository": deepcopy(self._durable_repository_status),
            }


class StrategySelectionService:
    def __init__(
        self,
        memory: VerifiedStrategyMemoryStore,
        *,
        run_snapshot: dict[str, Any] | None = None,
    ) -> None:
        self._memory = memory
        self._run_snapshot = deepcopy(run_snapshot) if isinstance(run_snapshot, dict) else None
        self._selections: list[dict[str, Any]] = []

    def advance_snapshot(self, new_snapshot: dict[str, Any]) -> None:
        """Advance the active read snapshot monotonically at a verified episode checkpoint."""
        if not isinstance(new_snapshot, dict):
            return
        new_rev = _strict_revision(new_snapshot.get("revision"), field="STRATEGY_RUN_SNAPSHOT_REVISION")
        if self._run_snapshot is not None:
            cur_rev = _strict_revision(self._run_snapshot.get("revision"), field="STRATEGY_RUN_SNAPSHOT_REVISION")
            if new_rev < cur_rev:
                raise StrategyMemoryContractError("STRATEGY_RUN_SNAPSHOT_REVISION_REGRESSION")
        self._run_snapshot = deepcopy(new_snapshot)

    def select(
        self,
        request_value: Any,
        profile_value: Any,
        policy_value: Any,
        *,
        run_id: str = "",
        invocation_id: str = "",
        node_id: str = "",
    ) -> StrategySelectionResult:
        try:
            request = normalize_environment_goal_request(request_value)
            profile = normalize_desktop_operator_profile(profile_value)
            policy = normalize_strategy_optimization_policy(policy_value)
        except Exception as exc:
            return StrategySelectionResult(
                False,
                error_code=str(exc).split(":", 1)[0],
                detail=str(exc),
            )
        snapshot = deepcopy(self._run_snapshot) if self._run_snapshot is not None else self._memory.immutable_snapshot()
        goal_signature = build_goal_signature(request)
        environment_signature = build_environment_context_signature(request)
        preferred = _string_list(request.get("preferred_strategies", []))
        candidates = [
            item for item in preferred if item in profile["strategy_allowlist"]
        ]
        candidates.extend(
            item for item in profile["strategy_allowlist"] if item not in candidates
        )
        if not candidates:
            return StrategySelectionResult(
                False,
                error_code="STRATEGY_SELECTION_NO_APPROVED_CANDIDATES",
                detail="request/profile intersection is empty",
            )
        performance_by_strategy: dict[str, dict[str, Any]] = {}
        for item in list(snapshot.get("performance", [])):
            if not isinstance(item, dict):
                continue
            if item.get("goal_signature_id") != goal_signature["goal_signature_id"]:
                continue
            if (
                item.get("environment_context_signature_id")
                != environment_signature["environment_context_signature_id"]
            ):
                continue
            performance_by_strategy[str(item.get("strategy_id", ""))] = item

        ranked: list[dict[str, Any]] = []
        for original_index, strategy_id in enumerate(candidates):
            perf = dict(performance_by_strategy.get(strategy_id, {}))
            episode_count = int(perf.get("verified_episode_count", 0) or 0)
            eligible = episode_count >= int(policy["min_verified_episodes"])
            reliability = float(perf.get("reliability", 0.0) or 0.0)
            p95_duration_ms = float(perf.get("p95_duration_ms", 0.0) or 0.0)
            immediate_losses = int(perf.get("immediate_loss_failures", 0) or 0)
            user_corrections = int(perf.get("user_corrections", 0) or 0)
            optimization_state = _stable_text(
                perf.get("optimization_state", "neutral")
            ) or "neutral"
            if optimization_state not in {"neutral", "promoted", "demoted"}:
                optimization_state = "neutral"
            ranked.append(
                {
                    "strategy_id": strategy_id,
                    "original_index": original_index,
                    "eligible": eligible,
                    "verified_episode_count": episode_count,
                    "reliability": reliability,
                    "p95_duration_ms": p95_duration_ms,
                    "immediate_loss_failures": immediate_losses,
                    "user_corrections": user_corrections,
                    "recent_successes": int(perf.get("recent_successes", 0) or 0),
                    "recent_failures": int(perf.get("recent_failures", 0) or 0),
                    "recent_reliability": float(
                        perf.get("recent_reliability", 0.0) or 0.0
                    ),
                    "current_success_streak": int(
                        perf.get("current_success_streak", 0) or 0
                    ),
                    "current_failure_streak": int(
                        perf.get("current_failure_streak", 0) or 0
                    ),
                    "optimization_state": optimization_state,
                    "last_optimization_transition": _stable_text(
                        perf.get("last_optimization_transition", "")
                    ),
                }
            )

        def sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
            if policy["bounded_promotion_demotion"]:
                state_rank = {"promoted": 0, "neutral": 1, "demoted": 2}.get(
                    str(item.get("optimization_state", "neutral")), 1
                )
                return (
                    state_rank,
                    0 if item["eligible"] else 1,
                    int(item["original_index"]),
                    -float(item["recent_reliability"]),
                    -float(item["reliability"]),
                    float(item["p95_duration_ms"]),
                )
            if policy["reliability_first"]:
                return (
                    0 if item["eligible"] else 1,
                    -float(item["reliability"]),
                    int(item["immediate_loss_failures"]),
                    int(item["user_corrections"]),
                    float(item["p95_duration_ms"]),
                    int(item["original_index"]),
                )
            return (
                0 if item["eligible"] else 1,
                float(item["p95_duration_ms"]),
                -float(item["reliability"]),
                int(item["original_index"]),
            )

        ordered_ranked = sorted(ranked, key=sort_key)
        ordered_strategies = [item["strategy_id"] for item in ordered_ranked]
        selected_strategy = ordered_strategies[0]
        optimized = deepcopy(request)
        optimized["preferred_strategies"] = ordered_strategies
        receipt_payload = {
            "schema": STRATEGY_SELECTION_RECEIPT_SCHEMA,
            "selection_id": _sha256(
                "strategy.selection",
                {
                    "run_id": run_id,
                    "invocation_id": invocation_id,
                    "node_id": node_id,
                    "goal_signature_id": goal_signature["goal_signature_id"],
                    "snapshot_id": snapshot["snapshot_id"],
                    "selected_strategy": selected_strategy,
                },
            ),
            "run_id": _stable_text(run_id),
            "invocation_id": _stable_text(invocation_id),
            "node_id": _stable_text(node_id),
            "policy_id": policy["policy_id"],
            "goal_signature": goal_signature,
            "environment_context_signature": environment_signature,
            "selected_strategy": selected_strategy,
            "ordered_strategies": ordered_strategies,
            "ranked_candidates": ordered_ranked,
            "snapshot_id": snapshot["snapshot_id"],
            "snapshot_hash": snapshot["snapshot_hash"],
            "snapshot_revision": int(snapshot["revision"]),
            "bounded_promotion_demotion": bool(
                policy["bounded_promotion_demotion"]
            ),
            "selected_optimization_state": _stable_text(
                ordered_ranked[0].get("optimization_state", "neutral")
            )
            or "neutral",
            "selection_reason": (
                "bounded_state_then_approved_order"
                if policy["bounded_promotion_demotion"]
                else ("reliability_first" if policy["reliability_first"] else "duration_first")
            ),
            "memory_mutated_during_selection": False,
            "blueprint_mutated": False,
            "runner_write_enabled": False,
        }
        self._selections.append(deepcopy(receipt_payload))
        return StrategySelectionResult(
            True,
            optimized_goal_request=optimized,
            selection_receipt=receipt_payload,
            detail=f"selected approved strategy: {selected_strategy}",
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "strategy_selection_service_snapshot_v0_1",
            "host_owned": True,
            "dispatch_enabled": False,
            "runner_write_enabled": False,
            "blueprint_mutation_enabled": False,
            "selection_count": len(self._selections),
            "selections": [deepcopy(item) for item in self._selections],
        }


class StrategyEpisodeCommitService:
    def __init__(
        self,
        memory: VerifiedStrategyMemoryStore,
        *,
        clock_ns: Callable[[], int] | None = None,
        user_correction_probe: Callable[[], bool] | None = None,
        defer_until_run_terminal: bool = False,
        run_snapshot: dict[str, Any] | None = None,
        on_snapshot_advanced: Callable[[dict[str, Any]], None] | None = None,
        commit_authorized: bool = True,
        checkpoint_history_limit: int = 1024,
    ) -> None:
        from collections import OrderedDict
        from automation_studio.runtime_plan.run_history import RunHistory

        self._memory = memory
        self._defer_until_run_terminal = bool(defer_until_run_terminal)
        self._run_snapshot = deepcopy(run_snapshot) if isinstance(run_snapshot, dict) else None
        self._on_snapshot_advanced = on_snapshot_advanced
        self._commit_authorized = bool(commit_authorized)
        self._clock_ns = clock_ns or time.monotonic_ns
        self._user_correction_probe = user_correction_probe or (lambda: False)
        self._episodes: list[dict[str, Any]] = []
        self._results: list[dict[str, Any]] = []
        self._pending: list[dict[str, Any]] = []
        self._checkpoint_history_limit = max(1, int(checkpoint_history_limit or 1024))
        self._checkpoint_commit_receipts: RunHistory[dict[str, Any]] = RunHistory(self._checkpoint_history_limit)
        self._checkpoint_causal_keys: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._checkpoint_committed_total = 0
        self._checkpoint_idempotent_total = 0
        self._checkpoint_failed_total = 0

    def commit(
        self,
        selection_receipt: dict[str, Any],
        binding: dict[str, Any],
        ready_receipt: dict[str, Any],
        health_snapshot: dict[str, Any],
        consumption_receipt: dict[str, Any],
        policy_value: dict[str, Any],
        *,
        run_id: str = "",
        invocation_id: str = "",
        node_id: str = "",
        target_unavailable_signal: dict[str, Any] | None = None,
    ) -> StrategyEpisodeCommitResult:
        try:
            policy = normalize_strategy_optimization_policy(policy_value)
        except Exception as exc:
            return StrategyEpisodeCommitResult(
                False,
                error_code=str(exc).split(":", 1)[0],
                detail=str(exc),
            )
        if not isinstance(selection_receipt, dict) or selection_receipt.get("schema") != STRATEGY_SELECTION_RECEIPT_SCHEMA:
            return StrategyEpisodeCommitResult(False, error_code="STRATEGY_SELECTION_RECEIPT_INVALID", detail="typed selection receipt required")
        if not isinstance(binding, dict) or binding.get("schema") != RESOLVED_TARGET_BINDING_SCHEMA:
            return StrategyEpisodeCommitResult(False, error_code="STRATEGY_EPISODE_BINDING_INVALID", detail="typed ResolvedTargetBinding required")
        if not isinstance(ready_receipt, dict) or ready_receipt.get("schema") != TARGET_READY_RECEIPT_SCHEMA:
            return StrategyEpisodeCommitResult(False, error_code="STRATEGY_EPISODE_READY_RECEIPT_INVALID", detail="typed TargetReadyReceipt required")
        if not isinstance(health_snapshot, dict) or health_snapshot.get("schema") != TARGET_HEALTH_SNAPSHOT_SCHEMA:
            return StrategyEpisodeCommitResult(False, error_code="STRATEGY_EPISODE_HEALTH_INVALID", detail="typed TargetHealthSnapshot required")
        if not isinstance(consumption_receipt, dict) or consumption_receipt.get("schema") != TARGET_CONSUMPTION_RECEIPT_SCHEMA:
            return StrategyEpisodeCommitResult(False, error_code="STRATEGY_EPISODE_CONSUMPTION_INVALID", detail="typed TargetConsumptionReceipt required")
        binding_id = _stable_text(binding.get("binding_id"))
        if not binding_id or any(
            _stable_text(item.get("binding_id")) != binding_id
            for item in (ready_receipt, health_snapshot, consumption_receipt)
        ):
            return StrategyEpisodeCommitResult(False, error_code="STRATEGY_EPISODE_BINDING_ID_MISMATCH", detail="binding/ready/health/consumption identity mismatch")
        selected_strategy = _stable_text(selection_receipt.get("selected_strategy"))
        if selected_strategy != _stable_text(binding.get("strategy_id")):
            return StrategyEpisodeCommitResult(False, error_code="STRATEGY_EPISODE_STRATEGY_MISMATCH", detail="selected strategy does not match resolved binding")

        unavailable_signal = (
            deepcopy(target_unavailable_signal)
            if isinstance(target_unavailable_signal, dict) and target_unavailable_signal
            else {}
        )
        immediate_target_loss = False
        target_loss_verified = False
        if unavailable_signal:
            if unavailable_signal.get("schema") != TARGET_UNAVAILABLE_SIGNAL_SCHEMA:
                return StrategyEpisodeCommitResult(
                    False,
                    error_code="STRATEGY_EPISODE_TARGET_UNAVAILABLE_SIGNAL_INVALID",
                    detail="typed TargetUnavailableSignal required when target loss is supplied",
                )
            if _stable_text(unavailable_signal.get("binding_id")) != binding_id:
                return StrategyEpisodeCommitResult(
                    False,
                    error_code="STRATEGY_EPISODE_TARGET_LOSS_BINDING_MISMATCH",
                    detail="target-loss signal must identify the consumed binding",
                )
            expected_generation = int(unavailable_signal.get("expected_generation", 0) or 0)
            binding_generation = int(binding.get("generation", 0) or 0)
            if expected_generation != binding_generation:
                return StrategyEpisodeCommitResult(
                    False,
                    error_code="STRATEGY_EPISODE_TARGET_LOSS_GENERATION_MISMATCH",
                    detail="target-loss signal generation must match the consumed binding",
                )
            immediate_target_loss = True
            target_loss_verified = bool(_stable_text(unavailable_signal.get("reason")))

        user_corrected = bool(self._user_correction_probe())
        now_ns = int(self._clock_ns())
        consumed_at_ns = int(consumption_receipt.get("consumed_at_ns", 0) or 0)
        stable_window_ms = max(0, int((now_ns - consumed_at_ns) / 1_000_000)) if consumed_at_ns else 0
        binding_verified = bool(
            ready_receipt.get("target_ready") is True
            and ready_receipt.get("binding_contract_hash") == binding.get("binding_contract_hash")
            and health_snapshot.get("healthy") is True
            and health_snapshot.get("available") is True
        )
        downstream_admitted = consumption_receipt.get("downstream_admitted") is True
        binding_consumed = _stable_text(consumption_receipt.get("binding_id")) == binding_id
        common_evidence_verified = bool(
            binding_verified
            and (downstream_admitted or not policy["require_downstream_consumption"])
            and binding_consumed
        )
        success_evidence_verified = bool(
            common_evidence_verified
            and stable_window_ms >= int(policy["minimum_stable_window_ms"])
            and not immediate_target_loss
        )
        failure_evidence_verified = bool(
            common_evidence_verified and immediate_target_loss and target_loss_verified
        )
        correction_gate = bool(
            not user_corrected or not policy["reject_user_correction"]
        )
        terminal_stability_pending = bool(
            self._defer_until_run_terminal
            and common_evidence_verified
            and not immediate_target_loss
            and correction_gate
        )
        verified = bool(
            ((success_evidence_verified or failure_evidence_verified) and correction_gate)
            or terminal_stability_pending
        )
        success = bool((success_evidence_verified and correction_gate) or terminal_stability_pending)
        outcome = "success" if success else ("verified_failure" if verified else "unverified")

        try:
            snapshot_revision = _strict_revision(
                selection_receipt.get("snapshot_revision"),
                field="STRATEGY_SELECTION_SNAPSHOT_REVISION",
            )
            if self._run_snapshot is not None:
                fixed_revision = _strict_revision(
                    self._run_snapshot.get("revision"),
                    field="STRATEGY_RUN_SNAPSHOT_REVISION",
                )
                if snapshot_revision != fixed_revision:
                    return StrategyEpisodeCommitResult(
                        False,
                        error_code="STRATEGY_RUN_SNAPSHOT_REVISION_MISMATCH",
                        detail=(
                            f"selection revision {snapshot_revision} != "
                            f"run snapshot {fixed_revision}"
                        ),
                    )
        except StrategyMemoryContractError as exc:
            return StrategyEpisodeCommitResult(
                False,
                error_code=str(exc),
                detail=str(exc),
            )

        episode_payload = {
            "schema": STRATEGY_EPISODE_SCHEMA,
            "episode_id": _sha256(
                "strategy.episode",
                {
                    "selection_id": selection_receipt.get("selection_id"),
                    "binding_id": binding_id,
                    "consumption_receipt_id": consumption_receipt.get("receipt_id"),
                    "target_unavailable_signal_id": unavailable_signal.get("signal_id", ""),
                    "completed_at_ns": now_ns,
                },
            ),
            "run_id": _stable_text(run_id),
            "invocation_id": _stable_text(invocation_id),
            "node_id": _stable_text(node_id),
            "selection_id": selection_receipt.get("selection_id", ""),
            "goal_signature_id": selection_receipt.get("goal_signature", {}).get("goal_signature_id", ""),
            "environment_context_signature_id": selection_receipt.get("environment_context_signature", {}).get("environment_context_signature_id", ""),
            "strategy_id": selected_strategy,
            "binding_id": binding_id,
            "binding_verified": binding_verified,
            "downstream_admitted": downstream_admitted,
            "binding_consumed": binding_consumed,
            "stable_window_ms": stable_window_ms,
            "minimum_stable_window_ms": int(policy["minimum_stable_window_ms"]),
            "user_correction_detected": user_corrected,
            "immediate_target_loss": immediate_target_loss,
            "target_unavailable_signal_id": _stable_text(
                unavailable_signal.get("signal_id", "")
            ),
            "target_loss_reason": _stable_text(unavailable_signal.get("reason", "")),
            "duration_ms": max(0, int((now_ns - int(binding.get("resolved_at_ns", now_ns) or now_ns)) / 1_000_000)),
            "success": success,
            "verified": verified,
            "outcome": outcome,
            "completed_at_ns": now_ns,
            "snapshot_revision": snapshot_revision,
        }
        self._episodes.append(deepcopy(episode_payload))
        episode_receipt = {
            "schema": STRATEGY_EPISODE_RECEIPT_SCHEMA,
            "receipt_id": _sha256("strategy.episode.receipt", episode_payload),
            "episode_id": episode_payload["episode_id"],
            "verified": verified,
            "success": success,
            "outcome": outcome,
            "strategy_id": selected_strategy,
            "binding_id": binding_id,
            "stable_window_ms": stable_window_ms,
            "binding_verified": binding_verified,
            "downstream_admitted": downstream_admitted,
            "binding_consumed": binding_consumed,
            "immediate_target_loss": immediate_target_loss,
            "target_unavailable_signal_id": episode_payload[
                "target_unavailable_signal_id"
            ],
            "user_correction_detected": user_corrected,
            "terminal_phase": True,
        }
        if not verified:
            result = StrategyEpisodeCommitResult(
                False,
                episode_receipt=episode_receipt,
                error_code="STRATEGY_EPISODE_VERIFICATION_FAILED",
                detail=(
                    f"binding_verified={binding_verified} downstream_admitted={downstream_admitted} "
                    f"binding_consumed={binding_consumed} stable_window_ms={stable_window_ms} "
                    f"immediate_target_loss={immediate_target_loss} target_loss_verified={target_loss_verified} "
                    f"user_correction_detected={user_corrected}"
                ),
            )
            self._results.append(result.to_dict())
            return result
        expected_revision = snapshot_revision
        if self._defer_until_run_terminal:
            if self._pending:
                result = StrategyEpisodeCommitResult(
                    False, episode_receipt=episode_receipt,
                    error_code="STRATEGY_TERMINAL_COMMIT_ALREADY_STAGED",
                    detail="one run may stage at most one terminal strategy episode",
                )
                self._results.append(result.to_dict())
                return result
            commit_receipt = {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": True,
                "committed": False,
                "staged": True,
                "terminal_pending": True,
                "commit_id": _sha256("strategy.memory.staged", {"episode_id": episode_payload["episode_id"], "run_id": run_id}),
                "episode_id": episode_payload["episode_id"],
                "expected_revision": expected_revision,
                "observed_revision": _strict_revision(
                    self._memory.immutable_snapshot().get("revision"),
                    field="STRATEGY_MEMORY_OBSERVED_REVISION",
                ),
                "committed_revision": 0,
                "error_code": "",
            }
            self._pending.append({
                "episode": deepcopy(episode_payload),
                "episode_receipt": deepcopy(episode_receipt),
                "policy": deepcopy(policy),
                "expected_revision": expected_revision,
                "consumed_at_ns": int(consumption_receipt.get("consumed_at_ns", 0) or 0),
                "binding_facts": {"resolved_target_bindings": deepcopy(binding),
                    "target_ready_receipts": deepcopy(ready_receipt),
                    "target_health_snapshots": deepcopy(health_snapshot),
                    "target_consumption_receipts": deepcopy(consumption_receipt),
                    "target_unavailable_signals": deepcopy(unavailable_signal)},
                "staged_receipt": deepcopy(commit_receipt),
            })
            result = StrategyEpisodeCommitResult(
                True, episode_receipt=episode_receipt, commit_receipt=commit_receipt,
                detail="verified episode staged for canonical run terminal commit",
            )
            self._results.append(result.to_dict())
            return result
        if not self._commit_authorized:
            commit_receipt = {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": False,
                "committed": False,
                "episode_id": episode_payload["episode_id"],
                "error_code": "STRATEGY_COMMIT_NOT_AUTHORIZED",
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
            }
            result = StrategyEpisodeCommitResult(
                False,
                episode_receipt=episode_receipt,
                commit_receipt=commit_receipt,
                error_code="STRATEGY_COMMIT_NOT_AUTHORIZED",
                detail="strategy memory commit is not authorized for this run",
            )
            self._results.append(result.to_dict())
            return result
        commit_receipt = self._memory.compare_and_swap_commit(
            episode_payload,
            expected_revision=expected_revision,
            max_history_per_signature=int(policy["max_history_per_signature"]),
            optimization_policy=policy,
        )
        ok = bool(commit_receipt.get("ok") is True and commit_receipt.get("committed") is True)
        result = StrategyEpisodeCommitResult(
            ok,
            episode_receipt=episode_receipt,
            commit_receipt=commit_receipt,
            error_code="" if ok else str(commit_receipt.get("error_code", "STRATEGY_MEMORY_COMMIT_FAILED")),
            detail=(
                f"verified {outcome} episode committed at revision {commit_receipt.get('committed_revision')}"
                if ok
                else str(commit_receipt.get("error_code", "STRATEGY_MEMORY_COMMIT_FAILED"))
            ),
        )
        self._results.append(result.to_dict())
        return result

    def commit_candidate_dispatch(
        self,
        active_intent: dict[str, Any],
        dispatch_evidence: dict[str, Any],
        policy_value: dict[str, Any],
        *,
        run_id: str = "",
        invocation_id: str = "",
        node_id: str = "",
    ) -> StrategyEpisodeCommitResult:
        """Stage one generic Behavior strategy episode from verified dispatch facts.

        The Runner supplies typed facts but never receives the Store.  This host-owned
        service validates exact Candidate/Intent/arbitration/dispatch attribution,
        binds it to the run-fixed immutable snapshot and stages at most one terminal
        CAS commit across the run.
        """
        from automation_studio.strategy_candidate_episode import (
            attribute_candidate_dispatch_episode,
        )

        try:
            policy = normalize_strategy_optimization_policy(policy_value)
        except Exception as exc:
            return StrategyEpisodeCommitResult(
                False,
                error_code=str(exc).split(":", 1)[0],
                detail=str(exc),
            )
        # A bounded timeout's negative proof can request a staged experience
        # only when the canonical terminal consumer will revalidate its producer.
        attributed = attribute_candidate_dispatch_episode(active_intent, dispatch_evidence,
            run_id=run_id if self._defer_until_run_terminal else "")
        if not attributed.ok:
            return StrategyEpisodeCommitResult(
                False, error_code=attributed.error_code, detail=attributed.detail
            )
        attribution = deepcopy(attributed.attribution)
        if bool(self._user_correction_probe()) and policy["reject_user_correction"]:
            return StrategyEpisodeCommitResult(
                False,
                error_code="GENERIC_STRATEGY_EPISODE_USER_CORRECTION_REJECTED",
                detail="operator correction invalidates generic strategy learning attribution",
            )
        try:
            snapshot_revision = _strict_revision(
                attribution.get("strategy_snapshot_revision"),
                field="GENERIC_STRATEGY_EPISODE_SNAPSHOT_REVISION",
            )
            if self._run_snapshot is None:
                return StrategyEpisodeCommitResult(
                    False,
                    error_code="GENERIC_STRATEGY_RUN_SNAPSHOT_REQUIRED",
                    detail="generic Candidate learning requires one run-fixed immutable snapshot",
                )
            fixed_revision = _strict_revision(
                self._run_snapshot.get("revision"),
                field="STRATEGY_RUN_SNAPSHOT_REVISION",
            )
            fixed_hash = _stable_text(self._run_snapshot.get("snapshot_hash"))
            if snapshot_revision != fixed_revision:
                return StrategyEpisodeCommitResult(
                    False,
                    error_code="GENERIC_STRATEGY_RUN_SNAPSHOT_REVISION_MISMATCH",
                    detail=f"candidate revision {snapshot_revision} != run snapshot {fixed_revision}",
                )
            if not fixed_hash or _stable_text(attribution.get("strategy_snapshot_hash")) != fixed_hash:
                return StrategyEpisodeCommitResult(
                    False,
                    error_code="GENERIC_STRATEGY_RUN_SNAPSHOT_HASH_MISMATCH",
                    detail="candidate snapshot hash does not match the run-fixed immutable snapshot",
                )
        except StrategyMemoryContractError as exc:
            return StrategyEpisodeCommitResult(
                False, error_code=str(exc), detail=str(exc)
            )

        now_ns = int(self._clock_ns())
        episode_payload = {
            "schema": STRATEGY_EPISODE_SCHEMA,
            "episode_kind": "behavior_candidate_dispatch",
            "episode_id": _sha256(
                "strategy.generic.episode",
                {
                    "run_id": _stable_text(run_id),
                    "candidate_id": attribution.get("candidate_id", ""),
                    "arbitration_revision": attribution.get("arbitration_revision", ""),
                    "dispatch_id": attribution.get("dispatch_id", ""),
                    "dispatch_receipt_id": attribution.get("dispatch_receipt_id", ""),
                    "completed_at_ns": now_ns,
                },
            ),
            "run_id": _stable_text(run_id),
            "invocation_id": _stable_text(invocation_id),
            "node_id": _stable_text(node_id),
            "memory_scope_id": attribution.get("memory_scope_id", ""),
            "strategy_set_revision": attribution.get("strategy_set_revision", ""),
            "strategy_id": attribution.get("strategy_id", ""),
            "candidate_id": attribution.get("candidate_id", ""),
            "active_intent_id": attribution.get("active_intent_id", ""),
            "intent_kind": attribution.get("intent_kind", ""),
            "arbitration_revision": attribution.get("arbitration_revision", ""),
            "scene_identity": deepcopy(attribution.get("scene_identity", {})),
            "source_evidence_ids": list(attribution.get("source_evidence_ids", []) or []),
            "base_utility": int(attribution.get("base_utility", 0) or 0),
            "memory_utility_delta": int(attribution.get("memory_utility_delta", 0) or 0),
            "effective_utility": int(attribution.get("effective_utility", 0) or 0),
            "utility_provenance": deepcopy(attribution.get("utility_provenance", {})),
            "strategy_snapshot_hash": attribution.get("strategy_snapshot_hash", ""),
            "dispatch_id": attribution.get("dispatch_id", ""),
            "dispatch_receipt_id": attribution.get("dispatch_receipt_id", ""),
            "dispatch_status": attribution.get("dispatch_status", ""),
            "goal_id": attribution.get("goal_id", ""),
            "binding_id": attribution.get("binding_id", ""),
            "executor_ref": attribution.get("executor_ref", ""),
            "dispatch_issued": True,
            "downstream_admitted": True,
            "binding_verified": False,
            "binding_consumed": False,
            "stable_window_ms": 0,
            "minimum_stable_window_ms": 0,
            "user_correction_detected": False,
            "immediate_target_loss": False,
            "duration_ms": max(0, int(attribution.get("duration_ms", 0) or 0)),
            "success": bool(attribution.get("success", False)),
            "verified": True,
            "outcome": attribution.get("outcome", "verified_failure"),
            "completed_at_ns": now_ns,
            "snapshot_revision": snapshot_revision,
            "generic_attribution": deepcopy(attribution),
        }
        self._episodes.append(deepcopy(episode_payload))
        episode_receipt = {
            "schema": STRATEGY_EPISODE_RECEIPT_SCHEMA,
            "receipt_id": _sha256("strategy.episode.receipt", episode_payload),
            "episode_id": episode_payload["episode_id"],
            "episode_kind": "behavior_candidate_dispatch",
            "verified": True,
            "success": bool(episode_payload["success"]),
            "outcome": episode_payload["outcome"],
            "memory_scope_id": episode_payload["memory_scope_id"],
            "strategy_set_revision": episode_payload["strategy_set_revision"],
            "strategy_id": episode_payload["strategy_id"],
            "candidate_id": episode_payload["candidate_id"],
            "active_intent_id": episode_payload["active_intent_id"],
            "arbitration_revision": episode_payload["arbitration_revision"],
            "dispatch_id": episode_payload["dispatch_id"],
            "dispatch_receipt_id": episode_payload["dispatch_receipt_id"],
            "dispatch_status": episode_payload["dispatch_status"],
            "snapshot_revision": snapshot_revision,
            "strategy_snapshot_hash": episode_payload["strategy_snapshot_hash"],
            "terminal_phase": True,
        }
        if self._pending:
            result = StrategyEpisodeCommitResult(
                False,
                episode_receipt=episode_receipt,
                error_code="STRATEGY_TERMINAL_COMMIT_ALREADY_STAGED",
                detail="one run may stage at most one terminal strategy episode across all strategy families",
            )
            self._results.append(result.to_dict())
            return result
        if not self._defer_until_run_terminal:
            if not self._commit_authorized:
                commit_receipt = {
                    "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                    "ok": False,
                    "committed": False,
                    "episode_id": episode_payload["episode_id"],
                    "error_code": "STRATEGY_COMMIT_NOT_AUTHORIZED",
                    "blueprint_mutated": False,
                    "runner_wrote_memory": False,
                }
                result = StrategyEpisodeCommitResult(
                    False,
                    episode_receipt=episode_receipt,
                    commit_receipt=commit_receipt,
                    error_code="STRATEGY_COMMIT_NOT_AUTHORIZED",
                    detail="strategy memory commit is not authorized for this run",
                )
                self._results.append(result.to_dict())
                return result
            commit_receipt = self._memory.compare_and_swap_commit(
                episode_payload,
                expected_revision=snapshot_revision,
                max_history_per_signature=int(policy["max_history_per_signature"]),
                optimization_policy=policy,
            )
            ok = bool(commit_receipt.get("ok") is True and commit_receipt.get("committed") is True)
            result = StrategyEpisodeCommitResult(
                ok,
                episode_receipt=episode_receipt,
                commit_receipt=commit_receipt,
                error_code="" if ok else str(commit_receipt.get("error_code", "STRATEGY_MEMORY_COMMIT_FAILED")),
                detail=(
                    f"verified generic episode committed at revision {commit_receipt.get('committed_revision')}"
                    if ok
                    else str(commit_receipt.get("error_code", "STRATEGY_MEMORY_COMMIT_FAILED"))
                ),
            )
            self._results.append(result.to_dict())
            return result

        staged_receipt = {
            "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
            "ok": True,
            "committed": False,
            "staged": True,
            "terminal_pending": True,
            "commit_id": _sha256(
                "strategy.memory.staged",
                {"episode_id": episode_payload["episode_id"], "run_id": run_id},
            ),
            "episode_id": episode_payload["episode_id"],
            "expected_revision": snapshot_revision,
            "observed_revision": _strict_revision(
                self._memory.immutable_snapshot().get("revision"),
                field="STRATEGY_MEMORY_OBSERVED_REVISION",
            ),
            "committed_revision": 0,
            "error_code": "",
        }
        self._pending.append({
            "episode": deepcopy(episode_payload),
            "episode_receipt": deepcopy(episode_receipt),
            "policy": deepcopy(policy),
            "expected_revision": snapshot_revision,
            "consumed_at_ns": 0,
            "staged_receipt": deepcopy(staged_receipt),
        })
        result = StrategyEpisodeCommitResult(
            True,
            episode_receipt=episode_receipt,
            commit_receipt=staged_receipt,
            detail="verified generic strategy episode staged for canonical run terminal commit",
        )
        self._results.append(result.to_dict())
        return result

    def commit_orchestrator_episode_checkpoint(
        self,
        active_intent: dict[str, Any],
        dispatch_evidence: dict[str, Any],
        policy_value: dict[str, Any] | None,
        *,
        run_id: str = "",
        invocation_id: str = "",
        node_id: str = "",
        episode_kind: str = "orchestrator_episode",
        orchestrator_episode_id: str = "",
        verdict: str = "UNKNOWN",
        interrupted: bool = False,
        duration_ms: int | None = None,
    ) -> StrategyEpisodeCommitResult:
        """Mid-run CAS checkpoint commit for one settled, verified Orchestrator Episode.

        Only commits episodes with explicit VERIFIED/REJECTED causal attribution,
        approved strategy provenance, clean local release and active commit authority.
        Advances the run's read snapshot monotonically upon CAS commit so subsequent
        cycles see updated memory while stale in-flight dispatches fail closed.
        """
        from automation_studio.strategy_candidate_episode import (
            attribute_candidate_dispatch_episode,
        )

        if self._commit_authorized is not True:
            self._checkpoint_failed_total += 1
            receipt = {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": False,
                "committed": False,
                "checkpoint_commit": True,
                "episode_id": _stable_text(orchestrator_episode_id),
                "error_code": "STRATEGY_COMMIT_NOT_AUTHORIZED",
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
            }
            self._checkpoint_commit_receipts.append(deepcopy(receipt))
            return StrategyEpisodeCommitResult(
                False,
                commit_receipt=receipt,
                error_code="STRATEGY_COMMIT_NOT_AUTHORIZED",
                detail="strategy memory checkpoint commit is not authorized for this run",
            )
        if interrupted:
            return StrategyEpisodeCommitResult(
                False,
                error_code="STRATEGY_EPISODE_INTERRUPTED",
                detail="interrupted run cannot checkpoint-commit an episode",
            )
        normalized_verdict = _stable_text(verdict).upper()
        if normalized_verdict not in {"VERIFIED", "REJECTED"}:
            return StrategyEpisodeCommitResult(
                False,
                error_code="STRATEGY_EPISODE_NOT_VERIFIED",
                detail=f"verdict={normalized_verdict or 'UNKNOWN'} is not eligible for Strategy Memory commit",
            )
        effective_policy_input = (
            dict(policy_value)
            if isinstance(policy_value, Mapping) and policy_value
            else {"schema": STRATEGY_OPTIMIZATION_POLICY_SCHEMA}
        )
        try:
            policy = normalize_strategy_optimization_policy(effective_policy_input)
        except Exception as exc:
            self._checkpoint_failed_total += 1
            return StrategyEpisodeCommitResult(
                False,
                error_code=str(exc).split(":", 1)[0],
                detail=str(exc),
            )
        attributed = attribute_candidate_dispatch_episode(
            active_intent,
            dispatch_evidence,
            run_id=_stable_text(run_id),
        )
        if not attributed.ok:
            self._checkpoint_failed_total += 1
            receipt = {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": False,
                "committed": False,
                "checkpoint_commit": True,
                "episode_id": _stable_text(orchestrator_episode_id),
                "error_code": attributed.error_code,
                "detail": attributed.detail,
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
            }
            self._checkpoint_commit_receipts.append(deepcopy(receipt))
            return StrategyEpisodeCommitResult(
                False,
                commit_receipt=receipt,
                error_code=attributed.error_code,
                detail=attributed.detail,
            )
        attribution = deepcopy(attributed.attribution)
        if bool(self._user_correction_probe()) and policy["reject_user_correction"]:
            self._checkpoint_failed_total += 1
            return StrategyEpisodeCommitResult(
                False,
                error_code="GENERIC_STRATEGY_EPISODE_USER_CORRECTION_REJECTED",
                detail="operator correction invalidates orchestrator strategy learning attribution",
            )
        receipt_obj = (
            dispatch_evidence.get("dispatch_receipt", {})
            if isinstance(dispatch_evidence, Mapping)
            else {}
        )
        semantic_obj = (
            receipt_obj.get("payload", {}).get("semantic_action_result", {})
            if isinstance(receipt_obj, Mapping)
            else {}
        )
        proof_obj = (
            semantic_obj.get("causal_verification", {})
            if isinstance(semantic_obj, Mapping)
            else {}
        )
        causal_evidence_ref = _stable_text(proof_obj.get("evidence_ref"))
        if not causal_evidence_ref:
            self._checkpoint_failed_total += 1
            return StrategyEpisodeCommitResult(
                False,
                error_code="ORCHESTRATOR_EPISODE_CAUSAL_PROOF_REQUIRED",
                detail="checkpoint commit requires a verified causal_verification evidence_ref",
            )
        try:
            snapshot_revision = _strict_revision(
                attribution.get("strategy_snapshot_revision"),
                field="GENERIC_STRATEGY_EPISODE_SNAPSHOT_REVISION",
            )
            if self._run_snapshot is None:
                return StrategyEpisodeCommitResult(
                    False,
                    error_code="GENERIC_STRATEGY_RUN_SNAPSHOT_REQUIRED",
                    detail="checkpoint commit requires an active run immutable snapshot",
                )
            active_revision = _strict_revision(
                self._run_snapshot.get("revision"),
                field="STRATEGY_RUN_SNAPSHOT_REVISION",
            )
            active_hash = _stable_text(self._run_snapshot.get("snapshot_hash"))
        except StrategyMemoryContractError as exc:
            self._checkpoint_failed_total += 1
            return StrategyEpisodeCommitResult(False, error_code=str(exc), detail=str(exc))

        deterministic_episode_id = _sha256(
            "strategy.orchestrator.episode",
            {
                "run_id": _stable_text(run_id),
                "episode_kind": _stable_text(episode_kind),
                "orchestrator_episode_id": _stable_text(orchestrator_episode_id),
                "candidate_id": attribution.get("candidate_id", ""),
                "arbitration_revision": attribution.get("arbitration_revision", ""),
                "dispatch_id": attribution.get("dispatch_id", ""),
                "dispatch_receipt_id": attribution.get("dispatch_receipt_id", ""),
                "causal_evidence_ref": causal_evidence_ref,
            },
        )
        strategy_id = _stable_text(attribution.get("strategy_id"))
        causal_key = (strategy_id, causal_evidence_ref)
        prior_episode_for_causal = self._checkpoint_causal_keys.get(causal_key)
        if prior_episode_for_causal and prior_episode_for_causal != deterministic_episode_id:
            self._checkpoint_failed_total += 1
            receipt = {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": False,
                "committed": False,
                "checkpoint_commit": True,
                "episode_id": deterministic_episode_id,
                "error_code": "STRATEGY_DUPLICATE_CAUSAL_EVIDENCE_REJECTED",
                "detail": "same causal evidence cannot credit the same strategy twice across Handoff and Stage Cycle layers",
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
            }
            self._checkpoint_commit_receipts.append(deepcopy(receipt))
            return StrategyEpisodeCommitResult(
                False,
                commit_receipt=receipt,
                error_code="STRATEGY_DUPLICATE_CAUSAL_EVIDENCE_REJECTED",
                detail=receipt["detail"],
            )

        now_ns = int(self._clock_ns())
        effective_duration_ms = (
            max(0, int(duration_ms))
            if duration_ms is not None
            else max(0, int(attribution.get("duration_ms", 0) or 0))
        )
        episode_payload = {
            "schema": STRATEGY_EPISODE_SCHEMA,
            "episode_kind": _stable_text(episode_kind) or "orchestrator_episode",
            "episode_id": deterministic_episode_id,
            "orchestrator_episode_id": _stable_text(orchestrator_episode_id),
            "causal_evidence_ref": causal_evidence_ref,
            "run_id": _stable_text(run_id),
            "invocation_id": _stable_text(invocation_id),
            "node_id": _stable_text(node_id),
            "memory_scope_id": attribution.get("memory_scope_id", ""),
            "strategy_set_revision": attribution.get("strategy_set_revision", ""),
            "strategy_id": strategy_id,
            "candidate_id": attribution.get("candidate_id", ""),
            "active_intent_id": attribution.get("active_intent_id", ""),
            "intent_kind": attribution.get("intent_kind", ""),
            "arbitration_revision": attribution.get("arbitration_revision", ""),
            "scene_identity": deepcopy(attribution.get("scene_identity", {})),
            "source_evidence_ids": list(attribution.get("source_evidence_ids", []) or []),
            "base_utility": int(attribution.get("base_utility", 0) or 0),
            "memory_utility_delta": int(attribution.get("memory_utility_delta", 0) or 0),
            "effective_utility": int(attribution.get("effective_utility", 0) or 0),
            "utility_provenance": deepcopy(attribution.get("utility_provenance", {})),
            "strategy_snapshot_hash": attribution.get("strategy_snapshot_hash", ""),
            "dispatch_id": attribution.get("dispatch_id", ""),
            "dispatch_receipt_id": attribution.get("dispatch_receipt_id", ""),
            "dispatch_status": attribution.get("dispatch_status", ""),
            "goal_id": attribution.get("goal_id", ""),
            "binding_id": attribution.get("binding_id", ""),
            "executor_ref": attribution.get("executor_ref", ""),
            "dispatch_issued": True,
            "downstream_admitted": True,
            "binding_verified": False,
            "binding_consumed": False,
            "stable_window_ms": 0,
            "minimum_stable_window_ms": 0,
            "user_correction_detected": False,
            "immediate_target_loss": False,
            "duration_ms": effective_duration_ms,
            "success": bool(normalized_verdict == "VERIFIED"),
            "verified": True,
            "outcome": "success" if normalized_verdict == "VERIFIED" else "verified_failure",
            "completed_at_ns": now_ns,
            "snapshot_revision": snapshot_revision,
            "generic_attribution": deepcopy(attribution),
            "checkpoint_commit": True,
        }
        corridor = receipt_obj.get("payload", {}).get("corridor_displacement")
        partition = attribution.get("utility_provenance", {}).get("resolved_partition", {})
        if (
            normalized_verdict == "VERIFIED" and isinstance(corridor, Mapping)
            and set(partition) == {"scene_id", "layout_id", "room_cell", "next_direction"}
            and all(partition[name] == corridor.get(name) for name in ("layout_id", "room_cell", "next_direction"))
        ):
            episode_payload["corridor_displacement"] = {**corridor, "scene_id": partition["scene_id"]}
        stall = receipt_obj.get("payload", {}).get("corridor_stall")
        if (
            normalized_verdict == "VERIFIED" and isinstance(stall, Mapping)
            and set(partition) == {"scene_id", "layout_id", "room_cell", "next_direction"}
        ):
            episode_payload["corridor_stall"] = dict(stall)
        episode_receipt = {
            "schema": STRATEGY_EPISODE_RECEIPT_SCHEMA,
            "receipt_id": _sha256("strategy.episode.receipt", {k: v for k, v in episode_payload.items() if k != "completed_at_ns"}),
            "episode_id": deterministic_episode_id,
            "episode_kind": episode_payload["episode_kind"],
            "verified": True,
            "success": bool(episode_payload["success"]),
            "outcome": episode_payload["outcome"],
            "memory_scope_id": episode_payload["memory_scope_id"],
            "strategy_set_revision": episode_payload["strategy_set_revision"],
            "strategy_id": strategy_id,
            "candidate_id": episode_payload["candidate_id"],
            "active_intent_id": episode_payload["active_intent_id"],
            "arbitration_revision": episode_payload["arbitration_revision"],
            "dispatch_id": episode_payload["dispatch_id"],
            "dispatch_receipt_id": episode_payload["dispatch_receipt_id"],
            "dispatch_status": episode_payload["dispatch_status"],
            "snapshot_revision": snapshot_revision,
            "strategy_snapshot_hash": episode_payload["strategy_snapshot_hash"],
            "causal_evidence_ref": causal_evidence_ref,
            "checkpoint_commit": True,
            "terminal_phase": False,
        }

        # Check snapshot lineage: allow exact idempotent replay via Store, fail closed on stale in-flight snapshot
        snapshot_matches_active = (
            snapshot_revision == active_revision
            and bool(active_hash)
            and _stable_text(attribution.get("strategy_snapshot_hash")) == active_hash
        )
        if not snapshot_matches_active:
            # Only an exact already-committed idempotent replay may pass when active snapshot has moved on.
            cas_start = time.perf_counter()
            replay_receipt = self._memory.compare_and_swap_commit(
                episode_payload,
                expected_revision=snapshot_revision,
                max_history_per_signature=int(policy["max_history_per_signature"]),
                optimization_policy=policy,
                replay_only=True,
            )
            cas_elapsed_ms = round((time.perf_counter() - cas_start) * 1000.0, 3)
            if replay_receipt.get("idempotent") is True and replay_receipt.get("ok") is True:
                final_receipt = {
                    **deepcopy(replay_receipt),
                    "checkpoint_commit": True,
                    "cas_duration_ms": cas_elapsed_ms,
                }
                self._checkpoint_idempotent_total += 1
                self._checkpoint_commit_receipts.append(deepcopy(final_receipt))
                return StrategyEpisodeCommitResult(
                    True,
                    episode_receipt=episode_receipt,
                    commit_receipt=final_receipt,
                    detail="idempotent replay of already-committed orchestrator episode",
                )
            self._checkpoint_failed_total += 1
            stale_code = (
                "STRATEGY_STALE_INFLIGHT_SNAPSHOT_REJECTED"
                if snapshot_revision < active_revision
                else "STRATEGY_RUN_SNAPSHOT_HASH_MISMATCH"
            )
            stale_receipt = {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": False,
                "committed": False,
                "checkpoint_commit": True,
                "episode_id": deterministic_episode_id,
                "expected_revision": snapshot_revision,
                "observed_revision": active_revision,
                "error_code": stale_code,
                "detail": f"episode snapshot revision {snapshot_revision} does not match active run snapshot {active_revision}",
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
            }
            self._checkpoint_commit_receipts.append(deepcopy(stale_receipt))
            return StrategyEpisodeCommitResult(
                False,
                episode_receipt=episode_receipt,
                commit_receipt=stale_receipt,
                error_code=stale_code,
                detail=stale_receipt["detail"],
            )

        cas_start = time.perf_counter()
        commit_receipt = self._memory.compare_and_swap_commit(
            episode_payload,
            expected_revision=active_revision,
            max_history_per_signature=int(policy["max_history_per_signature"]),
            optimization_policy=policy,
        )
        cas_elapsed_ms = round((time.perf_counter() - cas_start) * 1000.0, 3)
        commit_receipt = {
            **deepcopy(commit_receipt),
            "checkpoint_commit": True,
            "terminal_pending": False,
            "cas_duration_ms": cas_elapsed_ms,
        }
        is_idempotent = commit_receipt.get("idempotent") is True
        ok = bool(commit_receipt.get("ok") is True and (commit_receipt.get("committed") is True or is_idempotent))
        if ok:
            if is_idempotent:
                self._checkpoint_idempotent_total += 1
            else:
                self._checkpoint_committed_total += 1
                self._checkpoint_causal_keys[causal_key] = deterministic_episode_id
                while len(self._checkpoint_causal_keys) > self._checkpoint_history_limit:
                    self._checkpoint_causal_keys.popitem(last=False)
                new_snapshot = self._memory.immutable_snapshot()
                self._run_snapshot = new_snapshot
                if callable(self._on_snapshot_advanced):
                    self._on_snapshot_advanced(deepcopy(new_snapshot))
                commit_receipt["advanced_snapshot_revision"] = int(new_snapshot.get("revision", 0) or 0)
                commit_receipt["advanced_snapshot_hash"] = _stable_text(new_snapshot.get("snapshot_hash"))
        else:
            self._checkpoint_failed_total += 1
        self._checkpoint_commit_receipts.append(deepcopy(commit_receipt))
        return StrategyEpisodeCommitResult(
            ok,
            episode_receipt=episode_receipt,
            commit_receipt=commit_receipt,
            error_code="" if ok else str(commit_receipt.get("error_code", "STRATEGY_MEMORY_COMMIT_FAILED")),
            detail=(
                f"orchestrator episode checkpoint committed at revision {commit_receipt.get('committed_revision')}"
                if ok and not is_idempotent
                else "idempotent replay of already-committed orchestrator episode"
                if ok and is_idempotent
                else str(commit_receipt.get("error_code", "STRATEGY_MEMORY_COMMIT_FAILED"))
            ),
        )

    def checkpoint_commit_summary(self) -> dict[str, Any]:
        return {
            "committed_total": self._checkpoint_committed_total,
            "idempotent_total": self._checkpoint_idempotent_total,
            "failed_total": self._checkpoint_failed_total,
            "retained_receipts": len(self._checkpoint_commit_receipts),
            "omitted_receipts": int(self._checkpoint_commit_receipts.retention()["omitted"]),
            "active_snapshot_revision": int(self._run_snapshot.get("revision", 0) or 0)
            if isinstance(self._run_snapshot, dict)
            else 0,
            "receipts": [deepcopy(item) for item in self._checkpoint_commit_receipts],
        }

    def finalize_run_terminal(self, run_succeeded: bool, *,
        terminal_evidence: Mapping[str, Any] | None = None, run_control: Any = None,
        canonical_result: Any = None, canonical_project: Any = None, commit_authorized: bool = True) -> dict[str, Any]:
        """Consume canonical Result/cleanup after execution; a bool is insufficient."""
        from automation_studio.action_effect_verification import terminal_receipt_truth, canonical_result_verification
        from automation_studio.runtime_plan.runner import RuntimeRunResult
        terminal_evidence = deepcopy(dict(terminal_evidence or {}))
        truth = terminal_receipt_truth(terminal_evidence)
        producer_matches = False
        if isinstance(canonical_result, RuntimeRunResult) and canonical_result.run_id == terminal_evidence.get("run_id"):
            projected = canonical_result_verification(canonical_result,
                run_id=canonical_result.run_id, project=canonical_project)
            claimed = terminal_evidence.get("semantic_verification") or {}
            producer_matches = (claimed.get("state"), claimed.get("goal_id"), claimed.get("causal_verification")) == (
                projected[0], projected[1], projected[5])
        def binding_attributable(item):
            # Binding consumption is a logical service effect, not a physical
            # SceneState effect or a capability-promotion receipt. Revalidate its
            # exact staged facts against the actual canonical Result. A dispatch
            # or input-bearing run must still satisfy the causal action contract.
            if (not producer_matches or not isinstance(canonical_result, RuntimeRunResult)
                    or canonical_result.input_results or canonical_result.goal_dispatch_results
                    or canonical_result.controller_task_results):
                return False
            facts = item.get("binding_facts", {})
            consumption = facts.get("target_consumption_receipts", {})
            episode = item["episode"]
            if (not facts or episode.get("run_id") != canonical_result.run_id
                    or consumption.get("run_id") != canonical_result.run_id
                    or consumption.get("downstream_admitted") is not True
                    or not consumption.get("receipt_id")
                    or consumption.get("binding_id") != episode.get("binding_id")):
                return False
            for section, fact in facts.items():
                if fact and fact not in getattr(canonical_result, section, ()):
                    return False
            return bool(episode.get("verified") is True
                and facts["resolved_target_bindings"].get("strategy_id") == episode.get("strategy_id")
                and facts["target_ready_receipts"].get("target_ready") is True
                and facts["target_health_snapshots"].get("healthy") is True)

        def attributable(item):
            episode = item["episode"]
            if binding_attributable(item):
                return True
            verification = terminal_evidence.get("semantic_verification") or {}
            proof = verification.get("causal_verification") or {}
            return bool(episode.get("run_id") == terminal_evidence.get("run_id")
                and episode.get("goal_id") and episode["goal_id"] == verification.get("goal_id")
                and episode.get("dispatch_id") == proof.get("action_id")
                and truth["effect_state"] == ("VERIFIED" if episode.get("success") is True else "REJECTED"))
        run_succeeded = bool(run_succeeded and producer_matches and canonical_result.ok
            and truth["execution_succeeded"] and truth["body_clean"]
            and run_control is not None and run_control.run_id == terminal_evidence.get("run_id"))
        if not self._defer_until_run_terminal:
            return {"ok": True, "mode": "immediate", "final_receipts": []}
        pending = list(self._pending)
        self._pending.clear()
        if not pending:
            return {
                "ok": True,
                "mode": "terminal",
                "final_receipts": [],
                "aborted": not run_succeeded,
                "checkpoint_commits": self.checkpoint_commit_summary(),
            }
        if commit_authorized is not True or self._commit_authorized is not True:
            return {"ok": True, "mode": "terminal", "aborted": True,
                "final_receipts": [{**deepcopy(item["staged_receipt"]), "ok": False, "committed": False,
                    "staged": False, "terminal_pending": False,
                    "error_code": "STRATEGY_COMMIT_NOT_AUTHORIZED"} for item in pending]}
        if not run_succeeded or not all(attributable(item) for item in pending):
            return {
                "ok": True, "mode": "terminal", "aborted": True,
                "final_receipts": [{
                    **deepcopy(item["staged_receipt"]),
                    "ok": False, "committed": False, "staged": False,
                    "terminal_pending": False, "aborted_by_run_terminal": True,
                    "error_code": "STRATEGY_COMMIT_ABORTED_BY_RUN_FAILURE",
                } for item in pending],
            }
        final_receipts: list[dict[str, Any]] = []
        for item in pending:
            consumed_at_ns = int(item.get("consumed_at_ns", 0) or 0)
            minimum_ms = int(item["policy"].get("minimum_stable_window_ms", 0) or 0)
            if consumed_at_ns and minimum_ms > 0:
                elapsed_ms = max(0, int((int(self._clock_ns()) - consumed_at_ns) / 1_000_000))
                remaining_ms = max(0, minimum_ms - elapsed_ms)
                if remaining_ms:
                    time.sleep(remaining_ms / 1000.0)
                item["episode"]["stable_window_ms"] = max(
                    minimum_ms,
                    int((int(self._clock_ns()) - consumed_at_ns) / 1_000_000),
                )
            current_control = run_control.snapshot()
            terminal_evidence["terminal_control"] = {
                **terminal_evidence["terminal_control"],
                **{key: current_control[key] for key in ("state", "terminal", "cancel_requested", "stop_requested")},
            }
            truth = terminal_receipt_truth(terminal_evidence)
            if not truth["execution_succeeded"] or not truth["body_clean"] or not attributable(item):
                final_receipts.append({**deepcopy(item["staged_receipt"]), "ok": False,
                    "committed": False, "terminal_pending": False, "aborted_by_run_terminal": True,
                    "error_code": "STRATEGY_COMMIT_ABORTED_BY_RUN_FAILURE"})
                continue
            if binding_attributable(item):
                item["episode"]["verification_domain"] = "canonical_binding_consumption"
                item["episode"]["causal_scene_effect_verified"] = False
                item["episode"]["capability_promotion_eligible"] = False
            item["episode"]["canonical_terminal_evidence"] = deepcopy(terminal_evidence)
            receipt = self._memory.compare_and_swap_commit(
                item["episode"],
                expected_revision=_strict_revision(
                    item.get("expected_revision"),
                    field="STRATEGY_STAGED_EXPECTED_REVISION",
                ),
                max_history_per_signature=int(item["policy"]["max_history_per_signature"]),
                optimization_policy=item["policy"],
            )
            receipt = dict(receipt)
            receipt["staged_commit_id"] = item["staged_receipt"].get("commit_id", "")
            receipt["terminal_pending"] = False
            final_receipts.append(receipt)
        return {
            "ok": all(bool(item.get("ok") and item.get("committed")) for item in final_receipts),
            "mode": "terminal", "aborted": False, "final_receipts": final_receipts,
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "strategy_episode_commit_service_snapshot_v0_1",
            "host_owned": True,
            "terminal_commit_only": True,
            "runner_write_enabled": False,
            "blueprint_mutation_enabled": False,
            "episode_count": len(self._episodes),
            "episodes": [deepcopy(item) for item in self._episodes],
            "results": [deepcopy(item) for item in self._results],
        }


def confirm_strategy_memory_commit(
    episode_receipt: dict[str, Any],
    commit_receipt: dict[str, Any],
) -> StrategyMemoryConfirmationResult:
    if not isinstance(episode_receipt, dict) or episode_receipt.get("schema") != STRATEGY_EPISODE_RECEIPT_SCHEMA:
        return StrategyMemoryConfirmationResult(False, error_code="STRATEGY_EPISODE_RECEIPT_INVALID", detail="typed StrategyEpisodeReceipt required")
    if not isinstance(commit_receipt, dict) or commit_receipt.get("schema") != STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA:
        return StrategyMemoryConfirmationResult(False, error_code="STRATEGY_MEMORY_COMMIT_RECEIPT_INVALID", detail="typed StrategyMemoryCommitReceipt required")
    episode_id = _stable_text(episode_receipt.get("episode_id"))
    if not episode_id or episode_id != _stable_text(commit_receipt.get("episode_id")):
        return StrategyMemoryConfirmationResult(False, error_code="STRATEGY_MEMORY_CONFIRMATION_EPISODE_MISMATCH", detail="episode/commit identity mismatch")
    staged = bool(commit_receipt.get("staged") is True and commit_receipt.get("terminal_pending") is True)
    if episode_receipt.get("verified") is not True or (commit_receipt.get("committed") is not True and not staged):
        return StrategyMemoryConfirmationResult(False, error_code="STRATEGY_MEMORY_CONFIRMATION_NOT_COMMITTED", detail="verified episode and committed or terminal-staged receipt required")
    return StrategyMemoryConfirmationResult(
        True,
        episode_id=episode_id,
        commit_id=_stable_text(commit_receipt.get("commit_id")),
        committed_revision=int(commit_receipt.get("committed_revision", 0) or 0),
        detail="verified strategy episode commit confirmed",
    )


def build_seed_episode(
    request_value: Any,
    *,
    strategy_id: str,
    success: bool,
    duration_ms: int,
    environment_identity: str = "environment.p6a.synthetic",
    sequence: int = 1,
) -> dict[str, Any]:
    request = deepcopy(request_value)
    request.setdefault("constraints", {})["environment_identity"] = environment_identity
    goal_signature = build_goal_signature(request)
    environment_signature = build_environment_context_signature(request)
    return {
        "schema": STRATEGY_EPISODE_SCHEMA,
        "episode_id": _sha256(
            "strategy.seed.episode",
            {
                "strategy_id": strategy_id,
                "success": success,
                "duration_ms": duration_ms,
                "sequence": sequence,
                "goal_signature_id": goal_signature["goal_signature_id"],
            },
        ),
        "goal_signature_id": goal_signature["goal_signature_id"],
        "environment_context_signature_id": environment_signature[
            "environment_context_signature_id"
        ],
        "strategy_id": _stable_text(strategy_id),
        "binding_verified": True,
        "downstream_admitted": bool(success),
        "binding_consumed": bool(success),
        "stable_window_ms": 500,
        "minimum_stable_window_ms": 100,
        "user_correction_detected": False,
        "immediate_target_loss": not bool(success),
        "duration_ms": max(0, int(duration_ms)),
        "success": bool(success),
        "verified": True,
        "completed_at_ns": int(sequence),
        "snapshot_revision": -1,
    }


__all__ = [
    "ENVIRONMENT_CONTEXT_SIGNATURE_SCHEMA",
    "GOAL_SIGNATURE_SCHEMA",
    "STRATEGY_OPTIMIZATION_POLICY_SCHEMA",
    "STRATEGY_MEMORY_SNAPSHOT_SCHEMA",
    "STRATEGY_SELECTION_RECEIPT_SCHEMA",
    "STRATEGY_EPISODE_SCHEMA",
    "STRATEGY_EPISODE_RECEIPT_SCHEMA",
    "STRATEGY_PERFORMANCE_SCHEMA",
    "STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA",
    "STRATEGY_MEMORY_CONFIRMATION_SCHEMA",
    "BANDIT_EPISODE_KIND",
    "PORTFOLIO_ARCHIVE_EPISODE_KIND",
    "VERIFIED_STRATEGY_MEMORY_SCHEMA",
    "VERIFIED_STRATEGY_MEMORY_CONTRACT",
    "StrategyMemoryContractError",
    "StrategySelectionResult",
    "StrategyEpisodeCommitResult",
    "StrategyMemoryConfirmationResult",
    "VerifiedStrategyMemoryStore",
    "StrategySelectionService",
    "StrategyEpisodeCommitService",
    "normalize_strategy_optimization_policy",
    "build_goal_signature",
    "build_environment_context_signature",
    "build_seed_episode",
    "confirm_strategy_memory_commit",
    "resolve_successful_durations_ms",
]
