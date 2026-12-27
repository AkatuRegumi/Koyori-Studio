from __future__ import annotations

"""HD2 first real Windows human-demonstration recording smoke.

This is an external validation harness around the existing Resident product
surfaces.  It does not instantiate the HD2 recording service directly, does not
inject input, does not segment/induce/promote capabilities, and does not create
a second Runner or Capture authority.

The harness launches one harmless external Win32 target window, explicitly arms
HD2 through the existing authenticated Resident local-control plane, asks the
human to perform a small real keyboard/mouse sequence, explicitly ends the
recording, and validates the committed HD1 Episode evidence.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.human_demonstration_episode_evidence import (  # noqa: E402
    HUMAN_DEMONSTRATION_ROOT_ENV,
)
from automation_studio.resident_environment_context import (  # noqa: E402
    OBSERVATION_MODE_DISABLED,
    OBSERVATION_MODE_LOW_FREQUENCY,
)
from automation_studio.resident_local_control import (  # noqa: E402
    CONTROL_CONFIGURE_OBSERVATION,
    CONTROL_ENVIRONMENT_SNAPSHOT,
    CONTROL_HEALTH,
    CONTROL_HUMAN_DEMONSTRATION_ABORT,
    CONTROL_HUMAN_DEMONSTRATION_BEGIN,
    CONTROL_HUMAN_DEMONSTRATION_END,
    CONTROL_HUMAN_DEMONSTRATION_STATUS,
    CONTROL_SHUTDOWN,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import (
    RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,  # noqa: E402
    default_resident_state_dir,
    wait_for_resident_running,
    wait_for_resident_stopped,
)


HD2_REAL_SMOKE_SCHEMA = "hd2_real_human_demonstration_smoke_v0_1"
HD2_REAL_SMOKE_CONTRACT = (
    "external_harmless_target_plus_existing_resident_explicit_hd2_begin_end_and_hd1_episode_inspection_"
    "human_input_only_no_injection_no_segmentation_no_induction_no_registry_or_runtime_authority_v0_1"
)
HOST_TITLE = "Koyori HD2 Human Demonstration Smoke Host"
DEFAULT_SCENE_BLUEPRINT = "examples/koyori_resident_virtual_desktop_context.blueprint_v2.json"
SMOKE_REQUIRED_KEY_CONTROLS = ("VK_A", "VK_D", "VK_SPACE", "VK_ESCAPE")
VK_RETURN = 0x0D


def _stable_mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _control_result(response: Mapping[str, Any], *, operation: str) -> dict[str, Any]:
    data = _stable_mapping(response, code=f"HD2_SMOKE_{operation}_RESPONSE_REQUIRED")
    if data.get("ok") is not True:
        raise RuntimeError(f"HD2_SMOKE_{operation}_FAILED:{data.get('reason', '')}:{data.get('result', {})}")
    return _stable_mapping(data.get("result"), code=f"HD2_SMOKE_{operation}_RESULT_REQUIRED")


def _wait_for_virtual_key_release(vk_code: int, *, timeout_s: float = 2.0, settle_s: float = 0.08) -> None:
    """Keep the current non-target foreground until a physical key is fully released.

    ``input()`` returns on the console ENTER key-down/line-commit boundary, while
    the human may still be physically holding ENTER.  If this harness immediately
    restores the target window, the later ENTER key-up legitimately occurs while
    the target is foreground and HD2 correctly records it.  That is a harness
    focus-steal race, not a target-filter failure.

    Wait for the physical key-up while the console remains foreground, then allow
    one short settle interval so the LL-hook thread can drain the corresponding
    event before the target window is restored for the final SceneState boundary.
    """

    if os.name != "nt":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short

    deadline = time.monotonic() + max(0.1, float(timeout_s))
    while time.monotonic() < deadline:
        down = bool(int(user32.GetAsyncKeyState(int(vk_code))) & 0x8000)
        if not down:
            time.sleep(max(0.0, float(settle_s)))
            if not (int(user32.GetAsyncKeyState(int(vk_code))) & 0x8000):
                return
        time.sleep(0.01)
    raise RuntimeError("HD2_SMOKE_CONSOLE_ENTER_RELEASE_TIMEOUT")


def validate_recorded_episode_for_smoke(episode: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the real-smoke evidence boundary without claiming capability truth."""

    data = _stable_mapping(episode, code="HD2_SMOKE_EPISODE_REQUIRED")
    events = data.get("input_events")
    anchors = data.get("scene_anchors")
    if not isinstance(events, list) or not events:
        raise RuntimeError("HD2_SMOKE_HUMAN_INPUT_REQUIRED")
    if not isinstance(anchors, list) or len(anchors) < 3:
        raise RuntimeError("HD2_SMOKE_BEFORE_DURING_AFTER_SCENES_REQUIRED")

    phases = [str(item.get("phase", "")) for item in anchors if isinstance(item, Mapping)]
    if not phases or phases[0] != "before" or phases[-1] != "after" or "during" not in phases:
        raise RuntimeError(f"HD2_SMOKE_SCENE_PHASES_INVALID:{phases}")
    if any(not isinstance(item, Mapping) or item.get("fresh") is not True for item in anchors):
        raise RuntimeError("HD2_SMOKE_NON_FRESH_SCENE_ANCHOR")

    keyboard_pairs = {
        (str(item.get("action", "")), str(item.get("control", "")))
        for item in events
        if isinstance(item, Mapping) and item.get("device") == "keyboard"
    }
    missing_keys = [
        control
        for control in SMOKE_REQUIRED_KEY_CONTROLS
        if ("key_down", control) not in keyboard_pairs or ("key_up", control) not in keyboard_pairs
    ]
    if missing_keys:
        raise RuntimeError(f"HD2_SMOKE_REQUIRED_KEY_SEQUENCE_MISSING:{missing_keys}")

    # The human returns to this console and presses Enter to end the smoke.  That
    # console input must not leak into the target-window-filtered demonstration.
    if any(
        isinstance(item, Mapping)
        and item.get("device") == "keyboard"
        and item.get("control") == "VK_RETURN"
        for item in events
    ):
        raise RuntimeError("HD2_SMOKE_NON_TARGET_CONSOLE_ENTER_LEAKED")

    mouse_pairs = {
        (str(item.get("action", "")), str(item.get("control", "")))
        for item in events
        if isinstance(item, Mapping) and item.get("device") == "mouse"
    }
    if ("mouse_down", "left") not in mouse_pairs or ("mouse_up", "left") not in mouse_pairs:
        raise RuntimeError("HD2_SMOKE_LEFT_CLICK_REQUIRED")

    mouse_events = [item for item in events if isinstance(item, Mapping) and item.get("device") == "mouse"]
    if not any(item.get("coordinate_space") == "bound_client" for item in mouse_events):
        raise RuntimeError("HD2_SMOKE_BOUND_CLIENT_MOUSE_COORDINATE_REQUIRED")

    sequences = [int(item.get("sequence", -1)) for item in events if isinstance(item, Mapping)]
    if sequences != list(range(len(events))):
        raise RuntimeError("HD2_SMOKE_INPUT_SEQUENCE_NOT_CONTIGUOUS")

    return {
        "schema": HD2_REAL_SMOKE_SCHEMA,
        "contract": HD2_REAL_SMOKE_CONTRACT,
        "ok": True,
        "episode_id": str(data.get("episode_id", "")),
        "content_hash": str(data.get("content_hash", "")),
        "input_event_count": len(events),
        "keyboard_event_count": sum(1 for x in events if isinstance(x, Mapping) and x.get("device") == "keyboard"),
        "mouse_event_count": sum(1 for x in events if isinstance(x, Mapping) and x.get("device") == "mouse"),
        "scene_anchor_count": len(anchors),
        "scene_phases": phases,
        "target_window_filter_console_enter_rejected": True,
        "raw_input_is_capability_truth": False,
        "segmentation_performed": False,
        "capability_induction_performed": False,
        "registry_mutated": False,
        "runtime_execution_performed": False,
        "input_dispatched": False,
    }


