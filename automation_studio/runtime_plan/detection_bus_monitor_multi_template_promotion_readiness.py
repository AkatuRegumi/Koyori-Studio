from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from .detection_bus_watcher_multi_template_publish import build_detection_bus_watcher_multi_template_publish, check_detection_bus_watcher_multi_template_publish
from .detection_bus_monitor_multi_template_query_claim import build_detection_bus_monitor_multi_template_query_claim, check_detection_bus_monitor_multi_template_query_claim
from .detection_bus_monitor_multi_template_ack_legacy_accept import build_detection_bus_monitor_multi_template_ack_legacy_accept, check_detection_bus_monitor_multi_template_ack_legacy_accept
from .detection_bus_monitor_multi_template_result_projection import build_detection_bus_monitor_multi_template_result_projection, check_detection_bus_monitor_multi_template_result_projection
from .detection_bus_monitor_multi_template_shadow_route_decision import build_detection_bus_monitor_multi_template_shadow_route_decision, check_detection_bus_monitor_multi_template_shadow_route_decision
from .detection_bus_monitor_multi_template_shadow_route_safety import build_detection_bus_monitor_multi_template_shadow_route_safety, check_detection_bus_monitor_multi_template_shadow_route_safety
from .models import RuntimePlan

DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_SCHEMA = "detection_bus_monitor_multi_template_promotion_readiness_report_v0_1"
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_CONTRACT = "detection_bus_monitor_multi_template_promotion_readiness_gate_v0_1"
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_STAGE_CONTRACT = "detection_bus_monitor_multi_template_promotion_readiness_stage_v0_1"
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_JSON = "detection_bus_monitor_multi_template_promotion_readiness.json"
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_TXT = "detection_bus_monitor_multi_template_promotion_readiness.txt"

Builder = Callable[..., dict[str, Any]]
Checker = Callable[[dict[str, Any]], list[str]]


def _parity(value: Any) -> dict[str, Any]:
    item = value if isinstance(value, dict) else {}
    return {"matched": bool(item.get("matched", False)), "passed": int(item.get("passed", 0) or 0), "total": int(item.get("total", 0) or 0), "failed_fields": list(item.get("failed_fields", item.get("mismatches", [])) or [])}


def _counts(payload: dict[str, Any]) -> dict[str, int]:
    snap = payload.get("detection_bus_snapshot") if isinstance(payload.get("detection_bus_snapshot"), dict) else {}
    return {"event_count": int(snap.get("event_count", payload.get("detection_bus_event_count", 0)) or 0), "claimed_event_count": int(snap.get("claimed_event_count", 0) or 0), "acked_event_count": int(snap.get("acked_event_count", 0) or 0)}


def _identity(payload: dict[str, Any]) -> dict[str, Any]:
    return {"selected_template": str(payload.get("selected_template", "")), "selected_index": int(payload.get("selected_index", -1) if payload.get("selected_index") is not None else -1), "selection_mode": str(payload.get("selection_mode", "")), "candidate_count": int(payload.get("candidate_count", 0) or 0)}


