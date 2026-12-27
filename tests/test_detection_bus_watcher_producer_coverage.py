from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2.demo import (
    make_watcher_color_headless_action_target_demo_project,
    make_watcher_multi_color_headless_action_target_demo_project,
    make_watcher_multi_template_headless_action_target_demo_project,
    make_watcher_template_headless_action_target_demo_project,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_watcher_color_publish import (
    build_detection_bus_watcher_color_publish,
)
from automation_studio.runtime_plan.detection_bus_watcher_multi_color_publish import (
    build_detection_bus_watcher_multi_color_publish,
)
from automation_studio.runtime_plan.detection_bus_watcher_multi_template_publish import (
    build_detection_bus_watcher_multi_template_publish,
)
from automation_studio.runtime_plan.detection_bus_watcher_producer_coverage import (
    DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_CONTRACT,
    build_detection_bus_watcher_producer_coverage,
    check_detection_bus_watcher_producer_coverage,
)
from automation_studio.runtime_plan.detection_bus_watcher_template_publish import (
    build_detection_bus_watcher_template_publish,
)


def _plan(project):
    return compile_blueprint_v2_to_runtime_plan(project, default_registry())


def _reports(tmp_path: Path) -> dict[str, dict]:
    output = tmp_path / "runs"
    return {
        "template": build_detection_bus_watcher_template_publish(
            plan=_plan(make_watcher_template_headless_action_target_demo_project()),
            project_root=tmp_path,
            project_name="template producer",
            output_dir=output,
        ),
        "multi_template": build_detection_bus_watcher_multi_template_publish(
            plan=_plan(make_watcher_multi_template_headless_action_target_demo_project()),
            project_root=tmp_path,
            project_name="multi-template producer",
            output_dir=output,
        ),
        "color": build_detection_bus_watcher_color_publish(
            plan=_plan(make_watcher_color_headless_action_target_demo_project()),
            project_root=tmp_path,
            project_name="color producer",
            output_dir=output,
        ),
        "multi_color": build_detection_bus_watcher_multi_color_publish(
            plan=_plan(make_watcher_multi_color_headless_action_target_demo_project()),
            project_root=tmp_path,
            project_name="multi-color producer",
            output_dir=output,
        ),
    }


def test_detection_bus_watcher_producer_coverage_matrix_passes_all_four_real_producers(tmp_path: Path) -> None:
    payload = build_detection_bus_watcher_producer_coverage(_reports(tmp_path))

    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_CONTRACT
    assert payload["passed_producer_count"] == payload["producer_count"] == 4
    assert payload["passed_case_check_count"] == payload["case_check_count"] == 100
    assert payload["passed_aggregate_check_count"] == payload["aggregate_check_count"] == 8
    assert payload["passed_total_check_count"] == payload["total_check_count"] == 108
    assert payload["feature_flag_default"] is False
    assert payload["publish_requires_explicit_detection_bus"] is True
    assert payload["detection_bus_claimed"] == 0
    assert payload["detection_bus_acked"] == 0
    assert payload["legacy_event_authoritative"] is True
    assert payload["monitor_consumes_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert [case["producer"] for case in payload["cases"]] == [
        "template",
        "multi_template",
        "color",
        "multi_color",
    ]
    assert all(case["ok"] is True for case in payload["cases"])
    assert check_detection_bus_watcher_producer_coverage(payload) == []


def test_detection_bus_watcher_producer_coverage_fails_closed_on_cross_type_source_drift(tmp_path: Path) -> None:
    reports = _reports(tmp_path)
    broken = deepcopy(reports)
    broken["color"]["detection_bus_event"]["source"] = "watcher.template_match"

    payload = build_detection_bus_watcher_producer_coverage(broken)

    assert payload["ok"] is False
    color_case = next(case for case in payload["cases"] if case["producer"] == "color")
    assert color_case["checks"]["source_exact"] is False
    assert payload["aggregate_checks"]["sources_unique"] is False
    assert check_detection_bus_watcher_producer_coverage(payload)
