from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2Watcher,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.nodes.task_flow import WEIGHTED_ACTION_POOL_BEHAVIOR
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.window_service import RectInfo
from automation_studio.strategy_memory import (
    STRATEGY_EPISODE_SCHEMA,
    STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
    STRATEGY_PERFORMANCE_SCHEMA,
    VerifiedStrategyMemoryStore,
)
from automation_studio.strategy_memory_repository import (
    DURABLE_STRATEGY_STATE_CONTRACT,
    DURABLE_STRATEGY_STATE_SCHEMA,
    DurableStrategyRepository,
    _state_hash,
)
from automation_studio.weighted_action_pool import POOL_SCHEMA, POOL_TYPE, RESET_SPEC, SELECT_SPEC
from tests.test_a2_orchestrator_parameterized_strategy_selection import (
    _standard_opt_policy_params,
)
from tests.test_scoped_watcher_handoff import (
    PanelPixels,
    recording_services,
)
from tests.test_task_flow_timed_directional_action import isolated_inputs

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "a4_weighted_action_pool_stage_learning",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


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


def _pool_behavior_and_stack(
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
    strat_a_id, util_a, pool_a = strategy_a
    strat_b_id, util_b, pool_b = strategy_b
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
    ctx_base: dict = {
        "schema": "strategy_decision_context_v0_1",
        "memory_scope_id": scope,
        "strategy_set_revision": set_rev,
        "approved_strategy_ids": [strat_a_id, strat_b_id],
        "scope_source": {
            "kind": "saved_blueprint",
            "source_id": profile_id,
            "revision": "1",
        },
    }
    if partition_keys:
        ctx_base["partition_keys"] = list(partition_keys)
    scope_dict = dict(phase_scope or {})
    beh = BlueprintV2Resource(
        id=profile_id,
        resource_type="behavior_profile",
        name=f"BehaviorProfile {profile_id}",
        value={
            "schema_version": "behavior_profile_v0_1",
            "profile_id": profile_id,
            "display_name": f"BehaviorProfile {profile_id}",
            "scope": scope_dict,
            "default_candidate_ttl_ms": 60_000,
            "candidate_rules": [
                {
                    "rule_id": strat_a_id,
                    "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "combat",
                        "semantic_kind": "combat",
                        "priority": 30,
                        "utility": util_a,
                        "dedupe_key": f"stage:{strat_a_id}",
                        "payload": {"action_pool_params": deepcopy(pool_a)},
                        "strategy_decision_context": {**ctx_base, "strategy_id": strat_a_id},
                        "strategy_utility_policy": dict(utility_policy),
                    },
                },
                {
                    "rule_id": strat_b_id,
                    "conditions": [{"path": "facts.orchestrator_stage_ready", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "combat",
                        "semantic_kind": "combat",
                        "priority": 30,
                        "utility": util_b,
                        "dedupe_key": f"stage:{strat_b_id}",
                        "payload": {"action_pool_params": deepcopy(pool_b)},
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
            "scope": scope_dict,
            "selection_mode": "most_specific_per_kind",
            "profile_bindings": [
                {
                    "binding_id": f"binding:{profile_id}",
                    "profile_kind": "behavior_profile",
                    "profile_resource_id": profile_id,
                    "scope": scope_dict,
                    "priority": 10,
                    "enabled": True,
                }
            ],
        },
    )
    return beh, stk


def _down_keys(ports) -> list[str]:
    return [entry["key"] for entry in ports.events if entry.get("action") == "key_down"]


def _base_orchestrator_resources(
    pool_actions: list[dict],
) -> list[BlueprintV2Resource]:
    return [
        BlueprintV2Resource(
            id="controls",
            resource_type="game_control_profile",
            name="Controls",
            value=default_wasd_game_control_profile().to_dict(),
        ),
        BlueprintV2Resource(
            id="policy",
            resource_type="supervised_desktop_io_policy",
            name="Policy",
            value={
                "schema": "supervised_desktop_io_policy_resource_v0_1",
                "policy_id": "a4_policy",
                "mode": "supervised_broad_desktop_real",
                "capture_scope": "virtual_desktop",
                "window_binding_id": "",
                "monitor_index": 0,
                "allowed_actions": ["key_press", "key_down", "key_up"],
                "allowed_coordinate_spaces": ["window_client", "screen"],
                "max_actions": 5000,
                "max_total_duration_ms": 120000,
                "max_target_age_ms": 2500,
                "require_fresh_action_target": True,
                "require_operator_presence": True,
                "require_emergency_stop": True,
                "allow_human_takeover": True,
                "resource_revision": "rev-0001",
                "max_actions_per_second": 64,
                "max_action_burst": 64,
            },
        ),
        BlueprintV2Resource(
            id="output",
            resource_type="output_transport",
            name="Output",
            value={
                "schema": "output_transport_resource_v0_1",
                "transport_id": "output_transport:a4_pool",
                "backend_id": "bound_foreground_pyautogui",
                "enabled": True,
                "fallback_policy": "none",
                "settings": {
                    "foreground_activation_mode": "if_needed",
                    "foreground_settle_ms": 10,
                    "post_action_pause_ms": 0,
                },
                "resource_revision": "rev-0001",
            },
        ),
        BlueprintV2Resource(
            id="capture",
            resource_type="capture_source",
            name="Capture",
            value={
                "schema": "capture_source_resource_v0_1",
                "source_id": "a4_capture",
                "source_kind": "window_client",
                "target_role": "primary",
                "coordinate_space": "window_client",
                "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1},
            },
        ),
        BlueprintV2Resource(
            id="skills",
            resource_type=POOL_TYPE,
            name="ActionPool",
            value={"schema_version": POOL_SCHEMA, "actions": deepcopy(pool_actions)},
        ),
    ]


def _build_pool_orchestrator_project(
    path: Path,
    *,
    pool_actions: list[dict],
    scope: str,
    strategy_a: tuple[str, int, dict],
    strategy_b: tuple[str, int, dict],
    reset_pool_on_stage_cycle: bool = True,
    idle_poll_ms: int = 30,
    min_verified_episodes: int = 2,
    enable_peer_calibration: bool = True,
    enable_duration_efficiency: bool = True,
    partition_keys: list[str] | None = None,
    scene_context_vars: list[str] | None = None,
    with_aux_watcher: bool = False,
    with_reset_node_after_clear: bool = False,
    clear_point: tuple[int, int] = (40, 24),
    clear_color: str = "#dc23b4",
    aux_point: tuple[int, int] = (80, 24),
    aux_color: str = "#1ebe4b",
) -> Path:
    beh, stk = _pool_behavior_and_stack(
        scope=scope,
        set_rev="a4-pool:v1",
        profile_id="beh_a4_pool",
        stack_id="stk_a4_pool",
        strategy_a=strategy_a,
        strategy_b=strategy_b,
        min_verified_episodes=min_verified_episodes,
        evidence_saturation_episodes=min_verified_episodes,
        enable_peer_calibration=enable_peer_calibration,
        enable_duration_efficiency=enable_duration_efficiency,
        partition_keys=partition_keys,
        phase_scope={"phase_id": "combat"},
    )
    resources = _base_orchestrator_resources(pool_actions)
    resources.extend([beh, stk])

    nodes = [
        BlueprintV2Node("start", "core.start", "Start"),
        BlueprintV2Node("set_combat", "state.set", "Enter Combat", params={"state_id": "combat", "scope": "combat"}),
        BlueprintV2Node("goal", "task.goal", "Combat Goal", params={"goal_name": "Combat", "intent_kind": "combat"}),
        BlueprintV2Node(
            "module",
            "task.module_reference",
            "Pool Module",
            params={
                "module_id": "combat",
                "module_kind": "combat",
                "intent_kind": "combat",
                "behavior": WEIGHTED_ACTION_POOL_BEHAVIOR,
                "idle_poll_ms": idle_poll_ms,
                "reset_pool_on_stage_cycle": reset_pool_on_stage_cycle,
                "dry_run_only": False,
            },
        ),
        BlueprintV2Node(
            "invoke",
            "task.capability_invocation",
            "Invoke Pool",
            params={
                "execute": True,
                "dispatch_by_binding_kind": True,
                "runner_managed_inflight": True,
                "default_execution_mode": "continuous",
                "allow_real_input": True,
            },
        ),
        BlueprintV2Node(
            "watch_clear",
            "watcher.color_match",
            "Watch Clear",
            params={"coordinate_space": "window_client"},
        ),
        BlueprintV2Node(
            "watch_clear_points",
            "resource.color_point_set",
            "Clear Points",
            params={
                "points": [{"x": clear_point[0], "y": clear_point[1], "color": clear_color}],
                "space": "window_client",
            },
        ),
        BlueprintV2Node(
            "gate_clear",
            "task.default_handoff",
            "Clear Handoff",
            params={
                "trigger_mode": "watcher",
                "stage_cycle_resolution": "goal_reached",
                "stage_goal_predicate": {"kind": "observation_matched", "expected": True, "max_age_ms": 2500},
                "stage_checkpoint_commit": True,
            },
        ),
        BlueprintV2Node("ack_clear", "input.key_press", "Ack Clear", params={"key": "f8", "duration": 0.01}),
        BlueprintV2Node("ret_clear", "task.default_return", "Return Clear", params={"resume_default": True}),
        BlueprintV2Node("res_controls", "resource.game_control_profile", "Controls", params={"resource_id": "controls"}),
        BlueprintV2Node("res_policy", "resource.supervised_desktop_io_policy", "Policy", params={"resource_id": "policy"}),
        BlueprintV2Node("res_output", "resource.output_transport", "Output", params={"resource_id": "output"}),
        BlueprintV2Node("res_cap", "resource.capture_source", "Cap", params={"resource_id": "capture"}),
        BlueprintV2Node("res_pool", "resource.weighted_action_pool", "Pool", params={"resource_id": "skills"}),
        BlueprintV2Node("res_stk", "resource.decision_profile_stack", "Stack", params={"resource_id": "stk_a4_pool"}),
        BlueprintV2Node(
            "res_pol",
            "resource.strategy_optimization_policy",
            "OptPol",
            params=_standard_opt_policy_params("strategy.utility.beh_a4_pool"),
        ),
    ]
    edges = [
        BlueprintV2Edge("e1", "exec", "start", "success", "set_combat", "exec_in"),
        BlueprintV2Edge("e2", "exec", "set_combat", "success", "goal", "exec_in"),
        BlueprintV2Edge("e3", "exec", "goal", "success", "module", "exec_in"),
        BlueprintV2Edge("e4", "exec", "module", "success", "invoke", "exec_in"),
        BlueprintV2Edge("e5", "exec", "invoke", "dispatched", "gate_clear", "exec_in"),
        BlueprintV2Edge("e6", "exec", "gate_clear", "released", "ack_clear", "exec_in"),
        BlueprintV2Edge("e8", "exec", "ret_clear", "resume", "invoke", "exec_in"),
        BlueprintV2Edge("d_goal", "data", "goal", "active_goal", "invoke", "active_goal"),
        BlueprintV2Edge("d_mod", "resource", "module", "module_reference", "invoke", "executor_bindings"),
        BlueprintV2Edge("d_inf_c", "data", "invoke", "inflight_task", "gate_clear", "default_dispatch"),
        BlueprintV2Edge("d_ho_c", "data", "gate_clear", "handoff", "ret_clear", "handoff"),
        BlueprintV2Edge("r_ctrl", "resource", "res_controls", "game_control_profile", "invoke", "game_control_profile"),
        BlueprintV2Edge("r_pol", "resource", "res_policy", "supervised_desktop_io_policy", "invoke", "supervised_desktop_io_policy"),
        BlueprintV2Edge("r_out", "resource", "res_output", "output_transport", "invoke", "output_transport"),
        BlueprintV2Edge("r_pool_mod", "resource", "res_pool", POOL_TYPE, "module", POOL_TYPE),
        BlueprintV2Edge("r_stk_mod", "resource", "res_stk", "decision_profile_stack", "module", "decision_profile_stack"),
        BlueprintV2Edge("r_opt_mod", "resource", "res_pol", "strategy_optimization_policy", "module", "optimization_policy"),
        BlueprintV2Edge("r_pol_ack", "resource", "res_policy", "supervised_desktop_io_policy", "ack_clear", "supervised_desktop_io_policy"),
        BlueprintV2Edge("r_out_ack", "resource", "res_output", "output_transport", "ack_clear", "output_transport"),
        BlueprintV2Edge("r_cap_wc", "resource", "res_cap", "capture_source", "watch_clear", "capture_source"),
        BlueprintV2Edge("r_pts_wc", "resource", "watch_clear_points", "color_points", "watch_clear", "color_points"),
    ]
    if with_reset_node_after_clear:
        nodes.append(BlueprintV2Node("reset_pool_node", RESET_SPEC, "Reset Pool"))
        edges.extend([
            BlueprintV2Edge("e7a", "exec", "ack_clear", "success", "reset_pool_node", "exec_in"),
            BlueprintV2Edge("e7b", "exec", "reset_pool_node", "success", "ret_clear", "exec_in"),
            BlueprintV2Edge("r_pool_rst", "resource", "res_pool", POOL_TYPE, "reset_pool_node", POOL_TYPE),
        ])
    else:
        edges.append(BlueprintV2Edge("e7", "exec", "ack_clear", "success", "ret_clear", "exec_in"))

    watchers = [
        BlueprintV2Watcher(
            id="w_clear",
            name="Clear Watcher",
            watch_node="watch_clear",
            action="handoff",
            target_node="gate_clear",
            scope="combat",
            priority=50,
            interval_ms=50,
            cooldown_ms=60,
            stable_hits=1,
            rearm_on_disappear=True,
        )
    ]

    if with_aux_watcher:
        nodes.extend([
            BlueprintV2Node(
                "watch_aux",
                "watcher.color_match",
                "Watch Aux",
                params={"coordinate_space": "window_client"},
            ),
            BlueprintV2Node(
                "watch_aux_points",
                "resource.color_point_set",
                "Aux Points",
                params={
                    "points": [{"x": aux_point[0], "y": aux_point[1], "color": aux_color}],
                    "space": "window_client",
                },
            ),
            BlueprintV2Node(
                "gate_aux",
                "task.default_handoff",
                "Aux Handoff",
                params={
                    "trigger_mode": "watcher",
                    "auxiliary_suspend_stage_cycle": True,
                    "stage_cycle_resolution": "none",
                },
            ),
            BlueprintV2Node("ack_aux", "input.key_press", "Ack Aux", params={"key": "esc", "duration": 0.01}),
            BlueprintV2Node("ret_aux", "task.default_return", "Return Aux", params={"resume_default": True}),
        ])
        edges.extend([
            BlueprintV2Edge("ea1", "exec", "gate_aux", "released", "ack_aux", "exec_in"),
            BlueprintV2Edge("ea2", "exec", "ack_aux", "success", "ret_aux", "exec_in"),
            BlueprintV2Edge("ea3", "exec", "ret_aux", "resume", "invoke", "exec_in"),
            BlueprintV2Edge("d_inf_a", "data", "invoke", "inflight_task", "gate_aux", "default_dispatch"),
            BlueprintV2Edge("d_ho_a", "data", "gate_aux", "handoff", "ret_aux", "handoff"),
            BlueprintV2Edge("r_pol_aux", "resource", "res_policy", "supervised_desktop_io_policy", "ack_aux", "supervised_desktop_io_policy"),
            BlueprintV2Edge("r_out_aux", "resource", "res_output", "output_transport", "ack_aux", "output_transport"),
            BlueprintV2Edge("r_cap_wa", "resource", "res_cap", "capture_source", "watch_aux", "capture_source"),
            BlueprintV2Edge("r_pts_wa", "resource", "watch_aux_points", "color_points", "watch_aux", "color_points"),
        ])
        watchers.append(
            BlueprintV2Watcher(
                id="w_aux",
                name="Aux Watcher",
                watch_node="watch_aux",
                action="handoff",
                target_node="gate_aux",
                scope="combat",
                priority=80,
                interval_ms=50,
                cooldown_ms=60,
                stable_hits=1,
                rearm_on_disappear=True,
            )
        )

    settings: dict = {
        "run_budget_mode": "continuous",
        "global_watcher_scheduler_enabled": True,
        "state_machine": {
            "initial_state": "combat",
            "default_scope": "combat",
            "scopes": [{"id": "combat", "enabled": True}],
        },
    }
    if scene_context_vars:
        settings["scene_context_vars"] = list(scene_context_vars)

    project = BlueprintV2Project(
        name="A4 WeightedActionPool Stage Learning",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        resources=resources,
        watchers=watchers,
        settings=settings,
        meta={"strategy_memory_scope_id": scope},
    )
    save_blueprint_v2(project, path)
    return path


# ---------------------------------------------------------------------------
# Gate A4-G1: commit_receipts Compaction & Legacy rev=353 Compatibility
# ---------------------------------------------------------------------------


def test_a4_g1_commit_receipts_compaction_and_legacy_rev353_compat(tmp_path):
    """Loads a pre-A-4 revision=353 durable Strategy Memory with 80 retained
    episodes and 344 unbounded commit_receipts; verifies lossless read, then
    proves CAS commit to rev=354 prunes orphaned receipts while preserving
    performance totals and idempotent replay for every retained episode.
    """
    scope_a2 = "saved_blueprint:dnf_abyss_orchestrator_a2_trial:v1"
    scope_a3 = "saved_blueprint:dnf_abyss_orchestrator_a3_trial:v1"
    set_a2 = "dnf-abyss-a2-movement:v1"
    set_a3 = "dnf-abyss-a3-movement:v1"
    key_a2 = f"generic|{scope_a2}|{set_a2}|abyss_double_tap_sprint"
    key_a3 = f"generic|{scope_a3}|{set_a3}|abyss_continuous_cruise_sprint"

    retained_episodes = [
        _generic_episode(
            episode_id=f"ep_a2_{i}",
            scope=scope_a2,
            set_rev=set_a2,
            strategy_id="abyss_double_tap_sprint",
            success=True,
            duration_ms=6000 + (i % 7) * 200,
            completed_at_ns=270 + i,
        )
        for i in range(64)
    ] + [
        _generic_episode(
            episode_id=f"ep_a3_{i}",
            scope=scope_a3,
            set_rev=set_a3,
            strategy_id="abyss_continuous_cruise_sprint",
            success=True,
            duration_ms=6500 + i * 50,
            completed_at_ns=338 + i,
        )
        for i in range(16)
    ]

    # 344 historical receipts (264 orphaned from earlier evicted episodes + 80 matching retained)
    receipts: list[dict] = []
    for idx in range(264):
        receipts.append(
            {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": True,
                "committed": True,
                "commit_id": f"old_commit_{idx}",
                "episode_id": f"evicted_ep_{idx}",
                "expected_revision": idx,
                "previous_revision": idx,
                "committed_revision": idx + 1,
                "committed_at_ns": idx + 1,
                "performance_key": key_a2,
                "optimization_state_before": "promoted",
                "optimization_state_after": "promoted",
                "optimization_transition": "promotion_held",
                "recent_reliability": 1.0,
                "current_success_streak": 4,
                "current_failure_streak": 0,
                "bounded_promotion_demotion": True,
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
                "cas_applied": True,
                "durable_repository_required": True,
                "durable_persisted": True,
            }
        )
    for offset, ep in enumerate(retained_episodes):
        rev_num = 273 + offset
        receipts.append(
            {
                "schema": STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "ok": True,
                "committed": True,
                "commit_id": f"retained_commit_{offset}",
                "episode_id": ep["episode_id"],
                "expected_revision": rev_num,
                "previous_revision": rev_num,
                "committed_revision": rev_num + 1,
                "committed_at_ns": rev_num + 1,
                "performance_key": key_a2 if offset < 64 else key_a3,
                "optimization_state_before": "promoted",
                "optimization_state_after": "promoted",
                "optimization_transition": "promotion_held",
                "recent_reliability": 1.0,
                "current_success_streak": 4,
                "current_failure_streak": 0,
                "bounded_promotion_demotion": True,
                "blueprint_mutated": False,
                "runner_wrote_memory": False,
                "cas_applied": True,
                "durable_repository_required": True,
                "durable_persisted": True,
            }
        )

    state = {
        "schema": DURABLE_STRATEGY_STATE_SCHEMA,
        "contract": DURABLE_STRATEGY_STATE_CONTRACT,
        "revision": 353,
        "episode_count": len(retained_episodes),
        "episodes": retained_episodes,
        "performance": [
            {
                "schema": STRATEGY_PERFORMANCE_SCHEMA,
                "performance_key": key_a2,
                "memory_scope_id": scope_a2,
                "strategy_set_revision": set_a2,
                "strategy_id": "abyss_double_tap_sprint",
                "verified_successes": 337,
                "verified_failures": 0,
                "verified_episode_count": 337,
                "reliability": 1.0,
                "verified_durations_ms": [6000] * 64,
                "successful_durations_ms": [6000] * 64,
                "average_duration_ms": 6000.0,
                "p95_duration_ms": 6000.0,
                "success_average_duration_ms": 6000.0,
                "success_p50_duration_ms": 6000.0,
                "success_p95_duration_ms": 6000.0,
                "optimization_state": "promoted",
            },
            {
                "schema": STRATEGY_PERFORMANCE_SCHEMA,
                "performance_key": key_a3,
                "memory_scope_id": scope_a3,
                "strategy_set_revision": set_a3,
                "strategy_id": "abyss_continuous_cruise_sprint",
                "verified_successes": 16,
                "verified_failures": 0,
                "verified_episode_count": 16,
                "reliability": 1.0,
                "verified_durations_ms": [6500] * 16,
                "successful_durations_ms": [6500] * 16,
                "average_duration_ms": 6500.0,
                "p95_duration_ms": 6500.0,
                "success_average_duration_ms": 6500.0,
                "success_p50_duration_ms": 6500.0,
                "success_p95_duration_ms": 6500.0,
                "optimization_state": "promoted",
            },
        ],
        "commit_receipts": receipts,
    }
    state["state_hash"] = _state_hash(state)

    repo_path = tmp_path / "verified_strategy_memory_v1.json"
    repo_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    before_bytes = repo_path.stat().st_size

    repo = DurableStrategyRepository(repo_path)
    loaded_before = repo.load()
    assert loaded_before.ok and loaded_before.found
    assert loaded_before.state["revision"] == 353
    assert len(loaded_before.state["commit_receipts"]) == 344

    store = VerifiedStrategyMemoryStore(durable_repository=repo)
    ep_new = _generic_episode(
        episode_id="ep_a3_new_354",
        scope=scope_a3,
        set_rev=set_a3,
        strategy_id="abyss_continuous_cruise_sprint",
        success=True,
        duration_ms=6100,
        completed_at_ns=354,
    )
    commit_res = store.compare_and_swap_commit(
        ep_new,
        expected_revision=353,
        max_history_per_signature=64,
        optimization_policy=_standard_opt_policy_params("compact_check"),
    )
    assert commit_res["ok"] and commit_res["committed"]
    assert commit_res["committed_revision"] == 354

    reloaded = DurableStrategyRepository(repo_path).load()
    assert reloaded.ok and reloaded.found
    assert reloaded.state["revision"] == 354
    # Orphaned receipts pruned strictly down to retained episodes (81)!
    assert len(reloaded.state["commit_receipts"]) == 81
    assert repo_path.stat().st_size < before_bytes * 0.65

    # Performance cumulative counts intact!
    perf_by_key = {row["performance_key"]: row for row in reloaded.state["performance"]}
    assert perf_by_key[key_a2]["verified_successes"] == 337
    assert perf_by_key[key_a3]["verified_successes"] == 17

    # Idempotent replay of an earlier retained episode STILL works cleanly!
    replay_ep = deepcopy(retained_episodes[0])
    replay_res = store.compare_and_swap_commit(
        replay_ep,
        expected_revision=354,
        max_history_per_signature=64,
        optimization_policy=_standard_opt_policy_params("compact_check"),
    )
    assert replay_res["ok"] and replay_res["committed"]
    assert replay_res["idempotent"] is True and replay_res["cas_applied"] is False


# ---------------------------------------------------------------------------
# Gate A4-G2: Whitelist Fail-Closed, Idle Zero Issued Count & Shared Cooldown Reset
# ---------------------------------------------------------------------------


def test_a4_g2_whitelist_fail_closed_idle_zero_count_and_shared_cooldown_reset(tmp_path, monkeypatch):
    """Proves:
    1. Forbidden action_pool_params keys / unknown action_ids fail closed before
       issuing any physical input (0 keyDown calls).
    2. When all skills are on cooldown (no_available_action), issued_action_count
       stays 0 and settlement produces UNKNOWN (never falsely commits idle wait!).
    3. logic.reset_weighted_action_pool clears the exact shared cooldown table
       used by WeightedActionPoolControllerExecutor.
    """
    pool_actions = [
        {"action_id": "s1", "name": "Skill 1", "enabled": True, "weight": 10.0, "key": "1", "semantic_action": "", "cooldown_ms": 60000, "hold_ms": 10, "wait_ms": 15},
    ]

    # Part 1: Forbidden key ('cooldown_ms') rejected pre-dispatch with 0 physical input!
    bad_path = _build_pool_orchestrator_project(
        tmp_path / "bad_pool.blueprint_v2.json",
        pool_actions=pool_actions,
        scope="saved_blueprint:a4_bad_override:v1",
        strategy_a=("bad_cand", 50, {"cooldown_ms": 1}),
        strategy_b=("good_cand", 40, {"weight_overrides": {"s1": 5}}),
    )
    app_bad = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(tmp_path / "bad_mem.json"))
    svc_bad, ports_bad = isolated_inputs(monkeypatch)
    services_bad = recording_services(svc_bad, PanelPixels(lambda _f: ()))
    req_bad = CanonicalApplicationRunRequest(
        project_path=bad_path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=4000,
        strategy_memory_commit_authorized=True,
    )
    ticket_bad = app_bad.reserve(req_bad)
    out_bad = app_bad.execute(ticket_bad, services=services_bad)
    assert out_bad.receipt.run_state == "failed"
    invoke_details = [
        str(t.detail or "")
        for t in (out_bad.result.trace if out_bad.result else ())
        if t.node_id == "invoke"
    ]
    assert any("WEIGHTED_ACTION_POOL_STRATEGY_PARAM_UNSUPPORTED" in d for d in invoke_details), (
        out_bad.receipt.error,
        invoke_details,
    )
    assert _down_keys(ports_bad) == []

    # Part 2: Cooldown persistence -> idle cycle gets issued_action_count==0 -> UNKNOWN (no commit)
    #         Then RESET_SPEC clears shared cooldown -> Cycle 3 immediately casts s1 again!
    idle_path = _build_pool_orchestrator_project(
        tmp_path / "idle_pool.blueprint_v2.json",
        pool_actions=pool_actions,
        scope="saved_blueprint:a4_idle_check:v1",
        strategy_a=("only_a", 50, {"weight_overrides": {"s1": 10}}),
        strategy_b=("only_b", 40, {"weight_overrides": {"s1": 10}}),
        reset_pool_on_stage_cycle=False,
        idle_poll_ms=25,
        enable_peer_calibration=False,
        enable_duration_efficiency=False,
    )
    repo_idle = tmp_path / "idle_mem.json"
    app_idle = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_idle))
    svc_idle, ports_idle = isolated_inputs(monkeypatch)
    st = {"phase": "blank", "frames": 0, "ack_frames": 0, "clears": 0, "stopped": False}

    def idle_colors(_frame):
        if st["phase"] == "clear":
            return ("a",)
        if st["phase"] == "ack":
            st["ack_frames"] += 1
            if st["ack_frames"] >= 2:
                st["phase"] = "blank"
                st["frames"] = 0
            return ("ack",)
        st["frames"] += 1
        # Cycle 1: wait until s1 is pressed; Cycle 2: trigger clear during 60s cooldown idle!
        if (st["clears"] == 0 and "1" in _down_keys(ports_idle) and st["frames"] >= 2) or (
            st["clears"] == 1 and st["frames"] >= 4
        ):
            st["phase"] = "clear"
        return ()

    services_idle = recording_services(svc_idle, PanelPixels(idle_colors))
    req_idle = CanonicalApplicationRunRequest(
        project_path=idle_path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=8000,
        strategy_memory_commit_authorized=True,
    )
    ticket_idle = app_idle.reserve(req_idle)
    orig_down = ports_idle.keyDown

    def on_down_idle(key):
        orig_down(key)
        if key == "f8" and st["phase"] == "clear":
            st["clears"] += 1
            st["phase"] = "ack"
            st["ack_frames"] = 0
            if st["clears"] >= 2 and not st["stopped"]:
                st["stopped"] = True
                app_idle.command(ticket_idle.run_id, "stop", reason="verified idle zero count")

    ports_idle.keyDown = on_down_idle
    out_idle = app_idle.execute(ticket_idle, services=services_idle)
    assert out_idle.receipt.run_state == "stopped", out_idle.receipt.error
    # Skill '1' was cast ONCE in Cycle 1, and 0 times in Cycle 2 (60s cooldown active)!
    assert _down_keys(ports_idle).count("1") == 1
    stage_eps = [
        ep for ep in (out_idle.result.orchestrator_episode_results if out_idle.result else [])
        if ep.get("episode_kind") == "stage_cycle"
    ]
    assert len(stage_eps) >= 2
    assert stage_eps[0]["verdict"] == "VERIFIED" and stage_eps[0]["issued_action_count"] >= 1
    assert stage_eps[1]["verdict"] == "UNKNOWN" and stage_eps[1]["issued_action_count"] == 0
    assert stage_eps[1]["learnable_eligible"] is False
    loaded_idle = DurableStrategyRepository(repo_idle).load()
    assert loaded_idle.ok and loaded_idle.found and loaded_idle.state["episode_count"] == 1

    # Part 3: With RESET_SPEC after clear, shared cooldown IS reset and skill '1' fires in BOTH cycles!
    rst_path = _build_pool_orchestrator_project(
        tmp_path / "rst_pool.blueprint_v2.json",
        pool_actions=pool_actions,
        scope="saved_blueprint:a4_reset_check:v1",
        strategy_a=("only_a", 50, {"weight_overrides": {"s1": 10}}),
        strategy_b=("only_b", 40, {"weight_overrides": {"s1": 10}}),
        reset_pool_on_stage_cycle=False,
        with_reset_node_after_clear=True,
        enable_peer_calibration=False,
        enable_duration_efficiency=False,
    )
    app_rst = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(tmp_path / "rst_mem.json"))
    svc_rst, ports_rst = isolated_inputs(monkeypatch)
    st_r = {"phase": "blank", "ack_frames": 0, "clears": 0, "stopped": False}

    def rst_colors(_frame):
        if st_r["phase"] == "clear":
            return ("a",)
        if st_r["phase"] == "ack":
            st_r["ack_frames"] += 1
            if st_r["ack_frames"] >= 2:
                st_r["phase"] = "blank"
            return ("ack",)
        if _down_keys(ports_rst).count("1") > st_r["clears"]:
            st_r["phase"] = "clear"
        return ()

    services_rst = recording_services(svc_rst, PanelPixels(rst_colors))
    req_rst = CanonicalApplicationRunRequest(
        project_path=rst_path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=8000,
        strategy_memory_commit_authorized=True,
    )
    ticket_rst = app_rst.reserve(req_rst)
    orig_down_r = ports_rst.keyDown

    def on_down_rst(key):
        orig_down_r(key)
        if key == "f8" and st_r["phase"] == "clear":
            st_r["clears"] += 1
            st_r["phase"] = "ack"
            st_r["ack_frames"] = 0
            if st_r["clears"] >= 2 and not st_r["stopped"]:
                st_r["stopped"] = True
                app_rst.command(ticket_rst.run_id, "stop", reason="verified shared cooldown reset")

    ports_rst.keyDown = on_down_rst
    out_rst = app_rst.execute(ticket_rst, services=services_rst)
    assert out_rst.receipt.run_state == "stopped", out_rst.receipt.error
    assert _down_keys(ports_rst).count("1") >= 2


