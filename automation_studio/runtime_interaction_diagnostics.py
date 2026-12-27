"""Opt-in read-only projection into BackgroundWorkDiagnostics, never a controller.

No new thread, hook, timer, capture, input or execution authority. Existing
RunControl observer samples code locations and read-only Windows state. Physical
event ingress comes only from the already-installed Player-1 listener.
"""
from __future__ import annotations

from collections import deque
from functools import wraps
import hashlib
import os
from pathlib import Path
import sys
import threading
import time
import uuid

from automation_studio.background_work_diagnostics import background_work


def _identifier(value):
    # Preserve opaque IDs for correlation; paths, free text and credentials never pass.
    value = str(value or "")
    return value if len(value) <= 128 and value and all(c.isalnum() or c in "_-. :" for c in value) and " " not in value else ""


def _symbol(value):
    value = str(value or "").lower()
    if (len(value) == 1 and value.isascii() and value.isalnum()) or value in {
        "esc", "escape", "left", "right", "up", "down", "space", "enter", "tab",
        "shift", "ctrl", "alt", "home", "end", "delete", "insert", "pageup", "pagedown",
        "backspace", "lbutton", "rbutton", "middle"} or value in {f"f{i}" for i in range(1, 25)} or value in {f"num{i}" for i in range(10)}:
        return value
    return "OTHER" if value else ""


def _reason_code(value):
    prefix = str(value or "").split(":", 1)[0]
    return prefix if prefix and len(prefix) <= 80 and all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789" for c in prefix) else "UNKNOWN"


def _windows_state(keys):
    """No titles, paths, coordinates, activation, queue pumping or input calls."""
    if os.name != "nt":
        return {"available": False}
    import ctypes
    from ctypes import wintypes
    class GUIINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
            *[(name, wintypes.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")],
            ("rect", wintypes.RECT)]
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUIINFO)]
    user.GetGUIThreadInfo.restype = wintypes.BOOL
    user.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user.GetAsyncKeyState.restype = ctypes.c_short
    foreground = int(user.GetForegroundWindow() or 0)
    info = GUIINFO(); info.cbSize = ctypes.sizeof(info)
    ok = bool(user.GetGUIThreadInfo(0, ctypes.byref(info)))
    foreground_after = int(user.GetForegroundWindow() or 0)
    vk = {"esc": 0x1b, "escape": 0x1b, "left": 0x25, "up": 0x26, "right": 0x27,
          "down": 0x28, "space": 0x20, "enter": 0x0d, "shift": 0x10, "ctrl": 0x11, "alt": 0x12}
    states = {}
    for key in keys[:8]:
        code = vk.get(key)
        if code is None and len(key) == 1 and key.isascii() and key.isalnum():
            code = ord(key.upper())
        if code is not None:
            states[key] = "DOWN" if user.GetAsyncKeyState(code) & 0x8000 else "NOT_REPORTED_DOWN"
    return {"available": True, "foreground_hwnd": foreground,
            "foreground_stable_during_read": foreground == foreground_after,
            "gui_info_ok": ok, "focus_hwnd": int(info.focus or 0) if ok else None,
            "capture_hwnd": int(info.capture or 0) if ok else None,
            "authored_key_state": states,
            "key_zero_meaning": "not proof of release; desktop/access failure also returns zero"}


