from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

from automation_studio.guided_teaching_conversation_mode import GuidedTeachingConversationModeService
from automation_studio.guided_teaching_model_intent_proposal import GuidedTeachingModelIntentProposalService
from automation_studio.guided_teaching_operation_contract import (
    OP_DEMONSTRATION_BEGIN,
    OP_LEARNING_PROGRESS,
)
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService


def _option(operation: str, *, human: bool = False) -> dict:
    return {
        "operation": operation,
        "reason_code": "tbs2.fixture",
        "human_input_required": human,
        "admission_authority": False,
        "execution_authority": False,
    }


class _Projection:
    def __init__(self) -> None:
        self.revision_by_session = {
            "teaching.tbs2.a": 7,
            "teaching.tbs2.b": 3,
        }

    def snapshot(self, *, session_id: str = "") -> dict:
        session = session_id or "teaching.tbs2.a"
        revision = self.revision_by_session.get(session, 1)
        return {
            "available": True,
            "found": True,
            "session_id": session,
            "session_revision": revision,
            "stage": "READY_TO_TRY",
            "classroom_state": "ACTIVE",
            "projection_hash": f"sha256:tbs2:{session}:{revision}",
            "teaching_subject": "打开这个面板",
            "next_step_options": [
                _option(OP_DEMONSTRATION_BEGIN, human=True),
                _option(OP_LEARNING_PROGRESS),
            ],
            "required_human_input": {},
            "learning_progress": {
                "stage": "DEMONSTRATION_RECURRENCE_REQUIRED",
                "completed_demonstration_number": 1,
                "automatic_batch_size": 3,
                "remaining_demonstrations_for_next_batch": 2,
            },
            "demonstration_observation": {
                "guided_teaching_demonstration_armed": False,
                "evidence_handoff_completed": True,
            },
        }


class _ContextAwareModel:
    def __init__(self, operation: str) -> None:
        self.operation = operation
        self.calls: list[dict] = []

    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        self.calls.append(
            {
                "user_text": user_text,
                "session_id": projection["session_id"],
                "recent_context": deepcopy(list(recent_context or [])),
            }
        )
        option = next(
            item
            for item in projection["next_step_options"]
            if item["operation"] == self.operation
        )
        return {
            "resolved": True,
            "reason": "TBS2_MODEL_OPTION",
            "proposed_operation": self.operation,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "source_projection_hash": projection["projection_hash"],
            "source_session_revision": projection["session_revision"],
            "source_stage": projection["stage"],
            "source_classroom_state": projection["classroom_state"],
            "option_reason_code": option["reason_code"],
            "human_input_required": option["human_input_required"],
            "model_result_ref": "reasoning:tbs2.fixture",
            "user_facing_acknowledgement": "",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


def _conversation(projection: _Projection, model: _ContextAwareModel):
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=model,
        max_recent_context_items=8,
    )
    return turns, conversation


def _dispatch_receipt(
    *,
    turn_id: str,
    session_id: str,
    revision: int,
    operation: str,
    assistant_message: str,
    remaining: int,
) -> dict:
    return {
        "turn_id": turn_id,
        "session_id": session_id,
        "source_session_revision": revision,
        "admitted_operation": operation,
        "dispatch_receipt_id": f"teaching.turn.dispatch:{turn_id}",
        "dispatch_receipt_hash": f"sha256:{turn_id}",
        "operation_invoked": True,
        "dispatch_ok": True,
        "reason": "TBS2_DISPATCH_OK",
        "operation_result": {
            "ok": True,
            "assistant_message": assistant_message,
            "secret_blob": "must-not-enter-semantic-context",
            "learning_progress": {
                "stage": "DEMONSTRATION_RECURRENCE_REQUIRED",
                "completed_demonstration_number": 3 - remaining,
                "automatic_batch_size": 3,
                "remaining_demonstrations_for_next_batch": remaining,
            },
        },
    }


