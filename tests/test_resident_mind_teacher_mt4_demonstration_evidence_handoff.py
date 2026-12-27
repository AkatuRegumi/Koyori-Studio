from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from automation_studio.guided_teaching_conversation_mode import (
    GTP3_INTENT_NOT_CURRENTLY_ADMISSIBLE,
    GuidedTeachingConversationModeService,
)
from automation_studio.guided_teaching_demonstration_observation import (
    MT4_FOREGROUND_SAFE_COMPLETION_REQUIRED,
    GuidedTeachingDemonstrationObservationError,
    GuidedTeachingDemonstrationObservationService,
)
from automation_studio.guided_teaching_operation_contract import (
    OP_DEMONSTRATION_HANDOFF,
    OP_LEARNING_PROGRESS,
)
from automation_studio.guided_teaching_product_projection import (
    STAGE_DEMONSTRATION_EVIDENCE_READY,
    STAGE_OBSERVING_DEMONSTRATION,
    GuidedTeachingProductProjectionService,
)
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.guided_teaching_turn_dispatch import (
    GuidedTeachingTurnDispatchBridgeService,
    GuidedTeachingTurnDispatchError,
)
from automation_studio.learning_session_provenance import LearningSessionService
from automation_studio.manual_learning_control_input import MANUAL_LEARNING_COMPLETE_HOTKEY
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.teaching_session import TeachingSessionService


class _MT4ModelProposal:
    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        options = [str(item.get("operation", "") or "") for item in projection.get("next_step_options", [])]
        operation = (
            OP_DEMONSTRATION_HANDOFF
            if OP_DEMONSTRATION_HANDOFF in options
            else "teaching_learning_progress"
        )
        return {
            "resolved": True,
            "reason": "MT2_MODEL_OPTION_PROPOSED",
            "proposed_operation": operation,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "user_facing_acknowledgement": "明白，我按当前教学阶段继续。",
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_provider_id": "provider.mt4.fixture",
            "model_id": "model.mt4.fixture",
            "model_request_id": "request:mt4",
            "model_result_ref": "reasoning:mt4",
            "model_terminal_status": "ADVICE_AVAILABLE",
            "model_error_code": "",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


class _Foreground:
    def __init__(self, *, hwnd: int, pid: int, exe: str) -> None:
        self.current = {
            "hwnd": int(hwnd),
            "process_id": int(pid),
            "process_executable": str(exe),
        }

    def snapshot(self) -> dict:
        return {"current": dict(self.current)}


class _Orchestration:
    def __init__(self, learning: LearningSessionService) -> None:
        self.learning = learning
        self.reconcile_calls = 0

    def reconcile_once(self) -> dict:
        self.reconcile_calls += 1
        return self.status(refresh_learning=False)

    def status(self, *, refresh_learning: bool = False) -> dict:
        learning = self.learning.status(refresh=refresh_learning)
        active = bool(learning.get("armed", False)) and learning.get("state") == "ACTIVE"
        return {
            "learning_session": learning,
            "human_demonstration_recording": {"active": active},
            "manual_recording_owned": active,
            "second_capture_producer": False,
            "second_input_observer": False,
            "input_dispatch_authority": False,
        }


class _EvidenceProjection:
    def __init__(self) -> None:
        self.process_calls = 0
        self.source: dict = {}
        self.batch: dict = {}

    def commit_source(self, *, learning_session_id: str) -> None:
        self.source = {
            "episode_id": "hd1.episode.mt4",
            "episode_content_hash": "sha256:episode-mt4",
            "learning_session_id": learning_session_id,
            "learning_origin": "manual_supervised",
            "purpose": "product",
            "demonstration_intent": "打开目标菜单",
            "cohort_key": "sha256:cohort-mt4",
            "state": "PENDING",
            "projected_at_ms": 0,
            "hd7_projection_hash": "",
            "consumed_batch_id": "",
        }

    def source_for_learning_session(self, *, learning_session_id: str) -> dict:
        found = bool(self.source) and self.source.get("learning_session_id") == learning_session_id
        return {
            "found": found,
            "learning_session_id": learning_session_id,
            "source": deepcopy(self.source) if found else {},
            "read_only": True,
            "projection_performed": False,
        }

    def process_pending_once(self) -> dict:
        self.process_calls += 1
        if self.source and self.source.get("state") == "PENDING":
            self.source["state"] = "HD7_READY"
            self.source["projected_at_ms"] = 4000
            self.source["hd7_projection_hash"] = "sha256:hd7-mt4"
        return {
            "projected_episode_count": 1,
            "failed_episode_count": 0,
            "materialized_batch_count": 0,
            "status": self.status(),
        }

    def status(self) -> dict:
        return {
            "running": True,
            "source_count": 1 if self.source else 0,
            "automatic_batch_size": 3,
            "semantic_truth_authority": False,
            "capability_promotion_authority": False,
        }

    def recent_batches(self, *, limit: int = 20) -> dict:
        items = [deepcopy(self.batch)] if self.batch else []
        return {"batch_count": len(items), "batches": items[-limit:]}


def _lease() -> ResolvedRuntimeWindowLease:
    return ResolvedRuntimeWindowLease(
        lease_id="window.lease:mt4",
        profile_id="window.profile.mt4",
        profile_content_hash="sha256:profile-mt4",
        binding_generation=2,
        window_generation=5,
        resolved_at_ms=1000,
        resolved_hwnd=4242,
        process_id=77,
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
    }


def _stack():
    teaching = TeachingSessionService(now_ms=lambda: 1000)
    session = teaching.start(
        session_id="teaching.mt4",
        goal_ref="resident.teaching.goal.mt4",
        teaching_subject="打开目标菜单",
    )
    lease = _lease()
    foreground = _Foreground(hwnd=lease.resolved_hwnd, pid=lease.process_id, exe=lease.process_executable)
    learning = LearningSessionService(foreground_provider=foreground.snapshot, now_ms=lambda: 2000)
    orchestration = _Orchestration(learning)
    evidence = _EvidenceProjection()
    demo = GuidedTeachingDemonstrationObservationService(
        teaching_session_service=teaching,
        learning_session_service=learning,
        learning_orchestration_provider=lambda: orchestration,
        window_target_snapshot_provider=lambda: _window_snapshot(lease),
        window_target_lease_validator=lambda _lease: None,
        learning_evidence_projection_provider=lambda: evidence,
    )
    projection = GuidedTeachingProductProjectionService(
        teaching_session_service=teaching,
        demonstration_observation_status=demo.status,
    )
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,
        turn_admission_service=turns,
        model_intent_proposal_service=_MT4ModelProposal(),
    )
    return teaching, session, learning, orchestration, evidence, demo, projection, turns, conversation


