"""Q-Series Graduation Exam: Spatial Cognition, 2D Euclidean Arrival, Occlusion Tracking, Intent Selection, Active Search, and Target State Taxonomy."""
from __future__ import annotations

from pathlib import Path
import statistics
import time

import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.continuous_navigation_authoring import bind_navigation_goal
from automation_studio.learned_capability_semantic_contract import (
    CanonicalSceneStatePredicate,
    euclidean_within_radius_2d,
)
from automation_studio.learned_capability_semantic_index import effect_satisfies_predicate
from automation_studio.semantic_navigation_target import (
    TARGET_STATE_AT_TARGET_EFFECT_PENDING,
    TARGET_STATE_COMPLETED,
    TARGET_STATE_DISAPPEARED_CONFIRMED,
    TARGET_STATE_INVISIBLE_UNCONFIRMED,
    TARGET_STATE_OCCLUDED,
    TARGET_STATE_UNREACHABLE,
    TARGET_STATE_VISIBLE_REACHABLE,
    SemanticNavigationTargetQuery,
    build_spatial_relations,
    resolve_semantic_navigation_target,
)
from automation_studio.temporal_scene_state import (
    TemporalSceneStateProfile,
    TemporalSceneStateTracker,
)
from tests.test_sa1_cognition_semantic_composition_activation import _context, _service
from tools.layer6q_dynamic_encounter_arena import PROJECT


def _vis(buckets: list[float], *, class_name: str = "portal") -> dict:
    return {
        "contract": "accepted_bbox_rgb_histogram_v1",
        "frame_id": "10",
        "evidence_id": "ev",
        "coordinate_space": "window_client",
        "observer_ids": ["obs"],
        "class_name": class_name,
        "bbox": {"x": 0, "y": 0, "width": 16, "height": 16},
        "histogram": buckets,
    }


def _entity(
    eid: str,
    role: str,
    x: float,
    y: float,
    *,
    track: str = "",
    conf: float = 0.9,
    bbox: dict | None = None,
    vis: dict | None = None,
    frame_id: str = "10",
) -> dict:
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


def _scene(
    px: float,
    py: float,
    entities: list[dict],
    *,
    frame_id: str = "10",
    observed_at_ms: int = 1000,
    facts: dict | None = None,
    temp_lost: list[dict] | None = None,
    expired_lost: list[dict] | None = None,
    coverage_records: list[dict] | None = None,
    fresh: bool = True,
) -> dict:
    return {
        "fresh": fresh,
        "frame_id": frame_id,
        "observed_at_ms": observed_at_ms,
        "expires_at_ms": observed_at_ms + 1000,
        "coordinate_space": "window_client",
        "player": {"position": {"x": px, "y": py}},
        "entities": entities,
        "facts": dict(facts or {}),
        "perception": {
            "frame_manifest": {
                "frame_id": frame_id,
                "materialization_id": "mat_q_exam",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
            },
            "temporal_scene_state": {
                "temporarily_lost_tracks": list(temp_lost or ()),
                "lost_tracks": list(expired_lost or ()),
            },
            "entity_observation_coverage": {
                "contract": "observer_evaluated_entity_absence_coverage_v0_1",
                "record_count": len(coverage_records or ()),
                "records": list(coverage_records or ()),
            },
        },
    }


def _source_identity() -> dict:
    return {
        "materialization_id": "mat_q_track",
        "backend_id": "wgc_test",
        "source_generation": 1,
        "backend_generation": 1,
        "device_generation": 1,
        "window_generation": 1,
        "coordinate_space": "window_client",
        "model_bindings": [],
    }


# ---------------------------------------------------------------------------
# Q1: True 2D Euclidean Distance & Arrival Judgment
# ---------------------------------------------------------------------------


