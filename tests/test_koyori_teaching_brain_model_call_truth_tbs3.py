from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from automation_studio.guided_teaching_conversation_mode import (
    GTP3_INTENT_UNRESOLVED,
    GuidedTeachingConversationModeService,
)
from automation_studio.guided_teaching_model_intent_proposal import (
    MT2_MODEL_NO_MATCH,
    MT2_MODEL_OPTION_PROPOSED,
    MT2_MODEL_PROPOSAL_FAILED,
    MT2_MODEL_REQUIRES_CLARIFICATION,
    GuidedTeachingModelIntentProposalService,
)
from automation_studio.guided_teaching_operation_contract import (
    OP_LEARNING_PROGRESS,
    OP_START,
)
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService


def _option(operation: str) -> dict:
    return {
        "operation": operation,
        "reason_code": "tbs3.fixture",
        "human_input_required": False,
        "admission_authority": False,
        "execution_authority": False,
    }


def _projection(*, operation: str = OP_LEARNING_PROGRESS, session_id: str = "teaching.tbs3") -> dict:
    return {
        "available": True,
        "found": bool(session_id),
        "session_id": session_id,
        "session_revision": 4 if session_id else 0,
        "stage": "READY_TO_TRY" if session_id else "NO_ACTIVE_SESSION",
        "classroom_state": "ACTIVE" if session_id else "IDLE",
        "projection_hash": f"sha256:tbs3:{operation}:{session_id or 'idle'}",
        "teaching_subject": "打开这个面板",
        "next_step_options": [_option(operation)],
        "required_human_input": {},
        "learning_progress": {},
        "demonstration_observation": {},
    }


class _Clock:
    def __init__(self, value: int = 1000) -> None:
        self.value = value

    def __call__(self) -> int:
        return self.value


class _AdviceAdapter:
    def __init__(
        self,
        *,
        clock: _Clock,
        delay_ms: int,
        ok: bool = True,
        summary: str = OP_LEARNING_PROGRESS,
        requires_human: bool = False,
        terminal_status: str = "ADVICE_AVAILABLE",
        error_code: str = "",
        request_issued: bool = True,
        raise_error: bool = False,
    ) -> None:
        self.clock = clock
        self.delay_ms = delay_ms
        self.ok = ok
        self.summary = summary
        self.requires_human = requires_human
        self.terminal_status = terminal_status
        self.error_code = error_code
        self.request_issued = bool(request_issued)
        self.raise_error = raise_error
        self.calls = 0

    def invoke(self, **_kwargs):
        self.calls += 1
        self.clock.value += self.delay_ms
        if self.raise_error:
            raise RuntimeError("fixture adapter failure")
        return SimpleNamespace(
            ok=self.ok,
            source_kind="MODEL",
            result_ref="reasoning:tbs3.result",
            request_id="d4.model.reasoning:tbs3.request",
            request_issued=self.request_issued,
            provider_id="provider.ollama.local",
            model_id="qwen2.5:7b-instruct",
            summary=self.summary,
            recommendations=(),
            confidence=0.91,
            requires_human=self.requires_human,
            terminal_status=self.terminal_status,
            error_code=self.error_code,
            detail=self.error_code,
        )

    def invocation_diagnostics(self, *, request_id: str) -> dict:
        found = bool(self.request_issued)
        timed_out = self.terminal_status == "TIMED_OUT" or "TIMEOUT" in self.error_code.upper()
        cancelled = (
            self.terminal_status == "CANCELLED"
            or "CANCELLED" in self.error_code.upper()
            or "CANCELED" in self.error_code.upper()
        )
        return {
            "request_id": request_id,
            "found": found,
            "issued": found,
            "completed": bool(found and self.ok and not timed_out and not cancelled),
            "timed_out": bool(found and timed_out),
            "cancelled": bool(found and cancelled),
            "elapsed_ms": self.delay_ms,
            "provider_id": "provider.ollama.local",
            "model_id": "qwen2.5:7b-instruct",
        }


