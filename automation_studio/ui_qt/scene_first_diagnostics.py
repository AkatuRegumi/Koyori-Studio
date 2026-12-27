from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from automation_studio.product_run_trace import (
    TRACE_CATEGORY_CANCELLATION,
    TRACE_CATEGORY_CONTROL,
    TRACE_CATEGORY_FAILURE,
    ProductRunTrace,
    ProductRunTraceEntry,
)
from automation_studio.product_runtime_topology import (
    FRESHNESS_STALE,
    ProductRuntimeTopology,
    RuntimeFreshnessRecord,
    RuntimeTopologyNode,
    TOPOLOGY_STATUS_CANCELLED,
    TOPOLOGY_STATUS_FAILED,
    TOPOLOGY_STATUS_UNAVAILABLE,
)

from .spatial_projection_truth import RuntimeProjectionBindingSnapshot
from .spatial_runtime_overlay import SpatialRuntimePathProjection, SpatialRuntimeState

SCENE_FIRST_DIAGNOSTICS_SCHEMA = "scene_first_diagnostics_v0_1"
SCENE_FIRST_DIAGNOSTICS_CONTRACT = (
    "explicit_failure_lifecycle_cleanup_evidence_and_causal_path_projection_v0_1"
)
SCENE_FIRST_DIAGNOSTICS_SEMANTICS = "READONLY_SCENE_FIRST_DIAGNOSTICS"
MAX_CAUSAL_LINKS = 32
MAX_DIAGNOSTIC_PATHS = 48


class DiagnosticCategory(str, Enum):
    FAILURE = "FAILURE"
    LIFECYCLE = "LIFECYCLE"
    CONTROL_CLEANUP = "CONTROL_CLEANUP"
    EVIDENCE = "EVIDENCE"
    INFORMATION = "INFORMATION"


class DiagnosticStatus(str, Enum):
    FAULT_ORIGIN = "FAULT_ORIGIN"
    BLOCKED_DOWNSTREAM = "BLOCKED_DOWNSTREAM"
    STALE = "STALE"
    TIMEOUT = "TIMEOUT"
    INVALID = "INVALID"
    REFUSED = "REFUSED"
    CANCELLED = "CANCELLED"
    PREEMPTED = "PREEMPTED"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    RELEASED = "RELEASED"
    CLEANUP_CONFIRMED = "CLEANUP_CONFIRMED"
    INPUT_OWNERSHIP_CLEARED = "INPUT_OWNERSHIP_CLEARED"
    WAITING_FOR_INPUT = "WAITING_FOR_INPUT"
    INFORMATION = "INFORMATION"


class CausalRelationKind(str, Enum):
    CAUSED_BY_SEQUENCE = "CAUSED_BY_SEQUENCE"
    TOPOLOGY_DOWNSTREAM = "TOPOLOGY_DOWNSTREAM"
    SOURCE_PARENT = "SOURCE_PARENT"


@dataclass(frozen=True, slots=True)
class ExplicitCausalLink:
    link_id: str
    relation: CausalRelationKind
    source_identity: str
    target_identity: str
    source_sequence: int = 0
    target_sequence: int = 0
    mapped: bool = True
    diagnostic_code: str = ""


@dataclass(frozen=True, slots=True)
class SceneDiagnosticPath:
    path_id: str
    source_visual_entity_id: str
    target_visual_entity_id: str
    relation: CausalRelationKind
    status: DiagnosticStatus
    source_identity: str
    target_identity: str
    mapped: bool = True
    diagnostic_code: str = ""