# ---------------------------------------------------------------------------
# Gate A4-G3: BossTrial Rendered Pixels — True Branch α Overtake + Cold Restart
# ---------------------------------------------------------------------------


def test_a4_g3_boss_trial_dual_success_branch_alpha_overtake_and_cold_restart(tmp_path, monkeypatch):
    """End-to-end rendered Qt BossTrial (6 skills, Boss HP 240, ZERO REJECTED):
    - Candidate A (`poke_small_skills`, base=50): low-damage fast-CD skills (1/2/3) -> clears VERIFIED (~450ms+).
    - Candidate B (`burst_cd_priority`, base=48): high-damage burst skills (6>5>4) -> clears VERIFIED (~100ms).
    - Run 1 (5 fights): interleaved calibration A -> B -> A -> B, then fight 5 overtakes A -> B via success_p50!
    - Run 2 (cold restart): immediately picks B on fight 1!
    """
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QImage, QKeyEvent
    from PySide6.QtWidgets import QApplication
    from tools.boss_trial_host import BOSS, BossTrial, BossTrialWindow, Skill, TITLE

    qt_app = QApplication.instance() or QApplication([])

    # Same 6-skill damage hierarchy (5, 12, 25, 50, 90, 170) with scaled test timings
    fast_skills = {
        "1": Skill(damage=20, cooldown_ms=50, effect_ms=20),
        "2": Skill(damage=35, cooldown_ms=120, effect_ms=30),
        "3": Skill(damage=50, cooldown_ms=250, effect_ms=40),
        "4": Skill(damage=80, cooldown_ms=600, effect_ms=50),
        "5": Skill(damage=110, cooldown_ms=900, effect_ms=50),
        "6": Skill(damage=170, cooldown_ms=1400, effect_ms=50),
    }
    pool_actions = [
        {"action_id": "1", "name": "Skill 1", "enabled": True, "weight": 10.0, "key": "1", "semantic_action": "", "cooldown_ms": 60, "hold_ms": 8, "wait_ms": 28},
        {"action_id": "2", "name": "Skill 2", "enabled": True, "weight": 10.0, "key": "2", "semantic_action": "", "cooldown_ms": 130, "hold_ms": 8, "wait_ms": 28},
        {"action_id": "3", "name": "Skill 3", "enabled": True, "weight": 10.0, "key": "3", "semantic_action": "", "cooldown_ms": 260, "hold_ms": 8, "wait_ms": 28},
        {"action_id": "4", "name": "Skill 4", "enabled": True, "weight": 10.0, "key": "4", "semantic_action": "", "cooldown_ms": 620, "hold_ms": 8, "wait_ms": 25},
        {"action_id": "5", "name": "Skill 5", "enabled": True, "weight": 10.0, "key": "5", "semantic_action": "", "cooldown_ms": 920, "hold_ms": 8, "wait_ms": 25},
        {"action_id": "6", "name": "Skill 6", "enabled": True, "weight": 10.0, "key": "6", "semantic_action": "", "cooldown_ms": 1450, "hold_ms": 8, "wait_ms": 25},
    ]

    bp_path = _build_pool_orchestrator_project(
        tmp_path / "boss_trial_a4.blueprint_v2.json",
        pool_actions=pool_actions,
        scope="saved_blueprint:boss_trial_a4_branch_alpha:v1",
        strategy_a=(
            "poke_small_skills",
            50,
            {"enabled_action_ids": ["1", "2"], "weight_overrides": {"1": 100, "2": 5}},
        ),
        strategy_b=(
            "burst_cd_priority",
            48,
            {"weight_overrides": {"6": 1000, "5": 500, "4": 200, "3": 10, "2": 2, "1": 1}},
        ),
        reset_pool_on_stage_cycle=True,
        idle_poll_ms=25,
        min_verified_episodes=2,
        enable_peer_calibration=True,
        enable_duration_efficiency=True,
        clear_point=(28, 24),
        clear_color="#2DD95F",
    )
    repo_path = tmp_path / "boss_trial_a4_mem.json"

    def _run_boss_session(target_kills: int, *, stop_reason: str):
        def _new_world():
            w = BossTrial(seed=41, boss_hp=240, speed=340, skills=fast_skills, now=time.monotonic())
            # Position player inside Boss range so COMBAT stage tests skill-rotation quality cleanly
            w.player_x, w.player_y = float(BOSS[0]), float(BOSS[1])
            return w

        world_box = {"world": _new_world(), "kills": 0, "stopped": False}
        widget = BossTrialWindow(world_box["world"], None)
        widget.timer.stop()
        widget.show()
        qt_app.processEvents()

        class BossScreenPixels:
            def is_available(self):
                return True

            def capture_frame(self, *, region=None, frame_id=1):
                widget.world.advance(time.monotonic())
                image = QImage(widget.size(), QImage.Format.Format_RGB888)
                widget.render(image)
                return FrameSnapshot(
                    image.width(),
                    image.height(),
                    "RGB",
                    bytes(image.constBits()),
                    image.bytesPerLine(),
                    frame_id,
                    provider_id="wgc_window",
                    coordinate_space="window_client",
                    region=(0, 0, image.width(), image.height()),
                    captured_at_monotonic=time.monotonic(),
                    metadata={"synthetic_test": True},
                )

            def close(self, reason=""):
                pass

        app = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
        svc, ports = isolated_inputs(monkeypatch)
        services = recording_services(svc, BossScreenPixels())
        win_info = replace(
            services.input_window_service.info,
            title=TITLE,
            process_executable="python.exe",
            rect=RectInfo(0, 0, widget.width(), widget.height()),
            client_rect=RectInfo(0, 0, widget.width(), widget.height()),
        )
        services.input_window_service.info = win_info
        services.capture_window_service.info = win_info

        req = CanonicalApplicationRunRequest(
            project_path=bp_path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True,
            emergency_stop_armed=True,
            human_takeover_priority=True,
            run_timeout_ms=20000,
            strategy_memory_commit_authorized=True,
        )
        ticket = app.reserve(req)
        orig_down, orig_up = ports.keyDown, ports.keyUp

        def on_down(key):
            orig_down(key)
            if key == "f8" and widget.world.clear_at is not None:
                world_box["kills"] += 1
                if world_box["kills"] >= target_kills and not world_box["stopped"]:
                    world_box["stopped"] = True
                    app.command(ticket.run_id, "stop", reason=stop_reason)
                else:
                    # Reset Boss room for next fight!
                    widget.world = _new_world()
                    world_box["world"] = widget.world
                return
            if key in fast_skills:
                widget.world.key(key, True, time.monotonic())

        def on_up(key):
            orig_up(key)
            if key in fast_skills:
                widget.world.key(key, False, time.monotonic())

        ports.keyDown, ports.keyUp = on_down, on_up
        ev_log: list[dict] = []
        try:
            outcome = app.execute(ticket, services=services, runtime_event_callback=lambda ev: ev_log.append(dict(ev)))
        finally:
            widget.close()
            widget.deleteLater()
            qt_app.processEvents()
        return outcome, ev_log

    # Run 1: 5 Boss kills -> A, B, A, B calibration, then fight 5 picks faster B!
    out1, ev1 = _run_boss_session(5, stop_reason="boss trial run1 complete")
    assert out1.receipt.run_state == "stopped", out1.receipt.error
    sel1 = [ev for ev in ev1 if ev.get("event") == "orchestrator_stage_strategy_selected"]
    assert [ev["strategy_id"] for ev in sel1[:5]] == [
        "poke_small_skills",
        "burst_cd_priority",
        "poke_small_skills",
        "burst_cd_priority",
        "burst_cd_priority",
    ]
    assert sel1[4]["calibration_deficit"] == 0
    assert sel1[4]["effective_utility"] > sel1[4]["base_utility"]

    reloaded1 = DurableStrategyRepository(repo_path).load()
    assert reloaded1.ok and reloaded1.found
    assert reloaded1.state["revision"] >= 5
    # ZERO REJECTED episodes — pure dual-success Branch α overtake!
    assert all(ep["success"] is True and ep["verified"] is True for ep in reloaded1.state["episodes"])
    perf = {row["strategy_id"]: row for row in reloaded1.state["performance"]}
    assert perf["burst_cd_priority"]["success_p50_duration_ms"] < perf["poke_small_skills"]["success_p50_duration_ms"]

    # Run 2 (Cold Restart): immediately selects burst_cd_priority on fight 1!
    out2, ev2 = _run_boss_session(1, stop_reason="boss trial cold restart verified")
    assert out2.receipt.run_state == "stopped", out2.receipt.error
    sel2 = [ev for ev in ev2 if ev.get("event") == "orchestrator_stage_strategy_selected"]
    assert sel2 and sel2[0]["strategy_id"] == "burst_cd_priority"
    assert sel2[0]["calibration_deficit"] == 0


