from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import shutil
import time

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
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.controller_product import (
    ControllerProductError,
    TimedDirectionalActionControllerExecutor,
)
from automation_studio.game_control_profile import GameControlProfile
from automation_studio.nodes.task_flow import resolve_timed_directional_controller_params
from automation_studio.services.window_service import RectInfo
from automation_studio.runtime_plan.models import RuntimeNode
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from automation_studio.weighted_action_pool import (
    apply_weighted_action_pool_strategy_overrides,
)
from tests.test_scoped_watcher_handoff import (
    PanelPixels,
    recording_services,
    watched_project,
)
from tests.test_task_flow_timed_directional_action import isolated_inputs
from tests.test_weighted_action_pool import (
    Window as PoolWindow,
    add_pool as add_weighted_pool,
    add_selector as add_weighted_selector,
    link as weighted_link,
    product_project as weighted_product_project,
    resource as weighted_pool_resource,
)

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "a2_orchestrator_parameterized_strategy_selection",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _standard_opt_policy_params(policy_id: str) -> dict:
    return {
        "schema": "strategy_optimization_policy_v0_1",
        "policy_id": policy_id,
        "min_verified_episodes": 2,
        "minimum_stable_window_ms": 0,
        "max_history_per_signature": 64,
        "reliability_first": True,
        "reject_user_correction": True,
        "require_downstream_consumption": False,
        "require_binding_verified": False,
        "cas_commit_required": True,
        "bounded_promotion_demotion": True,
        "recent_window_size": 4,
        "promotion_min_recent_successes": 2,
        "promotion_recent_reliability_floor": 0.75,
        "demotion_consecutive_failures": 2,
        "rehabilitation_consecutive_successes": 2,
    }


def _make_ab_behavior_and_stack(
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
    state_bias: int = 5,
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


# ---------------------------------------------------------------------------
# 1. Parameter Whitelist & Fail-Closed Admission (TimedDirectional)
# ---------------------------------------------------------------------------


def test_a2_01_timed_directional_param_whitelist_and_fail_closed(tmp_path, monkeypatch):
    base = {
        "directions": ["move_right"],
        "hold_ms": 1000,
        "action_mode": "hold",
        "tap_hold_ms": 40,
        "tap_gap_ms": 50,
    }
    eff, applied = resolve_timed_directional_controller_params(
        base,
        {
            "direction": "左",
            "action_mode": "double_tap_hold",
            "hold_ms": 2500,
            "tap_hold_ms": 30,
            "tap_gap_ms": 45,
        },
    )
    assert eff["directions"] == ("move_left",)
    assert eff["action_mode"] == "double_tap_hold"
    assert eff["hold_ms"] == 2500
    assert eff["tap_hold_ms"] == 30
    assert eff["tap_gap_ms"] == 45
    assert set(applied) == {"direction", "directions", "action_mode", "hold_ms", "tap_hold_ms", "tap_gap_ms"}

    # Forbidden / non-whitelisted keys MUST fail closed!
    for bad_params in (
        {"key": "x"},
        {"physical_key": "space"},
        {"output_transport": "raw_hid"},
        {"window_handle": 12345},
        {"real_input": True},
        {"priority": 999},
    ):
        with pytest.raises(ValueError, match="TIMED_DIRECTIONAL_ADMITTED_CONTROLLER_PARAM_UNSUPPORTED"):
            resolve_timed_directional_controller_params(base, bad_params)

    # Out-of-range / invalid values MUST fail closed!
    for bad_range in (
        {"hold_ms": 0},
        {"hold_ms": 120001},
        {"tap_hold_ms": 1001},
        {"tap_gap_ms": 2001},
        {"action_mode": "teleport"},
        {"direction": "斜前方"},
        {"directions": ["attack"]},
    ):
        with pytest.raises(ValueError):
            resolve_timed_directional_controller_params(base, bad_range)

    # End-to-end Runner check: illegal controller_params fails closed BEFORE issuing any input or committing memory!
    bp_dir = tmp_path / "illegal_param_bp"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)
    scope = "saved_blueprint:a2_illegal_param_test:v1"
    project.meta["strategy_memory_scope_id"] = scope
    beh, stk = _make_ab_behavior_and_stack(
        scope=scope,
        set_rev="a2-illegal:v1",
        profile_id="beh_illegal",
        stack_id="stk_illegal",
        strategy_a=("bad_key_override", 50, {"key": "f12", "hold_ms": 100}),
        strategy_b=("safe_walk", 10, {"direction": "右", "hold_ms": 100}),
    )
    project.resources.extend([beh, stk])
    project.nodes.extend([
        BlueprintV2Node("res_stk", "resource.decision_profile_stack", "Stack", params={"resource_id": "stk_illegal"}),
        BlueprintV2Node("res_pol", "resource.strategy_optimization_policy", "Pol", params=_standard_opt_policy_params("strategy.utility.beh_illegal")),
    ])
    project.edges.extend([
        BlueprintV2Edge("r_stk_mod", "resource", "res_stk", "decision_profile_stack", "module", "decision_profile_stack"),
        BlueprintV2Edge("r_pol_mod", "resource", "res_pol", "strategy_optimization_policy", "module", "optimization_policy"),
    ])
    save_blueprint_v2(project, path)

    repo_path = tmp_path / "mem_illegal.json"
    app = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
    service, ports = isolated_inputs(monkeypatch)
    provider = PanelPixels(lambda _f: ())
    services = recording_services(service, provider)
    req = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=3000,
        strategy_memory_commit_authorized=True,
    )
    outcome = app.execute(app.reserve(req), services=services)
    # Zero physical keys issued and zero strategy memory commits!
    assert ports.events == []
    assert not ports.held
    assert not repo_path.exists()
    dispatch_res = outcome.result.goal_dispatch_results.get("invoke", {})
    assert "TIMED_DIRECTIONAL_ADMITTED_CONTROLLER_PARAM_UNSUPPORTED" in str(dispatch_res.get("detail", ""))


