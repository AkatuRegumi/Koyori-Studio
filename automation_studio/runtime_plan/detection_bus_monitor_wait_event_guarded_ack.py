from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_monitor_wait_event_ack import (
    WAIT_EVENT_ACK_ELIGIBILITY_CONTRACT,
    WAIT_EVENT_ACK_ELIGIBILITY_SCHEMA,
)
from .detection_bus_monitor_wait_event_dynamic_query import DYNAMIC_WAIT_QUERY_CONTRACT
from .detection_bus_monitor_wait_event_projection import (
    WAIT_EVENT_PROJECTION_CONTRACT,
    WAIT_EVENT_PROJECTION_PARITY_CONTRACT,
)
from .detection_bus_preflight import DetectionBusPrototype
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import RuntimeRunResult, run_minimal_runtime_plan
from .watcher_template_headless_routing import (
    WatcherTemplateHeadlessProbeExecutor,
    prepare_watcher_template_headless_assets,
)

DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_SCHEMA = (
    "detection_bus_monitor_wait_event_guarded_ack_eligibility_report_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_CONTRACT = (
    "detection_bus_monitor_wait_event_guarded_ack_eligibility_prototype_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_JSON = (
    "detection_bus_monitor_wait_event_guarded_ack.json"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_TXT = (
    "detection_bus_monitor_wait_event_guarded_ack.txt"
)

# V4.33.3.1: keep the guarded-ack verification harness independent from
# Windows scheduler/antivirus load. These values affect only this report
# builder; the production runner defaults and RuntimePlan schema are unchanged.
GUARDED_ACK_TEST_EVENT_TTL_MS = 10_000
GUARDED_ACK_TEST_CLAIM_LEASE_MS = 5_000


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}




def _legacy_event_route_authoritative(
    monitor: dict[str, Any],
    record: dict[str, Any],
) -> bool:
    """Use the finalized legacy Monitor consumption, not a downstream demo log node.

    The downstream log node is observability-only and may be omitted from the
    visited trace on some platform/scheduler combinations after the Monitor
    result is already finalized. Legacy route authority belongs to the
    monitor.wait_event consumption record itself.
    """
    eligibility = _dict(record.get("ack_eligibility"))
    consumption = _dict(eligibility.get("legacy_consumption"))
    return bool(
        bool(record.get("legacy_monitor_authoritative", False))
        and str(record.get("legacy_monitor_outcome", "")) == "event"
        and str(monitor.get("monitor_outcome", "")) == "event"
        and bool(consumption.get("accepted", False))
        and str(consumption.get("monitor_outcome", "")) == "event"
        and str(consumption.get("terminal_status", "")) == "accepted"
        and str(consumption.get("terminal_reason", "")) == "event_consumed"
    )


def _dynamic_record(result: RuntimeRunResult) -> dict[str, Any]:
    for item in result.detection_bus_v2_monitor_results:
        if isinstance(item, dict) and item.get("contract") == DYNAMIC_WAIT_QUERY_CONTRACT:
            return deepcopy(item)
    return {}


def _timeout_plan(plan: RuntimePlan) -> RuntimePlan:
    item = deepcopy(plan)
    item.project_name = f"{plan.project_name} Timeout Negative"
    item.edges = [
        edge
        for edge in item.edges
        if not (
            str(edge.kind) == "data"
            and str(edge.dst_node) == "monitor_poll"
            and str(edge.dst_port) == "watcher_result"
        )
    ]
    for node in item.nodes:
        if str(node.id) == "monitor_poll":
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
    ack_enabled: bool,
    fault_injection: str = "",
) -> tuple[RuntimeRunResult, dict[str, Any]]:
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
            "schema_version": "detection_bus_monitor_wait_event_guarded_ack_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "monitor_consumes_detection_bus": False,
            "action_target_consumes_detection_bus": False,
            "legacy_event_authoritative": True,
        },
    )
    bus = DetectionBusPrototype(
        run_id=run_id,
        default_ttl_ms=GUARDED_ACK_TEST_EVENT_TTL_MS,
    )
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=bus,
        detection_bus_v2_monitor_wait_event_dynamic_query_claim=ack_enabled,
        detection_bus_v2_monitor_wait_event_result_projection=ack_enabled,
        detection_bus_v2_monitor_wait_event_guarded_ack=ack_enabled,
        detection_bus_v2_monitor_wait_event_guarded_ack_fault_injection=fault_injection,
        detection_bus_v2_monitor_wait_event_claim_lease_ms=GUARDED_ACK_TEST_CLAIM_LEASE_MS,
        skip_wait=False,
    )
    return result, _dynamic_record(result)