@dataclass(frozen=True, slots=True)
class SceneFirstDiagnosticProjection:
    schema: str
    contract: str
    category: DiagnosticCategory
    status: DiagnosticStatus
    source_identity: str
    source_visual_entity_id: str
    focus_visual_entity_ids: tuple[str, ...]
    causal_links: tuple[ExplicitCausalLink, ...]
    diagnostic_paths: tuple[SceneDiagnosticPath, ...]
    causal_chain_complete: bool
    causal_diagnostic_code: str
    cleanup_confirmed: bool
    readonly: bool = True
    authoritative: bool = True
    semantics: str = SCENE_FIRST_DIAGNOSTICS_SEMANTICS

    def __post_init__(self) -> None:
        if self.schema != SCENE_FIRST_DIAGNOSTICS_SCHEMA:
            raise ValueError("unexpected scene-first diagnostics schema")
        if self.contract != SCENE_FIRST_DIAGNOSTICS_CONTRACT:
            raise ValueError("unexpected scene-first diagnostics contract")
        if self.semantics != SCENE_FIRST_DIAGNOSTICS_SEMANTICS:
            raise ValueError("scene-first diagnostics semantics mismatch")
        if not self.readonly or not self.authoritative:
            raise ValueError("scene-first diagnostics must remain readonly")
        if not self.source_identity:
            raise ValueError("scene-first diagnostics require source identity")


_CLEANUP_EVENT_STATUS = {
    "inflight_task_input_ownership_released": DiagnosticStatus.RELEASED,
    "inflight_task_emergency_release": DiagnosticStatus.CLEANUP_CONFIRMED,
    "controller_task_supervision_terminal_race_resolved": DiagnosticStatus.CLEANUP_CONFIRMED,
}

_LIFECYCLE_EVENT_STATUS = {
    "controller_task_preempted": DiagnosticStatus.PREEMPTED,
    "controller_task_cancelled": DiagnosticStatus.CANCELLED,
    "controller_task_supervision_cancelled": DiagnosticStatus.CANCELLED,
    "run_paused": DiagnosticStatus.PAUSED,
    "run_cancelled": DiagnosticStatus.CANCELLED,
    "run_stopped": DiagnosticStatus.STOPPED,
}

_EXACT_STATE_STATUS = {
    "FAILED": DiagnosticStatus.FAULT_ORIGIN,
    "ERROR": DiagnosticStatus.FAULT_ORIGIN,
    "INVALID": DiagnosticStatus.INVALID,
    "UNAVAILABLE": DiagnosticStatus.INVALID,
    "REFUSED": DiagnosticStatus.REFUSED,
    "DENIED": DiagnosticStatus.REFUSED,
    "STALE": DiagnosticStatus.STALE,
    "CANCELLED": DiagnosticStatus.CANCELLED,
    "PREEMPTED": DiagnosticStatus.PREEMPTED,
    "PAUSED": DiagnosticStatus.PAUSED,
    "STOPPED": DiagnosticStatus.STOPPED,
    "WAITING_FOR_INPUT": DiagnosticStatus.WAITING_FOR_INPUT,
    "RELEASED": DiagnosticStatus.RELEASED,
    "CLEANUP_CONFIRMED": DiagnosticStatus.CLEANUP_CONFIRMED,
    "INPUT_OWNERSHIP_CLEARED": DiagnosticStatus.INPUT_OWNERSHIP_CLEARED,
    "TIMEOUT": DiagnosticStatus.TIMEOUT,
    "TIMED_OUT": DiagnosticStatus.TIMEOUT,
}


