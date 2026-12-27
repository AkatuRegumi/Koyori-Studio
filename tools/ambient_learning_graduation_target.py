from __future__ import annotations

"""Harmless self-owned Win32 target for the Ambient Learning graduation exam.

This process has no Automation Studio imports.  Normal key ``L`` activates the
lamp.  Two private WM_APP messages let the external examiner change only this
self-owned target while the human remains idle; they are not product input APIs.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import secrets
import sys
import time
from typing import Any, Mapping

TARGET_SCHEMA = "ambient_learning_graduation_target_v0_1"
HOST_TITLE = "Koyori Ambient Learning Graduation Target"
HOST_EXAMINER_SET_ACTIVE_MESSAGE = 0x8000 + 91
HOST_EXAMINER_SET_INACTIVE_MESSAGE = 0x8000 + 92
HOST_EXAMINER_ACK_ACTIVE = 0xA11
HOST_EXAMINER_ACK_INACTIVE = 0xA12
VK_L = 0x4C


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Persist target state with bounded retry for transient Windows replace contention.

    The graduation examiner reads this file while the target writes it.  On Windows,
    a short-lived reader/AV handle can make ``os.replace`` fail even though neither
    side owns product authority.  A private target-state transition must not become
    flaky merely because its diagnostic state file was momentarily busy.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 1.5
    last_error: OSError | None = None
    while True:
        temp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        try:
            temp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(temp, path)
            return
        except OSError as exc:
            last_error = exc
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise last_error
            time.sleep(0.025)


def run_target(*, state_file: Path, token: str) -> int:  # pragma: no cover - Windows interactive only
    if os.name != "nt":
        print(json.dumps({"ok": False, "reason": "WINDOWS_REQUIRED"}), flush=True)
        return 2
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
            ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32),
        ]

    WM_DESTROY, WM_PAINT, WM_KEYDOWN = 0x0002, 0x000F, 0x0100
    CS_HREDRAW, CS_VREDRAW = 0x0002, 0x0001
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    SW_SHOW, SWP_SHOWWINDOW = 5, 0x0040
    DT_CENTER, DT_VCENTER, DT_SINGLELINE = 0x00000001, 0x00000004, 0x00000020

    active = False
    l_keydown_count = 0
    active_transition_count = 0
    inactive_transition_count = 0
    hwnd_holder = {"hwnd": 0}

    def snapshot() -> dict[str, Any]:
        return {
            "schema": TARGET_SCHEMA,
            "host_token": token,
            "hwnd": int(hwnd_holder["hwnd"]),
            "pid": int(os.getpid()),
            "process_executable": str(sys.executable),
            "lamp_active": bool(active),
            "l_keydown_count": int(l_keydown_count),
            "active_transition_count": int(active_transition_count),
            "inactive_transition_count": int(inactive_transition_count),
            "updated_at_ms": int(time.time() * 1000),
        }

    def commit_state() -> None:
        _atomic_json(state_file, snapshot())
        if hwnd_holder["hwnd"]:
            # Graduation recurrence is about the *painted* visual transition.
            # Invalidate-with-erase + asynchronous WM_PAINT can expose a transient
            # blank/partial frame to Ambient capture, making the same logical lamp
            # transition produce different support signatures across sessions.
            # Paint synchronously before returning the examiner ACK, and do not
            # request a separate background erase because WM_PAINT fills the full
            # client surface itself.
            target_hwnd = wintypes.HWND(hwnd_holder["hwnd"])
            user32.InvalidateRect(target_hwnd, None, False)
            user32.UpdateWindow(target_hwnd)

    def set_active(value: bool) -> None:
        nonlocal active, active_transition_count, inactive_transition_count
        if active != value:
            active = value
            if value:
                active_transition_count += 1
            else:
                inactive_transition_count += 1
        commit_state()

    @WNDPROC
    def wndproc(hwnd, message, wparam, lparam):
        nonlocal l_keydown_count
        if message == WM_KEYDOWN and int(wparam) == VK_L:
            l_keydown_count += 1
            set_active(True)
            return 0
        if message == HOST_EXAMINER_SET_ACTIVE_MESSAGE:
            try:
                set_active(True)
            except Exception:
                return 0
            return HOST_EXAMINER_ACK_ACTIVE
        if message == HOST_EXAMINER_SET_INACTIVE_MESSAGE:
            try:
                set_active(False)
            except Exception:
                return 0
            return HOST_EXAMINER_ACK_INACTIVE
        if message == WM_PAINT:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            full = wintypes.RECT(0, 0, 760, 470)
            bg = gdi32.CreateSolidBrush(0x00282828)
            user32.FillRect(hdc, ctypes.byref(full), bg)
            gdi32.DeleteObject(bg)
            lamp = wintypes.RECT(115, 115, 645, 345)
            color = 0x0046D878 if active else 0x003C3CDC  # RGB active=(120,216,70), inactive=(220,60,60)
            brush = gdi32.CreateSolidBrush(color)
            user32.FillRect(hdc, ctypes.byref(lamp), brush)
            gdi32.DeleteObject(brush)
            user32.SetBkMode(hdc, 1)
            user32.SetTextColor(hdc, 0x00FFFFFF)
            text = "AMBIENT LAMP ACTIVE" if active else "AMBIENT LAMP INACTIVE"
            user32.DrawTextW(hdc, text, -1, ctypes.byref(lamp), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
            hint = wintypes.RECT(70, 390, 700, 430)
            user32.DrawTextW(hdc, "Normal target behavior: L activates the lamp", -1, ctypes.byref(hint), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
            user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    hinstance = kernel32.GetModuleHandleW(None)
    class_name = f"KoyoriAmbientGraduationHost_{os.getpid()}_{token[:8]}"
    wc = WNDCLASSW()
    wc.style = CS_HREDRAW | CS_VREDRAW
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinstance
    wc.hbrBackground = wintypes.HBRUSH(6)
    wc.lpszClassName = class_name
    if not user32.RegisterClassW(ctypes.byref(wc)):
        print(json.dumps({"ok": False, "reason": f"RegisterClassW:{ctypes.get_last_error()}"}), flush=True)
        return 3
    hwnd = user32.CreateWindowExW(
        0, class_name, HOST_TITLE, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
        120, 100, 780, 520, None, None, hinstance, None,
    )
    if not hwnd:
        print(json.dumps({"ok": False, "reason": f"CreateWindowExW:{ctypes.get_last_error()}"}), flush=True)
        return 4
    hwnd_holder["hwnd"] = int(hwnd)
    user32.SetWindowPos(hwnd, 0, 120, 100, 780, 520, SWP_SHOWWINDOW)
    commit_state()
    user32.ShowWindow(hwnd, SW_SHOW)
    user32.UpdateWindow(hwnd)
    user32.SetForegroundWindow(hwnd)
    print(json.dumps({"ok": True, "hwnd": int(hwnd), "pid": os.getpid(), "title": HOST_TITLE, "process_executable": str(sys.executable)}), flush=True)
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Self-owned Ambient Learning graduation target")
    parser.add_argument("--state-file", required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args(argv)
    return run_target(state_file=Path(args.state_file), token=str(args.token))


if __name__ == "__main__":
    raise SystemExit(main())
