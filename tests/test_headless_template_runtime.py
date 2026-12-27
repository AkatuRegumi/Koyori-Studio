from automation_studio.runtime_plan.headless_template_runtime import (
    GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
    build_gated_headless_template_runtime_smoke,
    check_gated_headless_template_runtime_payload,
)
from automation_studio.runtime_plan.headless_template_probe import (
    HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
    HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
)


def test_gated_headless_template_runtime_smoke(tmp_path):
    payload = build_gated_headless_template_runtime_smoke(output_dir=tmp_path)
    assert payload["contract"] == GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING
    assert payload["ok"] is True
    assert payload["matched"] is True
    assert not check_gated_headless_template_runtime_payload(payload)
    assert payload["routing"]["routing_enabled"] is True
    assert payload["recognition"]["metadata"]["headless_runtime_route"] is True
    assert payload["recognition"]["metadata"]["headless_template_coordinate_guard"] == HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
    assert payload["recognition"]["metadata"]["coordinate_contract"] == HEADLESS_TEMPLATE_COORDINATE_CONTRACT
    assert payload["recognition"]["metadata"]["region_offset"]
    assert payload["recognition"]["metadata"]["frame_size"]
    assert payload["recognition"]["metadata"]["template_size"]
