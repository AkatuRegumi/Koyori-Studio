from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation, plan_canonical_parent_instance_creation,
)
from automation_studio.canonical_subblueprint_instance import validate_canonical_subblueprint_instances
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.subblueprint_authoring import (
    new_blank_definition, adapt_ordinary_definition, publish_definition_and_plan,
    unique_definition_path, validate_adapted_boundary,
)


def ordinary(name="original"):
    return BlueprintV2Project(name=name, entry_node="s", nodes=[
        BlueprintV2Node("s", "core.start", "Start", Position()),
        BlueprintV2Node("log", "core.log", "Log", Position(250, 0), {"message": name}),
    ], edges=[BlueprintV2Edge("s_log", "exec", "s", "success", "log", "exec_in")])


def completed_child(registry, name="child"):
    child = new_blank_definition(name, registry)
    child.nodes.append(BlueprintV2Node("body", "core.log", "Body", Position(300, 100), {"message": name}))
    child.edges = [BlueprintV2Edge("in", "exec", "entry", "success", "body", "exec_in"),
                   BlueprintV2Edge("out", "exec", "body", "success", "completed", "exec_in")]
    return child


def test_blank_is_saveable_with_real_ports_but_never_executable_until_completed(tmp_path):
    registry = default_registry()
    parent = ordinary()
    path = tmp_path / "parent.blueprint_v2.json"
    save_blueprint_v2(parent, path)
    child = new_blank_definition("空白模块", registry)
    target = unique_definition_path(tmp_path / "modules", "空白模块")
    plan = publish_definition_and_plan(parent, parent_path=path, target=target, child=child, registry=registry)
    assert parent.subblueprint_instances == []
    apply_canonical_parent_instance_creation(parent, plan)
    parent.edges.append(BlueprintV2Edge("invoke", "exec", "log", "success", plan.instance.instance_id, "begin"))
    assert [p.display_name for p in child.blueprint_interface.ports] == ["开始", "完成"]
    assert registry.get(child.nodes[0].spec).runtime is None
    with pytest.raises(ValueError, match="SUBBLUEPRINT_BODY_INCOMPLETE"):
        compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=path)
    ready = completed_child(registry)
    ready.blueprint_interface = child.blueprint_interface
    save_blueprint_v2(ready, target)
    save_blueprint_v2(parent, path)
    runtime = compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(path), registry, source_path=path)
    result = run_minimal_runtime_plan(runtime)
    assert result.ok, result.error
    assert result.visited[-1] == plan.instance.instance_id + "/body"
    assert not any(n.id.endswith(("/entry", "/completed")) for n in runtime.nodes)
    assert runtime.meta["canonical_hierarchical_unique_runner"] is True
    assert runtime.meta["canonical_hierarchical_source_map"][result.visited[-1]]["source_node_id"] == "body"
    ids = {n.id for n in runtime.nodes}
    assert all(e.dst_node in ids and e.provenance["runtime_dst_node_id"] == e.dst_node for e in runtime.edges)


def test_existing_blueprint_copy_preserves_standalone_and_child_behavior(tmp_path):
    registry = default_registry()
    source = tmp_path / "original.blueprint_v2.json"
    save_blueprint_v2(ordinary("first"), source)
    before = source.read_bytes()
    child, entry, outputs = adapt_ordinary_definition(source, registry)
    validate_adapted_boundary(child, registry, entry, outputs)
    parent = ordinary("parent")
    path = tmp_path / "parent.blueprint_v2.json"
    save_blueprint_v2(parent, path)
    target = unique_definition_path(source.parent, child.name)
    plan = publish_definition_and_plan(parent, parent_path=path, target=target, child=child, registry=registry)
    apply_canonical_parent_instance_creation(parent, plan)
    parent.edges.append(BlueprintV2Edge("invoke", "exec", "log", "success", plan.instance.instance_id, "begin"))
    original_run = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(source), registry, source_path=source))
    copy_run = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(child, registry, source_path=target))
    composed_run = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=path))
    assert original_run.ok and copy_run.ok and composed_run.ok
    assert original_run.visited == ["s", "log"]
    assert copy_run.visited == ["log"]  # structural start gateway is compile-time only
    assert composed_run.visited == ["s", "log", plan.instance.instance_id + "/log"]
    assert source.read_bytes() == before


