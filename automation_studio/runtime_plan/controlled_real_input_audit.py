from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .controlled_real_input import (
    _base_request,
    dispatch_controlled_real_click,
)

CONTROLLED_REAL_INPUT_AUDIT_SCHEMA = "controlled_real_input_dispatch_audit_report_v0_1"
CONTROLLED_REAL_INPUT_AUDIT_CONTRACT = "controlled_real_input_dispatch_audit_abort_failure_contract_v0_1"
CONTROLLED_REAL_INPUT_AUDIT_ITEM = "controlled_real_input_dispatch_audit_v0_1"
CONTROLLED_REAL_INPUT_AUDIT_JSON = "controlled_real_input_dispatch_audit.json"
CONTROLLED_REAL_INPUT_AUDIT_TXT = "controlled_real_input_dispatch_audit.txt"


def classify_controlled_real_input_dispatch(
    decision: dict[str, Any] | None,
    dispatch_result: dict[str, Any] | None = None,
    *,
    node_id: str = "",
    run_id: str = "",
) -> dict[str, Any]:
    """Build a compact, stable audit record for one controlled click attempt.

    The classifier is intentionally independent from Qt and PyAutoGUI.  Runtime
    code can attach the returned item to InputResult metadata; reports and tests
    can then explain whether a click was rejected, aborted, attempted, failed,
    simulated, or really dispatched.
    """
    decision = deepcopy(decision or {})
    result = deepcopy(dispatch_result or decision.get("dispatch_result") or {})
    rejection_reason = str(decision.get("rejection_reason", "") or "")
    dispatcher_called = bool(decision.get("dispatcher_called", False))
    dispatch_count_before = int(decision.get("dispatch_count_before", 0) or 0)
    dispatch_count_after = int(decision.get("dispatch_count_after", dispatch_count_before) or dispatch_count_before)
    budget_consumed = dispatch_count_after > dispatch_count_before
    ok = bool(result.get("ok", False))
    dry_run = bool(result.get("dry_run", True))
    error = str(result.get("error", "") or "")
    activation = result.get("activation_result") if isinstance(result.get("activation_result"), dict) else {}
    metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    if not activation and isinstance(metadata.get("foreground_activation"), dict):
        activation = dict(metadata.get("foreground_activation") or {})

    abort_reasons = {
        "controlled_real_input_run_not_running",
        "controlled_real_input_abort_requested",
        "controlled_real_input_stop_requested",
        "controlled_real_input_cancel_requested",
    }
    if rejection_reason in abort_reasons and not dispatcher_called:
        outcome = "aborted_before_dispatch"
        terminal_reason = rejection_reason
    elif dispatcher_called and (
        error.startswith("foreground_activation_required")
        or (activation and not bool(activation.get("ok", False)) and not ok)
    ):
        outcome = "foreground_activation_failed"
        terminal_reason = error or "foreground_activation_required"
    elif dispatcher_called and not ok:
        outcome = "dispatch_failed"
        terminal_reason = error or rejection_reason or "controlled_real_input_dispatch_failed"
    elif dispatcher_called and ok and dry_run:
        outcome = "simulated_dispatch"
        terminal_reason = "simulated_dispatch_completed"
    elif dispatcher_called and ok and not dry_run:
        outcome = "real_dispatch_succeeded"
        terminal_reason = "real_input_dispatched"
    elif not bool(decision.get("authorization_granted", decision.get("eligible", False))):
        outcome = "authorization_rejected"
        terminal_reason = rejection_reason or "controlled_real_input_rejected"
    else:
        outcome = "not_dispatched"
        terminal_reason = rejection_reason or "controlled_real_input_dispatch_not_called"

    real_dispatched = bool(decision.get("real_input_dispatched", False) or (ok and dispatcher_called and not dry_run))
    simulated = bool(decision.get("simulated_dispatch", False) or (ok and dispatcher_called and dry_run))
    return {
        "schema_version": CONTROLLED_REAL_INPUT_AUDIT_ITEM,
        "contract": CONTROLLED_REAL_INPUT_AUDIT_CONTRACT,
        "node_id": str(node_id or ""),
        "run_id": str(run_id or ""),
        "route_kind": str(decision.get("route_kind", "") or ""),
        "outcome": outcome,
        "terminal_reason": terminal_reason,
        "authorization_granted": bool(decision.get("authorization_granted", False)),
        "execution_enabled": bool(decision.get("execution_enabled", False)),
        "dispatcher_called": dispatcher_called,
        "dispatcher_call_count": int(decision.get("dispatcher_call_count", 0) or 0),
        "dispatch_count_before": dispatch_count_before,
        "dispatch_count_after": dispatch_count_after,
        "dispatch_budget_consumed": budget_consumed,
        "simulated_dispatch": simulated,
        "real_input_dispatched": real_dispatched,
        "ok": ok,
        "dry_run": dry_run,
        "backend": str(result.get("backend", decision.get("requested_backend", "")) or ""),
        "action": str(result.get("action", decision.get("requested_action", "")) or ""),
        "button": str(result.get("button", decision.get("button", "")) or ""),
        "resolved_xy": deepcopy(result.get("resolved_xy") or decision.get("target") or {}),
        "foreground_activated": bool(result.get("foreground_activated", False)),
        "activation_result": deepcopy(activation),
        "error": error,
        "rejection_reason": rejection_reason,
        "safe_no_real_input": not real_dispatched,
    }


