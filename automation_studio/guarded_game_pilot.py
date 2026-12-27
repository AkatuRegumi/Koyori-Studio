from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any, Callable

from automation_studio.output_backend_controlled_dispatch import (
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION,
)
from automation_studio.output_backend_controlled_dispatch_stability import (
    OutputBackendControlledDispatchSession,
    make_stability_ready_request,
)
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype


GUARDED_GAME_PILOT_CONTRACT = "guarded_game_pilot_foundation_v0_1"
GUARDED_GAME_PILOT_REQUEST_SCHEMA = "guarded_game_pilot_request_v0_1"
GUARDED_GAME_PILOT_RESULT_SCHEMA = "guarded_game_pilot_result_v0_1"
GUARDED_GAME_PILOT_REPORT_SCHEMA = "guarded_game_pilot_self_test_report_v0_1"
GUARDED_GAME_PILOT_CONFIRMATION = "START_SUPERVISED_BOUND_GAME_PILOT_ONCE"
GUARDED_GAME_PILOT_DEFAULT_ON = False
GUARDED_GAME_PILOT_UNATTENDED_AUTOMATION = False
GUARDED_GAME_PILOT_RUNTIME_INTEGRATION = False
GUARDED_GAME_PILOT_SELF_TEST_REAL_INPUT = False
GUARDED_GAME_PILOT_JSON = "guarded_game_pilot.json"
GUARDED_GAME_PILOT_TXT = "guarded_game_pilot.txt"

PilotDispatcher = Callable[[dict[str, Any]], dict[str, Any]]
PilotVerifier = Callable[[dict[str, Any]], dict[str, Any]]
PilotStateProbe = Callable[[], dict[str, Any] | str | None]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _bounded(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "<depth-limit>"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _bounded(item, depth=depth + 1) for key, item in list(value.items())[:128]}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_bounded(item, depth=depth + 1) for item in list(value)[:128]]
    return str(value)


def _state_payload(value: dict[str, Any] | str | None) -> dict[str, Any]:
    if isinstance(value, dict):
        return {
            "run_control_state": str(value.get("run_control_state", value.get("state", "running")) or "running").lower(),
            "emergency_stop_requested": bool(value.get("emergency_stop_requested", False)),
        }
    if isinstance(value, str):
        return {"run_control_state": value.lower(), "emergency_stop_requested": False}
    return {"run_control_state": "running", "emergency_stop_requested": False}


def _inside_rect(point: dict[str, Any], rect: dict[str, Any]) -> bool:
    try:
        x = int(point.get("x"))
        y = int(point.get("y"))
        left = int(rect.get("left"))
        top = int(rect.get("top"))
        right = int(rect.get("right"))
        bottom = int(rect.get("bottom"))
    except (TypeError, ValueError):
        return False
    return left <= x < right and top <= y < bottom


def make_guarded_game_pilot_request() -> dict[str, Any]:
    return {
        "schema_version": GUARDED_GAME_PILOT_REQUEST_SCHEMA,
        "contract": GUARDED_GAME_PILOT_CONTRACT,
        "pilot_enabled": False,
        "project_opt_in": False,
        "manually_supervised": False,
        "unattended_automation_enabled": False,
        "confirmation_phrase": "",
        "run_id": "run_guarded_game_pilot",
        "scope": "pilot",
        "consumer_id": "guarded_game_pilot",
        "source_node": "pilot_watcher",
        "source_op": "watcher_template_match",
        "max_event_age_ms": 500,
        "claim_lease_ms": 250,
        "bound_window": {
            "hwnd": 424242,
            "generation": 7,
            "title": "Guarded Pilot Test Window",
            "valid": True,
            "minimized": False,
            "client_rect_screen": {"left": 312, "top": 198, "right": 1112, "bottom": 798},
        },
        "capture_before": {
            "frame_id": "frame_before_0001",
            "capture_provider": "bound_mss_headless",
            "real_capture": True,
            "synthetic": False,
        },
        "verification_required": True,
        "auto_stop_after_attempt": True,
        "emergency_stop_available": True,
        "run_stop_control_available": True,
        "pyautogui_failsafe_enabled": True,
        "run_control_state": "running",
        "emergency_stop_requested": False,
    }


