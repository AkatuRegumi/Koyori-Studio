from __future__ import annotations

import json
from pathlib import Path

from automation_studio.phase18f_clarification_chain_budget_gate import run_gate
from automation_studio.resident_clarification import (
    CLARIFICATION_STATUS_SUPERSEDED,
    build_resident_clarification_handoff,
    mark_resident_clarification_superseded,
)
from automation_studio.resident_resolution_escalation import (
    RESOLUTION_ROUTE_HIGHER_MODEL,
    RESOLUTION_ROUTE_HUMAN,
    build_resolution_escalation_handoff,
)
from automation_studio.typed_advisor_escalation import TypedAdvisorEscalationResult


def _advisor() -> TypedAdvisorEscalationResult:
    response = {"schema": "typed_advisor_response_v0_1", "summary": "need user", "recommendations": ["clarify"], "suggested_capability_ids": [], "risks": [], "confidence": 0.9, "needs_clarification": True}
    return TypedAdvisorEscalationResult(ok=True, escalated=True, root_goal_id="goal.test", trigger="REPLANNING_NO_PROGRESS", consultation_index=1, max_consultations=1, request_id="advisor.req", request_sha256="a"*64, response_sha256="b"*64, provider_id="provider.test", model_id="model.test", response=response, advisory_context={"schema": "typed_advisor_context_v0_1"})


def test_phase18f_handoff_carries_stable_root_chain_budget() -> None:
    h = build_resident_clarification_handoff(parent_request_id="request.root", advisor=_advisor(), created_at_ms=1, chain_depth=1, max_chain_depth=2)
    d = h.to_dict()
    assert d["root_request_id"] == "request.root"
    assert d["chain_id"].startswith("resident.clarification_chain.")
    assert d["chain_depth"] == 1
    assert d["max_chain_depth"] == 2
    assert d["chain_budget_remaining"] == 1


def test_phase18f_superseded_handoff_is_stale_and_nonexecuting() -> None:
    h = build_resident_clarification_handoff(parent_request_id="request.root", advisor=_advisor(), created_at_ms=1, chain_depth=1, max_chain_depth=2)
    d = mark_resident_clarification_superseded(h).to_dict()
    assert d["status"] == CLARIFICATION_STATUS_SUPERSEDED
    assert d["user_reply_required"] is False
    assert d["stale_reply_rejected"] is True
    assert d["runner_created"] is False


def test_phase18f_terminal_resolution_prefers_higher_model_then_human_without_authority() -> None:
    h = build_resolution_escalation_handoff(chain_id="chain.1", root_request_id="root.1", parent_request_id="child.2", chain_depth=2, max_chain_depth=2, created_at_ms=3).to_dict()
    assert h["preferred_routes"] == [RESOLUTION_ROUTE_HIGHER_MODEL, RESOLUTION_ROUTE_HUMAN]
    assert h["current_loop_may_continue"] is False
    assert h["recursive_clarification_allowed"] is False
    assert h["requires_separate_authorized_handoff"] is True
    assert h["desktop_browser_invoked"] is False
    assert h["input_authority"] is False
    assert h["runner_created"] is False


def test_phase18f_actual_resident_chain_cannot_reset_budget_across_new_requests(tmp_path: Path) -> None:
    report = run_gate(output_dir=tmp_path / "phase18f")
    assert report["ok"] is True, json.dumps(report, ensure_ascii=False, indent=2)
    c = report["checks"]
    assert c["chain_identity_survives_new_request"] is True
    assert c["second_reply_hits_root_budget_not_third_clarification"] is True
    assert c["pending_clarifications_zero_after_exhaustion"] is True
    assert c["terminal_escalation_exactly_one"] is True
    assert c["terminal_escalation_has_zero_authority"] is True
    assert c["independent_root_budget_isolated"] is True
    assert c["zero_blueprint_materialization"] is True
