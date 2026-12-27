from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Mapping

from automation_studio.product_run_trace import ProductRunTraceEntry
from automation_studio.product_run_viewmodel import ProductRunViewModel
from automation_studio.product_runtime_topology import (
    FRESHNESS_STALE,
    RuntimeTopologyNode,
    TOPOLOGY_STATUS_ACTIVE,
    TOPOLOGY_STATUS_CANCELLED,
    TOPOLOGY_STATUS_COMPLETED,
    TOPOLOGY_STATUS_FAILED,
    TOPOLOGY_STATUS_MATERIALIZING,
    TOPOLOGY_STATUS_PLANNED,
    TOPOLOGY_STATUS_READY,
    TOPOLOGY_STATUS_UNAVAILABLE,
    TOPOLOGY_STATUS_UNKNOWN,
)

from .project_navigation import ModuleKind, ProjectSpaceViewModel, module_view_by_id
from .spatial_projection_truth import (
    FactAvailability,
    RuntimePresentationContext,
    RuntimeProjectionBinding,
    RuntimeProjectionBindingKind,
    RuntimeProjectionBindingSnapshot,
    RuntimeProjectionDiagnostic,
    build_runtime_projection_bindings,
    runtime_presentation_context,
    topology_node_binding,
    trace_entry_module_kind,
)
from .spatial_visual_layering import (
    RuntimeFactLayer,
    RuntimeVisualState,
    runtime_fact_layer_for_source,
    runtime_visual_state_for_fact,
)

SPATIAL_RUNTIME_OVERLAY_SCHEMA = "spatial_runtime_overlay_v0_2"
SPATIAL_RUNTIME_OVERLAY_CONTRACT = (
    "readonly_authoritative_single_run_structured_fact_layer_and_anchor_projection_v0_2"
)
SPATIAL_RUNTIME_OVERLAY_SEMANTICS = "READONLY_RUNTIME_PROJECTION"


class SpatialRuntimeChannel(str, Enum):
    PROJECT_ACTIVITY = "PROJECT_ACTIVITY"
    EVIDENCE = "EVIDENCE"
    INTENT = "INTENT"
    CONTROL = "CONTROL"
    RESULT = "RESULT"


class SpatialRuntimeState(str, Enum):
    IDLE = "IDLE"
    WAITING = "WAITING"
    WAITING_FOR_INPUT = "WAITING_FOR_INPUT"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    SUCCEEDED = "SUCCEEDED"
    CANCELLED = "CANCELLED"
    PREEMPTED = "PREEMPTED"
    STALE = "STALE"
    REFUSED = "REFUSED"
    INVALID = "INVALID"
    FAILED = "FAILED"


_STATE_PRIORITY: Mapping[SpatialRuntimeState, int] = {
    SpatialRuntimeState.IDLE: 0,
    SpatialRuntimeState.WAITING: 1,
    SpatialRuntimeState.WAITING_FOR_INPUT: 2,
    SpatialRuntimeState.SUCCEEDED: 3,
    SpatialRuntimeState.CANCELLED: 4,
    SpatialRuntimeState.PREEMPTED: 5,
    SpatialRuntimeState.ACTIVE: 6,
    SpatialRuntimeState.PAUSED: 7,
    SpatialRuntimeState.STALE: 8,
    SpatialRuntimeState.REFUSED: 9,
    SpatialRuntimeState.INVALID: 10,
    SpatialRuntimeState.FAILED: 11,
}

_OBSERVATION_NODE_KINDS = frozenset(
    {
        "capture_source", "capture_backend", "frame_bus", "frame_lease",
        "observer_registry", "observer", "detection_bus", "evidence_resolver",
        "resolved_evidence", "scene_state", "scene_state_provider",
    }
)


