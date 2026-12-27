from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from automation_studio.guided_teaching_conversation_mode import GuidedTeachingConversationModeService
from automation_studio.guided_teaching_demonstration_observation import GuidedTeachingDemonstrationObservationService
from automation_studio.guided_teaching_learning_progress import (
    STAGE_GROUNDING_REVIEW_REQUIRED,
    STAGE_RECURRENCE_COLLECTING,
    STAGE_WORKFLOW_SUBJECT_AMBIGUOUS,
    STAGE_WORKFLOW_SUBJECT_READY,
    GuidedTeachingLearningProgressService,
)
from automation_studio.guided_teaching_operation_contract import OP_LEARNING_PROGRESS
from automation_studio.guided_teaching_product_projection import GuidedTeachingProductProjectionService
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.guided_teaching_turn_dispatch import GuidedTeachingTurnDispatchBridgeService
from automation_studio.learning_session_provenance import LearningSessionService
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.teaching_session import TeachingSessionService


class _Foreground:
    def __init__(self, *, hwnd: int = 4242, pid: int = 77, exe: str = "target.exe") -> None:
        self.current = {"hwnd": hwnd, "process_id": pid, "process_executable": exe}

    def snapshot(self) -> dict[str, Any]:
        return {"current": dict(self.current)}


class _Orchestration:
    def __init__(self, learning: LearningSessionService) -> None:
        self.learning = learning
        self.calls = 0

    def reconcile_once(self) -> dict[str, Any]:
        self.calls += 1
        return self.status(refresh_learning=False)

    def status(self, *, refresh_learning: bool = False) -> dict[str, Any]:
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

    def prepare_learning_stop(self, *, reason: str) -> dict[str, Any]:
        return {"reason": reason, "manual_recording_terminal_action": "none"}


class _DemoStatus:
    def __init__(self, *, session_id: str = "teaching.mt5", learning_session_id: str = "learning.mt5") -> None:
        self.session_id = session_id
        self.learning_session_id = learning_session_id
        self.armed = False

    def status(self) -> dict[str, Any]:
        return {
            "latest_teaching_session_id": self.session_id,
            "latest_learning_session_id": self.learning_session_id,
            "guided_teaching_demonstration_armed": self.armed,
            "foreground_safe_completion_hotkey": "Ctrl+Alt+Shift+F10",
        }


class _Evidence:
    def __init__(self, *, ready_count: int = 1, latest_batch: dict[str, Any] | None = None) -> None:
        self.ready_count = ready_count
        self.latest_batch = dict(latest_batch or {})

    def source_for_learning_session(self, *, learning_session_id: str) -> dict[str, Any]:
        return {
            "found": True,
            "source": {
                "episode_id": f"episode.{learning_session_id}",
                "learning_session_id": learning_session_id,
                "cohort_key": "cohort.mt5",
                "state": "HD7_READY",
            },
        }

    def cohort_progress(self, *, cohort_key: str) -> dict[str, Any]:
        assert cohort_key == "cohort.mt5"
        return {
            "cohort_key": cohort_key,
            "ready_unconsumed_source_count": self.ready_count,
            "automatic_batch_size": 3,
            "batch_count": 1 if self.latest_batch else 0,
            "latest_batch": dict(self.latest_batch),
        }

    def status(self) -> dict[str, Any]:
        return {
            "source_count": self.ready_count,
            "largest_ready_cohort_size": self.ready_count,
            "automatic_batch_size": 3,
        }


class _Grounding:
    def __init__(self, state: str = "PENDING") -> None:
        self.state = state
        self.submits = 0

    def request_snapshot(self, request_id: str) -> dict[str, Any]:
        return {
            "request_id": request_id,
            "state": self.state,
            "review_item_count": 1,
        }

    def pending(self, *, limit: int = 100) -> dict[str, Any]:
        pending = []
        if self.state != "COMPLETED":
            pending = [{
                "request_id": "gr1.request.mt5",
                "created_at_ms": 10,
                "review_items": [{
                    "stable_recurrence_core_candidate_id": "core.mt5",
                    "review_disposition": "pending",
                }],
            }]
        return {
            "pending_request_count": len(pending),
            "pending_requests": pending[:limit],
        }


