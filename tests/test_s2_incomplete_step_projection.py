"""A cancelled wait is unknown execution progress, not unknown external input."""
from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
from automation_studio.resident_run_journal import ResidentRunJournalRepository
from tests.test_s1_strategy_memory_product_loop import isolated_product_data
from test_random_target_moveto_acceptance import app

REGRESSION_META = {"tiers": ("focused",), "area": "s2_task_continuity", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def test_cancelled_canonical_wait_preserves_unknown_without_claiming_unknown_effect(tmp_path, monkeypatch, app):
    path = tmp_path / "wait.blueprint_v2.json"
    save_blueprint_v2(BlueprintV2Project(name="Interrupted wait", entry_node="start", nodes=[
        BlueprintV2Node("start", "core.start"), BlueprintV2Node("pause", "core.wait", params={"seconds": 10})],
        edges=[BlueprintV2Edge("e", "exec", "start", "success", "pause", "exec_in")]), path)
    journal = tmp_path / "journal.json"
    service = CanonicalApplicationRunService(journal_path=journal)
    record = ResidentRunJournalRepository.record_execution_evidence
    def cancel_wait(self, *, host_epoch, evidence):
        record(self, host_epoch=host_epoch, evidence=evidence)
        if evidence["event"] == "node_enter" and evidence["node_id"] == "pause":
            service.command(evidence["run_id"], "cancel", reason="focused explicit wait cancellation")
    monkeypatch.setattr(ResidentRunJournalRepository, "record_execution_evidence", cancel_wait)
    try:
        outcome = service.run(CanonicalApplicationRunRequest(path))
        original = journal.read_bytes()
        snapshot = service.task_continuity_snapshot()
        source = snapshot["sources"][0] if "sources" in snapshot else snapshot
        item = source["runs"][0]
        assert outcome.receipt.run_state == "cancelled" and not outcome.result.input_results
        assert len(item["unknown_steps"]) == 1 and item["incomplete_non_effect_steps"] == item["unknown_steps"]
        assert not item["unknown_effect_steps"] and not item["not_dispatched_steps"]
        assert item["next_action"] == "REVIEW_INCOMPLETE_EXECUTION_BEFORE_NEW_RUN"
        assert journal.read_bytes() == original
        assert not item["run"]["steps"][-1].get("execution_returned")
        from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel
        panel = RuntimeDebugPanel()
        panel.show_task_continuity(snapshot)
        text = panel.task_continuity_text.toPlainText()
        assert "UNKNOWN（执行未返回；非外部效果节点）" in text
        assert "REVIEW_UNKNOWN_EFFECT_BEFORE_NEW_RUN" not in text
        panel.close()
    finally:
        service.close_task_journal()


def test_projection_distinguishes_unissued_and_issued_unknown_receipts(tmp_path):
    repository = ResidentRunJournalRepository(tmp_path / "journal.json")
    repository.begin_host_epoch(host_epoch="epoch", host_id="host", process_id=1, started_at_ms=1)
    repository.mark_run_admitted(host_epoch="epoch", run_id="run", execution_mode="dry_run",
        source_blueprint_path="recording", admitted_at_ms=2, may_have_real_input=False)
    for tick, input_ok, count in [(1, False, 0), (2, True, 1)]:
        repository.record_execution_evidence(host_epoch="epoch", evidence={"event": "active_goal_dispatch_resolved",
            "run_id": "run", "tick_index": tick, "node_id": "action", "node_op": "active_goal_dispatch",
            "dispatch_receipt": {"dispatch_id": f"dispatch:{tick}", "payload": {
                "semantic_action_result": {"input_ok": input_ok, "input_clean": True},
                "input_receipt_scope": "semantic_action_invocation", "input_receipt_count": count}}})
    before = repository.path.read_bytes()
    item = repository.task_continuity()["runs"][0]
    assert [r["tick_index"] for r in item["not_dispatched_steps"]] == [1]
    assert [r["tick_index"] for r in item["unknown_effect_steps"]] == [2]
    assert len(item["unknown_steps"]) == 2 and item["next_action"] == "REVIEW_UNKNOWN_EFFECT_BEFORE_NEW_RUN"
    assert repository.path.read_bytes() == before
