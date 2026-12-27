from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import shutil
import time

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Resource,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.behavior_profile import BehaviorProfile
from automation_studio.declarative_candidate_evaluator import (
    evaluate_declarative_candidate_rules,
)
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.services.window_service import RectInfo
from automation_studio.strategy_decision_projection import (
    StrategyDecisionContractError,
    StrategyUtilityProjectionService,
    derive_partitioned_memory_scope_id,
    normalize_strategy_utility_projection_policy,
)
from automation_studio.strategy_memory import (
    STRATEGY_EPISODE_SCHEMA,
    STRATEGY_PERFORMANCE_SCHEMA,
    VerifiedStrategyMemoryStore,
)
from automation_studio.strategy_memory_repository import (
    DURABLE_STRATEGY_STATE_CONTRACT,
    DURABLE_STRATEGY_STATE_SCHEMA,
    DurableStrategyRepository,
    _state_hash,
)
from tests.test_a2_orchestrator_parameterized_strategy_selection import (
    _standard_opt_policy_params,
)
from tests.test_scoped_watcher_handoff import (
    PanelPixels,
    recording_services,
    watched_project,
)
from tests.test_task_flow_timed_directional_action import isolated_inputs

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "a3_peer_calibration_and_quality_projection",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _make_a3_behavior_and_stack(
    *,
    scope: str,
    set_rev: str,
    profile_id: str,
    stack_id: str,
    strategy_a: tuple[str, int, dict],
    strategy_b: tuple[str, int, dict],
    min_verified_episodes: int = 2,
    evidence_saturation_episodes: int = 2,
    max_abs_delta: int = 25,
    max_efficiency_delta: int = 12,
    state_bias: int = 5,
    enable_peer_calibration: bool = True,
    enable_duration_efficiency: bool = True,
    efficiency_deadband_ratio: float = 0.10,
    partition_keys: list[str] | None = None,
    phase_scope: dict | None = None,
) -> tuple[BlueprintV2Resource, BlueprintV2Resource]:
    strat_a_id, util_a, ctrl_a = strategy_a
    strat_b_id, util_b, ctrl_b = strategy_b
    approved = [strat_a_id, strat_b_id]
    policy_id = f"strategy.utility.{profile_id}"
    utility_policy = {
        "policy_id": policy_id,
        "max_abs_delta": max_abs_delta,
        "min_verified_episodes": min_verified_episodes,
        "evidence_saturation_episodes": evidence_saturation_episodes,
        "state_bias": state_bias,
        "enable_peer_calibration": enable_peer_calibration,
        "enable_duration_efficiency": enable_duration_efficiency,
        "max_efficiency_delta": max_efficiency_delta,
        "min_efficiency_reliability_floor": 0.75,
        "efficiency_deadband_ratio": efficiency_deadband_ratio,
    }
    ctx_base = {
        "schema": "strategy_decision_context_v0_1",
        "memory_scope_id": scope,
        "strategy_set_revision": set_rev,
        "approved_strategy_ids": approved,
        "scope_source": {
            "kind": "saved_blueprint",
            "source_id": profile_id,
            "revision": "1",
        },
    }
    if partition_keys:
        ctx_base["partition_keys"] = list(partition_keys)
    beh = BlueprintV2Resource(
        id=profile_id,
        resource_type="behavior_profile",
        name=f"BehaviorProfile {profile_id}",
        value={
            "schema_version": "behavior_profile_v0_1",
            "profile_id": profile_id,
            "display_name": f"BehaviorProfile {profile_id}",
            "scope": dict(phase_scope or {}),
            "default_candidate_ttl_ms": 60_000,
            "candidate_rules": [
                {
                    "rule_id": strat_a_id,
                    "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "custom",
                        "semantic_kind": "navigation",
                        "priority": 30,
                        "utility": util_a,
                        "dedupe_key": f"stage:{strat_a_id}",
                        "payload": {"controller_params": deepcopy(ctrl_a)},
                        "strategy_decision_context": {**ctx_base, "strategy_id": strat_a_id},
                        "strategy_utility_policy": dict(utility_policy),
                    },
                },
                {
                    "rule_id": strat_b_id,
                    "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "custom",
                        "semantic_kind": "navigation",
                        "priority": 30,
                        "utility": util_b,
                        "dedupe_key": f"stage:{strat_b_id}",
                        "payload": {"controller_params": deepcopy(ctrl_b)},
                        "strategy_decision_context": {**ctx_base, "strategy_id": strat_b_id},
                        "strategy_utility_policy": dict(utility_policy),
                    },
                },
            ],
        },
    )
    stk = BlueprintV2Resource(
        id=stack_id,
        resource_type="decision_profile_stack",
        name=f"DecisionProfileStack {stack_id}",
        value={
            "schema_version": "decision_profile_stack_v0_1",
            "stack_id": stack_id,
            "display_name": f"DecisionProfileStack {stack_id}",
            "scope": dict(phase_scope or {}),
            "selection_mode": "most_specific_per_kind",
            "profile_bindings": [
                {
                    "binding_id": f"binding:{profile_id}",
                    "profile_kind": "behavior_profile",
                    "profile_resource_id": profile_id,
                    "scope": dict(phase_scope or {}),
                    "priority": 10,
                    "enabled": True,
                }
            ],
        },
    )
    return beh, stk


def _generic_episode(
    *,
    episode_id: str,
    scope: str,
    set_rev: str,
    strategy_id: str,
    success: bool,
    duration_ms: int,
    completed_at_ns: int,
) -> dict:
    return {
        "schema": STRATEGY_EPISODE_SCHEMA,
        "episode_id": episode_id,
        "memory_scope_id": scope,
        "strategy_set_revision": set_rev,
        "strategy_id": strategy_id,
        "binding_verified": True,
        "downstream_admitted": bool(success),
        "binding_consumed": bool(success),
        "stable_window_ms": 0,
        "minimum_stable_window_ms": 0,
        "user_correction_detected": False,
        "immediate_target_loss": not bool(success),
        "dispatch_issued": True,
        "duration_ms": int(duration_ms),
        "success": bool(success),
        "verified": True,
        "completed_at_ns": int(completed_at_ns),
        "snapshot_revision": 0,
    }


def _fresh_scene(scene_context: dict | None = None, *, now_ms: int = 10_000) -> dict:
    return {
        "schema_version": "scene_state_v0_1",
        "scene_id": "farm",
        "phase_id": "farm",
        "scene_context": dict(scene_context or {"phase_id": "farm"}),
        "frame_id": "frame-1",
        "coordinate_space": "client_norm",
        "fresh": True,
        "observed_at_ms": now_ms,
        "max_age_ms": 5000,
        "expires_at_ms": now_ms + 5000,
        "facts": {"orchestrator_stage_ready": True, "phase_id": "farm"},
        "entities": [],
    }


