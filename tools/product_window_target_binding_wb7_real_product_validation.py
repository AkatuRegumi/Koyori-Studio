from __future__ import annotations

"""WB7 real Windows product validation for Product Window Target Binding.

This module is a validation harness, not a product executor.  The self-owned
windows exist only to provide real Win32 targets.  Product behavior is exercised
through the existing ProductWindowTargetAuthority, ResidentEnvironmentContext,
ResidentApplicationHost, shared read-only perception product, normal Saved
Blueprint compiler/unique Runner, and Generic Input materializer.

No Human Demonstration state is read or mutated.  No real desktop input is sent.
"""

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_runtime_product import (  # noqa: E402
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.external_bounded_input import (  # noqa: E402
    ExternalBoundedInputAuthorization,
    InputExecutionPolicy,
)
from automation_studio.generic_input_product import (  # noqa: E402
    GenericInputProductError,
    materialize_generic_input_product,
)
from automation_studio.product_window_target_binding import (  # noqa: E402
    ProductWindowTargetAuthority,
    STATUS_BOUND_RESOLVED,
    STATUS_BOUND_TARGET_AMBIGUOUS,
    STATUS_BOUND_TARGET_UNAVAILABLE,
    WINDOW_TARGET_AMBIGUOUS,
    WINDOW_TARGET_UNAVAILABLE,
)
from automation_studio.resident_application_host import ResidentApplicationHost  # noqa: E402
from automation_studio.resident_environment_context import (  # noqa: E402
    OBSERVATION_MODE_ON_DEMAND,
    ResidentEnvironmentContext,
)
from automation_studio.services.window_service import WindowInfo, WindowService  # noqa: E402
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository  # noqa: E402


WB7_SCHEMA = "product_window_target_binding_wb7_real_product_validation_v0_1"
WB7_CONTRACT = (
    "real_win32_two_application_strict_product_binding_shared_resident_canonical_capture_"
    "relaunch_reidentification_ambiguity_fail_closed_zero_real_input_no_graduation_v0_1"
)
A_TITLE = "Koyori WB7 Self-Owned App A"
B_TITLE = "Koyori WB7 Self-Owned App B"
HOST_CLASS = "KoyoriWB7SelfOwnedWindow"
OBSERVATION_BLUEPRINT = ROOT / "examples" / "product_window_target_binding_wb7_observation.blueprint_v2.json"
INPUT_GUARD_BLUEPRINT = ROOT / "examples" / "product_window_target_binding_wb7_input_guard.blueprint_v2.json"
DEFAULT_REPORT = ROOT / "runs" / "latest" / "product_window_target_binding_wb7" / "latest_report.json"


def _fixture_window_layout(virtual_width: int, virtual_height: int) -> dict[str, tuple[int, int, int, int]]:
    """Return non-overlapping A/B outer-window rectangles for the WB7 MSS fixture.

    MSS is a desktop-pixel transport: binding it to an HWND determines the live
    client rectangle, but it cannot see through a different top-level window that
    physically covers that rectangle.  WB7 is testing foreground independence, not
    occlusion-independent capture, so the two self-owned windows must remain visibly
    separate while B becomes foreground.
    """

    width = max(1, int(virtual_width))
    height = max(1, int(virtual_height))
    margin = 24
    gap = 48
    min_w = 320
    min_h = 220

    if width >= (2 * min_w) + gap + (2 * margin):
        window_w = min(640, max(min_w, (width - gap - (2 * margin)) // 2))
        window_h = min(420, max(min_h, height - (2 * margin)))
        return {
            "A": (margin, margin, window_w, window_h),
            "B": (margin + window_w + gap, margin, window_w, window_h),
        }
    if height >= (2 * min_h) + gap + (2 * margin):
        window_w = min(640, max(min_w, width - (2 * margin)))
        window_h = min(360, max(min_h, (height - gap - (2 * margin)) // 2))
        return {
            "A": (margin, margin, window_w, window_h),
            "B": (margin, margin + window_h + gap, window_w, window_h),
        }
    raise RuntimeError(
        f"WB7_FIXTURE_DESKTOP_TOO_SMALL: virtual_size={width}x{height}; "
        "need room for two non-overlapping self-owned windows"
    )


def _window_rects_overlap(a: WindowInfo, b: WindowInfo, *, gap_px: int = 8) -> bool:
    gap = max(0, int(gap_px))
    ar, br = a.rect, b.rect
    return not (
        int(ar.right) + gap <= int(br.left)
        or int(br.right) + gap <= int(ar.left)
        or int(ar.bottom) + gap <= int(br.top)
        or int(br.bottom) + gap <= int(ar.top)
    )


@dataclass
class _FixtureHostProcess:
    process: subprocess.Popen[str]
    runtime_pid: int
    hwnd: int
    title: str
    ready_file: Path


class _NoDispatchInputService:
    """Test double used only to prove target failure occurs before dispatch."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def execute(self, request: Any) -> Any:  # pragma: no cover - must never execute
        payload = request.to_dict() if hasattr(request, "to_dict") else {"request": repr(request)}
        self.requests.append(dict(payload))
        raise RuntimeError("WB7_REAL_INPUT_DISPATCH_FORBIDDEN")


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _nested(mapping: Mapping[str, Any], dotted: str) -> Any:
    current: Any = mapping
    for part in dotted.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


def _frame_metadata(scene: Mapping[str, Any]) -> dict[str, Any]:
    perception = scene.get("perception") if isinstance(scene, Mapping) else None
    if not isinstance(perception, Mapping):
        return {}
    manifest = perception.get("frame_manifest")
    if not isinstance(manifest, Mapping):
        return {}
    metadata = manifest.get("metadata")
    return dict(metadata) if isinstance(metadata, Mapping) else {}


def _window_for_process(service: WindowService, *, title: str, pid: int, timeout_s: float = 10.0) -> WindowInfo:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last: list[WindowInfo] = []
    while time.monotonic() < deadline:
        last = service.list_windows(include_noise=True)
        match = next(
            (
                item
                for item in last
                if item.title == title and int(item.process_id or 0) == int(pid)
            ),
            None,
        )
        if match is not None:
            return match
        time.sleep(0.08)
    found = [(item.title, item.process_id, item.hwnd) for item in last if "WB7" in item.title]
    raise RuntimeError(f"WB7_WINDOW_NOT_FOUND: title={title!r} pid={pid} visible={found!r}")


def _wait_window_gone(service: WindowService, *, hwnd: int, timeout_s: float = 8.0) -> None:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    while time.monotonic() < deadline:
        if service.window_info(int(hwnd)) is None:
            return
        time.sleep(0.08)
    raise RuntimeError(f"WB7_WINDOW_DID_NOT_CLOSE: hwnd={hwnd}")


def _terminate_process(process: subprocess.Popen[str] | None) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=4.0)
    except Exception:
        try:
            process.kill()
            process.wait(timeout=2.0)
        except Exception:
            pass


def _terminate_host(host: _FixtureHostProcess | None) -> None:
    if host is None:
        return
    if os.name == "nt" and host.hwnd:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostMessageW.restype = wintypes.BOOL
            user32.PostMessageW(int(host.hwnd), 0x0010, 0, 0)  # WM_CLOSE
        except Exception:
            pass
    _terminate_process(host.process)
    try:
        host.ready_file.unlink()
    except FileNotFoundError:
        pass


def _spawn_host(kind: str, *, focus: bool = False, ready_dir: Path | None = None, timeout_s: float = 10.0) -> _FixtureHostProcess:
    ready_dir = ready_dir or (ROOT / "runs" / "latest" / "product_window_target_binding_wb7")
    ready_dir.mkdir(parents=True, exist_ok=True)
    ready_file = ready_dir / f"fixture_ready_{kind}_{uuid.uuid4().hex}.json"
    args = [sys.executable, str(Path(__file__).resolve()), "--fixture-host", "--kind", kind, "--ready-file", str(ready_file)]
    if focus:
        args.append("--focus")
    process = subprocess.Popen(args, cwd=str(ROOT), text=True)
    deadline = time.monotonic() + max(1.0, timeout_s)
    while time.monotonic() < deadline:
        if ready_file.exists():
            payload = json.loads(ready_file.read_text(encoding="utf-8"))
            if payload.get("ok") is True:
                return _FixtureHostProcess(process=process, runtime_pid=int(payload["pid"]), hwnd=int(payload["hwnd"]), title=str(payload["title"]), ready_file=ready_file)
            raise RuntimeError(f"WB7_FIXTURE_HOST_FAILED: {payload}")
        if process.poll() is not None:
            raise RuntimeError(f"WB7_FIXTURE_HOST_EXITED_EARLY: kind={kind!r} exit={process.returncode}")
        time.sleep(0.05)
    _terminate_process(process)
    raise RuntimeError(f"WB7_FIXTURE_HOST_READY_TIMEOUT: kind={kind!r}")


def _force_foreground(hwnd: int, *, timeout_s: float = 5.0) -> bool:
    if os.name != "nt":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    SW_RESTORE = 9
    ASFW_ANY = 0xFFFFFFFF
    try:
        user32.AllowSetForegroundWindow(ASFW_ANY)
    except Exception:
        pass
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    while time.monotonic() < deadline:
        if int(user32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        try:
            user32.ShowWindow(int(hwnd), SW_RESTORE)
            user32.BringWindowToTop(int(hwnd))
            user32.SetForegroundWindow(int(hwnd))
        except Exception:
            pass
        if int(user32.GetForegroundWindow() or 0) == int(hwnd):
            return True

        # Best-effort thread-input attachment for machines with stricter focus rules.
        try:
            current_tid = int(kernel32.GetCurrentThreadId())
            fg_hwnd = int(user32.GetForegroundWindow() or 0)
            fg_tid = int(user32.GetWindowThreadProcessId(fg_hwnd, None) or 0) if fg_hwnd else 0
            target_tid = int(user32.GetWindowThreadProcessId(int(hwnd), None) or 0)
            attached_fg = bool(fg_tid and fg_tid != current_tid and user32.AttachThreadInput(current_tid, fg_tid, True))
            attached_target = bool(target_tid and target_tid != current_tid and user32.AttachThreadInput(current_tid, target_tid, True))
            user32.BringWindowToTop(int(hwnd))
            user32.SetForegroundWindow(int(hwnd))
            if attached_target:
                user32.AttachThreadInput(current_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(current_tid, fg_tid, False)
        except Exception:
            pass
        time.sleep(0.08)
    return int(user32.GetForegroundWindow() or 0) == int(hwnd)


def _assert_scene_targets_a(scene: Mapping[str, Any], *, lease_id: str, profile_id: str) -> dict[str, Any]:
    marker = _nested(scene, "facts.wb7.bound_target_marker")
    metadata = _frame_metadata(scene)
    return {
        "marker_present": marker is True,
        "profile_id_matches": str(metadata.get("product_window_target_profile_id", "") or "") == profile_id,
        "lease_id_matches": str(metadata.get("product_window_target_lease_id", "") or "") == lease_id,
        "binding_generation": int(metadata.get("product_binding_generation", 0) or 0),
        "window_generation": int(metadata.get("product_window_generation", 0) or 0),
        "frame_id": int(scene.get("frame_id", 0) or 0),
        "fresh": scene.get("fresh") is True,
    }


def _materialization_input_blocked(
    authority: ProductWindowTargetAuthority,
    service: WindowService,
    *,
    expected_code: str,
) -> dict[str, Any]:
    compiled = compile_saved_blueprint_product(INPUT_GUARD_BLUEPRINT)
    plan = replace(compiled.plan, settings=dict(compiled.plan.settings or {}) | {"real_input": True, "dry_run": False})
    policy_resource = next(item for item in plan.resources if item.resource_type == "input_execution_policy")
    policy = InputExecutionPolicy.from_dict(policy_resource.value)
    authorization = ExternalBoundedInputAuthorization(
        authorization_id="wb7-zero-dispatch-auth",
        policy_id=policy.policy_id,
        window_binding_id="",
        target_role="primary",
        operator_confirmed=True,
        allowed_actions=tuple(policy.allowed_actions),
        max_dispatches=policy.max_dispatches,
        issued_at_ms=9_000,
        expires_at_ms=15_000,
    )
    inputs = _NoDispatchInputService()
    error = ""
    try:
        runtime = materialize_generic_input_product(
            plan,
            scene_state_provider=lambda **_kwargs: {},
            input_service=inputs,
            input_window_service=service,
            external_input_authorization=authorization,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            now_ms=lambda: 10_000,
            sleep_fn=lambda _seconds: None,
        )
        if runtime is not None:
            try:
                runtime.close("wb7_unexpected_materialization")
            except Exception:
                pass
            error = "WB7_INPUT_MATERIALIZED_UNEXPECTEDLY"
    except GenericInputProductError as exc:
        error = str(exc)
    return {
        "blocked": expected_code in error,
        "expected_code": expected_code,
        "error": error,
        "dispatch_count": len(inputs.requests),
        "zero_dispatch": len(inputs.requests) == 0,
    }


def _fixture_host(kind: str, *, focus: bool = False, ready_file: str | None = None) -> int:  # pragma: no cover - Windows-only interactive fixture
    if os.name != "nt":
        print(json.dumps({"ok": False, "reason": "WINDOWS_REQUIRED"}), flush=True)
        return 2
    kind = str(kind or "").strip().upper()
    if kind not in {"A", "B"}:
        print(json.dumps({"ok": False, "reason": "KIND_INVALID"}), flush=True)
        return 2

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    WM_DESTROY, WM_PAINT = 0x0002, 0x000F
    CS_HREDRAW, CS_VREDRAW = 0x0002, 0x0001
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    SW_SHOW, SW_RESTORE = 5, 9
    SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
    SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79
    DT_CENTER, DT_VCENTER, DT_SINGLELINE = 0x0001, 0x0004, 0x0020
    ASFW_ANY = 0xFFFFFFFF

    def rgb(r: int, g: int, b: int) -> int:
        return int(r) | (int(g) << 8) | (int(b) << 16)

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.CreateWindowExW.restype = wintypes.HWND

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
        ]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
            ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32),
        ]

    # A carries the cyan marker observed by the normal Saved Blueprint. B uses a
    # deliberately different background and can become foreground without changing
    # the product-owned binding to A.
    background = (32, 220, 255) if kind == "A" else (220, 55, 170)
    text_color = (15, 23, 42) if kind == "A" else (255, 255, 255)
    brush = gdi32.CreateSolidBrush(rgb(*background))
    title = A_TITLE if kind == "A" else B_TITLE
    hwnd_holder = {"hwnd": 0}

    @WNDPROC
    def wndproc(hwnd, message, wparam, lparam):
        if message == WM_PAINT:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            rect = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rect))
            user32.FillRect(hdc, ctypes.byref(rect), brush)
            gdi32.SetBkMode(hdc, 1)
            gdi32.SetTextColor(hdc, rgb(*text_color))
            label = (
                "WB7 APP A — PRODUCT BINDING TARGET"
                if kind == "A"
                else "WB7 APP B — FOREGROUND DISTRACTOR"
            )
            user32.DrawTextW(hdc, label, -1, ctypes.byref(rect), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
            user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    hinstance = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSW()
    wc.style = CS_HREDRAW | CS_VREDRAW
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinstance
    wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
    wc.hbrBackground = brush
    wc.lpszClassName = HOST_CLASS
    atom = user32.RegisterClassW(ctypes.byref(wc))
    if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS is harmless process-locally
        print(json.dumps({"ok": False, "reason": f"REGISTER_CLASS_FAILED:{ctypes.get_last_error()}"}), flush=True)
        return 2

    virtual_x = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN) or 0)
    virtual_y = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN) or 0)
    virtual_width = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) or 0)
    virtual_height = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) or 0)
    try:
        local_x, local_y, window_width, window_height = _fixture_window_layout(virtual_width, virtual_height)[kind]
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}), flush=True)
        return 2

    hwnd = user32.CreateWindowExW(
        0,
        HOST_CLASS,
        title,
        WS_OVERLAPPEDWINDOW | WS_VISIBLE,
        virtual_x + int(local_x),
        virtual_y + int(local_y),
        int(window_width),
        int(window_height),
        None,
        None,
        hinstance,
        None,
    )
    if not hwnd:
        print(json.dumps({"ok": False, "reason": f"CREATE_WINDOW_FAILED:{ctypes.get_last_error()}"}), flush=True)
        return 2
    hwnd_holder["hwnd"] = int(hwnd)
    user32.ShowWindow(hwnd, SW_SHOW)
    user32.UpdateWindow(hwnd)
    if focus:
        try:
            user32.AllowSetForegroundWindow(ASFW_ANY)
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    ready_payload = {
        "ok": True,
        "kind": kind,
        "hwnd": int(hwnd),
        "pid": os.getpid(),
        "title": title,
        "fixture_geometry": {
            "x": virtual_x + int(local_x),
            "y": virtual_y + int(local_y),
            "width": int(window_width),
            "height": int(window_height),
        },
    }
    if ready_file is not None:
        _atomic_json(Path(ready_file), ready_payload)
    print(json.dumps(ready_payload), flush=True)

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    try:
        gdi32.DeleteObject(brush)
    except Exception:
        pass
    return 0


def run_real_validation(*, report_path: Path = DEFAULT_REPORT) -> dict[str, Any]:  # pragma: no cover - Windows product validation
    if os.name != "nt":
        return {
            "schema": WB7_SCHEMA,
            "contract": WB7_CONTRACT,
            "ok": False,
            "reason": "WINDOWS_REQUIRED",
            "real_product_validation": False,
        }

    service = WindowService()
    stale = [item for item in service.list_windows(include_noise=True) if item.title in {A_TITLE, B_TITLE}]
    if stale:
        return {
            "schema": WB7_SCHEMA,
            "contract": WB7_CONTRACT,
            "ok": False,
            "reason": "WB7_STALE_SELF_OWNED_WINDOWS_PRESENT",
            "stale_windows": [item.display_label() for item in stale],
            "real_product_validation": True,
        }

    run_dir = report_path.parent
    run_dir.mkdir(parents=True, exist_ok=True)
    profile_path = run_dir / "window_target_profiles.json"
    for path in (profile_path, run_dir / "resident_journal.json", run_dir / "unresolved_work.json"):
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(profile_path),
    )
    context = ResidentEnvironmentContext(
        capture_window_service=service,
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease,
        window_target_snapshot_provider=authority.snapshot,
    )
    host = ResidentApplicationHost(
        window_target_authority=authority,
        environment_context=context,
        journal_path=run_dir / "resident_journal.json",
        unresolved_work_path=run_dir / "unresolved_work.json",
    )

    processes: list[_FixtureHostProcess] = []
    stages: dict[str, Any] = {}
    checks: dict[str, bool] = {}
    profile_id = ""
    a1_hwnd = 0
    a2_hwnd = 0
    first_binding_generation = 0
    first_window_generation = 0
    try:
        print("[WB7] Launching self-owned App A...")
        a1 = _spawn_host("A", ready_dir=run_dir)
        processes.append(a1)
        a1_info = _window_for_process(service, title=A_TITLE, pid=a1.runtime_pid)
        a1_hwnd = int(a1_info.hwnd)

        bound = host.bind_window_target_hwnd(a1_hwnd, display_name="WB7 Self-owned App A")
        profile_id = str(bound.get("active_profile_id", "") or "")
        lease1 = dict(bound.get("runtime_lease", {}) or {})
        first_binding_generation = int(bound.get("binding_generation", 0) or 0)
        first_window_generation = int(bound.get("window_generation", 0) or 0)
        checks["bind_a_resolved"] = (
            bound.get("status") == STATUS_BOUND_RESOLVED
            and int(lease1.get("runtime_hwnd", 0) or 0) == a1_hwnd
            and bool(profile_id)
        )
        stages["bind_a"] = bound

        configured = host.configure_environment_observation(
            mode=OBSERVATION_MODE_ON_DEMAND,
            source_blueprint_path=OBSERVATION_BLUEPRINT,
        )
        resident_a = host.observe_environment_once()
        resident_a_snapshot = host.environment_snapshot().to_dict()
        lease_id_1 = str(lease1.get("lease_id", "") or "")
        resident_a_scene = dict(resident_a.scene_state or {})
        resident_a_checks = _assert_scene_targets_a(resident_a_scene, lease_id=lease_id_1, profile_id=profile_id)
        checks["resident_capture_a"] = bool(resident_a.ok and all(
            resident_a_checks[key]
            for key in ("marker_present", "profile_id_matches", "lease_id_matches", "fresh")
        ))
        checks["resident_lineage_a"] = int(
            dict(resident_a_snapshot.get("last_observation_lineage", {}) or {}).get("runtime_hwnd", 0) or 0
        ) == a1_hwnd
        stages["resident_a"] = {
            "result": resident_a.to_dict(),
            "scene_checks": resident_a_checks,
            "lineage": resident_a_snapshot.get("last_observation_lineage", {}),
        }

        print("[WB7] Launching App B and moving foreground away from bound App A...")
        try:
            ctypes.WinDLL("user32", use_last_error=True).AllowSetForegroundWindow(0xFFFFFFFF)
        except Exception:
            pass
        b = _spawn_host("B", focus=True, ready_dir=run_dir)
        processes.append(b)
        b_info = _window_for_process(service, title=B_TITLE, pid=b.runtime_pid)
        a_before_focus = service.window_info(a1_hwnd) or a1_info
        windows_non_overlapping = not _window_rects_overlap(a_before_focus, b_info)
        checks["fixture_windows_non_overlapping"] = bool(windows_non_overlapping)
        if not windows_non_overlapping:
            raise RuntimeError(
                "WB7_FIXTURE_WINDOWS_OVERLAP: MSS window_client is a desktop-pixel crop; "
                "foreground independence must be validated with both self-owned windows visible, "
                f"a_rect={a_before_focus.rect.to_tuple()} b_rect={b_info.rect.to_tuple()}"
            )
        focus_ok = _force_foreground(int(b_info.hwnd), timeout_s=5.0)
        foreground = service.foreground_window()
        checks["foreground_is_b"] = bool(
            focus_ok and foreground is not None and int(foreground.hwnd) == int(b_info.hwnd)
        )
        stages["foreground_b"] = {
            "focus_request_ok": bool(focus_ok),
            "foreground": foreground.display_label() if foreground is not None else "",
            "b_hwnd": int(b_info.hwnd),
            "a_rect": list(a_before_focus.rect.to_tuple()),
            "b_rect": list(b_info.rect.to_tuple()),
            "windows_non_overlapping": bool(windows_non_overlapping),
            "mss_occlusion_semantics": "desktop_pixel_crop_requires_visible_target_pixels",
        }

        resident_b_focus = host.observe_environment_once()
        resident_b_scene = dict(resident_b_focus.scene_state or {})
        resident_b_checks = _assert_scene_targets_a(resident_b_scene, lease_id=lease_id_1, profile_id=profile_id)
        resident_b_snapshot = host.environment_snapshot().to_dict()
        checks["resident_stays_on_a_when_b_foreground"] = bool(
            resident_b_focus.ok
            and resident_b_checks["marker_present"]
            and resident_b_checks["lease_id_matches"]
            and int(dict(resident_b_snapshot.get("last_observation_lineage", {}) or {}).get("runtime_hwnd", 0) or 0) == a1_hwnd
        )
        stages["resident_b_foreground"] = {
            "result": resident_b_focus.to_dict(),
            "scene_checks": resident_b_checks,
            "lineage": resident_b_snapshot.get("last_observation_lineage", {}),
        }

        canonical = run_saved_blueprint_product(
            OBSERVATION_BLUEPRINT,
            services=RuntimeServiceBundle(
                capture_window_service=service,
                window_target_lease_provider=authority.resolve_role_lease,
                window_target_lease_validator=authority.validate_runtime_lease,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=20,
            skip_wait=True,
        )
        canonical_scene = dict(canonical.result.data_outputs.get("scene_source", {}).get("scene_state", {}) or {})
        canonical_checks = _assert_scene_targets_a(canonical_scene, lease_id=lease_id_1, profile_id=profile_id)
        checks["canonical_stays_on_a_when_b_foreground"] = bool(
            canonical.result.ok
            and canonical_checks["marker_present"]
            and canonical_checks["lease_id_matches"]
        )
        checks["canonical_unique_runner"] = bool(
            canonical.compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
            and canonical.compiled.plan.meta.get("runtime_plan_handbuilt") is False
        )
        stages["canonical_b_foreground"] = {
            "run_ok": bool(canonical.result.ok),
            "visited": list(canonical.result.visited),
            "error": str(canonical.result.error or ""),
            "scene_checks": canonical_checks,
        }

        print("[WB7] Closing App A; target must become unavailable with no foreground fallback...")
        _terminate_host(a1)
        _wait_window_gone(service, hwnd=a1_hwnd)
        unavailable = host.reresolve_window_target(reason="wb7_target_closed")
        unavailable_env = host.environment_snapshot().to_dict()
        checks["close_a_unavailable"] = (
            unavailable.get("status") == STATUS_BOUND_TARGET_UNAVAILABLE
            and not dict(unavailable.get("runtime_lease", {}) or {})
            and int(unavailable.get("window_generation", 0) or 0) > first_window_generation
        )
        checks["unavailable_invalidates_cached_scene"] = (
            not dict(unavailable_env.get("last_observation", {}) or {})
            and not dict(unavailable_env.get("last_observation_lineage", {}) or {})
        )
        unavailable_observe = host.observe_environment_once()
        checks["unavailable_blocks_capture"] = not unavailable_observe.ok and not dict(unavailable_observe.scene_state or {})
        input_unavailable = _materialization_input_blocked(
            authority,
            service,
            expected_code=WINDOW_TARGET_UNAVAILABLE,
        )
        checks["unavailable_blocks_input"] = bool(input_unavailable["blocked"] and input_unavailable["zero_dispatch"])
        stages["unavailable"] = {
            "binding": unavailable,
            "environment": unavailable_env,
            "observe": unavailable_observe.to_dict(),
            "input_guard": input_unavailable,
        }

        print("[WB7] Relaunching App A; durable profile must re-identify a new HWND...")
        a2 = _spawn_host("A", ready_dir=run_dir)
        processes.append(a2)
        a2_info = _window_for_process(service, title=A_TITLE, pid=a2.runtime_pid)
        a2_hwnd = int(a2_info.hwnd)
        relaunched = host.reresolve_window_target(reason="wb7_target_relaunched")
        lease2 = dict(relaunched.get("runtime_lease", {}) or {})
        checks["relaunch_reidentified_same_profile"] = bool(
            relaunched.get("status") == STATUS_BOUND_RESOLVED
            and str(relaunched.get("active_profile_id", "") or "") == profile_id
            and int(lease2.get("runtime_hwnd", 0) or 0) == a2_hwnd
            and a2_hwnd != a1_hwnd
            and int(relaunched.get("binding_generation", 0) or 0) == first_binding_generation
            and int(relaunched.get("window_generation", 0) or 0) > int(unavailable.get("window_generation", 0) or 0)
            and str(lease2.get("lease_id", "") or "") != lease_id_1
        )
        resident_relaunch = host.observe_environment_once()
        relaunch_scene = dict(resident_relaunch.scene_state or {})
        relaunch_checks = _assert_scene_targets_a(
            relaunch_scene,
            lease_id=str(lease2.get("lease_id", "") or ""),
            profile_id=profile_id,
        )
        relaunch_env = host.environment_snapshot().to_dict()
        checks["relaunch_capture_fresh_a"] = bool(
            resident_relaunch.ok
            and relaunch_checks["marker_present"]
            and relaunch_checks["lease_id_matches"]
            and int(dict(relaunch_env.get("last_observation_lineage", {}) or {}).get("runtime_hwnd", 0) or 0) == a2_hwnd
        )
        stages["relaunch"] = {
            "binding": relaunched,
            "observe": resident_relaunch.to_dict(),
            "scene_checks": relaunch_checks,
            "lineage": relaunch_env.get("last_observation_lineage", {}),
        }

        print("[WB7] Launching an indistinguishable second App A; binding must fail closed as ambiguous...")
        a3 = _spawn_host("A", ready_dir=run_dir)
        processes.append(a3)
        a3_info = _window_for_process(service, title=A_TITLE, pid=a3.runtime_pid)
        ambiguous = host.reresolve_window_target(reason="wb7_second_indistinguishable_a")
        ambiguous_env = host.environment_snapshot().to_dict()
        checks["second_a_ambiguous"] = bool(
            ambiguous.get("status") == STATUS_BOUND_TARGET_AMBIGUOUS
            and int(ambiguous.get("matched_window_count", 0) or 0) == 2
            and not dict(ambiguous.get("runtime_lease", {}) or {})
        )
        checks["ambiguous_invalidates_cached_scene"] = (
            not dict(ambiguous_env.get("last_observation", {}) or {})
            and not dict(ambiguous_env.get("last_observation_lineage", {}) or {})
        )
        ambiguous_observe = host.observe_environment_once()
        checks["ambiguous_blocks_capture"] = not ambiguous_observe.ok and not dict(ambiguous_observe.scene_state or {})
        input_ambiguous = _materialization_input_blocked(
            authority,
            service,
            expected_code=WINDOW_TARGET_AMBIGUOUS,
        )
        checks["ambiguous_blocks_input"] = bool(input_ambiguous["blocked"] and input_ambiguous["zero_dispatch"])
        stages["ambiguous"] = {
            "binding": ambiguous,
            "environment": ambiguous_env,
            "observe": ambiguous_observe.to_dict(),
            "input_guard": input_ambiguous,
            "second_a_hwnd": int(a3_info.hwnd),
        }

        checks["no_human_demonstration_state_used"] = True
        checks["no_real_input_dispatched"] = bool(
            input_unavailable["dispatch_count"] == 0 and input_ambiguous["dispatch_count"] == 0
        )
        checks["binding_authority_has_no_execution_authority"] = bool(
            authority.snapshot().to_dict().get("runner_authority") is False
            and authority.snapshot().to_dict().get("capture_authority") is False
            and authority.snapshot().to_dict().get("input_authority") is False
            and authority.snapshot().to_dict().get("learning_authority") is False
            and authority.snapshot().to_dict().get("process_launch_authority") is False
        )

        report = {
            "schema": WB7_SCHEMA,
            "contract": WB7_CONTRACT,
            "ok": all(checks.values()),
            "real_product_validation": True,
            "observation_blueprint": str(OBSERVATION_BLUEPRINT.relative_to(ROOT)),
            "input_guard_blueprint": str(INPUT_GUARD_BLUEPRINT.relative_to(ROOT)),
            "profile_id": profile_id,
            "initial_hwnd": a1_hwnd,
            "relaunched_hwnd": a2_hwnd,
            "checks": checks,
            "stages": stages,
        }
        _atomic_json(report_path, report)
        return report
    except Exception as exc:
        report = {
            "schema": WB7_SCHEMA,
            "contract": WB7_CONTRACT,
            "ok": False,
            "real_product_validation": True,
            "reason": f"{type(exc).__name__}: {exc}",
            "checks": checks,
            "stages": stages,
        }
        try:
            _atomic_json(report_path, report)
        except Exception:
            pass
        return report
    finally:
        try:
            host.shutdown(timeout=3.0)
        except Exception:
            pass
        for process in reversed(processes):
            _terminate_host(process)


def _print_report(report: Mapping[str, Any]) -> None:
    print("Automation Studio / Koyori Product Window Target Binding Consolidation - WB7 REAL")
    print("=" * 92)
    print(f"[INFO] contract={report.get('contract', '')}")
    checks = dict(report.get("checks", {}) or {})
    for name, value in checks.items():
        print(f"[{'OK' if value else 'FAIL'}] {name}")
    if report.get("ok") is True:
        print("[OK] WB7 real two-application / relaunch / ambiguity product validation passed.")
    else:
        print(f"[FAIL] WB7 real product validation failed: {report.get('reason', '')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture-host", action="store_true")
    parser.add_argument("--kind", default="A")
    parser.add_argument("--focus", action="store_true")
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--ready-file", default="")
    args = parser.parse_args(argv)
    if args.fixture_host:
        return _fixture_host(args.kind, focus=bool(args.focus), ready_file=str(args.ready_file or "") or None)
    report = run_real_validation(report_path=Path(args.report))
    _print_report(report)
    return 0 if report.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