class _Lifecycle:
    def __init__(self, *, ready: bool = True) -> None:
        self.ready = ready

    def latest_snapshot_for_grounding_request(self, request_id: str) -> dict[str, Any]:
        return {
            "request_id": request_id,
            "found": self.ready,
            "matching_snapshot_count": 1 if self.ready else 0,
            "latest_snapshot": (
                {"source_set_hash": "sha256:mt5-source-set", "state": "READY"}
                if self.ready else {}
            ),
        }


class _Candidate:
    def __init__(self, *, count: int = 1) -> None:
        self.count = count

    def status(self) -> dict[str, Any]:
        return {"verification_arms": [], "armed_verifications": []}

    def pending_grounding(self, *, source_set_hash: str | None = None) -> dict[str, Any]:
        assert source_set_hash == "sha256:mt5-source-set"
        candidates = []
        for index in range(self.count):
            candidates.append({
                "source_capability_candidate_admission_assessment_id": f"assessment.{index}",
                "source_capability_candidate_proposal_id": f"proposal.{index}",
                "candidate_precondition_normalized_human_literal": "closed",
                "candidate_post_effect_normalized_human_literal": "open",
                "human_semantic_labels": [f"open_panel_{index}"],
                "supporting_grounded_source_kinds": ["manual_hd9b_supervised_semantic_grounding"],
                "hd10c_grounded": True,
                "hd10c_resolution_id": f"resolution.{index}",
                "hd10c_blocking_requirement_ids": [],
            })
        return {
            "source_set_hash": source_set_hash,
            "candidate_count": len(candidates),
            "candidates": candidates,
        }


class _RealizationReview:
    def status(self) -> dict[str, Any]:
        return {"records": []}


class _Admission:
    def status(self) -> dict[str, Any]:
        return {"library_membership_install_count": 0}

    def pending_admission(self, *, source_set_hash: str | None = None) -> dict[str, Any]:
        return {"source_set_hash": source_set_hash or "", "candidates": []}


def _progress(
    *,
    evidence: _Evidence,
    grounding: _Grounding,
    lifecycle: _Lifecycle | None = None,
    candidate: _Candidate | None = None,
) -> GuidedTeachingLearningProgressService:
    return GuidedTeachingLearningProgressService(
        demonstration_observation_service=_DemoStatus(),
        learning_evidence_projection_provider=lambda: evidence,
        grounding_review_provider=lambda: grounding,
        learned_capability_lifecycle_provider=lambda: lifecycle or _Lifecycle(),
        candidate_verification_provider=lambda: candidate or _Candidate(),
        realization_review_provider=lambda: _RealizationReview(),
        admission_provider=lambda: _Admission(),
    )


