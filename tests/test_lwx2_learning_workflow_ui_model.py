from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from automation_studio.learning_workflow_ui_model import (
    LEARNING_WORKFLOW_UI_MODEL_CONTRACT,
    LEARNING_WORKFLOW_UI_MODEL_SCHEMA,
    build_learning_workflow_ui_model,
)


ROOT = Path(__file__).resolve().parents[1]


def _projection(subjects: list[dict[str, Any]], *, current_index: int = 0) -> dict[str, Any]:
    current = subjects[current_index] if subjects else None
    return {
        "schema": "koyori_learning_workflow_projection_v0_1",
        "ok": True,
        "subjects": subjects,
        "current_subject": current,
        "evidence_summary": {"source_count": 3, "pending_grounding_review_count": 0, "candidate_count": len(subjects)},
        "facet_health": {"candidate_pending": {"ok": True, "error": ""}},
    }


def _subject(*, subject_id: str, source_kind: str, action_id: str, current_stage: str = "verification") -> dict[str, Any]:
    stage_ids = ["evidence", "semantic_grounding", "realization", "blueprint_review", "verification", "admission"]
    stages = []
    for stage_id in stage_ids:
        if stage_id in {"evidence", "semantic_grounding", "realization", "blueprint_review"}:
            status = "COMPLETE"
        elif stage_id == current_stage:
            status = "PENDING_HUMAN"
        else:
            status = "BLOCKED"
        stages.append(
            {
                "stage_id": stage_id,
                "status": status,
                "summary": f"summary:{stage_id}",
                "human_authority_required": status == "PENDING_HUMAN",
            }
        )
    return {
        "workflow_subject_id": subject_id,
        "identity_scope": "candidate_workflow",
        "workflow_state": "ACTIVE",
        "source_kind": source_kind,
        "semantic_identity": {
            "intent_family": "activate_lamp" if source_kind == "ambient_learning" else "open_panel",
            "environment_contract_id": "env.fixture.v1",
            "before_human_literal": "off",
            "after_human_literal": "on",
        },
        "current_stage": current_stage,
        "stages": stages,
        "next_human_action": {
            "action_id": action_id,
            "authority_kind": "human_judgment",
            "summary": "Explicit human decision required.",
        },
        "mechanical_steps_before_human_action": ["arm_existing_hd12b_verification"] if current_stage == "verification" else [],
        "blocking_reasons": ["causal_binding_verification"] if current_stage == "verification" else [],
    }


def test_lwx2_ui_model_is_readonly_compact_and_routes_human_authority_without_executing_it() -> None:
    subject = _subject(
        subject_id="lwx.subject.ambient",
        source_kind="ambient_learning",
        action_id="authorize_canonical_verification_run",
    )
    model = build_learning_workflow_ui_model(_projection([subject]))
    assert model["schema"] == LEARNING_WORKFLOW_UI_MODEL_SCHEMA
    assert model["contract"] == LEARNING_WORKFLOW_UI_MODEL_CONTRACT
    assert model["selected_subject"]["display_name"] == "activate_lamp · 旁观学习"
    assert len(model["stage_rows"]) == 6
    assert model["stage_rows"][4]["badge"] == "● 需要你"
    assert model["next_action"]["recommended_inspector_route"] == "verification_admission"
    # Forward-compatible LWX4 behavior: the human action remains correctly routed,
    # but it is not clickable until the already-projected mechanical prerequisite is prepared.
    assert model["next_action"]["enabled"] is False
    assert model["next_action"]["requires_mechanical_preparation"] is True
    assert model["mechanical_steps_before_human_action"][0]["label"] == "绑定已审核蓝图以准备验证"
    assert model["blocking_reasons"] == ["causal_binding_verification"]
    for key in (
        "persistent_state_created",
        "mutation_authority",
        "automatic_review_authority",
        "automatic_real_input_authority",
        "automatic_admission_authority",
        "blueprint_authority",
        "runtime_plan_authority",
        "runner_authority",
        "capture_authority",
        "input_authority",
        "registry_mutation_authority",
    ):
        assert model[key] is False