def classify_diagnostic(
    *,
    spatial_state: SpatialRuntimeState,
    trace_entry: ProductRunTraceEntry | None,
    freshness: RuntimeFreshnessRecord | None,
    topology_node: RuntimeTopologyNode | None,
    topology: ProductRuntimeTopology,
) -> tuple[DiagnosticCategory, DiagnosticStatus, bool]:
    """Classify from exact structured fields only.

    This function intentionally ignores display labels, detail prose and event order.
    """

    if freshness is not None and freshness.status == FRESHNESS_STALE:
        return DiagnosticCategory.EVIDENCE, DiagnosticStatus.STALE, False

    if trace_entry is not None:
        event = str(trace_entry.event or "")
        if event in _CLEANUP_EVENT_STATUS:
            status = _CLEANUP_EVENT_STATUS[event]
            return DiagnosticCategory.CONTROL_CLEANUP, status, True
        if event in _LIFECYCLE_EVENT_STATUS:
            return DiagnosticCategory.LIFECYCLE, _LIFECYCLE_EVENT_STATUS[event], False
        for value in (trace_entry.state, trace_entry.outcome):
            status = _EXACT_STATE_STATUS.get(str(value or "").strip().upper())
            if status is None:
                continue
            if status in {
                DiagnosticStatus.RELEASED,
                DiagnosticStatus.CLEANUP_CONFIRMED,
                DiagnosticStatus.INPUT_OWNERSHIP_CLEARED,
            }:
                return DiagnosticCategory.CONTROL_CLEANUP, status, True
            if status in {
                DiagnosticStatus.CANCELLED,
                DiagnosticStatus.PREEMPTED,
                DiagnosticStatus.PAUSED,
                DiagnosticStatus.STOPPED,
            }:
                return DiagnosticCategory.LIFECYCLE, status, False
            if status is DiagnosticStatus.STALE:
                return DiagnosticCategory.EVIDENCE, status, False
            if status is DiagnosticStatus.WAITING_FOR_INPUT:
                return DiagnosticCategory.INFORMATION, status, False
            return DiagnosticCategory.FAILURE, status, False
        if trace_entry.category == TRACE_CATEGORY_FAILURE:
            timed_out = bool(
                trace_entry.event in {"run_timeout", "controller_task_timeout"}
                or str(trace_entry.outcome or "").strip().upper() in {"TIMEOUT", "TIMED_OUT"}
            )
            return (
                DiagnosticCategory.FAILURE,
                DiagnosticStatus.TIMEOUT if timed_out else DiagnosticStatus.FAULT_ORIGIN,
                False,
            )
        if trace_entry.category in {TRACE_CATEGORY_CANCELLATION, TRACE_CATEGORY_CONTROL}:
            return DiagnosticCategory.LIFECYCLE, DiagnosticStatus.CANCELLED, False

    if topology.input_ownership_clean is True and topology_node is not None and topology_node.kind == "input_ownership":
        return (
            DiagnosticCategory.CONTROL_CLEANUP,
            DiagnosticStatus.INPUT_OWNERSHIP_CLEARED,
            True,
        )
    if topology_node is not None:
        if topology_node.status == TOPOLOGY_STATUS_CANCELLED:
            return DiagnosticCategory.LIFECYCLE, DiagnosticStatus.CANCELLED, False
        if topology_node.status == TOPOLOGY_STATUS_FAILED:
            return DiagnosticCategory.FAILURE, DiagnosticStatus.FAULT_ORIGIN, False
        if topology_node.status == TOPOLOGY_STATUS_UNAVAILABLE:
            return DiagnosticCategory.FAILURE, DiagnosticStatus.INVALID, False

    direct = {
        SpatialRuntimeState.FAILED: (DiagnosticCategory.FAILURE, DiagnosticStatus.FAULT_ORIGIN),
        SpatialRuntimeState.INVALID: (DiagnosticCategory.FAILURE, DiagnosticStatus.INVALID),
        SpatialRuntimeState.REFUSED: (DiagnosticCategory.FAILURE, DiagnosticStatus.REFUSED),
        SpatialRuntimeState.STALE: (DiagnosticCategory.EVIDENCE, DiagnosticStatus.STALE),
        SpatialRuntimeState.CANCELLED: (DiagnosticCategory.LIFECYCLE, DiagnosticStatus.CANCELLED),
        SpatialRuntimeState.PREEMPTED: (DiagnosticCategory.LIFECYCLE, DiagnosticStatus.PREEMPTED),
        SpatialRuntimeState.PAUSED: (DiagnosticCategory.LIFECYCLE, DiagnosticStatus.PAUSED),
        SpatialRuntimeState.WAITING_FOR_INPUT: (
            DiagnosticCategory.INFORMATION,
            DiagnosticStatus.WAITING_FOR_INPUT,
        ),
    }
    category, status = direct.get(
        spatial_state,
        (DiagnosticCategory.INFORMATION, DiagnosticStatus.INFORMATION),
    )
    return category, status, False


