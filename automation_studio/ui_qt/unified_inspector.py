from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from automation_studio.product_run_trace import (
    TRACE_CATEGORY_FAILURE,
    ProductRunTraceEntry,
)
from automation_studio.product_run_viewmodel import ProductRunViewModel
from automation_studio.product_runtime_topology import (
    FRESHNESS_STALE,
    RuntimeFreshnessRecord,
    RuntimeTopologyNode,
    TOPOLOGY_STATUS_UNAVAILABLE,
    TOPOLOGY_STATUS_UNKNOWN,
)

from .failure_evidence_drilldown import (
    FailureEvidenceDrilldownSnapshot,
    FailureEvidenceJumpKind,
)
from .scene_first_diagnostics import DiagnosticCategory, DiagnosticStatus
from .project_navigation import ModuleKind, ProjectSpaceViewModel, module_view_by_id
from .spatial_runtime_overlay import (
    SpatialRuntimeOverlaySnapshot,
    runtime_topology_node_module_kind,
    runtime_trace_entry_module_kind,
)

UNIFIED_INSPECTOR_SCHEMA = "unified_inspector_projection_v0_2"
UNIFIED_INSPECTOR_CONTRACT = (
    "scene_first_one_identity_routed_existing_readonly_detail_provider_navigation_v0_2"
)
UNIFIED_INSPECTOR_SEMANTICS = "READONLY_INSPECTOR_NAVIGATION_PROJECTION"


class UnifiedInspectorTargetKind(str, Enum):
    ACTIVE_GOAL = "active_goal"
    INPUT_OWNERSHIP_OWNER = "input_ownership_owner"
    LATEST_WARNING = "latest_warning"
    FIRST_FAULT = "first_fault"
    BLOCKED_DOWNSTREAM = "blocked_downstream"
    TRACE_EVENT = "trace_event"
    EVIDENCE_SOURCE = "evidence_source"
    RELEVANT_CONFIG = "relevant_config"
    NODE_DETAILS = "node_details"
    RESOURCE_DETAILS = "resource_details"


class UnifiedInspectorProviderKind(str, Enum):
    NODE_INSPECTOR = "node_inspector"
    RESOURCE_DETAIL = "resource_detail"
    RUN_MONITOR = "run_monitor"
    FAILURE_EVIDENCE = "failure_evidence"
    RUN_TRACE = "run_trace"
    RUNTIME_TOPOLOGY = "runtime_topology"
    EVIDENCE = "evidence"
    MODULE_EDITOR = "module_editor"


_RUNTIME_TARGETS = frozenset(
    {
        UnifiedInspectorTargetKind.ACTIVE_GOAL,
        UnifiedInspectorTargetKind.INPUT_OWNERSHIP_OWNER,
        UnifiedInspectorTargetKind.LATEST_WARNING,
        UnifiedInspectorTargetKind.FIRST_FAULT,
        UnifiedInspectorTargetKind.BLOCKED_DOWNSTREAM,
        UnifiedInspectorTargetKind.TRACE_EVENT,
        UnifiedInspectorTargetKind.EVIDENCE_SOURCE,
    }
)


