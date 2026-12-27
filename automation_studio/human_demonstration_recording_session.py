from __future__ import annotations

from automation_studio.background_work_diagnostics import background_work

"""HD2 explicitly armed human-demonstration recording session.

HD2 is an observation-only product surface.  It arms a bounded, target-window-
filtered human keyboard/mouse observer only after an explicit caller request,
correlates those raw observations with fresh SceneState snapshots obtained from
the existing Resident observation authority, and commits exactly one HD1
HumanDemonstrationEpisode when explicitly ended.

The session does not dispatch input, segment demonstrations, induce a capability,
mutate Learned Capability Registry truth, materialize Blueprints, construct a
RuntimePlan, or invoke the Runner.  Raw human input remains evidence, not
capability truth.
"""

from copy import deepcopy
from dataclasses import dataclass
import os
import threading
import time
from typing import Any, Callable, Mapping, Protocol

from automation_studio.human_demonstration_episode_evidence import (
    DEFAULT_MAX_INPUT_EVENTS,
    DEFAULT_MAX_SCENE_ANCHORS,
    HumanDemonstrationEpisodeEvidenceStore,
    HumanDemonstrationEvidenceError,
    build_human_demonstration_episode,
    make_scene_anchor,
)
from automation_studio.manual_learning_control_input import (
    strip_manual_learning_completion_suffix_for_commit,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (
    HumanDemonstrationVisualAnchorEvidenceStore,
    HumanDemonstrationVisualAnchorError,
)


HUMAN_DEMONSTRATION_RECORDING_SCHEMA = "human_demonstration_recording_session_v0_1"
HUMAN_DEMONSTRATION_RECORDING_CONTRACT = (
    "explicitly_armed_target_window_filtered_human_input_observation_plus_existing_resident_fresh_scenestate_"
    "correlation_to_hd1_episode_no_input_dispatch_no_segmentation_no_induction_no_registry_or_runtime_authority_v0_1"
)

DEFAULT_SCENE_SAMPLE_INTERVAL_MS = 1_000
MIN_SCENE_SAMPLE_INTERVAL_MS = 250
MAX_SCENE_SAMPLE_INTERVAL_MS = 10_000
DEFAULT_MOUSE_MOVE_MIN_INTERVAL_MS = 16


class HumanDemonstrationRecordingError(RuntimeError):
    pass


class HumanInputObservationBackend(Protocol):
    def start(self, *, target_hwnd: int, callback: Callable[[Mapping[str, Any]], None]) -> None: ...
    def stop(self, *, timeout_s: float = 2.0) -> None: ...
    def status(self) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class HumanDemonstrationRecordingSnapshot:
    active: bool
    episode_id: str
    session_id: str
    target_hwnd: int
    input_event_count: int
    scene_anchor_count: int
    elapsed_ms: int
    last_error: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": HUMAN_DEMONSTRATION_RECORDING_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_RECORDING_CONTRACT,
            "active": bool(self.active),
            "episode_id": self.episode_id,
            "session_id": self.session_id,
            "target_hwnd": int(self.target_hwnd),
            "input_event_count": int(self.input_event_count),
            "scene_anchor_count": int(self.scene_anchor_count),
            "elapsed_ms": int(self.elapsed_ms),
            "last_error": self.last_error,
            "explicitly_armed": bool(self.active),
            "target_window_filtered": True,
            "raw_input_is_capability_truth": False,
            "segmentation_authority": False,
            "capability_induction_authority": False,
            "learned_capability_registry_authority": False,
            "blueprint_materialization_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "capture_authority": False,
            "input_dispatch_authority": False,
        }


