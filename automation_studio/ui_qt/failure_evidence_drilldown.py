from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Mapping

from automation_studio.product_run_trace import ProductRunTraceEntry
from automation_studio.product_run_viewmodel import ProductRunViewModel
from automation_studio.product_runtime_topology import (
    FRESHNESS_STALE,
    ProductRuntimeTopology,
    RuntimeFreshnessRecord,
    RuntimeTopologyGeneration,
    RuntimeTopologyNode,
    TOPOLOGY_STATUS_CANCELLED,
    TOPOLOGY_STATUS_FAILED,
    TOPOLOGY_STATUS_UNAVAILABLE,
)

from .project_navigation import ProjectSpaceViewModel, module_view_by_id
from .scene_first_diagnostics import (
    DiagnosticCategory,
    DiagnosticStatus,
    ExplicitCausalLink,
    SceneDiagnosticPath,
    build_scene_first_diagnostic_projection,
)
from .spatial_runtime_overlay import (
    SpatialRuntimeEntityProjection,
    SpatialRuntimeOverlaySnapshot,
    SpatialRuntimePathProjection,
    SpatialRuntimeState,
    runtime_topology_node_module_kind,
)

FAILURE_EVIDENCE_DRILLDOWN_SCHEMA = "failure_evidence_drilldown_v0_2"
FAILURE_EVIDENCE_DRILLDOWN_CONTRACT = (
    "scene_first_explicit_failure_lifecycle_cleanup_evidence_and_inspector_projection_v0_2"
)
FAILURE_EVIDENCE_DRILLDOWN_SEMANTICS = "READONLY_DIAGNOSTIC_PROJECTION"
UNAVAILABLE_VALUE = "UNAVAILABLE_FROM_AUTHORITATIVE_FACT"


class FailureEvidenceStatus(str, Enum):
    # V4.291 canonical values. FAILED remains an alias for historical callers.
    FAULT_ORIGIN = "FAULT_ORIGIN"
    FAILED = "FAULT_ORIGIN"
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
    BLOCKED_BY_CONDITION = "BLOCKED_BY_CONDITION"
    INFORMATION = "INFORMATION"


class FailureEvidenceSourceKind(str, Enum):
    ENTITY = "entity"
    PATH = "path"


class FailureEvidenceJumpKind(str, Enum):
    SOURCE_MODULE = "source_module"
    RUN_TRACE = "run_trace"
    RUNTIME_TOPOLOGY = "runtime_topology"
    EVIDENCE = "evidence"
    RELATED_CONFIG = "related_config"


@dataclass(frozen=True, slots=True)
class FailureEvidenceField:
    name: str
    value: str
    source_kind: str
    source_identity: str
    available: bool = True


@dataclass(frozen=True, slots=True)
class FailureEvidenceJumpTarget:
    kind: FailureEvidenceJumpKind
    label: str
    project_id: str
    module_id: str = ""
    trace_sequence: int = 0
    topology_node_id: str = ""
    freshness_subject_id: str = ""
    editor_target: str = ""
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class BlockedDownstreamProjection:
    path_id: str
    source_visual_entity_id: str
    target_visual_entity_id: str
    reason: str
    source_identity: str
    status: FailureEvidenceStatus = FailureEvidenceStatus.BLOCKED_DOWNSTREAM