@pytest.mark.parametrize("delay_ms", [6000, 15000])
def test_tbs3_mt2_reports_real_adapter_latency_and_identity(delay_ms: int) -> None:
    clock = _Clock()
    adapter = _AdviceAdapter(clock=clock, delay_ms=delay_ms)
    service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=adapter,
        now_ms=lambda: 1000,
        monotonic_ms=clock,
        wall_clock_ms=20_000,
    )

    result = service.propose(
        user_text="还差几次？",
        projection=_projection(),
    )

    assert adapter.calls == 1
    assert result["resolved"] is True
    assert result["reason"] == MT2_MODEL_OPTION_PROPOSED
    assert result["model_call_attempted"] is True
    assert result["model_call_issued"] is True
    assert result["model_call_completed"] is True
    assert result["model_call_elapsed_ms"] == delay_ms
    assert result["model_provider_elapsed_ms"] == delay_ms
    assert result["model_provider_id"] == "provider.ollama.local"
    assert result["model_id"] == "qwen2.5:7b-instruct"
    assert result["model_request_id"] == "d4.model.reasoning:tbs3.request"
    assert result["model_result_ref"] == "reasoning:tbs3.result"
    assert result["model_call_timed_out"] is False


def test_tbs3_timeout_and_provider_failure_are_distinct_terminal_evidence() -> None:
    timeout_clock = _Clock()
    timeout_service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=_AdviceAdapter(
            clock=timeout_clock,
            delay_ms=15000,
            ok=False,
            terminal_status="TIMED_OUT",
            error_code="D4_MODEL_PROVIDER_TIMEOUT",
        ),
        now_ms=lambda: 1000,
        monotonic_ms=timeout_clock,
    )
    timed_out = timeout_service.propose(
        user_text="还差几次？",
        projection=_projection(),
    )
    assert timed_out["resolved"] is False
    assert timed_out["reason"] == MT2_MODEL_PROPOSAL_FAILED
    assert timed_out["model_call_attempted"] is True
    assert timed_out["model_call_completed"] is False
    assert timed_out["model_call_timed_out"] is True
    assert timed_out["model_terminal_status"] == "TIMED_OUT"
    assert timed_out["model_error_code"] == "D4_MODEL_PROVIDER_TIMEOUT"

    unavailable_clock = _Clock()
    unavailable_service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=_AdviceAdapter(
            clock=unavailable_clock,
            delay_ms=1,
            ok=False,
            terminal_status="FAILED",
            error_code="D4_MODEL_PROVIDER_UNAVAILABLE",
            request_issued=False,
        ),
        now_ms=lambda: 1000,
        monotonic_ms=unavailable_clock,
    )
    unavailable = unavailable_service.propose(
        user_text="还差几次？",
        projection=_projection(),
    )
    assert unavailable["resolved"] is False
    assert unavailable["model_call_timed_out"] is False
    assert unavailable["model_call_issued"] is False
    assert unavailable["model_call_completed"] is False
    assert unavailable["model_error_code"] == "D4_MODEL_PROVIDER_UNAVAILABLE"
    assert unavailable["model_provider_id"] == "provider.ollama.local"


def test_tbs3_adapter_exception_is_attempted_but_not_falsely_completed() -> None:
    clock = _Clock()
    service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=_AdviceAdapter(
            clock=clock,
            delay_ms=7,
            raise_error=True,
        ),
        now_ms=lambda: 1000,
        monotonic_ms=clock,
    )
    result = service.propose(
        user_text="还差几次？",
        projection=_projection(),
    )
    assert result["resolved"] is False
    assert result["model_call_attempted"] is True
    assert result["model_call_completed"] is False
    assert result["model_call_elapsed_ms"] == 7
    assert result["model_error_code"] == "MT2_MODEL_ADAPTER_EXCEPTION"


