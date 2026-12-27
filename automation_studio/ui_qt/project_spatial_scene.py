from __future__ import annotations

from dataclasses import dataclass, field, replace
from hashlib import sha256
from enum import Enum
from typing import Iterable, Mapping

from automation_studio.project_spatial_layout import (
    PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION,
)
from automation_studio.workspace_project import (
    AutomationStudioWorkspace,
    MEMBER_STATE_MISSING,
    RELATION_DECLARED_NAVIGATION_REFERENCE,
    RELATION_DECLARED_RESOURCE_REFERENCE,
)

from .living_cell_visual_ontology import (
    StructuralVisualRole,
    structural_visual_role_for_module,
)

from .project_navigation import (
    ModuleEntryViewModel,
    ModuleKind,
    NavigationLevel,
    ProjectSpaceIdentity,
    ProjectSpaceViewModel,
    ReadonlyStatusBadge,
)

SPATIAL_PROJECT_WORKBENCH_SCHEMA = "spatial_project_workbench_v0_1"
SPATIAL_PROJECT_WORKBENCH_CONTRACT = (
    "editing_only_spatial_project_canvas_semantic_zoom_shared_navigation_store_v0_1"
)
SPATIAL_LAYOUT_ALGORITHM_VERSION = "stable_retained_grid_slots_v0_1"
SPATIAL_RELATION_SEMANTICS = "EDITING_REFERENCE"
PROJECT_MEMBRANE_ALGORITHM_VERSION = "complete_authoritative_structural_bounds_v0_1"

PROJECT_NODE_WIDTH = 300.0
PROJECT_NODE_HEIGHT = 190.0
PROJECT_MEMBRANE_PADDING_X = 120.0
PROJECT_MEMBRANE_PADDING_Y = 110.0
PROJECT_GRID_COLUMNS = 4
PROJECT_GRID_X_STEP = 430.0
PROJECT_GRID_Y_STEP = 310.0

WORLD_TO_SUMMARY_ENTER_ZOOM = 0.82
SUMMARY_TO_WORLD_EXIT_ZOOM = 0.68
MIN_SPATIAL_ZOOM = 0.20
MAX_SPATIAL_ZOOM = 2.40


class SemanticZoomBand(str, Enum):
    WORLD_OVERVIEW = "WORLD_OVERVIEW"
    PROJECT_SUMMARY = "PROJECT_SUMMARY"


class UnifiedSemanticZoomBand(str, Enum):
    """Camera-derived information density for the one Unified Scene.

    This value is observational UI state only.  It never mutates NavigationState,
    Blueprint v2, RuntimePlan or runtime execution facts.
    """

    L0_WORLD_OVERVIEW = "L0_WORLD_OVERVIEW"
    L1_PROJECT_SUMMARY = "L1_PROJECT_SUMMARY"
    L2_PROJECT_INTERNALS = "L2_PROJECT_INTERNALS"
    L3_MODULE_FOCUS = "L3_MODULE_FOCUS"
    L4_NODE_DEBUG = "L4_NODE_DEBUG"


class PresentationFocusAcquisitionSource(str, Enum):
    NONE = "NONE"
    CAMERA_LENS = "CAMERA_LENS"
    POINTER = "POINTER"
    DRAG = "DRAG"
    PROJECTION_RESTORE = "PROJECTION_RESTORE"
    EXPLICIT_NAVIGATION = "EXPLICIT_NAVIGATION"


@dataclass(frozen=True, slots=True)
class PresentationFocusState:
    """Route-independent owner of the hierarchy currently under presentation.

    ``project_acquired_viewport_revision`` records the camera revision at which a
    new project presentation owner became authoritative.  During that same camera
    revision the Scene may expose at most the genuine L1 summary.  A later camera
    revision is required before geometry dominance can advance into L2, preventing
    an owner-acquisition refresh from collapsing L0 -> L1 -> L2 into one update.
    """

    project_id: str = ""
    module_id: str = ""
    acquisition_source: PresentationFocusAcquisitionSource = (
        PresentationFocusAcquisitionSource.NONE
    )
    revision: int = 0
    interaction_locked: bool = False
    project_acquired_viewport_revision: int = -1

    def __post_init__(self) -> None:
        if self.module_id and not self.project_id:
            raise ValueError("presentation module owner requires project owner")
        if self.revision < 0:
            raise ValueError("presentation focus revision must be non-negative")
        if self.project_acquired_viewport_revision < -1:
            raise ValueError(
                "presentation project acquisition viewport revision must be >= -1"
            )
        if self.project_id and self.project_acquired_viewport_revision < 0:
            # The default empty state uses -1.  Once a project owner exists its
            # acquisition camera revision must be explicit and auditable.
            raise ValueError(
                "presentation project owner requires acquisition viewport revision"
            )
        if not self.project_id and self.project_acquired_viewport_revision != -1:
            raise ValueError(
                "owner-free presentation focus cannot retain acquisition revision"
            )
        if self.interaction_locked and not self.project_id:
            raise ValueError("presentation focus lock requires project owner")


UNIFIED_L0_TO_L1_ENTER_ZOOM = 0.58
UNIFIED_L1_TO_L0_EXIT_ZOOM = 0.46
UNIFIED_L1_TO_L2_ENTER_ZOOM = 0.86
UNIFIED_L2_TO_L1_EXIT_ZOOM = 0.72
UNIFIED_L2_TO_L3_ENTER_ZOOM = 1.28
UNIFIED_L3_TO_L2_EXIT_ZOOM = 1.08
UNIFIED_L3_TO_L4_ENTER_ZOOM = 1.72
UNIFIED_L4_TO_L3_EXIT_ZOOM = 1.48


class SpatialPresentationRole(str, Enum):
    HIDDEN = "HIDDEN"
    PRIMARY = "PRIMARY"
    SUPPORTING = "SUPPORTING"


class SpatialDiagnosticPresentation(str, Enum):
    NONE = "NONE"
    BADGE = "BADGE"
    BOUNDED_CALLOUT = "BOUNDED_CALLOUT"
    INSPECTOR_ONLY = "INSPECTOR_ONLY"


class SpatialDiagnosticDensity(str, Enum):
    NONE = "NONE"
    SUMMARY = "SUMMARY"
    CONTEXT = "CONTEXT"
    FULL = "FULL"


class SpatialMaterializationCostClass(str, Enum):
    NONE = "NONE"
    LIGHT = "LIGHT"
    STANDARD = "STANDARD"
    HEAVY = "HEAVY"


class SpatialSceneObjectCategory(str, Enum):
    PROJECT_MEMBRANE = "PROJECT_MEMBRANE"
    PROJECT_SUMMARY = "PROJECT_SUMMARY"
    PROJECT_STRUCTURAL_ORIGIN = "PROJECT_STRUCTURAL_ORIGIN"
    MODULE_PRIMARY = "MODULE_PRIMARY"
    MODULE_SUPPORTING = "MODULE_SUPPORTING"
    MODULE_AGGREGATE = "MODULE_AGGREGATE"
    MODULE_CLUSTER_HULL = "MODULE_CLUSTER_HULL"
    L3_PRIMARY_ECOLOGY = "L3_PRIMARY_ECOLOGY"
    L3_SUPPORTING_ECOLOGY = "L3_SUPPORTING_ECOLOGY"
    L4_NODE = "L4_NODE"
    L4_EDGE = "L4_EDGE"
    L4_UNAVAILABLE_DIAGNOSTIC = "L4_UNAVAILABLE_DIAGNOSTIC"
    WORLD_REFERENCE_ENDPOINT = "WORLD_REFERENCE_ENDPOINT"
    WORKSPACE_RELATION = "WORKSPACE_RELATION"
    RELATION_DIAGNOSTIC = "RELATION_DIAGNOSTIC"
    MODULE_MEMBERSHIP_RELATION = "MODULE_MEMBERSHIP_RELATION"
    EDITING_RELATION = "EDITING_RELATION"
    TASK_FLOW_NODE = "TASK_FLOW_NODE"
    TASK_FLOW_EDGE = "TASK_FLOW_EDGE"
    RUNTIME_MICRO_NODE = "RUNTIME_MICRO_NODE"
    RUNTIME_PATH = "RUNTIME_PATH"
    RUNTIME_TOPOLOGY = "RUNTIME_TOPOLOGY"
    RUN_TRACE = "RUN_TRACE"
    TRACE_CURSOR = "TRACE_CURSOR"
    FAILURE_ORIGIN = "FAILURE_ORIGIN"
    BLOCKED_DOWNSTREAM = "BLOCKED_DOWNSTREAM"
    EVIDENCE = "EVIDENCE"
    PORTAL_ANCHOR = "PORTAL_ANCHOR"
    CONTEXTUAL_TARGET_MARKER = "CONTEXTUAL_TARGET_MARKER"


@dataclass(frozen=True, slots=True)
class SpatialObjectAdmissionDecision:
    category: SpatialSceneObjectCategory
    visible: bool
    role: SpatialPresentationRole
    detail_level: str
    interactive: bool
    focusable: bool
    tooltip_enabled: bool
    accessibility_exposed: bool
    diagnostic_presentation: SpatialDiagnosticPresentation = (
        SpatialDiagnosticPresentation.NONE
    )
    diagnostic_density: SpatialDiagnosticDensity = SpatialDiagnosticDensity.NONE
    materialization_cost_class: SpatialMaterializationCostClass = (
        SpatialMaterializationCostClass.LIGHT
    )
    presentation_opacity: float = 1.0

    def __post_init__(self) -> None:
        if self.role is SpatialPresentationRole.HIDDEN and self.visible:
            raise ValueError("hidden presentation role cannot be visible")
        if not self.visible and any(
            (
                self.interactive,
                self.focusable,
                self.tooltip_enabled,
                self.accessibility_exposed,
            )
        ):
            raise ValueError("invisible object admission cannot remain interactive")
        if self.role is SpatialPresentationRole.SUPPORTING and any(
            (
                self.interactive,
                self.focusable,
                self.tooltip_enabled,
                self.accessibility_exposed,
            )
        ):
            raise ValueError("supporting context must remain non-interactive")
        if not 0.0 <= float(self.presentation_opacity) <= 1.0:
            raise ValueError("presentation opacity must be within 0.0..1.0")
        if (
            self.role is SpatialPresentationRole.HIDDEN
            and self.materialization_cost_class is not SpatialMaterializationCostClass.NONE
        ):
            raise ValueError("hidden admission must have NONE materialization cost")


