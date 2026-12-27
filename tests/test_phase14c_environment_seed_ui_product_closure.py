from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.demo import make_blank_project
from automation_studio.blueprint_v2.models import BlueprintV2Edge, BlueprintV2Node, Position
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_ui_environment_seed import (
    SELF_AUTHORING_UI_ENVIRONMENT_SEED_CONTRACT,
    SelfAuthoringUiEnvironmentSeedError,
    SelfAuthoringUiEnvironmentSeedRequest,
    prepare_self_authoring_environment_seed,
)
from automation_studio.self_authoring_ui_readiness import inspect_self_authoring_ui_readiness


ROOT = Path(__file__).resolve().parents[1]
BASE_SEED = ROOT / "examples" / "phase13d_learned_behavior_reuse_product_gate" / "environment_seed.blueprint_v2.json"


def _request() -> SelfAuthoringUiEnvironmentSeedRequest:
    return SelfAuthoringUiEnvironmentSeedRequest(
        contract_id="ui.seed.phase14c.v1",
        allowed_goal_intents=("type_text",),
        allowed_side_effect_policies=("SEND_INPUT",),
        action_required_tags=("input_action", "keyboard_action", "complex_input"),
        action_goal_parameter_bindings=(("text", "requested_state"),),
        action_literal_params=(("interval_ms", 20),),
        verification_scene_path="measurements.phase13d_success.value",
        verification_operator=">=",
        verification_expected=0.35,
        verification_require_fresh=True,
        verification_settle_seconds=0.35,
        success_message="PHASE14C_UI_SEED_VERIFIED",
        failure_reason="PHASE14C_UI_SEED_POSTCONDITION_FAILED",
    )


def _profile() -> dict:
    return {
        "schema": "goal_adapter_profile_v0_1",
        "profile_id": "goal.adapter.phase14c.ui",
        "adapter_mode": "schema_constrained_llm",
        "model_provider_id": "provider.ollama.local",
        "model_id": "qwen2.5:7b-instruct",
        "response_schema_id": "goal_model_candidate_v0_1",
        "provider_timeout_ms": 90_000,
        "max_candidate_count": 1,
        "require_schema_constrained_output": True,
        "allow_provider_fallback": False,
        "preferred_strategy_allowlist": ["typed_keyboard_input"],
        "allowed_locales": ["zh-CN", "en-US"],
        "intent_allowlist": ["type_text"],
        "target_kind_allowlist": ["window"],
        "side_effect_allowlist": ["SEND_INPUT"],
        "minimum_confidence": 0.60,
        "max_text_length": 512,
        "require_exact_phrase_match": False,
        "phrase_mappings": [],
    }


def test_blank_blueprint_can_become_detached_resource_only_seed_candidate() -> None:
    project = make_blank_project()
    before = deepcopy(project.to_dict())
    result = prepare_self_authoring_environment_seed(project, _request())
    assert project.to_dict() == before
    assert result.project is not project
    assert result.entry_node_created is True
    assert result.project.entry_node == result.entry_node_id
    starts = [node for node in result.project.nodes if node.spec == "core.start"]
    assert len(starts) == 1
    assert result.project.edges == []
    assert result.project.meta["self_authoring_environment_seed_only"] is True
    assert result.project.meta["contains_goal_behavior"] is False
    assert result.project.meta["self_authoring_environment_contract"]["contract_id"] == "ui.seed.phase14c.v1"
    payload = result.to_dict()
    assert payload["contract"] == SELF_AUTHORING_UI_ENVIRONMENT_SEED_CONTRACT
    assert payload["authority"] == {
        "blueprint_candidate_only": True,
        "file_save": False,
        "model_called": False,
        "runtime_plan_execution": False,
        "runner_created": False,
        "input_authority": False,
        "promotion_performed": False,
        "behavior_learning_write": False,
        "strategy_memory_write": False,
    }