def test_tbs3_no_match_and_clarification_are_not_reported_as_provider_failure() -> None:
    no_match_clock = _Clock()
    no_match_service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=_AdviceAdapter(
            clock=no_match_clock,
            delay_ms=3,
            summary="NO_MATCH",
        ),
        now_ms=lambda: 1000,
        monotonic_ms=no_match_clock,
    )
    no_match = no_match_service.propose(
        user_text="这个呢？",
        projection=_projection(),
    )
    assert no_match["reason"] == MT2_MODEL_NO_MATCH
    assert no_match["model_call_completed"] is True
    assert no_match["model_error_code"] == ""

    clarify_clock = _Clock()
    clarify_service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=_AdviceAdapter(
            clock=clarify_clock,
            delay_ms=4,
            requires_human=True,
        ),
        now_ms=lambda: 1000,
        monotonic_ms=clarify_clock,
    )
    clarify = clarify_service.propose(
        user_text="继续那个",
        projection=_projection(),
    )
    assert clarify["reason"] == MT2_MODEL_REQUIRES_CLARIFICATION
    assert clarify["model_call_completed"] is True
    assert clarify["model_requires_human"] is True


class _ProjectionService:
    def __init__(self, payload: dict) -> None:
        self.payload = deepcopy(payload)

    def snapshot(self, *, session_id: str = "") -> dict:
        return deepcopy(self.payload)


class _Proposal:
    def __init__(self, payload: dict) -> None:
        self.payload = deepcopy(payload)
        self.calls = 0
        self.cancel_calls = 0

    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        self.calls += 1
        return deepcopy(self.payload)

    def cancel_active(self, *, reason: str = "") -> dict:
        self.cancel_calls += 1
        return {
            "cancel_requested": True,
            "active_run_count": 1,
            "terminated_worker_count": 1,
            "reason": reason,
        }


def _conversation(payload: dict, proposal: _Proposal | None):
    projection = _ProjectionService(payload)
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    return GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=proposal,
    )


def test_tbs3_gtp3_status_reports_truthful_last_model_call_outcome() -> None:
    proposal = _Proposal(
        {
            "resolved": False,
            "reason": MT2_MODEL_PROPOSAL_FAILED,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_elapsed_ms": 15000,
            "model_provider_elapsed_ms": 15000,
            "model_provider_id": "provider.ollama.local",
            "model_id": "qwen2.5:7b-instruct",
            "model_request_id": "request:tbs3.timeout",
            "model_result_ref": "reasoning:tbs3.timeout",
            "model_terminal_status": "TIMED_OUT",
            "model_error_code": "D4_MODEL_PROVIDER_TIMEOUT",
            "model_call_timed_out": True,
        }
    )
    conversation = _conversation(_projection(), proposal)
    preview = conversation.preview(
        user_text="还差几次？",
        session_id="teaching.tbs3",
    )

    assert proposal.calls == 1
    assert preview["model_invocation_performed"] is True
    assert preview["model_invocation_issued"] is True
    assert preview["model_invocation_completed"] is True
    assert preview["model_invocation_timed_out"] is True
    assert preview["model_invocation_outcome"] == "MODEL_TIMEOUT"
    assert preview["model_provider_id"] == "provider.ollama.local"
    assert preview["model_id"] == "qwen2.5:7b-instruct"
    assert preview["model_request_id"] == "request:tbs3.timeout"
    status = conversation.status()
    assert status["last_model_call"]["outcome"] == "MODEL_TIMEOUT"
    assert status["last_model_call"]["attempted"] is True
    assert status["last_model_call"]["elapsed_ms"] == 15000


