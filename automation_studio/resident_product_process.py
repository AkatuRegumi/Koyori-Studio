from __future__ import annotations

from dataclasses import dataclass
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time
import uuid
from typing import Any, Callable, Mapping, TextIO

from automation_studio.resident_application_host import (
    HOST_SHUTDOWN_COMPLETE,
    ResidentApplicationHost,
)
from automation_studio.activity_ledger import ActivityLedgerService
from automation_studio.practice_permission import (
    PracticePermissionRepository,
    PracticePermissionService,
)
from automation_studio.supervised_autonomous_practice import (
    SupervisedAutonomousPracticeSessionService,
)
from automation_studio.autonomous_practice_episode import AutonomousPracticeEpisodeProjectionService
from automation_studio.practice_learning_feedback import PracticeLearningFeedbackService
from automation_studio.resident_context_ring import ResidentContextService
from automation_studio.resident_visual_context import ResidentVisualContextService
from automation_studio.device_health_body import (
    DeviceHealthBodyService,
    create_default_device_health_body_service,
)
from automation_studio.background_work_diagnostics import background_work, observe_background_work
from automation_studio.resident_brain_lifecycle import ResidentBrainLifecycleService
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.resident_player2_safe_handoff import ResidentSafePlayer2ActionHandoffService
from automation_studio.resident_player2_live_execution import (
    ResidentPlayer2LiveExecutionMaterializer,
    ResidentTrustedLivePlayer2ActionHandoffService,
)
from automation_studio.resident_player2_single_capture_handoff import (
    ResidentSingleCapturePlayer2ActionHandoffService,
)
from automation_studio.resident_temporal_wake import ResidentTemporalWakeService
from automation_studio.resident_temporal_wake_reentry import ResidentTemporalWakeReentryService
from automation_studio.resident_system_continuity import ResidentSystemContinuityProbe
from automation_studio.resident_consultation import ResidentConsultationProviderHost, ResidentConsultationService
from automation_studio.resident_conversational_activation import KoyoriConversationActivationService
from automation_studio.cognition_activation_ingress import CognitionActivationIngress
from automation_studio.cognition_candidate_final_admission import CognitionCandidateFinalAdmissionBridge
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import CognitionSemanticCompositionFinalAdmissionBridge
from automation_studio.resident_cognition_observation_activation import (
    ResidentRA2BoundedObservationActivation,
)
from automation_studio.learned_capability_registry import create_default_learned_capability_registry_repository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_foreground_context import ResidentForegroundContextService
from automation_studio.human_demonstration_episode_evidence import HumanDemonstrationEpisodeEvidenceStore
from automation_studio.human_demonstration_visual_anchor_evidence import HumanDemonstrationVisualAnchorEvidenceStore
from automation_studio.human_demonstration_recording_session import HumanDemonstrationRecordingSessionService
from automation_studio.learning_session_provenance import LearningSessionService
from automation_studio.teaching_session import TeachingSessionService
from automation_studio.guided_teaching_visual_perception_probe import GuidedTeachingVisualPerceptionProbeService
from automation_studio.guided_teaching_failure_inspection import GuidedTeachingFailureInspectionBridgeService
from automation_studio.guided_teaching_correction_verification import GuidedTeachingCorrectionVerificationService
from automation_studio.guided_teaching_action_teaching import GuidedTeachingActionTeachingService
from automation_studio.guided_teaching_product_postcondition_verification import (
    GuidedTeachingProductPostconditionVerifier,
)
from automation_studio.scene_state_postcondition_verification import (
    SceneStatePostconditionVerifier,
)
from automation_studio.guided_teaching_verified_learning_feedback import GuidedTeachingVerifiedLearningFeedbackService
from automation_studio.guided_teaching_verified_feedback_consumer_projection import (
    CONSUMER_LEARNED_CAPABILITY,
    CONSUMER_STRATEGY_MEMORY,
    CONSUMER_TRAINING_WORKBENCH,
    CONSUMER_VISUAL_EXEMPLAR,
    GuidedTeachingVerifiedFeedbackConsumerProjectionService,
)
from automation_studio.guided_teaching_verified_feedback_candidate_review import (
    GuidedTeachingVerifiedFeedbackCandidateReviewService,
)
from automation_studio.guided_teaching_reviewed_consumer_dispatch import (
    GuidedTeachingReviewedConsumerDispatchService,
)
from automation_studio.guided_teaching_reviewed_visual_exemplar_dispatch import (
    GuidedTeachingReviewedVisualExemplarDispatchService,
)
from automation_studio.guided_teaching_reviewed_strategy_memory_dispatch import (
    GuidedTeachingReviewedStrategyMemoryDispatchService,
)
from automation_studio.guided_teaching_reviewed_learned_capability_dispatch import (
    GuidedTeachingReviewedLearnedCapabilityDispatchService,
)
from automation_studio.reviewed_learned_capability_admission import (
    ReviewedLearnedCapabilityAdmissionService,
)
from automation_studio.guided_teaching_reviewed_consumer_dispatch_hub import (
    GuidedTeachingReviewedConsumerDispatchHubService,
)
from automation_studio.training_verified_correction_review_ingress import (
    TrainingVerifiedCorrectionReviewIngressService,
)
from automation_studio.visual_exemplar_resource_review_ingress import (
    VisualExemplarResourceReviewIngressService,
)
from automation_studio.training_workflow_product import training_workflow_product_authority_facts
from automation_studio.guided_teaching_product_projection import GuidedTeachingProductProjectionService
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.guided_teaching_conversation_mode import GuidedTeachingConversationModeService
from automation_studio.guided_teaching_demonstration_observation import GuidedTeachingDemonstrationObservationService
from automation_studio.guided_teaching_learning_progress import GuidedTeachingLearningProgressService
from automation_studio.guided_teaching_model_intent_proposal import GuidedTeachingModelIntentProposalService
from automation_studio.guided_teaching_actuation_context import GuidedTeachingActuationContextBindingService
from automation_studio.guided_teaching_turn_dispatch import GuidedTeachingTurnDispatchBridgeService
from automation_studio.output_transport_authoring import OutputTransportAuthoringCatalog
from automation_studio.resident_learning_orchestration import (
    AmbientLearningObservationRepository,
    ResidentLearningOrchestrationService,
)
from automation_studio.resident_grounding_review_ingress import ResidentGroundingReviewIngressService
from automation_studio.resident_ambient_grounding_review_bridge import ResidentAmbientGroundingReviewBridgeService
from automation_studio.resident_learning_evidence_projection import (
    ResidentLearningEvidenceProjectionOrchestrationService,
)
from automation_studio.resident_ambient_learning_evidence_consolidation import (
    ResidentAmbientLearningEvidenceConsolidationService,
)
from automation_studio.resident_learned_capability_lifecycle import (
    ResidentLearnedCapabilityLifecycleService,
)
from automation_studio.resident_learned_capability_grounding_verification import (
    ResidentLearnedCapabilityGroundingVerificationService,
)
from automation_studio.resident_learned_capability_admission_installation import (
    ResidentLearnedCapabilityAdmissionInstallationService,
)
from automation_studio.resident_demonstration_realization_authoring import (
    ResidentDemonstrationRealizationAuthoringService,
)
from automation_studio.resident_ambient_realization_authoring import (
    ResidentAmbientRealizationAuthoringService,
)
from automation_studio.resident_demonstration_realization_review import (
    ResidentDemonstrationRealizationReviewService,
)
from automation_studio.deterministic_body_action_authoring import (
    DeterministicBodyActionAuthoringService,
)
from automation_studio.body_vocabulary import BodyVocabularyService
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.verified_gameplay_skill_binding import VerifiedGameplaySkillBindingService
from automation_studio.resident_local_control import (
    RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME,
    ResidentLocalControlServer,
)
from automation_studio.resident_request_inbox import (
    ResidentAdvisorPolicy,
    ResidentRequestInbox,
)
from automation_studio.resident_higher_model_resolution import (
    HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION,
    HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER,
    ResidentHigherModelResolutionPolicy,
)
from automation_studio.external_integration_host import create_default_bounded_external_integration_host
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_DISABLED,
    OBSERVATION_MODE_LOW_FREQUENCY,
    OBSERVATION_MODE_ON_DEMAND,
)


RESIDENT_PRODUCT_PROCESS_SCHEMA = "resident_product_process_v0_3"
RESIDENT_PRODUCT_PROCESS_CONTRACT = (
    "user_launchable_single_instance_process_owns_exactly_one_resident_application_host_with_"
    "authenticated_loopback_typed_control_bounded_recent_context_ring_optional_bounded_advisor_"
    "policy_bounded_terminal_protocol_neutral_external_or_local_higher_model_resolution_canonical_shutdown_"
    "and_product_owned_cognition_activation_plus_semantic_composition_proposal_and_final_admission_activation_plus_explicit_"
    "supervised_human_demonstration_recording_learning_session_mode_provenance_resident_learning_orchestration_durable_"
    "product_human_grounding_review_ingress_resident_owned_hd9b_to_hd10b_deterministic_learning_lifecycle_and_explicit_"
    "hd10c_grounding_hd10d_canonical_evidence_ingress_plus_pp1_durable_practice_permission_policy_surface_plus_ap1_bounded_supervised_autonomous_practice_session_plus_ap2_durable_autonomous_practice_episode_evidence_"
    "plus_lf1_source_aware_readonly_practice_learning_feedback_plus_gt1_teaching_session_gt2_bounded_reference_image_visual_probe_gt3_exact_failed_frame_training_workbench_correction_bridge_and_gt4_human_correction_fresh_reobserve_verification_reusing_gt2_plus_gt5_action_teaching_through_action_realization_intent_arbiter_normal_saved_blueprint_existing_resident_inbox_canonical_unique_runner_no_backend_autoselection_no_self_promotion_plus_gt6_durable_verified_learning_feedback_candidate_only_no_downstream_truth_mutation_plus_gtp1_readonly_guided_teaching_classroom_projection_plus_gtp2_process_local_one_turn_one_operation_exact_projection_admission_record_only_plus_gtp3_resident_conversation_explicit_teaching_mode_stage_aware_proposal_and_gtp2_admission_no_operation_dispatch_no_scheduler_no_second_runner_no_autoresume_plus_gtp4_explicit_process_local_normal_seed_outputtransport_and_current_windowtarget_actuation_context_binding_no_backend_guess_no_dispatch_plus_gtp5_exact_one_admitted_turn_one_existing_gt_operation_dispatch_bridge_no_teaching_runner_no_autofollowup_plus_gtl1_readonly_verified_feedback_consumer_projection_no_review_or_dispatch_authority_plus_gtl2_durable_exact_candidate_approve_reject_defer_review_fact_no_consumer_dispatch_or_downstream_truth_mutation_plus_gtl3_exact_approved_training_correction_candidate_to_source_neutral_training_workbench_pending_hard_sample_review_ingress_plus_gtl4_exact_approved_visual_exemplar_candidate_to_source_neutral_pending_visual_exemplar_resource_review_ingress_via_single_route_dispatch_hub_no_auto_promotion_plus_gtl5_exact_approved_verified_strategy_candidate_to_source_neutral_reviewed_strategy_episode_existing_strategy_memory_cas_no_fabricated_dispatch_provenance_plus_gtl6_exact_approved_verified_learned_capability_candidate_to_source_neutral_lc1_manifest_and_generic_learned_behavior_library_membership_exact_verified_blueprint_bytes_no_hd12c_relabel_no_auto_promotion_plus_p2s6_readonly_player1_physical_activity_and_resident_player2_handoff_plus_p2s7_explicit_process_session_live_learned_skill_authority_plus_p2s8_supervised_broad_desktop_learned_skill_live_authority_plus_p2s9_resident_observation_yield_single_capture_handoff_v0_37"
)
RESIDENT_PROCESS_STATUS_SCHEMA = "resident_product_process_status_v0_3"
RESIDENT_SINGLE_INSTANCE_SCHEMA = "resident_single_instance_lock_v0_1"

RESIDENT_STATE_DIR_ENV = "AUTOMATION_STUDIO_RESIDENT_STATE_DIR"
RESIDENT_STATE_DIR_NAME = "resident_state"
RESIDENT_LOCK_FILENAME = "koyori_resident.lock"
RESIDENT_LOCK_OWNER_FILENAME = "koyori_resident.lock.owner.json"
RESIDENT_STATUS_FILENAME = "koyori_resident_status.json"
RESIDENT_SHUTDOWN_REQUEST_FILENAME = "koyori_resident_shutdown.request"
RESIDENT_JOURNAL_FILENAME = "resident_run_journal.json"

PROCESS_RUNNING = "RUNNING"
PROCESS_STOPPING = "STOPPING"
PROCESS_STOPPED = "STOPPED"
PROCESS_ALREADY_RUNNING = "RESIDENT_PROCESS_ALREADY_RUNNING"
PROCESS_START_FAILED = "RESIDENT_PROCESS_START_FAILED"
PROCESS_SHUTDOWN_REQUESTED = "RESIDENT_PROCESS_SHUTDOWN_REQUESTED"
PROCESS_SHUTDOWN_TIMEOUT = "RESIDENT_PROCESS_SHUTDOWN_TIMEOUT"
PROCESS_STATE_DIR_INVALID = "RESIDENT_PROCESS_STATE_DIR_INVALID"

EXIT_OK = 0
EXIT_ALREADY_RUNNING = 23
EXIT_START_FAILED = 24
EXIT_SHUTDOWN_FAILED = 25
EXIT_WAIT_TIMEOUT = 26

# Resident-facing auxiliary services (local control, context sampler, visual
# artifact store) are non-execution authorities.  They must yield promptly to
# canonical host shutdown instead of adding their independent join budgets on
# top of the host shutdown budget.
RESIDENT_AUXILIARY_SHUTDOWN_TIMEOUT_S = 0.5

HostFactory = Callable[..., ResidentApplicationHost]
NowMs = Callable[[], int]


