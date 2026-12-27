from __future__ import annotations

from types import SimpleNamespace

import pytest

from automation_studio.guided_teaching_conversation_mode import GuidedTeachingConversationModeService
from automation_studio.guided_teaching_demonstration_observation import (
    MT3_WINDOW_TARGET_REQUIRED,
    GuidedTeachingDemonstrationObservationError,
    GuidedTeachingDemonstrationObservationService,
)
from automation_studio.guided_teaching_operation_contract import (
    OP_DEMONSTRATION_BEGIN,
    OP_VISUAL_PROBE,
)
from automation_studio.guided_teaching_product_projection import GuidedTeachingProductProjectionService
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.guided_teaching_turn_dispatch import GuidedTeachingTurnDispatchBridgeService
from automation_studio.learning_session_provenance import LearningSessionService
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.teaching_session import TeachingSessionService


class _DemonstrationModelProposal:
    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        return {
            "resolved": True,
            "reason": "MT2_MODEL_OPTION_PROPOSED",
            "proposed_operation": OP_DEMONSTRATION_BEGIN,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "user_facing_acknowledgement": "明白，你要演示一遍。",
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_provider_id": "provider.mt3.fixture",
            "model_id": "model.mt3.fixture",
            "model_request_id": "request:mt3",
            "model_result_ref": "reasoning:mt3",
            "model_terminal_status": "ADVICE_AVAILABLE",
            "model_error_code": "",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


class _Foreground:
    def __init__(self, payload: dict) -> None:
        self.payload = dict(payload)

    def snapshot(self) -> dict:
        return {"current": dict(self.payload)}


class _Orchestration:
    def __init__(self, learning: LearningSessionService) -> None:
        self.learning = learning
        self.reconcile_calls = 0
        self.stop_calls = 0

    def reconcile_once(self) -> dict:
        self.reconcile_calls += 1
        return self.status(refresh_learning=False)

    def prepare_learning_stop(self, *, reason: str) -> dict:
        self.stop_calls += 1
        return {"reason": reason, "manual_recording_terminal_action": "none"}

    def status(self, *, refresh_learning: bool = False) -> dict:
        learning = self.learning.status(refresh=refresh_learning)
        active = learning.get("state") == "ACTIVE"
        return {
            "schema": "fixture_existing_ls2_status",
            "learning_session": learning,
            "human_demonstration_recording": {
                "active": active,
                "input_dispatch_authority": False,
            },
            "manual_recording_owned": active,
            "second_capture_producer": False,
            "second_input_observer": False,
            "input_dispatch_authority": False,
        }


def _lease() -> ResolvedRuntimeWindowLease:
    return ResolvedRuntimeWindowLease(
        lease_id="window.lease:mt3",
        profile_id="window.profile.mt3",
        profile_content_hash="sha256:profile-mt3",
        binding_generation=7,
        window_generation=3,
        resolved_at_ms=1000,
        resolved_hwnd=9001,
        process_id=321,
        current_title="Target",
        window_class="TargetClass",
        process_executable="target.exe",
        client_rect={"left": 0, "top": 0, "right": 800, "bottom": 600},
        window_rect={"left": 0, "top": 0, "right": 800, "bottom": 600},
        dpi=96,
    )


def _window_snapshot(lease: ResolvedRuntimeWindowLease) -> dict:
    return {
        "strict_binding": True,
        "runtime_resolution_blocked": False,
        "matched_window_count": 1,
        "active_profile_id": lease.profile_id,
        "runtime_lease": lease.to_dict(),
        "runner_authority": False,
        "input_authority": False,
        "learning_authority": False,
    }


def _teaching_stack() -> tuple[
    TeachingSessionService,
    GuidedTeachingProductProjectionService,
    GuidedTeachingTurnAdmissionService,
    GuidedTeachingConversationModeService,
    dict,
]:
    teaching = TeachingSessionService(now_ms=lambda: 1000)
    session = teaching.start(
        session_id="teaching.mt3",
        goal_ref="resident.teaching.goal.mt3",
        teaching_subject="打开目标菜单",
    )
    projection = GuidedTeachingProductProjectionService(teaching_session_service=teaching)
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,
        turn_admission_service=turns,
        model_intent_proposal_service=_DemonstrationModelProposal(),
    )
    return teaching, projection, turns, conversation, session


