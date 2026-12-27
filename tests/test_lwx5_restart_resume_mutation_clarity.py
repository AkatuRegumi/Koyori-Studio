from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.learning_workflow_orchestration import (
    STEP_ARM_EXISTING_HD12B_VERIFICATION,
    STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT,
    LearningWorkflowOrchestrationError,
)
from automation_studio.learning_workflow_resume_clarity import (
    LEARNING_WORKFLOW_RESUME_CLARITY_CONTRACT,
    LEARNING_WORKFLOW_RESUME_CLARITY_SCHEMA,
    choose_learning_workflow_resume_target,
    first_incomplete_stage,
    is_ambiguous_learning_mutation_exception,
    verify_mechanical_mutation_commit,
)
from automation_studio.learning_workflow_ui_model import build_learning_workflow_ui_model

ROOT = Path(__file__).resolve().parents[1]


def _subject(
    subject_id: str,
    *,
    stage: str = "realization",
    stage_status: str = "READY_MECHANICAL",
    workflow_state: str = "ACTIVE",
    step: str = STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT,
    review_id: str = "",
    arm_id: str = "",
) -> dict:
    rows = []
    status_by_stage = {
        "evidence": "COMPLETE",
        "semantic_grounding": "COMPLETE",
        "realization": "COMPLETE",
        "blueprint_review": "COMPLETE",
        "verification": "COMPLETE",
        "admission": "COMPLETE",
    }
    if workflow_state not in {"INSTALLED", "ADMISSION_REJECTED"}:
        reached = False
        for stage_id in status_by_stage:
            if stage_id == stage:
                reached = True
                status_by_stage[stage_id] = stage_status
            elif reached:
                status_by_stage[stage_id] = "BLOCKED"
    for stage_id, status in status_by_stage.items():
        details = {}
        if stage_id == "blueprint_review":
            details = {"review_id": review_id, "target_path": "C:/tmp/test.blueprint_v2.json" if review_id else ""}
        if stage_id == "verification":
            details = {"arm_id": arm_id, "blueprint_path": "C:/tmp/test.blueprint_v2.json"}
        rows.append({
            "stage_id": stage_id,
            "status": status,
            "summary": stage_id,
            "human_authority_required": status == "PENDING_HUMAN",
            "details": details,
        })
    return {
        "workflow_subject_id": subject_id,
        "identity_scope": "candidate_workflow",
        "workflow_state": workflow_state,
        "source_kind": "human_demonstration",
        "semantic_identity": {"intent_family": "open_panel", "environment_contract_id": "env.test"},
        "current_stage": stage,
        "stages": rows,
        "next_human_action": {
            "action_id": "review_blueprint_draft",
            "authority_kind": "human_judgment",
            "summary": "fixture action",
        },
        "mechanical_steps_before_human_action": [step] if step else [],
        "blocking_reasons": [],
        "linked_durable_facts": {
            "source_set_hash": "sha256:source",
            "proposal_id": "proposal.fixture",
            "resolution_id": "resolution.fixture",
            "review_id": review_id,
            "verification_arm_id": arm_id,
        },
    }


def _projection(*subjects: dict, current: dict | None = None) -> dict:
    values = [deepcopy(item) for item in subjects]
    return {
        "schema": "koyori_learning_workflow_projection_v0_1",
        "subjects": values,
        "current_subject": deepcopy(current if current is not None else (values[0] if values else {})),
        "facet_health": {},
        "evidence_summary": {},
    }


