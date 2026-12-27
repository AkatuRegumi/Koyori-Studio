from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import time
import tempfile
from typing import Any, Callable

from automation_studio.guarded_game_pilot import (
    GUARDED_GAME_PILOT_CONFIRMATION,
    make_guarded_game_pilot_request,
    run_guarded_game_pilot_once,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.runtime_plan.headless_template_probe import match_template_on_headless_frame
from automation_studio.runtime_plan.real_input_authorization import evaluate_real_input_authorization
from automation_studio.services.input_service import InputRequest, InputService
from automation_studio.services.window_service import WindowInfo, WindowService


WINDOWS_HOST_PILOT_CONTRACT = "guarded_game_pilot_windows_host_integration_v0_1"
WINDOWS_HOST_PILOT_REQUEST_SCHEMA = "guarded_game_pilot_windows_host_request_v0_1"
WINDOWS_HOST_PILOT_RESULT_SCHEMA = "guarded_game_pilot_windows_host_result_v0_1"
WINDOWS_HOST_PILOT_REPORT_SCHEMA = "guarded_game_pilot_windows_host_self_test_report_v0_1"
WINDOWS_HOST_PILOT_LIVE_CONFIRMATION = "CLICK_THIS_BOUND_WINDOW_ONCE_I_AM_WATCHING"
WINDOWS_HOST_PILOT_DEFAULT_ON = False
WINDOWS_HOST_PILOT_LIVE_INPUT_DEFAULT = False
WINDOWS_HOST_PILOT_RUNTIME_INTEGRATION = False
WINDOWS_HOST_PILOT_UNATTENDED = False
WINDOWS_HOST_PILOT_JSON = "guarded_game_pilot_windows_host.json"
WINDOWS_HOST_PILOT_TXT = "guarded_game_pilot_windows_host.txt"
WINDOW_FOREGROUND_PROBE_SCHEMA = "window_foreground_probe_v0_1"
WINDOW_FOREGROUND_PROBE_JSON = "window_foreground_probe.json"
WINDOW_FOREGROUND_PROBE_TXT = "window_foreground_probe.txt"

WindowResolver = Callable[[int], dict[str, Any]]
CaptureAdapter = Callable[[dict[str, Any], int], dict[str, Any]]
DetectorAdapter = Callable[[FrameSnapshot, str, float], dict[str, Any]]
DispatcherAdapter = Callable[[dict[str, Any]], dict[str, Any]]
StateProbe = Callable[[], dict[str, Any] | str | None]
SleepFunction = Callable[[float], None]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _bounded(value: Any, *, depth: int = 0) -> Any:
    if depth > 7:
        return "<depth-limit>"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _bounded(v, depth=depth + 1) for k, v in list(value.items())[:160] if not str(k).startswith("_")}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_bounded(v, depth=depth + 1) for v in list(value)[:160]]
    if isinstance(value, FrameSnapshot):
        return value.to_manifest(include_data=False)
    return str(value)


def _rect_payload(rect: Any) -> dict[str, int]:
    if rect is None:
        return {}
    if isinstance(rect, dict):
        try:
            if all(k in rect for k in ("left", "top", "right", "bottom")):
                left = int(rect["left"])
                top = int(rect["top"])
                right = int(rect["right"])
                bottom = int(rect["bottom"])
            else:
                left = int(rect.get("x", 0))
                top = int(rect.get("y", 0))
                right = left + int(rect.get("width", rect.get("w", 0)))
                bottom = top + int(rect.get("height", rect.get("h", 0)))
            return {
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "width": max(0, right - left),
                "height": max(0, bottom - top),
            }
        except (TypeError, ValueError):
            return {}
    try:
        left = int(rect.left)
        top = int(rect.top)
        right = int(rect.right)
        bottom = int(rect.bottom)
        return {
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "width": max(0, right - left),
            "height": max(0, bottom - top),
        }
    except Exception:
        return {}


def _window_fingerprint(payload: dict[str, Any]) -> str:
    identity = {
        "hwnd": int(payload.get("hwnd", 0) or 0),
        "title": str(payload.get("title", "") or ""),
        "class_name": str(payload.get("class_name", "") or ""),
        "rect": _rect_payload(payload.get("rect")),
        "client_rect": _rect_payload(payload.get("client_rect")),
    }
    raw = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def make_guarded_game_pilot_windows_host_request() -> dict[str, Any]:
    return {
        "schema_version": WINDOWS_HOST_PILOT_REQUEST_SCHEMA,
        "contract": WINDOWS_HOST_PILOT_CONTRACT,
        "host_integration_enabled": False,
        "project_opt_in": False,
        "manually_supervised": False,
        "unattended_automation_enabled": False,
        "confirmation_phrase": "",
        "live_input_enabled": False,
        "live_confirmation_phrase": "",
        "self_test_mode": False,
        "hwnd": 0,
        "binding_generation": 1,
        "template_path": "",
        "threshold": 0.90,
        "event_ttl_ms": 3000,
        "max_event_age_ms": 1500,
        "claim_lease_ms": 2500,
        "post_action_delay_ms": 350,
        "countdown_seconds": 3,
        "min_changed_ratio": 0.002,
        "pixel_delta_threshold": 10,
        "abort_file": "",
        "output_dir": "runs/latest/guarded_game_pilot_windows_host",
    }


def _base_result(request: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": WINDOWS_HOST_PILOT_RESULT_SCHEMA,
        "contract": WINDOWS_HOST_PILOT_CONTRACT,
        "ok": False,
        "outcome": "windows_host_rejected",
        "terminal_reason": "",
        "host_platform": platform.system().lower(),
        "host_integration_enabled": bool(request.get("host_integration_enabled", False)),
        "live_input_enabled": bool(request.get("live_input_enabled", False)),
        "self_test_mode": bool(request.get("self_test_mode", False)),
        "window": {},
        "capture_before": {},
        "detection": {},
        "event_publish": {},
        "authorization": {},
        "pilot": {},
        "capture_after": {},
        "change_metrics": {},
        "real_input_dispatched": False,
        "simulated_dispatch": False,
        "live_trial_attempted": False,
        "auto_stopped": False,
        "runtime_integration_enabled": False,
        "unattended_automation_enabled": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_semantics_changed": False,
        "timestamp": _utc_now(),
    }


def _reject(result: dict[str, Any], reason: str, *, outcome: str = "windows_host_rejected") -> dict[str, Any]:
    result["ok"] = False
    result["outcome"] = outcome
    result["terminal_reason"] = str(reason or "guarded_game_pilot_windows_host_rejected")
    return result