def _base_result(request: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": GUARDED_GAME_PILOT_RESULT_SCHEMA,
        "contract": GUARDED_GAME_PILOT_CONTRACT,
        "ok": False,
        "outcome": "pilot_rejected",
        "terminal_reason": "",
        "pilot_enabled": bool(request.get("pilot_enabled", False)),
        "manually_supervised": bool(request.get("manually_supervised", False)),
        "unattended_automation_enabled": bool(request.get("unattended_automation_enabled", False)),
        "run_id": str(request.get("run_id", "") or ""),
        "scope": str(request.get("scope", "") or ""),
        "event": {},
        "query": {},
        "claim": {},
        "dispatch": {},
        "verification": {},
        "ack": {},
        "release": {},
        "bus_snapshot": {},
        "dispatcher_called": False,
        "real_input_dispatched": False,
        "simulated_dispatch": False,
        "verification_passed": False,
        "event_acked": False,
        "event_released": False,
        "auto_stopped": False,
        "temporary_state_empty": True,
        "runtime_integration_enabled": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_semantics_changed": False,
        "timestamp": _utc_now(),
    }


def _reject(result: dict[str, Any], reason: str, *, outcome: str = "pilot_rejected") -> dict[str, Any]:
    result["ok"] = False
    result["outcome"] = outcome
    result["terminal_reason"] = str(reason or "guarded_game_pilot_rejected")
    return result


def _preflight_reason(request: dict[str, Any]) -> str:
    checks = (
        (bool(request.get("pilot_enabled", False)), "guarded_game_pilot_not_enabled"),
        (bool(request.get("project_opt_in", False)), "guarded_game_pilot_project_not_opted_in"),
        (bool(request.get("manually_supervised", False)), "guarded_game_pilot_supervision_required"),
        (not bool(request.get("unattended_automation_enabled", False)), "guarded_game_pilot_unattended_forbidden"),
        (
            str(request.get("confirmation_phrase", "") or "") == GUARDED_GAME_PILOT_CONFIRMATION,
            "guarded_game_pilot_confirmation_mismatch",
        ),
        (str(request.get("run_control_state", "") or "").lower() == "running", "guarded_game_pilot_run_not_running"),
        (bool(request.get("emergency_stop_available", False)), "guarded_game_pilot_emergency_stop_unavailable"),
        (not bool(request.get("emergency_stop_requested", False)), "guarded_game_pilot_emergency_stop_requested"),
        (bool(request.get("run_stop_control_available", False)), "guarded_game_pilot_stop_control_unavailable"),
        (bool(request.get("pyautogui_failsafe_enabled", False)), "guarded_game_pilot_pyautogui_failsafe_disabled"),
    )
    for passed, reason in checks:
        if not passed:
            return reason
    window = request.get("bound_window") if isinstance(request.get("bound_window"), dict) else {}
    if int(window.get("hwnd", 0) or 0) <= 0:
        return "guarded_game_pilot_bound_window_missing"
    if not bool(window.get("valid", False)):
        return "guarded_game_pilot_bound_window_invalid"
    if bool(window.get("minimized", False)):
        return "guarded_game_pilot_bound_window_minimized"
    rect = window.get("client_rect_screen") if isinstance(window.get("client_rect_screen"), dict) else {}
    if not all(key in rect for key in ("left", "top", "right", "bottom")):
        return "guarded_game_pilot_client_rect_missing"
    capture = request.get("capture_before") if isinstance(request.get("capture_before"), dict) else {}
    if not bool(capture.get("real_capture", False)):
        return "guarded_game_pilot_real_capture_required"
    if bool(capture.get("synthetic", False)):
        return "guarded_game_pilot_synthetic_capture_rejected"
    if not str(capture.get("frame_id", "") or ""):
        return "guarded_game_pilot_capture_frame_missing"
    return ""