@dataclass(frozen=True, slots=True)
class SpatialRuntimeEntityProjection:
    visual_entity_id: str
    project_id: str
    module_id: str
    channel: SpatialRuntimeChannel
    state: SpatialRuntimeState
    label: str
    detail: str
    run_id: str
    source_kind: str
    source_identity: str
    source_revision: int
    fact_layer: RuntimeFactLayer | None = None
    visual_state: RuntimeVisualState | None = None
    binding_kind: RuntimeProjectionBindingKind = RuntimeProjectionBindingKind.MODULE_ANCHOR
    diagnostic_code: str = ""
    semantics: str = SPATIAL_RUNTIME_OVERLAY_SEMANTICS
    readonly: bool = True
    authoritative: bool = True

    def __post_init__(self) -> None:
        if self.semantics != SPATIAL_RUNTIME_OVERLAY_SEMANTICS:
            raise ValueError("runtime overlay entities must remain read-only projections")
        if not self.readonly or not self.authoritative:
            raise ValueError("runtime overlay entities cannot own or infer runtime facts")
        if not self.run_id or not self.source_kind or not self.source_identity:
            raise ValueError("runtime overlay entities require authoritative source identity")
        if self.fact_layer is None:
            object.__setattr__(self, "fact_layer", runtime_fact_layer_for_source(self.source_kind))
        if self.visual_state is None:
            object.__setattr__(self, "visual_state", runtime_visual_state_for_fact(self.state))


@dataclass(frozen=True, slots=True)
class SpatialRuntimePathProjection:
    path_id: str
    project_id: str
    source_visual_entity_id: str
    target_visual_entity_id: str
    channel: SpatialRuntimeChannel
    state: SpatialRuntimeState
    label: str
    detail: str
    run_id: str
    source_kind: str
    source_identity: str
    source_sequence: int
    fact_layer: RuntimeFactLayer | None = None
    visual_state: RuntimeVisualState | None = None
    semantics: str = SPATIAL_RUNTIME_OVERLAY_SEMANTICS
    readonly: bool = True
    authoritative: bool = True

    def __post_init__(self) -> None:
        if self.semantics != SPATIAL_RUNTIME_OVERLAY_SEMANTICS:
            raise ValueError("runtime overlay paths must remain read-only projections")
        if not self.readonly or not self.authoritative:
            raise ValueError("runtime overlay paths cannot own or infer runtime facts")
        if not self.run_id or not self.source_kind or not self.source_identity:
            raise ValueError("runtime overlay paths require authoritative source identity")
        if self.fact_layer is None:
            object.__setattr__(self, "fact_layer", runtime_fact_layer_for_source(self.source_kind))
        if self.visual_state is None:
            object.__setattr__(self, "visual_state", runtime_visual_state_for_fact(self.state))


@dataclass(frozen=True, slots=True)
class SpatialRuntimeOverlaySnapshot:
    schema: str
    contract: str
    project_id: str
    document_id: str
    run_id: str
    view_revision: int
    trace_revision: int
    topology_revision: int
    terminal: bool
    terminal_reason: str
    accepted: bool
    rejection_reason: str
    entities: tuple[SpatialRuntimeEntityProjection, ...]
    paths: tuple[SpatialRuntimePathProjection, ...]
    presentation_context: RuntimePresentationContext | None = None
    binding_snapshot: RuntimeProjectionBindingSnapshot | None = None
    diagnostics: tuple[RuntimeProjectionDiagnostic, ...] = ()
    semantics: str = SPATIAL_RUNTIME_OVERLAY_SEMANTICS

    def __post_init__(self) -> None:
        if self.schema != SPATIAL_RUNTIME_OVERLAY_SCHEMA:
            raise ValueError("unexpected spatial runtime overlay schema")
        if self.contract != SPATIAL_RUNTIME_OVERLAY_CONTRACT:
            raise ValueError("unexpected spatial runtime overlay contract")
        if self.semantics != SPATIAL_RUNTIME_OVERLAY_SEMANTICS:
            raise ValueError("spatial runtime overlay semantics must remain read-only")
        if self.accepted and (not self.project_id or not self.document_id or not self.run_id):
            raise ValueError("accepted runtime overlay requires project/document/run identity")
        if self.accepted:
            if self.presentation_context is None or self.binding_snapshot is None:
                raise ValueError("accepted runtime overlay requires context and binding snapshot")
            if self.presentation_context.run_id != self.run_id:
                raise ValueError("runtime overlay presentation context run mismatch")

    @property
    def project_entity(self) -> SpatialRuntimeEntityProjection | None:
        visual_id = f"spatial:project:{self.project_id}"
        return next((item for item in self.entities if item.visual_entity_id == visual_id), None)

    def entity_for_module(self, module_id: str) -> SpatialRuntimeEntityProjection | None:
        return next((item for item in self.entities if item.module_id == str(module_id)), None)

    @property
    def runtime_micro_entities(self) -> tuple[SpatialRuntimeEntityProjection, ...]:
        return tuple(
            item for item in self.entities
            if item.binding_kind in {
                RuntimeProjectionBindingKind.RUNTIME_MICRO_NODE,
                RuntimeProjectionBindingKind.UNMAPPED,
            }
        )