@dataclass(frozen=True, slots=True)
class UnifiedSemanticDisplayPolicy:
    band: UnifiedSemanticZoomBand
    materialize_modules: bool
    show_module_relations: bool
    show_runtime_paths: bool
    project_detail_level: str
    module_detail_level: str
    show_all_projects: bool
    all_modules_primary: bool
    task_flow_requires_orchestrator_focus: bool
    object_admissions: tuple[SpatialObjectAdmissionDecision, ...] = ()

    def decision_for(
        self, category: SpatialSceneObjectCategory
    ) -> SpatialObjectAdmissionDecision:
        return next(
            item for item in self.object_admissions if item.category is category
        )

    def module_decision(self, *, focused: bool) -> SpatialObjectAdmissionDecision:
        primary = self.decision_for(SpatialSceneObjectCategory.MODULE_PRIMARY)
        supporting = self.decision_for(SpatialSceneObjectCategory.MODULE_SUPPORTING)
        if primary.visible and (focused or self.all_modules_primary):
            return primary
        return supporting

    def ecology_decision(self) -> SpatialObjectAdmissionDecision:
        primary = self.decision_for(SpatialSceneObjectCategory.L3_PRIMARY_ECOLOGY)
        if primary.visible:
            return primary
        return self.decision_for(SpatialSceneObjectCategory.L3_SUPPORTING_ECOLOGY)

    def task_flow_visible(self, *, focused_module_is_orchestrator: bool) -> bool:
        decision = self.decision_for(SpatialSceneObjectCategory.TASK_FLOW_NODE)
        if not decision.visible:
            return False
        return bool(
            not self.task_flow_requires_orchestrator_focus
            or focused_module_is_orchestrator
        )


@dataclass(frozen=True, slots=True)
class UnifiedSemanticContextSnapshot:
    band: UnifiedSemanticZoomBand
    expected_band: UnifiedSemanticZoomBand
    route_level: NavigationLevel
    zoom: float
    focus_identity: str
    selection_identity: str
    context_mismatch: bool
    source_navigation_revision: int
    source_viewport_revision: int
    source_interaction_revision: int


class SpatialRelationKind(str, Enum):
    NAVIGATION_REFERENCE = "NAVIGATION_REFERENCE"
    RESOURCE_REFERENCE = "RESOURCE_REFERENCE"
    DECLARED_PROJECT_REFERENCE = "DECLARED_PROJECT_REFERENCE"
    MODULE_MEMBERSHIP = "MODULE_MEMBERSHIP"


class SpatialRelationProjectionState(str, Enum):
    VALID = "VALID"
    STALE = "STALE"
    MISSING = "MISSING"
    INVALID = "INVALID"


@dataclass(frozen=True, slots=True)
class SpatialReferenceEndpointProjection:
    visual_entity_id: str
    relation_id: str
    endpoint_kind: str
    label: str
    anchor_x: float
    anchor_y: float
    source_identity: str
    projection_state: SpatialRelationProjectionState = SpatialRelationProjectionState.VALID


@dataclass(frozen=True, slots=True)
class SpatialEditingRelationDiagnosticProjection:
    diagnostic_id: str
    relation_id: str
    code: str
    message: str
    source_identity: str
    projection_state: SpatialRelationProjectionState
    source_visual_entity_id: str = ""


@dataclass(frozen=True, slots=True)
class SpatialEditingRelationProjection:
    relation_id: str
    relation_kind: SpatialRelationKind
    source_visual_entity_id: str
    target_visual_entity_id: str
    source_kind: str
    source_identity: str
    provenance: str
    projection_state: SpatialRelationProjectionState = SpatialRelationProjectionState.VALID
    diagnostic_code: str = ""
    semantics: str = SPATIAL_RELATION_SEMANTICS
    compiled: bool = False
    runtime_observed: bool = False

    def __post_init__(self) -> None:
        if self.semantics != SPATIAL_RELATION_SEMANTICS:
            raise ValueError("spatial relation semantics must stay editing-only")
        if self.compiled or self.runtime_observed:
            raise ValueError("spatial editing relations cannot claim runtime facts")
        if not self.source_identity or not self.provenance:
            raise ValueError("spatial relations require an authoritative editing source")


@dataclass(frozen=True, slots=True)
class SpatialProjectNodeProjection:
    identity: ProjectSpaceIdentity
    visual_entity_id: str
    visual_role: StructuralVisualRole
    membrane_role: StructuralVisualRole
    anchor_x: float
    anchor_y: float
    width: float
    height: float
    slot_index: int
    # This is the existing immutable project view, not a second business model.
    source_view: ProjectSpaceViewModel = field(compare=False, repr=False)
    # The item anchor remains the Workspace-owned project position.  Adaptive
    # membrane bounds are local offsets around one stable structural origin, so
    # growing the organism never rewrites the saved project position.
    membrane_offset_x: float = 0.0
    membrane_offset_y: float = 0.0
    structural_origin_offset_x: float = PROJECT_NODE_WIDTH / 2.0
    structural_origin_offset_y: float = PROJECT_NODE_HEIGHT / 2.0
    membrane_algorithm_version: str = PROJECT_MEMBRANE_ALGORITHM_VERSION
    organism_expanded: bool = False
    orchestrator_available: bool = False
    module_family_counts: tuple[tuple[str, int], ...] = ()
    explicit_relation_count: int = 0
    runtime_projection_key: str = ""

    @property
    def membrane_scene_x(self) -> float:
        return self.anchor_x + self.membrane_offset_x

    @property
    def membrane_scene_y(self) -> float:
        return self.anchor_y + self.membrane_offset_y

    @property
    def membrane_scene_right(self) -> float:
        return self.membrane_scene_x + self.width

    @property
    def membrane_scene_bottom(self) -> float:
        return self.membrane_scene_y + self.height

    @property
    def structural_origin_x(self) -> float:
        return self.anchor_x + self.structural_origin_offset_x

    @property
    def structural_origin_y(self) -> float:
        return self.anchor_y + self.structural_origin_offset_y


@dataclass(frozen=True, slots=True)
class SpatialSceneProjection:
    schema: str
    contract: str
    layout_algorithm_version: str
    layout_revision: int
    projects: tuple[SpatialProjectNodeProjection, ...]
    editing_relations: tuple[SpatialEditingRelationProjection, ...] = ()
    reference_endpoints: tuple[SpatialReferenceEndpointProjection, ...] = ()
    relation_diagnostics: tuple[SpatialEditingRelationDiagnosticProjection, ...] = ()


@dataclass(frozen=True, slots=True)
class SpatialViewportSnapshot:
    center_x: float
    center_y: float
    zoom: float
    semantic_band: SemanticZoomBand
    viewport_revision: int


@dataclass(frozen=True, slots=True)
class SpatialInteractionSnapshot:
    selected_identity: str = ""
    hover_identity: str = ""
    camera_focus_target: str = ""
    interaction_revision: int = 0


@dataclass(frozen=True, slots=True)
class SpatialProjectStatusProjection:
    project_id: str
    badge: ReadonlyStatusBadge
    run_id: str
    source_revision: int


@dataclass(frozen=True, slots=True)
class SpatialStatusOverlaySnapshot:
    projects: tuple[SpatialProjectStatusProjection, ...]
    source_run_ids: tuple[str, ...]
    source_revision: int


class SpatialProjectLayoutStore:
    """Legacy fallback projection cache; formal positions live in WorkspaceDocument.

    The store may allocate deterministic slots only for legacy projections that
    do not yet provide Workspace-owned coordinates.  It never serializes, saves
    or overrides explicit Workspace positions.
    """

    def __init__(self) -> None:
        self._slots: dict[str, int] = {}
        self._next_slot = 0
        self._active_ids: tuple[str, ...] = ()
        self._revision = 0

    @property
    def revision(self) -> int:
        return self._revision

    def slot_for(self, project_id: str) -> int:
        return self._slots[str(project_id)]

    def project_slots(self) -> Mapping[str, int]:
        return dict(self._slots)

    def update(self, project_ids: Iterable[str]) -> int:
        active = tuple(sorted({str(item) for item in project_ids if str(item)}))
        changed = active != self._active_ids
        new_ids = [project_id for project_id in active if project_id not in self._slots]
        for project_id in new_ids:
            self._slots[project_id] = self._next_slot
            self._next_slot += 1
            changed = True
        if changed:
            self._active_ids = active
            self._revision += 1
        return self._revision


def _anchor_for_slot(slot_index: int) -> tuple[float, float]:
    row, column = divmod(max(0, int(slot_index)), PROJECT_GRID_COLUMNS)
    return (column * PROJECT_GRID_X_STEP, row * PROJECT_GRID_Y_STEP)


def _resource_endpoint_anchor(
    node: SpatialProjectNodeProjection,
    relation_id: str,
) -> tuple[float, float]:
    digest = int(sha256(str(relation_id).encode("utf-8")).hexdigest()[:8], 16)
    lane = digest % 5
    return (
        node.membrane_scene_right + 78.0,
        node.membrane_scene_y + 28.0 + float(lane) * 28.0,
    )


