from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from automation_studio.product_run_trace import ProductRunTraceEntry
from automation_studio.product_run_viewmodel import ProductRunViewModel
from automation_studio.product_runtime_topology import (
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
    FACT_AVAILABILITY_MATRIX,
    RuntimeProjectionBinding,
    RuntimeProjectionBindingSnapshot,
    RuntimeProjectionBindingKind,
    RuntimePresentationContext,
    trace_entry_module_kind,
)
from .spatial_runtime_overlay import (
    SpatialRuntimeChannel,
    SpatialRuntimeOverlaySnapshot,
    SpatialRuntimeState,
)

RUNTIME_SPATIAL_CHANNELS_SCHEMA = "runtime_spatial_channels_v0_1"
RUNTIME_SPATIAL_CHANNELS_CONTRACT = (
    "selected_run_current_topology_and_bounded_trace_distinct_spatial_layers_v0_1"
)
MAX_RUNTIME_TOPOLOGY_CHANNELS = 36
MAX_RUNTIME_TRACE_EVENTS = 24


class RuntimeSpatialLayer(str, Enum):
    CURRENT_TOPOLOGY = "CURRENT_TOPOLOGY"
    RUN_TRACE = "RUN_TRACE"


class RuntimeSpatialLineStyle(str, Enum):
    TOPOLOGY_RAIL = "TOPOLOGY_RAIL"
    TRACE_PULSE = "TRACE_PULSE"


@dataclass(frozen=True, slots=True)
class RuntimeTopologyChannelProjection:
    channel_id: str
    project_id: str
    run_id: str
    source_visual_entity_id: str
    target_visual_entity_id: str
    source_node_id: str
    target_node_id: str
    relation: str
    label: str
    state: SpatialRuntimeState
    source_edge_id: str
    source_revision: int
    layer: RuntimeSpatialLayer = RuntimeSpatialLayer.CURRENT_TOPOLOGY
    line_style: RuntimeSpatialLineStyle = RuntimeSpatialLineStyle.TOPOLOGY_RAIL
    direction_label: str = "CURRENT"
    readonly: bool = True
    authoritative: bool = True

    def __post_init__(self) -> None:
        if not self.project_id or not self.run_id or not self.channel_id:
            raise ValueError("runtime topology channel requires project/run/channel identity")
        if not self.source_visual_entity_id or not self.target_visual_entity_id:
            raise ValueError("runtime topology channel requires explicit visual endpoints")
        if not self.readonly or not self.authoritative:
            raise ValueError("runtime topology channel must remain readonly and authoritative")


@dataclass(frozen=True, slots=True)
class RuntimeTraceEventProjection:
    trace_event_id: str
    project_id: str
    run_id: str
    sequence: int
    event: str
    category: str
    state: SpatialRuntimeState
    source_visual_entity_id: str
    target_visual_entity_id: str
    label: str
    detail: str
    explicit_facts: tuple[tuple[str, str], ...]
    linked_visual_entity_ids: tuple[str, ...]
    linked_topology_channel_ids: tuple[str, ...]
    layer: RuntimeSpatialLayer = RuntimeSpatialLayer.RUN_TRACE
    line_style: RuntimeSpatialLineStyle = RuntimeSpatialLineStyle.TRACE_PULSE
    direction_label: str = "EVENT"
    readonly: bool = True
    authoritative: bool = True

    def __post_init__(self) -> None:
        if not self.project_id or not self.run_id or self.sequence <= 0:
            raise ValueError("runtime trace event requires project/run/sequence identity")
        if not self.trace_event_id:
            raise ValueError("runtime trace event requires stable trace_event_id")
        if not self.source_visual_entity_id or not self.target_visual_entity_id:
            raise ValueError("runtime trace event requires explicit visual endpoints")
        if not self.readonly or not self.authoritative:
            raise ValueError("runtime trace event must remain readonly and authoritative")


