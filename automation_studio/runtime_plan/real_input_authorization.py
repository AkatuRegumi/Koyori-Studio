from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from automation_studio.services.input_service import InputService

REAL_INPUT_AUTHORIZATION_SCHEMA = "real_input_authorization_preflight_report_v0_1"
REAL_INPUT_AUTHORIZATION_CONTRACT = "real_input_authorization_eligibility_gate_v0_1"
REAL_INPUT_AUTHORIZATION_GATE = "bound_window_click_target_real_input_gate_v0_1"
REAL_INPUT_AUTHORIZATION_JSON = "real_input_authorization_preflight.json"
REAL_INPUT_AUTHORIZATION_TXT = "real_input_authorization_preflight.txt"

ELIGIBLE_BACKEND = "bound_foreground_pyautogui"
ELIGIBLE_ACTION = "mouse_click"
ELIGIBLE_SOURCE_OP = "click_target"
ELIGIBLE_PROVIDERS = {"bound_mss_headless", "bound_printwindow_headless", "bound_mss", "bound_printwindow"}


def _base_request() -> dict[str, Any]:
    return {
        "action": ELIGIBLE_ACTION,
        "source_op": ELIGIBLE_SOURCE_OP,
        "backend": ELIGIBLE_BACKEND,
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
        "capture_provider": "bound_mss_headless",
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
        "preflight_only": True,
    }


def _backend_index() -> dict[str, dict[str, Any]]:
    return {str(item.get("backend_id", "")): dict(item) for item in InputService().available_backends()}


