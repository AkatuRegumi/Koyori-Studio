from automation_studio.blueprint_v2.demo import make_minimal_demo_project, make_template_match_binding_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.capture_contract import (
    CAPTURE_PROVIDER_AUDIT_SCHEMA,
    CAPTURE_PROVIDER_SPLIT_CONTRACT,
    HEADLESS_FRAME_SCHEMA,
    FrameSnapshot,
    analyze_capture_provider_contract,
)
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements


def _plan(project):
    return compile_blueprint_v2_to_runtime_plan(project, default_registry())


def test_frame_snapshot_manifest_is_pure_data_contract():
    frame = FrameSnapshot(width=2, height=1, data=b"abcdefgh", bytes_per_line=8, frame_id=7, source="screen", provider_id="screen_mss_headless")
    manifest = frame.to_manifest()
    assert manifest["schema_version"] == HEADLESS_FRAME_SCHEMA
    assert manifest["data_size"] == 8
    assert manifest["data"] == ""
    assert manifest["provider_id"] == "screen_mss_headless"


def test_minimal_plan_has_no_capture_provider_blockers():
    plan = _plan(make_minimal_demo_project())
    service = analyze_runtime_service_requirements(plan)
    audit = analyze_capture_provider_contract(plan, service_audit=service)
    assert audit["schema_version"] == CAPTURE_PROVIDER_AUDIT_SCHEMA
    assert audit["capture_provider_split_contract"] == CAPTURE_PROVIDER_SPLIT_CONTRACT
    assert audit["current_capture_path_worker_safe"] is True
    assert audit["provider_items"] == []


def test_template_match_capture_provider_reports_qpixmap_boundary():
    plan = _plan(make_template_match_binding_demo_project())
    service = analyze_runtime_service_requirements(plan)
    capture = service["capture_provider_audit"]
    assert capture["schema_version"] == CAPTURE_PROVIDER_AUDIT_SCHEMA
    assert capture["current_capture_path_worker_safe"] is False
    assert capture["blocking_nodes"] == ["template_match"]
    assert "QPixmap" in ",".join(capture["required_current_surfaces"])
    item = capture["provider_items"][0]
    assert item["node_id"] == "template_match"
    assert item["headless_frame_candidate"] is True
    assert item["current_capture_path_worker_safe"] is False