def explicit_causal_links(
    trace: ProductRunTrace,
    selected: ProductRunTraceEntry | None,
) -> tuple[tuple[ExplicitCausalLink, ...], bool, str]:
    if selected is None:
        return (), False, "UNKNOWN_UPSTREAM"
    by_sequence = {item.sequence: item for item in trace.entries}
    links: list[ExplicitCausalLink] = []
    seen: set[int] = set()
    current = selected
    missing = False
    while current.caused_by_sequence is not None and len(links) < MAX_CAUSAL_LINKS:
        if current.sequence in seen:
            missing = True
            break
        seen.add(current.sequence)
        parent_sequence = int(current.caused_by_sequence)
        parent = by_sequence.get(parent_sequence)
        links.append(
            ExplicitCausalLink(
                link_id=f"causal:trace:{parent_sequence}:{current.sequence}",
                relation=CausalRelationKind.CAUSED_BY_SEQUENCE,
                source_identity=f"trace:{parent_sequence}",
                target_identity=f"trace:{current.sequence}",
                source_sequence=parent_sequence,
                target_sequence=current.sequence,
                mapped=parent is not None,
                diagnostic_code="" if parent is not None else "UNMAPPED_CAUSE",
            )
        )
        if parent is None:
            missing = True
            break
        current = parent
    links.reverse()
    if missing:
        return tuple(links), False, "UNMAPPED_CAUSE"
    if selected.caused_by_sequence is None:
        return (), False, "UNKNOWN_UPSTREAM"
    return tuple(links), True, "CAUSAL_CHAIN_COMPLETE"


def _binding_visual(
    bindings: RuntimeProjectionBindingSnapshot | None,
    node_id: str,
) -> str:
    if bindings is None:
        return ""
    binding = bindings.binding_for_node(str(node_id or ""))
    return str(binding.visual_entity_id or "") if binding is not None else ""


def explicit_downstream_paths(
    topology: ProductRuntimeTopology,
    bindings: RuntimeProjectionBindingSnapshot | None,
    source_nodes: Iterable[RuntimeTopologyNode],
    *,
    status: DiagnosticStatus,
    source_identity: str,
    source_visual_entity_id: str,
    runtime_paths: Iterable[SpatialRuntimePathProjection] = (),
) -> tuple[tuple[SceneDiagnosticPath, ...], tuple[str, ...], bool]:
    roots = {item.node_id for item in source_nodes if item.node_id}
    adjacency: dict[str, list[tuple[str, str]]] = {}
    for edge in topology.edges:
        adjacency.setdefault(edge.source_id, []).append((edge.edge_id, edge.target_id))
    queue = list(sorted(roots))
    seen = set(queue)
    paths: list[SceneDiagnosticPath] = []
    focus: list[str] = []
    unmapped = False
    while queue and len(paths) < MAX_DIAGNOSTIC_PATHS:
        source_node_id = queue.pop(0)
        for edge_id, target_node_id in sorted(adjacency.get(source_node_id, ())):
            if target_node_id not in seen:
                seen.add(target_node_id)
                queue.append(target_node_id)
            source_visual = _binding_visual(bindings, source_node_id)
            target_visual = _binding_visual(bindings, target_node_id)
            mapped = bool(source_visual and target_visual and source_visual != target_visual)
            if not mapped:
                unmapped = True
                continue
            for visual in (source_visual, target_visual):
                if visual not in focus:
                    focus.append(visual)
            paths.append(
                SceneDiagnosticPath(
                    path_id=f"diagnostic:{topology.run_id}:{edge_id}",
                    source_visual_entity_id=source_visual,
                    target_visual_entity_id=target_visual,
                    relation=CausalRelationKind.TOPOLOGY_DOWNSTREAM,
                    status=DiagnosticStatus.BLOCKED_DOWNSTREAM,
                    source_identity=source_identity,
                    target_identity=f"topology_edge:{edge_id}",
                    mapped=True,
                )
            )
    known_visual_pairs = {
        (item.source_visual_entity_id, item.target_visual_entity_id) for item in paths
    }
    for runtime_path in sorted(runtime_paths, key=lambda item: (item.source_sequence, item.path_id)):
        if len(paths) >= MAX_DIAGNOSTIC_PATHS:
            break
        if runtime_path.run_id != topology.run_id:
            continue
        if runtime_path.source_visual_entity_id != source_visual_entity_id:
            continue
        if (
            not runtime_path.target_visual_entity_id
            or runtime_path.target_visual_entity_id == source_visual_entity_id
        ):
            continue
        pair = (runtime_path.source_visual_entity_id, runtime_path.target_visual_entity_id)
        if pair in known_visual_pairs:
            continue
        known_visual_pairs.add(pair)
        for visual in pair:
            if visual not in focus:
                focus.append(visual)
        paths.append(
            SceneDiagnosticPath(
                path_id=f"diagnostic:{runtime_path.path_id}",
                source_visual_entity_id=runtime_path.source_visual_entity_id,
                target_visual_entity_id=runtime_path.target_visual_entity_id,
                relation=CausalRelationKind.SOURCE_PARENT,
                status=DiagnosticStatus.BLOCKED_DOWNSTREAM,
                source_identity=source_identity,
                target_identity=f"runtime_path:{runtime_path.path_id}",
                mapped=True,
            )
        )
    return tuple(paths), tuple(focus), unmapped


