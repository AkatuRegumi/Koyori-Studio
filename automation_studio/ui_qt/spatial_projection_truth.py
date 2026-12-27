from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping

from automation_studio.product_run_trace import ProductRunTraceEntry
from automation_studio.product_run_viewmodel import ProductRunViewModel
from automation_studio.product_runtime_topology import RuntimeTopologyNode

from .project_navigation import ModuleKind, ProjectSpaceViewModel, module_view_by_id

SPATIAL_PROJECTION_TRUTH_SCHEMA = "spatial_projection_truth_v0_1"
SPATIAL_PROJECTION_TRUTH_CONTRACT = (
    "authoritative_fact_availability_single_run_context_and_explicit_anchor_binding_v0_1"
)


class FactAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    NOT_AVAILABLE = "NOT_AVAILABLE"


@dataclass(frozen=True, slots=True)
class FactAvailabilityRecord:
    fact_id: str
    availability: FactAvailability
    authority: str
    rule: str


FACT_AVAILABILITY_MATRIX: Mapping[str, FactAvailabilityRecord] = MappingProxyType(
    {
        "run_lifecycle": FactAvailabilityRecord(
            "run_lifecycle", FactAvailability.AVAILABLE, "ProductRunViewModel",
            "Project the explicit lifecycle_state only.",
        ),
        "phase_subsystem_summary": FactAvailabilityRecord(
            "phase_subsystem_summary", FactAvailability.AVAILABLE, "ProductRunViewModel",
            "Project structured phase and subsystem summaries only.",
        ),
        "result_receipt": FactAvailabilityRecord(
            "result_receipt", FactAvailability.AVAILABLE, "Result / Receipt projection",
            "Preserve original result and receipt identities.",
        ),
        "bounded_trace_events": FactAvailabilityRecord(
            "bounded_trace_events", FactAvailability.AVAILABLE, "ProductRunTraceEntry",
            "Use structured trace fields and bounded revisions.",
        ),
        "current_runtime_topology": FactAvailabilityRecord(
            "current_runtime_topology", FactAvailability.AVAILABLE, "ProductRuntimeTopology",
            "Project the current topology snapshot for the selected run.",
        ),
        "topology_project_module_anchor": FactAvailabilityRecord(
            "topology_project_module_anchor", FactAvailability.PARTIAL,
            "RuntimeProjectionBinding",
            "Known structured identities bind deterministically; otherwise expose MICRO_NODE or UNMAPPED.",
        ),
        "active_goal_identity": FactAvailabilityRecord(
            "active_goal_identity", FactAvailability.PARTIAL, "ProductRunTraceEntry.goal_id",
            "Show only when a non-empty explicit goal_id exists.",
        ),
        "goal_priority": FactAvailabilityRecord(
            "goal_priority", FactAvailability.NOT_AVAILABLE, "No stable current field",
            "Do not parse detail, label or attributes.",
        ),
        "candidate_count": FactAvailabilityRecord(
            "candidate_count", FactAvailability.NOT_AVAILABLE, "No stable current field",
            "Do not infer from event frequency or text.",
        ),
        "arbitration_winner_reason": FactAvailabilityRecord(
            "arbitration_winner_reason", FactAvailability.NOT_AVAILABLE, "No stable current field",
            "Do not infer from event order or detail strings.",
        ),
        "controller_input_owner": FactAvailabilityRecord(
            "controller_input_owner", FactAvailability.PARTIAL,
            "ProductRuntimeTopology / ProductRunViewModel",
            "Project only explicit node identity and ownership summary fields.",
        ),
        "historical_topology_at_trace_cursor": FactAvailabilityRecord(
            "historical_topology_at_trace_cursor", FactAvailability.NOT_AVAILABLE,
            "No historical topology snapshot contract",
            "A trace cursor must not reconstruct a historical world.",
        ),
        "fault_origin": FactAvailabilityRecord(
            "fault_origin", FactAvailability.PARTIAL, "Explicit failure source identity",
            "Without an explicit source identity show INCOMPLETE rather than guess.",
        ),
        "blocked_downstream": FactAvailabilityRecord(
            "blocked_downstream", FactAvailability.PARTIAL, "Mapped Runtime Topology edges",
            "Traverse only explicit mapped topology.",
        ),
        "cleanup_released": FactAvailabilityRecord(
            "cleanup_released", FactAvailability.PARTIAL, "Explicit cleanup/ownership fact",
            "Control cleanup is not a failure fact.",
        ),
        "causal_chain": FactAvailabilityRecord(
            "causal_chain", FactAvailability.PARTIAL,
            "Explicit cause/parent/source identities",
            "Never infer causality from visual proximity or timestamp adjacency.",
        ),
    }
)