def test_several_children_order_and_shared_definition_roundtrip(tmp_path):
    registry = default_registry()
    parent, path = ordinary(), tmp_path / "parent.blueprint_v2.json"
    save_blueprint_v2(parent, path)
    previous = "log"
    expected = ["s", "log"]
    for number in range(2):
        child = completed_child(registry, f"module{number}")
        target = unique_definition_path(tmp_path / "modules", child.name)
        plan = publish_definition_and_plan(parent, parent_path=path, target=target, child=child, registry=registry)
        apply_canonical_parent_instance_creation(parent, plan)
        parent.edges.append(BlueprintV2Edge(f"invoke{number}", "exec", previous, "success" if previous == "log" else "completed", plan.instance.instance_id, "begin"))
        previous = plan.instance.instance_id
        expected.append(previous + "/body")
    shared = plan_canonical_parent_instance_creation(parent, parent_path=path, child_path=target, registry=registry)
    apply_canonical_parent_instance_creation(parent, shared)
    assert len(parent.subblueprints) == 2
    parent.edges.append(BlueprintV2Edge("shared", "exec", previous, "completed", shared.instance.instance_id, "begin"))
    expected.append(shared.instance.instance_id + "/body")
    save_blueprint_v2(parent, path)
    plan = compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(path), registry, source_path=path)
    result = run_minimal_runtime_plan(plan)
    assert result.ok and result.visited == expected


@pytest.mark.parametrize("fault", ["disconnected", "empty", "disabled", "cycle"])
def test_incomplete_gateway_rejected_without_runtime(fault):
    registry = default_registry()
    child = completed_child(registry)
    if fault == "disconnected":
        child.edges.pop()
    elif fault == "empty":
        child.edges = [BlueprintV2Edge("empty", "exec", "entry", "success", "completed", "exec_in")]
    elif fault == "disabled":
        child.nodes[0].enabled = False
    else:
        child.edges[0].dst_node = "entry"
    with pytest.raises(ValueError, match="SUBBLUEPRINT_BODY_INCOMPLETE"):
        compile_blueprint_v2_to_runtime_plan(child, registry)


def test_exclusive_publish_save_failure_and_parent_untouched(tmp_path, monkeypatch):
    import automation_studio.subblueprint_authoring as module
    registry = default_registry()
    parent, path = ordinary(), tmp_path / "parent.json"
    save_blueprint_v2(parent, path)
    before = parent.to_dict()
    target = tmp_path / "modules" / "new.json"
    child = new_blank_definition("new", registry)
    def fail(*args):
        raise OSError("read only volume")
    monkeypatch.setattr(module.os, "link", fail)
    with pytest.raises(OSError):
        publish_definition_and_plan(parent, parent_path=path, target=target, child=child, registry=registry)
    assert parent.to_dict() == before and not target.exists()
    assert not list(target.parent.glob("*.tmp"))
    target.write_text("existing", "utf-8")
    with pytest.raises(FileExistsError):
        publish_definition_and_plan(parent, parent_path=path, target=target, child=child, registry=registry)
    assert target.read_text("utf-8") == "existing"


def test_cross_volume_rejected_before_publication(tmp_path, monkeypatch):
    import automation_studio.subblueprint_authoring as module
    def fail(*args):
        raise ValueError("different volumes")
    monkeypatch.setattr(module.os.path, "relpath", fail)
    with pytest.raises(ValueError, match="跨磁盘"):
        publish_definition_and_plan(ordinary(), parent_path=tmp_path/"p.json", target=tmp_path/"child.json",
                                    child=new_blank_definition("draft", default_registry()), registry=default_registry())
    assert not (tmp_path/"child.json").exists()


def test_pin_missing_duplicate_identity_and_recursion_are_rejected(tmp_path):
    registry = default_registry()
    parent, path = ordinary(), tmp_path / "parent.json"
    save_blueprint_v2(parent, path)
    child = completed_child(registry)
    target = tmp_path / "child.json"
    plan = publish_definition_and_plan(parent, parent_path=path, target=target, child=child, registry=registry)
    apply_canonical_parent_instance_creation(parent, plan)
    child.blueprint_interface.revision_or_hash = "changed"
    save_blueprint_v2(child, target)
    report = validate_canonical_subblueprint_instances(parent, registry, source_path=path)
    assert any("PIN_MISMATCH" in i.code for i in report.issues)
    child.blueprint_interface = plan.instance.pinned_interface_snapshot
    save_blueprint_v2(child, target)
    duplicate = tmp_path / "duplicate.json"
    save_blueprint_v2(child, duplicate)
    second = plan_canonical_parent_instance_creation(parent, parent_path=path, child_path=duplicate, registry=registry)
    apply_canonical_parent_instance_creation(parent, second)
    report = validate_canonical_subblueprint_instances(parent, registry, source_path=path)
    assert any("DUPLICATE_DEFINITION_IDENTITY" in i.code for i in report.issues)
    target.unlink()
    with pytest.raises(ValueError):
        compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=path)


