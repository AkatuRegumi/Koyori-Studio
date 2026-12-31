"""X1–X3: no real input, no application state, no external assets."""
from __future__ import annotations

import json

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
from automation_studio.blueprint_v2 import save_blueprint_v2
from automation_studio.capture_backend_v2_runtime import CaptureBackendV2Config, CaptureBackendV2Session
from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor, GpuSyncDescriptor
from automation_studio.output_dispatch_final_admission import evaluate_output_dispatch_final_admission
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.scene_state_source import compare_scene_state_recency, project_scene_state_age_validity
from automation_studio.semantic_navigation_target import (
    SemanticNavigationTargetQuery, evaluate_camera_navigation_step, resolve_semantic_navigation_target,
    search_plan_candidate_directions,
)
from automation_studio.unified_perception import UnifiedPerceptionProfile, UnifiedPerceptionSceneSource
from automation_studio.temporal_scene_state import TemporalSceneStateProfile, TemporalSceneStateTracker
from tools.dynamic_unfamiliar_arena_exam import (
    CHASE_BUDGET_MS, CHASE_FRAME_LIMIT,
    NumberedCamera, _Panel, _Panorama, _chase_project, _panel_project, chase_summary, run_chase, run_panel,
)


@pytest.mark.parametrize("case", ["reorder", "gone", "rebound", "drift", "stalled"])
def test_historical_selection_uses_only_current_pixels(tmp_path, case):
    score = run_panel(tmp_path, case)
    print("X1", json.dumps(score))
    assert score["released"] and score["old_position_clicks"] == 0
    assert score["hits"] == len(score["clicks"])
    assert score["frames"] == (3 if case == "drift" else 2)
    if case == "reorder":
        assert score["ok"] and score["clicks"] == [score["new"]]
    else:
        assert not score["ok"] and score["clicks"] == []
    if case == "drift":
        assert score["located"] == score["new"]
        assert score["admissions"] == [("cancelled_before_issue", "target_moved_beyond_revalidation_budget_at_issue")]
    if case == "gone":
        assert score["proof"] in {"SCENE_TARGET_CURRENT_IDENTITY_REQUIRED", "SCENE_TARGET_NOT_CURRENT_TRACK"}
    if case == "rebound":
        assert score["proof"] == "SCENE_TARGET_GENERATION_CHANGED"
    if case == "stalled":
        assert score["stalls"] == 1 and "source_frame_stalled" in score["error"]


@pytest.mark.parametrize("drift", [0, 5])
def test_authored_click_offset_cannot_mask_actual_motion(tmp_path, drift):
    class OffsetPanel(_Panel):
        def _position(self):
            x, y = super()._position()
            return x + (drift if self.ms >= 60 else 0), y

    display = OffsetPanel(29, "stationary")
    project = _panel_project("stationary")
    next(n for n in project.nodes if n.id == "locate").params["offset_x"] = 5
    result = display.run(tmp_path, project)
    proof = result.input_results["click"]["metadata"]["output_dispatch_final_admission"]
    assert result.ok == (drift == 0) and display.released
    if drift:
        assert not display.clicks and proof["reason"] == "target_moved_beyond_revalidation_budget_at_issue"
    else:
        assert display.clicks == [(display.new[0] + 5, display.new[1])] and proof["outcome"] == "admitted"


def test_dispatch_rejects_a_distant_replacement_with_the_same_label(tmp_path):
    display = _Panel(12, "drift")
    result = display.run(tmp_path, _panel_project("drift"))
    selected = result.action_targets["locate"]["metadata"]["entity_evidence_admission"]["entity"]
    latest = result.data_outputs["late"]["scene_state"]
    replacement, = (e for e in latest["entities"] if e["entity_id"] == selected["entity_id"])
    assert replacement["track_id"] != selected["track_id"] and replacement["visible"]
    proof = result.input_results["click"]["metadata"]["output_dispatch_final_admission"]
    assert (proof["outcome"], proof["reason"]) == (
        "cancelled_before_issue", "target_invalidated_by_newer_scene_at_issue")
    assert not result.ok and not display.clicks and display.released