@dataclass(frozen=True, slots=True)
class FailureEvidenceDrilldownSnapshot:
    schema: str
    contract: str
    project_id: str
    document_id: str
    run_id: str
    view_revision: int
    trace_revision: int
    topology_revision: int
    selection_kind: FailureEvidenceSourceKind
    selection_id: str
    selected_visual_entity_id: str
    source_kind: str
    source_identity: str
    category: DiagnosticCategory
    status: FailureEvidenceStatus
    causal_links: tuple[ExplicitCausalLink, ...]
    diagnostic_paths: tuple[SceneDiagnosticPath, ...]
    focus_visual_entity_ids: tuple[str, ...]
    causal_chain_complete: bool
    causal_diagnostic_code: str
    cleanup_confirmed: bool
    title: str
    summary: str
    occurred_at: str
    source_module_id: str
    source_node_id: str
    trace_sequence: int
    event_identity: str
    frame_id: str
    evidence_id: str
    generation: str
    expected_input: str
    actual_input: str
    last_valid_value: str
    affected_downstream: tuple[str, ...]
    fields: tuple[FailureEvidenceField, ...]
    jump_targets: tuple[FailureEvidenceJumpTarget, ...]
    blocked_paths: tuple[BlockedDownstreamProjection, ...]
    accepted: bool
    rejection_reason: str
    semantics: str = FAILURE_EVIDENCE_DRILLDOWN_SEMANTICS
    readonly: bool = True
    authoritative: bool = True

    def __post_init__(self) -> None:
        if self.schema != FAILURE_EVIDENCE_DRILLDOWN_SCHEMA:
            raise ValueError("unexpected failure/evidence drilldown schema")
        if self.contract != FAILURE_EVIDENCE_DRILLDOWN_CONTRACT:
            raise ValueError("unexpected failure/evidence drilldown contract")
        if self.semantics != FAILURE_EVIDENCE_DRILLDOWN_SEMANTICS:
            raise ValueError("failure/evidence drilldown must remain diagnostic-only")
        if not self.readonly or not self.authoritative:
            raise ValueError("failure/evidence drilldown cannot own or infer runtime facts")
        if self.accepted and (
            not self.project_id or not self.document_id or not self.run_id or not self.source_identity
        ):
            raise ValueError("accepted drilldown requires pinned project/document/run/source identity")
        if self.accepted and not self.causal_diagnostic_code:
            raise ValueError("accepted drilldown requires explicit causal availability diagnostic")
        if self.category is DiagnosticCategory.CONTROL_CLEANUP and self.status in {
            FailureEvidenceStatus.FAULT_ORIGIN,
            FailureEvidenceStatus.BLOCKED_DOWNSTREAM,
        }:
            raise ValueError("control cleanup cannot be classified as failure")

    def jump(self, kind: FailureEvidenceJumpKind) -> FailureEvidenceJumpTarget | None:
        return next((item for item in self.jump_targets if item.kind is kind), None)


@dataclass(frozen=True, slots=True)
class _SelectedRuntimeFact:
    selection_kind: FailureEvidenceSourceKind
    selection_id: str
    selected_visual_entity_id: str
    source_kind: str
    source_identity: str
    module_id: str
    state: SpatialRuntimeState
    label: str
    detail: str
    source_sequence: int


def _rejected(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    *,
    document_id: str,
    selection_kind: FailureEvidenceSourceKind,
    selection_id: str,
    reason: str,
) -> FailureEvidenceDrilldownSnapshot:
    return FailureEvidenceDrilldownSnapshot(
        schema=FAILURE_EVIDENCE_DRILLDOWN_SCHEMA,
        contract=FAILURE_EVIDENCE_DRILLDOWN_CONTRACT,
        project_id=project.identity.project_id,
        document_id=str(document_id or ""),
        run_id=str(view.run_id or ""),
        view_revision=max(0, int(view.revision)),
        trace_revision=max(0, int(view.run_trace.revision)),
        topology_revision=max(0, int(view.runtime_topology.revision)),
        selection_kind=selection_kind,
        selection_id=str(selection_id or ""),
        selected_visual_entity_id="",
        source_kind="",
        source_identity="",
        category=DiagnosticCategory.INFORMATION,
        status=FailureEvidenceStatus.INFORMATION,
        causal_links=(),
        diagnostic_paths=(),
        focus_visual_entity_ids=(),
        causal_chain_complete=False,
        causal_diagnostic_code="UNKNOWN_UPSTREAM",
        cleanup_confirmed=False,
        title="诊断事实不可用",
        summary="",
        occurred_at="",
        source_module_id="",
        source_node_id="",
        trace_sequence=0,
        event_identity="",
        frame_id="",
        evidence_id="",
        generation="",
        expected_input=UNAVAILABLE_VALUE,
        actual_input=UNAVAILABLE_VALUE,
        last_valid_value=UNAVAILABLE_VALUE,
        affected_downstream=(),
        fields=(),
        jump_targets=(),
        blocked_paths=(),
        accepted=False,
        rejection_reason=str(reason or "failure_evidence_drilldown_rejected"),
    )