def test_q1_diagonal_corner_not_arrived_and_vertical_target_plans_2d(tmp_path: Path):
    """Diagonal corner (sqrt(2)*20 = 28.28 > 24) and pure-Y vertical targets must NOT falsely pass as arrived."""
    context = _context()
    svc = _service(tmp_path / "library")

    # 1. Diagonal corner inside square [-24, +24]^2 but outside Euclidean circle r=24
    corner_portal = _entity("portal:corner", "portal", 120.0, 120.0)
    corner_scene = _scene(100.0, 100.0, [corner_portal])
    query_dict = {
        "kind": "semantic_navigation_target",
        "target_role": "portal",
        "selection_rule": "nearest_to_player",
        "stop_radius_px": 24.0,
    }
    res_corner = resolve_semantic_navigation_target(corner_scene, SemanticNavigationTargetQuery.from_dict(query_dict))
    assert res_corner.ok and res_corner.status == "RESOLVED"
    assert res_corner.target_state == TARGET_STATE_VISIBLE_REACHABLE
    assert res_corner.selected["distance_px"] > 24.0

    act_corner = svc.activate(
        scene_state=corner_scene,
        product_context=context,
        goal_ref=context.goal_id,
        goal_intent="reach_destination",
        composition_family="navigation",
        side_effect_policy="SEND_INPUT",
        goal_predicate=query_dict,
    )
    assert act_corner.reason == "RUNTIME_CANDIDATE_REQUIRES_BINDING"
    cand_corner = act_corner.planning_result["runtime_candidate"]
    assert cand_corner["goal_predicate"]["scene_path"] == "player.position"
    assert cand_corner["goal_predicate"]["operator"] == "within_radius_2d"
    assert cand_corner["goal_predicate"]["expected"] == {"x": 120.0, "y": 120.0, "radius": 24.0}

    # 2. Pure vertical target (dx=0, dy=200): previously collapsed to 1D X predicate and returned GOAL_ALREADY_SATISFIED!
    vert_portal = _entity("portal:south", "portal", 100.0, 300.0)
    vert_scene = _scene(100.0, 100.0, [vert_portal])
    act_vert = svc.activate(
        scene_state=vert_scene,
        product_context=context,
        goal_ref=context.goal_id,
        goal_intent="reach_destination",
        composition_family="navigation",
        side_effect_policy="SEND_INPUT",
        goal_predicate=query_dict,
    )
    assert act_vert.reason == "RUNTIME_CANDIDATE_REQUIRES_BINDING"
    cand_vert = act_vert.planning_result["runtime_candidate"]
    assert cand_vert["target_x"] == 100.0 and cand_vert["target_y"] == 300.0

    # 3. True Euclidean interior (sqrt(16^2 + 16^2) = 22.63 <= 24.0) -> ALREADY_AT_TARGET / COMPLETED
    inside_portal = _entity("portal:near", "portal", 116.0, 116.0)
    inside_scene = _scene(100.0, 100.0, [inside_portal])
    act_inside = svc.activate(
        scene_state=inside_scene,
        product_context=context,
        goal_ref=context.goal_id,
        goal_intent="reach_destination",
        composition_family="navigation",
        side_effect_policy="SEND_INPUT",
        goal_predicate=query_dict,
    )
    assert act_inside.ok and act_inside.reason == "GOAL_ALREADY_SATISFIED"
    assert act_inside.planning_result["target_resolution"]["target_state"] == TARGET_STATE_COMPLETED

    # 4. Geometric circle inclusion in semantic index
    inner = CanonicalSceneStatePredicate("player.position", "within_radius_2d", {"x": 105.0, "y": 100.0, "radius": 10.0})
    outer = CanonicalSceneStatePredicate("player.position", "within_radius_2d", {"x": 100.0, "y": 100.0, "radius": 20.0})
    offset = CanonicalSceneStatePredicate("player.position", "within_radius_2d", {"x": 115.0, "y": 100.0, "radius": 10.0})
    assert effect_satisfies_predicate(inner, outer) is True
    assert effect_satisfies_predicate(offset, outer) is False
    assert euclidean_within_radius_2d({"x": 120.0, "y": 120.0}, {"x": 100.0, "y": 100.0, "radius": 24.0}) is False
    assert euclidean_within_radius_2d({"x": 116.0, "y": 116.0}, {"x": 100.0, "y": 100.0, "radius": 24.0}) is True


