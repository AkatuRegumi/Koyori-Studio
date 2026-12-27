"""Goal-only entry, archived counterexample and independent pixel-world replay."""
from dataclasses import replace
from pathlib import Path
import shutil

import pytest

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.blueprint_v2 import save_blueprint_v2
from automation_studio.continuous_navigation_authoring import propose_navigation_goal, navigation_goal_roles
from automation_studio.learned_capability_composition import resolve_goal_request
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.run_reports import write_run_reports, read_canonical_run_evidence
from tests.test_goal_navigation_graduation import _corridor_inventory, _service, _context, app, run_trial
from tests.test_sa1_cognition_semantic_composition_activation import _scene
from tools.layer6q_dynamic_encounter_arena import DynamicEncounterWorld, DEFAULT_SEEDS
from tools import n1_a4_dungeon_host as host


def test_target_without_coordinates(tmp_path):
    service = _service(tmp_path)
    for family, seeds in DEFAULT_SEEDS.items():
        for seed in seeds:
            scene = DynamicEncounterWorld(family=family, seed=seed).provider()["scene_state"]
            request = resolve_goal_request("到达目的地", None)
            result = service.activate(**request, goal_ref="goal.sa1", product_context=_context(),
                                      scene_state=scene, side_effect_policy="SEND_INPUT")
            assert result.planning_result["runtime_candidate"]["target_x"] == scene["navigation"]["target_position"]["x"]
            assert not result.activated
    del scene["navigation"]
    result = service.activate(**request, goal_ref="goal.sa1", product_context=_context(),
                              scene_state=scene, side_effect_policy="SEND_INPUT")
    assert not result.activated and "目的地" in result.reason


def test_named_effect_finds_prerequisite(tmp_path, monkeypatch):
    service = _service(tmp_path)
    registry = LearnedCapabilityRegistryRepository(tmp_path)
    entries = [replace(e, admission_state="approved").to_dict()
               for e in service._semantic_index.registry_repository.entries]
    monkeypatch.setattr(registry, "synchronize", lambda *, persist: {"entries": entries})
    request = resolve_goal_request("capability.finish", registry)
    result = service.activate(**request, goal_ref="goal.sa1", product_context=_context(),
                              scene_state=_scene(), side_effect_policy="SEND_INPUT")
    assert [row["capability_id"] for row in result.proposal["steps"]] == ["capability.prepare", "capability.finish"]
    with pytest.raises(ValueError, match="唯一"):
        resolve_goal_request("不存在的能力", registry)


def test_archived_hypothesis_and_transfer(tmp_path, monkeypatch, app):
    shutil.copytree("examples/n2_scrolling_targets", tmp_path / "n2_scrolling_targets")
    inventory = _corridor_inventory()
    template = tmp_path / "inventory.blueprint_v2.json"
    save_blueprint_v2(inventory, template)
    store = BlueprintPatchProposalStore(tmp_path / "review")
    goal = "到达终点并收集所有掉落物"
    assert navigation_goal_roles(inventory, goal) == {"loot"}
    with pytest.raises(ValueError, match="无法唯一"):
        navigation_goal_roles(inventory, "到达终点并收集所有未学物品")

    def trial(record, name, **options):
        path = Path(record["blueprint_path"])
        assert not path.exists() and record["status"] == "pending"
        store.mark_status(record["proposal_id"], "applied")
        with monkeypatch.context() as m:
            outcome, worlds, _ = run_trial(tmp_path / name, m, rounds=1, memory_path=tmp_path / (name+".json"),
                                           corridor=True, loot_trial=True, saved_blueprint=path, **options)
        return outcome, worlds

    original = propose_navigation_goal(template, store, goal_text=goal)
    failed, worlds = trial(original, "first")
    assert not worlds and not failed.receipt.ok
    files = write_run_reports(failed.result, output_dir=tmp_path/"reports", canonical_outcome=failed,
                              include_project_mirror=False, compress_evidence=True)
    archive = read_canonical_run_evidence(files["canonical_run_evidence.json"])
    revised = propose_navigation_goal(template, store, goal_text=goal, failure=archive)
    evidence, = revised["step_evidence"]
    assert evidence["hypothesis_role"] == "enemy" and not evidence["verified"]
    counts = archive["result"]["data_outputs"]["goal_scan"]["scene_state"]["entity_counts"]
    counts["enemy"] = 0
    with pytest.raises(ValueError, match="无法确定前置条件"):
        propose_navigation_goal(template, store, goal_text=goal, failure=archive)
    counts["enemy"] = 1
    archive["receipt"]["terminal_control"]["cancel_requested"] = True
    with pytest.raises(ValueError, match="清理"):
        propose_navigation_goal(template, store, goal_text=goal, failure=archive)
    # The examiner changes the topology and the door geometry after planning.
    monkeypatch.setattr(host, "CORRIDOR_LAYOUTS", tuple(reversed(host.CORRIDOR_LAYOUTS)))
    result, worlds = trial(revised, "transfer", variable_doors=True)
    assert result.receipt.ok, result.result.log_lines[-10:]
    world, = worlds
    assert world.layout_label == "layout_A"
    assert world.report()["clear"] and len(world.loot_pickups) == 2
    assert not world.held and not world.unconfirmed
