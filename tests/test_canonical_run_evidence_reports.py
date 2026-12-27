"""Raw report retention through existing Canonical owners; recording I/O only."""
from dataclasses import asdict
import json
from pathlib import Path
from time import monotonic
from types import MethodType, SimpleNamespace

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.run_reports import (
    CANONICAL_RUN_EVIDENCE_JSON, REQUIRED_REPORT_FILES, read_canonical_run_evidence,
    read_run_battle_detail, read_run_battle_report, write_run_reports,
)
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.test_s1_strategy_memory_product_loop import _RecordingWorld, _saved_task


REGRESSION_META = {
    "tiers": ("focused",), "area": "canonical_run_evidence_reports",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}


@pytest.fixture(autouse=True)
def isolated_data(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.chdir(tmp_path)


def _task(tmp_path):
    path = _saved_task(tmp_path, "panel_open")
    service = CanonicalApplicationRunService(
        strategy_memory_repository=DurableStrategyRepository(tmp_path / "memory.json"),
        post_p_environment_provider=lambda *_: {
            "schema": "desktop_operator_environment_v0_1", "environment_identity": "recording:panel_open",
            "windows": [], "bindings": [], "resources": [],
        },
    )
    return path, service


def _run(path, service):
    world = _RecordingWorld("panel_open", "normal")
    profile = default_wasd_game_control_profile()
    driver = SemanticInputDriver(profile=profile, owner="recording-report", real_input=False,
        sleep_fn=lambda _: None, after_pulse=world.pulse)
    executor = SemanticActionExecutor(profile=profile, input_sink=driver,
        scene_state_provider=world.observe, sleep_fn=lambda _: None)
    return service.run(CanonicalApplicationRunRequest(path, max_steps=180, skip_wait=True),
        services=RuntimeServiceBundle(scene_state_provider=world.observe, goal_dispatch_executor=executor))


def test_reports_retain_two_original_canonical_runs_without_overwriting(tmp_path):
    path, service = _task(tmp_path)
    output = tmp_path / "reports"
    archives = []
    for _ in range(2):
        outcome = _run(path, service)
        written = write_run_reports(outcome.result, project_path=str(path), output_dir=output,
            canonical_outcome=outcome)
        archive = written[CANONICAL_RUN_EVIDENCE_JSON]
        original = archive.read_bytes()
        payload = read_canonical_run_evidence(archive)
        assert payload["run_id"] == outcome.run_id
        assert payload["receipt"] == outcome.receipt.to_dict()
        assert payload["result"] == json.loads(json.dumps(asdict(outcome.result)))
        assert payload["service_diagnostics"] == json.loads(json.dumps(dict(outcome.service_diagnostics)))
        assert payload["runtime_events"] == list(outcome.runtime_events)
        battle = read_run_battle_report(archive)
        assert battle["run_id"] == outcome.run_id
        assert battle["effect_state"] == outcome.receipt.semantic_verification["state"]
        dispatch = next(row for row in battle["timeline"] if row["receipt_id"])
        assert dispatch["dispatch_id"] and dispatch["executor_ref"]
        assert dispatch["effect_state"] == battle["effect_state"]
        assert dispatch["action_id"] and dispatch["effect_evidence_ref"]
        assert dispatch["receipt_id"] in read_run_battle_detail(archive, outcome.run_id, dispatch["evidence_ref"])
        assert outcome.result.data_outputs["arbiter"]["active_intent"]["strategy_id"]
        assert outcome.result.strategy_memory_commit_receipts[-1]["committed"]
        archives.append((archive, original, payload))
    assert archives[0][0] != archives[1][0]
    assert all(archive.read_bytes() == original for archive, original, _ in archives)
    assert all((output / name).exists() for name in REQUIRED_REPORT_FILES)
    assert archives[0][2]["receipt"]["semantic_verification"]["state"] == "REJECTED"
    assert archives[1][2]["receipt"]["semantic_verification"]["state"] == "VERIFIED"
    with pytest.raises(ValueError, match="Run"):
        read_run_battle_detail(archives[0][0], archives[1][2]["run_id"], "#/receipt")


def _ui_receiver(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel

    app = QApplication.instance() or QApplication([])
    panel = RuntimeDebugPanel()
    output = tmp_path / "session-reports"
    monkeypatch.setenv("AUTOMATION_STUDIO_RUN_OUTPUT_DIR", str(output))
    receiver = SimpleNamespace(
        _run_output_dir=output, runtime_debug=panel, project_path=None,
        _runtime_worker_run_id="",
        _runtime_document_binding=None, _runtime_worker_label="recording run",
        _runtime_worker_stop_requested=False, _runtime_worker_cancel_requested=False,
        _runtime_worker_request=None, _runtime_worker_state_snapshot=lambda: {},
        _current_repair_revision=lambda: "",
        _record_project_run_summary=lambda _: None,
        _set_runtime_worker_busy_ui=lambda **_: None,
        _mark_runtime_result_on_canvas=lambda *_: None,
        active_document=SimpleNamespace(document_id="document.recording"),
        project=SimpleNamespace(name="report recording"),
        status=SimpleNamespace(showMessage=lambda *_: None),
        project_diagnostics=SimpleNamespace(focus_widget=lambda _: None),
    )
    receiver._show_terminal_run_diagnostics = lambda view, binding, *, error_code="": panel.show_critical_failure(
        view, source_status="recording", navigation_allowed=False)
    return app, panel, output, receiver, ModularShellWindow


@pytest.mark.parametrize("compile_failure", (False, True))
def test_qt_terminal_callback_archives_original_outcome_and_refreshes_session_reports(tmp_path, monkeypatch, compile_failure):
    path, service = _task(tmp_path)
    if compile_failure:
        project = load_blueprint_v2(path)
        project.nodes[0].spec = "missing.report_test_spec"
        save_blueprint_v2(project, path)
    outcome = _run(path, service)
    assert (outcome.result is None) is compile_failure
    app, panel, output, receiver, window_type = _ui_receiver(tmp_path, monkeypatch)
    try:
        from automation_studio.ui_qt.runtime_worker import write_runtime_debug_artifacts
        artifacts = write_runtime_debug_artifacts(outcome.result, output_dir=output,
            project_path=str(path), canonical_outcome=outcome, compress_evidence=compile_failure)
        window_type._handle_runtime_worker_reports_ready(receiver, artifacts)
        window_type._handle_runtime_worker_finished(receiver, outcome)
        archive = artifacts["paths"][CANONICAL_RUN_EVIDENCE_JSON]
        assert (archive.suffix == ".gz") is compile_failure
        payload = read_canonical_run_evidence(archive)
        assert payload["receipt"] == outcome.receipt.to_dict()
        assert payload["service_diagnostics"] == json.loads(json.dumps(dict(outcome.service_diagnostics)))
        assert (payload["result"] is None) is compile_failure
        assert outcome.run_id in panel.input_text.toPlainText()
        assert panel._input_evidence_path == archive
        assert str(archive) in panel.log_text.toPlainText()
        assert outcome.run_id in panel.battle_status.text()
        assert panel._battle_display["failure_node"] == ""
        window_type.refresh_ui_debug_surface(receiver)
        window_type.refresh_project_diagnostics_surface(receiver)
        if not compile_failure:
            assert outcome.run_id in panel.run_summary_text.toPlainText()
        assert not (tmp_path / "runs" / "latest").exists()
    finally:
        panel.close()
        app.processEvents()


def test_qt_battle_history_and_detail_keep_selected_run(tmp_path, monkeypatch):
    app, panel, output, receiver, window_type = _ui_receiver(tmp_path, monkeypatch)
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog, QPushButton
    from automation_studio.ui_qt.runtime_worker import write_runtime_debug_artifacts

    def wait_until(predicate):
        deadline = monotonic() + 4
        while not predicate() and monotonic() < deadline:
            QTest.qWait(10)
        assert predicate()

    path, service = _task(tmp_path)
    archives = []
    try:
        panel.show()
        for _ in range(2):
            outcome = _run(path, service)
            artifacts = write_runtime_debug_artifacts(outcome.result, output_dir=output,
                project_path=str(path), canonical_outcome=outcome)
            receiver._runtime_worker_run_id = outcome.run_id
            window_type._handle_runtime_worker_reports_ready(receiver, artifacts)
            archives.append((outcome.run_id, artifacts["paths"][CANONICAL_RUN_EVIDENCE_JSON]))
        current, historical = archives[1][0], archives[0][0]
        button = {b.text(): b for b in panel.battle_page.findChildren(QPushButton)}
        panel.tabs.setCurrentWidget(panel.battle_page)
        assert current in panel.battle_status.text()
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(archives[0][1]), ""))
        button["打开历史 Run…"].click()
        wait_until(lambda: historical in panel.battle_status.text())
        assert "FAILED（因果拒绝）" in panel.battle_summary.toPlainText()
        panel.battle_events.setCurrentItem(panel.battle_events.topLevelItem(panel.battle_events.topLevelItemCount() - 1))
        panel.battle_detail.click()
        wait_until(lambda: historical in panel.diagnostic_detail_text.toPlainText())
        assert current not in panel.diagnostic_detail_text.toPlainText()
        assert panel.tabs.currentWidget() != panel.battle_page
        panel.tabs.setCurrentWidget(panel.battle_page)
        assert historical in panel.battle_status.text()
        button["当前 Run"].click()
        assert current in panel.battle_status.text()
        assert "业务效果 VERIFIED" in panel.battle_summary.toPlainText()
    finally:
        panel.close()
        app.processEvents()