def test_q1_bound_blueprint_runner_rejects_square_corner_and_accepts_euclidean_circle(tmp_path: Path):
    """bind_navigation_goal emits one exact Euclidean within_radius_2d check executed by the Unique Runner."""
    portal = _entity("portal:dest", "portal", 200.0, 200.0)
    scene = _scene(80.0, 100.0, [portal])
    context = _context()
    activated = _service(tmp_path / "library").activate(
        scene_state=scene,
        product_context=context,
        goal_ref=context.goal_id,
        goal_intent="reach_destination",
        composition_family="navigation",
        side_effect_policy="SEND_INPUT",
        goal_predicate={
            "kind": "semantic_navigation_target",
            "target_role": "portal",
            "stop_radius_px": 24.0,
        },
    )
    candidate = activated.planning_result["runtime_candidate"]
    inventory = load_blueprint_v2(PROJECT)
    inventory.edges = [e for e in inventory.edges if e.kind != "exec"]
    inventory.nodes = [n for n in inventory.nodes if n.id != "budget_exhausted"]
    for resource in inventory.resources:
        if resource.resource_type == "route_profile":
            pt = resource.value["routes"][0]["waypoints"][0]
            for key in ("x", "y", "arrival_radius_px"):
                pt.pop(key, None)

    project = bind_navigation_goal(inventory, candidate)
    nodes = project.node_map()
    assert "goal_reached" in nodes
    assert "goal_reached_x_hi" not in nodes
    assert nodes["goal_reached"].params["path"] == "player.position"
    assert nodes["goal_reached"].params["operator"] == "within_radius_2d"
    assert nodes["goal_reached"].params["expected"] == {"x": 200.0, "y": 200.0, "radius": 24.0}

    bp_path = tmp_path / "q1_euclidean_2d.blueprint_v2.json"
    save_blueprint_v2(project, bp_path)
    compile_saved_blueprint_product(bp_path)
    guard = guard_blueprint_file(bp_path)
    assert not guard.errors and not guard.warnings, guard

    # Execute the exact logic.scene_state_path_condition node through Unique RuntimePlanRunner
    def _run_condition_check(player_x: float, player_y: float) -> bool:
        proj = BlueprintV2Project(
            name="q1_runner_check",
            entry_node="start",
            nodes=[
                BlueprintV2Node("start", "core.start", position=Position(0, 0)),
                BlueprintV2Node(
                    "obs",
                    "orchestrator.scene_state_source",
                    params={"source_id": "q1_scene", "required_fresh": True},
                    position=Position(220, 0),
                ),
                BlueprintV2Node(
                    "check",
                    "logic.scene_state_path_condition",
                    params={
                        "path": "player.position",
                        "operator": "within_radius_2d",
                        "expected": {"x": 200.0, "y": 200.0, "radius": 24.0},
                        "require_fresh": True,
                    },
                    position=Position(440, 0),
                ),
                BlueprintV2Node("ok_log", "core.log", params={"message": "arrived"}, position=Position(660, -80)),
                BlueprintV2Node("fail_end", "core.fail", params={"reason": "NOT_ARRIVED"}, position=Position(660, 80)),
            ],
            edges=[
                BlueprintV2Edge("e1", "exec", "start", "success", "obs", "exec_in"),
                BlueprintV2Edge("e2", "exec", "obs", "success", "check", "exec_in"),
                BlueprintV2Edge("e3", "data", "obs", "scene_state", "check", "scene_state"),
                BlueprintV2Edge("e4", "exec", "check", "true", "ok_log", "exec_in"),
                BlueprintV2Edge("e5", "exec", "check", "false", "fail_end", "exec_in"),
                BlueprintV2Edge("e6", "exec", "check", "failure", "fail_end", "exec_in"),
            ],
            settings={"dry_run": True, "real_input": False},
        )
        p = tmp_path / f"cond_{player_x}_{player_y}.blueprint_v2.json"
        save_blueprint_v2(proj, p)
        product = run_saved_blueprint_product(
            p,
            services=RuntimeServiceBundle(
                scene_state_provider=lambda **_kw: {
                    "ok": True,
                    "scene_state": _scene(player_x, player_y, [portal]),
                }
            ),
        )
        assert "check" in product.result.visited, product.result.error
        return bool(product.result.ok and product.result.data_outputs["check"]["result"])

    # Corner (220, 220): dx=20, dy=20 -> hypot=28.28 > 24.0 -> MUST FAIL!
    assert _run_condition_check(220.0, 220.0) is False
    # True interior (216, 216): dx=16, dy=16 -> hypot=22.63 <= 24.0 -> MUST PASS!
    assert _run_condition_check(216.0, 216.0) is True


# ---------------------------------------------------------------------------
# Q2: Multi-Frame Target Identity Tracking & Brief Occlusion
# ---------------------------------------------------------------------------


