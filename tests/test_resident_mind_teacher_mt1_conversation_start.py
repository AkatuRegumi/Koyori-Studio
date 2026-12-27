from __future__ import annotations

from types import SimpleNamespace

from automation_studio.guided_teaching_conversation_mode import (
    GuidedTeachingConversationModeService,
)
from automation_studio.guided_teaching_operation_contract import OP_START
from automation_studio.guided_teaching_turn_admission import (
    GuidedTeachingTurnAdmissionService,
)
from automation_studio.guided_teaching_turn_dispatch import (
    GuidedTeachingTurnDispatchBridgeService,
)
from automation_studio.teaching_session import TeachingSessionService


REGRESSION_META = {
    "tiers": ("focused", "resident_mind_teacher"),
    "area": "resident_mind_teacher_conversation_start",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _StartModelProposal:
    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        return {
            "resolved": True,
            "reason": "MT2_MODEL_OPTION_PROPOSED",
            "proposed_operation": OP_START,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "user_facing_acknowledgement": "明白，你要开始教我这个任务。",
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_provider_id": "provider.mt1.fixture",
            "model_id": "model.mt1.fixture",
            "model_request_id": "request:mt1",
            "model_result_ref": "reasoning:mt1",
            "model_terminal_status": "ADVICE_AVAILABLE",
            "model_error_code": "",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


class _IdleProjection:
    def snapshot(self, *, session_id: str = "") -> dict:
        return {
            "available": True,
            "found": False,
            "active_session_id": "",
            "session_id": "",
            "session_revision": 0,
            "projection_hash": "sha256:mt1-idle-projection",
            "stage": "NO_ACTIVE_SESSION",
            "classroom_state": "IDLE",
            "required_human_input": {
                "required": True,
                "kind": "teaching_subject_or_goal",
                "reason_code": "GTP1_NO_ACTIVE_TEACHING_SESSION",
            },
            "next_step_options": [
                {
                    "operation": OP_START,
                    "reason_code": "GTP1_START_NEW_TEACHING_SESSION",
                    "human_input_required": True,
                    "admission_authority": False,
                    "execution_authority": False,
                }
            ],
        }


def _conversation_stack():
    projection = _IdleProjection()
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,
        turn_admission_service=turns,
        model_intent_proposal_service=_StartModelProposal(),
    )
    return projection, turns, conversation


def test_explicit_teach_utterance_materializes_safe_start_payload() -> None:
    _projection, _turns, conversation = _conversation_stack()

    preview = conversation.preview(user_text="我教你怎么打开计算器")

    assert preview["ok"] is True
    assert preview["proposed_operation"] == OP_START
    assert preview["operation_payload_ready"] is True
    assert preview["conversation_direct_dispatch"] is True
    payload = preview["operation_payload_proposal"]
    assert payload["goal_ref"].startswith("resident.teaching.goal.")
    assert payload["teaching_subject"] == "打开计算器"
    assert preview["actuation_context_required"] is False
    assert preview["operation_dispatch_performed"] is False
    assert preview["conversation_start_payload_is_execution_authority"] is False


def test_same_teaching_subject_gets_stable_goal_ref_without_execution_authority() -> None:
    _projection, _turns, conversation = _conversation_stack()

    first = conversation.preview(user_text="教你打开计算器")
    second = conversation.preview(user_text="我来教你怎么打开计算器")

    assert first["operation_payload_proposal"]["goal_ref"] == second["operation_payload_proposal"]["goal_ref"]
    assert first["operation_payload_proposal"]["teaching_subject"] == "打开计算器"
    assert second["operation_payload_proposal"]["teaching_subject"] == "打开计算器"
    assert first["runner_authority"] is False
    assert first["input_authority"] is False
    assert first["blueprint_mutation_authority"] is False


def test_admitted_conversation_start_dispatches_exactly_existing_gt1_start() -> None:
    projection, turns, conversation = _conversation_stack()
    teaching = TeachingSessionService(now_ms=lambda: 123456)

    turn = conversation.submit_turn(
        turn_id="mt1.turn.start",
        user_text="我教你怎么打开计算器",
    )
    assert turn["admitted"] is True
    assert turn["admitted_operation"] == OP_START
    assert turn["conversation_direct_dispatch"] is True

    unused = SimpleNamespace()
    dispatch = GuidedTeachingTurnDispatchBridgeService(
        projection_service=projection,
        turn_admission_service=turns,
        conversation_mode_service=conversation,
        actuation_context_service=unused,
        teaching_session_service=teaching,
        visual_probe_service=unused,
        failure_inspection_service=unused,
        correction_verification_service=unused,
        action_teaching_service=unused,
        learning_feedback_service=unused,
    )

    receipt = dispatch.dispatch(
        turn_id="mt1.turn.start",
        expected_admission_id=turn["admission_id"],
        expected_admission_content_hash=turn["admission"]["admission_content_hash"],
        operation_payload={},
    )

    assert receipt["dispatch_ok"] is True
    assert receipt["admitted_operation"] == OP_START
    assert receipt["operation_invocation_count"] == 1
    assert receipt["automatic_followup"] is False

    snapshot = teaching.snapshot()
    assert snapshot["found"] is True
    session = snapshot["session"]
    assert session["goal_ref"].startswith("resident.teaching.goal.")
    assert session["teaching_subject"] == "打开计算器"
    assert snapshot["execution_authority"] is False