def run_guarded_game_pilot_once(
    request: dict[str, Any],
    *,
    bus: DetectionBusPrototype,
    dispatcher: PilotDispatcher | None,
    verifier: PilotVerifier | None,
    now_monotonic: float | None = None,
    state_probe: PilotStateProbe | None = None,
) -> dict[str, Any]:
    """Run one manually supervised, single-bound-window pilot attempt.

    This function is synchronous and host-owned.  It does not attach itself to
    Runner v2.  The caller must supply the DetectionBus instance, the output
    dispatcher and the post-action verifier.  One fresh claimed event may cause
    one allowlisted bound-window click.  The event is acknowledged only after
    post-action verification succeeds; every failure releases/abandons the
    claim and stops the dedicated one-shot dispatch session.
    """

    req = deepcopy(request)
    result = _base_result(req)
    reason = _preflight_reason(req)
    if reason:
        return _reject(result, reason)

    now = time.monotonic() if now_monotonic is None else float(now_monotonic)
    run_id = str(req.get("run_id", "") or "")
    scope = str(req.get("scope", "") or "")
    source_node = str(req.get("source_node", "") or "")
    source_op = str(req.get("source_op", "") or "")
    consumer_id = str(req.get("consumer_id", "guarded_game_pilot") or "guarded_game_pilot")
    max_age = max(1, int(req.get("max_event_age_ms", 500) or 500))
    lease_ms = max(1, int(req.get("claim_lease_ms", 250) or 250))

    query = bus.query(
        run_id=run_id,
        scope=scope,
        source_node=source_node or None,
        source_op=source_op or None,
        matched=True,
        require_point=True,
        active_only=True,
        unclaimed_only=True,
        now_monotonic=now,
    )
    result["query"] = _bounded(query)
    candidates = query.get("candidates") if isinstance(query.get("candidates"), list) else []
    if not candidates:
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_no_fresh_detection", outcome="pilot_event_unavailable")

    event = deepcopy(candidates[-1])
    result["event"] = _bounded(event)
    if int(event.get("age_ms", max_age + 1) or 0) > max_age:
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_event_too_old", outcome="pilot_event_unavailable")
    if bool(event.get("expired", False)):
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_event_expired", outcome="pilot_event_unavailable")
    if str(event.get("coordinate_space", "") or "") != "screen":
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_coordinate_space_not_screen")

    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    point = payload.get("point") if isinstance(payload.get("point"), dict) else {}
    provenance = event.get("target_provenance") if isinstance(event.get("target_provenance"), dict) else {}
    window = req.get("bound_window") if isinstance(req.get("bound_window"), dict) else {}
    rect = window.get("client_rect_screen") if isinstance(window.get("client_rect_screen"), dict) else {}
    if not _inside_rect(point, rect):
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_target_outside_bound_client")
    if int(provenance.get("hwnd", 0) or 0) != int(window.get("hwnd", 0) or 0):
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_bound_window_mismatch")
    if int(provenance.get("window_generation", -1) or -1) != int(window.get("generation", -2) or -2):
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_window_generation_mismatch")
    capture_before = req.get("capture_before") if isinstance(req.get("capture_before"), dict) else {}
    if str(provenance.get("frame_id", "") or "") != str(event.get("frame_id", "") or ""):
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_event_frame_provenance_mismatch")
    if str(event.get("frame_id", "") or "") != str(capture_before.get("frame_id", "") or ""):
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, "guarded_game_pilot_capture_event_frame_mismatch")

    claim = bus.claim(
        str(event.get("event_id", "") or ""),
        consumer_id=consumer_id,
        run_id=run_id,
        scope=scope,
        now_monotonic=now,
        lease_ms=lease_ms,
    )
    result["claim"] = _bounded(claim)
    if not bool(claim.get("ok", False)):
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))
        return _reject(result, str(claim.get("reason", "guarded_game_pilot_claim_failed")), outcome="pilot_claim_failed")

    event_id = str(event.get("event_id", "") or "")
    claim_id = str(claim.get("claim_id", "") or "")
    session = OutputBackendControlledDispatchSession()

    def release_claim(reason_text: str) -> None:
        release = bus.abandon(
            event_id,
            claim_id=claim_id,
            consumer_id=consumer_id,
            run_id=run_id,
            now_monotonic=now,
            reason=reason_text,
        )
        result["release"] = _bounded(release)
        result["event_released"] = bool(release.get("ok", False))

    try:
        try:
            external_state = _state_payload(state_probe() if state_probe is not None else None)
        except Exception as exc:
            release_claim("guarded_game_pilot_state_probe_exception")
            return _reject(result, f"guarded_game_pilot_state_probe_exception: {type(exc).__name__}: {exc}", outcome="pilot_aborted")
        if external_state["emergency_stop_requested"]:
            release_claim("guarded_game_pilot_emergency_stop_after_claim")
            return _reject(result, "guarded_game_pilot_emergency_stop_after_claim", outcome="pilot_aborted")
        if external_state["run_control_state"] != "running":
            release_claim("guarded_game_pilot_run_stopped_after_claim")
            return _reject(result, "guarded_game_pilot_run_stopped_after_claim", outcome="pilot_aborted")

        armed = session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
        if not bool(armed.get("ok", False)):
            release_claim(str(armed.get("reason", "guarded_game_pilot_dispatch_arm_failed")))
            return _reject(result, str(armed.get("reason", "guarded_game_pilot_dispatch_arm_failed")), outcome="pilot_dispatch_rejected")

        dispatch_request = make_stability_ready_request(
            backend="bound_foreground_pyautogui",
            action="mouse_click",
            execution_mode="real",
        )
        explicit_authorization = req.get("dispatch_authorization") if isinstance(req.get("dispatch_authorization"), dict) else {}
        if explicit_authorization:
            dispatch_request["authorization"] = deepcopy(explicit_authorization)
        dispatch_request["payload"] = {
            "x": int(point.get("x", 0) or 0),
            "y": int(point.get("y", 0) or 0),
            "button": "left",
            "coordinate_space": "screen",
            "hwnd": int(window.get("hwnd", 0) or 0),
            "window_generation": int(window.get("generation", 0) or 0),
            "event_id": event_id,
            "frame_id": str(event.get("frame_id", "") or ""),
        }
        dispatch = session.dispatch(dispatch_request, dispatcher, state_probe=state_probe)
        result["dispatch"] = _bounded(dispatch)
        result["dispatcher_called"] = bool(dispatch.get("dispatcher_called", False))
        result["real_input_dispatched"] = bool(dispatch.get("real_input_dispatched", False))
        result["simulated_dispatch"] = bool(dispatch.get("simulated_dispatch", False))
        dispatch_ok = dispatch.get("outcome") in {"simulated_dispatch", "real_dispatch_succeeded"}
        if not dispatch_ok:
            release_claim(str(dispatch.get("terminal_reason") or dispatch.get("rejection_reason") or "guarded_game_pilot_dispatch_failed"))
            return _reject(
                result,
                str(dispatch.get("terminal_reason") or dispatch.get("rejection_reason") or "guarded_game_pilot_dispatch_failed"),
                outcome="pilot_dispatch_failed",
            )

        if not bool(req.get("verification_required", True)):
            release_claim("guarded_game_pilot_verification_required")
            return _reject(result, "guarded_game_pilot_verification_required", outcome="pilot_verification_failed")
        if verifier is None:
            release_claim("guarded_game_pilot_verifier_unavailable")
            return _reject(result, "guarded_game_pilot_verifier_unavailable", outcome="pilot_verification_failed")

        verify_context = {
            "schema_version": "guarded_game_pilot_verification_request_v0_1",
            "event": deepcopy(event),
            "dispatch": deepcopy(dispatch),
            "bound_window": deepcopy(window),
            "capture_before": deepcopy(capture_before),
        }
        try:
            verification = dict(verifier(verify_context) or {})
        except Exception as exc:
            verification = {"ok": False, "changed": False, "error": f"{type(exc).__name__}: {exc}"}
        result["verification"] = _bounded(verification)
        same_window = (
            int(verification.get("hwnd", window.get("hwnd", 0)) or 0) == int(window.get("hwnd", 0) or 0)
            and int(verification.get("window_generation", window.get("generation", 0)) or 0)
            == int(window.get("generation", 0) or 0)
        )
        frame_after = str(verification.get("frame_id_after", "") or "")
        frame_before = str(capture_before.get("frame_id", "") or "")
        verification_passed = bool(
            verification.get("ok", False)
            and verification.get("changed", False)
            and same_window
            and frame_after
            and frame_after != frame_before
            and bool(verification.get("real_capture", False))
            and str(verification.get("capture_provider", "") or "")
            == str(capture_before.get("capture_provider", "") or "")
            and not bool(verification.get("synthetic", False))
        )
        result["verification_passed"] = verification_passed
        if not verification_passed:
            release_claim(str(verification.get("error", "") or "guarded_game_pilot_post_action_change_not_verified"))
            return _reject(
                result,
                str(verification.get("error", "") or "guarded_game_pilot_post_action_change_not_verified"),
                outcome="pilot_verification_failed",
            )

        ack = bus.ack(
            event_id,
            claim_id=claim_id,
            consumer_id=consumer_id,
            run_id=run_id,
            now_monotonic=now,
            status="pilot_verified",
        )
        result["ack"] = _bounded(ack)
        result["event_acked"] = bool(ack.get("ok", False))
        if not result["event_acked"]:
            return _reject(result, str(ack.get("reason", "guarded_game_pilot_ack_failed")), outcome="pilot_ack_failed")

        result["ok"] = True
        result["outcome"] = "pilot_completed_verified"
        result["terminal_reason"] = "pilot_verified_and_stopped"
        return result
    finally:
        if bool(req.get("auto_stop_after_attempt", True)):
            session.request_stop()
            result["auto_stopped"] = True
        close_result = session.close()
        result["temporary_state_empty"] = bool(close_result.get("temporary_state_empty", False))
        result["dispatch_session"] = _bounded(session.snapshot())
        result["bus_snapshot"] = _bounded(bus.snapshot(now_monotonic=now))