def test_q2_multiframe_moving_target_survives_occlusion_and_rejects_visual_imposter():
    """Temporal tracker preserves moving target identity across 2-frame occlusion and blocks appearance imposters."""
    hist_a = [1.0] + [0.0] * 63
    hist_b = [0.0, 1.0] + [0.0] * 62
    tracker = TemporalSceneStateTracker(
        profile=TemporalSceneStateProfile(
            enabled=True,
            association_distance_px=48.0,
            replacement_distance_px=160.0,
            loss_tolerance_frames=3,
            max_retained_age_ms=1000,
        )
    )
    src = _source_identity()

    # Frame 1 (t=0): target A at (100, 100)
    p1 = tracker.update(
        [{"entity_id": "portal:1", "role": "portal", "position": {"x": 100.0, "y": 100.0}, "confidence": 0.95, "visual_identity": _vis(hist_a)}],
        frame_id="1",
        observed_at_ms=1000,
        source_identity=src,
    )
    track_id_a = p1.current_entities[0]["track_id"]

    # Frame 2 (t=100ms): target A moved to (120, 100) -> vx = 200 px/s
    p2 = tracker.update(
        [{"entity_id": "portal:1", "role": "portal", "position": {"x": 120.0, "y": 100.0}, "confidence": 0.95, "visual_identity": _vis(hist_a)}],
        frame_id="2",
        observed_at_ms=1100,
        source_identity=src,
    )
    assert p2.current_entities[0]["track_id"] == track_id_a
    prev_sel = {
        "track_id": track_id_a,
        "role": "portal",
        "position": {"x": 120.0, "y": 100.0},
        "visual_identity": _vis(hist_a),
        "velocity_px_per_s": {"vx": 200.0, "vy": 0.0},
        "observed_at_ms": 1100,
    }

    # Frame 3 (t=200ms): briefly occluded -> retained in temporarily_lost_tracks with velocity
    p3 = tracker.update([], frame_id="3", observed_at_ms=1200, source_identity=src)
    p3_dict = p3.to_dict()
    assert len(p3_dict["temporarily_lost_tracks"]) == 1
    assert p3_dict["temporarily_lost_tracks"][0]["track_id"] == track_id_a
    assert p3_dict["temporarily_lost_tracks"][0]["velocity_px_per_s"]["vx"] == pytest.approx(200.0)

    scene_occ = _scene(
        50.0,
        100.0,
        [],
        frame_id="3",
        observed_at_ms=1200,
        temp_lost=p3_dict["temporarily_lost_tracks"],
    )
    res_occ = resolve_semantic_navigation_target(
        scene_occ,
        SemanticNavigationTargetQuery.from_dict({"target_role": "portal", "max_occlusion_frames": 3}),
        previous_selection=prev_sel,
    )
    assert not res_occ.ok and res_occ.status == "OCCLUDED_RECONFIRM_REQUIRED"
    assert res_occ.target_state == TARGET_STATE_OCCLUDED
    assert res_occ.search_plan["strategy"] == "REOBSERVE_IN_PLACE"
    assert res_occ.search_plan["predicted_position"]["x"] == pytest.approx(140.0)

    # Frame 4 (t=300ms): visual imposter (hist_b) walks right into A's last seen area (125, 100)
    p4 = tracker.update(
        [{"entity_id": "portal:imposter", "role": "portal", "position": {"x": 125.0, "y": 100.0}, "confidence": 0.96, "visual_identity": _vis(hist_b)}],
        frame_id="4",
        observed_at_ms=1300,
        source_identity=src,
    )
    assert p4.current_entities[0]["track_id"] != track_id_a
    assert any(ev["event"] == "temporal_reassociation_visual_mismatch" for ev in p4.events)
    assert any(t.track_id == track_id_a and t.missing_frames == 2 for t in p4.temporarily_lost_tracks)

    # Frame 5 (t=400ms): real target A reappears along its trajectory at (180, 100)
    # (60px from last position > 48px association_distance, but 0px from velocity prediction 120 + 200*0.3!)
    p5 = tracker.update(
        [{"entity_id": "portal:reappeared", "role": "portal", "position": {"x": 180.0, "y": 100.0}, "confidence": 0.94, "visual_identity": _vis(hist_a)}],
        frame_id="5",
        observed_at_ms=1400,
        source_identity=src,
    )
    assert p5.current_entities[0]["track_id"] == track_id_a
    scene_re = _scene(50.0, 100.0, list(p5.current_entities), frame_id="5", observed_at_ms=1400)
    res_re = resolve_semantic_navigation_target(
        scene_re,
        SemanticNavigationTargetQuery.from_dict({"target_role": "portal", "max_occlusion_frames": 3}),
        previous_selection=prev_sel,
    )
    assert res_re.ok and res_re.status == "RESOLVED"
    assert res_re.target_state == TARGET_STATE_VISIBLE_REACHABLE
    assert res_re.selected["track_id"] == track_id_a


