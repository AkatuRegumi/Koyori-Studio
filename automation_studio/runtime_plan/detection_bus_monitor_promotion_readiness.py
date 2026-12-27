from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from .detection_bus_monitor_ack_legacy_accept import (
    build_detection_bus_monitor_ack_legacy_accept,
    check_detection_bus_monitor_ack_legacy_accept,
)
from .detection_bus_monitor_query_claim import (
    build_detection_bus_monitor_query_claim,
    check_detection_bus_monitor_query_claim,
)
from .detection_bus_monitor_result_projection import (
    build_detection_bus_monitor_result_projection,
    check_detection_bus_monitor_result_projection,
)
from .detection_bus_monitor_shadow_route_decision import (
    build_detection_bus_monitor_shadow_route_decision,
    check_detection_bus_monitor_shadow_route_decision,
)
from .detection_bus_monitor_shadow_route_safety import (
    build_detection_bus_monitor_shadow_route_safety,
    check_detection_bus_monitor_shadow_route_safety,
)
from .detection_bus_watcher_template_publish import (
    build_detection_bus_watcher_template_publish,
    check_detection_bus_watcher_template_publish,
)
from .models import RuntimePlan

DETECTION_BUS_MONITOR_PROMOTION_READINESS_SCHEMA = (
    "detection_bus_monitor_shadow_route_promotion_readiness_report_v0_1"
)
DETECTION_BUS_MONITOR_PROMOTION_READINESS_CONTRACT = (
    "detection_bus_monitor_shadow_route_promotion_readiness_gate_v0_1"
)
DETECTION_BUS_MONITOR_PROMOTION_READINESS_STAGE_CONTRACT = (
    "detection_bus_monitor_promotion_readiness_stage_v0_1"
)
DETECTION_BUS_MONITOR_PROMOTION_READINESS_JSON = (
    "detection_bus_monitor_promotion_readiness.json"
)
DETECTION_BUS_MONITOR_PROMOTION_READINESS_TXT = (
    "detection_bus_monitor_promotion_readiness.txt"
)


Builder = Callable[..., dict[str, Any]]
Checker = Callable[[dict[str, Any]], list[str]]


def _parity_summary(value: Any) -> dict[str, Any]:
    parity = value if isinstance(value, dict) else {}
    return {
        "matched": bool(parity.get("matched", False)),
        "passed": int(parity.get("passed", 0) or 0),
        "total": int(parity.get("total", 0) or 0),
        "failed_fields": list(parity.get("failed_fields", parity.get("mismatches", [])) or []),
    }


def _snapshot_counts(payload: dict[str, Any]) -> dict[str, int]:
    snapshot = payload.get("detection_bus_snapshot")
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    return {
        "event_count": int(snapshot.get("event_count", payload.get("detection_bus_event_count", 0)) or 0),
        "claimed_event_count": int(snapshot.get("claimed_event_count", 0) or 0),
        "acked_event_count": int(snapshot.get("acked_event_count", 0) or 0),
    }