@dataclass(frozen=True, slots=True)
class RuntimeTraceCursorProjection:
    run_id: str
    selected_sequence: int | None
    visible_through_sequence: int | None
    selected_event: str
    selected_category: str
    selected_state: SpatialRuntimeState | None
    highlighted_visual_entity_ids: tuple[str, ...]
    highlighted_topology_channel_ids: tuple[str, ...]
    explicit_facts: tuple[tuple[str, str], ...]
    historical_topology_available: bool
    diagnostic_code: str
    diagnostic_message: str


@dataclass(frozen=True, slots=True)
class RuntimeSpatialChannelsSnapshot:
    schema: str
    contract: str
    project_id: str
    run_id: str
    view_revision: int
    topology_revision: int
    trace_revision: int
    accepted: bool
    rejection_reason: str
    presentation_context: RuntimePresentationContext | None
    topology_channels: tuple[RuntimeTopologyChannelProjection, ...]
    trace_events: tuple[RuntimeTraceEventProjection, ...]
    cursor: RuntimeTraceCursorProjection
    collapsed_topology_edge_count: int
    unmapped_topology_edge_count: int
    dropped_trace_event_count: int
    bounded: bool
    readonly: bool = True

    def __post_init__(self) -> None:
        if self.schema != RUNTIME_SPATIAL_CHANNELS_SCHEMA:
            raise ValueError("unexpected runtime spatial channels schema")
        if self.contract != RUNTIME_SPATIAL_CHANNELS_CONTRACT:
            raise ValueError("unexpected runtime spatial channels contract")
        if self.accepted:
            if not self.project_id or not self.run_id or self.presentation_context is None:
                raise ValueError("accepted runtime spatial channels require identity and context")
            if self.presentation_context.run_id != self.run_id:
                raise ValueError("runtime spatial channels context run mismatch")
        if not self.readonly:
            raise ValueError("runtime spatial channels must remain readonly")

    def trace_event(self, trace_event_id: str) -> RuntimeTraceEventProjection | None:
        target = str(trace_event_id or "")
        return next((item for item in self.trace_events if item.trace_event_id == target), None)


_OBSERVATION_NODE_KINDS = frozenset(
    {
        "capture_source",
        "capture_backend",
        "frame_bus",
        "frame_lease",
        "observer_registry",
        "observer",
        "detection_bus",
        "evidence_resolver",
        "resolved_evidence",
        "scene_state",
        "scene_state_provider",
    }
)
_CONTROL_NODE_KINDS = frozenset(
    {"input_ownership", "input_service", "controller", "controller_registry", "controller_supervisor"}
)
_RESULT_EVENTS = frozenset(
    {
        "active_goal_dispatch_resolved",
        "controller_task_finished",
        "controller_task_failed",
        "controller_task_cancelled",
        "controller_task_preempted",
        "controller_task_refused",
    }
)


def _module_visual_id(project: ProjectSpaceViewModel, kind: ModuleKind) -> str:
    module_id = f"{project.identity.project_id}:{kind.value}"
    module = module_view_by_id(project, module_id)
    return f"spatial:module:{module.identity.module_id}" if module is not None else ""


def _project_visual_id(project: ProjectSpaceViewModel) -> str:
    return f"spatial:project:{project.identity.project_id}"


def _binding_visual(binding: RuntimeProjectionBinding | None) -> str:
    if binding is None:
        return ""
    return str(binding.visual_entity_id or "")


def _topology_state(value: str) -> SpatialRuntimeState:
    key = str(value or "").lower()
    if key in {TOPOLOGY_STATUS_ACTIVE, TOPOLOGY_STATUS_MATERIALIZING}:
        return SpatialRuntimeState.ACTIVE
    if key in {TOPOLOGY_STATUS_PLANNED, TOPOLOGY_STATUS_READY, TOPOLOGY_STATUS_UNKNOWN}:
        return SpatialRuntimeState.WAITING
    return {
        TOPOLOGY_STATUS_COMPLETED: SpatialRuntimeState.SUCCEEDED,
        TOPOLOGY_STATUS_CANCELLED: SpatialRuntimeState.CANCELLED,
        TOPOLOGY_STATUS_UNAVAILABLE: SpatialRuntimeState.INVALID,
        TOPOLOGY_STATUS_FAILED: SpatialRuntimeState.FAILED,
    }.get(key, SpatialRuntimeState.IDLE)


