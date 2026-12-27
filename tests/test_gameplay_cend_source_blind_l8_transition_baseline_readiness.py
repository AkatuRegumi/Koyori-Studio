from __future__ import annotations

import inspect

from automation_studio.gameplay_guided_progression import (
    ACTION_OBSERVE_SCENE,
    ACTION_START_PLAYER1,
    build_gameplay_guided_progression,
)
from automation_studio.supervised_autonomous_practice import (
    PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_NUMERIC_REQUIRED,
    PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_PATH_REQUIRED,
    PracticeGoalSpec,
    SupervisedAutonomousPracticeSessionService,
)


def _goal() -> dict:
    return {
        "goal_spec_id": "goal.attack",
        "goal_predicate": {
            "kind": "scene_state_predicate",
            "scene_path": "combat.target_hp_ratio",
            "operator": "delta_lt",
            "expected": 0.0,
            "require_fresh": True,
        },
        "goal_intent": "attack",
        "composition_family": "verified_atomic_side_effect",
        "side_effect_policy": "SEND_INPUT",
        "capability_ids": ["capability.attack"],
    }


def test_l8_ap1_transition_goal_requires_numeric_baseline_before_real_input() -> None:
    goal = PracticeGoalSpec.from_dict(_goal())

    missing = SupervisedAutonomousPracticeSessionService._transition_goal_baseline_error(
        goal,
        {"fresh": True, "combat": {}},
    )
    assert missing == (
        PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_PATH_REQUIRED
        + ":combat.target_hp_ratio"
    )

    nonnumeric = SupervisedAutonomousPracticeSessionService._transition_goal_baseline_error(
        goal,
        {"fresh": True, "combat": {"target_hp_ratio": "unknown"}},
    )
    assert nonnumeric == (
        PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_NUMERIC_REQUIRED
        + ":combat.target_hp_ratio"
    )

    assert (
        SupervisedAutonomousPracticeSessionService._transition_goal_baseline_error(
            goal,
            {"fresh": True, "combat": {"target_hp_ratio": 0.75}},
        )
        == ""
    )


def test_l8_ap1_source_checks_transition_baseline_before_canonical_submission() -> None:
    assert "self._run_attempts()" in inspect.getsource(SupervisedAutonomousPracticeSessionService._run_session)
    source = inspect.getsource(SupervisedAutonomousPracticeSessionService._run_attempts)
    assert source.index("transition_baseline_error") < source.index("self._inbox.submit(")


def _project() -> dict:
    return {
        "observation_blueprint_configured": True,
        "observation_blueprint_status": "RESOLVED",
        "observation_blueprint_path": "F:/KoyoriProject/observe.blueprint_v2.json",
        "gameplay_blueprint_configured": False,
        "gameplay_blueprint_status": "UNSET",
        "gameplay_blueprint_path": "",
        "window_target_configured": True,
        "window_target_status": "RESOLVED",
        "window_target_profile_id": "window.dnf",
    }


def _facts(scene_state: dict) -> dict:
    return {
        "target": {"status": "BOUND_RESOLVED", "profile_id": "window.dnf"},
        "observation": {"ok": True, "scene_state": scene_state},
        "environment": {
            "configured_mode": "ON_DEMAND",
            "source_blueprint_path": "F:/KoyoriProject/observe.blueprint_v2.json",
            "observation_count": 1,
        },
        "session": {"state": "IDLE", "terminal": False},
        "last_episode": {},
    }


def _pp1() -> dict:
    return {
        "profile_id": "practice.gameplay.bounded",
        "profile_revision": 3,
        "enabled": True,
        "target_profile_id": "window.dnf",
        "capability_ids": ["capability.attack"],
    }


def _preflight() -> dict:
    return {
        "ready": True,
        "errors": [],
        "window_target_profile_id": "window.dnf",
        "observation_source_blueprint_path": "F:/KoyoriProject/observe.blueprint_v2.json",
        "permission_profile_id": "practice.gameplay.bounded",
        "permission_revision": 3,
        "goal_spec_ids": ["goal.attack"],
        "goal_count": 1,
    }


def _projection(scene_state: dict) -> dict:
    goal = {
        "goal_spec_id": "goal.attack",
        "scene_path": "combat.target_hp_ratio",
        "operator": "delta_lt",
        "expected": 0.0,
        "goal_intent": "attack",
        "composition_family": "verified_atomic_side_effect",
        "side_effect_policy": "SEND_INPUT",
        "capability_ids": ["capability.attack"],
    }
    return build_gameplay_guided_progression(
        project_context=_project(),
        runtime_facts=_facts(scene_state),
        body_vocabulary={},
        installed_capabilities={"selectable_count": 1, "choice_count": 1, "choices": []},
        verified_skill_status={},
        selected_pp1=_pp1(),
        goal_drafts=[goal],
        last_preflight=_preflight(),
    )


def test_l8_guide_blocks_player1_until_transition_baseline_is_visible() -> None:
    blocked = _projection({"fresh": True, "combat": {}})
    assert blocked["next_action"]["action_id"] == ACTION_OBSERVE_SCENE
    goal_stage = next(item for item in blocked["stages"] if item["stage_id"] == "goal")
    preflight_stage = next(item for item in blocked["stages"] if item["stage_id"] == "preflight")
    assert goal_stage["status"] == "NEEDS_HUMAN"
    assert preflight_stage["status"] == "BLOCKED"
    assert "动作前基准" in goal_stage["summary"]

    ready = _projection(
        {"fresh": True, "combat": {"target_hp_ratio": 0.75}}
    )
    assert ready["next_action"]["action_id"] == ACTION_START_PLAYER1
