from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

from automation_studio import run_reports as reports
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationAdmissionError, CanonicalApplicationRunRequest,
)
from automation_studio.companion_task_awareness import _run_lines
from automation_studio.learned_capability_composition import save_composed_blueprint
from automation_studio.learned_capability_dependency_closure import build_learned_capability_dependency_closure
from automation_studio.run_storage_settings import RUN_OUTPUT_DIR_ENV
from automation_studio.ui_qt.dialogs.home_run_history_dialog import HomeRunHistoryDialog
from automation_studio.workbench_scheduled_run import WorkbenchScheduledRun, scheduled_document_rejection
from tests.test_home_run_history_dialog import _wait_for
from tests.test_wave3_learned_capability_composition import app, reviewed_indicator_pair


def test_resume_verified_rounds_and_lightweight_history(tmp_path, monkeypatch, app, reviewed_indicator_pair):
    pair = reviewed_indicator_pair
    target = pair.gateway.examples_root / "resume.blueprint_v2.json"
    save_composed_blueprint(target, pair.identities, "三轮", pair.repository, repeat_count=3)
    output = tmp_path / "reports"
    monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, str(output))
    desktop = pair.desktop
    desktop.events.clear()
    pair.changed.clear()
    pair.visibility.hide = lambda i: i == 1 and sum(e[0] == "move" for e in desktop.events) >= 3
    request = CanonicalApplicationRunRequest(target, execution_mode=APPLICATION_MODE_LIVE_AUTO,
                                             operator_confirmed_real_input=True)
    first = pair.owner.run(request, services=desktop.services())
    assert first.receipt.task_progress["verified_rounds"] == 1, str((first.receipt.task_progress, desktop.events))
    reports.write_run_reports(None, canonical_outcome=first, output_dir=output, compress_evidence=True)
    directory = output / "canonical_runs" / first.run_id
    archive = directory / reports.CANONICAL_RUN_EVIDENCE_JSON_GZ
    original = archive.read_bytes()
    cache = directory / reports.CANONICAL_RUN_SUMMARY_JSON
    cached = cache.read_bytes()
    assert tmp_path.name.encode() not in cached
    with monkeypatch.context() as m:
        m.setattr(reports, "read_canonical_run_evidence", lambda *a, **kw: pytest.fail("unexpected decompression"))
        row, = reports.read_recent_canonical_run_summaries(output)
        assert reports.remaining_verified_work(row) == 2
    cache.write_bytes(cached.replace(b'"verified_rounds":1', b'"verified_rounds":2'))
    assert reports.read_recent_canonical_run_summaries(output)[0]["task_progress"]["verified_rounds"] == 1
    cache.unlink()
    assert reports.read_recent_canonical_run_summaries(output)[0]["source_blueprint_path"] == str(target)
    cache.write_bytes(cached)
    plan = reports.read_resume_plan(first.run_id)
    assert plan["offset"] == 1 and plan["remaining"] == 2
    scheduled = WorkbenchScheduledRun(target, plan["closure"]["root_blueprint_sha256"], 1, True, False,
                                      dependency_closure=build_learned_capability_dependency_closure(target))
    for path in (target, next(target.parent.rglob("composed_capabilities/**/*.blueprint_v2.json")),
                 next(target.parent.rglob("composed_capabilities/**/*.png"))):
        saved = path.read_bytes()
        path.write_bytes(saved + b" ")
        assert scheduled_document_rejection(scheduled, current_path=target, dirty=False)
        with pytest.raises(ValueError):
            reports.read_resume_plan(first.run_id)
        path.write_bytes(saved)

    calls = []
    controller = SimpleNamespace(active_run_ids=lambda: [], completed_run_summaries=lambda: [],
                                 safety_recovery_status=lambda: {"quarantined": True},
                                 submit_saved_blueprint=lambda **kw: calls.append(kw) or {"accepted": True})
    dialog = HomeRunHistoryDialog(controller)
    dialog.show()
    try:
        _wait_for(lambda: dialog.resume_rounds.isVisible())
        assert "剩余 2 轮" in dialog.resume_rounds.text()
        dialog.resume_rounds.click()
        assert "隔离" in dialog.control_status.text() and not calls
        controller.safety_recovery_status = lambda: {"quarantined": False}
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Cancel)
        dialog.resume_rounds.click()
        assert not calls
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
        dialog.resume_rounds.click()
        _wait_for(lambda: len(calls) == 1)
        assert calls == [dict(project_path=target, approved_real_input=True, resumed_from_run_id=first.run_id)]
    finally:
        dialog.close()

    resume = replace(request, resumed_from_run_id=first.run_id)
    with pytest.raises(CanonicalApplicationAdmissionError):
        pair.owner.reserve(replace(resume, operator_confirmed_real_input=False))
    pair.visibility.hide = lambda i: False
    pair.changed.clear()
    desktop.events.clear()
    second = pair.owner.run(resume, services=desktop.services())
    assert second.receipt.ok, second.receipt.error
    assert second.run_id != first.run_id and second.receipt.execution_settings["resumed_from_run_id"] == first.run_id
    assert second.receipt.task_progress["verified_rounds"] == second.receipt.task_progress["target_rounds"] == 2
    assert second.receipt.semantic_verification["state"] == "VERIFIED"
    assert [tuple(e[1:]) for e in desktop.events if e[0] == "move"] == pair.clicks * 2
    assert second.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert archive.read_bytes() == original


def test_only_real_completed_runs_contribute_to_averages():
    row = reports.summarize_canonical_run_record(
        {"run_id": "a", "project_name": "daily", "source_blueprint_path": "daily.json", "ok": True,
         "run_state": "completed", "execution_settings": {"real_input": True, "dry_run": False}},
        {"run_finished_at": "2026-01-01", "run_elapsed_ms": 2000})
    rows = [row, dict(row, elapsed_ms=4000), dict(row, dry_run=True), dict(row, run_state="failed"),
            dict(row, run_state="stopped"), dict(row, blueprint_key="other")]
    assert "近 2 次平均 3.00 秒" in _run_lines(rows)[0]
    assert "暂无均耗" in _run_lines(rows[:1])[0]
    live = dict(row, finished_at="", task_progress={"overall_verdict": "running", "target_rounds": 1,
                "current_round": 1, "current_node": "找入口", "completed_rounds": 0, "verified_rounds": 0,
                "elapsed_ms": 1000, "recognition": {"node_id": "按钮", "matched": True, "score": .99}})
    message = _run_lines([live, *rows])[0]
    assert "预计剩余 2 秒" in message and "找入口" in message and "命中 0.99" in message
