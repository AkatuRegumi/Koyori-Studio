import json

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPushButton

from automation_studio.blueprint_v2 import load_blueprint_v2, make_blank_project, save_blueprint_v2
from automation_studio.task_outline_authoring import FILL_SCHEMA
from tests.test_blueprint_debug_navigation import app, isolated, shell


REGRESSION_META = {
    "tiers": ("focused",), "area": "task_outline_workspace_ui", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
    "materializes_shared_artifact": False,
}


def _button(parent, text):
    return next(button for button in parent.findChildren(QPushButton) if button.text() == text)


def _click_in_modal(button, action):
    failures = []

    def act():
        dialog = QApplication.activeModalWidget()
        try:
            action(dialog)
        except Exception as exc:
            failures.append(exc)
            dialog.reject()

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(act)
    timer.start(0)
    button.click()
    if failures:
        raise failures[0]


def test_open_task_space_create_export_fill_and_locate(shell, tmp_path):
    path = tmp_path / "outline.blueprint_v2.json"
    save_blueprint_v2(make_blank_project(), path)
    shell.load_project(path)
    shell.enter_task_spatial_workspace()
    ws = shell.task_spatial_workspace
    ws.set_reduced_motion(True)

    def add_step(dialog):
        dialog.title_edit.setText("等待匹配")
        dialog.goal_edit.setPlainText("进入匹配后等候一秒")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()

    _click_in_modal(ws.add_outline_btn, add_step)
    assert ws.snapshot.mode == "outline"
    step = ws.snapshot.outline_stages[0]
    assert step.title == "等待匹配" and not step.filled
    before = shell.project.to_dict()

    def export_text(dialog):
        _button(dialog, "复制提示词").click()
        dialog.reject()

    _click_in_modal(ws.export_outline_btn, export_text)
    prompt = QApplication.clipboard().text()
    assert "## 1. 全局大纲" in prompt and FILL_SCHEMA in prompt

    fill = {"schema": FILL_SCHEMA, "stages": {"stage_01": {
        "nodes": [{"id": "wait", "spec": "core.wait", "params": {"seconds": 1}}],
        "entry_node": "wait", "edges": [], "exit_bindings": {
            "ok": [{"from": "wait", "from_port": "success"}],
            "failure": [{"from": "wait", "from_port": "failure"}],
        },
    }}}
    seen = {}

    def paste(dialog):
        submit = _button(dialog, "校验并组装")
        dialog.editor.setPlainText("{\ninvalid")
        submit.click()
        dialog.copy_error.click()
        seen["untouched"] = shell.project.to_dict() == before
        seen["error"] = QApplication.clipboard().text()
        dialog.editor.setPlainText("```json\n" + json.dumps(fill) + "\n```")
        submit.click()

    _click_in_modal(ws.import_outline_btn, paste)
    assert seen["untouched"] and "第 2 行" in seen["error"]
    assert ws.snapshot.outline_stages[0].filled
    assert "stage_01__wait" in next(g for g in shell.project.groups if g.id == step.group_id).node_ids
    shell.undo()
    assert not ws.snapshot.outline_stages[0].filled
    shell.redo()
    assert ws.snapshot.outline_stages[0].filled
    shell.save_project()
    assert load_blueprint_v2(path).meta["task_outline"]["stages"][0]["filled"]

    _button(ws, "在节点画布定位分组 ↗").click()
    assert not shell.final_workbench_shell.is_spatial_task_workspace_visible()
    assert shell.canvas.selected_group_ids() == [step.group_id]
