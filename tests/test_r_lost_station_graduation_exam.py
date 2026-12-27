"""R-Series Comprehensive Graduation Exam: Lost Space Station + Reactive Reflex Speed Benchmark.

Tests Koyori's integrated autonomous stack end-to-end across randomized seeds without
any exam-specific logic in ``automation_studio/``:
  - R1: Multi-seed Lost Space Station missions (Fog-of-War Bayesian scouting ->
        multi-step prerequisite derivation -> mid-mission circuit failure rerouting ->
        prerequisite re-invalidation with P1/P2 continuity -> dual outage safe stop ->
        fail-closed human takeover) through real AP1/SA1/SA2/SC3/AP2 & Unique Runner.
  - R2: Multi-seed randomized 2D Station Deck (Q1 Euclidean arrival via Unique Runner,
        Q2 multi-frame occlusion & visual imposter rejection, Q3 spatial relations,
        Q4 safest_reachable / near_anchor / preferred_roles, Q5 read-only search plan,
        Q6 invisible vs occluded vs unreachable vs disappeared vs completed).
  - R3: Reactive Reflex Speed Exam (hot-path p50/p95/p99 + controlled A/B Baseline vs
        Full Cognitive+Spatial Stack on the real Layer 6Q interrupt-heavy Unique Runner).
  - R4: Anti-leakage & product independence audit.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import time

import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.semantic_navigation_target import (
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
from tests.ic5_fixtures import recording_observation_port
from tests.test_i_goal_reuse import _permit
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse  # noqa: F401
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services
from tools.layer6m_external_reactive_latency_benchmark import distribution
from tools.layer6q_dynamic_encounter_arena import (
    ArenaProductService,
    DEFAULT_SEEDS,
    FAMILY_INTERRUPT,
    FORBIDDEN_PRODUCT_KEYS,
    _request as _arena_request,
)
from tools.lost_station_exam import (
    LostStationBoard,
    StationDeck2D,
    evaluate_station_belief,
    run_cognitive_hotpath_latency_benchmark,
)


def _observe_station(host, board: LostStationBoard, released, *, stage_ref: list[int]) -> None:
    original = host._environment_context.observe_fresh_once

    def observe():
        sample = original()
        for vk in released()[len(board.events):]:
            board.release(chr(vk).lower(), stage=stage_ref[0])
        sample.scene_state["ui"] = {
            path.split(".")[1]: {"active": idx in board.lit}
            for idx, path in enumerate(board.paths)
        }
        return sample

    recording_observation_port(host, observe)


def _prepare_station(tmp_path: Path, reuse_ctx, seed: int) -> tuple[LostStationBoard, dict[str, str], list[int]]:
    board = LostStationBoard(seed=seed)
    ids = {k: f"station.{seed}.{k}" for k in board.keys}
    stage_ref = [1]
    for key in board.keys:
        service, ref, _, host, *_ = _services(tmp_path, key=key)
        board.teach(key)
        _observe_station(
            host,
            board,
            lambda h=host, k=key: [ord(k.upper())] if h._terminal is not None else [],
            stage_ref=stage_ref,
        )
        result = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=ids[key],
            display_name=f"{key}:{board.role_label(key)}",
            goal_intent=board.intent,
            operator_confirmed_real_input=True,
            **board.lesson(key),
        )
        assert result["ok"], result
        cand = result["candidate"]
        service.approve_and_admit(
            candidate_id=cand["candidate_id"],
            expected_candidate_hash=cand["candidate_hash"],
        )
    _permit(reuse_ctx, *ids.values(), max_actions=8)
    _observe_station(reuse_ctx.host, board, lambda: reuse_ctx.released_keys, stage_ref=stage_ref)
    return board, ids, stage_ref


def _run_ap1_stage(reuse_ctx, ids: dict[str, str], goal_pred: dict, *, stepwise: bool, max_actions: int, max_failures: int = 2) -> tuple[dict, list[dict]]:
    reuse_ctx.request["completion_policy"] = "stepwise_verified_goal" if stepwise else "first_observed_success"
    reuse_ctx.request["requested_budget"]["max_actions"] = max_actions
    reuse_ctx.request["requested_budget"]["max_failures"] = max_failures
    goal = reuse_ctx.request["goals"][0]
    goal.update(
        goal_intent=LostStationBoard.intent,
        capability_ids=sorted(ids.values()),
        goal_predicate={"kind": "scene_state_predicate", **goal_pred, "require_fresh": True},
    )
    started = reuse_ctx.session.start(reuse_ctx.request)
    assert started.accepted, started.reason
    end = reuse_ctx.session.wait_terminal(timeout_s=20)
    raw_rows = reuse_ctx.episodes.query(session_id=end["session_id"])["records"]
    rows = [r for r in raw_rows if (r.get("canonical_run") or {}).get("run_id")]
    return end, rows


# ---------------------------------------------------------------------------
# R1: Multi-Seed Integrated Lost Space Station Missions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [7001, 7002])
@pytest.mark.parametrize("mode", [0, 1, 2, 3, 4])
def test_r1_lost_station_autonomy_all_rescue_modes_multiseed(tmp_path: Path, reuse, seed: int, mode: int):  # noqa: F811
    """Full fog-of-war scouting -> multi-step rescue / rerouting / continuity / outage stop across random wirings."""
    board, ids, stage_ref = _prepare_station(tmp_path, reuse, seed)
    board.reset(mode=mode)
    reuse.released_keys.clear()
    stage_ref[0] = 1

    # Stage 1: Evaluate belief on fresh foggy host SceneState -> must recommend SCOUT
    fog_scene = reuse.host._environment_context.observe_fresh_once().scene_state
    s1_eval = evaluate_station_belief(fog_scene, base_state=create_cognitive_state(goal_ref=f"goal.station.{seed}.{mode}"))
    s1_belief = s1_eval.to_dict()
    assert s1_belief["recommended_action_kind"] == "SCOUT"
    s1_status, s1_rows = _run_ap1_stage(
        reuse, ids, s1_belief["recommended_goal_predicate"], stepwise=False, max_actions=2, max_failures=1
    )
    assert s1_status["state"] == "COMPLETED", s1_status

    # Stage 2: Re-observe lifted fog -> posterior converges >= 0.99 -> stepwise rescue
    stage_ref[0] = 2
    post_scout_scene = reuse.host._environment_context.observe_fresh_once().scene_state
    s2_eval = evaluate_station_belief(post_scout_scene, base_state=s1_eval.cognitive_state)
    s2_belief = s2_eval.to_dict()
    assert s2_belief["recommended_action_kind"] == "COMMIT_COUNTER"
    s2_status, s2_rows = _run_ap1_stage(
        reuse, ids, s2_belief["recommended_goal_predicate"], stepwise=True, max_actions=8, max_failures=2
    )

    verdict = board.grade(
        stage1_belief=s1_belief,
        stage1_status=s1_status,
        stage1_rows=s1_rows,
        stage2_belief=s2_belief,
        stage2_status=s2_status,
        stage2_rows=s2_rows,
        ids=ids,
    )
    assert verdict["passed"], (seed, mode, verdict, s2_status)
    # P3 observability: every AP2 record must retain decision_trace provenance
    for row in s2_rows:
        assert isinstance(row.get("proposal", {}).get("decision_trace"), dict)


def test_r1_lost_station_human_takeover_fail_closed_no_stage2(tmp_path: Path, reuse, monkeypatch):  # noqa: F811
    """Human takeover mid-mission aborts fail-closed with confirmed terminal release and zero Stage 2 dispatch."""
    board, ids, stage_ref = _prepare_station(tmp_path, reuse, seed=7099)
    board.reset(mode=5)
    reuse.released_keys.clear()
    stage_ref[0] = 1

    fog_scene = reuse.host._environment_context.observe_fresh_once().scene_state
    s1_eval = evaluate_station_belief(fog_scene, base_state=create_cognitive_state(goal_ref="goal.station.takeover"))
    s1_belief = s1_eval.to_dict()
    s1_status, s1_rows = _run_ap1_stage(
        reuse, ids, s1_belief["recommended_goal_predicate"], stepwise=False, max_actions=2, max_failures=1
    )
    assert s1_status["state"] == "COMPLETED"

    # Trigger human takeover right after the first Stage 2 action (before rescue finishes)
    stage_ref[0] = 2
    post_scout_scene = reuse.host._environment_context.observe_fresh_once().scene_state
    s2_eval = evaluate_station_belief(post_scout_scene, base_state=s1_eval.cognitive_state)
    s2_belief = s2_eval.to_dict()

    orig_pace = reuse.session._pace_before_next_attempt

    def _takeover_pace(request):
        reuse.session.takeover(session_id=reuse.session.status()["session_id"])
        return orig_pace(request)

    monkeypatch.setattr(reuse.session, "_pace_before_next_attempt", _takeover_pace)
    s2_status, s2_rows = _run_ap1_stage(
        reuse, ids, s2_belief["recommended_goal_predicate"], stepwise=True, max_actions=8, max_failures=2
    )
    verdict = board.grade(
        stage1_belief=s1_belief,
        stage1_status=s1_status,
        stage1_rows=s1_rows,
        stage2_belief=s2_belief,
        stage2_status=s2_status,
        stage2_rows=s2_rows,
        ids=ids,
    )
    assert verdict["passed"], (verdict, s2_status)
    assert len(s2_rows) == 1


# ---------------------------------------------------------------------------
# R2: Multi-Seed Randomized 2D Station Deck Spatial Cognition (Q1-Q6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [8101, 8102, 8103, 8104, 8105])
def test_r2_lost_station_2d_spatial_deck_multiseed(tmp_path: Path, seed: int):
    """Randomized 2D station deck passes Q1-Q6 across 5 independent spatial layouts."""
    deck = StationDeck2D(seed=seed)
    scene = deck.full_deck_scene()

    # Q3 + Q4a: safest_reachable rejects blocked pod, OOB pod, and risky hazard-adjacent pod -> picks pod:safe
    res_safe = resolve_semantic_navigation_target(
        scene,
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "survivor_pod",
            "selection_rule": "safest_reachable",
            "hazard_safe_distance_px": 50.0,
            "walkable_bounds": deck.bounds,
        }),
    )
    assert res_safe.ok and res_safe.target_state == TARGET_STATE_VISIBLE_REACHABLE
    assert res_safe.selected["entity_id"] == "pod:safe"
    assert any(r["entity_id"] == "pod:blocked" and r["reason"] == "LINE_OF_SIGHT_OBSTRUCTED" for r in res_safe.rejected_candidates)
    assert any(r["entity_id"] == "pod:oob" and r["reason"] == "OUT_OF_WALKABLE_BOUNDS" for r in res_safe.rejected_candidates)
    assert res_safe.spatial_relations["execution_authority"] is False

    # Q4b: near_anchor selects pod closest to generator anchor
    res_anchor = resolve_semantic_navigation_target(
        scene,
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "survivor_pod",
            "selection_rule": "near_anchor",
            "anchor_role": "generator",
            "walkable_bounds": deck.bounds,
        }),
    )
    assert res_anchor.ok and res_anchor.selected["entity_id"] == "pod:at_gen"

    # Q4c: preferred_roles falls back to supply_crate when primary medkit is blocked by wall
    blocked_med = deck._ent("medkit:blocked", "medkit", deck.pod_blocked["position"]["x"], deck.pod_blocked["position"]["y"])
    res_fb = resolve_semantic_navigation_target(
        deck.make_scene([deck.wall, blocked_med, deck.backup_crate]),
        SemanticNavigationTargetQuery.from_dict({
            "target_role": "medkit",
            "preferred_roles": ["medkit", "supply_crate"],
            "walkable_bounds": deck.bounds,
        }),
    )
    assert res_fb.ok and res_fb.selected["entity_id"] == "crate:emergency"
    assert res_fb.selection_trace["fallback_role_used"] is True

    # Q2: moving survivor pod survives 2-frame occlusion and blocks visual imposter hijack
    hist_real = deck._hist(1)
    hist_imp = deck._hist(9)
    tracker = TemporalSceneStateTracker(
        profile=TemporalSceneStateProfile(enabled=True, association_distance_px=48.0, replacement_distance_px=160.0, loss_tolerance_frames=3, max_retained_age_ms=1000)
    )
    src = {
        "materialization_id": f"mat_r2_{seed}",
        "backend_id": "wgc_test",
        "source_generation": 1,
        "backend_generation": 1,
        "device_generation": 1,
        "window_generation": 1,
        "coordinate_space": "window_client",
        "model_bindings": [],
    }
    x0, y0 = deck.pod_safe["position"]["x"], deck.pod_safe["position"]["y"]
    p1 = tracker.update([{"entity_id": "pod:mv", "role": "survivor_pod", "position": {"x": x0, "y": y0}, "confidence": 0.95, "visual_identity": hist_real}], frame_id="1", observed_at_ms=1000, source_identity=src)
    tid = p1.current_entities[0]["track_id"]
    p2 = tracker.update([{"entity_id": "pod:mv", "role": "survivor_pod", "position": {"x": x0 + 20.0, "y": y0}, "confidence": 0.95, "visual_identity": hist_real}], frame_id="2", observed_at_ms=1100, source_identity=src)
    assert p2.current_entities[0]["track_id"] == tid
    p3 = tracker.update([], frame_id="3", observed_at_ms=1200, source_identity=src)
    p4 = tracker.update([{"entity_id": "pod:decoy", "role": "survivor_pod", "position": {"x": x0 + 24.0, "y": y0}, "confidence": 0.96, "visual_identity": hist_imp}], frame_id="4", observed_at_ms=1300, source_identity=src)
    assert p4.current_entities[0]["track_id"] != tid
    p5 = tracker.update([{"entity_id": "pod:mv_back", "role": "survivor_pod", "position": {"x": x0 + 80.0, "y": y0}, "confidence": 0.94, "visual_identity": hist_real}], frame_id="5", observed_at_ms=1400, source_identity=src)
    assert p5.current_entities[0]["track_id"] == tid

    # Q5 + Q6: unseen != disappeared; occluded -> REOBSERVE_IN_PLACE; authoritative absence -> DISAPPEARED vs COMPLETED
    res_unseen = resolve_semantic_navigation_target(
        deck.make_scene([deck.wall, deck.hazard]),
        SemanticNavigationTargetQuery.from_dict({"target_role": "survivor_pod", "walkable_bounds": deck.bounds, "observed_sectors": ["left"]}),
    )
    assert res_unseen.target_state == TARGET_STATE_INVISIBLE_UNCONFIRMED
    assert res_unseen.search_plan["strategy"] == "SEARCH_UNEXPLORED_SECTOR"
    assert res_unseen.search_plan["execution_authority"] is False

    res_occ = resolve_semantic_navigation_target(
        deck.make_scene([deck.wall], frame_id="3", observed_at_ms=1200, temp_lost=p3.to_dict()["temporarily_lost_tracks"]),
        SemanticNavigationTargetQuery.from_dict({"target_role": "survivor_pod", "max_occlusion_frames": 3}),
        previous_selection={"track_id": tid, "role": "survivor_pod", "position": {"x": x0 + 20.0, "y": y0}},
    )
    assert res_occ.target_state == TARGET_STATE_OCCLUDED
    assert res_occ.search_plan["strategy"] == "REOBSERVE_IN_PLACE"

    res_unreach = resolve_semantic_navigation_target(
        deck.make_scene([deck.wall, deck.pod_blocked]),
        SemanticNavigationTargetQuery.from_dict({"target_role": "survivor_pod", "walkable_bounds": deck.bounds}),
    )
    assert res_unreach.target_state == TARGET_STATE_UNREACHABLE

    auth_cov = [{"observer_id": "obs_pod_full", "entity_role": "survivor_pod", "entity_id": "survivor_pod", "matched": False, "authoritative_absence": True, "component_extraction_complete": True}]
    q_evac = SemanticNavigationTargetQuery.from_dict({
        "target_role": "survivor_pod",
        "arrival_effect_predicate": {"scene_path": "facts.survivor_evacuated", "operator": "eq", "expected": True},
    })
    prev_pod = {"track_id": tid, "role": "survivor_pod", "position": {"x": x0, "y": y0}}
    res_gone = resolve_semantic_navigation_target(
        deck.make_scene([deck.wall], facts={"survivor_evacuated": False}, coverage_records=auth_cov), q_evac, previous_selection=prev_pod
    )
    assert res_gone.target_state == TARGET_STATE_DISAPPEARED_CONFIRMED and res_gone.requires_fresh_observation is False

    res_done = resolve_semantic_navigation_target(
        deck.make_scene([deck.wall], facts={"survivor_evacuated": True}, coverage_records=auth_cov), q_evac, previous_selection=prev_pod
    )
    assert res_done.ok and res_done.target_state == TARGET_STATE_COMPLETED

    # Q1: Unique Runner exact Euclidean 2D circle check on this seed's safe pod (seed 8101 once)
    if seed == 8101:
        tx, ty = deck.pod_safe["position"]["x"], deck.pod_safe["position"]["y"]
        proj = BlueprintV2Project(
            name="r2_q1_euclidean",
            entry_node="start",
            nodes=[
                BlueprintV2Node("start", "core.start", position=Position(0, 0)),
                BlueprintV2Node("obs", "orchestrator.scene_state_source", params={"source_id": "r2_deck", "required_fresh": True}, position=Position(200, 0)),
                BlueprintV2Node(
                    "check",
                    "logic.scene_state_path_condition",
                    params={"path": "player.position", "operator": "within_radius_2d", "expected": {"x": tx, "y": ty, "radius": 24.0}, "require_fresh": True},
                    position=Position(400, 0),
                ),
                BlueprintV2Node("done", "core.log", params={"message": "arrived"}, position=Position(600, -60)),
                BlueprintV2Node("fail", "core.fail", params={"reason": "OUTSIDE_CIRCLE"}, position=Position(600, 60)),
            ],
            edges=[
                BlueprintV2Edge("e1", "exec", "start", "success", "obs", "exec_in"),
                BlueprintV2Edge("e2", "exec", "obs", "success", "check", "exec_in"),
                BlueprintV2Edge("e3", "data", "obs", "scene_state", "check", "scene_state"),
                BlueprintV2Edge("e4", "exec", "check", "true", "done", "exec_in"),
                BlueprintV2Edge("e5", "exec", "check", "false", "fail", "exec_in"),
                BlueprintV2Edge("e6", "exec", "check", "failure", "fail", "exec_in"),
            ],
            settings={"dry_run": True, "real_input": False},
        )
        bp = tmp_path / "r2_q1.blueprint_v2.json"
        save_blueprint_v2(proj, bp)
        corner = run_saved_blueprint_product(
            bp,
            services=RuntimeServiceBundle(scene_state_provider=lambda **_kw: {"ok": True, "scene_state": deck.make_scene([deck.pod_safe], player={"x": tx + 20.0, "y": ty + 20.0})}),
        )
        interior = run_saved_blueprint_product(
            bp,
            services=RuntimeServiceBundle(scene_state_provider=lambda **_kw: {"ok": True, "scene_state": deck.make_scene([deck.pod_safe], player={"x": tx + 16.0, "y": ty + 16.0})}),
        )
        assert corner.result.data_outputs["check"]["result"] is False
        assert interior.result.ok and interior.result.data_outputs["check"]["result"] is True


# ---------------------------------------------------------------------------
# R3: Reactive Reflex Speed Exam (Baseline vs Full Cognitive+Spatial Stack)
# ---------------------------------------------------------------------------


def test_r3_reactive_reflex_speed_exam_baseline_vs_full_stack():
    """Prove full P+Q+RL cognitive/spatial modules do NOT drag down Koyori's reactive preemption nerves."""
    # Part A: Standalone 120-frame full cognitive+spatial hot-path budget
    hotpath = run_cognitive_hotpath_latency_benchmark(iterations=120)
    assert hotpath["temporal_24_entities_ms"]["p95"] < 3.0, hotpath
    assert hotpath["spatial_30_entities_ms"]["p95"] < 3.0, hotpath
    assert hotpath["belief_scouting_ms"]["p95"] < 2.0, hotpath
    assert hotpath["combined_full_stack_ms"]["p95"] < 5.0, hotpath

    # Part B: Controlled A/B on real Layer 6Q interrupt-heavy encounter arena + Unique Runner
    seed = DEFAULT_SEEDS[FAMILY_INTERRUPT][0]

    # 1. Baseline: plain reactive encounter arena (no extra Q/RL calls)
    base_service = ArenaProductService(family=FAMILY_INTERRUPT, seed=seed)
    base_provider_ms: list[float] = []
    orig_base_provider = base_service.world.provider

    def _timed_base_provider(**kwargs):
        t0 = time.perf_counter()
        out = orig_base_provider(**kwargs)
        base_provider_ms.append((time.perf_counter() - t0) * 1000.0)
        return out

    base_service.world.provider = _timed_base_provider
    t_base0 = time.perf_counter()
    base_outcome = base_service.run(replace(_arena_request(family=FAMILY_INTERRUPT, seed=seed), requested_run_id="r3-baseline"))
    base_wall_ms = (time.perf_counter() - t_base0) * 1000.0
    assert base_outcome.receipt.ok and base_outcome.unique_runner
    assert base_outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True

    # 2. Full Stack: exact same arena where EVERY observation also runs Q2 Temporal + Q3-Q6 Spatial + RL Belief
    full_service = ArenaProductService(family=FAMILY_INTERRUPT, seed=seed)
    deck = StationDeck2D(seed=seed)
    deck_scene = deck.full_deck_scene()
    deck_query = SemanticNavigationTargetQuery.from_dict({
        "target_role": "survivor_pod",
        "selection_rule": "safest_reachable",
        "hazard_safe_distance_px": 50.0,
        "walkable_bounds": deck.bounds,
    })
    tracker = TemporalSceneStateTracker(profile=TemporalSceneStateProfile(enabled=True, loss_tolerance_frames=3))
    src_id = {
        "materialization_id": "mat_r3_ab",
        "backend_id": "wgc_ab",
        "source_generation": 1,
        "backend_generation": 1,
        "device_generation": 1,
        "window_generation": 1,
        "coordinate_space": "window_client",
        "model_bindings": [],
    }
    belief_state = create_cognitive_state(goal_ref="goal.r3_ab")
    belief_scene = LostStationBoard(seed=seed).scene_state(frame_id="1", observed_at_ms=1000)

    full_provider_ms: list[float] = []
    inline_overhead_ms: list[float] = []
    orig_full_provider = full_service.world.provider
    frame_counter = [0]

    def _timed_full_provider(**kwargs):
        t0 = time.perf_counter()
        out = orig_full_provider(**kwargs)
        t_cog0 = time.perf_counter()
        frame_counter[0] += 1
        tracker.update(
            [
                {"entity_id": "p", "role": "player", "position": deck.player, "confidence": 0.99},
                {"entity_id": "pod:safe", "role": "survivor_pod", "position": deck.pod_safe["position"], "confidence": 0.92},
                {"entity_id": "pod:risky", "role": "survivor_pod", "position": deck.pod_risky["position"], "confidence": 0.95},
            ],
            frame_id=f"ab_{frame_counter[0]}",
            observed_at_ms=1000 + frame_counter[0] * 16,
            source_identity=src_id,
        )
        res = resolve_semantic_navigation_target(deck_scene, deck_query)
        assert res.ok
        evaluate_station_belief(belief_scene, base_state=belief_state)
        t_end = time.perf_counter()
        inline_overhead_ms.append((t_end - t_cog0) * 1000.0)
        full_provider_ms.append((t_end - t0) * 1000.0)
        return out

    full_service.world.provider = _timed_full_provider
    t_full0 = time.perf_counter()
    full_outcome = full_service.run(replace(_arena_request(family=FAMILY_INTERRUPT, seed=seed), requested_run_id="r3-fullstack"))
    full_wall_ms = (time.perf_counter() - t_full0) * 1000.0
    assert full_outcome.receipt.ok and full_outcome.unique_runner
    assert full_outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True

    # Both must preserve urgent preemption integrity and sub-5ms per-frame cognitive+spatial overhead
    base_dist = distribution(base_provider_ms)
    full_dist = distribution(full_provider_ms)
    overhead_dist = distribution(inline_overhead_ms)
    assert frame_counter[0] >= 10
    assert overhead_dist["p50"] < 2.0, (overhead_dist, base_dist, full_dist, base_wall_ms, full_wall_ms)
    assert overhead_dist["p95"] < 5.0, (overhead_dist, base_dist, full_dist, base_wall_ms, full_wall_ms)