def evaluate_real_input_authorization(request: dict[str, Any]) -> dict[str, Any]:
    """Evaluate the narrow V4.29.0 bound-window click_target real-input gate.

    This is deliberately preflight-only.  It may return eligible=True, but it
    never dispatches input.  V4.29.1 can consume this contract to guard a first
    controlled click prototype.
    """
    req = deepcopy(request)
    gates: list[dict[str, Any]] = []

    def gate(name: str, passed: bool, reason: str) -> bool:
        gates.append({"gate": name, "passed": bool(passed), "rejection_reason": "" if passed else reason})
        return bool(passed)

    backend_id = str(req.get("backend", "") or "")
    backend_specs = _backend_index()
    backend = dict(backend_specs.get(backend_id, {}))
    # Request fields can explicitly simulate missing capability/availability.
    backend_available = bool(req.get("backend_available", bool(backend)))
    backend_dry_run = bool(req.get("backend_dry_run", backend.get("dry_run", True)))
    backend_supports_mouse = bool(req.get("backend_supports_mouse", backend.get("supports_mouse", False)))
    backend_supports_window_handle = bool(req.get("backend_supports_window_handle", backend.get("supports_window_handle", False)))
    backend_requires_foreground = bool(req.get("backend_requires_foreground", backend.get("requires_foreground", False)))

    first_reason = ""

    def require(name: str, condition: bool, reason: str) -> None:
        nonlocal first_reason
        if not gate(name, condition, reason) and not first_reason:
            first_reason = reason

    real_requested = bool(req.get("real_input_enabled", False))
    if not real_requested:
        require("explicit_real_input_enable", False, "real_input_not_enabled")
    else:
        require("explicit_real_input_enable", True, "real_input_not_enabled")

    require("eligible_source_op", str(req.get("source_op", "") or "") == ELIGIBLE_SOURCE_OP, "real_input_source_op_not_eligible")
    require("eligible_action", str(req.get("action", "") or "") == ELIGIBLE_ACTION, "real_input_action_not_eligible")
    require("eligible_backend", backend_id == ELIGIBLE_BACKEND, "real_input_backend_not_eligible")
    require("ui_checkbox_confirmation", bool(req.get("ui_checkbox_confirmed", False)), "real_input_checkbox_not_confirmed")
    require("second_confirmation", bool(req.get("second_confirmation_confirmed", False)), "real_input_second_confirmation_missing")
    require("backend_available", backend_available, "real_input_backend_unavailable")
    require("backend_not_dry_run", not backend_dry_run, "real_input_backend_is_dry_run")
    require("backend_supports_mouse", backend_supports_mouse, "real_input_backend_mouse_unsupported")
    require("backend_supports_window_handle", backend_supports_window_handle, "real_input_backend_window_handle_unsupported")
    require("backend_requires_foreground", backend_requires_foreground, "real_input_backend_foreground_contract_missing")
    require("bound_window_present", bool(req.get("bound_window_present", False)), "bound_window_missing")
    require("bound_window_valid", bool(req.get("bound_window_valid", False)), "bound_window_invalid")
    require("bound_window_not_minimized", not bool(req.get("bound_window_minimized", False)), "bound_window_minimized")
    require("bound_window_hwnd", int(req.get("bound_window_hwnd", 0) or 0) > 0, "bound_window_handle_missing")
    require("bound_window_generation_match", bool(req.get("bound_window_generation_match", False)), "bound_window_snapshot_stale")
    provider = str(req.get("capture_provider", "") or "")
    provider_eligible = bool(req.get("capture_provider_eligible", provider in ELIGIBLE_PROVIDERS)) and provider in ELIGIBLE_PROVIDERS
    require("capture_provider_eligible", provider_eligible, "bound_headless_provider_not_eligible_for_real_input")
    require("event_present", bool(req.get("event_present", False)), "watcher_event_not_found")
    require("event_fresh", bool(req.get("event_fresh", False)), "event_stale_or_expired")
    require("scope_match", bool(req.get("scope_match", False)), "scope_mismatch")
    require("coordinate_contract", bool(req.get("coordinate_contract_ok", False)), "bound_window_coordinate_contract_failed")
    require("screen_coordinate_space", str(req.get("coordinate_space", "") or "") == "screen", "real_input_target_not_screen_space")
    require("target_present", bool(req.get("target_present", False)), "action_target_missing")
    require("target_inside_client", bool(req.get("target_inside_client", False)), "action_target_outside_bound_client")
    require("emergency_stop_available", bool(req.get("emergency_stop_available", False)), "real_input_emergency_stop_unavailable")
    require("pyautogui_failsafe_enabled", bool(req.get("pyautogui_failsafe_enabled", False)), "pyautogui_failsafe_disabled")
    require("run_stop_control_available", bool(req.get("run_stop_control_available", False)), "real_input_run_stop_control_unavailable")

    eligible = not first_reason
    return {
        "schema_version": "real_input_authorization_decision_v0_1",
        "contract": REAL_INPUT_AUTHORIZATION_CONTRACT,
        "gate_contract": REAL_INPUT_AUTHORIZATION_GATE,
        "eligible": bool(eligible),
        "authorization_granted": bool(eligible),
        "rejection_reason": first_reason,
        "requested_backend": backend_id,
        "backend_capabilities": backend,
        "requested_action": str(req.get("action", "") or ""),
        "source_op": str(req.get("source_op", "") or ""),
        "target": {
            "present": bool(req.get("target_present", False)),
            "x": req.get("target_x"),
            "y": req.get("target_y"),
            "coordinate_space": str(req.get("coordinate_space", "") or ""),
            "inside_client": bool(req.get("target_inside_client", False)),
        },
        "bound_window": {
            "present": bool(req.get("bound_window_present", False)),
            "valid": bool(req.get("bound_window_valid", False)),
            "minimized": bool(req.get("bound_window_minimized", False)),
            "hwnd": int(req.get("bound_window_hwnd", 0) or 0),
            "generation_match": bool(req.get("bound_window_generation_match", False)),
            "client_rect_screen": deepcopy(req.get("client_rect_screen", {})) if isinstance(req.get("client_rect_screen"), dict) else {},
        },
        "capture_provider": provider,
        "gates": gates,
        "gate_count": len(gates),
        "passed_gate_count": sum(1 for item in gates if item.get("passed")),
        "failed_gate_count": sum(1 for item in gates if not item.get("passed")),
        "preflight_only": True,
        "execution_enabled": False,
        "real_input_dispatched": False,
        "dry_run_default_preserved": True,
    }


