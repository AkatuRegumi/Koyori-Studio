from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.learning_workflow_acceptance import (
    LEARNING_WORKFLOW_ACCEPTANCE_CONTRACT,
    LEARNING_WORKFLOW_ACCEPTANCE_SCHEMA,
    LearningWorkflowAcceptanceError,
    evaluate_learning_workflow_pair_acceptance,
    evaluate_learning_workflow_subject_acceptance,
    find_new_exact_subject,
)
from automation_studio.learning_workflow_projection import (
    SOURCE_AMBIENT,
    SOURCE_HUMAN,
    STAGE_ORDER,
    STATUS_COMPLETE,
)

ROOT = Path(__file__).resolve().parents[1]


def _complete_subject(subject_id: str, source_kind: str, intent: str, suffix: str) -> dict:
    return {
        "workflow_subject_id": subject_id,
        "identity_scope": "candidate_workflow",
        "workflow_state": "INSTALLED",
        "source_kind": source_kind,
        "semantic_identity": {
            "intent_family": intent,
            "human_semantic_labels": [intent],
            "environment_contract_id": f"env.test.{suffix}",
            "before_human_literal": "false",
            "after_human_literal": "true",
        },
        "current_stage": "admission",
        "completed_stages": list(STAGE_ORDER),
        "stages": [
            {
                "stage_id": stage_id,
                "status": STATUS_COMPLETE,
                "summary": f"{stage_id} complete",
                "human_authority_required": False,
                "details": {},
            }
            for stage_id in STAGE_ORDER
        ],
        "next_human_action": {"action_id": "none", "authority_kind": "none", "summary": "complete"},
        "mechanical_steps_before_human_action": [],
        "blocking_reasons": [],
        "linked_durable_facts": {
            "source_set_hash": f"sha256:{suffix * 8}",
            "assessment_id": f"assessment.{suffix}",
            "proposal_id": f"proposal.{suffix}",
            "resolution_id": f"resolution.{suffix}",
            "review_id": f"review.{suffix}",
            "reviewed_blueprint_sha256": f"sha256:{suffix * 10}",
            "verification_arm_id": f"arm.{suffix}",
            "verified_evidence_binding_id": f"binding.{suffix}",
            "admission_id": f"admission.{suffix}",
        },
    }


def _projection(*subjects: dict, failed_facet: bool = False) -> dict:
    return {
        "schema": "koyori_learning_workflow_projection_v0_1",
        "subjects": [deepcopy(item) for item in subjects],
        "facet_health": {
            "candidate_status": {"ok": not failed_facet, "error": "fixture" if failed_facet else ""},
            "admission_pending": {"ok": True, "error": ""},
        },
    }


def test_lwx6_two_independent_source_kinds_close_the_same_six_stage_shape() -> None:
    human = _complete_subject("lwx.human.new", SOURCE_HUMAN, "open_hatch", "a")
    ambient = _complete_subject("lwx.ambient.new", SOURCE_AMBIENT, "activate_beacon", "b")
    result = evaluate_learning_workflow_pair_acceptance(
        _projection(human, ambient),
        baseline_subject_ids=["lwx.old"],
        human_intent_family="open_hatch",
        ambient_intent_family="activate_beacon",
    )
    assert result["schema"] == LEARNING_WORKFLOW_ACCEPTANCE_SCHEMA
    assert result["contract"] == LEARNING_WORKFLOW_ACCEPTANCE_CONTRACT
    assert result["ok"] is True
    assert result["independent_subject_ids"] is True
    assert result["independent_source_kinds"] is True
    assert result["same_canonical_stage_shape"] is True
    assert result["all_six_stages_complete"] is True
    assert result["count_delta_completion_used"] is False
    assert result["workflow_truth_store_created"] is False
    assert result["runner_authority"] is False
    assert result["input_authority"] is False
    assert result["admission_authority"] is False


def test_lwx6_subject_acceptance_requires_new_exact_durable_lineage_not_counts() -> None:
    subject = _complete_subject("lwx.new", SOURCE_HUMAN, "open_hatch", "c")
    accepted = evaluate_learning_workflow_subject_acceptance(
        subject,
        expected_source_kind=SOURCE_HUMAN,
        expected_intent_family="open_hatch",
        baseline_subject_ids=["lwx.old"],
    )
    assert accepted["ok"] is True
    assert accepted["exact_subject_identity_used"] is True
    assert accepted["exact_durable_lineage_used"] is True
    assert accepted["count_delta_completion_used"] is False

    reused = evaluate_learning_workflow_subject_acceptance(
        subject,
        expected_source_kind=SOURCE_HUMAN,
        expected_intent_family="open_hatch",
        baseline_subject_ids=["lwx.new"],
    )
    assert reused["ok"] is False
    assert "SUBJECT_MUST_BE_NEW_RELATIVE_TO_ACCEPTANCE_BASELINE" in reused["failures"]


