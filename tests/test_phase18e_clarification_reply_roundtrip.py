from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

from automation_studio.phase18e_clarification_reply_roundtrip_gate import run_gate
from automation_studio.resident_clarification import (
    CLARIFICATION_STATUS_ANSWERED,
    CLARIFICATION_STATUS_PENDING,
    RESIDENT_CLARIFICATION_REPLY_CONTEXT_SCHEMA,
    build_clarification_reply_goal_text,
    build_resident_clarification_handoff,
    mark_resident_clarification_answered,
    normalize_clarification_reply,
    MAX_CLARIFICATION_REPLY,
)
from automation_studio.typed_advisor_escalation import TypedAdvisorEscalationResult


def _advisor() -> TypedAdvisorEscalationResult:
    response = {
        "schema": "typed_advisor_response_v0_1",
        "summary": "需要用户确认。",
        "recommendations": ["请明确中间阶段。"],
        "suggested_capability_ids": [],
        "risks": [],
        "confidence": 0.9,
        "needs_clarification": True,
    }
    return TypedAdvisorEscalationResult(
        ok=True,
        escalated=True,
        root_goal_id="goal.phase18e.test",
        trigger="REPLANNING_NO_PROGRESS",
        consultation_index=1,
        max_consultations=1,
        request_id="typed_advisor_consultation.phase18e",
        request_sha256="a" * 64,
        response_sha256="b" * 64,
        provider_id="provider.test",
        model_id="model.test",
        response=response,
        advisory_context={"schema": "typed_advisor_context_v0_1"},
    )


def test_phase18e_reply_context_is_new_goal_data_with_hash_provenance() -> None:
    handoff = build_resident_clarification_handoff(
        parent_request_id="resident.request.parent",
        advisor=_advisor(),
        created_at_ms=100,
    )
    assert handoff.status == CLARIFICATION_STATUS_PENDING
    reply = "使用 core.log"
    goal, digest = build_clarification_reply_goal_text(
        original_goal_text="原始目标",
        handoff=handoff,
        reply_text=reply,
    )
    assert RESIDENT_CLARIFICATION_REPLY_CONTEXT_SCHEMA in goal
    assert handoff.clarification_id in goal
    assert reply in goal
    assert digest == sha256(reply.encode("utf-8")).hexdigest()
    answered = mark_resident_clarification_answered(
        handoff,
        reply_request_id="resident.request.child",
        reply_sha256=digest,
        replied_at_ms=200,
    ).to_dict()
    assert answered["status"] == CLARIFICATION_STATUS_ANSWERED
    assert answered["reply_request_id"] == "resident.request.child"
    assert answered["reply_sha256"] == digest
    assert answered["reply_text_persisted"] is False
    assert reply not in json.dumps(answered, ensure_ascii=False)
    assert answered["old_request_resumable"] is False


def test_phase18e_actual_resident_roundtrip_creates_new_request_and_canonical_run(tmp_path: Path) -> None:
    report = run_gate(output_dir=tmp_path / "phase18e")
    assert report["ok"] is True, json.dumps(report, ensure_ascii=False, indent=2)
    checks = report["checks"]
    assert checks["initial_request_requires_clarification"] is True
    assert checks["reply_created_distinct_new_request"] is True
    assert checks["clarification_consumed_exactly_once"] is True
    assert checks["old_request_not_resumed"] is True
    assert checks["old_handoff_marked_answered"] is True
    assert checks["pending_after_zero"] is True
    assert checks["child_submission_has_exact_provenance"] is True
    assert checks["child_does_not_reuse_parent_advisor_consultation"] is True
    assert checks["canonical_receipt_ok"] is True
    assert checks["unique_runner"] is True
    assert checks["zero_second_runner"] is True
    serialized = json.dumps(report, ensure_ascii=False, sort_keys=True)
    assert "中间诊断阶段使用 core.log。" not in serialized


def test_phase18e_reply_is_bounded_and_empty_reply_fails_closed() -> None:
    import pytest
    with pytest.raises(ValueError, match="RESIDENT_CLARIFICATION_REPLY_EMPTY"):
        normalize_clarification_reply("   ")
    with pytest.raises(ValueError, match="RESIDENT_CLARIFICATION_REPLY_TOO_LONG"):
        normalize_clarification_reply("x" * (MAX_CLARIFICATION_REPLY + 1))


def test_phase18e_answered_handoff_cannot_be_answered_twice() -> None:
    import pytest
    handoff = build_resident_clarification_handoff(
        parent_request_id="resident.request.parent",
        advisor=_advisor(),
        created_at_ms=100,
    )
    digest = sha256(b"answer").hexdigest()
    answered = mark_resident_clarification_answered(
        handoff,
        reply_request_id="resident.request.child",
        reply_sha256=digest,
        replied_at_ms=200,
    )
    with pytest.raises(ValueError, match="RESIDENT_CLARIFICATION_NOT_PENDING"):
        mark_resident_clarification_answered(
            answered,
            reply_request_id="resident.request.child2",
            reply_sha256=digest,
            replied_at_ms=300,
        )
