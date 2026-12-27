from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    default_registry,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
    SupervisedDesktopIOError,
    _bound_resource_ids,
    _resolve_effective_supervised_policy,
)


ROOT = Path(__file__).resolve().parents[1]
MAIN = (
    ROOT
    / "examples"
    / "b07_dnf_role_abyss_graduation"
    / "MainRoleAbyssLoop.blueprint_v2.json"
)
HOSTS = ("ocr_executor", "probe_executor", "input_executor")


def _policy_value(
    *,
    policy_id: str = "supervised_policy:test.shared",
    max_target_age_ms: int = 5000,
) -> dict:
    return {
        "schema": "supervised_desktop_io_policy_resource_v0_1",
        "policy_id": policy_id,
        "mode": "supervised_broad_desktop_real",
        "capture_scope": "virtual_desktop",
        "window_binding_id": "",
        "monitor_index": 0,
        "allowed_actions": ["mouse_click", "key_press"],
        "allowed_coordinate_spaces": ["screen", "window_client"],
        "max_actions": 1024,
        "max_total_duration_ms": 60000,
        "max_actions_per_second": 64,
        "max_action_burst": 16,
        "max_target_age_ms": max_target_age_ms,
        "require_fresh_action_target": True,
        "require_operator_presence": True,
        "require_emergency_stop": True,
        "allow_human_takeover": True,
        "resource_revision": "rev-test",
    }


def _resource(
    resource_id: str,
    *,
    policy_id: str = "supervised_policy:test.shared",
    max_target_age_ms: int = 5000,
    instance_path: str,
):
    value = _policy_value(
        policy_id=policy_id,
        max_target_age_ms=max_target_age_ms,
    )
    value["__resource_id"] = "canonical/shared_policy"
    return SimpleNamespace(
        id=resource_id,
        resource_type=SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
        value=value,
        source="blueprint_v2_resource_node_ref",
        source_node=resource_id,
        source_port="supervised_desktop_io_policy",
        provenance={
            "instance_path": instance_path,
            "definition_document_id": f"definition:{instance_path}",
            "source_node_id": "supervised_policy",
        },
    )


def test_equivalent_hierarchical_policy_wrappers_resolve_to_one_effective_authority() -> None:
    plan = SimpleNamespace(
        resources=[
            _resource("child_a/supervised_policy", instance_path="child_a"),
            _resource("child_b/supervised_policy", instance_path="child_b"),
        ]
    )

    resource_id, policy, diagnostics = _resolve_effective_supervised_policy(
        plan,
        [
            "child_a/supervised_policy",
            "child_b/supervised_policy",
        ],
    )

    assert resource_id == "child_a/supervised_policy"
    assert policy.policy_id == "supervised_policy:test.shared"
    assert diagnostics["wrapper_resource_count"] == 2
    assert diagnostics["equivalent_wrapper_resources"] is True
    assert diagnostics["backing_resource_ids"] == ["canonical/shared_policy"]
    assert {
        item["instance_path"] for item in diagnostics["provenance"]
    } == {"child_a", "child_b"}


def test_same_policy_identity_with_conflicting_runtime_facts_fails_closed_with_provenance() -> None:
    plan = SimpleNamespace(
        resources=[
            _resource(
                "child_a/supervised_policy",
                instance_path="child_a",
                max_target_age_ms=5000,
            ),
            _resource(
                "child_b/supervised_policy",
                instance_path="child_b",
                max_target_age_ms=2500,
            ),
        ]
    )

    with pytest.raises(SupervisedDesktopIOError) as exc_info:
        _resolve_effective_supervised_policy(
            plan,
            [
                "child_a/supervised_policy",
                "child_b/supervised_policy",
            ],
        )

    exc = exc_info.value
    assert exc.code == "SUPERVISED_DESKTOP_IO_POLICY_ID_CONFLICT"
    assert exc.diagnostics["policy_id"] == "supervised_policy:test.shared"
    assert exc.diagnostics["wrapper_resource_count"] == 2
    assert {
        row["provenance"]["instance_path"]
        for row in exc.diagnostics["wrappers"]
    } == {"child_a", "child_b"}


def test_distinct_policy_identities_remain_ambiguous_and_fail_closed() -> None:
    plan = SimpleNamespace(
        resources=[
            _resource(
                "child_a/supervised_policy",
                instance_path="child_a",
                policy_id="supervised_policy:test.a",
            ),
            _resource(
                "child_b/supervised_policy",
                instance_path="child_b",
                policy_id="supervised_policy:test.b",
            ),
        ]
    )

    with pytest.raises(SupervisedDesktopIOError) as exc_info:
        _resolve_effective_supervised_policy(
            plan,
            [
                "child_a/supervised_policy",
                "child_b/supervised_policy",
            ],
        )

    exc = exc_info.value
    assert exc.code == "SUPERVISED_DESKTOP_IO_POLICY_AMBIGUOUS"
    assert exc.diagnostics["policy_ids"] == [
        "supervised_policy:test.a",
        "supervised_policy:test.b",
    ]


def test_b07_total_flow_compiles_multiple_wrappers_but_one_effective_policy_authority() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(MAIN),
        default_registry(),
        source_path=MAIN,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=HOSTS,
    )
    wrapper_ids = _bound_resource_ids(
        plan,
        "supervised_desktop_io_policy",
    )

    assert len(wrapper_ids) > 1
    resource_id, policy, diagnostics = _resolve_effective_supervised_policy(
        plan,
        wrapper_ids,
    )

    assert resource_id in wrapper_ids
    assert policy.policy_id == "supervised_policy:b07_dnf_role_abyss"
    assert diagnostics["wrapper_resource_count"] == len(wrapper_ids)
    assert diagnostics["equivalent_wrapper_resources"] is True
    assert len(diagnostics["backing_resource_ids"]) == 1
