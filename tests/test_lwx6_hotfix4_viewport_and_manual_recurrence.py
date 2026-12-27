from __future__ import annotations

from pathlib import Path

from automation_studio.koyori_desktop_shell import _bounded_learning_control_center_size

ROOT = Path(__file__).resolve().parents[1]


def test_learning_control_center_size_is_bounded_by_available_desktop() -> None:
    assert _bounded_learning_control_center_size(1920, 1080) == (1100, 820)
    assert _bounded_learning_control_center_size(1174, 705) == (1100, 657)
    assert _bounded_learning_control_center_size(800, 600) == (752, 552)
    width, height = _bounded_learning_control_center_size(640, 480)
    assert width <= 640
    assert height <= 480


def test_advanced_learning_inspector_pages_are_vertically_scrollable() -> None:
    source = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    assert "QScrollArea" in source
    assert "make_scrollable_inspector_page" in source
    assert source.count("make_scrollable_inspector_page()") >= 5
    assert "setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)" in source
    assert "overview_json.setMaximumHeight(420)" in source
    assert "context_view.setMaximumHeight(320)" in source


def test_manual_graduation_uses_product_reported_recurrence_batch_and_unique_cohort_hint() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    assert 'manual_batch_size = ' in source
    assert '"automatic_batch_size"' in source
    assert "lwx6_manual_hatch_" in source
    assert "manual_cohort_hints" in source
    assert "for episode_index in range(1, manual_batch_size + 1):" in source
    assert "LWX6_MANUAL_DURABLE_EVIDENCE_NOT_OBSERVED" in source
    assert "cohort_hint_is_semantic_truth\": False" in source
    assert "workflow_completion_uses_count_delta\": False" in source
    assert "_set_target_active(manual_info, False)" in source


def test_hotfix4_does_not_move_learning_authority_into_shell_or_examiner() -> None:
    shell = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    examiner = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    forbidden_import_tokens = (
        "from automation_studio.runtime_plan.runner import",
        "from automation_studio.canonical_application_run_service import",
        "from automation_studio.input_ownership import",
        "import automation_studio.runtime_plan.runner",
    )
    for token in forbidden_import_tokens:
        assert token not in shell
        assert token not in examiner
    assert not (ROOT / "automation_studio" / "lwx_auto_review.py").exists()
    assert not (ROOT / "automation_studio" / "learning_workflow_store.py").exists()

