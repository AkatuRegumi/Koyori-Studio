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

DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_SCHEMA = (
    "detection_bus_monitor_multi_template_query_claim_report_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_CONTRACT = (
    "detection_bus_monitor_multi_template_query_single_claim_prototype_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_PARITY = (
    "legacy_multi_template_monitor_detection_bus_claim_parity_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_JSON = (
    "detection_bus_monitor_multi_template_query_claim.json"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_TXT = (
    "detection_bus_monitor_multi_template_query_claim.txt"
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


def _parity(
    *,
    legacy_event: dict[str, Any],
    bus_event: dict[str, Any],
    monitor_record: dict[str, Any],
) -> dict[str, Any]:
    query = _dict(monitor_record.get("query"))
    candidate = _dict(monitor_record.get("candidate"))
    claim = _dict(monitor_record.get("claim"))
    payload = _dict(bus_event.get("payload"))
    legacy_payload = _dict(legacy_event.get("payload"))
    legacy_candidates = _list(legacy_payload.get("candidates"))
    bus_candidates = _list(payload.get("candidates"))
    legacy_index = int(
        legacy_payload.get("matched_index", -1)
        if legacy_payload.get("matched_index") is not None
        else -1
    )
    legacy_priority = int(legacy_payload.get("template_priority", 0) or 0)
    if legacy_priority == 0 and 0 <= legacy_index < len(legacy_candidates):
        selected = legacy_candidates[legacy_index] if isinstance(legacy_candidates[legacy_index], dict) else {}
        legacy_priority = int(selected.get("priority", 0) or 0)

    checks = {
        "legacy_and_bus_event_found": bool(monitor_record.get("legacy_event_found", False))
        and bool(monitor_record.get("detection_bus_event_found", False)),
        "event_found_parity": bool(monitor_record.get("event_found_parity", False)),
        "single_query_candidate": int(query.get("candidate_count", 0) or 0) == 1,
        "candidate_event_id": str(candidate.get("event_id", "")) == str(bus_event.get("event_id", "")),
        "claim_succeeded": bool(claim.get("ok", False)) and str(claim.get("reason", "")) == "claimed",
        "claim_event_id": str(claim.get("event_id", "")) == str(bus_event.get("event_id", "")),
        "claim_consumer": str(claim.get("consumer_id", "")) == f"monitor:{_MONITOR_NODE}",
        "run_id": str(claim.get("run_id", "")) == str(bus_event.get("run_id", "")),
        "scope": str(claim.get("scope", "")) == str(bus_event.get("scope", "")),
        "legacy_provenance": str(payload.get("legacy_event_id", ""))
        == str(legacy_event.get("event_id", "")),
        "source_op": str(candidate.get("source_op", "")) == "watcher_multi_template_match",
        "matched_template": str(legacy_payload.get("matched_template", ""))
        == str(payload.get("matched_template", ""))
        == _EXPECTED_TEMPLATE,
        "matched_index": legacy_index
        == int(payload.get("matched_index", -1) if payload.get("matched_index") is not None else -1),
        "selection_mode": str(legacy_payload.get("selection_mode", ""))
        == str(payload.get("selection_mode", ""))
        == "priority_then_score",
        "template_priority": legacy_priority == int(payload.get("template_priority", 0) or 0),
        "candidate_count": len(legacy_candidates)
        == int(payload.get("candidate_count", -1) or 0)
        == len(bus_candidates),
        "candidates": legacy_candidates == bus_candidates,
    }
    return {
        "schema_version": "detection_bus_monitor_multi_template_query_claim_parity_result_v0_1",
        "contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_PARITY,
        "matched": all(checks.values()),
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_fields": [key for key, value in checks.items() if not value],
    }


def build_detection_bus_monitor_multi_template_query_claim(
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
            "schema_version": "detection_bus_monitor_multi_template_query_claim_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "legacy_monitor_authoritative": True,
            "action_target_consumes_detection_bus": False,
        },
    )
    run_id = "run_detection_bus_monitor_multi_template_query_claim"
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
    parity = (
        _parity(legacy_event=legacy_event, bus_event=bus_event, monitor_record=monitor_record)
        if legacy_event and bus_event and monitor_record
        else {
            "schema_version": "detection_bus_monitor_multi_template_query_claim_parity_result_v0_1",
            "contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_PARITY,
            "matched": False,
            "passed": 0,
            "total": 0,
            "checks": {},
            "failed_fields": ["legacy_bus_or_monitor_record_missing"],
        }
    )

    monitor_output = _dict(result.data_outputs.get(_MONITOR_NODE))
    target = _dict(result.action_targets.get(_TARGET_NODE))
    input_result = _dict(result.input_results.get(_INPUT_NODE))
    post_claim_query = bus.query(
        run_id=run_id,
        scope=str(bus_event.get("scope", "inline") or "inline"),
        source_node=_WATCHER_NODE,
        source_op="watcher_multi_template_match",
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
        errors.append(f"linked legacy multi-template watcher event count must be 1, got {len(legacy_events)}")
    if len(bus_events) != 1:
        errors.append(f"DetectionBus multi-template event count must be 1, got {len(bus_events)}")
    if len(monitor_records) != 1:
        errors.append(f"DetectionBus monitor result count must be 1, got {len(monitor_records)}")
    if not bool(parity.get("matched", False)):
        errors.append(f"multi-template monitor query/claim parity mismatch: {parity.get('failed_fields', [])}")
    if int(result.detection_bus_v2.get("claimed_event_count", 0) or 0) != 1:
        errors.append("DetectionBus claimed event count must be 1")
    if int(result.detection_bus_v2.get("acked_event_count", 0) or 0) != 0:
        errors.append("DetectionBus event must remain unacked in V4.31.1")
    if int(post_claim_query.get("candidate_count", 0) or 0) != 0:
        errors.append("claimed multi-template event must not be returned by unclaimed-only query")
    if not bool(monitor_output.get("event_found", False)):
        errors.append("legacy Monitor route must remain successful")
    if not target:
        errors.append("legacy ActionTarget route must still create a target")
    if str(input_result.get("backend", "")) != "dry_run":
        errors.append("legacy input route must remain dry_run")
    if str(bus_payload.get("matched_template", "")) != _EXPECTED_TEMPLATE:
        errors.append("claimed event must preserve selected template identity")
    if int(bus_payload.get("candidate_count", 0) or 0) < 2:
        errors.append("claimed event must preserve the complete candidate summary")

    return {
        "schema_version": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_CONTRACT,
        "parity_contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_PARITY,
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
        "selected_template": str(bus_payload.get("matched_template", "")),
        "selected_index": int(
            bus_payload.get("matched_index", -1)
            if bus_payload.get("matched_index") is not None
            else -1
        ),
        "selection_mode": str(bus_payload.get("selection_mode", "")),
        "candidate_count": int(bus_payload.get("candidate_count", 0) or 0),
        "legacy_monitor_output": dict(monitor_output),
        "legacy_action_target": dict(target),
        "legacy_input_result": dict(input_result),
        "runtime_integration_enabled": True,
        "watcher_multi_template_publish_enabled": True,
        "monitor_queries_multi_template_detection_bus": True,
        "monitor_claims_multi_template_detection_bus": True,
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "detection_bus_ack_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "errors": errors,
        "boundary": [
            "watcher.multi_template_match is dual-written to DetectionBus v2 with selected-template and candidate metadata.",
            "monitor.poll_once performs one filtered query and one claim for the linked multi-template event.",
            "The legacy watcher_result remains authoritative for Monitor routing and ActionTarget.",
            "DetectionBus ack, result projection, controlled routing and ActionTarget DetectionBus consumption remain disabled.",
            "No RuntimePlan schema change and no real input dispatch.",
        ],
    }


def check_detection_bus_monitor_multi_template_query_claim(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_CONTRACT:
        errors.append("contract mismatch")
    if not bool(payload.get("watcher_multi_template_publish_enabled", False)):
        errors.append("watcher.multi_template_match DetectionBus publish must be enabled")
    if not bool(payload.get("monitor_queries_multi_template_detection_bus", False)):
        errors.append("Monitor multi-template DetectionBus query must be enabled")
    if not bool(payload.get("monitor_claims_multi_template_detection_bus", False)):
        errors.append("Monitor multi-template DetectionBus single claim must be enabled")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor route must remain authoritative")
    if bool(payload.get("monitor_routes_from_detection_bus", True)):
        errors.append("Monitor must not route from the multi-template DetectionBus event in V4.31.1")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must not consume DetectionBus in V4.31.1")
    if bool(payload.get("detection_bus_ack_enabled", True)):
        errors.append("DetectionBus ack must remain disabled in V4.31.1")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must be false")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_multi_template_query_claim(payload: dict[str, Any]) -> str:
    record = _dict(payload.get("monitor_query_claim_result"))
    query = _dict(record.get("query"))
    candidate = _dict(record.get("candidate"))
    candidate_payload = _dict(candidate.get("payload"))
    claim = _dict(record.get("claim"))
    parity = _dict(payload.get("parity"))
    snapshot = _dict(payload.get("detection_bus_snapshot"))
    lines = [
        "DetectionBus Monitor Multi-template Query / Claim Prototype",
        "===========================================================",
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
        "Multi-template query / claim:",
        f"  candidates={query.get('candidate_count')} rejected={query.get('rejected_count')}",
        f"  candidate_event_id={candidate.get('event_id')} source_op={candidate.get('source_op')}",
        f"  claim_ok={claim.get('ok')} claim_id={claim.get('claim_id')} consumer={claim.get('consumer_id')}",
        f"  selected_template={candidate_payload.get('matched_template')} index={candidate_payload.get('matched_index')}",
        f"  selection_mode={candidate_payload.get('selection_mode')} priority={candidate_payload.get('template_priority')}",
        f"  candidate_summary_count={candidate_payload.get('candidate_count')}",
        f"  legacy_event_found={record.get('legacy_event_found')} bus_event_found={record.get('detection_bus_event_found')}",
        f"  event_found_parity={record.get('event_found_parity')}",
        "",
        "Bus lifecycle:",
        f"  events={snapshot.get('event_count')} claimed={snapshot.get('claimed_event_count')} acked={snapshot.get('acked_event_count')}",
        f"  post_claim_unclaimed_candidates={_dict(payload.get('post_claim_unclaimed_query')).get('candidate_count')}",
        "",
        "Parity checks:",
        f"  matched={parity.get('matched')} passed={parity.get('passed')}/{parity.get('total')}",
        f"  failed_fields={parity.get('failed_fields')}",
        "",
        "Legacy route:",
        f"  monitor_event_found={_dict(payload.get('legacy_monitor_output')).get('event_found')}",
        f"  action_target_exists={bool(payload.get('legacy_action_target'))}",
        f"  input_backend={_dict(payload.get('legacy_input_result')).get('backend', '-')}",
    ]
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_multi_template_query_claim(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_JSON
    txt_path = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_multi_template_query_claim(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