@dataclass(frozen=True, slots=True)
class InspectorTargetIdentity:
    target_id: str
    kind: UnifiedInspectorTargetKind
    provider: UnifiedInspectorProviderKind
    label: str
    detail: str
    project_id: str
    document_id: str
    module_id: str = ""
    node_id: str = ""
    resource_id: str = ""
    run_id: str = ""
    view_revision: int = 0
    trace_revision: int = 0
    topology_revision: int = 0
    trace_sequence: int = 0
    topology_node_id: str = ""
    freshness_subject_id: str = ""
    runtime_path_id: str = ""
    editor_target: str = ""
    source_kind: str = ""
    source_identity: str = ""
    diagnostic_category: str = ""
    diagnostic_status: str = ""
    causal_diagnostic_code: str = ""
    readonly: bool = True
    authoritative: bool = True

    def __post_init__(self) -> None:
        if not self.target_id or not self.project_id or not self.document_id:
            raise ValueError("inspector target requires target/project/document identity")
        if not self.readonly or not self.authoritative:
            raise ValueError("unified inspector target cannot own or mutate product facts")
        if self.module_id and not self.module_id.startswith(f"{self.project_id}:"):
            raise ValueError("inspector module identity does not belong to project")
        if self.kind in _RUNTIME_TARGETS:
            if not self.run_id or not self.source_kind or not self.source_identity:
                raise ValueError("runtime inspector target requires pinned authoritative identity")
        if self.diagnostic_category and self.diagnostic_category not in {item.value for item in DiagnosticCategory}:
            raise ValueError("inspector diagnostic category must be canonical")
        if self.diagnostic_status and self.diagnostic_status not in {item.value for item in DiagnosticStatus}:
            raise ValueError("inspector diagnostic status must be canonical")
        if self.causal_diagnostic_code and self.causal_diagnostic_code not in {
            "CAUSAL_CHAIN_COMPLETE",
            "CAUSAL_CHAIN_INCOMPLETE",
            "UNMAPPED_CAUSE",
            "UNKNOWN_UPSTREAM",
        }:
            raise ValueError("inspector causal diagnostic code must be explicit")
        if self.diagnostic_category == DiagnosticCategory.CONTROL_CLEANUP.value and self.diagnostic_status in {
            DiagnosticStatus.FAULT_ORIGIN.value,
            DiagnosticStatus.BLOCKED_DOWNSTREAM.value,
        }:
            raise ValueError("control cleanup cannot be presented as failure")
        if self.provider is UnifiedInspectorProviderKind.RUN_TRACE and self.trace_sequence <= 0:
            raise ValueError("run trace provider requires a positive trace sequence")
        if (
            self.provider is UnifiedInspectorProviderKind.RUNTIME_TOPOLOGY
            and not self.topology_node_id
        ):
            raise ValueError("runtime topology provider requires topology node identity")
        if self.provider is UnifiedInspectorProviderKind.EVIDENCE and not self.freshness_subject_id:
            raise ValueError("evidence provider requires freshness subject identity")
        if self.provider is UnifiedInspectorProviderKind.NODE_INSPECTOR and not self.node_id:
            raise ValueError("node inspector provider requires node identity")
        if self.provider is UnifiedInspectorProviderKind.RESOURCE_DETAIL and not self.resource_id:
            raise ValueError("resource detail provider requires resource identity")


@dataclass(frozen=True, slots=True)
class UnifiedInspectorProjection:
    schema: str
    contract: str
    project_id: str
    document_id: str
    run_id: str
    view_revision: int
    trace_revision: int
    topology_revision: int
    targets: tuple[InspectorTargetIdentity, ...]
    active_target_id: str
    accepted: bool
    rejection_reason: str
    semantics: str = UNIFIED_INSPECTOR_SEMANTICS
    readonly: bool = True
    authoritative: bool = True

    def __post_init__(self) -> None:
        if self.schema != UNIFIED_INSPECTOR_SCHEMA:
            raise ValueError("unexpected unified inspector schema")
        if self.contract != UNIFIED_INSPECTOR_CONTRACT:
            raise ValueError("unexpected unified inspector contract")
        if self.semantics != UNIFIED_INSPECTOR_SEMANTICS:
            raise ValueError("unified inspector must remain a navigation projection")
        if not self.readonly or not self.authoritative:
            raise ValueError("unified inspector cannot own runtime or editor facts")
        ids = tuple(item.target_id for item in self.targets)
        if len(ids) != len(set(ids)):
            raise ValueError("unified inspector target ids must be unique")
        if self.active_target_id and self.active_target_id not in ids:
            raise ValueError("active inspector target is not present in projection")
        if self.accepted and (not self.project_id or not self.document_id):
            raise ValueError("accepted inspector projection requires project/document identity")

    def target(self, kind: UnifiedInspectorTargetKind) -> InspectorTargetIdentity | None:
        return next((item for item in self.targets if item.kind is kind), None)

    def target_by_id(self, target_id: str) -> InspectorTargetIdentity | None:
        return next((item for item in self.targets if item.target_id == str(target_id)), None)


