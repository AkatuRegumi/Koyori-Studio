from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List

from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.specs import PortSpec
from automation_studio.nodes.execution_context import (
    NODE_EXECUTION_CONTEXT_UNSUPPORTED,
    NODE_EXECUTION_HOST_CAPABILITY_MISSING,
    assess_node_execution_context,
)
from automation_studio.nodes.param_validation import validate_param_value_diagnostics
from automation_studio.input_backend_registry import relative_mouse_params, valid_hotkey_hold
from automation_studio.nodes.port_compatibility import (
    existing_edge_role_diagnostic,
    ports_type_compatible,
)

from .models import BlueprintV2Project
from automation_studio.global_watcher_contract import validate_global_watcher_definitions
from automation_studio.subblueprint_contract import validate_subblueprint_contract
from automation_studio.model_resource_registry import validate_project_model_resource_bindings
from automation_studio.capture_source_registry import validate_project_capture_source_bindings
from automation_studio.formal_resource_authoring import validate_project_formal_resources
from automation_studio.behavior_profile import validate_project_behavior_profile_resources
from automation_studio.route_profile import validate_project_route_profile_resources
from automation_studio.decision_profile_stack import validate_project_decision_profile_stack_resources
from automation_studio.io_transport_resources import validate_project_io_transport_bindings
from automation_studio.scene_profile_resources import validate_project_scene_profile_resources
from automation_studio.project_module_authoring import validate_project_module_bindings
from automation_studio.project_editing_identity import validate_project_editing_identity_bindings
from automation_studio.project_spatial_layout import validate_project_spatial_layout_bindings
from automation_studio.canonical_blueprint_interface import validate_canonical_blueprint_interface
from automation_studio.canonical_subblueprint_instance import (
    validate_canonical_subblueprint_instances,
)
from automation_studio.project_capability_composition import (
    validate_project_capability_composition,
)
from automation_studio.intent_freshness_composition import validate_intent_freshness_composition
from automation_studio.typed_resource_composition import (
    validate_typed_resource_identity_uniqueness,
)


BLUEPRINT_VALIDATION_DIAGNOSTIC_SCHEMA = "blueprint_v2_validation_diagnostic_v1"


@dataclass(frozen=True, slots=True)
class BlueprintValidationDiagnostic:
    """Machine-readable diagnostic emitted by the canonical Blueprint v2 validator.

    Legacy ``errors`` / ``warnings`` strings remain authoritative-compatible for
    existing callers.  BA3 consumes this parallel structured surface so model
    repair does not need to reverse-parse validator prose.
    """

    code: str
    message: str
    phase: str = "validate"
    severity: str = "error"
    node_id: str = ""
    port_id: str = ""
    parameter: str = ""
    edge_id: str = ""
    execution_context: str = ""
    host_capability: str = ""

    def to_dict(self) -> dict[str, str]:
        data = {
            "schema": BLUEPRINT_VALIDATION_DIAGNOSTIC_SCHEMA,
            "code": self.code,
            "phase": self.phase,
            "severity": self.severity,
            "node": self.node_id,
            "port": self.port_id,
            "parameter": self.parameter,
            "edge_id": self.edge_id,
            "message": self.message,
        }
        if self.execution_context:
            data["execution_context"] = self.execution_context
        if self.host_capability:
            data["host_capability"] = self.host_capability
        return data


class BlueprintValidationError(ValueError):
    """ValueError-compatible aggregate that preserves typed validator diagnostics."""

    def __init__(
        self,
        diagnostics: Iterable[BlueprintValidationDiagnostic],
        *,
        fallback_errors: Iterable[str] = (),
    ) -> None:
        normalized = tuple(diagnostics)
        fallback = tuple(str(item) for item in fallback_errors if str(item))
        if not normalized and not fallback:
            raise ValueError("BlueprintValidationError requires at least one diagnostic or error")
        self.diagnostics = normalized
        self.errors = fallback
        rendered = (
            [f"{item.code}: {item.message}" for item in normalized]
            if normalized
            else list(fallback)
        )
        super().__init__(
            "Blueprint v2 validation failed:\n" + "\n".join(rendered)
        )

    @property
    def code(self) -> str:
        return (
            str(self.diagnostics[0].code)
            if self.diagnostics
            else "BLUEPRINT_VALIDATION_FAILED"
        )

    @property
    def detail(self) -> str:
        return str(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": BLUEPRINT_VALIDATION_DIAGNOSTIC_SCHEMA,
            "ok": False,
            "code": self.code,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "errors": list(self.errors),
        }