def test_environment_seed_setup_rejects_existing_behavior_graph_without_mutation() -> None:
    project = make_blank_project()
    project.nodes.extend(
        [
            BlueprintV2Node("start", "core.start", "Start", Position(0, 0)),
            BlueprintV2Node("log", "core.log", "Log", Position(260, 0), {"message": "behavior"}),
        ]
    )
    project.entry_node = "start"
    project.edges.append(BlueprintV2Edge("e", "exec", "start", "success", "log", "exec_in"))
    before = deepcopy(project.to_dict())
    with pytest.raises(SelfAuthoringUiEnvironmentSeedError) as caught:
        prepare_self_authoring_environment_seed(project, _request())
    assert caught.value.code == "SELF_AUTHORING_UI_ENVIRONMENT_SEED_SHAPE_INVALID"
    assert project.to_dict() == before


def test_environment_contract_is_validated_by_sealed_typed_contract() -> None:
    bad = SelfAuthoringUiEnvironmentSeedRequest(
        contract_id="bad",
        allowed_goal_intents=("type_text",),
        allowed_side_effect_policies=("SEND_INPUT",),
        action_required_tags=("input_action",),
        action_goal_parameter_bindings=(("text", "not_a_goal_field"),),
        verification_scene_path="measurements.value",
        verification_operator="==",
        verification_expected=True,
    )
    with pytest.raises(SelfAuthoringUiEnvironmentSeedError) as caught:
        bad.environment_contract()
    assert caught.value.code == "SELF_AUTHORING_GOAL_FIELD_UNSUPPORTED"


def test_readiness_requires_action_preflight_and_canonical_resource_provider_stack(tmp_path: Path) -> None:
    project = load_blueprint_v2(BASE_SEED)
    project.nodes.append(
        BlueprintV2Node(
            "phase14c_goal_profile",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile",
            Position(-520, 420),
            _profile(),
        )
    )
    # Remove the explicit output transport provider node while keeping the resource
    # record.  The old 14A readiness would have called this READY; 14C must not.
    project.nodes = [node for node in project.nodes if node.spec != "resource.output_transport"]
    path = tmp_path / "missing_provider.blueprint_v2.json"
    save_blueprint_v2(project, path)
    readiness = inspect_self_authoring_ui_readiness(project, default_registry(), project_path=path, dirty=False)
    checks = {item.check_id: item for item in readiness.checks}
    assert readiness.ready is False
    assert checks["action_capability_preflight"].ok is True
    assert readiness.selected_action_spec_id == "input.type_text"
    assert readiness.selected_action_runtime_op == "type_text"
    assert "output_transport" in readiness.required_resource_types
    assert "output_transport" in readiness.missing_resource_types
    assert checks["canonical_environment_resource_stack"].ok is False



def test_readiness_requires_capture_transport_needed_by_generated_scene_state_compile(tmp_path: Path) -> None:
    project = load_blueprint_v2(BASE_SEED)
    project.nodes.append(
        BlueprintV2Node(
            "phase14c_goal_profile_capture_transport",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile",
            Position(-520, 420),
            _profile(),
        )
    )
    transport_ids = {
        item.id for item in project.resources if item.resource_type == "capture_transport"
    }
    project.resources = [
        item for item in project.resources if item.resource_type != "capture_transport"
    ]
    project.nodes = [
        node
        for node in project.nodes
        if node.spec != "resource.capture_transport"
        and str(dict(node.params or {}).get("resource_id", "") or "") not in transport_ids
    ]
    path = tmp_path / "missing_capture_transport.blueprint_v2.json"
    save_blueprint_v2(project, path)
    readiness = inspect_self_authoring_ui_readiness(
        project, default_registry(), project_path=path, dirty=False
    )
    checks = {item.check_id: item for item in readiness.checks}
    assert readiness.ready is False
    assert "capture_transport" in readiness.required_resource_types
    assert "capture_transport" in readiness.missing_resource_types
    assert checks["canonical_environment_resource_stack"].ok is False