def test_q2_velocity_assisted_reconfirmation_accepts_moving_target_and_rejects_imposter():
    hist_a = [1.0] + [0.0] * 63
    hist_b = [0.0, 1.0] + [0.0] * 62
    prev = {
        "track_id": "trk_moving",
        "role": "portal",
        "position": {"x": 100.0, "y": 100.0},
        "velocity_px_per_s": {"vx": 250.0, "vy": 0.0},
        "observed_at_ms": 1000,
        "visual_identity": _vis(hist_a),
    }
    query = SemanticNavigationTargetQuery.from_dict({
        "target_role": "portal",
        "reconfirm_similarity_min": 0.85,
        "reconfirm_max_displacement_px": 80.0,
    })
    # Reappears 400ms later at (200, 100): raw_disp=100 > 80, but clamped predicted=(180, 100) gives pred_disp=20 <= 80!
    moving_real = _entity("portal:real", "portal", 200.0, 100.0, track="trk_new_id", vis=_vis(hist_a), frame_id="15")
    res_ok = resolve_semantic_navigation_target(_scene(20.0, 100.0, [moving_real], frame_id="15", observed_at_ms=1400), query, previous_selection=prev)
    assert res_ok.ok and res_ok.status == "RESOLVED"

    # Imposter at same predicted location with different visual identity -> rejected!
    moving_imp = _entity("portal:imp", "portal", 200.0, 100.0, track="trk_imp", vis=_vis(hist_b), frame_id="15")
    res_imp = resolve_semantic_navigation_target(_scene(20.0, 100.0, [moving_imp], frame_id="15", observed_at_ms=1400), query, previous_selection=prev)
    assert not res_imp.ok and res_imp.status == "RECONFIRM_IDENTITY_MISMATCH"
    assert res_imp.target_state == TARGET_STATE_INVISIBLE_UNCONFIRMED
    assert res_imp.search_plan["strategy"] == "SEARCH_LAST_KNOWN_SECTOR"


# ---------------------------------------------------------------------------
# Q3: Spatial Relations Built from Observed Evidence
# ---------------------------------------------------------------------------


def test_q3_spatial_relations_bearing_clearance_los_bounds_and_anchor():
    wall = _entity("obstacle:wall", "obstacle", 150.0, 100.0, bbox={"x": 140.0, "y": 70.0, "width": 20.0, "height": 60.0})
    hazard = _entity("hazard:lava", "hazard", 300.0, 220.0, bbox={"x": 280.0, "y": 200.0, "width": 40.0, "height": 40.0})
    gen = _entity("anchor:gen", "generator", 100.0, 260.0)
    crate_blocked = _entity("crate:blocked", "crate", 220.0, 100.0)
    crate_safe = _entity("crate:safe", "crate", 120.0, 250.0)
    crate_oob = _entity("crate:oob", "crate", 620.0, 100.0)
    scene = _scene(80.0, 100.0, [wall, hazard, gen, crate_blocked, crate_safe, crate_oob])

    rel = build_spatial_relations(
        scene,
        avoid_roles=("obstacle", "hazard"),
        walkable_bounds={"x": 0.0, "y": 0.0, "width": 500.0, "height": 400.0},
        anchor_entity=gen,
    )
    assert rel["execution_authority"] is False
    assert rel["player_in_walkable_bounds"] is True
    assert rel["player_nearest_hazard_distance_px"] == pytest.approx(60.0)
    by_id = {item["entity_id"]: item for item in rel["entity_relations"]}
    assert by_id["crate:blocked"]["line_of_sight_clear"] is False
    assert by_id["crate:blocked"]["blocked_by"] == "obstacle:wall"
    assert by_id["crate:blocked"]["cardinal_direction"] == "right"
    assert by_id["crate:oob"]["in_walkable_bounds"] is False
    assert by_id["crate:safe"]["line_of_sight_clear"] is True
    assert by_id["crate:safe"]["in_walkable_bounds"] is True
    assert by_id["crate:safe"]["anchor_relation"]["anchor_entity_id"] == "anchor:gen"
    assert by_id["crate:safe"]["anchor_relation"]["distance_to_anchor_px"] == pytest.approx(22.361, abs=0.01)