def _workspace_editing_projection(
    workspace: AutomationStudioWorkspace,
    nodes: tuple[SpatialProjectNodeProjection, ...],
) -> tuple[
    tuple[SpatialEditingRelationProjection, ...],
    tuple[SpatialReferenceEndpointProjection, ...],
    tuple[SpatialEditingRelationDiagnosticProjection, ...],
]:
    node_by_ref = {
        node.identity.workspace_project_ref_id: node
        for node in nodes
        if node.identity.workspace_project_ref_id
    }
    memberships = workspace.membership_map()
    relations: list[SpatialEditingRelationProjection] = []
    endpoints: list[SpatialReferenceEndpointProjection] = []
    diagnostics: list[SpatialEditingRelationDiagnosticProjection] = []

    def diagnostic(
        relation, code: str, message: str, state: SpatialRelationProjectionState,
        source_visual_entity_id: str = "",
    ):
        diagnostics.append(
            SpatialEditingRelationDiagnosticProjection(
                diagnostic_id=f"workspace-relation-diagnostic:{relation.relation_id}:{code}",
                relation_id=relation.relation_id,
                code=code,
                message=message,
                source_identity=relation.relation_id,
                projection_state=state,
                source_visual_entity_id=source_visual_entity_id,
            )
        )

    for relation in sorted(workspace.declared_editing_relations, key=lambda item: item.relation_id):
        source = node_by_ref.get(relation.source_workspace_project_ref_id)
        if relation.runtime_semantics or relation.compiled:
            diagnostic(
                relation,
                "WORKSPACE_RELATION_RUNTIME_SEMANTICS_FORBIDDEN",
                "Editing relation attempted to claim runtime or compiled semantics.",
                SpatialRelationProjectionState.INVALID,
                source.visual_entity_id if source is not None else "",
            )
            continue
        if source is None:
            diagnostic(
                relation,
                "WORKSPACE_RELATION_SOURCE_NOT_PROJECTED",
                "The authoritative source membership is missing or hidden from this projection.",
                SpatialRelationProjectionState.MISSING,
            )
            continue
        if relation.relation_kind == RELATION_DECLARED_NAVIGATION_REFERENCE:
            target = node_by_ref.get(relation.target_workspace_project_ref_id)
            target_membership = memberships.get(relation.target_workspace_project_ref_id)
            if target is None:
                diagnostic(
                    relation,
                    "WORKSPACE_RELATION_TARGET_NOT_PROJECTED",
                    "The authoritative navigation target is missing or hidden; no substitute was inferred.",
                    SpatialRelationProjectionState.MISSING,
                    source.visual_entity_id,
                )
                continue
            state = (
                SpatialRelationProjectionState.STALE
                if target_membership is not None
                and target_membership.member_state == MEMBER_STATE_MISSING
                else SpatialRelationProjectionState.VALID
            )
            code = "WORKSPACE_RELATION_TARGET_STALE" if state is SpatialRelationProjectionState.STALE else ""
            if code:
                diagnostic(
                    relation, code,
                    "Navigation relation target exists in the Workspace but its project file is missing.",
                    state,
                    source.visual_entity_id,
                )
            relations.append(
                SpatialEditingRelationProjection(
                    relation_id=relation.relation_id,
                    relation_kind=SpatialRelationKind.NAVIGATION_REFERENCE,
                    source_visual_entity_id=source.visual_entity_id,
                    target_visual_entity_id=target.visual_entity_id,
                    source_kind="workspace_declared_editing_relation",
                    source_identity=relation.relation_id,
                    provenance=relation.provenance,
                    projection_state=state,
                    diagnostic_code=code,
                )
            )
            continue
        if relation.relation_kind == RELATION_DECLARED_RESOURCE_REFERENCE:
            if not relation.resource_ref:
                diagnostic(
                    relation,
                    "WORKSPACE_RESOURCE_REFERENCE_MISSING",
                    "Resource relation has no authoritative resource_ref.",
                    SpatialRelationProjectionState.INVALID,
                    source.visual_entity_id,
                )
                continue
            endpoint_id = f"spatial:resource:{relation.relation_id}"
            endpoint_x, endpoint_y = _resource_endpoint_anchor(source, relation.relation_id)
            endpoints.append(
                SpatialReferenceEndpointProjection(
                    visual_entity_id=endpoint_id,
                    relation_id=relation.relation_id,
                    endpoint_kind="RESOURCE_REFERENCE",
                    label=relation.resource_ref,
                    anchor_x=endpoint_x,
                    anchor_y=endpoint_y,
                    source_identity=relation.resource_ref,
                )
            )
            relations.append(
                SpatialEditingRelationProjection(
                    relation_id=relation.relation_id,
                    relation_kind=SpatialRelationKind.RESOURCE_REFERENCE,
                    source_visual_entity_id=source.visual_entity_id,
                    target_visual_entity_id=endpoint_id,
                    source_kind="workspace_declared_editing_relation",
                    source_identity=relation.relation_id,
                    provenance=relation.provenance,
                )
            )
            continue
        diagnostic(
            relation,
            "WORKSPACE_RELATION_KIND_NOT_ALLOWLISTED",
            f"Unsupported editing relation kind: {relation.relation_kind}",
            SpatialRelationProjectionState.INVALID,
            source.visual_entity_id,
        )
    return tuple(relations), tuple(endpoints), tuple(diagnostics)



def _project_module_family_counts(project: ProjectSpaceViewModel) -> tuple[tuple[str, int], ...]:
    counts: dict[str, int] = {}
    for module in project.modules:
        try:
            kind = ModuleKind(str(module.identity.module_kind))
        except ValueError:
            family = "other"
        else:
            if kind is ModuleKind.ORCHESTRATOR:
                family = "orchestrator"
            elif kind is ModuleKind.OBSERVERS:
                family = "perception"
            elif kind in {
                ModuleKind.MOVEMENT,
                ModuleKind.COMBAT,
                ModuleKind.ITEMS,
                ModuleKind.MENU,
            }:
                family = "execution"
            elif kind in {ModuleKind.CONTROL_CONFIG, ModuleKind.MODEL_RESOURCES}:
                family = "resource"
            elif kind is ModuleKind.RECOVERY:
                family = "recovery"
            elif kind is ModuleKind.RUN_RECORDS:
                family = "result"
            else:
                family = "other"
        counts[family] = counts.get(family, 0) + 1
    order = ("orchestrator", "perception", "execution", "resource", "result", "recovery", "other")
    return tuple((name, counts[name]) for name in order if counts.get(name, 0))


def _adaptive_project_node_from_structural_bounds(
    node: SpatialProjectNodeProjection,
    internal: "ProjectInternalSceneProjection",
) -> SpatialProjectNodeProjection:
    """Derive one stable membrane from all authoritative module geometry.

    This calculation consumes the complete editing projection, never the current
    viewport, LOD materialization set or runtime overlay.  The Workspace-owned
    anchor remains unchanged; only local membrane bounds expand around the
    stable structural origin.
    """

    left = -PROJECT_NODE_WIDTH / 2.0
    top = -PROJECT_NODE_HEIGHT / 2.0
    right = PROJECT_NODE_WIDTH / 2.0
    bottom = PROJECT_NODE_HEIGHT / 2.0
    for module in internal.modules:
        left = min(left, float(module.anchor_x))
        top = min(top, float(module.anchor_y))
        right = max(right, float(module.anchor_x + module.width))
        bottom = max(bottom, float(module.anchor_y + module.height))
    membrane_left = left - PROJECT_MEMBRANE_PADDING_X
    membrane_top = top - PROJECT_MEMBRANE_PADDING_Y
    membrane_width = max(PROJECT_NODE_WIDTH, right - left + 2.0 * PROJECT_MEMBRANE_PADDING_X)
    membrane_height = max(PROJECT_NODE_HEIGHT, bottom - top + 2.0 * PROJECT_MEMBRANE_PADDING_Y)
    return replace(
        node,
        width=membrane_width,
        height=membrane_height,
        membrane_offset_x=node.structural_origin_offset_x + membrane_left,
        membrane_offset_y=node.structural_origin_offset_y + membrane_top,
        organism_expanded=True,
        orchestrator_available=any(
            _module_kind_value(module.source_view) is ModuleKind.ORCHESTRATOR
            for module in internal.modules
        ),
        module_family_counts=_project_module_family_counts(internal.source_project),
    )


def spatial_scene_with_adaptive_project_organism(
    world: SpatialSceneProjection,
    internal: "ProjectInternalSceneProjection | None",
) -> SpatialSceneProjection:
    if internal is None:
        return world
    target_id = internal.project_id
    projects = tuple(
        _adaptive_project_node_from_structural_bounds(node, internal)
        if node.identity.project_id == target_id
        else node
        for node in world.projects
    )
    adapted = next((node for node in projects if node.identity.project_id == target_id), None)
    if adapted is None:
        return world
    relation_by_id = {item.relation_id: item for item in world.editing_relations}
    endpoints = []
    for endpoint in world.reference_endpoints:
        relation = relation_by_id.get(endpoint.relation_id)
        if relation is not None and relation.source_visual_entity_id == adapted.visual_entity_id:
            x, y = _resource_endpoint_anchor(adapted, endpoint.relation_id)
            endpoints.append(replace(endpoint, anchor_x=x, anchor_y=y))
        else:
            endpoints.append(endpoint)
    payload = "|".join(
        f"{node.identity.project_id}:{node.membrane_scene_x:.3f}:{node.membrane_scene_y:.3f}:"
        f"{node.width:.3f}:{node.height:.3f}:{node.membrane_algorithm_version}"
        for node in projects
    )
    revision = int(
        sha256(f"{world.layout_revision}|{payload}".encode("utf-8")).hexdigest()[:8],
        16,
    )
    return replace(
        world,
        projects=projects,
        reference_endpoints=tuple(endpoints),
        layout_revision=revision,
    )

def build_spatial_scene_projection(
    projects: Iterable[ProjectSpaceViewModel],
    layout_store: SpatialProjectLayoutStore,
    *,
    editing_relations: Iterable[SpatialEditingRelationProjection] = (),
    workspace: AutomationStudioWorkspace | None = None,
) -> SpatialSceneProjection:
    source_projects = tuple(projects)
    legacy_ids = tuple(
        project.identity.project_id
        for project in source_projects
        if project.world_x is None or project.world_y is None
    )
    layout_store.update(legacy_ids)

    def _sort_key(project: ProjectSpaceViewModel):
        if project.world_x is not None and project.world_y is not None:
            return (0, float(project.world_y), float(project.world_x), project.identity.project_id)
        return (1, float(layout_store.slot_for(project.identity.project_id)), 0.0, project.identity.project_id)

    nodes: list[SpatialProjectNodeProjection] = []
    for project in sorted(source_projects, key=_sort_key):
        project_id = project.identity.project_id
        if project.world_x is not None and project.world_y is not None:
            slot_index = -1
            anchor_x, anchor_y = float(project.world_x), float(project.world_y)
        else:
            slot_index = layout_store.slot_for(project_id)
            anchor_x, anchor_y = _anchor_for_slot(slot_index)
        nodes.append(
            SpatialProjectNodeProjection(
                identity=project.identity,
                visual_entity_id=f"spatial:project:{project_id}",
                visual_role=StructuralVisualRole.PROJECT_CELL,
                membrane_role=StructuralVisualRole.PROJECT_MEMBRANE,
                anchor_x=anchor_x,
                anchor_y=anchor_y,
                width=PROJECT_NODE_WIDTH,
                height=PROJECT_NODE_HEIGHT,
                slot_index=slot_index,
                runtime_projection_key=project.identity.document_id,
                orchestrator_available=any(
                    str(module.identity.module_kind) == ModuleKind.ORCHESTRATOR.value
                    for module in project.modules
                ),
                module_family_counts=_project_module_family_counts(project),
                source_view=project,
            )
        )
    node_rows = tuple(nodes)
    explicit_relations = tuple(editing_relations)
    workspace_relations: tuple[SpatialEditingRelationProjection, ...] = ()
    endpoints: tuple[SpatialReferenceEndpointProjection, ...] = ()
    diagnostics: tuple[SpatialEditingRelationDiagnosticProjection, ...] = ()
    if workspace is not None:
        workspace_relations, endpoints, diagnostics = _workspace_editing_projection(
            workspace, node_rows
        )
    relations = tuple(sorted((*explicit_relations, *workspace_relations), key=lambda item: item.relation_id))
    relation_counts: dict[str, int] = {}
    for relation in relations:
        relation_counts[relation.source_visual_entity_id] = (
            relation_counts.get(relation.source_visual_entity_id, 0) + 1
        )
    node_rows = tuple(
        replace(node, explicit_relation_count=relation_counts.get(node.visual_entity_id, 0))
        for node in node_rows
    )
    known_entities = {node.visual_entity_id for node in node_rows}
    known_entities.update(item.visual_entity_id for item in endpoints)
    for relation in relations:
        if (
            relation.source_visual_entity_id not in known_entities
            or relation.target_visual_entity_id not in known_entities
        ):
            raise ValueError("spatial relation references an unknown visual entity")
    return SpatialSceneProjection(
        schema=SPATIAL_PROJECT_WORKBENCH_SCHEMA,
        contract=SPATIAL_PROJECT_WORKBENCH_CONTRACT,
        layout_algorithm_version=SPATIAL_LAYOUT_ALGORITHM_VERSION,
        layout_revision=max(
            layout_store.revision,
            max((int(project.workspace_revision) for project in source_projects), default=0),
            int(workspace.revision) if workspace is not None else 0,
        ),
        projects=node_rows,
        editing_relations=relations,
        reference_endpoints=endpoints,
        relation_diagnostics=diagnostics,
    )


