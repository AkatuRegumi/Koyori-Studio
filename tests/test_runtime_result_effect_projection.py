"""Headless rendering regression; this does not execute a Run or verify an effect."""
import ast
from pathlib import Path
from types import SimpleNamespace

from automation_studio.action_effect_verification import terminal_receipt_truth


def test_completed_control_flow_with_unknown_effect_is_displayed_separately():
    path = Path("automation_studio/ui_qt/panels/runtime_debug_panel.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "show_run_result")
    from automation_studio.ui_qt.panels import runtime_debug_panel
    namespace = vars(runtime_debug_panel).copy()
    namespace["Any"] = object
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), namespace)
    rendered, logs = {}, []
    panel = SimpleNamespace(
        _critical_failure_view=None,
        self_check_text="self", run_result_text="run",
        _set_tab_text=lambda target, text, **_: rendered.update({target: text}),
        _latest_state_assert_brief=lambda _: "-", append_log=logs.append,
        show_overview=lambda *a, **kw: None,
        show_ocr_watcher_monitor_diagnostics=lambda *a, **kw: None,
        show_yolo_watcher_monitor_diagnostics=lambda *a, **kw: None,
    )
    receipt = {"run_id": "run.ui", "run_state": "completed", "ok": True,
        "semantic_verification": {"status": "UNVERIFIED", "goal_id": "goal.failed"}}
    result = SimpleNamespace(mode="runtime", ok=True, visited=[], log_lines=[], trace=[], error="", data_outputs={},
        run_id="run.ui", run_state="completed", metadata={"canonical_application_receipt": receipt})
    namespace["show_run_result"](panel, result)
    assert "流程通过  : True" in rendered["run"]
    assert "效果验证  : EFFECT_UNKNOWN" in rendered["run"]
    assert any("effect=EFFECT_UNKNOWN" in line for line in logs)
    assert result.ok is True and result.run_state == "completed"
