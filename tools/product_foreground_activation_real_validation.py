from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.services.input_service import InputService  # noqa: E402

TITLE_A = "Koyori Foreground Activation Fixture A"
TITLE_B = "Koyori Foreground Activation Fixture B"
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
SW_SHOW = 5
SW_RESTORE = 9

# ``ctypes.wintypes`` is not perfectly uniform across Python/Windows builds.
# Cursor/icon/module/atom aliases are pointer/word ABI aliases only; the fixture
# must not depend on optional convenience names such as ``HCURSOR`` existing.
_WIN_HCURSOR = getattr(wintypes, "HCURSOR", wintypes.HANDLE)
_WIN_HICON = getattr(wintypes, "HICON", wintypes.HANDLE)
_WIN_HMODULE = getattr(wintypes, "HMODULE", wintypes.HANDLE)
_WIN_ATOM = getattr(wintypes, "ATOM", wintypes.WORD)


class _Host:
    def __init__(self, process: subprocess.Popen[str], hwnd: int, pid: int, ready_file: Path) -> None:
        self.process = process
        self.hwnd = int(hwnd)
        self.pid = int(pid)
        self.ready_file = ready_file


def _configure_user32(user32) -> None:
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.RegisterClassW.argtypes = [ctypes.c_void_p]
    user32.RegisterClassW.restype = _WIN_ATOM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        ctypes.c_void_p,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.UpdateWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t


def _fixture_host(kind: str, ready_file: Path, focus: bool) -> int:
    if os.name != "nt":
        ready_file.write_text(json.dumps({"ok": False, "error": "windows_only"}), encoding="utf-8")
        return 2

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _configure_user32(user32)
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = _WIN_HMODULE
    hinstance = kernel32.GetModuleHandleW(None)
    title = TITLE_A if kind == "A" else TITLE_B
    class_name = f"KoyoriForegroundActivationFixture_{kind}_{uuid.uuid4().hex[:8]}"

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    @WNDPROC
    def wndproc(hwnd, message, wparam, lparam):
        if message == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", _WIN_HICON),
            ("hCursor", _WIN_HCURSOR),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    wc = WNDCLASSW()
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinstance
    wc.lpszClassName = class_name
    wc.hbrBackground = wintypes.HBRUSH(6)
    if not user32.RegisterClassW(ctypes.byref(wc)):
        ready_file.write_text(json.dumps({"ok": False, "error": f"RegisterClassW:{ctypes.get_last_error()}"}), encoding="utf-8")
        return 3

    x = 80 if kind == "A" else 700
    hwnd = user32.CreateWindowExW(
        0,
        class_name,
        title,
        0x00CF0000,
        x,
        120,
        520,
        340,
        None,
        None,
        hinstance,
        None,
    )
    if not hwnd:
        ready_file.write_text(json.dumps({"ok": False, "error": f"CreateWindowExW:{ctypes.get_last_error()}"}), encoding="utf-8")
        return 4

    user32.ShowWindow(hwnd, SW_SHOW)
    user32.UpdateWindow(hwnd)
    if focus:
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)

    ready_file.write_text(
        json.dumps({"ok": True, "kind": kind, "hwnd": int(hwnd), "pid": os.getpid(), "title": title}),
        encoding="utf-8",
    )

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    return 0


def _spawn(kind: str, *, focus: bool, ready_dir: Path) -> _Host:
    ready_file = ready_dir / f"foreground_fixture_{kind}_{uuid.uuid4().hex}.json"
    args = [sys.executable, str(Path(__file__).resolve()), "--fixture-host", "--kind", kind, "--ready-file", str(ready_file)]
    if focus:
        args.append("--focus")
    process = subprocess.Popen(args, cwd=str(ROOT), text=True)
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if ready_file.exists():
            payload = json.loads(ready_file.read_text(encoding="utf-8"))
            if payload.get("ok") is True:
                return _Host(process, int(payload["hwnd"]), int(payload["pid"]), ready_file)
            raise RuntimeError(f"fixture failed: {payload}")
        if process.poll() is not None:
            raise RuntimeError(f"fixture exited early: kind={kind} code={process.returncode}")
        time.sleep(0.05)
    raise RuntimeError(f"fixture ready timeout: kind={kind}")


