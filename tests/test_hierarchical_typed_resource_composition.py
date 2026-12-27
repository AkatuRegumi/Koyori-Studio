from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_hierarchical_compiler import (
    flatten_canonical_subblueprint_composition,
)
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation,
    plan_canonical_parent_instance_creation,
)
from automation_studio.dependency_closed_blueprint_clipboard import (
    build_dependency_closed_clipboard,
    paste_dependency_closed_clipboard,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import (
    RuntimePlanCompileError,
    compile_blueprint_v2_to_runtime_plan,
)
from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest,
    extract_selected_graph_to_subblueprint,
)
from automation_studio.typed_resource_composition import (
    canonicalize_typed_resource_composition,
    typed_resource_domain_key,
)
from automation_studio.visual_target_click_module_authoring import (
    VisualTargetClickModuleRequest,
    build_visual_target_click_child_project,
    create_visual_target_click_module,
)


def _request(module_id: str = "visual_target_click") -> VisualTargetClickModuleRequest:
    return VisualTargetClickModuleRequest(
        module_id=module_id,
        display_name=f"Visual {module_id}",
        title_match_mode="contains",
        title_match_value="Stable Surface",
        window_class="Chrome_WidgetWin_1",
        process_executable="msedge.exe",
        target_rgb=(90, 180, 230),
        tolerance=8,
        min_pixels=32,
        component_min_pixels=32,
        component_max_instances=12,
        click_count=4,
        max_cycles=500,
    )


def _parent() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="Hierarchical Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
    )


def _add_instance(
    parent: BlueprintV2Project,
    *,
    parent_path: Path,
    child_path: Path,
    instance_id: str,
) -> None:
    plan = plan_canonical_parent_instance_creation(
        parent,
        parent_path=parent_path,
        child_path=child_path,
        registry=default_registry(),
        reference_id="visual_definition",
        instance_id=instance_id,
        display_name=instance_id,
        position=Position(300, 160),
    )
    instance = apply_canonical_parent_instance_creation(parent, plan)
    parent.edges.append(
        BlueprintV2Edge(
            id=f"start_to_{instance_id}",
            kind="exec",
            src_node="start",
            src_port="success",
            dst_node=instance.instance_id,
            dst_port="exec_in",
        )
    )


def test_same_resource_definition_two_instances_share_one_canonical_typed_fact(
    tmp_path: Path,
) -> None:
    registry = default_registry()
    child_path = tmp_path / "modules" / "visual.blueprint_v2.json"
    child_path.parent.mkdir(parents=True)
    save_blueprint_v2(build_visual_target_click_child_project(_request()), child_path)

    parent_path = tmp_path / "parent.blueprint_v2.json"
    parent = _parent()
    _add_instance(parent, parent_path=parent_path, child_path=child_path, instance_id="visual_a")
    _add_instance(parent, parent_path=parent_path, child_path=child_path, instance_id="visual_b")
    save_blueprint_v2(parent, parent_path)

    composition = flatten_canonical_subblueprint_composition(
        parent, registry, source_path=parent_path
    )
    typed_rows = [
        typed_resource_domain_key(resource)
        for resource in composition.project.resources
        if typed_resource_domain_key(resource) is not None
    ]
    assert len(typed_rows) == len(set(typed_rows))
    assert composition.project.meta["canonical_hierarchical_typed_resource_contract"]
    assert any(resource.id == "visual_a/window_binding" for resource in composition.project.resources)
    assert not any(resource.id == "visual_b/window_binding" for resource in composition.project.resources)
    node_map = composition.project.node_map()
    assert (
        node_map["visual_a/window_resource"].params["resource_id"]
        == node_map["visual_b/window_resource"].params["resource_id"]
        == "visual_a/window_binding"
    )
    plan = compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=parent_path)
    assert plan.meta["canonical_hierarchical_typed_resource_contract"]


