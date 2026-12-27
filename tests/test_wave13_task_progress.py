from dataclasses import replace
from hashlib import sha256

import pytest

from automation_studio.action_effect_verification import (
    ACTION_EFFECT_VERIFICATION_SCHEMA, CAUSAL_VERIFICATION_CONTRACT, canonical_result_verification, causal_effect_verdict,
)
from automation_studio.blueprint_v2 import BlueprintV2Edge, load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.koyori_companion_service import KoyoriCompanionService
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.run_health_summary import public_task_progress
from automation_studio.runtime_plan.models import RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.task_progress import MAX_TASK_PROGRESS_STAGES, TaskProgressRecorder
from automation_studio.strategy_memory import VerifiedStrategyMemoryStore
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.test_ic5_terminal_durable_learning_truth import _scenario


@pytest.mark.parametrize(("condition", "effect_state", "committed_outcome"), [
    ("positive", "VERIFIED", "verified_success"),
    ("negative", "REJECTED", "verified_failure"),
    ("missing", "UNKNOWN", None),
    ("no_assertion", "UNVERIFIED", None),
])
def test_retained_episode_requires_causal_effect_and_clean_canonical_terminal(
    tmp_path, condition, effect_state, committed_outcome,
):
    repository = DurableStrategyRepository(tmp_path / "strategy.json")
    memory = VerifiedStrategyMemoryStore(durable_repository=repository)
    path, owner, services, _ = _scenario(tmp_path, "panel_open", condition=condition, strategy_memory_store=memory)
    try:
        if condition == "no_assertion":
            project = load_blueprint_v2(path)
            project.nodes = [node for node in project.nodes if node.id != "ic5_verify"]
            project.edges = [edge for edge in project.edges
                             if edge.src_node != "ic5_verify" and edge.dst_node != "ic5_verify"]
            project.edges.append(BlueprintV2Edge("action_done", "exec", "ic5_action", "success", "done", "exec_in"))
            save_blueprint_v2(project, path)
        run = owner.run(CanonicalApplicationRunRequest(
            path, max_steps=100, source_surface="computer_use_d3", operator_confirmed_real_input=True,
            expected_source_sha256="sha256:" + sha256(path.read_bytes()).hexdigest(),
            strategy_memory_commit_authorized=False,
        ), services=services)
        assert run.receipt.semantic_verification["state"] == effect_state, run.receipt.to_dict()
        assert run.receipt.ok is (condition in {"positive", "no_assertion"})
        assert run.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        if effect_state == "VERIFIED":
            assert canonical_result_verification(run.result, run_id="another_run")[0] == "UNKNOWN"
        commit = owner.record_retained_capability_episode(
            run, capability_id="app.example", revision="rev-1", expected_revision=0,
        )
        persisted = VerifiedStrategyMemoryStore(durable_repository=repository).snapshot()
        if committed_outcome is None:
            assert commit is None and persisted["revision"] == 0 and persisted["episodes"] == []
        else:
            assert commit["ok"] and persisted["revision"] == 1
            episode, = persisted["episodes"]
            assert episode["verified"] is True and episode["outcome"] == committed_outcome
            assert episode["success"] is (effect_state == "VERIFIED")
    finally:
        owner.close_task_journal()


@pytest.mark.parametrize(("first", "state", "execution_state"), [
    ("unobserved", "UNKNOWN", "failed"),
    ("skipped", "UNVERIFIED", "not_started"),
])
def test_last_verified_node_does_not_hide_an_earlier_unproved_stage(tmp_path, first, state, execution_state):
    path, owner, services, _ = _scenario(tmp_path, "panel_open")
    try:
        project = load_blueprint_v2(path)
        verifier = project.node_map()["ic5_verify"]
        project.nodes.append(replace(verifier, id="second", title="最终确认"))
        project.edges += [
            replace(edge, id=edge.id + "_second", dst_node="second")
            for edge in tuple(project.edges) if edge.kind == "data" and edge.dst_node == verifier.id
        ]
        project.edges.append(BlueprintV2Edge("second_done", "exec", "second", "success", "done", "exec_in"))
        if first == "skipped":
            next(edge for edge in project.edges if edge.id == "ic5_e_action").dst_node = "second"
        else:
            verifier.params = dict(verifier.params, scene_path="ui.unavailable")
            next(edge for edge in project.edges if edge.id == "ic5_e_no").dst_node = "second"
        save_blueprint_v2(project, path)
        run = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
        assert run.receipt.ok and run.result.data_outputs["second"]["verified"], run.receipt.to_dict()
        assert run.receipt.semantic_verification["state"] == state
        assert not run.receipt.semantic_verification["causal_verification"]
        progress = run.receipt.task_progress
        assert progress["overall_verdict"] == "executed_unverified" and progress["verified_rounds"] == 0
        by_id = {row["stage_id"]: row for row in progress["stages"]}
        assert by_id["ic5_verify"]["effect_state"] == state
        assert by_id["ic5_verify"]["execution_state"] == execution_state
        assert by_id["second"]["effect_state"] == "VERIFIED"
    finally:
        owner.close_task_journal()


def test_progress_retains_earlier_causal_rejection_without_unbounded_stage_history():
    plan = RuntimePlan("Long task", "verify", nodes=[RuntimeNode("verify", "verify_action_effect")])
    recorder = TaskProgressRecorder(plan, plan.node_map())
    boundary = {"contract": CAUSAL_VERIFICATION_CONTRACT, "run_id": "run", "action_id": "action",
                "admissible": True, "physical_causality_proven": False}
    for index in range(10_000):
        changed = index != 3
        proof = causal_effect_verdict(boundary, before_satisfied=False, after_satisfied=changed, values_observed=True)
        recorder.record_action({"action_id": "action"})
        recorder.record_verifier("verify", {
            "schema_version": ACTION_EFFECT_VERIFICATION_SCHEMA, "causal_verification": proof,
            "reason": proof["reason"], "verified": changed,
        }, run_id="run", action_id="action")
    progress, verification = recorder.finish(ok=True)
    assert len(progress["stages"]) <= MAX_TASK_PROGRESS_STAGES
    assert progress["stages"][0]["effect_state"] == "REJECTED"
    assert progress["stages"][-1]["effect_state"] == "VERIFIED"
    assert progress["verified_rounds"] == 0 and verification["state"] == "REJECTED"


def test_public_progress_caps_rows_and_redacts_private_diagnostics():
    stage = {"round_index": 3, "stage_id": "step_2", "label": "确认结果", "execution_state": "failed",
             "effect_state": "UNKNOWN", "detail": r"source C:\private\capture.png", "frame_bytes": "excluded"}
    progress = public_task_progress({
        "target_rounds": 3, "completed_rounds": 2, "verified_rounds": 2, "overall_verdict": "partial",
        "stages": [stage] * 100,
    })
    assert len(progress["stages"]) == MAX_TASK_PROGRESS_STAGES
    assert all(row["detail"] == "[path redacted]" and "frame_bytes" not in row for row in progress["stages"])


def test_companion_announces_execution_end_for_unverified_completion(tmp_path):
    service = KoyoriCompanionService(KoyoriCompanionSettings(proactive_run_narration=True), base_dir=tmp_path)
    try:
        service.notify_workbench_event("run_completed", {"blueprint_name": "桌面任务", "effect_state": "UNVERIFIED"})
        assert "运行结束" in service.snapshot().bubble_text and "效果未证实" in service.snapshot().bubble_text
        assert "完成啦" not in service.snapshot().bubble_text
    finally:
        service.close()
