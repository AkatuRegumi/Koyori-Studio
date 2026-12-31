from dataclasses import replace
from threading import Event, Thread, Timer
import time

import pytest
from PIL import Image, ImageDraw

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP, CanonicalApplicationRunRequest,
)
from automation_studio.minimap_grid_navigation import (
    classify_minimap_grid_on_frame, parse_minimap_grid_profile, plan_minimap_route,
)
from automation_studio.replay_capture_provider import run_blueprint_replay
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.diagnostics import RuntimePlanCompileError
from automation_studio.temporal_scene_state import (
    TemporalSceneStateProfile, TemporalSceneStateTracker, directional_target_candidates,
)
from tests.support.observation_fixtures import _source_id
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_n1_minimap_multiroom_navigation import _minimap_profile_value
from tests.test_random_target_moveto_acceptance import PaintedProduct, app  # noqa: F401
from tools.random_target_tracking_host import PLAYER_RGB, TARGET_RGB, PlanarWorld


def test_down_sector_rejects_the_recorded_side_door():
    player = {"x": 450.0, "y": 565.0}
    side = {"x": 35.5, "y": 653.0}
    oblique = {"x": 570.0, "y": 650.0}
    center = {"x": 452.0, "y": 630.0}

    def select(*targets):
        return directional_target_candidates(targets, player, "down", position_of=lambda point: point)

    assert select(side) == []
    assert select(side, oblique) == [oblique]
    assert select(side, oblique, center) == [center]
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(enabled=True))
    projection = tracker.plan([
        {"role": "player", "position": player, "entity_id": "avatar"},
        {"role": "door", "position": side, "entity_id": "side"},
    ], frame_id="1", observed_at_ms=1, source_identity=_source_id(),
       target_direction="down", target_entity_role="door", target_selection_scope="room").projection
    assert not projection.role_selections["door"]["visible"]


def test_nearest_ties_use_confidence_and_only_reselect_on_new_invocation():
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(enabled=True))

    def entity(role, name, x, y, confidence):
        return dict(role=role, entity_id=name, position={"x": x, "y": y}, confidence=confidence)

    left = entity("loot", "left", 100, 200, .8)
    right = entity("loot", "right", 300, 200, .9)
    low = entity("loot", "low", 200, 300, .9)

    def select(frame, x, scope):
        plan = tracker.plan([entity("player", "avatar", x, 200, .9), left, right, low],
                            frame_id=str(frame), observed_at_ms=frame * 100, source_identity=_source_id(),
                            target_entity_role="loot", target_selection_scope=scope, entity_selector="nearest_to_player")
        return tracker.commit(plan).role_selections["loot"]

    first = select(1, 200, "first")
    assert first["source_entity_id"] == "low"
    assert select(2, 120, "first")["track_id"] == first["track_id"]
    assert select(3, 120, "next")["source_entity_id"] == "left"


def configured_move(tmp_path, *, rounds=1, **params):
    path = planar_plan(tmp_path, rounds=rounds)
    blueprint = load_blueprint_v2(path)
    move = next(node for node in blueprint.nodes if node.id == "move")
    move.params.update(hold_mode="continuous_differential", hold_lease_ms=250,
                       max_ticks=500, max_duration_ms=7000, arrival_confirmation_frames=1,
                       stuck_tick_limit=2, **params)
    observe = next(node for node in blueprint.nodes if node.id == "observe")
    for observer in observe.params["perception_profile"]["observers"]:
        observer["output"].update(position_anchor="center", position_offset_y=0)
    return path, blueprint, move, observe