@dataclass(slots=True)
class GuardedGamePilotScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class GuardedGamePilotReport:
    ok: bool
    scenarios: list[GuardedGamePilotScenario]
    real_input_dispatched: bool
    temporary_state_empty: bool
    errors: list[str] = field(default_factory=list)
    schema_version: str = GUARDED_GAME_PILOT_REPORT_SCHEMA
    contract: str = GUARDED_GAME_PILOT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": self.ok,
            "scenario_count": len(self.scenarios),
            "passed_count": sum(1 for item in self.scenarios if item.ok),
            "failed_count": sum(1 for item in self.scenarios if not item.ok),
            "real_input_dispatched": self.real_input_dispatched,
            "temporary_state_empty": self.temporary_state_empty,
            "scenarios": [asdict(item) for item in self.scenarios],
            "errors": list(self.errors),
            "boundaries": {
                "default_on": GUARDED_GAME_PILOT_DEFAULT_ON,
                "manual_supervision_required": True,
                "single_bound_window_only": True,
                "fresh_detection_required": True,
                "single_click_only": True,
                "post_action_verification_required": True,
                "auto_stop_after_attempt": True,
                "unattended_automation_enabled": GUARDED_GAME_PILOT_UNATTENDED_AUTOMATION,
                "runtime_integration_enabled": GUARDED_GAME_PILOT_RUNTIME_INTEGRATION,
                "self_test_real_input": GUARDED_GAME_PILOT_SELF_TEST_REAL_INPUT,
                "blueprint_v2_changed": False,
                "runtime_plan_changed": False,
                "runner_semantics_changed": False,
            },
        }


