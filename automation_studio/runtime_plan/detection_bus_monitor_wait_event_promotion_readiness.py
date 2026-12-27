from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_monitor_wait_event_dynamic_query_claim import (
    build_detection_bus_monitor_wait_event_dynamic_query_claim,
    check_detection_bus_monitor_wait_event_dynamic_query_claim,
)
from .detection_bus_monitor_wait_event_guarded_ack import (
    build_detection_bus_monitor_wait_event_guarded_ack,
    check_detection_bus_monitor_wait_event_guarded_ack,
)
from .detection_bus_monitor_wait_event_result_projection import (
    build_detection_bus_monitor_wait_event_result_projection,
    check_detection_bus_monitor_wait_event_result_projection,
)
from .detection_bus_monitor_wait_event_shadow_route_decision import (
    build_detection_bus_monitor_wait_event_shadow_route_decision,
    check_detection_bus_monitor_wait_event_shadow_route_decision,
)
from .detection_bus_monitor_wait_event_shadow_route_safety import (
    build_detection_bus_monitor_wait_event_shadow_route_safety,
    check_detection_bus_monitor_wait_event_shadow_route_safety,
)
from .models import RuntimePlan

DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_SCHEMA = (
    "detection_bus_monitor_wait_event_shadow_route_promotion_readiness_report_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_CONTRACT = (
    "detection_bus_monitor_wait_event_shadow_route_promotion_readiness_gate_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_STAGE_CONTRACT = (
    "detection_bus_monitor_wait_event_promotion_readiness_stage_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_JSON = (
    "detection_bus_monitor_wait_event_promotion_readiness.json"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_TXT = (
    "detection_bus_monitor_wait_event_promotion_readiness.txt"
)


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _projection_plan(plan: RuntimePlan) -> RuntimePlan:
    runtime_plan = deepcopy(plan)
    for node in runtime_plan.nodes:
        if node.id == "monitor_poll":
            node.input_bindings = {
                key: value
                for key, value in dict(node.input_bindings or {}).items()
                if key != "watcher_result"
            }
    return runtime_plan


def _stage(
    *,
    name: str,
    payload: dict[str, Any],
    errors: list[str],
    evidence: dict[str, Any],
) -> dict[str, Any]:
    return {
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_STAGE_CONTRACT,
        "stage": name,
        "schema_version": str(payload.get("schema_version", "")),
        "stage_contract": str(payload.get("contract", "")),
        "ok": bool(payload.get("ok", False)) and not errors,
        "check_errors": list(errors),
        "evidence": deepcopy(evidence),
        "legacy_monitor_authoritative": bool(payload.get("legacy_monitor_authoritative", True)),
        "runtime_plan_schema_changed": bool(payload.get("runtime_plan_schema_changed", True)),
        "real_input": bool(payload.get("real_input", True)),
    }


def _producer_evidence(ack_payload: dict[str, Any]) -> dict[str, Any]:
    record = _dict(ack_payload.get("healthy_record"))
    candidate = _dict(record.get("candidate"))
    envelope_payload = _dict(candidate.get("payload"))
    projection = _dict(ack_payload.get("healthy_projection"))
    snapshot = _dict(ack_payload.get("healthy_snapshot"))
    return {
        "source": str(candidate.get("source", "")),
        "source_node": str(candidate.get("source_node", "")),
        "source_op": str(candidate.get("source_op", "")),
        "source_port": str(candidate.get("source_port", "")),
        "source_type": str(candidate.get("source_type", "")),
        "result_type": str(envelope_payload.get("result_type", "")),
        "legacy_event_id": str(envelope_payload.get("legacy_event_id", "")),
        "event_id": str(candidate.get("event_id", "")),
        "event_count": int(snapshot.get("event_count", 0) or 0),
        "projection_source": str(projection.get("source", "")),
        "projection_source_node": str(projection.get("source_node", "")),
        "projection_source_op": str(projection.get("source_op", "")),
    }


def _producer_checks(evidence: dict[str, Any]) -> dict[str, bool]:
    return {
        "source_exact": evidence.get("source") == "watcher.template_match",
        "source_node_exact": evidence.get("source_node") == "watch_template",
        "source_op_exact": evidence.get("source_op") == "watcher_template_match",
        "source_port_exact": evidence.get("source_port") == "result",
        "source_type_watcher": evidence.get("source_type") == "watcher",
        "result_type_exact": evidence.get("result_type") == "watcher_template_match",
        "event_present": bool(evidence.get("event_id")),
        "legacy_link_present": bool(evidence.get("legacy_event_id")),
        "single_event": int(evidence.get("event_count", 0) or 0) == 1,
        "projection_source_identity": (
            evidence.get("projection_source") == evidence.get("source")
            and evidence.get("projection_source_node") == evidence.get("source_node")
            and evidence.get("projection_source_op") == evidence.get("source_op")
        ),
    }


def build_detection_bus_monitor_wait_event_promotion_readiness(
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

    dynamic = build_detection_bus_monitor_wait_event_dynamic_query_claim()
    projection = build_detection_bus_monitor_wait_event_result_projection(
        plan=_projection_plan(plan),
        project_root=root,
        project_path=project_path,
        project_name=project_name,
        output_dir=out,
    )
    ack = build_detection_bus_monitor_wait_event_guarded_ack(
        plan=deepcopy(plan),
        project_root=root,
        project_path=project_path,
        project_name=project_name,
        output_dir=out,
    )
    route = build_detection_bus_monitor_wait_event_shadow_route_decision(
        plan=deepcopy(plan),
        project_root=root,
        project_path=project_path,
        project_name=project_name,
        output_dir=out,
    )
    safety = build_detection_bus_monitor_wait_event_shadow_route_safety(
        plan=deepcopy(plan),
        project_root=root,
        project_path=project_path,
        project_name=project_name,
        output_dir=out,
    )

    producer_evidence = _producer_evidence(ack)
    producer_checks = _producer_checks(producer_evidence)
    producer_errors = [name for name, ok in producer_checks.items() if not ok]
    producer_payload = {
        "schema_version": "detection_bus_monitor_wait_event_producer_evidence_v0_1",
        "contract": "detection_bus_monitor_wait_event_producer_evidence_contract_v0_1",
        "ok": not producer_errors,
        "legacy_monitor_authoritative": True,
        "runtime_plan_schema_changed": False,
        "real_input": False,
    }

    stages = {
        "producer_publish": _stage(
            name="producer_publish",
            payload=producer_payload,
            errors=producer_errors,
            evidence={
                **producer_evidence,
                "checks": producer_checks,
                "passed": sum(1 for value in producer_checks.values() if value),
                "total": len(producer_checks),
            },
        ),
        "dynamic_query_claim": _stage(
            name="dynamic_query_claim",
            payload=dynamic,
            errors=check_detection_bus_monitor_wait_event_dynamic_query_claim(dynamic),
            evidence={
                "cases": int(dynamic.get("case_count", 0) or 0),
                "passed_cases": int(dynamic.get("passed_case_count", 0) or 0),
                "resolved_blockers": int(dynamic.get("resolved_blocker_count", 0) or 0),
                "release_supported": bool(dynamic.get("claimed_event_release_supported", False)),
                "abandon_supported": bool(dynamic.get("claimed_event_abandon_supported", False)),
            },
        ),
        "result_projection": _stage(
            name="result_projection",
            payload=projection,
            errors=check_detection_bus_monitor_wait_event_result_projection(projection),
            evidence={
                "checks": int(projection.get("check_count", 0) or 0),
                "passed_checks": int(projection.get("passed_check_count", 0) or 0),
                "parity": deepcopy(_dict(projection.get("projection_parity"))),
                "read_only": bool(projection.get("projection_read_only", False)),
                "authoritative": bool(projection.get("projection_authoritative", True)),
            },
        ),
        "guarded_ack": _stage(
            name="guarded_ack",
            payload=ack,
            errors=check_detection_bus_monitor_wait_event_guarded_ack(ack),
            evidence={
                "cases": int(ack.get("case_count", 0) or 0),
                "passed_cases": int(ack.get("passed_case_count", 0) or 0),
                "checks": int(ack.get("check_count", 0) or 0),
                "passed_checks": int(ack.get("passed_check_count", 0) or 0),
                "eligibility": deepcopy(_dict(ack.get("healthy_eligibility"))),
                "snapshot": deepcopy(_dict(ack.get("healthy_snapshot"))),
            },
        ),
        "shadow_route_decision": _stage(
            name="shadow_route_decision",
            payload=route,
            errors=check_detection_bus_monitor_wait_event_shadow_route_decision(route),
            evidence={
                "cases": int(route.get("case_count", 0) or 0),
                "passed_cases": int(route.get("passed_case_count", 0) or 0),
                "checks": int(route.get("check_count", 0) or 0),
                "passed_checks": int(route.get("passed_check_count", 0) or 0),
                "parity": deepcopy(_dict(route.get("healthy_shadow_route_parity"))),
                "shadow": deepcopy(_dict(route.get("healthy_shadow_route_decision"))),
            },
        ),
        "shadow_route_safety": _stage(
            name="shadow_route_safety",
            payload=safety,
            errors=check_detection_bus_monitor_wait_event_shadow_route_safety(safety),
            evidence={
                "cases": int(safety.get("case_count", 0) or 0),
                "passed_cases": int(safety.get("passed_case_count", 0) or 0),
                "checks": int(safety.get("check_count", 0) or 0),
                "passed_checks": int(safety.get("passed_check_count", 0) or 0),
                "healthy_gate": bool(_dict(safety.get("healthy_case")).get("safety_gate_allowed", False)),
                "shadow_route_never_applied": bool(safety.get("shadow_route_never_applied_all_cases", False)),
            },
        ),
    }

    producer = stages["producer_publish"]["evidence"]
    dynamic_e = stages["dynamic_query_claim"]["evidence"]
    projection_e = stages["result_projection"]["evidence"]
    ack_e = stages["guarded_ack"]["evidence"]
    route_e = stages["shadow_route_decision"]["evidence"]
    safety_e = stages["shadow_route_safety"]["evidence"]
    eligibility = _dict(ack_e.get("eligibility"))
    ack_snapshot = _dict(ack_e.get("snapshot"))
    projection_parity = _dict(projection_e.get("parity"))
    route_parity = _dict(route_e.get("parity"))
    shadow = _dict(route_e.get("shadow"))

    gate_checks = {
        "all_stages_ok": all(bool(stage.get("ok", False)) for stage in stages.values()),
        "producer_evidence_complete": producer.get("passed") == producer.get("total") == 10,
        "producer_identity_exact": bool(producer.get("checks", {}).get("projection_source_identity", False)),
        "dynamic_matrix_complete": dynamic_e.get("passed_cases") == dynamic_e.get("cases") == 14,
        "dynamic_blockers_resolved": dynamic_e.get("resolved_blockers") == 2,
        "claim_release_supported": bool(dynamic_e.get("release_supported", False)),
        "claim_abandon_supported": bool(dynamic_e.get("abandon_supported", False)),
        "projection_stage_complete": projection_e.get("passed_checks") == projection_e.get("checks") == 20,
        "projection_parity_complete": bool(projection_parity.get("matched", False))
        and projection_parity.get("passed") == projection_parity.get("total") == 20,
        "projection_read_only_non_authoritative": bool(projection_e.get("read_only", False))
        and not bool(projection_e.get("authoritative", True)),
        "guarded_ack_matrix_complete": ack_e.get("passed_cases") == ack_e.get("cases") == 9,
        "guarded_ack_checks_complete": ack_e.get("passed_checks") == ack_e.get("checks") == 22,
        "guarded_ack_eligibility_complete": bool(eligibility.get("eligible", False))
        and eligibility.get("passed") == eligibility.get("total") == 16,
        "single_claim_single_ack": ack_snapshot.get("claimed_event_count") == 1
        and ack_snapshot.get("acked_event_count") == 1,
        "shadow_route_matrix_complete": route_e.get("passed_cases") == route_e.get("cases") == 3,
        "shadow_route_checks_complete": route_e.get("passed_checks") == route_e.get("checks") == 25,
        "shadow_route_parity_complete": bool(route_parity.get("matched", False))
        and route_parity.get("passed") == route_parity.get("total") == 13,
        "shadow_route_read_only_unapplied": bool(shadow.get("read_only", False))
        and not bool(shadow.get("authoritative", True))
        and not bool(shadow.get("route_applied", True)),
        "safety_matrix_complete": safety_e.get("passed_cases") == safety_e.get("cases") == 11,
        "safety_checks_complete": safety_e.get("passed_checks") == safety_e.get("checks") == 20,
        "healthy_route_safety_gate_allowed": bool(safety_e.get("healthy_gate", False)),
        "shadow_route_never_applied": bool(safety_e.get("shadow_route_never_applied", False)),
        "legacy_authority_preserved": all(
            bool(stage.get("legacy_monitor_authoritative", False)) for stage in stages.values()
        ),
        "runtime_plan_schema_unchanged": all(
            not bool(stage.get("runtime_plan_schema_changed", True)) for stage in stages.values()
        ),
        "real_input_disabled": all(not bool(stage.get("real_input", True)) for stage in stages.values()),
    }
    failed_checks = [name for name, passed in gate_checks.items() if not passed]
    stage_errors = {
        name: list(stage.get("check_errors", []))
        for name, stage in stages.items()
        if stage.get("check_errors")
    }
    errors: list[str] = []
    if failed_checks:
        errors.append(f"promotion readiness checks failed: {failed_checks}")
    if stage_errors:
        errors.append(f"stage validation errors: {stage_errors}")
    ready = not failed_checks and not stage_errors

    return {
        "schema_version": DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_CONTRACT,
        "stage_contract": DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_STAGE_CONTRACT,
        "ok": ready,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "stage_order": list(stages),
        "stage_count": len(stages),
        "passed_stage_count": sum(1 for stage in stages.values() if stage.get("ok")),
        "failed_stage_count": sum(1 for stage in stages.values() if not stage.get("ok")),
        "stages": stages,
        "gate_check_count": len(gate_checks),
        "passed_gate_check_count": sum(1 for passed in gate_checks.values() if passed),
        "failed_gate_check_count": len(failed_checks),
        "gate_checks": gate_checks,
        "failed_gate_checks": failed_checks,
        "promotion_status": (
            "READY_FOR_WAIT_EVENT_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE"
            if ready
            else "NOT_READY"
        ),
        "ready_for_controlled_route_prototype": ready,
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "authoritative_cutover_blockers": [
            "controlled-route feature flag, rollback and fault-injection matrix are not implemented for monitor.wait_event",
            "ActionTarget still consumes only the authoritative legacy watcher_result",
            "Qt UI has no wait-event promotion control or readiness surface",
            "authoritative cutover requires a later explicit release decision",
        ],
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "shadow_route_applied": False,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "next_slice": "V4.33.7 DetectionBus Monitor Wait-Event Controlled Route Feature Flag Prototype",
        "errors": errors,
        "boundary": [
            "This gate authorizes only a future default-off wait-event controlled-route feature flag prototype.",
            "It does not apply a DetectionBus route or authorize authoritative cutover.",
            "Legacy monitor.wait_event remains the sole authoritative event/timeout route selector.",
            "ActionTarget consumption, RuntimePlan schema change and real input remain disabled.",
        ],
    }


def check_detection_bus_monitor_wait_event_promotion_readiness(
    payload: dict[str, Any],
) -> list[str]:
    errors = [str(item) for item in payload.get("errors", []) if str(item)]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("stage_contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_STAGE_CONTRACT:
        errors.append("stage contract mismatch")
    if int(payload.get("stage_count", 0) or 0) != 6:
        errors.append("expected 6 readiness stages")
    if int(payload.get("passed_stage_count", 0) or 0) != 6:
        errors.append("all 6 readiness stages must pass")
    if int(payload.get("failed_stage_count", 0) or 0) != 0:
        errors.append("readiness gate must contain no failed stage")
    if int(payload.get("gate_check_count", 0) or 0) != 25:
        errors.append("expected 25 deterministic readiness checks")
    if int(payload.get("passed_gate_check_count", 0) or 0) != 25:
        errors.append("all 25 readiness checks must pass")
    if int(payload.get("failed_gate_check_count", 0) or 0) != 0:
        errors.append("readiness gate must contain no failed checks")
    if list(payload.get("failed_gate_checks", [])):
        errors.append("failed gate checks must be empty")
    if not bool(payload.get("ready_for_controlled_route_prototype", False)):
        errors.append("wait-event controlled-route prototype readiness must pass")
    if payload.get("promotion_status") != "READY_FOR_WAIT_EVENT_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE":
        errors.append("promotion status mismatch")
    if bool(payload.get("ready_for_authoritative_cutover", True)):
        errors.append("authoritative cutover must remain blocked")
    if payload.get("authoritative_cutover_status") != "BLOCKED_BY_DESIGN":
        errors.append("authoritative cutover status mismatch")
    if not list(payload.get("authoritative_cutover_blockers", [])):
        errors.append("authoritative cutover blockers must remain explicit")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor must remain authoritative")
    for key in (
        "monitor_routes_from_detection_bus",
        "action_target_consumes_detection_bus",
        "shadow_route_applied",
        "controlled_route_enabled",
        "runtime_plan_schema_changed",
        "real_input",
    ):
        if bool(payload.get(key, True)):
            errors.append(f"{key} must be false")
    for name, stage in _dict(payload.get("stages")).items():
        if stage.get("contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_STAGE_CONTRACT:
            errors.append(f"stage contract mismatch: {name}")
        if not bool(stage.get("ok", False)):
            errors.append(f"stage failed: {name}")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_wait_event_promotion_readiness(
    payload: dict[str, Any],
) -> str:
    lines = [
        "DetectionBus Monitor Wait-Event Shadow Route Promotion Readiness Gate",
        "=====================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Stages: {payload.get('passed_stage_count')}/{payload.get('stage_count')}",
        f"Gate checks: {payload.get('passed_gate_check_count')}/{payload.get('gate_check_count')}",
        f"Promotion status: {payload.get('promotion_status')}",
        f"Ready for controlled route prototype: {payload.get('ready_for_controlled_route_prototype')}",
        f"Ready for authoritative cutover: {payload.get('ready_for_authoritative_cutover')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Shadow route applied: {payload.get('shadow_route_applied')}",
        f"Controlled route enabled: {payload.get('controlled_route_enabled')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Lifecycle stages:",
    ]
    for name in payload.get("stage_order", []):
        stage = _dict(_dict(payload.get("stages")).get(name))
        evidence = _dict(stage.get("evidence"))
        lines.append(
            f"  - {name}: ok={stage.get('ok')} schema={stage.get('schema_version')} evidence={evidence}"
        )
    lines.extend(["", "Authoritative cutover blockers:"])
    lines.extend(f"  - {item}" for item in payload.get("authoritative_cutover_blockers", []))
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_promotion_readiness(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_JSON
    txt_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_wait_event_promotion_readiness(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