def test_bounded_parameter_search_calibration_demotes_and_restarts_by_role(tmp_path):
    baseline = {
        "rule_id": "equal",
        "candidate": {
            "intent_kind": "combat",
            "payload": {"action_pool_params": {"weight_overrides": {"1": 10, "6": 10}}},
            "strategy_decision_context": {
                "memory_scope_id": "g3-test",
                "strategy_id": "equal",
                "strategy_set_revision": "pool-v1",
                "approved_strategy_ids": ["equal"],
                "scope_source": {"kind": "saved_blueprint", "source_id": "pool"},
                "partition_keys": ["scene_id", "role_slot"],
            },
        },
        "parameter_search": {
            "max_variants": 2, "min_trials": 2,
            "domains": {
                "action_pool_params.weight_overrides.1": {"min": 10, "max": 80, "step": 70},
                "action_pool_params.weight_overrides.6": {"choices": [10, 80]},
            },
        },
    }
    rules = list(BehaviorProfile.from_dict({"profile_id": "bounded", "candidate_rules": [baseline]}).candidate_rules)
    invalid = deepcopy(baseline)
    invalid["parameter_search"]["domains"] = {"action_pool_params.key": {"choices": ["escape"]}}
    with pytest.raises(ValueError, match="G3_PARAMETER_SEARCH_PATH_UNSUPPORTED"):
        BehaviorProfile.from_dict({"profile_id": "invalid", "candidate_rules": [invalid]})

    repo = DurableStrategyRepository(tmp_path / "strategy.json")
    store = VerifiedStrategyMemoryStore(durable_repository=repo)

    def select(role, scene="trial", memory=store):
        projector = StrategyUtilityProjectionService(memory.immutable_snapshot())
        result = evaluate_declarative_candidate_rules(
            _fresh_scene({"scene_id": scene, "role_slot": role}), rules,
            now_ms=10_000, strategy_utility_projector=projector.project,
            require_strategy_projection=True,
        )
        assert result.ok and len(result.candidates) == 1
        return result.candidates[0]

    for role, winning_key in (("scout", "6"), ("vanguard", "1")):
        for trial in range(6):
            candidate = select(role)
            weights = candidate.payload["action_pool_params"]["weight_overrides"]
            expected = {"1": 10, "6": 10}
            if trial >= 2:
                expected["1" if trial < 4 else "6"] = 80
            assert weights == expected
            won = weights[winning_key] == 80
            duration = 650 if won else 1400 if trial >= 2 else 1000
            episode = _generic_episode(
                episode_id=f"{role}-{trial}", scope=candidate.memory_scope_id,
                set_rev=candidate.strategy_set_revision, strategy_id=candidate.strategy_id,
                # Scout's losing arm is slower. Vanguard's losing arm fails twice.
                success=trial < 2 or won or role == "scout", duration_ms=duration, completed_at_ns=trial,
            )
            episode.update(checkpoint_commit=True, utility_provenance=candidate.utility_provenance)
            receipt = store.compare_and_swap_commit(
                episode, expected_revision=candidate.strategy_snapshot_revision, max_history_per_signature=16,
            )
            assert receipt["committed"], receipt
        winner = select(role)
        assessment = winner.utility_provenance["bounded_parameter_search"]
        assert assessment["selection_reason"] == "promoted_variant"
        assert assessment["baseline_success_p50_ms"] == 1000
        assert {row["state"] for row in assessment["variants"].values()} == {"promoted", "demoted"}

    cold = VerifiedStrategyMemoryStore(durable_repository=DurableStrategyRepository(repo.path))
    for role, key in (("scout", "6"), ("vanguard", "1")):
        candidate = select(role, memory=cold)
        assert candidate.payload["action_pool_params"]["weight_overrides"][key] == 80
        assert candidate.strategy_snapshot_revision == 12 and candidate.calibration_deficit == 0
    assert select("scout", scene="elsewhere", memory=cold).strategy_id == "equal"


# ---------------------------------------------------------------------------
# Gate G1: Pre-A-3 Legacy Persisted Strategy Memory Compatibility
# ---------------------------------------------------------------------------