def _publish_event(
    bus: DetectionBusPrototype,
    *,
    now: float,
    event_id: str = "evt_guarded_pilot",
    ttl_ms: int = 500,
    point: tuple[int, int] = (370, 272),
    hwnd: int = 424242,
    generation: int = 7,
    frame_id: str = "frame_before_0001",
    run_id: str = "run_guarded_game_pilot",
    scope: str = "pilot",
) -> dict[str, Any]:
    return bus.publish(
        event_id=event_id,
        run_id=run_id,
        frame_id=frame_id,
        source="watcher.template_match",
        source_node="pilot_watcher",
        source_op="watcher_template_match",
        source_port="result",
        source_type="watcher",
        scope=scope,
        state="pilot",
        ttl_ms=ttl_ms,
        timestamp_monotonic=now,
        coordinate_space="screen",
        payload={"matched": True, "score": 0.98, "point": {"x": point[0], "y": point[1]}},
        target_provenance={
            "frame_id": frame_id,
            "capture_provider": "bound_mss_headless",
            "coordinate_space": "screen",
            "hwnd": hwnd,
            "window_generation": generation,
        },
    )


def _ready_request() -> dict[str, Any]:
    request = make_guarded_game_pilot_request()
    request.update(
        {
            "pilot_enabled": True,
            "project_opt_in": True,
            "manually_supervised": True,
            "confirmation_phrase": GUARDED_GAME_PILOT_CONFIRMATION,
        }
    )
    return request


