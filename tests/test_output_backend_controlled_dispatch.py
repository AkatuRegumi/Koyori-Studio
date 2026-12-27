from __future__ import annotations

from pathlib import Path

from automation_studio.output_backend_controlled_dispatch import (
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION,
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT,
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_DEFAULT_ON,
    REAL_ALLOWLIST,
    SIMULATED_ALLOWLIST,
    dispatch_output_backend_candidate,
    evaluate_output_backend_controlled_dispatch,
    make_output_backend_controlled_dispatch_request,
    render_output_backend_controlled_dispatch,
    run_output_backend_controlled_dispatch_self_test,
    validate_output_backend_controlled_dispatch,
    write_output_backend_controlled_dispatch,
)
from automation_studio.runtime_plan.controlled_real_input import CONTROLLED_REAL_INPUT_CONTRACT


def _auth() -> dict:
    return {
        "contract": CONTROLLED_REAL_INPUT_CONTRACT,
        "eligible": True,
        "authorization_granted": True,
        "requested_backend": "bound_foreground_pyautogui",
        "requested_action": "mouse_click",
    }


def _ready(*, backend: str = "dry_run", action: str = "mouse_click", mode: str = "simulated") -> dict:
    req = make_output_backend_controlled_dispatch_request(
        backend_id=backend,
        action=action,
        execution_mode=mode,
        authorization=_auth() if mode == "real" else {},
    )
    req.update(
        {
            "candidate_enabled": True,
            "project_opt_in": True,
            "dispatch_armed": True,
            "confirmation_phrase": OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION,
            "real_input_enabled": mode == "real",
        }
    )
    return req


def _dispatcher(payload: dict) -> dict:
    return {
        "ok": True,
        "backend": payload["backend"],
        "action": payload["action"],
        "dry_run": payload["execution_mode"] != "real",
        "simulated_transport": payload["execution_mode"] == "real",
    }


def test_contract_is_default_off_and_narrowly_allowlisted() -> None:
    assert OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT == "output_backend_controlled_dispatch_candidate_v0_1"
    assert OUTPUT_BACKEND_CONTROLLED_DISPATCH_DEFAULT_ON is False
    assert SIMULATED_ALLOWLIST == frozenset({("dry_run", "mouse_click"), ("dry_run", "key_press")})
    assert REAL_ALLOWLIST == frozenset({("bound_foreground_pyautogui", "mouse_click")})


def test_default_request_is_rejected_before_dispatch() -> None:
    calls: list[dict] = []
    decision = dispatch_output_backend_candidate(
        make_output_backend_controlled_dispatch_request(),
        lambda payload: calls.append(payload) or _dispatcher(payload),
    )
    assert decision["eligible"] is False
    assert decision["rejection_reason"] == "output_dispatch_candidate_not_enabled"
    assert calls == []


def test_dry_run_click_dispatches_once_without_real_input() -> None:
    calls: list[dict] = []
    decision = dispatch_output_backend_candidate(_ready(), lambda payload: calls.append(payload) or _dispatcher(payload))
    assert decision["outcome"] == "simulated_dispatch"
    assert decision["dispatcher_call_count"] == 1
    assert decision["dispatch_count_after"] == 1
    assert decision["real_input_dispatched"] is False
    assert len(calls) == 1


def test_real_candidate_requires_existing_authorization_and_allowlisted_route() -> None:
    missing = _ready(backend="bound_foreground_pyautogui", mode="real")
    missing["authorization"] = {}
    decision = evaluate_output_backend_controlled_dispatch(missing)
    assert decision["eligible"] is False
    assert decision["rejection_reason"] == "output_authorization_missing"

    wrong = _ready(backend="foreground_pyautogui", mode="real")
    wrong["authorization"] = {**_auth(), "requested_backend": "foreground_pyautogui"}
    decision = evaluate_output_backend_controlled_dispatch(wrong)
    assert decision["eligible"] is False
    assert decision["rejection_reason"] == "output_dispatch_route_not_allowlisted"


def test_real_candidate_selftest_transport_never_claims_real_input() -> None:
    decision = dispatch_output_backend_candidate(
        _ready(backend="bound_foreground_pyautogui", mode="real"),
        _dispatcher,
    )
    assert decision["outcome"] == "simulated_dispatch"
    assert decision["dispatcher_called"] is True
    assert decision["real_input_dispatched"] is False


def test_run_stop_is_rechecked_after_preflight() -> None:
    calls: list[dict] = []
    decision = dispatch_output_backend_candidate(
        _ready(),
        lambda payload: calls.append(payload) or _dispatcher(payload),
        state_probe=lambda: "stopping",
    )
    assert decision["outcome"] == "aborted_before_dispatch"
    assert decision["terminal_reason"] == "output_dispatch_run_stopped_after_preflight"
    assert decision["dispatcher_called"] is False
    assert calls == []


def test_emergency_stop_is_rechecked_after_preflight() -> None:
    decision = dispatch_output_backend_candidate(
        _ready(),
        _dispatcher,
        state_probe=lambda: {"state": "running", "emergency_stop_requested": True},
    )
    assert decision["outcome"] == "aborted_before_dispatch"
    assert decision["terminal_reason"] == "output_dispatch_emergency_stop_requested_after_preflight"
    assert decision["dispatcher_called"] is False


def test_dispatcher_exception_and_result_mismatch_are_isolated() -> None:
    def boom(_: dict) -> dict:
        raise RuntimeError("boom")

    exploded = dispatch_output_backend_candidate(_ready(), boom)
    assert exploded["outcome"] == "dispatch_failed"
    assert exploded["rejection_reason"] == "output_dispatch_dispatcher_exception"
    assert exploded["dispatcher_call_count"] == 1

    mismatch = dispatch_output_backend_candidate(
        _ready(),
        lambda payload: {"ok": True, "backend": "other", "action": payload["action"], "dry_run": True},
    )
    assert mismatch["outcome"] == "dispatch_failed"
    assert mismatch["rejection_reason"] == "output_dispatch_result_backend_mismatch"
    assert mismatch["real_input_dispatched"] is False


def test_self_test_report_and_writers(tmp_path: Path) -> None:
    report = run_output_backend_controlled_dispatch_self_test()
    assert report.ok is True
    assert len(report.scenarios) >= 16
    assert validate_output_backend_controlled_dispatch(report) == []
    text = render_output_backend_controlled_dispatch(report)
    assert "Real input performed by self-test: False" in text
    json_path, text_path = write_output_backend_controlled_dispatch(report, tmp_path)
    assert json_path.is_file()
    assert text_path.is_file()
