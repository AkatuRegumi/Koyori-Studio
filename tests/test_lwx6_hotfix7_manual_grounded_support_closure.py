from __future__ import annotations

from pathlib import Path

from automation_studio.supervised_semantic_state_pair_recurrence_evidence import (
    MIN_INDEPENDENT_GROUNDED_SUBJECTS as HD9E_MIN_INDEPENDENT_GROUNDED_SUBJECTS,
)
from automation_studio.supervised_transition_support_semantic_effect_correspondence_evidence import (
    MIN_INDEPENDENT_GROUNDED_SUBJECTS as HD9G_MIN_INDEPENDENT_GROUNDED_SUBJECTS,
)
from tools.learning_workflow_ux_graduation_exam import (
    _manual_grounded_support_requirement,
    _manual_grounding_receipt_matches_semantics,
)

ROOT = Path(__file__).resolve().parents[1]


def test_manual_candidate_contract_requires_three_independent_grounded_subjects() -> None:
    assert HD9E_MIN_INDEPENDENT_GROUNDED_SUBJECTS == 3
    assert HD9G_MIN_INDEPENDENT_GROUNDED_SUBJECTS == 3
    assert _manual_grounded_support_requirement() == 3


def test_examiner_requires_three_grounded_recurrence_cohorts_not_one_batch_only() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    assert "manual_grounded_support_required = _manual_grounded_support_requirement()" in source
    assert "for cohort_index, manual_cohort_hint in enumerate(manual_cohort_hints, start=1):" in source
    assert "for episode_index in range(1, manual_batch_size + 1):" in source
    assert "[COHORT {cohort_index} GROUNDED]" in source
    assert "LWX6_MANUAL_INDEPENDENT_GROUNDED_SUPPORT_NOT_PROVEN" in source
    assert "LWX6_NEW_MANUAL_CANDIDATE_SUBJECT_NOT_OBSERVED_AFTER_GROUNDED_SUPPORT" in source
    assert "Candidate 仍可能不存在" in source


def test_examiner_can_verify_exact_existing_grounding_receipt_read_only() -> None:
    good = {
        "hd9b_projection": {
            "supervised_semantic_grounding_claims": [
                {
                    "human_semantic_label": "lwx_acceptance_open_hatch",
                    "human_transition_description": "open hatch",
                    "human_before_state_description": "hatch_closed",
                    "human_after_state_description": "hatch_open",
                }
            ]
        }
    }
    bad = {
        "hd9b_projection": {
            "supervised_semantic_grounding_claims": [
                {
                    "human_semantic_label": "wrong",
                    "human_transition_description": "open hatch",
                    "human_before_state_description": "hatch_closed",
                    "human_after_state_description": "hatch_open",
                }
            ]
        }
    }
    assert _manual_grounding_receipt_matches_semantics(good) is True
    assert _manual_grounding_receipt_matches_semantics(bad) is False

    controller = (ROOT / "automation_studio" / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
    assert "def grounding_review_receipt" in controller
    assert "CONTROL_GROUNDING_REVIEW_RECEIPT" in controller
    assert "submit_decision" not in controller.split("def grounding_review_receipt", 1)[1].split("def ", 1)[0]


def test_empty_workflow_explains_grounded_support_accumulation_instead_of_implying_loss() -> None:
    source = (ROOT / "automation_studio" / "learning_workflow_ui_model.py").read_text(encoding="utf-8")
    assert "仍在等待更多独立示教记录" in source
    assert "继续采集并审核新的学习证据" in source
