from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterable, Mapping

from automation_studio.project_module_authoring import (
    DEFAULT_PROJECT_MODULE_DEFINITIONS,
    ProjectModuleDefinition,
    effective_project_modules,
    project_module_id_for_node,
    EDITOR_TARGET_BLUEPRINT,
    EDITOR_TARGET_WATCHERS,
    EDITOR_TARGET_RESOURCES,
    EDITOR_TARGET_RUNTIME_DEBUG,
    EDITOR_TARGET_PROJECT_DIAGNOSTICS,
)

from automation_studio.nodes import NodeRegistry, default_registry

from automation_studio.project_editing_identity import require_project_uid
from automation_studio.workspace_project import (
    AutomationStudioWorkspace,
    MEMBER_STATE_AVAILABLE,
    MEMBER_STATE_MISSING,
    VISIBILITY_VISIBLE,
)

from automation_studio.project_spatial_layout import (
    ProjectSpatialLayout,
    SpatialProjectLayoutStore as SavedProjectSpatialLayoutStore,
)

from .documents.models import BlueprintDocument
from .task_flow_spatial_preview import (
    TaskFlowSpatialPreview,
    build_task_flow_spatial_preview,
)

PROJECT_MODULE_NAVIGATION_SCHEMA_V0_1 = "project_module_navigation_v0_1"
PROJECT_MODULE_NAVIGATION_CONTRACT_V0_1 = (
    "immutable_editing_identity_project_module_navigation_readonly_runtime_badges_v0_1"
)
PROJECT_MODULE_NAVIGATION_SCHEMA = "project_module_navigation_v0_2"
PROJECT_MODULE_NAVIGATION_CONTRACT = (
    "immutable_editing_identity_module_drilldown_breadcrumb_navigation_"
    "readonly_runtime_badges_v0_2"
)


class NavigationLevel(str, Enum):
    PROJECT_SPACE = "PROJECT_SPACE"
    MODULE_SPACE = "MODULE_SPACE"
    MODULE_DETAIL = "MODULE_DETAIL"
    EDITOR_PORTAL = "EDITOR_PORTAL"
    EXISTING_EDITOR = "EXISTING_EDITOR"


class BreadcrumbKind(str, Enum):
    ROOT = "root"
    PROJECT = "project"
    MODULE = "module"
    EDITOR = "editor"


class ModuleKind(str, Enum):
    ORCHESTRATOR = "orchestrator"
    MOVEMENT = "movement"
    COMBAT = "combat"
    ITEMS = "items"
    MENU = "menu"
    RECOVERY = "recovery"
    OBSERVERS = "observers"
    CONTROL_CONFIG = "control_config"
    MODEL_RESOURCES = "model_resources"
    RUN_RECORDS = "run_records"


STATUS_IDLE = "IDLE"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_WAITING = "WAITING"
STATUS_ACTIVE = "ACTIVE"
STATUS_RUNNING = "RUNNING"
STATUS_PAUSED = "PAUSED"
STATUS_STOPPING = "STOPPING"
STATUS_SUCCEEDED = "SUCCEEDED"
STATUS_FAILED = "FAILED"
STATUS_CANCELLED = "CANCELLED"



@dataclass(frozen=True, slots=True)
class ProjectSpaceIdentity:
    project_id: str
    document_id: str
    source_identity: str
    project_path: str
    display_name: str
    project_uid: str = ""
    workspace_project_ref_id: str = ""
    member_state: str = MEMBER_STATE_AVAILABLE


@dataclass(frozen=True, slots=True)
class ModuleEntryIdentity:
    module_id: str
    project_id: str
    module_kind: str
    blueprint_ref: str = ""
    resource_ref: str = ""
    blueprint_instance_id: str = ""


@dataclass(frozen=True, slots=True)
class BreadcrumbSegment:
    segment_id: str
    kind: BreadcrumbKind
    level: NavigationLevel
    label: str
    project_id: str = ""
    module_id: str = ""
    editor_target: str = ""
    navigable: bool = True


@dataclass(frozen=True, slots=True)
class ReadonlyStatusBadge:
    status: str
    label: str
    detail: str = ""
    run_id: str = ""
    source_revision: int = 0


