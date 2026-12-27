from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import time
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.continuous_navigation_authoring import bind_navigation_goal
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway, KoyoriMcpGatewayError
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.practice_control_center import build_practice_goal_spec
from automation_studio.resident_local_control import (
    CONTROL_PRACTICE_PERMISSION_PROFILES,
    CONTROL_PRACTICE_SESSION_START,
    CONTROL_SAFETY_STATUS,
)
from automation_studio.semantic_navigation_target import SEMANTIC_NAVIGATION_TARGET_QUERY_SCHEMA
from automation_studio.supervised_autonomous_practice import (
    PRACTICE_COMPLETION_STEPWISE,
    PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS,
    SESSION_COMPLETED,
    SESSION_FAILED,
    SESSION_TAKEN_OVER,
)
from tests.ic5_fixtures import recording_observation_port
from tests.test_i_goal_reuse import _permit
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse  # noqa: F401
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services
from tools.lost_station_exam import LostStationBoard


# ---------------------------------------------------------------------------
# S0-1 & S0-2: Lost Station & Fog Exam Takeover Race, Strict Grader, Stage 1 Guard
# ---------------------------------------------------------------------------


def test_s0_mode5_grader_rejects_pre_dispatch_empty_and_unreceipted_events() -> None:
    board = LostStationBoard(seed=7101)
    board.reset(mode=5)
    ids = {k: f"exam.station.test.{k}" for k in board.keys}
    s1_belief = {"recommended_action_kind": "SCOUT", "entropy_bits": 1.0}

    # Case A: Pre-dispatch intercept (0 events, 0 receipts) must NOT pass as mid-execution takeover.
    verdict_empty = board.grade(
        stage1_belief=s1_belief,
        stage1_status={"state": "TAKEN_OVER", "reason": "OPERATOR_TAKEOVER_BEFORE_STAGE1", "action_count": 0},
        stage1_rows=[],
        stage2_belief=None,
        stage2_status=None,
        stage2_rows=[],
        ids=ids,
    )
    assert verdict_empty["passed"] is False
    assert verdict_empty["takeover_phase"] == "pre_dispatch_intercept"
    assert verdict_empty["checks"]["mid_execution_action_observed"] is False
    assert verdict_empty["checks"]["all_terminal_releases_confirmed"] is False

    # Case B: Key actually hit the board, but no canonical run receipt exists -> must FAIL!
    first_key = next(k for k in board.keys if board.skills[k][0] == 0)
    board.release(first_key, stage=1)
    verdict_unreceipted = board.grade(
        stage1_belief=s1_belief,
        stage1_status={"state": "TAKEN_OVER", "reason": "PRACTICE_SESSION_HUMAN_TAKEOVER", "action_count": 1},
        stage1_rows=[],
        stage2_belief=None,
        stage2_status=None,
        stage2_rows=[],
        ids=ids,
    )
    assert verdict_unreceipted["passed"] is False
    assert verdict_unreceipted["checks"]["receipts_account_for_events"] is False
    assert verdict_unreceipted["checks"]["all_terminal_releases_confirmed"] is False

    # Case C: Key hit the board AND matching canonical run receipt proves unique runner + release confirmed -> PASS!
    good_row = {
        "session_id": "session",
        "proposal": {"capability_ids": [ids[first_key]]},
        "postcondition": {"source_run_id": "run-takeover-1", "fresh_observation": True, "observed": True},
        "canonical_run": {
            "run_id": "run-takeover-1",
            "terminal_receipt": {
                "ok": True, "run_id": "run-takeover-1",
                "unique_runner": True,
                "identity_match": True,
                "terminal_cleanup_receipt": {"terminal_input_release_confirmed": True, "cleanup_complete": True},
            },
        }
    }
    def grade(row):
        return board.grade(stage1_belief=s1_belief,
            stage1_status={"state": "TAKEN_OVER", "session_id": "session", "action_count": 1},
            stage1_rows=[row], stage2_belief=None, stage2_status=None, stage2_rows=[], ids=ids)

    assert not grade(dict(good_row, session_id="other"))["passed"]
    assert not grade(dict(good_row, proposal={"capability_ids": ["wrong"]}))["passed"]
    verdict_mid = board.grade(
        stage1_belief=s1_belief,
        stage1_status={"state": "TAKEN_OVER", "session_id": "session", "reason": "PRACTICE_SESSION_HUMAN_TAKEOVER", "action_count": 1},
        stage1_rows=[good_row],
        stage2_belief=None,
        stage2_status=None,
        stage2_rows=[],
        ids=ids,
    )
    assert verdict_mid["passed"] is True
    assert verdict_mid["takeover_phase"] == "mid_execution_takeover"
    assert verdict_mid["checks"]["mid_execution_action_observed"] is True
    assert verdict_mid["checks"]["receipts_account_for_events"] is True
    assert verdict_mid["checks"]["all_terminal_releases_confirmed"] is True