# ---------------------------------------------------------------------------
# 2. WeightedActionPool Generic Strategy Parameter Overrides & Fail-Closed
# ---------------------------------------------------------------------------


def test_a2_02_weighted_action_pool_strategy_override_and_fail_closed(tmp_path):
    actions = [
        {"action_id": "skill_q", "name": "Q", "key": "q", "weight": 10.0, "cooldown_ms": 1000, "hold_ms": 40, "wait_ms": 0, "enabled": True},
        {"action_id": "skill_w", "name": "W", "key": "w", "weight": 10.0, "cooldown_ms": 1000, "hold_ms": 40, "wait_ms": 0, "enabled": True},
    ]
    overridden, applied = apply_weighted_action_pool_strategy_overrides(
        actions,
        {"weight_overrides": {"skill_w": 50.0}, "enabled_action_ids": ["skill_w"]},
    )
    assert [a["action_id"] for a in overridden if a["enabled"]] == ["skill_w"]
    assert overridden[1]["weight"] == 50.0
    assert overridden[1]["key"] == "w"  # key never mutated
    assert overridden[1]["cooldown_ms"] == 1000  # cooldown never mutated
    assert applied == {"weight_overrides": {"skill_w": 50.0}, "enabled_action_ids": ["skill_w"]}

    # Forbidden keys & unknown action_ids MUST fail closed!
    with pytest.raises(ValueError, match="WEIGHTED_ACTION_POOL_STRATEGY_PARAM_UNSUPPORTED"):
        apply_weighted_action_pool_strategy_overrides(actions, {"key": "f1"})
    with pytest.raises(ValueError, match="WEIGHTED_ACTION_POOL_STRATEGY_UNKNOWN_ACTION_ID"):
        apply_weighted_action_pool_strategy_overrides(actions, {"weight_overrides": {"ghost_skill": 10.0}})
    with pytest.raises(ValueError, match="WEIGHTED_ACTION_POOL_STRATEGY_UNKNOWN_ACTION_ID"):
        apply_weighted_action_pool_strategy_overrides(actions, {"enabled_action_ids": ["ghost_skill"]})

    # Full Blueprint v2 execution: active_intent selects ONLY skill_w via enabled_action_ids!
    bp = weighted_product_project()
    pool_ref = add_weighted_pool(bp, weighted_pool_resource("pool_1", *actions))
    bp.nodes.append(
        BlueprintV2Node(
            "intent_lit",
            "data.literal",
            "策略意图",
            params={
                "value": {
                    "intent_id": "intent:pool:1",
                    "payload": {
                        "action_pool_params": {
                            "enabled_action_ids": ["skill_w"],
                            "weight_overrides": {"skill_w": 99.0},
                        }
                    },
                }
            },
        )
    )
    add_weighted_selector(bp, "pool_exec", pool_ref)
    bp.edges.extend([
        weighted_link("start", "success", "intent_lit"),
        weighted_link("intent_lit", "success", "pool_exec"),
        BlueprintV2Edge("d_int_pool", "data", "intent_lit", "value", "pool_exec", "active_intent"),
    ])
    bp_path = tmp_path / "weighted_pool_a2.blueprint_v2.json"
    save_blueprint_v2(bp, bp_path)
    app_pool = CanonicalApplicationRunService(journal_path=tmp_path / "pool_journal.json")
    try:
        out_ok = app_pool.run(
            CanonicalApplicationRunRequest(
                bp_path,
                execution_mode="dry_run",
                operator_confirmed_real_input=False,
                strategy_memory_commit_authorized=False,
            ),
            services=RuntimeServiceBundle(input_window_service=PoolWindow()),
        )
        assert out_ok.result is not None and out_ok.result.ok, out_ok.receipt.error
        pool_out = out_ok.result.data_outputs["pool_exec"]["pool_result"]
        assert pool_out["selected_action"]["action_id"] == "skill_w"
        assert pool_out["applied_strategy_overrides"] == {
            "enabled_action_ids": ["skill_w"],
            "weight_overrides": {"skill_w": 99.0},
        }

        # Illegal action_pool_params inside active_intent fails closed with 0 input!
        next(n for n in bp.nodes if n.id == "intent_lit").params["value"] = {
            "intent_id": "intent:pool:bad",
            "payload": {"action_pool_params": {"key": "f1"}},
        }
        save_blueprint_v2(bp, bp_path)
        out_bad = app_pool.run(
            CanonicalApplicationRunRequest(
                bp_path,
                execution_mode="dry_run",
                operator_confirmed_real_input=False,
                strategy_memory_commit_authorized=False,
            ),
            services=RuntimeServiceBundle(input_window_service=PoolWindow()),
        )
        assert out_bad.result is not None
        bad_out = out_bad.result.data_outputs["pool_exec"]["pool_result"]
        assert bad_out["status"] == "strategy_override_rejected"
        assert bad_out["input_issue_state"] == "NOT_ISSUED"
        assert "pool_exec" not in out_bad.result.input_results
    finally:
        app_pool.close_task_journal()