def _dispatcher_result(*, ok: bool, dry_run: bool, error: str = "", foreground: bool = True) -> dict[str, Any]:
    return {
        "schema_version": "input_result_v0",
        "ok": bool(ok),
        "backend": "bound_foreground_pyautogui",
        "action": "mouse_click",
        "button": "left",
        "resolved_xy": {"x": 370, "y": 272},
        "coordinate_space": "screen",
        "dry_run": bool(dry_run),
        "real_input_enabled": bool(ok and not dry_run),
        "foreground_activated": bool(foreground),
        "activation_result": {"hwnd": 424242, "ok": bool(foreground), "method": "fake"},
        "error": str(error or ""),
    }


def _run_case(case: str) -> dict[str, Any]:
    request = _base_request()
    request["execution_mode"] = "real"
    calls: list[dict[str, Any]] = []

    if case == "real_dispatch_success":
        result_payload = _dispatcher_result(ok=True, dry_run=False)
    elif case == "simulated_dispatch":
        request["execution_mode"] = "simulated"
        result_payload = _dispatcher_result(ok=True, dry_run=True)
    elif case == "foreground_activation_failed":
        result_payload = _dispatcher_result(
            ok=False,
            dry_run=False,
            error="foreground_activation_required: SetForegroundWindow returned false",
            foreground=False,
        )
    elif case == "pyautogui_dispatch_failed":
        result_payload = _dispatcher_result(ok=False, dry_run=False, error="pyautogui_dispatch_failed: synthetic failure")
    elif case == "abort_before_dispatch":
        request["run_control_state"] = "stopping"
        result_payload = {}
    elif case == "authorization_rejected":
        request["event_fresh"] = False
        result_payload = {}
    elif case == "dispatch_budget_exhausted":
        request["dispatch_count_before"] = 1
        result_payload = {}
    else:  # pragma: no cover - guarded by CLI/tests
        raise ValueError(f"unknown case: {case}")

    def dispatcher(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(deepcopy(payload))
        return deepcopy(result_payload)

    decision = dispatch_controlled_real_click(request, dispatcher)
    audit = classify_controlled_real_input_dispatch(decision, decision.get("dispatch_result"), node_id="click_target", run_id="run_audit_demo")
    return {
        "case": case,
        "request": request,
        "decision": decision,
        "audit": audit,
        "dispatcher_observed_calls": len(calls),
    }


_CASES = (
    "real_dispatch_success",
    "simulated_dispatch",
    "foreground_activation_failed",
    "pyautogui_dispatch_failed",
    "abort_before_dispatch",
    "authorization_rejected",
    "dispatch_budget_exhausted",
)


def build_controlled_real_input_dispatch_audit(*, case_filter: str = "all") -> dict[str, Any]:
    selected = list(_CASES) if case_filter == "all" else [case_filter]
    cases = [_run_case(case) for case in selected]
    outcome_counts: dict[str, int] = {}
    for item in cases:
        outcome = str(item["audit"].get("outcome", "") or "")
        outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
    payload = {
        "schema_version": CONTROLLED_REAL_INPUT_AUDIT_SCHEMA,
        "contract": CONTROLLED_REAL_INPUT_AUDIT_CONTRACT,
        "case_count": len(cases),
        "cases": cases,
        "outcome_counts": outcome_counts,
        "real_dispatch_success_count": outcome_counts.get("real_dispatch_succeeded", 0),
        "simulated_dispatch_count": outcome_counts.get("simulated_dispatch", 0),
        "dispatch_failure_count": outcome_counts.get("dispatch_failed", 0) + outcome_counts.get("foreground_activation_failed", 0),
        "abort_count": outcome_counts.get("aborted_before_dispatch", 0),
        "rejection_count": outcome_counts.get("authorization_rejected", 0),
        "real_input": False,
        "real_dispatch_performed_by_cli": False,
    }
    payload["errors"] = check_controlled_real_input_dispatch_audit(payload)
    payload["ok"] = not payload["errors"]
    return payload


def check_controlled_real_input_dispatch_audit(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for item in payload.get("cases", []):
        case = str(item.get("case", "") or "")
        decision = item.get("decision") if isinstance(item.get("decision"), dict) else {}
        audit = item.get("audit") if isinstance(item.get("audit"), dict) else {}
        calls = int(item.get("dispatcher_observed_calls", 0) or 0)
        expected = {
            "real_dispatch_success": "real_dispatch_succeeded",
            "simulated_dispatch": "simulated_dispatch",
            "foreground_activation_failed": "foreground_activation_failed",
            "pyautogui_dispatch_failed": "dispatch_failed",
            "abort_before_dispatch": "aborted_before_dispatch",
            "authorization_rejected": "authorization_rejected",
            "dispatch_budget_exhausted": "authorization_rejected",
        }.get(case)
        if audit.get("outcome") != expected:
            errors.append(f"{case}: expected outcome={expected} got={audit.get('outcome')}")
        attempted = case in {"real_dispatch_success", "simulated_dispatch", "foreground_activation_failed", "pyautogui_dispatch_failed"}
        if calls != (1 if attempted else 0):
            errors.append(f"{case}: dispatcher calls={calls} expected={1 if attempted else 0}")
        if bool(audit.get("dispatch_budget_consumed")) != attempted:
            errors.append(f"{case}: dispatch budget consumption mismatch")
        if case == "real_dispatch_success" and not bool(audit.get("real_input_dispatched")):
            errors.append("real_dispatch_success: real_input_dispatched must be true")
        if case != "real_dispatch_success" and bool(audit.get("real_input_dispatched")):
            errors.append(f"{case}: real_input_dispatched must be false")
        if not attempted and int(decision.get("dispatch_count_after", 0) or 0) != int(decision.get("dispatch_count_before", 0) or 0):
            errors.append(f"{case}: rejected/aborted path consumed dispatch budget")
    if bool(payload.get("real_input", True)) or bool(payload.get("real_dispatch_performed_by_cli", True)):
        errors.append("audit CLI must never dispatch real input")
    return errors


def render_controlled_real_input_dispatch_audit(payload: dict[str, Any]) -> str:
    lines = [
        "Controlled Real-input Dispatch Audit / Abort / Failure Report",
        "=============================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('case_count')}",
        f"Outcome counts: {payload.get('outcome_counts')}",
        "Real input performed by CLI: False",
        "",
    ]
    for item in payload.get("cases", []):
        audit = item.get("audit") if isinstance(item.get("audit"), dict) else {}
        lines.append(
            "- {case}: outcome={outcome} reason={reason} dispatcher_called={called} "
            "budget={before}->{after} real={real} dry_run={dry}".format(
                case=item.get("case"),
                outcome=audit.get("outcome"),
                reason=audit.get("terminal_reason") or "-",
                called=audit.get("dispatcher_called"),
                before=audit.get("dispatch_count_before"),
                after=audit.get("dispatch_count_after"),
                real=audit.get("real_input_dispatched"),
                dry=audit.get("dry_run"),
            )
        )
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {error}" for error in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_controlled_real_input_dispatch_audit(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / CONTROLLED_REAL_INPUT_AUDIT_JSON
    txt_path = output / CONTROLLED_REAL_INPUT_AUDIT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_controlled_real_input_dispatch_audit(payload), encoding="utf-8")
    return json_path, txt_path
