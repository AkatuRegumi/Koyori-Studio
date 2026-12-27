"""Generic game behavior IDs; no DNF coupling and no new runtime/authority."""
from __future__ import annotations

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle, compile_saved_blueprint_product, run_compiled_blueprint_product,
)
from automation_studio.external_bounded_input import INPUT_EXECUTION_POLICY_SCHEMA, InputExecutionPolicy
from automation_studio.formal_resource_authoring import descriptor_for_resource_type
from automation_studio.game_control_profile import (
    ControlBinding, GameControlProfile, NamedSemanticControlAction, SemanticControlAction,
)
from automation_studio.generic_input_product_v4249 import RecordingInputService
from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld

PROJECT = "examples/authorable_verified_action_p10_v4315.blueprint_v2.json"


@pytest.mark.parametrize("name", ("jump", "skill.slot_1", "skill.fireball", "interact.secondary"))
def test_named_actions_roundtrip_from_saved_game_control_profile(name: str) -> None:
    binding = ControlBinding(
        name, "keyboard", "f8", action_mode="press", release_policy="after_press"
    )
    profile = GameControlProfile(profile_id="game-a", bindings=(binding,))
    saved = profile.to_dict()
    reopened = GameControlProfile.from_dict(saved)
    assert saved["bindings"][0]["semantic_action"] == name
    assert reopened.resolve(name).binding == "f8"
    assert isinstance(reopened.resolve(name).semantic_action, NamedSemanticControlAction)
    assert reopened.resolve(name).semantic_action.value == name


@pytest.mark.parametrize("name", ("", "move_jump", "move_forward", "bad action", "a" * 65, "jump/skill"))
def test_named_actions_reject_invalid_or_movement_reserved_ids(name: str) -> None:
    with pytest.raises(ValueError):
        SemanticControlAction.parse(name)


def test_existing_structural_directions_and_builtin_actions_stay_unchanged() -> None:
    assert SemanticControlAction.parse("move_left") is SemanticControlAction.MOVE_LEFT
    assert SemanticControlAction.parse("attack") is SemanticControlAction.ATTACK
    profile = GameControlProfile.from_dict({
        "profile_id": "two-actions",
        "bindings": [
            {"semantic_action": "move_left", "device_type": "keyboard", "binding": "a"},
            {"semantic_action": "jump", "device_type": "keyboard", "binding": "space",
             "action_mode": "press", "release_policy": "after_press"},
        ],
    })
    with pytest.raises(ValueError, match="MOVEMENT_GROUP_ONLY_STRUCTURAL_DIRECTIONS"):
        profile.resolve_movement_group(["jump"])
    assert profile.resolve_move_action_composition(["move_left"], "jump")[1].binding == "space"


def test_real_input_policy_requires_named_action_authorization() -> None:
    policy = InputExecutionPolicy.from_dict({
        "schema": INPUT_EXECUTION_POLICY_SCHEMA,
        "policy_id": "profile-authorized-one-shot",
        "target_role": "primary",
        "allowed_actions": ["jump", "skill.slot_1"],
        "max_dispatches": 2,
    })
    assert policy.allowed_actions == ("jump", "skill.slot_1")
    field = next(x for x in descriptor_for_resource_type("input_execution_policy").fields
                 if x.path == "allowed_actions")
    assert field.editor_kind == "action_id_set"


def test_compile_named_action_requires_exact_bound_profile_not_a_different_project(tmp_path):
    project = load_blueprint_v2(PROJECT)
    node = next(n for n in project.nodes if n.id == 'verified')
    node.params['semantic_action'] = 'skill.slot_1'
    resource = next(r for r in project.resources if r.resource_type == 'game_control_profile')
    resource.value['bindings'][0]['semantic_action'] = 'jump'
    path = tmp_path / 'wrong_profile.blueprint_v2.json'
    save_blueprint_v2(project, path)
    from automation_studio.runtime_plan.diagnostics import RuntimePlanCompileError
    with pytest.raises(RuntimePlanCompileError, match='BOUNDED_VERIFIED_ACTION_GAME_CONTROL_PROFILE_MISSING_ACTIONS'):
        compile_saved_blueprint_product(path)
    # No RuntimePlan was emitted, so neither input materialization nor Runner can start.


def test_admitted_request_mode_keeps_dynamic_action_validation_in_its_admission_chain(tmp_path):
    project = load_blueprint_v2(PROJECT)
    node = next(n for n in project.nodes if n.id == 'verified')
    node.params['semantic_action'] = 'skill.slot_1'
    node.params['semantic_action_mode'] = 'admitted_request'
    path = tmp_path / 'dynamic_request.blueprint_v2.json'
    save_blueprint_v2(project, path)
    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.node_map()['verified'].params['semantic_action_mode'] == 'admitted_request'


class _NamedActionWorld(SimulatedSemanticActionWorld):
    def on_pulse(self, action: SemanticControlAction, _duration_ms: int) -> None:
        if action.value == "jump":
            self.menu_open = True


@pytest.mark.parametrize("game_name,key", (("game-alpha", "space"), ("game-beta", "f8")))
def test_two_games_reuse_same_saved_blueprint_action_via_one_runner(tmp_path, game_name: str, key: str) -> None:
    project = load_blueprint_v2(PROJECT)
    project.name = game_name
    action = next(node for node in project.nodes if node.id == "verified")
    action.params["semantic_action"] = "jump"
    profile = next(r for r in project.resources if r.resource_type == "game_control_profile")
    profile.value["profile_id"] = game_name
    profile.value["bindings"][0].update(semantic_action="jump", binding=key)
    path = tmp_path / f"{game_name}.blueprint_v2.json"
    save_blueprint_v2(project, path)

    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.node_map()["verified"].params["semantic_action"] == "jump"
    assert compiled.plan.meta["runtime_plan_handbuilt"] is False

    world = _NamedActionWorld(mode="open_menu")
    inputs = RecordingInputService(world)
    run = run_compiled_blueprint_product(
        compiled,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=inputs,
            input_sleep_fn=lambda _seconds: None,
        ),
        max_steps=50,
    )
    result = run.result.data_outputs["verified"]["controller_result"]
    assert run.result.visited == ["start", "verified", "done"]
    assert result["ok"] is True
    assert result["input_clean"] is True
    assert len(inputs.requests) == 1
    assert inputs.requests[0]["key"] == key
    assert inputs.requests[0]["metadata"]["semantic_action"] == "jump"
    assert run.service_diagnostics["generic_input_product"]["real_input"] is False
