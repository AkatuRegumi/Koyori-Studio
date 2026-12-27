from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import threading
import time
from typing import Any, Mapping

from automation_studio.product_runtime_topology import (
    ProductRuntimeTopology,
    ProductRuntimeTopologyBuilder,
    empty_product_runtime_topology,
)
from automation_studio.product_run_trace import (
    TRACE_STATUS_ACTIVE,
    TRACE_STATUS_CANCELLED,
    TRACE_STATUS_COMPLETED,
    TRACE_STATUS_FAILED,
    ProductRunTrace,
    ProductRunTraceBuilder,
    empty_product_run_trace,
)

PRODUCT_RUN_VIEWMODEL_SCHEMA = "product_run_viewmodel_v0_1"
PRODUCT_RUN_VIEWMODEL_CONTRACT = (
    "canonical_run_ordered_bounded_fail_closed_readonly_projection_v0_1"
)
PRODUCT_RUN_IDENTITY_SCHEMA = "canonical_product_identity_sha256_v0_1"

PROJECTION_DETAIL_ESSENTIAL = "essential"
PROJECTION_DETAIL_DIAGNOSTIC = "diagnostic"
PRODUCT_RUN_PROJECTION_DETAILS = {
    PROJECTION_DETAIL_ESSENTIAL,
    PROJECTION_DETAIL_DIAGNOSTIC,
}

LIFECYCLE_CREATED = "CREATED"
LIFECYCLE_COMPILING = "COMPILING"
LIFECYCLE_MATERIALIZING = "MATERIALIZING"
LIFECYCLE_READY = "READY"
LIFECYCLE_RUNNING = "RUNNING"
LIFECYCLE_PAUSED = "PAUSED"
LIFECYCLE_STOPPING = "STOPPING"
LIFECYCLE_CANCELLED = "CANCELLED"
LIFECYCLE_SUCCEEDED = "SUCCEEDED"
LIFECYCLE_FAILED = "FAILED"

TERMINAL_LIFECYCLE_STATES = {
    LIFECYCLE_CANCELLED,
    LIFECYCLE_SUCCEEDED,
    LIFECYCLE_FAILED,
}

PHASE_PENDING = "pending"
PHASE_ACTIVE = "active"
PHASE_COMPLETED = "completed"
PHASE_FAILED = "failed"
PHASE_NOT_STARTED = "not_started"
PHASE_UNKNOWN = "unknown"

FrozenValue = Any


def utc_timestamp_ms() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def freeze_value(value: Any) -> FrozenValue:
    """Convert arbitrary observation payloads into deeply immutable values.

    ViewModel consumers must never receive references to mutable runtime objects.
    Mapping order is canonicalized by key so snapshots are deterministic.
    """

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return tuple(
            (str(key), freeze_value(item))
            for key, item in sorted(value.items(), key=lambda row: str(row[0]))
        )
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [freeze_value(item) for item in value]
        if isinstance(value, (set, frozenset)):
            return tuple(sorted(items, key=repr))
        return tuple(items)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return freeze_value(to_dict())
        except Exception:
            return repr(value)
    return repr(value)


def thaw_value(value: FrozenValue) -> Any:
    """Detach an existing immutable ViewModel fact; create no new truth."""
    if isinstance(value, tuple):
        if value and all(isinstance(item, tuple) and len(item) == 2
                         and isinstance(item[0], str) for item in value):
            return {key: thaw_value(item) for key, item in value}
        return [thaw_value(item) for item in value]
    return value


def _input_projection_from_service_diagnostics(
    diagnostics: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], bool]:
    source = dict(diagnostics or {})
    generic = dict(source.get("generic_input_product", {}) or {})
    supervised = dict(source.get("supervised_desktop_io", {}) or {})
    atomic = dict(source.get("atomic_input_product", {}) or {})
    projected = generic or supervised or atomic
    cleanup_confirmed = any(
        payload.get("input_clean") is True
        for payload in (generic, supervised, atomic)
        if payload
    )
    return projected, cleanup_confirmed


@dataclass(frozen=True)
class ProductRunPhaseStatus:
    status: str = PHASE_NOT_STARTED
    started_at: str = ""
    finished_at: str = ""
    detail: str = ""