def _request_preflight_reason(request: dict[str, Any]) -> str:
    checks = (
        (bool(request.get("host_integration_enabled", False)), "windows_host_pilot_not_enabled"),
        (bool(request.get("project_opt_in", False)), "windows_host_pilot_project_not_opted_in"),
        (bool(request.get("manually_supervised", False)), "windows_host_pilot_supervision_required"),
        (not bool(request.get("unattended_automation_enabled", False)), "windows_host_pilot_unattended_forbidden"),
        (
            str(request.get("confirmation_phrase", "") or "") == GUARDED_GAME_PILOT_CONFIRMATION,
            "windows_host_pilot_confirmation_mismatch",
        ),
        (int(request.get("hwnd", 0) or 0) > 0, "windows_host_pilot_hwnd_required"),
        (bool(str(request.get("template_path", "") or "")), "windows_host_pilot_template_required"),
        (0.0 < float(request.get("threshold", 0.0) or 0.0) <= 1.0, "windows_host_pilot_threshold_invalid"),
    )
    for passed, reason in checks:
        if not passed:
            return reason
    live = bool(request.get("live_input_enabled", False))
    self_test = bool(request.get("self_test_mode", False))
    if live:
        if self_test:
            return "windows_host_pilot_live_self_test_conflict"
        if platform.system().lower() != "windows":
            return "windows_host_pilot_live_requires_windows"
        if str(request.get("live_confirmation_phrase", "") or "") != WINDOWS_HOST_PILOT_LIVE_CONFIRMATION:
            return "windows_host_pilot_live_confirmation_mismatch"
    return ""


def _frame_change_metrics(
    before: FrameSnapshot,
    after: FrameSnapshot,
    *,
    pixel_delta_threshold: int = 10,
    sample_stride_pixels: int = 4,
) -> dict[str, Any]:
    if before.width != after.width or before.height != after.height or before.pixel_format != after.pixel_format:
        return {
            "ok": True,
            "changed": True,
            "shape_changed": True,
            "changed_ratio": 1.0,
            "mean_abs_delta": 255.0,
            "sample_count": 0,
        }
    channels = 4 if before.pixel_format.lower() in {"bgra8", "rgba8"} else 3
    if before.pixel_format.lower() == "gray8":
        channels = 1
    required = int(before.width) * int(before.height) * channels
    a = before.data or b""
    b = after.data or b""
    if len(a) < required or len(b) < required:
        return {"ok": False, "changed": False, "error": "frame_data_too_small", "sample_count": 0}
    stride = max(1, int(sample_stride_pixels)) * channels
    changed = 0
    total = 0
    delta_sum = 0
    threshold = max(0, min(255, int(pixel_delta_threshold)))
    color_channels = min(3, channels)
    for offset in range(0, required, stride):
        if offset + color_channels > required:
            break
        diffs = [abs(int(a[offset + idx]) - int(b[offset + idx])) for idx in range(color_channels)]
        delta = max(diffs) if diffs else 0
        delta_sum += sum(diffs) / max(1, len(diffs))
        total += 1
        if delta >= threshold:
            changed += 1
    ratio = (changed / total) if total else 0.0
    return {
        "ok": bool(total),
        "changed": bool(changed),
        "shape_changed": False,
        "changed_ratio": float(ratio),
        "mean_abs_delta": float(delta_sum / total) if total else 0.0,
        "changed_samples": int(changed),
        "sample_count": int(total),
        "pixel_delta_threshold": threshold,
        "sample_stride_pixels": max(1, int(sample_stride_pixels)),
    }


