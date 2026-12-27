from __future__ import annotations

"""Process-local system continuity probe for Resident recovery safety.

The probe owns no scheduler, RuntimePlan, Runner, Input, Capture, permission, or
execution authority. ResidentProductProcess polls it from the already-existing
product loop. On Windows it observes two conservative OS facts:

* whether the interactive input desktop is currently switchable, and
* whether time spent outside unbiased interrupt time increased, which signals a
  suspend/hibernate interval.

A detected discontinuity only invalidates ephemeral product facts through their
existing owners. It never restores an old run or grants new execution.
"""

from dataclasses import dataclass
import ctypes
import os
import time
from typing import Any, Callable


SYSTEM_CONTINUITY_SCHEMA = "resident_system_continuity_v0_1"
SYSTEM_CONTINUITY_EVENT_SCHEMA = "resident_system_continuity_event_v0_1"
SYSTEM_CONTINUITY_CONTRACT = (
    "process_local_existing_poll_loop_os_discontinuity_detection_only_no_scheduler_"
    "no_runtimeplan_runner_input_capture_permission_or_execution_authority_"
    "fresh_owner_revalidation_required_after_lock_unlock_suspend_resume_v0_1"
)

EVENT_INTERACTIVE_UNAVAILABLE = "INTERACTIVE_DESKTOP_UNAVAILABLE"
EVENT_INTERACTIVE_RESTORED = "INTERACTIVE_DESKTOP_RESTORED"
EVENT_SUSPEND_RESUME = "SYSTEM_SUSPEND_RESUME"

DEFAULT_SLEEP_JUMP_THRESHOLD_MS = 1_000.0

InteractiveProbe = Callable[[], bool | None]
SleepBiasProbe = Callable[[], float | None]
NowMs = Callable[[], int]


def _windows_interactive_desktop_available() -> bool | None:
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        open_input_desktop = user32.OpenInputDesktop
        open_input_desktop.argtypes = [
            ctypes.c_uint,
            ctypes.c_bool,
            ctypes.c_uint,
        ]
        open_input_desktop.restype = ctypes.c_void_p
        switch_desktop = user32.SwitchDesktop
        switch_desktop.argtypes = [ctypes.c_void_p]
        switch_desktop.restype = ctypes.c_bool
        close_desktop = user32.CloseDesktop
        close_desktop.argtypes = [ctypes.c_void_p]
        close_desktop.restype = ctypes.c_bool

        desktop = open_input_desktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if not desktop:
            return False
        try:
            return bool(switch_desktop(desktop))
        finally:
            close_desktop(desktop)
    except Exception:
        # Unknown must never be promoted to "interactive".
        return None


def _windows_sleep_bias_ms() -> float | None:
    """Return suspend-inclusive uptime minus active unbiased interrupt time."""

    if os.name != "nt":
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_tick_count64 = kernel32.GetTickCount64
        get_tick_count64.argtypes = []
        get_tick_count64.restype = ctypes.c_ulonglong
        query_unbiased = getattr(kernel32, "QueryUnbiasedInterruptTime", None)
        if query_unbiased is None:
            return None
        query_unbiased.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
        query_unbiased.restype = ctypes.c_bool
        active_100ns = ctypes.c_ulonglong()
        if not query_unbiased(ctypes.byref(active_100ns)):
            return None
        uptime_ms = float(get_tick_count64())
        active_ms = float(active_100ns.value) / 10_000.0
        return max(0.0, uptime_ms - active_ms)
    except Exception:
        return None


@dataclass(frozen=True)
class ResidentSystemContinuityEvent:
    generation: int
    event_kind: str
    occurred_at_ms: int
    interactive_desktop_available: bool | None
    sleep_bias_delta_ms: float
    continuity_break: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SYSTEM_CONTINUITY_EVENT_SCHEMA,
            "contract": SYSTEM_CONTINUITY_CONTRACT,
            "generation": int(self.generation),
            "event_kind": str(self.event_kind),
            "occurred_at_ms": int(self.occurred_at_ms),
            "interactive_desktop_available": self.interactive_desktop_available,
            "sleep_bias_delta_ms": float(self.sleep_bias_delta_ms),
            "continuity_break": bool(self.continuity_break),
            "fresh_target_resolution_required": True,
            "fresh_evidence_required": True,
            "fresh_authorization_required_for_execution": True,
            "old_scene_state_reusable": False,
            "old_window_lease_reusable": False,
            "old_execution_resumed": False,
            "execution_authority": False,
        }


