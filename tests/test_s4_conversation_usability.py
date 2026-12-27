"""Readable Qt projections of real isolated owner outcomes, never Windows Live."""
from copy import deepcopy
import json
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog

from tests.test_s4_selected_skill_execution import execution_owner, request, finish, approve, app, isolated_product_data
from tests.test_s3_workbench_repair import _until
from tests.test_cend_observation_source_ux import configured_product
from automation_studio.ui_qt.widgets import brain_proposal_dialog as ui
from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
from automation_studio.ui_qt.widgets.observation_status import observation_summary


@pytest.mark.parametrize("case", ("verified", "rejected", "unknown", "menu"))
def test_readable_dialog_uses_original_outcome_and_preserves_raw_receipt(tmp_path, monkeypatch, app, case):
    service, context, registry, _, family, world, body, calls, activity, application = execution_owner(tmp_path,
        scenario="desktop" if case == "menu" else "document", text=case != "menu", wrong=case == "rejected", unknown=case == "unknown")
    class Client:
        def request(self, operation, payload):
            return {"ok": True, "result": service.proposal(**payload)}
    monkeypatch.setattr(ui, "ResidentLocalControlClient", lambda *_: Client())
    dialog = ui.BrainProposalDialog(tmp_path / "ui-state")
    try:
        _until(app, lambda: dialog.worker is None)
        assert dialog.views.currentIndex() == 0
        assert "Library revision" in dialog.overview.toPlainText()
        assert "已匹配" in dialog.overview.toPlainText()
        assert not service.session_id and not calls and not body.outcomes
        request(service, family)
        assert finish(service)["state"] == "ACCEPTED_UNEXECUTED"
        assert not approve(service, authorized=False)["accepted"]
        assert not body.outcomes
        approve(service)
        completed = finish(service)
        assert completed["state"] == "ACTION_RESULT"
        envelope = {"ok": True, "result": service.proposal(action="snapshot", include_scene=True, prepare_action=True)}
        original = deepcopy(envelope)
        before = (len(body.outcomes), len(calls), world.keys[:])
        dialog._result(envelope)
        text = dialog.overview.toPlainText()
        expected = {"verified": "VERIFIED", "rejected": "REJECTED", "unknown": "EFFECT_UNKNOWN", "menu": "EFFECT_UNKNOWN"}[case]
        assert expected in text and body.outcomes[0].run_id in text
        assert "Input Release" in text and "真实" not in dialog.summary.text().split("状态：")[0]
        if case != "menu":
            assert "Before / After：13579" in text and "backend=dry_run" in text and "real_input=False" in text
        assert json.loads(dialog.text.toPlainText()) == original
        if case == "verified":
            # Offscreen Qt has no system fallback font in some Windows runners.
            from PySide6.QtGui import QFont, QFontDatabase
            font_path = Path("C:/Windows/Fonts/msyh.ttc")
            if font_path.is_file():
                font_id = QFontDatabase.addApplicationFont(str(font_path))
                assert font_id >= 0
                dialog.setFont(QFont(QFontDatabase.applicationFontFamilies(font_id)[0], 10))
            dialog.resize(1050, 850)
            dialog.show(); app.processEvents()
            assert dialog.grab().save(str(tmp_path / "conversation-overview.png"))
        assert envelope == original and before == (len(body.outcomes), len(calls), world.keys[:])
        assert not dialog.consent.isChecked() and not dialog.live_input.isChecked()
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "receipt.json"), "JSON"))
        dialog._save_receipt()
        assert json.loads((tmp_path / "receipt.json").read_text()) == original
        # The local receipt evidence must not enter the model's safe fact payload.
        assert "local_execution_evidence" not in json.dumps(completed["snapshot"])
        assert not body.outcomes[0].result.strategy_memory_commit_receipts
    finally:
        dialog.close(); service.close(); activity.close(); application.close_task_journal()


