from __future__ import annotations

import inspect

from automation_studio import gameplay_trial_workbench as workbench
from automation_studio.gameplay_trial_workbench import (
    project_gameplay_goal_options,
)


def _installed() -> dict:
    return {
        "choices": [
            {
                "capability_id": "capability.demo.attack",
                "display_name": "Basic Attack",
                "description": "Verified basic attack",
                "intent_family": "gameplay",
                "intent_signature": {"allowed_goal_intents": ["attack"]},
                "effect_signature": {
                    "kind": "verified_scene_state_transition",
                    "scene_path": "combat.target_hp_ratio",
                    "operator": "delta_lt",
                    "expected": 0.0,
                },
                "applicability": {
                    "composition_family": "gameplay_interaction",
                    "allowed_goal_intents": ["attack"],
                },
                "side_effect_policy": "SEND_INPUT",
                "selectable_for_pp1": True,
                "deferred_constraints": [],
            }
        ]
    }


def _profile() -> dict:
    return {
        "profile_id": "pp1.demo",
        "enabled": True,
        "capability_ids": ["capability.demo.attack"],
        "allowed_side_effect_policies": ["SEND_INPUT"],
    }


def test_l7_goal_options_are_derived_from_installed_verified_semantics() -> None:
    projection = project_gameplay_goal_options(_installed(), _profile())
    assert projection["option_count"] == 1
    option = projection["options"][0]
    assert option["display_name"] == "Basic Attack"
    assert option["scene_path"] == "combat.target_hp_ratio"
    assert option["operator"] == "delta_lt"
    assert option["expected"] == 0.0
    assert option["goal_intent"] == "attack"
    assert option["composition_family"] == "gameplay_interaction"
    assert option["side_effect_policy"] == "SEND_INPUT"
    assert projection["planner_authority"] is False


def test_l7_goal_options_fail_closed_without_verified_effect_or_planner_context() -> None:
    missing_effect = _installed()
    missing_effect["choices"][0]["effect_signature"] = {}
    assert project_gameplay_goal_options(missing_effect, _profile())["option_count"] == 0

    missing_context = _installed()
    missing_context["choices"][0]["applicability"] = {}
    missing_context["choices"][0]["intent_signature"] = {}
    missing_context["choices"][0]["intent_family"] = ""
    assert project_gameplay_goal_options(missing_context, _profile())["option_count"] == 0


def test_l7_normal_goal_dialog_does_not_ask_human_to_invent_semantic_contract() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)
    assert "选择已验证的效果。目标条件会从技能中自动带入" in source
    assert 'show_goal_details = QCheckBox("查看目标技术详情"' in source
    assert 'detail_form.addRow("场景字段", scene_path_edit)' in source
    assert "scene_path_edit.setReadOnly(True)" in source
    assert "intent_edit.setReadOnly(True)" in source
    assert "family_edit.setReadOnly(True)" in source
    assert '"stage.complete"' not in source


def test_l7_goal_picker_refreshes_capability_projection_at_human_click_boundary() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)

    helper_start = source.index("def _refresh_goal_capability_choices")
    helper_end = source.index("def _goal_draft_from_option", helper_start)
    helper = source[helper_start:helper_end]
    assert "controller.learned_capability_catalog(" in helper
    assert 'side_effect_policy="SEND_INPUT"' in helper
    assert 'state["installed_capability_choices"] = projected' in helper

    dialog_start = source.index("def edit_goal_dialog")
    dialog_end = source.index("def add_goal", dialog_start)
    dialog = source[dialog_start:dialog_end]
    assert "fresh_choices = _refresh_goal_capability_choices()" in dialog
    assert "project_gameplay_goal_options(" in dialog
    assert dialog.index("fresh_choices = _refresh_goal_capability_choices()") < dialog.index(
        "project_gameplay_goal_options("
    )
    assert "本次已重新读取技能库" in dialog