def _thaw(value: Any) -> Any:
    if isinstance(value, tuple):
        if all(
            isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str)
            for item in value
        ):
            return {str(key): _thaw(item) for key, item in value}
        return [_thaw(item) for item in value]
    return value


def _stringify(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, Mapping):
        return ", ".join(f"{key}={_stringify(item)}" for key, item in value.items())
    if isinstance(value, (list, tuple, set, frozenset)):
        return ", ".join(_stringify(item) for item in value)
    return str(value)


def _walk_raw(value: Any, names: Iterable[str]) -> Any:
    targets = {str(item).lower() for item in names}
    thawed = _thaw(value)

    def visit(item: Any) -> Any:
        if isinstance(item, Mapping):
            for key, candidate in item.items():
                if str(key).lower() in targets and candidate not in (None, "", (), [], {}):
                    return candidate
            for candidate in item.values():
                found = visit(candidate)
                if found not in (None, "", (), [], {}):
                    return found
        elif isinstance(item, (list, tuple)):
            for candidate in item:
                found = visit(candidate)
                if found not in (None, "", (), [], {}):
                    return found
        return None

    return visit(thawed)


def _walk_values(value: Any, names: Iterable[str]) -> str:
    candidate = _walk_raw(value, names)
    return _stringify(candidate) if candidate not in (None, "") else ""


def _generation_text(generation: RuntimeTopologyGeneration | Mapping[str, Any] | Any) -> str:
    if isinstance(generation, RuntimeTopologyGeneration):
        payload = generation.to_dict()
    elif isinstance(generation, Mapping):
        payload = dict(generation)
    else:
        payload = _thaw(generation)
        if not isinstance(payload, Mapping):
            return ""
    keys = (
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "materialization_id",
    )
    parts = [f"{key}={payload.get(key)}" for key in keys if payload.get(key) not in (None, "")]
    return ", ".join(parts)


def _selected_fact(
    overlay: SpatialRuntimeOverlaySnapshot,
    selection_kind: FailureEvidenceSourceKind,
    selection_id: str,
) -> _SelectedRuntimeFact | None:
    target = str(selection_id or "")
    if selection_kind is FailureEvidenceSourceKind.ENTITY:
        entity: SpatialRuntimeEntityProjection | None = next(
            (item for item in overlay.entities if item.visual_entity_id == target),
            None,
        )
        if entity is None:
            return None
        return _SelectedRuntimeFact(
            selection_kind=selection_kind,
            selection_id=target,
            selected_visual_entity_id=entity.visual_entity_id,
            source_kind=entity.source_kind,
            source_identity=entity.source_identity,
            module_id=entity.module_id,
            state=entity.state,
            label=entity.label,
            detail=entity.detail,
            source_sequence=entity.source_revision,
        )
    path: SpatialRuntimePathProjection | None = next(
        (item for item in overlay.paths if item.path_id == target),
        None,
    )
    if path is None:
        return None
    return _SelectedRuntimeFact(
        selection_kind=selection_kind,
        selection_id=target,
        selected_visual_entity_id=path.source_visual_entity_id,
        source_kind=path.source_kind,
        source_identity=path.source_identity,
        module_id="",
        state=path.state,
        label=path.label,
        detail=path.detail,
        source_sequence=path.source_sequence,
    )


def _trace_sequence(source_identity: str) -> int:
    value = str(source_identity or "")
    if value.startswith("trace:"):
        try:
            return max(0, int(value.split(":", 1)[1]))
        except Exception:
            return 0
    return 0


def _trace_entry(view: ProductRunViewModel, sequence: int) -> ProductRunTraceEntry | None:
    return next((item for item in view.run_trace.entries if item.sequence == sequence), None)


def _topology_node(topology: ProductRuntimeTopology, node_id: str) -> RuntimeTopologyNode | None:
    return next((item for item in topology.nodes if item.node_id == node_id), None)


def _freshness_records(
    topology: ProductRuntimeTopology,
    source_identity: str,
) -> tuple[RuntimeFreshnessRecord, ...]:
    wanted = {item for item in str(source_identity or "").split("|") if item}
    if not wanted:
        return ()
    return tuple(item for item in topology.freshness if item.subject_id in wanted)


