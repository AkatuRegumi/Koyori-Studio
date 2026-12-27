from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_monitor_promotion_readiness import (
    build_detection_bus_monitor_promotion_readiness,
    check_detection_bus_monitor_promotion_readiness,
)
from .detection_bus_preflight import DetectionBusPrototype
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import run_minimal_runtime_plan
from .watcher_template_headless_routing import (
    WatcherTemplateHeadlessProbeExecutor,
    prepare_watcher_template_headless_assets,
)

DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_SCHEMA = (
    "detection_bus_monitor_controlled_route_feature_flag_report_v0_1"
)
DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CONTRACT = (
    "detection_bus_monitor_default_off_controlled_route_feature_flag_v0_1"
)
DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CASE_CONTRACT = (
    "detection_bus_monitor_controlled_route_feature_flag_case_v0_1"
)
DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_JSON = (
    "detection_bus_monitor_controlled_route_feature_flag.json"
)
DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_TXT = (
    "detection_bus_monitor_controlled_route_feature_flag.txt"
)


def _actual_next_after_monitor(visited: list[str]) -> str:
    if "monitor_poll" not in visited:
        return ""
    index = visited.index("monitor_poll")
    return str(visited[index + 1]) if index + 1 < len(visited) else ""


def _run_case(
    *,
    plan: RuntimePlan,
    project_root: Path,
    frame: Any,
    case_name: str,
    feature_flag_enabled: bool,
    readiness_gate_passed: bool,
    test_mode: bool,
    expected_applied: bool,
    expected_fallback_reason: str,
) -> dict[str, Any]:
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings["event_ttl_ms"] = 1000
    runtime_plan.settings["event_max_age_ms"] = 1000
    runtime_plan.settings["detection_bus_controlled_route_case"] = case_name

    executor = WatcherTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=project_root,
        frame=frame,
        routing_report={
            "schema_version": "detection_bus_monitor_controlled_route_feature_flag_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "detection_bus_v2_monitor_ack_on_legacy_accept_enabled": True,
            "detection_bus_v2_monitor_result_projection_enabled": True,
            "detection_bus_v2_monitor_shadow_route_decision_enabled": True,
            "detection_bus_v2_monitor_controlled_route_feature_flag": feature_flag_enabled,
            "detection_bus_v2_monitor_controlled_route_readiness_passed": readiness_gate_passed,
            "detection_bus_v2_monitor_controlled_route_test_mode": test_mode,
            "legacy_monitor_data_authoritative": True,
            "action_target_consumes_detection_bus": False,
        },
    )
    run_id = f"run_detection_bus_monitor_controlled_route_{case_name}"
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
        detection_bus_v2_monitor_controlled_route_feature_flag=feature_flag_enabled,
        detection_bus_v2_monitor_controlled_route_readiness_passed=readiness_gate_passed,
        detection_bus_v2_monitor_controlled_route_test_mode=test_mode,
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
    monitor_output = (
        result.data_outputs.get("monitor_poll", {})
        if isinstance(result.data_outputs.get("monitor_poll"), dict)
        else {}
    )
    output_selection = (
        deepcopy(monitor_output.get("detection_bus_v2_monitor_controlled_route_selection"))
        if isinstance(monitor_output.get("detection_bus_v2_monitor_controlled_route_selection"), dict)
        else {}
    )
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
    snapshot = bus.snapshot()
    visited = list(result.visited)
    event_names = [str(item.get("event", "")) for item in runtime_events]
    ordered = all(
        event in event_names
        for event in (
            "detection_bus_v2_monitor_query_claim",
            "detection_bus_v2_monitor_ack_on_legacy_accept",
            "detection_bus_v2_monitor_result_projection",
            "detection_bus_v2_monitor_shadow_route_decision",
            "detection_bus_v2_monitor_controlled_route_selection",
        )
    )
    if ordered:
        ordered = (
            event_names.index("detection_bus_v2_monitor_query_claim")
            < event_names.index("detection_bus_v2_monitor_ack_on_legacy_accept")
            < event_names.index("detection_bus_v2_monitor_result_projection")
            < event_names.index("detection_bus_v2_monitor_shadow_route_decision")
            < event_names.index("detection_bus_v2_monitor_controlled_route_selection")
        )

    checks = {
        "runtime_ok": bool(result.ok),
        "single_monitor_record": len(records) == 1,
        "selection_schema": selection.get("schema_version")
        == "detection_bus_monitor_controlled_route_selection_v0_1",
        "feature_flag_value": bool(selection.get("feature_flag_enabled", False))
        == bool(feature_flag_enabled),
        "readiness_value": bool(selection.get("readiness_gate_passed", False))
        == bool(readiness_gate_passed),
        "test_mode_value": bool(selection.get("test_mode", False)) == bool(test_mode),
        "route_applied_expected": bool(selection.get("route_applied", False))
        == bool(expected_applied),
        "fallback_reason_expected": str(selection.get("fallback_reason", "") or "")
        == str(expected_fallback_reason or ""),
        "route_source_expected": str(selection.get("route_source", "") or "")
        == ("detection_bus_shadow_route" if expected_applied else "legacy_monitor"),
        "candidate_destination_visible": str(selection.get("candidate_dst_node", "") or "")
        == "target_from_watcher",
        "selected_destination_expected": str(selection.get("selected_dst_node", "") or "")
        == ("target_from_watcher" if expected_applied else ""),
        "rollback_supported": bool(selection.get("rollback_supported", False)),
        "legacy_data_authoritative": bool(
            selection.get("legacy_monitor_data_authoritative", False)
        ),
        "action_target_not_migrated": not bool(
            selection.get("action_target_consumes_detection_bus", True)
        ),
        "authoritative_cutover_blocked": not bool(
            selection.get("authoritative_cutover", True)
        ),
        "projection_parity_22_of_22": bool(projection_parity.get("matched", False))
        and int(projection_parity.get("passed", 0) or 0) == 22
        and int(projection_parity.get("total", 0) or 0) == 22,
        "shadow_parity_13_of_13": bool(shadow_parity.get("matched", False))
        and int(shadow_parity.get("passed", 0) or 0) == 13
        and int(shadow_parity.get("total", 0) or 0) == 13,
        "single_claim": int(snapshot.get("claimed_event_count", 0) or 0) == 1,
        "single_ack": int(snapshot.get("acked_event_count", 0) or 0) == 1,
        "actual_next_target": _actual_next_after_monitor(visited) == "target_from_watcher",
        "legacy_action_target_created": bool(target),
        "dry_run_input": str(input_result.get("backend", "") or "") == "dry_run",
        "output_selection_matches_record": output_selection == selection,
        "lifecycle_order_valid": ordered,
    }
    return {
        "schema_version": "detection_bus_monitor_controlled_route_case_result_v0_1",
        "contract": DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CASE_CONTRACT,
        "case": case_name,
        "ok": all(checks.values()),
        "feature_flag_enabled": bool(feature_flag_enabled),
        "readiness_gate_passed": bool(readiness_gate_passed),
        "test_mode": bool(test_mode),
        "expected_route_applied": bool(expected_applied),
        "expected_fallback_reason": str(expected_fallback_reason or ""),
        "run_id": result.run_id,
        "visited": visited,
        "actual_next_after_monitor": _actual_next_after_monitor(visited),
        "selection": selection,
        "projection_parity": projection_parity,
        "shadow_route_parity": shadow_parity,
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


def build_detection_bus_monitor_controlled_route_feature_flag(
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

    readiness = build_detection_bus_monitor_promotion_readiness(
        plan=deepcopy(plan),
        project_root=root,
        project_path=project_path,
        project_name=project_name,
        output_dir=out,
    )
    readiness_errors = check_detection_bus_monitor_promotion_readiness(readiness)
    readiness_passed = bool(readiness.get("ok", False)) and not readiness_errors

    assets = prepare_watcher_template_headless_assets(root, output_dir=out)
    definitions = (
        ("default_off", False, readiness_passed, True, False, "feature_flag_disabled"),
        ("enabled_after_readiness", True, readiness_passed, True, True, ""),
        ("readiness_blocked", True, False, True, False, "readiness_gate_not_passed"),
        ("test_mode_blocked", True, readiness_passed, False, False, "test_mode_required"),
        ("rollback_disabled", False, readiness_passed, True, False, "feature_flag_disabled"),
    )
    cases = [
        _run_case(
            plan=plan,
            project_root=root,
            frame=assets["frame"],
            case_name=name,
            feature_flag_enabled=flag,
            readiness_gate_passed=gate,
            test_mode=test_mode,
            expected_applied=expected_applied,
            expected_fallback_reason=fallback,
        )
        for name, flag, gate, test_mode, expected_applied, fallback in definitions
    ]

    case_map = {str(case.get("case", "")): case for case in cases}
    enabled_case = case_map.get("enabled_after_readiness", {})
    rollback_case = case_map.get("rollback_disabled", {})
    default_case = case_map.get("default_off", {})
    checks = {
        "readiness_gate_passed": readiness_passed,
        "readiness_19_of_19": int(readiness.get("passed_gate_check_count", 0) or 0) == 19
        and int(readiness.get("gate_check_count", 0) or 0) == 19,
        "all_five_cases_present": len(cases) == 5,
        "all_five_cases_pass": all(bool(case.get("ok", False)) for case in cases),
        "feature_flag_default_off": not bool(default_case.get("selection", {}).get("feature_flag_enabled", True)),
        "default_off_uses_legacy": str(default_case.get("selection", {}).get("route_source", ""))
        == "legacy_monitor",
        "enabled_route_applied": bool(enabled_case.get("selection", {}).get("route_applied", False)),
        "enabled_route_source_detection_bus": str(
            enabled_case.get("selection", {}).get("route_source", "")
        )
        == "detection_bus_shadow_route",
        "rollback_disables_route_immediately": not bool(
            rollback_case.get("selection", {}).get("route_applied", True)
        ),
        "rollback_returns_to_legacy": str(
            rollback_case.get("selection", {}).get("route_source", "")
        )
        == "legacy_monitor",
        "actual_route_stable_across_enable_and_rollback": enabled_case.get(
            "actual_next_after_monitor"
        )
        == rollback_case.get("actual_next_after_monitor")
        == "target_from_watcher",
        "action_target_remains_legacy": all(
            not bool(case.get("selection", {}).get("action_target_consumes_detection_bus", True))
            for case in cases
        ),
        "authoritative_cutover_blocked": all(
            not bool(case.get("selection", {}).get("authoritative_cutover", True))
            for case in cases
        ),
        "real_input_disabled": all(not bool(case.get("real_input", True)) for case in cases),
    }
    failed_checks = [name for name, value in checks.items() if not value]
    failed_cases = [str(case.get("case", "")) for case in cases if not bool(case.get("ok", False))]
    errors: list[str] = []
    if readiness_errors:
        errors.append(f"readiness validation failed: {readiness_errors}")
    if failed_cases:
        errors.append(f"controlled route cases failed: {failed_cases}")
    if failed_checks:
        errors.append(f"controlled route feature flag checks failed: {failed_checks}")

    return {
        "schema_version": DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CONTRACT,
        "case_contract": DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CASE_CONTRACT,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "readiness_summary": {
            "ok": readiness_passed,
            "stages": int(readiness.get("passed_stage_count", 0) or 0),
            "stage_count": int(readiness.get("stage_count", 0) or 0),
            "checks": int(readiness.get("passed_gate_check_count", 0) or 0),
            "check_count": int(readiness.get("gate_check_count", 0) or 0),
            "status": str(readiness.get("promotion_status", "") or ""),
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
        "readiness_required": True,
        "test_mode_required": True,
        "rollback_supported": True,
        "legacy_monitor_data_authoritative": True,
        "monitor_route_can_be_controlled_in_test_mode": True,
        "action_target_consumes_detection_bus": False,
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "next_slice": "V4.30.9 DetectionBus Controlled Route Rollback / Fault Injection Matrix",
        "errors": errors,
        "boundary": [
            "The controlled route feature flag defaults to disabled.",
            "It may apply only when the V4.30.7 readiness gate passed, test mode is explicit and the lifecycle/parity gates remain green.",
            "Disabling the flag immediately restores legacy Monitor route selection.",
            "Only the Monitor next exec edge may be selected from DetectionBus; watcher_result data and ActionTarget consumption remain legacy.",
            "No authoritative cutover, RuntimePlan schema change or real input dispatch.",
        ],
    }


def check_detection_bus_monitor_controlled_route_feature_flag(
    payload: dict[str, Any],
) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_SCHEMA:
        errors.append("controlled route feature flag schema mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CONTRACT:
        errors.append("controlled route feature flag contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 5:
        errors.append("controlled route feature flag must contain 5 cases")
    if int(payload.get("passed_case_count", 0) or 0) != 5:
        errors.append("all 5 controlled route feature flag cases must pass")
    if int(payload.get("failed_case_count", 0) or 0) != 0:
        errors.append("controlled route feature flag must contain no failed cases")
    if int(payload.get("check_count", 0) or 0) != 14:
        errors.append("controlled route feature flag must contain 14 aggregate checks")
    if int(payload.get("passed_check_count", 0) or 0) != 14:
        errors.append("all 14 aggregate checks must pass")
    if int(payload.get("failed_check_count", 0) or 0) != 0:
        errors.append("controlled route feature flag must contain no failed aggregate checks")
    if bool(payload.get("feature_flag_default", True)):
        errors.append("controlled route feature flag must default off")
    if not bool(payload.get("readiness_required", False)):
        errors.append("readiness gate must be required")
    if not bool(payload.get("test_mode_required", False)):
        errors.append("test mode must be required")
    if not bool(payload.get("rollback_supported", False)):
        errors.append("rollback must be supported")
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
            errors.append("invalid controlled route case payload")
            continue
        if case.get("contract") != DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CASE_CONTRACT:
            errors.append(f"controlled route case contract mismatch: {case.get('case', '-')}")
        if not bool(case.get("ok", False)):
            errors.append(
                f"controlled route case failed: {case.get('case', '-')} {case.get('failed_checks', [])}"
            )
    return errors


def render_detection_bus_monitor_controlled_route_feature_flag(
    payload: dict[str, Any],
) -> str:
    readiness = payload.get("readiness_summary", {})
    lines = [
        "DetectionBus Monitor Controlled Route Feature Flag Prototype",
        "=============================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Readiness: {readiness.get('stages')}/{readiness.get('stage_count')} stages, {readiness.get('checks')}/{readiness.get('check_count')} checks",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Aggregate checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Feature flag default: {payload.get('feature_flag_default')}",
        f"Readiness required: {payload.get('readiness_required')}",
        f"Test mode required: {payload.get('test_mode_required')}",
        f"Rollback supported: {payload.get('rollback_supported')}",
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
            f"{case.get('case')}: ok={case.get('ok')} flag={selection.get('feature_flag_enabled')} "
            f"readiness={selection.get('readiness_gate_passed')} test={selection.get('test_mode')} "
            f"applied={selection.get('route_applied')} source={selection.get('route_source')} "
            f"fallback={selection.get('fallback_reason') or '-'} actual_next={case.get('actual_next_after_monitor')}"
        )
    if payload.get("failed_checks"):
        lines.extend(["", f"Failed checks: {payload.get('failed_checks')}"])
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_controlled_route_feature_flag(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_JSON
    txt_path = out / DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_controlled_route_feature_flag(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
