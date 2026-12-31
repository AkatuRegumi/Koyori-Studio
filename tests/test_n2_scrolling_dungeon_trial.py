"""N-2 Saved Blueprint with pixels and isolated keyboard ports."""

from dataclasses import replace
import json
import math
from pathlib import Path
import shutil
import time

import numpy as np
import pytest
from PySide6.QtGui import QImage, QPainter

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.classic_vision_product import ClassicVisionProduct
from automation_studio.services.window_service import RectInfo
from automation_studio.minimap_grid_navigation import parse_minimap_grid_profile, plan_corridor_hold
from automation_studio.strategy_decision_projection import _project_corridor, derive_partitioned_memory_scope_id
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from automation_studio.temporal_scene_state import TemporalSceneStateProfile, TemporalSceneStateTracker
from automation_studio.unified_perception import _component_instances_from_mask
from tests.test_b4_g05_key_press import isolated_inputs
from tests.test_n1_a4_trial_package import TrialPixels
from tests.test_random_target_moveto_acceptance import app
from tests.test_scoped_watcher_handoff import recording_services
from tools.n1_a4_dungeon_host import (
    BADGE_OFFSET, BOSS_ROOM, CORRIDOR_TITLE, CorridorDungeonRound, DungeonWindow, HEIGHT, LOOT_TITLE, SCENE_UNITS_TITLE,
    SCROLLING_TITLE, SPATIAL_ROLES_TITLE, TACTICAL_TITLE, SpatialRolesDungeonRound, TacticalDungeonRound,
    TARGET_RGB, WIDTH, paint_dungeon,
)


REGRESSION_META = {"tiers": ("focused",), "area": "n2_scrolling_dungeon_trial", "serial": True,
                   "parallel_safe": False, "source_chain": True, "writes": ("tmp_path",)}


def run_trial(tmp_path, monkeypatch, *, rounds, memory_path, occlusion_ms=220, wall=False,
              spatial_roles=False, scene_units=False, saved_blueprint=None, tactical=False, combat_only=False,
              corridor=False, heavy_alt=False, variable_doors=False, on_runtime_event=None, loot_trial=False):
    tmp_path.mkdir()
    window = DungeonWindow(2831, tmp_path, scrolling=True, spatial_roles=spatial_roles,
                           scene_units=scene_units, tactical=tactical, combat_only=combat_only,
                           corridor=corridor, heavy_alt=heavy_alt, variable_doors=variable_doors,
                           loot_trial=loot_trial)
    window.world.occlusion_duration_ms = occlusion_ms
    if wall:
        window.world.obstruction = (1180, 0, 1220, window.world.height)
    window.timer.stop()
    pixels = TrialPixels(window)
    service, ports = isolated_inputs(monkeypatch)
    bundle = recording_services(service, pixels)
    rect = RectInfo(0, 0, WIDTH, HEIGHT)
    target = bundle.input_window_service
    target.info = replace(target.info, title=LOOT_TITLE if loot_trial else TACTICAL_TITLE if tactical else CORRIDOR_TITLE if corridor else
                          SCENE_UNITS_TITLE if scene_units else
                          SPATIAL_ROLES_TITLE if spatial_roles else SCROLLING_TITLE,
                          process_executable="python.exe",
                          rect=rect, client_rect=rect)
    repo = DurableStrategyRepository(memory_path)
    owner = CanonicalApplicationRunService(strategy_memory_repository=repo, journal_path=tmp_path / "journal.db")
    asset = ("scene_units_dungeon_trial" if scene_units else
             "n2_spatial_roles_dungeon_trial" if spatial_roles else "n2_scrolling_dungeon_trial")
    ticket = owner.reserve(CanonicalApplicationRunRequest(
        project_path=saved_blueprint or Path("examples") / f"{asset}.blueprint_v2.json",
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP, operator_confirmed_real_input=True,
        emergency_stop_armed=True, human_takeover_priority=True,
        run_timeout_ms=None if corridor else (450000 if spatial_roles else 160000),
        strategy_memory_commit_authorized=True,
    ))
    down, up = ports.keyDown, ports.keyUp

    def on_down(key):
        down(key)
        pixels.key(key, True, time.monotonic())

    def on_up(key):
        up(key)
        pixels.key(key, False, time.monotonic())
        if key == "f8" and len(pixels.completed) == rounds:
            owner.command(ticket.run_id, "stop", reason="isolated acceptance round budget reached")

    ports.keyDown, ports.keyUp = on_down, on_up
    events = []
    recorded = {"orchestrator_stage_strategy_selected", "default_handoff_release", "controller_task_finished"}

    def record_event(event):
        if event["event"] in recorded:
            events.append(event)
        if on_runtime_event is not None:
            on_runtime_event(event, window.world)

    try:
        outcome = owner.execute(
            ticket, services=bundle, runtime_event_callback=record_event,
        )
    finally:
        owner.close_task_journal()
        window.close()

    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner, outcome.receipt.error
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] and not ports.held
    if (scene_units or corridor) and window.world.room == BOSS_ROOM and window.world.clear_at is not None:
        pixels.completed.append(window.world)
    return outcome, pixels.completed, events