_CASE_UPDATES: dict[str, dict[str, Any]] = {
    "authorized_ready": {},
    "default_dry_run": {"backend": "dry_run", "real_input_enabled": False, "ui_checkbox_confirmed": False, "second_confirmation_confirmed": False},
    "real_input_not_enabled": {"real_input_enabled": False},
    "checkbox_not_confirmed": {"ui_checkbox_confirmed": False},
    "second_confirmation_missing": {"second_confirmation_confirmed": False},
    "backend_not_eligible": {"backend": "foreground_pyautogui"},
    "backend_unavailable": {"backend_available": False},
    "bound_window_missing": {"bound_window_present": False},
    "bound_window_invalid": {"bound_window_valid": False},
    "bound_window_minimized": {"bound_window_minimized": True},
    "snapshot_generation_stale": {"bound_window_generation_match": False},
    "provider_not_eligible": {"capture_provider": "screen_mss_headless", "capture_provider_eligible": False},
    "event_missing": {"event_present": False},
    "stale_event": {"event_fresh": False},
    "scope_mismatch": {"scope_match": False},
    "coordinate_contract_failed": {"coordinate_contract_ok": False},
    "target_not_screen_space": {"coordinate_space": "window_client"},
    "target_missing": {"target_present": False},
    "target_outside_client": {"target_inside_client": False},
    "emergency_stop_unavailable": {"emergency_stop_available": False},
    "failsafe_disabled": {"pyautogui_failsafe_enabled": False},
    "stop_control_unavailable": {"run_stop_control_available": False},
}

_EXPECTED_REASONS: dict[str, str] = {
    "authorized_ready": "",
    "default_dry_run": "real_input_not_enabled",
    "real_input_not_enabled": "real_input_not_enabled",
    "checkbox_not_confirmed": "real_input_checkbox_not_confirmed",
    "second_confirmation_missing": "real_input_second_confirmation_missing",
    "backend_not_eligible": "real_input_backend_not_eligible",
    "backend_unavailable": "real_input_backend_unavailable",
    "bound_window_missing": "bound_window_missing",
    "bound_window_invalid": "bound_window_invalid",
    "bound_window_minimized": "bound_window_minimized",
    "snapshot_generation_stale": "bound_window_snapshot_stale",
    "provider_not_eligible": "bound_headless_provider_not_eligible_for_real_input",
    "event_missing": "watcher_event_not_found",
    "stale_event": "event_stale_or_expired",
    "scope_mismatch": "scope_mismatch",
    "coordinate_contract_failed": "bound_window_coordinate_contract_failed",
    "target_not_screen_space": "real_input_target_not_screen_space",
    "target_missing": "action_target_missing",
    "target_outside_client": "action_target_outside_bound_client",
    "emergency_stop_unavailable": "real_input_emergency_stop_unavailable",
    "failsafe_disabled": "pyautogui_failsafe_disabled",
    "stop_control_unavailable": "real_input_run_stop_control_unavailable",
}


def build_real_input_authorization_preflight(*, case_filter: str = "all") -> dict[str, Any]:
    selected = list(_CASE_UPDATES)
    if case_filter != "all":
        if case_filter not in _CASE_UPDATES:
            raise ValueError(f"unknown real-input preflight case: {case_filter}")
        selected = [case_filter]
    cases: list[dict[str, Any]] = []
    for name in selected:
        request = _base_request()
        request.update(deepcopy(_CASE_UPDATES[name]))
        decision = evaluate_real_input_authorization(request)
        expected_reason = _EXPECTED_REASONS[name]
        expected_eligible = name == "authorized_ready"
        errors: list[str] = []
        if bool(decision.get("eligible")) != expected_eligible:
            errors.append(f"eligible mismatch expected={expected_eligible}")
        if str(decision.get("rejection_reason", "") or "") != expected_reason:
            errors.append(f"reason mismatch actual={decision.get('rejection_reason') or '-'} expected={expected_reason or '-'}")
        if bool(decision.get("execution_enabled", True)):
            errors.append("preflight must not enable execution")
        if bool(decision.get("real_input_dispatched", True)):
            errors.append("preflight must not dispatch real input")
        cases.append({
            "case": name,
            "ok": not errors,
            "expected_eligible": expected_eligible,
            "expected_reason": expected_reason,
            "request": request,
            "decision": decision,
            "errors": errors,
        })

    eligible_count = sum(1 for item in cases if item["decision"].get("eligible"))
    rejected_count = len(cases) - eligible_count
    return {
        "schema_version": REAL_INPUT_AUTHORIZATION_SCHEMA,
        "contract": REAL_INPUT_AUTHORIZATION_CONTRACT,
        "gate_contract": REAL_INPUT_AUTHORIZATION_GATE,
        "case_filter": case_filter,
        "case_count": len(cases),
        "eligible_count": eligible_count,
        "rejected_count": rejected_count,
        "ok": all(bool(item.get("ok")) for item in cases),
        "cases": cases,
        "eligible_backend": ELIGIBLE_BACKEND,
        "eligible_action": ELIGIBLE_ACTION,
        "eligible_source_op": ELIGIBLE_SOURCE_OP,
        "eligible_capture_providers": sorted(ELIGIBLE_PROVIDERS),
        "default_backend": "dry_run",
        "runtime_routing_enabled": False,
        "real_capture": False,
        "real_input": False,
        "execution_enabled": False,
        "real_input_dispatched": False,
        "next_step": "V4.29.1 controlled bound-window click_target real-input prototype",
        "boundaries": [
            "Preflight only; no real mouse or keyboard event is dispatched.",
            "Only bound_foreground_pyautogui + mouse_click from input.click_target is eligible.",
            "All authorization, event, scope, coordinate, window and emergency-stop gates must pass.",
            "dry_run remains the default backend.",
            "No RuntimePlan schema change.",
        ],
    }