@dataclass
class ValidationResult:
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    diagnostics: List[BlueprintValidationDiagnostic] = field(default_factory=list)
    warning_diagnostics: List[BlueprintValidationDiagnostic] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def add_error(
        self,
        code: str,
        message: str,
        *,
        node_id: str = "",
        port_id: str = "",
        parameter: str = "",
        edge_id: str = "",
        execution_context: str = "",
        host_capability: str = "",
    ) -> None:
        rendered = str(message)
        self.errors.append(rendered)
        self.diagnostics.append(
            BlueprintValidationDiagnostic(
                code=str(code),
                message=rendered,
                severity="error",
                node_id=str(node_id or ""),
                port_id=str(port_id or ""),
                parameter=str(parameter or ""),
                edge_id=str(edge_id or ""),
                execution_context=str(execution_context or ""),
                host_capability=str(host_capability or ""),
            )
        )

    def add_warning(
        self,
        code: str,
        message: str,
        *,
        node_id: str = "",
        port_id: str = "",
        parameter: str = "",
        edge_id: str = "",
        execution_context: str = "",
        host_capability: str = "",
    ) -> None:
        rendered = str(message)
        self.warnings.append(rendered)
        self.warning_diagnostics.append(
            BlueprintValidationDiagnostic(
                code=str(code),
                message=rendered,
                severity="warning",
                node_id=str(node_id or ""),
                port_id=str(port_id or ""),
                parameter=str(parameter or ""),
                edge_id=str(edge_id or ""),
                execution_context=str(execution_context or ""),
                host_capability=str(host_capability or ""),
            )
        )

    def require_ok(self) -> None:
        if self.errors:
            raise BlueprintValidationError(
                self.diagnostics,
                fallback_errors=self.errors,
            )


def _find_input(spec, port_name: str) -> PortSpec | None:
    return next((p for p in spec.inputs if p.name == port_name), None)


def _find_output(spec, port_name: str) -> PortSpec | None:
    return next((p for p in spec.outputs if p.name == port_name), None)


def _expected_layer_for_edge(kind: str) -> str | None:
    if kind == "exec":
        return "exec"
    if kind == "resource":
        return "resource"
    if kind == "data":
        return "data"
    if kind == "event":
        return "event"
    return None


