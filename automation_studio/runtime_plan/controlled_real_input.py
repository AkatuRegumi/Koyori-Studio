from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from .real_input_authorization import evaluate_real_input_authorization

CONTROLLED_REAL_INPUT_SCHEMA = "controlled_bound_window_click_target_report_v0_2"
CONTROLLED_REAL_INPUT_CONTRACT = "controlled_bound_window_click_target_real_input_prototype_v0_2"
CONTROLLED_REAL_INPUT_GATE = "single_fresh_bound_target_click_dispatch_gate_v0_2"
CONTROLLED_REAL_INPUT_JSON = "controlled_bound_window_click_target.json"
CONTROLLED_REAL_INPUT_TXT = "controlled_bound_window_click_target.txt"
CONTROLLED_CONFIRMATION_PHRASE = "EXECUTE_BOUND_CLICK_TARGET_ONCE"

Dispatcher = Callable[[dict[str, Any]], dict[str, Any]]


def _base_request() -> dict[str, Any]:
    """Return the narrowest V4.29.2 real-click candidate request.

    The request intentionally carries both the V4.29.0 preflight fields and the
    extra one-shot dispatch fields introduced by V4.29.1 and extended in V4.29.2.  The default report
    uses a fake dispatcher, so importing or running this module never moves the
    real cursor.
    """
    return {
        "action": "mouse_click",
        "source_op": "click_target",
        "button": "left",
        "backend": "bound_foreground_pyautogui",
        "real_input_enabled": True,
        "ui_checkbox_confirmed": True,
        "second_confirmation_confirmed": True,
        "backend_available": True,
        "backend_dry_run": False,
        "backend_supports_mouse": True,
        "backend_supports_window_handle": True,
        "backend_requires_foreground": True,
        "bound_window_present": True,
        "bound_window_valid": True,
        "bound_window_minimized": False,
        "bound_window_hwnd": 424242,
        "bound_window_generation_match": True,
        "capture_provider": "bound_mss",
        "capture_provider_eligible": True,
        "event_present": True,
        "event_fresh": True,
        "scope_match": True,
        "coordinate_contract_ok": True,
        "coordinate_space": "screen",
        "target_present": True,
        "target_x": 370,
        "target_y": 272,
        "target_inside_client": True,
        "client_rect_screen": {"left": 312, "top": 198, "right": 1112, "bottom": 798},
        "emergency_stop_available": True,
        "pyautogui_failsafe_enabled": True,
        "run_stop_control_available": True,
        "preflight_only": False,
        # V4.29.2 one-shot prototype gates.
        "prototype_enabled": True,
        "project_opt_in": True,
        "dispatch_armed": True,
        "confirmation_phrase": CONTROLLED_CONFIRMATION_PHRASE,
        "single_click_confirmed": True,
        "dispatch_count_before": 0,
        "real_capture": True,
        "synthetic_bound_frame": False,
        "route_kind": "watcher_event",
        "action_target_source_kind": "watcher_event",
        "monitor_consumption_accepted": True,
        "event_terminal_reason": "event_consumed",
        "direct_recognition_kind": "",
        "direct_recognition_matched": False,
        "direct_recognition_fresh": False,
        "direct_recognition_used_fallback": False,
        "run_control_state": "running",
        "input_service_dispatcher_ready": True,
        "execution_mode": "simulated",
    }


def _append_gate(
    gates: list[dict[str, Any]],
    *,
    name: str,
    passed: bool,
    reason: str,
    first_reason: str,
) -> str:
    gates.append({
        "gate": name,
        "passed": bool(passed),
        "rejection_reason": "" if passed else reason,
    })
    return first_reason or ("" if passed else reason)


