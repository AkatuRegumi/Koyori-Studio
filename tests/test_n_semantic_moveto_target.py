"""N-Series Graduation Exam: Semantic 2D navigation target resolution, occlusion, reachability, and effect verification."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import time

import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.continuous_navigation_authoring import bind_navigation_goal
from automation_studio.semantic_navigation_target import (
    SemanticNavigationTargetQuery,
    resolve_semantic_navigation_target,
)
from tests.test_sa1_cognition_semantic_composition_activation import _context, _service
from tools.layer6q_dynamic_encounter_arena import (
    ArenaProductService,
    DEFAULT_SEEDS,
    FAMILY_INTERRUPT,
    PROJECT,
    _request,
)


def _vis(buckets: list[float]) -> dict:
    return {
        "contract": "accepted_bbox_rgb_histogram_v1",
        "frame_id": "10",
        "evidence_id": "ev",
        "coordinate_space": "window_client",
        "observer_ids": ["obs"],
        "class_name": "portal",
        "bbox": {"x": 0, "y": 0, "width": 10, "height": 10},
        "histogram": buckets,
    }


def _entity(eid: str, role: str, x: float, y: float, *, track: str = "", conf: float = 0.9, bbox=None, vis=None, frame_id: str = "10"):
    item = {
        "entity_id": eid,
        "track_id": track or f"trk_{eid}",
        "role": role,
        "class_name": role,
        "visible": True,
        "missing_frames": 0,
        "last_seen_frame_id": frame_id,
        "position": {"x": x, "y": y},
        "confidence": conf,
    }
    if bbox is not None:
        item["bbox"] = bbox
    if vis is not None:
        item["visual_identity"] = vis
    return item


def _scene(px: float, py: float, entities: list[dict], *, frame_id: str = "10", facts=None, lost=None, fresh: bool = True):
    return {
        "fresh": fresh,
        "frame_id": frame_id,
        "observed_at_ms": 1000,
        "expires_at_ms": 2000,
        "coordinate_space": "window_client",
        "player": {"position": {"x": px, "y": py}},
        "entities": entities,
        "facts": dict(facts or {}),
        "perception": {
            "frame_manifest": {
                "frame_id": frame_id,
                "materialization_id": "mat_nav_test",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
            },
            "temporal_scene_state": {
                "temporarily_lost_tracks": list(lost or ()),
            },
        },
    }


@pytest.mark.parametrize("offset_y", [0.0, 40.0, -35.0])
def test_unknown_2d_layout_selects_reachable_target_and_binds_effect_check(tmp_path: Path, offset_y: float):
    """Nearest portal is blocked by an obstacle AABB; SC3 selects nearest reachable portal and compiles cleanly."""
    blocked_portal = _entity("portal:blocked", "portal", 200.0, 100.0 + offset_y, conf=0.99)
    near_reachable = _entity("portal:near_ok", "portal", 260.0, 210.0 + offset_y, conf=0.90)
    far_reachable = _entity("portal:far_ok", "portal", 420.0, 240.0 + offset_y, conf=0.95)
    wall = _entity(
        "obstacle:wall",
        "obstacle",
        150.0,
        100.0 + offset_y,
        bbox={"x": 140.0, "y": 70.0 + offset_y, "width": 20.0, "height": 60.0},
    )
    scene = _scene(80.0, 100.0 + offset_y, [blocked_portal, near_reachable, far_reachable, wall], facts={"portal_reached": False})
    context = _context()
    result = _service(tmp_path / "library").activate(
        scene_state=scene,
        product_context=context,
        goal_ref=context.goal_id,
        goal_intent="reach_destination",
        composition_family="navigation",
        side_effect_policy="SEND_INPUT",
        goal_predicate={
            "kind": "semantic_navigation_target",
            "target_role": "portal",
            "selection_rule": "nearest_to_player",
            "avoid_roles": ["obstacle", "hazard"],
            "stop_radius_px": 24.0,
            "arrival_effect_predicate": {
                "scene_path": "facts.portal_reached",
                "operator": "eq",
                "expected": True,
            },
        },
    )
    assert result.activated is False
    assert result.reason == "RUNTIME_CANDIDATE_REQUIRES_BINDING"
    resolution = result.planning_result["target_resolution"]
    assert resolution["status"] == "RESOLVED"
    assert resolution["selected"]["entity_id"] == "portal:near_ok"
    assert any(r["entity_id"] == "portal:blocked" and r["reason"] == "LINE_OF_SIGHT_OBSTRUCTED"
               for r in resolution["rejected_candidates"])
    candidate = result.planning_result["runtime_candidate"]
    assert candidate["params"]["movement_plane"] == "xy"
    assert candidate["params"]["target_mode"] == "scene_path"
    assert candidate["params"]["require_entity_evidence"] is True
    assert candidate["target_x"] == 260.0 and candidate["target_y"] == 210.0 + offset_y

    # Verify bind_navigation_goal produces a Guard-clean, compilable Blueprint v2 with effect verification
    inventory = load_blueprint_v2(PROJECT)
    inventory.edges = [e for e in inventory.edges if e.kind != "exec"]
    inventory.nodes = [n for n in inventory.nodes if n.id != "budget_exhausted"]
    for resource in inventory.resources:
        if resource.resource_type == "route_profile":
            point = resource.value["routes"][0]["waypoints"][0]
            for key in ("x", "y", "arrival_radius_px"):
                point.pop(key, None)
    project = bind_navigation_goal(inventory, candidate)
    assert project.settings["dry_run"] is True and project.settings["real_input"] is False
    nodes = project.node_map()
    assert nodes["continuous"].params["movement_plane"] == "xy"
    assert nodes["continuous"].params["target_mode"] == "scene_path"
    assert nodes["goal_reached"].params["path"] == "facts.portal_reached"
    assert nodes["goal_reached"].params["operator"] == "=="
    assert nodes["goal_reached"].params["expected"] is True

    bp_path = tmp_path / "semantic_2d.blueprint_v2.json"
    save_blueprint_v2(project, bp_path)
    compile_saved_blueprint_product(bp_path)
    guard = guard_blueprint_file(bp_path)
    assert not guard.errors and not guard.warnings, guard


def test_temporary_occlusion_demands_reconfirmation_and_rejects_imposter():
    query = SemanticNavigationTargetQuery.from_dict({
        "target_role": "portal",
        "selection_rule": "nearest_to_player",
        "reconfirm_similarity_min": 0.85,
        "reconfirm_max_displacement_px": 100.0,
        "max_occlusion_frames": 3,
    })
    hist_a = [1.0] + [0.0] * 63
    hist_b = [0.0, 1.0] + [0.0] * 62
    prev = {
        "track_id": "trk_real",
        "position": {"x": 200.0, "y": 100.0},
        "visual_identity": _vis(hist_a),
    }

    # 1. Occluded: target is in temporarily_lost_tracks -> demand fresh observation
    occluded_scene = _scene(80.0, 100.0, [], lost=[{"track_id": "trk_real", "role": "portal", "missing_frames": 2}])
    res_occ = resolve_semantic_navigation_target(occluded_scene, query, previous_selection=prev)
    assert not res_occ.ok and res_occ.status == "OCCLUDED_RECONFIRM_REQUIRED"
    assert res_occ.requires_fresh_observation is True and res_occ.reconfirm_track_id == "trk_real"
    assert res_occ.execution_authority is False

    # 2. Negative control: imposter with different visual identity appears at same spot -> reject
    imposter = _entity("portal:imp", "portal", 205.0, 100.0, track="trk_new", vis=_vis(hist_b))
    res_imp = resolve_semantic_navigation_target(_scene(80.0, 100.0, [imposter]), query, previous_selection=prev)
    assert not res_imp.ok and res_imp.status == "RECONFIRM_IDENTITY_MISMATCH"
    assert res_imp.requires_fresh_observation is True

    # 3. Real target reappears with matching appearance within displacement bound -> reconfirm
    reappeared = _entity("portal:real2", "portal", 220.0, 102.0, track="trk_reacquired", vis=_vis(hist_a))
    res_ok = resolve_semantic_navigation_target(_scene(80.0, 100.0, [reappeared]), query, previous_selection=prev)
    assert res_ok.ok and res_ok.status == "RESOLVED"
    assert res_ok.selected["entity_id"] == "portal:real2"


def test_ambiguous_all_blocked_and_missing_fail_closed():
    # Ambiguous equidistant identical-confidence targets
    a = _entity("portal:a", "portal", 200.0, 100.0, conf=0.9)
    b = _entity("portal:b", "portal", 0.0, 100.0, conf=0.9)
    res_tie = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [a, b]),
        SemanticNavigationTargetQuery.from_dict({"target_role": "portal", "selection_rule": "nearest_to_player"}),
    )
    assert not res_tie.ok and res_tie.status == "TARGET_AMBIGUOUS"

    # Unique rule rejects 2 reachable candidates
    res_uniq = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [_entity("p1", "portal", 180.0, 100.0), _entity("p2", "portal", 300.0, 100.0)]),
        SemanticNavigationTargetQuery.from_dict({"target_role": "portal", "selection_rule": "unique"}),
    )
    assert not res_uniq.ok and res_uniq.status == "TARGET_AMBIGUOUS"

    # All candidates blocked or out of bounds
    out = _entity("portal:out", "portal", 900.0, 100.0)
    res_bounds = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [out]),
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "portal",
            "walkable_bounds": {"x": 0.0, "y": 0.0, "width": 500.0, "height": 400.0},
        }),
    )
    assert not res_bounds.ok and res_bounds.status == "ALL_TARGETS_UNREACHABLE"

    # Missing player
    no_player = {"fresh": True, "frame_id": "1", "coordinate_space": "window_client", "entities": [a]}
    res_np = resolve_semantic_navigation_target(
        no_player, SemanticNavigationTargetQuery.from_dict({"target_role": "portal"})
    )
    assert not res_np.ok and res_np.status == "MISSING_PLAYER_OBSERVATION"
    assert res_np.missing_scene_paths == ("player.position",)

    # Missing target
    res_nt = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, []), SemanticNavigationTargetQuery.from_dict({"target_role": "portal"})
    )
    assert not res_nt.ok and res_nt.status == "NO_TARGET_OBSERVED"
    assert res_nt.missing_scene_paths == ("entities",)

    # Stale scene
    res_stale = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [a], fresh=False), SemanticNavigationTargetQuery.from_dict({"target_role": "portal"})
    )
    assert not res_stale.ok and res_stale.status == "SCENE_NOT_FRESH"


def test_arrival_proximity_without_business_effect_fails_verification():
    query = SemanticNavigationTargetQuery.from_dict({
        "target_role": "portal",
        "stop_radius_px": 24.0,
        "arrival_effect_predicate": {
            "scene_path": "facts.portal_reached",
            "operator": "eq",
            "expected": True,
        },
    })
    portal = _entity("portal:1", "portal", 110.0, 100.0)

    # Close enough (10px <= 24px), but effect is False -> NOT satisfied
    res_false = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [portal], facts={"portal_reached": False}), query
    )
    assert not res_false.ok and res_false.status == "AT_TARGET_EFFECT_NOT_SATISFIED"

    # Close enough, effect fact missing -> ask for fresh observation
    res_miss = resolve_semantic_navigation_target(_scene(100.0, 100.0, [portal], facts={}), query)
    assert not res_miss.ok and res_miss.status == "ARRIVAL_EFFECT_FACT_MISSING"
    assert res_miss.missing_scene_paths == ("facts.portal_reached",)

    # Close enough AND effect True -> GOAL_SATISFIED
    res_ok = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [portal], facts={"portal_reached": True}), query
    )
    assert res_ok.ok and res_ok.status == "GOAL_SATISFIED"


def test_cardinal_direction_selection():
    left_p = _entity("portal:left", "portal", 50.0, 100.0)
    right_p = _entity("portal:right", "portal", 300.0, 105.0)
    query = SemanticNavigationTargetQuery.from_dict({
        "target_role": "portal",
        "selection_rule": "cardinal_direction",
        "direction": "right",
    })
    res = resolve_semantic_navigation_target(_scene(100.0, 100.0, [left_p, right_p]), query)
    assert res.ok and res.status == "RESOLVED"
    assert res.selected["entity_id"] == "portal:right"
    assert res.selected["direction"] == "right"

    query_up = SemanticNavigationTargetQuery.from_dict({
        "target_role": "portal",
        "selection_rule": "cardinal_direction",
        "direction": "up",
    })
    res_up = resolve_semantic_navigation_target(_scene(100.0, 100.0, [left_p, right_p]), query_up)
    assert not res_up.ok and res_up.status == "NO_TARGET_IN_DIRECTION"


def test_1d_bind_navigation_goal_regression_preserved(tmp_path: Path):
    """Existing 1D arena execution remains intact after adding 2D semantic target support."""
    seed = DEFAULT_SEEDS[FAMILY_INTERRUPT][0]
    service = ArenaProductService(family=FAMILY_INTERRUPT, seed=seed)
    scene = service.world.provider()["scene_state"]
    context = _context()
    activated = _service(tmp_path / "library").activate(
        scene_state=scene,
        product_context=context,
        goal_ref=context.goal_id,
        goal_intent="reach_destination",
        composition_family="navigation",
        side_effect_policy="SEND_INPUT",
        goal_predicate={"scene_path": "player.position.x", "operator": "gte", "expected": 748},
    )
    candidate = activated.planning_result["runtime_candidate"]
    inventory = load_blueprint_v2(PROJECT)
    inventory.edges = [e for e in inventory.edges if e.kind != "exec"]
    inventory.nodes = [n for n in inventory.nodes if n.id != "budget_exhausted"]
    for r in inventory.resources:
        if r.resource_type == "route_profile":
            pt = r.value["routes"][0]["waypoints"][0]
            for k in ("x", "y", "arrival_radius_px"):
                pt.pop(k, None)
    project = bind_navigation_goal(inventory, candidate)
    bp = tmp_path / "arena_1d.blueprint_v2.json"
    save_blueprint_v2(project, bp)
    compile_saved_blueprint_product(bp)
    guard = guard_blueprint_file(bp)
    assert not guard.errors and not guard.warnings
    outcome = service.run(replace(_request(family=FAMILY_INTERRUPT, seed=seed), project_path=bp, requested_run_id=""))
    assert outcome.receipt.ok and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