# ---------------------------------------------------------------------------
# 3. In-Flight Stage Cycle Parameter Freeze Across Continuous Reentry & Aux Handoff
# ---------------------------------------------------------------------------


def test_a2_03_inflight_stage_cycle_freeze_across_reentry_and_aux_handoff(tmp_path, monkeypatch):
    """Proves a running Stage Cycle freezes its chosen strategy across both
    DEFAULT_BEHAVIOR_CONTINUOUS_REENTRY and auxiliary Watcher suspend/resume
    (auxiliary_suspend_stage_cycle=True), never re-arbitrating mid-cycle."""
    bp_dir = tmp_path / "freeze_bp"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)
    nodes = {n.id: n for n in project.nodes}
    nodes["module"].params.update(direction="右", hold_ms=100, action_mode="hold")
    nodes["invoke"].params["default_execution_mode"] = "continuous"
    # Make watcher 'a' an AUXILIARY suspend/resume watcher (like merchant popup)!
    nodes["yield_default"].params.update(
        auxiliary_suspend_stage_cycle=True,
        stage_cycle_resolution="none",
    )
    project.watchers[0].interval_ms = 50
    project.watchers[0].stable_hits = 1
    project.watchers[0].cooldown_ms = 80
    project.watchers[0].rearm_on_disappear = True

    scope = "saved_blueprint:a2_freeze_test:v1"
    project.meta["strategy_memory_scope_id"] = scope
    beh, stk = _make_ab_behavior_and_stack(
        scope=scope,
        set_rev="a2-freeze:v1",
        profile_id="beh_freeze",
        stack_id="stk_freeze",
        strategy_a=("freeze_strat_a", 50, {"direction": "右", "action_mode": "hold", "hold_ms": 90}),
        strategy_b=("freeze_strat_b", 40, {"direction": "左", "action_mode": "hold", "hold_ms": 90}),
    )
    project.resources.extend([beh, stk])
    project.nodes.extend([
        BlueprintV2Node("res_stk", "resource.decision_profile_stack", "Stack", params={"resource_id": "stk_freeze"}),
        BlueprintV2Node("res_pol", "resource.strategy_optimization_policy", "Pol", params=_standard_opt_policy_params("strategy.utility.beh_freeze")),
    ])
    project.edges.extend([
        BlueprintV2Edge("r_stk_mod", "resource", "res_stk", "decision_profile_stack", "module", "decision_profile_stack"),
        BlueprintV2Edge("r_pol_mod", "resource", "res_pol", "strategy_optimization_policy", "module", "optimization_policy"),
    ])
    project.settings["run_budget_mode"] = "continuous"
    save_blueprint_v2(project, path)

    repo_path = tmp_path / "freeze_mem.json"
    app = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
    service, ports = isolated_inputs(monkeypatch)

    st = {"d_presses": 0, "aux_fired": False, "aux_done": False, "stopped": False}

    def colors(_frame):
        if st["d_presses"] == 2 and not st["aux_done"]:
            st["aux_fired"] = True
            return ("a",)
        if st["aux_done"] and st["d_presses"] == 2:
            return ("ack",)
        return ()

    provider = PanelPixels(colors)
    services = recording_services(service, provider)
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
        if key == "d":
            st["d_presses"] += 1
            if st["d_presses"] >= 4 and st["aux_done"] and not st["stopped"]:
                st["stopped"] = True
                app.command(ticket.run_id, "stop", reason="freeze verified")
        elif key == "q" and st["aux_fired"]:
            st["aux_done"] = True

    ports.keyDown = on_down
    ev_log: list[dict] = []
    outcome = app.execute(ticket, services=services, runtime_event_callback=lambda ev: ev_log.append(dict(ev)))
    assert outcome.receipt.run_state == "stopped", outcome.receipt.error
    assert st["aux_done"] is True
    assert st["d_presses"] >= 4
    # Strategy arbitration MUST have executed ONLY ONCE for the entire open Stage Cycle
    # (across 1 continuous reentry + 1 auxiliary suspend/resume + post-resume dispatch)!
    selection_events = [
        ev for ev in ev_log
        if ev.get("event") == "orchestrator_stage_strategy_selected"
    ]
    assert len(selection_events) == 1
    assert selection_events[0]["strategy_id"] == "freeze_strat_a"


