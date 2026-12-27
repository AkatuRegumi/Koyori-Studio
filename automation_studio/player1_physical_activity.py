from __future__ import annotations

from automation_studio.background_work_diagnostics import background_work

from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics

"""Read-only Player-1 physical keyboard/mouse activity sensing.

P2S6 needs one product-owned fact that answers a narrow question: is the human
currently using the physical keyboard or mouse?  This module owns no input
backend and never emits input.  On Windows it installs low-level keyboard and
mouse hooks only to observe events and ignores events marked by Windows as
injected, so Koyori's own SendInput/PyAutoGUI-style synthetic output does not
self-trigger the Player-1 takeover fence.

Unknown/unavailable telemetry is deliberately fail-closed.  A fresh process does
not claim IDLE until the configured quiet period has elapsed with both hooks
healthy and no physical event observed.
"""

from dataclasses import dataclass, field
import sys
import threading
import time
from typing import Any, Callable, Mapping


PLAYER1_PHYSICAL_ACTIVITY_SCHEMA = "player1_physical_activity_v0_1"
PLAYER1_PHYSICAL_ACTIVITY_CONTRACT = (
    "readonly_windows_low_level_keyboard_mouse_noninjected_activity_"
    "injected_events_ignored_startup_unknown_until_quiet_period_"
    "unknown_fail_closed_no_input_execution_runner_runtimeplan_or_scheduler_authority_v0_1"
)

STATE_UNKNOWN = "UNKNOWN"
STATE_ACTIVE = "ACTIVE"
STATE_IDLE = "IDLE"
PLAYER1_ACTIVITY_STATES = frozenset({STATE_UNKNOWN, STATE_ACTIVE, STATE_IDLE})

DEFAULT_PLAYER1_QUIET_PERIOD_MS = 750
MAX_PLAYER1_QUIET_PERIOD_MS = 60_000

NowMs = Callable[[], int]
ActivityCallback = Callable[[str], None]


class Player1PhysicalActivityError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Player1PhysicalActivitySnapshot:
    state: str
    supported: bool
    source_ready: bool
    sampled_at_ms: int
    started_at_ms: int
    quiet_period_ms: int
    last_physical_event_ms: int
    physical_event_age_ms: int
    keyboard_physical_event_count: int
    mouse_physical_event_count: int
    injected_keyboard_event_count: int
    injected_mouse_event_count: int
    source_error: str = ""
    backend_diagnostics: Mapping[str, Any] = field(default_factory=dict)
    schema: str = PLAYER1_PHYSICAL_ACTIVITY_SCHEMA
    contract: str = PLAYER1_PHYSICAL_ACTIVITY_CONTRACT

    @property
    def player1_active(self) -> bool:
        return self.state == STATE_ACTIVE

    @property
    def player1_idle(self) -> bool:
        return self.state == STATE_IDLE

    @property
    def fail_closed(self) -> bool:
        return self.state != STATE_IDLE

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "state": self.state,
            "supported": bool(self.supported),
            "source_ready": bool(self.source_ready),
            "sampled_at_ms": int(self.sampled_at_ms),
            "started_at_ms": int(self.started_at_ms),
            "quiet_period_ms": int(self.quiet_period_ms),
            "last_physical_event_ms": int(self.last_physical_event_ms),
            "physical_event_age_ms": int(self.physical_event_age_ms),
            "keyboard_physical_event_count": int(self.keyboard_physical_event_count),
            "mouse_physical_event_count": int(self.mouse_physical_event_count),
            "injected_keyboard_event_count": int(self.injected_keyboard_event_count),
            "injected_mouse_event_count": int(self.injected_mouse_event_count),
            "source_error": self.source_error,
            "backend_diagnostics": dict(self.backend_diagnostics or {}),
            "player1_active": bool(self.player1_active),
            "player1_idle": bool(self.player1_idle),
            "unknown_blocks_player2": True,
            "injected_events_count_as_player1": False,
            "read_only": True,
            "input_authority": False,
            "execution_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "background_scheduler_present": False,
        }


