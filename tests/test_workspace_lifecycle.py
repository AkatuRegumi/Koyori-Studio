from __future__ import annotations

from automation_studio.ui_qt.workspace_lifecycle import (
    WORKSPACE_LIFECYCLE_CONTRACT,
    WorkspaceMode,
    resolve_workspace_visibility,
)


def test_workspace_lifecycle_contract_and_edit_mode() -> None:
    assert WORKSPACE_LIFECYCLE_CONTRACT == "workspace_window_lifecycle_foundation_v0_1"
    state = resolve_workspace_visibility(WorkspaceMode.EDIT, runtime_active=False, keep_debug_visible=False)
    assert state.main_window_visible is True
    assert state.run_monitor_visible is False
    assert state.runtime_debug_visible is False
    assert state.project_diagnostics_visible is False


def test_run_mode_hides_editor_and_keeps_monitor() -> None:
    state = resolve_workspace_visibility("run", runtime_active=True, keep_debug_visible=False)
    assert state.mode is WorkspaceMode.RUN
    assert state.main_window_visible is False
    assert state.run_monitor_visible is True
    assert state.runtime_debug_visible is False
    assert state.project_diagnostics_visible is False
    assert state.reason == "run_workspace_hides_editor_keeps_monitor"


def test_debug_mode_restores_editor_and_debug_surface() -> None:
    state = resolve_workspace_visibility(WorkspaceMode.DEBUG, runtime_active=True)
    assert state.main_window_visible is True
    assert state.run_monitor_visible is True
    assert state.runtime_debug_visible is True
    assert state.project_diagnostics_visible is True