def test_lwx5_resume_is_derived_from_durable_projection_and_skips_terminal_subjects() -> None:
    terminal = _subject("subject.terminal", workflow_state="INSTALLED", stage="admission", step="")
    blocked = _subject("subject.blocked", stage="verification", stage_status="BLOCKED", step="")
    actionable = _subject("subject.actionable", stage="blueprint_review", stage_status="PENDING_HUMAN", step="")
    projection = _projection(terminal, blocked, actionable, current=terminal)
    resume = choose_learning_workflow_resume_target(projection)
    assert resume["schema"] == LEARNING_WORKFLOW_RESUME_CLARITY_SCHEMA
    assert resume["contract"] == LEARNING_WORKFLOW_RESUME_CLARITY_CONTRACT
    assert resume["workflow_subject_id"] == "subject.actionable"
    assert resume["resume_stage_id"] == "blueprint_review"
    assert resume["resume_stage_status"] == "PENDING_HUMAN"
    assert resume["selection_reason"] == "derived_restart_safe_resume_target"
    assert resume["persistent_resume_state_created"] is False
    assert resume["count_delta_completion_used"] is False


def test_lwx5_resume_preserves_explicit_existing_subject_selection() -> None:
    first = _subject("subject.first", stage="realization")
    second = _subject("subject.second", stage="verification", stage_status="PENDING_HUMAN", step="")
    resume = choose_learning_workflow_resume_target(
        _projection(first, second), preferred_subject_id="subject.second"
    )
    assert resume["workflow_subject_id"] == "subject.second"
    assert resume["selection_reason"] == "preserved_explicit_subject_selection"


def test_lwx5_first_incomplete_stage_uses_canonical_stage_order() -> None:
    subject = _subject("subject.stage", stage="verification", stage_status="PENDING_HUMAN", step="")
    subject["current_stage"] = "bogus-ui-cache"
    stage = first_incomplete_stage(subject)
    assert stage["stage_id"] == "verification"
    assert stage["status"] == "PENDING_HUMAN"


def test_lwx5_ui_model_uses_restart_safe_resume_target_when_no_local_selection_exists() -> None:
    terminal = _subject("subject.terminal", workflow_state="INSTALLED", stage="admission", step="")
    active = _subject("subject.active", stage="semantic_grounding", stage_status="PENDING_HUMAN", step="")
    ui = build_learning_workflow_ui_model(_projection(terminal, active, current=terminal))
    assert ui["selected_subject"]["workflow_subject_id"] == "subject.active"
    assert ui["resume"]["resume_stage_id"] == "semantic_grounding"
    assert ui["resume"]["derived_from_durable_projection"] is True


def test_lwx5_ambiguous_transport_classifier_does_not_hide_explicit_resident_rejection() -> None:
    assert is_ambiguous_learning_mutation_exception(TimeoutError("timed out")) is True
    assert is_ambiguous_learning_mutation_exception(ConnectionResetError("reset")) is True
    explicit = RuntimeError(
        "KOYORI_RESIDENT_CONTROL_REJECTED:operation:EXPLICIT_POLICY_REJECTED:{}"
    )
    assert is_ambiguous_learning_mutation_exception(explicit) is False


def test_lwx5_exact_durable_commit_verifier_accepts_only_expected_lineage_advancement() -> None:
    before = _subject("subject.one")
    after_draft = _subject(
        "subject.one", stage="blueprint_review", stage_status="PENDING_HUMAN", step="", review_id="review.created"
    )
    draft_verdict = verify_mechanical_mutation_commit(
        before_subject=before,
        after_subject=after_draft,
        step_id=STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT,
    )
    assert draft_verdict["committed"] is True
    assert draft_verdict["durable_fact_id"] == "review.created"

    before_arm = _subject(
        "subject.one", stage="verification", stage_status="PENDING_HUMAN",
        step=STEP_ARM_EXISTING_HD12B_VERIFICATION, review_id="review.created",
    )
    after_arm = _subject(
        "subject.one", stage="verification", stage_status="PENDING_HUMAN",
        step="", review_id="review.created", arm_id="arm.created",
    )
    arm_verdict = verify_mechanical_mutation_commit(
        before_subject=before_arm,
        after_subject=after_arm,
        step_id=STEP_ARM_EXISTING_HD12B_VERIFICATION,
    )
    assert arm_verdict["committed"] is True
    assert arm_verdict["durable_fact_id"] == "arm.created"

    wrong = deepcopy(after_arm)
    wrong["workflow_subject_id"] = "subject.other"
    assert verify_mechanical_mutation_commit(
        before_subject=before_arm, after_subject=wrong, step_id=STEP_ARM_EXISTING_HD12B_VERIFICATION
    )["committed"] is False