def test_mt3_gtp1_ready_to_try_exposes_visual_or_human_demonstration_without_admitting_either() -> None:
    _teaching, projection, _turns, _conversation, session = _teaching_stack()

    result = projection.snapshot(session_id=session["session_id"])
    operations = [item["operation"] for item in result["next_step_options"]]

    assert result["stage"] == "READY_TO_TRY"
    assert operations[0] == OP_VISUAL_PROBE
    assert OP_DEMONSTRATION_BEGIN in operations
    demo = next(item for item in result["next_step_options"] if item["operation"] == OP_DEMONSTRATION_BEGIN)
    assert demo["human_input_required"] is True
    assert demo["admission_authority"] is False
    assert demo["execution_authority"] is False


def test_mt3_explicit_watch_me_demonstrate_turn_enters_existing_gtp2_admission_and_is_direct_dispatch_ready() -> None:
    teaching, _projection, _turns, conversation, session = _teaching_stack()
    before = teaching.snapshot(session_id=session["session_id"])["session"]

    result = conversation.submit_turn(
        turn_id="mt3.turn.demonstrate",
        user_text="我先给你演示一遍，你看着",
        session_id=session["session_id"],
    )

    assert result["admitted"] is True
    assert result["admitted_operation"] == OP_DEMONSTRATION_BEGIN
    assert result["proposal_source"] == "model_assisted_exact_gtp1_option"
    assert result["operation_payload_ready"] is True
    assert result["conversation_direct_dispatch"] is True
    assert result["actuation_context_required"] is False
    after = teaching.snapshot(session_id=session["session_id"])["session"]
    assert after["session_revision"] == before["session_revision"]
    assert after["attempts"] == before["attempts"]


def test_mt3_observation_bridge_reuses_exact_windowtarget_ls1_ls2_and_never_dispatches_input() -> None:
    teaching, _projection, _turns, _conversation, session = _teaching_stack()
    lease = _lease()
    foreground = _Foreground(
        {
            "hwnd": 7777,
            "process_id": 999,
            "process_executable": "conversation.exe",
        }
    )
    learning = LearningSessionService(
        foreground_provider=foreground.snapshot,
        now_ms=lambda: 2000,
    )
    orchestration = _Orchestration(learning)
    validated: list[str] = []

    bridge = GuidedTeachingDemonstrationObservationService(
        teaching_session_service=teaching,
        learning_session_service=learning,
        learning_orchestration_provider=lambda: orchestration,
        window_target_snapshot_provider=lambda: _window_snapshot(lease),
        window_target_lease_validator=lambda current: validated.append(current.lease_id),
    )

    result = bridge.begin(
        session_id=session["session_id"],
        expected_session_revision=session["session_revision"],
    )

    assert validated == [lease.lease_id]
    assert orchestration.reconcile_calls == 1
    assert result["ok"] is True
    assert result["learning_state"] == "ARMED_PAUSED"
    assert result["evidence_acceptance_allowed"] is False
    assert result["waiting_for_exact_target_foreground"] is True
    assert result["human_demonstration_recording_active"] is False
    assert result["window_target_lease_id"] == lease.lease_id
    assert result["input_dispatched"] is False
    assert result["runtime_plan_created"] is False
    assert result["runner_invoked"] is False
    learning_status = learning.status(refresh=False)
    assert learning_status["armed"] is True
    assert learning_status["provenance"]["demonstration_intent"] == "打开目标菜单"