def _lease() -> ResolvedRuntimeWindowLease:
    return ResolvedRuntimeWindowLease(
        lease_id="window.lease:mt5",
        profile_id="window.profile.mt5",
        profile_content_hash="sha256:profile-mt5",
        binding_generation=1,
        window_generation=1,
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


def test_mt5_repeated_guided_demonstrations_use_independent_ls1_session_identity() -> None:
    teaching = TeachingSessionService(now_ms=lambda: 1000)
    session = teaching.start(
        session_id="teaching.mt5.repeat",
        goal_ref="resident.teaching.goal.mt5.repeat",
        teaching_subject="打开目标菜单",
    )
    foreground = _Foreground()
    learning = LearningSessionService(foreground_provider=foreground.snapshot, now_ms=lambda: 2000)
    orchestration = _Orchestration(learning)
    lease = _lease()
    demo = GuidedTeachingDemonstrationObservationService(
        teaching_session_service=teaching,
        learning_session_service=learning,
        learning_orchestration_provider=lambda: orchestration,
        window_target_snapshot_provider=lambda: {
            "strict_binding": True,
            "runtime_resolution_blocked": False,
            "matched_window_count": 1,
            "active_profile_id": lease.profile_id,
            "runtime_lease": lease.to_dict(),
        },
        window_target_lease_validator=lambda _lease: None,
    )

    first = demo.begin(
        session_id=session["session_id"],
        expected_session_revision=session["session_revision"],
        source_turn_id="mt5.turn.demo.1",
    )
    learning.stop(reason="fixture_complete")
    second = demo.begin(
        session_id=session["session_id"],
        expected_session_revision=session["session_revision"],
        source_turn_id="mt5.turn.demo.2",
    )

    assert first["learning_session_id"] != second["learning_session_id"]
    assert first["source_turn_id"] == "mt5.turn.demo.1"
    assert second["source_turn_id"] == "mt5.turn.demo.2"


def test_mt5_progress_reports_exact_recurrence_count_without_faking_learning() -> None:
    service = _progress(evidence=_Evidence(ready_count=1), grounding=_Grounding())

    result = service.snapshot(teaching_session_id="teaching.mt5")

    assert result["stage"] == STAGE_RECURRENCE_COLLECTING
    assert result["ready_recurrence_source_count"] == 1
    assert result["automatic_batch_size"] == 3
    assert result["remaining_demonstrations_for_next_batch"] == 2
    assert "1/3" in result["assistant_message"]
    assert result["capability_promoted"] is False
    assert result["blueprint_materialized"] is False


def test_mt5_progress_surfaces_existing_grounding_review_as_explicit_human_authority() -> None:
    evidence = _Evidence(
        ready_count=0,
        latest_batch={
            "batch_id": "ls3.batch.mt5",
            "grounding_review_request_id": "gr1.request.mt5",
            "stable_core_count": 1,
        },
    )
    grounding = _Grounding("PENDING")
    service = _progress(evidence=evidence, grounding=grounding)

    result = service.snapshot(teaching_session_id="teaching.mt5")

    assert result["stage"] == STAGE_GROUNDING_REVIEW_REQUIRED
    assert result["grounding_review_request_id"] == "gr1.request.mt5"
    assert result["explicit_human_review_required"] is True
    assert grounding.submits == 0
    assert result["review_submitted"] is False


def test_mt5_completed_review_reuses_existing_lwx1_and_exposes_dr_authoring_prerequisite_only() -> None:
    evidence = _Evidence(
        ready_count=0,
        latest_batch={
            "batch_id": "ls3.batch.mt5",
            "grounding_review_request_id": "gr1.request.mt5",
            "stable_core_count": 1,
        },
    )
    service = _progress(
        evidence=evidence,
        grounding=_Grounding("COMPLETED"),
        lifecycle=_Lifecycle(ready=True),
        candidate=_Candidate(count=1),
    )

    result = service.snapshot(teaching_session_id="teaching.mt5")

    assert result["stage"] == STAGE_WORKFLOW_SUBJECT_READY
    assert result["source_set_hash"] == "sha256:mt5-source-set"
    assert result["workflow_current_stage"] == "realization"
    assert result["next_human_action"]["action_id"] == "review_blueprint_draft"
    assert result["mechanical_steps_before_human_action"] == ["materialize_normal_blueprint_draft"]
    assert result["existing_lwx1_projection_reused"] is True
    assert result["existing_dr_authoring_prerequisites_visible"] is True
    assert result["blueprint_materialized"] is False
    assert result["verification_armed"] is False
    assert result["canonical_run_submitted"] is False


def test_mt5_multiple_lwx1_subjects_fail_closed_instead_of_guessing_this_teaching_capability() -> None:
    evidence = _Evidence(
        ready_count=0,
        latest_batch={
            "batch_id": "ls3.batch.mt5",
            "grounding_review_request_id": "gr1.request.mt5",
            "stable_core_count": 2,
        },
    )
    service = _progress(
        evidence=evidence,
        grounding=_Grounding("COMPLETED"),
        lifecycle=_Lifecycle(ready=True),
        candidate=_Candidate(count=2),
    )

    result = service.snapshot(teaching_session_id="teaching.mt5")

    assert result["stage"] == STAGE_WORKFLOW_SUBJECT_AMBIGUOUS
    assert result["matching_workflow_subject_count"] == 2
    assert result["workflow_subject_selection_required"] is True
    assert result["blueprint_materialized"] is False
    assert result["capability_promoted"] is False


def test_mt5_conversation_progress_query_uses_gtp2_and_gtp5_readonly_dispatch() -> None:
    teaching = TeachingSessionService(now_ms=lambda: 1000)
    session = teaching.start(
        session_id="teaching.mt5.conversation",
        goal_ref="resident.teaching.goal.mt5",
        teaching_subject="打开目标菜单",
    )
    projection = GuidedTeachingProductProjectionService(
        teaching_session_service=teaching,
        demonstration_observation_status=lambda: {},
    )
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)

    class _ProgressIntentProposal:
        def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict[str, Any]:
            option = next(
                item
                for item in projection["next_step_options"]
                if item["operation"] == OP_LEARNING_PROGRESS
            )
            return {
                "resolved": True,
                "reason": "MT5_FIXTURE_MODEL_PROGRESS_QUERY",
                "proposed_operation": OP_LEARNING_PROGRESS,
                "proposal_source": "model_assisted_exact_gtp1_option",
                "source_projection_hash": projection["projection_hash"],
                "source_session_revision": projection["session_revision"],
                "source_stage": projection["stage"],
                "source_classroom_state": projection["classroom_state"],
                "option_reason_code": option["reason_code"],
                "human_input_required": option["human_input_required"],
                "model_result_ref": "reasoning:mt5.progress.fixture",
                "user_facing_acknowledgement": "明白，你想看看现在学到哪了。",
                "admission_performed": False,
                "operation_dispatch_performed": False,
            }

    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,
        turn_admission_service=turns,
        model_intent_proposal_service=_ProgressIntentProposal(),
    )
    turn = conversation.submit_turn(
        turn_id="mt5.turn.progress",
        user_text="你现在学会了吗",
        session_id=session["session_id"],
    )

    assert turn["admitted"] is True
    assert turn["admitted_operation"] == OP_LEARNING_PROGRESS
    assert turn["proposal_source"] == "model_assisted_exact_gtp1_option"
    assert turn["conversation_direct_dispatch"] is True

    class _Progress:
        def __init__(self) -> None:
            self.calls = 0

        def snapshot(self, *, teaching_session_id: str) -> dict[str, Any]:
            self.calls += 1
            assert teaching_session_id == session["session_id"]
            return {
                "ok": True,
                "reason": "MT5_LEARNING_PROGRESS_PROJECTED",
                "assistant_message": "还需要两遍演示。",
                "input_dispatched": False,
                "runner_invoked": False,
            }

    progress = _Progress()
    unused = SimpleNamespace()
    dispatcher = GuidedTeachingTurnDispatchBridgeService(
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
    receipt = dispatcher.dispatch(
        turn_id=turn["turn_id"],
        expected_admission_id=turn["admission_id"],
        expected_admission_content_hash=turn["admission"]["admission_content_hash"],
    )

    assert receipt["dispatch_ok"] is True
    assert receipt["admitted_operation"] == OP_LEARNING_PROGRESS
    assert receipt["operation_result"]["assistant_message"] == "还需要两遍演示。"
    assert progress.calls == 1


def test_mt5_conversation_surface_consumes_generic_operation_assistant_message_without_progress_literal_branch() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "resident_conversation_window.py").read_text(encoding="utf-8")

    assert 'operation_result.get("assistant_message", "")' in source
    assert '"teaching_learning_progress"' not in source
    assert "CONTROL_LEARNING_STOP" not in source
    assert "runtime_plan.runner" not in source
