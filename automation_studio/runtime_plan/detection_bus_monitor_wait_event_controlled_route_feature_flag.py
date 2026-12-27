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
from .detection_bus_monitor_wait_event_promotion_readiness import (
    build_detection_bus_monitor_wait_event_promotion_readiness,
    check_detection_bus_monitor_wait_event_promotion_readiness,
)
from .detection_bus_preflight import DetectionBusPrototype
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import RuntimeRunResult, run_minimal_runtime_plan
from .watcher_template_headless_routing import (
    WatcherTemplateHeadlessProbeExecutor,
    prepare_watcher_template_headless_assets,
)

SCHEMA = "detection_bus_monitor_wait_event_controlled_route_feature_flag_report_v0_1"
CONTRACT = "detection_bus_monitor_wait_event_default_off_controlled_route_feature_flag_v0_1"
CASE_CONTRACT = "detection_bus_monitor_wait_event_controlled_route_feature_flag_case_v0_1"
JSON_NAME = "detection_bus_monitor_wait_event_controlled_route_feature_flag.json"
TXT_NAME = "detection_bus_monitor_wait_event_controlled_route_feature_flag.txt"

_MONITOR = "monitor_poll"
_EVENT_EDGE = "e_monitor_done"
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
    feature_flag: bool,
    readiness_passed: bool,
    test_mode: bool,
    route_budget: int,
    expected_applied: bool,
    expected_fallback: str,
) -> dict[str, Any]:
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings.update(
        {
            "event_ttl_ms": GUARDED_ACK_TEST_EVENT_TTL_MS,
            "event_max_age_ms": GUARDED_ACK_TEST_EVENT_TTL_MS,
            "detection_bus_wait_event_controlled_route_case": case_name,
        }
    )
    assets = prepare_watcher_template_headless_assets(root, output_dir=output_dir)
    executor = WatcherTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=root,
        frame=assets["frame"],
        routing_report={
            "schema_version": "detection_bus_monitor_wait_event_controlled_route_feature_flag_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_wait_event_dynamic_query_claim_enabled": True,
            "detection_bus_v2_monitor_wait_event_result_projection_enabled": True,
            "detection_bus_v2_monitor_wait_event_guarded_ack_enabled": True,
            "detection_bus_v2_monitor_wait_event_shadow_route_decision_enabled": True,
            "detection_bus_v2_monitor_wait_event_controlled_route_feature_flag": feature_flag,
            "detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed": readiness_passed,
            "detection_bus_v2_monitor_wait_event_controlled_route_test_mode": test_mode,
            "detection_bus_v2_monitor_wait_event_controlled_route_budget": route_budget,
            "legacy_monitor_data_authoritative": True,
            "action_target_consumes_detection_bus": False,
        },
    )
    run_id = f"run_wait_event_controlled_route_{case_name}"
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
        detection_bus_v2_monitor_wait_event_dynamic_query_claim=True,
        detection_bus_v2_monitor_wait_event_result_projection=True,
        detection_bus_v2_monitor_wait_event_guarded_ack=True,
        detection_bus_v2_monitor_wait_event_shadow_route_decision=True,
        detection_bus_v2_monitor_wait_event_controlled_route_feature_flag=feature_flag,
        detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed=readiness_passed,
        detection_bus_v2_monitor_wait_event_controlled_route_test_mode=test_mode,
        detection_bus_v2_monitor_wait_event_controlled_route_budget=route_budget,
        detection_bus_v2_monitor_wait_event_claim_lease_ms=GUARDED_ACK_TEST_CLAIM_LEASE_MS,
        skip_wait=False,
    )

    record = _dynamic_record(result)
    selection = _dict(record.get("controlled_route_selection"))
    projection = _dict(record.get("projected_monitor_result"))
    projection_parity = _dict(record.get("projection_parity"))
    shadow = _dict(record.get("shadow_route_decision"))
    shadow_parity = _dict(record.get("shadow_route_parity"))
    output = _dict(result.data_outputs.get(_MONITOR))
    output_selection = _dict(
        output.get("detection_bus_v2_monitor_wait_event_controlled_route_selection")
    )
    snapshot = _dict(result.detection_bus_v2)
    visited = list(result.visited)
    event_names = [str(item.get("event", "")) for item in runtime_events]
    lifecycle = (
        "detection_bus_v2_monitor_wait_event_result_projection",
        "detection_bus_v2_monitor_wait_event_dynamic_claim",
        "detection_bus_v2_monitor_wait_event_guarded_ack",
        "detection_bus_v2_monitor_wait_event_shadow_route_decision",
        "detection_bus_v2_monitor_wait_event_controlled_route_selection",
    )
    ordered = all(name in event_names for name in lifecycle)
    if ordered:
        ordered = all(
            event_names.index(lifecycle[index]) < event_names.index(lifecycle[index + 1])
            for index in range(len(lifecycle) - 1)
        )

    expected_source = (
        "detection_bus_wait_event_shadow_route" if expected_applied else "legacy_monitor"
    )
    checks = {
        "runtime_ok": bool(result.ok),
        "single_monitor_record": bool(record),
        "legacy_event_outcome": output.get("monitor_outcome") == "event",
        "selection_schema": selection.get("schema_version")
        == "detection_bus_monitor_wait_event_controlled_route_selection_v0_1",
        "selection_contract": selection.get("contract") == CONTRACT,
        "feature_flag_value": bool(selection.get("feature_flag_enabled")) == feature_flag,
        "readiness_value": bool(selection.get("readiness_gate_passed"))
        == readiness_passed,
        "test_mode_value": bool(selection.get("test_mode")) == test_mode,
        "route_applied_expected": bool(selection.get("route_applied"))
        == expected_applied,
        "fallback_reason_expected": str(selection.get("fallback_reason", "") or "")
        == expected_fallback,
        "route_source_expected": str(selection.get("route_source", ""))
        == expected_source,
        "candidate_event_edge_visible": selection.get("candidate_edge_id") == _EVENT_EDGE,
        "candidate_event_destination_visible": selection.get("candidate_dst_node")
        == _EVENT_DST,
        "selected_destination_expected": str(selection.get("selected_dst_node", ""))
        == (_EVENT_DST if expected_applied else ""),
        "actual_next_event_destination": _actual_next(visited) == _EVENT_DST,
        "projection_acked": bool(projection.get("acked")),
        "projection_parity_20_of_20": bool(projection_parity.get("matched"))
        and int(projection_parity.get("passed", 0) or 0) == 20
        and int(projection_parity.get("total", 0) or 0) == 20,
        "shadow_parity_13_of_13": bool(shadow_parity.get("matched"))
        and int(shadow_parity.get("passed", 0) or 0) == 13
        and int(shadow_parity.get("total", 0) or 0) == 13,
        "shadow_event_identity": shadow.get("selected_edge_id") == _EVENT_EDGE
        and shadow.get("selected_dst_node") == _EVENT_DST,
        "single_claim": int(snapshot.get("claimed_event_count", 0) or 0) == 1,
        "single_ack": int(snapshot.get("acked_event_count", 0) or 0) == 1,
        "route_budget_limit": int(selection.get("route_budget_limit", -1) or 0)
        == max(0, route_budget),
        "route_budget_before": int(
            selection.get("route_budget_remaining_before", -1) or 0
        )
        == max(0, route_budget),
        "route_budget_consumed_expected": int(
            selection.get("route_budget_consumed", -1) or 0
        )
        == (1 if expected_applied else 0),
        "route_budget_after_expected": int(
            selection.get("route_budget_remaining_after", -1) or 0
        )
        == (max(0, route_budget - 1) if expected_applied else max(0, route_budget)),
        "single_route_budget_enforced": bool(
            selection.get("single_route_budget_enforced")
        ),
        "output_selection_matches_record": output_selection == selection,
        "lifecycle_order_valid": ordered,
        "no_action_target": not bool(result.action_targets),
        "no_input": not bool(result.input_results),
        "legacy_data_authoritative": bool(
            selection.get("legacy_monitor_data_authoritative")
        ),
        "action_target_not_migrated": not bool(
            selection.get("action_target_consumes_detection_bus", True)
        ),
        "authoritative_cutover_blocked": not bool(
            selection.get("authoritative_cutover", True)
        ),
    }
    return {
        "schema_version": "detection_bus_monitor_wait_event_controlled_route_case_result_v0_1",
        "contract": CASE_CONTRACT,
        "case": case_name,
        "ok": all(checks.values()),
        "feature_flag_enabled": feature_flag,
        "readiness_gate_passed": readiness_passed,
        "test_mode": test_mode,
        "route_budget": route_budget,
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
        "runtime_events": runtime_events,
        "checks": checks,
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "failed_checks": [name for name, value in checks.items() if not value],
        "real_input": False,
    }


