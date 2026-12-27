from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from tools.human_demonstration_learning_chapter_graduation_exam import (
    evaluate_admission_progress,
    evaluate_negative,
    evaluate_restart,
    evaluate_scene_b,
)
from automation_studio.resident_conversation_window import (
    _compose_teaching_reply,
    _teaching_dispatch_assistant_message,
)

from tools.koyori_final_closure_acceptance_exam import (
    FINAL_CLOSURE_EXAM_CONTRACT,
    FINAL_CLOSURE_EXAM_SCHEMA,
)


ROOT = Path(__file__).resolve().parents[1]


def test_final_closure_queue_is_empty_and_bc3_is_sealed() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)
    assert "## BC3 — OCR → UnifiedPerception / SceneState Adapter" not in active
    assert "Backend Capability Queue is empty after BC3 user-local seal." in active
    assert "STATUS: BLOCKED — TEACHING SEMANTIC UNDERSTANDING SOURCE CANDIDATE / USER-LOCAL SOURCE GATE PENDING" in active
    assert ledger.count("BC3 OCR → UnifiedPerception / SceneState Adapter — SEALED") == 1



def test_final_closure_examiner_direct_script_bootstraps_repo_imports(tmp_path: Path) -> None:
    script = ROOT / "tools" / "koyori_final_closure_acceptance_exam.py"
    result = subprocess.run(
        [sys.executable, "-B", str(script), "--help"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Koyori final product closure acceptance examiner" in result.stdout



def test_final_closure_live_launcher_preflights_normal_resident_before_examiner() -> None:
    raw = (ROOT / "tools" / "run_koyori_final_closure_acceptance_live_keep_open.bat").read_bytes()
    text = raw.decode("utf-8")
    assert 'koyori_resident_ctl.bat" health' in text
    assert "start_koyori_resident_background.bat" in text
    assert "start_koyori_resident_conversation_keep_open.bat" in text
    assert text.index('koyori_resident_ctl.bat" health') < text.index("koyori_final_closure_acceptance_exam.py")
    assert "No closure evidence was consumed" in text


def test_final_closure_conversation_module_imports_current_guided_teaching_contract() -> None:
    result = subprocess.run(
        [sys.executable, "-B", "-c", "import automation_studio.resident_conversation_window"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    source = (ROOT / "automation_studio" / "resident_conversation_window.py").read_text(
        encoding="utf-8"
    )
    assert "from automation_studio.guided_teaching_operation_contract import (" in source
    assert "OP_HUMAN_REVIEW_HANDOFF" in source
    assert "guided_teaching_action_contract import (\n    OP_HUMAN_REVIEW_HANDOFF" not in source


def test_final_closure_teaching_start_gives_a_human_next_step_instead_of_gtp5_jargon() -> None:
    message = _teaching_dispatch_assistant_message(
        "teaching_session_start",
        {"reason": "explicit_start"},
    )
    assert "教学已经开始" in message
    assert "直接告诉我" in message
    assert "GTP5" not in message

    existing = _teaching_dispatch_assistant_message(
        "teaching_demonstration_begin",
        {"assistant_message": "开始了，我正在观察第一遍演示。"},
    )
    assert existing == "开始了，我正在观察第一遍演示。"



def test_final_closure_teaching_reply_can_surface_model_understanding_without_claiming_execution() -> None:
    factual = _teaching_dispatch_assistant_message("teaching_session_start", {})
    assert "GTP5" not in factual
    assert "dispatch" not in factual
    assert "直接告诉我" in factual

    combined = _compose_teaching_reply(
        "明白，你想再演示一遍。",
        "开始了，我正在观察第 2/3 遍演示。",
    )
    assert combined == "明白，你想再演示一遍。\n开始了，我正在观察第 2/3 遍演示。"



def test_final_closure_ordinary_conversation_hides_engineering_jargon() -> None:
    source = (
        ROOT / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")

    for leaked_ui_text in (
        "教学执行上下文（GTP4，仅绑定，不执行）",
        "提交 GTP4 绑定",
        "SA1 → SA2/SC4 → canonical product path",
        "不会直接重放旧 RuntimePlan",
        "canonical run policy",
        "本轮 Teaching Turn 已准入",
        "正在通过 GTP5 dispatch",
    ):
        assert leaked_ui_text not in source

    assert "教学执行环境（只绑定，不会自动执行）" in source
    assert "结合当前教学状态理解你这一句话" in source
    assert "重新检查当前状态、适用条件和本次权限" in source


def test_final_closure_examiner_reuses_existing_live_exam_semantics() -> None:
    assert FINAL_CLOSURE_EXAM_SCHEMA.endswith("_v0_1")
    assert "examiner_only_two_independent_real_scenes" in FINAL_CLOSURE_EXAM_CONTRACT
    assert evaluate_admission_progress(
        {"approved_admission_count": 1, "library_membership_install_count": 1},
        {"approved_admission_count": 2, "library_membership_install_count": 2},
    )["ok"] is True
    assert evaluate_restart(
        {
            "process_id": 10,
            "host_id": "host-a",
            "host_epoch": "epoch-a",
            "library_membership_install_count": 2,
        },
        {
            "process_id": 10,
            "host_id": "host-b",
            "host_epoch": "epoch-b",
            "library_membership_install_count": 2,
        },
    )["ok"] is True
    assert evaluate_scene_b(
        {"panel_open": True, "open_transition_count": 1, "o_keydown_count": 1}
    )["ok"] is True
    assert evaluate_negative(
        {"panel_open": True, "o_keydown_count": 0, "close_transition_count": 0}
    )["ok"] is True


def test_final_closure_examiner_has_no_product_mutation_or_execution_authority() -> None:
    source = (
        ROOT / "tools" / "koyori_final_closure_acceptance_exam.py"
    ).read_text(encoding="utf-8")

    for forbidden in (
        "CONTROL_HUMAN_DEMONSTRATION_BEGIN",
        "CONTROL_HUMAN_DEMONSTRATION_END",
        "CONTROL_GROUNDING_REVIEW_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM",
        "CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT",
        "CONTROL_INSTALLED_SKILL_INVOKE",
        "CONTROL_SUBMIT_SAVED_BLUEPRINT",
        "LearnedCapabilityRegistryRepository",
        "LearnedCapabilitySemanticIndexRepository",
        "RuntimePlanRunner",
        "CanonicalApplicationRunService(",
        "InputService(",
        "pyautogui",
    ):
        assert forbidden not in source

    assert "user_entered_internal_ids_paths_json" in source
    assert '"examiner_mutated_product_state": False' in source
    assert '"examiner_invoked_runner": False' in source
    assert '"examiner_dispatched_input": False' in source
    assert "ordinary Conversation" in source
    assert "enable its 教学模式" in source
    assert "deliberately vary your wording" in source
    assert "natural_language_variation_required" in source
    assert "do not type capability/workflow ids" in source


def test_final_closure_normal_product_surfaces_are_natural_language_first_and_existing_owner_only() -> None:
    conversation = (
        ROOT / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")
    teaching = (
        ROOT / "automation_studio" / "guided_teaching_conversation_mode.py"
    ).read_text(encoding="utf-8")
    installed = (
        ROOT / "automation_studio" / "installed_skill_product.py"
    ).read_text(encoding="utf-8")

    assert "CONTROL_KOYORI_CHAT" in conversation
    assert "CONTROL_INSTALLED_SKILL_PREVIEW" in conversation
    assert "CONTROL_INSTALLED_SKILL_INVOKE" in conversation
    assert "teaching_mode" in conversation
    assert "operation_payload_proposal" in teaching
    assert "teaching_subject" in teaching
    assert "match_installed_skill_request" in installed
    assert "normal_user_internal_identity_hidden" in installed

    for forbidden in (
        "RuntimePlanRunner(",
        "InputService(",
        "LearnedCapabilityRegistryRepository(",
        "LearnedCapabilitySemanticIndexRepository(",
    ):
        assert forbidden not in installed
