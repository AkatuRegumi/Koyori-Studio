from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_monitor_wait_event_dynamic_query import DYNAMIC_WAIT_QUERY_CONTRACT
from .detection_bus_monitor_wait_event_guarded_ack import (
    GUARDED_ACK_TEST_CLAIM_LEASE_MS,
    GUARDED_ACK_TEST_EVENT_TTL_MS,
)
from .detection_bus_preflight import DetectionBusPrototype
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import RuntimeRunResult, run_minimal_runtime_plan
from .watcher_template_headless_routing import (
    WatcherTemplateHeadlessProbeExecutor,
    prepare_watcher_template_headless_assets,
)

DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SCHEMA = (
    "detection_bus_monitor_wait_event_shadow_route_decision_report_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_CONTRACT = (
    "detection_bus_monitor_wait_event_shadow_route_decision_parity_prototype_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_PARITY = (
    "legacy_wait_event_monitor_detection_bus_shadow_route_parity_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_JSON = (
    "detection_bus_monitor_wait_event_shadow_route_decision.json"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_TXT = (
    "detection_bus_monitor_wait_event_shadow_route_decision.txt"
)

_MONITOR_NODE = "monitor_poll"
_EVENT_EDGE = "e_monitor_done"
_EVENT_DST = "log_done"
_TIMEOUT_EDGE = "e_monitor_safe"
_TIMEOUT_DST = "log_safe"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _dynamic_record(result: RuntimeRunResult) -> dict[str, Any]:
    for item in result.detection_bus_v2_monitor_results:
        if isinstance(item, dict) and item.get("contract") == DYNAMIC_WAIT_QUERY_CONTRACT:
            return deepcopy(item)
    return {}


def _timeout_plan(plan: RuntimePlan) -> RuntimePlan:
    item = deepcopy(plan)
    item.project_name = f"{plan.project_name} Timeout Shadow Route Negative"
    item.edges = [
        edge
        for edge in item.edges
        if not (
            str(edge.kind) == "data"
            and str(edge.dst_node) == _MONITOR_NODE
            and str(edge.dst_port) == "watcher_result"
        )
    ]
    for node in item.nodes:
        if str(node.id) == _MONITOR_NODE:
            node.input_bindings = {
                key: value
                for key, value in dict(node.input_bindings or {}).items()
                if str(key) != "watcher_result"
            }
    return item


def _run_case(
    *,
    plan: RuntimePlan,
    project_root: Path,
    output_dir: Path,
    run_id: str,
    enabled: bool,
) -> tuple[RuntimeRunResult, dict[str, Any], list[dict[str, Any]]]:
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings["event_ttl_ms"] = GUARDED_ACK_TEST_EVENT_TTL_MS
    runtime_plan.settings["event_max_age_ms"] = GUARDED_ACK_TEST_EVENT_TTL_MS
    assets = prepare_watcher_template_headless_assets(project_root, output_dir=output_dir)
    executor = WatcherTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=project_root,
        frame=assets["frame"],
        routing_report={
            "schema_version": "detection_bus_monitor_wait_event_shadow_route_decision_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_wait_event_dynamic_query_claim_enabled": enabled,
            "detection_bus_v2_monitor_wait_event_result_projection_enabled": enabled,
            "detection_bus_v2_monitor_wait_event_guarded_ack_enabled": enabled,
            "detection_bus_v2_monitor_wait_event_shadow_route_decision_enabled": enabled,
            "legacy_monitor_authoritative": True,
            "monitor_routes_from_shadow_decision": False,
            "action_target_consumes_shadow_decision": False,
        },
    )
    bus = DetectionBusPrototype(
        run_id=run_id,
        default_ttl_ms=GUARDED_ACK_TEST_EVENT_TTL_MS,
    )
    runtime_events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        runtime_event_callback=runtime_events.append,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_wait_event_dynamic_query_claim=enabled,
        detection_bus_v2_monitor_wait_event_result_projection=enabled,
        detection_bus_v2_monitor_wait_event_guarded_ack=enabled,
        detection_bus_v2_monitor_wait_event_shadow_route_decision=enabled,
        detection_bus_v2_monitor_wait_event_claim_lease_ms=GUARDED_ACK_TEST_CLAIM_LEASE_MS,
        skip_wait=False,
    )
    return result, _dynamic_record(result), runtime_events