@dataclass(frozen=True, slots=True)
class _SourceProjection:
    module_kind: ModuleKind
    state: SpatialRuntimeState
    channel: SpatialRuntimeChannel
    label: str
    detail: str
    source_kind: str
    source_identity: str
    source_revision: int
    fact_layer: RuntimeFactLayer
    visual_state: RuntimeVisualState


def rejected_spatial_runtime_overlay(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    *,
    document_id: str,
    reason: str,
) -> SpatialRuntimeOverlaySnapshot:
    return SpatialRuntimeOverlaySnapshot(
        schema=SPATIAL_RUNTIME_OVERLAY_SCHEMA,
        contract=SPATIAL_RUNTIME_OVERLAY_CONTRACT,
        project_id=project.identity.project_id,
        document_id=str(document_id or ""),
        run_id=str(view.run_id or ""),
        view_revision=max(0, int(view.revision)),
        trace_revision=max(0, int(view.run_trace.revision)),
        topology_revision=max(0, int(view.runtime_topology.revision)),
        terminal=bool(view.terminal),
        terminal_reason=str(view.terminal_reason or ""),
        accepted=False,
        rejection_reason=str(reason or "runtime_overlay_rejected"),
        entities=(),
        paths=(),
    )


def _module_id(project: ProjectSpaceViewModel, kind: ModuleKind) -> str:
    expected = f"{project.identity.project_id}:{kind.value}"
    module = module_view_by_id(project, expected)
    return module.identity.module_id if module is not None else ""


def _module_visual_id(module_id: str) -> str:
    return f"spatial:module:{module_id}"


def _lifecycle_state(value: str) -> SpatialRuntimeState:
    state = str(value or "").upper()
    if state in {"RUNNING", "MATERIALIZING", "COMPILING", "READY", "CREATED"}:
        return SpatialRuntimeState.ACTIVE if state == "RUNNING" else SpatialRuntimeState.WAITING
    exact = {
        "PAUSED": SpatialRuntimeState.PAUSED,
        "SUCCEEDED": SpatialRuntimeState.SUCCEEDED,
        "CANCELLED": SpatialRuntimeState.CANCELLED,
        "STOPPING": SpatialRuntimeState.CANCELLED,
        "STOPPED": SpatialRuntimeState.CANCELLED,
        "FAILED": SpatialRuntimeState.FAILED,
    }
    return exact.get(state, SpatialRuntimeState.IDLE)


def _topology_state(value: str) -> SpatialRuntimeState:
    status = str(value or "").lower()
    if status in {TOPOLOGY_STATUS_ACTIVE, TOPOLOGY_STATUS_MATERIALIZING}:
        return SpatialRuntimeState.ACTIVE
    if status in {TOPOLOGY_STATUS_PLANNED, TOPOLOGY_STATUS_READY, TOPOLOGY_STATUS_UNKNOWN}:
        return SpatialRuntimeState.WAITING
    exact = {
        TOPOLOGY_STATUS_COMPLETED: SpatialRuntimeState.SUCCEEDED,
        TOPOLOGY_STATUS_CANCELLED: SpatialRuntimeState.CANCELLED,
        TOPOLOGY_STATUS_UNAVAILABLE: SpatialRuntimeState.INVALID,
        TOPOLOGY_STATUS_FAILED: SpatialRuntimeState.FAILED,
    }
    return exact.get(status, SpatialRuntimeState.IDLE)