def _trace_state(entry: ProductRunTraceEntry) -> SpatialRuntimeState:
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
    return {
        "run_paused": SpatialRuntimeState.PAUSED,
        "run_cancelled": SpatialRuntimeState.CANCELLED,
        "controller_task_preempted": SpatialRuntimeState.PREEMPTED,
        "controller_task_cancelled": SpatialRuntimeState.CANCELLED,
        "controller_task_refused": SpatialRuntimeState.REFUSED,
        "controller_task_failed": SpatialRuntimeState.FAILED,
        "controller_task_finished": SpatialRuntimeState.SUCCEEDED,
        "active_goal_dispatch_resolved": SpatialRuntimeState.SUCCEEDED,
    }.get(str(entry.event or ""), SpatialRuntimeState.ACTIVE)


def _runtime_channel_for_node_kinds(source_kind: str, target_kind: str) -> SpatialRuntimeChannel:
    kinds = {str(source_kind or ""), str(target_kind or "")}
    if kinds & _OBSERVATION_NODE_KINDS:
        return SpatialRuntimeChannel.EVIDENCE
    if kinds & _CONTROL_NODE_KINDS:
        return SpatialRuntimeChannel.CONTROL
    return SpatialRuntimeChannel.INTENT


def _explicit_facts(entry: ProductRunTraceEntry) -> tuple[tuple[str, str], ...]:
    rows: list[tuple[str, str]] = [
        ("sequence", str(entry.sequence)),
        ("event", str(entry.event or "")),
        ("category", str(entry.category or "")),
    ]
    for key in (
        "phase",
        "state",
        "outcome",
        "node_id",
        "parent_node_id",
        "goal_id",
        "intent_id",
        "dispatch_id",
        "task_id",
        "controller_kind",
        "executor_ref",
        "entity_id",
    ):
        value = str(getattr(entry, key, "") or "")
        if value:
            rows.append((key, value))
    if entry.caused_by_sequence is not None:
        rows.append(("caused_by_sequence", str(entry.caused_by_sequence)))
    return tuple(rows)


def _trace_topology_node_ids(entry: ProductRunTraceEntry) -> tuple[str, ...]:
    rows: list[str] = []

    def add(value: str) -> None:
        value = str(value or "")
        if value and value not in rows:
            rows.append(value)

    if entry.node_id:
        add(entry.node_id)
        add(f"controller:{entry.node_id}")
    if entry.dispatch_id:
        add(f"dispatch:{entry.dispatch_id}")
    if entry.entity_id:
        add(entry.entity_id)
    if str(entry.event or "").startswith("inflight_task_input_ownership_"):
        add("input_ownership")
    source_id = str(dict(entry.attributes).get("source_id", "") or "")
    if source_id:
        add(f"scene_state_provider:{source_id}")
    return tuple(rows)


def _trace_candidate_visuals(
    project: ProjectSpaceViewModel,
    entry: ProductRunTraceEntry,
    bindings: RuntimeProjectionBindingSnapshot,
) -> tuple[str, ...]:
    binding_by_node = {item.source_node_id: item for item in bindings.bindings}
    candidates: list[str] = []

    def add(value: str) -> None:
        value = str(value or "")
        if value and value not in candidates:
            candidates.append(value)

    if entry.node_id:
        add(_binding_visual(binding_by_node.get(entry.node_id)))
        add(_binding_visual(binding_by_node.get(f"controller:{entry.node_id}")))
        if project.task_flow_preview is not None and project.task_flow_preview.node(entry.node_id) is not None:
            add(f"spatial:task_flow:{entry.node_id}")
    if entry.dispatch_id:
        add(_binding_visual(binding_by_node.get(f"dispatch:{entry.dispatch_id}")))
    if entry.entity_id:
        add(_binding_visual(binding_by_node.get(entry.entity_id)))
    attributes = dict(entry.attributes)
    source_id = str(attributes.get("source_id", "") or "")
    if source_id:
        add(_binding_visual(binding_by_node.get(f"scene_state_provider:{source_id}")))
    module_kind = trace_entry_module_kind(entry)
    if module_kind is not None:
        add(_module_visual_id(project, module_kind))
    return tuple(candidates)