def evaluate_controlled_real_click(request: dict[str, Any]) -> dict[str, Any]:
    """Evaluate the V4.29.2 one-shot bound-window click_target gate.

    Two narrowly-scoped routes are accepted:
      * watcher_event: watcher -> monitor -> target.from_watcher_event
      * direct_template_recognition: vision.template_match -> target.from_recognition

    This function never dispatches input.  The caller must pass the resulting
    decision to :func:`dispatch_controlled_real_click`, which rechecks the
    decision before calling an injected dispatcher exactly once.
    """
    req = deepcopy(request)
    route_kind = str(req.get("route_kind", "") or "")
    source_kind = str(req.get("action_target_source_kind", "") or "")
    if not route_kind:
        if source_kind == "watcher_event":
            route_kind = "watcher_event"
        elif source_kind in {"recognition_result", "headless_template_match"}:
            route_kind = "direct_template_recognition"
        else:
            route_kind = "unsupported"

    route_rejection_reason = ""
    if route_kind not in {"watcher_event", "direct_template_recognition"}:
        route_rejection_reason = "controlled_real_input_route_not_eligible"

    preflight = evaluate_real_input_authorization(req)
    gates = [dict(item) for item in list(preflight.get("gates", []) or [])]
    first_reason = str(preflight.get("rejection_reason", "") or "")

    def require(name: str, condition: bool, reason: str) -> None:
        nonlocal first_reason
        first_reason = _append_gate(
            gates,
            name=name,
            passed=condition,
            reason=reason,
            first_reason=first_reason,
        )

    require("prototype_enabled", bool(req.get("prototype_enabled", False)), "controlled_real_input_prototype_not_enabled")
    require("project_opt_in", bool(req.get("project_opt_in", False)), "controlled_real_input_project_not_opted_in")
    require("dispatch_armed", bool(req.get("dispatch_armed", False)), "controlled_real_input_not_armed")
    require(
        "confirmation_phrase",
        str(req.get("confirmation_phrase", "") or "") == CONTROLLED_CONFIRMATION_PHRASE,
        "controlled_real_input_confirmation_phrase_mismatch",
    )
    require("single_click_confirmed", bool(req.get("single_click_confirmed", False)), "controlled_real_input_single_click_not_confirmed")
    require("single_dispatch_budget", int(req.get("dispatch_count_before", 0) or 0) == 0, "controlled_real_input_dispatch_budget_exhausted")
    require("left_button_only", str(req.get("button", "") or "") == "left", "controlled_real_input_button_not_eligible")
    require("real_capture", bool(req.get("real_capture", False)), "controlled_real_input_requires_real_capture")
    require("not_synthetic_frame", not bool(req.get("synthetic_bound_frame", False)), "controlled_real_input_synthetic_frame_rejected")
    require("route_kind", route_kind in {"watcher_event", "direct_template_recognition"}, "controlled_real_input_route_not_eligible")

    if route_kind == "watcher_event":
        require(
            "watcher_action_target",
            source_kind == "watcher_event",
            "controlled_real_input_target_not_from_watcher_event",
        )
        require(
            "monitor_consumption_accepted",
            bool(req.get("monitor_consumption_accepted", False)),
            "controlled_real_input_monitor_consumption_rejected",
        )
        require(
            "event_terminal_reason",
            str(req.get("event_terminal_reason", "") or "") == "event_consumed",
            "controlled_real_input_event_not_consumed",
        )
    elif route_kind == "direct_template_recognition":
        require(
            "direct_action_target",
            source_kind in {"recognition_result", "headless_template_match"},
            "controlled_real_input_target_not_from_direct_recognition",
        )
        require(
            "direct_template_kind",
            str(req.get("direct_recognition_kind", "") or "") in {"template_match", "headless_template_match"},
            "controlled_real_input_direct_recognition_kind_not_eligible",
        )
        require(
            "direct_recognition_matched",
            bool(req.get("direct_recognition_matched", False)),
            "controlled_real_input_direct_recognition_not_matched",
        )
        require(
            "direct_recognition_fresh",
            bool(req.get("direct_recognition_fresh", False)),
            "controlled_real_input_direct_recognition_stale",
        )
        require(
            "direct_recognition_no_fallback",
            not bool(req.get("direct_recognition_used_fallback", False)),
            "controlled_real_input_direct_recognition_fallback_rejected",
        )

    require(
        "run_control_running",
        str(req.get("run_control_state", "") or "") == "running",
        "controlled_real_input_run_not_running",
    )
    require(
        "input_service_dispatcher_ready",
        bool(req.get("input_service_dispatcher_ready", False)),
        "controlled_real_input_dispatcher_unavailable",
    )
    require(
        "execution_mode",
        str(req.get("execution_mode", "") or "") in {"simulated", "real"},
        "controlled_real_input_execution_mode_invalid",
    )

    # Unsupported routes must never be obscured by secondary metadata failures
    # such as a missing bound-window snapshot. This keeps the first diagnostic
    # actionable while preserving every failed gate in the decision payload.
    rejection_reason = route_rejection_reason or first_reason
    eligible = not rejection_reason
    return {
        "schema_version": "controlled_real_input_decision_v0_2",
        "contract": CONTROLLED_REAL_INPUT_CONTRACT,
        "gate_contract": CONTROLLED_REAL_INPUT_GATE,
        "route_kind": route_kind,
        "eligible": bool(eligible),
        "authorization_granted": bool(eligible),
        "execution_enabled": bool(eligible),
        "rejection_reason": rejection_reason,
        "requested_backend": str(req.get("backend", "") or ""),
        "requested_action": str(req.get("action", "") or ""),
        "source_op": str(req.get("source_op", "") or ""),
        "button": str(req.get("button", "") or ""),
        "execution_mode": str(req.get("execution_mode", "") or ""),
        "dispatch_count_before": int(req.get("dispatch_count_before", 0) or 0),
        "dispatch_count_after": int(req.get("dispatch_count_before", 0) or 0),
        "target": {
            "present": bool(req.get("target_present", False)),
            "x": req.get("target_x"),
            "y": req.get("target_y"),
            "coordinate_space": str(req.get("coordinate_space", "") or ""),
            "inside_client": bool(req.get("target_inside_client", False)),
        },
        "direct_recognition": {
            "kind": str(req.get("direct_recognition_kind", "") or ""),
            "matched": bool(req.get("direct_recognition_matched", False)),
            "fresh": bool(req.get("direct_recognition_fresh", False)),
            "age_ms": req.get("direct_recognition_age_ms"),
            "max_age_ms": req.get("direct_recognition_max_age_ms"),
            "used_fallback": bool(req.get("direct_recognition_used_fallback", False)),
        },
        "bound_window": deepcopy(preflight.get("bound_window", {})),
        "capture_provider": str(req.get("capture_provider", "") or ""),
        "preflight_decision": preflight,
        "gates": gates,
        "gate_count": len(gates),
        "passed_gate_count": sum(1 for item in gates if item.get("passed")),
        "failed_gate_count": sum(1 for item in gates if not item.get("passed")),
        "dispatcher_called": False,
        "dispatcher_call_count": 0,
        "simulated_dispatch": False,
        "real_input_dispatched": False,
        "dispatch_result": {},
        "dry_run_default_preserved": not bool(eligible),
    }


