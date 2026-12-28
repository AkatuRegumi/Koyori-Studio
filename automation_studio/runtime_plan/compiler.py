from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable

from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.behavior_profile import (
    BEHAVIOR_PROFILE_RESOURCE_TYPE,
    BEHAVIOR_PROFILE_CONTRACT,
    resolve_behavior_profile_resource,
)
from automation_studio.route_profile import (
    ROUTE_PROFILE_RESOURCE_TYPE,
    ROUTE_PROFILE_CONTRACT,
    resolve_route_profile_resource,
)
from automation_studio.decision_profile_stack import (
    DECISION_PROFILE_STACK_RESOURCE_TYPE,
    DECISION_PROFILE_STACK_CONTRACT,
    SELECTION_MODE_ALL_MATCHING_STAR,
    resolve_decision_profile_stack_resource,
    compile_decision_profile_stack_bindings,
    compile_decision_profile_stack_star_subscriptions,
)
from automation_studio.canonical_hierarchical_compiler import (
    HierarchicalCompileError,
    flatten_canonical_subblueprint_composition,
)
from automation_studio.blueprint_v2.validator import (
    BlueprintValidationError,
    validate_blueprint_v2,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.global_watcher_scheduler import GLOBAL_WATCHER_HANDOFF_ACTION
from automation_studio.scene_entity_resources import compile_scene_entity_profiles
from automation_studio.nodes.task_flow import (
    DEFAULT_BEHAVIOR_EXECUTION_MODES,
    DEFAULT_HANDOFF_SPEC,
    DEFAULT_RETURN_SPEC,
    TASK_CAPABILITY_INVOCATION_SPEC_ID,
    TASK_GOAL_SPEC_ID,
    TASK_MODULE_REFERENCE_SPEC_ID,
    TIMED_DIRECTIONAL_BEHAVIOR,
    TIMED_DIRECTIONAL_BINDING_PARAM,
    WEIGHTED_ACTION_POOL_BEHAVIOR,
    WEIGHTED_ACTION_POOL_BINDING_PARAM,
    TASK_FLOW_CONTRACT,
    TASK_FLOW_SCHEMA,
    is_task_flow_spec,
    compile_task_goal_value,
    compile_task_module_reference_value,
)
from automation_studio.model_resource_registry import (
    MODEL_RESOURCE_TYPE,
    OBSERVER_PROFILE_RESOURCE_TYPE,
    ModelResourceRegistry,
    resolve_observer_profile_resource,
)
from automation_studio.capture_source_registry import (
    CAPTURE_SOURCE_RESOURCE_TYPE,
    EXECUTION_SCOPE_SOURCE_KINDS,
    WINDOW_BINDING_RESOURCE_TYPE,
    CaptureSourceContractError,
    CaptureSourceRegistry,
    resolve_execution_scope,
)
from automation_studio.io_transport_resources import (
    CaptureProviderRegistry,
    OutputTransportResource,
    bound_project_resource,
    project_resource_by_id,
    resolve_capture_transport_for_node,
    resolve_output_transport_for_node,
)
from automation_studio.scene_profile_resources import (
    EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE,
    EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE,
    TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE,
    SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
    SCENE_PROFILE_RESOURCE_TYPES,
    resolve_scene_profile_resource,
)
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_CALL_BINDING_CONTRACT,
    SUBBLUEPRINT_CALL_RUNTIME_ENABLED,
    SUBBLUEPRINT_CALL_SPEC,
)
from automation_studio.project_capability_composition import (
    PROJECT_CAPABILITY_COMPOSITION_CONTRACT,
    DataContractRegistry,
    validate_project_capability_composition,
)
from automation_studio.capability_service_registry import (
    CAPABILITY_SERVICE_REGISTRY_CONTRACT,
    capability_service_binding_id,
    capability_service_contract_hash,
    capability_service_id,
)
from automation_studio.weighted_action_pool import (
    POOL_TYPE,
    RESET_SPEC,
    SELECT_SPEC,
    compile_pool_controls,
    parse_actions,
    pool_requires_control,
)
from automation_studio.minimap_grid_navigation import (
    MINIMAP_GRID_RESOURCE_TYPE,
    MINIMAP_RESET_SPEC,
    MINIMAP_ROUTE_SPEC,
    parse_minimap_grid_profile,
)

from .models import (
    RUNTIME_PLAN_VERSION,
    RUNTIME_PLAN_SUBBLUEPRINT_CALL_PLAN_VERSION,
    RuntimeEdge,
    RuntimeInputBinding,
    RuntimeNode,
    RuntimePlan,
    RuntimeResource,
    RuntimeWatcher,
    RuntimeCapabilityDefinition,
    RuntimeCapabilityInvocationInputs,
    RuntimeCapabilityServiceDescriptor,
    RuntimeCapabilityServiceBinding,
)
from automation_studio.subblueprint_runtime_call_plan import (
    SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT,
    SUBBLUEPRINT_RUNTIME_CALL_PLAN_EXECUTION_ENABLED,
    build_runtime_subblueprint_call_plans,
)
from .diagnostics import (
    GENERIC_EVENT_EDGE_RUNTIME_SEMANTICS_NOT_AVAILABLE,
    RuntimePlanCompileDiagnostic,
    RuntimePlanCompileError,
)


def _qualify_instance_runtime_id(instance_path: str, local_id: str) -> str:
    prefix = str(instance_path or "").strip("/")
    local = str(local_id or "")
    return f"{prefix}/{local}" if prefix else local


