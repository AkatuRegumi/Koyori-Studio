from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_CALL_SPEC,
    audit_subblueprint_graph,
    coerce_subblueprint_binding_map,
    resolve_subblueprint_call_target,
)

from automation_studio.runtime_plan.models import (
    RUNTIME_PLAN_SUBBLUEPRINT_CALL_PLAN_VERSION,
    RuntimePlan,
    RuntimeSubBlueprintCallPlan,
    RuntimeSubBlueprintPortBinding,
    RuntimeSubBlueprintRoute,
)

SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT = "subblueprint_runtime_call_plan_v0_1"
SUBBLUEPRINT_RUNTIME_CALL_PLAN_EXECUTION_ENABLED = False
SUBBLUEPRINT_RUNTIME_CALL_PLAN_MAX_DEPTH = 32


def _route_from_edge(edge) -> RuntimeSubBlueprintRoute:
    return RuntimeSubBlueprintRoute(
        edge_id=str(edge.id),
        kind=edge.kind,
        src_node=str(edge.src_node),
        src_port=str(edge.src_port),
        dst_node=str(edge.dst_node),
        dst_port=str(edge.dst_port),
        enabled=bool(edge.enabled),
    )


def _routes_for_call(project: BlueprintV2Project, node_id: str) -> dict[str, list[RuntimeSubBlueprintRoute]]:
    incoming_exec: list[RuntimeSubBlueprintRoute] = []
    success: list[RuntimeSubBlueprintRoute] = []
    failure: list[RuntimeSubBlueprintRoute] = []
    arguments: list[RuntimeSubBlueprintRoute] = []
    results: list[RuntimeSubBlueprintRoute] = []
    for edge in project.edges:
        if edge.kind == "exec" and edge.dst_node == node_id and edge.dst_port == "exec_in":
            incoming_exec.append(_route_from_edge(edge))
        elif edge.kind == "exec" and edge.src_node == node_id and edge.src_port == "success":
            success.append(_route_from_edge(edge))
        elif edge.kind == "exec" and edge.src_node == node_id and edge.src_port == "failure":
            failure.append(_route_from_edge(edge))
        elif edge.kind in {"data", "resource"} and edge.dst_node == node_id and edge.dst_port == "arguments":
            arguments.append(_route_from_edge(edge))
        elif edge.kind in {"data", "resource"} and edge.src_node == node_id and edge.src_port == "result":
            results.append(_route_from_edge(edge))
    return {
        "incoming_exec_routes": incoming_exec,
        "success_routes": success,
        "failure_routes": failure,
        "argument_routes": arguments,
        "result_routes": results,
    }


def _port_bindings(ports: Iterable, mapping: dict[str, str]) -> list[RuntimeSubBlueprintPortBinding]:
    bindings: list[RuntimeSubBlueprintPortBinding] = []
    for port in ports:
        bindings.append(
            RuntimeSubBlueprintPortBinding(
                child_port=str(port.name),
                parent_field=str(mapping.get(str(port.name), "") or ""),
                port_type=str(port.port_type or "any"),
                layer=str(port.layer or "data"),
                required=bool(port.required),
                has_default=port.default is not None,
                default=port.default,
            )
        )
    return bindings


def build_runtime_subblueprint_call_plans(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path,
    max_depth: int = SUBBLUEPRINT_RUNTIME_CALL_PLAN_MAX_DEPTH,
) -> list[RuntimeSubBlueprintCallPlan]:
    """Build non-executable RuntimePlan call-frame records.

    The recursive dependency and binding audit is authoritative. This function
    snapshots the resolved child interface and parent routes, but does not
    compile child nodes, create a Runner stack or enable call execution.
    """

    parent_path = Path(source_path).resolve(strict=False)
    if not parent_path.exists():
        raise FileNotFoundError(f"SUBBLUEPRINT_CALL_PLAN_SOURCE_MISSING: {parent_path}")

    audit = audit_subblueprint_graph(parent_path, registry, max_depth=max_depth)
    if not audit.ok:
        detail = "; ".join(item.format() for item in audit.errors[:8])
        raise ValueError(f"SUBBLUEPRINT_CALL_PLAN_AUDIT_FAILED: {detail}")

    refs = {str(ref.id): ref for ref in project.subblueprints}
    plans: list[RuntimeSubBlueprintCallPlan] = []
    for node in project.nodes:
        if node.spec != SUBBLUEPRINT_CALL_SPEC:
            continue
        reference_id = str(node.params.get("reference_id", "") or "").strip()
        target = resolve_subblueprint_call_target(project, parent_path, node.id)
        child = load_blueprint_v2(target.child_path)
        input_map = coerce_subblueprint_binding_map(node.params.get("input_bindings", {}))
        output_map = coerce_subblueprint_binding_map(node.params.get("output_bindings", {}))
        ref = refs[reference_id]
        routes = _routes_for_call(project, node.id)
        plans.append(
            RuntimeSubBlueprintCallPlan(
                id=str(node.id),
                source_node=str(node.id),
                parent_project=str(parent_path),
                reference_id=reference_id,
                declared_path=str(ref.path),
                resolved_path=str(target.child_path),
                child_project_name=str(child.name),
                child_entry_node=str(child.entry_node),
                input_bindings=_port_bindings(child.interface.inputs, input_map),
                output_bindings=_port_bindings(child.interface.outputs, output_map),
                max_depth=max(1, int(max_depth)),
                contract=SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT,
                execution_enabled=SUBBLUEPRINT_RUNTIME_CALL_PLAN_EXECUTION_ENABLED,
                **routes,
            )
        )
    return plans