@pytest.mark.parametrize(
    ("proposal_payload", "expected_outcome"),
    [
        (
            {
                "resolved": False,
                "reason": MT2_MODEL_PROPOSAL_FAILED,
                "model_call_attempted": True,
                "model_call_issued": False,
                "model_call_completed": False,
                "model_call_timed_out": False,
                "model_call_cancelled": False,
                "model_error_code": "",
            },
            "MODEL_NOT_ISSUED",
        ),
        (
            {
                "resolved": False,
                "reason": MT2_MODEL_PROPOSAL_FAILED,
                "model_call_attempted": True,
                "model_call_issued": False,
                "model_call_completed": False,
                "model_call_timed_out": False,
                "model_call_cancelled": False,
                "model_error_code": "D4_MODEL_PROVIDER_UNAVAILABLE",
            },
            "MODEL_PROVIDER_UNAVAILABLE",
        ),
        (
            {
                "resolved": False,
                "reason": MT2_MODEL_PROPOSAL_FAILED,
                "model_call_attempted": True,
                "model_call_issued": True,
                "model_call_completed": False,
                "model_call_timed_out": False,
                "model_call_cancelled": True,
                "model_error_code": "CONSTRAINED_GOAL_MODEL_PROVIDER_CANCELLED",
            },
            "MODEL_CANCELLED",
        ),
        (
            {
                "resolved": False,
                "reason": "MT2_MODEL_OPERATION_NOT_CURRENT_GTP1_OPTION",
                "model_call_attempted": True,
                "model_call_issued": True,
                "model_call_completed": True,
                "model_call_timed_out": False,
                "model_call_cancelled": False,
                "model_error_code": "",
            },
            "MODEL_INVALID_OR_REJECTED_RESULT",
        ),
        (
            {
                "resolved": False,
                "reason": MT2_MODEL_NO_MATCH,
                "model_call_attempted": True,
                "model_call_issued": True,
                "model_call_completed": True,
                "model_call_timed_out": False,
                "model_call_cancelled": False,
                "model_error_code": "",
            },
            "MODEL_NO_MATCH",
        ),
        (
            {
                "resolved": False,
                "reason": MT2_MODEL_REQUIRES_CLARIFICATION,
                "model_call_attempted": True,
                "model_call_issued": True,
                "model_call_completed": True,
                "model_call_timed_out": False,
                "model_call_cancelled": False,
                "model_error_code": "",
            },
            "MODEL_CLARIFICATION_REQUIRED",
        ),
    ],
)
def test_tbs3_gtp3_distinguishes_model_terminal_outcomes(
    proposal_payload: dict,
    expected_outcome: str,
) -> None:
    proposal = _Proposal(
        {
            "proposal_source": "model_assisted_exact_gtp1_option",
            "model_call_elapsed_ms": 7,
            "model_provider_elapsed_ms": 6,
            "model_provider_id": "provider.ollama.local",
            "model_id": "qwen2.5:7b-instruct",
            "model_request_id": "request:tbs3.matrix",
            "model_result_ref": "reasoning:tbs3.matrix",
            "model_terminal_status": "",
            **proposal_payload,
        }
    )
    conversation = _conversation(_projection(), proposal)
    preview = conversation.preview(
        user_text="接下来呢？",
        session_id="teaching.tbs3",
    )
    assert preview["model_invocation_outcome"] == expected_outcome
    assert preview["operation_dispatch_performed"] is False


def test_tbs3_teaching_cancel_reuses_model_adapter_without_dispatch_authority() -> None:
    proposal = _Proposal({})
    conversation = _conversation(_projection(), proposal)
    result = conversation.cancel_active(reason="fixture user stop")
    assert proposal.cancel_calls == 1
    assert result["cancel_requested"] is True
    assert result["terminated_worker_count"] == 1
    assert result["operation_dispatch_performed"] is False
    assert result["execution_authority"] is False
    assert result["runner_authority"] is False
    assert result["input_authority"] is False


def test_tbs3_deterministic_start_reports_model_not_needed_not_fake_invocation() -> None:
    proposal = _Proposal({})
    conversation = _conversation(
        _projection(operation=OP_START, session_id=""),
        proposal,
    )
    preview = conversation.preview(user_text="开始教学")
    assert proposal.calls == 0
    assert preview["ok"] is True
    assert preview["model_invocation_performed"] is False
    assert preview["model_invocation_issued"] is False
    assert preview["model_invocation_completed"] is False
    assert preview["model_invocation_outcome"] == "MODEL_NOT_NEEDED"