def _simulated_dispatcher(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "backend": payload.get("backend"),
        "action": payload.get("action"),
        "dry_run": False,
        "simulated_transport": True,
    }


def _changed_verifier(context: dict[str, Any]) -> dict[str, Any]:
    window = context.get("bound_window") if isinstance(context.get("bound_window"), dict) else {}
    return {
        "ok": True,
        "changed": True,
        "frame_id_after": "frame_after_0002",
        "hwnd": int(window.get("hwnd", 0) or 0),
        "window_generation": int(window.get("generation", 0) or 0),
        "capture_provider": "bound_mss_headless",
        "real_capture": True,
        "synthetic": False,
    }


def run_guarded_game_pilot_self_test() -> GuardedGamePilotReport:
    t0 = 1000.0
    scenarios: list[GuardedGamePilotScenario] = []
    results: list[dict[str, Any]] = []

    def add(name: str, result: dict[str, Any], condition: bool) -> None:
        results.append(result)
        scenarios.append(GuardedGamePilotScenario(name=name, ok=bool(condition), metrics=_bounded(result)))

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    disabled = run_guarded_game_pilot_once(
        make_guarded_game_pilot_request(), bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.1
    )
    add("default_off_rejected", disabled, disabled.get("terminal_reason") == "guarded_game_pilot_not_enabled")

    req = _ready_request()
    req["manually_supervised"] = False
    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    unsupervised = run_guarded_game_pilot_once(req, bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.1)
    add("manual_supervision_required", unsupervised, unsupervised.get("terminal_reason") == "guarded_game_pilot_supervision_required")

    req = _ready_request()
    req["confirmation_phrase"] = "wrong"
    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    wrong_phrase = run_guarded_game_pilot_once(req, bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.1)
    add("confirmation_required", wrong_phrase, wrong_phrase.get("terminal_reason") == "guarded_game_pilot_confirmation_mismatch")

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    success = run_guarded_game_pilot_once(_ready_request(), bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.1)
    add(
        "fresh_event_single_click_verify_ack_auto_stop",
        success,
        success.get("outcome") == "pilot_completed_verified"
        and success.get("dispatcher_called") is True
        and success.get("simulated_dispatch") is True
        and success.get("real_input_dispatched") is False
        and success.get("verification_passed") is True
        and success.get("event_acked") is True
        and success.get("auto_stopped") is True
        and success.get("temporary_state_empty") is True,
    )

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=100)
    _publish_event(bus, now=t0, ttl_ms=100)
    stale = run_guarded_game_pilot_once(_ready_request(), bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.2)
    add("stale_event_rejected", stale, stale.get("outcome") == "pilot_event_unavailable" and not stale.get("dispatcher_called"))

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0, point=(1200, 900))
    outside = run_guarded_game_pilot_once(_ready_request(), bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.1)
    add("outside_client_target_rejected", outside, outside.get("terminal_reason") == "guarded_game_pilot_target_outside_bound_client")

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0, hwnd=999)
    wrong_window = run_guarded_game_pilot_once(_ready_request(), bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.1)
    add("bound_window_mismatch_rejected", wrong_window, wrong_window.get("terminal_reason") == "guarded_game_pilot_bound_window_mismatch")

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0, generation=8)
    wrong_generation = run_guarded_game_pilot_once(_ready_request(), bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.1)
    add("window_generation_mismatch_rejected", wrong_generation, wrong_generation.get("terminal_reason") == "guarded_game_pilot_window_generation_mismatch")

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    dispatch_failure = run_guarded_game_pilot_once(
        _ready_request(),
        bus=bus,
        dispatcher=lambda payload: {"ok": False, "backend": payload.get("backend"), "action": payload.get("action"), "dry_run": True, "error": "pilot_transport_failed"},
        verifier=_changed_verifier,
        now_monotonic=t0 + 0.1,
    )
    add(
        "dispatch_failure_releases_claim",
        dispatch_failure,
        dispatch_failure.get("outcome") == "pilot_dispatch_failed"
        and dispatch_failure.get("event_released") is True
        and dispatch_failure.get("event_acked") is False,
    )

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    unchanged = run_guarded_game_pilot_once(
        _ready_request(),
        bus=bus,
        dispatcher=_simulated_dispatcher,
        verifier=lambda _: {"ok": True, "changed": False, "frame_id_after": "frame_after_0002", "hwnd": 424242, "window_generation": 7, "capture_provider": "bound_mss_headless", "real_capture": True, "synthetic": False},
        now_monotonic=t0 + 0.1,
    )
    add(
        "unchanged_frame_releases_claim",
        unchanged,
        unchanged.get("outcome") == "pilot_verification_failed"
        and unchanged.get("event_released") is True
        and unchanged.get("event_acked") is False,
    )

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    emergency = run_guarded_game_pilot_once(
        _ready_request(),
        bus=bus,
        dispatcher=_simulated_dispatcher,
        verifier=_changed_verifier,
        now_monotonic=t0 + 0.1,
        state_probe=lambda: {"run_control_state": "running", "emergency_stop_requested": True},
    )
    add(
        "emergency_stop_after_claim_releases_without_dispatch",
        emergency,
        emergency.get("outcome") == "pilot_aborted"
        and emergency.get("event_released") is True
        and emergency.get("dispatcher_called") is False,
    )

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    verify_exception = run_guarded_game_pilot_once(
        _ready_request(),
        bus=bus,
        dispatcher=_simulated_dispatcher,
        verifier=lambda _: (_ for _ in ()).throw(RuntimeError("verification failed")),
        now_monotonic=t0 + 0.1,
    )
    add(
        "verification_exception_isolated",
        verify_exception,
        verify_exception.get("outcome") == "pilot_verification_failed"
        and verify_exception.get("event_released") is True
        and verify_exception.get("temporary_state_empty") is True,
    )

    bus = DetectionBusPrototype(run_id="run_guarded_game_pilot", default_ttl_ms=500)
    _publish_event(bus, now=t0)
    first = run_guarded_game_pilot_once(_ready_request(), bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.1)
    second = run_guarded_game_pilot_once(_ready_request(), bus=bus, dispatcher=_simulated_dispatcher, verifier=_changed_verifier, now_monotonic=t0 + 0.11)
    add(
        "acked_event_cannot_be_reused",
        second,
        first.get("event_acked") is True and second.get("outcome") == "pilot_event_unavailable" and not second.get("dispatcher_called"),
    )

    all_temp_empty = all(bool(item.get("temporary_state_empty", True)) for item in results)
    any_real = any(bool(item.get("real_input_dispatched", False)) for item in results)
    boundary_result = {
        "default_on": GUARDED_GAME_PILOT_DEFAULT_ON,
        "unattended": GUARDED_GAME_PILOT_UNATTENDED_AUTOMATION,
        "runtime_integration": GUARDED_GAME_PILOT_RUNTIME_INTEGRATION,
        "self_test_real_input": GUARDED_GAME_PILOT_SELF_TEST_REAL_INPUT,
    }
    scenarios.append(
        GuardedGamePilotScenario(
            name="foundation_boundaries_remain_narrow",
            ok=bool(
                GUARDED_GAME_PILOT_DEFAULT_ON is False
                and GUARDED_GAME_PILOT_UNATTENDED_AUTOMATION is False
                and GUARDED_GAME_PILOT_RUNTIME_INTEGRATION is False
                and not any_real
                and all_temp_empty
            ),
            metrics=boundary_result,
        )
    )

    errors = [item.name for item in scenarios if not item.ok]
    return GuardedGamePilotReport(
        ok=not errors,
        scenarios=scenarios,
        real_input_dispatched=any_real,
        temporary_state_empty=all_temp_empty,
        errors=errors,
    )


