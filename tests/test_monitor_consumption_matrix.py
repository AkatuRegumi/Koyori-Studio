from automation_studio.monitor_consumption_matrix import (
    MONITOR_CONSUMPTION_MATRIX_CONTRACT,
    build_monitor_consumption_safety_matrix,
    check_monitor_consumption_safety_matrix,
)


def test_monitor_poll_wait_consumption_safety_matrix():
    payload = build_monitor_consumption_safety_matrix()
    assert payload["contract"] == MONITOR_CONSUMPTION_MATRIX_CONTRACT
    assert payload["case_count"] == 8
    assert payload["poll_case_count"] == 4
    assert payload["wait_case_count"] == 4
    assert payload["accepted_count"] == 2
    assert payload["rejected_count"] == 6
    assert payload["safe_no_action_target"] is True
    assert payload["safe_no_input"] is True
    assert payload["real_input"] is False
    assert check_monitor_consumption_safety_matrix(payload) == []

    cases = {(item["monitor_kind"], item["case"]): item for item in payload["cases"]}
    assert cases[("poll", "fresh")]["terminal_reason"] == "event_consumed"
    assert cases[("poll", "empty")]["terminal_reason"] == "watcher_event_not_found"
    assert cases[("poll", "stale")]["terminal_reason"] == "event_stale_or_expired"
    assert cases[("poll", "scope_mismatch")]["terminal_reason"] == "scope_mismatch"
    assert cases[("wait", "fresh")]["terminal_reason"] == "event_consumed"
    assert cases[("wait", "empty")]["terminal_reason"] == "monitor_wait_timeout"
    assert cases[("wait", "empty")]["wait_attempted"] is True
    assert cases[("wait", "stale")]["wait_attempted"] is False
    assert cases[("wait", "scope_mismatch")]["wait_attempted"] is False