def assert_completed_trial(outcome, worlds, rounds):
    assert outcome.receipt.run_state == "stopped", outcome.receipt.error + "\n" + (
        "\n".join(outcome.result.log_lines[-65:]) if outcome.result else "")
    assert outcome.result.visited.count("same_room") == rounds * 4
    assert len(worlds) == rounds
    for world in worlds:
        assert [item["room"] for item in world.room_history] == [[2, 0], [1, 0], [1, 1], [0, 1], [0, 2]]
        assert world.clear_at is not None and not world.cooldown_violations and not world.held
        assert world.transition_count == 4 and world.occlusions
    assert all(not world.report()["input_release_state"]["unconfirmed"] for world in worlds)
    assert worlds[0].obstacle_bumps > 0


def test_scrolling_saved_blueprint_searches_tracks_crosses_and_verifies_boss(app, tmp_path, monkeypatch):
    memory_path = tmp_path / "memory.json"
    outcome, worlds, events = run_trial(tmp_path / "calibrate", monkeypatch, rounds=4, memory_path=memory_path)
    assert_completed_trial(outcome, worlds, 4)
    assert len({world.speed_x for world in worlds}) == 2
    releases = [e for e in events if e["event"] == "default_handoff_release" and e["node_id"].startswith("scout_")]
    moves = [e for e in events if e["event"] == "controller_task_finished" and e["node_id"] == "move"]
    assert len(releases) == len(moves) >= 16
    assert all(release["handoff"]["release_confirmed"] and events.index(release) < events.index(move)
               for release, move in zip(releases, moves))
    assert any(try_["ok"] for move in moves for try_ in move["controller_result"]["recovery_records"])
    assert any(record["outcome"] == "recovered" for move in moves
               for record in move["controller_result"]["reacquisition_records"])
    camera_progress = False
    for move in moves:
        for receipt in move["controller_result"]["receipts"]:
            pulse = receipt["payload"].get("semantic_action_result", {})
            before, after = pulse.get("before_scene", {}), pulse.get("after_scene", {})
            if receipt["status"] != "SUCCEEDED" or not before or not after:
                continue
            start = before["navigation"]
            end = after["navigation"]
            if (before["player"].get("position") == after["player"].get("position")
                    and math.hypot(start["delta_x"], start["delta_y"]) > math.hypot(end["delta_x"], end["delta_y"]) + 1):
                camera_progress = True
                break
    assert camera_progress
    search_episodes = [
        ep for ep in outcome.result.orchestrator_episode_results
        if ep["episode_kind"] == "stage_cycle" and ep["stage_id"].startswith("search_")
    ]
    verified = [ep for ep in search_episodes if ep["verdict"] == "VERIFIED"]
    assert len(verified) == 16, [
        (ep["episode_kind"], ep["stage_id"], ep["verdict"], ep["reason"])
        for ep in outcome.result.orchestrator_episode_results
    ]
    assert all(ep["input_clean"] and ep["before_frame_id"] != ep["after_frame_id"] for ep in verified)
    assert {ep["strategy_id"] for ep in verified} == {"direct_hold", "tap_then_hold"}
    assert all(ep["checkpoint_commit_receipt"]["committed"] for ep in verified)
    persisted = DurableStrategyRepository(memory_path).load().state
    assert persisted["revision"] == 20
    up_performance = {
        item["strategy_id"]: item for item in persisted["performance"]
        if item["strategy_set_revision"] == "n2-search-up:v1"
    }
    assert all(item["verified_successes"] >= 2 for item in up_performance.values())
    assert up_performance["direct_hold"]["success_p50_duration_ms"] < up_performance["tap_then_hold"]["success_p50_duration_ms"]
    restart, cold_worlds, cold_events = run_trial(tmp_path / "restart", monkeypatch, rounds=1, memory_path=memory_path)
    assert_completed_trial(restart, cold_worlds, 1)
    assert restart.run_id != outcome.run_id
    cold = [e for e in cold_events if e["event"] == "orchestrator_stage_strategy_selected"]
    assert cold[0]["strategy_id"] == "direct_hold"
    assert cold[0]["calibration_deficit"] == 0 and cold[0]["strategy_snapshot_revision"] == 20
    assert cold[-1]["strategy_id"] == "burst_cd_priority" and cold[-1]["calibration_deficit"] == 0
    assert DurableStrategyRepository(memory_path).load().state["revision"] == 25