def test_branch_interface_cannot_drop_an_outcome_or_choose_another_entry(tmp_path):
    registry = default_registry()
    project = ordinary()
    project.nodes += [BlueprintV2Node("branch", "logic.branch", "Branch", Position()),
                      BlueprintV2Node("other", "core.log", "Other", Position(), {"message": "other"})]
    # Pick the actual registered branch ports below; no fixture-only NodeSpec.
    spec = registry.get("logic.branch")
    ports = [p.name for p in spec.outputs if p.layer == "exec" and p.name != "failure"]
    project.edges = [BlueprintV2Edge("s_branch", "exec", "s", "success", "branch", "exec_in"),
                     BlueprintV2Edge("yes", "exec", "branch", ports[0], "log", "exec_in"),
                     BlueprintV2Edge("no", "exec", "branch", ports[1], "other", "exec_in")]
    path = tmp_path / "branch.json"
    save_blueprint_v2(project, path)
    child, entry, outputs = adapt_ordinary_definition(path, registry)
    assert len(outputs) == 2
    validate_adapted_boundary(child, registry, entry, outputs)
    child.blueprint_interface.ports.pop()
    child.blueprint_interface.bindings.pop()
    with pytest.raises(ValueError, match="全部正常出口"):
        validate_adapted_boundary(child, registry, entry, outputs)


def test_nested_relative_references_preserve_behavior_and_fresh_copy_identity(tmp_path):
    registry = default_registry()
    source_dir = tmp_path / "library"
    source_dir.mkdir()
    leaf_path = source_dir / "leaf.json"
    leaf = completed_child(registry, "leaf")
    save_blueprint_v2(leaf, leaf_path)
    original = ordinary("nested original")
    source = source_dir / "original.json"
    save_blueprint_v2(original, source)
    nested = plan_canonical_parent_instance_creation(original, parent_path=source, child_path=leaf_path, registry=registry)
    apply_canonical_parent_instance_creation(original, nested)
    original.edges.append(BlueprintV2Edge("nested", "exec", "log", "success", nested.instance.instance_id, "begin"))
    save_blueprint_v2(original, source)
    before_source, before_leaf = source.read_bytes(), leaf_path.read_bytes()
    child, entry, outputs = adapt_ordinary_definition(source, registry)
    validate_adapted_boundary(child, registry, entry, outputs)
    assert child.subblueprints[0].path == "leaf.json"
    parent, path = ordinary("outer"), tmp_path / "outer.json"
    save_blueprint_v2(parent, path)
    copied_path = unique_definition_path(source.parent, "module")
    plan = publish_definition_and_plan(parent, parent_path=path, target=copied_path, child=child, registry=registry)
    apply_canonical_parent_instance_creation(parent, plan)
    parent.edges.append(BlueprintV2Edge("invoke", "exec", "log", "success", plan.instance.instance_id, "begin"))
    result = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=path))
    assert result.ok, result.error
    assert result.visited[-1] == plan.instance.instance_id + "/" + nested.instance.instance_id + "/body"
    assert source.read_bytes() == before_source and leaf_path.read_bytes() == before_leaf


def test_recursive_new_reference_refused_before_definition_publication(tmp_path):
    from automation_studio.blueprint_v2 import BlueprintV2SubBlueprintRef, SubBlueprintInstance
    registry = default_registry()
    parent = completed_child(registry, "root")
    path = tmp_path / "root.json"
    save_blueprint_v2(parent, path)
    child = completed_child(registry, "cycle")
    child.subblueprints.append(BlueprintV2SubBlueprintRef(id="root", path="root.json"))
    interface = parent.blueprint_interface
    child.subblueprint_instances.append(SubBlueprintInstance(instance_id="recursive", definition_ref="root",
        resolved_definition_document_id=interface.definition_document_id,
        pinned_interface_revision_or_hash=interface.revision_or_hash,
        pinned_interface_snapshot=deepcopy(interface)))
    target = tmp_path / "cycle.json"
    before = parent.to_dict()
    with pytest.raises(ValueError, match="RECURSIVE_REFERENCE"):
        publish_definition_and_plan(parent, parent_path=path, target=target, child=child, registry=registry)
    assert not target.exists() and parent.to_dict() == before