def run_guarded_game_pilot_windows_host_once(
    request: dict[str, Any],
    *,
    window_resolver: WindowResolver,
    capture_adapter: CaptureAdapter,
    detector: DetectorAdapter,
    dispatcher: DispatcherAdapter,
    state_probe: StateProbe | None = None,
    sleep_func: SleepFunction = time.sleep,
) -> dict[str, Any]:
    req = deepcopy(request)
    result = _base_result(req)
    reason = _request_preflight_reason(req)
    if reason:
        return _reject(result, reason)

    hwnd = int(req.get("hwnd", 0) or 0)
    try:
        window = dict(window_resolver(hwnd) or {})
    except Exception as exc:
        return _reject(result, f"windows_host_pilot_window_resolver_exception: {type(exc).__name__}: {exc}")
    window.setdefault("hwnd", hwnd)
    window.setdefault("generation", int(req.get("binding_generation", 1) or 1))
    window["rect"] = _rect_payload(window.get("rect"))
    window["client_rect"] = _rect_payload(window.get("client_rect"))
    window["client_rect_screen"] = _rect_payload(window.get("client_rect_screen") or window.get("client_rect"))
    window.setdefault("fingerprint", _window_fingerprint(window))
    result["window"] = _bounded(window)
    if int(window.get("hwnd", 0) or 0) != hwnd or not bool(window.get("valid", False)):
        return _reject(result, "windows_host_pilot_window_invalid")
    if bool(window.get("minimized", False)):
        return _reject(result, "windows_host_pilot_window_minimized")
    client = window.get("client_rect_screen") if isinstance(window.get("client_rect_screen"), dict) else {}
    if int(client.get("width", 0) or 0) <= 0 or int(client.get("height", 0) or 0) <= 0:
        return _reject(result, "windows_host_pilot_client_rect_invalid")

    abort_file = str(req.get("abort_file", "") or "")
    if abort_file and Path(abort_file).exists():
        return _reject(result, "windows_host_pilot_abort_file_present")

    live = bool(req.get("live_input_enabled", False))
    countdown = max(0, min(10, int(req.get("countdown_seconds", 3) or 0)))
    if live:
        result["live_trial_attempted"] = True
        for _remaining in range(countdown, 0, -1):
            if abort_file and Path(abort_file).exists():
                return _reject(result, "windows_host_pilot_aborted_during_countdown", outcome="windows_host_aborted")
            sleep_func(1.0)
        if abort_file and Path(abort_file).exists():
            return _reject(result, "windows_host_pilot_aborted_before_capture", outcome="windows_host_aborted")

    try:
        capture_before = dict(capture_adapter(window, 1) or {})
    except Exception as exc:
        return _reject(result, f"windows_host_pilot_capture_before_exception: {type(exc).__name__}: {exc}")
    frame_before = capture_before.get("_frame")
    result["capture_before"] = _bounded(capture_before)
    if not bool(capture_before.get("ok", False)) or not isinstance(frame_before, FrameSnapshot):
        return _reject(result, str(capture_before.get("error", "") or "windows_host_pilot_capture_before_failed"))
    if not bool(capture_before.get("real_capture", False)) or bool(capture_before.get("synthetic", False)):
        return _reject(result, "windows_host_pilot_real_capture_required")

    template_path = str(req.get("template_path", "") or "")
    threshold = float(req.get("threshold", 0.90) or 0.90)
    try:
        detection = dict(detector(frame_before, template_path, threshold) or {})
    except Exception as exc:
        return _reject(result, f"windows_host_pilot_detector_exception: {type(exc).__name__}: {exc}")
    result["detection"] = _bounded(detection)
    if not bool(detection.get("ok", False)):
        return _reject(result, str(detection.get("error", "") or "windows_host_pilot_detection_failed"))
    if not bool(detection.get("matched", False)):
        return _reject(result, "windows_host_pilot_template_not_matched", outcome="windows_host_no_match")
    point = detection.get("point") if isinstance(detection.get("point"), dict) else {}
    if point.get("x") is None or point.get("y") is None:
        return _reject(result, "windows_host_pilot_detection_point_missing")

    now = time.monotonic()
    run_id = f"run_guarded_live_{int(now * 1000)}"
    frame_id = str(capture_before.get("frame_id", "") or "")
    capture_provider = str(capture_before.get("capture_provider", "bound_mss_headless") or "bound_mss_headless")
    bus = DetectionBusPrototype(
        run_id=run_id,
        default_ttl_ms=max(100, int(req.get("event_ttl_ms", 3000) or 3000)),
        default_claim_lease_ms=max(100, int(req.get("claim_lease_ms", 2500) or 2500)),
    )
    event_publish = bus.publish(
        run_id=run_id,
        frame_id=frame_id,
        source="windows_host.template_match",
        source_node="guarded_live_template",
        source_op="watcher_template_match",
        source_port="result",
        source_type="watcher",
        scope="pilot",
        state="pilot",
        ttl_ms=max(100, int(req.get("event_ttl_ms", 3000) or 3000)),
        timestamp_monotonic=now,
        coordinate_space="screen",
        payload={
            "matched": True,
            "score": float(detection.get("score", 0.0) or 0.0),
            "threshold": threshold,
            "point": {"x": int(point.get("x", 0) or 0), "y": int(point.get("y", 0) or 0)},
            "box": deepcopy(detection.get("box", {})) if isinstance(detection.get("box"), dict) else {},
        },
        target_provenance={
            "anchor": "box.center",
            "frame_id": frame_id,
            "capture_provider": capture_provider,
            "coordinate_space": "screen",
            "hwnd": hwnd,
            "window_generation": int(window.get("generation", 1) or 1),
            "window_fingerprint": str(window.get("fingerprint", "") or ""),
        },
    )
    result["event_publish"] = _bounded(event_publish)
    if not bool(event_publish.get("ok", False)):
        return _reject(result, str(event_publish.get("reason", "") or "windows_host_pilot_event_publish_failed"))

    authorization_request = {
        "action": "mouse_click",
        "source_op": "click_target",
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
        "bound_window_hwnd": hwnd,
        "bound_window_generation_match": True,
        "capture_provider": capture_provider,
        "capture_provider_eligible": capture_provider in {"bound_mss_headless", "bound_printwindow_headless", "bound_mss", "bound_printwindow"},
        "event_present": True,
        "event_fresh": True,
        "scope_match": True,
        "coordinate_contract_ok": True,
        "coordinate_space": "screen",
        "target_present": True,
        "target_x": int(point.get("x", 0) or 0),
        "target_y": int(point.get("y", 0) or 0),
        "target_inside_client": (
            int(client.get("left", 0)) <= int(point.get("x", 0)) < int(client.get("right", 0))
            and int(client.get("top", 0)) <= int(point.get("y", 0)) < int(client.get("bottom", 0))
        ),
        "client_rect_screen": deepcopy(client),
        "emergency_stop_available": True,
        "pyautogui_failsafe_enabled": True,
        "run_stop_control_available": True,
        "preflight_only": True,
    }
    authorization = evaluate_real_input_authorization(authorization_request)
    result["authorization"] = _bounded(authorization)
    if not bool(authorization.get("authorization_granted", False)):
        return _reject(result, str(authorization.get("rejection_reason", "") or "windows_host_pilot_authorization_rejected"))

    latest_capture: dict[str, Any] = {}
    latest_change_metrics: dict[str, Any] = {}

    def verifier(_context: dict[str, Any]) -> dict[str, Any]:
        nonlocal latest_capture, latest_change_metrics
        delay = max(0, min(3000, int(req.get("post_action_delay_ms", 350) or 0)))
        if delay:
            sleep_func(delay / 1000.0)
        current_window = dict(window_resolver(hwnd) or {})
        current_window.setdefault("hwnd", hwnd)
        current_window["rect"] = _rect_payload(current_window.get("rect"))
        current_window["client_rect"] = _rect_payload(current_window.get("client_rect"))
        current_window["client_rect_screen"] = _rect_payload(current_window.get("client_rect_screen") or current_window.get("client_rect"))
        current_window.setdefault("fingerprint", _window_fingerprint(current_window))
        if not bool(current_window.get("valid", False)):
            return {"ok": False, "changed": False, "error": "windows_host_pilot_window_invalid_after_dispatch"}
        if str(current_window.get("fingerprint", "")) != str(window.get("fingerprint", "")):
            return {"ok": False, "changed": False, "error": "windows_host_pilot_window_identity_changed"}
        latest_capture = dict(capture_adapter(current_window, 2) or {})
        frame_after = latest_capture.get("_frame")
        if not bool(latest_capture.get("ok", False)) or not isinstance(frame_after, FrameSnapshot):
            return {"ok": False, "changed": False, "error": str(latest_capture.get("error", "") or "windows_host_pilot_capture_after_failed")}
        latest_change_metrics = _frame_change_metrics(
            frame_before,
            frame_after,
            pixel_delta_threshold=max(0, int(req.get("pixel_delta_threshold", 10) or 10)),
        )
        min_ratio = max(0.0, min(1.0, float(req.get("min_changed_ratio", 0.002) or 0.0)))
        changed = bool(latest_change_metrics.get("ok", False)) and float(latest_change_metrics.get("changed_ratio", 0.0) or 0.0) >= min_ratio
        return {
            "ok": True,
            "changed": changed,
            "error": "" if changed else "windows_host_pilot_post_action_change_below_threshold",
            "frame_id_after": str(latest_capture.get("frame_id", "") or ""),
            "hwnd": hwnd,
            "window_generation": int(window.get("generation", 1) or 1),
            "capture_provider": str(latest_capture.get("capture_provider", "") or ""),
            "real_capture": bool(latest_capture.get("real_capture", False)),
            "synthetic": bool(latest_capture.get("synthetic", False)),
            "window_fingerprint": str(current_window.get("fingerprint", "") or ""),
            "change_metrics": deepcopy(latest_change_metrics),
            "min_changed_ratio": min_ratio,
        }

    pilot_request = make_guarded_game_pilot_request()
    pilot_request.update(
        {
            "pilot_enabled": True,
            "project_opt_in": True,
            "manually_supervised": True,
            "unattended_automation_enabled": False,
            "confirmation_phrase": GUARDED_GAME_PILOT_CONFIRMATION,
            "run_id": run_id,
            "scope": "pilot",
            "consumer_id": "guarded_game_pilot_windows_host",
            "source_node": "guarded_live_template",
            "source_op": "watcher_template_match",
            "max_event_age_ms": max(100, int(req.get("max_event_age_ms", 1500) or 1500)),
            "claim_lease_ms": max(100, int(req.get("claim_lease_ms", 2500) or 2500)),
            "bound_window": {
                "hwnd": hwnd,
                "generation": int(window.get("generation", 1) or 1),
                "title": str(window.get("title", "") or ""),
                "valid": True,
                "minimized": False,
                "client_rect_screen": deepcopy(client),
                "fingerprint": str(window.get("fingerprint", "") or ""),
            },
            "capture_before": {
                "frame_id": frame_id,
                "capture_provider": capture_provider,
                "real_capture": True,
                "synthetic": False,
                "window_fingerprint": str(window.get("fingerprint", "") or ""),
            },
            "dispatch_authorization": deepcopy(authorization),
            "verification_required": True,
            "auto_stop_after_attempt": True,
            "emergency_stop_available": True,
            "run_stop_control_available": True,
            "pyautogui_failsafe_enabled": True,
            "run_control_state": "running",
            "emergency_stop_requested": False,
        }
    )
    pilot = run_guarded_game_pilot_once(
        pilot_request,
        bus=bus,
        dispatcher=dispatcher,
        verifier=verifier,
        state_probe=state_probe,
    )
    result["pilot"] = _bounded(pilot)
    result["capture_after"] = _bounded(latest_capture)
    result["change_metrics"] = _bounded(latest_change_metrics)
    result["real_input_dispatched"] = bool(pilot.get("real_input_dispatched", False))
    result["simulated_dispatch"] = bool(pilot.get("simulated_dispatch", False))
    result["auto_stopped"] = bool(pilot.get("auto_stopped", False))
    result["ok"] = bool(pilot.get("ok", False))
    result["outcome"] = "windows_host_live_trial_verified" if result["ok"] and result["real_input_dispatched"] else (
        "windows_host_simulated_trial_verified" if result["ok"] else "windows_host_trial_failed"
    )
    result["terminal_reason"] = str(pilot.get("terminal_reason", "") or "")
    return result