def dispatch_controlled_real_click(request: dict[str, Any], dispatcher: Dispatcher | None) -> dict[str, Any]:
    """Authorize and dispatch exactly one click through an injected dispatcher.

    The dispatcher is deliberately injected.  Tests and the CLI use a fake
    dispatcher; the Qt UI passes InputService only after the real user has
    completed both confirmations.  A missing dispatcher is always a rejection.
    """
    req = deepcopy(request)
    if dispatcher is None:
        req["input_service_dispatcher_ready"] = False
    decision = evaluate_controlled_real_click(req)
    if not decision.get("eligible", False):
        return decision

    if dispatcher is None:
        decision["eligible"] = False
        decision["authorization_granted"] = False
        decision["execution_enabled"] = False
        decision["rejection_reason"] = "controlled_real_input_dispatcher_unavailable"
        return decision

    dispatch_payload = {
        "schema_version": "controlled_real_click_dispatch_request_v0_1",
        "contract": CONTROLLED_REAL_INPUT_CONTRACT,
        "action": "mouse_click",
        "source_op": "click_target",
        "backend": str(req.get("backend", "") or ""),
        "button": "left",
        "x": int(req.get("target_x", 0) or 0),
        "y": int(req.get("target_y", 0) or 0),
        "coordinate_space": "screen",
        "hwnd": int(req.get("bound_window_hwnd", 0) or 0),
        "execution_mode": str(req.get("execution_mode", "") or ""),
        "authorization": deepcopy(decision),
    }
    try:
        result = dict(dispatcher(dispatch_payload) or {})
    except Exception as exc:  # pragma: no cover - defensive boundary
        decision.update({
            "eligible": False,
            "authorization_granted": False,
            "execution_enabled": False,
            "rejection_reason": "controlled_real_input_dispatch_failed",
            "dispatcher_called": True,
            "dispatcher_call_count": 1,
            "dispatch_result": {"ok": False, "error": str(exc)},
            "dispatch_count_after": int(req.get("dispatch_count_before", 0) or 0) + 1,
        })
        return decision

    dry_run = bool(result.get("dry_run", str(req.get("execution_mode", "")) != "real"))
    ok = bool(result.get("ok", False))
    decision.update({
        "dispatcher_called": True,
        "dispatcher_call_count": 1,
        "dispatch_result": result,
        "dispatch_count_after": int(req.get("dispatch_count_before", 0) or 0) + 1,
        "simulated_dispatch": bool(ok and dry_run),
        "real_input_dispatched": bool(ok and not dry_run),
        "dry_run_default_preserved": bool(dry_run),
    })
    if not ok:
        decision["eligible"] = False
        decision["authorization_granted"] = False
        decision["execution_enabled"] = False
        decision["rejection_reason"] = str(result.get("error", "") or "controlled_real_input_dispatch_failed")
    return decision


