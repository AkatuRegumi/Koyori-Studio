from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.learning_workflow_orchestration import (
    LEARNING_WORKFLOW_ORCHESTRATION_CONTRACT,
    LEARNING_WORKFLOW_ORCHESTRATION_SCHEMA,
    STEP_ARM_EXISTING_HD12B_VERIFICATION,
    STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT,
    LearningWorkflowOrchestrationError,
    build_learning_workflow_mechanical_plan,
    deterministic_workflow_draft_path,
    exact_workflow_subject,
)
from automation_studio.learning_workflow_ui_model import build_learning_workflow_ui_model


ROOT = Path(__file__).resolve().parents[1]


def _subject(
    *,
    subject_id: str = "lwx.subject.fixture",
    source_kind: str = "human_demonstration",
    step: str = STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT,
    review_id: str = "",
    arm_id: str = "",
    review_status: str = "BLOCKED",
    binding_id: str = "",
    next_action: str = "review_blueprint_draft",
) -> dict:
    return {
        "workflow_subject_id": subject_id,
        "identity_scope": "candidate_workflow",
        "workflow_state": "ACTIVE",
        "source_kind": source_kind,
        "semantic_identity": {
            "intent_family": "open_panel",
            "environment_contract_id": "env.ui.panel.v1",
        },
        "current_stage": "realization",
        "completed_stages": ["evidence", "semantic_grounding"],
        "stages": [
            {"stage_id": "evidence", "status": "COMPLETE", "details": {}},
            {"stage_id": "semantic_grounding", "status": "COMPLETE", "details": {}},
            {"stage_id": "realization", "status": "READY_MECHANICAL", "details": {}},
            {
                "stage_id": "blueprint_review",
                "status": review_status,
                "details": {
                    "review_id": review_id,
                    "target_path": "C:/tmp/open_panel.blueprint_v2.json" if review_id else "",
                },
            },
            {
                "stage_id": "verification",
                "status": "PENDING_HUMAN" if review_status == "COMPLETE" else "BLOCKED",
                "details": {"arm_id": arm_id, "blueprint_path": "C:/tmp/open_panel.blueprint_v2.json"},
            },
            {"stage_id": "admission", "status": "BLOCKED", "details": {}},
        ],
        "next_human_action": {
            "action_id": next_action,
            "authority_kind": "human_judgment",
            "summary": "human action fixture",
        },
        "mechanical_steps_before_human_action": [step] if step else [],
        "blocking_reasons": [],
        "linked_durable_facts": {
            "source_set_hash": "sha256:source-fixture",
            "assessment_id": "assessment.fixture",
            "proposal_id": "proposal.fixture",
            "resolution_id": "resolution.fixture",
            "review_id": review_id,
            "verification_arm_id": arm_id,
            "verified_evidence_binding_id": binding_id,
        },
    }


def _projection(subject: dict) -> dict:
    return {
        "schema": "koyori_learning_workflow_projection_v0_1",
        "subjects": [deepcopy(subject)],
        "current_subject": deepcopy(subject),
        "facet_health": {},
        "evidence_summary": {},
    }


def test_lwx4_manual_realization_plan_is_exact_lineage_and_deterministic(tmp_path: Path) -> None:
    subject = _subject()
    plan = build_learning_workflow_mechanical_plan(
        _projection(subject), workflow_subject_id=subject["workflow_subject_id"], project_root=tmp_path
    )
    assert plan["schema"] == LEARNING_WORKFLOW_ORCHESTRATION_SCHEMA
    assert plan["contract"] == LEARNING_WORKFLOW_ORCHESTRATION_CONTRACT
    assert plan["step_count"] == 1
    step = plan["steps"][0]
    assert step["step_id"] == STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT
    assert step["resolution_id"] == "resolution.fixture"
    assert step["source_set_hash"] == "sha256:source-fixture"
    assert Path(step["target_path"]) == deterministic_workflow_draft_path(tmp_path, subject)
    assert Path(step["target_path"]).parent == tmp_path / "generated_blueprints"
    assert plan["semantic_judgment_authority"] is False
    assert plan["real_input_run_authority"] is False
    assert plan["admission_authority"] is False
    assert plan["runner_authority"] is False


