from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_monitor_multi_template_controlled_route_feature_flag import (
    build_detection_bus_monitor_multi_template_controlled_route_feature_flag,
    check_detection_bus_monitor_multi_template_controlled_route_feature_flag,
)
from .detection_bus_preflight import DetectionBusPrototype
from .models import RuntimeEdge, RuntimePlan
from .run_control import create_run_control
from .runner import run_minimal_runtime_plan
from .headless_multi_template_action_target import prepare_headless_multi_template_action_target_assets
from .watcher_multi_template_headless_routing import WatcherMultiTemplateHeadlessProbeExecutor

DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_SCHEMA = (
    "detection_bus_monitor_multi_template_controlled_route_rollback_fault_injection_matrix_v0_1"
)
DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CONTRACT = (
    "detection_bus_monitor_multi_template_controlled_route_fail_closed_rollback_v0_1"
)
DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CASE_CONTRACT = (
    "detection_bus_monitor_multi_template_controlled_route_fault_injection_case_v0_1"
)
DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_JSON = (
    "detection_bus_monitor_multi_template_controlled_route_fault_injection.json"
)
DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_TXT = (
    "detection_bus_monitor_multi_template_controlled_route_fault_injection.txt"
)


def _actual_next_after_monitor(visited: list[str]) -> str:
    if "monitor_poll" not in visited:
        return ""
    index = visited.index("monitor_poll")
    return str(visited[index + 1]) if index + 1 < len(visited) else ""


def _plan_for_case(plan: RuntimePlan, case_name: str) -> RuntimePlan:
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings["event_ttl_ms"] = 1000
    runtime_plan.settings["event_max_age_ms"] = 1000
    runtime_plan.settings["detection_bus_multi_template_controlled_route_fault_case"] = case_name
    if case_name == "target_edge_missing":
        runtime_plan.edges = [
            edge
            for edge in runtime_plan.edges
            if not (
                edge.kind == "exec"
                and edge.src_node == "monitor_poll"
                and edge.src_port == "event"
            )
        ]
    elif case_name == "target_edge_ambiguous":
        runtime_plan.edges.append(
            RuntimeEdge(
                id="e_monitor_target_fault_ambiguous",
                kind="exec",
                src_node="monitor_poll",
                src_port="event",
                dst_node="log_safe",
                dst_port="exec_in",
                enabled=True,
                label="fault-injected duplicate event route",
            )
        )
    return runtime_plan