def check_real_input_authorization_preflight(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != REAL_INPUT_AUTHORIZATION_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != REAL_INPUT_AUTHORIZATION_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("gate_contract") != REAL_INPUT_AUTHORIZATION_GATE:
        errors.append("gate contract mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("preflight matrix not ok")
    if bool(payload.get("runtime_routing_enabled", True)):
        errors.append("runtime routing must remain disabled")
    if bool(payload.get("real_capture", True)):
        errors.append("real capture must remain disabled")
    if bool(payload.get("real_input", True)):
        errors.append("real input must remain disabled")
    if bool(payload.get("execution_enabled", True)) or bool(payload.get("real_input_dispatched", True)):
        errors.append("preflight must not execute input")
    cases = payload.get("cases") if isinstance(payload.get("cases"), list) else []
    for item in cases:
        if not isinstance(item, dict):
            errors.append("invalid case payload")
            continue
        if not bool(item.get("ok", False)):
            errors.append(f"case failed: {item.get('case')}")
        decision = item.get("decision") if isinstance(item.get("decision"), dict) else {}
        if bool(decision.get("execution_enabled", True)) or bool(decision.get("real_input_dispatched", True)):
            errors.append(f"unsafe dispatch flag: {item.get('case')}")
    return errors


def render_real_input_authorization_preflight(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Real-input Authorization / Eligibility Gate Preflight v0.1",
        "==========================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Gate: {payload.get('gate_contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('case_count')} eligible={payload.get('eligible_count')} rejected={payload.get('rejected_count')}",
        f"Eligible route: {payload.get('eligible_source_op')} -> {payload.get('eligible_action')} backend={payload.get('eligible_backend')}",
        f"Default backend: {payload.get('default_backend')}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        f"Real capture: {payload.get('real_capture')} real input: {payload.get('real_input')}",
        f"Execution enabled: {payload.get('execution_enabled')} dispatched={payload.get('real_input_dispatched')}",
        "",
        "Cases:",
    ]
    for item in payload.get("cases", []):
        if not isinstance(item, dict):
            continue
        decision = item.get("decision") if isinstance(item.get("decision"), dict) else {}
        lines.append(
            f"  - {item.get('case')}: ok={item.get('ok')} eligible={decision.get('eligible')} "
            f"reason={decision.get('rejection_reason') or '-'} gates={decision.get('passed_gate_count')}/{decision.get('gate_count')} "
            f"execution={decision.get('execution_enabled')} dispatched={decision.get('real_input_dispatched')}"
        )
    lines.extend(["", "Boundaries:"])
    for line in payload.get("boundaries", []):
        lines.append(f"  - {line}")
    lines.append("")
    return "\n".join(lines)


def write_real_input_authorization_preflight(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / REAL_INPUT_AUTHORIZATION_JSON
    txt_path = out / REAL_INPUT_AUTHORIZATION_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_real_input_authorization_preflight(payload), encoding="utf-8")
    return json_path, txt_path
