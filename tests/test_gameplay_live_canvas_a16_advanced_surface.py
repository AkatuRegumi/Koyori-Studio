from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _source() -> str:
    return (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")


def test_a16_default_surface_keeps_product_path_visible_and_engineering_panels_advanced() -> None:
    source = _source()

    assert 'left_tabs.addTab(guide_group, "向导")' in source
    assert 'QGroupBox("结果 / 验证", dialog)' in source
    assert 'QGroupBox("③ 选输入与受控试跑", dialog)' in source
    assert "② 录制素材或冻结标定" in source

    assert 'QPushButton("高级 · 工程工具", dialog)' in source
    assert "advanced_toggle.setCheckable(True)" in source
    assert "advanced_toggle.setChecked(False)" in source
    assert "_set_advanced_surface_visible(False)" in source

    assert 'QGroupBox("高级 · 练习许可、目标与预算", dialog)' in source
    assert 'QGroupBox("高级 · コヨリ 决策与运行事实", dialog)' in source
    assert 'QGroupBox(' in source and "高级 · 画面取证与场景状态" in source

    visibility = source.split(
        "def _set_advanced_surface_visible(visible: bool) -> None:",
        1,
    )[1].split(
        "live_client = AuthoritativeVisualLiveClient(controller)",
        1,
    )[0]
    for widget in (
        "note",
        "project_context_label",
        "setup_group",
        "decision_group",
        "advanced_live_group",
        "timeline",
        "budget_label",
    ):
        assert f"{widget}.setVisible(shown)" in visibility

    # Safety controls remain outside the collapsed engineering surface.
    for forbidden in (
        "pause_button.setVisible",
        "resume_button.setVisible",
        "takeover_button.setVisible",
        "stop_button.setVisible",
        "emergency_button.setVisible",
        "guide_group.setVisible",
        "outcome_group.setVisible",
        "input_method_group.setVisible",
        "game_group.setVisible",
    ):
        assert forbidden not in visibility


def test_a16_live_canvas_is_the_full_width_normal_center_surface() -> None:
    source = _source()

    assert "center_shell_layout.addWidget(game_group, 1)" in source
    assert "left_advanced_layout.addWidget(setup_group, 1)" in source
    assert "right_status_layout.addWidget(decision_group)" in source

    # Direct authoring stays normal-user facing.
    for label in (
        "Author Meter from Frozen Region",
        "Author Template from Frozen Region",
        "Author Dynamic Target from Frozen Detection",
        "Wrong Detection → Add Hard Sample",
    ):
        assert label in source

    # Raw visual metadata / SceneState move behind the Advanced live group.
    advanced_live = source.split(
        'advanced_live_group = QGroupBox(',
        1,
    )[1].split(
        "center_shell_layout.addWidget(game_group, 1)",
        1,
    )[0]
    assert "advanced_live_layout.addWidget(canvas_interaction_output)" in advanced_live
    assert "advanced_live_layout.addWidget(visual_meta)" in advanced_live
    assert "advanced_live_layout.addWidget(scene_output, 1)" in advanced_live


def test_a16_output_transport_is_explicit_human_choice_not_hidden_default() -> None:
    source = _source()

    assert "output_backend_select = QComboBox(input_method_group)" in source
    assert "请亲自选定输入方式" in source
    assert "不会自动切换，预检不发送按键" in source

    catalog = source.split(
        "def refresh_gameplay_io_catalog() -> dict[str, Any]:",
        1,
    )[1].split(
        "def _inspect_observation_with_resident_reentry",
        1,
    )[0]
    assert "preferred_output = current_output" in catalog
    assert 'current_output or "bound_foreground_pyautogui"' not in catalog
    assert "output_backend_select.setCurrentIndex(-1)" in catalog

    status = source.split(
        "def refresh_output_backend_status() -> None:",
        1,
    )[1].split(
        "def refresh_gameplay_io_catalog()",
        1,
    )[0]
    assert 'state["selected_output_backend"] = ""' in status
    assert "尚未显式选择输入方式" in status
    assert 'f"{display} · {mode} · {human_readiness}"' in status

    # Exact backend/authority/dependency diagnostics still exist, but only in
    # the explicitly Advanced technical label rather than the normal status.
    assert "output_backend_advanced_hint.setText(" in status
    assert 'f"{backend_id} · readiness={readiness_status} · "' in status
    assert "authority=" in status
    assert "ownership=" in status
    assert "install_input_compat_pynput_keep_open.bat" in status


def test_a16_advanced_toggle_is_presentation_only() -> None:
    source = _source()
    visibility = source.split(
        "def _set_advanced_surface_visible(visible: bool) -> None:",
        1,
    )[1].split(
        "live_client = AuthoritativeVisualLiveClient(controller)",
        1,
    )[0]

    for forbidden in (
        "controller.",
        "RuntimePlanRunner(",
        "InputService(",
        "CaptureService(",
        "save_blueprint_v2(",
        "QTimer(",
    ):
        assert forbidden not in visibility

    # The existing safety/control wiring remains canonical and unchanged in authority.
    assert 'lambda: command("Pause", controller.pause_practice_session)' in source
    assert 'lambda: command("Resume", controller.resume_practice_session)' in source
    assert 'lambda: command("Human Takeover", controller.takeover_practice_session)' in source
    assert 'lambda: command("Stop", controller.cancel_practice_session)' in source
    assert 'lambda: command("Emergency Stop", controller.emergency_stop_practice_session)' in source


def test_a16_status_panel_periodic_refresh_preserves_scroll_position() -> None:
    from PySide6.QtWidgets import QApplication, QPlainTextEdit
    from automation_studio.gameplay_trial_workbench import _set_plain_text_preserving_view

    source = _source()
    assert "decision_output.setPlainText(" not in source
    assert "visual_meta.setPlainText(" not in source
    assert "target_summary.setPlainText(" not in source
    assert "current_window_diagnostics.setPlainText(" not in source

    app = QApplication.instance() or QApplication([])
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    box.resize(360, 180)
    box.show()
    try:
        lines_v1 = [f'  "field_{i:02d}": "value_with_long_horizontal_content_to_enable_hscroll_{i:02d}"' for i in range(80)]
        _set_plain_text_preserving_view(box, "{\n" + ",\n".join(lines_v1) + "\n}")
        app.processEvents()
        vbar = box.verticalScrollBar()
        hbar = box.horizontalScrollBar()
        assert vbar.maximum() > 20
        assert hbar.maximum() > 20
        vbar.setValue(18)
        hbar.setValue(24)
        app.processEvents()

        lines_v2 = list(lines_v1)
        lines_v2[0] = '  "field_00": "updated_frame_tick_2_long_horizontal_content_to_enable_hscroll"'
        _set_plain_text_preserving_view(box, "{\n" + ",\n".join(lines_v2) + "\n}")
        app.processEvents()
        assert "updated_frame_tick_2" in box.toPlainText()
        assert vbar.value() == 18
        assert hbar.value() == 24
    finally:
        box.close()
