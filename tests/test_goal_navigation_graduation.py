"""Offline outcome-only exams. Never use the examiners' hidden state for planning."""
from dataclasses import replace
from pathlib import Path
import shutil
import time

import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.continuous_navigation_authoring import (
    bind_navigation_goal, compose_observed_goal_loop, propose_navigation_goal,
)
from tools.n1_a4_dungeon_host import CorridorLootDungeonRound, corridor_skill_inventory as _corridor_inventory
from tests.test_sa1_cognition_semantic_composition_activation import _service, _context
from tests.test_n2_scrolling_dungeon_trial import app, run_trial
from tools.layer6q_dynamic_encounter_arena import (
    ArenaProductService, DEFAULT_SEEDS, FAMILY_INTERRUPT, PROJECT, _request, evaluate_run,
)


def _save(project, tmp_path):
    path = tmp_path / "exam.blueprint_v2.json"
    save_blueprint_v2(project, path)
    compile_saved_blueprint_product(path)
    report = guard_blueprint_file(path)
    assert not report.errors and not report.warnings, report
    return path


def _arena_inventory():
    inventory = load_blueprint_v2(PROJECT)
    inventory.edges = [edge for edge in inventory.edges if edge.kind != "exec"]
    inventory.nodes = [node for node in inventory.nodes if node.id != "budget_exhausted"]
    for resource in inventory.resources:
        if resource.resource_type == "route_profile":
            point = resource.value["routes"][0]["waypoints"][0]
            for key in ("x", "y", "arrival_radius_px"):
                del point[key]
    return inventory


def _candidate(tmp_path, scene):
    context = _context()
    result = _service(tmp_path / "library").activate(
        scene_state=scene, product_context=context, goal_ref=context.goal_id,
        goal_intent="reach_destination", composition_family="navigation", side_effect_policy="SEND_INPUT",
        goal_predicate={"scene_path": "player.position.x", "operator": "gte", "expected": 748},
    )
    assert not result.activated
    return result.to_dict()["planning_result"]["runtime_candidate"]


@pytest.mark.parametrize("family,seed", [(f, s) for f, seeds in DEFAULT_SEEDS.items() for s in seeds])
def test_dynamic_destination(tmp_path, family, seed):
    service = ArenaProductService(family=family, seed=seed)
    scene = service.world.provider()["scene_state"]
    project = bind_navigation_goal(_arena_inventory(), _candidate(tmp_path, scene))
    path = _save(project, tmp_path)
    request = replace(_request(family=family, seed=seed), project_path=path, requested_run_id="")
    start = time.perf_counter()
    outcome = service.run(request)
    report = evaluate_run(outcome=outcome, service=service, elapsed_ms=(time.perf_counter()-start)*1000)
    assert report["success"], (outcome.receipt.error, outcome.result.log_lines[-10:], report["metrics"])
    assert report["world_summary"]["player_x"] >= 748
    assert report["metrics"]["encounter_generation_count"] == 2
    assert report["metrics"]["hard_preemption_count"] >= 3
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


def test_review_then_changed_destination_stops_before_action(tmp_path):
    seed = DEFAULT_SEEDS[FAMILY_INTERRUPT][0]
    service = ArenaProductService(family=FAMILY_INTERRUPT, seed=seed)
    service.world.target_x = 865.0
    candidate = _candidate(tmp_path, service.world.provider()["scene_state"])
    template = tmp_path / PROJECT.name
    shutil.copyfile(PROJECT, template)
    store = BlueprintPatchProposalStore(tmp_path / "state")
    proposal = propose_navigation_goal(template, store, candidate=candidate)
    path = Path(proposal["blueprint_path"])
    assert not path.exists() and proposal["status"] == "pending"
    assert not proposal["step_evidence"][0]["verified"]
    store.mark_status(proposal["proposal_id"], "applied")
    assert template.read_bytes() == PROJECT.read_bytes()
    assert load_blueprint_v2(path).settings["dry_run"]
    service.world.target_x = 820.0
    outcome = service.run(replace(_request(family=FAMILY_INTERRUPT, seed=seed), project_path=path, requested_run_id=""))
    assert not outcome.receipt.ok and not service.world.action_records
    assert "goal_target_x" in outcome.result.visited
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


def test_missing_skill_cannot_be_inferred_from_a_role():
    with pytest.raises(ValueError, match="unknown_role"):
        compose_observed_goal_loop(_corridor_inventory(), required_roles={"unknown_role"})


@pytest.mark.parametrize("extra_drop", [False, True])
def test_corridor_outcome(app, tmp_path, monkeypatch, extra_drop):
    if extra_drop:
        original = CorridorLootDungeonRound.loot_point.fget

        def changed_drops(world):
            if world.room == (2, 1) and world.clear_at is not None and not world.loot_collected:
                x, y = world.combat_center
                return x + 120, y + 34
            return original(world)

        monkeypatch.setattr(CorridorLootDungeonRound, "loot_point", property(changed_drops))
    shutil.copytree("examples/n2_scrolling_targets", tmp_path / "n2_scrolling_targets")
    inventory = tmp_path / "inventory.blueprint_v2.json"
    save_blueprint_v2(_corridor_inventory(), inventory)
    store = BlueprintPatchProposalStore(tmp_path / "proposals")
    record = propose_navigation_goal(inventory, store, required_roles={"loot", "enemy"})
    path = Path(record["blueprint_path"])
    assert not path.exists()
    store.mark_status(record["proposal_id"], "applied")
    report = guard_blueprint_file(path)
    assert not report.errors and not report.warnings
    outcome, worlds, _ = run_trial(
        tmp_path / "corridor", monkeypatch, rounds=1, memory_path=tmp_path / "memory.json",
        saved_blueprint=path, corridor=True, loot_trial=True,
    )
    assert outcome.receipt.run_state == "completed", "\n".join(outcome.result.log_lines[-16:])
    [world] = worlds
    assert world.report()["clear"] and len(world.room_clears) == 4
    expected = [(2, 0), (2, 1), (1, 1)] if extra_drop else [(2, 0), (1, 1)]
    assert [tuple(row["room"]) for row in world.loot_pickups] == expected
    assert not world.held and not world.unconfirmed
