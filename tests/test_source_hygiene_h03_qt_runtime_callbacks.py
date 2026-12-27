from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN_WINDOW = ROOT / "automation_studio" / "ui_qt" / "main_window.py"


def _source() -> str:
    return MAIN_WINDOW.read_text(encoding="utf-8")


def test_h03_retired_qt_runtime_callbacks_are_absent_but_manual_previews_remain() -> None:
    source = _source()

    for retired in (
        "def _execute_runtime_watcher_probe(",
        "def _execute_runtime_vision_probe(",
        "def _execute_runtime_ocr(",
        "def _execute_runtime_yolo(",
        "def _execute_runtime_template_probe(",
        "def _execute_runtime_multi_color_probe(",
        "def _execute_runtime_single_color_probe(",
        "def _runtime_color_probe_result(",
    ):
        assert retired not in source

    assert "def _execute_runtime_ocr_preview(" in source
    assert "def _execute_runtime_yolo_preview(" in source
    assert "def _single_color_points_value_for_node(" in source


def test_h03_qt_runtime_entry_still_reserves_canonical_application_run() -> None:
    source = _source()

    start = source.index("    def _start_runtime_worker(")
    end = source.index("    def self_check_run_worker(", start)
    body = source[start:end]

    assert "CanonicalApplicationRunRequest(" in body
    assert "reserve_canonical_application_run(app_request)" in body
    assert "RuntimePlanRunner(" not in body
    assert ".run(plan" not in body
    assert "direct-Runner fallback" in body


def test_h03_main_window_no_longer_imports_retired_runtime_probe_result() -> None:
    tree = ast.parse(_source())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)

    assert "RuntimeProbeResult" not in imported
