"""Full Qt entry / fresh OS process evidence; only sensor and input I/O record.

Reuses S2's panel and accumulator. No fixture supplies a verdict or terminal.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from tests.test_s2_task_continuity import _task, _World, FAMILIES, isolated_product_data

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused", "integration_closure"), "area": "s2_qt_task_continuity",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _launch(folder, path, family, mode):
    return subprocess.Popen([sys.executable, "-m", "tests.test_s2_qt_task_continuity", str(folder),
        str(path), family, mode], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8")


def _fresh(folder, path, family, mode):
    process = _launch(folder, path, family, mode)
    try:
        stdout, stderr = process.communicate(timeout=65)
        assert process.returncode == 0, stderr[-10000:]
        result = json.loads(stdout.splitlines()[-1])
        assert "snapshot" in result, stderr[-10000:]
        return result
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def _runs(result, owner="Qt Canonical"):
    return next(source["runs"] for source in result["snapshot"]["sources"] if source["owner"] == owner)


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("mode", ["complete", "dirty", "unknown", "cancel", "stop"])
def test_normal_qt_entry_close_reopen_preserves_receipts_and_document_identity(tmp_path, family, mode):
    path = _task(tmp_path, family)
    first = _fresh(tmp_path, path, family, mode)
    run = _runs(first)[-1]
    assert len(first["actions"]) == (1 if mode in {"cancel", "stop"} else 2)
    assert len(run["verified_steps"]) == (2 if mode in {"complete", "dirty"} else 1)
    assert run["run"]["process_id"] == first["pid"]
    assert run["run"]["host_id"].startswith("qt-canonical:")
    assert run["run"]["terminal_input_release_confirmed"] and run["run"]["cleanup_complete"]
    assert not run["identity_blockers"]
    if mode == "dirty":
        assert run["run"]["task_source"]["dirty"]
        assert not Path(run["run"]["source_blueprint_path"]).exists()
        assert run["run"]["task_id"] == str(path.resolve())
    if mode == "unknown":
        assert len(run["unknown_steps"]) == 1
    if mode in {"cancel", "stop"}:
        assert run["run"]["canonical_receipt"]["run_state"] == ("cancelled" if mode == "cancel" else "stopped")
    second = _fresh(tmp_path, path, family, "inspect")
    assert second["pid"] != first["pid"]
    assert second["snapshot"]["startup_reconciliation"]["previous_host_epoch"] == first["snapshot"]["qt_host_epoch"]
    assert not second["snapshot"]["startup_reconciliation"]["previous_host_unclean"]
    restored = _runs(second)[-1]
    assert restored["run"] == run["run"]
    assert second["actions"] == first["actions"]
    assert "任务历史" in second["text"] and first["run_id"] in second["text"]
    assert "VERIFIED" in second["text"]
    if mode == "dirty":
        assert "BLUEPRINT_DOCUMENT_CHANGED" in restored["identity_blockers"]
    assert not second["snapshot"]["execution_authority"]


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("mode", ["between", "during_after"])
def test_qt_abrupt_os_exit_keeps_verified_steps_and_unknown_without_replay(tmp_path, family, mode):
    path = _task(tmp_path, family)
    process = _launch(tmp_path, path, family, mode)
    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            try:
                log = json.loads((tmp_path / "world.json").read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                log = {}
            if log.get("phase") == mode:
                break
            if process.poll() is not None:
                raise AssertionError(process.communicate()[1])
            time.sleep(.02)
        assert log.get("phase") == mode
        process.kill()
        process.wait(timeout=5)
        second = _fresh(tmp_path, path, family, "inspect")
        run = _runs(second)[-1]
        assert run["run"]["terminal_reason"] == "ABORTED_HOST_RESTART"
        assert len(run["verified_steps"]) == 1 and run["unknown_steps"]
        assert second["actions"] == log["actions"]
        assert len(log["actions"]) == (1 if mode == "between" else 2)
        assert run["run"]["process_id"] == log["pid"] != second["pid"]
        assert "UNKNOWN" in second["text"]
        if mode == "between":
            from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
            reviewed = load_blueprint_v2(path)
            reviewed.entry_node = "rules_source_second"
            save_blueprint_v2(reviewed, path)
            continued = _fresh(tmp_path, path, family, "continue")
            latest = _runs(continued)[-1]
            assert len(continued["actions"]) == 2
            assert len(latest["verified_steps"]) == 1
            assert latest["run"]["run_id"] != run["run"]["run_id"]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_qt_snapshot_repetition_version_drift_and_unsaved_boundary(tmp_path):
    path = _task(tmp_path, "panel_open")
    first = _fresh(tmp_path, path, "panel_open", "dirty_twice")
    runs = _runs(first)
    assert len(runs) == 2
    assert runs[0]["run"]["task_id"] == runs[1]["run"]["task_id"]
    assert runs[0]["run"]["source_blueprint_path"] != runs[1]["run"]["source_blueprint_path"]
    assert runs[0]["run"]["source_blueprint_sha256"] == runs[1]["run"]["source_blueprint_sha256"]
    assert not any(run["identity_blockers"] for run in runs)
    assert "GOAL_CHANGED" in first["drift"]["sources"][0]["runs"][-1]["identity_blockers"]
    unsaved = _fresh(tmp_path, path, "panel_open", "unsaved")
    source = _runs(unsaved)[-1]["run"]["task_source"]
    assert source["identity_scope"] == "UNSAVED_DOCUMENT_SESSION" and not source["document_path"]
    assert "未保存文档" in unsaved["text"]


@pytest.mark.parametrize("mode", ["start_failure", "write_failure", "compile_failure", "timeout"])
def test_qt_failure_and_timeout_are_durable_and_never_repeat_actions(tmp_path, mode):
    path = _task(tmp_path, "panel_open")
    result = _fresh(tmp_path, path, "panel_open", mode)
    run = _runs(result)[-1]
    assert len(result["actions"]) == (1 if mode in {"write_failure", "timeout"} else 0)
    assert run["run"]["terminal_input_release_confirmed"]
    assert not run["run"].get("canonical_receipt", {}).get("ok", False)
    if mode == "start_failure":
        assert "QT_WORKER_START_FAILED" in run["run"]["terminal_reason"]
    if mode == "write_failure":
        assert result["safety"]["quarantined"]


def test_live_qt_writer_is_not_reconciled_or_overwritten_by_another_process(tmp_path):
    path = _task(tmp_path, "panel_open")
    process = _launch(tmp_path, path, "panel_open", "hold")
    try:
        deadline = time.monotonic() + 45
        while not (tmp_path / "holding.json").exists() and time.monotonic() < deadline:
            assert process.poll() is None, process.communicate()[1]
            time.sleep(.02)
        assert (tmp_path / "holding.json").exists()
        before = (tmp_path / "resident" / "qt_run_journal.json").read_bytes()
        reader = _fresh(tmp_path, path, "panel_open", "busy")
        assert not reader["snapshot"]["qt_writer_owned"]
        assert (tmp_path / "resident" / "qt_run_journal.json").read_bytes() == before
        assert "APPLICATION_TASK_JOURNAL_BUSY" in reader["error"]
    finally:
        process.kill()
        process.wait(timeout=5)


def test_resident_and_qt_os_owners_have_separate_writers_and_one_read_only_view(tmp_path):
    path = _task(tmp_path, "scalar_increase")
    resident = _fresh(tmp_path, path, "scalar_increase", "resident")
    resident_file = tmp_path / "resident" / "resident_run_journal.json"
    before = resident_file.read_bytes()
    qt = _fresh(tmp_path, path, "scalar_increase", "complete")
    assert resident["pid"] != qt["pid"]
    assert resident_file.read_bytes() == before
    qt_runs, resident_runs = _runs(qt), _runs(qt, "Resident")
    assert len(qt_runs) == len(resident_runs) == 1
    assert qt_runs[0]["run"]["run_id"] != resident_runs[0]["run"]["run_id"]
    assert qt_runs[0]["run"]["process_id"] == qt["pid"]
    assert resident_runs[0]["run"]["process_id"] == resident["pid"]
    assert len(qt_runs[0]["verified_steps"]) == len(resident_runs[0]["verified_steps"]) == 2


def test_normal_canonical_factory_enables_qt_journal_in_selected_state_root(tmp_path, monkeypatch):
    import automation_studio.canonical_application_run_service as canonical
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "selected-resident"))
    owner = canonical._create_default_application_run_service()
    try:
        assert owner._task_journal.path == (tmp_path / "selected-resident" / "qt_run_journal.json").resolve()
        before = owner._task_journal.path.read_bytes()
        assert owner.task_continuity_snapshot()["qt_writer_owned"]
        assert owner._task_journal.path.read_bytes() == before  # Query itself is read-only.
    finally:
        owner.close_task_journal()


def test_qt_history_renders_causal_rejected_separately_from_unknown(tmp_path):
    path = _task(tmp_path, "panel_open")
    result = _fresh(tmp_path, path, "panel_open", "rejected")
    run = _runs(result)[-1]
    assert len(run["rejected_steps"]) == 1 and len(run["unknown_steps"]) == 1
    assert not run["verified_steps"]
    assert "REJECTED" in result["text"] and "UNKNOWN" in result["text"]


@pytest.mark.parametrize("initialization_fails", [False, True])
def test_qt_journal_lock_release_preserves_actual_resident_owner(tmp_path, monkeypatch, initialization_fails):
    from automation_studio.resident_product_process import ResidentSingleInstanceLock
    from automation_studio.resident_run_journal import ResidentRunJournalRepository
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
    resident = ResidentSingleInstanceLock(tmp_path / "koyori_resident.lock")
    assert resident.acquire()
    resident.write_owner({"process_id": os.getpid(), "started_at_ms": int(time.time() * 1000)})
    before = resident.owner_path.read_bytes()
    try:
        if initialization_fails:
            def fail(*_args, **_kwargs):
                raise OSError("recording journal initialization failure")
            monkeypatch.setattr(ResidentRunJournalRepository, "begin_host_epoch", fail)
            with pytest.raises(OSError, match="initialization failure"):
                CanonicalApplicationRunService(journal_path=tmp_path / "qt_run_journal.json")
        else:
            qt = CanonicalApplicationRunService(journal_path=tmp_path / "qt_run_journal.json")
            assert qt._task_journal_writer.owner_path != resident.owner_path
            qt.close_task_journal()
        assert resident.acquired
        assert resident.owner_path.read_bytes() == before
    finally:
        resident.release()


def test_actual_home_lifecycle_and_qt_restart_preserve_each_process_owner(tmp_path, monkeypatch):
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.resident_product_process import (request_resident_shutdown,
        wait_for_resident_stopped, RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S)
    from automation_studio.resident_environment_context import OBSERVATION_MODE_DISABLED
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
    state_dir = tmp_path / "resident"
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(state_dir))
    controller = KoyoriDesktopShellController(project_root=ROOT, state_dir=state_dir)
    launch = controller.resident_launch_command
    # Same normal Home lifecycle, with a bounded test-process lifetime.
    controller.resident_launch_command = lambda **kwargs: (*launch(**kwargs),
        "--observation-mode", OBSERVATION_MODE_DISABLED, "--lifetime-seconds", "40")
    writer = None
    try:
        first_resident = controller.ensure_resident_running(timeout_s=RESIDENT_COLD_START_TIMEOUT_S)
        assert first_resident.connected
        owner_path = state_dir / "koyori_resident.lock.owner.json"
        resident_bytes = owner_path.read_bytes()
        path = _task(tmp_path, "panel_open")
        first_qt = _fresh(tmp_path, path, "panel_open", "complete")
        assert owner_path.read_bytes() == resident_bytes
        assert controller.status().connected
        second_qt = _fresh(tmp_path, path, "panel_open", "inspect")
        assert first_qt["pid"] != second_qt["pid"]
        assert second_qt["snapshot"]["startup_reconciliation"]["previous_host_epoch"] == first_qt["snapshot"]["qt_host_epoch"]
        assert second_qt["snapshot"]["qt_host_epoch"] != first_qt["snapshot"]["qt_host_epoch"]
        assert _runs(first_qt)[0]["run"] == _runs(second_qt)[0]["run"]
        assert first_qt["actions"] == second_qt["actions"]
        assert owner_path.read_bytes() == resident_bytes

        writer = CanonicalApplicationRunService(journal_path=state_dir / "qt_run_journal.json")
        epoch = writer._task_host_epoch
        qt_bytes = writer._task_journal.path.read_bytes()
        assert writer._task_journal_writer.owner_path != owner_path
        stopped = controller.stop_resident(timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,
            reason="isolated_owner_namespace_regression")
        assert not stopped.connected and not owner_path.exists()
        assert writer._task_journal_writer.acquired
        assert writer._task_journal.path.read_bytes() == qt_bytes
        assert writer._task_journal.read()["current_host"]["host_epoch"] == epoch
        ticket = writer.reserve(CanonicalApplicationRunRequest(path, task_id=str(path.resolve())))
        assert writer.abort_reservation(ticket, reason="owner_namespace_write_check").terminalized
        assert writer._task_journal.read()["history"][-1]["run_id"] == ticket.run_id
        writer.close_task_journal()
        writer = None

        # STOPPED is published before the Python process finishes OS teardown.
        # Home keeps Start disabled while that exact process is still alive.
        deadline = time.monotonic() + 5
        while controller.status().process_alive is not False and time.monotonic() < deadline:
            time.sleep(.025)
        assert controller.status().process_alive is False
        restarted = controller.ensure_resident_running(timeout_s=RESIDENT_COLD_START_TIMEOUT_S)
        assert restarted.connected and restarted.process_id != first_resident.process_id
        (tmp_path / "owner-lifecycle-evidence.json").write_text(json.dumps({
            "level": "ISOLATED_WINDOWS_OS_PROCESSES_RECORDING_IO_NO_REAL_INPUT",
            "resident_before": first_resident.process_id, "resident_after": restarted.process_id,
            "qt_before": first_qt["pid"], "qt_after": second_qt["pid"],
            "qt_run_id": _runs(first_qt)[0]["run"]["run_id"],
            "resident_owner_bytes_unchanged_across_qt_restart": True,
            "qt_writable_after_resident_stop": True}), encoding="utf-8")
        assert not controller.stop_resident(timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,
            reason="isolated_owner_namespace_test_complete").connected
    finally:
        if writer is not None:
            writer.close_task_journal()
        request_resident_shutdown(state_dir)
        wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S)


def _child(folder, path, family, mode):
    from PySide6.QtCore import QSettings, QTimer, QThread
    from PySide6.QtWidgets import QApplication
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.game_control_profile import default_wasd_game_control_profile
    from automation_studio.semantic_action_executor import SemanticActionExecutor
    from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
    from automation_studio.strategy_memory_repository import DurableStrategyRepository
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    import automation_studio.canonical_application_run_service as canonical
    import automation_studio.ui_qt.main_window as qt

    folder, path = Path(folder), Path(path)
    os.environ.update(QT_QPA_PLATFORM="offscreen", AUTOMATION_STUDIO_DATA_ROOT=str(folder / "data"),
        AUTOMATION_STUDIO_RESIDENT_STATE_DIR=str(folder / "resident"),
        AUTOMATION_STUDIO_RUN_OUTPUT_DIR=str(folder / "ui-runs"))
    if mode == "resident":
        from automation_studio.resident_application_host import ResidentApplicationHost
        from tests.test_s2_task_continuity import _execute
        service = canonical.CanonicalApplicationRunService(
            strategy_memory_repository=DurableStrategyRepository(folder / "data" / "resident-memory.json"),
            post_p_environment_provider=lambda *_: {"schema": "desktop_operator_environment_v0_1",
                "environment_identity": "s2-recording", "windows": [], "bindings": [], "resources": []})
        host = ResidentApplicationHost(application_service=service,
            journal_path=folder / "resident" / "resident_run_journal.json",
            unresolved_work_path=folder / "data" / "unresolved.json",
            window_target_profile_path=folder / "data" / "target.json")
        result = _execute(folder, path, family, host=host, task_id=str(path.resolve()))
        result["snapshot"] = {"sources": [{"owner": "Resident", **result["continuity"]}]}
        print(json.dumps(result), flush=True)
        return
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(folder / "settings"))
    qt.ModularShellWindow._setup_global_runtime_hotkeys = lambda self: None
    app = QApplication([])
    gate = threading.Event()
    control_boundary = threading.Event()
    class World(_World):
        def observe(self, phase="", **kwargs):
            if mode in {"cancel", "stop", "timeout"} and self.actions and phase == "":
                self._log("between")
                control_boundary.set()
                gate.wait(timeout=4)
            return super().observe(phase=phase, **kwargs)
    world_mode = mode if mode in {"unknown", "between", "during_after", "continue", "rejected"} else "complete"
    class RecordingApplication(canonical.CanonicalApplicationRunService):
        def execute(self, ticket, **kwargs):
            profile = default_wasd_game_control_profile()
            driver = SemanticInputDriver(profile=profile, owner="qt-s2-recording", real_input=False,
                sleep_fn=lambda _: None, after_pulse=world.pulse)
            executor = SemanticActionExecutor(profile=profile, input_sink=driver,
                scene_state_provider=world.observe, sleep_fn=lambda _: None)
            return super().execute(ticket, services=RuntimeServiceBundle(scene_state_provider=world.observe,
                goal_dispatch_executor=executor), **kwargs)
    owner = RecordingApplication(journal_path=folder / "resident" / "qt_run_journal.json",
        strategy_memory_repository=DurableStrategyRepository(folder / "data" / "memory.json"),
        post_p_environment_provider=lambda *_: {"schema": "desktop_operator_environment_v0_1",
            "environment_identity": "s2-recording", "windows": [], "bindings": [], "resources": []})
    canonical._DEFAULT_APPLICATION_RUN_SERVICE = owner
    window = qt.ModularShellWindow(project_path=str(path))
    window._confirm_close_document = lambda *_: True
    window._confirm_close_workspace_document = lambda *_: True
    world = World(folder, family, world_mode)
    if mode in {"dirty", "dirty_twice"}:
        window.project.name += " edited in Qt"
        window.active_document.dirty = True
    if mode == "unsaved":
        window.active_document.project_path = None
        window.active_document.dirty = True
    if mode == "compile_failure":
        window.project.nodes[0].spec = "missing.s2.test.spec"
        window.active_document.dirty = True
    if mode == "timeout":
        window.project.settings["run_timeout_ms"] = 2000
        window.active_document.dirty = True
    if mode == "start_failure":
        class FailedThread(QThread):
            def start(self, *args, **kwargs):
                raise RuntimeError("recording thread start refusal")
        qt.QThread = FailedThread
    if mode == "write_failure":
        original = owner._task_journal.record_execution_evidence
        def fail(*, host_epoch, evidence):
            if evidence["event"] == "active_goal_dispatch_resolved":
                raise OSError("recording journal disk refusal")
            return original(host_epoch=host_epoch, evidence=evidence)
        owner._task_journal.record_execution_evidence = fail
    result, iterations = {}, 0
    started = time.monotonic()
    def finish():
        window.refresh_task_continuity()
        identity = window._task_continuity_identity()
        saved = bool(identity["task_source"]["document_path"])
        from automation_studio.resident_run_journal import blueprint_document_sha256
        snapshot = owner.task_continuity_snapshot(task_id=identity["task_id"] if saved else "",
            document_sha256=blueprint_document_sha256(window.project) if saved else "")
        result.update(pid=os.getpid(), snapshot=snapshot, actions=world.actions if mode != "inspect" else
            json.loads((folder / "world.json").read_text())["actions"], text=window.runtime_debug.task_continuity_text.toPlainText(),
            safety=owner.application_safety_snapshot(), error=window.runtime_debug.error_text.toPlainText())
        runs = snapshot["sources"][0]["runs"]
        result["run_id"] = runs[-1]["run"]["run_id"] if runs else ""
        result["drift"] = owner.task_continuity_snapshot(task_id=identity["task_id"], goal_revision="changed-goal-version")
        if mode == "hold":
            (folder / "holding.json").write_text(json.dumps({"pid": os.getpid()}))
            return
        window.close()
        app.quit()
    def poll():
        nonlocal world, iterations
        if mode in {"cancel", "stop", "timeout"} and control_boundary.is_set() and not gate.is_set():
            if mode != "timeout":
                window._invoke_runtime_worker_control("request_cancel" if mode == "cancel" else "request_stop")
                gate.set()
            elif time.monotonic() - started > 3:
                gate.set()
        if not window._runtime_worker_is_running():
            if mode == "dirty_twice" and iterations == 0:
                iterations += 1
                world = World(folder, family, "complete")
                window._start_runtime_worker(label="Qt second run", self_check=False, skip_wait=True)
                return
            timer.stop()
            finish()
    window.show()
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(poll)
    if mode == "inspect":
        QTimer.singleShot(0, finish)
    elif mode == "complete":
        assert not window.runtime_command_island.live_test_enabled()
        QTimer.singleShot(0, lambda: window.runtime_debug.run_requested.emit() if family == "panel_open"
            else window._handle_global_runtime_hotkey("runtime.run"))
        timer.start()
    else:
        QTimer.singleShot(0, lambda: window._start_runtime_worker(label="Qt normal run", self_check=False, skip_wait=True))
        timer.start()
    QTimer.singleShot(55000, app.quit)
    app.exec()
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    _child(*sys.argv[1:5])