def test_failed_newer_observation_does_not_fall_back_to_a_previous_success(tmp_path):
    display = _Panel(29, "stalled")
    project = _panel_project("stalled")
    project.edges[1].src_port = "failure"
    result = display.run(tmp_path, project, stall_ms=100)
    assert not result.ok and display.released and not display.clicks
    assert result.data_outputs["history"]["result"]["ok"]
    assert not result.data_outputs["current"]["result"]["ok"]
    assert result.data_outputs["locate"]["target"] is None


def test_replay_clock_is_dry_run_only_and_does_not_suspend_the_issue_deadline(tmp_path):
    class DelayedPanel(_Panel):
        def elapse(self, event):
            super().elapse(event)
            if event["event"] == "node_exit" and event["node_id"] == "locate":
                self.ms += 501

    display = DelayedPanel(29, "reorder")
    result = display.run(tmp_path, _panel_project("reorder"))
    proof = result.input_results["click"]["metadata"]["output_dispatch_final_admission"]
    assert proof["outcome"] == "cancelled_before_issue"
    assert proof["reason"] == "target_deadline_expired_at_issue"
    assert 1000.5 < proof["issue_boundary_monotonic"] < 1001
    assert not result.ok and display.released and not display.clicks

    project = _panel_project("reorder")
    project.settings.update(real_input=True, dry_run=False)
    path = tmp_path / "live.blueprint_v2.json"
    save_blueprint_v2(project, path)
    with pytest.raises(ValueError, match="REPLAY_CLOCK_REQUIRES_DRY_RUN"):
        run_saved_blueprint_product(path, services=RuntimeServiceBundle(
            dry_run_input_requested=True, replay_monotonic_fn=display.now))


def test_position_alone_cannot_replace_newer_current_evidence(tmp_path):
    display = _Panel(15, "stationary")
    result = display.run(tmp_path, _panel_project("stationary"))
    assert result.ok and display.clicks == [display.new]
    target = result.action_targets["locate"]
    first = result.data_outputs["history"]["scene_state"]["entities"][0]
    current = target["metadata"]["entity_evidence_admission"]["entity"]
    assert current["track_id"] == first["track_id"]
    appearance = current["visual_identity"]
    assert appearance["histogram"] == first["visual_identity"]["histogram"]
    assert appearance["frame_id"] == "2" and first["visual_identity"]["frame_id"] == "1"
    assert appearance["evidence_id"] != first["visual_identity"]["evidence_id"]
    assert appearance["bbox"]["y"] == display.new[1] - 7
    latest = result.data_outputs["late"]["scene_state"]
    assert target["metadata"]["source_frame_id"] == "2" and latest["frame_id"] == "3"
    for unavailable in (dict(latest, fresh=False), dict(latest, entities=latest["entities"] * 2),
                        dict(latest, perception=dict(latest["perception"], resolved_evidence=[]))):
        check = evaluate_output_dispatch_final_admission(
            {"action_target": target}, latest_scene_state=unavailable,
            issue_boundary_monotonic=latest["observed_at_ms"] / 1000 + .005)
        assert not check.admitted and check.outcome == "cancelled_before_issue"


def test_frozen_surface_deadline_still_applies_after_target_build(tmp_path):
    display = _Panel(15, "reorder")
    result = display.run(tmp_path, _panel_project("reorder"), stall_ms=100)
    target = result.action_targets["locate"]
    captured = target["metadata"]["source_frame_captured_at_monotonic"]
    check = evaluate_output_dispatch_final_admission(
        {"action_target": target}, issue_boundary_monotonic=captured + .101)
    assert not check.admitted and check.outcome == "cancelled_before_issue"
    assert check.reason == "target_deadline_expired_at_issue"


@pytest.mark.parametrize("gap_ms,continuous", [(80, False), (560, True), (810, False)])
def test_lone_component_cannot_claim_immediate_large_jump(gap_ms, continuous):
    tracker = TemporalSceneStateTracker(TemporalSceneStateProfile(
        enabled=True, association_distance_px=48, replacement_distance_px=160, max_retained_age_ms=750))

    source = dict(materialization_id="camera", coordinate_space="window_client",
                  source_generation=1, backend_generation=1, device_generation=1, window_generation=1)

    def sample(frame, time_ms, x):
        entity = dict(role="player", entity_id=f"body:{frame}", source_identity_scope="frame",
                      position=dict(x=x, y=24), confidence=.99)
        return tracker.update([entity], frame_id=str(frame), observed_at_ms=time_ms,
                              source_identity=source).current_entities[0]["track_id"]

    assert (sample(1, 1000, 10) == sample(2, 1000 + gap_ms, 90)) is continuous