@dataclass(frozen=True, slots=True)
class ProjectRunSummary:
    document_id: str
    run_id: str
    lifecycle_state: str
    terminal_reason: str
    view_revision: int
    trace_revision: int
    topology_revision: int
    topology_node_kinds: tuple[str, ...]
    stale_subject_count: int
    unknown_subject_count: int
    generation_consistent: bool
    input_ownership_clean: bool | None

    @classmethod
    def from_view_model(
        cls,
        document_id: str,
        view_model: Any,
    ) -> "ProjectRunSummary":
        topology = getattr(view_model, "runtime_topology", None)
        trace = getattr(view_model, "run_trace", None)
        kinds = tuple(
            sorted(
                {
                    str(getattr(node, "kind", "") or "")
                    for node in tuple(getattr(topology, "nodes", ()) or ())
                    if str(getattr(node, "kind", "") or "")
                }
            )
        )
        return cls(
            document_id=str(document_id or ""),
            run_id=str(getattr(view_model, "run_id", "") or ""),
            lifecycle_state=str(getattr(view_model, "lifecycle_state", "") or ""),
            terminal_reason=str(getattr(view_model, "terminal_reason", "") or ""),
            view_revision=max(0, int(getattr(view_model, "revision", 0) or 0)),
            trace_revision=max(0, int(getattr(trace, "revision", 0) or 0)),
            topology_revision=max(0, int(getattr(topology, "revision", 0) or 0)),
            topology_node_kinds=kinds,
            stale_subject_count=max(
                0, int(getattr(topology, "stale_subject_count", 0) or 0)
            ),
            unknown_subject_count=max(
                0, int(getattr(topology, "unknown_subject_count", 0) or 0)
            ),
            generation_consistent=bool(
                getattr(topology, "generation_consistent", True)
            ),
            input_ownership_clean=getattr(topology, "input_ownership_clean", None),
        )


class ModuleLocalAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    NOT_AVAILABLE = "NOT_AVAILABLE"


@dataclass(frozen=True, slots=True)
class ModulePortSummary:
    port_id: str
    label: str
    direction: str
    layer: str
    port_type: str
    required: bool
    source_node_id: str
    source_spec_id: str


@dataclass(frozen=True, slots=True)
class ModuleReferenceSummary:
    reference_id: str
    reference_kind: str
    label: str
    availability: ModuleLocalAvailability
    source_identity: str


@dataclass(frozen=True, slots=True)
class ModuleLocalEditingFacts:
    module_id: str
    associated_node_ids: tuple[str, ...]
    input_ports: tuple[ModulePortSummary, ...]
    output_ports: tuple[ModulePortSummary, ...]
    references: tuple[ModuleReferenceSummary, ...]
    port_availability: ModuleLocalAvailability
    reference_availability: ModuleLocalAvailability
    diagnostic_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ModuleEntryViewModel:
    identity: ModuleEntryIdentity
    label: str
    description: str
    editor_target: str
    editor_label: str
    status_badge: ReadonlyStatusBadge
    local_editing_facts: ModuleLocalEditingFacts | None = None
    color_token: str = ""
    diagnostic_tags: tuple[str, ...] = ()
    resource_categories: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ModuleDrilldownViewModel:
    project_identity: ProjectSpaceIdentity
    module: ModuleEntryViewModel
    breadcrumb: tuple[BreadcrumbSegment, ...]
    editor_summary: str


@dataclass(frozen=True, slots=True)
class ProjectSpaceViewModel:
    schema: str
    contract: str
    identity: ProjectSpaceIdentity
    dirty: bool
    node_count: int
    edge_count: int
    resource_count: int
    watcher_count: int
    modules: tuple[ModuleEntryViewModel, ...]
    latest_run: ProjectRunSummary | None
    status_badge: ReadonlyStatusBadge
    warning_count: int
    error_count: int
    spatial_layout: ProjectSpatialLayout | None = None
    workspace_revision: int = 0
    world_x: float | None = None
    world_y: float | None = None
    task_flow_preview: TaskFlowSpatialPreview | None = None


@dataclass(frozen=True, slots=True)
class NavigationState:
    schema: str
    contract: str
    revision: int
    current_level: NavigationLevel
    selected_project_id: str = ""
    selected_module_id: str = ""
    selected_editor_target: str = ""
    back_target: NavigationLevel | None = None
    breadcrumb: tuple[BreadcrumbSegment, ...] = ()


# Compatibility alias for historical callers. New projections read the saved
# BlueprintV2Project.project_modules collection through effective_project_modules().
MODULE_DEFINITIONS: tuple[ProjectModuleDefinition, ...] = DEFAULT_PROJECT_MODULE_DEFINITIONS


def _stable_project_source(document: BlueprintDocument) -> str:
    if document.canonical_path:
        return f"path:{document.canonical_path}"
    return f"memory:{document.document_id}"


def project_identity_for_document(document: BlueprintDocument) -> ProjectSpaceIdentity:
    source_identity = _stable_project_source(document)
    digest = sha256(source_identity.encode("utf-8")).hexdigest()[:24]
    try:
        project_uid = require_project_uid(document.project)
    except Exception:
        project_uid = ""
    return ProjectSpaceIdentity(
        project_id=f"project_{digest}",
        document_id=document.document_id,
        source_identity=source_identity,
        project_path=str(document.project_path) if document.project_path is not None else "",
        display_name=document.display_name,
        project_uid=project_uid,
    )


