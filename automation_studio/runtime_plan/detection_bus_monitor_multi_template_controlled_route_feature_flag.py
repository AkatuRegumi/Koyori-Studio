from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_monitor_multi_template_promotion_readiness import (
    build_detection_bus_monitor_multi_template_promotion_readiness,
    check_detection_bus_monitor_multi_template_promotion_readiness,
)
from .detection_bus_preflight import DetectionBusPrototype
from .headless_multi_template_action_target import prepare_headless_multi_template_action_target_assets
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import run_minimal_runtime_plan
from .watcher_multi_template_headless_routing import WatcherMultiTemplateHeadlessProbeExecutor

SCHEMA = "detection_bus_monitor_multi_template_controlled_route_feature_flag_report_v0_1"
CONTRACT = "detection_bus_monitor_multi_template_default_off_controlled_route_feature_flag_v0_1"
CASE_CONTRACT = "detection_bus_monitor_multi_template_controlled_route_feature_flag_case_v0_1"
JSON_NAME = "detection_bus_monitor_multi_template_controlled_route_feature_flag.json"
TXT_NAME = "detection_bus_monitor_multi_template_controlled_route_feature_flag.txt"

_MONITOR = "monitor_poll"
_TARGET = "target_from_watcher"
_INPUT = "click_target"
_EXPECTED_TEMPLATE = "target_button"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _actual_next(visited: list[str]) -> str:
    if _MONITOR not in visited:
        return ""
    index = visited.index(_MONITOR)
    return str(visited[index + 1]) if index + 1 < len(visited) else ""


