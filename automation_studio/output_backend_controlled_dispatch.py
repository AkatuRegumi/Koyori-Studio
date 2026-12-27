from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Callable

from automation_studio.output_backend_expansion import (
    OUTPUT_BACKEND_DEFAULT,
    OutputBackendCatalog,
    OutputBackendPreflight,
)
from automation_studio.runtime_plan.controlled_real_input import CONTROLLED_REAL_INPUT_CONTRACT


OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT = "output_backend_controlled_dispatch_candidate_v0_1"
OUTPUT_BACKEND_CONTROLLED_DISPATCH_REQUEST_SCHEMA = "output_backend_controlled_dispatch_request_v0_1"
OUTPUT_BACKEND_CONTROLLED_DISPATCH_DECISION_SCHEMA = "output_backend_controlled_dispatch_decision_v0_1"
OUTPUT_BACKEND_CONTROLLED_DISPATCH_REPORT_SCHEMA = "output_backend_controlled_dispatch_report_v0_1"
OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION = "EXECUTE_HOST_OUTPUT_ONCE"
OUTPUT_BACKEND_CONTROLLED_DISPATCH_DEFAULT_ON = False
OUTPUT_BACKEND_CONTROLLED_DISPATCH_JSON = "output_backend_controlled_dispatch.json"
OUTPUT_BACKEND_CONTROLLED_DISPATCH_TXT = "output_backend_controlled_dispatch.txt"

# The candidate intentionally starts with two dry-run actions and one pre-existing
# real route. It does not generalize real keyboard/mouse dispatch.
SIMULATED_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        ("dry_run", "mouse_click"),
        ("dry_run", "key_press"),
    }
)
REAL_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        ("bound_foreground_pyautogui", "mouse_click"),
    }
)
TERMINAL_RUN_STATES = frozenset({"stopping", "stopped", "cancelled", "canceled", "timeout", "timed_out"})

Dispatcher = Callable[[dict[str, Any]], dict[str, Any]]
StateProbe = Callable[[], dict[str, Any] | str | None]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _bounded_json(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "<depth-limit>"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _bounded_json(v, depth=depth + 1) for k, v in list(value.items())[:128]}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_bounded_json(v, depth=depth + 1) for v in list(value)[:128]]
    return str(value)


def _append_gate(gates: list[dict[str, Any]], name: str, passed: bool, reason: str) -> None:
    gates.append(
        {
            "gate": str(name),
            "passed": bool(passed),
            "rejection_reason": "" if passed else str(reason),
        }
    )


def _first_failure(gates: list[dict[str, Any]]) -> str:
    for item in gates:
        if not bool(item.get("passed", False)):
            return str(item.get("rejection_reason", "") or "output_backend_controlled_dispatch_rejected")
    return ""


def _state_payload(value: dict[str, Any] | str | None) -> dict[str, Any]:
    if isinstance(value, dict):
        state = str(value.get("run_control_state", value.get("state", "running")) or "running").lower()
        emergency = bool(value.get("emergency_stop_requested", False))
        return {"run_control_state": state, "emergency_stop_requested": emergency}
    if isinstance(value, str):
        return {"run_control_state": value.lower(), "emergency_stop_requested": False}
    return {"run_control_state": "running", "emergency_stop_requested": False}


def _authorized_real_click() -> dict[str, Any]:
    return {
        "schema_version": "controlled_real_input_decision_v0_2",
        "contract": CONTROLLED_REAL_INPUT_CONTRACT,
        "eligible": True,
        "authorization_granted": True,
        "execution_enabled": True,
        "requested_backend": "bound_foreground_pyautogui",
        "requested_action": "mouse_click",
        "rejection_reason": "",
        "emergency_stop_available": True,
        "run_stop_control_available": True,
        "pyautogui_failsafe_enabled": True,
    }


