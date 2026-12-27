from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.human_evidence_projection import (
    STATUS_NEEDS_ATTENTION,
    STATUS_SUCCESS,
    project_verified_gameplay_skill_human_evidence,
    render_human_summary_text,
)


ROOT = Path(__file__).resolve().parents[1]


def _verified_transition_payload(*, observed: bool = True) -> dict:
    return {
        "ok": bool(observed),
        "stage": (
            "verified_pending_review"
            if observed
            else "postcondition_verification"
        ),
        "reason": (
            ""
            if observed
            else "SCENE_POSTCONDITION_NOT_OBSERVED"
        ),
        "candidate": {
            "candidate_id": "gameplay.skill.candidate.a15",
            "status": "VERIFIED_PENDING_REVIEW",
            "capability_id": "capability.gameplay.attack",
            "display_name": "普通攻击",
            "body_action_ref": "body.attack.x",
            "physical_control": "x",
            "semantic_contract": {
                "effect_signature": {
                    "kind": "verified_scene_state_transition",
                    "scene_path": "measurements.target_meter_empty_coverage.value",
                    "operator": "delta_gt",
                    "expected": 0.1,
                }
            },
        },
        "run": {
            "run_id": "run.a15",
            "lifecycle_state": "SUCCEEDED",
            "terminal_reason": "completed",
        },
        "postcondition_verification": {
            "observed": bool(observed),
            "reason": (
                "SCENE_POSTCONDITION_OBSERVED"
                if observed
                else "SCENE_POSTCONDITION_NOT_OBSERVED"
            ),
            "fresh_observation": True,
            "source_run_id": "run.a15",
            "scene_path": "measurements.target_meter_empty_coverage.value",
            "operator": "delta_gt",
            "expected": 0.1,
            "actual": 0.35753676470588236,
            "before_actual": 0.0033088235294117647,
            "after_actual": 0.3608455882352941,
            "transition_delta": 0.35753676470588236,
            "transition": True,
            "path_found": True,
        },
        "human_review_required": True,
        "learned_capability_mutated": False,
    }


def test_a15_verified_transition_surfaces_before_after_delta_in_human_summary() -> None:
    raw = _verified_transition_payload(observed=True)
    original = deepcopy(raw)

    projection = project_verified_gameplay_skill_human_evidence(raw)
    human = render_human_summary_text(projection)

    assert projection.status == STATUS_SUCCESS
    assert projection.title == "动作效果已验证"
    assert "measurements.target_meter_empty_coverage.value" in human
    assert "0.0033088235294117647 → 0.3608455882352941" in human
    assert "变化 0.35753676470588236" in human
    assert "验证条件 delta_gt 0.1" in human
    assert "条件已满足" in human

    technical = projection.technical_details
    assert technical["verification_scene_path"] == (
        "measurements.target_meter_empty_coverage.value"
    )
    assert technical["verification_operator"] == "delta_gt"
    assert technical["verification_expected"] == 0.1
    assert technical["verification_before_actual"] == 0.0033088235294117647
    assert technical["verification_after_actual"] == 0.3608455882352941
    assert technical["verification_transition_delta"] == 0.35753676470588236
    assert technical["verification_transition"] is True

    # Human projection remains read-only and preserves source value semantics.
    assert raw == original


def test_a15_failed_transition_shows_observed_change_without_claiming_success() -> None:
    raw = _verified_transition_payload(observed=False)
    raw["postcondition_verification"]["actual"] = 0.02
    raw["postcondition_verification"]["after_actual"] = 0.023308823529411765
    raw["postcondition_verification"]["transition_delta"] = 0.02

    projection = project_verified_gameplay_skill_human_evidence(raw)
    human = render_human_summary_text(projection)

    assert projection.status == STATUS_NEEDS_ATTENTION
    assert projection.title == "动作已执行，但游戏效果还没有被确认"
    before = raw["postcondition_verification"]["before_actual"]
    after = raw["postcondition_verification"]["after_actual"]
    assert f"{before} → {after}" in human
    assert "变化 0.02" in human
    assert "条件未满足" in human
    assert "已验证技能" in human


def test_a15_non_transition_effect_still_surfaces_human_observed_value() -> None:
    raw = _verified_transition_payload(observed=True)
    raw["candidate"]["semantic_contract"]["effect_signature"] = {
        "kind": "verified_scene_state_transition",
        "scene_path": "enemy.present",
        "operator": "eq",
        "expected": False,
    }
    raw["postcondition_verification"] = {
        "observed": True,
        "reason": "SCENE_POSTCONDITION_OBSERVED",
        "fresh_observation": True,
        "source_run_id": "run.a15",
        "scene_path": "enemy.present",
        "operator": "eq",
        "expected": False,
        "actual": False,
        "before_actual": None,
        "after_actual": False,
        "transition_delta": None,
        "transition": False,
        "path_found": True,
    }

    projection = project_verified_gameplay_skill_human_evidence(raw)
    human = render_human_summary_text(projection)

    assert "enemy.present：false" in human
    assert "验证条件 eq false" in human


def test_a15_gameplay_surface_has_normal_human_outcome_projection_outside_advanced_tabs() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert 'QGroupBox("结果 / 验证", dialog)' in source
    assert "outcome_summary_output.setPlainText(human_text)" in source
    assert "human_summary_output.setPlainText(human_text)" in source
    assert source.index('QGroupBox("结果 / 验证", dialog)') < source.index(
        'QGroupBox("高级 · 练习许可、目标与预算", dialog)'
    )

    outcome_slice = source.split(
        'outcome_group = QGroupBox("结果 / 验证", dialog)',
        1,
    )[1].split(
        "# -------------------------------------------------------------- setup",
        1,
    )[0]
    for forbidden in (
        "controller.",
        "RuntimePlanRunner(",
        "InputService(",
        "CaptureService(",
        "save_blueprint_v2(",
    ):
        assert forbidden not in outcome_slice
