from __future__ import annotations

from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier, read_scene_path
from automation_studio.action_effect_verification import scene_age_evidence
from automation_studio.unified_perception import resident_fact_demand
from automation_studio.background_work_diagnostics import observe_background_work

from dataclasses import dataclass, field, replace
from hashlib import sha256
import os
from pathlib import Path
import sys
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from automation_studio.blueprint_runtime_product import (
    CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY,
)
from automation_studio.activity_ledger import (
    project_observation_event,
    use_observation_writer,
    AUTHORITY_CANONICAL_APPLICATION,
    AUTHORITY_CONTINUITY_METADATA,
    AUTHORITY_READONLY_OBSERVATION,
    EVENT_CANONICAL_RUN_SUBMITTED,
    EVENT_CANONICAL_RUN_TERMINAL,
    EVENT_OBSERVATION_COMMITTED,
    EVENT_POST_OBSERVATION,
    EVENT_UNRESOLVED_WORK_RECORDED,
    EVENT_UNRESOLVED_WORK_TERMINALIZED,
    ActivityLedgerService,
    file_sha256,
    safe_sha256_payload,
    safe_typed_ref,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.behavior_learning import behavior_learning_scope_id
from automation_studio.cognition_candidate_final_admission import (
    CognitionCandidateApplicabilityContext,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    APPLICATION_RUN_BUSY,
    APPLICATION_SAFETY_QUARANTINED,
    COMMAND_CANCEL,
    COMMAND_STOP,
    CanonicalApplicationAdmissionError,
    CanonicalApplicationCommandResult,
    CanonicalApplicationRunOutcome,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
    CanonicalApplicationRunTicket,
    _PreparedObservationAdmission,
)
from automation_studio.product_run_viewmodel import ProductRunViewModel
from automation_studio.authoritative_visual_handoff import (
    AuthoritativeVisualHandoffCoordinator,
)
from automation_studio.authoritative_visual_overlays import (
    project_scene_state_overlays,
)
from automation_studio.authoritative_visual_demand import (
    DEMAND_NOT_PAUSED,
    PERCEPTION_NORMAL,
    PERCEPTION_ON_DEMAND_PAUSED,
    evaluate_resident_perception_pause,
)
from automation_studio.resident_environment_context import (
    ResidentDetachedVisualFrame,
    ResidentEnvironmentContext,
    ResidentEnvironmentSnapshot,
    ResidentObservationResult,
)
from automation_studio.product_window_target_binding import (
    ProductWindowTargetError,
    STATUS_BOUND_RESOLVED,
    ProductWindowTargetAuthority,
    ResolvedRuntimeWindowLease,
    WindowTargetProfile,
)
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
from automation_studio.resident_run_journal import (
    ABORTED_HOST_RESTART,
    HOST_RESTART_INPUT_SAFETY_UNCERTAIN,
    ResidentRunJournalRepository,
    ResidentStartupReconciliation,
    default_resident_run_journal_path,
)
from automation_studio.unresolved_work import (
    NEXT_ACTOR_RESIDENT,
    NEXT_ACTOR_USER,
    PENDING_KIND_OBSERVATION,
    PENDING_KIND_OTHER,
    PENDING_KIND_RETRY_AFTER_FAILURE,
    PENDING_KIND_USER_DECISION,
    RESUME_ROUTE_FRESH_RESIDENT_REQUEST,
    RESUME_ROUTE_USER_DECISION,
    STATUS_RESOLVED,
    UnresolvedWorkError,
    UnresolvedWorkService,
)
from automation_studio.unresolved_work_repository import (
    UnresolvedWorkRepository,
    default_unresolved_work_path,
)

RESIDENT_APPLICATION_HOST_SCHEMA = "resident_application_host_v0_3"
RESIDENT_APPLICATION_HOST_CONTRACT = (
    "thin_long_lived_host_reuses_one_canonical_application_service_with_restart_reconciliation_and_separate_resident_observation_lifetime_v0_3"
)
RESIDENT_APPLICATION_HOST_HEALTH_SCHEMA = "resident_application_host_health_v0_3"
RESIDENT_APPLICATION_HOST_SUBMISSION_SCHEMA = "resident_application_host_submission_v0_3"
RESIDENT_APPLICATION_HOST_SHUTDOWN_SCHEMA = "resident_application_host_shutdown_v0_3"

HOST_STATE_STARTING = "STARTING"
HOST_STATE_IDLE = "IDLE"
HOST_STATE_RUNNING = "RUNNING"
HOST_STATE_STOPPING = "STOPPING"
HOST_STATE_QUARANTINED = "QUARANTINED"
HOST_STATE_SHUTTING_DOWN = "SHUTTING_DOWN"
HOST_STATE_STOPPED = "STOPPED"
RESIDENT_APPLICATION_HOST_STATES = {
    HOST_STATE_STARTING,
    HOST_STATE_IDLE,
    HOST_STATE_RUNNING,
    HOST_STATE_STOPPING,
    HOST_STATE_QUARANTINED,
    HOST_STATE_SHUTTING_DOWN,
    HOST_STATE_STOPPED,
}

HOST_BUSY = "HOST_BUSY"
HOST_QUARANTINED = "HOST_QUARANTINED"
HOST_SHUTTING_DOWN = "HOST_SHUTTING_DOWN"
HOST_STOPPED = "HOST_STOPPED"
HOST_RUN_LAUNCH_FAILED = "HOST_RUN_LAUNCH_FAILED"
HOST_RUN_EXECUTION_EXCEPTION = "HOST_RUN_EXECUTION_EXCEPTION"
HOST_JOURNAL_WRITE_FAILED = "HOST_JOURNAL_WRITE_FAILED"
HOST_SHUTDOWN_COMPLETE = "HOST_SHUTDOWN_COMPLETE"
HOST_SHUTDOWN_TIMEOUT = "HOST_SHUTDOWN_TIMEOUT"
HOST_OBSERVATION_HANDOFF_FAILED = "HOST_OBSERVATION_HANDOFF_FAILED"
HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED = "HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED"
HOST_HD12B_PRE_SCENE_UNAVAILABLE = "HOST_HD12B_PRE_SCENE_UNAVAILABLE"
HOST_HD12B_PRE_SCENE_REQUIREMENT_UNOBSERVED = "HOST_HD12B_PRE_SCENE_REQUIREMENT_UNOBSERVED"

ThreadFactory = Callable[..., threading.Thread]


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _scene_path_lookup(state: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = state
    for segment in [item for item in str(path or "").split(".") if item]:
        if not isinstance(current, Mapping) or segment not in current:
            return False, None
        current = current[segment]
    return True, current


RA2_UNRESOLVED_DISPOSITIONS = frozenset(
    {
        "REQUEST_OBSERVATION",
        "QUERY_CAPABILITY_REGISTRY",
        "REQUEST_MODEL_REASONING",
        "SUSPEND_UNRESOLVED",
        "SUSPENDED",
    }
)


def _cognition_ambiguity_work_id(goal_ref: str, subject_ref: str) -> str:
    """Return one stable CC1 identity for an RA2 ambiguity investigation.

    The identity is deliberately scoped only to the durable investigation
    (goal + subject).  Scene frames, CognitiveState, model advice, and any live
    runtime/observation handles are not part of restart identity.
    """

    goal = _stable_text(goal_ref)
    subject = _stable_text(subject_ref)
    digest = sha256(f"{goal}\n{subject}".encode("utf-8")).hexdigest()[:32]
    return f"unresolved.cognition-ambiguity.{digest}"


def _cognition_recovery_work_id(source_run_id: str, intent_candidate_id: str) -> str:
    """Return a deterministic CC1 identity for one proposal-only RA1 recovery item.

    The id is continuity metadata only.  It is not an activation token and cannot
    restore a process-local cognition candidate after restart.
    """

    source = _stable_text(source_run_id)
    candidate = _stable_text(intent_candidate_id)
    digest = sha256(f"{source}\n{candidate}".encode("utf-8")).hexdigest()[:32]
    return f"unresolved.cognition-recovery.{digest}"


def _project_applicability_context(
    source_blueprint_path: str | Path,
    *,
    source_run_id: str,
    source_kind: str,
) -> CognitionCandidateApplicabilityContext | None:
    """Project trusted applicability facts from one product-owned Saved Blueprint.

    The caller supplies only a path already owned by the Resident host lifecycle.
    No cognition/control payload participates in deriving goal/environment/scope.
    """

    path = Path(source_blueprint_path).expanduser().resolve(strict=False)
    if not path.is_file():
        return None
    try:
        project = load_blueprint_v2(path)
    except Exception:
        return None
    meta = dict(getattr(project, "meta", {}) or {})

    goal_id = ""
    environment_contract_id = ""
    declared_learning_scope_id = ""

    reuse = meta.get("behavior_reuse")
    if isinstance(reuse, Mapping):
        goal_id = _stable_text(reuse.get("goal_id"))
        environment_contract_id = _stable_text(reuse.get("environment_contract_id"))
        declared_learning_scope_id = _stable_text(reuse.get("learning_scope_id"))

    if not goal_id or not environment_contract_id:
        admission = meta.get("cognition_candidate_admission")
        if isinstance(admission, Mapping):
            goal_id = goal_id or _stable_text(admission.get("goal_ref"))
            environment_contract_id = environment_contract_id or _stable_text(
                admission.get("environment_contract_id")
            )
            declared_learning_scope_id = declared_learning_scope_id or _stable_text(
                admission.get("learning_scope_id")
            )

    if not goal_id:
        draft = meta.get("self_authoring_draft")
        if isinstance(draft, Mapping):
            goal_id = _stable_text(draft.get("goal_id"))

    if not environment_contract_id:
        environment = meta.get("self_authoring_environment_contract")
        if isinstance(environment, Mapping):
            environment_contract_id = _stable_text(environment.get("contract_id"))

    if not goal_id or not environment_contract_id:
        return None
    try:
        derived_learning_scope_id = behavior_learning_scope_id(
            goal_id,
            environment_contract_id,
        )
    except Exception:
        return None
    if declared_learning_scope_id and declared_learning_scope_id != derived_learning_scope_id:
        return None
    return CognitionCandidateApplicabilityContext(
        goal_id=goal_id,
        environment_contract_id=environment_contract_id,
        learning_scope_id=derived_learning_scope_id,
        source_run_id=_stable_text(source_run_id),
        source_blueprint_path=str(path),
        source_kind=_stable_text(source_kind) or "resident_product_context",
    )


def _project_environment_contract_id(
    source_blueprint_path: str | Path,
    *,
    window_target_snapshot: Mapping[str, Any] | None = None,
) -> str:
    """Project the product-owned applicability environment for one observation source.

    Stronger explicit Saved Blueprint identities remain authoritative.  A generic
    read-only observation may opt into ProductWindowTarget-profile identity through
    an explicit metadata marker.  That fallback is derived only from the current
    BOUND_RESOLVED product target and never from a title/HWND supplied by a caller.
    """

    path = Path(source_blueprint_path).expanduser().resolve(strict=False)
    if not path.is_file():
        return ""
    try:
        project = load_blueprint_v2(path)
    except Exception:
        return ""
    meta = dict(getattr(project, "meta", {}) or {})
    environment = meta.get("self_authoring_environment_contract")
    if isinstance(environment, Mapping):
        contract_id = _stable_text(environment.get("contract_id"))
        if contract_id:
            return contract_id
    reuse = meta.get("behavior_reuse")
    if isinstance(reuse, Mapping):
        contract_id = _stable_text(reuse.get("environment_contract_id"))
        if contract_id:
            return contract_id
    admission = meta.get("cognition_candidate_admission")
    if isinstance(admission, Mapping):
        contract_id = _stable_text(admission.get("environment_contract_id"))
        if contract_id:
            return contract_id

    # A read-only observation source commonly has no execution/draft metadata. Its
    # ObserverProfile scope is nevertheless the exact product-owned environment
    # contract used by perception and applicability. Accept only one unambiguous id.
    observer_environment_ids: set[str] = set()
    for resource in list(getattr(project, "resources", []) or []):
        if _stable_text(getattr(resource, "resource_type", "")) != "observer_profile":
            continue
        value = getattr(resource, "value", None)
        if not isinstance(value, Mapping):
            continue
        scope = value.get("scope")
        if not isinstance(scope, Mapping):
            continue
        contract_id = _stable_text(scope.get("environment_contract_id"))
        if contract_id:
            observer_environment_ids.add(contract_id)
    if len(observer_environment_ids) == 1:
        return next(iter(observer_environment_ids))
    if len(observer_environment_ids) > 1:
        return ""

    # V4.494: generic ProductWindowTarget observation templates may explicitly
    # declare that their environment identity is the durable target profile id.
    # This is opt-in Saved Blueprint metadata; merely binding a window does not
    # rewrite or reinterpret arbitrary observation Blueprints.
    target_environment = meta.get("product_window_target_environment")
    if not isinstance(target_environment, Mapping):
        return ""
    if _stable_text(target_environment.get("schema")) != (
        "product_window_target_environment_identity_v0_1"
    ):
        return ""
    if _stable_text(target_environment.get("target_role")) != "primary":
        return ""
    if _stable_text(target_environment.get("identity_basis")) != "active_profile_id":
        return ""

    snapshot = dict(window_target_snapshot or {})
    if _stable_text(snapshot.get("status")) != STATUS_BOUND_RESOLVED:
        return ""
    profile_id = _stable_text(snapshot.get("active_profile_id"))
    if not profile_id:
        return ""
    digest = sha256(
        f"product_window_target_environment_v0_1\nprimary\n{profile_id}".encode(
            "utf-8"
        )
    ).hexdigest()[:32]
    return f"environment.product_window_target_profile.{digest}"


@dataclass(frozen=True)
class ResidentHostSubmission:
    schema: str
    contract: str
    accepted: bool
    run_id: str
    host_state: str
    reason: str
    submitted_at_ms: int
    process_id: int
    canonical_error_code: str = ""
    host_epoch: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "accepted": bool(self.accepted),
            "run_id": str(self.run_id),
            "host_state": str(self.host_state),
            "reason": str(self.reason),
            "submitted_at_ms": int(self.submitted_at_ms),
            "process_id": int(self.process_id),
            "canonical_error_code": str(self.canonical_error_code),
            "host_epoch": str(self.host_epoch),
        }


@dataclass(frozen=True)
class ResidentHostShutdownResult:
    schema: str
    contract: str
    stopped: bool
    host_state: str
    reason: str
    active_run_id: str
    process_id: int
    host_epoch: str = ""
    durable_shutdown_confirmed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "stopped": bool(self.stopped),
            "host_state": str(self.host_state),
            "reason": str(self.reason),
            "active_run_id": str(self.active_run_id),
            "process_id": int(self.process_id),
            "host_epoch": str(self.host_epoch),
            "durable_shutdown_confirmed": bool(self.durable_shutdown_confirmed),
        }


