from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_monitor_wait_event_controlled_route_feature_flag import (
    build_detection_bus_monitor_wait_event_controlled_route_feature_flag,
    check_detection_bus_monitor_wait_event_controlled_route_feature_flag,
)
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

SCHEMA = "detection_bus_monitor_wait_event_controlled_route_rollback_fault_injection_matrix_v0_1"
CONTRACT = "detection_bus_monitor_wait_event_controlled_route_fail_closed_rollback_v0_1"
CASE_CONTRACT = "detection_bus_monitor_wait_event_controlled_route_fault_injection_case_v0_1"
JSON_NAME = "detection_bus_monitor_wait_event_controlled_route_fault_injection.json"
TXT_NAME = "detection_bus_monitor_wait_event_controlled_route_fault_injection.txt"

_MONITOR = "monitor_poll"
_EVENT_DST = "log_done"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _dynamic_record(result: RuntimeRunResult) -> dict[str, Any]:
    for item in result.detection_bus_v2_monitor_results:
        if isinstance(item, dict) and item.get("contract") == DYNAMIC_WAIT_QUERY_CONTRACT:
            return deepcopy(item)
    return {}


def _actual_next(visited: list[str]) -> str:
    if _MONITOR not in visited:
        return ""
    index = visited.index(_MONITOR)
    return str(visited[index + 1]) if index + 1 < len(visited) else ""


