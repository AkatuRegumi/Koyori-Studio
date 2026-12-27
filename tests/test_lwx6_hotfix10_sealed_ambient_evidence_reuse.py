from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_examiner_no_longer_duplicates_live_ambient_graduation() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    assert "AL1 + AL2 + G2 Ambient Graduation" in source
    assert '"live_ambient_regraduation_performed": False' in source
    assert "[INHERITED AMBIENT EVIDENCE]" in source
    # The helper may remain for historical source readability, but the active exam
    # must not invoke or launch the Ambient target anymore.
    run_body = source[source.index("def _run_exam("):]
    assert "_run_ambient_observation_session(" not in run_body
    assert "_launch_target(project_root, target_artifact_dir, MODE_AMBIENT)" not in run_body
    assert "[AMBIENT SESSION" not in run_body
    assert "LWX6_FINAL_STABLE_SOURCE_SET_TWO_CANDIDATES_NOT_OBSERVED" not in run_body


def test_human_lane_still_exercises_real_shared_workflow_end_to_end() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    run_body = source[source.index("def _run_exam("):]
    for token in (
        "[SUBJECT A · HUMAN DEMONSTRATION]",
        "[COHORT 1 GROUNDED]" if False else "[MANUAL COHORT",
        "[CHECKPOINT] 完成 Candidate Grounding",
        "[RESTART / RESUME GATE]",
        "[VERIFICATION PREP]",
        "[ADMITTED]",
    ):
        assert token in run_body

    # Verification is emitted from one durable-total loop.  Historical coverage
    # must not require two *additional* runs after the examiner reaches the loop.
    assert "while current_verified_count < required_verified_count:" in run_body
    assert "verify_index = current_verified_count + 1" in run_body
    assert "[MANUAL VERIFY #{verify_index}]" in run_body
    assert "_verification_effect_with_durable_checkpoint(" in run_body
    for forbidden in (
        ".submit_grounding_review(",
        ".submit_candidate_grounding(",
        ".submit_demonstration_realization_review(",
        ".arm_candidate_verification(",
        ".submit_admission(",
    ):
        assert forbidden not in run_body


def test_ambient_shared_lwx_contract_remains_covered_by_current_tests() -> None:
    candidate_test = (ROOT / "tests" / "test_lwx6_hotfix9_candidate_source_provenance.py").read_text(encoding="utf-8")
    closure_bat = (ROOT / "scripts" / "run_v4340_lwx6_learning_workflow_section_closure_keep_open.bat").read_text(encoding="utf-8")
    assert "test_pre_hd10c_pure_ambient_candidate_is_classified_from_upstream_provenance" in candidate_test
    assert "SOURCE_AMBIENT" in candidate_test
    assert "test_al2_ambient_realization_bridge.py" in closure_bat
    assert "test_koyori_desktop_shell_a.py" in closure_bat


def test_active_closure_inherits_sealed_ambient_component_without_live_regraduation() -> None:
    examiner = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    closure_bat = (ROOT / "scripts" / "run_v4340_lwx6_learning_workflow_section_closure_keep_open.bat").read_text(encoding="utf-8")
    assert '"sealed_component": "AL1 + AL2 + G2 Ambient Graduation"' in examiner
    assert '"live_ambient_regraduation_performed": False' in examiner
    assert "[INHERITED AMBIENT EVIDENCE]" in examiner
    assert "test_al2_ambient_realization_bridge.py" in closure_bat
    assert "test_koyori_desktop_shell_a.py" in closure_bat
