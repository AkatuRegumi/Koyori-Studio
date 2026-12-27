from copy import deepcopy
import pytest
from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, BlueprintV2Resource, BlueprintV2Edge
from automation_studio.blueprint_v2.models import Position
from automation_studio.formal_resource_authoring import default_formal_resource_value
from automation_studio.nodes import default_registry
from automation_studio.composition_resource_authoring import inspect_composition_resources, rebind_input_policy, reuse_equivalent_resources


def policy(key, actions=100):
    value = default_formal_resource_value("supervised_desktop_io_policy", key)
    value["allowed_actions"] = ["key_press"]
    value["max_actions"] = actions
    return BlueprintV2Resource(key, "supervised_desktop_io_policy", key, value)


def project_with_policies():
    p = BlueprintV2Project(name="Two Policies", entry_node="s", nodes=[
        BlueprintV2Node("s", "core.start", "Start", Position()),
        BlueprintV2Node("consumer", "input.key_press", "Key", Position(), {"key": "A"}),
        BlueprintV2Node("ref", "resource.supervised_desktop_io_policy", "Policy reference", Position(), {"resource_id": "old"}),
    ], resources=[policy("old", 100), policy("chosen", 50)], edges=[
        BlueprintV2Edge("begin", "exec", "s", "success", "consumer", "exec_in"),
        BlueprintV2Edge("policy", "resource", "ref", "supervised_desktop_io_policy", "consumer", "supervised_desktop_io_policy")])
    return p


def test_explicit_narrowing_rebind_updates_both_identity_layers_and_keeps_original():
    p = project_with_policies(); before = p.to_dict()
    p.nodes[2].spec = "resource.supervised_desktop_io_policy"
    result = rebind_input_policy(p, target_id="chosen", remove_ids=["old"], selected_consumers=["consumer", "ref"], registry=default_registry())
    assert [r.id for r in result.resources] == ["chosen"]
    assert result.nodes[2].params["resource_id"] == "chosen"
    assert result.edges == p.edges
    from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
    plan = compile_blueprint_v2_to_runtime_plan(result, default_registry())
    binding = next(n for n in plan.nodes if n.id == "consumer").input_bindings["supervised_desktop_io_policy"]
    assert next(r for r in plan.resources if r.id == binding.resource_id).value["policy_id"] == "chosen"
    assert p.to_dict() == before


@pytest.mark.parametrize("case", ["wider_budget", "wider_action", "different_window", "unselected", "takeover"])
def test_incompatible_or_incomplete_selection_is_rejected_without_mutation(case):
    p = project_with_policies()
    chosen = p.resources[1].value
    selected = ["consumer", "ref"]
    if case == "wider_budget": chosen["max_actions"] = 101
    if case == "wider_action": chosen["allowed_actions"].append("mouse_click")
    if case == "different_window": chosen["capture_scope"] = "window"; chosen["window_binding_id"] = "another"
    if case == "unselected": selected = ["ref"]
    if case == "takeover": chosen["allow_human_takeover"] = False
    before = p.to_dict()
    with pytest.raises(ValueError):
        rebind_input_policy(p, target_id="chosen", remove_ids=["old"], selected_consumers=selected, registry=default_registry())
    assert p.to_dict() == before


def test_same_identity_is_not_equivalence_and_equivalent_resources_use_original_canonicalizer():
    p = project_with_policies()
    p.resources[1].value["policy_id"] = "old"
    with pytest.raises(ValueError, match="冲突"):
        reuse_equivalent_resources(p)
    p.resources[1].value = deepcopy(p.resources[0].value)
    result = reuse_equivalent_resources(p)
    assert len(result.resources) == 1
    assert result.resources[0].id == "old"


def test_output_transports_are_resolved_per_consumer():
    from automation_studio.blueprint_v2 import load_blueprint_v2
    from automation_studio.io_transport_resource_foundation_v4319 import P1C_PROJECT
    from pathlib import Path
    p = load_blueprint_v2(Path(__file__).resolve().parents[1]/P1C_PROJECT)
    original_resource = next(r for r in p.resources if r.id == "output_transport_p1c")
    original_node = next(n for n in p.nodes if n.id == "output_transport")
    alternate = deepcopy(original_resource); alternate.id = "alternate"
    alternate.value["transport_id"] = "transport.alternate"
    p.resources.append(alternate)
    alternate_node = deepcopy(original_node); alternate_node.id = "alternate_node"
    alternate_node.params["resource_id"] = alternate.id; p.nodes.append(alternate_node)
    next(e for e in p.edges if e.id == "r_output_transport_mouse_click").src_node = alternate_node.id
    facts = inspect_composition_resources(p, default_registry())
    assert facts["output_consumers"]["mouse_click"] == "transport.alternate"
    assert facts["output_consumers"]["mouse_move"] != "transport.alternate"


