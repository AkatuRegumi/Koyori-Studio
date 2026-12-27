from __future__ import annotations

"""Human-facing read-only presenter for the LWX workflow projection.

LWX2 deliberately adds presentation semantics only.  It consumes the LWX1
read-only projection, persists nothing, performs no mutation, and cannot own
Blueprint, RuntimePlan, Runner, Capture, input, review, Registry, or admission
authority.  Inspector routing is UI navigation only.
"""

from copy import deepcopy
from typing import Any, Mapping

from automation_studio.learning_workflow_resume_clarity import choose_learning_workflow_resume_target


LEARNING_WORKFLOW_UI_MODEL_SCHEMA = "koyori_learning_workflow_ui_model_v0_1"
LEARNING_WORKFLOW_UI_MODEL_CONTRACT = (
    "human_facing_read_only_learning_workflow_stepper_next_action_presenter_over_lwx1_"
    "source_neutral_exact_subject_identity_compact_blockers_collapsed_technical_details_"
    "inspector_navigation_only_no_mutation_no_auto_review_no_auto_run_no_auto_admission_"
    "no_blueprint_runtimeplan_runner_capture_input_registry_authority_v0_1"
)

STAGE_TITLES = {
    "evidence": "示教记录",
    "semantic_grounding": "确认动作含义",
    "realization": "生成蓝图草稿",
    "blueprint_review": "审核蓝图",
    "verification": "验证效果",
    "admission": "能力入库",
}

STATUS_BADGES = {
    "COMPLETE": "✓ 完成",
    "PENDING_HUMAN": "● 需要你",
    "READY_MECHANICAL": "○ 可准备",
    "BLOCKED": "— 等待",
    "REJECTED": "× 已拒绝",
}

SOURCE_LABELS = {
    "human_demonstration": "人工示教",
    "ambient_learning": "旁观学习",
    "unknown": "学习记录",
}

ACTION_ROUTES = {
    "review_semantic_grounding": "grounding_review",
    "ground_candidate_semantics": "candidate_review",
    "confirm_causal_primitive": "candidate_review",
    "review_blueprint_draft": "candidate_review",
    "revise_or_regenerate_blueprint_draft": "candidate_review",
    "authorize_canonical_verification_run": "verification_admission",
    "admit_capability": "verification_admission",
    "approve_or_reject_capability_admission": "verification_admission",
    "inspect_blockers": "technical_details",
    "none": "",
}

