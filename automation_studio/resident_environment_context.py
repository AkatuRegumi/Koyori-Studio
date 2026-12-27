from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

from dataclasses import dataclass, field
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
import time
import uuid
from functools import cached_property
from typing import Any, Callable, Mapping, Sequence

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.capture_activity_profile import classify_capture_activity
from automation_studio.read_only_perception_product import materialize_read_only_perception_product
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.semantic_observation_product_contract import inspect_semantic_observation_blueprint
from automation_studio.observation_layer_composition import compose_observation_authoring_layers
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease


_practice_capture = ContextVar("practice_capture", default=None)


class _PracticeObservationScope:
    """Session-scoped, lock-serialized idle ON_DEMAND observer retention."""

    __slots__ = ("_lock", "_sessions", "_closed")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[Any, tuple[Any, str, Any, dict[str, Any]]] = {}
        self._closed = False

    def pop_for(self, owner: Any) -> tuple[Any, str, Any, dict[str, Any]] | None:
        with self._lock:
            if self._closed:
                return None
            return self._sessions.pop(owner, None)

    def retain(self, owner: Any, entry: tuple[Any, str, Any, dict[str, Any]]) -> bool:
        with self._lock:
            if self._closed:
                return False
            self._sessions[owner] = entry
            return True

    def close(self) -> None:
        with self._lock:
            self._closed = True
            items = list(self._sessions.items())
            self._sessions.clear()
        for owner, (_, _, runtime, _) in items:
            owner._close_runtime(runtime, "practice_session_finished")


@contextmanager
def practice_observation_session():
    """Borrow an idle ON_DEMAND MSS observer for one bounded practice session."""
    scope = _PracticeObservationScope()
    token = _practice_capture.set(scope)
    try:
        yield scope
    finally:
        _practice_capture.reset(token)
        scope.close()


@contextmanager
def use_practice_observation_session(scope: _PracticeObservationScope | None):
    """Explicitly share an active practice observation scope across handoff threads."""
    if scope is None:
        yield
        return
    token = _practice_capture.set(scope)
    try:
        yield
    finally:
        _practice_capture.reset(token)


RESIDENT_ENVIRONMENT_CONTEXT_SCHEMA = "resident_environment_context_v0_1"
RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT = (
    "separate_readonly_observation_session_lifetime_never_reuses_run_scoped_capture_v0_1"
)
RESIDENT_OBSERVATION_RESULT_SCHEMA = "resident_observation_result_v0_1"


def resident_observation_binding(source_identity, configuration_revision, window_lineage):
    """Opaque references to this Owner's source/configuration/WindowTarget truth."""
    if not source_identity:
        return {}
    def ref(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    return {"source_identity_ref": ref(dict(source_identity)),
        "configuration_revision": int(configuration_revision),
        "window_identity_ref": ref(ResidentEnvironmentContext._window_target_lineage_identity(window_lineage))}
RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA = "resident_detached_visual_frame_v0_1"
RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT = (
    "detached_cpu_visual_frame_from_existing_resident_observation_session_"
    "no_second_capture_no_live_framelease_escape_no_runner_no_input_v0_1"
)

OBSERVATION_MODE_DISABLED = "DISABLED"
OBSERVATION_MODE_ON_DEMAND = "ON_DEMAND"
OBSERVATION_MODE_LOW_FREQUENCY = "LOW_FREQUENCY"
OBSERVATION_MODE_ACTIVE_TASK = "ACTIVE_TASK"
RESIDENT_OBSERVATION_MODES = {
    OBSERVATION_MODE_DISABLED,
    OBSERVATION_MODE_ON_DEMAND,
    OBSERVATION_MODE_LOW_FREQUENCY,
    OBSERVATION_MODE_ACTIVE_TASK,
}

OBSERVATION_OK = "OBSERVATION_OK"
OBSERVATION_DISABLED = "OBSERVATION_DISABLED"
OBSERVATION_DEFERRED_ACTIVE_TASK = "OBSERVATION_DEFERRED_ACTIVE_TASK"
OBSERVATION_SOURCE_REQUIRED = "OBSERVATION_SOURCE_REQUIRED"
OBSERVATION_CAPTURE_NOT_CONFIGURED = "OBSERVATION_CAPTURE_NOT_CONFIGURED"
OBSERVATION_SESSION_MATERIALIZATION_FAILED = "OBSERVATION_SESSION_MATERIALIZATION_FAILED"
OBSERVATION_CYCLE_FAILED = "OBSERVATION_CYCLE_FAILED"
OBSERVATION_GENERATION_MISMATCH = "OBSERVATION_GENERATION_MISMATCH"
OBSERVATION_CONTEXT_CLOSED = "OBSERVATION_CONTEXT_CLOSED"
OBSERVATION_RUNTIME_CONTINUITY_UNAVAILABLE = "OBSERVATION_RUNTIME_CONTINUITY_UNAVAILABLE"
OBSERVATION_LOW_FREQUENCY_RUNNING = "OBSERVATION_LOW_FREQUENCY_RUNNING"
OBSERVATION_FRESH_CYCLE_OK = "OBSERVATION_FRESH_CYCLE_OK"
OBSERVATION_SESSION_UNAVAILABLE = "OBSERVATION_SESSION_UNAVAILABLE"
OBSERVATION_SESSION_STOP_TIMEOUT = "OBSERVATION_SESSION_STOP_TIMEOUT"
OBSERVATION_MODE_INVALID = "OBSERVATION_MODE_INVALID"
OBSERVATION_SOURCE_IDENTITY_UNAVAILABLE = "OBSERVATION_SOURCE_IDENTITY_UNAVAILABLE"
OBSERVATION_SOURCE_REVISION_CHANGED_DURING_MATERIALIZATION = "OBSERVATION_SOURCE_REVISION_CHANGED_DURING_MATERIALIZATION"
OBSERVATION_SOURCE_IDENTITY_SCHEMA = "resident_observation_source_identity_v0_1"

VISUAL_FRAME_OK = "VISUAL_FRAME_OK"
VISUAL_FRAME_DISABLED = "VISUAL_FRAME_DISABLED"
VISUAL_FRAME_DEFERRED_ACTIVE_TASK = "VISUAL_FRAME_DEFERRED_ACTIVE_TASK"
VISUAL_FRAME_SESSION_UNAVAILABLE = "VISUAL_FRAME_SESSION_UNAVAILABLE"
VISUAL_FRAME_REFRESH_FAILED = "VISUAL_FRAME_REFRESH_FAILED"
VISUAL_FRAME_LEASE_UNAVAILABLE = "VISUAL_FRAME_LEASE_UNAVAILABLE"
VISUAL_FRAME_CPU_PAYLOAD_REQUIRED = "VISUAL_FRAME_CPU_PAYLOAD_REQUIRED"
VISUAL_FRAME_PIXEL_FORMAT_UNSUPPORTED = "VISUAL_FRAME_PIXEL_FORMAT_UNSUPPORTED"
VISUAL_FRAME_PAYLOAD_SIZE_MISMATCH = "VISUAL_FRAME_PAYLOAD_SIZE_MISMATCH"

DEFAULT_LOW_FREQUENCY_INTERVAL_MS = 1_000
MINIMUM_LOW_FREQUENCY_INTERVAL_MS = 250

ObservationSessionFactory = Callable[[Path, str], Any]
ThreadFactory = Callable[..., threading.Thread]
WindowTargetSnapshotProvider = Callable[[], Any]
VisualProjectionObserver = Callable[[Mapping[str, Any], str], Any]
VisualFramePublisherFactory = Callable[[str], Callable[[Any], Mapping[str, Any]] | None]


@dataclass(frozen=True)
class ResidentObservationResult:
    schema: str
    contract: str
    ok: bool
    reason: str
    configured_mode: str
    effective_mode: str
    observation_session_id: str
    source_blueprint_path: str
    observed_at_ms: int
    scene_state: Mapping[str, Any] = field(default_factory=dict)
    session_summary: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "reason": str(self.reason),
            "configured_mode": str(self.configured_mode),
            "effective_mode": str(self.effective_mode),
            "observation_session_id": str(self.observation_session_id),
            "source_blueprint_path": str(self.source_blueprint_path),
            "observed_at_ms": int(self.observed_at_ms),
            "scene_state": dict(self.scene_state or {}),
            "session_summary": dict(self.session_summary or {}),
        }


@dataclass(frozen=True)
class ResidentDetachedVisualFrame:
    schema: str
    contract: str
    ok: bool
    reason: str
    observation_session_id: str
    detached_at_ms: int
    frame_manifest: Mapping[str, Any] = field(default_factory=dict)
    payload: bytes = field(default=b"", repr=False, compare=False)
    second_capture_producer: bool = False
    framelease_escaped: bool = False
    direct_input_authority: bool = False
    runner_authority: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "reason": str(self.reason),
            "observation_session_id": str(self.observation_session_id),
            "detached_at_ms": int(self.detached_at_ms),
            "frame_manifest": dict(self.frame_manifest or {}),
            "payload_byte_size": len(self.payload),
            "payload_exposed_in_mapping": False,
            "second_capture_producer": False,
            "framelease_escaped": False,
            "direct_input_authority": False,
            "runner_authority": False,
        }


@dataclass(frozen=True)
class ResidentEnvironmentSnapshot:
    schema: str
    contract: str
    configured_mode: str
    effective_mode: str
    source_blueprint_path: str
    low_frequency_interval_ms: int
    active_task: bool
    observation_thread_alive: bool
    active_observation_session_id: str
    observation_generation: int
    observation_count: int
    last_observation: Mapping[str, Any] = field(default_factory=dict)
    current_capture_activity: Mapping[str, Any] = field(default_factory=dict)
    last_capture_activity: Mapping[str, Any] = field(default_factory=dict)
    window_target_lineage: Mapping[str, Any] = field(default_factory=dict)
    last_observation_lineage: Mapping[str, Any] = field(default_factory=dict)
    configured_source_identity: Mapping[str, Any] = field(default_factory=dict)
    active_session_source_identity: Mapping[str, Any] = field(default_factory=dict)
    last_observation_source_identity: Mapping[str, Any] = field(default_factory=dict)
    last_invalidation_reason: str = ""
    last_error: str = ""
    observation_layer_paths: tuple[str, ...] = ()
    closed: bool = False
    runtime_continuity_available: bool = True
    separate_observation_session_lifetime: bool = True
    reuses_previous_run_capture: bool = False
    reuses_previous_run_framebus: bool = False
    reuses_previous_run_framelease: bool = False
    direct_input_enabled: bool = False
    runner_enabled: bool = False
    runtime_resume_enabled: bool = False
    durable_live_capture_state: bool = False
    configuration_revision: int = 0
    last_observation_attempt: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "configured_mode": str(self.configured_mode),
            "effective_mode": str(self.effective_mode),
            "source_blueprint_path": str(self.source_blueprint_path),
            "low_frequency_interval_ms": int(self.low_frequency_interval_ms),
            "active_task": bool(self.active_task),
            "observation_thread_alive": bool(self.observation_thread_alive),
            "active_observation_session_id": str(self.active_observation_session_id),
            "observation_generation": int(self.observation_generation),
            "configuration_revision": int(self.configuration_revision),
            "observation_count": int(self.observation_count),
            "last_observation": dict(self.last_observation or {}),
            "last_observation_attempt": dict(self.last_observation_attempt or {}),
            "observation_binding": resident_observation_binding(self.configured_source_identity,
                self.configuration_revision, self.window_target_lineage),
            "current_capture_activity": dict(self.current_capture_activity or {}),
            "last_capture_activity": dict(self.last_capture_activity or {}),
            "window_target_lineage": dict(self.window_target_lineage or {}),
            "last_observation_lineage": dict(self.last_observation_lineage or {}),
            "configured_source_identity": dict(self.configured_source_identity or {}),
            "active_session_source_identity": dict(self.active_session_source_identity or {}),
            "last_observation_source_identity": dict(self.last_observation_source_identity or {}),
            "last_invalidation_reason": str(self.last_invalidation_reason),
            "last_error": str(self.last_error),
            "observation_layer_paths": list(self.observation_layer_paths),
            "closed": bool(self.closed),
            "runtime_continuity_available": bool(self.runtime_continuity_available),
            "separate_observation_session_lifetime": True,
            "reuses_previous_run_capture": False,
            "reuses_previous_run_framebus": False,
            "reuses_previous_run_framelease": False,
            "direct_input_enabled": False,
            "runner_enabled": False,
            "runtime_resume_enabled": False,
            "durable_live_capture_state": False,
        }


