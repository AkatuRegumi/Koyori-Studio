from __future__ import annotations

"""Typed application-level request ingress for the long-lived Resident host.

Phase 15D adds a bounded *request* surface above the already sealed Resident
Host lifecycle.  It deliberately does not add a RuntimePlan queue, Runner,
Executor, input backend, or durable mutable execution state.

Two request families are admitted:

``RUN_SAVED_BLUEPRINT``
    Translate typed run options into the existing
    :class:`CanonicalApplicationRunRequest` and submit it to the existing
    :class:`ResidentApplicationHost`.

``NATURAL_LANGUAGE_GOAL``
    Reuse the sealed Phase 14 authoring path (learned-library candidates first,
    sealed self-authoring fallback otherwise) to materialize a *normal Saved
    Blueprint v2*, then submit that saved Blueprint through the same Resident
    Host / CanonicalApplicationRunService path.

The inbox keeps only a bounded process-local submission history.  It never
persists raw Goal text, RuntimePlan state, Runner state, authorization,
InputOwnership, HWND, FrameLease, or a pending execution queue.  If the host is
busy, the request fails closed instead of waiting in a hidden queue.
"""

from collections import OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path
import threading
from hashlib import sha256
import time
import uuid
from typing import Any, Callable, Mapping, TypeAlias

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationRunRequest,
)
from automation_studio.goal_model_provider_host import (
    BoundedGoalModelProviderHost,
    create_default_bounded_goal_model_provider_host,
)
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost,
    create_default_bounded_external_integration_host,
)
from automation_studio.external_goal_model_provider_adapter import ExternalGoalModelProviderAdapter
from automation_studio.constrained_multi_stage_goal_decomposition import (
    DEFAULT_MAX_CONNECTIONS,
    DEFAULT_MAX_STAGES,
    MAX_GOAL_TEXT_LENGTH,
)
from automation_studio.bounded_capability_gap_replanning import DEFAULT_MAX_REVISIONS
from automation_studio.typed_advisor_escalation import (
    AdvisorConsultationBudget,
    DEFAULT_ADVISOR_TIMEOUT_MS,
    DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL,
    MAX_ADVISOR_TIMEOUT_MS,
    MAX_CONSULTATIONS_PER_ROOT_GOAL,
)
from automation_studio.resident_clarification import (
    CLARIFICATION_STATUS_PENDING,
    CLARIFICATION_STATUS_ANSWERED,
    CLARIFICATION_STATUS_SUPERSEDED,
    DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH,
    MAX_CLARIFICATION_CHAIN_DEPTH,
    ResidentClarificationHandoff,
    ResidentClarificationReplyResult,
    build_clarification_reply_goal_text,
    build_resident_clarification_handoff,
    mark_resident_clarification_answered,
    mark_resident_clarification_superseded,
    normalize_clarification_reply,
)
from automation_studio.resident_resolution_escalation import (
    RESOLUTION_STATUS_PENDING,
    RESOLUTION_STATUS_HUMAN_REQUIRED,
    ResidentResolutionEscalationHandoff,
    build_resolution_escalation_handoff,
    mark_resolution_higher_model_new_request,
    mark_resolution_human_required,
)
from automation_studio.resident_higher_model_resolution import (
    HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION,
    HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER,
    ResidentHigherModelResolutionPolicy,
    build_higher_model_resolution_goal_text,
    consult_higher_model_resolution,
    strict_higher_model_response,
)
from automation_studio.generalized_multi_stage_self_authoring_product import (
    GeneralizedMultiStageSelfAuthoringProductRequest,
    prepare_generalized_multi_stage_self_authoring_blueprint,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_application_host import (
    HOST_BUSY,
    HOST_QUARANTINED,
    HOST_SHUTTING_DOWN,
    HOST_STOPPED,
    ResidentApplicationHost,
    ResidentHostSubmission,
)
from automation_studio.self_authoring_ui_goal import (
    SelfAuthoringUiGoalError,
    SelfAuthoringUiGoalRequest,
    SelfAuthoringUiGoalResult,
    author_goal_to_new_blueprint,
)
from automation_studio.self_authoring_ui_learning import (
    learned_behavior_paths_for_goal_authoring,
)

RESIDENT_REQUEST_INBOX_SCHEMA = "resident_request_inbox_v0_1"
RESIDENT_REQUEST_INBOX_CONTRACT = (
    "typed_resident_requests_to_explicit_single_behavior_or_generalized_multi_stage_authoring_"
    "request_or_process_policy_bounded_typed_advisor_escalation_only_after_formal_unresolved_state_"
    "returns_only_to_existing_replanner_normal_saved_blueprint_then_existing_resident_host_canonical_"
    "run_typed_clarification_handoff_when_advisor_requests_user_input_no_runtimeplan_queue_no_runner_"
    "no_direct_input_no_durable_mutable_execution_clarification_reply_creates_distinct_new_request_root_chain_budget_stale_superseded_closure_and_terminal_external_resolution_handoff_and_one_bounded_protocol_neutral_external_or_local_higher_model_then_human_resolution_v0_9"
)
RESIDENT_REQUEST_SUBMISSION_SCHEMA = "resident_request_submission_v0_1"
RESIDENT_REQUEST_INBOX_HEALTH_SCHEMA = "resident_request_inbox_health_v0_1"

REQUEST_KIND_RUN_SAVED_BLUEPRINT = "RUN_SAVED_BLUEPRINT"
REQUEST_KIND_NATURAL_LANGUAGE_GOAL = "NATURAL_LANGUAGE_GOAL"
AUTHORING_MODE_SINGLE_BEHAVIOR = "SINGLE_BEHAVIOR"
AUTHORING_MODE_GENERALIZED_MULTI_STAGE = "GENERALIZED_MULTI_STAGE"
RESIDENT_GOAL_AUTHORING_MODES = {
    AUTHORING_MODE_SINGLE_BEHAVIOR,
    AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
}
RESIDENT_REQUEST_KINDS = {
    REQUEST_KIND_RUN_SAVED_BLUEPRINT,
    REQUEST_KIND_NATURAL_LANGUAGE_GOAL,
}

REQUEST_RUN_ACCEPTED = "REQUEST_RUN_ACCEPTED"
REQUEST_HOST_REJECTED = "REQUEST_HOST_REJECTED"
REQUEST_AUTHORING_FAILED = "REQUEST_AUTHORING_FAILED"
REQUEST_CLARIFICATION_REQUIRED = "REQUEST_CLARIFICATION_REQUIRED"
REQUEST_CLARIFICATION_REPLY_CREATED = "REQUEST_CLARIFICATION_REPLY_CREATED"
REQUEST_RESOLUTION_ESCALATION_REQUIRED = "REQUEST_RESOLUTION_ESCALATION_REQUIRED"
REQUEST_INBOX_BUSY = "REQUEST_INBOX_BUSY"
REQUEST_DUPLICATE_ID = "REQUEST_DUPLICATE_ID"
REQUEST_INVALID = "REQUEST_INVALID"

DEFAULT_REQUEST_HISTORY_RETENTION = 64

RESIDENT_ADVISOR_POLICY_SCHEMA = "resident_advisor_policy_v0_1"
ADVISOR_ACTIVATION_NONE = "NONE"
ADVISOR_ACTIVATION_REQUEST = "REQUEST"
ADVISOR_ACTIVATION_RESIDENT_POLICY = "RESIDENT_POLICY"


@dataclass(frozen=True, slots=True)
class ResidentAdvisorPolicy:
    """Process-local Resident policy for bounded autonomous advisor escalation.

    The policy does not itself consult a provider.  It only supplies bounded
    defaults when a generalized multi-stage Resident goal reaches the already
    sealed formal unresolved-replanning condition.  Provider output remains
    advisory-only and must return through the existing Phase16 replanner.
    """

    enabled: bool = False
    provider_id: str = ""
    model_id: str = ""
    timeout_ms: int = DEFAULT_ADVISOR_TIMEOUT_MS
    max_consultations: int = DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL
    schema: str = RESIDENT_ADVISOR_POLICY_SCHEMA

    def __post_init__(self) -> None:
        timeout_ms = int(self.timeout_ms)
        max_consultations = int(self.max_consultations)
        if timeout_ms < 1 or timeout_ms > MAX_ADVISOR_TIMEOUT_MS:
            raise ValueError("RESIDENT_ADVISOR_POLICY_TIMEOUT_INVALID")
        if max_consultations < 1 or max_consultations > MAX_CONSULTATIONS_PER_ROOT_GOAL:
            raise ValueError("RESIDENT_ADVISOR_POLICY_BUDGET_INVALID")
        if bool(self.enabled):
            if not _stable_text(self.provider_id):
                raise ValueError("RESIDENT_ADVISOR_POLICY_PROVIDER_ID_REQUIRED")
            if not _stable_text(self.model_id):
                raise ValueError("RESIDENT_ADVISOR_POLICY_MODEL_ID_REQUIRED")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "enabled": bool(self.enabled),
            "provider_id": _stable_text(self.provider_id),
            "model_id": _stable_text(self.model_id),
            "timeout_ms": int(self.timeout_ms),
            "max_consultations": int(self.max_consultations),
            "trigger_owned_by_formal_replanning_state": True,
            "provider_direct_execution": False,
            "blueprint_mutation": False,
            "runtime_plan_generation": False,
            "runner_creation": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_write": False,
        }


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _new_request_id() -> str:
    return f"resident.request.{uuid.uuid4().hex}"