def build_scene_first_diagnostic_projection(
    *,
    trace: ProductRunTrace,
    topology: ProductRuntimeTopology,
    bindings: RuntimeProjectionBindingSnapshot | None,
    spatial_state: SpatialRuntimeState,
    source_identity: str,
    source_visual_entity_id: str,
    trace_entry: ProductRunTraceEntry | None,
    freshness: RuntimeFreshnessRecord | None,
    topology_nodes: tuple[RuntimeTopologyNode, ...],
    runtime_paths: tuple[SpatialRuntimePathProjection, ...] = (),
) -> SceneFirstDiagnosticProjection:
    topology_node = topology_nodes[0] if topology_nodes else None
    category, status, cleanup_confirmed = classify_diagnostic(
        spatial_state=spatial_state,
        trace_entry=trace_entry,
        freshness=freshness,
        topology_node=topology_node,
        topology=topology,
    )
    causal_links, causal_complete, causal_code = explicit_causal_links(trace, trace_entry)
    paths: tuple[SceneDiagnosticPath, ...] = ()
    downstream_focus: tuple[str, ...] = ()
    downstream_unmapped = False
    if category is DiagnosticCategory.FAILURE or status is DiagnosticStatus.STALE:
        paths, downstream_focus, downstream_unmapped = explicit_downstream_paths(
            topology,
            bindings,
            topology_nodes,
            status=status,
            source_identity=source_identity,
            source_visual_entity_id=source_visual_entity_id,
            runtime_paths=runtime_paths,
        )
    focus = tuple(
        dict.fromkeys(
            item
            for item in (source_visual_entity_id, *downstream_focus)
            if item
        )
    )
    if downstream_unmapped and causal_code == "CAUSAL_CHAIN_COMPLETE":
        causal_code = "CAUSAL_CHAIN_INCOMPLETE"
        causal_complete = False
    return SceneFirstDiagnosticProjection(
        schema=SCENE_FIRST_DIAGNOSTICS_SCHEMA,
        contract=SCENE_FIRST_DIAGNOSTICS_CONTRACT,
        category=category,
        status=status,
        source_identity=source_identity,
        source_visual_entity_id=source_visual_entity_id,
        focus_visual_entity_ids=focus,
        causal_links=causal_links,
        diagnostic_paths=paths,
        causal_chain_complete=causal_complete,
        causal_diagnostic_code=causal_code,
        cleanup_confirmed=cleanup_confirmed,
    )


__all__ = [
    "SCENE_FIRST_DIAGNOSTICS_SCHEMA",
    "SCENE_FIRST_DIAGNOSTICS_CONTRACT",
    "SCENE_FIRST_DIAGNOSTICS_SEMANTICS",
    "DiagnosticCategory",
    "DiagnosticStatus",
    "CausalRelationKind",
    "ExplicitCausalLink",
    "SceneDiagnosticPath",
    "SceneFirstDiagnosticProjection",
    "classify_diagnostic",
    "explicit_causal_links",
    "explicit_downstream_paths",
    "build_scene_first_diagnostic_projection",
]