def module_identity(
    project_id: str,
    kind: ModuleKind | str,
    *,
    project_module_id: str = "",
    blueprint_ref: str = "",
    resource_ref: str = "",
    blueprint_instance_id: str = "",
) -> ModuleEntryIdentity:
    normalized_kind = kind.value if isinstance(kind, ModuleKind) else str(kind)
    stable_module_id = str(project_module_id or normalized_kind).strip()
    return ModuleEntryIdentity(
        module_id=f"{project_id}:{stable_module_id}",
        project_id=str(project_id),
        module_kind=normalized_kind,
        blueprint_ref=str(blueprint_ref or ""),
        resource_ref=str(resource_ref or ""),
        blueprint_instance_id=str(blueprint_instance_id or ""),
    )


def lifecycle_status_badge(summary: ProjectRunSummary | None) -> ReadonlyStatusBadge:
    if summary is None or not summary.run_id:
        return ReadonlyStatusBadge(STATUS_IDLE, "IDLE", "尚无运行事实")
    lifecycle = summary.lifecycle_state.upper()
    mapping = {
        "CREATED": (STATUS_WAITING, "WAITING"),
        "COMPILING": (STATUS_WAITING, "COMPILING"),
        "MATERIALIZING": (STATUS_WAITING, "MATERIALIZING"),
        "READY": (STATUS_ACTIVE, "READY"),
        "RUNNING": (STATUS_RUNNING, "RUNNING"),
        "PAUSED": (STATUS_PAUSED, "PAUSED"),
        "STOPPING": (STATUS_STOPPING, "STOPPING"),
        "CANCELLED": (STATUS_CANCELLED, "CANCELLED"),
        "SUCCEEDED": (STATUS_SUCCEEDED, "SUCCEEDED"),
        "FAILED": (STATUS_FAILED, "FAILED"),
    }
    status, label = mapping.get(lifecycle, (STATUS_UNKNOWN, lifecycle or "UNKNOWN"))
    detail = summary.terminal_reason or (
        f"Topology r{summary.topology_revision} / Trace r{summary.trace_revision}"
    )
    return ReadonlyStatusBadge(
        status=status,
        label=label,
        detail=detail,
        run_id=summary.run_id,
        source_revision=summary.view_revision,
    )


def _module_badge(
    definition: ProjectModuleDefinition,
    summary: ProjectRunSummary | None,
) -> ReadonlyStatusBadge:
    run_badge = lifecycle_status_badge(summary)
    if definition.module_kind in {ModuleKind.ORCHESTRATOR.value, ModuleKind.RUN_RECORDS.value}:
        return run_badge
    if summary is None:
        return ReadonlyStatusBadge(STATUS_UNKNOWN, "UNKNOWN", "暂无模块级运行事实")
    if definition.module_kind == ModuleKind.OBSERVERS.value:
        observer_kinds = {
            "observer",
            "perception",
            "detection_bus",
            "resolved_evidence",
            "scene_state",
            "capture_source",
            "frame_bus",
        }
        if observer_kinds.intersection(summary.topology_node_kinds):
            return replace(
                run_badge,
                detail=(
                    f"只读拓扑 r{summary.topology_revision}; "
                    f"stale={summary.stale_subject_count} "
                    f"unknown={summary.unknown_subject_count}"
                ),
            )
    if definition.module_kind in {ModuleKind.CONTROL_CONFIG.value, ModuleKind.MODEL_RESOURCES.value}:
        resource_kinds = {"model_resource", "input_ownership", "input_service"}
        if resource_kinds.intersection(summary.topology_node_kinds):
            return replace(
                run_badge,
                detail=f"只读拓扑 r{summary.topology_revision}",
            )
    return ReadonlyStatusBadge(
        STATUS_UNKNOWN,
        "UNKNOWN",
        "现有 Run Trace / Runtime Topology 未提供可靠模块级归属",
        run_id=summary.run_id,
        source_revision=summary.view_revision,
    )


def _iter_primitive_strings(value: Any) -> tuple[str, ...]:
    result: list[str] = []
    if isinstance(value, str):
        text = value.strip()
        if text:
            result.append(text)
    elif isinstance(value, Mapping):
        for item in value.values():
            result.extend(_iter_primitive_strings(item))
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            result.extend(_iter_primitive_strings(item))
    return tuple(result)