def validate_runtime_subblueprint_call_plan(plan: RuntimePlan) -> list[str]:
    errors: list[str] = []
    if plan.subblueprint_calls and int(plan.schema_version) < RUNTIME_PLAN_SUBBLUEPRINT_CALL_PLAN_VERSION:
        errors.append(
            f"SUBBLUEPRINT_CALL_PLAN_SCHEMA_VERSION: expected >= {RUNTIME_PLAN_SUBBLUEPRINT_CALL_PLAN_VERSION}, got {plan.schema_version}"
        )
    call_ids: set[str] = set()
    endpoint_ids = {node.id for node in plan.nodes} | {item.id for item in plan.subblueprint_calls}
    for item in plan.subblueprint_calls:
        if item.id in call_ids:
            errors.append(f"SUBBLUEPRINT_CALL_PLAN_ID_DUPLICATE: {item.id}")
        call_ids.add(item.id)
        if item.contract != SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT:
            errors.append(f"SUBBLUEPRINT_CALL_PLAN_CONTRACT_INVALID: {item.id} {item.contract}")
        if item.execution_enabled:
            errors.append(f"SUBBLUEPRINT_CALL_PLAN_EXECUTION_MUST_BE_DISABLED: {item.id}")
        if not item.reference_id or not item.resolved_path or not item.child_entry_node:
            errors.append(f"SUBBLUEPRINT_CALL_PLAN_TARGET_INCOMPLETE: {item.id}")
        for route in (
            item.incoming_exec_routes
            + item.success_routes
            + item.failure_routes
            + item.argument_routes
            + item.result_routes
        ):
            if route.src_node not in endpoint_ids:
                errors.append(f"SUBBLUEPRINT_CALL_PLAN_ROUTE_SRC_MISSING: {route.edge_id} {route.src_node}")
            if route.dst_node not in endpoint_ids:
                errors.append(f"SUBBLUEPRINT_CALL_PLAN_ROUTE_DST_MISSING: {route.edge_id} {route.dst_node}")
    if plan.subblueprint_calls and bool(plan.meta.get("subblueprint_call_runtime_enabled", False)):
        errors.append("SUBBLUEPRINT_CALL_PLAN_META_EXECUTION_MUST_BE_DISABLED")
    return errors


def render_runtime_subblueprint_call_plan(plan: RuntimePlan) -> str:
    errors = validate_runtime_subblueprint_call_plan(plan)
    lines = [
        "SubBlueprint Runtime Call Plan Contract v0.1",
        "=============================================",
        f"runtime_plan_schema={plan.schema}",
        f"runtime_plan_schema_version={plan.schema_version}",
        f"contract={SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT}",
        f"execution_enabled={SUBBLUEPRINT_RUNTIME_CALL_PLAN_EXECUTION_ENABLED}",
        f"project={plan.project_name}",
        f"entry_node={plan.entry_node}",
        f"runtime_nodes={len(plan.nodes)} runtime_edges={len(plan.edges)} calls={len(plan.subblueprint_calls)}",
        f"ok={not errors}",
        "",
        "Boundary:",
        "  - Call records snapshot resolved child identity, typed interface bindings and parent routes.",
        "  - Child RuntimePlans are not recursively compiled into this plan.",
        "  - Runner call stack, return stack and cursor transfer remain disabled.",
        "  - Global Watcher Scheduler remains disabled.",
    ]
    if plan.subblueprint_calls:
        lines.extend(["", "Calls:"])
        for item in plan.subblueprint_calls:
            lines.append(
                f"  - {item.id}: ref={item.reference_id} child={item.child_project_name!r} "
                f"entry={item.child_entry_node} inputs={len(item.input_bindings)} outputs={len(item.output_bindings)} "
                f"success_routes={len(item.success_routes)} failure_routes={len(item.failure_routes)}"
            )
    if errors:
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in errors)
    return "\n".join(lines) + "\n"


def write_runtime_subblueprint_call_plan(plan: RuntimePlan, output_dir: str | Path) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_runtime_call_plan.json"
    text_path = output / "subblueprint_runtime_call_plan.txt"
    json_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_runtime_subblueprint_call_plan(plan), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT",
    "SUBBLUEPRINT_RUNTIME_CALL_PLAN_EXECUTION_ENABLED",
    "SUBBLUEPRINT_RUNTIME_CALL_PLAN_MAX_DEPTH",
    "build_runtime_subblueprint_call_plans",
    "validate_runtime_subblueprint_call_plan",
    "render_runtime_subblueprint_call_plan",
    "write_runtime_subblueprint_call_plan",
]