def validate_blueprint_v2(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None = None,
    require_entry_node: bool = True,
    execution_context: str | None = None,
    available_host_capabilities: Iterable[str] | None = None,
) -> ValidationResult:
    result = ValidationResult()
    node_ids: set[str] = set()

    if project.schema != "blueprint_v2":
        result.add_error("BLUEPRINT_SCHEMA_UNSUPPORTED", f"unsupported schema: {project.schema}")
    if project.settings.get("run_budget_mode", "finite") not in ("finite", "continuous"):
        result.add_error("BLUEPRINT_RUN_BUDGET_MODE_INVALID", "settings.run_budget_mode must be finite or continuous")
    if require_entry_node and not project.entry_node:
        result.add_error("BLUEPRINT_ENTRY_NODE_EMPTY", "project.entry_node is empty")

    specs_by_node = {}
    instance_ids: set[str] = set()
    for instance in project.subblueprint_instances:
        instance_id = str(instance.instance_id or "")
        if instance_id in instance_ids:
            # The canonical instance validator emits the stable detailed issue.
            continue
        instance_ids.add(instance_id)

    for node in project.nodes:
        if project.settings.get("run_budget_mode") == "continuous" and node.enabled and node.spec == "target.from_event_bus":
            result.add_error("BLUEPRINT_CONTINUOUS_UNBOUNDED_EVENT_LOOKUP",
                "target.from_event_bus requires the full legacy event history; use a current recognition or Watcher binding",
                node_id=node.id)
        if node.id in node_ids:
            result.add_error("BLUEPRINT_NODE_ID_DUPLICATE", f"duplicate node id: {node.id}", node_id=node.id)
        node_ids.add(node.id)
        if not registry.has(node.spec):
            result.add_error("BLUEPRINT_NODE_SPEC_UNKNOWN", f"node {node.id}: unknown spec {node.spec}", node_id=node.id)
            continue
        spec = registry.get(node.spec)
        specs_by_node[node.id] = spec

        if execution_context:
            assessment = assess_node_execution_context(
                spec,
                execution_context,
                available_host_capabilities=available_host_capabilities,
            )
            if assessment.admissible is False:
                if assessment.missing_host_capabilities:
                    missing = ",".join(assessment.missing_host_capabilities)
                    result.add_error(
                        NODE_EXECUTION_HOST_CAPABILITY_MISSING,
                        (
                            f"node {node.id}: spec {spec.spec_id} requires unavailable "
                            f"host capability/capabilities [{missing}] in execution "
                            f"context {assessment.context}"
                        ),
                        node_id=node.id,
                        execution_context=assessment.context,
                        host_capability=missing,
                    )
                else:
                    result.add_error(
                        NODE_EXECUTION_CONTEXT_UNSUPPORTED,
                        (
                            f"node {node.id}: spec {spec.spec_id} is unsupported in "
                            f"execution context {assessment.context}: "
                            f"{assessment.reason or NODE_EXECUTION_CONTEXT_UNSUPPORTED}"
                        ),
                        node_id=node.id,
                        execution_context=assessment.context,
                    )

        declared_params = {p.name: p for p in spec.params}
        for key in node.params.keys():
            if key not in declared_params:
                result.add_error("BLUEPRINT_NODE_PARAM_UNDECLARED", f"node {node.id}: param {key!r} not declared by {spec.spec_id}", node_id=node.id, parameter=key)
        for param in spec.params:
            if param.required and param.name not in node.params and param.default is None:
                result.add_error("BLUEPRINT_NODE_REQUIRED_PARAM_MISSING", f"node {node.id}: required param missing: {param.name}", node_id=node.id, parameter=param.name)
                continue
            if param.name in node.params:
                param_value = node.params[param.name]
            else:
                param_value = param.default
            for diagnostic in validate_param_value_diagnostics(param, param_value):
                result.add_error(
                    diagnostic.code,
                    f"node {node.id}: {diagnostic.format()}",
                    node_id=node.id,
                    parameter=diagnostic.parameter,
                )

        if spec.spec_id == "input.hotkey" and not valid_hotkey_hold(node.params.get("hold_ms", 0)):
            result.add_error("HOTKEY_HOLD_MS_INVALID", "hold_ms must be 0 or an integer from 20 to 2000",
                             node_id=node.id, parameter="hold_ms")
        if spec.spec_id == "input.mouse_move_relative":
            try:
                connected = any(edge.enabled and edge.kind == "data" and edge.dst_node == node.id
                                and edge.dst_port in {"dx", "dy"}
                                for edge in project.edges)
                relative_mouse_params(node.params, allow_zero=connected)
            except ValueError as exc:
                code, _, parameter = str(exc).partition(":")
                result.add_error(code, "relative motion needs bounded integer parameters and a nonzero delta",
                                 node_id=node.id, parameter=parameter or "dx")

    graph_object_ids = node_ids | instance_ids
    if project.entry_node and project.entry_node not in graph_object_ids:
        result.add_error("BLUEPRINT_ENTRY_NODE_UNKNOWN", f"entry_node does not exist: {project.entry_node}", node_id=project.entry_node)

    edge_ids: set[str] = set()
    for edge in project.edges:
        if edge.id in edge_ids:
            result.add_error("BLUEPRINT_EDGE_ID_DUPLICATE", f"duplicate edge id: {edge.id}", edge_id=edge.id)
        edge_ids.add(edge.id)

        if edge.src_node not in graph_object_ids:
            result.add_error("BLUEPRINT_EDGE_SRC_NODE_UNKNOWN", f"edge {edge.id}: src_node missing: {edge.src_node}", node_id=edge.src_node, edge_id=edge.id)
            continue
        if edge.dst_node not in graph_object_ids:
            result.add_error("BLUEPRINT_EDGE_DST_NODE_UNKNOWN", f"edge {edge.id}: dst_node missing: {edge.dst_node}", node_id=edge.dst_node, edge_id=edge.id)
            continue
        if edge.src_node in instance_ids or edge.dst_node in instance_ids:
            # Canonical instance ports are derived from the pinned child interface,
            # not from a static NodeSpec. The dedicated validator below owns this edge.
            continue
        if edge.src_node not in specs_by_node or edge.dst_node not in specs_by_node:
            continue

        src_spec = specs_by_node[edge.src_node]
        dst_spec = specs_by_node[edge.dst_node]
        src_port = _find_output(src_spec, edge.src_port)
        dst_port = _find_input(dst_spec, edge.dst_port)
        if src_port is None:
            result.add_error(
                "BLUEPRINT_EDGE_SRC_PORT_UNKNOWN",
                f"edge {edge.id}: src_port {edge.src_node}.{edge.src_port} not declared by {src_spec.spec_id}",
                node_id=edge.src_node,
                port_id=edge.src_port,
                edge_id=edge.id,
            )
            continue
        if dst_port is None:
            result.add_error(
                "BLUEPRINT_EDGE_DST_PORT_UNKNOWN",
                f"edge {edge.id}: dst_port {edge.dst_node}.{edge.dst_port} not declared by {dst_spec.spec_id}",
                node_id=edge.dst_node,
                port_id=edge.dst_port,
                edge_id=edge.id,
            )
            continue

        expected_layer = _expected_layer_for_edge(edge.kind)
        if expected_layer is None:
            result.add_error("BLUEPRINT_EDGE_KIND_UNSUPPORTED", f"edge {edge.id}: unsupported edge kind: {edge.kind}", edge_id=edge.id)
            continue
        if src_port.layer != expected_layer or dst_port.layer != expected_layer:
            result.add_error(
                "BLUEPRINT_EDGE_LAYER_MISMATCH",
                f"edge {edge.id}: {edge.kind} edge layer mismatch: "
                f"{edge.src_node}.{edge.src_port}({src_port.layer}) -> "
                f"{edge.dst_node}.{edge.dst_port}({dst_port.layer})",
                node_id=edge.dst_node,
                port_id=edge.dst_port,
                edge_id=edge.id,
            )
        for endpoint_label, endpoint_port in (("source", src_port), ("destination", dst_port)):
            diagnostic = existing_edge_role_diagnostic(endpoint_port)
            if diagnostic is None:
                continue
            code, message = diagnostic
            endpoint_node = edge.src_node if endpoint_label == "source" else edge.dst_node
            endpoint_name = edge.src_port if endpoint_label == "source" else edge.dst_port
            detail = (
                f"{code}: edge {edge.id}: {endpoint_label} port "
                f"{endpoint_node}.{endpoint_name} "
                f"role={endpoint_port.authoring_role}: {message}"
            )
            if code == "PORT_ROLE_DEPRECATED_EDGE":
                result.add_warning(
                    code, detail, node_id=endpoint_node, port_id=endpoint_name, edge_id=edge.id
                )
            else:
                result.add_error(
                    code, detail, node_id=endpoint_node, port_id=endpoint_name, edge_id=edge.id
                )
        if not ports_type_compatible(src_port, dst_port):
            result.add_error(
                "BLUEPRINT_EDGE_PORT_TYPE_MISMATCH",
                f"edge {edge.id}: port_type mismatch: "
                f"{edge.src_node}.{edge.src_port}({src_port.port_type}) -> "
                f"{edge.dst_node}.{edge.dst_port}({dst_port.port_type})",
                node_id=edge.dst_node,
                port_id=edge.dst_port,
                edge_id=edge.id,
            )

    for group in project.groups:
        for node_id in group.node_ids:
            if node_id not in graph_object_ids:
                result.add_error("BLUEPRINT_GROUP_NODE_UNKNOWN", f"group {group.id}: node_id missing: {node_id}", node_id=node_id)

    watcher_report = validate_global_watcher_definitions(project, registry)
    result.errors.extend(issue.format() for issue in watcher_report.errors)
    result.warnings.extend(issue.format() for issue in watcher_report.warnings)

    subblueprint_report = validate_subblueprint_contract(project)
    result.errors.extend(issue.format() for issue in subblueprint_report.errors)
    result.warnings.extend(issue.format() for issue in subblueprint_report.warnings)

    result.errors.extend(validate_project_formal_resources(project))
    result.errors.extend(validate_project_behavior_profile_resources(project))
    result.errors.extend(validate_project_route_profile_resources(project))
    result.errors.extend(validate_project_decision_profile_stack_resources(project))
    result.errors.extend(validate_project_model_resource_bindings(project))
    result.errors.extend(validate_project_capture_source_bindings(project))
    result.errors.extend(validate_project_io_transport_bindings(project, add_error=result.add_error))
    result.errors.extend(validate_project_scene_profile_resources(project))
    # Keep long-standing type-specific diagnostics first for compatibility, then
    # add the complete cross-type duplicate sweep as a final authoring guard.
    result.errors.extend(
        validate_typed_resource_identity_uniqueness(
            project.resources, context="Blueprint v2 resource set"
        )
    )
    result.errors.extend(validate_project_editing_identity_bindings(project))
    result.errors.extend(validate_project_module_bindings(project))
    result.errors.extend(validate_project_spatial_layout_bindings(project))

    canonical_interface_report = validate_canonical_blueprint_interface(project, registry)
    result.errors.extend(issue.format() for issue in canonical_interface_report.issues)

    canonical_instance_report = validate_canonical_subblueprint_instances(
        project, registry, source_path=source_path
    )
    result.errors.extend(issue.format() for issue in canonical_instance_report.issues)

    capability_report = validate_project_capability_composition(
        project, registry, source_path=source_path
    )
    result.errors.extend(issue.format() for issue in capability_report.issues)

    result.errors.extend(
        issue.format() for issue in validate_intent_freshness_composition(project, registry)
    )

    return result
