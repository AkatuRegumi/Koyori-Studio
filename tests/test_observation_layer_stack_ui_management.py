from __future__ import annotations

import inspect
import ast
from pathlib import Path

from automation_studio import gameplay_trial_workbench as workbench
from automation_studio import koyori_desktop_shell_controller as shell_controller
from automation_studio.ui_qt import authoritative_live_canvas as live_canvas
from tests.support.source_contracts import call_names, function_calling
from tests.test_gameplay_project_authoring_owner import gameplay_window


def test_layer_management_is_exposed_through_product_controller_not_qt_json_editing() -> None:
    controller_source = inspect.getsource(
        shell_controller.KoyoriDesktopShellController
    )
    assert "def inspect_gameplay_observation_layer_stack" in controller_source
    assert "def set_gameplay_observation_layer_enabled" in controller_source
    assert "def delete_gameplay_observation_layer" in controller_source
    assert "set_project_observation_layer_enabled(" in controller_source
    assert "delete_project_observation_layer(" in controller_source

    source = inspect.getsource(workbench.open_gameplay_trial_workbench)
    assert "controller.set_gameplay_observation_layer_enabled(" in source
    assert "controller.delete_gameplay_observation_layer(" in source
    assert "_atomic_write_bytes(" not in source
    assert "json.dump(" not in source
    assert "write_text(" not in source


def test_gameplay_exposes_normal_layer_stack_tab_with_base_and_management_controls() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)

    assert 'left_layers_scroll.setWidget(left_layers_container)' in source
    assert 'left_layers_tab_index = left_tabs.addTab(left_layers_scroll, "图层")' in source
    assert 'QTableWidget(0, 4, left_layers_container)' in source
    assert '["启用", "类型", "图层", "版本"]' in source
    assert 'layer_toggle_button = QPushButton("启用 / 禁用"' in source
    assert 'layer_reauthor_button = QPushButton("在画布更新"' in source
    assert 'layer_delete_button = QPushButton("删除…"' in source
    assert "manual_reordering_supported" not in source  # UI does not invent ordering mutation
    assert "图层按标识自动排序" in source
    assert "不能手动调整" in source


def test_layer_selection_focuses_canvas_overlay_and_reauthor_reuses_exact_key() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)

    assert "live_canvas.set_authoring_layer_focus(key if enabled else \"\")" in source
    assert 'state["guided_required_measurement_key"] = key.removeprefix("meter.")' in source
    assert 'state["guided_required_template_key"] = key.removeprefix("template.")' in source
    assert "提交会沿用当前图层标识并更新版本" in source

    canvas_source = inspect.getsource(live_canvas.AuthoritativeLiveCanvasWidget)
    assert "def set_authoring_layer_focus" in canvas_source
    assert "self._authoring_layer_focus_key" in canvas_source
    assert "4 if focused else 2" in canvas_source
    assert "Qt.PenStyle.SolidLine if focused else Qt.PenStyle.DashLine" in canvas_source


def test_layer_mutation_reconfigures_existing_observation_and_retires_stale_truth(gameplay_window, monkeypatch) -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)
    mutation = function_calling(source, "controller.set_gameplay_observation_layer_enabled")
    delegates = [node for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.FunctionDef) and node.name in call_names(mutation)
                 and "controller.configure_observation" in call_names(node)]
    assert len(delegates) == 1
    section = ast.unparse(delegates[0])
    assert "controller.configure_observation(**kwargs)" in section
    assert "state['observation'] = {}" in section
    assert "state['last_preflight'] = {}" in section
    assert "_refresh_project_layer_overlays(base_observation_path)" in section
    assert "_refresh_layer_stack_ui(base_observation_path)" in section
    assert "refresh_product_facts()" in section

    env = gameplay_window
    current = {"active_task": True, "configured_mode": "LOW_FREQUENCY", "low_frequency_interval_ms": 321}
    calls = []
    monkeypatch.setattr(env.controller, "environment_snapshot", lambda: dict(current))
    monkeypatch.setattr(env.controller, "configure_observation", lambda **kwargs: calls.append(kwargs) or {})
    before = env.files()
    env.toggle.click()
    assert env.files() == before and env.mutations == [] and calls == []
    current["active_task"] = False
    env.errors.clear()
    env.toggle.click()
    assert len(env.mutations) == 1 and len(calls) == 1 and env.errors == []
    assert Path(calls[0]["source_blueprint_path"]).resolve() == env.projects["a"].base.resolve()
    assert {key: value for key, value in calls[0].items() if key != "source_blueprint_path"} == {
        "mode": "LOW_FREQUENCY",
        "low_frequency_interval_ms": 321, "observation_layer_paths": [],
    }
    assert env.table.item(0, 0).text() == "否"


def test_template_layer_reauthor_prefills_exact_existing_key() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)

    author_start = source.index("def author_template_from_frozen_region")
    author_end = source.index(
        "def author_dynamic_target_from_frozen_detection",
        author_start,
    )
    section = source[author_start:author_end]
    assert 'state.get("guided_required_template_key")' in section
    assert 'guided_template_key or "canvas_patch_template"' in section
    assert "template_key_edit.setReadOnly(bool(guided_template_key))" in section
    assert "模板名称已从当前图层带入，提交后会更新该图层版本" in section


def test_observation_reconfigure_uses_dedicated_observation_control_budget() -> None:
    source = inspect.getsource(
        shell_controller.KoyoriDesktopShellController.configure_observation
    )
    assert "CONTROL_CONFIGURE_OBSERVATION" in source
    assert "timeout_s=self.observation_control_timeout_s" in source