@dataclass(frozen=True, slots=True)
class ResidentRunOptions:
    """Application-facing run options only; no runtime implementation choices."""

    max_steps: int | None = None
    run_timeout_ms: int | None = None
    self_check: bool = False
    skip_wait: bool = False
    execution_mode: str = APPLICATION_MODE_DRY_RUN
    operator_confirmed_real_input: bool = False
    operator_confirmed_target_preparation: bool = False
    emergency_stop_armed: bool = False
    human_takeover_priority: bool = False
    requested_run_id: str = ""
    source_surface: str = "resident_request_inbox"
    task_id: str = ""
    goal_ref: str = ""
    goal_revision: str = ""
    event_retention: int = 64
    training_enabled: bool | None = None

    def to_canonical_request(self, project_path: str | Path) -> CanonicalApplicationRunRequest:
        return CanonicalApplicationRunRequest(
            project_path=project_path,
            max_steps=self.max_steps,
            run_timeout_ms=self.run_timeout_ms,
            self_check=bool(self.self_check),
            skip_wait=bool(self.skip_wait),
            execution_mode=str(self.execution_mode),
            operator_confirmed_real_input=bool(self.operator_confirmed_real_input),
            operator_confirmed_target_preparation=bool(
                self.operator_confirmed_target_preparation
            ),
            emergency_stop_armed=bool(self.emergency_stop_armed),
            human_takeover_priority=bool(self.human_takeover_priority),
            requested_run_id=str(self.requested_run_id or ""),
            source_surface=str(self.source_surface or "resident_request_inbox"),
            task_id=self.task_id, goal_ref=self.goal_ref, goal_revision=self.goal_revision,
            event_retention=int(self.event_retention),
            training_enabled=self.training_enabled,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_steps": self.max_steps,
            "run_timeout_ms": self.run_timeout_ms,
            "self_check": bool(self.self_check),
            "skip_wait": bool(self.skip_wait),
            "execution_mode": str(self.execution_mode),
            "operator_confirmed_real_input": bool(self.operator_confirmed_real_input),
            "operator_confirmed_target_preparation": bool(
                self.operator_confirmed_target_preparation
            ),
            "emergency_stop_armed": bool(self.emergency_stop_armed),
            "human_takeover_priority": bool(self.human_takeover_priority),
            "requested_run_id": str(self.requested_run_id or ""),
            "source_surface": str(self.source_surface or ""),
            "event_retention": int(self.event_retention),
            "task_id": self.task_id, "goal_ref": self.goal_ref, "goal_revision": self.goal_revision,
            "training_enabled": self.training_enabled,
        }


@dataclass(frozen=True, slots=True)
class ResidentRunSavedBlueprintRequest:
    project_path: str | Path
    run: ResidentRunOptions = field(default_factory=ResidentRunOptions)
    request_id: str = ""
    kind: str = REQUEST_KIND_RUN_SAVED_BLUEPRINT
    request_admission_check: Callable[[], None] | None = field(default=None, repr=False, compare=False)
    execution_admission_check: Callable[[], None] | None = field(default=None, repr=False, compare=False)
    input_dispatch_admission_check: Callable[[Any, float], Any] | None = field(default=None, repr=False, compare=False)
    desktop_handoff_window_check: Callable[[Any], str] | None = field(default=None, repr=False, compare=False)
    strategy_memory_commit_authorized: bool = True
    player1_activity_takeover_required: bool = False
    resumed_from_run_id: str = ""
    training_enabled: bool | None = None

    def normalized_request_id(self) -> str:
        return _stable_text(self.request_id) or _new_request_id()


@dataclass(frozen=True, slots=True)
class ResidentNaturalLanguageGoalRequest:
    seed_blueprint_path: str | Path
    target_blueprint_path: str | Path
    raw_goal_text: str
    locale: str
    run: ResidentRunOptions = field(default_factory=ResidentRunOptions)
    # The Resident request must select the authoring family explicitly.  The
    # product does not infer multi-stage execution from text length or wording.
    authoring_mode: str = AUTHORING_MODE_SINGLE_BEHAVIOR
    # ``None`` means use the indexed Learned Behavior Library.  For the sealed
    # single-behavior path these are Phase14 reuse candidates.  For generalized
    # multi-stage authoring the same durable library may be exposed only as
    # read-only capability Blueprint candidates.
    learned_behavior_paths: tuple[str | Path, ...] | None = None
    capability_blueprint_paths: tuple[str | Path, ...] | None = None
    # Optional caller-owned authoring constraint. When present, these capability
    # ids are pinned to stage_01..stage_N and the model may not override them.
    required_stage_capability_ids: tuple[str, ...] = ()
    project_name: str = "Resident Generalized Multi-stage Goal"
    provider_id: str = ""
    model_id: str = ""
    provider_timeout_ms: int = 5_000
    max_stages: int = DEFAULT_MAX_STAGES
    max_connections: int = DEFAULT_MAX_CONNECTIONS
    max_revisions: int = DEFAULT_MAX_REVISIONS
    # Phase 18A remains request-opt-in; Phase 18C may additionally supply a
    # process-level ResidentAdvisorPolicy.  The request can explicitly suppress
    # that inherited policy without changing the older request-opt-in path.
    enable_advisor_escalation: bool = False
    disable_resident_advisor_policy: bool = False
    advisor_provider_id: str = ""
    advisor_model_id: str = ""
    advisor_timeout_ms: int = DEFAULT_ADVISOR_TIMEOUT_MS
    max_consultations: int = DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL
    # Internal-only provenance for a NEW request created from a clarification
    # reply. These fields are never admitted from the generic submit-goal
    # control payload and carry hashes/ids only, never the reply text.
    clarification_parent_request_id: str = ""
    clarification_id: str = ""
    clarification_reply_sha256: str = ""
    clarification_reply_applied: bool = False
    clarification_chain_id: str = ""
    clarification_root_request_id: str = ""
    clarification_chain_depth: int = 0
    clarification_max_chain_depth: int = DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH
    clarification_prior_id: str = ""
    request_id: str = ""
    kind: str = REQUEST_KIND_NATURAL_LANGUAGE_GOAL

    def normalized_request_id(self) -> str:
        return _stable_text(self.request_id) or _new_request_id()


ResidentRequest: TypeAlias = (
    ResidentRunSavedBlueprintRequest | ResidentNaturalLanguageGoalRequest
)


@dataclass(frozen=True)
class ResidentRequestSubmission:
    request_id: str
    kind: str
    accepted: bool
    reason: str
    submitted_at_ms: int
    run_id: str = ""
    host_state: str = ""
    canonical_error_code: str = ""
    authored_blueprint_path: str = ""
    authoring_mode: str = ""
    authoring_request_id: str = ""
    learned_candidate_count: int = 0
    capability_candidate_count: int = 0
    decomposition_performed: bool = False
    bounded_replanning_performed: bool = False
    replanning_revisions_used: int = 0
    advisor_escalation_performed: bool = False
    advisor_consultations_used: int = 0
    advisor_trigger: str = ""
    advisor_activation_source: str = ADVISOR_ACTIVATION_NONE
    clarification_parent_request_id: str = ""
    clarification_id: str = ""
    clarification_reply_sha256: str = ""
    clarification_reply_applied: bool = False
    clarification_chain_id: str = ""
    clarification_root_request_id: str = ""
    clarification_chain_depth: int = 0
    clarification_max_chain_depth: int = DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH
    clarification_prior_id: str = ""
    clarification_required: bool = False
    clarification_handoff: Mapping[str, Any] = field(default_factory=dict)
    resolution_escalation_required: bool = False
    resolution_escalation_handoff: Mapping[str, Any] = field(default_factory=dict)
    authoring_completed: bool = False
    queued: bool = False
    detail: str = ""
    host_submission: Mapping[str, Any] = field(default_factory=dict)
    schema: str = RESIDENT_REQUEST_SUBMISSION_SCHEMA
    contract: str = RESIDENT_REQUEST_INBOX_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": str(self.request_id),
            "kind": str(self.kind),
            "accepted": bool(self.accepted),
            "reason": str(self.reason),
            "submitted_at_ms": int(self.submitted_at_ms),
            "run_id": str(self.run_id),
            "host_state": str(self.host_state),
            "canonical_error_code": str(self.canonical_error_code),
            "authored_blueprint_path": str(self.authored_blueprint_path),
            "authoring_mode": str(self.authoring_mode),
            "authoring_request_id": str(self.authoring_request_id),
            "learned_candidate_count": int(self.learned_candidate_count),
            "capability_candidate_count": int(self.capability_candidate_count),
            "decomposition_performed": bool(self.decomposition_performed),
            "bounded_replanning_performed": bool(self.bounded_replanning_performed),
            "replanning_revisions_used": int(self.replanning_revisions_used),
            "advisor_escalation_performed": bool(self.advisor_escalation_performed),
            "advisor_consultations_used": int(self.advisor_consultations_used),
            "advisor_trigger": str(self.advisor_trigger),
            "advisor_activation_source": str(self.advisor_activation_source),
            "advisor_response_persisted": False,
            "clarification_parent_request_id": str(self.clarification_parent_request_id),
            "clarification_id": str(self.clarification_id),
            "clarification_reply_sha256": str(self.clarification_reply_sha256),
            "clarification_reply_applied": bool(self.clarification_reply_applied),
            "clarification_reply_text_persisted": False,
            "clarification_chain_id": str(self.clarification_chain_id),
            "clarification_root_request_id": str(self.clarification_root_request_id),
            "clarification_chain_depth": int(self.clarification_chain_depth),
            "clarification_max_chain_depth": int(self.clarification_max_chain_depth),
            "clarification_prior_id": str(self.clarification_prior_id),
            "clarification_required": bool(self.clarification_required),
            "clarification_handoff": dict(self.clarification_handoff or {}),
            "resolution_escalation_required": bool(self.resolution_escalation_required),
            "resolution_escalation_handoff": dict(self.resolution_escalation_handoff or {}),
            "authoring_completed": bool(self.authoring_completed),
            "queued": bool(self.queued),
            "detail": str(self.detail),
            "host_submission": dict(self.host_submission or {}),
            "runtime_plan_persisted": False,
            "mutable_execution_persisted": False,
            "raw_goal_text_persisted": False,
            "direct_input_authority": False,
        }


@dataclass(frozen=True)
class ResidentRequestInboxHealth:
    history_count: int
    history_retention: int
    processing_request: bool
    pending_clarification_count: int = 0
    pending_resolution_escalation_count: int = 0
    advisor_policy: Mapping[str, Any] = field(default_factory=dict)
    higher_model_resolution_policy: Mapping[str, Any] = field(default_factory=dict)
    external_integration: Mapping[str, Any] = field(default_factory=dict)
    host: Mapping[str, Any] = field(default_factory=dict)
    schema: str = RESIDENT_REQUEST_INBOX_HEALTH_SCHEMA
    contract: str = RESIDENT_REQUEST_INBOX_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "history_count": int(self.history_count),
            "history_retention": int(self.history_retention),
            "processing_request": bool(self.processing_request),
            "pending_clarification_count": int(self.pending_clarification_count),
            "pending_resolution_escalation_count": int(self.pending_resolution_escalation_count),
            "request_inbox_enabled": True,
            "request_queue_enabled": False,
            "durable_request_queue_enabled": False,
            "runtime_plan_queue_enabled": False,
            "mutable_execution_persistence_enabled": False,
            "advisor_policy": dict(self.advisor_policy or {}),
            "higher_model_resolution_policy": dict(self.higher_model_resolution_policy or {}),
            "external_integration": dict(self.external_integration or {}),
            "host": dict(self.host or {}),
        }