def test_lwx4_never_uses_list_position_or_ambient_inference_for_mechanical_realization(tmp_path: Path) -> None:
    wanted = _subject(subject_id="lwx.subject.wanted")
    other = _subject(subject_id="lwx.subject.other", step="")
    projection = {"subjects": [other, wanted], "current_subject": other}
    assert exact_workflow_subject(projection, "lwx.subject.wanted")["workflow_subject_id"] == "lwx.subject.wanted"
    ambient = _subject(source_kind="ambient_learning")
    with pytest.raises(LearningWorkflowOrchestrationError, match="AMBIENT_CAUSAL_REALIZATION"):
        build_learning_workflow_mechanical_plan(
            _projection(ambient), workflow_subject_id=ambient["workflow_subject_id"], project_root=tmp_path
        )
    with pytest.raises(LearningWorkflowOrchestrationError, match="EXACT_IDENTITY_NOT_UNIQUE"):
        exact_workflow_subject({"subjects": [wanted, wanted]}, wanted["workflow_subject_id"])


def test_lwx4_verification_arm_plan_requires_explicitly_approved_dr4_and_no_existing_arm(tmp_path: Path) -> None:
    approved = _subject(
        step=STEP_ARM_EXISTING_HD12B_VERIFICATION,
        review_id="dr4.review.fixture",
        review_status="COMPLETE",
        next_action="authorize_canonical_verification_run",
    )
    plan = build_learning_workflow_mechanical_plan(
        _projection(approved), workflow_subject_id=approved["workflow_subject_id"], project_root=tmp_path
    )
    assert plan["steps"][0]["step_id"] == STEP_ARM_EXISTING_HD12B_VERIFICATION
    assert plan["steps"][0]["review_id"] == "dr4.review.fixture"

    not_approved = _subject(
        step=STEP_ARM_EXISTING_HD12B_VERIFICATION,
        review_id="dr4.review.fixture",
        review_status="PENDING_HUMAN",
    )
    with pytest.raises(LearningWorkflowOrchestrationError, match="EXPLICITLY_APPROVED"):
        build_learning_workflow_mechanical_plan(
            _projection(not_approved), workflow_subject_id=not_approved["workflow_subject_id"], project_root=tmp_path
        )


def test_lwx4_controller_materializes_one_mechanical_step_then_rereads_exact_subject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _subject()
    after = _subject(step="", review_id="dr4.review.created", review_status="PENDING_HUMAN")
    projections = iter((_projection(before), _projection(after)))
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    monkeypatch.setattr(controller, "learning_workflow_projection", lambda: next(projections))
    observed = {}

    def fake_author(**kwargs):
        observed.update(kwargs)
        return {"materialized": True, "review_id": "dr4.review.created"}

    monkeypatch.setattr(controller, "author_demonstration_realization_draft", fake_author)
    monkeypatch.setattr(controller, "submit_saved_blueprint", lambda **_kwargs: pytest.fail("must not run"))
    monkeypatch.setattr(controller, "submit_admission", lambda **_kwargs: pytest.fail("must not admit"))
    result = controller.prepare_learning_workflow_mechanical_step(
        workflow_subject_id=before["workflow_subject_id"]
    )
    assert result["prepared"] is True
    assert result["executed_step"]["step_id"] == STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT
    assert observed["source_set_hash"] == "sha256:source-fixture"
    assert observed["source_capability_candidate_grounding_resolution_id"] == "resolution.fixture"
    assert Path(observed["target_path"]).parent == tmp_path / "generated_blueprints"
    assert result["after_subject"]["linked_durable_facts"]["review_id"] == "dr4.review.created"
    assert result["human_authority_crossed"] is False
    assert result["real_input_submitted"] is False
    assert result["admission_submitted"] is False


