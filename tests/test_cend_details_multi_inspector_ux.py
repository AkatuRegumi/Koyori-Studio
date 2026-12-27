from __future__ import annotations

import ast
from pathlib import Path


MAIN_WINDOW = Path("automation_studio/ui_qt/main_window.py")
RESOURCE_PANEL = Path("automation_studio/ui_qt/panels/resource_panel.py")
CANVAS = Path("automation_studio/ui_qt/canvas/graph_canvas_input_profile.py")
DETAILS_PANEL = Path("automation_studio/ui_qt/panels/details_panel.py")


def _method_source(path: Path, name: str) -> str:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(source, node) or ""
    raise AssertionError(f"{name} not found in {path}")


def _class_method_source(path: Path, class_name: str, method_name: str) -> str:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == method_name:
                    return ast.get_source_segment(source, child) or ""
            raise AssertionError(f"{class_name}.{method_name} not found in {path}")
    raise AssertionError(f"{class_name} not found in {path}")


def test_target_mode_combo_projects_declared_paramspec_choices() -> None:
    method = _class_method_source(
        DETAILS_PANEL,
        "DetailsPanel",
        "_build_target_mode_combo",
    )
    builder = _class_method_source(
        DETAILS_PANEL,
        "DetailsPanel",
        "_build_param_widget",
    )

    assert "choices: list[str] | None" in method
    assert '"current_pointer"' in method
    assert "for choice in (choices or [])" in method
    assert "self._build_target_mode_combo(value, spec.choices)" in builder


def test_single_click_keeps_one_follow_selection_details_surface() -> None:
    method = _method_source(MAIN_WINDOW, "_on_canvas_node_selected")
    assert "self.details.show_node(" in method
    assert "_open_persistent_details_inspector" not in method
    assert '_show_workbench_panel("details")' not in method


def test_canvas_double_click_opens_persistent_node_inspector_and_focuses_edit() -> None:
    method = _method_source(MAIN_WINDOW, "_open_canvas_node_details")
    assert 'self._open_persistent_details_inspector("node", node.id)' in method
    assert "self._on_canvas_node_selected(node)" in method

    inspector = _method_source(MAIN_WINDOW, "_open_persistent_details_inspector")
    assert "_PersistentDetailsInspectorDialog(self)" in inspector
    assert "DetailsPanel(dialog.content_host)" in inspector
    assert "dialog.set_inspector_content(panel)" in inspector
    assert "dialog.raise_()" in inspector
    assert "dialog.activateWindow()" in inspector

    populate = _method_source(MAIN_WINDOW, "_populate_details_inspector")
    assert "panel.activate_edit_tab(focus_primary=True)" in populate


def test_persistent_inspectors_are_identity_scoped_not_one_global_panel() -> None:
    source = MAIN_WINDOW.read_text(encoding="utf-8")
    assert (
        "self._details_inspector_windows: "
        "dict[tuple[str, str, str], tuple[QDialog, DetailsPanel]] = {}"
    ) in source
    inspector = _method_source(MAIN_WINDOW, "_open_persistent_details_inspector")
    assert 'key = (document_id, str(kind or ""), object_id)' in inspector
    assert "self._details_inspector_windows.get(key)" in inspector
    assert "self._details_inspector_windows[key] = (dialog, panel)" in inspector


def test_resource_double_click_keeps_primary_sync_and_opens_independent_inspector() -> None:
    source = RESOURCE_PANEL.read_text(encoding="utf-8")
    assert "resource_activated = Signal(str)" in source
    activated = _method_source(RESOURCE_PANEL, "_on_item_activated")
    assert "self.resource_selected.emit(resource_id)" in activated
    assert "self.resource_activated.emit(resource_id)" in activated

    main_source = MAIN_WINDOW.read_text(encoding="utf-8")
    assert (
        "self.resource_panel.resource_activated.connect("
        "self._open_resource_details_inspector)"
    ) in main_source


def test_edge_double_click_has_independent_inspector_route() -> None:
    source = CANVAS.read_text(encoding="utf-8")
    assert "edge_detail_activated = Signal(str)" in source
    double_click = _class_method_source(
        CANVAS, "BlueprintCanvasView", "mouseDoubleClickEvent"
    )
    assert "self.edge_detail_activated.emit(raw_item.edge.id)" in double_click

    configure = _method_source(MAIN_WINDOW, "_configure_document_canvas")
    assert "canvas.edge_detail_activated.connect(route(self._open_canvas_edge_details))" in configure


def test_subblueprint_double_click_keeps_type_specific_navigation() -> None:
    double_click = _class_method_source(
        CANVAS, "BlueprintCanvasView", "mouseDoubleClickEvent"
    )
    assert 'if graph_item.node.spec == "subblueprint.call":' in double_click
    assert "self.node_activated.emit(graph_item.node.id)" in double_click
    assert "self.node_detail_activated.emit(graph_item.node.id)" in double_click


def test_left_details_panel_remains_one_visibility_surface() -> None:
    source = MAIN_WINDOW.read_text(encoding="utf-8")
    assert '"details", "详情", self.details' in source


def test_persistent_inspector_uses_koyori_tool_chrome_not_native_window_titlebar() -> None:
    source = MAIN_WINDOW.read_text(encoding="utf-8")
    assert "class _PersistentDetailsInspectorDialog(QDialog):" in source
    assert "Qt.Tool | Qt.FramelessWindowHint" in source
    assert 'setObjectName("PersistentDetailsInspector")' in source
    assert "QSizeGrip(self)" in source
    assert "class _DetailsInspectorTitleBar(QWidget):" in source
    assert 'QPushButton("×")' in source
    assert "self._owner.move(event.globalPosition().toPoint() - self._drag_origin)" in source
    assert "dialog.resize(660, 760)" not in source


def test_multiple_inspectors_spawn_cascaded_instead_of_center_stacking() -> None:
    method = _method_source(MAIN_WINDOW, "_open_persistent_details_inspector")
    assert "self._details_inspector_spawn_index % 8" in method
    assert "dialog.move(target_x, target_y)" in method
    assert "QApplication.screenAt" in method