def test_lwx2_subject_switch_is_exact_identity_and_source_neutral() -> None:
    manual = _subject(
        subject_id="lwx.subject.manual",
        source_kind="human_demonstration",
        action_id="review_blueprint_draft",
        current_stage="blueprint_review",
    )
    ambient = _subject(
        subject_id="lwx.subject.ambient",
        source_kind="ambient_learning",
        action_id="confirm_causal_primitive",
        current_stage="realization",
    )
    projection = _projection([manual, ambient])
    ambient_model = build_learning_workflow_ui_model(projection, selected_subject_id="lwx.subject.ambient")
    assert [item["workflow_subject_id"] for item in ambient_model["subject_options"]] == [
        "lwx.subject.manual",
        "lwx.subject.ambient",
    ]
    assert ambient_model["selected_subject"]["workflow_subject_id"] == "lwx.subject.ambient"
    assert ambient_model["selected_subject"]["source_label"] == "旁观学习"
    assert ambient_model["next_action"]["recommended_inspector_route"] == "candidate_review"

    manual_model = build_learning_workflow_ui_model(projection, selected_subject_id="lwx.subject.manual")
    assert manual_model["selected_subject"]["workflow_subject_id"] == "lwx.subject.manual"
    assert manual_model["selected_subject"]["source_label"] == "人工示教"
    assert manual_model["next_action"]["recommended_inspector_route"] == "candidate_review"


def test_lwx2_read_failures_and_empty_workflow_do_not_invent_next_action() -> None:
    projection = {
        "subjects": [],
        "current_subject": None,
        "evidence_summary": {"source_count": 1, "candidate_count": 0, "pending_grounding_review_count": 0},
        "facet_health": {
            "candidate_pending": {"ok": False, "error": "timeout"},
            "grounding_reviews": {"ok": True, "error": ""},
        },
    }
    model = build_learning_workflow_ui_model(projection)
    assert model["selected_subject"]["workflow_subject_id"] == ""
    assert model["stage_rows"] == []
    assert model["next_action"]["action_id"] == "none"
    assert model["next_action"]["enabled"] is False
    assert model["read_failures"] == [{"facet": "candidate_pending", "error": "timeout"}]
    assert "不会" not in model["empty_summary"] or model["empty_summary"]
    assert "读取失败" in model["empty_summary"]


def test_lwx2_desktop_shell_defaults_to_normal_workflow_surface_and_keeps_advanced_inspector() -> None:
    path = ROOT / "automation_studio" / "koyori_desktop_shell.py"
    source = path.read_text(encoding="utf-8")
    ast.parse(source)
    for token in (
        'tabs.addTab(workflow_tab, "学习工作流")',
        'workflow_next_button = QPushButton("前往处理"',
        'workflow_technical_button = QPushButton("技术详情"',
        'workflow_technical_details.setVisible(False)',
        'tabs.setCurrentWidget(workflow_tab)',
        'controller.learning_workflow_projection()',
        'build_learning_workflow_ui_model',
        'tabs.setCurrentWidget(grounding)',
        'tabs.setCurrentWidget(candidate_tab)',
        'tabs.setCurrentWidget(verification)',
        "前往当前能力对应的处理页面",
        "不会批准、运行或安装能力",
        "人工示教学习控制中心",
        "② 确认动作含义",
        "③ 审核动作与蓝图草稿",
        "④ 验证与能力入库",
    ):
        assert token in source
    for forbidden in (
        "G2Wizard",
        "auto_approve_learning_workflow",
        "auto_run_learning_workflow",
        "auto_admit_learning_workflow",
    ):
        assert forbidden not in source


def test_lwx2_presenter_imports_no_runtime_or_input_authority() -> None:
    source = (ROOT / "automation_studio" / "learning_workflow_ui_model.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(str(node.module or ""))
    lowered = "\n".join(imported).lower()
    for token in (
        "runtime_plan",
        "runner",
        "input_ownership",
        "capture",
        "resident_local_control",
        "learned_capability_registry",
    ):
        assert token not in lowered