def _run_stage(
    *,
    name: str,
    builder: Builder,
    checker: Checker,
    plan: RuntimePlan,
    project_root: Path,
    project_path: str | Path,
    project_name: str,
    output_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    payload = builder(
        plan=deepcopy(plan),
        project_root=project_root,
        project_path=project_path,
        project_name=project_name,
        output_dir=output_dir,
    )
    check_errors = checker(payload)
    summary: dict[str, Any] = {
        "contract": DETECTION_BUS_MONITOR_PROMOTION_READINESS_STAGE_CONTRACT,
        "stage": name,
        "schema_version": str(payload.get("schema_version", "")),
        "stage_contract": str(payload.get("contract", "")),
        "ok": bool(payload.get("ok", False)) and not check_errors,
        "check_errors": list(check_errors),
        "counts": _snapshot_counts(payload),
        "runtime_integration_enabled": bool(payload.get("runtime_integration_enabled", False)),
        "runtime_plan_schema_changed": bool(payload.get("runtime_plan_schema_changed", True)),
        "real_input": bool(payload.get("real_input", True)),
    }
    if name == "publish":
        summary["parity"] = _parity_summary(payload.get("dual_write_parity"))
        summary["legacy_event_authoritative"] = bool(payload.get("legacy_event_authoritative", False))
    elif name == "query_claim":
        summary["parity"] = _parity_summary(payload.get("parity"))
        summary["legacy_monitor_authoritative"] = bool(payload.get("legacy_monitor_authoritative", False))
        summary["detection_bus_ack_enabled"] = bool(payload.get("detection_bus_ack_enabled", True))
    elif name == "ack":
        summary["parity"] = _parity_summary(payload.get("parity"))
        summary["legacy_monitor_authoritative"] = bool(payload.get("legacy_monitor_authoritative", False))
        summary["ack_after_legacy_accept_only"] = bool(payload.get("ack_after_legacy_accept_only", False))
    elif name == "projection":
        summary["parity"] = _parity_summary(payload.get("projection_parity"))
        summary["projection_read_only"] = bool(payload.get("projection_read_only", False))
        summary["projection_authoritative"] = bool(payload.get("projection_authoritative", True))
    elif name == "shadow_route":
        summary["parity"] = _parity_summary(payload.get("shadow_route_parity"))
        summary["projection_parity"] = _parity_summary(payload.get("projection_parity"))
        summary["shadow_route_read_only"] = bool(payload.get("shadow_route_read_only", False))
        summary["shadow_route_authoritative"] = bool(payload.get("shadow_route_authoritative", True))
        summary["shadow_route_applied"] = bool(payload.get("shadow_route_applied", True))
    elif name == "safety_matrix":
        summary["case_count"] = int(payload.get("case_count", 0) or 0)
        summary["passed_case_count"] = int(payload.get("passed_case_count", 0) or 0)
        summary["failed_case_count"] = int(payload.get("failed_case_count", 0) or 0)
        summary["negative_reasons_observed"] = bool(payload.get("negative_reasons_observed", False))
        summary["shadow_route_never_applied_all_cases"] = bool(
            payload.get("shadow_route_never_applied_all_cases", False)
        )
        summary["legacy_monitor_authoritative"] = bool(payload.get("legacy_monitor_authoritative", False))
    return payload, summary


def _gate_checks(stages: dict[str, dict[str, Any]]) -> dict[str, bool]:
    publish = stages["publish"]
    query = stages["query_claim"]
    ack = stages["ack"]
    projection = stages["projection"]
    shadow = stages["shadow_route"]
    safety = stages["safety_matrix"]
    return {
        "publish_stage_ok": bool(publish.get("ok", False)),
        "publish_parity_complete": publish.get("parity", {}).get("passed") == 14
        and publish.get("parity", {}).get("total") == 14
        and bool(publish.get("parity", {}).get("matched", False)),
        "query_claim_stage_ok": bool(query.get("ok", False)),
        "single_claim_without_ack_verified": query.get("counts", {}).get("claimed_event_count") == 1
        and query.get("counts", {}).get("acked_event_count") == 0
        and not bool(query.get("detection_bus_ack_enabled", True)),
        "ack_stage_ok": bool(ack.get("ok", False)),
        "guarded_single_ack_verified": ack.get("counts", {}).get("claimed_event_count") == 1
        and ack.get("counts", {}).get("acked_event_count") == 1
        and bool(ack.get("ack_after_legacy_accept_only", False)),
        "projection_stage_ok": bool(projection.get("ok", False)),
        "projection_parity_complete": projection.get("parity", {}).get("passed") == 22
        and projection.get("parity", {}).get("total") == 22
        and bool(projection.get("parity", {}).get("matched", False)),
        "projection_remains_read_only": bool(projection.get("projection_read_only", False))
        and not bool(projection.get("projection_authoritative", True)),
        "shadow_route_stage_ok": bool(shadow.get("ok", False)),
        "shadow_route_parity_complete": shadow.get("parity", {}).get("passed") == 13
        and shadow.get("parity", {}).get("total") == 13
        and bool(shadow.get("parity", {}).get("matched", False)),
        "shadow_route_remains_unapplied": bool(shadow.get("shadow_route_read_only", False))
        and not bool(shadow.get("shadow_route_authoritative", True))
        and not bool(shadow.get("shadow_route_applied", True)),
        "safety_matrix_stage_ok": bool(safety.get("ok", False)),
        "safety_matrix_complete": safety.get("passed_case_count") == 6
        and safety.get("case_count") == 6
        and safety.get("failed_case_count") == 0,
        "negative_reasons_observable": bool(safety.get("negative_reasons_observed", False)),
        "shadow_never_applied_across_matrix": bool(
            safety.get("shadow_route_never_applied_all_cases", False)
        ),
        "legacy_authority_preserved": all(
            bool(stages[name].get("legacy_monitor_authoritative", False))
            for name in ("query_claim", "ack", "safety_matrix")
        ),
        "runtime_plan_schema_unchanged": all(
            not bool(stage.get("runtime_plan_schema_changed", True)) for stage in stages.values()
        ),
        "real_input_disabled": all(not bool(stage.get("real_input", True)) for stage in stages.values()),
    }


def build_detection_bus_monitor_promotion_readiness(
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

    definitions: tuple[tuple[str, Builder, Checker], ...] = (
        ("publish", build_detection_bus_watcher_template_publish, check_detection_bus_watcher_template_publish),
        ("query_claim", build_detection_bus_monitor_query_claim, check_detection_bus_monitor_query_claim),
        ("ack", build_detection_bus_monitor_ack_legacy_accept, check_detection_bus_monitor_ack_legacy_accept),
        ("projection", build_detection_bus_monitor_result_projection, check_detection_bus_monitor_result_projection),
        ("shadow_route", build_detection_bus_monitor_shadow_route_decision, check_detection_bus_monitor_shadow_route_decision),
        ("safety_matrix", build_detection_bus_monitor_shadow_route_safety, check_detection_bus_monitor_shadow_route_safety),
    )

    stage_payloads: dict[str, dict[str, Any]] = {}
    stage_summaries: dict[str, dict[str, Any]] = {}
    for name, builder, checker in definitions:
        payload, summary = _run_stage(
            name=name,
            builder=builder,
            checker=checker,
            plan=plan,
            project_root=root,
            project_path=project_path,
            project_name=project_name,
            output_dir=out,
        )
        stage_payloads[name] = payload
        stage_summaries[name] = summary

    checks = _gate_checks(stage_summaries)
    failed_checks = [name for name, passed in checks.items() if not passed]
    passed_checks = sum(1 for passed in checks.values() if passed)
    controlled_promotion_ready = not failed_checks

    authoritative_cutover_blockers = [
        "producer coverage is limited to watcher.template_match",
        "consumer coverage is limited to monitor.poll_once",
        "controlled route-selection feature flag and rollback path are not implemented",
        "ActionTarget still consumes the authoritative legacy watcher_result only",
        "Qt UI has no promotion control or readiness surface yet",
    ]

    stage_errors = {
        name: list(summary.get("check_errors", []))
        for name, summary in stage_summaries.items()
        if summary.get("check_errors")
    }
    errors: list[str] = []
    if failed_checks:
        errors.append(f"promotion readiness checks failed: {failed_checks}")
    if stage_errors:
        errors.append(f"stage validation errors: {stage_errors}")

    return {
        "schema_version": DETECTION_BUS_MONITOR_PROMOTION_READINESS_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_PROMOTION_READINESS_CONTRACT,
        "stage_contract": DETECTION_BUS_MONITOR_PROMOTION_READINESS_STAGE_CONTRACT,
        "ok": controlled_promotion_ready and not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "stage_order": [name for name, _builder, _checker in definitions],
        "stage_count": len(stage_summaries),
        "passed_stage_count": sum(1 for stage in stage_summaries.values() if stage.get("ok")),
        "failed_stage_count": sum(1 for stage in stage_summaries.values() if not stage.get("ok")),
        "stages": stage_summaries,
        "gate_check_count": len(checks),
        "passed_gate_check_count": passed_checks,
        "failed_gate_check_count": len(failed_checks),
        "gate_checks": checks,
        "failed_gate_checks": failed_checks,
        "promotion_status": (
            "READY_FOR_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE"
            if controlled_promotion_ready
            else "NOT_READY"
        ),
        "ready_for_controlled_promotion": controlled_promotion_ready,
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "authoritative_cutover_blockers": authoritative_cutover_blockers,
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "shadow_route_applied": False,
        "runtime_integration_enabled": True,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "next_slice": "V4.30.8 DetectionBus Monitor Controlled Route Feature Flag Prototype",
        "errors": errors,
        "boundary": [
            "This gate authorizes only implementation of a default-off controlled route-selection feature flag prototype.",
            "It does not authorize authoritative cutover or ActionTarget DetectionBus consumption.",
            "The legacy Monitor remains the sole authoritative route source.",
            "No RuntimePlan schema change and no real input dispatch.",
        ],
    }


def check_detection_bus_monitor_promotion_readiness(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_PROMOTION_READINESS_SCHEMA:
        errors.append("promotion readiness schema mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_PROMOTION_READINESS_CONTRACT:
        errors.append("promotion readiness contract mismatch")
    if int(payload.get("stage_count", 0) or 0) != 6:
        errors.append("readiness gate must contain 6 lifecycle stages")
    if int(payload.get("passed_stage_count", 0) or 0) != 6:
        errors.append("all 6 lifecycle stages must pass")
    if int(payload.get("failed_stage_count", 0) or 0) != 0:
        errors.append("readiness gate must contain no failed stages")
    if int(payload.get("gate_check_count", 0) or 0) != 19:
        errors.append("readiness gate must contain 19 deterministic checks")
    if int(payload.get("passed_gate_check_count", 0) or 0) != 19:
        errors.append("all 19 readiness checks must pass")
    if int(payload.get("failed_gate_check_count", 0) or 0) != 0:
        errors.append("readiness gate must contain no failed checks")
    if list(payload.get("failed_gate_checks", [])):
        errors.append("failed gate check list must be empty")
    if not bool(payload.get("ready_for_controlled_promotion", False)):
        errors.append("controlled promotion readiness must pass")
    if payload.get("promotion_status") != "READY_FOR_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE":
        errors.append("promotion status mismatch")
    if bool(payload.get("ready_for_authoritative_cutover", True)):
        errors.append("authoritative cutover must remain blocked")
    if payload.get("authoritative_cutover_status") != "BLOCKED_BY_DESIGN":
        errors.append("authoritative cutover status mismatch")
    if not list(payload.get("authoritative_cutover_blockers", [])):
        errors.append("authoritative cutover blockers must remain explicit")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor must remain authoritative")
    if bool(payload.get("monitor_routes_from_detection_bus", True)):
        errors.append("Monitor must not route from DetectionBus yet")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must not consume DetectionBus yet")
    if bool(payload.get("shadow_route_applied", True)):
        errors.append("shadow route must remain unapplied")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must remain unchanged")
    if bool(payload.get("real_input", True)):
        errors.append("real input must remain disabled")
    for name, stage in (payload.get("stages") or {}).items():
        if not isinstance(stage, dict):
            errors.append(f"invalid stage payload: {name}")
            continue
        if stage.get("contract") != DETECTION_BUS_MONITOR_PROMOTION_READINESS_STAGE_CONTRACT:
            errors.append(f"stage contract mismatch: {name}")
        if not bool(stage.get("ok", False)):
            errors.append(f"stage failed: {name}")
    errors.extend(str(item) for item in payload.get("errors", []) if str(item))
    return errors


def render_detection_bus_monitor_promotion_readiness(payload: dict[str, Any]) -> str:
    lines = [
        "DetectionBus Monitor Shadow Route Promotion Readiness Gate v0.1",
        "================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Stages: {payload.get('passed_stage_count')}/{payload.get('stage_count')}",
        f"Gate checks: {payload.get('passed_gate_check_count')}/{payload.get('gate_check_count')}",
        f"Promotion status: {payload.get('promotion_status')}",
        f"Ready for controlled promotion: {payload.get('ready_for_controlled_promotion')}",
        f"Ready for authoritative cutover: {payload.get('ready_for_authoritative_cutover')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Shadow route applied: {payload.get('shadow_route_applied')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Lifecycle stages:",
    ]
    for name in payload.get("stage_order", []):
        stage = (payload.get("stages") or {}).get(name, {})
        parity = stage.get("parity") if isinstance(stage.get("parity"), dict) else {}
        extra = ""
        if parity:
            extra = f" parity={parity.get('passed')}/{parity.get('total')} matched={parity.get('matched')}"
        if name == "safety_matrix":
            extra = f" cases={stage.get('passed_case_count')}/{stage.get('case_count')}"
        lines.append(f"  - {name}: ok={stage.get('ok')}{extra}")
    lines.extend(["", "Authoritative cutover blockers:"])
    lines.extend(f"  - {item}" for item in payload.get("authoritative_cutover_blockers", []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_promotion_readiness(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_PROMOTION_READINESS_JSON
    txt_path = out / DETECTION_BUS_MONITOR_PROMOTION_READINESS_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_promotion_readiness(payload), encoding="utf-8")
    return json_path, txt_path