def _window_process_id(hwnd: int) -> int:
    if platform.system().lower() != "windows" or not hwnd:
        return 0
    try:
        import ctypes

        pid = ctypes.c_ulong(0)
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(int(hwnd)), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _window_state_flags(hwnd: int) -> dict[str, bool]:
    flags = {"is_window": False, "visible": False, "minimized": False}
    if platform.system().lower() != "windows" or not hwnd:
        return flags
    try:
        import ctypes

        user32 = ctypes.windll.user32
        flags["is_window"] = bool(user32.IsWindow(ctypes.c_void_p(int(hwnd))))
        flags["visible"] = bool(user32.IsWindowVisible(ctypes.c_void_p(int(hwnd))))
        flags["minimized"] = bool(user32.IsIconic(ctypes.c_void_p(int(hwnd))))
    except Exception:
        pass
    return flags


def _window_payload_is_usable_for_pilot(payload: dict[str, Any]) -> bool:
    client = payload.get("client_rect_screen") if isinstance(payload.get("client_rect_screen"), dict) else {}
    return (
        bool(payload.get("valid", False))
        and bool(payload.get("is_window", True))
        and bool(payload.get("visible", True))
        and not bool(payload.get("minimized", False))
        and int(client.get("width", 0) or 0) > 0
        and int(client.get("height", 0) or 0) > 0
    )

def _window_info_to_payload(info: WindowInfo, *, generation: int = 1) -> dict[str, Any]:
    rect = _rect_payload(info.rect)
    client = _rect_payload(info.client_rect)
    state = _window_state_flags(int(info.hwnd))
    payload = {
        "hwnd": int(info.hwnd),
        "hwnd_hex": f"0x{int(info.hwnd):X}",
        "generation": int(generation),
        "process_id": _window_process_id(int(info.hwnd)),
        "title": str(info.title or ""),
        "class_name": str(info.class_name or ""),
        "valid": True,
        "is_window": bool(state.get("is_window", True)),
        "visible": bool(state.get("visible", True)),
        "minimized": bool(state.get("minimized", False)),
        "rect": rect,
        "client_rect": client,
        "client_rect_screen": client,
    }
    payload["usable_for_pilot"] = _window_payload_is_usable_for_pilot(payload)
    payload["fingerprint"] = _window_fingerprint(payload)
    return payload


def build_windows_window_resolver(*, generation: int = 1) -> WindowResolver:
    service = WindowService()

    def resolve(hwnd: int) -> dict[str, Any]:
        info = service.window_info(int(hwnd))
        if info is None:
            return {"hwnd": int(hwnd), "generation": int(generation), "valid": False, "minimized": False}
        minimized = False
        if service.is_windows:
            try:
                import ctypes

                minimized = bool(ctypes.windll.user32.IsIconic(int(hwnd)))
            except Exception:
                minimized = False
        payload = _window_info_to_payload(info, generation=generation)
        payload["minimized"] = minimized
        return payload

    return resolve


def build_bound_mss_capture_adapter() -> CaptureAdapter:
    provider = ScreenMssHeadlessCaptureProvider()

    def capture(window: dict[str, Any], frame_sequence: int) -> dict[str, Any]:
        client = window.get("client_rect_screen") if isinstance(window.get("client_rect_screen"), dict) else {}
        region = (
            int(client.get("left", 0) or 0),
            int(client.get("top", 0) or 0),
            int(client.get("width", 0) or 0),
            int(client.get("height", 0) or 0),
        )
        if region[2] <= 0 or region[3] <= 0:
            return {"ok": False, "error": "windows_host_pilot_client_rect_invalid"}
        raw = provider.capture_frame(region=region, frame_id=int(frame_sequence))
        if not raw.ok or raw.frame is None:
            return {"ok": False, "error": raw.error or "windows_host_pilot_bound_mss_capture_failed", "capture_provider": "bound_mss_headless"}
        source = raw.frame
        frame = FrameSnapshot(
            width=source.width,
            height=source.height,
            pixel_format=source.pixel_format,
            data=source.data,
            bytes_per_line=source.bytes_per_line,
            frame_id=int(frame_sequence),
            timestamp=source.timestamp,
            source="bound_window_client_mss",
            provider_id="bound_mss_headless",
            coordinate_space="screen",
            region=region,
            metadata={
                **dict(source.metadata or {}),
                "guarded_game_pilot_windows_host": WINDOWS_HOST_PILOT_CONTRACT,
                "hwnd": int(window.get("hwnd", 0) or 0),
                "window_generation": int(window.get("generation", 1) or 1),
                "window_fingerprint": str(window.get("fingerprint", "") or ""),
            },
        )
        return {
            "ok": True,
            "frame_id": f"live_frame_{int(frame_sequence):04d}",
            "capture_provider": "bound_mss_headless",
            "real_capture": True,
            "synthetic": False,
            "region": list(region),
            "elapsed_ms": float(raw.elapsed_ms),
            "frame_manifest": frame.to_manifest(include_data=False),
            "_frame": frame,
        }

    return capture