def _apply_project_capability_contract(
    plan: RuntimePlan,
    project: BlueprintV2Project,
    capability_report,
    *,
    composition=None,
) -> None:
    registry = DataContractRegistry.default()
    for export in project.project_capability_exports:
        interface = project.blueprint_interface
        if interface is None or not export.enabled:
            continue
        for port in interface.ports:
            registry.for_port(port)

    definitions: list[RuntimeCapabilityDefinition] = []
    invocation_inputs: list[RuntimeCapabilityInvocationInputs] = []
    service_descriptors: dict[str, RuntimeCapabilityServiceDescriptor] = {}
    service_bindings: list[RuntimeCapabilityServiceBinding] = []
    if composition is not None:
        original_edges = list(project.edges)
        for import_id, resolved_import in sorted(capability_report.resolved_imports.items()):
            import_record = resolved_import.import_record
            export_record = resolved_import.export_record
            resolved_instance = resolved_import.resolved_instance
            interface = resolved_instance.interface
            instance_path = str(import_record.instance_id or "")
            bindings = {
                str(item.interface_port_id): item
                for item in interface.bindings
                if str(item.interface_port_id)
            }
            exec_inputs = [
                port for port in interface.ports
                if port.direction == "input" and port.edge_kind == "exec"
            ]
            entry_runtime_node_id = ""
            if len(exec_inputs) == 1 and exec_inputs[0].interface_port_id in bindings:
                entry_runtime_node_id = _qualify_instance_runtime_id(
                    instance_path,
                    bindings[exec_inputs[0].interface_port_id].internal_node_id,
                )
            exit_runtime_node_ids: dict[str, str] = {}
            input_port_bindings: dict[str, dict[str, Any]] = {}
            output_port_bindings: dict[str, dict[str, Any]] = {}
            for port in interface.ports:
                port_id = str(port.interface_port_id)
                binding = bindings.get(port_id)
                if binding is None:
                    continue
                runtime_binding = {
                    "interface_port_id": port_id,
                    "edge_kind": str(port.edge_kind),
                    "port_type": str(port.port_type),
                    "contract_id": str(export_record.port_contracts.get(port_id, "")),
                    "runtime_node_id": _qualify_instance_runtime_id(
                        instance_path, binding.internal_node_id
                    ),
                    "runtime_port_id": str(binding.internal_port_id),
                }
                if port.direction == "input":
                    input_port_bindings[port_id] = runtime_binding
                else:
                    output_port_bindings[port_id] = runtime_binding
                if port.direction == "output" and port.edge_kind == "exec":
                    exit_runtime_node_ids[port_id] = runtime_binding["runtime_node_id"]
            provenance = dict(composition.instance_map.get(instance_path, {}) or {})
            definitions.append(
                RuntimeCapabilityDefinition(
                    capability_id=str(export_record.capability_id),
                    import_id=str(import_id),
                    instance_path=instance_path,
                    definition_document_id=str(interface.definition_document_id),
                    interface_id=str(interface.interface_id),
                    interface_revision_or_hash=str(interface.revision_or_hash),
                    capability_revision_or_hash=str(
                        export_record.capability_revision_or_hash
                    ),
                    lifecycle_model=str(export_record.lifecycle_model),
                    entry_runtime_node_id=entry_runtime_node_id,
                    exit_runtime_node_ids=exit_runtime_node_ids,
                    port_contracts=dict(export_record.port_contracts),
                    input_port_bindings=input_port_bindings,
                    output_port_bindings=output_port_bindings,
                    invocation_timeout_ms=int(import_record.invocation_timeout_ms),
                    cancel_propagation=bool(import_record.cancel_propagation),
                    local_state_policy=str(import_record.local_state_policy),
                    result_policy=str(import_record.result_policy),
                    cleanup_policy=str(import_record.cleanup_policy),
                    provenance={str(k): str(v) for k, v in provenance.items()},
                )
            )
            service_contract_hash = capability_service_contract_hash(
                capability_id=str(export_record.capability_id),
                capability_revision_or_hash=str(
                    export_record.capability_revision_or_hash
                ),
                interface_id=str(interface.interface_id),
                interface_revision_or_hash=str(interface.revision_or_hash),
                lifecycle_model=str(export_record.lifecycle_model),
                port_contracts=dict(export_record.port_contracts),
            )
            service_id = capability_service_id(service_contract_hash)
            descriptor = RuntimeCapabilityServiceDescriptor(
                service_id=service_id,
                capability_id=str(export_record.capability_id),
                capability_revision_or_hash=str(
                    export_record.capability_revision_or_hash
                ),
                interface_id=str(interface.interface_id),
                interface_revision_or_hash=str(interface.revision_or_hash),
                lifecycle_model=str(export_record.lifecycle_model),
                service_contract_hash=service_contract_hash,
                port_contracts=dict(export_record.port_contracts),
                side_effect_policy=str(
                    dict(export_record.metadata or {}).get(
                        "side_effect_policy", "OBSERVE"
                    )
                ),
            )
            existing_service = service_descriptors.get(service_id)
            if existing_service is not None and existing_service.to_dict() != descriptor.to_dict():
                raise RuntimePlanCompileError(
                    [
                        RuntimePlanCompileDiagnostic(
                            code="CAPABILITY_SERVICE_DESCRIPTOR_COLLISION",
                            message=(
                                f"service_id={service_id} resolves to mismatched "
                                "capability contracts"
                            ),
                        )
                    ]
                )
            service_descriptors[service_id] = descriptor
            service_bindings.append(
                RuntimeCapabilityServiceBinding(
                    binding_id=capability_service_binding_id(
                        str(import_id), instance_path
                    ),
                    service_id=service_id,
                    service_contract_hash=service_contract_hash,
                    import_id=str(import_id),
                    instance_path=instance_path,
                    definition_document_id=str(interface.definition_document_id),
                    invocation_timeout_ms=int(import_record.invocation_timeout_ms),
                    provenance={str(k): str(v) for k, v in provenance.items()},
                )
            )

            rows: list[dict[str, Any]] = []
            incoming_by_port = {
                str(edge.dst_port): edge
                for edge in original_edges
                if edge.enabled and edge.dst_node == import_record.instance_id
            }
            instance = resolved_instance.instance
            for port in interface.ports:
                if port.direction != "input":
                    continue
                port_id = str(port.interface_port_id)
                edge = incoming_by_port.get(port_id)
                row: dict[str, Any] = {
                    "interface_port_id": port_id,
                    "edge_kind": str(port.edge_kind),
                    "port_type": str(port.port_type),
                    "contract_id": str(export_record.port_contracts.get(port_id, "")),
                    "required": bool(port.required),
                    "multiple": bool(port.multiple),
                    "source_kind": "unbound",
                    "source_edge_id": "",
                    "runtime_source_node_id": "",
                    "runtime_source_port_id": "",
                    "runtime_target_node_id": "",
                    "runtime_target_port_id": "",
                }
                if edge is not None:
                    edge_runtime = dict(composition.edge_source_map.get(str(edge.id), {}) or {})
                    row.update(
                        {
                            "source_kind": "blueprint_edge",
                            "source_edge_id": str(edge.id),
                            "runtime_source_node_id": str(
                                edge_runtime.get("runtime_src_node_id", "")
                            ),
                            "runtime_source_port_id": str(
                                edge_runtime.get("runtime_src_port_id", "")
                            ),
                            "runtime_target_node_id": str(
                                edge_runtime.get("runtime_dst_node_id", "")
                            ),
                            "runtime_target_port_id": str(
                                edge_runtime.get("runtime_dst_port_id", "")
                            ),
                        }
                    )
                elif port.edge_kind == "data" and port_id in instance.parameter_overrides:
                    row["source_kind"] = "parameter_override"
                    row["bound_value"] = instance.parameter_overrides.get(port_id)
                elif port.edge_kind == "resource" and port_id in instance.resource_overrides:
                    row["source_kind"] = "resource_override"
                    row["bound_value"] = instance.resource_overrides.get(port_id)
                elif port.edge_kind == "data" and port.default is not None:
                    row["source_kind"] = "interface_default"
                    row["bound_value"] = port.default
                rows.append(row)
            invocation_inputs.append(
                RuntimeCapabilityInvocationInputs(
                    import_id=str(import_id),
                    capability_id=str(export_record.capability_id),
                    instance_path=instance_path,
                    inputs=rows,
                )
            )
            for port in interface.ports:
                registry.for_port(port)

    plan.capability_definitions = definitions
    plan.capability_invocation_inputs = invocation_inputs
    plan.capability_services = [
        service_descriptors[key] for key in sorted(service_descriptors)
    ]
    plan.capability_service_bindings = sorted(
        service_bindings, key=lambda item: (item.import_id, item.binding_id)
    )
    plan.meta.update(
        {
            "project_capability_composition_contract": PROJECT_CAPABILITY_COMPOSITION_CONTRACT,
            "project_capability_standard_compiler_owned": True,
            "project_capability_unique_runner": True,
            "project_capability_second_runner": False,
            "project_capability_qt_orchestration": False,
            "project_capability_export_count": len(
                [item for item in project.project_capability_exports if item.enabled]
            ),
            "project_capability_import_count": len(definitions),
            "project_capability_data_contract_registry": registry.snapshot(),
            "project_capability_runtime_definition_count": len(definitions),
            "project_capability_invocation_input_count": len(invocation_inputs),
            "project_capability_static_inline_only": True,
            "capability_invocation_frame_runtime_enabled": bool(definitions),
            "capability_invocation_lifecycle_contract": (
                "runner_managed_static_inline_capability_invocation_frame_typed_terminal_"
                "result_receipt_parent_cancel_deadline_local_state_cleanup_v0_1"
            ),
            "capability_service_registry_contract": CAPABILITY_SERVICE_REGISTRY_CONTRACT,
            "capability_service_registry_host_owned": True,
            "capability_service_registry_dispatch_enabled": False,
            "capability_service_registry_second_dispatcher": False,
            "capability_service_descriptor_count": len(service_descriptors),
            "capability_service_binding_count": len(service_bindings),
        }
    )


def _resource_type_from_spec_output(spec) -> tuple[str, str]:
    for port in spec.outputs:
        if port.layer == "resource":
            return port.name, port.port_type
    return "", "unknown"


def _node_exposes_resource_input(spec: Any, port_name: str) -> bool:
    return any(
        port.layer == "resource" and port.direction == "input" and port.name == port_name
        for port in spec.inputs
    )


def _generic_event_edge_diagnostics(
    project: BlueprintV2Project,
) -> tuple[RuntimePlanCompileDiagnostic, ...]:
    """Reject generic event edges until the unique Runner owns their semantics."""

    return tuple(
        RuntimePlanCompileDiagnostic(
            code=GENERIC_EVENT_EDGE_RUNTIME_SEMANTICS_NOT_AVAILABLE,
            phase="edge_lowering",
            message=(
                "generic Blueprint v2 event edges have no canonical RuntimePlan/Runner "
                "execution semantics; the edge is rejected instead of being discarded"
            ),
            edge_id=edge.id,
            edge_kind=edge.kind,
            src_node=edge.src_node,
            src_port=edge.src_port,
            dst_node=edge.dst_node,
            dst_port=edge.dst_port,
        )
        for edge in project.edges
        if edge.kind == "event"
    )



def _normalized_provenance(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(key): str(item) for key, item in value.items() if item is not None}


def _provenance_for_diagnostic(composition, diagnostic: RuntimePlanCompileDiagnostic) -> dict[str, str]:
    edge_map = composition.edge_source_map
    source_map = composition.source_map
    value = edge_map.get(str(diagnostic.edge_id or ""), {})
    if not value:
        value = source_map.get(str(diagnostic.src_node or ""), {})
    if not value:
        value = source_map.get(str(diagnostic.dst_node or ""), {})
    return _normalized_provenance(value)


def _hierarchical_validation_error_to_runtime_plan(
    error: BlueprintValidationError,
    composition,
) -> RuntimePlanCompileError:
    diagnostics: list[RuntimePlanCompileDiagnostic] = []
    for item in error.diagnostics:
        provenance = _normalized_provenance(
            composition.source_map.get(str(item.node_id or ""), {})
        )
        diagnostics.append(
            RuntimePlanCompileDiagnostic(
                code=str(item.code or "BLUEPRINT_VALIDATION_FAILED"),
                phase="hierarchical_validation",
                severity=str(item.severity or "error"),
                message=str(item.message or ""),
                src_node=str(item.node_id or ""),
                src_port=str(item.port_id or ""),
                edge_id=str(item.edge_id or ""),
                root_document_id=provenance.get("root_document_id", ""),
                instance_path=provenance.get("instance_path", ""),
                definition_document_id=provenance.get("definition_document_id", ""),
                source_node_id=provenance.get("source_node_id", ""),
                source_port_id=(
                    provenance.get("source_port_id", "")
                    or str(item.port_id or "")
                ),
                source_edge_id=(
                    provenance.get("source_edge_id", "")
                    or str(item.edge_id or "")
                ),
                execution_context=str(
                    getattr(item, "execution_context", "") or ""
                ),
                host_capability=str(
                    getattr(item, "host_capability", "") or ""
                ),
            )
        )
    if not diagnostics:
        diagnostics.append(
            RuntimePlanCompileDiagnostic(
                code=str(getattr(error, "code", "") or "BLUEPRINT_VALIDATION_FAILED"),
                phase="hierarchical_validation",
                message=str(error),
            )
        )
    return RuntimePlanCompileError(diagnostics)


def _enrich_hierarchical_compile_error(
    error: RuntimePlanCompileError, composition
) -> RuntimePlanCompileError:
    diagnostics: list[RuntimePlanCompileDiagnostic] = []
    for item in error.diagnostics:
        provenance = _provenance_for_diagnostic(composition, item)
        diagnostics.append(
            replace(
                item,
                root_document_id=provenance.get("root_document_id", ""),
                instance_path=provenance.get("instance_path", ""),
                definition_document_id=provenance.get("definition_document_id", ""),
                source_node_id=provenance.get("source_node_id", ""),
                source_port_id=provenance.get("source_port_id", ""),
                source_edge_id=provenance.get("source_edge_id", ""),
            )
        )
    return RuntimePlanCompileError(diagnostics)


