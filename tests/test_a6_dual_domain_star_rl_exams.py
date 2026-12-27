"""A6 Dual-Domain Migration & Free-Range RL Verification Suite.

Proves the exact same A1-A5 Koyori product stack (`DecisionProfileStack` all_matching_star,
`IntentArbiter`, canonical `RuntimePlanRunner`, two-tier verifiable rewards, whole-portfolio
Top-K archive, and the single `training_enabled` switch) works unchanged across two
completely different domains by swapping ONLY declarative Blueprint profiles & legal observers:

  1. OpenRA Red Alert (8-cerebellum Star Blueprint v2 + v1.4 Fog-of-War telemetry)
  2. Independent Action-Game Boss Mechanics (4-cerebellum zero-prior RL exam)
"""
from __future__ import annotations

import json
import time
from copy import deepcopy
from dataclasses import replace as dc_replace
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
from automation_studio.behavior_profile import BEHAVIOR_PROFILE_RESOURCE_TYPE
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import save_blueprint_v2
from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.decision_profile_stack import (
    DECISION_PROFILE_STACK_RESOURCE_TYPE,
    SELECTION_MODE_ALL_MATCHING_STAR,
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.services.input_service import InputBackend, InputResult, InputService
from automation_studio.strategy_decision_projection import (
    evaluate_and_commit_portfolio_episode,
    select_portfolio_for_episode,
)
from automation_studio.strategy_memory import VerifiedStrategyMemoryStore
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.test_v2a_rts_structured_multi_unit_foundation import _lease, _validator_for


class _StubWindowService:
    def __init__(self, lease: Any) -> None:
        self.win = lease.to_window_info()

    def resolve_window_binding(self, _binding: Any) -> Any:
        return self.win

    def get_window(self, hwnd: Any) -> Any:
        return self.win if int(hwnd or 0) == int(self.win.hwnd) else None

    def foreground_window(self) -> Any:
        return self.win

    def list_windows(self, **_kwargs: Any) -> list[Any]:
        return [self.win]


def _make_openra_lease():
    return dc_replace(
        _lease(),
        profile_id="openra_window_binding",
        resolved_hwnd=123456,
        current_title="OpenRA - Red Alert",
        process_executable="RedAlert.exe",
        client_rect={"left": 0, "top": 0, "right": 2560, "bottom": 1440},
        window_rect={"left": 0, "top": 0, "right": 2560, "bottom": 1440},
    )


def _make_recording_input_service(events: list[dict[str, Any]]) -> InputService:
    class _StubBackend(InputBackend):
        backend_id = "bound_foreground_sendinput_scancode_pyautogui"
        name = backend_id

        def descriptor(self) -> dict[str, Any]:
            return {
                "backend_id": self.backend_id, "real_input": True,
                "requires_foreground": False, "foreground_policy": "none",
                "supports_actions": ["mouse_drag", "mouse_click", "key_press"],
                "actuation_target_scope": "exact_window",
            }

        def execute(self, req: Any) -> InputResult:
            events.append({
                "action_type": req.action,
                "key": req.key,
                "x": req.x,
                "y": req.y,
                "button": req.button,
            })
            return InputResult(
                ok=True, action=req.action, backend=req.backend, dry_run=False,
                key=req.key, button=req.button, hwnd=req.hwnd, window_title=req.window_title,
                coordinate_space=req.coordinate_space, target_mode=req.target_mode,
                requires_foreground=True, foreground_activated=True,
                real_input_enabled=True, safety_confirmed=True,
                metadata={**dict(req.metadata or {}), f"{req.action}_release": {"down_accepted": True, "up_confirmed": True}},
            )

    svc = InputService()
    svc.register_backend(_StubBackend())
    return svc


def _write_openra_v14_state(
    path: Path,
    *,
    seq: int = 1,
    cash: int = 2000,
    power_excess: int = 80,
    low_power: bool = False,
    under_attack: bool = False,
    mcv_count: int = 0,
    fact_count: int = 1,
    power_count: int = 1,
    barracks_count: int = 1,
    refinery_count: int = 1,
    war_factory_count: int = 1,
    radar_count: int = 0,
    defense_count: int = 0,
    harvester_count: int = 1,
    harvester_deficit: int = 1,
    combat_count: int = 4,
    unexplored_ratio: float = 0.5,
    building_ready: bool = False,
    building_ready_slot: int = 0,
    building_busy: bool = False,
    defense_ready: bool = False,
    defense_ready_slot: int = 0,
    defense_busy: bool = False,
    infantry_busy: bool = False,
    vehicle_busy: bool = False,
    slot_powr: int = 1,
    slot_apwr: int = 4,
    slot_barracks: int = 2,
    slot_proc: int = 3,
    slot_weap: int = 5,
    slot_dome: int = 6,
    slot_defense: int = 2,
    slot_infantry: int = 1,
    slot_rocket: int = 2,
    slot_harv: int = 3,
    slot_tank: int = 2,
    friendly: list[dict[str, Any]] | None = None,
    mcv: list[dict[str, Any]] | None = None,
    enemy: list[dict[str, Any]] | None = None,
    match_over: bool = False,
    local_won: bool = False,
    local_lost: bool = False,
) -> None:
    enemy_list = list(enemy or [])
    payload = {
        "schema": "structured_state_snapshot_v1",
        "provider_id": "openra.ra.telemetry",
        "provider_version": "1.4",
        "generation": 1,
        "sequence": seq,
        "produced_at_unix_ms": int(time.time() * 1000),
        "valid_for_ms": 5000,
        "coordinate_space": "window_client",
        "window_hwnd": 123456,
        "capture_region": [0, 0, 2560, 1440],
        "content_size": [2560, 1440],
        "units": {
            "friendly": list(friendly or []),
            "mcv": list(mcv or []),
            "buildings": [{"id": "fact#1", "x": 1280, "y": 720, "w": 64, "h": 64, "confidence": 1.0, "unit_type": "fact", "hp_ratio": 1.0, "threat": 0.0, "selected": False, "building": True}],
            "build_spot": [{"id": "build_spot#0", "x": 1445, "y": 720, "w": 48, "h": 48, "confidence": 1.0, "unit_type": "build_spot", "hp_ratio": 1.0, "threat": 0.0, "selected": False, "building": False}],
            "scout_target": [{"id": "scout_target#0", "x": 1950, "y": 420, "w": 48, "h": 48, "confidence": 1.0, "unit_type": "scout_target", "hp_ratio": 1.0, "threat": 0.0, "selected": False, "building": False}],
            "enemy": enemy_list,
        },
        "economy": {"cash": cash, "power_output": 200, "power_drain": 200 - power_excess, "power_excess": power_excess},
        "alerts": {"under_attack": under_attack, "low_power": low_power},
        "base": {
            "mcv_count": mcv_count, "fact_count": fact_count, "power_count": power_count,
            "barracks_count": barracks_count, "refinery_count": refinery_count,
            "war_factory_count": war_factory_count, "radar_count": radar_count,
            "defense_count": defense_count, "harvester_count": harvester_count,
            "harvester_deficit": harvester_deficit, "combat_count": combat_count,
            "base_health_ratio": 1.0, "asset_score": 2500,
        },
        "recon": {
            "unexplored_ratio": unexplored_ratio,
            "enemy_visible_count": len(enemy_list),
            "enemy_sighting_known": len(enemy_list) > 0 or unexplored_ratio < 0.35,
            "threat_dir_x": 300 if enemy_list else 0,
            "threat_dir_y": -100 if enemy_list else 0,
        },
        "match": {"match_over": match_over, "local_won": local_won, "local_lost": local_lost, "world_tick": seq * 10},
        "production": {
            "building_ready": building_ready, "building_busy": building_busy, "building_ready_slot": building_ready_slot,
            "defense_ready": defense_ready, "defense_busy": defense_busy, "defense_ready_slot": defense_ready_slot,
            "infantry_busy": infantry_busy, "vehicle_busy": vehicle_busy,
            "slot_powr": slot_powr, "slot_apwr": slot_apwr, "slot_barracks": slot_barracks,
            "slot_proc": slot_proc, "slot_weap": slot_weap, "slot_dome": slot_dome,
            "slot_defense": slot_defense, "slot_infantry": slot_infantry, "slot_rocket": slot_rocket,
            "slot_harv": slot_harv, "slot_tank": slot_tank,
        },
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def _run_one_star_cycle(
    app_svc: CanonicalApplicationRunService,
    bp_path: Path,
    lease: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]], float]:
    """Run one cycle of the REAL OpenRA Star Blueprint through CanonicalApplicationRunService."""
    events: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    out = app_svc.run(
        CanonicalApplicationRunRequest(
            project_path=bp_path,
            execution_mode=APPLICATION_MODE_LIVE_AUTO,
            operator_confirmed_real_input=True,
            training_enabled=False,
        ),
        services=RuntimeServiceBundle(
            input_service=_make_recording_input_service(events),
            input_window_service=_StubWindowService(lease),
        ),
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert out.receipt.ok is True, (out.receipt.error, out.receipt.failure_provenance)
    assert out.receipt.terminal_cleanup_receipt.get("terminal_input_release_confirmed") is True
    arb = out.result.data_outputs.get("arbiter", {}) if out.result else {}
    return arb, events, elapsed_ms


def test_a6_openra_star_blueprint_canonical_simulation_8_pressures(tmp_path: Path):
    """A6 OpenRA: Real 8-cerebellum Star Blueprint adapts across 7 live pressures through CanonicalApplicationRunService."""
    bridge_mod = pytest.importorskip("tools.openra_bridge.make_openra_blueprint")
    build_star_battle_project = bridge_mod.build_star_battle_project
    state_file = tmp_path / "koyori_state.json"
    bp_path = tmp_path / "openra_ra_star_1cycle.blueprint_v2.json"
    proj = build_star_battle_project(state_path=str(state_file), max_elapsed_ms=60000)
    for node in proj.nodes:
        if node.id == "gate":
            node.params["max_cycles"] = 1
        elif node.spec == "core.wait":
            node.params["seconds"] = 0.0
    for res in proj.resources:
        if res.id == "openra_input_policy":
            res.value["allowed_coordinate_spaces"] = ["window_client"]
    save_blueprint_v2(proj, bp_path)

    lease = _make_openra_lease()
    app_svc = CanonicalApplicationRunService(
        window_target_lease_provider=lambda _role: lease,
        window_target_lease_validator=_validator_for(lease),
    )

    ally_unit = [{"id": "3tnk#10", "x": 1100, "y": 700, "w": 36, "h": 36, "confidence": 1.0, "unit_type": "3tnk", "hp_ratio": 1.0, "threat": 4.0, "selected": False, "building": False}]
    mcv_unit = [{"id": "mcv#1", "x": 1280, "y": 720, "w": 44, "h": 44, "confidence": 1.0, "unit_type": "mcv", "hp_ratio": 1.0, "threat": 1.0, "selected": False, "building": False}]
    enemy_sq = [
        {"id": "3tnk#91", "x": 1600, "y": 650, "w": 36, "h": 36, "confidence": 1.0, "unit_type": "3tnk", "hp_ratio": 1.0, "threat": 4.0, "selected": False, "building": False},
        {"id": "3tnk#92", "x": 1650, "y": 680, "w": 36, "h": 36, "confidence": 1.0, "unit_type": "3tnk", "hp_ratio": 1.0, "threat": 4.0, "selected": False, "building": False},
        {"id": "3tnk#93", "x": 1700, "y": 700, "w": 36, "h": 36, "confidence": 1.0, "unit_type": "3tnk", "hp_ratio": 1.0, "threat": 4.0, "selected": False, "building": False},
    ]

    # 1. Match start -> deploy MCV
    _write_openra_v14_state(state_file, seq=1, fact_count=0, mcv_count=1, power_count=0, barracks_count=0, refinery_count=0, war_factory_count=0, mcv=mcv_unit)
    arb1, ev1, _ = _run_one_star_cycle(app_svc, bp_path, lease)
    assert arb1["active_intent"]["intent_kind"] == "rts.deploy_mcv"
    assert any(e.get("key") == "f" for e in ev1)

    # 2. Ready building -> place immediately (E + F2 + click build_spot)
    _write_openra_v14_state(state_file, seq=2, building_ready=True, building_ready_slot=2)
    arb2, ev2, _ = _run_one_star_cycle(app_svc, bp_path, lease)
    assert arb2["active_intent"]["intent_kind"] == "rts.place_building"
    keys2 = [e["key"] for e in ev2 if e["action_type"] == "key_press"]
    assert keys2 == ["e", "f2"]
    assert any(e["action_type"] == "mouse_click" for e in ev2)

    # 3. Lookahead power margin drop (power_excess=10 < 60, APWR unlocked at slot 4) -> build APWR BEFORE brownout!
    _write_openra_v14_state(state_file, seq=3, power_excess=10, low_power=False, cash=1600, slot_apwr=4, building_busy=False, vehicle_busy=True, infantry_busy=True, combat_count=0)
    arb3, ev3, _ = _run_one_star_cycle(app_svc, bp_path, lease)
    assert arb3["active_intent"]["intent_kind"] == "rts.build_apwr"
    assert [e["key"] for e in ev3 if e["action_type"] == "key_press"] == ["e", "f4"]

    # 4. War Factory ready + Harvester deficit=1 + calm + building_busy=True + dynamic slot_harv=3 (NOT F1!)
    #    -> Eco beats Tank on same `production_veh` channel AND presses dynamic Y + F3!
    _write_openra_v14_state(
        state_file, seq=4, cash=2000, power_excess=100, building_busy=True, defense_busy=True,
        infantry_busy=True, vehicle_busy=False, war_factory_count=1, harvester_count=1, harvester_deficit=1,
        slot_harv=3, slot_tank=2, unexplored_ratio=0.15, under_attack=False, enemy=[],
    )
    arb4, ev4, _ = _run_one_star_cycle(app_svc, bp_path, lease)
    assert arb4["active_intent"]["intent_kind"] == "rts.build_harvester"
    assert [e["key"] for e in ev4 if e["action_type"] == "key_press"] == ["y", "f3"]
    # Confirm tank received Wait(channel_conflict:production_veh:...) instead of failure!
    tank_dec = next(d for d in arb4["arbitration_result"]["candidate_decisions"] if d["intent_kind"] == "rts.build_tank")
    assert tank_dec["arbitration_outcome"] == "wait"
    assert tank_dec["wait_reason"].startswith("channel_conflict:production_veh:")

    # 5. Same War Factory + same harvester_deficit=1, NOW enemy pressure rises (3 visible enemies!)
    #    -> Tank dynamically overtakes Harvester on `production_veh` channel and presses Y + F2!
    _write_openra_v14_state(
        state_file, seq=5, cash=2000, power_excess=100, building_busy=True, defense_busy=True,
        infantry_busy=True, vehicle_busy=False, war_factory_count=1, harvester_count=1, harvester_deficit=1,
        slot_harv=3, slot_tank=2, under_attack=False, friendly=[], enemy=enemy_sq,
    )
    arb5, ev5, _ = _run_one_star_cycle(app_svc, bp_path, lease)
    assert arb5["active_intent"]["intent_kind"] == "rts.build_tank"
    assert [e["key"] for e in ev5 if e["action_type"] == "key_press"] == ["y", "f2"]
    harv_dec = next(d for d in arb5["arbitration_result"]["candidate_decisions"] if d["intent_kind"] == "rts.build_harvester")
    assert harv_dec["arbitration_outcome"] == "wait"
    assert harv_dec["wait_reason"].startswith("channel_conflict:production_veh:")

    # 6. Under attack with combat squad present -> Defense preempts all macro via hard priority!
    _write_openra_v14_state(
        state_file, seq=6, cash=3000, power_excess=100, under_attack=True,
        friendly=ally_unit, enemy=enemy_sq,
    )
    arb6, ev6, _ = _run_one_star_cycle(app_svc, bp_path, lease)
    assert arb6["active_intent"]["intent_kind"] == "rts.engage_enemy"
    assert any(e["action_type"] == "mouse_drag" for e in ev6)
    assert any(e["action_type"] == "mouse_click" and e.get("button") == "right" for e in ev6)

    # 7. High unexplored fog (0.85) + queues busy + ally available -> Scout sends A + attack-move to scout_target!
    _write_openra_v14_state(
        state_file, seq=7, cash=400, power_excess=100, building_busy=True, defense_busy=True,
        infantry_busy=True, vehicle_busy=True, under_attack=False, unexplored_ratio=0.85,
        friendly=ally_unit, enemy=[],
    )
    arb7, ev7, cycle_ms = _run_one_star_cycle(app_svc, bp_path, lease)
    assert arb7["active_intent"]["intent_kind"] == "rts.scout_fog"
    assert any(e["action_type"] == "mouse_drag" for e in ev7)
    assert any(e.get("key") == "a" for e in ev7)
    assert any(e["action_type"] == "mouse_click" for e in ev7)
    assert cycle_ms < 2000.0


def _causal_clean_receipt(run_id: str, action_id: str, outcome: str = "CONFIRMED") -> dict[str, Any]:
    s0 = {
        "schema_version": "scene_state_v0_1", "frame_id": "f0", "coordinate_space": "window_client",
        "fresh": True, "observed_at_ms": 10000, "max_age_ms": 5000, "expires_at_ms": 15000,
        "perception": {"frame_manifest": {"materialization_id": "m1", "source_generation": 1, "backend_generation": 1, "device_generation": 1, "window_generation": 1, "frame_id": "f0", "coordinate_space": "window_client", "captured_at_monotonic": 10.0}},
    }
    s1 = deepcopy(s0)
    s1["frame_id"] = "f1"
    s1["observed_at_ms"] = 10200
    s1["perception"]["frame_manifest"]["frame_id"] = "f1"
    s1["perception"]["frame_manifest"]["captured_at_monotonic"] = 10.2
    boundary = causal_scene_boundary(s0, s1, run_id=run_id, action_id=action_id, action_started_monotonic=10.05, now_monotonic=10.25)
    proof = causal_effect_verdict(boundary, before_satisfied=False, after_satisfied=(outcome == "CONFIRMED"), values_observed=True)
    return {
        "run_id": run_id, "runner_run_id": run_id, "phase": "finished",
        "run_state": "completed" if outcome == "CONFIRMED" else "failed",
        "ok": outcome == "CONFIRMED", "error": "" if outcome == "CONFIRMED" else "neg",
        "runner_started": True, "identity_match": True, "standard_compiler": True,
        "unique_runner": True, "second_runner": False,
        "terminal_control": {"terminal": True, "cancel_requested": False, "stop_requested": False},
        "terminal_cleanup_receipt": {"schema": "canonical_terminal_cleanup_receipt_v0_1", "run_id": run_id, "cleanup_complete": True, "terminal_input_release_confirmed": True},
        "semantic_verification": {"state": "VERIFIED" if outcome == "CONFIRMED" else "REJECTED", "causal_verification": proof},
    }


def _boss_domain_stack_payload():
    """4-cerebellum action-game Boss mechanics stack starting with ZERO feature priors."""
    profiles = [
        BlueprintV2Resource(
            id="bp_boss_dodge", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="Dodge",
            value={
                "schema_version": "behavior_profile_v0_1", "profile_id": "boss:dodge", "scope": {"scene_id": "boss"},
                "candidate_rules": [{
                    "rule_id": "dodge", "conditions": [{"path": "facts.in_combat", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "boss.dodge", "dedupe_key": "boss.dodge", "priority": 10, "utility": 15,
                        "utility_scoring": {"portfolio_feature_namespace": "dodge", "terms": [
                            {"term_id": "red_circle", "path": "facts.red_circle", "weight": 0.0, "weight_min": -100.0, "weight_max": 100.0},
                        ]},
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="bp_boss_orb", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="InteractOrb",
            value={
                "schema_version": "behavior_profile_v0_1", "profile_id": "boss:orb", "scope": {"scene_id": "boss"},
                "candidate_rules": [{
                    "rule_id": "interact_orb", "conditions": [{"path": "facts.in_combat", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "boss.interact_orb", "dedupe_key": "boss.interact_orb", "priority": 10, "utility": 15,
                        "utility_scoring": {"portfolio_feature_namespace": "orb", "terms": [
                            {"term_id": "orb_visible", "path": "facts.orb_visible", "weight": 0.0, "weight_min": -100.0, "weight_max": 100.0},
                        ]},
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="bp_boss_burst", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="Burst",
            value={
                "schema_version": "behavior_profile_v0_1", "profile_id": "boss:burst", "scope": {"scene_id": "boss"},
                "candidate_rules": [{
                    "rule_id": "burst", "conditions": [{"path": "facts.in_combat", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "boss.burst", "dedupe_key": "boss.burst", "priority": 10, "utility": 15,
                        "utility_scoring": {"portfolio_feature_namespace": "burst", "terms": [
                            {"term_id": "groggy", "path": "facts.boss_groggy", "weight": 0.0, "weight_min": -100.0, "weight_max": 100.0},
                        ]},
                    },
                }],
            },
        ),
        BlueprintV2Resource(
            id="bp_boss_dps", resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE, name="BasicDPS",
            value={
                "schema_version": "behavior_profile_v0_1", "profile_id": "boss:dps", "scope": {"scene_id": "boss"},
                "candidate_rules": [{
                    "rule_id": "basic_dps", "conditions": [{"path": "facts.in_combat", "operator": "truthy"}],
                    "candidate": {
                        "intent_kind": "boss.basic_dps", "dedupe_key": "boss.basic_dps", "priority": 10, "utility": 25,
                        "utility_scoring": {"portfolio_feature_namespace": "dps", "terms": [
                            {"term_id": "red_circle", "path": "facts.red_circle", "weight": 0.0, "weight_min": -100.0, "weight_max": 100.0},
                        ]},
                    },
                }],
            },
        ),
    ]
    stack = BlueprintV2Resource(
        id="res_boss_stack", resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE, name="BossStarHub",
        value={
            "schema_version": "decision_profile_stack_v0_1", "stack_id": "stack:boss_star_hub",
            "scope": {"scene_id": "boss"}, "selection_mode": SELECTION_MODE_ALL_MATCHING_STAR,
            "require_real_observation": True,
            "profile_bindings": [
                {"binding_id": "dodge", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_boss_dodge", "binding_options": {"channel": "body"}},
                {"binding_id": "orb", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_boss_orb", "binding_options": {"channel": "body"}},
                {"binding_id": "burst", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_boss_burst", "binding_options": {"channel": "body"}},
                {"binding_id": "dps", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_boss_dps", "binding_options": {"channel": "body"}},
            ],
        },
    )
    proj = BlueprintV2Project(
        name="a6_boss_exam", entry_node="hub",
        nodes=[
            BlueprintV2Node("n_stack", "resource.decision_profile_stack", params={"resource_id": "res_boss_stack"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack"),
        ],
        resources=[*profiles, stack],
        edges=[BlueprintV2Edge("e1", "resource", "n_stack", "decision_profile_stack", "hub", "decision_profile_stack")],
        settings={"real_input": False},
    )
    return compile_blueprint_v2_to_runtime_plan(proj, default_registry()).node_map()["hub"].params["decision_profile_stack_payload"]


def _simulate_boss_episode(
    stack_payload: dict[str, Any],
    weights: dict[str, float],
    phases: list[dict[str, bool]],
    *,
    run_prefix: str,
) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    """Run one deterministic Boss encounter episode (zero hardcoded boss-action rules in policy)."""
    player_hp = 100.0
    boss_hp = 100.0
    groggy = False
    actions: list[str] = []
    receipts: list[dict[str, Any]] = []

    def _mk_scene(idx: int, phase: dict[str, bool]) -> dict[str, Any]:
        return {
            "schema_version": "scene_state_v0_1", "scene_id": "boss", "scene_context": {"scene_id": "boss"},
            "frame_id": f"{run_prefix}:f{idx}", "coordinate_space": "window_client",
            "fresh": True, "observed_at_ms": 1000 + idx * 100, "max_age_ms": 5000, "expires_at_ms": 6000 + idx * 100,
            "facts": {
                "in_combat": True,
                "red_circle": bool(phase.get("red_circle", False)),
                "orb_visible": bool(phase.get("orb_visible", False)),
                "boss_groggy": bool(groggy),
                "player_hp": player_hp,
                "boss_hp": boss_hp,
            },
            "entities": [],
            "perception": {"frame_manifest": {"materialization_id": run_prefix, "source_generation": 1, "backend_generation": 1, "device_generation": 1, "window_generation": 1, "frame_id": f"{run_prefix}:f{idx}", "coordinate_space": "window_client"}},
        }

    start_scene = _mk_scene(0, phases[0])
    for step_idx, phase in enumerate(phases, 1):
        scene = _mk_scene(step_idx, phase)
        ev = evaluate_contextual_decision_profile_stack(
            scene, stack_payload, now_ms=1000 + step_idx * 100, portfolio_weight_overrides=weights,
        )
        arb = arbitrate_intent_candidates(ev["candidates"], now_ms=1000 + step_idx * 100, scene_fresh=True, current_scene_state=scene)
        chosen = arb.active_intent.intent_kind
        actions.append(chosen)

        # Environment physics (unknown to the zero-prior policy!)
        if phase.get("red_circle"):
            if chosen == "boss.dodge":
                pass  # clean dodge
            else:
                player_hp = max(0.0, player_hp - 45.0)
                if chosen == "boss.basic_dps":
                    boss_hp = max(0.0, boss_hp - 5.0)
        elif phase.get("orb_visible"):
            if chosen == "boss.interact_orb":
                groggy = True
            elif chosen == "boss.basic_dps":
                boss_hp = max(0.0, boss_hp - 6.0)
        elif groggy:
            if chosen == "boss.burst":
                boss_hp = max(0.0, boss_hp - 55.0)
                groggy = False
            elif chosen == "boss.basic_dps":
                boss_hp = max(0.0, boss_hp - 15.0)
                groggy = False
        else:
            if chosen == "boss.basic_dps":
                boss_hp = max(0.0, boss_hp - 12.0)

        receipts.append(_causal_clean_receipt(f"{run_prefix}:r{step_idx}", f"a{step_idx}", "CONFIRMED"))

    end_scene = _mk_scene(len(phases) + 1, phases[-1])
    fitness = evaluate_episode_portfolio_fitness(
        start_scene, end_scene, receipts,
        fitness_terms=[
            {"scene_path": "facts.boss_hp", "direction": "decrease", "scale": 45.0, "weight": 0.55},
            {"scene_path": "facts.player_hp", "direction": "decrease", "scale": 35.0, "weight": -0.45},
        ],
    )
    return fitness, actions, {"player_hp": player_hp, "boss_hp": boss_hp}


def test_a6_independent_boss_action_mechanics_zero_rule_rl_exam(tmp_path: Path):
    """A6 Action Domain: Same A1-A5 stack learns dodge/orb/burst on paired boss trials & transfers to unseen pattern."""
    stack_payload = _boss_domain_stack_payload()
    repo = DurableStrategyRepository(tmp_path / "boss_archive.json")
    store = VerifiedStrategyMemoryStore(durable_repository=repo)
    scope = "action_boss_exam"
    family = "boss_4cerebellum_v1"

    training_scenarios = {
        "p0": [{"red_circle": True}, {"orb_visible": True}, {}, {"red_circle": True}, {}],
        "p1": [{"orb_visible": True}, {}, {"red_circle": True}, {"orb_visible": True}, {}],
        "p2": [{"red_circle": True}, {"red_circle": True}, {"orb_visible": True}, {}, {}],
        "p3": [{}, {"red_circle": True}, {"orb_visible": True}, {}, {"red_circle": True}],
        "p4": [{"orb_visible": True}, {}, {"red_circle": True}, {}, {"red_circle": True}],
    }
    unseen_scenario = [{"red_circle": True}, {"orb_visible": True}, {}, {"red_circle": True}, {"orb_visible": True}, {}]

    zero_prior_baseline = {"dodge:red_circle": 0.0, "orb:orb_visible": 0.0, "burst:groggy": 0.0, "dps:red_circle": 0.0}
    greedy_trap = {"dodge:red_circle": -10.0, "orb:orb_visible": 0.0, "burst:groggy": 10.0, "dps:red_circle": 40.0}
    mechanic_master = {"dodge:red_circle": 45.0, "orb:orb_visible": 40.0, "burst:groggy": 45.0, "dps:red_circle": -30.0}

    # Counterexample A: Idle unchanged boss HP/player HP is rejected under strict_causal_learning
    idle_scene = {
        "fresh": True, "facts": {"player_hp": 100.0, "boss_hp": 100.0, "in_combat": True},
        "perception": {"frame_manifest": {"materialization_id": "m1", "frame_id": "f0"}},
    }
    idle_step = evaluate_verifiable_environment_reward(
        idle_scene, idle_scene, _causal_clean_receipt("r_idle", "a_idle"),
        reward_terms=[{"scene_path": "facts.in_combat", "equals": True, "weight": 1.0}],
        strict_causal_learning=True,
    )
    assert idle_step["verifiable"] is False

    # 1. Calibrate zero-prior baseline across 5 paired boss scenarios (takes heavy red-circle damage!)
    for sc_id, phases in training_scenarios.items():
        snap = store.immutable_snapshot()
        fit, actions, stats = _simulate_boss_episode(stack_payload, zero_prior_baseline, phases, run_prefix=f"base_{sc_id}")
        assert fit["eligible"] is True
        assert stats["player_hp"] <= 55.0  # eats red circles!
        res = evaluate_and_commit_portfolio_episode(
            store, expected_revision=snap["revision"], memory_scope_id=scope, family_id=family,
            reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="baseline",
            weight_vector=zero_prior_baseline, scenario_id=sc_id, episode_id=f"boss_base_{sc_id}",
            episode_fitness_result=fit, training_enabled=True, max_elites=3, min_paired_trials=5,
        )
        assert res["committed"] is True

    # 2. Counterexample B: Greedy DPS challenger succeeds locally on final step yet dies -> NEVER promotes!
    for sc_id, phases in training_scenarios.items():
        snap = store.immutable_snapshot()
        fit, _, stats = _simulate_boss_episode(stack_payload, greedy_trap, phases, run_prefix=f"greedy_{sc_id}")
        assert fit["last_step_succeeded"] is True
        assert stats["player_hp"] <= 55.0
        res = evaluate_and_commit_portfolio_episode(
            store, expected_revision=snap["revision"], memory_scope_id=scope, family_id=family,
            reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="challenger",
            weight_vector=greedy_trap, scenario_id=sc_id, episode_id=f"boss_greedy_{sc_id}",
            episode_fitness_result=fit, training_enabled=True, max_elites=3, min_paired_trials=5,
        )
        assert res["promotion_action"] == "recorded"

    # 3. Mechanic-aware challenger dodges red circles, grabs orbs, bursts groggy -> auto-promotes to elite_1!
    last_promo = {}
    for sc_id, phases in training_scenarios.items():
        snap = store.immutable_snapshot()
        fit, actions, stats = _simulate_boss_episode(stack_payload, mechanic_master, phases, run_prefix=f"master_{sc_id}")
        assert stats["player_hp"] == 100.0
        assert fit["episode_fitness"] > 0.70
        last_promo = evaluate_and_commit_portfolio_episode(
            store, expected_revision=snap["revision"], memory_scope_id=scope, family_id=family,
            reward_contract_version=REWARD_CONTRACT_VERSION, slot_id="challenger",
            weight_vector=mechanic_master, scenario_id=sc_id, episode_id=f"boss_master_{sc_id}",
            episode_fitness_result=fit, training_enabled=True, max_elites=3, min_paired_trials=5,
        )
    assert last_promo["promotion_action"] == "promoted_new_elite"
    assert last_promo["promoted_target_slot"] == "elite_1"

    # 4. Flip training_enabled=False -> deterministic live deployment selects elite_1 & clears UNSEEN boss pattern!
    live_pick = select_portfolio_for_episode(
        store.immutable_snapshot(), memory_scope_id=scope, family_id=family,
        reward_contract_version=REWARD_CONTRACT_VERSION, training_enabled=False,
        max_elites=3, baseline_weights=zero_prior_baseline, min_paired_trials=5,
    )
    assert live_pick["slot_id"] == "elite_1"
    unseen_fit, unseen_actions, unseen_stats = _simulate_boss_episode(
        stack_payload, live_pick["weight_vector"], unseen_scenario, run_prefix="unseen_live",
    )
    assert unseen_stats["player_hp"] == 100.0
    assert unseen_stats["boss_hp"] == 0.0
    assert unseen_actions == [
        "boss.dodge", "boss.interact_orb", "boss.burst",
        "boss.dodge", "boss.interact_orb", "boss.burst",
    ]
    assert unseen_fit["episode_fitness"] > 0.75


def test_a6_seal_multi_cycle_openra_star_tier1_causal_coverage_and_training_persistence(tmp_path: Path):
    """A6-Seal end-to-end: Multi-cycle OpenRA Star Blueprint through unique Runner settles VERIFIED/REJECTED/UNKNOWN intent cycles and commits durable Top-K training archive without min_evidence_coverage=0 bypass."""
    bridge_mod = pytest.importorskip("tools.openra_bridge.make_openra_blueprint")
    build_star_battle_project = bridge_mod.build_star_battle_project

    state_file = tmp_path / "koyori_state.json"
    bp_path = tmp_path / "openra_ra_star_4cycle.blueprint_v2.json"
    proj = build_star_battle_project(state_path=str(state_file), max_elapsed_ms=60000)
    for node in proj.nodes:
        if node.id == "gate":
            node.params["max_cycles"] = 4
        elif node.spec == "core.wait":
            node.params["seconds"] = 0.06
    for res in proj.resources:
        if res.id == "openra_input_policy":
            res.value["allowed_coordinate_spaces"] = ["window_client"]
    save_blueprint_v2(proj, bp_path)

    # Dynamic stub environment: advances OpenRA v1.4 telemetry strictly AFTER each real input completes!
    import threading
    state_stage = {"step": 0}
    timers: list[threading.Timer] = []
    _write_openra_v14_state(
        state_file, seq=1, cash=2500, power_excess=10, low_power=False, fact_count=1,
        power_count=1, barracks_count=1, refinery_count=1, war_factory_count=1,
        building_busy=False, vehicle_busy=True, infantry_busy=True, defense_busy=True,
        slot_apwr=4, combat_count=0, unexplored_ratio=0.90,
    )

    events: list[dict[str, Any]] = []

    class _ReactiveOpenRAInput(InputBackend):
        backend_id = "bound_foreground_sendinput_scancode_pyautogui"
        name = backend_id

        def descriptor(self) -> dict[str, Any]:
            return {
                "backend_id": self.backend_id, "real_input": True,
                "requires_foreground": False, "foreground_policy": "none",
                "supports_actions": ["mouse_drag", "mouse_click", "key_press"],
                "actuation_target_scope": "exact_window",
            }

        def execute(self, req: Any) -> InputResult:
            events.append({"action_type": req.action, "key": req.key, "button": req.button})
            if req.action == "key_press" and req.key == "f4" and state_stage["step"] == 0:
                # Cycle 1 (build_apwr) SUCCEEDS -> building_busy becomes True (VERIFIED)!
                state_stage["step"] = 1
                t = threading.Timer(0.015, lambda: _write_openra_v14_state(
                    state_file, seq=2, cash=2000, power_excess=10, fact_count=1,
                    power_count=1, barracks_count=1, refinery_count=1, war_factory_count=1,
                    building_ready=True, building_ready_slot=4, building_busy=True,
                    vehicle_busy=True, infantry_busy=True, defense_busy=True,
                    slot_apwr=4, combat_count=0, unexplored_ratio=0.80,
                ))
                timers.append(t)
                t.start()
            elif req.action == "mouse_click" and state_stage["step"] == 1:
                # Cycle 2 (place_building) FAILS TO LAND -> building_ready stays True (REJECTED)!
                state_stage["step"] = 2
                t = threading.Timer(0.015, lambda: _write_openra_v14_state(
                    state_file, seq=3, cash=2000, power_excess=100, fact_count=1,
                    power_count=2, barracks_count=1, refinery_count=1, war_factory_count=1,
                    building_ready=True, building_ready_slot=4, building_busy=True,
                    vehicle_busy=False, infantry_busy=True, defense_busy=True,
                    harvester_count=1, harvester_deficit=1, slot_harv=3, slot_tank=2,
                    combat_count=0, unexplored_ratio=0.70,
                ))
                timers.append(t)
                t.start()
            elif req.action == "key_press" and req.key == "f3" and state_stage["step"] == 2:
                # Cycle 3 (build_harvester) SUCCEEDS -> vehicle_busy becomes True (VERIFIED)!
                state_stage["step"] = 3
                t = threading.Timer(0.015, lambda: _write_openra_v14_state(
                    state_file, seq=4, cash=900, power_excess=100, fact_count=1,
                    power_count=2, barracks_count=1, refinery_count=1, war_factory_count=1,
                    building_ready=False, building_busy=True,
                    vehicle_busy=True, infantry_busy=True, defense_busy=True,
                    harvester_count=2, harvester_deficit=0, slot_harv=3, slot_tank=2,
                    combat_count=0, unexplored_ratio=0.60,
                ))
                timers.append(t)
                t.start()
            return InputResult(
                ok=True, action=req.action, backend=req.backend, dry_run=False,
                key=req.key, button=req.button, hwnd=req.hwnd, window_title=req.window_title,
                coordinate_space=req.coordinate_space, target_mode=req.target_mode,
                requires_foreground=True, foreground_activated=True,
                real_input_enabled=True, safety_confirmed=True,
                metadata={**dict(req.metadata or {}), f"{req.action}_release": {"down_accepted": True, "up_confirmed": True}},
            )

    svc = InputService()
    svc.register_backend(_ReactiveOpenRAInput())
    lease = _make_openra_lease()
    repo_path = tmp_path / "openra_seal_archive.json"
    repo = DurableStrategyRepository(repo_path)
    store = VerifiedStrategyMemoryStore(durable_repository=repo)
    app_svc = CanonicalApplicationRunService(
        window_target_lease_provider=lambda _role: lease,
        window_target_lease_validator=_validator_for(lease),
        strategy_memory_repository=repo,
    )

    start_scene = {
        "schema_version": "scene_state_v0_1", "frame_id": "openra_seq:1", "coordinate_space": "window_client",
        "fresh": True, "observed_at_ms": 1000, "max_age_ms": 5000, "expires_at_ms": 6000,
        "facts": {"local_won": False, "local_lost": False},
        "measurements": {"base": {"asset_score": {"value": 1500.0}}, "recon": {"unexplored_ratio": {"value": 0.90}}},
        "entities": [], "perception": {"frame_manifest": {"materialization_id": "openra", "frame_id": "openra_seq:1", "coordinate_space": "window_client"}},
    }
    out = app_svc.run(
        CanonicalApplicationRunRequest(
            project_path=bp_path,
            execution_mode=APPLICATION_MODE_LIVE_AUTO,
            operator_confirmed_real_input=True,
            training_enabled=True,
            strategy_memory_commit_authorized=True,
        ),
        services=RuntimeServiceBundle(
            input_service=svc,
            input_window_service=_StubWindowService(lease),
        ),
    )
    for t in timers:
        t.join(timeout=1.0)
    assert out.receipt.ok is True
    assert out.receipt.terminal_cleanup_receipt.get("terminal_input_release_confirmed") is True

    ep_summary = out.receipt.episode_verification_summary
    assert ep_summary["intent_cycle_count"] >= 2
    assert ep_summary["verified_count"] >= 1
    assert ep_summary["rejected_count"] >= 1

    end_scene = {
        "schema_version": "scene_state_v0_1", "frame_id": "openra_seq:4", "coordinate_space": "window_client",
        "fresh": True, "observed_at_ms": 4000, "max_age_ms": 5000, "expires_at_ms": 9000,
        "facts": {"local_won": False, "local_lost": False},
        "measurements": {"base": {"asset_score": {"value": 3100.0}}, "recon": {"unexplored_ratio": {"value": 0.60}}},
        "entities": [], "perception": {"frame_manifest": {"materialization_id": "openra", "frame_id": "openra_seq:4", "coordinate_space": "window_client"}},
    }
    fitness = evaluate_episode_portfolio_fitness(
        start_scene,
        end_scene,
        [out.receipt.to_dict()],
        fitness_terms=(
            {"scene_path": "measurements.base.asset_score.value", "direction": "increase", "scale": 1800.0, "weight": 0.70},
            {"scene_path": "measurements.recon.unexplored_ratio.value", "direction": "decrease", "scale": 0.35, "weight": 0.30},
        ),
        min_evidence_coverage=0.50,
    )
    assert fitness["eligible"] is True
    assert fitness["step_evidence_source"] == "orchestrator_episode_summary"
    assert fitness["evidence_coverage_ratio"] >= 0.50
    assert fitness["verified_steps"] >= 1
    assert fitness["rejected_steps"] >= 1

    # Commit under training_enabled=True and verify durable reload from disk!
    snap = store.immutable_snapshot()
    commit = evaluate_and_commit_portfolio_episode(
        store,
        expected_revision=snap["revision"],
        memory_scope_id="openra_seal_scope",
        family_id="openra_star_8cerebellum_v1",
        reward_contract_version=REWARD_CONTRACT_VERSION,
        slot_id="baseline",
        weight_vector={"eco:harv_deficit": 0.0, "armor:enemy_pressure_tank": 0.0},
        scenario_id="skirmish_seal",
        episode_id="openra_seal_ep_1",
        episode_fitness_result=fitness,
        training_enabled=True,
        commit_authorized=True,
        max_elites=5,
        min_paired_trials=5,
    )
    assert commit["committed"] is True
    reloaded = VerifiedStrategyMemoryStore(durable_repository=DurableStrategyRepository(repo_path))
    reloaded_snap = reloaded.immutable_snapshot()
    assert reloaded_snap["revision"] == snap["revision"] + 1
    perf_rows = list(reloaded_snap.get("performance", []) or [])
    assert len(perf_rows) == 1
    assert perf_rows[0]["portfolio_archive"]["evidence_coverage_mean"] >= 0.50
