from __future__ import annotations

from automation_studio.blueprint_v2 import make_template_match_binding_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_template_adapter import (
    HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA,
    HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA,
    TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
    analyze_headless_template_node_adapter,
    check_headless_template_node_adapter_report,
)
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements


def _plan():
    return compile_blueprint_v2_to_runtime_plan(make_template_match_binding_demo_project(), default_registry())


def test_template_match_node_adapter_reports_missing_template_file(tmp_path):
    plan = _plan()
    report = analyze_headless_template_node_adapter(plan, project_root=tmp_path)
    assert report["schema_version"] == HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA
    assert report["adapter"] == TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER
    assert report["request_schema"] == HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA
    assert report["candidate_count"] == 1
    assert report["blocked_nodes"] == ["template_match"]
    candidate = report["candidates"][0]
    assert candidate["node_id"] == "template_match"
    assert candidate["request"]["schema_version"] == HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA
    assert candidate["template_path_raw"] == "assets/template_button.png"
    assert "template_file" in candidate["missing_requirements"]
    assert not check_headless_template_node_adapter_report(report)


def test_template_match_node_adapter_ready_when_template_file_exists(tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "template_button.png").write_bytes(b"not-a-real-image-yet")
    report = analyze_headless_template_node_adapter(_plan(), project_root=tmp_path)
    assert report["candidate_count"] == 1
    assert report["request_ready_nodes"] == ["template_match"]
    assert report["blocked_nodes"] == []
    candidate = report["candidates"][0]
    assert candidate["request_ready"] is True
    assert candidate["request"]["template_resource_id"] == "template_button"
    assert candidate["request"]["threshold"] == 0.85
    assert candidate["request"]["proposed_headless_provider"] == "screen_mss_headless"


def test_service_requirement_embeds_headless_node_adapter(tmp_path):
    audit = analyze_runtime_service_requirements(_plan(), project_root=tmp_path)
    assert audit["headless_template_node_adapter_schema"] == HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA
    assert audit["headless_template_probe_request_schema"] == HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA
    assert audit["template_match_headless_node_adapter"] == TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER
    assert audit["capture_provider_audit"]["headless_template_node_adapter"]["candidate_nodes"] == ["template_match"]