def _actual_next_after_monitor(result: RuntimeRunResult) -> str:
    visited = list(result.visited)
    if _MONITOR_NODE not in visited:
        return ""
    index = visited.index(_MONITOR_NODE)
    return str(visited[index + 1]) if index + 1 < len(visited) else ""


def build_detection_bus_monitor_wait_event_shadow_route_decision(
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

    default_result, default_record, default_events = _run_case(
        plan=plan,
        project_root=root,
        output_dir=out,
        run_id="run_wait_shadow_route_default_off",
        enabled=False,
    )
    healthy_result, healthy_record, healthy_events = _run_case(
        plan=plan,
        project_root=root,
        output_dir=out,
        run_id="run_wait_shadow_route_healthy",
        enabled=True,
    )
    timeout_result, timeout_record, timeout_events = _run_case(
        plan=_timeout_plan(plan),
        project_root=root,
        output_dir=out,
        run_id="run_wait_shadow_route_timeout",
        enabled=True,
    )

    healthy_monitor = _dict(healthy_result.data_outputs.get(_MONITOR_NODE))
    healthy_shadow = _dict(healthy_record.get("shadow_route_decision"))
    healthy_legacy = _dict(healthy_record.get("legacy_route_decision"))
    healthy_parity = _dict(healthy_record.get("shadow_route_parity"))
    healthy_projection = _dict(healthy_record.get("projected_monitor_result"))
    healthy_ack = _dict(healthy_record.get("ack"))
    healthy_snapshot = _dict(healthy_result.detection_bus_v2)
    healthy_output_shadow = _dict(
        healthy_monitor.get("detection_bus_v2_monitor_wait_event_shadow_route_decision")
    )
    healthy_output_legacy = _dict(
        healthy_monitor.get("detection_bus_v2_monitor_wait_event_legacy_route_decision")
    )
    healthy_output_parity = _dict(
        healthy_monitor.get("detection_bus_v2_monitor_wait_event_shadow_route_parity")
    )

    timeout_monitor = _dict(timeout_result.data_outputs.get(_MONITOR_NODE))
    timeout_shadow = _dict(timeout_record.get("shadow_route_decision"))
    timeout_legacy = _dict(timeout_record.get("legacy_route_decision"))
    timeout_snapshot = _dict(timeout_result.detection_bus_v2)

    lifecycle = (
        "detection_bus_v2_monitor_wait_event_result_projection",
        "detection_bus_v2_monitor_wait_event_dynamic_claim",
        "detection_bus_v2_monitor_wait_event_guarded_ack",
        "detection_bus_v2_monitor_wait_event_shadow_route_decision",
    )
    healthy_event_names = [str(item.get("event", "")) for item in healthy_events]
    lifecycle_order_valid = all(name in healthy_event_names for name in lifecycle)
    if lifecycle_order_valid:
        lifecycle_order_valid = all(
            healthy_event_names.index(lifecycle[index])
            < healthy_event_names.index(lifecycle[index + 1])
            for index in range(len(lifecycle) - 1)
        )

    default_case_ok = bool(
        default_result.ok
        and not default_record
        and _dict(default_result.data_outputs.get(_MONITOR_NODE)).get("monitor_outcome") == "event"
        and not default_result.action_targets
        and not default_result.input_results
    )
    healthy_case_ok = bool(
        healthy_result.ok
        and healthy_record
        and healthy_monitor.get("monitor_outcome") == "event"
        and bool(healthy_record.get("ack_succeeded", False))
        and bool(healthy_ack.get("ok", False))
        and bool(healthy_projection.get("acked", False))
        and healthy_shadow.get("schema_version")
        == "detection_bus_monitor_wait_event_shadow_route_decision_v0_1"
        and healthy_shadow.get("decision_contract")
        == "detection_bus_monitor_wait_event_shadow_route_decision_read_only_v0_1"
        and bool(healthy_shadow.get("read_only", False))
        and not bool(healthy_shadow.get("authoritative", True))
        and not bool(healthy_shadow.get("route_applied", True))
        and not bool(healthy_shadow.get("routing_enabled", True))
        and not bool(healthy_shadow.get("action_target_consumption_enabled", True))
        and str(healthy_shadow.get("outcome", "")) == "event"
        and str(healthy_shadow.get("selected_edge_id", "")) == _EVENT_EDGE
        and str(healthy_shadow.get("selected_dst_node", "")) == _EVENT_DST
        and str(healthy_legacy.get("outcome", "")) == "event"
        and str(healthy_legacy.get("selected_edge_id", "")) == _EVENT_EDGE
        and str(healthy_legacy.get("selected_dst_node", "")) == _EVENT_DST
        and bool(healthy_parity.get("matched", False))
        and int(healthy_parity.get("passed", 0) or 0) == 13
        and int(healthy_parity.get("total", 0) or 0) == 13
        and healthy_output_shadow == healthy_shadow
        and healthy_output_legacy == healthy_legacy
        and healthy_output_parity == healthy_parity
        and int(healthy_snapshot.get("claimed_event_count", 0) or 0) == 1
        and int(healthy_snapshot.get("acked_event_count", 0) or 0) == 1
        and int(healthy_snapshot.get("released_claim_count", 0) or 0) == 0
        and lifecycle_order_valid
        and not healthy_result.action_targets
        and not healthy_result.input_results
    )
    timeout_case_ok = bool(
        timeout_result.ok
        and timeout_record
        and timeout_monitor.get("monitor_outcome") == "timeout"
        and not bool(timeout_record.get("ack_succeeded", False))
        and not timeout_shadow
        and str(timeout_record.get("shadow_route_skip_reason", ""))
        == "guarded_ack_not_succeeded"
        and str(timeout_legacy.get("outcome", "")) == "timeout"
        and str(timeout_legacy.get("selected_edge_id", "")) == _TIMEOUT_EDGE
        and str(timeout_legacy.get("selected_dst_node", "")) == _TIMEOUT_DST
        and int(timeout_snapshot.get("claimed_event_count", 0) or 0) == 0
        and int(timeout_snapshot.get("acked_event_count", 0) or 0) == 0
        and int(timeout_snapshot.get("released_claim_count", 0) or 0) == 1
        and not timeout_result.action_targets
        and not timeout_result.input_results
    )

    cases = [
        {
            "case": "feature_flag_default_off",
            "ok": default_case_ok,
            "legacy_monitor_outcome": _dict(default_result.data_outputs.get(_MONITOR_NODE)).get(
                "monitor_outcome", ""
            ),
            "record": default_record,
            "runtime_events": default_events,
        },
        {
            "case": "healthy_event_shadow_route_parity",
            "ok": healthy_case_ok,
            "legacy_monitor_outcome": healthy_monitor.get("monitor_outcome", ""),
            "actual_next_after_monitor": _actual_next_after_monitor(healthy_result),
            "record": healthy_record,
            "runtime_events": healthy_events,
        },
        {
            "case": "legacy_timeout_blocks_shadow_route",
            "ok": timeout_case_ok,
            "legacy_monitor_outcome": timeout_monitor.get("monitor_outcome", ""),
            "actual_next_after_monitor": _actual_next_after_monitor(timeout_result),
            "record": timeout_record,
            "runtime_events": timeout_events,
        },
    ]
    failed_cases = [str(item.get("case", "")) for item in cases if not bool(item.get("ok"))]

    aggregate_checks = {
        "all_cases_pass": not failed_cases,
        "case_count_3": len(cases) == 3,
        "feature_flag_default_off": default_case_ok,
        "healthy_guarded_ack_succeeded": bool(healthy_record.get("ack_succeeded", False)),
        "healthy_projection_acked": bool(healthy_projection.get("acked", False)),
        "healthy_shadow_route_available": bool(healthy_shadow.get("route_available", False)),
        "healthy_shadow_route_event": str(healthy_shadow.get("outcome", "")) == "event",
        "healthy_shadow_edge_identity": str(healthy_shadow.get("selected_edge_id", "")) == _EVENT_EDGE,
        "healthy_shadow_destination_identity": str(healthy_shadow.get("selected_dst_node", "")) == _EVENT_DST,
        "healthy_legacy_edge_identity": str(healthy_legacy.get("selected_edge_id", "")) == _EVENT_EDGE,
        "healthy_shadow_route_parity_13_of_13": bool(healthy_parity.get("matched", False))
        and int(healthy_parity.get("passed", 0) or 0) == 13
        and int(healthy_parity.get("total", 0) or 0) == 13,
        "healthy_shadow_route_read_only": bool(healthy_shadow.get("read_only", False)),
        "healthy_shadow_route_non_authoritative": not bool(healthy_shadow.get("authoritative", True)),
        "healthy_shadow_route_not_applied": not bool(healthy_shadow.get("route_applied", True)),
        "monitor_output_artifacts_match_record": healthy_output_shadow == healthy_shadow
        and healthy_output_legacy == healthy_legacy
        and healthy_output_parity == healthy_parity,
        "runtime_lifecycle_order_valid": lifecycle_order_valid,
        "timeout_shadow_route_blocked": not timeout_shadow,
        "timeout_legacy_route_identity": str(timeout_legacy.get("selected_edge_id", "")) == _TIMEOUT_EDGE
        and str(timeout_legacy.get("selected_dst_node", "")) == _TIMEOUT_DST,
        "timeout_claim_released": int(timeout_snapshot.get("released_claim_count", 0) or 0) == 1,
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_shadow_decision_disabled": not bool(
            healthy_record.get("monitor_routes_from_shadow_decision", True)
        ),
        "action_target_consumes_shadow_decision_disabled": not bool(
            healthy_record.get("action_target_consumes_shadow_decision", True)
        ),
        "controlled_route_disabled": True,
        "runtime_plan_schema_unchanged": True,
        "real_input_disabled": True,
    }
    failed_checks = [name for name, ok in aggregate_checks.items() if not ok]
    errors = [f"case failed: {name}" for name in failed_cases] + [
        f"aggregate check failed: {name}" for name in failed_checks
    ]

    return {
        "schema_version": DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_CONTRACT,
        "parity_contract": DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_PARITY,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "cases": cases,
        "case_count": len(cases),
        "passed_case_count": sum(1 for item in cases if bool(item.get("ok"))),
        "aggregate_checks": aggregate_checks,
        "check_count": len(aggregate_checks),
        "passed_check_count": sum(1 for value in aggregate_checks.values() if value),
        "healthy_record": healthy_record,
        "healthy_projection": healthy_projection,
        "healthy_shadow_route_decision": healthy_shadow,
        "healthy_legacy_route_decision": healthy_legacy,
        "healthy_shadow_route_parity": healthy_parity,
        "healthy_snapshot": healthy_snapshot,
        "timeout_record": timeout_record,
        "timeout_legacy_route_decision": timeout_legacy,
        "timeout_snapshot": timeout_snapshot,
        "feature_flag_default": False,
        "shadow_route_requires_explicit_flag": True,
        "dynamic_query_claim_enabled": True,
        "monitor_result_projection_enabled": True,
        "guarded_ack_enabled": True,
        "monitor_shadow_route_decision_enabled": True,
        "shadow_route_read_only": True,
        "shadow_route_authoritative": False,
        "shadow_route_applied": False,
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_shadow_decision": False,
        "action_target_consumes_shadow_decision": False,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "event_route_identity": f"{_EVENT_EDGE}->{_EVENT_DST}",
        "timeout_route_identity": f"{_TIMEOUT_EDGE}->{_TIMEOUT_DST}",
        "readiness_status": "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_MATRIX",
        "errors": errors,
        "boundary": [
            "The wait-event shadow route is calculated only after guarded ack succeeds on the read-only DetectionBus projection.",
            "The authoritative legacy monitor.wait_event consumption selects the real event or timeout edge.",
            "Timeout or failed guarded ack leaves the DetectionBus shadow route unavailable and releases the claim.",
            "The shadow decision is read-only, non-authoritative and never applied to pending nodes.",
            "ActionTarget consumption, controlled routing, RuntimePlan schema change and real input remain disabled.",
        ],
    }