def _apply_hierarchical_provenance(plan: RuntimePlan, composition) -> None:
    for node in plan.nodes:
        node.provenance = _normalized_provenance(
            composition.source_map.get(node.id, {})
        )
    for edge in plan.edges:
        edge.provenance = _normalized_provenance(
            composition.edge_source_map.get(edge.id, {})
        )
        if edge.provenance:
            # Saved source endpoints stay intact; runtime endpoints must describe
            # the actual contracted edge after compile-time gateway elimination.
            edge.provenance.update(runtime_src_node_id=edge.src_node,
                                   runtime_src_port_id=edge.src_port,
                                   runtime_dst_node_id=edge.dst_node,
                                   runtime_dst_port_id=edge.dst_port)
            composition.edge_source_map[edge.id] = dict(edge.provenance)
    for node in plan.nodes:
        for value in node.input_bindings.values():
            bindings = value if isinstance(value, list) else [value]
            for binding in bindings:
                if not isinstance(binding, RuntimeInputBinding):
                    continue
                provenance = composition.edge_source_map.get(binding.edge_id, {})
                if not provenance and binding.edge_id.startswith(
                    f"{node.provenance.get('instance_path', '')}/@override_edge/"
                ):
                    provenance = {
                        **node.provenance,
                        "source_port_id": str(binding.port or ""),
                        "source_edge_id": str(binding.edge_id or ""),
                    }
                binding.provenance = _normalized_provenance(provenance)
    for resource in plan.resources:
        provenance = composition.resource_source_map.get(resource.id, {})
        if not provenance and resource.source_node:
            provenance = composition.source_map.get(resource.source_node, {})
        if not provenance and "/@override/" in resource.id:
            node_id = str(resource.source_node or "")
            provenance = {
                **composition.source_map.get(node_id, {}),
                "source_port_id": str(resource.source_port or ""),
            }
        resource.provenance = _normalized_provenance(provenance)
    for watcher in plan.watchers:
        watcher.provenance = _normalized_provenance(
            composition.watcher_source_map.get(watcher.id, {})
        )


def _apply_hierarchical_overrides(plan: RuntimePlan, composition) -> None:
    runtime_nodes = plan.node_map()
    runtime_resources = plan.resource_map()
    for instruction in composition.overrides:
        node = runtime_nodes.get(instruction.flat_node_id)
        if node is None:
            raise RuntimePlanCompileError((
                RuntimePlanCompileDiagnostic(
                    code="CANONICAL_HIERARCHICAL_OVERRIDE_TARGET_MISSING",
                    phase="hierarchical_override_lowering",
                    message="flattened override target is absent from RuntimePlan",
                    dst_node=instruction.flat_node_id,
                    dst_port=instruction.internal_port_id,
                ),
            ))
        if instruction.edge_kind == "data":
            node.params[instruction.internal_port_id] = instruction.value
            continue
        if instruction.edge_kind != "resource":
            continue

        value = instruction.value
        resource_id = ""
        local_ids = set(instruction.local_resource_ids)
        canonical_local_map = dict(getattr(instruction, "local_resource_map", ()) or ())
        candidate = ""
        if isinstance(value, str):
            candidate = value
        elif isinstance(value, dict):
            candidate = str(value.get("resource_id", "") or "")
        if candidate and candidate in canonical_local_map:
            resource_id = str(canonical_local_map[candidate])
        elif candidate and candidate in local_ids:
            resource_id = (
                f"{instruction.resource_prefix}/{candidate}"
                if instruction.resource_prefix
                else candidate
            )
        else:
            resource_id = (
                f"{instruction.instance_path}/@override/{instruction.internal_port_id}"
            )
            if resource_id not in runtime_resources:
                resource_value = dict(value) if isinstance(value, dict) else {"value": value}
                resource = RuntimeResource(
                    id=resource_id,
                    resource_type=instruction.port_type,
                    value=resource_value,
                    source="canonical_subblueprint_instance_resource_override",
                    source_node=instruction.flat_node_id,
                    source_port=instruction.internal_port_id,
                )
                plan.resources.append(resource)
                runtime_resources[resource_id] = resource
        if resource_id not in runtime_resources:
            raise RuntimePlanCompileError((
                RuntimePlanCompileDiagnostic(
                    code="CANONICAL_HIERARCHICAL_RESOURCE_OVERRIDE_MISSING",
                    phase="hierarchical_override_lowering",
                    message=f"resource override references unavailable resource {resource_id!r}",
                    dst_node=instruction.flat_node_id,
                    dst_port=instruction.internal_port_id,
                ),
            ))
        node.input_bindings[instruction.internal_port_id] = RuntimeInputBinding(
            port=instruction.internal_port_id,
            source_node=resource_id,
            source_port="value",
            source_type=instruction.port_type,
            resource_id=resource_id,
            edge_id=f"{instruction.instance_path}/@override_edge/{instruction.internal_port_id}",
        )


def _validate_bound_action_policy(plan: RuntimePlan) -> None:
    from automation_studio.game_control_profile import GameControlProfile, semantic_pulse_binding_actions
    from automation_studio.supervised_desktop_io import BROAD_DESKTOP_RUNTIME_OP_TO_ACTION

    resources = plan.resource_map()
    diagnostics = []
    for node in plan.nodes:
        if not node.enabled:
            continue
        fixed = (node.spec == "controller.bounded_verified_action_task"
                 and str(node.params.get("semantic_action_mode") or "fixed").lower() == "fixed")
        continuous = node.spec == "controller.continuous_move_to_task"
        arrival_action = str(node.params.get("on_arrival_semantic_action") or "").strip() if continuous else ""
        for port in ("input_execution_policy", "supervised_desktop_io_policy"):
            edge = node.input_bindings.get(port)
            policy = resources.get(getattr(edge, "resource_id", ""))
            if not policy or policy.resource_type != port:
                continue
            allowed = policy.value.get("allowed_actions")
            if not isinstance(allowed, (list, tuple)) or not all(isinstance(action, str) for action in allowed):
                continue
            normalized = {action.strip() for action in allowed}
            required = set()
            if port == "input_execution_policy" and fixed:
                normalized = {action.lower() for action in normalized}
                required.add(str(node.params["semantic_action"]).strip().lower())
            elif port == "supervised_desktop_io_policy":
                if node.params.get(TIMED_DIRECTIONAL_BINDING_PARAM) or node.params.get(WEIGHTED_ACTION_POOL_BINDING_PARAM):
                    required.update(("key_down", "key_up"))
                elif node.op in BROAD_DESKTOP_RUNTIME_OP_TO_ACTION:
                    required.add(BROAD_DESKTOP_RUNTIME_OP_TO_ACTION[node.op])
                elif continuous and node.params.get("hold_mode") == "continuous_differential":
                    required.update(("key_down", "key_up"))
                if fixed or arrival_action:
                    binding = node.input_bindings.get("game_control_profile")
                    resource = resources.get(getattr(binding, "resource_id", ""))
                    if resource is not None and resource.resource_type == "game_control_profile":
                        try:
                            control = GameControlProfile.from_dict(resource.value).resolve(
                                arrival_action or node.params["semantic_action"])
                        except ValueError as exc:
                            diagnostics.append(RuntimePlanCompileDiagnostic(code="INPUT_POLICY_SEMANTIC_BINDING_INVALID",
                                phase="resource_binding", message=str(exc), dst_node=node.id,
                                dst_port="game_control_profile", edge_id=binding.edge_id))
                            continue
                        required.update(semantic_pulse_binding_actions(control))
                        if arrival_action and control.device_type == "mouse" and not node.input_bindings.get("action_target"):
                            diagnostics.append(RuntimePlanCompileDiagnostic(code="CONTINUOUS_MOVE_TO_ARRIVAL_MOUSE_TARGET_REQUIRED",
                                phase="resource_binding", message="Mouse arrival actions require a bound ActionTarget.",
                                dst_node=node.id, dst_port="action_target"))
            missing = sorted(required - normalized)
            if missing:
                diagnostics.append(RuntimePlanCompileDiagnostic(code="INPUT_POLICY_REQUIRED_ACTION_MISSING",
                    phase="resource_binding", message=f"{policy.id!r} does not allow {', '.join(missing)}",
                    dst_node=node.id, dst_port=port, edge_id=edge.edge_id))
    if diagnostics:
        raise RuntimePlanCompileError(diagnostics)


def _validate_bound_fixed_semantic_actions(plan: RuntimePlan) -> None:
    """Reject declared-profile action typos in the canonical compile result.

    The same compiled RuntimePlan is used for flat and statically flattened
    canonical SubBlueprints. Admitted requests are dynamic and retain their
    existing runtime and Final Admission validation.
    """
    from automation_studio.game_control_profile import (
        GAME_CONTROL_PROFILE_RESOURCE_TYPE,
        GameControlProfile,
    )

    resources = plan.resource_map()
    diagnostics: list[RuntimePlanCompileDiagnostic] = []
    for node in plan.nodes:
        if (not node.enabled or node.spec != "controller.bounded_verified_action_task"
                or str(node.params.get("semantic_action_mode", "fixed") or "fixed").lower() != "fixed"):
            continue
        binding = node.input_bindings.get("game_control_profile")
        if not isinstance(binding, RuntimeInputBinding):
            continue  # Missing/incorrect resources retain their existing formal checks.
        resource = resources.get(binding.resource_id)
        if resource is None or resource.resource_type != GAME_CONTROL_PROFILE_RESOURCE_TYPE:
            continue
        try:
            profile = GameControlProfile.from_dict(resource.value)
            action_name = str(node.params.get("semantic_action", "") or "").strip()
            bound = profile.has_action(action_name)
        except (ValueError, TypeError) as exc:
            raise RuntimePlanCompileError((
                RuntimePlanCompileDiagnostic(
                    code="BOUNDED_VERIFIED_ACTION_GAME_CONTROL_PROFILE_INVALID",
                    phase="resource_binding",
                    message=str(exc),
                    dst_node=node.id,
                    dst_port="game_control_profile",
                    edge_id=binding.edge_id,
                ),
            )) from exc
        if not bound:
            diagnostics.append(RuntimePlanCompileDiagnostic(
                code="BOUNDED_VERIFIED_ACTION_GAME_CONTROL_PROFILE_MISSING_ACTIONS",
                phase="resource_binding",
                message=f"{action_name!r} is not declared in the bound GameControlProfile",
                dst_node=node.id,
                dst_port="game_control_profile",
                edge_id=binding.edge_id,
            ))
        elif profile.resolve(action_name).device_type == "mouse" and not (
            node.input_bindings.get("action_target") and node.input_bindings.get("supervised_desktop_io_policy")
        ):
            diagnostics.append(RuntimePlanCompileDiagnostic(
                code="SEMANTIC_MOUSE_ACTION_TARGET_AND_SUPERVISED_POLICY_REQUIRED",
                phase="resource_binding",
                message="鼠标语义动作需要连接 ActionTarget 与受监督桌面输入策略。",
                dst_node=node.id,
                dst_port="action_target",
            ))
    if diagnostics:
        raise RuntimePlanCompileError(diagnostics)