class ResidentEnvironmentContext:
    """Bounded, read-only observation lifetime for the long-lived Resident host.

    This is deliberately *not* a Runner or a second Runtime. It uses the normal
    Blueprint v2 validator/compiler facts only to materialize the existing
    capture/perception product boundary into a fresh observation session.
    Capture, FrameBus and FrameLease objects belong to that observation session
    and are destroyed before an executable task begins. A previous run's live
    capture state is never retained or adopted.
    """

    def __init__(
        self,
        *,
        session_factory: ObservationSessionFactory | None = None,
        capture_window_service: Any | None = None,
        windows_capture_module: Any | None = None,
        mss_capture_provider: Any | None = None,
        capture_provider_registry: Any | None = None,
        observer_registry: Any | None = None,
        window_target_lease_provider: Callable[[str], Any] | None = None,
        window_target_lease_validator: Callable[[Any], Any] | None = None,
        window_target_snapshot_provider: WindowTargetSnapshotProvider | None = None,
        visual_projection_observer: VisualProjectionObserver | None = None,
        visual_frame_publisher_factory: VisualFramePublisherFactory | None = None,
        thread_factory: ThreadFactory = threading.Thread,
        now_ms: Callable[[], int] | None = None,
        minimum_low_frequency_interval_ms: int = MINIMUM_LOW_FREQUENCY_INTERVAL_MS,
        worker_stop_timeout_s: float = 3.0,
    ) -> None:
        self._lock = threading.RLock()
        self._configuration_lock = threading.Lock()
        self._configuration_revision = 0
        # Serialize capture-session cycles and detached visual reads.  This is
        # separate from the state lock so a visual artifact request can never
        # race provider close or leak a live FrameLease across the Resident API.
        self._session_cycle_lock = threading.RLock()
        self._thread_factory = thread_factory
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._minimum_interval_ms = max(1, int(minimum_low_frequency_interval_ms))
        self._worker_stop_timeout_s = max(0.01, float(worker_stop_timeout_s))
        self._configured_mode = OBSERVATION_MODE_DISABLED
        self._effective_mode = OBSERVATION_MODE_DISABLED
        self._source_path: Path | None = None
        self._observation_layer_paths: tuple[Path, ...] = ()
        self._interval_ms = max(DEFAULT_LOW_FREQUENCY_INTERVAL_MS, self._minimum_interval_ms)
        self._active_task = False
        self._closed = False
        self._runtime_continuity_available = True
        self._worker: threading.Thread | None = None
        self._worker_stop: threading.Event | None = None
        self._session: Any | None = None
        self._continuous_visual_admission_provider: Callable[[], Mapping[str, Any]] | None = None
        self._last_closed_continuous_visual: dict[str, Any] = {}
        self._session_id = ""
        self._generation = 0
        self._observation_count = 0
        self._last_observation: dict[str, Any] = {}
        self._last_observation_attempt: dict[str, Any] = {}
        self._current_capture_activity: dict[str, Any] = {}
        self._last_capture_activity: dict[str, Any] = {}
        self._window_target_snapshot_provider = window_target_snapshot_provider
        self._window_target_lease_validator = window_target_lease_validator
        self._visual_projection_observer = visual_projection_observer
        self._visual_frame_publisher_factory = visual_frame_publisher_factory
        self._window_target_lineage: dict[str, Any] = {}
        self._last_observation_lineage: dict[str, Any] = {}
        self._configured_source_identity: dict[str, Any] = {}
        self._session_source_identity: dict[str, Any] = {}
        self._last_observation_source_identity: dict[str, Any] = {}
        self._last_invalidation_reason = ""
        self._last_error = ""
        self._window_target_lineage = self._read_window_target_lineage()

        self._prepared_observation = None
        if session_factory is None:
            def _factory(path, session_id, identity, layer_paths):
                project, plan = self._prepare_observation(path, identity, layer_paths)
                frame_data_plane_publisher = None
                publisher_factory = self._visual_frame_publisher_factory
                if callable(publisher_factory):
                    try:
                        frame_data_plane_publisher = publisher_factory(
                            str(session_id or "")
                        )
                    except Exception:
                        # Live visual transport is presentation-only and must
                        # never make Resident observation materialization fail.
                        frame_data_plane_publisher = None
                runtime = materialize_read_only_perception_product(
                    project,
                    plan,
                    source_blueprint_path=path,
                    run_id=f"resident_observation:{session_id}",
                    window_service=capture_window_service,
                    windows_capture_module=windows_capture_module,
                    mss_provider=mss_capture_provider,
                    observer_registry=observer_registry,
                    capture_provider_registry=capture_provider_registry,
                    frame_data_plane_publisher=frame_data_plane_publisher,
                    window_target_lease_provider=window_target_lease_provider,
                    window_target_lease_validator=window_target_lease_validator,
                )
                if runtime.capture_runtime is None:
                    runtime.close("resident_observation_capture_not_configured")
                    raise RuntimeError(OBSERVATION_CAPTURE_NOT_CONFIGURED)
                return runtime
            self._session_factory = _factory
        else:
            self._session_factory = lambda path, session_id, identity, layers: session_factory(path, session_id)

    @staticmethod
    def _normalize_mode(mode: str) -> str:
        value = str(mode or "").strip().upper()
        if value not in RESIDENT_OBSERVATION_MODES:
            raise ValueError(f"{OBSERVATION_MODE_INVALID}: {mode!r}")
        return value

    def _effective_mode_locked(self) -> str:
        if self._closed:
            return OBSERVATION_MODE_DISABLED
        if self._active_task:
            return OBSERVATION_MODE_ACTIVE_TASK
        if not self._runtime_continuity_available:
            return OBSERVATION_MODE_DISABLED
        return self._configured_mode

    @staticmethod
    def _capture_source_identity(
        path: Path,
        observation_layer_paths: Sequence[str | Path] = (),
    ) -> dict[str, Any]:
        resolved = path.expanduser().resolve(strict=False)
        try:
            payload = resolved.read_bytes()
            stat = resolved.stat()
            layers: list[dict[str, Any]] = []
            for raw in observation_layer_paths:
                layer_path = Path(raw).expanduser().resolve(strict=False)
                layer_payload = layer_path.read_bytes()
                layer_stat = layer_path.stat()
                layers.append(
                    {
                        "path": str(layer_path),
                        "sha256": "sha256:" + hashlib.sha256(layer_payload).hexdigest(),
                        "byte_size": len(layer_payload),
                        "mtime_ns": int(getattr(layer_stat, "st_mtime_ns", 0) or 0),
                    }
                )
        except Exception as exc:
            raise RuntimeError(
                f"{OBSERVATION_SOURCE_IDENTITY_UNAVAILABLE}:{type(exc).__name__}:{exc}"
            ) from exc
        layer_basis = "\n".join(
            f"{item['path']}|{item['sha256']}|{item['byte_size']}"
            for item in layers
        ).encode("utf-8")
        return {
            "schema": OBSERVATION_SOURCE_IDENTITY_SCHEMA,
            "source_blueprint_path": str(resolved),
            "sha256": "sha256:" + hashlib.sha256(payload).hexdigest(),
            "byte_size": len(payload),
            "mtime_ns": int(getattr(stat, "st_mtime_ns", 0) or 0),
            "observation_layers": layers,
            "observation_layer_stack_sha256": (
                "sha256:" + hashlib.sha256(layer_basis).hexdigest()
                if layers
                else ""
            ),
        }

    @staticmethod
    def _source_identity_equivalent(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return (
            str(left.get("schema", "") or "") == OBSERVATION_SOURCE_IDENTITY_SCHEMA
            and str(right.get("schema", "") or "") == OBSERVATION_SOURCE_IDENTITY_SCHEMA
            and str(left.get("source_blueprint_path", "") or "")
            == str(right.get("source_blueprint_path", "") or "")
            and str(left.get("sha256", "") or "") == str(right.get("sha256", "") or "")
            and int(left.get("byte_size", -1) or 0) == int(right.get("byte_size", -1) or 0)
            and str(left.get("observation_layer_stack_sha256", "") or "")
            == str(right.get("observation_layer_stack_sha256", "") or "")
            and list(left.get("observation_layers", []) or [])
            == list(right.get("observation_layers", []) or [])
        )

    def _current_source_identity(self) -> dict[str, Any]:
        with self._lock:
            path = self._source_path
            layer_paths = tuple(self._observation_layer_paths)
        if path is None:
            raise RuntimeError(OBSERVATION_SOURCE_REQUIRED)
        return self._capture_source_identity(path, layer_paths)

    def retain_observation_dependency_validator(self) -> Callable[[], None]:
        """Retain the existing runtime's read-only dependency proof across handoff.

        It can validate bytes/admission after teardown but cannot capture or infer.
        Capture/window continuity is still checked by the request's own owners.
        """
        with self._lock:
            runtime = self._session
            validator = getattr(runtime, "retain_dependency_validator", None)
            if runtime is None or not callable(validator):
                raise ValueError("OBSERVATION_DEPENDENCY_OWNER_UNAVAILABLE")
            return validator()

    def _sync_configured_source_identity(self) -> tuple[dict[str, Any], bool]:
        """Refresh the configured Saved Blueprint identity without claiming frame freshness.

        Exact source bytes are a separate freshness axis from provider/frame generation.
        Same-path edits therefore invalidate cached SceneState immediately; a persistent
        LOW_FREQUENCY session is rematerialized by the serialized session-cycle path
        before it may publish another fresh observation.
        """

        current = self._current_source_identity()
        with self._lock:
            previous = dict(self._configured_source_identity)
            if previous and self._source_identity_equivalent(previous, current):
                return current, False
            self._configured_source_identity = dict(current)
            if previous:
                self._invalidate_cached_observation_truth_locked(
                    "observation_source_revision_changed_same_path"
                )
            return current, bool(previous)

    def _close_active_low_frequency_session_locked(self, reason: str) -> None:
        """Close the currently published LOW_FREQUENCY session under cycle serialization."""

        with self._lock:
            runtime = self._session
        summary = self._close_runtime(runtime, reason)
        with self._lock:
            if self._session is runtime:
                self._session = None
                self._session_id = ""
                self._session_source_identity = {}
                self._current_capture_activity = {}
            if summary.get("resident_observation_close_error"):
                self._last_error = str(summary["resident_observation_close_error"])

    def _ensure_low_frequency_session_current_locked(
        self,
        *,
        allow_initial_materialization: bool,
    ) -> tuple[Any, str, dict[str, Any], bool]:
        """Return one session materialized from the exact current source revision.

        Caller must hold ``_session_cycle_lock``.  If the configured Saved Blueprint
        changed in place, the old runtime is closed *before* the replacement is
        materialized, so no second capture producer is introduced.
        """

        current_identity, configured_drift = self._sync_configured_source_identity()
        with self._lock:
            runtime = self._session
            session_id = self._session_id
            session_identity = dict(self._session_source_identity)

        if (
            runtime is not None
            and session_id
            and session_identity
            and self._source_identity_equivalent(session_identity, current_identity)
        ):
            return runtime, session_id, session_identity, configured_drift

        had_session = runtime is not None or bool(session_id)
        if not had_session and not allow_initial_materialization:
            raise RuntimeError(OBSERVATION_SESSION_UNAVAILABLE)
        if had_session:
            self._close_active_low_frequency_session_locked(
                "resident_observation_source_revision_changed"
            )
            with self._lock:
                self._invalidate_cached_observation_truth_locked(
                    "observation_session_source_revision_drift"
                )

        session_id, runtime, session_identity = self._new_session()
        capture_activity = self._runtime_capture_activity(
            runtime,
            resident_low_frequency=True,
        )
        with self._lock:
            self._session = runtime
            self._session_id = session_id
            self._session_source_identity = dict(session_identity)
            self._configured_source_identity = dict(session_identity)
            self._current_capture_activity = dict(capture_activity)
            self._last_capture_activity = dict(capture_activity)
            self._generation += 1
        return runtime, session_id, dict(session_identity), True

    @cached_property
    def _observation_registry(self):
        return default_registry()

    @observe_background_work("execution_prepare.observation.definition")
    def _prepare_observation(self, path, identity, layer_paths):
        cached = self._prepared_observation
        if cached and self._source_identity_equivalent(cached[0], identity):
            return cached[1], cached[2]
        project = load_blueprint_v2(path)
        if layer_paths:
            project, _ = compose_observation_authoring_layers(
                project, source_blueprint_path=path, layer_paths=layer_paths)
        plan = compile_blueprint_v2_to_runtime_plan(project, self._observation_registry, source_path=path)
        # Only self-contained observations. Never retain a session, frame,
        # target lease, external model or sub-blueprint across observations.
        if (not layer_paths and not project.subblueprints and not project.project_capability_imports
                and all(r.resource_type in ("capture_source", "observer_profile") for r in project.resources)
                and self._source_identity_equivalent(identity, self._capture_source_identity(path))):
            self._prepared_observation = (identity, project, plan)
        return project, plan

    @observe_background_work('resident_environment_context._new_session', counter='producer_create_calls')
    def _new_session(self) -> tuple[str, Any, dict[str, Any]]:
        with self._lock:
            path = self._source_path
            layer_paths = tuple(self._observation_layer_paths)
        if path is None:
            raise RuntimeError(OBSERVATION_SOURCE_REQUIRED)
        before = self._capture_source_identity(path, layer_paths)
        session_id = uuid.uuid4().hex
        runtime = self._session_factory(path, session_id, before, layer_paths)
        try:
            after = self._capture_source_identity(path, layer_paths)
        except Exception:
            self._close_runtime(runtime, "resident_observation_source_identity_unavailable_after_materialization")
            raise
        if not self._source_identity_equivalent(before, after):
            self._close_runtime(runtime, "resident_observation_source_revision_changed_during_materialization")
            raise RuntimeError(OBSERVATION_SOURCE_REVISION_CHANGED_DURING_MATERIALIZATION)
        return session_id, runtime, after

    @staticmethod
    def _runtime_summary_now(runtime: Any | None) -> dict[str, Any]:
        if runtime is None:
            return {}
        try:
            summary_fn = getattr(runtime, "summary", None)
            if callable(summary_fn):
                raw = summary_fn()
                if isinstance(raw, Mapping):
                    return dict(raw)
        except Exception as exc:
            return {"resident_observation_summary_error": f"{type(exc).__name__}: {exc}"}
        return {}

    @observe_background_work('resident_environment_context._close_runtime', counter='producer_close_calls')
    def _close_runtime(self, runtime: Any | None, reason: str) -> dict[str, Any]:
        if runtime is None:
            return {}
        close_error = ""
        try:
            close = getattr(runtime, "close", None)
            if callable(close):
                try:
                    close(reason)
                except TypeError:
                    close()
        except Exception as exc:
            close_error = f"{type(exc).__name__}: {exc}"
        summary: dict[str, Any] = {}
        try:
            summary_fn = getattr(runtime, "summary", None)
            if callable(summary_fn):
                raw = summary_fn()
                if isinstance(raw, Mapping):
                    summary = dict(raw)
        except Exception as exc:
            if not close_error:
                close_error = f"summary:{type(exc).__name__}: {exc}"
        if close_error:
            summary["resident_observation_close_error"] = close_error
        session = self._capture_session_for_runtime(runtime)
        snapshot_fn = getattr(session, "continuous_snapshot", None)
        if callable(snapshot_fn):
            try:
                terminal = snapshot_fn()
                if terminal.get("first_terminal_cause"):
                    with self._lock:
                        self._last_closed_continuous_visual = {"close_reason": reason,
                            "closed_at_monotonic": time.monotonic(), "capture": deepcopy(terminal)}
            except Exception as exc:
                summary["continuous_terminal_diagnostic_error"] = f"{type(exc).__name__}:{exc}"
        return summary

    @staticmethod
    def _runtime_capture_activity(
        runtime: Any,
        *,
        resident_low_frequency: bool,
    ) -> dict[str, Any]:
        materialization_fact = getattr(runtime, "materialization_fact", None)
        if callable(materialization_fact):
            try:
                fact = materialization_fact(
                    resident_low_frequency=bool(resident_low_frequency)
                )
            except TypeError:
                fact = materialization_fact()
            if isinstance(fact, Mapping):
                activity = fact.get("capture_activity")
                if isinstance(activity, Mapping):
                    payload = dict(activity)
                    if resident_low_frequency:
                        payload = classify_capture_activity(
                            binding=dict(fact.get("binding", {}) or {}),
                            transport=dict(fact.get("capture_transport", {}) or {}),
                            source=dict(fact.get("capture_source", {}) or {}),
                            resident_low_frequency=True,
                            runtime_materialized=True,
                        ).to_dict()
                    return payload
        return classify_capture_activity(
            binding={},
            transport={},
            source={},
            resident_low_frequency=bool(resident_low_frequency),
            runtime_materialized=runtime is not None,
        ).to_dict()

    @staticmethod
    def _snapshot_mapping(value: Any) -> dict[str, Any]:
        if isinstance(value, Mapping):
            return dict(value)
        to_dict = getattr(value, "to_dict", None)
        if callable(to_dict):
            mapped = to_dict()
            if isinstance(mapped, Mapping):
                return dict(mapped)
        return {}

    def _read_window_target_lineage(self) -> dict[str, Any]:
        provider = self._window_target_snapshot_provider
        if not callable(provider):
            return {}
        try:
            payload = self._snapshot_mapping(provider())
        except Exception as exc:
            return {
                "status": "WINDOW_TARGET_LINEAGE_UNAVAILABLE",
                "active_profile_id": "",
                "binding_generation": 0,
                "window_generation": 0,
                "runtime_lease_id": "",
                "runtime_hwnd": 0,
                "runtime_pid": 0,
                "error": f"{type(exc).__name__}: {exc}",
            }
        runtime_lease = dict(payload.get("runtime_lease", {}) or {})
        return {
            "status": str(payload.get("status", "") or ""),
            "active_profile_id": str(payload.get("active_profile_id", "") or ""),
            "binding_generation": int(payload.get("binding_generation", 0) or 0),
            "window_generation": int(payload.get("window_generation", 0) or 0),
            "runtime_lease_id": str(runtime_lease.get("lease_id", "") or ""),
            "runtime_hwnd": int(runtime_lease.get("runtime_hwnd", 0) or 0),
            "runtime_pid": int(runtime_lease.get("runtime_pid", 0) or 0),
            "last_rebind_reason": str(payload.get("last_rebind_reason", "") or ""),
        }

    @staticmethod
    def _window_target_lineage_identity(lineage: Mapping[str, Any]) -> tuple[Any, ...]:
        return (
            str(lineage.get("status", "") or ""),
            str(lineage.get("active_profile_id", "") or ""),
            int(lineage.get("binding_generation", 0) or 0),
            int(lineage.get("window_generation", 0) or 0),
            str(lineage.get("runtime_lease_id", "") or ""),
            int(lineage.get("runtime_hwnd", 0) or 0),
            int(lineage.get("runtime_pid", 0) or 0),
        )

    def _sync_window_target_lineage(self, reason: str = "window_target_generation_changed") -> bool:
        next_lineage = self._read_window_target_lineage()
        if not next_lineage and not callable(self._window_target_snapshot_provider):
            return False
        with self._lock:
            previous_identity = self._window_target_lineage_identity(self._window_target_lineage)
            next_identity = self._window_target_lineage_identity(next_lineage)
            self._window_target_lineage = dict(next_lineage)
            if next_identity == previous_identity:
                return False
            self._invalidate_cached_observation_truth_locked(reason)
            return True

    @staticmethod
    def _scene_frame_lineage(scene: Mapping[str, Any]) -> dict[str, Any]:
        perception = scene.get("perception") if isinstance(scene, Mapping) else None
        if not isinstance(perception, Mapping):
            return {}
        manifest = perception.get("frame_manifest")
        if not isinstance(manifest, Mapping):
            return {}
        metadata = manifest.get("metadata")
        metadata = dict(metadata) if isinstance(metadata, Mapping) else {}
        # Frame IDs are opaque correlation identities.  Some valid SceneState
        # providers use human-readable/string IDs (for example ``frame-1``),
        # so lineage projection must preserve the source identity rather than
        # imposing numeric ordering on it.  Freshness/order continues to come
        # from the explicit generation fields below.
        frame_id = manifest.get("frame_id", "")
        return {
            "frame_id": "" if frame_id is None else frame_id,
            "materialization_id": str(manifest.get("materialization_id", "") or ""),
            "source_generation": int(manifest.get("source_generation", 0) or 0),
            "backend_generation": int(manifest.get("backend_generation", 0) or 0),
            "device_generation": int(manifest.get("device_generation", 0) or 0),
            "window_generation": int(manifest.get("window_generation", 0) or 0),
            "product_window_target_profile_id": str(metadata.get("product_window_target_profile_id", "") or ""),
            "product_window_target_lease_id": str(metadata.get("product_window_target_lease_id", "") or ""),
            "product_binding_generation": int(metadata.get("product_binding_generation", 0) or 0),
            "product_window_generation": int(metadata.get("product_window_generation", 0) or 0),
        }

    def _runtime_observation_lineage(
        self,
        runtime: Any,
        scene: Mapping[str, Any],
        *,
        session_id: str,
        context_generation: int,
        source_identity: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        product_lease: dict[str, Any] = {}
        target_role = ""
        consumed = False
        fact_fn = getattr(runtime, "materialization_fact", None)
        if callable(fact_fn):
            fact = fact_fn()
            if isinstance(fact, Mapping):
                target_role = str(fact.get("product_window_target_role", "") or "")
                raw_lease = fact.get("product_window_target_lease")
                if isinstance(raw_lease, Mapping):
                    product_lease = dict(raw_lease)
                consumed = bool(fact.get("product_window_target_authority_consumed", False))
        with self._lock:
            source = str(self._source_path or "")
            active_identity = dict(self._session_source_identity)
            configured_identity = dict(self._configured_source_identity)
        identity = dict(source_identity or active_identity or configured_identity)
        return {
            "source_blueprint_path": source,
            "source_identity": identity,
            "observation_session_id": str(session_id or ""),
            "observation_context_generation": int(context_generation),
            "product_window_target_authority_consumed": consumed,
            "product_window_target_lease": product_lease,
            "product_window_target_role": target_role,
            "product_window_target_profile_id": str(product_lease.get("profile_id", "") or ""),
            "product_window_target_lease_id": str(product_lease.get("lease_id", "") or ""),
            "product_binding_generation": int(product_lease.get("binding_generation", 0) or 0),
            "product_window_generation": int(product_lease.get("window_generation", 0) or 0),
            "runtime_hwnd": int(product_lease.get("runtime_hwnd", 0) or 0),
            "runtime_pid": int(product_lease.get("runtime_pid", 0) or 0),
            "frame": self._scene_frame_lineage(scene),
        }

    def _record_observation_locked(
        self, scene: Mapping[str, Any], *, lineage: Mapping[str, Any]
    ) -> bool:
        payload = dict(lineage or {})
        if int(payload.get("observation_context_generation", -1)) != self._generation:
            raise RuntimeError(
                f"{OBSERVATION_GENERATION_MISMATCH}: observation context changed during the cycle"
            )
        # Capture's pre-grab check cannot admit a result after an in-flight rebind.
        # Reuse the same product authority at the observation commit boundary.
        if payload.get("product_window_target_authority_consumed"):
            try:
                validator = self._window_target_lease_validator
                if not callable(validator):
                    raise RuntimeError("product target lease validator is unavailable")
                lease = ResolvedRuntimeWindowLease.from_dict(
                    payload.get("product_window_target_lease", {})
                )
                validator(lease)
            except Exception as exc:
                self._sync_window_target_lineage()
                self._invalidate_cached_observation_truth_locked(
                    "observation_generation_mismatch"
                )
                raise RuntimeError(f"{OBSERVATION_GENERATION_MISMATCH}: {exc}") from exc
        perception = scene.get("perception", {})
        idle = perception.get("capture_idle") is True
        self._last_observation_attempt = {
            "capture_idle": idle, "reason": perception.get("capture_idle_reason", ""),
            "capture_health": dict(perception.get("capture_health", {})),
            "frame_id": perception.get("frame_manifest", {}).get("frame_id", ""),
            "observed_at_ms": scene.get("observed_at_ms"), "expires_at_ms": scene.get("expires_at_ms"),
        }
        if idle:
            # Keep the last real observation as history with its original lineage.
            # The fresh request still returns this cycle's empty idle SceneState.
            return False
        self._last_observation = dict(scene)
        payload["observation_context_generation"] = int(self._generation)
        self._last_observation_lineage = payload
        source_identity = payload.get("source_identity")
        self._last_observation_source_identity = (
            dict(source_identity) if isinstance(source_identity, Mapping) else {}
        )
        return True

    def set_continuous_visual_admission_provider(self, provider: Callable[[], Mapping[str, Any]]) -> None:
        self._continuous_visual_admission_provider = provider

    @staticmethod
    def _capture_session_for_runtime(runtime: Any) -> Any:
        return getattr(getattr(runtime, "scene_source", None), "capture_session", None)

    def request_continuous_visual(
        self, consumer_id: str, *, fps: float, duration_s: float, on_revoke: Callable[[str], Any],
        session_duration_s: float | None = None,
    ) -> dict[str, Any]:
        self._sync_window_target_lineage()
        if not self._await_low_frequency_session_ready():
            raise RuntimeError("CONTINUOUS_VISUAL_LOW_FREQUENCY_SESSION_REQUIRED")
        with self._session_cycle_lock:
            with self._lock:
                if self._closed or self._active_task or not self._runtime_continuity_available:
                    raise RuntimeError("CONTINUOUS_VISUAL_RESIDENT_UNAVAILABLE")
                if self._configured_mode != OBSERVATION_MODE_LOW_FREQUENCY:
                    raise RuntimeError("CONTINUOUS_VISUAL_LOW_FREQUENCY_SESSION_REQUIRED")
                runtime = self._session
                guard = self._continuous_visual_admission_provider
            if guard is None:
                raise RuntimeError("CONTINUOUS_VISUAL_HEALTH_OWNER_UNAVAILABLE")
            decision = dict(guard() or {})
            if decision.get("admitted") is not True:
                raise RuntimeError(str(decision.get("reason", "CONTINUOUS_VISUAL_HEALTH_REJECTED")))
            fact_reader = getattr(runtime, "materialization_fact", None)
            fact = dict(fact_reader() or {}) if callable(fact_reader) else {}
            lease = dict(fact.get("product_window_target_lease", {}) or {})
            validator = self._window_target_lease_validator
            if not fact.get("product_window_target_authority_consumed") or not lease or not callable(validator):
                raise RuntimeError("CONTINUOUS_VISUAL_WINDOW_TARGET_SOURCE_REQUIRED")
            lease = ResolvedRuntimeWindowLease.from_dict(lease)
            validator(lease)
            def admitted_source() -> Mapping[str, Any]:
                # Revalidate the same formal lease before AND after each capture;
                # a target change during FrameArrived cannot publish old pixels.
                with self._lock:
                    lifecycle = {"closed": self._closed, "active_task": self._active_task,
                        "runtime_continuity_available": self._runtime_continuity_available,
                        "configured_mode": self._configured_mode, "scene_session_id": self._session_id,
                        "observation_generation": self._generation, "same_scene_session": self._session is runtime}
                context = {"resident_lifecycle": lifecycle, "window_target_lease": lease.to_dict()}
                if (lifecycle["closed"] or lifecycle["active_task"] or not lifecycle["runtime_continuity_available"]
                        or not lifecycle["same_scene_session"] or lifecycle["configured_mode"] != OBSERVATION_MODE_LOW_FREQUENCY):
                    return {**context, "admitted": False, "reason": "CONTINUOUS_VISUAL_RESIDENT_UNAVAILABLE"}
                try:
                    validator(lease)
                except Exception as exc:
                    return {**context, "admitted": False, "reason": f"CONTINUOUS_VISUAL_TARGET_REVOKED:{exc}"}
                return {**context, **dict(guard() or {})}
            session = self._capture_session_for_runtime(runtime)
            if session is None:
                raise RuntimeError("CONTINUOUS_VISUAL_CAPTURE_SESSION_UNAVAILABLE")
            return session.request_continuous(consumer_id, fps=fps, duration_s=duration_s,
                admission_guard=admitted_source, on_revoke=on_revoke, session_duration_s=session_duration_s)

    def renew_continuous_visual(self, consumer_id: str, *, duration_s: float) -> dict[str, Any]:
        self._sync_window_target_lineage()
        with self._session_cycle_lock:
            with self._lock:
                if self._closed or self._active_task or not self._runtime_continuity_available:
                    raise RuntimeError("CONTINUOUS_VISUAL_RESIDENT_UNAVAILABLE")
                session = self._capture_session_for_runtime(self._session)
            if session is None or self._configured_mode != OBSERVATION_MODE_LOW_FREQUENCY:
                raise RuntimeError("CONTINUOUS_VISUAL_CAPTURE_SESSION_UNAVAILABLE")
            return session.renew_continuous(consumer_id, duration_s=duration_s)

    def release_continuous_visual(self, consumer_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._capture_session_for_runtime(self._session)
        return session.release_continuous(consumer_id) if session is not None else {"active": False}

    def continuous_visual_snapshot(self) -> dict[str, Any]:
        with self._lock:
            session = self._capture_session_for_runtime(self._session)
            guard = self._continuous_visual_admission_provider
            previous = deepcopy(self._last_closed_continuous_visual)
            lifecycle = {"scene_session_id": self._session_id, "observation_generation": self._generation,
                "configured_mode": self._configured_mode, "closed": self._closed, "active_task": self._active_task,
                "runtime_continuity_available": self._runtime_continuity_available, "last_error": self._last_error}
        result = session.continuous_snapshot() if session is not None else {"active": False, "reason": "NO_RESIDENT_CAPTURE_SESSION"}
        try:
            admission = dict(guard() or {}) if callable(guard) else {
                "admitted": False, "reason": "CONTINUOUS_VISUAL_HEALTH_OWNER_UNAVAILABLE"}
        except Exception as exc:
            admission = {"admitted": False, "reason": f"CONTINUOUS_VISUAL_HEALTH_READ_FAILED:{exc}"}
        return {**result, "admission": admission, "resident_lifecycle": lifecycle,
            "last_closed_session": previous}  # read-only diagnostics, never recovery permission

    def set_visual_frame_publisher_factory(
        self,
        factory: VisualFramePublisherFactory | None,
    ) -> None:
        """Attach/detach the product-owned bounded frame data-plane publisher factory."""

        with self._lock:
            self._visual_frame_publisher_factory = factory

    def set_visual_projection_observer(
        self,
        observer: VisualProjectionObserver | None,
    ) -> None:
        """Attach/detach a read-only manifest projection observer.

        The observer receives already-produced SceneState plus the observation
        session id. It cannot trigger capture and failures are deliberately
        non-authoritative for Resident observation.
        """

        with self._lock:
            self._visual_projection_observer = observer

    def _publish_visual_projection(
        self,
        scene: Mapping[str, Any],
        *,
        session_id: str,
    ) -> None:
        with self._lock:
            observer = self._visual_projection_observer
        if not callable(observer):
            return
        try:
            observer(dict(scene or {}), str(session_id or ""))
        except Exception:
            # Gameplay visual projection is read-only presentation state. It may
            # fail closed for itself but must never convert a successful
            # Resident observation into an observation/runtime failure.
            return

    def invalidate_runtime_continuity(
        self,
        *,
        reason: str,
        continuity_available: bool,
    ) -> ResidentEnvironmentSnapshot:
        """Tear down all process-local observation truth after a system discontinuity.

        Configuration is retained, but the active observation session, FrameLease
        lineage and cached SceneState are discarded.  A restored LOW_FREQUENCY
        configuration may start a brand-new session only when the interactive
        runtime is available again.
        """

        normalized_reason = str(reason or "runtime_continuity_invalidated")
        with self._lock:
            if self._closed:
                return self.snapshot()
            self._runtime_continuity_available = bool(continuity_available)
            should_restart = (
                self._runtime_continuity_available
                and self._configured_mode == OBSERVATION_MODE_LOW_FREQUENCY
                and not self._active_task
            )
        self._stop_worker_and_session(normalized_reason)
        with self._lock:
            self._invalidate_cached_observation_truth_locked(normalized_reason)
            self._effective_mode = self._effective_mode_locked()
        if should_restart:
            self._start_worker_if_allowed()
        return self.snapshot()

    def restore_runtime_continuity(
        self,
        *,
        reason: str = "runtime_continuity_restored",
    ) -> ResidentEnvironmentSnapshot:
        return self.invalidate_runtime_continuity(
            reason=reason,
            continuity_available=True,
        )

    def notify_window_target_binding_changed(
        self, *, reason: str = "window_target_binding_changed"
    ) -> ResidentEnvironmentSnapshot:
        """Invalidate Resident observation truth after product target identity changes.

        The host owns the binding operation; this context only tears down its
        read-only observation lifetime and cached evidence.  LOW_FREQUENCY is
        restarted from the configured Saved Blueprint so a fresh materialization
        must obtain a new product-owned target lease.
        """

        with self._lock:
            if self._closed:
                return self.snapshot()
            should_restart = (
                self._configured_mode == OBSERVATION_MODE_LOW_FREQUENCY
                and not self._active_task
            )
        self._stop_worker_and_session("resident_window_target_binding_changed")
        next_lineage = self._read_window_target_lineage()
        with self._lock:
            self._window_target_lineage = dict(next_lineage)
            self._invalidate_cached_observation_truth_locked(reason)
        if should_restart:
            self._start_worker_if_allowed()
        return self.snapshot()

    @staticmethod
    @observe_background_work('resident_environment_context._observe_runtime', counter='observation_calls')
    def _observe_runtime(runtime: Any, *, require_fresh_frame: bool = False) -> dict[str, Any]:
        validate = getattr(runtime, "validate_observation_dependencies", None)
        if callable(validate):
            validate()
        provider = getattr(runtime, "scene_state_provider", None)
        if not callable(provider):
            scene_source = getattr(runtime, "scene_source", None)
            provider = getattr(scene_source, "provider", None)
        if not callable(provider):
            raise RuntimeError("resident observation session has no scene_state_provider")
        # Formal SceneSource phase hints request a sample from the same Owner.
        fresh_provider = getattr(getattr(runtime, "scene_source", None), "provider", None) if require_fresh_frame else None
        raw = fresh_provider(phase="fresh_observation") if callable(fresh_provider) else provider()
        if callable(validate):
            validate()
        if isinstance(raw, Mapping):
            if raw.get("ok") is False:
                raise RuntimeError(str(raw.get("error") or raw.get("reason") or OBSERVATION_CYCLE_FAILED))
            scene = raw.get("scene_state", raw)
            if isinstance(scene, Mapping):
                return dict(scene)
        raise RuntimeError("resident observation provider returned no SceneState mapping")

    @staticmethod
    def _detached_frame_from_exact_cycle_copy(
        exact: Mapping[str, Any],
        *,
        session_id: str,
        detached_at_ms: int,
    ) -> ResidentDetachedVisualFrame:
        manifest_raw = exact.get("frame_manifest", {})
        manifest = dict(manifest_raw) if isinstance(manifest_raw, Mapping) else {}
        payload = bytes(exact.get("payload", b"") or b"")
        pixel_format = str(exact.get("pixel_format", "") or "").upper()
        size_raw = exact.get("content_size", (0, 0))
        try:
            width, height = tuple(int(value) for value in size_raw)
        except Exception:
            width, height = 0, 0
        if not payload:
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False,
                VISUAL_FRAME_CPU_PAYLOAD_REQUIRED,
                session_id,
                detached_at_ms,
                manifest,
                b"",
            )
        if pixel_format != "RGB":
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False,
                f"{VISUAL_FRAME_PIXEL_FORMAT_UNSUPPORTED}:{pixel_format}",
                session_id,
                detached_at_ms,
                manifest,
                b"",
            )
        expected = max(0, width) * max(0, height) * 3
        if expected <= 0 or len(payload) != expected:
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False,
                f"{VISUAL_FRAME_PAYLOAD_SIZE_MISMATCH}:{len(payload)}!={expected}",
                session_id,
                detached_at_ms,
                manifest,
                b"",
            )
        return ResidentDetachedVisualFrame(
            RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
            RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
            True,
            VISUAL_FRAME_OK,
            session_id,
            detached_at_ms,
            manifest,
            payload,
        )

    def _observe_runtime_with_detached_visual_frame(
        self,
        runtime: Any,
        *,
        session_id: str,
        detached_at_ms: int,
    ) -> tuple[dict[str, Any], ResidentDetachedVisualFrame]:
        scene_source = getattr(runtime, "scene_source", None)
        paired = getattr(scene_source, "provider_with_detached_frame", None)
        if callable(paired):
            validate = getattr(runtime, "validate_observation_dependencies", None)
            if callable(validate):
                validate()
            raw, exact = paired()
            if callable(validate):
                validate()
            if not isinstance(raw, Mapping):
                raise RuntimeError(
                    "resident paired observation provider returned no mapping"
                )
            if raw.get("ok") is False:
                raise RuntimeError(str(raw.get("error") or raw.get("reason") or OBSERVATION_CYCLE_FAILED))
            scene_raw = raw.get("scene_state", raw)
            if not isinstance(scene_raw, Mapping):
                raise RuntimeError(
                    "resident paired observation provider returned no SceneState mapping"
                )
            detached = self._detached_frame_from_exact_cycle_copy(
                exact if isinstance(exact, Mapping) else {},
                session_id=session_id,
                detached_at_ms=detached_at_ms,
            )
            return dict(scene_raw), detached

        # Compatibility for narrow test doubles / legacy scene sources only.
        # Product UnifiedPerceptionSceneSource exposes the paired seam above.
        scene = self._observe_runtime(runtime)
        detached = self._detach_frame_from_runtime(
            runtime,
            session_id=session_id,
            detached_at_ms=detached_at_ms,
        )
        return scene, detached

    def _invalidate_cached_observation_truth_locked(self, reason: str) -> None:
        """Withdraw usable truth after source changes or a failed observation.

        ``last_observation`` is useful history only while it remains attributable to
        the same configured source identity.  Carrying it across a source switch
        makes old evidence appear to belong to the newly configured Blueprint.
        A failed cycle likewise cannot leave old truth usable until its age expires.
        """

        self._generation += 1
        self._last_observation = {}
        self._last_observation_attempt = {}
        self._current_capture_activity = {}
        self._last_capture_activity = {}
        self._last_observation_lineage = {}
        self._last_observation_source_identity = {}
        self._last_invalidation_reason = str(reason or "observation_truth_invalidated")

    def configure(
        self,
        *,
        mode: str,
        source_blueprint_path: str | Path | None = None,
        low_frequency_interval_ms: int | None = None,
        observation_layer_paths: Sequence[str | Path] | None = None,
        expected_configuration_revision: int | None = None,
        require_idle: bool = False,
    ) -> ResidentEnvironmentSnapshot:
        # Configuration is shared by the shell and the advanced AP1 surface.
        # A stale dialog must not overwrite a newer configuration (including A/B/A).
        if not self._configuration_lock.acquire(blocking=False):
            raise RuntimeError("OBSERVATION_CONFIGURATION_BUSY")
        try:
            with self._lock:
                self._check_configuration_admission(expected_configuration_revision, require_idle)
            return self._configure(
                mode=mode, source_blueprint_path=source_blueprint_path,
                low_frequency_interval_ms=low_frequency_interval_ms,
                observation_layer_paths=observation_layer_paths,
                expected_configuration_revision=expected_configuration_revision,
                require_idle=require_idle,
            )
        finally:
            self._configuration_lock.release()

    def _check_configuration_admission(self, expected_revision: int | None, require_idle: bool) -> None:
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
            raise ValueError("expected_configuration_revision must be a nonnegative int")
        if expected_revision is not None and expected_revision != self._configuration_revision:
            raise RuntimeError("OBSERVATION_CONFIGURATION_CHANGED")
        if require_idle and self._active_task:
            raise RuntimeError("OBSERVATION_CONFIGURATION_ACTIVE_TASK")
        if self._closed:
            raise RuntimeError(OBSERVATION_CONTEXT_CLOSED)

    def _configure(
        self,
        *,
        mode: str,
        source_blueprint_path: str | Path | None = None,
        low_frequency_interval_ms: int | None = None,
        observation_layer_paths: Sequence[str | Path] | None = None,
        expected_configuration_revision: int | None = None,
        require_idle: bool = False,
    ) -> ResidentEnvironmentSnapshot:
        normalized = self._normalize_mode(mode)
        if normalized == OBSERVATION_MODE_ACTIVE_TASK:
            raise ValueError("ACTIVE_TASK is an effective host-owned mode, not a persistent configuration")
        explicit_source = source_blueprint_path not in (None, "")
        path = Path(source_blueprint_path).resolve() if explicit_source else None
        with self._lock:
            previous_path = self._source_path
            previous_layers = tuple(self._observation_layer_paths)
        if normalized in {OBSERVATION_MODE_ON_DEMAND, OBSERVATION_MODE_LOW_FREQUENCY} and path is None:
            path = previous_path
            if path is None:
                raise ValueError(OBSERVATION_SOURCE_REQUIRED)

        if observation_layer_paths is None:
            if path is not None and previous_path is not None and path == previous_path:
                next_layers = previous_layers
            elif not explicit_source:
                next_layers = previous_layers
            else:
                next_layers = ()
        else:
            normalized_layers: list[Path] = []
            seen: set[str] = set()
            for raw in observation_layer_paths:
                layer_path = Path(raw).expanduser().resolve(strict=False)
                key = os.path.normcase(str(layer_path))
                if key in seen:
                    raise ValueError("OBSERVATION_LAYER_PATH_DUPLICATE")
                seen.add(key)
                normalized_layers.append(layer_path)
            next_layers = tuple(normalized_layers)

        interval = self._interval_ms if low_frequency_interval_ms is None else max(
            self._minimum_interval_ms,
            int(low_frequency_interval_ms),
        )
        next_identity = (
            self._capture_source_identity(path, next_layers)
            if path is not None
            else {}
        )
        with self._lock:
            previous_source = str(self._source_path or "")
            previous_identity = dict(self._configured_source_identity)
        next_source = str(path or "")

        self._stop_worker_and_session("resident_observation_reconfigured")
        with self._lock:
            self._check_configuration_admission(expected_configuration_revision, require_idle)
            source_path_changed = previous_source != next_source
            source_revision_changed = bool(
                previous_identity
                and next_identity
                and not self._source_identity_equivalent(previous_identity, next_identity)
            )
            if source_path_changed:
                self._invalidate_cached_observation_truth_locked(
                    "observation_source_identity_changed"
                )
            elif source_revision_changed:
                self._invalidate_cached_observation_truth_locked(
                    "observation_source_revision_changed_same_path"
                )
            self._configured_mode = normalized
            self._source_path = path
            self._observation_layer_paths = next_layers
            self._configured_source_identity = dict(next_identity)
            self._session_source_identity = {}
            self._interval_ms = interval
            self._effective_mode = self._effective_mode_locked()
            self._last_error = ""
            self._configuration_revision += 1
        if normalized == OBSERVATION_MODE_LOW_FREQUENCY:
            self._start_worker_if_allowed()
        return self.snapshot()

    def configured_semantic_observation_contract(self) -> dict[str, Any]:
        """Describe semantic paths declared by the currently configured Saved Blueprint.

        This is compile-time inspection only.  It does not materialize Capture, models,
        Runner, or Input and therefore can be used as a pre-dispatch admission guard.
        The returned source identity is the exact configured Resident observation source.
        """

        with self._lock:
            source = self._source_path
            layer_paths = tuple(self._observation_layer_paths)
            configured = self._configured_mode
            effective = self._effective_mode_locked()
            closed = self._closed
        if closed:
            return {
                "ok": False,
                "reason": OBSERVATION_CONTEXT_CLOSED,
                "configured_mode": configured,
                "effective_mode": effective,
                "source_blueprint_path": str(source or ""),
                "declared_semantic_scene_paths": [],
            }
        if source is None:
            return {
                "ok": False,
                "reason": OBSERVATION_SOURCE_REQUIRED,
                "configured_mode": configured,
                "effective_mode": effective,
                "source_blueprint_path": "",
                "declared_semantic_scene_paths": [],
            }
        try:
            payload = inspect_semantic_observation_blueprint(
                source,
                observation_layer_paths=layer_paths,
            ).to_dict()
        except Exception as exc:
            return {
                "ok": False,
                "reason": f"SEMANTIC_OBSERVATION_SOURCE_INSPECTION_FAILED:{type(exc).__name__}:{exc}",
                "configured_mode": configured,
                "effective_mode": effective,
                "source_blueprint_path": str(source),
                "declared_semantic_scene_paths": [],
            }
        payload.update({
            "observation_layer_paths": [item.as_posix() for item in layer_paths],
            "ok": True,
            "reason": "SEMANTIC_OBSERVATION_SOURCE_CONTRACT_OK",
            "configured_mode": configured,
            "effective_mode": effective,
        })
        return payload

    def observation_capture_policy(self, *, require_available: bool = True) -> dict[str, Any]:
        """Inspect the exact configured resource graph, without starting Capture."""
        from automation_studio.capture_backend_product import _single_capture_scene_node
        from automation_studio.capture_activity_profile import capture_pixel_source
        from automation_studio.io_transport_resources import CaptureTransportResource

        with self._lock:
            path, layers = self._source_path, tuple(self._observation_layer_paths)
            mode = self._effective_mode_locked()
            configuration_revision = self._configuration_revision
        if path is None or (require_available and mode in {OBSERVATION_MODE_DISABLED, OBSERVATION_MODE_ACTIVE_TASK}):
            raise RuntimeError("CONVERSATION_CAPTURE_POLICY_UNAVAILABLE")
        before = self._capture_source_identity(path, layers)
        project = load_blueprint_v2(path)
        if layers:
            project, _ = compose_observation_authoring_layers(project, source_blueprint_path=path, layer_paths=layers)
        plan = compile_blueprint_v2_to_runtime_plan(project, self._observation_registry, source_path=path)
        node = _single_capture_scene_node(plan)
        if node is None:
            raise RuntimeError(OBSERVATION_CAPTURE_NOT_CONFIGURED)
        params = dict(node.params or {})
        raw = dict(params.get("compiled_capture_transport", {}) or {})
        transport = (CaptureTransportResource.from_compiled_dict(raw) if raw else
                     CaptureTransportResource.from_legacy_capture_backend(params.get("perception_profile", {}).get("capture_backend", {})))
        source = dict(params.get("compiled_capture_source", {}) or {})
        if not self._source_identity_equivalent(before, self._capture_source_identity(path, layers)):
            raise RuntimeError(OBSERVATION_SOURCE_REVISION_CHANGED_DURING_MATERIALIZATION)
        result = {"provider_id": transport.provider_id, "fallback_policy": transport.fallback_policy,
                  "configuration_revision": configuration_revision,
                  "source_kind": str(source.get("source_kind", "UNKNOWN")),
                  "coordinate_space": str(source.get("coordinate_space", "UNKNOWN")),
                  "target_role": str(source.get("target_role", "")),
                  "pixel_source": capture_pixel_source(transport.provider_id),
                  "occlusion_status": "UNKNOWN", "automatic_backend_selection": False}
        basis = repr((before, mode, result)).encode("utf-8")
        result["policy_ref"] = hashlib.sha256(basis).hexdigest()
        return result

    def observe_once(self) -> ResidentObservationResult:
        self._sync_window_target_lineage()
        with self._lock:
            configured = self._configured_mode
            effective = self._effective_mode_locked()
            source = str(self._source_path or "")
            closed = self._closed
            continuity_available = self._runtime_continuity_available
        if closed:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_CONTEXT_CLOSED, configured, effective, "", source, int(self._now_ms()), {}, {},
            )
        if not continuity_available:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_RUNTIME_CONTINUITY_UNAVAILABLE, configured, effective, "", source,
                int(self._now_ms()), {}, {"fresh_runtime_continuity_required": True},
            )
        if effective == OBSERVATION_MODE_ACTIVE_TASK:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_DEFERRED_ACTIVE_TASK, configured, effective, "", source, int(self._now_ms()), {}, {},
            )
        if configured == OBSERVATION_MODE_DISABLED:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_DISABLED, configured, effective, "", source, int(self._now_ms()), {}, {},
            )

        try:
            _current_identity, source_revision_changed = self._sync_configured_source_identity()
        except Exception as exc:
            with self._lock:
                self._invalidate_cached_observation_truth_locked(
                    "observation_source_identity_unavailable"
                )
                self._last_error = f"{OBSERVATION_SOURCE_IDENTITY_UNAVAILABLE}: {type(exc).__name__}: {exc}"
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_SOURCE_IDENTITY_UNAVAILABLE, configured, effective, "", source,
                int(self._now_ms()), {}, {"source_identity_checked": True},
            )

        if configured == OBSERVATION_MODE_LOW_FREQUENCY:
            with self._lock:
                last = dict(self._last_observation)
                session_id = self._session_id
                capture_activity = dict(self._current_capture_activity)
                session_identity = dict(self._session_source_identity)
                configured_identity = dict(self._configured_source_identity)
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                bool(last), OBSERVATION_LOW_FREQUENCY_RUNNING, configured, effective, session_id, source,
                int(self._now_ms()), last,
                {
                    "capture_activity": capture_activity,
                    "source_identity_checked": True,
                    "source_revision_changed": bool(source_revision_changed),
                    "configured_source_identity": configured_identity,
                    "active_session_source_identity": session_identity,
                },
            )

        session_id = ""
        runtime: Any | None = None
        source_identity: dict[str, Any] = {}
        scene: dict[str, Any] = {}
        summary: dict[str, Any] = {}
        reason = OBSERVATION_OK
        ok = False
        practice_scope = _practice_capture.get()
        with self._lock:
            scope = (self._configuration_revision, self._window_target_lineage_identity(self._window_target_lineage))
        try:
            cached = practice_scope.pop_for(self) if practice_scope is not None else None
            if cached and cached[0] == scope and self._source_identity_equivalent(cached[3], _current_identity):
                _, session_id, runtime, source_identity = cached
            else:
                if cached:
                    self._close_runtime(cached[2], "practice_observation_binding_changed")
                session_id, runtime, source_identity = self._new_session()
            with self._lock:
                context_generation = self._generation
            scene = self._observe_runtime(runtime, require_fresh_frame=True)
            with self._lock:
                recorded = self._record_observation_locked(
                    scene,
                    lineage=self._runtime_observation_lineage(
                        runtime, scene, session_id=session_id, source_identity=source_identity,
                        context_generation=context_generation,
                    ),
                )
                self._configured_source_identity = dict(source_identity)
                if recorded:
                    self._generation += 1
                    self._last_observation_lineage["observation_context_generation"] = self._generation
                cycle_binding = resident_observation_binding(source_identity, self._configuration_revision, self._window_target_lineage)
                self._observation_count += 1
                self._last_error = ""
            ok = True
        except Exception as exc:
            reason = (
                OBSERVATION_SESSION_MATERIALIZATION_FAILED
                if runtime is None
                else OBSERVATION_CYCLE_FAILED
            )
            with self._lock:
                self._invalidate_cached_observation_truth_locked("observation_cycle_failed")
                self._last_error = f"{reason}: {type(exc).__name__}: {exc}"
            scene = {}
        finally:
            # Only synchronous MSS has no autonomous producer to quiesce while
            # the active run owns capture. Streaming providers still close here.
            retained = (
                practice_scope is not None
                and ok
                and scene.get("perception", {}).get("frame_manifest", {}).get("backend_id") == "mss_window_client"
                and practice_scope.retain(self, (scope, session_id, runtime, source_identity))
            )
            if retained:
                summary = {"practice_session_retained": True}
            else:
                summary = self._close_runtime(runtime, "resident_observation_on_demand_complete")
        summary = dict(summary or {})
        summary.update({
            "source_identity_checked": True,
            "source_revision_changed": bool(source_revision_changed),
            "source_identity": dict(source_identity),
            "observation_binding": cycle_binding if ok else {},
            **({"error": self._last_error[:1024]} if not ok else {}),
        })
        if ok:
            self._publish_visual_projection(scene, session_id=session_id)
        return ResidentObservationResult(
            RESIDENT_OBSERVATION_RESULT_SCHEMA,
            RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
            ok,
            reason,
            configured,
            effective,
            session_id,
            source,
            int(self._now_ms()),
            scene,
            summary,
        )

    def observe_fresh_once(self) -> ResidentObservationResult:
        """Request exactly one fresh SceneState from the exact current source revision.

        Frame/provider freshness and configured-source freshness are distinct axes.
        LOW_FREQUENCY mode may reuse a live session only while its pinned Saved
        Blueprint identity still matches the exact bytes at the configured path.
        Same-path source drift closes the old session before one replacement is
        materialized, then the fresh provider cycle runs on that replacement.
        """

        self._sync_window_target_lineage()
        with self._lock:
            configured = self._configured_mode
            effective = self._effective_mode_locked()
            source = str(self._source_path or "")
            closed = self._closed
            continuity_available = self._runtime_continuity_available
        if closed:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_CONTEXT_CLOSED, configured, effective, "", source, int(self._now_ms()), {}, {},
            )
        if not continuity_available:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_RUNTIME_CONTINUITY_UNAVAILABLE, configured, effective, "", source,
                int(self._now_ms()), {}, {"fresh_runtime_continuity_required": True},
            )
        if effective == OBSERVATION_MODE_ACTIVE_TASK:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_DEFERRED_ACTIVE_TASK, configured, effective, "", source, int(self._now_ms()), {}, {},
            )
        if configured == OBSERVATION_MODE_DISABLED:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False, OBSERVATION_DISABLED, configured, effective, "", source, int(self._now_ms()), {}, {},
            )
        if configured == OBSERVATION_MODE_ON_DEMAND:
            return self.observe_once()

        with self._session_cycle_lock:
            with self._lock:
                if self._closed:
                    return ResidentObservationResult(
                        RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                        False, OBSERVATION_CONTEXT_CLOSED, configured, self._effective_mode_locked(), "", source, int(self._now_ms()), {}, {},
                    )
                if self._active_task:
                    return ResidentObservationResult(
                        RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                        False, OBSERVATION_DEFERRED_ACTIVE_TASK, configured, self._effective_mode_locked(), "", source, int(self._now_ms()), {}, {},
                    )
            try:
                runtime, session_id, source_identity, refreshed = (
                    self._ensure_low_frequency_session_current_locked(
                        allow_initial_materialization=False
                    )
                )
                with self._lock:
                    capture_activity = dict(self._current_capture_activity)
                    context_generation = self._generation
                scene = self._observe_runtime(runtime, require_fresh_frame=True)
                with self._lock:
                    self._record_observation_locked(
                        scene,
                        lineage=self._runtime_observation_lineage(
                            runtime, scene, session_id=session_id, source_identity=source_identity,
                            context_generation=context_generation,
                        ),
                    )
                    self._observation_count += 1
                    self._last_error = ""
                    cycle_binding = resident_observation_binding(source_identity, self._configuration_revision, self._window_target_lineage)
            except Exception as exc:
                failure_reason = (
                    OBSERVATION_SESSION_UNAVAILABLE
                    if str(exc) == OBSERVATION_SESSION_UNAVAILABLE
                    else OBSERVATION_CYCLE_FAILED
                )
                with self._lock:
                    self._invalidate_cached_observation_truth_locked("observation_cycle_failed")
                    self._last_error = f"{failure_reason}: {type(exc).__name__}: {exc}"
                    session_id = self._session_id
                    configured_identity = dict(self._configured_source_identity)
                    active_identity = dict(self._session_source_identity)
                return ResidentObservationResult(
                    RESIDENT_OBSERVATION_RESULT_SCHEMA, RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                    False, failure_reason, configured, effective, session_id, source, int(self._now_ms()), {},
                    {
                        "fresh_cycle_requested": True,
                        "source_identity_checked": True,
                        "configured_source_identity": configured_identity,
                        "active_session_source_identity": active_identity,
                        "reused_existing_observation_session": not bool(refreshed) if 'refreshed' in locals() else False,
                        "source_revision_refreshed": bool(refreshed) if 'refreshed' in locals() else False,
                        "error": self._last_error[:1024],
                        "second_capture_producer": False,
                    },
                )
            self._publish_visual_projection(scene, session_id=session_id)
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA,
                RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                True,
                OBSERVATION_FRESH_CYCLE_OK,
                configured,
                effective,
                session_id,
                source,
                int(self._now_ms()),
                scene,
                {
                    "capture_activity": capture_activity,
                    "fresh_cycle_requested": True,
                    "source_identity_checked": True,
                    "source_identity": dict(source_identity),
                    "observation_binding": cycle_binding,
                    "reused_existing_observation_session": not bool(refreshed),
                    "source_revision_refreshed": bool(refreshed),
                    "second_capture_producer": False,
                },
            )

    def _await_low_frequency_session_ready(self, *, timeout_s: float | None = None) -> bool:
        """Wait boundedly for the already-started LOW_FREQUENCY session to publish.

        ``exit_active_task()`` restarts Resident observation asynchronously.  The
        worker may therefore be alive for a short interval before ``_session`` and
        ``_session_id`` are published by ``_low_frequency_loop()``.  This helper is
        only a readiness handoff: it never starts a worker, materializes a session,
        or creates another capture producer.
        """

        bounded_timeout_s = (
            self._worker_stop_timeout_s
            if timeout_s is None
            else max(0.0, float(timeout_s))
        )
        deadline = time.monotonic() + bounded_timeout_s
        while True:
            with self._lock:
                if (
                    self._closed
                    or self._active_task
                    or self._configured_mode != OBSERVATION_MODE_LOW_FREQUENCY
                ):
                    return False
                if self._session is not None and self._session_id:
                    return True
                worker = self._worker
            if worker is None or not worker.is_alive():
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                return False
            time.sleep(min(0.01, remaining))

    def _start_worker_if_allowed(self) -> None:
        with self._lock:
            if (
                self._closed
                or self._active_task
                or not self._runtime_continuity_available
                or self._configured_mode != OBSERVATION_MODE_LOW_FREQUENCY
                or (self._worker is not None and self._worker.is_alive())
            ):
                self._effective_mode = self._effective_mode_locked()
                return
            stop = threading.Event()
            worker = self._thread_factory(
                target=self._low_frequency_loop,
                args=(stop,),
                name="resident-koyori-low-frequency-observation",
                daemon=True,
            )
            self._worker_stop = stop
            self._worker = worker
            self._effective_mode = OBSERVATION_MODE_LOW_FREQUENCY
            worker.start()

    def _low_frequency_loop(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                try:
                    with self._session_cycle_lock:
                        runtime, session_id, source_identity, _refreshed = (
                            self._ensure_low_frequency_session_current_locked(
                                allow_initial_materialization=True
                            )
                        )
                        if stop.is_set():
                            break
                        with self._lock:
                            context_generation = self._generation
                        scene = self._observe_runtime(runtime)
                    with self._lock:
                        self._record_observation_locked(
                            scene,
                            lineage=self._runtime_observation_lineage(
                                runtime,
                                scene,
                                session_id=session_id,
                                source_identity=source_identity,
                                context_generation=context_generation,
                            ),
                        )
                        self._observation_count += 1
                        self._last_error = ""
                    self._publish_visual_projection(scene, session_id=session_id)
                except Exception as exc:
                    self._sync_window_target_lineage()
                    with self._lock:
                        self._invalidate_cached_observation_truth_locked("observation_cycle_failed")
                        self._last_error = f"{OBSERVATION_CYCLE_FAILED}: {type(exc).__name__}: {exc}"
                    break
                with self._lock:
                    interval_s = max(self._minimum_interval_ms, self._interval_ms) / 1000.0
                if stop.wait(interval_s):
                    break
        finally:
            with self._session_cycle_lock:
                with self._lock:
                    runtime = self._session
                summary = self._close_runtime(runtime, "resident_low_frequency_observation_stopped")
            with self._lock:
                if self._session is runtime:
                    self._session = None
                    self._session_id = ""
                    self._session_source_identity = {}
                    self._current_capture_activity = {}
                if summary.get("resident_observation_close_error"):
                    self._last_error = str(summary["resident_observation_close_error"])
                if self._worker is threading.current_thread():
                    self._worker = None
                    self._worker_stop = None
                self._effective_mode = self._effective_mode_locked()

    @observe_background_work("execution_prepare.observation.stop_worker")
    def _stop_worker_and_session(self, reason: str) -> None:
        with self._lock:
            stop = self._worker_stop
            worker = self._worker
            runtime = self._session
        capture_session = self._capture_session_for_runtime(runtime)
        if capture_session is not None:
            capture_session.signal_continuous_stop(reason, requested_by="ResidentEnvironmentContext",
                operation="_stop_worker_and_session")
        if stop is not None:
            stop.set()
        if worker is not None and worker is not threading.current_thread():
            deadline = time.monotonic() + self._worker_stop_timeout_s
            worker.join(timeout=max(0.0, self._worker_stop_timeout_s * 0.5))
            if worker.is_alive() and runtime is not None:
                # Provider close is the formal bounded cancellation mechanism for
                # a resident observation session. If it still cannot quiesce,
                # fail closed and do not allow an executable Run to overlap it.
                # Active-task admission must be able to preempt a blocked
                # read-only visual/observation cycle. Provider close is the
                # formal cancellation mechanism and intentionally does not wait
                # for the visual-cycle lock; any concurrent visual request then
                # fails closed rather than delaying executable-run admission.
                self._close_runtime(runtime, reason)
                worker.join(timeout=max(0.0, deadline - time.monotonic()))
            if worker.is_alive():
                with self._lock:
                    self._last_error = OBSERVATION_SESSION_STOP_TIMEOUT
                raise RuntimeError(OBSERVATION_SESSION_STOP_TIMEOUT)
        elif worker is None and runtime is not None:
            summary = self._close_runtime(runtime, reason)
            if summary.get("resident_observation_close_error"):
                with self._lock:
                    self._last_error = str(summary["resident_observation_close_error"])
        with self._lock:
            if self._worker is worker and (worker is None or not worker.is_alive()):
                self._worker = None
                self._worker_stop = None
            if self._session is runtime and (worker is None or not worker.is_alive()):
                self._session = None
                self._session_id = ""
                self._session_source_identity = {}
                self._current_capture_activity = {}

    @staticmethod
    def _detach_frame_from_runtime(
        runtime: Any,
        *,
        session_id: str,
        detached_at_ms: int,
    ) -> ResidentDetachedVisualFrame:
        scene_source = getattr(runtime, "scene_source", None)
        capture_session = getattr(scene_source, "capture_session", None)
        acquire = getattr(capture_session, "acquire_latest", None)
        release = getattr(capture_session, "release_lease", None)
        if not callable(acquire) or not callable(release):
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False, VISUAL_FRAME_SESSION_UNAVAILABLE, session_id, detached_at_ms, {}, b"",
            )
        lease, acquire_reason = acquire()
        if lease is None:
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False, f"{VISUAL_FRAME_LEASE_UNAVAILABLE}:{acquire_reason}", session_id, detached_at_ms, {}, b"",
            )
        try:
            frame = lease.frame
            manifest = frame.manifest()
            payload = bytes(getattr(frame, "payload", b"") or b"")
            pixel_format = str(getattr(frame, "pixel_format", "") or "").upper()
            width, height = tuple(int(v) for v in getattr(frame, "content_size", (0, 0)))
            if not payload:
                return ResidentDetachedVisualFrame(
                    RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                    RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                    False, VISUAL_FRAME_CPU_PAYLOAD_REQUIRED, session_id, detached_at_ms, manifest, b"",
                )
            if pixel_format != "RGB":
                return ResidentDetachedVisualFrame(
                    RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                    RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                    False, f"{VISUAL_FRAME_PIXEL_FORMAT_UNSUPPORTED}:{pixel_format}", session_id, detached_at_ms, manifest, b"",
                )
            expected = max(0, width) * max(0, height) * 3
            if expected <= 0 or len(payload) != expected:
                return ResidentDetachedVisualFrame(
                    RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                    RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                    False, f"{VISUAL_FRAME_PAYLOAD_SIZE_MISMATCH}:{len(payload)}!={expected}", session_id, detached_at_ms, manifest, b"",
                )
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                True, VISUAL_FRAME_OK, session_id, detached_at_ms, manifest, payload,
            )
        finally:
            release(str(lease.lease_id), "resident_visual_frame_detached")

    def detach_visual_frame(self, *, refresh_observation: bool = True) -> ResidentDetachedVisualFrame:
        """Detach one CPU RGB frame from the *existing* Resident observation path.

        The returned bytes are an immutable copy and the FrameLease is released
        before this method returns.  No capture object, FrameLease or provider
        escapes the environment boundary.  LOW_FREQUENCY refresh uses the
        already-live observation session; ON_DEMAND uses the same formal session
        factory and closes that bounded session before returning.
        """

        self._sync_window_target_lineage()
        detached_at_ms = int(self._now_ms())
        with self._lock:
            configured = self._configured_mode
            effective = self._effective_mode_locked()
            closed = self._closed
        if closed or configured == OBSERVATION_MODE_DISABLED:
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA, RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False, VISUAL_FRAME_DISABLED, "", detached_at_ms, {}, b"",
            )
        if effective == OBSERVATION_MODE_ACTIVE_TASK:
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA, RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False, VISUAL_FRAME_DEFERRED_ACTIVE_TASK, "", detached_at_ms, {}, b"",
            )

        if configured == OBSERVATION_MODE_LOW_FREQUENCY:
            with self._session_cycle_lock:
                with self._lock:
                    if self._closed or self._active_task:
                        return ResidentDetachedVisualFrame(
                            RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA, RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                            False, VISUAL_FRAME_DEFERRED_ACTIVE_TASK, "", detached_at_ms, {}, b"",
                        )
                try:
                    runtime, session_id, source_identity, _refreshed = (
                        self._ensure_low_frequency_session_current_locked(
                            allow_initial_materialization=False
                        )
                    )
                    if refresh_observation:
                        with self._lock:
                            context_generation = self._generation
                        scene = self._observe_runtime(runtime)
                        with self._lock:
                            self._record_observation_locked(
                                scene,
                                lineage=self._runtime_observation_lineage(
                                    runtime, scene, session_id=session_id, source_identity=source_identity,
                                    context_generation=context_generation,
                                ),
                            )
                            self._observation_count += 1
                            self._last_error = ""
                        self._publish_visual_projection(scene, session_id=session_id)
                except Exception as exc:
                    unavailable = str(exc) == OBSERVATION_SESSION_UNAVAILABLE
                    failure_reason = (
                        VISUAL_FRAME_SESSION_UNAVAILABLE
                        if unavailable
                        else f"{VISUAL_FRAME_REFRESH_FAILED}:{type(exc).__name__}"
                    )
                    with self._lock:
                        self._invalidate_cached_observation_truth_locked("observation_cycle_failed")
                        self._last_error = failure_reason
                        session_id = self._session_id
                    return ResidentDetachedVisualFrame(
                        RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA, RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                        False, failure_reason, session_id, detached_at_ms, {}, b"",
                    )
                return self._detach_frame_from_runtime(
                    runtime, session_id=session_id, detached_at_ms=detached_at_ms
                )

        runtime: Any | None = None
        session_id = ""
        source_identity: dict[str, Any] = {}
        try:
            self._sync_configured_source_identity()
            session_id, runtime, source_identity = self._new_session()
            with self._session_cycle_lock:
                with self._lock:
                    context_generation = self._generation
                scene = self._observe_runtime(runtime)
                result = self._detach_frame_from_runtime(
                    runtime, session_id=session_id, detached_at_ms=detached_at_ms
                )
            if result.ok:
                with self._lock:
                    recorded = self._record_observation_locked(
                        scene,
                        lineage=self._runtime_observation_lineage(
                            runtime, scene, session_id=session_id, source_identity=source_identity,
                            context_generation=context_generation,
                        ),
                    )
                    if recorded:
                        self._generation += 1
                        self._last_observation_lineage["observation_context_generation"] = self._generation
                    self._observation_count += 1
                    self._last_error = ""
                self._publish_visual_projection(scene, session_id=session_id)
            return result
        except Exception as exc:
            with self._lock:
                self._invalidate_cached_observation_truth_locked("observation_cycle_failed")
                self._last_error = f"{VISUAL_FRAME_REFRESH_FAILED}: {type(exc).__name__}: {exc}"
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA, RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False, f"{VISUAL_FRAME_REFRESH_FAILED}:{type(exc).__name__}", session_id, detached_at_ms, {}, b"",
            )
        finally:
            if runtime is not None:
                with self._session_cycle_lock:
                    self._close_runtime(runtime, "resident_visual_on_demand_complete")

    def observe_fresh_with_detached_visual_frame(
        self,
    ) -> tuple[ResidentObservationResult, ResidentDetachedVisualFrame]:
        """Atomically pair one fresh SceneState with its detached visual frame.

        The scene provider cycle and detached-frame read execute under the same
        observation-session cycle lock.  This prevents the low-frequency worker
        from advancing ``_last_observation`` between visual materialization and
        SceneState selection, which would otherwise create a torn Scene/frame
        pair even though both came from the same capture session.

        This helper still uses only the existing Resident observation lifetime;
        it never creates a second capture producer, Runner, RuntimePlan, or input
        authority.
        """

        self._sync_window_target_lineage()
        detached_at_ms = int(self._now_ms())
        with self._lock:
            configured = self._configured_mode
            effective = self._effective_mode_locked()
            source = str(self._source_path or "")
            closed = self._closed

        def _observation_failure(reason: str, *, session_id: str = "") -> ResidentObservationResult:
            return ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA,
                RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                False,
                reason,
                configured,
                effective,
                session_id,
                source,
                int(self._now_ms()),
                {},
                {
                    "fresh_cycle_requested": True,
                    "paired_detached_visual_requested": True,
                    "second_capture_producer": False,
                },
            )

        def _visual_failure(reason: str, *, session_id: str = "") -> ResidentDetachedVisualFrame:
            return ResidentDetachedVisualFrame(
                RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA,
                RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT,
                False,
                reason,
                session_id,
                detached_at_ms,
                {},
                b"",
            )

        if closed:
            return (
                _observation_failure(OBSERVATION_CONTEXT_CLOSED),
                _visual_failure(VISUAL_FRAME_DISABLED),
            )
        if effective == OBSERVATION_MODE_ACTIVE_TASK:
            return (
                _observation_failure(OBSERVATION_DEFERRED_ACTIVE_TASK),
                _visual_failure(VISUAL_FRAME_DEFERRED_ACTIVE_TASK),
            )
        if configured == OBSERVATION_MODE_DISABLED:
            return (
                _observation_failure(OBSERVATION_DISABLED),
                _visual_failure(VISUAL_FRAME_DISABLED),
            )

        if configured == OBSERVATION_MODE_LOW_FREQUENCY:
            with self._session_cycle_lock:
                with self._lock:
                    if self._closed:
                        return (
                            _observation_failure(OBSERVATION_CONTEXT_CLOSED),
                            _visual_failure(VISUAL_FRAME_DISABLED),
                        )
                    if self._active_task:
                        return (
                            _observation_failure(OBSERVATION_DEFERRED_ACTIVE_TASK),
                            _visual_failure(VISUAL_FRAME_DEFERRED_ACTIVE_TASK),
                        )
                try:
                    runtime, session_id, source_identity, refreshed = (
                        self._ensure_low_frequency_session_current_locked(
                            allow_initial_materialization=False
                        )
                    )
                    with self._lock:
                        capture_activity = dict(self._current_capture_activity)
                        context_generation = self._generation
                    scene, detached = self._observe_runtime_with_detached_visual_frame(
                        runtime,
                        session_id=session_id,
                        detached_at_ms=detached_at_ms,
                    )
                    with self._lock:
                        self._record_observation_locked(
                            scene,
                            lineage=self._runtime_observation_lineage(
                                runtime, scene, session_id=session_id, source_identity=source_identity,
                                context_generation=context_generation,
                            ),
                        )
                        self._observation_count += 1
                        self._last_error = "" if detached.ok else str(detached.reason)
                except Exception as exc:
                    unavailable = str(exc) == OBSERVATION_SESSION_UNAVAILABLE
                    observation_reason = (
                        OBSERVATION_SESSION_UNAVAILABLE if unavailable else OBSERVATION_CYCLE_FAILED
                    )
                    visual_reason = (
                        VISUAL_FRAME_SESSION_UNAVAILABLE if unavailable else VISUAL_FRAME_REFRESH_FAILED
                    )
                    with self._lock:
                        self._invalidate_cached_observation_truth_locked("observation_cycle_failed")
                        self._last_error = f"{observation_reason}: {type(exc).__name__}: {exc}"
                        session_id = self._session_id
                    return (
                        _observation_failure(observation_reason, session_id=session_id),
                        _visual_failure(visual_reason, session_id=session_id),
                    )
                runtime_summary = self._runtime_summary_now(runtime)
                self._publish_visual_projection(scene, session_id=session_id)
                observation = ResidentObservationResult(
                    RESIDENT_OBSERVATION_RESULT_SCHEMA,
                    RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                    True,
                    OBSERVATION_FRESH_CYCLE_OK,
                    configured,
                    effective,
                    session_id,
                    source,
                    int(self._now_ms()),
                    scene,
                    {
                        **runtime_summary,
                        "capture_activity": capture_activity,
                        "fresh_cycle_requested": True,
                        "paired_detached_visual_requested": True,
                        "source_identity_checked": True,
                        "source_identity": dict(source_identity),
                        "reused_existing_observation_session": not bool(refreshed),
                        "source_revision_refreshed": bool(refreshed),
                        "second_capture_producer": False,
                    },
                )
                return observation, detached

        # ON_DEMAND uses one bounded observation session.  Observe and detach
        # before closing that same session so the pair cannot cross session or
        # frame generations.
        runtime: Any | None = None
        session_id = ""
        source_identity: dict[str, Any] = {}
        try:
            self._sync_configured_source_identity()
            session_id, runtime, source_identity = self._new_session()
            with self._session_cycle_lock:
                with self._lock:
                    context_generation = self._generation
                scene, detached = self._observe_runtime_with_detached_visual_frame(
                    runtime,
                    session_id=session_id,
                    detached_at_ms=detached_at_ms,
                )
                runtime_summary = self._runtime_summary_now(runtime)
                capture_activity = self._runtime_capture_activity(
                    runtime,
                    resident_low_frequency=False,
                )
            if detached.ok:
                with self._lock:
                    recorded = self._record_observation_locked(
                        scene,
                        lineage=self._runtime_observation_lineage(
                            runtime, scene, session_id=session_id, source_identity=source_identity,
                            context_generation=context_generation,
                        ),
                    )
                    if recorded:
                        self._generation += 1
                        self._last_observation_lineage["observation_context_generation"] = self._generation
                    self._observation_count += 1
                    self._last_error = ""
                self._publish_visual_projection(scene, session_id=session_id)
            else:
                with self._lock:
                    self._last_error = str(detached.reason)
            observation = ResidentObservationResult(
                RESIDENT_OBSERVATION_RESULT_SCHEMA,
                RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                True,
                OBSERVATION_FRESH_CYCLE_OK,
                configured,
                effective,
                session_id,
                source,
                int(self._now_ms()),
                scene,
                {
                    **runtime_summary,
                    "capture_activity": capture_activity,
                    "fresh_cycle_requested": True,
                    "paired_detached_visual_requested": True,
                    "source_identity_checked": True,
                    "source_identity": dict(source_identity),
                    "reused_existing_observation_session": False,
                    "source_revision_refreshed": False,
                    "second_capture_producer": False,
                },
            )
            return observation, detached
        except Exception as exc:
            with self._lock:
                self._invalidate_cached_observation_truth_locked("observation_cycle_failed")
                self._last_error = f"{OBSERVATION_CYCLE_FAILED}: {type(exc).__name__}: {exc}"
            return (
                _observation_failure(OBSERVATION_CYCLE_FAILED, session_id=session_id),
                _visual_failure(VISUAL_FRAME_REFRESH_FAILED, session_id=session_id),
            )
        finally:
            if runtime is not None:
                with self._session_cycle_lock:
                    self._close_runtime(runtime, "resident_paired_visual_on_demand_complete")

    def enter_active_task(self) -> ResidentEnvironmentSnapshot:
        with self._lock:
            if self._closed:
                return self.snapshot()
            self._active_task = True
            self._effective_mode = OBSERVATION_MODE_ACTIVE_TASK
        self._stop_worker_and_session("resident_observation_yield_to_active_task")
        with self._lock:
            self._effective_mode = OBSERVATION_MODE_ACTIVE_TASK
        return self.snapshot()

    def exit_active_task(self) -> ResidentEnvironmentSnapshot:
        with self._lock:
            if self._closed:
                return self.snapshot()
            self._active_task = False
            configured_mode = self._configured_mode
            self._effective_mode = configured_mode
        if configured_mode == OBSERVATION_MODE_LOW_FREQUENCY:
            self._start_worker_if_allowed()
            if not self._await_low_frequency_session_ready():
                with self._lock:
                    if self._closed:
                        reason = OBSERVATION_CONTEXT_CLOSED
                    elif self._active_task:
                        reason = OBSERVATION_DEFERRED_ACTIVE_TASK
                    else:
                        reason = self._last_error or OBSERVATION_SESSION_UNAVAILABLE
                    self._last_error = reason
                raise RuntimeError(reason)
        return self.snapshot()

    def snapshot(self, *, synchronize_lineage: bool = True) -> ResidentEnvironmentSnapshot:
        if synchronize_lineage:
            self._sync_window_target_lineage()
        with self._lock:
            worker = self._worker
            effective = self._effective_mode_locked()
            return ResidentEnvironmentSnapshot(
                schema=RESIDENT_ENVIRONMENT_CONTEXT_SCHEMA,
                contract=RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT,
                configured_mode=self._configured_mode,
                effective_mode=effective,
                source_blueprint_path=str(self._source_path or ""),
                low_frequency_interval_ms=int(self._interval_ms),
                active_task=self._active_task,
                observation_thread_alive=bool(worker is not None and worker.is_alive()),
                active_observation_session_id=self._session_id,
                observation_generation=int(self._generation),
                observation_count=int(self._observation_count),
                configuration_revision=self._configuration_revision,
                last_observation=dict(self._last_observation),
                last_observation_attempt=dict(self._last_observation_attempt),
                current_capture_activity=dict(self._current_capture_activity),
                last_capture_activity=dict(self._last_capture_activity),
                window_target_lineage=dict(self._window_target_lineage),
                last_observation_lineage=dict(self._last_observation_lineage),
                configured_source_identity=dict(self._configured_source_identity),
                active_session_source_identity=dict(self._session_source_identity),
                last_observation_source_identity=dict(self._last_observation_source_identity),
                last_invalidation_reason=self._last_invalidation_reason,
                last_error=self._last_error,
                observation_layer_paths=tuple(
                    item.as_posix() for item in self._observation_layer_paths
                ),
                closed=self._closed,
                runtime_continuity_available=bool(self._runtime_continuity_available),
            )

    def close(self) -> ResidentEnvironmentSnapshot:
        with self._lock:
            if self._closed:
                return self.snapshot()
            self._closed = True
            self._configured_mode = OBSERVATION_MODE_DISABLED
            self._effective_mode = OBSERVATION_MODE_DISABLED
        self._stop_worker_and_session("resident_environment_context_closed")
        return self.snapshot()


