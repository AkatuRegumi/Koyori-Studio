from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

WORKSPACE_LIFECYCLE_CONTRACT = "workspace_window_lifecycle_foundation_v0_1"


class WorkspaceMode(str, Enum):
    EDIT = "edit"
    RUN = "run"
    DEBUG = "debug"


@dataclass(frozen=True)
class WorkspaceVisibility:
    mode: WorkspaceMode
    main_window_visible: bool
    run_monitor_visible: bool
    runtime_debug_visible: bool
    project_diagnostics_visible: bool
    reason: str


def resolve_workspace_visibility(
    mode: WorkspaceMode | str,
    *,
    runtime_active: bool = False,
    keep_debug_visible: bool = False,
    keep_project_diagnostics_visible: bool = False,
) -> WorkspaceVisibility:
    """Return deterministic visibility for the three first-class work modes.

    This module intentionally contains no Qt imports so the lifecycle contract
    can be regression-tested on every platform, including headless CI.
    """
    resolved = mode if isinstance(mode, WorkspaceMode) else WorkspaceMode(str(mode))
    if resolved is WorkspaceMode.RUN:
        return WorkspaceVisibility(
            mode=resolved,
            main_window_visible=False,
            run_monitor_visible=True,
            runtime_debug_visible=bool(keep_debug_visible),
            project_diagnostics_visible=bool(keep_project_diagnostics_visible),
            reason="run_workspace_hides_editor_keeps_monitor",
        )
    if resolved is WorkspaceMode.DEBUG:
        return WorkspaceVisibility(
            mode=resolved,
            main_window_visible=True,
            run_monitor_visible=bool(runtime_active),
            runtime_debug_visible=True,
            project_diagnostics_visible=True,
            reason="debug_workspace_restores_editor_debug_center_and_project_diagnostics",
        )
    return WorkspaceVisibility(
        mode=WorkspaceMode.EDIT,
        main_window_visible=True,
        run_monitor_visible=bool(runtime_active),
        runtime_debug_visible=bool(keep_debug_visible),
        project_diagnostics_visible=bool(keep_project_diagnostics_visible),
        reason="edit_workspace_restores_editor",
    )
