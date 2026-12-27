from __future__ import annotations

from copy import deepcopy

from automation_studio.guided_teaching_conversation_mode import (
    GTP3_NEGATED_OR_CANCELLED,
    GuidedTeachingConversationModeService,
)
from automation_studio.guided_teaching_operation_contract import (
    OP_DEMONSTRATION_BEGIN,
    OP_LEARNING_PROGRESS,
    OP_START,
)
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService


def _option(operation: str, *, human: bool = False) -> dict:
    return {
        "operation": operation,
        "reason_code": "tbs1.fixture",
        "human_input_required": human,
        "admission_authority": False,
        "execution_authority": False,
    }


class _Projection:
    def __init__(self, *, stage: str, options: list[dict], session_id: str = "teaching.tbs1") -> None:
        self.stage = stage
        self.options = deepcopy(options)
        self.session_id = session_id
        self.revision = 7

    def snapshot(self, *, session_id: str = "") -> dict:
        effective_session = session_id or self.session_id
        return {
            "available": True,
            "found": self.stage != "NO_ACTIVE_SESSION",
            "session_id": effective_session if self.stage != "NO_ACTIVE_SESSION" else "",
            "session_revision": self.revision if self.stage != "NO_ACTIVE_SESSION" else 0,
            "stage": self.stage,
            "classroom_state": "IDLE" if self.stage == "NO_ACTIVE_SESSION" else "ACTIVE",
            "projection_hash": f"sha256:tbs1:{self.stage}:{','.join(item['operation'] for item in self.options)}",
            "teaching_subject": "打开这个面板",
            "next_step_options": deepcopy(self.options),
            "required_human_input": {},
            "learning_progress": {},
            "demonstration_observation": {},
        }


class _ModelProposal:
    def __init__(self, operation: str) -> None:
        self.operation = operation
        self.calls: list[dict] = []

    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        self.calls.append(
            {
                "user_text": user_text,
                "stage": projection["stage"],
                "options": [item["operation"] for item in projection["next_step_options"]],
            }
        )
        option = next(
            item
            for item in projection["next_step_options"]
            if item["operation"] == self.operation
        )
        return {
            "resolved": True,
            "reason": "TBS1_MODEL_OPTION",
            "proposed_operation": self.operation,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "source_projection_hash": projection["projection_hash"],
            "source_session_revision": projection["session_revision"],
            "source_stage": projection["stage"],
            "source_classroom_state": projection["classroom_state"],
            "option_reason_code": option["reason_code"],
            "human_input_required": option["human_input_required"],
            "model_result_ref": "reasoning:tbs1.fixture",
            "user_facing_acknowledgement": "",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


def _conversation(projection: _Projection, model: _ModelProposal | None):
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=model,
    )
    return turns, conversation


def test_tbs1_exact_start_command_is_the_only_trivial_semantic_fast_path() -> None:
    projection = _Projection(
        stage="NO_ACTIVE_SESSION",
        options=[_option(OP_START)],
    )
    _turns, conversation = _conversation(projection, None)

    exact = conversation.preview(user_text="开始教学")
    assert exact["ok"] is True
    assert exact["proposed_operation"] == OP_START
    assert exact["proposal_source"] == "deterministic_trivial_fast_path"

    natural = conversation.preview(user_text="我教你怎么打开这个面板")
    assert natural["ok"] is False
    assert natural["proposed_operation"] == ""
    assert natural["proposal_source"] == "model_first_ordinary_semantics"


def test_tbs1_natural_teaching_start_goes_through_brain_then_exact_gtp2() -> None:
    projection = _Projection(
        stage="NO_ACTIVE_SESSION",
        options=[_option(OP_START)],
    )
    model = _ModelProposal(OP_START)
    turns, conversation = _conversation(projection, model)

    result = conversation.submit_turn(
        turn_id="tbs1.start.natural",
        user_text="我教你怎么打开这个面板",
    )

    assert len(model.calls) == 1
    assert result["admitted"] is True
    assert result["admitted_operation"] == OP_START
    assert result["proposal_source"] == "model_assisted_exact_gtp1_option"
    assert result["operation_payload_proposal"]["teaching_subject"] == "打开这个面板"
    assert result["operation_dispatch_performed"] is False
    assert turns.snapshot(turn_id="tbs1.start.natural")["found"] is True


