from __future__ import annotations

from pathlib import Path

from tools.human_demonstration_learning_chapter_graduation_exam import (
    EXAM_CONTRACT,
    EXAM_SCHEMA,
    evaluate_admission_progress,
    evaluate_negative,
    evaluate_restart,
    evaluate_scene_b,
)

ROOT = Path(__file__).resolve().parents[1]


def test_graduation_exam_evaluators_require_admission_restart_positive_reuse_and_negative_no_execution() -> None:
    before = {"process_id": 10, "approved_admission_count": 2, "library_membership_install_count": 2}
    after = {"process_id": 10, "approved_admission_count": 3, "library_membership_install_count": 3}
    assert evaluate_admission_progress(before, after)["ok"] is True
    assert evaluate_admission_progress(after, after)["ok"] is False

    restarted = {"process_id": 11, "approved_admission_count": 3, "library_membership_install_count": 3}
    assert evaluate_restart(after, restarted)["ok"] is True
    assert evaluate_restart(after, {**restarted, "process_id": 10})["ok"] is False
    assert evaluate_restart(after, {**restarted, "library_membership_install_count": 1})["ok"] is False

    # Stable Resident host identity is stronger than PID because Windows may reuse
    # a just-freed PID during an immediate orderly restart.
    before_identity = {**after, "host_id": "host-a", "host_epoch": "epoch-a"}
    same_pid_fresh_host = {
        **restarted,
        "process_id": 10,
        "host_id": "host-b",
        "host_epoch": "epoch-b",
    }
    restart_eval = evaluate_restart(before_identity, same_pid_fresh_host)
    assert restart_eval["ok"] is True
    assert restart_eval["process_changed"] is False
    assert restart_eval["host_id_changed"] is True
    assert restart_eval["host_epoch_changed"] is True
    assert evaluate_restart(before_identity, {**same_pid_fresh_host, "host_id": "host-a", "host_epoch": "epoch-a"})["ok"] is False

    assert evaluate_scene_b({"panel_open": True, "open_transition_count": 1, "o_keydown_count": 1})["ok"] is True
    assert evaluate_scene_b({"panel_open": True, "open_transition_count": 0, "o_keydown_count": 0})["ok"] is False

    assert evaluate_negative({"panel_open": True, "o_keydown_count": 0, "close_transition_count": 0})["ok"] is True
    assert evaluate_negative({"panel_open": False, "o_keydown_count": 1, "close_transition_count": 1})["ok"] is False


def test_graduation_exam_is_examiner_only_not_hd_or_execution_or_registry_orchestration() -> None:
    source = (ROOT / "tools" / "human_demonstration_learning_chapter_graduation_exam.py").read_text(encoding="utf-8")
    assert EXAM_SCHEMA in source
    assert EXAM_CONTRACT.startswith("independent_self_owned_unknown_scene_examiner_")

    # Allowed product reads are aggregate health and HD12C admission status only.
    assert "CONTROL_HEALTH" in source
    assert "CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS" in source

    forbidden = (
        "CONTROL_HUMAN_DEMONSTRATION_BEGIN",
        "CONTROL_HUMAN_DEMONSTRATION_END",
        "CONTROL_GROUNDING_REVIEW_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM",
        "CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT",
        "CONTROL_COGNITION_SEMANTIC_COMPOSITION",
        "CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT",
        "CONTROL_SUBMIT_SAVED_BLUEPRINT",
        "LearnedCapabilityRegistryRepository",
        "LearnedCapabilitySemanticIndexRepository",
        "compile_saved_blueprint_product",
        "RuntimePlanRunner",
        "run_minimal_runtime_plan",
        "InputService(",
        "pyautogui",
    )
    for token in forbidden:
        assert token not in source


def test_graduation_exam_host_keeps_private_scene_identity_out_of_product_request_surface() -> None:
    source = (ROOT / "tools" / "human_demonstration_learning_chapter_graduation_exam.py").read_text(encoding="utf-8")
    assert 'HOST_TITLE = "Koyori Human Demonstration Graduation Target"' in source
    assert '"scene_private": scene' in source
    assert '"skin_private": int(skin)' in source
    # Private scene/skin are written only to examiner-owned host state; there is no
    # normal-product request containing either key.
    assert 'client.request(' in source
    for operation in ("CONTROL_HEALTH", "CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS"):
        assert operation in source


def test_graduation_exam_launcher_is_ascii_crlf_and_runs_focused_preflight_before_interactive_exam() -> None:
    path = ROOT / "scripts" / "run_human_demonstration_learning_chapter_graduation_exam_keep_open.bat"
    raw = path.read_bytes()
    assert raw.isascii()
    assert b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")
    text = raw.decode("ascii")
    assert ".venv\\Scripts\\python.exe" in text
    assert "tests\\test_human_demonstration_learning_chapter_graduation_exam.py" in text
    assert "tools\\human_demonstration_learning_chapter_graduation_exam.py" in text
    assert "run_hd" not in text.lower()
