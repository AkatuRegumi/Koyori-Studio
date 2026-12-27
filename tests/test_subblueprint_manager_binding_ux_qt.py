from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from automation_studio.blueprint_v2 import (
    BlueprintV2Interface,
    BlueprintV2InterfacePort,
    BlueprintV2SubBlueprintRef,
)
from automation_studio.blueprint_v2.demo import make_minimal_demo_project
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_BINDING_UX_CONTRACT,
    SUBBLUEPRINT_MANAGER_CONTRACT,
)
from automation_studio.ui_qt.dialogs.subblueprint_manager_dialogs import (
    SubBlueprintBindingDialog,
    SubBlueprintInterfaceManagerDialog,
    SubBlueprintReferenceManagerDialog,
)


def test_interface_manager_roundtrip() -> None:
    app = QApplication.instance() or QApplication([])
    interface = BlueprintV2Interface(
        description="child api",
        inputs=[BlueprintV2InterfacePort("count", "number", "data", True)],
        outputs=[BlueprintV2InterfacePort("done", "bool", "data")],
    )
    dialog = SubBlueprintInterfaceManagerDialog(interface)
    assert dialog.property("contract") == SUBBLUEPRINT_MANAGER_CONTRACT
    restored = dialog.result_interface()
    assert restored.description == "child api"
    assert restored.inputs[0].name == "count"
    assert restored.inputs[0].required is True
    assert restored.outputs[0].name == "done"
    dialog.deleteLater()
    app.processEvents()


def test_reference_manager_tracks_rename(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    parent_path = tmp_path / "parent.blueprint_v2.json"
    dialog = SubBlueprintReferenceManagerDialog(
        [BlueprintV2SubBlueprintRef("child_old", "child.blueprint_v2.json", "Child")],
        parent_project_path=parent_path,
        call_usage={"child_old": 2},
    )
    assert dialog.property("contract") == SUBBLUEPRINT_MANAGER_CONTRACT
    dialog.table.item(0, 1).setText("child_new")
    assert dialog.reference_renames() == {"child_old": "child_new"}
    assert dialog.result_references()[0].id == "child_new"
    dialog.deleteLater()
    app.processEvents()


def test_visual_binding_editor_fills_same_name_and_enforces_required() -> None:
    app = QApplication.instance() or QApplication([])
    child = make_minimal_demo_project()
    child.name = "Child"
    child.interface = BlueprintV2Interface(
        inputs=[BlueprintV2InterfacePort("count", "number", "data", True)],
        outputs=[BlueprintV2InterfacePort("done", "bool", "data")],
    )
    dialog = SubBlueprintBindingDialog(child, input_bindings={}, output_bindings={})
    assert dialog.property("contract") == SUBBLUEPRINT_BINDING_UX_CONTRACT
    with pytest.raises(ValueError, match="必需输入尚未绑定"):
        dialog.result_bindings()
    dialog.fill_same_name()
    input_bindings, output_bindings = dialog.result_bindings()
    assert input_bindings == {"count": "count"}
    assert output_bindings == {"done": "done"}
    dialog.deleteLater()
    app.processEvents()


def test_reference_manager_accepts_plain_json_path(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    parent_path = tmp_path / "parent.json"
    dialog = SubBlueprintReferenceManagerDialog(
        [BlueprintV2SubBlueprintRef("child", "child.json", "Child")],
        parent_project_path=parent_path,
        call_usage={},
    )
    refs = dialog.result_references()
    assert refs[0].path == "child.json"
    assert dialog._suggest_id(Path("1template.json")) == "child_1template"
    dialog.deleteLater()
    app.processEvents()
