from __future__ import annotations

from automation_studio.runtime_plan.controlled_real_input import (
    CONTROLLED_CONFIRMATION_PHRASE,
    build_controlled_real_input_prototype,
    check_controlled_real_input_prototype,
    dispatch_controlled_real_click,
    evaluate_controlled_real_click,
)


def _request() -> dict:
    payload = build_controlled_real_input_prototype(case_filter="authorized_simulated")
    return dict(payload["cases"][0]["request"])


def test_controlled_real_input_matrix_is_safe_and_complete() -> None:
    payload = build_controlled_real_input_prototype()
    assert payload["ok"] is True
    assert check_controlled_real_input_prototype(payload) == []
    assert payload["case_count"] == 20
    assert payload["authorized_count"] == 2
    assert payload["simulated_dispatch_count"] == 2
    assert payload["real_dispatch_count"] == 0
    assert payload["real_input_dispatched"] is False


def test_rejected_request_never_calls_dispatcher() -> None:
    calls: list[dict] = []
    request = _request()
    request["event_fresh"] = False

    decision = dispatch_controlled_real_click(request, lambda payload: calls.append(payload) or {"ok": True, "dry_run": False})

    assert decision["authorization_granted"] is False
    assert decision["rejection_reason"] == "event_stale_or_expired"
    assert decision["dispatcher_call_count"] == 0
    assert calls == []


def test_injected_real_dispatch_is_called_once_after_all_gates() -> None:
    calls: list[dict] = []
    request = _request()
    request["execution_mode"] = "real"

    def fake_real_dispatch(payload: dict) -> dict:
        calls.append(payload)
        return {"ok": True, "dry_run": False, "backend": "test-real", "resolved_xy": {"x": payload["x"], "y": payload["y"]}}

    decision = dispatch_controlled_real_click(request, fake_real_dispatch)

    assert decision["authorization_granted"] is True
    assert decision["dispatcher_call_count"] == 1
    assert decision["dispatch_count_after"] == 1
    assert decision["real_input_dispatched"] is True
    assert decision["simulated_dispatch"] is False
    assert len(calls) == 1
    assert calls[0]["button"] == "left"
    assert calls[0]["x"] == 370
    assert calls[0]["y"] == 272


def test_confirmation_phrase_and_one_shot_budget_are_mandatory() -> None:
    request = _request()
    assert request["confirmation_phrase"] == CONTROLLED_CONFIRMATION_PHRASE
    request["confirmation_phrase"] = "WRONG"
    decision = evaluate_controlled_real_click(request)
    assert decision["authorization_granted"] is False
    assert decision["rejection_reason"] == "controlled_real_input_confirmation_phrase_mismatch"

    request = _request()
    request["dispatch_count_before"] = 1
    decision = evaluate_controlled_real_click(request)
    assert decision["authorization_granted"] is False
    assert decision["rejection_reason"] == "controlled_real_input_dispatch_budget_exhausted"


def test_strict_foreground_activation_failure_aborts_before_pyautogui() -> None:
    from automation_studio.services.input_service import BoundForegroundPyAutoGuiInputBackend, InputRequest

    class FailingActivationBackend(BoundForegroundPyAutoGuiInputBackend):
        def _activate_window(self, hwnd, metadata):
            metadata["foreground_activation"] = {"hwnd": hwnd, "ok": False, "method": "test"}
            return False, "test activation rejected"

    backend = FailingActivationBackend()
    result = backend.execute(
        InputRequest(
            action="mouse_click",
            backend="bound_foreground_pyautogui",
            x=370,
            y=272,
            button="left",
            coordinate_space="screen",
            hwnd=424242,
            metadata={"require_foreground_activation": True},
        )
    )
    assert result.ok is False
    assert result.foreground_activated is False
    assert result.error.startswith("foreground_activation_required:")
    assert "strict foreground activation gate rejected dispatch" in result.fallback_chain


def test_direct_template_recognition_route_is_authorized_when_fresh() -> None:
    payload = build_controlled_real_input_prototype(case_filter="authorized_direct_template_simulated")
    decision = payload["cases"][0]["decision"]
    assert decision["authorization_granted"] is True
    assert decision["route_kind"] == "direct_template_recognition"
    assert decision["dispatcher_call_count"] == 1
    assert decision["simulated_dispatch"] is True


def test_unsupported_route_reason_is_not_masked_by_missing_snapshot() -> None:
    request = _request()
    request.update({
        "route_kind": "unsupported",
        "action_target_source_kind": "manual_point",
        "bound_window_generation_match": False,
    })
    decision = evaluate_controlled_real_click(request)
    assert decision["authorization_granted"] is False
    assert decision["rejection_reason"] == "controlled_real_input_route_not_eligible"
