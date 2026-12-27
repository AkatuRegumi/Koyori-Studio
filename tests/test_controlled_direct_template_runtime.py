from __future__ import annotations

from pathlib import Path

from automation_studio.runtime_plan.controlled_real_input import (
    build_controlled_real_input_prototype,
    evaluate_controlled_real_click,
)


def _direct_request() -> dict:
    payload = build_controlled_real_input_prototype(case_filter="authorized_direct_template_simulated")
    return dict(payload["cases"][0]["request"])


def test_direct_template_gate_accepts_fresh_bound_recognition() -> None:
    decision = evaluate_controlled_real_click(_direct_request())
    assert decision["authorization_granted"] is True
    assert decision["route_kind"] == "direct_template_recognition"
    assert decision["direct_recognition"]["kind"] == "template_match"
    assert decision["direct_recognition"]["matched"] is True
    assert decision["direct_recognition"]["fresh"] is True


def test_direct_template_gate_rejects_stale_recognition() -> None:
    request = _direct_request()
    request["direct_recognition_fresh"] = False
    request["event_fresh"] = False
    decision = evaluate_controlled_real_click(request)
    assert decision["authorization_granted"] is False
    assert decision["rejection_reason"] in {
        "event_stale_or_expired",
        "controlled_real_input_direct_recognition_stale",
    }


def test_historical_direct_template_gate_is_not_a_qt_product_dependency() -> None:
    text = Path("automation_studio/ui_qt/main_window.py").read_text(encoding="utf-8")
    assert "controlled_real_input_session_opt_in" not in text
    assert "evaluate_controlled_real_click" not in text
    assert "run_input_runtime_plan" not in text