def _bind_weighted_action_pools(plan: RuntimePlan) -> None:
    from automation_studio.game_control_profile import GameControlProfile

    resources = plan.resource_map()
    for node in plan.nodes:
        if not node.enabled or node.spec not in {SELECT_SPEC, RESET_SPEC}:
            continue
        port = POOL_TYPE
        binding = node.input_bindings.get(port)
        try:
            pool = resources.get(binding.resource_id) if binding else None
            if pool is None or pool.resource_type != POOL_TYPE:
                raise ValueError("需要连接正式加权动作池资源。")
            actions = parse_actions(pool.value)
            # References to the same saved resource share cooldown, including
            # links lowered through a canonical SubBlueprint boundary.
            scope = pool.value["__resource_id"] if pool.source == "blueprint_v2_resource_node_ref" else pool.id
            facing_keys = {}
            if node.spec == SELECT_SPEC and pool_requires_control(actions):
                port = "game_control_profile"
                binding = node.input_bindings.get(port)
                resource = resources.get(binding.resource_id) if binding else None
                if resource is None or resource.resource_type != port:
                    raise ValueError("语义动作或自动转向需要连接 GameControlProfile。")
                facing_keys = compile_pool_controls(actions, GameControlProfile.from_dict(resource.value))
            node.params["compiled_weighted_action_pool"] = {"scope": scope, "actions": actions}
            if facing_keys:
                node.params["compiled_weighted_action_pool"]["facing_keys"] = facing_keys
        except (ValueError, KeyError) as exc:
            raise RuntimePlanCompileError((
                RuntimePlanCompileDiagnostic(
                    code="WEIGHTED_ACTION_POOL_BINDING_INVALID", phase="resource_binding",
                    message=str(exc), dst_node=node.id, dst_port=port,
                    edge_id=binding.edge_id if binding else "",
                ),
            )) from exc


def _bind_minimap_grid_profiles(plan: RuntimePlan) -> None:
    resources = plan.resource_map()
    for node in plan.nodes:
        if not node.enabled or node.spec not in {MINIMAP_ROUTE_SPEC, MINIMAP_RESET_SPEC}:
            continue
        port = MINIMAP_GRID_RESOURCE_TYPE
        binding = node.input_bindings.get(port)
        try:
            res = resources.get(binding.resource_id) if binding else None
            if res is None or res.resource_type != MINIMAP_GRID_RESOURCE_TYPE:
                raise ValueError("需要连接正式小地图网格配置资源 (resource.minimap_grid_profile)。")
            compiled_profile = parse_minimap_grid_profile(res.value)
            scope = res.value["__resource_id"] if res.source == "blueprint_v2_resource_node_ref" else res.id
            node.params["compiled_minimap_grid_profile"] = {
                "scope": scope,
                "profile": compiled_profile,
            }
        except (ValueError, KeyError) as exc:
            raise RuntimePlanCompileError((
                RuntimePlanCompileDiagnostic(
                    code="MINIMAP_GRID_PROFILE_BINDING_INVALID", phase="resource_binding",
                    message=str(exc), dst_node=node.id, dst_port=port,
                    edge_id=binding.edge_id if binding else "",
                ),
            )) from exc


def _exec_reaches_node_port(
    plan: RuntimePlan,
    start_node: str,
    start_port: str,
    target_node: str,
    target_port: str,
) -> bool:
    if (start_node, start_port) == (target_node, target_port):
        return True
    visited: set[str] = set()
    queue: list[str] = [start_node]
    while queue:
        cur = queue.pop(0)
        if cur in visited:
            continue
        visited.add(cur)
        for edge in plan.outgoing_exec_edges(cur):
            if (edge.dst_node, edge.dst_port) == (target_node, target_port):
                return True
            if edge.dst_node not in visited:
                queue.append(edge.dst_node)
    return False


def _bind_task_flow_timed_actions(plan: RuntimePlan) -> None:
    from automation_studio.game_control_profile import GameControlProfile

    nodes = plan.node_map()
    resources = plan.resource_map()
    for node in plan.nodes:
        if node.spec != TASK_CAPABILITY_INVOCATION_SPEC_ID:
            continue
        node.params.pop(TIMED_DIRECTIONAL_BINDING_PARAM, None)
        node.params.pop(WEIGHTED_ACTION_POOL_BINDING_PARAM, None)
        if not node.enabled or not node.params["execute"]:
            continue
        reference = node.input_bindings.get("executor_bindings")
        module = nodes.get(reference.source_node) if reference else None
        if module is not None and module.enabled and module.spec == TASK_MODULE_REFERENCE_SPEC_ID:
            if (
                "compiled_strategy_decision_stack" not in node.params
                and isinstance(module.params.get("compiled_strategy_decision_stack"), dict)
            ):
                node.params["compiled_strategy_decision_stack"] = dict(
                    module.params["compiled_strategy_decision_stack"]
                )
        opt_link = node.input_bindings.get("optimization_policy")
        if opt_link is None and module is not None and module.enabled and module.spec == TASK_MODULE_REFERENCE_SPEC_ID:
            opt_link = module.input_bindings.get("optimization_policy")
        if opt_link is not None:
            opt_res = resources.get(opt_link.resource_id)
            if opt_res is None or opt_res.resource_type != "strategy_optimization_policy":
                raise RuntimePlanCompileError((
                    RuntimePlanCompileDiagnostic(
                        code="STRATEGY_OPTIMIZATION_POLICY_RESOURCE_INVALID",
                        phase="resource_binding",
                        message="策略优化策略端口必须连接有效的 strategy_optimization_policy 资源。",
                        dst_node=node.id,
                        dst_port="optimization_policy",
                        edge_id=opt_link.edge_id,
                    ),
                ))
            node.params["compiled_strategy_optimization_policy"] = dict(opt_res.value or {})
            node.params["compiled_strategy_optimization_policy_resource_id"] = str(opt_res.id)
        if module is None or not module.enabled or module.spec != TASK_MODULE_REFERENCE_SPEC_ID:
            continue
        behavior = module.params.get("behavior")
        if behavior not in {TIMED_DIRECTIONAL_BEHAVIOR, WEIGHTED_ACTION_POOL_BEHAVIOR}:
            continue
        binding = module.params["value"]["executor_bindings"][0]
        if not binding["enabled"]:
            continue
        if behavior == TIMED_DIRECTIONAL_BEHAVIOR:
            for port in ("game_control_profile", "supervised_desktop_io_policy", "output_transport"):
                link = node.input_bindings.get(port)
                resource = resources.get(link.resource_id) if link else None
                if resource is None or resource.resource_type != port:
                    raise RuntimePlanCompileError((
                        RuntimePlanCompileDiagnostic(
                            code="TIMED_DIRECTIONAL_RESOURCE_REQUIRED", phase="resource_binding",
                            message=f"定时方向保持需要连接 {port} 资源。",
                            dst_node=node.id, dst_port=port, edge_id=link.edge_id if link else "",
                        ),
                    ))
            # Read the final binding after sub-blueprint interface lowering.
            transport_resource = resources[node.input_bindings["output_transport"].resource_id]
            if transport_resource.source == "blueprint_v2_resource_node_ref":
                # Match the saved identity used by other consumers of this transport.
                transport_resource = replace(transport_resource, id=transport_resource.value["__resource_id"])
            transport = OutputTransportResource.from_blueprint_resource(transport_resource)
            default_execution_mode = str(node.params.get("default_execution_mode", "once") or "once")
            if default_execution_mode not in DEFAULT_BEHAVIOR_EXECUTION_MODES:
                raise RuntimePlanCompileError((
                    RuntimePlanCompileDiagnostic(
                        code="DEFAULT_BEHAVIOR_EXECUTION_MODE_INVALID", phase="task_flow",
                        message=f"不支持的默认行为执行模式：{default_execution_mode!r}，允许值为 once 或 continuous。",
                        dst_node=node.id,
                    ),
                ))
            node.params["default_execution_mode"] = default_execution_mode
            node.params["compiled_output_transport"] = transport.to_compiled_dict()
            node.params["output_transport_id"] = transport.transport_id
            node.params[TIMED_DIRECTIONAL_BINDING_PARAM] = {
                **binding, "direction_input": "direction" in module.input_bindings,
            }
        elif behavior == WEIGHTED_ACTION_POOL_BEHAVIOR:
            for port in ("supervised_desktop_io_policy", "output_transport"):
                link = node.input_bindings.get(port)
                resource = resources.get(link.resource_id) if link else None
                if resource is None or resource.resource_type != port:
                    raise RuntimePlanCompileError((
                        RuntimePlanCompileDiagnostic(
                            code="WEIGHTED_ACTION_POOL_STAGE_RESOURCE_REQUIRED", phase="resource_binding",
                            message=f"加权动作池循环需要连接 {port} 资源。",
                            dst_node=node.id, dst_port=port, edge_id=link.edge_id if link else "",
                        ),
                    ))
            pool_link = node.input_bindings.get(POOL_TYPE) or module.input_bindings.get(POOL_TYPE)
            pool_port = POOL_TYPE
            try:
                pool_res = resources.get(pool_link.resource_id) if pool_link else None
                if pool_res is None or pool_res.resource_type != POOL_TYPE:
                    raise ValueError("加权动作池循环需要连接正式加权动作池资源。")
                actions = parse_actions(pool_res.value)
                scope = (
                    pool_res.value["__resource_id"]
                    if pool_res.source == "blueprint_v2_resource_node_ref"
                    else pool_res.id
                )
                facing_keys = {}
                if pool_requires_control(actions):
                    pool_port = "game_control_profile"
                    gcp_link = node.input_bindings.get("game_control_profile")
                    gcp_res = resources.get(gcp_link.resource_id) if gcp_link else None
                    if gcp_res is None or gcp_res.resource_type != "game_control_profile":
                        raise ValueError("加权动作池中的语义动作或自动转向需要连接 GameControlProfile。")
                    facing_keys = compile_pool_controls(actions, GameControlProfile.from_dict(gcp_res.value))
            except (ValueError, KeyError) as exc:
                raise RuntimePlanCompileError((
                    RuntimePlanCompileDiagnostic(
                        code="WEIGHTED_ACTION_POOL_BINDING_INVALID", phase="resource_binding",
                        message=str(exc), dst_node=node.id, dst_port=pool_port,
                        edge_id=pool_link.edge_id if pool_link else "",
                    ),
                )) from exc
            transport_resource = resources[node.input_bindings["output_transport"].resource_id]
            if transport_resource.source == "blueprint_v2_resource_node_ref":
                transport_resource = replace(transport_resource, id=transport_resource.value["__resource_id"])
            transport = OutputTransportResource.from_blueprint_resource(transport_resource)
            default_execution_mode = str(node.params.get("default_execution_mode", "once") or "once")
            if default_execution_mode not in DEFAULT_BEHAVIOR_EXECUTION_MODES:
                raise RuntimePlanCompileError((
                    RuntimePlanCompileDiagnostic(
                        code="DEFAULT_BEHAVIOR_EXECUTION_MODE_INVALID", phase="task_flow",
                        message=f"不支持的默认行为执行模式：{default_execution_mode!r}，允许值为 once 或 continuous。",
                        dst_node=node.id,
                    ),
                ))
            node.params["default_execution_mode"] = default_execution_mode
            node.params["compiled_output_transport"] = transport.to_compiled_dict()
            node.params["output_transport_id"] = transport.transport_id
            node.params["compiled_weighted_action_pool"] = {"scope": scope, "actions": actions}
            if facing_keys:
                node.params["compiled_weighted_action_pool"]["facing_keys"] = facing_keys
            node.params[WEIGHTED_ACTION_POOL_BINDING_PARAM] = binding