def test_a3_g1_legacy_pre_a3_memory_load_and_hash_compatibility(tmp_path):
    """Pre-A-3 durable JSON without `successful_durations_ms` loads cleanly with
    exact state_hash verification, separates success vs failure durations in
    read-only immutable_snapshot(), and commits revision+1 cleanly via CAS.
    """
    scope = "saved_blueprint:dnf_abyss_orchestrator_a2_trial:v1"
    set_rev = "a2-dnf-trial:v1"
    key_a = f"generic|{scope}|{set_rev}|abyss_short_walk_hold"
    key_b = f"generic|{scope}|{set_rev}|abyss_double_tap_sprint"
    key_c = f"generic|{scope}|{set_rev}|abyss_mixed_probe"

    legacy_episodes = [
        _generic_episode(episode_id="ep_a1", scope=scope, set_rev=set_rev, strategy_id="abyss_short_walk_hold", success=False, duration_ms=1840, completed_at_ns=1),
        _generic_episode(episode_id="ep_a2", scope=scope, set_rev=set_rev, strategy_id="abyss_short_walk_hold", success=False, duration_ms=1840, completed_at_ns=2),
        _generic_episode(episode_id="ep_b1", scope=scope, set_rev=set_rev, strategy_id="abyss_double_tap_sprint", success=True, duration_ms=4421, completed_at_ns=3),
        _generic_episode(episode_id="ep_b2", scope=scope, set_rev=set_rev, strategy_id="abyss_double_tap_sprint", success=True, duration_ms=4389, completed_at_ns=4),
        _generic_episode(episode_id="ep_b3", scope=scope, set_rev=set_rev, strategy_id="abyss_double_tap_sprint", success=True, duration_ms=6172, completed_at_ns=5),
        _generic_episode(episode_id="ep_b4", scope=scope, set_rev=set_rev, strategy_id="abyss_double_tap_sprint", success=True, duration_ms=12125, completed_at_ns=6),
        _generic_episode(episode_id="ep_c1", scope=scope, set_rev=set_rev, strategy_id="abyss_mixed_probe", success=True, duration_ms=400, completed_at_ns=7),
        _generic_episode(episode_id="ep_c2", scope=scope, set_rev=set_rev, strategy_id="abyss_mixed_probe", success=False, duration_ms=90, completed_at_ns=8),
        _generic_episode(episode_id="ep_c3", scope=scope, set_rev=set_rev, strategy_id="abyss_mixed_probe", success=True, duration_ms=600, completed_at_ns=9),
    ]
    legacy_state = {
        "schema": DURABLE_STRATEGY_STATE_SCHEMA,
        "contract": DURABLE_STRATEGY_STATE_CONTRACT,
        "revision": 9,
        "episode_count": len(legacy_episodes),
        "episodes": legacy_episodes,
        "performance": [
            {
                "schema": STRATEGY_PERFORMANCE_SCHEMA,
                "performance_key": key_a,
                "memory_scope_id": scope,
                "strategy_set_revision": set_rev,
                "strategy_id": "abyss_short_walk_hold",
                "verified_successes": 0,
                "verified_failures": 2,
                "verified_episode_count": 2,
                "reliability": 0.0,
                "verified_durations_ms": [1840, 1840],
                "average_duration_ms": 1840.0,
                "p95_duration_ms": 1840.0,
                "optimization_state": "demoted",
            },
            {
                "schema": STRATEGY_PERFORMANCE_SCHEMA,
                "performance_key": key_b,
                "memory_scope_id": scope,
                "strategy_set_revision": set_rev,
                "strategy_id": "abyss_double_tap_sprint",
                "verified_successes": 4,
                "verified_failures": 0,
                "verified_episode_count": 4,
                "reliability": 1.0,
                "verified_durations_ms": [4421, 4389, 6172, 12125],
                "average_duration_ms": 6776.75,
                "p95_duration_ms": 12125.0,
                "optimization_state": "promoted",
            },
            {
                "schema": STRATEGY_PERFORMANCE_SCHEMA,
                "performance_key": key_c,
                "memory_scope_id": scope,
                "strategy_set_revision": set_rev,
                "strategy_id": "abyss_mixed_probe",
                "verified_successes": 2,
                "verified_failures": 1,
                "verified_episode_count": 3,
                "reliability": 2.0 / 3.0,
                "verified_durations_ms": [400, 90, 600],
                "average_duration_ms": 363.333,
                "p95_duration_ms": 600.0,
                "optimization_state": "neutral",
            },
        ],
        "commit_receipts": [],
    }
    legacy_state["state_hash"] = _state_hash(legacy_state)

    repo_path = tmp_path / "legacy_verified_strategy_memory_v1.json"
    repo_path.write_text(json.dumps(legacy_state, indent=2), encoding="utf-8")

    repo = DurableStrategyRepository(repo_path)
    loaded = repo.load()
    assert loaded.ok and loaded.found, loaded.detail
    assert loaded.state["revision"] == 9

    store = VerifiedStrategyMemoryStore(durable_repository=repo)
    snap = store.immutable_snapshot()
    by_sid = {row["strategy_id"]: row for row in snap["performance"]}

    # Failure-only strategy never leaks failure durations into successful_durations_ms
    assert by_sid["abyss_short_walk_hold"]["successful_durations_ms"] == []
    assert by_sid["abyss_short_walk_hold"]["success_p50_duration_ms"] == 0.0
    # Pure-success legacy strategy recovers all 4 durations accurately
    assert by_sid["abyss_double_tap_sprint"]["successful_durations_ms"] == [4421, 4389, 6172, 12125]
    assert by_sid["abyss_double_tap_sprint"]["success_p50_duration_ms"] == 5296.5
    # Mixed legacy strategy recovers ONLY verified+success durations (excludes 90ms failure!)
    assert by_sid["abyss_mixed_probe"]["successful_durations_ms"] == [400, 600]
    assert by_sid["abyss_mixed_probe"]["success_p50_duration_ms"] == 500.0

    # Disk file remained untouched by read-only snapshot; now CAS commit revision 9 -> 10
    ep_b5 = _generic_episode(
        episode_id="ep_b5",
        scope=scope,
        set_rev=set_rev,
        strategy_id="abyss_double_tap_sprint",
        success=True,
        duration_ms=4100,
        completed_at_ns=10,
    )
    receipt = store.compare_and_swap_commit(
        ep_b5,
        expected_revision=9,
        max_history_per_signature=64,
        optimization_policy=_standard_opt_policy_params("legacy_compat"),
    )
    assert receipt["ok"] and receipt["committed"]
    assert receipt["committed_revision"] == 10

    reloaded = DurableStrategyRepository(repo_path).load()
    assert reloaded.ok and reloaded.found
    assert reloaded.state["revision"] == 10
    perf_by_key = {row["performance_key"]: row for row in reloaded.state["performance"]}
    perf_b = perf_by_key[key_b]
    assert perf_b["successful_durations_ms"] == [4421, 4389, 6172, 12125, 4100]
    assert perf_b["success_p50_duration_ms"] == 4421.0


# ---------------------------------------------------------------------------
# Gate G2: Fair Bounded Peer Calibration + Hard Priority + Early-Stop Demotion
# ---------------------------------------------------------------------------


def test_a3_g2_fair_peer_calibration_large_base_gap_priority_and_early_stop():
    """Even with a 60-point base_utility gap (90 vs 30), enable_peer_calibration
    guarantees bounded interleaved trial of both approved peers without violating
    hard priority or wasting trials on an already-demoted candidate.
    """
    scope = "saved_blueprint:a3_calibration_test:v1"
    set_rev = "a3-cal:v1"
    policy = {
        "policy_id": "strategy.utility.a3_cal",
        "max_abs_delta": 25,
        "min_verified_episodes": 3,
        "evidence_saturation_episodes": 3,
        "state_bias": 5,
        "enable_peer_calibration": True,
        "enable_duration_efficiency": False,
    }
    opt_policy = _standard_opt_policy_params("strategy.utility.a3_cal")
    ctx_base = {
        "schema": "strategy_decision_context_v0_1",
        "memory_scope_id": scope,
        "strategy_set_revision": set_rev,
        "approved_strategy_ids": ["cand_a", "cand_b"],
        "scope_source": {"kind": "saved_blueprint", "source_id": "beh_cal", "revision": "1"},
    }
    rules = [
        {
            "rule_id": "rule_a",
            "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
            "candidate": {
                "candidate_id": "cand_a",
                "intent_kind": "custom",
                "semantic_kind": "navigation",
                "priority": 30,
                "utility": 90,
                "strategy_decision_context": {**ctx_base, "strategy_id": "cand_a"},
                "strategy_utility_policy": policy,
            },
        },
        {
            "rule_id": "rule_b",
            "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
            "candidate": {
                "candidate_id": "cand_b",
                "intent_kind": "custom",
                "semantic_kind": "navigation",
                "priority": 30,
                "utility": 30,
                "strategy_decision_context": {**ctx_base, "strategy_id": "cand_b"},
                "strategy_utility_policy": policy,
            },
        },
    ]

    store = VerifiedStrategyMemoryStore()
    scene = _fresh_scene()
    chosen_sequence: list[str] = []
    for step in range(6):
        projector = StrategyUtilityProjectionService(store.immutable_snapshot())
        eval_res = evaluate_declarative_candidate_rules(
            scene,
            rules,
            now_ms=10_000 + step * 100,
            strategy_utility_projector=projector.project,
            require_strategy_projection=True,
        )
        assert eval_res.ok and len(eval_res.candidates) == 2
        arb = arbitrate_intent_candidates(
            eval_res.candidates,
            now_ms=10_000 + step * 100,
            scene_fresh=True,
            current_scene_state=scene,
        )
        assert arb.ok and arb.active_intent is not None
        chosen = arb.active_intent.strategy_id
        chosen_sequence.append(chosen)
        res = store.compare_and_swap_commit(
            _generic_episode(
                episode_id=f"cal_ep_{step}",
                scope=scope,
                set_rev=set_rev,
                strategy_id=chosen,
                success=True,
                duration_ms=300,
                completed_at_ns=step + 1,
            ),
            expected_revision=step,
            max_history_per_signature=64,
            optimization_policy=opt_policy,
        )
        assert res["ok"] and res["committed"]

    # Interleaved round-robin A -> B -> A -> B -> A -> B despite 90 vs 30 base utility!
    assert chosen_sequence == ["cand_a", "cand_b", "cand_a", "cand_b", "cand_a", "cand_b"]

    # After 6 episodes both have calibration_deficit == 0
    post_proj = StrategyUtilityProjectionService(store.immutable_snapshot())
    for sid, base_u in (("cand_a", 90), ("cand_b", 30)):
        r = post_proj.project({**ctx_base, "strategy_id": sid, "base_utility": base_u}, policy)
        assert r.ok and r.projection["calibration_deficit"] == 0

    # Hard priority safety intent (priority=100, calibration_deficit=0) MUST preempt calibrating peer (priority=30, deficit=3)
    fresh_store = VerifiedStrategyMemoryStore()
    fresh_proj = StrategyUtilityProjectionService(fresh_store.immutable_snapshot())
    safety_rule = {
        "rule_id": "rule_safety",
        "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
        "candidate": {
            "candidate_id": "safety_escape",
            "intent_kind": "custom",
            "semantic_kind": "safety",
            "priority": 100,
            "utility": 1,
        },
    }
    eval_safety = evaluate_declarative_candidate_rules(
        scene,
        rules + [safety_rule],
        now_ms=10_000,
        strategy_utility_projector=fresh_proj.project,
        require_strategy_projection=True,
    )
    arb_safety = arbitrate_intent_candidates(
        eval_safety.candidates,
        now_ms=10_000,
        scene_fresh=True,
        current_scene_state=scene,
    )
    assert arb_safety.ok and arb_safety.active_intent is not None
    assert arb_safety.active_intent.candidate_id == "safety_escape"

    # Early-stop: if cand_b fails twice -> demoted -> calibration_deficit drops to 0 immediately!
    fail_store = VerifiedStrategyMemoryStore()
    for i in range(2):
        fail_store.compare_and_swap_commit(
            _generic_episode(
                episode_id=f"fail_b_{i}",
                scope=scope,
                set_rev=set_rev,
                strategy_id="cand_b",
                success=False,
                duration_ms=120,
                completed_at_ns=i + 1,
            ),
            expected_revision=i,
            max_history_per_signature=64,
            optimization_policy=opt_policy,
        )
    fail_proj = StrategyUtilityProjectionService(fail_store.immutable_snapshot())
    b_res = fail_proj.project({**ctx_base, "strategy_id": "cand_b", "base_utility": 30}, policy)
    assert b_res.ok
    assert b_res.projection["optimization_state"] == "demoted"
    assert b_res.projection["calibration_deficit"] == 0