def build_headless_template_detector() -> DetectorAdapter:
    def detect(frame: FrameSnapshot, template_path: str, threshold: float) -> dict[str, Any]:
        probe = match_template_on_headless_frame(
            frame=frame,
            template_path=template_path,
            threshold=float(threshold),
            node_id="guarded_live_template",
            source="guarded_game_pilot_windows_host",
            metadata={"windows_host_contract": WINDOWS_HOST_PILOT_CONTRACT},
        )
        payload = probe.to_dict()
        center = payload.get("center") if isinstance(payload.get("center"), dict) else {}
        return {
            "ok": bool(probe.ok),
            "matched": bool(probe.matched),
            "score": float(probe.score),
            "threshold": float(probe.threshold),
            "point": {"x": int(center.get("x", 0) or 0), "y": int(center.get("y", 0) or 0)} if center else {},
            "box": deepcopy(probe.box),
            "detail": probe.detail,
            "error": probe.error,
            "template_path": probe.template_path,
            "recognition_result": deepcopy(probe.recognition_result),
        }

    return detect


def build_input_service_dispatcher(
    *,
    window_resolver: WindowResolver,
    simulate_transport: bool,
) -> DispatcherAdapter:
    service = InputService()

    def dispatch(envelope: dict[str, Any]) -> dict[str, Any]:
        payload = envelope.get("payload") if isinstance(envelope.get("payload"), dict) else {}
        hwnd = int(payload.get("hwnd", 0) or 0)
        window = dict(window_resolver(hwnd) or {})
        if not bool(window.get("valid", False)) or bool(window.get("minimized", False)):
            return {
                "ok": False,
                "backend": str(envelope.get("backend", "") or ""),
                "action": str(envelope.get("action", "") or ""),
                "dry_run": bool(simulate_transport),
                "simulated_transport": bool(simulate_transport),
                "error": "windows_host_pilot_window_invalid_before_dispatch",
            }
        client = window.get("client_rect_screen") if isinstance(window.get("client_rect_screen"), dict) else {}
        x = int(payload.get("x", 0) or 0)
        y = int(payload.get("y", 0) or 0)
        inside = int(client.get("left", 0)) <= x < int(client.get("right", 0)) and int(client.get("top", 0)) <= y < int(client.get("bottom", 0))
        if not inside:
            return {
                "ok": False,
                "backend": str(envelope.get("backend", "") or ""),
                "action": str(envelope.get("action", "") or ""),
                "dry_run": bool(simulate_transport),
                "simulated_transport": bool(simulate_transport),
                "error": "windows_host_pilot_target_outside_current_client",
            }
        request = InputRequest(
            action="mouse_click",
            backend="bound_foreground_pyautogui",
            x=x,
            y=y,
            button="left",
            coordinate_space="screen",
            target_mode="event_found",
            hwnd=hwnd,
            window_title=str(window.get("title", "") or ""),
            metadata={
                "real_input_confirmed": not simulate_transport,
                "simulate_dispatch": bool(simulate_transport),
                "require_foreground_activation": True,
                "click_count": 1,
                "interval_ms": 0,
                "guarded_game_pilot_windows_host": WINDOWS_HOST_PILOT_CONTRACT,
                "bound_window": {
                    "hwnd": hwnd,
                    "title": str(window.get("title", "") or ""),
                    "class_name": str(window.get("class_name", "") or ""),
                    "rect": deepcopy(window.get("rect", {})),
                    "client_rect": deepcopy(client),
                },
            },
        )
        input_result = service.execute(request).to_dict()
        return {
            **input_result,
            "backend": "bound_foreground_pyautogui",
            "action": "mouse_click",
            "dry_run": bool(input_result.get("dry_run", True)),
            "simulated_transport": bool(simulate_transport),
        }

    return dispatch


def build_abort_file_state_probe(abort_file: str | Path | None = None) -> StateProbe:
    path = Path(abort_file) if abort_file else None

    def probe() -> dict[str, Any]:
        return {
            "run_control_state": "running",
            "emergency_stop_requested": bool(path and path.exists()),
        }

    return probe


def run_windows_live_trial(request: dict[str, Any]) -> dict[str, Any]:
    req = deepcopy(request)
    generation = max(1, int(req.get("binding_generation", 1) or 1))
    resolver = build_windows_window_resolver(generation=generation)
    capture = build_bound_mss_capture_adapter()
    detector = build_headless_template_detector()
    dispatcher = build_input_service_dispatcher(
        window_resolver=resolver,
        simulate_transport=not bool(req.get("live_input_enabled", False)),
    )
    state_probe = build_abort_file_state_probe(str(req.get("abort_file", "") or ""))
    return run_guarded_game_pilot_windows_host_once(
        req,
        window_resolver=resolver,
        capture_adapter=capture,
        detector=detector,
        dispatcher=dispatcher,
        state_probe=state_probe,
    )


@dataclass(slots=True)
class GuardedGamePilotWindowsHostScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class GuardedGamePilotWindowsHostReport:
    ok: bool
    scenarios: list[GuardedGamePilotWindowsHostScenario]
    real_input_dispatched: bool
    live_trial_attempted: bool
    errors: list[str] = field(default_factory=list)
    schema_version: str = WINDOWS_HOST_PILOT_REPORT_SCHEMA
    contract: str = WINDOWS_HOST_PILOT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": self.ok,
            "scenario_count": len(self.scenarios),
            "passed_count": sum(1 for item in self.scenarios if item.ok),
            "failed_count": sum(1 for item in self.scenarios if not item.ok),
            "real_input_dispatched": self.real_input_dispatched,
            "live_trial_attempted": self.live_trial_attempted,
            "scenarios": [asdict(item) for item in self.scenarios],
            "errors": list(self.errors),
            "boundaries": {
                "default_on": WINDOWS_HOST_PILOT_DEFAULT_ON,
                "live_input_default": WINDOWS_HOST_PILOT_LIVE_INPUT_DEFAULT,
                "runtime_integration": WINDOWS_HOST_PILOT_RUNTIME_INTEGRATION,
                "unattended": WINDOWS_HOST_PILOT_UNATTENDED,
                "single_click_only": True,
                "manual_supervision_required": True,
                "self_test_real_input": False,
            },
        }


