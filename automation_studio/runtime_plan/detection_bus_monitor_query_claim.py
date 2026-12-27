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

DETECTION_BUS_MONITOR_QUERY_CLAIM_SCHEMA = "detection_bus_monitor_query_claim_report_v0_1"
DETECTION_BUS_MONITOR_QUERY_CLAIM_CONTRACT = "detection_bus_monitor_query_single_claim_prototype_v0_1"
DETECTION_BUS_MONITOR_QUERY_CLAIM_PARITY = "legacy_monitor_detection_bus_claim_parity_v0_1"
DETECTION_BUS_MONITOR_QUERY_CLAIM_JSON = "detection_bus_monitor_query_claim.json"
DETECTION_BUS_MONITOR_QUERY_CLAIM_TXT = "detection_bus_monitor_query_claim.txt"


def _parity(
    *,
    legacy_event: dict[str, Any],
    bus_event: dict[str, Any],
    monitor_record: dict[str, Any],
) -> dict[str, Any]:
    query = monitor_record.get("query") if isinstance(monitor_record.get("query"), dict) else {}
    candidate = monitor_record.get("candidate") if isinstance(monitor_record.get("candidate"), dict) else {}
    claim = monitor_record.get("claim") if isinstance(monitor_record.get("claim"), dict) else {}
    payload = bus_event.get("payload") if isinstance(bus_event.get("payload"), dict) else {}
    checks = {
        "legacy_and_bus_event_found": bool(monitor_record.get("legacy_event_found", False))
        and bool(monitor_record.get("detection_bus_event_found", False)),
        "event_found_parity": bool(monitor_record.get("event_found_parity", False)),
        "single_query_candidate": int(query.get("candidate_count", 0) or 0) == 1,
        "candidate_event_id": str(candidate.get("event_id", "")) == str(bus_event.get("event_id", "")),
        "claim_succeeded": bool(claim.get("ok", False)) and str(claim.get("reason", "")) == "claimed",
        "claim_event_id": str(claim.get("event_id", "")) == str(bus_event.get("event_id", "")),
        "claim_consumer": str(claim.get("consumer_id", "")) == "monitor:monitor_poll",
        "run_id": str(claim.get("run_id", "")) == str(bus_event.get("run_id", "")),
        "scope": str(claim.get("scope", "")) == str(bus_event.get("scope", "")),
        "legacy_provenance": str(payload.get("legacy_event_id", "")) == str(legacy_event.get("event_id", "")),
    }
    return {
        "schema_version": "detection_bus_monitor_query_claim_parity_result_v0_1",
        "contract": DETECTION_BUS_MONITOR_QUERY_CLAIM_PARITY,
        "matched": all(checks.values()),
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_fields": [key for key, value in checks.items() if not value],
    }


def build_detection_bus_monitor_query_claim(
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
            "schema_version": "detection_bus_monitor_query_claim_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "legacy_monitor_authoritative": True,
            "action_target_consumes_detection_bus": False,
        },
    )
    run_id = "run_detection_bus_monitor_query_claim"
    control = create_run_control(run_id=run_id)
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000)
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=control,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_query_claim=True,
    )

    legacy_candidates = [
        dict(item)
        for item in result.detection_events
        if str(item.get("source_node", "")) == "watch_template"
        and str(item.get("source_type", "")) == "watcher"
        and str(item.get("result_type", "")) == "watcher_template_match"
    ]
    bus_events = [dict(item) for item in result.detection_bus_v2_events]
    monitor_records = [dict(item) for item in result.detection_bus_v2_monitor_results]
    bus_event = bus_events[0] if bus_events else {}
    bus_payload = bus_event.get("payload") if isinstance(bus_event.get("payload"), dict) else {}
    linked_legacy_id = str(bus_payload.get("legacy_event_id", "") or "")
    legacy_events = [item for item in legacy_candidates if str(item.get("event_id", "")) == linked_legacy_id]
    legacy_event = legacy_events[0] if legacy_events else {}
    monitor_record = monitor_records[0] if monitor_records else {}
    parity = _parity(legacy_event=legacy_event, bus_event=bus_event, monitor_record=monitor_record)

    monitor_output = result.data_outputs.get("monitor_poll", {}) if isinstance(result.data_outputs.get("monitor_poll"), dict) else {}
    target = result.action_targets.get("target_from_watcher", {}) if isinstance(result.action_targets.get("target_from_watcher"), dict) else {}
    input_result = result.input_results.get("click_target", {}) if isinstance(result.input_results.get("click_target"), dict) else {}
    post_claim_query = bus.query(
        run_id=run_id,
        scope=str(bus_event.get("scope", "inline") or "inline"),
        source_node="watch_template",
        source_op="watcher_template_match",
        source_type="watcher",
        matched=True,
        require_point=True,
        active_only=True,
        unclaimed_only=True,
    )

    errors: list[str] = []
    if not result.ok:
        errors.append(f"runtime failed: {result.error or '-'}")
    if len(legacy_events) != 1:
        errors.append(f"legacy watcher event count must be 1, got {len(legacy_events)}")
    if len(bus_events) != 1:
        errors.append(f"DetectionBus event count must be 1, got {len(bus_events)}")
    if len(monitor_records) != 1:
        errors.append(f"DetectionBus monitor result count must be 1, got {len(monitor_records)}")
    if not bool(parity.get("matched", False)):
        errors.append(f"monitor query/claim parity mismatch: {parity.get('failed_fields', [])}")
    if int(result.detection_bus_v2.get("claimed_event_count", 0) or 0) != 1:
        errors.append("DetectionBus claimed event count must be 1")
    if int(result.detection_bus_v2.get("acked_event_count", 0) or 0) != 0:
        errors.append("DetectionBus event must remain unacked in V4.30.2")
    if int(post_claim_query.get("candidate_count", 0) or 0) != 0:
        errors.append("claimed event must not be returned by unclaimed-only query")
    if not bool(monitor_output.get("event_found", False)):
        errors.append("legacy Monitor route must remain successful")
    if not target:
        errors.append("legacy ActionTarget route must still create a target")
    if str(input_result.get("backend", "")) != "dry_run":
        errors.append("legacy input route must remain dry_run")

    return {
        "schema_version": DETECTION_BUS_MONITOR_QUERY_CLAIM_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_QUERY_CLAIM_CONTRACT,
        "parity_contract": DETECTION_BUS_MONITOR_QUERY_CLAIM_PARITY,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(runtime_plan, "project_name", "")),
        "project_root": str(root),
        "run_id": result.run_id,
        "visited": list(result.visited),
        "legacy_event_count": len(legacy_events),
        "detection_bus_event_count": len(bus_events),
        "monitor_query_claim_result_count": len(monitor_records),
        "legacy_event": legacy_event,
        "detection_bus_event": bus_event,
        "monitor_query_claim_result": monitor_record,
        "parity": parity,
        "post_claim_unclaimed_query": post_claim_query,
        "detection_bus_snapshot": dict(result.detection_bus_v2),
        "legacy_monitor_output": dict(monitor_output),
        "legacy_action_target": dict(target),
        "legacy_input_result": dict(input_result),
        "runtime_integration_enabled": True,
        "watcher_template_publish_enabled": True,
        "monitor_queries_detection_bus": True,
        "monitor_claims_detection_bus": True,
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "detection_bus_ack_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "errors": errors,
        "boundary": [
            "Only watcher.template_match is published to DetectionBus v2.",
            "Only monitor.poll_once performs the opt-in query and single claim.",
            "The legacy watcher_result remains authoritative for Monitor routing and ActionTarget.",
            "DetectionBus ack and ActionTarget DetectionBus consumption remain disabled.",
            "No RuntimePlan schema change and no real input dispatch.",
        ],
    }


