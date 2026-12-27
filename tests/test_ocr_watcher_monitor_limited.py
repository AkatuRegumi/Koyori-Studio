from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import BlueprintV2Resource, make_ocr_watcher_monitor_limited_demo_project
from automation_studio.nodes import default_registry
from automation_studio.ocr_watcher_monitor_limited import (
    run_ocr_watcher_monitor_limited_matrix,
    validate_ocr_watcher_monitor_limited,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.ocr_runtime import (
    OCRBackendResult,
    OCR_WATCHER_MONITOR_LIMITED_CONTRACT,
    OCR_WATCHER_OP,
    OCR_WATCHER_SPEC,
)
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements


def _backend(text: str = "Automation Studio OCR Watcher"):
    def execute(request, _node, _plan):
        return OCRBackendResult(
            ok=True,
            text=text,
            confidence=0.98,
            lines=[text],
            words=[{"text": text, "confidence": 0.98, "box": {"x": 100, "y": 100, "width": 240, "height": 32}}],
            boxes=[{"x": 100, "y": 100, "width": 240, "height": 32}],
            backend_id=request.backend_id or "test_backend",
        )
    return execute


def _run(*, global_watcher: bool = False, limited: bool = True):
    plan = compile_blueprint_v2_to_runtime_plan(
        make_ocr_watcher_monitor_limited_demo_project(global_watcher=global_watcher),
        default_registry(),
    )
    return run_minimal_runtime_plan(
        plan,
        skip_wait=True,
        global_watcher_scheduler_enabled=global_watcher,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=limited,
        ocr_executor=_backend(),
    )


def test_ocr_watcher_monitor_limited_matrix_passes_all_scenarios() -> None:
    result = run_ocr_watcher_monitor_limited_matrix()
    assert result.ok is True
    assert validate_ocr_watcher_monitor_limited(result) == []
    assert len(result.scenarios) == 12


def test_node_spec_runtime_op_and_service_requirements_are_explicit() -> None:
    registry = default_registry()
    spec = registry.get(OCR_WATCHER_SPEC)
    assert spec.runtime is not None
    assert spec.runtime.op == OCR_WATCHER_OP
    assert OCR_WATCHER_MONITOR_LIMITED_CONTRACT in spec.capabilities
    assert next(port for port in spec.inputs if port.name == "region").required is True

    plan = compile_blueprint_v2_to_runtime_plan(make_ocr_watcher_monitor_limited_demo_project(), registry)
    assert plan.node_map()["ocr_watcher"].op == OCR_WATCHER_OP
    requirements = analyze_runtime_service_requirements(plan)
    item = next(row for row in requirements["node_requirements"] if row["node_id"] == "ocr_watcher")
    assert item["requires_ocr_backend"] is True
    assert item["requires_watcher_vision_probe"] is True


def test_default_off_and_regular_ocr_gate_fail_closed() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(make_ocr_watcher_monitor_limited_demo_project(), default_registry())
    closed = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True, ocr_executor=_backend())
    assert closed.ok is False
    assert closed.error == "OCR_WATCHER_MONITOR_LIMITED_DISABLED"

    regular_gate_closed = run_minimal_runtime_plan(
        plan,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=_backend(),
    )
    assert regular_gate_closed.ok is False
    assert regular_gate_closed.error == "OCR_RUNTIME_FOUNDATION_DISABLED"


def test_inline_watcher_monitor_consumes_read_only_detection_event() -> None:
    result = _run()
    assert result.ok is True
    assert result.visited == ["start", "ocr_watcher", "monitor", "log_event"]
    recognition = result.recognition_results["ocr_watcher"]
    assert recognition["result_type"] == "watcher_ocr_text"
    assert recognition["source_type"] == "watcher"
    assert recognition["matched"] is True
    assert result.data_outputs["monitor"]["event_found"] is True
    assert result.input_results == {}
    events = [event for event in result.detection_bus_v2_events if event.get("source_op") == OCR_WATCHER_OP]
    assert len(events) == 1
    assert events[0]["source"] == OCR_WATCHER_SPEC
    assert events[0]["payload"]["read_only_result"] is True
    assert result.ocr_runtime["watcher_recognition_count"] == 1
    assert result.ocr_runtime["watcher_detection_bus_event_count"] == 1
    assert result.ocr_runtime["real_input_enabled"] is False



def test_ui_resource_center_xywh_alias_is_accepted_by_ocr_watcher_runtime() -> None:
    project = make_ocr_watcher_monitor_limited_demo_project()
    region_node = next(node for node in project.nodes if node.id == "ocr_region")
    region_node.params["resource_id"] = "ui_region"
    project.resources.append(
        BlueprintV2Resource(
            id="ui_region",
            resource_type="region",
            name="UI Region",
            value={"x": 1516, "y": 915, "w": 658, "h": 284, "coordinate_space": "screen"},
        )
    )

    seen: dict[str, object] = {}

    def execute(request, _node, _plan):
        seen.update(request.region)
        return OCRBackendResult(
            ok=True,
            text="Automation Studio OCR Watcher",
            confidence=0.98,
            backend_id=request.backend_id or "test_backend",
        )

    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    result = run_minimal_runtime_plan(
        plan,
        skip_wait=True,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=execute,
    )

    assert result.ok is True
    assert result.visited == ["start", "ocr_watcher", "monitor", "log_event"]
    assert seen["x"] == 1516
    assert seen["y"] == 915
    assert seen["width"] == 658
    assert seen["height"] == 284
    assert seen["coordinate_space"] == "screen"

def test_global_watcher_requires_all_gates_and_stays_run_owned() -> None:
    result = _run(global_watcher=True)
    assert result.ok is True
    assert result.visited == ["log_event"]
    assert result.global_watcher_scheduler["trigger_count"] == 1
    assert result.global_watcher_scheduler["background_thread_created"] is False
    assert result.global_watcher_scheduler["temporary_state_empty"] is True
    assert result.input_results == {}

    closed = _run(global_watcher=True, limited=False)
    assert closed.ok is False
    assert closed.error == "OCR_WATCHER_MONITOR_LIMITED_DISABLED"


def test_qt_source_exposes_a_distinct_visible_limited_gate() -> None:
    root = Path(__file__).resolve().parents[1]
    panel = (root / "automation_studio/ui_qt/panels/runtime_debug_panel.py").read_text(encoding="utf-8")
    window = (root / "automation_studio/ui_qt/main_window.py").read_text(encoding="utf-8")
    assert "OCRWatcherMonitorLimitedEnableCheck" in panel
    assert "OCR Watcher 旧版运行开关（已退休）" in panel
    assert "preview_only_legacy_gate_retired" in panel
    assert "def ocr_watcher_monitor_enabled" in panel
    assert "def _execute_runtime_watcher_probe" not in window
    assert "watcher_probe_executor=" not in window
    assert "reserve_canonical_application_run" in window