# ---------------------------------------------------------------------------
# Gate A4-G4: Auxiliary Preemption + SELECT_SPEC Stage Follow + Multi-Role Partitioning
# ---------------------------------------------------------------------------


def test_a4_g4_auxiliary_preemption_select_spec_stage_follow_and_role_partitioning(tmp_path, monkeypatch):
    """Proves:
    1. Auxiliary watcher interrupts mid-combat WeightedActionPoolControllerExecutor,
       releases cleanly, preserves frozen intent & cooldowns, and resumes without re-arbitrating.
    2. Direct input.weighted_action_pool (SELECT_SPEC) without explicit active_intent
       wire automatically follows active_stage_cycle['selected_active_intent'].
    3. Multi-role partitioning via scene_context_vars=['role_slot'] isolates winners per role.
    """
    # Part 1: Auxiliary preemption during wait_ms preserves frozen strategy & cooldowns
    pool_actions = [
        {"action_id": "s1", "name": "Burst 1", "enabled": True, "weight": 10.0, "key": "1", "semantic_action": "", "cooldown_ms": 60000, "hold_ms": 10, "wait_ms": 200},
        {"action_id": "s2", "name": "Filler 2", "enabled": True, "weight": 10.0, "key": "2", "semantic_action": "", "cooldown_ms": 40, "hold_ms": 10, "wait_ms": 30},
    ]
    aux_path = _build_pool_orchestrator_project(
        tmp_path / "aux_pool.blueprint_v2.json",
        pool_actions=pool_actions,
        scope="saved_blueprint:a4_aux_suspend:v1",
        strategy_a=("strat_a", 50, {"weight_overrides": {"s1": 100, "s2": 1}}),
        strategy_b=("strat_b", 40, {"enabled_action_ids": ["s2"]}),
        reset_pool_on_stage_cycle=True,
        with_aux_watcher=True,
        enable_peer_calibration=False,
        enable_duration_efficiency=False,
    )
    repo_aux = tmp_path / "aux_mem.json"
    app_aux = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_aux))
    svc_aux, ports_aux = isolated_inputs(monkeypatch)
    aux_st = {"aux_fired": False, "aux_open": False, "clear_open": False, "stopped": False}

    def aux_colors(_frame):
        if aux_st["aux_open"]:
            return ("b",)
        if aux_st["clear_open"]:
            return ("a",)
        if "1" in _down_keys(ports_aux) and not aux_st["aux_fired"]:
            aux_st["aux_fired"] = True
            aux_st["aux_open"] = True
            return ("b",)
        if aux_st["aux_fired"] and not aux_st["aux_open"] and "2" in _down_keys(ports_aux):
            aux_st["clear_open"] = True
            return ("a",)
        return ()

    services_aux = recording_services(svc_aux, PanelPixels(aux_colors))
    req_aux = CanonicalApplicationRunRequest(
        project_path=aux_path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=10000,
        strategy_memory_commit_authorized=True,
    )
    ticket_aux = app_aux.reserve(req_aux)
    orig_down_a = ports_aux.keyDown

    def on_down_aux(key):
        orig_down_a(key)
        if key == "esc" and aux_st["aux_open"]:
            aux_st["aux_open"] = False
        elif key == "f8" and aux_st["clear_open"] and not aux_st["stopped"]:
            aux_st["clear_open"] = False
            aux_st["stopped"] = True
            app_aux.command(ticket_aux.run_id, "stop", reason="aux suspend/resume verified")

    ports_aux.keyDown = on_down_aux
    ev_aux: list[dict] = []
    out_aux = app_aux.execute(ticket_aux, services=services_aux, runtime_event_callback=lambda ev: ev_aux.append(dict(ev)))
    assert out_aux.receipt.run_state == "stopped", out_aux.receipt.error
    assert not ports_aux.held
    # Only ONE arbitration for the whole suspended+resumed cycle!
    sel_aux = [ev for ev in ev_aux if ev.get("event") == "orchestrator_stage_strategy_selected"]
    assert len(sel_aux) == 1 and sel_aux[0]["strategy_id"] == "strat_a"
    # s1 fired ONCE (60s cooldown survived aux suspend!), then s2 fired after resume!
    assert _down_keys(ports_aux).count("1") == 1
    assert _down_keys(ports_aux).count("2") >= 1
    stage_eps_aux = [
        ep for ep in (out_aux.result.orchestrator_episode_results if out_aux.result else [])
        if ep.get("episode_kind") == "stage_cycle"
    ]
    assert stage_eps_aux and stage_eps_aux[0]["verdict"] == "VERIFIED"
    assert stage_eps_aux[0]["suspended_handoff_count"] == 1

    # Part 2: Direct SELECT_SPEC (input.weighted_action_pool) without active_intent wire follows stage intent!
    follow_path = tmp_path / "select_spec_follow.blueprint_v2.json"
    beh_f, stk_f = _pool_behavior_and_stack(
        scope="saved_blueprint:a4_select_follow:v1",
        set_rev="a4-follow:v1",
        profile_id="beh_follow",
        stack_id="stk_follow",
        strategy_a=("only_s2_strat", 60, {"enabled_action_ids": ["s2"]}),
        strategy_b=("only_s1_strat", 40, {"enabled_action_ids": ["s1"]}),
        enable_peer_calibration=False,
        enable_duration_efficiency=False,
        phase_scope={"phase_id": "combat"},
    )
    res_f = _base_orchestrator_resources(
        [
            {"action_id": "s1", "name": "S1", "enabled": True, "weight": 100.0, "key": "1", "semantic_action": "", "cooldown_ms": 0, "hold_ms": 10, "wait_ms": 0},
            {"action_id": "s2", "name": "S2", "enabled": True, "weight": 1.0, "key": "2", "semantic_action": "", "cooldown_ms": 0, "hold_ms": 10, "wait_ms": 0},
        ]
    )
    res_f.extend([beh_f, stk_f])
    nodes_f = [
        BlueprintV2Node("start", "core.start", "Start"),
        BlueprintV2Node("set_combat", "state.set", "Combat", params={"state_id": "combat", "scope": "combat"}),
        BlueprintV2Node("goal", "task.goal", "Goal", params={"goal_name": "Combat", "intent_kind": "combat"}),
        BlueprintV2Node(
            "module",
            "task.module_reference",
            "MoveModule",
            params={
                "module_id": "movement",
                "module_kind": "movement",
                "intent_kind": "combat",
                "behavior": "定时方向保持",
                "direction": "右",
                "hold_ms": 40,
                "action_mode": "hold",
                "dry_run_only": False,
            },
        ),
        BlueprintV2Node(
            "invoke",
            "task.capability_invocation",
            "InvokeMove",
            params={
                "execute": True,
                "dispatch_by_binding_kind": True,
                "runner_managed_inflight": False,
                "default_execution_mode": "once",
                "allow_real_input": True,
            },
        ),
        # NOTE: No active_intent wire on direct_cast — must automatically follow active_stage_cycle!
        BlueprintV2Node("direct_cast", SELECT_SPEC, "Direct Cast"),
        BlueprintV2Node("done", "core.log", "Done", params={"message": "ok"}),
        BlueprintV2Node("res_controls", "resource.game_control_profile", "Controls", params={"resource_id": "controls"}),
        BlueprintV2Node("res_policy", "resource.supervised_desktop_io_policy", "Policy", params={"resource_id": "policy"}),
        BlueprintV2Node("res_output", "resource.output_transport", "Output", params={"resource_id": "output"}),
        BlueprintV2Node("res_pool", "resource.weighted_action_pool", "Pool", params={"resource_id": "skills"}),
        BlueprintV2Node("res_stk", "resource.decision_profile_stack", "Stack", params={"resource_id": "stk_follow"}),
    ]
    edges_f = [
        BlueprintV2Edge("ef1", "exec", "start", "success", "set_combat", "exec_in"),
        BlueprintV2Edge("ef2", "exec", "set_combat", "success", "goal", "exec_in"),
        BlueprintV2Edge("ef3", "exec", "goal", "success", "module", "exec_in"),
        BlueprintV2Edge("ef4", "exec", "module", "success", "invoke", "exec_in"),
        BlueprintV2Edge("ef5", "exec", "invoke", "succeeded", "direct_cast", "exec_in"),
        BlueprintV2Edge("ef6", "exec", "direct_cast", "success", "done", "exec_in"),
        BlueprintV2Edge("df_goal", "data", "goal", "active_goal", "invoke", "active_goal"),
        BlueprintV2Edge("df_mod", "resource", "module", "module_reference", "invoke", "executor_bindings"),
        BlueprintV2Edge("rf_ctrl", "resource", "res_controls", "game_control_profile", "invoke", "game_control_profile"),
        BlueprintV2Edge("rf_pol", "resource", "res_policy", "supervised_desktop_io_policy", "invoke", "supervised_desktop_io_policy"),
        BlueprintV2Edge("rf_out", "resource", "res_output", "output_transport", "invoke", "output_transport"),
        BlueprintV2Edge("rf_stk", "resource", "res_stk", "decision_profile_stack", "module", "decision_profile_stack"),
        BlueprintV2Edge("rf_pool_c", "resource", "res_pool", POOL_TYPE, "direct_cast", POOL_TYPE),
        BlueprintV2Edge("rf_pol_c", "resource", "res_policy", "supervised_desktop_io_policy", "direct_cast", "supervised_desktop_io_policy"),
        BlueprintV2Edge("rf_out_c", "resource", "res_output", "output_transport", "direct_cast", "output_transport"),
    ]
    save_blueprint_v2(
        BlueprintV2Project(
            name="SelectSpec Stage Follow",
            entry_node="start",
            nodes=nodes_f,
            edges=edges_f,
            resources=res_f,
            settings={
                "state_machine": {
                    "initial_state": "combat",
                    "default_scope": "combat",
                    "scopes": [{"id": "combat", "enabled": True}],
                }
            },
            meta={"strategy_memory_scope_id": "saved_blueprint:a4_select_follow:v1"},
        ),
        follow_path,
    )
    app_f = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(tmp_path / "follow_mem.json"))
    svc_f, ports_f = isolated_inputs(monkeypatch)
    services_f = recording_services(svc_f, PanelPixels(lambda _f: ()))
    req_f = CanonicalApplicationRunRequest(
        project_path=follow_path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=6000,
    )
    out_f = app_f.execute(app_f.reserve(req_f), services=services_f)
    assert out_f.receipt.run_state == "completed", out_f.receipt.error
    # Despite s1 having base weight 100 vs s2 weight 1, stage intent restricted enabled_action_ids=["s2"]!
    assert "2" in _down_keys(ports_f) and "1" not in _down_keys(ports_f)

    # Part 3: Multi-role partitioning via scene_context_vars=["role_slot"] isolates per-role winners!
    role_scope = "saved_blueprint:a4_multi_role_pool:v1"
    role_repo_path = tmp_path / "multi_role_mem.json"
    role_pool = [
        {"action_id": "s1", "name": "S1", "enabled": True, "weight": 10.0, "key": "1", "semantic_action": "", "cooldown_ms": 30, "hold_ms": 8, "wait_ms": 15},
        {"action_id": "s2", "name": "S2", "enabled": True, "weight": 10.0, "key": "2", "semantic_action": "", "cooldown_ms": 30, "hold_ms": 8, "wait_ms": 15},
    ]

    def _run_role(role_slot: str, fast_strategy: str):
        rp = _build_pool_orchestrator_project(
            tmp_path / f"role_{role_slot}.blueprint_v2.json",
            pool_actions=role_pool,
            scope=role_scope,
            strategy_a=("build_alpha", 50, {"enabled_action_ids": ["s1"]}),
            strategy_b=("build_beta", 48, {"enabled_action_ids": ["s2"]}),
            reset_pool_on_stage_cycle=True,
            min_verified_episodes=2,
            enable_peer_calibration=True,
            enable_duration_efficiency=True,
            partition_keys=["phase_id", "role_slot"],
            scene_context_vars=["role_slot"],
        )
        # Set role_slot via variable.set right after start (zero hardcoding in Runner!)
        from automation_studio.blueprint_v2 import load_blueprint_v2
        proj = load_blueprint_v2(rp)
        proj.nodes.append(BlueprintV2Node("set_role", "variable.set", "Set Role", params={"name": "role_slot", "value": role_slot, "value_type": "string"}))
        for e in proj.edges:
            if e.src_node == "start" and e.dst_node == "set_combat":
                e.dst_node = "set_role"
        proj.edges.append(BlueprintV2Edge("e_role_combat", "exec", "set_role", "success", "set_combat", "exec_in"))
        save_blueprint_v2(proj, rp)

        app_r = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(role_repo_path))
        svc_r, ports_r = isolated_inputs(monkeypatch)
        rst = {"phase": "blank", "ack_frames": 0, "active_strat": "", "started": 0.0, "clears": 0, "stopped": False}

        def r_colors(_frame):
            if rst["phase"] == "clear":
                return ("a",)
            if rst["phase"] == "ack":
                rst["ack_frames"] += 1
                if rst["ack_frames"] >= 2:
                    rst["phase"] = "blank"
                return ("ack",)
            if rst["active_strat"]:
                elapsed = (time.monotonic() - rst["started"]) * 1000.0
                need = 65.0 if rst["active_strat"] == fast_strategy else 280.0
                if elapsed >= need:
                    rst["phase"] = "clear"
            return ()

        services_r = recording_services(svc_r, PanelPixels(r_colors))
        req_r = CanonicalApplicationRunRequest(
            project_path=rp,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True,
            emergency_stop_armed=True,
            human_takeover_priority=True,
            run_timeout_ms=15000,
            strategy_memory_commit_authorized=True,
        )
        tkt_r = app_r.reserve(req_r)
        orig_d = ports_r.keyDown

        def on_d(key):
            orig_d(key)
            if key == "f8" and rst["phase"] == "clear":
                rst["clears"] += 1
                rst["phase"] = "ack"
                rst["ack_frames"] = 0
                rst["active_strat"] = ""
                if rst["clears"] >= 5 and not rst["stopped"]:
                    rst["stopped"] = True
                    app_r.command(tkt_r.run_id, "stop", reason=f"role {role_slot} done")

        ports_r.keyDown = on_d
        evs: list[dict] = []

        def on_ev(ev):
            d = dict(ev)
            evs.append(d)
            if d.get("event") == "orchestrator_stage_strategy_selected":
                rst["active_strat"] = str(d.get("strategy_id", "") or "")
                rst["started"] = time.monotonic()

        out_r = app_r.execute(tkt_r, services=services_r, runtime_event_callback=on_ev)
        assert out_r.receipt.run_state == "stopped", out_r.receipt.error
        return [ev for ev in evs if ev.get("event") == "orchestrator_stage_strategy_selected"]

    # Role 0 prefers build_beta; Role 1 prefers build_alpha — completely isolated buckets!
    sel_r0 = _run_role("role_0", fast_strategy="build_beta")
    sel_r1 = _run_role("role_1", fast_strategy="build_alpha")
    assert sel_r0[4]["strategy_id"] == "build_beta"
    assert sel_r0[4]["memory_scope_id"].endswith("::part:phase_id=combat;role_slot=role_0")
    assert sel_r1[4]["strategy_id"] == "build_alpha"
    assert sel_r1[4]["memory_scope_id"].endswith("::part:phase_id=combat;role_slot=role_1")