def _validate_default_handoffs(plan: RuntimePlan) -> None:
    nodes = plan.node_map()
    for watcher in plan.watchers:
        if (watcher.enabled and watcher.action == GLOBAL_WATCHER_HANDOFF_ACTION
                and len(plan.outgoing_exec_edges(watcher.target_node, "released")) != 1):
            raise RuntimePlanCompileError((
                RuntimePlanCompileDiagnostic(
                    code="WATCHER_HANDOFF_RELEASE_ROUTE_REQUIRED", phase="task_flow",
                    message="Watcher 交接需要一条明确的释放后执行线。", dst_node=watcher.target_node,
                ),
            ))
    for node in plan.nodes:
        if not node.enabled or node.spec not in {DEFAULT_HANDOFF_SPEC, DEFAULT_RETURN_SPEC}:
            continue
        if node.spec == DEFAULT_HANDOFF_SPEC:
            link = node.input_bindings.get("default_dispatch")
            source = nodes.get(link.source_node) if link else None
            if (
                source
                and source.enabled
                and (
                    source.params.get(TIMED_DIRECTIONAL_BINDING_PARAM)
                    or source.params.get(WEIGHTED_ACTION_POOL_BINDING_PARAM)
                )
                and source.params.get("runner_managed_inflight")
                and link.source_port == "inflight_task"
            ):
                continue
            detail = "连接已启用在途管理的定时方向或加权动作池能力调用的在途任务身份。"
        else:
            link = node.input_bindings.get("handoff")
            source = nodes.get(link.source_node) if link else None
            if source and source.enabled and source.spec == DEFAULT_HANDOFF_SPEC and link.source_port == "handoff":
                resume_edges = plan.outgoing_exec_edges(node.id, "resume")
                if not node.params["resume_default"]:
                    continue
                dispatch_binding = source.input_bindings.get("default_dispatch")
                if (
                    dispatch_binding
                    and len(resume_edges) == 1
                    and _exec_reaches_node_port(
                        plan,
                        resume_edges[0].dst_node,
                        resume_edges[0].dst_port,
                        dispatch_binding.source_node,
                        "exec_in",
                    )
                ):
                    continue
            detail = "连接正式交接，且恢复出口必须回到该交接的原能力调用。"
        raise RuntimePlanCompileError((
            RuntimePlanCompileDiagnostic(
                code="DEFAULT_HANDOFF_BINDING_INVALID", phase="task_flow",
                message=detail, dst_node=node.id, edge_id=link.edge_id if link else "",
            ),
        ))


def _validate_ocr_regions(plan: RuntimePlan) -> None:
    for node in plan.nodes:
        if (node.enabled and node.op == "ocr_read" and not node.params.get("active_target_client")
                and "region" not in node.input_bindings):
            raise RuntimePlanCompileError((RuntimePlanCompileDiagnostic(
                code="OCR_RUNTIME_REGION_REQUIRED", phase="resource_binding",
                message="静态文字识别需要连接有效的识别区域。",
                dst_node=node.id, dst_port="region",
            ),))


def compile_blueprint_v2_to_runtime_plan(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None = None,
    include_subblueprint_call_plan: bool = False,
    subblueprint_max_depth: int = 32,
    execution_context: str | None = None,
    available_host_capabilities: Iterable[str] | None = None,
) -> RuntimePlan:
    validation = validate_blueprint_v2(
        project,
        registry,
        source_path=source_path,
        execution_context=execution_context,
        available_host_capabilities=available_host_capabilities,
    )
    validation.require_ok()
    capability_report = validate_project_capability_composition(
        project, registry, source_path=source_path
    )
    if not project.subblueprint_instances:
        plan = _compile_flat_blueprint_v2_to_runtime_plan(
            project,
            registry,
            source_path=source_path,
            include_subblueprint_call_plan=include_subblueprint_call_plan,
            subblueprint_max_depth=subblueprint_max_depth,
            execution_context=execution_context,
            available_host_capabilities=available_host_capabilities,
        )
        _apply_project_capability_contract(
            plan, project, capability_report, composition=None
        )
        _validate_bound_fixed_semantic_actions(plan)
        _validate_ocr_regions(plan)
        _bind_weighted_action_pools(plan)
        _bind_minimap_grid_profiles(plan)
        _bind_task_flow_timed_actions(plan)
        _validate_bound_action_policy(plan)
        _validate_default_handoffs(plan)
        return plan
    if source_path is None:
        raise RuntimePlanCompileError((
            RuntimePlanCompileDiagnostic(
                code="CANONICAL_HIERARCHICAL_SOURCE_PATH_REQUIRED",
                phase="hierarchical_composition",
                message="a saved root Blueprint path is required for canonical composition",
            ),
        ))
    try:
        composition = flatten_canonical_subblueprint_composition(
            project,
            registry,
            source_path=source_path,
            max_depth=max(1, int(subblueprint_max_depth)),
        )
    except HierarchicalCompileError as exc:
        raise RuntimePlanCompileError(
            RuntimePlanCompileDiagnostic(
                code=item.code,
                phase="hierarchical_composition",
                message=item.message,
                edge_id=item.edge_id,
                src_node=item.source_node,
                src_port=item.source_port,
                root_document_id=item.root_document_id,
                instance_path=item.instance_path,
                definition_document_id=item.definition_document_id,
                source_node_id=item.source_node,
                source_port_id=item.source_port,
                source_edge_id=item.edge_id,
            )
            for item in exc.issues
        ) from exc

    try:
        plan = _compile_flat_blueprint_v2_to_runtime_plan(
            composition.project,
            registry,
            source_path=source_path,
            include_subblueprint_call_plan=False,
            subblueprint_max_depth=subblueprint_max_depth,
            execution_context=execution_context,
            available_host_capabilities=available_host_capabilities,
        )
    except BlueprintValidationError as exc:
        raise _hierarchical_validation_error_to_runtime_plan(exc, composition) from exc
    except RuntimePlanCompileError as exc:
        raise _enrich_hierarchical_compile_error(exc, composition) from exc
    try:
        _apply_hierarchical_overrides(plan, composition)
        _validate_ocr_regions(plan)
    except RuntimePlanCompileError as exc:
        raise _enrich_hierarchical_compile_error(exc, composition) from exc
    _apply_hierarchical_provenance(plan, composition)
    # Restrict the materialized action without rewriting the pinned child asset.
    closure = project.meta.get("semantic_composition_product_closure")
    if isinstance(closure, dict) and closure.get("require_unique_visual_target") is True:
        for node in plan.nodes:
            if node.op in {"template_match", "wait_template_match"}:
                node.params["require_unique"] = True
    _apply_project_capability_contract(
        plan, project, capability_report, composition=composition
    )
    # The pinned child interface stays intact. These are compiler-owned exits
    # for an evaluated recognition miss, separate from ordinary failure ports.
    plan.edges.extend(
        RuntimeEdge(edge.id, edge.kind, edge.src_node, edge.src_port, edge.dst_node, edge.dst_port)
        for edge in composition.recognition_miss_edges
    )
    _validate_bound_fixed_semantic_actions(plan)
    _bind_weighted_action_pools(plan)
    _bind_minimap_grid_profiles(plan)
    _bind_task_flow_timed_actions(plan)
    _validate_bound_action_policy(plan)
    plan.meta.update(
        {
            "canonical_hierarchical_composition": True,
            "canonical_hierarchical_flattening_schema": (
                composition.project.meta.get("canonical_hierarchical_flattening_schema", "")
            ),
            "canonical_hierarchical_typed_resource_contract": (
                composition.project.meta.get(
                    "canonical_hierarchical_typed_resource_contract", ""
                )
            ),
            "canonical_hierarchical_instance_count": len(composition.instance_map),
            "canonical_hierarchical_definition_count": composition.definition_count,
            "canonical_hierarchical_root_document_id": composition.root_document_id,
            "canonical_hierarchical_root_definition_document_id": composition.root_definition_document_id,
            "canonical_hierarchical_instance_map": dict(composition.instance_map),
            "canonical_hierarchical_source_map": dict(composition.source_map),
            "canonical_hierarchical_edge_source_map": dict(composition.edge_source_map),
            "canonical_hierarchical_resource_source_map": dict(composition.resource_source_map),
            "canonical_hierarchical_watcher_source_map": dict(composition.watcher_source_map),
            "canonical_hierarchical_provenance_closed": True,
            "canonical_hierarchical_unique_runner": True,
        }
    )
    _validate_default_handoffs(plan)
    return plan


