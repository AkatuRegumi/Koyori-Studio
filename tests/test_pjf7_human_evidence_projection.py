from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

from automation_studio.human_evidence_projection import (
    SOURCE_CANONICAL_RUN,
    SOURCE_GAMEPLAY_PREFLIGHT,
    SOURCE_VERIFIED_GAMEPLAY_SKILL,
    STATUS_IN_PROGRESS,
    STATUS_NEEDS_ATTENTION,
    STATUS_READY,
    STATUS_SUCCESS,
    human_evidence_authority_facts,
    project_canonical_run_human_evidence,
    project_gameplay_preflight_human_evidence,
    project_verified_gameplay_skill_human_evidence,
    render_human_summary_text,
)


def test_pjf7_canonical_success_is_human_readable_without_claiming_game_effect() -> None:
    raw = {
        "found": True,
        "run": {
            "run_id": "run-success",
            "lifecycle_state": "SUCCEEDED",
            "terminal_reason": "completed",
            "source_blueprint_path": "C:/fixture/action.blueprint_v2.json",
            "runner_status": {
                "status": "completed",
                "detail": "completed",
            },
            "result_summary": {
                "ok": True,
                "run_state": "completed",
            },
            "receipt_summary": {
                "phase": "finished",
                "ok": True,
                "run_state": "completed",
                "identity_match": True,
                "standard_compiler": True,
                "unique_runner": True,
                "second_runner": False,
            },
        },
    }
    original = deepcopy(raw)

    projection = project_canonical_run_human_evidence(raw)

    assert projection.source_kind == SOURCE_CANONICAL_RUN
    assert projection.status == STATUS_SUCCESS
    assert projection.title == "操作已执行完成"
    assert "游戏内语义效果仍以独立的后验观察/验证结果为准" in projection.summary
    assert projection.technical_details["lifecycle_state"] == "SUCCEEDED"
    assert projection.technical_details["unique_runner"] is True
    assert projection.technical_details["second_runner"] is False
    assert projection.raw_evidence == original
    assert projection.raw_evidence_sha256.startswith("sha256:")
    assert raw == original

    human = render_human_summary_text(projection)
    assert "操作已执行完成" in human
    assert "查看游戏效果是否已确认" in human
    assert "receipt_summary" not in human


def test_pjf7_canonical_compile_failure_explains_what_happened_and_keeps_exact_code() -> None:
    projection = project_canonical_run_human_evidence(
        {
            "found": True,
            "run": {
                "run_id": "run-compile-failed",
                "lifecycle_state": "FAILED",
                "terminal_reason": "compile_failed",
                "receipt_summary": {
                    "phase": "compile",
                    "ok": False,
                    "error": "Blueprint compile rejected",
                    "failure_provenance": {
                        "error_code": "BLUEPRINT_PORT_TYPE_MISMATCH",
                        "error_detail": "node=a output=data input=exec",
                    },
                },
            },
        }
    )

    assert projection.status == STATUS_NEEDS_ATTENTION
    assert projection.title == "这次操作还没有开始"
    assert "Saved Blueprint 没有通过标准编译" in projection.summary
    assert projection.next_actions[0].label == "检查 Blueprint 配置"
    assert (
        projection.technical_details["failure_code"]
        == "BLUEPRINT_PORT_TYPE_MISMATCH"
    )
    assert "node=a" in projection.technical_details["failure_detail"]


def test_pjf7_canonical_running_state_is_progress_not_success() -> None:
    projection = project_canonical_run_human_evidence(
        {
            "run": {
                "run_id": "run-live",
                "lifecycle_state": "RUNNING",
                "terminal_reason": "",
            }
        }
    )

    assert projection.status == STATUS_IN_PROGRESS
    assert projection.title == "正在执行"
    assert projection.next_actions == ()


