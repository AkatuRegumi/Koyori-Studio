from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_monitor_wait_event_dynamic_query import DYNAMIC_WAIT_QUERY_CONTRACT
from .detection_bus_monitor_wait_event_projection import (
    WAIT_EVENT_PROJECTION_CONTRACT,
    WAIT_EVENT_PROJECTION_PARITY_CONTRACT,
    WAIT_EVENT_PROJECTION_SCHEMA,
)
from .detection_bus_preflight import DetectionBusPrototype
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import RuntimeRunResult, run_minimal_runtime_plan
from .watcher_template_headless_routing import (
    WatcherTemplateHeadlessProbeExecutor,
    prepare_watcher_template_headless_assets,
)

DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_SCHEMA = (
    "detection_bus_monitor_wait_event_result_projection_report_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_CONTRACT = (
    "detection_bus_monitor_wait_event_read_only_result_projection_prototype_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_JSON = (
    "detection_bus_monitor_wait_event_result_projection.json"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_TXT = (
    "detection_bus_monitor_wait_event_result_projection.txt"
)


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _dynamic_record(result: RuntimeRunResult) -> dict[str, Any]:
    for item in result.detection_bus_v2_monitor_results:
        if isinstance(item, dict) and item.get("contract") == DYNAMIC_WAIT_QUERY_CONTRACT:
            return deepcopy(item)
    return {}


def _run_case(
    *,
    plan: RuntimePlan,
    project_root: Path,
    output_dir: Path,
    run_id: str,
    projection_enabled: bool,
) -> tuple[RuntimeRunResult, dict[str, Any]]:
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings["event_ttl_ms"] = 1000
    runtime_plan.settings["event_max_age_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(project_root, output_dir=output_dir)
    executor = WatcherTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=project_root,
        frame=assets["frame"],
        routing_report={
            "schema_version": "detection_bus_monitor_wait_event_projection_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "monitor_consumes_detection_bus": False,
            "action_target_consumes_detection_bus": False,
            "legacy_event_authoritative": True,
        },
    )
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000)
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=bus,
        detection_bus_v2_monitor_wait_event_dynamic_query_claim=True,
        detection_bus_v2_monitor_wait_event_result_projection=projection_enabled,
        detection_bus_v2_monitor_wait_event_claim_lease_ms=100,
        skip_wait=False,
    )
    return result, _dynamic_record(result)