class RuntimePresentationSelectionMode(str, Enum):
    ACTIVE_LIVE_RUN = "ACTIVE_LIVE_RUN"
    USER_SELECTED_RUN = "USER_SELECTED_RUN"
    LATEST_TERMINAL_RUN = "LATEST_TERMINAL_RUN"


@dataclass(frozen=True, slots=True)
class RuntimePresentationContext:
    project_uid: str
    project_id: str
    run_id: str
    selection_mode: RuntimePresentationSelectionMode
    revision: int

    def __post_init__(self) -> None:
        if not self.project_id or not self.run_id:
            raise ValueError("runtime presentation context requires project_id and run_id")
        if self.revision < 0:
            raise ValueError("runtime presentation context revision must be non-negative")


class RuntimeProjectionBindingKind(str, Enum):
    PROJECT_ANCHOR = "PROJECT_ANCHOR"
    MODULE_ANCHOR = "MODULE_ANCHOR"
    RUNTIME_MICRO_NODE = "RUNTIME_MICRO_NODE"
    UNMAPPED = "UNMAPPED"


@dataclass(frozen=True, slots=True)
class RuntimeProjectionBinding:
    binding_id: str
    source_node_id: str
    source_kind: str
    source_identity: str
    binding_kind: RuntimeProjectionBindingKind
    project_id: str
    module_id: str = ""
    visual_entity_id: str = ""
    availability: FactAvailability = FactAvailability.PARTIAL
    diagnostic_code: str = ""

    def __post_init__(self) -> None:
        if not self.binding_id or not self.source_node_id or not self.source_kind:
            raise ValueError("runtime projection binding requires authoritative source identity")
        if self.binding_kind is RuntimeProjectionBindingKind.MODULE_ANCHOR and not self.module_id:
            raise ValueError("module anchor binding requires module_id")
        if self.binding_kind is RuntimeProjectionBindingKind.PROJECT_ANCHOR and not self.project_id:
            raise ValueError("project anchor binding requires project_id")
        if self.binding_kind in {
            RuntimeProjectionBindingKind.RUNTIME_MICRO_NODE,
            RuntimeProjectionBindingKind.UNMAPPED,
        } and not self.diagnostic_code:
            raise ValueError("micro/unmapped bindings require an observable diagnostic code")


@dataclass(frozen=True, slots=True)
class RuntimeProjectionDiagnostic:
    diagnostic_id: str
    code: str
    source_kind: str
    source_identity: str
    message: str
    availability: FactAvailability


@dataclass(frozen=True, slots=True)
class RuntimeProjectionBindingSnapshot:
    schema: str
    contract: str
    context: RuntimePresentationContext
    bindings: tuple[RuntimeProjectionBinding, ...]
    diagnostics: tuple[RuntimeProjectionDiagnostic, ...]

    def __post_init__(self) -> None:
        if self.schema != SPATIAL_PROJECTION_TRUTH_SCHEMA:
            raise ValueError("unexpected spatial projection truth schema")
        if self.contract != SPATIAL_PROJECTION_TRUTH_CONTRACT:
            raise ValueError("unexpected spatial projection truth contract")

    def binding_for_node(self, node_id: str) -> RuntimeProjectionBinding | None:
        return next((item for item in self.bindings if item.source_node_id == node_id), None)