def rejected_unified_inspector_projection(
    project: ProjectSpaceViewModel,
    *,
    reason: str,
) -> UnifiedInspectorProjection:
    return UnifiedInspectorProjection(
        schema=UNIFIED_INSPECTOR_SCHEMA,
        contract=UNIFIED_INSPECTOR_CONTRACT,
        project_id=project.identity.project_id,
        document_id=project.identity.document_id,
        run_id="",
        view_revision=0,
        trace_revision=0,
        topology_revision=0,
        targets=(),
        active_target_id="",
        accepted=False,
        rejection_reason=str(reason or "unified_inspector_projection_rejected"),
    )


def _module_id(project: ProjectSpaceViewModel, kind: ModuleKind | None) -> str:
    if kind is None:
        return ""
    candidate = f"{project.identity.project_id}:{kind.value}"
    module = module_view_by_id(project, candidate)
    return module.identity.module_id if module is not None else ""


def _module_id_from_visual(project_id: str, visual_id: str) -> str:
    prefix = "spatial:module:"
    candidate = str(visual_id or "")
    if candidate.startswith(prefix):
        module_id = candidate[len(prefix) :]
        if module_id.startswith(f"{project_id}:"):
            return module_id
    return ""


def _latest_entry(
    entries: Iterable[ProductRunTraceEntry],
    predicate,
) -> ProductRunTraceEntry | None:
    matches = [item for item in entries if predicate(item)]
    return max(matches, key=lambda item: item.sequence) if matches else None


def _trace_target(
    *,
    kind: UnifiedInspectorTargetKind,
    label: str,
    detail: str,
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    entry: ProductRunTraceEntry,
    provider: UnifiedInspectorProviderKind = UnifiedInspectorProviderKind.RUN_TRACE,
    diagnostic_category: str = "",
    diagnostic_status: str = "",
    causal_diagnostic_code: str = "",
) -> InspectorTargetIdentity:
    module_id = _module_id(project, runtime_trace_entry_module_kind(entry))
    return InspectorTargetIdentity(
        target_id=f"{kind.value}:trace:{entry.sequence}",
        kind=kind,
        provider=provider,
        label=label,
        detail=detail or entry.detail or entry.event,
        project_id=project.identity.project_id,
        document_id=project.identity.document_id,
        module_id=module_id,
        node_id=entry.node_id,
        run_id=view.run_id,
        view_revision=view.revision,
        trace_revision=view.run_trace.revision,
        topology_revision=view.runtime_topology.revision,
        trace_sequence=entry.sequence,
        source_kind="run_trace_entry",
        source_identity=f"trace:{entry.sequence}",
        diagnostic_category=diagnostic_category,
        diagnostic_status=diagnostic_status,
        causal_diagnostic_code=causal_diagnostic_code,
    )


def _freshness_target(
    *,
    kind: UnifiedInspectorTargetKind,
    label: str,
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    record: RuntimeFreshnessRecord,
) -> InspectorTargetIdentity:
    return InspectorTargetIdentity(
        target_id=f"{kind.value}:evidence:{record.subject_id}",
        kind=kind,
        provider=UnifiedInspectorProviderKind.EVIDENCE,
        label=label,
        detail=record.reason or f"freshness={record.status}",
        project_id=project.identity.project_id,
        document_id=project.identity.document_id,
        module_id=_module_id(project, ModuleKind.OBSERVERS),
        run_id=view.run_id,
        view_revision=view.revision,
        trace_revision=view.run_trace.revision,
        topology_revision=view.runtime_topology.revision,
        freshness_subject_id=record.subject_id,
        source_kind="runtime_topology_freshness",
        source_identity=f"freshness:{record.subject_id}",
        diagnostic_category=DiagnosticCategory.EVIDENCE.value,
        diagnostic_status=(
            DiagnosticStatus.STALE.value
            if record.status == FRESHNESS_STALE
            else DiagnosticStatus.INVALID.value
        ),
        causal_diagnostic_code="UNKNOWN_UPSTREAM",
    )