def _fake_dispatcher(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "input_result_v0",
        "ok": True,
        "backend": "controlled_fake_dispatcher",
        "action": str(payload.get("action", "") or ""),
        "button": str(payload.get("button", "") or ""),
        "resolved_xy": {"x": int(payload.get("x", 0) or 0), "y": int(payload.get("y", 0) or 0)},
        "coordinate_space": "screen",
        "dry_run": True,
        "real_input_enabled": False,
        "cursor_seized": False,
        "simulated_dispatch": True,
    }


_CASE_UPDATES: dict[str, dict[str, Any]] = {
    "authorized_simulated": {},
    "authorized_direct_template_simulated": {
        "route_kind": "direct_template_recognition",
        "action_target_source_kind": "recognition_result",
        "monitor_consumption_accepted": False,
        "event_terminal_reason": "",
        "direct_recognition_kind": "template_match",
        "direct_recognition_matched": True,
        "direct_recognition_fresh": True,
        "direct_recognition_used_fallback": False,
    },
    "prototype_not_enabled": {"prototype_enabled": False},
    "project_not_opted_in": {"project_opt_in": False},
    "not_armed": {"dispatch_armed": False},
    "confirmation_phrase_mismatch": {"confirmation_phrase": "NO"},
    "single_click_not_confirmed": {"single_click_confirmed": False},
    "dispatch_budget_exhausted": {"dispatch_count_before": 1},
    "right_button_rejected": {"button": "right"},
    "synthetic_capture_rejected": {"real_capture": False, "synthetic_bound_frame": True},
    "target_not_from_watcher": {"action_target_source_kind": "manual_point", "route_kind": "unsupported"},
    "direct_template_stale": {
        "route_kind": "direct_template_recognition",
        "action_target_source_kind": "recognition_result",
        "direct_recognition_kind": "template_match",
        "direct_recognition_matched": True,
        "direct_recognition_fresh": False,
    },
    "monitor_consumption_rejected": {"monitor_consumption_accepted": False},
    "event_not_consumed": {"event_terminal_reason": "event_stale_or_expired"},
    "run_not_running": {"run_control_state": "stopping"},
    "dispatcher_unavailable": {"input_service_dispatcher_ready": False},
    "stale_event": {"event_fresh": False},
    "scope_mismatch": {"scope_match": False},
    "target_outside_client": {"target_inside_client": False},
    "backend_not_eligible": {"backend": "foreground_pyautogui"},
}


def build_controlled_real_input_prototype(*, case_filter: str = "all") -> dict[str, Any]:
    names = list(_CASE_UPDATES)
    if case_filter != "all":
        if case_filter not in _CASE_UPDATES:
            raise ValueError(f"unknown controlled real-input case: {case_filter}")
        names = [case_filter]

    cases: list[dict[str, Any]] = []
    for name in names:
        request = _base_request()
        request.update(deepcopy(_CASE_UPDATES[name]))
        if name == "dispatcher_unavailable":
            decision = dispatch_controlled_real_click(request, None)
        else:
            decision = dispatch_controlled_real_click(request, _fake_dispatcher)
        cases.append({"case": name, "request": request, "decision": decision})

    accepted = [item for item in cases if item["decision"].get("authorization_granted")]
    rejected = [item for item in cases if not item["decision"].get("authorization_granted")]
    simulated = [item for item in cases if item["decision"].get("simulated_dispatch")]
    real = [item for item in cases if item["decision"].get("real_input_dispatched")]
    payload = {
        "schema_version": CONTROLLED_REAL_INPUT_SCHEMA,
        "contract": CONTROLLED_REAL_INPUT_CONTRACT,
        "gate_contract": CONTROLLED_REAL_INPUT_GATE,
        "ok": True,
        "case_filter": case_filter,
        "case_count": len(cases),
        "authorized_count": len(accepted),
        "rejected_count": len(rejected),
        "simulated_dispatch_count": len(simulated),
        "real_dispatch_count": len(real),
        "cases": cases,
        "execution_enabled": any(bool(item["decision"].get("execution_enabled")) for item in cases),
        "real_input": False,
        "real_input_dispatched": False,
        "boundary": [
            "The CLI/report path always uses an injected fake dispatcher.",
            "No real mouse event is sent by build/check/render/write helpers.",
            "The Qt UI may use the same gate only after checkbox + second confirmation and only for one fresh bound-window watcher event or one fresh direct template recognition click_target.",
            "Default OutputBackend remains dry_run.",
        ],
    }
    payload["errors"] = check_controlled_real_input_prototype(payload)
    payload["ok"] = not payload["errors"]
    return payload