def validate_guarded_game_pilot(report: GuardedGamePilotReport) -> list[str]:
    errors = list(report.errors)
    if report.schema_version != GUARDED_GAME_PILOT_REPORT_SCHEMA:
        errors.append("unexpected guarded game pilot report schema")
    if report.contract != GUARDED_GAME_PILOT_CONTRACT:
        errors.append("unexpected guarded game pilot contract")
    if len(report.scenarios) != 14:
        errors.append(f"expected 14 scenarios, got {len(report.scenarios)}")
    if report.real_input_dispatched:
        errors.append("guarded game pilot self-test must never perform real input")
    if not report.temporary_state_empty:
        errors.append("guarded game pilot temporary state must be empty")
    boundaries = report.to_dict().get("boundaries", {})
    expected = {
        "default_on": False,
        "manual_supervision_required": True,
        "single_bound_window_only": True,
        "fresh_detection_required": True,
        "single_click_only": True,
        "post_action_verification_required": True,
        "auto_stop_after_attempt": True,
        "unattended_automation_enabled": False,
        "runtime_integration_enabled": False,
        "self_test_real_input": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_semantics_changed": False,
    }
    for key, expected_value in expected.items():
        if boundaries.get(key) != expected_value:
            errors.append(f"boundary mismatch: {key}={boundaries.get(key)!r} expected={expected_value!r}")
    return list(dict.fromkeys(errors))


