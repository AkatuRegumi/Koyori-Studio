import gzip
import json
from time import monotonic

from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import ResidentLocalControlServer
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.run_reports import CANONICAL_RUN_EVIDENCE_JSON_GZ
from automation_studio.run_storage_settings import RUN_OUTPUT_DIR_ENV
from automation_studio.ui_qt.dialogs.home_run_history_dialog import HomeRunHistoryDialog
from tests.test_blueprint_debug_navigation import app
from tests.test_home_blueprint_review_and_capability_library_ui import drive_home


def _wait_for(predicate):
    until = monotonic() + 8
    while not predicate() and monotonic() < until:
        QTest.qWait(20)
    assert predicate()


def test_home_run_history_controls_resident_and_reads_archived_evidence(tmp_path, monkeypatch, app, drive_home):
    state_dir, drive = drive_home
    path = tmp_path / "trial.blueprint_v2.json"
    project = BlueprintV2Project("Live controls", "start", nodes=[
        BlueprintV2Node("start", "core.start"),
        BlueprintV2Node("wait", "core.wait", params={"seconds": 40}),
    ], edges=[BlueprintV2Edge("start_wait", "exec", "start", "success", "wait", "exec_in")])
    save_blueprint_v2(project, path)
    output = tmp_path / "evidence"
    monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, str(output))
    archive_dir = output / "canonical_runs" / "run_previous_host"
    archive_dir.mkdir(parents=True)
    archive = archive_dir / CANONICAL_RUN_EVIDENCE_JSON_GZ
    with gzip.open(archive, "wt", encoding="utf-8") as stream:
        json.dump({
            "schema": "canonical_run_evidence_v0_4",
            "run_id": archive_dir.name,
            "receipt": {
                "run_id": archive_dir.name, "project_name": "Previous host",
                "source_blueprint_path": str(path), "source_blueprint_sha256": "b" * 64,
                "run_state": "failed", "error": "Target resolution failed",
                "semantic_verification": {"state": "VERIFIED"},
                "execution_settings": {"real_input": True, "dry_run": False},
                "terminal_cleanup_receipt": {"cleanup_complete": True, "terminal_input_release_confirmed": True},
                "failure_provenance": {"node_id": "find_window", "node_op": "desktop_resolve_target",
                                       "node_error_code": "TARGET_NOT_FOUND", "node_detail": "C:/private/target.json"},
            },
            "result": {"run_id": archive_dir.name,
                       "run_finished_at": "2025-01-01T12:00:00.000+00:00", "run_elapsed_ms": 1234},
        }, stream)
    original = archive.read_bytes()
    host = ResidentApplicationHost()
    server = ResidentLocalControlServer(host, ResidentRequestInbox(host), state_dir=state_dir,
                                        request_process_stop=lambda _reason: None, started_at_ms=1)
    server.start()
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)

    def exercise(dialog):
        try:
            _wait_for(lambda: dialog.history.rowCount() == 1 and "当前无运行中任务" in dialog.active_runs.currentText())
            assert "历史归档 · 只读" in dialog.details.toPlainText()
            assert "1.234 秒" == dialog.history.item(0, 5).text()
            assert not dialog.review_run.isEnabled()
            dialog.open_evidence.click()
            assert opened == [archive_dir.as_posix()]
            dialog.copy_context.click()
            context = json.loads(app.clipboard().text())
            assert context["blueprint_file"] == path.name
            assert context["failure_provenance"] == {
                "node_id": "find_window", "node_op": "desktop_resolve_target",
                "node_error_code": "TARGET_NOT_FOUND", "node_detail": "[path redacted]",
            }
            assert "private" not in app.clipboard().text() and str(path.parent) not in app.clipboard().text()

            submitted = dialog.controller.submit_saved_blueprint(project_path=path)
            assert submitted["accepted"], submitted
            _wait_for(dialog.command_buttons["pause"].isEnabled)
            _wait_for(lambda: "wait" in dialog.active_runs.currentText())
            active = dialog.active_runs.currentData()["progress"]
            assert active["current_node"] == "wait" and active["estimated_remaining_ms"] is None
            dialog.command_buttons["pause"].click()
            _wait_for(dialog.command_buttons["resume"].isEnabled)
            dialog.command_buttons["resume"].click()
            _wait_for(dialog.command_buttons["pause"].isEnabled)
            dialog.command_buttons["stop"].click()
            _wait_for(lambda: dialog.history.rowCount() == 2 and not dialog.command_buttons["stop"].isEnabled())
            assert "本轮记录" in dialog.history.item(0, 1).text()
            assert dialog.history.item(0, 2).text() == "干跑"
            assert dialog.history.item(0, 3).text() == "已停止"
            assert dialog.history.currentRow() == 1  # The archived selection stays put as the live run appears.
            dialog.history.selectRow(0)
            assert not dialog.review_run.isEnabled()
            assert "终态清理  已确认" in dialog.details.toPlainText()
            assert archive.read_bytes() == original
        finally:
            dialog.reject()

    monkeypatch.setattr(HomeRunHistoryDialog, "exec", exercise)
    try:
        drive(lambda home: home.findChild(QPushButton, "KoyoriHomeRunHistoryButton").click())
    finally:
        server.close()
