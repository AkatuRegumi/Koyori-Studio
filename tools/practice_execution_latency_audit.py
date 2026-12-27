"""Opt-in single Wait run through the existing product, never physical input.

This is latency evidence, not AP1 semantic/input acceptance. Startup and window
observation remain user operations on the normal product UI. No source/mode is
changed, no capture is requested and no task is retried by this collector.
"""
from pathlib import Path
import json
import os
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def write_wait(path):
    from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, save_blueprint_v2
    save_blueprint_v2(BlueprintV2Project(name="Execution latency diagnostic", entry_node="wait",
        nodes=[BlueprintV2Node("wait", "core.wait", params={"seconds": .1})]), path)


def check_diagnostic_resident(controller, expected, evidence):
    """Bind the opt-in measurement to one existing Resident, never enable it remotely."""
    from automation_studio.resident_local_control import CONTROL_BACKGROUND_WORK_DIAGNOSTICS
    current = controller.status()
    identity = {"process_id": current.process_id, "started_at_ms": current.started_at_ms}
    evidence.update(current_resident=identity, resident_connected=bool(current.connected))
    if not current.connected or identity != expected:
        raise RuntimeError("DIAGNOSTIC_RESIDENT_CHANGED")
    diagnostics = controller._request_result(CONTROL_BACKGROUND_WORK_DIAGNOSTICS, {})
    evidence.update(diagnostic_enabled=diagnostics.get("enabled") is True,
                    diagnostic_process_id=diagnostics.get("process_id"))
    if diagnostics.get("process_id") != identity["process_id"]:
        raise RuntimeError("DIAGNOSTIC_RESIDENT_CHANGED")
    if diagnostics.get("enabled") is not True:
        raise RuntimeError("DIAGNOSTIC_LEASE_NOT_ENABLED_OR_EXPIRED")


def project_report(run, diagnostics, started, finished):
    # Explicit allowlist: no Blueprint/user path, screenshot, title, chat,
    # credentials, raw InputResult or arbitrary exception text.
    labels = ("execution_prepare.", "resident_environment_context._close_runtime",
              "resident_environment_context._new_session", "resident_environment_context._observe_runtime")
    events = [{k: row[k] for k in ("source", "wake", "started_monotonic_ms", "elapsed_ms",
        "thread_cpu_ms", "thread_id", "main_thread", "failed") if k in row}
        for row in diagnostics.get("recent_events", [])
        if str(row.get("source", "")).startswith(labels) and started <= row.get("wake", 0) <= finished]
    return {"schema": "practice_execution_latency_diagnostic_v1", "run_id": run.get("run_id"),
        "state": run.get("lifecycle_state"), "diagnostic_enabled": diagnostics.get("enabled"),
        "physical_input_requested": False, "ap1_acceptance": "NOT_TESTED",
        "durations_are_inclusive_do_not_sum_nested_spans": True,
        "uncovered_work": "UNKNOWN", "dropped_events": diagnostics.get("dropped_events"),
        "model_shutdown_measured": any(e["source"] == "execution_prepare.observation.yolo_close" for e in events),
        "events": events, "trace": [{k: row[k] for k in
            ("sequence", "event", "observed_at", "phase", "state") if k in row}
            for row in run.get("run_trace", {}).get("entries", [])]}