def render_guarded_game_pilot(report: GuardedGamePilotReport) -> str:
    payload = report.to_dict()
    lines = [
        "Guarded Game Pilot Foundation",
        "=============================",
        f"Schema: {report.schema_version}",
        f"Contract: {report.contract}",
        f"OK: {report.ok}",
        f"Scenarios: {payload.get('passed_count')}/{payload.get('scenario_count')}",
        f"Temporary state empty: {report.temporary_state_empty}",
        f"Real input performed by self-test: {report.real_input_dispatched}",
        "Manual supervision required: True",
        "Single bound window / one fresh event / one click / verify / stop: True",
        "Unattended automation enabled: False",
        "Runner integration enabled: False",
        "",
        "Scenarios:",
    ]
    for item in report.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name}: {item.detail or item.metrics}")
    lines.extend(
        [
            "",
            "Boundaries:",
            "  The pilot is default-off and requires explicit project opt-in plus a manual supervision confirmation.",
            "  Only one fresh DetectionBus event for one bound window may produce one allowlisted left click.",
            "  The event is acknowledged only after a newer real post-action frame verifies the expected screen change.",
            "  Failure, stop or emergency-stop abandons the claim and the one-shot dispatch session is closed.",
            "  CLI/self-test transport is simulated; no unattended automation, Runner integration or real OS input is enabled.",
        ]
    )
    if report.errors:
        lines.extend(["", "Errors:"] + [f"  - {error}" for error in report.errors])
    return "\n".join(lines) + "\n"


def write_guarded_game_pilot(
    report: GuardedGamePilotReport,
    output_dir: str | Path = "runs/latest/guarded_game_pilot",
) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / GUARDED_GAME_PILOT_JSON
    text_path = root / GUARDED_GAME_PILOT_TXT
    json_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_guarded_game_pilot(report), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "GUARDED_GAME_PILOT_CONTRACT",
    "GUARDED_GAME_PILOT_REQUEST_SCHEMA",
    "GUARDED_GAME_PILOT_RESULT_SCHEMA",
    "GUARDED_GAME_PILOT_REPORT_SCHEMA",
    "GUARDED_GAME_PILOT_CONFIRMATION",
    "GUARDED_GAME_PILOT_DEFAULT_ON",
    "GUARDED_GAME_PILOT_UNATTENDED_AUTOMATION",
    "GUARDED_GAME_PILOT_RUNTIME_INTEGRATION",
    "GUARDED_GAME_PILOT_SELF_TEST_REAL_INPUT",
    "GuardedGamePilotScenario",
    "GuardedGamePilotReport",
    "make_guarded_game_pilot_request",
    "run_guarded_game_pilot_once",
    "run_guarded_game_pilot_self_test",
    "validate_guarded_game_pilot",
    "render_guarded_game_pilot",
    "write_guarded_game_pilot",
]