@dataclass(frozen=True)
class ResidentHostHealth:
    schema: str
    contract: str
    host_id: str
    process_id: int
    state: str
    accepting_submissions: bool
    active_run_id: str
    run_thread_alive: bool
    canonical_safety: Mapping[str, Any] = field(default_factory=dict)
    last_terminal_run_id: str = ""
    last_terminal_reason: str = ""
    last_error: str = ""
    canonical_application_service_reused: bool = True
    host_direct_input_enabled: bool = False
    host_runtime_plan_generation_enabled: bool = False
    request_queue_enabled: bool = False
    crash_restart_reconciliation_enabled: bool = False
    resident_observation_enabled: bool = False
    resident_observation: Mapping[str, Any] = field(default_factory=dict)
    window_target_binding_enabled: bool = False
    window_target_binding: Mapping[str, Any] = field(default_factory=dict)
    host_epoch: str = ""
    durable_journal_enabled: bool = False
    durable_journal_path: str = ""
    startup_reconciliation: Mapping[str, Any] = field(default_factory=dict)
    interrupted_runner_resume_enabled: bool = False
    durable_input_ownership_enabled: bool = False
    durable_authorization_enabled: bool = False
    durable_framelease_enabled: bool = False
    child_process_containment_enabled: bool = False
    child_process_containment_platform_supported: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "host_id": str(self.host_id),
            "process_id": int(self.process_id),
            "state": str(self.state),
            "accepting_submissions": bool(self.accepting_submissions),
            "active_run_id": str(self.active_run_id),
            "run_thread_alive": bool(self.run_thread_alive),
            "canonical_safety": dict(self.canonical_safety or {}),
            "last_terminal_run_id": str(self.last_terminal_run_id),
            "last_terminal_reason": str(self.last_terminal_reason),
            "last_error": str(self.last_error),
            "canonical_application_service_reused": bool(
                self.canonical_application_service_reused
            ),
            "host_direct_input_enabled": bool(self.host_direct_input_enabled),
            "host_runtime_plan_generation_enabled": bool(
                self.host_runtime_plan_generation_enabled
            ),
            "request_queue_enabled": bool(self.request_queue_enabled),
            "crash_restart_reconciliation_enabled": bool(
                self.crash_restart_reconciliation_enabled
            ),
            "resident_observation_enabled": bool(self.resident_observation_enabled),
            "resident_observation": dict(self.resident_observation or {}),
            "window_target_binding_enabled": bool(self.window_target_binding_enabled),
            "window_target_binding": dict(self.window_target_binding or {}),
            "host_epoch": str(self.host_epoch),
            "durable_journal_enabled": bool(self.durable_journal_enabled),
            "durable_journal_path": str(self.durable_journal_path),
            "startup_reconciliation": dict(self.startup_reconciliation or {}),
            "interrupted_runner_resume_enabled": bool(self.interrupted_runner_resume_enabled),
            "durable_input_ownership_enabled": bool(self.durable_input_ownership_enabled),
            "durable_authorization_enabled": bool(self.durable_authorization_enabled),
            "durable_framelease_enabled": bool(self.durable_framelease_enabled),
            "child_process_containment_enabled": bool(self.child_process_containment_enabled),
            "child_process_containment_platform_supported": bool(
                self.child_process_containment_platform_supported
            ),
        }


