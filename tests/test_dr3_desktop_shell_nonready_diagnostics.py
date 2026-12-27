from automation_studio.koyori_desktop_shell import _dr3_mapping_not_ready_summary


def test_dr3_nonready_summary_surfaces_mapping_diagnostics_compactly() -> None:
    result = {
        "reason": "DR3_PRIMITIVE_MAPPING_NOT_READY",
        "primitive_mapping": {
            "mapped_count": 0,
            "ambiguous_count": 1,
            "unmapped_count": 0,
            "mappings": [
                {
                    "requirement_id": "primitive.requirement.1",
                    "mapping_status": "ambiguous",
                    "diagnostics": ["DR2_HD_KEYBOARD_CONTROL_VARIANCE_REQUIRES_HUMAN_SELECTION"],
                }
            ],
        },
    }
    summary = _dr3_mapping_not_ready_summary(result)
    assert "DR3_PRIMITIVE_MAPPING_NOT_READY" in summary
    assert "mapped=0" in summary
    assert "ambiguous=1" in summary
    assert "unmapped=0" in summary
    assert "DR2_HD_KEYBOARD_CONTROL_VARIANCE_REQUIRES_HUMAN_SELECTION" in summary


def test_dr3_nonready_summary_tolerates_missing_mapping_payload() -> None:
    assert _dr3_mapping_not_ready_summary({"reason": "DR3_PRIMITIVE_MAPPING_NOT_READY"}) == "DR3_PRIMITIVE_MAPPING_NOT_READY"