# ---------------------------------------------------------------------------
# Gate G3: Success-Only Efficiency Quality Projection (α / β / γ + Policy Guard)
# ---------------------------------------------------------------------------


def test_a3_g3_success_only_efficiency_alpha_beta_gamma():
    """Proves reliability-first peer-relative efficiency projection:
    - Policy guard rejects max_efficiency_delta > max_abs_delta // 2.
    - α: Faster 100%-reliable B overtakes slower 100%-reliable A.
    - β: Deadband (< 10% p50 difference) yields zero efficiency delta (no oscillation).
    - γ: Fast REJECTED failures never contaminate successful_durations_ms or beat slow VERIFIED success.
    """
    with pytest.raises(StrategyDecisionContractError, match="MAX_EFFICIENCY_DELTA_EXCEEDS_HALF_MAX_ABS_DELTA"):
        normalize_strategy_utility_projection_policy({"max_abs_delta": 25, "max_efficiency_delta": 13})

    scope = "saved_blueprint:a3_eff_test:v1"
    set_rev = "a3-eff:v1"
    policy = {
        "policy_id": "strategy.utility.a3_eff",
        "max_abs_delta": 25,
        "max_efficiency_delta": 12,
        "min_verified_episodes": 3,
        "evidence_saturation_episodes": 3,
        "state_bias": 5,
        "enable_peer_calibration": True,
        "enable_duration_efficiency": True,
        "min_efficiency_reliability_floor": 0.75,
        "efficiency_deadband_ratio": 0.10,
    }
    opt_policy = _standard_opt_policy_params("strategy.utility.a3_eff")

    # Branch α: A (base=50, p50=420ms) vs B (base=47, p50=180ms), both 3/3 VERIFIED
    store_alpha = VerifiedStrategyMemoryStore()
    rev = 0
    for sid, durs in (("cand_a", [400, 420, 440]), ("cand_b", [170, 180, 190])):
        for idx, dur in enumerate(durs):
            r = store_alpha.compare_and_swap_commit(
                _generic_episode(
                    episode_id=f"alpha_{sid}_{idx}",
                    scope=scope,
                    set_rev=set_rev,
                    strategy_id=sid,
                    success=True,
                    duration_ms=dur,
                    completed_at_ns=rev + 1,
                ),
                expected_revision=rev,
                max_history_per_signature=64,
                optimization_policy=opt_policy,
            )
            assert r["ok"] and r["committed"]
            rev += 1

    proj_alpha = StrategyUtilityProjectionService(store_alpha.immutable_snapshot())
    ctx_ab = {
        "schema": "strategy_decision_context_v0_1",
        "memory_scope_id": scope,
        "strategy_set_revision": set_rev,
        "approved_strategy_ids": ["cand_a", "cand_b"],
        "scope_source": {"kind": "saved_blueprint", "source_id": "beh_eff", "revision": "1"},
    }
    pa = proj_alpha.project({**ctx_ab, "strategy_id": "cand_a", "base_utility": 50}, policy).projection
    pb = proj_alpha.project({**ctx_ab, "strategy_id": "cand_b", "base_utility": 47}, policy).projection
    assert pa["peer_reference_p50_ms"] == 300.0
    assert pb["peer_reference_p50_ms"] == 300.0
    assert pa["efficiency_utility_delta"] < 0
    assert pb["efficiency_utility_delta"] > 0
    assert pb["effective_utility"] > pa["effective_utility"]

    # Branch β: Deadband tie (300ms vs 285ms => 2.56% around ref 292.5ms < 10% deadband)
    store_beta = VerifiedStrategyMemoryStore()
    rev = 0
    for sid, durs in (("cand_a", [295, 300, 305]), ("cand_b", [280, 285, 290])):
        for idx, dur in enumerate(durs):
            store_beta.compare_and_swap_commit(
                _generic_episode(
                    episode_id=f"beta_{sid}_{idx}",
                    scope=scope,
                    set_rev=set_rev,
                    strategy_id=sid,
                    success=True,
                    duration_ms=dur,
                    completed_at_ns=rev + 1,
                ),
                expected_revision=rev,
                max_history_per_signature=64,
                optimization_policy=opt_policy,
            )
            rev += 1
    proj_beta = StrategyUtilityProjectionService(store_beta.immutable_snapshot())
    ba = proj_beta.project({**ctx_ab, "strategy_id": "cand_a", "base_utility": 50}, policy).projection
    bb = proj_beta.project({**ctx_ab, "strategy_id": "cand_b", "base_utility": 48}, policy).projection
    assert ba["efficiency_utility_delta"] == 0
    assert bb["efficiency_utility_delta"] == 0
    assert ba["effective_utility"] == 75
    assert bb["effective_utility"] == 73

    # Branch γ: Slow reliable A (3/3 VERIFIED, 500ms) vs Fast failing C (3/3 REJECTED, 90ms) vs Unreliable D (1/3 VERIFIED)
    store_gamma = VerifiedStrategyMemoryStore()
    rev = 0
    gamma_specs = [
        ("cand_a", [(True, 480), (True, 500), (True, 520)]),
        ("cand_c", [(False, 80), (False, 90), (False, 100)]),
        ("cand_d", [(True, 100), (False, 90), (False, 90)]),
    ]
    for sid, outcomes in gamma_specs:
        for idx, (succ, dur) in enumerate(outcomes):
            store_gamma.compare_and_swap_commit(
                _generic_episode(
                    episode_id=f"gamma_{sid}_{idx}",
                    scope=scope,
                    set_rev=set_rev,
                    strategy_id=sid,
                    success=succ,
                    duration_ms=dur,
                    completed_at_ns=rev + 1,
                ),
                expected_revision=rev,
                max_history_per_signature=64,
                optimization_policy=opt_policy,
            )
            rev += 1
    snap_gamma = store_gamma.immutable_snapshot()
    by_sid = {row["strategy_id"]: row for row in snap_gamma["performance"]}
    assert by_sid["cand_c"]["successful_durations_ms"] == []
    assert by_sid["cand_d"]["successful_durations_ms"] == [100]

    proj_gamma = StrategyUtilityProjectionService(snap_gamma)
    ctx_acd = {**ctx_ab, "approved_strategy_ids": ["cand_a", "cand_c", "cand_d"]}
    ga = proj_gamma.project({**ctx_acd, "strategy_id": "cand_a", "base_utility": 50}, policy).projection
    gc = proj_gamma.project({**ctx_acd, "strategy_id": "cand_c", "base_utility": 50}, policy).projection
    gd = proj_gamma.project({**ctx_acd, "strategy_id": "cand_d", "base_utility": 50}, policy).projection
    assert gc["efficiency_utility_delta"] == 0
    assert gd["efficiency_utility_delta"] == 0
    assert ga["effective_utility"] > gc["effective_utility"]
    assert ga["effective_utility"] > gd["effective_utility"]


