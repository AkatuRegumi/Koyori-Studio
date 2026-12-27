from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

from automation_studio.guided_teaching_conversation_mode import (
    GTP3_NEGATED_OR_CANCELLED,
    GuidedTeachingConversationModeService,
)
from automation_studio.guided_teaching_model_intent_proposal import (
    MT2_MODEL_OPERATION_NOT_CURRENT_GTP1_OPTION,
    MT2_MODEL_OPTION_PROPOSED,
    GuidedTeachingModelIntentProposalService,
)
from automation_studio.guided_teaching_operation_contract import (
    OP_APPEND_EVIDENCE,
    OP_DEMONSTRATION_BEGIN,
    OP_LEARNING_PROGRESS,
    OP_START,
    OP_VISUAL_PROBE,
)
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService


class _ReasoningAdapter:
    def __init__(
        self,
        summary: str,
        *,
        requires_human: bool = False,
        recommendations: tuple[str, ...] = (),
    ) -> None:
        self.summary = summary
        self.requires_human = requires_human
        self.recommendations = recommendations
        self.calls: list[dict] = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            ok=True,
            summary=self.summary,
            requires_human=self.requires_human,
            confidence=0.91,
            recommendations=self.recommendations,
            result_ref="reasoning:mt2.fixture",
            error_code="",
            detail="",
        )


class _Projection:
    def __init__(self, *, options: list[dict], session_id: str = "teaching.mt2", revision: int = 3) -> None:
        self.options = deepcopy(options)
        self.session_id = session_id
        self.revision = revision
        self.hash = "sha256:mt2-current-projection"

    def snapshot(self, *, session_id: str = "") -> dict:
        return {
            "available": True,
            "projection_hash": self.hash,
            "found": bool(self.session_id),
            "session_id": self.session_id,
            "session_revision": self.revision,
            "stage": "REFERENCE_GROUNDED",
            "classroom_state": "ACTIVE",
            "required_human_input": {},
            "next_step_options": deepcopy(self.options),
        }


def _option(operation: str, reason: str, *, human: bool = False) -> dict:
    return {
        "operation": operation,
        "reason_code": reason,
        "human_input_required": human,
        "admission_authority": False,
        "execution_authority": False,
    }


def test_mt2_model_reasoning_can_only_return_one_exact_current_gtp1_option() -> None:
    adapter = _ReasoningAdapter(OP_VISUAL_PROBE)
    service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=adapter,
        now_ms=lambda: 1000,
        monotonic_ms=lambda: 1000,
    )
    projection = _Projection(
        options=[
            _option(OP_APPEND_EVIDENCE, "append", human=True),
            _option(OP_VISUAL_PROBE, "probe", human=True),
        ]
    ).snapshot()

    result = service.propose(user_text="那先看看我说的这个目标吧", projection=projection)

    assert result["resolved"] is True
    assert result["reason"] == MT2_MODEL_OPTION_PROPOSED
    assert result["proposed_operation"] == OP_VISUAL_PROBE
    assert result["source_projection_hash"] == projection["projection_hash"]
    assert result["exact_current_option_ids"] == [OP_APPEND_EVIDENCE, OP_VISUAL_PROBE]
    assert result["untrusted_model_proposal"] is True
    assert result["admission_performed"] is False
    assert result["operation_dispatch_performed"] is False
    assert result["execution_authority"] is False
    assert len(adapter.calls) == 1
    prompt = adapter.calls[0]["prompt_text"]
    assert "ONLY from the exact current GTP1 option identifiers" in prompt
    assert "GTP2 remains" in prompt