def _trace_endpoints(
    project: ProjectSpaceViewModel,
    entry: ProductRunTraceEntry,
    candidates: tuple[str, ...],
) -> tuple[str, str]:
    project_anchor = _project_visual_id(project)
    orchestrator = _module_visual_id(project, ModuleKind.ORCHESTRATOR) or project_anchor
    observers = _module_visual_id(project, ModuleKind.OBSERVERS) or orchestrator
    control = _module_visual_id(project, ModuleKind.CONTROL_CONFIG) or orchestrator
    run_records = _module_visual_id(project, ModuleKind.RUN_RECORDS) or orchestrator
    target = candidates[0] if candidates else ""
    event = str(entry.event or "")

    if event == "scene_state_source_observed":
        return observers, orchestrator
    if event == "active_goal_dispatch_started":
        return orchestrator, target or run_records
    if event in _RESULT_EVENTS:
        return target or run_records, orchestrator
    if event == "controller_task_started":
        return orchestrator, target or control
    if event.startswith("inflight_task_input_ownership_"):
        return target or control, control
    if event in {"run_started", "runner_started", "run_resumed"}:
        return project_anchor, orchestrator
    if event in {"run_paused", "run_cancelled", "run_stopped", "run_timed_out"}:
        return orchestrator, run_records
    if entry.category in {"failure", "terminal", "control"}:
        return target or orchestrator, run_records
    return project_anchor, target or orchestrator


def _topology_channels(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    bindings: RuntimeProjectionBindingSnapshot,
) -> tuple[tuple[RuntimeTopologyChannelProjection, ...], int, int]:
    binding_by_node = {item.source_node_id: item for item in bindings.bindings}
    node_by_id = {item.node_id: item for item in view.runtime_topology.nodes}
    channels: list[RuntimeTopologyChannelProjection] = []
    collapsed = 0
    unmapped = 0
    for edge in sorted(view.runtime_topology.edges, key=lambda item: item.edge_id):
        source_binding = binding_by_node.get(edge.source_id)
        target_binding = binding_by_node.get(edge.target_id)
        source_visual = _binding_visual(source_binding)
        target_visual = _binding_visual(target_binding)
        if not source_visual or not target_visual:
            unmapped += 1
            continue
        if source_visual == target_visual:
            collapsed += 1
            continue
        source_node = node_by_id.get(edge.source_id)
        target_node = node_by_id.get(edge.target_id)
        channel = _runtime_channel_for_node_kinds(
            source_node.kind if source_node is not None else "",
            target_node.kind if target_node is not None else "",
        )
        state = _topology_state(edge.status)
        channels.append(
            RuntimeTopologyChannelProjection(
                channel_id=f"topology:{view.run_id}:{edge.edge_id}",
                project_id=project.identity.project_id,
                run_id=view.run_id,
                source_visual_entity_id=source_visual,
                target_visual_entity_id=target_visual,
                source_node_id=edge.source_id,
                target_node_id=edge.target_id,
                relation=edge.relation,
                label=f"TOPOLOGY · {edge.relation}",
                state=state,
                source_edge_id=edge.edge_id,
                source_revision=view.runtime_topology.revision,
            )
        )
    channels.sort(key=lambda item: (item.state.value, item.channel_id))
    return tuple(channels[:MAX_RUNTIME_TOPOLOGY_CHANNELS]), collapsed, unmapped


