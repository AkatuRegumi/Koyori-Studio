from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
from functools import cached_property
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
import json
import os
import sys
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Protocol
from automation_studio.background_work_diagnostics import observe_background_work
from automation_studio.action_effect_verification import terminal_receipt_truth

from automation_studio.blueprint_runtime_product import (
    CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY,
    CompiledBlueprintProduct,
    RuntimeServiceBundle,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.capture_source_registry import resolve_execution_scope
from automation_studio.canonical_subblueprint_instance import (
    validate_canonical_subblueprint_instances,
)
from automation_studio.canonical_hierarchical_compiler import (
    flatten_canonical_subblueprint_composition,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.canonical_product_run_service import (
    _AtomicCompileHandoff,
    CanonicalProductRunReceipt,
    CanonicalProductRunRequest,
    create_canonical_product_run_control,
    probe_exact_atomic_keypress_compatibility_product,
    run_canonical_product,
)
from automation_studio.external_bounded_input import (
    INPUT_EXECUTION_POLICY_RESOURCE_TYPE,
    ExternalBoundedInputAuthorization,
    InputExecutionPolicy,
)
from automation_studio.product_run_viewmodel import (
    LIFECYCLE_CANCELLED,
    ProductRunViewModel,
    ProductRunViewStore,
    create_product_run_view_store,
    utc_timestamp_ms,
)
from automation_studio.runtime_plan.run_control import RunControl
from automation_studio.resident_run_journal import ResidentRunJournalRepository, default_resident_run_journal_path
from automation_studio.product_run_process_admission import (
    ProductRunProcessAdmission,
    ProductRunProcessAdmissionBusy,
    ProductRunProcessAdmissionLease,
)

CANONICAL_APPLICATION_RUN_SCHEMA = "canonical_application_run_service_v0_1"
CANONICAL_APPLICATION_RUN_CONTRACT = (
    "all_active_application_product_entries_to_one_canonical_service_and_unique_runner_v0_1"
)
CANONICAL_APPLICATION_COMMAND_SCHEMA = "canonical_application_run_command_result_v0_1"
CANONICAL_APPLICATION_COMMAND_CONTRACT = (
    "run_id_scoped_pause_resume_stop_cancel_without_mutable_runcontrol_exposure_v0_1"
)
CANONICAL_APPLICATION_SAFETY_SCHEMA = "canonical_application_sequential_safety_v0_1"
CANONICAL_APPLICATION_SAFETY_CONTRACT = (
    "single_active_run_cleanup_attested_reservation_bounded_fail_closed_v0_1"
)
APPLICATION_RUN_BUSY = "APPLICATION_RUN_BUSY"
APPLICATION_SAFETY_QUARANTINED = "APPLICATION_SAFETY_QUARANTINED"
APPLICATION_RESERVATION_EXPIRED = "APPLICATION_RESERVATION_EXPIRED"
APPLICATION_RESERVATION_ABORTED = "APPLICATION_RESERVATION_ABORTED"
APPLICATION_RESIDENT_UNAVAILABLE = "APPLICATION_RESIDENT_UNAVAILABLE"
DEFAULT_RESERVATION_TIMEOUT_MS = 30_000

APPLICATION_MODE_DRY_RUN = "dry_run"
APPLICATION_MODE_READONLY_LIVE_PERCEPTION = "readonly_live_perception"
APPLICATION_MODE_LIVE_AUTO = "live_auto"
APPLICATION_MODE_APPROVED_REAL_INPUT = "approved_real_input"
APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP = "supervised_live_broad_desktop"
APPLICATION_MODE_APPROVED_TARGET_PREPARATION = "approved_target_preparation"
DEFAULT_APPLICATION_MAX_STEPS = 100
MAX_SAVED_BLUEPRINT_MAX_STEPS = 100_000
DEFAULT_CONTINUOUS_NO_WAIT_STEP_WINDOW = MAX_SAVED_BLUEPRINT_MAX_STEPS
APPLICATION_RUN_MODES = {
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
    APPLICATION_MODE_LIVE_AUTO,
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    APPLICATION_MODE_APPROVED_TARGET_PREPARATION,
}

COMMAND_PAUSE = "pause"
COMMAND_RESUME = "resume"
COMMAND_STOP = "stop"
COMMAND_CANCEL = "cancel"
APPLICATION_COMMANDS = {
    COMMAND_PAUSE,
    COMMAND_RESUME,
    COMMAND_STOP,
    COMMAND_CANCEL,
}

ViewModelSink = Callable[[ProductRunViewModel], None]
RuntimeEventSink = Callable[[dict[str, Any]], None]
ResidentReadinessProbe = Callable[[], Mapping[str, Any] | bool]


@dataclass(frozen=True)
class CanonicalApplicationRunRequest:
    strategy_memory_commit_authorized: bool = field(default=True, kw_only=True)
    training_enabled: bool | None = field(default=None, kw_only=True)
    """One application-facing request for a Saved Blueprint product run.

    The request selects no Runner, Provider, Controller or executor. It carries
    product execution bounds plus one process-session local live-input permission
    (stored in the legacy-named ``operator_confirmed_real_input`` field for wire
    compatibility) or narrowly approved target preparation. Saved Blueprint resources
    remain the authority for Capture,
    Model, InputExecutionPolicy, WindowBinding and Controller materialization.
    """

    project_path: str | Path
    max_steps: int | None = None
    run_timeout_ms: int | None = None
    self_check: bool = False
    skip_wait: bool = False
    execution_mode: str = APPLICATION_MODE_DRY_RUN
    operator_confirmed_real_input: bool = False
    operator_confirmed_target_preparation: bool = False
    emergency_stop_armed: bool = False
    human_takeover_priority: bool = False
    player1_activity_takeover_enabled: bool = True
    player1_activity_takeover_required: bool = field(default=False, kw_only=True)
    execution_scope: str | None = field(default=None, kw_only=True)
    requested_run_id: str = ""
    source_surface: str = "application"
    # Continuity identity only; never a Runner resume cursor or input permission.
    task_id: str = ""
    goal_ref: str = ""
    goal_revision: str = ""
    task_source: Mapping[str, Any] = field(default_factory=dict)
    event_retention: int = 64
    # Process-local upstream signal only; canonical RunControl/cleanup remain truth.
    cancellation_event: threading.Event | None = field(default=None, repr=False, compare=False)
    # Product expectations are checked by their existing owners after compilation,
    # before services/Runner start. This grants no execution or input authority.
    execution_admission_check: Callable[[], None] | None = field(default=None, repr=False, compare=False)
    input_dispatch_admission_check: Callable[[Any, float], Any] | None = field(default=None, repr=False, compare=False)
    desktop_handoff_window_check: Callable[[Any], str] | None = field(default=None, repr=False, compare=False)
    expected_source_sha256: str = field(default="", kw_only=True)
    expected_dependency_closure: dict | None = field(default=None, kw_only=True)
    resumed_from_run_id: str = field(default="", kw_only=True)

    def normalized_mode(self) -> str:
        mode = str(self.execution_mode or APPLICATION_MODE_DRY_RUN).strip().lower()
        if mode not in APPLICATION_RUN_MODES:
            raise ValueError(f"unsupported canonical application execution_mode: {mode!r}")
        if bool(self.self_check) and mode != APPLICATION_MODE_DRY_RUN:
            raise ValueError("self_check application runs must remain dry_run")
        return mode




def _validated_saved_max_steps(raw: Any, *, code: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"{code}: max_steps must be an integer")
    if raw < 1 or raw > MAX_SAVED_BLUEPRINT_MAX_STEPS:
        raise ValueError(
            f"{code}: max_steps must be within 1..{MAX_SAVED_BLUEPRINT_MAX_STEPS}"
        )
    return int(raw)


class _SavedBudgetExceeded(ValueError):
    """A valid graph exceeds the supported execution bound."""


def _checked_budget_analysis(report) -> int:
    if report.required > MAX_SAVED_BLUEPRINT_MAX_STEPS:
        raise _SavedBudgetExceeded("SAVED_BLUEPRINT_HIERARCHICAL_MAX_STEPS_EXCEEDED: " + report.describe())
    return int(report.required)


def _local_structural_step_requirement(project: Any) -> int:
    settings = dict(getattr(project, "settings", {}) or {})
    if "max_steps" in settings:
        return _validated_saved_max_steps(settings["max_steps"], code="SAVED_BLUEPRINT_MAX_STEPS_INVALID")
    from automation_studio.blueprint_execution_budget import analyze_control_flow
    return _checked_budget_analysis(analyze_control_flow(project))


def _hierarchical_saved_step_requirement(
    project: Any,
    source_path: Path,
    *,
    depth: int = 0,
    stack: tuple[str, ...] = (),
) -> int:
    """Read the canonical flattened control flow, without running or recompiling it."""
    current = Path(source_path).resolve(strict=False)
    if str(current) in stack or depth > 32:
        raise ValueError("SAVED_BLUEPRINT_RECURSIVE_BUDGET: recursive child definition")
    from automation_studio.blueprint_execution_budget import analyze_saved_execution_budget
    return _checked_budget_analysis(analyze_saved_execution_budget(project, current))


def resolve_saved_blueprint_execution_bounds(
    request: CanonicalApplicationRunRequest,
    *,
    _handoff: _AtomicCompileHandoff | None = None,
) -> CanonicalApplicationRunRequest:
    """Resolve the saved Blueprint step budget at the application boundary.

    ``None`` means the caller delegates the step bound to the Saved Blueprint.
    Explicit positive values remain authoritative for focused tests and other
    non-Qt application surfaces.  The resolved immutable request is what gets
    reserved and later executed, so Qt never owns a hidden fixed loop limit.
    """

    explicit = request.max_steps
    if explicit is not None:
        if isinstance(explicit, bool) or not isinstance(explicit, int):
            raise ValueError("APPLICATION_MAX_STEPS_INVALID: max_steps must be an integer or None")
        if explicit < 1 or explicit > MAX_SAVED_BLUEPRINT_MAX_STEPS:
            raise ValueError(
                "APPLICATION_MAX_STEPS_INVALID: "
                f"max_steps must be within 1..{MAX_SAVED_BLUEPRINT_MAX_STEPS}"
            )
    source_path = Path(request.project_path).resolve()

    def _load_bounds() -> tuple[dict[str, Any], int | None]:
        project = load_blueprint_v2(source_path)
        proj_settings = dict(project.settings or {})
        computed: int | None = None
        if "max_steps" not in proj_settings and proj_settings.get("run_budget_mode") != "continuous":
            computed = _hierarchical_saved_step_requirement(project, source_path)
        return proj_settings, computed

    # Reservation must preserve the canonical compile-failure boundary. Missing
    # or malformed source files are left for the standard compiler to diagnose
    # as structured product receipts; the application facade only falls back to
    # the historical default bound in that case.
    try:
        settings, hierarchical_steps = (
            _handoff.bounds(source_path, _load_bounds)
            if _handoff is not None
            else _load_bounds()
        )
    except _SavedBudgetExceeded:
        raise
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return replace(request, max_steps=explicit or DEFAULT_APPLICATION_MAX_STEPS)
    scope = resolve_execution_scope(settings)
    if request.execution_scope is not None and resolve_execution_scope(
        {"execution_scope": request.execution_scope}
    ) != scope:
        raise ValueError("APPLICATION_EXECUTION_SCOPE_MISMATCH")
    if explicit is not None:
        resolved = explicit
    elif "max_steps" in settings:
        resolved = _validated_saved_max_steps(
            settings.get("max_steps"),
            code="SAVED_BLUEPRINT_MAX_STEPS_INVALID",
        )
    elif settings.get("run_budget_mode") == "continuous":
        # Continuous mode has no total-step cap in the Runner (`itertools.count()`);
        # this value is only the anti-spin step window between cooperative waits.
        resolved = DEFAULT_CONTINUOUS_NO_WAIT_STEP_WINDOW
    else:
        resolved = int(hierarchical_steps if hierarchical_steps is not None else DEFAULT_APPLICATION_MAX_STEPS)
    scoped_live = scope != "WINDOW" and request.normalized_mode() in {
        APPLICATION_MODE_APPROVED_REAL_INPUT, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    }
    if scoped_live and request.normalized_mode() != APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP:
        raise ValueError("APPLICATION_EXECUTION_SCOPE_SUPERVISED_INPUT_REQUIRED")
    return replace(
        request, max_steps=int(resolved), execution_scope=scope,
        player1_activity_takeover_enabled=request.player1_activity_takeover_enabled or scoped_live,
    )


def _effective_saved_blueprint_project(project: Any, source_path: Path) -> Any:
    """Return the same effective Saved Blueprint graph consumed by compilation.

    Thin canonical parents may contain only SubBlueprint instances.  Admission
    checks must therefore inspect the flattened canonical graph, not just root
    nodes/resources, or a valid learned atomic capability can be rejected before
    the unique Runner sees the exact same composed plan.
    """

    enabled_instances = [
        item
        for item in list(getattr(project, "subblueprint_instances", []) or [])
        if bool(getattr(item, "enabled", True))
    ]
    if not enabled_instances:
        return project
    composition = flatten_canonical_subblueprint_composition(
        project,
        default_registry(),
        source_path=source_path,
    )
    return composition.project


def _effective_saved_blueprint_resources(
    project: Any,
    source_path: Path,
) -> tuple[Any, ...]:
    """Return formal resources from the canonical effective Saved Blueprint graph."""

    effective = _effective_saved_blueprint_project(project, source_path)
    return tuple(list(getattr(effective, "resources", []) or []))


def resolve_saved_blueprint_live_execution_request(
    request: CanonicalApplicationRunRequest,
    *, _handoff: _AtomicCompileHandoff | None = None,
) -> CanonicalApplicationRunRequest:
    """Resolve the one Qt ``输入实测`` permission from Saved Blueprint resources.

    ``live_auto`` is an application-facing admission mode, not a runtime mode.
    It never selects an input backend, target, action or budget. Those facts
    remain owned by the saved formal resources. The resolver chooses exactly
    one existing canonical real-input mode from the policy family present in
    the Saved Blueprint and fails closed for missing or ambiguous authority.
    """

    mode = request.normalized_mode()
    if mode != APPLICATION_MODE_LIVE_AUTO:
        return request
    if not bool(request.operator_confirmed_real_input):
        raise ValueError(
            "LIVE_EXECUTION_OPERATOR_PERMISSION_REQUIRED: live_auto requires the session 输入实测 toggle"
        )
    return _select_saved_blueprint_live_execution_mode(request, _handoff=_handoff)


def _select_saved_blueprint_live_execution_mode(
    request: CanonicalApplicationRunRequest,
    *, _handoff: _AtomicCompileHandoff | None = None,
) -> CanonicalApplicationRunRequest:
    source_path = Path(request.project_path).resolve()
    def load_resources():
        return _effective_saved_blueprint_resources(load_blueprint_v2(source_path), source_path)

    resources = _handoff.resources(source_path, load_resources) if _handoff else load_resources()
    bounded_count = sum(
        1
        for resource in resources
        if str(resource.resource_type or "") == INPUT_EXECUTION_POLICY_RESOURCE_TYPE
    )
    supervised_count = sum(
        1
        for resource in resources
        if str(resource.resource_type or "") == "supervised_desktop_io_policy"
    )

    if bounded_count == 1 and supervised_count == 0:
        return replace(
            request,
            execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
            emergency_stop_armed=False,
            human_takeover_priority=False,
        )
    if supervised_count == 1 and bounded_count == 0:
        # The single process-session 实测 permission is the only human admission
        # for local supervised input.  The two legacy booleans below are preserved
        # as compatibility annotations for older callers/tests; DA0 no longer
        # treats them as authorization requirements. Canonical Stop/Cancel, exact
        # target/freshness checks and InputOwnership cleanup remain machine guards.
        return replace(
            request,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            emergency_stop_armed=True,
            human_takeover_priority=True,
        )
    if bounded_count == 0 and supervised_count == 0:
        # Atomic compatibility is a RuntimePlan property, not a Saved-Blueprint
        # surface-shape property.  SC4/learned-capability composition may add
        # canonical hierarchy, imports, seed context or other non-input nodes
        # while still compiling to the same exact one-keypress physical plan.
        # Use the *same compiled-plan predicate* as the run-scoped atomic
        # authorization builder so front admission cannot disagree with the
        # later unique-Runner safety gate.
        atomic_compatible, compiled_physical_summary = (
            probe_exact_atomic_keypress_compatibility_product(source_path, _handoff=_handoff)
        )

        if atomic_compatible:
            return replace(
                request,
                execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
                emergency_stop_armed=False,
                human_takeover_priority=False,
            )
        raise ValueError(
            "LIVE_EXECUTION_POLICY_REQUIRED: Saved Blueprint must contain exactly one "
            "input_execution_policy or supervised_desktop_io_policy, unless it is the "
            "existing exact-one input.key_press atomic compatibility product; "
            f"compiled_physical_inputs={compiled_physical_summary}"
        )
    raise ValueError(
        "LIVE_EXECUTION_POLICY_AMBIGUOUS: Saved Blueprint real-input authority must be exactly "
        f"one policy family (input_execution_policy={bounded_count}, "
        f"supervised_desktop_io_policy={supervised_count})"
    )


class CanonicalApplicationAdmissionError(ValueError):
    """Typed fail-closed admission error for application-lifetime safety."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "APPLICATION_ADMISSION_REJECTED")
        self.detail = str(detail or self.code)
        super().__init__(f"{self.code}: {self.detail}")


@dataclass(frozen=True)
class CanonicalApplicationReservationAbortResult:
    schema: str
    contract: str
    run_id: str
    accepted: bool
    terminalized: bool
    reason: str
    active: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "run_id": self.run_id,
            "accepted": self.accepted,
            "terminalized": self.terminalized,
            "reason": self.reason,
            "active": self.active,
        }


@dataclass(frozen=True)
class CanonicalApplicationRunTicket:
    schema: str
    contract: str
    reservation_token: str
    run_id: str
    request: CanonicalApplicationRunRequest
    source_blueprint_path: str
    reservation_timeout_ms: int = DEFAULT_RESERVATION_TIMEOUT_MS


@dataclass(frozen=True)
class CanonicalApplicationCommandResult:
    schema: str
    contract: str
    run_id: str
    command: str
    accepted: bool
    active: bool
    previous_state: str
    current_state: str
    reason: str
    issued_at_ms: int
    view_revision: int
    terminal: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "run_id": self.run_id,
            "command": self.command,
            "accepted": self.accepted,
            "active": self.active,
            "previous_state": self.previous_state,
            "current_state": self.current_state,
            "reason": self.reason,
            "issued_at_ms": self.issued_at_ms,
            "view_revision": self.view_revision,
            "terminal": self.terminal,
        }


@dataclass(frozen=True)
class CanonicalApplicationRunOutcome:
    schema: str
    contract: str
    request: CanonicalApplicationRunRequest
    run_id: str
    receipt: CanonicalProductRunReceipt
    result: Any | None
    view_model: ProductRunViewModel
    runtime_events: tuple[dict[str, Any], ...]
    service_diagnostics: Mapping[str, Any] = field(default_factory=dict)
    canonical_product_service: bool = True
    unique_runner: bool = True
    second_runner: bool = False
    direct_runner_fallback: bool = False
    mutable_runcontrol_exposed: bool = False

    @property
    def run_trace(self):
        return self.view_model.run_trace


class ApplicationRunOwner(Protocol):
    """Existing application service, optionally hosted by Resident."""

    @property
    def physical_hid_input_ownership(self) -> Any: ...

    def run(
        self, request: CanonicalApplicationRunRequest, *,
        services: RuntimeServiceBundle | None = None,
        detailed_view_projection: bool = False,
    ) -> CanonicalApplicationRunOutcome: ...


@dataclass
class _ReservedApplicationRun:
    ticket: CanonicalApplicationRunTicket
    control: RunControl
    view_store: ProductRunViewStore
    execution_state: str = "reserved"
    reserved_at_monotonic: float = 0.0
    reservation_deadline_monotonic: float = 0.0
    cleanup_receipt: dict[str, Any] = field(default_factory=dict)
    process_admission_lease: ProductRunProcessAdmissionLease | None = None
    actuation_snapshot_provider: Callable[[], Mapping[str, Any]] | None = None
    baseline_binding_open: bool = False
    prepared_source_hash: str = ""
    compile_handoff: _AtomicCompileHandoff | None = None


class _PreparedObservationAdmission:
    """Private, one-use continuation through the existing admission callback.

    Not serialized, an input permission, or a new public request field. Only the
    Host can bind it to its reservation; Application opens the pre-Runner window.
    """

    def __init__(
        self,
        acquire: Callable[[str], Mapping[str, Any]],
        validate: Callable[[], None],
        *,
        atomic_source=None,
        provenance_writer=None,
        watch_during_wait=False,
        watch_sample_observer=None,
    ):
        self.watch_during_wait = watch_during_wait
        self.watch_sample_observer = watch_sample_observer
        self.atomic_source = atomic_source
        self.provenance_writer = provenance_writer
        self.acquire = acquire
        self.validate = validate
        self._owner_callback: Callable[[], None] | None = None
        self._used = False
        self.rejection_reason = ""
        self._lock = threading.Lock()

    def _bind_owner(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if self._owner_callback is not None or self._used:
                raise ValueError("PREPARED_OBSERVATION_ALREADY_BOUND")
            self._owner_callback = callback

    def __call__(self) -> None:
        with self._lock:
            if self._owner_callback is None or self._used:
                raise ValueError("PREPARED_OBSERVATION_OWNER_REQUIRED")
            self._used = True
            callback = self._owner_callback
        try:
            callback()
        except Exception as exc:
            reason = str(exc)
            self.rejection_reason = reason if reason in {
                "CAUSAL_BASELINE_RUN_CANCELLED", "CANONICAL_PREPARED_SOURCE_CHANGED",
                "OBSERVATION_SESSION_STOP_TIMEOUT",
            } else "PREPARED_OBSERVATION_ADMISSION_REJECTED"
            raise


class _LatestViewObserver:
    """Latest-only ViewModel callback adapter.

    The observer waits on ProductRunViewStore revisions in its own daemon thread.
    A slow or failing consumer can therefore never block the canonical product
    service or unique Runner.  Intermediate revisions may coalesce naturally;
    the immutable current snapshot remains authoritative.
    """

    def __init__(self, store: ProductRunViewStore, callback: ViewModelSink | None) -> None:
        self._store = store
        self._callback = callback
        self._stop = threading.Event()
        self._last_revision = -1
        self._thread: threading.Thread | None = None
        if callback is not None:
            self._thread = threading.Thread(
                target=self._run,
                name=f"application-view-observer-{store.run_id}",
                daemon=True,
            )
            self._thread.start()

    def _deliver(self, snapshot: ProductRunViewModel) -> None:
        if self._callback is None or snapshot.revision <= self._last_revision:
            return
        self._last_revision = snapshot.revision
        try:
            self._callback(snapshot)
        except Exception:
            # UI/CLI observers are non-authoritative.  They cannot rewrite the
            # product result or become a second failure boundary.
            pass

    def _run(self) -> None:
        self._deliver(self._store.snapshot())
        while not self._stop.is_set():
            snapshot = self._store.wait_for_revision(self._last_revision, timeout=0.05)
            self._deliver(snapshot)
            if snapshot.terminal:
                return
        self._deliver(self._store.snapshot())

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.25)
        self._deliver(self._store.snapshot())


class CanonicalApplicationRunService:
    """Application facade over Canonical Product Run Service.

    This facade owns reservation and command lookup only.  It neither compiles
    Blueprints nor executes RuntimePlans itself.  Execution always delegates to
    ``run_canonical_product()``, which delegates to the existing product host and
    exactly one ``runtime_plan/runner.py`` call.
    """

    def __init__(
        self,
        *,
        completed_retention: int = 32,
        post_p_environment_provider: Callable[[Any, Any], dict[str, Any]] | None = None,
        approved_application_ids: tuple[str, ...] = (),
        operator_armed: bool = False,
        prepare_environment: Callable[..., Any] | None = None,
        constrained_goal_provider_resolver: Callable[[str, str], Callable[[dict[str, Any]], Any] | None] | None = None,
        goal_model_provider_host: Any | None = None,
        strategy_memory_store: Any | None = None,
        strategy_memory_repository: Any | None = None,
        behavior_learning_store: Any | None = None,
        behavior_learning_repository: Any | None = None,
        behavior_reliability_policy: Any | None = None,
        window_target_lease_provider: Callable[[str], Any] | None = None,
        window_target_lease_validator: Callable[[Any], Any] | None = None,
        reservation_timeout_ms: int = DEFAULT_RESERVATION_TIMEOUT_MS,
        monotonic_fn: Callable[[], float] = time.monotonic,
        process_admission: ProductRunProcessAdmission | None = None,
        resident_readiness_probe: ResidentReadinessProbe | None = None,
        capture_diagnostics_observer_factory: Callable[[str], Callable[[Mapping[str, Any]], Any] | None] | None = None,
        frame_data_plane_publisher_factory: Callable[[str], Callable[[Any], Mapping[str, Any]] | None] | None = None,
        scene_state_projection_observer_factory: Callable[[str], Callable[[Mapping[str, Any]], Any] | None] | None = None,
        physical_hid_input_ownership: Any | None = None,
        player1_physical_activity_factory: Callable[..., Any] | None = None,
        journal_path: str | Path | None = None,
    ) -> None:
        self._lock = threading.RLock()
        # Qt owns this journal for its process lifetime. Resident supplies its
        # existing sink instead and leaves this option unset: no double writer.
        self._task_journal = ResidentRunJournalRepository(journal_path) if journal_path is not None else None
        self._task_journal_writer = None
        self._task_host_epoch = ""
        self._task_reconciliation: dict[str, Any] = {}
        self._active: dict[str, _ReservedApplicationRun] = {}
        self._task_cancellation: threading.Event | None = None
        self._task_process_lease: ProductRunProcessAdmissionLease | None = None
        self._completed: OrderedDict[str, ProductRunViewStore] = OrderedDict()
        self._completed_retention = max(1, int(completed_retention or 1))
        self._reservation_timeout_ms = max(1, int(reservation_timeout_ms or 1))
        self._monotonic_fn = monotonic_fn
        self._process_admission = process_admission
        self._resident_readiness_probe = resident_readiness_probe
        self._capture_diagnostics_observer_factory = capture_diagnostics_observer_factory
        self._frame_data_plane_publisher_factory = frame_data_plane_publisher_factory
        self._scene_state_projection_observer_factory = scene_state_projection_observer_factory
        self._quarantined = False
        self._quarantine_reason = ""
        self._quarantine_run_id = ""
        self._quarantine_cleanup_receipt: dict[str, Any] = {}
        self._quarantine_release_retry: Callable[[], dict[str, Any]] | None = None
        self._quarantine_release_verification: dict[str, Any] = {}
        self._last_safety_recovery: dict[str, Any] = {}
        from automation_studio.input_ownership import InputOwnership

        if physical_hid_input_ownership is not None and not isinstance(physical_hid_input_ownership, InputOwnership):
            raise TypeError("APPLICATION_PHYSICAL_HID_OWNERSHIP_INVALID")
        self._physical_hid_input_ownership = physical_hid_input_ownership or InputOwnership()
        self._player1_physical_activity_factory = player1_physical_activity_factory
        self._approved_application_ids = approved_application_ids
        self._operator_armed = operator_armed
        self._prepare_environment = prepare_environment
        from automation_studio.strategy_memory import VerifiedStrategyMemoryStore

        if strategy_memory_store is not None and strategy_memory_repository is not None:
            raise ValueError(
                "STRATEGY_MEMORY_STORE_AND_REPOSITORY_MUTUALLY_EXCLUSIVE"
            )
        self._strategy_memory_store = strategy_memory_store or VerifiedStrategyMemoryStore(
            durable_repository=strategy_memory_repository
        )
        from automation_studio.behavior_learning import BehaviorLearningEvidenceStore

        if behavior_learning_store is not None and behavior_learning_repository is not None:
            raise ValueError(
                "BEHAVIOR_LEARNING_STORE_AND_REPOSITORY_MUTUALLY_EXCLUSIVE"
            )
        self._behavior_learning_store = behavior_learning_store or BehaviorLearningEvidenceStore(
            durable_repository=behavior_learning_repository
        )
        from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator

        self._behavior_reliability_evaluator = BehaviorReliabilityEvaluator(
            self._behavior_learning_store,
            policy=behavior_reliability_policy,
        )
        if constrained_goal_provider_resolver is not None and goal_model_provider_host is not None:
            raise ValueError("GOAL_MODEL_PROVIDER_RESOLVER_AND_HOST_MUTUALLY_EXCLUSIVE")
        self._post_p_environment_provider = post_p_environment_provider
        self._window_target_lease_provider = window_target_lease_provider
        self._window_target_lease_validator = window_target_lease_validator
        self._goal_model_provider_host = goal_model_provider_host
        self._constrained_goal_provider_resolver = (
            goal_model_provider_host.resolve
            if goal_model_provider_host is not None
            else constrained_goal_provider_resolver
        )
        if self._task_journal is not None:
            self._own_task_journal()

    def _own_task_journal(self) -> bool:
        if self._task_journal is None:
            return False
        if self._task_host_epoch:
            return True
        # Reuse the existing OS lifetime lock, not a PID-file claim. A second
        # Qt process may read, but cannot replace the current writer's epoch.
        from automation_studio.resident_product_process import ResidentSingleInstanceLock
        writer = ResidentSingleInstanceLock(self._task_journal.path.with_suffix(".writer.lock"),
            owner_path=self._task_journal.path.with_suffix(".writer.owner.json"))
        if not writer.acquire():
            return False
        epoch = uuid.uuid4().hex
        try:
            reconciliation = self._task_journal.begin_host_epoch(host_epoch=epoch,
                host_id="qt-canonical:" + epoch, process_id=os.getpid(), started_at_ms=int(time.time() * 1000))
            self._task_journal.mark_host_state(host_epoch=epoch, state="IDLE", updated_at_ms=int(time.time() * 1000), include_snapshot=False)
        except Exception:
            writer.release()
            raise
        self._task_journal_writer, self._task_host_epoch = writer, epoch
        self._task_reconciliation = reconciliation.to_dict()
        if reconciliation.safety_blocked:
            safety_snap = dict(self._task_journal.safety_snapshot().get("safety", {}) or {})
            blocked_run_id = str(
                reconciliation.recovered_run_id or safety_snap.get("run_id", "") or ""
            )
            self.quarantine_application(
                reason=reconciliation.safety_reason or str(safety_snap.get("reason", "") or ""),
                run_id=blocked_run_id,
                cleanup_receipt={
                    "source": "qt_canonical_startup_reconciliation",
                    "terminal_reason": (
                        reconciliation.recovered_terminal_reason
                        or str(safety_snap.get("terminal_reason", "") or "")
                    ),
                    "input_safety_uncertain": bool(
                        reconciliation.input_safety_uncertain
                        or safety_snap.get("input_safety_uncertain", False)
                    ),
                    "previous_host_epoch": str(
                        safety_snap.get("host_epoch")
                        or reconciliation.previous_host_epoch
                        or ""
                    ),
                    "previous_host_pid": int(safety_snap.get("previous_host_pid", 0) or 0),
                    "previous_host_started_at_ms": int(
                        safety_snap.get("previous_host_started_at_ms", 0) or 0
                    ),
                    "terminal_input_release_confirmed": bool(
                        safety_snap.get("terminal_input_release_confirmed", False)
                    ),
                    "runtime_resume_attempted": False,
                },
            )
        return True

    def compact_task_journal(self) -> dict[str, Any]:
        with self._lock:
            if self._active:
                return {"ok": False, "error_code": "RESIDENT_RUN_JOURNAL_ACTIVE_RUN_PRESENT"}
            if self._task_journal is None:
                return {"ok": False, "error_code": "RESIDENT_RUN_JOURNAL_SQLITE_REQUIRED"}
            if not self._own_task_journal():
                return {"ok": False, "error_code": "APPLICATION_TASK_JOURNAL_BUSY"}
            return self._task_journal.compact_database()

    def close_task_journal(self) -> None:
        with self._lock:
            if self._active:
                raise CanonicalApplicationAdmissionError(APPLICATION_RUN_BUSY, "canonical run still active at shutdown")
            if self._task_journal_writer is not None:
                try:
                    self._task_journal.mark_host_state(host_epoch=self._task_host_epoch,
                        state="STOPPED", shutdown_confirmed=True, updated_at_ms=int(time.time() * 1000), include_snapshot=False)
                finally:
                    self._task_journal_writer.release()
                    self._task_journal_writer = None
                    self._task_host_epoch = ""

    def _continuity_sources_locked(self) -> tuple[bool, list[tuple[str, ResidentRunJournalRepository]]]:
        owned = bool(self._task_host_epoch)
        sources: list[tuple[str, ResidentRunJournalRepository]] = []
        if self._task_journal is not None:
            sources.append(("Qt Canonical", self._task_journal))
        resident_path = default_resident_run_journal_path()
        if resident_path is None and self._task_journal is not None:
            resident_path = self._task_journal.path.with_name("resident_run_journal.json")
        if resident_path is not None and resident_path.exists():
            sources.append(("Resident", ResidentRunJournalRepository(resident_path)))
        return owned, sources

    def task_continuity_snapshot(self, *, task_id: str = "", document_sha256: str = "",
                                 goal_revision: str = "") -> dict[str, Any]:
        with self._lock:
            owned, sources = self._continuity_sources_locked()
            views = []
            for owner, journal in sources:
                view = journal.task_continuity(task_id=task_id, document_sha256=document_sha256,
                    goal_revision=goal_revision)
                views.append({"owner": owner, "journal_path": str(journal.path), **view})
            return {"read_only": True, "execution_authority": False, "qt_writer_owned": owned,
                "admission_block": self._quarantine_reason if self._quarantined else "",
                "qt_process_id": os.getpid(), "qt_host_epoch": self._task_host_epoch,
                "startup_reconciliation": self._task_reconciliation, "sources": views}

    def task_continuity_page_snapshot(
        self,
        *,
        task_id: str = "",
        document_sha256: str = "",
        goal_revision: str = "",
        source_owner: str = "",
        run_id: str = "",
        page: int = 1,
        page_size: int = 50,
        step_filter: str = "all",
        node_query: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            owned, sources = self._continuity_sources_locked()
            views = []
            for owner, journal in sources:
                is_target = not source_owner or str(source_owner) == owner
                view = journal.task_continuity_page(
                    task_id=task_id,
                    document_sha256=document_sha256,
                    goal_revision=goal_revision,
                    run_id=run_id if is_target else "",
                    page=page if is_target else 1,
                    page_size=page_size if is_target else 1,
                    step_filter=step_filter if is_target else "all",
                    node_query=node_query if is_target else "",
                )
                views.append({"owner": owner, "journal_path": str(journal.path), **view})
            return {
                "read_only": True,
                "execution_authority": False,
                "qt_writer_owned": owned,
                "admission_block": self._quarantine_reason if self._quarantined else "",
                "qt_process_id": os.getpid(),
                "qt_host_epoch": self._task_host_epoch,
                "startup_reconciliation": self._task_reconciliation,
                "sources": views,
            }

    def task_continuity_step_detail(
        self,
        *,
        owner: str = "",
        run_id: str,
        ordinal: int | None = None,
        tick_index: int | None = None,
        node_id: str = "",
    ) -> dict[str, Any] | None:
        with self._lock:
            _, sources = self._continuity_sources_locked()
            for source_owner_name, journal in sources:
                if owner and source_owner_name != str(owner):
                    continue
                detail = journal.read_step_detail(
                    run_id=run_id,
                    ordinal=ordinal,
                    tick_index=tick_index,
                    node_id=node_id,
                )
                if detail is not None:
                    return {"owner": source_owner_name, "journal_path": str(journal.path), **detail}
            return None

    def _record_task_evidence(self, evidence: dict[str, Any]) -> None:
        try:
            self._task_journal.record_execution_evidence(host_epoch=self._task_host_epoch, evidence=evidence)
        except Exception:
            self._quarantined = True
            self._quarantine_reason = "APPLICATION_TASK_JOURNAL_WRITE_FAILED"
            self._quarantine_run_id = str(evidence.get("run_id", ""))
            self._quarantine_cleanup_receipt = {
                "previous_host_pid": os.getpid(),
                "previous_host_epoch": self._task_host_epoch,
            }
            raise

    def _finish_task_journal(self, ticket: CanonicalApplicationRunTicket, *, terminal_reason: str,
                             cleanup_complete: bool, release_confirmed: bool,
                             receipt: Any = None, execution_error: str = "") -> None:
        try:
            self._task_journal.mark_run_terminal(host_epoch=self._task_host_epoch, run_id=ticket.run_id,
                terminal_reason=terminal_reason, terminal_at_ms=int(time.time() * 1000),
                cleanup_complete=cleanup_complete, terminal_input_release_confirmed=release_confirmed,
                canonical_receipt=receipt.to_dict() if receipt is not None else None,
                execution_error=execution_error, include_snapshot=False)
        except Exception:
            self._quarantined = True
            self._quarantine_reason = "APPLICATION_TASK_JOURNAL_WRITE_FAILED"
            self._quarantine_run_id = ticket.run_id
            self._quarantine_cleanup_receipt = {
                "previous_host_pid": os.getpid(),
                "previous_host_epoch": self._task_host_epoch,
            }
            raise

    def preflight(self, request: CanonicalApplicationRunRequest,
                  *, services: RuntimeServiceBundle | None = None) -> dict[str, Any]:
        """Inspect a saved source without reserving a Run or granting authority."""
        from automation_studio.canonical_product_run_service import preflight_canonical_product
        # An inquiry never constructs an authorization, even if a caller supplied
        # operator booleans. Runtime service creation remains execute()'s job.
        safe_request = replace(request, max_steps=request.max_steps or 100,
            operator_confirmed_real_input=False, operator_confirmed_target_preparation=False)
        supplied = services or RuntimeServiceBundle()
        supplied = replace(supplied,
            window_target_lease_provider=self._window_target_lease_provider or supplied.window_target_lease_provider,
            window_target_lease_validator=self._window_target_lease_validator or supplied.window_target_lease_validator)
        report = preflight_canonical_product(self._product_request(safe_request), services=supplied)
        report["execution_mode"] = safe_request.normalized_mode()
        report["input_authorization_created"] = False
        return report

    @staticmethod
    def preview_input_target(
        project_path: Path, *, window_service: Any, window_target_status: Callable[[], Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Inspect the intended live target without opening the application run journal."""
        from automation_studio.canonical_product_run_service import preflight_canonical_product

        request = _select_saved_blueprint_live_execution_mode(CanonicalApplicationRunRequest(
            project_path, max_steps=100, execution_mode=APPLICATION_MODE_LIVE_AUTO))
        report = preflight_canonical_product(
            CanonicalApplicationRunService._product_request(request),
            services=RuntimeServiceBundle(input_window_service=window_service),
            window_target_status=window_target_status,
        )
        report["input_authorization_created"] = False
        return report

    @property
    def physical_hid_input_ownership(self) -> Any:
        return self._physical_hid_input_ownership

    def set_capture_diagnostics_observer_factory(
        self,
        factory: Callable[[str], Callable[[Mapping[str, Any]], Any] | None] | None,
    ) -> None:
        """Attach a product-owned read-only capture-event projection factory.

        The callback receives capture diagnostics emitted by the already-
        materialized canonical capture session. It does not create capture,
        Runner, RuntimePlan or input authority.
        """

        with self._lock:
            self._capture_diagnostics_observer_factory = factory

    def set_frame_data_plane_publisher_factory(
        self,
        factory: Callable[[str], Callable[[Any], Mapping[str, Any]] | None] | None,
    ) -> None:
        """Attach the product-owned bounded latest-frame pixel projection factory."""

        with self._lock:
            self._frame_data_plane_publisher_factory = factory

    def set_scene_state_projection_observer_factory(
        self,
        factory: Callable[[str], Callable[[Mapping[str, Any]], Any] | None] | None,
    ) -> None:
        """Attach a run-scoped read-only committed SceneState projection factory."""

        with self._lock:
            self._scene_state_projection_observer_factory = factory

    def _retain_completed_locked(self, run: _ReservedApplicationRun) -> None:
        self._completed[run.ticket.run_id] = run.view_store
        self._completed.move_to_end(run.ticket.run_id)
        while len(self._completed) > self._completed_retention:
            self._completed.popitem(last=False)

    def _terminalize_reserved_locked(self, run: _ReservedApplicationRun, reason: str) -> None:
        if run.execution_state != "reserved":
            return
        run.execution_state = "aborted"
        run.control.finish("cancelled", reason)
        current = run.view_store.snapshot()
        if not current.terminal:
            now = utc_timestamp_ms()
            run.view_store.publish(
                replace(
                    current,
                    revision=current.revision + 1,
                    lifecycle_state=LIFECYCLE_CANCELLED,
                    updated_at=now,
                    terminal_at=now,
                    terminal_reason=str(reason),
                )
            )
        self._active.pop(run.ticket.run_id, None)
        lease = run.process_admission_lease
        run.process_admission_lease = None
        if lease is not None:
            lease.release()
        self._retain_completed_locked(run)

        if self._task_journal is not None:
            self._finish_task_journal(run.ticket, terminal_reason=reason,
                cleanup_complete=True, release_confirmed=True)

    def _expire_abandoned_reservations_locked(self, now: float | None = None) -> tuple[str, ...]:
        current_now = float(self._monotonic_fn() if now is None else now)
        expired: list[str] = []
        for run_id, run in list(self._active.items()):
            if run.execution_state != "reserved":
                continue
            if run.reservation_deadline_monotonic <= 0.0:
                continue
            if current_now < run.reservation_deadline_monotonic:
                continue
            self._terminalize_reserved_locked(run, APPLICATION_RESERVATION_EXPIRED)
            expired.append(run_id)
        return tuple(expired)

    def _observe_terminal_cleanup(self, run_id: str, receipt: Mapping[str, Any]) -> None:
        cleanup = deepcopy(dict(receipt or {}))
        with self._lock:
            run = self._active.get(str(run_id or ""))
            if run is not None:
                run.cleanup_receipt = cleanup
            cleanup_complete = bool(cleanup.get("cleanup_complete", False))
            input_release_confirmed = bool(
                cleanup.get("terminal_input_release_confirmed", False)
            )
            if cleanup_complete and input_release_confirmed:
                return
            cleanup.setdefault("previous_host_pid", os.getpid())
            self._quarantine_release_retry = None
            self._quarantine_release_verification = {}
            self._quarantined = True
            self._quarantine_run_id = str(run_id or "")
            self._quarantine_cleanup_receipt = cleanup
            if not input_release_confirmed:
                self._quarantine_reason = "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
            else:
                self._quarantine_reason = "TERMINAL_CLEANUP_INCOMPLETE"

    def _retain_quarantine_release_retry(
        self, run_id: str, retry: Callable[[], dict[str, Any]]
    ) -> None:
        with self._lock:
            if (
                self._quarantine_run_id == run_id
                and self._quarantine_reason == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
            ):
                self._quarantine_release_retry = retry

    def peek_body_input_state(self) -> dict[str, Any]:
        """Read canonical owners without expiring reservations or granting input."""
        with self._lock:
            active = tuple(self._active.values())
            active_ids = tuple(self._active)
            run = active[0] if len(active) == 1 else None
            provider = run.actuation_snapshot_provider if run is not None else None
            payload = {
                "source": "CanonicalApplicationRunService",
                "active_run_ids": [item.ticket.run_id for item in active],
                "run_id": run.ticket.run_id if run is not None else "",
                "execution_mode": run.ticket.request.normalized_mode() if run is not None else "",
                "quarantined": self._quarantined,
                "reason": self._quarantine_reason,
                "cleanup_receipt": deepcopy(self._quarantine_cleanup_receipt),
                "actuation": {},
                "read_only": True,
            }
        if provider is not None:
            try:
                payload["actuation"] = deepcopy(dict(provider()))
            except Exception as exc:
                payload["read_error"] = f"{type(exc).__name__}:{exc}"
        with self._lock:
            if tuple(self._active) != active_ids or (
                run is not None and run.actuation_snapshot_provider is not provider
            ):
                payload["actuation"] = {}
                payload["read_error"] = "CANONICAL_RUN_CHANGED_DURING_READ"
        return payload

    def _attach_actuation_snapshot(self, run_id: str, provider: Callable[[], Mapping[str, Any]]) -> None:
        with self._lock:
            run = self._active.get(run_id)
            if run is not None:
                run.actuation_snapshot_provider = provider

    def application_safety_snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._expire_abandoned_reservations_locked()
            return {
                "schema": CANONICAL_APPLICATION_SAFETY_SCHEMA,
                "contract": CANONICAL_APPLICATION_SAFETY_CONTRACT,
                "state": "QUARANTINED" if self._quarantined else "SAFE",
                "quarantined": bool(self._quarantined),
                "reason": str(self._quarantine_reason),
                "run_id": str(self._quarantine_run_id),
                "cleanup_receipt": deepcopy(self._quarantine_cleanup_receipt),
                "last_recovery": deepcopy(self._last_safety_recovery),
                "active_run_ids": tuple(sorted(self._active)),
                "active_run_count": len(self._active),
                "reservation_timeout_ms": int(self._reservation_timeout_ms),
                "parallel_execution_admitted": False,
                "unique_runner": True,
                "second_runner": False,
            }

    def quarantine_application(
        self,
        *,
        reason: str,
        run_id: str = "",
        cleanup_receipt: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Fail closed at application lifetime without gaining input authority.

        Phase 15C uses this only when durable restart reconciliation proves that
        a previous host epoch ended with unresolved safety. The method records
        application admission state; it does not dispatch input, restore any old
        run-scoped object, or fabricate Runtime/Runner terminal events.
        """

        with self._lock:
            self._expire_abandoned_reservations_locked()
            if self._active:
                raise CanonicalApplicationAdmissionError(
                    APPLICATION_RUN_BUSY,
                    "cannot externally quarantine canonical application while a run is active",
                )
            reason = str(reason or "APPLICATION_SAFETY_QUARANTINED")
            run_id = str(run_id or "")
            if (self._quarantine_run_id, self._quarantine_reason) != (run_id, reason):
                self._quarantine_release_retry = None
                self._quarantine_release_verification = {}
            self._quarantined = True
            self._quarantine_reason = reason
            self._quarantine_run_id = run_id
            self._quarantine_cleanup_receipt = deepcopy(dict(cleanup_receipt or {}))
            return self.application_safety_snapshot()

    def _evaluate_quarantine_recovery_checks_locked(
        self,
        *,
        journal: Any | None = None,
        host_epoch: str = "",
        host_busy: bool = False,
        host_stopped_or_stopping: bool = False,
        physical_release_verifier: Callable[[], Mapping[str, Any]] | None = None,
        old_host_liveness_probe: Callable[[int, int], bool | None] | None = None,
    ) -> dict[str, Any]:
        from automation_studio.resident_run_journal import os_process_identity_alive

        self._expire_abandoned_reservations_locked()
        target_journal = journal if journal is not None else self._task_journal
        journal_snap = (
            dict(target_journal.safety_snapshot() or {})
            if target_journal is not None and hasattr(target_journal, "safety_snapshot")
            else {}
        )
        journal_safety = dict(journal_snap.get("safety", {}) or {})
        current_host = dict(journal_snap.get("current_host", {}) or {})
        last_rec = dict(journal_snap.get("last_reconciliation", {}) or {})
        receipt = dict(self._quarantine_cleanup_receipt or {})

        blocked_run_id = str(
            self._quarantine_run_id or journal_safety.get("run_id", "") or ""
        )
        blocked_reason = str(
            self._quarantine_reason or journal_safety.get("reason", "") or ""
        )
        blocked_host_epoch = str(
            journal_safety.get("host_epoch")
            or receipt.get("previous_host_epoch")
            or journal_safety.get("previous_host_epoch")
            or last_rec.get("previous_host_epoch")
            or ""
        )
        effective_host_epoch = str(
            host_epoch
            or self._task_host_epoch
            or current_host.get("host_epoch")
            or ""
        )
        prev_pid = int(
            journal_safety.get("previous_host_pid")
            or receipt.get("previous_host_pid")
            or 0
        )
        prev_started = int(
            journal_safety.get("previous_host_started_at_ms")
            or receipt.get("previous_host_started_at_ms")
            or 0
        )

        blockers: list[str] = []
        if not self._quarantined:
            blockers.append("APPLICATION_NOT_QUARANTINED")
        if host_stopped_or_stopping:
            blockers.append("HOST_STOPPING_OR_STOPPED")
        if host_busy or self._active:
            blockers.append("ACTIVE_RUN_PRESENT")

        old_host_stopped_verified: bool | None
        if old_host_liveness_probe is not None or (
            prev_pid > 0 and prev_pid != os.getpid()
        ):
            probe_fn = old_host_liveness_probe or os_process_identity_alive
            try:
                alive = probe_fn(prev_pid, prev_started)
            except Exception:
                alive = None
            if alive is True:
                old_host_stopped_verified = False
                blockers.append(f"OLD_HOST_PROCESS_STILL_ACTIVE:pid={prev_pid}")
            elif alive is None:
                old_host_stopped_verified = None
                blockers.append(f"OLD_HOST_LIVENESS_UNKNOWN:pid={prev_pid}")
            else:
                old_host_stopped_verified = True
        elif prev_pid == os.getpid():
            if blocked_host_epoch and effective_host_epoch and blocked_host_epoch == effective_host_epoch:
                # Same live host epoch after active Run has already terminated/quarantined.
                old_host_stopped_verified = True
            else:
                old_host_stopped_verified = None
                blockers.append(f"OLD_HOST_LIVENESS_UNKNOWN:pid={prev_pid}")
        else:
            old_host_stopped_verified = None
            blockers.append("OLD_HOST_PID_MISSING_UNVERIFIED")

        ownership = self._physical_hid_input_ownership
        held_keys = tuple(sorted(ownership.held_keys))
        held_mouse_buttons = tuple(sorted(ownership.held_mouse_buttons))
        physical_ownership_clean = ownership.clean
        if not physical_ownership_clean:
            blockers.append("PHYSICAL_HID_OWNERSHIP_STILL_HELD")

        if physical_release_verifier is not None:
            try:
                verdict = dict(physical_release_verifier() or {})
            except Exception as exc:
                verdict = {
                    "ok": False,
                    "input_clean": False,
                    "reason": f"PHYSICAL_RELEASE_VERIFIER_ERROR:{type(exc).__name__}:{exc}",
                }
            if verdict.get("ok") is not True or verdict.get("input_clean") is not True:
                physical_release_verified = False
                reason_code = str(
                    verdict.get("reason") or "PHYSICAL_INPUT_RELEASE_UNVERIFIED"
                )
                release_detail = reason_code
                blockers.append(reason_code)
            else:
                physical_release_verified = bool(physical_ownership_clean)
                release_detail = str(verdict.get("detail") or "verified_clean")
        else:
            physical_release_verified = False
            release_detail = (
                "current_process_ownership_clean_external_release_unverified"
                if physical_ownership_clean
                else "current_process_ownership_held"
            )

        if (
            physical_ownership_clean
            and self._quarantine_release_verification
            and (physical_release_verifier is None or physical_release_verified)
        ):
            physical_release_verified = True
            release_detail = "owned_release_confirmed_by_original_transport"
        release_retry_available = bool(
            self._quarantine_release_retry is not None
            and blocked_reason == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
            and prev_pid == os.getpid()
            and blocked_host_epoch
            and blocked_host_epoch == effective_host_epoch
            and blockers == ["PHYSICAL_HID_OWNERSHIP_STILL_HELD"]
        )

        return {
            "schema": CANONICAL_APPLICATION_SAFETY_SCHEMA,
            "contract": CANONICAL_APPLICATION_SAFETY_CONTRACT,
            "quarantined": bool(self._quarantined),
            "blocked": bool(self._quarantined),
            "blocked_reason": blocked_reason,
            "blocked_run_id": blocked_run_id,
            "blocked_host_epoch": blocked_host_epoch,
            "current_host_epoch": effective_host_epoch,
            "previous_host_pid": prev_pid,
            "previous_host_started_at_ms": prev_started,
            "input_safety_uncertain": bool(
                journal_safety.get(
                    "input_safety_uncertain",
                    receipt.get("input_safety_uncertain", self._quarantined),
                )
            ),
            "terminal_input_release_confirmed": bool(
                journal_safety.get(
                    "terminal_input_release_confirmed",
                    receipt.get("terminal_input_release_confirmed", False),
                )
            ),
            "execution_mode": str(
                journal_safety.get("execution_mode")
                or receipt.get("execution_mode", "")
                or ""
            ),
            "source_blueprint_path": str(
                journal_safety.get("source_blueprint_path")
                or receipt.get("source_blueprint_path", "")
                or ""
            ),
            "old_host_stopped_verified": old_host_stopped_verified,
            "physical_ownership_clean": physical_ownership_clean,
            "physical_release_verified": physical_release_verified,
            "physical_release_detail": release_detail,
            "held_keys": held_keys,
            "held_mouse_buttons": held_mouse_buttons,
            "last_reconciliation": last_rec,
            "safety_recoveries": list(journal_snap.get("safety_recoveries", []) or []),
            "last_recovery": deepcopy(self._last_safety_recovery),
            "recovery_allowed": bool(self._quarantined and not blockers),
            "owned_input_release_retry_available": release_retry_available,
            "recovery_blockers": blockers,
            "resumes_old_run": False,
            "forges_old_release_confirmation": False,
        }

    def safety_recovery_snapshot(
        self,
        *,
        journal: Any | None = None,
        host_epoch: str = "",
        host_busy: bool = False,
        host_stopped_or_stopping: bool = False,
        physical_release_verifier: Callable[[], Mapping[str, Any]] | None = None,
        old_host_liveness_probe: Callable[[int, int], bool | None] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            return self._evaluate_quarantine_recovery_checks_locked(
                journal=journal,
                host_epoch=host_epoch,
                host_busy=host_busy,
                host_stopped_or_stopping=host_stopped_or_stopping,
                physical_release_verifier=physical_release_verifier,
                old_host_liveness_probe=old_host_liveness_probe,
            )

    def recover_quarantine(
        self,
        *,
        operator_confirmed: bool,
        expected_blocked_run_id: str = "",
        expected_host_epoch: str = "",
        operator_note: str = "",
        journal: Any | None = None,
        host_epoch: str = "",
        recovered_at_ms: int | None = None,
        host_busy: bool = False,
        host_stopped_or_stopping: bool = False,
        physical_release_verifier: Callable[[], Mapping[str, Any]] | None = None,
        old_host_liveness_probe: Callable[[int, int], bool | None] | None = None,
    ) -> dict[str, Any]:
        """Verify physical/host safety & explicit operator confirmation before clearing quarantine.

        Never clears historical uncertain facts or resumes old Runs/Runners/Inputs/Auth.
        """
        if operator_confirmed is not True:
            raise CanonicalApplicationAdmissionError(
                "OPERATOR_CONFIRMATION_REQUIRED",
                "safety recovery requires explicit operator confirmation",
            )
        with self._lock:
            status = self._evaluate_quarantine_recovery_checks_locked(
                journal=journal,
                host_epoch=host_epoch,
                host_busy=host_busy,
                host_stopped_or_stopping=host_stopped_or_stopping,
                physical_release_verifier=physical_release_verifier,
                old_host_liveness_probe=old_host_liveness_probe,
            )
            if not status["quarantined"]:
                raise CanonicalApplicationAdmissionError(
                    "APPLICATION_NOT_QUARANTINED",
                    "application is not currently safety quarantined",
                )
            if expected_host_epoch and str(status["current_host_epoch"] or "") != str(expected_host_epoch):
                raise CanonicalApplicationAdmissionError(
                    "SAFETY_RECOVERY_STALE_HOST_EPOCH",
                    f"host epoch changed before confirmation: expected={expected_host_epoch!r} actual={status['current_host_epoch']!r}",
                )
            if expected_blocked_run_id and str(status["blocked_run_id"] or "") != str(expected_blocked_run_id):
                raise CanonicalApplicationAdmissionError(
                    "SAFETY_RECOVERY_STALE_RUN_ID",
                    f"blocked run_id changed before confirmation: expected={expected_blocked_run_id!r} actual={status['blocked_run_id']!r}",
                )
            if status["owned_input_release_retry_available"]:
                release = self._quarantine_release_retry()
                if release.get("input_clean") is not True or not self._physical_hid_input_ownership.clean:
                    raise CanonicalApplicationAdmissionError(
                        "PHYSICAL_HID_OWNERSHIP_STILL_HELD",
                        str(release.get("reason") or "residual input release not confirmed"),
                    )
                self._quarantine_release_verification = release
                self._quarantine_release_retry = None
                status = self._evaluate_quarantine_recovery_checks_locked(
                    journal=journal,
                    host_epoch=host_epoch,
                    host_busy=host_busy,
                    host_stopped_or_stopping=host_stopped_or_stopping,
                    physical_release_verifier=physical_release_verifier,
                    old_host_liveness_probe=old_host_liveness_probe,
                )
            blockers = list(status["recovery_blockers"])
            if blockers:
                raise CanonicalApplicationAdmissionError(
                    blockers[0],
                    "cannot confirm safety recovery while blockers remain: " + ", ".join(blockers),
                )

            resolved_recovered_ms = (
                int(time.time() * 1000)
                if recovered_at_ms is None
                else int(recovered_at_ms)
            )
            verification_summary = {
                "old_host_stopped_verified": bool(status["old_host_stopped_verified"]),
                "physical_ownership_clean": bool(status["physical_ownership_clean"]),
                "physical_release_verified": bool(status["physical_release_verified"]),
                "physical_release_detail": str(status["physical_release_detail"]),
                "previous_host_pid": int(status["previous_host_pid"]),
            }
            if self._quarantine_release_verification:
                verification_summary["owned_input_release"] = deepcopy(self._quarantine_release_verification)
            target_journal = journal if journal is not None else self._task_journal
            recovery_record: dict[str, Any] = {
                "recovered_at_ms": resolved_recovered_ms,
                "operator_confirmed": True,
                "operator_note": str(operator_note or "")[:500],
                "host_epoch": str(status["current_host_epoch"] or ""),
                "blocked_run_id": str(status["blocked_run_id"] or ""),
                "blocked_reason": str(status["blocked_reason"] or ""),
                "blocked_host_epoch": str(status["blocked_host_epoch"] or ""),
                "historical_run_preserved_uncertain": True,
                "forged_historical_release_confirmation": False,
                "runtime_resume_attempted": False,
                "verification": verification_summary,
            }
            if target_journal is not None and bool(
                dict(target_journal.safety_snapshot().get("safety", {}) or {}).get("blocked", False)
            ):
                ack = target_journal.acknowledge_safety_recovery(
                    expected_host_epoch=str(status["current_host_epoch"] or ""),
                    recovered_at_ms=resolved_recovered_ms,
                    operator_confirmed=True,
                    expected_blocked_run_id=str(expected_blocked_run_id or ""),
                    operator_note=operator_note,
                    verification=verification_summary,
                )
                recovery_record = dict(ack.get("recovery") or recovery_record)

            self._quarantined = False
            self._quarantine_reason = ""
            self._quarantine_run_id = ""
            self._quarantine_cleanup_receipt = {}
            self._quarantine_release_retry = None
            self._quarantine_release_verification = {}
            self._last_safety_recovery = deepcopy(recovery_record)
            return {
                "recovered": True,
                "quarantined": False,
                "blocked_run_id": str(status["blocked_run_id"] or ""),
                "blocked_reason": str(status["blocked_reason"] or ""),
                "blocked_host_epoch": str(status["blocked_host_epoch"] or ""),
                "host_epoch": str(status["current_host_epoch"] or ""),
                "resumes_old_run": False,
                "forges_old_release_confirmation": False,
                "fresh_admission_required_for_next_run": True,
                "recovery": deepcopy(recovery_record),
                "safety": self.application_safety_snapshot(),
            }

    def abort_reservation(
        self,
        ticket: CanonicalApplicationRunTicket,
        *,
        reason: str = APPLICATION_RESERVATION_ABORTED,
    ) -> CanonicalApplicationReservationAbortResult:
        run_id = str(ticket.run_id or "")
        with self._lock:
            self._expire_abandoned_reservations_locked()
            run = self._active.get(run_id)
            if run is None:
                return CanonicalApplicationReservationAbortResult(
                    schema=CANONICAL_APPLICATION_SAFETY_SCHEMA,
                    contract=CANONICAL_APPLICATION_SAFETY_CONTRACT,
                    run_id=run_id,
                    accepted=False,
                    terminalized=False,
                    reason="reservation_not_active",
                    active=False,
                )
            if run.ticket.reservation_token != ticket.reservation_token:
                raise CanonicalApplicationAdmissionError(
                    "APPLICATION_RESERVATION_TOKEN_MISMATCH",
                    "reservation token does not match active ticket",
                )
            if run.execution_state != "reserved":
                return CanonicalApplicationReservationAbortResult(
                    schema=CANONICAL_APPLICATION_SAFETY_SCHEMA,
                    contract=CANONICAL_APPLICATION_SAFETY_CONTRACT,
                    run_id=run_id,
                    accepted=False,
                    terminalized=False,
                    reason="reservation_already_executing",
                    active=True,
                )
            terminal_reason = str(reason or APPLICATION_RESERVATION_ABORTED)
            self._terminalize_reserved_locked(run, terminal_reason)
            return CanonicalApplicationReservationAbortResult(
                schema=CANONICAL_APPLICATION_SAFETY_SCHEMA,
                contract=CANONICAL_APPLICATION_SAFETY_CONTRACT,
                run_id=run_id,
                accepted=True,
                terminalized=True,
                reason=terminal_reason,
                active=False,
            )

    def strategy_memory_diagnostics(self) -> dict[str, Any]:
        """Return a detached host-owned memory snapshot for product diagnostics."""

        return self._strategy_memory_store.snapshot()

    def strategy_memory_context_snapshot(self) -> dict[str, Any]:
        """Return the existing Strategy Memory owner's detached BE1-compatible snapshot."""

        return deepcopy(self._strategy_memory_store.immutable_snapshot())

    def record_retained_capability_episode(
        self, outcome: CanonicalApplicationRunOutcome, *, capability_id: str, revision: str,
        expected_revision: int,
    ) -> dict[str, Any] | None:
        """Attribute a retained capability to the canonical Run's verified terminal facts."""
        from automation_studio.strategy_memory import STRATEGY_EPISODE_SCHEMA

        receipt = outcome.receipt
        if not self._verified_artifact_terminal(outcome, source_surface="computer_use_d3"):
            return None
        truth = terminal_receipt_truth(receipt.to_dict())
        effect_state = receipt.semantic_verification.get("state")
        if not truth["body_clean"] or effect_state != truth["effect_state"]:
            return None
        if effect_state == "VERIFIED" and truth["verified_learning_eligible"]:
            success = True
        elif effect_state == "REJECTED":
            success = False
        else:
            return None
        episode = {
            "schema": STRATEGY_EPISODE_SCHEMA, "episode_kind": "retained_capability_run",
            "episode_id": f"strategy.retained.{receipt.run_id}", "run_id": receipt.run_id,
            "memory_scope_id": "desktop_computer_use", "strategy_set_revision": revision,
            "strategy_id": capability_id, "snapshot_revision": expected_revision,
            "verified": True, "success": success,
            "outcome": "verified_success" if success else "verified_failure",
            "terminal_reason": receipt.terminal_reason, "source_blueprint_sha256": receipt.source_blueprint_sha256,
            "duration_ms": int(getattr(outcome.result, "run_elapsed_ms", 0) or 0),
            "completed_at_ns": time.time_ns(),
        }
        return self._strategy_memory_store.compare_and_swap_commit(
            episode, expected_revision=expected_revision, max_history_per_signature=32,
        )

    def _verified_artifact_terminal(self, outcome, *, source_surface):
        receipt, request = outcome.receipt, outcome.request
        cleanup = receipt.terminal_cleanup_receipt
        return (
            request.source_surface == source_surface and request.operator_confirmed_real_input
            and request.training_enabled is not False
            and request.expected_source_sha256 and receipt.source_blueprint_sha256 == request.expected_source_sha256
            and receipt.runner_started and receipt.identity_match and receipt.standard_compiler
            and receipt.unique_runner and not receipt.second_runner and outcome.run_id == receipt.run_id
            and receipt.run_state in {"completed", "failed", "timeout"}
            and cleanup.get("terminal_input_release_confirmed") is True and cleanup.get("cleanup_complete") is True
            and self._physical_hid_input_ownership.clean
            and not (request.cancellation_event and request.cancellation_event.is_set())
        )

    def record_bandit_variant_episode(
        self, outcome: CanonicalApplicationRunOutcome, *, memory_scope_id: str, strategy_set_revision: str,
        strategy_id: str, expected_revision: int, baseline_duration_ms=None, l2_report_digest="",
    ) -> dict[str, Any] | None:
        """Record one eligible live trial against its run-fixed memory revision."""
        from automation_studio.strategy_memory import BANDIT_EPISODE_KIND, STRATEGY_EPISODE_SCHEMA, compute_verifiable_proxy_reward

        receipt = outcome.receipt
        control = receipt.terminal_control
        if (not self._verified_artifact_terminal(outcome, source_surface="bandit_parameter_trial")
                or receipt.execution_settings.get("real_input") is not True
                or control.get("cancel_requested") or control.get("stop_requested")
                or self.application_safety_snapshot()["quarantined"]):
            return None
        duration = getattr(outcome.result, "run_elapsed_ms", None)
        if strategy_id == "baseline" and not baseline_duration_ms:
            baseline_duration_ms = duration
        score = compute_verifiable_proxy_reward(receipt, outcome.result,
            baseline_duration_ms=baseline_duration_ms, run_timeout_ms=control.get("run_timeout_ms"))
        if score is None:
            return None
        success = score["reward_breakdown"]["completed"]
        episode = {
            "schema": STRATEGY_EPISODE_SCHEMA, "episode_kind": BANDIT_EPISODE_KIND,
            "episode_id": f"strategy.bandit.{receipt.run_id}", "run_id": receipt.run_id,
            "memory_scope_id": memory_scope_id, "strategy_set_revision": strategy_set_revision,
            "strategy_id": strategy_id, "snapshot_revision": expected_revision, "verified": True,
            "success": success, "outcome": "verified_success" if success else "verified_failure",
            "terminal_reason": receipt.terminal_reason, "source_blueprint_sha256": receipt.source_blueprint_sha256,
            "l2_report_digest": l2_report_digest, "duration_ms": duration or 0, "completed_at_ns": time.time_ns(),
            **score,
        }
        return self._strategy_memory_store.compare_and_swap_commit(
            episode, expected_revision=expected_revision, max_history_per_signature=64,
        )

    def admit_reviewed_strategy_episode(
        self,
        admission: Mapping[str, Any],
        *,
        expected_revision: int,
        review_owner: Any = None,
    ) -> dict[str, Any]:
        """Admit one explicit reviewed terminal strategy fact through host-owned CAS.

        This is a source-neutral post-run learning seam, not a Runner write path.
        The admission module validates human review + terminal verification facts,
        derives a content-addressed StrategyEpisode, and reuses the existing
        VerifiedStrategyMemoryStore compare-and-swap contract.
        """

        from automation_studio.reviewed_strategy_episode_admission import (
            admit_reviewed_strategy_episode,
        )

        return admit_reviewed_strategy_episode(
            self._strategy_memory_store,
            admission,
            expected_revision=expected_revision,
            review_owner=review_owner,
        )

    def behavior_learning_diagnostics(self) -> dict[str, Any]:
        """Return detached host-owned self-authored Behavior learning state."""

        snapshot = self._behavior_learning_store.snapshot()
        snapshot["reliability"] = self._behavior_reliability_evaluator.snapshot()
        return snapshot

    def _assert_resident_ready_for_request(
        self,
        request: CanonicalApplicationRunRequest,
    ) -> None:
        """Fail closed before reservation when a live body run needs Resident.

        Dry-run/read-only authoring remains process-local. Real-input and target-
        preparation modes depend on Resident-owned body/window authority in the
        default product composition and must not begin from a dead Resident.
        """

        mode = request.normalized_mode()
        if mode not in {
            APPLICATION_MODE_APPROVED_REAL_INPUT,
            APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            APPLICATION_MODE_APPROVED_TARGET_PREPARATION,
        }:
            return
        probe = self._resident_readiness_probe
        if probe is None:
            return
        try:
            snapshot = probe()
        except Exception as exc:
            raise CanonicalApplicationAdmissionError(
                APPLICATION_RESIDENT_UNAVAILABLE,
                f"Resident control is unavailable for {mode}: {type(exc).__name__}: {exc}",
            ) from exc

        if isinstance(snapshot, Mapping):
            ready = bool(snapshot.get("ready", snapshot.get("ok", False)))
            detail = str(
                snapshot.get("detail", "")
                or snapshot.get("reason", "")
                or "Resident health/readiness probe rejected the live run"
            )
        else:
            ready = bool(snapshot)
            detail = "Resident health/readiness probe rejected the live run"

        if not ready:
            raise CanonicalApplicationAdmissionError(
                APPLICATION_RESIDENT_UNAVAILABLE,
                detail,
            )

    def _acquire_process_admission(self) -> ProductRunProcessAdmissionLease | None:
        if self._process_admission is None:
            return None
        try:
            return self._process_admission.acquire()
        except ProductRunProcessAdmissionBusy as exc:
            raise CanonicalApplicationAdmissionError(
                APPLICATION_RUN_BUSY, f"another normal product host owns canonical run admission: {exc}",
            ) from exc

    def claim_task(self, cancellation: threading.Event) -> None:
        """Retain the existing run-admission lease across steps of an interactive task."""
        with self._lock:
            self._expire_abandoned_reservations_locked()
            if cancellation.is_set():
                raise CanonicalApplicationAdmissionError("APPLICATION_REQUEST_CANCELLED_BEFORE_ADMISSION")
            if self._active or (self._task_cancellation is not None and self._task_cancellation is not cancellation):
                raise CanonicalApplicationAdmissionError(APPLICATION_RUN_BUSY, "canonical application is occupied")
            if self._task_journal is not None and not self._own_task_journal():
                raise CanonicalApplicationAdmissionError("APPLICATION_TASK_JOURNAL_BUSY")
            if self._quarantined:
                raise CanonicalApplicationAdmissionError(APPLICATION_SAFETY_QUARANTINED, self._quarantine_reason)
            if self._task_cancellation is cancellation:
                return
            self._task_process_lease = self._acquire_process_admission()
            self._task_cancellation = cancellation

    @property
    def approved_application_ids(self) -> tuple[str, ...]:
        return tuple(self._approved_application_ids) if self._operator_armed and self._prepare_environment else ()

    def release_task(self, cancellation: threading.Event) -> None:
        with self._lock:
            if self._task_cancellation is not cancellation:
                return
            if self._active:
                raise CanonicalApplicationAdmissionError(APPLICATION_RUN_BUSY, "task still has an active run")
            if self._task_process_lease is not None:
                self._task_process_lease.release()
                self._task_process_lease = None
            self._task_cancellation = None

    @cached_property
    def _builtin_catalog_revision(self) -> str:
        # Built-in specs are fixed for the lifetime of this application service.
        from automation_studio.capability_discovery import build_capability_catalog_snapshot
        return build_capability_catalog_snapshot(default_registry()).catalog_revision

    @observe_background_work("execution_prepare.application.reserve")
    def reserve(self, request: CanonicalApplicationRunRequest) -> CanonicalApplicationRunTicket:
        if request.resumed_from_run_id and (not request.operator_confirmed_real_input or request.self_check
                or request.execution_mode != APPLICATION_MODE_LIVE_AUTO
                or request.resumed_from_run_id == request.requested_run_id):
            raise CanonicalApplicationAdmissionError("RESUME_FRESH_LIVE_CONFIRMATION_REQUIRED")
        if request.cancellation_event is not None and request.cancellation_event.is_set():
            raise CanonicalApplicationAdmissionError("APPLICATION_REQUEST_CANCELLED_BEFORE_ADMISSION")
        handoff = (_AtomicCompileHandoff(request.execution_admission_check.atomic_source)
                   if isinstance(request.execution_admission_check, _PreparedObservationAdmission)
                   else None)
        request = resolve_saved_blueprint_live_execution_request(request, _handoff=handoff)
        request = resolve_saved_blueprint_execution_bounds(request, _handoff=handoff)
        request.normalized_mode()
        self._assert_resident_ready_for_request(request)
        source_path = Path(request.project_path).resolve()
        process_lease: ProductRunProcessAdmissionLease | None = None
        try:
            with self._lock:
                if self._task_cancellation is None:
                    process_lease = self._acquire_process_admission()
                elif request.cancellation_event is not self._task_cancellation:
                    raise CanonicalApplicationAdmissionError(APPLICATION_RUN_BUSY, "canonical application owns an interactive task")
                if self._task_journal is not None and not self._own_task_journal():
                    raise CanonicalApplicationAdmissionError("APPLICATION_TASK_JOURNAL_BUSY",
                        "another Qt process owns this task journal; history remains read-only")
                self._expire_abandoned_reservations_locked()
                if self._quarantined:
                    raise CanonicalApplicationAdmissionError(
                        APPLICATION_SAFETY_QUARANTINED,
                        self._quarantine_reason or "previous run cleanup safety is unresolved",
                    )
                if self._active:
                    active_ids = ",".join(sorted(self._active))
                    raise CanonicalApplicationAdmissionError(
                        APPLICATION_RUN_BUSY,
                        f"canonical application already owns active reservation/run: {active_ids}",
                    )

                if request.cancellation_event is not None and request.cancellation_event.is_set():
                    raise CanonicalApplicationAdmissionError("APPLICATION_REQUEST_CANCELLED_BEFORE_ADMISSION")
                product_request = self._product_request(request)
                control = create_canonical_product_run_control(product_request)
                control.cancellation_event = request.cancellation_event
                run_id = str(control.run_id or "")
                if run_id == self._last_safety_recovery.get("blocked_run_id"):
                    raise CanonicalApplicationAdmissionError("SAFETY_RECOVERY_REQUIRES_NEW_RUN_ID")
                now = float(self._monotonic_fn())
                ticket = CanonicalApplicationRunTicket(
                    schema=CANONICAL_APPLICATION_RUN_SCHEMA,
                    contract=CANONICAL_APPLICATION_RUN_CONTRACT,
                    reservation_token=uuid.uuid4().hex,
                    run_id=run_id,
                    request=request,
                    source_blueprint_path=str(source_path),
                    reservation_timeout_ms=int(self._reservation_timeout_ms),
                )
                view_store = create_product_run_view_store(
                    run_id=run_id,
                    source_blueprint_path=str(source_path),
                )
                prepared_source_hash = ""
                if isinstance(request.execution_admission_check, _PreparedObservationAdmission):
                    try:
                        prepared_source_hash = (
                            handoff.root_sha256_hex(source_path)
                            if handoff is not None
                            else sha256(source_path.read_bytes()).hexdigest()
                        )
                    except (OSError, ValueError) as exc:
                        raise CanonicalApplicationAdmissionError("CANONICAL_PREPARED_SOURCE_UNAVAILABLE") from exc
                if self._task_journal is not None:
                    self._task_journal.mark_run_admitted(host_epoch=self._task_host_epoch, run_id=run_id,
                        execution_mode=request.normalized_mode(), source_blueprint_path=str(source_path),
                        admitted_at_ms=int(time.time() * 1000), may_have_real_input=request.normalized_mode() in {
                            APPLICATION_MODE_APPROVED_REAL_INPUT, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP},
                        task_id=request.task_id or str(source_path), goal_ref=request.goal_ref,
                        goal_revision=request.goal_revision, task_source=request.task_source)
                self._active[run_id] = _ReservedApplicationRun(
                    ticket=ticket,
                    control=control,
                    view_store=view_store,
                    reserved_at_monotonic=now,
                    reservation_deadline_monotonic=(
                        now + float(self._reservation_timeout_ms) / 1000.0
                    ),
                    process_admission_lease=process_lease,
                    prepared_source_hash=prepared_source_hash,
                    compile_handoff=handoff,
                )
                process_lease = None
            return ticket
        finally:
            if process_lease is not None:
                process_lease.release()

    def execute(
        self,
        ticket: CanonicalApplicationRunTicket,
        *,
        view_model_callback: ViewModelSink | None = None,
        runtime_event_callback: RuntimeEventSink | None = None,
        detailed_view_projection: bool = False,
        services: RuntimeServiceBundle | None = None,
        execution_evidence_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> CanonicalApplicationRunOutcome:
        with self._lock:
            self._expire_abandoned_reservations_locked()
            active = self._active.get(str(ticket.run_id or ""))
            if active is None:
                raise ValueError(f"canonical application ticket is not active: {ticket.run_id}")
            if active.ticket.reservation_token != ticket.reservation_token:
                raise ValueError("canonical application reservation token mismatch")
            if active.execution_state != "reserved":
                raise ValueError(f"canonical application ticket already executed: {ticket.run_id}")
            active.execution_state = "executing"

        observer = _LatestViewObserver(active.view_store, view_model_callback)
        player1_activity = None
        player1_diagnostics: dict[str, Any] = {}
        product_outcome = None
        try:
            supplied_services = services or RuntimeServiceBundle()
            if not isinstance(supplied_services, RuntimeServiceBundle):
                raise TypeError("APPLICATION_RUNTIME_SERVICES_INVALID")
            ownership = supplied_services.physical_hid_input_ownership
            if ownership is not None and ownership is not self._physical_hid_input_ownership:
                raise ValueError("APPLICATION_PHYSICAL_HID_OWNERSHIP_CONFLICT")
            application_services = self._build_application_services(ticket.request)
            defaults = RuntimeServiceBundle()
            application_updates = {
                item.name: getattr(application_services, item.name)
                for item in fields(RuntimeServiceBundle)
                if getattr(application_services, item.name) != getattr(defaults, item.name)
                and (getattr(supplied_services, item.name) is None or item.name == "dry_run_input_requested")
            }
            # Host dependencies may be supplied by any product surface. Permission,
            # body ownership and terminal observers remain application-owned.
            application_updates.update(
                execution_evidence_sink=self._record_task_evidence if self._task_journal is not None else execution_evidence_sink,
                external_input_authorization=application_services.external_input_authorization,
                atomic_input_authorization=None,
                supervised_desktop_authorization=None,
                compiled_actuation_service_materializer=None,
                physical_hid_input_ownership=self._physical_hid_input_ownership,
            )
            takeover_signal = application_updates.get(
                "supervised_desktop_human_takeover_requested",
                supplied_services.supervised_desktop_human_takeover_requested,
            )
            scoped_live = (
                ticket.request.execution_scope in {"DISPLAY", "DESKTOP"}
                and ticket.request.normalized_mode() == APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
            )
            takeover_enabled = (ticket.request.player1_activity_takeover_enabled
                                or ticket.request.player1_activity_takeover_required)
            if not takeover_enabled:
                # User-operated Workbench controls its Run only through explicit
                # commands. Physical activity is not an automatic takeover signal.
                takeover_signal = None
                application_updates["supervised_desktop_human_takeover_requested"] = None
            if (
                takeover_enabled
                and (self._player1_physical_activity_factory is not None or scoped_live
                     or ticket.request.player1_activity_takeover_required)
                and ticket.request.normalized_mode() in {
                    APPLICATION_MODE_APPROVED_REAL_INPUT,
                    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                }
                and takeover_signal is None
            ):
                if self._player1_physical_activity_factory is None:
                    from automation_studio.player1_physical_activity import Player1PhysicalActivityService
                activity_factory = self._player1_physical_activity_factory or Player1PhysicalActivityService
                player1_activity = activity_factory(
                    on_physical_activity=lambda kind: active.control.request_cancel(
                        "PLAYER1_PHYSICAL_INPUT_TAKEOVER:" + kind
                    ),
                )
                player1_activity.start()
                player1_activity.wait_for_idle_handoff(lambda seconds: active.control.sleep(seconds, detail="Player1 startup idle handoff"))
                takeover_signal = player1_activity.takeover_requested
                application_updates["supervised_desktop_human_takeover_requested"] = takeover_signal

            def application_dispatch_admission(_request, _moment):
                if takeover_signal is not None and takeover_signal():
                    reason = ("PLAYER1_ACTIVITY_" + player1_activity.snapshot().state
                              if player1_activity is not None else "PLAYER1_TAKEOVER_REQUESTED")
                    active.control.request_cancel(reason)
                    return {"ok": False, "admitted": False, "reason": reason}
                control = active.control.snapshot()
                if (control.get("cancel_requested") or control.get("stop_requested")
                        or control.get("terminal") or control.get("pause_requested")
                        or control.get("pause_input_release_pending")):
                    return {"ok": False, "admitted": False, "reason": "APPLICATION_INPUT_INTERRUPTED"}
                return {"ok": True, "admitted": True}
            product_request = self._product_request(ticket.request)
            capture_diagnostics_observer = None
            if self._capture_diagnostics_observer_factory is not None:
                capture_diagnostics_observer = self._capture_diagnostics_observer_factory(
                    str(ticket.run_id or "")
                )
            frame_data_plane_publisher = None
            if self._frame_data_plane_publisher_factory is not None:
                frame_data_plane_publisher = self._frame_data_plane_publisher_factory(
                    str(ticket.run_id or "")
                )
            scene_state_projection_observer = None
            if self._scene_state_projection_observer_factory is not None:
                scene_state_projection_observer = (
                    self._scene_state_projection_observer_factory(
                        str(ticket.run_id or "")
                    )
                )
            services = replace(
                replace(supplied_services, **application_updates),
                terminal_cleanup_observer=lambda receipt: self._observe_terminal_cleanup(
                    ticket.run_id, receipt
                ),
                terminal_release_retry_observer=lambda retry: self._retain_quarantine_release_retry(
                    ticket.run_id, retry
                ),
                capture_diagnostics_observer=capture_diagnostics_observer,
                capture_frame_data_plane_publisher=frame_data_plane_publisher,
                scene_state_projection_observer=scene_state_projection_observer,
                actuation_snapshot_observer=lambda provider: self._attach_actuation_snapshot(
                    ticket.run_id, provider
                ),
                window_target_lease_provider=self._window_target_lease_provider or supplied_services.window_target_lease_provider,
                window_target_lease_validator=self._window_target_lease_validator or supplied_services.window_target_lease_validator,
            )

            def materialize_compiled_services(
                compiled: CompiledBlueprintProduct,
                base_services: RuntimeServiceBundle,
            ) -> RuntimeServiceBundle:
                if (ticket.request.execution_scope is not None
                        and ticket.request.execution_scope != compiled.plan.settings.get("execution_scope", "WINDOW")):
                    raise ValueError("APPLICATION_EXECUTION_SCOPE_CHANGED_AFTER_RESERVATION")
                prepared = isinstance(ticket.request.execution_admission_check, _PreparedObservationAdmission)
                target_preparation_approved = (ticket.request.operator_confirmed_target_preparation
                    and ticket.request.normalized_mode() in {APPLICATION_MODE_APPROVED_TARGET_PREPARATION,
                                                              APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP})
                # Static service construction must not spend the final Before's
                # TTL. No capture producer or input permission is built here.
                effective = self._materialize_post_p_services(
                    compiled.project, run_id=ticket.run_id, base_services=base_services,
                    strategy_memory_commit_authorized=ticket.request.strategy_memory_commit_authorized,
                    training_enabled=ticket.request.training_enabled,
                    target_preparation_approved=target_preparation_approved,
                ) if prepared else base_services
                if ticket.request.execution_admission_check is not None:
                    with self._lock:
                        active.baseline_binding_open = prepared
                    try:
                        ticket.request.execution_admission_check()
                        if prepared:
                            active.control.watch_during_wait = ticket.request.execution_admission_check.watch_during_wait
                            active.control.watch_sample_observer = ticket.request.execution_admission_check.watch_sample_observer
                    finally:
                        with self._lock:
                            active.baseline_binding_open = False
                if ticket.request.input_dispatch_admission_check is not None:
                    from automation_studio.services.input_service import InputService
                    effective = replace(effective, input_service=(
                        effective.input_service or InputService(external_integration_host=effective.external_integration_host)
                    ).with_dispatch_validator(ticket.request.input_dispatch_admission_check))
                if ticket.request.desktop_handoff_window_check is not None:
                    prior_window_check = effective.desktop_handoff_window_check
                    request_window_check = ticket.request.desktop_handoff_window_check

                    def window_check(window):
                        return (prior_window_check(window) if prior_window_check else "") or request_window_check(window)

                    effective = replace(effective, desktop_handoff_window_check=window_check)
                if ticket.request.normalized_mode() in {
                    APPLICATION_MODE_APPROVED_REAL_INPUT,
                    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                }:
                    from automation_studio.services.input_service import InputService
                    effective = replace(effective, input_service=(
                        effective.input_service or InputService(external_integration_host=effective.external_integration_host)
                    ).with_dispatch_validator(application_dispatch_admission))
                effective = effective if prepared else self._materialize_post_p_services(
                    compiled.project,
                    run_id=ticket.run_id,
                    base_services=effective,
                    strategy_memory_commit_authorized=ticket.request.strategy_memory_commit_authorized,
                    training_enabled=ticket.request.training_enabled,
                    target_preparation_approved=target_preparation_approved,
                )
                if not takeover_enabled:
                    effective = replace(effective, supervised_desktop_human_takeover_requested=None)
                effective = self._apply_run_scoped_atomic_authorization(
                    ticket.request,
                    compiled=compiled,
                    run_id=ticket.run_id,
                    services=effective,
                )
                return self._apply_run_scoped_supervised_authorization(
                    ticket.request,
                    compiled=compiled,
                    run_id=ticket.run_id,
                    services=effective,
                )

            product_outcome = run_canonical_product(
                product_request,
                _handoff=active.compile_handoff,
                services=services,
                compiled_service_materializer=materialize_compiled_services,
                run_control=active.control,
                view_store=active.view_store,
                event_retention=max(1, int(ticket.request.event_retention or 1)),
                runtime_event_callback=runtime_event_callback,
                detailed_view_projection=bool(detailed_view_projection),
            )
            cleanup_receipt = deepcopy(active.cleanup_receipt)
            if product_outcome.product_run is not None and not cleanup_receipt:
                with self._lock:
                    self._quarantined = True
                    self._quarantine_run_id = ticket.run_id
                    self._quarantine_reason = "TERMINAL_CLEANUP_ATTESTATION_MISSING"
                    self._quarantine_cleanup_receipt = {"previous_host_pid": os.getpid()}
            result = product_outcome.result
            if result is not None:
                result.metadata = dict(getattr(result, "metadata", {}) or {})
                result.metadata.update(
                    {
                        "canonical_application_entry": CANONICAL_APPLICATION_RUN_CONTRACT,
                        "canonical_application_run_id": ticket.run_id,
                        "canonical_application_source_surface": str(
                            ticket.request.source_surface or "application"
                        ),
                        "canonical_application_execution_mode": ticket.request.normalized_mode(),
                        "canonical_application_direct_runner_fallback": False,
                        "canonical_application_mutable_runcontrol_exposed": False,
                        "canonical_product_run_receipt": product_outcome.receipt.to_dict(),
                        "product_run_viewmodel_revision": product_outcome.view_model.revision,
                        "product_run_viewmodel_lifecycle": product_outcome.view_model.lifecycle_state,
                        "product_run_trace_contract": product_outcome.view_model.run_trace.contract,
                        "product_run_trace_revision": product_outcome.view_model.run_trace.revision,
                        "product_run_trace_entry_count": len(product_outcome.view_model.run_trace.entries),
                        "product_run_terminal_classification": (
                            product_outcome.view_model.run_trace.terminal_explanation.classification
                        ),
                    }
                )
            learning_observation = self._behavior_learning_store.observe_terminal_receipt(
                product_outcome.receipt.source_blueprint_path,
                product_outcome.receipt,
                application_run_owner=self,
            )
            service_diagnostics = dict(product_outcome.service_diagnostics or {})
            if player1_activity is not None:
                service_diagnostics["player1_physical_activity"] = player1_diagnostics
            if cleanup_receipt and CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY not in service_diagnostics:
                service_diagnostics[CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY] = deepcopy(
                    cleanup_receipt
                )
            service_diagnostics["canonical_application_sequential_safety"] = (
                self.application_safety_snapshot()
            )
            learning_snapshot = self._behavior_learning_store.snapshot()
            reliability_snapshot = self._behavior_reliability_evaluator.snapshot()
            current_revision_assessment: dict[str, Any] = {}
            if learning_observation.evidence is not None:
                # Source integrity and revision assessment remain per receipt.
                try:
                    current_revision_assessment = self._behavior_reliability_evaluator.assess_revision(
                        learning_observation.evidence.behavior_revision_id,
                        current_catalog_revision=self._builtin_catalog_revision,
                        verify_source_integrity=True,
                    ).to_dict()
                except Exception as exc:
                    current_revision_assessment = {
                        "schema": "behavior_reliability_assessment_failure_v0_1",
                        "behavior_revision_id": learning_observation.evidence.behavior_revision_id,
                        "status": "NOT_READY",
                        "reasons": ["compatibility_check_failed"],
                        "detail": str(exc),
                        "promotion_eligible": False,
                        "promotion_performed": False,
                        "runner_write": False,
                    }
            service_diagnostics["behavior_learning_product"] = {
                "schema": "behavior_learning_product_diagnostics_v0_1",
                "host_owned": True,
                "revision": int(learning_snapshot.get("revision", 0) or 0),
                "evidence_count": int(learning_snapshot.get("evidence_count", 0) or 0),
                "verified_success_count": int(learning_snapshot.get("verified_success_count", 0) or 0),
                "verified_failure_count": int(learning_snapshot.get("verified_failure_count", 0) or 0),
                "learning_scope_count": int(learning_snapshot.get("learning_scope_count", 0) or 0),
                "behavior_revision_count": int(learning_snapshot.get("behavior_revision_count", 0) or 0),
                "repository": deepcopy(learning_snapshot.get("repository", {})),
                "last_observation": learning_observation.to_dict(),
                "reliability": reliability_snapshot,
                "current_revision_assessment": current_revision_assessment,
                "promotion_eligibility_evaluation": True,
                "terminal_evidence_only": True,
                "runner_write_enabled": False,
                "blueprint_mutation_enabled": False,
                "promotion_enabled": False,
                "promotion_performed": False,
                "reuse_enabled": False,
            }
            memory_snapshot = self._strategy_memory_store.snapshot()
            service_diagnostics["strategy_memory_product"] = {
                "schema": "strategy_memory_product_diagnostics_v0_1",
                "host_owned": True,
                "revision": int(memory_snapshot.get("revision", 0) or 0),
                "episode_count": int(memory_snapshot.get("episode_count", 0) or 0),
                "durable_repository": deepcopy(
                    memory_snapshot.get("durable_repository", {})
                    if isinstance(memory_snapshot.get("durable_repository"), dict)
                    else {}
                ),
                "candidate_hot_path_disk_reads": False,
                "runner_write_enabled": False,
                "blueprint_mutation_enabled": False,
            }
            if self._goal_model_provider_host is not None:
                provider_host_diagnostics = self._goal_model_provider_host.diagnostics()
                if (
                    int(provider_host_diagnostics.get("registered_provider_count", 0) or 0) > 0
                    or int(provider_host_diagnostics.get("started_count", 0) or 0) > 0
                    or bool(provider_host_diagnostics.get("registry_blocked", False))
                ):
                    service_diagnostics["bounded_goal_model_provider_host"] = deepcopy(
                        provider_host_diagnostics
                    )
            return CanonicalApplicationRunOutcome(
                schema=CANONICAL_APPLICATION_RUN_SCHEMA,
                contract=CANONICAL_APPLICATION_RUN_CONTRACT,
                request=ticket.request,
                run_id=ticket.run_id,
                receipt=product_outcome.receipt,
                result=result,
                view_model=product_outcome.view_model,
                runtime_events=product_outcome.runtime_events,
                service_diagnostics=service_diagnostics,
            )
        finally:
            if self._goal_model_provider_host is not None:
                try:
                    self._goal_model_provider_host.finalize_run(ticket.run_id)
                except Exception:
                    pass
            observer.close()
            try:
                if player1_activity is not None:
                    player1_activity.close()
                    player1_diagnostics.update(player1_activity.diagnostics())
            finally:
                with self._lock:
                    current = self._active.pop(ticket.run_id, None)
                    if current is not None:
                        before_runner = (not product_outcome.receipt.runner_started if product_outcome is not None
                            else current.actuation_snapshot_provider is None)
                        current.actuation_snapshot_provider = None
                        current.execution_state = "completed"
                        process_lease = current.process_admission_lease
                        current.process_admission_lease = None
                        if process_lease is not None:
                            process_lease.release()
                        self._retain_completed_locked(current)
                        if self._task_journal is not None:
                            cleanup = current.cleanup_receipt
                            self._finish_task_journal(ticket,
                                terminal_reason=(product_outcome.receipt.terminal_reason if product_outcome is not None
                                    else "APPLICATION_EXECUTION_EXCEPTION"),
                                cleanup_complete=bool(cleanup.get("cleanup_complete", before_runner)),
                                release_confirmed=bool(cleanup.get("terminal_input_release_confirmed", before_runner)),
                                receipt=product_outcome.receipt if product_outcome is not None else None,
                                execution_error=str(sys.exc_info()[1] or ""))

    def run(
        self,
        request: CanonicalApplicationRunRequest,
        *,
        view_model_callback: ViewModelSink | None = None,
        runtime_event_callback: RuntimeEventSink | None = None,
        detailed_view_projection: bool = False,
        services: RuntimeServiceBundle | None = None,
    ) -> CanonicalApplicationRunOutcome:
        return self.execute(
            self.reserve(request),
            view_model_callback=view_model_callback,
            runtime_event_callback=runtime_event_callback,
            detailed_view_projection=bool(detailed_view_projection),
            services=services,
        )

    def command(self, run_id: str, command: str, *, reason: str = "") -> CanonicalApplicationCommandResult:
        run_id = str(run_id or "").strip()
        command = str(command or "").strip().lower()
        if command not in APPLICATION_COMMANDS:
            raise ValueError(f"unsupported canonical application command: {command!r}")
        issued_at_ms = int(time.time() * 1000)
        with self._lock:
            self._expire_abandoned_reservations_locked()
            active = self._active.get(run_id)
            completed_store = self._completed.get(run_id)
        if active is None:
            snapshot = completed_store.snapshot() if completed_store is not None else None
            return CanonicalApplicationCommandResult(
                schema=CANONICAL_APPLICATION_COMMAND_SCHEMA,
                contract=CANONICAL_APPLICATION_COMMAND_CONTRACT,
                run_id=run_id,
                command=command,
                accepted=False,
                active=False,
                previous_state=(snapshot.lifecycle_state if snapshot is not None else ""),
                current_state=(snapshot.lifecycle_state if snapshot is not None else ""),
                reason=("run_terminal" if snapshot is not None and snapshot.terminal else "run_not_active"),
                issued_at_ms=issued_at_ms,
                view_revision=(snapshot.revision if snapshot is not None else -1),
                terminal=bool(snapshot.terminal) if snapshot is not None else False,
            )

        before = active.control.snapshot()
        if (bool(before.get("terminal", False)) or
                (before.get("stop_requested") and command in {COMMAND_PAUSE, COMMAND_RESUME})):
            snapshot = active.view_store.snapshot()
            return CanonicalApplicationCommandResult(
                schema=CANONICAL_APPLICATION_COMMAND_SCHEMA,
                contract=CANONICAL_APPLICATION_COMMAND_CONTRACT,
                run_id=run_id,
                command=command,
                accepted=False,
                active=True,
                previous_state=str(before.get("state", "") or ""),
                current_state=str(before.get("state", "") or ""),
                reason="run_terminal" if before.get("terminal") else "run_stopping",
                issued_at_ms=issued_at_ms,
                view_revision=snapshot.revision,
                terminal=bool(before.get("terminal")),
            )

        detail = str(reason or f"canonical application {command} requested")
        if command == COMMAND_PAUSE:
            active.control.request_pause(detail)
        elif command == COMMAND_RESUME:
            active.control.resume(detail)
        elif command == COMMAND_STOP:
            active.control.request_stop(detail)
            if self._goal_model_provider_host is not None:
                self._goal_model_provider_host.cancel_run(run_id, reason=detail)
        elif command == COMMAND_CANCEL:
            active.control.request_cancel(detail)
            if self._goal_model_provider_host is not None:
                self._goal_model_provider_host.cancel_run(run_id, reason=detail)
        after = active.control.snapshot()
        snapshot = active.view_store.snapshot()
        return CanonicalApplicationCommandResult(
            schema=CANONICAL_APPLICATION_COMMAND_SCHEMA,
            contract=CANONICAL_APPLICATION_COMMAND_CONTRACT,
            run_id=run_id,
            command=command,
            accepted=True,
            active=True,
            previous_state=str(before.get("state", "") or ""),
            current_state=str(after.get("state", "") or ""),
            reason=detail,
            issued_at_ms=issued_at_ms,
            view_revision=snapshot.revision,
            terminal=bool(after.get("terminal", False)),
        )

    def snapshot(self, run_id: str) -> ProductRunViewModel | None:
        run_id = str(run_id or "")
        with self._lock:
            self._expire_abandoned_reservations_locked()
            active = self._active.get(run_id)
            completed = self._completed.get(run_id)
        if active is not None:
            return active.view_store.snapshot(include_progress=True)
        if completed is not None:
            return completed.snapshot()
        return None

    def completed_run_summaries(self, limit: int = 30) -> list[dict[str, Any]]:
        """List recent terminal projections retained by this live owner."""
        from itertools import islice
        from automation_studio.product_run_viewmodel import thaw_value
        from automation_studio.run_reports import summarize_canonical_run_record

        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("limit must be an integer from 1 to 50")
        with self._lock:
            stores = tuple(islice(reversed(self._completed.values()), limit))
        rows = []
        for store in stores:
            view = store.snapshot()
            rows.append(summarize_canonical_run_record(
                {
                    "run_id": view.run_id,
                    "project_name": view.project_name,
                    "source_blueprint_path": view.source_blueprint_path,
                    "terminal_reason": view.terminal_reason,
                    **(thaw_value(view.receipt_summary) or {}),
                },
                thaw_value(view.result_summary) or {},
                finished_at=view.terminal_at, lifecycle_state=view.lifecycle_state,
            ))
        return rows

    def revalidate_terminal_evidence(self, run_id: str, *, expected_receipt: Any = None) -> dict[str, Any]:
        """Read the existing exact terminal-once record for learning consumers.

        No recovery from caller booleans, hashes or process-local callbacks is
        possible when this owner's record is absent (including after restart).
        """
        from automation_studio.product_run_viewmodel import freeze_value, thaw_value

        snapshot = self.snapshot(run_id)
        if snapshot is None or not snapshot.terminal or snapshot.run_id != run_id:
            raise ValueError("LEARNING_EXACT_CANONICAL_TERMINAL_REQUIRED")
        receipt = thaw_value(snapshot.receipt_summary)
        if not isinstance(receipt, dict) or receipt.get("run_id") != run_id:
            raise ValueError("LEARNING_CANONICAL_RECEIPT_REQUIRED")
        if expected_receipt is not None:
            expected = expected_receipt.to_dict() if hasattr(expected_receipt, "to_dict") else expected_receipt
            if thaw_value(freeze_value(expected)) != receipt:
                raise ValueError("LEARNING_CANONICAL_RECEIPT_MISMATCH")
            # Frozen ViewModel tuples encode empty objects and arrays alike.
            # Preserve the caller's JSON shape only after exact owner equality.
            receipt = expected
        return deepcopy(receipt)

    def active_run_ids(self) -> tuple[str, ...]:
        with self._lock:
            self._expire_abandoned_reservations_locked()
            return tuple(sorted(self._active))

    @observe_background_work("execution_prepare.application.baseline_pin")
    def _pin_verification_baseline(self, run_id: str, scene: Mapping[str, Any]) -> None:
        with self._lock:
            run = self._active.get(run_id)
            if run is None or run.execution_state != "reserved":
                raise ValueError("CAUSAL_BASELINE_ADMISSION_REQUIRED")
            run.view_store._pin_verification_baseline(scene)

    def _pin_prepared_verification_baseline(self, ticket: CanonicalApplicationRunTicket,
                                            scene: Mapping[str, Any]) -> None:
        """Bind once, only inside this reservation's pre-Runner admission."""
        with self._lock:
            self._assert_prepared_baseline_current(ticket)
            run = self._active.get(ticket.run_id)
            # ViewStore rejects every second pin, including the same evidence.
            run.view_store._pin_verification_baseline(scene)

    def _assert_prepared_baseline_current(self, ticket: CanonicalApplicationRunTicket) -> None:
        with self._lock:
            run = self._active.get(ticket.run_id)
            if (run is None or run.ticket.reservation_token != ticket.reservation_token
                    or run.execution_state != "executing" or not run.baseline_binding_open):
                raise ValueError("CAUSAL_BASELINE_ADMISSION_REQUIRED")
            control = run.control.snapshot()
            if control.get("terminal") or control.get("stop_requested") or control.get("cancel_requested"):
                raise ValueError("CAUSAL_BASELINE_RUN_CANCELLED")
            if not run.prepared_source_hash or sha256(Path(ticket.source_blueprint_path).read_bytes()).hexdigest() != run.prepared_source_hash:
                raise ValueError("CANONICAL_PREPARED_SOURCE_CHANGED")

    @staticmethod
    def _postcondition_identity(evidence: Mapping[str, Any]) -> dict[str, Any]:
        # GT5 adapts vocabulary/refs only. These producer facts must stay exact.
        return {key: deepcopy(evidence.get(key)) for key in
            ("source_run_id", "verification_contract", "observed", "fresh_observation",
             "causal_verification", "scene_state", "observation_identity", "samples")}

    def _retain_postcondition_evidence(self, run_id: str, baseline: Mapping[str, Any],
        evidence: Mapping[str, Any]) -> None:
        with self._lock:
            store = self._completed.get(run_id)
            if store is None or evidence.get("source_run_id") != run_id:
                raise ValueError("LEARNING_EXACT_CANONICAL_TERMINAL_REQUIRED")
            store._retain_postcondition_evidence(baseline, self._postcondition_identity(evidence))

    def revalidate_postcondition_evidence(self, run_id: str, *, expected_verification: Mapping[str, Any]) -> dict[str, Any]:
        """Read producer evidence retained in the same canonical run record.

        Hashes establish integrity, never observation authority. Restart/eviction
        cannot reconstruct a producer receipt from a caller's dictionary.
        """
        with self._lock:
            self.revalidate_terminal_evidence(run_id)
            store = self._completed.get(run_id)
            if store is None or expected_verification.get("source_run_id") != run_id:
                raise ValueError("CAUSAL_VERIFICATION_PRODUCER_RECEIPT_REQUIRED")
            store.revalidate_postcondition_evidence(self._postcondition_identity(expected_verification))
            return deepcopy(dict(expected_verification))

    @staticmethod
    def _product_request(request: CanonicalApplicationRunRequest) -> CanonicalProductRunRequest:
        mode = request.normalized_mode()
        if mode == APPLICATION_MODE_LIVE_AUTO:
            raise ValueError("LIVE_EXECUTION_MODE_UNRESOLVED: live_auto must resolve before product request")
        real_input = mode in {
            APPLICATION_MODE_APPROVED_REAL_INPUT,
            APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        }
        readonly_live_perception = mode == APPLICATION_MODE_READONLY_LIVE_PERCEPTION
        supervised_broad_desktop = mode == APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
        approved_target_preparation = mode == APPLICATION_MODE_APPROVED_TARGET_PREPARATION
        if request.max_steps is None:
            raise ValueError(
                "APPLICATION_MAX_STEPS_UNRESOLVED: Saved Blueprint execution bounds must resolve before product request"
            )
        execution_settings = {
            "real_input": bool(real_input),
            # ``dry_run`` remains the input-dispatch mode bit. Read-only live
            # perception may consume real Capture evidence while mouse/keyboard
            # dispatch stays dry-run.
            "dry_run": not bool(real_input),
            "supervised_broad_desktop": bool(supervised_broad_desktop),
            "approved_target_preparation": bool(approved_target_preparation),
        }
        if readonly_live_perception:
            execution_settings["real_perception"] = True
        return CanonicalProductRunRequest(
            project_path=request.project_path,
            max_steps=int(request.max_steps),
            run_timeout_ms=request.run_timeout_ms,
            execution_settings=execution_settings,
            self_check=bool(request.self_check),
            skip_wait=bool(request.skip_wait),
            requested_run_id=str(request.requested_run_id or ""),
            expected_source_sha256=request.expected_source_sha256,
            expected_dependency_closure=request.expected_dependency_closure,
            resumed_from_run_id=request.resumed_from_run_id,
        )

    @staticmethod
    def _apply_run_scoped_atomic_authorization(
        request: CanonicalApplicationRunRequest,
        *,
        compiled: CompiledBlueprintProduct,
        run_id: str,
        services: RuntimeServiceBundle,
    ) -> RuntimeServiceBundle:
        """Admit one exact normal atomic keypress for an explicitly approved run.

        This compatibility product exists so a normal user-authored Blueprint with
        one ``input.key_press`` does not silently degrade to dry-run when the
        application surface explicitly requested approved real input.  It never
        supplies target identity: the atomic product must still consume the current
        Product Window Target lease.  Blueprints carrying formal bounded/supervised
        input policy resources continue through those richer products instead.
        """

        if request.normalized_mode() != APPLICATION_MODE_APPROVED_REAL_INPUT:
            return services
        if not bool(request.operator_confirmed_real_input):
            return services
        if services.atomic_input_authorization is not None or services.external_input_authorization is not None:
            return services

        source_path = Path(request.project_path).resolve()
        admission = request.execution_admission_check
        source = admission.atomic_source if isinstance(admission, _PreparedObservationAdmission) else None
        def load_resources():
            return _effective_saved_blueprint_resources(compiled.project, source_path)

        resources = source.resources(source_path, load_resources) if source is not None else load_resources()
        if any(str(resource.resource_type or "") in {INPUT_EXECUTION_POLICY_RESOURCE_TYPE, "supervised_desktop_io_policy"} for resource in resources):
            return services

        from automation_studio.atomic_input_product import build_atomic_input_authorization_for_plan

        # Issue the run-scoped authorization in the same monotonic clock
        # domain that the AtomicInputProduct will later use for validation.
        # Hosts/tests may inject input_now_ms for deterministic execution; using
        # process-global time.monotonic() here while validating against an
        # injected clock can make a freshly-issued authorization appear
        # "not yet active" before any backend dispatch occurs.
        now_ms_provider = services.input_now_ms
        try:
            issued_at_ms = int(
                now_ms_provider()
                if callable(now_ms_provider)
                else time.monotonic() * 1000
            )
        except Exception:
            issued_at_ms = int(time.monotonic() * 1000)

        authorization = build_atomic_input_authorization_for_plan(
            compiled.plan,
            run_id=str(run_id or ""),
            operator_confirmed=True,
            now_ms=issued_at_ms,
            real_input_requested=True,
        )
        if authorization is None:
            return services
        return replace(services, atomic_input_authorization=authorization)

    @staticmethod
    def _apply_run_scoped_supervised_authorization(
        request: CanonicalApplicationRunRequest,
        *,
        compiled: Any,
        run_id: str,
        services: RuntimeServiceBundle,
    ) -> RuntimeServiceBundle:
        if request.normalized_mode() != APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP:
            return services
        if services.supervised_desktop_authorization is not None:
            return services

        authorization = None
        if bool(request.operator_confirmed_real_input):
            try:
                from automation_studio.supervised_desktop_io import (
                    SupervisedDesktopIOAuthorization,
                    inspect_bound_supervised_policy,
                )

                binding = inspect_bound_supervised_policy(compiled.plan)
                if binding is not None:
                    policy, _authority = binding
                    now_ms_provider = services.input_now_ms
                    try:
                        now_ms = int(
                            now_ms_provider()
                            if callable(now_ms_provider)
                            else time.time() * 1000
                        )
                    except Exception:
                        now_ms = int(time.time() * 1000)
                    authorization = SupervisedDesktopIOAuthorization(
                        authorization_id=f"supervised_app_auth_{uuid.uuid4().hex[:16]}",
                        policy_id=policy.policy_id,
                        run_id=str(run_id or ""),
                        operator_confirmed=True,
                        emergency_stop_armed=bool(request.emergency_stop_armed),
                        human_takeover_priority=bool(request.human_takeover_priority),
                        allowed_actions=tuple(policy.allowed_actions),
                        max_actions=int(policy.max_actions),
                        issued_at_ms=now_ms - 1,
                        expires_at_ms=now_ms + max(30_000, int(policy.max_total_duration_ms) + 10_000),
                        max_total_duration_ms=int(policy.max_total_duration_ms),
                        max_actions_per_second=int(policy.max_actions_per_second),
                        max_action_burst=int(policy.max_action_burst),
                    )
            except Exception:
                authorization = None
        return replace(services, supervised_desktop_authorization=authorization)

    def _materialize_post_p_services(
        self,
        project: Any,
        *,
        run_id: str,
        base_services: RuntimeServiceBundle,
        strategy_memory_commit_authorized: bool = True,
        training_enabled: bool | None = None,
        target_preparation_approved: bool = False,
    ) -> RuntimeServiceBundle:
        from automation_studio.canonical_post_p_services import build_canonical_post_p_services
        from automation_studio.services.window_service import WindowService

        window_service = (
            base_services.capture_window_service
            or base_services.input_window_service
            or WindowService()
        )
        post = build_canonical_post_p_services(
            project=project,
            run_id=str(run_id or ""),
            window_service=window_service,
            strategy_memory=self._strategy_memory_store,
            environment_provider=self._post_p_environment_provider,
            constrained_provider_resolver=self._constrained_goal_provider_resolver,
            approved_application_ids=self._approved_application_ids,
            operator_armed=self._operator_armed and target_preparation_approved,
            prepare_environment=self._prepare_environment,
            strategy_memory_commit_authorized=strategy_memory_commit_authorized,
            training_enabled=training_enabled,
        )
        updates: dict[str, Any] = {}
        for item in fields(RuntimeServiceBundle):
            name = item.name
            existing = getattr(base_services, name)
            candidate = getattr(post, name)
            if existing is None and candidate is not None:
                updates[name] = candidate
        if base_services.capture_window_service is None:
            updates["capture_window_service"] = window_service
        if base_services.input_window_service is None:
            updates["input_window_service"] = window_service
        return replace(base_services, **updates) if updates else base_services

    @staticmethod
    @observe_background_work("execution_prepare.application.build_services")
    def _build_application_services(request: CanonicalApplicationRunRequest) -> RuntimeServiceBundle:
        mode = request.normalized_mode()
        if mode == APPLICATION_MODE_LIVE_AUTO:
            raise ValueError("LIVE_EXECUTION_MODE_UNRESOLVED: live_auto must resolve before service materialization")
        if mode in {
            APPLICATION_MODE_DRY_RUN,
            APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
        }:
            # The product host binds the existing simulation backend only when
            # needed. This grants no physical input or window-control authority;
            # read-only live perception may still attach real Capture resources.
            return RuntimeServiceBundle(dry_run_input_requested=True)

        # Product authorization is derived inside the application facade from
        # the saved InputExecutionPolicy. Qt supplies only the operator's
        # explicit approval; it never constructs InputService, WindowService,
        # Provider, executor or mutable RunControl objects.
        authorization: ExternalBoundedInputAuthorization | None = None
        if mode == APPLICATION_MODE_APPROVED_REAL_INPUT and bool(request.operator_confirmed_real_input):
            try:
                source_path = Path(request.project_path).resolve()
                project = load_blueprint_v2(source_path)
                policy_resources = [
                    resource
                    for resource in _effective_saved_blueprint_resources(project, source_path)
                    if str(resource.resource_type or "") == INPUT_EXECUTION_POLICY_RESOURCE_TYPE
                ]
                if len(policy_resources) == 1:
                    policy = InputExecutionPolicy.from_dict(dict(policy_resources[0].value or {}))
                    now_ms = int(time.monotonic() * 1000)
                    authorization = ExternalBoundedInputAuthorization(
                        authorization_id=f"app_auth_{uuid.uuid4().hex[:16]}",
                        policy_id=policy.policy_id,
                        window_binding_id=policy.window_binding_id,
                        target_role=policy.target_role,
                        operator_confirmed=True,
                        allowed_actions=tuple(policy.allowed_actions),
                        max_dispatches=int(policy.max_dispatches),
                        issued_at_ms=now_ms,
                        expires_at_ms=now_ms + max(30_000, int(policy.max_total_duration_ms) + 10_000),
                    )
            except Exception:
                # Leave authorization absent. The generic product materializer
                # will produce the canonical structured pre-Runner failure;
                # there is never a direct-input fallback.
                authorization = None

        from automation_studio.services.window_service import WindowService

        window_service = WindowService()
        return RuntimeServiceBundle(
            capture_window_service=window_service,
            input_window_service=window_service,
            external_input_authorization=authorization,
        )


_DEFAULT_APPLICATION_RUN_SERVICE: CanonicalApplicationRunService | None = None
_DEFAULT_APPLICATION_RUN_SERVICE_LOCK = threading.Lock()


def _create_default_application_run_service() -> CanonicalApplicationRunService:
    from automation_studio.player1_physical_activity import Player1PhysicalActivityService
    # Durable repositories are intentionally resolved only at the explicit
    # composition boundary. Importing this module must remain filesystem- and
    # lock-free so read-only tooling/test collection can safely inspect it.
    from automation_studio.strategy_memory_repository import (
        create_default_durable_strategy_repository,
    )
    from automation_studio.behavior_learning_repository import (
        create_default_durable_behavior_learning_repository,
    )
    from automation_studio.goal_model_provider_host import (
        create_default_bounded_goal_model_provider_host,
    )

    window_target_lease_provider = None
    window_target_lease_validator = None
    try:
        from automation_studio.resident_local_control import (
            CONTROL_HEALTH,
            CONTROL_WINDOW_TARGET_RESOLVE_LEASE,
            CONTROL_WINDOW_TARGET_VALIDATE_LEASE,
            ResidentLocalControlClient,
        )
        from automation_studio.resident_product_process import default_resident_state_dir
        from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
        from automation_studio.services.window_service import RectInfo, WindowInfo

        client = ResidentLocalControlClient(default_resident_state_dir())

        def _resident_readiness_probe():
            response = client.request(CONTROL_HEALTH, {})
            if not bool(response.get("ok", False)):
                return {
                    "ready": False,
                    "reason": str(response.get("reason", "") or "Resident health rejected"),
                }
            result = dict(response.get("result", {}) or {})
            host = dict(result.get("host", {}) or {})
            safety = dict(host.get("canonical_safety", {}) or {})
            if str(host.get("state", "") or "") == "QUARANTINED" or bool(
                safety.get("quarantined", False)
            ):
                return {
                    "ready": False,
                    "quarantined": True,
                    "reason": (
                        "RESIDENT_SAFETY_QUARANTINED:"
                        + str(safety.get("reason", "") or "HOST_QUARANTINED")
                    ),
                }
            return {
                "ready": True,
                "process_id": int(result.get("process_id", 0) or 0),
                "detail": "Resident local control health is reachable",
            }

        def _resident_request(operation: str, payload: Mapping[str, Any]):
            try:
                return client.request(operation, payload)
            except CanonicalApplicationAdmissionError:
                raise
            except Exception as exc:
                raise CanonicalApplicationAdmissionError(
                    APPLICATION_RESIDENT_UNAVAILABLE,
                    f"Resident control became unavailable during live product materialization: "
                    f"{type(exc).__name__}: {exc}",
                ) from exc

        def _remote_resolve(role: str):
            response = _resident_request(
                CONTROL_WINDOW_TARGET_RESOLVE_LEASE,
                {"role": str(role or "")},
            )
            if not bool(response.get("ok", False)):
                raise RuntimeError(f"RESIDENT_WINDOW_TARGET_RESOLVE_REJECTED:{response.get('reason', '')}")
            result = dict(response.get("result", {}) or {})
            return ResolvedRuntimeWindowLease.from_dict(dict(result.get("lease", {}) or {}))

        def _remote_validate(lease):
            response = _resident_request(
                CONTROL_WINDOW_TARGET_VALIDATE_LEASE,
                {"lease": lease.__dict__},
            )
            if not bool(response.get("ok", False)):
                raise RuntimeError(f"RESIDENT_WINDOW_TARGET_VALIDATE_REJECTED:{response.get('reason', '')}")
            result = dict(response.get("result", {}) or {})
            info = dict(result.get("window", {}) or {})
            def _rect(value):
                data = dict(value or {})
                return RectInfo(int(data.get("left", 0)), int(data.get("top", 0)), int(data.get("right", 0)), int(data.get("bottom", 0)))
            return WindowInfo(
                hwnd=int(info.get("hwnd", 0) or 0),
                title=str(info.get("title", "") or ""),
                rect=_rect(info.get("rect", {})),
                client_rect=_rect(info.get("client_rect", {})) if info.get("client_rect") else None,
                class_name=str(info.get("class_name", "") or ""),
                dpi=int(info.get("dpi", 96) or 96),
                process_id=int(info.get("process_id", 0) or 0),
                process_executable=str(info.get("process_executable", "") or ""),
            )

        # Resolve lazily at actual materialization time; merely constructing the
        # Studio service does not require Resident to be running.
        window_target_lease_provider = _remote_resolve
        window_target_lease_validator = _remote_validate
    except Exception:
        # If the optional Resident client composition is unavailable, keep the
        # target callbacks absent so real-input materialization fails closed.
        window_target_lease_provider = None
        window_target_lease_validator = None

    process_admission = ProductRunProcessAdmission()
    from automation_studio.approved_target_preparation import (
        WINDOWS_COMPUTER_USE_APPLICATIONS, prepare_windows_computer_use_application,
    )

    return CanonicalApplicationRunService(
        journal_path=process_admission.path.parent / "qt_run_journal.json",
        strategy_memory_repository=create_default_durable_strategy_repository(),
        behavior_learning_repository=create_default_durable_behavior_learning_repository(),
        goal_model_provider_host=create_default_bounded_goal_model_provider_host(),
        player1_physical_activity_factory=Player1PhysicalActivityService,
        window_target_lease_provider=window_target_lease_provider,
        window_target_lease_validator=window_target_lease_validator,
        process_admission=process_admission,
        approved_application_ids=WINDOWS_COMPUTER_USE_APPLICATIONS,
        operator_armed=True,
        prepare_environment=prepare_windows_computer_use_application,
        resident_readiness_probe=(
            _resident_readiness_probe
            if window_target_lease_provider is not None
            else None
        ),
    )


def get_canonical_application_run_service() -> CanonicalApplicationRunService:
    global _DEFAULT_APPLICATION_RUN_SERVICE
    service = _DEFAULT_APPLICATION_RUN_SERVICE
    if service is not None:
        return service
    with _DEFAULT_APPLICATION_RUN_SERVICE_LOCK:
        service = _DEFAULT_APPLICATION_RUN_SERVICE
        if service is None:
            service = _create_default_application_run_service()
            _DEFAULT_APPLICATION_RUN_SERVICE = service
        return service


def close_canonical_application_run_service() -> None:
    if _DEFAULT_APPLICATION_RUN_SERVICE is not None:
        _DEFAULT_APPLICATION_RUN_SERVICE.close_task_journal()


def reserve_canonical_application_run(
    request: CanonicalApplicationRunRequest,
) -> CanonicalApplicationRunTicket:
    return get_canonical_application_run_service().reserve(request)


def execute_canonical_application_run(
    ticket: CanonicalApplicationRunTicket,
    *,
    view_model_callback: ViewModelSink | None = None,
) -> CanonicalApplicationRunOutcome:
    return get_canonical_application_run_service().execute(
        ticket,
        view_model_callback=view_model_callback,
    )


def run_canonical_application(
    request: CanonicalApplicationRunRequest,
    *,
    view_model_callback: ViewModelSink | None = None,
) -> CanonicalApplicationRunOutcome:
    return get_canonical_application_run_service().run(
        request,
        view_model_callback=view_model_callback,
    )


def request_canonical_application_command(
    run_id: str,
    command: str,
    *,
    reason: str = "",
) -> CanonicalApplicationCommandResult:
    return get_canonical_application_run_service().command(run_id, command, reason=reason)


__all__ = [
    "CANONICAL_APPLICATION_RUN_SCHEMA",
    "CANONICAL_APPLICATION_RUN_CONTRACT",
    "CANONICAL_APPLICATION_COMMAND_SCHEMA",
    "CANONICAL_APPLICATION_COMMAND_CONTRACT",
    "CANONICAL_APPLICATION_SAFETY_SCHEMA",
    "CANONICAL_APPLICATION_SAFETY_CONTRACT",
    "APPLICATION_RUN_BUSY",
    "APPLICATION_SAFETY_QUARANTINED",
    "APPLICATION_RESERVATION_EXPIRED",
    "APPLICATION_RESERVATION_ABORTED",
    "APPLICATION_RESIDENT_UNAVAILABLE",
    "APPLICATION_MODE_DRY_RUN",
    "APPLICATION_MODE_READONLY_LIVE_PERCEPTION",
    "APPLICATION_MODE_LIVE_AUTO",
    "APPLICATION_MODE_APPROVED_REAL_INPUT",
    "APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP",
    "APPLICATION_MODE_APPROVED_TARGET_PREPARATION",
    "COMMAND_PAUSE",
    "COMMAND_RESUME",
    "COMMAND_STOP",
    "COMMAND_CANCEL",
    "CanonicalApplicationAdmissionError",
    "CanonicalApplicationReservationAbortResult",
    "CanonicalApplicationRunRequest",
    "resolve_saved_blueprint_live_execution_request",
    "CanonicalApplicationRunTicket",
    "CanonicalApplicationCommandResult",
    "CanonicalApplicationRunOutcome",
    "CanonicalApplicationRunService",
    "get_canonical_application_run_service",
    "close_canonical_application_run_service",
    "reserve_canonical_application_run",
    "execute_canonical_application_run",
    "run_canonical_application",
    "request_canonical_application_command",
]