def test_tbs1_single_current_option_never_becomes_user_intent_without_brain() -> None:
    projection = _Projection(
        stage="OBSERVING_DEMONSTRATION",
        options=[_option(OP_LEARNING_PROGRESS)],
    )
    model = _ModelProposal(OP_LEARNING_PROGRESS)
    _turns, conversation = _conversation(projection, model)

    result = conversation.submit_turn(
        turn_id="tbs1.single-option.continue",
        user_text="那我继续",
        session_id=projection.session_id,
    )

    assert len(model.calls) == 1
    assert result["admitted"] is True
    assert result["admitted_operation"] == OP_LEARNING_PROGRESS
    assert result["proposal_source"] == "model_assisted_exact_gtp1_option"
    assert result["operation_dispatch_performed"] is False


def test_tbs1_same_contextual_phrase_is_model_interpreted_against_each_stage() -> None:
    ready_projection = _Projection(
        stage="READY_TO_TRY",
        options=[
            _option(OP_DEMONSTRATION_BEGIN, human=True),
            _option(OP_LEARNING_PROGRESS),
        ],
        session_id="teaching.tbs1.ready",
    )
    ready_model = _ModelProposal(OP_DEMONSTRATION_BEGIN)
    _ready_turns, ready = _conversation(ready_projection, ready_model)

    ready_result = ready.submit_turn(
        turn_id="tbs1.continue.ready",
        user_text="那我继续",
        session_id=ready_projection.session_id,
    )
    assert len(ready_model.calls) == 1
    assert ready_result["admitted_operation"] == OP_DEMONSTRATION_BEGIN

    observing_projection = _Projection(
        stage="OBSERVING_DEMONSTRATION",
        options=[_option(OP_LEARNING_PROGRESS)],
        session_id="teaching.tbs1.observing",
    )
    observing_model = _ModelProposal(OP_LEARNING_PROGRESS)
    _observing_turns, observing = _conversation(observing_projection, observing_model)

    observing_result = observing.submit_turn(
        turn_id="tbs1.continue.observing",
        user_text="那我继续",
        session_id=observing_projection.session_id,
    )
    assert len(observing_model.calls) == 1
    assert observing_result["admitted_operation"] == OP_LEARNING_PROGRESS


def test_tbs1_question_containing_suanle_is_not_misclassified_as_cancel() -> None:
    projection = _Projection(
        stage="READY_TO_TRY",
        options=[_option(OP_LEARNING_PROGRESS)],
    )
    model = _ModelProposal(OP_LEARNING_PROGRESS)
    _turns, conversation = _conversation(projection, model)

    result = conversation.submit_turn(
        turn_id="tbs1.progress.counted",
        user_text="刚才那遍算了吗？",
        session_id=projection.session_id,
    )

    assert len(model.calls) == 1
    assert result["admitted"] is True
    assert result["reason"] != GTP3_NEGATED_OR_CANCELLED
    assert result["admitted_operation"] == OP_LEARNING_PROGRESS
    assert result["operation_dispatch_performed"] is False


def test_tbs1_progress_question_uses_brain_and_cannot_dispatch_from_gtp3() -> None:
    projection = _Projection(
        stage="READY_TO_TRY",
        options=[
            _option(OP_DEMONSTRATION_BEGIN, human=True),
            _option(OP_LEARNING_PROGRESS),
        ],
    )
    model = _ModelProposal(OP_LEARNING_PROGRESS)
    _turns, conversation = _conversation(projection, model)

    result = conversation.submit_turn(
        turn_id="tbs1.progress.remaining",
        user_text="还差几次？",
        session_id=projection.session_id,
    )

    assert len(model.calls) == 1
    assert result["admitted"] is True
    assert result["admitted_operation"] == OP_LEARNING_PROGRESS
    assert result["operation_dispatch_performed"] is False
    assert result["operation_invoked"] is False
    assert result["automatic_followup"] is False


def test_tbs1_explicit_safety_stop_is_deterministic_and_never_reaches_brain_or_gtp2() -> None:
    projection = _Projection(
        stage="READY_TO_TRY",
        options=[
            _option(OP_DEMONSTRATION_BEGIN, human=True),
            _option(OP_LEARNING_PROGRESS),
        ],
    )
    model = _ModelProposal(OP_DEMONSTRATION_BEGIN)
    turns, conversation = _conversation(projection, model)

    result = conversation.submit_turn(
        turn_id="tbs1.stop",
        user_text="先别继续了",
        session_id=projection.session_id,
    )

    assert model.calls == []
    assert result["ok"] is False
    assert result["admitted"] is False
    assert result["reason"] == GTP3_NEGATED_OR_CANCELLED
    assert result["proposal_source"] == "deterministic_safety_stop"
    assert turns.snapshot(turn_id="tbs1.stop")["found"] is False
