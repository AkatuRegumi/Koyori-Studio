from __future__ import annotations

import inspect

from automation_studio import gameplay_trial_workbench as workbench
from automation_studio.gameplay_guided_progression import (
    ACTION_PREPARE_GOAL_MEASUREMENT,
    build_gameplay_guided_progression,
)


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


def _facts() -> dict:
    return {
        "target": {"status": "BOUND_RESOLVED", "profile_id": "window.dnf"},
        "observation": {
            "ok": True,
            "scene_state": {
                "fresh": True,
                "measurements": {},
            },
        },
        "environment": {
            "configured_mode": "ON_DEMAND",
            "source_blueprint_path": "F:/KoyoriProject/observe.blueprint_v2.json",
            "observation_count": 2,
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


def test_l9_missing_measurement_transition_routes_to_existing_canvas_meter_authoring() -> None:
    projection = build_gameplay_guided_progression(
        project_context=_project(),
        runtime_facts=_facts(),
        body_vocabulary={},
        installed_capabilities={"selectable_count": 1, "choice_count": 1, "choices": []},
        verified_skill_status={},
        selected_pp1=_pp1(),
        goal_drafts=[
            {
                "goal_spec_id": "goal.attack",
                "scene_path": "measurements.target_meter_empty_coverage.value",
                "operator": "delta_gt",
                "expected": 0.0,
                "goal_intent": "attack",
                "composition_family": "verified_atomic_side_effect",
                "side_effect_policy": "SEND_INPUT",
                "capability_ids": ["capability.attack"],
            }
        ],
        last_preflight={},
    )

    assert projection["next_action"]["action_id"] == ACTION_PREPARE_GOAL_MEASUREMENT
    assert projection["next_action"]["label"] == "准备目标测量"
    assert projection["next_action"]["measurement_key"] == "target_meter_empty_coverage"
    assert "target_meter_empty_coverage" in projection["next_action"]["summary"]
    goal_stage = next(item for item in projection["stages"] if item["stage_id"] == "goal")
    assert "重复观察" in goal_stage["summary"]


def test_l9_workbench_prefills_goal_measurement_key_and_keeps_existing_freeze_first_authority() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)

    assert "guided_required_measurement_key" in source
    assert "测量名称已从当前目标带入" in source
    assert 'measurement_key = _text(action.get("measurement_key"))' in source
    assert "measurement_key_edit.setReadOnly(bool(guided_measurement_key))" in source
    assert "冻结画面" in source
    assert "框选区域" in source
    assert "制作数值条测量…" in source
    assert "ACTION_PREPARE_GOAL_MEASUREMENT" in source