# ---------------------------------------------------------------------------
# 4. Anti-Single-Sample-Bias (min_verified_episodes=2) + stalled_failure REJECTED
# ---------------------------------------------------------------------------


def test_a2_04_anti_single_sample_bias_and_stalled_failure_rejection(tmp_path, monkeypatch):
    """Proves min_verified_episodes=2 prevents premature switching after 1 failure:
    - Cycle 1 (rev 0): selects A -> stalled_failure watcher -> REJECTED -> CAS rev 0->1.
    - Cycle 2 (rev 1): 1 < 2 (insufficient_verified_evidence) -> STILL selects A -> stalled_failure -> REJECTED -> CAS rev 1->2.
    - Cycle 3 (rev 2): A demoted (50-25=25 < 40) -> automatically switches to B in-run!
    """
    bp_dir = tmp_path / "stalled_bp"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)
    nodes = {n.id: n for n in project.nodes}
    nodes["module"].params.update(direction="右", hold_ms=400, action_mode="hold")
    nodes["invoke"].params["default_execution_mode"] = "continuous"
    # Watcher 'a' represents an explicit negative stall/failure condition!
    nodes["yield_default"].params.update(
        stage_cycle_resolution="stalled_failure",
        stage_goal_predicate={"kind": "observation_matched", "expected": True, "max_age_ms": 2500},
        stage_checkpoint_commit=True,
    )
    project.watchers[0].id = "w_stalled"
    project.watchers[0].interval_ms = 50
    project.watchers[0].stable_hits = 1
    project.watchers[0].cooldown_ms = 60
    project.watchers[0].rearm_on_disappear = True

    scope = "saved_blueprint:a2_stalled_bias_test:v1"
    project.meta["strategy_memory_scope_id"] = scope
    beh, stk = _make_ab_behavior_and_stack(
        scope=scope,
        set_rev="a2-stalled:v1",
        profile_id="beh_stalled",
        stack_id="stk_stalled",
        strategy_a=("cand_a_left", 50, {"direction": "左", "action_mode": "hold", "hold_ms": 350}),
        strategy_b=("cand_b_right", 40, {"direction": "右", "action_mode": "hold", "hold_ms": 350}),
        min_verified_episodes=2,
        evidence_saturation_episodes=2,
        max_abs_delta=25,
        state_bias=5,
    )
    project.resources.extend([beh, stk])
    project.nodes.extend([
        BlueprintV2Node("res_stk", "resource.decision_profile_stack", "Stack", params={"resource_id": "stk_stalled"}),
        BlueprintV2Node("res_pol", "resource.strategy_optimization_policy", "Pol", params=_standard_opt_policy_params("strategy.utility.beh_stalled")),
    ])
    project.edges.extend([
        BlueprintV2Edge("r_stk_mod", "resource", "res_stk", "decision_profile_stack", "module", "decision_profile_stack"),
        BlueprintV2Edge("r_pol_mod", "resource", "res_pol", "strategy_optimization_policy", "module", "optimization_policy"),
    ])
    project.settings["run_budget_mode"] = "continuous"
    save_blueprint_v2(project, path)

    repo_path = tmp_path / "stalled_mem.json"
    app = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
    service, ports = isolated_inputs(monkeypatch)

    st = {"phase": "blank", "blank_frames": 0, "ack_frames": 0, "a_seen": 0, "d_seen": 0, "stopped": False}

    def colors(_frame):
        if st["phase"] == "stall":
            return ("a",)
        if st["phase"] == "ack":
            st["ack_frames"] += 1
            if st["ack_frames"] >= 2:
                st["phase"] = "blank"
                st["blank_frames"] = 0
            return ("ack",)
        st["blank_frames"] += 1
        # Trigger stall watcher ONLY when 'a' (cand_a_left) was pressed!
        if st["a_seen"] > 0 and st["blank_frames"] >= 3:
            st["phase"] = "stall"
        return ()

    provider = PanelPixels(colors)
    services = recording_services(service, provider)
    req = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=10000,
        strategy_memory_commit_authorized=True,
    )
    ticket = app.reserve(req)
    orig_down = ports.keyDown

    def on_down(key):
        orig_down(key)
        if key == "a":
            st["a_seen"] += 1
        elif key == "q" and st["phase"] == "stall":
            st["phase"] = "ack"
            st["ack_frames"] = 0
        elif key == "d" and not st["stopped"]:
            # Candidate B ('d') was selected! Stop cleanly right after proving switch!
            st["d_seen"] += 1
            st["stopped"] = True
            app.command(ticket.run_id, "stop", reason="switched to B after 2 rejections")

    ports.keyDown = on_down
    ev_log: list[dict] = []
    outcome = app.execute(ticket, services=services, runtime_event_callback=lambda ev: ev_log.append(dict(ev)))
    assert outcome.receipt.run_state == "stopped", outcome.receipt.error
    assert st["d_seen"] == 1

    selection_events = [
        ev for ev in ev_log
        if ev.get("event") == "orchestrator_stage_strategy_selected"
    ]
    assert [ev["strategy_id"] for ev in selection_events] == [
        "cand_a_left",
        "cand_a_left",  # Cycle 2 MUST NOT switch after only 1 failure!
        "cand_b_right",  # Cycle 3 switches after 2nd REJECTED!
    ]
    assert selection_events[0]["strategy_snapshot_revision"] == 0
    assert selection_events[1]["strategy_snapshot_revision"] == 1
    assert selection_events[1]["memory_utility_delta"] == 0
    assert selection_events[2]["strategy_snapshot_revision"] == 2

    reloaded = DurableStrategyRepository(repo_path).load()
    assert reloaded.ok and reloaded.found
    assert reloaded.state["revision"] == 2
    assert reloaded.state["episode_count"] == 2
    assert all(ep["outcome"] == "verified_failure" and ep["strategy_id"] == "cand_a_left" for ep in reloaded.state["episodes"])


