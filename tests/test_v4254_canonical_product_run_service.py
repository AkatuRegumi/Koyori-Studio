from __future__ import annotations

import pytest

from automation_studio.canonical_product_run_service_v4254 import (
    _architecture_case,
    _caller_control_and_callback_case,
    _canonical_success_case,
    _capture_model_identity_case,
    _compile_failure_case,
    _direct_product_host_identity_case,
    _materialization_failure_case,
    run_v4254_focused_matrix,
    validate_v4254_report,
)


@pytest.mark.parametrize(
    "case",
    [
        _canonical_success_case,
        _capture_model_identity_case,
        _direct_product_host_identity_case,
        _compile_failure_case,
        _materialization_failure_case,
        _caller_control_and_callback_case,
        _architecture_case,
    ],
)
def test_v4254_product_matrix_case(case):
    result = case()
    assert result["ok"], result


def test_v4254_report_contract():
    report = run_v4254_focused_matrix()
    valid, errors = validate_v4254_report(report)
    assert valid, errors
    assert report["scenario_count"] == 7
    assert report["passed_scenario_count"] == 7
    assert report["canonical_product_run_service"] is True
    assert report["single_pre_materialization_run_identity"] is True
    assert report["unified_runtime_event_result_receipt_identity"] is True
    assert report["qt_route"] is False
    assert report["second_runner"] is False
