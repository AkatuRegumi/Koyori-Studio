from __future__ import annotations

from automation_studio.guarded_game_pilot import (
    GUARDED_GAME_PILOT_CONFIRMATION,
    GUARDED_GAME_PILOT_CONTRACT,
    GUARDED_GAME_PILOT_DEFAULT_ON,
    GUARDED_GAME_PILOT_RUNTIME_INTEGRATION,
    GUARDED_GAME_PILOT_SELF_TEST_REAL_INPUT,
    GUARDED_GAME_PILOT_UNATTENDED_AUTOMATION,
    make_guarded_game_pilot_request,
    run_guarded_game_pilot_self_test,
    validate_guarded_game_pilot,
)


def test_guarded_game_pilot_self_test_contract() -> None:
    report = run_guarded_game_pilot_self_test()
    assert report.ok is True
    assert validate_guarded_game_pilot(report) == []
    payload = report.to_dict()
    assert payload["contract"] == GUARDED_GAME_PILOT_CONTRACT
    assert payload["scenario_count"] == 14
    assert payload["passed_count"] == 14
    assert payload["real_input_dispatched"] is False
    assert payload["temporary_state_empty"] is True


def test_guarded_game_pilot_defaults_are_fail_closed() -> None:
    request = make_guarded_game_pilot_request()
    assert request["pilot_enabled"] is False
    assert request["project_opt_in"] is False
    assert request["manually_supervised"] is False
    assert request["unattended_automation_enabled"] is False
    assert request["confirmation_phrase"] == ""
    assert GUARDED_GAME_PILOT_CONFIRMATION not in request.values()
    assert GUARDED_GAME_PILOT_DEFAULT_ON is False
    assert GUARDED_GAME_PILOT_UNATTENDED_AUTOMATION is False
    assert GUARDED_GAME_PILOT_RUNTIME_INTEGRATION is False
    assert GUARDED_GAME_PILOT_SELF_TEST_REAL_INPUT is False