@dataclass(frozen=True)
class ProductRunSubsystemSummary:
    status: str = PHASE_UNKNOWN
    details: tuple[tuple[str, FrozenValue], ...] = ()


@dataclass(frozen=True)
class ProjectedRunFact:
    projection_sequence: int
    observed_at: str
    source_kind: str
    event_origin: str
    event: str
    phase: str
    state: str
    detail: str
    source_run_id: str
    node_id: str
    tick_index: int
    source_sequence: int | None = None
    source_timestamp: str = ""


@dataclass(frozen=True)
class ProductRunViewModel:
    schema: str
    contract: str
    revision: int
    run_id: str
    source_blueprint_path: str
    blueprint_identity_schema: str
    blueprint_identity: str
    plan_identity_schema: str
    plan_identity: str
    project_name: str
    entry_node: str
    lifecycle_state: str
    accepted_at: str
    started_at: str
    updated_at: str
    terminal_at: str
    terminal_reason: str
    compile_status: ProductRunPhaseStatus
    materialization_status: ProductRunPhaseStatus
    runner_status: ProductRunPhaseStatus
    controller_summary: ProductRunSubsystemSummary
    capture_summary: ProductRunSubsystemSummary
    perception_summary: ProductRunSubsystemSummary
    model_summary: ProductRunSubsystemSummary
    input_ownership_summary: ProductRunSubsystemSummary
    latest_scene_state_summary: ProductRunSubsystemSummary
    latest_events: tuple[ProjectedRunFact, ...]
    dropped_event_count: int
    run_trace: ProductRunTrace
    runtime_topology: ProductRuntimeTopology
    result_summary: tuple[tuple[str, FrozenValue], ...]
    receipt_summary: tuple[tuple[str, FrozenValue], ...]
    task_progress: tuple[tuple[str, FrozenValue], ...] = ()
    source_blueprint_sha256: str = ""

    @property
    def terminal(self) -> bool:
        return self.lifecycle_state in TERMINAL_LIFECYCLE_STATES


class ProductRunViewStore:
    """Thread-safe latest-snapshot store with terminal-once semantics.

    The store has no execution capability. It owns neither RunControl nor Runner;
    it only accepts immutable snapshots for one canonical run_id.
    """

    def __init__(self, initial: ProductRunViewModel) -> None:
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._snapshot = initial
        self._live_progress = None
        self._rejected_update_count = 0
        self._run_id = initial.run_id
        # Producer receipts share the existing bounded application run record.
        # They do not mutate its terminal-once execution snapshot.
        self._verification_baseline: Any = None
        self._postcondition_evidence: list[Any] = []

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def rejected_update_count(self) -> int:
        with self._lock:
            return self._rejected_update_count

    def record_progress(self, progress):
        with self._lock:
            self._live_progress = progress

    def snapshot(self, *, include_progress=False) -> ProductRunViewModel:
        with self._lock:
            if include_progress and self._live_progress and not self._snapshot.terminal:
                from time import monotonic
                progress = dict(self._live_progress)
                progress["elapsed_ms"] = int((monotonic() - progress.pop("started_monotonic")) * 1000)
                return replace(self._snapshot, task_progress=freeze_value(progress))
            return self._snapshot

    def _pin_verification_baseline(self, scene: Mapping[str, Any]) -> None:
        with self._lock:
            if self._snapshot.terminal or self._verification_baseline is not None:
                raise ValueError("CAUSAL_BASELINE_ADMISSION_REQUIRED")
            self._verification_baseline = freeze_value(scene)

    def _retain_postcondition_evidence(self, baseline: Mapping[str, Any], evidence: Mapping[str, Any]) -> None:
        with self._lock:
            if (not self._snapshot.terminal or self._verification_baseline is None
                or freeze_value(baseline) != self._verification_baseline):
                raise ValueError("CAUSAL_BASELINE_OWNER_MISMATCH")
            frozen = freeze_value(evidence)
            if frozen not in self._postcondition_evidence:
                self._postcondition_evidence.append(frozen)
                del self._postcondition_evidence[:-8]

    def revalidate_postcondition_evidence(self, evidence: Mapping[str, Any]) -> None:
        with self._lock:
            if freeze_value(evidence) not in self._postcondition_evidence:
                raise ValueError("CAUSAL_VERIFICATION_PRODUCER_RECEIPT_REQUIRED")

    def publish(self, snapshot: ProductRunViewModel) -> bool:
        with self._cond:
            current = self._snapshot
            if snapshot.run_id != self._run_id:
                self._rejected_update_count += 1
                return False
            if current.terminal:
                self._rejected_update_count += 1
                return False
            if snapshot.revision <= current.revision:
                self._rejected_update_count += 1
                return False
            self._snapshot = snapshot
            self._cond.notify_all()
            return True

    def wait_for_revision(self, revision: int, timeout: float | None = None) -> ProductRunViewModel:
        deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while self._snapshot.revision <= int(revision):
                if deadline is None:
                    self._cond.wait()
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
            return self._snapshot