# ---------------------------------------------------------------------------
# Q4: Task-Intent Autonomous Target Selection
# ---------------------------------------------------------------------------


def test_q4_safest_reachable_avoids_hazard_adjacent_target():
    hazard = _entity("hazard:fire", "hazard", 190.0, 100.0, bbox={"x": 180.0, "y": 90.0, "width": 20.0, "height": 20.0})
    # Risky crate is closest to player (100px) but only 12px from hazard AABB edge!
    risky = _entity("crate:risky", "crate", 180.0, 122.0)
    # Safe near crate is 170px from player and > 100px from hazard
    safe_near = _entity("crate:safe_near", "crate", 100.0, 270.0)
    # Safe far crate is 260px from player and > 200px from hazard
    safe_far = _entity("crate:safe_far", "crate", 100.0, 360.0)
    scene = _scene(100.0, 100.0, [hazard, risky, safe_near, safe_far])

    # With explicit hazard_safe_distance_px=60: picks NEAREST safe candidate (safe_near, not risky or safe_far)
    res_floor = resolve_semantic_navigation_target(
        scene,
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "crate",
            "selection_rule": "safest_reachable",
            "hazard_safe_distance_px": 60.0,
        }),
    )
    assert res_floor.ok and res_floor.selected["entity_id"] == "crate:safe_near"
    assert res_floor.selection_trace["why_selected"] == "nearest_meeting_hazard_safe_distance:60"

    # With default hazard_safe_distance_px=0: picks maximum hazard clearance (safe_far)
    res_max = resolve_semantic_navigation_target(
        scene,
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "crate",
            "selection_rule": "safest_reachable",
        }),
    )
    assert res_max.ok and res_max.selected["entity_id"] == "crate:safe_far"
    assert res_max.selection_trace["why_selected"] == "maximum_hazard_clearance"


def test_q4_near_anchor_and_preferred_roles_fallback():
    # Near-anchor selects crate closest to generator even when another crate is closer to player
    gen = _entity("gen:main", "generator", 320.0, 220.0)
    crate_near_player = _entity("crate:player_side", "crate", 140.0, 100.0)
    crate_near_gen = _entity("crate:gen_side", "crate", 310.0, 210.0)
    scene = _scene(100.0, 100.0, [gen, crate_near_player, crate_near_gen])

    q_anchor = SemanticNavigationTargetQuery.from_dict({
        "target_role": "crate",
        "selection_rule": "near_anchor",
        "anchor_role": "generator",
    })
    res_anchor = resolve_semantic_navigation_target(scene, q_anchor)
    assert res_anchor.ok and res_anchor.selected["entity_id"] == "crate:gen_side"
    assert res_anchor.selected["anchor_entity_id"] == "gen:main"

    # Missing anchor fails closed with INVISIBLE_UNCONFIRMED + search plan for anchor_role
    res_no_anchor = resolve_semantic_navigation_target(_scene(100.0, 100.0, [crate_near_player, crate_near_gen]), q_anchor)
    assert not res_no_anchor.ok and res_no_anchor.status == "ANCHOR_NOT_OBSERVED"
    assert res_no_anchor.target_state == TARGET_STATE_INVISIBLE_UNCONFIRMED
    assert res_no_anchor.search_plan["target_role"] == "generator"
    assert res_no_anchor.search_plan["execution_authority"] is False

    # Preferred-roles fallback: primary medkit blocked by wall -> falls back to reachable supply_crate
    wall = _entity("wall:1", "obstacle", 150.0, 100.0, bbox={"x": 140.0, "y": 70.0, "width": 20.0, "height": 60.0})
    blocked_medkit = _entity("medkit:blocked", "medkit", 220.0, 100.0)
    fallback_crate = _entity("crate:ok", "supply_crate", 100.0, 220.0)
    res_fb = resolve_semantic_navigation_target(
        _scene(80.0, 100.0, [wall, blocked_medkit, fallback_crate]),
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "medkit",
            "preferred_roles": ["medkit", "supply_crate"],
        }),
    )
    assert res_fb.ok and res_fb.selected["entity_id"] == "crate:ok"
    assert res_fb.selection_trace["fallback_role_used"] is True
    assert res_fb.selection_trace["matched_role"] == "supply_crate"
    assert any(r["entity_id"] == "medkit:blocked" and r["reason"] == "LINE_OF_SIGHT_OBSTRUCTED" for r in res_fb.rejected_candidates)