def collect_once(controller, directory, *, expected_resident=None, evidence=None):
    from automation_studio.resident_local_control import CONTROL_HEALTH, CONTROL_BACKGROUND_WORK_DIAGNOSTICS
    health = controller._request_result(CONTROL_HEALTH, {})
    environment = controller.environment_snapshot()
    if health.get("host", {}).get("active_run_id") or health.get("practice_session", {}).get("background_thread_alive"):
        raise RuntimeError("EXISTING_TASK_ACTIVE")
    if environment.get("effective_mode") != "LOW_FREQUENCY" or not environment.get("observation_thread_alive"):
        raise RuntimeError("LIVE_CANVAS_LOW_FREQUENCY_REQUIRED")
    if expected_resident is not None:
        check_diagnostic_resident(controller, expected_resident, evidence if evidence is not None else {})
    if not controller._request_result(CONTROL_BACKGROUND_WORK_DIAGNOSTICS, {}).get("enabled"):
        raise RuntimeError("DIAGNOSTIC_LEASE_NOT_ENABLED_OR_EXPIRED")
    path = directory / "wait.blueprint_v2.json"
    write_wait(path)
    started = time.time()
    request_id = "latency-diagnostic-" + uuid.uuid4().hex
    if evidence is not None:
        evidence["wait_submission_attempted"] = True
        evidence.update(request_id=request_id, submission_started_at_ms=int(started * 1000))
    try:
        submitted = controller.submit_saved_blueprint(project_path=path, approved_real_input=False,
            request_id=request_id)
    except TimeoutError:
        # A timed-out response does not mean the accepted task failed. Preserve
        # identity for read-only reconciliation; never submit another task.
        raise RuntimeError("WAIT_SUBMISSION_RESPONSE_TIMEOUT_NO_RETRY") from None
    if not submitted.get("accepted"):
        raise RuntimeError("WAIT_SUBMISSION_REJECTED")
    run_id = submitted["run_id"]
    deadline = time.monotonic() + 10
    while True:
        snapshot = controller.run_snapshot(run_id=run_id)
        run = snapshot.get("run", snapshot)
        if run.get("lifecycle_state") in {"SUCCEEDED", "FAILED", "CANCELLED", "STOPPED", "TIMED_OUT"}:
            host = controller._request_result(CONTROL_HEALTH, {}).get("host", {})
            if not host.get("active_run_id") and host.get("last_terminal_run_id") == run_id:
                break
        if time.monotonic() >= deadline:
            raise RuntimeError("WAIT_TERMINAL_UNCONFIRMED_NO_RETRY")
        time.sleep(.05)
    diagnostics = controller._request_result(CONTROL_BACKGROUND_WORK_DIAGNOSTICS, {})
    if expected_resident is not None and diagnostics.get("process_id") != expected_resident["process_id"]:
        raise RuntimeError("DIAGNOSTIC_RESIDENT_CHANGED")
    report = project_report(run, diagnostics, started, time.time())
    report["host_terminal_handback_confirmed"] = True
    if expected_resident is not None:
        report["resident_identity"] = expected_resident
    (directory / "latency.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from tools.background_responsiveness_audit import write_request
    # This diagnostic deliberately measures synchronous observer teardown before
    # acceptance. Its response budget must cover that work; product UI defaults
    # and all SceneState/permission TTLs remain unchanged.
    controller = KoyoriDesktopShellController(project_root=ROOT, control_timeout_s=5.0)
    status = controller.status()
    if status.connected or status.process_state in {"RUNNING", "UNREACHABLE", "STARTING", "STOPPING"}:
        print("请正常退出当前 Koyori/Resident 后再运行；本工具不会重启或创建第二实例。")
        return 2
    directory = Path(tempfile.mkdtemp(prefix="koyori-execution-latency-"))
    previous = {k: os.environ.get(k) for k in ("KOYORI_BACKGROUND_DIAGNOSTICS", "KOYORI_BACKGROUND_DIAGNOSTICS_DIR")}
    evidence = {"schema": "practice_execution_latency_startup_v1", "stage": "BEFORE_STARTUP",
                "physical_input_requested": False, "wait_submission_attempted": False}
    try:
        input("按 Enter 启动现有正式 Koyori，启用十分钟有界耗时诊断；Ctrl+C 退出：")
        os.environ.update(KOYORI_BACKGROUND_DIAGNOSTICS="1", KOYORI_BACKGROUND_DIAGNOSTICS_DIR=str(directory))
        started = controller.ensure_resident_running()
        expected = {"process_id": started.process_id, "started_at_ms": started.started_at_ms}
        evidence.update(stage="STARTUP_LEASE_CHECK", expected_resident=expected)
        check_diagnostic_resident(controller, expected, evidence)
        (directory / "startup.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print("Resident 诊断已回读启用；进程：", started.process_id)
        controller._launch_module("automation_studio.koyori_desktop_shell", ["--no-autostart-resident"])
        print("请通过正常主界面打开 Gameplay、绑定测试窗口并开启 Live Canvas。不要启动 Player-1 或攻击。")
        print("使用刚打开的主界面；不要另开 Koyori 或重启 Resident。若必须重启，本次采集将安全退出。")
        input("只读画面正常后按 Enter：仅提交一次本工具生成的 Dry-run Wait，不请求键鼠输入：")
        evidence["stage"] = "BEFORE_WAIT"
        # An existing shell/restart must not silently replace the measured process.
        check_diagnostic_resident(controller, expected, evidence)
        evidence["stage"] = "WAIT_COLLECTION"
        report = collect_once(controller, directory, expected_resident=expected, evidence=evidence)
        print("Wait 终态：", report["state"], "；耗时样本：", len(report["events"]))
        print("这不是 AP1/真实输入通过证据。")
        return 0
    except KeyboardInterrupt:
        evidence["failure"] = "USER_INTERRUPTED"
        print("诊断采集停止；不会停止或取消任何产品任务。")
        return 2
    except Exception as exc:
        known = {"EXISTING_TASK_ACTIVE", "LIVE_CANVAS_LOW_FREQUENCY_REQUIRED",
            "DIAGNOSTIC_LEASE_NOT_ENABLED_OR_EXPIRED", "DIAGNOSTIC_RESIDENT_CHANGED",
            "WAIT_SUBMISSION_REJECTED", "WAIT_TERMINAL_UNCONFIRMED_NO_RETRY",
            "WAIT_SUBMISSION_RESPONSE_TIMEOUT_NO_RETRY"}
        evidence["failure"] = str(exc) if str(exc) in known else "DIAGNOSTIC_FAILED"
        evidence["error_type"] = type(exc).__name__
        print(evidence["failure"])
        return 2
    finally:
        if "failure" in evidence:
            try:
                (directory / "failure.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            except OSError:
                print("失败元数据未能写入；不影响产品任务。")
        try:
            write_request(directory, "STOP")
        finally:
            for k, value in previous.items():
                if value is None: os.environ.pop(k, None)
                else: os.environ[k] = value
            print("脱敏报告目录：", directory)


if __name__ == "__main__":
    raise SystemExit(main())
