from __future__ import annotations

"""Launch the LWX6 graduation inside a disposable normal-product workspace.

The session launcher owns only process/workspace lifecycle.  It starts the
ordinary detachable Desktop Shell with ordinary Resident autostart, pointed at
fresh relocatable roots through existing product configuration boundaries.  It
never performs learning, grounding, Blueprint review, verification, admission,
Runner or input work on Koyori's behalf.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.disposable_product_workspace import (  # noqa: E402
    DisposableProductWorkspace,
)
from automation_studio.koyori_desktop_shell import SHELL_LOCK_FILENAME  # noqa: E402
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController  # noqa: E402
from automation_studio.resident_product_process import default_resident_state_dir  # noqa: E402


SESSION_SCHEMA = "learning_workflow_ux_isolated_session_v0_1"
SESSION_CONTRACT = (
    "exam_owned_process_lifecycle_fresh_disposable_relocatable_normal_product_workspace_"
    "ordinary_desktop_shell_and_resident_same_services_durable_across_exam_restart_then_whole_workspace_cleanup_"
    "normal_user_repository_untouched_no_learning_grounding_review_verification_admission_runner_or_input_authority_v0_1"
)


def _python_executable(*, windowless: bool) -> Path:
    current = Path(sys.executable).resolve(strict=False)
    if os.name == "nt" and windowless:
        candidate = current.with_name("pythonw.exe")
        if candidate.is_file():
            return candidate
    return current


def _shell_lock_held(state_dir: Path) -> bool:
    try:
        from PySide6.QtCore import QLockFile
    except Exception as exc:  # pragma: no cover - environment gate
        raise RuntimeError(f"LWX6_PYSIDE6_REQUIRED_FOR_SHELL_LOCK_CHECK:{type(exc).__name__}:{exc}") from exc
    lock = QLockFile(str(state_dir / SHELL_LOCK_FILENAME))
    lock.setStaleLockTime(0)
    if lock.tryLock(50):
        lock.unlock()
        return False
    return True


def _launch_shell(project_root: Path, workspace: DisposableProductWorkspace, env: dict[str, str]) -> subprocess.Popen[Any]:
    command = [
        str(_python_executable(windowless=True)),
        "-m",
        "automation_studio.koyori_desktop_shell",
        "--project-root",
        str(project_root),
        "--state-dir",
        str(workspace.resident_state_dir),
    ]
    kwargs: dict[str, Any] = {"cwd": str(project_root), "env": env}
    if os.name == "nt":
        kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    return subprocess.Popen(command, **kwargs)


def _launch_normal_shell(project_root: Path, env: dict[str, str]) -> subprocess.Popen[Any]:
    command = [
        str(_python_executable(windowless=True)),
        "-m",
        "automation_studio.koyori_desktop_shell",
        "--project-root",
        str(project_root),
    ]
    kwargs: dict[str, Any] = {"cwd": str(project_root), "env": env}
    if os.name == "nt":
        kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    return subprocess.Popen(command, **kwargs)


def _wait_isolated_resident(project_root: Path, workspace: DisposableProductWorkspace, timeout_s: float = 15.0) -> int:
    controller = KoyoriDesktopShellController(
        project_root=project_root,
        state_dir=workspace.resident_state_dir,
        control_timeout_s=0.8,
        lifecycle_read_timeout_s=4.0,
    )
    deadline = time.monotonic() + max(1.0, float(timeout_s))
    last = None
    while time.monotonic() < deadline:
        try:
            last = controller.status()
            if last.connected and last.process_id > 0:
                return int(last.process_id)
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"LWX6_ISOLATED_RESIDENT_NOT_RUNNING:{last}")


def _stop_isolated_resident(project_root: Path, workspace: DisposableProductWorkspace) -> None:
    controller = KoyoriDesktopShellController(
        project_root=project_root,
        state_dir=workspace.resident_state_dir,
        control_timeout_s=0.8,
        lifecycle_read_timeout_s=4.0,
    )
    try:
        if controller.status().connected:
            controller.stop_resident(timeout_s=8.0, reason="lwx6_disposable_acceptance_session_cleanup")
    except Exception:
        pass


def _terminate_process(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3.0)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:
            pass


def _wait_shell_lock_released(state_dir: Path, *, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    while time.monotonic() < deadline:
        try:
            if not _shell_lock_held(state_dir):
                return True
        except Exception:
            pass
        time.sleep(0.1)
    try:
        return not _shell_lock_held(state_dir)
    except Exception:
        return False


def _cleanup_workspace_with_retry(
    workspace: DisposableProductWorkspace,
    *,
    attempts: int = 20,
    delay_s: float = 0.15,
) -> None:
    last_error: Exception | None = None
    for attempt in range(max(1, int(attempts))):
        try:
            workspace.cleanup()
            return
        except PermissionError as exc:
            last_error = exc
            if attempt + 1 < max(1, int(attempts)):
                time.sleep(max(0.02, float(delay_s)))
                continue
            raise
    if last_error is not None:
        raise last_error


def _run(project_root: Path) -> int:  # pragma: no cover - Windows interactive orchestration
    if os.name != "nt":
        print("[FAIL] LWX6 isolated normal-user session requires Windows.")
        return 2

    base_env = dict(os.environ)
    normal_state_dir = default_resident_state_dir(cwd=project_root)
    normal_controller = KoyoriDesktopShellController(
        project_root=project_root,
        state_dir=normal_state_dir,
        control_timeout_s=0.8,
        lifecycle_read_timeout_s=4.0,
    )
    normal_shell_was_running = _shell_lock_held(normal_state_dir)
    try:
        normal_resident_was_running = bool(normal_controller.status().connected)
    except Exception:
        normal_resident_was_running = False
    stamp = time.strftime("%Y%m%d-%H%M%S")
    session_dir = project_root / "runs" / "latest" / "learning_workflow_ux_isolated_session" / stamp
    session_dir.mkdir(parents=True, exist_ok=True)
    workspace = DisposableProductWorkspace.create(
        session_dir / "workspace",
        session_id=f"lwx6.acceptance.{stamp}",
    )
    env = workspace.environment(base_env)
    report_path = session_dir / "latest_report.json"
    report: dict[str, Any] = {
        "schema": SESSION_SCHEMA,
        "contract": SESSION_CONTRACT,
        "ok": False,
        "started_at_ms": int(time.time() * 1000),
        "workspace": workspace.manifest(),
        "normal_shell_was_running": normal_shell_was_running,
        "normal_resident_was_running": normal_resident_was_running,
        "normal_resident_paused_for_isolation": False,
        "workspace_cleanup_completed": False,
        "normal_shell_restored": False,
        "normal_resident_restored": False,
    }

    shell_guard = threading.Lock()
    shell_holder: list[subprocess.Popen[Any] | None] = [None]
    stop_monitor = threading.Event()

    def spawn_shell() -> subprocess.Popen[Any]:
        proc = _launch_shell(project_root, workspace, env)
        with shell_guard:
            shell_holder[0] = proc
        return proc

    def monitor_shell() -> None:
        while not stop_monitor.wait(0.4):
            with shell_guard:
                proc = shell_holder[0]
            if proc is None or proc.poll() is None:
                continue
            print("[SESSION] 隔离 Desktop Shell 已退出；正在用同一 disposable workspace 自动启动 fresh Shell/Resident...")
            try:
                spawn_shell()
                pid = _wait_isolated_resident(project_root, workspace, timeout_s=15.0)
                print(f"[SESSION] fresh isolated Resident online · pid={pid}")
            except Exception as exc:
                print(f"[SESSION WARN] isolated Shell/Resident 自动重启失败：{type(exc).__name__}: {exc}")
                return

    examiner_rc = 99
    monitor_thread: threading.Thread | None = None
    try:
        if normal_shell_was_running:
            print("[PREP] 为避免全局 Ctrl+Alt+Shift+F10 被两个 Shell 争抢，请先退出正常 Desktop Shell。")
            print("       用托盘菜单『退出外壳（Resident 保持运行）』即可；随后 launcher 会有序暂停正常 Resident。")
            while _shell_lock_held(normal_state_dir):
                input("[READY] 正常 Desktop Shell 已退出后按 Enter... ")
            report["normal_shell_closed_for_isolation"] = True
        try:
            current_normal_status = normal_controller.status()
            normal_resident_was_running = bool(normal_resident_was_running or current_normal_status.connected)
            report["normal_resident_was_running"] = normal_resident_was_running
        except Exception:
            current_normal_status = None
        if normal_resident_was_running and current_normal_status is not None and current_normal_status.connected:
            print("[PREP] 正在有序暂停正常 Resident，防止后台 Ambient/观察在考试期间写入正常学习库...")
            normal_controller.stop_resident(timeout_s=8.0, reason="lwx6_disposable_acceptance_isolation")
            report["normal_resident_paused_for_isolation"] = True
            print("[OK] normal Resident paused; normal durable data remains untouched.")

        print("\nAutomation Studio / Koyori — LWX6 Disposable Acceptance Session")
        print("=" * 116)
        print("[INFO] 本场使用 fresh disposable workspace；正常コヨリ的 Resident state / learned knowledge / library 不参与。")
        print("[INFO] 正常 Resident 在考试期间有序暂停，避免后台 Ambient/观察把考试 target 写进真实学习库；考试后按原状态恢复。")
        print("[INFO] 隔离考试数据仍是真实 durable 的，因此中途重启可验证 resume；考试结束后整个 workspace 删除。")
        print(f"[INFO] workspace={workspace.root}")
        spawn_shell()
        isolated_pid = _wait_isolated_resident(project_root, workspace, timeout_s=15.0)
        report["initial_isolated_resident_pid"] = isolated_pid
        print(f"[OK] isolated Koyori ready · Resident pid={isolated_pid}")
        print("[INFO] 请只操作刚刚启动的这一个隔离 Koyori 窗口。")
        print("[RESTART GATE NOTE] 考试要求 fresh Shell+Resident 时，请在隔离 Shell 托盘选择『停止 Resident 并退出』；session launcher 会自动重启同一 workspace。")

        monitor_thread = threading.Thread(target=monitor_shell, name="lwx6-isolated-shell-monitor", daemon=True)
        monitor_thread.start()

        examiner = project_root / "tools" / "learning_workflow_ux_graduation_exam.py"
        examiner_proc = subprocess.Popen(
            [str(_python_executable(windowless=False)), str(examiner), "--project-root", str(project_root)],
            cwd=str(project_root),
            env=env,
        )
        examiner_rc = int(examiner_proc.wait())
        report["examiner_exit_code"] = examiner_rc
        report["ok"] = examiner_rc == 0
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(f"[FAIL] {report['error']}")
        examiner_rc = 1
    finally:
        stop_monitor.set()
        if monitor_thread is not None:
            monitor_thread.join(timeout=2.0)
        _stop_isolated_resident(project_root, workspace)
        with shell_guard:
            current_shell = shell_holder[0]
        _terminate_process(current_shell)
        shell_lock_released = _wait_shell_lock_released(workspace.resident_state_dir, timeout_s=5.0)
        report["isolated_shell_lock_released_before_cleanup"] = bool(shell_lock_released)
        if not shell_lock_released:
            print("[CLEANUP WARN] isolated Desktop Shell lock did not release immediately; cleanup will retry boundedly.")
        try:
            _cleanup_workspace_with_retry(workspace)
            report["workspace_cleanup_completed"] = True
            print("[CLEANUP] disposable acceptance workspace deleted.")
        except Exception as exc:
            report["workspace_cleanup_error"] = f"{type(exc).__name__}: {exc}"
            print(f"[CLEANUP WARN] workspace cleanup incomplete: {type(exc).__name__}: {exc}")
        if normal_shell_was_running:
            try:
                if not _shell_lock_held(normal_state_dir):
                    _launch_normal_shell(project_root, base_env)
                    print("[RESTORE] normal Desktop Shell launch requested; it will reattach to the untouched normal data roots.")
                else:
                    print("[RESTORE] normal Desktop Shell is already running; no duplicate launch requested.")
                report["normal_shell_restored"] = True
            except Exception as exc:
                report["normal_shell_restore_error"] = f"{type(exc).__name__}: {exc}"
        if normal_resident_was_running:
            try:
                deadline = time.monotonic() + 8.0
                restored = normal_controller.status()
                while not restored.connected and time.monotonic() < deadline:
                    time.sleep(0.2)
                    restored = normal_controller.status()
                if not restored.connected:
                    restored = normal_controller.ensure_resident_running(timeout_s=8.0)
                report["normal_resident_restored"] = bool(restored.connected)
                print(f"[RESTORE] normal Resident restored · pid={restored.process_id}")
            except Exception as exc:
                report["normal_resident_restore_error"] = f"{type(exc).__name__}: {exc}"
        report["finished_at_ms"] = int(time.time() * 1000)
        report_path.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(f"[INFO] session report={report_path}")

    return examiner_rc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LWX6 disposable normal-product acceptance session launcher")
    parser.add_argument("--project-root", default=str(ROOT))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    return _run(Path(args.project_root).expanduser().resolve(strict=False))


if __name__ == "__main__":
    raise SystemExit(main())