class _WindowsLowLevelPhysicalInputBackend:
    """Event-listener backend; owns only Win32 hook lifetime and no decisions."""

    WH_KEYBOARD_LL = 13
    WH_MOUSE_LL = 14
    HC_ACTION = 0
    WM_QUIT = 0x0012
    LLKHF_LOWER_IL_INJECTED = 0x02
    LLKHF_INJECTED = 0x10
    LLMHF_INJECTED = 0x00000001
    LLMHF_LOWER_IL_INJECTED = 0x00000002

    def __init__(self) -> None:
        self.supported = sys.platform == "win32"
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready_event = threading.Event()
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._ready = False
        self._last_error = ""
        self._keyboard_hook_installed = False
        self._mouse_hook_installed = False
        self._physical_callback: Callable[..., None] | None = None
        self._injected_callback: ActivityCallback | None = None
        # Written by the existing hook thread only; immutable tuples let readers
        # inspect counters without taking a new lock on the input callback path.
        self._callback_timings = {kind: (0, 0, 0, 0) for kind in ('keyboard', 'mouse')}
        self._callback_event_age = {kind: (0, 0) for kind in ('keyboard', 'mouse')}

    def _timed_callback(self, kind: str, callback: Callable[..., int]) -> Callable[..., int]:
        def measured(*args: Any) -> int:
            if not background_work.active():
                return callback(*args)
            started, cpu = time.perf_counter_ns(), time.thread_time_ns()
            try:
                return callback(*args)
            finally:
                try:
                    elapsed = time.perf_counter_ns() - started
                    count, total, maximum, total_cpu = self._callback_timings[kind]
                    self._callback_timings[kind] = (count + 1, total + elapsed,
                        max(maximum, elapsed), total_cpu + time.thread_time_ns() - cpu)
                except Exception:
                    pass  # Diagnostics must not replace a hook's result/error.
        return measured

    def _note_callback_event_age(self, kind: str, event_time_ms: int, tick: Callable[[], int] | None) -> None:
        if not background_work.active() or tick is None or event_time_ms <= 0:
            return
        # Both are Win32 GetTickCount DWORD time, including its wraparound.
        try:
            age = (int(tick()) - event_time_ms) & 0xffffffff
            if age <= 60_000:
                count, maximum = self._callback_event_age[kind]
                self._callback_event_age[kind] = (count + 1, max(maximum, age))
        except Exception:
            pass

    def _dispatch_activity(self, kind: str, message: int, flags: int,
                           native_time_ms: int, tick: Callable[[], int]) -> None:
        injected_flags = (self.LLKHF_INJECTED | self.LLKHF_LOWER_IL_INJECTED
                          if kind == "keyboard" else self.LLMHF_INJECTED | self.LLMHF_LOWER_IL_INJECTED)
        injected = bool(flags & injected_flags)
        interaction_diagnostics.physical_event(kind, message, injected, native_time_ms)
        callback = self._injected_callback if injected else self._physical_callback
        if callback is None:
            return
        if injected:
            callback(kind)
        else:
            # Message time and GetTickCount share the DWORD boot clock. Signed
            # subtraction preserves wraparound; same-tick events remain current.
            delta = ((int(tick()) - native_time_ms + 0x80000000) & 0xffffffff) - 0x80000000
            callback(kind, event_age_ms=max(0, delta), message=message, native_time_ms=native_time_ms)

    def start(
        self,
        physical_callback: Callable[..., None],
        injected_callback: ActivityCallback,
        *,
        timeout_s: float = 1.5,
    ) -> bool:
        if not self.supported:
            with self._lock:
                self._last_error = "PLAYER1_ACTIVITY_WINDOWS_REQUIRED"
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return bool(self._ready)
            self._physical_callback = physical_callback
            self._injected_callback = injected_callback
            self._ready = False
            self._last_error = ""
            self._keyboard_hook_installed = False
            self._mouse_hook_installed = False
            self._thread_id = 0
            self._ready_event.clear()
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="koyori-player1-physical-input-hook",
                daemon=True,
            )
            self._thread.start()
        self._ready_event.wait(timeout=max(0.05, float(timeout_s)))
        with self._lock:
            return bool(self._ready)

    def _run(self) -> None:  # pragma: no cover - exercised on Windows product host
        try:
            import ctypes
            from ctypes import wintypes

            ULONG_PTR = getattr(wintypes, "ULONG_PTR", ctypes.c_size_t)

            class KBDLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [
                    ("vkCode", wintypes.DWORD),
                    ("scanCode", wintypes.DWORD),
                    ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD),
                    ("dwExtraInfo", ULONG_PTR),
                ]

            class MSLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [
                    ("pt", wintypes.POINT),
                    ("mouseData", wintypes.DWORD),
                    ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD),
                    ("dwExtraInfo", ULONG_PTR),
                ]

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            hook_result_t = ctypes.c_ssize_t
            HOOKPROC = ctypes.WINFUNCTYPE(
                hook_result_t,
                ctypes.c_int,
                wintypes.WPARAM,
                wintypes.LPARAM,
            )

            set_hook = user32.SetWindowsHookExW
            call_next = user32.CallNextHookEx
            unhook = user32.UnhookWindowsHookEx
            get_message = user32.GetMessageW
            get_module = kernel32.GetModuleHandleW
            get_thread_id = kernel32.GetCurrentThreadId
            get_tick = kernel32.GetTickCount
            get_tick.argtypes = []
            get_tick.restype = wintypes.DWORD

            try:
                set_hook.argtypes = [
                    ctypes.c_int,
                    HOOKPROC,
                    ctypes.c_void_p,
                    wintypes.DWORD,
                ]
                set_hook.restype = ctypes.c_void_p
                call_next.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_int,
                    wintypes.WPARAM,
                    wintypes.LPARAM,
                ]
                call_next.restype = hook_result_t
                unhook.argtypes = [ctypes.c_void_p]
                unhook.restype = wintypes.BOOL
                get_message.argtypes = [
                    ctypes.POINTER(wintypes.MSG),
                    wintypes.HWND,
                    wintypes.UINT,
                    wintypes.UINT,
                ]
                get_message.restype = ctypes.c_int
                get_module.argtypes = [wintypes.LPCWSTR]
                get_module.restype = ctypes.c_void_p
                get_thread_id.argtypes = []
                get_thread_id.restype = wintypes.DWORD
            except Exception:
                # Keep the backend fail-soft for unusual ctypes wrappers; the
                # hook-install/readiness gate still fails closed if calls fail.
                pass

            def keyboard_proc(code: int, wparam: int, lparam: int) -> int:
                if code == self.HC_ACTION:
                    try:
                        row = ctypes.cast(
                            lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)
                        ).contents
                        self._note_callback_event_age('keyboard', int(row.time), get_tick)
                        self._dispatch_activity("keyboard", int(wparam), int(row.flags), int(row.time), get_tick)
                    except Exception:
                        pass
                return int(call_next(None, code, wparam, lparam))

            def mouse_proc(code: int, wparam: int, lparam: int) -> int:
                if code == self.HC_ACTION:
                    try:
                        row = ctypes.cast(
                            lparam, ctypes.POINTER(MSLLHOOKSTRUCT)
                        ).contents
                        self._note_callback_event_age('mouse', int(row.time), get_tick)
                        self._dispatch_activity("mouse", int(wparam), int(row.flags), int(row.time), get_tick)
                    except Exception:
                        pass
                return int(call_next(None, code, wparam, lparam))

            keyboard_callback = HOOKPROC(self._timed_callback('keyboard', keyboard_proc))
            mouse_callback = HOOKPROC(self._timed_callback('mouse', mouse_proc))
            module_handle = get_module(None)

            keyboard_hook = set_hook(
                self.WH_KEYBOARD_LL, keyboard_callback, module_handle, 0
            )
            mouse_hook = set_hook(
                self.WH_MOUSE_LL, mouse_callback, module_handle, 0
            )

            # Ensure this hook thread owns a Win32 message queue before start()
            # reports readiness. This makes immediate bounded shutdown via
            # PostThreadMessageW(WM_QUIT) reliable instead of racing first GetMessage.
            msg = wintypes.MSG()
            try:
                peek_message = user32.PeekMessageW
                peek_message.argtypes = [
                    ctypes.POINTER(wintypes.MSG),
                    wintypes.HWND,
                    wintypes.UINT,
                    wintypes.UINT,
                    wintypes.UINT,
                ]
                peek_message.restype = wintypes.BOOL
                peek_message(ctypes.byref(msg), None, 0, 0, 0)
            except Exception:
                pass

            with self._lock:
                self._thread_id = int(get_thread_id() or 0)
                self._keyboard_hook_installed = bool(keyboard_hook)
                self._mouse_hook_installed = bool(mouse_hook)
                self._ready = bool(keyboard_hook and mouse_hook)
                if not self._ready:
                    self._last_error = (
                        "PLAYER1_ACTIVITY_LOW_LEVEL_HOOK_INSTALL_FAILED:"
                        f"keyboard={bool(keyboard_hook)}:mouse={bool(mouse_hook)}"
                    )
                self._ready_event.set()

            if not keyboard_hook or not mouse_hook:
                if keyboard_hook:
                    unhook(keyboard_hook)
                if mouse_hook:
                    unhook(mouse_hook)
                return

            try:
                while not self._stop_event.is_set():
                    result = int(get_message(ctypes.byref(msg), None, 0, 0))
                    if result <= 0:
                        break
            finally:
                try:
                    unhook(keyboard_hook)
                except Exception:
                    pass
                try:
                    unhook(mouse_hook)
                except Exception:
                    pass
        except Exception as exc:
            with self._lock:
                self._ready = False
                self._last_error = (
                    f"PLAYER1_ACTIVITY_HOOK_EXCEPTION:{type(exc).__name__}:{exc}"
                )[:1000]
                self._ready_event.set()
        finally:
            with self._lock:
                self._ready = False
                self._keyboard_hook_installed = False
                self._mouse_hook_installed = False
                self._thread_id = 0

    def close(self, *, timeout_s: float = 1.0) -> None:
        self._stop_event.set()
        thread = self._thread
        thread_id = 0
        with self._lock:
            thread_id = int(self._thread_id)
            self._physical_callback = None
            self._injected_callback = None
        if self.supported and thread_id:
            try:
                import ctypes

                post_thread_message = ctypes.windll.user32.PostThreadMessageW
                try:
                    from ctypes import wintypes
                    post_thread_message.argtypes = [
                        wintypes.DWORD,
                        wintypes.UINT,
                        wintypes.WPARAM,
                        wintypes.LPARAM,
                    ]
                    post_thread_message.restype = wintypes.BOOL
                except Exception:
                    pass
                post_thread_message(thread_id, self.WM_QUIT, 0, 0)
            except Exception:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(timeout_s)))

    def diagnostics(self) -> dict[str, Any]:
        with self._lock:
            thread = self._thread
            return {
                "schema": "player1_physical_activity_backend_v0_1",
                "backend": "windows_low_level_hooks",
                "supported": bool(self.supported),
                "ready": bool(self._ready),
                "keyboard_hook_installed": bool(
                    self._keyboard_hook_installed
                ),
                "mouse_hook_installed": bool(self._mouse_hook_installed),
                "hook_thread_alive": bool(
                    thread is not None and thread.is_alive()
                ),
                "thread_id_present": bool(self._thread_id),
                "callback_timing_enabled": background_work.active(),
                "callback_timing": {kind: {
                    "count": values[0], "total_wall_ms": values[1] / 1e6,
                    "max_wall_ms": values[2] / 1e6, "total_thread_cpu_ms": values[3] / 1e6,
                    "native_event_age_count": self._callback_event_age[kind][0],
                    "max_native_event_age_ms": self._callback_event_age[kind][1],
                } for kind, values in self._callback_timings.items()},
                "callback_timing_scope": "opt-in; includes CallNextHookEx; event age includes pre-Python scheduling; no input content or file IO",
                "last_error": self._last_error,
                "noninjected_only_for_player1": True,
                "event_listener_not_scheduler": True,
                "input_authority": False,
            }


