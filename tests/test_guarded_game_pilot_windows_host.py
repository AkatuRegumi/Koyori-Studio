from __future__ import annotations

from pathlib import Path

from automation_studio.guarded_game_pilot_windows_host import (
    WINDOWS_HOST_PILOT_CONTRACT,
    WINDOWS_HOST_PILOT_DEFAULT_ON,
    WINDOWS_HOST_PILOT_LIVE_CONFIRMATION,
    WINDOWS_HOST_PILOT_LIVE_INPUT_DEFAULT,
    WINDOWS_HOST_PILOT_RUNTIME_INTEGRATION,
    WINDOWS_HOST_PILOT_UNATTENDED,
    make_guarded_game_pilot_windows_host_request,
    run_guarded_game_pilot_windows_host_self_test,
    validate_guarded_game_pilot_windows_host,
)


def test_windows_host_pilot_self_test_contract() -> None:
    report = run_guarded_game_pilot_windows_host_self_test()
    assert report.ok is True
    assert validate_guarded_game_pilot_windows_host(report) == []
    payload = report.to_dict()
    assert payload["contract"] == WINDOWS_HOST_PILOT_CONTRACT
    assert payload["scenario_count"] == 14
    assert payload["passed_count"] == 14
    assert payload["real_input_dispatched"] is False
    assert payload["live_trial_attempted"] is False
    assert payload["boundaries"]["self_test_real_input"] is False


def test_windows_host_pilot_defaults_are_fail_closed_and_freshness_is_bounded() -> None:
    request = make_guarded_game_pilot_windows_host_request()
    assert request["host_integration_enabled"] is False
    assert request["project_opt_in"] is False
    assert request["manually_supervised"] is False
    assert request["live_input_enabled"] is False
    assert request["live_confirmation_phrase"] == ""
    assert WINDOWS_HOST_PILOT_LIVE_CONFIRMATION not in request.values()
    assert request["event_ttl_ms"] == 3000
    assert request["max_event_age_ms"] == 1500
    assert request["claim_lease_ms"] == 2500
    assert WINDOWS_HOST_PILOT_DEFAULT_ON is False
    assert WINDOWS_HOST_PILOT_LIVE_INPUT_DEFAULT is False
    assert WINDOWS_HOST_PILOT_RUNTIME_INTEGRATION is False
    assert WINDOWS_HOST_PILOT_UNATTENDED is False


def test_windows_host_pilot_self_test_has_no_hardcoded_posix_tmp_path() -> None:
    source = Path("automation_studio/guarded_game_pilot_windows_host.py").read_text(encoding="utf-8")
    assert 'Path("/tmp/' not in source
    assert "tempfile.TemporaryDirectory" in source
