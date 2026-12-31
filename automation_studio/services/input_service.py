from __future__ import annotations

from contextlib import contextmanager
from copy import copy, deepcopy
from dataclasses import asdict, dataclass, field, fields, replace
from threading import RLock
from datetime import datetime, timezone
from typing import Any, Callable
import importlib.util
import math
import sys
import time

from automation_studio.background_work_diagnostics import observe_background_work
from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics

from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_ADMITTED,
    DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
    DISPATCH_PHASE_COMPLETED,
    DISPATCH_PHASE_FAILED,
    DISPATCH_PHASE_ISSUED,
    ensure_output_dispatch_lifecycle,
    output_dispatch_lifecycle_snapshot,
    transition_output_dispatch_lifecycle,
)
from automation_studio.output_dispatch_final_admission import (
    evaluate_output_dispatch_final_admission,
)
from automation_studio.services.process_integrity import (
    PARITY_TARGET_HIGHER,
    project_process_integrity_parity,
)
from automation_studio.input_backend_registry import (
    BROAD_MOUSE_ACTIONS,
    FOREGROUND_POINTER_MODES,
    RELATIVE_MOUSE_MOVE,
    InputBackendDescriptor,
    InputBackendDescriptorRegistry,
    default_input_backend_descriptor_registry,
    relative_mouse_params,
    valid_hotkey_hold,
)

KEYBOARD_INPUT_ACTIONS = {"key_press", "key_down", "key_up"}
ALL_KEYBOARD_INPUT_ACTIONS = {*KEYBOARD_INPUT_ACTIONS, "hotkey", "key_sequence", "type_text"}

_KEY_ALIASES = {
    " ": "space",
    "spacebar": "space",
    "空格": "space",
    "回车": "enter",
    "回車": "enter",
    "return": "enter",
    "esc": "esc",
    "escape": "esc",
    "删除": "delete",
    "退格": "backspace",
    "方向上": "up",
    "方向下": "down",
    "方向左": "left",
    "方向右": "right",
    "ctrl": "ctrl",
    "control": "ctrl",
    "win": "win",
    "windows": "win",
    "numpad0": "num0",
    "numpad1": "num1",
    "numpad2": "num2",
    "numpad3": "num3",
    "numpad4": "num4",
    "numpad5": "num5",
    "numpad6": "num6",
    "numpad7": "num7",
    "numpad8": "num8",
    "numpad9": "num9",
    "小键盘0": "num0",
    "小键盘1": "num1",
    "小键盘2": "num2",
    "小键盘3": "num3",
    "小键盘4": "num4",
    "小键盘5": "num5",
    "小键盘6": "num6",
    "小键盘7": "num7",
    "小键盘8": "num8",
    "小键盘9": "num9",
    "小鍵盤0": "num0",
    "小鍵盤1": "num1",
    "小鍵盤2": "num2",
    "小鍵盤3": "num3",
    "小鍵盤4": "num4",
    "小鍵盤5": "num5",
    "小鍵盤6": "num6",
    "小鍵盤7": "num7",
    "小鍵盤8": "num8",
    "小鍵盤9": "num9",
}

_PYAUTOGUI_PAUSE_LOCK = RLock()
_MISSING = object()
_SCANCODE_PRESS_ACTIONS = {"key_press", "key_sequence", "hotkey"}
_WIN32_SCANCODE_MODE = "win32_scancode"


def _key_press_release_evidence(metadata: dict[str, Any], action: str) -> dict[str, Any] | None:
    if action != "key_press":
        return None
    evidence = {
        "schema": "key_press_release_evidence_v0_1",
        "state": "no_down_accepted",
        "down_accepted": False,
        "up_confirmed": False,
    }
    metadata["key_press_release"] = evidence
    return evidence


def _output_transport_settings(metadata: dict[str, Any]) -> dict[str, Any]:
    value = metadata.get("output_transport_settings") if isinstance(metadata, dict) else None
    return dict(value) if isinstance(value, dict) else {}


def _bounded_ms_setting(
    settings: dict[str, Any],
    key: str,
    *,
    default: float | None,
    maximum: float = 1000.0,
) -> float | None:
    if key not in settings:
        return default
    try:
        value = float(settings.get(key))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value) or value < 0.0 or value > maximum:
        return default
    return value


_FOREGROUND_ACTIVATION_MAX_ATTEMPTS = 3
_FOREGROUND_ACTIVATION_SW_RESTORE = 9
_FOREGROUND_ACTIVATION_ASFW_ANY = 0xFFFFFFFF


def _set_ctypes_signature(function: Any, *, argtypes: list[Any] | None = None, restype: Any = None) -> None:
    """Best-effort Win32 signature declaration without constraining test doubles."""

    try:
        if argtypes is not None:
            function.argtypes = argtypes
        if restype is not None:
            function.restype = restype
    except Exception:
        # Unit-test doubles and alternate ctypes wrappers may not expose
        # writable ``argtypes`` / ``restype`` attributes.  The activation
        # algorithm does not depend on signature metadata in those cases.
        pass


def _confirm_exact_foreground_stable(
    get_foreground: Callable[[], Any],
    target_hwnd: int,
    *,
    metadata: dict[str, Any],
    stable_ms: float,
    poll_ms: float,
) -> tuple[bool, str]:
    """Require one exact foreground HWND to remain stable before physical issue."""

    required_ms = max(0.0, float(stable_ms or 0.0))
    poll = max(1.0, float(poll_ms or 25.0))
    stability = {
        "schema_version": "foreground_stability_barrier_v0_1",
        "hwnd": int(target_hwnd or 0),
        "required_stable_ms": required_ms,
        "poll_ms": poll,
        "observations": [],
        "applied_stable_ms": 0.0,
        "ok": required_ms <= 0.0,
    }
    metadata["foreground_stability"] = stability
    if required_ms <= 0.0:
        return True, ""

    elapsed = 0.0
    while elapsed < required_ms:
        delay_ms = min(poll, required_ms - elapsed)
        time.sleep(delay_ms / 1000.0)
        elapsed += delay_ms
        observed = int(get_foreground() or 0)
        stability["observations"].append(
            {"elapsed_ms": round(elapsed, 3), "foreground_hwnd": observed}
        )
        stability["applied_stable_ms"] = round(elapsed, 3)
        if observed != int(target_hwnd):
            stability["error"] = (
                f"foreground changed during stability barrier: "
                f"expected={int(target_hwnd)} actual={observed}"
            )
            stability["ok"] = False
            return False, str(stability["error"])

    stability["ok"] = True
    return True, ""


def _exact_foreground_preissue_check(
    hwnd: int,
    *,
    metadata: dict[str, Any],
) -> tuple[bool, str]:
    """Revalidate the exact foreground HWND at the irreversible issue boundary."""

    target_hwnd = int(hwnd or 0)
    check = {
        "schema_version": "foreground_preissue_check_v0_1",
        "expected_hwnd": target_hwnd,
        "observed_hwnd": 0,
        "ok": False,
    }
    metadata["foreground_preissue_check"] = check
    if target_hwnd <= 0:
        check["error"] = "exact foreground hwnd is missing"
        return False, str(check["error"])
    try:
        import ctypes

        user32 = ctypes.windll.user32
        get_foreground = getattr(user32, "GetForegroundWindow", None)
        if not callable(get_foreground):
            check["error"] = "GetForegroundWindow unavailable"
            return False, str(check["error"])
        observed = int(get_foreground() or 0)
    except Exception as exc:  # pragma: no cover - platform specific
        check["error"] = f"{type(exc).__name__}:{exc}"
        return False, str(check["error"])

    check["observed_hwnd"] = observed
    check["ok"] = observed == target_hwnd
    if not check["ok"]:
        check["error"] = (
            f"foreground changed before issue: expected={target_hwnd} actual={observed}"
        )
        return False, str(check["error"])
    return True, ""


def _current_foreground_verify_only_check(
    hwnd: int,
    *,
    metadata: dict[str, Any],
    phase: str,
) -> tuple[bool, str]:
    """Verify that the bound target is already foreground without activating it.

    This deliberately performs no BringWindowToTop / SetForegroundWindow /
    SetActiveWindow / AttachThreadInput call.  It exists to preserve the
    predecessor's current-foreground input semantics while keeping the current
    ProductWindowTarget exact-HWND safety boundary.
    """

    target_hwnd = int(hwnd or 0)
    evidence = metadata.get("foreground_activation")
    if not isinstance(evidence, dict) or evidence.get("method") != "current_foreground_verify_only":
        evidence = {
            "schema_version": "current_foreground_verify_only_v0_1",
            "hwnd": target_hwnd,
            "foreground_activation_mode": "verify_only",
            "configured_settle_ms": 0.0,
            "applied_settle_ms": 0.0,
            "activation_attempted": False,
            "activation_api_called": False,
            "activation_apis_called": [],
            "attach_thread_input_used": False,
            "detach_complete": True,
            "method": "current_foreground_verify_only",
            "checks": [],
            "ok": False,
        }
        metadata["foreground_activation"] = evidence

    ok, error = _exact_foreground_preissue_check(target_hwnd, metadata=metadata)
    preissue = metadata.get("foreground_preissue_check")
    preissue = dict(preissue) if isinstance(preissue, dict) else {}
    observed = int(preissue.get("observed_hwnd", 0) or 0)
    checks = evidence.setdefault("checks", [])
    if isinstance(checks, list):
        checks.append(
            {
                "phase": str(phase or "verify"),
                "expected_hwnd": target_hwnd,
                "observed_hwnd": observed,
                "ok": bool(ok),
                "error": str(error or ""),
            }
        )
    if "foreground_hwnd_before" not in evidence:
        evidence["foreground_hwnd_before"] = observed
    evidence["foreground_hwnd_after"] = observed
    evidence["preissue_exact_hwnd_ok"] = bool(ok)
    evidence["ok"] = bool(ok)
    if error:
        evidence["error"] = str(error)
    else:
        evidence.pop("error", None)
    return bool(ok), str(error or "")


@observe_background_work("input.foreground_activation", counter="activation_attempts")
def _activate_foreground_window_bounded(
    hwnd: int,
    *,
    metadata: dict[str, Any],
    settle_ms: float,
    stable_ms: float = 0.0,
    stable_poll_ms: float = 25.0,
    mode: str,
) -> tuple[bool, str]:
    """Bring one exact HWND to the foreground using a bounded Win32 sequence.

    ``SetForegroundWindow`` is intentionally not treated as truth: Windows may
    reject foreground stealing even when the call itself succeeds.  Every
    attempt therefore ends with an exact ``GetForegroundWindow`` comparison.

    The first attempt is non-invasive beyond restore/top/foreground calls.  If
    Windows still refuses the transition, later bounded attempts temporarily
    attach the caller, foreground and target input queues.  All successful
    attachments are detached in ``finally`` before returning.  Failure remains
    fail-closed; callers must not issue physical input unless this helper
    returns ``True``.
    """

    import ctypes

    target_hwnd = int(hwnd or 0)
    activation: dict[str, Any] = {
        "schema_version": "bounded_foreground_activation_v0_2",
        "hwnd": target_hwnd,
        "foreground_activation_mode": str(mode or "if_needed"),
        "configured_settle_ms": float(settle_ms),
        "applied_settle_ms": 0.0,
        "activation_attempted": False,
        "activation_skipped_already_foreground": False,
        "bounded_attempt_limit": _FOREGROUND_ACTIVATION_MAX_ATTEMPTS,
        "attempts": [],
        "attach_thread_input_used": False,
        "detach_complete": True,
        "ok": False,
        "method": "bounded_win32_foreground_activation",
    }
    metadata["foreground_activation"] = activation
    if target_hwnd <= 0:
        activation["error"] = "no hwnd provided"
        return False, "no hwnd provided"

    try:
        user32 = ctypes.windll.user32
        kernel32 = getattr(ctypes.windll, "kernel32", None)
    except Exception as exc:  # pragma: no cover - platform specific
        activation["error"] = str(exc)
        return False, str(exc)

    # Pointer-sized declarations matter on 64-bit Windows.  They are applied
    # best-effort so existing test doubles remain lightweight.
    try:
        from ctypes import wintypes
    except Exception:  # pragma: no cover - exotic ctypes builds
        wintypes = None
    if wintypes is not None:
        _set_ctypes_signature(getattr(user32, "GetForegroundWindow", None), restype=wintypes.HWND)
        _set_ctypes_signature(getattr(user32, "IsIconic", None), argtypes=[wintypes.HWND], restype=wintypes.BOOL)
        _set_ctypes_signature(
            getattr(user32, "ShowWindow", None),
            argtypes=[wintypes.HWND, ctypes.c_int],
            restype=wintypes.BOOL,
        )
        _set_ctypes_signature(
            getattr(user32, "BringWindowToTop", None),
            argtypes=[wintypes.HWND],
            restype=wintypes.BOOL,
        )
        _set_ctypes_signature(
            getattr(user32, "SetForegroundWindow", None),
            argtypes=[wintypes.HWND],
            restype=wintypes.BOOL,
        )
        _set_ctypes_signature(
            getattr(user32, "AllowSetForegroundWindow", None),
            argtypes=[wintypes.DWORD],
            restype=wintypes.BOOL,
        )
        _set_ctypes_signature(
            getattr(user32, "GetWindowThreadProcessId", None),
            argtypes=[wintypes.HWND, ctypes.c_void_p],
            restype=wintypes.DWORD,
        )
        _set_ctypes_signature(
            getattr(user32, "AttachThreadInput", None),
            argtypes=[wintypes.DWORD, wintypes.DWORD, wintypes.BOOL],
            restype=wintypes.BOOL,
        )
        if kernel32 is not None:
            _set_ctypes_signature(
                getattr(kernel32, "GetCurrentThreadId", None),
                restype=wintypes.DWORD,
            )

    get_foreground = getattr(user32, "GetForegroundWindow", None)
    if not callable(get_foreground):
        activation["error"] = "GetForegroundWindow unavailable"
        return False, "GetForegroundWindow unavailable"

    before = int(get_foreground() or 0)
    activation["foreground_hwnd_before"] = before
    activation["foreground_hwnd_after"] = before
    if str(mode or "if_needed") == "if_needed" and before == target_hwnd:
        # No transition happened, so do not add a per-action dwell penalty.
        # The irreversible backend boundary still performs an exact foreground
        # HWND recheck immediately before physical issue.
        activation.update({
            "activation_skipped_already_foreground": True,
            "ok": True,
            "method": "GetForegroundWindow(already_foreground)",
        })
        metadata["foreground_stability"] = {
            "schema_version": "foreground_stability_barrier_v0_1",
            "hwnd": target_hwnd,
            "required_stable_ms": float(stable_ms or 0.0),
            "poll_ms": float(stable_poll_ms or 25.0),
            "observations": [],
            "applied_stable_ms": 0.0,
            "ok": True,
            "skipped_reason": "target_already_foreground_no_transition",
        }
        return True, ""

    activation["activation_attempted"] = True
    allow_set_foreground = getattr(user32, "AllowSetForegroundWindow", None)
    if callable(allow_set_foreground):
        try:
            activation["allow_set_foreground_window_returned"] = bool(
                allow_set_foreground(_FOREGROUND_ACTIVATION_ASFW_ANY)
            )
        except Exception as exc:
            activation["allow_set_foreground_window_error"] = str(exc)

    get_current_tid = getattr(kernel32, "GetCurrentThreadId", None) if kernel32 is not None else None
    get_window_tid = getattr(user32, "GetWindowThreadProcessId", None)
    attach_thread_input = getattr(user32, "AttachThreadInput", None)
    current_tid = 0
    if callable(get_current_tid):
        try:
            current_tid = int(get_current_tid() or 0)
        except Exception:
            current_tid = 0
    original_foreground_tid = 0
    if callable(get_window_tid) and before:
        try:
            original_foreground_tid = int(get_window_tid(before, None) or 0)
        except Exception:
            original_foreground_tid = 0
    target_tid = 0
    if callable(get_window_tid):
        try:
            target_tid = int(get_window_tid(target_hwnd, None) or 0)
        except Exception:
            target_tid = 0
    activation["current_thread_id"] = current_tid
    activation["original_foreground_thread_id"] = original_foreground_tid
    activation["target_thread_id"] = target_tid

    total_sleep_ms = 0.0
    last_after = before
    last_error = "foreground activation did not reach target hwnd"
    for attempt_index in range(1, _FOREGROUND_ACTIVATION_MAX_ATTEMPTS + 1):
        attempt_before = int(get_foreground() or 0)
        if attempt_before == target_hwnd:
            activation.update({
                "foreground_hwnd_after": target_hwnd,
                "applied_settle_ms": total_sleep_ms,
                "ok": True,
                "successful_attempt": attempt_index - 1,
            })
            return True, ""

        attempt: dict[str, Any] = {
            "attempt": attempt_index,
            "foreground_hwnd_before": attempt_before,
            "phase": "direct" if attempt_index == 1 else "attached_retry",
            "attachments": [],
        }
        activation["attempts"].append(attempt)
        attachments: list[tuple[int, int]] = []
        detach_complete = True
        try:
            if attempt_index > 1 and callable(attach_thread_input) and current_tid and target_tid:
                current_foreground_tid = 0
                if callable(get_window_tid) and attempt_before:
                    try:
                        current_foreground_tid = int(get_window_tid(attempt_before, None) or 0)
                    except Exception:
                        current_foreground_tid = 0
                candidate_tids = [
                    original_foreground_tid,
                    current_foreground_tid,
                    target_tid,
                ]
                pairs: list[tuple[int, int]] = []
                for other_tid in candidate_tids:
                    if other_tid and other_tid != current_tid:
                        pair = (current_tid, other_tid)
                        if pair not in pairs:
                            pairs.append(pair)
                if original_foreground_tid and target_tid and original_foreground_tid != target_tid:
                    pair = (original_foreground_tid, target_tid)
                    if pair not in pairs:
                        pairs.append(pair)
                if current_foreground_tid and target_tid and current_foreground_tid != target_tid:
                    pair = (current_foreground_tid, target_tid)
                    if pair not in pairs:
                        pairs.append(pair)

                for source_tid, destination_tid in pairs:
                    row = {
                        "source_thread_id": source_tid,
                        "target_thread_id": destination_tid,
                        "attached": False,
                    }
                    try:
                        attached = bool(attach_thread_input(source_tid, destination_tid, True))
                        row["attached"] = attached
                        if attached:
                            attachments.append((source_tid, destination_tid))
                            activation["attach_thread_input_used"] = True
                    except Exception as exc:
                        row["error"] = str(exc)
                    attempt["attachments"].append(row)

            show_window = getattr(user32, "ShowWindow", None)
            is_minimized = getattr(user32, "IsIconic", None)
            if callable(show_window) and callable(is_minimized) and is_minimized(target_hwnd):
                try:
                    attempt["show_window_returned"] = bool(
                        show_window(target_hwnd, _FOREGROUND_ACTIVATION_SW_RESTORE)
                    )
                except Exception as exc:
                    attempt["show_window_error"] = str(exc)

            bring_to_top = getattr(user32, "BringWindowToTop", None)
            if callable(bring_to_top):
                try:
                    attempt["bring_window_to_top_returned"] = bool(bring_to_top(target_hwnd))
                except Exception as exc:
                    attempt["bring_window_to_top_error"] = str(exc)

            set_foreground = getattr(user32, "SetForegroundWindow", None)
            if not callable(set_foreground):
                attempt["set_foreground_error"] = "SetForegroundWindow unavailable"
            else:
                try:
                    attempt["set_foreground_returned"] = bool(set_foreground(target_hwnd))
                except Exception as exc:
                    attempt["set_foreground_error"] = str(exc)

        finally:
            if attachments and callable(attach_thread_input):
                for source_tid, destination_tid in reversed(attachments):
                    detached = False
                    try:
                        detached = bool(attach_thread_input(source_tid, destination_tid, False))
                    except Exception as exc:
                        attempt.setdefault("detach_errors", []).append(str(exc))
                    if not detached:
                        detach_complete = False
                attempt["detach_complete"] = detach_complete
                activation["detach_complete"] = bool(
                    activation.get("detach_complete", True) and detach_complete
                )
        if not detach_complete:
            last_error = "foreground activation could not detach input queues"
            attempt["error"] = last_error
            break
        if settle_ms > 0.0:
            time.sleep(settle_ms / 1000.0)
            total_sleep_ms += settle_ms
        last_after = int(get_foreground() or 0)
        attempt["foreground_hwnd_after"] = last_after
        attempt["ok"] = last_after == target_hwnd
        if not attempt["ok"]:
            last_error = f"foreground hwnd mismatch after activation: expected={target_hwnd} actual={last_after}"
            continue
        stable_ok, stable_error = _confirm_exact_foreground_stable(
            get_foreground, target_hwnd, metadata=metadata, stable_ms=stable_ms, poll_ms=stable_poll_ms,
        )
        attempt["foreground_stability_ok"] = bool(stable_ok)
        if stable_ok:
            activation.update({
                "foreground_hwnd_after": last_after,
                "applied_settle_ms": total_sleep_ms,
                "set_foreground_returned": attempt.get("set_foreground_returned"),
                "bring_window_to_top_returned": attempt.get("bring_window_to_top_returned"),
                "show_window_returned": attempt.get("show_window_returned"),
                "successful_attempt": attempt_index,
                "ok": True,
            })
            return True, ""
        last_error = stable_error
        attempt["error"] = stable_error

    activation.update({
        "foreground_hwnd_after": last_after,
        "applied_settle_ms": total_sleep_ms,
        "ok": False,
        "error": last_error,
    })
    if activation.get("attempts"):
        last_attempt = activation["attempts"][-1]
        activation["set_foreground_returned"] = last_attempt.get("set_foreground_returned")
        activation["bring_window_to_top_returned"] = last_attempt.get("bring_window_to_top_returned")
        activation["show_window_returned"] = last_attempt.get("show_window_returned")
    return False, last_error