_PROJECT_ANCHOR_NODE_KINDS = frozenset(
    {"product_service", "compiler", "runtime_plan", "product_host", "runner", "run_control"}
)
_OBSERVER_NODE_KINDS = frozenset(
    {
        "capture_source", "capture_backend", "frame_bus", "frame_lease",
        "observer_registry", "observer", "detection_bus", "evidence_resolver",
        "resolved_evidence", "scene_state", "scene_state_provider",
    }
)
_CONTROL_NODE_KINDS = frozenset(
    {"input_ownership", "controller_registry", "controller_supervisor"}
)
_KNOWN_MICRO_NODE_KINDS = frozenset(
    {
        "controller", "goal_dispatch", "model_resource", "input_service",
        "runtime_service", "perception_provider", "model_runtime",
    }
)
_EXACT_EXECUTOR_MODULE_KIND: Mapping[str, ModuleKind] = MappingProxyType(
    {"controller.move_to_task": ModuleKind.MOVEMENT}
)
_EXACT_CONTROLLER_MODULE_KIND: Mapping[str, ModuleKind] = MappingProxyType(
    {
        "move_to": ModuleKind.MOVEMENT,
        "move_to_task": ModuleKind.MOVEMENT,
        "movement": ModuleKind.MOVEMENT,
        "movement_controller": ModuleKind.MOVEMENT,
    }
)


def _module_id(project: ProjectSpaceViewModel, kind: ModuleKind) -> str:
    expected = f"{project.identity.project_id}:{kind.value}"
    module = module_view_by_id(project, expected)
    return module.identity.module_id if module is not None else ""


def _module_binding(
    project: ProjectSpaceViewModel,
    node: RuntimeTopologyNode,
    kind: ModuleKind,
) -> RuntimeProjectionBinding:
    module_id = _module_id(project, kind)
    if module_id:
        return RuntimeProjectionBinding(
            binding_id=f"binding:{node.node_id}",
            source_node_id=node.node_id,
            source_kind=node.kind,
            source_identity=str(node.identity or node.node_id),
            binding_kind=RuntimeProjectionBindingKind.MODULE_ANCHOR,
            project_id=project.identity.project_id,
            module_id=module_id,
            visual_entity_id=f"spatial:module:{module_id}",
            availability=FactAvailability.AVAILABLE,
        )
    return RuntimeProjectionBinding(
        binding_id=f"binding:{node.node_id}",
        source_node_id=node.node_id,
        source_kind=node.kind,
        source_identity=str(node.identity or node.node_id),
        binding_kind=RuntimeProjectionBindingKind.RUNTIME_MICRO_NODE,
        project_id=project.identity.project_id,
        visual_entity_id=f"spatial:runtime:{node.node_id}",
        availability=FactAvailability.PARTIAL,
        diagnostic_code="MODULE_ANCHOR_NOT_AVAILABLE",
    )