# ---------------------------------------------------------------------------
# Gate G4: Trusted Context Partitioning (Isolation + Missing-Key Fail-Closed)
# ---------------------------------------------------------------------------


def test_a3_g4_trusted_context_partitioning_isolation_and_fail_closed(tmp_path, monkeypatch):
    """Proves:
    1. Partitioned buckets (`phase_id`, `role_slot`) isolate performance and
       preferred winners between two distinct roles without cross-contamination.
    2. When a required partition key (`role_slot`) is missing from trusted scene
       context, the Runner executes safely on static base_utility and refuses CAS
       commit with `CONTEXT_PARTITION_IDENTITY_MISSING`.
    """
    scope = "saved_blueprint:a3_partition_test:v1"
    set_rev = "a3-part:v1"
    policy = {
        "policy_id": "strategy.utility.a3_part",
        "max_abs_delta": 25,
        "max_efficiency_delta": 12,
        "min_verified_episodes": 2,
        "evidence_saturation_episodes": 2,
        "state_bias": 5,
        "enable_peer_calibration": True,
        "enable_duration_efficiency": True,
        "efficiency_deadband_ratio": 0.10,
    }
    opt_policy = _standard_opt_policy_params("strategy.utility.a3_part")

    scope_fast, ok1 = derive_partitioned_memory_scope_id(
        scope, ["phase_id", "role_slot"], {"phase_id": "farm", "role_slot": "fast_role"}
    )
    scope_slow, ok2 = derive_partitioned_memory_scope_id(
        scope, ["phase_id", "role_slot"], {"phase_id": "farm", "role_slot": "slow_role"}
    )
    assert ok1 and ok2 and scope_fast != scope_slow

    store = VerifiedStrategyMemoryStore()
    rev = 0
    # In fast_role, cand_b is much faster (120ms vs 450ms).
    # In slow_role, cand_a is much faster (120ms vs 450ms).
    seed_rows = [
        (scope_fast, "cand_a", 450),
        (scope_fast, "cand_a", 450),
        (scope_fast, "cand_b", 120),
        (scope_fast, "cand_b", 120),
        (scope_slow, "cand_a", 120),
        (scope_slow, "cand_a", 120),
        (scope_slow, "cand_b", 450),
        (scope_slow, "cand_b", 450),
    ]
    for bucket_scope, sid, dur in seed_rows:
        r = store.compare_and_swap_commit(
            _generic_episode(
                episode_id=f"part_{rev}",
                scope=bucket_scope,
                set_rev=set_rev,
                strategy_id=sid,
                success=True,
                duration_ms=dur,
                completed_at_ns=rev + 1,
            ),
            expected_revision=rev,
            max_history_per_signature=64,
            optimization_policy=opt_policy,
        )
        assert r["ok"] and r["committed"]
        rev += 1

    projector = StrategyUtilityProjectionService(store.immutable_snapshot())
    ctx_base = {
        "schema": "strategy_decision_context_v0_1",
        "memory_scope_id": scope,
        "strategy_set_revision": set_rev,
        "approved_strategy_ids": ["cand_a", "cand_b"],
        "partition_keys": ["phase_id", "role_slot"],
        "scope_source": {"kind": "saved_blueprint", "source_id": "beh_part", "revision": "1"},
    }
    rules = [
        {
            "rule_id": "rule_a",
            "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
            "candidate": {
                "candidate_id": "cand_a",
                "intent_kind": "custom",
                "semantic_kind": "navigation",
                "priority": 30,
                "utility": 50,
                "strategy_decision_context": {**ctx_base, "strategy_id": "cand_a"},
                "strategy_utility_policy": policy,
            },
        },
        {
            "rule_id": "rule_b",
            "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
            "candidate": {
                "candidate_id": "cand_b",
                "intent_kind": "custom",
                "semantic_kind": "navigation",
                "priority": 30,
                "utility": 50,
                "strategy_decision_context": {**ctx_base, "strategy_id": "cand_b"},
                "strategy_utility_policy": policy,
            },
        },
    ]

    scene_fast = _fresh_scene({"phase_id": "farm", "role_slot": "fast_role"})
    eval_fast = evaluate_declarative_candidate_rules(
        scene_fast, rules, now_ms=10_000, strategy_utility_projector=projector.project, require_strategy_projection=True
    )
    arb_fast = arbitrate_intent_candidates(eval_fast.candidates, now_ms=10_000, scene_fresh=True, current_scene_state=scene_fast)
    assert arb_fast.ok and arb_fast.active_intent is not None
    assert arb_fast.active_intent.strategy_id == "cand_b"
    assert arb_fast.active_intent.memory_scope_id == scope_fast
    assert arb_fast.active_intent.partition_complete is True

    scene_slow = _fresh_scene({"phase_id": "farm", "role_slot": "slow_role"})
    eval_slow = evaluate_declarative_candidate_rules(
        scene_slow, rules, now_ms=10_100, strategy_utility_projector=projector.project, require_strategy_projection=True
    )
    arb_slow = arbitrate_intent_candidates(eval_slow.candidates, now_ms=10_100, scene_fresh=True, current_scene_state=scene_slow)
    assert arb_slow.ok and arb_slow.active_intent is not None
    assert arb_slow.active_intent.strategy_id == "cand_a"
    assert arb_slow.active_intent.memory_scope_id == scope_slow
    assert arb_slow.active_intent.partition_complete is True

    # Now test missing partition key end-to-end in CanonicalApplicationRunService
    bp_dir = tmp_path / "missing_part_bp"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)
    nodes = {n.id: n for n in project.nodes}
    nodes["module"].params.update(direction="右", hold_ms=400, action_mode="hold")
    nodes["invoke"].params["default_execution_mode"] = "continuous"
    nodes["yield_default"].params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={"kind": "observation_matched", "expected": True, "max_age_ms": 2500},
        stage_checkpoint_commit=True,
    )
    project.watchers[0].interval_ms = 50
    project.watchers[0].stable_hits = 1
    project.watchers[0].cooldown_ms = 60
    project.watchers[0].rearm_on_disappear = True

    missing_scope = "saved_blueprint:a3_missing_part_run:v1"
    project.meta["strategy_memory_scope_id"] = missing_scope
    # Declare scene_context_vars=["role_slot"] but intentionally omit role_slot from variables/scene_context!
    project.settings["scene_context_vars"] = ["role_slot"]
    project.settings["run_budget_mode"] = "continuous"
    beh, stk = _make_a3_behavior_and_stack(
        scope=missing_scope,
        set_rev="a3-missing:v1",
        profile_id="beh_missing_part",
        stack_id="stk_missing_part",
        strategy_a=("cand_a_left", 50, {"direction": "左", "action_mode": "hold", "hold_ms": 300}),
        strategy_b=("cand_b_right", 40, {"direction": "右", "action_mode": "hold", "hold_ms": 300}),
        partition_keys=["phase_id", "role_slot"],
    )
    project.resources.extend([beh, stk])
    project.nodes.extend([
        BlueprintV2Node("res_stk", "resource.decision_profile_stack", "Stack", params={"resource_id": "stk_missing_part"}),
        BlueprintV2Node("res_pol", "resource.strategy_optimization_policy", "Pol", params=_standard_opt_policy_params("strategy.utility.beh_missing_part")),
    ])
    project.edges.extend([
        BlueprintV2Edge("r_stk_mod", "resource", "res_stk", "decision_profile_stack", "module", "decision_profile_stack"),
        BlueprintV2Edge("r_pol_mod", "resource", "res_pol", "strategy_optimization_policy", "module", "optimization_policy"),
    ])
    save_blueprint_v2(project, path)

    repo_path = tmp_path / "missing_part_mem.json"
    app = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
    service, ports = isolated_inputs(monkeypatch)
    st = {"phase": "blank", "blank_frames": 0, "ack_frames": 0, "cycles": 0, "stopped": False}

    def colors(_frame):
        if st["phase"] == "goal":
            return ("a",)
        if st["phase"] == "ack":
            st["ack_frames"] += 1
            if st["ack_frames"] >= 2:
                st["phase"] = "blank"
                st["blank_frames"] = 0
                st["cycles"] += 1
            return ("ack",)
        st["blank_frames"] += 1
        if st["blank_frames"] >= 3:
            st["phase"] = "goal"
        return ()

    services = recording_services(service, PanelPixels(colors))
    req = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=8000,
        strategy_memory_commit_authorized=True,
    )
    ticket = app.reserve(req)
    orig_down = ports.keyDown

    def on_down(key):
        orig_down(key)
        if key == "q" and st["phase"] == "goal":
            st["phase"] = "ack"
            st["ack_frames"] = 0
            if st["cycles"] >= 1 and not st["stopped"]:
                st["stopped"] = True
                app.command(ticket.run_id, "stop", reason="verified fail-closed missing partition")

    ports.keyDown = on_down
    ev_log: list[dict] = []
    outcome = app.execute(ticket, services=services, runtime_event_callback=lambda ev: ev_log.append(dict(ev)))
    assert outcome.receipt.run_state == "stopped", outcome.receipt.error

    sel_events = [ev for ev in ev_log if ev.get("event") == "orchestrator_stage_strategy_selected"]
    assert sel_events
    assert all(ev["strategy_id"] == "cand_a_left" for ev in sel_events)
    assert all(ev["partition_complete"] is False for ev in sel_events)
    assert all(ev["calibration_deficit"] == 0 for ev in sel_events)

    episodes = list(outcome.result.orchestrator_episode_results or []) if outcome.result else []
    verified_eps = [ep for ep in episodes if ep.get("verdict") == "VERIFIED"]
    assert verified_eps
    assert all(ep.get("strategy_attribution_status") == "CONTEXT_PARTITION_IDENTITY_MISSING" for ep in verified_eps)
    assert all(ep.get("learnable_eligible") is False for ep in verified_eps)

    # Zero episodes committed to Strategy Memory!
    loaded = DurableStrategyRepository(repo_path).load()
    assert loaded.ok and (not loaded.found or loaded.state["episode_count"] == 0)