def _run_case(
    *,
    plan: RuntimePlan,
    root: Path,
    output_dir: Path,
    case_name: str,
    fault_injection: str,
    expected_applied: bool,
    expected_fallback: str,
    expected_rollback: bool,
) -> dict[str, Any]:
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings.update({
        "event_ttl_ms": GUARDED_ACK_TEST_EVENT_TTL_MS,
        "event_max_age_ms": GUARDED_ACK_TEST_EVENT_TTL_MS,
        "detection_bus_wait_event_controlled_route_fault_case": case_name,
    })
    assets = prepare_watcher_template_headless_assets(root, output_dir=output_dir)
    executor = WatcherTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=root,
        frame=assets["frame"],
        routing_report={
            "schema_version": "detection_bus_monitor_wait_event_controlled_route_fault_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_wait_event_dynamic_query_claim_enabled": True,
            "detection_bus_v2_monitor_wait_event_result_projection_enabled": True,
            "detection_bus_v2_monitor_wait_event_guarded_ack_enabled": True,
            "detection_bus_v2_monitor_wait_event_shadow_route_decision_enabled": True,
            "detection_bus_v2_monitor_wait_event_controlled_route_feature_flag": True,
            "detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed": True,
            "detection_bus_v2_monitor_wait_event_controlled_route_test_mode": True,
            "detection_bus_v2_monitor_wait_event_controlled_route_fault_injection": fault_injection,
            "legacy_monitor_data_authoritative": True,
            "action_target_consumes_detection_bus": False,
        },
    )
    run_id = f"run_wait_event_controlled_route_fault_{case_name}"
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=GUARDED_ACK_TEST_EVENT_TTL_MS)
    runtime_events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        runtime_event_callback=runtime_events.append,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_wait_event_dynamic_query_claim=True,
        detection_bus_v2_monitor_wait_event_result_projection=True,
        detection_bus_v2_monitor_wait_event_guarded_ack=True,
        detection_bus_v2_monitor_wait_event_shadow_route_decision=True,
        detection_bus_v2_monitor_wait_event_controlled_route_feature_flag=True,
        detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed=True,
        detection_bus_v2_monitor_wait_event_controlled_route_test_mode=True,
        detection_bus_v2_monitor_wait_event_controlled_route_budget=1,
        detection_bus_v2_monitor_wait_event_controlled_route_fault_injection=fault_injection,
        detection_bus_v2_monitor_wait_event_claim_lease_ms=GUARDED_ACK_TEST_CLAIM_LEASE_MS,
        skip_wait=False,
    )
    record = _dynamic_record(result)
    selection = _dict(record.get("controlled_route_selection"))
    snapshot = _dict(result.detection_bus_v2)
    visited = list(result.visited)
    actual_next = _actual_next(visited)
    event_names = [str(item.get("event", "")) for item in runtime_events]
    rollback_event = "detection_bus_v2_monitor_wait_event_controlled_route_rollback" in event_names
    expected_budget_after = 0 if expected_applied else 1
    checks = {
        "runtime_ok": bool(result.ok),
        "single_monitor_record": bool(record),
        "fault_mode_recorded": str(record.get("controlled_route_fault_injection", "") or "") == fault_injection,
        "selection_schema": selection.get("schema_version") == "detection_bus_monitor_wait_event_controlled_route_selection_v0_1",
        "feature_flag_enabled": bool(selection.get("feature_flag_enabled")),
        "readiness_passed": bool(selection.get("readiness_gate_passed")),
        "test_mode_enabled": bool(selection.get("test_mode")),
        "route_applied_expected": bool(selection.get("route_applied")) == expected_applied,
        "fallback_reason_expected": str(selection.get("fallback_reason", "") or "") == expected_fallback,
        "route_source_expected": str(selection.get("route_source", "")) == ("detection_bus_wait_event_shadow_route" if expected_applied else "legacy_monitor"),
        "rollback_expected": bool(selection.get("rollback_performed")) == expected_rollback,
        "rollback_to_legacy_expected": bool(selection.get("rollback_to_legacy")) == expected_rollback,
        "rollback_event_expected": rollback_event == expected_rollback,
        "commit_succeeded_expected": bool(selection.get("commit_succeeded")) == expected_applied,
        "actual_next_legacy_stable": actual_next == _EVENT_DST,
        "budget_after_expected": int(selection.get("route_budget_remaining_after", -1) or 0) == expected_budget_after,
        "budget_not_consumed_on_fault": int(selection.get("route_budget_consumed", -1) or 0) == (1 if expected_applied else 0),
        "single_claim": int(snapshot.get("claimed_event_count", 0) or 0) == 1,
        "single_ack": int(snapshot.get("acked_event_count", 0) or 0) == 1,
        "legacy_data_authoritative": bool(selection.get("legacy_monitor_data_authoritative")),
        "action_target_not_migrated": not bool(selection.get("action_target_consumes_detection_bus", True)),
        "authoritative_cutover_blocked": not bool(selection.get("authoritative_cutover", True)),
        "no_action_target": not bool(result.action_targets),
        "no_input": not bool(result.input_results),
    }
    return {
        "schema_version": "detection_bus_monitor_wait_event_controlled_route_fault_case_result_v0_1",
        "contract": CASE_CONTRACT,
        "case": case_name,
        "fault_injection": fault_injection,
        "ok": all(checks.values()),
        "expected_route_applied": expected_applied,
        "expected_fallback_reason": expected_fallback,
        "expected_rollback": expected_rollback,
        "run_id": result.run_id,
        "visited": visited,
        "actual_next_after_monitor": actual_next,
        "selection": selection,
        "monitor_record": record,
        "detection_bus_snapshot": snapshot,
        "runtime_events": runtime_events,
        "checks": checks,
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "failed_checks": [name for name, value in checks.items() if not value],
        "real_input": False,
    }