def _source_topology_nodes(
    topology: ProductRuntimeTopology,
    fact: _SelectedRuntimeFact,
    trace: ProductRunTraceEntry | None,
    *,
    bindings=None,
) -> tuple[RuntimeTopologyNode, ...]:
    result: dict[str, RuntimeTopologyNode] = {}
    if fact.source_kind == "runtime_topology_node":
        node = _topology_node(topology, fact.source_identity)
        if node is not None:
            result[node.node_id] = node
    elif fact.source_kind == "runtime_topology_projection":
        for node_id in str(fact.source_identity or "").split("|"):
            node = _topology_node(topology, node_id)
            if node is not None:
                result[node.node_id] = node
    elif fact.source_kind == "runtime_topology_freshness":
        subjects = {item for item in str(fact.source_identity or "").split("|") if item}
        for node in topology.nodes:
            if node.freshness_subject_id in subjects:
                result[node.node_id] = node
    if bindings is not None:
        for binding in bindings.bindings:
            if binding.visual_entity_id != fact.selected_visual_entity_id:
                continue
            node = _topology_node(topology, binding.source_node_id)
            if node is not None:
                result[node.node_id] = node
    if trace is not None:
        candidate_ids = [trace.node_id]
        if trace.node_id:
            candidate_ids.append(f"controller:{trace.node_id}")
        if trace.dispatch_id:
            candidate_ids.append(f"dispatch:{trace.dispatch_id}")
        for candidate in candidate_ids:
            node = _topology_node(topology, candidate)
            if node is not None:
                result[node.node_id] = node
    return tuple(result[key] for key in sorted(result))


def _latest_explicit_trace_value(
    view: ProductRunViewModel,
    selected: ProductRunTraceEntry | None,
) -> str:
    if selected is None or selected.caused_by_sequence is None:
        return ""
    parent = _trace_entry(view, int(selected.caused_by_sequence))
    if parent is None:
        return ""
    return f"trace:{parent.sequence} {parent.event} · {parent.outcome or parent.state}"


def _jump_targets(
    project: ProjectSpaceViewModel,
    fact: _SelectedRuntimeFact,
    *,
    trace_sequence: int,
    source_nodes: tuple[RuntimeTopologyNode, ...],
    freshness: tuple[RuntimeFreshnessRecord, ...],
) -> tuple[FailureEvidenceJumpTarget, ...]:
    targets: list[FailureEvidenceJumpTarget] = []
    module_id = fact.module_id
    if not module_id and fact.selected_visual_entity_id.startswith("spatial:module:"):
        module_id = fact.selected_visual_entity_id[len("spatial:module:") :]
    module = module_view_by_id(project, module_id) if module_id else None
    if module is not None:
        targets.append(
            FailureEvidenceJumpTarget(
                kind=FailureEvidenceJumpKind.SOURCE_MODULE,
                label="定位来源模块",
                project_id=project.identity.project_id,
                module_id=module.identity.module_id,
            )
        )
        targets.append(
            FailureEvidenceJumpTarget(
                kind=FailureEvidenceJumpKind.RELATED_CONFIG,
                label=f"打开{module.editor_label}",
                project_id=project.identity.project_id,
                module_id=module.identity.module_id,
                editor_target=module.editor_target,
            )
        )
    if trace_sequence > 0:
        targets.append(
            FailureEvidenceJumpTarget(
                kind=FailureEvidenceJumpKind.RUN_TRACE,
                label=f"打开 Run Trace #{trace_sequence}",
                project_id=project.identity.project_id,
                trace_sequence=trace_sequence,
            )
        )
    for node in source_nodes[:1]:
        targets.append(
            FailureEvidenceJumpTarget(
                kind=FailureEvidenceJumpKind.RUNTIME_TOPOLOGY,
                label=f"打开 Runtime Topology：{node.label or node.node_id}",
                project_id=project.identity.project_id,
                topology_node_id=node.node_id,
            )
        )
    for record in freshness[:1]:
        targets.append(
            FailureEvidenceJumpTarget(
                kind=FailureEvidenceJumpKind.EVIDENCE,
                label=f"打开证据：{record.subject_id}",
                project_id=project.identity.project_id,
                freshness_subject_id=record.subject_id,
            )
        )
    return tuple(targets)


