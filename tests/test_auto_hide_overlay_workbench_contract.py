from __future__ import annotations

import ast
from pathlib import Path


MAIN = Path("automation_studio/ui_qt/main_window.py")
LEGACY_OVERLAY = Path("automation_studio/ui_qt/widgets/overlay_workbench.py")
FINAL_SHELL = Path("automation_studio/ui_qt/widgets/final_workbench_shell.py")
ISLAND = Path("automation_studio/ui_qt/widgets/runtime_command_island.py")


def test_legacy_overlay_contract_remains_importable_but_final_shell_owns_default_routes() -> None:
    main = MAIN.read_text(encoding="utf-8")
    legacy = LEGACY_OVERLAY.read_text(encoding="utf-8")
    shell = FINAL_SHELL.read_text(encoding="utf-8")
    island = ISLAND.read_text(encoding="utf-8")
    for source in (main, legacy, shell, island):
        ast.parse(source)

    for marker in (
        "auto_hide_overlay_workbench_v0_2",
        "overlay_edge_rail_v0_1",
        "overlay_drawer_v0_1",
        "runtime_command_island_v0_1",
        "class WorkbenchOverlayHost",
    ):
        assert marker in legacy or marker in island

    for marker in (
        "canvas_first_independent_multi_overlay_workbench_shell_v0_4",
        "legacy_card_detail_dual_canvas_default_route_retired_v0_1",
        "class FinalWorkbenchShell",
        '"node_palette", "节点库", self.node_palette, side="left"',
        '"global_watcher", "全局监视器", self.global_watcher_panel, side="left"',
        '"details", "详情", self.details, side="right"',
        '"resources", "资源", self.resource_panel, side="left"',
        '"runtime_debug", "调试中心", self.runtime_debug, side="right"',
        '"project_diagnostics", "项目诊断", self.project_diagnostics, side="right"',
        "self.setCentralWidget(self.final_workbench_shell)",
    ):
        assert marker in main or marker in shell

    assert "WorkbenchOverlayHost(self.document_workspace" not in main.split("def _build_ui", 1)[1]


def test_runtime_command_island_reuses_existing_run_and_worker_controls() -> None:
    main = MAIN.read_text(encoding="utf-8")
    for marker in (
        "self.runtime_command_island.run_requested.connect(self.run_runtime_plan)",
        "self.runtime_command_island.vision_run_requested.connect(self.run_vision_runtime_plan)",
        "self.runtime_command_island.stop_requested.connect(self.request_runtime_worker_stop)",
        "self.runtime_command_island.cancel_requested.connect(self.request_runtime_worker_cancel)",
        "self.runtime_command_island.pause_requested.connect(self.request_runtime_worker_pause)",
        "self.runtime_command_island.resume_requested.connect(self.request_runtime_worker_resume)",
        "self.runtime_command_island.handle_runtime_event",
        "self.runtime_command_island.set_runtime_state",
        "self.runtime_command_island.live_test_enabled()",
    ):
        assert marker in main
    assert "input_run_requested" not in main
    assert "run_input_runtime_plan" not in main


def test_legacy_overlay_reset_contract_remains_available_for_explicit_compatibility() -> None:
    overlay = LEGACY_OVERLAY.read_text(encoding="utf-8")
    assert "def reset_default_layout(self) -> None:" in overlay
    reset_block = overlay.split("def reset_default_layout(self) -> None:", 1)[1].split("def export_state", 1)[0]
    assert "damaged or" in reset_block and "persisted workbench state" in reset_block
    assert "self._animations.pop(side, None)" in reset_block
    assert "animation.stop()" in reset_block
    assert 'self._active_by_side[side] = ""' in reset_block
    assert 'self.drawers[side].active_key = ""' in reset_block
    assert "self.drawers[side].hide()" in reset_block
    assert 'self.rails[side].set_active("")' in reset_block


def test_invalid_layout_fallback_resets_final_shell_after_startup() -> None:
    main = MAIN.read_text(encoding="utf-8")
    assert "def _enforce_invalid_layout_fallback_reset(self) -> None:" in main
    restore_block = main.split("def _restore_workspace_layout(self) -> None:", 1)[1].split("def quit_application", 1)[0]
    assert "self.reset_default_layout(persist=False, notify=False)" in restore_block
    assert "QTimer.singleShot(0, self._enforce_invalid_layout_fallback_reset)" in restore_block
    enforce_block = main.split("def _enforce_invalid_layout_fallback_reset(self) -> None:", 1)[1].split("def quit_application", 1)[0]
    assert "self.overlay_workbench.reset_default_layout()" in enforce_block
    assert "self.capture_preview_overlay.reset_position()" in enforce_block
    assert "self._sync_all_panel_actions()" in enforce_block
    assert "_save_workspace_layout" not in enforce_block
