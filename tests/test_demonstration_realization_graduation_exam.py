from __future__ import annotations

from pathlib import Path

from tools.demonstration_realization_graduation_exam import (
    EXAM_CONTRACT,
    EXAM_SCHEMA,
    OBSERVATION_BLUEPRINT,
    evaluate_resume_durability,
    evaluate_scene_a_realization_progress,
)

ROOT = Path(__file__).resolve().parents[1]


def test_dr_graduation_scene_a_requires_new_approved_realization_review_and_existing_admission_install() -> None:
    before = {
        "realization_review_record_count": 3,
        "realization_review_approved_count": 2,
        "approved_admission_count": 5,
        "library_membership_install_count": 5,
    }
    after = {
        "realization_review_record_count": 4,
        "realization_review_approved_count": 3,
        "approved_admission_count": 6,
        "library_membership_install_count": 6,
    }
    result = evaluate_scene_a_realization_progress(before, after)
    assert result["ok"] is True
    assert result["approved_realization_review_delta"] == 1
    assert evaluate_scene_a_realization_progress(after, after)["ok"] is False
    assert evaluate_scene_a_realization_progress(before, {**after, "realization_review_approved_count": 2})["ok"] is False
    assert evaluate_scene_a_realization_progress(before, {**after, "library_membership_install_count": 5})["ok"] is False


def test_dr_graduation_exam_is_status_only_and_never_operates_dr_hd_or_runtime_authority() -> None:
    source = (ROOT / "tools" / "demonstration_realization_graduation_exam.py").read_text(encoding="utf-8")
    assert EXAM_SCHEMA in source
    assert EXAM_CONTRACT.startswith("independent_self_owned_external_target_examiner_")
    assert "CONTROL_HEALTH" in source
    assert "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS" in source
    assert "CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS" in source

    forbidden = (
        "CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT",
        "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT",
        "CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM",
        "CONTROL_GROUNDING_REVIEW_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM",
        "CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT",
        "CONTROL_COGNITION_SEMANTIC_COMPOSITION",
        "CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT",
        "CONTROL_SUBMIT_SAVED_BLUEPRINT",
        "RuntimePlanRunner",
        "run_minimal_runtime_plan",
        "InputService(",
        "pyautogui",
    )
    for token in forbidden:
        assert token not in source


def test_dr_graduation_uses_new_semantic_observation_asset_without_core_target_specific_branch() -> None:
    path = ROOT / OBSERVATION_BLUEPRINT.replace("\\", "/")
    text = path.read_text(encoding="utf-8")
    assert '"ui.indicator.active"' in text
    assert '"env.ui.indicator_control.v1"' in text
    assert '"target_rgb"' in text
    assert '"core_target_specific_branch": false' in text
    assert "ui.panel.open" not in text


def test_dr_graduation_launcher_runs_source_preflight_then_interactive_exam() -> None:
    path = ROOT / "scripts" / "run_demonstration_realization_graduation_exam_keep_open.bat"
    raw = path.read_bytes()
    assert raw.isascii()
    assert b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")
    text = raw.decode("ascii")
    assert ".venv\\Scripts\\python.exe" in text
    assert "tests\\test_demonstration_realization_graduation_exam.py" in text
    assert "tools\\demonstration_realization_graduation_exam.py" in text
    assert "run_hd" not in text.lower()


def test_dr_graduation_resume_requires_scene_a_durability_and_launcher_forwards_args() -> None:
    accepted = {
        "realization_review_record_count": 2,
        "realization_review_approved_count": 2,
        "approved_admission_count": 2,
        "library_membership_install_count": 2,
        "library_revision": 2,
    }
    assert evaluate_resume_durability(accepted, accepted)["ok"] is True
    assert evaluate_resume_durability(accepted, {**accepted, "library_revision": 1})["ok"] is False

    source = (ROOT / "tools" / "demonstration_realization_graduation_exam.py").read_text(encoding="utf-8")
    assert "--resume-report" in source
    launcher = (ROOT / "scripts" / "run_demonstration_realization_graduation_exam_keep_open.bat").read_text(encoding="ascii")
    assert '--project-root "%CD%" %*' in launcher