def build_spatial_status_overlay(
    projects: Iterable[ProjectSpaceViewModel],
) -> SpatialStatusOverlaySnapshot:
    statuses = tuple(
        SpatialProjectStatusProjection(
            project_id=project.identity.project_id,
            badge=project.status_badge,
            run_id=project.status_badge.run_id,
            source_revision=project.status_badge.source_revision,
        )
        for project in sorted(
            projects,
            key=lambda item: item.identity.project_id,
        )
    )
    return SpatialStatusOverlaySnapshot(
        projects=statuses,
        source_run_ids=tuple(
            sorted({status.run_id for status in statuses if status.run_id})
        ),
        source_revision=max(
            (status.source_revision for status in statuses),
            default=0,
        ),
    )


def semantic_zoom_band(
    zoom: float,
    previous: SemanticZoomBand,
) -> SemanticZoomBand:
    value = max(MIN_SPATIAL_ZOOM, min(MAX_SPATIAL_ZOOM, float(zoom)))
    if previous is SemanticZoomBand.WORLD_OVERVIEW:
        return (
            SemanticZoomBand.PROJECT_SUMMARY
            if value >= WORLD_TO_SUMMARY_ENTER_ZOOM
            else SemanticZoomBand.WORLD_OVERVIEW
        )
    return (
        SemanticZoomBand.WORLD_OVERVIEW
        if value <= SUMMARY_TO_WORLD_EXIT_ZOOM
        else SemanticZoomBand.PROJECT_SUMMARY
    )


_UNIFIED_BAND_ORDER = (
    UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW,
    UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY,
    UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
    UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
    UnifiedSemanticZoomBand.L4_NODE_DEBUG,
)
_UNIFIED_ENTER_THRESHOLDS = (
    UNIFIED_L0_TO_L1_ENTER_ZOOM,
    UNIFIED_L1_TO_L2_ENTER_ZOOM,
    UNIFIED_L2_TO_L3_ENTER_ZOOM,
    UNIFIED_L3_TO_L4_ENTER_ZOOM,
)
_UNIFIED_EXIT_THRESHOLDS = (
    UNIFIED_L1_TO_L0_EXIT_ZOOM,
    UNIFIED_L2_TO_L1_EXIT_ZOOM,
    UNIFIED_L3_TO_L2_EXIT_ZOOM,
    UNIFIED_L4_TO_L3_EXIT_ZOOM,
)


def unified_semantic_zoom_band(
    zoom: float,
    previous: UnifiedSemanticZoomBand,
    *,
    has_active_project: bool,
    has_active_module: bool = True,
    has_l4_projection: bool = True,
    project_screen_dominance: float = 0.0,
    module_screen_dominance: float = 0.0,
) -> UnifiedSemanticZoomBand:
    """Return a stable L0-L4 density band with bidirectional hysteresis.

    Numeric zoom remains the compatibility input, but the authoritative Unified
    Scene may also provide *screen-space dominance* for the current project and
    module presentation owners.  This prevents a large project from remaining a
    misleading L1 card while it already fills most of the viewport, and prevents
    an unselected module from becoming a giant L2 rectangle when the camera lens
    is already close enough to treat that module as the presentation subject.

    The dominance values are observational ratios, not saved geometry or route
    state.  A value of ``1.0`` means the object's largest projected dimension is
    approximately the size of the viewport's corresponding dimension.

    Availability still caps depth:

    * no project presentation target -> cap at L1;
    * project target but no module target -> cap at L2;
    * module target without an exact L4 projection -> cap at L3;
    * exact module + L4 projection -> allow L4.

    Optional geometry inputs default to zero so historical direct callers retain
    the exact numeric-only behavior.
    """

    value = max(MIN_SPATIAL_ZOOM, min(MAX_SPATIAL_ZOOM, float(zoom)))
    project_dominance = max(0.0, float(project_screen_dominance))
    module_dominance = max(0.0, float(module_screen_dominance))
    try:
        index = _UNIFIED_BAND_ORDER.index(previous)
    except ValueError:
        index = 0
    if not bool(has_active_project):
        max_index = 1
    elif not bool(has_active_module):
        max_index = 2
    elif not bool(has_l4_projection):
        max_index = 3
    else:
        max_index = 4
    index = min(index, max_index)

    def _can_enter(boundary_index: int) -> bool:
        if value >= _UNIFIED_ENTER_THRESHOLDS[boundary_index]:
            return True
        if boundary_index == 1:
            return project_dominance >= 0.82
        if boundary_index == 2:
            return module_dominance >= 0.22
        if boundary_index == 3:
            return module_dominance >= 0.30
        return False

    def _must_exit(boundary_index: int) -> bool:
        # Screen dominance may advance a large owner into a deeper semantic band
        # before the numeric enter threshold, but it must never make the parent
        # band unreachable while zooming out.  Each reverse boundary therefore
        # has a numeric escape floor at the lower band's forward-enter threshold.
        if boundary_index == 1:
            return value <= _UNIFIED_EXIT_THRESHOLDS[boundary_index] and (
                project_dominance <= 0.66
                or value <= UNIFIED_L0_TO_L1_ENTER_ZOOM
            )
        if boundary_index == 2:
            return value <= _UNIFIED_EXIT_THRESHOLDS[boundary_index] and (
                module_dominance <= 0.17
                or value <= UNIFIED_L1_TO_L2_ENTER_ZOOM
            )
        if boundary_index == 3:
            return value <= _UNIFIED_EXIT_THRESHOLDS[boundary_index] and (
                module_dominance <= 0.25
                or value <= UNIFIED_L2_TO_L3_ENTER_ZOOM
            )
        return value <= _UNIFIED_EXIT_THRESHOLDS[boundary_index]

    # One semantic derivation may cross at most one adjacent boundary.  Geometry
    # dominance is a presentation hint, not permission to collapse L0 -> L2 or
    # L2 -> L0 in one refresh.  When the numeric reverse floor is reached, exit
    # wins over a simultaneous dominance-based enter so no band can deadlock.
    # Availability caps remain fail-closed above.
    if index > 0 and _must_exit(index - 1):
        return _UNIFIED_BAND_ORDER[index - 1]
    if index < max_index and _can_enter(index):
        return _UNIFIED_BAND_ORDER[index + 1]
    return _UNIFIED_BAND_ORDER[index]


def _spatial_object_admission(
    category: SpatialSceneObjectCategory,
    *,
    visible: bool,
    role: SpatialPresentationRole,
    detail_level: str,
    interactive: bool = False,
    focusable: bool = False,
    tooltip_enabled: bool = False,
    accessibility_exposed: bool = False,
    diagnostic_presentation: SpatialDiagnosticPresentation = (
        SpatialDiagnosticPresentation.NONE
    ),
    diagnostic_density: SpatialDiagnosticDensity = SpatialDiagnosticDensity.NONE,
    materialization_cost_class: SpatialMaterializationCostClass = (
        SpatialMaterializationCostClass.LIGHT
    ),
    presentation_opacity: float | None = None,
) -> SpatialObjectAdmissionDecision:
    resolved_opacity = (
        0.22
        if presentation_opacity is None
        and role is SpatialPresentationRole.SUPPORTING
        else 1.0 if presentation_opacity is None else float(presentation_opacity)
    )
    return SpatialObjectAdmissionDecision(
        category=category,
        visible=visible,
        role=role,
        detail_level=detail_level,
        interactive=interactive,
        focusable=focusable,
        tooltip_enabled=tooltip_enabled,
        accessibility_exposed=accessibility_exposed,
        diagnostic_presentation=diagnostic_presentation,
        diagnostic_density=diagnostic_density,
        materialization_cost_class=materialization_cost_class,
        presentation_opacity=resolved_opacity,
    )


def _hidden_spatial_object_admission(
    category: SpatialSceneObjectCategory,
) -> SpatialObjectAdmissionDecision:
    return _spatial_object_admission(
        category,
        visible=False,
        role=SpatialPresentationRole.HIDDEN,
        detail_level="hidden",
        materialization_cost_class=SpatialMaterializationCostClass.NONE,
    )