def topology_node_binding(
    project: ProjectSpaceViewModel,
    node: RuntimeTopologyNode,
) -> RuntimeProjectionBinding:
    """Map one formal topology node without consulting display strings.

    Only node.kind, node.identity and exact, named detail fields participate.
    label/detail/source_kind prose is deliberately outside this contract.
    """

    if node.kind in _PROJECT_ANCHOR_NODE_KINDS:
        return RuntimeProjectionBinding(
            binding_id=f"binding:{node.node_id}",
            source_node_id=node.node_id,
            source_kind=node.kind,
            source_identity=str(node.identity or node.node_id),
            binding_kind=RuntimeProjectionBindingKind.PROJECT_ANCHOR,
            project_id=project.identity.project_id,
            visual_entity_id=f"spatial:project:{project.identity.project_id}",
            availability=FactAvailability.AVAILABLE,
        )
    if node.kind in _OBSERVER_NODE_KINDS:
        return _module_binding(project, node, ModuleKind.OBSERVERS)
    if node.kind == "model_resource":
        return _module_binding(project, node, ModuleKind.MODEL_RESOURCES)
    if node.kind in _CONTROL_NODE_KINDS:
        return _module_binding(project, node, ModuleKind.CONTROL_CONFIG)
    if node.kind == "controller":
        controller_identity = str(node.identity or "").strip().lower()
        module_kind = _EXACT_CONTROLLER_MODULE_KIND.get(controller_identity)
        if module_kind is not None:
            return _module_binding(project, node, module_kind)
        return RuntimeProjectionBinding(
            binding_id=f"binding:{node.node_id}",
            source_node_id=node.node_id,
            source_kind=node.kind,
            source_identity=str(node.identity or node.node_id),
            binding_kind=RuntimeProjectionBindingKind.RUNTIME_MICRO_NODE,
            project_id=project.identity.project_id,
            visual_entity_id=f"spatial:runtime:{node.node_id}",
            availability=FactAvailability.PARTIAL,
            diagnostic_code="CONTROLLER_MODULE_ASSOCIATION_NOT_AVAILABLE",
        )
    if node.kind == "goal_dispatch":
        details = dict(node.details)
        executor_ref = str(details.get("executor_ref", "") or "").strip()
        module_kind = _EXACT_EXECUTOR_MODULE_KIND.get(executor_ref)
        if module_kind is not None:
            return _module_binding(project, node, module_kind)
        return RuntimeProjectionBinding(
            binding_id=f"binding:{node.node_id}",
            source_node_id=node.node_id,
            source_kind=node.kind,
            source_identity=str(node.identity or node.node_id),
            binding_kind=RuntimeProjectionBindingKind.RUNTIME_MICRO_NODE,
            project_id=project.identity.project_id,
            visual_entity_id=f"spatial:runtime:{node.node_id}",
            availability=FactAvailability.PARTIAL,
            diagnostic_code="GOAL_DISPATCH_MODULE_ASSOCIATION_NOT_AVAILABLE",
        )
    if node.kind in _KNOWN_MICRO_NODE_KINDS:
        return RuntimeProjectionBinding(
            binding_id=f"binding:{node.node_id}",
            source_node_id=node.node_id,
            source_kind=node.kind,
            source_identity=str(node.identity or node.node_id),
            binding_kind=RuntimeProjectionBindingKind.RUNTIME_MICRO_NODE,
            project_id=project.identity.project_id,
            visual_entity_id=f"spatial:runtime:{node.node_id}",
            availability=FactAvailability.PARTIAL,
            diagnostic_code="RUNTIME_MICRO_NODE_NO_EDITING_ANCHOR",
        )
    return RuntimeProjectionBinding(
        binding_id=f"binding:{node.node_id}",
        source_node_id=node.node_id,
        source_kind=node.kind,
        source_identity=str(node.identity or node.node_id),
        binding_kind=RuntimeProjectionBindingKind.UNMAPPED,
        project_id=project.identity.project_id,
        visual_entity_id=f"spatial:runtime:unmapped:{node.node_id}",
        availability=FactAvailability.NOT_AVAILABLE,
        diagnostic_code="RUNTIME_TOPOLOGY_NODE_UNMAPPED",
    )


def trace_entry_module_kind(entry: ProductRunTraceEntry) -> ModuleKind | None:
    executor_ref = str(entry.executor_ref or "").strip()
    if executor_ref in _EXACT_EXECUTOR_MODULE_KIND:
        return _EXACT_EXECUTOR_MODULE_KIND[executor_ref]
    controller_kind = str(entry.controller_kind or "").strip().lower()
    return _EXACT_CONTROLLER_MODULE_KIND.get(controller_kind)