MECHANICAL_STEP_LABELS = {
    "materialize_normal_blueprint_draft": "生成待审蓝图草稿",
    "arm_existing_hd12b_verification": "绑定已审核蓝图以准备验证",
}


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _list_of_mappings(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _subject_label(subject: Mapping[str, Any]) -> str:
    semantic = _mapping(subject.get("semantic_identity"))
    intent = str(semantic.get("intent_family", "") or "").strip()
    source_kind = str(subject.get("source_kind", "unknown") or "unknown")
    source_label = SOURCE_LABELS.get(source_kind, source_kind or "学习记录")
    identity_scope = str(subject.get("identity_scope", "") or "")
    subject_id = str(subject.get("workflow_subject_id", "") or "")
    if intent:
        return f"{intent} · {source_label}"
    if identity_scope == "pre_candidate_review":
        linked = _mapping(subject.get("linked_durable_facts"))
        request_id = str(linked.get("grounding_request_id", "") or "")
        short_request = request_id[-12:] if request_id else subject_id[-12:]
        return f"待确认动作含义 · {source_label} · {short_request}"
    return f"{source_label} · {subject_id[:18]}"


def _choose_subject(projection: Mapping[str, Any], selected_subject_id: str) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    subjects = _list_of_mappings(projection.get("subjects", []))
    resume = choose_learning_workflow_resume_target(
        projection, preferred_subject_id=str(selected_subject_id or "")
    )
    resume_id = str(resume.get("workflow_subject_id", "") or "")
    if resume_id:
        for subject in subjects:
            if str(subject.get("workflow_subject_id", "") or "") == resume_id:
                return subjects, subject, resume
    return subjects, {}, resume


def build_learning_workflow_ui_model(
    projection: Mapping[str, Any],
    *,
    selected_subject_id: str = "",
) -> dict[str, Any]:
    """Build a compact normal-user view without changing workflow truth."""

    raw = dict(projection or {})
    subjects, selected, resume = _choose_subject(raw, selected_subject_id)
    subject_options = [
        {
            "workflow_subject_id": str(subject.get("workflow_subject_id", "") or ""),
            "label": _subject_label(subject),
            "source_kind": str(subject.get("source_kind", "unknown") or "unknown"),
            "current_stage": str(subject.get("current_stage", "") or ""),
        }
        for subject in subjects
    ]

    stage_rows: list[dict[str, Any]] = []
    selected_stage = str(selected.get("current_stage", "") or "")
    for stage in _list_of_mappings(selected.get("stages", [])):
        stage_id = str(stage.get("stage_id", "") or "")
        status = str(stage.get("status", "") or "")
        stage_rows.append(
            {
                "stage_id": stage_id,
                "title": STAGE_TITLES.get(stage_id, stage_id.replace("_", " ").title()),
                "status": status,
                "badge": STATUS_BADGES.get(status, status or "—"),
                "summary": str(stage.get("summary", "") or ""),
                "human_authority_required": bool(stage.get("human_authority_required", False)),
                "is_current": stage_id == selected_stage,
            }
        )

    action = _mapping(selected.get("next_human_action"))
    action_id = str(action.get("action_id", "none") or "none")
    route = ACTION_ROUTES.get(action_id, "technical_details")
    authority_kind = str(action.get("authority_kind", "none") or "none")
    action_enabled = bool(action_id not in {"", "none"})

    mechanical_steps = [
        {
            "step_id": str(step or ""),
            "label": MECHANICAL_STEP_LABELS.get(str(step or ""), str(step or "").replace("_", " ")),
        }
        for step in list(selected.get("mechanical_steps_before_human_action", []) or [])
        if str(step or "").strip()
    ]

    blockers = [str(item or "") for item in list(selected.get("blocking_reasons", []) or []) if str(item or "").strip()]
    facet_health = _mapping(raw.get("facet_health"))
    read_failures = [
        {
            "facet": str(name),
            "error": str(_mapping(value).get("error", "") or ""),
        }
        for name, value in sorted(facet_health.items(), key=lambda item: str(item[0]))
        if not bool(_mapping(value).get("ok", False))
    ]

    evidence_summary = _mapping(raw.get("evidence_summary"))
    empty_summary = ""
    if not selected:
        source_count = int(evidence_summary.get("source_count", 0) or 0)
        pending = int(evidence_summary.get("pending_grounding_review_count", 0) or 0)
        candidate_count = int(evidence_summary.get("candidate_count", 0) or 0)
        if read_failures:
            empty_summary = "部分学习状态读取失败，暂时无法确认进度。请展开技术详情查看。"
        elif pending > 0 or candidate_count > 0:
            empty_summary = "有学习记录，但暂时无法确定要处理的能力。请刷新或查看技术详情。"
        elif source_count > 0:
            empty_summary = "已有学习记录，暂时没有待处理的能力。刚审核过动作时，可能仍在等待更多独立示教记录。请继续采集并审核新的学习证据。"
        else:
            empty_summary = "目前没有待处理的能力。开始人工示教或旁观学习后，可在这里查看进度。"

    semantic = _mapping(selected.get("semantic_identity"))
    selected_summary = {
        "workflow_subject_id": str(selected.get("workflow_subject_id", "") or ""),
        "display_name": _subject_label(selected) if selected else "",
        "source_kind": str(selected.get("source_kind", "unknown") or "unknown"),
        "source_label": SOURCE_LABELS.get(str(selected.get("source_kind", "unknown") or "unknown"), "学习记录") if selected else "",
        "workflow_state": str(selected.get("workflow_state", "") or ""),
        "current_stage": selected_stage,
        "intent_family": str(semantic.get("intent_family", "") or ""),
        "environment_contract_id": str(semantic.get("environment_contract_id", "") or ""),
        "before_human_literal": str(semantic.get("before_human_literal", "") or ""),
        "after_human_literal": str(semantic.get("after_human_literal", "") or ""),
    }

    return {
        "schema": LEARNING_WORKFLOW_UI_MODEL_SCHEMA,
        "contract": LEARNING_WORKFLOW_UI_MODEL_CONTRACT,
        "ok": True,
        "subject_options": subject_options,
        "resume": resume,
        "selected_subject": selected_summary,
        "stage_rows": stage_rows,
        "next_action": {
            "action_id": action_id,
            "summary": str(action.get("summary", "") or ""),
            "authority_kind": authority_kind,
            "recommended_inspector_route": route,
            "enabled": bool(action_enabled and not mechanical_steps),
            "requires_mechanical_preparation": bool(mechanical_steps),
        },
        "mechanical_preparation": {
            "enabled": bool(mechanical_steps),
            "step_count": len(mechanical_steps),
            "button_label": "自动准备并前往" if mechanical_steps else "",
            "owns_human_authority": False,
            "submits_real_input": False,
            "submits_admission": False,
        },
        "mechanical_steps_before_human_action": mechanical_steps,
        "blocking_reasons": blockers,
        "read_failures": read_failures,
        "empty_summary": empty_summary,
        "technical_details": deepcopy(raw),
        "persistent_state_created": False,
        "mutation_authority": False,
        "automatic_review_authority": False,
        "automatic_real_input_authority": False,
        "automatic_admission_authority": False,
        "blueprint_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "registry_mutation_authority": False,
    }


__all__ = [
    "LEARNING_WORKFLOW_UI_MODEL_SCHEMA",
    "LEARNING_WORKFLOW_UI_MODEL_CONTRACT",
    "build_learning_workflow_ui_model",
]
