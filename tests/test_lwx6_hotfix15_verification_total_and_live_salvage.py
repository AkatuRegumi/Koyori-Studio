from __future__ import annotations

import inspect
from pathlib import Path

from tools import learning_workflow_ux_graduation_exam as exam
from tools import learning_workflow_ux_live_salvage as salvage

ROOT = Path(__file__).resolve().parents[1]


def test_examiner_uses_required_durable_total_not_two_additional_runs() -> None:
    source = inspect.getsource(exam._run_exam)
    assert "required_verified_count = 2" in source
    assert "while current_verified_count < required_verified_count" in source
    assert "verify_index = current_verified_count + 1" in source
    assert "for verify_index in (1, 2):" not in source
    assert "observed_count >= required_verified_count" in source
    assert "no additional canonical run is required" in source


def test_live_salvage_exact_subject_selection_is_identity_bound() -> None:
    projection = {
        "subjects": [
            {
                "workflow_subject_id": "lwx.subject.other",
                "source_kind": "human_demonstration",
                "semantic_identity": {"intent_family": "other"},
            },
            {
                "workflow_subject_id": "lwx.subject.target",
                "source_kind": "human_demonstration",
                "semantic_identity": {"intent_family": salvage.MANUAL_INTENT},
            },
        ]
    }
    found = salvage._find_exact_subject(projection)
    assert found["workflow_subject_id"] == "lwx.subject.target"


def test_live_salvage_is_read_only_and_requires_terminal_durable_facts() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_live_salvage.py").read_text(encoding="utf-8")
    for token in (
        "exact_subject_installed",
        "all_six_stage_acceptance_ok",
        "verified_transition_run_count_satisfies_contract",
        "library_membership_installed",
        "three_independent_grounded_support_subjects",
        "fresh_resident_started_after_dr4_review",
        '"read_only": True',
    ):
        assert token in source
    for forbidden in (
        ".submit_candidate_grounding(",
        ".submit_demonstration_realization_review(",
        ".arm_candidate_verification(",
        ".arm_approved_demonstration_realization_verification(",
        ".submit_admission(",
        "canonical_product_run",
        "dispatch_input",
    ):
        assert forbidden not in source