def _trace_state(entry: ProductRunTraceEntry) -> SpatialRuntimeState:
    """Use only exact structured trace fields; never parse detail/label prose."""

    for value in (entry.state, entry.outcome):
        key = str(value or "").strip().upper()
        exact = {
            "WAITING": SpatialRuntimeState.WAITING,
            "WAITING_FOR_INPUT": SpatialRuntimeState.WAITING_FOR_INPUT,
            "ACTIVE": SpatialRuntimeState.ACTIVE,
            "RUNNING": SpatialRuntimeState.ACTIVE,
            "PAUSED": SpatialRuntimeState.PAUSED,
            "SUCCEEDED": SpatialRuntimeState.SUCCEEDED,
            "SUCCESS": SpatialRuntimeState.SUCCEEDED,
            "COMPLETED": SpatialRuntimeState.SUCCEEDED,
            "RESOLVED": SpatialRuntimeState.SUCCEEDED,
            "CANCELLED": SpatialRuntimeState.CANCELLED,
            "STOPPED": SpatialRuntimeState.CANCELLED,
            "PREEMPTED": SpatialRuntimeState.PREEMPTED,
            "STALE": SpatialRuntimeState.STALE,
            "REFUSED": SpatialRuntimeState.REFUSED,
            "DENIED": SpatialRuntimeState.REFUSED,
            "INVALID": SpatialRuntimeState.INVALID,
            "UNAVAILABLE": SpatialRuntimeState.INVALID,
            "FAILED": SpatialRuntimeState.FAILED,
            "ERROR": SpatialRuntimeState.FAILED,
        }
        if key in exact:
            return exact[key]
    event = str(entry.event or "").strip()
    event_map = {
        "active_goal_dispatch_started": SpatialRuntimeState.ACTIVE,
        "active_goal_dispatch_resolved": SpatialRuntimeState.SUCCEEDED,
        "controller_task_started": SpatialRuntimeState.ACTIVE,
        "controller_task_finished": SpatialRuntimeState.SUCCEEDED,
        "controller_task_cancelled": SpatialRuntimeState.CANCELLED,
        "controller_task_preempted": SpatialRuntimeState.PREEMPTED,
        "controller_task_refused": SpatialRuntimeState.REFUSED,
        "controller_task_failed": SpatialRuntimeState.FAILED,
        "run_paused": SpatialRuntimeState.PAUSED,
        "run_cancelled": SpatialRuntimeState.CANCELLED,
    }
    return event_map.get(event, SpatialRuntimeState.ACTIVE)


def _visual_state(state: SpatialRuntimeState) -> RuntimeVisualState:
    return runtime_visual_state_for_fact(state)


def _node_module_kind(node: RuntimeTopologyNode) -> ModuleKind | None:
    # Public legacy helper remains exact and display-string independent.
    if node.kind in _OBSERVATION_NODE_KINDS:
        return ModuleKind.OBSERVERS
    if node.kind == "model_resource":
        return ModuleKind.MODEL_RESOURCES
    if node.kind in {"input_ownership", "controller_registry", "controller_supervisor"}:
        return ModuleKind.CONTROL_CONFIG
    if node.kind == "controller":
        identity = str(node.identity or "").strip().lower()
        return {
            "move_to": ModuleKind.MOVEMENT,
            "move_to_task": ModuleKind.MOVEMENT,
            "movement": ModuleKind.MOVEMENT,
            "movement_controller": ModuleKind.MOVEMENT,
        }.get(identity)
    if node.kind == "goal_dispatch":
        executor_ref = str(dict(node.details).get("executor_ref", "") or "").strip()
        return {"controller.move_to_task": ModuleKind.MOVEMENT}.get(executor_ref)
    if node.kind in {"product_service", "compiler", "runtime_plan", "product_host", "runner", "run_control"}:
        return ModuleKind.ORCHESTRATOR
    return None