def test_mt3_bridge_fails_closed_without_one_exact_resolved_product_windowtarget() -> None:
    teaching, _projection, _turns, _conversation, session = _teaching_stack()
    learning = LearningSessionService(
        foreground_provider=lambda: {},
        now_ms=lambda: 2000,
    )
    orchestration = _Orchestration(learning)
    bridge = GuidedTeachingDemonstrationObservationService(
        teaching_session_service=teaching,
        learning_session_service=learning,
        learning_orchestration_provider=lambda: orchestration,
        window_target_snapshot_provider=lambda: {
            "strict_binding": False,
            "matched_window_count": 0,
            "active_profile_id": "",
            "runtime_lease": {},
        },
        window_target_lease_validator=lambda _lease: None,
    )

    with pytest.raises(GuidedTeachingDemonstrationObservationError, match=MT3_WINDOW_TARGET_REQUIRED):
        bridge.begin(
            session_id=session["session_id"],
            expected_session_revision=session["session_revision"],
        )

    assert learning.status(refresh=False)["armed"] is False
    assert orchestration.reconcile_calls == 0


def test_mt3_gtp5_dispatch_arms_only_existing_learning_observation_path_once() -> None:
    teaching, projection, turns, conversation, session = _teaching_stack()
    turn = conversation.submit_turn(
        turn_id="mt3.turn.full",
        user_text="你先看我操作一遍",
        session_id=session["session_id"],
    )
    assert turn["admitted_operation"] == OP_DEMONSTRATION_BEGIN

    lease = _lease()
    foreground = _Foreground(
        {
            "hwnd": lease.resolved_hwnd,
            "process_id": lease.process_id,
            "process_executable": lease.process_executable,
        }
    )
    learning = LearningSessionService(
        foreground_provider=foreground.snapshot,
        now_ms=lambda: 3000,
    )
    orchestration = _Orchestration(learning)
    demo = GuidedTeachingDemonstrationObservationService(
        teaching_session_service=teaching,
        learning_session_service=learning,
        learning_orchestration_provider=lambda: orchestration,
        window_target_snapshot_provider=lambda: _window_snapshot(lease),
        window_target_lease_validator=lambda _lease: None,
    )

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
        demonstration_observation_service=demo,
    )

    receipt = dispatch.dispatch(
        turn_id=turn["turn_id"],
        expected_admission_id=turn["admission_id"],
        expected_admission_content_hash=turn["admission"]["admission_content_hash"],
    )

    assert receipt["dispatch_ok"] is True
    assert receipt["admitted_operation"] == OP_DEMONSTRATION_BEGIN
    assert receipt["operation_invocation_count"] == 1
    assert receipt["automatic_followup"] is False
    assert receipt["operation_result"]["human_demonstration_recording_active"] is True
    assert receipt["operation_result"]["input_dispatched"] is False
    assert orchestration.reconcile_calls == 1

    replay = dispatch.dispatch(
        turn_id=turn["turn_id"],
        expected_admission_id=turn["admission_id"],
        expected_admission_content_hash=turn["admission"]["admission_content_hash"],
    )
    assert replay["dispatch_receipt_hash"] == receipt["dispatch_receipt_hash"]
    assert orchestration.reconcile_calls == 1


def test_mt3_product_wiring_uses_existing_windowtarget_learning_and_hd2_paths_only() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    process_source = (root / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    assert "GuidedTeachingDemonstrationObservationService(" in process_source
    assert "learning_orchestration_provider=lambda: self._learning_orchestration_service" in process_source
    assert "window_target_lease_validator=self._host.validate_window_target_lease" in process_source
    assert "demonstration_observation_service=self._teaching_demonstration_observation_service" in process_source

    bridge_source = (root / "automation_studio" / "guided_teaching_demonstration_observation.py").read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "semantic_action_executor",
        "canonical_application_run_service",
        "InputService",
        "subprocess",
        "threading.Thread",
    )
    for token in forbidden:
        assert token not in bridge_source