@contextmanager
def _pyautogui_pause_scope(pyautogui: Any, metadata: dict[str, Any]):
    """Apply one OutputTransport-owned PyAutoGUI pause override safely.

    PyAutoGUI exposes its post-call delay through the process-global ``PAUSE``
    value.  The product owns exactly one input dispatcher at a time, but this
    lock and restore boundary still prevents the authored transport setting
    from leaking into unrelated calls or later runs.  Missing settings preserve
    PyAutoGUI's existing behavior exactly.
    """

    settings = _output_transport_settings(metadata)
    requested_ms = _bounded_ms_setting(
        settings,
        "post_action_pause_ms",
        default=None,
    )
    timing = metadata.setdefault("output_transport_timing", {})
    if not isinstance(timing, dict):
        timing = {}
        metadata["output_transport_timing"] = timing
    timing.update({
        "schema_version": "output_transport_dispatch_timing_v0_1",
        "post_action_pause_override_requested_ms": requested_ms,
        "post_action_pause_override_applied": False,
    })
    if requested_ms is None:
        yield
        return

    with _PYAUTOGUI_PAUSE_LOCK:
        previous = getattr(pyautogui, "PAUSE", _MISSING)
        try:
            pyautogui.PAUSE = requested_ms / 1000.0
        except Exception as exc:
            timing["post_action_pause_override_error"] = str(exc)
            yield
            return
        timing["post_action_pause_override_applied"] = True
        timing["post_action_pause_effective_ms"] = requested_ms
        if previous is not _MISSING:
            try:
                timing["post_action_pause_previous_ms"] = float(previous) * 1000.0
            except (TypeError, ValueError):
                timing["post_action_pause_previous_ms"] = None
        try:
            yield
        finally:
            try:
                if previous is _MISSING:
                    delattr(pyautogui, "PAUSE")
                else:
                    pyautogui.PAUSE = previous
                timing["post_action_pause_restored"] = True
            except Exception as exc:
                timing["post_action_pause_restored"] = False
                timing["post_action_pause_restore_error"] = str(exc)


_LITERAL_TEXT_DISPATCH_SCHEMA = "literal_text_dispatch_v0_1"
_LITERAL_TEXT_DISPATCH_CONTRACT = "type_text_exact_literal_fidelity_v0_1"
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_INPUT_KEYBOARD = 1


def _utf16_code_units(character: str) -> list[int]:
    """Return the exact UTF-16 code units required by Windows KEYEVENTF_UNICODE."""

    raw = str(character).encode("utf-16-le", errors="surrogatepass")
    return [int.from_bytes(raw[index:index + 2], "little") for index in range(0, len(raw), 2)]


def _windows_send_input_types():
    import ctypes
    from ctypes import wintypes

    ulong_ptr = wintypes.WPARAM

    class _MouseInput(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class _KeyboardInput(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class _HardwareInput(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _InputUnion(ctypes.Union):
        _fields_ = [
            ("mi", _MouseInput),
            ("ki", _KeyboardInput),
            ("hi", _HardwareInput),
        ]

    class _Input(ctypes.Structure):
        _anonymous_ = ("union",)
        _fields_ = [("type", wintypes.DWORD), ("union", _InputUnion)]

    return _Input, _MouseInput, _KeyboardInput


def _send_windows_unicode_units(code_units: list[int]) -> int:
    """Emit literal UTF-16 units through Win32 SendInput, independently of layout."""
    if not code_units:
        return 0
    import ctypes

    _Input, _, _KeyboardInput = _windows_send_input_types()
    events = (_Input * (len(code_units) * 2))()
    event_index = 0
    for unit in code_units:
        scan = int(unit) & 0xFFFF
        events[event_index].type = _INPUT_KEYBOARD
        events[event_index].ki = _KeyboardInput(
            wVk=0,
            wScan=scan,
            dwFlags=_KEYEVENTF_UNICODE,
            time=0,
            dwExtraInfo=0,
        )
        event_index += 1
        events[event_index].type = _INPUT_KEYBOARD
        events[event_index].ki = _KeyboardInput(
            wVk=0,
            wScan=scan,
            dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP,
            time=0,
            dwExtraInfo=0,
        )
        event_index += 1

    expected = len(events)
    inserted = int(ctypes.windll.user32.SendInput(expected, events, ctypes.sizeof(_Input)) or 0)
    if inserted != expected:
        error_code = int(ctypes.get_last_error() or 0)
        raise OSError(
            error_code,
            f"SendInput Unicode text emission was partial: inserted={inserted} expected={expected}",
        )
    return inserted


def _send_windows_mouse_buttons(
    button: str, phases: tuple[int, ...], metadata: dict[str, Any],
) -> None:
    """Issue checked button packets inside the admitted foreground transport."""
    import ctypes

    input_type, mouse_type, _ = _windows_send_input_types()
    down, up, mouse_data = {
        "left": (0x0002, 0x0004, 0),
        "right": (0x0008, 0x0010, 0),
        "middle": (0x0020, 0x0040, 0),
        "x1": (0x0080, 0x0100, 1),
        "x2": (0x0080, 0x0100, 2),
    }[button]
    events = (input_type * len(phases))()
    for event, phase in zip(events, phases):
        event.type = 0  # INPUT_MOUSE
        event.mi = mouse_type(mouseData=mouse_data, dwFlags=(down, up)[phase])
    send_input = ctypes.windll.user32.SendInput
    inserted = int(send_input(len(events), events, ctypes.sizeof(input_type)) or 0)
    if phases == (0, 1):
        # If Windows only accepted the down packet, finish its paired release
        # here within the original atomic primitive.
        released = inserted == 2
        if inserted == 1:
            released = int(send_input(1, ctypes.byref(events[1]), ctypes.sizeof(input_type)) or 0) == 1
        metadata["mouse_click_release"] = {"down_accepted": inserted > 0, "up_confirmed": released}
    if inserted != len(events):
        device = "side button" if mouse_data else "mouse button"
        raise OSError(f"SendInput {device} partial: button={button} inserted={inserted} expected={len(events)}")


def _send_windows_xbutton(button: str, phases: tuple[int, ...], metadata: dict[str, Any]) -> None:
    _send_windows_mouse_buttons(button, tuple({0x0080: 0, 0x0100: 1}[phase] for phase in phases), metadata)


def _move_windows_physical_pointer(x: int, y: int) -> None:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    point = wintypes.POINT()
    ctypes.set_last_error(0)
    if not user32.SetPhysicalCursorPos(x, y):
        if ctypes.get_last_error() == 5:
            raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_UIPI_DENIED")
        raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_FAILED")
    if not user32.GetPhysicalCursorPos(ctypes.byref(point)):
        raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_FAILED")
    if (point.x, point.y) != (x, y):
        raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH")


def _foreground_pointer_mode(settings: dict[str, Any]) -> str:
    mode = settings.get("pointer_mode", "set_cursor_pos")
    if mode not in FOREGROUND_POINTER_MODES:
        raise ValueError("FOREGROUND_POINTER_MODE_INVALID")
    if mode != "set_cursor_pos" and sys.platform != "win32":
        raise RuntimeError("SENDINPUT_POINTER_WINDOWS_ONLY")
    return mode


def _send_windows_mouse_motion(user32, packet, mouse_type, dx, dy, flags, *, data=0):
    import ctypes

    packet.mi = mouse_type(dx=dx, dy=dy, dwFlags=flags, mouseData=data)
    ctypes.set_last_error(0)
    if user32.SendInput(1, ctypes.byref(packet), ctypes.sizeof(packet)) != 1:
        if ctypes.get_last_error() == 5:
            raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_UIPI_DENIED")
        raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_FAILED")


def _windows_physical_cursor_pos(user32) -> tuple[int, int]:
    import ctypes
    from ctypes import wintypes

    point = wintypes.POINT()
    if not user32.GetPhysicalCursorPos(ctypes.byref(point)):
        raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_FAILED")
    return point.x, point.y


def _move_windows_sendinput_pointer(
    x: int, y: int, *, relative: bool, check: Callable[[], None],
) -> tuple[int, int]:
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    # SM_X/Y/CX/CYVIRTUALSCREEN, in physical desktop pixels.
    left, top, width, height = (user32.GetSystemMetrics(index) for index in (76, 77, 78, 79))
    if not (left <= x < left + width and top <= y < top + height):
        raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH")
    input_type, mouse_type, _ = _windows_send_input_types()
    packet = input_type(type=0)  # INPUT_MOUSE

    def send(dx, dy, flags):
        _send_windows_mouse_motion(user32, packet, mouse_type, dx, dy, flags)

    def reached(px, py):
        return (abs(x - px) <= 1 and abs(y - py) <= 1
                and left <= px < left + width and top <= py < top + height)

    if relative:
        def step_for(delta, sent, moved):
            if abs(delta) <= 1:
                return 0
            # Windows can scale relative counts by pointer speed and acceleration.
            estimate = round(abs(delta * sent / moved)) if sent and moved else abs(delta)
            return int(math.copysign(max(1, estimate), delta))

        px, py = _windows_physical_cursor_pos(user32)
        dx = dy = moved_x = moved_y = 0
        for _ in range(8):
            check()
            if reached(px, py):
                return px, py
            dx = step_for(x - px, dx, moved_x)
            dy = step_for(y - py, dy, moved_y)
            send(dx, dy, 0x0001)  # MOUSEEVENTF_MOVE
            next_x, next_y = _windows_physical_cursor_pos(user32)
            moved_x, moved_y = next_x - px, next_y - py
            px, py = next_x, next_y
    else:
        check()
        # Address the centre of the destination pixel in Win32's 65536-bin grid.
        send(((2 * (x - left) + 1) * 32768) // width,
             ((2 * (y - top) + 1) * 32768) // height,
             0x0001 | 0x8000 | 0x4000)  # MOVE | ABSOLUTE | VIRTUALDESK
        px, py = _windows_physical_cursor_pos(user32)
    if not reached(px, py):
        raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH")
    return px, py


def _emit_literal_text_exact(
    pyautogui: Any,
    *,
    text: str,
    interval: float,
    metadata: dict[str, Any],
    wait_for_input: Callable[[float], None] | None = None,
) -> None:
    """Emit a ``type_text`` payload without changing its literal characters.

    On Windows the product uses Unicode ``SendInput`` packets so Caps Lock, the
    active keyboard layout and Shift state cannot invert or remap authored text.
    Raw key actions continue to use PyAutoGUI and therefore keep their physical
    keyboard semantics.  Other platforms retain the existing PyAutoGUI path.
    """

    value = str(text)
    delay = max(0.0, float(interval or 0.0))
    dispatch = {
        "schema_version": _LITERAL_TEXT_DISPATCH_SCHEMA,
        "contract": _LITERAL_TEXT_DISPATCH_CONTRACT,
        "requested_text_length": len(value),
        "exact_literal_requested": True,
        "completed": False,
        "mode": "",
        "characters_emitted": 0,
        "utf16_code_units_emitted": 0,
        "caps_lock_agnostic": False,
        "keyboard_layout_agnostic": False,
    }
    metadata["literal_text_dispatch"] = dispatch

    if sys.platform == "win32":
        dispatch["mode"] = "windows_unicode_sendinput"
        dispatch["caps_lock_agnostic"] = True
        dispatch["keyboard_layout_agnostic"] = True
        dispatch["pyautogui_write_bypassed"] = True
        for character in value:
            if wait_for_input is not None:
                wait_for_input(0)
            fail_safe = getattr(pyautogui, "failSafeCheck", None)
            if callable(fail_safe):
                fail_safe()
            units = _utf16_code_units(character)
            _send_windows_unicode_units(units)
            dispatch["characters_emitted"] = int(dispatch["characters_emitted"]) + 1
            dispatch["utf16_code_units_emitted"] = int(dispatch["utf16_code_units_emitted"]) + len(units)
            if delay > 0.0:
                (wait_for_input or time.sleep)(delay)

        # ``pyautogui.write`` applies the process PAUSE once after the public
        # call.  Preserve that timing contract even though the Windows literal
        # primitive bypasses its character mapper.
        try:
            post_pause = max(0.0, float(getattr(pyautogui, "PAUSE", 0.0) or 0.0))
        except (TypeError, ValueError):
            post_pause = 0.0
        if post_pause > 0.0:
            time.sleep(post_pause)
        dispatch["post_call_pause_ms"] = post_pause * 1000.0
    else:
        dispatch["mode"] = "pyautogui_write_compat"
        dispatch["pyautogui_write_bypassed"] = False
        pyautogui.write(value, interval=delay)
        dispatch["characters_emitted"] = len(value)

    dispatch["completed"] = True


WINDOWS_SIDED_MODIFIER_VKS = {
    "shiftleft": 0xA0,
    "shiftright": 0xA1,
    "ctrlleft": 0xA2,
    "ctrlright": 0xA3,
    "altleft": 0xA4,
    "altright": 0xA5,
}

_COMMON_KEYBOARD_KEYS = {
    *(chr(c) for c in range(ord("a"), ord("z") + 1)),
    *(str(i) for i in range(10)),
    *(f"num{i}" for i in range(10)),
    *(f"f{i}" for i in range(1, 25)),
    "enter", "esc", "space", "tab", "backspace", "delete", "del", "insert",
    "home", "end", "pageup", "pagedown", "up", "down", "left", "right",
    "shift", "ctrl", "alt", "win", "command", "option",
    *WINDOWS_SIDED_MODIFIER_VKS,
    "capslock", "numlock", "scrolllock", "printscreen", "pause",
    "add", "subtract", "multiply", "divide", "decimal", "separator",
    "volumeup", "volumedown", "volumemute",
    "browserback", "browserforward", "browserrefresh", "browserstop",
    "browsersearch", "browserfavorites", "browserhome",
}




def _rect_from_metadata(value: Any) -> dict[str, int] | None:
    """Normalize a rect-like metadata payload into screen-space left/top/right/bottom.

    Accepted forms:
      {left, top, right, bottom}
      {x, y, width, height}
      {x, y, w, h}
    """
    if not isinstance(value, dict):
        return None
    try:
        if all(k in value for k in ("left", "top", "right", "bottom")):
            left = int(value.get("left", 0) or 0)
            top = int(value.get("top", 0) or 0)
            right = int(value["right"])
            bottom = int(value["bottom"])
        else:
            left = int(value.get("x", 0) or 0)
            top = int(value.get("y", 0) or 0)
            width = int(value.get("width", value.get("w", 0)) or 0)
            height = int(value.get("height", value.get("h", 0)) or 0)
            right = left + width
            bottom = top + height
    except Exception:
        return None
    return {
        "left": left,
        "top": top,
        "right": right,
        "bottom": bottom,
        "width": max(0, right - left),
        "height": max(0, bottom - top),
    }


def _window_payload_from_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    window = metadata.get("bound_window") if isinstance(metadata.get("bound_window"), dict) else {}
    rect = _rect_from_metadata(window.get("rect") if isinstance(window, dict) else None)
    client_rect = _rect_from_metadata(window.get("client_rect") if isinstance(window, dict) else None)
    if client_rect is None:
        # Allow compact test payloads to pass the client rect directly.
        client_rect = _rect_from_metadata(metadata.get("client_rect"))
    if rect is None:
        rect = _rect_from_metadata(metadata.get("window_rect"))
    return {
        "hwnd": int(window.get("hwnd", metadata.get("hwnd", 0)) or 0) if isinstance(window, dict) else int(metadata.get("hwnd", 0) or 0),
        "title": str(window.get("title", metadata.get("window_title", "")) or "") if isinstance(window, dict) else str(metadata.get("window_title", "") or ""),
        "class_name": str(window.get("class_name", "") or "") if isinstance(window, dict) else "",
        "rect": rect,
        "client_rect": client_rect,
    }


def _source_region_from_metadata(metadata: dict[str, Any]) -> dict[str, Any] | None:
    target = metadata.get("action_target") if isinstance(metadata.get("action_target"), dict) else {}
    candidates: list[Any] = []
    if isinstance(target, dict):
        candidates.append(target.get("source_region"))
        target_meta = target.get("metadata")
        if isinstance(target_meta, dict):
            candidates.append(target_meta.get("source_region"))
            rec = target_meta.get("recognition")
            if isinstance(rec, dict):
                candidates.append(rec.get("source_region"))
    candidates.append(metadata.get("source_region"))
    for candidate in candidates:
        if isinstance(candidate, dict):
            return candidate
    return None


def resolve_bound_window_target_to_screen(
    *,
    x: int | None,
    y: int | None,
    coordinate_space: str,
    metadata: dict[str, Any],
) -> tuple[int | None, int | None, str, dict[str, Any], list[str], str]:
    """Resolve a target point into screen coordinates for bound-foreground output.

    This deliberately stays in the safe foreground-output layer.  It does not
    send window messages and does not claim background input.  It only converts
    ActionTarget coordinates to the physical screen point used by the backend
    after the bound window is foregrounded.
    """
    warnings: list[str] = []
    raw_space = str(coordinate_space or "screen")
    space = "window_client" if raw_space == "window" else raw_space
    window = _window_payload_from_metadata(metadata)
    client_rect = window.get("client_rect") if isinstance(window, dict) else None
    requested_xy = {"x": int(x or 0), "y": int(y or 0)} if x is not None and y is not None else None
    transform: dict[str, Any] = {
        "schema_version": "bound_window_target_transform_v1",
        "input": {"x": int(x or 0), "y": int(y or 0), "coordinate_space": space} if requested_xy is not None else None,
        "output": None,
        "target_space_before": space,
        "target_space_after": "screen",
        "window": window,
        "applied_client_offset": False,
        "applied_region_offset": False,
        "mode": "unresolved",
        "background": False,
        "note": "Client and region offsets resolve to physical virtual-desktop pixels.",
    }
    if x is None or y is None:
        return None, None, space, transform, warnings, "mouse target is missing x/y"

    sx = int(x or 0)
    sy = int(y or 0)
    current_space = space

    if current_space == "source":
        current_space = "screen"
        warnings.append("coordinate_space=source is treated as screen by OutputBackend v1.1 unless an upstream target_convert_space node resolves it first.")

    if current_space == "region":
        region = _source_region_from_metadata(metadata)
        if not isinstance(region, dict):
            return None, None, space, transform, warnings, "coordinate_space=region requires source_region metadata"
        try:
            rx = int(region.get("x", 0) or 0)
            ry = int(region.get("y", 0) or 0)
        except Exception:
            return None, None, space, transform, warnings, "source_region has invalid x/y"
        sx += rx
        sy += ry
        current_space = str(region.get("coordinate_space", region.get("space", "window_client")) or "window_client")
        current_space = "window_client" if current_space == "window" else current_space
        transform["applied_region_offset"] = True
        transform["source_region"] = dict(region)
        transform["region_offset"] = {"x": rx, "y": ry, "coordinate_space": current_space}

    if current_space == "capture":
        # Bound capture previews use client-relative pixels.  This is still a
        # foreground-output conversion; real capture lifecycle will refine it
        # once CaptureBroker/CoordinateLifecycle are promoted.
        current_space = "window_client"
        warnings.append("coordinate_space=capture is treated as window_client for bound foreground output.")

    if current_space == "window_client":
        if not isinstance(client_rect, dict):
            return None, None, space, transform, warnings, "bound window client_rect is required for window_client -> screen conversion"
        sx += int(client_rect.get("left", 0) or 0)
        sy += int(client_rect.get("top", 0) or 0)
        transform["applied_client_offset"] = True
        transform["client_offset"] = {"x": int(client_rect.get("left", 0) or 0), "y": int(client_rect.get("top", 0) or 0)}
        transform["mode"] = "window_client_to_screen"
    elif current_space == "screen":
        transform["mode"] = "screen_identity"
    else:
        return None, None, space, transform, warnings, f"unsupported coordinate_space for bound output: {current_space}"

    transform["intermediate_space"] = current_space
    transform["output"] = {"x": int(sx), "y": int(sy), "coordinate_space": "screen"}
    return int(sx), int(sy), "screen", transform, warnings, ""


def normalize_keyboard_key(key: str) -> str:
    raw = str(key or "").strip()
    lowered = raw.lower()
    return _KEY_ALIASES.get(lowered, lowered)


def validate_keyboard_request(request: InputRequest) -> tuple[bool, str, dict[str, Any]]:
    if request.action not in KEYBOARD_INPUT_ACTIONS:
        return True, "", {}
    original = str(request.key or "")
    normalized = normalize_keyboard_key(original)
    metadata = {
        "original_key": original,
        "normalized_key": normalized,
        "duration": float(request.duration or 0.0),
        "allowed_examples": ["a", "f", "enter", "space", "esc", "tab", "up", "down", "left", "right", "f1", "num1"],
    }
    if not normalized:
        return False, "按键为空：key_press/key_down/key_up 需要填写按键名。", metadata
    if len(normalized) == 1 and normalized.isprintable():
        return True, "", metadata
    if normalized in _COMMON_KEYBOARD_KEYS:
        return True, "", metadata
    return False, f"不支持的按键名：{original}。请使用 a / f / enter / space / esc / tab / up / down / left / right / f1 / num1 等 PyAutoGUI 风格按键名。", metadata


def _run_dispatch_final_admission(
    request: "InputRequest",
    metadata: dict[str, Any],
    *,
    preparation_complete: bool = True,
) -> dict[str, Any] | None:
    """Evaluate one run-scoped exact pre-issue guard without dispatching input.

    The serialized ActionTarget policy is always enforced by InputService.
    A run-scoped callback may additionally supply a non-blocking latest-scene
    check without entering serializable metadata.  Evaluation occurs at the
    last Python boundary before the backend primitive; any callback error fails
    closed.
    """

    validator = request.dispatch_final_admission
    issue_boundary = time.monotonic()
    try:
        # Host-owned timing restriction, never a serialized input grant.
        # Early scoped preflight must not start a physical hold; only the
        # backend's post-preparation issue boundary may do that.
        prepared = request.dispatch_preparation_completed
        ready = prepared(issue_boundary) if preparation_complete and prepared is not None else None
        if preparation_complete and prepared is not None and not isinstance(ready, dict):
            raise TypeError("dispatch preparation restriction must return an admission object")
        raw = ready if isinstance(ready, dict) and ready.get("admitted") is not True else (
            validator(issue_boundary)
            if validator is not None
            else evaluate_output_dispatch_final_admission(
                metadata,
                issue_boundary_monotonic=issue_boundary,
            )
        )
        if hasattr(raw, "to_dict") and callable(raw.to_dict):
            payload = dict(raw.to_dict())
        elif isinstance(raw, dict):
            payload = dict(raw)
        else:
            payload = {
                "ok": False,
                "admitted": False,
                "outcome": "cancelled_before_issue",
                "reason": f"unsupported_final_admission_result:{type(raw).__name__}",
                "issue_boundary_monotonic": issue_boundary,
                "schema_version": "output_dispatch_final_admission_result_v0_1",
                "contract": "transport_neutral_exact_pre_issue_source_age_deadline_generation_target_guard_v0_1",
                "real_input": False,
            }
        # Count the cost of outer host restrictions as well as the inner scene
        # gate. A repeated timing check may reject, but can never renew a hold.
        if payload.get("admitted") is True and preparation_complete and prepared is not None:
            remaining = prepared(time.monotonic())
            if not isinstance(remaining, dict):
                raise TypeError("dispatch preparation restriction must return an admission object")
            if remaining.get("admitted") is not True:
                payload = dict(remaining)
    except Exception as exc:
        payload = {
            "ok": False,
            "admitted": False,
            "outcome": "cancelled_before_issue",
            "reason": f"final_admission_validator_failed:{type(exc).__name__}:{exc}",
            "issue_boundary_monotonic": issue_boundary,
            "schema_version": "output_dispatch_final_admission_result_v0_1",
            "contract": "transport_neutral_exact_pre_issue_source_age_deadline_generation_target_guard_v0_1",
            "real_input": False,
            "diagnostics": {"fail_closed": True},
        }
    payload.setdefault("issue_boundary_monotonic", issue_boundary)
    payload.setdefault("admitted", False)
    payload.setdefault("outcome", "admitted" if payload["admitted"] else "cancelled_before_issue")
    payload.setdefault("reason", "final_admission_admitted" if payload["admitted"] else "final_admission_rejected")
    metadata["output_dispatch_final_admission"] = dict(payload)
    if bool(payload.get("admitted", False)):
        return None
    if output_dispatch_lifecycle_snapshot(metadata).get("issued_at_monotonic") is not None:
        return payload
    transition_output_dispatch_lifecycle(
        metadata,
        DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
        transport_id=str(metadata.get("output_transport_id", request.backend) or request.backend),
        action=request.action,
        detail=str(payload.get("reason", "final admission rejected") or "final admission rejected"),
        timestamp_monotonic=float(payload.get("issue_boundary_monotonic", issue_boundary) or issue_boundary),
    )
    metadata["input_not_issued"] = True
    metadata["dispatch_cancelled_before_issue"] = True
    return payload


@dataclass
class InputRequest:
    """A normalized input-action request.

    V4.13 keeps real input disabled by default.  The first backend is a dry-run
    backend that records exactly what would be sent so RuntimePlan can start
    carrying input diagnostics without touching the user's mouse/keyboard.
    """

    action: str
    backend: str = "dry_run"
    x: int | None = None
    y: int | None = None
    button: str = "left"
    key: str = ""
    duration: float = 0.0
    coordinate_space: str = "screen"
    target_mode: str = "explicit"
    hwnd: int | None = None
    window_title: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    output_backend_v1: bool = True
    backend_capabilities: dict[str, Any] = field(default_factory=dict)
    risk_level: str = "safe"
    requires_foreground: bool = False
    foreground_activated: bool = False
    safety_confirmed: bool = False
    real_input_enabled: bool = False
    target_space_before: str = ""
    target_space_after: str = ""
    resolved_window: dict[str, Any] = field(default_factory=dict)
    activation_result: dict[str, Any] = field(default_factory=dict)
    dispatch_final_admission: Callable[[float], Any] | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    dispatch_preparation_completed: Callable[[float], Any] | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    interrupt_requested: Callable[[], bool] | None = field(default=None, repr=False, compare=False)
    pointer_landing_admitted: Callable[[tuple[int, int]], bool] | None = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            item.name: deepcopy(getattr(self, item.name))
            for item in fields(self)
            if item.name not in {"dispatch_final_admission", "dispatch_preparation_completed", "interrupt_requested",
                                 "pointer_landing_admitted"}
        }


@dataclass
class InputResult:
    schema_version: str = "input_result_v0"
    ok: bool = False
    action: str = ""
    backend: str = "dry_run"
    target_mode: str = "explicit"
    coordinate_space: str = "screen"
    requested_xy: dict[str, int] | None = None
    resolved_xy: dict[str, int] | None = None
    button: str = ""
    key: str = ""
    hwnd: int | None = None
    window_title: str = ""
    elapsed_ms: float = 0.0
    requires_admin: bool = False
    cursor_seized: bool = False
    background: bool = False
    dry_run: bool = True
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    fallback_chain: list[str] = field(default_factory=list)
    timestamp: str = ""
    backend_capabilities: dict[str, Any] = field(default_factory=dict)
    risk_level: str = "safe"
    requires_foreground: bool = False
    foreground_activated: bool = False
    safety_confirmed: bool = False
    real_input_enabled: bool = False
    output_backend_v1: bool = True
    target_space_before: str = ""
    target_space_after: str = ""
    resolved_window: dict[str, Any] = field(default_factory=dict)
    activation_result: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class InputBackend:
    """Technical backend implementation bound to canonical descriptor truth."""

    name = "base"

    @staticmethod
    def _wait_held_input(seconds: float, interrupt_requested: Callable[[], bool] | None) -> None:
        if interrupt_requested is None:
            time.sleep(seconds)
            return
        deadline = time.monotonic() + seconds
        while True:
            if interrupt_requested():
                raise RuntimeError("SUPERVISED_DESKTOP_IO_INPUT_INTERRUPTED")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.016, remaining))

    def _issue_checked_mouse(
        self, request: InputRequest, metadata: dict[str, Any], *,
        origin: tuple[int, int] | None, destination: tuple[int, int] | None,
        place: Callable[[int, int], None], before_press: Callable[[], None],
        scroll: Callable[[int], None],
    ) -> None:
        """Keep each checked mouse hold and its release on the same transport."""
        action = request.action
        button = request.button or "left"
        evidence = {"down_accepted": False, "up_confirmed": False}
        if action not in {"mouse_move", "mouse_scroll", "mouse_up"}:
            metadata[f"{action}_release"] = evidence
        if origin is not None:
            place(*origin)
        if action == "mouse_move":
            return
        if action == "mouse_scroll":
            before_press()
            scroll(int(metadata["clicks"]))
            return
        if action == "mouse_up":
            _send_windows_mouse_buttons(button, (1,), metadata)
            return

        count, interval, hold = 1, 0.0, 0.0
        if action in {"mouse_click", "mouse_double_click"}:
            if action == "mouse_click":
                self._wait_held_input(max(0.0, request.duration), request.interrupt_requested)
            count = 2 if action == "mouse_double_click" else max(1, int(metadata.get("click_count", 1)))
            interval = max(0.0, float(metadata.get("interval_ms", 0) or 0) / 1000.0)
            hold = _bounded_ms_setting(metadata, "hold_ms", default=None)
            if hold is None:
                hold = _bounded_ms_setting(_output_transport_settings(metadata), "mouse_click_hold_ms", default=0.0)
        elif action == "mouse_press":
            hold = max(0.0, float(metadata.get("hold_ms", 0) or 0))
        for index in range(count):
            if index:
                self._wait_held_input(interval, request.interrupt_requested)
            before_press()
            _send_windows_mouse_buttons(button, (0,), metadata)
            evidence.update(down_accepted=True, up_confirmed=False)
            if action == "mouse_down":
                return  # Stateful down remains owned until explicit or terminal mouse_up.
            try:
                if action == "mouse_drag":
                    x, y = origin
                    to_x, to_y = destination
                    duration = max(0.0, float(metadata.get("duration_ms", 0) or 0) / 1000.0)
                    steps = max(1, math.ceil(duration / 0.016))
                    for step in range(1, steps + 1):
                        self._wait_held_input(duration / steps, request.interrupt_requested)
                        place(round(x + (to_x - x) * step / steps), round(y + (to_y - y) * step / steps))
                else:
                    self._wait_held_input(hold / 1000.0, request.interrupt_requested)
            finally:
                _send_windows_mouse_buttons(button, (1,), metadata)
                evidence["up_confirmed"] = True

    def _move_relative(self, request, metadata, check, hwnd):
        import ctypes

        if sys.platform != "win32":
            raise RuntimeError("SENDINPUT_RELATIVE_MOUSE_WINDOWS_ONLY")
        if not hwnd or request.dispatch_final_admission is None:
            raise ValueError("RELATIVE_MOUSE_MOVE_EXACT_TARGET_REQUIRED")
        params = relative_mouse_params(metadata)
        dx, dy, steps = params["dx"], params["dy"], params["steps"]
        interval = params["step_interval_ms"] / 1000
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        input_type, mouse_type, _ = _windows_send_input_types()
        packet = input_type(type=0)  # INPUT_MOUSE
        sent = 0
        for index in range(1, steps + 1):
            if index > 1:
                self._wait_held_input(interval, request.interrupt_requested)
            x = round(dx * index / steps) - round(dx * (index - 1) / steps)
            y = round(dy * index / steps) - round(dy * (index - 1) / steps)
            if not (x or y):
                continue
            check()
            rejection = _run_dispatch_final_admission(request, metadata, preparation_complete=False)
            if rejection is not None:
                raise RuntimeError(rejection["reason"])
            foreground_ok, error = _exact_foreground_preissue_check(hwnd, metadata=metadata)
            if not foreground_ok:
                raise RuntimeError(error)
            if not sent:
                transition_output_dispatch_lifecycle(
                    metadata, DISPATCH_PHASE_ISSUED,
                    transport_id=str(metadata.get("output_transport_id", self.name) or self.name),
                    action=request.action, atomic_after_issue=True, detail="first relative motion packet",
                )
            _send_windows_mouse_motion(user32, packet, mouse_type, x, y, 0x0001)  # MOUSEEVENTF_MOVE
            sent += 1
            metadata["relative_motion_packets_sent"] = sent

    # Neutral implementation defaults only. Per-backend product facts are
    # projected exclusively from InputBackendDescriptorRegistry via spec() and
    # are rebound onto registered implementations before dispatch.
    description = "unbound input backend"
    dry_run = True
    background = False
    cursor_seized = False
    requires_admin = False
    supports_mouse = False
    supports_keyboard = False
    supports_drag = False
    supports_scroll = False
    supports_text = False
    supports_hotkey = False
    supports_window_handle = False
    supported_actions: tuple[str, ...] = ()
    requires_foreground = False
    foreground_policy = "none"
    requires_foreground_activation = False
    risk_level = "unknown"
    actuation_authority_class = ""
    actuation_ownership_domain = ""
    actuation_target_scope = ""

    def bind_descriptor(self, descriptor: InputBackendDescriptor) -> None:
        if str(descriptor.backend_id or "") != str(self.name or ""):
            raise ValueError(
                f"input backend implementation identity mismatch: "
                f"implementation={self.name!r} descriptor={descriptor.backend_id!r}"
            )
        self._input_backend_descriptor = descriptor
        # Native implementation code may read these attributes while issuing a
        # primitive.  Bind them from the registry so class-level historical
        # metadata can never become runtime authority.
        for field_name in (
            "description",
            "dry_run",
            "background",
            "cursor_seized",
            "requires_admin",
            "supports_mouse",
            "supports_keyboard",
            "supports_drag",
            "supports_scroll",
            "supports_text",
            "supports_hotkey",
            "supports_window_handle",
            "supported_actions",
            "requires_foreground",
            "foreground_policy",
            "requires_foreground_activation",
            "risk_level",
            "actuation_authority_class",
            "actuation_ownership_domain",
            "actuation_target_scope",
        ):
            setattr(self, field_name, getattr(descriptor, field_name))

    def descriptor(self) -> InputBackendDescriptor:
        descriptor = getattr(self, "_input_backend_descriptor", None)
        if isinstance(descriptor, InputBackendDescriptor):
            return descriptor
        # Direct backend probes remain descriptor-backed even without an
        # InputService. Unknown implementations fail closed.
        return default_input_backend_descriptor_registry().require(self.name)

    def spec(self) -> dict[str, Any]:
        return self.descriptor().to_spec()

    def execute(self, request: InputRequest) -> InputResult:
        raise NotImplementedError