def test_target_loss_releases_and_restarts_search_under_same_run(app, tmp_path, monkeypatch):
    memory_path = tmp_path / "memory.json"
    outcome, worlds, events = run_trial(
        tmp_path / "reacquisition_timeout", monkeypatch, rounds=1,
        memory_path=memory_path, occlusion_ms=1050,
    )
    assert_completed_trial(outcome, worlds, 1)
    lost = next(event for event in events if event.get("outcome") == "target_lost")
    assert lost["controller_result"]["input_clean"] is True
    assert "scout_up_retry" in outcome.result.visited
    retry = next(
        episode for episode in outcome.result.orchestrator_episode_results
        if episode.get("settled_by_return_node") == "scout_up_retry"
    )
    assert retry["verdict"] == "UNKNOWN" and not retry["learnable_eligible"]
    assert DurableStrategyRepository(memory_path).load().state["revision"] == 5


def test_static_target_velocity_samples_use_real_pulse_intervals_and_scroll(app, tmp_path, monkeypatch):
    source = Path("examples/n2_scrolling_dungeon_trial.blueprint_v2.json")
    graph = json.loads(source.read_text(encoding="utf-8"))
    move = next(node for node in graph["nodes"] if node["id"] == "move")
    move["params"]["calibrate_stationary_target_velocity"] = True
    saved = tmp_path / source.name
    saved.write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(source.parent / "n2_scrolling_targets", tmp_path / "n2_scrolling_targets")

    outcome, worlds, events = run_trial(
        tmp_path / "velocity", monkeypatch, rounds=1,
        memory_path=tmp_path / "strategy.json", saved_blueprint=saved,
    )
    assert_completed_trial(outcome, worlds, 1)
    axes = {"x": set(), "y": set()}
    camera_samples = False
    for event in events:
        if event["event"] != "controller_task_finished" or event["node_id"] != "move":
            continue
        result = event["controller_result"]
        receipts = {receipt["dispatch_id"]: receipt for receipt in result["receipts"]}
        for axis, estimate in result["velocity_calibration"]["axes"].items():
            assert len(estimate["samples"]) <= 5
            if estimate["velocity_px_per_s"] is not None:
                assert len(estimate["samples"]) >= 3
                axes[axis].add(estimate["velocity_px_per_s"])
            for sample in estimate["samples"]:
                assert sample["velocity_px_per_s"] == pytest.approx(
                    1000 * abs(sample["displacement_px"]) / sample["hold_ms"]
                )
                assert sample["before_frame_id"] != sample["after_frame_id"]
                pulse = receipts[sample["dispatch_id"]]["payload"]["semantic_action_result"]
                assert pulse["causal_verification"]["admissible"]
                before, after = pulse["before_scene"], pulse["after_scene"]
                if before["player"]["position"][axis] == after["player"]["position"][axis]:
                    camera_samples = True
    assert camera_samples
    assert all(axes.values())