# ---------------------------------------------------------------------------
# 5. DNF Synthetic Event-Driven Orchestrator Full A -> B Switch + Cold Restart
# ---------------------------------------------------------------------------


def _build_dnf_a2_synthetic_project(bp_dir: Path, source: Path) -> Path:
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

    path = bp_dir / source.name
    project = load_blueprint_v2(path)
    next(r for r in project.resources if r.id == "dnf_output_transport").value["backend_id"] = (
        "bound_foreground_pyautogui"
    )

    nodes = {n.id: n for n in project.nodes}
    nodes["module_abyss_run"].params.update(
        direction="右",
        hold_ms=420,
        action_mode="double_tap_hold",
        tap_hold_ms=15,
        tap_gap_ms=15,
    )
    for w in project.watchers:
        w.interval_ms = 50
        w.cooldown_ms = 80
        if w.id == "w_gray_stuck":
            w.stable_hits = 4
        else:
            w.stable_hits = 1
            w.rearm_on_disappear = True

    nodes["gate_merchant"].params.update(
        auxiliary_suspend_stage_cycle=True,
        stage_cycle_resolution="none",
    )
    nodes["gate_gray"].params.update(
        stage_cycle_resolution="precondition_unmet",
        stage_goal_predicate={},
    )
    nodes["gate_retry"].params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={
            "kind": "observation_matched",
            "expected": True,
            "max_age_ms": 2500,
            "timeout_is_negative": True,
            "settle_on_segment_exhaustion": True,
            "max_segments_per_cycle": 1,
        },
        stage_checkpoint_commit=True,
    )

    scope = "saved_blueprint:dnf_abyss_orchestrator_a2_synth:v1"
    project.meta["strategy_memory_scope_id"] = scope
    beh, stk = _make_ab_behavior_and_stack(
        scope=scope,
        set_rev="dnf-abyss-movement:v1",
        profile_id="dnf_abyss_movement_profile",
        stack_id="dnf_abyss_decision_stack",
        strategy_a=(
            "abyss_short_walk_hold",
            50,
            {"direction": "右", "action_mode": "hold", "hold_ms": 240},
        ),
        strategy_b=(
            "abyss_double_tap_sprint",
            40,
            {
                "direction": "右",
                "action_mode": "double_tap_hold",
                "hold_ms": 480,
                "tap_hold_ms": 15,
                "tap_gap_ms": 15,
            },
        ),
        min_verified_episodes=2,
        evidence_saturation_episodes=2,
        max_abs_delta=25,
        state_bias=5,
        phase_scope={"phase_id": "abyss_farming"},
    )
    project.resources.extend([beh, stk])
    project.nodes.extend([
        BlueprintV2Node(
            "res_a2_stack",
            "resource.decision_profile_stack",
            "深渊策略栈",
            params={"resource_id": "dnf_abyss_decision_stack"},
        ),
        BlueprintV2Node(
            "res_a2_opt_policy",
            "resource.strategy_optimization_policy",
            "深渊策略优化规则",
            params=_standard_opt_policy_params("strategy.utility.dnf_abyss_movement_profile"),
        ),
    ])
    project.edges.extend([
        BlueprintV2Edge(
            "r_a2_stack_module",
            "resource",
            "res_a2_stack",
            "decision_profile_stack",
            "module_abyss_run",
            "decision_profile_stack",
        ),
        BlueprintV2Edge(
            "r_a2_policy_module",
            "resource",
            "res_a2_opt_policy",
            "strategy_optimization_policy",
            "module_abyss_run",
            "optimization_policy",
        ),
    ])
    save_blueprint_v2(project, path)
    return path


