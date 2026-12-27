from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from automation_studio.action_effect_verification import (
    REWARD_CONTRACT_VERSION,
    causal_effect_verdict,
    causal_scene_boundary,
    evaluate_episode_portfolio_fitness,
    evaluate_verifiable_environment_reward,
)
from automation_studio.behavior_profile import BEHAVIOR_PROFILE_RESOURCE_TYPE, BehaviorProfile
from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
)
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.canonical_post_p_services import build_canonical_post_p_services
from automation_studio.decision_profile_stack import (
    DECISION_PROFILE_STACK_RESOURCE_TYPE,
    SELECTION_MODE_ALL_MATCHING_STAR,
    SELECTION_MODE_MOST_SPECIFIC,
    DecisionProfileStack,
    build_decision_profile_stack_revalidation_context,
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.nodes.builtin import default_registry
from automation_studio.output_dispatch_final_admission import evaluate_output_dispatch_final_admission
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.strategy_candidate_episode import (
    STRATEGY_DISPATCH_EVIDENCE_CONTRACT,
    STRATEGY_DISPATCH_EVIDENCE_SCHEMA,
    attribute_candidate_dispatch_episode,
)
from automation_studio.strategy_decision_projection import (
    StrategyUtilityProjectionService,
    evaluate_and_commit_portfolio_episode,
    portfolio_strategy_set_revision,
    project_contextual_bandit,
    select_portfolio_for_episode,
    wilson_lower_confidence_bound,
)
from automation_studio.strategy_memory import VerifiedStrategyMemoryStore
from automation_studio.strategy_memory_repository import DurableStrategyRepository


def _real_scene(
    *,
    frame_id: str = "frame:1",
    now_ms: int = 1000,
    facts: dict[str, Any] | None = None,
    entity_counts: dict[str, Any] | None = None,
    entities: list[dict[str, Any]] | None = None,
    scene_id: str = "skirmish",
) -> dict[str, Any]:
    manifest = {
        "materialization_id": f"mat:{frame_id}",
        "source_generation": 1,
        "backend_generation": 1,
        "device_generation": 1,
        "window_generation": 1,
        "frame_id": frame_id,
        "coordinate_space": "window_client",
    }
    return {
        "schema_version": "scene_state_v0_1",
        "scene_id": scene_id,
        "scene_context": {"scene_id": scene_id},
        "frame_id": frame_id,
        "coordinate_space": "window_client",
        "fresh": True,
        "observed_at_ms": now_ms,
        "max_age_ms": 5000,
        "expires_at_ms": now_ms + 5000,
        "facts": dict(facts or {}),
        "entity_counts": dict(entity_counts or {}),
        "entities": list(entities or []),
        "perception": {"frame_manifest": manifest},
    }


def _canonical_receipt(
    *,
    run_id: str,
    action_id: str = "act:1",
    outcome: str = "CONFIRMED",
    body_clean: bool = True,
    interrupted: bool = False,
    with_proof: bool = True,
) -> dict[str, Any]:
    proof: dict[str, Any] = {}
    if with_proof:
        s_before = _real_scene(frame_id="f0", now_ms=10000, facts={"action_done": False})
        s_before["perception"]["frame_manifest"]["materialization_id"] = "mat:same"
        s_before["perception"]["frame_manifest"]["captured_at_monotonic"] = 10.0
        s_after = _real_scene(frame_id="f1", now_ms=10200, facts={"action_done": (outcome == "CONFIRMED")})
        s_after["perception"]["frame_manifest"]["materialization_id"] = "mat:same"
        s_after["perception"]["frame_manifest"]["captured_at_monotonic"] = 10.2
        boundary = causal_scene_boundary(
            s_before,
            s_after,
            run_id=run_id,
            action_id=action_id,
            action_started_monotonic=10.05,
            now_monotonic=10.25,
            interrupted=interrupted,
        )
        proof = causal_effect_verdict(
            boundary,
            before_satisfied=False,
            after_satisfied=(outcome == "CONFIRMED"),
            values_observed=True,
            effect_contract={"path": "facts.action_done", "operator": "eq", "expected": True},
        )
    return {
        "run_id": run_id,
        "runner_run_id": run_id,
        "phase": "finished",
        "run_state": "cancelled" if interrupted else ("completed" if outcome == "CONFIRMED" else "failed"),
        "ok": (outcome == "CONFIRMED" and not interrupted),
        "error": "" if (outcome == "CONFIRMED" and not interrupted) else "action_rejected",
        "runner_started": True,
        "identity_match": True,
        "standard_compiler": True,
        "unique_runner": True,
        "second_runner": False,
        "terminal_control": {
            "terminal": True,
            "cancel_requested": interrupted,
            "stop_requested": False,
        },
        "terminal_cleanup_receipt": {
            "schema": "canonical_terminal_cleanup_receipt_v0_1",
            "run_id": run_id,
            "cleanup_complete": body_clean,
            "terminal_input_release_confirmed": body_clean,
        },
        "semantic_verification": {
            "state": "VERIFIED" if (with_proof and outcome == "CONFIRMED") else ("REJECTED" if with_proof else "UNKNOWN"),
            "causal_verification": proof,
        },
    }


def _rts_five_cerebellum_resources() -> tuple[list[BlueprintV2Resource], BlueprintV2Resource]:
    profiles = [
        BlueprintV2Resource(
            id="res_bp_power",
            resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
            name="PowerCerebellum",
            value={
                "schema_version": "behavior_profile_v0_1",
                "profile_id": "cerebellum:power",
                "scope": {"scene_id": "skirmish"},
                "candidate_rules": [{
                    "rule_id": "build_power",
                    "conditions": [{"path": "facts.cash", "operator": "gte", "value": 300}],
                    "candidate": {
                        "intent_kind": "rts.build_power",
                        "priority": 10,
                        "utility": 20,
                        "utility_scoring": {
                            "portfolio_feature_namespace": "power",
                            "terms": [
                                {"term_id": "deficit", "path": "facts.projected_power_margin", "baseline": 40.0, "scale": 40.0, "weight": -60.0, "clamp_min": -2.0, "clamp_max": 2.0},
                            ],
                        },
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="res_bp_eco",
            resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
            name="EcoCerebellum",
            value={
                "schema_version": "behavior_profile_v0_1",
                "profile_id": "cerebellum:eco",
                "scope": {"scene_id": "skirmish"},
                "candidate_rules": [{
                    "rule_id": "build_harvester",
                    "conditions": [
                        {"path": "facts.war_factory_ready", "operator": "truthy"},
                        {"path": "facts.cash", "operator": "gte", "value": 1400},
                    ],
                    "candidate": {
                        "intent_kind": "rts.build_harvester",
                        "dedupe_key": "rts.build_harvester",
                        "priority": 10,
                        "utility": 30,
                        "utility_scoring": {
                            "portfolio_feature_namespace": "eco",
                            "terms": [
                                {"term_id": "harv_deficit", "path": "facts.harvester_deficit", "weight": 40.0, "clamp_min": 0.0, "clamp_max": 3.0},
                            ],
                        },
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="res_bp_armor",
            resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
            name="ArmorCerebellum",
            value={
                "schema_version": "behavior_profile_v0_1",
                "profile_id": "cerebellum:armor",
                "scope": {"scene_id": "skirmish"},
                "candidate_rules": [{
                    "rule_id": "build_tank",
                    "conditions": [
                        {"path": "facts.war_factory_ready", "operator": "truthy"},
                        {"path": "facts.cash", "operator": "gte", "value": 800},
                    ],
                    "candidate": {
                        "intent_kind": "rts.build_tank",
                        "priority": 10,
                        "utility": 35,
                        "utility_scoring": {
                            "portfolio_feature_namespace": "armor",
                            "terms": [
                                {"term_id": "enemy_pressure", "path": "facts.enemy_pressure", "weight": 80.0, "clamp_min": 0.0, "clamp_max": 2.0},
                            ],
                        },
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="res_bp_scout",
            resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
            name="ScoutCerebellum",
            value={
                "schema_version": "behavior_profile_v0_1",
                "profile_id": "cerebellum:scout",
                "scope": {"scene_id": "skirmish"},
                "candidate_rules": [{
                    "rule_id": "scout_fog",
                    "conditions": [{"path": "facts.has_scout_unit", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "rts.scout_fog",
                        "priority": 10,
                        "utility": 15,
                        "utility_scoring": {
                            "portfolio_feature_namespace": "scout",
                            "terms": [
                                {
                                    "term_id": "enemy_unknown_fog",
                                    "path": "entity_counts.enemy",
                                    "weight": 0.0,
                                    "missing_policy": "skip",
                                    "when_missing_contribution": 55.0,
                                },
                            ],
                        },
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="res_bp_defense",
            resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
            name="DefenseCerebellum",
            value={
                "schema_version": "behavior_profile_v0_1",
                "profile_id": "cerebellum:defense",
                "scope": {"scene_id": "skirmish"},
                "candidate_rules": [{
                    "rule_id": "rally_defense",
                    "conditions": [{"path": "facts.under_attack", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "rts.rally_defense",
                        "priority": 90,
                        "utility": 100,
                    },
                }],
            },
        ),
    ]
    hub_stack = BlueprintV2Resource(
        id="res_hub_stack",
        resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE,
        name="StarHubStack",
        value={
            "schema_version": "decision_profile_stack_v0_1",
            "stack_id": "stack:rts_star_hub",
            "scope": {"scene_id": "skirmish"},
            "selection_mode": SELECTION_MODE_ALL_MATCHING_STAR,
            "require_real_observation": True,
            "profile_bindings": [
                {
                    "binding_id": "power",
                    "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE,
                    "profile_resource_id": "res_bp_power",
                    "priority": 10,
                    "binding_options": {"role": "power", "channel": "production_bldg", "max_priority": 30},
                },
            ],
        },
    )
    return profiles, hub_stack


def test_a1_multi_profile_star_aggregation_and_resource_subscriptions():
    """A1: Five concurrent BehaviorProfiles subscribe via resource edges with E-Marker bounds."""
    profiles, hub_stack = _rts_five_cerebellum_resources()
    # Add 4 more roles via star resource edges + 1 disabled edge that must be excluded
    disabled_profile = BlueprintV2Resource(
        id="res_bp_disabled",
        resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
        name="DisabledRole",
        value={
            "schema_version": "behavior_profile_v0_1",
            "profile_id": "cerebellum:disabled",
            "scope": {"scene_id": "skirmish"},
            "candidate_rules": [{
                "rule_id": "should_not_run",
                "conditions": [{"path": "facts.cash", "operator": "gte", "value": 0}],
                "candidate": {"intent_kind": "rts.disabled_action", "priority": 999, "utility": 999},
            }],
        },
    )
    project = BlueprintV2Project(
        name="rts_star_a1",
        entry_node="hub",
        nodes=[
            BlueprintV2Node("node_hub_stack", "resource.decision_profile_stack", params={"resource_id": "res_hub_stack"}),
            BlueprintV2Node("node_bp_eco", "resource.behavior_profile", params={"resource_id": "res_bp_eco"}),
            BlueprintV2Node("node_bp_armor", "resource.behavior_profile", params={"resource_id": "res_bp_armor"}),
            BlueprintV2Node("node_bp_scout", "resource.behavior_profile", params={"resource_id": "res_bp_scout"}),
            BlueprintV2Node("node_bp_defense", "resource.behavior_profile", params={"resource_id": "res_bp_defense"}),
            BlueprintV2Node("node_bp_disabled", "resource.behavior_profile", params={"resource_id": "res_bp_disabled"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack", params={"now_ms": 1000}),
            BlueprintV2Node("arb", "orchestrator.intent_arbiter"),
        ],
        resources=[*profiles, disabled_profile, hub_stack],
        edges=[
            BlueprintV2Edge("e_stack", "resource", "node_hub_stack", "decision_profile_stack", "hub", "decision_profile_stack"),
            BlueprintV2Edge(
                "e_eco", "resource", "node_bp_eco", "behavior_profile", "hub", "behavior_profiles",
                binding_options={"binding_id": "eco", "role": "eco", "channel": "production_veh", "max_priority": 25, "cooldown_ms": 500, "budget_cap": 3},
            ),
            BlueprintV2Edge(
                "e_armor", "resource", "node_bp_armor", "behavior_profile", "hub", "behavior_profiles",
                binding_options={"binding_id": "armor", "role": "armor", "channel": "production_veh", "max_priority": 25},
            ),
            BlueprintV2Edge(
                "e_scout", "resource", "node_bp_scout", "behavior_profile", "hub", "behavior_profiles",
                binding_options={"binding_id": "scout", "role": "scout", "channel": "recon", "max_priority": 20},
            ),
            BlueprintV2Edge(
                "e_def", "resource", "node_bp_defense", "behavior_profile", "hub", "behavior_profiles",
                # E-Marker clamps defense priority from 90 down to 50
                binding_options={"binding_id": "defense", "role": "defense", "channel": "combat", "max_priority": 50, "max_preempt_tier": 3},
            ),
            BlueprintV2Edge(
                "e_disabled", "resource", "node_bp_disabled", "behavior_profile", "hub", "behavior_profiles",
                enabled=False,
                binding_options={"binding_id": "disabled_role", "role": "disabled"},
            ),
            BlueprintV2Edge("e_exec", "exec", "hub", "success", "arb", "exec_in"),
            BlueprintV2Edge("e_cands", "data", "hub", "candidates", "arb", "candidates"),
        ],
        settings={"real_input": False},
    )
    registry = default_registry()
    val = validate_blueprint_v2(project, registry)
    assert val.ok, val.errors

    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    payload = plan.node_map()["hub"].params["decision_profile_stack_payload"]
    assert payload["selection_mode"] == SELECTION_MODE_ALL_MATCHING_STAR
    binding_ids = [item["binding_id"] for item in payload["compiled_profile_bindings"]]
    assert set(binding_ids) == {"power", "eco", "armor", "scout", "defense"}
    assert "disabled_role" not in binding_ids

    scene = _real_scene(
        facts={
            "cash": 2000,
            "projected_power_margin": 10,
            "war_factory_ready": True,
            "harvester_deficit": 2,
            "enemy_pressure": 0.5,
            "has_scout_unit": True,
            "under_attack": True,
        },
        entity_counts={"enemy": None},
    )
    eval_res = evaluate_contextual_decision_profile_stack(scene, payload, now_ms=1000)
    assert eval_res["ok"] is True
    assert len(eval_res["selected_bindings"]) == 5
    kinds = {item["intent_kind"] for item in eval_res["candidates"]}
    assert kinds == {
        "rts.build_power",
        "rts.build_harvester",
        "rts.build_tank",
        "rts.scout_fog",
        "rts.rally_defense",
    }
    def_cand = next(c for c in eval_res["candidates"] if c["intent_kind"] == "rts.rally_defense")
    assert def_cand["priority"] == 50
    assert def_cand["payload"]["priority_clamped_by_subscription"] is True
    assert def_cand["payload"]["decision_channel"] == "combat"

    # Legacy most_specific_per_kind still emits at most one BehaviorProfile
    legacy_payload = deepcopy(payload)
    legacy_payload["selection_mode"] = SELECTION_MODE_MOST_SPECIFIC
    legacy_res = evaluate_contextual_decision_profile_stack(scene, legacy_payload, now_ms=1000)
    assert len(legacy_res["selected_bindings"]) == 1

    # Peer-to-peer cerebellum resource link must be rejected at validation time
    bad_peer = deepcopy(project)
    bad_peer.nodes.extend([
        BlueprintV2Node("bp_a", "orchestrator.behavior_profile", params={"behavior_profile_id": "res_bp_eco"}),
        BlueprintV2Node("bp_b", "orchestrator.behavior_profile", params={"behavior_profile_id": "res_bp_armor"}),
    ])
    bad_peer.edges.append(BlueprintV2Edge("e_p2p", "resource", "bp_a", "candidates", "bp_b", "behavior_profile"))
    bad_val = validate_blueprint_v2(bad_peer, registry)
    assert any("DECISION_STAR_TOPOLOGY_VIOLATION" in err for err in bad_val.errors)

    # Authority field in subscription binding_options fails closed
    bad_auth = deepcopy(project)
    bad_auth.edges[1].binding_options["input_backend"] = "sendinput"
    auth_val = validate_blueprint_v2(bad_auth, registry)
    assert not auth_val.ok


def test_a2_continuous_feature_utility_missing_semantics_and_arbiter_wait():
    """A2: Continuous feature scoring adapts dynamically, keeps None != 0, and emits explicit Wait reasons."""
    profiles, hub_stack = _rts_five_cerebellum_resources()
    stack_val = deepcopy(hub_stack.value)
    stack_val["profile_bindings"] = [
        {"binding_id": "power", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "res_bp_power", "binding_options": {"channel": "production_bldg"}},
        {"binding_id": "eco", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "res_bp_eco", "binding_options": {"channel": "production_veh"}},
        {"binding_id": "armor", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "res_bp_armor", "binding_options": {"channel": "production_veh"}},
        {"binding_id": "scout", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "res_bp_scout", "binding_options": {"channel": "recon"}},
        {"binding_id": "defense", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "res_bp_defense", "binding_options": {"channel": "combat"}},
    ]
    project = BlueprintV2Project(
        name="rts_a2",
        entry_node="hub",
        nodes=[
            BlueprintV2Node("node_hub_stack", "resource.decision_profile_stack", params={"resource_id": "res_hub_stack"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack"),
        ],
        resources=[*profiles, BlueprintV2Resource("res_hub_stack", DECISION_PROFILE_STACK_RESOURCE_TYPE, "Hub", stack_val)],
        edges=[BlueprintV2Edge("e_s", "resource", "node_hub_stack", "decision_profile_stack", "hub", "decision_profile_stack")],
        settings={"real_input": False},
    )
    payload = compile_blueprint_v2_to_runtime_plan(project, default_registry()).node_map()["hub"].params["decision_profile_stack_payload"]

    # Scenario 1: Severe harvester deficit + calm enemy + enemy observed as 0 (not fog!) -> eco beats armor on same vehicle channel
    calm_scene = _real_scene(
        facts={"cash": 2000, "projected_power_margin": 80, "war_factory_ready": True, "harvester_deficit": 2, "enemy_pressure": 0.0, "has_scout_unit": True, "under_attack": False},
        entity_counts={"enemy": 0},
    )
    ev1 = evaluate_contextual_decision_profile_stack(calm_scene, payload, now_ms=1000)
    arb1 = arbitrate_intent_candidates(ev1["candidates"], now_ms=1000, scene_fresh=True, current_scene_state=calm_scene)
    assert arb1.outcome == "selected"
    assert arb1.active_intent is not None
    assert arb1.active_intent.intent_kind == "rts.build_harvester"
    # Verify None != 0: scout did NOT receive fog bonus when enemy_count == 0
    scout_c1 = next(c for c in ev1["candidates"] if c["intent_kind"] == "rts.scout_fog")
    assert scout_c1["utility"] == 15
    # Verify Wait reason on armor competing on same production_veh channel
    armor_dec = next(d for d in arb1.candidate_decisions if d.intent_kind == "rts.build_tank")
    eco_dec = next(d for d in arb1.candidate_decisions if d.intent_kind == "rts.build_harvester")
    assert eco_dec.arbitration_outcome == "selected"
    assert armor_dec.accepted is True
    assert armor_dec.arbitration_outcome == "wait"
    assert armor_dec.wait_reason.startswith("channel_conflict:production_veh:")
    assert "production_veh" in arb1.diagnostics["channel_contention"]

    # Scenario 2: Same calm cash, but enemy_count is None (unobserved fog) & harvester_deficit=0 -> scout wins!
    fog_scene = _real_scene(
        facts={"cash": 2000, "projected_power_margin": 80, "war_factory_ready": True, "harvester_deficit": 0, "enemy_pressure": 0.0, "has_scout_unit": True, "under_attack": False},
        entity_counts={"enemy": None},
    )
    ev2 = evaluate_contextual_decision_profile_stack(fog_scene, payload, now_ms=1100)
    scout_c2 = next(c for c in ev2["candidates"] if c["intent_kind"] == "rts.scout_fog")
    assert scout_c2["utility"] == 70  # 15 base + 55 when_missing_contribution
    arb2 = arbitrate_intent_candidates(ev2["candidates"], now_ms=1100, scene_fresh=True, current_scene_state=fog_scene)
    assert arb2.active_intent.intent_kind == "rts.scout_fog"

    # Scenario 3: High enemy pressure -> armor overtakes eco on soft utility; under_attack -> defense preempts by hard priority
    pressure_scene = _real_scene(
        facts={"cash": 2000, "projected_power_margin": 80, "war_factory_ready": True, "harvester_deficit": 1, "enemy_pressure": 1.5, "has_scout_unit": True, "under_attack": False},
        entity_counts={"enemy": 4},
    )
    ev3 = evaluate_contextual_decision_profile_stack(pressure_scene, payload, now_ms=1200)
    arb3 = arbitrate_intent_candidates(ev3["candidates"], now_ms=1200, scene_fresh=True, current_scene_state=pressure_scene)
    assert arb3.active_intent.intent_kind == "rts.build_tank"

    # Huge portfolio weight override on eco CANNOT override defense's hard priority when under_attack=True
    raid_scene = deepcopy(pressure_scene)
    raid_scene["facts"]["under_attack"] = True
    ev4 = evaluate_contextual_decision_profile_stack(
        raid_scene,
        payload,
        now_ms=1300,
        portfolio_weight_overrides={"eco:harv_deficit": 900.0},
    )
    arb4 = arbitrate_intent_candidates(ev4["candidates"], now_ms=1300, scene_fresh=True, current_scene_state=raid_scene)
    assert arb4.active_intent.intent_kind == "rts.rally_defense"
    eco_dec4 = next(d for d in arb4.candidate_decisions if d.intent_kind == "rts.build_harvester")
    assert eco_dec4.arbitration_outcome == "wait"
    assert eco_dec4.wait_reason.startswith("preempted_by_priority:")


def test_a3_runner_real_observation_boundary_cooldown_budget_and_revalidation():
    """A3: Runner rejects synthetic orchestrator context for star stacks, enforces cooldown/budget, and matches pre-issue revalidation."""
    profiles, hub_stack = _rts_five_cerebellum_resources()
    project = BlueprintV2Project(
        name="rts_a3_runner",
        entry_node="hub",
        nodes=[
            BlueprintV2Node("node_hub_stack", "resource.decision_profile_stack", params={"resource_id": "res_hub_stack"}),
            BlueprintV2Node("node_bp_eco", "resource.behavior_profile", params={"resource_id": "res_bp_eco"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack", params={"now_ms": 2000}),
            BlueprintV2Node("arb", "orchestrator.intent_arbiter"),
        ],
        resources=[*profiles, hub_stack],
        edges=[
            BlueprintV2Edge("e_stack", "resource", "node_hub_stack", "decision_profile_stack", "hub", "decision_profile_stack"),
            BlueprintV2Edge(
                "e_eco", "resource", "node_bp_eco", "behavior_profile", "hub", "behavior_profiles",
                binding_options={"binding_id": "eco", "channel": "production_veh", "cooldown_ms": 1000, "budget_cap": 1},
            ),
            BlueprintV2Edge("e_exec", "exec", "hub", "success", "arb", "exec_in"),
            BlueprintV2Edge("e_cands", "data", "hub", "candidates", "arb", "candidates"),
            BlueprintV2Edge("e_fresh", "data", "hub", "scene_fresh", "arb", "scene_fresh"),
        ],
        settings={"real_input": False},
    )
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())

    # Without bound real scene_state, star-mode stack MUST NOT synthesize orchestrator_stage scene
    res_no_obs = run_minimal_runtime_plan(plan, max_steps=10)
    assert res_no_obs.data_outputs["hub"]["scene_fresh"] is False
    assert res_no_obs.data_outputs["hub"]["candidates"] == []

    # Cooldown and budget cap enforcement on real scene
    payload = plan.node_map()["hub"].params["decision_profile_stack_payload"]
    scene = _real_scene(
        now_ms=2000,
        facts={"cash": 2000, "projected_power_margin": 80, "war_factory_ready": True, "harvester_deficit": 2},
    )
    cooled = evaluate_contextual_decision_profile_stack(
        scene, payload, now_ms=2000, channel_state={"eco": {"last_selected_ms": 1500, "selection_count": 0}}
    )
    assert all(c["intent_kind"] != "rts.build_harvester" for c in cooled["candidates"])
    assert any(r["binding_id"] == "eco" and r["detail"] == "subscription_cooldown_active" for r in cooled["profile_results"])

    exhausted = evaluate_contextual_decision_profile_stack(
        scene, payload, now_ms=5000, channel_state={"eco": {"last_selected_ms": 1000, "selection_count": 1}}
    )
    assert any(r["binding_id"] == "eco" and r["detail"] == "subscription_budget_exhausted" for r in exhausted["profile_results"])

    # Pre-issue revalidation preserves star multi-profile + portfolio overrides consistently
    # and cancels before issue when a higher-priority star cerebellum (defense) fires
    stack_val = deepcopy(hub_stack.value)
    stack_val["profile_bindings"].extend([
        {"binding_id": "eco", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "res_bp_eco", "binding_options": {"channel": "production_veh"}},
        {"binding_id": "defense", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "res_bp_defense", "binding_options": {"channel": "combat", "max_priority": 50}},
    ])
    full_proj = BlueprintV2Project(
        name="rts_a3_reval", entry_node="hub",
        nodes=[
            BlueprintV2Node("node_hub_stack", "resource.decision_profile_stack", params={"resource_id": "res_hub_stack"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack", params={"now_ms": 2000}),
        ],
        resources=[*profiles, BlueprintV2Resource("res_hub_stack", DECISION_PROFILE_STACK_RESOURCE_TYPE, "Hub", stack_val)],
        edges=[BlueprintV2Edge("e_s", "resource", "node_hub_stack", "decision_profile_stack", "hub", "decision_profile_stack")],
        settings={"real_input": False},
    )
    override_payload = deepcopy(
        compile_blueprint_v2_to_runtime_plan(full_proj, default_registry()).node_map()["hub"].params["decision_profile_stack_payload"]
    )
    override_payload["portfolio_weight_overrides"] = {"eco:harv_deficit": 25.0}
    scene_t1 = _real_scene(
        frame_id="frame:1", now_ms=2000,
        facts={"cash": 2000, "projected_power_margin": 80, "war_factory_ready": True, "harvester_deficit": 2, "under_attack": False},
    )
    scene_t1["perception"]["frame_manifest"]["materialization_id"] = "mat:same"
    scene_t1["perception"]["frame_manifest"]["captured_at_monotonic"] = 2.00
    eval_live = evaluate_contextual_decision_profile_stack(scene_t1, override_payload, now_ms=2000)
    reval_ctx = build_decision_profile_stack_revalidation_context(override_payload, stack_id="stack:rts_star_hub", source_node_id="hub")
    eco_cand = next(c for c in eval_live["candidates"] if c["intent_kind"] == "rts.build_harvester")
    action_target = {
        "x": 100, "y": 100, "coordinate_space": "window_client",
        "metadata": {
            "target_reference_kind": "spatial",
            "dynamic": False,
            "target_identity": "",
            "target_stable_key": eco_cand["dedupe_key"],
            "source_frame_manifest": scene_t1["perception"]["frame_manifest"],
            "source_frame_captured_at_monotonic": 2.00,
            "dispatch_final_admission": {
                "max_source_frame_age_ms": 500.0,
                "arbitration_revision": "rev:1",
                "scene_identity": scene_t1["perception"]["frame_manifest"],
                "priority_revalidation": {
                    "enabled": True,
                    "selected_priority": eco_cand["priority"],
                    "selected_stable_key": eco_cand["dedupe_key"],
                    "selected_intent_kind": eco_cand["intent_kind"],
                    "revalidation_context_kind": "decision_profile_stack",
                    "revalidation_context": reval_ctx,
                },
            },
        },
    }
    newer_calm = _real_scene(
        frame_id="frame:2", now_ms=2050,
        facts={"cash": 2000, "projected_power_margin": 80, "war_factory_ready": True, "harvester_deficit": 2, "under_attack": False},
    )
    newer_calm["perception"]["frame_manifest"]["materialization_id"] = "mat:same"
    newer_calm["perception"]["frame_manifest"]["captured_at_monotonic"] = 2.05
    admit_ok = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=2.06,
        latest_scene_state=newer_calm,
    )
    assert admit_ok.admitted is True

    newer_raid = deepcopy(newer_calm)
    newer_raid["frame_id"] = "frame:3"
    newer_raid["perception"]["frame_manifest"]["frame_id"] = "frame:3"
    newer_raid["perception"]["frame_manifest"]["captured_at_monotonic"] = 2.08
    newer_raid["facts"]["under_attack"] = True
    admit_preempted = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=2.09,
        latest_scene_state=newer_raid,
    )
    assert admit_preempted.admitted is False
    assert admit_preempted.reason == "higher_priority_candidate_available_at_issue"


def test_a4_two_tier_causal_reward_blocks_idle_farming_and_local_global_mismatch():
    """A4: Strict step rewards block idle farming & synthetic scenes; Tier-2 fitness catches local-success/global-loss."""
    before = _real_scene(frame_id="f0", now_ms=1000, facts={"power_ok": True, "hp": 100, "base_hp": 1000})
    same_after = _real_scene(frame_id="f1", now_ms=1100, facts={"power_ok": True, "hp": 100, "base_hp": 1000})
    verified_receipt = _canonical_receipt(run_id="run:1", outcome="CONFIRMED")
    unknown_receipt = _canonical_receipt(run_id="run:u", with_proof=False)
    rejected_receipt = _canonical_receipt(run_id="run:neg", outcome="REJECTED")

    # Counterexample 1: Unchanged power_ok=True must NOT farm reward under strict_causal_learning
    idle_res = evaluate_verifiable_environment_reward(
        before, same_after, verified_receipt,
        reward_terms=[{"scene_path": "facts.power_ok", "equals": True, "weight": 1.0}],
        strict_causal_learning=True,
    )
    assert idle_res["verifiable"] is False
    assert idle_res["reason"] == "NO_VERIFIABLE_STATE_TRANSITION"

    # Synthetic orchestrator scene rejected fail-closed
    synth = {"fresh": True, "synthetic_orchestrator_context": True, "scene_id": "orchestrator_stage", "facts": {"power_ok": True}}
    synth_res = evaluate_verifiable_environment_reward(
        synth, same_after, verified_receipt,
        reward_terms=[{"scene_path": "facts.power_ok", "equals": True, "weight": 1.0}],
        strict_causal_learning=True,
    )
    assert synth_res["verifiable"] is False
    assert synth_res["reason"] == "SYNTHETIC_SCENE_NOT_OBSERVATION"

    # EFFECT_UNKNOWN rejected under strict_causal_learning
    unk_res = evaluate_verifiable_environment_reward(
        before, _real_scene(frame_id="f2", now_ms=1200, facts={"power_ok": True, "hp": 120}),
        unknown_receipt,
        reward_terms=[{"scene_path": "facts.hp", "direction": "increase", "scale": 20.0, "weight": 1.0}],
        strict_causal_learning=True,
    )
    assert unk_res["verifiable"] is False
    assert unk_res["reason"] == "CAUSAL_EFFECT_NOT_VERIFIED_OR_REJECTED"

    # Negative env reward maps cleanly to [0, 1] memory_reward and commits cleanly to StrategyMemory!
    hurt_after = _real_scene(frame_id="f3", now_ms=1200, facts={"power_ok": True, "hp": 40})
    neg_res = evaluate_verifiable_environment_reward(
        before, hurt_after, rejected_receipt,
        reward_terms=[{"scene_path": "facts.hp", "direction": "increase", "scale": 30.0, "weight": 1.0}],
        strict_causal_learning=True,
    )
    assert neg_res["verifiable"] is True
    assert neg_res["raw_env_reward"] < 0.0
    assert 0.0 <= neg_res["memory_reward"] < 0.5
    assert neg_res["reward_contract_version"] == REWARD_CONTRACT_VERSION

    store = VerifiedStrategyMemoryStore()
    snap = store.immutable_snapshot()
    commit = store.compare_and_swap_commit(
        {
            "schema": "strategy_episode_v0_1",
            "episode_id": "ep:neg_1",
            "memory_scope_id": "boss_arena",
            "strategy_set_revision": "v2",
            "strategy_id": "dps_greedy",
            "verified": True,
            "success": False,
            "reward": neg_res["memory_reward"],
            "raw_env_reward": neg_res["raw_env_reward"],
        },
        expected_revision=snap["revision"],
        max_history_per_signature=32,
    )
    assert commit["ok"] is True and commit["committed"] is True

    # Wait candidate cannot attribute rewards even if dispatch evidence was misrouted
    wait_attr = attribute_candidate_dispatch_episode(
        {
            "intent_id": "int:1", "candidate_id": "c1", "intent_kind": "rts.eco", "priority": 10, "utility": 50,
            "strategy_id": "s1", "memory_scope_id": "ms1", "strategy_set_revision": "v1",
            "strategy_snapshot_revision": 0, "strategy_snapshot_hash": "h1",
            "utility_provenance": {"source": "verified_strategy_memory_immutable_snapshot"},
            "scene_identity": before["perception"]["frame_manifest"], "arbitration_revision": "arev:1",
        },
        {
            "schema": STRATEGY_DISPATCH_EVIDENCE_SCHEMA,
            "contract": STRATEGY_DISPATCH_EVIDENCE_CONTRACT,
            "runner_owned": True,
            "strategy_memory_write": False,
            "provider_business_orchestration": False,
            "blueprint_mutation": False,
            "dispatch_result_schema": "active_goal_dispatch_result_v0_1",
            "dispatch_ok": True,
            "executor_invoked": True,
            "arbitration_outcome": "wait",
            "dispatch_envelope": {
                "dispatch_id": "d1", "goal_id": "g1", "intent_id": "int:1", "candidate_id": "c1",
                "intent_kind": "rts.eco", "arbitration_revision": "arev:1",
                "scene_identity": before["perception"]["frame_manifest"], "source_evidence_ids": [],
                "binding_id": "b1", "executor_ref": "ex1",
            },
            "dispatch_receipt": {
                "schema_version": "goal_dispatch_receipt_v0_1", "receipt_id": "rc1",
                "dispatch_id": "d1", "goal_id": "g1", "intent_id": "int:1",
                "binding_id": "b1", "executor_ref": "ex1", "status": "succeeded",
            },
            "goal_result_feedback": {"feedback_id": "fb1", "receipt_id": "rc1", "goal_id": "g1", "intent_id": "int:1", "status": "success"},
        },
        run_id="run:1",
    )
    assert wait_attr.ok is False
    assert wait_attr.error_code == "GENERIC_STRATEGY_EPISODE_WAIT_OR_REJECTED_NOT_LEARNABLE"

    # Counterexample 2: Last step succeeded locally, yet global base HP collapsed -> low Tier-2 Episode Fitness
    end_collapsed = _real_scene(frame_id="f_end", now_ms=9000, facts={"power_ok": True, "hp": 100, "base_hp": 100})
    fit_bad = evaluate_episode_portfolio_fitness(
        before, end_collapsed,
        [verified_receipt],
        fitness_terms=[{"scene_path": "facts.base_hp", "direction": "increase", "scale": 300.0, "weight": 1.0}],
    )
    assert fit_bad["eligible"] is True
    assert fit_bad["last_step_succeeded"] is True
    assert fit_bad["episode_fitness"] < 0.1

    # Too many UNKNOWN steps -> fails evidence coverage gate
    fit_low_cov = evaluate_episode_portfolio_fitness(
        before, _real_scene(frame_id="f_win", now_ms=9000, facts={"base_hp": 1500}),
        [verified_receipt, unknown_receipt, unknown_receipt, unknown_receipt],
        fitness_terms=[{"scene_path": "facts.base_hp", "direction": "increase", "scale": 300.0, "weight": 1.0}],
        min_evidence_coverage=0.75,
    )
    assert fit_low_cov["eligible"] is False
    assert fit_low_cov["reason"] == "INSUFFICIENT_EVIDENCE_COVERAGE"

    # Unclean terminal release -> safety fault immediately invalidates episode
    unclean_receipt = _canonical_receipt(run_id="run:bad", body_clean=False)
    fit_unsafe = evaluate_episode_portfolio_fitness(
        before, _real_scene(frame_id="f_win", now_ms=9000, facts={"base_hp": 1500}),
        [unclean_receipt],
        fitness_terms=[{"scene_path": "facts.base_hp", "direction": "increase", "scale": 300.0, "weight": 1.0}],
    )
    assert fit_unsafe["eligible"] is False
    assert fit_unsafe["invalidated_by_safety"] is True


class _CountingDurableRepo(DurableStrategyRepository):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.write_calls = 0

    def compare_and_swap_write(self, state: dict[str, Any], *, expected_revision: int):
        self.write_calls += 1
        return super().compare_and_swap_write(state, expected_revision=expected_revision)


def test_a5_whole_portfolio_topk_archive_training_toggle_and_bounded_storage(tmp_path: Path):
    """A5: Single training_enabled toggle, paired Wilson LCB Top-K promotion/eviction, and single-fsync bounded storage."""
    repo = _CountingDurableRepo(tmp_path / "strategy_memory.json")
    store = VerifiedStrategyMemoryStore(durable_repository=repo)
    scope = "openra_skirmish"
    family = "rts_macro_v1"

    # 1. training_enabled=False suppresses peer calibration, bandit warmup, and portfolio writes
    snap0 = store.immutable_snapshot()
    proj_off = StrategyUtilityProjectionService(snap0, training_enabled=False)
    p_res = proj_off.project(
        {
            "memory_scope_id": scope,
            "strategy_set_revision": "r1",
            "strategy_id": "s1",
            "approved_strategy_ids": ["s1", "s2"],
            "base_utility": 50,
            "scope_source": {"kind": "behavior_profile", "source_id": "bp:1", "revision": "v1"},
        },
        {"enable_peer_calibration": True, "min_verified_episodes": 3},
    )
    assert p_res.ok is True
    assert p_res.projection["calibration_deficit"] == 0

    bandit_off = project_contextual_bandit(
        ["baseline", "v1", "v2"],
        snap0,
        memory_scope_id=scope,
        strategy_set_revision="r1",
        training_enabled=False,
    )
    assert bandit_off["strategy_id"] == "baseline"
    assert bandit_off["selected_reason"] == "training_disabled_baseline"

    blocked_write = evaluate_and_commit_portfolio_episode(
        store,
        expected_revision=snap0["revision"],
        memory_scope_id=scope,
        family_id=family,
        reward_contract_version=REWARD_CONTRACT_VERSION,
        slot_id="baseline",
        weight_vector={"eco:harv_deficit": 10.0},
        scenario_id="sc_1",
        episode_id="ep_blocked",
        episode_fitness_result={"eligible": True, "episode_fitness": 0.9, "raw_fitness": 0.8, "evidence_coverage_ratio": 1.0, "reward_contract_version": REWARD_CONTRACT_VERSION},
        training_enabled=False,
    )
    assert blocked_write["committed"] is False
    assert blocked_write["reason"] == "TRAINING_DISABLED"
    assert repo.write_calls == 0

    # Canonical post-P services with training_enabled=False disables commit service even if commit_authorized=True
    dummy_proj = BlueprintV2Project(name="dummy", entry_node="n1", nodes=[BlueprintV2Node("n1", "flow.wait")])
    bundle = build_canonical_post_p_services(
        project=dummy_proj,
        run_id="r_live",
        window_service=object(),
        strategy_memory=store,
        strategy_memory_commit_authorized=True,
        training_enabled=False,
    )
    live_proj = bundle.strategy_utility_projector(
        {
            "memory_scope_id": scope, "strategy_set_revision": "r1", "strategy_id": "s1",
            "approved_strategy_ids": ["s1", "s2"], "base_utility": 50,
            "scope_source": {"kind": "behavior_profile", "source_id": "bp:1", "revision": "v1"},
        },
        {"enable_peer_calibration": True, "min_verified_episodes": 3},
    )
    assert live_proj.projection["calibration_deficit"] == 0

    # 2. Training enabled: calibrate baseline on 5 paired scenarios (mean fitness ~0.55)
    base_weights = {"eco:harv_deficit": 0.0, "armor:enemy_pressure": 0.0}
    for i in range(5):
        snap = store.immutable_snapshot()
        sel = select_portfolio_for_episode(
            snap, memory_scope_id=scope, family_id=family,
            reward_contract_version=REWARD_CONTRACT_VERSION,
            training_enabled=True, max_elites=3, baseline_weights=base_weights, min_paired_trials=5,
        )
        assert sel["slot_id"] == "baseline"
        res = evaluate_and_commit_portfolio_episode(
            store, expected_revision=snap["revision"], memory_scope_id=scope, family_id=family,
            reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="baseline",
            weight_vector=base_weights, scenario_id=f"sc_{i}", episode_id=f"ep_base_{i}",
            episode_fitness_result={"eligible": True, "episode_fitness": 0.55, "raw_fitness": 0.1, "evidence_coverage_ratio": 1.0, "reward_contract_version": REWARD_CONTRACT_VERSION},
            training_enabled=True, max_elites=3, min_paired_trials=5,
        )
        assert res["committed"] is True

    # Safety fault aborts training round with zero writes
    writes_before_fault = repo.write_calls
    aborted = evaluate_and_commit_portfolio_episode(
        store, expected_revision=store.immutable_snapshot()["revision"],
        memory_scope_id=scope, family_id=family, reward_contract_version=REWARD_CONTRACT_VERSION,
        slot_id="challenger", weight_vector={"eco:harv_deficit": 15.0, "armor:enemy_pressure": 5.0},
        scenario_id="sc_0", episode_id="ep_fault",
        episode_fitness_result={"eligible": False, "invalidated_by_safety": True, "reason": "STEP_RECEIPT_UNCLEAN_OR_INTERRUPTED"},
        training_enabled=True, max_elites=3, min_paired_trials=5,
    )
    assert aborted["committed"] is False
    assert aborted["training_round_aborted"] is True
    assert repo.write_calls == writes_before_fault

    def _run_challenger(name: str, weights: dict[str, float], fitness: float, *, trials: int = 5) -> dict[str, Any]:
        last = {}
        for i in range(trials):
            snap = store.immutable_snapshot()
            writes_before = repo.write_calls
            last = evaluate_and_commit_portfolio_episode(
                store, expected_revision=snap["revision"], memory_scope_id=scope, family_id=family,
                reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="challenger",
                weight_vector=weights, scenario_id=f"sc_{i}", episode_id=f"ep_{name}_{i}",
                episode_fitness_result={"eligible": True, "episode_fitness": fitness, "raw_fitness": (fitness * 2.0) - 1.0, "evidence_coverage_ratio": 1.0, "reward_contract_version": REWARD_CONTRACT_VERSION},
                training_enabled=True, max_elites=3, min_paired_trials=5, min_lcb_gain=0.02,
            )
            assert last["committed"] is True
            # Each episode boundary performs strictly ONE atomic durable write
            assert repo.write_calls == writes_before + 1
        return last

    # 3 lucky wins are NOT enough to promote under min_paired_trials=5
    lucky3 = _run_challenger("lucky3", {"eco:harv_deficit": 5.0, "armor:enemy_pressure": 0.0}, 0.95, trials=3)
    assert lucky3["promotion_action"] == "recorded"

    # Challenger A (5 paired trials, fitness 0.85) -> promotes to elite_1
    c_a = _run_challenger("ch_a", {"eco:harv_deficit": 10.0, "armor:enemy_pressure": 0.0}, 0.85)
    assert c_a["promotion_action"] == "promoted_new_elite"
    assert c_a["promoted_target_slot"] == "elite_1"

    # Near-duplicate Challenger A+ (within L2 similarity threshold, higher fitness 0.95) -> refreshes elite_1 in-place!
    c_a_plus = _run_challenger("ch_a_plus", {"eco:harv_deficit": 10.05, "armor:enemy_pressure": 0.02}, 0.95)
    assert c_a_plus["promotion_action"] == "refreshed_similar_elite"
    assert c_a_plus["promoted_target_slot"] == "elite_1"

    # Fill elite_2 (0.82) and elite_3 (0.88)
    c_b = _run_challenger("ch_b", {"eco:harv_deficit": 0.0, "armor:enemy_pressure": 12.0}, 0.82)
    assert c_b["promoted_target_slot"] == "elite_2"
    c_c = _run_challenger("ch_c", {"eco:harv_deficit": 15.0, "armor:enemy_pressure": 15.0}, 0.88)
    assert c_c["promoted_target_slot"] == "elite_3"

    # Distinct stronger Challenger D (0.99) evicts weakest elite (elite_2), NEVER baseline!
    c_d = _run_challenger("ch_d", {"eco:harv_deficit": 25.0, "armor:enemy_pressure": -5.0}, 0.99)
    assert c_d["promotion_action"] == "evicted_weakest_elite"
    assert c_d["promoted_target_slot"] == "elite_2"

    # Live mode (training_enabled=False) deterministically picks top verified elite (elite_2 @ 0.99)
    final_snap = store.immutable_snapshot()
    live_pick = select_portfolio_for_episode(
        final_snap, memory_scope_id=scope, family_id=family,
        reward_contract_version=REWARD_CONTRACT_VERSION,
        training_enabled=False, max_elites=3, baseline_weights=base_weights, min_paired_trials=5,
    )
    assert live_pick["slot_id"] == "elite_2"
    assert live_pick["weight_vector"] == {"eco:harv_deficit": 25.0, "armor:enemy_pressure": -5.0}

    # Bounded total storage invariant: <= K + 2 performance rows in this scope/revision, and baseline preserved
    set_rev = portfolio_strategy_set_revision(family, REWARD_CONTRACT_VERSION)
    scoped_rows = [
        row for row in final_snap["performance"]
        if row.get("memory_scope_id") == scope and row.get("strategy_set_revision") == set_rev
    ]
    assert len(scoped_rows) <= 5  # baseline + 3 elites + challenger
    assert any(row["strategy_id"] == "baseline" for row in scoped_rows)

    # Reward contract version change isolates scores (zero silent inheritance)
    isolated = select_portfolio_for_episode(
        final_snap, memory_scope_id=scope, family_id=family,
        reward_contract_version="verifiable_env_reward_v3",
        training_enabled=False, max_elites=3, baseline_weights=base_weights, min_paired_trials=5,
    )
    assert isolated["slot_id"] == "baseline"
    assert isolated["elites"] == []

    # Verify Wilson LCB sanity (3/3 is well below 0.65, confirming why 2-3 lucky trials aren't sufficient)
    assert 0.40 < wilson_lower_confidence_bound(3.0, 3) < 0.50


def test_a5_same_product_code_works_for_boss_action_mechanics_domain():
    """Verify the exact same star DecisionProfileStack + Portfolio Archive drives action-game boss mechanics."""
    boss_profiles = [
        BlueprintV2Resource(
            id="bp_dodge", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="Dodge",
            value={
                "schema_version": "behavior_profile_v0_1", "profile_id": "boss:dodge", "scope": {"scene_id": "boss_room"},
                "candidate_rules": [{
                    "rule_id": "dodge_red", "conditions": [{"path": "facts.in_combat", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "action.dodge", "priority": 10, "utility": 10,
                        "utility_scoring": {"portfolio_feature_namespace": "dodge", "terms": [
                            {"term_id": "red_circle", "path": "facts.red_circle_active", "weight": 0.0},
                        ]},
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="bp_orb", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="InteractOrb",
            value={
                "schema_version": "behavior_profile_v0_1", "profile_id": "boss:orb", "scope": {"scene_id": "boss_room"},
                "candidate_rules": [{
                    "rule_id": "grab_orb", "conditions": [{"path": "facts.in_combat", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "action.interact_orb", "priority": 10, "utility": 10,
                        "utility_scoring": {"portfolio_feature_namespace": "orb", "terms": [
                            {"term_id": "orb_visible", "path": "facts.mechanic_orb_visible", "weight": 0.0},
                        ]},
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="bp_dps", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="BasicDPS",
            value={
                "schema_version": "behavior_profile_v0_1", "profile_id": "boss:dps", "scope": {"scene_id": "boss_room"},
                "candidate_rules": [{
                    "rule_id": "basic_attack", "conditions": [{"path": "facts.in_combat", "operator": "truthy"}],
                    "candidate": {"intent_kind": "action.basic_dps", "priority": 10, "utility": 25},
                }],
            },
        ),
    ]
    stack_res = BlueprintV2Resource(
        id="boss_hub", resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE, name="BossHub",
        value={
            "schema_version": "decision_profile_stack_v0_1", "stack_id": "stack:boss_hub",
            "scope": {"scene_id": "boss_room"}, "selection_mode": SELECTION_MODE_ALL_MATCHING_STAR,
            "profile_bindings": [
                {"binding_id": "dodge", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_dodge"},
                {"binding_id": "orb", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_orb"},
                {"binding_id": "dps", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_dps"},
            ],
        },
    )
    proj = BlueprintV2Project(
        name="boss_rl_exam", entry_node="hub",
        nodes=[
            BlueprintV2Node("node_boss_hub", "resource.decision_profile_stack", params={"resource_id": "boss_hub"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack"),
        ],
        resources=[*boss_profiles, stack_res],
        edges=[BlueprintV2Edge("e1", "resource", "node_boss_hub", "decision_profile_stack", "hub", "decision_profile_stack")],
        settings={"real_input": False},
    )
    payload = compile_blueprint_v2_to_runtime_plan(proj, default_registry()).node_map()["hub"].params["decision_profile_stack_payload"]

    red_scene = _real_scene(scene_id="boss_room", facts={"in_combat": True, "red_circle_active": True, "mechanic_orb_visible": False})
    orb_scene = _real_scene(scene_id="boss_room", facts={"in_combat": True, "red_circle_active": False, "mechanic_orb_visible": True})

    # Zero-prior baseline greedily attacks during red circle and ignores mechanic orb
    base_red = arbitrate_intent_candidates(evaluate_contextual_decision_profile_stack(red_scene, payload, now_ms=1000)["candidates"], now_ms=1000, scene_fresh=True, current_scene_state=red_scene)
    assert base_red.active_intent.intent_kind == "action.basic_dps"

    # Learned portfolio weights (same unchanged Saved Blueprint!) dodge red circles and interact with mechanic orbs
    learned = {"dodge:red_circle": 60.0, "orb:orb_visible": 50.0}
    learned_red = arbitrate_intent_candidates(evaluate_contextual_decision_profile_stack(red_scene, payload, now_ms=1000, portfolio_weight_overrides=learned)["candidates"], now_ms=1000, scene_fresh=True, current_scene_state=red_scene)
    learned_orb = arbitrate_intent_candidates(evaluate_contextual_decision_profile_stack(orb_scene, payload, now_ms=1100, portfolio_weight_overrides=learned)["candidates"], now_ms=1100, scene_fresh=True, current_scene_state=orb_scene)
    assert learned_red.active_intent.intent_kind == "action.dodge"
    assert learned_orb.active_intent.intent_kind == "action.interact_orb"


def test_a6_seal_utility_abstention_stack_arbiter_and_revalidation_parity():
    """A6-Seal Gap 1: Non-positive / below-threshold scored utility cleanly abstains across evaluator, stack, arbiter, and final revalidation."""
    from automation_studio.decision_profile_stack import build_decision_profile_stack_revalidation_context
    from automation_studio.output_dispatch_final_admission import _evaluate_revalidation_context

    bp_power = BlueprintV2Resource(
        id="bp_power_abstain",
        resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
        name="Power",
        value={
            "schema_version": "behavior_profile_v0_1",
            "profile_id": "seal:power",
            "scope": {"scene_id": "skirmish"},
            "candidate_rules": [{
                "rule_id": "queue_powr",
                "conditions": [{"path": "facts.has_yard", "operator": "truthy"}],
                "candidate": {
                    "intent_kind": "rts.build_powr",
                    "priority": 25,
                    "utility": 25,
                    "utility_scoring": {
                        "terms": [{"term_id": "excess", "path": "facts.power_excess", "baseline": 60.0, "scale": 40.0, "weight": -65.0}],
                    },
                },
            }],
        },
    )
    bp_turret = BlueprintV2Resource(
        id="bp_turret_abstain",
        resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
        name="Turret",
        value={
            "schema_version": "behavior_profile_v0_1",
            "profile_id": "seal:turret",
            "scope": {"scene_id": "skirmish"},
            "candidate_rules": [{
                "rule_id": "queue_turret",
                "conditions": [{"path": "facts.has_yard", "operator": "truthy"}],
                "candidate": {
                    "intent_kind": "rts.build_turret",
                    "priority": 25,
                    "utility": 30,
                    "utility_scoring": {
                        "abstain_below": 1,
                        "terms": [{"term_id": "count", "path": "facts.turret_count", "weight": -12.0}],
                    },
                },
            }],
        },
    )
    stack_res = BlueprintV2Resource(
        id="seal_stack",
        resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE,
        name="SealStack",
        value={
            "schema_version": "decision_profile_stack_v0_1",
            "stack_id": "stack:seal_abstain",
            "scope": {"scene_id": "skirmish"},
            "selection_mode": SELECTION_MODE_ALL_MATCHING_STAR,
            "require_real_observation": True,
            "min_bid_utility": 1,
            "profile_bindings": [
                {"binding_id": "power", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_power_abstain"},
                {"binding_id": "turret", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_turret_abstain"},
            ],
        },
    )
    proj = BlueprintV2Project(
        name="seal_abstain_proj",
        entry_node="hub",
        nodes=[
            BlueprintV2Node("node_stack", "resource.decision_profile_stack", params={"resource_id": "seal_stack"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack"),
        ],
        resources=[bp_power, bp_turret, stack_res],
        edges=[BlueprintV2Edge("e1", "resource", "node_stack", "decision_profile_stack", "hub", "decision_profile_stack")],
        settings={"real_input": False},
    )
    compiled_payload = compile_blueprint_v2_to_runtime_plan(proj, default_registry()).node_map()["hub"].params["decision_profile_stack_payload"]
    assert compiled_payload["min_bid_utility"] == 1.0

    # Both cerebellums score negative (-121 and -6) -> both cleanly abstain (zero candidates, ok=True)!
    abundant_scene = _real_scene(scene_id="skirmish", facts={"has_yard": True, "power_excess": 150, "turret_count": 3})
    eval_res = evaluate_contextual_decision_profile_stack(abundant_scene, compiled_payload, now_ms=1000)
    assert eval_res["ok"] is True
    assert eval_res["outcome"] == "no_candidate"
    assert eval_res["candidates"] == []
    assert eval_res["abstained_candidate_count"] == 2

    # Exact parity at final pre-issue revalidation boundary!
    reval_ctx = build_decision_profile_stack_revalidation_context(compiled_payload, stack_id="stack:seal_abstain")
    reval_ok, reval_fresh, reval_outcome, _detail, reval_cands, _diag, _kind = _evaluate_revalidation_context(
        abundant_scene, reval_ctx, now_ms=1000,
    )
    assert reval_ok is True and reval_fresh is True
    assert reval_outcome == "no_candidate"
    assert reval_cands == []

    # When power drops (excess=20 -> +90), power bids positively while turret (-6) still abstains!
    low_power_scene = _real_scene(scene_id="skirmish", facts={"has_yard": True, "power_excess": 20, "turret_count": 3})
    eval_low = evaluate_contextual_decision_profile_stack(low_power_scene, compiled_payload, now_ms=1100)
    assert [c["intent_kind"] for c in eval_low["candidates"]] == ["rts.build_powr"]
    assert eval_low["abstained_candidate_count"] == 1

    # Direct IntentArbiter min_utility also enforces abstention; legacy default (min_utility=None) keeps utility=0 alive!
    zero_cand = {"candidate_id": "c_zero", "intent_kind": "legacy.zero", "priority": 10, "utility": 0, "valid": True, "enabled": True}
    neg_cand = {"candidate_id": "c_neg", "intent_kind": "scored.neg", "priority": 10, "utility": -6, "valid": True, "enabled": True}
    legacy_arb = arbitrate_intent_candidates([zero_cand], now_ms=1000, scene_fresh=True)
    assert legacy_arb.outcome == "selected" and legacy_arb.active_intent.intent_kind == "legacy.zero"
    strict_arb = arbitrate_intent_candidates([zero_cand, neg_cand], now_ms=1000, scene_fresh=True, min_utility=1)
    assert strict_arb.outcome == "no_candidate"
    assert all(d.reason == "utility_below_min_threshold" for d in strict_arb.candidate_decisions)


def test_a6_seal_long_loop_tier1_causal_evidence_aggregation_and_forgery_guards():
    """A6-Seal Gap 2: Long-loop single-Run causal evidence aggregates truthfully and rejects synthetic/forged summaries."""
    from automation_studio.action_effect_verification import (
        ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA,
        causal_verdict_matches,
        evaluate_orchestrator_episode_verdict,
    )

    before = _real_scene(frame_id="f1", now_ms=10000, facts={"busy": False, "count": 1, "score": 100})
    after_ok = _real_scene(frame_id="f2", now_ms=10400, facts={"busy": True, "count": 2, "score": 250})
    after_no = _real_scene(frame_id="f3", now_ms=10400, facts={"busy": False, "count": 1, "score": 100})

    # 1. Delta postcondition (scene_path_increased) produces hash-verifiable VERIFIED proof
    ev_inc = evaluate_orchestrator_episode_verdict(
        run_id="run:loop1", action_id="ic:1",
        postcondition={"kind": "scene_path_increased", "scene_path": "facts.count", "negative_on_fresh_mismatch": True},
        before_observation=before, after_observation=after_ok,
        action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
        issued_action_count=1, input_clean=True,
    )
    assert ev_inc["verdict"] == "VERIFIED"
    assert causal_verdict_matches(ev_inc["causal_verification"], run_id="run:loop1", action_id="ic:1") is True

    # 2. Fresh mismatch with negative_on_fresh_mismatch=True settles as REJECTED
    ev_rej = evaluate_orchestrator_episode_verdict(
        run_id="run:loop1", action_id="ic:2",
        postcondition={"kind": "scene_path_increased", "scene_path": "facts.count", "negative_on_fresh_mismatch": True},
        before_observation=before, after_observation=after_no,
        action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
        issued_action_count=1, input_clean=True,
    )
    assert ev_rej["verdict"] == "REJECTED"

    # 3. Synthetic orchestrator scene is rejected fail-closed as UNKNOWN
    synth = {
        "frame_id": "synth:1", "scene_id": "orchestrator_stage", "fresh": True,
        "observed_at_ms": 10000, "max_age_ms": 5000, "expires_at_ms": 15000,
        "synthetic_orchestrator_context": True, "facts": {"busy": False}, "entities": [],
    }
    ev_synth = evaluate_orchestrator_episode_verdict(
        run_id="run:loop1", action_id="ic:3",
        postcondition={"kind": "scene_path_equals", "scene_path": "facts.busy", "expected": True},
        before_observation=synth, after_observation=after_ok,
        action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
        issued_action_count=1, input_clean=True,
    )
    assert ev_synth["verdict"] == "UNKNOWN"
    assert ev_synth["reason"] == "CAUSAL_SYNTHETIC_OBSERVATION_REJECTED"

    # 4. Long-loop receipt with authoritative proof-backed episode_verification_summary aggregates real coverage
    from types import SimpleNamespace
    from automation_studio.action_effect_verification import summarize_orchestrator_episodes

    settled_eps = []
    for i in range(7):
        ev = evaluate_orchestrator_episode_verdict(
            run_id="run:long1", action_id=f"ic:v{i}",
            postcondition={"kind": "scene_path_increased", "scene_path": "facts.count", "negative_on_fresh_mismatch": True},
            before_observation=before, after_observation=after_ok,
            action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
            issued_action_count=1, input_clean=True,
        )
        settled_eps.append({"episode_id": f"ep:v{i}", "episode_kind": "intent_cycle", "verdict": ev["verdict"], "input_clean": True, "aborted_inflight": False, "causal_verification": ev["causal_verification"]})
    ev_r = evaluate_orchestrator_episode_verdict(
        run_id="run:long1", action_id="ic:r0",
        postcondition={"kind": "scene_path_increased", "scene_path": "facts.count", "negative_on_fresh_mismatch": True},
        before_observation=before, after_observation=after_no,
        action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
        issued_action_count=1, input_clean=True,
    )
    settled_eps.append({"episode_id": "ep:r0", "episode_kind": "intent_cycle", "verdict": ev_r["verdict"], "input_clean": True, "aborted_inflight": False, "causal_verification": ev_r["causal_verification"]})
    for i in range(2):
        ev_u = evaluate_orchestrator_episode_verdict(
            run_id="run:long1", action_id=f"ic:u{i}",
            postcondition=None,
            before_observation=before, after_observation=after_ok,
            action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
            issued_action_count=1, input_clean=True,
        )
        settled_eps.append({"episode_id": f"ep:u{i}", "episode_kind": "intent_cycle", "verdict": ev_u["verdict"], "input_clean": True, "aborted_inflight": False, "causal_verification": ev_u["causal_verification"]})

    long_receipt = _canonical_receipt(run_id="run:long1", with_proof=False)
    long_receipt["episode_verification_summary"] = summarize_orchestrator_episodes(
        SimpleNamespace(run_id="run:long1", orchestrator_episode_results=settled_eps),
        run_id="run:long1",
    )
    fit_ok = evaluate_episode_portfolio_fitness(
        before, after_ok, [long_receipt],
        fitness_terms=[{"scene_path": "facts.score", "direction": "increase", "scale": 150.0, "weight": 1.0}],
        min_evidence_coverage=0.75,
    )
    assert fit_ok["eligible"] is True
    assert fit_ok["step_evidence_source"] == "orchestrator_episode_summary"
    assert fit_ok["total_steps"] == 10
    assert fit_ok["verified_steps"] == 7
    assert fit_ok["rejected_steps"] == 1
    assert fit_ok["unknown_steps"] == 2
    assert fit_ok["evidence_coverage_ratio"] == 0.8

    # 5. Unsigned forged 6-field summary, tampered summary, foreign run_id, and empty receipts all fail closed!
    forged_6field = dict(long_receipt)
    forged_6field["episode_verification_summary"] = {
        "schema": ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA,
        "run_id": "run:long1",
        "total_episodes": 10, "verified_count": 10, "rejected_count": 0, "unknown_count": 0,
    }
    fit_forged = evaluate_episode_portfolio_fitness(
        before, after_ok, [forged_6field],
        fitness_terms=[{"scene_path": "facts.score", "direction": "increase", "scale": 150.0, "weight": 1.0}],
        min_evidence_coverage=0.50,
    )
    assert fit_forged["eligible"] is False
    assert fit_forged["reason"] == "INSUFFICIENT_EVIDENCE_COVERAGE"
    assert fit_forged["evidence_coverage_ratio"] == 0.0

    bad_summary = dict(long_receipt)
    bad_summary["episode_verification_summary"] = {
        **dict(long_receipt["episode_verification_summary"]),
        "run_id": "run:FOREIGN",
    }
    fit_foreign = evaluate_episode_portfolio_fitness(
        before, after_ok, [bad_summary],
        fitness_terms=[{"scene_path": "facts.score", "direction": "increase", "scale": 150.0, "weight": 1.0}],
        min_evidence_coverage=0.50,
    )
    assert fit_foreign["eligible"] is False
    assert fit_foreign["reason"] == "INSUFFICIENT_EVIDENCE_COVERAGE"
    assert fit_foreign["evidence_coverage_ratio"] == 0.0


def test_stage1_red_team_r1_strategy_memory_and_training_toggle_hardening(tmp_path):
    """Red-team R1: training_enabled=False blocks terminal writes, direct elite write forbidden, exact promotion stats, paired scenarios, NaN fail-closed."""
    from automation_studio.canonical_post_p_services import build_canonical_post_p_services
    from automation_studio.strategy_memory import StrategyEpisodeCommitService
    from automation_studio.resident_request_inbox import ResidentRunOptions, ResidentRunSavedBlueprintRequest

    # R1-1: build_canonical_post_p_services(training_enabled=False) binds commit_authorized=False on strategy_terminal_finalizer
    store = VerifiedStrategyMemoryStore(durable_repository=DurableStrategyRepository(tmp_path / "r1_mem.json"))
    bundle = build_canonical_post_p_services(
        project=BlueprintV2Project(name="r1_test", entry_node=""),
        run_id="run:r1_test",
        window_service=None,
        strategy_memory=store,
        training_enabled=False,
        strategy_memory_commit_authorized=True,
    )
    assert bundle.strategy_terminal_finalizer.keywords.get("commit_authorized") is False

    # Direct StrategyEpisodeCommitService(commit_authorized=False) refuses immediate and terminal commits
    committer = StrategyEpisodeCommitService(store, defer_until_run_terminal=True, commit_authorized=False)
    committer._pending.append({"staged_receipt": {"commit_id": "c1"}, "episode": {}, "policy": {}})
    fin = committer.finalize_run_terminal(True, commit_authorized=True)
    assert fin["aborted"] is True
    assert fin["final_receipts"][0]["error_code"] == "STRATEGY_COMMIT_NOT_AUTHORIZED"
    assert store.immutable_snapshot()["revision"] == 0

    # R1-4: ResidentRunOptions & ResidentRunSavedBlueprintRequest propagate training_enabled
    opts = ResidentRunOptions(training_enabled=False)
    assert opts.to_canonical_request(tmp_path / "bp.json").training_enabled is False
    req = ResidentRunSavedBlueprintRequest(project_path=tmp_path / "bp.json", run=opts, training_enabled=False)
    assert req.training_enabled is False

    # R1-2 + R1-6: Direct elite write forbidden; NaN/Inf fitness rejected cleanly without corrupting durable repo
    fit_ok = {"eligible": True, "invalidated_by_safety": False, "episode_fitness": 0.90, "raw_fitness": 0.80, "evidence_coverage_ratio": 1.0, "reward_contract_version": REWARD_CONTRACT_VERSION}
    direct_elite = evaluate_and_commit_portfolio_episode(
        store, expected_revision=0, memory_scope_id="scope:r1", family_id="fam:r1",
        reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="elite_1",
        weight_vector={"w": 5.0}, scenario_id="s0", episode_id="ep_direct",
        episode_fitness_result=fit_ok, training_enabled=True, commit_authorized=True,
    )
    assert direct_elite["ok"] is False and direct_elite["reason"] == "PORTFOLIO_DIRECT_ELITE_WRITE_FORBIDDEN"

    fit_nan = {**fit_ok, "episode_fitness": float("nan")}
    res_nan = evaluate_and_commit_portfolio_episode(
        store, expected_revision=0, memory_scope_id="scope:r1", family_id="fam:r1",
        reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="baseline",
        weight_vector={"w": 0.0}, scenario_id="s0", episode_id="ep_nan",
        episode_fitness_result=fit_nan, training_enabled=True, commit_authorized=True,
    )
    assert res_nan["ok"] is False and res_nan["reason"] == "EPISODE_FITNESS_NOT_FINITE"
    assert store.immutable_snapshot()["revision"] == 0

    # R1-3 + R1-5: Exact cumulative stats preserved across challenger->elite promotion even with max_history_per_signature=2,
    # AND challenger padding non-overlapping easy scenarios cannot beat baseline on paired scenarios!
    for i in range(6):
        rev = store.immutable_snapshot()["revision"]
        r = evaluate_and_commit_portfolio_episode(
            store, expected_revision=rev, memory_scope_id="scope:r1", family_id="fam:r1",
            reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="baseline",
            weight_vector={"w": 0.0}, scenario_id=f"s{i}", episode_id=f"base_{i}",
            episode_fitness_result={**fit_ok, "episode_fitness": 0.60},
            training_enabled=True, commit_authorized=True, max_history_per_signature=2, min_paired_trials=6,
        )
        assert r["committed"] is True

    # Padded challenger: loses on paired s0..s5 (0.50), wins 10 easy unpaired scenarios e0..e9 (1.00) -> MUST NOT promote!
    for i in range(6):
        rev = store.immutable_snapshot()["revision"]
        r = evaluate_and_commit_portfolio_episode(
            store, expected_revision=rev, memory_scope_id="scope:r1", family_id="fam:r1",
            reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="challenger",
            weight_vector={"w": 1.0}, scenario_id=f"s{i}", episode_id=f"pad_s{i}",
            episode_fitness_result={**fit_ok, "episode_fitness": 0.50},
            training_enabled=True, commit_authorized=True, max_history_per_signature=2, min_paired_trials=6,
        )
        assert r["promoted_target_slot"] == ""
    for i in range(10):
        rev = store.immutable_snapshot()["revision"]
        r = evaluate_and_commit_portfolio_episode(
            store, expected_revision=rev, memory_scope_id="scope:r1", family_id="fam:r1",
            reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="challenger",
            weight_vector={"w": 1.0}, scenario_id=f"easy_{i}", episode_id=f"pad_e{i}",
            episode_fitness_result={**fit_ok, "episode_fitness": 1.00},
            training_enabled=True, commit_authorized=True, max_history_per_signature=2, min_paired_trials=6,
        )
        assert r["promoted_target_slot"] == ""

    # Genuine winner across 6 paired trials with max_history_per_signature=2 -> promoted elite retains exact 6 trials!
    last_promo = None
    for i in range(6):
        rev = store.immutable_snapshot()["revision"]
        last_promo = evaluate_and_commit_portfolio_episode(
            store, expected_revision=rev, memory_scope_id="scope:r1", family_id="fam:r1",
            reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="challenger",
            weight_vector={"w": 9.0}, scenario_id=f"s{i}", episode_id=f"win_{i}",
            episode_fitness_result={**fit_ok, "episode_fitness": 0.95},
            training_enabled=True, commit_authorized=True, max_history_per_signature=2, min_paired_trials=6,
        )
    assert last_promo is not None and last_promo["promoted_target_slot"] == "elite_1"
    sel_live = select_portfolio_for_episode(
        store.immutable_snapshot(), memory_scope_id="scope:r1", family_id="fam:r1",
        reward_contract_version=REWARD_CONTRACT_VERSION, baseline_weights={"w": 0.0},
        training_enabled=False, min_paired_trials=6,
    )
    assert sel_live["slot_id"] == "elite_1"
    assert sel_live["elites"][0]["trials"] == 6

    # R1-7: Zero-delta REJECTED maps to negative raw_env_reward=-1.0 / memory_reward=0.0
    s_before = _real_scene(frame_id="rb1", now_ms=1000, facts={"x": 1})
    s_after = _real_scene(frame_id="rb2", now_ms=1400, facts={"x": 1})
    rec_rej = _canonical_receipt(run_id="run:rej0", outcome="REJECTED")
    rew_rej = evaluate_verifiable_environment_reward(
        s_before, s_after, rec_rej,
        reward_terms=[{"scene_path": "facts.x", "direction": "increase", "scale": 1.0, "weight": 1.0}],
        strict_causal_learning=True,
    )
    assert rew_rej["verifiable"] is True
    assert rew_rej["raw_env_reward"] == -1.0
    assert rew_rej["memory_reward"] == 0.0


def test_stage1_red_team_r2_decision_and_revalidation_parity_hardening():
    """Red-team R2: channel_state revalidation parity, scale=0 rejection, abstain_below:None cannot bypass stack floor, dedupe namespace, min_utility BlueprintV2 declaration."""
    from automation_studio.declarative_candidate_evaluator import (
        evaluate_declarative_candidate_rules,
    )
    from automation_studio.decision_profile_stack import (
        DecisionProfileStack,
        build_decision_profile_stack_revalidation_context,
    )
    from automation_studio.output_dispatch_final_admission import (
        _evaluate_revalidation_context,
        evaluate_output_dispatch_final_admission,
    )
    from automation_studio.blueprint_v2.validator import validate_blueprint_v2

    # R2-3: min_utility declared on orchestrator.intent_arbiter passes BlueprintV2 validator; malformed rejected fail-closed
    proj_min_u = BlueprintV2Project(
        name="arbiter_min_u_valid",
        entry_node="arb",
        nodes=[BlueprintV2Node("arb", "orchestrator.intent_arbiter", params={"min_utility": 1.0})],
    )
    val = validate_blueprint_v2(proj_min_u, default_registry())
    assert val.ok is True, val.errors
    bad_arb = arbitrate_intent_candidates([], now_ms=1000, scene_fresh=True, min_utility=float("nan"))
    assert bad_arb.ok is False

    # R2-3 incumbent eviction: persistent active_intent below min_utility is cleared rather than kept_active
    low_active = {
        "intent_id": "intent:old", "candidate_id": "old", "intent_kind": "old.act",
        "priority": 10, "utility": -5, "retention_policy": "persistent_until_terminal",
        "arbitration_revision": "rev1",
    }
    evict_arb = arbitrate_intent_candidates([], now_ms=1000, scene_fresh=True, current_active_intent=low_active, min_utility=1.0)
    assert evict_arb.outcome == "no_candidate"
    assert evict_arb.invalidated_intent_id == "intent:old"

    # R2-7: DecisionProfileStack.to_dict preserves explicit require_real_observation=False on all_matching_star
    st = DecisionProfileStack.from_dict({
        "schema_version": "decision_profile_stack_v0_1",
        "stack_id": "s:explicit_false",
        "selection_mode": SELECTION_MODE_ALL_MATCHING_STAR,
        "require_real_observation": False,
        "profile_bindings": [{"binding_id": "b1", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp1"}],
    })
    assert DecisionProfileStack.from_dict(st.to_dict()).require_real_observation is False

    # R2-8: scale=0 must NOT silently coerce to 1.0; fails closed
    scene = _real_scene(scene_id="skirmish", facts={"v": 10})
    zero_scale_res = evaluate_declarative_candidate_rules(
        scene,
        [{
            "rule_id": "bad_scale",
            "candidate": {
                "intent_kind": "x", "priority": 10, "utility": 10,
                "utility_scoring": {"terms": [{"path": "facts.v", "weight": 5.0, "scale": 0}]},
            },
        }],
        now_ms=1000,
    )
    assert zero_scale_res.candidates == []
    assert "utility_scoring_scale_invalid" in zero_scale_res.decisions[0].reason

    # R2-6: explicit abstain_below=None cannot weaken stack default_abstain_below
    bypass_res = evaluate_declarative_candidate_rules(
        scene,
        [{
            "rule_id": "try_bypass",
            "candidate": {
                "intent_kind": "x", "priority": 10, "utility": -5,
                "utility_scoring": {"abstain_below": None, "terms": []},
            },
        }],
        now_ms=1000,
        default_abstain_below=1.0,
    )
    assert bypass_res.candidates == []
    assert bypass_res.decisions[0].reason == "utility_abstained_below_threshold"

    # R2-1 + R2-5: channel_state snapshot prevents cooldown-exhausted high-prio binding from phantom-preempting at revalidation,
    # AND two cerebellums sharing rule_id='main' get distinct dedupe_keys (wait, not deduped_by)
    bp_hi = BlueprintV2Resource(
        id="bp_hi", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="Hi",
        value={"schema_version": "behavior_profile_v0_1", "profile_id": "p:hi", "scope": {"scene_id": "skirmish"},
               "candidate_rules": [{"rule_id": "main", "candidate": {"intent_kind": "act.hi", "priority": 90, "utility": 50}}]},
    )
    bp_lo = BlueprintV2Resource(
        id="bp_lo", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="Lo",
        value={"schema_version": "behavior_profile_v0_1", "profile_id": "p:lo", "scope": {"scene_id": "skirmish"},
               "candidate_rules": [{"rule_id": "main", "candidate": {"intent_kind": "act.lo", "priority": 20, "utility": 40}}]},
    )
    stack_res = BlueprintV2Resource(
        id="st_cd", resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE, name="StCd",
        value={
            "schema_version": "decision_profile_stack_v0_1", "stack_id": "stack:cd",
            "scope": {"scene_id": "skirmish"}, "selection_mode": SELECTION_MODE_ALL_MATCHING_STAR,
            "profile_bindings": [
                {"binding_id": "hi", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_hi"},
                {"binding_id": "lo", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_lo"},
            ],
        },
    )
    proj_cd = BlueprintV2Project(
        name="cd_proj", entry_node="hub",
        nodes=[
            BlueprintV2Node("ns", "resource.decision_profile_stack", params={"resource_id": "st_cd"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack"),
        ],
        resources=[bp_hi, bp_lo, stack_res],
        edges=[BlueprintV2Edge("e1", "resource", "ns", "decision_profile_stack", "hub", "decision_profile_stack")],
        settings={"real_input": False},
    )
    compiled = compile_blueprint_v2_to_runtime_plan(proj_cd, default_registry()).node_map()["hub"].params["decision_profile_stack_payload"]
    # Both active without cooldown -> distinct dedupe_keys -> lo gets wait (not deduped_by!)
    both = evaluate_contextual_decision_profile_stack(scene, compiled, now_ms=1000)["candidates"]
    assert len(both) == 2 and len({c["dedupe_key"] for c in both}) == 2
    arb_both = arbitrate_intent_candidates(both, now_ms=1000, scene_fresh=True, current_scene_state=scene)
    lo_dec = next(d for d in arb_both.candidate_decisions if d.intent_kind == "act.lo")
    assert lo_dec.arbitration_outcome == "wait"

    # Inject cooldown_ms on hi binding and verify revalidation context preserves pre-selection channel_state
    compiled["compiled_profile_bindings"][0]["binding_options"] = {"cooldown_ms": 5000}
    reval_ctx = build_decision_profile_stack_revalidation_context(
        compiled, stack_id="stack:cd", channel_state={"hi": {"last_selected_ms": 900, "selection_count": 1}},
    )
    ok_r, _fr, _out, _det, cands_r, _dg, _kd = _evaluate_revalidation_context(scene, reval_ctx, now_ms=1200)
    assert ok_r is True
    assert [c["intent_kind"] for c in cands_r] == ["act.lo"]


def test_stage1_red_team_r3_causal_verification_and_anti_forgery_hardening():
    """Red-team R3: empty step_receipts rejected, mixed visual+stale structured timestamp rejected, ballot-stuffing caught, unclean summary escalates to safety fault."""
    from types import SimpleNamespace
    from automation_studio.action_effect_verification import (
        evaluate_orchestrator_episode_verdict,
        summarize_orchestrator_episodes,
    )

    before = _real_scene(frame_id="f1", now_ms=10000, facts={"x": 1, "score": 10})
    after = _real_scene(frame_id="f2", now_ms=10400, facts={"x": 2, "score": 200})

    # R3-2: empty step_receipts=[] MUST fail closed (STEP_RECEIPTS_REQUIRED)
    fit_empty = evaluate_episode_portfolio_fitness(
        before, after, [],
        fitness_terms=[{"scene_path": "facts.score", "direction": "increase", "scale": 100.0, "weight": 1.0}],
    )
    assert fit_empty["eligible"] is False
    assert fit_empty["reason"] == "STEP_RECEIPTS_REQUIRED"

    # R3-3: mixed fresh visual frame (t=10.4) + stale pre-action structured source (t=9.5) fails causal check!
    mixed_after = {
        **after,
        "perception": {
            "frame_manifest": {"frame_id": "f2", "captured_at_monotonic": 10.40, "provider_id": "wgc", "coordinate_space": "window_client"},
            "observation_manifest": {
                "materialization_id": "mat:1",
                "sources": {"telemetry": {"provider_id": "openra", "observed_at_monotonic": 9.50, "fresh": True}},
            },
        },
    }
    mixed_before = {
        **before,
        "perception": {
            "frame_manifest": {"frame_id": "f1", "captured_at_monotonic": 10.00, "provider_id": "wgc", "coordinate_space": "window_client"},
            "observation_manifest": {
                "materialization_id": "mat:1",
                "sources": {"telemetry": {"provider_id": "openra", "observed_at_monotonic": 10.00, "fresh": True}},
            },
        },
    }
    ev_mixed = evaluate_orchestrator_episode_verdict(
        run_id="run:mix", action_id="a1",
        postcondition={"kind": "scene_path_increased", "scene_path": "facts.x"},
        before_observation=mixed_before, after_observation=mixed_after,
        action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
        issued_action_count=1, input_clean=True,
    )
    assert ev_mixed["verdict"] == "UNKNOWN"
    assert ev_mixed["reason"] == "CAUSAL_POST_OBSERVATION_NOT_AFTER_ACTION"

    # R3-1: ballot-stuffing (1 summary receipt with 50 VERIFIED episodes + 3 UNKNOWN receipts -> receipt_coverage=0.25 < 0.75)
    eps = []
    for i in range(50):
        ev = evaluate_orchestrator_episode_verdict(
            run_id="run:big", action_id=f"a{i}",
            postcondition={"kind": "scene_path_increased", "scene_path": "facts.x"},
            before_observation=before, after_observation=after,
            action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
            issued_action_count=1, input_clean=True,
        )
        eps.append({"episode_id": f"e{i}", "episode_kind": "intent_cycle", "verdict": ev["verdict"], "input_clean": True, "aborted_inflight": False, "causal_verification": ev["causal_verification"]})
    big_rec = _canonical_receipt(run_id="run:big", with_proof=False)
    big_rec["episode_verification_summary"] = summarize_orchestrator_episodes(
        SimpleNamespace(run_id="run:big", orchestrator_episode_results=eps), run_id="run:big",
    )
    unk_recs = [_canonical_receipt(run_id=f"run:u{k}", with_proof=False) for k in range(3)]
    fit_stuff = evaluate_episode_portfolio_fitness(
        before, after, [big_rec, *unk_recs],
        fitness_terms=[{"scene_path": "facts.score", "direction": "increase", "scale": 100.0, "weight": 1.0}],
        min_evidence_coverage=0.75,
    )
    assert fit_stuff["eligible"] is False
    assert fit_stuff["reason"] == "INSUFFICIENT_EVIDENCE_COVERAGE"
    assert fit_stuff["evidence_coverage_ratio"] == 0.25

    # R3-5: unclean_input_count > 0 inside summary escalates to invalidated_by_safety=True
    unclean_rec = _canonical_receipt(run_id="run:unc", with_proof=False)
    ev_unc = evaluate_orchestrator_episode_verdict(
        run_id="run:unc", action_id="a0",
        postcondition={"kind": "scene_path_increased", "scene_path": "facts.x"},
        before_observation=before, after_observation=after,
        action_started_monotonic=10.10, action_completed_monotonic=10.20, now_monotonic=10.45,
        issued_action_count=1, input_clean=False,
    )
    unclean_rec["episode_verification_summary"] = summarize_orchestrator_episodes(
        SimpleNamespace(
            run_id="run:unc",
            orchestrator_episode_results=[{"episode_id": "e0", "episode_kind": "intent_cycle", "verdict": ev_unc["verdict"], "input_clean": False, "aborted_inflight": False, "causal_verification": ev_unc["causal_verification"]}],
        ),
        run_id="run:unc",
    )
    fit_unc = evaluate_episode_portfolio_fitness(
        before, after, [unclean_rec],
        fitness_terms=[{"scene_path": "facts.score", "direction": "increase", "scale": 100.0, "weight": 1.0}],
    )
    assert fit_unc["eligible"] is False
    assert fit_unc["invalidated_by_safety"] is True
    assert fit_unc["reason"] == "EPISODE_SUMMARY_SAFETY_OR_ABORT_FAULT"