def build_detection_bus_monitor_wait_event_controlled_route_feature_flag(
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
    readiness = build_detection_bus_monitor_wait_event_promotion_readiness(
        plan=deepcopy(plan),
        project_root=root,
        project_path=project_path,
        project_name=project_name,
        output_dir=out,
    )
    readiness_errors = check_detection_bus_monitor_wait_event_promotion_readiness(
        readiness
    )
    readiness_passed = bool(readiness.get("ok")) and not readiness_errors
    definitions = (
        ("default_off", False, readiness_passed, True, 1, False, "feature_flag_disabled"),
        ("enabled_after_readiness", True, readiness_passed, True, 1, True, ""),
        ("readiness_blocked", True, False, True, 1, False, "readiness_gate_not_passed"),
        ("test_mode_blocked", True, readiness_passed, False, 1, False, "test_mode_required"),
        ("budget_exhausted", True, readiness_passed, True, 0, False, "route_budget_exhausted"),
        ("rollback_disabled", False, readiness_passed, True, 1, False, "feature_flag_disabled"),
    )
    cases = [
        _run_case(
            plan=plan,
            root=root,
            output_dir=out,
            case_name=name,
            feature_flag=flag,
            readiness_passed=gate,
            test_mode=test_mode,
            route_budget=budget,
            expected_applied=applied,
            expected_fallback=fallback,
        )
        for name, flag, gate, test_mode, budget, applied, fallback in definitions
    ]
    case_map = {str(case.get("case", "")): case for case in cases}
    default = case_map.get("default_off", {})
    enabled = case_map.get("enabled_after_readiness", {})
    budget = case_map.get("budget_exhausted", {})
    rollback = case_map.get("rollback_disabled", {})
    checks = {
        "readiness_gate_passed": readiness_passed,
        "readiness_25_of_25": int(readiness.get("passed_gate_check_count", 0) or 0)
        == 25
        and int(readiness.get("gate_check_count", 0) or 0) == 25,
        "all_six_cases_present": len(cases) == 6,
        "all_six_cases_pass": all(bool(case.get("ok")) for case in cases),
        "feature_flag_default_off": not bool(
            _dict(default.get("selection")).get("feature_flag_enabled", True)
        ),
        "default_off_uses_legacy": _dict(default.get("selection")).get("route_source")
        == "legacy_monitor",
        "enabled_route_applied": bool(
            _dict(enabled.get("selection")).get("route_applied")
        ),
        "enabled_route_source_detection_bus": _dict(enabled.get("selection")).get(
            "route_source"
        )
        == "detection_bus_wait_event_shadow_route",
        "enabled_projection_20_of_20": _dict(enabled.get("projection_parity")).get(
            "passed"
        )
        == 20,
        "enabled_shadow_13_of_13": _dict(enabled.get("shadow_route_parity")).get(
            "passed"
        )
        == 13,
        "enabled_budget_consumed_once": _dict(enabled.get("selection")).get(
            "route_budget_consumed"
        )
        == 1
        and _dict(enabled.get("selection")).get("route_budget_remaining_after") == 0,
        "budget_exhaustion_blocks_route": not bool(
            _dict(budget.get("selection")).get("route_applied", True)
        )
        and _dict(budget.get("selection")).get("fallback_reason")
        == "route_budget_exhausted",
        "rollback_disables_route_immediately": not bool(
            _dict(rollback.get("selection")).get("route_applied", True)
        ),
        "rollback_returns_to_legacy": _dict(rollback.get("selection")).get(
            "route_source"
        )
        == "legacy_monitor",
        "actual_route_stable": all(
            case.get("actual_next_after_monitor") == _EVENT_DST for case in cases
        ),
        "legacy_data_authoritative": all(
            bool(_dict(case.get("selection")).get("legacy_monitor_data_authoritative"))
            for case in cases
        ),
        "action_target_never_migrated": all(
            not bool(
                _dict(case.get("selection")).get(
                    "action_target_consumes_detection_bus", True
                )
            )
            for case in cases
        ),
        "authoritative_cutover_blocked": all(
            not bool(_dict(case.get("selection")).get("authoritative_cutover", True))
            for case in cases
        ),
        "real_input_disabled": all(not bool(case.get("real_input", True)) for case in cases),
        "single_route_budget_required": all(
            bool(_dict(case.get("selection")).get("single_route_budget_enforced"))
            for case in cases
        ),
    }
    failed_checks = [name for name, value in checks.items() if not value]
    failed_cases = [str(case.get("case", "")) for case in cases if not case.get("ok")]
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
        "readiness_required": True,
        "test_mode_required": True,
        "dry_run_required": True,
        "single_route_budget_required": True,
        "default_route_budget": 1,
        "rollback_supported": True,
        "legacy_monitor_data_authoritative": True,
        "monitor_route_can_be_controlled_in_test_mode": True,
        "action_target_consumes_detection_bus": False,
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "readiness_status": "READY_FOR_WAIT_EVENT_CONTROLLED_ROUTE_ROLLBACK_FAULT_INJECTION",
        "next_slice": "V4.33.8 DetectionBus Monitor Wait-Event Controlled Route Rollback / Fault Injection Matrix",
        "errors": errors,
        "boundary": [
            "The wait-event controlled-route feature flag defaults to disabled.",
            "It may select only one next exec route per run after the V4.33.6 readiness gate, explicit test mode, dry-run, guarded ack and complete projection/route parity all pass.",
            "Disabling the flag, exhausting the route budget or failing any gate immediately falls back to Legacy Monitor routing.",
            "Only the Monitor next exec node may be selected; watcher_result data remains legacy and ActionTarget is not migrated.",
            "No authoritative cutover, RuntimePlan schema change or real input dispatch.",
        ],
    }