__all__ = [
    "RESIDENT_ENVIRONMENT_CONTEXT_SCHEMA",
    "RESIDENT_ENVIRONMENT_CONTEXT_CONTRACT",
    "RESIDENT_OBSERVATION_RESULT_SCHEMA",
    "RESIDENT_DETACHED_VISUAL_FRAME_SCHEMA",
    "RESIDENT_DETACHED_VISUAL_FRAME_CONTRACT",
    "OBSERVATION_MODE_DISABLED",
    "OBSERVATION_MODE_ON_DEMAND",
    "OBSERVATION_MODE_LOW_FREQUENCY",
    "OBSERVATION_MODE_ACTIVE_TASK",
    "OBSERVATION_FRESH_CYCLE_OK",
    "OBSERVATION_SOURCE_IDENTITY_SCHEMA",
    "OBSERVATION_SOURCE_IDENTITY_UNAVAILABLE",
    "OBSERVATION_SOURCE_REVISION_CHANGED_DURING_MATERIALIZATION",
    "OBSERVATION_SESSION_UNAVAILABLE",
    "RESIDENT_OBSERVATION_MODES",
    "OBSERVATION_OK",
    "OBSERVATION_DISABLED",
    "OBSERVATION_DEFERRED_ACTIVE_TASK",
    "OBSERVATION_SOURCE_REQUIRED",
    "OBSERVATION_CAPTURE_NOT_CONFIGURED",
    "OBSERVATION_SESSION_MATERIALIZATION_FAILED",
    "OBSERVATION_CYCLE_FAILED",
    "OBSERVATION_GENERATION_MISMATCH",
    "OBSERVATION_CONTEXT_CLOSED",
    "OBSERVATION_RUNTIME_CONTINUITY_UNAVAILABLE",
    "OBSERVATION_LOW_FREQUENCY_RUNNING",
    "OBSERVATION_SESSION_STOP_TIMEOUT",
    "DEFAULT_LOW_FREQUENCY_INTERVAL_MS",
    "MINIMUM_LOW_FREQUENCY_INTERVAL_MS",
    "ResidentObservationResult",
    "ResidentDetachedVisualFrame",
    "ResidentEnvironmentSnapshot",
    "ResidentEnvironmentContext",
]