def test_s0_mode5_takeover_races_and_budget_exhausted_stage1_guard_offscreen_qt(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from tools.lost_station_exam import _build_lost_station_window_class

    app = QApplication.instance() or QApplication([])
    Window = _build_lost_station_window_class()
    takeovers: list[str] = []
    stage2_belief_calls: list[int] = []

    class FakeController:
        def takeover_practice_session(self, *, session_id: str) -> dict[str, Any]:
            takeovers.append(session_id)
            return {"state": "STOPPING", "session_id": session_id}

        def evaluate_cognition_belief(self, **_kw) -> dict[str, Any]:
            stage2_belief_calls.append(1)
            return {"recommended_action_kind": "COMMIT_COUNTER"}

    win = Window(controller=FakeController(), folder=tmp_path / "exam", seed=7102)
    try:
        # Race 1: Stop clicked while Stage 1 start_practice_session is in flight (session_id == "").
        win.board.reset(mode=5)
        win.stage = 1
        win.session_id = ""
        win.takeover_requested = False
        win._takeover_sent_session_ids.clear()
        win._stop_session()
        assert takeovers == []
        win._on_session_started({"accepted": True, "session": {"session_id": "sess.stage1.late"}})
        assert takeovers == ["sess.stage1.late"]
        assert win.poll.isActive()
        win.poll.stop()

        # Race 2: Stage 1 completed cleanly -> session_id must be cleared before Stage 2 starts!
        takeovers.clear()
        win.board.reset(mode=5)
        key = next(k for k in win.board.keys if win.board.skills[k][0] == 0)
        win.board.release(key, stage=1)
        win.stage = 1
        win.session_id = "sess.stage1.old"
        win.takeover_requested = False
        win._takeover_sent_session_ids.clear()
        good_s1_status = {"state": "COMPLETED", "reason": "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS", "session_id": "sess.stage1.old"}
        good_s1_status["action_count"] = 1
        good_s1_rows = [dict(
            session_id="sess.stage1.old", proposal=dict(capability_ids=[win.ids[key]]),
            postcondition=dict(observed=True, fresh_observation=True, source_run_id="r1"),
            canonical_run=dict(run_id="r1", terminal_receipt=dict(
                run_id="r1", ok=True, unique_runner=True, identity_match=True,
                terminal_cleanup_receipt=dict(cleanup_complete=True, terminal_input_release_confirmed=True))),
        )]
        assert not win._stage1_scout_verified(good_s1_status, [dict(good_s1_rows[0], session_id="wrong")])
        win._on_collected((good_s1_status, good_s1_rows))
        assert win.stage == 2
        assert win.session_id == ""
        # Stop clicked while Stage 2 start is in flight: must NOT target sess.stage1.old!
        win._stop_session()
        assert takeovers == []
        win._on_session_started({"accepted": True, "session": {"session_id": "sess.stage2.late"}})
        assert takeovers == ["sess.stage2.late"]
        win.poll.stop()

        # Guard: Budget-exhausted Stage 1 (state=="COMPLETED", reason=="PRACTICE_SESSION_*_BUDGET_EXHAUSTED")
        # must NEVER advance into Stage 2!
        for exhausted_reason in ("PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED", "PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED"):
            win.board.reset(mode=0)
            win.stage = 1
            win.session_id = "sess.budget"
            win.takeover_requested = False
            win.stage1_belief = {"recommended_action_kind": "SCOUT", "entropy_bits": 1.0}
            win._on_collected((
                {"state": "COMPLETED", "reason": exhausted_reason, "session_id": "sess.budget"},
                [],
            ))
            assert win.stage == 1, f"{exhausted_reason} must not advance stage to 2"
            assert stage2_belief_calls == []
    finally:
        win.poll.stop()
        win.close()
        win.deleteLater()
        app.processEvents()


def test_s0_old_fog_exam_blocks_budget_exhausted_completed_stage1(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from tools.rl_base_live_exam import RLBaseLiveExamWindow

    app = QApplication.instance() or QApplication([])
    stage2_called: list[bool] = []
    failed_msgs: list[str] = []

    class FakeCtrl:
        pass

    fog_dir = tmp_path / "fog"
    fog_dir.mkdir(parents=True, exist_ok=True)
    win = RLBaseLiveExamWindow(controller=FakeCtrl(), folder=fog_dir)
    try:
        from unittest.mock import patch
        from PySide6.QtCore import QTimer
        win.run_fog_stage_2_belief = lambda: stage2_called.append(True)
        for mode in (4, 5):
            win.board.reset_mode(mode)
            win.board.release("h")
            win.fog_stage = 1
            win.terminal = dict(state="COMPLETED", reason=PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS, session_id="scout")
            receipt = dict(ok=True, unique_runner=True, identity_match=True, run_id="r",
                           terminal_cleanup_receipt=dict(cleanup_complete=True, terminal_input_release_confirmed=True))
            with patch.object(QTimer, "singleShot", lambda _, fn: fn()):
                win.on_collected([dict(session_id="scout", proposal=dict(capability_ids=[win.ids["h"]]),
                    canonical_run=dict(run_id="r", terminal_receipt=receipt),
                    postcondition=dict(source_run_id="r", fresh_observation=True, observed=True))])
        assert stage2_called == [True, True]
        stage2_called.clear()
        win.fail = lambda msg: failed_msgs.append(str(msg))
        for reason in ("PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED", "PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED"):
            win.board.reset_mode(3)
            win.fog_stage = 1
            win.terminal = {"state": "COMPLETED", "reason": reason}
            win.on_collected([])
            assert win.fog_stage == 0
            assert stage2_called == []
            assert failed_msgs and reason in failed_msgs[-1]
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()


# ---------------------------------------------------------------------------
# S0-3: Explicit within_radius_2d Planning & Continuous Navigation Authoring
# ---------------------------------------------------------------------------


def test_s0_explicit_within_radius_2d_plans_and_materializes_without_keyerror(tmp_path: Path) -> None:
    from tests.test_q_spatial_cognition_exam import PROJECT, _scene
    from tests.test_sa1_cognition_semantic_composition_activation import _context, _service

    template = load_blueprint_v2(PROJECT)
    template.edges = [e for e in template.edges if e.kind != "exec"]
    template.nodes = [n for n in template.nodes if n.id != "budget_exhausted"]
    for resource in template.resources:
        if resource.resource_type == "route_profile":
            pt = resource.value["routes"][0]["waypoints"][0]
            for key in ("x", "y", "arrival_radius_px"):
                pt.pop(key, None)

    sa1 = _service(tmp_path / "lib")
    ctx = _context()
    scene = _scene(20.0, 40.0, [])
    scene["navigation"] = {"target_position": {"x": 80.0, "y": 400.0}}
    explicit_pred = {
        "kind": "scene_state_predicate",
        "scene_path": "player.position",
        "operator": "within_radius_2d",
        "expected": {"x": 80.0, "y": 400.0, "radius": 24.0},
        "require_fresh": True,
    }
    act = sa1.activate(
        scene_state=scene,
        product_context=ctx,
        goal_ref=ctx.goal_id,
        goal_predicate=explicit_pred,
        goal_intent="reach_destination",
        composition_family="navigation",
        side_effect_policy="SEND_INPUT",
    )
    candidate = act.planning_result.get("runtime_candidate")
    assert isinstance(candidate, dict), act.planning_result
    assert candidate["params"]["movement_plane"] == "xy"
    assert candidate["target_x"] == 80.0 and candidate["target_y"] == 400.0

    # Materialize via bind_navigation_goal -> must NOT raise KeyError!
    bound = bind_navigation_goal(template, candidate)
    goal_node = next(n for n in bound.nodes if n.id == "goal_reached")
    assert goal_node.params["operator"] == "within_radius_2d"
    assert goal_node.params["expected"] == {"x": 80.0, "y": 400.0, "radius": 24.0}

    # Explicit arrival_effect_predicate with operator="within_radius_2d" must also succeed without KeyError!
    cand_with_effect = deepcopy(candidate)
    cand_with_effect["arrival_effect_predicate"] = {
        "scene_path": "player.position",
        "operator": "within_radius_2d",
        "expected": {"x": 80.0, "y": 400.0, "radius": 24.0},
    }
    bound_effect = bind_navigation_goal(template, cand_with_effect)
    effect_node = next(n for n in bound_effect.nodes if n.id == "goal_reached")
    assert effect_node.params["operator"] == "within_radius_2d"
    assert effect_node.params["expected"] == {"x": 80.0, "y": 400.0, "radius": 24.0}


# ---------------------------------------------------------------------------
# S1: Autonomous Target Search Loop (Official Verified Skills -> SA1 -> SA2 -> SC4 -> Unique Runner -> AP1 -> AP2)
# ---------------------------------------------------------------------------


class _S1SearchWorld:
    """Isolated 2D world updated ONLY when real Runner key releases arrive."""

    def __init__(
        self,
        *,
        target_sector: str = "left",
        appear_on_obs_count: int = 0,
        occlude_obs_window: tuple[int, int] | None = None,
    ) -> None:
        self.target_sector = target_sector
        self.appear_on_obs_count = appear_on_obs_count
        self.occlude_obs_window = occlude_obs_window
        self.explored: dict[str, bool] = {"right": False, "left": False, "up": False, "down": False}
        self.target_visible = bool(occlude_obs_window is not None)
        self.rescued = False
        self.events: list[str] = []
        self.obs_count = 0

    def reset_for_teach(self, *, key: str) -> None:
        self.explored = {"right": False, "left": False, "up": False, "down": False}
        self.target_visible = key == "e"
        self.rescued = False
        self.events.clear()
        self.obs_count = 0

    def on_release(self, key: str) -> None:
        k = key.lower()
        self.events.append(k)
        if k == "d":
            self.explored["right"] = True
            if self.target_sector == "right":
                self.target_visible = True
        elif k == "a":
            self.explored["left"] = True
            if self.target_sector == "left":
                self.target_visible = True
        elif k == "e":
            if self.target_visible:
                self.rescued = True

    def project_into_scene(self, scene_state: dict[str, Any]) -> None:
        self.obs_count += 1
        visible = self.target_visible
        if self.appear_on_obs_count > 0 and self.obs_count >= self.appear_on_obs_count:
            self.target_visible = True
            visible = True
        frame_id = str(scene_state.get("frame_id", ""))
        occluded_now = False
        if self.occlude_obs_window is not None:
            start_i, end_i = self.occlude_obs_window
            if start_i <= self.obs_count <= end_i:
                visible = False
                occluded_now = True
            elif self.obs_count > end_i:
                self.target_visible = True
                visible = True

        entities = [
            {
                "entity_id": "player.1",
                "track_id": "trk.player",
                "role": "player",
                "class_name": "player",
                "visible": True,
                "missing_frames": 0,
                "last_seen_frame_id": frame_id,
                "confidence": 0.99,
                "position": {"x": 200.0, "y": 200.0},
            }
        ]
        if visible:
            entities.append(
                {
                    "entity_id": "survivor.1",
                    "track_id": "trk.survivor",
                    "role": "survivor",
                    "class_name": "survivor",
                    "visible": True,
                    "missing_frames": 0,
                    "last_seen_frame_id": frame_id,
                    "confidence": 0.97,
                    "position": {"x": 210.0, "y": 200.0},
                }
            )
        scene_state["coordinate_space"] = "window_client"
        scene_state["player"] = {"position": {"x": 200.0, "y": 200.0}}
        scene_state["navigation"] = {
            "walkable_bounds": {"x": 0.0, "y": 0.0, "width": 700.0, "height": 400.0},
            "explored_sectors": dict(self.explored),
        }
        scene_state["entities"] = entities
        scene_state["facts"] = {"survivor_rescued": bool(self.rescued)}
        perception = scene_state.setdefault("perception", {})
        if isinstance(perception, dict):
            temporal = perception.setdefault("temporal_scene_state", {})
            if isinstance(temporal, dict):
                temporal["temporarily_lost_tracks"] = (
                    [
                        {
                            "entity_id": "survivor.1",
                            "track_id": "trk.survivor",
                            "role": "survivor",
                            "class_name": "survivor",
                            "position": {"x": 210.0, "y": 200.0},
                            "missing_frames": 1,
                        }
                    ]
                    if occluded_now
                    else []
                )
                temporal.setdefault("lost_tracks", [])


def _attach_s1_observer(host, world: _S1SearchWorld, released_fn) -> None:
    original = host._environment_context.observe_fresh_once

    def observe():
        sample = original()
        for vk in released_fn()[len(world.events):]:
            world.on_release(chr(vk).lower())
        world.project_into_scene(sample.scene_state)
        return sample

    recording_observation_port(host, observe)


def _install_s1_skills(tmp_path: Path, reuse_ctx, *, skill_specs: list[tuple[str, str, str, str]]) -> dict[str, str]:
    """Verify and admit skills through the official VerifiedGameplaySkillBindingService."""
    ids: dict[str, str] = {}
    for cap_id, key, intent, scene_path in skill_specs:
        teach_world = _S1SearchWorld(target_sector="right" if key == "d" else "left")
        teach_world.reset_for_teach(key=key)
        service, ref, _, host, *_ = _services(tmp_path, key=key)
        _attach_s1_observer(
            host,
            teach_world,
            lambda h=host, k=key: [ord(k.upper())] if h._terminal is not None else [],
        )
        result = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=cap_id,
            display_name=cap_id,
            goal_intent=intent,
            operator_confirmed_real_input=True,
            expected_postcondition={
                "scene_path": scene_path,
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.0,
            },
        )
        assert result["ok"], result
        cand = result["candidate"]
        service.approve_and_admit(
            candidate_id=cand["candidate_id"],
            expected_candidate_hash=cand["candidate_hash"],
        )
        ids[key] = cap_id
    return ids


def _run_s1_nav_session(
    reuse_ctx,
    *,
    capability_ids: list[str],
    nav_goal: dict[str, Any],
    goal_spec_id: str = "s1_nav_goal",
    max_actions: int = 6,
    max_failures: int = 2,
    permit: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if permit:
        _permit(reuse_ctx, *capability_ids, max_actions=max_actions)
    reuse_ctx.request["completion_policy"] = PRACTICE_COMPLETION_STEPWISE
    reuse_ctx.request["requested_budget"]["max_actions"] = max_actions
    reuse_ctx.request["requested_budget"]["max_failures"] = max_failures
    reuse_ctx.request["goals"] = [
        build_practice_goal_spec(
            goal_spec_id=goal_spec_id,
            goal_predicate=nav_goal,
            goal_intent="rescue_survivor",
            composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT",
            capability_ids=capability_ids,
        )
    ]
    started = reuse_ctx.session.start(reuse_ctx.request)
    assert started.accepted, started.reason
    end = reuse_ctx.session.wait_terminal(timeout_s=20)
    records = reuse_ctx.episodes.query(session_id=end["session_id"])["records"]
    return end, records


def _survivor_nav_goal(**extra: Any) -> dict[str, Any]:
    return {
        "schema": SEMANTIC_NAVIGATION_TARGET_QUERY_SCHEMA,
        "kind": "semantic_navigation_target",
        "target_role": "survivor",
        "stop_radius_px": 24.0,
        "walkable_bounds": {"x": 0.0, "y": 0.0, "width": 700.0, "height": 400.0},
        "arrival_effect_predicate": {
            "kind": "scene_state_predicate",
            "scene_path": "facts.survivor_rescued",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        **extra,
    }


def test_s1_autonomous_search_multi_sector_discovers_target_and_completes_via_unique_runner(
    tmp_path: Path, reuse  # noqa: F811
) -> None:
    ids = _install_s1_skills(
        tmp_path,
        reuse,
        skill_specs=[
            ("s1.search.right", "d", "search_sector", "navigation.explored_sectors.right"),
            ("s1.search.left", "a", "search_sector", "navigation.explored_sectors.left"),
            ("s1.rescue.survivor", "e", "rescue_survivor", "facts.survivor_rescued"),
        ],
    )
    world = _S1SearchWorld(target_sector="left")
    reuse.released_keys.clear()
    _attach_s1_observer(reuse.host, world, lambda: reuse.released_keys)

    status, records = _run_s1_nav_session(
        reuse,
        capability_ids=list(ids.values()),
        nav_goal=_survivor_nav_goal(),
        goal_spec_id="s1_find_and_rescue",
        max_actions=6,
        max_failures=2,
    )
    assert status["state"] == SESSION_COMPLETED, f"reason={status.get('reason')} events={world.events} records={records}"
    assert status["reason"] == PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS
    # Right margin (500px) > Left margin (200px): searches right -> still missing -> searches left ->
    # discovers survivor -> executes rescue -> verifies facts.survivor_rescued == True!
    assert world.events == ["d", "a", "e"], world.events
    assert world.rescued is True
    executed = [r for r in records if (r.get("canonical_run") or {}).get("run_id")]
    assert [r["goal_spec_id"] for r in executed] == [
        "s1_find_and_rescue.search.right",
        "s1_find_and_rescue.search.left",
        "s1_find_and_rescue",
    ]
    for row in executed:
        receipt = row["canonical_run"]["terminal_receipt"]
        assert receipt["unique_runner"] is True
        assert receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] is True


def test_s1_search_skipped_when_target_appears_before_sa2_admission_zero_wasted_input(
    tmp_path: Path, reuse  # noqa: F811
) -> None:
    ids = _install_s1_skills(
        tmp_path,
        reuse,
        skill_specs=[
            ("s1.sa2skip.search.right", "d", "search_sector", "navigation.explored_sectors.right"),
            ("s1.sa2skip.rescue", "e", "rescue_survivor", "facts.survivor_rescued"),
        ],
    )
    # Obs 1 (SA1): invisible -> plans search.right. Obs 2 (SA2 fresh pre-execution): survivor appears!
    world = _S1SearchWorld(target_sector="right", appear_on_obs_count=2)
    reuse.released_keys.clear()
    _attach_s1_observer(reuse.host, world, lambda: reuse.released_keys)

    status, records = _run_s1_nav_session(
        reuse,
        capability_ids=list(ids.values()),
        nav_goal=_survivor_nav_goal(),
        goal_spec_id="s1_appear_before_sa2",
        max_actions=4,
        max_failures=1,
    )
    assert status["state"] == SESSION_COMPLETED, f"reason={status.get('reason')} events={world.events} records={records}"
    # Search key 'd' was skipped cleanly at SA2; ONLY rescue 'e' was executed!
    assert world.events == ["e"], world.events
    assert status.get("failure_count", 0) == 0, status
    assert any(r["outcome"]["reason"] == "NAVIGATION_TARGET_APPEARED_BEFORE_SEARCH" for r in records), [
        (r.get("goal_spec_id"), r.get("outcome")) for r in records
    ]


def test_s1_transient_occlusion_reobserves_in_place_zero_input_then_completes(
    tmp_path: Path, reuse  # noqa: F811
) -> None:
    ids = _install_s1_skills(
        tmp_path,
        reuse,
        skill_specs=[
            ("s1.occ.search.right", "d", "search_sector", "navigation.explored_sectors.right"),
            ("s1.occ.rescue", "e", "rescue_survivor", "facts.survivor_rescued"),
        ],
    )
    # Obs 1-2: temporarily occluded (REOBSERVE_IN_PLACE, zero search input!). Obs 3+: visible -> rescue!
    world = _S1SearchWorld(target_sector="right", occlude_obs_window=(1, 2))
    reuse.released_keys.clear()
    _attach_s1_observer(reuse.host, world, lambda: reuse.released_keys)

    status, records = _run_s1_nav_session(
        reuse,
        capability_ids=list(ids.values()),
        nav_goal=_survivor_nav_goal(),
        goal_spec_id="s1_transient_occlusion",
        max_actions=4,
        max_failures=1,
    )
    assert status["state"] == SESSION_COMPLETED, f"reason={status.get('reason')} events={world.events} records={records}"
    assert status["reason"] == PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS
    assert world.events == ["e"], f"must reobserve in place with zero search input: {world.events}"
    assert world.rescued is True
    executed = [r for r in records if (r.get("canonical_run") or {}).get("run_id")]
    assert len(executed) == 1
    assert executed[0]["canonical_run"]["terminal_receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] is True


def test_s1_missing_search_capability_and_exhausted_sectors_fail_closed_zero_input(
    tmp_path: Path, reuse  # noqa: F811
) -> None:
    ids = _install_s1_skills(
        tmp_path,
        reuse,
        skill_specs=[
            ("s1.nocap.rescue", "e", "rescue_survivor", "facts.survivor_rescued"),
        ],
    )
    world = _S1SearchWorld(target_sector="left")
    reuse.released_keys.clear()
    _attach_s1_observer(reuse.host, world, lambda: reuse.released_keys)

    # Case 1: Only rescue permitted, no search skill -> fail closed with ZERO input.
    status1, _records1 = _run_s1_nav_session(
        reuse,
        capability_ids=[ids["e"]],
        nav_goal=_survivor_nav_goal(),
        goal_spec_id="s1_no_search_skill",
        max_actions=4,
        max_failures=1,
    )
    assert status1["state"] == SESSION_FAILED
    assert world.events == []

    # Case 2: All 4 sectors already explored -> NAVIGATION_TARGET_SEARCH_EXHAUSTED with ZERO input.
    status2, _records2 = _run_s1_nav_session(
        reuse,
        capability_ids=[ids["e"]],
        nav_goal=_survivor_nav_goal(observed_sectors=["right", "left", "up", "down"]),
        goal_spec_id="s1_exhausted_sectors",
        max_actions=4,
        max_failures=2,
        permit=False,
    )
    assert status2["state"] == SESSION_FAILED
    assert status2["reason"] == "NAVIGATION_TARGET_SEARCH_EXHAUSTED"
    assert world.events == []


def test_s1_human_takeover_during_search_stops_immediately_with_release_confirmed(
    tmp_path: Path, reuse, monkeypatch  # noqa: F811
) -> None:
    ids = _install_s1_skills(
        tmp_path,
        reuse,
        skill_specs=[
            ("s1.takeover.search.right", "d", "search_sector", "navigation.explored_sectors.right"),
            ("s1.takeover.search.left", "a", "search_sector", "navigation.explored_sectors.left"),
            ("s1.takeover.rescue", "e", "rescue_survivor", "facts.survivor_rescued"),
        ],
    )
    world = _S1SearchWorld(target_sector="left")
    reuse.released_keys.clear()
    _attach_s1_observer(reuse.host, world, lambda: reuse.released_keys)

    orig_pace = reuse.session._pace_before_next_attempt

    def _takeover_after_first_search(req):
        reuse.session.takeover(session_id=reuse.session.status()["session_id"])
        return orig_pace(req)

    monkeypatch.setattr(reuse.session, "_pace_before_next_attempt", _takeover_after_first_search)
    status, records = _run_s1_nav_session(
        reuse,
        capability_ids=list(ids.values()),
        nav_goal=_survivor_nav_goal(),
        goal_spec_id="s1_takeover_search",
        max_actions=6,
        max_failures=2,
    )
    assert status["state"] == SESSION_TAKEN_OVER, status
    assert world.events == ["d"], "must stop immediately after first search step on human takeover"
    executed = [r for r in records if (r.get("canonical_run") or {}).get("run_id")]
    assert len(executed) == 1
    assert executed[0]["canonical_run"]["terminal_receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] is True


def test_s1_mcp_start_supervised_goal_accepts_semantic_navigation_target_with_safety_gates(
    tmp_path: Path, monkeypatch
) -> None:
    started_requests: list[dict[str, Any]] = []
    profile = {
        "profile_id": "pp.s1.nav",
        "profile_revision": 1,
        "content_hash": "sha256:" + "b" * 64,
        "enabled": True,
        "capability_ids": ["s1.search.right", "s1.rescue.survivor"],
        "allowed_side_effect_policies": ["SEND_INPUT"],
        "budget": {"max_actions": 6, "max_failures": 2, "max_session_duration_ms": 30000},
    }

    def fake_resident_call(op: str, payload: dict[str, Any]) -> dict[str, Any]:
        if op == CONTROL_SAFETY_STATUS:
            return {"quarantined": False}
        if op == CONTROL_PRACTICE_PERMISSION_PROFILES:
            return {"profiles": [profile]}
        if op == CONTROL_PRACTICE_SESSION_START:
            started_requests.append(deepcopy(payload["request"]))
            return {"accepted": True, "session": {"session_id": "practice.session.mcp.s1", "state": "RUNNING"}}
        raise AssertionError(f"unexpected op {op}")

    monkeypatch.setattr(
        "automation_studio.koyori_mcp_gateway.load_active_external_computer_use_grant",
        lambda _dir: (SimpleNamespace(confirmed_real_input=True), ""),
    )
    gateway = KoyoriMcpGateway(project_root=tmp_path, resident_state_dir=tmp_path / "state")
    monkeypatch.setattr(gateway, "_resident_call", fake_resident_call)
    monkeypatch.setattr(gateway, "_local_safety", lambda: {"quarantined": False})

    res = gateway.koyori_start_supervised_goal(
        permission_profile_id="pp.s1.nav",
        expected_permission_revision=1,
        expected_permission_content_hash="sha256:" + "b" * 64,
        goal_predicate=_survivor_nav_goal(),
        side_effect_policy="SEND_INPUT",
        stepwise=True,
    )
    assert res["accepted"] is True
    assert res["session_id"] == "practice.session.mcp.s1"
    assert len(started_requests) == 1
    assert started_requests[0]["goals"][0]["goal_predicate"]["kind"] == "semantic_navigation_target"
    assert started_requests[0]["goals"][0]["goal_predicate"]["target_role"] == "survivor"

    with pytest.raises(KoyoriMcpGatewayError, match="MCP_SEMANTIC_NAVIGATION_TARGET_INVALID"):
        gateway.koyori_start_supervised_goal(
            permission_profile_id="pp.s1.nav",
            expected_permission_revision=1,
            expected_permission_content_hash="sha256:" + "b" * 64,
            goal_predicate={"kind": "semantic_navigation_target", "target_role": ""},
            side_effect_policy="SEND_INPUT",
        )
    assert len(started_requests) == 1