def test_mt2_contextual_model_receives_teaching_state_progress_and_human_labels() -> None:
    adapter = _ReasoningAdapter(
        OP_DEMONSTRATION_BEGIN,
        recommendations=("明白，你想再演示一遍。",),
    )
    service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=adapter,
        now_ms=lambda: 1000,
        monotonic_ms=lambda: 1000,
    )
    projection = {
        "available": True,
        "projection_hash": "sha256:mt2-contextual",
        "found": True,
        "session_id": "teaching.contextual",
        "session_revision": 5,
        "stage": "READY_TO_TRY",
        "classroom_state": "ACTIVE",
        "teaching_subject": "打开这个面板",
        "blocking": False,
        "blocking_reason": "",
        "required_human_input": {
            "required": True,
            "kind": "reference_image_or_teaching_instruction",
            "reason_code": "GTP1_READY_FOR_FIRST_TEACHING_TRY",
        },
        "fact_summary": {
            "attempt_count": 0,
            "verification_count": 0,
            "durable_feedback_recorded": False,
        },
        "learning_progress": {
            "stage": "DEMONSTRATION_RECURRENCE_REQUIRED",
            "completed_demonstration_number": 1,
            "automatic_batch_size": 3,
            "remaining_demonstrations_for_next_batch": 2,
            "human_review_handoff_available": False,
        },
        "demonstration_observation": {
            "guided_teaching_demonstration_armed": False,
            "current_demonstration_number": 0,
            "automatic_recurrence_batch_size": 3,
            "remaining_demonstrations_after_current": 0,
            "evidence_handoff_ready": False,
            "evidence_handoff_completed": True,
        },
        "next_step_options": [
            _option(OP_DEMONSTRATION_BEGIN, "demo", human=True),
            _option(OP_LEARNING_PROGRESS, "progress"),
        ],
    }

    result = service.propose(user_text="那我再来一次", projection=projection)

    assert result["resolved"] is True
    assert result["proposed_operation"] == OP_DEMONSTRATION_BEGIN
    assert result["contextual_projection_used"] is True
    assert result["user_facing_acknowledgement"] == "明白，你想再演示一遍。"

    call = adapter.calls[0]
    prompt = call["prompt_text"]
    assert "not as a keyword lookup" in prompt
    assert "again, continue" in prompt
    constraints = "\n".join(call["constraints"])
    assert "看用户演示一遍" in constraints
    propositions = [belief.proposition for belief in call["state"].beliefs]
    assert any("打开这个面板" in item for item in propositions)
    assert any('"completed_demonstration_number":1' in item for item in propositions)
    assert any('"remaining_demonstrations_for_next_batch":2' in item for item in propositions)


def test_mt2_model_cannot_invent_an_operation_outside_current_gtp1_options() -> None:
    adapter = _ReasoningAdapter(OP_START)
    service = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=adapter,
        now_ms=lambda: 1000,
        monotonic_ms=lambda: 1000,
    )
    projection = _Projection(
        options=[
            _option(OP_APPEND_EVIDENCE, "append", human=True),
            _option(OP_VISUAL_PROBE, "probe", human=True),
        ]
    ).snapshot()

    result = service.propose(user_text="继续处理一下", projection=projection)

    assert result["resolved"] is False
    assert result["reason"] == MT2_MODEL_OPERATION_NOT_CURRENT_GTP1_OPTION
    assert result["proposed_operation"] == ""
    assert result["detail"] == OP_START
    assert result["admission_performed"] is False
    assert result["operation_dispatch_performed"] is False


class _ModelProposal:
    def __init__(self, operation: str, *, acknowledgement: str = "") -> None:
        self.operation = operation
        self.acknowledgement = acknowledgement
        self.calls = 0

    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        self.calls += 1
        option = next(item for item in projection["next_step_options"] if item["operation"] == self.operation)
        return {
            "resolved": True,
            "reason": MT2_MODEL_OPTION_PROPOSED,
            "proposed_operation": self.operation,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "source_projection_hash": projection["projection_hash"],
            "option_reason_code": option["reason_code"],
            "human_input_required": option["human_input_required"],
            "model_result_ref": "reasoning:fixture",
            "user_facing_acknowledgement": self.acknowledgement,
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


def test_mt2_unresolved_natural_language_may_enter_existing_gtp2_admission_only_after_exact_option_proposal() -> None:
    projection = _Projection(
        options=[
            _option(OP_APPEND_EVIDENCE, "append", human=True),
            _option(OP_VISUAL_PROBE, "probe", human=True),
        ]
    )
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    model = _ModelProposal(OP_VISUAL_PROBE)
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=model,
    )

    result = conversation.submit_turn(
        turn_id="mt2.turn.model-assisted",
        user_text="那我们先按你现在能做的方式确认一下这个目标",
        session_id=projection.session_id,
    )

    assert model.calls == 1
    assert result["admitted"] is True
    assert result["admitted_operation"] == OP_VISUAL_PROBE
    assert result["proposal_source"] == "model_assisted_exact_gtp1_option"
    assert result["source_projection_hash"] == projection.hash
    assert result["operation_dispatch_performed"] is False
    assert result["automatic_followup"] is False