def test_lwx6_incomplete_or_missing_lineage_fails_closed() -> None:
    subject = _complete_subject("lwx.bad", SOURCE_AMBIENT, "activate_beacon", "d")
    subject["stages"][4]["status"] = "PENDING_HUMAN"
    subject["workflow_state"] = "ACTIVE"
    subject["linked_durable_facts"]["admission_id"] = ""
    result = evaluate_learning_workflow_subject_acceptance(
        subject,
        expected_source_kind=SOURCE_AMBIENT,
        expected_intent_family="activate_beacon",
    )
    assert result["ok"] is False
    assert any(item.startswith("INCOMPLETE_CANONICAL_STAGES:") for item in result["failures"])
    assert "WORKFLOW_STATE_NOT_INSTALLED" in result["failures"]
    assert any(item.startswith("DURABLE_LINEAGE_INCOMPLETE:") for item in result["failures"])


def test_lwx6_pair_rejects_failed_read_facets_and_ambiguous_exact_subject_match() -> None:
    human = _complete_subject("lwx.human.new", SOURCE_HUMAN, "open_hatch", "e")
    ambient = _complete_subject("lwx.ambient.new", SOURCE_AMBIENT, "activate_beacon", "f")
    result = evaluate_learning_workflow_pair_acceptance(
        _projection(human, ambient, failed_facet=True),
        baseline_subject_ids=[],
        human_intent_family="open_hatch",
        ambient_intent_family="activate_beacon",
    )
    assert result["ok"] is False
    assert any(item.startswith("READ_FACETS_FAILED:") for item in result["failures"])

    duplicate = deepcopy(human)
    duplicate["workflow_subject_id"] = "lwx.human.second"
    with pytest.raises(LearningWorkflowAcceptanceError, match="LWX6_EXACT_SUBJECT_AMBIGUOUS"):
        find_new_exact_subject(
            _projection(human, duplicate),
            baseline_subject_ids=[],
            expected_source_kind=SOURCE_HUMAN,
            expected_intent_family="open_hatch",
        )


def test_lwx6_acceptance_examiner_is_read_only_toward_koyori_product_authority() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    target_source = (ROOT / "tools" / "learning_workflow_ux_acceptance_target.py").read_text(encoding="utf-8")
    for forbidden in (
        ".submit_grounding_review(",
        ".submit_candidate_grounding(",
        ".submit_candidate_review(",
        ".author_demonstration_realization_draft(",
        ".author_ambient_realization_draft(",
        ".submit_demonstration_realization_review(",
        ".arm_approved_demonstration_realization_verification(",
        ".submit_saved_blueprint(",
        ".submit_admission(",
    ):
        assert forbidden not in source
    assert "from automation_studio" not in target_source
    assert "import automation_studio" not in target_source
    assert "examiner_dispatched_product_input" in source
    assert "count_delta_completion_used" in source
    assert "normal_user_learning_workflow_surface_required" in source


def test_lwx6_observation_assets_are_normal_blueprint_v2_test_assets() -> None:
    manual_path = ROOT / "examples" / "koyori_lwx6_manual_hatch_semantic_observation.blueprint_v2.json"
    ambient_path = ROOT / "examples" / "koyori_lwx6_ambient_beacon_semantic_observation.blueprint_v2.json"
    manual = load_blueprint_v2(manual_path)
    ambient = load_blueprint_v2(ambient_path)
    assert manual.name == "Koyori LWX6 Manual Hatch Semantic Observation"
    assert ambient.name == "Koyori LWX6 Ambient Beacon Semantic Observation"
    assert manual.settings.get("real_input") is False
    assert ambient.settings.get("real_input") is False
    manual_text = manual_path.read_text(encoding="utf-8")
    ambient_text = ambient_path.read_text(encoding="utf-8")
    assert "env.ui.lwx_acceptance_manual_hatch.v1" in manual_text
    assert "ui.acceptance.hatch.open" in manual_text
    assert "env.ui.lwx_acceptance_ambient_beacon.v1" in ambient_text
    assert "ui.acceptance.beacon.active" in ambient_text
    assert '"core_target_specific_branch": false' in manual_text
    assert '"core_target_specific_branch": false' in ambient_text


def test_lwx6_normal_user_surface_is_explicitly_primary_and_inspectors_remain_routed() -> None:
    source = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    for token in (
        "选择一项能力，查看当前阶段",
        "点击「前往处理」打开对应页面",
        "涉及审核、授权或入库时，需要你亲自确认",
        'tabs.addTab(workflow_tab, "学习工作流")',
        "自动准备并前往",
        "前往处理",
        "技术详情",
    ):
        assert token in source
