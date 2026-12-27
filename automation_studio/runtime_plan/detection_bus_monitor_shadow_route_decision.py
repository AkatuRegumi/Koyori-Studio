from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_preflight import DetectionBusPrototype
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import run_minimal_runtime_plan
from .watcher_template_headless_routing import (
    WatcherTemplateHeadlessProbeExecutor,
    prepare_watcher_template_headless_assets,
)

DETECTION_BUS_MONITOR_SHADOW_ROUTE_SCHEMA = "detection_bus_monitor_shadow_route_decision_report_v0_1"
DETECTION_BUS_MONITOR_SHADOW_ROUTE_CONTRACT = "detection_bus_monitor_shadow_route_decision_parity_prototype_v0_1"
DETECTION_BUS_MONITOR_SHADOW_ROUTE_PARITY = "legacy_monitor_detection_bus_shadow_route_parity_v0_1"
DETECTION_BUS_MONITOR_SHADOW_ROUTE_JSON = "detection_bus_monitor_shadow_route_decision.json"
DETECTION_BUS_MONITOR_SHADOW_ROUTE_TXT = "detection_bus_monitor_shadow_route_decision.txt"


def build_detection_bus_monitor_shadow_route_decision(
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

    assets = prepare_watcher_template_headless_assets(root, output_dir=out)
    executor = WatcherTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=root,
        frame=assets["frame"],
        routing_report={
            "schema_version": "detection_bus_monitor_shadow_route_decision_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "detection_bus_v2_monitor_ack_on_legacy_accept_enabled": True,
            "detection_bus_v2_monitor_result_projection_enabled": True,
            "detection_bus_v2_monitor_shadow_route_decision_enabled": True,
            "legacy_monitor_authoritative": True,
            "monitor_routes_from_shadow_decision": False,
            "action_target_consumes_shadow_decision": False,
        },
    )
    run_id = "run_detection_bus_monitor_shadow_route_decision"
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
    shadow_decision = (
        deepcopy(monitor_record.get("shadow_route_decision"))
        if isinstance(monitor_record.get("shadow_route_decision"), dict)
        else {}
    )
    legacy_decision = (
        deepcopy(monitor_record.get("legacy_route_decision"))
        if isinstance(monitor_record.get("legacy_route_decision"), dict)
        else {}
    )
    parity = (
        deepcopy(monitor_record.get("shadow_route_parity"))
        if isinstance(monitor_record.get("shadow_route_parity"), dict)
        else {}
    )
    projection_parity = (
        deepcopy(monitor_record.get("projection_parity"))
        if isinstance(monitor_record.get("projection_parity"), dict)
        else {}
    )

    monitor_output = result.data_outputs.get("monitor_poll", {}) if isinstance(result.data_outputs.get("monitor_poll"), dict) else {}
    output_shadow = (
        monitor_output.get("detection_bus_v2_monitor_shadow_route_decision")
        if isinstance(monitor_output.get("detection_bus_v2_monitor_shadow_route_decision"), dict)
        else {}
    )
    output_legacy = (
        monitor_output.get("detection_bus_v2_monitor_legacy_route_decision")
        if isinstance(monitor_output.get("detection_bus_v2_monitor_legacy_route_decision"), dict)
        else {}
    )
    output_parity = (
        monitor_output.get("detection_bus_v2_monitor_shadow_route_parity")
        if isinstance(monitor_output.get("detection_bus_v2_monitor_shadow_route_parity"), dict)
        else {}
    )
    target = result.action_targets.get("target_from_watcher", {}) if isinstance(result.action_targets.get("target_from_watcher"), dict) else {}
    input_result = result.input_results.get("click_target", {}) if isinstance(result.input_results.get("click_target"), dict) else {}
    final_snapshot = bus.snapshot()

    visited = list(result.visited)
    actual_next_after_monitor = ""
    if "monitor_poll" in visited:
        index = visited.index("monitor_poll")
        if index + 1 < len(visited):
            actual_next_after_monitor = str(visited[index + 1])

    runtime_event_names = [str(item.get("event", "")) for item in runtime_events]
    ordered_lifecycle = all(
        name in runtime_event_names
        for name in (
            "detection_bus_v2_monitor_query_claim",
            "detection_bus_v2_monitor_ack_on_legacy_accept",
            "detection_bus_v2_monitor_result_projection",
            "detection_bus_v2_monitor_shadow_route_decision",
        )
    )
    if ordered_lifecycle:
        ordered_lifecycle = (
            runtime_event_names.index("detection_bus_v2_monitor_query_claim")
            < runtime_event_names.index("detection_bus_v2_monitor_ack_on_legacy_accept")
            < runtime_event_names.index("detection_bus_v2_monitor_result_projection")
            < runtime_event_names.index("detection_bus_v2_monitor_shadow_route_decision")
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
    if shadow_decision.get("schema_version") != "detection_bus_monitor_shadow_route_decision_v0_1":
        errors.append("shadow route decision schema mismatch")
    if parity.get("contract") != DETECTION_BUS_MONITOR_SHADOW_ROUTE_PARITY:
        errors.append("shadow route parity contract mismatch")
    if not bool(parity.get("matched", False)):
        errors.append(f"shadow route parity mismatch: {parity.get('failed_fields', [])}")
    if int(parity.get("passed", 0) or 0) != 13 or int(parity.get("total", 0) or 0) != 13:
        errors.append("shadow route parity must be 13/13")
    if not bool(projection_parity.get("matched", False)):
        errors.append("Monitor result projection prerequisite parity must remain matched")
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
    if str(shadow_decision.get("selected_dst_node", "")) != "target_from_watcher":
        errors.append("shadow route must predict target_from_watcher")
    if str(legacy_decision.get("selected_dst_node", "")) != "target_from_watcher":
        errors.append("legacy route decision must select target_from_watcher")
    if actual_next_after_monitor != "target_from_watcher":
        errors.append("actual legacy route after monitor_poll must remain target_from_watcher")
    if output_shadow != shadow_decision or output_legacy != legacy_decision or output_parity != parity:
        errors.append("Monitor output shadow route artifacts must match the recorded artifacts")
    if not shadow_isolated:
        errors.append("shadow route decision must be structurally isolated from legacy route decision")
    if not ordered_lifecycle:
        errors.append("DetectionBus Monitor lifecycle event order is invalid")
    if not target:
        errors.append("legacy ActionTarget route must still create a target")
    if str(input_result.get("backend", "")) != "dry_run":
        errors.append("legacy input route must remain dry_run")

    return {
        "schema_version": DETECTION_BUS_MONITOR_SHADOW_ROUTE_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_SHADOW_ROUTE_CONTRACT,
        "parity_contract": DETECTION_BUS_MONITOR_SHADOW_ROUTE_PARITY,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(runtime_plan, "project_name", "")),
        "project_root": str(root),
        "run_id": result.run_id,
        "visited": visited,
        "actual_next_after_monitor": actual_next_after_monitor,
        "monitor_shadow_route_result_count": len(monitor_records),
        "monitor_shadow_route_record": monitor_record,
        "shadow_route_decision": shadow_decision,
        "legacy_route_decision": legacy_decision,
        "shadow_route_parity": parity,
        "projection_parity": projection_parity,
        "shadow_route_isolated_from_legacy": shadow_isolated,
        "runtime_event_order_valid": ordered_lifecycle,
        "runtime_events": runtime_events,
        "detection_bus_snapshot": dict(final_snapshot),
        "legacy_monitor_output": dict(monitor_output),
        "legacy_action_target": dict(target),
        "legacy_input_result": dict(input_result),
        "runtime_integration_enabled": True,
        "monitor_queries_detection_bus": True,
        "monitor_claims_detection_bus": True,
        "detection_bus_ack_enabled": True,
        "monitor_result_projection_enabled": True,
        "monitor_shadow_route_decision_enabled": True,
        "shadow_route_read_only": True,
        "shadow_route_authoritative": False,
        "shadow_route_applied": False,
        "monitor_routes_from_shadow_decision": False,
        "action_target_consumes_shadow_decision": False,
        "legacy_monitor_authoritative": True,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "errors": errors,
        "boundary": [
            "The shadow route is calculated only from the read-only DetectionBus Monitor result projection.",
            "The legacy Monitor outcome and outgoing exec edge remain the only authoritative runtime route.",
            "Shadow route parity failures are observable only and cannot mutate current, pending nodes or ActionTarget inputs.",
            "The shadow decision is deep-copied into debug outputs and never applied.",
            "No RuntimePlan schema change and no real input dispatch.",
        ],
    }


