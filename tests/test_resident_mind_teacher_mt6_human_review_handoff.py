from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from automation_studio.guided_teaching_conversation_mode import GuidedTeachingConversationModeService
from automation_studio.guided_teaching_learning_progress import (
    STAGE_GROUNDING_REVIEW_REQUIRED,
    STAGE_WORKFLOW_SUBJECT_READY,
    GuidedTeachingLearningProgressService,
)
from automation_studio.guided_teaching_operation_contract import OP_HUMAN_REVIEW_HANDOFF
from automation_studio.guided_teaching_product_projection import GuidedTeachingProductProjectionService
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.guided_teaching_turn_dispatch import GuidedTeachingTurnDispatchBridgeService
from automation_studio.teaching_session import TeachingSessionService


class _ReviewModelProposal:
    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        return {
            "resolved": True,
            "reason": "MT2_MODEL_OPTION_PROPOSED",
            "proposed_operation": OP_HUMAN_REVIEW_HANDOFF,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "user_facing_acknowledgement": "明白，我带你去当前审核。",
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_provider_id": "provider.mt6.fixture",
            "model_id": "model.mt6.fixture",
            "model_request_id": "request:mt6",
            "model_result_ref": "reasoning:mt6",
            "model_terminal_status": "ADVICE_AVAILABLE",
            "model_error_code": "",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


class _Demo:
    def status(self) -> dict[str, Any]:
        return {
            "latest_teaching_session_id": "teaching.mt6",
            "latest_learning_session_id": "learning.mt6",
            "guided_teaching_demonstration_armed": False,
        }


class _Evidence:
    def source_for_learning_session(self, *, learning_session_id: str) -> dict[str, Any]:
        assert learning_session_id == "learning.mt6"
        return {
            "found": True,
            "source": {
                "episode_id": "episode.mt6",
                "learning_session_id": learning_session_id,
                "cohort_key": "cohort.mt6",
                "state": "HD7_READY",
            },
        }

    def cohort_progress(self, *, cohort_key: str) -> dict[str, Any]:
        assert cohort_key == "cohort.mt6"
        return {
            "cohort_key": cohort_key,
            "ready_unconsumed_source_count": 0,
            "automatic_batch_size": 3,
            "batch_count": 1,
            "latest_batch": {
                "batch_id": "ls3.batch.mt6",
                "grounding_review_request_id": "gr1.request.mt6",
                "stable_core_count": 1,
            },
        }

    def status(self) -> dict[str, Any]:
        return {
            "source_count": 3,
            "largest_ready_cohort_size": 0,
            "automatic_batch_size": 3,
        }


class _Grounding:
    def __init__(self) -> None:
        self.submit_calls = 0

    def request_snapshot(self, request_id: str) -> dict[str, Any]:
        assert request_id == "gr1.request.mt6"
        return {
            "request_id": request_id,
            "state": "PENDING",
            "created_at_ms": 123,
            "review_source_kind": "manual_hd9a_stable_recurrence_core",
            "review_item_count": 1,
            "review_items": [
                {
                    "stable_recurrence_core_candidate_id": "hd9a.core.mt6",
                    "review_disposition": "pending",
                    "transition_support_signature_hash": "sha256:mt6",
                }
            ],
        }

    def pending(self, *, limit: int = 100) -> dict[str, Any]:
        request = self.request_snapshot("gr1.request.mt6")
        return {
            "pending_request_count": 1,
            "returned_request_count": 1,
            "pending_requests": [request][:limit],
        }


def _progress_service() -> tuple[GuidedTeachingLearningProgressService, _Grounding]:
    grounding = _Grounding()
    service = GuidedTeachingLearningProgressService(
        demonstration_observation_service=_Demo(),
        learning_evidence_projection_provider=lambda: _Evidence(),
        grounding_review_provider=lambda: grounding,
        learned_capability_lifecycle_provider=lambda: None,
        candidate_verification_provider=lambda: None,
        realization_review_provider=lambda: None,
        admission_provider=lambda: None,
    )
    return service, grounding


def test_mt6_pending_grounding_review_handoff_reuses_existing_lwx1_lwx2_and_submits_nothing() -> None:
    service, grounding = _progress_service()

    result = service.review_handoff(teaching_session_id="teaching.mt6")

    assert result["handoff_available"] is True
    assert result["product_surface"] == "desktop_shell.learning_control_center"
    assert result["task_guide_route"] == "continue_learning"
    assert result["recommended_inspector_route"] == "grounding_review"
    assert result["grounding_review_request_id"] == "gr1.request.mt6"
    assert result["workflow_subject_id"].startswith("lwx.review.")
    assert "语义确认页面" in result["assistant_message"]
    assert grounding.submit_calls == 0
    assert result["review_submitted"] is False
    assert result["blueprint_materialized"] is False
    assert result["canonical_run_submitted"] is False
    assert result["capability_promoted"] is False


def test_mt6_ready_candidate_review_handoff_reuses_existing_lwx2_route_without_mutation() -> None:
    service, _grounding = _progress_service()
    subject = {
        "workflow_subject_id": "lwx.subject.mt6",
        "identity_scope": "candidate_workflow",
        "workflow_state": "ACTIVE",
        "source_kind": "human_demonstration",
        "semantic_identity": {
            "intent_family": "open_panel",
            "environment_contract_id": "env.mt6",
            "before_human_literal": "closed",
            "after_human_literal": "open",
        },
        "current_stage": "blueprint_review",
        "stages": [
            {
                "stage_id": "evidence",
                "status": "COMPLETE",
                "summary": "Evidence ready.",
                "human_authority_required": False,
            },
            {
                "stage_id": "semantic_grounding",
                "status": "COMPLETE",
                "summary": "Grounded.",
                "human_authority_required": False,
            },
            {
                "stage_id": "realization",
                "status": "COMPLETE",
                "summary": "Draft exists.",
                "human_authority_required": False,
            },
            {
                "stage_id": "blueprint_review",
                "status": "PENDING_HUMAN",
                "summary": "Review draft.",
                "human_authority_required": True,
            },
            {
                "stage_id": "verification",
                "status": "BLOCKED",
                "summary": "Wait review.",
                "human_authority_required": False,
            },
            {
                "stage_id": "admission",
                "status": "BLOCKED",
                "summary": "Wait verification.",
                "human_authority_required": False,
            },
        ],
        "next_human_action": {
            "action_id": "review_blueprint_draft",
            "authority_kind": "human_judgment",
            "summary": "Approve or reject the current normal Saved Blueprint draft.",
        },
        "mechanical_steps_before_human_action": [],
        "blocking_reasons": [],
        "linked_durable_facts": {
            "source_set_hash": "sha256:mt6",
            "review_id": "dr4.review.mt6",
        },
    }
    workflow = {
        "subjects": [subject],
        "current_subject": subject,
        "evidence_summary": {
            "source_count": 3,
            "pending_grounding_review_count": 0,
            "candidate_count": 1,
        },
        "facet_health": {},
    }
    service.snapshot = lambda *, teaching_session_id: {  # type: ignore[method-assign]
        "stage": STAGE_WORKFLOW_SUBJECT_READY,
        "teaching_session_id": teaching_session_id,
        "workflow_subject_id": subject["workflow_subject_id"],
        "grounding_review_request_id": "gr1.request.mt6",
        "workflow": workflow,
    }

    result = service.review_handoff(teaching_session_id="teaching.mt6")

    assert result["handoff_available"] is True
    assert result["workflow_subject_id"] == "lwx.subject.mt6"
    assert result["recommended_inspector_route"] == "candidate_review"
    assert "③ 动作草稿审核" in result["assistant_message"]
    assert result["review_submitted"] is False
    assert result["verification_armed"] is False
    assert result["admission_submitted"] is False


def test_mt6_gtp1_gtp2_gtp5_expose_and_dispatch_only_current_review_handoff() -> None:
    teaching = TeachingSessionService(now_ms=lambda: 1000)
    session = teaching.start(
        session_id="teaching.mt6.turn",
        goal_ref="resident.teaching.goal.mt6",
        teaching_subject="打开目标菜单",
    )
    projection = GuidedTeachingProductProjectionService(
        teaching_session_service=teaching,
        learning_progress_snapshot=lambda sid: {
            "stage": STAGE_GROUNDING_REVIEW_REQUIRED,
            "teaching_session_id": sid,
            "grounding_review_request_id": "gr1.request.mt6.turn",
            "read_only": True,
        },
    )
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,
        turn_admission_service=turns,
        model_intent_proposal_service=_ReviewModelProposal(),
    )

    classroom = projection.snapshot(session_id=session["session_id"])
    operations = [item["operation"] for item in classroom["next_step_options"]]
    assert OP_HUMAN_REVIEW_HANDOFF in operations

    turn = conversation.submit_turn(
        turn_id="mt6.turn.review",
        user_text="带我去审核",
        session_id=session["session_id"],
    )
    assert turn["admitted"] is True
    assert turn["admitted_operation"] == OP_HUMAN_REVIEW_HANDOFF

    class _Progress:
        def __init__(self) -> None:
            self.calls = 0

        def review_handoff(self, *, teaching_session_id: str) -> dict[str, Any]:
            self.calls += 1
            assert teaching_session_id == session["session_id"]
            return {
                "ok": True,
                "reason": "MT6_EXISTING_HUMAN_REVIEW_HANDOFF_READY",
                "handoff_available": True,
                "assistant_message": "已定位到现有审核页。",
                "review_submitted": False,
                "input_dispatched": False,
                "runner_invoked": False,
            }

    progress = _Progress()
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
        demonstration_observation_service=None,
        learning_progress_service=progress,  # type: ignore[arg-type]
    )
    receipt = dispatch.dispatch(
        turn_id=turn["turn_id"],
        expected_admission_id=turn["admission_id"],
        expected_admission_content_hash=turn["admission"]["admission_content_hash"],
    )

    assert receipt["dispatch_ok"] is True
    assert receipt["admitted_operation"] == OP_HUMAN_REVIEW_HANDOFF
    assert receipt["operation_result"]["review_submitted"] is False
    assert progress.calls == 1


def test_mt6_existing_pjf9_lwx2_cend_route_carries_exact_subject_and_no_review_authority() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    shell_source = (root / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    progress_source = (root / "automation_studio" / "guided_teaching_learning_progress.py").read_text(encoding="utf-8")

    assert "initial_workflow_subject_id" in shell_source
    assert 'dict(task.details or {}).get("workflow_subject_id", "")' in shell_source
    assert "route_initial_subject=bool(subject_id)" in shell_source
    assert "_route_exact_workflow_subject_to_inspector(initial_subject)" in shell_source
    assert "build_learning_workflow_ui_model" in progress_source

    handoff_start = progress_source.index("    def review_handoff(")
    handoff_source = progress_source[handoff_start:]
    for forbidden in (
        "submit_decision(",
        "submit_review(",
        "author_draft(",
        "arm_verification(",
        "submit_admission(",
        "submit_saved_blueprint(",
        "runtime_plan.runner",
        "InputService(",
    ):
        assert forbidden not in handoff_source