def test_corridor_host_layouts_partition_existing_stage_strategy(app, tmp_path, monkeypatch):
    saved = Path("examples/n4_corridor_layout_trial.blueprint_v2.json")
    graph = json.loads(saved.read_text(encoding="utf-8"))
    grid = next(resource["value"] for resource in graph["resources"]
                if resource["resource_type"] == "minimap_grid_profile")
    profile = parse_minimap_grid_profile(grid)
    memory = tmp_path / "strategy.json"
    watch_nodes = {watcher["watch_node"] for watcher in graph["watchers"] if watcher["id"].startswith("scout_")}
    handoff_open = False
    watcher_capture_modes = {"search": set(), "rearm": set()}
    confirmation_modes = []
    capture = ClassicVisionProduct._capture

    def record_handoff(event, _world):
        nonlocal handoff_open
        if event["node_id"].startswith("scout_"):
            if event["event"] == "default_handoff_release" and event["outcome"] == "released":
                handoff_open = True
            elif event["event"] == "default_handoff_return":
                handoff_open = False

    def record_capture(product, node, plan, *, cycle_id=None, **kwargs):
        if cycle_id is not None and node.id in watch_nodes:
            watcher_capture_modes["rearm" if handoff_open else "search"].add(bool(node.params.get("_corridor_watch")))
        if node.id == "confirm":
            confirmation_modes.append(bool(node.params.get("require_fresh_frame")))
        return capture(product, node, plan, cycle_id=cycle_id, **kwargs)

    monkeypatch.setattr(ClassicVisionProduct, "_capture", record_capture)
    outcome, worlds, events = run_trial(
        tmp_path / "two_layouts", monkeypatch, rounds=2, memory_path=memory, saved_blueprint=saved, corridor=True,
        on_runtime_event=record_handoff,
    )
    assert outcome.receipt.run_state == "stopped", outcome.receipt.error + "\n" + "\n".join(outcome.result.log_lines[-40:])
    assert len(worlds) == 2 and {world.layout_label for world in worlds} == {"layout_A", "layout_B"}
    assert all(world.clear_at is not None and not world.held and not world.unconfirmed for world in worlds)
    assert outcome.result.visited.count("same_room") == 8
    assert outcome.result.run_control["run_timeout_ms"] == 360_000
    assert outcome.service_diagnostics["supervised_desktop_io"]["max_total_duration_ms"] == 360_000
    assert any("[BOUNDED_CYCLE_GATE] nav_gate" in line and "/350000" in line for line in outcome.result.log_lines)
    assert watcher_capture_modes == {"search": {True}, "rearm": {False}}
    assert confirmation_modes == [True] * 8
    for world in worlds:
        first_hop = [1, 0] if world.layout_label == "layout_A" else [2, 1]
        assert [row["room"] for row in world.room_history] == [[2, 0], first_hop, [1, 1], [0, 1], [0, 2]]

    scopes = {str(event["memory_scope_id"]) for event in events
              if event["event"] == "orchestrator_stage_strategy_selected" and "scout" in event["node_id"]}
    assert len(scopes) == 8
    for variant in profile["layout_variants"]:
        assert sum(f"layout_id={variant['layout_id']}" in scope for scope in scopes) == 4
    snapshot = DurableStrategyRepository(memory).load().state
    assert snapshot["revision"] == 10
    performance = snapshot["performance"]
    assert scopes <= {row["memory_scope_id"] for row in performance}
    samples = [sample for row in performance for sample in row.get("corridor_samples", [])]
    assert len(samples) == 8
    assert all(sample["evidence_ref"] and len(set(sample["frame_ids"])) == 3 for sample in samples)
    assert all(sample["scene_id"] == "corridor_dungeon" and "role_slot" not in sample for sample in samples)

    first_layout = CorridorDungeonRound(seed=2831, number=1, now=10)
    same_layout = CorridorDungeonRound(seed=2833, number=3, now=10, heavy_alt=True)
    assert same_layout.layout_label == worlds[0].layout_label and same_layout.speed_x == 165
    assert same_layout.door_geometries() == first_layout.door_geometries()
    variable_a = CorridorDungeonRound(seed=2831, number=1, now=10, variable_doors=True)
    variable_b = CorridorDungeonRound(seed=2833, number=3, now=10, variable_doors=True)
    assert variable_a.layout_label == variable_b.layout_label
    assert variable_a.door_geometries() != variable_b.door_geometries()


def test_ux1_loot_blueprint_clears_picks_and_skips_empty_rooms(app, tmp_path, monkeypatch):
    outcome, worlds, _ = run_trial(
        tmp_path / "loot", monkeypatch, rounds=1, memory_path=tmp_path / "strategy.json",
        saved_blueprint=Path("examples/ux1_corridor_loot_trial.blueprint_v2.json"), corridor=True, loot_trial=True,
    )
    tail = "\n".join(outcome.result.log_lines[-35:]) if outcome.result else ""
    assert outcome.receipt.run_state == "completed", f"{outcome.receipt.error}\n{tail}"
    [world] = worlds
    assert [row["room"] for row in world.room_history] == [[2, 0], [2, 1], [1, 1], [0, 1], [0, 2]]
    assert [row["room"] for row in world.room_clears] == [[2, 0], [2, 1], [1, 1], [0, 1]]
    pickups = {tuple(row["room"]): row["at_ms"] for row in world.loot_pickups}
    assert set(pickups) == {(2, 0), (1, 1)}
    for index, row in enumerate(world.room_clears):
        departure = world.room_history[index + 1]["at_ms"]
        pickup = pickups.get(tuple(row["room"]))
        assert row["cleared_at_ms"] < departure
        if pickup is not None:
            assert row["cleared_at_ms"] < pickup < departure
    trace = outcome.result.trace
    empty = [index for index, row in enumerate(trace) if row.node_id == "visible_loot" and row.outcome == "false"]
    assert len(empty) == 5 and all(trace[index + 1].node_id == "route" for index in empty)
    assert outcome.result.orchestrator_episode_summary["verified_count"] == 5
    assert world.clear_at is not None and not world.cooldown_violations and not world.held and not world.unconfirmed


