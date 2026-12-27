"""Ordinary Qt Workbench; recording I/O ports, actual canonical and review owners."""
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from dataclasses import replace

import pytest
from PySide6.QtCore import QSettings

from test_random_target_moveto_acceptance import app
from tests.test_s3_failure_typed_edit import _source, _World, _provider, _propose, isolated_product_data
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from automation_studio.existing_skill_iterative_edit import execute_existing_saved_skill_canonically

REGRESSION_META = {"tiers": ("focused",), "area": "s3_workbench_repair", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _until(app, predicate, limit=20):
    start = time.monotonic()
    while not predicate() and time.monotonic() - start < limit:
        app.processEvents()
        time.sleep(.01)
    assert predicate(), "Qt workflow did not finish"


@pytest.mark.parametrize("family", ["parameter", "connection"])
def test_workbench_failure_proposal_explicit_review_and_new_run(app, tmp_path, monkeypatch, family):
    import automation_studio.ui_qt.main_window as qt
    import automation_studio.canonical_application_run_service as canonical
    monkeypatch.setenv("AUTOMATION_STUDIO_RUN_OUTPUT_DIR", str(tmp_path / "ui-runs"))
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "resident"))
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    from PySide6.QtGui import QFontDatabase, QFont
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    app.setFont(QFont("Microsoft YaHei", 9))
    monkeypatch.setattr(qt.ModularShellWindow, "_setup_global_runtime_hotkeys", lambda self: None)
    worlds, outcomes = [], []
    class RecordingApplication(canonical.CanonicalApplicationRunService):
        def execute(self, ticket, **kwargs):
            world = _World()
            worlds.append(world)
            result = super().execute(ticket, services=world.services(), **kwargs)
            outcomes.append(result)
            return result
    owner = RecordingApplication(journal_path=tmp_path / "resident/qt_run_journal.json")
    monkeypatch.setattr(canonical, "_DEFAULT_APPLICATION_RUN_SERVICE", owner)
    path = _source(tmp_path, family)
    original = path.read_bytes()
    window = qt.ModularShellWindow(project_path=str(path))
    # Exercise the actual Qt snapshot lifetime, not just clean-file runs.
    window.active_document.dirty = True
    window._confirm_close_document = lambda *_: True
    window._confirm_close_workspace_document = lambda *_: True
    panel = window.runtime_debug.failure_repair
    seen = []
    real_provider = os.environ.get("KOYORI_S3_REAL_PROVIDER") == "1"
    if real_provider:
        panel.load_registry(Path(__file__).resolve().parents[1] / "config/phase11c_live_local_qwen_goal_model_provider_registry.json")
        panel.goal.setText("在文档声明的可用命令范围内，使 facts.done 达到 True。提出最小合法修订；替代动作是否改善必须由新 Run 验证，不能预先声明成功。")
    else:
        panel.host = SimpleNamespace(resolve=lambda *_: _provider(family, seen), diagnostics=lambda: {
            "registered_identities": [{"provider_id": "recording.constrained", "model_id": "recording"}]})
        panel._refresh_providers()
    try:
        window.runtime_debug.run_requested.emit()
        _until(app, lambda: not window._runtime_worker_is_running())
        assert not outcomes[0].receipt.ok and panel.snapshot is not None, panel.text.toPlainText()
        assert Path(panel.snapshot.blueprint_path).exists()
        assert panel.propose.isEnabled()
        if real_provider:
            # The real model uses the real Resident health authority. Journals,
            # input/sensor ports and Library remain isolated test artifacts.
            monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(Path(__file__).resolve().parents[1] / "resident_state"))
        panel.propose.click()
        _until(app, lambda: panel.thread is None, limit=110 if real_provider else 20)
        monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "resident"))
        assert panel.artifact and panel.review["decision"] == "PENDING", panel.text.toPlainText()
        assert not panel.test.isEnabled() and len(worlds) == 1
        assert panel.artifact.identity_before_edit != panel.artifact.identity_after_edit
        panel.accept.click()
        assert panel.test.isEnabled()
        panel.test.click()
        _until(app, lambda: not window._runtime_worker_is_running())
        assert len(outcomes) == 2 and outcomes[1].receipt.ok
        assert outcomes[1].receipt.semantic_verification["state"] == "VERIFIED"
        assert worlds[0].keys == ["a"] and worlds[1].keys == ["b"]
        assert outcomes[0].run_id != outcomes[1].run_id
        assert "新旧结果" in panel.text.toPlainText() and path.read_bytes() == original
        panel.resize(1200, 800)
        panel.grab().save(str(tmp_path / "failure-repair-panel.png"))
        (tmp_path / "ui-evidence.json").write_text(json.dumps({"level": "REAL_PROVIDER_RECORDING_IO" if real_provider else "OFFSCREEN_QT_RECORDING_ONLY",
            "original": outcomes[0].receipt.to_dict(), "candidate": outcomes[1].receipt.to_dict(),
            "review": panel.review, "proposal_evidence": panel.review.get("proposal_evidence", {}),
            "provider_requests": seen}, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        window.close()
        owner.close_task_journal()
        app.processEvents()


@pytest.mark.parametrize("case", ["pending", "reject", "expired", "candidate_changed", "source_changed", "arbitrary_string", "review_flag_tampered"])
def test_only_current_approved_test_review_can_reserve_a_candidate(tmp_path, case):
    owner, _, artifact, _, source, _ = _propose(tmp_path, "parameter")
    clock = [1000]
    reviewer = ReviewedLearnedCapabilityAdmissionService(library_repository=LearnedBehaviorLibraryRepository(tmp_path / "library"), now_ms=lambda: clock[0])
    record = reviewer.propose_edit_test_review(artifact, lifetime_ms=100)
    if case not in {"pending", "arbitrary_string"}:
        reviewer.decide_edit_test_review(review_id=record["review_id"], artifact=artifact, approve=case != "reject")
    if case == "expired": clock[0] = 1100
    if case == "candidate_changed": Path(artifact.blueprint_path).write_bytes(Path(artifact.blueprint_path).read_bytes() + b" ")
    if case == "source_changed": source.write_bytes(source.read_bytes() + b" ")
    if case == "review_flag_tampered": artifact = replace(artifact, review_required=False)
    world = _World()
    with pytest.raises((ValueError, FileNotFoundError)):
        execute_existing_saved_skill_canonically(artifact, application_service=owner,
            candidate_review_ref="anything" if case == "arbitrary_string" else record["review_id"],
            review_owner=reviewer, services=world.services())
    assert not world.keys and not owner.active_run_ids()
    assert reviewer._library.load().state["revision"] == 0


def test_dirty_document_change_blocks_ui_review_and_test(app, tmp_path):
    from automation_studio.ui_qt.widgets.failure_repair_panel import FailureRepairPanel
    owner, failed, artifact, _, _, _ = _propose(tmp_path, "parameter")
    revision = ["original"]
    panel = FailureRepairPanel()
    panel.set_outcome(failed, owner, "original", lambda: revision[0])
    panel.artifact = artifact
    panel.review = panel.review_owner.propose_edit_test_review(artifact)
    panel._buttons()
    revision[0] = "edited"
    panel.accept.click()
    emitted = []
    panel.test_requested.connect(lambda *args: emitted.append(args))
    panel.request_test()
    assert panel.review_owner.edit_test_review(panel.review["review_id"])["decision"] == "PENDING"
    assert "REPAIR_SOURCE_DOCUMENT_CHANGED" in panel.text.toPlainText() and not emitted
    panel.close()


def test_guard_accepts_formal_export_and_still_rejects_unknown_root_keys(tmp_path):
    from automation_studio.architecture_guard import guard_blueprint_file
    path = _source(tmp_path, "parameter")
    assert guard_blueprint_file(path).ok
    value = json.loads(path.read_text(encoding="utf8"))
    value["unrecognized_runtime_authority"] = True
    path.write_text(json.dumps(value), encoding="utf8")
    assert not guard_blueprint_file(path).ok


def test_invalid_new_proposal_does_not_inherit_previous_test_approval(app, tmp_path):
    from automation_studio.ui_qt.widgets.failure_repair_panel import FailureRepairPanel
    owner, failed, artifact, _, _, _ = _propose(tmp_path, "parameter")
    panel = FailureRepairPanel()
    panel.evidence_dir = tmp_path / "proposal-evidence"
    panel.set_outcome(failed, owner, "original", lambda: "original")
    record = panel.review_owner.propose_edit_test_review(artifact)
    panel.review_owner.decide_edit_test_review(review_id=record["review_id"], artifact=artifact, approve=True)
    panel.artifact, panel.review = artifact, panel.review_owner.edit_test_review(record["review_id"])
    panel.host = SimpleNamespace(resolve=lambda *_: _provider("parameter", [], invalid=True), diagnostics=lambda: {
        "registered_identities": [{"provider_id": "recording", "model_id": "recording"}]})
    panel._refresh_providers()
    panel.request_proposal()
    _until(app, lambda: panel.thread is None)
    assert panel.artifact is None and panel.review is None and not panel.test.isEnabled()
    assert panel.review_owner.edit_test_review(record["review_id"])["decision"] == "APPROVED"
    panel.close()
