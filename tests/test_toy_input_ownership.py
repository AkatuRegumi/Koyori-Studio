from __future__ import annotations

from pathlib import Path

from automation_studio.toy_input_ownership import (
    TOY_INPUT_OWNERSHIP_CONTRACT,
    TOY_INPUT_OWNERSHIP_SCHEMA,
    render_toy_input_ownership,
    run_toy_input_ownership_matrix,
    validate_toy_input_ownership,
    write_toy_input_ownership,
)


def test_toy_input_ownership_matrix_contract() -> None:
    payload = run_toy_input_ownership_matrix()
    valid, errors = validate_toy_input_ownership(payload)
    assert valid, errors
    assert payload["schema_version"] == TOY_INPUT_OWNERSHIP_SCHEMA
    assert payload["contract"] == TOY_INPUT_OWNERSHIP_CONTRACT
    assert payload["ok"] is True
    assert payload["real_input"] is False
    assert payload["continuous_real_input"] is False
    assert payload["ordinary_runner_integration"] is False
    assert payload["game_window_required"] is False
    assert payload["single_owner_exclusive"] is True
    assert payload["conflicting_key_state_rejected"] is True
    assert payload["stop_releases_input"] is True
    assert payload["cancel_releases_input"] is True
    assert payload["timeout_releases_input"] is True
    assert payload["controller_failure_releases_input"] is True
    assert payload["emergency_release_all"] is True
    assert payload["stale_actual_key_reconciled"] is True
    assert payload["all_inputs_released"] is True
    assert payload["behavior_trace_records_owner"] is True
    assert payload["behavior_trace_records_release_reason"] is True
    assert payload["passed_scenario_count"] == payload["scenario_count"]


def test_toy_input_ownership_render_and_write(tmp_path: Path) -> None:
    payload = run_toy_input_ownership_matrix()
    text = render_toy_input_ownership(payload)
    assert "Toy InputOwnership Foundation" in text
    assert "single owner exclusive: True" in text
    assert "emergency release all: True" in text
    json_path, text_path = write_toy_input_ownership(payload, tmp_path)
    assert json_path.is_file()
    assert text_path.is_file()
    assert "toy_input_ownership_report_v0_1" in json_path.read_text(encoding="utf-8")
    assert "Toy InputOwnership Foundation" in text_path.read_text(encoding="utf-8")