def test_corridor_promotion_spread_demotes_and_uses_the_current_axis_speed():
    partition = {"scene_id": "scene", "layout_id": "layout.a", "room_cell": "r1_c1", "next_direction": "up"}
    scope, complete = derive_partitioned_memory_scope_id("dungeon", list(partition), partition)
    assert complete
    row = {"memory_scope_id": scope, "strategy_set_revision": "rev1"}

    def project(points, blocked_at=0):
        record = {
            **row, "corridor_blocked_at_ns": blocked_at,
            "corridor_samples": [
                {"evidence_ref": f"evidence:{index}", "completed_at_ns": index, "displacement_px": point}
                for index, point in enumerate(points, start=1)
            ],
        }
        return _project_corridor([record], scope=scope, strategy_set_revision="rev1", max_spread_px=80)

    stable = project([(15, -410), (20, -420), (17, -408)])
    assert stable["promoted"] and stable["displacement_px"] == [17.0, -410.0]
    assert project([(15, -410), (20, -420), (127, -408)])["reason"] == "corridor_spread_exceeded"
    assert project([(15, -410), (20, -420), (17, -408)], blocked_at=3)["reason"] == "corridor_demoted_after_stall"
    route = {
        "layout_id": partition["layout_id"], "current_cell_id": partition["room_cell"], "next_direction": "up",
        "current_cell": [1, 1], "next_cell": [0, 1], "corridor_relative_position_px": [1, 2],
    }
    scout = plan_corridor_hold(route, stable, partition, {"y": [309, 310, 311]}, ("move_up",), 5000)
    slow = plan_corridor_hold(route, stable, partition, {"y": [129, 130, 131]}, ("move_up",), 5000)
    assert scout["hold_ms"] == 1163 and slow["hold_ms"] == 2775
    assert plan_corridor_hold(route, stable, partition, {"y": [129, 130]}, ("move_up",), 5000) is None
    assert plan_corridor_hold(
        {**route, "layout_id": "layout.b"}, stable, partition, {"y": [129, 130, 131]}, ("move_up",), 5000,
    ) is None


def test_impassable_obstacle_ends_bounded_recovery_and_releases(app, tmp_path, monkeypatch):
    memory_path = tmp_path / "memory.json"
    outcome, worlds, events = run_trial(
        tmp_path / "impassable", monkeypatch, rounds=1, memory_path=memory_path, wall=True,
    )
    assert outcome.receipt.run_state == "failed" and not worlds
    assert outcome.result.visited.count("same_room") == 1
    moves = [event for event in events if event["event"] == "controller_task_finished"]
    blocked = moves[-1]["controller_result"]
    assert blocked["input_clean"] and blocked["recovery_attempt_count"] == 3
    assert not blocked["ok"] and DurableStrategyRepository(memory_path).load().state["revision"] == 1


@pytest.mark.parametrize("actual_room", [(0, 1), (2, 1)], ids=["expected_room", "off_route_room"])
def test_corridor_confirms_early_crossing_after_identity_loss(app, tmp_path, monkeypatch, actual_room):
    crossing = []
    delayed = []
    capture = TrialPixels.capture_frame

    def first_usable_frame(pixels, **kwargs):
        world = pixels.widget.world
        if crossing and world is crossing[0] and len(world.room_history) == 4 and not delayed:
            # Reproduce the visible post-transition frame after the old tracks age out.
            delayed.append(True)
            time.sleep(0.8)
        return capture(pixels, **kwargs)

    monkeypatch.setattr(TrialPixels, "capture_frame", first_usable_frame)

    def arrange_early_crossing(event, world):
        if (crossing or world.room != (1, 1) or event["event"] != "default_handoff_release"
                or event["node_id"] != "scout_up_handoff"):
            return
        assert not world.held
        crossing.append(world)
        _, marker, _, _ = world.door_geometries()["up"]
        world.player_x, world.player_y = marker[0] + 19, marker[1] - 7
        destination = world.doorway_destination

        def doorway_destination(direction):
            if world.room == (1, 1) and direction == "up":
                return actual_room
            return destination(direction)

        monkeypatch.setattr(world, "doorway_destination", doorway_destination)

    outcome, worlds, events = run_trial(
        tmp_path / "corridor", monkeypatch, rounds=1, memory_path=tmp_path / "memory.json",
        saved_blueprint=Path("examples/n4_corridor_layout_trial.blueprint_v2.json"), corridor=True,
        occlusion_ms=0, on_runtime_event=arrange_early_crossing,
    )
    assert crossing
    assert delayed
    assert crossing[0].room_history[3]["room"] == list(actual_room)
    moves = [event for event in events if event["event"] == "controller_task_finished" and event["node_id"] == "move"]
    lost = next((event["controller_result"] for event in moves if event["outcome"] == "identity_lost_released"), None)
    assert lost, [(event["outcome"], event["detail"], event["controller_result"].get("start_distance"))
                  for event in moves]
    assert lost["reason"] == "NAVIGATION_REACQUISITION_IDENTITY_LOST"
    assert lost["input_clean"]
    assert [(row["phase"], row["physical_key"], row["ok"])
            for row in lost["receipts"][0]["payload"]["input_receipts"]] == [
        ("key_down", "a", True), ("key_up", "a", True),
    ]
    visited = outcome.result.visited
    confirm = next(index for index in range(2, len(visited))
                   if visited[index - 2:index + 1] == ["move", "after_door", "confirm"])
    assert "same_room" in visited[confirm:]
    if actual_room == (0, 1):
        assert outcome.receipt.run_state == "stopped" and len(worlds) == 1
        assert worlds[0].clear_at is not None
    else:
        assert outcome.receipt.run_state == "failed" and not worlds
        assert visited[confirm:] == ["confirm", "actual", "same_room", "room_gate", "wrong_room"]
        assert "N1_ROOM_TRANSITION_EXPECTATION_MISMATCH" in outcome.receipt.error


