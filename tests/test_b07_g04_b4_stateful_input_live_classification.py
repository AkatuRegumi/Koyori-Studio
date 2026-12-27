from __future__ import annotations

from automation_studio.blueprint_authoring_query import query_blueprint_authoring_capabilities
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    NODE_EXECUTION_HOST_CAPABILITY_MISSING,
    default_registry,
)


_STATEFUL_SPECS = (
    "input.key_down",
    "input.key_up",
    "input.mouse_down",
    "input.mouse_up",
)

_BROAD_SUPERVISED_SPECS = (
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


def test_g04b4_stateful_input_is_explicitly_supported_in_canonical_live_product() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("input_executor",),
        spec_ids=_STATEFUL_SPECS,
        limit=16,
    )
    assert payload["candidate_count"] == len(_STATEFUL_SPECS)
    for spec_id in _STATEFUL_SPECS:
        candidate = _candidate(payload, spec_id)
        assessment = candidate["context_assessment"]
        assert assessment["status"] == "supported"
        assert assessment["admissible"] is True
        assert assessment["reason_code"] == ""
        assert assessment["required_host_capabilities"] == ["input_executor"]
        assert assessment["missing_host_capabilities"] == []
        assert "stateful_input" in candidate["capabilities"]
        resources = {item["name"] for item in candidate["resource_bindings"]}
        assert {"supervised_desktop_io_policy", "output_transport"} <= resources


def test_g04b4_stateful_input_fails_authoring_admission_when_input_executor_is_missing() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=("input.key_down", "input.key_up"),
        limit=8,
    )
    for spec_id in ("input.key_down", "input.key_up"):
        assessment = _candidate(payload, spec_id)["context_assessment"]
        assert assessment["status"] == "supported"
        assert assessment["admissible"] is False
        assert assessment["reason_code"] == NODE_EXECUTION_HOST_CAPABILITY_MISSING
        assert assessment["required_host_capabilities"] == ["input_executor"]
        assert assessment["missing_host_capabilities"] == ["input_executor"]


def test_g04b4_no_broad_supervised_input_remains_live_product_unspecified() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("input_executor",),
        spec_ids=_BROAD_SUPERVISED_SPECS,
        limit=64,
    )
    assert payload["candidate_count"] == len(_BROAD_SUPERVISED_SPECS)
    for spec_id in _BROAD_SUPERVISED_SPECS:
        candidate = _candidate(payload, spec_id)
        assessment = candidate["context_assessment"]
        assert assessment["status"] == "supported"
        assert assessment["admissible"] is True
        assert assessment["required_host_capabilities"] == ["input_executor"]
        assert "supervised_input_consumer" in candidate["capabilities"]
        requirements = {
            item["port_name"]: item for item in candidate["authoring_requirements"]
        }
        assert requirements["supervised_desktop_io_policy"]["required"] is True
        assert requirements["output_transport"]["required"] is True
        assert requirements["output_transport"]["cardinality"] == "exactly_one_per_consumer"
