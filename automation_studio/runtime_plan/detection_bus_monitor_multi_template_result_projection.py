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

DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_SCHEMA = (
    "detection_bus_monitor_multi_template_result_projection_report_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_CONTRACT = (
    "detection_bus_monitor_multi_template_result_projection_parity_prototype_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_PARITY = (
    "legacy_multi_template_watcher_result_detection_bus_projection_parity_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_JSON = (
    "detection_bus_monitor_multi_template_result_projection.json"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_TXT = (
    "detection_bus_monitor_multi_template_result_projection.txt"
)

_WATCHER_NODE = "watch_multi_template"
_MONITOR_NODE = "monitor_poll"
_TARGET_NODE = "target_from_watcher"
_INPUT_NODE = "click_target"
_EXPECTED_TEMPLATE = "target_button"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return deepcopy(value) if isinstance(value, list) else []


def build_detection_bus_monitor_multi_template_result_projection(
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
            "schema_version": "detection_bus_monitor_multi_template_result_projection_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "detection_bus_v2_monitor_ack_on_legacy_accept_enabled": True,
            "selected_template_identity_gate_enabled": True,
            "detection_bus_v2_monitor_result_projection_enabled": True,
            "legacy_monitor_authoritative": True,
            "monitor_routes_from_projection": False,
            "action_target_consumes_projection": False,
        },
    )
    run_id = "run_detection_bus_monitor_multi_template_result_projection"
    control = create_run_control(run_id=run_id)
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000)
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=control,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
    )

    legacy_candidates = [
        dict(item)
        for item in result.detection_events
        if str(item.get("source_node", "")) == _WATCHER_NODE
        and str(item.get("source_type", "")) == "watcher"
        and str(item.get("result_type", "")) == "watcher_multi_template_match"
    ]
    bus_events = [
        dict(item)
        for item in result.detection_bus_v2_events
        if str(item.get("source_node", "")) == _WATCHER_NODE
        and str(item.get("source_op", "")) == "watcher_multi_template_match"
    ]
    monitor_records = [dict(item) for item in result.detection_bus_v2_monitor_results]
    bus_event = bus_events[0] if bus_events else {}
    bus_payload = _dict(bus_event.get("payload"))
    linked_legacy_id = str(bus_payload.get("legacy_event_id", "") or "")
    legacy_events = [
        item for item in legacy_candidates if str(item.get("event_id", "")) == linked_legacy_id
    ]
    legacy_event = legacy_events[0] if legacy_events else {}
    monitor_record = monitor_records[0] if monitor_records else {}
    projection = deepcopy(_dict(monitor_record.get("projected_monitor_result")))
    parity = deepcopy(_dict(monitor_record.get("projection_parity")))

    monitor_output = _dict(result.data_outputs.get(_MONITOR_NODE))
    legacy_result = _dict(monitor_output.get("result"))
    projected_output = _dict(monitor_output.get("detection_bus_v2_monitor_projection"))
    target = _dict(result.action_targets.get(_TARGET_NODE))
    input_result = _dict(result.input_results.get(_INPUT_NODE))
    final_snapshot = bus.snapshot()

    projection_isolated = bool(
        projection
        and projected_output
        and projection is not legacy_result
        and projection.get("point") is not legacy_result.get("point")
        and projection.get("box") is not legacy_result.get("box")
        and projection.get("candidates") is not legacy_result.get("candidates")
    )

    errors: list[str] = []
    if not result.ok:
        errors.append(f"runtime failed: {result.error or '-'}")
    if len(legacy_events) != 1:
        errors.append(f"legacy multi-template event count must be 1, got {len(legacy_events)}")
    if len(bus_events) != 1:
        errors.append(f"DetectionBus multi-template event count must be 1, got {len(bus_events)}")
    if len(monitor_records) != 1:
        errors.append(f"DetectionBus monitor projection result count must be 1, got {len(monitor_records)}")
    if projection.get("schema_version") != "detection_bus_monitor_result_projection_v0_1":
        errors.append("projected Monitor result schema mismatch")
    if projection.get("projection_variant") != "multi_template":
        errors.append("projected Monitor result must use multi_template variant")
    if parity.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_PARITY:
        errors.append("multi-template projection parity contract mismatch")
    if not bool(parity.get("matched", False)):
        errors.append(f"multi-template projection parity mismatch: {parity.get('failed_fields', [])}")
    if int(parity.get("total", 0) or 0) != 28:
        errors.append(f"multi-template projection parity total must be 28, got {parity.get('total')}")
    if int(final_snapshot.get("claimed_event_count", 0) or 0) != 1:
        errors.append("DetectionBus claimed event count must be 1")
    if int(final_snapshot.get("acked_event_count", 0) or 0) != 1:
        errors.append("DetectionBus acked event count must be 1")
    if not bool(projection.get("read_only", False)):
        errors.append("projection must be marked read_only")
    if bool(projection.get("authoritative", True)):
        errors.append("projection must remain non-authoritative")
    if bool(projection.get("routing_enabled", True)):
        errors.append("projection routing must remain disabled")
    if bool(projection.get("action_target_consumption_enabled", True)):
        errors.append("ActionTarget projection consumption must remain disabled")
    if not projection_isolated:
        errors.append("projection must be structurally isolated from legacy watcher_result")
    if projected_output != projection:
        errors.append("Monitor output projection must match the recorded projection")
    if str(projection.get("matched_template", "")) != _EXPECTED_TEMPLATE:
        errors.append("projection must preserve the selected template")
    if int(projection.get("matched_index", -1) or -1) != 1:
        errors.append("projection must preserve the selected template index")
    if str(projection.get("selection_mode", "")) != "priority_then_score":
        errors.append("projection must preserve the selection mode")
    if int(projection.get("template_priority", 0) or 0) != 50:
        errors.append("projection must preserve the selected template priority")
    if int(projection.get("candidate_count", 0) or 0) != 3:
        errors.append("projection must preserve candidate_count=3")
    if len(_list(projection.get("candidates"))) != 3:
        errors.append("projection must preserve the complete candidate summary")
    if not bool(monitor_output.get("event_found", False)):
        errors.append("legacy Monitor route must remain successful")
    if not bool(monitor_output.get("consumption_accepted", False)):
        errors.append("legacy Monitor consumption must remain accepted")
    if not target:
        errors.append("legacy ActionTarget route must still create a target")
    if str(input_result.get("backend", "")) != "dry_run":
        errors.append("legacy input route must remain dry_run")

    return {
        "schema_version": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_CONTRACT,
        "parity_contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_PARITY,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(runtime_plan, "project_name", "")),
        "project_root": str(root),
        "run_id": result.run_id,
        "visited": list(result.visited),
        "legacy_event_count": len(legacy_events),
        "detection_bus_event_count": len(bus_events),
        "monitor_projection_result_count": len(monitor_records),
        "legacy_event": legacy_event,
        "detection_bus_event": bus_event,
        "monitor_projection_record": monitor_record,
        "projected_monitor_result": projection,
        "projection_parity": parity,
        "projection_isolated_from_legacy": projection_isolated,
        "detection_bus_snapshot": dict(final_snapshot),
        "selected_template": str(projection.get("matched_template", "")),
        "selected_index": int(projection.get("matched_index", -1) or -1),
        "selection_mode": str(projection.get("selection_mode", "")),
        "selected_priority": int(projection.get("template_priority", 0) or 0),
        "candidate_count": int(projection.get("candidate_count", 0) or 0),
        "candidate_summary": _list(projection.get("candidates")),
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
        "projection_read_only": True,
        "projection_authoritative": False,
        "monitor_routes_from_projection": False,
        "action_target_consumes_projection": False,
        "legacy_monitor_authoritative": True,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "errors": errors,
        "boundary": [
            "The multi-template projection is built only from the DetectionBus envelope, claim and guarded ack lifecycle.",
            "Selected template, matched index, selection mode, selected priority and the complete candidate summary are preserved.",
            "The projection is read-only, non-authoritative and structurally separate from legacy watcher_result.",
            "Legacy monitor.poll_once routing, ActionTarget and dry-run input remain authoritative.",
            "Projection parity failures are observable only and cannot change routing.",
            "No controlled route, RuntimePlan schema change or real input dispatch.",
        ],
    }


