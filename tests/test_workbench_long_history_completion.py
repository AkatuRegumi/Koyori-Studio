"""Long-history Qt projections and existing Worker completion; isolated I/O only."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

REGRESSION_META = {"tiers": ("focused",), "area": "workbench_long_history_completion",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "resident"))
    from PySide6.QtWidgets import QApplication
    application = QApplication.instance() or QApplication([])
    yield application
    application.processEvents()


@pytest.mark.parametrize("count", [2000, 16000, 30000])
def test_nested_preview_is_bounded_without_mutating_evidence(app, count):
    from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel
    history = [{"index": i, "detail": "observation" * 1000} for i in range(count)]
    receipt = {"run_id": "display-only", "terminal_cleanup_receipt": {
        "cleanup_complete": True, "terminal_input_release_confirmed": True}}
    payload = {"service_diagnostics": {"input": {"history": history}}, "receipt": receipt}
    text = RuntimeDebugPanel._format_json_preview(payload, compact=True)
    view = json.loads(text)
    assert view["receipt"] == receipt
    assert view["_preview_notice"]["truncated"]
    assert len(text) < 200_000
    assert len(history) == count and history[-1]["index"] == count - 1
    assert len(history[-1]["detail"]) == 11000
    panel = RuntimeDebugPanel()
    try:
        for _ in range(3):
            panel.show_input_result_json("large nested diagnostics", payload, raise_tab=False)
            panel.tabs.setCurrentIndex((panel.tabs.currentIndex() + 1) % panel.tabs.count())
            app.processEvents()
        assert "display-only" in panel.input_text.toPlainText()
    finally:
        panel.close()


@pytest.mark.parametrize("state", ["completed", "failed", "stopped", "cancelled"])
def test_existing_worker_writes_complete_reports_off_gui_after_terminal_commit(app, tmp_path, monkeypatch, state):
    from PySide6.QtCore import QObject, QThread, Slot
    from automation_studio import canonical_application_run_service as application
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.ui_qt import runtime_worker as module
    from tests.test_b4_g0_control_baseline import MeasuredInput, Window
    from tests.test_b4_g05_key_press import saved_load

    path = saved_load(tmp_path, 8)
    if state == "failed":
        from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
        project = load_blueprint_v2(path)
        node = next(n for n in project.nodes if n.id == "done")
        node.spec, node.params = "core.fail", {"reason": "explicit isolated failure"}
        save_blueprint_v2(project, path)
    owner = application.CanonicalApplicationRunService(journal_path=tmp_path / "journal.db")
    measured = MeasuredInput()
    original_event = owner._record_task_evidence
    def evidence(event):
        original_event(event)
        if event.get("node_id") == "tap_gap" and event.get("event") == "node_enter" and state in {"stopped", "cancelled"}:
            owner.command(event["run_id"], "stop" if state == "stopped" else "cancel", reason="explicit test command")
    monkeypatch.setattr(owner, "_record_task_evidence", evidence)
    ticket = owner.reserve(application.CanonicalApplicationRunRequest(path, strategy_memory_commit_authorized=False))
    monkeypatch.setattr(module, "execute_canonical_application_run", lambda ticket, **kw:
        owner.execute(ticket, services=RuntimeServiceBundle(input_service=measured, input_window_service=Window()), **kw))
    gui_tid = threading.get_ident()
    writer = module.write_runtime_debug_artifacts
    record = {}
    def reports(*args, **kw):
        assert threading.get_ident() != gui_tid
        terminal = owner._task_journal.read()["history"][-1]
        assert terminal["run_id"] == ticket.run_id and terminal["terminal_confirmed"]
        assert terminal["terminal_input_release_confirmed"] and not measured.held
        start = time.perf_counter()
        output = writer(*args, **kw)
        record["report_ms"] = (time.perf_counter() - start) * 1000
        return output
    monkeypatch.setattr(module, "write_runtime_debug_artifacts", reports)
    thread = QThread()
    worker = module.RuntimePlanWorker(module.RuntimeWorkerRequest(label="isolated",
        ticket=ticket, report_output_dir=str(tmp_path / "reports"), report_project_path=str(path)))
    worker.moveToThread(thread)
    class Receiver(QObject):
        @Slot(object)
        def reports(self, value):
            assert threading.get_ident() == gui_tid
            record["artifacts"] = value
        @Slot(object)
        def finished(self, value):
            assert "artifacts" in record
            record["outcome"] = value
        @Slot(str)
        def failed(self, message):
            record["error"] = message
    receiver = Receiver()
    worker.reports_ready.connect(receiver.reports)
    worker.finished.connect(receiver.finished)
    worker.failed.connect(receiver.failed)
    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)
    worker.finished.connect(worker.deleteLater)
    worker.failed.connect(worker.deleteLater)
    thread.started.connect(worker.run)
    thread.start()
    deadline = time.monotonic() + 20
    try:
        while thread.isRunning() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.001)
        app.processEvents()
        assert not thread.isRunning() and not record.get("error")
        outcome = record["outcome"]
        assert outcome.receipt.run_state == state
        from automation_studio.run_reports import read_canonical_run_evidence
        raw = read_canonical_run_evidence(tmp_path / "reports" / "canonical_runs" / ticket.run_id / "canonical_run_evidence.json")
        assert raw["receipt"] == outcome.receipt.to_dict()
        assert len(raw["result"]["trace"]) == len(outcome.result.trace)
        assert raw["service_diagnostics"] == json.loads(json.dumps(dict(outcome.service_diagnostics)))
        assert not measured.held
    finally:
        thread.quit()
        thread.wait(20000)
        owner.close_task_journal()


def test_view_projection_burst_retains_terminal_and_lifecycle_changes():
    from automation_studio.ui_qt.runtime_worker import RuntimePlanWorker, RuntimeWorkerRequest
    worker = RuntimePlanWorker(RuntimeWorkerRequest(label="projection only", ticket=SimpleNamespace(run_id="view")))
    emitted = 0
    for revision in range(30000):
        emitted += worker._should_emit_view_model(SimpleNamespace(revision=revision, lifecycle_state="RUNNING", terminal=False))
    assert emitted < 10
    assert worker._should_emit_view_model(SimpleNamespace(revision=30000, lifecycle_state="PAUSED", terminal=False))
    assert worker._should_emit_view_model(SimpleNamespace(revision=30001, lifecycle_state="SUCCEEDED", terminal=True))


@pytest.mark.parametrize(
    ("lifecycle_state", "expected_label"),
    [
        ("SUCCEEDED", "执行成功，正在收尾"),
        ("FAILED", "执行失败，正在收尾"),
        ("CANCELLED", "已取消，正在收尾"),
    ],
)
def test_terminal_viewmodel_holds_controls_until_finalization_completes(
    app, tmp_path, lifecycle_state, expected_label
):
    from dataclasses import replace
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from automation_studio.product_run_viewmodel import (
        ProductRunPhaseStatus,
        ProductRunSubsystemSummary,
        ProductRunViewModel,
        empty_product_run_trace,
        empty_product_runtime_topology,
    )

    win = ModularShellWindow()
    try:
        win.runtime_command_island.set_compact(False)
        win._runtime_worker_thread = object()  # simulate live worker thread still finalizing
        win._runtime_worker_run_id = "run_finalize_sync"
        win._runtime_worker_label = "主运行（只读/Dry-run）"
        binding = win._begin_runtime_document_binding("主运行（只读/Dry-run）")
        win._set_runtime_worker_busy_ui(running=True, label="主运行（只读/Dry-run）", state="running")
        assert binding.active is True
        assert "▶" in win.document_workspace.tabText(win.document_workspace.currentIndex())

        terminal_vm = ProductRunViewModel(
            schema="product_run_viewmodel_v0_1",
            contract="product_run_viewmodel_contract_v0_1",
            revision=42,
            run_id="run_finalize_sync",
            source_blueprint_path="",
            blueprint_identity_schema="v1",
            blueprint_identity="bp1",
            plan_identity_schema="v1",
            plan_identity="pl1",
            project_name=win.project.name,
            entry_node="start",
            lifecycle_state=lifecycle_state,
            accepted_at="2026-11-21T00:00:00Z",
            started_at="2026-11-21T00:00:00Z",
            updated_at="2026-11-21T00:00:05Z",
            terminal_at="2026-11-21T00:00:05Z",
            terminal_reason=f"test_{lifecycle_state.lower()}",
            compile_status=ProductRunPhaseStatus(status="SUCCEEDED"),
            materialization_status=ProductRunPhaseStatus(status="SUCCEEDED"),
            runner_status=ProductRunPhaseStatus(status=lifecycle_state),
            controller_summary=ProductRunSubsystemSummary(),
            capture_summary=ProductRunSubsystemSummary(),
            perception_summary=ProductRunSubsystemSummary(),
            model_summary=ProductRunSubsystemSummary(),
            input_ownership_summary=ProductRunSubsystemSummary(),
            latest_scene_state_summary=ProductRunSubsystemSummary(),
            latest_events=(),
            dropped_event_count=0,
            run_trace=replace(empty_product_run_trace("run_finalize_sync"), revision=42),
            runtime_topology=empty_product_runtime_topology("run_finalize_sync"),
            result_summary=(),
            receipt_summary=(),
        )
        win._handle_runtime_worker_view_model(terminal_vm)

        # While worker is still finalizing reports/journal, controls remain locked and tab keeps ▶
        assert win.runtime_command_island.run_button.isEnabled() is False
        assert win.runtime_command_island.live_test_toggle.isEnabled() is False
        assert win.runtime_debug.failure_repair.isEnabled() is False
        assert expected_label in win.runtime_command_island.status_label.text()
        assert expected_label in win.final_workbench_shell.runtime_summary_label.text()
        assert win.final_workbench_shell.diagnostics_status_label.text() == "诊断：收尾中"
        assert win.runtime_debug.worker_state_label.text() == expected_label
        assert win.runtime_debug.worker_stop_button.isEnabled() is False
        assert win.runtime_debug.worker_cancel_button.isEnabled() is False
        assert binding.active is True
        assert "▶" in win.document_workspace.tabText(win.document_workspace.currentIndex())

        # Report-error notification still allows final cleanup to unlock UI cleanly
        win._handle_runtime_worker_reports_ready({"error": "simulated report write error"})
        win._cleanup_runtime_worker()

        assert win.runtime_command_island.run_button.isEnabled() is True
        assert win.runtime_command_island.live_test_toggle.isEnabled() is True
        assert win.runtime_debug.failure_repair.isEnabled() is True
        assert win.final_workbench_shell.diagnostics_status_label.text() == "诊断：就绪"
        assert binding.active is False
        assert "▶" not in win.document_workspace.tabText(win.document_workspace.currentIndex())
    finally:
        win._runtime_worker_thread = None
        for doc in win.document_manager.documents:
            doc.dirty = False
        win.close()
        app.processEvents()


def test_journal_partial_index_and_async_continuity_read_off_gui(app, tmp_path, monkeypatch):
    import sqlite3
    from automation_studio.resident_run_journal import ResidentRunJournalRepository
    from automation_studio.ui_qt.main_window import ModularShellWindow

    jpath = tmp_path / "indexed_journal.json"
    repo = ResidentRunJournalRepository(jpath, history_retention=16)
    repo.begin_host_epoch(host_epoch="ep1", host_id="h1", process_id=10, started_at_ms=1000)
    snap = repo.read()
    snap["history"] = [
        {
            "run_id": "run_clean_1k",
            "host_epoch": "ep1",
            "task_id": "t1",
            "terminal_confirmed": True,
            "terminal_reason": "COMPLETED",
            "steps": [
                {"event": "node_exit", "tick_index": i + 1, "node_id": f"n{i}", "node_op": "noop", "execution_returned": True}
                for i in range(400)
            ],
        },
        {
            "run_id": "run_with_unknown",
            "host_epoch": "ep1",
            "task_id": "t1",
            "terminal_confirmed": True,
            "terminal_reason": "CANCELLED",
            "steps": [
                {"event": "node_enter", "tick_index": 1, "node_id": "wait_incomplete", "node_op": "wait", "execution_returned": False},
            ],
        },
    ]
    repo._publish_database(snap)
    with sqlite3.connect(jpath) as conn:
        indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
        assert ResidentRunJournalRepository._CONTINUITY_INDEX_NAME in indexes
        plan = conn.execute(
            f"EXPLAIN QUERY PLAN SELECT DISTINCT run_id FROM steps "
            f"WHERE run_id IN (1,2) AND {ResidentRunJournalRepository._SQL_CONTINUITY_CANDIDATE}"
        ).fetchall()
        assert any(ResidentRunJournalRepository._CONTINUITY_INDEX_NAME in str(row) for row in plan)

    page = repo.task_continuity_page(page=1, page_size=20)
    by_id = {r["run_id"]: r["next_action"] for r in page["runs"]}
    assert by_id["run_clean_1k"] == "REOBSERVE_AND_DECIDE_NEW_RUN"
    assert by_id["run_with_unknown"] == "REVIEW_INCOMPLETE_EXECUTION_BEFORE_NEW_RUN"

    # Async SingleFlightRead runs off GUI thread and populates continuity UI cleanly
    gui_tid = threading.get_ident()
    observed = {}
    win = ModularShellWindow()
    try:
        win.active_document.project_path = None
        from automation_studio import canonical_application_run_service as app_svc
        service = app_svc.CanonicalApplicationRunService(journal_path=jpath)
        orig_page = service.task_continuity_page_snapshot

        def tracked_page(*args, **kwargs):
            observed["tid"] = threading.get_ident()
            return orig_page(*args, **kwargs)

        monkeypatch.setattr(service, "task_continuity_page_snapshot", tracked_page)
        monkeypatch.setattr("automation_studio.ui_qt.main_window.get_canonical_application_run_service", lambda: service)

        win.show_runtime_debug_panel(refresh_history=True)
        deadline = time.monotonic() + 5.0
        while "tid" not in observed and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)
        for _ in range(10):
            app.processEvents()
            time.sleep(0.005)
        assert observed.get("tid") and observed["tid"] != gui_tid
        assert "run_with_unknown" in win.runtime_debug.task_continuity_text.toPlainText() or win.runtime_debug.history_run_combo.count() >= 2
    finally:
        for doc in win.document_manager.documents:
            doc.dirty = False
        win.close()
        app.processEvents()


def test_supervised_receipt_shared_metadata_lossless_roundtrip_and_batch_log(app, tmp_path):
    from automation_studio.live_control_diagnostics_artifact import (
        read_live_control_diagnostics_artifact,
        write_live_control_diagnostics_artifact,
    )
    from automation_studio.run_reports import (
        CANONICAL_RUN_EVIDENCE_JSON,
        read_canonical_run_evidence,
        write_run_reports,
    )
    from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel

    static_caps = {"backend_id": "sendinput", "description": "x" * 1600, "capabilities": ["keyboard"]}
    static_parity = {"same_integrity": True, "host_level": "medium", "target_level": "medium"}
    receipts = [
        {
            "action": "key_press",
            "ok": True,
            "action_count": i + 1,
            "input_result": {
                "ok": True,
                "action": "key_press",
                "key": "right" if i % 2 == 0 else "x",
                "elapsed_ms": 1.2 + i * 0.01,
                "backend_capabilities": dict(static_caps),
                "resolved_window": {"hwnd": 1234, "title": "Game"},
                "metadata": {
                    "dispatch_id": f"disp-{i}",
                    "process_integrity_parity": dict(static_parity),
                    "output_dispatch_final_admission": {"admitted": True, "seq": i},
                    "output_dispatch_lifecycle": {"issued_at_monotonic": 100.0 + i},
                },
            },
        }
        for i in range(40)
    ]
    # Give one receipt a unique faulted parity so per-receipt fault truth stays inline
    receipts[17]["input_result"]["metadata"]["process_integrity_parity"] = {"same_integrity": False, "fault": "uipi"}
    service_diagnostics = {"supervised_desktop_io": {"receipt_count": 40, "receipts": receipts}}
    original_snapshot = json.loads(json.dumps(service_diagnostics))

    class _Receipt:
        run_id = "run_shared_rcpt"
        terminal_reason = "completed"
        terminal_cleanup_receipt = {"terminal_input_release_confirmed": True}
        semantic_verification = {"state": "UNVERIFIED"}

        def to_dict(self):
            return {"run_id": self.run_id, "ok": True, "run_state": "completed"}

    outcome = SimpleNamespace(
        run_id="run_shared_rcpt",
        receipt=_Receipt(),
        result=None,
        service_diagnostics=service_diagnostics,
        runtime_events=(),
        view_model=SimpleNamespace(run_trace=SimpleNamespace(run_id="run_shared_rcpt", dropped_entry_count=0, entries=())),
    )
    paths = write_run_reports(None, output_dir=tmp_path / "reports", canonical_outcome=outcome, include_project_mirror=False)
    ev_path = paths[CANONICAL_RUN_EVIDENCE_JSON]
    raw_ev = json.loads(ev_path.read_text(encoding="utf-8"))
    assert raw_ev["schema"] == "canonical_run_evidence_v0_4"
    assert "shared_supervised_receipt_metadata" in raw_ev
    assert "backend_capabilities" not in raw_ev["service_diagnostics"]["supervised_desktop_io"]["receipts"][0]["input_result"]
    assert raw_ev["service_diagnostics"]["supervised_desktop_io"]["receipts"][17]["input_result"]["metadata"]["process_integrity_parity"]["fault"] == "uipi"
    assert read_canonical_run_evidence(ev_path)["service_diagnostics"] == original_snapshot
    # In-memory outcome dict was never mutated
    assert service_diagnostics == original_snapshot

    diag_path = write_live_control_diagnostics_artifact(
        run_id="run_shared_rcpt",
        service_diagnostics=service_diagnostics,
        output_root=tmp_path / "diag",
    )
    raw_diag = json.loads(diag_path.read_text(encoding="utf-8"))
    assert "shared_supervised_receipt_metadata" in raw_diag
    assert read_live_control_diagnostics_artifact(diag_path)["service_diagnostics"] == original_snapshot

    panel = RuntimeDebugPanel()
    try:
        before_count = len(panel.log_text.toPlainText().splitlines())
        panel.append_log_lines([f"trace #{i}" for i in range(50)])
        txt = panel.log_text.toPlainText()
        assert "trace #0" in txt and "trace #49" in txt
        assert len(txt.splitlines()) == before_count + 50
    finally:
        panel.close()