def runtime_topology_node_module_kind(node: RuntimeTopologyNode) -> ModuleKind | None:
    return _node_module_kind(node)


def runtime_trace_entry_module_kind(entry: ProductRunTraceEntry) -> ModuleKind | None:
    return trace_entry_module_kind(entry)


def _channel_for_module(kind: ModuleKind) -> SpatialRuntimeChannel:
    if kind is ModuleKind.OBSERVERS:
        return SpatialRuntimeChannel.EVIDENCE
    if kind is ModuleKind.CONTROL_CONFIG:
        return SpatialRuntimeChannel.CONTROL
    if kind is ModuleKind.RUN_RECORDS:
        return SpatialRuntimeChannel.RESULT
    return SpatialRuntimeChannel.INTENT


def _aggregate_module_sources(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    bindings: RuntimeProjectionBindingSnapshot,
) -> dict[ModuleKind, _SourceProjection]:
    aggregates: dict[ModuleKind, _SourceProjection] = {}
    node_by_id = {node.node_id: node for node in view.runtime_topology.nodes}

    for binding in bindings.bindings:
        if binding.binding_kind is not RuntimeProjectionBindingKind.MODULE_ANCHOR:
            continue
        node = node_by_id.get(binding.source_node_id)
        if node is None:
            continue
        module = module_view_by_id(project, binding.module_id)
        if module is None:
            continue
        try:
            kind = ModuleKind(module.identity.module_kind)
        except ValueError:
            continue
        state = _topology_state(node.status)
        candidate = _SourceProjection(
            module_kind=kind,
            state=state,
            channel=_channel_for_module(kind),
            label=node.label or node.kind,
            detail=f"Topology {node.kind} · {node.status}",
            source_kind="runtime_topology_node",
            source_identity=node.node_id,
            source_revision=view.runtime_topology.revision,
            fact_layer=RuntimeFactLayer.RUNTIME_TOPOLOGY,
            visual_state=_visual_state(state),
        )
        current = aggregates.get(kind)
        if current is None or _STATE_PRIORITY[candidate.state] > _STATE_PRIORITY[current.state]:
            aggregates[kind] = candidate

    if view.runtime_topology.stale_subject_count > 0 and _module_id(project, ModuleKind.OBSERVERS):
        stale_ids = tuple(
            item.subject_id
            for item in view.runtime_topology.freshness
            if item.status == FRESHNESS_STALE
        )
        aggregates[ModuleKind.OBSERVERS] = _SourceProjection(
            module_kind=ModuleKind.OBSERVERS,
            state=SpatialRuntimeState.STALE,
            channel=SpatialRuntimeChannel.EVIDENCE,
            label="感知证据过期",
            detail="stale=" + ",".join(stale_ids or ("unknown",)),
            source_kind="runtime_topology_freshness",
            source_identity="|".join(stale_ids or ("stale_subject",)),
            source_revision=view.runtime_topology.revision,
            fact_layer=RuntimeFactLayer.FRESHNESS,
            visual_state=RuntimeVisualState.STALE,
        )

    for entry in view.run_trace.entries:
        kind = trace_entry_module_kind(entry)
        if kind is None or not _module_id(project, kind):
            continue
        state = _trace_state(entry)
        candidate = _SourceProjection(
            module_kind=kind,
            state=state,
            channel=_channel_for_module(kind),
            label=entry.event or entry.category,
            detail=entry.detail or entry.outcome or entry.state,
            source_kind="run_trace_entry",
            source_identity=f"trace:{entry.sequence}",
            source_revision=view.run_trace.revision,
            fact_layer=RuntimeFactLayer.RUN_TRACE,
            visual_state=_visual_state(state),
        )
        current = aggregates.get(kind)
        if current is None or _STATE_PRIORITY[candidate.state] >= _STATE_PRIORITY[current.state]:
            aggregates[kind] = candidate

    if view.run_trace.entries and _module_id(project, ModuleKind.RUN_RECORDS):
        last = view.run_trace.entries[-1]
        state = _trace_state(last) if view.terminal else SpatialRuntimeState.ACTIVE
        aggregates[ModuleKind.RUN_RECORDS] = _SourceProjection(
            module_kind=ModuleKind.RUN_RECORDS,
            state=state,
            channel=SpatialRuntimeChannel.RESULT,
            label="Run Trace",
            detail=f"latest #{last.sequence} {last.event}",
            source_kind="run_trace_revision",
            source_identity=f"trace_revision:{view.run_trace.revision}",
            source_revision=view.run_trace.revision,
            fact_layer=RuntimeFactLayer.RUN_TRACE,
            visual_state=_visual_state(state),
        )
    return aggregates