def _build_module_local_editing_facts(
    project: Any,
    definition: ProjectModuleDefinition,
    registry: NodeRegistry,
) -> ModuleLocalEditingFacts:
    """Build one readonly L3 editing projection from explicit saved identities only."""

    module_id = str(definition.module_id)
    associated_nodes = tuple(
        node
        for node in tuple(getattr(project, "nodes", ()) or ())
        if project_module_id_for_node(node) == module_id
    )
    input_ports: list[ModulePortSummary] = []
    output_ports: list[ModulePortSummary] = []
    seen_ports: set[tuple[str, str, str]] = set()
    for node in associated_nodes:
        spec_id = str(getattr(node, "spec", "") or "")
        if not registry.has(spec_id):
            continue
        spec = registry.get(spec_id)
        for port in (*tuple(spec.inputs), *tuple(spec.outputs)):
            key = (str(node.id), str(port.direction), str(port.name))
            if key in seen_ports:
                continue
            seen_ports.add(key)
            row = ModulePortSummary(
                port_id=str(port.name),
                label=str(port.label or port.name),
                direction=str(port.direction),
                layer=str(port.layer),
                port_type=str(port.port_type),
                required=bool(port.required),
                source_node_id=str(node.id),
                source_spec_id=spec_id,
            )
            (input_ports if port.direction == "input" else output_ports).append(row)

    # The project interface is a formal boundary for the Orchestrator only.
    if definition.module_kind == ModuleKind.ORCHESTRATOR.value:
        interface = getattr(project, "interface", None)
        for direction, rows in (
            ("input", tuple(getattr(interface, "inputs", ()) or ())),
            ("output", tuple(getattr(interface, "outputs", ()) or ())),
        ):
            for port in rows:
                key = ("project_interface", direction, str(port.name))
                if key in seen_ports:
                    continue
                seen_ports.add(key)
                row = ModulePortSummary(
                    port_id=str(port.name),
                    label=str(port.name),
                    direction=direction,
                    layer=str(getattr(port, "layer", "data") or "data"),
                    port_type=str(getattr(port, "port_type", "any") or "any"),
                    required=bool(getattr(port, "required", False)),
                    source_node_id="project_interface",
                    source_spec_id="blueprint_v2.interface",
                )
                (input_ports if direction == "input" else output_ports).append(row)

    resources = {
        str(getattr(item, "id", "") or ""): item
        for item in tuple(getattr(project, "resources", ()) or ())
        if str(getattr(item, "id", "") or "")
    }
    references: list[ModuleReferenceSummary] = []
    if definition.target.blueprint_ref:
        references.append(
            ModuleReferenceSummary(
                reference_id=definition.target.blueprint_ref,
                reference_kind="blueprint_ref",
                label=definition.target.blueprint_ref,
                availability=ModuleLocalAvailability.AVAILABLE,
                source_identity=f"project_module:{module_id}:blueprint_ref",
            )
        )
    if definition.target.resource_ref:
        exists = definition.target.resource_ref in resources
        references.append(
            ModuleReferenceSummary(
                reference_id=definition.target.resource_ref,
                reference_kind="resource_ref",
                label=(
                    str(getattr(resources.get(definition.target.resource_ref), "name", "") or definition.target.resource_ref)
                    if exists else definition.target.resource_ref
                ),
                availability=(
                    ModuleLocalAvailability.AVAILABLE
                    if exists else ModuleLocalAvailability.PARTIAL
                ),
                source_identity=f"project_module:{module_id}:resource_ref",
            )
        )

    referenced_resource_ids: set[str] = set()
    for node in associated_nodes:
        for value in _iter_primitive_strings(getattr(node, "params", {})):
            if value in resources:
                referenced_resource_ids.add(value)
    for resource_id in sorted(referenced_resource_ids):
        if any(item.reference_id == resource_id for item in references):
            continue
        resource = resources[resource_id]
        references.append(
            ModuleReferenceSummary(
                reference_id=resource_id,
                reference_kind=str(getattr(resource, "resource_type", "resource") or "resource"),
                label=str(getattr(resource, "name", "") or resource_id),
                availability=ModuleLocalAvailability.AVAILABLE,
                source_identity=f"blueprint_resource:{resource_id}",
            )
        )

    diagnostics: list[str] = []
    if not associated_nodes and not input_ports and not output_ports:
        diagnostics.append("MODULE_ASSOCIATION_NOT_AVAILABLE")
    if definition.target.resource_ref and definition.target.resource_ref not in resources:
        diagnostics.append("RESOURCE_REFERENCE_MISSING")
    port_availability = (
        ModuleLocalAvailability.AVAILABLE
        if input_ports or output_ports
        else ModuleLocalAvailability.NOT_AVAILABLE
    )
    if not references:
        reference_availability = ModuleLocalAvailability.NOT_AVAILABLE
    elif any(item.availability is not ModuleLocalAvailability.AVAILABLE for item in references):
        reference_availability = ModuleLocalAvailability.PARTIAL
    else:
        reference_availability = ModuleLocalAvailability.AVAILABLE
    return ModuleLocalEditingFacts(
        module_id=module_id,
        associated_node_ids=tuple(sorted(str(node.id) for node in associated_nodes)),
        input_ports=tuple(input_ports),
        output_ports=tuple(output_ports),
        references=tuple(references),
        port_availability=port_availability,
        reference_availability=reference_availability,
        diagnostic_codes=tuple(diagnostics),
    )