@pytest.mark.parametrize("rate", [60, 24, 0])
def test_delivery_vs_render_cadence(rate):
    camera = NumberedCamera()
    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="numbered", provider_mode="injected", allow_real_capture=True,
            coordinate_space="screen", max_age_ms=250, track_source_liveness=True,
            max_source_stall_ms=100),
        capture_provider=camera.capture, product_clock=lambda: camera.clock)
    assert session.start().ok
    try:
        for tick in range(61):
            camera.clock = 1000.0 + tick / 60
            camera.sequence = 1 + tick  # delivered callback ID, even on a frozen surface
            camera.number = 1 + tick * rate // 60
            event, lease, _ = session.capture_and_acquire()
            if not rate and tick >= 6:
                assert not event.ok and event.reason == "source_frame_stalled" and lease is None
                continue
            assert event.ok and lease is not None
            try:
                assert camera.decoded(lease.frame.payload) == camera.number
            finally:
                lease.release("decoded")
        metrics = session.frame_delivery_metrics()
        print("X2", rate, json.dumps(metrics, sort_keys=True))
        assert metrics["delivered_frames"] == 61
        assert metrics["distinct_source_frames"] == rate + 1
        assert metrics["duplicate_source_frames"] == 60 - rate
        assert metrics["duplicate_ratio"] == pytest.approx((60 - rate) / 61)
        assert metrics["delivery_fps"] == pytest.approx(60)
        assert metrics["distinct_source_fps"] == pytest.approx(rate)
        assert metrics["source_stall_rejections"] == (0 if rate else 55)
        assert metrics["frame_age_p95_ms"] == pytest.approx({60: 3, 24: 36.333, 0: 86.333}[rate], abs=.01)
    finally:
        session.stop()


@pytest.mark.parametrize("new_lease", [True, False])
def test_gpu_surface_redelivery_cannot_refresh_or_strand_a_lease(new_lease):
    clock = 1000.
    releases = []

    def capture(*, frame_id, region=None):
        token = f"surface-{frame_id}" if new_lease else "shared"
        surface = GpuSurfaceDescriptor(
            surface_token=token, native_host_session_id="fixture", backend_id="gpu",
            backend_generation=1, source_generation=1, device_generation=1, window_generation=0,
            materialization_id="", adapter_luid="test", pixel_format="B8G8R8A8_UNORM",
            width=64, height=32, coordinate_space="screen", capture_region=(0, 0, 64, 32),
            sync=GpuSyncDescriptor("fence"), expires_at_monotonic=clock + 1)
        return FrameSnapshot(
            width=64, height=32, pixel_format=surface.pixel_format, frame_id=frame_id,
            captured_at_monotonic=clock, gpu_surface=surface,
            metadata={"host_frame_id": 7} if new_lease else {})

    session = CaptureBackendV2Session(
        CaptureBackendV2Config(backend_id="gpu", provider_mode="injected", allow_real_capture=True,
                               max_source_stall_ms=100),
        capture_provider=capture, product_clock=lambda: clock,
        frame_resource_releaser=lambda frame, reason: releases.append(frame.gpu_surface.surface_token))
    assert session.start().ok
    try:
        event, first, _ = session.capture_and_acquire()
        assert event.ok and first is not None and not first.frame.payload
        clock += .11
        event, late, _ = session.capture_and_acquire()
        assert not event.ok and event.reason == "source_frame_stalled" and late is None
        assert releases == (["surface-2"] if new_lease else [])
        assert session.release_lease(first.lease_id)
        assert session.frame_delivery_metrics()["duplicate_source_frames"] == 1
    finally:
        session.stop()
    assert releases == (["surface-2", "surface-1"] if new_lease else ["shared"])