def build_failure_evidence_drilldown(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    overlay: SpatialRuntimeOverlaySnapshot,
    *,
    document_id: str,
    selection_kind: FailureEvidenceSourceKind | str,
    selection_id: str,
) -> FailureEvidenceDrilldownSnapshot:
    try:
        kind = (
            selection_kind
            if isinstance(selection_kind, FailureEvidenceSourceKind)
            else FailureEvidenceSourceKind(str(selection_kind or ""))
        )
    except Exception:
        kind = FailureEvidenceSourceKind.ENTITY
        return _rejected(
            project,
            view,
            document_id=document_id,
            selection_kind=kind,
            selection_id=selection_id,
            reason="unsupported_selection_kind",
        )
    requested_document_id = str(document_id or "")
    if requested_document_id != project.identity.document_id:
        return _rejected(
            project,
            view,
            document_id=requested_document_id,
            selection_kind=kind,
            selection_id=selection_id,
            reason="document_project_identity_mismatch",
        )
    if (
        not overlay.accepted
        or overlay.project_id != project.identity.project_id
        or overlay.document_id != requested_document_id
        or overlay.run_id != view.run_id
    ):
        return _rejected(
            project,
            view,
            document_id=requested_document_id,
            selection_kind=kind,
            selection_id=selection_id,
            reason="overlay_identity_mismatch",
        )
    if (
        overlay.view_revision != view.revision
        or overlay.trace_revision != view.run_trace.revision
        or overlay.topology_revision != view.runtime_topology.revision
    ):
        return _rejected(
            project,
            view,
            document_id=requested_document_id,
            selection_kind=kind,
            selection_id=selection_id,
            reason="overlay_revision_mismatch",
        )
    fact = _selected_fact(overlay, kind, selection_id)
    if fact is None:
        return _rejected(
            project,
            view,
            document_id=requested_document_id,
            selection_kind=kind,
            selection_id=selection_id,
            reason="selected_runtime_fact_not_found",
        )

    sequence = _trace_sequence(fact.source_identity)
    trace = _trace_entry(view, sequence) if sequence else None
    source_nodes = _source_topology_nodes(
        view.runtime_topology,
        fact,
        trace,
        bindings=overlay.binding_snapshot,
    )
    freshness = _freshness_records(view.runtime_topology, fact.source_identity)
    if not freshness:
        freshness = tuple(
            record
            for node in source_nodes
            if node.freshness_subject_id
            for record in view.runtime_topology.freshness
            if record.subject_id == node.freshness_subject_id
        )
    scene_diagnostic = build_scene_first_diagnostic_projection(
        trace=view.run_trace,
        topology=view.runtime_topology,
        bindings=overlay.binding_snapshot,
        spatial_state=fact.state,
        source_identity=fact.source_identity,
        source_visual_entity_id=fact.selected_visual_entity_id,
        trace_entry=trace,
        freshness=(freshness[0] if freshness else None),
        topology_nodes=source_nodes,
        runtime_paths=overlay.paths,
    )
    status = FailureEvidenceStatus(scene_diagnostic.status.value)

    attributes: Any = dict(trace.attributes) if trace is not None else {}
    node_details: Any = dict(source_nodes[0].details) if source_nodes else {}
    authoritative_payload = {"trace": attributes, "topology": node_details}
    selected_freshness = freshness[0] if freshness else None

    frame_id = _walk_values(authoritative_payload, ("frame_id", "source_frame_id"))
    evidence_id = _walk_values(
        authoritative_payload,
        ("evidence_id", "resolved_evidence_id", "detection_id"),
    )
    generation_raw = _walk_raw(
        authoritative_payload,
        ("generation", "source_generation_tuple", "generation_tuple"),
    )
    generation = _generation_text(generation_raw) or _stringify(generation_raw)
    expected = _walk_values(
        authoritative_payload,
        ("expected_input", "expected", "required_input", "expected_value"),
    )
    actual = _walk_values(
        authoritative_payload,
        ("actual_input", "actual", "received_input", "actual_value"),
    )
    last_valid = _walk_values(
        authoritative_payload,
        ("last_valid_value", "last_valid", "previous_valid_value"),
    )
    occurred_at = trace.observed_at if trace is not None else view.runtime_topology.observed_at
    source_node_id = source_nodes[0].node_id if source_nodes else (trace.node_id if trace else "")
    event_identity = (
        f"trace:{trace.sequence}"
        if trace is not None
        else fact.source_identity
    )

    if selected_freshness is not None:
        frame_id = frame_id or selected_freshness.frame_id
        generation = generation or _generation_text(selected_freshness.generation)
        occurred_at = selected_freshness.observed_at or occurred_at
        expected = expected or (
            f"freshness <= {selected_freshness.max_age_ms} ms; generation must match"
            if selected_freshness.max_age_ms is not None
            else "fresh evidence with matching generation"
        )
        actual = actual or (
            f"status={selected_freshness.status}; age_ms={selected_freshness.age_ms}; "
            f"reason={selected_freshness.reason or '-'}"
        )
        last_valid = last_valid or (
            f"frame_id={selected_freshness.frame_id or '-'}; "
            f"source_timestamp={selected_freshness.source_timestamp or '-'}"
        )
    if trace is not None:
        actual = actual or trace.detail or trace.outcome or trace.state
        last_valid = last_valid or _latest_explicit_trace_value(view, trace)
    if source_nodes:
        actual = actual or f"topology_status={source_nodes[0].status}; details={_stringify(node_details)}"
    expected = expected or UNAVAILABLE_VALUE
    actual = actual or UNAVAILABLE_VALUE
    last_valid = last_valid or UNAVAILABLE_VALUE

    # SceneDiagnosticPath owns an independent diagnostic:* identity.  Existing
    # runtime paths may be restyled only when the diagnostic carries an explicit
    # runtime_path:<path_id> target identity and the referenced path still matches
    # the same source/target visual identities.  Topology-only diagnostic paths
    # remain standalone Scene-first items and must never masquerade as runtime
    # path identities.
    runtime_paths_by_id = {item.path_id: item for item in overlay.paths}
    blocked_items: list[BlockedDownstreamProjection] = []
    runtime_path_prefix = "runtime_path:"
    for item in scene_diagnostic.diagnostic_paths:
        if item.status is not DiagnosticStatus.BLOCKED_DOWNSTREAM:
            continue
        if not item.target_identity.startswith(runtime_path_prefix):
            continue
        runtime_path_id = item.target_identity[len(runtime_path_prefix) :]
        runtime_path = runtime_paths_by_id.get(runtime_path_id)
        if runtime_path is None:
            continue
        if (
            runtime_path.source_visual_entity_id != item.source_visual_entity_id
            or runtime_path.target_visual_entity_id != item.target_visual_entity_id
        ):
            continue
        blocked_items.append(
            BlockedDownstreamProjection(
                path_id=runtime_path.path_id,
                source_visual_entity_id=runtime_path.source_visual_entity_id,
                target_visual_entity_id=runtime_path.target_visual_entity_id,
                reason=f"explicit runtime path downstream from {item.source_identity}",
                source_identity=item.source_identity,
            )
        )
    blocked_paths = tuple(blocked_items)
    affected = tuple(
        dict.fromkeys(item.target_visual_entity_id for item in blocked_paths)
    )

    module_id = fact.module_id
    if not module_id and fact.selected_visual_entity_id.startswith("spatial:module:"):
        module_id = fact.selected_visual_entity_id[len("spatial:module:") :]

    fields = (
        FailureEvidenceField("诊断分类", scene_diagnostic.category.value, fact.source_kind, fact.source_identity),
        FailureEvidenceField("诊断状态", scene_diagnostic.status.value, fact.source_kind, fact.source_identity),
        FailureEvidenceField("因果链", scene_diagnostic.causal_diagnostic_code, fact.source_kind, fact.source_identity),
        FailureEvidenceField("故障/证据来源", fact.label or fact.source_kind, fact.source_kind, fact.source_identity),
        FailureEvidenceField("发生时间", occurred_at or UNAVAILABLE_VALUE, fact.source_kind, fact.source_identity, bool(occurred_at)),
        FailureEvidenceField("run_id", view.run_id, "product_run_viewmodel", f"view_revision:{view.revision}"),
        FailureEvidenceField("event / trace identity", event_identity, fact.source_kind, fact.source_identity),
        FailureEvidenceField("frame_id", frame_id or UNAVAILABLE_VALUE, fact.source_kind, fact.source_identity, bool(frame_id)),
        FailureEvidenceField("evidence_id", evidence_id or UNAVAILABLE_VALUE, fact.source_kind, fact.source_identity, bool(evidence_id)),
        FailureEvidenceField("generation", generation or UNAVAILABLE_VALUE, fact.source_kind, fact.source_identity, bool(generation)),
        FailureEvidenceField("预期输入", expected, fact.source_kind, fact.source_identity, expected != UNAVAILABLE_VALUE),
        FailureEvidenceField("实际输入", actual, fact.source_kind, fact.source_identity, actual != UNAVAILABLE_VALUE),
        FailureEvidenceField("最后有效值", last_valid, fact.source_kind, fact.source_identity, last_valid != UNAVAILABLE_VALUE),
    )
    jumps = _jump_targets(
        project,
        _SelectedRuntimeFact(
            selection_kind=fact.selection_kind,
            selection_id=fact.selection_id,
            selected_visual_entity_id=fact.selected_visual_entity_id,
            source_kind=fact.source_kind,
            source_identity=fact.source_identity,
            module_id=module_id,
            state=fact.state,
            label=fact.label,
            detail=fact.detail,
            source_sequence=fact.source_sequence,
        ),
        trace_sequence=sequence,
        source_nodes=source_nodes,
        freshness=freshness,
    )
    summary = fact.detail or (
        trace.detail if trace is not None else "Authoritative runtime diagnostic fact"
    )
    return FailureEvidenceDrilldownSnapshot(
        schema=FAILURE_EVIDENCE_DRILLDOWN_SCHEMA,
        contract=FAILURE_EVIDENCE_DRILLDOWN_CONTRACT,
        project_id=project.identity.project_id,
        document_id=requested_document_id,
        run_id=view.run_id,
        view_revision=view.revision,
        trace_revision=view.run_trace.revision,
        topology_revision=view.runtime_topology.revision,
        selection_kind=kind,
        selection_id=str(selection_id),
        selected_visual_entity_id=fact.selected_visual_entity_id,
        source_kind=fact.source_kind,
        source_identity=fact.source_identity,
        category=scene_diagnostic.category,
        status=status,
        causal_links=scene_diagnostic.causal_links,
        diagnostic_paths=scene_diagnostic.diagnostic_paths,
        focus_visual_entity_ids=scene_diagnostic.focus_visual_entity_ids,
        causal_chain_complete=scene_diagnostic.causal_chain_complete,
        causal_diagnostic_code=scene_diagnostic.causal_diagnostic_code,
        cleanup_confirmed=scene_diagnostic.cleanup_confirmed,
        title=f"{scene_diagnostic.category.value} · {status.value} · {fact.label or fact.source_kind}",
        summary=summary,
        occurred_at=occurred_at,
        source_module_id=module_id,
        source_node_id=source_node_id,
        trace_sequence=sequence,
        event_identity=event_identity,
        frame_id=frame_id,
        evidence_id=evidence_id,
        generation=generation,
        expected_input=expected,
        actual_input=actual,
        last_valid_value=last_valid,
        affected_downstream=affected,
        fields=fields,
        jump_targets=jumps,
        blocked_paths=blocked_paths,
        accepted=True,
        rejection_reason="",
    )


__all__ = [
    "FAILURE_EVIDENCE_DRILLDOWN_SCHEMA",
    "FAILURE_EVIDENCE_DRILLDOWN_CONTRACT",
    "FAILURE_EVIDENCE_DRILLDOWN_SEMANTICS",
    "UNAVAILABLE_VALUE",
    "FailureEvidenceStatus",
    "DiagnosticCategory",
    "FailureEvidenceSourceKind",
    "FailureEvidenceJumpKind",
    "FailureEvidenceField",
    "FailureEvidenceJumpTarget",
    "BlockedDownstreamProjection",
    "FailureEvidenceDrilldownSnapshot",
    "build_failure_evidence_drilldown",
]