def _fake_window(hwnd: int) -> dict[str, Any]:
    payload = {
        "hwnd": int(hwnd),
        "generation": 1,
        "title": "Guarded Pilot Self Test",
        "class_name": "SelfTestWindow",
        "valid": True,
        "minimized": False,
        "rect": {"left": 90, "top": 80, "right": 730, "bottom": 560},
        "client_rect": {"left": 100, "top": 100, "right": 700, "bottom": 500},
        "client_rect_screen": {"left": 100, "top": 100, "right": 700, "bottom": 500},
    }
    payload["fingerprint"] = _window_fingerprint(payload)
    return payload


def _fake_frame(sequence: int, *, changed: bool) -> FrameSnapshot:
    width, height = 48, 32
    data = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            offset = (y * width + x) * 4
            value = (x * 3 + y * 5) % 200
            if changed and 12 <= x < 28 and 8 <= y < 22:
                value = min(255, value + 40)
            data[offset : offset + 4] = bytes((value, value, value, 255))
    return FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(data),
        bytes_per_line=width * 4,
        frame_id=sequence,
        timestamp=_utc_now(),
        source="self_test_bound_capture",
        provider_id="bound_mss_headless",
        coordinate_space="screen",
        region=(100, 100, width, height),
        metadata={"self_test": True},
    )


def _ready_self_test_request() -> dict[str, Any]:
    req = make_guarded_game_pilot_windows_host_request()
    req.update(
        {
            "host_integration_enabled": True,
            "project_opt_in": True,
            "manually_supervised": True,
            "confirmation_phrase": GUARDED_GAME_PILOT_CONFIRMATION,
            "self_test_mode": True,
            "hwnd": 424242,
            "template_path": "synthetic-template.png",
            "countdown_seconds": 0,
            "post_action_delay_ms": 0,
            "min_changed_ratio": 0.01,
        }
    )
    return req