def build_module_entries(
    project_identity: ProjectSpaceIdentity,
    project: Any,
    summary: ProjectRunSummary | None,
    *,
    registry: NodeRegistry | None = None,
) -> tuple[ModuleEntryViewModel, ...]:
    # All modules in this projection use the same canonical catalog. Building
    # the entire registry for each module multiplied first-Workbench work.
    if registry is None:
        registry = default_registry()
    return tuple(
        ModuleEntryViewModel(
            identity=module_identity(
                project_identity.project_id,
                definition.module_kind,
                project_module_id=definition.module_id,
                blueprint_ref=definition.target.blueprint_ref,
                resource_ref=definition.target.resource_ref,
                blueprint_instance_id=definition.blueprint_instance_id,
            ),
            label=definition.display_name,
            description=definition.description,
            editor_target=definition.target.editor_target,
            editor_label=definition.editor_label,
            status_badge=_module_badge(definition, summary),
            local_editing_facts=_build_module_local_editing_facts(project, definition, registry),
            color_token=definition.color_token,
            diagnostic_tags=definition.diagnostic_tags,
            resource_categories=definition.resource_categories,
        )
        for definition in effective_project_modules(project)
    )


def build_project_space_viewmodels(
    documents: Iterable[BlueprintDocument],
    run_summaries: Mapping[str, ProjectRunSummary] | None = None,
) -> tuple[ProjectSpaceViewModel, ...]:
    summaries = dict(run_summaries or {})
    result: list[ProjectSpaceViewModel] = []
    for document in documents:
        identity = project_identity_for_document(document)
        summary = summaries.get(document.document_id)
        if summary is not None and summary.document_id != document.document_id:
            summary = None
        badge = lifecycle_status_badge(summary)
        warning_count = 0
        error_count = 0
        if summary is not None:
            warning_count = summary.stale_subject_count + summary.unknown_subject_count
            if not summary.generation_consistent:
                error_count += 1
            if summary.lifecycle_state.upper() == "FAILED":
                error_count += 1
            if summary.input_ownership_clean is False:
                error_count += 1
        project = document.project
        result.append(
            ProjectSpaceViewModel(
                schema=PROJECT_MODULE_NAVIGATION_SCHEMA,
                contract=PROJECT_MODULE_NAVIGATION_CONTRACT,
                identity=identity,
                dirty=bool(document.dirty),
                node_count=len(tuple(getattr(project, "nodes", ()) or ())),
                edge_count=len(tuple(getattr(project, "edges", ()) or ())),
                resource_count=len(tuple(getattr(project, "resources", ()) or ())),
                watcher_count=len(tuple(getattr(project, "watchers", ()) or ())),
                modules=build_module_entries(identity, project, summary),
                latest_run=summary,
                status_badge=badge,
                warning_count=warning_count,
                error_count=error_count,
                spatial_layout=SavedProjectSpatialLayoutStore().snapshot(project),
                task_flow_preview=build_task_flow_spatial_preview(
                    project,
                    project_uid=identity.project_uid,
                    blueprint_source_identity=identity.source_identity,
                ),
            )
        )
    return tuple(result)