class Player1PhysicalActivityService:
    """Product-owned activity tracker with a pluggable read-only event backend."""

    def __init__(
        self,
        *,
        quiet_period_ms: int = DEFAULT_PLAYER1_QUIET_PERIOD_MS,
        now_ms: NowMs | None = None,
        backend: Any | None = None,
        on_physical_activity: ActivityCallback | None = None,
    ) -> None:
        if isinstance(quiet_period_ms, bool) or not 0 <= int(
            quiet_period_ms
        ) <= MAX_PLAYER1_QUIET_PERIOD_MS:
            raise Player1PhysicalActivityError(
                "PLAYER1_ACTIVITY_QUIET_PERIOD_INVALID"
            )
        self._quiet_period_ms = int(quiet_period_ms)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._backend = (
            backend if backend is not None else _WindowsLowLevelPhysicalInputBackend()
        )
        self._lock = threading.RLock()
        self._started = False
        self._closed = False
        self._takeover_armed = False
        self._takeover_armed_at_ms = 0
        self._last_event: dict[str, Any] = {}
        self._started_at_ms = 0
        self._source_ready = False
        self._source_error = ""
        self._on_physical_activity = on_physical_activity
        self._last_physical_event_ms = 0
        self._keyboard_physical_event_count = 0
        self._mouse_physical_event_count = 0
        self._injected_keyboard_event_count = 0
        self._injected_mouse_event_count = 0

    @property
    def supported(self) -> bool:
        return bool(getattr(self._backend, "supported", False))

    def _record_physical(self, kind: str, *, event_age_ms: int = 0,
                         message: int = 0, native_time_ms: int = 0) -> None:
        now = max(1, int(self._now_ms()))
        event_at = max(1, now - int(event_age_ms))
        normalized = str(kind or "").strip().lower()
        with self._lock:
            if not self._started or self._closed:
                return
            self._last_event = {"device": normalized, "message": int(message),
                "native_time_ms": int(native_time_ms), "event_age_ms": int(event_age_ms),
                "occurred_at_ms": event_at, "received_at_ms": now,
                "phase": "takeover" if self._takeover_armed and event_at >= self._takeover_armed_at_ms
                         else "startup_handoff"}
            self._last_physical_event_ms = max(
                self._last_physical_event_ms, event_at
            )
            if normalized == "keyboard":
                self._keyboard_physical_event_count += 1
            elif normalized == "mouse":
                self._mouse_physical_event_count += 1
            if (self._takeover_armed and event_at >= self._takeover_armed_at_ms
                    and self._on_physical_activity is not None):
                self._on_physical_activity(normalized)

    def _record_injected(self, kind: str) -> None:
        normalized = str(kind or "").strip().lower()
        with self._lock:
            if not self._started or self._closed:
                return
            if normalized == "keyboard":
                self._injected_keyboard_event_count += 1
            elif normalized == "mouse":
                self._injected_mouse_event_count += 1

    def start(self) -> Player1PhysicalActivitySnapshot:
        with self._lock:
            if self._started:
                return self.snapshot()
            self._started = True
            self._started_at_ms = max(1, int(self._now_ms()))
            self._source_error = ""

        if not self.supported:
            with self._lock:
                self._source_ready = False
                self._source_error = "PLAYER1_ACTIVITY_SOURCE_UNSUPPORTED"
            return self.snapshot()

        try:
            ready = bool(
                self._backend.start(
                    self._record_physical,
                    self._record_injected,
                )
            )
        except Exception as exc:
            ready = False
            with self._lock:
                self._source_error = (
                    f"PLAYER1_ACTIVITY_SOURCE_START_FAILED:"
                    f"{type(exc).__name__}:{exc}"
                )[:1000]
        with self._lock:
            self._source_ready = ready
            if not ready and not self._source_error:
                diag = self._backend_diagnostics()
                self._source_error = str(
                    diag.get("last_error", "")
                    or "PLAYER1_ACTIVITY_SOURCE_NOT_READY"
                )[:1000]
        self.arm_takeover()
        return self.snapshot()

    def arm_takeover(self) -> bool:
        """Atomically hand an idle source to execution; startup activity is retained.

        A queued pre-handoff event may still block Final Admission through ACTIVE,
        but cannot be relabeled as a newly issued takeover request for this Run.
        """
        with self._lock:
            if self._closed or self.snapshot().state != STATE_IDLE:
                return False
            if not self._takeover_armed:
                self._takeover_armed_at_ms = max(1, int(self._now_ms()))
                self._takeover_armed = True
            return True

    def wait_for_idle_handoff(self, wait: Callable[[float], bool]) -> bool:
        """Existing startup quiet-period handoff, cancellable by its run/session.

        No event is discarded. New activity extends its actual quiet boundary;
        after handoff the existing takeover source remains authoritative.
        """
        sample = self.snapshot()
        while sample.source_ready and not self.arm_takeover():
            remaining_ms = max(1, sample.quiet_period_ms - sample.physical_event_age_ms)
            if wait(remaining_ms / 1000.0):
                return False
            sample = self.snapshot()
        return sample.source_ready

    def _backend_diagnostics(self) -> dict[str, Any]:
        method = getattr(self._backend, "diagnostics", None)
        if not callable(method):
            return {}
        try:
            value = method()
            return dict(value or {}) if isinstance(value, Mapping) else {}
        except Exception as exc:
            return {
                "diagnostics_error": f"{type(exc).__name__}:{exc}"[:500]
            }

    def snapshot(self) -> Player1PhysicalActivitySnapshot:
        now = max(1, int(self._now_ms()))
        with self._lock:
            started = self._started
            started_at = int(self._started_at_ms)
            ready = bool(self._source_ready)
            last = int(self._last_physical_event_ms)
            key_count = int(self._keyboard_physical_event_count)
            mouse_count = int(self._mouse_physical_event_count)
            injected_key = int(self._injected_keyboard_event_count)
            injected_mouse = int(self._injected_mouse_event_count)
            error = str(self._source_error)

        if not started or not self.supported or not ready:
            state = STATE_UNKNOWN
            age = 0
        elif last >= started_at:
            age = max(0, now - last)
            state = (
                STATE_ACTIVE
                if age < self._quiet_period_ms
                else STATE_IDLE
            )
        else:
            age = max(0, now - started_at)
            state = (
                STATE_UNKNOWN
                if age < self._quiet_period_ms
                else STATE_IDLE
            )

        return Player1PhysicalActivitySnapshot(
            state=state,
            supported=bool(self.supported),
            source_ready=bool(ready),
            sampled_at_ms=now,
            started_at_ms=started_at,
            quiet_period_ms=self._quiet_period_ms,
            last_physical_event_ms=last,
            physical_event_age_ms=age,
            keyboard_physical_event_count=key_count,
            mouse_physical_event_count=mouse_count,
            injected_keyboard_event_count=injected_key,
            injected_mouse_event_count=injected_mouse,
            source_error=error,
            backend_diagnostics=self._backend_diagnostics(),
        )

    def takeover_requested(self) -> bool:
        """Fail closed: ACTIVE and UNKNOWN both block/interrupt Player-2."""
        return self.snapshot().fail_closed

    def close(self, *, timeout_s: float = 1.0) -> None:
        with self._lock:
            self._closed = True
            self._takeover_armed = False
            self._source_ready = False
        method = getattr(self._backend, "close", None)
        if callable(method):
            try:
                method(timeout_s=timeout_s)
            except TypeError:
                method()
        with self._lock:
            self._source_ready = False

    def diagnostics(self) -> dict[str, Any]:
        with self._lock:
            return {**self.snapshot().to_dict(), "takeover_armed": self._takeover_armed,
                "takeover_armed_at_ms": self._takeover_armed_at_ms,
                "closed": self._closed, "last_physical_event": dict(self._last_event)}


def player1_physical_activity_authority_facts() -> dict[str, Any]:
    return {
        "schema": "player1_physical_activity_authority_facts_v0_1",
        "contract": PLAYER1_PHYSICAL_ACTIVITY_CONTRACT,
        "physical_keyboard_mouse_only": True,
        "windows_injected_input_ignored": True,
        "startup_unknown_until_quiet_period": True,
        "unknown_blocks_player2": True,
        "read_only": True,
        "event_listener_present": True,
        "event_listener_is_scheduler": False,
        "input_authority": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "provider_authority": False,
    }


__all__ = [
    "PLAYER1_PHYSICAL_ACTIVITY_SCHEMA",
    "PLAYER1_PHYSICAL_ACTIVITY_CONTRACT",
    "STATE_UNKNOWN",
    "STATE_ACTIVE",
    "STATE_IDLE",
    "DEFAULT_PLAYER1_QUIET_PERIOD_MS",
    "Player1PhysicalActivityError",
    "Player1PhysicalActivitySnapshot",
    "Player1PhysicalActivityService",
    "player1_physical_activity_authority_facts",
]