class WindowsBoundHumanInputObserver:
    """Explicit Windows LL-hook observer filtered to one foreground target HWND.

    The LL hooks are process-global only while the session is explicitly armed,
    but observations are accepted only when ``GetForegroundWindow()`` equals the
    target HWND. Injected keyboard/mouse events are discarded. Keyboard controls
    are stored as virtual-key identities; no character/text translation,
    clipboard access, or text reconstruction is performed.
    """

    def __init__(self, *, mouse_move_min_interval_ms: int = DEFAULT_MOUSE_MOVE_MIN_INTERVAL_MS) -> None:
        self._mouse_move_min_interval_ms = max(1, int(mouse_move_min_interval_ms))
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._callback: Callable[[Mapping[str, Any]], None] | None = None
        self._target_hwnd = 0
        self._thread_id = 0
        self._keyboard_hook = None
        self._mouse_hook = None
        self._keyboard_proc = None
        self._mouse_proc = None
        self._last_mouse_emit_ns = 0
        self._last_error = ""
        self._observed_count = 0

    @staticmethod
    def _keyboard_control(vk_code: int) -> str:
        special = {
            0x08: "VK_BACK", 0x09: "VK_TAB", 0x0D: "VK_RETURN", 0x10: "VK_SHIFT",
            0x11: "VK_CONTROL", 0x12: "VK_MENU", 0x1B: "VK_ESCAPE", 0x20: "VK_SPACE",
            0x21: "VK_PRIOR", 0x22: "VK_NEXT", 0x23: "VK_END", 0x24: "VK_HOME",
            0x25: "VK_LEFT", 0x26: "VK_UP", 0x27: "VK_RIGHT", 0x28: "VK_DOWN",
            0x2D: "VK_INSERT", 0x2E: "VK_DELETE",
        }
        if 0x30 <= vk_code <= 0x39:
            return f"VK_{chr(vk_code)}"
        if 0x41 <= vk_code <= 0x5A:
            return f"VK_{chr(vk_code)}"
        if 0x70 <= vk_code <= 0x87:
            return f"VK_F{vk_code - 0x6F}"
        return special.get(vk_code, f"VK_0x{vk_code:02X}")

    def start(self, *, target_hwnd: int, callback: Callable[[Mapping[str, Any]], None]) -> None:
        if os.name != "nt":
            raise HumanDemonstrationRecordingError("HD2_WINDOWS_INPUT_OBSERVER_UNAVAILABLE")
        if int(target_hwnd or 0) <= 0 or not callable(callback):
            raise HumanDemonstrationRecordingError("HD2_TARGET_WINDOW_AND_CALLBACK_REQUIRED")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise HumanDemonstrationRecordingError("HD2_INPUT_OBSERVER_ALREADY_ACTIVE")
            self._target_hwnd = int(target_hwnd)
            self._callback = callback
            self._ready.clear()
            self._stopped.clear()
            self._last_error = ""
            self._observed_count = 0
            self._last_mouse_emit_ns = 0
            self._thread = threading.Thread(target=self._run, name="hd2-bound-human-input-observer", daemon=True)
            self._thread.start()
        if not self._ready.wait(2.0):
            self.stop(timeout_s=0.1)
            raise HumanDemonstrationRecordingError("HD2_INPUT_OBSERVER_START_TIMEOUT")
        if self._last_error:
            error = self._last_error
            self.stop(timeout_s=0.1)
            raise HumanDemonstrationRecordingError(error)

    def _emit(self, payload: Mapping[str, Any]) -> None:
        callback = self._callback
        if callback is None:
            return
        try:
            callback(dict(payload))
            with self._lock:
                self._observed_count += 1
        except Exception as exc:
            with self._lock:
                self._last_error = f"HD2_INPUT_CALLBACK_ERROR:{type(exc).__name__}:{exc}"

    def _run(self) -> None:  # pragma: no cover - Windows-only; exercised by real-input gate.
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        WH_KEYBOARD_LL = 13
        WH_MOUSE_LL = 14
        HC_ACTION = 0
        WM_KEYDOWN = 0x0100
        WM_KEYUP = 0x0101
        WM_SYSKEYDOWN = 0x0104
        WM_SYSKEYUP = 0x0105
        WM_MOUSEMOVE = 0x0200
        WM_LBUTTONDOWN = 0x0201
        WM_LBUTTONUP = 0x0202
        WM_RBUTTONDOWN = 0x0204
        WM_RBUTTONUP = 0x0205
        WM_MBUTTONDOWN = 0x0207
        WM_MBUTTONUP = 0x0208
        WM_MOUSEWHEEL = 0x020A
        WM_XBUTTONDOWN = 0x020B
        WM_XBUTTONUP = 0x020C
        WM_QUIT = 0x0012
        LLKHF_INJECTED = 0x10
        LLKHF_LOWER_IL_INJECTED = 0x02
        LLMHF_INJECTED = 0x01

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("vkCode", wintypes.DWORD),
                ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p),
            ]

        class MSLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("pt", wintypes.POINT),
                ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p),
            ]

        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        user32.ScreenToClient.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostThreadMessageW.restype = wintypes.BOOL
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        target = wintypes.HWND(self._target_hwnd)
        if not user32.IsWindow(target):
            self._last_error = "HD2_TARGET_WINDOW_INVALID"
            self._ready.set()
            self._stopped.set()
            return

        def is_bound_foreground() -> bool:
            return int(user32.GetForegroundWindow() or 0) == int(self._target_hwnd)

        def keyboard_proc(n_code: int, w_param: int, l_param: int) -> int:
            if n_code == HC_ACTION and is_bound_foreground():
                data = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not (int(data.flags) & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED)):
                    message = int(w_param)
                    action = "key_down" if message in {WM_KEYDOWN, WM_SYSKEYDOWN} else "key_up" if message in {WM_KEYUP, WM_SYSKEYUP} else ""
                    if action:
                        self._emit({
                            "monotonic_ns": time.monotonic_ns(),
                            "device": "keyboard",
                            "action": action,
                            "control": self._keyboard_control(int(data.vkCode)),
                        })
            return int(user32.CallNextHookEx(self._keyboard_hook, n_code, w_param, l_param))

        def mouse_proc(n_code: int, w_param: int, l_param: int) -> int:
            if n_code == HC_ACTION and is_bound_foreground():
                data = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (int(data.flags) & LLMHF_INJECTED):
                    message = int(w_param)
                    now_ns = time.monotonic_ns()
                    if message == WM_MOUSEMOVE:
                        if now_ns - self._last_mouse_emit_ns < self._mouse_move_min_interval_ms * 1_000_000:
                            return int(user32.CallNextHookEx(self._mouse_hook, n_code, w_param, l_param))
                        self._last_mouse_emit_ns = now_ns
                    actions = {
                        WM_MOUSEMOVE: ("mouse_move", ""),
                        WM_LBUTTONDOWN: ("mouse_down", "left"), WM_LBUTTONUP: ("mouse_up", "left"),
                        WM_RBUTTONDOWN: ("mouse_down", "right"), WM_RBUTTONUP: ("mouse_up", "right"),
                        WM_MBUTTONDOWN: ("mouse_down", "middle"), WM_MBUTTONUP: ("mouse_up", "middle"),
                        WM_XBUTTONDOWN: ("mouse_down", "xbutton"), WM_XBUTTONUP: ("mouse_up", "xbutton"),
                        WM_MOUSEWHEEL: ("mouse_wheel", "wheel"),
                    }
                    if message in actions:
                        action, control = actions[message]
                        point = wintypes.POINT(int(data.pt.x), int(data.pt.y))
                        coordinate_space = "screen"
                        if user32.ScreenToClient(target, ctypes.byref(point)):
                            coordinate_space = "bound_client"
                        payload: dict[str, Any] = {
                            "monotonic_ns": now_ns,
                            "device": "mouse",
                            "action": action,
                            "control": control,
                            "x": int(point.x),
                            "y": int(point.y),
                            "coordinate_space": coordinate_space,
                        }
                        if message == WM_MOUSEWHEEL:
                            high = (int(data.mouseData) >> 16) & 0xFFFF
                            payload["delta"] = int(high - 0x10000 if high & 0x8000 else high)
                        self._emit(payload)
            return int(user32.CallNextHookEx(self._mouse_hook, n_code, w_param, l_param))

        self._keyboard_proc = HOOKPROC(keyboard_proc)
        self._mouse_proc = HOOKPROC(mouse_proc)
        self._thread_id = int(kernel32.GetCurrentThreadId())
        module_handle = kernel32.GetModuleHandleW(None)
        self._keyboard_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._keyboard_proc, module_handle, 0)
        self._mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc, module_handle, 0)
        if not self._keyboard_hook or not self._mouse_hook:
            code = ctypes.get_last_error()
            self._last_error = f"HD2_SET_WINDOWS_HOOK_FAILED:{code}"
            if self._keyboard_hook:
                user32.UnhookWindowsHookEx(self._keyboard_hook)
            if self._mouse_hook:
                user32.UnhookWindowsHookEx(self._mouse_hook)
            self._keyboard_hook = None
            self._mouse_hook = None
            self._ready.set()
            self._stopped.set()
            return
        self._ready.set()

        try:
            msg = wintypes.MSG()
            while True:
                result = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if result <= 0 or int(msg.message) == WM_QUIT:
                    break
        finally:
            if self._keyboard_hook:
                user32.UnhookWindowsHookEx(self._keyboard_hook)
            if self._mouse_hook:
                user32.UnhookWindowsHookEx(self._mouse_hook)
            self._keyboard_hook = None
            self._mouse_hook = None
            self._stopped.set()

    def stop(self, *, timeout_s: float = 2.0) -> None:
        thread = self._thread
        if thread is None:
            return
        if thread.is_alive() and os.name == "nt" and self._thread_id:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostThreadMessageW.restype = wintypes.BOOL
            user32.PostThreadMessageW(int(self._thread_id), 0x0012, 0, 0)
        thread.join(max(0.0, float(timeout_s)))
        if thread.is_alive():
            raise HumanDemonstrationRecordingError("HD2_INPUT_OBSERVER_STOP_TIMEOUT")
        self._thread = None
        self._thread_id = 0
        self._callback = None

    def status(self) -> Mapping[str, Any]:
        thread = self._thread
        return {
            "schema": "human_demonstration_windows_input_observer_status_v0_1",
            "available": os.name == "nt",
            "active": bool(thread is not None and thread.is_alive()),
            "target_hwnd": int(self._target_hwnd),
            "observed_count": int(self._observed_count),
            "last_error": self._last_error,
            "foreground_target_filter": True,
            "injected_input_ignored": True,
            "character_translation": False,
            "clipboard_access": False,
            "input_dispatch_authority": False,
        }