# ---------------------------------------------------------------------------
# Gate G5: End-to-End Dual-Success Quality Selection + Cold Restart
#          (1) DNF Synthetic Orchestrator  (2) Independent Non-DNF Orchestrator
# ---------------------------------------------------------------------------


def _build_dnf_a3_dual_success_project(bp_dir: Path, source: Path) -> Path:
    shutil.copytree(source.parent, bp_dir)
    for sub_path in (bp_dir / "modules").glob("*.blueprint_v2.json"):
        sub = load_blueprint_v2(sub_path)
        for node in sub.nodes:
            if node.spec == "core.wait":
                node.params["seconds"] = 0.015
            elif node.spec in {"vision.wait_template_match", "vision.wait_multi_template_match"}:
                node.params["interval"] = 0.015
                node.params["timeout"] = 0.25
            elif node.spec == "input.click_target":
                node.params["duration"] = 0.0
        save_blueprint_v2(sub, sub_path)

    main_path = bp_dir / source.name
    project = load_blueprint_v2(main_path)
    next(r for r in project.resources if r.id == "dnf_output_transport").value["backend_id"] = (
        "bound_foreground_pyautogui"
    )
    for w in project.watchers:
        w.interval_ms = 50
        w.cooldown_ms = 80
        if w.id == "w_gray_stuck":
            w.stable_hits = 4
        else:
            w.stable_hits = 1
            w.rearm_on_disappear = True

    nodes = {n.id: n for n in project.nodes}
    nodes["module_abyss_run"].params.update(
        direction="右",
        hold_ms=420,
        action_mode="double_tap_hold",
        tap_hold_ms=15,
        tap_gap_ms=15,
    )
    nodes["gate_merchant"].params.update(
        auxiliary_suspend_stage_cycle=True,
        stage_cycle_resolution="none",
    )
    nodes["gate_gray"].params.update(
        stage_cycle_resolution="precondition_unmet",
        stage_goal_predicate={},
    )
    # Zero artificial failure: settle_on_segment_exhaustion=False!
    nodes["gate_retry"].params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={
            "kind": "observation_matched",
            "expected": True,
            "max_age_ms": 2500,
            "settle_on_segment_exhaustion": False,
        },
        stage_checkpoint_commit=True,
    )

    scope = "saved_blueprint:dnf_abyss_orchestrator_a3_dual_success:v1"
    project.meta["strategy_memory_scope_id"] = scope
    beh, stk = _make_a3_behavior_and_stack(
        scope=scope,
        set_rev="a3-dnf-dual:v1",
        profile_id="beh_dnf_a3_farm",
        stack_id="stk_dnf_a3_farm",
        strategy_a=(
            "abyss_segmented_burst_sprint",
            50,
            {"direction": "右", "action_mode": "double_tap_hold", "hold_ms": 450, "tap_hold_ms": 25, "tap_gap_ms": 30},
        ),
        strategy_b=(
            "abyss_continuous_cruise_sprint",
            47,
            {"direction": "右", "action_mode": "double_tap_hold", "hold_ms": 1800, "tap_hold_ms": 15, "tap_gap_ms": 15},
        ),
        min_verified_episodes=2,
        evidence_saturation_episodes=2,
        max_abs_delta=25,
        max_efficiency_delta=12,
        state_bias=5,
        enable_peer_calibration=True,
        enable_duration_efficiency=True,
        efficiency_deadband_ratio=0.10,
        phase_scope={"phase_id": "abyss_farming"},
    )
    project.resources.extend([beh, stk])
    project.nodes.extend([
        BlueprintV2Node("res_dnf_a3_stk", "resource.decision_profile_stack", "DNF A3 Stack", params={"resource_id": "stk_dnf_a3_farm"}),
        BlueprintV2Node("res_dnf_a3_pol", "resource.strategy_optimization_policy", "DNF A3 Opt Policy", params=_standard_opt_policy_params("strategy.utility.beh_dnf_a3_farm")),
    ])
    project.edges.extend([
        BlueprintV2Edge("r_a3_stk_farm", "resource", "res_dnf_a3_stk", "decision_profile_stack", "module_abyss_run", "decision_profile_stack"),
        BlueprintV2Edge("r_a3_pol_farm", "resource", "res_dnf_a3_pol", "strategy_optimization_policy", "module_abyss_run", "optimization_policy"),
    ])
    save_blueprint_v2(project, main_path)
    return main_path


