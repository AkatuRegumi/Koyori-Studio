from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import make_ocr_watcher_monitor_limited_demo_project
from automation_studio.nodes import default_registry
from automation_studio.ocr_watcher_monitor_stability import (
    OCR_WATCHER_MONITOR_STABILITY_MATRIX,
    run_ocr_watcher_monitor_stability_matrix,
    validate_ocr_watcher_monitor_stability,
)
from automation_studio.runtime_adapters.ocr_backend_registry import RapidOCROnnxAdapter
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.ocr_runtime import (
    OCR_RUNTIME_DIAGNOSTICS_SCHEMA,
    OCR_WATCHER_MONITOR_STABILITY_CONTRACT,
    OCRBackendResult,
)
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

ROOT = Path(__file__).resolve().parents[1]


def _backend(request, _node, _plan):
    text = "Automation Studio OCR Watcher"
    return OCRBackendResult(
        ok=True,
        text=text,
        confidence=0.96,
        lines=[text],
        words=[{"text": text, "confidence": 0.96, "box": {"x": 1, "y": 2, "width": 3, "height": 4}}],
        boxes=[{"x": 1, "y": 2, "width": 3, "height": 4}],
        backend_id="diagnostics_test_backend",
        detail="diagnostics test",
        raw={
            "error_code": "",
            "adapter_diagnostics": {
                "engine_ready": True,
                "engine_initialization_count": 1,
                "recognize_count": 2,
                "engine_reused": True,
            },
        },
    )


def test_ocr_watcher_monitor_stability_matrix_passes() -> None:
    result = run_ocr_watcher_monitor_stability_matrix(cycles=12)
    assert result.contract == OCR_WATCHER_MONITOR_STABILITY_MATRIX
    assert result.ok, result.errors
    assert validate_ocr_watcher_monitor_stability(result) == []
    assert result.backend_initializations == 1
    assert result.backend_failures == 2
    assert result.recoveries == 2
    assert result.thread_delta == 0
    assert len(result.scenarios) == 10


def test_runner_exposes_ocr_watcher_diagnostics_payload() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(
        make_ocr_watcher_monitor_limited_demo_project(),
        default_registry(),
    )
    run = run_minimal_runtime_plan(
        plan,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=_backend,
    )
    assert run.ok
    payload = run.ocr_runtime
    assert payload["diagnostics_contract"] == OCR_WATCHER_MONITOR_STABILITY_CONTRACT
    assert payload["diagnostics_schema"] == OCR_RUNTIME_DIAGNOSTICS_SCHEMA
    assert payload["backend_calls"] == 1
    assert payload["backend_failures"] == 0
    assert payload["backend_call_record_count"] == 1
    assert payload["backend_elapsed_total_ms"] >= 0
    assert payload["temporary_state_empty"] is True
    call = payload["backend_call_records"][0]
    assert call["node_id"] == "ocr_watcher"
    assert call["matched"] is True
    assert call["predicate_reason"] == "contains"
    assert call["text_preview"] == "Automation Studio OCR Watcher"
    assert call["read_only"] is True
    watcher = payload["watcher_diagnostics"][0]
    assert watcher["watcher_name"] == "ocr_text_watcher"
    assert watcher["matched"] is True
    assert watcher["backend_engine_state"] == "ready"
    assert watcher["read_only"] is True
    assert run.input_results == {}
    assert any(item.get("event") == "ocr_observation" for item in run.control_events) is False


def test_rapidocr_probe_exposes_reuse_counters_without_importing_models() -> None:
    adapter = RapidOCROnnxAdapter()
    adapter._engine = object()
    adapter._engine_type = "rapidocr"
    adapter._engine_initialization_count = 1
    adapter._recognize_count = 4
    status = adapter.probe()
    assert status.available is True
    assert status.environment["engine_ready"] is True
    assert status.environment["engine_initialization_count"] == 1
    assert status.environment["recognize_count"] == 4


def test_qt_debug_center_contains_dedicated_ocr_diagnostics_surface() -> None:
    source = (ROOT / "automation_studio/ui_qt/panels/runtime_debug_panel.py").read_text(encoding="utf-8")
    assert 'setObjectName("OCRWatcherMonitorDiagnosticsText")' in source
    assert 'recognition_tabs.addTab(self.ocr_diagnostics_text, "OCR 诊断")' in source
    assert "def show_ocr_watcher_monitor_diagnostics" in source
    assert "backend_elapsed_average_ms" in source
    assert "predicate_reason" in source
    assert "text_preview" in source
    assert "detection_bus_v2_event_id" in source
    assert "Runner 不创建持久 OCR 后台任务" in source


def test_torture_suite_includes_ocr_watcher_long_run_scenario() -> None:
    source = (ROOT / "automation_studio/torture_suite.py").read_text(encoding="utf-8")
    assert "def _scenario_ocr_watcher_long_run" in source
    assert '"ocr_watcher_long_run"' in source
    assert "run_ocr_watcher_monitor_stability_matrix" in source


def test_torture_replay_log_excludes_wall_clock_dependent_ocr_poll_counts() -> None:
    source = (ROOT / "automation_studio/torture_suite.py").read_text(encoding="utf-8")
    block = source[source.index("def _scenario_ocr_watcher_long_run"):source.index("def _scenario_qt_monkey")]
    recorder_block = block[block.index("recorder.record("):block.index("errors = validate_ocr_watcher_monitor_stability")]
    assert "replay_runs=replay_runs" in recorder_block
    assert "scenario_count=len(result.scenarios)" in recorder_block
    assert "backend_calls=result.backend_calls" not in recorder_block
    assert "operations=int(replay_runs)" in block