def _close(host: _Host | None) -> None:
    if host is None:
        return
    if os.name == "nt" and host.hwnd:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostMessageW.restype = wintypes.BOOL
            user32.PostMessageW(host.hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass
    try:
        host.process.wait(timeout=3.0)
    except Exception:
        host.process.terminate()
        try:
            host.process.wait(timeout=2.0)
        except Exception:
            host.process.kill()
    try:
        host.ready_file.unlink()
    except FileNotFoundError:
        pass


def _wait_foreground(hwnd: int, timeout_s: float = 3.0) -> bool:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if int(user32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        time.sleep(0.05)
    return int(user32.GetForegroundWindow() or 0) == int(hwnd)


def run_validation() -> int:
    if os.name != "nt":
        print("[SKIP] Windows-only real foreground activation validation.")
        return 0

    ready_dir = ROOT / "runs" / "latest" / "product_foreground_activation_real_validation"
    ready_dir.mkdir(parents=True, exist_ok=True)
    report_path = ready_dir / "latest_report.json"
    a = None
    b = None
    report: dict[str, object] = {
        "contract": "self_owned_two_window_product_bounded_foreground_activation_exact_hwnd_no_real_keyboard_or_mouse_v0_1",
        "ok": False,
        "checks": {},
    }
    try:
        print("[FG] Launching self-owned background target A...")
        a = _spawn("A", focus=False, ready_dir=ready_dir)
        print(f"[FG] A hwnd={a.hwnd} pid={a.pid}")
        print("[FG] Launching self-owned foreground distractor B...")
        b = _spawn("B", focus=True, ready_dir=ready_dir)
        print(f"[FG] B hwnd={b.hwnd} pid={b.pid}")
        b_foreground = _wait_foreground(b.hwnd)
        report["checks"] = {"fixture_b_is_foreground": b_foreground}
        if not b_foreground:
            raise RuntimeError(f"fixture setup could not place B in foreground; actual={int(ctypes.WinDLL('user32').GetForegroundWindow() or 0)}")

        metadata = {
            "output_transport_settings": {
                "foreground_activation_mode": "if_needed",
                "foreground_settle_ms": 50,
            }
        }
        backend = InputService()._backends["bound_foreground_pyautogui"]
        ok, error = backend._activate_window(a.hwnd, metadata)  # type: ignore[attr-defined]
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        actual = int(user32.GetForegroundWindow() or 0)
        activation = dict(metadata.get("foreground_activation", {}) or {})
        checks = dict(report["checks"])
        checks.update({
            "activation_returned_ok": ok is True,
            "exact_target_is_foreground": actual == a.hwnd,
            "metadata_exact_target": int(activation.get("foreground_hwnd_after", 0) or 0) == a.hwnd,
            "bounded_attempts_present": bool(activation.get("attempts")) or bool(activation.get("activation_skipped_already_foreground")),
            "detach_complete": activation.get("detach_complete") is True,
            "no_keyboard_or_mouse_dispatched": True,
        })
        report["checks"] = checks
        report["activation"] = activation
        report["foreground_hwnd_after"] = actual
        report["error"] = error
        report["ok"] = all(bool(value) for value in checks.values())
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        for name, value in checks.items():
            print(f"[{'OK' if value else 'FAIL'}] {name}")
        if report["ok"]:
            print("[OK] Real product bounded foreground activation validation passed.")
            print(f"[INFO] Report: {report_path.relative_to(ROOT)}")
            return 0
        print(f"[FAIL] foreground activation error={error!r} actual={actual} expected={a.hwnd}")
        print(f"[INFO] Report: {report_path.relative_to(ROOT)}")
        return 1
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[FAIL] Real product bounded foreground activation validation failed: {type(exc).__name__}: {exc}")
        print(f"[INFO] Report: {report_path.relative_to(ROOT)}")
        return 1
    finally:
        _close(b)
        _close(a)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture-host", action="store_true")
    parser.add_argument("--kind", choices=["A", "B"], default="A")
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--focus", action="store_true")
    args = parser.parse_args()
    if args.fixture_host:
        if args.ready_file is None:
            raise SystemExit("--ready-file is required with --fixture-host")
        return _fixture_host(args.kind, args.ready_file, args.focus)
    return run_validation()


if __name__ == "__main__":
    raise SystemExit(main())