# ---------------------------------------------------------------------------
# Q5: Target-Lost Active Search & Re-Localization (Read-Only)
# ---------------------------------------------------------------------------


def test_q5_active_search_plans_respect_bounds_and_observed_sectors():
    # Player near left boundary (x=20 inside [0..500, 0..400]), already scanned "right"
    bounds = {"x": 0.0, "y": 0.0, "width": 500.0, "height": 400.0}
    scene_empty = _scene(20.0, 100.0, [])
    res_search = resolve_semantic_navigation_target(
        scene_empty,
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "portal",
            "walkable_bounds": bounds,
            "stop_radius_px": 24.0,
            "observed_sectors": ["right"],
        }),
    )
    assert not res_search.ok and res_search.status == "NO_TARGET_OBSERVED"
    plan = res_search.search_plan
    assert plan["strategy"] == "SEARCH_UNEXPLORED_SECTOR"
    assert plan["execution_authority"] is False and plan["real_input"] is False
    # Left margin is 20 <= 24 (excluded); right already observed (excluded); down has 300px room > up 100px
    assert plan["recommended_direction"] == "down"
    assert plan["unexplored_sectors"] == ["down", "up"]

    # All four sectors observed -> exhausted local sectors, never blindly loops
    res_exhausted = resolve_semantic_navigation_target(
        scene_empty,
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "portal",
            "observed_sectors": ["right", "left", "down", "up"],
        }),
    )
    assert res_exhausted.search_plan["strategy"] == "EXHAUSTED_LOCAL_SECTORS_REOBSERVE"
    assert res_exhausted.search_plan["search_exhausted"] is True
    assert res_exhausted.search_plan["recommended_direction"] == ""


# ---------------------------------------------------------------------------
# Q6: Target State Taxonomy ("Not Seen != Does Not Exist")
# ---------------------------------------------------------------------------


def test_q6_distinguishes_invisible_occluded_unreachable_disappeared_and_completed():
    query = SemanticNavigationTargetQuery.from_dict({
        "target_role": "crate",
        "stop_radius_px": 24.0,
        "arrival_effect_predicate": {"scene_path": "facts.crate_collected", "operator": "eq", "expected": True},
    })
    prev = {"track_id": "trk_crate_1", "role": "crate", "position": {"x": 200.0, "y": 100.0}}

    # 1. Not seen & NO authoritative coverage -> INVISIBLE_UNCONFIRMED (not seen != does not exist!)
    res_unseen = resolve_semantic_navigation_target(_scene(100.0, 100.0, [], facts={"crate_collected": False}), query)
    assert not res_unseen.ok and res_unseen.status == "NO_TARGET_OBSERVED"
    assert res_unseen.target_state == TARGET_STATE_INVISIBLE_UNCONFIRMED
    assert res_unseen.requires_fresh_observation is True
    assert res_unseen.absence_evidence["proven"] is False
    assert res_unseen.absence_evidence["not_seen_proves_absence"] is False
    assert res_unseen.search_plan is not None

    # 2. Previously tracked lost WITHOUT authoritative absence -> STILL INVISIBLE_UNCONFIRMED (search last known!)
    non_auth_cov = [{
        "observer_id": "obs_crate",
        "entity_role": "crate",
        "entity_id": "crate",
        "matched": False,
        "authoritative_absence": False,
        "component_extraction_complete": True,
    }]
    res_unconf = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [], facts={"crate_collected": False}, coverage_records=non_auth_cov),
        query,
        previous_selection=prev,
    )
    assert not res_unconf.ok and res_unconf.status == "NO_TARGET_OBSERVED"
    assert res_unconf.target_state == TARGET_STATE_INVISIBLE_UNCONFIRMED
    assert res_unconf.search_plan["strategy"] == "SEARCH_LAST_KNOWN_SECTOR"
    assert res_unconf.search_plan["recommended_direction"] == "right"

    # 3. Temporarily occluded within tolerance -> OCCLUDED
    res_occ = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [], temp_lost=[{"track_id": "trk_crate_1", "role": "crate", "missing_frames": 1, "position": {"x": 200.0, "y": 100.0}}]),
        query,
        previous_selection=prev,
    )
    assert not res_occ.ok and res_occ.status == "OCCLUDED_RECONFIRM_REQUIRED"
    assert res_occ.target_state == TARGET_STATE_OCCLUDED

    # 4. Visible but blocked -> UNREACHABLE
    wall = _entity("obstacle:wall", "obstacle", 150.0, 100.0, bbox={"x": 140.0, "y": 70.0, "width": 20.0, "height": 60.0})
    crate_vis = _entity("crate:1", "crate", 220.0, 100.0, track="trk_crate_1")
    res_unreach = resolve_semantic_navigation_target(_scene(100.0, 100.0, [wall, crate_vis]), query)
    assert not res_unreach.ok and res_unreach.status == "ALL_TARGETS_UNREACHABLE"
    assert res_unreach.target_state == TARGET_STATE_UNREACHABLE
    assert res_unreach.search_plan is None

    # 5. Previously tracked + authoritative absence + effect NOT satisfied -> DISAPPEARED_CONFIRMED
    auth_cov = [{
        "observer_id": "obs_crate_full",
        "entity_role": "crate",
        "entity_id": "crate",
        "matched": False,
        "authoritative_absence": True,
        "component_extraction_complete": True,
    }]
    res_gone = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [], facts={"crate_collected": False}, coverage_records=auth_cov),
        query,
        previous_selection=prev,
    )
    assert not res_gone.ok and res_gone.status == "TARGET_DISAPPEARED_CONFIRMED"
    assert res_gone.target_state == TARGET_STATE_DISAPPEARED_CONFIRMED
    assert res_gone.requires_fresh_observation is False
    assert res_gone.search_plan is None
    assert res_gone.absence_evidence["proven"] is True

    # 6. Authoritative disappearance + arrival_effect_predicate SATISFIED -> COMPLETED (GOAL_SATISFIED)
    res_done = resolve_semantic_navigation_target(
        _scene(195.0, 100.0, [], facts={"crate_collected": True}, coverage_records=auth_cov),
        query,
        previous_selection=prev,
    )
    assert res_done.ok and res_done.status == "GOAL_SATISFIED"
    assert res_done.target_state == TARGET_STATE_COMPLETED

    # 7. At target spatially, but effect still False -> AT_TARGET_EFFECT_PENDING
    crate_near = _entity("crate:1", "crate", 110.0, 100.0, track="trk_crate_1")
    res_pend = resolve_semantic_navigation_target(
        _scene(100.0, 100.0, [crate_near], facts={"crate_collected": False}),
        query,
    )
    assert not res_pend.ok and res_pend.status == "AT_TARGET_EFFECT_NOT_SATISFIED"
    assert res_pend.target_state == TARGET_STATE_AT_TARGET_EFFECT_PENDING