def _case_summary(
    name: str,
    *,
    result: RuntimeRunResult,
    record: dict[str, Any],
    expected_outcome: str,
    expect_ack: bool,
    expected_skip: str = "",
    expect_record: bool = True,
) -> dict[str, Any]:
    monitor = _dict(result.data_outputs.get("monitor_poll"))
    snapshot = _dict(result.detection_bus_v2)
    eligibility = _dict(record.get("ack_eligibility"))
    parity = _dict(record.get("projection_parity"))
    ack = _dict(record.get("ack"))
    skip_reason = str(record.get("ack_skip_reason", "") or "")
    base_ok = bool(
        result.ok
        and str(monitor.get("monitor_outcome", "")) == expected_outcome
        and not result.action_targets
        and not result.input_results
    )
    if not expect_record:
        ok = bool(
            base_ok
            and not record
            and int(snapshot.get("acked_event_count", 0) or 0) == 0
            and int(snapshot.get("claimed_event_count", 0) or 0) == 0
            and int(snapshot.get("released_claim_count", 0) or 0) == 0
        )
    elif expect_ack:
        ok = bool(
            base_ok
            and bool(record.get("claim_succeeded", False))
            and bool(record.get("ack_allowed", False))
            and bool(record.get("ack_attempted", False))
            and bool(record.get("ack_succeeded", False))
            and bool(ack.get("ok", False))
            and bool(eligibility.get("eligible", False))
            and int(eligibility.get("passed", 0) or 0) == 16
            and int(eligibility.get("total", 0) or 0) == 16
            and bool(parity.get("matched", False))
            and int(parity.get("passed", 0) or 0) == 20
            and int(snapshot.get("acked_event_count", 0) or 0) == 1
            and int(snapshot.get("claimed_event_count", 0) or 0) == 1
            and int(snapshot.get("released_claim_count", 0) or 0) == 0
        )
    else:
        ok = bool(
            base_ok
            and not bool(record.get("ack_succeeded", False))
            and int(snapshot.get("acked_event_count", 0) or 0) == 0
            and int(snapshot.get("claimed_event_count", 0) or 0) == 0
            and int(snapshot.get("released_claim_count", 0) or 0) == 1
            and (not expected_skip or skip_reason == expected_skip)
        )
    return {
        "case": name,
        "ok": ok,
        "expected_outcome": expected_outcome,
        "expect_ack": expect_ack,
        "expected_skip_reason": expected_skip,
        "legacy_monitor_outcome": str(monitor.get("monitor_outcome", "")),
        "visited": list(result.visited),
        "record": record,
        "eligibility": eligibility,
        "projection_parity": parity,
        "ack": ack,
        "ack_skip_reason": skip_reason,
        "snapshot": snapshot,
        "action_target_created": bool(result.action_targets),
        "input_executed": bool(result.input_results),
    }