@pytest.mark.parametrize("case", ["disabled", "recovered", "exhausted", "cancelled", "takeover"])
def test_orthogonal_unstick_is_bounded_and_releases_each_pulse(app, tmp_path, case):
    path, project, _, _ = configured_move(tmp_path, unstick_max_attempts=0 if case == "disabled" else 2)
    save_blueprint_v2(project, path)

    class WallWorld(PlanarWorld):
        def advance(self, now):
            before = self.player_x
            super().advance(now)
            if before <= 190 and self.player_x > 190 and (case == "exhausted" or abs(self.player_y - 150) < 20):
                self.player_x = 190.0
            if case == "exhausted":
                self.player_y = 150.0

    world = WallWorld(rounds=1, width=640, height=480, speed_x=260, speed_y=220)
    world.player_x, world.player_y = 90.0, 150.0
    world.target_x, world.target_y = 280.0, 150.0
    cancel = Event()
    takeover = Event()
    stopped = Event()
    timers = []

    class Product(PaintedProduct):
        def _build_application_services(self, request):
            return replace(super()._build_application_services(request),
                           supervised_desktop_human_takeover_requested=takeover.is_set)

    service = Product(world)

    def cancel_during_sidestep(request):
        if case in {"cancelled", "takeover"} and request.key in {"w", "s"}:
            signal = cancel if case == "cancelled" else takeover
            timer = Timer(.035, signal.set)
            timers.append(timer)
            timer.start()

    service.input_service.before_native_apply = cancel_during_sidestep
    def advance_world():
        while not stopped.wait(.005):
            world.advance(time.monotonic())

    ticker = Thread(target=advance_world)
    ticker.start()
    try:
        outcome = service.run(CanonicalApplicationRunRequest(
            path, execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True, cancellation_event=cancel, max_steps=5000,
        ))
    finally:
        stopped.set()
        ticker.join(timeout=1)
        for timer in timers:
            timer.join(timeout=1)
        service.capture_provider.close()
    result = outcome.result.data_outputs["move"]["controller_result"]
    if case == "recovered":
        assert result["ok"] and result["unstick_attempts"] == 1, (
            result["reason"], world.player_x, world.player_y,
            [(r["semantic_action"], r["ok"]) for r in result["unstick_records"]],
        )
    elif case in {"cancelled", "takeover"}:
        assert not result["ok"] and (cancel.is_set() or takeover.is_set())
        assert [event["key"] for event in world.key_events if event["down"]][-1] in {"w", "s"}
    else:
        assert not result["ok"] and result["reason"] == "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS"
        assert result.get("unstick_attempts", 0) == (2 if case == "exhausted" else 0)
    if case == "exhausted":
        assert {row["semantic_action"] for row in result["unstick_records"]} == {"move_down", "move_up"}
    for event in world.key_events:
        if event["down"] and event["key"] in {"s", "w"} and not result["ok"]:
            assert "d" not in event["held_before"]
    assert result["input_clean"] and not world.held
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


def test_nearest_pickup_uses_recorded_pixels_and_policy(tmp_path):
    path, project, move, observe = configured_move(
        tmp_path, rounds=3, target_entity_role="loot", entity_selector="nearest_to_player",
        on_arrival_semantic_action="interact", on_arrival_max_presses=3,
    )
    observe.params["perception_profile"]["observers"][1]["output"].update(entity_role="loot", entity_id="drop")
    observe_edge = next(edge for edge in project.edges if edge.kind == "exec" and edge.src_node == "observe")
    observe_edge.dst_node = "move"
    control = next(r for r in project.resources if r.resource_type == "game_control_profile")
    control.value["bindings"].append(dict(semantic_action="interact", device_type="keyboard", binding="e",
                                          action_mode="press", release_policy="after_press"))
    policy = next(r for r in project.resources if r.resource_type == "supervised_desktop_io_policy")
    original_actions = list(policy.value["allowed_actions"])
    policy.value["allowed_actions"] = [action for action in original_actions if action != "key_press"]
    save_blueprint_v2(project, path)
    with pytest.raises(RuntimePlanCompileError, match="INPUT_POLICY_REQUIRED_ACTION_MISSING.*key_press"):
        compile_saved_blueprint_product(path)
    policy.value["allowed_actions"] = original_actions
    if "key_press" not in original_actions:
        policy.value["allowed_actions"].append("key_press")
    next(n for n in project.nodes if n.id == "between_rounds").params["seconds"] = .001
    frames = tmp_path / "frames"
    frames.mkdir()
    drops = (140, 225, 310)
    # This sparse recording advances a whole pickup spacing in one frame.
    # Declare that distance rather than relying on a singleton bypassing association.
    temporal = next(r for r in project.resources if r.resource_type == "temporal_scene_profile")
    temporal.value["association_distance_px"] = max(b - a for a, b in zip(drops, drops[1:]))
    poses = [
        (90, drops), (90, drops), (130, drops), (130, drops), (130, drops[1:]),
        (130, drops[1:]), (130, drops[1:]), (215, drops[1:]), (215, drops[2:]),
        (215, drops[2:]), (215, drops[2:]), (300, drops[2:]), (300, ()),
    ]
    for i, (player_x, remaining) in enumerate(poses):
        image = Image.new("RGB", (400, 300), (8, 10, 18))
        paint = ImageDraw.Draw(image)
        paint.rectangle((player_x - 6, 145, player_x + 6, 157), fill=PLAYER_RGB)
        for x in remaining:
            paint.rectangle((x - 6, 145, x + 6, 157), fill=TARGET_RGB)
        image.save(frames / f"{i:02d}.png")

    move.params["entity_selector"] = ""
    save_blueprint_v2(project, path)
    rejected = run_blueprint_replay(path, frames)
    assert not rejected["ok"] and "NAVIGATION_TARGET_AMBIGUOUS" in rejected["error"], rejected
    assert not rejected["dry_run_actions"]
    move.params["entity_selector"] = "nearest_to_player"
    save_blueprint_v2(project, path)
    assert not guard_blueprint_file(path).issues
    report = run_blueprint_replay(path, frames)
    assert report["ok"] and report["cleanup_complete"], (report["error"], report["node_visits"], report["dry_run_actions"])
    assert report == run_blueprint_replay(path, frames)
    actions = [(row["action"], row["key"]) for row in report["dry_run_actions"]]
    pickup = [("key_down", "d"), ("key_up", "d"), ("key_press", "e")]
    assert actions == pickup + [("key_press", "e")] + pickup * 2
    assert not report["real_input"] and not report["second_runner"]