def _compile_flat_blueprint_v2_to_runtime_plan(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None = None,
    include_subblueprint_call_plan: bool = False,
    subblueprint_max_depth: int = 32,
    execution_context: str | None = None,
    available_host_capabilities: Iterable[str] | None = None,
) -> RuntimePlan:
    from automation_studio.subblueprint_gateways import lower_subblueprint_gateways
    project = lower_subblueprint_gateways(project, registry)
    validation = validate_blueprint_v2(
        project,
        registry,
        source_path=source_path,
        execution_context=execution_context,
        available_host_capabilities=available_host_capabilities,
    )
    validation.require_ok()

    event_edge_diagnostics = _generic_event_edge_diagnostics(project)
    if event_edge_diagnostics:
        raise RuntimePlanCompileError(event_edge_diagnostics)

    call_nodes = [node.id for node in project.nodes if node.spec == SUBBLUEPRINT_CALL_SPEC]
    if call_nodes and not include_subblueprint_call_plan:
        raise ValueError(
            "SUBBLUEPRINT_CALL_RUNTIME_DISABLED: "
            + ", ".join(call_nodes)
            + "; use include_subblueprint_call_plan=True for the non-executable V4.34.6.3 call-plan contract"
        )
    if call_nodes and source_path is None:
        raise ValueError(
            "SUBBLUEPRINT_CALL_PLAN_SOURCE_PATH_REQUIRED: a saved parent project path is required to resolve child references"
        )

    spec_by_node = {node.id: registry.get(node.spec) for node in project.nodes}

    # ------------------------------------------------------------------
    # Runtime nodes
    # ------------------------------------------------------------------
    nodes: list[RuntimeNode] = []
    for node in project.nodes:
        spec = spec_by_node[node.id]
        if "not_runtime_node" in spec.capabilities:
            continue
        if spec.runtime is None:
            continue
        params: Dict[str, Any] = spec.param_defaults()
        params.update(node.params)
        if node.spec == "controller.continuous_move_to_task" and (
            params.get("target_entity_role") or params.get("target_entity_id")
        ):
            if params["target_mode"] != "scene_path":
                raise ValueError(f"{node.id}: semantic target selection requires SceneState target mode")
            params.update(target_path="navigation.target_position.x", target_y_path="navigation.target_position.y",
                          require_entity_evidence=True)
        if node.spec == TASK_GOAL_SPEC_ID:
            params["value"] = compile_task_goal_value(
                project_name=project.name,
                node_id=node.id,
                params=params,
            )
        elif node.spec == TASK_MODULE_REFERENCE_SPEC_ID:
            params["value"] = compile_task_module_reference_value(
                project_name=project.name,
                node_id=node.id,
                params=params,
            )
        if node.spec in {TASK_MODULE_REFERENCE_SPEC_ID, TASK_CAPABILITY_INVOCATION_SPEC_ID}:
            bound_task_stack = bound_project_resource(
                project,
                node_id=node.id,
                port_name="decision_profile_stack",
                expected_resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE,
            )
            bound_task_behavior = bound_project_resource(
                project,
                node_id=node.id,
                port_name="behavior_profile",
                expected_resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
            )
            if bound_task_stack is not None and bound_task_behavior is not None:
                raise ValueError(
                    f"TASK_FLOW_STRATEGY_PROFILE_AMBIGUOUS: node {node.id!r} cannot bind both decision_profile_stack and behavior_profile"
                )
            if bound_task_stack is not None:
                resolved_task_stack = resolve_decision_profile_stack_resource(
                    project, str(bound_task_stack.id)
                )
                task_stack_payload = dict(resolved_task_stack.value)
                compiled_task_stack: dict[str, Any] = {
                    "schema_version": task_stack_payload.get("schema_version"),
                    "stack_id": resolved_task_stack.stack_id,
                    "display_name": task_stack_payload.get("display_name", ""),
                    "scope": dict(task_stack_payload.get("scope", {}) or {}),
                    "selection_mode": task_stack_payload.get("selection_mode", "most_specific_per_kind"),
                    "require_real_observation": bool(
                        task_stack_payload.get(
                            "require_real_observation",
                            task_stack_payload.get("selection_mode") == SELECTION_MODE_ALL_MATCHING_STAR,
                        )
                    ),
                    "compiled_profile_bindings": compile_decision_profile_stack_bindings(
                        project, task_stack_payload
                    ),
                }
                if task_stack_payload.get("portfolio_weight_overrides"):
                    compiled_task_stack["portfolio_weight_overrides"] = dict(
                        task_stack_payload.get("portfolio_weight_overrides", {}) or {}
                    )
                if task_stack_payload.get("min_bid_utility") is not None:
                    compiled_task_stack["min_bid_utility"] = float(task_stack_payload["min_bid_utility"])
                params["compiled_strategy_decision_stack"] = compiled_task_stack
            elif bound_task_behavior is not None:
                resolved_task_behavior = resolve_behavior_profile_resource(
                    project, str(bound_task_behavior.id)
                )
                task_behavior_payload = dict(resolved_task_behavior.value)
                task_behavior_scope = dict(task_behavior_payload.get("scope", {}) or {})
                params["compiled_strategy_decision_stack"] = {
                    "schema_version": "decision_profile_stack_v0_1",
                    "stack_id": f"single_behavior_profile:{resolved_task_behavior.profile_id}",
                    "display_name": str(
                        task_behavior_payload.get("display_name", "")
                        or resolved_task_behavior.profile_id
                    ),
                    "scope": dict(task_behavior_scope),
                    "selection_mode": "most_specific_per_kind",
                    "compiled_profile_bindings": [
                        {
                            "binding_id": f"behavior:{resolved_task_behavior.profile_id}",
                            "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE,
                            "profile_id": resolved_task_behavior.profile_id,
                            "profile_contract": BEHAVIOR_PROFILE_CONTRACT,
                            "profile_scope": dict(task_behavior_scope),
                            "binding_scope": {},
                            "effective_scope": dict(task_behavior_scope),
                            "priority": 10,
                            "profile_payload": task_behavior_payload,
                        }
                    ],
                }
        # BehaviorProfile is a saved authoring resource only. Lower it into
        # the existing declarative_candidate_evaluator params so the unique
        # Runner executes the already-sealed candidate path rather than a second
        # behavior runtime.
        if node.spec == "orchestrator.behavior_profile":
            bound_behavior_profile = bound_project_resource(
                project,
                node_id=node.id,
                port_name="behavior_profile",
                expected_resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
            )
            behavior_profile_ref = str(params.get("behavior_profile_id", "") or "").strip()
            if bound_behavior_profile is not None:
                behavior_profile_ref = str(bound_behavior_profile.id)
            if not behavior_profile_ref:
                raise ValueError(
                    f"BEHAVIOR_PROFILE_REQUIRED: node {node.id!r} requires one saved BehaviorProfile resource"
                )
            resolved_behavior_profile = resolve_behavior_profile_resource(project, behavior_profile_ref)
            behavior_payload = dict(resolved_behavior_profile.value)
            params["behavior_profile_id"] = resolved_behavior_profile.profile_id
            params["behavior_profile_contract"] = BEHAVIOR_PROFILE_CONTRACT
            params["behavior_profile_scope"] = dict(behavior_payload.get("scope", {}) or {})
            params["rules"] = [dict(item) for item in behavior_payload.get("candidate_rules", [])]
            params["default_candidate_ttl_ms"] = int(behavior_payload.get("default_candidate_ttl_ms", 800) or 800)

        # Layer 6I DecisionProfileStack remains a saved authoring resource.
        # Compile its BehaviorProfile / RouteProfile references into sanitized
        # pure-decision payloads; runtime selects by fresh SceneState context.
        if node.spec == "orchestrator.contextual_decision_profile_stack":
            bound_stack = bound_project_resource(
                project,
                node_id=node.id,
                port_name="decision_profile_stack",
                expected_resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE,
            )
            stack_ref = str(params.get("decision_profile_stack_id", "") or "").strip()
            if bound_stack is not None:
                stack_ref = str(bound_stack.id)
            if not stack_ref:
                raise ValueError(
                    f"DECISION_PROFILE_STACK_REQUIRED: node {node.id!r} requires one saved DecisionProfileStack resource"
                )
            resolved_stack = resolve_decision_profile_stack_resource(project, stack_ref)
            stack_payload = dict(resolved_stack.value)
            compiled_stack_bindings = compile_decision_profile_stack_bindings(project, stack_payload)
            star_subscriptions = compile_decision_profile_stack_star_subscriptions(
                project,
                node_id=str(node.id),
                existing_bindings=compiled_stack_bindings,
            )
            effective_selection_mode = str(
                stack_payload.get("selection_mode", "most_specific_per_kind")
                or "most_specific_per_kind"
            )
            if star_subscriptions:
                effective_selection_mode = SELECTION_MODE_ALL_MATCHING_STAR
            params["decision_profile_stack_id"] = resolved_stack.stack_id
            params["decision_profile_stack_contract"] = DECISION_PROFILE_STACK_CONTRACT
            compiled_payload: dict[str, Any] = {
                "schema_version": stack_payload.get("schema_version"),
                "stack_id": resolved_stack.stack_id,
                "display_name": stack_payload.get("display_name", ""),
                "scope": dict(stack_payload.get("scope", {}) or {}),
                "selection_mode": effective_selection_mode,
                "require_real_observation": bool(
                    stack_payload.get(
                        "require_real_observation",
                        effective_selection_mode == SELECTION_MODE_ALL_MATCHING_STAR,
                    )
                ),
                "compiled_profile_bindings": [*compiled_stack_bindings, *star_subscriptions],
            }
            if stack_payload.get("portfolio_weight_overrides"):
                compiled_payload["portfolio_weight_overrides"] = dict(
                    stack_payload.get("portfolio_weight_overrides", {}) or {}
                )
            if stack_payload.get("min_bid_utility") is not None:
                compiled_payload["min_bid_utility"] = float(stack_payload["min_bid_utility"])
            params["decision_profile_stack_payload"] = compiled_payload

        # RouteProfile remains an authoring resource.  Lower the saved profile
        # into one pure route-candidate evaluator op; the unique Runner owns the
        # actual evaluation and no route resource can carry execution authority.
        if node.spec == "orchestrator.route_profile":
            bound_route_profile = bound_project_resource(
                project,
                node_id=node.id,
                port_name="route_profile",
                expected_resource_type=ROUTE_PROFILE_RESOURCE_TYPE,
            )
            route_profile_ref = str(params.get("route_profile_id", "") or "").strip()
            if bound_route_profile is not None:
                route_profile_ref = str(bound_route_profile.id)
            if not route_profile_ref:
                raise ValueError(
                    f"ROUTE_PROFILE_REQUIRED: node {node.id!r} requires one saved RouteProfile resource"
                )
            resolved_route_profile = resolve_route_profile_resource(project, route_profile_ref)
            route_payload = dict(resolved_route_profile.value)
            params["route_profile_id"] = resolved_route_profile.profile_id
            params["route_profile_contract"] = ROUTE_PROFILE_CONTRACT
            params["route_profile_scope"] = dict(route_payload.get("scope", {}) or {})
            params["route_profile_payload"] = route_payload

        # First-class resource ports are authoring conveniences only.  Resolve
        # them into the existing SceneState parameter contract before RuntimePlan
        # execution so the unique Runner and host capability remain unchanged.
        if node.spec == "orchestrator.scene_state_source":
            bound_capture_source = bound_project_resource(
                project,
                node_id=node.id,
                port_name="capture_source",
                expected_resource_type=CAPTURE_SOURCE_RESOURCE_TYPE,
            )
            if bound_capture_source is not None:
                params["capture_source_id"] = str(bound_capture_source.id)

            bound_observer_profile = bound_project_resource(
                project,
                node_id=node.id,
                port_name="observer_profile",
                expected_resource_type=OBSERVER_PROFILE_RESOURCE_TYPE,
            )
            if bound_observer_profile is not None:
                profile_payload = dict(bound_observer_profile.value or {})
                params["observer_profile_id"] = str(
                    profile_payload.get("profile_id", "") or bound_observer_profile.id
                )

            profile_ports = (
                (
                    "evidence_resolution_profile",
                    "evidence_resolution_profile_id",
                    EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE,
                    "evidence_resolution_profile",
                ),
                (
                    "evidence_fusion_profile",
                    "evidence_fusion_profile_id",
                    EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE,
                    "evidence_fusion_profile",
                ),
                (
                    "temporal_scene_profile",
                    "temporal_scene_profile_id",
                    TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE,
                    "temporal_scene_profile",
                ),
                (
                    "scene_context_classifier_profile",
                    "scene_context_classifier_profile_id",
                    SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
                    "scene_context_classifier_profile",
                ),
            )
            for port_name, param_name, resource_type, payload_name in profile_ports:
                bound_profile = bound_project_resource(
                    project,
                    node_id=node.id,
                    port_name=port_name,
                    expected_resource_type=resource_type,
                )
                profile_ref = str(params.get(param_name, "") or "").strip()
                if bound_profile is not None:
                    profile_ref = str(bound_profile.id)
                if not profile_ref:
                    continue
                resolved_scene_profile = resolve_scene_profile_resource(
                    project,
                    profile_ref,
                    expected_type=resource_type,
                )
                params[param_name] = resolved_scene_profile.profile_id
                params[payload_name] = dict(resolved_scene_profile.value)

        # Resolve a saved ObserverProfile before compiling CaptureSource so the
        # explicit backend remains part of the saved profile instead of being
        # duplicated into node params.
        observer_profile_id = str(params.get("observer_profile_id", "") or "").strip()
        if node.spec == "orchestrator.scene_state_source" and observer_profile_id:
            resolved_profile = resolve_observer_profile_resource(
                project,
                observer_profile_id,
                registry=ModelResourceRegistry.from_project(project),
            )
            params["observer_profile_id"] = resolved_profile.observer_profile_id
            params["perception_profile"] = resolved_profile.profile.to_dict()
            if resolved_profile.compiled_model_binding:
                params["compiled_model_binding"] = dict(resolved_profile.compiled_model_binding)
            if resolved_profile.compiled_model_bindings:
                params["compiled_model_bindings"] = [
                    dict(item) for item in resolved_profile.compiled_model_bindings
                ]

        if node.spec == "orchestrator.scene_state_source":
            compile_scene_entity_profiles(project, node.id, params, source_path)
            profile = params.get("perception_profile") or {}
            observers = profile.get("observers") or []
            lowered = []
            for observer in observers:
                options = observer.get("params") or {}
                template_ref = options.get("template_resource_id")
                if observer.get("observer_type") == "rgb_patch_template" and template_ref:
                    template = project_resource_by_id(project, template_ref)
                    if template is None or template.resource_type != "template_image" or source_path is None:
                        raise ValueError(f"{node.id}: template_resource_id requires a saved template_image resource")
                    root = Path(source_path).resolve().parent
                    relative = Path(template.value.get("path", ""))
                    path = (root / relative).resolve()
                    if relative.is_absolute() or path.suffix.lower() != ".png" or not path.is_relative_to(root):
                        raise ValueError(f"{node.id}: observer template_image must be a relative PNG within the blueprint directory")
                    observer = dict(observer, params=dict(options, template_path=str(path)))
                lowered.append(observer)
            if lowered != observers:
                params["perception_profile"] = dict(profile, observers=lowered)

        capture_source_id = str(params.get("capture_source_id", "") or "").strip()
        if node.spec == "orchestrator.scene_state_source" and capture_source_id:
            perception_payload = dict(params.get("perception_profile", {}) or {})
            backend_payload = dict(perception_payload.get("capture_backend", {}) or {})
            capture_transport = resolve_capture_transport_for_node(
                project,
                node_id=node.id,
                legacy_capture_backend=backend_payload,
            )
            compiled_source, compiled_window = CaptureSourceRegistry.from_project(project).compile_binding(
                capture_source_id=capture_source_id,
                backend_id=capture_transport.provider_id,
            )
            CaptureProviderRegistry.default().preflight(
                capture_transport,
                source_kind=str(compiled_source.get("source_kind", "") or ""),
                coordinate_space=str(compiled_source.get("coordinate_space", "") or ""),
            )
            params["capture_source_id"] = compiled_source["source_id"]
            params["capture_transport_id"] = capture_transport.transport_id
            params["compiled_capture_transport"] = capture_transport.to_compiled_dict()
            params["compiled_capture_source"] = compiled_source
            params["compiled_window_binding"] = compiled_window

        if _node_exposes_resource_input(spec, "output_transport"):
            explicit_output_edge = any(
                bool(edge.enabled)
                and edge.kind == "resource"
                and edge.dst_node == node.id
                and edge.dst_port == "output_transport"
                for edge in project.edges
            )
            if explicit_output_edge:
                output_transport = resolve_output_transport_for_node(
                    project,
                    node_id=node.id,
                )
                params["output_transport_id"] = output_transport.transport_id
                params["compiled_output_transport"] = output_transport.to_compiled_dict()
        nodes.append(
            RuntimeNode(
                id=node.id,
                op=spec.runtime.op,
                task_type=spec.runtime.resolved_task_type(spec.capabilities, spec.role_tags),
                params=params,
                source_node=node.id,
                spec=spec.spec_id,
                enabled=node.enabled,
            )
        )

    runtime_node_ids = {node.id for node in nodes}
    runtime_nodes_by_id = {node.id: node for node in nodes}

    subblueprint_calls = []
    if call_nodes:
        subblueprint_calls = build_runtime_subblueprint_call_plans(
            project,
            registry,
            source_path=source_path,
            max_depth=max(1, int(subblueprint_max_depth)),
        )

    # ------------------------------------------------------------------
    # Runtime resources from explicit resource records and resource nodes.
    # ------------------------------------------------------------------
    # ObserverProfile and ModelResource are compile-time metadata resources.
    # Their approved binding is resolved into a sanitized node parameter and
    # the artifact descriptor never enters RuntimePlan resources.
    resources: list[RuntimeResource] = [
        RuntimeResource(id=r.id, resource_type=r.resource_type, value=dict(r.value), source="blueprint_v2_resource")
        for r in project.resources
        if r.resource_type not in {
            OBSERVER_PROFILE_RESOURCE_TYPE,
            MODEL_RESOURCE_TYPE,
            CAPTURE_SOURCE_RESOURCE_TYPE,
            WINDOW_BINDING_RESOURCE_TYPE,
            *SCENE_PROFILE_RESOURCE_TYPES,
        }
    ]
    project_resources_by_id = {resource.id: resource for resource in project.resources}

    for node in project.nodes:
        spec = spec_by_node[node.id]
        if "resource_node" not in spec.capabilities:
            continue
        source_port, resource_type = _resource_type_from_spec_output(spec)
        params: Dict[str, Any] = spec.param_defaults()
        params.update(node.params)

        # V4.10.6.3 Resource Node Binding:
        # A resource node may reference an item from blueprint_v2.resources via
        # params.resource_id. The RuntimeResource keeps the node id as its id so
        # existing edges still bind to the node, but the value is resolved from
        # the referenced project resource when possible.
        bound_resource_id = str(params.get("resource_id", "") or "")
        bound_resource = project_resources_by_id.get(bound_resource_id)
        if bound_resource is not None and bound_resource.resource_type == resource_type:
            value = dict(bound_resource.value)
            value["__resource_id"] = bound_resource.id
            value["__resource_name"] = bound_resource.name
            value["__resource_type"] = bound_resource.resource_type
            source = "blueprint_v2_resource_node_ref"
        else:
            value = dict(params)
            if bound_resource_id:
                value["__missing_resource_id"] = bound_resource_id
            source = "blueprint_v2_resource_node"

        resources.append(
            RuntimeResource(
                id=node.id,
                resource_type=resource_type,
                value=value,
                source=source,
                source_node=node.id,
                source_port=source_port,
            )
        )

    resource_ids = {resource.id for resource in resources}

    # ------------------------------------------------------------------
    # Runtime edges and explicit input bindings.
    # ------------------------------------------------------------------
    edges: list[RuntimeEdge] = []
    for edge in project.edges:
        if edge.kind == "exec":
            if edge.src_node in runtime_node_ids and edge.dst_node in runtime_node_ids:
                edges.append(
                    RuntimeEdge(
                        id=edge.id,
                        kind=edge.kind,
                        src_node=edge.src_node,
                        src_port=edge.src_port,
                        dst_node=edge.dst_node,
                        dst_port=edge.dst_port,
                        enabled=edge.enabled,
                        label=edge.label,
                    )
                )
            continue

        if edge.kind in ("resource", "data") and edge.dst_node in runtime_node_ids:
            if not edge.enabled and edge.dst_port in {
                "input_execution_policy",
                "supervised_desktop_io_policy",
                "behavior_profiles",
            }:
                continue
            src_spec = spec_by_node[edge.src_node]
            dst_spec = spec_by_node[edge.dst_node]
            if dst_spec.spec_id == "vision.ocr_read" and edge.dst_port == "region" and not edge.enabled:
                continue
            if dst_spec.spec_id == TASK_CAPABILITY_INVOCATION_SPEC_ID and edge.dst_port in {
                "executor_bindings", "game_control_profile", "supervised_desktop_io_policy", "output_transport", POOL_TYPE,
            }:
                if not edge.enabled:
                    continue
                if edge.dst_port in runtime_nodes_by_id[edge.dst_node].input_bindings:
                    raise RuntimePlanCompileError((
                        RuntimePlanCompileDiagnostic(
                            code="TASK_FLOW_BINDING_AMBIGUOUS", phase="resource_binding",
                            message="能力调用的资源端口只能连接一个生效资源。",
                            dst_node=edge.dst_node, dst_port=edge.dst_port, edge_id=edge.id,
                        ),
                    ))
            if dst_spec.spec_id in {SELECT_SPEC, RESET_SPEC} and edge.dst_port in {POOL_TYPE, "game_control_profile"}:
                if not edge.enabled:
                    continue
                if edge.dst_port in runtime_nodes_by_id[edge.dst_node].input_bindings:
                    raise RuntimePlanCompileError((
                        RuntimePlanCompileDiagnostic(
                            code="WEIGHTED_ACTION_POOL_BINDING_AMBIGUOUS", phase="resource_binding",
                            message="动作池资源端口只能连接一个生效资源。",
                            dst_node=edge.dst_node, dst_port=edge.dst_port, edge_id=edge.id,
                        ),
                    ))
            if dst_spec.spec_id in {MINIMAP_ROUTE_SPEC, MINIMAP_RESET_SPEC} and edge.dst_port in {
                MINIMAP_GRID_RESOURCE_TYPE, "capture_source",
            }:
                if not edge.enabled:
                    continue
                if edge.dst_port in runtime_nodes_by_id[edge.dst_node].input_bindings:
                    raise RuntimePlanCompileError((
                        RuntimePlanCompileDiagnostic(
                            code="MINIMAP_GRID_BINDING_AMBIGUOUS", phase="resource_binding",
                            message="小地图路由节点的资源端口只能连接一个生效资源。",
                            dst_node=edge.dst_node, dst_port=edge.dst_port, edge_id=edge.id,
                        ),
                    ))
            src_port_spec = next((p for p in src_spec.outputs if p.name == edge.src_port), None)
            source_type = src_port_spec.port_type if src_port_spec else "unknown"
            dst_port_spec = next((p for p in dst_spec.inputs if p.name == edge.dst_port), None)
            binding = RuntimeInputBinding(
                port=edge.dst_port,
                source_node=edge.src_node,
                source_port=edge.src_port,
                source_type=source_type,
                resource_id=edge.src_node if edge.src_node in resource_ids else "",
                edge_id=edge.id,
                options=dict(getattr(edge, "binding_options", {}) or {}),
            )
            if dst_port_spec is not None and getattr(dst_port_spec, "multiple", False):
                existing = runtime_nodes_by_id[edge.dst_node].input_bindings.get(edge.dst_port)
                if existing is None:
                    runtime_nodes_by_id[edge.dst_node].input_bindings[edge.dst_port] = [binding]
                elif isinstance(existing, list):
                    existing.append(binding)
                else:
                    runtime_nodes_by_id[edge.dst_node].input_bindings[edge.dst_port] = [existing, binding]
            else:
                runtime_nodes_by_id[edge.dst_node].input_bindings[edge.dst_port] = binding

    watchers = [
        RuntimeWatcher(
            id=w.id,
            name=w.name,
            watch_node=w.watch_node,
            action=w.action,
            target_node=w.target_node,
            enabled=w.enabled,
            priority=w.priority,
            scope=getattr(w, "scope", "global"),
            interval_ms=getattr(w, "interval_ms", 300),
            stable_hits=getattr(w, "stable_hits", 1),
            cooldown_ms=getattr(w, "cooldown_ms", 2000),
            rearm_on_disappear=getattr(w, "rearm_on_disappear", True),
            max_event_age_ms=getattr(w, "max_event_age_ms", 1000),
            startup_policy=getattr(w, "startup_policy", "with_run"),
            scheduler_enabled=bool(project.settings.get("global_watcher_scheduler_enabled", False)),
        )
        for w in project.watchers
    ]

    scope = resolve_execution_scope(project.settings)
    scope_settings = {"execution_scope": scope}
    if scope != "WINDOW" or "execution_scope" in project.settings:
        scene_sources = [node for node in nodes if node.op == "scene_state_source"]
        if scope != "WINDOW" and not scene_sources:
            raise CaptureSourceContractError("EXECUTION_SCOPE_CAPTURE_REQUIRED", scope)
        for node in scene_sources:
            source = node.params.get("compiled_capture_source", {})
            transport = node.params.get("compiled_capture_transport", {})
            if source.get("source_kind") != EXECUTION_SCOPE_SOURCE_KINDS[scope]:
                raise CaptureSourceContractError("EXECUTION_SCOPE_CAPTURE_MISMATCH", node.id)
            if scope == "DESKTOP" and transport.get("provider_id") != "mss_virtual_desktop":
                raise CaptureSourceContractError("EXECUTION_SCOPE_FULL_DESKTOP_CAPTURE_REQUIRED", node.id)
            if scope != "WINDOW":
                source["execution_scope"] = scope
    elif any(node.params.get("compiled_capture_source", {}).get("source_kind") == "display"
             for node in nodes):
        raise CaptureSourceContractError("EXECUTION_SCOPE_DISPLAY_DECLARATION_REQUIRED", "settings.execution_scope")

    return RuntimePlan(
        project_name=project.name,
        entry_node=project.entry_node,
        schema_version=(RUNTIME_PLAN_SUBBLUEPRINT_CALL_PLAN_VERSION if subblueprint_calls else RUNTIME_PLAN_VERSION),
        nodes=nodes,
        edges=edges,
        resources=resources,
        watchers=watchers,
        subblueprint_calls=subblueprint_calls,
        settings={**project.settings, **scope_settings},
        meta={
            "compiled_at": datetime.now().isoformat(timespec="seconds"),
            "source_schema": project.schema,
            "source_schema_version": project.schema_version,
            "compiler": "blueprint_v2_to_runtime_plan",
            "compiler_version": "V4.13.5.5",
            "runtime_contract": "runtime_plan_contract_v1",
            "io_transport_resource_contract": "saved_blueprint_explicit_capture_and_output_transport_resources_v0_1",
            "capture_transport_compiled_binding_count": sum(
                1 for item in nodes if bool(dict(item.params or {}).get("compiled_capture_transport"))
            ),
            "output_transport_compiled_binding_count": sum(
                1 for item in nodes if bool(dict(item.params or {}).get("compiled_output_transport"))
            ),
            "policy_backend_authority": "legacy_load_only_conflict_check",
            "transport_fallback_policy": "explicit_none_fail_closed",
            "task_flow_schema": TASK_FLOW_SCHEMA,
            "task_flow_contract": TASK_FLOW_CONTRACT,
            "task_flow_node_count": sum(1 for item in project.nodes if is_task_flow_spec(item.spec)),
            "task_flow_high_level_nodes": bool(any(is_task_flow_spec(item.spec) for item in project.nodes)),
            "global_watcher_contract": "global_watcher_contract_v0_1",
            "global_watcher_scheduler_enabled": bool(project.settings.get("global_watcher_scheduler_enabled", False)),
            "global_watcher_scheduler_contract": "global_watcher_scheduler_production_v0_1",
            "global_watcher_scheduler_default_on": False,
            "ocr_runtime_contract": "ocr_runtime_foundation_v0_1",
            "ocr_runtime_available": True,
            "ocr_runtime_default_on": False,
            "ocr_runtime_backend_injected": True,
            "ocr_runtime_read_only_result": True,
            "ocr_runtime_real_input_enabled": False,
            "ocr_runtime_global_watcher_scheduler_enabled": False,
            "yolo_runtime_contract": "yolo_runtime_foundation_v0_1",
            "yolo_runtime_available": True,
            "yolo_runtime_default_on": False,
            "yolo_runtime_backend_injected": True,
            "yolo_runtime_read_only_result": True,
            "yolo_runtime_real_input_enabled": False,
            "yolo_runtime_watcher_enabled": False,
            "yolo_runtime_subblueprint_enabled": False,
            "yolo_runtime_persistent_task": False,
            "subblueprint_contract": "subblueprint_contract_v0_1",
            "subblueprint_runtime_enabled": False,
            "subblueprint_call_binding_contract": SUBBLUEPRINT_CALL_BINDING_CONTRACT,
            "subblueprint_runtime_call_plan_contract": SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT,
            "subblueprint_runtime_call_plan_enabled": bool(subblueprint_calls),
            "subblueprint_runtime_call_plan_execution_enabled": SUBBLUEPRINT_RUNTIME_CALL_PLAN_EXECUTION_ENABLED,
            "subblueprint_call_runtime_enabled": SUBBLUEPRINT_CALL_RUNTIME_ENABLED,
            "subblueprint_limited_runtime_contract": "subblueprint_limited_runtime_candidate_v0_1",
            "subblueprint_limited_runtime_candidate_default_on": False,
            "subblueprint_limited_runtime_production_enabled": False,
            "subblueprint_limited_runtime_real_input_enabled": False,
            "subblueprint_limited_runtime_global_watcher_scheduler_enabled": False,
            "subblueprint_runtime_foundation_contract": "subblueprint_runtime_execution_foundation_v0_1",
            "subblueprint_runtime_foundation_default_on": False,
            "subblueprint_runtime_foundation_safe_node_only": True,
            "subblueprint_runtime_foundation_real_input_enabled": False,
            "subblueprint_runtime_foundation_global_watcher_scheduler_enabled": False,
            "subblueprint_reference_count": len(project.subblueprints),
            "subblueprint_call_count": len(subblueprint_calls),
        },
    )