def build_workspace_project_space_viewmodels(
    workspace: AutomationStudioWorkspace,
    documents: Iterable[BlueprintDocument],
    run_summaries: Mapping[str, ProjectRunSummary] | None = None,
    *,
    registry: NodeRegistry | None = None,
) -> tuple[ProjectSpaceViewModel, ...]:
    """Project one formal WorkspaceDocument without creating a second UI truth."""

    summaries = dict(run_summaries or {})
    documents_by_uid: dict[str, BlueprintDocument] = {}
    for document in documents:
        try:
            documents_by_uid[require_project_uid(document.project)] = document
        except Exception:
            continue
    positions = workspace.position_map()
    result: list[ProjectSpaceViewModel] = []
    for membership in sorted(
        workspace.project_memberships,
        key=lambda item: item.workspace_project_ref_id,
    ):
        if membership.visibility != VISIBILITY_VISIBLE:
            continue
        document = documents_by_uid.get(membership.project_uid)
        position = positions.get(membership.workspace_project_ref_id)
        project_id = f"workspace_project_{membership.workspace_project_ref_id}"
        if document is None:
            label = membership.display_alias or Path(membership.last_known_source_path).name or membership.project_uid
            is_missing = membership.member_state == MEMBER_STATE_MISSING
            badge = ReadonlyStatusBadge(
                STATUS_FAILED if is_missing else STATUS_IDLE,
                "MISSING" if is_missing else "CLOSED",
                (
                    "项目引用缺失；只允许显式 Relink 或 Replace Reference。"
                    if is_missing
                    else "项目文件可用但当前未打开；进入时将校验 project_uid 后打开。"
                ),
            )
            identity = ProjectSpaceIdentity(
                project_id=project_id,
                document_id="",
                source_identity=f"workspace:{workspace.workspace_id}:{membership.workspace_project_ref_id}",
                project_path=membership.last_known_source_path,
                display_name=label,
                project_uid=membership.project_uid,
                workspace_project_ref_id=membership.workspace_project_ref_id,
                member_state=membership.member_state,
            )
            result.append(
                ProjectSpaceViewModel(
                    schema=PROJECT_MODULE_NAVIGATION_SCHEMA,
                    contract=PROJECT_MODULE_NAVIGATION_CONTRACT,
                    identity=identity,
                    dirty=False,
                    node_count=0,
                    edge_count=0,
                    resource_count=0,
                    watcher_count=0,
                    modules=(),
                    latest_run=None,
                    status_badge=badge,
                    warning_count=0,
                    error_count=1 if is_missing else 0,
                    spatial_layout=None,
                    workspace_revision=workspace.revision,
                    world_x=(position.x if position is not None else None),
                    world_y=(position.y if position is not None else None),
                )
            )
            continue

        summary = summaries.get(document.document_id)
        if summary is not None and summary.document_id != document.document_id:
            summary = None
        badge = lifecycle_status_badge(summary)
        warning_count = 0
        error_count = 0
        if summary is not None:
            warning_count = summary.stale_subject_count + summary.unknown_subject_count
            if not summary.generation_consistent:
                error_count += 1
            if summary.lifecycle_state.upper() == "FAILED":
                error_count += 1
            if summary.input_ownership_clean is False:
                error_count += 1
        identity = ProjectSpaceIdentity(
            project_id=project_id,
            document_id=document.document_id,
            source_identity=f"workspace:{workspace.workspace_id}:{membership.workspace_project_ref_id}",
            project_path=membership.last_known_source_path,
            display_name=membership.display_alias or document.display_name,
            project_uid=membership.project_uid,
            workspace_project_ref_id=membership.workspace_project_ref_id,
            member_state=membership.member_state,
        )
        project = document.project
        if registry is None:
            registry = default_registry()
        result.append(
            ProjectSpaceViewModel(
                schema=PROJECT_MODULE_NAVIGATION_SCHEMA,
                contract=PROJECT_MODULE_NAVIGATION_CONTRACT,
                identity=identity,
                dirty=bool(document.dirty),
                node_count=len(tuple(getattr(project, "nodes", ()) or ())),
                edge_count=len(tuple(getattr(project, "edges", ()) or ())),
                resource_count=len(tuple(getattr(project, "resources", ()) or ())),
                watcher_count=len(tuple(getattr(project, "watchers", ()) or ())),
                modules=build_module_entries(identity, project, summary, registry=registry),
                latest_run=summary,
                status_badge=badge,
                warning_count=warning_count,
                error_count=error_count,
                spatial_layout=SavedProjectSpatialLayoutStore().snapshot(project),
                workspace_revision=workspace.revision,
                world_x=(position.x if position is not None else None),
                world_y=(position.y if position is not None else None),
                task_flow_preview=build_task_flow_spatial_preview(
                    project,
                    project_uid=identity.project_uid,
                    blueprint_source_identity=identity.source_identity,
                ),
            )
        )
    return tuple(result)


def project_view_by_id(
    projects: Iterable[ProjectSpaceViewModel], project_id: str
) -> ProjectSpaceViewModel | None:
    target = str(project_id or "")
    return next((item for item in projects if item.identity.project_id == target), None)


def project_view_by_document_id(
    projects: Iterable[ProjectSpaceViewModel], document_id: str
) -> ProjectSpaceViewModel | None:
    target = str(document_id or "")
    return next((item for item in projects if item.identity.document_id == target), None)


def module_view_by_id(
    project: ProjectSpaceViewModel,
    module_id: str,
) -> ModuleEntryViewModel | None:
    target = str(module_id or "")
    return next((item for item in project.modules if item.identity.module_id == target), None)


