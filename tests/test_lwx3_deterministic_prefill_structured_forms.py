from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.learning_workflow_authoring_forms import (
    LEARNING_WORKFLOW_AUTHORING_FORM_CONTRACT,
    LEARNING_WORKFLOW_AUTHORING_FORM_SCHEMA,
    PRIMITIVE_KEYBOARD_PRESS,
    PRIMITIVE_MOUSE_CLICK_EXACT_POINT,
    build_ambient_primitive_params,
    build_candidate_authoring_prefill,
    default_capability_id,
    find_exact_ambient_realization_candidate,
)


ROOT = Path(__file__).resolve().parents[1]


def _candidate(*, proposal: str = "hd10a.candidate.fixture", resolution: str = "") -> dict:
    return {
        "source_capability_candidate_proposal_id": proposal,
        "hd10c_resolution_id": resolution,
        "human_semantic_labels": ["activate_indicator"],
        "candidate_precondition_normalized_human_literal": "Indicator is dark.",
        "candidate_post_effect_normalized_human_literal": "Indicator is lit.",
    }


def _ambient(*, proposal: str = "hd10a.candidate.fixture", resolution: str = "hd10c.resolution.fixture") -> dict:
    return {
        "source_kind": "ambient_learning",
        "semantic_action_role": "activate_indicator",
        "environment_contract_id": "env.ui.indicator.v1",
        "precondition_signature": {
            "kind": "scene_state_predicate",
            "scene_path": "ui.indicator.active",
            "operator": "eq",
            "expected": False,
            "require_fresh": True,
        },
        "effect_signature": {
            "kind": "verified_scene_state_transition",
            "scene_path": "ui.indicator.active",
            "operator": "eq",
            "expected": True,
        },
        "provenance": {
            "source_capability_candidate_proposal_id": proposal,
            "source_capability_candidate_grounding_resolution_id": resolution,
        },
    }


def test_lwx3_prefill_uses_known_human_label_but_never_interprets_opaque_literals() -> None:
    prefill = build_candidate_authoring_prefill(_candidate())
    assert prefill["schema"] == LEARNING_WORKFLOW_AUTHORING_FORM_SCHEMA
    assert prefill["contract"] == LEARNING_WORKFLOW_AUTHORING_FORM_CONTRACT
    assert prefill["intent_family"] == "activate_indicator"
    assert prefill["intent_family_source"] == "human_semantic_label"
    assert prefill["capability_id"] == "learned.capability.activate_indicator"
    assert prefill["opaque_before_human_literal"] == "Indicator is dark."
    assert prefill["opaque_after_human_literal"] == "Indicator is lit."
    assert prefill["scene_path"] == ""
    assert prefill["before_expected_text"] == ""
    assert prefill["after_expected_text"] == ""
    assert prefill["typed_transition_prefill_available"] is False
    assert prefill["opaque_human_literals_interpreted_as_typed_scene_semantics"] is False
    assert prefill["automatic_scene_path_inference_performed"] is False
    assert prefill["automatic_expected_value_inference_performed"] is False
    assert prefill["mutation_authority"] is False
    assert prefill["input_authority"] is False


def test_lwx3_grounded_ambient_realization_prefills_exact_typed_transition_without_guessing() -> None:
    candidate = _candidate(resolution="hd10c.resolution.fixture")
    ambient = _ambient()
    prefill = build_candidate_authoring_prefill(candidate, ambient_realization_candidate=ambient)
    assert prefill["intent_family"] == "activate_indicator"
    assert prefill["intent_family_source"] == "ambient_grounded_realization"
    assert prefill["environment_contract_id"] == "env.ui.indicator.v1"
    assert prefill["scene_path"] == "ui.indicator.active"
    assert prefill["before_expected_text"] == "false"
    assert prefill["after_expected_text"] == "true"
    assert prefill["typed_transition_prefill_available"] is True
    assert prefill["environment_contract_prefill_available"] is True