def _begin_demo(session: dict, demo: GuidedTeachingDemonstrationObservationService) -> dict:
    return demo.begin(
        session_id=session["session_id"],
        expected_session_revision=session["session_revision"],
    )


def test_mt4_active_demonstration_projects_foreground_safe_hotkey_requirement_not_conversation_stop() -> None:
    _teaching, session, _learning, _orchestration, _evidence, demo, projection, _turns, conversation = _stack()
    _begin_demo(session, demo)

    classroom = projection.snapshot(session_id=session["session_id"])

    assert classroom["stage"] == STAGE_OBSERVING_DEMONSTRATION
    assert [item["operation"] for item in classroom["next_step_options"]] == ["teaching_learning_progress"]
    assert classroom["required_human_input"]["kind"] == "foreground_safe_completion_hotkey"
    assert classroom["demonstration_observation"]["foreground_safe_completion_hotkey"] == MANUAL_LEARNING_COMPLETE_HOTKEY
    assert classroom["demonstration_observation"]["conversation_may_stop_recording"] is False

    preview = conversation.preview(
        user_text="我演示完了",
        session_id=session["session_id"],
    )
    assert preview["ok"] is True
    assert preview["proposed_operation"] == "teaching_learning_progress"
    assert preview["proposal_source"] == "model_assisted_exact_gtp1_option"


def test_mt4_handoff_service_refuses_to_finish_recording_from_conversation_while_ls1_is_armed() -> None:
    _teaching, session, _learning, _orchestration, _evidence, demo, _projection, _turns, _conversation = _stack()
    _begin_demo(session, demo)

    with pytest.raises(GuidedTeachingDemonstrationObservationError, match=MT4_FOREGROUND_SAFE_COMPLETION_REQUIRED):
        demo.handoff_committed_evidence(
            session_id=session["session_id"],
            expected_session_revision=session["session_revision"],
        )


