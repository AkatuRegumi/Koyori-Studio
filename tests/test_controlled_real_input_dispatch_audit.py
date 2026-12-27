from pathlib import Path

from automation_studio.run_reports import build_run_summary, render_run_summary_text
from automation_studio.runtime_plan.controlled_real_input_audit import (
    build_controlled_real_input_dispatch_audit,
    check_controlled_real_input_dispatch_audit,
    classify_controlled_real_input_dispatch,
)
from automation_studio.runtime_plan.runner import RuntimeRunResult, RuntimeTraceEvent


def test_dispatch_audit_matrix_covers_success_failure_abort_and_rejection() -> None:
    payload = build_controlled_real_input_dispatch_audit()
    assert payload["ok"] is True
    assert check_controlled_real_input_dispatch_audit(payload) == []
    assert payload["case_count"] == 7
    assert payload["outcome_counts"] == {
        "real_dispatch_succeeded": 1,
        "simulated_dispatch": 1,
        "foreground_activation_failed": 1,
        "dispatch_failed": 1,
        "aborted_before_dispatch": 1,
        "authorization_rejected": 2,
    }
    assert payload["real_dispatch_performed_by_cli"] is False


def test_foreground_failure_is_not_misreported_as_authorization_rejection() -> None:
    decision = {
        "authorization_granted": False,
        "eligible": False,
        "dispatcher_called": True,
        "dispatcher_call_count": 1,
        "dispatch_count_before": 0,
        "dispatch_count_after": 1,
        "rejection_reason": "foreground_activation_required: SetForegroundWindow returned false",
        "route_kind": "direct_template_recognition",
    }
    result = {
        "ok": False,
        "dry_run": False,
        "backend": "bound_foreground_pyautogui",
        "error": "foreground_activation_required: SetForegroundWindow returned false",
        "activation_result": {"ok": False},
    }
    audit = classify_controlled_real_input_dispatch(decision, result, node_id="click_target")
    assert audit["outcome"] == "foreground_activation_failed"
    assert audit["dispatch_budget_consumed"] is True
    assert audit["real_input_dispatched"] is False


def test_run_summary_surfaces_dispatch_audit_and_failure_suggestion() -> None:
    audit = {
        "schema_version": "controlled_real_input_dispatch_audit_v0_1",
        "contract": "controlled_real_input_dispatch_audit_abort_failure_contract_v0_1",
        "node_id": "click_target",
        "route_kind": "direct_template_recognition",
        "outcome": "foreground_activation_failed",
        "terminal_reason": "foreground_activation_required",
        "dispatch_count_before": 0,
        "dispatch_count_after": 1,
        "dispatch_budget_consumed": True,
        "real_input_dispatched": False,
        "resolved_xy": {"x": 489, "y": 805},
    }
    result = RuntimeRunResult(
        ok=False,
        visited=["click_target"],
        trace=[RuntimeTraceEvent("click_target", "click_target", "failure", "foreground activation failed")],
        error="node outcome failure at click_target",
        input_results={
            "click_target": {
                "schema_version": "input_result_v0",
                "ok": False,
                "action": "mouse_click",
                "backend": "bound_foreground_pyautogui",
                "dry_run": False,
                "metadata": {"controlled_real_input_dispatch_audit": audit},
            }
        },
    )
    summary = build_run_summary(result, project_path="examples/test.json")
    assert summary["controlled_real_input_dispatch_audit_count"] == 1
    assert summary["controlled_real_input_dispatch_failure_count"] == 1
    assert summary["last_controlled_real_input_dispatch_audit"]["outcome"] == "foreground_activation_failed"
    text = render_run_summary_text(summary)
    assert "Controlled Real-input Dispatch Audit" in text
    assert "foreground_activation_failed" in text


def test_qt_runtime_no_longer_owns_historical_dispatch_audit_or_abort_flag() -> None:
    source = Path("automation_studio/ui_qt/main_window.py").read_text(encoding="utf-8")
    assert "classify_controlled_real_input_dispatch" not in source
    assert 'result.metadata["controlled_real_input_dispatch_audit"] = audit' not in source
    assert "_controlled_real_input_abort_requested" not in source
    assert "_execute_runtime_input_action" not in source
    assert "reserve_canonical_application_run" in source