def test_tbs2_two_prior_turns_and_real_result_summaries_reach_next_model_turn() -> None:
    projection = _Projection()
    model = _ContextAwareModel(OP_LEARNING_PROGRESS)
    _turns, conversation = _conversation(projection, model)
    session = "teaching.tbs2.a"

    first = conversation.submit_turn(
        turn_id="tbs2.turn.1",
        user_text="刚才那遍算了吗？",
        session_id=session,
    )
    assert first["admitted"] is True
    assert conversation.record_dispatch_result(
        _dispatch_receipt(
            turn_id="tbs2.turn.1",
            session_id=session,
            revision=7,
            operation=OP_LEARNING_PROGRESS,
            assistant_message="刚才那遍已经计入，现在还差 2 遍。",
            remaining=2,
        )
    ) is True

    second = conversation.submit_turn(
        turn_id="tbs2.turn.2",
        user_text="那现在还差几次？",
        session_id=session,
    )
    assert second["admitted"] is True
    assert conversation.record_dispatch_result(
        _dispatch_receipt(
            turn_id="tbs2.turn.2",
            session_id=session,
            revision=7,
            operation=OP_LEARNING_PROGRESS,
            assistant_message="现在还差 1 遍。",
            remaining=1,
        )
    ) is True

    model.operation = OP_DEMONSTRATION_BEGIN
    preview = conversation.preview(
        user_text="好，那我继续。",
        session_id=session,
    )
    assert preview["ok"] is True
    assert preview["proposed_operation"] == OP_DEMONSTRATION_BEGIN
    recent = model.calls[-1]["recent_context"]
    assert [item["kind"] for item in recent] == [
        "user_intent",
        "operation_result",
        "user_intent",
        "operation_result",
    ]
    assert recent[0]["user_text"] == "刚才那遍算了吗？"
    assert recent[1]["factual_result"]["assistant_message"] == "刚才那遍已经计入，现在还差 2 遍。"
    assert recent[2]["user_text"] == "那现在还差几次？"
    assert recent[3]["factual_result"]["learning_progress"]["remaining_demonstrations_for_next_batch"] == 1
    assert "secret_blob" not in recent[1]["factual_result"]
    assert preview["recent_context_count"] == 4


def test_tbs2_foreign_session_context_is_excluded_from_model_input() -> None:
    projection = _Projection()
    model = _ContextAwareModel(OP_LEARNING_PROGRESS)
    _turns, conversation = _conversation(projection, model)

    first = conversation.submit_turn(
        turn_id="tbs2.session-a",
        user_text="还差几次？",
        session_id="teaching.tbs2.a",
    )
    assert first["admitted"] is True
    assert conversation.record_dispatch_result(
        _dispatch_receipt(
            turn_id="tbs2.session-a",
            session_id="teaching.tbs2.a",
            revision=7,
            operation=OP_LEARNING_PROGRESS,
            assistant_message="A 会话结果。",
            remaining=2,
        )
    ) is True

    conversation.preview(
        user_text="刚才那个呢？",
        session_id="teaching.tbs2.b",
    )
    assert model.calls[-1]["session_id"] == "teaching.tbs2.b"
    assert model.calls[-1]["recent_context"] == []


def test_tbs2_future_revision_context_is_excluded_and_unknown_dispatch_cannot_inject_context() -> None:
    projection = _Projection()
    model = _ContextAwareModel(OP_LEARNING_PROGRESS)
    _turns, conversation = _conversation(projection, model)
    session = "teaching.tbs2.a"

    admitted = conversation.submit_turn(
        turn_id="tbs2.future",
        user_text="还差几次？",
        session_id=session,
    )
    assert admitted["admitted"] is True
    assert conversation.record_dispatch_result(
        _dispatch_receipt(
            turn_id="tbs2.future",
            session_id=session,
            revision=7,
            operation=OP_LEARNING_PROGRESS,
            assistant_message="revision 7 result",
            remaining=2,
        )
    ) is True

    assert conversation.record_dispatch_result(
        _dispatch_receipt(
            turn_id="unknown.turn",
            session_id=session,
            revision=7,
            operation=OP_LEARNING_PROGRESS,
            assistant_message="must be rejected",
            remaining=2,
        )
    ) is False

    projection.revision_by_session[session] = 6
    snapshot = conversation.recent_context_snapshot(
        session_id=session,
        max_session_revision=6,
    )
    assert snapshot == []

    conversation.preview(
        user_text="之前那次呢？",
        session_id=session,
    )
    assert model.calls[-1]["recent_context"] == []


