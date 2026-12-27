from __future__ import annotations

import ast
from pathlib import Path


MAIN = Path("automation_studio/ui_qt/main_window.py")
HOTKEYS = Path("automation_studio/ui_qt/global_hotkeys.py")
HUD = Path("automation_studio/ui_qt/widgets/runtime_command_island.py")
MONITOR = Path("automation_studio/ui_qt/windows/run_monitor_window.py")
OVERLAY = Path("automation_studio/ui_qt/widgets/overlay_workbench.py")


def test_compact_runtime_hud_and_hotkeys_keep_runtime_layers_untouched() -> None:
    main = MAIN.read_text(encoding="utf-8")
    hotkeys = HOTKEYS.read_text(encoding="utf-8")
    hud = HUD.read_text(encoding="utf-8")
    monitor = MONITOR.read_text(encoding="utf-8")
    overlay = OVERLAY.read_text(encoding="utf-8")
    for source in (main, hotkeys, hud, monitor, overlay):
        ast.parse(source)

    for marker in (
        "compact_runtime_hud_v0_1",
        "global_runtime_hotkeys_v0_1",
        "windows_register_hotkey_v0_1",
        "qt_application_shortcut_fallback_v0_1",
        "runtime_hud_one_line=True",
        "runtime_hud_elapsed_current_node=True",
        "system_wide_runtime_controls=True",
        "global_watcher_scheduler_enabled=False",
        "runtime_semantics_changed=False",
    ):
        assert marker in main

    assert "RegisterHotKey" in hotkeys
    assert "UnregisterHotKey" in hotkeys
    assert "MOD_NOREPEAT" in hotkeys
    assert "Qt.ApplicationShortcut" in hotkeys
    assert "runtime_semantics_changed" in hotkeys
    assert '"global_watcher_scheduler_enabled": False' in hotkeys

    for sequence in (
        "Ctrl+Alt+F9",
        "Ctrl+Alt+F10",
        "Ctrl+Alt+F11",
        "Ctrl+Alt+Shift+F11",
        "Ctrl+Alt+F12",
    ):
        assert sequence in hotkeys

    for route in (
        '"runtime.run": self.run_runtime_plan',
        '"runtime.pause_resume": self.toggle_runtime_worker_pause_resume',
        '"runtime.stop": self.request_runtime_worker_stop',
        '"runtime.cancel": self.request_runtime_worker_cancel',
        '"runtime.monitor": self.show_run_monitor_window',
    ):
        assert route in main

    assert "GlobalRuntimeHotkeyManager" in main
    assert 'action_id == "runtime.run" and binding is not None' in main
    assert "未重复启动" in main
    assert "hotkey_manager.close()" in main
    assert "RuntimeHudElapsed" in hud
    assert "RuntimeIslandNode" in hud
    assert "RuntimeHudHotkeyButton" in hud
    assert "RunMonitorHotkeyStatus" in monitor
    assert "desired_normal = 680" in overlay


def test_global_hotkey_manager_never_imports_runtime_or_watcher_implementation() -> None:
    tree = ast.parse(HOTKEYS.read_text(encoding="utf-8"))
    imported_modules: set[str] = set()
    imported_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(node.module or "")
            imported_names.update(alias.name for alias in node.names)
    forbidden_modules = {
        "automation_studio.runtime_plan",
        "automation_studio.runtime",
        "automation_studio.services.input_service",
        "automation_studio.global_watcher_contract",
    }
    forbidden_names = {"RuntimePlan", "PipelineRunner", "RuntimePlanWorker", "InputService", "WatcherService"}
    assert not (imported_modules & forbidden_modules)
    assert not (imported_names & forbidden_names)