def check_detection_bus_monitor_wait_event_controlled_route_feature_flag(
    payload: dict[str, Any],
) -> list[str]:
    errors = [str(item) for item in payload.get("errors", []) if str(item)]
    if payload.get("schema_version") != SCHEMA:
        errors.append("schema mismatch")
    if payload.get("contract") != CONTRACT:
        errors.append("contract mismatch")
    if (
        int(payload.get("case_count", 0) or 0) != 6
        or int(payload.get("passed_case_count", 0) or 0) != 6
        or int(payload.get("failed_case_count", 0) or 0) != 0
    ):
        errors.append("all 6 controlled route cases must pass")
    if (
        int(payload.get("check_count", 0) or 0) != 20
        or int(payload.get("passed_check_count", 0) or 0) != 20
        or int(payload.get("failed_check_count", 0) or 0) != 0
    ):
        errors.append("all 20 aggregate checks must pass")
    if bool(payload.get("feature_flag_default", True)):
        errors.append("feature flag must default off")
    for key in (
        "readiness_required",
        "test_mode_required",
        "dry_run_required",
        "single_route_budget_required",
        "rollback_supported",
        "legacy_monitor_data_authoritative",
        "monitor_route_can_be_controlled_in_test_mode",
    ):
        if not bool(payload.get(key, False)):
            errors.append(f"{key} must be true")
    if int(payload.get("default_route_budget", 0) or 0) != 1:
        errors.append("default route budget must be one")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must remain on legacy data")
    if bool(payload.get("ready_for_authoritative_cutover", True)):
        errors.append("authoritative cutover must remain blocked")
    if payload.get("authoritative_cutover_status") != "BLOCKED_BY_DESIGN":
        errors.append("authoritative cutover status mismatch")
    if bool(payload.get("runtime_plan_schema_changed", True)) or bool(
        payload.get("real_input", True)
    ):
        errors.append("schema/input boundary mismatch")
    if payload.get("readiness_status") != "READY_FOR_WAIT_EVENT_CONTROLLED_ROUTE_ROLLBACK_FAULT_INJECTION":
        errors.append("readiness status mismatch")
    for case in payload.get("cases", []):
        if (
            not isinstance(case, dict)
            or case.get("contract") != CASE_CONTRACT
            or not bool(case.get("ok"))
        ):
            errors.append(f"invalid controlled route case: {_dict(case).get('case', '-')}")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_wait_event_controlled_route_feature_flag(
    payload: dict[str, Any],
) -> str:
    readiness = _dict(payload.get("readiness_summary"))
    lines = [
        "DetectionBus Monitor Wait-Event Controlled Route Feature Flag Prototype",
        "=====================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Readiness: {readiness.get('stages')}/{readiness.get('stage_count')} stages, {readiness.get('checks')}/{readiness.get('check_count')} checks",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Aggregate checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Feature flag default: {payload.get('feature_flag_default')}",
        f"Single route budget: {payload.get('default_route_budget')}",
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
            f"budget={selection.get('route_budget_remaining_before')}->{selection.get('route_budget_remaining_after')} "
            f"projection={_dict(case.get('projection_parity')).get('passed')}/{_dict(case.get('projection_parity')).get('total')} "
            f"route={_dict(case.get('shadow_route_parity')).get('passed')}/{_dict(case.get('shadow_route_parity')).get('total')}"
        )
    if payload.get("errors"):
        lines += ["", "Errors:"] + [f"  - {item}" for item in payload.get("errors", [])]
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_controlled_route_feature_flag(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / JSON_NAME
    txt_path = out / TXT_NAME
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    txt_path.write_text(
        render_detection_bus_monitor_wait_event_controlled_route_feature_flag(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