def test_a2_05_dnf_synthetic_ab_experience_switch_and_cold_restart(tmp_path, monkeypatch):
    """DNF synthetic end-to-end A-2 proof:
    - Run 1:
      * Cycle 1 (rev 0): selects Candidate A (hold 240ms) -> short walk does not reach room clear -> segment_exhausted REJECTED -> CAS rev 0->1.
      * Cycle 2 (rev 1): min_verified_episodes=2 -> still selects A -> segment_exhausted REJECTED -> CAS rev 1->2 (A demoted).
      * Cycle 3 (rev 2): switches in-run to Candidate B (double_tap_hold 480ms)! Merchant popup interrupts & resumes B frozen -> room clears -> VERIFIED -> CAS rev 2->3.
      * Cycle 4 (rev 3): selects Candidate B -> room clears -> VERIFIED -> CAS rev 3->4 (B promoted).
      * User stops during Cycle 5 -> top-level stays UNVERIFIED, 4 committed episodes preserved.
    - Run 2 (Cold Restart with fresh DurableStrategyRepository & new CanonicalApplicationRunService):
      * Cycle 1 immediately selects Candidate B (double_tap_hold) from persisted rev 4 memory!
    """
    fixture = pytest.importorskip("tests.test_event_driven_orchestrator_closure",
                                  reason="Requires private orchestrator assets")
    bp_dir = tmp_path / "dnf_a2_synth"
    path = _build_dnf_a2_synthetic_project(bp_dir, fixture.DNF_ORCHESTRATOR_PATH)
    repo_path = tmp_path / "strategy_memory" / "verified_strategy_memory_v1.json"

    # --- RUN 1 ---
    app1 = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
    service1, ports1 = isolated_inputs(monkeypatch)
    sim = {
        "right_times": [],
        "merchant": False,
        "retry": False,
        "pending_retry": False,
        "merchant_shown": False,
        "merchant_cleared": False,
        "retry_clears": 0,
        "blank_frames": 0,
        "stopped": False,
    }

    def scene1(_frame):
        if sim["merchant"]:
            return ("merchant",)
        if sim["retry"]:
            return ("retry",)
        sim["blank_frames"] += 1
        if sim["pending_retry"] and sim["blank_frames"] >= 2:
            sim["pending_retry"] = False
            sim["retry"] = True
            return ("retry",)
        return ()

    provider1 = fixture.DnfSyntheticCanvasProvider(bp_dir / "assets", scene1)
    services1 = recording_services(service1, provider1)
    services1.input_window_service.info = replace(
        services1.input_window_service.info,
        rect=RectInfo(0, 0, 1600, 800),
        client_rect=RectInfo(0, 0, 1600, 800),
    )
    orig_down1 = ports1.keyDown

    def on_down1(key):
        orig_down1(key)
        now = time.monotonic()
        if key == "right":
            sim["right_times"].append(now)
            # Double-tap produces two 'right' keyDowns within 150ms!
            if len(sim["right_times"]) >= 2 and (sim["right_times"][-1] - sim["right_times"][-2]) < 0.15:
                if not sim["merchant_shown"]:
                    sim["merchant_shown"] = True
                    sim["merchant"] = True
                elif sim["merchant_cleared"] and not sim["retry"] and not sim["pending_retry"] and sim["retry_clears"] < 2:
                    sim["pending_retry"] = True
                    sim["blank_frames"] = 0
                elif sim["retry_clears"] >= 2 and not sim["stopped"]:
                    sim["stopped"] = True
                    app1.command(ticket1.run_id, "stop", reason="user stop on cycle 5")
        elif key == "esc" and sim["merchant"]:
            sim["merchant"] = False
            sim["merchant_cleared"] = True
        elif key == "num1" and sim["retry"]:
            sim["retry"] = False
            sim["retry_clears"] += 1
            sim["blank_frames"] = 0

    ports1.keyDown = on_down1
    req1 = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=20000,
        strategy_memory_commit_authorized=True,
    )
    ticket1 = app1.reserve(req1)
    ev_log1: list[dict] = []
    out1 = app1.execute(ticket1, services=services1, runtime_event_callback=lambda ev: ev_log1.append(dict(ev)))

    sel1 = [
        ev for ev in ev_log1
        if ev.get("event") == "orchestrator_stage_strategy_selected"
    ]
    assert out1.receipt.run_state == "stopped", (
        f"err={out1.receipt.error} sim={sim} sel={[(e.get('strategy_id'), e.get('strategy_snapshot_revision')) for e in sel1]} "
        f"eps={[(e.get('episode_kind'), e.get('strategy_id'), e.get('verdict'), e.get('reason')) for e in (out1.result.orchestrator_episode_results if out1.result else [])]}"
    )
    assert not ports1.held
    assert sim["merchant_cleared"] is True
    assert sim["retry_clears"] == 2
    assert out1.receipt.semantic_verification["state"] == "UNVERIFIED"

    assert [ev["strategy_id"] for ev in sel1[:4]] == [
        "abyss_short_walk_hold",
        "abyss_short_walk_hold",
        "abyss_double_tap_sprint",
        "abyss_double_tap_sprint",
    ]
    assert [ev["strategy_snapshot_revision"] for ev in sel1[:4]] == [0, 1, 2, 3]
    # Cycle 3 switched to B and survived merchant suspend/resume WITHOUT re-arbitrating!
    assert len(sel1) == 5  # Cycles 1, 2, 3, 4, and aborted 5
    assert sel1[4]["strategy_id"] == "abyss_double_tap_sprint"
    assert sel1[4]["strategy_snapshot_revision"] == 4

    summary1 = out1.receipt.episode_verification_summary
    assert summary1["rejected_count"] == 2
    assert summary1["verified_count"] == 2
    assert summary1["committed_count"] == 4
    assert summary1["commit_failed_count"] == 0
    assert summary1["by_strategy"]["abyss_short_walk_hold"]["REJECTED"] == 2
    assert summary1["by_strategy"]["abyss_short_walk_hold"]["committed"] == 2
    assert summary1["by_strategy"]["abyss_double_tap_sprint"]["VERIFIED"] == 2
    assert summary1["by_strategy"]["abyss_double_tap_sprint"]["committed"] == 2

    reloaded1 = DurableStrategyRepository(repo_path).load()
    assert reloaded1.ok and reloaded1.found
    assert reloaded1.state["revision"] == 4
    assert reloaded1.state["episode_count"] == 4
    perf_by_id = {p["strategy_id"]: p for p in reloaded1.state["performance"]}
    assert perf_by_id["abyss_short_walk_hold"]["optimization_state"] == "demoted"
    assert perf_by_id["abyss_double_tap_sprint"]["optimization_state"] == "promoted"

    # --- RUN 2 (COLD RESTART) ---
    app2 = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
    service2, ports2 = isolated_inputs(monkeypatch)
    sim2 = {"right_times": [], "double_tap_on_first": False, "retry": False, "pending_retry": False, "blank_frames": 0, "cleared": False, "stopped": False}

    def scene2(_frame):
        if sim2["retry"]:
            return ("retry",)
        sim2["blank_frames"] += 1
        if sim2["pending_retry"] and sim2["blank_frames"] >= 2:
            sim2["pending_retry"] = False
            sim2["retry"] = True
            return ("retry",)
        return ()

    provider2 = fixture.DnfSyntheticCanvasProvider(bp_dir / "assets", scene2)
    services2 = recording_services(service2, provider2)
    services2.input_window_service.info = replace(
        services2.input_window_service.info,
        rect=RectInfo(0, 0, 1600, 800),
        client_rect=RectInfo(0, 0, 1600, 800),
    )
    orig_down2 = ports2.keyDown

    def on_down2(key):
        orig_down2(key)
        now = time.monotonic()
        if key == "right":
            sim2["right_times"].append(now)
            if len(sim2["right_times"]) >= 2 and (sim2["right_times"][-1] - sim2["right_times"][-2]) < 0.15:
                sim2["double_tap_on_first"] = True
                if not sim2["cleared"] and not sim2["retry"] and not sim2["pending_retry"]:
                    sim2["pending_retry"] = True
                    sim2["blank_frames"] = 0
                elif sim2["cleared"] and not sim2["stopped"]:
                    sim2["stopped"] = True
                    app2.command(ticket2.run_id, "stop", reason="cold restart verified")
        elif key == "num1" and sim2["retry"]:
            sim2["retry"] = False
            sim2["cleared"] = True
            sim2["blank_frames"] = 0

    ports2.keyDown = on_down2
    req2 = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=15000,
        strategy_memory_commit_authorized=True,
    )
    ticket2 = app2.reserve(req2)
    ev_log2: list[dict] = []
    out2 = app2.execute(ticket2, services=services2, runtime_event_callback=lambda ev: ev_log2.append(dict(ev)))
    assert out2.receipt.run_state == "stopped", out2.receipt.error
    assert sim2["double_tap_on_first"] is True
    assert sim2["cleared"] is True

    sel2 = [
        ev for ev in ev_log2
        if ev.get("event") == "orchestrator_stage_strategy_selected"
    ]
    # On cold restart, Cycle 1 IMMEDIATELY selects Candidate B from persisted rev 4!
    assert sel2[0]["strategy_id"] == "abyss_double_tap_sprint"
    assert sel2[0]["strategy_snapshot_revision"] == 4
    assert sel2[0]["effective_utility"] > sel2[0]["base_utility"]
    reloaded2 = DurableStrategyRepository(repo_path).load()
    assert reloaded2.state["revision"] == 5