def _make_entity(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    source: _SourceProjection,
) -> SpatialRuntimeEntityProjection:
    module_id = _module_id(project, source.module_kind)
    return SpatialRuntimeEntityProjection(
        visual_entity_id=_module_visual_id(module_id),
        project_id=project.identity.project_id,
        module_id=module_id,
        channel=source.channel,
        state=source.state,
        label=source.label,
        detail=source.detail,
        run_id=view.run_id,
        source_kind=source.source_kind,
        source_identity=source.source_identity,
        source_revision=source.source_revision,
        fact_layer=source.fact_layer,
        visual_state=source.visual_state,
        binding_kind=RuntimeProjectionBindingKind.MODULE_ANCHOR,
    )


def _micro_entity(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    binding: RuntimeProjectionBinding,
    node: RuntimeTopologyNode,
) -> SpatialRuntimeEntityProjection:
    state = _topology_state(node.status)
    channel = (
        SpatialRuntimeChannel.EVIDENCE
        if node.kind in _OBSERVATION_NODE_KINDS
        else SpatialRuntimeChannel.CONTROL
        if node.kind in {"input_ownership", "controller", "controller_registry", "controller_supervisor"}
        else SpatialRuntimeChannel.INTENT
    )
    return SpatialRuntimeEntityProjection(
        visual_entity_id=binding.visual_entity_id,
        project_id=project.identity.project_id,
        module_id="",
        channel=channel,
        state=state,
        label=node.label or node.kind,
        detail=f"{binding.binding_kind.value} · {binding.diagnostic_code or node.status}",
        run_id=view.run_id,
        source_kind="runtime_topology_node",
        source_identity=node.node_id,
        source_revision=view.runtime_topology.revision,
        fact_layer=RuntimeFactLayer.RUNTIME_TOPOLOGY,
        visual_state=_visual_state(state),
        binding_kind=binding.binding_kind,
        diagnostic_code=binding.diagnostic_code,
    )


def _latest_trace_entry(
    entries: Iterable[ProductRunTraceEntry], predicate,
) -> ProductRunTraceEntry | None:
    matched = [item for item in entries if predicate(item)]
    return max(matched, key=lambda item: item.sequence, default=None)