def test_mt2_natural_repeat_phrase_uses_contextual_model_and_preserves_acknowledgement() -> None:
    projection = _Projection(
        options=[
            _option(OP_DEMONSTRATION_BEGIN, "demo", human=True),
            _option(OP_LEARNING_PROGRESS, "progress"),
        ]
    )
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    model = _ModelProposal(
        OP_DEMONSTRATION_BEGIN,
        acknowledgement="明白，你想再演示一遍。",
    )
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=model,
    )

    result = conversation.submit_turn(
        turn_id="mt2.turn.repeat-natural",
        user_text="我再演示一遍",
        session_id=projection.session_id,
    )

    assert model.calls == 1
    assert result["admitted"] is True
    assert result["admitted_operation"] == OP_DEMONSTRATION_BEGIN
    assert result["proposal_source"] == "model_assisted_exact_gtp1_option"
    assert result["user_facing_acknowledgement"] == "明白，你想再演示一遍。"


def test_mt2_generic_continue_with_multiple_current_options_defers_to_contextual_model() -> None:
    projection = _Projection(
        options=[
            _option(OP_DEMONSTRATION_BEGIN, "demo", human=True),
            _option(OP_LEARNING_PROGRESS, "progress"),
        ]
    )
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    model = _ModelProposal(
        OP_DEMONSTRATION_BEGIN,
        acknowledgement="好，我知道你要继续演示。",
    )
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=model,
    )

    result = conversation.submit_turn(
        turn_id="mt2.turn.continue-contextual",
        user_text="那我继续",
        session_id=projection.session_id,
    )

    assert model.calls == 1
    assert result["admitted"] is True
    assert result["admitted_operation"] == OP_DEMONSTRATION_BEGIN
    assert result["proposal_source"] == "model_assisted_exact_gtp1_option"
    assert result["user_facing_acknowledgement"] == "好，我知道你要继续演示。"


def test_mt2_ordinary_teaching_semantics_use_model_while_explicit_safety_stop_stays_deterministic() -> None:
    projection = _Projection(
        options=[
            _option(OP_APPEND_EVIDENCE, "append", human=True),
            _option(OP_VISUAL_PROBE, "probe", human=True),
        ]
    )
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]

    append_model = _ModelProposal(OP_APPEND_EVIDENCE)
    append_conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=append_model,
    )
    reference = append_conversation.preview(
        user_text="这是参考图",
        session_id=projection.session_id,
    )
    assert append_model.calls == 1
    assert reference["ok"] is True
    assert reference["proposed_operation"] == OP_APPEND_EVIDENCE
    assert reference["proposal_source"] == "model_assisted_exact_gtp1_option"

    visual_model = _ModelProposal(OP_VISUAL_PROBE)
    visual_conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=visual_model,
    )
    visual = visual_conversation.preview(
        user_text="你帮我认一下这个",
        session_id=projection.session_id,
    )
    assert visual_model.calls == 1
    assert visual["ok"] is True
    assert visual["proposed_operation"] == OP_VISUAL_PROBE
    assert visual["proposal_source"] == "model_assisted_exact_gtp1_option"

    negated = visual_conversation.preview(
        user_text="先别继续了",
        session_id=projection.session_id,
    )
    assert negated["ok"] is False
    assert negated["reason"] == GTP3_NEGATED_OR_CANCELLED
    assert negated["proposal_source"] == "deterministic_safety_stop"
    assert visual_model.calls == 1


def test_mt2_product_wiring_reuses_single_ca1_model_host_and_does_not_add_execution_path() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    assert source.count("KoyoriConversationActivationService.create_default(") == 1
    assert "GuidedTeachingModelIntentProposalService(" in source
    assert "model_intent_proposal_service=self._teaching_model_intent_proposal_service" in source

    proposal_source = (root / "automation_studio" / "guided_teaching_model_intent_proposal.py").read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "InputService",
        "semantic_action_executor",
        "canonical_application_run_service",
        "resident_request_inbox",
        "subprocess",
        "threading.Thread",
    )
    for token in forbidden:
        assert token not in proposal_source