class ResidentSystemContinuityProbe:
    """Passive probe called only by the existing ResidentProductProcess loop."""

    def __init__(
        self,
        *,
        now_ms: NowMs | None = None,
        interactive_probe: InteractiveProbe | None = None,
        sleep_bias_probe: SleepBiasProbe | None = None,
        sleep_jump_threshold_ms: float = DEFAULT_SLEEP_JUMP_THRESHOLD_MS,
    ) -> None:
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._interactive_probe = interactive_probe or _windows_interactive_desktop_available
        self._sleep_bias_probe = sleep_bias_probe or _windows_sleep_bias_ms
        self._sleep_jump_threshold_ms = max(100.0, float(sleep_jump_threshold_ms))
        self._initialized = False
        self._generation = 0
        self._last_interactive: bool | None = None
        self._last_sleep_bias_ms: float | None = None
        self._last_event: dict[str, Any] = {}
        self._poll_count = 0

    def poll(self) -> ResidentSystemContinuityEvent | None:
        self._poll_count += 1
        interactive = self._interactive_probe()
        sleep_bias = self._sleep_bias_probe()
        now = int(self._now_ms())

        if not self._initialized:
            self._initialized = True
            self._last_interactive = interactive
            self._last_sleep_bias_ms = sleep_bias
            return None

        sleep_delta = 0.0
        if sleep_bias is not None and self._last_sleep_bias_ms is not None:
            sleep_delta = max(0.0, float(sleep_bias) - float(self._last_sleep_bias_ms))

        event_kind = ""
        if sleep_delta >= self._sleep_jump_threshold_ms:
            event_kind = EVENT_SUSPEND_RESUME
        elif interactive is not None and self._last_interactive is not None and interactive != self._last_interactive:
            event_kind = (
                EVENT_INTERACTIVE_RESTORED
                if interactive
                else EVENT_INTERACTIVE_UNAVAILABLE
            )

        self._last_interactive = interactive
        self._last_sleep_bias_ms = sleep_bias

        if not event_kind:
            return None

        self._generation += 1
        event = ResidentSystemContinuityEvent(
            generation=self._generation,
            event_kind=event_kind,
            occurred_at_ms=now,
            interactive_desktop_available=interactive,
            sleep_bias_delta_ms=sleep_delta,
        )
        self._last_event = event.to_dict()
        return event

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": SYSTEM_CONTINUITY_SCHEMA,
            "contract": SYSTEM_CONTINUITY_CONTRACT,
            "generation": int(self._generation),
            "initialized": bool(self._initialized),
            "poll_count": int(self._poll_count),
            "interactive_desktop_available": self._last_interactive,
            "sleep_bias_ms": self._last_sleep_bias_ms,
            "sleep_jump_threshold_ms": float(self._sleep_jump_threshold_ms),
            "last_event": dict(self._last_event),
            "uses_existing_product_poll_loop": True,
            "background_thread_present": False,
            "hidden_scheduler_present": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "permission_authority": False,
        }


__all__ = [
    "SYSTEM_CONTINUITY_SCHEMA",
    "SYSTEM_CONTINUITY_EVENT_SCHEMA",
    "SYSTEM_CONTINUITY_CONTRACT",
    "EVENT_INTERACTIVE_UNAVAILABLE",
    "EVENT_INTERACTIVE_RESTORED",
    "EVENT_SUSPEND_RESUME",
    "DEFAULT_SLEEP_JUMP_THRESHOLD_MS",
    "ResidentSystemContinuityEvent",
    "ResidentSystemContinuityProbe",
]