def test_two_independent_blueprints_paste_then_explicit_policy_organization(tmp_path):
    from automation_studio.dependency_closed_blueprint_clipboard import build_dependency_closed_clipboard, paste_dependency_closed_clipboard
    from automation_studio.blueprint_v2 import save_blueprint_v2
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, resolve_saved_blueprint_live_execution_request
    source, target = project_with_policies(), project_with_policies()
    source.resources = source.resources[:1]
    target.resources = target.resources[1:]
    target.nodes[2].params["resource_id"] = "chosen"
    source_path, target_path = tmp_path/"source.json", tmp_path/"target.json"
    save_blueprint_v2(source, source_path); save_blueprint_v2(target, target_path)
    before_source = source_path.read_bytes()
    registry = default_registry()
    payload = build_dependency_closed_clipboard(source, selected_node_ids=["consumer"], registry=registry, source_project_path=str(source_path))
    pasted = paste_dependency_closed_clipboard(target, payload, target_x=15000, target_y=100,
                                              target_project_path=str(target_path)).project
    save_blueprint_v2(pasted, target_path)
    with pytest.raises(ValueError, match="LIVE_EXECUTION_POLICY_AMBIGUOUS"):
        resolve_saved_blueprint_live_execution_request(CanonicalApplicationRunRequest(target_path,
            execution_mode="live_auto", operator_confirmed_real_input=True))
    remove = [r.id for r in pasted.resources if r.resource_type == "supervised_desktop_io_policy" and r.id != "chosen"]
    result = rebind_input_policy(pasted, target_id="chosen", remove_ids=remove,
        selected_consumers=[n.id for n in pasted.nodes], registry=registry, source_path=target_path)
    save_blueprint_v2(result, target_path)
    assert len([r for r in result.resources if r.resource_type == "supervised_desktop_io_policy"]) == 1
    assert source_path.read_bytes() == before_source


def test_shared_child_policy_cannot_be_silently_removed_by_parent(tmp_path):
    from tests.test_subblueprint_product_authoring import completed_child, ordinary
    from automation_studio.subblueprint_authoring import publish_definition_and_plan
    from automation_studio.canonical_parent_instance_authoring import apply_canonical_parent_instance_creation
    from automation_studio.blueprint_v2 import save_blueprint_v2
    registry = default_registry(); parent = project_with_policies()
    child = completed_child(registry)
    child.resources = [policy("child_policy", 40)]
    parent_path, child_path = tmp_path/"p.json", tmp_path/"child.json"
    save_blueprint_v2(parent, parent_path)
    plan = publish_definition_and_plan(parent, parent_path=parent_path, target=child_path, child=child, registry=registry)
    apply_canonical_parent_instance_creation(parent, plan)
    before = child_path.read_bytes()
    with pytest.raises(ValueError, match="共享子定义"):
        rebind_input_policy(parent, target_id="chosen", remove_ids=["old"],
            selected_consumers=[n.id for n in parent.nodes], registry=registry, source_path=parent_path)
    assert child_path.read_bytes() == before


def test_bounded_policy_uses_its_formal_semantic_scope_and_not_output_backend_count():
    p = BlueprintV2Project(name="Bounded Policies", entry_node="start", nodes=[
        BlueprintV2Node("start", "core.start", "Start", Position()),
        BlueprintV2Node("ref", "resource.input_execution_policy", "Reference", Position(), {"resource_id": "old"})])
    for key, budget in (("old", 20), ("chosen", 10)):
        value = default_formal_resource_value("input_execution_policy", key)
        value["max_dispatches"] = budget
        p.resources.append(BlueprintV2Resource(key, "input_execution_policy", key, value))
    result = rebind_input_policy(p, target_id="chosen", remove_ids=["old"], selected_consumers=["ref"], registry=default_registry())
    assert len(result.resources) == 1 and result.nodes[1].params["resource_id"] == "chosen"
    p.resources[1].value["max_dispatches"] = 21
    with pytest.raises(ValueError, match="预算"):
        rebind_input_policy(p, target_id="chosen", remove_ids=["old"], selected_consumers=["ref"], registry=default_registry())