def test_a3_g5_dnf_synthetic_dual_success_calibration_and_cold_restart(tmp_path, monkeypatch):
    """DNF synthetic end-to-end dual-success test (ZERO REJECTED episodes):
    - Both A (segmented burst, base=50) and B (continuous cruise, base=47) clear rooms VERIFIED.
    - B clears faster (~75ms) than A (~280ms).
    - Run 1 (5 cycles): interleaved calibration A -> B -> A -> B, then cycle 5 picks faster B!
    - Run 2 (cold restart): immediately selects B from persisted Strategy Memory!
    """
    fixture = pytest.importorskip("tests.test_event_driven_orchestrator_closure",
                                  reason="Requires private orchestrator assets")
    bp_dir = tmp_path / "dnf_a3_bp"
    main_path = _build_dnf_a3_dual_success_project(bp_dir, fixture.DNF_ORCHESTRATOR_PATH)
    repo_path = tmp_path / "dnf_a3_mem.json"

    def _run_dnf_session(target_clears: int, *, stop_reason: str):
        app = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
        service, ports = isolated_inputs(monkeypatch)
        state = {
            "retry": False,
            "active_strategy": "",
            "cycle_started_at": None,
            "clears": 0,
            "stopped": False,
        }

        def provider_stage(_frame):
            if state["retry"]:
                return ("retry",)
            if state["active_strategy"] and "right" in ports.held:
                # Simulate travel from the first rendered movement frame. Starting
                # at policy selection could display success before any movement.
                if state["cycle_started_at"] is None:
                    state["cycle_started_at"] = time.monotonic()
                elapsed_ms = (time.monotonic() - state["cycle_started_at"]) * 1000.0
                required_ms = 280.0 if state["active_strategy"] == "abyss_segmented_burst_sprint" else 75.0
                if elapsed_ms >= required_ms:
                    state["retry"] = True
                    return ("retry",)
            return ()

        provider = fixture.DnfSyntheticCanvasProvider(bp_dir / "assets", provider_stage)
        services = recording_services(service, provider)
        services.input_window_service.info = replace(
            services.input_window_service.info,
            rect=RectInfo(0, 0, 1600, 800),
            client_rect=RectInfo(0, 0, 1600, 800),
        )
        req = CanonicalApplicationRunRequest(
            project_path=main_path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True,
            emergency_stop_armed=True,
            human_takeover_priority=True,
            run_timeout_ms=15000,
            strategy_memory_commit_authorized=True,
        )
        ticket = app.reserve(req)
        orig_down = ports.keyDown

        def on_down(key):
            orig_down(key)
            if key == "num1" and state["retry"]:
                state["clears"] += 1
                state["retry"] = False
                state["active_strategy"] = ""
                if state["clears"] >= target_clears and not state["stopped"]:
                    state["stopped"] = True
                    app.command(ticket.run_id, "stop", reason=stop_reason)

        ports.keyDown = on_down
        ev_log: list[dict] = []

        def on_event(ev):
            d = dict(ev)
            ev_log.append(d)
            if d.get("event") == "orchestrator_stage_strategy_selected":
                state["active_strategy"] = str(d.get("strategy_id", "") or "")
                state["cycle_started_at"] = None

        outcome = app.execute(ticket, services=services, runtime_event_callback=on_event)
        return outcome, ev_log

    # Run 1: 5 clears -> A, B, A, B (calibration), then B (quality winner!)
    out1, ev1 = _run_dnf_session(5, stop_reason="a3 dnf run1 complete")
    assert out1.receipt.run_state == "stopped", out1.receipt.error
    sel1 = [ev for ev in ev1 if ev.get("event") == "orchestrator_stage_strategy_selected"]
    assert [ev["strategy_id"] for ev in sel1[:5]] == [
        "abyss_segmented_burst_sprint",
        "abyss_continuous_cruise_sprint",
        "abyss_segmented_burst_sprint",
        "abyss_continuous_cruise_sprint",
        "abyss_continuous_cruise_sprint",
    ]
    assert sel1[0]["calibration_deficit"] == 2
    assert sel1[1]["calibration_deficit"] == 2
    assert sel1[4]["calibration_deficit"] == 0
    assert sel1[4]["effective_utility"] > sel1[4]["base_utility"]

    reloaded1 = DurableStrategyRepository(repo_path).load()
    assert reloaded1.ok and reloaded1.found
    assert reloaded1.state["revision"] >= 5
    # ZERO REJECTED episodes — pure dual-success quality win!
    assert all(ep["success"] is True and ep["verified"] is True for ep in reloaded1.state["episodes"])

    # Run 2: Cold restart -> immediately picks faster B on cycle 1!
    out2, ev2 = _run_dnf_session(1, stop_reason="a3 dnf cold restart verified")
    assert out2.receipt.run_state == "stopped", out2.receipt.error
    sel2 = [ev for ev in ev2 if ev.get("event") == "orchestrator_stage_strategy_selected"]
    assert sel2 and sel2[0]["strategy_id"] == "abyss_continuous_cruise_sprint"
    assert sel2[0]["calibration_deficit"] == 0