def test_pjf7_preflight_ready_becomes_user_meaning_not_internal_code() -> None:
    projection = project_gameplay_preflight_human_evidence(
        {
            "ready": True,
            "errors": [],
            "goal_count": 2,
            "window_target_status": "BOUND_RESOLVED",
            "window_target_profile_id": "dnf-window",
            "observation_mode": "ON_DEMAND",
            "permission_profile_id": "practice.dnf",
            "permission_revision": 4,
        }
    )

    assert projection.source_kind == SOURCE_GAMEPLAY_PREFLIGHT
    assert projection.status == STATUS_READY
    assert projection.title == "已经可以开始"
    assert projection.next_actions[0].label == "开始一次测试"
    assert projection.technical_details["window_target_status"] == "BOUND_RESOLVED"


def test_pjf7_preflight_failure_maps_known_blocker_and_preserves_all_raw_blockers() -> None:
    projection = project_gameplay_preflight_human_evidence(
        {
            "ready": False,
            "errors": [
                {
                    "code": "WINDOW_TARGET_NOT_RESOLVED",
                    "detail": "UNBOUND",
                },
                {
                    "code": "OBSERVATION_NOT_CONFIGURED",
                    "detail": "DISABLED",
                },
            ],
            "goal_count": 1,
            "window_target_status": "UNBOUND",
            "observation_mode": "DISABLED",
        }
    )

    assert projection.status == STATUS_NEEDS_ATTENTION
    assert projection.title == "当前游戏窗口还没有准备好"
    assert projection.next_actions[0].label == "重新绑定游戏窗口"
    assert projection.next_actions[1].label == "再处理其余 1 项"
    blockers = projection.technical_details["blockers"]
    assert blockers[0]["code"] == "WINDOW_TARGET_NOT_RESOLVED"
    assert blockers[1]["code"] == "OBSERVATION_NOT_CONFIGURED"


def test_pjf7_verified_gameplay_success_distinguishes_verified_from_admitted() -> None:
    result = {
        "ok": True,
        "stage": "verified_pending_review",
        "candidate": {
            "candidate_id": "gameplay.skill.candidate.demo",
            "status": "VERIFIED_PENDING_REVIEW",
            "capability_id": "capability.gameplay.attack",
            "display_name": "普通攻击",
            "body_action_ref": "body.attack.a",
            "physical_control": "a",
            "semantic_contract": {
                "effect_signature": {
                    "scene_path": "enemy.hp",
                    "operator": "delta_lt",
                    "expected": 0,
                }
            },
        },
        "run": {
            "run_id": "run-verify",
            "lifecycle_state": "SUCCEEDED",
            "terminal_reason": "completed",
        },
        "postcondition_verification": {
            "observed": True,
            "fresh_observation": True,
            "source_run_id": "run-verify",
        },
        "human_review_required": True,
        "learned_capability_mutated": False,
    }

    projection = project_verified_gameplay_skill_human_evidence(result)

    assert projection.source_kind == SOURCE_VERIFIED_GAMEPLAY_SKILL
    assert projection.status == STATUS_SUCCESS
    assert projection.title == "动作效果已验证"
    assert "还没有写入 LearnedCapability" in projection.summary
    assert projection.next_actions[0].label == "审核并保存已验证技能"
    assert projection.technical_details["postcondition_observed"] is True
    assert projection.technical_details["fresh_observation"] is True
    assert projection.technical_details["learned_capability_mutated"] is False


def test_pjf7_precondition_failure_explicitly_says_no_real_input_was_submitted() -> None:
    projection = project_verified_gameplay_skill_human_evidence(
        {
            "ok": False,
            "stage": "precondition_verification",
            "reason": "VERIFIED_GAMEPLAY_SKILL_PRECONDITION_NOT_SATISFIED",
            "precondition_verification": [
                {
                    "scene_path": "enemy.present",
                    "operator": "truthy",
                    "expected": None,
                    "actual": False,
                    "satisfied": False,
                    "fresh_scene": True,
                }
            ],
            "canonical_submission_performed": False,
            "candidate_created": False,
            "learned_capability_mutated": False,
        }
    )

    assert projection.status == STATUS_NEEDS_ATTENTION
    assert projection.title == "动作前条件未满足"
    assert "没有提交 canonical run" in projection.summary
    assert "没有发送真实输入" in projection.summary
    assert "enemy.present" in projection.summary
    assert projection.technical_details["canonical_submission_performed"] is False
    assert projection.technical_details["precondition_verification"][0]["satisfied"] is False