def _build_paths(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    aggregates: Mapping[ModuleKind, _SourceProjection],
) -> tuple[SpatialRuntimePathProjection, ...]:
    project_id = project.identity.project_id
    orchestrator_id = _module_id(project, ModuleKind.ORCHESTRATOR)
    observer_id = _module_id(project, ModuleKind.OBSERVERS)
    control_id = _module_id(project, ModuleKind.CONTROL_CONFIG)
    entries = tuple(view.run_trace.entries)
    paths: list[SpatialRuntimePathProjection] = []

    observation_nodes = tuple(
        node for node in view.runtime_topology.nodes if node.kind in _OBSERVATION_NODE_KINDS
    )
    if orchestrator_id and observer_id and observation_nodes:
        source = aggregates.get(ModuleKind.OBSERVERS)
        state = source.state if source else SpatialRuntimeState.ACTIVE
        paths.append(
            SpatialRuntimePathProjection(
                path_id=f"runtime:{view.run_id}:evidence:{observer_id}:{orchestrator_id}",
                project_id=project_id,
                source_visual_entity_id=_module_visual_id(observer_id),
                target_visual_entity_id=_module_visual_id(orchestrator_id),
                channel=SpatialRuntimeChannel.EVIDENCE,
                state=state,
                label="Evidence / SceneState",
                detail=f"{len(observation_nodes)} authoritative topology nodes",
                run_id=view.run_id,
                source_kind="runtime_topology_projection",
                source_identity="|".join(sorted(node.node_id for node in observation_nodes)),
                source_sequence=view.runtime_topology.revision,
                fact_layer=RuntimeFactLayer.RUNTIME_TOPOLOGY,
                visual_state=_visual_state(state),
            )
        )

    latest_dispatch = _latest_trace_entry(
        entries,
        lambda item: item.event in {"active_goal_dispatch_started", "active_goal_dispatch_resolved"}
        and trace_entry_module_kind(item) is not None,
    )
    active_kind = trace_entry_module_kind(latest_dispatch) if latest_dispatch else None
    active_module_id = _module_id(project, active_kind) if active_kind else ""
    if latest_dispatch is not None and orchestrator_id and active_module_id:
        state = _trace_state(latest_dispatch)
        paths.append(
            SpatialRuntimePathProjection(
                path_id=f"runtime:{view.run_id}:intent:{latest_dispatch.sequence}",
                project_id=project_id,
                source_visual_entity_id=_module_visual_id(orchestrator_id),
                target_visual_entity_id=_module_visual_id(active_module_id),
                channel=SpatialRuntimeChannel.INTENT,
                state=state,
                label="Intent / Command",
                detail=latest_dispatch.detail or latest_dispatch.executor_ref,
                run_id=view.run_id,
                source_kind="run_trace_entry",
                source_identity=f"trace:{latest_dispatch.sequence}",
                source_sequence=latest_dispatch.sequence,
                fact_layer=RuntimeFactLayer.RUN_TRACE,
                visual_state=_visual_state(state),
            )
        )

    input_node = next(
        (node for node in view.runtime_topology.nodes if node.kind == "input_ownership"), None
    )
    if active_module_id and control_id and input_node is not None:
        state = _topology_state(input_node.status)
        paths.append(
            SpatialRuntimePathProjection(
                path_id=f"runtime:{view.run_id}:control:{input_node.node_id}",
                project_id=project_id,
                source_visual_entity_id=_module_visual_id(active_module_id),
                target_visual_entity_id=_module_visual_id(control_id),
                channel=SpatialRuntimeChannel.CONTROL,
                state=state,
                label="Control / Ownership",
                detail=f"InputOwnership · {input_node.status}",
                run_id=view.run_id,
                source_kind="runtime_topology_node",
                source_identity=input_node.node_id,
                source_sequence=view.runtime_topology.revision,
                fact_layer=RuntimeFactLayer.RUNTIME_TOPOLOGY,
                visual_state=_visual_state(state),
            )
        )

    latest_result = _latest_trace_entry(
        entries,
        lambda item: item.event in {"active_goal_dispatch_resolved", "controller_task_finished"}
        and trace_entry_module_kind(item) is not None,
    )
    result_kind = trace_entry_module_kind(latest_result) if latest_result else None
    result_module_id = _module_id(project, result_kind) if result_kind else ""
    if latest_result is not None and result_module_id and orchestrator_id:
        state = _trace_state(latest_result)
        paths.append(
            SpatialRuntimePathProjection(
                path_id=f"runtime:{view.run_id}:result:{latest_result.sequence}",
                project_id=project_id,
                source_visual_entity_id=_module_visual_id(result_module_id),
                target_visual_entity_id=_module_visual_id(orchestrator_id),
                channel=SpatialRuntimeChannel.RESULT,
                state=state,
                label="Result / Feedback",
                detail=latest_result.detail or latest_result.outcome,
                run_id=view.run_id,
                source_kind="run_trace_entry",
                source_identity=f"trace:{latest_result.sequence}",
                source_sequence=latest_result.sequence,
                fact_layer=RuntimeFactLayer.RUN_TRACE,
                visual_state=_visual_state(state),
            )
        )
    return tuple(sorted(paths, key=lambda item: (item.channel.value, item.path_id)))


