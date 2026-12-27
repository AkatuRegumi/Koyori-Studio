from __future__ import annotations

import copy
from pathlib import Path

from automation_studio.blueprint_authoring_query import query_blueprint_authoring_capabilities
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.io_transport_resource_foundation_v4319 import P1B_PROJECT
from automation_studio.nodes import EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT, default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan


ROOT = Path(__file__).resolve().parents[1]

_B07_INPUT_SPECS = (
    "input.click_target",
    "input.key_press",
    "input.type_text",
    "input.hotkey",
)

_ALL_SUPERVISED_INPUT_SPECS = (
    "input.mouse_move",
    "input.mouse_click",
    "input.mouse_down",
    "input.mouse_up",
    "input.click_target",
    "input.move_to_target",
    "input.click_target_adv",
    "input.double_click_target",
    "input.press_target",
    "input.drag_target",
    "input.scroll_target",
    "input.key_press",
    "input.key_down",
    "input.key_up",
    "input.hotkey",
    "input.key_sequence",
    "input.type_text",
    "input.external_capability_invoke",
)


def _candidate(payload: dict, spec_id: str) -> dict:
    return next(item for item in payload["candidates"] if item["spec_id"] == spec_id)


def _requirements(candidate: dict) -> dict[str, dict]:
    return {item["port_name"]: item for item in candidate["authoring_requirements"]}


def test_g04b3_b06_exposes_supervised_policy_and_transport_for_b07_input_family() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("input_executor",),
        spec_ids=_B07_INPUT_SPECS,
        limit=32,
    )
    assert payload["candidate_count"] == len(_B07_INPUT_SPECS)

    for spec_id in _B07_INPUT_SPECS:
        candidate = _candidate(payload, spec_id)
        assessment = candidate["context_assessment"]
        assert assessment["status"] == "supported"
        assert assessment["admissible"] is True
        resources = {item["name"]: item for item in candidate["resource_bindings"]}
        assert resources["supervised_desktop_io_policy"]["resource_type"] == "supervised_desktop_io_policy"
        assert resources["output_transport"]["resource_type"] == "output_transport"
        # Baseline PortSpec.required stays False because dry/non-supervised paths remain legal.
        assert resources["supervised_desktop_io_policy"]["required"] is False
        assert resources["output_transport"]["required"] is False

        requirements = _requirements(candidate)
        policy = requirements["supervised_desktop_io_policy"]
        transport = requirements["output_transport"]
        assert policy["kind"] == "conditional_resource_binding"
        assert policy["condition"] == "canonical_supervised_desktop_real_input"
        assert policy["required"] is True
        assert policy["cardinality"] == "exactly_one_shared_run_policy"
        assert policy["fallback_policy"] == "none"
        assert transport["kind"] == "conditional_resource_binding"
        assert transport["condition"] == "canonical_supervised_desktop_real_input"
        assert transport["required"] is True
        assert transport["cardinality"] == "exactly_one_per_consumer"
        assert transport["fallback_policy"] == "none"
        assert "supervised_input_consumer" in candidate["capabilities"]
        assert "explicit_per_consumer_output_transport" in candidate["capabilities"]
        assert "shared_supervised_policy_authority" in candidate["capabilities"]


def test_g04b3_every_broad_supervised_input_nodespec_projects_same_authoring_contract() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("input_executor",),
        spec_ids=_ALL_SUPERVISED_INPUT_SPECS,
        limit=64,
    )
    assert payload["candidate_count"] == len(_ALL_SUPERVISED_INPUT_SPECS)
    for spec_id in _ALL_SUPERVISED_INPUT_SPECS:
        candidate = _candidate(payload, spec_id)
        resources = {item["name"]: item for item in candidate["resource_bindings"]}
        assert {"supervised_desktop_io_policy", "output_transport"} <= set(resources)
        requirements = _requirements(candidate)
        assert requirements["supervised_desktop_io_policy"]["cardinality"] == "exactly_one_shared_run_policy"
        assert requirements["output_transport"]["cardinality"] == "exactly_one_per_consumer"


def test_g04b3_standard_compiler_accepts_public_resource_ports_for_click_type_hotkey_keypress() -> None:
    project = copy.deepcopy(load_blueprint_v2(ROOT / P1B_PROJECT))
    # Convert the existing mouse_click consumer into the exact B07 ActionTarget consumer.
    click = next(item for item in project.nodes if item.id == "mouse_click")
    click.spec = "input.click_target"
    click.params = {"button": "left", "duration": 0.0}

    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=ROOT / P1B_PROJECT,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("input_executor",),
    )

    for node_id in ("mouse_click", "key_press", "type_text", "hotkey"):
        node = plan.node_map()[node_id]
        assert "supervised_desktop_io_policy" in node.input_bindings
        policy_binding = node.input_bindings["supervised_desktop_io_policy"]
        # RuntimePlan resource bindings intentionally point at the resource-node
        # identity. The resource node then carries the Saved Blueprint resource
        # identity in __resource_id; do not conflate those two provenance layers.
        assert policy_binding.resource_id == "policy"
        assert policy_binding.source_node == "policy"
        policy_runtime_resource = plan.resource_map()[policy_binding.resource_id]
        assert policy_runtime_resource.resource_type == "supervised_desktop_io_policy"
        assert policy_runtime_resource.value["__resource_id"] == "p1b_policy"
        assert node.params["output_transport_id"] == "output_transport:p1b_bound_foreground"
        compiled = node.params["compiled_output_transport"]
        assert compiled["source_resource_id"] == "output_transport_p1b"
        assert compiled["fallback_policy"] == "none"

    assert plan.node_map()["mouse_click"].op == "click_target"


def test_g04b3_b06_is_projection_only_and_does_not_grant_input_authority() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("input_executor",),
        spec_ids=("input.click_target",),
    )
    assert payload["projection_only"] is True
    assert payload["runtime_invoked"] is False
    assert payload["hidden_fallback"] is False
    assert payload["selection_authority"] == "brain_or_authoring_caller"