GoalAuthorer = Callable[..., SelfAuthoringUiGoalResult]
LearnedBehaviorPathProvider = Callable[[], tuple[Path, ...]]
NowMs = Callable[[], int]


REQUEST_MATERIALIZING = "REQUEST_MATERIALIZING"
REQUEST_CANCELLED = "REQUEST_CANCELLED"
REQUEST_CANCEL_REQUESTED = "REQUEST_CANCEL_REQUESTED"


class _RequestCancelled(ValueError):
    pass


class ResidentRequestInbox:
    """Bounded process-local typed request ingress for one Resident host.

    Request processing itself is intentionally non-queued.  A second concurrent
    request receives ``REQUEST_INBOX_BUSY`` rather than waiting behind a hidden
    application queue.  Canonical run concurrency remains owned by the wrapped
    ``ResidentApplicationHost`` / ``CanonicalApplicationRunService``.
    """

    def __init__(
        self,
        host: ResidentApplicationHost,
        *,
        registry: NodeRegistry | None = None,
        provider_host: BoundedGoalModelProviderHost | None = None,
        external_integration_host: BoundedExternalIntegrationHost | None = None,
        project_root: str | Path | None = None,
        advisor_policy: ResidentAdvisorPolicy | None = None,
        higher_model_resolution_policy: ResidentHigherModelResolutionPolicy | None = None,
        goal_authorer: GoalAuthorer = author_goal_to_new_blueprint,
        learned_behavior_path_provider: LearnedBehaviorPathProvider = learned_behavior_paths_for_goal_authoring,
        history_retention: int = DEFAULT_REQUEST_HISTORY_RETENTION,
        max_clarification_chain_depth: int = DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH,
        now_ms: NowMs | None = None,
    ) -> None:
        if int(history_retention) <= 0:
            raise ValueError("RESIDENT_REQUEST_HISTORY_RETENTION_INVALID")
        if int(max_clarification_chain_depth) < 1 or int(max_clarification_chain_depth) > MAX_CLARIFICATION_CHAIN_DEPTH:
            raise ValueError("RESIDENT_CLARIFICATION_CHAIN_BUDGET_INVALID")
        self._host = host
        self._registry = registry or default_registry()
        self._provider_host = provider_host
        self._external_integration_host = external_integration_host
        self._project_root = project_root
        self._advisor_policy = advisor_policy or ResidentAdvisorPolicy()
        self._higher_model_resolution_policy = higher_model_resolution_policy or ResidentHigherModelResolutionPolicy()
        self._goal_authorer = goal_authorer
        self._learned_behavior_path_provider = learned_behavior_path_provider
        self._history_retention = int(history_retention)
        self._max_clarification_chain_depth = int(max_clarification_chain_depth)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._history_lock = threading.RLock()
        self._processing_lock = threading.Lock()
        self._processing_request = False
        self._processing_request_id = ""
        self._history: OrderedDict[str, ResidentRequestSubmission] = OrderedDict()
        self._clarification_lock = threading.RLock()
        # Private process-local continuation capsules are bounded by inbox
        # history. They may retain the original Goal only in memory so a later
        # user reply can create a NEW request without persisting raw Goal text.
        self._clarification_continuations: OrderedDict[str, ResidentNaturalLanguageGoalRequest] = OrderedDict()
        # Terminal escalation continuations are also process-local only. They retain
        # the blocked Goal just long enough for one separately-authorized higher-model
        # advisory attempt; no durable execution state or hidden queue is created.
        self._resolution_lock = threading.RLock()
        self._resolution_continuations: OrderedDict[str, ResidentNaturalLanguageGoalRequest] = OrderedDict()
        # Shared process-local root-goal budget prevents repeated Resident
        # requests from turning Advisor escalation into an unbounded loop.
        self._advisor_consultation_budget = AdvisorConsultationBudget(
            max_per_root_goal=MAX_CONSULTATIONS_PER_ROOT_GOAL
        )

    def _record(self, result: ResidentRequestSubmission) -> ResidentRequestSubmission:
        evicted_clarification_ids: list[str] = []
        evicted_resolution_ids: list[str] = []
        with self._history_lock:
            previous = self._history.get(result.request_id)
            if previous is not None and previous.reason in {REQUEST_CANCELLED, REQUEST_CANCEL_REQUESTED}:
                return previous
            if previous is not None and previous.reason == REQUEST_MATERIALIZING and result.reason == REQUEST_INBOX_BUSY:
                return result
            self._history[result.request_id] = result
            self._history.move_to_end(result.request_id)
            while len(self._history) > self._history_retention:
                old_id = next(key for key in self._history if key != self._processing_request_id)
                old = self._history.pop(old_id)
                payload = old.clarification_handoff if isinstance(old.clarification_handoff, Mapping) else {}
                clarification_id = str(payload.get("clarification_id", "") or "")
                if clarification_id:
                    evicted_clarification_ids.append(clarification_id)
                resolution_payload = old.resolution_escalation_handoff if isinstance(old.resolution_escalation_handoff, Mapping) else {}
                escalation_id = str(resolution_payload.get("escalation_id", "") or "")
                if escalation_id:
                    evicted_resolution_ids.append(escalation_id)
        if evicted_clarification_ids:
            with self._clarification_lock:
                for clarification_id in evicted_clarification_ids:
                    self._clarification_continuations.pop(clarification_id, None)
        if evicted_resolution_ids:
            with self._resolution_lock:
                for escalation_id in evicted_resolution_ids:
                    self._resolution_continuations.pop(escalation_id, None)
        return result

    def _seen(self, request_id: str) -> bool:
        with self._history_lock:
            return request_id in self._history

    def _submission(
        self,
        *,
        request_id: str,
        kind: str,
        accepted: bool,
        reason: str,
        host_submission: ResidentHostSubmission | None = None,
        authored_blueprint_path: str | Path = "",
        authoring_mode: str = "",
        authoring_request_id: str = "",
        learned_candidate_count: int = 0,
        capability_candidate_count: int = 0,
        decomposition_performed: bool = False,
        bounded_replanning_performed: bool = False,
        replanning_revisions_used: int = 0,
        advisor_escalation_performed: bool = False,
        advisor_consultations_used: int = 0,
        advisor_trigger: str = "",
        advisor_activation_source: str = ADVISOR_ACTIVATION_NONE,
        clarification_parent_request_id: str = "",
        clarification_id: str = "",
        clarification_reply_sha256: str = "",
        clarification_reply_applied: bool = False,
        clarification_chain_id: str = "",
        clarification_root_request_id: str = "",
        clarification_chain_depth: int = 0,
        clarification_max_chain_depth: int = DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH,
        clarification_prior_id: str = "",
        clarification_handoff: ResidentClarificationHandoff | Mapping[str, Any] | None = None,
        resolution_escalation_handoff: ResidentResolutionEscalationHandoff | Mapping[str, Any] | None = None,
        authoring_completed: bool = False,
        detail: str = "",
    ) -> ResidentRequestSubmission:
        host_payload = host_submission.to_dict() if host_submission is not None else {}
        if isinstance(clarification_handoff, ResidentClarificationHandoff):
            clarification_payload = clarification_handoff.to_dict()
        elif isinstance(clarification_handoff, Mapping):
            clarification_payload = dict(clarification_handoff)
        else:
            clarification_payload = {}
        if isinstance(resolution_escalation_handoff, ResidentResolutionEscalationHandoff):
            resolution_payload = resolution_escalation_handoff.to_dict()
        elif isinstance(resolution_escalation_handoff, Mapping):
            resolution_payload = dict(resolution_escalation_handoff)
        else:
            resolution_payload = {}
        return ResidentRequestSubmission(
            request_id=str(request_id),
            kind=str(kind),
            accepted=bool(accepted),
            reason=str(reason),
            submitted_at_ms=int(self._now_ms()),
            run_id=(str(host_submission.run_id) if host_submission is not None else ""),
            host_state=(str(host_submission.host_state) if host_submission is not None else str(self._host.health().state)),
            canonical_error_code=(
                str(host_submission.canonical_error_code)
                if host_submission is not None
                else ""
            ),
            authored_blueprint_path=(
                Path(authored_blueprint_path).expanduser().resolve(strict=False).as_posix()
                if authored_blueprint_path
                else ""
            ),
            authoring_mode=str(authoring_mode),
            authoring_request_id=str(authoring_request_id),
            learned_candidate_count=int(learned_candidate_count),
            capability_candidate_count=int(capability_candidate_count),
            decomposition_performed=bool(decomposition_performed),
            bounded_replanning_performed=bool(bounded_replanning_performed),
            replanning_revisions_used=int(replanning_revisions_used),
            advisor_escalation_performed=bool(advisor_escalation_performed),
            advisor_consultations_used=int(advisor_consultations_used),
            advisor_trigger=str(advisor_trigger),
            advisor_activation_source=str(advisor_activation_source),
            clarification_parent_request_id=str(clarification_parent_request_id),
            clarification_id=str(clarification_id),
            clarification_reply_sha256=str(clarification_reply_sha256),
            clarification_reply_applied=bool(clarification_reply_applied),
            clarification_chain_id=str(clarification_chain_id),
            clarification_root_request_id=str(clarification_root_request_id),
            clarification_chain_depth=int(clarification_chain_depth),
            clarification_max_chain_depth=int(clarification_max_chain_depth),
            clarification_prior_id=str(clarification_prior_id),
            clarification_required=bool(clarification_payload),
            clarification_handoff=clarification_payload,
            resolution_escalation_required=bool(resolution_payload),
            resolution_escalation_handoff=resolution_payload,
            authoring_completed=bool(authoring_completed),
            queued=False,
            detail=str(detail or ""),
            host_submission=host_payload,
        )

    def submit(self, request: ResidentRequest) -> ResidentRequestSubmission:
        if not isinstance(
            request,
            (ResidentRunSavedBlueprintRequest, ResidentNaturalLanguageGoalRequest),
        ):
            request_id = _new_request_id()
            return self._record(
                self._submission(
                    request_id=request_id,
                    kind="",
                    accepted=False,
                    reason=REQUEST_INVALID,
                    detail=f"unsupported request type: {type(request).__name__}",
                )
            )

        request_id = request.normalized_request_id()
        if self._seen(request_id):
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=REQUEST_DUPLICATE_ID,
                detail="request_id already exists in bounded Resident inbox history",
            )

        if not self._processing_lock.acquire(blocking=False):
            return self._record(
                self._submission(
                    request_id=request_id,
                    kind=request.kind,
                    accepted=False,
                    reason=REQUEST_INBOX_BUSY,
                    detail="Resident inbox does not queue concurrent request materialization",
                )
            )

        self._processing_request = True
        self._processing_request_id = request_id
        if self._seen(request_id):
            self._processing_request = False
            self._processing_request_id = ""
            self._processing_lock.release()
            return self._submission(request_id=request_id, kind=request.kind, accepted=False, reason=REQUEST_DUPLICATE_ID)
        self._record(self._submission(
            request_id=request_id, kind=request.kind, accepted=False, reason=REQUEST_MATERIALIZING,
        ))
        recorded: ResidentRequestSubmission
        try:
            if isinstance(request, ResidentRunSavedBlueprintRequest):
                recorded = self._record(self._submit_saved_blueprint(request_id, request))
            else:
                result = self._submit_natural_language_goal(request_id, request)
                result = replace(
                    result,
                    clarification_parent_request_id=str(request.clarification_parent_request_id or ""),
                    clarification_id=str(request.clarification_id or ""),
                    clarification_reply_sha256=str(request.clarification_reply_sha256 or ""),
                    clarification_reply_applied=bool(request.clarification_reply_applied),
                    clarification_chain_id=str(request.clarification_chain_id or result.clarification_chain_id or ""),
                    clarification_root_request_id=str(request.clarification_root_request_id or result.clarification_root_request_id or ""),
                    clarification_chain_depth=int(request.clarification_chain_depth or result.clarification_chain_depth),
                    clarification_max_chain_depth=int(request.clarification_max_chain_depth or result.clarification_max_chain_depth),
                    clarification_prior_id=str(request.clarification_prior_id or result.clarification_prior_id or ""),
                )
                recorded = self._record(result)
        except _RequestCancelled:
            recorded = self.snapshot(request_id)
            assert recorded is not None
        finally:
            self._processing_request = False
            self._processing_request_id = ""
            self._processing_lock.release()

        # Phase18G: only after the blocked request is fully recorded and the
        # non-queueing inbox lock is released may a process-level policy consume
        # one terminal escalation.  This avoids recursive admission under the
        # same lock and makes the higher-model continuation a DISTINCT request.
        if (
            isinstance(request, ResidentNaturalLanguageGoalRequest)
            and recorded.reason == REQUEST_RESOLUTION_ESCALATION_REQUIRED
            and self._higher_model_resolution_policy.enabled
        ):
            payload = recorded.resolution_escalation_handoff
            escalation_id = str(payload.get("escalation_id", "") or "") if isinstance(payload, Mapping) else ""
            if escalation_id:
                self.resolve_resolution_escalation(escalation_id)
                refreshed = self.snapshot(request_id)
                if refreshed is not None:
                    return refreshed
        return recorded

    def _submit_owned_run(self, request_id: str, request: CanonicalApplicationRunRequest):
        # Same inbox history lock decides cancellation versus application handoff.
        # The returned run identity is still exclusively owned by the existing host.
        with self._history_lock:
            parent = self._history.get(request_id)
            if parent is not None and parent.reason in {REQUEST_CANCELLED, REQUEST_CANCEL_REQUESTED}:
                raise _RequestCancelled(REQUEST_CANCELLED)
            submission = self._host.submit(request)
            if parent is not None and submission.accepted:
                self._history[request_id] = replace(
                    parent, accepted=True, reason=REQUEST_RUN_ACCEPTED, run_id=submission.run_id,
                )
            return submission

    def cancel_request(self, request_id: str, *, reason: str = "local_cancel") -> dict[str, Any]:
        wanted = str(request_id or "").strip()
        clarification_id = escalation_id = ""
        with self._history_lock:
            record = self._history.get(wanted)
            if record is None or record.reason in {REQUEST_CANCELLED, REQUEST_CANCEL_REQUESTED}:
                return {"accepted": False, "request_id": wanted, "terminal_confirmed": False}
            if record.run_id:
                view = self._host.snapshot(record.run_id)
                if view is not None and view.terminal:
                    return {"accepted": False, "request_id": wanted, "run_id": record.run_id, "terminal_confirmed": True}
                response = self._host.command(record.run_id, "cancel", reason=str(reason))
                if not response.accepted:
                    return {"accepted": False, "request_id": wanted, "run_id": record.run_id, "terminal_confirmed": False}
            else:
                clarification_pending = (
                    isinstance(record.clarification_handoff, Mapping)
                    and record.clarification_handoff.get("status") == CLARIFICATION_STATUS_PENDING
                )
                resolution_pending = (
                    isinstance(record.resolution_escalation_handoff, Mapping)
                    and record.resolution_escalation_handoff.get("status") == RESOLUTION_STATUS_PENDING
                )
                if record.reason != REQUEST_MATERIALIZING and not clarification_pending and not resolution_pending:
                    return {"accepted": False, "request_id": wanted, "terminal_confirmed": True}
            clarification = record.clarification_handoff
            resolution = record.resolution_escalation_handoff
            if isinstance(clarification, Mapping) and clarification.get("clarification_id"):
                handoff = self._handoff_from_payload(clarification)
                clarification_id = handoff.clarification_id
                clarification = mark_resident_clarification_superseded(handoff).to_dict()
            if isinstance(resolution, Mapping) and resolution.get("escalation_id"):
                handoff = self._resolution_from_payload(resolution)
                escalation_id = handoff.escalation_id
                resolution = mark_resolution_human_required(
                    handoff, reason=REQUEST_CANCELLED, resolved_at_ms=int(self._now_ms()),
                    higher_model_attempted=False,
                ).to_dict()
            self._history[wanted] = replace(
                record, reason=REQUEST_CANCEL_REQUESTED if record.run_id else REQUEST_CANCELLED,
                clarification_handoff=clarification, resolution_escalation_handoff=resolution,
            )
        if clarification_id:
            with self._clarification_lock:
                self._clarification_continuations.pop(clarification_id, None)
        if escalation_id:
            with self._resolution_lock:
                self._resolution_continuations.pop(escalation_id, None)
        return {"accepted": True, "request_id": wanted, "run_id": record.run_id,
                "terminal_confirmed": False, "cleanup_confirmed": False}

    def _continuation_pending(self, request_id: str, handoff_id: str, *, resolution: bool = False) -> bool:
        parent = self._history.get(request_id)
        if parent is None or parent.reason in {REQUEST_CANCELLED, REQUEST_CANCEL_REQUESTED}:
            return False
        payload = parent.resolution_escalation_handoff if resolution else parent.clarification_handoff
        return isinstance(payload, Mapping) and payload.get("status") == (
            RESOLUTION_STATUS_PENDING if resolution else CLARIFICATION_STATUS_PENDING
        ) and payload.get("escalation_id" if resolution else "clarification_id") == handoff_id

    def _submit_saved_blueprint(
        self,
        request_id: str,
        request: ResidentRunSavedBlueprintRequest,
    ) -> ResidentRequestSubmission:
        canonical_request = request.run.to_canonical_request(request.project_path)
        if request.request_admission_check is not None:
            # Run outside the history lock so IC2 cancellation can win before
            # the existing atomic request-to-application handoff.
            try:
                request.request_admission_check()
            except Exception as exc:
                return self._submission(
                    request_id=request_id, kind=request.kind, accepted=False,
                    reason=REQUEST_INVALID, detail=str(exc),
                )
        effective_training_enabled = (
            request.training_enabled
            if request.training_enabled is not None
            else request.run.training_enabled
        )
        canonical_request = replace(
            canonical_request, execution_admission_check=request.execution_admission_check,
            input_dispatch_admission_check=request.input_dispatch_admission_check,
            desktop_handoff_window_check=request.desktop_handoff_window_check,
            strategy_memory_commit_authorized=request.strategy_memory_commit_authorized,
            player1_activity_takeover_required=request.player1_activity_takeover_required,
            resumed_from_run_id=request.resumed_from_run_id,
            training_enabled=effective_training_enabled,
        )
        host_submission = self._submit_owned_run(request_id, canonical_request)
        return self._submission(
            request_id=request_id,
            kind=request.kind,
            accepted=host_submission.accepted,
            reason=(REQUEST_RUN_ACCEPTED if host_submission.accepted else REQUEST_HOST_REJECTED),
            host_submission=host_submission,
            authored_blueprint_path=request.project_path,
            authoring_completed=False,
            detail=("" if host_submission.accepted else host_submission.reason),
        )

    def _submit_natural_language_goal(
        self,
        request_id: str,
        request: ResidentNaturalLanguageGoalRequest,
    ) -> ResidentRequestSubmission:
        # Convenience preflight only.  The canonical host remains the final
        # admission authority and is checked again after authoring.
        host_health = self._host.health()
        if not host_health.accepting_submissions or host_health.active_run_id:
            reason = (
                HOST_QUARANTINED
                if host_health.state == "QUARANTINED"
                else HOST_SHUTTING_DOWN
                if host_health.state == "SHUTTING_DOWN"
                else HOST_STOPPED
                if host_health.state == "STOPPED"
                else HOST_BUSY
            )
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=REQUEST_HOST_REJECTED,
                detail=reason,
            )

        authoring_mode = _stable_text(request.authoring_mode) or AUTHORING_MODE_SINGLE_BEHAVIOR
        if authoring_mode not in RESIDENT_GOAL_AUTHORING_MODES:
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=REQUEST_INVALID,
                authoring_mode=authoring_mode,
                detail=f"unsupported authoring_mode: {authoring_mode}",
            )

        if authoring_mode == AUTHORING_MODE_GENERALIZED_MULTI_STAGE:
            return self._submit_generalized_multi_stage_goal(request_id, request)

        try:
            if request.learned_behavior_paths is None:
                learned_paths = tuple(self._learned_behavior_path_provider())
            else:
                learned_paths = tuple(
                    Path(item).expanduser().resolve(strict=False)
                    for item in request.learned_behavior_paths
                )
            authoring = self._goal_authorer(
                SelfAuthoringUiGoalRequest(
                    seed_blueprint_path=Path(request.seed_blueprint_path),
                    target_blueprint_path=Path(request.target_blueprint_path),
                    raw_goal_text=str(request.raw_goal_text),
                    locale=str(request.locale),
                    learned_behavior_paths=learned_paths,
                    request_id=request_id,
                ),
                self._registry,
                provider_host=self._provider_host,
                project_root=self._project_root,
            )
        except Exception as exc:
            if isinstance(exc, SelfAuthoringUiGoalError):
                detail = f"{exc.code}: {exc.detail}" if exc.detail else exc.code
            else:
                detail = f"{type(exc).__name__}: {exc}"
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=REQUEST_AUTHORING_FAILED,
                authoring_mode=authoring_mode,
                learned_candidate_count=(
                    len(learned_paths) if "learned_paths" in locals() else 0
                ),
                detail=detail,
            )

        canonical_request = request.run.to_canonical_request(authoring.saved_path)
        host_submission = self._submit_owned_run(request_id, canonical_request)
        return self._submission(
            request_id=request_id,
            kind=request.kind,
            accepted=host_submission.accepted,
            reason=(REQUEST_RUN_ACCEPTED if host_submission.accepted else REQUEST_HOST_REJECTED),
            host_submission=host_submission,
            authored_blueprint_path=authoring.saved_path,
            authoring_mode=authoring.mode,
            authoring_request_id=authoring.request_id,
            learned_candidate_count=len(learned_paths),
            authoring_completed=True,
            detail=("" if host_submission.accepted else host_submission.reason),
        )

    def _submit_generalized_multi_stage_goal(
        self,
        request_id: str,
        request: ResidentNaturalLanguageGoalRequest,
    ) -> ResidentRequestSubmission:
        """Prepare Phase16 multi-stage authoring, then hand execution to Resident.

        The preparation helper is authoring-only.  It must never reserve or
        execute a canonical run because ResidentApplicationHost owns cruise
        yield, active execution, terminal cleanup, and safe cruise resume.
        """

        provider_id = _stable_text(request.provider_id)
        model_id = _stable_text(request.model_id)
        if not provider_id or not model_id:
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=REQUEST_AUTHORING_FAILED,
                authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
                detail="GENERALIZED_MULTI_STAGE_PROVIDER_ID_MODEL_ID_REQUIRED",
            )

        host = self._provider_host
        if host is None:
            try:
                host = create_default_bounded_goal_model_provider_host(
                    project_root=self._project_root
                )
            except Exception as exc:
                return self._submission(
                    request_id=request_id,
                    kind=request.kind,
                    accepted=False,
                    reason=REQUEST_AUTHORING_FAILED,
                    authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
                    detail=f"GOAL_MODEL_PROVIDER_HOST_CREATE_FAILED: {type(exc).__name__}: {exc}",
                )
        diagnostics = host.diagnostics()
        if diagnostics.get("registry_blocked") is True:
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=REQUEST_AUTHORING_FAILED,
                authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
                detail=f"GOAL_MODEL_PROVIDER_REGISTRY_BLOCKED: {diagnostics.get('registry_error', '')}",
            )
        provider = host.resolve(provider_id, model_id)
        if provider is None:
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=REQUEST_AUTHORING_FAILED,
                authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
                detail=f"GOAL_MODEL_PROVIDER_NOT_REGISTERED: {provider_id}/{model_id}",
            )

        advisor_provider = None
        advisor_activation_source = ADVISOR_ACTIVATION_NONE
        request_advisor_enabled = bool(request.enable_advisor_escalation)
        policy_advisor_enabled = bool(
            self._advisor_policy.enabled and not request.disable_resident_advisor_policy
        )
        effective_advisor_enabled = bool(request_advisor_enabled or policy_advisor_enabled)
        if request_advisor_enabled:
            advisor_activation_source = ADVISOR_ACTIVATION_REQUEST
            advisor_provider_id = _stable_text(request.advisor_provider_id)
            advisor_model_id = _stable_text(request.advisor_model_id)
            advisor_timeout_ms = int(request.advisor_timeout_ms)
            max_consultations = int(request.max_consultations)
        elif policy_advisor_enabled:
            advisor_activation_source = ADVISOR_ACTIVATION_RESIDENT_POLICY
            advisor_provider_id = _stable_text(self._advisor_policy.provider_id)
            advisor_model_id = _stable_text(self._advisor_policy.model_id)
            advisor_timeout_ms = int(self._advisor_policy.timeout_ms)
            max_consultations = int(self._advisor_policy.max_consultations)
        else:
            advisor_provider_id = ""
            advisor_model_id = ""
            advisor_timeout_ms = int(request.advisor_timeout_ms)
            max_consultations = int(request.max_consultations)

        if effective_advisor_enabled:
            if not advisor_provider_id or not advisor_model_id:
                return self._submission(
                    request_id=request_id,
                    kind=request.kind,
                    accepted=False,
                    reason=REQUEST_AUTHORING_FAILED,
                    authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
                    advisor_activation_source=advisor_activation_source,
                    detail="PHASE18_ADVISOR_PROVIDER_ID_MODEL_ID_REQUIRED",
                )
            advisor_provider = host.resolve(advisor_provider_id, advisor_model_id)
            if advisor_provider is None:
                return self._submission(
                    request_id=request_id,
                    kind=request.kind,
                    accepted=False,
                    reason=REQUEST_AUTHORING_FAILED,
                    authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
                    advisor_activation_source=advisor_activation_source,
                    detail=f"PHASE18_ADVISOR_PROVIDER_NOT_REGISTERED: {advisor_provider_id}/{advisor_model_id}",
                )

        if request.capability_blueprint_paths is None:
            if request.learned_behavior_paths is None:
                capability_paths = tuple(self._learned_behavior_path_provider())
            else:
                capability_paths = tuple(
                    Path(item).expanduser().resolve(strict=False)
                    for item in request.learned_behavior_paths
                )
        else:
            capability_paths = tuple(
                Path(item).expanduser().resolve(strict=False)
                for item in request.capability_blueprint_paths
            )

        product_request = GeneralizedMultiStageSelfAuthoringProductRequest(
            raw_goal_text=str(request.raw_goal_text),
            locale=str(request.locale),
            project_name=_stable_text(request.project_name) or "Resident Generalized Multi-stage Goal",
            target_blueprint_path=Path(request.target_blueprint_path),
            provider_id=provider_id,
            model_id=model_id,
            capability_blueprint_paths=capability_paths,
            required_stage_capability_ids=tuple(request.required_stage_capability_ids),
            seed_blueprint_path=Path(request.seed_blueprint_path),
            provider_timeout_ms=int(request.provider_timeout_ms),
            max_stages=int(request.max_stages),
            max_connections=int(request.max_connections),
            max_revisions=int(request.max_revisions),
            enable_advisor_escalation=effective_advisor_enabled,
            advisor_provider_id=advisor_provider_id,
            advisor_model_id=advisor_model_id,
            advisor_timeout_ms=advisor_timeout_ms,
            max_consultations=max_consultations,
            # Run policy is deliberately not consumed by the authoring-only
            # preparation helper.  ResidentRunOptions is translated below and
            # remains the sole application-facing execution request.
            execution_mode=request.run.execution_mode,
            max_steps=request.run.max_steps,
            run_timeout_ms=request.run.run_timeout_ms,
            self_check=request.run.self_check,
            skip_wait=request.run.skip_wait,
            operator_confirmed_real_input=request.run.operator_confirmed_real_input,
            operator_confirmed_target_preparation=request.run.operator_confirmed_target_preparation,
            emergency_stop_armed=request.run.emergency_stop_armed,
            human_takeover_priority=request.run.human_takeover_priority,
            requested_run_id=request.run.requested_run_id,
            event_retention=request.run.event_retention,
        )
        try:
            prepared = prepare_generalized_multi_stage_self_authoring_blueprint(
                product_request,
                self._registry,
                decomposition_provider=provider,
                replanning_provider=provider,
                advisor_provider=advisor_provider,
                consultation_budget=self._advisor_consultation_budget,
            )
        except Exception as exc:
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=REQUEST_AUTHORING_FAILED,
                authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
                capability_candidate_count=len(capability_paths),
                detail=f"GENERALIZED_MULTI_STAGE_PREPARATION_EXCEPTION: {type(exc).__name__}: {exc}",
            )

        replanning_used = int(
            prepared.replanning.revisions_used if prepared.replanning is not None else 0
        )
        decomposition_request_id = (
            prepared.decomposition.request_id if prepared.decomposition is not None else ""
        )
        advisor_performed = bool(
            prepared.advisor_escalation is not None and prepared.advisor_escalation.escalated
        )
        advisor_consultations_used = int(
            prepared.advisor_escalation.consultation_index
            if prepared.advisor_escalation is not None
            else 0
        )
        advisor_trigger = (
            prepared.advisor_escalation.trigger
            if prepared.advisor_escalation is not None
            else ""
        )
        advisor_result_activation_source = (
            advisor_activation_source if advisor_performed else ADVISOR_ACTIVATION_NONE
        )
        if not prepared.ok or prepared.authoring is None:
            detail = prepared.error_code or prepared.terminal_reason
            if prepared.detail:
                detail = f"{detail}: {prepared.detail}"
            clarification_handoff = None
            resolution_escalation_handoff = None
            clarification_required = bool(
                prepared.advisor_escalation is not None
                and prepared.advisor_escalation.ok
                and prepared.advisor_escalation.escalated
                and prepared.advisor_escalation.needs_clarification
            )
            if clarification_required and prepared.advisor_escalation is not None:
                chain_id = str(request.clarification_chain_id or "").strip()
                root_request_id = str(request.clarification_root_request_id or request_id).strip()
                prior_id = str(request.clarification_id or request.clarification_prior_id or "").strip()
                current_depth = max(0, int(request.clarification_chain_depth))
                max_depth = min(int(request.clarification_max_chain_depth or self._max_clarification_chain_depth), self._max_clarification_chain_depth)
                next_depth = current_depth + 1
                if next_depth > max_depth:
                    if not chain_id:
                        chain_id = "resident.clarification_chain." + sha256(root_request_id.encode("utf-8")).hexdigest()[:32]
                    resolution_escalation_handoff = build_resolution_escalation_handoff(
                        chain_id=chain_id,
                        root_request_id=root_request_id,
                        parent_request_id=request_id,
                        chain_depth=current_depth,
                        max_chain_depth=max_depth,
                        created_at_ms=int(self._now_ms()),
                    )
                    with self._resolution_lock:
                        self._resolution_continuations[resolution_escalation_handoff.escalation_id] = request
                        self._resolution_continuations.move_to_end(resolution_escalation_handoff.escalation_id)
                        while len(self._resolution_continuations) > self._history_retention:
                            self._resolution_continuations.popitem(last=False)
                    clarification_required = False
                else:
                    clarification_handoff = build_resident_clarification_handoff(
                        parent_request_id=request_id,
                        advisor=prepared.advisor_escalation,
                        created_at_ms=int(self._now_ms()),
                        chain_id=chain_id,
                        root_request_id=root_request_id,
                        chain_depth=next_depth,
                        max_chain_depth=max_depth,
                        prior_clarification_id=prior_id,
                    )
                    self._supersede_pending_clarifications_in_chain(clarification_handoff)
                    with self._clarification_lock:
                        self._clarification_continuations[clarification_handoff.clarification_id] = request
                        self._clarification_continuations.move_to_end(clarification_handoff.clarification_id)
                        while len(self._clarification_continuations) > self._history_retention:
                            self._clarification_continuations.popitem(last=False)
            return self._submission(
                request_id=request_id,
                kind=request.kind,
                accepted=False,
                reason=(REQUEST_CLARIFICATION_REQUIRED if clarification_required else REQUEST_RESOLUTION_ESCALATION_REQUIRED if resolution_escalation_handoff is not None else REQUEST_AUTHORING_FAILED),
                authored_blueprint_path=prepared.saved_blueprint_path,
                authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
                authoring_request_id=decomposition_request_id,
                capability_candidate_count=len(capability_paths),
                decomposition_performed=bool(prepared.decomposition and prepared.decomposition.ok),
                bounded_replanning_performed=bool(replanning_used),
                replanning_revisions_used=replanning_used,
                advisor_escalation_performed=advisor_performed,
                advisor_consultations_used=advisor_consultations_used,
                advisor_trigger=advisor_trigger,
                advisor_activation_source=advisor_result_activation_source,
                clarification_chain_id=(clarification_handoff.chain_id if clarification_handoff is not None else str(request.clarification_chain_id or "")),
                clarification_root_request_id=(clarification_handoff.root_request_id if clarification_handoff is not None else str(request.clarification_root_request_id or request_id)),
                clarification_chain_depth=(clarification_handoff.chain_depth if clarification_handoff is not None else int(request.clarification_chain_depth)),
                clarification_max_chain_depth=(clarification_handoff.max_chain_depth if clarification_handoff is not None else int(request.clarification_max_chain_depth or self._max_clarification_chain_depth)),
                clarification_prior_id=(clarification_handoff.prior_clarification_id if clarification_handoff is not None else str(request.clarification_id or request.clarification_prior_id or "")),
                clarification_handoff=clarification_handoff,
                resolution_escalation_handoff=resolution_escalation_handoff,
                detail=detail,
            )

        canonical_request = request.run.to_canonical_request(prepared.authoring.saved_path)
        host_submission = self._submit_owned_run(request_id, canonical_request)
        return self._submission(
            request_id=request_id,
            kind=request.kind,
            accepted=host_submission.accepted,
            reason=(REQUEST_RUN_ACCEPTED if host_submission.accepted else REQUEST_HOST_REJECTED),
            host_submission=host_submission,
            authored_blueprint_path=prepared.authoring.saved_path,
            authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
            authoring_request_id=decomposition_request_id,
            capability_candidate_count=len(capability_paths),
            decomposition_performed=bool(prepared.decomposition and prepared.decomposition.ok),
            bounded_replanning_performed=bool(replanning_used),
            replanning_revisions_used=replanning_used,
            advisor_escalation_performed=advisor_performed,
            advisor_consultations_used=advisor_consultations_used,
            advisor_trigger=advisor_trigger,
            advisor_activation_source=advisor_result_activation_source,
            authoring_completed=True,
            detail=("" if host_submission.accepted else host_submission.reason),
        )

    def _handoff_from_payload(self, payload: Mapping[str, Any]) -> ResidentClarificationHandoff:
        return ResidentClarificationHandoff(
            clarification_id=str(payload.get("clarification_id", "") or ""),
            parent_request_id=str(payload.get("parent_request_id", "") or ""),
            root_goal_id=str(payload.get("root_goal_id", "") or ""),
            prompt=str(payload.get("prompt", "") or ""),
            prompt_sha256=str(payload.get("prompt_sha256", "") or ""),
            advisor_request_id=str(payload.get("advisor_request_id", "") or ""),
            advisor_request_sha256=str(payload.get("advisor_request_sha256", "") or ""),
            advisor_response_sha256=str(payload.get("advisor_response_sha256", "") or ""),
            advisor_provider_id=str(payload.get("advisor_provider_id", "") or ""),
            advisor_model_id=str(payload.get("advisor_model_id", "") or ""),
            consultation_index=int(payload.get("consultation_index", 0) or 0),
            created_at_ms=int(payload.get("created_at_ms", 0) or 0),
            chain_id=str(payload.get("chain_id", "") or ""),
            root_request_id=str(payload.get("root_request_id", "") or ""),
            chain_depth=int(payload.get("chain_depth", 1) or 1),
            max_chain_depth=int(payload.get("max_chain_depth", self._max_clarification_chain_depth) or self._max_clarification_chain_depth),
            prior_clarification_id=str(payload.get("prior_clarification_id", "") or ""),
            status=str(payload.get("status", CLARIFICATION_STATUS_PENDING) or CLARIFICATION_STATUS_PENDING),
            replied_at_ms=int(payload.get("replied_at_ms", 0) or 0),
            reply_request_id=str(payload.get("reply_request_id", "") or ""),
            reply_sha256=str(payload.get("reply_sha256", "") or ""),
        )

    def _find_clarification(self, clarification_id: str) -> ResidentClarificationHandoff | None:
        wanted = str(clarification_id or "").strip()
        if not wanted:
            return None
        with self._history_lock:
            values = tuple(self._history.values())
        for item in values:
            payload = item.clarification_handoff
            if not isinstance(payload, Mapping):
                continue
            if str(payload.get("clarification_id", "") or "") != wanted:
                continue
            try:
                return self._handoff_from_payload(payload)
            except Exception:
                return None
        return None

    def _update_clarification_handoff(self, handoff: ResidentClarificationHandoff) -> None:
        with self._history_lock:
            parent = self._history.get(handoff.parent_request_id)
            if parent is None or parent.reason in {REQUEST_CANCELLED, REQUEST_CANCEL_REQUESTED}:
                return
            if not self._continuation_pending(handoff.parent_request_id, handoff.clarification_id):
                return
            self._history[handoff.parent_request_id] = replace(
                parent,
                clarification_handoff=handoff.to_dict(),
            )

    def _resolution_from_payload(self, payload: Mapping[str, Any]) -> ResidentResolutionEscalationHandoff:
        preferred = payload.get("preferred_routes", [])
        routes = tuple(str(item or "").strip() for item in preferred) if isinstance(preferred, list) else ()
        return ResidentResolutionEscalationHandoff(
            escalation_id=str(payload.get("escalation_id", "") or ""),
            chain_id=str(payload.get("chain_id", "") or ""),
            root_request_id=str(payload.get("root_request_id", "") or ""),
            parent_request_id=str(payload.get("parent_request_id", "") or ""),
            chain_depth=int(payload.get("chain_depth", 0) or 0),
            max_chain_depth=int(payload.get("max_chain_depth", 0) or 0),
            created_at_ms=int(payload.get("created_at_ms", 0) or 0),
            reason_code=str(payload.get("reason_code", "CLARIFICATION_CHAIN_BUDGET_EXHAUSTED") or "CLARIFICATION_CHAIN_BUDGET_EXHAUSTED"),
            status=str(payload.get("status", RESOLUTION_STATUS_PENDING) or RESOLUTION_STATUS_PENDING),
            preferred_routes=(routes if routes else ("HIGHER_MODEL", "HUMAN_INTERVENTION")),
            higher_model_attempts_used=int(payload.get("higher_model_attempts_used", 0) or 0),
            higher_model_provider_id=str(payload.get("higher_model_provider_id", "") or ""),
            higher_model_model_id=str(payload.get("higher_model_model_id", "") or ""),
            higher_model_request_id=str(payload.get("higher_model_request_id", "") or ""),
            higher_model_request_sha256=str(payload.get("higher_model_request_sha256", "") or ""),
            higher_model_response_sha256=str(payload.get("higher_model_response_sha256", "") or ""),
            higher_model_elapsed_ms=int(payload.get("higher_model_elapsed_ms", 0) or 0),
            higher_model_new_request_id=str(payload.get("higher_model_new_request_id", "") or ""),
            human_intervention_reason=str(payload.get("human_intervention_reason", "") or ""),
            resolved_at_ms=int(payload.get("resolved_at_ms", 0) or 0),
        )

    def _find_resolution_escalation(self, escalation_id: str) -> ResidentResolutionEscalationHandoff | None:
        wanted = str(escalation_id or "").strip()
        if not wanted:
            return None
        with self._history_lock:
            values = tuple(self._history.values())
        for item in values:
            payload = item.resolution_escalation_handoff
            if not isinstance(payload, Mapping):
                continue
            if str(payload.get("escalation_id", "") or "") != wanted:
                continue
            try:
                return self._resolution_from_payload(payload)
            except Exception:
                return None
        return None

    def _update_resolution_escalation_handoff(self, handoff: ResidentResolutionEscalationHandoff) -> None:
        with self._history_lock:
            parent = self._history.get(handoff.parent_request_id)
            if parent is None or parent.reason in {REQUEST_CANCELLED, REQUEST_CANCEL_REQUESTED}:
                return
            if not self._continuation_pending(handoff.parent_request_id, handoff.escalation_id, resolution=True):
                return
            self._history[handoff.parent_request_id] = replace(
                parent,
                resolution_escalation_handoff=handoff.to_dict(),
            )

    def resolve_resolution_escalation(self, escalation_id: str) -> dict[str, Any]:
        """Consume one terminal escalation with at most one higher-model attempt.

        This method is intentionally process-local and synchronous. It never
        executes model output directly. A resolving answer may only become
        untrusted context on one DISTINCT NEW Resident Goal request. If the
        provider is absent, times out, returns malformed/unresolved output, or
        the fresh request cannot be admitted, the handoff terminates at explicit
        HUMAN_INTERVENTION_REQUIRED.
        """

        wanted = str(escalation_id or "").strip()
        handoff = self._find_resolution_escalation(wanted)
        if handoff is None:
            return {"ok": False, "code": "RESIDENT_RESOLUTION_ESCALATION_NOT_FOUND", "escalation_id": wanted}
        if handoff.status != RESOLUTION_STATUS_PENDING:
            return {"ok": False, "code": "RESIDENT_RESOLUTION_ESCALATION_NOT_PENDING", "escalation": handoff.to_dict()}
        if not self._higher_model_resolution_policy.enabled:
            return {"ok": False, "code": "RESIDENT_HIGHER_MODEL_POLICY_DISABLED", "escalation": handoff.to_dict()}

        with self._resolution_lock:
            original = self._resolution_continuations.pop(wanted, None)
        if original is None:
            terminal = mark_resolution_human_required(
                handoff,
                reason="RESIDENT_HIGHER_MODEL_CONTINUATION_UNAVAILABLE",
                resolved_at_ms=int(self._now_ms()),
                higher_model_attempted=False,
            )
            self._update_resolution_escalation_handoff(terminal)
            return {"ok": False, "code": "RESIDENT_HIGHER_MODEL_CONTINUATION_UNAVAILABLE", "escalation": terminal.to_dict()}

        policy = self._higher_model_resolution_policy
        provider: Any = None
        provider_error = ""
        external_diagnostics: dict[str, Any] = {}

        if policy.resolution_source == HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER:
            host = self._provider_host
            if host is None:
                try:
                    host = create_default_bounded_goal_model_provider_host(project_root=self._project_root)
                except Exception as exc:
                    host = None
                    provider_error = f"HIGHER_MODEL_PROVIDER_HOST_CREATE_FAILED:{type(exc).__name__}:{exc}"
            provider = host.resolve(policy.provider_id, policy.model_id) if host is not None else None
            if provider is None and not provider_error:
                provider_error = f"HIGHER_MODEL_PROVIDER_NOT_REGISTERED:{policy.provider_id}/{policy.model_id}"
        elif policy.resolution_source == HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION:
            external_host = self._external_integration_host
            if external_host is None:
                try:
                    external_host = create_default_bounded_external_integration_host(project_root=self._project_root)
                except Exception as exc:
                    external_host = None
                    provider_error = f"EXTERNAL_INTEGRATION_HOST_CREATE_FAILED:{type(exc).__name__}:{exc}"
                else:
                    self._external_integration_host = external_host
            if external_host is not None:
                external_diagnostics = external_host.diagnostics()
                provider = ExternalGoalModelProviderAdapter(
                    external_host,
                    provider_id=policy.provider_id,
                    model_id=policy.model_id,
                    capability_id=policy.external_capability_id,
                    candidate_validator=strict_higher_model_response,
                )
            elif not provider_error:
                provider_error = "EXTERNAL_INTEGRATION_HOST_UNAVAILABLE"
        else:
            provider_error = f"HIGHER_MODEL_RESOLUTION_SOURCE_UNSUPPORTED:{policy.resolution_source}"

        if provider is None:
            terminal = mark_resolution_human_required(
                handoff,
                reason=(provider_error or "HIGHER_MODEL_PROVIDER_UNAVAILABLE"),
                resolved_at_ms=int(self._now_ms()),
                provider_id=policy.provider_id,
                model_id=policy.model_id,
                higher_model_attempted=False,
            )
            self._update_resolution_escalation_handoff(terminal)
            return {
                "ok": False,
                "code": terminal.human_intervention_reason,
                "escalation": terminal.to_dict(),
                "higher_model": {
                    "resolution_source": policy.resolution_source,
                    "external_capability_id": policy.external_capability_id,
                    "external_integration": external_diagnostics,
                    "response_persisted": False,
                },
            }

        result = consult_higher_model_resolution(
            handoff=handoff,
            goal_text=str(original.raw_goal_text),
            locale=str(original.locale),
            provider=provider,
            provider_id=policy.provider_id,
            model_id=policy.model_id,
            timeout_ms=int(policy.timeout_ms),
        )
        with self._history_lock:
            if not self._continuation_pending(handoff.parent_request_id, wanted, resolution=True):
                return {"ok": False, "code": REQUEST_CANCELLED, "escalation_id": wanted}
        if not result.ok:
            terminal = mark_resolution_human_required(
                handoff,
                reason=(result.error_code or "HIGHER_MODEL_UNRESOLVED"),
                resolved_at_ms=int(self._now_ms()),
                provider_id=result.provider_id,
                model_id=result.model_id,
                request_id=result.request_id,
                request_sha256=result.request_sha256,
                response_sha256=result.response_sha256,
                elapsed_ms=result.provider_elapsed_ms,
                higher_model_attempted=bool(result.attempt_index),
            )
            self._update_resolution_escalation_handoff(terminal)
            return {
                "ok": False,
                "code": terminal.human_intervention_reason,
                "escalation": terminal.to_dict(),
                "higher_model": {
                    "resolution_source": policy.resolution_source,
                    "external_capability_id": policy.external_capability_id,
                    "request_id": result.request_id,
                    "request_sha256": result.request_sha256,
                    "response_sha256": result.response_sha256,
                    "provider_elapsed_ms": result.provider_elapsed_ms,
                    "response_persisted": False,
                    "external_integration": external_diagnostics,
                },
            }

        try:
            new_goal_text = build_higher_model_resolution_goal_text(
                original_goal_text=str(original.raw_goal_text),
                result=result,
            )
            if len(" ".join(new_goal_text.split())) > MAX_GOAL_TEXT_LENGTH:
                raise ValueError("RESIDENT_HIGHER_MODEL_NEW_GOAL_TOO_LONG")
            new_request_id = _new_request_id()
            new_run = replace(
                original.run,
                requested_run_id=new_request_id + ".run",
                source_surface="resident_higher_model_resolution",
            )
            new_request = replace(
                original,
                raw_goal_text=new_goal_text,
                run=new_run,
                request_id=new_request_id,
                enable_advisor_escalation=False,
                disable_resident_advisor_policy=True,
                advisor_provider_id="",
                advisor_model_id="",
            )
            with self._history_lock:
                if not self._continuation_pending(handoff.parent_request_id, wanted, resolution=True):
                    return {"ok": False, "code": REQUEST_CANCELLED, "escalation_id": wanted}
                submission = self.submit(new_request)
        except Exception as exc:
            terminal = mark_resolution_human_required(
                handoff,
                reason=(str(exc) if isinstance(exc, ValueError) else f"RESIDENT_HIGHER_MODEL_NEW_REQUEST_EXCEPTION:{type(exc).__name__}:{exc}"),
                resolved_at_ms=int(self._now_ms()),
                provider_id=result.provider_id,
                model_id=result.model_id,
                request_id=result.request_id,
                request_sha256=result.request_sha256,
                response_sha256=result.response_sha256,
                elapsed_ms=result.provider_elapsed_ms,
            )
            self._update_resolution_escalation_handoff(terminal)
            return {"ok": False, "code": terminal.human_intervention_reason, "escalation": terminal.to_dict()}

        if not submission.accepted or submission.reason != REQUEST_RUN_ACCEPTED:
            terminal = mark_resolution_human_required(
                handoff,
                reason=f"HIGHER_MODEL_NEW_REQUEST_{submission.reason}:{submission.detail}",
                resolved_at_ms=int(self._now_ms()),
                provider_id=result.provider_id,
                model_id=result.model_id,
                request_id=result.request_id,
                request_sha256=result.request_sha256,
                response_sha256=result.response_sha256,
                elapsed_ms=result.provider_elapsed_ms,
            )
            self._update_resolution_escalation_handoff(terminal)
            return {
                "ok": False,
                "code": terminal.human_intervention_reason,
                "escalation": terminal.to_dict(),
                "new_submission": submission.to_dict(),
            }

        resolved = mark_resolution_higher_model_new_request(
            handoff,
            provider_id=result.provider_id,
            model_id=result.model_id,
            request_id=result.request_id,
            request_sha256=result.request_sha256,
            response_sha256=result.response_sha256,
            elapsed_ms=result.provider_elapsed_ms,
            new_request_id=submission.request_id,
            resolved_at_ms=int(self._now_ms()),
        )
        self._update_resolution_escalation_handoff(resolved)
        return {
            "ok": True,
            "code": "RESIDENT_HIGHER_MODEL_NEW_REQUEST_CREATED",
            "escalation": resolved.to_dict(),
            "new_submission": submission.to_dict(),
            "higher_model": {
                "resolution_source": policy.resolution_source,
                "external_capability_id": policy.external_capability_id,
                "request_id": result.request_id,
                "request_sha256": result.request_sha256,
                "response_sha256": result.response_sha256,
                "provider_elapsed_ms": result.provider_elapsed_ms,
                "response_persisted": False,
                "external_integration": external_diagnostics,
            },
        }

    def _supersede_pending_clarifications_in_chain(
        self, newest: ResidentClarificationHandoff
    ) -> None:
        if not newest.chain_id:
            return
        with self._history_lock:
            items = list(self._history.items())
            replacements: list[tuple[str, ResidentRequestSubmission, ResidentClarificationHandoff]] = []
            for request_id, item in items:
                payload = item.clarification_handoff
                if not isinstance(payload, Mapping):
                    continue
                if str(payload.get("chain_id", "") or "") != newest.chain_id:
                    continue
                if str(payload.get("clarification_id", "") or "") == newest.clarification_id:
                    continue
                if str(payload.get("status", "") or "") != CLARIFICATION_STATUS_PENDING:
                    continue
                try:
                    old = self._handoff_from_payload(payload)
                except Exception:
                    continue
                replacements.append((request_id, item, mark_resident_clarification_superseded(old)))
            for request_id, item, superseded in replacements:
                self._history[request_id] = replace(item, clarification_handoff=superseded.to_dict())
        if replacements:
            with self._clarification_lock:
                for _request_id, _item, superseded in replacements:
                    self._clarification_continuations.pop(superseded.clarification_id, None)

    def reply_to_clarification(
        self,
        *,
        clarification_id: str,
        reply_text: str,
        request_id: str = "",
    ) -> ResidentClarificationReplyResult:
        wanted = str(clarification_id or "").strip()
        if not wanted:
            return ResidentClarificationReplyResult(False, "", code="RESIDENT_CLARIFICATION_ID_EMPTY")
        try:
            normalized_reply = normalize_clarification_reply(reply_text)
        except ValueError as exc:
            return ResidentClarificationReplyResult(False, wanted, code=str(exc))

        with self._history_lock:
            with self._clarification_lock:
                handoff = self._find_clarification(wanted)
                if handoff is None:
                    return ResidentClarificationReplyResult(False, wanted, code="RESIDENT_CLARIFICATION_NOT_FOUND")
                if handoff.status != CLARIFICATION_STATUS_PENDING:
                    code = (
                        "RESIDENT_CLARIFICATION_SUPERSEDED"
                        if handoff.status == CLARIFICATION_STATUS_SUPERSEDED
                        else "RESIDENT_CLARIFICATION_NOT_PENDING"
                    )
                    return ResidentClarificationReplyResult(
                        False, wanted, parent_request_id=handoff.parent_request_id,
                        code=code,
                    )
                original = self._clarification_continuations.pop(wanted, None)
                if original is None:
                    return ResidentClarificationReplyResult(
                        False, wanted, parent_request_id=handoff.parent_request_id,
                        code="RESIDENT_CLARIFICATION_CONTINUATION_UNAVAILABLE",
                    )

        new_request_id = str(request_id or "").strip() or _new_request_id()
        try:
            new_goal_text, reply_sha256 = build_clarification_reply_goal_text(
                original_goal_text=str(original.raw_goal_text),
                handoff=handoff,
                reply_text=normalized_reply,
            )
            if len(" ".join(new_goal_text.split())) > MAX_GOAL_TEXT_LENGTH:
                raise ValueError("RESIDENT_CLARIFICATION_REPLY_GOAL_TOO_LONG")
            new_request = replace(
                original,
                raw_goal_text=new_goal_text,
                request_id=new_request_id,
                clarification_parent_request_id=handoff.parent_request_id,
                clarification_id=handoff.clarification_id,
                clarification_reply_sha256=reply_sha256,
                clarification_reply_applied=True,
                clarification_chain_id=handoff.chain_id,
                clarification_root_request_id=handoff.root_request_id or handoff.parent_request_id,
                clarification_chain_depth=int(handoff.chain_depth),
                clarification_max_chain_depth=int(handoff.max_chain_depth),
                clarification_prior_id=handoff.clarification_id,
            )
            with self._history_lock:
                if not self._continuation_pending(handoff.parent_request_id, wanted):
                    return ResidentClarificationReplyResult(
                        False, wanted, parent_request_id=handoff.parent_request_id, code=REQUEST_CANCELLED,
                    )
                submission = self.submit(new_request)
        except Exception as exc:
            with self._history_lock:
                if self._continuation_pending(handoff.parent_request_id, wanted):
                    with self._clarification_lock:
                        self._clarification_continuations[wanted] = original
            return ResidentClarificationReplyResult(
                False, wanted, parent_request_id=handoff.parent_request_id, new_request_id=new_request_id,
                code=(str(exc) if isinstance(exc, ValueError) else "RESIDENT_CLARIFICATION_REPLY_EXCEPTION"),
                detail=("" if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"),
            )

        if submission.reason in {REQUEST_INBOX_BUSY, REQUEST_DUPLICATE_ID}:
            with self._history_lock:
                if self._continuation_pending(handoff.parent_request_id, wanted):
                    with self._clarification_lock:
                        self._clarification_continuations[wanted] = original
            return ResidentClarificationReplyResult(
                False, wanted, parent_request_id=handoff.parent_request_id, new_request_id=new_request_id,
                reply_sha256=reply_sha256, replied_at_ms=int(self._now_ms()),
                code=f"RESIDENT_CLARIFICATION_REPLY_{submission.reason}",
                detail=submission.detail, new_submission=submission.to_dict(),
            )

        replied_at_ms = int(self._now_ms())
        answered = mark_resident_clarification_answered(
            handoff,
            reply_request_id=new_request_id,
            reply_sha256=reply_sha256,
            replied_at_ms=replied_at_ms,
        )
        self._update_clarification_handoff(answered)
        return ResidentClarificationReplyResult(
            True, wanted, parent_request_id=handoff.parent_request_id, new_request_id=new_request_id,
            reply_sha256=reply_sha256, replied_at_ms=replied_at_ms, code=REQUEST_CLARIFICATION_REPLY_CREATED,
            new_submission=submission.to_dict(),
        )

    def snapshot(self, request_id: str) -> ResidentRequestSubmission | None:
        with self._history_lock:
            return self._history.get(str(request_id or ""))

    def recent(self) -> tuple[ResidentRequestSubmission, ...]:
        with self._history_lock:
            return tuple(self._history.values())

    def pending_clarifications(self) -> tuple[ResidentClarificationHandoff, ...]:
        with self._history_lock:
            values = tuple(self._history.values())
        result: list[ResidentClarificationHandoff] = []
        for item in values:
            payload = item.clarification_handoff
            if not item.clarification_required or not isinstance(payload, Mapping):
                continue
            if str(payload.get("status", "") or "") != CLARIFICATION_STATUS_PENDING:
                continue
            try:
                result.append(self._handoff_from_payload(payload))
            except Exception:
                continue
        return tuple(result)

    def pending_resolution_escalations(self) -> tuple[ResidentResolutionEscalationHandoff, ...]:
        with self._history_lock:
            values = tuple(self._history.values())
        result: list[ResidentResolutionEscalationHandoff] = []
        for item in values:
            payload = item.resolution_escalation_handoff
            if not item.resolution_escalation_required or not isinstance(payload, Mapping):
                continue
            status = str(payload.get("status", "") or "")
            if status not in {RESOLUTION_STATUS_PENDING, RESOLUTION_STATUS_HUMAN_REQUIRED}:
                continue
            try:
                result.append(self._resolution_from_payload(payload))
            except Exception:
                continue
        return tuple(result)

    def goal_provider_diagnostics(self) -> dict[str, Any]:
        """Inspect the same configured Host used by goal submission, no worker."""
        host = self._provider_host
        if host is None:
            host = create_default_bounded_goal_model_provider_host(project_root=self._project_root)
        result = dict(host.diagnostics())
        result["worker_started_by_query"] = False
        result["configuration_source"] = "injected_host" if self._provider_host is not None else "explicit_environment_registry"
        if not result.get("registered_provider_count") and not result.get("registry_blocked"):
            result["configuration_reason"] = "GOAL_MODEL_PROVIDER_REGISTRY_NOT_CONFIGURED"
            result["configuration_environment_variable"] = "AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY"
        return result

    def health(self) -> ResidentRequestInboxHealth:
        with self._history_lock:
            history_count = len(self._history)
        pending_clarification_count = len(self.pending_clarifications())
        pending_resolution_escalation_count = len(self.pending_resolution_escalations())
        return ResidentRequestInboxHealth(
            history_count=history_count,
            history_retention=self._history_retention,
            processing_request=bool(self._processing_request),
            pending_clarification_count=pending_clarification_count,
            pending_resolution_escalation_count=pending_resolution_escalation_count,
            advisor_policy=self._advisor_policy.to_dict(),
            higher_model_resolution_policy=self._higher_model_resolution_policy.to_dict(),
            external_integration=(
                self._external_integration_host.health().to_dict()
                if self._external_integration_host is not None
                else {
                    "enabled": False,
                    "registered_provider_count": 0,
                    "active_request_count": 0,
                    "bridge_required_for_core": False,
                }
            ),
            host=self._host.health().to_dict(),
        )


__all__ = [
    "RESIDENT_REQUEST_INBOX_SCHEMA",
    "RESIDENT_REQUEST_INBOX_CONTRACT",
    "RESIDENT_REQUEST_SUBMISSION_SCHEMA",
    "RESIDENT_REQUEST_INBOX_HEALTH_SCHEMA",
    "REQUEST_KIND_RUN_SAVED_BLUEPRINT",
    "REQUEST_KIND_NATURAL_LANGUAGE_GOAL",
    "AUTHORING_MODE_SINGLE_BEHAVIOR",
    "AUTHORING_MODE_GENERALIZED_MULTI_STAGE",
    "RESIDENT_GOAL_AUTHORING_MODES",
    "RESIDENT_REQUEST_KINDS",
    "REQUEST_RUN_ACCEPTED",
    "REQUEST_HOST_REJECTED",
    "REQUEST_AUTHORING_FAILED",
    "REQUEST_CLARIFICATION_REQUIRED",
    "REQUEST_CLARIFICATION_REPLY_CREATED",
    "REQUEST_RESOLUTION_ESCALATION_REQUIRED",
    "REQUEST_INBOX_BUSY",
    "REQUEST_DUPLICATE_ID",
    "REQUEST_INVALID",
    "DEFAULT_REQUEST_HISTORY_RETENTION",
    "RESIDENT_ADVISOR_POLICY_SCHEMA",
    "ADVISOR_ACTIVATION_NONE",
    "ADVISOR_ACTIVATION_REQUEST",
    "ADVISOR_ACTIVATION_RESIDENT_POLICY",
    "ResidentAdvisorPolicy",
    "ResidentRunOptions",
    "ResidentRunSavedBlueprintRequest",
    "ResidentNaturalLanguageGoalRequest",
    "ResidentRequestSubmission",
    "ResidentRequestInboxHealth",
    "ResidentRequestInbox",
]