def make_output_backend_controlled_dispatch_request(
    *,
    backend_id: str = OUTPUT_BACKEND_DEFAULT,
    action: str = "mouse_click",
    execution_mode: str = "simulated",
    authorization: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": OUTPUT_BACKEND_CONTROLLED_DISPATCH_REQUEST_SCHEMA,
        "contract": OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT,
        "candidate_enabled": False,
        "project_opt_in": False,
        "dispatch_armed": False,
        "confirmation_phrase": "",
        "backend_id": str(backend_id),
        "action": str(action),
        "execution_mode": str(execution_mode),
        "real_input_enabled": execution_mode == "real",
        "authorization": deepcopy(authorization or {}),
        "run_control_state": "running",
        "emergency_stop_available": True,
        "emergency_stop_requested": False,
        "run_stop_control_available": True,
        "pyautogui_failsafe_enabled": True,
        "dispatcher_ready": True,
        "dispatch_count_before": 0,
        "max_dispatch_count": 1,
        "payload": {
            "x": 370,
            "y": 272,
            "button": "left",
            "key": "f4",
            "coordinate_space": "screen",
            "hwnd": 424242,
        },
    }


def evaluate_output_backend_controlled_dispatch(
    request: dict[str, Any],
    *,
    catalog: OutputBackendCatalog | None = None,
) -> dict[str, Any]:
    req = deepcopy(request)
    output_catalog = catalog or OutputBackendCatalog.from_input_service()
    backend_id = str(req.get("backend_id", OUTPUT_BACKEND_DEFAULT) or OUTPUT_BACKEND_DEFAULT)
    action = str(req.get("action", "") or "")
    execution_mode = str(req.get("execution_mode", "simulated") or "simulated").lower()
    authorization = req.get("authorization") if isinstance(req.get("authorization"), dict) else {}
    real_input_enabled = bool(req.get("real_input_enabled", execution_mode == "real"))
    preflight: OutputBackendPreflight = output_catalog.preflight(
        backend_id=backend_id,
        action=action,
        real_input_enabled=real_input_enabled,
        authorization=authorization,
    )
    provider = output_catalog.resolve(backend_id)
    provider_payload = provider.to_dict() if provider is not None else {}
    route = (backend_id, action)
    gates: list[dict[str, Any]] = []
    _append_gate(gates, "candidate_enabled", bool(req.get("candidate_enabled", False)), "output_dispatch_candidate_not_enabled")
    _append_gate(gates, "project_opt_in", bool(req.get("project_opt_in", False)), "output_dispatch_project_not_opted_in")
    _append_gate(gates, "dispatch_armed", bool(req.get("dispatch_armed", False)), "output_dispatch_not_armed")
    _append_gate(
        gates,
        "confirmation_phrase",
        str(req.get("confirmation_phrase", "") or "") == OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION,
        "output_dispatch_confirmation_phrase_mismatch",
    )
    _append_gate(gates, "execution_mode", execution_mode in {"simulated", "real"}, "output_dispatch_execution_mode_invalid")
    _append_gate(
        gates,
        "route_allowlist",
        route in (SIMULATED_ALLOWLIST if execution_mode == "simulated" else REAL_ALLOWLIST),
        "output_dispatch_route_not_allowlisted",
    )
    _append_gate(gates, "host_owned_provider", str(provider_payload.get("execution_owner", "")) == "InputService", "output_dispatch_provider_not_host_owned")
    _append_gate(gates, "catalog_preflight", bool(preflight.ok and preflight.eligible), preflight.error_code or "output_dispatch_preflight_rejected")
    _append_gate(gates, "run_control_running", str(req.get("run_control_state", "") or "").lower() == "running", "output_dispatch_run_not_running")
    _append_gate(gates, "emergency_stop_available", bool(req.get("emergency_stop_available", False)), "output_dispatch_emergency_stop_unavailable")
    _append_gate(gates, "emergency_stop_clear", not bool(req.get("emergency_stop_requested", False)), "output_dispatch_emergency_stop_requested")
    _append_gate(gates, "run_stop_control_available", bool(req.get("run_stop_control_available", False)), "output_dispatch_run_stop_control_unavailable")
    _append_gate(gates, "dispatcher_ready", bool(req.get("dispatcher_ready", False)), "output_dispatch_dispatcher_unavailable")
    _append_gate(
        gates,
        "single_dispatch_budget",
        int(req.get("dispatch_count_before", 0) or 0) < max(1, int(req.get("max_dispatch_count", 1) or 1)),
        "output_dispatch_budget_exhausted",
    )
    if execution_mode == "real":
        _append_gate(gates, "real_input_enabled", real_input_enabled, "output_dispatch_real_input_not_enabled")
        _append_gate(gates, "real_provider", bool(provider_payload) and not bool(provider_payload.get("dry_run", True)), "output_dispatch_real_provider_required")
        _append_gate(gates, "pyautogui_failsafe", bool(req.get("pyautogui_failsafe_enabled", False)), "output_dispatch_pyautogui_failsafe_disabled")
    else:
        _append_gate(gates, "simulated_provider", bool(provider_payload.get("dry_run", False)), "output_dispatch_simulated_provider_must_be_dry_run")

    rejection_reason = _first_failure(gates)
    eligible = not rejection_reason
    return {
        "schema_version": OUTPUT_BACKEND_CONTROLLED_DISPATCH_DECISION_SCHEMA,
        "contract": OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT,
        "eligible": bool(eligible),
        "authorization_granted": bool(eligible),
        "dispatch_candidate_ready": bool(eligible),
        "execution_enabled": bool(eligible),
        "requested_backend": backend_id,
        "requested_action": action,
        "execution_mode": execution_mode,
        "rejection_reason": rejection_reason,
        "provider": _bounded_json(provider_payload),
        "authorization": _bounded_json(authorization),
        "catalog_preflight": preflight.to_dict(),
        "gates": gates,
        "gate_count": len(gates),
        "passed_gate_count": sum(1 for item in gates if item.get("passed")),
        "failed_gate_count": sum(1 for item in gates if not item.get("passed")),
        "dispatch_count_before": int(req.get("dispatch_count_before", 0) or 0),
        "dispatch_count_after": int(req.get("dispatch_count_before", 0) or 0),
        "dispatcher_called": False,
        "dispatcher_call_count": 0,
        "dispatch_result": {},
        "outcome": "ready" if eligible else "rejected",
        "terminal_reason": rejection_reason,
        "simulated_dispatch": False,
        "real_input_dispatched": False,
        "host_owned_only": True,
        "plugin_dispatch_enabled": False,
        "runtime_integration_enabled": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_semantics_changed": False,
        "dry_run_default_preserved": True,
        "timestamp": _utc_now(),
    }