def _trace_events(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    bindings: RuntimeProjectionBindingSnapshot,
    topology_channels: tuple[RuntimeTopologyChannelProjection, ...],
    *,
    selected_trace_sequence: int | None,
) -> tuple[tuple[RuntimeTraceEventProjection, ...], int]:
    entries: Iterable[ProductRunTraceEntry] = view.run_trace.entries
    if selected_trace_sequence is not None:
        entries = tuple(item for item in entries if item.sequence <= selected_trace_sequence)
    else:
        entries = tuple(entries)
    rows = tuple(entries)
    dropped = max(0, len(rows) - MAX_RUNTIME_TRACE_EVENTS)
    rows = rows[-MAX_RUNTIME_TRACE_EVENTS:]
    projections: list[RuntimeTraceEventProjection] = []
    for entry in rows:
        candidates = _trace_candidate_visuals(project, entry, bindings)
        source_visual, target_visual = _trace_endpoints(project, entry, candidates)
        linked_visuals = tuple(dict.fromkeys((source_visual, target_visual, *candidates)))
        explicit_topology_node_ids = set(_trace_topology_node_ids(entry))
        linked_channels = tuple(
            item.channel_id
            for item in topology_channels
            if explicit_topology_node_ids
            and (
                item.source_node_id in explicit_topology_node_ids
                or item.target_node_id in explicit_topology_node_ids
            )
        )
        state = _trace_state(entry)
        projections.append(
            RuntimeTraceEventProjection(
                trace_event_id=f"trace:{view.run_id}:{entry.sequence}",
                project_id=project.identity.project_id,
                run_id=view.run_id,
                sequence=entry.sequence,
                event=str(entry.event or "trace_event"),
                category=str(entry.category or "runtime"),
                state=state,
                source_visual_entity_id=source_visual,
                target_visual_entity_id=target_visual,
                label=f"TRACE #{entry.sequence} · {entry.event or entry.category}",
                detail=str(entry.detail or entry.outcome or entry.state or ""),
                explicit_facts=_explicit_facts(entry),
                linked_visual_entity_ids=linked_visuals,
                linked_topology_channel_ids=linked_channels,
            )
        )
    return tuple(projections), dropped


def _cursor(
    view: ProductRunViewModel,
    trace_events: tuple[RuntimeTraceEventProjection, ...],
    selected_trace_sequence: int | None,
) -> RuntimeTraceCursorProjection:
    selected = next(
        (item for item in trace_events if item.sequence == selected_trace_sequence),
        None,
    )
    if selected_trace_sequence is not None and selected is None:
        diagnostic_code = "TRACE_CURSOR_SEQUENCE_NOT_AVAILABLE"
        diagnostic_message = "所选 sequence 不在当前有界 Run Trace 中。"
    else:
        diagnostic_code = "HISTORICAL_TOPOLOGY_NOT_AVAILABLE"
        diagnostic_message = FACT_AVAILABILITY_MATRIX[
            "historical_topology_at_trace_cursor"
        ].rule
    return RuntimeTraceCursorProjection(
        run_id=view.run_id,
        selected_sequence=selected.sequence if selected is not None else None,
        visible_through_sequence=(
            selected.sequence if selected is not None else (trace_events[-1].sequence if trace_events else None)
        ),
        selected_event=selected.event if selected is not None else "",
        selected_category=selected.category if selected is not None else "",
        selected_state=selected.state if selected is not None else None,
        highlighted_visual_entity_ids=(
            selected.linked_visual_entity_ids if selected is not None else ()
        ),
        highlighted_topology_channel_ids=(
            selected.linked_topology_channel_ids if selected is not None else ()
        ),
        explicit_facts=selected.explicit_facts if selected is not None else (),
        historical_topology_available=False,
        diagnostic_code=diagnostic_code,
        diagnostic_message=diagnostic_message,
    )