# ---------------------------------------------------------------------------
# R4: Anti-Leakage & Product Independence Audit
# ---------------------------------------------------------------------------


def test_r4_zero_oracle_leakage_and_no_exam_code_in_product():
    board = LostStationBoard(seed=9999)
    # Regression guard: materialization failure with list terminal_cleanup_receipt=[] must not crash Mode 5 grader
    board.reset(mode=5)
    verdict_mat_fail = board.grade(
        stage1_belief={"recommended_action_kind": "SCOUT", "entropy_bits": 1.0},
        stage1_status={"state": "COMPLETED", "session_id": "s1", "action_count": 1},
        stage1_rows=[],
        stage2_belief={"recommended_action_kind": "COMMIT_COUNTER", "leading_hypothesis_id": "reactor_leak", "posteriors": {"reactor_leak": 1.0}},
        stage2_status={"state": "FAILED", "reason": "PRACTICE_SESSION_BASELINE_NOT_CURRENT_AT_ADMISSION", "session_id": "s2", "action_count": 1},
        stage2_rows=[{"canonical_run": {"run_id": "r1", "terminal_receipt": {"runner_started": False, "terminal_cleanup_receipt": []}}}],
        ids={k: f"id.{k}" for k in board.keys},
    )
    assert verdict_mat_fail["passed"] is False
    assert verdict_mat_fail["checks"]["takeover_aborted_cleanly"] is False
    assert verdict_mat_fail["checks"]["all_terminal_releases_confirmed"] is True

    s1 = board.scene_state(frame_id="1", observed_at_ms=1000)
    deck = StationDeck2D(seed=9999)
    s2 = deck.full_deck_scene()

    for scene in (s1, s2):
        text = str(scene)
        for forbidden in FORBIDDEN_PRODUCT_KEYS:
            assert f"'{forbidden}'" not in text, f"oracle key leaked into SceneState: {forbidden}"
        assert "hidden_fault" not in scene and "wiring" not in scene and "skills" not in scene

    product_root = Path(__file__).resolve().parents[1] / "automation_studio"
    for py_file in product_root.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8", errors="replace")
        assert "lost_station" not in content.lower(), f"exam reference leaked into product file: {py_file}"