def build_breadcrumb(
    *,
    level: NavigationLevel,
    project_id: str = "",
    project_label: str = "",
    module_id: str = "",
    module_label: str = "",
    editor_target: str = "",
    editor_label: str = "",
) -> tuple[BreadcrumbSegment, ...]:
    result = [
        BreadcrumbSegment(
            segment_id="root:projects",
            kind=BreadcrumbKind.ROOT,
            level=NavigationLevel.PROJECT_SPACE,
            label="项目空间",
        )
    ]
    if project_id:
        result.append(
            BreadcrumbSegment(
                segment_id=f"project:{project_id}",
                kind=BreadcrumbKind.PROJECT,
                level=NavigationLevel.MODULE_SPACE,
                label=project_label or project_id,
                project_id=project_id,
            )
        )
    if module_id:
        result.append(
            BreadcrumbSegment(
                segment_id=f"module:{module_id}",
                kind=BreadcrumbKind.MODULE,
                level=NavigationLevel.MODULE_DETAIL,
                label=module_label or module_id.rsplit(":", 1)[-1],
                project_id=project_id,
                module_id=module_id,
            )
        )
    if level in {
        NavigationLevel.EDITOR_PORTAL,
        NavigationLevel.EXISTING_EDITOR,
    }:
        result.append(
            BreadcrumbSegment(
                segment_id=f"editor:{project_id}:{module_id}:{editor_target}",
                kind=BreadcrumbKind.EDITOR,
                level=level,
                label=editor_label or "编辑区域",
                project_id=project_id,
                module_id=module_id,
                editor_target=editor_target,
                navigable=False,
            )
        )
    return tuple(result)


def build_module_drilldown(
    project: ProjectSpaceViewModel,
    module_id: str,
) -> ModuleDrilldownViewModel | None:
    module = module_view_by_id(project, module_id)
    if module is None or module.identity.project_id != project.identity.project_id:
        return None
    return ModuleDrilldownViewModel(
        project_identity=project.identity,
        module=module,
        breadcrumb=build_breadcrumb(
            level=NavigationLevel.MODULE_DETAIL,
            project_id=project.identity.project_id,
            project_label=project.identity.display_name,
            module_id=module.identity.module_id,
            module_label=module.label,
        ),
        editor_summary=(
            f"该模块将打开现有{module.editor_label}；模块详情页不创建新的运行节点、"
            "Controller 或执行入口。"
        ),
    )