# ---------------------------------------------------------------------------
# 6. Second Independent Generic Scenario (Zero DNF Assets) A -> B + Cold Restart
# ---------------------------------------------------------------------------


def test_a2_06_second_independent_generic_orchestrator_ab_switch_and_cold_restart(tmp_path, monkeypatch):
    """Second independent generic scenario (zero DNF assets/templates):
    - Candidate A walks LEFT ('a', base_utility=50, hold 130ms): environment never hits goal -> segment_exhausted REJECTED x2 (rev 0->1->2).
    - Candidate B walks RIGHT ('d', base_utility=40, hold 350ms): environment hits goal watcher -> VERIFIED x2 (rev 2->3->4).
    - Cold restart reloads persisted Strategy Memory and immediately chooses Candidate B ('d') on Cycle 1!
    """
    bp_dir = tmp_path / "generic_a2_bp"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)
    nodes = {n.id: n for n in project.nodes}
    nodes["module"].params.update(direction="右", hold_ms=350, action_mode="hold")
    nodes["invoke"].params["default_execution_mode"] = "continuous"
    nodes["yield_default"].params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={
            "kind": "observation_matched",
            "expected": True,
            "max_age_ms": 2500,
            "timeout_is_negative": True,
            "settle_on_segment_exhaustion": True,
            "max_segments_per_cycle": 1,
        },
        stage_checkpoint_commit=True,
    )
    project.watchers[0].id = "w_panel_goal"
    project.watchers[0].interval_ms = 50
    project.watchers[0].stable_hits = 1
    project.watchers[0].cooldown_ms = 60
    project.watchers[0].rearm_on_disappear = True

    scope = "saved_blueprint:a2_generic_panel_orchestrator:v1"
    project.meta["strategy_memory_scope_id"] = scope
    beh, stk = _make_ab_behavior_and_stack(
        scope=scope,
        set_rev="generic-dir-strategies:v1",
        profile_id="generic_dir_profile",
        stack_id="generic_dir_stack",
        strategy_a=("dir_wrong_left", 50, {"direction": "左", "action_mode": "hold", "hold_ms": 220}),
        strategy_b=("dir_right_goal", 40, {"direction": "右", "action_mode": "hold", "hold_ms": 350}),
        min_verified_episodes=2,
        evidence_saturation_episodes=2,
        max_abs_delta=25,
        state_bias=5,
    )
    project.resources.extend([beh, stk])
    project.nodes.extend([
        BlueprintV2Node("res_stk", "resource.decision_profile_stack", "Stack", params={"resource_id": "generic_dir_stack"}),
        BlueprintV2Node("res_pol", "resource.strategy_optimization_policy", "Pol", params=_standard_opt_policy_params("strategy.utility.generic_dir_profile")),
    ])
    project.edges.extend([
        BlueprintV2Edge("r_stk_mod", "resource", "res_stk", "decision_profile_stack", "module", "decision_profile_stack"),
        BlueprintV2Edge("r_pol_mod", "resource", "res_pol", "strategy_optimization_policy", "module", "optimization_policy"),
    ])
    project.settings["run_budget_mode"] = "continuous"
    save_blueprint_v2(project, path)

    repo_path = tmp_path / "generic_a2_mem.json"

    def _run_generic(target_clears: int):
        app = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))
        service, ports = isolated_inputs(monkeypatch)
        cy = {"phase": "blank", "ack_frames": 0, "blank_frames": 0, "right_active": False, "clears": 0, "stopped": False, "keys": []}

        def colors(_frame):
            if cy["phase"] == "goal":
                return ("a",)
            if cy["phase"] == "ack":
                cy["ack_frames"] += 1
                if cy["ack_frames"] >= 2:
                    cy["phase"] = "blank"
                    cy["blank_frames"] = 0
                return ("ack",)
            cy["blank_frames"] += 1
            if cy["right_active"] and cy["blank_frames"] >= 2 and cy["clears"] < target_clears:
                cy["phase"] = "goal"
                cy["right_active"] = False
                return ("a",)
            return ()

        provider = PanelPixels(colors)
        services = recording_services(service, provider)
        req = CanonicalApplicationRunRequest(
            project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True,
            emergency_stop_armed=True,
            human_takeover_priority=True,
            run_timeout_ms=12000,
            strategy_memory_commit_authorized=True,
        )
        ticket = app.reserve(req)
        orig_down = ports.keyDown

        def on_down(key):
            orig_down(key)
            cy["keys"].append(key)
            if key == "d":
                if cy["clears"] < target_clears:
                    cy["right_active"] = True
                    cy["blank_frames"] = 0
                elif not cy["stopped"]:
                    cy["stopped"] = True
                    app.command(ticket.run_id, "stop", reason="generic target clears reached")
            elif key == "q" and cy["phase"] == "goal":
                cy["clears"] += 1
                cy["phase"] = "ack"
                cy["ack_frames"] = 0

        ports.keyDown = on_down
        ev_log: list[dict] = []
        return app.execute(ticket, services=services, runtime_event_callback=lambda ev: ev_log.append(dict(ev))), cy, ev_log

    # Run 1: A fails x2 ('a' key) -> switches in-run to B ('d' key) -> clears x2 -> Stop
    out1, cy1, ev1 = _run_generic(target_clears=2)
    assert out1.receipt.run_state == "stopped", out1.receipt.error
    sel1 = [
        ev for ev in ev1
        if ev.get("event") == "orchestrator_stage_strategy_selected"
    ]
    assert [ev["strategy_id"] for ev in sel1[:4]] == [
        "dir_wrong_left",
        "dir_wrong_left",
        "dir_right_goal",
        "dir_right_goal",
    ]
    assert "a" in cy1["keys"] and "d" in cy1["keys"]
    assert out1.receipt.episode_verification_summary["committed_count"] == 4

    # Run 2 (Cold Restart): immediately chooses B ('d' key), NEVER presses 'a'!
    out2, cy2, ev2 = _run_generic(target_clears=1)
    assert out2.receipt.run_state == "stopped", out2.receipt.error
    sel2 = [
        ev for ev in ev2
        if ev.get("event") == "orchestrator_stage_strategy_selected"
    ]
    assert sel2[0]["strategy_id"] == "dir_right_goal"
    assert sel2[0]["strategy_snapshot_revision"] == 4
    assert "a" not in cy2["keys"]
    assert "d" in cy2["keys"]