def check_detection_bus_monitor_query_claim(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_QUERY_CLAIM_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_QUERY_CLAIM_CONTRACT:
        errors.append("contract mismatch")
    if not bool(payload.get("monitor_queries_detection_bus", False)):
        errors.append("Monitor DetectionBus query must be enabled")
    if not bool(payload.get("monitor_claims_detection_bus", False)):
        errors.append("Monitor DetectionBus single claim must be enabled")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor route must remain authoritative")
    if bool(payload.get("monitor_routes_from_detection_bus", True)):
        errors.append("Monitor must not route from DetectionBus in V4.30.2")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must not consume DetectionBus in V4.30.2")
    if bool(payload.get("detection_bus_ack_enabled", True)):
        errors.append("DetectionBus ack must remain disabled in V4.30.2")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must be false")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_query_claim(payload: dict[str, Any]) -> str:
    record = payload.get("monitor_query_claim_result") if isinstance(payload.get("monitor_query_claim_result"), dict) else {}
    query = record.get("query") if isinstance(record.get("query"), dict) else {}
    candidate = record.get("candidate") if isinstance(record.get("candidate"), dict) else {}
    claim = record.get("claim") if isinstance(record.get("claim"), dict) else {}
    parity = payload.get("parity") if isinstance(payload.get("parity"), dict) else {}
    snapshot = payload.get("detection_bus_snapshot") if isinstance(payload.get("detection_bus_snapshot"), dict) else {}
    lines = [
        "DetectionBus Monitor Query / Claim Prototype",
        "============================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Parity contract: {payload.get('parity_contract')}",
        f"OK: {payload.get('ok')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Monitor routes from DetectionBus: {payload.get('monitor_routes_from_detection_bus')}",
        f"ActionTarget consumes DetectionBus: {payload.get('action_target_consumes_detection_bus')}",
        f"Ack enabled: {payload.get('detection_bus_ack_enabled')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Monitor query / claim:",
        f"  candidates={query.get('candidate_count')} rejected={query.get('rejected_count')}",
        f"  candidate_event_id={candidate.get('event_id')}",
        f"  claim_ok={claim.get('ok')} claim_id={claim.get('claim_id')} consumer={claim.get('consumer_id')}",
        f"  legacy_event_found={record.get('legacy_event_found')} bus_event_found={record.get('detection_bus_event_found')}",
        f"  event_found_parity={record.get('event_found_parity')}",
        "",
        "Bus lifecycle:",
        f"  events={snapshot.get('event_count')} claimed={snapshot.get('claimed_event_count')} acked={snapshot.get('acked_event_count')}",
        f"  post_claim_unclaimed_candidates={(payload.get('post_claim_unclaimed_query') or {}).get('candidate_count')}",
        "",
        "Parity checks:",
        f"  matched={parity.get('matched')} passed={parity.get('passed')}/{parity.get('total')}",
        f"  failed_fields={parity.get('failed_fields')}",
        "",
        "Legacy route:",
        f"  monitor_event_found={(payload.get('legacy_monitor_output') or {}).get('event_found')}",
        f"  action_target_exists={bool(payload.get('legacy_action_target'))}",
        f"  input_backend={(payload.get('legacy_input_result') or {}).get('backend', '-')}",
    ]
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_query_claim(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_QUERY_CLAIM_JSON
    txt_path = out / DETECTION_BUS_MONITOR_QUERY_CLAIM_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_query_claim(payload), encoding="utf-8")
    return json_path, txt_path