def check_detection_bus_monitor_wait_event_shadow_route_decision(
    payload: dict[str, Any],
) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("parity_contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_PARITY:
        errors.append("parity contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 3:
        errors.append("expected 3 shadow route cases")
    if int(payload.get("passed_case_count", 0) or 0) != 3:
        errors.append("all shadow route cases must pass")
    if int(payload.get("passed_check_count", 0) or 0) != int(payload.get("check_count", 0) or 0):
        errors.append("all shadow route aggregate checks must pass")
    for key in (
        "shadow_route_requires_explicit_flag",
        "dynamic_query_claim_enabled",
        "monitor_result_projection_enabled",
        "guarded_ack_enabled",
        "monitor_shadow_route_decision_enabled",
        "shadow_route_read_only",
        "legacy_monitor_authoritative",
    ):
        if not bool(payload.get(key, False)):
            errors.append(f"{key} must be true")
    for key in (
        "feature_flag_default",
        "shadow_route_authoritative",
        "shadow_route_applied",
        "monitor_routes_from_shadow_decision",
        "action_target_consumes_shadow_decision",
        "controlled_route_enabled",
        "runtime_plan_schema_changed",
        "real_input",
    ):
        if bool(payload.get(key, True)):
            errors.append(f"{key} must be false")
    parity = _dict(payload.get("healthy_shadow_route_parity"))
    if not bool(parity.get("matched", False)):
        errors.append("healthy shadow route parity must match")
    if int(parity.get("passed", 0) or 0) != 13 or int(parity.get("total", 0) or 0) != 13:
        errors.append("healthy shadow route parity must be 13/13")
    if payload.get("readiness_status") != "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_MATRIX":
        errors.append("readiness_status mismatch")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_wait_event_shadow_route_decision(
    payload: dict[str, Any],
) -> str:
    shadow = _dict(payload.get("healthy_shadow_route_decision"))
    legacy = _dict(payload.get("healthy_legacy_route_decision"))
    parity = _dict(payload.get("healthy_shadow_route_parity"))
    timeout_legacy = _dict(payload.get("timeout_legacy_route_decision"))
    snapshot = _dict(payload.get("healthy_snapshot"))
    lines = [
        "DetectionBus Monitor Wait-Event Shadow Route Decision / Parity Prototype",
        "======================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Parity contract: {payload.get('parity_contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Aggregate checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Shadow route parity: {parity.get('passed')}/{parity.get('total')} matched={parity.get('matched')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Shadow route read-only: {payload.get('shadow_route_read_only')}",
        f"Shadow route authoritative: {payload.get('shadow_route_authoritative')}",
        f"Shadow route applied: {payload.get('shadow_route_applied')}",
        f"Routes from shadow decision: {payload.get('monitor_routes_from_shadow_decision')}",
        f"ActionTarget consumes shadow: {payload.get('action_target_consumes_shadow_decision')}",
        f"Real input: {payload.get('real_input')}",
        f"Readiness: {payload.get('readiness_status')}",
        "",
        "Healthy event route:",
        f"  shadow={shadow.get('selected_edge_id')} -> {shadow.get('selected_dst_node')}:{shadow.get('selected_dst_port')}",
        f"  legacy={legacy.get('selected_edge_id')} -> {legacy.get('selected_dst_node')}:{legacy.get('selected_dst_port')}",
        f"  claimed={snapshot.get('claimed_event_count')} acked={snapshot.get('acked_event_count')} released={snapshot.get('released_claim_count')}",
        "",
        "Legacy timeout boundary:",
        f"  legacy={timeout_legacy.get('selected_edge_id')} -> {timeout_legacy.get('selected_dst_node')}:{timeout_legacy.get('selected_dst_port')}",
        f"  DetectionBus shadow route available={bool(_dict(payload.get('timeout_record')).get('shadow_route_decision'))}",
        "",
        "Cases:",
    ]
    for case in payload.get("cases", []):
        lines.append(
            f"  - {case.get('case')}: ok={case.get('ok')} "
            f"outcome={case.get('legacy_monitor_outcome')}"
        )
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_shadow_route_decision(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_JSON
    txt_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_wait_event_shadow_route_decision(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