class RuntimeInteractionDiagnostics:
    def __init__(self, *, enabled=False, profiler=background_work, windows_state=_windows_state):
        self.enabled = enabled
        self.profiler = profiler
        self._windows_state = windows_state
        self._local = threading.local()
        self._lock = threading.Lock()
        self._threads = {}
        self._last_sample = {}
        self._last_move = 0.0
        self._recent_keys = deque(maxlen=8)

    def active(self):
        return self.enabled and self.profiler.active()

    def record(self, category, **fields):
        if self.active():
            try:
                context = dict(getattr(self._local, "context", {}) or {})
                context.update(fields)
                self.profiler.record_fact(category, context)
            except Exception:
                pass

    def trace_runner(self, function):
        @wraps(function)
        def traced(*args, **kwargs):
            if not self.active():
                return function(*args, **kwargs)
            previous = getattr(self._local, "context", None)
            tid = threading.get_ident()
            with self._lock:
                old = self._threads.get(tid)
                if len(self._threads) < 4 or tid in self._threads:
                    self._threads[tid] = {"run_id": "", "node_id": ""}
            self._local.context = {}
            try:
                return function(*args, **kwargs)
            finally:
                self.record("runner_return")
                self._local.context = previous
                with self._lock:
                    self._threads.pop(tid, None)
                    if old is not None:
                        self._threads[tid] = old
        return traced

    def runner_event(self, event, run_id, node_id="", state="", **extra):
        if not self.active():
            return
        previous = getattr(self._local, "context", {}) or {}
        context = {"run_id": _identifier(run_id), "node_id": _identifier(node_id) or (
            previous.get("node_id", "") if previous.get("run_id") == run_id else "")}
        self._local.context = context
        with self._lock:
            if threading.get_ident() in self._threads:
                self._threads[threading.get_ident()] = context
        self.record("runner_event", event=_identifier(event), state=_identifier(state),
                    **{k: _identifier(v) for k,v in extra.items() if k in ("op", "outcome", "next_node")})

    def observe_input(self, function):
        @wraps(function)
        def traced(service, request, *args, **kwargs):
            if not self.active():
                return function(service, request, *args, **kwargs)
            key = _symbol(request.key)
            if key and key != "OTHER":
                with self._lock:
                    if key not in self._recent_keys:
                        self._recent_keys.append(key)
            previous = getattr(self._local, "context", None)
            self._local.context = dict(previous or {}, input_request_ref=uuid.uuid4().hex)
            self.record("input_request", action=_identifier(request.action), key=key,
                        backend=_identifier(request.backend), target_hwnd=int(request.hwnd or 0))
            try:
                result = function(service, request, *args, **kwargs)
            except BaseException as exc:
                self.record("input_exception", error_type=type(exc).__name__)
                self._local.context = previous
                raise
            try:
                metadata = result.metadata or {}
                lifecycle = metadata.get("output_dispatch_lifecycle", {})
                release = metadata.get("key_press_release", {})
                native = metadata.get("sendinput_scancode", {})
                events = [{k: e[k] for k in ("key_up", "sent_count", "last_error", "scan_code", "flags")
                           if isinstance(e.get(k), (bool, int))}
                          for e in native.get("events", [])[:8] if isinstance(e, dict)]
                activation = metadata.get("foreground_activation", {})
                windows = {k:activation[k] for k in ("foreground_hwnd_before", "foreground_hwnd_after")
                           if isinstance(activation.get(k), int)}
                self.record("input_result", action=_identifier(request.action), key=key,
                    backend=_identifier(result.backend), ok=bool(result.ok), dry_run=bool(result.dry_run),
                    elapsed_ms=float(result.elapsed_ms), dispatch_id=_identifier(lifecycle.get("dispatch_id")),
                    phase=_identifier(lifecycle.get("phase")), issue_boundary_available=bool(lifecycle.get("issue_boundary_available")),
                    native_events=events, release_state=_identifier(release.get("state")),
                    activation=windows, error_present=bool(result.error),
                    error_code=_reason_code(result.error) if result.error else "")
            except Exception:
                self.record("diagnostic_projection_error", boundary="input")
            self._local.context = previous
            return result
        return traced

    def native_input(self, key, key_up, sent, error):
        if not self.active():
            return
        self.record("native_sendinput", key=_symbol(key), key_up=bool(key_up),
                    sent_count=int(sent), last_error=int(error), application_effect="UNKNOWN")

    def ownership(self, event, owner, key, held_keys, held_buttons, reason=""):
        if not self.active():
            return
        self.record("input_ownership", event=_identifier(event), owner=_identifier(owner),
                    key=_symbol(key), held_keys=[_symbol(k) for k in sorted(held_keys)[:32]],
                    held_buttons=[_symbol(k) for k in sorted(held_buttons)[:8]],
                    reason_kind=_identifier(str(reason).split(":", 1)[0]))

    def physical_event(self, device, message, injected, native_time_ms):
        if not self.active():
            return
        # Existing callback only. No keys/coordinates, no I/O or stack sampling here.
        now = time.monotonic()
        if int(message) == 0x0200:
            if now - self._last_move < .1:
                return
            self._last_move = now
        try:
            self.profiler.record_fact("physical_input_observed", dict(device=device, message=int(message),
                injected=bool(injected), native_time_ms=int(native_time_ms)), nonblocking=True)
        except Exception:
            pass

    def control_event(self, event, run_id, state, node_id, tick_index):
        if not self.active():
            return
        callers = []
        if event in {"pause_requested", "resumed", "stop_requested", "cancel_requested", "interrupted", "finished"}:
            frame = sys._getframe(1)
            try:
                while frame is not None and len(callers) < 5:
                    callers.append({"module": Path(frame.f_code.co_filename).name,
                                    "function": frame.f_code.co_name, "line": frame.f_lineno})
                    frame = frame.f_back
            finally:
                del frame
        self.record("run_control_event", event=_identifier(event), run_id=_identifier(run_id),
            state=_identifier(state), node_id=_identifier(node_id), tick_index=int(tick_index), callers=callers)

    def observe_capture(self, function):
        @wraps(function)
        def traced(*args, **kwargs):
            if not self.active():
                return function(*args, **kwargs)
            self.record("capture_request")
            try:
                result = function(*args, **kwargs)
            except BaseException as exc:
                self.record("capture_error", error_type=type(exc).__name__)
                raise
            try:
                frame = getattr(result, "frame", result)
                if frame is not None and hasattr(frame, "captured_at_monotonic"):
                    self.frame(frame)
                else:
                    self.record("capture_result", ok=bool(getattr(result, "ok", False)), frame_available=False)
            except Exception:
                self.record("diagnostic_projection_error", boundary="capture")
            return result
        return traced

    def frame(self, frame):
        if not self.active():
            return
        metadata = getattr(frame, "metadata", {}) or {}
        generation = {k: (_identifier(metadata[k]) if isinstance(metadata[k], str) else metadata[k]) for k in (
            "source_generation", "window_generation", "device_generation", "backend_generation")
            if isinstance(metadata.get(k), (str, int, float, bool))}
        payload = frame.data or b""
        # Bounded sample, not a full image equality/cached-frame proof. No pixels exported.
        fingerprint = hashlib.sha256(bytes(memoryview(payload)[::max(1, len(payload)//256)])).hexdigest() if payload else ""
        self.record("capture_frame", frame_id=int(frame.frame_id), provider_id=_identifier(frame.provider_id),
            captured_at_monotonic=float(frame.captured_at_monotonic), age_ms=(time.monotonic()-frame.captured_at_monotonic)*1000 if frame.captured_at_monotonic else None,
            coordinate_space=_identifier(frame.coordinate_space), generations=generation,
            sampled_pixel_fingerprint=fingerprint, pixel_identity_kind="sample only; equality is not proof of cached capture")

    def sample_if_due(self, control=None):
        """Called on existing observer/timer; never creates a sampling thread."""
        if not self.active():
            return
        tid = threading.get_ident(); now = time.monotonic()
        if now - self._last_sample.get(tid, 0) < .25:
            return
        self._last_sample[tid] = now
        if len(self._last_sample) > 32:
            self._last_sample.pop(next(iter(self._last_sample)))
        try:
            with self._lock:
                threads, keys = dict(self._threads), list(self._recent_keys)
            frames = sys._current_frames()
            stacks = []
            frame = None
            try:
                for identity, context in threads.items():
                    frame = frames.get(identity); stack = []
                    while frame is not None and len(stack) < 16:
                        stack.append({"module": Path(frame.f_code.co_filename).name,
                                      "function": frame.f_code.co_name, "line": frame.f_lineno})
                        frame = frame.f_back
                    stacks.append(dict(context, worker_thread_id=identity, stack=stack))
                del frame
            finally:
                del frames
            state = self._windows_state(keys)
            snapshot = control.snapshot() if control is not None else {}
            self.record("runtime_sample", stacks=stacks, windows=state,
                run_control={k:snapshot[k] for k in ("run_id", "state", "tick_index", "stop_requested", "pause_requested", "cancel_requested") if k in snapshot})
            self.profiler.service_snapshot_request()
        except Exception:
            pass


interaction_diagnostics = RuntimeInteractionDiagnostics(
    enabled=os.environ.get("KOYORI_INTERACTION_DIAGNOSTICS", "") == "1")
