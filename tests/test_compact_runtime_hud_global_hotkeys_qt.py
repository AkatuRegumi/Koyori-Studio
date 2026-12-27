from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QWidget

from automation_studio.ui_qt.global_hotkeys import (
    DEFAULT_RUNTIME_HOTKEYS,
    GLOBAL_RUNTIME_HOTKEY_CONTRACT,
    GlobalRuntimeHotkeyManager,
)
from automation_studio.ui_qt.widgets.runtime_command_island import (
    COMPACT_RUNTIME_HUD_CONTRACT,
    RuntimeCommandIsland,
)


def test_hotkey_manager_application_fallback_registers_all_runtime_commands() -> None:
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    manager = GlobalRuntimeHotkeyManager(app, parent, prefer_system_wide=False)
    triggered: list[str] = []
    manager.triggered.connect(triggered.append)
    snapshot = manager.register()

    assert snapshot["contract"] == GLOBAL_RUNTIME_HOTKEY_CONTRACT
    assert snapshot["system_wide_count"] == 0
    assert snapshot["application_fallback_count"] == len(DEFAULT_RUNTIME_HOTKEYS)
    assert snapshot["runtime_semantics_changed"] is False
    assert snapshot["global_watcher_scheduler_enabled"] is False

    manager._emit_triggered("runtime.monitor", source="test")
    assert triggered == ["runtime.monitor"]
    manager.close()
    parent.deleteLater()
    app.processEvents()


def test_runtime_command_island_is_one_line_live_hud_with_compatible_signals() -> None:
    app = QApplication.instance() or QApplication([])
    hud = RuntimeCommandIsland()
    # QWidget.isVisible() is false while any ancestor/top-level widget is hidden.
    # Show the HUD before asserting its live child visibility on real PySide6.
    hud.show()
    app.processEvents()
    assert hud.property("contract") == COMPACT_RUNTIME_HUD_CONTRACT
    assert hud.layout().count() == 11
    assert hud.live_test_enabled() is False
    assert hud.live_test_toggle.text() == "输入实测：关闭"

    hud.set_live_test_enabled(True)
    app.processEvents()
    assert hud.live_test_enabled() is True
    assert hud.live_test_toggle.text() == "输入实测：开启"

    hud.set_hotkey_status(
        {
            "system_wide_count": 5,
            "application_fallback_count": 0,
            "bindings": [
                {
                    "action_id": "runtime.run",
                    "label": "运行当前蓝图",
                    "sequence": "Ctrl+Alt+F9",
                    "system_wide": True,
                }
            ],
        }
    )
    hud.set_runtime_state(running=True, label="主运行Dry-run", state="running", current_node="wait_node")
    app.processEvents()
    assert hud.elapsed_label.isVisible()
    assert hud.node_label.text() == "节点 wait_node"
    assert hud.pause_button.isVisible()
    assert hud.stop_button.isVisible()
    assert hud.live_test_toggle.isEnabled() is False
    assert "系统全局热键" in hud.hotkey_button.toolTip()

    hud.set_runtime_state(running=True, label="主运行Dry-run", state="paused")
    app.processEvents()
    assert hud.resume_button.isVisible()
    hud.set_runtime_state(running=False, label="主运行", state="completed")
    app.processEvents()
    assert hud.live_test_enabled() is True
    assert hud.live_test_toggle.isEnabled() is True
    hud.close()
    app.processEvents()