def _topology_target(
    *,
    kind: UnifiedInspectorTargetKind,
    label: str,
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    node: RuntimeTopologyNode,
    module_id: str = "",
) -> InspectorTargetIdentity:
    return InspectorTargetIdentity(
        target_id=f"{kind.value}:topology:{node.node_id}",
        kind=kind,
        provider=UnifiedInspectorProviderKind.RUNTIME_TOPOLOGY,
        label=label,
        detail=f"{node.label or node.node_id} · {node.status}",
        project_id=project.identity.project_id,
        document_id=project.identity.document_id,
        module_id=module_id or _module_id(project, runtime_topology_node_module_kind(node)),
        run_id=view.run_id,
        view_revision=view.revision,
        trace_revision=view.run_trace.revision,
        topology_revision=view.runtime_topology.revision,
        topology_node_id=node.node_id,
        freshness_subject_id=node.freshness_subject_id,
        source_kind="runtime_topology_node",
        source_identity=node.node_id,
    )


def _related_config_target(
    project: ProjectSpaceViewModel,
    *,
    module_id: str,
    editor_target: str = "",
    detail: str = "",
) -> InspectorTargetIdentity | None:
    module = module_view_by_id(project, module_id)
    if module is None:
        return None
    return InspectorTargetIdentity(
        target_id=f"relevant_config:module:{module.identity.module_id}",
        kind=UnifiedInspectorTargetKind.RELEVANT_CONFIG,
        provider=UnifiedInspectorProviderKind.MODULE_EDITOR,
        label="Jump to Relevant Config",
        detail=detail or f"{module.label} · {module.editor_label}",
        project_id=project.identity.project_id,
        document_id=project.identity.document_id,
        module_id=module.identity.module_id,
        editor_target=str(editor_target or module.editor_target),
        source_kind="project_module_view",
        source_identity=module.identity.module_id,
    )


