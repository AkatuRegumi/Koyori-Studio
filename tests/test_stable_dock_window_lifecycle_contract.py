from __future__ import annotations

import ast
from pathlib import Path


STABLE_DOCK = Path("automation_studio/ui_qt/widgets/stable_dock_widget.py")
LEGACY_OVERLAY = Path("automation_studio/ui_qt/widgets/overlay_workbench.py")
FINAL_SHELL = Path("automation_studio/ui_qt/widgets/final_workbench_shell.py")
ISLAND = Path("automation_studio/ui_qt/widgets/runtime_command_island.py")
MAIN = Path("automation_studio/ui_qt/main_window.py")
PANELS = (
    Path("automation_studio/ui_qt/panels/node_palette_panel.py"),
    Path("automation_studio/ui_qt/panels/resource_panel.py"),
    Path("automation_studio/ui_qt/panels/details_panel.py"),
    Path("automation_studio/ui_qt/panels/runtime_debug_panel.py"),
    Path("automation_studio/ui_qt/panels/project_diagnostics_panel.py"),
    Path("automation_studio/ui_qt/panels/global_watcher_panel.py"),
)


def test_stable_dock_utility_remains_available_but_is_not_the_workbench_foundation() -> None:
    source = STABLE_DOCK.read_text(encoding="utf-8")
    ast.parse(source)
    assert 'STABLE_DOCK_WINDOW_LIFECYCLE_CONTRACT = "stable_dock_window_lifecycle_v0_1"' in source
    assert "class StableDockWidget(QDockWidget)" in source


def test_core_workbench_panels_are_plain_qwidgets() -> None:
    for path in PANELS:
        source = path.read_text(encoding="utf-8")
        ast.parse(source)
        assert "StableDockWidget" not in source
        assert "QDockWidget" not in source
        assert "(QWidget):" in source


def test_final_shell_is_default_and_legacy_overlay_is_explicit_compatibility_only() -> None:
    legacy = LEGACY_OVERLAY.read_text(encoding="utf-8")
    shell = FINAL_SHELL.read_text(encoding="utf-8")
    island = ISLAND.read_text(encoding="utf-8")
    main = MAIN.read_text(encoding="utf-8")
    for source in (legacy, shell, island, main):
        ast.parse(source)

    # Historical overlay remains importable for explicit compatibility tests.
    assert 'AUTO_HIDE_OVERLAY_WORKBENCH_CONTRACT = "auto_hide_overlay_workbench_v0_2"' in legacy
    assert "class WorkbenchOverlayHost(QWidget)" in legacy

    # Product default is one fixed final composition.
    for marker in (
        'FINAL_WORKBENCH_SHELL_CONTRACT = "canvas_first_independent_multi_overlay_workbench_shell_v0_4"',
        "class FinalWorkbenchShell(QWidget)",
        'setObjectName("FinalWorkbenchTopBar")',
        'setObjectName("FinalWorkbenchLeftRegion")',
        'setObjectName("FinalWorkbenchCenterRegion")',
        'setObjectName("FinalWorkbenchRightRegion")',
        'setObjectName("FinalWorkbenchBottomRegion")',
        'RUNTIME_COMMAND_ISLAND_CONTRACT = "runtime_command_island_v0_1"',
        "self.final_workbench_shell = FinalWorkbenchShell(",
        "self.setCentralWidget(self.final_workbench_shell)",
        "self.overlay_workbench = self.final_workbench_shell",
        "workspace/final_workbench_shell",
        "FINAL_SHELL_LAYOUT_SCHEMA",
    ):
        assert marker in shell or marker in island or marker in main

    build_ui = main.split("def _build_ui", 1)[1]
    assert "WorkbenchOverlayHost(self.document_workspace" not in build_ui
    assert "self.addDockWidget(" not in main
    assert "self.tabifyDockWidget(" not in main
    assert "self.workbench_splitter = QSplitter" not in main
    assert "self.center_workbench_splitter = QSplitter" not in main