def _atomic_write_json(path: Path, payload: Mapping[str, Any], *, sort_keys: bool = True) -> None:
    """Atomically publish Resident lifecycle JSON with bounded Windows retry.

    The status file is deliberately polled by launch/stop helpers while the
    Resident process publishes terminal state.  On Windows, antivirus/indexing
    or a short-lived reader can transiently deny ``os.replace`` even though the
    payload itself is valid.  A lifecycle status publication must therefore
    tolerate a *bounded* sharing violation without converting an already clean
    canonical shutdown into ``EXIT_START_FAILED``.  Persistent I/O failures are
    still raised after the small retry budget.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=sort_keys) + "\n"
    deadline = time.monotonic() + 0.25
    last_error: OSError | None = None
    while True:
        temp = path.with_name(
            f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp"
        )
        try:
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, path)
            return
        except OSError as exc:
            last_error = exc
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise last_error
            time.sleep(0.01)




def _read_json_mapping(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return dict(payload) if isinstance(payload, Mapping) else None


# Real Resident startup may include cold imports and service materialization.
# Automated product/regression gates share this bounded envelope so Windows load
# variance cannot masquerade as a lifecycle failure.  Successful startup still
# requires exact RUNNING status + matching live lock-owner identity.
RESIDENT_COLD_START_TIMEOUT_S = 20.0
RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S = 20.0


def wait_for_resident_running(
    state_dir: str | Path | None = None,
    *,
    timeout_s: float = RESIDENT_COLD_START_TIMEOUT_S,
    poll_interval_s: float = 0.05,
) -> dict[str, Any]:
    """Wait until status and lock-owner identity agree on one live Resident.

    The background launcher uses this lifecycle-only probe before reporting
    success. Matching the status identity to the lock-owner record prevents a
    stale RUNNING status from a crashed prior process from becoming proof that
    the newly requested Resident is alive.
    """

    resolved = resolve_resident_state_dir(state_dir)
    paths = ResidentProductProcessPaths.from_state_dir(resolved)
    deadline = time.monotonic() + max(0.1, float(timeout_s))
    interval = max(0.02, float(poll_interval_s))
    last_status: dict[str, Any] | None = None
    last_owner: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        last_status = _read_json_mapping(paths.status_path)
        last_owner = _read_json_mapping(paths.lock_owner_path)
        if last_status is not None and last_owner is not None:
            if (
                str(last_status.get("process_state", "") or "") == PROCESS_RUNNING
                and int(last_status.get("process_id", 0) or 0) > 0
                and int(last_status.get("process_id", 0) or 0) == int(last_owner.get("process_id", -1) or -1)
                and int(last_status.get("started_at_ms", 0) or 0)
                == int(last_owner.get("started_at_ms", -1) or -1)
            ):
                probe = ResidentSingleInstanceLock(paths.lock_path)
                if not probe.acquire():
                    return last_status
                probe.release()
        time.sleep(interval)
    state = (last_status or {}).get("process_state")
    if state not in (PROCESS_RUNNING, PROCESS_STOPPING, PROCESS_STOPPED):
        state = "UNKNOWN"
    raise TimeoutError(
        f"RESIDENT_PROCESS_WAIT_RUNNING_TIMEOUT: process_state={state}。"
        "等待 Resident 就绪超时，请先刷新 Home 查看连接状态。"
    )


def wait_for_resident_stopped(
    state_dir: str | Path | None = None,
    *,
    timeout_s: float = 10.0,
    poll_interval_s: float = 0.02,
) -> dict[str, Any]:
    """Wait for canonical Resident shutdown and OS single-instance release."""

    resolved = resolve_resident_state_dir(state_dir)
    paths = ResidentProductProcessPaths.from_state_dir(resolved)
    deadline = time.monotonic() + max(0.1, float(timeout_s))
    interval = max(0.02, float(poll_interval_s))
    last_status: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        last_status = _read_json_mapping(paths.status_path)
        if last_status is not None and str(last_status.get("process_state", "") or "") == PROCESS_STOPPED:
            probe = ResidentSingleInstanceLock(paths.lock_path)
            if probe.acquire():
                probe.release()
                return last_status
        time.sleep(interval)
    state = (last_status or {}).get("process_state")
    if state not in (PROCESS_RUNNING, PROCESS_STOPPING, PROCESS_STOPPED):
        state = "UNKNOWN"
    raise TimeoutError(f"RESIDENT_PROCESS_WAIT_STOPPED_TIMEOUT: process_state={state}")


def default_resident_state_dir(*, cwd: str | Path | None = None) -> Path:
    configured = str(os.environ.get(RESIDENT_STATE_DIR_ENV, "") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve(strict=False)
    base = Path.cwd() if cwd is None else Path(cwd)
    return (base / RESIDENT_STATE_DIR_NAME).expanduser().resolve(strict=False)


def resolve_resident_state_dir(value: str | Path | None) -> Path:
    path = default_resident_state_dir() if value is None else Path(value).expanduser().resolve(strict=False)
    if path.exists() and not path.is_dir():
        raise ValueError(f"{PROCESS_STATE_DIR_INVALID}: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


class ResidentSingleInstanceLock:
    """Process-scoped single-instance guard backed by an OS file lock.

    The lock file is intentionally *not* treated as the authority by itself.
    The open file descriptor is held for the entire Resident process lifetime,
    and the operating system releases the lock if the process dies. This avoids
    stale-PID files becoming an execution authority after a crash.
    """

    def __init__(self, path: str | Path, *, owner_path: str | Path | None = None) -> None:
        self.path = Path(path).expanduser().resolve(strict=False)
        self.owner_path = (
            Path(owner_path).expanduser().resolve(strict=False)
            if owner_path is not None
            else self.path.with_name(RESIDENT_LOCK_OWNER_FILENAME)
        )
        self._file: Any | None = None
        self._locked = False

    @property
    def acquired(self) -> bool:
        return bool(self._locked)

    def acquire(self) -> bool:
        if self._locked:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() < 1:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    handle.close()
                    return False
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    handle.close()
                    return False
        except Exception:
            handle.close()
            raise
        self._file = handle
        self._locked = True
        return True

    def write_owner(self, payload: Mapping[str, Any]) -> None:
        if not self._locked or self._file is None:
            raise RuntimeError("single-instance lock is not acquired")
        # On Windows, msvcrt byte-range locks prevent another process from
        # reading the locked byte. Keep the OS lock file as a one-byte lock
        # primitive only, and publish human/machine-readable ownership in a
        # separate atomic sidecar. This preserves a real OS lock while making
        # lifecycle identity observable cross-process.
        _atomic_write_json(self.owner_path, payload)

    def release(self) -> None:
        handle = self._file
        if handle is None:
            self._locked = False
            return
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                handle.close()
            finally:
                self._file = None
                self._locked = False
                try:
                    self.owner_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def __enter__(self) -> "ResidentSingleInstanceLock":
        if not self.acquire():
            raise RuntimeError(PROCESS_ALREADY_RUNNING)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


@dataclass(frozen=True)
class ResidentProductProcessPaths:
    state_dir: Path
    lock_path: Path
    lock_owner_path: Path
    status_path: Path
    shutdown_request_path: Path
    journal_path: Path
    activity_ledger_root: Path
    practice_permission_path: Path
    practice_session_root: Path
    practice_episode_root: Path
    control_endpoint_path: Path

    @classmethod
    def from_state_dir(cls, state_dir: str | Path) -> "ResidentProductProcessPaths":
        root = Path(state_dir).expanduser().resolve(strict=False)
        return cls(
            state_dir=root,
            lock_path=root / RESIDENT_LOCK_FILENAME,
            lock_owner_path=root / RESIDENT_LOCK_OWNER_FILENAME,
            status_path=root / RESIDENT_STATUS_FILENAME,
            shutdown_request_path=root / RESIDENT_SHUTDOWN_REQUEST_FILENAME,
            journal_path=root / RESIDENT_JOURNAL_FILENAME,
            activity_ledger_root=root / "activity_ledger",
            practice_permission_path=root / "practice_permissions.json",
            practice_session_root=root / "practice_sessions",
            practice_episode_root=root / "practice_episodes",
            control_endpoint_path=root / RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME,
        )


def create_default_resident_application_host(
    *,
    journal_path: str | Path,
    activity_ledger_service: ActivityLedgerService | None = None,
    now_ms: NowMs | None = None,
) -> ResidentApplicationHost:
    """Build the normal Resident host with the same formal canonical dependencies.

    This is a product composition seam only.  It does not compile, execute or
    create a second Runner.  Tests that need an intentionally in-memory host may
    still inject a custom ``host_factory`` into ``ResidentProductProcess``.
    """

    from automation_studio.strategy_memory_repository import (
        create_default_durable_strategy_repository,
    )
    from automation_studio.behavior_learning_repository import (
        create_default_durable_behavior_learning_repository,
    )
    from automation_studio.goal_model_provider_host import (
        create_default_bounded_goal_model_provider_host,
    )
    from automation_studio.product_run_process_admission import ProductRunProcessAdmission

    return ResidentApplicationHost(
        journal_path=journal_path,
        strategy_memory_repository=create_default_durable_strategy_repository(),
        behavior_learning_repository=create_default_durable_behavior_learning_repository(),
        goal_model_provider_host=create_default_bounded_goal_model_provider_host(),
        process_admission=ProductRunProcessAdmission(),
        activity_ledger_service=activity_ledger_service,
        now_ms=now_ms,
    )


class ResidentProductProcess:
    """Thin process lifetime around exactly one ResidentApplicationHost.

    This layer owns process admission, signal/shutdown lifetime, filesystem
    locations, and one thin local control server around the already-existing
    Resident host/inbox APIs. It has no RuntimePlan, Runner, Executor, Input or
    arbitrary business-workflow authority. Control clients can only invoke the
    fixed typed allowlist exposed by ``ResidentLocalControlServer``.
    """

    def __init__(
        self,
        *,
        state_dir: str | Path | None = None,
        host_factory: HostFactory = ResidentApplicationHost,
        now_ms: NowMs | None = None,
        poll_interval_s: float = 0.25,
        shutdown_timeout_s: float = 5.0,
        stdout: TextIO | None = None,
        system_continuity_probe: ResidentSystemContinuityProbe | None = None,
    ) -> None:
        resolved = resolve_resident_state_dir(state_dir)
        self.paths = ResidentProductProcessPaths.from_state_dir(resolved)
        self._host_factory = host_factory
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._poll_interval_s = max(0.02, float(poll_interval_s))
        self._shutdown_timeout_s = max(0.1, float(shutdown_timeout_s))
        self._stdout = stdout if stdout is not None else sys.stdout
        self._stop_event = threading.Event()
        self._system_continuity_probe = (
            system_continuity_probe
            if system_continuity_probe is not None
            else ResidentSystemContinuityProbe(now_ms=self._now_ms)
        )
        self._last_system_continuity_invalidation: dict[str, Any] = {}
        self._lock = ResidentSingleInstanceLock(
            self.paths.lock_path, owner_path=self.paths.lock_owner_path
        )
        self._host: ResidentApplicationHost | None = None
        self._inbox: ResidentRequestInbox | None = None
        self._control_server: ResidentLocalControlServer | None = None
        self._activity_ledger_service: ActivityLedgerService | None = None
        self._practice_permission_service: PracticePermissionService | None = None
        self._practice_session_service: SupervisedAutonomousPracticeSessionService | None = None
        self._practice_episode_service: AutonomousPracticeEpisodeProjectionService | None = None
        self._practice_learning_feedback_service: PracticeLearningFeedbackService | None = None
        self._context_service: ResidentContextService | None = None
        self._foreground_context_service: ResidentForegroundContextService | None = None
        self._visual_context_service: ResidentVisualContextService | None = None
        self._device_health_service: DeviceHealthBodyService | None = None
        self._player1_physical_activity_service: Player1PhysicalActivityService | None = None
        self._resident_player2_live_execution: ResidentPlayer2LiveExecutionMaterializer | None = None
        self._resident_player2_action_handoff: ResidentSafePlayer2ActionHandoffService | None = None
        self._resident_brain_lifecycle: ResidentBrainLifecycleService | None = None
        self._temporal_wake_service: ResidentTemporalWakeService | None = None
        self._temporal_wake_reentry_service: ResidentTemporalWakeReentryService | None = None
        self._consultation_service: ResidentConsultationService | None = None
        self._conversation_activation_service: KoyoriConversationActivationService | None = None
        self._cognition_activation_ingress: CognitionActivationIngress | None = None
        self._cognition_semantic_composition_activation: CognitionSemanticCompositionActivation | None = None
        self._cognition_semantic_composition_final_admission: CognitionSemanticCompositionFinalAdmissionBridge | None = None
        self._ra2_observation_activation: ResidentRA2BoundedObservationActivation | None = None
        self._human_demonstration_recording: HumanDemonstrationRecordingSessionService | None = None
        self._learning_session_service: LearningSessionService | None = None
        self._teaching_session_service: TeachingSessionService | None = None
        self._teaching_visual_probe_service: GuidedTeachingVisualPerceptionProbeService | None = None
        self._teaching_failure_inspection_service: GuidedTeachingFailureInspectionBridgeService | None = None
        self._teaching_correction_verification_service: GuidedTeachingCorrectionVerificationService | None = None
        self._scene_state_postcondition_verifier: SceneStatePostconditionVerifier | None = None
        self._teaching_product_postcondition_verifier: GuidedTeachingProductPostconditionVerifier | None = None
        self._teaching_action_service: GuidedTeachingActionTeachingService | None = None
        self._teaching_learning_feedback_service: GuidedTeachingVerifiedLearningFeedbackService | None = None
        self._teaching_feedback_consumer_projection_service: GuidedTeachingVerifiedFeedbackConsumerProjectionService | None = None
        self._teaching_feedback_candidate_review_service: GuidedTeachingVerifiedFeedbackCandidateReviewService | None = None
        self._teaching_feedback_consumer_dispatch_service: GuidedTeachingReviewedConsumerDispatchHubService | None = None
        self._teaching_feedback_training_dispatch_service: GuidedTeachingReviewedConsumerDispatchService | None = None
        self._teaching_feedback_visual_exemplar_dispatch_service: GuidedTeachingReviewedVisualExemplarDispatchService | None = None
        self._teaching_feedback_strategy_memory_dispatch_service: GuidedTeachingReviewedStrategyMemoryDispatchService | None = None
        self._teaching_feedback_learned_capability_dispatch_service: GuidedTeachingReviewedLearnedCapabilityDispatchService | None = None
        self._reviewed_learned_capability_admission_service: ReviewedLearnedCapabilityAdmissionService | None = None
        self._visual_exemplar_resource_review_ingress_service: VisualExemplarResourceReviewIngressService | None = None
        self._teaching_product_projection_service: GuidedTeachingProductProjectionService | None = None
        self._teaching_turn_admission_service: GuidedTeachingTurnAdmissionService | None = None
        self._teaching_conversation_mode_service: GuidedTeachingConversationModeService | None = None
        self._teaching_demonstration_observation_service: GuidedTeachingDemonstrationObservationService | None = None
        self._teaching_learning_progress_service: GuidedTeachingLearningProgressService | None = None
        self._teaching_model_intent_proposal_service: GuidedTeachingModelIntentProposalService | None = None
        self._teaching_actuation_context_service: GuidedTeachingActuationContextBindingService | None = None
        self._teaching_turn_dispatch_service: GuidedTeachingTurnDispatchBridgeService | None = None
        self._learning_orchestration_service: ResidentLearningOrchestrationService | None = None
        self._grounding_review_ingress_service: ResidentGroundingReviewIngressService | None = None
        self._ambient_grounding_review_bridge_service: ResidentAmbientGroundingReviewBridgeService | None = None
        self._learning_evidence_projection_service: ResidentLearningEvidenceProjectionOrchestrationService | None = None
        self._ambient_learning_consolidation_service: ResidentAmbientLearningEvidenceConsolidationService | None = None
        self._learned_capability_lifecycle_service: ResidentLearnedCapabilityLifecycleService | None = None
        self._learned_capability_grounding_verification_service: ResidentLearnedCapabilityGroundingVerificationService | None = None
        self._learned_capability_admission_installation_service: ResidentLearnedCapabilityAdmissionInstallationService | None = None
        self._demonstration_realization_authoring_service: ResidentDemonstrationRealizationAuthoringService | None = None
        self._ambient_realization_authoring_service: ResidentAmbientRealizationAuthoringService | None = None
        self._deterministic_body_action_authoring_service: DeterministicBodyActionAuthoringService | None = None
        self._body_vocabulary_service: BodyVocabularyService | None = None
        self._gameplay_io_profile_service: GameplayIOProfileService | None = None
        self._verified_gameplay_skill_binding_service: VerifiedGameplaySkillBindingService | None = None
        self._demonstration_realization_review_service: ResidentDemonstrationRealizationReviewService | None = None
        self._started_at_ms = 0
        self._stop_reason = ""
        self._signal_handlers_installed = False
        self._previous_signal_handlers: dict[int, Any] = {}

    @property
    def host(self) -> ResidentApplicationHost | None:
        return self._host

    @property
    def inbox(self) -> ResidentRequestInbox | None:
        return self._inbox

    @property
    def control_server(self) -> ResidentLocalControlServer | None:
        return self._control_server

    @property
    def context_service(self) -> ResidentContextService | None:
        return self._context_service

    @property
    def visual_context_service(self) -> ResidentVisualContextService | None:
        return self._visual_context_service

    @property
    def device_health_service(self) -> DeviceHealthBodyService | None:
        return self._device_health_service

    @property
    def player1_physical_activity_service(self) -> Player1PhysicalActivityService | None:
        return self._player1_physical_activity_service

    @property
    def resident_player2_action_handoff(self) -> ResidentSafePlayer2ActionHandoffService | None:
        return self._resident_player2_action_handoff

    @property
    def resident_player2_live_execution(self) -> ResidentPlayer2LiveExecutionMaterializer | None:
        return self._resident_player2_live_execution

    @property
    def resident_brain_lifecycle(self) -> ResidentBrainLifecycleService | None:
        return self._resident_brain_lifecycle

    @property
    def temporal_wake_service(self) -> ResidentTemporalWakeService | None:
        return self._temporal_wake_service

    @property
    def temporal_wake_reentry_service(self) -> ResidentTemporalWakeReentryService | None:
        return self._temporal_wake_reentry_service

    @property
    def consultation_service(self) -> ResidentConsultationService | None:
        return self._consultation_service

    @property
    def conversation_activation_service(self) -> KoyoriConversationActivationService | None:
        return self._conversation_activation_service

    @property
    def system_continuity_probe(self) -> ResidentSystemContinuityProbe:
        return self._system_continuity_probe

    @observe_background_work('resident.poll.continuity')
    def _poll_system_continuity_once(self) -> dict[str, Any]:
        event = self._system_continuity_probe.poll()
        if event is None:
            return {}
        payload = event.to_dict()
        host = self._host
        invalidate = getattr(host, "invalidate_runtime_continuity", None) if host is not None else None
        if callable(invalidate):
            try:
                payload["product_invalidation"] = dict(
                    invalidate(
                        reason=str(payload.get("event_kind", "") or "system_continuity_changed"),
                        interactive_available=payload.get("interactive_desktop_available") is not False,
                    )
                )
            except Exception as exc:
                payload["product_invalidation"] = {
                    "ok": False,
                    "reason": f"{type(exc).__name__}:{exc}",
                }
        else:
            payload["product_invalidation"] = {
                "ok": False,
                "reason": "HOST_CONTINUITY_INVALIDATION_UNAVAILABLE",
            }
        self._last_system_continuity_invalidation = dict(payload)
        return payload

    def request_stop(self, reason: str = PROCESS_SHUTDOWN_REQUESTED) -> None:
        self._stop_reason = str(reason or PROCESS_SHUTDOWN_REQUESTED)
        self._stop_event.set()

    def _signal_handler(self, signum: int, _frame: Any) -> None:
        self.request_stop(f"signal:{int(signum)}")

    def _install_signal_handlers(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return
        for candidate in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
            if candidate is None:
                continue
            number = int(candidate)
            try:
                self._previous_signal_handlers[number] = signal.getsignal(candidate)
                signal.signal(candidate, self._signal_handler)
            except (OSError, RuntimeError, ValueError):
                continue
        self._signal_handlers_installed = True

    def _restore_signal_handlers(self) -> None:
        if not self._signal_handlers_installed:
            return
        for number, previous in self._previous_signal_handlers.items():
            try:
                signal.signal(number, previous)
            except (OSError, RuntimeError, ValueError):
                pass
        self._previous_signal_handlers.clear()
        self._signal_handlers_installed = False

    @staticmethod
    def _safe_status_projection(name: str, callback: Callable[[], Mapping[str, Any]]) -> dict[str, Any]:
        """Project non-authoritative health without owning lifecycle success.

        Resident status JSON is an observability surface.  Once the canonical
        host has completed shutdown, a late auxiliary-health race must not turn
        that successful shutdown into a process start failure.  The component
        projection is therefore fail-soft while the status-file write itself
        remains authoritative and may still fail.
        """

        try:
            payload = callback()
            return dict(payload) if isinstance(payload, Mapping) else {}
        except Exception as exc:
            return {
                "schema": "resident_status_projection_error_v0_1",
                "component": str(name),
                "available": False,
                "error": f"{type(exc).__name__}: {exc}",
                "diagnostics_only": True,
                "execution_authority": False,
            }

    def body_proprioception_snapshot(self) -> dict[str, Any]:
        """The same ephemeral owner projection for UI and typed Brain reads."""
        from automation_studio.body_proprioception import project_body_proprioception

        def read(owner: Any, method: str) -> dict[str, Any]:
            if owner is None:
                return {"read_error": "OWNER_UNAVAILABLE"}
            try:
                return dict(getattr(owner, method)())
            except Exception as exc:
                return {"read_error": f"{type(exc).__name__}:{exc}"}

        def identity(sources: Mapping[str, Any]) -> tuple[Any, ...]:
            target = dict(sources.get("target") or {})
            env = dict(sources.get("environment") or {})
            host = dict(sources.get("host") or {})
            inputs = dict(sources.get("input_state") or {})
            return (host, target.get("active_profile_id"), target.get("binding_generation"),
                    target.get("window_generation"), target.get("status"),
                    dict(target.get("runtime_lease") or {}).get("lease_id"),
                    env.get("observation_generation"), env.get("configured_source_identity"),
                    env.get("effective_mode"), env.get("closed"),
                    inputs.get("active_run_ids"), inputs.get("quarantined"))

        sources = read(self._host, "peek_body_sources")
        permission = read(self._practice_permission_service, "list_profiles")
        profiles = list(permission.get("profiles") or [])
        permission["profile_count"] = len(profiles)
        permission["profiles"] = [{key: raw.get(key) for key in (
            "profile_id", "profile_revision", "target_profile_id", "target_profile_revision",
            "enabled", "valid_until_ms", "budget", "allowed_side_effect_policies"
        )} | {"capability_ids": list(raw.get("capability_ids") or [])[:32],
              "capability_count": len(raw.get("capability_ids") or []),
              "capabilities_truncated": len(raw.get("capability_ids") or []) > 32}
            for raw in profiles[:16]]
        device = read(self._device_health_service, "brain_projection")
        after = read(self._host, "peek_body_sources")
        if sources.get("read_error"):
            sources = {key: {"read_error": sources["read_error"]} for key in
                       ("host", "target", "environment", "input_state")}
        return project_body_proprioception(
            **sources, permission=permission, device=device,
            now_ms=int(self._now_ms()), monotonic_ms=time.monotonic() * 1000.0,
            coherent=not after.get("read_error") and identity(sources) == identity(after),
        )

    def _status_payload(self, *, state: str, reason: str = "") -> dict[str, Any]:
        host = self._host
        health = (
            self._safe_status_projection("host", lambda: host.health().to_dict())
            if host is not None
            else {}
        )
        control = self._control_server
        context = self._context_service
        visual = self._visual_context_service
        device_health = self._device_health_service
        player1_activity = self._player1_physical_activity_service
        player2_live_execution = self._resident_player2_live_execution
        player2_handoff = self._resident_player2_action_handoff
        resident_brain_lifecycle = self._resident_brain_lifecycle
        temporal_wake = self._temporal_wake_service
        temporal_wake_reentry = self._temporal_wake_reentry_service
        system_continuity = self._system_continuity_probe
        consultation = self._consultation_service
        conversation_activation = self._conversation_activation_service
        foreground = self._foreground_context_service
        human_demo = self._human_demonstration_recording
        learning_orchestration = self._learning_orchestration_service
        grounding_review_ingress = self._grounding_review_ingress_service
        ambient_grounding_review_bridge = self._ambient_grounding_review_bridge_service
        learning_evidence_projection = self._learning_evidence_projection_service
        ambient_learning_consolidation = self._ambient_learning_consolidation_service
        learned_capability_lifecycle = self._learned_capability_lifecycle_service
        learned_capability_grounding_verification = self._learned_capability_grounding_verification_service
        learned_capability_admission_installation = self._learned_capability_admission_installation_service
        activity_ledger = self._activity_ledger_service
        practice_permission = self._practice_permission_service
        practice_session = self._practice_session_service
        practice_episode = self._practice_episode_service
        episode_status = (
            self._safe_status_projection("practice_episode", practice_episode.status)
            if practice_episode is not None else {}
        )
        # The lifecycle file needs AP2 source counts only. LF1 candidate
        # derivation belongs to explicit learning feedback queries.
        feedback_source = {}
        if state == PROCESS_RUNNING and self._practice_learning_feedback_service is not None:
            store = episode_status.get("store", {})
            feedback_source = {
                "available": episode_status.get("available", False),
                "source_repository_revision": store.get("repository_revision"),
                "source_episode_count": store.get("record_count"),
                "derived_projection_only": True,
                "candidates_evaluated": False,
                "execution_authority": False,
            }
        teaching_product_projection = self._teaching_product_projection_service
        teaching_turn_admission = self._teaching_turn_admission_service
        teaching_conversation_mode = self._teaching_conversation_mode_service
        teaching_actuation_context = self._teaching_actuation_context_service
        teaching_turn_dispatch = self._teaching_turn_dispatch_service
        teaching_feedback_candidate_review = self._teaching_feedback_candidate_review_service
        teaching_feedback_consumer_dispatch = self._teaching_feedback_consumer_dispatch_service
        endpoint = control.endpoint if control is not None else None
        context_health = (
            self._safe_status_projection("context", context.health) if context is not None else {}
        )
        foreground_health = (
            self._safe_status_projection("foreground_context", foreground.health)
            if foreground is not None
            else {}
        )
        visual_health = (
            self._safe_status_projection("visual_context", visual.health) if visual is not None else {}
        )
        device_health_snapshot = (
            self._safe_status_projection("device_health", device_health.brain_projection)
            if device_health is not None
            else {}
        )
        player1_activity_health = (
            self._safe_status_projection("player1_physical_activity", player1_activity.diagnostics)
            if player1_activity is not None
            else {}
        )
        player2_live_execution_health = (
            self._safe_status_projection("resident_player2_live_execution", player2_live_execution.diagnostics)
            if player2_live_execution is not None
            else {}
        )
        player2_handoff_health = (
            self._safe_status_projection("resident_player2_action_handoff", player2_handoff.diagnostics)
            if player2_handoff is not None
            else {}
        )
        resident_brain_lifecycle_health = (
            self._safe_status_projection("resident_brain_lifecycle", resident_brain_lifecycle.health)
            if resident_brain_lifecycle is not None
            else {}
        )
        temporal_wake_health = (
            self._safe_status_projection("temporal_wake", temporal_wake.health)
            if temporal_wake is not None
            else {}
        )
        temporal_wake_reentry_health = (
            self._safe_status_projection("temporal_wake_reentry", temporal_wake_reentry.health)
            if temporal_wake_reentry is not None
            else {}
        )
        consultation_health = (
            self._safe_status_projection("consultation", consultation.health)
            if consultation is not None
            else {}
        )
        conversation_activation_health = (
            self._safe_status_projection("koyori_chat", conversation_activation.health)
            if conversation_activation is not None
            else {}
        )
        teaching_conversation_health = (
            self._safe_status_projection(
                "teaching_conversation_mode",
                teaching_conversation_mode.status,
            )
            if teaching_conversation_mode is not None
            else {}
        )
        ca1_reasoning_resource = (
            dict(conversation_activation_health.get("reasoning_resource", {}) or {})
            if isinstance(conversation_activation_health.get("reasoning_resource"), Mapping)
            else {}
        )
        teaching_reasoning_resource = (
            dict(teaching_conversation_health.get("teaching_reasoning_resource", {}) or {})
            if isinstance(teaching_conversation_health.get("teaching_reasoning_resource"), Mapping)
            else {}
        )
        ca1_host_ref = str(ca1_reasoning_resource.get("provider_host_instance_ref", "") or "")
        teaching_host_ref = str(teaching_reasoning_resource.get("provider_host_instance_ref", "") or "")
        same_host_instance = bool(
            ca1_host_ref and teaching_host_ref and ca1_host_ref == teaching_host_ref
        )
        same_provider_model = bool(
            ca1_reasoning_resource
            and teaching_reasoning_resource
            and str(ca1_reasoning_resource.get("provider_id", "") or "")
            == str(teaching_reasoning_resource.get("provider_id", "") or "")
            and str(ca1_reasoning_resource.get("model_id", "") or "")
            == str(teaching_reasoning_resource.get("model_id", "") or "")
        )
        ca1_registry = str(ca1_reasoning_resource.get("registry_path", "") or "")
        teaching_registry = str(teaching_reasoning_resource.get("registry_path", "") or "")
        same_registry = bool(
            ca1_registry and teaching_registry and ca1_registry == teaching_registry
        )
        reasoning_resource_alignment = {
            "schema": "resident_reasoning_resource_alignment_v0_1",
            "available": bool(ca1_reasoning_resource and teaching_reasoning_resource),
            "ca1": ca1_reasoning_resource,
            "teaching": teaching_reasoning_resource,
            "same_provider_host_instance": same_host_instance,
            "same_provider_model": same_provider_model,
            "same_registry": same_registry,
            "teaching_reuses_ca1_host_owned_resource": bool(
                same_host_instance and same_provider_model and same_registry
            ),
            "consultation_is_separate_optional_surface": True,
            "consultation_preference_applies_to_ca1": False,
            "consultation_preference_applies_to_teaching": False,
            "future_shared_resident_reasoning_profile_recommended": True,
            "per_subsystem_model_hardcoding_recommended": False,
            "diagnostics_only": True,
            "execution_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }
        return {
            "schema": RESIDENT_PROCESS_STATUS_SCHEMA,
            "contract": RESIDENT_PRODUCT_PROCESS_CONTRACT,
            "process_state": str(state),
            "reason": str(reason),
            "process_id": int(os.getpid()),
            "started_at_ms": int(self._started_at_ms),
            "updated_at_ms": int(self._now_ms()),
            "state_dir": str(self.paths.state_dir),
            "journal_path": str(self.paths.journal_path),
            "activity_ledger_root": str(self.paths.activity_ledger_root),
            "practice_permission_path": str(self.paths.practice_permission_path),
            "practice_session_root": str(self.paths.practice_session_root),
            "practice_episode_root": str(self.paths.practice_episode_root),
            "activity_ledger": (
                self._safe_status_projection("activity_ledger", activity_ledger.health)
                if activity_ledger is not None else {}
            ),
            "practice_permission": (
                self._safe_status_projection("practice_permission", practice_permission.status)
                if practice_permission is not None else {}
            ),
            "practice_session": (
                self._safe_status_projection("practice_session", practice_session.status)
                if practice_session is not None else {}
            ),
            "practice_episode": episode_status,
            "practice_learning_feedback": feedback_source,
            "teaching_classroom_projection": (
                self._safe_status_projection("teaching_classroom_projection", teaching_product_projection.status)
                if teaching_product_projection is not None else {}
            ),
            "teaching_turn_admission": (
                self._safe_status_projection("teaching_turn_admission", teaching_turn_admission.status)
                if teaching_turn_admission is not None else {}
            ),
            "teaching_conversation_mode": teaching_conversation_health,
            "reasoning_resource_alignment": reasoning_resource_alignment,
            "teaching_actuation_context": (
                self._safe_status_projection("teaching_actuation_context", teaching_actuation_context.status)
                if teaching_actuation_context is not None else {}
            ),
            "teaching_turn_dispatch": (
                self._safe_status_projection("teaching_turn_dispatch", teaching_turn_dispatch.status)
                if teaching_turn_dispatch is not None else {}
            ),
            "lock_path": str(self.paths.lock_path),
            "lock_owner_path": str(self.paths.lock_owner_path),
            "shutdown_request_path": str(self.paths.shutdown_request_path),
            "control_endpoint_path": str(self.paths.control_endpoint_path),
            "control_endpoint": ({
                "schema": endpoint.schema,
                "transport": "tcp_loopback",
                "host": endpoint.host,
                "port": int(endpoint.port),
                "process_id": int(endpoint.process_id),
                "started_at_ms": int(endpoint.started_at_ms),
                "loopback_only": True,
                "token_required": True,
            } if endpoint is not None else {}),
            "host": health,
            "context": context_health,
            "foreground_context": foreground_health,
            "human_demonstration_recording": (
                self._safe_status_projection("human_demonstration_recording", human_demo.status) if human_demo is not None else {}
            ),
            "learning_orchestration": (
                self._safe_status_projection("learning_orchestration", learning_orchestration.status)
                if learning_orchestration is not None else {}
            ),
            "grounding_review_ingress": (
                self._safe_status_projection("grounding_review_ingress", grounding_review_ingress.status)
                if grounding_review_ingress is not None else {}
            ),
            "ambient_grounding_review_bridge": (
                self._safe_status_projection("ambient_grounding_review_bridge", ambient_grounding_review_bridge.status)
                if ambient_grounding_review_bridge is not None else {}
            ),
            "learning_evidence_projection": (
                self._safe_status_projection("learning_evidence_projection", learning_evidence_projection.status)
                if learning_evidence_projection is not None else {}
            ),
            "ambient_learning_consolidation": (
                self._safe_status_projection("ambient_learning_consolidation", ambient_learning_consolidation.status)
                if ambient_learning_consolidation is not None else {}
            ),
            "learned_capability_lifecycle": (
                self._safe_status_projection("learned_capability_lifecycle", learned_capability_lifecycle.status)
                if learned_capability_lifecycle is not None else {}
            ),
            "learned_capability_grounding_verification": (
                self._safe_status_projection(
                    "learned_capability_grounding_verification",
                    learned_capability_grounding_verification.status,
                )
                if learned_capability_grounding_verification is not None else {}
            ),
            "learned_capability_admission_installation": (
                self._safe_status_projection(
                    "learned_capability_admission_installation",
                    learned_capability_admission_installation.status,
                )
                if learned_capability_admission_installation is not None else {}
            ),
            "visual_context": visual_health,
            "device_health": device_health_snapshot,
            "player1_physical_activity": player1_activity_health,
            "resident_player2_live_execution": player2_live_execution_health,
            "resident_player2_action_handoff": player2_handoff_health,
            "resident_brain_lifecycle": resident_brain_lifecycle_health,
            "temporal_wake": temporal_wake_health,
            "temporal_wake_reentry": temporal_wake_reentry_health,
            "system_continuity": (
                self._safe_status_projection("system_continuity", system_continuity.snapshot)
                if system_continuity is not None else {}
            ),
            "last_system_continuity_invalidation": dict(self._last_system_continuity_invalidation),
            "consultation": consultation_health,
            "koyori_chat": conversation_activation_health,
            "single_instance": True,
            "owns_exactly_one_resident_application_host": True,
            "direct_runner_authority": False,
            "direct_input_authority": False,
            "runtime_plan_generation_authority": False,
            "local_control_plane_materialized": True,
            "activity_ledger_materialized": activity_ledger is not None,
            "practice_permission_materialized": practice_permission is not None,
            "practice_permission_execution_authority": False,
            "practice_permission_input_authority": False,
            "practice_session_materialized": practice_session is not None,
            "practice_session_execution_authority": False,
            "practice_session_runner_authority": False,
            "practice_session_input_authority": False,
            "practice_session_automatic_restart_resume": False,
            "practice_episode_materialized": practice_episode is not None,
            "practice_episode_human_demonstration": False,
            "practice_episode_capability_truth": False,
            "practice_episode_execution_authority": False,
            "practice_episode_runner_authority": False,
            "practice_episode_input_authority": False,
            "teaching_classroom_projection_materialized": teaching_product_projection is not None,
            "teaching_feedback_candidate_review_materialized": teaching_feedback_candidate_review is not None,
            "teaching_feedback_candidate_review_consumer_dispatch_authority": False,
            "teaching_feedback_candidate_review_downstream_truth_mutation_authority": False,
            "teaching_feedback_consumer_dispatch_materialized": teaching_feedback_consumer_dispatch is not None,
            "teaching_feedback_consumer_dispatch_training_workbench_review_queue_mutation_authority": teaching_feedback_consumer_dispatch is not None,
            "teaching_feedback_consumer_dispatch_visual_exemplar_review_queue_mutation_authority": teaching_feedback_consumer_dispatch is not None,
            "teaching_feedback_consumer_dispatch_strategy_memory_mutation_authority": self._teaching_feedback_strategy_memory_dispatch_service is not None,
            "teaching_feedback_consumer_dispatch_learned_capability_mutation_authority": self._teaching_feedback_learned_capability_dispatch_service is not None,
            "teaching_feedback_consumer_dispatch_hd12c_relabel_authority": False,
            "teaching_feedback_consumer_dispatch_registry_direct_mutation_authority": False,
            "teaching_feedback_consumer_dispatch_semantic_index_direct_mutation_authority": False,
            "teaching_feedback_consumer_dispatch_automatic_strategy_promotion_authority": False,
            "teaching_feedback_consumer_dispatch_formal_resource_promotion_authority": False,
            "teaching_feedback_consumer_dispatch_annotation_truth_mutation_authority": False,
            "teaching_feedback_consumer_dispatch_multi_consumer_fanout_authority": False,
            "teaching_classroom_projection_read_only": True,
            "teaching_classroom_projection_scheduler_authority": False,
            "activity_ledger_execution_authority": False,
            "activity_ledger_business_truth_authority": False,
            "recent_context_ring_materialized": context is not None,
            "foreground_context_materialized": self._foreground_context_service is not None,
            "device_health_materialized": device_health is not None,
            "device_health_resident_product_poll_loop_owned": device_health is not None,
            "device_health_background_scheduler_present": False,
            "device_health_execution_authority": False,
            "device_health_input_authority": False,
            "device_health_model_lifecycle_authority": False,
            "device_health_hardware_control_authority": False,
            "player1_physical_activity_materialized": player1_activity is not None,
            "player1_physical_activity_read_only": player1_activity is not None,
            "player1_physical_activity_injected_events_ignored": bool(
                player1_activity_health.get("injected_events_count_as_player1") is False
            ) if player1_activity is not None else False,
            "player1_physical_activity_unknown_blocks_player2": bool(
                player1_activity_health.get("unknown_blocks_player2", False)
            ) if player1_activity is not None else False,
            "resident_player2_live_execution_materialized": player2_live_execution is not None,
            "resident_player2_live_input_session_permission": bool(
                player2_live_execution_health.get("session_permission", False)
            ) if player2_live_execution is not None else False,
            "resident_player2_live_input_default_off": True,
            "resident_player2_live_execution_brain_permission_authority": False,
            "resident_player2_action_handoff_materialized": player2_handoff is not None,
            "resident_player2_action_handoff_reuses_existing_registry": player2_handoff is not None,
            "resident_player2_action_handoff_second_runner": False,
            "resident_player2_action_handoff_second_input_truth": False,
            "resident_player2_observation_yield_handoff_materialized": player2_handoff is not None,
            "resident_player2_observation_yield_reuses_host_active_task_authority": player2_handoff is not None,
            "resident_player2_observation_yield_second_capture_producer": False,
            "resident_player2_observation_yield_second_runtime": False,
            "human_demonstration_recording_materialized": self._human_demonstration_recording is not None,
            "learning_orchestration_materialized": self._learning_orchestration_service is not None,
            "grounding_review_ingress_materialized": self._grounding_review_ingress_service is not None,
            "ambient_grounding_review_bridge_materialized": self._ambient_grounding_review_bridge_service is not None,
            "learning_evidence_projection_materialized": self._learning_evidence_projection_service is not None,
            "ambient_learning_consolidation_materialized": self._ambient_learning_consolidation_service is not None,
            "learned_capability_lifecycle_materialized": self._learned_capability_lifecycle_service is not None,
            "product_owned_hd9b_to_hd10b_learning_lifecycle_materialized": self._learned_capability_lifecycle_service is not None,
            "learned_capability_grounding_verification_materialized": self._learned_capability_grounding_verification_service is not None,
            "explicit_hd10c_grounding_hd10d_canonical_evidence_ingress_materialized": self._learned_capability_grounding_verification_service is not None,
            "learned_capability_admission_installation_materialized": self._learned_capability_admission_installation_service is not None,
            "explicit_hd10e_admission_hd11a_library_install_product_ingress_materialized": self._learned_capability_admission_installation_service is not None,
            "visual_context_artifact_boundary_materialized": visual is not None,
            "resident_brain_lifecycle_materialized": resident_brain_lifecycle is not None,
            "resident_brain_lifecycle_product_owned": resident_brain_lifecycle is not None,
            "resident_brain_lifecycle_validation_owned": False,
            "resident_brain_lifecycle_second_runtime": False,
            "resident_brain_lifecycle_second_runner": False,
            "temporal_wake_materialized": temporal_wake is not None,
            "temporal_wake_product_poll_owned": temporal_wake is not None,
            "temporal_wake_hidden_scheduler": False,
            "temporal_wake_execution_authority": False,
            "temporal_wake_automatic_resume": False,
            "temporal_wake_reentry_materialized": temporal_wake_reentry is not None,
            "temporal_wake_reentry_product_owned": temporal_wake_reentry is not None,
            "temporal_wake_reentry_hidden_scheduler": False,
            "temporal_wake_reentry_execution_authority": False,
            "temporal_wake_reentry_automatic_execution_resume": False,
            "vision_consultation_boundary_materialized": consultation is not None,
            "resident_conversational_activation_materialized": conversation_activation is not None,
            "local_control_plane_active": endpoint is not None,
            "local_control_plane_direct_runner_authority": False,
            "local_control_plane_direct_input_authority": False,
            "local_control_plane_shell_authority": False,
        }

    def _write_status(self, *, state: str, reason: str = "") -> None:
        _atomic_write_json(self.paths.status_path, self._status_payload(state=state, reason=reason))

    def _clear_stale_shutdown_request(self) -> None:
        try:
            self.paths.shutdown_request_path.unlink(missing_ok=True)
        except OSError:
            pass

    @observe_background_work('resident.poll.shutdown_check')
    def _shutdown_requested(self) -> bool:
        if not self.paths.shutdown_request_path.exists():
            return False
        try:
            self.paths.shutdown_request_path.unlink(missing_ok=True)
        except OSError:
            pass
        return True

    def _poll_background_services_once(self) -> None:
        """The original poll order/error policy, with opt-in timing only."""
        with background_work.span('resident.poll.cycle'):
            if background_work.active():
                now = time.monotonic()
                previous = getattr(self, '_diagnostic_previous_poll', None)
                if previous is not None:
                    background_work.record_interval('resident.poll.cadence',
                        (now-previous)*1000, self._poll_interval_s*1000)
                self._diagnostic_previous_poll = now
            try:
                self._poll_system_continuity_once()
            except Exception:
                # Preserve continuity's existing fail-soft lifecycle boundary.
                pass
            if self._stop_event.is_set():
                return
            if self._device_health_service is not None:
                try:
                    self._device_health_service.sample_if_due()
                except Exception:
                    # The original owner still publishes UNKNOWN/STALE health.
                    pass
            if self._stop_event.is_set():
                return
            emitted_wakes = ()
            if self._temporal_wake_service is not None:
                try:
                    emitted_wakes = self._temporal_wake_service.reconcile(startup=False)
                except Exception as exc:
                    self._temporal_wake_service.record_diagnostic_error(exc)
            if self._temporal_wake_reentry_service is not None:
                try:
                    with background_work.span('resident.poll.temporal_reentry'):
                        self._temporal_wake_reentry_service.reconcile_safe_handoff()
                        # Reuse the existing poll and fresh-reentry owner once
                        # for newly due intent, never once per idle poll. Busy or
                        # blocked events remain durable for explicit reassessment.
                        if emitted_wakes:
                            self._admit_newly_due_wake()
                except Exception:
                    pass

    def _close_auxiliary_services(self, *, timeout_s: float) -> tuple[str, ...]:
        """Best-effort bounded shutdown for non-authoritative Resident surfaces.

        These services are deliberately observational/control-plane helpers, not
        execution authorities.  A slow socket accept loop, context sampler, or
        ephemeral artifact cleanup must never consume the canonical host's
        entire shutdown budget or strand the product process in STOPPING.
        """

        # ``timeout_s`` is one aggregate budget for the entire auxiliary layer,
        # not a per-service allowance. Otherwise every newly added Resident
        # surface silently lengthens shutdown and can starve the canonical host
        # of its own bounded cleanup window.
        budget = max(0.0, float(timeout_s))
        deadline = time.monotonic() + budget
        warnings: list[str] = []

        def remaining() -> float:
            # Floating-point rounding in ``deadline - now`` can produce a value
            # microscopically larger than the caller-owned aggregate budget on
            # long-running monotonic clocks.  Preserve the strict contract that
            # no auxiliary service ever receives more than ``timeout_s``.
            return min(budget, max(0.0, deadline - time.monotonic()))

        # Shut the control ingress first while every mutation backing service is
        # still alive.  New mutation requests are refused immediately; already
        # admitted mutations get one bounded chance to finish.  Only after the
        # drain do we close the socket surface and then tear down the services
        # those requests may have been using.
        if self._control_server is not None:
            try:
                self._control_server.begin_shutdown()
                if not self._control_server.drain_mutations(timeout=remaining()):
                    warnings.append("control:mutation_drain_timeout")
                self._control_server.close(timeout=remaining())
            except Exception as exc:
                warnings.append(f"control:{type(exc).__name__}:{exc}")

        if self._practice_session_service is not None:
            try:
                if not self._practice_session_service.close(timeout_s=remaining()):
                    warnings.append("practice_session:shutdown_timeout")
            except Exception as exc:
                warnings.append(f"practice_session:{type(exc).__name__}:{exc}")

        if self._resident_brain_lifecycle is not None:
            try:
                if not self._resident_brain_lifecycle.close(timeout_s=remaining()):
                    warnings.append("resident_brain_lifecycle:shutdown_timeout")
            except Exception as exc:
                warnings.append(f"resident_brain_lifecycle:{type(exc).__name__}:{exc}")

        if self._player1_physical_activity_service is not None:
            try:
                self._player1_physical_activity_service.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"player1_physical_activity:{type(exc).__name__}:{exc}")

        if self._conversation_activation_service is not None:
            try:
                self._conversation_activation_service.close()
            except Exception as exc:
                warnings.append(f"koyori_chat:{type(exc).__name__}:{exc}")
        if self._consultation_service is not None:
            try:
                self._consultation_service.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"consultation:{type(exc).__name__}:{exc}")
        if self._learning_orchestration_service is not None:
            try:
                self._learning_orchestration_service.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"learning_orchestration:{type(exc).__name__}:{exc}")
        if self._learning_evidence_projection_service is not None:
            try:
                self._learning_evidence_projection_service.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"learning_evidence_projection:{type(exc).__name__}:{exc}")
        if self._ambient_learning_consolidation_service is not None:
            try:
                self._ambient_learning_consolidation_service.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"ambient_learning_consolidation:{type(exc).__name__}:{exc}")
        if self._learned_capability_lifecycle_service is not None:
            try:
                self._learned_capability_lifecycle_service.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"learned_capability_lifecycle:{type(exc).__name__}:{exc}")
        if self._human_demonstration_recording is not None:
            try:
                self._human_demonstration_recording.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"human_demo:{type(exc).__name__}:{exc}")
        if self._learning_session_service is not None:
            try:
                self._learning_session_service.stop(reason="resident_shutdown")
            except Exception as exc:
                warnings.append(f"learning_session:{type(exc).__name__}:{exc}")
        if self._visual_context_service is not None:
            try:
                self._visual_context_service.close()
            except Exception as exc:
                warnings.append(f"visual:{type(exc).__name__}:{exc}")
        if self._foreground_context_service is not None:
            try:
                self._foreground_context_service.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"foreground:{type(exc).__name__}:{exc}")
        if self._context_service is not None:
            try:
                self._context_service.close(timeout_s=remaining())
            except Exception as exc:
                warnings.append(f"context:{type(exc).__name__}:{exc}")
        return tuple(warnings)

    def run(
        self,
        *,
        observation_mode: str = OBSERVATION_MODE_DISABLED,
        observation_blueprint: str | Path | None = None,
        observation_interval_ms: int | None = None,
        advisor_policy: ResidentAdvisorPolicy | None = None,
        higher_model_resolution_policy: ResidentHigherModelResolutionPolicy | None = None,
        brain_lifecycle_config: str | Path | None = None,
        player2_live_input_enabled: bool = False,
        lifetime_seconds: float | None = None,
    ) -> int:
        if not self._lock.acquire():
            return EXIT_ALREADY_RUNNING

        self._started_at_ms = int(self._now_ms())
        self._clear_stale_shutdown_request()
        self._lock.write_owner(
            {
                "schema": RESIDENT_SINGLE_INSTANCE_SCHEMA,
                "contract": RESIDENT_PRODUCT_PROCESS_CONTRACT,
                "process_id": int(os.getpid()),
                "started_at_ms": int(self._started_at_ms),
                "state_dir": str(self.paths.state_dir),
            }
        )
        self._install_signal_handlers()

        try:
            # CP1 is a fail-soft provenance projection.  It must never become a
            # precondition for the canonical product host to start or execute.
            self._activity_ledger_service = ActivityLedgerService(
                self.paths.activity_ledger_root, now_ms=self._now_ms
            )
            if self._host_factory is ResidentApplicationHost:
                self._host = create_default_resident_application_host(
                    journal_path=self.paths.journal_path,
                    activity_ledger_service=self._activity_ledger_service,
                    now_ms=self._now_ms,
                )
            else:
                self._host = self._host_factory(journal_path=self.paths.journal_path)
            self._practice_episode_service = AutonomousPracticeEpisodeProjectionService(
                self.paths.practice_episode_root, activity_ledger_service=self._activity_ledger_service,
                application_run_owner=self._host,
            )
            self._practice_learning_feedback_service = PracticeLearningFeedbackService(
                self._practice_episode_service.store
            )
            if callable(getattr(self._host, "window_target_snapshot", None)) and callable(
                getattr(self._host, "reresolve_window_target", None)
            ):
                self._practice_permission_service = PracticePermissionService(
                    PracticePermissionRepository(self.paths.practice_permission_path),
                    window_target_snapshot_provider=self._host.window_target_snapshot,
                    window_target_reresolve=self._host.reresolve_window_target,
                    now_ms=self._now_ms,
                )
            else:
                # Injected focused-test hosts may intentionally omit WindowTarget.
                # PP1 must not turn that test seam into a Resident start failure.
                self._practice_permission_service = None
            self._practice_session_service = None
            project_root = Path(__file__).resolve().parents[1]
            # RTU0: device telemetry is sampled by the already-existing Resident
            # product lifecycle.  The service owns no thread/scheduler and exposes
            # only read-only body-state facts; later RTU phases may consume those
            # facts for admission through existing authorities.
            self._device_health_service = create_default_device_health_body_service(
                project_root=project_root,
                state_dir=self.paths.state_dir,
                now_ms=self._now_ms,
            )
            self._device_health_service.sample_if_due(force=True)
            self._host.set_continuous_visual_admission_provider(
                lambda: self._device_health_service.new_work_admission(workload="continuous_visual")
            )
            external_integration_host = create_default_bounded_external_integration_host(
                project_root=project_root
            )
            self._inbox = ResidentRequestInbox(
                self._host,
                project_root=project_root,
                external_integration_host=external_integration_host,
                advisor_policy=advisor_policy,
                higher_model_resolution_policy=higher_model_resolution_policy,
            )
            self._context_service = ResidentContextService(self._host, self._inbox, now_ms=self._now_ms)
            self._context_service.start()
            self._foreground_context_service = ResidentForegroundContextService(now_ms=self._now_ms)
            self._foreground_context_service.start()
            self._learning_session_service = LearningSessionService(
                foreground_provider=lambda: self._foreground_context_service.snapshot(refresh=True)
                if self._foreground_context_service is not None
                else {},
                now_ms=self._now_ms,
            )
            # GT1 TeachingSession is intentionally process-local and authority-free.
            # It records structured references only; Resident restart never auto-resumes it.
            self._teaching_session_service = TeachingSessionService(now_ms=self._now_ms)
            self._visual_context_service = ResidentVisualContextService(
                self._host,
                self._context_service,
                state_dir=self.paths.state_dir,
                now_ms=self._now_ms,
                foreground_context_service=self._foreground_context_service,
            )
            # GT2 asks the already-existing Resident visual evidence authority for
            # exactly one fresh observation and then uses the existing generic
            # observer + D1/D2.  It does not create another capture producer.
            self._teaching_visual_probe_service = GuidedTeachingVisualPerceptionProbeService(
                teaching_session_service=self._teaching_session_service,
                fresh_visual_evidence_provider=self._visual_context_service.materialize_cognition_evidence,
                now_ms=self._now_ms,
            )
            # GT3 freezes only the exact detached artifact already consumed by GT2
            # into the existing Layer 5A/5B Training Workbench data path.  It does
            # not recapture, run models, launch UI/shell, or promote learning truth.
            self._teaching_failure_inspection_service = GuidedTeachingFailureInspectionBridgeService(
                teaching_session_service=self._teaching_session_service,
                bundle_root=self.paths.state_dir / "guided_teaching_failure_inspections",
                now_ms=self._now_ms,
            )
            # GT4 turns only the exact human-confirmed GT3 bbox into a bounded
            # visual reference and asks GT2 to perform one fresh re-observation.
            # It therefore inherits the existing Observation/Evidence + D1/D2 path
            # instead of creating another capture or cognition authority.
            self._teaching_correction_verification_service = GuidedTeachingCorrectionVerificationService(
                teaching_session_service=self._teaching_session_service,
                visual_probe_service=self._teaching_visual_probe_service,
                failure_inspection_service=self._teaching_failure_inspection_service,
                now_ms=self._now_ms,
            )
            # IC3 gives normal Resident GT5 a product-owned typed postcondition
            # verifier.  It waits for the exact canonical source run to complete its
            # host terminal handoff, then requests one fresh SceneState through the
            # existing Resident observation authority and rechecks run lineage.
            # It owns no Capture, RuntimePlan, Runner, Input, or learning mutation.
            self._scene_state_postcondition_verifier = SceneStatePostconditionVerifier(
                self._host,
                now_ms=self._now_ms,
            )
            self._teaching_product_postcondition_verifier = GuidedTeachingProductPostconditionVerifier(
                self._host,
                now_ms=self._now_ms,
                source_neutral_verifier=self._scene_state_postcondition_verifier,
            )
            # GT5 re-verifies the exact GT3 correction through GT4 immediately before
            # each taught action, then reuses ActionRealization/IntentArbiter/normal
            # Saved Blueprint authoring and this Resident host/inbox canonical path.
            # It never selects an OutputTransport backend or invokes Runner/Input directly.
            self._teaching_action_service = GuidedTeachingActionTeachingService(
                teaching_session_service=self._teaching_session_service,
                correction_verification_service=self._teaching_correction_verification_service,
                request_inbox=self._inbox,
                resident_host=self._host,
                materialization_root=self.paths.state_dir / "guided_teaching_action_attempts",
                registry=default_registry(),
                postcondition_verifier=self._teaching_product_postcondition_verifier.verify,
                now_ms=self._now_ms,
            )
            # GT6 durably closes only verified teaching evidence.  The active GT1
            # session remains process-local; the durable feedback record survives
            # restart and exposes reviewable downstream candidates only.  It never
            # mutates Training/Observer/Model/Strategy/Capability truth itself.
            self._teaching_learning_feedback_service = GuidedTeachingVerifiedLearningFeedbackService(
                teaching_session_service=self._teaching_session_service,
                application_run_owner=self._host,
                repository_root=self.paths.state_dir / "guided_teaching_learning_feedback",
                now_ms=self._now_ms,
            )
            # GTP1 is a read-only product projection over already-existing GT1..GT6
            # facts.  It exposes one classroom ViewModel for Conversation/Qt/list
            # clients without becoming a teaching scheduler or admission authority.
            self._teaching_product_projection_service = GuidedTeachingProductProjectionService(
                teaching_session_service=self._teaching_session_service,
                visual_probe_status=self._teaching_visual_probe_service.status,
                failure_inspection_status=self._teaching_failure_inspection_service.status,
                correction_verification_status=self._teaching_correction_verification_service.status,
                action_teaching_status=self._teaching_action_service.status,
                learning_feedback_status=self._teaching_learning_feedback_service.status,
                demonstration_observation_status=lambda: (
                    self._teaching_demonstration_observation_service.status()
                    if self._teaching_demonstration_observation_service is not None
                    else {"available": False, "reason": "MT3_SERVICE_NOT_READY"}
                ),
                learning_progress_snapshot=lambda session_id: (
                    self._teaching_learning_progress_service.snapshot(
                        teaching_session_id=session_id
                    )
                    if self._teaching_learning_progress_service is not None
                    else {}
                ),
                recent_feedback=lambda limit: self._teaching_learning_feedback_service.recent(limit=limit),
            )
            # GTP2 admits at most one existing GT operation for one explicit user
            # teaching turn against the exact current GTP1 projection.  Admission
            # is process-local and never dispatches the operation it admits.
            self._teaching_turn_admission_service = GuidedTeachingTurnAdmissionService(
                projection_service=self._teaching_product_projection_service,
            )
            # MT2 reuses CA1's already-existing host-owned local D4 model resource
            # only as an untrusted intent proposer. It may select at most one exact
            # current GTP1 option; GTP2 still owns admission and no operation runs here.
            self._conversation_activation_service = KoyoriConversationActivationService.create_default(
                project_root=project_root,
                self_state_supplier=lambda: self._control_server.conversation_self_context(),
            )
            mt2_model_reasoning_adapter = self._conversation_activation_service.create_reasoning_adapter(
                timeout_ms=15_000,
            )
            self._teaching_model_intent_proposal_service = GuidedTeachingModelIntentProposalService(
                model_reasoning_adapter=mt2_model_reasoning_adapter,
                now_ms=self._now_ms,
            )
            # GTP3 gives Resident Conversation a bounded teaching mode. Deterministic
            # explicit wording remains first; only an unresolved turn may ask MT2 for
            # one exact-current-option proposal before the existing GTP2 admission.
            self._teaching_conversation_mode_service = GuidedTeachingConversationModeService(
                projection_service=self._teaching_product_projection_service,
                turn_admission_service=self._teaching_turn_admission_service,
                model_intent_proposal_service=self._teaching_model_intent_proposal_service,
            )
            # MT3 bridges one explicit demonstration-teaching turn into the
            # already-existing LS1 manual gate + LS2/HD2 observation stack.  The
            # selected product WindowTarget lease is revalidated at dispatch time;
            # no input is sent and no second learning/runtime authority is created.
            self._teaching_demonstration_observation_service = (
                GuidedTeachingDemonstrationObservationService(
                    teaching_session_service=self._teaching_session_service,
                    learning_session_service=self._learning_session_service,
                    learning_orchestration_provider=lambda: self._learning_orchestration_service,
                    window_target_snapshot_provider=self._host.window_target_snapshot,
                    window_target_lease_validator=self._host.validate_window_target_lease,
                    learning_evidence_projection_provider=lambda: self._learning_evidence_projection_service,
                )
            )
            # MT5 is read-only continuity across the learning stack that already
            # existed before Resident Mind + Teacher.  Provider lambdas deliberately
            # resolve the single product-owned LS3/GR1/HD12/DR/Admission owners only
            # when a user asks for progress; no second workflow truth is constructed.
            self._teaching_learning_progress_service = GuidedTeachingLearningProgressService(
                demonstration_observation_service=self._teaching_demonstration_observation_service,
                learning_evidence_projection_provider=lambda: self._learning_evidence_projection_service,
                grounding_review_provider=lambda: self._grounding_review_ingress_service,
                learned_capability_lifecycle_provider=lambda: self._learned_capability_lifecycle_service,
                candidate_verification_provider=lambda: self._learned_capability_grounding_verification_service,
                realization_review_provider=lambda: self._demonstration_realization_review_service,
                admission_provider=lambda: self._learned_capability_admission_installation_service,
            )
            # GTP4 binds one teaching session to a user-selected normal resource-only
            # Blueprint seed and its explicit OutputTransport.  Exact-window backends
            # additionally reuse the already-selected product WindowTarget read-only.
            # The binding is process-local and grants no operator confirmation or dispatch.
            self._teaching_actuation_context_service = GuidedTeachingActuationContextBindingService(
                teaching_session_service=self._teaching_session_service,
                output_transport_catalog=OutputTransportAuthoringCatalog(
                    external_integration_host=external_integration_host,
                ),
                window_target_snapshot_provider=(
                    self._host.window_target_snapshot
                    if callable(getattr(self._host, "window_target_snapshot", None))
                    else None
                ),
                node_registry=default_registry(),
                now_ms=self._now_ms,
            )
            # GTP5 consumes exactly one already-admitted teaching turn and invokes at most
            # one existing GT product operation.  Action turns may consume only the
            # revalidated GTP4 seed/mode plus explicit per-attempt operator confirmation.
            self._teaching_turn_dispatch_service = GuidedTeachingTurnDispatchBridgeService(
                projection_service=self._teaching_product_projection_service,
                turn_admission_service=self._teaching_turn_admission_service,
                conversation_mode_service=self._teaching_conversation_mode_service,
                actuation_context_service=self._teaching_actuation_context_service,
                teaching_session_service=self._teaching_session_service,
                visual_probe_service=self._teaching_visual_probe_service,
                failure_inspection_service=self._teaching_failure_inspection_service,
                correction_verification_service=self._teaching_correction_verification_service,
                action_teaching_service=self._teaching_action_service,
                learning_feedback_service=self._teaching_learning_feedback_service,
                demonstration_observation_service=self._teaching_demonstration_observation_service,
                learning_progress_service=self._teaching_learning_progress_service,
            )
            # CA1 already owns the approved local, schema-constrained model resource.
            # MT2 and RA2 reuse that same host-owned D4 advisory boundary instead of
            # creating a second model authority or cognition-specific worker/runtime.
            ra2_model_reasoning_adapter = self._conversation_activation_service.create_reasoning_adapter(
                timeout_ms=15_000,
            )

            # Product-owned, synchronous, proposal-only cognition activation.
            # RA1 is reached from finalized canonical failures after terminal cleanup;
            # RA2 is reached from the typed Resident control surface using current
            # product SceneState.  D4 advice may be explicitly integrated into D1 only as
            # untrusted proposal facts; no Runtime/Input/Capture authority is added.
            cognition_capability_registry = create_default_learned_capability_registry_repository()
            self._cognition_activation_ingress = CognitionActivationIngress(
                capability_registry=cognition_capability_registry,
                strategy_snapshot_provider=self._host.strategy_memory_snapshot,
                model_reasoning_adapter=ra2_model_reasoning_adapter,
            )
            self._cognition_candidate_final_admission = CognitionCandidateFinalAdmissionBridge(
                capability_registry=cognition_capability_registry,
                node_registry=default_registry(),
            )
            cognition_semantic_index = LearnedCapabilitySemanticIndexRepository(
                cognition_capability_registry.root,
                registry_repository=cognition_capability_registry,
            )
            self._cognition_semantic_composition_activation = CognitionSemanticCompositionActivation(
                semantic_index=cognition_semantic_index,
            )
            self._cognition_semantic_composition_final_admission = CognitionSemanticCompositionFinalAdmissionBridge(
                cognition_activation=self._cognition_semantic_composition_activation,
                registry_repository=cognition_capability_registry,
                semantic_index=cognition_semantic_index,
                node_registry=default_registry(),
            )
            self._host.configure_cognition_activation(
                ingress=self._cognition_activation_ingress,
                failure_evidence_provider=self._visual_context_service.materialize_cognition_evidence,
            )
            self._ra2_observation_activation = ResidentRA2BoundedObservationActivation(
                cognition_ingress=self._cognition_activation_ingress,
                fresh_observation_provider=self._host.observe_environment_fresh_once,
            )
            consultation_provider_host = ResidentConsultationProviderHost.create_default(
                project_root=Path(__file__).resolve().parents[1],
                state_dir=self.paths.state_dir,
                now_ms=self._now_ms,
            )
            self._consultation_service = ResidentConsultationService(
                self._visual_context_service,
                consultation_provider_host,
                now_ms=self._now_ms,
            )
            self._context_service.set_consultation_health_provider(self._consultation_service.health)
            normalized_mode = str(observation_mode or OBSERVATION_MODE_DISABLED).strip().upper()
            if normalized_mode != OBSERVATION_MODE_DISABLED:
                self._host.configure_environment_observation(
                    mode=normalized_mode,
                    source_blueprint_path=observation_blueprint,
                    low_frequency_interval_ms=observation_interval_ms,
                )
            # V4.448.0: product-owned durable temporal wake + continuity state.
            # Reconciliation is driven only by the normal Resident product poll loop;
            # there is no second scheduler thread and no execution authority here.
            # Due events restore stable task intent + revalidation requirements only.
            self._temporal_wake_service = ResidentTemporalWakeService(
                self.paths.state_dir / "temporal_wake",
                now_ms=self._now_ms,
            )
            self._temporal_wake_service.reconcile(startup=True)

            # V4.482.0 P2S9: materialize the sealed Player-2 handoff inside the
            # normal Resident process.  The physical-activity source is read-only;
            # non-injected human keyboard/mouse activity is the only activity that
            # can assert the Player-1 fence.  Unknown/unavailable sensing fails closed.
            self._player1_physical_activity_service = Player1PhysicalActivityService(
                now_ms=self._now_ms,
            )
            self._player1_physical_activity_service.start()
            self._resident_player2_live_execution = ResidentPlayer2LiveExecutionMaterializer(
                session_permission=bool(player2_live_input_enabled),
                window_target_lease_provider=getattr(self._host, "resolve_window_target_lease", None),
                window_target_lease_validator=getattr(self._host, "validate_window_target_lease", None),
            )
            fresh_player2_scene = getattr(self._host, "observe_environment_fresh_once", None)
            if callable(fresh_player2_scene):
                self._resident_player2_action_handoff = ResidentSingleCapturePlayer2ActionHandoffService(
                    cognition_capability_registry,
                    fresh_player2_scene,
                    self._player1_physical_activity_service,
                    self._resident_player2_live_execution,
                    application_run_owner=self._host,
                )
            else:
                self._resident_player2_action_handoff = None

            # V4.445.0 foundation + P2S6: normal Resident startup owns the sealed
            # BE/EC Brain lifecycle and may now consume an admitted PROPOSE_ACTION
            # only through the product-owned safe Player-2 handoff above.  This
            # process still creates no second RuntimePlan/Runner/input/provider path.
            from automation_studio.koyori_project_home import KoyoriProjectHomeStore
            self._resident_brain_lifecycle = ResidentBrainLifecycleService.from_config_path(
                config_path=brain_lifecycle_config,
                project_root=project_root,
                context_service=self._context_service,
                visual_context_service=self._visual_context_service,
                resident_host=self._host,
                foreground_context_service=self._foreground_context_service,
                temporal_wake_supplier=self._temporal_wake_service,
                device_health_supplier=self._device_health_service,
                body_proprioception_supplier=self.body_proprioception_snapshot,
                player2_action_handoff=self._resident_player2_action_handoff,
                strategy_memory_snapshot_supplier=self._host.strategy_memory_context_snapshot,
                project_home_store=KoyoriProjectHomeStore(self.paths.state_dir),
                now_ms=self._now_ms,
            )
            self._temporal_wake_reentry_service = ResidentTemporalWakeReentryService(
                self.paths.state_dir / "temporal_wake_reentry",
                temporal_wake=self._temporal_wake_service,
                brain_lifecycle=self._resident_brain_lifecycle,
                context_service=self._context_service,
                foreground_context_service=self._foreground_context_service,
                now_ms=self._now_ms,
            )
            # V4.450.0: reconcile durable cross-process wake/re-entry state before
            # any new cognitive startup opportunity is admitted.  A prior
            # SESSION_STARTED record never resurrects its BE4 turn/session; it
            # becomes RECOVERY_REQUIRED while the wake remains pending, or is
            # repaired to HANDED_OFF only when the durable wake event already
            # proves acknowledgement happened before the old process stopped.
            self._temporal_wake_reentry_service.reconcile_startup_recovery()
            human_demo_store = HumanDemonstrationEpisodeEvidenceStore()
            human_visual_store = HumanDemonstrationVisualAnchorEvidenceStore()
            self._human_demonstration_recording = HumanDemonstrationRecordingSessionService(
                evidence_store=human_demo_store,
                fresh_scene_provider=self._host.observe_environment_fresh_once,
                paired_visual_scene_provider=self._visual_context_service.materialize_cognition_evidence,
                visual_evidence_store=human_visual_store,
                now_ms=self._now_ms,
                learning_session_service=self._learning_session_service,
            )
            self._grounding_review_ingress_service = ResidentGroundingReviewIngressService(
                self.paths.state_dir / "grounding_review_ingress",
                now_ms=self._now_ms,
            )
            self._ambient_grounding_review_bridge_service = ResidentAmbientGroundingReviewBridgeService(
                self.paths.state_dir / "ambient_grounding_review_bridge",
                now_ms=self._now_ms,
            )
            self._learned_capability_lifecycle_service = ResidentLearnedCapabilityLifecycleService(
                self.paths.state_dir / "learned_capability_lifecycle",
                grounding_review_ingress=self._grounding_review_ingress_service,
                ambient_grounding_review_bridge=self._ambient_grounding_review_bridge_service,
                now_ms=self._now_ms,
            )
            self._learned_capability_lifecycle_service.start()
            self._learned_capability_grounding_verification_service = (
                ResidentLearnedCapabilityGroundingVerificationService(
                    self.paths.state_dir / "learned_capability_grounding_verification",
                    learned_capability_lifecycle=self._learned_capability_lifecycle_service,
                    now_ms=self._now_ms,
                )
            )
            self._host.configure_learned_capability_verification(
                ingress=self._learned_capability_grounding_verification_service
            )
            realization_node_registry = default_registry()
            self._demonstration_realization_review_service = (
                ResidentDemonstrationRealizationReviewService(
                    self.paths.state_dir / "demonstration_realization_review",
                    node_registry=realization_node_registry,
                    now_ms=self._now_ms,
                )
            )
            # DR5 product wiring: approved DR4 provenance can be explicitly handed
            # to the already-existing HD12B verification arm.  This does not arm
            # anything at startup and creates no new promotion/execution authority.
            self._learned_capability_grounding_verification_service.configure_demonstration_realization_review_source(
                self._demonstration_realization_review_service
            )
            self._demonstration_realization_authoring_service = (
                ResidentDemonstrationRealizationAuthoringService(
                    grounding_verification=self._learned_capability_grounding_verification_service,
                    episode_store=human_demo_store,
                    node_registry=realization_node_registry,
                    review_service=self._demonstration_realization_review_service,
                )
            )
            self._ambient_realization_authoring_service = (
                ResidentAmbientRealizationAuthoringService(
                    grounding_verification=self._learned_capability_grounding_verification_service,
                    node_registry=realization_node_registry,
                    review_service=self._demonstration_realization_review_service,
                )
            )
            self._deterministic_body_action_authoring_service = (
                DeterministicBodyActionAuthoringService(
                    project_root=project_root,
                    node_registry=realization_node_registry,
                )
            )
            self._body_vocabulary_service = BodyVocabularyService(
                project_root=project_root,
                state_root=self.paths.state_dir / "body_vocabulary",
                node_registry=realization_node_registry,
                now_ms=self._now_ms,
            )
            self._gameplay_io_profile_service = GameplayIOProfileService(
                project_root=project_root,
                node_registry=realization_node_registry,
                output_transport_catalog=OutputTransportAuthoringCatalog(
                    external_integration_host=external_integration_host,
                ),
            )
            self._learned_capability_admission_installation_service = (
                ResidentLearnedCapabilityAdmissionInstallationService(
                    self.paths.state_dir / "learned_capability_admission_installation",
                    grounding_verification=self._learned_capability_grounding_verification_service,
                    project_root=project_root,
                    library_root=cognition_capability_registry.root,
                    now_ms=self._now_ms,
                )
            )
            # GTL1 is the first downstream learning bridge after GT6, but remains
            # strictly read-only. It projects each exact durable candidate onto the
            # existing target consumer contract and exposes the still-missing
            # source-neutral review adapter without dispatching or mutating truth.
            self._visual_exemplar_resource_review_ingress_service = (
                VisualExemplarResourceReviewIngressService(
                    self.paths.state_dir / "visual_exemplar_resource_review_ingress",
                    now_ms=self._now_ms,
                )
            )
            self._teaching_feedback_consumer_projection_service = (
                GuidedTeachingVerifiedFeedbackConsumerProjectionService(
                    recent_feedback=lambda limit: self._teaching_learning_feedback_service.recent(limit=limit),
                    consumer_status_providers={
                        CONSUMER_VISUAL_EXEMPLAR: self._visual_exemplar_resource_review_ingress_service.status,
                        CONSUMER_TRAINING_WORKBENCH: training_workflow_product_authority_facts,
                        CONSUMER_STRATEGY_MEMORY: self._host.strategy_memory_snapshot,
                        CONSUMER_LEARNED_CAPABILITY: self._learned_capability_admission_installation_service.status,
                    },
                )
            )
            self._teaching_feedback_candidate_review_service = (
                GuidedTeachingVerifiedFeedbackCandidateReviewService(
                    projection_service=self._teaching_feedback_consumer_projection_service,
                    repository_root=self.paths.state_dir / "guided_teaching_feedback_candidate_review",
                    now_ms=self._now_ms,
                )
            )
            self._teaching_feedback_training_dispatch_service = (
                GuidedTeachingReviewedConsumerDispatchService(
                    review_service=self._teaching_feedback_candidate_review_service,
                    failure_inspection_service=self._teaching_failure_inspection_service,
                    training_ingress_service=TrainingVerifiedCorrectionReviewIngressService(),
                    repository_root=self.paths.state_dir / "guided_teaching_feedback_consumer_dispatch",
                    now_ms=self._now_ms,
                )
            )
            self._teaching_feedback_visual_exemplar_dispatch_service = (
                GuidedTeachingReviewedVisualExemplarDispatchService(
                    review_service=self._teaching_feedback_candidate_review_service,
                    failure_inspection_service=self._teaching_failure_inspection_service,
                    visual_exemplar_ingress_service=self._visual_exemplar_resource_review_ingress_service,
                    repository_root=self.paths.state_dir / "guided_teaching_feedback_visual_exemplar_dispatch",
                    now_ms=self._now_ms,
                )
            )
            self._teaching_feedback_strategy_memory_dispatch_service = (
                GuidedTeachingReviewedStrategyMemoryDispatchService(
                    review_service=self._teaching_feedback_candidate_review_service,
                    strategy_memory_snapshot_provider=self._host.strategy_memory_snapshot,
                    strategy_memory_reviewed_episode_admitter=self._host.admit_reviewed_strategy_episode,
                    repository_root=self.paths.state_dir / "guided_teaching_feedback_strategy_memory_dispatch",
                    now_ms=self._now_ms,
                )
            )
            # GTL6 uses the same LearnedBehaviorLibrary authority already owned by
            # the product capability registry.  It adds a source-neutral reviewed
            # ingress only; HD12C remains Human-Demonstration-specific and the
            # derived registry/semantic index remain rebuildable caches.
            self._reviewed_learned_capability_admission_service = (
                ReviewedLearnedCapabilityAdmissionService(
                    library_repository=cognition_capability_registry.library_repository,
                    now_ms=self._now_ms,
                )
            )
            self._verified_gameplay_skill_binding_service = VerifiedGameplaySkillBindingService(
                project_root=project_root,
                repository_root=self.paths.state_dir / "verified_gameplay_skill_binding",
                node_registry=realization_node_registry,
                body_vocabulary_service=self._body_vocabulary_service,
                gameplay_io_profile_service=self._gameplay_io_profile_service,
                request_inbox=self._inbox,
                resident_host=self._host,
                postcondition_verifier=self._teaching_product_postcondition_verifier.verify,
                admission_service=self._reviewed_learned_capability_admission_service,
                now_ms=self._now_ms,
                capability_registry=cognition_capability_registry,
                player1_activity=self._player1_physical_activity_service,
                health_admission=self._device_health_service.new_work_admission,
            )
            self._teaching_feedback_learned_capability_dispatch_service = (
                GuidedTeachingReviewedLearnedCapabilityDispatchService(
                    review_service=self._teaching_feedback_candidate_review_service,
                    recent_feedback=lambda limit: self._teaching_learning_feedback_service.recent(limit=limit),
                    admission_service=self._reviewed_learned_capability_admission_service,
                    feedback_snapshot=lambda feedback_id: self._teaching_learning_feedback_service.snapshot(feedback_id=feedback_id),
                    repository_root=self.paths.state_dir / "guided_teaching_feedback_learned_capability_dispatch",
                    now_ms=self._now_ms,
                )
            )
            self._teaching_feedback_consumer_dispatch_service = (
                GuidedTeachingReviewedConsumerDispatchHubService(
                    review_service=self._teaching_feedback_candidate_review_service,
                    route_services=[
                        self._teaching_feedback_training_dispatch_service,
                        self._teaching_feedback_visual_exemplar_dispatch_service,
                        self._teaching_feedback_strategy_memory_dispatch_service,
                        self._teaching_feedback_learned_capability_dispatch_service,
                    ],
                )
            )
            # Product-owned route status is projected only after both exact reviewed
            # consumer routes exist.  GTL1 remains read-only and never performs
            # review, materialization, or dispatch itself.
            self._teaching_feedback_consumer_projection_service.register_review_adapter_status_provider(
                CONSUMER_TRAINING_WORKBENCH,
                self._teaching_feedback_training_dispatch_service.status,
            )
            self._teaching_feedback_consumer_projection_service.register_review_adapter_status_provider(
                CONSUMER_VISUAL_EXEMPLAR,
                self._teaching_feedback_visual_exemplar_dispatch_service.status,
            )
            self._teaching_feedback_consumer_projection_service.register_review_adapter_status_provider(
                CONSUMER_STRATEGY_MEMORY,
                self._teaching_feedback_strategy_memory_dispatch_service.status,
            )
            self._teaching_feedback_consumer_projection_service.register_review_adapter_status_provider(
                CONSUMER_LEARNED_CAPABILITY,
                self._teaching_feedback_learned_capability_dispatch_service.status,
            )
            ambient_repository = AmbientLearningObservationRepository(
                self.paths.state_dir / "learning_ambient_observation_evidence"
            )
            self._ambient_learning_consolidation_service = ResidentAmbientLearningEvidenceConsolidationService(
                self.paths.state_dir / "ambient_learning_evidence_consolidation",
                ambient_observation_repository_root=ambient_repository.root,
                now_ms=self._now_ms,
                grounding_review_bridge=self._ambient_grounding_review_bridge_service,
            )
            self._ambient_learning_consolidation_service.start()
            self._learning_evidence_projection_service = ResidentLearningEvidenceProjectionOrchestrationService(
                self.paths.state_dir / "learning_evidence_projection",
                visual_artifact_root=human_visual_store.root,
                grounding_review_ingress=self._grounding_review_ingress_service,
                ambient_consolidation_sink=self._ambient_learning_consolidation_service,
                now_ms=self._now_ms,
                activity_ledger_service=self._activity_ledger_service,
            )
            self._learning_evidence_projection_service.start()
            self._learning_orchestration_service = ResidentLearningOrchestrationService(
                learning_session_service=self._learning_session_service,
                human_demonstration_recording=self._human_demonstration_recording,
                ambient_evidence_provider=self._visual_context_service.materialize_cognition_evidence,
                foreground_provider=lambda: self._foreground_context_service.snapshot(refresh=True)
                if self._foreground_context_service is not None else {},
                ambient_repository=ambient_repository,
                now_ms=self._now_ms,
                evidence_projection_sink=self._learning_evidence_projection_service,
            )
            self._learning_orchestration_service.start()
            if (
                self._practice_permission_service is not None
                and self._cognition_semantic_composition_activation is not None
                and self._cognition_semantic_composition_final_admission is not None
                and self._inbox is not None
            ):
                self._practice_session_service = SupervisedAutonomousPracticeSessionService(
                    permission_service=self._practice_permission_service,
                    host=self._host,
                    semantic_activation=self._cognition_semantic_composition_activation,
                    semantic_final_admission=self._cognition_semantic_composition_final_admission,
                    request_inbox=self._inbox,
                    materialization_root=self.paths.practice_session_root,
                    now_ms=self._now_ms,
                    practice_episode_projection=self._practice_episode_service,
                    postcondition_verifier=self._scene_state_postcondition_verifier.verify,
                    strategy_memory_snapshot_provider=getattr(self._host, "strategy_memory_snapshot", None),
                )
            else:
                self._practice_session_service = None

            self._control_server = ResidentLocalControlServer(
                self._host,
                self._inbox,
                state_dir=self.paths.state_dir,
                request_process_stop=self.request_stop,
                started_at_ms=self._started_at_ms,
                now_ms=self._now_ms,
                context_service=self._context_service,
                foreground_context_service=self._foreground_context_service,
                visual_context_service=self._visual_context_service,
                consultation_service=self._consultation_service,
                conversation_activation_service=self._conversation_activation_service,
                cognition_activation_ingress=self._cognition_activation_ingress,
                ra2_observation_activation=self._ra2_observation_activation,
                cognition_candidate_final_admission=self._cognition_candidate_final_admission,
                cognition_semantic_composition_activation=self._cognition_semantic_composition_activation,
                cognition_semantic_composition_final_admission=self._cognition_semantic_composition_final_admission,
                external_integration_host=external_integration_host,
                human_demonstration_recording=self._human_demonstration_recording,
                teaching_session_service=self._teaching_session_service,
                teaching_visual_probe_service=self._teaching_visual_probe_service,
                teaching_failure_inspection_service=self._teaching_failure_inspection_service,
                teaching_correction_verification_service=self._teaching_correction_verification_service,
                teaching_action_service=self._teaching_action_service,
                teaching_learning_feedback_service=self._teaching_learning_feedback_service,
                teaching_feedback_consumer_projection_service=self._teaching_feedback_consumer_projection_service,
                teaching_feedback_candidate_review_service=self._teaching_feedback_candidate_review_service,
                teaching_feedback_consumer_dispatch_service=self._teaching_feedback_consumer_dispatch_service,
                teaching_product_projection_service=self._teaching_product_projection_service,
                teaching_turn_admission_service=self._teaching_turn_admission_service,
                teaching_conversation_mode_service=self._teaching_conversation_mode_service,
                teaching_actuation_context_service=self._teaching_actuation_context_service,
                teaching_turn_dispatch_service=self._teaching_turn_dispatch_service,
                learning_session_service=self._learning_session_service,
                learning_orchestration_service=self._learning_orchestration_service,
                grounding_review_ingress_service=self._grounding_review_ingress_service,
                ambient_grounding_review_bridge_service=self._ambient_grounding_review_bridge_service,
                learning_evidence_projection_service=self._learning_evidence_projection_service,
                ambient_learning_consolidation_service=self._ambient_learning_consolidation_service,
                learned_capability_grounding_verification_service=self._learned_capability_grounding_verification_service,
                learned_capability_admission_installation_service=self._learned_capability_admission_installation_service,
                demonstration_realization_authoring_service=self._demonstration_realization_authoring_service,
                ambient_realization_authoring_service=self._ambient_realization_authoring_service,
                deterministic_body_action_authoring_service=self._deterministic_body_action_authoring_service,
                body_vocabulary_service=self._body_vocabulary_service,
                gameplay_io_profile_service=self._gameplay_io_profile_service,
                verified_gameplay_skill_binding_service=self._verified_gameplay_skill_binding_service,
                demonstration_realization_review_service=self._demonstration_realization_review_service,
                activity_ledger_service=self._activity_ledger_service,
                practice_permission_service=self._practice_permission_service,
                practice_session_service=self._practice_session_service,
                practice_episode_service=self._practice_episode_service,
                practice_learning_feedback_service=self._practice_learning_feedback_service,
                learned_capability_registry_repository=cognition_capability_registry,
                reviewed_learned_capability_admission_service=self._reviewed_learned_capability_admission_service,
                temporal_wake_service=self._temporal_wake_service,
                temporal_wake_reentry_service=self._temporal_wake_reentry_service,
                learned_capability_semantic_index_repository=cognition_semantic_index,
                resident_brain_lifecycle_health_provider=(
                    self._resident_brain_lifecycle.health if self._resident_brain_lifecycle is not None else None
                ),
                resident_brain_interaction_snapshot_provider=(
                    self._resident_brain_lifecycle.interaction_snapshot
                    if self._resident_brain_lifecycle is not None else None
                ),
                resident_brain_proposal_provider=(
                    self._resident_brain_lifecycle.proposal if self._resident_brain_lifecycle is not None else None
                ),
                resident_brain_user_reply_provider=(
                    self._resident_brain_lifecycle.submit_user_reply
                    if self._resident_brain_lifecycle is not None else None
                ),
                resident_brain_memory_review_provider=(
                    self._resident_brain_lifecycle.submit_memory_review
                    if self._resident_brain_lifecycle is not None else None
                ),
                body_proprioception_provider=self.body_proprioception_snapshot,
                device_health_admission_provider=self._device_health_service.new_work_admission,
            )
            self._control_server.start()
            # Start the replaceable Brain only after the normal Resident product
            # composition and local control plane are fully materialized.  The
            # process owns this lifecycle; no validator or desktop shell drives
            # individual Brain turns.
            if self._resident_brain_lifecycle is not None:
                reentry_result: Mapping[str, Any] = {}
                if self._temporal_wake_reentry_service is not None:
                    try:
                        reentry_result = self._temporal_wake_reentry_service.admit_next_pending()
                    except Exception as exc:
                        reentry_result = {
                            "event_present": True,
                            "session_started": False,
                            "blocked": True,
                            "reason": f"WAKE_REENTRY_ADMISSION_ERROR:{type(exc).__name__}:{exc}",
                        }
                # Pending wake intent owns this cognitive startup opportunity.  If it
                # is blocked by fresh revalidation, keep it pending rather than
                # silently launching the unrelated default Brain goal.
                if not bool(reentry_result.get("event_present", False)):
                    self._resident_brain_lifecycle.start()
            self._write_status(state=PROCESS_RUNNING)
            if self._stdout is not None:
                print(
                    json.dumps(
                        {
                            "schema": RESIDENT_PRODUCT_PROCESS_SCHEMA,
                            "ok": True,
                            "state": PROCESS_RUNNING,
                            "process_id": os.getpid(),
                            "state_dir": str(self.paths.state_dir),
                            "host_state": self._host.health().state,
                        },
                        ensure_ascii=False,
                    ),
                    file=self._stdout,
                    flush=True,
                )

            deadline = None
            if lifetime_seconds is not None:
                deadline = time.monotonic() + max(0.0, float(lifetime_seconds))

            while not self._stop_event.wait(self._poll_interval_s):
                self._poll_background_services_once()
                if self._shutdown_requested():
                    self.request_stop(PROCESS_SHUTDOWN_REQUESTED)
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    self.request_stop("bounded_lifetime_complete")
                    break

            auxiliary_closed = False
            self._write_status(state=PROCESS_STOPPING, reason=self._stop_reason)
            self._close_auxiliary_services(
                timeout_s=min(RESIDENT_AUXILIARY_SHUTDOWN_TIMEOUT_S, self._shutdown_timeout_s)
            )
            auxiliary_closed = True
            shutdown = self._host.shutdown(timeout=self._shutdown_timeout_s)
            if not shutdown.stopped or shutdown.reason != HOST_SHUTDOWN_COMPLETE:
                self._write_status(state=PROCESS_STOPPING, reason=PROCESS_SHUTDOWN_TIMEOUT)
                return EXIT_SHUTDOWN_FAILED
            self._write_status(state=PROCESS_STOPPED, reason=self._stop_reason or HOST_SHUTDOWN_COMPLETE)
            return EXIT_OK
        except Exception as exc:
            try:
                if self._host is not None:
                    self._host.shutdown(timeout=self._shutdown_timeout_s)
            except Exception:
                pass
            try:
                self._write_status(
                    state=PROCESS_STOPPED,
                    reason=f"{PROCESS_START_FAILED}: {type(exc).__name__}: {exc}",
                )
            except Exception:
                pass
            return EXIT_START_FAILED
        finally:
            # Final cleanup is intentionally short and idempotent.  Skip
            # repeating auxiliary teardown after the normal shutdown path
            # already closed them, so lock release completes immediately.
            if not locals().get("auxiliary_closed", False):
                self._close_auxiliary_services(timeout_s=0.05)
            self._control_server = None
            self._activity_ledger_service = None
            self._practice_permission_service = None
            self._practice_session_service = None
            self._practice_episode_service = None
            self._conversation_activation_service = None
            self._cognition_semantic_composition_activation = None
            self._cognition_semantic_composition_final_admission = None
            self._consultation_service = None
            self._human_demonstration_recording = None
            self._learning_orchestration_service = None
            self._grounding_review_ingress_service = None
            self._ambient_grounding_review_bridge_service = None
            self._learning_evidence_projection_service = None
            self._ambient_learning_consolidation_service = None
            if self._host is not None:
                try:
                    self._host.configure_learned_capability_verification(ingress=None)
                except Exception:
                    pass
            self._learned_capability_admission_installation_service = None
            self._learned_capability_grounding_verification_service = None
            self._learned_capability_lifecycle_service = None
            self._learning_session_service = None
            self._verified_gameplay_skill_binding_service = None
            self._teaching_product_projection_service = None
            self._teaching_turn_dispatch_service = None
            self._teaching_actuation_context_service = None
            self._teaching_conversation_mode_service = None
            self._teaching_turn_admission_service = None
            self._teaching_learning_feedback_service = None
            self._teaching_action_service = None
            self._teaching_correction_verification_service = None
            self._teaching_failure_inspection_service = None
            self._teaching_visual_probe_service = None
            self._teaching_session_service = None
            self._resident_brain_lifecycle = None
            self._resident_player2_action_handoff = None
            self._resident_player2_live_execution = None
            self._player1_physical_activity_service = None
            self._temporal_wake_service = None
            self._temporal_wake_reentry_service = None
            self._visual_context_service = None
            self._device_health_service = None
            self._foreground_context_service = None
            self._context_service = None
            self._inbox = None
            self._restore_signal_handlers()
            self._lock.release()


    def _admit_newly_due_wake(self) -> None:
        """Running-lifetime counterpart to startup admission, using the same owner.

        Startup recovery is completed by run() before its maintenance loop. A
        busy event stays pending; explicit reassessment must recheck everything.
        This method restores no execution state and owns no retry/scheduler.
        """
        if self._host is not None and self._temporal_wake_reentry_service is not None:
            host = self._host.health()
            if not host.active_run_id and not host.run_thread_alive:
                self._temporal_wake_reentry_service.admit_next_pending()


def request_resident_shutdown(state_dir: str | Path | None = None) -> Path:
    resolved = resolve_resident_state_dir(state_dir)
    paths = ResidentProductProcessPaths.from_state_dir(resolved)
    payload = {
        "schema": "resident_product_shutdown_request_v0_1",
        "contract": RESIDENT_PRODUCT_PROCESS_CONTRACT,
        "requested_at_ms": int(time.time() * 1000),
        "requesting_process_id": int(os.getpid()),
    }
    _atomic_write_json(paths.shutdown_request_path, payload)
    return paths.shutdown_request_path


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Automation Studio Koyori Resident product process")
    parser.add_argument("--state-dir", default=None)
    parser.add_argument(
        "--observation-mode",
        default=OBSERVATION_MODE_DISABLED,
        choices=[OBSERVATION_MODE_DISABLED, OBSERVATION_MODE_ON_DEMAND, OBSERVATION_MODE_LOW_FREQUENCY],
    )
    parser.add_argument("--observation-blueprint", default=None)
    parser.add_argument("--observation-interval-ms", type=int, default=None)
    parser.add_argument("--brain-lifecycle-config", default=None)
    parser.add_argument(
        "--player2-live-input",
        action="store_true",
        help="Grant one explicit Resident process-session permission for learned Player-2 live input.",
    )
    parser.add_argument("--advisor-policy-enabled", action="store_true")
    parser.add_argument("--advisor-provider-id", default="")
    parser.add_argument("--advisor-model-id", default="")
    parser.add_argument("--advisor-timeout-ms", type=int, default=5000)
    parser.add_argument("--advisor-max-consultations", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--higher-model-resolution-enabled", action="store_true")
    parser.add_argument("--higher-model-provider-id", default="")
    parser.add_argument("--higher-model-model-id", default="")
    parser.add_argument(
        "--higher-model-resolution-source",
        choices=(HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER, HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION),
        default=HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER,
    )
    parser.add_argument("--higher-model-external-capability-id", default="")
    parser.add_argument("--higher-model-timeout-ms", type=int, default=30000)
    parser.add_argument("--higher-model-max-attempts", type=int, choices=(1,), default=1)
    parser.add_argument("--poll-ms", type=int, default=250)
    parser.add_argument("--shutdown-timeout-s", type=float, default=5.0)
    parser.add_argument("--lifetime-seconds", type=float, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--request-shutdown", action="store_true")
    parser.add_argument("--wait-running", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--wait-stopped", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--wait-timeout-s", type=float, default=10.0, help=argparse.SUPPRESS)
    return parser


def _safe_print(message: str, *, error: bool = False) -> None:
    stream = sys.stderr if error else sys.stdout
    if stream is not None:
        print(str(message), file=stream, flush=True)


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.wait_running:
        try:
            status = wait_for_resident_running(args.state_dir, timeout_s=args.wait_timeout_s)
        except TimeoutError as exc:
            _safe_print(f"[FAIL] {exc}", error=True)
            return EXIT_WAIT_TIMEOUT
        _safe_print(
            f"[OK] Resident is RUNNING: pid={int(status.get('process_id', 0) or 0)} "
            f"state_dir={status.get('state_dir', '')}"
        )
        return EXIT_OK

    if args.request_shutdown:
        path = request_resident_shutdown(args.state_dir)
        _safe_print(f"[OK] Resident shutdown requested: {path}")
        if args.wait_stopped:
            try:
                status = wait_for_resident_stopped(args.state_dir, timeout_s=args.wait_timeout_s)
            except TimeoutError as exc:
                _safe_print(f"[FAIL] {exc}", error=True)
                return EXIT_WAIT_TIMEOUT
            _safe_print(
                f"[OK] Resident orderly shutdown confirmed: pid={int(status.get('process_id', 0) or 0)}"
            )
        return EXIT_OK

    if args.wait_stopped:
        try:
            status = wait_for_resident_stopped(args.state_dir, timeout_s=args.wait_timeout_s)
        except TimeoutError as exc:
            _safe_print(f"[FAIL] {exc}", error=True)
            return EXIT_WAIT_TIMEOUT
        _safe_print(
            f"[OK] Resident is STOPPED: pid={int(status.get('process_id', 0) or 0)}"
        )
        return EXIT_OK

    try:
        advisor_policy = ResidentAdvisorPolicy(
            enabled=bool(args.advisor_policy_enabled),
            provider_id=str(args.advisor_provider_id or ""),
            model_id=str(args.advisor_model_id or ""),
            timeout_ms=int(args.advisor_timeout_ms),
            max_consultations=int(args.advisor_max_consultations),
        )
        higher_model_resolution_policy = ResidentHigherModelResolutionPolicy(
            enabled=bool(args.higher_model_resolution_enabled),
            provider_id=str(args.higher_model_provider_id or ""),
            model_id=str(args.higher_model_model_id or ""),
            timeout_ms=int(args.higher_model_timeout_ms),
            max_attempts=int(args.higher_model_max_attempts),
            resolution_source=str(args.higher_model_resolution_source or HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER),
            external_capability_id=str(args.higher_model_external_capability_id or ""),
        )
    except ValueError as exc:
        _safe_print(f"[FAIL] {PROCESS_START_FAILED}: {exc}", error=True)
        return EXIT_START_FAILED

    process = ResidentProductProcess(
        state_dir=args.state_dir,
        poll_interval_s=max(0.02, int(args.poll_ms) / 1000.0),
        shutdown_timeout_s=args.shutdown_timeout_s,
    )
    rc = process.run(
        observation_mode=args.observation_mode,
        observation_blueprint=args.observation_blueprint,
        observation_interval_ms=args.observation_interval_ms,
        advisor_policy=advisor_policy,
        higher_model_resolution_policy=higher_model_resolution_policy,
        brain_lifecycle_config=args.brain_lifecycle_config,
        player2_live_input_enabled=bool(args.player2_live_input),
        lifetime_seconds=args.lifetime_seconds,
    )
    if rc == EXIT_ALREADY_RUNNING:
        _safe_print(
            f"[FAIL] {PROCESS_ALREADY_RUNNING}: another Koyori Resident already owns {process.paths.lock_path}",
            error=True,
        )
    elif rc == EXIT_START_FAILED:
        _safe_print(f"[FAIL] {PROCESS_START_FAILED}; see {process.paths.status_path}", error=True)
    elif rc == EXIT_SHUTDOWN_FAILED:
        _safe_print(f"[FAIL] {PROCESS_SHUTDOWN_TIMEOUT}; see {process.paths.status_path}", error=True)
    return int(rc)


if __name__ == "__main__":
    raise SystemExit(main())