def test_identical_doors_and_role_partition_converge_then_restore(app, tmp_path, monkeypatch):
    path = tmp_path / "roles.json"
    outcome, worlds, events = run_trial(
        tmp_path / "role_calibration", monkeypatch, rounds=8, memory_path=path, spatial_roles=True,
    )
    observation = outcome.result.data_outputs.get("observe", {}).get("scene_state", {}) if outcome.result else {}
    assert outcome.receipt.run_state == "stopped", outcome.receipt.error + "\n" + (
        "\n".join(outcome.result.log_lines[-40:]) if outcome.result else "") + "\n" + repr({
            "positions": [(entity["role"], entity["position"]) for entity in observation.get("entities", [])],
            "navigation": observation.get("navigation"),
        })
    stages = outcome.result.orchestrator_episode_summary["by_stage"]
    assert len(worlds) == 8 and stages["search_up"]["VERIFIED"] == stages["search_right"]["VERIFIED"] == 16
    assert all(world.clear_at is not None and not world.held and not world.cooldown_violations for world in worlds)
    assert all([item["room"] for item in world.room_history] == [[2, 0], [1, 0], [1, 1], [0, 1], [0, 2]]
               for world in worlds)
    assert any(world.sprints for world in worlds if world.role_slot == "vanguard")
    moves = [event["controller_result"] for event in events if event["event"] == "controller_task_finished"
             and event["node_id"] == "move"]
    assert any(
        len([item for item in scene.get("entities", []) if item["role"] == "target"]) > 1
        for move in moves for receipt in move["receipts"]
        for scene in [receipt["payload"].get("semantic_action_result", {}).get("before_scene", {})]
    )
    state = DurableStrategyRepository(path).load().state
    assert state["revision"] == 40
    expected = {
        "scout": {"a4-pool:v1": "burst_cd_priority", "n2-search-up:v1": "direct_hold", "n2-search-right:v1": "direct_hold"},
        "vanguard": {"a4-pool:v1": "poke_small_skills", "n2-search-up:v1": "tap_then_hold", "n2-search-right:v1": "tap_then_hold"},
    }
    for role, strategy_sets in expected.items():
        scope, complete = derive_partitioned_memory_scope_id(
            "n2_spatial_roles_dungeon_v1", ["scene_id", "role_slot"], {"scene_id": "scrolling_dungeon", "role_slot": role}
        )
        assert complete
        for revision, winner in strategy_sets.items():
            rows = [row for row in state["performance"] if row["memory_scope_id"] == scope
                    and row["strategy_set_revision"] == revision]
            assert len(rows) == 2 and all(row["verified_successes"] >= 2 for row in rows), (role, revision, rows)
            assert min(rows, key=lambda row: row["success_p50_duration_ms"])["strategy_id"] == winner, (role, revision, rows)
    cold, cold_worlds, chosen = run_trial(
        tmp_path / "role_restart", monkeypatch, rounds=2, memory_path=path, spatial_roles=True,
    )
    assert cold.run_id != outcome.run_id and cold.receipt.run_state == "stopped", cold.receipt.error
    assert len(cold_worlds) == 2 and all(world.clear_at is not None for world in cold_worlds)
    selections = [event for event in chosen if event["event"] == "orchestrator_stage_strategy_selected"]
    assert selections[0]["strategy_snapshot_revision"] == 40
    for role, round_selections in zip(expected, (selections[:5], selections[5:])):
        assert len(round_selections) == 5 and all(event["calibration_deficit"] == 0 for event in round_selections)
        assert [event["strategy_id"] for event in round_selections] == [
            expected[role][revision] for revision in
            ("n2-search-up:v1", "n2-search-right:v1", "n2-search-up:v1", "n2-search-right:v1", "a4-pool:v1")
        ]
    assert DurableStrategyRepository(path).load().state["revision"] == 50