def test_waypoints_first_classifies_real_grid_and_returns_to_boss():
    raw = _minimap_profile_value(rows=6, cols=3)
    raw["roi"].update(x=0, y=0, width=90, height=180)
    raw["waypoint_markers"] = [{"color": "#D1E45D", "tolerance": 0, "min_ratio": .25}]
    raw["visit_waypoint_markers_first"] = True
    profile = parse_minimap_grid_profile(raw)
    bitmap = Image.new("RGB", (90, 180), (10, 10, 10))
    paint = ImageDraw.Draw(bitmap)
    for r, c, color in [(5, 0, "#00E5FF"), (4, 0, "#D1E45D"), (4, 2, "#D1E45D"),
                        (1, 2, "#EB3737"), (4, 1, "#42648B"), (3, 2, "#42648B"), (2, 2, "#42648B")]:
        paint.rectangle((c * 30, r * 30, c * 30 + 29, r * 30 + 29), fill=color)
    frame = FrameSnapshot(90, 180, pixel_format="RGB", data=bitmap.tobytes(), bytes_per_line=270,
                          coordinate_space=profile["roi"]["coordinate_space"])
    observed = classify_minimap_grid_on_frame(frame, profile)
    assert observed["waypoint_cells"] == [[4, 0], [4, 2]]
    first = plan_minimap_route(observed, profile)
    assert (first["route_stage"], first["target_cell"], first["next_direction"]) == ("waypoint", [4, 0], "up")
    second = plan_minimap_route(dict(observed, player_cells=[[4, 0]]), profile, visited_cells={(5, 0)})
    assert (second["route_stage"], second["target_cell"], second["next_direction"]) == ("waypoint", [4, 2], "right")
    final = plan_minimap_route(dict(observed, player_cells=[[4, 2]]), profile, visited_cells={(4, 0), (5, 0)})
    assert final["route_stage"] == "target" and final["target_cell"] == [1, 2]
    unordered = dict(profile, visit_waypoint_markers_first=False)
    assert plan_minimap_route(classify_minimap_grid_on_frame(frame, unordered), unordered)["target_cell"] == [1, 2]
    fogged = dict(observed, waypoint_cells=[[4, 2]], occupied_cells=[[5, 0], [4, 0], [4, 2], [1, 2]])
    assert not plan_minimap_route(fogged, dict(profile, fallback_explore_unvisited=False))["ok"]
    explored = plan_minimap_route(fogged, dict(profile, fallback_explore_unvisited=True))
    assert (explored["route_stage"], explored["target_cell"], explored["next_direction"]) == ("explore", [4, 0], "up")
