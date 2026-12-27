from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_preflight import DetectionBusPrototype
from .headless_multi_template_action_target import prepare_headless_multi_template_action_target_assets
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import run_minimal_runtime_plan
from .watcher_multi_template_headless_routing import WatcherMultiTemplateHeadlessProbeExecutor

DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SCHEMA = (
    "detection_bus_monitor_multi_template_shadow_route_decision_report_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_CONTRACT = (
    "detection_bus_monitor_multi_template_shadow_route_decision_parity_prototype_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY = (
    "legacy_multi_template_monitor_detection_bus_shadow_route_parity_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_JSON = (
    "detection_bus_monitor_multi_template_shadow_route_decision.json"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_TXT = (
    "detection_bus_monitor_multi_template_shadow_route_decision.txt"
)

_MONITOR_NODE = "monitor_poll"
_TARGET_NODE = "target_from_watcher"
_INPUT_NODE = "click_target"
_EXPECTED_TEMPLATE = "target_button"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def build_detection_bus_monitor_multi_template_shadow_route_decision(
    *,
    plan: RuntimePlan,
    project_root: str | Path,
    project_path: str | Path = "",
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
) -> dict[str, Any]:
    root = Path(project_root).resolve()
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings["event_ttl_ms"] = 1000
    runtime_plan.settings["event_max_age_ms"] = 1000

    assets = prepare_headless_multi_template_action_target_assets(root)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=root,
        frame=assets["frame"],
        routing_report={
            "schema_version": "detection_bus_monitor_multi_template_shadow_route_decision_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "detection_bus_v2_monitor_ack_on_legacy_accept_enabled": True,
            "selected_template_identity_gate_enabled": True,
            "detection_bus_v2_monitor_result_projection_enabled": True,
            "detection_bus_v2_monitor_shadow_route_decision_enabled": True,
            "legacy_monitor_authoritative": True,
            "monitor_routes_from_shadow_decision": False,
            "action_target_consumes_shadow_decision": False,
        },
    )
    run_id = "run_detection_bus_monitor_multi_template_shadow_route_decision"
    control = create_run_control(run_id=run_id)
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000)
    runtime_events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=control,
        runtime_event_callback=runtime_events.append,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
        detection_bus_v2_monitor_shadow_route_decision=True,
    )

    monitor_records = [dict(item) for item in result.detection_bus_v2_monitor_results]
    monitor_record = monitor_records[0] if monitor_records else {}
    projection = deepcopy(_dict(monitor_record.get("projected_monitor_result")))
    projection_parity = deepcopy(_dict(monitor_record.get("projection_parity")))
    shadow_decision = deepcopy(_dict(monitor_record.get("shadow_route_decision")))
    legacy_decision = deepcopy(_dict(monitor_record.get("legacy_route_decision")))
    parity = deepcopy(_dict(monitor_record.get("shadow_route_parity")))

    monitor_output = _dict(result.data_outputs.get(_MONITOR_NODE))
    output_shadow = _dict(monitor_output.get("detection_bus_v2_monitor_shadow_route_decision"))
    output_legacy = _dict(monitor_output.get("detection_bus_v2_monitor_legacy_route_decision"))
    output_parity = _dict(monitor_output.get("detection_bus_v2_monitor_shadow_route_parity"))
    target = _dict(result.action_targets.get(_TARGET_NODE))
    input_result = _dict(result.input_results.get(_INPUT_NODE))
    final_snapshot = bus.snapshot()

    visited = list(result.visited)
    actual_next_after_monitor = ""
    if _MONITOR_NODE in visited:
        index = visited.index(_MONITOR_NODE)
        if index + 1 < len(visited):
            actual_next_after_monitor = str(visited[index + 1])

    runtime_event_names = [str(item.get("event", "")) for item in runtime_events]
    lifecycle = (
        "detection_bus_v2_monitor_query_claim",
        "detection_bus_v2_monitor_ack_on_legacy_accept",
        "detection_bus_v2_monitor_result_projection",
        "detection_bus_v2_monitor_shadow_route_decision",
    )
    ordered_lifecycle = all(name in runtime_event_names for name in lifecycle)
    if ordered_lifecycle:
        ordered_lifecycle = all(
            runtime_event_names.index(lifecycle[index])
            < runtime_event_names.index(lifecycle[index + 1])
            for index in range(len(lifecycle) - 1)
        )

    shadow_isolated = bool(
        shadow_decision
        and output_shadow
        and shadow_decision is not legacy_decision
        and shadow_decision.get("selected_edge") is not legacy_decision.get("selected_edge")
    )

    errors: list[str] = []
    if not result.ok:
        errors.append(f"runtime failed: {result.error or '-'}")
    if len(monitor_records) != 1:
        errors.append(f"DetectionBus monitor result count must be 1, got {len(monitor_records)}")
    if projection.get("projection_variant") != "multi_template":
        errors.append("shadow route prerequisite projection must use multi_template variant")
    if str(projection.get("matched_template", "")) != _EXPECTED_TEMPLATE:
        errors.append("shadow route prerequisite must preserve selected template")
    if int(projection.get("matched_index", -1) or -1) != 1:
        errors.append("shadow route prerequisite must preserve selected template index")
    if not bool(projection_parity.get("matched", False)):
        errors.append(f"multi-template projection parity mismatch: {projection_parity.get('failed_fields', [])}")
    if int(projection_parity.get("passed", 0) or 0) != 28 or int(projection_parity.get("total", 0) or 0) != 28:
        errors.append("multi-template projection parity must be 28/28")
    if shadow_decision.get("schema_version") != "detection_bus_monitor_shadow_route_decision_v0_1":
        errors.append("shadow route decision schema mismatch")
    if str(shadow_decision.get("projection_variant", "")) != "multi_template":
        errors.append("shadow route decision must record multi_template projection variant")
    if str(shadow_decision.get("projection_matched_template", "")) != _EXPECTED_TEMPLATE:
        errors.append("shadow route decision must preserve selected-template provenance")
    if parity.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY:
        errors.append("multi-template shadow route parity contract mismatch")
    if not bool(parity.get("matched", False)):
        errors.append(f"multi-template shadow route parity mismatch: {parity.get('failed_fields', [])}")
    if int(parity.get("passed", 0) or 0) != 13 or int(parity.get("total", 0) or 0) != 13:
        errors.append("multi-template shadow route parity must be 13/13")
    if int(final_snapshot.get("claimed_event_count", 0) or 0) != 1:
        errors.append("DetectionBus claimed event count must be 1")
    if int(final_snapshot.get("acked_event_count", 0) or 0) != 1:
        errors.append("DetectionBus acked event count must be 1")
    if not bool(shadow_decision.get("read_only", False)):
        errors.append("shadow route decision must be marked read_only")
    if bool(shadow_decision.get("authoritative", True)):
        errors.append("shadow route decision must remain non-authoritative")
    if bool(shadow_decision.get("route_applied", True)):
        errors.append("shadow route decision must never be applied")
    if bool(shadow_decision.get("routing_enabled", True)):
        errors.append("shadow routing must remain disabled")
    if bool(shadow_decision.get("action_target_consumption_enabled", True)):
        errors.append("ActionTarget shadow-decision consumption must remain disabled")
    if str(shadow_decision.get("selected_edge_id", "")) != "e_poll_target":
        errors.append("multi-template shadow route must predict e_poll_target")
    if str(shadow_decision.get("selected_dst_node", "")) != _TARGET_NODE:
        errors.append("multi-template shadow route must predict target_from_watcher")
    if str(legacy_decision.get("selected_dst_node", "")) != _TARGET_NODE:
        errors.append("legacy route decision must select target_from_watcher")
    if actual_next_after_monitor != _TARGET_NODE:
        errors.append("actual legacy route after monitor_poll must remain target_from_watcher")
    if output_shadow != shadow_decision or output_legacy != legacy_decision or output_parity != parity:
        errors.append("Monitor output shadow route artifacts must match the recorded artifacts")
    if not shadow_isolated:
        errors.append("shadow route decision must be structurally isolated from legacy route decision")
    if not ordered_lifecycle:
        errors.append("DetectionBus multi-template Monitor lifecycle event order is invalid")
    if not target:
        errors.append("legacy ActionTarget route must still create a target")
    if str(input_result.get("backend", "")) != "dry_run":
        errors.append("legacy input route must remain dry_run")

    return {
        "schema_version": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_CONTRACT,
        "parity_contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(runtime_plan, "project_name", "")),
        "project_root": str(root),
        "run_id": result.run_id,
        "visited": visited,
        "actual_next_after_monitor": actual_next_after_monitor,
        "monitor_shadow_route_result_count": len(monitor_records),
        "monitor_shadow_route_record": monitor_record,
        "projected_monitor_result": projection,
        "projection_parity": projection_parity,
        "shadow_route_decision": shadow_decision,
        "legacy_route_decision": legacy_decision,
        "shadow_route_parity": parity,
        "shadow_route_isolated_from_legacy": shadow_isolated,
        "runtime_event_order_valid": ordered_lifecycle,
        "runtime_events": runtime_events,
        "detection_bus_snapshot": dict(final_snapshot),
        "selected_template": str(projection.get("matched_template", "")),
        "selected_index": int(projection.get("matched_index", -1) or -1),
        "selection_mode": str(projection.get("selection_mode", "")),
        "selected_priority": int(projection.get("template_priority", 0) or 0),
        "candidate_count": int(projection.get("candidate_count", 0) or 0),
        "legacy_monitor_output": dict(monitor_output),
        "legacy_action_target": dict(target),
        "legacy_input_result": dict(input_result),
        "runtime_integration_enabled": True,
        "watcher_multi_template_publish_enabled": True,
        "monitor_queries_multi_template_detection_bus": True,
        "monitor_claims_multi_template_detection_bus": True,
        "detection_bus_ack_enabled": True,
        "selected_template_identity_gate_enabled": True,
        "monitor_result_projection_enabled": True,
        "monitor_shadow_route_decision_enabled": True,
        "shadow_route_read_only": True,
        "shadow_route_authoritative": False,
        "shadow_route_applied": False,
        "monitor_routes_from_shadow_decision": False,
        "action_target_consumes_shadow_decision": False,
        "legacy_monitor_authoritative": True,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "errors": errors,
        "boundary": [
            "The multi-template shadow route is calculated only from the read-only DetectionBus Monitor projection.",
            "Selected-template and candidate metadata remain projection provenance and cannot drive ActionTarget data.",
            "The legacy Monitor outcome and outgoing exec edge remain the only authoritative runtime route.",
            "Shadow route parity failures are observable only and cannot mutate current, pending nodes or ActionTarget inputs.",
            "The shadow decision is deep-copied into debug outputs and never applied.",
            "No controlled route, RuntimePlan schema change or real input dispatch.",
        ],
    }


