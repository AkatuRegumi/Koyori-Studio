"""Focused regression tests for Cuts 1-3:
1) Temporal motion-compensated association & unbroken locked target continuity;
2) WGC active-session fresh sampling without teardown & single-instance PNG track-local ROI;
3) Bounded-lease differential hold + XY dual-axis continuous steering under one InputOwnership.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
)
from automation_studio.controller_product import (
    ControllerProductError,
    SupervisedSemanticPulseDriver,
    _validate_authorable_continuous_move_to_params,
)
from automation_studio.explicit_wgc_readonly_product_bridge_v4242 import (
    _FakeWgcFrame,
    _FakeWindowService,
)
from automation_studio.game_control_profile import (
    GameControlProfile,
    SemanticControlAction as A,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.temporal_scene_state import (
    TemporalSceneStateProfile,
    TemporalSceneStateTracker,
)
from automation_studio.unified_perception import (
    DeclarativeObserverProfile,
    ObserverOutputProfile,
    RGB_PATCH_TEMPLATE_OBSERVER,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)
from automation_studio.wgc_window_capture import (
    ExplicitWgcCaptureProfile,
    WgcWindowCaptureProvider,
)
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_random_target_moveto_acceptance import PaintedProduct, app  # noqa: F401
from tools.random_target_tracking_host import PlanarWorld


def _source_id() -> dict:
    return {
        "materialization_id": "mat_test",
        "source_generation": 1,
        "backend_generation": 1,
        "device_generation": 1,
        "window_generation": 1,
        "coordinate_space": "window_client",
    }


def test_cut1_motion_compensated_occlusion_reassociation_preserves_track_but_rejects_far_teleport():
    tracker = TemporalSceneStateTracker(
        TemporalSceneStateProfile(
            enabled=True,
            association_distance_px=48.0,
            replacement_distance_px=160.0,
            loss_tolerance_frames=5,
            max_retained_age_ms=1000,
        )
    )
    src = _source_id()
    # Two frames establish observed velocity ~200 px/s to the right.
    p1 = tracker.update(
        [{"entity_id": "target:a", "role": "target", "position": {"x": 200.0, "y": 300.0}, "confidence": 0.95}],
        frame_id="1",
        observed_at_ms=1000,
        source_identity=src,
    )
    t1 = p1.current_entities[0]["track_id"]
    p2 = tracker.update(
        [{"entity_id": "target:b", "role": "target", "position": {"x": 220.0, "y": 300.0}, "confidence": 0.95}],
        frame_id="2",
        observed_at_ms=1100,
        source_identity=src,
    )
    assert p2.current_entities[0]["track_id"] == t1

    # Occluded for 260ms: target moves ~52px (> 48px raw, <= 160px replacement cap, ~0px from predicted).
    tracker.update([], frame_id="3", observed_at_ms=1200, source_identity=src)
    p4 = tracker.update(
        [{"entity_id": "target:c", "role": "target", "position": {"x": 272.0, "y": 300.0}, "confidence": 0.95}],
        frame_id="4",
        observed_at_ms=1360,
        source_identity=src,
    )
    assert p4.current_entities[0]["track_id"] == t1

    # Far jump (> 160px replacement cap) MUST NOT continue the old track.
    p5 = tracker.update(
        [{"entity_id": "target:d", "role": "target", "position": {"x": 520.0, "y": 300.0}, "confidence": 0.95}],
        frame_id="5",
        observed_at_ms=1460,
        source_identity=src,
    )
    assert p5.current_entities[0]["track_id"] != t1


@pytest.mark.parametrize("case", ["near", "far", "generation", "ambiguous"])
def test_selected_singleton_reappears_within_its_existing_replacement_bound(case):
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(
        enabled=True, association_distance_px=48, replacement_distance_px=160, loss_tolerance_frames=4))

    def entity(role, entity_id, x):
        return {"role": role, "entity_id": entity_id, "source_identity_scope": "frame",
                "position": {"x": x, "y": 160}, "confidence": .9}

    player = entity("player", "avatar", 90)
    door = entity("door", "landmark", 400)
    options = {"target_entity_role": "door", "target_entity_id": "landmark", "target_selection_scope": "room"}

    def update(entities, frame_id, now, source):
        return tracker.commit(tracker.plan(entities, frame_id=frame_id, observed_at_ms=now,
                                           source_identity=source, **options))

    first = update([player, door], "1", 1000, _source_id())
    original = first.role_selections["door"]["track_id"]
    missing = update([player], "2", 1050, _source_id())
    assert missing.role_selections["door"]["visible"] is False
    assert [track.track_id for track in missing.temporarily_lost_tracks] == [original]
    source = _source_id()
    if case == "generation":
        source["window_generation"] += 1
    returned = [entity("door", "landmark", 480 if case != "far" else 600)]
    if case == "ambiguous":
        returned.append(entity("door", "landmark:other", 490))
    recovered = update([player, *returned], "3", 1130, source)
    selected = recovered.role_selections["door"]
    assert (selected["visible"] and selected["track_id"] == original) is (case == "near")


def test_lost_player_selection_yields_only_to_a_unique_visible_same_source():
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(enabled=True, loss_tolerance_frames=4))

    def player(x, association="avatar"):
        return {"entity_id": f"avatar:{x}", "role": "player", "position": {"x": x, "y": 220},
                "source_identity_scope": "frame", "temporal_association_key": association, "confidence": .89}

    def update(frame_id, *entities):
        return tracker.update(entities, frame_id=str(frame_id), observed_at_ms=1000 + 40 * frame_id,
                              source_identity=_source_id())

    old = update(1, player(900)).role_selections["player"]["track_id"]
    ambiguous = update(2, player(200), player(350))
    assert ambiguous.role_selections["player"]["track_id"] == old
    assert not ambiguous.role_selections["player"]["visible"]
    wrong_source = update(3, player(200, "other"))
    assert wrong_source.role_selections["player"]["track_id"] == old
    returned = update(4, player(200))
    selected = returned.role_selections["player"]
    assert selected["track_id"] == returned.current_entities[0]["track_id"] != old
    assert selected["visible"] and selected["replaced_track_id"] == old
    assert any(track.track_id == old for track in returned.temporarily_lost_tracks)


@pytest.mark.parametrize("extra,selected", [
    ([], "door:oblique"),
    ([("door:aligned", 1280, 490)], "door:aligned"),
    ([("door:second_oblique", 1550, 490)], ""),
])
def test_up_door_half_plane_reuses_sector_priority_without_guessing(extra, selected):
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(enabled=True))
    player = {"role": "player", "entity_id": "avatar", "position": {"x": 1292.5, "y": 650.5}, "confidence": .9}
    doors = [
        {"role": "door", "entity_id": name, "position": {"x": x, "y": y}, "confidence": .95}
        for name, x, y in [("door:oblique", 1112, 483), ("door:return", 1280, 720), *extra]
    ]
    projection = tracker.plan(
        [player, *doors], frame_id="51", observed_at_ms=1000, source_identity=_source_id(),
        target_entity_role="door", target_entity_id="door", target_direction="up", target_selection_scope="room",
    ).projection
    assert projection.role_selections["door"]["source_entity_id"] == selected


@pytest.mark.parametrize("two_forward_doors", [False, True])
def test_direction_selection_after_13_seconds_of_empty_observations(two_forward_doors):
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(enabled=True, loss_tolerance_frames=4))

    def entity(role, x):
        return {"entity_id": f"{role}:{x}", "role": role, "position": {"x": x, "y": 220},
                "source_identity_scope": "frame", "confidence": .9}

    def update(frame, now, entities):
        return tracker.commit(tracker.plan(
            entities, frame_id=str(frame), observed_at_ms=now, source_identity=_source_id(),
            target_entity_role="door", target_entity_id="door", target_direction="right",
            target_selection_scope="same-room",
        ))

    before = update(1, 1000, [entity("player", 300), entity("door", 500)])
    for i in range(2, 15):
        update(i, i * 1000, [])
    candidates = [entity("player", 250), entity("door", 500), entity("door", 100)]
    if two_forward_doors:
        candidates.append(entity("door", 600))
    after = update(15, 14100, candidates)
    assert after.role_selections["player"]["visible"]
    assert after.role_selections["door"]["visible"] is not two_forward_doors
    if not two_forward_doors:
        assert after.role_selections["door"]["source_entity_id"] == "door:500"
        assert after.role_selections["door"]["track_id"] != before.role_selections["door"]["track_id"]


def test_saved_scene_count_ignores_retained_track_and_skips_movement(app, tmp_path, monkeypatch):
    from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node
    from tests.test_random_target_moveto_acceptance import PaintedProvider

    path = planar_plan(tmp_path, rounds=2)
    project = load_blueprint_v2(path)
    observe = next(node for node in project.nodes if node.id == "observe")
    target = observe.params["perception_profile"]["observers"][1]
    target["output"]["entity_role"] = "door"
    target["output"]["entity_id"] = "door"
    observe.params["target_entity_role"] = "door"
    temporal = next(resource for resource in project.resources if resource.resource_type == "temporal_scene_profile")
    temporal.value["loss_tolerance_frames"] = 4
    project.nodes.extend([
        BlueprintV2Node("presence", "orchestrator.scene_condition_evaluator", params={"target_entity_id": "door"}),
        BlueprintV2Node("present", "logic.branch"),
        BlueprintV2Node("absence_confirmed", "core.log", params={"message": "No visible target on current frame"}),
    ])
    project.edges = [edge for edge in project.edges if not (edge.kind == "exec" and edge.src_node == "observe")]
    project.edges.extend([
        BlueprintV2Edge("observe_presence", "exec", "observe", "success", "presence", "exec_in"),
        BlueprintV2Edge("presence_scene", "data", "observe", "scene_state", "presence", "scene_state"),
        BlueprintV2Edge("presence_present", "exec", "presence", "success", "present", "exec_in"),
        BlueprintV2Edge("presence_boolean", "data", "presence", "entity_visible", "present", "condition"),
        BlueprintV2Edge("present_true", "exec", "present", "true", "round_gate", "exec_in"),
        BlueprintV2Edge("present_false", "exec", "present", "false", "absence_confirmed", "exec_in"),
    ])
    save_blueprint_v2(project, path)

    world = PlanarWorld(rounds=1, width=640, height=480)
    provider_capture = PaintedProvider.capture_frame
    def capture(self, **kwargs):
        self.world.hidden_target = self.count > 0
        return provider_capture(self, **kwargs)
    # Drive only painted capture data. The Saved Blueprint, compiler and Runner
    # perform the same scene-condition and exec routing used in Workbench.
    monkeypatch.setattr(PaintedProvider, "capture_frame", capture)
    service = PaintedProduct(world)
    try:
        run = service.run(CanonicalApplicationRunRequest(
            project_path=path, execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True, max_steps=100, run_timeout_ms=9000))
    finally:
        service.capture_provider.close()
    assert run.receipt.ok and run.receipt.unique_runner and not world.key_events, run.receipt.error
    assert run.result.data_outputs["presence"]["entity_count"] == 0
    scene = run.result.data_outputs["observe"]["scene_state"]
    assert scene["entity_counts"]["door"] == scene["entity_counts_by_id"]["door"] == 0
    assert any(track["role"] == "door" and track["missing_frames"] > 0
               for track in scene["perception"]["temporal_scene_state"]["temporarily_lost_tracks"])
    assert [entry.outcome for entry in run.result.trace if entry.node_id == "present"] == ["true", "false"]
    assert "absence_confirmed" in run.result.visited and "move" not in run.result.visited


@pytest.mark.parametrize("scenario", ["two_frames", "four_frames", "frame_limit", "deadline",
                                      "target_lost", "focus_lost", "stop", "cancel"])
def test_canonical_move_only_preserves_an_admitted_hold_during_player_occlusion(app, tmp_path, scenario):
    from tests.test_random_target_moveto_acceptance import PaintedProvider

    path = planar_plan(tmp_path, rounds=1)
    project = load_blueprint_v2(path)
    move = next(node for node in project.nodes if node.id == "move")
    move.params.update(hold_mode="continuous_differential", hold_lease_ms=300,
                       player_occlusion_hold_ms=80 if scenario == "deadline" else 300,
                       player_occlusion_hold_max_frames=2 if scenario == "frame_limit" else 4,
                       reacquire_timeout_ms=180, max_ticks=160, max_duration_ms=4000)
    temporal = next(resource for resource in project.resources if resource.resource_type == "temporal_scene_profile")
    temporal.value["loss_tolerance_frames"] = 8
    save_blueprint_v2(project, path)
    world = PlanarWorld(rounds=1, width=640, height=480, speed_x=240., speed_y=240.)
    world.player_x, world.player_y = 120, 220
    world.target_x, world.target_y = 360, 220
    service = PaintedProduct(world)
    request = CanonicalApplicationRunRequest(
        project_path=path, execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True, max_steps=100, run_timeout_ms=9000, skip_wait=False,
    )
    ticket = service.reserve(request)
    foreground = service.window_service.info
    service.window_service.foreground_window = lambda: foreground
    hidden_count = 0
    held_during_missing = []
    visible_after_occlusion = scenario in {"two_frames", "four_frames"}
    hidden_frames = 2 if scenario == "two_frames" else 4

    class OccludingProvider(PaintedProvider):
        def capture_frame(self, **kwargs):
            nonlocal hidden_count, foreground
            if not world.held and not hidden_count:
                return super().capture_frame(**kwargs)
            if visible_after_occlusion and hidden_count >= hidden_frames:
                return super().capture_frame(**kwargs)
            hidden_count += 1
            if hidden_count == 2:
                if scenario == "deadline":
                    time.sleep(.13)
                else:
                    # The injected frames otherwise arrive in the same 15.625 ms
                    # Windows monotonic tick. Give the held input a real frame interval.
                    time.sleep(.035)
                    if scenario in {"stop", "cancel"}:
                        assert service.command(ticket.run_id, scenario).accepted
                    elif scenario == "focus_lost":
                        foreground = None
            held_during_missing.append(bool(world.held))
            world.hidden_target = scenario == "target_lost" and hidden_count >= 2
            world.player_rgb = (20, 24, 30)
            try:
                return super().capture_frame(**kwargs)
            finally:
                del world.player_rgb
                world.hidden_target = False

    provider = OccludingProvider(world)
    service.capture_provider = provider
    try:
        outcome = service.execute(ticket)
    finally:
        provider.close()
    ctrl = outcome.result.data_outputs["move"]["controller_result"]
    assert outcome.receipt.unique_runner and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert ctrl["input_clean"] and not world.held
    assert 0 < ctrl["player_occlusion_hold_elapsed_ms"] <= move.params["player_occlusion_hold_ms"]
    if scenario == "deadline":
        assert held_during_missing[:2] == [True, False]
    else:
        assert all(held_during_missing[:2])
    if visible_after_occlusion:
        assert outcome.receipt.ok, ctrl["reason"]
        assert ctrl["player_occlusion_hold_frames"] == hidden_frames
        assert all(held_during_missing)
    else:
        assert not ctrl["ok"]
        assert ctrl["player_occlusion_hold_frames"] == (2 if scenario == "frame_limit" else 1)
        if scenario == "focus_lost":
            assert ctrl["reason"] == "CONTINUOUS_MOVE_TO_OCCLUSION_WINDOW_NOT_ADMITTED"
        if scenario in {"stop", "cancel"}:
            assert outcome.receipt.run_state == ("stopped" if scenario == "stop" else "cancelled")


def test_cut2_wgc_active_dynamic_session_reuses_session_for_fresh_frame():
    captures = []
    stop_event = threading.Event()
    rgb = bytes([30, 80, 120]) * 48

    class Control:
        stopped = False

        def stop(self):
            self.stopped = True
            stop_event.set()

        def is_finished(self):
            return self.stopped

        def wait(self):
            assert self.stopped

    class DynamicCapture:
        def __init__(self, **kwargs):
            self.handlers = {}
            self.control = Control()
            self._thread = None
            captures.append(self)

        def event(self, fn):
            self.handlers[fn.__name__] = fn
            return fn

        def start_free_threaded(self):
            self.handlers["on_frame_arrived"](_FakeWgcFrame(rgb, 8, 6), self.control)

            def producer():
                while not stop_event.is_set():
                    time.sleep(0.004)
                    if not self.control.stopped:
                        self.handlers["on_frame_arrived"](_FakeWgcFrame(rgb, 8, 6), self.control)

            self._thread = threading.Thread(target=producer, daemon=True)
            self._thread.start()
            return self.control

    provider = WgcWindowCaptureProvider(
        window_title="dynamic-game",
        profile=ExplicitWgcCaptureProfile(
            enabled=True,
            allow_real_capture=True,
            require_fresh_frame=False,
            first_frame_timeout_ms=500,
            max_frame_wait_ms=200,
        ),
        window_service=_FakeWindowService("dynamic-game", width=8, height=6),
        windows_capture_module=SimpleNamespace(WindowsCapture=DynamicCapture),
    )
    try:
        f1 = provider.capture_frame(frame_id=1)
        req_qpc = time.perf_counter()
        f2 = provider.capture_frame(frame_id=2, require_fresh_frame=True)
        assert len(captures) == 1, "Dynamic WGC session should not be torn down/recreated"
        assert not captures[0].control.stopped
        assert f2.metadata["system_relative_time_100ns"] / 10_000_000 > req_qpc
        assert f2.metadata["system_relative_time_100ns"] > f1.metadata["system_relative_time_100ns"]
        assert f2.metadata["sample_request_generation"] == 2
    finally:
        stop_event.set()
        provider.close()


def test_cut2_single_instance_png_uses_local_roi_and_falls_back_on_jump(tmp_path):
    # Create an outlined text template with distinct bright glyph pixels.
    tpl = np.full((24, 60, 3), 20, dtype=np.uint8)
    tpl[6:18, 10:50] = (230, 240, 250)
    tpl[10:14, 18:42] = (180, 230, 120)
    tpl_path = tmp_path / "title.png"
    cv2.imwrite(str(tpl_path), cv2.cvtColor(tpl, cv2.COLOR_RGB2BGR))

    positions = [(120, 140), (145, 148), (680, 420)]
    idx = [0]

    def fake_capture(*, frame_id, region=None):
        img = np.full((540, 840, 3), 25, dtype=np.uint8)
        px, py = positions[min(idx[0], len(positions) - 1)]
        idx[0] += 1
        img[py : py + 24, px : px + 60] = tpl
        return FrameSnapshot(
            width=840,
            height=540,
            pixel_format="RGB",
            data=img.tobytes(),
            bytes_per_line=840 * 3,
            frame_id=frame_id,
            source="test_png_roi",
            provider_id="test_png_roi",
            coordinate_space="window_client",
            region=(0, 0, 840, 540),
            captured_at_monotonic=time.monotonic(),
            metadata={
                "materialization_id": "test_png_roi_mat",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
            },
        )

    profile = UnifiedPerceptionProfile(
        source_id="roi_test",
        coordinate_space="window_client",
        observers=(
            DeclarativeObserverProfile(
                observer_id="player_title",
                observer_type=RGB_PATCH_TEMPLATE_OBSERVER,
                params={
                    "template_path": str(tpl_path),
                    "template_match_mode": "outlined_text_ccoeff",
                    "minimum_similarity": 0.90,
                    "multi_instance": False,
                },
                output=ObserverOutputProfile(
                    kind="entity_position",
                    entity_role="player",
                    entity_id="player_title",
                ),
            ),
        ),
    )
    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=fake_capture,
        run_id="cut2-roi",
        temporal_scene_profile=TemporalSceneStateProfile(enabled=True),
    )
    try:
        s1 = source.observe_scene_state()
        assert s1["player"]["position"] == {"x": 150.0, "y": 152.0}
        assert "player_title" in source._observer_last_local_bbox

        # Second frame: inside local ROI -> fast match with exact coordinates.
        s2 = source.observe_scene_state()
        assert s2["player"]["position"] == {"x": 175.0, "y": 160.0}

        # Third frame: jumped >500px outside local ROI -> automatic same-frame full-frame fallback succeeds!
        s3 = source.observe_scene_state()
        assert s3["player"]["position"] == {"x": 710.0, "y": 432.0}
    finally:
        source.close()


def test_cut3_differential_hold_driver_zero_redundant_repress_and_clean_release():
    events: list[tuple[str, str]] = []
    held: set[str] = set()
    admitted = [True]

    class FakeRuntime:
        real_input = True
        ownership = SimpleNamespace(clean=True)

        def execute(self, node, plan):
            if node.op == "key_down":
                if hasattr(node, "dispatch_final_admission"):
                    res = node.dispatch_final_admission(time.monotonic())
                    if not res.get("admitted", False):
                        return SimpleNamespace(ok=False, detail=res.get("reason", "rejected"), input_result={})
                held.add(node.params["key"])
            elif node.op == "key_up":
                held.discard(node.params["key"])
            events.append((node.op, node.params["key"]))
            return SimpleNamespace(ok=True, detail="", input_result={"dry_run": False, "real_input_enabled": True})

        def release_all(self, reason):
            held.clear()
            return True

    profile = GameControlProfile.from_dict({
        "profile_id": "diff",
        "bindings": [
            {"semantic_action": "move_left", "device_type": "keyboard", "binding": "a", "action_mode": "hold", "simultaneous_allowed": True},
            {"semantic_action": "move_right", "device_type": "keyboard", "binding": "d", "action_mode": "hold", "simultaneous_allowed": True},
            {"semantic_action": "move_up", "device_type": "keyboard", "binding": "w", "action_mode": "hold", "simultaneous_allowed": True},
            {"semantic_action": "move_down", "device_type": "keyboard", "binding": "s", "action_mode": "hold", "simultaneous_allowed": True},
        ],
    })
    driver = SupervisedSemanticPulseDriver(profile=profile, supervised_runtime=FakeRuntime(), plan=None, owner="diff")
    driver.bind_scene_issue_guard(lambda _t: {"admitted": admitted[0], "reason": "ok" if admitted[0] else "expired"})

    # Press diagonal D+S.
    assert driver.sync_held_actions((A.MOVE_RIGHT, A.MOVE_DOWN), lease_ms=200)
    assert events == [("key_down", "d"), ("key_down", "s")]
    assert held == {"d", "s"}

    # Unchanged direction renews lease with ZERO OS key events!
    assert driver.sync_held_actions((A.MOVE_RIGHT, A.MOVE_DOWN), lease_ms=200)
    assert events == [("key_down", "d"), ("key_down", "s")]

    # Drop S while keeping D held -> only key_up('s'), D stays continuously held!
    assert driver.sync_held_actions((A.MOVE_RIGHT,), lease_ms=200)
    assert events == [("key_down", "d"), ("key_down", "s"), ("key_up", "s")]
    assert held == {"d"}

    # Reversal D -> A: releases D first, then presses A!
    assert driver.sync_held_actions((A.MOVE_LEFT,), lease_ms=200)
    assert events == [("key_down", "d"), ("key_down", "s"), ("key_up", "s"), ("key_up", "d"), ("key_down", "a")]
    assert held == {"a"}

    # Guard rejection during lease renewal immediately releases A!
    admitted[0] = False
    assert not driver.sync_held_actions((A.MOVE_LEFT,), lease_ms=200)
    assert not held and not driver.held_actions and driver.input_clean


def test_cut3_differential_hold_validator():
    _validate_authorable_continuous_move_to_params({
        "movement_plane": "xy",
        "target_mode": "scene_path",
        "require_entity_evidence": True,
        "hold_mode": "continuous_differential",
        "hold_lease_ms": 220,
        "max_ticks": 400,
    })
    with pytest.raises(ControllerProductError, match="HOLD_MODE_UNSUPPORTED"):
        _validate_authorable_continuous_move_to_params({"hold_mode": "invalid"})
    with pytest.raises(ControllerProductError, match="DIFFERENTIAL_HOLD_REQUIRES_ENTITY_SCENE_PATH"):
        _validate_authorable_continuous_move_to_params({
            "hold_mode": "continuous_differential",
            "require_entity_evidence": False,
        })


def test_cut3_continuous_differential_catches_fast_diagonal_target_with_zero_redundant_repress(app, tmp_path):
    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    move = next(n for n in bp.nodes if n.id == "move")
    move.params.update(
        hold_mode="continuous_differential",
        hold_lease_ms=220,
        stop_radius=18.0,
        max_ticks=260,
        max_duration_ms=4000,
        arrival_confirmation_frames=1,
    )
    scene_node = next(n for n in bp.nodes if n.spec == "orchestrator.scene_state_source")
    for obs in scene_node.params["perception_profile"]["observers"]:
        obs["output"].update(position_anchor="center", position_offset_y=0)
    save_blueprint_v2(bp, path)

    world = PlanarWorld(rounds=1, width=1000, height=700, speed_x=360.0, speed_y=360.0, normalize_diagonal=True, scenario="straight")
    world.player_x, world.player_y = 140.0, 180.0
    world.target_x, world.target_y = 240.0, 260.0
    world.target_velocity = [135.0, 115.0]  # 177 px/s diagonal (failed timeout under discrete_pulse!)

    stop_ticker = threading.Event()
    def tick():
        while not stop_ticker.is_set():
            world.advance(time.monotonic())
            time.sleep(0.005)
    t = threading.Thread(target=tick, daemon=True)
    service = PaintedProduct(world)
    t.start()
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=2000,
                run_timeout_ms=15000,
                skip_wait=False,
                event_retention=10000,
            ),
            detailed_view_projection=False,
        )
    finally:
        stop_ticker.set()
        t.join(timeout=1.0)
        service.capture_provider.close()

    assert outcome.receipt.ok, outcome.receipt.error
    ctrl = outcome.result.data_outputs["move"]["controller_result"]
    assert ctrl["hold_mode"] == "continuous_differential"
    assert ctrl["ok"] and ctrl["input_clean"]
    assert ctrl["differential_lease_renewals"] >= 5
    assert not world.held
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    # Verify both axes were held simultaneously (diagonal motion) and very few key_downs occurred!
    downs = [e for e in world.key_events if e["down"]]
    assert len(downs) <= 6, f"Expected minimal differential key_downs, got {len(downs)}"
    assert any({"d", "s"} <= set(e["held_before"]) | {e["key"]} for e in downs), "Expected simultaneous D+S diagonal hold"


@pytest.mark.parametrize(
    "stall_total_s,fresh_post_stall_frame,expected_ok,expected_fail_reason",
    [
        (0.56, True, True, ""),
        (0.68, False, False, "NAVIGATION_SCENE_NOT_CURRENT"),
        (0.85, True, False, "NAVIGATION_TASK_IDENTITY_CHANGED"),
    ],
)
def test_q1_sync_perception_block_500_to_1000ms_releases_held_keys_at_300ms_lease_before_return(
    app, tmp_path, stall_total_s, fresh_post_stall_frame, expected_ok, expected_fail_reason
):
    """Inject 560ms..850ms synchronous perception stalls while directional keys are held
    under hold_lease_ms=300:
    1) (560ms, fresh=True): key_up fires at ~300ms mid-stall, fresh WGC-reopen frame (<750ms track retention)
       resumes same track_id and arrives!
    2) (680ms, fresh=False): key_up fires at ~300ms mid-stall, stale ROI-fallback frame (>600ms control limit)
       is rejected fail-closed with NAVIGATION_SCENE_NOT_CURRENT!
    3) (850ms, fresh=True): key_up fires at ~300ms mid-stall, stall >750ms max_retained_age_ms retires old tracks
       and fails closed with NAVIGATION_TASK_IDENTITY_CHANGED!
    """
    from tests.test_random_target_moveto_acceptance import PaintedProvider

    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    move = next(n for n in bp.nodes if n.id == "move")
    move.params.update(
        hold_mode="continuous_differential",
        hold_lease_ms=300,
        stop_radius=18.0,
        max_ticks=260,
        max_duration_ms=6000,
        arrival_confirmation_frames=1,
    )
    scene_node = next(n for n in bp.nodes if n.spec == "orchestrator.scene_state_source")
    for obs in scene_node.params["perception_profile"]["observers"]:
        obs["output"].update(position_anchor="center", position_offset_y=0)
    save_blueprint_v2(bp, path)

    world = PlanarWorld(rounds=1, width=960, height=640, speed_x=220.0, speed_y=220.0)
    world.player_x, world.player_y = 120.0, 320.0
    world.target_x, world.target_y = 520.0, 320.0

    stall_probe: dict[str, object] = {}

    class StallingProvider(PaintedProvider):
        def __init__(self, w):
            super().__init__(w)
            self.stalled_once = False

        def capture_frame(self, **kwargs):
            if not self.stalled_once and self.world.held:
                self.stalled_once = True
                stall_probe["stall_entered_at"] = time.monotonic()
                stall_probe["held_at_stall_entry"] = set(self.world.held)
                mid_s = 0.42  # 420ms into synchronous stall (> 300ms lease, < stall_total_s!)
                time.sleep(mid_s)
                stall_probe["held_mid_stall"] = set(self.world.held)
                time.sleep(max(0.05, stall_total_s - mid_s))
                stall_probe["stall_exited_at"] = time.monotonic()
                res = super().capture_frame(**kwargs)
                if fresh_post_stall_frame:
                    now_m = time.monotonic()
                    res.frame = replace(
                        res.frame,
                        captured_at_monotonic=now_m,
                        metadata={**dict(res.frame.metadata or {}), "captured_at_monotonic": now_m},
                    )
                return res
            res = super().capture_frame(**kwargs)
            now_m = time.monotonic()
            res.frame = replace(
                res.frame,
                captured_at_monotonic=now_m,
                metadata={**dict(res.frame.metadata or {}), "captured_at_monotonic": now_m},
            )
            return res

    stop_ticker = threading.Event()
    def tick():
        while not stop_ticker.is_set():
            world.advance(time.monotonic())
            time.sleep(0.005)
    t = threading.Thread(target=tick, daemon=True)
    service = PaintedProduct(world)
    provider = StallingProvider(world)
    service.capture_provider = provider
    t.start()
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=2000,
                run_timeout_ms=15000,
                skip_wait=False,
                event_retention=10000,
            ),
            detailed_view_projection=False,
        )
    finally:
        stop_ticker.set()
        t.join(timeout=1.0)
        provider.close()

    assert provider.stalled_once, "Synchronous perception stall did not trigger"
    assert stall_probe["held_at_stall_entry"] == {"d"}
    assert stall_probe["held_mid_stall"] == set(), (
        f"Expected 300ms lease to release key before 420ms mid-stall, still held: {stall_probe['held_mid_stall']}"
    )
    first_down = next(e for e in world.key_events if e["down"])
    first_up = next(e for e in world.key_events if not e["down"] and e["at"] >= first_down["at"])
    held_ms = (first_up["at"] - first_down["at"]) * 1000.0
    assert first_up["at"] < float(stall_probe["stall_exited_at"]), "key_up must fire BEFORE synchronous _observe returns"
    assert held_ms < 410.0, f"Expected ~300ms bounded hold during synchronous stall, got {held_ms:.1f}ms"
    ctrl = outcome.result.data_outputs["move"]["controller_result"]
    assert ctrl["differential_lease_expired_releases"] >= 1
    if expected_ok:
        assert outcome.receipt.ok and ctrl["ok"], ctrl["reason"]
    else:
        assert not ctrl["ok"] and ctrl["reason"] == expected_fail_reason
    assert not world.held and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


def test_q2_2000ms_ttl_leak_blocked_at_control_gate_and_mlatch_historical_coord_expires(app, tmp_path):
    """Verify:
    (a) A SceneState authored with 2000ms state_ttl_ms/event_ttl_ms remains valid for preview/branching
        at 850ms age, but is strictly REJECTED (NAVIGATION_SCENE_NOT_CURRENT) for control admission;
    (b) M-Latch cannot coast indefinitely on an ancient historical coordinate (>1200ms) or stale player frame.
    """
    from automation_studio.navigation_scene_evidence import inspect_navigation_scene

    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    scene_node = next(n for n in bp.nodes if n.spec == "orchestrator.scene_state_source")
    scene_node.params["perception_profile"].update(
        frame_max_age_ms=2000, state_ttl_ms=2000, event_ttl_ms=2000
    )
    move = next(n for n in bp.nodes if n.id == "move")
    move.params.update(
        hold_mode="continuous_differential",
        hold_lease_ms=300,
        latch_target_on_occlusion=True,
        latch_max_distance_px=240.0,
        stop_radius=15.0,
        max_ticks=200,
        max_duration_ms=4000,
        reacquire_timeout_ms=0,
    )
    save_blueprint_v2(bp, path)

    # Target hides permanently while player is slowed down so 240px cannot be reached within ~900ms latch cap!
    class LongLatchWorld(PlanarWorld):
        def advance(self, now):
            super().advance(now)
            if self.motion_input_at is not None and (now - self.motion_input_at) >= 0.08:
                self.hidden_target = True

    world = LongLatchWorld(rounds=1, width=800, height=480, speed_x=90.0, speed_y=90.0)
    world.player_x, world.player_y = 100.0, 240.0
    world.target_x, world.target_y = 310.0, 240.0  # 210px <= 240px latch_max_distance, at 90 px/s needs 2.3s > 900ms cap!

    service = PaintedProduct(world)
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=2000,
                run_timeout_ms=15000,
                skip_wait=False,
                event_retention=10000,
            ),
            detailed_view_projection=False,
        )
    finally:
        service.capture_provider.close()

    # Check (a): take an observed scene with 2000ms state_ttl_ms and evaluate at +850ms age:
    sample_scene = service.scenes[0]
    cap_ms = sample_scene["perception"]["frame_manifest"]["captured_at_monotonic"] * 1000.0
    preview_check = inspect_navigation_scene(sample_scene, now_ms=cap_ms + 850.0, context_use="preview")
    control_check = inspect_navigation_scene(sample_scene, now_ms=cap_ms + 850.0, context_use="control")
    assert preview_check["ok"] is True, f"850ms scene under 2000ms TTL should pass preview: {preview_check}"
    assert control_check["ok"] is False and control_check["reason"] == "NAVIGATION_SCENE_NOT_CURRENT"

    # Check (b): M-Latch expired around ~900ms instead of coasting 2.3s to target_x=310!
    ctrl = outcome.result.data_outputs["move"]["controller_result"]
    assert not ctrl["ok"]
    assert ctrl["elapsed_ms"] < 1600, f"M-Latch should expire near ~900ms, not coast for {ctrl['elapsed_ms']}ms"
    assert world.target_x - world.player_x > 40.0
    assert not world.held and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


def test_local_roi_periodic_full_frame_refresh_escapes_false_local_trap(tmp_path):
    """Dynamic local ROI must periodically force a full-frame scan so an initial weak distractor match
    cannot permanently trap an observer away from a stronger true target outside the local window.
    """
    from automation_studio.unified_perception import LOCAL_ROI_MAX_CONSECUTIVE_HITS

    tpl = np.full((24, 48, 3), 210, dtype=np.uint8)
    tpl[6:18, 12:36] = (40, 180, 250)
    tpl_path = tmp_path / "door_tpl.png"
    assert cv2.imwrite(str(tpl_path), cv2.cvtColor(tpl, cv2.COLOR_RGB2BGR))

    weak_distractor = np.clip(tpl.astype(np.int16) - 22, 0, 255).astype(np.uint8)
    w, h = 960, 640

    def make_frame(fid: int, *, with_true_target: bool) -> FrameSnapshot:
        canvas = np.full((h, w, 3), 24, dtype=np.uint8)
        canvas[80:104, 120:168] = weak_distractor
        if with_true_target:
            canvas[420:444, 700:748] = tpl
        return FrameSnapshot(
            width=w,
            height=h,
            pixel_format="RGB",
            data=canvas.tobytes(),
            bytes_per_line=w * 3,
            frame_id=fid,
            source="test_roi_refresh",
            provider_id="wgc_window",
            coordinate_space="window_client",
            region=(0, 0, w, h),
            captured_at_monotonic=time.monotonic(),
            metadata={
                "materialization_id": "mat_roi_refresh",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
            },
        )

    call_idx = [0]

    def fake_capture(*, frame_id, region=None):
        call_idx[0] += 1
        # Frame 1 only has weak distractor (seeds local ROI around (120, 80)).
        # Frame 2..N also have the exact true target at (700, 420) outside the local window.
        return make_frame(frame_id, with_true_target=(call_idx[0] >= 2))

    source = UnifiedPerceptionSceneSource(
        profile=UnifiedPerceptionProfile(
            source_id="test_src",
            coordinate_space="window_client",
            observers=(
                DeclarativeObserverProfile(
                    observer_id="door",
                    observer_type=RGB_PATCH_TEMPLATE_OBSERVER,
                    params={
                        "template_path": str(tpl_path),
                        "minimum_similarity": 0.90,
                        "multi_instance": False,
                    },
                    output=ObserverOutputProfile(kind="entity_position", entity_role="target", entity_id="door"),
                ),
            ),
        ),
        capture_provider=fake_capture,
        run_id="run_roi_refresh",
        backend_id="wgc_window",
    )
    try:
        # Frame 1 seeds at weak distractor (~144, 92).
        s1 = source.observe_scene_state()
        p1 = s1["navigation"]["target_position"]
        assert abs(p1["x"] - 144.0) < 5.0 and abs(p1["y"] - 92.0) < 5.0

        # Frames 2..9 stay in cached local ROI (streak 1..LOCAL_ROI_MAX_CONSECUTIVE_HITS) on the distractor;
        # once streak hits LOCAL_ROI_MAX_CONSECUTIVE_HITS, the very next frame runs full-frame and jumps to (724, 432).
        switched_at = None
        for step in range(2, LOCAL_ROI_MAX_CONSECUTIVE_HITS + 4):
            s = source.observe_scene_state()
            pos = s["navigation"]["target_position"]
            if abs(pos["x"] - 724.0) < 5.0 and abs(pos["y"] - 432.0) < 5.0:
                switched_at = step
                break
        assert switched_at == LOCAL_ROI_MAX_CONSECUTIVE_HITS + 2, f"Expected periodic full-frame escape at frame {LOCAL_ROI_MAX_CONSECUTIVE_HITS + 2}, got {switched_at}"
    finally:
        source.close()


def test_continuous_differential_per_axis_wall_stuck_not_masked_by_orthogonal_jitter(app, tmp_path):
    """Reproduce Move #3 wall-blocked condition:
    - Player Y is clamped at a wall (y >= 520) while target is overhead (y ≈ 150 ± 3px jitter);
    - X oscillates back and forth around target X with ±22px error AND door briefly flickers 1 frame.
    Verify X motion & target flicker NEVER mask Y's stalled progress, and controller exits fail-closed
    with CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS and differential_stuck_axis == 'y'.
    """
    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    move = next(n for n in bp.nodes if n.id == "move")
    move.params.update(
        hold_mode="continuous_differential",
        hold_lease_ms=300,
        stop_radius=18.0,
        axis_deadzone=6,
        stuck_tick_limit=6,
        max_ticks=200,
        max_duration_ms=8000,
        reacquire_timeout_ms=600,
    )
    temporal = next(r for r in bp.resources if r.resource_type == "temporal_scene_profile")
    temporal.value.update(enabled=True, loss_tolerance_frames=3, max_retained_age_ms=750)
    scene_node = next(n for n in bp.nodes if n.spec == "orchestrator.scene_state_source")
    for obs in scene_node.params["perception_profile"]["observers"]:
        obs["output"].update(position_anchor="center", position_offset_y=0)
    save_blueprint_v2(bp, path)

    class WallBlockedYWorld(PlanarWorld):
        def __init__(self):
            super().__init__(rounds=1, width=960, height=640, speed_x=220.0, speed_y=220.0)
            self.obs_tick = 0

        def advance(self, now):
            super().advance(now)
            # Upward wall clamp at y = 520!
            if self.player_y < 520.0:
                self.player_y = 520.0

        def observe_tick_jitter(self):
            self.obs_tick += 1
            # ±3px noise on target Y around y=150; 1-frame flicker at tick 6
            self.target_y = 150.0 + (-3.0 if self.obs_tick % 2 else 3.0)
            self.hidden_target = (self.obs_tick == 6)

    world = WallBlockedYWorld()
    world.player_x, world.player_y = 480.0, 520.0
    world.target_x, world.target_y = 505.0, 150.0

    from tests.test_random_target_moveto_acceptance import PaintedProvider

    class JitterProvider(PaintedProvider):
        def capture_frame(self, **kwargs):
            self.world.observe_tick_jitter()
            res = super().capture_frame(**kwargs)
            now_m = time.monotonic()
            res.frame = replace(
                res.frame,
                captured_at_monotonic=now_m,
                metadata={**dict(res.frame.metadata or {}), "captured_at_monotonic": now_m},
            )
            return res

    stop_ticker = threading.Event()
    def tick():
        while not stop_ticker.is_set():
            world.advance(time.monotonic())
            time.sleep(0.005)
    t = threading.Thread(target=tick, daemon=True)
    service = PaintedProduct(world)
    provider = JitterProvider(world)
    service.capture_provider = provider
    t.start()
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=2000,
                run_timeout_ms=15000,
                skip_wait=False,
                event_retention=10000,
            ),
            detailed_view_projection=False,
        )
    finally:
        stop_ticker.set()
        t.join(timeout=1.0)
        provider.close()

    ctrl = outcome.result.data_outputs["move"]["controller_result"]
    assert not ctrl["ok"]
    assert ctrl["reason"] == "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS", f"Expected Y-wall stuck failure, got {ctrl['reason']} in {ctrl['elapsed_ms']}ms"
    assert ctrl["differential_stuck_axis"] == "y"
    assert ctrl["differential_axis_stuck_ticks"]["y"] >= 6
    assert ctrl["elapsed_ms"] < 4000
    assert not world.held and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


def test_cycle_timestamps_separate_capture_recognition_publish_and_block_stale_resurrection(tmp_path):
    """Verify capture/recognition/publish timestamps are cleanly separated, and that a stale captured frame
    cannot gain control admission even when recognition_completed_at_monotonic and published_at_monotonic are fresh.
    """
    from automation_studio.navigation_scene_evidence import inspect_navigation_scene

    tpl_p = np.full((24, 24, 3), 180, dtype=np.uint8)
    tpl_p[6:18, 6:18] = (240, 60, 200)
    tpl_t = np.full((24, 24, 3), 180, dtype=np.uint8)
    tpl_t[6:18, 6:18] = (40, 210, 240)
    p_path = tmp_path / "p.png"
    t_path = tmp_path / "t.png"
    assert cv2.imwrite(str(p_path), cv2.cvtColor(tpl_p, cv2.COLOR_RGB2BGR))
    assert cv2.imwrite(str(t_path), cv2.cvtColor(tpl_t, cv2.COLOR_RGB2BGR))

    w, h = 640, 480
    canvas = np.full((h, w, 3), 24, dtype=np.uint8)
    canvas[200:224, 100:124] = tpl_p
    canvas[200:224, 400:424] = tpl_t

    cap_time = time.monotonic()

    def slow_capture(*, frame_id, region=None):
        return FrameSnapshot(
            width=w,
            height=h,
            pixel_format="RGB",
            data=canvas.tobytes(),
            bytes_per_line=w * 3,
            frame_id=frame_id,
            source="test_ts",
            provider_id="wgc_window",
            coordinate_space="window_client",
            region=(0, 0, w, h),
            captured_at_monotonic=cap_time,
            metadata={
                "captured_at_monotonic": cap_time,
                "materialization_id": "mat_ts",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
            },
        )

    source = UnifiedPerceptionSceneSource(
        profile=UnifiedPerceptionProfile(
            source_id="ts_src",
            coordinate_space="window_client",
            frame_max_age_ms=2000,
            state_ttl_ms=2000,
            event_ttl_ms=2000,
            observers=(
                DeclarativeObserverProfile(
                    observer_id="player", observer_type=RGB_PATCH_TEMPLATE_OBSERVER,
                    params={"template_path": str(p_path), "minimum_similarity": 0.90, "multi_instance": False},
                    output=ObserverOutputProfile(kind="entity_position", entity_role="player", entity_id="player"),
                ),
                DeclarativeObserverProfile(
                    observer_id="door", observer_type=RGB_PATCH_TEMPLATE_OBSERVER,
                    params={"template_path": str(t_path), "minimum_similarity": 0.90, "multi_instance": False},
                    output=ObserverOutputProfile(kind="entity_position", entity_role="target", entity_id="door"),
                ),
            ),
        ),
        capture_provider=slow_capture,
        run_id="run_ts",
        backend_id="wgc_window",
    )
    orig_observe = source.observer_registry.observe
    def slow_observe(frame, prof):
        if prof.observer_id == "door":
            time.sleep(0.11)
        return orig_observe(frame, prof)
    source.observer_registry.observe = slow_observe

    try:
        scene = source.observe_scene_state()
    finally:
        source.close()

    ts = scene["perception"]["cycle_timestamps"]
    assert abs(ts["captured_at_monotonic"] - cap_time) < 1e-6
    assert ts["captured_at_monotonic"] <= ts["recognition_started_at_monotonic"]
    assert ts["recognition_completed_at_monotonic"] >= ts["recognition_started_at_monotonic"] + 0.08
    assert ts["published_at_monotonic"] >= ts["recognition_completed_at_monotonic"]
    assert ts["recognition_elapsed_ms"] >= 80.0
    assert ts["capture_to_publish_ms"] >= ts["recognition_elapsed_ms"]

    # Even if a scene's captured_at_monotonic is 700ms old while recognition/publish timestamps look fresh,
    # control admission MUST still reject it (> 600ms control limit).
    res_stale = inspect_navigation_scene(scene, now_ms=cap_time * 1000.0 + 700.0, context_use="control")
    assert res_stale["ok"] is False and res_stale["reason"] == "NAVIGATION_SCENE_NOT_CURRENT"

    # And even if resolved_evidence.observed_at_monotonic were bumped to current while captured_at_monotonic is stale,
    # entity evidence check also refuses stale resurrection via min(obs_ms, captured_ms).
    for ev in scene["perception"]["resolved_evidence"]:
        ev["observed_at_monotonic"] = cap_time + 0.65
    scene["perception"]["frame_manifest"]["captured_at_monotonic"] = cap_time
    res_bumped = inspect_navigation_scene(scene, now_ms=cap_time * 1000.0 + 650.0, context_use="control")
    assert res_bumped["ok"] is False and res_bumped["reason"] in {
        "NAVIGATION_SCENE_NOT_CURRENT",
        "NAVIGATION_ENTITY_EVIDENCE_EXPIRED",
    }


def test_latched_room_transition_with_new_player_spawn_routes_to_target_lost_not_failure(tmp_path):
    """Crossing a portal into a new room may yield a fresh player track_id with the old door gone.
    1) While M-Latch is active, inspect_navigation_scene fail-closes as latched_target_transition (NAVIGATION_TARGET_MISSING),
       never NAVIGATION_TASK_IDENTITY_CHANGED (unless capture/window lineage changed);
    2) DNF universal blueprint wires move.identity_lost_released -> wait.exec_in while keeping move.failure -> failed.
    """
    from copy import deepcopy
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.navigation_scene_evidence import inspect_navigation_scene

    tpl_p = np.full((24, 24, 3), 180, dtype=np.uint8)
    tpl_p[6:18, 6:18] = (240, 60, 200)
    tpl_t = np.full((24, 24, 3), 180, dtype=np.uint8)
    tpl_t[6:18, 6:18] = (40, 210, 240)
    p_path = tmp_path / "p.png"
    t_path = tmp_path / "t.png"
    assert cv2.imwrite(str(p_path), cv2.cvtColor(tpl_p, cv2.COLOR_RGB2BGR))
    assert cv2.imwrite(str(t_path), cv2.cvtColor(tpl_t, cv2.COLOR_RGB2BGR))

    w, h = 640, 480
    cap_time = [time.monotonic()]
    show_door = [True]

    def cap_fn(*, frame_id, region=None):
        canvas = np.full((h, w, 3), 24, dtype=np.uint8)
        canvas[200:224, 100:124] = tpl_p
        if show_door[0]:
            canvas[200:224, 400:424] = tpl_t
        return FrameSnapshot(
            width=w, height=h, pixel_format="RGB", data=canvas.tobytes(), bytes_per_line=w * 3,
            frame_id=frame_id, source="test_room_spawn", provider_id="wgc_window",
            coordinate_space="window_client", region=(0, 0, w, h), captured_at_monotonic=cap_time[0],
            metadata={
                "materialization_id": "mat_room", "source_generation": 1,
                "backend_generation": 1, "device_generation": 1, "window_generation": 1,
                "captured_window_hwnd": "393448",
            },
        )

    source = UnifiedPerceptionSceneSource(
        profile=UnifiedPerceptionProfile(
            source_id="room_src",
            coordinate_space="window_client",
            observers=(
                DeclarativeObserverProfile(
                    observer_id="player", observer_type=RGB_PATCH_TEMPLATE_OBSERVER,
                    params={"template_path": str(p_path), "minimum_similarity": 0.90, "multi_instance": False},
                    output=ObserverOutputProfile(kind="entity_position", entity_role="player", entity_id="player"),
                ),
                DeclarativeObserverProfile(
                    observer_id="door", observer_type=RGB_PATCH_TEMPLATE_OBSERVER,
                    params={"template_path": str(t_path), "minimum_similarity": 0.90, "multi_instance": False},
                    output=ObserverOutputProfile(kind="entity_position", entity_role="target", entity_id="door"),
                ),
            ),
        ),
        capture_provider=cap_fn,
        run_id="run_room",
        backend_id="wgc_window",
        temporal_scene_profile=TemporalSceneStateProfile(enabled=True, loss_tolerance_frames=3),
    )
    try:
        s1 = source.observe_scene_state()
        adm1 = inspect_navigation_scene(s1, now_ms=cap_time[0] * 1000.0 + 10.0, context_use="control")
        assert adm1["ok"] is True
        expected_id = deepcopy(adm1["identity"])
        old_player_track = expected_id["player_track_id"]

        show_door[0] = False
        cap_time[0] += 0.05
        s2 = deepcopy(source.observe_scene_state())
        # Simulate new-room player track_id re-spawn after blackout while old door disappeared
        for ent in s2["entities"]:
            if ent.get("role") == "player":
                ent["track_id"] = "track_new_room_spawn"
        s2["perception"]["temporal_scene_state"]["role_selections"]["player"]["track_id"] = "track_new_room_spawn"
        tracks = s2["perception"]["temporal_scene_state"].get("tracks") or {}
        for tr in (tracks.values() if isinstance(tracks, dict) else tracks):
            if tr.get("role") == "player":
                tr["track_id"] = "track_new_room_spawn"
        assert old_player_track != "track_new_room_spawn"

        adm_spawn = inspect_navigation_scene(
            s2, now_ms=cap_time[0] * 1000.0 + 10.0,
            expected_identity=expected_id, allow_target_occlusion=True, context_use="control",
        )
        assert adm_spawn["ok"] is False and adm_spawn["input_authority"] is False
        assert adm_spawn["reason"] == "NAVIGATION_TARGET_MISSING"
        assert adm_spawn.get("latched_target_transition") is True

        # Window/lineage mismatch must still fail closed as NAVIGATION_TASK_IDENTITY_CHANGED
        s2_bad_hwnd = deepcopy(s2)
        s2_bad_hwnd["perception"]["frame_manifest"]["metadata"]["captured_window_hwnd"] = "999999"
        adm_hwnd = inspect_navigation_scene(
            s2_bad_hwnd, now_ms=cap_time[0] * 1000.0 + 10.0,
            expected_identity=expected_id, allow_target_occlusion=True, context_use="control",
        )
        assert adm_hwnd["ok"] is False and adm_hwnd["reason"] == "NAVIGATION_TASK_IDENTITY_CHANGED"
        assert not adm_hwnd.get("latched_target_transition")
    finally:
        source.close()

    compiled = compile_saved_blueprint_product(
        str(Path(__file__).resolve().parents[1] / "examples" / "dnf_universal_adventure_runner.blueprint_v2.json")
    )
    move_edges = {(e.src_port, e.dst_node, e.dst_port) for e in compiled.plan.edges if e.kind == "exec" and e.src_node == "move"}
    assert ("identity_lost_released", "wait", "exec_in") in move_edges
    assert ("target_lost", "wait", "exec_in") in move_edges
    assert ("observation_lost_before_input", "wait", "exec_in") in move_edges
    assert ("failure", "failed", "exec_in") in move_edges
