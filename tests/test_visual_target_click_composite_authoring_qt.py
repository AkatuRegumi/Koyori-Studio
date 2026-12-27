from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from automation_studio.ui_qt.dialogs.visual_target_click_module_dialog import VisualTargetClickModuleDialog
from automation_studio.ui_qt.widgets.guided_resource_editor import ObserverProfileTable
from automation_studio.visual_target_click_module_authoring import VisualTargetClickModuleRequest


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_visual_target_click_dialog_builds_generic_request() -> None:
    _app()
    dialog = VisualTargetClickModuleDialog(window_service=None)
    dialog.module_id_edit.setText("generic_visual_click")
    dialog.title_value_edit.setText("Stable Target Surface")
    dialog.window_class_edit.setText("Chrome_WidgetWin_1")
    dialog.process_edit.setText("msedge.exe")
    request = dialog.request()
    request.validate()
    assert request.module_id == "generic_visual_click"
    assert request.title_match_mode == "contains"
    assert request.multi_instance is True


def test_observer_profile_table_round_trips_rgb_and_preserves_other_observers() -> None:
    _app()
    widget = ObserverProfileTable()
    other = {
        "observer_id": "template_target",
        "observer_type": "rgb_patch_template",
        "enabled": True,
        "params": {"template_rgb": [[[1, 2, 3]]]},
        "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "template"},
    }
    presence = {
        "observer_id": "ready_flag",
        "observer_type": "rgb_color_region",
        "enabled": True,
        "params": {"target_rgb": [30, 220, 90], "tolerance": 4, "min_pixels": 500},
        "output": {"kind": "presence_flag", "scene_path": "facts.ready", "present_value": True},
    }
    rgb = {
        "observer_id": "rgb_target",
        "observer_type": "rgb_color_region",
        "enabled": True,
        "future_top_level": {"keep": True},
        "params": {
            "target_rgb": [10, 20, 30],
            "tolerance": 4,
            "min_pixels": 50,
            "multi_instance": True,
            "component_min_pixels": 45,
            "component_max_instances": 32,
            "future_param": "keep-me",
        },
        "output": {
            "kind": "entity_position",
            "entity_role": "target",
            "entity_id": "rgb",
            "future_output": 7,
        },
    }
    widget.load_value([presence, rgb, other])
    result = widget.collect_value()
    assert result[0] == presence
    assert result[1]["observer_id"] == "rgb_target"
    assert result[1]["params"]["target_rgb"] == [10, 20, 30]
    assert result[1]["params"]["multi_instance"] is True
    assert result[1]["params"]["future_param"] == "keep-me"
    assert result[1]["output"]["future_output"] == 7
    assert result[1]["future_top_level"] == {"keep": True}
    assert result[2] == other


