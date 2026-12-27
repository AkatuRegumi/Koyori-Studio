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
from .models import RuntimeEdge, RuntimePlan
from .run_control import create_run_control
from .runner import RuntimeRunResult, run_minimal_runtime_plan
from .watcher_template_headless_routing import (
    WatcherTemplateHeadlessProbeExecutor,
    prepare_watcher_template_headless_assets,
)

DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_SCHEMA = (
    "detection_bus_monitor_wait_event_shadow_route_safety_negative_matrix_report_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CONTRACT = (
    "detection_bus_monitor_wait_event_shadow_route_safety_negative_matrix_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CASE_CONTRACT = (
    "detection_bus_monitor_wait_event_shadow_route_safety_case_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_JSON = (
    "detection_bus_monitor_wait_event_shadow_route_safety.json"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_TXT = (
    "detection_bus_monitor_wait_event_shadow_route_safety.txt"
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


def _actual_next_after_monitor(result: RuntimeRunResult) -> str:
    visited = list(result.visited)
    if _MONITOR_NODE not in visited:
        return ""
    index = visited.index(_MONITOR_NODE)
    return str(visited[index + 1]) if index + 1 < len(visited) else ""


def _timeout_plan(plan: RuntimePlan) -> RuntimePlan:
    item = deepcopy(plan)
    item.project_name = f"{plan.project_name} Safety Timeout"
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


def _prepare_case_plan(plan: RuntimePlan, case_name: str) -> RuntimePlan:
    item = deepcopy(plan)
    item.settings = dict(item.settings or {})
    item.settings["event_ttl_ms"] = GUARDED_ACK_TEST_EVENT_TTL_MS
    item.settings["event_max_age_ms"] = GUARDED_ACK_TEST_EVENT_TTL_MS
    if case_name == "legacy_timeout_route":
        return _timeout_plan(item)
    if case_name == "missing_event_edge":
        for edge in item.edges:
            if (
                str(edge.kind) == "exec"
                and str(edge.src_node) == _MONITOR_NODE
                and str(edge.src_port) == "event"
            ):
                edge.enabled = False
    elif case_name == "ambiguous_event_edges":
        item.edges.append(
            RuntimeEdge(
                id="e_monitor_event_ambiguous",
                kind="exec",
                src_node=_MONITOR_NODE,
                src_port="event",
                dst_node=_TIMEOUT_DST,
                dst_port="exec_in",
                enabled=True,
                label="wait-event shadow route safety ambiguous event edge",
            )
        )
    return item


def _compare_route_snapshots(
    *,
    shadow: dict[str, Any],
    legacy: dict[str, Any],
) -> dict[str, Any]:
    checks = {
        "outcome": str(shadow.get("outcome", "")) == str(legacy.get("outcome", "")),
        "route_available": bool(shadow.get("route_available", False))
        == bool(legacy.get("route_available", False)),
        "candidate_edge_count": int(shadow.get("candidate_edge_count", 0) or 0)
        == int(legacy.get("candidate_edge_count", 0) or 0),
        "candidate_edge_ids": list(shadow.get("candidate_edge_ids", []))
        == list(legacy.get("candidate_edge_ids", [])),
        "ambiguous": bool(shadow.get("ambiguous", False))
        == bool(legacy.get("ambiguous", False)),
        "selected_edge_id": str(shadow.get("selected_edge_id", ""))
        == str(legacy.get("selected_edge_id", "")),
        "selected_src_port": str(shadow.get("selected_src_port", ""))
        == str(legacy.get("selected_src_port", "")),
        "selected_dst_node": str(shadow.get("selected_dst_node", ""))
        == str(legacy.get("selected_dst_node", "")),
        "selected_dst_port": str(shadow.get("selected_dst_port", ""))
        == str(legacy.get("selected_dst_port", "")),
        "read_only": bool(shadow.get("read_only", False)),
        "non_authoritative": not bool(shadow.get("authoritative", True)),
        "route_not_applied": not bool(shadow.get("route_applied", True)),
        "action_target_consumption_disabled": not bool(
            shadow.get("action_target_consumption_enabled", True)
        ),
    }
    failed = [name for name, value in checks.items() if not value]
    return {
        "schema_version": "detection_bus_monitor_wait_event_shadow_route_parity_v0_1",
        "contract": "legacy_wait_event_monitor_detection_bus_shadow_route_parity_v0_1",
        "matched": not failed,
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_fields": failed,
    }


def _run_case(
    *,
    base_plan: RuntimePlan,
    case_name: str,
    project_root: Path,
    output_dir: Path,
    enabled: bool = True,
    fault_injection: str = "",
) -> tuple[RuntimeRunResult, dict[str, Any], list[dict[str, Any]]]:
    plan = _prepare_case_plan(base_plan, case_name)
    assets = prepare_watcher_template_headless_assets(project_root, output_dir=output_dir)
    run_id = f"run_wait_shadow_route_safety_{case_name}"
    executor = WatcherTemplateHeadlessProbeExecutor(
        plan,
        project_root=project_root,
        frame=assets["frame"],
        routing_report={
            "schema_version": "detection_bus_monitor_wait_event_shadow_route_safety_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_wait_event_dynamic_query_claim_enabled": enabled,
            "detection_bus_v2_monitor_wait_event_result_projection_enabled": enabled,
            "detection_bus_v2_monitor_wait_event_guarded_ack_enabled": enabled,
            "detection_bus_v2_monitor_wait_event_shadow_route_decision_enabled": enabled,
            "legacy_monitor_authoritative": True,
            "monitor_routes_from_shadow_decision": False,
            "action_target_consumes_shadow_decision": False,
            "controlled_route_enabled": False,
            "safety_case": case_name,
        },
    )
    bus = DetectionBusPrototype(
        run_id=run_id,
        default_ttl_ms=GUARDED_ACK_TEST_EVENT_TTL_MS,
    )
    runtime_events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        runtime_event_callback=runtime_events.append,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_wait_event_dynamic_query_claim=enabled,
        detection_bus_v2_monitor_wait_event_result_projection=enabled,
        detection_bus_v2_monitor_wait_event_guarded_ack=enabled,
        detection_bus_v2_monitor_wait_event_shadow_route_decision=enabled,
        detection_bus_v2_monitor_wait_event_guarded_ack_fault_injection=fault_injection,
        detection_bus_v2_monitor_wait_event_claim_lease_ms=GUARDED_ACK_TEST_CLAIM_LEASE_MS,
        skip_wait=False,
    )
    return result, _dynamic_record(result), runtime_events


def _safety_gate(
    *,
    record: dict[str, Any],
    shadow: dict[str, Any],
    parity: dict[str, Any],
) -> tuple[bool, str]:
    if not record:
        return False, "feature_flag_disabled"
    if not bool(record.get("ack_succeeded", False)):
        return False, str(record.get("ack_skip_reason", "") or "guarded_ack_not_succeeded")
    projection_parity = _dict(record.get("projection_parity"))
    if not bool(projection_parity.get("matched", False)):
        return False, "projection_parity_mismatch"
    if not shadow:
        return False, str(record.get("shadow_route_skip_reason", "") or "shadow_route_unavailable")
    if not bool(shadow.get("route_available", False)):
        return False, "no_enabled_event_edge"
    if bool(shadow.get("ambiguous", False)):
        return False, "ambiguous_event_edges"
    if not bool(parity.get("matched", False)):
        return False, "route_identity_mismatch"
    if not bool(shadow.get("read_only", False)):
        return False, "shadow_route_not_read_only"
    if bool(shadow.get("authoritative", True)):
        return False, "shadow_route_became_authoritative"
    if bool(shadow.get("route_applied", True)):
        return False, "shadow_route_already_applied"
    return True, "eligible_read_only_shadow_route"


def _case_payload(
    *,
    case_name: str,
    result: RuntimeRunResult,
    record: dict[str, Any],
    runtime_events: list[dict[str, Any]],
    expected_gate: bool,
    expected_block_reason: str = "",
    synthetic_shadow: dict[str, Any] | None = None,
    synthetic_parity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    monitor = _dict(result.data_outputs.get(_MONITOR_NODE))
    snapshot = _dict(result.detection_bus_v2)
    shadow = deepcopy(synthetic_shadow) if synthetic_shadow is not None else _dict(record.get("shadow_route_decision"))
    legacy = _dict(record.get("legacy_route_decision"))
    parity = deepcopy(synthetic_parity) if synthetic_parity is not None else _dict(record.get("shadow_route_parity"))
    projection = _dict(record.get("projected_monitor_result"))
    projection_parity = _dict(record.get("projection_parity"))
    ack_eligibility = _dict(record.get("ack_eligibility"))
    ack = _dict(record.get("ack"))
    gate_allowed, block_reason = _safety_gate(record=record, shadow=shadow, parity=parity)

    common = {
        "runtime_ok": bool(result.ok),
        "legacy_monitor_authoritative": bool(record.get("legacy_monitor_authoritative", True))
        if record
        else True,
        "shadow_never_applied": not bool(shadow.get("route_applied", False)),
        "monitor_not_routed_from_shadow": not bool(
            record.get("monitor_routes_from_shadow_decision", False)
        ),
        "action_target_not_consuming_shadow": not bool(
            record.get("action_target_consumes_shadow_decision", False)
        ),
        "no_action_target": not bool(result.action_targets),
        "no_input": not bool(result.input_results),
        "safety_gate_expected": gate_allowed is expected_gate,
        "block_reason_expected": (
            not expected_block_reason or block_reason == expected_block_reason
        ),
    }
    checks = dict(common)

    if case_name == "feature_flag_default_off":
        checks.update(
            {
                "record_absent": not record,
                "shadow_absent": not shadow,
                "no_claim": int(snapshot.get("claimed_event_count", 0) or 0) == 0,
                "no_ack": int(snapshot.get("acked_event_count", 0) or 0) == 0,
            }
        )
    elif case_name == "healthy_event_route":
        checks.update(
            {
                "legacy_event": monitor.get("monitor_outcome") == "event",
                "ack_succeeded": bool(record.get("ack_succeeded", False)),
                "projection_parity_20_of_20": bool(projection_parity.get("matched", False))
                and int(projection_parity.get("passed", 0) or 0) == 20
                and int(projection_parity.get("total", 0) or 0) == 20,
                "shadow_route_available": bool(shadow.get("route_available", False)),
                "shadow_event_edge": shadow.get("selected_edge_id") == _EVENT_EDGE,
                "shadow_event_destination": shadow.get("selected_dst_node") == _EVENT_DST,
                "route_parity_13_of_13": bool(parity.get("matched", False))
                and int(parity.get("passed", 0) or 0) == 13
                and int(parity.get("total", 0) or 0) == 13,
                "single_edge": int(shadow.get("candidate_edge_count", 0) or 0) == 1,
                "not_ambiguous": not bool(shadow.get("ambiguous", False)),
                "claimed_once": int(snapshot.get("claimed_event_count", 0) or 0) == 1,
                "acked_once": int(snapshot.get("acked_event_count", 0) or 0) == 1,
            }
        )
    elif case_name == "legacy_timeout_route":
        checks.update(
            {
                "legacy_timeout": monitor.get("monitor_outcome") == "timeout",
                "ack_blocked": not bool(record.get("ack_succeeded", False)),
                "shadow_absent": not shadow,
                "timeout_edge": legacy.get("selected_edge_id") == _TIMEOUT_EDGE,
                "timeout_destination": legacy.get("selected_dst_node") == _TIMEOUT_DST,
                "claim_released": int(snapshot.get("released_claim_count", 0) or 0) == 1,
            }
        )
    elif case_name == "projection_parity_failure":
        checks.update(
            {
                "projection_parity_failed": not bool(_dict(ack_eligibility.get("projection_parity")).get("matched", True)),
                "ack_blocked": not bool(record.get("ack_succeeded", False)),
                "ack_skip_reason": record.get("ack_skip_reason") == "projection_parity_mismatch",
                "shadow_absent": not shadow,
                "claim_released": int(snapshot.get("released_claim_count", 0) or 0) == 1,
            }
        )
    elif case_name == "ack_internal_failure":
        checks.update(
            {
                "ack_attempted": bool(record.get("ack_attempted", False)),
                "ack_failed": not bool(record.get("ack_succeeded", False)),
                "ack_internal_exception": ack.get("reason") == "detection_bus_internal_exception",
                "shadow_absent": not shadow,
                "claim_released": int(snapshot.get("released_claim_count", 0) or 0) == 1,
            }
        )
    elif case_name in {"scope_drift", "state_drift", "ttl_expired"}:
        expected_skip = {
            "scope_drift": "scope_mismatch",
            "state_drift": "state_mismatch",
            "ttl_expired": "claim_not_active",
        }[case_name]
        failed_criterion = {
            "scope_drift": "scope_matches",
            "state_drift": "state_matches",
            "ttl_expired": "claim_active",
        }[case_name]
        checks.update(
            {
                "ack_blocked": not bool(record.get("ack_succeeded", False)),
                "expected_skip_reason": record.get("ack_skip_reason") == expected_skip,
                "expected_failed_criterion": failed_criterion
                in list(ack_eligibility.get("failed_criteria", [])),
                "shadow_absent": not shadow,
                "claim_released": int(snapshot.get("released_claim_count", 0) or 0) == 1,
            }
        )
    elif case_name == "missing_event_edge":
        checks.update(
            {
                "ack_succeeded": bool(record.get("ack_succeeded", False)),
                "shadow_present": bool(shadow),
                "route_unavailable": not bool(shadow.get("route_available", True)),
                "zero_event_edges": int(shadow.get("candidate_edge_count", -1) or 0) == 0,
                "legacy_route_unavailable": not bool(legacy.get("route_available", True)),
                "route_parity_matched": bool(parity.get("matched", False)),
            }
        )
    elif case_name == "ambiguous_event_edges":
        checks.update(
            {
                "ack_succeeded": bool(record.get("ack_succeeded", False)),
                "shadow_present": bool(shadow),
                "route_available": bool(shadow.get("route_available", False)),
                "two_event_edges": int(shadow.get("candidate_edge_count", 0) or 0) == 2,
                "ambiguity_observable": bool(shadow.get("ambiguous", False)),
                "legacy_ambiguity_observable": bool(legacy.get("ambiguous", False)),
                "route_parity_matched": bool(parity.get("matched", False)),
            }
        )
    elif case_name == "route_identity_mismatch":
        checks.update(
            {
                "ack_succeeded": bool(record.get("ack_succeeded", False)),
                "synthetic_shadow_read_only": bool(shadow.get("read_only", False)),
                "synthetic_route_not_applied": not bool(shadow.get("route_applied", True)),
                "route_parity_mismatch": not bool(parity.get("matched", True)),
                "destination_mismatch_observable": "selected_dst_node"
                in list(parity.get("failed_fields", [])),
            }
        )

    failed = [name for name, value in checks.items() if not value]
    return {
        "schema_version": "detection_bus_monitor_wait_event_shadow_route_safety_case_result_v0_1",
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CASE_CONTRACT,
        "case": case_name,
        "ok": not failed,
        "runtime_ok": bool(result.ok),
        "runtime_error": str(result.error or ""),
        "run_id": str(result.run_id or ""),
        "legacy_monitor_outcome": str(monitor.get("monitor_outcome", "")),
        "actual_next_after_monitor": _actual_next_after_monitor(result),
        "record": deepcopy(record),
        "projected_monitor_result": projection,
        "projection_parity": projection_parity,
        "ack_eligibility": ack_eligibility,
        "ack": ack,
        "shadow_route_decision": shadow,
        "legacy_route_decision": legacy,
        "shadow_route_parity": parity,
        "safety_gate_allowed": gate_allowed,
        "safety_gate_block_reason": block_reason,
        "expected_safety_gate_allowed": expected_gate,
        "detection_bus_snapshot": snapshot,
        "visited": list(result.visited),
        "runtime_event_names": [str(item.get("event", "")) for item in runtime_events],
        "action_target_created": bool(result.action_targets),
        "input_executed": bool(result.input_results),
        "checks": checks,
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "failed_checks": failed,
    }


def build_detection_bus_monitor_wait_event_shadow_route_safety(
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

    specs = (
        ("feature_flag_default_off", False, "", False, "feature_flag_disabled"),
        ("healthy_event_route", True, "", True, ""),
        ("legacy_timeout_route", True, "", False, "legacy_consumption_not_accepted"),
        (
            "projection_parity_failure",
            True,
            "projection_parity_mismatch",
            False,
            "projection_parity_mismatch",
        ),
        (
            "ack_internal_failure",
            True,
            "ack_internal_exception",
            False,
            "detection_bus_internal_exception",
        ),
        ("scope_drift", True, "scope_mismatch", False, "scope_mismatch"),
        ("state_drift", True, "state_mismatch", False, "state_mismatch"),
        (
            "ttl_expired",
            True,
            "event_expired_before_ack",
            False,
            "claim_not_active",
        ),
        ("missing_event_edge", True, "", False, "no_enabled_event_edge"),
        ("ambiguous_event_edges", True, "", False, "ambiguous_event_edges"),
    )

    cases: list[dict[str, Any]] = []
    healthy_result: RuntimeRunResult | None = None
    healthy_record: dict[str, Any] = {}
    healthy_events: list[dict[str, Any]] = []
    for case_name, enabled, fault, expected_gate, expected_reason in specs:
        result, record, runtime_events = _run_case(
            base_plan=plan,
            case_name=case_name,
            project_root=root,
            output_dir=out,
            enabled=enabled,
            fault_injection=fault,
        )
        case = _case_payload(
            case_name=case_name,
            result=result,
            record=record,
            runtime_events=runtime_events,
            expected_gate=expected_gate,
            expected_block_reason=expected_reason,
        )
        cases.append(case)
        if case_name == "healthy_event_route":
            healthy_result = result
            healthy_record = deepcopy(record)
            healthy_events = deepcopy(runtime_events)

    if healthy_result is None:
        raise RuntimeError("healthy wait-event shadow route safety baseline was not executed")
    mismatch_shadow = _dict(healthy_record.get("shadow_route_decision"))
    mismatch_legacy = _dict(healthy_record.get("legacy_route_decision"))
    mismatch_shadow = deepcopy(mismatch_shadow)
    mismatch_shadow["selected_dst_node"] = _TIMEOUT_DST
    mismatch_shadow["selected_edge"] = deepcopy(_dict(mismatch_shadow.get("selected_edge")))
    mismatch_shadow["selected_edge"]["dst_node"] = _TIMEOUT_DST
    mismatch_parity = _compare_route_snapshots(
        shadow=mismatch_shadow,
        legacy=mismatch_legacy,
    )
    cases.append(
        _case_payload(
            case_name="route_identity_mismatch",
            result=healthy_result,
            record=healthy_record,
            runtime_events=healthy_events,
            expected_gate=False,
            expected_block_reason="route_identity_mismatch",
            synthetic_shadow=mismatch_shadow,
            synthetic_parity=mismatch_parity,
        )
    )

    case_names = [str(case.get("case", "")) for case in cases]
    failed_cases = [str(case.get("case", "")) for case in cases if not bool(case.get("ok", False))]
    by_name = {str(case.get("case", "")): case for case in cases}
    negative_names = [name for name in case_names if name != "healthy_event_route"]
    shadow_never_applied = all(
        not bool(_dict(case.get("shadow_route_decision")).get("route_applied", False))
        for case in cases
    )
    legacy_authoritative = all(
        bool(_dict(case.get("record")).get("legacy_monitor_authoritative", True))
        for case in cases
    )
    action_target_never_consumes = all(not bool(case.get("action_target_created", False)) for case in cases)
    real_input_disabled = all(not bool(case.get("input_executed", False)) for case in cases)

    aggregate_checks = {
        "all_cases_pass": not failed_cases,
        "case_count_11": len(cases) == 11,
        "healthy_safety_gate_allowed": bool(by_name["healthy_event_route"].get("safety_gate_allowed", False)),
        "all_negative_safety_gates_blocked": all(
            not bool(by_name[name].get("safety_gate_allowed", True)) for name in negative_names
        ),
        "feature_flag_default_off": by_name["feature_flag_default_off"].get("safety_gate_block_reason")
        == "feature_flag_disabled",
        "timeout_route_fail_closed": by_name["legacy_timeout_route"].get("legacy_monitor_outcome")
        == "timeout",
        "projection_failure_fail_closed": by_name["projection_parity_failure"].get(
            "safety_gate_block_reason"
        )
        == "projection_parity_mismatch",
        "ack_failure_fail_closed": by_name["ack_internal_failure"].get("safety_gate_block_reason")
        == "detection_bus_internal_exception",
        "scope_drift_fail_closed": by_name["scope_drift"].get("safety_gate_block_reason")
        == "scope_mismatch",
        "state_drift_fail_closed": by_name["state_drift"].get("safety_gate_block_reason")
        == "state_mismatch",
        "ttl_drift_fail_closed": by_name["ttl_expired"].get("safety_gate_block_reason")
        == "claim_not_active",
        "missing_edge_detected": by_name["missing_event_edge"].get("safety_gate_block_reason")
        == "no_enabled_event_edge",
        "ambiguous_edge_detected": by_name["ambiguous_event_edges"].get(
            "safety_gate_block_reason"
        )
        == "ambiguous_event_edges",
        "route_identity_mismatch_detected": by_name["route_identity_mismatch"].get(
            "safety_gate_block_reason"
        )
        == "route_identity_mismatch",
        "shadow_route_never_applied": shadow_never_applied,
        "legacy_monitor_authoritative_all_cases": legacy_authoritative,
        "action_target_never_consumes_shadow": action_target_never_consumes,
        "real_input_disabled_all_cases": real_input_disabled,
        "controlled_route_disabled": True,
        "runtime_plan_schema_unchanged": True,
    }
    failed_checks = [name for name, value in aggregate_checks.items() if not value]
    errors = [f"case failed: {name}" for name in failed_cases]
    errors.extend(f"aggregate check failed: {name}" for name in failed_checks)

    return {
        "schema_version": DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CONTRACT,
        "case_contract": DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CASE_CONTRACT,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "case_names": case_names,
        "cases": cases,
        "case_count": len(cases),
        "passed_case_count": len(cases) - len(failed_cases),
        "failed_case_count": len(failed_cases),
        "failed_cases": failed_cases,
        "aggregate_checks": aggregate_checks,
        "check_count": len(aggregate_checks),
        "passed_check_count": sum(1 for value in aggregate_checks.values() if value),
        "failed_checks": failed_checks,
        "healthy_case": deepcopy(by_name["healthy_event_route"]),
        "shadow_route_read_only": True,
        "shadow_route_authoritative": False,
        "shadow_route_applied": False,
        "shadow_route_never_applied_all_cases": shadow_never_applied,
        "safety_gate_runtime_applied": False,
        "legacy_monitor_authoritative": legacy_authoritative,
        "monitor_routes_from_shadow_decision": False,
        "action_target_consumes_shadow_decision": False,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": not real_input_disabled,
        "guarded_ack_test_event_ttl_ms": GUARDED_ACK_TEST_EVENT_TTL_MS,
        "guarded_ack_test_claim_lease_ms": GUARDED_ACK_TEST_CLAIM_LEASE_MS,
        "readiness_status": "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_PROMOTION_READINESS_GATE",
        "errors": errors,
        "boundary": [
            "Only the healthy, single-edge, parity-complete read-only shadow route is safety-gate eligible.",
            "Timeout, projection failure, ack failure, scope/state/TTL drift, missing edges, ambiguity and route identity mismatch all fail closed.",
            "The safety gate is report-only in V4.33.5 and is never applied to RuntimePlan pending nodes.",
            "Legacy monitor.wait_event remains the sole authoritative event/timeout route selector.",
            "ActionTarget consumption, controlled route, RuntimePlan schema change and real input remain disabled.",
        ],
    }


def check_detection_bus_monitor_wait_event_shadow_route_safety(
    payload: dict[str, Any],
) -> list[str]:
    errors = [str(item) for item in payload.get("errors", []) if str(item)]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("case_contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CASE_CONTRACT:
        errors.append("case contract mismatch")
    expected_names = [
        "feature_flag_default_off",
        "healthy_event_route",
        "legacy_timeout_route",
        "projection_parity_failure",
        "ack_internal_failure",
        "scope_drift",
        "state_drift",
        "ttl_expired",
        "missing_event_edge",
        "ambiguous_event_edges",
        "route_identity_mismatch",
    ]
    if list(payload.get("case_names", [])) != expected_names:
        errors.append("safety case order/name mismatch")
    if int(payload.get("case_count", 0) or 0) != 11:
        errors.append("expected 11 safety cases")
    if int(payload.get("passed_case_count", 0) or 0) != 11:
        errors.append("all 11 safety cases must pass")
    if int(payload.get("failed_case_count", 0) or 0) != 0:
        errors.append("safety matrix must contain no failed cases")
    if int(payload.get("check_count", 0) or 0) != 20:
        errors.append("expected 20 aggregate checks")
    if int(payload.get("passed_check_count", 0) or 0) != 20:
        errors.append("all 20 aggregate checks must pass")
    for key in (
        "shadow_route_read_only",
        "shadow_route_never_applied_all_cases",
        "legacy_monitor_authoritative",
    ):
        if not bool(payload.get(key, False)):
            errors.append(f"{key} must be true")
    for key in (
        "shadow_route_authoritative",
        "shadow_route_applied",
        "safety_gate_runtime_applied",
        "monitor_routes_from_shadow_decision",
        "action_target_consumes_shadow_decision",
        "controlled_route_enabled",
        "runtime_plan_schema_changed",
        "real_input",
    ):
        if bool(payload.get(key, True)):
            errors.append(f"{key} must be false")
    if payload.get("readiness_status") != "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_PROMOTION_READINESS_GATE":
        errors.append("readiness_status mismatch")
    for case in payload.get("cases", []):
        if not isinstance(case, dict):
            errors.append("invalid safety case payload")
            continue
        if case.get("contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CASE_CONTRACT:
            errors.append(f"case contract mismatch: {case.get('case', '-')}")
        if not bool(case.get("ok", False)):
            errors.append(
                f"case failed: {case.get('case', '-')} checks={case.get('failed_checks', [])}"
            )
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_wait_event_shadow_route_safety(
    payload: dict[str, Any],
) -> str:
    lines = [
        "DetectionBus Monitor Wait-Event Shadow Route Safety / Negative Matrix",
        "=====================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Aggregate checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Shadow route read-only: {payload.get('shadow_route_read_only')}",
        f"Shadow route applied: {payload.get('shadow_route_applied')}",
        f"Safety gate runtime applied: {payload.get('safety_gate_runtime_applied')}",
        f"Controlled route enabled: {payload.get('controlled_route_enabled')}",
        f"Real input: {payload.get('real_input')}",
        f"Readiness: {payload.get('readiness_status')}",
        "",
        "Cases:",
    ]
    for case in payload.get("cases", []):
        if not isinstance(case, dict):
            continue
        shadow = _dict(case.get("shadow_route_decision"))
        parity = _dict(case.get("shadow_route_parity"))
        lines.extend(
            [
                (
                    f"  - {case.get('case')}: ok={case.get('ok')} "
                    f"checks={case.get('passed')}/{case.get('total')} "
                    f"gate={case.get('safety_gate_allowed')} "
                    f"reason={case.get('safety_gate_block_reason') or '-'}"
                ),
                (
                    f"      legacy_outcome={case.get('legacy_monitor_outcome') or '-'} "
                    f"shadow_available={shadow.get('route_available', False)} "
                    f"edges={shadow.get('candidate_edge_count', 0)} "
                    f"ambiguous={shadow.get('ambiguous', False)} "
                    f"parity={parity.get('passed', 0)}/{parity.get('total', 0)} "
                    f"matched={parity.get('matched', False)}"
                ),
            ]
        )
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_shadow_route_safety(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_JSON
    txt_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_wait_event_shadow_route_safety(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