class ResidentApplicationHost:
    """Thin long-lived host around exactly one canonical application service.

    Phase 15C adds durable *application-lifetime* facts only: host epoch, a
    run journal, restart reconciliation, and startup safety quarantine. S2 adds
    detached step/receipt history, not execution state. Historical source/frame
    identities are evidence only, never live window/capture handles. The journal
    never restores Runner state, InputOwnership, authorization, FrameLease,
    Controller/Executor instances, or mutable RuntimePlan state. Interrupted execution is terminalized as
    ``ABORTED_HOST_RESTART`` and is never resumed.
    """

    def __init__(
        self,
        *,
        application_service: CanonicalApplicationRunService | None = None,
        thread_factory: ThreadFactory = threading.Thread,
        process_id: int | None = None,
        now_ms: Callable[[], int] | None = None,
        journal_path: str | Path | None = None,
        environment_context: ResidentEnvironmentContext | None = None,
        unresolved_work_path: str | Path | None = None,
        window_target_authority: ProductWindowTargetAuthority | None = None,
        window_target_profile_path: str | Path | None = None,
        strategy_memory_repository: Any | None = None,
        behavior_learning_repository: Any | None = None,
        goal_model_provider_host: Any | None = None,
        process_admission: Any | None = None,
        activity_ledger_service: ActivityLedgerService | None = None,
        authoritative_visual_handoff: AuthoritativeVisualHandoffCoordinator | None = None,
        visual_monotonic_ms: Callable[[], int] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._window_target_authority = window_target_authority or ProductWindowTargetAuthority(
            repository=WindowTargetProfileRepository(window_target_profile_path)
            if window_target_profile_path is not None
            else None
        )
        self._authoritative_visual_handoff = (
            authoritative_visual_handoff
            or AuthoritativeVisualHandoffCoordinator()
        )
        self._application_service = application_service or CanonicalApplicationRunService(
            window_target_lease_provider=self._window_target_authority.resolve_role_lease,
            window_target_lease_validator=self._window_target_authority.validate_runtime_lease,
            strategy_memory_repository=strategy_memory_repository,
            behavior_learning_repository=behavior_learning_repository,
            goal_model_provider_host=goal_model_provider_host,
            process_admission=process_admission,
            capture_diagnostics_observer_factory=(
                self._authoritative_visual_handoff.capture_diagnostics_observer_for_run
            ),
            frame_data_plane_publisher_factory=(
                self._authoritative_visual_handoff.frame_data_plane_publisher_for_run
            ),
            scene_state_projection_observer_factory=(
                self._authoritative_visual_handoff.scene_state_projection_observer_for_run
            ),
        )
        attach_capture_projection = getattr(
            self._application_service,
            "set_capture_diagnostics_observer_factory",
            None,
        )
        if callable(attach_capture_projection):
            attach_capture_projection(
                self._authoritative_visual_handoff.capture_diagnostics_observer_for_run
            )
        attach_frame_data_plane = getattr(
            self._application_service,
            "set_frame_data_plane_publisher_factory",
            None,
        )
        if callable(attach_frame_data_plane):
            attach_frame_data_plane(
                self._authoritative_visual_handoff.frame_data_plane_publisher_for_run
            )
        attach_scene_projection = getattr(
            self._application_service,
            "set_scene_state_projection_observer_factory",
            None,
        )
        if callable(attach_scene_projection):
            attach_scene_projection(
                self._authoritative_visual_handoff.scene_state_projection_observer_for_run
            )
        self._thread_factory = thread_factory
        self._process_id = int(os.getpid() if process_id is None else process_id)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._visual_monotonic_ms = visual_monotonic_ms or (
            lambda: int(time.monotonic() * 1000)
        )
        self._activity_ledger_service = activity_ledger_service
        self._host_id = uuid.uuid4().hex
        self._host_epoch = uuid.uuid4().hex
        self._state = HOST_STATE_STARTING
        self._accepting_submissions = True
        self._active_run_id = ""
        self._active_source_blueprint_path = ""
        self._run_thread: threading.Thread | None = None
        self._last_terminal_run_id = ""
        self._last_terminal_source_blueprint_path = ""
        self._last_terminal_reason = ""
        # Process-local product-owned semantic Goal context used by SA1/SA2.
        # It is deliberately non-durable: a Resident restart requires a fresh Goal.
        # The context carries no Runner/RuntimePlan/Input/Capture authority.
        self._current_cognition_goal_context: CognitionCandidateApplicabilityContext | None = None
        self._last_error = ""
        self._continuity_generation = 0
        self._last_continuity_break_reason = ""
        self._last_continuity_break_at_ms = 0
        self._continuity_interactive_available = True
        self._visual_perception_pause_restore: dict[str, Any] = {}
        self._visual_perception_pause_started_at_ms = 0
        self._environment_context = environment_context or ResidentEnvironmentContext(
            window_target_lease_provider=self._window_target_authority.resolve_role_lease,
            window_target_lease_validator=self._window_target_authority.validate_runtime_lease,
            window_target_snapshot_provider=self._window_target_authority.snapshot,
            visual_projection_observer=(
                self._authoritative_visual_handoff.publish_resident_scene_state
            ),
            visual_frame_publisher_factory=(
                self._authoritative_visual_handoff.frame_data_plane_publisher_for_resident_session
            ),
            now_ms=self._now_ms,
        )
        attach_resident_projection = getattr(
            self._environment_context,
            "set_visual_projection_observer",
            None,
        )
        if callable(attach_resident_projection):
            attach_resident_projection(
                self._authoritative_visual_handoff.publish_resident_scene_state
            )
        attach_resident_frame_plane = getattr(
            self._environment_context,
            "set_visual_frame_publisher_factory",
            None,
        )
        if callable(attach_resident_frame_plane):
            attach_resident_frame_plane(
                self._authoritative_visual_handoff.frame_data_plane_publisher_for_resident_session
            )
        # Optional product-owned cognition ingress.  It is attached by the Resident
        # product composition layer after read-only visual/context services exist.
        # The host never gains cognition execution authority; it only forwards
        # finalized evidence after the canonical terminal cleanup boundary.
        self._cognition_activation_ingress: Any | None = None
        self._cognition_failure_evidence_provider: Callable[[], Mapping[str, Any]] | None = None
        # Optional HD12B read-only learning verification observer.  It may observe
        # fresh pre/post SceneState around a *normal* canonical Resident run, but it
        # cannot submit work, construct RuntimePlan, invoke Runner, or own input/capture.
        self._learned_capability_verification_ingress: Any | None = None
        resolved_journal_path = journal_path if journal_path is not None else default_resident_run_journal_path()
        self._journal = (
            ResidentRunJournalRepository(resolved_journal_path)
            if resolved_journal_path is not None
            else None
        )
        self._startup_reconciliation = ResidentStartupReconciliation()
        resolved_unresolved_work_path = (
            unresolved_work_path if unresolved_work_path is not None else default_unresolved_work_path()
        )
        self._unresolved_work_service = UnresolvedWorkService(
            UnresolvedWorkRepository(resolved_unresolved_work_path),
            now_ms=self._now_ms,
        )
        self._unresolved_work_startup_error = ""
        try:
            self._startup_unresolved_work_snapshot = self._unresolved_work_service.startup_discover()
        except Exception as exc:
            # Cognitive-continuity corruption fails closed for continuity itself
            # without inventing or resuming work and without taking execution
            # authority away from the canonical application service.
            self._startup_unresolved_work_snapshot = None
            self._unresolved_work_startup_error = (
                f"UNRESOLVED_WORK_STARTUP_DISCOVERY_FAILED:{type(exc).__name__}:{exc}"
            )
        if self._journal is not None:
            self._startup_reconciliation = self._journal.begin_host_epoch(
                host_epoch=self._host_epoch,
                host_id=self._host_id,
                process_id=self._process_id,
                started_at_ms=int(self._now_ms()),
            )
            if self._startup_reconciliation.safety_blocked:
                journal_safety = dict(self._journal.safety_snapshot().get("safety", {}) or {})
                blocked_run_id = str(
                    self._startup_reconciliation.recovered_run_id
                    or journal_safety.get("run_id", "")
                    or ""
                )
                self._application_service.quarantine_application(
                    reason=(
                        self._startup_reconciliation.safety_reason
                        or str(journal_safety.get("reason", "") or "")
                        or HOST_RESTART_INPUT_SAFETY_UNCERTAIN
                    ),
                    run_id=blocked_run_id,
                    cleanup_receipt={
                        "source": "resident_startup_reconciliation",
                        "terminal_reason": (
                            self._startup_reconciliation.recovered_terminal_reason
                            or str(journal_safety.get("terminal_reason", "") or "")
                        ),
                        "input_safety_uncertain": bool(
                            self._startup_reconciliation.input_safety_uncertain
                            or journal_safety.get("input_safety_uncertain", False)
                        ),
                        "previous_host_epoch": str(
                            journal_safety.get("host_epoch")
                            or self._startup_reconciliation.previous_host_epoch
                            or ""
                        ),
                        "previous_host_pid": int(journal_safety.get("previous_host_pid", 0) or 0),
                        "previous_host_started_at_ms": int(
                            journal_safety.get("previous_host_started_at_ms", 0) or 0
                        ),
                        "terminal_input_release_confirmed": bool(
                            journal_safety.get("terminal_input_release_confirmed", False)
                        ),
                        "runtime_resume_attempted": False,
                    },
                )
            if self._startup_reconciliation.recovered_run_id:
                self._activity_append(
                    event_key=(
                        f"canonical-run-terminal:{self._startup_reconciliation.recovered_run_id}:"
                        f"{self._startup_reconciliation.recovered_terminal_reason or ABORTED_HOST_RESTART}"
                    ),
                    event_type=EVENT_CANONICAL_RUN_TERMINAL,
                    subject_ref=safe_typed_ref("run", self._startup_reconciliation.recovered_run_id),
                    parent_refs=(safe_typed_ref("host-epoch", self._host_epoch),),
                    source_refs=(),
                    outcome=self._startup_reconciliation.recovered_terminal_reason or ABORTED_HOST_RESTART,
                    authority_class=AUTHORITY_CONTINUITY_METADATA,
                )
        self._refresh_operational_state_locked()
        self._persist_host_state_required()

    def preflight_saved_blueprint(self, project_path: str, *, execution_mode: str = "dry_run") -> dict[str, Any]:
        """Read-only application facade; never submit, reserve, arm or execute."""
        from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
        return self._application_service.preflight(CanonicalApplicationRunRequest(
            project_path=project_path, execution_mode=execution_mode))

    @observe_background_work("execution_prepare.host.activity_append")
    def _activity_append(self, **kwargs: Any) -> dict[str, Any]:
        service = self._activity_ledger_service
        if service is None:
            return {"ok": False, "reason": "ACTIVITY_LEDGER_NOT_CONFIGURED"}
        return service.append_best_effort(**kwargs)

    def _activity_project_observation(
        self,
        observed: ResidentObservationResult,
        *,
        observation_kind: str,
    ) -> None:
        """Project one existing observation without gaining observation authority."""

        try:
            if not observed.ok or not isinstance(observed.scene_state, Mapping) or not observed.scene_state:
                return
            scene_hash = safe_sha256_payload(dict(observed.scene_state))
            session_id = _stable_text(observed.observation_session_id) or "unknown-session"
            observed_at_ms = int(observed.observed_at_ms)
            source_refs: list[str] = []
            if _stable_text(observed.source_blueprint_path):
                blueprint_ref, _ = self._activity_blueprint_ref(observed.source_blueprint_path)
                source_refs.append(blueprint_ref)
            project_observation_event(
                self._activity_append,
                event_key=f"observation:{session_id}:{observed_at_ms}:{scene_hash}:{observation_kind}",
                event_type=EVENT_OBSERVATION_COMMITTED,
                subject_ref=safe_typed_ref("observation", f"{session_id}:{observed_at_ms}"),
                subject_hash=scene_hash,
                parent_refs=(safe_typed_ref("observation-session", session_id),),
                source_refs=tuple(source_refs),
                outcome=_stable_text(observed.effective_mode) or "OBSERVED",
                authority_class=AUTHORITY_READONLY_OBSERVATION,
                committed_at_ms=observed_at_ms,
            )
        except Exception:
            # Ledger argument construction is projection-only and must never
            # alter the already-produced observation result.
            return

    @staticmethod
    def _activity_blueprint_ref(path: str | Path) -> tuple[str, str]:
        source_path = str(path or "")
        try:
            digest = file_sha256(source_path)
        except Exception:
            digest = safe_sha256_payload({"source_blueprint_path": source_path})
        return safe_typed_ref("blueprint", digest), digest

    def _canonical_safety(self) -> dict[str, Any]:
        return dict(self._application_service.application_safety_snapshot() or {})

    def _refresh_operational_state_locked(self) -> dict[str, Any]:
        safety = self._canonical_safety()
        if self._state in {HOST_STATE_SHUTTING_DOWN, HOST_STATE_STOPPED}:
            return safety
        if bool(safety.get("quarantined", False)):
            self._state = HOST_STATE_QUARANTINED
            return safety
        if self._active_run_id:
            if self._state != HOST_STATE_STOPPING:
                self._state = HOST_STATE_RUNNING
            return safety
        self._state = HOST_STATE_IDLE
        return safety

    def _persist_host_state_required(self, *, shutdown_confirmed: bool | None = None) -> None:
        if self._journal is None:
            return
        self._journal.mark_host_state(
            host_epoch=self._host_epoch,
            state=self._state,
            updated_at_ms=int(self._now_ms()),
            shutdown_confirmed=shutdown_confirmed,
            include_snapshot=False,
        )

    def _quarantine_for_journal_failure(self, run_id: str, exc: Exception) -> None:
        self._last_error = f"{HOST_JOURNAL_WRITE_FAILED}: {type(exc).__name__}: {exc}"
        try:
            self._application_service.quarantine_application(
                reason=HOST_JOURNAL_WRITE_FAILED,
                run_id=str(run_id or ""),
                cleanup_receipt={
                    "source": "resident_run_journal",
                    "journal_write_failed": True,
                },
            )
        except Exception:
            pass
        self._state = HOST_STATE_QUARANTINED
        self._accepting_submissions = False

    @staticmethod
    def _ticket_may_have_real_input(ticket: CanonicalApplicationRunTicket) -> bool:
        return ticket.request.normalized_mode() in {
            APPLICATION_MODE_APPROVED_REAL_INPUT,
            APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        }

    def _submission_result(
        self,
        *,
        accepted: bool,
        run_id: str = "",
        reason: str = "",
        canonical_error_code: str = "",
    ) -> ResidentHostSubmission:
        return ResidentHostSubmission(
            schema=RESIDENT_APPLICATION_HOST_SUBMISSION_SCHEMA,
            contract=RESIDENT_APPLICATION_HOST_CONTRACT,
            accepted=bool(accepted),
            run_id=str(run_id),
            host_state=str(self._state),
            reason=str(reason),
            submitted_at_ms=int(self._now_ms()),
            process_id=self._process_id,
            canonical_error_code=str(canonical_error_code),
            host_epoch=self._host_epoch,
        )

    def configure_cognition_activation(
        self,
        *,
        ingress: Any | None,
        failure_evidence_provider: Callable[[], Mapping[str, Any]] | None = None,
    ) -> None:
        """Attach the proposal-only cognition ingress owned by the Resident product.

        This is composition wiring only.  The ingress may consume finalized evidence
        synchronously, but it cannot submit an Arbiter candidate, create RuntimePlan,
        invoke Runner/Controller, own Capture, or obtain InputOwnership.
        """

        if ingress is not None and not hasattr(ingress, "consume_finalized_failure"):
            raise ValueError("COGNITION_ACTIVATION_INGRESS_INVALID")
        if failure_evidence_provider is not None and not callable(failure_evidence_provider):
            raise ValueError("COGNITION_FAILURE_EVIDENCE_PROVIDER_INVALID")
        with self._lock:
            self._cognition_activation_ingress = ingress
            self._cognition_failure_evidence_provider = failure_evidence_provider

    def configure_learned_capability_verification(self, *, ingress: Any | None) -> None:
        """Attach the proposal/evidence-only HD12B verification observer.

        The observer is not an execution path.  It is consulted only for explicitly
        armed exact Saved Blueprint paths and receives detached fresh SceneState plus
        the already-final canonical receipt after the existing unique Runner finishes.
        """

        if ingress is not None:
            required = (
                "wants_canonical_run",
                "canonical_run_observation_requirements",
                "begin_canonical_run",
                "has_pending_canonical_run",
                "complete_canonical_run",
                "abandon_canonical_run",
            )
            if any(not callable(getattr(ingress, name, None)) for name in required):
                raise ValueError("HD12B_LEARNED_CAPABILITY_VERIFICATION_INGRESS_INVALID")
        with self._lock:
            self._learned_capability_verification_ingress = ingress

    @observe_background_work("execution_prepare.host.verification_arm_check")
    def _prepare_learned_capability_verification(
        self, ticket: CanonicalApplicationRunTicket
    ) -> dict[str, Any]:
        """Prepare one explicitly armed verification run before executable handoff.

        Normal unarmed canonical runs remain unaffected.  Once the durable HD12B
        service positively identifies an active verification arm, the Resident host
        owns a fail-closed semantic-observation admission gate: the currently
        configured normal Saved Blueprint observation source must *declare* every
        required semantic path and the fresh pre-run SceneState must actually contain
        those paths.  Learning still cannot choose Capture, run a model, dispatch
        input, or invoke Runner.
        """

        with self._lock:
            ingress = self._learned_capability_verification_ingress
        if ingress is None:
            return {"armed": False, "prepared": False, "reason": "HD12B_INGRESS_UNCONFIGURED"}
        try:
            if not bool(ingress.wants_canonical_run(ticket.source_blueprint_path)):
                return {"armed": False, "prepared": False, "reason": "HD12B_RUN_NOT_ARMED"}
        except Exception:
            # A verification observer that cannot positively establish an active arm
            # is not allowed to take execution authority away from a normal run.
            return {"armed": False, "prepared": False, "reason": "HD12B_ARM_STATUS_UNAVAILABLE"}

        try:
            requirements = ingress.canonical_run_observation_requirements(
                ticket.source_blueprint_path
            )
        except Exception as exc:
            return {
                "armed": True,
                "prepared": False,
                "reason": f"{HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED}:requirements:{type(exc).__name__}:{exc}",
            }
        if not isinstance(requirements, Mapping) or requirements.get("armed") is not True:
            return {
                "armed": True,
                "prepared": False,
                "reason": f"{HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED}:requirements_contract_invalid",
            }
        required_paths = sorted(
            {str(item).strip() for item in list(requirements.get("required_scene_paths", []) or []) if str(item).strip()}
        )
        require_fresh = requirements.get("require_fresh") is True

        source_contract = self._environment_context.configured_semantic_observation_contract()
        if source_contract.get("ok") is not True:
            return {
                "armed": True,
                "prepared": False,
                "reason": (
                    f"{HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED}:"
                    f"source:{source_contract.get('reason','')}"
                ),
                "requirements": dict(requirements),
                "observation_source_contract": dict(source_contract),
            }
        declared_paths = {
            str(item).strip()
            for item in list(source_contract.get("declared_semantic_scene_paths", []) or [])
            if str(item).strip()
        }
        missing_declared = [item for item in required_paths if item not in declared_paths]
        if missing_declared:
            return {
                "armed": True,
                "prepared": False,
                "reason": (
                    f"{HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED}:"
                    + ",".join(missing_declared)
                ),
                "requirements": dict(requirements),
                "observation_source_contract": dict(source_contract),
                "missing_declared_scene_paths": missing_declared,
            }

        observed = self._environment_context.observe_fresh_once()
        if not observed.ok or not isinstance(observed.scene_state, Mapping) or not observed.scene_state:
            return {
                "armed": True,
                "prepared": False,
                "reason": f"{HOST_HD12B_PRE_SCENE_UNAVAILABLE}:{getattr(observed, 'reason', '')}",
                "requirements": dict(requirements),
                "observation_source_contract": dict(source_contract),
            }
        scene = dict(observed.scene_state)
        missing_observed = [item for item in required_paths if not _scene_path_lookup(scene, item)[0]]
        if missing_observed:
            return {
                "armed": True,
                "prepared": False,
                "reason": f"{HOST_HD12B_PRE_SCENE_REQUIREMENT_UNOBSERVED}:" + ",".join(missing_observed),
                "requirements": dict(requirements),
                "observation_source_contract": dict(source_contract),
                "missing_observed_scene_paths": missing_observed,
            }
        if require_fresh and scene.get("fresh") is not True:
            return {
                "armed": True,
                "prepared": False,
                "reason": f"{HOST_HD12B_PRE_SCENE_REQUIREMENT_UNOBSERVED}:fresh",
                "requirements": dict(requirements),
                "observation_source_contract": dict(source_contract),
                "missing_observed_scene_paths": ["fresh"],
            }

        try:
            result = ingress.begin_canonical_run(
                run_id=ticket.run_id,
                source_blueprint_path=ticket.source_blueprint_path,
                pre_scene_state=scene,
                before_observation_context=SceneStatePostconditionVerifier.observation_context(self),
            )
        except Exception as exc:
            return {
                "armed": True,
                "prepared": False,
                "reason": f"HD12B_BEGIN_CANONICAL_RUN_FAILED:{type(exc).__name__}:{exc}",
                "requirements": dict(requirements),
                "observation_source_contract": dict(source_contract),
            }
        accepted = bool(isinstance(result, Mapping) and result.get("accepted") is True)
        return {
            "armed": True,
            "prepared": accepted,
            "reason": "HD12B_PREPARED" if accepted else "HD12B_BEGIN_CANONICAL_RUN_REJECTED",
            "requirements": dict(requirements),
            "observation_source_contract": dict(source_contract),
        }

    def _abandon_learned_capability_verification(self, run_id: str, reason: str) -> None:
        with self._lock:
            ingress = self._learned_capability_verification_ingress
        if ingress is None:
            return
        try:
            if ingress.has_pending_canonical_run(run_id):
                ingress.abandon_canonical_run(run_id=run_id, reason=reason)
        except Exception:
            pass

    def _complete_learned_capability_verification(
        self,
        *,
        ticket: CanonicalApplicationRunTicket,
        outcome: CanonicalApplicationRunOutcome | None,
    ) -> None:
        with self._lock:
            ingress = self._learned_capability_verification_ingress
        if ingress is None:
            return
        try:
            if not ingress.has_pending_canonical_run(ticket.run_id):
                return
            if outcome is None or outcome.receipt.ok is not True:
                ingress.abandon_canonical_run(
                    run_id=ticket.run_id, reason="HD12B_CANONICAL_RUN_NOT_SUCCESSFUL"
                )
                return
            observed = self._environment_context.observe_fresh_once()
            if not observed.ok or not isinstance(observed.scene_state, Mapping) or not observed.scene_state:
                ingress.abandon_canonical_run(
                    run_id=ticket.run_id,
                    reason=f"HD12B_POST_SCENE_UNAVAILABLE:{getattr(observed, 'reason', '')}",
                )
                return
            scene_hash = safe_sha256_payload(dict(observed.scene_state))
            self._activity_append(
                event_key=f"post-observation:{ticket.run_id}:{scene_hash}",
                event_type=EVENT_POST_OBSERVATION,
                subject_ref=safe_typed_ref("run", ticket.run_id),
                subject_hash=scene_hash,
                parent_refs=(safe_typed_ref("run", ticket.run_id),),
                source_refs=(safe_typed_ref("scene-state", scene_hash),),
                outcome="OBSERVED",
                authority_class=AUTHORITY_READONLY_OBSERVATION,
            )
            ingress.complete_canonical_run(
                run_id=ticket.run_id,
                source_blueprint_path=ticket.source_blueprint_path,
                canonical_receipt=outcome.receipt.to_dict(),
                application_run_owner=self,
                post_scene_state=dict(observed.scene_state),
                after_observation_context=SceneStatePostconditionVerifier.observation_context(self),
            )
        except Exception:
            # As with RA1 projection, learning evidence cannot rewrite canonical
            # terminal truth or quarantine an otherwise safe Resident.
            self._abandon_learned_capability_verification(
                ticket.run_id, "HD12B_VERIFICATION_OBSERVER_EXCEPTION"
            )

    def strategy_memory_snapshot(self) -> dict[str, Any]:
        """Return the canonical application's detached read-only Strategy snapshot."""

        return dict(self._application_service.strategy_memory_diagnostics() or {})

    def strategy_memory_context_snapshot(self) -> dict[str, Any]:
        """Return the canonical Strategy Memory snapshot used only for read-only cognition."""

        return dict(self._application_service.strategy_memory_context_snapshot() or {})

    def admit_reviewed_strategy_episode(
        self,
        admission: Mapping[str, Any],
        *,
        expected_revision: int,
        review_owner: Any = None,
    ) -> dict[str, Any]:
        """Delegate one reviewed source-neutral Strategy episode to canonical host memory."""

        return dict(
            self._application_service.admit_reviewed_strategy_episode(
                admission,
                expected_revision=expected_revision,
                review_owner=review_owner,
            )
            or {}
        )

    def _activate_finalized_failure_cognition(
        self,
        *,
        ticket: CanonicalApplicationRunTicket,
        outcome: CanonicalApplicationRunOutcome | None,
    ) -> None:
        """Forward one finalized canonical failure to RA1 after safe task cleanup.

        This helper is deliberately best-effort and non-authoritative: cognition failure
        cannot change the canonical Result/Receipt or Resident safety state.
        """

        if outcome is None or outcome.receipt.ok is not False or outcome.receipt.runner_started is not True:
            return
        # RA1 only consumes runner failures. A planned cancellation needs no failure capture.
        if outcome.receipt.run_state == "cancelled":
            return
        with self._lock:
            ingress = self._cognition_activation_ingress
            provider = self._cognition_failure_evidence_provider
        if ingress is None or provider is None:
            return
        evidence_bundle = provider()
        if not isinstance(evidence_bundle, Mapping) or evidence_bundle.get("ok") is not True:
            return
        scene_state = evidence_bundle.get("scene_state")
        artifacts = evidence_bundle.get("artifacts")
        if not isinstance(scene_state, Mapping) or not isinstance(artifacts, (list, tuple)) or not artifacts:
            return
        activation_result = ingress.consume_finalized_failure(
            source_blueprint_path=ticket.source_blueprint_path,
            receipt=outcome.receipt.to_dict(),
            run_trace=outcome.run_trace,
            result_summary=outcome.view_model.result_summary,
            scene_state=scene_state,
            visual_artifacts=artifacts,
        )
        # CC1 is the durable unfinished-work authority.  If RA1 produced an
        # alternate recovery proposal, record only restart-safe metadata here.
        # The process-local candidate itself is deliberately NOT persisted or
        # restored; restart requires a fresh explicit continuation decision.
        try:
            self._record_ra1_recovery_unresolved_work(
                ticket=ticket,
                activation_result=activation_result,
            )
        except Exception:
            # Continuity bookkeeping is non-authoritative and must never rewrite
            # canonical terminal state or keep the Resident Host busy.
            pass

    def _record_ra1_recovery_unresolved_work(
        self,
        *,
        ticket: CanonicalApplicationRunTicket,
        activation_result: Any,
    ) -> str:
        """Persist CC1 metadata for one RA1 recovery proposal, never the candidate.

        This is deliberately product/Resident-owned durable bookkeeping.  It stores
        no Runner/RuntimePlan/Input/Capture state and no activation token.  A restart
        can discover that recovery work remains, but cannot replay or execute the old
        cognition candidate.
        """

        if activation_result is None or not hasattr(activation_result, "to_dict"):
            return ""
        payload = dict(activation_result.to_dict() or {})
        if payload.get("activation_kind") != "RA1_VERIFIED_EXECUTION_FAILURE":
            return ""
        if payload.get("activated") is not True or payload.get("ok") is not True:
            return ""
        ra1 = dict(payload.get("ra1_result") or {})
        candidate = dict(ra1.get("alternate_intent_candidate") or {})
        failure = dict(ra1.get("failure_evidence") or {})
        candidate_id = _stable_text(candidate.get("intent_candidate_id"))
        source_run_id = _stable_text(failure.get("run_id")) or _stable_text(ticket.run_id)
        goal_ref = _stable_text(failure.get("goal_ref"))
        if not candidate_id or not source_run_id or not goal_ref:
            return ""

        work_id = _cognition_recovery_work_id(source_run_id, candidate_id)
        # Idempotent within the durable authority: duplicate observation of the same
        # proposal must not create a second unresolved item.
        snapshot = self._unresolved_work_service.snapshot_unresolved()
        if any(item.work_id == work_id for item in snapshot.records):
            return work_id

        evidence_refs = tuple(
            _stable_text(item)
            for item in list(failure.get("evidence_refs") or [])
            if _stable_text(item)
        )
        goal_sha256 = "sha256:" + sha256(goal_ref.encode("utf-8")).hexdigest()
        try:
            self._unresolved_work_service.create_unresolved(
                work_id=work_id,
                root_request_id=f"canonical-run:{source_run_id}",
                goal_ref=goal_ref,
                goal_sha256=goal_sha256,
                current_stage="RA1_RECOVERY_REQUIRES_EXPLICIT_FRESH_CONTINUATION",
                reason="VERIFIED_FAILURE_HAS_ALTERNATE_RECOVERY_PROPOSAL",
                pending_kind=PENDING_KIND_RETRY_AFTER_FAILURE,
                required_next_actor=NEXT_ACTOR_USER,
                allowed_resume_route=RESUME_ROUTE_USER_DECISION,
                evidence_refs=evidence_refs,
            )
        except UnresolvedWorkError as exc:
            if "UNRESOLVED_WORK_ID_ALREADY_EXISTS" not in str(exc):
                raise
        self._activity_append(
            event_key=f"unresolved-work-recorded:{work_id}",
            event_type=EVENT_UNRESOLVED_WORK_RECORDED,
            subject_ref=safe_typed_ref("work", work_id),
            parent_refs=(safe_typed_ref("run", source_run_id), safe_typed_ref("goal", goal_ref)),
            source_refs=tuple(safe_typed_ref("evidence", ref) for ref in evidence_refs),
            outcome="UNRESOLVED",
            authority_class=AUTHORITY_CONTINUITY_METADATA,
        )
        return work_id

    def record_cognition_ambiguity_unresolved_work(
        self,
        activation_result: Any,
    ) -> dict[str, Any]:
        """Reconcile one product RA2 result with CC1 restart-safe metadata.

        Only typed/hash-like continuity facts are retained.  The process-local
        CognitiveState, SceneState, model advice body, observation/capture state,
        RuntimePlan, Runner, and input authority are never serialized here.

        A resolved ``NO_ACTION`` result terminalizes an existing item for the same
        goal/subject.  Unresolved RA2 dispositions create or CAS-update exactly one
        durable investigation item.  Nothing is resumed automatically.
        """

        if isinstance(activation_result, Mapping):
            payload = dict(activation_result)
        else:
            to_dict = getattr(activation_result, "to_dict", None)
            payload = dict(to_dict() or {}) if callable(to_dict) else {}
        if _stable_text(payload.get("activation_kind")) != "RA2_SCENE_AMBIGUITY":
            return {
                "recorded": False,
                "terminalized": False,
                "reason": "RA2_UNRESOLVED_WORK_NOT_RA2",
                "execution_authority": False,
                "automatic_resume": False,
            }

        ra2_raw = payload.get("ra2_result")
        ra2 = dict(ra2_raw) if isinstance(ra2_raw, Mapping) else {}
        evidence_raw = ra2.get("ambiguity_evidence")
        evidence = dict(evidence_raw) if isinstance(evidence_raw, Mapping) else {}
        final_state_raw = ra2.get("final_state")
        final_state = dict(final_state_raw) if isinstance(final_state_raw, Mapping) else {}

        goal_ref = _stable_text(evidence.get("goal_ref")) or _stable_text(final_state.get("goal_ref"))
        subject_ref = _stable_text(evidence.get("subject_ref"))
        disposition = _stable_text(ra2.get("disposition"))
        if not goal_ref or not subject_ref or not disposition:
            return {
                "recorded": False,
                "terminalized": False,
                "reason": "RA2_UNRESOLVED_WORK_IDENTITY_UNAVAILABLE",
                "execution_authority": False,
                "automatic_resume": False,
            }

        work_id = _cognition_ambiguity_work_id(goal_ref, subject_ref)
        snapshot = self._unresolved_work_service.snapshot_unresolved()
        existing = next((item for item in snapshot.records if item.work_id == work_id), None)

        if disposition == "NO_ACTION":
            if existing is None:
                return {
                    "work_id": work_id,
                    "recorded": False,
                    "terminalized": False,
                    "reason": "RA2_AMBIGUITY_ALREADY_RESOLVED",
                    "execution_authority": False,
                    "automatic_resume": False,
                }
            terminal = self._unresolved_work_service.mark_terminal(
                work_id,
                terminal_state=STATUS_RESOLVED,
                expected_record_revision=existing.record_revision,
                reason="RA2_FRESH_REASSESSMENT_RESOLVED",
            )
            self._activity_append(
                event_key=f"unresolved-work-terminalized:{work_id}:{terminal.record_revision}",
                event_type=EVENT_UNRESOLVED_WORK_TERMINALIZED,
                subject_ref=safe_typed_ref("work", work_id),
                subject_revision=str(terminal.record_revision),
                parent_refs=(safe_typed_ref("goal", goal_ref), safe_typed_ref("subject", subject_ref)),
                source_refs=(),
                outcome="RESOLVED",
                authority_class=AUTHORITY_CONTINUITY_METADATA,
            )
            return {
                "work_id": work_id,
                "recorded": False,
                "terminalized": True,
                "record_revision": int(terminal.record_revision),
                "reason": terminal.reason,
                "execution_authority": False,
                "automatic_resume": False,
            }

        if disposition not in RA2_UNRESOLVED_DISPOSITIONS:
            return {
                "work_id": work_id,
                "recorded": False,
                "terminalized": False,
                "reason": f"RA2_DISPOSITION_NOT_DURABLE_UNRESOLVED:{disposition}",
                "execution_authority": False,
                "automatic_resume": False,
            }

        if disposition == "REQUEST_OBSERVATION":
            current_stage = "RA2_AMBIGUITY_REQUIRES_FRESH_OBSERVATION"
            pending_kind = PENDING_KIND_OBSERVATION
            next_actor = NEXT_ACTOR_RESIDENT
            resume_route = RESUME_ROUTE_FRESH_RESIDENT_REQUEST
        elif disposition in {"SUSPEND_UNRESOLVED", "SUSPENDED"}:
            current_stage = "RA2_AMBIGUITY_SUSPENDED_REQUIRES_EXPLICIT_DECISION"
            pending_kind = PENDING_KIND_USER_DECISION
            next_actor = NEXT_ACTOR_USER
            resume_route = RESUME_ROUTE_USER_DECISION
        elif disposition == "REQUEST_MODEL_REASONING":
            current_stage = "RA2_AMBIGUITY_REQUIRES_FRESH_REASSESSMENT_AFTER_MODEL_ADVICE"
            pending_kind = PENDING_KIND_OTHER
            next_actor = NEXT_ACTOR_RESIDENT
            resume_route = RESUME_ROUTE_FRESH_RESIDENT_REQUEST
        else:
            current_stage = "RA2_AMBIGUITY_REQUIRES_FRESH_REASSESSMENT_AFTER_REGISTRY_QUERY"
            pending_kind = PENDING_KIND_OTHER
            next_actor = NEXT_ACTOR_RESIDENT
            resume_route = RESUME_ROUTE_FRESH_RESIDENT_REQUEST

        refs: list[str] = []
        def add_ref(value: Any) -> None:
            text = _stable_text(value)
            if text and text not in refs:
                refs.append(text)

        add_ref(payload.get("source_ref"))
        add_ref(evidence.get("scene_ref"))
        for item in list(evidence.get("conflict_refs") or []):
            add_ref(item)
        for item in list(evidence.get("source_evidence_refs") or []):
            add_ref(item)
        add_ref(ra2.get("observation_request_ref"))
        add_ref(ra2.get("registry_result_ref"))
        add_ref(ra2.get("suspension_ref"))
        advice_raw = ra2.get("reasoning_advice")
        if isinstance(advice_raw, Mapping):
            add_ref(advice_raw.get("result_ref"))
        integration_raw = ra2.get("reasoning_advice_integration")
        if isinstance(integration_raw, Mapping):
            add_ref(integration_raw.get("advice_result_ref"))

        root_request_id = _stable_text(final_state.get("root_request_id")) or f"ra2.product:{goal_ref}:{subject_ref}"
        goal_sha256 = "sha256:" + sha256(goal_ref.encode("utf-8")).hexdigest()
        reason = _stable_text(ra2.get("terminal_reason")) or _stable_text(payload.get("reason")) or disposition

        if existing is None:
            record = self._unresolved_work_service.create_unresolved(
                work_id=work_id,
                root_request_id=root_request_id,
                goal_ref=goal_ref,
                goal_sha256=goal_sha256,
                current_stage=current_stage,
                reason=reason,
                pending_kind=pending_kind,
                required_next_actor=next_actor,
                allowed_resume_route=resume_route,
                evidence_refs=tuple(refs),
            )
            action = "CREATED"
        else:
            record = self._unresolved_work_service.update_unresolved(
                work_id,
                current_stage=current_stage,
                reason=reason,
                pending_kind=pending_kind,
                required_next_actor=next_actor,
                allowed_resume_route=resume_route,
                evidence_refs=tuple(refs),
                expected_record_revision=existing.record_revision,
            )
            action = "UPDATED"
        self._activity_append(
            event_key=f"unresolved-work-recorded:{work_id}:{record.record_revision}",
            event_type=EVENT_UNRESOLVED_WORK_RECORDED,
            subject_ref=safe_typed_ref("work", work_id),
            subject_revision=str(record.record_revision),
            parent_refs=(safe_typed_ref("goal", goal_ref), safe_typed_ref("subject", subject_ref)),
            source_refs=tuple(safe_typed_ref("evidence", ref) for ref in refs),
            outcome=disposition,
            authority_class=AUTHORITY_CONTINUITY_METADATA,
        )
        return {
            "work_id": work_id,
            "recorded": True,
            "terminalized": False,
            "record_revision": int(record.record_revision),
            "action": action,
            "pending_kind": record.pending_kind,
            "required_next_actor": record.required_next_actor,
            "allowed_resume_route": record.allowed_resume_route,
            "reason": record.reason,
            "execution_authority": False,
            "automatic_resume": False,
            "cognitive_state_persisted": False,
            "scene_state_persisted": False,
            "reasoning_advice_body_persisted": False,
        }

    def unresolved_work_snapshot(self) -> dict[str, Any]:
        """Return the current read-only CC1 unresolved-work projection."""

        payload = self._unresolved_work_service.snapshot_unresolved().to_dict()
        payload["available"] = True
        payload["error"] = ""
        return payload

    def resolve_cognition_recovery_unresolved_work(
        self,
        *,
        source_run_id: str,
        intent_candidate_id: str,
    ) -> dict[str, Any]:
        """Terminalize one exact CC1 recovery item after accepted explicit submission.

        This method does not submit, retry, restore, or execute anything.  It is called
        only after the existing ResidentRequestInbox has accepted a freshly revalidated
        candidate activation.
        """

        work_id = _cognition_recovery_work_id(source_run_id, intent_candidate_id)
        snapshot = self._unresolved_work_service.snapshot_unresolved()
        target = next((item for item in snapshot.records if item.work_id == work_id), None)
        if target is None:
            return {
                "work_id": work_id,
                "terminalized": False,
                "reason": "COGNITION_RECOVERY_UNRESOLVED_WORK_NOT_FOUND",
                "execution_authority": False,
                "automatic_resume": False,
            }
        terminal = self._unresolved_work_service.mark_terminal(
            work_id,
            terminal_state=STATUS_RESOLVED,
            expected_record_revision=target.record_revision,
            reason="COGNITION_RECOVERY_PRODUCT_SUBMISSION_ACCEPTED",
        )
        return {
            "work_id": work_id,
            "terminalized": True,
            "record_revision": int(terminal.record_revision),
            "terminal_state": terminal.terminal_state,
            "reason": terminal.reason,
            "execution_authority": False,
            "automatic_resume": False,
        }

    def invalidate_runtime_continuity(
        self,
        *,
        reason: str,
        interactive_available: bool,
    ) -> dict[str, Any]:
        """Invalidate all ephemeral body truth after lock/unlock/suspend/resume.

        This uses only existing owners: canonical run control, WindowTarget,
        ResidentEnvironmentContext and the authoritative visual handoff.  Durable
        project/skill/memory/permission policy is preserved, while any active run is
        cancelled and cannot be resumed as an old execution.
        """

        normalized_reason = str(reason or "resident_runtime_continuity_invalidated")
        now = int(self._now_ms())
        with self._lock:
            self._continuity_generation += 1
            generation = int(self._continuity_generation)
            self._last_continuity_break_reason = normalized_reason
            self._last_continuity_break_at_ms = now
            self._continuity_interactive_available = bool(interactive_available)
            active_run_id = str(self._active_run_id or "")

        cancel_requested = False
        cancel_accepted = False
        cancel_reason = ""
        if active_run_id:
            cancel_requested = True
            try:
                result = self.command(
                    active_run_id,
                    COMMAND_CANCEL,
                    reason=f"runtime continuity invalidated: {normalized_reason}",
                )
                cancel_accepted = bool(getattr(result, "accepted", False))
                cancel_reason = str(getattr(result, "reason", "") or "")
            except Exception as exc:
                cancel_reason = f"{type(exc).__name__}:{exc}"

        try:
            self._authoritative_visual_handoff.release_resident(
                reason=normalized_reason,
                suspend=True,
            )
        except Exception:
            pass

        # WindowTarget continuity changes first.  On unlock/resume this clears
        # the resolution block before a LOW_FREQUENCY observation owner may
        # rematerialize a fresh session; on lock it blocks any new lease before
        # observation teardown starts.
        target_result: dict[str, Any] = {}
        try:
            target_result = self._window_target_authority.invalidate_runtime_continuity(
                reason=normalized_reason,
                block_resolution=not bool(interactive_available),
            ).to_dict()
        except Exception as exc:
            target_result = {
                "status": "ERROR",
                "reason": f"{type(exc).__name__}:{exc}",
            }

        environment_result: dict[str, Any] = {}
        try:
            environment_result = self._environment_context.invalidate_runtime_continuity(
                reason=normalized_reason,
                continuity_available=bool(interactive_available),
            ).to_dict()
        except Exception as exc:
            environment_result = {
                "ok": False,
                "reason": f"{type(exc).__name__}:{exc}",
            }

        if bool(interactive_available):
            try:
                self._authoritative_visual_handoff.resume_resident_projection()
            except Exception:
                pass

        return {
            "schema": "resident_runtime_continuity_invalidation_v0_1",
            "continuity_generation": generation,
            "reason": normalized_reason,
            "invalidated_at_ms": now,
            "interactive_available": bool(interactive_available),
            "active_run_id": active_run_id,
            "cancel_requested": cancel_requested,
            "cancel_accepted": cancel_accepted,
            "cancel_reason": cancel_reason,
            "target": target_result,
            "environment": environment_result,
            "old_run_resumed": False,
            "old_runtime_plan_restored": False,
            "old_input_ownership_restored": False,
            "old_framelease_restored": False,
            "old_window_lease_reused": False,
            "old_scene_state_reused": False,
            "old_authorization_reused": False,
            "fresh_target_resolution_required": True,
            "fresh_evidence_required": True,
            "fresh_execution_authorization_required": True,
            "execution_authority": False,
        }

    def resolve_window_target_lease(self, role: str) -> ResolvedRuntimeWindowLease:
        """Resolve one exact Resident-owned runtime lease for a normal product client."""

        return self._window_target_authority.resolve_role_lease(str(role or ""))

    def validate_window_target_lease(self, lease: ResolvedRuntimeWindowLease) -> Any:
        """Validate one exact lease against the Resident-owned target authority."""

        return self._window_target_authority.validate_runtime_lease(lease)

    def window_target_snapshot(self) -> dict[str, Any]:
        """Return the product-owned external-window target identity state.

        This surface is read-only with respect to execution: the authority owns no
        Runner, RuntimePlan, Capture, Input, Learning, or process-launch capability.
        """

        lease = self._window_target_authority.current_lease()
        if lease is not None:
            try:
                self._window_target_authority.validate_runtime_lease(lease, refresh_on_failure=False)
            except ProductWindowTargetError:
                # Only the existing owner may revoke stale target truth. A status
                # read never re-resolves another HWND or resurrects an old lease.
                pass
        # Identify the process that produced this exact control snapshot, rather
        # than borrowing a PID from a separately cached health/status response.
        return {**self._window_target_authority.snapshot().to_dict(), "resident_pid": os.getpid()}

    def window_target_profiles(self) -> list[dict[str, Any]]:
        return self._window_target_authority.list_profiles()

    def window_target_candidates(self, *, limit: int = 128) -> dict[str, Any]:
        windows = self._window_target_authority.list_candidate_windows(limit=limit)
        return {"windows": windows, "count": len(windows), "ephemeral_handles": True,
            "binding_created": False, "input_authority": False}

    def register_window_target_profile(
        self, value: WindowTargetProfile | Mapping[str, Any]
    ) -> dict[str, Any]:
        before = self._window_target_authority.snapshot()
        profile = self._window_target_authority.register_profile(value)
        after = self._window_target_authority.snapshot()
        if (before.binding_generation, before.window_generation) != (after.binding_generation, after.window_generation):
            self._authoritative_visual_handoff.release_resident(
                reason="window_target_profile_revision_changed",
                suspend=True,
            )
            self._environment_context.notify_window_target_binding_changed(
                reason="window_target_profile_revision_changed"
            )
            self._authoritative_visual_handoff.resume_resident_projection()
        return profile.to_dict()

    def bind_window_target_profile(self, profile_id: str) -> dict[str, Any]:
        snapshot = self._window_target_authority.bind_profile(profile_id)
        self._authoritative_visual_handoff.release_resident(
            reason="window_target_binding_generation_changed",
            suspend=True,
        )
        self._environment_context.notify_window_target_binding_changed(
            reason="window_target_binding_generation_changed"
        )
        self._authoritative_visual_handoff.resume_resident_projection()
        return self.window_target_snapshot()

    def bind_window_target_window(
        self,
        window_info: Any,
        *,
        profile_id: str,
        display_name: str = "",
    ) -> dict[str, Any]:
        snapshot = self._window_target_authority.bind_selected_window(
            window_info,
            profile_id=profile_id,
            display_name=display_name,
        )
        self._authoritative_visual_handoff.release_resident(
            reason="window_target_binding_generation_changed",
            suspend=True,
        )
        self._environment_context.notify_window_target_binding_changed(
            reason="window_target_binding_generation_changed"
        )
        self._authoritative_visual_handoff.resume_resident_projection()
        return self.window_target_snapshot()

    def bind_window_target_hwnd(
        self,
        hwnd: int,
        *,
        profile_id: str = "",
        display_name: str = "",
    ) -> dict[str, Any]:
        """Bind one user-selected live window without giving Qt target authority."""

        snapshot = self._window_target_authority.bind_selected_hwnd(
            int(hwnd),
            profile_id=profile_id,
            display_name=display_name,
        )
        self._authoritative_visual_handoff.release_resident(
            reason="window_target_binding_generation_changed",
            suspend=True,
        )
        self._environment_context.notify_window_target_binding_changed(
            reason="window_target_binding_generation_changed"
        )
        self._authoritative_visual_handoff.resume_resident_projection()
        return self.window_target_snapshot()

    def reresolve_window_target(self, *, reason: str = "explicit_reresolve") -> dict[str, Any]:
        before = self._window_target_authority.snapshot()
        snapshot = self._window_target_authority.resolve_active(reason=reason)
        if (before.binding_generation, before.window_generation, before.status) != (
            snapshot.binding_generation, snapshot.window_generation, snapshot.status
        ):
            self._authoritative_visual_handoff.release_resident(
                reason="window_target_resolution_generation_changed",
                suspend=True,
            )
            self._environment_context.notify_window_target_binding_changed(
                reason="window_target_resolution_generation_changed"
            )
            self._authoritative_visual_handoff.resume_resident_projection()
        return self.window_target_snapshot()

    def unbind_window_target(self, *, reason: str = "explicit_unbind") -> dict[str, Any]:
        snapshot = self._window_target_authority.unbind(reason=reason)
        self._authoritative_visual_handoff.release_resident(
            reason="window_target_binding_generation_changed",
            suspend=True,
        )
        self._environment_context.notify_window_target_binding_changed(
            reason="window_target_binding_generation_changed"
        )
        self._authoritative_visual_handoff.resume_resident_projection()
        return self.window_target_snapshot()

    def configure_environment_observation(
        self,
        *,
        mode: str,
        source_blueprint_path: str | Path | None = None,
        low_frequency_interval_ms: int | None = None,
        observation_layer_paths: Sequence[str | Path] | None = None,
        expected_configuration_revision: int | None = None,
        require_idle: bool = False,
    ) -> ResidentEnvironmentSnapshot:
        if require_idle:
            with self._lock:
                if self._active_run_id:
                    raise RuntimeError("OBSERVATION_CONFIGURATION_ACTIVE_TASK")
        if expected_configuration_revision is not None:
            current = self._environment_context.snapshot(synchronize_lineage=False)
            if current.configuration_revision != expected_configuration_revision:
                raise RuntimeError("OBSERVATION_CONFIGURATION_CHANGED")
        # An explicit observation configuration supersedes any previous
        # visual-demand pause restore point. Product-owned pause/resume methods
        # re-establish that point only after their own transition succeeds.
        with self._lock:
            self._visual_perception_pause_restore = {}
            self._visual_perception_pause_started_at_ms = 0
        # A configured source/mode transition invalidates the previously
        # projected Resident frame before the environment context may
        # materialize a replacement observation lifetime.
        self._authoritative_visual_handoff.release_resident(
            reason="resident_observation_reconfigured",
            suspend=True,
        )
        guards = {}
        if expected_configuration_revision is not None:
            guards["expected_configuration_revision"] = expected_configuration_revision
        if require_idle:
            guards["require_idle"] = True
        try:
            snapshot = self._environment_context.configure(
                mode=mode,
                source_blueprint_path=source_blueprint_path,
                low_frequency_interval_ms=low_frequency_interval_ms,
                observation_layer_paths=observation_layer_paths,
                **guards,
            )
        finally:
            self._authoritative_visual_handoff.resume_resident_projection()
        return snapshot

    def open_selected_task_agenda(self, *, state_dir, identity, practice_service, registry):
        """Reopen only the active Home selection. IPC supplies identities, never a path or plan."""
        from automation_studio.koyori_project_home import KoyoriProjectHomeStore
        from automation_studio.project_task_agenda import ProjectTaskAgenda
        from automation_studio.project_task_plan import ProjectTaskPlanService, TaskPlanError

        store = KoyoriProjectHomeStore(state_dir)

        def active_manifest():
            home = store.load()
            entry = next((e for e in home.entries if e.project_id == home.active_project_id), None)
            if entry is None or entry.project_id != identity["project_id"]:
                raise TaskPlanError("B2_ACTIVE_PROJECT_REQUIRED")
            return entry.manifest_path

        manifest = active_manifest()
        plans = ProjectTaskPlanService(manifest)

        def selected():
            return plans.selected() if active_manifest() == manifest else None

        agenda = ProjectTaskAgenda(plans, selected_plan_supplier=selected,
            observation_supplier=lambda: self.observe_environment_fresh_once().to_dict(),
            application_service=self, host=self, practice_session_service=practice_service,
            registry_repository=registry)
        if (agenda.definition["project_id"] != identity["project_id"]
                or agenda.definition["plan_id"] != identity["plan_id"]
                or agenda.definition["content_hash"] != identity["plan_content_hash"]):
            raise TaskPlanError("B2_PLAN_SELECTION_OR_REVISION_CHANGED_RELOAD_REQUIRED")
        agenda._current()
        return agenda

    def observe_environment_once(self) -> ResidentObservationResult:
        observed = self._environment_context.observe_once()
        self._activity_project_observation(observed, observation_kind="bounded_once")
        return observed

    def observe_environment_fresh_once(self) -> ResidentObservationResult:
        """Request one fresh SceneState from the existing Resident observation authority.

        This is a bounded read-only application capability.  It does not create a
        second Runner or transfer capture/FrameLease ownership to callers.
        """

        demand = resident_fact_demand.get()
        # Each new sample retires an observer or drops an unavailable candidate
        # premise. Goal and action-effect paths remain mandatory.
        # Reacquire the entire scene. Never carry values across frames.
        while True:
            if demand:
                demand.selected.clear()
                demand.alternatives.clear()
                demand.error = ""
            observed = self._environment_context.observe_fresh_once()
            self._activity_project_observation(observed, observation_kind="fresh_once")
            if not demand:
                return observed
            scene = observed.scene_state if observed.ok else {}
            if scene and not scene_age_evidence(scene, now_monotonic=time.monotonic())["is_current"]:
                scene = {}
            missing = {p for p in demand.paths | demand.candidates
                       if p not in demand.selected or read_scene_path(scene, p)[1] is None}
            if not missing:
                return observed
            switch = missing & demand.alternatives
            exhausted = (missing - switch) & demand.candidates
            if exhausted:
                demand.unavailable.update((p, demand.selected.get(p, "")) for p in exhausted)
                demand.candidates.difference_update(exhausted)
                if scene and missing == exhausted:
                    return observed
            if (scene and (missing - switch) & demand.paths) or (not switch and not exhausted):
                demand.error = demand.help_required(missing)
            else:
                demand.error = demand.stop_reason()
            if demand.error:
                return replace(observed, ok=False, reason=demand.error, scene_state={})
            demand.excluded.update(demand.selected[p] for p in switch)

    def _complete_prepared_observation(self, ticket: CanonicalApplicationRunTicket,
                                      admission: _PreparedObservationAdmission) -> None:
        # Only the original Observation Owner produces this pre-action scene.
        # Compilation/preparation has created neither a capture nor input run.
        self._application_service._assert_prepared_baseline_current(ticket)
        scene = admission.acquire(ticket.run_id)
        self._application_service._pin_prepared_verification_baseline(ticket, scene)
        self.enter_active_task_observation_handoff(ticket.run_id)
        self._application_service._assert_resident_ready_for_request(ticket.request)
        # Closing the old observer also consumes TTL. It cannot latch admission.
        admission.validate()
        self._application_service._assert_prepared_baseline_current(ticket)

    @observe_background_work("execution_prepare.host.observation_handoff")
    def enter_active_task_observation_handoff(
        self,
        run_id: str = "",
    ) -> ResidentEnvironmentSnapshot:
        """Quiesce Resident capture, then mint canonical active-run visual authority."""

        snapshot = self._environment_context.enter_active_task()
        if str(run_id or ""):
            self._authoritative_visual_handoff.handoff_to_active_run(
                str(run_id or "")
            )
        return snapshot

    def exit_active_task_observation_handoff(
        self,
        run_id: str = "",
    ) -> ResidentEnvironmentSnapshot:
        """Release active-run visual authority before Resident capture may restart."""

        requested_run_id = str(run_id or "")
        handoff = self._authoritative_visual_handoff.snapshot()
        current_run_id = str(handoff.get("active_run_id", "") or "")
        if current_run_id:
            self._authoritative_visual_handoff.complete_active_run(
                requested_run_id or current_run_id,
                reason="canonical_terminal_before_resident_reentry",
                allow_resident_reentry=False,
            )
        self._authoritative_visual_handoff.resume_resident_projection()
        return self._environment_context.exit_active_task()

    def authoritative_visual_demand_snapshot(self) -> dict[str, Any]:
        """Read product-owned visual demand / Resident perception pause state."""

        environment = self._environment_context.snapshot().to_dict()
        with self._lock:
            active_run_id = str(self._active_run_id or "")
            restore = dict(self._visual_perception_pause_restore)
            started_at_ms = int(self._visual_perception_pause_started_at_ms)
        return {
            "schema": "authoritative_visual_demand_snapshot_v0_1",
            "continuous_visual": self._environment_context.continuous_visual_snapshot(),
            "perception_state": (
                PERCEPTION_ON_DEMAND_PAUSED if restore else PERCEPTION_NORMAL
            ),
            "perception_pause_active": bool(restore),
            "perception_pause_started_at_ms": started_at_ms,
            "restore": restore,
            "active_run_id": active_run_id,
            "environment": environment,
            "canonical_run_mutated": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "scheduler_authority": False,
        }

    def pause_resident_perception_for_visual_demand(self) -> dict[str, Any]:
        """Downshift idle Resident LOW_FREQUENCY perception to ON_DEMAND.

        A canonical active task is never paused by this surface. The request
        fails closed while a run owns perception.
        """

        # Hold the host lifecycle lock across admission + mode transition so
        # a canonical submission cannot begin between the active-run check and
        # the Resident observation downshift.
        with self._lock:
            environment_before = self._environment_context.snapshot().to_dict()
            active_run_id = str(self._active_run_id or "")
            already_paused = bool(self._visual_perception_pause_restore)
            decision = evaluate_resident_perception_pause(
                environment_before,
                active_run_id=active_run_id,
                already_paused=already_paused,
            )
            payload = decision.to_dict()
            if not decision.accepted or not decision.mutation_required:
                payload["demand"] = self.authoritative_visual_demand_snapshot()
                return payload

            restore = {
                "configured_mode": decision.previous_configured_mode,
                "source_blueprint_path": decision.source_blueprint_path,
                "low_frequency_interval_ms": int(decision.low_frequency_interval_ms),
                "observation_layer_paths": list(
                    environment_before.get("observation_layer_paths", []) or []
                ),
            }
            snapshot = self.configure_environment_observation(
                mode=decision.requested_mode,
                source_blueprint_path=decision.source_blueprint_path,
                low_frequency_interval_ms=decision.low_frequency_interval_ms,
                observation_layer_paths=list(
                    environment_before.get("observation_layer_paths", []) or []
                ),
            )
            self._visual_perception_pause_restore = restore
            self._visual_perception_pause_started_at_ms = int(self._now_ms())
            payload["environment_after"] = snapshot.to_dict()
            payload["demand"] = self.authoritative_visual_demand_snapshot()
            return payload

    def resume_resident_perception_for_visual_demand(self) -> dict[str, Any]:
        """Restore the exact pre-pause Resident observation configuration."""

        with self._lock:
            active_run_id = str(self._active_run_id or "")
            restore = dict(self._visual_perception_pause_restore)
            if active_run_id:
                return {
                    "schema": "authoritative_visual_demand_resume_v0_1",
                    "accepted": False,
                    "reason": "DEMAND_ACTIVE_RUN_REQUIRES_PERCEPTION",
                    "active_run_id": active_run_id,
                    "demand": self.authoritative_visual_demand_snapshot(),
                    "canonical_run_mutated": False,
                }
            if not restore:
                return {
                    "schema": "authoritative_visual_demand_resume_v0_1",
                    "accepted": True,
                    "reason": DEMAND_NOT_PAUSED,
                    "demand": self.authoritative_visual_demand_snapshot(),
                    "canonical_run_mutated": False,
                }

            snapshot = self.configure_environment_observation(
                mode=str(restore.get("configured_mode", "") or "ON_DEMAND"),
                source_blueprint_path=str(
                    restore.get("source_blueprint_path", "") or ""
                )
                or None,
                low_frequency_interval_ms=int(
                    restore.get("low_frequency_interval_ms", 0) or 0
                )
                or None,
                observation_layer_paths=list(
                    restore.get("observation_layer_paths", []) or []
                ),
            )
            return {
                "schema": "authoritative_visual_demand_resume_v0_1",
                "accepted": True,
                "reason": "DEMAND_OK",
                "environment_after": snapshot.to_dict(),
                "demand": self.authoritative_visual_demand_snapshot(),
                "canonical_run_mutated": False,
            }

    def authoritative_visual_projection_snapshot(self) -> dict[str, Any]:
        """Read the producer-neutral visual authority/projection state."""

        return self._authoritative_visual_handoff.snapshot()

    def current_committed_scene_state(self) -> dict[str, Any]:
        """Read the existing publication owner; never capture or refresh here."""
        return self._authoritative_visual_handoff.latest_scene_state_snapshot()

    def wait_for_run_scene(self, run_id: str, revision: int, timeout: float) -> None:
        self._authoritative_visual_handoff.wait_for_run_scene(run_id, revision, timeout)

    def retain_observation_dependency_validator(self) -> Callable[[], None]:
        return self._environment_context.retain_observation_dependency_validator()

    def authoritative_visual_overlay_snapshot(self) -> dict[str, Any]:
        """Project latest committed SceneState evidence onto current visual metadata.

        This is a read-only presentation projection. It never triggers
        observation/capture, Runner work, model inference, input, or authoring.
        """

        handoff = self._authoritative_visual_handoff.snapshot()
        scene_snapshot = self._authoritative_visual_handoff.latest_scene_state_snapshot()
        overlay = project_scene_state_overlays(
            visual_projection=dict(handoff.get("latest_projection", {}) or {}),
            scene_state=dict(scene_snapshot.get("scene_state", {}) or {}),
            allow_stale_same_lineage=True,
            now_ms=int(self._visual_monotonic_ms()),
        )
        return {
            "schema": "authoritative_visual_overlay_snapshot_v0_1",
            "scene_state_revision": int(scene_snapshot.get("revision", 0) or 0),
            "scene_state_owner_kind": str(
                scene_snapshot.get("owner_kind", "") or ""
            ),
            "scene_state_owner_id": str(scene_snapshot.get("owner_id", "") or ""),
            "authority_epoch": int(handoff.get("authority_epoch", 0) or 0),
            "publication_sequence": int(
                handoff.get("publication_sequence", 0) or 0
            ),
            "overlay": overlay.to_dict(),
            "observation_requested": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "authoring_authority": False,
        }

    def set_continuous_visual_admission_provider(self, provider: Callable[[], Mapping[str, Any]]) -> None:
        self._environment_context.set_continuous_visual_admission_provider(provider)

    def subscribe_authoritative_visual_frames(
        self, consumer_id: str, *, continuous_fps: float | None = None, duration_s: float = 60.0,
        session_duration_s: float | None = None,
    ) -> dict[str, Any]:
        """Opt one read-only consumer into bounded latest-frame pixel projection."""

        if continuous_fps is None:
            return self._authoritative_visual_handoff.subscribe_frame_data_plane(str(consumer_id or ""))
        # Host lifecycle lock excludes application-run admission while enabling
        # scoped demand. This never grants execution or changes target binding.
        with self._lock:
            if self._active_run_id:
                raise RuntimeError("CONTINUOUS_VISUAL_ACTIVE_RUN_OWNS_CAPTURE")
            target = self._window_target_authority.snapshot()
            target = target.to_dict() if hasattr(target, "to_dict") else dict(target)
            if target.get("status") != "BOUND_RESOLVED" or not target.get("runtime_lease"):
                raise RuntimeError("CONTINUOUS_VISUAL_RESOLVED_WINDOW_TARGET_REQUIRED")
            result = self._authoritative_visual_handoff.subscribe_frame_data_plane(str(consumer_id or ""))
            try:
                demand = self._environment_context.request_continuous_visual(
                    str(consumer_id or ""), fps=float(continuous_fps), duration_s=float(duration_s),
                    on_revoke=self._authoritative_visual_handoff.unsubscribe_frame_data_plane,
                    session_duration_s=session_duration_s,
                )
            except Exception:
                self._authoritative_visual_handoff.unsubscribe_frame_data_plane(str(consumer_id or ""))
                raise
            return {**result, "continuous_visual": demand}

    def renew_authoritative_visual_frames(self, consumer_id: str, *, duration_s: float = 120) -> dict[str, Any]:
        """Renew the same scoped capture demand; no new subscriber or producer."""
        with self._lock:
            if self._active_run_id:
                raise RuntimeError("CONTINUOUS_VISUAL_ACTIVE_RUN_OWNS_CAPTURE")
            return {"continuous_visual": self._environment_context.renew_continuous_visual(
                consumer_id, duration_s=duration_s)}

    def unsubscribe_authoritative_visual_frames(self, consumer_id: str) -> dict[str, Any]:
        """Remove one read-only consumer without touching capture/Runner lifetime."""

        self._environment_context.release_continuous_visual(str(consumer_id or ""))
        return self._authoritative_visual_handoff.unsubscribe_frame_data_plane(
            str(consumer_id or "")
        )

    def observe_environment_fresh_with_detached_visual_frame(self):
        """Return one atomically paired fresh SceneState + detached visual frame.

        The environment context owns the capture/session-cycle lock.  Callers get
        detached CPU evidence only; no FrameLease, capture producer, Runner, or
        input authority crosses this host boundary.
        """

        pair = self._environment_context.observe_fresh_with_detached_visual_frame()
        try:
            observed = pair[0]
        except Exception:
            observed = None
        if isinstance(observed, ResidentObservationResult):
            self._activity_project_observation(observed, observation_kind="fresh_with_visual")
        return pair

    def observation_capture_policy(self, *, require_available: bool = True) -> dict[str, Any]:
        return self._environment_context.observation_capture_policy(require_available=require_available)

    def environment_snapshot(self) -> ResidentEnvironmentSnapshot:
        return self._environment_context.snapshot()

    def peek_body_sources(self) -> dict[str, Any]:
        """Read existing owners without reconciliation, capture or lease issuance."""
        with self._lock:
            # Focused owner-projection tests may construct this host through
            # object.__new__ to prove the read path does not reconcile or mutate
            # owners.  S8.2 continuity state is process-local projection metadata,
            # so an uninitialized seam must project the pre-S8.2 neutral defaults
            # rather than turning a read-only peek into an AttributeError.
            host = {
                "host_epoch": self._host_epoch,
                "state": self._state,
                "active_run_id": self._active_run_id,
                "last_terminal_run_id": getattr(self, "_last_terminal_run_id", None),
                "continuity_generation": int(
                    getattr(self, "_continuity_generation", 0) or 0
                ),
                "last_continuity_break_reason": str(
                    getattr(self, "_last_continuity_break_reason", "") or ""
                ),
                "last_continuity_break_at_ms": int(
                    getattr(self, "_last_continuity_break_at_ms", 0) or 0
                ),
                "interactive_available": bool(
                    getattr(self, "_continuity_interactive_available", True)
                ),
            }
            target = self._window_target_authority.snapshot().to_dict()
            environment = self._environment_context.snapshot(synchronize_lineage=False).to_dict()
            inputs = self._application_service.peek_body_input_state()
        return {"host": host, "target": target, "environment": environment, "input_state": inputs}

    def current_observation_applicability_facts(self) -> dict[str, Any]:
        """Return product-owned target/environment facts without minting a Goal.

        This surface is for discovery/UI explanation only.  It does not create a
        learning scope, invoke cognition, observe pixels, or grant execution.
        """

        environment_snapshot = self._environment_context.snapshot()
        target_snapshot = self._window_target_authority.snapshot().to_dict()
        source_path = _stable_text(environment_snapshot.source_blueprint_path)
        environment_contract_id = _project_environment_contract_id(
            source_path,
            window_target_snapshot=target_snapshot,
        )
        return {
            "schema": "resident_observation_applicability_facts_v0_1",
            "environment_contract_id": environment_contract_id,
            "source_blueprint_path": source_path,
            "target_status": _stable_text(target_snapshot.get("status")),
            "target_profile_id": _stable_text(target_snapshot.get("active_profile_id")),
            "target_profile_revision": int(
                dict(target_snapshot.get("active_profile") or {}).get(
                    "profile_revision", 0
                )
                or 0
            )
            if isinstance(target_snapshot.get("active_profile"), Mapping)
            else 0,
            "environment_identity_available": bool(environment_contract_id),
            "product_owned": True,
            "caller_declared": False,
            "cognition_declared": False,
            "goal_context_minted": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
        }

    def begin_fresh_cognition_applicability_context(
        self,
    ) -> CognitionCandidateApplicabilityContext | None:
        """Mint one fresh product-owned semantic Goal context for SA1/SA2.

        The caller supplies no Goal identity, environment id, learning scope, or
        execution fact.  Goal identity is minted by the Resident.  Environment
        identity is projected from the currently configured Resident observation
        source Blueprint, and learning scope is derived from those two product facts.

        This context is intentionally process-local and is cleared by restart.  It
        does not create a Saved Blueprint, RuntimePlan, Runner, input dispatch, or
        capture producer.
        """

        observation_source_path = _stable_text(
            self._environment_context.snapshot().source_blueprint_path
        )
        environment_contract_id = _project_environment_contract_id(
            observation_source_path,
            window_target_snapshot=self._window_target_authority.snapshot().to_dict(),
        )
        if not environment_contract_id:
            return None
        goal_id = f"resident.semantic.goal.{uuid.uuid4().hex}"
        try:
            learning_scope_id = behavior_learning_scope_id(
                goal_id, environment_contract_id
            )
        except Exception:
            return None
        context = CognitionCandidateApplicabilityContext(
            goal_id=goal_id,
            environment_contract_id=environment_contract_id,
            learning_scope_id=learning_scope_id,
            source_run_id="",
            source_blueprint_path=observation_source_path,
            source_kind="resident_fresh_semantic_goal_context",
        )
        with self._lock:
            self._current_cognition_goal_context = context
        return context

    def current_cognition_applicability_context(
        self,
    ) -> CognitionCandidateApplicabilityContext | None:
        """Return the current host-owned goal/environment/scope applicability fact.

        The fact is projected only from the canonical run source Blueprint currently
        owned by the Resident lifecycle (active run, otherwise the latest terminal
        run).  Cognition/control payloads cannot declare or override these values.
        """

        with self._lock:
            active_run_id = self._active_run_id
            active_source_path = self._active_source_blueprint_path
            fresh_goal_context = self._current_cognition_goal_context
            last_run_id = self._last_terminal_run_id
            last_source_path = self._last_terminal_source_blueprint_path

        # An active canonical run is the strongest current product fact.
        if active_run_id and active_source_path:
            run_id = active_run_id
            source_path = active_source_path
            source_kind = "resident_active_canonical_run"
            run_context = _project_applicability_context(
                source_path, source_run_id=run_id, source_kind=source_kind
            )
        else:
            run_context = None

        # Between SA1 and explicit SA2 there is intentionally no canonical run yet.
        # Prefer the Resident-minted fresh semantic Goal context in that window.
        if run_context is None and fresh_goal_context is not None:
            observation_source_path = _stable_text(
                self._environment_context.snapshot().source_blueprint_path
            )
            current_environment_contract_id = _project_environment_contract_id(
                observation_source_path,
                window_target_snapshot=self._window_target_authority.snapshot().to_dict(),
            )
            if (
                current_environment_contract_id
                and current_environment_contract_id
                == _stable_text(fresh_goal_context.environment_contract_id)
            ):
                return CognitionCandidateApplicabilityContext(
                    goal_id=fresh_goal_context.goal_id,
                    environment_contract_id=current_environment_contract_id,
                    learning_scope_id=fresh_goal_context.learning_scope_id,
                    source_run_id=fresh_goal_context.source_run_id,
                    source_blueprint_path=observation_source_path,
                    source_kind=fresh_goal_context.source_kind,
                )
            return None

        if run_context is None:
            if not last_run_id or not last_source_path:
                return None
            run_context = _project_applicability_context(
                last_source_path,
                source_run_id=last_run_id,
                source_kind="resident_last_terminal_canonical_run",
            )
            if run_context is None:
                return None

        # Activation uses a fresh SceneState from the existing Resident observation
        # authority.  Bind the applicability environment to that same product-owned
        # observation source rather than trusting the old candidate envelope or the
        # control caller.  If the observation source cannot identify its environment,
        # fail closed instead of assuming the previous run still applies.
        observation_source_path = _stable_text(
            self._environment_context.snapshot().source_blueprint_path
        )
        current_environment_contract_id = _project_environment_contract_id(
            observation_source_path,
            window_target_snapshot=self._window_target_authority.snapshot().to_dict(),
        )
        if not current_environment_contract_id:
            return None
        if current_environment_contract_id != run_context.environment_contract_id:
            return None
        try:
            current_learning_scope_id = behavior_learning_scope_id(
                run_context.goal_id,
                current_environment_contract_id,
            )
        except Exception:
            return None
        return CognitionCandidateApplicabilityContext(
            goal_id=run_context.goal_id,
            environment_contract_id=current_environment_contract_id,
            learning_scope_id=current_learning_scope_id,
            source_run_id=run_context.source_run_id,
            source_blueprint_path=run_context.source_blueprint_path,
            source_kind=f"{run_context.source_kind}+resident_observation_environment",
        )

    def detach_environment_visual_frame(
        self, *, refresh_observation: bool = True
    ) -> ResidentDetachedVisualFrame:
        """Return one detached CPU visual frame from the existing observation lifetime.

        The environment boundary releases its FrameLease before this method
        returns.  The host therefore gains no capture ownership and this helper
        is unavailable while an executable task owns the active-task handoff.
        """

        return self._environment_context.detach_visual_frame(
            refresh_observation=bool(refresh_observation)
        )

    @property
    def physical_hid_input_ownership(self) -> Any:
        return self._application_service.physical_hid_input_ownership

    def run(
        self,
        request: CanonicalApplicationRunRequest,
        *,
        services: Any = None,
        detailed_view_projection: bool = False,
    ) -> CanonicalApplicationRunOutcome:
        """Wait for the same submitted run's complete Resident terminal sequence.

        The result belongs to this call only; no additional run registry, worker
        or execution path is created for synchronous product consumers.
        """
        completed = threading.Event()
        terminal: dict[str, Any] = {}

        def receive(outcome: CanonicalApplicationRunOutcome | None, error: Exception | None) -> None:
            terminal.update(outcome=outcome, error=error)
            completed.set()

        submission = self.submit(
            request, services=services,
            detailed_view_projection=detailed_view_projection,
            completion_callback=receive,
        )
        if not submission.accepted:
            raise CanonicalApplicationAdmissionError(
                submission.canonical_error_code or submission.reason, submission.reason,
            )
        cancellation_sent = False
        while not completed.wait(0.05):
            if not cancellation_sent and request.cancellation_event is not None and request.cancellation_event.is_set():
                self.command(submission.run_id, "cancel", reason="upstream_request_cancelled")
                cancellation_sent = True
        if terminal["error"] is not None:
            raise terminal["error"]
        outcome = terminal["outcome"]
        if outcome is None:
            raise RuntimeError(HOST_RUN_EXECUTION_EXCEPTION)
        return outcome

    def submit(
        self, request: CanonicalApplicationRunRequest, *,
        services: Any = None,
        detailed_view_projection: bool = False,
        completion_callback: Callable[[CanonicalApplicationRunOutcome | None, Exception | None], None] | None = None,
    ) -> ResidentHostSubmission:
        """Durably admit, then launch exactly one canonical application run."""

        with self._lock:
            safety = self._refresh_operational_state_locked()
            if self._state == HOST_STATE_STOPPED:
                return self._submission_result(accepted=False, reason=HOST_STOPPED)
            if self._state == HOST_STATE_SHUTTING_DOWN or not self._accepting_submissions:
                return self._submission_result(accepted=False, reason=HOST_SHUTTING_DOWN)
            if bool(safety.get("quarantined", False)):
                return self._submission_result(
                    accepted=False,
                    reason=HOST_QUARANTINED,
                    canonical_error_code=APPLICATION_SAFETY_QUARANTINED,
                )
            # Keep the Resident host single-active even during the narrow
            # post-terminal observation/cognition handoff.  The canonical service
            # may already have released its reservation at that point, but the host
            # has not finished the product-owned terminal sequence yet.
            if self._active_run_id:
                return self._submission_result(
                    accepted=False,
                    run_id=self._active_run_id,
                    reason=HOST_BUSY,
                    canonical_error_code=APPLICATION_RUN_BUSY,
                )

            try:
                ticket = self._application_service.reserve(request)
            except CanonicalApplicationAdmissionError as exc:
                if exc.code == APPLICATION_RUN_BUSY:
                    self._state = HOST_STATE_RUNNING if self._active_run_id else self._state
                    return self._submission_result(
                        accepted=False,
                        reason=HOST_BUSY,
                        canonical_error_code=exc.code,
                    )
                if exc.code == APPLICATION_SAFETY_QUARANTINED:
                    self._state = HOST_STATE_QUARANTINED
                    return self._submission_result(
                        accepted=False,
                        reason=HOST_QUARANTINED,
                        canonical_error_code=exc.code,
                    )
                return self._submission_result(
                    accepted=False,
                    reason=str(exc),
                    canonical_error_code=exc.code,
                )

            hd12b_prepare = self._prepare_learned_capability_verification(ticket)
            hd12b_verification_prepared = bool(hd12b_prepare.get("prepared", False))
            if bool(hd12b_prepare.get("armed", False)) and not hd12b_verification_prepared:
                reason = str(hd12b_prepare.get("reason", "") or HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED)
                try:
                    self._application_service.abort_reservation(ticket, reason=reason)
                except Exception:
                    pass
                self._last_error = reason
                self._refresh_operational_state_locked()
                return self._submission_result(
                    accepted=False,
                    run_id=ticket.run_id,
                    reason=reason,
                )

            prepared_observation = request.execution_admission_check
            if not isinstance(prepared_observation, _PreparedObservationAdmission):
                prepared_observation = None
            # Preserve the observation owner's exact pre-state before handoff.
            # This is evidence in the existing run record, not a SceneState owner.
            try:
                if prepared_observation is not None:
                    if hd12b_verification_prepared:
                        raise ValueError("CAUSAL_BASELINE_PREPARATION_CONFLICT")
                    prepared_observation._bind_owner(
                        lambda: self._complete_prepared_observation(ticket, prepared_observation))
                else:
                    baseline = self.environment_snapshot().last_observation
                    self._application_service._pin_verification_baseline(ticket.run_id, baseline)
            except Exception as exc:
                reason = f"CAUSAL_BASELINE_ADMISSION_FAILED:{type(exc).__name__}:{exc}"
                if hd12b_verification_prepared:
                    self._abandon_learned_capability_verification(ticket.run_id, reason)
                self._application_service.abort_reservation(ticket, reason=reason)
                return self._submission_result(accepted=False, run_id=ticket.run_id, reason=reason)
            try:
                if prepared_observation is None:
                    self.enter_active_task_observation_handoff(ticket.run_id)
            except Exception as exc:
                if hd12b_verification_prepared:
                    self._abandon_learned_capability_verification(
                        ticket.run_id, HOST_OBSERVATION_HANDOFF_FAILED
                    )
                try:
                    self._application_service.abort_reservation(
                        ticket,
                        reason=HOST_OBSERVATION_HANDOFF_FAILED,
                    )
                except Exception:
                    pass
                try:
                    self.exit_active_task_observation_handoff()
                except Exception:
                    pass
                self._last_error = f"{HOST_OBSERVATION_HANDOFF_FAILED}: {type(exc).__name__}: {exc}"
                self._refresh_operational_state_locked()
                return self._submission_result(
                    accepted=False,
                    run_id=ticket.run_id,
                    reason=HOST_OBSERVATION_HANDOFF_FAILED,
                )

            self._active_run_id = str(ticket.run_id)
            self._active_source_blueprint_path = str(ticket.source_blueprint_path)
            self._state = HOST_STATE_RUNNING
            if self._journal is not None:
                try:
                    self._journal.mark_run_admitted(
                        host_epoch=self._host_epoch,
                        run_id=ticket.run_id,
                        execution_mode=ticket.request.normalized_mode(),
                        source_blueprint_path=ticket.source_blueprint_path,
                        admitted_at_ms=int(self._now_ms()),
                        may_have_real_input=self._ticket_may_have_real_input(ticket),
                        task_id=ticket.request.task_id or ticket.source_blueprint_path,
                        goal_ref=ticket.request.goal_ref,
                        goal_revision=ticket.request.goal_revision,
                    )
                except Exception as exc:
                    self._active_run_id = ""
                    self._active_source_blueprint_path = ""
                    self._state = HOST_STATE_IDLE
                    try:
                        self._application_service.abort_reservation(
                            ticket,
                            reason=HOST_JOURNAL_WRITE_FAILED,
                        )
                    except Exception:
                        pass
                    self._last_error = f"{HOST_JOURNAL_WRITE_FAILED}: {type(exc).__name__}: {exc}"
                    try:
                        self.exit_active_task_observation_handoff()
                    except Exception:
                        pass
                    if hd12b_verification_prepared:
                        self._abandon_learned_capability_verification(
                            ticket.run_id, HOST_JOURNAL_WRITE_FAILED
                        )
                    return self._submission_result(
                        accepted=False,
                        run_id=ticket.run_id,
                        reason=HOST_JOURNAL_WRITE_FAILED,
                    )

            blueprint_ref, blueprint_hash = self._activity_blueprint_ref(ticket.source_blueprint_path)
            project_observation_event(
                self._activity_append,
                event_key=f"canonical-run-submitted:{ticket.run_id}",
                event_type=EVENT_CANONICAL_RUN_SUBMITTED,
                subject_ref=safe_typed_ref("run", ticket.run_id),
                subject_hash=blueprint_hash,
                parent_refs=(),
                source_refs=(blueprint_ref, safe_typed_ref("execution-mode", ticket.request.normalized_mode())),
                outcome="ADMITTED",
                authority_class=AUTHORITY_CANONICAL_APPLICATION,
            )

            try:
                thread = self._thread_factory(
                    target=self._execute_reserved,
                    args=(ticket, services, detailed_view_projection, completion_callback),
                    name=f"resident-koyori-run-{ticket.run_id}",
                    daemon=True,
                )
                self._run_thread = thread
                thread.start()
            except Exception as exc:
                self._last_error = f"{HOST_RUN_LAUNCH_FAILED}: {exc}"
                self._run_thread = None
                self._active_run_id = ""
                self._active_source_blueprint_path = ""
                try:
                    self._application_service.abort_reservation(
                        ticket,
                        reason=HOST_RUN_LAUNCH_FAILED,
                    )
                except Exception as abort_exc:
                    self._last_error += f"; reservation abort failed: {abort_exc}"
                if self._journal is not None:
                    try:
                        self._journal.mark_run_terminal(
                            host_epoch=self._host_epoch,
                            include_snapshot=False,
                            run_id=ticket.run_id,
                            terminal_reason=HOST_RUN_LAUNCH_FAILED,
                            terminal_at_ms=int(self._now_ms()),
                            cleanup_complete=True,
                            terminal_input_release_confirmed=True,
                        )
                    except Exception as journal_exc:
                        self._quarantine_for_journal_failure(ticket.run_id, journal_exc)
                self._refresh_operational_state_locked()
                try:
                    self.exit_active_task_observation_handoff()
                except Exception:
                    pass
                if hd12b_verification_prepared:
                    self._abandon_learned_capability_verification(
                        ticket.run_id, HOST_RUN_LAUNCH_FAILED
                    )
                self._activity_append(
                    event_key=f"canonical-run-terminal:{ticket.run_id}:{HOST_RUN_LAUNCH_FAILED}",
                    event_type=EVENT_CANONICAL_RUN_TERMINAL,
                    subject_ref=safe_typed_ref("run", ticket.run_id),
                    parent_refs=(safe_typed_ref("run", ticket.run_id),),
                    source_refs=(),
                    outcome=HOST_RUN_LAUNCH_FAILED,
                    authority_class=AUTHORITY_CANONICAL_APPLICATION,
                )
                return self._submission_result(
                    accepted=False,
                    run_id=ticket.run_id,
                    reason=HOST_RUN_LAUNCH_FAILED,
                )

            return self._submission_result(
                accepted=True,
                run_id=ticket.run_id,
                reason="accepted",
            )

    def _execute_reserved(
        self, ticket: CanonicalApplicationRunTicket,
        services: Any = None,
        detailed_view_projection: bool = False,
        completion_callback: Callable[[CanonicalApplicationRunOutcome | None, Exception | None], None] | None = None,
    ) -> None:
        prepared_check = ticket.request.execution_admission_check
        provenance_writer = (
            prepared_check.provenance_writer
            if isinstance(prepared_check, _PreparedObservationAdmission)
            else None
        )
        with use_observation_writer(provenance_writer):
            self._execute_reserved_body(
                ticket,
                services=services,
                detailed_view_projection=detailed_view_projection,
                completion_callback=completion_callback,
            )

    def _execute_reserved_body(
        self, ticket: CanonicalApplicationRunTicket,
        services: Any = None,
        detailed_view_projection: bool = False,
        completion_callback: Callable[[CanonicalApplicationRunOutcome | None, Exception | None], None] | None = None,
    ) -> None:
        outcome: CanonicalApplicationRunOutcome | None = None
        execution_error = ""
        exception: Exception | None = None
        try:
            try:
                evidence_options = {}
                if self._journal is not None:
                    evidence_options["execution_evidence_sink"] = lambda evidence: self._journal.record_execution_evidence(
                        host_epoch=self._host_epoch, evidence=evidence)
                if services is None and not detailed_view_projection and not evidence_options:
                    outcome = self._application_service.execute(ticket)
                else:
                    outcome = self._application_service.execute(
                        ticket, services=services,
                        detailed_view_projection=detailed_view_projection,
                        **evidence_options,
                    )
            except Exception as exc:
                exception = exc
                execution_error = f"{HOST_RUN_EXECUTION_EXCEPTION}: {exc}"
            finally:
                snapshot = self._application_service.snapshot(ticket.run_id)
                safety = self._canonical_safety()
                terminal_reason = ""
                if snapshot is not None and snapshot.terminal:
                    terminal_reason = str(snapshot.terminal_reason or "")
                elif outcome is not None:
                    terminal_reason = str(outcome.receipt.terminal_reason or "")
                elif execution_error:
                    terminal_reason = HOST_RUN_EXECUTION_EXCEPTION

                cleanup_receipt: dict[str, Any] = {}
                if outcome is not None:
                    candidate = outcome.service_diagnostics.get(
                        CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY,
                        {},
                    )
                    if isinstance(candidate, Mapping):
                        cleanup_receipt = dict(candidate)
                if cleanup_receipt:
                    cleanup_complete = bool(cleanup_receipt.get("cleanup_complete", False))
                    input_release_confirmed = bool(
                        cleanup_receipt.get("terminal_input_release_confirmed", False)
                    )
                else:
                    # Canonical application safety is the authority for whether a
                    # terminal run left unresolved cleanup/input state. Compile or
                    # materialization failures that never gained input authority may
                    # legitimately have no runtime cleanup receipt while remaining SAFE.
                    canonical_safe = not bool(safety.get("quarantined", False))
                    cleanup_complete = canonical_safe
                    input_release_confirmed = canonical_safe
                    if execution_error and self._ticket_may_have_real_input(ticket):
                        cleanup_complete = False
                        input_release_confirmed = False

                journal_error: Exception | None = None
                if self._journal is not None:
                    try:
                        self._journal.mark_run_terminal(
                            host_epoch=self._host_epoch,
                            include_snapshot=False,
                            run_id=ticket.run_id,
                            terminal_reason=terminal_reason,
                            terminal_at_ms=int(self._now_ms()),
                            cleanup_complete=cleanup_complete,
                            terminal_input_release_confirmed=input_release_confirmed,
                            canonical_receipt=outcome.receipt.to_dict() if outcome is not None else None,
                        )
                    except Exception as exc:
                        journal_error = exc

                if outcome is not None and outcome.receipt.execution_settings.get("resume_dependency_sha256"):
                    from automation_studio.run_reports import write_run_reports
                    from automation_studio.run_storage_settings import load_run_storage_settings, resolve_canonical_run_output_dir
                    try:
                        write_run_reports(None, canonical_outcome=outcome, output_dir=resolve_canonical_run_output_dir(),
                                          compress_evidence=load_run_storage_settings().compress_canonical_evidence)
                    except (OSError, ValueError) as exc:
                        self._last_error = f"续做归档写入失败 · {exc}"
                receipt_hash = ""
                if outcome is not None:
                    try:
                        receipt_hash = safe_sha256_payload(outcome.receipt.to_dict())
                    except Exception:
                        receipt_hash = ""
                blueprint_ref, blueprint_hash = self._activity_blueprint_ref(ticket.source_blueprint_path)
                source_refs = [blueprint_ref]
                if receipt_hash:
                    source_refs.append(safe_typed_ref("receipt", receipt_hash))
                project_observation_event(
                    self._activity_append,
                    event_key=f"canonical-run-terminal:{ticket.run_id}:{terminal_reason or 'UNKNOWN'}",
                    event_type=EVENT_CANONICAL_RUN_TERMINAL,
                    subject_ref=safe_typed_ref("run", ticket.run_id),
                    subject_hash=receipt_hash or blueprint_hash,
                    parent_refs=(safe_typed_ref("run", ticket.run_id),),
                    source_refs=tuple(source_refs),
                    outcome=terminal_reason or "UNKNOWN",
                    authority_class=AUTHORITY_CANONICAL_APPLICATION,
                )

                clean_terminal_persisted = False
                with self._lock:
                    self._last_terminal_run_id = str(ticket.run_id)
                    self._last_terminal_source_blueprint_path = str(ticket.source_blueprint_path)
                    self._last_terminal_reason = terminal_reason
                    if execution_error:
                        self._last_error = execution_error
                    # Keep this terminal run host-active until Resident observation has
                    # safely resumed and the optional synchronous cognition projection has
                    # returned.  This prevents a new run from racing the handoff.
                    if not cleanup_complete or not input_release_confirmed:
                        try:
                            self._application_service.quarantine_application(
                                reason=(
                                    "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
                                    if not input_release_confirmed
                                    else "TERMINAL_CLEANUP_INCOMPLETE"
                                ),
                                run_id=ticket.run_id,
                                cleanup_receipt=cleanup_receipt,
                            )
                        except Exception:
                            pass
                    if journal_error is not None:
                        self._quarantine_for_journal_failure(ticket.run_id, journal_error)
                    if self._state != HOST_STATE_SHUTTING_DOWN:
                        self._refresh_operational_state_locked()
                        # mark_run_terminal already durably persisted active_id=NULL and
                        # state=IDLE for a clean terminal run. Persist host_state here only
                        # when safety/quarantine or non-clean state requires an explicit update.
                        if (
                            self._journal is not None
                            and journal_error is None
                            and cleanup_complete
                            and input_release_confirmed
                            and self._state == HOST_STATE_RUNNING
                        ):
                            clean_terminal_persisted = True
                        else:
                            try:
                                self._persist_host_state_required()
                            except Exception as exc:
                                self._quarantine_for_journal_failure(ticket.run_id, exc)
                # Resident cruise may resume only after the canonical terminal
                # boundary attests that run-scoped cleanup/input release is safe.
                # If the application is quarantined, keep the read-only Resident
                # observation yielded instead of starting a new capture producer.
                post_terminal_safety = self._canonical_safety()
                resume_observation = bool(
                    cleanup_complete
                    and input_release_confirmed
                    and journal_error is None
                    and not bool(post_terminal_safety.get("quarantined", False))
                )
                if resume_observation:
                    observation_resumed = False
                    try:
                        self.exit_active_task_observation_handoff(ticket.run_id)
                        observation_resumed = True
                    except Exception as exc:
                        with self._lock:
                            self._last_error = f"resident observation resume failed: {type(exc).__name__}: {exc}"
                    if observation_resumed:
                        self._complete_learned_capability_verification(
                            ticket=ticket, outcome=outcome
                        )
                        try:
                            self._activate_finalized_failure_cognition(ticket=ticket, outcome=outcome)
                        except Exception:
                            # Cognition is proposal-only and cannot rewrite canonical terminal
                            # state or quarantine an otherwise clean Resident run.
                            pass
                    else:
                        self._abandon_learned_capability_verification(
                            ticket.run_id, "HD12B_POST_RUN_OBSERVATION_RESUME_FAILED"
                        )

                if not resume_observation:
                    try:
                        self._authoritative_visual_handoff.complete_active_run(
                            ticket.run_id,
                            reason="canonical_terminal_resident_reentry_blocked",
                            allow_resident_reentry=False,
                        )
                    except Exception as exc:
                        with self._lock:
                            self._last_error = (
                                f"authoritative visual run release failed: "
                                f"{type(exc).__name__}: {exc}"
                            )
                    self._abandon_learned_capability_verification(
                        ticket.run_id, "HD12B_POST_RUN_OBSERVATION_NOT_RESUMED"
                    )

                # Only now is the Resident product terminal sequence complete.  Clear the
                # host-active marker after observation/cognition so a subsequent submission
                # cannot overlap those read-only post-run facts.
                with self._lock:
                    if self._active_run_id == str(ticket.run_id):
                        self._active_run_id = ""
                        self._active_source_blueprint_path = ""
                    self._run_thread = None
                    if self._state != HOST_STATE_SHUTTING_DOWN:
                        self._refresh_operational_state_locked()
                        if not (clean_terminal_persisted and self._state == HOST_STATE_IDLE):
                            try:
                                self._persist_host_state_required()
                            except Exception as exc:
                                self._quarantine_for_journal_failure(ticket.run_id, exc)
        except Exception as exc:
            exception = exc
            with self._lock:
                self._last_error = f"{HOST_RUN_EXECUTION_EXCEPTION}: terminal sequence: {exc}"
                try:
                    self._application_service.quarantine_application(
                        reason="HOST_TERMINAL_SEQUENCE_FAILED", run_id=ticket.run_id,
                    )
                finally:
                    if self._active_run_id == str(ticket.run_id):
                        self._active_run_id = ""
                        self._active_source_blueprint_path = ""
                    self._run_thread = None
        finally:
            if completion_callback is not None:
                completion_callback(outcome, exception)

    def command(
        self,
        run_id: str,
        command: str,
        *,
        reason: str = "",
    ) -> CanonicalApplicationCommandResult:
        result = self._application_service.command(run_id, command, reason=reason)
        if result.accepted and str(command or "").strip().lower() in {COMMAND_STOP, COMMAND_CANCEL}:
            with self._lock:
                if self._active_run_id == str(run_id or ""):
                    self._state = HOST_STATE_STOPPING
                    try:
                        self._persist_host_state_required()
                    except Exception as exc:
                        self._last_error = f"{HOST_JOURNAL_WRITE_FAILED}: {exc}"
        return result

    def wait_run_handoff(self, run_id: str, timeout: float) -> None:
        """Wake on completion of this worker, without holding the host lock."""
        with self._lock:
            thread = self._run_thread if self._active_run_id == run_id else None
            if thread is None and self._last_terminal_run_id == run_id:
                return
        if thread is not None:
            thread.join(timeout)
        else:
            time.sleep(timeout)

    def snapshot(self, run_id: str) -> ProductRunViewModel | None:
        return self._application_service.snapshot(run_id)

    def completed_run_summaries(self, limit: int = 30) -> list[dict[str, Any]]:
        return self._application_service.completed_run_summaries(limit)

    def revalidate_terminal_evidence(self, run_id: str, *, expected_receipt: Any = None) -> dict[str, Any]:
        return self._application_service.revalidate_terminal_evidence(run_id, expected_receipt=expected_receipt)

    def _retain_postcondition_evidence(self, producer: Any, payload: Mapping[str, Any],
        evidence: Mapping[str, Any]) -> None:
        from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier
        if not isinstance(producer, SceneStatePostconditionVerifier) or producer._host is not self:
            raise ValueError("CAUSAL_VERIFICATION_PRODUCER_REQUIRED")
        run_id = str(evidence.get("source_run_id", ""))
        with self._lock:
            if self._active_run_id or self._last_terminal_run_id != run_id:
                raise ValueError("CAUSAL_VERIFICATION_APPLICATION_BOUNDARY_CHANGED")
            self._application_service._retain_postcondition_evidence(run_id,
                payload.get("before_scene_state") or {}, evidence)

    def revalidate_postcondition_evidence(self, run_id: str, *, expected_verification: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._active_run_id or self._last_terminal_run_id != run_id:
                raise ValueError("CAUSAL_VERIFICATION_APPLICATION_BOUNDARY_CHANGED")
            return self._application_service.revalidate_postcondition_evidence(run_id,
                expected_verification=expected_verification)

    def journal_snapshot(self) -> dict[str, Any]:
        if self._journal is None:
            return {}
        return self._journal.snapshot()

    def task_continuity_snapshot(self, *, task_id: str = "", project_path: str = "",
                                 goal_ref: str = "", goal_revision: str = "") -> dict[str, Any]:
        """Historical task facts and next legal route; never execution admission.

        A changed file/goal requires explicit review. Window/environment identity
        and freshness still belong to the next normal observation/admission.
        """
        if self._journal is None:
            return {"available": False, "reason": "DURABLE_JOURNAL_NOT_CONFIGURED", "runs": []}
        digest = "sha256:" + sha256(Path(project_path).read_bytes()).hexdigest() if project_path else ""
        return {"available": True, **self._journal.task_continuity(task_id=task_id,
            source_blueprint_sha256=digest, goal_ref=goal_ref, goal_revision=goal_revision)}

    def task_continuity_page_snapshot(
        self,
        *,
        task_id: str = "",
        project_path: str = "",
        goal_ref: str = "",
        goal_revision: str = "",
        run_id: str = "",
        page: int = 1,
        page_size: int = 50,
        step_filter: str = "all",
        node_query: str = "",
    ) -> dict[str, Any]:
        """Bounded paginated continuity projection without reading all historical steps."""
        if self._journal is None:
            return {
                "available": False,
                "reason": "DURABLE_JOURNAL_NOT_CONFIGURED",
                "runs": [],
                "steps": [],
            }
        digest = (
            "sha256:" + sha256(Path(project_path).read_bytes()).hexdigest()
            if project_path
            else ""
        )
        return {
            "available": True,
            **self._journal.task_continuity_page(
                task_id=task_id,
                source_blueprint_sha256=digest,
                goal_ref=goal_ref,
                goal_revision=goal_revision,
                run_id=run_id,
                page=page,
                page_size=page_size,
                step_filter=step_filter,
                node_query=node_query,
            ),
        }

    def task_continuity_step_detail(
        self,
        *,
        run_id: str,
        ordinal: int | None = None,
        tick_index: int | None = None,
        node_id: str = "",
    ) -> dict[str, Any] | None:
        if self._journal is None:
            return None
        return self._journal.read_step_detail(
            run_id=run_id,
            ordinal=ordinal,
            tick_index=tick_index,
            node_id=node_id,
        )

    def unresolved_work_startup_snapshot(self) -> dict[str, Any]:
        """Return the read-only CC1 startup discovery projection.

        This is metadata continuity only.  It never resumes a prior request/run
        and never restores RuntimePlan, Runner, input, FrameLease, Capture, MCP,
        worker, or authorization state.
        """

        snapshot = self._startup_unresolved_work_snapshot
        if snapshot is None:
            return {
                "schema": "unresolved_work_snapshot_v0_1",
                "read_only": True,
                "available": False,
                "error": str(self._unresolved_work_startup_error),
                "records": [],
                "unresolved_count": 0,
                "old_request_resumed": False,
                "old_run_resumed": False,
                "runtime_state_restored": False,
                "input_ownership_restored": False,
                "framelease_restored": False,
                "mcp_session_restored": False,
            }
        payload = snapshot.to_dict()
        payload["available"] = True
        payload["error"] = ""
        return payload

    def prepare_unresolved_work_continuation(self, work_id: str) -> dict[str, Any]:
        """Prepare a fresh continuation proposal without executing or resuming it."""

        return self._unresolved_work_service.prepare_fresh_continuation(work_id).to_dict()

    def safety_recovery_status(
        self,
        *,
        physical_release_verifier: Callable[[], Mapping[str, Any]] | None = None,
        old_host_liveness_probe: Callable[[int, int], bool | None] | None = None,
    ) -> dict[str, Any]:
        """Read-only status of HOST_RESTART_INPUT_SAFETY_UNCERTAIN / quarantine recovery."""
        with self._lock:
            self._refresh_operational_state_locked()
            thread = self._run_thread
            host_busy = bool(
                self._active_run_id or (thread is not None and thread.is_alive())
            )
            host_stopped_or_stopping = self._state in {
                HOST_STATE_STOPPING,
                HOST_STATE_SHUTTING_DOWN,
                HOST_STATE_STOPPED,
            }
            snapshot = self._application_service.safety_recovery_snapshot(
                journal=self._journal,
                host_epoch=self._host_epoch,
                host_busy=host_busy,
                host_stopped_or_stopping=host_stopped_or_stopping,
                physical_release_verifier=physical_release_verifier,
                old_host_liveness_probe=old_host_liveness_probe,
            )
            snapshot["host_state"] = self._state
            snapshot["accepting_submissions"] = bool(self._accepting_submissions)
            snapshot["host_id"] = self._host_id
            snapshot["process_id"] = self._process_id
            return snapshot

    def recover_from_safety_quarantine(
        self,
        *,
        operator_confirmed: bool,
        expected_blocked_run_id: str = "",
        expected_host_epoch: str = "",
        operator_note: str = "",
        physical_release_verifier: Callable[[], Mapping[str, Any]] | None = None,
        old_host_liveness_probe: Callable[[int, int], bool | None] | None = None,
    ) -> dict[str, Any]:
        """Verify physical/host safety & explicit operator confirmation before clearing quarantine.

        Never restores old Run, Runner, Action, InputOwnership, or RealInput authorization.
        Original uncertain run history remains permanently intact in ResidentRunJournalRepository.
        """
        with self._lock:
            self._refresh_operational_state_locked()
            thread = self._run_thread
            host_busy = bool(
                self._active_run_id or (thread is not None and thread.is_alive())
            )
            host_stopped_or_stopping = self._state in {
                HOST_STATE_STOPPING,
                HOST_STATE_SHUTTING_DOWN,
                HOST_STATE_STOPPED,
            }
            recovered = self._application_service.recover_quarantine(
                operator_confirmed=operator_confirmed,
                expected_blocked_run_id=expected_blocked_run_id,
                expected_host_epoch=expected_host_epoch,
                operator_note=operator_note,
                journal=self._journal,
                host_epoch=self._host_epoch,
                recovered_at_ms=int(self._now_ms()),
                host_busy=host_busy,
                host_stopped_or_stopping=host_stopped_or_stopping,
                physical_release_verifier=physical_release_verifier,
                old_host_liveness_probe=old_host_liveness_probe,
            )
            self._last_error = ""
            self._accepting_submissions = True
            self._refresh_operational_state_locked()
            try:
                self._persist_host_state_required()
            except Exception as exc:
                self._quarantine_for_journal_failure(
                    str(recovered.get("blocked_run_id", "") or ""), exc
                )
                raise
            blocked_run_id = str(recovered.get("blocked_run_id", "") or "")
            self._activity_append(
                event_key=f"safety-recovery:{blocked_run_id or 'none'}:{self._host_epoch}",
                event_type=EVENT_CANONICAL_RUN_TERMINAL,
                subject_ref=safe_typed_ref("safety-recovery", f"{blocked_run_id or 'none'}:{self._host_epoch}"),
                parent_refs=(safe_typed_ref("host-epoch", self._host_epoch),),
                source_refs=(
                    (safe_typed_ref("run", blocked_run_id),) if blocked_run_id else ()
                ),
                outcome="SAFETY_QUARANTINE_RECOVERED_BY_OPERATOR",
                authority_class=AUTHORITY_CANONICAL_APPLICATION,
            )
            return {
                **recovered,
                "host_state": self._state,
                "accepting_submissions": bool(
                    self._accepting_submissions and self._state == HOST_STATE_IDLE
                ),
            }

    def health(self) -> ResidentHostHealth:
        with self._lock:
            safety = self._refresh_operational_state_locked()
            thread = self._run_thread
            platform_supported = sys.platform.startswith("win")
            return ResidentHostHealth(
                schema=RESIDENT_APPLICATION_HOST_HEALTH_SCHEMA,
                contract=RESIDENT_APPLICATION_HOST_CONTRACT,
                host_id=self._host_id,
                process_id=self._process_id,
                state=self._state,
                accepting_submissions=(
                    self._accepting_submissions
                    and self._state
                    not in {
                        HOST_STATE_QUARANTINED,
                        HOST_STATE_SHUTTING_DOWN,
                        HOST_STATE_STOPPED,
                    }
                ),
                active_run_id=self._active_run_id,
                run_thread_alive=bool(thread is not None and thread.is_alive()),
                canonical_safety=safety,
                last_terminal_run_id=self._last_terminal_run_id,
                last_terminal_reason=self._last_terminal_reason,
                last_error=self._last_error,
                crash_restart_reconciliation_enabled=self._journal is not None,
                resident_observation_enabled=True,
                resident_observation=self._environment_context.snapshot().to_dict(),
                window_target_binding_enabled=True,
                window_target_binding=self._window_target_authority.snapshot().to_dict(),
                host_epoch=self._host_epoch,
                durable_journal_enabled=self._journal is not None,
                durable_journal_path=(str(self._journal.path) if self._journal is not None else ""),
                startup_reconciliation=self._startup_reconciliation.to_dict(),
                interrupted_runner_resume_enabled=False,
                durable_input_ownership_enabled=False,
                durable_authorization_enabled=False,
                durable_framelease_enabled=False,
                child_process_containment_enabled=platform_supported,
                child_process_containment_platform_supported=platform_supported,
            )

    def shutdown(self, *, timeout: float = 5.0) -> ResidentHostShutdownResult:
        """Orderly shutdown with durable clean-shutdown attestation when enabled."""

        with self._lock:
            if self._state == HOST_STATE_STOPPED:
                return ResidentHostShutdownResult(
                    schema=RESIDENT_APPLICATION_HOST_SHUTDOWN_SCHEMA,
                    contract=RESIDENT_APPLICATION_HOST_CONTRACT,
                    stopped=True,
                    host_state=HOST_STATE_STOPPED,
                    reason=HOST_SHUTDOWN_COMPLETE,
                    active_run_id="",
                    process_id=self._process_id,
                    host_epoch=self._host_epoch,
                    durable_shutdown_confirmed=True,
                )
            self._accepting_submissions = False
            active_run_id = self._active_run_id
            thread = self._run_thread
            self._state = HOST_STATE_SHUTTING_DOWN
            try:
                self._persist_host_state_required(shutdown_confirmed=False)
            except Exception as exc:
                self._last_error = f"{HOST_JOURNAL_WRITE_FAILED}: {exc}"

        try:
            self._environment_context.close()
        except Exception as exc:
            with self._lock:
                self._last_error = f"resident observation shutdown failed: {type(exc).__name__}: {exc}"

        # Projection ownership is metadata-only and may be closed independently
        # of the canonical run cancellation/terminal cleanup below.
        try:
            self._authoritative_visual_handoff.close()
        except Exception as exc:
            with self._lock:
                self._last_error = (
                    f"authoritative visual handoff shutdown failed: "
                    f"{type(exc).__name__}: {exc}"
                )

        if active_run_id:
            try:
                self._application_service.command(
                    active_run_id,
                    COMMAND_CANCEL,
                    reason="resident host orderly shutdown",
                )
            except Exception as exc:
                with self._lock:
                    self._last_error = f"shutdown cancel failed: {exc}"

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))

        with self._lock:
            thread_alive = bool(self._run_thread is not None and self._run_thread.is_alive())
            if thread_alive or self._active_run_id:
                self._state = HOST_STATE_SHUTTING_DOWN
                try:
                    self._persist_host_state_required(shutdown_confirmed=False)
                except Exception as exc:
                    self._last_error = f"{HOST_JOURNAL_WRITE_FAILED}: {exc}"
                return ResidentHostShutdownResult(
                    schema=RESIDENT_APPLICATION_HOST_SHUTDOWN_SCHEMA,
                    contract=RESIDENT_APPLICATION_HOST_CONTRACT,
                    stopped=False,
                    host_state=self._state,
                    reason=HOST_SHUTDOWN_TIMEOUT,
                    active_run_id=self._active_run_id,
                    process_id=self._process_id,
                    host_epoch=self._host_epoch,
                    durable_shutdown_confirmed=False,
                )
            self._state = HOST_STATE_STOPPED
            durable_confirmed = self._journal is None
            try:
                self._persist_host_state_required(shutdown_confirmed=True)
                durable_confirmed = True
            except Exception as exc:
                self._last_error = f"{HOST_JOURNAL_WRITE_FAILED}: {exc}"
                durable_confirmed = False
            return ResidentHostShutdownResult(
                schema=RESIDENT_APPLICATION_HOST_SHUTDOWN_SCHEMA,
                contract=RESIDENT_APPLICATION_HOST_CONTRACT,
                stopped=True,
                host_state=self._state,
                reason=HOST_SHUTDOWN_COMPLETE,
                active_run_id="",
                process_id=self._process_id,
                host_epoch=self._host_epoch,
                durable_shutdown_confirmed=durable_confirmed,
            )


