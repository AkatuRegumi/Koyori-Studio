from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

from automation_studio.phase18d_typed_clarification_handoff_gate import run_gate
from automation_studio.resident_clarification import (
    CLARIFICATION_STATUS_PENDING,
    RESIDENT_CLARIFICATION_HANDOFF_SCHEMA,
    build_resident_clarification_handoff,
)
from automation_studio.typed_advisor_escalation import TypedAdvisorEscalationResult


def _advisor(*, recommendations: list[str] | None = None) -> TypedAdvisorEscalationResult:
    response = {
        "schema": "typed_advisor_response_v0_1",
        "summary": "需要用户确认关键选择。",
        "recommendations": recommendations if recommendations is not None else ["请明确目标对象。"],
        "suggested_capability_ids": [],
        "risks": [],
        "confidence": 0.9,
        "needs_clarification": True,
    }
    return TypedAdvisorEscalationResult(
        ok=True,
        escalated=True,
        root_goal_id="goal.test",
        trigger="REPLANNING_NO_PROGRESS",
        consultation_index=1,
        max_consultations=1,
        request_id="typed_advisor_consultation.test",
        request_sha256="a" * 64,
        response_sha256="b" * 64,
        provider_id="provider.test",
        model_id="model.test",
        response=response,
        advisory_context={"schema": "typed_advisor_context_v0_1"},
    )


def test_phase18d_handoff_is_typed_bounded_and_has_zero_authority() -> None:
    handoff = build_resident_clarification_handoff(
        parent_request_id="resident.request.test",
        advisor=_advisor(),
        created_at_ms=123,
    ).to_dict()
    assert handoff["schema"] == RESIDENT_CLARIFICATION_HANDOFF_SCHEMA
    assert handoff["status"] == CLARIFICATION_STATUS_PENDING
    assert handoff["prompt"] == "请明确目标对象。"
    assert handoff["prompt_sha256"] == sha256(handoff["prompt"].encode("utf-8")).hexdigest()
    assert handoff["reply_requires_new_request"] is True
    assert handoff["old_request_resumable"] is False
    assert handoff["old_run_created"] is False
    assert handoff["raw_goal_text_persisted"] is False
    assert handoff["advisor_response_persisted"] is False
    for key in (
        "blueprint_materialized", "runtime_plan_generated", "runner_created", "direct_execution",
        "input_authority", "shell_authority", "memory_write", "pending_execution_queue",
    ):
        assert handoff[key] is False


def test_phase18d_handoff_uses_safe_fallback_prompt_without_advisor_recommendation() -> None:
    handoff = build_resident_clarification_handoff(
        parent_request_id="resident.request.test",
        advisor=_advisor(recommendations=[]),
        created_at_ms=123,
    ).to_dict()
    assert handoff["prompt"]
    assert "新的请求" in handoff["prompt"]
    assert handoff["prompt_is_untrusted_model_projection"] is True


def test_phase18d_actual_resident_process_surfaces_pending_clarification_without_run(tmp_path: Path) -> None:
    report = run_gate(output_dir=tmp_path / "phase18d")
    assert report["ok"] is True, json.dumps(report, ensure_ascii=False, indent=2)
    checks = report["checks"]
    assert checks["distinct_clarification_reason"] is True
    assert checks["pending_clarification_control_surfaces_same_handoff"] is True
    assert checks["request_snapshot_surfaces_same_handoff"] is True
    assert checks["zero_blueprint_materialization"] is True
    assert checks["zero_runtime_execution"] is True
    assert checks["host_remains_idle"] is True