def run_guarded_game_pilot_windows_host_self_test() -> GuardedGamePilotWindowsHostReport:
    scenarios: list[GuardedGamePilotWindowsHostScenario] = []
    errors: list[str] = []

    def add(name: str, result: dict[str, Any], passed: bool) -> None:
        detail = str(result.get("terminal_reason", "") or result.get("outcome", "") or "")
        scenarios.append(GuardedGamePilotWindowsHostScenario(name=name, ok=bool(passed), detail=detail, metrics=_bounded(result)))
        if not passed:
            errors.append(f"{name}: {detail}")

    def resolver(hwnd: int) -> dict[str, Any]:
        return _fake_window(hwnd)

    def capture(window: dict[str, Any], sequence: int) -> dict[str, Any]:
        frame = _fake_frame(sequence, changed=sequence > 1)
        return {
            "ok": True,
            "frame_id": f"self_frame_{sequence:04d}",
            "capture_provider": "bound_mss_headless",
            "real_capture": True,
            "synthetic": False,
            "_frame": frame,
        }

    def detector(_frame: FrameSnapshot, _template: str, threshold: float) -> dict[str, Any]:
        return {
            "ok": True,
            "matched": True,
            "score": 0.98,
            "threshold": threshold,
            "point": {"x": 132, "y": 124},
            "box": {"left": 120, "top": 112, "right": 144, "bottom": 136},
        }

    def simulated_dispatch(envelope: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "backend": str(envelope.get("backend", "") or ""),
            "action": str(envelope.get("action", "") or ""),
            "dry_run": True,
            "simulated_transport": True,
        }

    disabled = make_guarded_game_pilot_windows_host_request()
    disabled.update({"hwnd": 424242, "template_path": "synthetic-template.png"})
    r = run_guarded_game_pilot_windows_host_once(disabled, window_resolver=resolver, capture_adapter=capture, detector=detector, dispatcher=simulated_dispatch)
    add("default_off_rejected", r, r.get("terminal_reason") == "windows_host_pilot_not_enabled")

    req = _ready_self_test_request()
    req["manually_supervised"] = False
    r = run_guarded_game_pilot_windows_host_once(req, window_resolver=resolver, capture_adapter=capture, detector=detector, dispatcher=simulated_dispatch)
    add("manual_supervision_required", r, r.get("terminal_reason") == "windows_host_pilot_supervision_required")

    req = _ready_self_test_request()
    req["confirmation_phrase"] = "wrong"
    r = run_guarded_game_pilot_windows_host_once(req, window_resolver=resolver, capture_adapter=capture, detector=detector, dispatcher=simulated_dispatch)
    add("confirmation_required", r, r.get("terminal_reason") == "windows_host_pilot_confirmation_mismatch")

    req = _ready_self_test_request()
    req["live_input_enabled"] = True
    r = run_guarded_game_pilot_windows_host_once(req, window_resolver=resolver, capture_adapter=capture, detector=detector, dispatcher=simulated_dispatch)
    add("live_self_test_conflict_rejected", r, r.get("terminal_reason") == "windows_host_pilot_live_self_test_conflict")

    def invalid_window(_hwnd: int) -> dict[str, Any]:
        return {"hwnd": 424242, "valid": False}

    r = run_guarded_game_pilot_windows_host_once(_ready_self_test_request(), window_resolver=invalid_window, capture_adapter=capture, detector=detector, dispatcher=simulated_dispatch)
    add("invalid_window_rejected", r, r.get("terminal_reason") == "windows_host_pilot_window_invalid")

    def failed_capture(_window: dict[str, Any], _sequence: int) -> dict[str, Any]:
        return {"ok": False, "error": "capture_failed"}

    r = run_guarded_game_pilot_windows_host_once(_ready_self_test_request(), window_resolver=resolver, capture_adapter=failed_capture, detector=detector, dispatcher=simulated_dispatch)
    add("capture_failure_isolated", r, r.get("terminal_reason") == "capture_failed")

    def no_match(_frame: FrameSnapshot, _template: str, threshold: float) -> dict[str, Any]:
        return {"ok": True, "matched": False, "score": 0.2, "threshold": threshold}

    r = run_guarded_game_pilot_windows_host_once(_ready_self_test_request(), window_resolver=resolver, capture_adapter=capture, detector=no_match, dispatcher=simulated_dispatch)
    add("no_match_stops_before_dispatch", r, r.get("outcome") == "windows_host_no_match" and not r.get("pilot"))

    r = run_guarded_game_pilot_windows_host_once(_ready_self_test_request(), window_resolver=resolver, capture_adapter=capture, detector=detector, dispatcher=simulated_dispatch)
    add(
        "simulated_host_trial_verified",
        r,
        bool(r.get("ok")) and r.get("outcome") == "windows_host_simulated_trial_verified" and r.get("simulated_dispatch") and not r.get("real_input_dispatched"),
    )

    def unchanged_capture(window: dict[str, Any], sequence: int) -> dict[str, Any]:
        frame = _fake_frame(sequence, changed=False)
        return {"ok": True, "frame_id": f"same_{sequence}", "capture_provider": "bound_mss_headless", "real_capture": True, "synthetic": False, "_frame": frame}

    r = run_guarded_game_pilot_windows_host_once(_ready_self_test_request(), window_resolver=resolver, capture_adapter=unchanged_capture, detector=detector, dispatcher=simulated_dispatch)
    add("unchanged_post_capture_rejected", r, r.get("outcome") == "windows_host_trial_failed" and not r.get("ok"))

    def dispatch_failure(envelope: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "backend": envelope.get("backend"), "action": envelope.get("action"), "dry_run": True, "simulated_transport": True, "error": "dispatch_failed"}

    r = run_guarded_game_pilot_windows_host_once(_ready_self_test_request(), window_resolver=resolver, capture_adapter=capture, detector=detector, dispatcher=dispatch_failure)
    add("dispatch_failure_releases_event", r, not r.get("ok") and bool((r.get("pilot") or {}).get("event_released")))

    with tempfile.TemporaryDirectory(prefix="automation_studio_guarded_pilot_") as temp_dir:
        abort_path = Path(temp_dir) / "abort.flag"
        abort_path.write_text("stop", encoding="utf-8")
        req = _ready_self_test_request()
        req["abort_file"] = str(abort_path)
        r = run_guarded_game_pilot_windows_host_once(req, window_resolver=resolver, capture_adapter=capture, detector=detector, dispatcher=simulated_dispatch)
        add("abort_file_preflight_rejected", r, r.get("terminal_reason") == "windows_host_pilot_abort_file_present")

    metrics = _frame_change_metrics(_fake_frame(1, changed=False), _fake_frame(2, changed=True), pixel_delta_threshold=10)
    scenarios.append(GuardedGamePilotWindowsHostScenario("frame_change_metric_detects_change", bool(metrics.get("changed_ratio", 0.0) > 0.01), metrics=_bounded(metrics)))
    if not scenarios[-1].ok:
        errors.append("frame_change_metric_detects_change")

    auth = evaluate_real_input_authorization(
        {
            "action": "mouse_click", "source_op": "click_target", "backend": "bound_foreground_pyautogui", "real_input_enabled": True,
            "ui_checkbox_confirmed": True, "second_confirmation_confirmed": True, "backend_available": True, "backend_dry_run": False,
            "backend_supports_mouse": True, "backend_supports_window_handle": True, "backend_requires_foreground": True,
            "bound_window_present": True, "bound_window_valid": True, "bound_window_minimized": False, "bound_window_hwnd": 424242,
            "bound_window_generation_match": True, "capture_provider": "bound_mss_headless", "capture_provider_eligible": True,
            "event_present": True, "event_fresh": True, "scope_match": True, "coordinate_contract_ok": True, "coordinate_space": "screen",
            "target_present": True, "target_x": 132, "target_y": 124, "target_inside_client": True,
            "client_rect_screen": {"left": 100, "top": 100, "right": 700, "bottom": 500},
            "emergency_stop_available": True, "pyautogui_failsafe_enabled": True, "run_stop_control_available": True,
        }
    )
    scenarios.append(GuardedGamePilotWindowsHostScenario("real_authorization_contract_ready", bool(auth.get("authorization_granted")), metrics=_bounded(auth)))
    if not scenarios[-1].ok:
        errors.append("real_authorization_contract_ready")

    no_real = all(not bool(item.metrics.get("real_input_dispatched", False)) for item in scenarios if isinstance(item.metrics, dict))
    scenarios.append(GuardedGamePilotWindowsHostScenario("self_test_never_dispatches_real_input", no_real))
    if not no_real:
        errors.append("self_test_never_dispatches_real_input")

    all_ok = all(item.ok for item in scenarios)
    return GuardedGamePilotWindowsHostReport(
        ok=all_ok,
        scenarios=scenarios,
        real_input_dispatched=False,
        live_trial_attempted=False,
        errors=errors,
    )



def probe_foreground_window(
    *,
    countdown_seconds: int = 0,
    binding_generation: int = 1,
    sleep_func: SleepFunction = time.sleep,
) -> dict[str, Any]:
    countdown = max(0, min(10, int(countdown_seconds or 0)))
    result: dict[str, Any] = {
        "schema_version": WINDOW_FOREGROUND_PROBE_SCHEMA,
        "contract": WINDOWS_HOST_PILOT_CONTRACT,
        "ok": False,
        "terminal_reason": "",
        "host_platform": platform.system().lower(),
        "countdown_seconds": countdown,
        "window": {},
        "timestamp": _utc_now(),
        "real_input_dispatched": False,
        "live_trial_attempted": False,
        "runtime_integration_enabled": False,
        "unattended_automation_enabled": False,
    }
    if platform.system().lower() != "windows":
        result["terminal_reason"] = "window_foreground_probe_requires_windows"
        return result
    if countdown:
        sleep_func(float(countdown))
    service = WindowService()
    info = service.foreground_window()
    if info is None:
        result["terminal_reason"] = "window_foreground_probe_no_foreground_window"
        return result
    window = _window_info_to_payload(info, generation=max(1, int(binding_generation or 1)))
    result["window"] = _bounded(window)
    result["ok"] = _window_payload_is_usable_for_pilot(window)
    result["terminal_reason"] = "window_foreground_probe_ready" if result["ok"] else "window_foreground_probe_not_usable_for_pilot"
    return result