def _run_host() -> int:  # pragma: no cover - Windows real-smoke only.
    if os.name != "nt":
        print(json.dumps({"ok": False, "reason": "HD2_SMOKE_WINDOWS_REQUIRED"}), flush=True)
        return 2

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    WM_DESTROY = 0x0002
    WM_PAINT = 0x000F
    WM_KEYDOWN = 0x0100
    WM_KEYUP = 0x0101
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONDOWN = 0x0201
    WM_LBUTTONUP = 0x0202
    WM_RBUTTONDOWN = 0x0204
    WM_RBUTTONUP = 0x0205
    CS_HREDRAW = 0x0002
    CS_VREDRAW = 0x0001
    WS_OVERLAPPEDWINDOW = 0x00CF0000
    WS_VISIBLE = 0x10000000
    SW_SHOW = 5
    CW_USEDEFAULT = ctypes.c_int(0x80000000).value
    COLOR_WINDOW = 5
    DT_LEFT = 0x0000
    DT_TOP = 0x0000
    DT_WORDBREAK = 0x0010

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wintypes.HDC),
            ("fErase", wintypes.BOOL),
            ("rcPaint", wintypes.RECT),
            ("fRestore", wintypes.BOOL),
            ("fIncUpdate", wintypes.BOOL),
            ("rgbReserved", ctypes.c_byte * 32),
        ]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.WORD
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.BeginPaint.restype = wintypes.HDC
    user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.EndPaint.restype = wintypes.BOOL
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
    user32.DrawTextW.restype = ctypes.c_int
    user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.InvalidateRect.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetBkMode.restype = ctypes.c_int
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
    gdi32.SetTextColor.restype = wintypes.DWORD

    state = {"events": 0, "last": "waiting for real human input"}

    def key_name(vk: int) -> str:
        if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
            return chr(vk)
        return {0x20: "SPACE", 0x1B: "ESCAPE"}.get(vk, f"VK_0x{vk:02X}")

    @WNDPROC
    def wndproc(hwnd, message, wparam, lparam):
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        if message in (WM_KEYDOWN, WM_KEYUP):
            state["events"] += 1
            state["last"] = f"{'key_down' if message == WM_KEYDOWN else 'key_up'} {key_name(int(wparam))}"
            user32.InvalidateRect(hwnd, None, True)
            return 0
        if message in (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP):
            state["events"] += 1
            names = {
                WM_LBUTTONDOWN: "mouse_down left", WM_LBUTTONUP: "mouse_up left",
                WM_RBUTTONDOWN: "mouse_down right", WM_RBUTTONUP: "mouse_up right",
            }
            state["last"] = names[message]
            user32.InvalidateRect(hwnd, None, True)
            return 0
        if message == WM_MOUSEMOVE:
            state["last"] = "mouse_move"
            user32.InvalidateRect(hwnd, None, False)
            return 0
        if message == WM_PAINT:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            rect = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rect))
            gdi32.SetBkMode(hdc, 1)
            gdi32.SetTextColor(hdc, 0x00202020)
            text = (
                "Koyori HD2 REAL Human Demonstration Smoke\r\n\r\n"
                "Use REAL human input in this window:\r\n"
                "  1) press A\r\n  2) press D\r\n  3) press SPACE\r\n  4) press ESCAPE\r\n"
                "  5) left-click inside this window (right-click optional)\r\n"
                "  6) move the mouse around for a moment\r\n\r\n"
                "Then return to the console and press ENTER there.\r\n"
                "Console ENTER must NOT appear in the recorded target-window evidence.\r\n\r\n"
                f"Observed by host UI: {state['events']} discrete events\r\n"
                f"Last host event: {state['last']}"
            )
            inner = wintypes.RECT(rect.left + 24, rect.top + 24, rect.right - 24, rect.bottom - 24)
            user32.DrawTextW(hdc, text, -1, ctypes.byref(inner), DT_LEFT | DT_TOP | DT_WORDBREAK)
            user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    hinstance = kernel32.GetModuleHandleW(None)
    class_name = f"AutomationStudioHD2SmokeHost_{os.getpid()}"
    wc = WNDCLASSW()
    wc.style = CS_HREDRAW | CS_VREDRAW
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinstance
    wc.hbrBackground = wintypes.HBRUSH(COLOR_WINDOW + 1)
    wc.lpszClassName = class_name
    if not user32.RegisterClassW(ctypes.byref(wc)):
        print(json.dumps({"ok": False, "reason": f"RegisterClassW:{ctypes.get_last_error()}"}), flush=True)
        return 3

    hwnd = user32.CreateWindowExW(
        0, class_name, HOST_TITLE, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
        CW_USEDEFAULT, CW_USEDEFAULT, 760, 500, None, None, hinstance, None,
    )
    if not hwnd:
        print(json.dumps({"ok": False, "reason": f"CreateWindowExW:{ctypes.get_last_error()}"}), flush=True)
        return 4
    user32.ShowWindow(hwnd, SW_SHOW)
    user32.UpdateWindow(hwnd)
    user32.SetForegroundWindow(hwnd)
    print(json.dumps({"ok": True, "hwnd": int(hwnd), "pid": os.getpid(), "title": HOST_TITLE}), flush=True)

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    return 0


