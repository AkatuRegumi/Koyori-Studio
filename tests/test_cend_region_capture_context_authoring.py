from __future__ import annotations

import ast
from pathlib import Path


DETAILS = Path("automation_studio/ui_qt/panels/details_panel.py")
MAIN_WINDOW = Path("automation_studio/ui_qt/main_window.py")


def _class_method_source(path: Path, class_name: str, method_name: str) -> str:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == method_name:
                    return ast.get_source_segment(source, child) or ""
    raise AssertionError(f"{class_name}.{method_name} not found in {path}")


def test_region_authoring_makes_global_screen_pick_explicit() -> None:
    method = _class_method_source(
        DETAILS,
        "DetailsPanel",
        "_add_region_editor_widget",
    )
    assert 'QPushButton("全屏幕框选")' in method
    assert "window / capture 坐标请使用下方“从截图框选区域”" in method
    assert "_preview_screen_region" not in method


def test_region_authoring_exposes_capture_context_pick_and_preview() -> None:
    method = _class_method_source(
        DETAILS,
        "DetailsPanel",
        "_add_region_fields",
    )
    assert 'QPushButton("从截图框选区域")' in method
    assert 'QPushButton("预览当前区域")' in method
    assert 'form.addRow("框选 / 预览上下文", preview_row)' in method
    assert "Region 本身仍只保存 geometry + coordinate_space" in method

    request = _class_method_source(
        DETAILS,
        "DetailsPanel",
        "_request_region_frozen_region_pick",
    )
    assert "region_frozen_region_pick_requested.emit" in request
    assert '"preview_source"' in request


def test_frozen_region_pick_preserves_selected_coordinate_space() -> None:
    method = _class_method_source(
        DETAILS,
        "DetailsPanel",
        "apply_region_frozen_region_result",
    )
    assert "target_space = str(" in method
    assert 'if target_space == "window":' in method
    assert 'elif target_space == "screen":' in method
    assert 'elif target_space == "capture":' in method
    assert "坐标空间保持不变" in method
    assert "_set_combo_current_data" not in method
    assert "DNF" not in method


def test_region_auto_context_respects_coordinate_space() -> None:
    method = _class_method_source(
        MAIN_WINDOW,
        "ModularShellWindow",
        "_resolve_region_authoring_source_type",
    )
    assert 'if space == "window":' in method
    assert 'return "bound_auto"' in method
    assert 'if space == "screen":' in method
    assert 'return "screen_qt"' in method
    assert "_resolved_product_window_for_preview()" in method
    assert "DNF" not in method


def test_preview_window_projection_reads_resident_authority_not_local_cache() -> None:
    method = _class_method_source(
        MAIN_WINDOW,
        "ModularShellWindow",
        "_resolved_product_window_for_preview",
    )
    assert "window_target_product_client.window_target_status()" in method
    assert '"BOUND_RESOLVED"' in method
    assert '"runtime_lease"' in method
    assert '"runtime_hwnd"' in method
    assert "window_service.window_info(hwnd)" in method
    assert "bind_window_target_selected" not in method
    assert "reresolve_window_target" not in method
    assert "ProductWindowTargetAuthority(" not in method
    assert "DNF" not in method





def test_ocr_and_yolo_preview_resolve_window_from_product_authority() -> None:
    source = MAIN_WINDOW.read_text(encoding="utf-8")
    assert "window_info_provider=lambda: self._resolved_product_window_for_preview()" in source

def test_region_frozen_pick_uses_capture_service_and_owner_panel() -> None:
    method = _class_method_source(
        MAIN_WINDOW,
        "ModularShellWindow",
        "pick_region_resource_from_capture",
    )
    assert '"region": None' in method
    assert "capture_from_source_resource" in method
    assert "target_panel = panel or self.details" in method
    assert "target_panel.apply_region_frozen_region_result(result)" in method
    assert 'coordinate_space == "window"' in method
    assert 'source_type.startswith("bound")' in method
    assert "DNF" not in method


def test_persistent_details_picker_returns_to_the_panel_that_requested_it() -> None:
    wire = _class_method_source(
        MAIN_WINDOW,
        "ModularShellWindow",
        "_wire_details_panel",
    )
    assert "def _connect_with_panel" in wire
    assert "panel.capture_source_frozen_region_pick_requested" in wire
    assert "panel.region_frozen_region_pick_requested" in wire
    assert "owner_panel=panel" in wire


def test_region_preview_uses_same_capture_context_resolution() -> None:
    method = _class_method_source(
        MAIN_WINDOW,
        "ModularShellWindow",
        "preview_region_resource",
    )
    assert "_resolve_region_authoring_source_type" in method
    assert 'coordinate_space == "window"' in method
    assert "window Region 预览需要绑定窗口截图上下文" in method
    assert "capture_from_source_resource" in method