# ---------------------------------------------------------------------------
# Reactive Reflex Latency Guard (Zero Drag Check)
# ---------------------------------------------------------------------------


def test_q_spatial_cognition_latency_zero_reflex_drag():
    """Full Q3-Q6 spatial resolution on a dense 30-entity + 8-obstacle scene stays well under 5 ms."""
    obstacles = [
        _entity(f"obs:{i}", "obstacle", 120.0 + i * 45.0, 180.0 + (i % 3) * 60.0, bbox={"x": 110.0 + i * 45.0, "y": 170.0 + (i % 3) * 60.0, "width": 20.0, "height": 20.0})
        for i in range(8)
    ]
    targets = [
        _entity(f"crate:{i}", "crate", 140.0 + (i % 6) * 65.0, 80.0 + (i // 6) * 75.0, conf=0.8 + (i % 10) * 0.015)
        for i in range(22)
    ]
    scene = _scene(60.0, 60.0, [*obstacles, *targets])
    query = SemanticNavigationTargetQuery.from_dict({
        "target_role": "crate",
        "selection_rule": "safest_reachable",
        "hazard_safe_distance_px": 45.0,
        "walkable_bounds": {"x": 0.0, "y": 0.0, "width": 600.0, "height": 500.0},
    })

    # Warmup
    res = resolve_semantic_navigation_target(scene, query)
    assert res.ok and res.target_state == TARGET_STATE_VISIBLE_REACHABLE

    samples_ms: list[float] = []
    for _ in range(100):
        t0 = time.perf_counter()
        out = resolve_semantic_navigation_target(scene, query)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
        assert out.ok

    median_ms = statistics.median(samples_ms)
    p95_ms = sorted(samples_ms)[94]
    assert median_ms < 5.0, f"spatial cognition median latency too high: {median_ms:.3f} ms"
    assert p95_ms < 10.0, f"spatial cognition p95 latency too high: {p95_ms:.3f} ms"
