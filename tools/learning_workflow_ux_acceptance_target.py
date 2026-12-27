from __future__ import annotations

"""Harmless self-owned Win32 target for LWX6 normal-user acceptance.

The target has no Automation Studio imports.  Manual mode accepts ordinary key
P; Ambient mode accepts ordinary key K.  Private WM_APP messages are reserved
for the external examiner to reset/mutate only this examiner-owned target and
are not product input APIs.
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

TARGET_SCHEMA = "learning_workflow_ux_acceptance_target_v0_1"
TARGET_CONTRACT = (
    "self_owned_windows_acceptance_target_no_automation_studio_imports_"
    "manual_hatch_and_ambient_beacon_independent_layouts_examiner_private_messages_only_v0_1"
)
HOST_EXAMINER_SET_ACTIVE_MESSAGE = 0x8000 + 121
HOST_EXAMINER_SET_INACTIVE_MESSAGE = 0x8000 + 122
HOST_EXAMINER_ACK_ACTIVE = 0xB21
HOST_EXAMINER_ACK_INACTIVE = 0xB22
MODE_MANUAL = "manual"
MODE_AMBIENT = "ambient"
VK_MANUAL = 0x50  # P
VK_AMBIENT = 0x4B  # K


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 1.5
    last_error: OSError | None = None
    while True:
        temp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        try:
            temp.write_text(
                json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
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


def _colorref(rgb: tuple[int, int, int]) -> int:
    r, g, b = (int(v) & 0xFF for v in rgb)
    return (b << 16) | (g << 8) | r


def run_target(*, mode: str, state_file: Path, token: str) -> int:  # pragma: no cover - Windows interactive only
    if os.name != "nt":
        print(json.dumps({"ok": False, "reason": "WINDOWS_REQUIRED"}), flush=True)
        return 2
    mode = str(mode or "").strip().lower()
    if mode not in {MODE_MANUAL, MODE_AMBIENT}:
        print(json.dumps({"ok": False, "reason": "MODE_INVALID"}), flush=True)
        return 2

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_longlong,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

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

    WM_DESTROY, WM_PAINT, WM_KEYDOWN = 0x0002, 0x000F, 0x0100
    CS_HREDRAW, CS_VREDRAW = 0x0002, 0x0001
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    SW_SHOW, SWP_SHOWWINDOW = 5, 0x0040
    DT_CENTER, DT_VCENTER, DT_SINGLELINE = 0x00000001, 0x00000004, 0x00000020

    active = False
    keydown_count = 0
    active_transition_count = 0
    inactive_transition_count = 0
    hwnd_holder = {"hwnd": 0}

    if mode == MODE_MANUAL:
        title = "Koyori LWX6 Manual Hatch Acceptance Target"
        active_rgb = (40, 200, 220)
        inactive_rgb = (70, 70, 70)
        primary_rect = (90, 105, 455, 370)
        accent_rect = (500, 80, 700, 170)
        instruction = "Normal target behavior: P opens the hatch"
        active_text = "HATCH"
        inactive_text = "HATCH"
        accepted_vk = VK_MANUAL
    else:
        title = "Koyori LWX6 Ambient Beacon Acceptance Target"
        active_rgb = (240, 190, 70)
        inactive_rgb = (120, 60, 180)
        primary_rect = (325, 85, 705, 330)
        accent_rect = (55, 300, 285, 420)
        instruction = "Normal target behavior: K activates the beacon"
        active_text = "BEACON"
        inactive_text = "BEACON"
        accepted_vk = VK_AMBIENT

    def snapshot() -> dict[str, Any]:
        return {
            "schema": TARGET_SCHEMA,
            "contract": TARGET_CONTRACT,
            "host_token": token,
            "mode": mode,
            "hwnd": int(hwnd_holder["hwnd"]),
            "pid": int(os.getpid()),
            "process_executable": str(sys.executable),
            "active": bool(active),
            "keydown_count": int(keydown_count),
            "active_transition_count": int(active_transition_count),
            "inactive_transition_count": int(inactive_transition_count),
            "updated_at_ms": int(time.time() * 1000),
        }

    def commit_state() -> None:
        _atomic_json(state_file, snapshot())
        if hwnd_holder["hwnd"]:
            hwnd = wintypes.HWND(hwnd_holder["hwnd"])
            user32.InvalidateRect(hwnd, None, False)
            user32.UpdateWindow(hwnd)

    def set_active(value: bool) -> None:
        nonlocal active, active_transition_count, inactive_transition_count
        value = bool(value)
        if active != value:
            active = value
            if value:
                active_transition_count += 1
            else:
                inactive_transition_count += 1
        commit_state()

    @WNDPROC
    def wndproc(hwnd, message, wparam, lparam):
        nonlocal keydown_count
        if message == WM_KEYDOWN and int(wparam) == accepted_vk:
            keydown_count += 1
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
            # Acceptance target invariant: the state transition changes the entire
            # client background.  HD7's bounded visual support signature uses only
            # coarse changed-tile geometry (not the semantic colour value), so a
            # full-client transition gives repeated demonstrations a deterministic
            # cross-cohort support shape while remaining a normal external pixel
            # target with no Automation Studio imports or private product API.
            state_rgb = active_rgb if active else inactive_rgb
            bg = gdi32.CreateSolidBrush(_colorref(state_rgb))
            user32.FillRect(hdc, ctypes.byref(full), bg)
            gdi32.DeleteObject(bg)

            x1, y1, x2, y2 = primary_rect
            primary = wintypes.RECT(x1, y1, x2, y2)
            primary_brush = gdi32.CreateSolidBrush(_colorref(state_rgb))
            user32.FillRect(hdc, ctypes.byref(primary), primary_brush)
            gdi32.DeleteObject(primary_brush)

            ax1, ay1, ax2, ay2 = accent_rect
            accent = wintypes.RECT(ax1, ay1, ax2, ay2)
            accent_brush = gdi32.CreateSolidBrush(_colorref((55, 80, 115) if mode == MODE_MANUAL else (60, 110, 90)))
            user32.FillRect(hdc, ctypes.byref(accent), accent_brush)
            gdi32.DeleteObject(accent_brush)

            user32.SetBkMode(hdc, 1)
            user32.SetTextColor(hdc, _colorref((255, 255, 255)))
            user32.DrawTextW(
                hdc,
                active_text if active else inactive_text,
                -1,
                ctypes.byref(primary),
                DT_CENTER | DT_VCENTER | DT_SINGLELINE,
            )
            hint = wintypes.RECT(55, 425, 710, 458)
            user32.DrawTextW(
                hdc,
                instruction,
                -1,
                ctypes.byref(hint),
                DT_CENTER | DT_VCENTER | DT_SINGLELINE,
            )
            user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    hinstance = kernel32.GetModuleHandleW(None)
    class_name = f"KoyoriLWX6Acceptance_{mode}_{os.getpid()}_{token[:8]}"
    wc = WNDCLASSW()
    wc.style = CS_HREDRAW | CS_VREDRAW
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinstance
    wc.hbrBackground = wintypes.HBRUSH(6)
    wc.lpszClassName = class_name
    if not user32.RegisterClassW(ctypes.byref(wc)):
        print(json.dumps({"ok": False, "reason": f"RegisterClassW:{ctypes.get_last_error()}"}), flush=True)
        return 3

    start_x = 120 if mode == MODE_MANUAL else 900
    hwnd = user32.CreateWindowExW(
        0,
        class_name,
        title,
        WS_OVERLAPPEDWINDOW | WS_VISIBLE,
        start_x,
        100,
        780,
        520,
        None,
        None,
        hinstance,
        None,
    )
    if not hwnd:
        print(json.dumps({"ok": False, "reason": f"CreateWindowExW:{ctypes.get_last_error()}"}), flush=True)
        return 4

    hwnd_holder["hwnd"] = int(hwnd)
    user32.SetWindowPos(hwnd, 0, start_x, 100, 780, 520, SWP_SHOWWINDOW)
    commit_state()
    user32.ShowWindow(hwnd, SW_SHOW)
    user32.UpdateWindow(hwnd)
    user32.SetForegroundWindow(hwnd)
    print(
        json.dumps(
            {
                "ok": True,
                "hwnd": int(hwnd),
                "pid": os.getpid(),
                "title": title,
                "mode": mode,
                "process_executable": str(sys.executable),
            }
        ),
        flush=True,
    )

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Koyori LWX6 self-owned acceptance target")
    parser.add_argument("--mode", required=True, choices=(MODE_MANUAL, MODE_AMBIENT))
    parser.add_argument("--state-file", required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args(argv)
    return run_target(mode=str(args.mode), state_file=Path(args.state_file), token=str(args.token))


if __name__ == "__main__":
    raise SystemExit(main())