__all__ = [
    "RESIDENT_APPLICATION_HOST_SCHEMA",
    "RESIDENT_APPLICATION_HOST_CONTRACT",
    "RESIDENT_APPLICATION_HOST_HEALTH_SCHEMA",
    "RESIDENT_APPLICATION_HOST_SUBMISSION_SCHEMA",
    "RESIDENT_APPLICATION_HOST_SHUTDOWN_SCHEMA",
    "HOST_STATE_STARTING",
    "HOST_STATE_IDLE",
    "HOST_STATE_RUNNING",
    "HOST_STATE_STOPPING",
    "HOST_STATE_QUARANTINED",
    "HOST_STATE_SHUTTING_DOWN",
    "HOST_STATE_STOPPED",
    "RESIDENT_APPLICATION_HOST_STATES",
    "HOST_BUSY",
    "HOST_QUARANTINED",
    "HOST_SHUTTING_DOWN",
    "HOST_STOPPED",
    "HOST_RUN_LAUNCH_FAILED",
    "HOST_RUN_EXECUTION_EXCEPTION",
    "HOST_JOURNAL_WRITE_FAILED",
    "HOST_SHUTDOWN_COMPLETE",
    "HOST_SHUTDOWN_TIMEOUT",
    "HOST_OBSERVATION_HANDOFF_FAILED",
    "ABORTED_HOST_RESTART",
    "ResidentHostSubmission",
    "ResidentHostShutdownResult",
    "ResidentHostHealth",
    "ResidentApplicationHost",
]
