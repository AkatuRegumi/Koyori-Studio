from __future__ import annotations

"""Current mutable boundary contract for Verified Gameplay Skill workbench wiring.

This file is intentionally version-independent.  Historical V4.500 capability
evidence must not depend on exact spelling in today's mutable workbench source,
while the current product boundary still keeps the same no-direct-promotion /
no-direct-runtime safety assertions.
"""

from pathlib import Path

from automation_studio.gameplay_trial_workbench import project_gameplay_goal_options
from tests.support.source_contracts import call_names, function_calling


def test_verified_gameplay_workbench_current_boundary_exposes_verify_then_review_not_direct_promotion() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    assert 'QPushButton("验证动作效果…", editor)' in source
    assert 'QPushButton("审核已验证技能…", editor)' in source
    assert "controller.verify_gameplay_skill(" in source
    assert "controller.approve_verified_gameplay_skill(" in source
    assert "VERIFIED_PENDING_REVIEW" in source
    assert "确认将下列已验证技能加入能力库吗" in source
    assert "ReviewedLearnedCapabilityAdmissionService(" not in source
    binding = (Path(__file__).resolve().parents[1] / "automation_studio" / "verified_gameplay_skill_binding.py").read_text(encoding="utf-8")
    assert "admission_service: ReviewedLearnedCapabilityAdmissionService" in binding
    assert "self._admission.admit(admission_payload, review_owner=self)" in binding

    verify_start = source.index("def verify_selected_gameplay_skill")
    verify_end = source.index("def guarded", verify_start)
    verify_source = source[verify_start:verify_end]
    for operator in ("delta_gt", "delta_gte", "delta_lt", "delta_lte"):
        assert operator in verify_source

    goal_callback = function_calling(source, "project_gameplay_goal_options", "goal_choice.addItem")
    assert "project_gameplay_goal_options" in call_names(goal_callback)
    for operator in ("delta_gt", "delta_gte", "delta_lt", "delta_lte"):
        projection = project_gameplay_goal_options(
            {"choices": [{
                "capability_id": "approved.skill",
                "selectable_for_pp1": True,
                "effect_signature": {"kind": "verified_scene_state_transition", "scene_path": "measurements.value", "operator": operator, "expected": 0.0},
                "applicability": {"allowed_goal_intents": ["perform"], "composition_family": "interaction"},
                "side_effect_policy": "SEND_INPUT",
            }]},
            {"capability_ids": ["approved.skill"]},
        )
        assert projection["option_count"] == 1
        assert projection["options"][0]["operator"] == operator
        assert projection["options"][0]["scene_path"] == "measurements.value"
        assert projection["options"][0]["expected"] == 0.0
        assert projection["semantic_truth_source"] == "learned_capability_registry"
        assert projection["execution_authority"] is False

    for forbidden in (
        "InputService(",
        "RuntimePlanRunner(",
        "runner.run(",
        "LearnedCapabilityRegistryRepository(",
    ):
        assert forbidden not in verify_source

    # Current Gameplay Trial also productizes the existing generic scalar meter
    # observer without moving Capture/Runner/Input authority into Qt.
    assert 'QPushButton("制作数值条观察器…", setup_group)' in source
    assert "controller.author_gameplay_meter_observation_profile(**request)" in source
    assert '"mode": "generic_rgb_coverage_meter"' in source
    assert "gameplay_io_author_meter_observation:CONTROL_UNKNOWN_OPERATION" in source
    assert "创建并应用到按需观察" in source
    assert "measurements.<测量名称>.value" in source
    for forbidden in (
        "ObserverRuntimeRegistry(",
        "UnifiedPerceptionSceneSource(",
        "RuntimePlanRunner(",
        "InputService(",
    ):
        assert forbidden not in source

    # Current Real Gameplay Trial safety defaults: acceptance is single-pass and
    # continuous operation is explicit/budget-bound with pacing.
    assert "PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS" in source
    assert "PRACTICE_COMPLETION_BUDGET_BOUND" in source
    assert '"max_session_duration_ms": 30_000' in source
    assert '"max_actions": 1' in source
    assert '"max_failures": 0' in source
    assert "DEFAULT_TRIAL_PACING_MS = 1_000" in source
    assert '"verified_gameplay_form_memory": {}' in source
    assert 'state["verified_gameplay_form_memory"][body_action_ref]' in source

    # S3.2 real-machine acceptance found that the modal combo text could keep
    # the open-time false/true label after a newer Fresh Preview.  The modal
    # must refresh only its human projection while preserving the selected
    # canonical semantic paths; execution freshness still belongs to the
    # existing verifier/precondition path.
    assert "selected_effect_path = scene_path_edit.text().strip()" in verify_source
    assert "selected_pre_path = pre_scene_path_edit.text().strip()" in verify_source
    assert "fresh_preview_observation_facts()" in verify_source
    assert "effect_fact_choice.clear()" in verify_source
    assert "pre_fact_choice.clear()" in verify_source
    assert "select_fact(effect_fact_choice, selected_effect_path)" in verify_source
    assert "select_fact(pre_fact_choice, selected_pre_path)" in verify_source
    assert "scene_path_edit.setText(selected_effect_path)" in verify_source
    assert "pre_scene_path_edit.setText(selected_pre_path)" in verify_source
    assert "modal_semantic_timer = QTimer(semantics)" in verify_source
    assert "refresh_modal_semantic_labels_from_published" in verify_source
    assert "自动显示后台已发布的场景状态" in verify_source