class DryRunInputBackend(InputBackend):
    name = "dry_run"
    actuation_authority_class = "dry_run"
    actuation_ownership_domain = "none"
    actuation_target_scope = "none"
    description = "Record input requests without sending real keyboard/mouse events."
    dry_run = True
    supports_mouse = True
    supports_keyboard = True
    supports_drag = True
    supports_scroll = True
    supports_text = True
    supports_hotkey = True
    supports_window_handle = True
    risk_level = "safe"

    def execute(self, request: InputRequest) -> InputResult:
        started = time.perf_counter()
        requested_xy = None
        resolved_xy = None
        if request.x is not None and request.y is not None:
            requested_xy = {"x": int(request.x), "y": int(request.y)}
            resolved_xy = dict(requested_xy)
        keyboard_ok, keyboard_error, keyboard_metadata = validate_keyboard_request(request)
        if not keyboard_ok:
            metadata = dict(request.metadata)
            metadata["keyboard_validation"] = keyboard_metadata
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy=resolved_xy,
                button=request.button if request.action.startswith("mouse_") else "",
                key=keyboard_metadata.get("normalized_key", request.key) if request.action in KEYBOARD_INPUT_ACTIONS or request.action in {"hotkey", "key_sequence", "type_text"} else "",
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                requires_admin=self.requires_admin,
                cursor_seized=self.cursor_seized,
                background=self.background,
                dry_run=True,
                warnings=["dry_run 键盘输入校验失败，未发送任何真实输入。"],
                error=keyboard_error,
                fallback_chain=["dry_run keyboard validation failed"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )
        metadata = dict(request.metadata)
        if request.action in KEYBOARD_INPUT_ACTIONS:
            metadata["keyboard_action"] = keyboard_metadata
            request.key = keyboard_metadata.get("normalized_key", request.key)
        return InputResult(
            ok=True,
            action=request.action,
            backend=self.name,
            target_mode=request.target_mode or "explicit",
            coordinate_space=request.coordinate_space,
            requested_xy=requested_xy,
            resolved_xy=resolved_xy,
            button=request.button if request.action.startswith("mouse_") else "",
            key=request.key if request.action in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"} else "",
            hwnd=request.hwnd,
            window_title=request.window_title,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            requires_admin=self.requires_admin,
            cursor_seized=self.cursor_seized,
            background=self.background,
            dry_run=True,
            warnings=["dry_run 后端不会发送真实输入，只记录将要执行的动作。"],
            fallback_chain=["dry_run ok"],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            metadata=metadata,
        )



TARGETED_WIN32_MESSAGE_BACKEND = "targeted_win32_message"
_TARGETED_WIN32_MESSAGE_SCHEMA = "targeted_win32_message_dispatch_v0_1"
_TARGETED_WIN32_MESSAGE_CONTRACT = "exact_hwnd_nonforeground_bounded_win32_message_dispatch_v0_1"

# Win32 window-message constants used by the targeted background provider.
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_CHAR = 0x0102
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONDOWN = 0x0204
_WM_RBUTTONUP = 0x0205
_WM_RBUTTONDBLCLK = 0x0206
_WM_MBUTTONDOWN = 0x0207
_WM_MBUTTONUP = 0x0208
_WM_MBUTTONDBLCLK = 0x0209
_WM_MOUSEWHEEL = 0x020A
_MK_LBUTTON = 0x0001
_MK_RBUTTON = 0x0002
_MK_MBUTTON = 0x0010
_WHEEL_DELTA = 120
_SMTO_ABORTIFHUNG = 0x0002
_SMTO_BLOCK = 0x0001
_CWP_SKIPINVISIBLE = 0x0001
_CWP_SKIPDISABLED = 0x0002
_MAPVK_VK_TO_VSC = 0

_WIN32_VK_BY_KEY = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": 0x5B,
    "num0": 0x60,
    "num1": 0x61,
    "num2": 0x62,
    "num3": 0x63,
    "num4": 0x64,
    "num5": 0x65,
    "num6": 0x66,
    "num7": 0x67,
    "num8": 0x68,
    "num9": 0x69,
    "multiply": 0x6A,
    "add": 0x6B,
    "separator": 0x6C,
    "subtract": 0x6D,
    "decimal": 0x6E,
    "divide": 0x6F,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    "numlock": 0x90,
    "scrolllock": 0x91,
    **WINDOWS_SIDED_MODIFIER_VKS,
}
_WIN32_EXTENDED_KEYS = {
    "insert", "delete", "home", "end", "pageup", "pagedown",
    "left", "right", "up", "down", "divide", "win",
    "ctrlright", "altright",
}


def _signed_word(value: int) -> int:
    value = int(value) & 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def _make_lparam_xy(x: int, y: int) -> int:
    return (int(x) & 0xFFFF) | ((int(y) & 0xFFFF) << 16)


def _targeted_client_point(
    *,
    x: int | None,
    y: int | None,
    coordinate_space: str,
    metadata: dict[str, Any],
) -> tuple[int | None, int | None, dict[str, Any], list[str], str]:
    """Resolve an authored target point to exact-window client coordinates.

    This is intentionally separate from the bound-foreground screen transform:
    the targeted provider never moves the global cursor and never activates the
    target.  Screen-space ActionTargets are converted back into the pinned
    window's client coordinates using the same compiled bound-window snapshot.
    """

    warnings: list[str] = []
    raw_space = str(coordinate_space or "screen")
    space = "window_client" if raw_space == "window" else raw_space
    window = _window_payload_from_metadata(metadata)
    client_rect = window.get("client_rect") if isinstance(window, dict) else None
    transform: dict[str, Any] = {
        "schema_version": "targeted_window_client_transform_v0_1",
        "input": ({"x": int(x), "y": int(y), "coordinate_space": space} if x is not None and y is not None else None),
        "output": None,
        "target_space_before": space,
        "target_space_after": "window_client",
        "window": window,
        "applied_client_offset": False,
        "applied_region_offset": False,
        "background": True,
        "foreground_activation": False,
        "cursor_move": False,
        "mode": "unresolved",
    }
    if x is None or y is None:
        return None, None, transform, warnings, "mouse target is missing x/y"

    cx, cy = int(x), int(y)
    current_space = space
    if current_space == "source":
        current_space = "screen"
        warnings.append("coordinate_space=source is treated as screen unless an upstream target_convert_space node resolves it first.")
    if current_space == "region":
        region = _source_region_from_metadata(metadata)
        if not isinstance(region, dict):
            return None, None, transform, warnings, "coordinate_space=region requires source_region metadata"
        try:
            rx = int(region.get("x", 0) or 0)
            ry = int(region.get("y", 0) or 0)
        except Exception:
            return None, None, transform, warnings, "source_region has invalid x/y"
        cx += rx
        cy += ry
        current_space = str(region.get("coordinate_space", region.get("space", "window_client")) or "window_client")
        current_space = "window_client" if current_space == "window" else current_space
        transform["applied_region_offset"] = True
        transform["source_region"] = dict(region)
    if current_space == "capture":
        current_space = "window_client"
        warnings.append("coordinate_space=capture is treated as window_client for exact-window targeted output.")
    if current_space == "screen":
        if not isinstance(client_rect, dict):
            return None, None, transform, warnings, "bound window client_rect is required for screen -> window_client conversion"
        cx -= int(client_rect.get("left", 0) or 0)
        cy -= int(client_rect.get("top", 0) or 0)
        transform["applied_client_offset"] = True
        transform["client_offset"] = {
            "x": int(client_rect.get("left", 0) or 0),
            "y": int(client_rect.get("top", 0) or 0),
        }
        transform["mode"] = "screen_to_window_client"
    elif current_space == "window_client":
        transform["mode"] = "window_client_identity"
    else:
        return None, None, transform, warnings, f"unsupported coordinate_space for targeted output: {current_space}"
    transform["output"] = {"x": int(cx), "y": int(cy), "coordinate_space": "window_client"}
    return int(cx), int(cy), transform, warnings, ""


def _targeted_vk_for_key(user32: Any, key: str) -> tuple[int, str]:
    normalized = normalize_keyboard_key(key)
    if normalized in _WIN32_VK_BY_KEY:
        return int(_WIN32_VK_BY_KEY[normalized]), normalized
    if len(normalized) == 1:
        char = normalized
        vk_scan = getattr(user32, "VkKeyScanW", None)
        if callable(vk_scan):
            try:
                mapped = int(vk_scan(ord(char)))
                if mapped != -1:
                    return mapped & 0xFF, normalized
            except Exception:
                pass
        if "a" <= char <= "z":
            return ord(char.upper()), normalized
        if "0" <= char <= "9":
            return ord(char), normalized
    raise ValueError(f"unsupported Win32 targeted key: {key!r}")


def _targeted_key_lparam(user32: Any, vk: int, *, key_name: str, key_up: bool) -> int:
    scan = 0
    mapper = getattr(user32, "MapVirtualKeyW", None)
    if callable(mapper):
        try:
            scan = int(mapper(int(vk), _MAPVK_VK_TO_VSC) or 0) & 0xFF
        except Exception:
            scan = 0
    lparam = 1 | (scan << 16)
    if key_name in _WIN32_EXTENDED_KEYS:
        lparam |= 1 << 24
    if key_up:
        lparam |= (1 << 30) | (1 << 31)
    return int(lparam)


