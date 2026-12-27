from __future__ import annotations

import inspect

from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench


def test_l14_left_center_right_workspace_matches_source_blind_authoring_ergonomics() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    assert 'left_tabs.addTab(guide_group, "向导")' in source
    assert 'left_tools_tab_index = left_tabs.addTab(left_tools_scroll, "画布工具")' in source
    assert 'left_advanced_tab_index = left_tabs.addTab(left_advanced_scroll, "高级")' in source

    assert "left_tools_layout.addLayout(interaction_row)" in source
    assert "left_tools_layout.addLayout(authoring_row)" in source
    assert "left_tools_layout.addWidget(canvas_authoring_note)" in source

    # Center is canvas-first: interaction/authoring/advanced widgets are no
    # longer vertically stacked under the 16:9 game view.
    assert "view_stack.addWidget(live_scroll)" in source
    assert "view_stack.addWidget(replay_view)" in source
    center_mount = source[source.index("game_layout.addWidget(view_stack, 1)"):source.index("# -------------------------------------------------------------- decision")]
    assert "game_layout.addLayout(interaction_row)" not in center_mount
    assert "game_layout.addLayout(authoring_row)" not in center_mount
    assert "game_layout.addWidget(advanced_live_group)" not in center_mount

    assert "center_shell.setMinimumWidth(620)" in source
    assert "left_shell.setMinimumWidth(275)" in source
    assert "right_shell.setMinimumWidth(290)" in source
    assert "workspace_splitter.setSizes([320, 980, 340])" in source


def test_l14_right_input_surface_does_not_force_character_by_character_wrapping() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    assert 'input_method_layout = QVBoxLayout(input_method_group)' in source
    assert "input_method_choice_row = QHBoxLayout()" in source
    assert "output_backend_select.setMinimumWidth(0)" in source
    assert "input_method_group.setMaximumHeight(" not in source
    assert "input_method_layout.addWidget(preflight_button)" in source
    assert "input_method_layout.addWidget(start_button)" in source

    assert "guide_summary.setMaximumHeight(110)" in source
    assert "guide_stages.setMinimumHeight(84)" in source
    assert "guide_stages.setMaximumHeight(16777215)" in source


def test_l14_wrong_project_windowtarget_blocks_authoring_but_allows_authorized_readonly_live() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    assert 'state["context_target_state"] = context_target_state' in source
    assert "GAMEPLAY_PROJECT_WINDOW_TARGET_MISMATCH" in source
    assert 'latest["window_target_profile_id"] != target.get("active_profile_id")' in source
    assert 'and state["project_resource_admitted"]' in source
    assert 'frame = live_client.poll_latest(window_target=target)' in source
    assert 'if _text(target.get("status")) != "BOUND_RESOLVED":' in source

    refresh_start = source.index("def refresh_product_facts()")
    refresh_end = source.index("def refresh_safe()", refresh_start)
    refresh_source = source[refresh_start:refresh_end]
    assert 'if _text(state.get("live_canvas_view_state")) in {"LIVE", "FROZEN"}:' in refresh_source
    assert "stop_live_canvas()" in refresh_source
