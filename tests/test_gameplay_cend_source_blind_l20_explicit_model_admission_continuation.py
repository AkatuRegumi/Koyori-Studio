from __future__ import annotations

import inspect

from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench


def test_l20_gameplay_surface_exposes_explicit_human_admission_without_auto_resume() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    assert 'QPushButton("确认模型用于当前观察"' in source
    assert "inspect_runtime_model_admission_context" in source
    assert "submit_runtime_model_admission(" in source
    assert "QMessageBox.question(" in source
    assert '"automatic_admission": False' in source
    assert "请先点击「确认模型用于当前观察」，再点击「恢复实时画面」" in source

    start = source.index("def admit_current_observation_models")
    end = source.index("def refresh_product_facts", start)
    helper = source[start:end]
    assert "submit_runtime_model_admission(" in helper
    assert 'action="admit"' in helper
    assert "start_live_canvas(" not in helper
    assert "controller.observe_once()" not in helper
    assert "controller.configure_observation(" not in helper
    assert "QMessageBox.Yes | QMessageBox.No" in helper


def test_l20_runtime_admission_button_only_appears_for_ready_unadmitted_binding() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)
    start = source.index("def _refresh_runtime_model_admission_controls")
    end = source.index("def admit_current_observation_models", start)
    helper = source[start:end]

    assert '_text(row.get("binding_status")).lower() == "ready"' in helper
    assert '_text(row.get("admission_state")) != ADMISSION_ADMITTED' in helper
    assert "live_model_admission_button.setVisible(visible)" in helper
    assert "live_model_admission_button.setEnabled(visible)" in helper


def test_l20_stalled_live_surface_explains_admission_before_resume() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)
    start = source.index("def refresh_product_facts")
    end = source.index("def refresh_safe", start)
    helper = source[start:end]

    assert 'state.get("runtime_model_admission_pending", [])' in helper
    assert "当前观察配置需要重新确认模型加载许可" in helper
    assert "请先点击「确认模型用于当前观察」，再点击「恢复实时画面」" in helper