def test_real_seed_with_goal_profile_passes_new_structural_and_resource_stack_checks(tmp_path: Path) -> None:
    project = load_blueprint_v2(BASE_SEED)
    project.nodes.append(
        BlueprintV2Node(
            "phase14c_goal_profile",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile",
            Position(-520, 420),
            _profile(),
        )
    )
    path = tmp_path / "ready_seed.blueprint_v2.json"
    save_blueprint_v2(project, path)
    readiness = inspect_self_authoring_ui_readiness(project, default_registry(), project_path=path, dirty=False)
    checks = {item.check_id: item for item in readiness.checks}
    assert readiness.ready is True
    assert checks["resource_only_environment_seed_shape"].ok is True
    assert checks["action_capability_preflight"].ok is True
    assert checks["canonical_environment_resource_stack"].ok is True
    assert readiness.missing_resource_types == ()


def test_qt_panel_exposes_explicit_seed_setup_actions_without_runtime_authority() -> None:
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from automation_studio.ui_qt.panels.self_authoring_panel import SelfAuthoringPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = SelfAuthoringPanel()
    seed_events: list[bool] = []
    resources: list[str] = []
    profiles: list[bool] = []
    panel.environment_seed_requested.connect(lambda: seed_events.append(True))
    panel.setup_resource_requested.connect(resources.append)
    panel.goal_profile_requested.connect(lambda: profiles.append(True))
    try:
        panel.environment_seed_button.click()
        panel.window_binding_button.click()
        panel.capture_source_button.click()
        panel.capture_transport_button.click()
        panel.observer_profile_button.click()
        panel.output_transport_button.click()
        panel.io_policy_button.click()
        panel.goal_profile_button.click()
        assert seed_events == [True]
        assert resources == [
            "window_binding",
            "capture_source",
            "capture_transport",
            "observer_profile",
            "output_transport",
            "supervised_desktop_io_policy",
        ]
        assert profiles == [True]
        panel.set_authoring_busy(True)
        assert panel.environment_seed_button.isEnabled() is False
        assert panel.window_binding_button.isEnabled() is False
        assert panel.capture_transport_button.isEnabled() is False
    finally:
        panel.close()
        app.processEvents()


def test_environment_seed_dialog_returns_typed_request_and_rejects_bad_json() -> None:
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from automation_studio.ui_qt.widgets.self_authoring_environment_seed_dialog import (
        SelfAuthoringEnvironmentSeedDialog,
    )

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dialog = SelfAuthoringEnvironmentSeedDialog()
    try:
        dialog.contract_id.setText("dialog.seed.v1")
        dialog.allowed_intents.setText("type_text")
        dialog.allowed_side_effects.setText("SEND_INPUT")
        dialog.action_tags.setText("input_action, keyboard_action, complex_input")
        dialog.goal_param_name.setText("text")
        dialog.literal_params.setPlainText('{"interval_ms": 20}')
        dialog.scene_path.setText("measurements.test.value")
        dialog.operator.setCurrentText(">=")
        dialog.expected.setPlainText("0.5")
        request = dialog.request_value()
        assert request.contract_id == "dialog.seed.v1"
        assert request.action_goal_parameter_bindings == (("text", "requested_state"),)
        assert dict(request.action_literal_params) == {"interval_ms": 20}
        assert request.environment_contract().verification.expected == 0.5
        dialog.expected.setPlainText("not-json")
        with pytest.raises(SelfAuthoringUiEnvironmentSeedError):
            dialog.request_value()
    finally:
        dialog.close()
        app.processEvents()


def test_main_window_reuses_normal_authoring_surfaces_and_does_not_add_runtime_route() -> None:
    main = (ROOT / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    panel = (ROOT / "automation_studio" / "ui_qt" / "panels" / "self_authoring_panel.py").read_text(encoding="utf-8")
    service = (ROOT / "automation_studio" / "self_authoring_ui_environment_seed.py").read_text(encoding="utf-8")
    assert "environment_seed_requested.connect" in main
    assert "setup_resource_requested.connect" in main
    assert "goal_profile_requested.connect" in main
    assert "prepare_self_authoring_environment_seed" in main
    assert "_add_resource_of_type(normalized, create_reference_node=True)" in main
    assert 'self.registry.get("resource.goal_adapter_profile")' in main
    assert "配置 Seed Contract" in panel
    for forbidden in (
        "runtime_plan.runner",
        "CanonicalProductRunService",
        "InputService(",
        "BehaviorPromotionService",
        "subprocess",
        "shell=True",
    ):
        assert forbidden not in service