def test_lwx4_controller_arms_existing_hd12b_without_running_or_admitting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _subject(
        step=STEP_ARM_EXISTING_HD12B_VERIFICATION,
        review_id="dr4.review.fixture",
        review_status="COMPLETE",
        next_action="authorize_canonical_verification_run",
    )
    after = _subject(
        step="",
        review_id="dr4.review.fixture",
        arm_id="hd12b.arm.fixture",
        review_status="COMPLETE",
        next_action="authorize_canonical_verification_run",
    )
    projections = iter((_projection(before), _projection(after)))
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    monkeypatch.setattr(controller, "learning_workflow_projection", lambda: next(projections))
    observed = {}

    def fake_arm(**kwargs):
        observed.update(kwargs)
        return {"arm_id": "hd12b.arm.fixture"}

    monkeypatch.setattr(controller, "arm_approved_demonstration_realization_verification", fake_arm)
    monkeypatch.setattr(controller, "submit_saved_blueprint", lambda **_kwargs: pytest.fail("must not run"))
    monkeypatch.setattr(controller, "submit_admission", lambda **_kwargs: pytest.fail("must not admit"))
    result = controller.prepare_learning_workflow_mechanical_step(
        workflow_subject_id=before["workflow_subject_id"]
    )
    assert observed["review_id"] == "dr4.review.fixture"
    assert observed["blueprint_root"] == tmp_path
    assert result["after_subject"]["linked_durable_facts"]["verification_arm_id"] == "hd12b.arm.fixture"
    assert result["real_input_submitted"] is False
    assert result["admission_submitted"] is False


def test_lwx4_ui_model_requires_mechanical_preparation_before_human_navigation_and_routes_admission() -> None:
    mechanical = _projection(_subject())
    ui = build_learning_workflow_ui_model(mechanical)
    assert ui["mechanical_preparation"]["enabled"] is True
    assert ui["mechanical_preparation"]["button_label"] == "自动准备并前往"
    assert ui["next_action"]["enabled"] is False
    assert ui["next_action"]["requires_mechanical_preparation"] is True

    admission = _subject(step="", next_action="approve_or_reject_capability_admission")
    admission["current_stage"] = "admission"
    admission["next_human_action"]["authority_kind"] = "human_admission_authority"
    ui = build_learning_workflow_ui_model(_projection(admission))
    assert ui["next_action"]["recommended_inspector_route"] == "verification_admission"
    assert ui["mechanical_preparation"]["enabled"] is False
    assert ui["next_action"]["enabled"] is True


def test_lwx4_desktop_shell_orchestrates_only_mechanical_prep_and_exact_inspector_selection() -> None:
    source = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    ast.parse(source)
    for token in (
        'workflow_prepare_button = QPushButton("自动准备并前往"',
        "controller.prepare_learning_workflow_mechanical_step(",
        "def _route_exact_workflow_subject_to_inspector(",
        "exact_workflow_subject(projection, workflow_subject_id)",
        "refresh_grounding_queue()",
        "refresh_candidates()",
        "refresh_realization_reviews(update_output=False)",
        "refresh_verification()",
        "controller.build_hd10d_review_template(selected)",
        "不会代你判断动作含义、审核蓝图、发送真实输入或批准入库",
    ):
        assert token in source
    assert "workflow_prepare_button.clicked.connect(prepare_learning_workflow_mechanical_step)" in source
    # Existing human-authority actions remain separate explicit handlers/buttons.
    assert "run_once_button.clicked.connect(run_saved_blueprint_real_input)" in source
    assert 'realization_approve.clicked.connect(lambda: submit_realization_review("approve"))' in source
    assert 'approve_button.clicked.connect(lambda: submit_hd10e("approve"))' in source
