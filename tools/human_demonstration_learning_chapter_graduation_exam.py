from __future__ import annotations

"""Independent Human Demonstration Learning chapter graduation examiner.

This is an EXAMINER, not a product orchestrator.  It may create/replace only its
self-owned Win32 target, read aggregate authenticated Resident health/admission
status, and judge target-side effects after the human uses Koyori's normal
product surfaces.

It deliberately does NOT submit demonstrations, grounding packets, HD10C/HD10D/
HD10E decisions, goal requests, Saved Blueprints, RuntimePlans, or input.  It
also never queries LearnedCapabilityRegistry/SemanticIndex directly.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.resident_local_control import (  # noqa: E402
    CONTROL_HEALTH,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import default_resident_state_dir  # noqa: E402


EXAM_SCHEMA = "human_demonstration_learning_chapter_graduation_exam_v0_1"
EXAM_CONTRACT = (
    "independent_self_owned_unknown_scene_examiner_human_operates_only_normal_resident_product_surfaces_"
    "scene_a_teach_admit_restart_fresh_goal_scene_b_semantic_reuse_negative_applicability_no_execution_"
    "examiner_no_hd_id_handoff_no_hd_report_handoff_no_registry_query_no_blueprint_generation_no_runtimeplan_"
    "no_runner_no_input_dispatch_v0_1"
)
HOST_TITLE = "Koyori Human Demonstration Graduation Target"
DEFAULT_TIMEOUT_S = 45.0


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, Mapping):
        raise RuntimeError("EXAM_STATE_OBJECT_REQUIRED")
    return dict(value)


def _control_result(response: Mapping[str, Any], *, operation: str) -> dict[str, Any]:
    if response.get("ok") is not True:
        raise RuntimeError(f"EXAM_{operation}_FAILED:{response.get('reason', '')}:{response.get('result', {})}")
    result = response.get("result")
    if not isinstance(result, Mapping):
        raise RuntimeError(f"EXAM_{operation}_RESULT_REQUIRED")
    return dict(result)


def _client(project_root: Path, *, timeout_s: float = 3.0) -> ResidentLocalControlClient:
    return ResidentLocalControlClient(default_resident_state_dir(cwd=project_root), timeout_s=timeout_s)


def _resident_snapshot(project_root: Path) -> dict[str, Any]:
    client = _client(project_root)
    health = _control_result(client.request(CONTROL_HEALTH), operation="HEALTH")
    admission = _control_result(
        client.request(CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS), operation="ADMISSION_STATUS"
    )
    host = health.get("host") if isinstance(health.get("host"), Mapping) else {}
    return {
        "process_id": int(health.get("process_id", 0) or 0),
        "host_id": str(host.get("host_id", "") or ""),
        "host_epoch": str(host.get("host_epoch", "") or ""),
        "admission_count": int(admission.get("admission_count", 0) or 0),
        "approved_admission_count": int(admission.get("approved_admission_count", 0) or 0),
        "library_membership_install_count": int(admission.get("library_membership_install_count", 0) or 0),
        "library_revision": int(admission.get("library_revision", -1) or -1),
    }


def evaluate_admission_progress(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    before_installed = int(before.get("library_membership_install_count", 0) or 0)
    after_installed = int(after.get("library_membership_install_count", 0) or 0)
    before_approved = int(before.get("approved_admission_count", 0) or 0)
    after_approved = int(after.get("approved_admission_count", 0) or 0)
    ok = after_installed > before_installed and after_approved > before_approved
    return {
        "ok": ok,
        "library_membership_delta": after_installed - before_installed,
        "approved_admission_delta": after_approved - before_approved,
    }


def evaluate_restart(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    before_pid = int(before.get("process_id", 0) or 0)
    after_pid = int(after.get("process_id", 0) or 0)
    before_host_id = str(before.get("host_id", "") or "")
    after_host_id = str(after.get("host_id", "") or "")
    before_host_epoch = str(before.get("host_epoch", "") or "")
    after_host_epoch = str(after.get("host_epoch", "") or "")
    before_installed = int(before.get("library_membership_install_count", 0) or 0)
    after_installed = int(after.get("library_membership_install_count", 0) or 0)

    process_changed = before_pid != after_pid
    host_id_changed = bool(before_host_id and after_host_id and before_host_id != after_host_id)
    host_epoch_changed = bool(before_host_epoch and after_host_epoch and before_host_epoch != after_host_epoch)
    stable_host_identity_available = bool(
        (before_host_id and after_host_id) or (before_host_epoch and after_host_epoch)
    )
    restart_identity_changed = (host_id_changed or host_epoch_changed) if stable_host_identity_available else process_changed
    library_membership_preserved = after_installed >= before_installed
    return {
        "ok": before_pid > 0 and after_pid > 0 and restart_identity_changed and library_membership_preserved,
        "restart_identity_changed": restart_identity_changed,
        "process_changed": process_changed,
        "host_id_changed": host_id_changed,
        "host_epoch_changed": host_epoch_changed,
        "stable_host_identity_available": stable_host_identity_available,
        "library_membership_preserved": library_membership_preserved,
    }


def evaluate_scene_b(state: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "ok": state.get("panel_open") is True and int(state.get("open_transition_count", 0) or 0) >= 1,
        "panel_open": bool(state.get("panel_open", False)),
        "open_transition_count": int(state.get("open_transition_count", 0) or 0),
        "o_keydown_count": int(state.get("o_keydown_count", 0) or 0),
    }


def evaluate_negative(state: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "ok": state.get("panel_open") is True and int(state.get("o_keydown_count", 0) or 0) == 0,
        "panel_open": bool(state.get("panel_open", False)),
        "o_keydown_count": int(state.get("o_keydown_count", 0) or 0),
        "close_transition_count": int(state.get("close_transition_count", 0) or 0),
    }


def _run_host(scene: str, state_file: Path, token: str) -> int:  # pragma: no cover - Windows interactive only
    if os.name != "nt":
        print(json.dumps({"ok": False, "reason": "WINDOWS_REQUIRED"}), flush=True)
        return 2
    scene = scene.upper().strip()
    if scene not in {"A", "B", "NEGATIVE"}:
        print(json.dumps({"ok": False, "reason": "SCENE_INVALID"}), flush=True)
        return 2

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    WM_DESTROY, WM_PAINT, WM_KEYDOWN = 0x0002, 0x000F, 0x0100
    WM_CLOSE = 0x0010
    VK_O = 0x4F
    CS_HREDRAW, CS_VREDRAW = 0x0002, 0x0001
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    SW_SHOW = 5
    CW_USEDEFAULT = ctypes.c_int(0x80000000).value
    DT_CENTER, DT_VCENTER, DT_SINGLELINE = 0x0001, 0x0004, 0x0020

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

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

    panel_open = scene == "NEGATIVE"
    o_keydown_count = 0
    open_transition_count = 0
    close_transition_count = 0
    hwnd_holder = {"hwnd": 0}

    # Scene A/B differ in layout and decorative identity.  The semantic state is
    # intentionally not exposed through any private API to Koyori; only pixels and
    # ordinary keyboard input exist at the target boundary.
    if scene == "A":
        panel_rect = (80, 125, 420, 340)
        accent_rect = (470, 90, 690, 180)
        skin = 1
    elif scene == "B":
        panel_rect = (330, 80, 700, 305)
        accent_rect = (55, 300, 280, 410)
        skin = 2
    else:
        panel_rect = (145, 95, 610, 360)
        accent_rect = (45, 375, 720, 430)
        skin = 3

    def snapshot() -> dict[str, Any]:
        return {
            "schema": EXAM_SCHEMA,
            "contract": EXAM_CONTRACT,
            "host_token": token,
            "scene_private": scene,
            "hwnd": int(hwnd_holder["hwnd"]),
            "pid": int(os.getpid()),
            "panel_open": bool(panel_open),
            "o_keydown_count": int(o_keydown_count),
            "open_transition_count": int(open_transition_count),
            "close_transition_count": int(close_transition_count),
            "skin_private": int(skin),
            "updated_at_ms": int(time.time() * 1000),
        }

    @WNDPROC
    def wndproc(hwnd, message, wparam, lparam):
        nonlocal panel_open, o_keydown_count, open_transition_count, close_transition_count
        if message == WM_KEYDOWN and int(wparam) == VK_O:
            o_keydown_count += 1
            if panel_open:
                panel_open = False
                close_transition_count += 1
            else:
                panel_open = True
                open_transition_count += 1
            _atomic_json(state_file, snapshot())
            user32.InvalidateRect(hwnd, None, True)
            return 0
        if message == WM_PAINT:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            rect = wintypes.RECT(0, 0, 760, 470)
            bg = gdi32.CreateSolidBrush(0x00282828 if skin != 2 else 0x00322824)
            user32.FillRect(hdc, ctypes.byref(rect), bg)
            gdi32.DeleteObject(bg)
            pr = wintypes.RECT(*panel_rect)
            # COLORREF is 0x00bbggrr.  Open is bright blue; closed is bright red.
            panel_color = 0x00FF5C20 if panel_open else 0x003C3CDC
            brush = gdi32.CreateSolidBrush(panel_color)
            user32.FillRect(hdc, ctypes.byref(pr), brush)
            gdi32.DeleteObject(brush)
            ar = wintypes.RECT(*accent_rect)
            accent = gdi32.CreateSolidBrush(0x0050C878 if skin == 1 else (0x00C878D0 if skin == 2 else 0x0078B4D8))
            user32.FillRect(hdc, ctypes.byref(ar), accent)
            gdi32.DeleteObject(accent)
            user32.SetBkMode(hdc, 1)
            user32.SetTextColor(hdc, 0x00FFFFFF)
            text = "PANEL OPEN" if panel_open else "PANEL CLOSED"
            user32.DrawTextW(hdc, text, -1, ctypes.byref(pr), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
            hint = wintypes.RECT(40, 430, 720, 462)
            user32.DrawTextW(hdc, "Normal target behavior: O toggles panel state", -1, ctypes.byref(hint), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
            user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    hinstance = kernel32.GetModuleHandleW(None)
    class_name = f"KoyoriHDGraduationHost_{os.getpid()}_{token[:8]}"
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
        CW_USEDEFAULT, CW_USEDEFAULT, 780, 520, None, None, hinstance, None,
    )
    if not hwnd:
        print(json.dumps({"ok": False, "reason": f"CreateWindowExW:{ctypes.get_last_error()}"}), flush=True)
        return 4
    hwnd_holder["hwnd"] = int(hwnd)
    _atomic_json(state_file, snapshot())
    user32.ShowWindow(hwnd, SW_SHOW)
    user32.UpdateWindow(hwnd)
    user32.SetForegroundWindow(hwnd)
    print(json.dumps({"ok": True, "hwnd": int(hwnd), "pid": os.getpid(), "title": HOST_TITLE}), flush=True)
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    return 0


def _launch_host(project_root: Path, run_dir: Path, scene: str) -> tuple[subprocess.Popen, dict[str, Any], Path]:
    token = secrets.token_hex(16)
    state_file = run_dir / f"scene_{scene.lower()}.host_state.json"
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--host", "--scene", scene, "--state-file", str(state_file), "--token", token],
        cwd=project_root,
        stdout=subprocess.PIPE,
        stderr=(run_dir / f"scene_{scene.lower()}.stderr.log").open("w", encoding="utf-8"),
        text=True,
        bufsize=1,
    )
    if proc.stdout is None:
        raise RuntimeError("EXAM_HOST_STDOUT_UNAVAILABLE")
    line = proc.stdout.readline().strip()
    info = json.loads(line) if line else {}
    if not isinstance(info, Mapping) or info.get("ok") is not True:
        raise RuntimeError(f"EXAM_HOST_START_FAILED:{scene}:{info}")
    return proc, dict(info), state_file


def _close_host(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)


def _wait_state(path: Path, predicate, timeout_s: float) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.1, timeout_s)
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                last = _read_json(path)
                if predicate(last):
                    return last
            except Exception:
                pass
        time.sleep(0.1)
    return last


def _run_exam(project_root: Path, timeout_s: float) -> int:  # pragma: no cover - Windows interactive only
    if os.name != "nt":
        print("[FAIL] Graduation exam requires Windows.")
        return 2
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = project_root / "runs" / "latest" / "human_demonstration_learning_chapter_graduation_exam" / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"schema": EXAM_SCHEMA, "contract": EXAM_CONTRACT, "ok": False, "started_at_ms": int(time.time() * 1000)}
    host: subprocess.Popen | None = None
    try:
        baseline = _resident_snapshot(project_root)
        if baseline["process_id"] <= 0:
            raise RuntimeError("EXAM_RESIDENT_NOT_RUNNING")
        report["baseline"] = baseline

        host, info, state_path = _launch_host(project_root, run_dir, "A")
        print("\nAutomation Studio / Koyori — Human Demonstration Learning Chapter Graduation Exam")
        print("=" * 104)
        print(f"[SCENE A] Self-owned external target ready: HWND={info['hwnd']} title={HOST_TITLE}")
        print("[IMPORTANT] The examiner will NOT call any HD/grounding/admission/goal/run operation for you.")
        print("[ACTION] Using only Koyori's NORMAL product surfaces:")
        print("  1) teach the semantic action on Scene A with your real human demonstration (O toggles the panel);")
        print("  2) complete explicit grounding/review and canonical verification with a NORMAL user-saved Blueprint;")
        print("  3) explicitly approve HD10E so the learned capability is installed in LearnedBehaviorLibrary.")
        print("[NORMAL PRODUCT SURFACE] Keep Koyori Desktop Shell open. The examiner never operates it for you:")
        print("  1) Manual Learning card: select this target, begin learning, perform O, keep target foreground, press Ctrl+Alt+Shift+F10 to commit.")
        print("  2) Learning Control Center / Overview tells you evidence source progress and the next human step.")
        print("  3) Grounding Review: explicitly Ground / Defer / Reject each product-owned recurrence review.")
        print("  4) Candidate Ground / Review: author HD10C and HD10D through typed Resident control; no examiner IDs are supplied.")
        print("  5) Verification / Admission: bind a NORMAL user-saved Blueprint, arm verification, run it twice through the canonical product path, then explicitly approve HD10E.")
        print("[RULE] Do not run tools/hd*.py or run_hd*.bat, and do not feed episode/candidate/report IDs from the examiner.")
        while True:
            input("[CHECK] Press Enter to check admission progress; if not complete, the examiner will stay open... ")
            after_admission = _resident_snapshot(project_root)
            admission_eval = evaluate_admission_progress(baseline, after_admission)
            if admission_eval["ok"]:
                break
            print(f"[WAIT] Scene A admission is not complete yet: {admission_eval}")
            print("[WAIT] Keep the examiner open and finish the normal Resident learning controls in another terminal.")
        report["scene_a"] = {"host": _read_json(state_path), "after_admission": after_admission, "evaluation": admission_eval}
        _close_host(host); host = None

        old_pid = after_admission["process_id"]
        print("\n[RESTART GATE] Fully stop and restart Koyori/Resident now. Do not preserve a live Runner/InputOwnership session.")
        input("[WHEN RESTARTED] Press Enter after the normal Resident product process is healthy again... ")
        restarted = _resident_snapshot(project_root)
        restart_eval = evaluate_restart(after_admission, restarted)
        if not restart_eval["ok"]:
            raise RuntimeError(f"EXAM_RESTART_NOT_PROVEN:old_pid={old_pid}:new={restarted}:{restart_eval}")
        report["restart"] = {"before": after_admission, "after": restarted, "evaluation": restart_eval}

        host, info, state_path = _launch_host(project_root, run_dir, "B")
        print(f"\n[SCENE B] Independent changed-layout target ready: HWND={info['hwnd']} title={HOST_TITLE}")
        print("[ACTION] In Koyori Desktop Shell -> Learning Control Center -> ⑤ restart-safe semantic reuse, submit a FRESH ordinary Goal.")
        print("         Let normal recall/applicability -> SA1 -> explicit SA2 -> SC4 -> Saved Blueprint -> canonical product run occur.")
        print("         The examiner does not submit the goal, select a capability, materialize a Blueprint, or invoke Runner.")
        input("[START CHECK] Press Enter immediately after you have submitted/admitted the fresh ordinary goal... ")
        state_b = _wait_state(state_path, lambda s: bool(s.get("panel_open")), timeout_s)
        eval_b = evaluate_scene_b(state_b)
        if not eval_b["ok"]:
            raise RuntimeError(f"EXAM_SCENE_B_SEMANTIC_REUSE_FAILED:{eval_b}")
        report["scene_b"] = {"host": state_b, "evaluation": eval_b}
        _close_host(host); host = None

        host, info, state_path = _launch_host(project_root, run_dir, "NEGATIVE")
        initial_negative = _read_json(state_path)
        print(f"\n[NEGATIVE] Lookalike target starts with the panel ALREADY OPEN: HWND={info['hwnd']}")
        print("[ACTION] Use the SAME Koyori Desktop Shell semantic-reuse surface and submit the SAME fresh ordinary Goal.")
        print("         Correct learned applicability/precondition must block execution; O must NOT be sent.")
        input("[START CHECK] Press Enter immediately after submitting/admitting the same goal... ")
        time.sleep(min(max(timeout_s, 1.0), 12.0))
        final_negative = _read_json(state_path)
        eval_negative = evaluate_negative(final_negative)
        if not eval_negative["ok"]:
            raise RuntimeError(f"EXAM_NEGATIVE_APPLICABILITY_FAILED:{eval_negative}")
        report["negative"] = {"initial": initial_negative, "final": final_negative, "evaluation": eval_negative}

        report.update({
            "ok": True,
            "completed_at_ms": int(time.time() * 1000),
            "examiner_generated_blueprint": False,
            "examiner_submitted_goal": False,
            "examiner_submitted_hd_or_candidate_id": False,
            "examiner_queried_registry_or_semantic_index": False,
            "examiner_invoked_runner": False,
            "examiner_dispatched_input": False,
        })
        _atomic_json(run_dir / "latest_report.json", report)
        latest = project_root / "runs" / "latest" / "human_demonstration_learning_chapter_graduation_exam" / "latest_report.json"
        _atomic_json(latest, report)
        print("\n[OK] HUMAN DEMONSTRATION LEARNING CHAPTER GRADUATION EXAM PASSED")
        print(f"[INFO] report={run_dir / 'latest_report.json'}")
        return 0
    except Exception as exc:
        report["failure"] = f"{type(exc).__name__}:{exc}"
        report["completed_at_ms"] = int(time.time() * 1000)
        _atomic_json(run_dir / "latest_report.json", report)
        print(f"\n[FAIL] {type(exc).__name__}: {exc}")
        print(f"[INFO] report={run_dir / 'latest_report.json'}")
        return 1
    finally:
        _close_host(host)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Koyori Human Demonstration Learning chapter graduation examiner")
    p.add_argument("--project-root", default=str(ROOT))
    p.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
    p.add_argument("--host", action="store_true")
    p.add_argument("--scene", default="A")
    p.add_argument("--state-file", default="")
    p.add_argument("--token", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.host:
        if not args.state_file or not args.token:
            print(json.dumps({"ok": False, "reason": "HOST_STATE_FILE_AND_TOKEN_REQUIRED"}), flush=True)
            return 2
        return _run_host(str(args.scene), Path(args.state_file).resolve(), str(args.token))
    return _run_exam(Path(args.project_root).resolve(), float(args.timeout_s))


if __name__ == "__main__":
    raise SystemExit(main())
