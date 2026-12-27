from automation_studio.runtime_plan.headless_template_parity import (
    COORDINATE_CONTRACT,
    HEADLESS_TEMPLATE_PARITY_SCHEMA,
    build_headless_template_parity_guard,
    check_headless_template_parity_payload,
)
from automation_studio.runtime_plan.headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD


def test_headless_template_coordinate_parity_guard(tmp_path):
    payload = build_headless_template_parity_guard(output_dir=tmp_path)
    assert payload["schema_version"] == HEADLESS_TEMPLATE_PARITY_SCHEMA
    assert payload["guard"] == HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
    assert payload["coordinate_contract"] == COORDINATE_CONTRACT
    assert payload["ok"] is True
    assert payload["matched"] is True
    assert not check_headless_template_parity_payload(payload)
    expected = payload["expected"]
    recognition = payload["recognition"]
    assert recognition["center"] == expected["screen_center"]
    assert recognition["box"]["left"] == expected["screen_box"]["left"]
    assert recognition["box"]["top"] == expected["screen_box"]["top"]
    assert recognition["box"]["frame_offset_x"] == expected["frame_offset_x"]
    assert recognition["box"]["frame_offset_y"] == expected["frame_offset_y"]
    assert recognition["metadata"]["coordinate_contract"] == COORDINATE_CONTRACT
    assert recognition["metadata"]["headless_template_coordinate_guard"] == HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
    assert (tmp_path / "headless_template_parity.json").exists()
    assert (tmp_path / "headless_template_parity.txt").exists()
