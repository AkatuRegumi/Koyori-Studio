from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Interface,
    BlueprintV2InterfacePort,
    BlueprintV2Node,
    BlueprintV2SubBlueprintRef,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.demo import make_minimal_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_CALL_BINDING_CONTRACT,
    SUBBLUEPRINT_CALL_RUNTIME_ENABLED,
    SUBBLUEPRINT_CALL_SPEC,
    audit_subblueprint_graph,
    resolve_subblueprint_call_target,
)
from automation_studio.ui_qt.documents import (
    SubBlueprintNavigationFrame,
    SubBlueprintNavigationHistory,
)


def _write_call_fixture(tmp_path: Path, *, bind_required: bool = True) -> tuple[Path, Path]:
    child = make_minimal_demo_project()
    child.name = "Child Flow"
    child.interface = BlueprintV2Interface(
        inputs=[BlueprintV2InterfacePort("enemy_count", "number", "data", required=True)],
        outputs=[BlueprintV2InterfacePort("completed", "bool", "data")],
    )
    child_path = tmp_path / "flows" / "child.blueprint_v2.json"
    save_blueprint_v2(child, child_path)

    root = make_minimal_demo_project()
    root.name = "Root Flow"
    root.subblueprints = [
        BlueprintV2SubBlueprintRef("child_flow", "flows/child.blueprint_v2.json", "Child Flow")
    ]
    root.nodes.append(
        BlueprintV2Node(
            id="call_child",
            spec=SUBBLUEPRINT_CALL_SPEC,
            title="Call Child",
            params={
                "reference_id": "child_flow",
                "input_bindings": {"enemy_count": "enemy_count"} if bind_required else {},
                "output_bindings": {"completed": "completed"},
                "navigation_label": "Child",
            },
        )
    )
    root.edges.append(
        BlueprintV2Edge(
            id="start_to_child",
            kind="exec",
            src_node=root.entry_node,
            src_port="success",
            dst_node="call_child",
            dst_port="exec_in",
        )
    )
    root_path = tmp_path / "root.blueprint_v2.json"
    save_blueprint_v2(root, root_path)
    return root_path, child_path


def test_call_nodespec_is_editor_only_and_has_explicit_bindings() -> None:
    spec = default_registry().get(SUBBLUEPRINT_CALL_SPEC)
    assert spec.runtime is None
    assert "not_runtime_node" in spec.capabilities
    assert {param.name for param in spec.params} == {
        "reference_id",
        "input_bindings",
        "output_bindings",
        "navigation_label",
    }
    assert spec.input_port_names() == {"exec_in", "arguments"}
    assert spec.output_port_names() == {"success", "failure", "result"}


def test_recursive_audit_validates_call_interface_and_resolves_navigation(tmp_path: Path) -> None:
    root_path, child_path = _write_call_fixture(tmp_path)
    report = audit_subblueprint_graph(root_path, default_registry())
    assert report.ok is True
    assert report.call_binding_contract == SUBBLUEPRINT_CALL_BINDING_CONTRACT
    assert report.call_runtime_enabled is SUBBLUEPRINT_CALL_RUNTIME_ENABLED is False
    assert len(report.calls) == 1
    assert report.calls[0].status == "resolved"

    root = load_blueprint_v2(root_path)
    target = resolve_subblueprint_call_target(root, root_path, "call_child")
    assert target.reference_id == "child_flow"
    assert target.child_path == child_path.resolve(strict=False)
    assert target.child_project_name == "Child Flow"
    assert target.child_entry_node == "start"


def test_call_audit_rejects_required_input_and_unknown_output(tmp_path: Path) -> None:
    root_path, _child_path = _write_call_fixture(tmp_path, bind_required=False)
    root = load_blueprint_v2(root_path)
    call = next(node for node in root.nodes if node.id == "call_child")
    call.params["output_bindings"] = {"not_an_output": "bad"}
    save_blueprint_v2(root, root_path)

    report = audit_subblueprint_graph(root_path, default_registry())
    codes = {issue.code for issue in report.errors}
    assert "SUBBLUEPRINT_CALL_REQUIRED_INPUT_UNBOUND" in codes
    assert "SUBBLUEPRINT_CALL_OUTPUT_PORT_UNKNOWN" in codes
    assert report.calls[0].status == "invalid_binding"


def test_local_validation_rejects_unknown_reference_and_non_object_binding() -> None:
    project = make_minimal_demo_project()
    project.nodes.append(
        BlueprintV2Node(
            id="call_missing",
            spec=SUBBLUEPRINT_CALL_SPEC,
            params={
                "reference_id": "missing",
                "input_bindings": [],
                "output_bindings": {},
                "navigation_label": "",
            },
        )
    )
    result = validate_blueprint_v2(project, default_registry())
    assert result.ok is False
    assert any("SUBBLUEPRINT_CALL_REFERENCE_UNKNOWN" in item for item in result.errors)
    assert any("SUBBLUEPRINT_CALL_BINDING_NOT_OBJECT" in item for item in result.errors)


def test_compiler_explicitly_refuses_call_execution(tmp_path: Path) -> None:
    root_path, _child_path = _write_call_fixture(tmp_path)
    root = load_blueprint_v2(root_path)
    with pytest.raises(ValueError, match="SUBBLUEPRINT_CALL_RUNTIME_DISABLED"):
        compile_blueprint_v2_to_runtime_plan(root, default_registry())


def test_navigation_history_is_lifo_and_prunes_closed_documents(tmp_path: Path) -> None:
    history = SubBlueprintNavigationHistory()
    first = SubBlueprintNavigationFrame(
        "parent-a", "call-a", "child-a", "ref-a", tmp_path / "a.json", tmp_path / "b.json"
    )
    second = SubBlueprintNavigationFrame(
        "child-a", "call-b", "child-b", "ref-b", tmp_path / "b.json", tmp_path / "c.json"
    )
    history.push(first)
    history.push(second)
    history.push(second)
    assert history.depth == 2
    assert history.pop_for_child("child-b") == second
    assert history.depth == 1
    history.remove_document("parent-a")
    assert history.depth == 0


def test_subblueprint_navigation_ui_contract_markers() -> None:
    root = Path(__file__).resolve().parents[1]
    main = (root / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    details = (root / "automation_studio" / "ui_qt" / "panels" / "details_panel.py").read_text(encoding="utf-8")
    canvas = (root / "automation_studio" / "ui_qt" / "canvas" / "graph_canvas_input_profile.py").read_text(encoding="utf-8")

    for marker in (
        "SubBlueprintNavigationHistory()",
        "def add_subblueprint_reference_dialog",
        "def open_subblueprint_from_node",
        "def navigate_back_from_subblueprint",
        'setShortcut("Alt+Left")',
        "resolve_subblueprint_call_target",
        "canvas.node_activated.connect",
    ):
        assert marker in main
    assert "subblueprint_open_requested = Signal(str)" in details
    assert 'QPushButton("打开绑定子蓝图")' in details
    assert "node_activated = Signal(str)" in canvas
    assert "def mouseDoubleClickEvent" in canvas