def test_lwx5_controller_recovers_timeout_commit_from_durable_truth_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _subject("subject.timeout")
    after = _subject(
        "subject.timeout", stage="blueprint_review", stage_status="PENDING_HUMAN", step="", review_id="review.timeout"
    )
    projections = iter((_projection(before), _projection(after)))
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
        mutation_reconcile_timeout_s=0.0,
    )
    monkeypatch.setattr(controller, "learning_workflow_projection", lambda: next(projections))
    submit_count = 0

    def timeout_once(**_kwargs):
        nonlocal submit_count
        submit_count += 1
        raise TimeoutError("reply timed out after durable commit")

    monkeypatch.setattr(controller, "author_demonstration_realization_draft", timeout_once)
    result = controller.prepare_learning_workflow_mechanical_step(workflow_subject_id="subject.timeout")
    assert submit_count == 1
    assert result["prepared"] is True
    assert result["outcome_clarity"] == "COMMITTED_DURABLE_RECOVERY"
    assert result["transport_reply_received"] is False
    assert result["durable_commit_confirmed"] is True
    assert result["recovered_from_durable_truth"] is True
    assert result["automatic_retry_performed"] is False
    assert result["safe_to_repeat_now"] is False


def test_lwx5_controller_never_retries_when_timeout_outcome_remains_unclear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _subject("subject.unclear")
    projections = iter((_projection(before), _projection(before)))
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
        mutation_reconcile_timeout_s=0.0,
    )
    monkeypatch.setattr(controller, "learning_workflow_projection", lambda: next(projections))
    submit_count = 0

    def timeout_once(**_kwargs):
        nonlocal submit_count
        submit_count += 1
        raise TimeoutError("reply timed out")

    monkeypatch.setattr(controller, "author_demonstration_realization_draft", timeout_once)
    result = controller.prepare_learning_workflow_mechanical_step(workflow_subject_id="subject.unclear")
    assert submit_count == 1
    assert result["prepared"] is False
    assert result["outcome_clarity"] == "OUTCOME_UNCLEAR"
    assert result["automatic_retry_performed"] is False
    assert result["safe_to_repeat_now"] is False


def test_lwx5_normal_reply_without_durable_advance_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _subject("subject.noadvance")
    projections = iter((_projection(before), _projection(before)))
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    monkeypatch.setattr(controller, "learning_workflow_projection", lambda: next(projections))
    monkeypatch.setattr(controller, "author_demonstration_realization_draft", lambda **_kwargs: {"materialized": True})
    with pytest.raises(LearningWorkflowOrchestrationError, match="DURABLE_WORKFLOW_DID_NOT_ADVANCE"):
        controller.prepare_learning_workflow_mechanical_step(workflow_subject_id="subject.noadvance")


def test_lwx5_desktop_shell_marks_ambiguous_learning_mutations_as_unconfirmed_not_failed() -> None:
    source = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    for token in (
        "derived_restart_safe_resume_target",
        "已根据保存的学习记录定位到第一个未完成的阶段",
        "mutation_outcome_unclear_subject_id",
        "show_learning_mutation_exception",
        "没有收到后台确认，无法判断提交是否成功",
        "不会自动重试需要人工授权的动作",
        'show_learning_mutation_exception("真实输入提交失败", exc)',
        'show_learning_mutation_exception("能力入库失败", exc)',
        'show_learning_mutation_exception("草稿审核提交失败", exc)',
        "automatic_retry_performed",
    ):
        assert token in source or token in (ROOT / "automation_studio" / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