def build_unified_inspector_projection(
    project: ProjectSpaceViewModel,
    *,
    view: ProductRunViewModel | None = None,
    overlay: SpatialRuntimeOverlaySnapshot | None = None,
    drilldown: FailureEvidenceDrilldownSnapshot | None = None,
    selected_module_id: str = "",
    selected_node_id: str = "",
    selected_resource_id: str = "",
) -> UnifiedInspectorProjection:
    project_id = project.identity.project_id
    document_id = project.identity.document_id
    targets: list[InspectorTargetIdentity] = []

    if selected_node_id:
        targets.append(
            InspectorTargetIdentity(
                target_id=f"node_details:{selected_node_id}",
                kind=UnifiedInspectorTargetKind.NODE_DETAILS,
                provider=UnifiedInspectorProviderKind.NODE_INSPECTOR,
                label="Open Node Inspector",
                detail=selected_node_id,
                project_id=project_id,
                document_id=document_id,
                node_id=str(selected_node_id),
                source_kind="blueprint_node_identity",
                source_identity=str(selected_node_id),
            )
        )
    if selected_resource_id:
        targets.append(
            InspectorTargetIdentity(
                target_id=f"resource_details:{selected_resource_id}",
                kind=UnifiedInspectorTargetKind.RESOURCE_DETAILS,
                provider=UnifiedInspectorProviderKind.RESOURCE_DETAIL,
                label="Open Resource Detail",
                detail=selected_resource_id,
                project_id=project_id,
                document_id=document_id,
                resource_id=str(selected_resource_id),
                source_kind="blueprint_resource_identity",
                source_identity=str(selected_resource_id),
            )
        )

    runtime_accepted = bool(
        view is not None
        and overlay is not None
        and overlay.accepted
        and view.run_id
        and overlay.project_id == project_id
        and overlay.document_id == document_id
        and overlay.run_id == view.run_id
        and overlay.view_revision == view.revision
        and overlay.trace_revision == view.run_trace.revision
        and overlay.topology_revision == view.runtime_topology.revision
    )
    drilldown_accepted = bool(
        runtime_accepted
        and view is not None
        and drilldown is not None
        and drilldown.accepted
        and drilldown.project_id == project_id
        and drilldown.document_id == document_id
        and drilldown.run_id == view.run_id
        and drilldown.view_revision == view.revision
        and drilldown.trace_revision == view.run_trace.revision
        and drilldown.topology_revision == view.runtime_topology.revision
    )

    config_target: InspectorTargetIdentity | None = None
    if drilldown_accepted and drilldown is not None:
        jump = drilldown.jump(FailureEvidenceJumpKind.RELATED_CONFIG)
        if jump is not None and jump.enabled:
            config_target = _related_config_target(
                project,
                module_id=jump.module_id,
                editor_target=jump.editor_target,
                detail=drilldown.summary,
            )
    if config_target is None and selected_module_id:
        config_target = _related_config_target(project, module_id=selected_module_id)
    if config_target is not None:
        targets.append(config_target)

    if runtime_accepted and view is not None and overlay is not None:
        entries = view.run_trace.entries
        active_goal = _latest_entry(
            entries,
            lambda item: item.event in {
                "active_goal_transitioned",
                "active_goal_dispatch_started",
                "active_goal_dispatch_resolved",
            }
            and bool(item.goal_id or item.dispatch_id),
        )
        if active_goal is not None:
            targets.append(
                _trace_target(
                    kind=UnifiedInspectorTargetKind.ACTIVE_GOAL,
                    label="Jump to Active Goal",
                    detail=active_goal.goal_id or active_goal.dispatch_id or active_goal.detail,
                    project=project,
                    view=view,
                    entry=active_goal,
                    provider=UnifiedInspectorProviderKind.RUN_MONITOR,
                )
            )

        input_node = next(
            (node for node in view.runtime_topology.nodes if node.kind == "input_ownership"),
            None,
        )
        if input_node is not None:
            source_ids = [
                edge.source_id
                for edge in view.runtime_topology.edges
                if edge.target_id == input_node.node_id and edge.relation in {"uses", "releases"}
            ]
            owner_node = next(
                (
                    node
                    for source_id in reversed(source_ids)
                    for node in view.runtime_topology.nodes
                    if node.node_id == source_id
                ),
                None,
            )
            # A terminal topology may retain the ownership edge after the
            # ephemeral controller-task node has been removed. Resolve that
            # source through the existing ordered Trace, then select the
            # corresponding authoritative controller topology node.
            if owner_node is None:
                task_ids = {
                    source_id.split(":", 1)[1]
                    for source_id in source_ids
                    if source_id.startswith("controller:") and ":" in source_id
                }
                owner_entry = _latest_entry(
                    entries,
                    lambda item: bool(item.node_id)
                    and bool(item.task_id)
                    and (not task_ids or item.task_id in task_ids)
                    and item.event in {
                        "controller_task_started",
                        "controller_task_finished",
                        "inflight_task_input_ownership_released",
                    },
                )
                if owner_entry is not None:
                    controller_node_id = f"controller:{owner_entry.node_id}"
                    owner_node = next(
                        (
                            node
                            for node in view.runtime_topology.nodes
                            if node.node_id == controller_node_id
                        ),
                        None,
                    )
            owner_node = owner_node or input_node
            binding = (
                overlay.binding_snapshot.binding_for_node(owner_node.node_id)
                if overlay.binding_snapshot is not None
                else None
            )
            module_id = binding.module_id if binding is not None else ""
            if not module_id:
                module_id = _module_id(project, runtime_topology_node_module_kind(owner_node))
            if not module_id and owner_node.node_id == "unique_runner":
                module_id = _module_id(project, ModuleKind.ORCHESTRATOR)
            targets.append(
                _topology_target(
                    kind=UnifiedInspectorTargetKind.INPUT_OWNERSHIP_OWNER,
                    label="Jump to InputOwnership Owner",
                    project=project,
                    view=view,
                    node=owner_node,
                    module_id=module_id or _module_id(project, ModuleKind.CONTROL_CONFIG),
                )
            )

        warning_records = [
            item
            for item in view.runtime_topology.freshness
            if item.status in {FRESHNESS_STALE, TOPOLOGY_STATUS_UNKNOWN, TOPOLOGY_STATUS_UNAVAILABLE}
        ]
        if warning_records:
            latest_warning = max(
                warning_records,
                key=lambda item: (item.observed_at, item.subject_id),
            )
            targets.append(
                _freshness_target(
                    kind=UnifiedInspectorTargetKind.LATEST_WARNING,
                    label="Jump to Latest Warning",
                    project=project,
                    view=view,
                    record=latest_warning,
                )
            )
        else:
            warning_entry = _latest_entry(
                entries,
                lambda item: (
                    str(item.state or "").strip().upper()
                    in {
                        "STALE", "UNAVAILABLE", "REFUSED", "INVALID",
                        "FAILED", "ERROR", "TIMEOUT", "TIMED_OUT",
                    }
                    or str(item.outcome or "").strip().upper()
                    in {
                        "STALE", "UNAVAILABLE", "REFUSED", "INVALID",
                        "FAILED", "ERROR", "TIMEOUT", "TIMED_OUT",
                    }
                    or item.event
                    in {
                        "evidence_stale",
                        "evidence_unavailable",
                        "action_refused",
                        "runtime_target_invalid",
                    }
                ),
            )
            if warning_entry is not None:
                warning_status = next(
                    (
                        value
                        for value in (
                            str(warning_entry.state or "").strip().upper(),
                            str(warning_entry.outcome or "").strip().upper(),
                        )
                        if value in {
                            "STALE", "UNAVAILABLE", "REFUSED", "INVALID",
                            "FAILED", "ERROR", "TIMEOUT", "TIMED_OUT",
                        }
                    ),
                    "INVALID",
                )
                targets.append(
                    _trace_target(
                        kind=UnifiedInspectorTargetKind.LATEST_WARNING,
                        label="Jump to Latest Warning",
                        detail=warning_entry.detail,
                        project=project,
                        view=view,
                        entry=warning_entry,
                        diagnostic_category=(
                            DiagnosticCategory.EVIDENCE.value
                            if warning_status == "STALE"
                            else DiagnosticCategory.FAILURE.value
                        ),
                        diagnostic_status=(
                            DiagnosticStatus.STALE.value
                            if warning_status == "STALE"
                            else (
                                DiagnosticStatus.REFUSED.value
                                if warning_status == "REFUSED"
                                else (
                                    DiagnosticStatus.TIMEOUT.value
                                    if warning_status in {"TIMEOUT", "TIMED_OUT"}
                                    else (
                                        DiagnosticStatus.FAULT_ORIGIN.value
                                        if warning_status in {"FAILED", "ERROR"}
                                        else DiagnosticStatus.INVALID.value
                                    )
                                )
                            )
                        ),
                        causal_diagnostic_code="UNKNOWN_UPSTREAM",
                    )
                )

        first_fault_entry: ProductRunTraceEntry | None = None
        if view.run_trace.failure_chain:
            first_sequence = view.run_trace.failure_chain[0].sequence
            first_fault_entry = next(
                (item for item in entries if item.sequence == first_sequence),
                None,
            )
        if first_fault_entry is None:
            first_fault_entry = next(
                (
                    item
                    for item in entries
                    if item.category == TRACE_CATEGORY_FAILURE
                    or str(item.state or "").strip().upper()
                    in {"FAILED", "ERROR", "TIMEOUT", "TIMED_OUT"}
                    or str(item.outcome or "").strip().upper()
                    in {"FAILED", "ERROR", "TIMEOUT", "TIMED_OUT"}
                ),
                None,
            )
        if first_fault_entry is not None:
            targets.append(
                _trace_target(
                    kind=UnifiedInspectorTargetKind.FIRST_FAULT,
                    label="Jump to First Fault",
                    detail=first_fault_entry.detail,
                    project=project,
                    view=view,
                    entry=first_fault_entry,
                    diagnostic_category=DiagnosticCategory.FAILURE.value,
                    diagnostic_status=DiagnosticStatus.FAULT_ORIGIN.value,
                    causal_diagnostic_code=(
                        drilldown.causal_diagnostic_code
                        if drilldown_accepted
                        and drilldown is not None
                        and drilldown.trace_sequence == first_fault_entry.sequence
                        else (
                            "CAUSAL_CHAIN_COMPLETE"
                            if first_fault_entry.caused_by_sequence > 0
                            else "UNKNOWN_UPSTREAM"
                        )
                    ),
                )
            )

        trace_entry: ProductRunTraceEntry | None = None
        if drilldown_accepted and drilldown is not None and drilldown.trace_sequence > 0:
            trace_entry = next(
                (item for item in entries if item.sequence == drilldown.trace_sequence),
                None,
            )
        if trace_entry is None and entries:
            trace_entry = max(entries, key=lambda item: item.sequence)
        if trace_entry is not None:
            targets.append(
                _trace_target(
                    kind=UnifiedInspectorTargetKind.TRACE_EVENT,
                    label="Jump to Trace Event",
                    detail=trace_entry.detail,
                    project=project,
                    view=view,
                    entry=trace_entry,
                )
            )

        evidence_record: RuntimeFreshnessRecord | None = None
        if drilldown_accepted and drilldown is not None:
            evidence_jump = drilldown.jump(FailureEvidenceJumpKind.EVIDENCE)
            subject = evidence_jump.freshness_subject_id if evidence_jump is not None else ""
            if subject:
                evidence_record = view.runtime_topology.freshness_for(subject)
        if evidence_record is None and view.runtime_topology.freshness:
            evidence_record = max(
                view.runtime_topology.freshness,
                key=lambda item: (item.observed_at, item.subject_id),
            )
        if evidence_record is not None:
            targets.append(
                _freshness_target(
                    kind=UnifiedInspectorTargetKind.EVIDENCE_SOURCE,
                    label="Jump to Evidence Source",
                    project=project,
                    view=view,
                    record=evidence_record,
                )
            )

        if drilldown_accepted and drilldown is not None and drilldown.blocked_paths:
            blocked = drilldown.blocked_paths[0]
            module_id = _module_id_from_visual(project_id, blocked.target_visual_entity_id)
            targets.append(
                InspectorTargetIdentity(
                    target_id=f"blocked_downstream:path:{blocked.path_id}",
                    kind=UnifiedInspectorTargetKind.BLOCKED_DOWNSTREAM,
                    provider=UnifiedInspectorProviderKind.FAILURE_EVIDENCE,
                    label="Jump to Blocked Downstream",
                    detail=blocked.reason,
                    project_id=project_id,
                    document_id=document_id,
                    module_id=module_id,
                    run_id=view.run_id,
                    view_revision=view.revision,
                    trace_revision=view.run_trace.revision,
                    topology_revision=view.runtime_topology.revision,
                    runtime_path_id=blocked.path_id,
                    source_kind="failure_evidence_blocked_path",
                    source_identity=blocked.source_identity,
                    diagnostic_category=DiagnosticCategory.FAILURE.value,
                    diagnostic_status=DiagnosticStatus.BLOCKED_DOWNSTREAM.value,
                    causal_diagnostic_code=drilldown.causal_diagnostic_code,
                )
            )

    deduped: list[InspectorTargetIdentity] = []
    seen: set[tuple[UnifiedInspectorTargetKind, str]] = set()
    for target in targets:
        key = (target.kind, target.target_id)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(target)

    preferred = (
        UnifiedInspectorTargetKind.FIRST_FAULT,
        UnifiedInspectorTargetKind.ACTIVE_GOAL,
        UnifiedInspectorTargetKind.LATEST_WARNING,
        UnifiedInspectorTargetKind.RELEVANT_CONFIG,
        UnifiedInspectorTargetKind.NODE_DETAILS,
        UnifiedInspectorTargetKind.RESOURCE_DETAILS,
    )
    active_target_id = ""
    for kind in preferred:
        candidate = next((item for item in deduped if item.kind is kind), None)
        if candidate is not None:
            active_target_id = candidate.target_id
            break
    if not active_target_id and deduped:
        active_target_id = deduped[0].target_id

    return UnifiedInspectorProjection(
        schema=UNIFIED_INSPECTOR_SCHEMA,
        contract=UNIFIED_INSPECTOR_CONTRACT,
        project_id=project_id,
        document_id=document_id,
        run_id=(view.run_id if runtime_accepted and view is not None else ""),
        view_revision=(view.revision if runtime_accepted and view is not None else 0),
        trace_revision=(view.run_trace.revision if runtime_accepted and view is not None else 0),
        topology_revision=(view.runtime_topology.revision if runtime_accepted and view is not None else 0),
        targets=tuple(deduped),
        active_target_id=active_target_id,
        accepted=True,
        rejection_reason="",
    )


__all__ = [
    "UNIFIED_INSPECTOR_SCHEMA",
    "UNIFIED_INSPECTOR_CONTRACT",
    "UNIFIED_INSPECTOR_SEMANTICS",
    "UnifiedInspectorTargetKind",
    "UnifiedInspectorProviderKind",
    "InspectorTargetIdentity",
    "UnifiedInspectorProjection",
    "rejected_unified_inspector_projection",
    "build_unified_inspector_projection",
]
