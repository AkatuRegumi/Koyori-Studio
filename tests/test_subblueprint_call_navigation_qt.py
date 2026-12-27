from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QComboBox, QPlainTextEdit

from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2SubBlueprintRef
from automation_studio.nodes import default_registry
from automation_studio.subblueprint_contract import SUBBLUEPRINT_CALL_SPEC
from automation_studio.ui_qt.panels.details_panel import DetailsPanel


def test_subblueprint_call_details_binding_and_open_signal() -> None:
    app = QApplication.instance() or QApplication([])
    panel = DetailsPanel()
    node = BlueprintV2Node(
        id="call_child",
        spec=SUBBLUEPRINT_CALL_SPEC,
        title="调用子蓝图",
        params={
            "reference_id": "child_flow",
            "input_bindings": {"enemy_count": "enemy_count"},
            "output_bindings": {"completed": "completed"},
            "navigation_label": "Child",
        },
    )
    reference = BlueprintV2SubBlueprintRef(
        id="child_flow",
        path="flows/child.blueprint_v2.json",
        alias="Child Flow",
    )
    spec = default_registry().get(SUBBLUEPRINT_CALL_SPEC)

    panel.show_node(node, spec, [], [node], [], [reference])
    app.processEvents()

    reference_widget = panel._param_widgets["reference_id"][1]
    assert isinstance(reference_widget, QComboBox)
    assert reference_widget.currentData() == "child_flow"

    input_widget = panel._param_widgets["input_bindings"][1]
    output_widget = panel._param_widgets["output_bindings"][1]
    assert isinstance(input_widget, QPlainTextEdit)
    assert isinstance(output_widget, QPlainTextEdit)
    assert json.loads(input_widget.toPlainText()) == {"enemy_count": "enemy_count"}
    assert json.loads(output_widget.toPlainText()) == {"completed": "completed"}

    opened: list[str] = []
    panel.subblueprint_open_requested.connect(opened.append)
    panel._request_open_subblueprint()
    assert opened == ["call_child"]

    panel.deleteLater()
    app.processEvents()