class HumanDemonstrationRecordingSessionService:
    def __init__(
        self,
        *,
        evidence_store: HumanDemonstrationEpisodeEvidenceStore,
        fresh_scene_provider: Callable[[], Any],
        paired_visual_scene_provider: Callable[[], Any] | None = None,
        visual_evidence_store: HumanDemonstrationVisualAnchorEvidenceStore | None = None,
        input_observer_factory: Callable[[], HumanInputObservationBackend] = WindowsBoundHumanInputObserver,
        now_ms: Callable[[], int] | None = None,
        monotonic_ns: Callable[[], int] | None = None,
        learning_session_service: Any | None = None,
    ) -> None:
        self._store = evidence_store
        self._fresh_scene_provider = fresh_scene_provider
        self._paired_visual_scene_provider = paired_visual_scene_provider
        self._visual_evidence_store = visual_evidence_store
        self._input_observer_factory = input_observer_factory
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._monotonic_ns = monotonic_ns or time.monotonic_ns
        self._learning_session_service = learning_session_service
        self._lock = threading.RLock()
        self._active = False
        self._episode_id = ""
        self._session_id = ""
        self._environment_ref = ""
        self._window_binding_ref = ""
        self._target_hwnd = 0
        self._correlation_refs: list[str] = []
        self._artifact_hashes: list[str] = []
        self._started_at_ms = 0
        self._started_ns = 0
        self._repository_revision = 0
        self._input_events: list[dict[str, Any]] = []
        self._scene_anchors: list[dict[str, Any]] = []
        self._record_visual_evidence = False
        self._visual_anchor_samples: list[dict[str, Any]] = []
        self._scene_sample_interval_ms = DEFAULT_SCENE_SAMPLE_INTERVAL_MS
        self._observer: HumanInputObservationBackend | None = None
        self._sampler_stop: threading.Event | None = None
        self._sampler_thread: threading.Thread | None = None
        self._last_error = ""
        self._learning_gate_required = False
        self._learning_session_provenance: dict[str, Any] = {}
        self._learning_gate_suppressed_input_events = 0
        self._learning_gate_suppressed_scene_samples = 0
        self._suppress_manual_completion_control_suffix = False

    def _learning_gate_status(self, *, refresh: bool = True) -> dict[str, Any]:
        service = self._learning_session_service
        if service is None:
            return {}
        try:
            status = service.status(refresh=refresh)
        except TypeError:
            status = service.status()
        except Exception as exc:
            if self._learning_gate_required:
                return {
                    "armed": False,
                    "eligibility": {
                        "evidence_acceptance_allowed": False,
                        "reason": f"LEARNING_GATE_STATUS_FAILED:{type(exc).__name__}:{exc}",
                    },
                }
            return {}
        return dict(status) if isinstance(status, Mapping) else {}

    def _learning_gate_allows_evidence(self) -> tuple[bool, dict[str, Any]]:
        if self._learning_session_service is None:
            return True, {}
        status = self._learning_gate_status(refresh=True)
        armed = bool(status.get("armed", False))
        if not self._learning_gate_required and not armed:
            return True, status
        if self._learning_gate_required and not armed:
            return False, status
        eligibility = status.get("eligibility")
        if not isinstance(eligibility, Mapping):
            return False, status
        return bool(eligibility.get("evidence_acceptance_allowed", False)), status

    @staticmethod
    def _observation_dict(observation: Any) -> dict[str, Any]:
        if hasattr(observation, "to_dict") and callable(observation.to_dict):
            data = observation.to_dict()
        elif isinstance(observation, Mapping):
            data = dict(observation)
        else:
            raise HumanDemonstrationRecordingError("HD2_FRESH_SCENE_RESULT_INVALID")
        if data.get("ok") is not True:
            raise HumanDemonstrationRecordingError(f"HD2_FRESH_SCENE_UNAVAILABLE:{data.get('reason', '')}")
        scene = data.get("scene_state")
        if not isinstance(scene, Mapping) or not scene or dict(scene).get("fresh") is not True:
            raise HumanDemonstrationRecordingError("HD2_FRESH_SCENE_REQUIRED")
        return data

    def _elapsed_ms_locked(self, now_ns: int | None = None) -> int:
        if not self._started_ns:
            return 0
        current = int(self._monotonic_ns() if now_ns is None else now_ns)
        return max(0, int((current - self._started_ns) // 1_000_000))

    def _scene_anchor_from_observation(self, observation: Any, *, phase: str, offset_ms: int) -> dict[str, Any]:
        data = self._observation_dict(observation)
        scene = dict(data["scene_state"])
        scene_id = str(
            scene.get("observation_id")
            or scene.get("scene_state_id")
            or data.get("observation_session_id")
            or f"hd2.scene.{int(data.get('observed_at_ms', 0) or self._now_ms())}"
        )
        return make_scene_anchor(
            sequence=0,
            offset_ms=max(0, int(offset_ms)),
            phase=phase,
            scene_state_id=scene_id,
            scene_state=scene,
        )

    def _provider_for_mode(self, *, record_visual_evidence: bool) -> Callable[[], Any]:
        if record_visual_evidence:
            if self._paired_visual_scene_provider is None or self._visual_evidence_store is None:
                raise HumanDemonstrationRecordingError("HD5_VISUAL_EVIDENCE_PROVIDER_UNAVAILABLE")
            return self._paired_visual_scene_provider
        return self._fresh_scene_provider

    def _build_scene_anchor_and_optional_visual(
        self,
        observation: Any,
        *,
        phase: str,
        offset_ms: int,
        sequence: int,
        record_visual_evidence: bool,
        session_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        anchor = self._scene_anchor_from_observation(observation, phase=phase, offset_ms=offset_ms)
        anchor["sequence"] = int(sequence)
        if not record_visual_evidence:
            return anchor, None
        if self._visual_evidence_store is None:
            raise HumanDemonstrationRecordingError("HD5_VISUAL_EVIDENCE_STORE_UNAVAILABLE")
        data = self._observation_dict(observation)
        try:
            visual = self._visual_evidence_store.stage_observation(
                session_id=session_id,
                anchor_sequence=int(sequence),
                offset_ms=int(offset_ms),
                phase=phase,
                scene_anchor=anchor,
                paired_observation=data,
            )
        except HumanDemonstrationVisualAnchorError as exc:
            raise HumanDemonstrationRecordingError(f"HD5_VISUAL_ANCHOR_STAGE_FAILED:{exc}") from exc
        return anchor, visual

    def begin(
        self,
        *,
        episode_id: str,
        session_id: str,
        environment_ref: str,
        window_binding_ref: str,
        target_hwnd: int,
        correlation_refs: list[str] | tuple[str, ...] = (),
        artifact_hashes: list[str] | tuple[str, ...] = (),
        scene_sample_interval_ms: int = DEFAULT_SCENE_SAMPLE_INTERVAL_MS,
        record_visual_evidence: bool = False,
        suppress_manual_completion_control_suffix: bool = False,
    ) -> dict[str, Any]:
        interval = int(scene_sample_interval_ms)
        if interval < MIN_SCENE_SAMPLE_INTERVAL_MS or interval > MAX_SCENE_SAMPLE_INTERVAL_MS:
            raise HumanDemonstrationRecordingError("HD2_SCENE_SAMPLE_INTERVAL_OUT_OF_RANGE")
        if int(target_hwnd or 0) <= 0:
            raise HumanDemonstrationRecordingError("HD2_TARGET_HWND_REQUIRED")
        with self._lock:
            if self._active:
                raise HumanDemonstrationRecordingError("HD2_RECORDING_ALREADY_ACTIVE")

        learning_status = self._learning_gate_status(refresh=True)
        learning_gate_required = bool(learning_status.get("armed", False))
        learning_provenance: dict[str, Any] = {}
        effective_correlation_refs = [str(x) for x in correlation_refs]
        if learning_gate_required:
            eligibility = learning_status.get("eligibility")
            if not isinstance(eligibility, Mapping) or eligibility.get("evidence_acceptance_allowed") is not True:
                reason = str(dict(eligibility or {}).get("reason", "LEARNING_SESSION_NOT_ELIGIBLE")) if isinstance(eligibility, Mapping) else "LEARNING_SESSION_NOT_ELIGIBLE"
                raise HumanDemonstrationRecordingError(f"HD2_LEARNING_SESSION_NOT_ELIGIBLE_AT_BEGIN:{reason}")
            candidate = learning_status.get("provenance")
            if not isinstance(candidate, Mapping) or not candidate.get("correlation_ref"):
                raise HumanDemonstrationRecordingError("HD2_LEARNING_SESSION_PROVENANCE_REQUIRED")
            learning_provenance = deepcopy(dict(candidate))
            effective_correlation_refs.append(str(learning_provenance["correlation_ref"]))
            effective_correlation_refs = list(dict.fromkeys(effective_correlation_refs))

        visual_requested = bool(record_visual_evidence)
        provider = self._provider_for_mode(record_visual_evidence=visual_requested)
        if visual_requested:
            assert self._visual_evidence_store is not None
            self._visual_evidence_store.begin_staging(str(session_id))
        try:
            # Boundary observation is intentionally taken before input observation is armed.
            # Visual mode uses the existing Resident paired SceneState + detached-frame path;
            # it does not create a second capture producer.
            before_observation = provider()
            before_anchor, before_visual = self._build_scene_anchor_and_optional_visual(
                before_observation,
                phase="before",
                offset_ms=0,
                sequence=0,
                record_visual_evidence=visual_requested,
                session_id=str(session_id),
            )
        except Exception:
            if visual_requested and self._visual_evidence_store is not None:
                self._visual_evidence_store.abort_staging(str(session_id))
            raise
        repository_revision = self._store.snapshot().repository_revision
        observer = self._input_observer_factory()
        started_at_ms = int(self._now_ms())
        started_ns = int(self._monotonic_ns())

        with self._lock:
            self._active = True
            self._episode_id = str(episode_id)
            self._session_id = str(session_id)
            self._environment_ref = str(environment_ref)
            self._window_binding_ref = str(window_binding_ref)
            self._target_hwnd = int(target_hwnd)
            self._correlation_refs = effective_correlation_refs
            self._artifact_hashes = [str(x) for x in artifact_hashes]
            self._started_at_ms = started_at_ms
            self._started_ns = started_ns
            self._repository_revision = int(repository_revision)
            self._input_events = []
            self._scene_anchors = [before_anchor]
            self._record_visual_evidence = visual_requested
            self._visual_anchor_samples = [before_visual] if before_visual is not None else []
            self._scene_sample_interval_ms = interval
            self._observer = observer
            self._last_error = ""
            self._learning_gate_required = bool(learning_gate_required)
            self._learning_session_provenance = deepcopy(learning_provenance)
            self._learning_gate_suppressed_input_events = 0
            self._learning_gate_suppressed_scene_samples = 0
            self._suppress_manual_completion_control_suffix = bool(
                suppress_manual_completion_control_suffix
            )
            self._sampler_stop = threading.Event()

        try:
            observer.start(target_hwnd=int(target_hwnd), callback=self._record_input_observation)
            sampler = threading.Thread(target=self._scene_sampler_loop, name="hd2-fresh-scene-sampler", daemon=True)
            with self._lock:
                self._sampler_thread = sampler
            sampler.start()
        except Exception:
            with self._lock:
                self._active = False
                self._observer = None
                stop = self._sampler_stop
                self._sampler_stop = None
            if stop is not None:
                stop.set()
            try:
                observer.stop(timeout_s=0.2)
            except Exception:
                pass
            if visual_requested and self._visual_evidence_store is not None:
                self._visual_evidence_store.abort_staging(str(session_id))
            raise
        return self.status()

    def _record_input_observation(self, payload: Mapping[str, Any]) -> None:
        allowed, _learning_status = self._learning_gate_allows_evidence()
        if not allowed:
            with self._lock:
                self._learning_gate_suppressed_input_events += 1
            return
        event = dict(payload)
        event_ns = int(event.pop("monotonic_ns", self._monotonic_ns()))
        with self._lock:
            if not self._active or len(self._input_events) >= DEFAULT_MAX_INPUT_EVENTS:
                if len(self._input_events) >= DEFAULT_MAX_INPUT_EVENTS:
                    self._last_error = "HD2_INPUT_EVENT_LIMIT_REACHED"
                return
            offset_ms = self._elapsed_ms_locked(event_ns)
            normalized: dict[str, Any] = {
                "sequence": len(self._input_events),
                "offset_ms": offset_ms,
                "device": str(event.get("device", "")),
                "action": str(event.get("action", "")),
                "control": str(event.get("control", "")),
            }
            for key in ("x", "y", "delta"):
                if key in event:
                    normalized[key] = event[key]
            if event.get("coordinate_space"):
                normalized["coordinate_space"] = str(event["coordinate_space"])
            self._input_events.append(normalized)

    def _scene_sampler_loop(self) -> None:
        stop = self._sampler_stop
        if stop is None:
            return
        while not stop.wait(self._scene_sample_interval_ms / 1000.0):
            allowed, _learning_status = self._learning_gate_allows_evidence()
            if not allowed:
                with self._lock:
                    if self._active:
                        self._learning_gate_suppressed_scene_samples += 1
                continue
            with self._lock:
                if not self._active:
                    return
                if len(self._scene_anchors) >= DEFAULT_MAX_SCENE_ANCHORS - 1:
                    self._last_error = "HD2_SCENE_ANCHOR_LIMIT_REACHED"
                    return
            try:
                with self._lock:
                    visual_requested = bool(self._record_visual_evidence)
                    session_id = self._session_id
                    sequence = len(self._scene_anchors)
                provider = self._provider_for_mode(record_visual_evidence=visual_requested)
                observation = provider()
                with self._lock:
                    if not self._active:
                        return
                    offset = self._elapsed_ms_locked()
                anchor, visual = self._build_scene_anchor_and_optional_visual(
                    observation,
                    phase="during",
                    offset_ms=offset,
                    sequence=sequence,
                    record_visual_evidence=visual_requested,
                    session_id=session_id,
                )
                with self._lock:
                    if self._active and len(self._scene_anchors) < DEFAULT_MAX_SCENE_ANCHORS - 1:
                        if sequence != len(self._scene_anchors):
                            raise HumanDemonstrationRecordingError("HD5_SCENE_VISUAL_SEQUENCE_RACE")
                        self._scene_anchors.append(anchor)
                        if visual is not None:
                            self._visual_anchor_samples.append(visual)
            except Exception as exc:
                with self._lock:
                    self._last_error = f"HD2_DURING_SCENE_SAMPLE_FAILED:{type(exc).__name__}:{exc}"

    def _stop_active_observation(self, *, timeout_s: float) -> None:
        with self._lock:
            stop = self._sampler_stop
            sampler = self._sampler_thread
            observer = self._observer
        if stop is not None:
            stop.set()
        if sampler is not None:
            sampler.join(max(0.0, float(timeout_s)))
            if sampler.is_alive():
                raise HumanDemonstrationRecordingError("HD2_SCENE_SAMPLER_STOP_TIMEOUT")
        if observer is not None:
            observer.stop(timeout_s=timeout_s)
        with self._lock:
            self._sampler_thread = None
            self._sampler_stop = None
            self._observer = None

    def end(self, *, timeout_s: float = 2.0) -> dict[str, Any]:
        with self._lock:
            if not self._active:
                raise HumanDemonstrationRecordingError("HD2_RECORDING_NOT_ACTIVE")
            visual_requested = bool(self._record_visual_evidence)
            session_id = self._session_id
        self._stop_active_observation(timeout_s=timeout_s)

        # After input observation is disarmed, obtain one final fresh SceneState.
        # Visual mode obtains the exact paired detached visual artifact from the same
        # existing Resident observation lifetime before committing the immutable HD1 Episode.
        try:
            provider = self._provider_for_mode(record_visual_evidence=visual_requested)
            after_observation = provider()
            with self._lock:
                duration_ms = self._elapsed_ms_locked()
                sequence = len(self._scene_anchors)
            after_anchor, after_visual = self._build_scene_anchor_and_optional_visual(
                after_observation,
                phase="after",
                offset_ms=duration_ms,
                sequence=sequence,
                record_visual_evidence=visual_requested,
                session_id=session_id,
            )
        except Exception as exc:
            if visual_requested and self._visual_evidence_store is not None:
                self._visual_evidence_store.abort_staging(session_id)
            with self._lock:
                self._active = False
                self._last_error = f"HD2_AFTER_SCENE_FAILED:{type(exc).__name__}:{exc}"
            raise

        with self._lock:
            if sequence != len(self._scene_anchors):
                raise HumanDemonstrationRecordingError("HD5_FINAL_SCENE_VISUAL_SEQUENCE_RACE")
            self._scene_anchors.append(after_anchor)
            if after_visual is not None:
                self._visual_anchor_samples.append(after_visual)
            raw_input_events = deepcopy(self._input_events)
            suppress_terminal_control = bool(
                self._suppress_manual_completion_control_suffix
            )
            visual_samples = deepcopy(self._visual_anchor_samples)
            base_artifact_hashes = list(self._artifact_hashes)
            expected_revision = self._repository_revision

        committed_input_events = raw_input_events
        excluded_terminal_control_sequences: tuple[int, ...] = ()
        if suppress_terminal_control:
            (
                committed_input_events,
                excluded_terminal_control_sequences,
            ) = strip_manual_learning_completion_suffix_for_commit(raw_input_events)
        if not committed_input_events:
            with self._lock:
                self._active = False
                self._last_error = "HD2_NO_HUMAN_INPUT_OBSERVED_AFTER_CONTROL_INPUT_EXCLUSION"
            if visual_requested and self._visual_evidence_store is not None:
                self._visual_evidence_store.abort_staging(session_id)
            raise HumanDemonstrationRecordingError(
                "HD2_NO_HUMAN_INPUT_OBSERVED_AFTER_CONTROL_INPUT_EXCLUSION"
            )

        finalized_visual: list[dict[str, Any]] = []
        if visual_requested:
            if self._visual_evidence_store is None:
                raise HumanDemonstrationRecordingError("HD5_VISUAL_EVIDENCE_STORE_UNAVAILABLE")
            try:
                finalized_visual = self._visual_evidence_store.finalize_staged_artifacts(
                    session_id=session_id,
                    staged=visual_samples,
                )
            except HumanDemonstrationVisualAnchorError as exc:
                with self._lock:
                    self._active = False
                    self._last_error = f"HD5_VISUAL_ARTIFACT_FINALIZE_FAILED:{exc}"
                raise HumanDemonstrationRecordingError(self._last_error) from exc

        artifact_hashes = list(dict.fromkeys(
            base_artifact_hashes + [str(item.get("artifact_sha256", "")) for item in finalized_visual]
        ))
        with self._lock:
            episode = build_human_demonstration_episode(
                episode_id=self._episode_id,
                session_id=self._session_id,
                source_kind="resident_supervised_human_demonstration",
                started_at_ms=self._started_at_ms,
                ended_at_ms=self._started_at_ms + duration_ms,
                environment_ref=self._environment_ref,
                window_binding_ref=self._window_binding_ref,
                input_events=deepcopy(committed_input_events),
                scene_anchors=deepcopy(self._scene_anchors),
                correlation_refs=list(self._correlation_refs),
                artifact_hashes=artifact_hashes,
                recorded_at_ms=int(self._now_ms()),
            )
            self._active = False

        append_result = self._store.append(episode, expected_repository_revision=expected_revision)
        visual_append_result: dict[str, Any] = {}
        visual_error = ""
        if visual_requested:
            assert self._visual_evidence_store is not None
            try:
                visual_append_result = self._visual_evidence_store.append_episode_mapping(
                    episode=episode,
                    anchor_evidence=finalized_visual,
                    recorded_at_ms=int(self._now_ms()),
                )
            except Exception as exc:
                visual_error = f"{type(exc).__name__}:{exc}"
                with self._lock:
                    self._last_error = f"HD5_VISUAL_SIDECAR_COMMIT_FAILED:{visual_error}"

        return {
            "schema": HUMAN_DEMONSTRATION_RECORDING_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_RECORDING_CONTRACT,
            "ok": True,
            "committed": True,
            "episode": episode,
            "append_result": append_result,
            "visual_evidence_requested": visual_requested,
            "visual_evidence_committed": bool(visual_append_result.get("committed", False)) if visual_requested else False,
            "visual_evidence": visual_append_result,
            "visual_evidence_error": visual_error,
            "single_existing_resident_capture_path": True if visual_requested else False,
            "second_capture_producer": False,
            "learning_session_gate_bound": bool(self._learning_gate_required),
            "learning_session_provenance": deepcopy(self._learning_session_provenance),
            "learning_gate_suppressed_input_event_count": int(self._learning_gate_suppressed_input_events),
            "learning_gate_suppressed_scene_sample_count": int(self._learning_gate_suppressed_scene_samples),
            "manual_completion_control_suffix_exclusion_enabled": bool(suppress_terminal_control),
            "manual_completion_control_event_count_excluded": len(excluded_terminal_control_sequences),
            "manual_completion_control_original_sequences_excluded": list(excluded_terminal_control_sequences),
            "input_observation_disarmed_before_after_scene": True,
            "raw_input_is_capability_truth": False,
            "visual_pixels_are_semantic_state": False,
            "segmentation_performed": False,
            "capability_induction_performed": False,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "input_dispatched": False,
        }

    def abort(self, *, reason: str = "explicit_abort", timeout_s: float = 2.0) -> dict[str, Any]:
        with self._lock:
            was_active = bool(self._active)
        if was_active:
            self._stop_active_observation(timeout_s=timeout_s)
        with self._lock:
            event_count = len(self._input_events)
            anchor_count = len(self._scene_anchors)
            visual_requested = bool(self._record_visual_evidence)
            session_id = self._session_id
            self._active = False
            self._last_error = str(reason or "explicit_abort")
        if visual_requested and self._visual_evidence_store is not None and session_id:
            self._visual_evidence_store.abort_staging(session_id)
        return {
            "schema": HUMAN_DEMONSTRATION_RECORDING_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_RECORDING_CONTRACT,
            "ok": True,
            "aborted": was_active,
            "committed": False,
            "discarded_input_event_count": int(event_count),
            "discarded_scene_anchor_count": int(anchor_count),
            "discarded_visual_anchor_count": int(anchor_count) if visual_requested else 0,
            "visual_evidence_requested": visual_requested,
            "reason": str(reason or "explicit_abort"),
            "input_dispatched": False,
        }

    def _orchestration_status(self) -> dict[str, Any]:
        """Private live control read; does not scan or validate evidence stores."""
        with self._lock:
            return {"active": bool(self._active), "session_id": self._session_id,
                    "episode_id": self._episode_id, "last_error": self._last_error}

    def status(self) -> dict[str, Any]:
        with self._lock:
            observer = self._observer
            snapshot = HumanDemonstrationRecordingSnapshot(
                active=self._active,
                episode_id=self._episode_id,
                session_id=self._session_id,
                target_hwnd=self._target_hwnd,
                input_event_count=len(self._input_events),
                scene_anchor_count=len(self._scene_anchors),
                elapsed_ms=self._elapsed_ms_locked() if self._active else 0,
                last_error=self._last_error,
            ).to_dict()
        snapshot["observer"] = dict(observer.status()) if observer is not None else {
            "available": os.name == "nt",
            "active": False,
            "input_dispatch_authority": False,
        }
        with background_work.span('human_demonstration_recording_session.episode_diagnostics'):
            snapshot["evidence_repository"] = self._store.diagnostics()
        with self._lock:
            snapshot["visual_evidence_requested"] = bool(self._record_visual_evidence)
            snapshot["visual_anchor_sample_count"] = len(self._visual_anchor_samples)
        with background_work.span('human_demonstration_recording_session.visual_repository_diagnostics'):
            snapshot["visual_evidence_repository"] = (
                self._visual_evidence_store.diagnostics() if self._visual_evidence_store is not None else {}
            )
        snapshot["second_capture_producer"] = False
        snapshot["visual_pixels_are_semantic_state"] = False
        with self._lock:
            snapshot["learning_session_gate_bound"] = bool(self._learning_gate_required)
            snapshot["learning_session_provenance"] = deepcopy(self._learning_session_provenance)
            snapshot["learning_gate_suppressed_input_event_count"] = int(self._learning_gate_suppressed_input_events)
            snapshot["learning_gate_suppressed_scene_sample_count"] = int(self._learning_gate_suppressed_scene_samples)
            snapshot["manual_completion_control_suffix_exclusion_enabled"] = bool(
                self._suppress_manual_completion_control_suffix
            )
        if self._learning_session_service is not None:
            snapshot["learning_session_status"] = self._learning_gate_status(refresh=True)
        else:
            snapshot["learning_session_status"] = {}
        return snapshot

    def close(self, *, timeout_s: float = 1.0) -> None:
        with self._lock:
            active = bool(self._active)
        if active:
            try:
                self.abort(reason="resident_shutdown", timeout_s=timeout_s)
            except Exception as exc:
                with self._lock:
                    self._last_error = f"HD2_CLOSE_FAILED:{type(exc).__name__}:{exc}"


__all__ = [
    "DEFAULT_SCENE_SAMPLE_INTERVAL_MS",
    "HUMAN_DEMONSTRATION_RECORDING_CONTRACT",
    "HUMAN_DEMONSTRATION_RECORDING_SCHEMA",
    "HumanDemonstrationRecordingError",
    "HumanDemonstrationRecordingSessionService",
    "HumanDemonstrationRecordingSnapshot",
    "HumanInputObservationBackend",
    "WindowsBoundHumanInputObserver",
]