@pytest.mark.parametrize("idle", (True, False), ids=("idle", "frame"))
def test_resource_observation_is_async_and_visible_on_originating_page(tmp_path, monkeypatch, app, idle):
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, env, owner, controller, ops):
        entered, release = threading.Event(), threading.Event()
        result = {"ok": True, "reason": "OBSERVATION_FRESH_CYCLE_OK", "scene_state": {
            "observed_at_ms": 100, "expires_at_ms": 1300, "text": {} if idle else {"primary": {"value": "Other application", "confidence": .97}},
            "perception": {"capture_idle": idle, "capture_idle_reason": "capture_provider_no_new_frame" if idle else "",
                "frame_manifest": {} if idle else {"frame_id": "actual-isolated-frame"}}}}
        calls = []
        def observe():
            calls.append(True); entered.set()
            assert release.wait(3)
            return deepcopy(result)
        monkeypatch.setattr(controller, "observe_fresh_once", observe)
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            dialog.tabs.setCurrentIndex(0)
            dialog.observe_button.click()
            assert entered.wait(2) and not dialog.observe_button.isEnabled()
            ticks = []
            QTimer.singleShot(0, lambda: ticks.append(True))
            _until(app, lambda: bool(ticks))
            assert "正在通过 Resident" in dialog.runtime_status.toPlainText()
            release.set()
            _until(app, lambda: dialog.observe_worker is None)
            assert calls == [True] and dialog.tabs.currentIndex() == 0
            text = dialog.runtime_status.toPlainText()
            assert ("本次没有新的 OCR 事实" if idle else "Other application") in text
            assert dialog.last_observation_result == result and dialog.observation_receipt.isEnabled()
            assert not bundle[6] and not bundle[-1].requests
        finally:
            release.set()
            _until(app, lambda: dialog.observe_worker is None)
            dialog.close()


@pytest.mark.parametrize("reason,expected", [
    ("P2S0_NO_ADMITTED_LEARNED_SKILL", "正式 Library"),
    ("RESIDENT_BRAIN_SEMANTIC_FACTS_REQUIRED", "只读观察"),
    ("BE2_CLOUD_PROJECTION_NOT_AUTHORIZED", "独立授权"),
    ("P2S0_NO_APPLICABLE_LEARNED_SKILL", "没有适用技能"),
    ("P2S5_SELECTED_SCENE_SOURCE_CHANGED_OR_FACTS_UNAVAILABLE", "当前窗口"),
])
def test_rejection_has_specific_next_step_and_original_code(reason, expected):
    text, step = ui.proposal_overview({"proposal": {"state": "REJECTED", "reason": reason}})
    assert reason in text and expected in step


def test_unavailable_registry_and_missing_frame_never_claim_success():
    text, _ = ui.proposal_overview({"local_readback": {"registry": {"source_library_revision": 1},
        "library": {"revision": 2}}})
    assert "未确认" in text and "当前没有有效观察历史" in text
    assert "不能据周期完成" in observation_summary({"ok": True, "reason": "OBSERVATION_FRESH_CYCLE_OK", "scene_state": {}})


def test_disconnect_preserves_only_historical_context_not_execution_truth(tmp_path, monkeypatch, app):
    requests = []
    def request(operation, payload):
        requests.append(payload['action'])
        return {"ok": True, "result": {"proposal": {}}}
    monkeypatch.setattr(ui, "ResidentLocalControlClient", lambda *_: type("Client", (), {"request": staticmethod(request)})())
    dialog = ui.BrainProposalDialog(tmp_path)
    try:
        _until(app, lambda: dialog.worker is None)
        # Only UI transport projection is under test. This is not a fabricated
        # product execution/terminal receipt.
        historical = {"state": "EXECUTING", "session_id": "process-local-before-disconnect"}
        dialog._result({"ok": True, "result": {"proposal": historical}})
        before = requests[:]
        dialog.live_input.setChecked(True)
        dialog.consent.setChecked(True)
        dialog._result({"ok": False, "error": "[WinError 10054] connection reset"})
        assert "UNKNOWN" in dialog.summary.text()
        assert "历史" in dialog.overview.toPlainText() and "10054" in dialog.overview.toPlainText()
        assert dialog.current_proposal == historical
        assert not dialog.execute.isEnabled() and not dialog.submit.isEnabled() and not dialog.next_turn.isEnabled()
        assert not dialog.consent.isChecked() and not dialog.live_input.isChecked() and not dialog.timer.isActive()
        assert requests == before
        # A new live Owner reports no process-local session; JSON history is
        # never promoted into a resumable task or a new input authorization.
        dialog._result({"ok": True, "result": {"proposal": {}}})
        assert not dialog.session_id and not dialog.current_proposal
        assert "不可从 JSON 恢复" in dialog.overview.toPlainText()
        assert not dialog.execute.isEnabled() and requests == before
    finally:
        dialog.close()