def _numbered_source(camera):
    return UnifiedPerceptionSceneSource(
        profile=UnifiedPerceptionProfile.from_dict({
            "source_id": "numbered", "coordinate_space": "screen",
            "frame_max_age_ms": 500, "event_ttl_ms": 500, "state_ttl_ms": 500,
            "diagnostics": {"max_source_stall_ms": 100},
            "observers": [{
                "observer_id": "marker", "observer_type": "rgb_region_coverage",
                "params": {"sample_region": {"x": 4, "y": 4, "width": 8, "height": 8},
                           "target_rgb": [0, 0, 0], "tolerance": 5},
                "output": {"kind": "scalar_measurement", "scene_path": "measurements.marker"},
            }]}),
        capture_provider=camera.capture, run_id="numbered", backend_id="numbered",
        product_clock=lambda: camera.clock)


@pytest.mark.parametrize("frozen", ["number", "pixels", "no_sequence"])
def test_stalled_frame_cannot_renew_scene_or_lease(frozen):
    camera = NumberedCamera(sequence=None if frozen == "no_sequence" else 1)
    source = _numbered_source(camera)
    try:
        initial = source.observe_scene_state()
        camera.clock += .05
        if frozen == "pixels":
            camera.sequence += 1
        if frozen == "number":
            camera.number += 1
        duplicate = source.observe_scene_state()
        assert duplicate["fresh"] is True
        assert not compare_scene_state_recency(initial, duplicate).is_newer
        camera.clock += .06
        assert not project_scene_state_age_validity(duplicate, now_ms=camera.clock * 1000).is_current
        assert source.capture_session.acquire_latest()[0] is None
        with pytest.raises(RuntimeError, match="source_frame_stalled"):
            source.observe_scene_state()
        assert source.peek_latest_scene_state()["fresh"] is False
        camera.clock += .01
        camera.number += 1
        if camera.sequence is not None:
            camera.sequence += 1
        recovered = source.observe_scene_state()
        assert recovered["fresh"] and compare_scene_state_recency(initial, recovered).is_newer
    finally:
        source.capture_session.stop()


@pytest.mark.parametrize("advanced", [True, False])
def test_delayed_prefetch_never_revives_stale_evidence(advanced):
    camera = NumberedCamera(sequence=1)
    source = _numbered_source(camera)
    try:
        assert source.retain_latest_scene_state_for_next_provider(source.observe_scene_state())
        camera.clock += .15
        camera.sequence += 1
        if advanced:
            camera.number += 1
            payload = source.provider()
            assert payload["scene_state"]["fresh"] and str(payload["scene_state"]["frame_id"]) == "2"
            assert not payload["diagnostics"]["observation_barrier_prefetched_scene_state"]
        else:
            with pytest.raises(RuntimeError, match="source_frame_stalled"):
                source.provider()
        assert not source.diagnostics()["observation_barrier"]["prefetch_pending"]
    finally:
        source.capture_session.stop()


def test_new_generation_starts_its_own_pixel_history():
    camera = NumberedCamera(sequence=1)
    source = _numbered_source(camera)
    try:
        source.observe_scene_state()
        camera.clock += .15
        camera.window_generation += 1
        new_scene = source.observe_scene_state()
        assert new_scene["perception"]["frame_manifest"]["metadata"]["source_content_changed"] == "true"
    finally:
        source.capture_session.stop()


def test_alternating_repeated_id_and_repeated_pixels_do_not_renew_age():
    camera = NumberedCamera(sequence=1)
    source = _numbered_source(camera)
    try:
        source.observe_scene_state()
        camera.sequence += 1
        camera.clock += .06
        assert source.observe_scene_state()["fresh"]
        camera.number += 1
        camera.clock += .06
        with pytest.raises(RuntimeError, match="source_frame_stalled"):
            source.observe_scene_state()
    finally:
        source.capture_session.stop()


def test_search_never_repeats_a_blocked_or_already_observed_sector():
    scene = {"fresh": True, "frame_id": "12", "player": {"position": {"x": 99, "y": 50}}, "entities": []}
    previous = {"track_id": "beacon", "role": "target", "position": {"x": 110, "y": 50}}
    for seen, expected in [(("up", "down"), ("left",)), (("up", "down", "left"), ())]:
        query = SemanticNavigationTargetQuery(
            target_role="target", observed_sectors=seen, stop_radius_px=10,
            walkable_bounds=dict(x=0, y=0, width=100, height=100))
        missing = resolve_semantic_navigation_target(scene, query, previous_selection=previous)
        assert not missing.ok and missing.search_plan["execution_authority"] is False
        assert search_plan_candidate_directions(missing.search_plan) == expected
        assert missing.search_plan["max_search_steps"] == len(expected)