def dispatch_output_backend_candidate(
    request: dict[str, Any],
    dispatcher: Dispatcher | None,
    *,
    catalog: OutputBackendCatalog | None = None,
    state_probe: StateProbe | None = None,
) -> dict[str, Any]:
    req = deepcopy(request)
    if dispatcher is None:
        req["dispatcher_ready"] = False
    decision = evaluate_output_backend_controlled_dispatch(req, catalog=catalog)
    if not bool(decision.get("eligible", False)):
        return decision
    if dispatcher is None:
        decision.update(
            {
                "eligible": False,
                "authorization_granted": False,
                "dispatch_candidate_ready": False,
                "execution_enabled": False,
                "rejection_reason": "output_dispatch_dispatcher_unavailable",
                "outcome": "rejected",
                "terminal_reason": "output_dispatch_dispatcher_unavailable",
            }
        )
        return decision

    try:
        state = _state_payload(state_probe() if state_probe is not None else None)
    except Exception as exc:  # defensive host-control boundary
        decision.update(
            {
                "eligible": False,
                "authorization_granted": False,
                "dispatch_candidate_ready": False,
                "execution_enabled": False,
                "rejection_reason": "output_dispatch_state_probe_exception",
                "outcome": "aborted_before_dispatch",
                "terminal_reason": "output_dispatch_state_probe_exception",
                "dispatcher_called": False,
                "dispatcher_call_count": 0,
                "post_preflight_state": {
                    "run_control_state": "unknown",
                    "emergency_stop_requested": False,
                    "error": f"{type(exc).__name__}: {exc}",
                },
            }
        )
        return decision
    if state["emergency_stop_requested"]:
        decision.update(
            {
                "eligible": False,
                "authorization_granted": False,
                "dispatch_candidate_ready": False,
                "execution_enabled": False,
                "rejection_reason": "output_dispatch_emergency_stop_requested_after_preflight",
                "outcome": "aborted_before_dispatch",
                "terminal_reason": "output_dispatch_emergency_stop_requested_after_preflight",
                "post_preflight_state": state,
            }
        )
        return decision
    if state["run_control_state"] in TERMINAL_RUN_STATES or state["run_control_state"] != "running":
        decision.update(
            {
                "eligible": False,
                "authorization_granted": False,
                "dispatch_candidate_ready": False,
                "execution_enabled": False,
                "rejection_reason": "output_dispatch_run_stopped_after_preflight",
                "outcome": "aborted_before_dispatch",
                "terminal_reason": "output_dispatch_run_stopped_after_preflight",
                "post_preflight_state": state,
            }
        )
        return decision

    payload = {
        "schema_version": OUTPUT_BACKEND_CONTROLLED_DISPATCH_REQUEST_SCHEMA,
        "contract": OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT,
        "backend": str(decision.get("requested_backend", "") or ""),
        "action": str(decision.get("requested_action", "") or ""),
        "execution_mode": str(decision.get("execution_mode", "") or ""),
        "payload": _bounded_json(req.get("payload") if isinstance(req.get("payload"), dict) else {}),
        "authorization": deepcopy(decision),
    }
    before = int(decision.get("dispatch_count_before", 0) or 0)
    try:
        result = dict(dispatcher(payload) or {})
    except Exception as exc:  # pragma: no cover - defensive boundary
        decision.update(
            {
                "eligible": False,
                "authorization_granted": False,
                "dispatch_candidate_ready": False,
                "execution_enabled": False,
                "rejection_reason": "output_dispatch_dispatcher_exception",
                "outcome": "dispatch_failed",
                "terminal_reason": "output_dispatch_dispatcher_exception",
                "dispatcher_called": True,
                "dispatcher_call_count": 1,
                "dispatch_count_after": before + 1,
                "dispatch_result": {"ok": False, "error": f"{type(exc).__name__}: {exc}"},
            }
        )
        return decision

    result_backend = str(result.get("backend", payload["backend"]) or "")
    result_action = str(result.get("action", payload["action"]) or "")
    result_ok = bool(result.get("ok", False))
    dry_run = bool(result.get("dry_run", payload["execution_mode"] != "real"))
    simulated_transport = bool(result.get("simulated_transport", False))
    safety_error = ""
    if result_backend != payload["backend"]:
        safety_error = "output_dispatch_result_backend_mismatch"
    elif result_action != payload["action"]:
        safety_error = "output_dispatch_result_action_mismatch"
    elif payload["execution_mode"] == "simulated" and not dry_run:
        safety_error = "output_dispatch_simulated_mode_returned_real_result"

    real_dispatched = bool(result_ok and not dry_run and not simulated_transport and not safety_error)
    simulated = bool(result_ok and (dry_run or simulated_transport) and not safety_error)
    decision.update(
        {
            "dispatcher_called": True,
            "dispatcher_call_count": 1,
            "dispatch_count_after": before + 1,
            "dispatch_result": _bounded_json(result),
            "simulated_dispatch": simulated,
            "real_input_dispatched": real_dispatched,
            "dry_run_default_preserved": not real_dispatched,
            "outcome": "real_dispatch_succeeded" if real_dispatched else ("simulated_dispatch" if simulated else "dispatch_failed"),
            "terminal_reason": safety_error or ("" if result_ok else str(result.get("error", "") or "output_dispatch_failed")),
        }
    )
    if safety_error or not result_ok:
        decision.update(
            {
                "eligible": False,
                "authorization_granted": False,
                "dispatch_candidate_ready": False,
                "execution_enabled": False,
                "rejection_reason": safety_error or str(result.get("error", "") or "output_dispatch_failed"),
            }
        )
    return decision