def check_detection_bus_monitor_shadow_route_decision(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_SHADOW_ROUTE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_SHADOW_ROUTE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("parity_contract") != DETECTION_BUS_MONITOR_SHADOW_ROUTE_PARITY:
        errors.append("parity contract mismatch")
    if not bool(payload.get("monitor_shadow_route_decision_enabled", False)):
        errors.append("Monitor shadow route decision must be enabled")
    if not bool(payload.get("shadow_route_read_only", False)):
        errors.append("shadow route must be read-only")
    if bool(payload.get("shadow_route_authoritative", True)):
        errors.append("shadow route must not be authoritative")
    if bool(payload.get("shadow_route_applied", True)):
        errors.append("shadow route must not be applied")
    if bool(payload.get("monitor_routes_from_shadow_decision", True)):
        errors.append("Monitor must not route from shadow decision in V4.30.5")
    if bool(payload.get("action_target_consumes_shadow_decision", True)):
        errors.append("ActionTarget must not consume shadow decision in V4.30.5")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor route must remain authoritative")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must be false")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_shadow_route_decision(payload: dict[str, Any]) -> str:
    shadow = payload.get("shadow_route_decision") if isinstance(payload.get("shadow_route_decision"), dict) else {}
    legacy = payload.get("legacy_route_decision") if isinstance(payload.get("legacy_route_decision"), dict) else {}
    parity = payload.get("shadow_route_parity") if isinstance(payload.get("shadow_route_parity"), dict) else {}
    snapshot = payload.get("detection_bus_snapshot") if isinstance(payload.get("detection_bus_snapshot"), dict) else {}
    lines = [
        "DetectionBus Monitor Shadow Route Decision / Parity Prototype",
        "============================================================",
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
        "Shadow route:",
        f"  outcome={shadow.get('outcome')} edge={shadow.get('selected_edge_id')}",
        f"  src_port={shadow.get('selected_src_port')} dst={shadow.get('selected_dst_node')}:{shadow.get('selected_dst_port')}",
        f"  route_available={shadow.get('route_available')} candidates={shadow.get('candidate_edge_count')} ambiguous={shadow.get('ambiguous')}",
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
        f"  input_backend={(payload.get('legacy_input_result') or {}).get('backend', '-')}",
    ]
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_shadow_route_decision(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_SHADOW_ROUTE_JSON
    txt_path = out / DETECTION_BUS_MONITOR_SHADOW_ROUTE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_shadow_route_decision(payload), encoding="utf-8")
    return json_path, txt_path
