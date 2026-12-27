from __future__ import annotations

from automation_studio.runtime_plan.real_input_authorization import (
    REAL_INPUT_AUTHORIZATION_CONTRACT,
    REAL_INPUT_AUTHORIZATION_GATE,
    build_real_input_authorization_preflight,
    check_real_input_authorization_preflight,
    evaluate_real_input_authorization,
)


def test_real_input_authorization_matrix_is_safe_and_deterministic():
    payload = build_real_input_authorization_preflight()
    assert payload["contract"] == REAL_INPUT_AUTHORIZATION_CONTRACT
    assert payload["gate_contract"] == REAL_INPUT_AUTHORIZATION_GATE
    assert payload["ok"] is True
    assert payload["eligible_count"] == 1
    assert payload["real_input"] is False
    assert payload["execution_enabled"] is False
    assert payload["real_input_dispatched"] is False
    assert check_real_input_authorization_preflight(payload) == []
    cases = {item["case"]: item for item in payload["cases"]}
    assert cases["authorized_ready"]["decision"]["eligible"] is True
    assert cases["authorized_ready"]["decision"]["execution_enabled"] is False
    for name, item in cases.items():
        if name == "authorized_ready":
            continue
        assert item["decision"]["eligible"] is False
        assert item["decision"]["rejection_reason"]
        assert item["decision"]["real_input_dispatched"] is False


def test_real_input_authorization_reason_priority():
    decision = evaluate_real_input_authorization({
        "action": "mouse_click",
        "source_op": "click_target",
        "backend": "bound_foreground_pyautogui",
        "real_input_enabled": True,
        "ui_checkbox_confirmed": False,
        "second_confirmation_confirmed": False,
    })
    assert decision["eligible"] is False
    assert decision["rejection_reason"] == "real_input_checkbox_not_confirmed"
    assert decision["execution_enabled"] is False
    assert decision["real_input_dispatched"] is False


def test_real_input_authorized_ready_backend_capabilities_are_audited():
    payload = build_real_input_authorization_preflight(case_filter="authorized_ready")
    decision = payload["cases"][0]["decision"]
    caps = decision["backend_capabilities"]
    assert decision["eligible"] is True
    assert caps["backend_id"] == "bound_foreground_pyautogui"
    assert caps["dry_run"] is False
    assert caps["supports_mouse"] is True
    assert caps["supports_window_handle"] is True
    assert caps["requires_foreground"] is True