def build_detection_bus_monitor_wait_event_result_projection(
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

    default_result, default_record = _run_case(
        plan=plan,
        project_root=root,
        output_dir=out,
        run_id="run_wait_event_projection_default_off",
        projection_enabled=False,
    )
    result, record = _run_case(
        plan=plan,
        project_root=root,
        output_dir=out,
        run_id="run_wait_event_projection_enabled",
        projection_enabled=True,
    )

    projection = deepcopy(_dict(record.get("projected_monitor_result")))
    parity = deepcopy(_dict(record.get("projection_parity")))
    monitor_output = _dict(result.data_outputs.get("monitor_poll"))
    source_output = _dict(result.data_outputs.get("watch_template"))
    legacy_source_result = _dict(source_output.get("result"))
    default_monitor = _dict(default_result.data_outputs.get("monitor_poll"))
    default_projection = _dict(default_record.get("projected_monitor_result"))
    default_output_projection = _dict(default_monitor.get("detection_bus_v2_monitor_wait_event_projection"))
    snapshot = _dict(result.detection_bus_v2)

    projection_isolated = bool(
        projection
        and legacy_source_result
        and projection is not legacy_source_result
        and projection.get("point") is not legacy_source_result.get("point")
        and projection.get("box") is not legacy_source_result.get("box")
    )
    legacy_untouched = bool(
        not monitor_output.get("result")
        and "projected_monitor_result" not in legacy_source_result
        and "detection_bus_v2_monitor_wait_event_projection" not in legacy_source_result
    )

    checks = {
        "runtime_ok": bool(result.ok),
        "default_off_runtime_ok": bool(default_result.ok),
        "default_off_has_no_projection": not default_projection and not default_output_projection,
        "claim_succeeded": bool(record.get("claim_succeeded", False)),
        "release_succeeded": bool(record.get("release_succeeded", False)),
        "projection_schema": projection.get("schema_version") == WAIT_EVENT_PROJECTION_SCHEMA,
        "projection_contract": projection.get("projection_contract") == WAIT_EVENT_PROJECTION_CONTRACT,
        "projection_parity_contract": parity.get("contract") == WAIT_EVENT_PROJECTION_PARITY_CONTRACT,
        "projection_parity_20_of_20": bool(parity.get("matched", False))
        and int(parity.get("passed", 0) or 0) == 20
        and int(parity.get("total", 0) or 0) == 20,
        "projection_isolated": projection_isolated,
        "legacy_result_untouched": legacy_untouched,
        "legacy_monitor_timeout_authoritative": str(monitor_output.get("monitor_outcome", "")) == "timeout",
        "timeout_branch_visited": "log_safe" in result.visited,
        "event_branch_not_visited": "target_from_watcher" not in result.visited,
        "no_action_target": not result.action_targets,
        "no_input": not result.input_results,
        "no_ack": int(snapshot.get("acked_event_count", 0) or 0) == 0,
        "no_claim_leak": int(snapshot.get("claimed_event_count", 0) or 0) == 0,
        "one_release": int(snapshot.get("released_claim_count", 0) or 0) == 1,
        "projection_output_matches_record": _dict(monitor_output.get("detection_bus_v2_monitor_wait_event_projection")) == projection,
    }
    errors = [name for name, ok in checks.items() if not ok]

    return {
        "schema_version": DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_CONTRACT,
        "projection_contract": WAIT_EVENT_PROJECTION_CONTRACT,
        "parity_contract": WAIT_EVENT_PROJECTION_PARITY_CONTRACT,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "run_id": result.run_id,
        "visited": list(result.visited),
        "default_off_visited": list(default_result.visited),
        "checks": checks,
        "passed_check_count": sum(1 for ok in checks.values() if ok),
        "check_count": len(checks),
        "failed_checks": errors,
        "wait_dynamic_record": record,
        "projected_monitor_result": projection,
        "projection_parity": parity,
        "legacy_source_result": legacy_source_result,
        "legacy_monitor_output": monitor_output,
        "default_off_record": default_record,
        "detection_bus_snapshot": snapshot,
        "feature_flag_default": False,
        "projection_requires_explicit_flag": True,
        "dynamic_query_claim_enabled": True,
        "monitor_result_projection_enabled": True,
        "projection_read_only": bool(projection.get("read_only", False)),
        "projection_authoritative": bool(projection.get("authoritative", True)),
        "projection_isolated_from_legacy": projection_isolated,
        "legacy_writeback_enabled": bool(projection.get("legacy_writeback_enabled", True)),
        "legacy_monitor_authoritative": True,
        "legacy_monitor_outcome": str(monitor_output.get("monitor_outcome", "")),
        "monitor_routes_from_projection": False,
        "action_target_consumes_projection": False,
        "ack_enabled": False,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "readiness_status": "READY_FOR_WAIT_EVENT_GUARDED_ACK_PROTOTYPE",
        "errors": errors,
        "boundary": [
            "The wait-event projection is built only from the DetectionBus envelope and active claim.",
            "The source Watcher's real legacy result is used only for parity; it is not overwritten.",
            "Legacy monitor.wait_event still selects the timeout branch in this prototype.",
            "Projection is read-only, non-authoritative, unacked and unavailable to ActionTarget.",
            "No controlled route, RuntimePlan schema change or real input dispatch.",
        ],
    }


def check_detection_bus_monitor_wait_event_result_projection(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    expected = {
        "schema_version": DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_CONTRACT,
        "projection_contract": WAIT_EVENT_PROJECTION_CONTRACT,
        "parity_contract": WAIT_EVENT_PROJECTION_PARITY_CONTRACT,
    }
    for key, value in expected.items():
        if payload.get(key) != value:
            errors.append(f"{key} mismatch")
    if payload.get("feature_flag_default") is not False:
        errors.append("feature_flag_default must remain false")
    if not bool(payload.get("projection_requires_explicit_flag", False)):
        errors.append("projection must require explicit opt-in")
    if not bool(payload.get("projection_read_only", False)):
        errors.append("projection must be read-only")
    if bool(payload.get("projection_authoritative", True)):
        errors.append("projection must be non-authoritative")
    if bool(payload.get("legacy_writeback_enabled", True)):
        errors.append("legacy writeback must remain disabled")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy monitor must remain authoritative")
    if payload.get("legacy_monitor_outcome") != "timeout":
        errors.append("legacy wait-event outcome must remain timeout")
    if bool(payload.get("monitor_routes_from_projection", True)):
        errors.append("monitor must not route from projection")
    if bool(payload.get("action_target_consumes_projection", True)):
        errors.append("ActionTarget must not consume projection")
    if bool(payload.get("ack_enabled", True)):
        errors.append("ack must remain disabled")
    if bool(payload.get("controlled_route_enabled", True)):
        errors.append("controlled route must remain disabled")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must remain disabled")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_wait_event_result_projection(payload: dict[str, Any]) -> str:
    parity = _dict(payload.get("projection_parity"))
    projection = _dict(payload.get("projected_monitor_result"))
    snapshot = _dict(payload.get("detection_bus_snapshot"))
    lines = [
        "DetectionBus Monitor Wait-Event Read-Only Result Projection Prototype",
        "=====================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Checks: {payload.get('passed_check_count')}/{payload.get('check_count')}",
        f"Readiness: {payload.get('readiness_status')}",
        "",
        "Projection:",
        f"  schema={projection.get('schema_version')}",
        f"  event_id={projection.get('event_id')} claim_id={projection.get('claim_id')}",
        f"  source={projection.get('source')} node={projection.get('source_node')} op={projection.get('source_op')}",
        f"  read_only={projection.get('read_only')} authoritative={projection.get('authoritative')}",
        f"  routing_enabled={projection.get('routing_enabled')} legacy_writeback={projection.get('legacy_writeback_enabled')}",
        f"  acked={projection.get('acked')} action_target_consumption={projection.get('action_target_consumption_enabled')}",
        "",
        "Legacy parity:",
        f"  matched={parity.get('matched')} passed={parity.get('passed')}/{parity.get('total')}",
        f"  failed_fields={parity.get('failed_fields')}",
        f"  legacy_monitor_outcome={payload.get('legacy_monitor_outcome')}",
        f"  projection_isolated={payload.get('projection_isolated_from_legacy')}",
        "",
        "DetectionBus lifecycle:",
        f"  claimed={snapshot.get('claimed_event_count')} released={snapshot.get('released_claim_count')} acked={snapshot.get('acked_event_count')}",
        f"  ActionTarget consumes projection={payload.get('action_target_consumes_projection')}",
        f"  controlled route={payload.get('controlled_route_enabled')} real_input={payload.get('real_input')}",
    ]
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_result_projection(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_JSON
    txt_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_wait_event_result_projection(payload), encoding="utf-8")
    return json_path, txt_path