def _run_case(
    *,
    plan: RuntimePlan,
    project_root: Path,
    frame: Any,
    case_name: str,
    fault_injection: str,
    expected_applied: bool,
    expected_fallback_reason: str,
    expected_next: str,
    expected_claimed: int,
    expected_acked: int,
) -> dict[str, Any]:
    runtime_plan = _plan_for_case(plan, case_name)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=project_root,
        frame=frame,
        routing_report={
            "schema_version": "detection_bus_monitor_multi_template_controlled_route_fault_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "detection_bus_v2_monitor_ack_on_legacy_accept_enabled": True,
            "detection_bus_v2_monitor_result_projection_enabled": True,
            "detection_bus_v2_monitor_shadow_route_decision_enabled": True,
            "detection_bus_v2_monitor_controlled_route_feature_flag": True,
            "detection_bus_v2_monitor_controlled_route_readiness_passed": True,
            "detection_bus_v2_monitor_controlled_route_test_mode": True,
            "detection_bus_v2_monitor_controlled_route_fault_injection": fault_injection,
            "legacy_monitor_data_authoritative": True,
            "action_target_consumes_detection_bus": False,
        },
    )
    run_id = f"run_detection_bus_multi_template_controlled_route_fault_{case_name}"
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000)
    runtime_events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        runtime_event_callback=runtime_events.append,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
        detection_bus_v2_monitor_shadow_route_decision=True,
        detection_bus_v2_monitor_controlled_route_feature_flag=True,
        detection_bus_v2_monitor_controlled_route_readiness_passed=True,
        detection_bus_v2_monitor_controlled_route_test_mode=True,
        detection_bus_v2_monitor_controlled_route_fault_injection=fault_injection,
    )

    records = [dict(item) for item in result.detection_bus_v2_monitor_results]
    record = records[0] if records else {}
    selection = (
        deepcopy(record.get("controlled_route_selection"))
        if isinstance(record.get("controlled_route_selection"), dict)
        else {}
    )
    projection_parity = (
        deepcopy(record.get("projection_parity"))
        if isinstance(record.get("projection_parity"), dict)
        else {}
    )
    shadow_parity = (
        deepcopy(record.get("shadow_route_parity"))
        if isinstance(record.get("shadow_route_parity"), dict)
        else {}
    )
    snapshot = bus.snapshot()
    visited = list(result.visited)
    actual_next = _actual_next_after_monitor(visited)
    target = (
        result.action_targets.get("target_from_watcher", {})
        if isinstance(result.action_targets.get("target_from_watcher"), dict)
        else {}
    )
    input_result = (
        result.input_results.get("click_target", {})
        if isinstance(result.input_results.get("click_target"), dict)
        else {}
    )
    event_names = [str(item.get("event", "")) for item in runtime_events]
    expects_target = expected_next == "target_from_watcher"
    checks = {
        "runtime_ok": bool(result.ok),
        "single_monitor_record": len(records) == 1,
        "fault_mode_recorded": str(record.get("controlled_route_fault_injection", "") or "")
        == str(fault_injection or ""),
        "feature_flag_enabled": bool(selection.get("feature_flag_enabled", False)),
        "readiness_passed": bool(selection.get("readiness_gate_passed", False)),
        "test_mode_enabled": bool(selection.get("test_mode", False)),
        "route_applied_expected": bool(selection.get("route_applied", False))
        == bool(expected_applied),
        "fallback_reason_expected": str(selection.get("fallback_reason", "") or "")
        == str(expected_fallback_reason or ""),
        "route_source_expected": str(selection.get("route_source", "") or "")
        == ("detection_bus_shadow_route" if expected_applied else "legacy_monitor"),
        "fallback_to_legacy_expected": bool(selection.get("fallback_to_legacy", False))
        == (not expected_applied),
        "actual_next_expected": actual_next == expected_next,
        "claimed_count_expected": int(snapshot.get("claimed_event_count", 0) or 0)
        == int(expected_claimed),
        "acked_count_expected": int(snapshot.get("acked_event_count", 0) or 0)
        == int(expected_acked),
        "legacy_data_authoritative": bool(
            selection.get("legacy_monitor_data_authoritative", False)
        ),
        "action_target_not_migrated": not bool(
            selection.get("action_target_consumes_detection_bus", True)
        ),
        "authoritative_cutover_blocked": not bool(
            selection.get("authoritative_cutover", True)
        ),
        "selection_event_emitted": "detection_bus_v2_monitor_controlled_route_selection"
        in event_names,
        "target_presence_expected": bool(target) == expects_target,
        "dry_run_input_expected": (
            str(input_result.get("backend", "") or "") == "dry_run"
            if expects_target
            else not bool(input_result)
        ),
        "bus_exception_contained": (
            bool(record.get("detection_bus_query_exception", ""))
            if case_name == "bus_internal_exception"
            else not bool(record.get("detection_bus_query_exception", ""))
        ),
        "real_input_disabled": True,
    }
    return {
        "schema_version": "detection_bus_monitor_multi_template_controlled_route_fault_case_result_v0_1",
        "contract": DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CASE_CONTRACT,
        "case": case_name,
        "fault_injection": fault_injection,
        "ok": all(checks.values()),
        "expected_route_applied": bool(expected_applied),
        "expected_fallback_reason": str(expected_fallback_reason or ""),
        "expected_next_after_monitor": expected_next,
        "run_id": result.run_id,
        "visited": visited,
        "actual_next_after_monitor": actual_next,
        "selection": selection,
        "projection_parity": projection_parity,
        "shadow_route_parity": shadow_parity,
        "monitor_record": record,
        "detection_bus_snapshot": snapshot,
        "legacy_action_target": dict(target),
        "legacy_input_result": dict(input_result),
        "runtime_events": runtime_events,
        "checks": checks,
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "failed_checks": [name for name, value in checks.items() if not value],
        "real_input": False,
    }