class TargetedWin32MessageInputBackend(InputBackend):
    """Exact-HWND non-foreground Win32 message provider.

    This provider deliberately does not emulate physical HID.  It uses bounded
    Win32 window-message delivery to the already-bound target HWND (or one of
    its existing child/focus HWNDs) and never calls SetForegroundWindow or moves
    the system cursor.  Compatibility is therefore narrower than foreground
    physical input: applications that depend on Raw Input, DirectInput, global
    key state, injected HID or custom anti-message plumbing may ignore it.
    """

    name = TARGETED_WIN32_MESSAGE_BACKEND
    actuation_authority_class = "targeted_os"
    actuation_ownership_domain = "exact_window"
    actuation_target_scope = "exact_window"
    description = "Exact-HWND background Win32 window-message backend. Does not seize cursor or foreground."
    dry_run = False
    background = True
    cursor_seized = False
    supports_mouse = True
    supports_keyboard = True
    supports_drag = True
    supports_scroll = True
    supports_text = True
    supports_hotkey = False
    supports_window_handle = True
    requires_foreground = False
    risk_level = "targeted_background_window_message"

    def __init__(self, *, user32: Any | None = None, sleep_fn: Callable[[float], None] = time.sleep) -> None:
        self._user32_override = user32
        self._sleep_fn = sleep_fn
        self._state_lock = RLock()
        self._held_mouse_targets: dict[tuple[int, str], tuple[int, int, int]] = {}
        self._held_key_targets: dict[tuple[int, str], int] = {}

    def _user32(self) -> Any:
        if self._user32_override is not None:
            return self._user32_override
        if sys.platform != "win32":
            raise RuntimeError("targeted_win32_message is available only on Windows")
        import ctypes
        return ctypes.windll.user32

    @staticmethod
    def _message_timeout_ms(metadata: dict[str, Any]) -> int:
        settings = _output_transport_settings(metadata)
        raw = settings.get("message_timeout_ms", 250)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 250
        return max(10, min(1000, value))

    def _send(self, user32: Any, *, hwnd: int, message: int, wparam: int, lparam: int, timeout_ms: int, trace: list[dict[str, Any]]) -> None:
        import ctypes
        from ctypes import wintypes

        sender = getattr(user32, "SendMessageTimeoutW", None)
        if not callable(sender):
            raise RuntimeError("SendMessageTimeoutW unavailable")
        _set_ctypes_signature(
            sender,
            argtypes=[wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT, ctypes.c_void_p],
            restype=wintypes.LPARAM,
        )
        native_result = ctypes.c_size_t(0)
        issued = time.monotonic()
        ok = int(
            sender(
                int(hwnd),
                int(message),
                int(wparam),
                int(lparam),
                _SMTO_ABORTIFHUNG | _SMTO_BLOCK,
                int(timeout_ms),
                ctypes.byref(native_result),
            )
            or 0
        )
        trace.append(
            {
                "hwnd": int(hwnd),
                "message": int(message),
                "wparam": int(wparam),
                "lparam": int(lparam),
                "timeout_ms": int(timeout_ms),
                "delivery_acknowledged": bool(ok),
                "issued_ms": round(issued * 1000),
                "returned_ms": round(time.monotonic() * 1000),
                "native_result": int(native_result.value),
            }
        )
        if not ok:
            error_code = int(ctypes.get_last_error() or 0)
            raise TimeoutError(f"SendMessageTimeoutW failed or timed out hwnd={hwnd} msg=0x{message:04X} error={error_code}")

    def _is_window(self, user32: Any, hwnd: int) -> bool:
        fn = getattr(user32, "IsWindow", None)
        if not callable(fn):
            return int(hwnd or 0) > 0
        try:
            return bool(fn(int(hwnd)))
        except Exception:
            return False

    def _foreground_hwnd(self, user32: Any) -> int:
        fn = getattr(user32, "GetForegroundWindow", None)
        try:
            return int(fn() or 0) if callable(fn) else 0
        except Exception:
            return 0

    def _cursor_position(self, user32: Any) -> dict[str, int] | None:
        try:
            import ctypes
            from ctypes import wintypes
            fn = getattr(user32, "GetCursorPos", None)
            if not callable(fn):
                return None
            point = wintypes.POINT()
            if not bool(fn(ctypes.byref(point))):
                return None
            return {"x": int(point.x), "y": int(point.y)}
        except Exception:
            return None

    def _focused_target(self, user32: Any, root_hwnd: int) -> int:
        """Best-effort child focus lookup; falls back to the exact root HWND."""
        try:
            import ctypes
            from ctypes import wintypes

            get_tid = getattr(user32, "GetWindowThreadProcessId", None)
            get_gui = getattr(user32, "GetGUIThreadInfo", None)
            is_child = getattr(user32, "IsChild", None)
            if not callable(get_tid) or not callable(get_gui):
                return int(root_hwnd)

            class _GuiThreadInfo(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("flags", wintypes.DWORD),
                    ("hwndActive", wintypes.HWND),
                    ("hwndFocus", wintypes.HWND),
                    ("hwndCapture", wintypes.HWND),
                    ("hwndMenuOwner", wintypes.HWND),
                    ("hwndMoveSize", wintypes.HWND),
                    ("hwndCaret", wintypes.HWND),
                    ("rcCaret", wintypes.RECT),
                ]

            tid = int(get_tid(int(root_hwnd), None) or 0)
            if not tid:
                return int(root_hwnd)
            info = _GuiThreadInfo()
            info.cbSize = ctypes.sizeof(_GuiThreadInfo)
            if not bool(get_gui(tid, ctypes.byref(info))):
                return int(root_hwnd)
            focus = int(info.hwndFocus or 0)
            if not focus:
                return int(root_hwnd)
            if focus == int(root_hwnd):
                return focus
            if callable(is_child) and bool(is_child(int(root_hwnd), focus)):
                return focus
        except Exception:
            pass
        return int(root_hwnd)

    def _mouse_target(self, user32: Any, root_hwnd: int, x: int, y: int) -> tuple[int, int, int]:
        """Descend through child HWNDs while preserving client-relative coordinates."""
        try:
            import ctypes
            from ctypes import wintypes

            child_at = getattr(user32, "ChildWindowFromPointEx", None)
            mapper = getattr(user32, "MapWindowPoints", None)
            if not callable(child_at) or not callable(mapper):
                return int(root_hwnd), int(x), int(y)
            current = int(root_hwnd)
            cx, cy = int(x), int(y)
            for _ in range(8):
                point = wintypes.POINT(cx, cy)
                child = int(child_at(current, point, _CWP_SKIPINVISIBLE | _CWP_SKIPDISABLED) or 0)
                if not child or child == current:
                    break
                mapped = wintypes.POINT(cx, cy)
                mapper(current, child, ctypes.byref(mapped), 1)
                current = child
                cx, cy = int(mapped.x), int(mapped.y)
            return current, cx, cy
        except Exception:
            return int(root_hwnd), int(x), int(y)

    @staticmethod
    def _mouse_messages(button: str) -> tuple[int, int, int, int]:
        normalized = str(button or "left").strip().lower()
        if normalized == "left":
            return _WM_LBUTTONDOWN, _WM_LBUTTONUP, _WM_LBUTTONDBLCLK, _MK_LBUTTON
        if normalized == "right":
            return _WM_RBUTTONDOWN, _WM_RBUTTONUP, _WM_RBUTTONDBLCLK, _MK_RBUTTON
        if normalized == "middle":
            return _WM_MBUTTONDOWN, _WM_MBUTTONUP, _WM_MBUTTONDBLCLK, _MK_MBUTTON
        raise ValueError(f"unsupported targeted mouse button: {button!r}")

    def execute(self, request: InputRequest) -> InputResult:
        started = time.perf_counter()
        metadata = dict(request.metadata or {})
        release_evidence = _key_press_release_evidence(metadata, request.action)
        root_hwnd = int(request.hwnd or _window_payload_from_metadata(metadata).get("hwnd", 0) or 0)
        requested_xy = ({"x": int(request.x), "y": int(request.y)} if request.x is not None and request.y is not None else None)
        warnings: list[str] = [
            "targeted_win32_message uses exact-window Win32 messages, not physical HID; unsupported applications may ignore these messages."
        ]
        trace: list[dict[str, Any]] = []
        dispatch_meta = {
            "schema_version": _TARGETED_WIN32_MESSAGE_SCHEMA,
            "contract": _TARGETED_WIN32_MESSAGE_CONTRACT,
            "root_hwnd": root_hwnd,
            "background": True,
            "requires_foreground": False,
            "cursor_seized": False,
            "fallback": False,
            "message_trace": trace,
        }
        metadata["targeted_win32_message"] = dispatch_meta

        if root_hwnd <= 0:
            return InputResult(ok=False, action=request.action, backend=self.name, hwnd=request.hwnd, window_title=request.window_title, dry_run=False, background=True, cursor_seized=False, warnings=warnings, error="TARGETED_WIN32_EXACT_HWND_REQUIRED", timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), metadata=metadata)
        try:
            user32 = self._user32()
        except Exception as exc:
            return InputResult(ok=False, action=request.action, backend=self.name, hwnd=root_hwnd, window_title=request.window_title, dry_run=False, background=True, cursor_seized=False, warnings=warnings, error=f"TARGETED_WIN32_UNAVAILABLE:{type(exc).__name__}:{exc}", timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), metadata=metadata)
        if not self._is_window(user32, root_hwnd):
            return InputResult(ok=False, action=request.action, backend=self.name, hwnd=root_hwnd, window_title=request.window_title, dry_run=False, background=True, cursor_seized=False, warnings=warnings, error="TARGETED_WIN32_PINNED_WINDOW_DESTROYED", timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), metadata=metadata)

        keyboard_ok, keyboard_error, keyboard_metadata = validate_keyboard_request(request)
        if request.action in KEYBOARD_INPUT_ACTIONS and not keyboard_ok:
            metadata["keyboard_validation"] = keyboard_metadata
            return InputResult(ok=False, action=request.action, backend=self.name, key=request.key, hwnd=root_hwnd, window_title=request.window_title, dry_run=False, background=True, cursor_seized=False, warnings=warnings, error=keyboard_error, timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), metadata=metadata)

        foreground_before = self._foreground_hwnd(user32)
        cursor_before = self._cursor_position(user32)
        dispatch_meta["foreground_hwnd_before"] = foreground_before
        dispatch_meta["cursor_before"] = cursor_before
        timeout_ms = self._message_timeout_ms(metadata)
        dispatch_meta["message_timeout_ms"] = timeout_ms
        resolved_xy = None
        try:
            action = str(request.action or "")
            if action.startswith("mouse_"):
                down_msg, up_msg, double_msg, mk_flag = self._mouse_messages(request.button)
            final_admission_rejection = _run_dispatch_final_admission(request, metadata)
            if final_admission_rejection is not None:
                reason = str(final_admission_rejection.get("reason", "final_admission_rejected") or "final_admission_rejected")
                return InputResult(ok=False, action=request.action, backend=self.name, target_mode=request.target_mode or "explicit", coordinate_space=request.coordinate_space, requested_xy=requested_xy, resolved_xy=requested_xy, button=request.button if request.action.startswith("mouse_") else "", key=request.key if request.action in ALL_KEYBOARD_INPUT_ACTIONS else "", hwnd=root_hwnd, window_title=request.window_title, elapsed_ms=(time.perf_counter()-started)*1000.0, cursor_seized=False, background=True, dry_run=False, warnings=[*warnings, "OutputTransport final admission rejected the action before Win32 message issue; no message was sent."], error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{reason}", fallback_chain=["exact pre-issue final admission cancelled dispatch"], timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), metadata=metadata)
            transition_output_dispatch_lifecycle(metadata, DISPATCH_PHASE_ISSUED, transport_id=str(metadata.get("output_transport_id", self.name) or self.name), action=request.action, atomic_after_issue=True, detail="targeted Win32 message primitive entered")

            if action.startswith("mouse_"):
                held_mouse = None
                if action == "mouse_up" and (request.x is None or request.y is None):
                    with self._state_lock:
                        held_mouse = self._held_mouse_targets.get((root_hwnd, str(request.button or "left").lower()))
                if held_mouse is not None:
                    target_hwnd, tx, ty = held_mouse
                    cx, cy = tx, ty
                    transform = {
                        "schema_version": "targeted_window_client_transform_v0_1",
                        "mode": "terminal_release_reuses_held_target",
                        "background": True,
                        "foreground_activation": False,
                        "cursor_move": False,
                        "window": _window_payload_from_metadata(metadata),
                        "output": {"x": tx, "y": ty, "coordinate_space": "target_client"},
                    }
                    coord_warnings, coord_error = [], ""
                else:
                    cx, cy, transform, coord_warnings, coord_error = _targeted_client_point(x=request.x, y=request.y, coordinate_space=request.coordinate_space, metadata=metadata)
                    if coord_error:
                        raise ValueError(coord_error)
                    assert cx is not None and cy is not None
                    target_hwnd, tx, ty = self._mouse_target(user32, root_hwnd, cx, cy)
                metadata["window_target_transform"] = transform
                warnings.extend(coord_warnings)
                dispatch_meta["message_target_hwnd"] = target_hwnd
                dispatch_meta["root_client_xy"] = {"x": cx, "y": cy}
                dispatch_meta["target_client_xy"] = {"x": tx, "y": ty}
                resolved_xy = {"x": tx, "y": ty}
                lparam = _make_lparam_xy(tx, ty)
                if action == "mouse_move":
                    self._send(user32, hwnd=target_hwnd, message=_WM_MOUSEMOVE, wparam=0, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                elif action == "mouse_click":
                    clicks = max(1, int(metadata.get("click_count", 1) or 1))
                    interval = max(0.0, float(metadata.get("interval_ms", 0) or 0) / 1000.0)
                    click_release = {"down_accepted": False, "up_confirmed": False}
                    metadata["mouse_click_release"] = click_release
                    for index in range(clicks):
                        click_release.update(down_accepted=False, up_confirmed=False)
                        self._send(user32, hwnd=target_hwnd, message=down_msg, wparam=mk_flag, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                        click_release["down_accepted"] = True
                        try:
                            pass
                        finally:
                            self._send(user32, hwnd=target_hwnd, message=up_msg, wparam=0, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                            click_release["up_confirmed"] = True
                        if interval > 0.0 and index + 1 < clicks:
                            self._sleep_fn(interval)
                elif action == "mouse_double_click":
                    self._send(user32, hwnd=target_hwnd, message=down_msg, wparam=mk_flag, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                    self._send(user32, hwnd=target_hwnd, message=up_msg, wparam=0, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                    self._send(user32, hwnd=target_hwnd, message=double_msg, wparam=mk_flag, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                    self._send(user32, hwnd=target_hwnd, message=up_msg, wparam=0, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                elif action == "mouse_down":
                    self._send(user32, hwnd=target_hwnd, message=down_msg, wparam=mk_flag, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                    with self._state_lock:
                        self._held_mouse_targets[(root_hwnd, str(request.button or "left").lower())] = (target_hwnd, tx, ty)
                elif action == "mouse_up":
                    self._send(user32, hwnd=target_hwnd, message=up_msg, wparam=0, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                    with self._state_lock:
                        self._held_mouse_targets.pop((root_hwnd, str(request.button or "left").lower()), None)
                elif action == "mouse_press":
                    self._send(user32, hwnd=target_hwnd, message=down_msg, wparam=mk_flag, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                    hold = max(0.0, float(metadata.get("hold_ms", 0) or 0) / 1000.0)
                    if hold > 0.0:
                        self._sleep_fn(hold)
                    self._send(user32, hwnd=target_hwnd, message=up_msg, wparam=0, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                elif action == "mouse_scroll":
                    clicks = int(metadata.get("clicks", 0) or 0)
                    client_rect = _window_payload_from_metadata(metadata).get("client_rect") or {}
                    screen_x = int(client_rect.get("left", 0) or 0) + cx
                    screen_y = int(client_rect.get("top", 0) or 0) + cy
                    wheel_wparam = ((clicks * _WHEEL_DELTA) & 0xFFFF) << 16
                    self._send(user32, hwnd=target_hwnd, message=_WM_MOUSEWHEEL, wparam=wheel_wparam, lparam=_make_lparam_xy(screen_x, screen_y), timeout_ms=timeout_ms, trace=trace)
                elif action == "mouse_drag":
                    to_xy = metadata.get("to_xy", {}) if isinstance(metadata.get("to_xy"), dict) else {}
                    to_root_x, to_root_y, _to_transform, _to_warnings, to_error = _targeted_client_point(x=int(to_xy.get("x", request.x or 0)), y=int(to_xy.get("y", request.y or 0)), coordinate_space=str(to_xy.get("coordinate_space", request.coordinate_space) or request.coordinate_space), metadata=metadata)
                    if to_error or to_root_x is None or to_root_y is None:
                        raise ValueError(to_error or "mouse_drag destination unresolved")
                    to_hwnd, to_x, to_y = self._mouse_target(user32, root_hwnd, to_root_x, to_root_y)
                    if to_hwnd != target_hwnd:
                        raise ValueError("targeted Win32 drag cannot cross child HWND boundaries")
                    drag_release = {"down_accepted": False, "up_confirmed": False}
                    metadata["mouse_drag_release"] = drag_release
                    self._send(user32, hwnd=target_hwnd, message=down_msg, wparam=mk_flag, lparam=lparam, timeout_ms=timeout_ms, trace=trace)
                    drag_release["down_accepted"] = True
                    try:
                        self._send(user32, hwnd=target_hwnd, message=_WM_MOUSEMOVE, wparam=mk_flag, lparam=_make_lparam_xy(to_x, to_y), timeout_ms=timeout_ms, trace=trace)
                        duration = max(0.0, float(metadata.get("duration_ms", 0) or 0) / 1000.0)
                        if duration > 0.0 and request.interrupt_requested is not None:
                            self._wait_held_input(duration, request.interrupt_requested)
                        elif duration > 0.0:
                            self._sleep_fn(duration)
                    finally:
                        self._send(user32, hwnd=target_hwnd, message=up_msg, wparam=0, lparam=_make_lparam_xy(to_x, to_y), timeout_ms=timeout_ms, trace=trace)
                        drag_release["up_confirmed"] = True
                else:
                    raise ValueError(f"unsupported targeted mouse action: {action}")
            elif action in KEYBOARD_INPUT_ACTIONS:
                vk, key_name = _targeted_vk_for_key(user32, request.key)
                tracked_key = (root_hwnd, key_name)
                with self._state_lock:
                    held_key_target = self._held_key_targets.get(tracked_key)
                target_hwnd = int(held_key_target or self._focused_target(user32, root_hwnd))
                dispatch_meta["message_target_hwnd"] = target_hwnd
                if action in {"key_press", "key_down"}:
                    dispatch_meta["foreground_at_issue"] = self._foreground_hwnd(user32)
                    self._send(user32, hwnd=target_hwnd, message=_WM_KEYDOWN, wparam=vk, lparam=_targeted_key_lparam(user32, vk, key_name=key_name, key_up=False), timeout_ms=timeout_ms, trace=trace)
                    if release_evidence is not None:
                        release_evidence.update(state="release_uncertain", down_accepted=True)
                    if action == "key_down":
                        with self._state_lock:
                            self._held_key_targets[tracked_key] = target_hwnd
                try:
                    if action == "key_press":
                        hold = max(0.0, float(request.duration or 0.0))
                        if hold > 0.0 and request.interrupt_requested is not None:
                            self._wait_held_input(hold, request.interrupt_requested)
                        elif hold > 0.0:
                            self._sleep_fn(hold)
                finally:
                    if action in {"key_press", "key_up"}:
                        dispatch_meta["keyup_issue_perf_s"] = time.perf_counter()
                        self._send(user32, hwnd=target_hwnd, message=_WM_KEYUP, wparam=vk, lparam=_targeted_key_lparam(user32, vk, key_name=key_name, key_up=True), timeout_ms=timeout_ms, trace=trace)
                        dispatch_meta["keyup_return_perf_s"] = time.perf_counter()
                        if release_evidence is not None:
                            release_evidence.update(state="release_confirmed", up_confirmed=True)
                        if action == "key_up":
                            with self._state_lock:
                                self._held_key_targets.pop(tracked_key, None)
            elif action == "type_text":
                target_hwnd = self._focused_target(user32, root_hwnd)
                dispatch_meta["message_target_hwnd"] = target_hwnd
                text = str(metadata.get("text", "") or "")
                interval = max(0.0, float(metadata.get("interval_ms", 0) or 0) / 1000.0)
                units_sent = 0
                for character in text:
                    for unit in _utf16_code_units(character):
                        self._send(user32, hwnd=target_hwnd, message=_WM_CHAR, wparam=int(unit), lparam=1, timeout_ms=timeout_ms, trace=trace)
                        units_sent += 1
                    if interval > 0.0:
                        self._sleep_fn(interval)
                dispatch_meta["text_characters_sent"] = len(text)
                dispatch_meta["text_utf16_units_sent"] = units_sent
            else:
                raise ValueError(f"unsupported action for targeted_win32_message: {action}")

            metadata["input_applied_at_monotonic"] = time.monotonic()
            metadata["input_applied_anchor_contract"] = "targeted_win32_message_send_timeout_return_v0_1"
        except Exception as exc:
            dispatch_meta["foreground_hwnd_after"] = self._foreground_hwnd(user32)
            dispatch_meta["cursor_after"] = self._cursor_position(user32)
            dispatch_meta["foreground_preserved"] = dispatch_meta["foreground_hwnd_after"] == foreground_before
            dispatch_meta["cursor_preserved"] = dispatch_meta["cursor_after"] == cursor_before
            return InputResult(ok=False, action=request.action, backend=self.name, target_mode=request.target_mode or "explicit", coordinate_space=request.coordinate_space, requested_xy=requested_xy, resolved_xy=resolved_xy, button=request.button if request.action.startswith("mouse_") else "", key=request.key if request.action in ALL_KEYBOARD_INPUT_ACTIONS else "", hwnd=root_hwnd, window_title=request.window_title, elapsed_ms=(time.perf_counter()-started)*1000.0, cursor_seized=False, background=True, dry_run=False, warnings=warnings, error=f"TARGETED_WIN32_DISPATCH_FAILED:{type(exc).__name__}:{exc}", fallback_chain=["targeted_win32_message failed closed; no fallback"], timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), metadata=metadata)

        foreground_after = self._foreground_hwnd(user32)
        cursor_after = self._cursor_position(user32)
        dispatch_meta["foreground_hwnd_after"] = foreground_after
        dispatch_meta["cursor_after"] = cursor_after
        dispatch_meta["foreground_preserved"] = foreground_after == foreground_before
        dispatch_meta["cursor_preserved"] = cursor_after == cursor_before
        dispatch_meta["message_count"] = len(trace)
        dispatch_meta["delivery_acknowledged"] = bool(trace) and all(bool(item.get("delivery_acknowledged", False)) for item in trace)
        dispatch_meta["ok"] = True
        if not dispatch_meta["foreground_preserved"]:
            warnings.append("target foreground changed during targeted dispatch; provider did not call foreground activation, but the target/application may have changed it itself.")
        if cursor_before is not None and cursor_after is not None and not dispatch_meta["cursor_preserved"]:
            warnings.append("system cursor position changed concurrently during targeted dispatch; targeted provider itself does not move the cursor.")
        return InputResult(
            ok=True,
            action=request.action,
            backend=self.name,
            target_mode=request.target_mode or "explicit",
            coordinate_space=request.coordinate_space,
            requested_xy=requested_xy,
            resolved_xy=resolved_xy,
            button=request.button if request.action.startswith("mouse_") else "",
            key=request.key if request.action in ALL_KEYBOARD_INPUT_ACTIONS else "",
            hwnd=root_hwnd,
            window_title=request.window_title,
            elapsed_ms=(time.perf_counter()-started)*1000.0,
            requires_admin=False,
            cursor_seized=False,
            background=True,
            dry_run=False,
            warnings=warnings,
            fallback_chain=["targeted_win32_message exact-window dispatch acknowledged"],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            target_space_before=str(request.coordinate_space or "screen"),
            target_space_after=("window_client" if request.action.startswith("mouse_") else str(request.coordinate_space or "screen")),
            resolved_window=_window_payload_from_metadata(metadata),
            metadata=metadata,
        )


class PyAutoGuiInputBackend(InputBackend):
    name = "foreground_pyautogui"
    actuation_authority_class = "foreground_physical"
    actuation_ownership_domain = "physical_hid"
    actuation_target_scope = "foreground_desktop"
    description = "Foreground pyautogui backend. Optional dependency; not used by default."
    dry_run = False
    cursor_seized = True
    supports_mouse = True
    supports_keyboard = True
    supports_drag = True
    supports_scroll = True
    supports_text = True
    supports_hotkey = True
    supports_window_handle = False
    requires_foreground = True
    foreground_policy = "current_foreground"
    requires_foreground_activation = False
    risk_level = "foreground_real_input"

    def preflight_transport_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        mode = settings.get("keyboard_mode", "pyautogui")
        if mode != "pyautogui" and mode != _WIN32_SCANCODE_MODE:
            raise ValueError("FOREGROUND_KEYBOARD_MODE_INVALID")
        if mode == _WIN32_SCANCODE_MODE and sys.platform != "win32":
            raise RuntimeError("SENDINPUT_SCANCODE_WINDOWS_ONLY")
        return {"keyboard_mode": mode, "pointer_mode": _foreground_pointer_mode(settings)}

    def execute(self, request: InputRequest) -> InputResult:
        started = time.perf_counter()
        current_pointer_mode = (
            request.action == "mouse_click"
            and str(request.target_mode or "") == "current_pointer"
        )
        requested_xy = None
        resolved_xy = None
        if request.x is not None and request.y is not None:
            requested_xy = {"x": int(request.x), "y": int(request.y)}
            resolved_xy = dict(requested_xy)
        keyboard_ok, keyboard_error, keyboard_metadata = validate_keyboard_request(request)
        if not keyboard_ok:
            metadata = dict(request.metadata)
            metadata["keyboard_validation"] = keyboard_metadata
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy=resolved_xy,
                button=request.button if request.action.startswith("mouse_") else "",
                key=keyboard_metadata.get("normalized_key", request.key) if request.action in KEYBOARD_INPUT_ACTIONS or request.action in {"hotkey", "key_sequence", "type_text"} else "",
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=True,
                dry_run=False,
                warnings=["foreground_pyautogui 键盘输入校验失败，真实前台输入未执行。"],
                error=keyboard_error,
                fallback_chain=["foreground_pyautogui keyboard validation failed"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )
        metadata = dict(request.metadata)
        if request.action in KEYBOARD_INPUT_ACTIONS:
            metadata["keyboard_action"] = keyboard_metadata
            request.key = keyboard_metadata.get("normalized_key", request.key)
        try:
            import pyautogui  # type: ignore
        except Exception as exc:
            metadata = dict(metadata)
            metadata["dependency_failure"] = {
                "dependency": "pyautogui",
                "reason": str(exc),
                "backend": self.name,
                "report_hint": "安装命令与使用方法只写入错误报告，不在常规输入控件中弹出。",
            }
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy=resolved_xy,
                button=request.button,
                key=request.key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=True,
                dry_run=False,
                warnings=["foreground_pyautogui 依赖 pyautogui 未安装，真实前台输入未执行。"],
                error=f"pyautogui 不可用：{exc}",
                fallback_chain=[f"foreground_pyautogui failed: {exc}"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        try:
            # V4.13.4 safety gate: keep PyAutoGUI fail-safe enabled.
            # Moving the cursor to a screen corner should still be able to abort runaway foreground input.
            try:
                pyautogui.FAILSAFE = True
            except Exception:
                pass
            with _pyautogui_pause_scope(pyautogui, metadata):
                pointer_mode = _foreground_pointer_mode(_output_transport_settings(metadata))
                scoped_mouse = request.interrupt_requested is not None or metadata.get("execution_scope_release") is True
                use_checked_mouse = sys.platform == "win32" and (scoped_mouse or pointer_mode != "set_cursor_pos")
                button = request.button or "left"

                def check_pointer_issue() -> None:
                    pyautogui.failSafeCheck()
                    self._wait_held_input(0, request.interrupt_requested)

                def place_scoped_pointer(x: int, y: int) -> None:
                    if pointer_mode == "set_cursor_pos":
                        check_pointer_issue()
                        _move_windows_physical_pointer(x, y)
                    else:
                        actual = _move_windows_sendinput_pointer(
                            x, y, relative=pointer_mode == "win32_sendinput_relative", check=check_pointer_issue,
                        )
                        if (actual != (x, y) and request.pointer_landing_admitted is not None
                                and not request.pointer_landing_admitted(actual)):
                            raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH")

                # Causal lower-bound for observation barriers.  PyAutoGUI calls are
                # synchronous from Python's perspective, but the target application
                # can receive and render the input before the call returns.  Record
                # the issuance boundary immediately before entering the backend
                # primitive so a legitimately post-input frame produced during that
                # blocking call is not rejected as "pre-action".  This is a freshness
                # anchor only, never proof that the requested effect occurred.
                final_admission_rejection = _run_dispatch_final_admission(request, metadata)
                if final_admission_rejection is not None:
                    reason = str(
                        final_admission_rejection.get("reason", "final_admission_rejected")
                        or "final_admission_rejected"
                    )
                    return InputResult(
                        ok=False,
                        action=request.action,
                        backend=self.name,
                        target_mode=request.target_mode or "explicit",
                        coordinate_space=request.coordinate_space,
                        requested_xy=requested_xy,
                        resolved_xy=resolved_xy,
                        button=request.button if request.action.startswith("mouse_") else "",
                        key=request.key if request.action in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"} else "",
                        hwnd=request.hwnd,
                        window_title=request.window_title,
                        elapsed_ms=(time.perf_counter() - started) * 1000.0,
                        cursor_seized=False,
                        dry_run=False,
                        warnings=["OutputTransport final admission rejected the action before the atomic issue boundary; no input was sent."],
                        error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{reason}",
                        fallback_chain=["exact pre-issue final admission cancelled dispatch"],
                        timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                        metadata=metadata,
                    )
                if current_pointer_mode:
                    # Give an application a bounded chance to finish an
                    # app-driven cursor relocation before we inspect the pointer.
                    # The exact foreground/window guard still runs afterwards.
                    pointer_settle_s = max(0.0, float(request.duration or 0.0))
                    metadata["current_pointer_settle_ms"] = pointer_settle_s * 1000.0
                    if pointer_settle_s > 0.0:
                        time.sleep(pointer_settle_s)

                exact_foreground_hwnd = int(
                    metadata.get("require_exact_foreground_hwnd", 0)
                    or (request.hwnd if request.action == RELATIVE_MOUSE_MOVE else 0) or 0
                )
                if exact_foreground_hwnd:
                    foreground_ok, foreground_error = _exact_foreground_preissue_check(
                        exact_foreground_hwnd,
                        metadata=metadata,
                    )
                    if not foreground_ok:
                        return InputResult(
                            ok=False,
                            action=request.action,
                            backend=self.name,
                            target_mode=request.target_mode or "explicit",
                            coordinate_space=request.coordinate_space,
                            requested_xy=requested_xy,
                            resolved_xy=resolved_xy,
                            button=request.button if request.action.startswith("mouse_") else "",
                            key=request.key if request.action in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"} else "",
                            hwnd=request.hwnd,
                            window_title=request.window_title,
                            elapsed_ms=(time.perf_counter() - started) * 1000.0,
                            cursor_seized=False,
                            dry_run=False,
                            warnings=[
                                "Exact foreground target changed before the physical issue boundary; no input was sent."
                            ],
                            error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{foreground_error}",
                            fallback_chain=[
                                "exact foreground pre-issue guard cancelled dispatch"
                            ],
                            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                            metadata=metadata,
                        )

                if current_pointer_mode:
                    bound_window = (
                        metadata.get("bound_window")
                        if isinstance(metadata.get("bound_window"), dict)
                        else {}
                    )
                    guard_rect = {}
                    if isinstance(bound_window, dict):
                        candidate = bound_window.get("client_rect")
                        if not isinstance(candidate, dict):
                            candidate = bound_window.get("rect")
                        if isinstance(candidate, dict):
                            guard_rect = dict(candidate)
                    try:
                        left = int(guard_rect.get("left"))
                        top = int(guard_rect.get("top"))
                        right = int(guard_rect.get("right"))
                        bottom = int(guard_rect.get("bottom"))
                        rect_valid = right > left and bottom > top
                    except (TypeError, ValueError):
                        left = top = right = bottom = 0
                        rect_valid = False

                    pointer_error = ""
                    pointer_x = pointer_y = None
                    try:
                        position = pyautogui.position()
                        if hasattr(position, "x") and hasattr(position, "y"):
                            pointer_x = int(position.x)
                            pointer_y = int(position.y)
                        else:
                            pointer_x = int(position[0])
                            pointer_y = int(position[1])
                    except Exception as exc:
                        pointer_error = (
                            "PYAUTOGUI_CURRENT_POINTER_QUERY_FAILED:"
                            f"{type(exc).__name__}:{exc}"
                        )

                    inside = bool(
                        not pointer_error
                        and rect_valid
                        and pointer_x is not None
                        and pointer_y is not None
                        and left <= pointer_x < right
                        and top <= pointer_y < bottom
                    )
                    guard = {
                        "schema_version": "current_pointer_click_guard_v0_1",
                        "target_mode": "current_pointer",
                        "pointer": (
                            {"x": int(pointer_x), "y": int(pointer_y)}
                            if pointer_x is not None and pointer_y is not None
                            else None
                        ),
                        "bound_client_rect": dict(guard_rect),
                        "bound_rect_valid": bool(rect_valid),
                        "inside_bound_window": bool(inside),
                        "exact_foreground_checked": bool(exact_foreground_hwnd),
                        "pointer_move_requested": False,
                        "issue_time_guard": True,
                    }
                    metadata["current_pointer_click_guard"] = guard
                    if not inside:
                        if pointer_error:
                            reason = pointer_error
                        elif not rect_valid:
                            reason = "PYAUTOGUI_CURRENT_POINTER_BOUND_WINDOW_GEOMETRY_REQUIRED"
                        else:
                            reason = "PYAUTOGUI_CURRENT_POINTER_OUTSIDE_BOUND_WINDOW"
                        transition_output_dispatch_lifecycle(
                            metadata,
                            DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
                            transport_id=str(
                                metadata.get("output_transport_id", self.name)
                                or self.name
                            ),
                            action=request.action,
                            detail=reason,
                        )
                        metadata["input_not_issued"] = True
                        metadata["dispatch_cancelled_before_issue"] = True
                        return InputResult(
                            ok=False,
                            action=request.action,
                            backend=self.name,
                            target_mode=request.target_mode or "explicit",
                            coordinate_space="screen",
                            requested_xy=None,
                            resolved_xy=(
                                {"x": int(pointer_x), "y": int(pointer_y)}
                                if pointer_x is not None and pointer_y is not None
                                else None
                            ),
                            button=request.button,
                            key=request.key,
                            hwnd=request.hwnd,
                            window_title=request.window_title,
                            elapsed_ms=(time.perf_counter() - started) * 1000.0,
                            cursor_seized=False,
                            dry_run=False,
                            warnings=[
                                "Current-pointer click was cancelled before issue because the pointer could not be proven inside the exact bound window."
                            ],
                            error=reason,
                            fallback_chain=[
                                "current-pointer exact-bound-window issue guard rejected dispatch"
                            ],
                            timestamp=datetime.now(timezone.utc).isoformat(
                                timespec="milliseconds"
                            ),
                            metadata=metadata,
                        )
                    resolved_xy = {
                        "x": int(pointer_x),
                        "y": int(pointer_y),
                    }

                hold_ms = metadata.get("hold_ms", 0) if request.action == "hotkey" else 0
                if not valid_hotkey_hold(hold_ms):
                    raise ValueError("HOTKEY_HOLD_MS_INVALID")
                use_scancode = (request.action in _SCANCODE_PRESS_ACTIONS and
                                (hold_ms or _output_transport_settings(metadata).get("keyboard_mode") == _WIN32_SCANCODE_MODE))
                if use_scancode:
                    if sys.platform != "win32":
                        raise RuntimeError("SENDINPUT_SCANCODE_WINDOWS_ONLY")
                    pyautogui.failSafeCheck()
                if request.action != RELATIVE_MOUSE_MOVE:
                    transition_output_dispatch_lifecycle(
                        metadata,
                        DISPATCH_PHASE_ISSUED,
                        transport_id=str(metadata.get("output_transport_id", self.name) or self.name),
                        action=request.action,
                        atomic_after_issue=True,
                        detail="backend primitive entered",
                    )
                if request.action == RELATIVE_MOUSE_MOVE:
                    self._move_relative(request, metadata, check_pointer_issue, exact_foreground_hwnd)
                elif use_checked_mouse and request.action in BROAD_MOUSE_ACTIONS:
                    origin = None if current_pointer_mode or (
                        request.action in {"mouse_down", "mouse_up"} and request.x is None and request.y is None
                    ) else (
                        int(request.x), int(request.y)
                    )
                    to = metadata.get("to_xy", {})
                    destination = None
                    if request.action == "mouse_drag":
                        destination = (int(to.get("x", request.x)), int(to.get("y", request.y)))
                    self._issue_checked_mouse(
                        request, metadata, origin=origin, destination=destination,
                        place=place_scoped_pointer,
                        before_press=lambda: self._wait_held_input(0, request.interrupt_requested),
                        scroll=lambda clicks: pyautogui.scroll(clicks),
                    )
                elif (sys.platform == "win32" and request.button in {"x1", "x2"}
                        and request.action in {"mouse_down", "mouse_up", "mouse_click"}):
                    if request.x is not None and request.y is not None:
                        pyautogui.moveTo(int(request.x), int(request.y))
                    phases = {"mouse_down": (0x0080,), "mouse_up": (0x0100,), "mouse_click": (0x0080, 0x0100)}
                    _send_windows_xbutton(request.button, phases[request.action], metadata)
                elif request.action == "mouse_move":
                    pyautogui.moveTo(int(request.x or 0), int(request.y or 0), duration=max(0.0, float(request.duration or 0.0)))
                elif request.action == "mouse_click":
                    click_count = int(request.metadata.get("click_count", 1) or 1) if isinstance(request.metadata, dict) else 1
                    interval = float(request.metadata.get("interval_ms", 0) or 0) / 1000.0 if isinstance(request.metadata, dict) else 0.0
                    settings = _output_transport_settings(metadata)
                    default_hold_ms = float(
                        getattr(self, "mouse_click_hold_ms_default", 0.0) or 0.0
                    )
                    transport_hold_ms = float(
                        _bounded_ms_setting(
                            settings,
                            "mouse_click_hold_ms",
                            default=default_hold_ms,
                        )
                        or 0.0
                    )
                    action_hold_ms = _bounded_ms_setting(
                        metadata,
                        "hold_ms",
                        default=None,
                    )
                    hold_ms = float(
                        transport_hold_ms
                        if action_hold_ms is None
                        else action_hold_ms
                    )
                    pre_click_dwell_s = (
                        0.0
                        if current_pointer_mode
                        else max(0.0, float(request.duration or 0.0))
                    )
                    click_timing = {
                        "schema_version": "pyautogui_mouse_click_timing_v0_1",
                        "click_count": max(1, click_count),
                        "interval_ms": max(0.0, interval * 1000.0),
                        "hold_ms": hold_ms,
                        "hold_source": (
                            "action_metadata"
                            if action_hold_ms is not None
                            else (
                                "output_transport_setting"
                                if "mouse_click_hold_ms" in settings
                                else "backend_default"
                            )
                        ),
                        "pre_click_dwell_ms": (
                            max(0.0, float(request.duration or 0.0)) * 1000.0
                        ),
                        "mode": (
                            "held_down_up_pulse"
                            if hold_ms > 0.0
                            else "pyautogui_click"
                        ),
                        "release_attempted": False,
                        "release_completed": False,
                    }
                    if current_pointer_mode:
                        # Keep the long-sealed explicit mouse-click diagnostic
                        # payload byte-for-byte compatible. These extra facts
                        # exist only for the new current-pointer semantic.
                        click_timing.update(
                            {
                                "pre_click_dwell_phase": "before_current_pointer_guard",
                                "pointer_target_mode": "current_pointer",
                                "pointer_move_requested": False,
                            }
                        )
                    metadata["mouse_click_timing"] = click_timing
                    if not current_pointer_mode:
                        pyautogui.moveTo(int(request.x or 0), int(request.y or 0))
                    if pre_click_dwell_s > 0.0:
                        time.sleep(pre_click_dwell_s)
                    if hold_ms <= 0.0:
                        if current_pointer_mode:
                            pyautogui.click(
                                clicks=max(1, click_count),
                                interval=max(0.0, interval),
                                button=request.button or "left",
                            )
                        else:
                            pyautogui.click(
                                int(request.x or 0),
                                int(request.y or 0),
                                clicks=max(1, click_count),
                                interval=max(0.0, interval),
                                button=request.button or "left",
                            )
                    else:
                        for click_index in range(max(1, click_count)):
                            pressed = False
                            try:
                                pyautogui.mouseDown(button=request.button or "left")
                                pressed = True
                                self._wait_held_input(hold_ms / 1000.0, request.interrupt_requested)
                            finally:
                                if pressed:
                                    click_timing["release_attempted"] = True
                                    pyautogui.mouseUp(button=request.button or "left")
                                    click_timing["release_completed"] = True
                            if interval > 0.0 and click_index + 1 < max(1, click_count):
                                time.sleep(interval)
                elif request.action == "mouse_double_click":
                    pyautogui.click(int(request.x or 0), int(request.y or 0), clicks=2, interval=max(0.0, float(request.metadata.get("interval_ms", 0) or 0) / 1000.0), button=request.button or "left")
                elif request.action == "mouse_down":
                    if request.x is not None and request.y is not None:
                        pyautogui.moveTo(int(request.x), int(request.y))
                    pyautogui.mouseDown(button=request.button or "left")
                elif request.action == "mouse_up":
                    if request.x is not None and request.y is not None:
                        pyautogui.moveTo(int(request.x), int(request.y))
                    pyautogui.mouseUp(button=request.button or "left")
                elif request.action == "mouse_press":
                    hold = max(0.0, float(request.metadata.get("hold_ms", 0) or 0) / 1000.0)
                    pyautogui.moveTo(int(request.x or 0), int(request.y or 0))
                    pyautogui.mouseDown(button=request.button or "left")
                    try:
                        if hold > 0:
                            time.sleep(hold)
                    finally:
                        pyautogui.mouseUp(button=request.button or "left")
                elif request.action == "mouse_drag":
                    to_xy = request.metadata.get("to_xy", {})
                    to_x = int(to_xy.get("x", request.x or 0))
                    to_y = int(to_xy.get("y", request.y or 0))
                    duration = max(0.0, float(request.metadata.get("duration_ms", 0) or 0) / 1000.0)
                    pyautogui.moveTo(int(request.x or 0), int(request.y or 0))
                    pyautogui.dragTo(to_x, to_y, duration=duration, button=request.button or "left")
                elif request.action == "mouse_scroll":
                    pyautogui.moveTo(int(request.x or 0), int(request.y or 0))
                    pyautogui.scroll(int(request.metadata.get("clicks", 0) or 0))
                elif use_scancode:
                    _dispatch_windows_scancode_presses(request, metadata)
                elif request.action == "key_press":
                    key = str(request.key or "")
                    hold = max(0.0, float(request.duration or 0.0))
                    if hold > 0:
                        pyautogui.keyDown(key)
                        release_evidence = _key_press_release_evidence(metadata, request.action)
                        release_evidence.update(state="release_uncertain", down_accepted=True)
                        try:
                            self._wait_held_input(hold, request.interrupt_requested)
                        finally:
                            pyautogui.keyUp(key)
                            release_evidence.update(state="release_confirmed", up_confirmed=True)
                    else:
                        pyautogui.press(key)
                elif request.action == "key_down":
                    pyautogui.keyDown(str(request.key or ""))
                elif request.action == "key_up":
                    pyautogui.keyUp(str(request.key or ""))
                elif request.action == "hotkey":
                    keys = [k for k in str(request.key or "").split("+") if k]
                    if not keys:
                        raise ValueError("hotkey keys are empty")
                    pyautogui.hotkey(*keys)
                elif request.action == "key_sequence":
                    keys = request.metadata.get("keys", []) if isinstance(request.metadata, dict) else []
                    interval = max(0.0, float(request.metadata.get("interval_ms", 0) or 0) / 1000.0) if isinstance(request.metadata, dict) else 0.0
                    if not isinstance(keys, list) or not keys:
                        keys = [k for k in str(request.key or "").split(",") if k]
                    for key in keys:
                        if request.interrupt_requested is not None:
                            self._wait_held_input(0, request.interrupt_requested)
                        pyautogui.press(str(key))
                        if interval > 0:
                            self._wait_held_input(interval, request.interrupt_requested)
                elif request.action == "type_text":
                    text = str(request.metadata.get("text", "") if isinstance(request.metadata, dict) else "")
                    interval = max(0.0, float(request.metadata.get("interval_ms", 0) or 0) / 1000.0) if isinstance(request.metadata, dict) else 0.0
                    _emit_literal_text_exact(
                        pyautogui,
                        text=text,
                        interval=interval,
                        metadata=metadata,
                        wait_for_input=(
                            lambda seconds: self._wait_held_input(seconds, request.interrupt_requested)
                        ) if request.interrupt_requested is not None else None,
                    )
                else:
                    raise ValueError(f"unsupported action: {request.action}")
                # Preserve the existing backend-return boundary for compatibility
                # and diagnostics.  It is intentionally not the primary barrier anchor
                # for blocking user-mode backends because the application may already
                # have rendered the effect before this call returns.
                metadata["input_applied_at_monotonic"] = time.monotonic()
                metadata["input_applied_anchor_contract"] = "output_backend_atomic_input_applied_monotonic_v0_1"
                metadata["input_applied_anchor_precision"] = "backend_call_return_boundary"
        except Exception as exc:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy=resolved_xy,
                button=request.button,
                key=request.key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=not current_pointer_mode,
                dry_run=False,
                error=str(exc),
                fallback_chain=[f"foreground_pyautogui failed: {exc}"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        return InputResult(
            ok=True,
            action=request.action,
            backend=self.name,
            target_mode=request.target_mode or "explicit",
            coordinate_space=request.coordinate_space,
            requested_xy=requested_xy,
            resolved_xy=resolved_xy,
            button=request.button if request.action.startswith("mouse_") else "",
            key=request.key if request.action in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"} else "",
            hwnd=request.hwnd,
            window_title=request.window_title,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            cursor_seized=not current_pointer_mode,
            dry_run=False,
            warnings=[
                (
                    "current_pointer 模式保持系统鼠标位置不变，仅在精确绑定窗口内原地点击；PyAutoGUI FAILSAFE 保持开启。"
                    if current_pointer_mode
                    else "foreground_pyautogui 会移动真实鼠标/键盘，仅适合明确确认后的前台测试；PyAutoGUI FAILSAFE 保持开启。"
                )
            ],
            fallback_chain=["foreground_pyautogui ok"],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            metadata={**metadata, "pyautogui_failsafe": True},
        )


def _windows_virtual_key_code(normalized_key: str | int) -> int:
    if isinstance(normalized_key, int):
        return normalized_key
    key_name = str(normalized_key or "").strip().lower()
    if len(key_name) == 1:
        if "a" <= key_name <= "z":
            return ord(key_name.upper())
        if "0" <= key_name <= "9":
            return ord(key_name)
    # Pause/PrintScreen are not covered by this single scan-code event path.
    if key_name in _WIN32_VK_BY_KEY and key_name not in {"pause", "printscreen"}:
        return _WIN32_VK_BY_KEY[key_name]
    raise ValueError(f"SendInput scan-code backend does not support key: {normalized_key!r}")


def _windows_sendinput_scancode_event(
    normalized_key: str | int,
    *,
    key_up: bool,
) -> dict[str, Any]:
    """Issue one Win32 SendInput keyboard event using scan-code semantics."""

    if sys.platform != "win32":
        raise RuntimeError("SENDINPUT_SCANCODE_WINDOWS_ONLY")

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    vk = _windows_virtual_key_code(normalized_key)
    map_virtual_key = getattr(user32, "MapVirtualKeyW", None)
    send_input = getattr(user32, "SendInput", None)
    get_last_error = getattr(kernel32, "GetLastError", None)
    set_last_error = getattr(kernel32, "SetLastError", None)
    if not callable(map_virtual_key) or not callable(send_input):
        raise RuntimeError("SENDINPUT_SCANCODE_WIN32_API_UNAVAILABLE")

    try:
        scan = int(map_virtual_key(vk, 0) or 0)
    except Exception as exc:
        raise RuntimeError(
            f"SENDINPUT_SCANCODE_MAP_FAILED:{type(exc).__name__}:{exc}"
        ) from exc
    if scan <= 0:
        raise RuntimeError(f"SENDINPUT_SCANCODE_MAP_EMPTY:vk=0x{vk:02X}")

    ULONG_PTR = (
        ctypes.c_ulonglong
        if ctypes.sizeof(ctypes.c_void_p) == 8
        else ctypes.c_ulong
    )

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUTUNION(ctypes.Union):
        # INPUT.cbSize must match the real Win32 INPUT ABI.  Even though this
        # backend emits keyboard input only, the union must include the mouse
        # and hardware variants so sizeof(INPUT) is not accidentally smaller
        # than the platform structure expected by SendInput.
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [
            ("type", wintypes.DWORD),
            ("u", _INPUTUNION),
        ]

    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_SCANCODE = 0x0008
    flags = KEYEVENTF_SCANCODE
    if str(normalized_key or "").strip().lower() in _WIN32_EXTENDED_KEYS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP

    event = INPUT(
        type=1,
        ki=KEYBDINPUT(
            wVk=0,
            wScan=scan & 0xFFFF,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        ),
    )
    try:
        if callable(set_last_error):
            try:
                set_last_error(0)
            except Exception:
                pass
        sent = int(send_input(1, ctypes.byref(event), ctypes.sizeof(INPUT)) or 0)
    except Exception as exc:
        interaction_diagnostics.record("native_input_exception", key=normalized_key,
            key_up=bool(key_up), error_type=type(exc).__name__)
        raise RuntimeError(
            f"SENDINPUT_SCANCODE_CALL_FAILED:{type(exc).__name__}:{exc}"
        ) from exc
    last_error = int(get_last_error() or 0) if callable(get_last_error) else 0
    interaction_diagnostics.native_input(normalized_key, key_up, sent, last_error)
    if sent != 1:
        raise RuntimeError(
            f"SENDINPUT_SCANCODE_NOT_ACCEPTED:sent={sent}:last_error={last_error}"
        )
    return {
        "schema": "windows_sendinput_scancode_event_v0_1",
        "normalized_key": str(normalized_key or ""),
        "virtual_key": int(vk),
        "scan_code": int(scan),
        "key_up": bool(key_up),
        "flags": int(flags),
        "sent_count": int(sent),
        "last_error": int(last_error),
    }


def _windows_scancode_chord(keys: list[str]) -> tuple[str | int, ...]:
    chord: dict[str | int, None] = {}
    for raw_key in keys:
        key = normalize_keyboard_key(raw_key)
        if key == "*":
            # Preserve the calculator/numeric-keypad multiply keystroke.
            key = "multiply"
        try:
            _windows_virtual_key_code(key)
        except ValueError:
            if len(key) != 1:
                raise
            import ctypes

            mapped = int(ctypes.windll.user32.VkKeyScanW(ord(key)))
            shift_state = mapped >> 8
            if shift_state not in (0, 1):
                raise ValueError(f"SENDINPUT_SCANCODE_KEY_NOT_MAPPED:{key!r}") from None
            if shift_state:
                chord["shift"] = None
            chord[mapped & 0xFF] = None
        else:
            chord[key] = None
    return tuple(chord)


def _dispatch_windows_scancode_presses(request: InputRequest, metadata: dict[str, Any]) -> None:
    release = _key_press_release_evidence(metadata, request.action)
    if release is None:
        release = {"down_accepted": False, "up_confirmed": False}
        metadata[f"{request.action}_release"] = release
    hold = float(request.duration or 0) if request.action == "key_press" else (
        metadata.get("hold_ms", 0) / 1000 or 0.04
    )
    events = []
    metadata["sendinput_scancode"] = {
        "schema": "sendinput_scancode_dispatch_v0_1", "events": events,
        "requested_hold_ms": hold * 1000, "automatic_fallback": False,
    }
    if request.action == "key_press":
        groups = [[request.key]]
    elif request.action == "hotkey":
        groups = [metadata.get("keys") or str(request.key or "").split("+")]
    else:
        groups = [[key] for key in metadata["keys"]]
    chords = [_windows_scancode_chord(keys) for keys in groups]
    interval = float(metadata.get("interval_ms", 0)) / 1000
    for index, chord in enumerate(chords):
        InputBackend._wait_held_input(interval if index else 0, request.interrupt_requested)
        held = []
        try:
            for key in chord:
                InputBackend._wait_held_input(0, request.interrupt_requested)
                events.append(_windows_sendinput_scancode_event(key, key_up=False))
                held.append(key)
                release.update(state="release_uncertain", down_accepted=True, up_confirmed=False)
            InputBackend._wait_held_input(hold, request.interrupt_requested)
        finally:
            release_error = None
            for key in reversed(held):
                try:
                    events.append(_windows_sendinput_scancode_event(key, key_up=True))
                except RuntimeError as exc:
                    release_error = release_error or exc
            if release_error is not None:
                raise release_error
            if held:
                release.update(state="release_confirmed", up_confirmed=True)
    metadata["sendinput_scancode"].update(event_count=len(events), all_events_accepted=True)


class BoundForegroundSendInputScanCodeBackend(InputBackend):
    """Exact-window Win32 SendInput backend for scan-code keys and native mouse input."""

    name = "bound_foreground_sendinput_scancode"
    actuation_authority_class = "foreground_physical"
    actuation_ownership_domain = "physical_hid"
    actuation_target_scope = "exact_window"
    description = "Activate the exact bound target, then send scan-code keys and pointer actions."
    dry_run = False
    cursor_seized = True
    supports_mouse = True
    supports_keyboard = True
    supports_drag = True
    supports_scroll = True
    supports_text = False
    supports_hotkey = False
    supports_window_handle = True
    supported_actions = ("key_press", "key_down", "key_up", *BROAD_MOUSE_ACTIONS, RELATIVE_MOUSE_MOVE)
    requires_foreground = True
    foreground_policy = "activate_exact"
    requires_foreground_activation = True
    risk_level = "bound_activate_then_sendinput_scancode_real_input_experimental"

    def preflight_transport_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        if sys.platform != "win32":
            raise RuntimeError(
                "SENDINPUT_SCANCODE_WINDOWS_ONLY:bound_foreground_sendinput_scancode requires Windows"
            )
        mode = str(
            settings.get("foreground_activation_mode", "if_needed") or "if_needed"
        ).strip().lower()
        if mode not in {"if_needed", "always"}:
            raise ValueError(
                "SENDINPUT_SCANCODE_FOREGROUND_ACTIVATION_MODE_INVALID:"
                "expected if_needed or always"
            )
        settle_ms = _bounded_ms_setting(
            settings,
            "foreground_settle_ms",
            default=50.0,
        )
        post_pause_ms = _bounded_ms_setting(
            settings,
            "post_action_pause_ms",
            default=0.0,
        )
        return {
            "transport": "win32_sendinput_scancode",
            "windows_only": True,
            "foreground_activation_mode": mode,
            "foreground_settle_ms": float(settle_ms or 0.0),
            "post_action_pause_ms": float(post_pause_ms or 0.0),
            "keyboard_only": False,
            "relative_mouse": True,
            "absolute_mouse": True,
            "automatic_fallback": False,
        }

    def _move_or_press(self, request: InputRequest, metadata: dict[str, Any]) -> dict[str, int] | None:
        """Resolve both endpoints before issuing the first packet. Releases never require a new grant."""
        import ctypes

        action = request.action
        window = _window_payload_from_metadata(metadata)
        if window["hwnd"] and window["hwnd"] != request.hwnd:
            raise ValueError("SENDINPUT_POINTER_BOUND_WINDOW_MISMATCH")
        rect = window["client_rect"]
        release_here = action == "mouse_up" and request.x is None and request.y is None
        current = action == "mouse_click" and request.target_mode == "current_pointer"

        def check_point(point):
            x, y = point
            if not (rect and rect["left"] <= x < rect["right"] and rect["top"] <= y < rect["bottom"]):
                raise ValueError("SENDINPUT_POINTER_OUTSIDE_BOUND_CLIENT")

        def resolve(x, y, space, target, field):
            sx, sy, _, transform, _, error = resolve_bound_window_target_to_screen(
                x=x, y=y, coordinate_space=space, metadata={**metadata, "action_target": target},
            )
            if error:
                raise ValueError(error)
            region = transform.get("source_region")
            if region and ("width" in region or "w" in region):
                bounds = _rect_from_metadata(region)
                if not bounds or not (0 <= x < bounds["width"] and 0 <= y < bounds["height"]):
                    raise ValueError("SENDINPUT_POINTER_OUTSIDE_SOURCE_REGION")
            check_point((sx, sy))
            metadata[field] = transform
            return sx, sy

        origin = destination = None
        if not (current or release_here):
            origin = resolve(request.x, request.y, request.coordinate_space,
                             metadata.get("from_target" if action == "mouse_drag" else "action_target"),
                             "window_target_transform")
        if action == "mouse_drag":
            end = metadata["to_xy"]
            destination = resolve(end["x"], end["y"], metadata.get("to_coordinate_space",
                                  end.get("coordinate_space", request.coordinate_space)),
                                  metadata.get("to_target"), "drag_destination_transform")

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        landed = None

        def mark_issue():
            transition_output_dispatch_lifecycle(
                metadata, DISPATCH_PHASE_ISSUED,
                transport_id=str(metadata.get("output_transport_id", self.name) or self.name),
                action=action, atomic_after_issue=True, detail="first Win32 SendInput pointer packet",
            )

        def check_issue():
            self._wait_held_input(0, request.interrupt_requested)
            rejection = _run_dispatch_final_admission(request, metadata, preparation_complete=False)
            if rejection is not None:
                raise RuntimeError(rejection["reason"])
            ok, error = _exact_foreground_preissue_check(request.hwnd, metadata=metadata)
            if not ok:
                raise RuntimeError(error)

        def check_move():
            check_issue()
            if landed is None:
                mark_issue()

        def place(x, y):
            nonlocal landed
            landed = _move_windows_sendinput_pointer(x, y, relative=False, check=check_move)
            check_point(landed)
            if (landed != (x, y) and request.pointer_landing_admitted is not None
                    and not request.pointer_landing_admitted(landed)):
                raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH")

        def before_press():
            nonlocal landed
            check_issue()
            actual = _windows_physical_cursor_pos(user32)
            check_point(actual)
            if landed is None:
                mark_issue()  # Click at the current pointer, without an initial move.
            elif actual != landed:
                raise OSError("EXECUTION_SCOPE_POINTER_PLACEMENT_MISMATCH")
            landed = actual

        def wheel(clicks):
            input_type, mouse_type, _ = _windows_send_input_types()
            _send_windows_mouse_motion(user32, input_type(type=0), mouse_type, 0, 0,
                                       0x0800, data=clicks * 120)  # MOUSEEVENTF_WHEEL, WHEEL_DELTA

        if release_here:
            mark_issue()
        self._issue_checked_mouse(request, metadata, origin=origin, destination=destination,
                                  place=place, before_press=before_press, scroll=wheel)
        return {"x": landed[0], "y": landed[1]} if landed is not None else None

    def execute(self, request: InputRequest) -> InputResult:
        started = time.perf_counter()
        metadata = dict(request.metadata or {})
        release_evidence = _key_press_release_evidence(metadata, request.action)
        keyboard_ok, keyboard_error, keyboard_metadata = validate_keyboard_request(request)
        metadata["keyboard_validation"] = keyboard_metadata
        normalized_key = str(
            keyboard_metadata.get("normalized_key", request.key) or ""
        )
        if not keyboard_ok:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["SendInput scan-code 键盘校验失败，未发送真实输入。"],
                error=keyboard_error,
                fallback_chain=["bound_foreground_sendinput_scancode validation failed"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )
        if request.action not in self.supported_actions:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                error=f"SENDINPUT_SCANCODE_UNSUPPORTED_ACTION:{request.action}",
                fallback_chain=["bound_foreground_sendinput_scancode failed closed"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )
        if not request.hwnd:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                error="SENDINPUT_SCANCODE_BOUND_WINDOW_REQUIRED",
                fallback_chain=["bound_foreground_sendinput_scancode failed closed"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        settings = _output_transport_settings(metadata)
        verify_only = str(getattr(self, "foreground_policy", "activate_exact")) == "verify_only"
        if verify_only:
            activated, activation_error = _current_foreground_verify_only_check(
                int(request.hwnd),
                metadata=metadata,
                phase="before_final_admission",
            )
        else:
            mode = str(
                settings.get("foreground_activation_mode", "if_needed") or "if_needed"
            ).strip().lower()
            if mode not in {"if_needed", "always"}:
                mode = "if_needed"
            settle_ms = float(
                _bounded_ms_setting(
                    settings,
                    "foreground_settle_ms",
                    default=50.0,
                )
                or 0.0
            )
            activated, activation_error = _activate_foreground_window_bounded(
                int(request.hwnd),
                metadata=metadata,
                settle_ms=settle_ms,
                stable_ms=0.0,
                stable_poll_ms=25.0,
                mode=mode,
            )
        if not activated:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                error=(
                    (
                        "SENDINPUT_SCANCODE_CURRENT_FOREGROUND_REQUIRED:"
                        if verify_only
                        else "SENDINPUT_SCANCODE_FOREGROUND_ACTIVATION_FAILED:"
                    )
                    + (activation_error or "unknown")
                ),
                fallback_chain=[
                    (
                        "current foreground verify-only gate rejected dispatch"
                        if verify_only
                        else "exact foreground activation rejected dispatch"
                    )
                ],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=False,
                requires_foreground=True,
                metadata=metadata,
            )

        final_admission_rejection = _run_dispatch_final_admission(request, metadata)
        if final_admission_rejection is not None:
            reason = str(
                final_admission_rejection.get(
                    "reason", "final_admission_rejected"
                )
                or "final_admission_rejected"
            )
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{reason}",
                fallback_chain=["exact pre-issue final admission cancelled SendInput"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=True,
                requires_foreground=True,
                metadata=metadata,
            )

        if verify_only:
            foreground_ok, foreground_error = _current_foreground_verify_only_check(
                int(request.hwnd),
                metadata=metadata,
                phase="exact_preissue",
            )
        else:
            foreground_ok, foreground_error = _exact_foreground_preissue_check(
                int(request.hwnd),
                metadata=metadata,
            )
        if not foreground_ok:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                error=(
                    "OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:"
                    + foreground_error
                ),
                fallback_chain=["exact foreground pre-issue guard cancelled SendInput"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=True,
                requires_foreground=True,
                metadata=metadata,
            )

        resolved_xy = None
        try:
            if request.action in BROAD_MOUSE_ACTIONS:
                resolved_xy = self._move_or_press(request, metadata)
                metadata["input_applied_at_monotonic"] = time.monotonic()
                metadata["input_applied_anchor_contract"] = "win32_sendinput_pointer_call_return_v0_1"
            elif request.action == RELATIVE_MOUSE_MOVE:
                self._move_relative(
                    request, metadata, lambda: self._wait_held_input(0, request.interrupt_requested),
                    int(request.hwnd),
                )
                metadata["input_applied_at_monotonic"] = time.monotonic()
                metadata["input_applied_anchor_contract"] = "win32_sendinput_relative_call_return_v0_1"
            else:
                transition_output_dispatch_lifecycle(
                    metadata,
                    DISPATCH_PHASE_ISSUED,
                    transport_id=str(
                        metadata.get("output_transport_id", self.name) or self.name
                    ),
                    action=request.action,
                    atomic_after_issue=True,
                    detail="Win32 SendInput scan-code primitive entered",
                )
                dispatch_evidence = {
                    "schema": "sendinput_scancode_dispatch_v0_1",
                    "events": [],
                    "requested_hold_ms": max(
                        0.0, float(request.duration or 0.0) * 1000.0
                    ),
                    "automatic_fallback": False,
                }
                metadata["sendinput_scancode"] = dispatch_evidence
                events = dispatch_evidence["events"]
                if request.action == "key_press":
                    events.append(
                        _windows_sendinput_scancode_event(
                            normalized_key,
                            key_up=False,
                        )
                    )
                    release_evidence.update(state="release_uncertain", down_accepted=True)
                    try:
                        hold = max(0.0, float(request.duration or 0.0))
                        self._wait_held_input(hold, request.interrupt_requested)
                    finally:
                        events.append(
                            _windows_sendinput_scancode_event(
                                normalized_key,
                                key_up=True,
                            )
                        )
                        release_evidence.update(state="release_confirmed", up_confirmed=True)
                elif request.action == "key_down":
                    events.append(
                        _windows_sendinput_scancode_event(
                            normalized_key,
                            key_up=False,
                        )
                    )
                else:
                    events.append(
                        _windows_sendinput_scancode_event(
                            normalized_key,
                            key_up=True,
                        )
                    )
                dispatch_evidence["event_count"] = len(events)
                dispatch_evidence["all_events_accepted"] = bool(
                    events and all(int(item.get("sent_count", 0) or 0) == 1 for item in events)
                )
                metadata["input_applied_at_monotonic"] = time.monotonic()
                metadata["input_applied_anchor_contract"] = (
                    "win32_sendinput_scancode_call_return_v0_1"
                )
            post_pause_ms = float(
                _bounded_ms_setting(
                    settings,
                    "post_action_pause_ms",
                    default=0.0,
                )
                or 0.0
            )
            if post_pause_ms > 0.0:
                time.sleep(post_pause_ms / 1000.0)
        except Exception as exc:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                error=f"SENDINPUT_SCANCODE_DISPATCH_FAILED:{type(exc).__name__}:{exc}",
                fallback_chain=[f"{self.name} failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=True,
                requires_foreground=True,
                metadata=metadata,
            )

        activation = (
            dict(metadata.get("foreground_activation", {}))
            if isinstance(metadata.get("foreground_activation"), dict)
            else {}
        )
        return InputResult(
            ok=True,
            action=request.action,
            backend=self.name,
            target_mode=request.target_mode or "explicit",
            coordinate_space=request.coordinate_space,
            requested_xy=({"x": request.x, "y": request.y} if request.x is not None and request.y is not None else None),
            resolved_xy=resolved_xy,
            button=request.button if request.action in BROAD_MOUSE_ACTIONS else "",
            key=normalized_key,
            hwnd=request.hwnd,
            window_title=request.window_title,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            cursor_seized=request.action.startswith("mouse_"),
            background=False,
            dry_run=False,
            warnings=[],
            fallback_chain=[
                f"{self.name} exact-window dispatch completed"
            ],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            target_space_before=str(request.coordinate_space or "screen"),
            target_space_after="screen" if resolved_xy else str(request.coordinate_space or "screen"),
            resolved_window=_window_payload_from_metadata(metadata),
            activation_result=activation,
            foreground_activated=True,
            requires_foreground=True,
            metadata=metadata,
        )


class CurrentForegroundSendInputScanCodeBackend(BoundForegroundSendInputScanCodeBackend):
    """Verify-only current-foreground SendInput scan-code compatibility backend."""

    name = "current_foreground_sendinput_scancode"
    description = "Send scan-code keys and pointer actions only to the exact current foreground window."
    risk_level = "current_foreground_verify_only_sendinput_scancode_real_input_experimental"
    foreground_policy = "verify_only"
    requires_foreground_activation = False

    def preflight_transport_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        if sys.platform != "win32":
            raise RuntimeError(
                "SENDINPUT_SCANCODE_WINDOWS_ONLY:"
                "current_foreground_sendinput_scancode requires Windows"
            )
        post_pause_ms = _bounded_ms_setting(
            settings,
            "post_action_pause_ms",
            default=0.0,
        )
        return {
            "transport": "win32_sendinput_scancode",
            "windows_only": True,
            "foreground_policy": "current_foreground_verify_only",
            "activation_api_called": False,
            "post_action_pause_ms": float(post_pause_ms or 0.0),
            "keyboard_only": False,
            "relative_mouse": True,
            "absolute_mouse": True,
            "automatic_fallback": False,
        }


def _pynput_dependency_available() -> bool:
    try:
        return importlib.util.find_spec("pynput") is not None
    except Exception:
        return False


def _pynput_key_object(normalized_key: str, keyboard_module: Any) -> Any:
    key_name = str(normalized_key or "").strip().lower()
    Key = keyboard_module.Key
    KeyCode = keyboard_module.KeyCode

    if len(key_name) == 1 and key_name.isprintable():
        return KeyCode.from_char(key_name)

    special = {
        "enter": "enter",
        "space": "space",
        "esc": "esc",
        "tab": "tab",
        "backspace": "backspace",
        "delete": "delete",
        "up": "up",
        "down": "down",
        "left": "left",
        "right": "right",
        "home": "home",
        "end": "end",
        "pageup": "page_up",
        "pagedown": "page_down",
        "insert": "insert",
        "ctrl": "ctrl",
        "alt": "alt",
        "shift": "shift",
        "win": "cmd",
    }
    attr = special.get(key_name)
    if attr and hasattr(Key, attr):
        return getattr(Key, attr)

    if key_name.startswith("f") and key_name[1:].isdigit():
        number = int(key_name[1:])
        attr = f"f{number}"
        if hasattr(Key, attr):
            return getattr(Key, attr)
        if 1 <= number <= 24:
            return KeyCode.from_vk(0x70 + number - 1)

    if key_name.startswith("num") and key_name[3:].isdigit():
        number = int(key_name[3:])
        if 0 <= number <= 9:
            return KeyCode.from_vk(0x60 + number)

    raise ValueError(f"pynput does not support normalized key: {normalized_key!r}")


class BoundForegroundPynputInputBackend(InputBackend):
    """Experimental generic keyboard comparator using pynput.

    This backend exists to make the historical pynput delivery path testable
    through the normal OutputTransport -> InputService -> canonical Runner
    chain.  It is not a game-specific branch and performs no automatic fallback.
    """

    name = "bound_foreground_pynput"
    actuation_authority_class = "foreground_physical"
    actuation_ownership_domain = "physical_hid"
    actuation_target_scope = "exact_window"
    description = (
        "Activate the exact bound foreground window, then emit keyboard events "
        "through pynput. Experimental compatibility backend; keyboard only."
    )
    dry_run = False
    cursor_seized = False
    supports_mouse = False
    supports_keyboard = True
    supports_drag = False
    supports_scroll = False
    supports_text = False
    supports_hotkey = False
    supports_window_handle = True
    supported_actions = ("key_press", "key_down", "key_up")
    requires_foreground = True
    foreground_policy = "activate_exact"
    requires_foreground_activation = True
    risk_level = "bound_activate_then_foreground_real_input_experimental"

    def preflight_transport_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        if not _pynput_dependency_available():
            raise RuntimeError(
                "PYNPUT_DEPENDENCY_MISSING:pynput is required for bound_foreground_pynput"
            )
        mode = str(settings.get("foreground_activation_mode", "if_needed") or "if_needed").strip().lower()
        if mode not in {"if_needed", "always"}:
            raise ValueError(
                "PYNPUT_FOREGROUND_ACTIVATION_MODE_INVALID:expected if_needed or always"
            )
        settle_ms = _bounded_ms_setting(
            settings,
            "foreground_settle_ms",
            default=50.0,
        )
        post_pause_ms = _bounded_ms_setting(
            settings,
            "post_action_pause_ms",
            default=0.0,
        )
        return {
            "dependency": "pynput",
            "dependency_available": True,
            "foreground_activation_mode": mode,
            "foreground_settle_ms": float(settle_ms or 0.0),
            "post_action_pause_ms": float(post_pause_ms or 0.0),
            "keyboard_only": True,
            "automatic_fallback": False,
        }

    def execute(self, request: InputRequest) -> InputResult:
        started = time.perf_counter()
        metadata = dict(request.metadata or {})
        requested_xy = None
        resolved_xy = None

        if request.action not in KEYBOARD_INPUT_ACTIONS:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=None,
                resolved_xy=None,
                button="",
                key=request.key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["bound_foreground_pynput 当前只用于通用键盘兼容性测试。"],
                error=f"PYNPUT_KEYBOARD_ONLY_UNSUPPORTED_ACTION:{request.action}",
                fallback_chain=[f"{self.name} failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        keyboard_ok, keyboard_error, keyboard_metadata = validate_keyboard_request(request)
        metadata["keyboard_validation"] = keyboard_metadata
        if not keyboard_ok:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy=resolved_xy,
                key=keyboard_metadata.get("normalized_key", request.key),
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["pynput 键盘输入校验失败，未发送真实输入。"],
                error=keyboard_error,
                fallback_chain=["bound_foreground_pynput keyboard validation failed"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        normalized_key = str(keyboard_metadata.get("normalized_key", request.key) or "")
        metadata["keyboard_action"] = dict(keyboard_metadata)
        metadata["pynput_compatibility_probe"] = {
            "schema": "pynput_compatibility_probe_v0_1",
            "backend_id": self.name,
            "normalized_key": normalized_key,
            "requested_hold_ms": max(0.0, float(request.duration or 0.0) * 1000.0),
            "automatic_fallback": False,
        }

        if not request.hwnd:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["精确绑定 pynput 输入要求有效 HWND；未发送真实输入。"],
                error="PYNPUT_BOUND_WINDOW_REQUIRED",
                fallback_chain=[f"{self.name} failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        try:
            from pynput import keyboard as pynput_keyboard  # type: ignore
        except Exception as exc:
            metadata["dependency_failure"] = {
                "dependency": "pynput",
                "reason": str(exc),
                "backend": self.name,
            }
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["pynput 未安装或导入失败，真实输入未执行。"],
                error=f"PYNPUT_DEPENDENCY_UNAVAILABLE:{type(exc).__name__}:{exc}",
                fallback_chain=["bound_foreground_pynput dependency unavailable; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        # Dependency/controller setup belongs to bounded pre-issue preparation,
        # not to an already-running Continuous Controller key-hold budget.
        try:
            key_object = _pynput_key_object(normalized_key, pynput_keyboard)
            controller = pynput_keyboard.Controller()
        except Exception as exc:
            return InputResult(
                ok=False, action=request.action, backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space, key=normalized_key,
                hwnd=request.hwnd, window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                dry_run=False, requires_foreground=True,
                error=f"PYNPUT_DISPATCH_PREPARATION_FAILED:{type(exc).__name__}:{exc}",
                fallback_chain=["pynput preparation failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        # Dependency/controller setup belongs to bounded pre-issue preparation,
        # not to an already-running Continuous Controller key-hold budget.
        try:
            key_object = _pynput_key_object(normalized_key, pynput_keyboard)
            controller = pynput_keyboard.Controller()
        except Exception as exc:
            return InputResult(
                ok=False, action=request.action, backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space, key=normalized_key,
                hwnd=request.hwnd, window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                dry_run=False, requires_foreground=True,
                error=f"PYNPUT_DISPATCH_PREPARATION_FAILED:{type(exc).__name__}:{exc}",
                fallback_chain=["pynput preparation failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        settings = _output_transport_settings(metadata)
        verify_only = str(getattr(self, "foreground_policy", "activate_exact")) == "verify_only"
        if verify_only:
            activated, activation_error = _current_foreground_verify_only_check(
                int(request.hwnd),
                metadata=metadata,
                phase="before_final_admission",
            )
        else:
            mode = str(settings.get("foreground_activation_mode", "if_needed") or "if_needed").strip().lower()
            if mode not in {"if_needed", "always"}:
                mode = "if_needed"
            settle_ms = float(
                _bounded_ms_setting(settings, "foreground_settle_ms", default=50.0)
                or 0.0
            )
            activated, activation_error = _activate_foreground_window_bounded(
                int(request.hwnd),
                metadata=metadata,
                settle_ms=settle_ms,
                stable_ms=0.0,
                stable_poll_ms=25.0,
                mode=mode,
            )
        if not activated:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=[
                    (
                        "绑定目标当前不是前台窗口；verify-only pynput 未发送输入。"
                        if verify_only
                        else "精确绑定窗口未能成为前台窗口；pynput 输入未发送。"
                    )
                ],
                error=(
                    (
                        "PYNPUT_CURRENT_FOREGROUND_REQUIRED:"
                        if verify_only
                        else "PYNPUT_FOREGROUND_ACTIVATION_FAILED:"
                    )
                    + (activation_error or "unknown")
                ),
                fallback_chain=[
                    (
                        "current foreground verify-only gate rejected pynput dispatch"
                        if verify_only
                        else "bound_foreground_pynput exact foreground gate rejected dispatch"
                    )
                ],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=False,
                requires_foreground=True,
                metadata=metadata,
            )

        final_admission_rejection = _run_dispatch_final_admission(request, metadata)
        if final_admission_rejection is not None:
            reason = str(
                final_admission_rejection.get("reason", "final_admission_rejected")
                or "final_admission_rejected"
            )
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["OutputTransport final admission rejected the action before pynput issue."],
                error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{reason}",
                fallback_chain=["exact pre-issue final admission cancelled pynput dispatch"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=True,
                requires_foreground=True,
                metadata=metadata,
            )

        if verify_only:
            foreground_ok, foreground_error = _current_foreground_verify_only_check(
                int(request.hwnd),
                metadata=metadata,
                phase="exact_preissue",
            )
        else:
            foreground_ok, foreground_error = _exact_foreground_preissue_check(
                int(request.hwnd),
                metadata=metadata,
            )
        if not foreground_ok:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["目标窗口在 pynput issue 前失去前台状态；未发送输入。"],
                error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{foreground_error}",
                fallback_chain=["exact foreground pre-issue guard cancelled pynput dispatch"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=True,
                requires_foreground=True,
                metadata=metadata,
            )

        try:
            transition_output_dispatch_lifecycle(
                metadata,
                DISPATCH_PHASE_ISSUED,
                transport_id=str(
                    metadata.get("output_transport_id", self.name) or self.name
                ),
                action=request.action,
                atomic_after_issue=True,
                detail="pynput keyboard primitive entered",
            )
            probe = metadata["pynput_compatibility_probe"]
            events: list[dict[str, Any]] = []
            probe["events"] = events
            if request.action == "key_press":
                hold = max(0.0, float(request.duration or 0.0))
                controller.press(key_object)
                release_evidence = _key_press_release_evidence(metadata, request.action)
                events.append({"event": "key_down", "completed": True})
                release_evidence.update(state="release_uncertain", down_accepted=True)
                try:
                    if hold > 0.0:
                        time.sleep(hold)
                finally:
                    controller.release(key_object)
                    events.append({"event": "key_up", "completed": True})
                    release_evidence.update(state="release_confirmed", up_confirmed=True)
            elif request.action == "key_down":
                controller.press(key_object)
                events.append({"event": "key_down", "completed": True})
            else:
                controller.release(key_object)
                events.append({"event": "key_up", "completed": True})
            probe["event_count"] = len(events)
            probe["all_events_completed"] = bool(
                events and all(bool(item.get("completed", False)) for item in events)
            )

            metadata["input_applied_at_monotonic"] = time.monotonic()
            metadata["input_applied_anchor_contract"] = (
                "pynput_controller_keyboard_call_return_v0_1"
            )
            post_pause_ms = float(
                _bounded_ms_setting(
                    settings,
                    "post_action_pause_ms",
                    default=0.0,
                )
                or 0.0
            )
            if post_pause_ms > 0.0:
                time.sleep(post_pause_ms / 1000.0)
            metadata["pynput_compatibility_probe"]["post_action_pause_ms"] = post_pause_ms
        except Exception as exc:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                key=normalized_key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["pynput dispatch failed; no fallback was attempted."],
                error=f"PYNPUT_DISPATCH_FAILED:{type(exc).__name__}:{exc}",
                fallback_chain=[f"{self.name} failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=True,
                requires_foreground=True,
                metadata=metadata,
            )

        activation = (
            dict(metadata.get("foreground_activation", {}))
            if isinstance(metadata.get("foreground_activation"), dict)
            else {}
        )
        return InputResult(
            ok=True,
            action=request.action,
            backend=self.name,
            target_mode=request.target_mode or "explicit",
            coordinate_space=request.coordinate_space,
            requested_xy=None,
            resolved_xy=None,
            button="",
            key=normalized_key,
            hwnd=request.hwnd,
            window_title=request.window_title,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            cursor_seized=False,
            background=False,
            dry_run=False,
            warnings=[],
            fallback_chain=[f"{self.name} exact-window keyboard dispatch completed"],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            target_space_before=str(request.coordinate_space or "screen"),
            target_space_after=str(request.coordinate_space or "screen"),
            resolved_window=_window_payload_from_metadata(metadata),
            activation_result=activation,
            foreground_activated=True,
            requires_foreground=True,
            metadata=metadata,
        )


class CurrentForegroundPynputInputBackend(BoundForegroundPynputInputBackend):
    """Verify-only predecessor-semantic pynput backend for an already-foreground target."""

    name = "current_foreground_pynput"
    description = (
        "Require the exact bound target to already be foreground, then emit "
        "keyboard events through pynput without calling any foreground-activation API."
    )
    risk_level = "current_foreground_verify_only_pynput_real_input_experimental"
    foreground_policy = "verify_only"
    requires_foreground_activation = False

    def preflight_transport_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        if not _pynput_dependency_available():
            raise RuntimeError(
                "PYNPUT_DEPENDENCY_MISSING:"
                "pynput is required for current_foreground_pynput"
            )
        post_pause_ms = _bounded_ms_setting(
            settings,
            "post_action_pause_ms",
            default=0.0,
        )
        return {
            "dependency": "pynput",
            "dependency_available": True,
            "foreground_policy": "current_foreground_verify_only",
            "activation_api_called": False,
            "post_action_pause_ms": float(post_pause_ms or 0.0),
            "keyboard_only": True,
            "automatic_fallback": False,
        }


class ActivateForegroundPyAutoGuiInputBackend(PyAutoGuiInputBackend):
    name = "activate_foreground_pyautogui"
    actuation_target_scope = "exact_window"
    description = "Activate bound/target foreground window first, then dispatch pyautogui real input."
    supports_window_handle = True
    requires_foreground = True
    foreground_policy = "activate_exact"
    requires_foreground_activation = True
    risk_level = "activate_then_foreground_real_input"

    def preflight_transport_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        raw = dict(settings or {})
        mode = str(
            raw.get("foreground_activation_mode", "if_needed") or "if_needed"
        ).strip().lower()
        if mode not in {"if_needed", "always"}:
            raise ValueError(
                "PYAUTOGUI_FOREGROUND_ACTIVATION_MODE_INVALID:"
                "expected if_needed or always"
            )
        settle_ms = _bounded_ms_setting(
            raw,
            "foreground_settle_ms",
            default=50.0,
        )
        post_pause_ms = _bounded_ms_setting(
            raw,
            "post_action_pause_ms",
            default=0.0,
        )
        return {
            "transport": "foreground_pyautogui",
            "foreground_activation_mode": mode,
            "foreground_settle_ms": float(settle_ms or 0.0),
            "post_action_pause_ms": float(post_pause_ms or 0.0),
            "automatic_fallback": False,
        }

    def _activate_window(self, hwnd: int | None, metadata: dict[str, Any]) -> tuple[bool, str]:
        if not hwnd:
            return False, "no hwnd provided"
        try:
            settings = _output_transport_settings(metadata)
            mode = str(settings.get("foreground_activation_mode", "if_needed") or "if_needed").strip().lower()
            if mode not in {"if_needed", "always"}:
                mode = "if_needed"
            configured_settle_ms = _bounded_ms_setting(
                settings,
                "foreground_settle_ms",
                default=50.0,
            )
            settle_ms = float(configured_settle_ms if configured_settle_ms is not None else 50.0)
            configured_stable_ms = _bounded_ms_setting(
                settings,
                "foreground_stable_ms",
                default=0.0,
            )
            configured_poll_ms = _bounded_ms_setting(
                settings,
                "foreground_stable_poll_ms",
                default=25.0,
                maximum=250.0,
            )
            return _activate_foreground_window_bounded(
                int(hwnd),
                metadata=metadata,
                settle_ms=settle_ms,
                stable_ms=float(configured_stable_ms or 0.0),
                stable_poll_ms=float(configured_poll_ms or 25.0),
                mode=mode,
            )
        except Exception as exc:  # pragma: no cover - platform specific
            metadata["foreground_activation"] = {"hwnd": int(hwnd), "ok": False, "error": str(exc)}
            return False, str(exc)

    def execute(self, request: InputRequest) -> InputResult:
        metadata = dict(request.metadata)
        activated, activation_error = self._activate_window(request.hwnd, metadata)
        request.metadata = metadata
        if not activated and bool(metadata.get("require_foreground_activation", False)):
            requested_xy = {"x": int(request.x), "y": int(request.y)} if request.x is not None and request.y is not None else None
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy=requested_xy,
                button=request.button if request.action.startswith("mouse_") else "",
                key=request.key if request.action in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"} else "",
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=0.0,
                cursor_seized=False,
                dry_run=False,
                warnings=["受控真实输入要求前台激活成功；激活失败，未发送任何输入。"],
                error=f"foreground_activation_required: {activation_error or 'SetForegroundWindow returned false'}",
                fallback_chain=["strict foreground activation gate rejected dispatch"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                foreground_activated=False,
                requires_foreground=True,
                metadata=metadata,
            )
        result = super().execute(request)
        result.backend = self.name
        result.foreground_activated = bool(activated)
        result.requires_foreground = True
        if not activated:
            warning = f"前台激活未确认：{activation_error or 'unknown'}。真实输入仍按当前前台执行，建议检查绑定窗口。"
            result.warnings = list(dict.fromkeys([*result.warnings, warning]))
            result.metadata.setdefault("foreground_activation_warning", warning)
        return result



class BoundForegroundPyAutoGuiInputBackend(ActivateForegroundPyAutoGuiInputBackend):
    name = "bound_foreground_pyautogui"
    actuation_target_scope = "exact_window"
    description = "Resolve bound-window coordinates to screen, activate the bound window, then dispatch foreground pyautogui real input."
    supports_window_handle = True
    requires_foreground = True
    risk_level = "bound_activate_then_foreground_real_input"

    def execute(self, request: InputRequest) -> InputResult:
        metadata = dict(request.metadata)
        requested_xy = {"x": int(request.x), "y": int(request.y)} if request.x is not None and request.y is not None else None
        is_keyboard = request.action in ALL_KEYBOARD_INPUT_ACTIONS
        current_pointer_mode = (
            request.action == "mouse_click"
            and str(request.target_mode or "") == "current_pointer"
        )
        if is_keyboard or request.action == RELATIVE_MOUSE_MOVE:
            resolved_window = _window_payload_from_metadata(metadata)
            transform = {
                "schema_version": "bound_window_target_transform_v1",
                "input": None,
                "output": None,
                "target_space_before": str(request.coordinate_space or "screen"),
                "target_space_after": str(request.coordinate_space or "screen"),
                "window": resolved_window,
                "applied_client_offset": False,
                "applied_region_offset": False,
                "mode": "keyboard_no_coordinate_transform" if is_keyboard else "relative_motion",
                "background": False,
                "note": "Keys and relative motion require no absolute pointer coordinates.",
            }
            screen_x = request.x
            screen_y = request.y
            output_space = str(request.coordinate_space or "screen")
            warnings: list[str] = []
            error = ""
        elif current_pointer_mode:
            resolved_window = _window_payload_from_metadata(metadata)
            screen_x = None
            screen_y = None
            output_space = "screen"
            transform = {
                "schema_version": "bound_window_target_transform_v1",
                "input": None,
                "output": None,
                "target_space_before": "current_pointer",
                "target_space_after": "screen",
                "window": resolved_window,
                "applied_client_offset": False,
                "applied_region_offset": False,
                "mode": "current_pointer_issue_time_no_move",
                "background": False,
                "note": (
                    "current_pointer mouse_click consumes no authored coordinates. "
                    "The physical backend queries and validates the system pointer "
                    "inside the exact bound window immediately before issue."
                ),
            }
            warnings = []
            error = ""
        elif (
            request.action == "mouse_up"
            and request.x is None
            and request.y is None
        ):
            resolved_window = _window_payload_from_metadata(metadata)
            screen_x = None
            screen_y = None
            output_space = str(request.coordinate_space or "screen")
            transform = {
                "schema_version": "bound_window_target_transform_v1",
                "input": None,
                "output": None,
                "target_space_before": output_space,
                "target_space_after": output_space,
                "window": resolved_window,
                "applied_client_offset": False,
                "applied_region_offset": False,
                "mode": "mouse_up_release_current_pointer",
                "background": False,
                "note": (
                    "Stateful mouse_up may release the currently held physical "
                    "button without moving the pointer. No coordinate transform "
                    "is required for terminal cleanup."
                ),
            }
            warnings = []
            error = ""
        else:
            screen_x, screen_y, output_space, transform, warnings, error = resolve_bound_window_target_to_screen(
                x=request.x,
                y=request.y,
                coordinate_space=request.coordinate_space,
                metadata=metadata,
            )
        metadata["window_target_transform"] = transform
        metadata["bound_foreground_output_v1"] = True
        resolved_window = transform.get("window") if isinstance(transform.get("window"), dict) else {}
        target_space_before = str(transform.get("target_space_before", request.coordinate_space or "screen") or "screen")
        target_space_after = str(transform.get("target_space_after", output_space or "screen") or "screen")
        if error:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy=requested_xy,
                button=request.button if request.action.startswith("mouse_") else "",
                key=request.key if request.action in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"} else "",
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=0.0,
                cursor_seized=False,
                dry_run=False,
                warnings=warnings,
                error=error,
                fallback_chain=["bound_foreground coordinate conversion failed"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                target_space_before=target_space_before,
                target_space_after=target_space_after,
                resolved_window=resolved_window,
                metadata=metadata,
            )

        if metadata.get("simulate_dispatch"):
            # Test/contract path: do not import pyautogui or move the real cursor.
            return InputResult(
                ok=True,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=(str(request.coordinate_space or "screen") if is_keyboard else "screen"),
                requested_xy=requested_xy,
                resolved_xy=(None if is_keyboard else {"x": int(screen_x or 0), "y": int(screen_y or 0)}),
                button=request.button if request.action.startswith("mouse_") else "",
                key=request.key if request.action in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"} else "",
                hwnd=request.hwnd,
                window_title=request.window_title,
                elapsed_ms=0.0,
                cursor_seized=False,
                dry_run=True,
                warnings=list(dict.fromkeys([*warnings, "simulate_dispatch=True：仅验证绑定窗口坐标转换，不发送真实输入。"])),
                fallback_chain=["bound_foreground transform simulated"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                target_space_before=target_space_before,
                target_space_after=target_space_after,
                resolved_window=resolved_window,
                metadata=metadata,
            )

        converted = replace(
            request, backend=self.name, x=screen_x, y=screen_y, coordinate_space="screen", metadata=metadata,
        )
        result = super().execute(converted)
        result.backend = self.name
        result.coordinate_space = str(request.coordinate_space or "screen") if is_keyboard else "screen"
        result.requested_xy = requested_xy
        result.resolved_xy = (
            None
            if is_keyboard
            else (
                result.resolved_xy
                if current_pointer_mode
                else (
                    {"x": int(screen_x or 0), "y": int(screen_y or 0)}
                    if screen_x is not None and screen_y is not None
                    else None
                )
            )
        )
        result.warnings = list(dict.fromkeys([*warnings, *result.warnings]))
        result.target_space_before = target_space_before
        result.target_space_after = target_space_after
        result.resolved_window = resolved_window
        activation = result.metadata.get("foreground_activation") if isinstance(result.metadata, dict) else None
        if isinstance(activation, dict):
            result.activation_result = activation
        result.metadata["window_target_transform"] = transform
        return result


class CurrentForegroundPyAutoGuiInputBackend(BoundForegroundPyAutoGuiInputBackend):
    """Exact-window verify-only PyAutoGUI backend for an already-foreground target."""

    name = "current_foreground_pyautogui"
    mouse_click_hold_ms_default = 50.0
    description = (
        "Require the exact bound target to already be foreground, resolve bound "
        "pointer coordinates, then dispatch PyAutoGUI without foreground activation."
    )
    foreground_policy = "verify_only"
    requires_foreground_activation = False
    risk_level = "current_foreground_verify_only_pyautogui_real_input"

    def preflight_transport_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        raw = dict(settings or {})
        post_pause_ms = _bounded_ms_setting(
            raw,
            "post_action_pause_ms",
            default=0.0,
        )
        click_hold_ms = _bounded_ms_setting(
            raw,
            "mouse_click_hold_ms",
            default=self.mouse_click_hold_ms_default,
        )
        return {
            "transport": "current_foreground_pyautogui",
            "foreground_policy": "current_foreground_verify_only",
            "activation_api_called": False,
            "post_action_pause_ms": float(post_pause_ms or 0.0),
            "mouse_click_hold_ms": float(click_hold_ms or 0.0),
            "broad_desktop_actions": True,
            "automatic_fallback": False,
        }

    def _activate_window(
        self,
        hwnd: int | None,
        metadata: dict[str, Any],
    ) -> tuple[bool, str]:
        if not hwnd:
            return False, "no hwnd provided"
        return _current_foreground_verify_only_check(
            int(hwnd),
            metadata=metadata,
            phase="before_final_admission",
        )

    def execute(self, request: InputRequest) -> InputResult:
        metadata = dict(request.metadata or {})
        try:
            hwnd = int(request.hwnd or 0)
        except (TypeError, ValueError):
            hwnd = 0
        if hwnd <= 0:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=(
                    {"x": int(request.x), "y": int(request.y)}
                    if request.x is not None and request.y is not None
                    else None
                ),
                resolved_xy=None,
                button=request.button if request.action.startswith("mouse_") else "",
                key=(
                    request.key
                    if request.action
                    in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"}
                    else ""
                ),
                hwnd=request.hwnd,
                window_title=request.window_title,
                cursor_seized=False,
                dry_run=False,
                warnings=[
                    "current_foreground_pyautogui requires one exact bound HWND; no input was sent."
                ],
                error="PYAUTOGUI_CURRENT_FOREGROUND_BOUND_WINDOW_REQUIRED",
                fallback_chain=[f"{self.name} failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        metadata["require_exact_foreground_hwnd"] = hwnd
        effective_settings = _output_transport_settings(metadata)
        effective_settings.setdefault("post_action_pause_ms", 0.0)
        metadata["output_transport_settings"] = effective_settings
        metadata["current_foreground_verify_only"] = {
            "schema": "current_foreground_verify_only_output_v0_1",
            "backend_id": self.name,
            "activation_api_called": False,
            "automatic_fallback": False,
        }
        request.metadata = metadata
        result = super().execute(request)
        result.backend = self.name
        result.requires_foreground = True
        result.metadata = dict(result.metadata or metadata)
        result.metadata["current_foreground_verify_only"] = {
            "schema": "current_foreground_verify_only_output_v0_1",
            "backend_id": self.name,
            "activation_api_called": False,
            "automatic_fallback": False,
        }
        result.fallback_chain = [
            f"{self.name} exact-current-foreground deterministic dispatch"
        ]
        return result


def _metadata_target_process_id_for_integrity_check(metadata: dict[str, Any]) -> int:
    if not isinstance(metadata, dict):
        return 0
    direct = metadata.get("target_process_id", 0)
    try:
        direct_pid = int(direct or 0)
    except (TypeError, ValueError):
        direct_pid = 0
    if direct_pid > 0:
        return direct_pid
    bound = metadata.get("bound_window", {})
    if isinstance(bound, dict):
        try:
            return max(0, int(bound.get("process_id", 0) or 0))
        except (TypeError, ValueError):
            return 0
    return 0


def _validated_target_process_id_for_integrity_check(
    request: InputRequest,
) -> tuple[int, dict[str, Any]]:
    """Bind the integrity probe to the request's live HWND before reading a PID.

    ProductWindowTarget already carries the expected PID in metadata, but PID is
    ephemeral.  On Windows we read the live HWND owner and refuse to probe an
    unrelated/reused PID when metadata and the current HWND disagree.  This is
    read-only identity evidence; ordinary target authority remains unchanged.
    """

    metadata_pid = _metadata_target_process_id_for_integrity_check(
        dict(request.metadata or {})
    )
    try:
        hwnd = max(0, int(request.hwnd or 0))
    except (TypeError, ValueError):
        hwnd = 0
    evidence: dict[str, Any] = {
        "schema": "input_integrity_target_identity_v0_1",
        "platform": sys.platform,
        "hwnd": hwnd,
        "metadata_process_id": metadata_pid,
        "live_process_id": 0,
        "validated": False,
        "status": "UNKNOWN",
    }

    if sys.platform != "win32":
        evidence["status"] = "UNSUPPORTED_PLATFORM"
        return metadata_pid, evidence
    if hwnd <= 0:
        evidence["status"] = "TARGET_HWND_MISSING"
        return 0, evidence

    try:
        import ctypes
        from ctypes import wintypes

        pid = wintypes.DWORD(0)
        ctypes.windll.user32.GetWindowThreadProcessId(
            ctypes.c_void_p(hwnd),
            ctypes.byref(pid),
        )
        live_pid = int(pid.value or 0)
    except Exception as exc:
        evidence["status"] = "TARGET_PID_QUERY_FAILED"
        evidence["error"] = f"{type(exc).__name__}:{exc}"
        return 0, evidence

    evidence["live_process_id"] = live_pid
    if live_pid <= 0:
        evidence["status"] = "TARGET_PID_UNAVAILABLE"
        return 0, evidence
    if metadata_pid > 0 and metadata_pid != live_pid:
        evidence["status"] = "TARGET_PID_METADATA_MISMATCH"
        evidence["error"] = (
            f"metadata_pid={metadata_pid} live_pid={live_pid}"
        )
        return 0, evidence

    evidence["validated"] = True
    evidence["status"] = "VALIDATED"
    return live_pid, evidence


class BoundForegroundSendInputScanCodePyAutoGuiInputBackend(InputBackend):
    """Exact-window mixed backend with deterministic action-family lanes.

    This is one OutputTransport backend identity, not a fallback chain:
    keyboard primitives are issued through Win32 SendInput scan codes and
    pointer actions are issued through the existing bound PyAutoGUI path.
    Backend selection remains exclusively owned by OutputTransport.
    """

    name = "bound_foreground_sendinput_scancode_pyautogui"

    def preflight_transport_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        raw = dict(settings or {})
        keyboard = BoundForegroundSendInputScanCodeBackend().preflight_transport_settings(raw)
        pointer = BoundForegroundPyAutoGuiInputBackend().preflight_transport_settings(raw)
        return {
            "transport": "bound_foreground_sendinput_scancode_pyautogui",
            "keyboard_lane": "win32_sendinput_scancode",
            "pointer_lane": "bound_foreground_pyautogui",
            "relative_lane": "win32_sendinput_relative",
            "deterministic_action_family_routing": True,
            "automatic_fallback": False,
            "foreground_activation_mode": str(
                keyboard.get("foreground_activation_mode", "if_needed") or "if_needed"
            ),
            "foreground_settle_ms": float(
                keyboard.get("foreground_settle_ms", 0.0) or 0.0
            ),
            "post_action_pause_ms": float(
                keyboard.get("post_action_pause_ms", 0.0) or 0.0
            ),
            "pointer_preflight": dict(pointer),
        }

    def execute(self, request: InputRequest) -> InputResult:
        if request.action in KEYBOARD_INPUT_ACTIONS or request.action == RELATIVE_MOUSE_MOVE:
            lane = "win32_sendinput_relative" if request.action == RELATIVE_MOUSE_MOVE else "win32_sendinput_scancode"
            delegate: InputBackend = BoundForegroundSendInputScanCodeBackend()
        else:
            lane = "bound_foreground_pyautogui"
            delegate = BoundForegroundPyAutoGuiInputBackend()

        result = delegate.execute(request)
        metadata = dict(result.metadata or request.metadata or {})
        metadata["hybrid_input_backend"] = {
            "schema": "bound_foreground_mixed_input_lane_v0_1",
            "backend_id": self.name,
            "lane": lane,
            "deterministic_action_family_routing": True,
            "automatic_fallback": False,
        }
        result.metadata = metadata
        result.backend = self.name
        result.fallback_chain = [
            f"{self.name} deterministic {lane} lane"
        ]
        return result


@observe_background_work("input.non_dry_backend", counter="backend_attempts")
def _execute_observed_input_backend(backend, request):
    # This is the existing dispatch boundary, not evidence that input was issued.
    # Neither request contents nor results enter diagnostics.
    return backend.execute(request)


class InputService:
    """Canonical dispatcher bound to one input-backend descriptor registry.

    Implementations are host-owned and explicitly registered. Descriptor
    registration never selects a backend, and implementation registration never
    invents capability metadata.
    """

    def __init__(
        self,
        *,
        external_integration_host: Any | None = None,
        descriptor_registry: InputBackendDescriptorRegistry | None = None,
    ) -> None:
        self._descriptor_registry = (
            descriptor_registry
            if descriptor_registry is not None
            else default_input_backend_descriptor_registry()
        )
        self._backends: dict[str, InputBackend] = {}
        self.register_backend(DryRunInputBackend())
        self.register_backend(TargetedWin32MessageInputBackend())
        from automation_studio.windows_uia_input_backend import WindowsUIAutomationInputBackend
        self.register_backend(WindowsUIAutomationInputBackend())
        from automation_studio.external_native_input_backend import ExternalNativeCapabilityInputBackend
        self.register_backend(ExternalNativeCapabilityInputBackend(external_integration_host))
        self.register_backend(PyAutoGuiInputBackend())
        self.register_backend(ActivateForegroundPyAutoGuiInputBackend())
        self.register_backend(BoundForegroundPyAutoGuiInputBackend())
        self.register_backend(BoundForegroundSendInputScanCodePyAutoGuiInputBackend())
        self.register_backend(BoundForegroundPynputInputBackend())
        self.register_backend(BoundForegroundSendInputScanCodeBackend())
        self.register_backend(CurrentForegroundPynputInputBackend())
        self.register_backend(CurrentForegroundPyAutoGuiInputBackend())
        self.register_backend(CurrentForegroundSendInputScanCodeBackend())

    @property
    def descriptor_registry(self) -> InputBackendDescriptorRegistry:
        return self._descriptor_registry

    def with_dispatch_validator(self, validator: Callable[[InputRequest, float], Any]) -> "InputService":
        """Run-local admission over the same registered transports, never global state.

        Compose with the existing exact-issue guard. Release primitives remain
        available after cancellation, expiry or target loss.
        """
        scoped = copy(self)
        scoped._backends = dict(self._backends)
        prior = getattr(self, "_dispatch_validator", None)

        def combined(request, moment):
            if prior is not None:
                result = prior(request, moment)
                if result.get("ok") is not True or result.get("admitted") is not True:
                    return {**result, "ok": False, "admitted": False}
                next_result = validator(request, moment)
                if isinstance(result, dict) and isinstance(next_result, dict):
                    return {**result, **next_result}
                return next_result
            return validator(request, moment)

        scoped._dispatch_validator = combined
        return scoped

    def register_backend(self, backend: InputBackend) -> None:
        backend_id = str(backend.name or "").strip()
        descriptor = self._descriptor_registry.require(backend_id)
        backend.bind_descriptor(descriptor)
        self._backends[backend_id] = backend

    def available_backends(self) -> list[dict[str, Any]]:
        return [
            self._descriptor_registry.require(backend_id).to_spec()
            for backend_id in sorted(self._backends)
        ]

    def backend_spec(self, backend_id: str) -> dict[str, Any] | None:
        """Project one registered implementation through canonical descriptor truth."""

        backend_id = str(backend_id or "").strip()
        if backend_id not in self._backends:
            return None
        descriptor = self._descriptor_registry.descriptor(backend_id)
        return None if descriptor is None else descriptor.to_spec()

    def preflight_backend_transport_settings(
        self,
        backend_id: str,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate backend-specific OutputTransport settings without issuing output."""

        backend = self._backends.get(str(backend_id or ""))
        if backend is None:
            raise ValueError(f"unknown input backend: {backend_id}")
        validator = getattr(backend, "preflight_transport_settings", None)
        if not callable(validator):
            return {}
        raw = validator(dict(settings or {}))
        return dict(raw or {}) if isinstance(raw, dict) else {}

    @observe_background_work("input.service.execute", counter="input_requests")
    @interaction_diagnostics.observe_input
    def execute(self, request: InputRequest) -> InputResult:
        backend_name = request.backend or "dry_run"
        scoped_validator = getattr(self, "_dispatch_validator", None)
        needs_admission = request.action not in {"key_up", "mouse_up"}
        if scoped_validator is not None and needs_admission:
            prior = request.dispatch_final_admission

            def validate(moment):
                if prior is not None:
                    original = prior(moment)
                    original = original.to_dict() if hasattr(original, "to_dict") else dict(original)
                    if original.get("ok") is not True or original.get("admitted") is not True:
                        return {**original, "ok": False, "admitted": False}
                else:
                    original = evaluate_output_dispatch_final_admission(
                        request.metadata, issue_boundary_monotonic=moment).to_dict()
                    if original.get("ok") is not True or original.get("admitted") is not True:
                        return {**original, "ok": False, "admitted": False}
                guarded = dict(scoped_validator(request, moment))
                if guarded.get("ok") is not True or guarded.get("admitted") is not True:
                    guarded.update(ok=False, admitted=False)
                guarded["underlying_final_admission"] = original
                return guarded

            request = replace(request, dispatch_final_admission=validate, metadata=dict(request.metadata or {}))
        # Simulation has no physical transport boundary of its own. Honour its
        # target guard here, including when no additional host guard is installed.
        if needs_admission and (scoped_validator is not None or (
            backend_name == "dry_run" and request.dispatch_final_admission is not None
        )):
            rejection = _run_dispatch_final_admission(
                request, request.metadata, preparation_complete=False)
            if rejection is not None:
                rejected_meta = dict(request.metadata or {})
                _key_press_release_evidence(rejected_meta, request.action)
                return InputResult(ok=False, action=request.action, backend=backend_name,
                    error=str(rejection.get("reason", "INPUT_DISPATCH_ADMISSION_REJECTED")),
                    metadata=rejected_meta)
        request.metadata = dict(request.metadata or {})
        dispatch_id = str(
            request.metadata.get("dispatch_id", request.metadata.get("input_dispatch_id", "")) or ""
        )
        transport_id = str(
            request.metadata.get("output_transport_id", backend_name) or backend_name
        )
        ensure_output_dispatch_lifecycle(
            request.metadata,
            dispatch_id=dispatch_id,
            transport_id=transport_id,
            action=request.action,
            atomic_after_issue=True,
        )
        transition_output_dispatch_lifecycle(
            request.metadata,
            DISPATCH_PHASE_ADMITTED,
            dispatch_id=dispatch_id,
            transport_id=transport_id,
            action=request.action,
            detail="input backend admitted request",
        )

        backend = self._backends.get(backend_name)
        backend_spec = self.backend_spec(backend_name)
        if backend is None or backend_spec is None:
            transition_output_dispatch_lifecycle(
                request.metadata,
                DISPATCH_PHASE_FAILED,
                dispatch_id=dispatch_id,
                transport_id=transport_id,
                action=request.action,
                detail="input backend unavailable before issue",
            )
            return InputResult(
                ok=False,
                action=request.action,
                backend=backend_name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy={"x": int(request.x), "y": int(request.y)} if request.x is not None and request.y is not None else None,
                resolved_xy={"x": int(request.x), "y": int(request.y)} if request.x is not None and request.y is not None else None,
                button=request.button,
                key=request.key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                error=f"未知输入后端：{backend_name}",
                fallback_chain=[f"{backend_name} unavailable"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=dict(request.metadata),
            )

        declared_actions = {
            str(item or "")
            for item in backend_spec.get("supported_actions", [])
            if str(item or "")
        }
        if declared_actions and request.action not in declared_actions:
            transition_output_dispatch_lifecycle(
                request.metadata,
                DISPATCH_PHASE_FAILED,
                dispatch_id=dispatch_id,
                transport_id=transport_id,
                action=request.action,
                detail=f"input backend action unsupported: {request.action}",
            )
            requested_xy = (
                {"x": int(request.x), "y": int(request.y)}
                if request.x is not None and request.y is not None
                else None
            )
            return InputResult(
                ok=False,
                action=request.action,
                backend=backend_name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy=dict(requested_xy) if requested_xy is not None else None,
                button=request.button,
                key=request.key,
                hwnd=request.hwnd,
                window_title=request.window_title,
                dry_run=bool(backend_spec.get("dry_run", True)),
                background=bool(backend_spec.get("background", False)),
                cursor_seized=False,
                requires_admin=bool(backend_spec.get("requires_admin", False)),
                requires_foreground=bool(backend_spec.get("requires_foreground", False)),
                real_input_enabled=False,
                safety_confirmed=bool(request.metadata.get("real_input_confirmed", False)),
                error=f"INPUT_BACKEND_ACTION_UNSUPPORTED:{request.action}",
                warnings=[],
                fallback_chain=["canonical descriptor capability rejection; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                backend_capabilities=dict(backend_spec),
                risk_level=str(backend_spec.get("risk_level", "unknown") or "unknown"),
                metadata=dict(request.metadata),
            )

        # Do not activate a window on behalf of an unadmitted pointer request.
        # A terminal up releases an already-owned button without moving it.
        relative = request.action == RELATIVE_MOUSE_MOVE
        native_pointer = (isinstance(backend, BoundForegroundSendInputScanCodeBackend)
                          and request.action in BROAD_MOUSE_ACTIONS
                          and not (request.action == "mouse_up" and request.x is None and request.y is None
                                   and request.metadata.get("supervised_desktop_io_terminal_release") is True))
        if ((relative or native_pointer) and backend_spec.get("actuation_target_scope") == "exact_window"
                and (not request.hwnd or request.dispatch_final_admission is None)):
            reason = "RELATIVE_MOUSE_MOVE_EXACT_TARGET_REQUIRED" if relative else "SENDINPUT_POINTER_EXACT_TARGET_REQUIRED"
            transition_output_dispatch_lifecycle(
                request.metadata, DISPATCH_PHASE_FAILED, action=request.action, detail=reason,
            )
            return InputResult(ok=False, backend=backend_name, action=request.action, hwnd=request.hwnd,
                               error=reason, metadata=request.metadata)

        # Windows integrity/UIPI is a host-side actuation boundary, not a
        # transport-compatibility fact.  For exact-window real backends, compare
        # the issuing Koyori process with the ProductWindowTarget PID before any
        # irreversible native input call.  Higher target integrity fails closed
        # with a distinct diagnosis instead of masquerading as pynput/SendInput
        # or foreground semantic incompatibility.
        target_process_id = 0
        target_identity: dict[str, Any] = {}
        if (
            not bool(backend_spec.get("dry_run", True))
            and (
                bool(backend_spec.get("supports_window_handle", False))
                or (request.hwnd is not None and request.dispatch_final_admission is not None)
            )
        ):
            target_process_id, target_identity = (
                _validated_target_process_id_for_integrity_check(request)
            )
            request.metadata["process_integrity_target_identity"] = dict(
                target_identity
            )
        if target_process_id > 0:
            parity = project_process_integrity_parity(target_process_id)
            request.metadata["process_integrity_parity"] = dict(parity)
            if str(parity.get("status", "") or "") == PARITY_TARGET_HIGHER:
                host = dict(parity.get("host", {}) or {})
                target = dict(parity.get("target", {}) or {})
                detail = (
                    "PRIVILEGE_LEVEL_MISMATCH:"
                    f"host={host.get('integrity_name', 'unknown')} "
                    f"target={target.get('integrity_name', 'unknown')} "
                    f"host_pid={int(host.get('process_id', 0) or 0)} "
                    f"target_pid={int(target.get('process_id', target_process_id) or target_process_id)}"
                )
                transition_output_dispatch_lifecycle(
                    request.metadata,
                    DISPATCH_PHASE_FAILED,
                    dispatch_id=dispatch_id,
                    transport_id=transport_id,
                    action=request.action,
                    detail=detail,
                )
                return InputResult(
                    ok=False,
                    action=request.action,
                    backend=backend_name,
                    target_mode=request.target_mode or "explicit",
                    coordinate_space=request.coordinate_space,
                    requested_xy=(
                        {"x": int(request.x), "y": int(request.y)}
                        if request.x is not None and request.y is not None
                        else None
                    ),
                    resolved_xy=(
                        {"x": int(request.x), "y": int(request.y)}
                        if request.x is not None and request.y is not None
                        else None
                    ),
                    button=request.button,
                    key=request.key,
                    hwnd=request.hwnd,
                    window_title=request.window_title,
                    dry_run=False,
                    background=bool(backend_spec.get("background", False)),
                    cursor_seized=False,
                    requires_admin=True,
                    requires_foreground=bool(backend_spec.get("requires_foreground", False)),
                    real_input_enabled=False,
                    safety_confirmed=bool(request.metadata.get("real_input_confirmed", False)),
                    error=detail,
                    warnings=[
                        "目标进程的 Windows integrity level 高于当前 Koyori；本次真实输入在发送前被拒绝。",
                        "请以管理员方式启动 Koyori，或让目标与 Koyori 处于兼容的权限等级。",
                    ],
                    fallback_chain=["privilege integrity mismatch before issue; no fallback"],
                    timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                    backend_capabilities=dict(backend_spec),
                    risk_level=str(backend_spec.get("risk_level", "unknown") or "unknown"),
                    metadata=dict(request.metadata),
                )

        result = (backend.execute(request) if backend_name == "dry_run"
                  else _execute_observed_input_backend(backend, request))
        result.metadata = dict(result.metadata or request.metadata or {})
        for evidence_key in (
            "process_integrity_target_identity",
            "process_integrity_parity",
        ):
            if evidence_key in request.metadata:
                result.metadata.setdefault(
                    evidence_key,
                    deepcopy(request.metadata[evidence_key]),
                )
        # Backends that know their exact native issue boundary publish ISSUED
        # themselves.  The service owns terminalization for every transport,
        # except a factual CANCELLED_BEFORE_ISSUE result which is already a
        # terminal no-input outcome and must not be rewritten as FAILED.
        lifecycle = output_dispatch_lifecycle_snapshot(result.metadata)
        if str(lifecycle.get("phase", "") or "") != DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE:
            transition_output_dispatch_lifecycle(
                result.metadata,
                DISPATCH_PHASE_COMPLETED if result.ok else DISPATCH_PHASE_FAILED,
                dispatch_id=dispatch_id,
                transport_id=transport_id,
                action=request.action,
                detail=("input backend completed" if result.ok else (result.error or "input backend failed")),
            )
        result.backend_capabilities = dict(backend_spec)
        result.risk_level = str(backend_spec.get("risk_level", "unknown") or "unknown")
        result.requires_foreground = bool(backend_spec.get("requires_foreground", False))
        result.real_input_enabled = not bool(backend_spec.get("dry_run", True))
        result.safety_confirmed = bool((request.metadata or {}).get("real_input_confirmed", False))
        return result