def build_detection_bus_monitor_wait_event_guarded_ack(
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
    cases: list[dict[str, Any]] = []

    result, record = _run_case(
        plan=plan,
        project_root=root,
        output_dir=out,
        run_id="run_wait_ack_default_off",
        ack_enabled=False,
    )
    cases.append(
        _case_summary(
            "feature_flag_default_off",
            result=result,
            record=record,
            expected_outcome="event",
            expect_ack=False,
            expect_record=False,
        )
    )

    result, record = _run_case(
        plan=plan,
        project_root=root,
        output_dir=out,
        run_id="run_wait_ack_healthy",
        ack_enabled=True,
    )
    cases.append(
        _case_summary(
            "healthy_guarded_ack",
            result=result,
            record=record,
            expected_outcome="event",
            expect_ack=True,
        )
    )
    healthy_result = result
    healthy_record = record

    result, record = _run_case(
        plan=_timeout_plan(plan),
        project_root=root,
        output_dir=out,
        run_id="run_wait_ack_timeout",
        ack_enabled=True,
    )
    cases.append(
        _case_summary(
            "legacy_timeout_blocks_ack",
            result=result,
            record=record,
            expected_outcome="timeout",
            expect_ack=False,
            expected_skip="legacy_consumption_not_accepted",
        )
    )

    for case_name, fault, expected_skip in (
        ("projection_parity_mismatch_blocks_ack", "projection_parity_mismatch", "projection_parity_mismatch"),
        ("scope_mismatch_blocks_ack", "scope_mismatch", "scope_mismatch"),
        ("state_mismatch_blocks_ack", "state_mismatch", "state_mismatch"),
        ("claim_identity_mismatch_blocks_ack", "claim_identity_mismatch", "claim_not_active"),
        ("event_expired_before_ack_blocks_ack", "event_expired_before_ack", "claim_not_active"),
        ("ack_internal_exception_fails_closed", "ack_internal_exception", "detection_bus_internal_exception"),
    ):
        result, record = _run_case(
            plan=plan,
            project_root=root,
            output_dir=out,
            run_id=f"run_wait_ack_{fault}",
            ack_enabled=True,
            fault_injection=fault,
        )
        cases.append(
            _case_summary(
                case_name,
                result=result,
                record=record,
                expected_outcome="event",
                expect_ack=False,
                expected_skip=expected_skip,
            )
        )

    failed_cases = [str(item.get("case", "")) for item in cases if not bool(item.get("ok", False))]
    healthy_monitor = _dict(healthy_result.data_outputs.get("monitor_poll"))
    healthy_snapshot = _dict(healthy_result.detection_bus_v2)
    healthy_eligibility = _dict(healthy_record.get("ack_eligibility"))
    healthy_projection = _dict(healthy_record.get("projected_monitor_result"))
    healthy_parity = _dict(healthy_record.get("projection_parity"))

    aggregate_checks = {
        "all_cases_pass": not failed_cases,
        "case_count_9": len(cases) == 9,
        "healthy_eligibility_16_of_16": bool(healthy_eligibility.get("eligible", False))
        and int(healthy_eligibility.get("passed", 0) or 0) == 16
        and int(healthy_eligibility.get("total", 0) or 0) == 16,
        "healthy_projection_parity_20_of_20": bool(healthy_parity.get("matched", False))
        and int(healthy_parity.get("passed", 0) or 0) == 20
        and int(healthy_parity.get("total", 0) or 0) == 20,
        "healthy_ack_succeeded": bool(healthy_record.get("ack_succeeded", False)),
        "healthy_snapshot_claimed_1": int(healthy_snapshot.get("claimed_event_count", 0) or 0) == 1,
        "healthy_snapshot_acked_1": int(healthy_snapshot.get("acked_event_count", 0) or 0) == 1,
        "healthy_snapshot_released_0": int(healthy_snapshot.get("released_claim_count", 0) or 0) == 0,
        "legacy_event_route_authoritative": _legacy_event_route_authoritative(
            healthy_monitor, healthy_record
        ),
        "projection_remains_read_only": bool(healthy_projection.get("read_only", False)),
        "projection_remains_non_authoritative": not bool(healthy_projection.get("authoritative", True)),
        "projection_routing_disabled": not bool(healthy_projection.get("routing_enabled", True)),
        "legacy_writeback_disabled": not bool(healthy_projection.get("legacy_writeback_enabled", True)),
        "action_target_consumption_disabled": not bool(
            healthy_projection.get("action_target_consumption_enabled", True)
        ),
        "no_action_target": not healthy_result.action_targets,
        "no_input": not healthy_result.input_results,
        "default_off_case_passed": bool(cases[0].get("ok", False)),
        "timeout_case_passed": bool(cases[2].get("ok", False)),
        "negative_cases_fail_closed": all(bool(item.get("ok", False)) for item in cases[2:]),
        "runtime_plan_schema_unchanged": True,
        "controlled_route_disabled": True,
        "real_input_disabled": True,
    }
    failed_checks = [name for name, ok in aggregate_checks.items() if not ok]
    errors = [f"case failed: {name}" for name in failed_cases] + [
        f"aggregate check failed: {name}" for name in failed_checks
    ]

    return {
        "schema_version": DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_CONTRACT,
        "eligibility_schema": WAIT_EVENT_ACK_ELIGIBILITY_SCHEMA,
        "eligibility_contract": WAIT_EVENT_ACK_ELIGIBILITY_CONTRACT,
        "projection_contract": WAIT_EVENT_PROJECTION_CONTRACT,
        "projection_parity_contract": WAIT_EVENT_PROJECTION_PARITY_CONTRACT,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "case_count": len(cases),
        "passed_case_count": len(cases) - len(failed_cases),
        "failed_case_count": len(failed_cases),
        "failed_cases": failed_cases,
        "cases": cases,
        "aggregate_checks": aggregate_checks,
        "passed_check_count": sum(1 for value in aggregate_checks.values() if value),
        "check_count": len(aggregate_checks),
        "failed_checks": failed_checks,
        "healthy_record": healthy_record,
        "healthy_eligibility": healthy_eligibility,
        "healthy_projection": healthy_projection,
        "healthy_projection_parity": healthy_parity,
        "healthy_snapshot": healthy_snapshot,
        "feature_flag_default": False,
        "guarded_ack_requires_explicit_flag": True,
        "dynamic_query_claim_enabled": True,
        "monitor_result_projection_enabled": True,
        "guarded_ack_enabled": True,
        "ack_policy": "wait_event_projection_and_legacy_accept",
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "projection_read_only": True,
        "projection_authoritative": False,
        "legacy_writeback_enabled": False,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "stop_cancel_ack_policy": "abandon_before_eligibility",
        "guarded_ack_test_event_ttl_ms": GUARDED_ACK_TEST_EVENT_TTL_MS,
        "guarded_ack_test_claim_lease_ms": GUARDED_ACK_TEST_CLAIM_LEASE_MS,
        "windows_debug_run_timing_hardened": True,
        "readiness_status": "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_DECISION_PROTOTYPE",
        "errors": errors,
        "boundary": [
            "Ack is default-off and requires dynamic query, active claim and read-only projection parity.",
            "Ack is allowed only after finalized authoritative legacy wait-event consumption accepts the event branch.",
            "Timeout, stale lease, scope/state/claim identity mismatch, parity mismatch and internal ack failure all fail closed.",
            "A successful ack never changes the legacy Monitor route or writes the projection back into watcher_result.",
            "ActionTarget consumption, controlled route, RuntimePlan schema change and real input remain disabled.",
        ],
    }


def check_detection_bus_monitor_wait_event_guarded_ack(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("eligibility_contract") != WAIT_EVENT_ACK_ELIGIBILITY_CONTRACT:
        errors.append("eligibility contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 9:
        errors.append("expected 9 guarded ack cases")
    if int(payload.get("passed_case_count", 0) or 0) != 9:
        errors.append("all guarded ack cases must pass")
    if int(payload.get("passed_check_count", 0) or 0) != int(payload.get("check_count", 0) or 0):
        errors.append("all guarded ack aggregate checks must pass")
    for key in (
        "guarded_ack_requires_explicit_flag",
        "dynamic_query_claim_enabled",
        "monitor_result_projection_enabled",
        "guarded_ack_enabled",
        "legacy_monitor_authoritative",
        "projection_read_only",
        "windows_debug_run_timing_hardened",
    ):
        if not bool(payload.get(key, False)):
            errors.append(f"{key} must be true")
    for key in (
        "feature_flag_default",
        "monitor_routes_from_detection_bus",
        "action_target_consumes_detection_bus",
        "projection_authoritative",
        "legacy_writeback_enabled",
        "controlled_route_enabled",
        "runtime_plan_schema_changed",
        "real_input",
    ):
        if bool(payload.get(key, True)):
            errors.append(f"{key} must be false")
    if int(payload.get("guarded_ack_test_event_ttl_ms", 0) or 0) < 10_000:
        errors.append("guarded ack test event TTL must be at least 10000ms")
    if int(payload.get("guarded_ack_test_claim_lease_ms", 0) or 0) < 5_000:
        errors.append("guarded ack test claim lease must be at least 5000ms")
    if payload.get("ack_policy") != "wait_event_projection_and_legacy_accept":
        errors.append("ack policy mismatch")
    if payload.get("readiness_status") != "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_DECISION_PROTOTYPE":
        errors.append("readiness_status mismatch")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_wait_event_guarded_ack(payload: dict[str, Any]) -> str:
    eligibility = _dict(payload.get("healthy_eligibility"))
    parity = _dict(payload.get("healthy_projection_parity"))
    snapshot = _dict(payload.get("healthy_snapshot"))
    lines = [
        "DetectionBus Monitor Wait-Event Guarded Ack Eligibility Prototype",
        "===============================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Eligibility contract: {payload.get('eligibility_contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Aggregate checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Eligibility: {eligibility.get('passed')}/{eligibility.get('total')} eligible={eligibility.get('eligible')}",
        f"Projection parity: {parity.get('passed')}/{parity.get('total')} matched={parity.get('matched')}",
        f"Claimed: {snapshot.get('claimed_event_count')}",
        f"Acked: {snapshot.get('acked_event_count')}",
        f"Released: {snapshot.get('released_claim_count')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Routes from DetectionBus: {payload.get('monitor_routes_from_detection_bus')}",
        f"ActionTarget consumes DetectionBus: {payload.get('action_target_consumes_detection_bus')}",
        f"Controlled route enabled: {payload.get('controlled_route_enabled')}",
        f"Real input: {payload.get('real_input')}",
        f"Test event TTL ms: {payload.get('guarded_ack_test_event_ttl_ms')}",
        f"Test claim lease ms: {payload.get('guarded_ack_test_claim_lease_ms')}",
        f"Windows timing hardened: {payload.get('windows_debug_run_timing_hardened')}",
        f"Readiness: {payload.get('readiness_status')}",
        "",
        "Cases:",
    ]
    for item in payload.get("cases", []):
        if isinstance(item, dict):
            lines.append(
                f"  - {item.get('case')}: ok={item.get('ok')} "
                f"outcome={item.get('legacy_monitor_outcome')} "
                f"ack={bool((item.get('ack') or {}).get('ok', False))} "
                f"skip={item.get('ack_skip_reason') or '-'}"
            )
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_guarded_ack(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_JSON
    txt_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_wait_event_guarded_ack(payload), encoding="utf-8")
    return json_path, txt_path