def test_pjf7_postcondition_failure_does_not_mislabel_transport_success_as_game_success() -> None:
    projection = project_verified_gameplay_skill_human_evidence(
        {
            "ok": False,
            "stage": "postcondition_verification",
            "reason": "VERIFIED_GAMEPLAY_SKILL_POSTCONDITION_NOT_OBSERVED",
            "run": {
                "run_id": "run-action-ok-effect-unknown",
                "lifecycle_state": "SUCCEEDED",
                "terminal_reason": "completed",
            },
            "postcondition_verification": {
                "observed": False,
                "fresh_observation": True,
                "source_run_id": "run-action-ok-effect-unknown",
                "reason": "EXPECTED_EFFECT_NOT_OBSERVED",
            },
            "candidate_created": False,
            "learned_capability_mutated": False,
        }
    )

    assert projection.status == STATUS_NEEDS_ATTENTION
    assert projection.title == "动作已执行，但游戏效果还没有被确认"
    assert "没有把它当成已验证技能" in projection.summary
    assert projection.technical_details["run_lifecycle_state"] == "SUCCEEDED"
    assert projection.technical_details["postcondition_observed"] is False


def test_pjf7_admitted_skill_has_separate_human_state() -> None:
    projection = project_verified_gameplay_skill_human_evidence(
        {
            "ok": True,
            "stage": "admitted",
            "candidate": {
                "candidate_id": "gameplay.skill.candidate.demo",
                "status": "ADMITTED",
                "capability_id": "capability.gameplay.attack",
                "display_name": "普通攻击",
            },
            "admission": {
                "learned_capability_library_mutated": True,
            },
        }
    )

    assert projection.status == STATUS_SUCCESS
    assert projection.title == "技能已保存"
    assert projection.next_actions[0].label == "在 Gameplay 中使用这个技能"


def test_pjf7_gameplay_surface_presents_human_summary_before_raw_json() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert 'QPushButton("检查是否可以开始", input_method_group)' in source
    assert 'QPushButton("开始一次测试", input_method_group)' in source
    assert 'diagnostics_tabs.addTab(human_summary_output, "结果")' in source
    assert 'diagnostics_tabs.addTab(technical_details_output, "详情")' in source
    assert 'diagnostics_tabs.addTab(raw_run_output, "JSON")' in source
    assert source.index('diagnostics_tabs.addTab(human_summary_output') < source.index('diagnostics_tabs.addTab(raw_run_output')

    assert "project_gameplay_preflight_human_evidence(preflight)" in source
    assert "project_canonical_run_human_evidence(" in source
    assert "project_verified_gameplay_skill_human_evidence(" in source
    assert "raw_run_output.setPlainText" in source


def test_pjf7_projection_authority_is_read_only_and_runtime_neutral() -> None:
    assert human_evidence_authority_facts() == {
        "data_only": True,
        "human_projection_authority": True,
        "canonical_fact_mutation_authority": False,
        "project_state_mutation_authority": False,
        "asset_mutation_authority": False,
        "admission_mutation_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }

    source_path = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "human_evidence_projection.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    assert not {
        name for name in imported if name.startswith("automation_studio.")
    }

    source = source_path.read_text(encoding="utf-8")
    for forbidden in (
        "RuntimePlanRunner(",
        "InputService(",
        "CaptureService(",
        "ReviewedLearnedCapabilityAdmissionService(",
        "submit_saved_blueprint(",
    ):
        assert forbidden not in source