def test_tbs3_ui_timeout_exceeds_mt2_budget_and_stale_generation_is_ignored() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    ui = (root / "automation_studio" / "resident_conversation_window.py").read_text(encoding="utf-8")
    product = (root / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")

    assert "TEACHING_TURN_CONTROL_TIMEOUT_S = 25.0" in ui
    assert "CONTROL_TEACHING_CONVERSATION_TURN" in ui
    assert "CONTROL_TEACHING_CONVERSATION_CANCEL" in ui
    assert 'mode == "teaching_admission"' in ui
    assert "timeout_s=TEACHING_TURN_CONTROL_TIMEOUT_S" in ui
    assert "timeout_ms=15_000" in product
    assert "wall_clock_ms: int = 20_000" in (
        root / "automation_studio" / "guided_teaching_model_intent_proposal.py"
    ).read_text(encoding="utf-8")
    assert 'if generation != int(current_request["generation"]):' in ui
    assert "return" in ui[ui.index('if generation != int(current_request["generation"]):'):][:180]


@pytest.mark.parametrize(
    "ordinary_user_text",
    [
        "现在是第几次演示？",
        "刚才那次是不是已经算进去了？",
    ],
)
def test_tbs3_real_d4_human_required_is_clarification_not_model_failure(
    ordinary_user_text: str,
) -> None:
    """A completed D4 HUMAN_REQUIRED advisory is neither an outage nor an action."""
    clock = _Clock()
    adapter = _AdviceAdapter(
        clock=clock,
        delay_ms=4,
        requires_human=True,
        terminal_status="HUMAN_REQUIRED",
        error_code="D4_MODEL_REQUIRES_HUMAN",
    )
    model = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=adapter,
        now_ms=lambda: 1000,
        monotonic_ms=clock,
    )
    projection = _ProjectionService(_projection())
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=model,
    )

    preview = conversation.preview(
        user_text=ordinary_user_text,
        session_id="teaching.tbs3",
    )

    assert adapter.calls == 1
    assert preview["reason"] == GTP3_INTENT_UNRESOLVED
    assert preview["ok"] is False
    assert preview["model_invocation_outcome"] == "MODEL_CLARIFICATION_REQUIRED"
    assert preview["model_terminal_status"] == "HUMAN_REQUIRED"
    assert preview["model_error_code"] == "D4_MODEL_REQUIRES_HUMAN"
    assert preview["model_invocation_issued"] is True
    assert preview["model_invocation_completed"] is True
    assert preview["user_failure_category"] == "UNDERSTANDING"
    assert "没有正常返回" not in preview["assistant_message"]
    assert "需要你再说明一下" in preview["assistant_message"]
    assert "查看当前学习进度" in preview["assistant_message"]
    assert preview["operation_dispatch_performed"] is False
    assert conversation.status()["last_model_call"]["outcome"] == "MODEL_CLARIFICATION_REQUIRED"


def test_tbs3_real_provider_failure_is_not_rewritten_as_clarification() -> None:
    proposal = _Proposal(
        {
            "resolved": False,
            "reason": MT2_MODEL_PROPOSAL_FAILED,
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_terminal_status": "FAILED",
            "model_error_code": "D4_MODEL_ADVISORY_INVALID",
        }
    )
    conversation = _conversation(_projection(), proposal)
    preview = conversation.preview(
        user_text="这次的学习进度怎么样？",
        session_id="teaching.tbs3",
    )
    assert preview["model_invocation_outcome"] == "MODEL_FAILED"
    assert preview["user_failure_category"] == "MODEL_AVAILABILITY"
    assert preview["operation_dispatch_performed"] is False