def test_directional_selection_keeps_lost_track_and_rejects_same_sector_tie():
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(enabled=True))
    identity = {"materialization_id": "viewport", "coordinate_space": "window_client",
                **{f"{k}_generation": 1 for k in ("source", "backend", "device", "window")}}

    def point(role, x, y, confidence):
        return {"role": role, "position": {"x": x, "y": y}, "coordinate_space": "window_client",
                "source_identity_scope": "frame", "confidence": confidence}

    player = point("player", 200, 200, 1.0)
    entry = point("target", 214, 233, 0.99)
    ahead = point("target", 205, 175, 0.6)
    side = point("target", 270, 205, 0.9)

    def observe(frame, candidates, scope="route-1"):
        return tracker.commit(tracker.plan(
            [player, *candidates], frame_id=str(frame), observed_at_ms=frame * 30,
            source_identity=identity, target_direction="up", target_selection_scope=scope,
        )).role_selections["target"]

    first = observe(1, [entry, side, ahead])
    assert first["visible"] and first["direction"] == "up"
    hidden = observe(2, [entry, side])
    assert hidden["track_id"] == first["track_id"] and not hidden["visible"]
    nearby = point("target", 206, 170, 0.65)
    competing = point("target", 220, 140, 0.99)
    ambiguous = observe(3, [entry, nearby, competing])
    assert ambiguous["track_id"] == first["track_id"] and not ambiguous["visible"]
    recovered = observe(4, [entry, nearby, side])
    assert recovered["track_id"] == first["track_id"] and recovered["visible"]
    tie = observe(5, [entry, ahead, competing], scope="route-2")
    assert not tie["track_id"] and not tie["visible"]
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(enabled=True))
    near_entry = point("target", 205, 207, 0.99)
    fresh_lock = observe(6, [ahead], scope="route-3")
    first_missed_frame = observe(7, [near_entry], scope="route-3")
    assert first_missed_frame["track_id"] == fresh_lock["track_id"] and not first_missed_frame["visible"]


def test_vanguard_short_tracking_pulse_cannot_arm_sprint():
    world = SpatialRolesDungeonRound(seed=2832, number=2, now=100)
    world.key("w", True, 100.1)
    world.key("w", False, 100.175)
    world.key("w", True, 101.125)
    assert not world.sprints
    world.key("w", False, 101.2)
    world.key("d", True, 102)
    world.key("d", False, 102.21)
    world.key("d", True, 103.16)
    assert [entry["key"] for entry in world.sprints] == ["d"]


def test_player_badge_leaves_the_upward_candidate_observable(app):
    world = SpatialRolesDungeonRound(seed=2836, number=6, now=100)
    _, marker, _, _ = world.door_geometries()["up"]
    world.player_x, world.player_y = marker[0], marker[1] + BADGE_OFFSET
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB888)
    painter = QPainter(image)
    paint_dungeon(painter, world)
    painter.end()
    view_x, view_y = world.viewport_origin()
    x, y = marker[0] - view_x, marker[1] - view_y
    marker_pixels = sum(
        image.pixelColor(px, py).getRgb()[:3] == TARGET_RGB
        for px in range(x - 10, x + 10) for py in range(y - 10, y + 10)
    )
    assert marker_pixels >= 210
    assert image.pixelColor(x, y).getRgb()[:3] == (235, 40, 210)


def test_tactical_badge_keeps_player_and_door_observable_after_occlusion(app):
    world = TacticalDungeonRound(seed=2831, number=1, now=100)
    world.room, world.clear_at = (1, 1), 100
    _, (mx, my), _, _ = world.door_geometries()["up"]
    # A real stopping pose from the scrolling trial. Stay still across the blackout.
    world.player_x, world.player_y = mx + 7, my + 75
    world.advance(101)
    assert world.occlusion_until > 101
    graph = json.loads(Path("examples/scene_units_tactical_trial.blueprint_v2.json").read_text(encoding="utf-8"))
    config = {item["id"]: item["value"] for item in graph["resources"]}
    anchor = config["character"]
    template = QImage(str(Path("examples") / config["exit_png"]["path"])).convertToFormat(QImage.Format.Format_RGB888)
    ox, oy = world.viewport_origin()
    for now, visible in [(101, False), (world.occlusion_until + .01, True)]:
        world.advance(now)
        image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB888)
        painter = QPainter(image)
        paint_dungeon(painter, world)
        painter.end()
        assert (image.copy(mx - ox - 10, my - oy - 10, 20, 20) == template) is visible
        x = world.player_x - ox - anchor.get("offset_x", 0)
        y = world.player_y - oy - anchor["offset_y"]
        assert image.pixelColor(round(x), round(y)).getRgb()[:3] == (235, 40, 210)