class _ReasoningAdapter:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def invoke(self, *, admission, state, prompt_text, summary_enum, constraints):
        self.calls.append(
            {
                "admission": admission,
                "state": state,
                "prompt_text": prompt_text,
                "summary_enum": tuple(summary_enum),
                "constraints": tuple(constraints),
            }
        )
        return SimpleNamespace(
            ok=True,
            summary=OP_LEARNING_PROGRESS,
            confidence=0.9,
            recommendations=("明白，你是在问刚才那遍有没有算进去。",),
            requires_human=False,
            result_ref="reasoning:tbs2.real-service-fixture",
            error_code="",
            detail="",
        )


def test_tbs2_mt2_cognitive_state_contains_bounded_same_session_recent_context() -> None:
    adapter = _ReasoningAdapter()
    service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=adapter,
        now_ms=lambda: 1000,
        monotonic_ms=lambda: 1000,
    )
    projection = _Projection().snapshot(session_id="teaching.tbs2.a")
    recent_context = [
        {
            "kind": "user_intent",
            "turn_id": "t1",
            "session_id": "teaching.tbs2.a",
            "source_session_revision": 6,
            "user_text": "我演示完了",
            "admitted_operation": "teaching_demonstration_handoff",
        },
        {
            "kind": "operation_result",
            "turn_id": "t1",
            "session_id": "teaching.tbs2.a",
            "source_session_revision": 6,
            "operation": "teaching_demonstration_handoff",
            "result_ref": "receipt:t1",
            "factual_result": {
                "assistant_message": "第 1/3 遍已经收好。",
                "remaining_demonstrations_for_next_batch": 2,
            },
        },
        {
            "kind": "user_intent",
            "turn_id": "foreign",
            "session_id": "teaching.other",
            "source_session_revision": 1,
            "user_text": "this must be filtered",
            "admitted_operation": OP_LEARNING_PROGRESS,
        },
    ]

    result = service.propose(
        user_text="刚才那遍算了吗？",
        projection=projection,
        recent_context=recent_context,
    )

    assert result["resolved"] is True
    assert result["proposed_operation"] == OP_LEARNING_PROGRESS
    assert result["recent_context_used_count"] == 2
    assert result["recent_context_session_id"] == "teaching.tbs2.a"
    call = adapter.calls[0]
    beliefs = [belief.proposition for belief in call["state"].beliefs]
    recent_belief = next(
        item for item in beliefs if item.startswith("Recent bounded Teaching conversation context:")
    )
    assert "第 1/3 遍已经收好" in recent_belief
    assert "我演示完了" in recent_belief
    assert "this must be filtered" not in recent_belief
    assert "previous factual operation results" in call["prompt_text"]


def test_tbs2_product_wiring_mirrors_gtp5_receipt_without_new_control_operation() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    source = (
        (root / "automation_studio" / "resident_local_control.py").read_text(encoding="utf-8")
        + "\n"
        + (root / "automation_studio" / "resident_control" / "teaching_handlers.py").read_text(encoding="utf-8")
    )
    dispatch_idx = source.index("dispatch_receipt = self._teaching_turn_dispatch_service.dispatch(")
    mirror_idx = source.index(
        "self._teaching_conversation_mode_service.record_dispatch_result(dispatch_receipt)"
    )
    return_idx = source.index("return dispatch_receipt", mirror_idx)
    assert dispatch_idx < mirror_idx < return_idx
    assert "CONTROL_TEACHING_CONVERSATION_CONTEXT_APPEND" not in source