def check_detection_bus_monitor_multi_template_result_projection(
    payload: dict[str, Any],
) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("parity_contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_PARITY:
        errors.append("parity contract mismatch")
    if not bool(payload.get("watcher_multi_template_publish_enabled", False)):
        errors.append("watcher.multi_template_match DetectionBus publish must be enabled")
    if not bool(payload.get("monitor_queries_multi_template_detection_bus", False)):
        errors.append("Monitor multi-template DetectionBus query must be enabled")
    if not bool(payload.get("monitor_claims_multi_template_detection_bus", False)):
        errors.append("Monitor multi-template DetectionBus claim must be enabled")
    if not bool(payload.get("detection_bus_ack_enabled", False)):
        errors.append("DetectionBus multi-template ack must be enabled")
    if not bool(payload.get("selected_template_identity_gate_enabled", False)):
        errors.append("selected-template identity gate must be enabled")
    if not bool(payload.get("monitor_result_projection_enabled", False)):
        errors.append("multi-template Monitor result projection must be enabled")
    if not bool(payload.get("projection_read_only", False)):
        errors.append("projection must be read-only")
    if bool(payload.get("projection_authoritative", True)):
        errors.append("projection must not be authoritative")
    if bool(payload.get("monitor_routes_from_projection", True)):
        errors.append("Monitor must not route from projection in V4.31.3")
    if bool(payload.get("action_target_consumes_projection", True)):
        errors.append("ActionTarget must not consume projection in V4.31.3")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor route must remain authoritative")
    if bool(payload.get("controlled_route_enabled", True)):
        errors.append("controlled routing must remain disabled in V4.31.3")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must be false")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_multi_template_result_projection(
    payload: dict[str, Any],
) -> str:
    projection = _dict(payload.get("projected_monitor_result"))
    parity = _dict(payload.get("projection_parity"))
    snapshot = _dict(payload.get("detection_bus_snapshot"))
    point = _dict(projection.get("point"))
    candidates = _list(projection.get("candidates"))
    lines = [
        "DetectionBus Monitor Multi-template Result Projection / Parity Prototype",
        "========================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Parity contract: {payload.get('parity_contract')}",
        f"OK: {payload.get('ok')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Projection read-only: {payload.get('projection_read_only')}",
        f"Projection authoritative: {payload.get('projection_authoritative')}",
        f"Monitor routes from projection: {payload.get('monitor_routes_from_projection')}",
        f"ActionTarget consumes projection: {payload.get('action_target_consumes_projection')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Projected multi-template Monitor result:",
        f"  event_id={projection.get('event_id')} legacy_event_id={projection.get('legacy_event_id')}",
        f"  source={projection.get('source')} node={projection.get('source_node')} op={projection.get('source_op')}",
        f"  event_found={projection.get('event_found')} matched={projection.get('matched')}",
        f"  selected_template={projection.get('matched_template')} index={projection.get('matched_index')}",
        f"  selection_mode={projection.get('selection_mode')} priority={projection.get('template_priority')}",
        f"  candidate_count={projection.get('candidate_count')} summary_items={len(candidates)}",
        f"  score={projection.get('score')} threshold={projection.get('threshold')}",
        f"  point=({point.get('x')},{point.get('y')}) coordinate_space={projection.get('coordinate_space')}",
        f"  claimed={projection.get('claimed')} acked={projection.get('acked')} ack_status={projection.get('ack_status')}",
        f"  consumption_accepted={projection.get('consumption_accepted')}",
        f"  isolated_from_legacy={payload.get('projection_isolated_from_legacy')}",
        "",
        "Projection parity:",
        f"  matched={parity.get('matched')} passed={parity.get('passed')}/{parity.get('total')}",
        f"  failed_fields={parity.get('failed_fields')}",
        "",
        "Bus lifecycle:",
        f"  events={snapshot.get('event_count')} claimed={snapshot.get('claimed_event_count')} acked={snapshot.get('acked_event_count')}",
        "",
        "Legacy route:",
        f"  monitor_event_found={_dict(payload.get('legacy_monitor_output')).get('event_found')}",
        f"  monitor_consumption_accepted={_dict(payload.get('legacy_monitor_output')).get('consumption_accepted')}",
        f"  action_target_exists={bool(payload.get('legacy_action_target'))}",
        f"  input_backend={_dict(payload.get('legacy_input_result')).get('backend', '-')}",
    ]
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_multi_template_result_projection(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_JSON
    txt_path = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_multi_template_result_projection(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