class ProjectNavigationStore:
    """Editing-only deterministic hierarchy; it owns no runtime or Blueprint data."""

    def __init__(self) -> None:
        self._state = NavigationState(
            schema=PROJECT_MODULE_NAVIGATION_SCHEMA,
            contract=PROJECT_MODULE_NAVIGATION_CONTRACT,
            revision=0,
            current_level=NavigationLevel.PROJECT_SPACE,
            breadcrumb=build_breadcrumb(level=NavigationLevel.PROJECT_SPACE),
        )

    def snapshot(self) -> NavigationState:
        return self._state

    def _publish(
        self,
        level: NavigationLevel,
        *,
        project_id: str = "",
        project_label: str = "",
        module_id: str = "",
        module_label: str = "",
        editor_target: str = "",
        editor_label: str = "",
        back_target: NavigationLevel | None = None,
    ) -> NavigationState:
        self._state = NavigationState(
            schema=PROJECT_MODULE_NAVIGATION_SCHEMA,
            contract=PROJECT_MODULE_NAVIGATION_CONTRACT,
            revision=self._state.revision + 1,
            current_level=level,
            selected_project_id=str(project_id or ""),
            selected_module_id=str(module_id or ""),
            selected_editor_target=str(editor_target or ""),
            back_target=back_target,
            breadcrumb=build_breadcrumb(
                level=level,
                project_id=str(project_id or ""),
                project_label=str(project_label or ""),
                module_id=str(module_id or ""),
                module_label=str(module_label or ""),
                editor_target=str(editor_target or ""),
                editor_label=str(editor_label or ""),
            ),
        )
        return self._state

    def show_project_space(self) -> NavigationState:
        return self._publish(NavigationLevel.PROJECT_SPACE)

    def show_module_space(
        self,
        project_id: str,
        *,
        project_label: str = "",
    ) -> NavigationState:
        if not str(project_id or ""):
            raise ValueError("project_id is required for module space")
        return self._publish(
            NavigationLevel.MODULE_SPACE,
            project_id=project_id,
            project_label=project_label,
            back_target=NavigationLevel.PROJECT_SPACE,
        )

    def show_module_detail(
        self,
        project_id: str,
        module_id: str,
        *,
        project_label: str = "",
        module_label: str = "",
    ) -> NavigationState:
        if not str(project_id or "") or not str(module_id or ""):
            raise ValueError("project_id and module_id are required for module detail")
        if not str(module_id).startswith(f"{project_id}:"):
            raise ValueError("module_id does not belong to project_id")
        return self._publish(
            NavigationLevel.MODULE_DETAIL,
            project_id=project_id,
            project_label=project_label,
            module_id=module_id,
            module_label=module_label,
            back_target=NavigationLevel.MODULE_SPACE,
        )

    def show_editor(
        self,
        project_id: str,
        module_id: str = "",
        *,
        project_label: str = "",
        module_label: str = "",
        editor_target: str = "",
        editor_label: str = "",
    ) -> NavigationState:
        if not str(project_id or ""):
            raise ValueError("project_id is required for editor navigation")
        if module_id and not str(module_id).startswith(f"{project_id}:"):
            raise ValueError("module_id does not belong to project_id")
        back_target = NavigationLevel.MODULE_SPACE
        if (
            module_id
            and self._state.current_level is NavigationLevel.MODULE_DETAIL
            and self._state.selected_project_id == str(project_id)
            and self._state.selected_module_id == str(module_id)
        ):
            back_target = NavigationLevel.MODULE_DETAIL
        return self._publish(
            NavigationLevel.EXISTING_EDITOR,
            project_id=project_id,
            project_label=project_label,
            module_id=module_id,
            module_label=module_label,
            editor_target=editor_target,
            editor_label=editor_label,
            back_target=back_target,
        )

    def show_editor_portal(
        self,
        project_id: str,
        module_id: str,
        *,
        project_label: str = "",
        module_label: str = "",
        editor_target: str = "",
        editor_label: str = "",
    ) -> NavigationState:
        """Enter the context-preserving module editor Portal.

        The Portal remains an editing/navigation route only.  It does not own
        an editor implementation, Blueprint data or runtime state; the normal
        product editor remains the authoritative surface beneath the Portal
        shell.
        """

        if not str(project_id or "") or not str(module_id or ""):
            raise ValueError("project_id and module_id are required for editor portal")
        if not str(module_id).startswith(f"{project_id}:"):
            raise ValueError("module_id does not belong to project_id")
        back_target = NavigationLevel.MODULE_SPACE
        if (
            self._state.current_level is NavigationLevel.MODULE_DETAIL
            and self._state.selected_project_id == str(project_id)
            and self._state.selected_module_id == str(module_id)
        ):
            back_target = NavigationLevel.MODULE_DETAIL
        return self._publish(
            NavigationLevel.EDITOR_PORTAL,
            project_id=project_id,
            project_label=project_label,
            module_id=module_id,
            module_label=module_label,
            editor_target=editor_target,
            editor_label=editor_label,
            back_target=back_target,
        )

    def back(self) -> NavigationState:
        state = self._state
        labels = {segment.kind: segment.label for segment in state.breadcrumb}
        if state.current_level in {
            NavigationLevel.EDITOR_PORTAL,
            NavigationLevel.EXISTING_EDITOR,
        }:
            if (
                state.back_target is NavigationLevel.MODULE_DETAIL
                and state.selected_module_id
            ):
                return self.show_module_detail(
                    state.selected_project_id,
                    state.selected_module_id,
                    project_label=labels.get(BreadcrumbKind.PROJECT, ""),
                    module_label=labels.get(BreadcrumbKind.MODULE, ""),
                )
            return self.show_module_space(
                state.selected_project_id,
                project_label=labels.get(BreadcrumbKind.PROJECT, ""),
            )
        if state.current_level is NavigationLevel.MODULE_DETAIL:
            return self.show_module_space(
                state.selected_project_id,
                project_label=labels.get(BreadcrumbKind.PROJECT, ""),
            )
        return self.show_project_space()


__all__ = [
    "PROJECT_MODULE_NAVIGATION_SCHEMA_V0_1",
    "PROJECT_MODULE_NAVIGATION_CONTRACT_V0_1",
    "PROJECT_MODULE_NAVIGATION_SCHEMA",
    "PROJECT_MODULE_NAVIGATION_CONTRACT",
    "NavigationLevel",
    "BreadcrumbKind",
    "ModuleKind",
    "ProjectSpaceIdentity",
    "ModuleEntryIdentity",
    "BreadcrumbSegment",
    "ReadonlyStatusBadge",
    "ProjectRunSummary",
    "ModuleEntryViewModel",
    "ModuleDrilldownViewModel",
    "ProjectSpaceViewModel",
    "NavigationState",
    "ProjectNavigationStore",
    "project_identity_for_document",
    "module_identity",
    "build_module_entries",
    "build_project_space_viewmodels",
    "build_workspace_project_space_viewmodels",
    "build_breadcrumb",
    "build_module_drilldown",
    "project_view_by_id",
    "project_view_by_document_id",
    "module_view_by_id",
    "EDITOR_TARGET_BLUEPRINT",
    "EDITOR_TARGET_WATCHERS",
    "EDITOR_TARGET_RESOURCES",
    "EDITOR_TARGET_RUNTIME_DEBUG",
    "EDITOR_TARGET_PROJECT_DIAGNOSTICS",
]