def _run_case(
    *,
    plan: RuntimePlan,
    root: Path,
    frame: Any,
    case_name: str,
    feature_flag: bool,
    readiness_passed: bool,
    test_mode: bool,
    expected_applied: bool,
    expected_fallback: str,
) -> dict[str, Any]:
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings.update({
        "event_ttl_ms": 1000,
        "event_max_age_ms": 1000,
        "detection_bus_multi_template_controlled_route_case": case_name,
    })
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=root,
        frame=frame,
        routing_report={
            "schema_version": "detection_bus_monitor_multi_template_controlled_route_feature_flag_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "detection_bus_v2_monitor_ack_on_legacy_accept_enabled": True,
            "selected_template_identity_gate_enabled": True,
            "detection_bus_v2_monitor_result_projection_enabled": True,
            "detection_bus_v2_monitor_shadow_route_decision_enabled": True,
            "detection_bus_v2_monitor_controlled_route_feature_flag": feature_flag,
            "detection_bus_v2_monitor_controlled_route_readiness_passed": readiness_passed,
            "detection_bus_v2_monitor_controlled_route_test_mode": test_mode,
            "legacy_monitor_data_authoritative": True,
            "action_target_consumes_detection_bus": False,
        },
    )
    run_id = f"run_detection_bus_multi_template_controlled_route_{case_name}"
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
        detection_bus_v2_monitor_controlled_route_feature_flag=feature_flag,
        detection_bus_v2_monitor_controlled_route_readiness_passed=readiness_passed,
        detection_bus_v2_monitor_controlled_route_test_mode=test_mode,
    )

    records = [dict(item) for item in result.detection_bus_v2_monitor_results]
    record = records[0] if records else {}
    selection = deepcopy(_dict(record.get("controlled_route_selection")))
    projection = deepcopy(_dict(record.get("projected_monitor_result")))
    projection_parity = deepcopy(_dict(record.get("projection_parity")))
    shadow = deepcopy(_dict(record.get("shadow_route_decision")))
    shadow_parity = deepcopy(_dict(record.get("shadow_route_parity")))
    output = _dict(result.data_outputs.get(_MONITOR))
    output_selection = deepcopy(_dict(output.get("detection_bus_v2_monitor_controlled_route_selection")))
    target = _dict(result.action_targets.get(_TARGET))
    input_result = _dict(result.input_results.get(_INPUT))
    snapshot = bus.snapshot()
    visited = list(result.visited)
    names = [str(item.get("event", "")) for item in runtime_events]
    lifecycle = (
        "detection_bus_v2_monitor_query_claim",
        "detection_bus_v2_monitor_ack_on_legacy_accept",
        "detection_bus_v2_monitor_result_projection",
        "detection_bus_v2_monitor_shadow_route_decision",
        "detection_bus_v2_monitor_controlled_route_selection",
    )
    ordered = all(name in names for name in lifecycle)
    if ordered:
        ordered = all(names.index(lifecycle[i]) < names.index(lifecycle[i + 1]) for i in range(len(lifecycle) - 1))

    checks = {
        "runtime_ok": bool(result.ok),
        "single_monitor_record": len(records) == 1,
        "selection_schema": selection.get("schema_version") == "detection_bus_monitor_controlled_route_selection_v0_1",
        "feature_flag_value": bool(selection.get("feature_flag_enabled")) == feature_flag,
        "readiness_value": bool(selection.get("readiness_gate_passed")) == readiness_passed,
        "test_mode_value": bool(selection.get("test_mode")) == test_mode,
        "route_applied_expected": bool(selection.get("route_applied")) == expected_applied,
        "fallback_reason_expected": str(selection.get("fallback_reason", "") or "") == expected_fallback,
        "route_source_expected": str(selection.get("route_source", "")) == ("detection_bus_shadow_route" if expected_applied else "legacy_monitor"),
        "candidate_destination_visible": str(selection.get("candidate_dst_node", "")) == _TARGET,
        "selected_destination_expected": str(selection.get("selected_dst_node", "")) == (_TARGET if expected_applied else ""),
        "projection_variant_multi_template": projection.get("projection_variant") == "multi_template",
        "selected_template_preserved": str(projection.get("matched_template", "")) == _EXPECTED_TEMPLATE,
        "selected_index_preserved": int(projection.get("matched_index", -1) or -1) == 1,
        "candidate_count_preserved": int(projection.get("candidate_count", 0) or 0) == 3,
        "projection_parity_28_of_28": bool(projection_parity.get("matched")) and int(projection_parity.get("passed", 0) or 0) == 28 and int(projection_parity.get("total", 0) or 0) == 28,
        "shadow_parity_13_of_13": bool(shadow_parity.get("matched")) and int(shadow_parity.get("passed", 0) or 0) == 13 and int(shadow_parity.get("total", 0) or 0) == 13,
        "shadow_identity_preserved": str(shadow.get("projection_variant", "")) == "multi_template" and str(shadow.get("projection_matched_template", "")) == _EXPECTED_TEMPLATE,
        "single_claim": int(snapshot.get("claimed_event_count", 0) or 0) == 1,
        "single_ack": int(snapshot.get("acked_event_count", 0) or 0) == 1,
        "actual_next_target": _actual_next(visited) == _TARGET,
        "legacy_action_target_created": bool(target),
        "dry_run_input": str(input_result.get("backend", "")) == "dry_run",
        "output_selection_matches_record": output_selection == selection,
        "lifecycle_order_valid": ordered,
        "rollback_supported": bool(selection.get("rollback_supported")),
        "legacy_data_authoritative": bool(selection.get("legacy_monitor_data_authoritative")),
        "action_target_not_migrated": not bool(selection.get("action_target_consumes_detection_bus", True)),
        "authoritative_cutover_blocked": not bool(selection.get("authoritative_cutover", True)),
    }
    return {
        "schema_version": "detection_bus_monitor_multi_template_controlled_route_case_result_v0_1",
        "contract": CASE_CONTRACT,
        "case": case_name,
        "ok": all(checks.values()),
        "feature_flag_enabled": feature_flag,
        "readiness_gate_passed": readiness_passed,
        "test_mode": test_mode,
        "expected_route_applied": expected_applied,
        "expected_fallback_reason": expected_fallback,
        "run_id": result.run_id,
        "visited": visited,
        "actual_next_after_monitor": _actual_next(visited),
        "selection": selection,
        "projection": projection,
        "projection_parity": projection_parity,
        "shadow_route_decision": shadow,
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


def build_detection_bus_monitor_multi_template_controlled_route_feature_flag(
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
    readiness = build_detection_bus_monitor_multi_template_promotion_readiness(
        plan=deepcopy(plan), project_root=root, project_path=project_path,
        project_name=project_name, output_dir=out,
    )
    readiness_errors = check_detection_bus_monitor_multi_template_promotion_readiness(readiness)
    readiness_passed = bool(readiness.get("ok")) and not readiness_errors
    assets = prepare_headless_multi_template_action_target_assets(root)
    definitions = (
        ("default_off", False, readiness_passed, True, False, "feature_flag_disabled"),
        ("enabled_after_readiness", True, readiness_passed, True, True, ""),
        ("readiness_blocked", True, False, True, False, "readiness_gate_not_passed"),
        ("test_mode_blocked", True, readiness_passed, False, False, "test_mode_required"),
        ("rollback_disabled", False, readiness_passed, True, False, "feature_flag_disabled"),
    )
    cases = [
        _run_case(
            plan=plan, root=root, frame=assets["frame"], case_name=name,
            feature_flag=flag, readiness_passed=gate, test_mode=test_mode,
            expected_applied=applied, expected_fallback=fallback,
        )
        for name, flag, gate, test_mode, applied, fallback in definitions
    ]
    case_map = {str(case.get("case", "")): case for case in cases}
    default = case_map.get("default_off", {})
    enabled = case_map.get("enabled_after_readiness", {})
    rollback = case_map.get("rollback_disabled", {})
    checks = {
        "readiness_gate_passed": readiness_passed,
        "readiness_28_of_28": int(readiness.get("passed_gate_check_count", 0) or 0) == 28 and int(readiness.get("gate_check_count", 0) or 0) == 28,
        "all_five_cases_present": len(cases) == 5,
        "all_five_cases_pass": all(bool(case.get("ok")) for case in cases),
        "feature_flag_default_off": not bool(default.get("selection", {}).get("feature_flag_enabled", True)),
        "default_off_uses_legacy": str(default.get("selection", {}).get("route_source", "")) == "legacy_monitor",
        "enabled_route_applied": bool(enabled.get("selection", {}).get("route_applied")),
        "enabled_route_source_detection_bus": str(enabled.get("selection", {}).get("route_source", "")) == "detection_bus_shadow_route",
        "enabled_projection_multi_template": enabled.get("projection", {}).get("projection_variant") == "multi_template",
        "enabled_identity_preserved": str(enabled.get("projection", {}).get("matched_template", "")) == _EXPECTED_TEMPLATE and int(enabled.get("projection", {}).get("matched_index", -1) or -1) == 1,
        "enabled_projection_28_of_28": int(enabled.get("projection_parity", {}).get("passed", 0) or 0) == 28 and int(enabled.get("projection_parity", {}).get("total", 0) or 0) == 28,
        "enabled_shadow_13_of_13": int(enabled.get("shadow_route_parity", {}).get("passed", 0) or 0) == 13 and int(enabled.get("shadow_route_parity", {}).get("total", 0) or 0) == 13,
        "rollback_disables_route_immediately": not bool(rollback.get("selection", {}).get("route_applied", True)),
        "rollback_returns_to_legacy": str(rollback.get("selection", {}).get("route_source", "")) == "legacy_monitor",
        "actual_route_stable": enabled.get("actual_next_after_monitor") == rollback.get("actual_next_after_monitor") == _TARGET,
        "action_target_remains_legacy": all(not bool(case.get("selection", {}).get("action_target_consumes_detection_bus", True)) for case in cases),
        "authoritative_cutover_blocked": all(not bool(case.get("selection", {}).get("authoritative_cutover", True)) for case in cases),
        "real_input_disabled": all(not bool(case.get("real_input", True)) for case in cases),
    }
    failed_checks = [name for name, value in checks.items() if not value]
    failed_cases = [str(case.get("case", "")) for case in cases if not bool(case.get("ok"))]
    errors: list[str] = []
    if readiness_errors:
        errors.append(f"readiness validation failed: {readiness_errors}")
    if failed_cases:
        errors.append(f"controlled route cases failed: {failed_cases}")
    if failed_checks:
        errors.append(f"controlled route checks failed: {failed_checks}")
    return {
        "schema_version": SCHEMA,
        "contract": CONTRACT,
        "case_contract": CASE_CONTRACT,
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
            "identity_preserved": bool(readiness.get("multi_template_identity_preserved")),
        },
        "case_order": [name for name, *_ in definitions],
        "case_count": len(cases),
        "passed_case_count": sum(1 for case in cases if bool(case.get("ok"))),
        "failed_case_count": len(failed_cases),
        "failed_cases": failed_cases,
        "cases": cases,
        "check_count": len(checks),
        "passed_check_count": sum(1 for value in checks.values() if value),
        "failed_check_count": len(failed_checks),
        "checks": checks,
        "failed_checks": failed_checks,
        "selected_template": _EXPECTED_TEMPLATE,
        "selected_index": 1,
        "candidate_count": 3,
        "multi_template_identity_preserved": bool(checks["enabled_identity_preserved"]),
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
        "next_slice": "V4.31.8 DetectionBus Monitor Multi-template Controlled Route Rollback / Fault Injection Matrix",
        "errors": errors,
        "boundary": [
            "The multi-template controlled route feature flag defaults to disabled.",
            "It may apply only after the V4.31.6 readiness gate passes, test mode is explicit, dry-run is active and all lifecycle/parity gates remain green.",
            "Disabling the flag immediately restores legacy Monitor route selection.",
            "Only the Monitor next exec edge may be selected from DetectionBus; watcher_result data and ActionTarget remain legacy.",
            "No authoritative cutover, RuntimePlan schema change or real input dispatch.",
        ],
    }


def check_detection_bus_monitor_multi_template_controlled_route_feature_flag(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != SCHEMA:
        errors.append("schema mismatch")
    if payload.get("contract") != CONTRACT:
        errors.append("contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 5 or int(payload.get("passed_case_count", 0) or 0) != 5 or int(payload.get("failed_case_count", 0) or 0) != 0:
        errors.append("all 5 controlled route cases must pass")
    if int(payload.get("check_count", 0) or 0) != 18 or int(payload.get("passed_check_count", 0) or 0) != 18 or int(payload.get("failed_check_count", 0) or 0) != 0:
        errors.append("all 18 aggregate checks must pass")
    if bool(payload.get("feature_flag_default", True)):
        errors.append("feature flag must default off")
    if not bool(payload.get("readiness_required")) or not bool(payload.get("test_mode_required")):
        errors.append("readiness and test mode must be required")
    if not bool(payload.get("rollback_supported")):
        errors.append("rollback must be supported")
    if not bool(payload.get("multi_template_identity_preserved")):
        errors.append("multi-template identity must be preserved")
    if not bool(payload.get("legacy_monitor_data_authoritative")) or bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("legacy data authority boundary mismatch")
    if bool(payload.get("ready_for_authoritative_cutover", True)) or payload.get("authoritative_cutover_status") != "BLOCKED_BY_DESIGN":
        errors.append("authoritative cutover must remain blocked")
    if bool(payload.get("runtime_plan_schema_changed", True)) or bool(payload.get("real_input", True)):
        errors.append("schema/input boundary mismatch")
    for case in payload.get("cases", []):
        if not isinstance(case, dict) or case.get("contract") != CASE_CONTRACT or not bool(case.get("ok")):
            errors.append(f"invalid controlled route case: {getattr(case, 'get', lambda *_: '-')('case', '-')}")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_multi_template_controlled_route_feature_flag(payload: dict[str, Any]) -> str:
    readiness = _dict(payload.get("readiness_summary"))
    lines = [
        "DetectionBus Monitor Multi-template Controlled Route Feature Flag Prototype",
        "==========================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Readiness: {readiness.get('stages')}/{readiness.get('stage_count')} stages, {readiness.get('checks')}/{readiness.get('check_count')} checks",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Aggregate checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Selected: {payload.get('selected_template')} index={payload.get('selected_index')} candidates={payload.get('candidate_count')}",
        f"Identity preserved: {payload.get('multi_template_identity_preserved')}",
        f"Feature flag default: {payload.get('feature_flag_default')}",
        f"Rollback supported: {payload.get('rollback_supported')}",
        f"Authoritative cutover: {payload.get('ready_for_authoritative_cutover')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Cases:",
    ]
    for case in payload.get("cases", []):
        selection = _dict(case.get("selection"))
        lines.append(
            f"  - {case.get('case')}: ok={case.get('ok')} applied={selection.get('route_applied')} "
            f"source={selection.get('route_source')} fallback={selection.get('fallback_reason') or '-'} "
            f"projection={case.get('projection_parity', {}).get('passed')}/{case.get('projection_parity', {}).get('total')} "
            f"route={case.get('shadow_route_parity', {}).get('passed')}/{case.get('shadow_route_parity', {}).get('total')}"
        )
    if payload.get("errors"):
        lines += ["", "Errors:"] + [f"  - {item}" for item in payload.get("errors", [])]
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_multi_template_controlled_route_feature_flag(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / JSON_NAME
    txt_path = out / TXT_NAME
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_multi_template_controlled_route_feature_flag(payload), encoding="utf-8")
    return json_path, txt_path