def _stage(name: str, builder: Builder, checker: Checker, *, plan: RuntimePlan, root: Path, project_path: str | Path, project_name: str, out: Path) -> dict[str, Any]:
    payload = builder(plan=deepcopy(plan), project_root=root, project_path=project_path, project_name=project_name, output_dir=out)
    errors = checker(payload)
    summary: dict[str, Any] = {"contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_STAGE_CONTRACT, "stage": name, "schema_version": str(payload.get("schema_version", "")), "stage_contract": str(payload.get("contract", "")), "ok": bool(payload.get("ok", False)) and not errors, "check_errors": list(errors), "counts": _counts(payload), "identity": _identity(payload), "runtime_plan_schema_changed": bool(payload.get("runtime_plan_schema_changed", True)), "real_input": bool(payload.get("real_input", True))}
    if name == "publish":
        summary.update(parity=_parity(payload.get("dual_write_parity")), legacy_event_authoritative=bool(payload.get("legacy_event_authoritative", False)))
    elif name == "query_claim":
        summary.update(parity=_parity(payload.get("parity")), legacy_monitor_authoritative=bool(payload.get("legacy_monitor_authoritative", False)), detection_bus_ack_enabled=bool(payload.get("detection_bus_ack_enabled", True)))
    elif name == "ack":
        summary.update(parity=_parity(payload.get("parity")), legacy_monitor_authoritative=bool(payload.get("legacy_monitor_authoritative", False)), ack_after_legacy_accept_only=bool(payload.get("ack_after_legacy_accept_only", False)), selected_template_identity_gate_enabled=bool(payload.get("selected_template_identity_gate_enabled", False)))
    elif name == "projection":
        summary.update(parity=_parity(payload.get("projection_parity")), projection_read_only=bool(payload.get("projection_read_only", False)), projection_authoritative=bool(payload.get("projection_authoritative", True)))
    elif name == "shadow_route":
        summary.update(parity=_parity(payload.get("shadow_route_parity")), projection_parity=_parity(payload.get("projection_parity")), shadow_route_read_only=bool(payload.get("shadow_route_read_only", False)), shadow_route_authoritative=bool(payload.get("shadow_route_authoritative", True)), shadow_route_applied=bool(payload.get("shadow_route_applied", True)))
    else:
        summary.update(case_count=int(payload.get("case_count", 0) or 0), passed_case_count=int(payload.get("passed_case_count", 0) or 0), failed_case_count=int(payload.get("failed_case_count", 0) or 0), negative_reasons_observed=bool(payload.get("negative_reasons_observed", False)), multi_template_identity_preserved=bool(payload.get("multi_template_identity_preserved", False)), shadow_route_never_applied_all_cases=bool(payload.get("shadow_route_never_applied_all_cases", False)), legacy_monitor_authoritative=bool(payload.get("legacy_monitor_authoritative", False)))
    return summary


def _gate_checks(stages: dict[str, dict[str, Any]]) -> dict[str, bool]:
    p, q, a, r, s, m = (stages[k] for k in ("publish", "query_claim", "ack", "projection", "shadow_route", "safety_matrix"))
    ident = lambda st: st.get("identity", {}).get("selected_template") == "target_button" and st.get("identity", {}).get("selected_index") == 1 and st.get("identity", {}).get("selection_mode") == "priority_then_score" and st.get("identity", {}).get("candidate_count") == 3
    return {
        "publish_stage_ok": bool(p.get("ok")), "publish_parity_complete": p.get("parity", {}).get("passed") == 23 and p.get("parity", {}).get("total") == 23 and bool(p.get("parity", {}).get("matched")), "publish_identity_complete": ident(p),
        "query_claim_stage_ok": bool(q.get("ok")), "query_claim_parity_complete": q.get("parity", {}).get("passed") == 17 and q.get("parity", {}).get("total") == 17 and bool(q.get("parity", {}).get("matched")), "single_claim_without_ack_verified": q.get("counts", {}).get("claimed_event_count") == 1 and q.get("counts", {}).get("acked_event_count") == 0 and not bool(q.get("detection_bus_ack_enabled", True)), "query_identity_complete": ident(q),
        "ack_stage_ok": bool(a.get("ok")), "ack_parity_complete": a.get("parity", {}).get("passed") == 25 and a.get("parity", {}).get("total") == 25 and bool(a.get("parity", {}).get("matched")), "guarded_single_ack_verified": a.get("counts", {}).get("claimed_event_count") == 1 and a.get("counts", {}).get("acked_event_count") == 1 and bool(a.get("ack_after_legacy_accept_only", False)), "selected_template_identity_gate_verified": bool(a.get("selected_template_identity_gate_enabled", False)) and ident(a),
        "projection_stage_ok": bool(r.get("ok")), "projection_parity_complete": r.get("parity", {}).get("passed") == 28 and r.get("parity", {}).get("total") == 28 and bool(r.get("parity", {}).get("matched")), "projection_remains_read_only": bool(r.get("projection_read_only", False)) and not bool(r.get("projection_authoritative", True)), "projection_identity_complete": ident(r),
        "shadow_route_stage_ok": bool(s.get("ok")), "shadow_projection_parity_complete": s.get("projection_parity", {}).get("passed") == 28 and s.get("projection_parity", {}).get("total") == 28 and bool(s.get("projection_parity", {}).get("matched")), "shadow_route_parity_complete": s.get("parity", {}).get("passed") == 13 and s.get("parity", {}).get("total") == 13 and bool(s.get("parity", {}).get("matched")), "shadow_route_remains_unapplied": bool(s.get("shadow_route_read_only", False)) and not bool(s.get("shadow_route_authoritative", True)) and not bool(s.get("shadow_route_applied", True)), "shadow_identity_complete": ident(s),
        "safety_matrix_stage_ok": bool(m.get("ok")), "safety_matrix_complete": m.get("passed_case_count") == 6 and m.get("case_count") == 6 and m.get("failed_case_count") == 0, "negative_reasons_observable": bool(m.get("negative_reasons_observed", False)), "safety_identity_preserved": bool(m.get("multi_template_identity_preserved", False)), "shadow_never_applied_across_matrix": bool(m.get("shadow_route_never_applied_all_cases", False)),
        "legacy_authority_preserved": all(bool(stages[n].get("legacy_monitor_authoritative", False)) for n in ("query_claim", "ack", "safety_matrix")), "runtime_plan_schema_unchanged": all(not bool(x.get("runtime_plan_schema_changed", True)) for x in stages.values()), "real_input_disabled": all(not bool(x.get("real_input", True)) for x in stages.values()),
    }


def build_detection_bus_monitor_multi_template_promotion_readiness(*, plan: RuntimePlan, project_root: str | Path, project_path: str | Path = "", project_name: str = "", output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    root, out = Path(project_root).resolve(), Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    defs = (
        ("publish", build_detection_bus_watcher_multi_template_publish, check_detection_bus_watcher_multi_template_publish),
        ("query_claim", build_detection_bus_monitor_multi_template_query_claim, check_detection_bus_monitor_multi_template_query_claim),
        ("ack", build_detection_bus_monitor_multi_template_ack_legacy_accept, check_detection_bus_monitor_multi_template_ack_legacy_accept),
        ("projection", build_detection_bus_monitor_multi_template_result_projection, check_detection_bus_monitor_multi_template_result_projection),
        ("shadow_route", build_detection_bus_monitor_multi_template_shadow_route_decision, check_detection_bus_monitor_multi_template_shadow_route_decision),
        ("safety_matrix", build_detection_bus_monitor_multi_template_shadow_route_safety, check_detection_bus_monitor_multi_template_shadow_route_safety),
    )
    stages = {name: _stage(name, b, c, plan=plan, root=root, project_path=project_path, project_name=project_name, out=out) for name, b, c in defs}
    checks = _gate_checks(stages); failed = [k for k, v in checks.items() if not v]; ready = not failed and all(x.get("ok") for x in stages.values())
    errors = ([f"promotion readiness checks failed: {failed}"] if failed else []) + (["one or more lifecycle stages failed"] if not all(x.get("ok") for x in stages.values()) else [])
    return {"schema_version": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_SCHEMA, "contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_CONTRACT, "stage_contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_STAGE_CONTRACT, "ok": ready and not errors, "project_path": str(project_path or ""), "project_name": str(project_name or getattr(plan, "project_name", "")), "project_root": str(root), "stage_order": [x[0] for x in defs], "stage_count": 6, "passed_stage_count": sum(1 for x in stages.values() if x.get("ok")), "failed_stage_count": sum(1 for x in stages.values() if not x.get("ok")), "stages": stages, "gate_check_count": len(checks), "passed_gate_check_count": sum(1 for v in checks.values() if v), "failed_gate_check_count": len(failed), "gate_checks": checks, "failed_gate_checks": failed, "promotion_status": "READY_FOR_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE" if ready else "NOT_READY", "ready_for_controlled_promotion": ready, "ready_for_authoritative_cutover": False, "authoritative_cutover_status": "BLOCKED_BY_DESIGN", "authoritative_cutover_blockers": ["controlled multi-template route feature flag and rollback path are not implemented", "ActionTarget still consumes authoritative legacy watcher_result only", "color and multi-color Watcher producers are not migrated", "consumer coverage remains limited to monitor.poll_once", "Qt UI has no promotion control surface"], "selected_template": "target_button", "selected_index": 1, "candidate_count": 3, "multi_template_identity_preserved": all(_gate_checks(stages)[k] for k in ("publish_identity_complete", "query_identity_complete", "selected_template_identity_gate_verified", "projection_identity_complete", "shadow_identity_complete", "safety_identity_preserved")), "legacy_monitor_authoritative": True, "monitor_routes_from_detection_bus": False, "action_target_consumes_detection_bus": False, "shadow_route_applied": False, "runtime_integration_enabled": True, "runtime_plan_schema_changed": False, "real_input": False, "next_slice": "V4.31.7 DetectionBus Monitor Multi-template Controlled Route Feature Flag Prototype", "errors": errors, "boundary": ["This gate authorizes only a default-off test-only multi-template controlled route feature flag prototype.", "It does not authorize authoritative cutover or ActionTarget DetectionBus consumption.", "The legacy Monitor remains authoritative.", "No RuntimePlan schema change and no real input dispatch."]}


def check_detection_bus_monitor_multi_template_promotion_readiness(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_SCHEMA: errors.append("schema mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_CONTRACT: errors.append("contract mismatch")
    if int(payload.get("stage_count", 0)) != 6 or int(payload.get("passed_stage_count", 0)) != 6 or int(payload.get("failed_stage_count", 0)) != 0: errors.append("all 6 stages must pass")
    expected = 28
    if int(payload.get("gate_check_count", 0)) != expected or int(payload.get("passed_gate_check_count", 0)) != expected or int(payload.get("failed_gate_check_count", 0)) != 0: errors.append(f"all {expected} gate checks must pass")
    if payload.get("failed_gate_checks"): errors.append("failed gate checks must be empty")
    if not bool(payload.get("ready_for_controlled_promotion", False)): errors.append("controlled promotion readiness must pass")
    if payload.get("promotion_status") != "READY_FOR_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE": errors.append("promotion status mismatch")
    if bool(payload.get("ready_for_authoritative_cutover", True)) or payload.get("authoritative_cutover_status") != "BLOCKED_BY_DESIGN": errors.append("authoritative cutover must remain blocked")
    if not bool(payload.get("multi_template_identity_preserved", False)): errors.append("multi-template identity must be preserved")
    if not bool(payload.get("legacy_monitor_authoritative", False)) or bool(payload.get("monitor_routes_from_detection_bus", True)) or bool(payload.get("action_target_consumes_detection_bus", True)) or bool(payload.get("shadow_route_applied", True)): errors.append("legacy authority boundary mismatch")
    if bool(payload.get("runtime_plan_schema_changed", True)) or bool(payload.get("real_input", True)): errors.append("schema/input boundary mismatch")
    for name, stage in (payload.get("stages") or {}).items():
        if not isinstance(stage, dict) or stage.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_STAGE_CONTRACT or not bool(stage.get("ok", False)): errors.append(f"stage failed: {name}")
    errors.extend(str(x) for x in payload.get("errors", []) if str(x))
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_multi_template_promotion_readiness(payload: dict[str, Any]) -> str:
    lines = ["DetectionBus Monitor Multi-template Promotion Readiness Gate v0.1", "===============================================================", f"Schema: {payload.get('schema_version')}", f"Contract: {payload.get('contract')}", f"OK: {payload.get('ok')}", f"Stages: {payload.get('passed_stage_count')}/{payload.get('stage_count')}", f"Gate checks: {payload.get('passed_gate_check_count')}/{payload.get('gate_check_count')}", f"Promotion status: {payload.get('promotion_status')}", f"Identity preserved: {payload.get('multi_template_identity_preserved')}", f"Selected: {payload.get('selected_template')} index={payload.get('selected_index')} candidates={payload.get('candidate_count')}", f"Ready for authoritative cutover: {payload.get('ready_for_authoritative_cutover')}", f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}", f"Real input: {payload.get('real_input')}", "", "Lifecycle stages:"]
    for name in payload.get("stage_order", []):
        st = (payload.get("stages") or {}).get(name, {}); par = st.get("parity") if isinstance(st.get("parity"), dict) else {}; extra = f" parity={par.get('passed')}/{par.get('total')}" if par else ""
        if name == "safety_matrix": extra = f" cases={st.get('passed_case_count')}/{st.get('case_count')}"
        lines.append(f"  - {name}: ok={st.get('ok')}{extra}")
    lines += ["", "Authoritative cutover blockers:"] + [f"  - {x}" for x in payload.get("authoritative_cutover_blockers", [])]
    if payload.get("errors"): lines += ["", "Errors:"] + [f"  - {x}" for x in payload.get("errors", [])]
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_multi_template_promotion_readiness(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    jp, tp = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_JSON, out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROMOTION_READINESS_TXT
    jp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"); tp.write_text(render_detection_bus_monitor_multi_template_promotion_readiness(payload), encoding="utf-8")
    return jp, tp