@dataclass(frozen=True)
class OutputBackendControlledDispatchScenario:
    name: str
    ok: bool
    detail: str
    decision: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["decision"] = _bounded_json(self.decision)
        return payload


@dataclass(frozen=True)
class OutputBackendControlledDispatchReport:
    ok: bool
    scenarios: tuple[OutputBackendControlledDispatchScenario, ...]
    errors: tuple[str, ...] = ()
    schema_version: str = OUTPUT_BACKEND_CONTROLLED_DISPATCH_REPORT_SCHEMA
    contract: str = OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": self.ok,
            "scenario_count": len(self.scenarios),
            "passed_count": sum(1 for item in self.scenarios if item.ok),
            "failed_count": sum(1 for item in self.scenarios if not item.ok),
            "scenarios": [item.to_dict() for item in self.scenarios],
            "errors": list(self.errors),
            "boundaries": {
                "default_on": OUTPUT_BACKEND_CONTROLLED_DISPATCH_DEFAULT_ON,
                "host_owned_only": True,
                "plugin_dispatch_enabled": False,
                "runtime_integration_enabled": False,
                "real_route_allowlist": [list(item) for item in sorted(REAL_ALLOWLIST)],
                "simulated_route_allowlist": [list(item) for item in sorted(SIMULATED_ALLOWLIST)],
                "existing_authorization_required": True,
                "emergency_stop_rechecked_before_dispatch": True,
                "single_dispatch_budget": True,
                "blueprint_v2_changed": False,
                "runtime_plan_changed": False,
                "runner_semantics_changed": False,
            },
        }