def render_window_foreground_probe(payload: dict[str, Any]) -> str:
    data = dict(payload or {})
    window = data.get("window") if isinstance(data.get("window"), dict) else {}
    client = window.get("client_rect_screen") if isinstance(window.get("client_rect_screen"), dict) else {}
    rect = window.get("rect") if isinstance(window.get("rect"), dict) else {}
    lines = [
        "Automation Studio Foreground Window Probe",
        "========================================",
        f"Schema: {data.get('schema_version', '-')}",
        f"Contract: {data.get('contract', '-')}",
        f"OK: {data.get('ok', False)}",
        f"Reason: {data.get('terminal_reason', '-')}",
        f"Host platform: {data.get('host_platform', '-')}",
        f"HWND_HEX: {window.get('hwnd_hex', '-')}",
        f"HWND_DEC: {window.get('hwnd', '-')}",
        f"PID: {window.get('process_id', '-')}",
        f"TITLE: {window.get('title', '')}",
        f"CLASS: {window.get('class_name', '')}",
        f"IS_WINDOW: {window.get('is_window', False)}",
        f"VISIBLE: {window.get('visible', False)}",
        f"MINIMIZED: {window.get('minimized', False)}",
        f"USABLE_FOR_PILOT: {window.get('usable_for_pilot', False)}",
        f"RECT: {rect.get('width', 0)}x{rect.get('height', 0)} @ ({rect.get('left', 0)}, {rect.get('top', 0)})",
        f"CLIENT: {client.get('width', 0)}x{client.get('height', 0)} @ ({client.get('left', 0)}, {client.get('top', 0)})",
        f"FINGERPRINT: {window.get('fingerprint', '')}",
    ]
    return "\n".join(lines) + "\n"


def write_window_foreground_probe(
    payload: dict[str, Any],
    output_dir: str | Path = "runs/latest/window_foreground_probe",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    data = _bounded(dict(payload or {}))
    json_path = out / WINDOW_FOREGROUND_PROBE_JSON
    text_path = out / WINDOW_FOREGROUND_PROBE_TXT
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    text_path.write_text(render_window_foreground_probe(data), encoding="utf-8")
    return json_path, text_path

def validate_guarded_game_pilot_windows_host(report: GuardedGamePilotWindowsHostReport) -> list[str]:
    errors = list(report.errors)
    if report.schema_version != WINDOWS_HOST_PILOT_REPORT_SCHEMA:
        errors.append("schema_version_mismatch")
    if report.contract != WINDOWS_HOST_PILOT_CONTRACT:
        errors.append("contract_mismatch")
    if not report.ok:
        errors.append("report_not_ok")
    if report.real_input_dispatched:
        errors.append("self_test_real_input_dispatched")
    if report.live_trial_attempted:
        errors.append("self_test_live_trial_attempted")
    if len(report.scenarios) < 13:
        errors.append("scenario_count_too_small")
    return list(dict.fromkeys(errors))


def render_guarded_game_pilot_windows_host(payload: GuardedGamePilotWindowsHostReport | dict[str, Any]) -> str:
    data = payload.to_dict() if isinstance(payload, GuardedGamePilotWindowsHostReport) else dict(payload)
    lines = [
        "Guarded Game Pilot Windows Host Integration",
        "===========================================",
        f"Schema: {data.get('schema_version', '-')}",
        f"Contract: {data.get('contract', '-')}",
        f"OK: {data.get('ok', False)}",
    ]
    if "scenario_count" in data:
        lines.extend(
            [
                f"Scenarios: {data.get('passed_count', 0)}/{data.get('scenario_count', 0)}",
                f"Real input: {data.get('real_input_dispatched', False)}",
                f"Live attempted: {data.get('live_trial_attempted', False)}",
                "",
            ]
        )
        for item in data.get("scenarios", []) or []:
            lines.append(f"  [{'OK' if item.get('ok') else 'FAIL'}] {item.get('name')}: {item.get('detail', '')}")
    else:
        lines.extend(
            [
                f"Outcome: {data.get('outcome', '-')}",
                f"Reason: {data.get('terminal_reason', '-')}",
                f"HWND: {(data.get('window') or {}).get('hwnd', '-')} / {(data.get('window') or {}).get('hwnd_hex', '-')}",
                f"Window title: {(data.get('window') or {}).get('title', '')}",
                f"Window PID: {(data.get('window') or {}).get('process_id', '-')}",
                f"Client: {((data.get('window') or {}).get('client_rect_screen') or {}).get('width', 0)}x{((data.get('window') or {}).get('client_rect_screen') or {}).get('height', 0)}",
                f"Template matched: {(data.get('detection') or {}).get('matched', False)}",
                f"Score: {(data.get('detection') or {}).get('score', 0.0)}",
                f"Real input: {data.get('real_input_dispatched', False)}",
                f"Simulated: {data.get('simulated_dispatch', False)}",
                f"Verified change ratio: {(data.get('change_metrics') or {}).get('changed_ratio', 0.0)}",
            ]
        )
    errors = data.get("errors", []) or []
    if errors:
        lines.append("")
        lines.append("Errors:")
        lines.extend(f"  - {item}" for item in errors)
    return "\n".join(lines) + "\n"


def write_guarded_game_pilot_windows_host(
    payload: GuardedGamePilotWindowsHostReport | dict[str, Any],
    output_dir: str | Path = "runs/latest/guarded_game_pilot_windows_host",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    data = payload.to_dict() if isinstance(payload, GuardedGamePilotWindowsHostReport) else _bounded(dict(payload))
    json_path = out / WINDOWS_HOST_PILOT_JSON
    text_path = out / WINDOWS_HOST_PILOT_TXT
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    text_path.write_text(render_guarded_game_pilot_windows_host(data), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "WINDOWS_HOST_PILOT_CONTRACT",
    "WINDOWS_HOST_PILOT_REQUEST_SCHEMA",
    "WINDOWS_HOST_PILOT_RESULT_SCHEMA",
    "WINDOWS_HOST_PILOT_REPORT_SCHEMA",
    "WINDOWS_HOST_PILOT_LIVE_CONFIRMATION",
    "WINDOWS_HOST_PILOT_DEFAULT_ON",
    "WINDOWS_HOST_PILOT_LIVE_INPUT_DEFAULT",
    "WINDOW_FOREGROUND_PROBE_SCHEMA",
    "WINDOW_FOREGROUND_PROBE_JSON",
    "WINDOW_FOREGROUND_PROBE_TXT",
    "make_guarded_game_pilot_windows_host_request",
    "run_guarded_game_pilot_windows_host_once",
    "run_guarded_game_pilot_windows_host_self_test",
    "run_windows_live_trial",
    "validate_guarded_game_pilot_windows_host",
    "render_guarded_game_pilot_windows_host",
    "write_guarded_game_pilot_windows_host",
    "probe_foreground_window",
    "render_window_foreground_probe",
    "write_window_foreground_probe",
    "build_windows_window_resolver",
    "build_bound_mss_capture_adapter",
    "build_headless_template_detector",
    "build_input_service_dispatcher",
    "build_abort_file_state_probe",
]