class ProductRunViewProjector:
    """Pure projection of canonical service/product-host/Runner facts."""

    def __init__(
        self,
        *,
        run_id: str,
        source_blueprint_path: str,
        event_capacity: int = 64,
        store: ProductRunViewStore | None = None,
        projection_detail: str = PROJECTION_DETAIL_DIAGNOSTIC,
    ) -> None:
        accepted_at = utc_timestamp_ms()
        initial = ProductRunViewModel(
            schema=PRODUCT_RUN_VIEWMODEL_SCHEMA,
            contract=PRODUCT_RUN_VIEWMODEL_CONTRACT,
            revision=0,
            run_id=str(run_id),
            source_blueprint_path=str(source_blueprint_path),
            blueprint_identity_schema=PRODUCT_RUN_IDENTITY_SCHEMA,
            blueprint_identity="",
            plan_identity_schema=PRODUCT_RUN_IDENTITY_SCHEMA,
            plan_identity="",
            project_name="",
            entry_node="",
            lifecycle_state=LIFECYCLE_CREATED,
            accepted_at=accepted_at,
            started_at="",
            updated_at=accepted_at,
            terminal_at="",
            terminal_reason="",
            compile_status=ProductRunPhaseStatus(status=PHASE_PENDING),
            materialization_status=ProductRunPhaseStatus(status=PHASE_NOT_STARTED),
            runner_status=ProductRunPhaseStatus(status=PHASE_NOT_STARTED),
            controller_summary=ProductRunSubsystemSummary(),
            capture_summary=ProductRunSubsystemSummary(),
            perception_summary=ProductRunSubsystemSummary(),
            model_summary=ProductRunSubsystemSummary(),
            input_ownership_summary=ProductRunSubsystemSummary(),
            latest_scene_state_summary=ProductRunSubsystemSummary(),
            latest_events=(),
            dropped_event_count=0,
            run_trace=empty_product_run_trace(str(run_id)),
            runtime_topology=empty_product_runtime_topology(str(run_id)),
            result_summary=(),
            receipt_summary=(),
        )
        if store is not None and store.run_id != str(run_id):
            raise ValueError("ProductRunViewStore run_id mismatch")
        self.store = store or ProductRunViewStore(initial)
        if store is not None:
            current = store.snapshot()
            if current.revision != 0 or current.run_id != initial.run_id:
                raise ValueError("ProductRunViewStore must contain a fresh revision-0 snapshot")
        self._event_capacity = max(1, int(event_capacity or 1))
        detail = str(projection_detail or PROJECTION_DETAIL_ESSENTIAL).strip().lower()
        if detail not in PRODUCT_RUN_PROJECTION_DETAILS:
            raise ValueError(f"unsupported product run projection detail: {detail!r}")
        self._projection_detail = detail
        self._projection_sequence = 0
        self._trace = ProductRunTraceBuilder(
            run_id=str(run_id),
            capacity=max(128, int(event_capacity or 1) * 16),
        )
        self._topology = ProductRuntimeTopologyBuilder(run_id=str(run_id))
        self._lock = threading.RLock()

    @property
    def projection_detail(self) -> str:
        return self._projection_detail

    @property
    def detailed_projection_enabled(self) -> bool:
        return self._projection_detail == PROJECTION_DETAIL_DIAGNOSTIC

    def snapshot(self) -> ProductRunViewModel:
        return self.store.snapshot()

    def _publish(self, **changes: Any) -> bool:
        with self._lock:
            current = self.store.snapshot()
            if current.terminal:
                # Exercise store rejection so late update diagnostics stay visible.
                return self.store.publish(replace(current, revision=current.revision + 1))
            now = utc_timestamp_ms()
            next_snapshot = replace(
                current,
                revision=current.revision + 1,
                updated_at=now,
                **changes,
            )
            return self.store.publish(next_snapshot)

    def _append_fact(
        self,
        *,
        source_kind: str,
        event_origin: str,
        event: str,
        phase: str = "",
        state: str = "",
        detail: str = "",
        source_run_id: str = "",
        node_id: str = "",
        tick_index: int = 0,
        source_sequence: int | None = None,
        source_timestamp: str = "",
    ) -> tuple[ProjectedRunFact, ...]:
        current = self.store.snapshot()
        self._projection_sequence += 1
        fact = ProjectedRunFact(
            projection_sequence=self._projection_sequence,
            observed_at=utc_timestamp_ms(),
            source_kind=str(source_kind),
            event_origin=str(event_origin),
            event=str(event),
            phase=str(phase),
            state=str(state),
            detail=str(detail),
            source_run_id=str(source_run_id or current.run_id),
            node_id=str(node_id),
            tick_index=int(tick_index or 0),
            source_sequence=(None if source_sequence is None else int(source_sequence)),
            source_timestamp=str(source_timestamp or ""),
        )
        items = (*current.latest_events, fact)
        if len(items) <= self._event_capacity:
            return items
        return items[-self._event_capacity :]

    def record_phase(
        self,
        *,
        event: str,
        phase: str,
        lifecycle_state: str,
        detail: str = "",
        phase_status: str = PHASE_ACTIVE,
    ) -> bool:
        now = utc_timestamp_ms()
        current = self.store.snapshot()
        trace_status = {
            PHASE_ACTIVE: TRACE_STATUS_ACTIVE,
            PHASE_COMPLETED: TRACE_STATUS_COMPLETED,
            PHASE_FAILED: TRACE_STATUS_FAILED,
        }.get(phase_status, TRACE_STATUS_ACTIVE)
        self._trace.record_phase(
            event=event,
            phase=phase,
            status=trace_status,
            state=lifecycle_state,
            detail=detail,
        )
        self._topology.record_phase(
            event=event,
            phase=phase,
            status=phase_status,
            detail=detail,
        )
        compile_status = current.compile_status
        materialization_status = current.materialization_status
        runner_status = current.runner_status
        if phase == "compile":
            compile_status = ProductRunPhaseStatus(
                status=phase_status,
                started_at=(
                    compile_status.started_at or now
                    if phase_status in {PHASE_ACTIVE, PHASE_COMPLETED, PHASE_FAILED}
                    else compile_status.started_at
                ),
                finished_at=(now if phase_status in {PHASE_COMPLETED, PHASE_FAILED} else ""),
                detail=str(detail),
            )
        elif phase == "materialization":
            materialization_status = ProductRunPhaseStatus(
                status=phase_status,
                started_at=(
                    materialization_status.started_at or now
                    if phase_status in {PHASE_ACTIVE, PHASE_COMPLETED, PHASE_FAILED}
                    else materialization_status.started_at
                ),
                finished_at=(now if phase_status in {PHASE_COMPLETED, PHASE_FAILED} else ""),
                detail=str(detail),
            )
        elif phase == "runner":
            runner_status = ProductRunPhaseStatus(
                status=phase_status,
                started_at=(
                    runner_status.started_at or now
                    if phase_status in {PHASE_ACTIVE, PHASE_COMPLETED, PHASE_FAILED}
                    else runner_status.started_at
                ),
                finished_at=(now if phase_status in {PHASE_COMPLETED, PHASE_FAILED} else ""),
                detail=str(detail),
            )
        events = self._append_fact(
            source_kind="phase_fact",
            event_origin="canonical_product_run_service",
            event=event,
            phase=phase,
            state=lifecycle_state,
            detail=detail,
            source_run_id=current.run_id,
        )
        dropped = max(0, self._projection_sequence - len(events))
        return self._publish(
            lifecycle_state=lifecycle_state,
            started_at=(current.started_at or (now if lifecycle_state == LIFECYCLE_RUNNING else "")),
            compile_status=compile_status,
            materialization_status=materialization_status,
            runner_status=runner_status,
            latest_events=events,
            dropped_event_count=dropped,
            run_trace=self._trace.snapshot(),
            runtime_topology=self._topology.snapshot(),
        )

    def set_compiled_identity(
        self,
        *,
        source_blueprint_sha256: str = "",
        blueprint_identity: str,
        plan_identity: str,
        project_name: str,
        entry_node: str,
    ) -> bool:
        self._topology.set_compiled_identity(
            blueprint_identity=blueprint_identity,
            plan_identity=plan_identity,
            project_name=project_name,
            entry_node=entry_node,
        )
        return self._publish(
            source_blueprint_sha256=source_blueprint_sha256,
            blueprint_identity=str(blueprint_identity),
            plan_identity=str(plan_identity),
            project_name=str(project_name),
            entry_node=str(entry_node),
        )

    def record_runtime_event(self, payload: Mapping[str, Any]) -> bool:
        # ProductRunTrace is a bounded product audit contract, not a detailed
        # ViewModel/Topology diagnostic surface.  Always retain the audit fact
        # before the essential-projection early return; detailed projection
        # remains explicitly opt-in below.
        self._trace.record_runtime_event(payload)
        if progress := payload.get("task_progress"):
            self.store.record_progress(progress)
        event = str(payload.get("event", "") or "")
        state = str(payload.get("state", "") or "")
        current = self.store.snapshot()
        lifecycle = current.lifecycle_state
        runner_status = current.runner_status
        if event == "run_started":
            lifecycle = LIFECYCLE_RUNNING
            runner_status = ProductRunPhaseStatus(
                status=PHASE_ACTIVE,
                started_at=runner_status.started_at or utc_timestamp_ms(),
                detail="unique Runner started",
            )
        elif state == "paused":
            lifecycle = LIFECYCLE_PAUSED
        elif state == "stopping":
            lifecycle = LIFECYCLE_STOPPING
        elif state == "cancelled":
            # A Runner/control cancellation observation is not the canonical
            # terminal commit. Keep the projection non-terminal until the
            # final Result/Receipt pair is available.
            lifecycle = LIFECYCLE_STOPPING
        if not self.detailed_projection_enabled:
            if lifecycle == current.lifecycle_state and runner_status == current.runner_status:
                return False
            now = utc_timestamp_ms()
            return self._publish(
                lifecycle_state=lifecycle,
                started_at=(current.started_at or (now if lifecycle == LIFECYCLE_RUNNING else "")),
                runner_status=runner_status,
                run_trace=self._trace.snapshot(),
            )
        now = utc_timestamp_ms()

        self._topology.record_runtime_event(payload)
        facts = self._append_fact(
            source_kind="runtime_event",
            event_origin=str(payload.get("event_origin", "unique_runtime_plan_runner") or ""),
            event=event,
            phase=str(payload.get("phase", "runner") or "runner"),
            state=state,
            detail=str(payload.get("detail", "") or ""),
            source_run_id=str(payload.get("run_id", self.store.run_id) or self.store.run_id),
            node_id=str(payload.get("node_id", "") or ""),
            tick_index=int(payload.get("tick_index", 0) or 0),
            source_sequence=(
                int(payload.get("sequence")) if payload.get("sequence") is not None else None
            ),
            source_timestamp=str(payload.get("timestamp", "") or ""),
        )
        dropped = max(0, self._projection_sequence - len(facts))
        return self._publish(
            lifecycle_state=lifecycle,
            started_at=(current.started_at or (now if lifecycle == LIFECYCLE_RUNNING else "")),
            runner_status=runner_status,
            latest_events=facts,
            dropped_event_count=dropped,
            run_trace=self._trace.snapshot(),
            runtime_topology=self._topology.snapshot(),
        )

    def record_capture_materialized(self, payload: Mapping[str, Any]) -> bool:
        """Project already-materialized capture identity without execution authority."""

        details = dict(payload or {})
        if not details:
            return False
        current = self.store.snapshot()
        facts = self._append_fact(
            source_kind="capture_materialization_fact",
            event_origin="blueprint_product_host",
            event="product_capture_materialized",
            phase="materialization",
            state=current.lifecycle_state,
            detail=str(
                dict(details.get("capture_activity", {}) or {}).get("profile", "")
            ),
            source_run_id=current.run_id,
        )
        dropped = max(0, self._projection_sequence - len(facts))
        return self._publish(
            capture_summary=ProductRunSubsystemSummary(
                status=PHASE_ACTIVE,
                details=freeze_value(details),
            ),
            latest_events=facts,
            dropped_event_count=dropped,
        )

    def record_control_event(self, payload: Mapping[str, Any]) -> bool:
        # RunControl facts participate in the same bounded audit trace even
        # when detailed live projection is detached.
        self._trace.record_control_event(payload)
        event = str(payload.get("event", "") or "")
        source_state = str(payload.get("state", "") or "")
        current = self.store.snapshot()
        lifecycle = current.lifecycle_state
        if event in {"pause_requested", "pause_wait"} or source_state == "paused":
            lifecycle = LIFECYCLE_PAUSED
        elif event == "resumed" or source_state == "running":
            lifecycle = LIFECYCLE_RUNNING
        elif event in {"stop_requested", "cancel_requested"} or source_state in {"stopping", "cancelled"}:
            lifecycle = LIFECYCLE_STOPPING
        if not self.detailed_projection_enabled:
            if lifecycle == current.lifecycle_state:
                return False
            return self._publish(
                lifecycle_state=lifecycle,
                run_trace=self._trace.snapshot(),
            )

        self._topology.record_control_event(payload)
        facts = self._append_fact(
            source_kind="run_control_event",
            event_origin="run_control",
            event=event,
            phase="control",
            state=source_state,
            detail=str(payload.get("detail", "") or ""),
            source_run_id=self.store.run_id,
            node_id=str(payload.get("node_id", "") or ""),
            tick_index=int(payload.get("tick_index", 0) or 0),
            source_sequence=(
                int(payload.get("sequence")) if payload.get("sequence") is not None else None
            ),
            source_timestamp=str(payload.get("timestamp", "") or ""),
        )
        dropped = max(0, self._projection_sequence - len(facts))
        return self._publish(
            lifecycle_state=lifecycle,
            latest_events=facts,
            dropped_event_count=dropped,
            run_trace=self._trace.snapshot(),
            runtime_topology=self._topology.snapshot(),
        )

    def record_terminal(
        self,
        *,
        lifecycle_state: str,
        terminal_reason: str,
        result_summary: Mapping[str, Any] | None = None,
        receipt_summary: Mapping[str, Any] | None = None,
        service_diagnostics: Mapping[str, Any] | None = None,
        runtime_topology_result: Mapping[str, Any] | None = None,
        runner_status: str = PHASE_COMPLETED,
    ) -> bool:
        now = utc_timestamp_ms()
        current = self.store.snapshot()
        diagnostics = dict(service_diagnostics or {})
        input_product, _ = _input_projection_from_service_diagnostics(diagnostics)
        receipt_payload = dict(receipt_summary or {})
        cleanup = dict(receipt_payload.get("terminal_cleanup_receipt", {}) or {})
        input_cleanup_confirmed = (
            cleanup.get("cleanup_complete") is True
            and cleanup.get("terminal_input_release_confirmed") is True
        )
        result_payload = dict(result_summary or {})
        receipt_phase = str(receipt_payload.get("phase", "") or "")
        failure_phase = (
            receipt_phase
            if receipt_phase in {"compile", "materialization"}
            else ("" if lifecycle_state == LIFECYCLE_SUCCEEDED else "runner")
        )
        self._trace.record_terminal(
            lifecycle_state=lifecycle_state,
            terminal_reason=terminal_reason,
            failure_phase=failure_phase,
            result_summary=result_payload,
            receipt_summary=receipt_payload,
            input_cleanup_confirmed=input_cleanup_confirmed,
        )
        self._topology.record_terminal(
            lifecycle_state=lifecycle_state,
            terminal_reason=terminal_reason,
            service_diagnostics=diagnostics,
            runtime_result=dict(runtime_topology_result or {}),
        )
        capture = dict(diagnostics.get("capture_backend_product", {}) or {})
        perception = dict(capture.get("perception", {}) or {})
        model = dict(diagnostics.get("approved_model_runtime", {}) or {})
        controller = dict(diagnostics.get("controller_product", {}) or {})
        scene_summary: dict[str, Any] = {}
        if perception:
            for key in (
                "scene_state_count",
                "last_scene_state_id",
                "last_frame_id",
                "active_lease_count",
            ):
                if key in perception:
                    scene_summary[key] = perception[key]
        events = self._append_fact(
            source_kind="terminal_fact",
            event_origin="canonical_product_run_service",
            event="product_run_terminal",
            phase="terminal",
            state=lifecycle_state,
            detail=terminal_reason,
            source_run_id=current.run_id,
        )
        dropped = max(0, self._projection_sequence - len(events))
        terminal_snapshot = replace(
            current,
            revision=current.revision + 1,
            lifecycle_state=lifecycle_state,
            updated_at=now,
            terminal_at=now,
            terminal_reason=str(terminal_reason),
            runner_status=ProductRunPhaseStatus(
                status=runner_status,
                started_at=current.runner_status.started_at,
                finished_at=now,
                detail=str(terminal_reason),
            ),
            controller_summary=ProductRunSubsystemSummary(
                status=(PHASE_COMPLETED if controller else PHASE_NOT_STARTED),
                details=freeze_value(controller),
            ),
            capture_summary=ProductRunSubsystemSummary(
                status=(PHASE_COMPLETED if capture else PHASE_NOT_STARTED),
                details=freeze_value(capture),
            ),
            perception_summary=ProductRunSubsystemSummary(
                status=(PHASE_COMPLETED if perception else PHASE_NOT_STARTED),
                details=freeze_value(perception),
            ),
            model_summary=ProductRunSubsystemSummary(
                status=(PHASE_COMPLETED if model else PHASE_NOT_STARTED),
                details=freeze_value(model),
            ),
            input_ownership_summary=ProductRunSubsystemSummary(
                status=(PHASE_COMPLETED if input_product else PHASE_NOT_STARTED),
                details=freeze_value(input_product),
            ),
            latest_scene_state_summary=ProductRunSubsystemSummary(
                status=(PHASE_COMPLETED if scene_summary else PHASE_UNKNOWN),
                details=freeze_value(scene_summary),
            ),
            latest_events=events,
            dropped_event_count=dropped,
            run_trace=self._trace.snapshot(),
            runtime_topology=self._topology.snapshot(),
            result_summary=freeze_value(result_payload),
            receipt_summary=freeze_value(receipt_payload),
        )
        return self.store.publish(terminal_snapshot)