def test_lwx3_ambient_realization_match_is_exact_lineage_not_list_position_or_count() -> None:
    first = _ambient(proposal="proposal.a", resolution="resolution.a")
    second = _ambient(proposal="proposal.b", resolution="resolution.b")
    assert find_exact_ambient_realization_candidate(
        [second, first], proposal_id="proposal.a", resolution_id="resolution.a"
    )["provenance"]["source_capability_candidate_proposal_id"] == "proposal.a"
    assert find_exact_ambient_realization_candidate([first, second], proposal_id="missing") == {}
    assert find_exact_ambient_realization_candidate([first, first], proposal_id="proposal.a") == {}


def test_lwx3_structured_keyboard_and_mouse_forms_build_existing_al2_mapper_payloads() -> None:
    assert build_ambient_primitive_params(
        PRIMITIVE_KEYBOARD_PRESS,
        key="L",
        duration=0.125,
    ) == {"key": "L", "duration": 0.125}
    assert build_ambient_primitive_params(
        PRIMITIVE_MOUSE_CLICK_EXACT_POINT,
        button="LEFT",
        x=120,
        y=80,
        coordinate_space="window_client",
    ) == {"button": "left", "x": 120, "y": 80, "coordinate_space": "window_client"}


def test_lwx3_structured_form_validation_fails_closed_before_resident_final_validation() -> None:
    with pytest.raises(ValueError, match="KEY_REQUIRED"):
        build_ambient_primitive_params(PRIMITIVE_KEYBOARD_PRESS, key="")
    with pytest.raises(ValueError, match="BUTTON_INVALID"):
        build_ambient_primitive_params(PRIMITIVE_MOUSE_CLICK_EXACT_POINT, button="side", x=1, y=2)
    with pytest.raises(ValueError, match="COORDINATE_SPACE_INVALID"):
        build_ambient_primitive_params(
            PRIMITIVE_MOUSE_CLICK_EXACT_POINT,
            button="left",
            x=1,
            y=2,
            coordinate_space="virtual_desktop",
        )
    with pytest.raises(ValueError, match="FAMILY_UNSUPPORTED"):
        build_ambient_primitive_params("semantic_magic")


def test_lwx3_capability_default_is_deterministic_but_not_an_authority() -> None:
    assert default_capability_id("Open Panel") == "learned.capability.Open_Panel"
    assert default_capability_id("open/panel") == "learned.capability.open_panel"


def test_lwx3_desktop_shell_uses_structured_common_primitive_fields_and_keeps_json_advanced() -> None:
    source = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    ast.parse(source)
    for token in (
        "build_candidate_authoring_prefill",
        "find_exact_ambient_realization_candidate",
        "build_ambient_primitive_params",
        'ambient_keyboard_key_edit = QLineEdit',
        'ambient_keyboard_duration = QDoubleSpinBox',
        'ambient_mouse_x = QSpinBox',
        'ambient_mouse_y = QSpinBox',
        'ambient_mouse_coordinate_space.addItem("窗口内容区", "window_client")',
        'ambient_mouse_coordinate_space.addItem("整个屏幕", "screen")',
        "coordinate_space=ambient_mouse_coordinate_space.currentData()",
        'ambient_json_toggle = QPushButton("高级：JSON 参数"',
        'ambient_params_edit.setVisible(False)',
        "动作前后的文字描述只作参考，请手动选择成功条件",
        "project_semantic_transition_choices",
        "确认：这个变化代表动作成功",
    ):
        assert token in source
    assert 'before_expected_edit.setText("false")' not in source
    assert 'after_expected_edit.setText("true")' not in source
    assert "请明确填写 Primitive 参数 JSON" not in source
    for forbidden in (
        "auto_submit_hd10c",
        "auto_submit_hd10d",
        "auto_approve_dr4",
        "auto_run_verification",
        "auto_install_capability",
    ):
        assert forbidden not in source