def test_mt4_after_existing_foreground_safe_completion_exposes_exact_evidence_handoff_option() -> None:
    _teaching, session, learning, _orchestration, evidence, demo, projection, _turns, conversation = _stack()
    started = _begin_demo(session, demo)

    # Production completion is the already-existing global foreground-safe hotkey.
    # The unit test models its terminal result by stopping LS1 and committing the
    # exact learning-session source into the existing LS3 owner.
    learning.stop(reason="desktop_shell_foreground_hotkey_complete")
    evidence.commit_source(learning_session_id=started["learning_session_id"])

    classroom = projection.snapshot(session_id=session["session_id"])
    assert classroom["stage"] == STAGE_DEMONSTRATION_EVIDENCE_READY
    assert [item["operation"] for item in classroom["next_step_options"]] == [
        OP_DEMONSTRATION_HANDOFF,
        OP_LEARNING_PROGRESS,
    ]
    assert classroom["demonstration_observation"]["committed_evidence_found"] is True

    turn = conversation.submit_turn(
        turn_id="mt4.turn.handoff",
        user_text="我演示完了",
        session_id=session["session_id"],
    )
    assert turn["admitted"] is True
    assert turn["admitted_operation"] == OP_DEMONSTRATION_HANDOFF
    assert turn["conversation_direct_dispatch"] is True
    assert turn["operation_payload_ready"] is True


def test_mt4_gtp5_handoff_uses_existing_ls3_once_and_does_not_author_run_or_promote() -> None:
    teaching, session, learning, _orchestration, evidence, demo, projection, turns, conversation = _stack()
    started = _begin_demo(session, demo)
    learning.stop(reason="desktop_shell_foreground_hotkey_complete")
    evidence.commit_source(learning_session_id=started["learning_session_id"])

    turn = conversation.submit_turn(
        turn_id="mt4.turn.dispatch",
        user_text="演示已经完成了",
        session_id=session["session_id"],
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
    assert receipt["admitted_operation"] == OP_DEMONSTRATION_HANDOFF
    assert evidence.process_calls == 1
    result = receipt["operation_result"]
    assert result["episode_id"] == "hd1.episode.mt4"
    assert result["source_state"] == "HD7_READY"
    assert result["hd7_projection_hash"] == "sha256:hd7-mt4"
    assert result["automatic_recurrence_batch_size"] == 3
    assert result["next_product_stage"] == "MORE_SAME_INTENT_DEMONSTRATIONS_REQUIRED_FOR_RECURRENCE_BATCH"
    assert result["recording_stop_performed_by_conversation"] is False
    assert result["semantic_truth_promoted"] is False
    assert result["grounding_review_auto_approved"] is False
    assert result["blueprint_materialized"] is False
    assert result["canonical_run_submitted"] is False
    assert result["capability_promoted"] is False
    assert result["runner_invoked"] is False
    assert result["input_dispatched"] is False

    # The successful handoff intentionally changes the classroom projection:
    # evidence_handoff_completed becomes true.  GTP5's existing freshness contract
    # therefore rejects a second dispatch of the now-stale admission instead of
    # bypassing projection revalidation just because a receipt exists.
    with pytest.raises(GuidedTeachingTurnDispatchError, match="GTP5_ADMISSION_PROJECTION_STALE"):
        dispatch.dispatch(
            turn_id=turn["turn_id"],
            expected_admission_id=turn["admission_id"],
            expected_admission_content_hash=turn["admission"]["admission_content_hash"],
        )
    assert evidence.process_calls == 1
    stored = dispatch.snapshot(turn_id=turn["turn_id"])
    assert stored["found"] is True
    assert stored["dispatch_receipt_hash"] == receipt["dispatch_receipt_hash"]

    after = projection.snapshot(session_id=session["session_id"])
    assert after["stage"] != STAGE_DEMONSTRATION_EVIDENCE_READY


def test_mt4_source_guard_preserves_existing_completion_and_authoring_boundaries() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    demo_source = (root / "automation_studio" / "guided_teaching_demonstration_observation.py").read_text(encoding="utf-8")
    projection_source = (root / "automation_studio" / "resident_learning_evidence_projection.py").read_text(encoding="utf-8")
    process_source = (root / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")

    assert "MANUAL_LEARNING_COMPLETE_HOTKEY" in demo_source
    handoff_start = demo_source.index("    def handoff_committed_evidence(")
    handoff_end = demo_source.index("\n\n__all__ =", handoff_start)
    handoff_source = demo_source[handoff_start:handoff_end]
    # MT3 begin-failure rollback is allowed to clean up an arm it just created.
    # MT4's post-commit handoff itself must never stop/abort the active recording.
    assert "prepare_learning_stop(" not in handoff_source
    assert "self._learning.stop(" not in handoff_source
    assert ".abort(" not in handoff_source
    assert "source_for_learning_session" in projection_source
    assert "learning_evidence_projection_provider=lambda: self._learning_evidence_projection_service" in process_source

    forbidden = (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "semantic_action_executor",
        "InputService",
        "ResidentDemonstrationRealizationAuthoringService(",
        "submit_review(",
    )
    for token in forbidden:
        assert token not in demo_source