def rejected_runtime_spatial_channels(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    *,
    reason: str,
) -> RuntimeSpatialChannelsSnapshot:
    return RuntimeSpatialChannelsSnapshot(
        schema=RUNTIME_SPATIAL_CHANNELS_SCHEMA,
        contract=RUNTIME_SPATIAL_CHANNELS_CONTRACT,
        project_id=project.identity.project_id,
        run_id=str(view.run_id or ""),
        view_revision=max(0, int(view.revision)),
        topology_revision=max(0, int(view.runtime_topology.revision)),
        trace_revision=max(0, int(view.run_trace.revision)),
        accepted=False,
        rejection_reason=str(reason or "runtime_spatial_channels_rejected"),
        presentation_context=None,
        topology_channels=(),
        trace_events=(),
        cursor=RuntimeTraceCursorProjection(
            run_id=str(view.run_id or ""),
            selected_sequence=None,
            visible_through_sequence=None,
            selected_event="",
            selected_category="",
            selected_state=None,
            highlighted_visual_entity_ids=(),
            highlighted_topology_channel_ids=(),
            explicit_facts=(),
            historical_topology_available=False,
            diagnostic_code="RUNTIME_SPATIAL_CHANNELS_REJECTED",
            diagnostic_message=str(reason or "runtime_spatial_channels_rejected"),
        ),
        collapsed_topology_edge_count=0,
        unmapped_topology_edge_count=0,
        dropped_trace_event_count=0,
        bounded=True,
    )


def build_runtime_spatial_channels(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    overlay: SpatialRuntimeOverlaySnapshot,
    *,
    selected_trace_sequence: int | None = None,
) -> RuntimeSpatialChannelsSnapshot:
    """Project one selected run as separate current-topology and bounded-trace layers.

    The trace cursor only filters/highlights explicit current identities.  It never
    reconstructs historical topology or SceneState.
    """

    if not overlay.accepted or overlay.binding_snapshot is None or overlay.presentation_context is None:
        return rejected_runtime_spatial_channels(project, view, reason="runtime_overlay_not_accepted")
    if overlay.project_id != project.identity.project_id:
        return rejected_runtime_spatial_channels(project, view, reason="project_identity_mismatch")
    if not view.run_id or overlay.run_id != view.run_id:
        return rejected_runtime_spatial_channels(project, view, reason="NO_CROSS_RUN_VISUAL_MERGE")
    if view.run_trace.run_id != view.run_id or view.runtime_topology.run_id != view.run_id:
        return rejected_runtime_spatial_channels(project, view, reason="NO_CROSS_RUN_VISUAL_MERGE")

    topology_channels, collapsed, unmapped = _topology_channels(
        project, view, overlay.binding_snapshot
    )
    trace_events, dropped = _trace_events(
        project,
        view,
        overlay.binding_snapshot,
        topology_channels,
        selected_trace_sequence=selected_trace_sequence,
    )
    cursor = _cursor(view, trace_events, selected_trace_sequence)
    return RuntimeSpatialChannelsSnapshot(
        schema=RUNTIME_SPATIAL_CHANNELS_SCHEMA,
        contract=RUNTIME_SPATIAL_CHANNELS_CONTRACT,
        project_id=project.identity.project_id,
        run_id=view.run_id,
        view_revision=view.revision,
        topology_revision=view.runtime_topology.revision,
        trace_revision=view.run_trace.revision,
        accepted=True,
        rejection_reason="",
        presentation_context=overlay.presentation_context,
        topology_channels=topology_channels,
        trace_events=trace_events,
        cursor=cursor,
        collapsed_topology_edge_count=collapsed,
        unmapped_topology_edge_count=unmapped,
        dropped_trace_event_count=dropped + max(0, int(view.run_trace.dropped_entry_count)),
        bounded=True,
    )


__all__ = [
    "RUNTIME_SPATIAL_CHANNELS_SCHEMA",
    "RUNTIME_SPATIAL_CHANNELS_CONTRACT",
    "MAX_RUNTIME_TOPOLOGY_CHANNELS",
    "MAX_RUNTIME_TRACE_EVENTS",
    "RuntimeSpatialLayer",
    "RuntimeSpatialLineStyle",
    "RuntimeTopologyChannelProjection",
    "RuntimeTraceEventProjection",
    "RuntimeTraceCursorProjection",
    "RuntimeSpatialChannelsSnapshot",
    "rejected_runtime_spatial_channels",
    "build_runtime_spatial_channels",
]