def _ready_request(*, backend: str = "dry_run", action: str = "mouse_click", mode: str = "simulated") -> dict[str, Any]:
    auth = _authorized_real_click() if mode == "real" else {}
    req = make_output_backend_controlled_dispatch_request(
        backend_id=backend,
        action=action,
        execution_mode=mode,
        authorization=auth,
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


def _fake_dispatcher(payload: dict[str, Any]) -> dict[str, Any]:
    mode = str(payload.get("execution_mode", "simulated") or "simulated")
    return {
        "schema_version": "input_result_v0",
        "ok": True,
        "backend": str(payload.get("backend", "") or ""),
        "action": str(payload.get("action", "") or ""),
        "dry_run": mode != "real",
        "simulated_transport": mode == "real",
        "real_input_enabled": False,
        "error": "",
    }


def run_output_backend_controlled_dispatch_self_test() -> OutputBackendControlledDispatchReport:
    scenarios: list[OutputBackendControlledDispatchScenario] = []

    def add(name: str, condition: bool, detail: str, decision: dict[str, Any]) -> None:
        scenarios.append(OutputBackendControlledDispatchScenario(name, bool(condition), detail, decision))

    default_off = dispatch_output_backend_candidate(make_output_backend_controlled_dispatch_request(), _fake_dispatcher)
    add("default_off_rejected", default_off.get("rejection_reason") == "output_dispatch_candidate_not_enabled", str(default_off.get("rejection_reason")), default_off)

    dry_click = dispatch_output_backend_candidate(_ready_request(), _fake_dispatcher)
    add("dry_run_mouse_click_dispatched_once", dry_click.get("outcome") == "simulated_dispatch" and dry_click.get("dispatcher_call_count") == 1, str(dry_click.get("outcome")), dry_click)

    dry_key = dispatch_output_backend_candidate(_ready_request(action="key_press"), _fake_dispatcher)
    add("dry_run_key_press_dispatched_once", dry_key.get("outcome") == "simulated_dispatch" and dry_key.get("dispatcher_call_count") == 1, str(dry_key.get("outcome")), dry_key)

    real_candidate = dispatch_output_backend_candidate(
        _ready_request(backend="bound_foreground_pyautogui", action="mouse_click", mode="real"),
        _fake_dispatcher,
    )
    add(
        "real_candidate_uses_simulated_transport_in_selftest",
        real_candidate.get("outcome") == "simulated_dispatch" and not real_candidate.get("real_input_dispatched") and real_candidate.get("dispatcher_call_count") == 1,
        str(real_candidate.get("outcome")),
        real_candidate,
    )

    wrong_route = _ready_request(backend="foreground_pyautogui", action="mouse_click", mode="real")
    wrong_route["authorization"] = {**_authorized_real_click(), "requested_backend": "foreground_pyautogui"}
    denied_route = dispatch_output_backend_candidate(wrong_route, _fake_dispatcher)
    add("real_route_allowlist_rejects_foreground_backend", denied_route.get("rejection_reason") == "output_dispatch_route_not_allowlisted", str(denied_route.get("rejection_reason")), denied_route)

    no_auth = _ready_request(backend="bound_foreground_pyautogui", action="mouse_click", mode="real")
    no_auth["authorization"] = {}
    denied_auth = dispatch_output_backend_candidate(no_auth, _fake_dispatcher)
    add("real_authorization_required", denied_auth.get("rejection_reason") == "output_authorization_missing", str(denied_auth.get("rejection_reason")), denied_auth)

    budget = _ready_request()
    budget["dispatch_count_before"] = 1
    denied_budget = dispatch_output_backend_candidate(budget, _fake_dispatcher)
    add("single_dispatch_budget_enforced", denied_budget.get("rejection_reason") == "output_dispatch_budget_exhausted", str(denied_budget.get("rejection_reason")), denied_budget)

    stopped = _ready_request()
    stopped["run_control_state"] = "stopping"
    denied_stopped = dispatch_output_backend_candidate(stopped, _fake_dispatcher)
    add("run_control_stopping_rejected", denied_stopped.get("rejection_reason") == "output_dispatch_run_not_running", str(denied_stopped.get("rejection_reason")), denied_stopped)

    emergency = _ready_request()
    emergency["emergency_stop_requested"] = True
    denied_emergency = dispatch_output_backend_candidate(emergency, _fake_dispatcher)
    add("emergency_stop_preflight_rejected", denied_emergency.get("rejection_reason") == "output_dispatch_emergency_stop_requested", str(denied_emergency.get("rejection_reason")), denied_emergency)

    after_preflight = dispatch_output_backend_candidate(
        _ready_request(),
        _fake_dispatcher,
        state_probe=lambda: {"run_control_state": "stopping", "emergency_stop_requested": False},
    )
    add("stop_rechecked_after_preflight", after_preflight.get("outcome") == "aborted_before_dispatch" and not after_preflight.get("dispatcher_called"), str(after_preflight.get("terminal_reason")), after_preflight)

    after_preflight_emergency = dispatch_output_backend_candidate(
        _ready_request(),
        _fake_dispatcher,
        state_probe=lambda: {"run_control_state": "running", "emergency_stop_requested": True},
    )
    add("emergency_stop_rechecked_after_preflight", after_preflight_emergency.get("outcome") == "aborted_before_dispatch" and not after_preflight_emergency.get("dispatcher_called"), str(after_preflight_emergency.get("terminal_reason")), after_preflight_emergency)

    missing_dispatcher = dispatch_output_backend_candidate(_ready_request(), None)
    add("missing_dispatcher_rejected", missing_dispatcher.get("rejection_reason") == "output_dispatch_dispatcher_unavailable", str(missing_dispatcher.get("rejection_reason")), missing_dispatcher)

    def exploding_dispatcher(_: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("synthetic dispatcher failure")

    exploded = dispatch_output_backend_candidate(_ready_request(), exploding_dispatcher)
    add("dispatcher_exception_isolated", exploded.get("outcome") == "dispatch_failed" and exploded.get("dispatcher_call_count") == 1, str(exploded.get("terminal_reason")), exploded)

    def wrong_backend_dispatcher(payload: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "backend": "other", "action": payload.get("action"), "dry_run": True}

    wrong_backend = dispatch_output_backend_candidate(_ready_request(), wrong_backend_dispatcher)
    add("dispatcher_result_backend_mismatch_rejected", wrong_backend.get("rejection_reason") == "output_dispatch_result_backend_mismatch", str(wrong_backend.get("rejection_reason")), wrong_backend)

    def unsafe_simulated_dispatcher(payload: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "backend": payload.get("backend"), "action": payload.get("action"), "dry_run": False}

    unsafe_simulated = dispatch_output_backend_candidate(_ready_request(), unsafe_simulated_dispatcher)
    add("simulated_mode_cannot_return_real_result", unsafe_simulated.get("rejection_reason") == "output_dispatch_simulated_mode_returned_real_result", str(unsafe_simulated.get("rejection_reason")), unsafe_simulated)

    boundary_decision = evaluate_output_backend_controlled_dispatch(_ready_request())
    add(
        "schema_and_runtime_boundaries_preserved",
        boundary_decision.get("host_owned_only") is True
        and boundary_decision.get("plugin_dispatch_enabled") is False
        and boundary_decision.get("runtime_integration_enabled") is False
        and boundary_decision.get("blueprint_v2_changed") is False
        and boundary_decision.get("runtime_plan_changed") is False
        and boundary_decision.get("runner_semantics_changed") is False,
        "host-owned candidate only",
        boundary_decision,
    )

    errors = tuple(item.name for item in scenarios if not item.ok)
    return OutputBackendControlledDispatchReport(not errors, tuple(scenarios), errors)


def validate_output_backend_controlled_dispatch(report: OutputBackendControlledDispatchReport) -> list[str]:
    errors = list(report.errors)
    payload = report.to_dict()
    boundaries = payload.get("boundaries") if isinstance(payload.get("boundaries"), dict) else {}
    expected = {
        "default_on": False,
        "host_owned_only": True,
        "plugin_dispatch_enabled": False,
        "runtime_integration_enabled": False,
        "existing_authorization_required": True,
        "emergency_stop_rechecked_before_dispatch": True,
        "single_dispatch_budget": True,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_semantics_changed": False,
    }
    for key, value in expected.items():
        if boundaries.get(key) != value:
            errors.append(f"boundary mismatch: {key}={boundaries.get(key)!r} expected={value!r}")
    if payload.get("scenario_count") != len(report.scenarios):
        errors.append("scenario_count mismatch")
    return errors


def render_output_backend_controlled_dispatch(report: OutputBackendControlledDispatchReport) -> str:
    payload = report.to_dict()
    lines = [
        "Output Backend Controlled Dispatch Candidate",
        "============================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Scenarios: {payload.get('passed_count')}/{payload.get('scenario_count')}",
        "Default on: False",
        "Host owned only: True",
        "Plugin dispatch enabled: False",
        "Runtime integration enabled: False",
        "Real input performed by self-test: False",
        "",
    ]
    for item in payload.get("scenarios", []):
        decision = item.get("decision") if isinstance(item.get("decision"), dict) else {}
        lines.append(
            f"- {item.get('name')}: ok={item.get('ok')} outcome={decision.get('outcome', '-')} "
            f"reason={decision.get('terminal_reason') or decision.get('rejection_reason') or '-'} "
            f"calls={decision.get('dispatcher_call_count', 0)} real={decision.get('real_input_dispatched', False)}"
        )
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {error}" for error in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_output_backend_controlled_dispatch(
    report: OutputBackendControlledDispatchReport,
    output_dir: str | Path = "runs/latest/output_backend_controlled_dispatch",
) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / OUTPUT_BACKEND_CONTROLLED_DISPATCH_JSON
    text_path = root / OUTPUT_BACKEND_CONTROLLED_DISPATCH_TXT
    json_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    text_path.write_text(render_output_backend_controlled_dispatch(report), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_REQUEST_SCHEMA",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_DECISION_SCHEMA",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_REPORT_SCHEMA",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_DEFAULT_ON",
    "SIMULATED_ALLOWLIST",
    "REAL_ALLOWLIST",
    "make_output_backend_controlled_dispatch_request",
    "evaluate_output_backend_controlled_dispatch",
    "dispatch_output_backend_candidate",
    "run_output_backend_controlled_dispatch_self_test",
    "validate_output_backend_controlled_dispatch",
    "render_output_backend_controlled_dispatch",
    "write_output_backend_controlled_dispatch",
]