def test_same_domain_identity_with_different_child_facts_fails_with_provenance(
    tmp_path: Path,
) -> None:
    registry = default_registry()
    modules = tmp_path / "modules"
    modules.mkdir()
    child_a = build_visual_target_click_child_project(_request())
    child_b = deepcopy(child_a)
    child_b.name = "Conflicting Visual"
    assert child_b.blueprint_interface is not None
    child_b.blueprint_interface.definition_document_id = "definition.visual.conflicting"
    child_b.blueprint_interface.revision_or_hash = "sha256:conflicting-interface"
    window = next(item for item in child_b.resources if item.resource_type == "window_binding")
    window.value["title_match"]["value"] = "Different Surface"
    save_blueprint_v2(child_a, modules / "visual_a.blueprint_v2.json")
    save_blueprint_v2(child_b, modules / "visual_b.blueprint_v2.json")

    parent_path = tmp_path / "parent.blueprint_v2.json"
    parent = _parent()
    plan_a = plan_canonical_parent_instance_creation(
        parent,
        parent_path=parent_path,
        child_path=modules / "visual_a.blueprint_v2.json",
        registry=registry,
        reference_id="visual_a",
        instance_id="visual_a",
    )
    apply_canonical_parent_instance_creation(parent, plan_a)
    plan_b = plan_canonical_parent_instance_creation(
        parent,
        parent_path=parent_path,
        child_path=modules / "visual_b.blueprint_v2.json",
        registry=registry,
        reference_id="visual_b",
        instance_id="visual_b",
    )
    apply_canonical_parent_instance_creation(parent, plan_b)
    parent.edges.extend(
        [
            BlueprintV2Edge("start_a", "exec", "start", "success", "visual_a", "exec_in"),
            BlueprintV2Edge("start_b", "exec", "start", "success", "visual_b", "exec_in"),
        ]
    )
    save_blueprint_v2(parent, parent_path)

    with pytest.raises(RuntimePlanCompileError) as caught:
        compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=parent_path)
    text = str(caught.value)
    assert "CANONICAL_HIERARCHICAL_TYPED_RESOURCE_IDENTITY_CONFLICT" in text
    assert "visual_a" in text
    assert "visual_b" in text
    assert "window_binding:visual_target_click" in text


def test_product_authoring_copy_paste_extract_with_original_instance_kept(
    tmp_path: Path,
) -> None:
    registry = default_registry()
    parent_path = tmp_path / "parent.blueprint_v2.json"
    parent = _parent()
    save_blueprint_v2(parent, parent_path)

    created = create_visual_target_click_module(
        parent,
        parent_path=parent_path,
        registry=registry,
        request=_request(),
        position=Position(260, 0),
    )
    original_instance = apply_canonical_parent_instance_creation(parent, created.parent_plan)
    parent.edges.append(
        BlueprintV2Edge(
            "start_original",
            "exec",
            "start",
            "success",
            original_instance.instance_id,
            "exec_in",
        )
    )
    save_blueprint_v2(parent, parent_path)

    child = load_blueprint_v2(created.child_path)
    payload = build_dependency_closed_clipboard(
        child,
        selected_node_ids=[node.id for node in child.nodes],
        registry=registry,
        source_document_id="visual-child",
        source_project_path=created.child_path,
    )
    pasted = paste_dependency_closed_clipboard(
        parent,
        payload,
        target_x=420,
        target_y=220,
        target_project_path=parent_path,
        registry=registry,
    )
    gate_id = next(
        node.id
        for node in pasted.project.nodes
        if node.id in pasted.node_ids and node.spec == "orchestrator.bounded_cycle_gate"
    )
    pasted.project.edges.append(
        BlueprintV2Edge(
            "start_pasted",
            "exec",
            "start",
            "success",
            gate_id,
            "exec_in",
        )
    )

    extracted = extract_selected_graph_to_subblueprint(
        pasted.project,
        parent_path=parent_path,
        registry=registry,
        selected_node_ids=pasted.node_ids,
        request=SelectedGraphSubBlueprintRequest(
            module_id="repacked_visual",
            display_name="Repacked Visual",
        ),
    )
    assert extracted.child_path.exists()
    assert any(
        item.instance_id == original_instance.instance_id
        for item in extracted.parent_candidate.subblueprint_instances
    )
    compile_blueprint_v2_to_runtime_plan(
        extracted.parent_candidate,
        registry,
        source_path=parent_path,
    )


@pytest.mark.parametrize(
    ("resource_type", "identity_key"),
    [
        ("window_binding", "binding_id"),
        ("capture_source", "source_id"),
        ("capture_transport", "transport_id"),
        ("output_transport", "transport_id"),
        ("supervised_desktop_io_policy", "policy_id"),
        ("observer_profile", "profile_id"),
        ("evidence_resolution_profile", "profile_id"),
        ("evidence_fusion_profile", "profile_id"),
        ("controller_profile", "profile_id"),
        ("game_control_profile", "profile_id"),
        ("model_resource", "model_resource_id"),
    ],
)
def test_shared_planner_canonicalizes_all_known_typed_identity_families(
    resource_type: str, identity_key: str
) -> None:
    identity = f"{resource_type}:shared"
    first = BlueprintV2Resource(
        id="first",
        resource_type=resource_type,
        name="First display name",
        note="presentation only",
        value={identity_key: identity, "resource_revision": "rev-0001", "setting": 7},
    )
    second = BlueprintV2Resource(
        id="second",
        resource_type=resource_type,
        name="Different display name",
        note="also presentation only",
        value={identity_key: identity, "resource_revision": "rev-0001", "setting": 7},
    )
    result = canonicalize_typed_resource_composition([first, second])
    assert result.ok
    assert [item.id for item in result.resources] == ["first"]
    assert result.outer_alias_map["second"] == "first"

    conflicting = deepcopy(second)
    conflicting.value["setting"] = 8
    conflict_result = canonicalize_typed_resource_composition([first, conflicting])
    assert not conflict_result.ok
    assert conflict_result.issues[0].domain_identity == identity