def test_a3_g5_second_independent_generic_non_dnf_dual_success_and_cold_restart(tmp_path, monkeypatch):
    """Second independent generic (non-DNF) orchestrator proves A-3 is 100% generic:
    - Candidate A (`strat_slow_left`, base=55) vs Candidate B (`strat_fast_right`, base=40, 15-pt gap!).
    - Both reach goal VERIFIED (0 REJECTED), with B completing much faster than A.
    - Run 1: interleaved calibration A -> B -> A -> B, then cycle 5 picks B (overcoming 15-pt base gap!).
    - Run 2 (cold restart): immediately selects B on cycle 1!
    """
    bp_dir = tmp_path / "generic_a3_bp"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)
    nodes = {n.id: n for n in project.nodes}
    nodes["module"].params.update(direction="右", hold_ms=400, action_mode="hold")
    nodes["invoke"].params["default_execution_mode"] = "continuous"
    nodes["yield_default"].params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={"kind": "observation_matched", "expected": True, "max_age_ms": 2500},
        stage_checkpoint_commit=True,
    )
    project.watchers[0].interval_ms = 50
    project.watchers[0].stable_hits = 1
    project.watchers[0].cooldown_ms = 60
    project.watchers[0].rearm_on_disappear = True

    scope = "saved_blueprint:generic_a3_dual_success:v1"
    project.meta["strategy_memory_scope_id"] = scope
    beh, stk = _make_a3_behavior_and_stack(
        scope=scope,
        set_rev="a3-generic:v1",
        profile_id="beh_generic_a3",
        stack_id="stk_generic_a3",
        strategy_a=("strat_slow_left", 55, {"direction": "左", "action_mode": "hold", "hold_ms": 600}),
        strategy_b=("strat_fast_right", 40, {"direction": "右", "action_mode": "hold", "hold_ms": 600}),
        min_verified_episodes=2,
        evidence_saturation_episodes=2,
        max_abs_delta=25,
        max_efficiency_delta=12,
        state_bias=5,
        enable_peer_calibration=True,
        enable_duration_efficiency=True,
        efficiency_deadband_ratio=0.10,
    )
    project.resources.extend([beh, stk])
    project.nodes.extend([
        BlueprintV2Node("res_stk", "resource.decision_profile_stack", "Stack", params={"resource_id": "stk_generic_a3"}),
        BlueprintV2Node("res_pol", "resource.strategy_optimization_policy", "Pol", params=_standard_opt_policy_params("strategy.utility.beh_generic_a3")),
    ])
    project.edges.extend([
        BlueprintV2Edge("r_stk_mod", "resource", "res_stk", "decision_profile_stack", "module", "decision_profile_stack"),
        BlueprintV2Edge("r_pol_mod", "resource", "res_pol", "strategy_optimization_policy", "module", "optimization_policy"),
    ])
    project.settings["run_budget_mode"] = "continuous"
    save_blueprint_v2(project, path)

    repo_path = tmp_path / "generic_a3_mem.json"

    def _run_generic_session(target_cycles: int, *, stop_reason: str):
        app = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
        service, ports = isolated_inputs(monkeypatch)
        st = {
            "phase": "blank",
            "ack_frames": 0,
            "active_strategy": "",
            "cycle_started_at": 0.0,
            "cycles": 0,
            "stopped": False,
        }

        def colors(_frame):
            if st["phase"] == "goal":
                return ("a",)
            if st["phase"] == "ack":
                st["ack_frames"] += 1
                if st["ack_frames"] >= 2:
                    st["phase"] = "blank"
                return ("ack",)
            if st["active_strategy"]:
                elapsed_ms = (time.monotonic() - st["cycle_started_at"]) * 1000.0
                required_ms = 280.0 if st["active_strategy"] == "strat_slow_left" else 65.0
                if elapsed_ms >= required_ms:
                    st["phase"] = "goal"
            return ()

        services = recording_services(service, PanelPixels(colors))
        req = CanonicalApplicationRunRequest(
            project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True,
            emergency_stop_armed=True,
            human_takeover_priority=True,
            run_timeout_ms=15000,
            strategy_memory_commit_authorized=True,
        )
        ticket = app.reserve(req)
        orig_down = ports.keyDown

        def on_down(key):
            orig_down(key)
            if key == "q" and st["phase"] == "goal":
                st["phase"] = "ack"
                st["ack_frames"] = 0
                st["active_strategy"] = ""
                st["cycles"] += 1
                if st["cycles"] >= target_cycles and not st["stopped"]:
                    st["stopped"] = True
                    app.command(ticket.run_id, "stop", reason=stop_reason)

        ports.keyDown = on_down
        ev_log: list[dict] = []

        def on_event(ev):
            d = dict(ev)
            ev_log.append(d)
            if d.get("event") == "orchestrator_stage_strategy_selected":
                st["active_strategy"] = str(d.get("strategy_id", "") or "")
                st["cycle_started_at"] = time.monotonic()

        outcome = app.execute(ticket, services=services, runtime_event_callback=on_event)
        return outcome, ev_log

    out1, ev1 = _run_generic_session(5, stop_reason="generic a3 run1 complete")
    assert out1.receipt.run_state == "stopped", out1.receipt.error
    sel1 = [ev for ev in ev1 if ev.get("event") == "orchestrator_stage_strategy_selected"]
    assert [ev["strategy_id"] for ev in sel1[:5]] == [
        "strat_slow_left",
        "strat_fast_right",
        "strat_slow_left",
        "strat_fast_right",
        "strat_fast_right",
    ]
    reloaded1 = DurableStrategyRepository(repo_path).load()
    assert reloaded1.ok and reloaded1.found
    assert all(ep["success"] is True and ep["verified"] is True for ep in reloaded1.state["episodes"])

    # Cold restart -> immediately selects faster B on cycle 1!
    out2, ev2 = _run_generic_session(1, stop_reason="generic a3 cold restart verified")
    assert out2.receipt.run_state == "stopped", out2.receipt.error
    sel2 = [ev for ev in ev2 if ev.get("event") == "orchestrator_stage_strategy_selected"]
    assert sel2 and sel2[0]["strategy_id"] == "strat_fast_right"
    assert sel2[0]["calibration_deficit"] == 0