def _bring_to_front(hwnd: int) -> None:
    if os.name != "nt":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.ShowWindow(wintypes.HWND(hwnd), 5)
    user32.BringWindowToTop(wintypes.HWND(hwnd))
    user32.SetForegroundWindow(wintypes.HWND(hwnd))


def _close_window(hwnd: int) -> None:
    if os.name != "nt" or hwnd <= 0:
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW(wintypes.HWND(hwnd), 0x0010, 0, 0)  # WM_CLOSE


def _existing_default_resident(project_root: Path) -> tuple[ResidentLocalControlClient | None, dict[str, Any] | None]:
    state_dir = default_resident_state_dir(cwd=project_root)
    client = ResidentLocalControlClient(state_dir, timeout_s=2.0)
    try:
        health = _control_result(client.request(CONTROL_HEALTH), operation="HEALTH")
        return client, health
    except Exception:
        return None, None


def _start_temporary_resident(project_root: Path, run_dir: Path) -> tuple[ResidentLocalControlClient, subprocess.Popen, Any]:
    state_dir = run_dir / "resident_state"
    evidence_root = run_dir / "evidence"
    log_path = run_dir / "resident.log"
    env = os.environ.copy()
    env[HUMAN_DEMONSTRATION_ROOT_ENV] = str(evidence_root)
    log_handle = log_path.open("w", encoding="utf-8")
    cmd = [
        sys.executable, "-m", "automation_studio.resident_product_process",
        "--state-dir", str(state_dir),
        "--observation-mode", OBSERVATION_MODE_LOW_FREQUENCY,
        "--observation-blueprint", str((project_root / DEFAULT_SCENE_BLUEPRINT).resolve()),
        "--observation-interval-ms", "250",
        "--poll-ms", "50",
        "--shutdown-timeout-s", "5",
    ]
    process = subprocess.Popen(cmd, cwd=project_root, env=env, stdout=log_handle, stderr=subprocess.STDOUT, text=True)
    wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S)
    return ResidentLocalControlClient(state_dir, timeout_s=5.0), process, log_handle