def runtime_presentation_context(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    *,
    selection_mode: RuntimePresentationSelectionMode | None = None,
    revision: int | None = None,
) -> RuntimePresentationContext:
    run_id = str(view.run_id or "")
    trace_run_id = str(view.run_trace.run_id or "")
    topology_run_id = str(view.runtime_topology.run_id or "")
    if not run_id:
        raise ValueError("RUNTIME_PRESENTATION_CONTEXT_MISSING_RUN_ID")
    if trace_run_id != run_id or topology_run_id != run_id:
        raise ValueError(
            "NO_CROSS_RUN_VISUAL_MERGE: "
            f"view={run_id!r} trace={trace_run_id!r} topology={topology_run_id!r}"
        )
    mode = selection_mode or (
        RuntimePresentationSelectionMode.LATEST_TERMINAL_RUN
        if view.terminal
        else RuntimePresentationSelectionMode.ACTIVE_LIVE_RUN
    )
    return RuntimePresentationContext(
        project_uid=str(project.identity.project_uid or project.identity.project_id),
        project_id=project.identity.project_id,
        run_id=run_id,
        selection_mode=mode,
        revision=max(0, int(view.revision if revision is None else revision)),
    )


def build_runtime_projection_bindings(
    project: ProjectSpaceViewModel,
    view: ProductRunViewModel,
    *,
    context: RuntimePresentationContext | None = None,
) -> RuntimeProjectionBindingSnapshot:
    resolved_context = context or runtime_presentation_context(project, view)
    if resolved_context.project_id != project.identity.project_id:
        raise ValueError("runtime presentation context project mismatch")
    if resolved_context.run_id != view.run_id:
        raise ValueError("runtime presentation context run mismatch")
    rows: list[RuntimeProjectionBinding] = []
    trace_by_node_id: dict[str, ProductRunTraceEntry] = {}
    for entry in view.run_trace.entries:
        if entry.node_id:
            trace_by_node_id[entry.node_id] = entry
    for node in view.runtime_topology.nodes:
        binding = topology_node_binding(project, node)
        if (
            node.kind == "controller"
            and binding.binding_kind is RuntimeProjectionBindingKind.RUNTIME_MICRO_NODE
        ):
            entry = trace_by_node_id.get(str(node.identity or ""))
            module_kind = trace_entry_module_kind(entry) if entry is not None else None
            if module_kind is not None:
                binding = _module_binding(project, node, module_kind)
        rows.append(binding)
    bindings = tuple(
        sorted(rows, key=lambda item: (item.binding_kind.value, item.source_node_id))
    )
    diagnostics = tuple(
        RuntimeProjectionDiagnostic(
            diagnostic_id=f"diagnostic:{binding.source_node_id}",
            code=binding.diagnostic_code,
            source_kind=binding.source_kind,
            source_identity=binding.source_identity,
            message=(
                f"{binding.binding_kind.value}: {binding.source_kind} "
                f"{binding.source_identity} has no authoritative editing anchor"
            ),
            availability=binding.availability,
        )
        for binding in bindings
        if binding.diagnostic_code
    )
    return RuntimeProjectionBindingSnapshot(
        schema=SPATIAL_PROJECTION_TRUTH_SCHEMA,
        contract=SPATIAL_PROJECTION_TRUTH_CONTRACT,
        context=resolved_context,
        bindings=bindings,
        diagnostics=diagnostics,
    )


__all__ = [
    "SPATIAL_PROJECTION_TRUTH_SCHEMA",
    "SPATIAL_PROJECTION_TRUTH_CONTRACT",
    "FactAvailability",
    "FactAvailabilityRecord",
    "FACT_AVAILABILITY_MATRIX",
    "RuntimePresentationSelectionMode",
    "RuntimePresentationContext",
    "RuntimeProjectionBindingKind",
    "RuntimeProjectionBinding",
    "RuntimeProjectionDiagnostic",
    "RuntimeProjectionBindingSnapshot",
    "topology_node_binding",
    "trace_entry_module_kind",
    "runtime_presentation_context",
    "build_runtime_projection_bindings",
]