def _unified_object_admission_matrix(
    band: UnifiedSemanticZoomBand,
) -> tuple[SpatialObjectAdmissionDecision, ...]:
    matrix = {
        category: _hidden_spatial_object_admission(category)
        for category in SpatialSceneObjectCategory
    }

    def admit(
        category: SpatialSceneObjectCategory,
        *,
        role: SpatialPresentationRole,
        detail_level: str,
        interactive: bool = False,
        focusable: bool = False,
        tooltip_enabled: bool = False,
        accessibility_exposed: bool = False,
        diagnostic_presentation: SpatialDiagnosticPresentation = (
            SpatialDiagnosticPresentation.NONE
        ),
        diagnostic_density: SpatialDiagnosticDensity = SpatialDiagnosticDensity.NONE,
        materialization_cost_class: SpatialMaterializationCostClass = (
            SpatialMaterializationCostClass.LIGHT
        ),
        presentation_opacity: float | None = None,
    ) -> None:
        matrix[category] = _spatial_object_admission(
            category,
            visible=True,
            role=role,
            detail_level=detail_level,
            interactive=interactive,
            focusable=focusable,
            tooltip_enabled=tooltip_enabled,
            accessibility_exposed=accessibility_exposed,
            diagnostic_presentation=diagnostic_presentation,
            diagnostic_density=diagnostic_density,
            materialization_cost_class=materialization_cost_class,
            presentation_opacity=presentation_opacity,
        )

    if band is UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW:
        admit(
            SpatialSceneObjectCategory.PROJECT_MEMBRANE,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="world_cell",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.PROJECT_SUMMARY,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="health_summary",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        for category in (
            SpatialSceneObjectCategory.WORKSPACE_RELATION,
            SpatialSceneObjectCategory.WORLD_REFERENCE_ENDPOINT,
        ):
            admit(
                category,
                role=SpatialPresentationRole.SUPPORTING,
                detail_level="world_relation_hint",
            )
        admit(
            SpatialSceneObjectCategory.RELATION_DIAGNOSTIC,
            role=SpatialPresentationRole.SUPPORTING,
            detail_level="diagnostic_badge",
            diagnostic_presentation=SpatialDiagnosticPresentation.BADGE,
            diagnostic_density=SpatialDiagnosticDensity.SUMMARY,
        )

    elif band is UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY:
        admit(
            SpatialSceneObjectCategory.PROJECT_MEMBRANE,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="project_summary",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.PROJECT_SUMMARY,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="project_summary",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        # L1 is a low-detail view of the same authoritative module objects.
        # It must not replace them with family slots or membrane-owned organelle
        # badges.  Both retained/focused and ordinary module categories therefore
        # remain visible as readonly supporting context at their formal positions.
        for category, detail in (
            (SpatialSceneObjectCategory.PROJECT_STRUCTURAL_ORIGIN, "origin_hint"),
            (SpatialSceneObjectCategory.MODULE_PRIMARY, "project_summary_marker"),
            (SpatialSceneObjectCategory.MODULE_SUPPORTING, "project_summary_marker"),
            (SpatialSceneObjectCategory.MODULE_AGGREGATE, "geometry_aggregate"),
        ):
            admit(
                category,
                role=SpatialPresentationRole.SUPPORTING,
                detail_level=detail,
                presentation_opacity=(
                    0.56
                    if category in {
                        SpatialSceneObjectCategory.MODULE_PRIMARY,
                        SpatialSceneObjectCategory.MODULE_SUPPORTING,
                    }
                    else 1.0
                ),
            )
        admit(
            SpatialSceneObjectCategory.RELATION_DIAGNOSTIC,
            role=SpatialPresentationRole.SUPPORTING,
            detail_level="diagnostic_badge",
            diagnostic_presentation=SpatialDiagnosticPresentation.BADGE,
            diagnostic_density=SpatialDiagnosticDensity.SUMMARY,
        )

    elif band is UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS:
        for category, detail in (
            (SpatialSceneObjectCategory.PROJECT_MEMBRANE, "project_context_shell"),
            (SpatialSceneObjectCategory.PROJECT_SUMMARY, "project_context_label"),
            (SpatialSceneObjectCategory.PROJECT_STRUCTURAL_ORIGIN, "origin_hint"),
            (SpatialSceneObjectCategory.MODULE_AGGREGATE, "viewport_aggregate"),
            (SpatialSceneObjectCategory.MODULE_CLUSTER_HULL, "family_region"),
            (SpatialSceneObjectCategory.EDITING_RELATION, "editing_relation"),
            (SpatialSceneObjectCategory.MODULE_MEMBERSHIP_RELATION, "membership_hint"),
            (SpatialSceneObjectCategory.WORLD_REFERENCE_ENDPOINT, "reference_hint"),
            (SpatialSceneObjectCategory.TASK_FLOW_EDGE, "task_flow_edge"),
            (SpatialSceneObjectCategory.RUNTIME_PATH, "runtime_path"),
            (SpatialSceneObjectCategory.RUNTIME_TOPOLOGY, "topology_channel"),
            (SpatialSceneObjectCategory.RUN_TRACE, "trace_channel"),
            (SpatialSceneObjectCategory.TRACE_CURSOR, "trace_cursor"),
            (SpatialSceneObjectCategory.BLOCKED_DOWNSTREAM, "blocked_path"),
            (SpatialSceneObjectCategory.EVIDENCE, "evidence_path"),
        ):
            admit(
                category,
                role=SpatialPresentationRole.SUPPORTING,
                detail_level=detail,
            )
        admit(
            SpatialSceneObjectCategory.MODULE_PRIMARY,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="module_internals",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.MODULE_SUPPORTING,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="module_internals",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.TASK_FLOW_NODE,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="task_flow_preview",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.RUNTIME_MICRO_NODE,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="runtime_micro",
            interactive=True,
            focusable=False,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        for category in (
            SpatialSceneObjectCategory.RELATION_DIAGNOSTIC,
            SpatialSceneObjectCategory.FAILURE_ORIGIN,
        ):
            admit(
                category,
                role=SpatialPresentationRole.PRIMARY,
                detail_level="bounded_diagnostic",
                interactive=False,
                focusable=False,
                tooltip_enabled=False,
                accessibility_exposed=False,
                diagnostic_presentation=SpatialDiagnosticPresentation.BADGE,
                diagnostic_density=SpatialDiagnosticDensity.CONTEXT,
            )

    elif band is UnifiedSemanticZoomBand.L3_MODULE_FOCUS:
        for category, detail in (
            (SpatialSceneObjectCategory.PROJECT_MEMBRANE, "module_focus_project_context"),
            (SpatialSceneObjectCategory.PROJECT_SUMMARY, "project_context_label"),
            (SpatialSceneObjectCategory.MODULE_SUPPORTING, "supporting_shell"),
        ):
            admit(
                category,
                role=SpatialPresentationRole.SUPPORTING,
                detail_level=detail,
                presentation_opacity=(
                    0.42
                    if category is SpatialSceneObjectCategory.MODULE_SUPPORTING
                    else 1.0
                ),
            )
        admit(
            SpatialSceneObjectCategory.MODULE_PRIMARY,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="module_focus",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.L3_PRIMARY_ECOLOGY,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="local_ecology",
            interactive=True,
            materialization_cost_class=SpatialMaterializationCostClass.HEAVY,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.TASK_FLOW_NODE,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="focused_orchestrator_task_flow",
            interactive=True,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.TASK_FLOW_EDGE,
            role=SpatialPresentationRole.SUPPORTING,
            detail_level="focused_orchestrator_task_flow_edge",
        )
        admit(
            SpatialSceneObjectCategory.RUNTIME_MICRO_NODE,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="module_relevant_runtime",
            interactive=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.L4_UNAVAILABLE_DIAGNOSTIC,
            role=SpatialPresentationRole.SUPPORTING,
            detail_level="bounded_l4_unavailable",
            diagnostic_presentation=SpatialDiagnosticPresentation.BOUNDED_CALLOUT,
            diagnostic_density=SpatialDiagnosticDensity.SUMMARY,
        )
        admit(
            SpatialSceneObjectCategory.FAILURE_ORIGIN,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="focused_failure_badge",
            diagnostic_presentation=SpatialDiagnosticPresentation.BADGE,
            diagnostic_density=SpatialDiagnosticDensity.FULL,
        )

    else:  # L4_NODE_DEBUG
        for category, detail in (
            (SpatialSceneObjectCategory.PROJECT_MEMBRANE, "distant_project_context"),
            (SpatialSceneObjectCategory.MODULE_PRIMARY, "node_context_shell"),
            (SpatialSceneObjectCategory.L3_SUPPORTING_ECOLOGY, "supporting_local_ecology"),
        ):
            admit(
                category,
                role=SpatialPresentationRole.SUPPORTING,
                detail_level=detail,
                presentation_opacity=(
                    0.42
                    if category is SpatialSceneObjectCategory.L3_SUPPORTING_ECOLOGY
                    else 1.0
                ),
            )
        admit(
            SpatialSceneObjectCategory.L4_NODE,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="node_debug",
            interactive=True,
            diagnostic_density=SpatialDiagnosticDensity.FULL,
            materialization_cost_class=SpatialMaterializationCostClass.HEAVY,
            focusable=True,
            tooltip_enabled=True,
            accessibility_exposed=True,
        )
        admit(
            SpatialSceneObjectCategory.L4_EDGE,
            role=SpatialPresentationRole.PRIMARY,
            detail_level="node_edge",
        )

    return tuple(matrix[category] for category in SpatialSceneObjectCategory)


UNIFIED_SCENE_OBJECT_CENSUS: tuple[
    tuple[str, SpatialSceneObjectCategory, str], ...
] = (
    ("_SpatialProjectItem", SpatialSceneObjectCategory.PROJECT_MEMBRANE, "world/projects"),
    ("_SpatialStructuralContentItem", SpatialSceneObjectCategory.PROJECT_STRUCTURAL_ORIGIN, "project structural transform"),
    ("_SpatialModuleItem", SpatialSceneObjectCategory.MODULE_PRIMARY, "project internal modules"),
    ("_SpatialAggregateItem", SpatialSceneObjectCategory.MODULE_AGGREGATE, "bounded materialization aggregate"),
    ("_SpatialModuleClusterHullItem", SpatialSceneObjectCategory.MODULE_CLUSTER_HULL, "derived module family bounds"),
    ("_SpatialModuleLocalEcologyItem", SpatialSceneObjectCategory.L3_PRIMARY_ECOLOGY, "ModuleLocalEcologyProjection"),
    ("_SpatialL4NodeItem", SpatialSceneObjectCategory.L4_NODE, "L4ReadOnlyProjection.nodes"),
    ("_SpatialL4EdgeItem", SpatialSceneObjectCategory.L4_EDGE, "L4ReadOnlyProjection.edges"),
    ("_SpatialL4UnavailableItem", SpatialSceneObjectCategory.L4_UNAVAILABLE_DIAGNOSTIC, "L4 availability diagnostics"),
    ("_SpatialReferenceEndpointItem", SpatialSceneObjectCategory.WORLD_REFERENCE_ENDPOINT, "Workspace resource references"),
    ("_SpatialEditingRelationLineItem", SpatialSceneObjectCategory.EDITING_RELATION, "Workspace/module editing projection"),
    ("_SpatialRelationDiagnosticItem", SpatialSceneObjectCategory.RELATION_DIAGNOSTIC, "Workspace relation diagnostics"),
    ("_SpatialTaskFlowNodeItem", SpatialSceneObjectCategory.TASK_FLOW_NODE, "readonly Task Flow preview"),
    ("_SpatialTaskFlowEdgeItem", SpatialSceneObjectCategory.TASK_FLOW_EDGE, "readonly Task Flow preview"),
    ("_SpatialRuntimeMicroNodeItem", SpatialSceneObjectCategory.RUNTIME_MICRO_NODE, "SpatialRuntimeOverlaySnapshot.entities"),
    ("_SpatialRuntimeLineItem", SpatialSceneObjectCategory.RUNTIME_PATH, "SpatialRuntimeOverlaySnapshot.paths"),
    ("_SpatialTopologyChannelLineItem", SpatialSceneObjectCategory.RUNTIME_TOPOLOGY, "RuntimeSpatialChannelsSnapshot.topology"),
    ("_SpatialTraceEventLineItem", SpatialSceneObjectCategory.RUN_TRACE, "RuntimeSpatialChannelsSnapshot.trace"),
    ("_SpatialTraceCursorItem", SpatialSceneObjectCategory.TRACE_CURSOR, "RuntimeSpatialChannelsSnapshot.cursor"),
    ("_SpatialDiagnosticPathLineItem", SpatialSceneObjectCategory.FAILURE_ORIGIN, "SceneDiagnosticPath"),
)


def unified_scene_object_census() -> tuple[
    tuple[str, SpatialSceneObjectCategory, str], ...
]:
    return UNIFIED_SCENE_OBJECT_CENSUS


def unified_semantic_display_policy(
    band: UnifiedSemanticZoomBand,
) -> UnifiedSemanticDisplayPolicy:
    policies = {
        UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW: UnifiedSemanticDisplayPolicy(
            band=band,
            materialize_modules=False,
            show_module_relations=False,
            show_runtime_paths=False,
            project_detail_level="overview",
            module_detail_level="hidden",
            show_all_projects=True,
            all_modules_primary=False,
            task_flow_requires_orchestrator_focus=False,
            object_admissions=_unified_object_admission_matrix(band),
        ),
        UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY: UnifiedSemanticDisplayPolicy(
            band=band,
            materialize_modules=True,
            show_module_relations=False,
            show_runtime_paths=False,
            project_detail_level="summary",
            module_detail_level="same_object_summary_marker",
            show_all_projects=False,
            all_modules_primary=False,
            task_flow_requires_orchestrator_focus=False,
            object_admissions=_unified_object_admission_matrix(band),
        ),
        UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS: UnifiedSemanticDisplayPolicy(
            band=band,
            materialize_modules=True,
            show_module_relations=True,
            show_runtime_paths=True,
            project_detail_level="context",
            module_detail_level="internals",
            show_all_projects=False,
            all_modules_primary=True,
            task_flow_requires_orchestrator_focus=False,
            object_admissions=_unified_object_admission_matrix(band),
        ),
        UnifiedSemanticZoomBand.L3_MODULE_FOCUS: UnifiedSemanticDisplayPolicy(
            band=band,
            materialize_modules=True,
            show_module_relations=False,
            show_runtime_paths=False,
            project_detail_level="context_shell",
            module_detail_level="focus",
            show_all_projects=False,
            all_modules_primary=False,
            task_flow_requires_orchestrator_focus=True,
            object_admissions=_unified_object_admission_matrix(band),
        ),
        UnifiedSemanticZoomBand.L4_NODE_DEBUG: UnifiedSemanticDisplayPolicy(
            band=band,
            materialize_modules=True,
            show_module_relations=False,
            show_runtime_paths=False,
            project_detail_level="distant_context",
            module_detail_level="node_debug",
            show_all_projects=False,
            all_modules_primary=False,
            task_flow_requires_orchestrator_focus=False,
            object_admissions=_unified_object_admission_matrix(band),
        ),
    }
    return policies[band]


def expected_semantic_band_for_route(
    level: NavigationLevel,
) -> UnifiedSemanticZoomBand:
    if level is NavigationLevel.PROJECT_SPACE:
        return UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW
    if level is NavigationLevel.MODULE_SPACE:
        return UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS
    return UnifiedSemanticZoomBand.L3_MODULE_FOCUS


def build_unified_semantic_context_snapshot(
    *,
    band: UnifiedSemanticZoomBand,
    route_level: NavigationLevel,
    zoom: float,
    interaction: SpatialInteractionSnapshot,
    navigation_revision: int,
    viewport_revision: int,
) -> UnifiedSemanticContextSnapshot:
    expected = expected_semantic_band_for_route(route_level)
    return UnifiedSemanticContextSnapshot(
        band=band,
        expected_band=expected,
        route_level=route_level,
        zoom=max(MIN_SPATIAL_ZOOM, min(MAX_SPATIAL_ZOOM, float(zoom))),
        focus_identity=interaction.camera_focus_target,
        selection_identity=interaction.selected_identity,
        context_mismatch=band is not expected,
        source_navigation_revision=max(0, int(navigation_revision)),
        source_viewport_revision=max(0, int(viewport_revision)),
        source_interaction_revision=max(0, int(interaction.interaction_revision)),
    )


class SpatialViewportStore:
    """Camera-only state. It deliberately has no project/module route fields."""

    def __init__(self) -> None:
        self._snapshot = SpatialViewportSnapshot(
            center_x=0.0,
            center_y=0.0,
            zoom=0.62,
            semantic_band=SemanticZoomBand.WORLD_OVERVIEW,
            viewport_revision=0,
        )

    def snapshot(self) -> SpatialViewportSnapshot:
        return self._snapshot

    def update(
        self,
        *,
        center_x: float | None = None,
        center_y: float | None = None,
        zoom: float | None = None,
    ) -> SpatialViewportSnapshot:
        current = self._snapshot
        next_zoom = max(
            MIN_SPATIAL_ZOOM,
            min(MAX_SPATIAL_ZOOM, current.zoom if zoom is None else float(zoom)),
        )
        next_center_x = current.center_x if center_x is None else float(center_x)
        next_center_y = current.center_y if center_y is None else float(center_y)
        next_band = semantic_zoom_band(next_zoom, current.semantic_band)
        if (
            next_center_x == current.center_x
            and next_center_y == current.center_y
            and next_zoom == current.zoom
            and next_band is current.semantic_band
        ):
            return current
        self._snapshot = SpatialViewportSnapshot(
            center_x=next_center_x,
            center_y=next_center_y,
            zoom=next_zoom,
            semantic_band=next_band,
            viewport_revision=current.viewport_revision + 1,
        )
        return self._snapshot

    def pan_by(self, dx: float, dy: float) -> SpatialViewportSnapshot:
        current = self._snapshot
        return self.update(
            center_x=current.center_x + float(dx),
            center_y=current.center_y + float(dy),
        )

    def zoom_by(self, factor: float) -> SpatialViewportSnapshot:
        if factor <= 0:
            raise ValueError("zoom factor must be positive")
        return self.update(zoom=self._snapshot.zoom * float(factor))


class SpatialInteractionStore:
    """Selection/hover/camera-target state; explicit navigation remains external."""

    def __init__(self) -> None:
        self._snapshot = SpatialInteractionSnapshot()

    def snapshot(self) -> SpatialInteractionSnapshot:
        return self._snapshot

    def update(
        self,
        *,
        selected_identity: str | None = None,
        hover_identity: str | None = None,
        camera_focus_target: str | None = None,
    ) -> SpatialInteractionSnapshot:
        current = self._snapshot
        candidate = replace(
            current,
            selected_identity=(
                current.selected_identity
                if selected_identity is None
                else str(selected_identity or "")
            ),
            hover_identity=(
                current.hover_identity
                if hover_identity is None
                else str(hover_identity or "")
            ),
            camera_focus_target=(
                current.camera_focus_target
                if camera_focus_target is None
                else str(camera_focus_target or "")
            ),
        )
        if candidate == current:
            return current
        self._snapshot = replace(
            candidate,
            interaction_revision=current.interaction_revision + 1,
        )
        return self._snapshot

    def select(self, project_id: str) -> SpatialInteractionSnapshot:
        return self.update(selected_identity=project_id)

    def hover(self, project_id: str) -> SpatialInteractionSnapshot:
        return self.update(hover_identity=project_id)

    def focus_camera_on(self, project_id: str) -> SpatialInteractionSnapshot:
        return self.update(camera_focus_target=project_id)

    def clear(self) -> SpatialInteractionSnapshot:
        return self.update(
            selected_identity="",
            hover_identity="",
            camera_focus_target="",
        )


SPATIAL_PROJECT_INTERNALS_SCHEMA = "spatial_project_internals_v0_1"
SPATIAL_PROJECT_INTERNALS_CONTRACT = (
    "editing_only_project_internals_module_focus_existing_editor_bridge_v0_1"
)
SPATIAL_INTERNAL_LAYOUT_ALGORITHM_VERSION = PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION

MODULE_NODE_WIDTH = 240.0
MODULE_NODE_HEIGHT = 138.0
ORCHESTRATOR_NODE_WIDTH = 290.0
ORCHESTRATOR_NODE_HEIGHT = 190.0


class ProjectInternalZoomBand(str, Enum):
    PROJECT_INTERNALS = "PROJECT_INTERNALS"
    MODULE_FOCUS = "MODULE_FOCUS"


@dataclass(frozen=True, slots=True)
class SpatialModuleNodeProjection:
    project_id: str
    visual_entity_id: str
    visual_role: StructuralVisualRole
    anchor_x: float
    anchor_y: float
    width: float
    height: float
    sector: str
    stable_order: int
    source_view: ModuleEntryViewModel = field(compare=False, repr=False)
    runtime_projection_key: str = ""


@dataclass(frozen=True, slots=True)
class ProjectInternalSceneProjection:
    schema: str
    contract: str
    layout_algorithm_version: str
    layout_revision: int
    project_id: str
    project_visual_entity_id: str
    source_project: ProjectSpaceViewModel = field(compare=False, repr=False)
    modules: tuple[SpatialModuleNodeProjection, ...] = ()
    editing_relations: tuple[SpatialEditingRelationProjection, ...] = ()


@dataclass(frozen=True, slots=True)
class SpatialModuleStatusProjection:
    project_id: str
    module_id: str
    badge: ReadonlyStatusBadge
    run_id: str
    source_revision: int


@dataclass(frozen=True, slots=True)
class SpatialModuleStatusOverlaySnapshot:
    project_id: str
    modules: tuple[SpatialModuleStatusProjection, ...]
    source_run_ids: tuple[str, ...]
    source_revision: int


@dataclass(frozen=True, slots=True)
class SpatialInternalViewportSnapshot:
    center_x: float
    center_y: float
    zoom: float
    semantic_band: ProjectInternalZoomBand
    viewport_revision: int


_MODULE_KIND_LAYOUT: Mapping[ModuleKind, tuple[float, float, str, int]] = {
    # Coordinates are top-left anchors relative to the stable project structural
    # origin.  The default Orchestrator is therefore genuinely centered; saved
    # positions always override these sector hints.
    ModuleKind.ORCHESTRATOR: (-145.0, -95.0, "center", 0),
    ModuleKind.OBSERVERS: (-120.0, -390.0, "perception", 10),
    ModuleKind.MOVEMENT: (-520.0, -210.0, "execution", 20),
    ModuleKind.COMBAT: (-520.0, 80.0, "execution", 30),
    ModuleKind.ITEMS: (-330.0, 360.0, "execution", 40),
    ModuleKind.MENU: (90.0, 360.0, "execution", 50),
    ModuleKind.RECOVERY: (280.0, 80.0, "recovery", 60),
    ModuleKind.CONTROL_CONFIG: (280.0, -210.0, "resource", 70),
    ModuleKind.MODEL_RESOURCES: (200.0, -390.0, "resource", 80),
    ModuleKind.RUN_RECORDS: (-120.0, 560.0, "result", 90),
}


def _module_kind_value(module: ModuleEntryViewModel) -> ModuleKind:
    try:
        return ModuleKind(str(module.identity.module_kind))
    except ValueError:
        return ModuleKind.RUN_RECORDS


def build_project_internal_scene_projection(
    project: ProjectSpaceViewModel,
) -> ProjectInternalSceneProjection:
    modules: list[SpatialModuleNodeProjection] = []
    kind_occurrences: dict[ModuleKind, int] = {}
    saved_layout = project.spatial_layout
    saved_positions = saved_layout.position_map() if saved_layout is not None else {}
    project_prefix = f"{project.identity.project_id}:"
    for module in sorted(
        project.modules,
        key=lambda item: (
            _MODULE_KIND_LAYOUT.get(_module_kind_value(item), (0.0, 0.0, "other", 999))[3],
            item.identity.module_id,
        ),
    ):
        kind = _module_kind_value(module)
        default_x, default_y, sector, stable_order = _MODULE_KIND_LAYOUT.get(
            kind,
            (0.0, 700.0 + 160.0 * len(modules), "other", 999),
        )
        duplicate_index = kind_occurrences.get(kind, 0)
        kind_occurrences[kind] = duplicate_index + 1
        if duplicate_index:
            offsets = ((150.0, 95.0), (-150.0, 95.0), (150.0, -95.0), (-150.0, -95.0))
            ring, slot = divmod(duplicate_index - 1, len(offsets))
            dx, dy = offsets[slot]
            scale = float(ring + 1)
            default_x += dx * scale
            default_y += dy * scale
            stable_order = stable_order * 100 + duplicate_index
        raw_module_id = module.identity.module_id
        if raw_module_id.startswith(project_prefix):
            raw_module_id = raw_module_id[len(project_prefix):]
        saved_position = saved_positions.get(raw_module_id)
        anchor_x = saved_position.x if saved_position is not None else default_x
        anchor_y = saved_position.y if saved_position is not None else default_y
        is_orchestrator = kind is ModuleKind.ORCHESTRATOR
        modules.append(
            SpatialModuleNodeProjection(
                project_id=project.identity.project_id,
                visual_entity_id=f"spatial:module:{module.identity.module_id}",
                visual_role=structural_visual_role_for_module(
                    module.identity.module_kind,
                    module.editor_target,
                ),
                anchor_x=anchor_x,
                anchor_y=anchor_y,
                width=ORCHESTRATOR_NODE_WIDTH if is_orchestrator else MODULE_NODE_WIDTH,
                height=ORCHESTRATOR_NODE_HEIGHT if is_orchestrator else MODULE_NODE_HEIGHT,
                sector=sector,
                stable_order=stable_order,
                source_view=module,
                runtime_projection_key=module.identity.module_id,
            )
        )

    orchestrator = next(
        (item for item in modules if _module_kind_value(item.source_view) is ModuleKind.ORCHESTRATOR),
        None,
    )
    relations: list[SpatialEditingRelationProjection] = []
    if orchestrator is not None:
        for module in modules:
            if module is orchestrator:
                continue
            relations.append(
                SpatialEditingRelationProjection(
                    relation_id=f"membership:{project.identity.project_id}:{module.source_view.identity.module_id}",
                    relation_kind=SpatialRelationKind.MODULE_MEMBERSHIP,
                    source_visual_entity_id=orchestrator.visual_entity_id,
                    target_visual_entity_id=module.visual_entity_id,
                    source_kind="project_module_membership",
                    source_identity=module.source_view.identity.module_id,
                    provenance="ProjectSpaceViewModel.modules",
                )
            )
    layout_algorithm_version = (
        saved_layout.layout_algorithm_version
        if saved_layout is not None
        else SPATIAL_INTERNAL_LAYOUT_ALGORITHM_VERSION
    )
    layout_revision = _project_internal_layout_revision(tuple(modules))
    return ProjectInternalSceneProjection(
        schema=SPATIAL_PROJECT_INTERNALS_SCHEMA,
        contract=SPATIAL_PROJECT_INTERNALS_CONTRACT,
        layout_algorithm_version=layout_algorithm_version,
        layout_revision=layout_revision,
        project_id=project.identity.project_id,
        project_visual_entity_id=f"spatial:project:{project.identity.project_id}",
        source_project=project,
        modules=tuple(modules),
        editing_relations=tuple(relations),
    )



def _project_internal_layout_revision(
    modules: tuple[SpatialModuleNodeProjection, ...],
) -> int:
    revision_payload = "|".join(
        f"{item.source_view.identity.module_id}:{item.anchor_x:.6f}:{item.anchor_y:.6f}"
        for item in modules
    )
    return int(sha256(revision_payload.encode("utf-8")).hexdigest()[:8], 16)


def project_internal_scene_with_module_position(
    projection: ProjectInternalSceneProjection,
    module_id: str,
    *,
    x: float,
    y: float,
) -> ProjectInternalSceneProjection:
    """Return one transient editing projection with a single moved module.

    This helper changes only the shared spatial projection consumed by items,
    relations, minimap and runtime overlay geometry. It never mutates the saved
    BlueprintV2Project or RuntimePlan.
    """

    target = str(module_id or "")
    found = False
    modules: list[SpatialModuleNodeProjection] = []
    for node in projection.modules:
        if node.source_view.identity.module_id == target:
            modules.append(replace(node, anchor_x=float(x), anchor_y=float(y)))
            found = True
        else:
            modules.append(node)
    if not found:
        raise KeyError(f"unknown spatial module identity: {target}")
    rows = tuple(modules)
    return replace(
        projection,
        modules=rows,
        layout_revision=_project_internal_layout_revision(rows),
    )

def build_spatial_module_status_overlay(
    project: ProjectSpaceViewModel,
) -> SpatialModuleStatusOverlaySnapshot:
    statuses = tuple(
        SpatialModuleStatusProjection(
            project_id=project.identity.project_id,
            module_id=module.identity.module_id,
            badge=module.status_badge,
            run_id=module.status_badge.run_id,
            source_revision=module.status_badge.source_revision,
        )
        for module in sorted(project.modules, key=lambda item: item.identity.module_id)
    )
    return SpatialModuleStatusOverlaySnapshot(
        project_id=project.identity.project_id,
        modules=statuses,
        source_run_ids=tuple(sorted({item.run_id for item in statuses if item.run_id})),
        source_revision=max((item.source_revision for item in statuses), default=0),
    )


def project_internal_zoom_band(
    zoom: float,
    previous: ProjectInternalZoomBand,
) -> ProjectInternalZoomBand:
    value = max(MIN_SPATIAL_ZOOM, min(MAX_SPATIAL_ZOOM, float(zoom)))
    if previous is ProjectInternalZoomBand.PROJECT_INTERNALS:
        return (
            ProjectInternalZoomBand.MODULE_FOCUS
            if value >= 1.16
            else ProjectInternalZoomBand.PROJECT_INTERNALS
        )
    return (
        ProjectInternalZoomBand.PROJECT_INTERNALS
        if value <= 0.94
        else ProjectInternalZoomBand.MODULE_FOCUS
    )


class SpatialInternalViewportStore:
    """Camera-only project-internal state; formal route remains ProjectNavigationStore."""

    def __init__(self) -> None:
        self._snapshot = SpatialInternalViewportSnapshot(
            center_x=0.0,
            center_y=60.0,
            zoom=0.72,
            semantic_band=ProjectInternalZoomBand.PROJECT_INTERNALS,
            viewport_revision=0,
        )

    def snapshot(self) -> SpatialInternalViewportSnapshot:
        return self._snapshot

    def update(
        self,
        *,
        center_x: float | None = None,
        center_y: float | None = None,
        zoom: float | None = None,
    ) -> SpatialInternalViewportSnapshot:
        current = self._snapshot
        next_zoom = max(
            MIN_SPATIAL_ZOOM,
            min(MAX_SPATIAL_ZOOM, current.zoom if zoom is None else float(zoom)),
        )
        next_center_x = current.center_x if center_x is None else float(center_x)
        next_center_y = current.center_y if center_y is None else float(center_y)
        next_band = project_internal_zoom_band(next_zoom, current.semantic_band)
        if (
            next_center_x == current.center_x
            and next_center_y == current.center_y
            and next_zoom == current.zoom
            and next_band is current.semantic_band
        ):
            return current
        self._snapshot = SpatialInternalViewportSnapshot(
            center_x=next_center_x,
            center_y=next_center_y,
            zoom=next_zoom,
            semantic_band=next_band,
            viewport_revision=current.viewport_revision + 1,
        )
        return self._snapshot

    def zoom_by(self, factor: float) -> SpatialInternalViewportSnapshot:
        if factor <= 0:
            raise ValueError("zoom factor must be positive")
        return self.update(zoom=self._snapshot.zoom * float(factor))



STRUCTURAL_VISUAL_PROJECTION_SCHEMA = "structural_visual_projection_v0_1"
STRUCTURAL_VISUAL_PROJECTION_CONTRACT = (
    "editing_identity_derived_project_membrane_nucleus_and_organelle_roles_v0_1"
)


@dataclass(frozen=True, slots=True)
class StructuralVisualEntityProjection:
    visual_entity_id: str
    role: StructuralVisualRole
    source_kind: str
    source_identity: str
    project_id: str
    module_id: str = ""


@dataclass(frozen=True, slots=True)
class StructuralVisualProjection:
    schema: str
    contract: str
    revision: int
    source_scene_revision: int
    entities: tuple[StructuralVisualEntityProjection, ...]

    def __post_init__(self) -> None:
        if self.schema != STRUCTURAL_VISUAL_PROJECTION_SCHEMA:
            raise ValueError("unexpected structural visual projection schema")
        if self.contract != STRUCTURAL_VISUAL_PROJECTION_CONTRACT:
            raise ValueError("unexpected structural visual projection contract")
        ids = tuple(item.visual_entity_id for item in self.entities)
        if len(ids) != len(set(ids)):
            raise ValueError("structural visual entity identities must be unique")


def build_structural_visual_projection(
    projection: "UnifiedHierarchicalSceneProjection",
) -> StructuralVisualProjection:
    """Build one immutable renderer projection from editing-domain identities.

    Runtime state is deliberately absent.  Runtime/failure appearance remains a
    separate readonly overlay over these stable structural roles.
    """

    entities: list[StructuralVisualEntityProjection] = []
    for project in projection.world.projects:
        project_id = project.identity.project_id
        entities.append(
            StructuralVisualEntityProjection(
                visual_entity_id=project.visual_entity_id,
                role=project.visual_role,
                source_kind="workspace_project_membership",
                source_identity=(
                    project.identity.workspace_project_ref_id
                    or project.identity.project_uid
                    or project.identity.project_id
                ),
                project_id=project_id,
            )
        )
        entities.append(
            StructuralVisualEntityProjection(
                visual_entity_id=f"{project.visual_entity_id}:membrane",
                role=project.membrane_role,
                source_kind="workspace_project_membership",
                source_identity=(
                    project.identity.workspace_project_ref_id
                    or project.identity.project_uid
                    or project.identity.project_id
                ),
                project_id=project_id,
            )
        )
    for project_internal in projection.project_internals:
        for module in project_internal.modules:
            module_id = module.source_view.identity.module_id
            entities.append(
                StructuralVisualEntityProjection(
                    visual_entity_id=module.visual_entity_id,
                    role=module.visual_role,
                    source_kind="project_module_definition",
                    source_identity=module_id,
                    project_id=project_internal.project_id,
                    module_id=module_id,
                )
            )
    payload = "|".join(
        f"{item.visual_entity_id}:{item.role.value}:{item.source_identity}"
        for item in entities
    )
    revision = int(
        sha256(
            f"{projection.revision}|{payload}".encode("utf-8")
        ).hexdigest()[:8],
        16,
    )
    return StructuralVisualProjection(
        schema=STRUCTURAL_VISUAL_PROJECTION_SCHEMA,
        contract=STRUCTURAL_VISUAL_PROJECTION_CONTRACT,
        revision=revision,
        source_scene_revision=projection.revision,
        entities=tuple(entities),
    )


UNIFIED_HIERARCHICAL_SCENE_SCHEMA = "unified_hierarchical_scene_v0_1"
UNIFIED_HIERARCHICAL_SCENE_CONTRACT = (
    "one_default_scene_world_project_internals_portal_anchor_readonly_overlay_v0_1"
)


@dataclass(frozen=True, slots=True)
class UnifiedHierarchicalSceneProjection:
    """Immutable owner-indexed hierarchy for the one continuous spatial canvas.

    ``active_project`` remains as a compatibility view of the current presentation
    owner.  ``project_internals`` is the authoritative route-independent hierarchy:
    zoom/focus may choose any project branch without changing NavigationState.
    """

    schema: str
    contract: str
    revision: int
    navigation_revision: int
    active_project_id: str
    world: SpatialSceneProjection
    active_project: ProjectInternalSceneProjection | None = None
    project_internals: tuple[ProjectInternalSceneProjection, ...] = ()

    def __post_init__(self) -> None:
        if self.schema != UNIFIED_HIERARCHICAL_SCENE_SCHEMA:
            raise ValueError("unexpected unified hierarchical scene schema")
        if self.contract != UNIFIED_HIERARCHICAL_SCENE_CONTRACT:
            raise ValueError("unexpected unified hierarchical scene contract")
        world_ids = {item.identity.project_id for item in self.world.projects}
        indexed = {item.project_id: item for item in self.project_internals}
        if len(indexed) != len(self.project_internals):
            raise ValueError("duplicate project internal projection identity")
        if not set(indexed).issubset(world_ids):
            raise ValueError("project internal projection is not present in world")
        if self.active_project_id and self.active_project_id not in world_ids:
            raise ValueError("active project is not present in world projection")
        if self.active_project_id and self.active_project_id not in indexed:
            raise ValueError("active project projection is required for an active project")
        expected = indexed.get(self.active_project_id) if self.active_project_id else None
        if self.active_project != expected:
            raise ValueError("active project compatibility view mismatch")

    def project_internal(self, project_id: str) -> ProjectInternalSceneProjection | None:
        target = str(project_id or "")
        return next((item for item in self.project_internals if item.project_id == target), None)


def derive_unified_module_owner_index(
    projection: UnifiedHierarchicalSceneProjection,
) -> dict[str, str]:
    """Derive the structural module -> project owner lookup from one hierarchy.

    This mapping is a disposable index over the immutable projection, not an
    independent Scene or navigation truth.  Conflicting module identities fail
    closed so camera geometry can never choose an arbitrary project owner.
    """

    owners: dict[str, str] = {}
    for internal in projection.project_internals:
        project_id = str(internal.project_id or "")
        for module in internal.modules:
            module_id = str(module.source_view.identity.module_id or "")
            if not module_id:
                raise ValueError("module projection identity is required")
            if str(module.project_id or "") != project_id:
                raise ValueError("module projection project owner mismatch")
            previous = owners.get(module_id)
            if previous is not None and previous != project_id:
                raise ValueError("module projection identity has multiple project owners")
            owners[module_id] = project_id
    return owners


def unified_hierarchical_scene_with_presentation_owner(
    projection: UnifiedHierarchicalSceneProjection,
    *,
    active_project_id: str,
    active_project: ProjectInternalSceneProjection | None,
    world: SpatialSceneProjection | None = None,
) -> UnifiedHierarchicalSceneProjection:
    """Atomically replace the compatibility owner and its indexed branch.

    The owner-indexed ``project_internals`` tuple is authoritative.  Any temporary
    presentation projection (for example a module-drag preview) must replace the
    matching branch at the same time as ``active_project_id`` and
    ``active_project``.  This preserves the dataclass invariant and prevents HUD or
    minimap-only projections from publishing a mixed old/new owner snapshot.
    """

    owner_id = str(active_project_id or "")
    if not owner_id:
        if active_project is not None:
            raise ValueError("presentation owner projection requires an owner identity")
        return replace(
            projection,
            world=projection.world if world is None else world,
            active_project_id="",
            active_project=None,
        )
    if active_project is None or active_project.project_id != owner_id:
        raise ValueError("presentation owner identity/projection mismatch")

    replaced_owner = False
    internals: list[ProjectInternalSceneProjection] = []
    for item in projection.project_internals:
        if item.project_id == owner_id:
            internals.append(active_project)
            replaced_owner = True
        else:
            internals.append(item)
    if not replaced_owner:
        raise ValueError("presentation owner is not present in owner-indexed hierarchy")

    return replace(
        projection,
        world=projection.world if world is None else world,
        active_project_id=owner_id,
        active_project=active_project,
        project_internals=tuple(internals),
    )


def build_unified_hierarchical_scene_projection(
    world: SpatialSceneProjection,
    *,
    navigation_revision: int,
    active_project_id: str = "",
    active_project: ProjectInternalSceneProjection | None = None,
    project_internals: tuple[ProjectInternalSceneProjection, ...] = (),
) -> UnifiedHierarchicalSceneProjection:
    active_id = str(active_project_id or "")
    internals = tuple(project_internals or ())
    if active_project is not None and all(
        item.project_id != active_project.project_id for item in internals
    ):
        internals = (*internals, active_project)
    indexed = {item.project_id: item for item in internals}
    active = indexed.get(active_id) if active_id else None
    adapted_world = world
    for internal in internals:
        adapted_world = spatial_scene_with_adaptive_project_organism(
            adapted_world, internal
        )
    revision_payload = "|".join(
        (
            str(adapted_world.layout_revision),
            str(max(0, int(navigation_revision))),
            active_id,
            *(f"{item.project_id}:{item.layout_revision}" for item in sorted(internals, key=lambda value: value.project_id)),
        )
    )
    revision = int(sha256(revision_payload.encode("utf-8")).hexdigest()[:8], 16)
    return UnifiedHierarchicalSceneProjection(
        schema=UNIFIED_HIERARCHICAL_SCENE_SCHEMA,
        contract=UNIFIED_HIERARCHICAL_SCENE_CONTRACT,
        revision=revision,
        navigation_revision=max(0, int(navigation_revision)),
        active_project_id=active_id,
        world=adapted_world,
        active_project=active,
        project_internals=tuple(sorted(internals, key=lambda value: value.project_id)),
    )


__all__ = [
    "SPATIAL_PROJECT_WORKBENCH_SCHEMA",
    "SPATIAL_PROJECT_WORKBENCH_CONTRACT",
    "SPATIAL_LAYOUT_ALGORITHM_VERSION",
    "SPATIAL_RELATION_SEMANTICS",
    "PROJECT_MEMBRANE_ALGORITHM_VERSION",
    "PROJECT_MEMBRANE_PADDING_X",
    "PROJECT_MEMBRANE_PADDING_Y",
    "SemanticZoomBand",
    "UnifiedSemanticZoomBand",
    "PresentationFocusAcquisitionSource",
    "PresentationFocusState",
    "SpatialPresentationRole",
    "SpatialDiagnosticPresentation",
    "SpatialDiagnosticDensity",
    "SpatialMaterializationCostClass",
    "SpatialSceneObjectCategory",
    "SpatialObjectAdmissionDecision",
    "UnifiedSemanticDisplayPolicy",
    "UnifiedSemanticContextSnapshot",
    "UNIFIED_SCENE_OBJECT_CENSUS",
    "unified_scene_object_census",
    "UNIFIED_L0_TO_L1_ENTER_ZOOM",
    "UNIFIED_L1_TO_L0_EXIT_ZOOM",
    "UNIFIED_L1_TO_L2_ENTER_ZOOM",
    "UNIFIED_L2_TO_L1_EXIT_ZOOM",
    "UNIFIED_L2_TO_L3_ENTER_ZOOM",
    "UNIFIED_L3_TO_L2_EXIT_ZOOM",
    "unified_semantic_zoom_band",
    "unified_semantic_display_policy",
    "expected_semantic_band_for_route",
    "build_unified_semantic_context_snapshot",
    "SpatialRelationKind",
    "SpatialRelationProjectionState",
    "SpatialEditingRelationProjection",
    "SpatialReferenceEndpointProjection",
    "SpatialEditingRelationDiagnosticProjection",
    "SpatialProjectNodeProjection",
    "SpatialSceneProjection",
    "SpatialViewportSnapshot",
    "SpatialInteractionSnapshot",
    "SpatialProjectStatusProjection",
    "SpatialStatusOverlaySnapshot",
    "SpatialProjectLayoutStore",
    "SpatialViewportStore",
    "SpatialInteractionStore",
    "build_spatial_scene_projection",
    "spatial_scene_with_adaptive_project_organism",
    "build_spatial_status_overlay",
    "semantic_zoom_band",
    "SPATIAL_PROJECT_INTERNALS_SCHEMA",
    "SPATIAL_PROJECT_INTERNALS_CONTRACT",
    "SPATIAL_INTERNAL_LAYOUT_ALGORITHM_VERSION",
    "ProjectInternalZoomBand",
    "SpatialModuleNodeProjection",
    "ProjectInternalSceneProjection",
    "SpatialModuleStatusProjection",
    "SpatialModuleStatusOverlaySnapshot",
    "SpatialInternalViewportSnapshot",
    "SpatialInternalViewportStore",
    "build_project_internal_scene_projection",
    "project_internal_scene_with_module_position",
    "build_spatial_module_status_overlay",
    "project_internal_zoom_band",
    "STRUCTURAL_VISUAL_PROJECTION_SCHEMA",
    "STRUCTURAL_VISUAL_PROJECTION_CONTRACT",
    "StructuralVisualEntityProjection",
    "StructuralVisualProjection",
    "build_structural_visual_projection",
    "UNIFIED_HIERARCHICAL_SCENE_SCHEMA",
    "UNIFIED_HIERARCHICAL_SCENE_CONTRACT",
    "UnifiedHierarchicalSceneProjection",
    "build_unified_hierarchical_scene_projection",

]