def build_detection_bus_monitor_wait_event_controlled_route_fault_injection(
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
    prerequisite = build_detection_bus_monitor_wait_event_controlled_route_feature_flag(
        plan=deepcopy(plan),
        project_root=root,
        project_path=project_path,
        project_name=project_name,
        output_dir=out,
    )
    prerequisite_errors = check_detection_bus_monitor_wait_event_controlled_route_feature_flag(prerequisite)
    prerequisite_passed = bool(prerequisite.get("ok")) and not prerequisite_errors
    definitions = (
        ("healthy_control", "", True, "", False),
        ("pre_commit_exception", "pre_commit_exception", False, "controlled_route_pre_commit_exception", True),
        ("selected_destination_invalidated", "selected_destination_invalidated", False, "selected_destination_invalidated", True),
        ("route_budget_debit_exception", "route_budget_debit_exception", False, "route_budget_debit_exception", True),
        ("route_identity_tampered", "route_identity_tampered", False, "route_identity_mismatch", True),
        ("projection_last_moment_drift", "projection_last_moment_drift", False, "projection_not_acked", False),
        ("ack_last_moment_drift", "ack_last_moment_drift", False, "ack_not_succeeded", False),
        ("controlled_selection_corrupted", "controlled_selection_corrupted", False, "controlled_selection_corrupted", True),
        ("detection_bus_internal_exception", "detection_bus_internal_exception", False, "detection_bus_internal_exception", True),
        ("post_selection_commit_exception", "post_selection_commit_exception", False, "post_selection_commit_exception", True),
    )
    cases = [
        _run_case(
            plan=plan,
            root=root,
            output_dir=out,
            case_name=name,
            fault_injection=fault,
            expected_applied=applied,
            expected_fallback=fallback,
            expected_rollback=rollback,
        )
        for name, fault, applied, fallback, rollback in definitions
    ]
    case_map = {str(case.get("case", "")): case for case in cases}
    healthy = case_map.get("healthy_control", {})
    faults = [case for case in cases if case.get("case") != "healthy_control"]
    commit_faults = [case for case in faults if bool(case.get("expected_rollback"))]
    gate_faults = [case for case in faults if not bool(case.get("expected_rollback"))]
    checks = {
        "v4337_prerequisite_passed": prerequisite_passed,
        "v4337_cases_6_of_6": int(prerequisite.get("passed_case_count", 0) or 0) == 6,
        "v4337_checks_20_of_20": int(prerequisite.get("passed_check_count", 0) or 0) == 20,
        "all_ten_cases_present": len(cases) == 10,
        "all_ten_cases_pass": all(bool(case.get("ok")) for case in cases),
        "healthy_control_commits_detection_bus_route": bool(_dict(healthy.get("selection")).get("commit_succeeded")),
        "all_nine_faults_fallback_to_legacy": all(not bool(_dict(case.get("selection")).get("route_applied", True)) and _dict(case.get("selection")).get("route_source") == "legacy_monitor" for case in faults),
        "all_fault_reasons_explicit": all(bool(str(_dict(case.get("selection")).get("fallback_reason", "") or "")) for case in faults),
        "all_commit_faults_rollback": all(bool(_dict(case.get("selection")).get("rollback_performed")) for case in commit_faults),
        "gate_drifts_block_before_commit": all(not bool(_dict(case.get("selection")).get("commit_attempted")) for case in gate_faults),
        "fault_budgets_preserved": all(int(_dict(case.get("selection")).get("route_budget_remaining_after", 0) or 0) == 1 for case in faults),
        "actual_route_always_legacy_stable": all(case.get("actual_next_after_monitor") == _EVENT_DST for case in cases),
        "all_cases_single_claim_ack": all(int(_dict(case.get("detection_bus_snapshot")).get("claimed_event_count", 0) or 0) == 1 and int(_dict(case.get("detection_bus_snapshot")).get("acked_event_count", 0) or 0) == 1 for case in cases),
        "route_identity_tamper_blocked": _dict(case_map.get("route_identity_tampered", {}).get("selection")).get("fallback_reason") == "route_identity_mismatch",
        "destination_invalidation_blocked": _dict(case_map.get("selected_destination_invalidated", {}).get("selection")).get("rollback_stage") == "destination_validation",
        "budget_debit_exception_refunded": int(_dict(case_map.get("route_budget_debit_exception", {}).get("selection")).get("route_budget_refunded", 0) or 0) == 1,
        "post_commit_override_cleared": case_map.get("post_selection_commit_exception", {}).get("actual_next_after_monitor") == _EVENT_DST and bool(_dict(case_map.get("post_selection_commit_exception", {}).get("selection")).get("rollback_performed")),
        "internal_exception_contained": bool(_dict(case_map.get("detection_bus_internal_exception", {}).get("selection")).get("commit_exception")),
        "legacy_data_authoritative": all(bool(_dict(case.get("selection")).get("legacy_monitor_data_authoritative")) for case in cases),
        "action_target_never_migrated": all(not bool(_dict(case.get("selection")).get("action_target_consumes_detection_bus", True)) for case in cases),
        "authoritative_cutover_blocked": all(not bool(_dict(case.get("selection")).get("authoritative_cutover", True)) for case in cases),
        "real_input_disabled": all(not bool(case.get("real_input", True)) for case in cases),
    }
    failed_cases = [str(case.get("case", "")) for case in cases if not case.get("ok")]
    failed_checks = [name for name, value in checks.items() if not value]
    errors: list[str] = []
    if prerequisite_errors:
        errors.append(f"V4.33.7 prerequisite validation failed: {prerequisite_errors}")
    if failed_cases:
        errors.append(f"fault injection cases failed: {failed_cases}")
    if failed_checks:
        errors.append(f"fault injection aggregate checks failed: {failed_checks}")
    return {
        "schema_version": SCHEMA,
        "contract": CONTRACT,
        "case_contract": CASE_CONTRACT,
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
        "case_order": [name for name, *_ in definitions],
        "case_count": len(cases),
        "passed_case_count": sum(1 for case in cases if case.get("ok")),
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
        "fail_closed_to_legacy": True,
        "rollback_supported": True,
        "route_budget_preserved_on_fault": True,
        "legacy_monitor_data_authoritative": True,
        "action_target_consumes_detection_bus": False,
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "readiness_status": "READY_FOR_QT_UI_UX_STABILIZATION_PHASE_1",
        "next_slice": "V4.34.0 Qt Front-end UI/UX Stabilization Phase 1",
        "errors": errors,
        "boundary": [
            "Fault injection is test-only and defaults to an empty mode.",
            "Gate drift blocks before commit; commit-stage failures clear the next-node override, preserve the one-shot budget and fall back to Legacy Monitor.",
            "Rollback never rewrites watcher_result and never migrates ActionTarget consumption.",
            "No authoritative cutover, RuntimePlan schema change or real input dispatch.",
        ],
    }


def check_detection_bus_monitor_wait_event_controlled_route_fault_injection(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", []) if str(item)]
    if payload.get("schema_version") != SCHEMA:
        errors.append("schema mismatch")
    if payload.get("contract") != CONTRACT:
        errors.append("contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 10 or int(payload.get("passed_case_count", 0) or 0) != 10 or int(payload.get("failed_case_count", 0) or 0) != 0:
        errors.append("all 10 fault-injection cases must pass")
    if int(payload.get("check_count", 0) or 0) != 22 or int(payload.get("passed_check_count", 0) or 0) != 22 or int(payload.get("failed_check_count", 0) or 0) != 0:
        errors.append("all 22 aggregate checks must pass")
    for key in ("fault_injection_test_only", "fail_closed_to_legacy", "rollback_supported", "route_budget_preserved_on_fault", "legacy_monitor_data_authoritative"):
        if not bool(payload.get(key, False)):
            errors.append(f"{key} must be true")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must remain on legacy data")
    if bool(payload.get("ready_for_authoritative_cutover", True)) or payload.get("authoritative_cutover_status") != "BLOCKED_BY_DESIGN":
        errors.append("authoritative cutover boundary mismatch")
    if bool(payload.get("runtime_plan_schema_changed", True)) or bool(payload.get("real_input", True)):
        errors.append("schema/input boundary mismatch")
    if payload.get("readiness_status") != "READY_FOR_QT_UI_UX_STABILIZATION_PHASE_1":
        errors.append("readiness status mismatch")
    return errors


def render_detection_bus_monitor_wait_event_controlled_route_fault_injection(payload: dict[str, Any]) -> str:
    lines = [
        "DetectionBus Monitor Wait-Event Controlled Route Rollback / Fault Injection Matrix",
        "=============================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Aggregate checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Fail closed to Legacy: {payload.get('fail_closed_to_legacy')}",
        f"Route budget preserved on fault: {payload.get('route_budget_preserved_on_fault')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_data_authoritative')}",
        f"ActionTarget consumes DetectionBus: {payload.get('action_target_consumes_detection_bus')}",
        f"Real input: {payload.get('real_input')}",
        f"Readiness: {payload.get('readiness_status')}",
        "",
        "Cases:",
    ]
    for case in payload.get("cases", []):
        selection = _dict(case.get("selection"))
        lines.append(
            f"  - {case.get('case')}: ok={case.get('ok')} fault={case.get('fault_injection') or '-'} "
            f"applied={selection.get('route_applied')} rollback={selection.get('rollback_performed')} "
            f"fallback={selection.get('fallback_reason') or '-'} next={case.get('actual_next_after_monitor') or '-'}"
        )
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_controlled_route_fault_injection(payload: dict[str, Any], output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / JSON_NAME
    txt_path = out / TXT_NAME
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_wait_event_controlled_route_fault_injection(payload), encoding="utf-8")
    return json_path, txt_path