def check_detection_bus_monitor_multi_template_shadow_route_decision(
    payload: dict[str, Any],
) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("parity_contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY:
        errors.append("parity contract mismatch")
    if not bool(payload.get("monitor_shadow_route_decision_enabled", False)):
        errors.append("multi-template Monitor shadow route decision must be enabled")
    if not bool(payload.get("shadow_route_read_only", False)):
        errors.append("shadow route must be read-only")
    if bool(payload.get("shadow_route_authoritative", True)):
        errors.append("shadow route must not be authoritative")
    if bool(payload.get("shadow_route_applied", True)):
        errors.append("shadow route must not be applied")
    if bool(payload.get("monitor_routes_from_shadow_decision", True)):
        errors.append("Monitor must not route from multi-template shadow decision in V4.31.4")
    if bool(payload.get("action_target_consumes_shadow_decision", True)):
        errors.append("ActionTarget must not consume multi-template shadow decision in V4.31.4")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor route must remain authoritative")
    if bool(payload.get("controlled_route_enabled", True)):
        errors.append("controlled routing must remain disabled in V4.31.4")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must be false")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_multi_template_shadow_route_decision(
    payload: dict[str, Any],
) -> str:
    projection = _dict(payload.get("projected_monitor_result"))
    projection_parity = _dict(payload.get("projection_parity"))
    shadow = _dict(payload.get("shadow_route_decision"))
    legacy = _dict(payload.get("legacy_route_decision"))
    parity = _dict(payload.get("shadow_route_parity"))
    snapshot = _dict(payload.get("detection_bus_snapshot"))
    lines = [
        "DetectionBus Monitor Multi-template Shadow Route Decision / Parity Prototype",
        "========================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Parity contract: {payload.get('parity_contract')}",
        f"OK: {payload.get('ok')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Shadow route read-only: {payload.get('shadow_route_read_only')}",
        f"Shadow route authoritative: {payload.get('shadow_route_authoritative')}",
        f"Shadow route applied: {payload.get('shadow_route_applied')}",
        f"Monitor routes from shadow: {payload.get('monitor_routes_from_shadow_decision')}",
        f"ActionTarget consumes shadow: {payload.get('action_target_consumes_shadow_decision')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Multi-template projection prerequisite:",
        f"  selected_template={projection.get('matched_template')} index={projection.get('matched_index')}",
        f"  selection_mode={projection.get('selection_mode')} priority={projection.get('template_priority')}",
        f"  candidate_count={projection.get('candidate_count')}",
        f"  parity={projection_parity.get('passed')}/{projection_parity.get('total')} matched={projection_parity.get('matched')}",
        "",
        "Shadow route:",
        f"  outcome={shadow.get('outcome')} edge={shadow.get('selected_edge_id')}",
        f"  src_port={shadow.get('selected_src_port')} dst={shadow.get('selected_dst_node')}:{shadow.get('selected_dst_port')}",
        f"  route_available={shadow.get('route_available')} candidates={shadow.get('candidate_edge_count')} ambiguous={shadow.get('ambiguous')}",
        f"  projection_variant={shadow.get('projection_variant')} selected_template={shadow.get('projection_matched_template')}",
        "",
        "Legacy route:",
        f"  outcome={legacy.get('outcome')} edge={legacy.get('selected_edge_id')}",
        f"  src_port={legacy.get('selected_src_port')} dst={legacy.get('selected_dst_node')}:{legacy.get('selected_dst_port')}",
        f"  actual_next_after_monitor={payload.get('actual_next_after_monitor')}",
        "",
        "Shadow route parity:",
        f"  matched={parity.get('matched')} passed={parity.get('passed')}/{parity.get('total')}",
        f"  failed_fields={parity.get('failed_fields')}",
        f"  isolated_from_legacy={payload.get('shadow_route_isolated_from_legacy')}",
        f"  lifecycle_order_valid={payload.get('runtime_event_order_valid')}",
        "",
        "Bus lifecycle:",
        f"  events={snapshot.get('event_count')} claimed={snapshot.get('claimed_event_count')} acked={snapshot.get('acked_event_count')}",
        "",
        "Legacy execution:",
        f"  action_target_exists={bool(payload.get('legacy_action_target'))}",
        f"  input_backend={_dict(payload.get('legacy_input_result')).get('backend', '-')}",
    ]
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_multi_template_shadow_route_decision(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_JSON
    txt_path = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_multi_template_shadow_route_decision(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