@pytest.mark.parametrize("dx,dy", [(4, -70), (0, -72)], ids=["windows_pose", "badge_centered_on_marker"])
def test_corridor_badge_and_north_door_survive_overlap(app, dx, dy):
    world = CorridorDungeonRound(seed=2831, number=1, now=100)
    world.room = (2, 1)
    _, marker, _, _ = world.door_geometries()["up"]
    world.player_x, world.player_y = marker[0] - dx, marker[1] - dy
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB888)
    painter = QPainter(image)
    paint_dungeon(painter, world)
    painter.end()
    rows = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(HEIGHT, image.bytesPerLine())
    rgb = rows[:, :WIDTH * 3].reshape(HEIGHT, WIDTH, 3).astype(np.int16)
    graph = json.loads(Path("examples/n4_corridor_layout_trial.blueprint_v2.json").read_text(encoding="utf-8"))
    observe = next(node for node in graph["nodes"] if node["id"] == "observe")
    for observer in observe["params"]["perception_profile"]["observers"]:
        params = observer["params"]
        color = np.array(params["target_rgb"])
        mask = (np.abs(rgb - color) <= params["tolerance"]).all(axis=2)
        instances, complete, _ = _component_instances_from_mask(
            mask, min_pixels=params["component_min_pixels"], max_instances=8, connectivity=8,
        )
        assert complete and len(instances) == 1, observer["observer_id"]


@pytest.mark.parametrize("g3", [False, True])
def test_scene_units_dungeon_clears_rooms_before_opening_doors(app, tmp_path, monkeypatch, g3):
    outcome, worlds, events = run_trial(
        tmp_path / "scene_units", monkeypatch, rounds=2, memory_path=tmp_path / "isolated-memory.json",
        scene_units=True,
        saved_blueprint=Path("examples/scene_units_g3_trial.blueprint_v2.json") if g3 else None,
    )
    assert outcome.receipt.run_state == "completed", outcome.receipt.error + "\n" + (
        "\n".join(outcome.result.log_lines[-45:]) if outcome.result else "")
    assert [world.role_slot for world in worlds] == ["scout", "vanguard"]
    for world in worlds:
        assert [entry["room"] for entry in world.room_clears] == [[2, 0], [1, 0], [1, 1], [0, 1]]
        assert world.transition_count == 4 and world.room == BOSS_ROOM and world.clear_at is not None
        assert all(cleared["cleared_at_ms"] < entered["at_ms"]
                   for cleared, entered in zip(world.room_clears, world.room_history[1:]))
        assert not world.held and not world.unconfirmed and not world.cooldown_violations
    assert outcome.result.orchestrator_episode_summary["verified_count"] == 10
    if g3:
        selections = [event for event in events if event["event"] == "orchestrator_stage_strategy_selected"]
        assert {event["strategy_id"] for event in selections} == {"conservative_hold", "equal_weights"}
        assert all(event["calibration_deficit"] > 0 for event in selections)
        weights = [event["action_pool_params"]["weight_overrides"] for event in selections if event["action_pool_params"]]
        assert len(weights) == 2 and all(set(row.values()) == {10} for row in weights)
        assert outcome.result.orchestrator_episode_summary["committed_count"] == 10


def test_tactical_host_uses_cast_time_alignment_range_and_facing():
    trial = TacticalDungeonRound(seed=2831, number=1, now=100)
    trial.room = BOSS_ROOM
    x, y = trial.combat_center
    cases = [(x-110, y, -1, "facing"), (x-110, y+40, 1, "y_alignment"),
             (x-40, y, 1, "x_range"), (x-110, y, 1, "hit")]
    for i, (px, py, facing, reason) in enumerate(cases, 1):
        when = 100 + 2*i
        trial.player_x, trial.player_y, trial.facing_x = px, py, facing
        trial.key("6", True, when)
        trial.key("6", False, when+.01)
        assert trial.skill_events[-1]["hit_projection"] == reason
        # Moving after key-down must not retroactively change cast geometry.
        trial.player_y += 80
        trial.advance(when+.5)
        assert (trial.skill_events[-1]["damage"] > 0) == (reason == "hit")


def test_tactical_saved_blueprint_clears_dungeon_with_spatial_skill_pool(app, tmp_path, monkeypatch):
    outcome, worlds, _ = run_trial(
        tmp_path / "tactical", monkeypatch, rounds=2, memory_path=tmp_path / "strategy.json",
        scene_units=True, tactical=True,
        saved_blueprint=Path("examples/scene_units_tactical_trial.blueprint_v2.json"),
    )
    assert outcome.receipt.run_state == "completed", outcome.receipt.error + "\n" + "\n".join(outcome.result.log_lines[-35:])
    assert [world.role_slot for world in worlds] == ["scout", "vanguard"]
    assert all(len(world.room_clears) == 4 and world.clear_at is not None for world in worlds)
    assert all(not world.held and not world.unconfirmed and not world.cooldown_violations for world in worlds)
    for world in worlds:
        casts = [event for event in world.skill_events if event["event"] == "cast"]
        assert casts and any(event["hit_projection"] == "hit" for event in casts)
        assert not any(event["hit_projection"] in {"facing", "y_alignment"} for event in casts)