def _restore_observation(client: ResidentLocalControlClient, snapshot: Mapping[str, Any]) -> None:
    mode = str(snapshot.get("configured_mode", OBSERVATION_MODE_DISABLED) or OBSERVATION_MODE_DISABLED)
    payload: dict[str, Any] = {"mode": mode}
    source = str(snapshot.get("source_blueprint_path", "") or "")
    if source:
        payload["source_blueprint_path"] = source
    interval = snapshot.get("low_frequency_interval_ms")
    if isinstance(interval, int) and interval > 0:
        payload["low_frequency_interval_ms"] = interval
    _control_result(client.request(CONTROL_CONFIGURE_OBSERVATION, payload), operation="RESTORE_OBSERVATION")


def _run_smoke(project_root: Path) -> int:  # pragma: no cover - interactive Windows smoke.
    if os.name != "nt":
        print("[FAIL] HD2 real human demonstration smoke requires Windows.")
        return 2

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd2_real_human_demonstration_smoke"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    client: ResidentLocalControlClient | None = None
    owned_resident: subprocess.Popen | None = None
    owned_resident_log = None
    restore_snapshot: dict[str, Any] | None = None
    host_process: subprocess.Popen | None = None
    host_stderr_handle = None
    hwnd = 0
    recording_active = False

    try:
        existing, _health = _existing_default_resident(project_root)
        if existing is not None:
            client = existing
            snapshot = _control_result(client.request(CONTROL_ENVIRONMENT_SNAPSHOT), operation="ENVIRONMENT_SNAPSHOT")
            if bool(snapshot.get("active_task", False)):
                raise RuntimeError("HD2_SMOKE_EXISTING_RESIDENT_HAS_ACTIVE_TASK")
            demo_status = _control_result(client.request(CONTROL_HUMAN_DEMONSTRATION_STATUS), operation="DEMO_STATUS")
            if bool(demo_status.get("active", False)):
                raise RuntimeError("HD2_SMOKE_EXISTING_DEMONSTRATION_ALREADY_ACTIVE")
            restore_snapshot = snapshot
            _control_result(
                client.request(
                    CONTROL_CONFIGURE_OBSERVATION,
                    {
                        "mode": OBSERVATION_MODE_LOW_FREQUENCY,
                        "source_blueprint_path": str((project_root / DEFAULT_SCENE_BLUEPRINT).resolve()),
                        "low_frequency_interval_ms": 250,
                    },
                ),
                operation="CONFIGURE_OBSERVATION",
            )
            resident_mode = "reused_existing_idle_resident"
        else:
            client, owned_resident, owned_resident_log = _start_temporary_resident(project_root, run_dir)
            resident_mode = "temporary_isolated_resident"

        host_stderr_handle = (run_dir / "host.stderr.log").open("w", encoding="utf-8")
        host_process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--host"],
            cwd=project_root,
            stdout=subprocess.PIPE,
            stderr=host_stderr_handle,
            text=True,
            bufsize=1,
        )
        if host_process.stdout is None:
            raise RuntimeError("HD2_SMOKE_HOST_STDOUT_UNAVAILABLE")
        line = host_process.stdout.readline().strip()
        host_info = json.loads(line) if line else {}
        if not isinstance(host_info, Mapping) or host_info.get("ok") is not True:
            raise RuntimeError(f"HD2_SMOKE_HOST_START_FAILED:{host_info}")
        hwnd = int(host_info.get("hwnd", 0) or 0)
        if hwnd <= 0:
            raise RuntimeError("HD2_SMOKE_HOST_HWND_INVALID")

        episode_id = f"hd2.real.{timestamp}.{os.getpid()}"
        session_id = f"hd2.real.session.{timestamp}.{os.getpid()}"
        _bring_to_front(hwnd)
        begin_result = _control_result(
            client.request(
                CONTROL_HUMAN_DEMONSTRATION_BEGIN,
                {
                    "episode_id": episode_id,
                    "session_id": session_id,
                    "target_hwnd": hwnd,
                    "environment_ref": "hd2.real.smoke.external_win32_host",
                    "window_binding_ref": f"hwnd:{hwnd}:{HOST_TITLE}",
                    "scene_sample_interval_ms": 250,
                    "correlation_refs": ["hd2.real.smoke", f"host_pid:{int(host_info.get('pid', 0) or 0)}"],
                    "artifact_hashes": [],
                },
            ),
            operation="DEMO_BEGIN",
        )
        recording_active = True
        if begin_result.get("active") is not True:
            raise RuntimeError(f"HD2_SMOKE_BEGIN_NOT_ACTIVE:{begin_result}")

        _bring_to_front(hwnd)
        print("\nAutomation Studio / Koyori HD2 First REAL Human Demonstration Smoke")
        print("=" * 78)
        print(f"[INFO] Target HWND: {hwnd}")
        print("[INFO] HD2 is explicitly armed. No input will be generated by this harness.")
        print("[ACTION] In the smoke target window, use your REAL keyboard/mouse:")
        print("         A -> D -> SPACE -> ESCAPE -> left click -> move mouse")
        print("         You may also right-click once if you want.")
        print("[ACTION] Keep the target active for about 1 second, then return HERE and press ENTER.")
        print("[CHECK] That console ENTER must be rejected by target-window filtering.\n")
        input("Press ENTER here only AFTER completing the target-window demonstration... ")

        # ``input()`` returns before the physical ENTER necessarily reaches key-up.
        # Do NOT steal foreground back to the target until that key is fully released:
        # otherwise the target-filtered LL hook can correctly observe the ENTER key-up
        # as a target-window event and this smoke would falsely call it a leak.
        _wait_for_virtual_key_release(VK_RETURN)

        # Put the target back in front only after the console ENTER down/up lifecycle
        # has completed on the non-target window, then take the final SceneState.
        _bring_to_front(hwnd)
        time.sleep(0.15)
        end_result = _control_result(client.request(CONTROL_HUMAN_DEMONSTRATION_END, {"timeout_s": 3.0}), operation="DEMO_END")
        recording_active = False
        if end_result.get("committed") is not True:
            raise RuntimeError(f"HD2_SMOKE_EPISODE_NOT_COMMITTED:{end_result}")
        episode = _stable_mapping(end_result.get("episode"), code="HD2_SMOKE_COMMITTED_EPISODE_REQUIRED")
        validation = validate_recorded_episode_for_smoke(episode)
        status = _control_result(client.request(CONTROL_HUMAN_DEMONSTRATION_STATUS), operation="FINAL_STATUS")

        report = {
            "schema": HD2_REAL_SMOKE_SCHEMA,
            "contract": HD2_REAL_SMOKE_CONTRACT,
            "ok": True,
            "resident_mode": resident_mode,
            "target_host": dict(host_info),
            "validation": validation,
            "append_result": dict(end_result.get("append_result", {}) or {}),
            "evidence_repository": dict(status.get("evidence_repository", {}) or {}),
            "episode": episode,
            "authority": {
                "human_input_injected_by_harness": False,
                "segmentation_performed": False,
                "capability_induction_performed": False,
                "registry_mutated": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "input_dispatched": False,
            },
        }
        report_path = run_dir / "hd2_real_smoke_report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        latest_path = run_root / "latest_report.json"
        latest_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        print("\n[OK] HD2 first REAL human demonstration recording smoke passed")
        print(f"     episode_id={validation['episode_id']}")
        print(f"     input_events={validation['input_event_count']} keyboard={validation['keyboard_event_count']} mouse={validation['mouse_event_count']}")
        print(f"     scene_anchors={validation['scene_anchor_count']} phases={validation['scene_phases']}")
        print("     console_enter_leak=False")
        print("     raw_input_is_capability_truth=False segmentation=False induction=False")
        print(f"[INFO] Report: {report_path}")
        return 0
    except KeyboardInterrupt:
        print("\n[ABORT] User cancelled HD2 real smoke.")
        return 130
    except Exception as exc:
        print(f"\n[FAIL] HD2 real human demonstration smoke failed: {type(exc).__name__}: {exc}")
        return 1
    finally:
        if client is not None and recording_active:
            try:
                client.request(CONTROL_HUMAN_DEMONSTRATION_ABORT, {"reason": "real_smoke_cleanup", "timeout_s": 1.0})
            except Exception:
                pass
        if hwnd:
            _close_window(hwnd)
        if host_process is not None:
            try:
                host_process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                host_process.terminate()
                try:
                    host_process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    host_process.kill()
        if host_stderr_handle is not None:
            host_stderr_handle.close()
        if client is not None and restore_snapshot is not None:
            try:
                _restore_observation(client, restore_snapshot)
            except Exception as exc:
                print(f"[WARN] Failed to restore previous Resident observation config: {exc}")
        if client is not None and owned_resident is not None:
            try:
                client.request(CONTROL_SHUTDOWN, {"reason": "hd2_real_smoke_complete"})
                wait_for_resident_stopped(client.state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S)
            except Exception:
                owned_resident.terminate()
            try:
                owned_resident.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                owned_resident.kill()
            if owned_resident_log is not None:
                owned_resident_log.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD2 first real human demonstration smoke")
    parser.add_argument("--host", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--project-root", default=".")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.host:
        return _run_host()
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    return _run_smoke(project_root)


if __name__ == "__main__":
    raise SystemExit(main())