def check_controlled_real_input_prototype(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    cases = list(payload.get("cases", []) or [])
    names = {str(item.get("case", "")) for item in cases}
    if payload.get("case_filter") == "all" and names != set(_CASE_UPDATES):
        errors.append("controlled real-input case set mismatch")
    for item in cases:
        name = str(item.get("case", "") or "")
        decision = item.get("decision") if isinstance(item.get("decision"), dict) else {}
        if name in {"authorized_simulated", "authorized_direct_template_simulated"}:
            if not bool(decision.get("authorization_granted", False)):
                errors.append(f"{name} must be authorized")
            if not bool(decision.get("execution_enabled", False)):
                errors.append(f"{name} must enable controlled execution")
            if int(decision.get("dispatcher_call_count", 0) or 0) != 1:
                errors.append(f"{name} must call dispatcher exactly once")
            if not bool(decision.get("simulated_dispatch", False)):
                errors.append(f"{name} must use fake dispatch")
            if bool(decision.get("real_input_dispatched", True)):
                errors.append(f"{name} must not dispatch real input")
        else:
            if bool(decision.get("authorization_granted", False)):
                errors.append(f"rejection case unexpectedly authorized: {name}")
            if not str(decision.get("rejection_reason", "") or ""):
                errors.append(f"rejection case missing reason: {name}")
            if int(decision.get("dispatcher_call_count", 0) or 0) != 0:
                errors.append(f"rejection case called dispatcher: {name}")
            if bool(decision.get("real_input_dispatched", False)):
                errors.append(f"rejection case dispatched real input: {name}")
    if bool(payload.get("real_input", True)) or bool(payload.get("real_input_dispatched", True)):
        errors.append("prototype report must never dispatch real input")
    return errors


def render_controlled_real_input_prototype(payload: dict[str, Any]) -> str:
    lines = [
        "Controlled Bound-window click_target Real-input Prototype v0.2",
        "=" * 64,
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Gate: {payload.get('gate_contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('case_count')} authorized={payload.get('authorized_count')} rejected={payload.get('rejected_count')}",
        f"Simulated dispatches: {payload.get('simulated_dispatch_count')}",
        f"Real dispatches: {payload.get('real_dispatch_count')}",
        "",
        "Cases:",
    ]
    for item in list(payload.get("cases", []) or []):
        decision = item.get("decision") if isinstance(item.get("decision"), dict) else {}
        target = decision.get("target") if isinstance(decision.get("target"), dict) else {}
        lines.append(
            "  - {case}: authorized={authorized} execution={execution} dispatcher_calls={calls} "
            "route={route} simulated={simulated} real={real} reason={reason} target=({x},{y})".format(
                case=item.get("case"),
                authorized=decision.get("authorization_granted"),
                execution=decision.get("execution_enabled"),
                calls=decision.get("dispatcher_call_count"),
                route=decision.get("route_kind", "-"),
                simulated=decision.get("simulated_dispatch"),
                real=decision.get("real_input_dispatched"),
                reason=decision.get("rejection_reason") or "-",
                x=target.get("x", "-"),
                y=target.get("y", "-"),
            )
        )
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in list(payload.get("boundary", []) or []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in list(payload.get("errors", []) or []))
    return "\n".join(lines) + "\n"


def write_controlled_real_input_prototype(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / CONTROLLED_REAL_INPUT_JSON
    txt_path = root / CONTROLLED_REAL_INPUT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_controlled_real_input_prototype(payload), encoding="utf-8")
    return json_path, txt_path