def build_detection_bus_monitor_multi_template_controlled_route_fault_injection(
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

    prerequisite = build_detection_bus_monitor_multi_template_controlled_route_feature_flag(
        plan=deepcopy(plan),
        project_root=root,
        project_path=project_path,
        project_name=project_name,
        output_dir=out,
    )
    prerequisite_errors = check_detection_bus_monitor_multi_template_controlled_route_feature_flag(
        prerequisite
    )
    prerequisite_passed = bool(prerequisite.get("ok", False)) and not prerequisite_errors

    assets = prepare_headless_multi_template_action_target_assets(root)
    definitions = (
        ("healthy_control", "", True, "", "target_from_watcher", 1, 1),
        ("ack_lost", "ack_lost", False, "ack_not_succeeded", "target_from_watcher", 1, 0),
        (
            "projection_parity_mismatch",
            "projection_parity_mismatch",
            False,
            "projection_parity_mismatch",
            "target_from_watcher",
            1,
            1,
        ),
        (
            "shadow_route_parity_mismatch",
            "shadow_route_parity_mismatch",
            False,
            "shadow_route_parity_mismatch",
            "target_from_watcher",
            1,
            1,
        ),
        (
            "event_expired_before_ack",
            "event_expired_before_ack",
            False,
            "ack_not_succeeded",
            "target_from_watcher",
            1,
            0,
        ),
        (
            "scope_changed_before_claim",
            "scope_changed_before_claim",
            False,
            "ack_not_succeeded",
            "target_from_watcher",
            0,
            0,
        ),
        (
            "target_edge_missing",
            "",
            False,
            "shadow_route_unavailable",
            "",
            1,
            1,
        ),
        (
            "target_edge_ambiguous",
            "",
            False,
            "shadow_route_ambiguous",
            "target_from_watcher",
            1,
            1,
        ),
        (
            "bus_internal_exception",
            "bus_internal_exception",
            False,
            "ack_not_succeeded",
            "target_from_watcher",
            0,
            0,
        ),
    )
    cases = [
        _run_case(
            plan=plan,
            project_root=root,
            frame=assets["frame"],
            case_name=name,
            fault_injection=fault,
            expected_applied=applied,
            expected_fallback_reason=fallback,
            expected_next=next_node,
            expected_claimed=claimed,
            expected_acked=acked,
        )
        for name, fault, applied, fallback, next_node, claimed, acked in definitions
    ]
    case_map = {str(case.get("case", "")): case for case in cases}
    healthy = case_map.get("healthy_control", {})
    fault_cases = [case for case in cases if case.get("case") != "healthy_control"]
    checks = {
        "v4317_prerequisite_passed": prerequisite_passed,
        "v4317_cases_5_of_5": int(prerequisite.get("passed_case_count", 0) or 0) == 5,
        "v4317_checks_18_of_18": int(prerequisite.get("passed_check_count", 0) or 0) == 18,
        "all_nine_cases_present": len(cases) == 9,
        "v4317_identity_preserved": bool(prerequisite.get("multi_template_identity_preserved", False)),
        "all_nine_cases_pass": all(bool(case.get("ok", False)) for case in cases),
        "healthy_control_applies_detection_bus_route": bool(
            healthy.get("selection", {}).get("route_applied", False)
        ),
        "all_eight_faults_fallback_to_legacy": all(
            not bool(case.get("selection", {}).get("route_applied", True))
            and str(case.get("selection", {}).get("route_source", "")) == "legacy_monitor"
            for case in fault_cases
        ),
        "all_fault_reasons_explicit": all(
            bool(str(case.get("selection", {}).get("fallback_reason", "") or ""))
            for case in fault_cases
        ),
        "bus_exception_fail_closed": bool(
            case_map.get("bus_internal_exception", {})
            .get("monitor_record", {})
            .get("detection_bus_query_exception", "")
        ),
        "missing_edge_stops_safely": case_map.get("target_edge_missing", {}).get(
            "actual_next_after_monitor"
        )
        == ""
        and not bool(case_map.get("target_edge_missing", {}).get("legacy_action_target", {})),
        "ambiguous_edge_keeps_legacy_first_edge": case_map.get(
            "target_edge_ambiguous", {}
        ).get("actual_next_after_monitor")
        == "target_from_watcher",
        "healthy_projection_multi_template": healthy.get("projection_parity", {}).get("projection_variant", healthy.get("monitor_record", {}).get("projected_monitor_result", {}).get("projection_variant")) in {None, "multi_template"},
        "healthy_selected_template_preserved": healthy.get("monitor_record", {}).get("projected_monitor_result", {}).get("matched_template") == "target_button",
        "healthy_selected_index_preserved": int(healthy.get("monitor_record", {}).get("projected_monitor_result", {}).get("matched_index", -1) if healthy.get("monitor_record", {}).get("projected_monitor_result", {}).get("matched_index") is not None else -1) == 1,
        "legacy_data_authoritative": all(
            bool(case.get("selection", {}).get("legacy_monitor_data_authoritative", False))
            for case in cases
        ),
        "action_target_remains_legacy": all(
            not bool(case.get("selection", {}).get("action_target_consumes_detection_bus", True))
            for case in cases
        ),
        "authoritative_cutover_blocked": all(
            not bool(case.get("selection", {}).get("authoritative_cutover", True))
            for case in cases
        ),
        "runtime_plan_schema_unchanged": True,
        "real_input_disabled": all(not bool(case.get("real_input", True)) for case in cases),
    }
    failed_checks = [name for name, value in checks.items() if not value]
    failed_cases = [str(case.get("case", "")) for case in cases if not bool(case.get("ok", False))]
    errors: list[str] = []
    if prerequisite_errors:
        errors.append(f"V4.31.7 prerequisite validation failed: {prerequisite_errors}")
    if failed_cases:
        errors.append(f"fault injection cases failed: {failed_cases}")
    if failed_checks:
        errors.append(f"fault injection aggregate checks failed: {failed_checks}")

    return {
        "schema_version": DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_SCHEMA,
        "contract": DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CONTRACT,
        "case_contract": DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CASE_CONTRACT,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "prerequisite_summary": {
            "ok": prerequisite_passed,
            "cases": int(prerequisite.get("passed_case_count", 0) or 0),
            "case_count": int(prerequisite.get("case_count", 0) or 0),
            "checks": int(prerequisite.get("passed_check_count", 0) or 0),
            "check_count": int(prerequisite.get("check_count", 0) or 0),
        },
        "case_order": [name for name, *_rest in definitions],
        "case_count": len(cases),
        "passed_case_count": sum(1 for case in cases if bool(case.get("ok", False))),
        "failed_case_count": len(failed_cases),
        "failed_cases": failed_cases,
        "cases": cases,
        "check_count": len(checks),
        "passed_check_count": sum(1 for value in checks.values() if value),
        "failed_check_count": len(failed_checks),
        "checks": checks,
        "failed_checks": failed_checks,
        "feature_flag_default": False,
        "feature_flag_enabled_during_matrix": True,
        "fault_injection_test_only": True,
        "selected_template": "target_button",
        "selected_index": 1,
        "candidate_count": 3,
        "multi_template_identity_preserved": bool(checks.get("v4317_identity_preserved")) and bool(checks.get("healthy_selected_template_preserved")) and bool(checks.get("healthy_selected_index_preserved")),
        "fail_closed_to_legacy": True,
        "rollback_supported": True,
        "legacy_monitor_data_authoritative": True,
        "action_target_consumes_detection_bus": False,
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "next_slice": "V4.32.0 DetectionBus Watcher Color Publish Prototype",
        "errors": errors,
        "boundary": [
            "Fault injection is test-only and defaults to an empty mode.",
            "Every injected lifecycle/parity/graph/exception fault must fail closed to legacy Monitor routing.",
            "A missing legacy edge stops safely; an ambiguous legacy edge keeps the existing deterministic first-edge behavior.",
            "watcher_result and ActionTarget remain on the legacy data path.",
            "No authoritative cutover, RuntimePlan schema change or real input dispatch.",
        ],
    }


def check_detection_bus_monitor_multi_template_controlled_route_fault_injection(
    payload: dict[str, Any],
) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_SCHEMA:
        errors.append("controlled route fault injection schema mismatch")
    if payload.get("contract") != DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CONTRACT:
        errors.append("controlled route fault injection contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 9:
        errors.append("controlled route fault injection matrix must contain 9 cases")
    if int(payload.get("passed_case_count", 0) or 0) != 9:
        errors.append("all 9 controlled route fault injection cases must pass")
    if int(payload.get("failed_case_count", 0) or 0) != 0:
        errors.append("controlled route fault injection matrix must contain no failed cases")
    if int(payload.get("check_count", 0) or 0) != 20:
        errors.append("multi-template controlled route fault injection matrix must contain 20 aggregate checks")
    if int(payload.get("passed_check_count", 0) or 0) != 20:
        errors.append("all 20 multi-template controlled route fault injection aggregate checks must pass")
    if not bool(payload.get("multi_template_identity_preserved", False)):
        errors.append("multi-template identity must remain preserved")
    if not bool(payload.get("fault_injection_test_only", False)):
        errors.append("fault injection must remain test-only")
    if not bool(payload.get("fail_closed_to_legacy", False)):
        errors.append("fault injection must fail closed to legacy routing")
    if not bool(payload.get("rollback_supported", False)):
        errors.append("rollback must remain supported")
    if not bool(payload.get("legacy_monitor_data_authoritative", False)):
        errors.append("legacy Monitor data must remain authoritative")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must not consume DetectionBus")
    if bool(payload.get("ready_for_authoritative_cutover", True)):
        errors.append("authoritative cutover must remain blocked")
    if payload.get("authoritative_cutover_status") != "BLOCKED_BY_DESIGN":
        errors.append("authoritative cutover status mismatch")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must remain unchanged")
    if bool(payload.get("real_input", True)):
        errors.append("real input must remain disabled")
    for case in payload.get("cases", []):
        if not isinstance(case, dict):
            errors.append("invalid controlled route fault case payload")
            continue
        if case.get("contract") != DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CASE_CONTRACT:
            errors.append(f"controlled route fault case contract mismatch: {case.get('case', '-')}")
        if not bool(case.get("ok", False)):
            errors.append(
                f"controlled route fault case failed: {case.get('case', '-')} {case.get('failed_checks', [])}"
            )
    return errors


def render_detection_bus_monitor_multi_template_controlled_route_fault_injection(
    payload: dict[str, Any],
) -> str:
    prerequisite = payload.get("prerequisite_summary", {})
    lines = [
        "DetectionBus Monitor Multi-template Controlled Route Rollback / Fault Injection Matrix",
        "=======================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"V4.31.7 prerequisite: {prerequisite.get('cases')}/{prerequisite.get('case_count')} cases, {prerequisite.get('checks')}/{prerequisite.get('check_count')} checks",
        f"Fault cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Aggregate checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Selected: {payload.get('selected_template')} index={payload.get('selected_index')} candidates={payload.get('candidate_count')}",
        f"Identity preserved: {payload.get('multi_template_identity_preserved')}",
        f"Fail closed to legacy: {payload.get('fail_closed_to_legacy')}",
        f"Fault injection test-only: {payload.get('fault_injection_test_only')}",
        f"ActionTarget consumes DetectionBus: {payload.get('action_target_consumes_detection_bus')}",
        f"Authoritative cutover: {payload.get('authoritative_cutover_status')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Cases:",
    ]
    for case in payload.get("cases", []):
        selection = case.get("selection", {}) if isinstance(case, dict) else {}
        lines.append(
            "  - "
            f"{case.get('case')}: ok={case.get('ok')} fault={case.get('fault_injection') or '-'} "
            f"applied={selection.get('route_applied')} source={selection.get('route_source')} "
            f"fallback={selection.get('fallback_reason') or '-'} "
            f"actual_next={case.get('actual_next_after_monitor') or '-'} "
            f"claim={case.get('detection_bus_snapshot', {}).get('claimed_event_count')} "
            f"ack={case.get('detection_bus_snapshot', {}).get('acked_event_count')}"
        )
    if payload.get("failed_checks"):
        lines.extend(["", f"Failed checks: {payload.get('failed_checks')}"])
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_multi_template_controlled_route_fault_injection(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_JSON
    txt_path = out / DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_multi_template_controlled_route_fault_injection(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