def build_spatial_runtime_overlay(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    *,
    document_id: str,
    presentation_context: RuntimePresentationContext | None = None,
) -> SpatialRuntimeOverlaySnapshot:
    requested_document_id = str(document_id or "")
    if requested_document_id != project.identity.document_id:
        return rejected_spatial_runtime_overlay(
            project, view, document_id=requested_document_id,
            reason="document_project_identity_mismatch",
        )
    if not view.run_id:
        return rejected_spatial_runtime_overlay(
            project, view, document_id=requested_document_id, reason="missing_run_id"
        )
    latest = project.latest_run
    if latest is not None and latest.run_id and latest.run_id != view.run_id:
        return rejected_spatial_runtime_overlay(
            project, view, document_id=requested_document_id,
            reason="foreign_or_stale_run_id",
        )
    try:
        context = presentation_context or runtime_presentation_context(project, view)
        bindings = build_runtime_projection_bindings(project, view, context=context)
    except ValueError as exc:
        return rejected_spatial_runtime_overlay(
            project, view, document_id=requested_document_id, reason=str(exc)
        )

    project_state = _lifecycle_state(view.lifecycle_state)
    project_entity = SpatialRuntimeEntityProjection(
        visual_entity_id=f"spatial:project:{project.identity.project_id}",
        project_id=project.identity.project_id,
        module_id="",
        channel=SpatialRuntimeChannel.PROJECT_ACTIVITY,
        state=project_state,
        label=str(view.lifecycle_state or "IDLE"),
        detail=str(view.terminal_reason or f"run revision {view.revision}"),
        run_id=view.run_id,
        source_kind="product_run_viewmodel",
        source_identity=f"view_revision:{view.revision}",
        source_revision=view.revision,
        fact_layer=RuntimeFactLayer.PRODUCT_VIEWMODEL,
        visual_state=_visual_state(project_state),
        binding_kind=RuntimeProjectionBindingKind.PROJECT_ANCHOR,
    )

    aggregates = _aggregate_module_sources(project, view, bindings)
    entities = [project_entity]
    entities.extend(_make_entity(project, view, source) for source in aggregates.values())
    node_by_id = {node.node_id: node for node in view.runtime_topology.nodes}
    for binding in bindings.bindings:
        if binding.binding_kind not in {
            RuntimeProjectionBindingKind.RUNTIME_MICRO_NODE,
            RuntimeProjectionBindingKind.UNMAPPED,
        }:
            continue
        node = node_by_id.get(binding.source_node_id)
        if node is not None:
            entities.append(_micro_entity(project, view, binding, node))

    return SpatialRuntimeOverlaySnapshot(
        schema=SPATIAL_RUNTIME_OVERLAY_SCHEMA,
        contract=SPATIAL_RUNTIME_OVERLAY_CONTRACT,
        project_id=project.identity.project_id,
        document_id=requested_document_id,
        run_id=view.run_id,
        view_revision=view.revision,
        trace_revision=view.run_trace.revision,
        topology_revision=view.runtime_topology.revision,
        terminal=view.terminal,
        terminal_reason=str(view.terminal_reason or ""),
        accepted=True,
        rejection_reason="",
        entities=tuple(sorted(entities, key=lambda item: item.visual_entity_id)),
        paths=_build_paths(project, view, aggregates),
        presentation_context=context,
        binding_snapshot=bindings,
        diagnostics=bindings.diagnostics,
    )


__all__ = [
    "SPATIAL_RUNTIME_OVERLAY_SCHEMA",
    "SPATIAL_RUNTIME_OVERLAY_CONTRACT",
    "SPATIAL_RUNTIME_OVERLAY_SEMANTICS",
    "SpatialRuntimeChannel",
    "SpatialRuntimeState",
    "SpatialRuntimeEntityProjection",
    "SpatialRuntimePathProjection",
    "SpatialRuntimeOverlaySnapshot",
    "rejected_spatial_runtime_overlay",
    "build_spatial_runtime_overlay",
    "runtime_topology_node_module_kind",
    "runtime_trace_entry_module_kind",
]