def test_forecast_can_lead_turn_but_never_grants_attack():
    scene = dict(frame_id="4", coordinate_space="window_client", fresh=True, observed_at_ms=1000,
                 viewport=dict(x=0, y=0, width=200, height=200),
                 player={"position": {"x": 100, "y": 180}},
                 entities=[dict(role="target", track_id="lock", visible=True,
                                bbox=dict(x=98, y=90, width=20, height=20))])
    track = dict(track_id="lock", last_seen_frame_id="4", velocity_px_per_s=dict(vx=2000, vy=0))
    scene["perception"] = {"temporal_scene_state": {"visible_tracks": [track]}}

    def evaluate(ms):
        return evaluate_camera_navigation_step(scene, now_ms=1010, target_role="target",
                                               prediction_ms=ms, gain_x=1, max_step_px=18, near_area=.02)

    assert evaluate(0)["safe_to_attack"]
    turn = evaluate(80)
    assert turn["decision"] == "turn" and turn["dx"] == 18 and not turn["safe_to_attack"]
    scene["entities"][0]["bbox"]["x"] = 104
    track["velocity_px_per_s"]["vx"] = -160
    assert not evaluate(80)["aligned"]  # only the forecast lies inside the deadzone
    scene["entities"] = []
    assert evaluate(80)["decision"] == "failure"


def test_no_search_without_coverage_or_permission_and_no_blind_attack(tmp_path):
    class Invisible(_Panorama):
        def _occluded(self):
            return True

    display = Invisible(47)
    result = display.run(tmp_path, _chase_project())
    assert not result.ok and result.trace[-1].detail == "SEARCH_BUDGET_EXHAUSTED"
    assert display.turns == display.tick == CHASE_FRAME_LIMIT
    assert display.shots == display.walks == 0 and display.released
    latest = result.data_outputs["sample"]["scene_state"]
    for scene, allow in [(latest, False), (dict(latest, fresh=False), True),
                         (dict(latest, perception=dict(latest["perception"], entity_observation_coverage={})), True)]:
        step = evaluate_camera_navigation_step(scene, target_role="target", now_ms=display.now() * 1000,
                                               search_on_loss=allow)
        assert not step["ok"] and not step["safe_to_attack"] and step["dx"] == step["dy"] == 0


def test_partial_intercept_at_cycle_limit_stops_without_firing(tmp_path):
    # The target is finally visible but still outside the deadzone at the old 48-tick limit.
    display = _Panorama(1009)
    project = _chase_project()
    project.nodes[0].params.update(max_cycles=48, max_dispatches=48)
    result = display.run(tmp_path, project)
    assert not result.ok and result.trace[-1].detail == "SEARCH_BUDGET_EXHAUSTED"
    assert display.tick == 48 and display.visible[-1] and display.walks > 0
    assert not display.shots and display.released


def test_unfamiliar_moving_panorama_from_pixels(tmp_path):
    # 47 used to sweep past the opening during the same two shutter frames every lap.
    # 265 travels in the sweep direction and exposes repeated under-steering.
    scores = [run_chase(tmp_path, seed) for seed in (*range(8), 17, 27, 43, 47, 265, 1009)]
    summary = chase_summary(scores)
    print("X3", json.dumps(summary, sort_keys=True))
    for score in scores:
        assert score["initially_unseen"] and score["searches"] > 0 and score["turns"] > 0
        assert score["reacquired"] > 0 and score["holds"] > 0 and score["advances"] > 0
        assert score["motion_during_decision_and_execution"]
        assert score["ok"] and score["hits"] == score["shots"] == 1 and score["released"], score
        assert len(score["dispatch_ms"]) == score["turns"] + score["advances"] + score["shots"]
    assert summary["passed"] == summary["released"] == len(scores)
    assert summary["hit_rate"] == 1 and summary["max_frames"] <= CHASE_FRAME_LIMIT
    assert summary["max_elapsed_replay_ms"] <= CHASE_BUDGET_MS
    assert summary["scene_to_dispatch_p95_host_ms"] > 0
    assert summary["framebus_worst_p95_replay_ms"] == pytest.approx(8)