def create_product_run_view_store(
    *,
    run_id: str,
    source_blueprint_path: str,
) -> ProductRunViewStore:
    projector = ProductRunViewProjector(
        run_id=run_id,
        source_blueprint_path=source_blueprint_path,
    )
    return projector.store


__all__ = [
    "PRODUCT_RUN_VIEWMODEL_SCHEMA",
    "PRODUCT_RUN_VIEWMODEL_CONTRACT",
    "PRODUCT_RUN_IDENTITY_SCHEMA",
    "PROJECTION_DETAIL_ESSENTIAL",
    "PROJECTION_DETAIL_DIAGNOSTIC",
    "PRODUCT_RUN_PROJECTION_DETAILS",
    "LIFECYCLE_CREATED",
    "LIFECYCLE_COMPILING",
    "LIFECYCLE_MATERIALIZING",
    "LIFECYCLE_READY",
    "LIFECYCLE_RUNNING",
    "LIFECYCLE_PAUSED",
    "LIFECYCLE_STOPPING",
    "LIFECYCLE_CANCELLED",
    "LIFECYCLE_SUCCEEDED",
    "LIFECYCLE_FAILED",
    "TERMINAL_LIFECYCLE_STATES",
    "ProductRunPhaseStatus",
    "ProductRunSubsystemSummary",
    "ProjectedRunFact",
    "ProductRunTrace",
    "ProductRuntimeTopology",
    "ProductRunViewModel",
    "ProductRunViewStore",
    "ProductRunViewProjector",
    "create_product_run_view_store",
    "freeze_value",
    "thaw_value",
    "utc_timestamp_ms",
]