def test_mainwindow_creates_expandable_visual_module_from_saved_blank_parent(
    tmp_path, monkeypatch
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog

    import automation_studio.ui_qt.main_window as main_window_module
    from automation_studio.blueprint_v2 import (
        BlueprintV2Node,
        BlueprintV2Project,
        load_blueprint_v2,
        save_blueprint_v2,
        validate_blueprint_v2,
    )
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    parent = BlueprintV2Project(
        name="Blank Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
    )
    materialize_project_editing_identity(parent, uid_factory=lambda: "f" * 32)
    parent_path = tmp_path / "blank_parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    request = VisualTargetClickModuleRequest(
        module_id="ui_visual_click",
        display_name="UI Visual Click",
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

    class FakeDialog:
        def __init__(self, *, window_service=None, parent=None):
            self.window_service = window_service

        def exec(self):
            return QDialog.Accepted

        def request(self):
            return request

    monkeypatch.setattr(main_window_module, "VisualTargetClickModuleDialog", FakeDialog)

    def fail_message(parent, title, text, *args, **kwargs):
        pytest.fail(f"unexpected message box: {title}: {text}")

    monkeypatch.setattr(main_window_module.QMessageBox, "warning", fail_message)
    monkeypatch.setattr(main_window_module.QMessageBox, "critical", fail_message)

    app = _app()
    window = ModularShellWindow()
    try:
        doc = window.load_project(parent_path, replace_active=True, quiet=True)
        assert doc is not None
        before_undo = len(doc.undo_stack)
        window.create_visual_target_click_module_dialog()
        app.processEvents()

        assert [item.instance_id for item in doc.project.subblueprint_instances] == [
            "ui_visual_click_instance"
        ]
        assert [item.id for item in doc.project.subblueprints] == ["ui_visual_click"]
        assert doc.dirty is True
        assert len(doc.undo_stack) == before_undo + 1
        assert window.selected_instance_id == "ui_visual_click_instance"
        assert "ui_visual_click_instance" in window.canvas._instance_items

        child_path = tmp_path / "modules" / "ui_visual_click.blueprint_v2.json"
        assert child_path.exists()
        child = load_blueprint_v2(child_path)
        report = validate_blueprint_v2(
            child,
            window.registry,
            source_path=child_path,
            require_entry_node=False,
        )
        assert report.ok, report.errors
        assert child.meta["no_purpose_specific_runtime"] is True
    finally:
        clean_close_window(window, app)


def test_observer_profile_table_guides_advanced_component_parameters_per_row() -> None:
    _app()
    widget = ObserverProfileTable()
    first = {
        "observer_id": "first_target",
        "observer_type": "rgb_color_region",
        "enabled": True,
        "params": {
            "target_rgb": [10, 20, 30],
            "tolerance": 4,
            "min_pixels": 50,
            "multi_instance": True,
            "component_connectivity": 4,
            "component_min_pixels": 45,
            "component_max_instances": 8,
            "component_density_threshold": 0.55,
            "component_max_queries": 96,
            "component_max_depth": 9,
            "component_merge_gap_px": 2,
            "future_param": "keep-first",
        },
        "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "first"},
    }
    second = {
        "observer_id": "second_target",
        "observer_type": "rgb_color_region",
        "enabled": True,
        "params": {
            "target_rgb": [40, 50, 60],
            "tolerance": 5,
            "min_pixels": 60,
            "multi_instance": True,
            "component_connectivity": 8,
            "component_min_pixels": 55,
            "component_max_instances": 12,
            "component_density_threshold": 0.75,
            "component_max_queries": 144,
            "component_max_depth": 11,
            "component_merge_gap_px": 1,
            "future_param": "keep-second",
        },
        "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "second"},
    }

    widget.load_value([first, second])
    assert widget.component_connectivity_combo.currentData() == 4
    assert widget.component_density_threshold_spin.value() == pytest.approx(0.55)
    assert widget.component_max_queries_spin.value() == 96
    assert widget.component_max_depth_spin.value() == 9
    assert widget.component_merge_gap_spin.value() == 2

    widget.component_max_queries_spin.setValue(192)
    widget.component_density_threshold_spin.setValue(0.6)
    widget.table.setCurrentCell(1, 1)
    assert widget.component_connectivity_combo.currentData() == 8
    assert widget.component_density_threshold_spin.value() == pytest.approx(0.75)
    assert widget.component_max_queries_spin.value() == 144
    assert widget.component_max_depth_spin.value() == 11
    assert widget.component_merge_gap_spin.value() == 1

    widget.component_max_depth_spin.setValue(12)
    widget.table.setCurrentCell(0, 1)
    assert widget.component_max_queries_spin.value() == 192
    assert widget.component_density_threshold_spin.value() == pytest.approx(0.6)

    result = widget.collect_value()
    assert result[0]["params"]["component_connectivity"] == 4
    assert result[0]["params"]["component_density_threshold"] == pytest.approx(0.6)
    assert result[0]["params"]["component_max_queries"] == 192
    assert result[0]["params"]["component_max_depth"] == 9
    assert result[0]["params"]["component_merge_gap_px"] == 2
    assert result[0]["params"]["future_param"] == "keep-first"
    assert result[1]["params"]["component_connectivity"] == 8
    assert result[1]["params"]["component_density_threshold"] == pytest.approx(0.75)
    assert result[1]["params"]["component_max_queries"] == 144
    assert result[1]["params"]["component_max_depth"] == 12
    assert result[1]["params"]["component_merge_gap_px"] == 1
    assert result[1]["params"]["future_param"] == "keep-second"

    reopened = ObserverProfileTable()
    reopened.load_value(result)
    assert reopened.component_max_queries_spin.value() == 192
    reopened.table.setCurrentCell(1, 1)
    assert reopened.component_max_queries_spin.value() == 144
    assert reopened.component_max_depth_spin.value() == 12