def test_noop_marker_cannot_complete_blank_body():
    registry = default_registry()
    child = completed_child(registry)
    child.nodes[-1].spec = "core.start"
    child.nodes[-1].params = {}
    # A start marker has no input, so even authoring validation must reject it.
    with pytest.raises(ValueError):
        compile_blueprint_v2_to_runtime_plan(child, registry)


def test_conversion_preserves_resource_locator_and_never_edits_source(tmp_path):
    from automation_studio.blueprint_v2 import BlueprintV2Resource
    registry = default_registry()
    source = tmp_path / "library" / "source.json"
    source.parent.mkdir()
    (source.parent / "assets").mkdir()
    (source.parent / "assets" / "test.png").write_bytes(b"isolated fixture")
    project = ordinary()
    project.resources.append(BlueprintV2Resource("template", "template_image", "Template",
                                                 {"path": "assets/test.png"}))
    save_blueprint_v2(project, source)
    original = source.read_bytes()
    child, _, _ = adapt_ordinary_definition(source, registry)
    parent = ordinary("Parent")
    parent_path = tmp_path / "parent.json"
    save_blueprint_v2(parent, parent_path)
    target = unique_definition_path(source.parent, "converted")
    publish_definition_and_plan(parent, parent_path=parent_path, target=target, child=child, registry=registry)
    restored = load_blueprint_v2(target)
    assert restored.resources == project.resources
    assert (target.parent / restored.resources[0].value["path"]).read_bytes() == b"isolated fixture"
    assert source.read_bytes() == original


def test_parse_failure_and_disabled_reference_leave_parent_untouched(tmp_path):
    registry = default_registry()
    bad = tmp_path / "bad.json"
    bad.write_text("not json", "utf-8")
    with pytest.raises(ValueError):
        adapt_ordinary_definition(bad, registry)
    parent, path = ordinary(), tmp_path / "parent.json"
    save_blueprint_v2(parent, path)
    target = tmp_path / "child.json"
    save_blueprint_v2(completed_child(registry), target)
    plan = plan_canonical_parent_instance_creation(parent, parent_path=path, child_path=target, registry=registry)
    apply_canonical_parent_instance_creation(parent, plan)
    parent.subblueprints[0].enabled = False
    before = parent.to_dict()
    with pytest.raises(ValueError, match="disabled"):
        plan_canonical_parent_instance_creation(parent, parent_path=path, child_path=target, registry=registry)
    assert parent.to_dict() == before


def test_missing_declared_asset_rejected_but_path_like_message_is_not_an_asset(tmp_path):
    from automation_studio.blueprint_v2 import BlueprintV2Resource
    registry = default_registry()
    path = tmp_path / "source.json"
    project = ordinary()
    project.nodes[1].params["message"] = "a/b is an ordinary log message"
    save_blueprint_v2(project, path)
    adapt_ordinary_definition(path, registry)
    project.resources.append(BlueprintV2Resource("missing", "template_image", "Missing", {"path": "missing.png"}))
    save_blueprint_v2(project, path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="资源缺失"):
        adapt_ordinary_definition(path, registry)
    assert path.read_bytes() == before


def test_instance_as_independent_entry_can_be_adapted_without_skipping_its_body(tmp_path):
    registry = default_registry()
    path, leaf = tmp_path / "parent.json", tmp_path / "leaf.json"
    save_blueprint_v2(completed_child(registry), leaf)
    parent = BlueprintV2Project(name="Instance Root", entry_node="")
    save_blueprint_v2(parent, path)
    plan = plan_canonical_parent_instance_creation(parent, parent_path=path, child_path=leaf, registry=registry)
    apply_canonical_parent_instance_creation(parent, plan)
    parent.entry_node = plan.instance.instance_id
    save_blueprint_v2(parent, path)
    converted, _, _ = adapt_ordinary_definition(path, registry)
    result = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(converted, registry, source_path=path))
    assert result.ok and result.visited == [plan.instance.instance_id + "/body"]
