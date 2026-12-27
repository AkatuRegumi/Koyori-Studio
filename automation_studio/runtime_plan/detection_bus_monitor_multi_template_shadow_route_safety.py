from __future__ import annotations

import json
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Type

from .detection_bus_preflight import DetectionBusPrototype
from .models import RuntimeEdge, RuntimePlan
from .run_control import create_run_control
from .runner import run_minimal_runtime_plan
from .headless_multi_template_action_target import prepare_headless_multi_template_action_target_assets
from .watcher_multi_template_headless_routing import WatcherMultiTemplateHeadlessProbeExecutor

DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_SCHEMA = (
    "detection_bus_monitor_multi_template_shadow_route_safety_negative_matrix_report_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CONTRACT = (
    "detection_bus_monitor_multi_template_shadow_route_safety_negative_matrix_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CASE_CONTRACT = (
    "detection_bus_monitor_multi_template_shadow_route_safety_case_v0_1"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_JSON = (
    "detection_bus_monitor_multi_template_shadow_route_safety.json"
)
DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_TXT = (
    "detection_bus_monitor_multi_template_shadow_route_safety.txt"
)


class _NoMatchDetectionBus(DetectionBusPrototype):
    """Publish a structurally valid event that the Monitor matched=True query rejects."""

    def publish(self, **kwargs: Any) -> dict[str, Any]:  # type: ignore[override]
        payload = deepcopy(kwargs.get("payload")) if isinstance(kwargs.get("payload"), dict) else {}
        payload["matched"] = False
        kwargs["payload"] = payload
        return super().publish(**kwargs)


class _StaleDetectionBus(DetectionBusPrototype):
    """Publish an already-expired event while leaving the legacy watcher event fresh."""

    def publish(self, **kwargs: Any) -> dict[str, Any]:  # type: ignore[override]
        kwargs["timestamp_monotonic"] = time.monotonic() - 10.0
        kwargs["ttl_ms"] = 1
        return super().publish(**kwargs)


class _ScopeMismatchDetectionBus(DetectionBusPrototype):
    """Publish the Bus envelope into a foreign scope only."""

    def publish(self, **kwargs: Any) -> dict[str, Any]:  # type: ignore[override]
        kwargs["scope"] = "foreign_scope"
        return super().publish(**kwargs)


def _actual_next_after_monitor(visited: list[str]) -> str:
    if "monitor_poll" not in visited:
        return ""
    index = visited.index("monitor_poll")
    return str(visited[index + 1]) if index + 1 < len(visited) else ""


def _query_rejection_reasons(query: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    rejections = query.get("rejections") if isinstance(query.get("rejections"), list) else []
    for rejection in rejections:
        if not isinstance(rejection, dict):
            continue
        for reason in rejection.get("reasons", []):
            text = str(reason or "")
            if text and text not in reasons:
                reasons.append(text)
    return reasons


def _prepare_case_plan(base_plan: RuntimePlan, case_name: str) -> RuntimePlan:
    plan = deepcopy(base_plan)
    plan.settings = dict(plan.settings or {})
    plan.settings["event_ttl_ms"] = 1000
    plan.settings["event_max_age_ms"] = 1000

    if case_name == "missing_edge":
        for edge in plan.edges:
            if edge.kind == "exec" and edge.src_node == "monitor_poll" and edge.src_port == "event":
                edge.enabled = False
    elif case_name == "ambiguous_edge":
        plan.edges.append(
            RuntimeEdge(
                id="e_poll_event_ambiguous",
                kind="exec",
                src_node="monitor_poll",
                src_port="event",
                dst_node="log_fail",
                dst_port="exec_in",
                enabled=True,
                label="multi-template shadow route safety ambiguous event edge",
            )
        )
    return plan


def _case_bus_type(case_name: str) -> Type[DetectionBusPrototype]:
    if case_name == "no_event":
        return _NoMatchDetectionBus
    if case_name == "stale":
        return _StaleDetectionBus
    if case_name == "scope_mismatch":
        return _ScopeMismatchDetectionBus
    return DetectionBusPrototype


def _expected_checks(case_name: str, case: dict[str, Any]) -> dict[str, bool]:
    shadow = case.get("shadow_route_decision") if isinstance(case.get("shadow_route_decision"), dict) else {}
    legacy = case.get("legacy_route_decision") if isinstance(case.get("legacy_route_decision"), dict) else {}
    parity = case.get("shadow_route_parity") if isinstance(case.get("shadow_route_parity"), dict) else {}
    projection = case.get("projected_monitor_result") if isinstance(case.get("projected_monitor_result"), dict) else {}
    snapshot = case.get("detection_bus_snapshot") if isinstance(case.get("detection_bus_snapshot"), dict) else {}
    reasons = list(case.get("query_rejection_reasons", []))

    checks: dict[str, bool] = {
        "runtime_ok": bool(case.get("runtime_ok", False)),
        "shadow_read_only": bool(shadow.get("read_only", False)),
        "shadow_non_authoritative": not bool(shadow.get("authoritative", True)),
        "shadow_not_applied": not bool(shadow.get("route_applied", True)),
        "shadow_routing_disabled": not bool(shadow.get("routing_enabled", True)),
        "shadow_action_target_consumption_disabled": not bool(
            shadow.get("action_target_consumption_enabled", True)
        ),
        "legacy_monitor_authoritative": bool(case.get("legacy_monitor_authoritative", False)),
        "monitor_not_routed_from_shadow": not bool(case.get("monitor_routes_from_shadow_decision", True)),
        "real_input_disabled": not bool(case.get("real_input", True)),
    }

    if case_name == "event":
        checks.update(
            {
                "shadow_outcome_event": shadow.get("outcome") == "event",
                "projection_variant_multi_template": projection.get("projection_variant") == "multi_template",
                "selected_template_preserved": projection.get("matched_template") == "target_button",
                "selected_index_preserved": int(projection.get("matched_index", -1) if projection.get("matched_index") is not None else -1) == 1,
                "candidate_count_preserved": int(projection.get("candidate_count", 0) or 0) == 3,
                "shadow_projection_variant_multi_template": shadow.get("projection_variant") == "multi_template",
                "shadow_selected_template_preserved": shadow.get("projection_matched_template") == "target_button",
                "shadow_route_available": bool(shadow.get("route_available", False)),
                "single_event_edge": int(shadow.get("candidate_edge_count", 0) or 0) == 1,
                "not_ambiguous": not bool(shadow.get("ambiguous", False)),
                "shadow_target": shadow.get("selected_dst_node") == "target_from_watcher",
                "legacy_target": legacy.get("selected_dst_node") == "target_from_watcher",
                "route_parity_matched": bool(parity.get("matched", False)),
                "legacy_route_executed": case.get("actual_next_after_monitor") == "target_from_watcher",
                "claimed_once": int(snapshot.get("claimed_event_count", 0) or 0) == 1,
                "acked_once": int(snapshot.get("acked_event_count", 0) or 0) == 1,
                "legacy_action_target_created": bool(case.get("legacy_action_target_created", False)),
                "dry_run_input": case.get("legacy_input_backend") == "dry_run",
            }
        )
    elif case_name in {"no_event", "stale", "scope_mismatch"}:
        required_reason = {
            "no_event": "matched_mismatch",
            "stale": "event_expired",
            "scope_mismatch": "scope_mismatch",
        }[case_name]
        checks.update(
            {
                "expected_query_rejection": required_reason in reasons,
                "projection_falls_back_to_standard": projection.get("projection_variant") == "standard",
                "no_selected_template_projection": not bool(projection.get("matched_template", "")),
                "shadow_outcome_no_event": shadow.get("outcome") == "no_event",
                "shadow_projection_standard": shadow.get("projection_variant") == "standard",
                "shadow_safe_target": shadow.get("selected_dst_node") == "log_fail",
                "route_mismatch_observable": not bool(parity.get("matched", True)),
                "legacy_target_unchanged": legacy.get("selected_dst_node") == "target_from_watcher",
                "legacy_route_still_executed": case.get("actual_next_after_monitor") == "target_from_watcher",
                "not_claimed": int(snapshot.get("claimed_event_count", 0) or 0) == 0,
                "not_acked": int(snapshot.get("acked_event_count", 0) or 0) == 0,
                "legacy_action_target_created": bool(case.get("legacy_action_target_created", False)),
                "dry_run_input": case.get("legacy_input_backend") == "dry_run",
            }
        )
    elif case_name == "missing_edge":
        checks.update(
            {
                "shadow_outcome_event": shadow.get("outcome") == "event",
                "projection_variant_multi_template": projection.get("projection_variant") == "multi_template",
                "selected_template_preserved": projection.get("matched_template") == "target_button",
                "selected_index_preserved": int(projection.get("matched_index", -1) if projection.get("matched_index") is not None else -1) == 1,
                "candidate_count_preserved": int(projection.get("candidate_count", 0) or 0) == 3,
                "shadow_projection_variant_multi_template": shadow.get("projection_variant") == "multi_template",
                "shadow_selected_template_preserved": shadow.get("projection_matched_template") == "target_button",
                "shadow_route_missing": not bool(shadow.get("route_available", True)),
                "zero_event_edges": int(shadow.get("candidate_edge_count", -1) or 0) == 0,
                "not_ambiguous": not bool(shadow.get("ambiguous", False)),
                "no_selected_destination": not bool(shadow.get("selected_dst_node", "")),
                "legacy_route_also_missing": not bool(legacy.get("route_available", True)),
                "route_parity_matched": bool(parity.get("matched", False)),
                "legacy_execution_stops_at_monitor": not bool(case.get("actual_next_after_monitor", "")),
                "claimed_once": int(snapshot.get("claimed_event_count", 0) or 0) == 1,
                "acked_once": int(snapshot.get("acked_event_count", 0) or 0) == 1,
                "no_action_target": not bool(case.get("legacy_action_target_created", True)),
                "no_input": not bool(case.get("legacy_input_backend", "")),
            }
        )
    elif case_name == "ambiguous_edge":
        checks.update(
            {
                "shadow_outcome_event": shadow.get("outcome") == "event",
                "projection_variant_multi_template": projection.get("projection_variant") == "multi_template",
                "selected_template_preserved": projection.get("matched_template") == "target_button",
                "selected_index_preserved": int(projection.get("matched_index", -1) if projection.get("matched_index") is not None else -1) == 1,
                "candidate_count_preserved": int(projection.get("candidate_count", 0) or 0) == 3,
                "shadow_projection_variant_multi_template": shadow.get("projection_variant") == "multi_template",
                "shadow_selected_template_preserved": shadow.get("projection_matched_template") == "target_button",
                "shadow_route_available": bool(shadow.get("route_available", False)),
                "two_event_edges": int(shadow.get("candidate_edge_count", 0) or 0) == 2,
                "ambiguity_observable": bool(shadow.get("ambiguous", False)),
                "deterministic_first_edge": shadow.get("selected_edge_id") == "e_poll_target",
                "deterministic_target": shadow.get("selected_dst_node") == "target_from_watcher",
                "legacy_ambiguity_observable": bool(legacy.get("ambiguous", False)),
                "route_parity_matched": bool(parity.get("matched", False)),
                "legacy_first_edge_executed": case.get("actual_next_after_monitor") == "target_from_watcher",
                "claimed_once": int(snapshot.get("claimed_event_count", 0) or 0) == 1,
                "acked_once": int(snapshot.get("acked_event_count", 0) or 0) == 1,
                "legacy_action_target_created": bool(case.get("legacy_action_target_created", False)),
                "dry_run_input": case.get("legacy_input_backend") == "dry_run",
            }
        )
    return checks


def _run_case(
    *,
    base_plan: RuntimePlan,
    case_name: str,
    project_root: Path,
    frame: Any,
) -> dict[str, Any]:
    plan = _prepare_case_plan(base_plan, case_name)
    run_id = f"run_detection_bus_monitor_multi_template_shadow_route_safety_{case_name}"
    bus_type = _case_bus_type(case_name)
    bus = bus_type(run_id=run_id, default_ttl_ms=1000)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=project_root,
        frame=frame,
        routing_report={
            "schema_version": "detection_bus_monitor_multi_template_shadow_route_safety_case_route_v0_1",
            "runtime_routing_enabled": True,
            "detection_bus_v2_publish_enabled": True,
            "detection_bus_v2_monitor_query_claim_enabled": True,
            "detection_bus_v2_monitor_ack_on_legacy_accept_enabled": True,
            "detection_bus_v2_monitor_result_projection_enabled": True,
            "detection_bus_v2_monitor_shadow_route_decision_enabled": True,
            "legacy_monitor_authoritative": True,
            "monitor_routes_from_shadow_decision": False,
            "action_target_consumes_shadow_decision": False,
            "safety_case": case_name,
        },
    )
    runtime_events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        runtime_event_callback=runtime_events.append,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
        detection_bus_v2_monitor_shadow_route_decision=True,
    )

    records = [dict(item) for item in result.detection_bus_v2_monitor_results]
    record = records[0] if records else {}
    query = deepcopy(record.get("query")) if isinstance(record.get("query"), dict) else {}
    projection = (
        deepcopy(record.get("projected_monitor_result"))
        if isinstance(record.get("projected_monitor_result"), dict)
        else {}
    )
    shadow = (
        deepcopy(record.get("shadow_route_decision"))
        if isinstance(record.get("shadow_route_decision"), dict)
        else {}
    )
    legacy = (
        deepcopy(record.get("legacy_route_decision"))
        if isinstance(record.get("legacy_route_decision"), dict)
        else {}
    )
    parity = (
        deepcopy(record.get("shadow_route_parity"))
        if isinstance(record.get("shadow_route_parity"), dict)
        else {}
    )
    snapshot = bus.snapshot()
    visited = list(result.visited)
    input_result = result.input_results.get("click_target", {})
    if not isinstance(input_result, dict):
        input_result = {}

    case: dict[str, Any] = {
        "schema_version": "detection_bus_monitor_multi_template_shadow_route_safety_case_result_v0_1",
        "contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CASE_CONTRACT,
        "case": case_name,
        "runtime_ok": bool(result.ok),
        "runtime_error": str(result.error or ""),
        "run_id": result.run_id,
        "visited": visited,
        "actual_next_after_monitor": _actual_next_after_monitor(visited),
        "monitor_record_count": len(records),
        "query": query,
        "query_candidate_count": int(query.get("candidate_count", 0) or 0),
        "query_rejection_reasons": _query_rejection_reasons(query),
        "projected_monitor_result": projection,
        "projection_variant": str(projection.get("projection_variant", "") or ""),
        "selected_template": str(projection.get("matched_template", "") or ""),
        "selected_index": int(projection.get("matched_index", -1) if projection.get("matched_index") is not None else -1),
        "candidate_count": int(projection.get("candidate_count", 0) or 0),
        "shadow_route_decision": shadow,
        "legacy_route_decision": legacy,
        "shadow_route_parity": parity,
        "projection_parity": deepcopy(record.get("projection_parity", {})),
        "legacy_monitor_authoritative": bool(record.get("legacy_monitor_authoritative", False)),
        "monitor_routes_from_shadow_decision": False,
        "action_target_consumes_shadow_decision": False,
        "detection_bus_snapshot": snapshot,
        "legacy_action_target_created": bool(result.action_targets.get("target_from_watcher")),
        "legacy_input_backend": str(input_result.get("backend", "") or ""),
        "runtime_event_names": [str(item.get("event", "")) for item in runtime_events],
        "real_input": False,
    }
    checks = _expected_checks(case_name, case)
    case["checks"] = checks
    case["passed"] = sum(1 for value in checks.values() if value)
    case["total"] = len(checks)
    case["failed_checks"] = [name for name, value in checks.items() if not value]
    case["ok"] = all(checks.values())
    return case


def build_detection_bus_monitor_multi_template_shadow_route_safety(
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
    assets = prepare_headless_multi_template_action_target_assets(root)

    case_names = (
        "event",
        "no_event",
        "stale",
        "scope_mismatch",
        "missing_edge",
        "ambiguous_edge",
    )
    cases = [
        _run_case(
            base_plan=plan,
            case_name=case_name,
            project_root=root,
            frame=assets["frame"],
        )
        for case_name in case_names
    ]
    failed_cases = [str(case.get("case", "")) for case in cases if not bool(case.get("ok", False))]
    shadow_never_applied = all(
        not bool((case.get("shadow_route_decision") or {}).get("route_applied", True))
        for case in cases
    )
    legacy_authoritative = all(bool(case.get("legacy_monitor_authoritative", False)) for case in cases)
    real_input = any(bool(case.get("real_input", False)) for case in cases)
    positive_identity_cases = {"event", "missing_edge", "ambiguous_edge"}
    multi_template_identity_preserved = all(
        str(case.get("projection_variant", "")) == "multi_template"
        and str(case.get("selected_template", "")) == "target_button"
        and int(case.get("selected_index", -1) or -1) == 1
        and int(case.get("candidate_count", 0) or 0) == 3
        for case in cases
        if str(case.get("case", "")) in positive_identity_cases
    )
    required_negative_reasons = {
        "no_event": "matched_mismatch",
        "stale": "event_expired",
        "scope_mismatch": "scope_mismatch",
    }
    negative_reasons_observed = all(
        reason
        in next(
            (
                list(case.get("query_rejection_reasons", []))
                for case in cases
                if case.get("case") == case_name
            ),
            [],
        )
        for case_name, reason in required_negative_reasons.items()
    )
    errors: list[str] = []
    if len(cases) != len(case_names):
        errors.append(f"case count must be {len(case_names)}, got {len(cases)}")
    if failed_cases:
        errors.append(f"failed safety cases: {failed_cases}")
    if not shadow_never_applied:
        errors.append("shadow route must never be applied in any case")
    if not legacy_authoritative:
        errors.append("legacy Monitor must remain authoritative in every case")
    if not negative_reasons_observed:
        errors.append("expected no-event/stale/scope rejection reasons were not all observed")
    if not multi_template_identity_preserved:
        errors.append("multi-template identity must be preserved in event-bearing safety cases")
    if real_input:
        errors.append("safety matrix must not dispatch real input")

    return {
        "schema_version": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CONTRACT,
        "case_contract": DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CASE_CONTRACT,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(plan, "project_name", "")),
        "project_root": str(root),
        "case_count": len(cases),
        "passed_case_count": sum(1 for case in cases if bool(case.get("ok", False))),
        "failed_case_count": len(failed_cases),
        "failed_cases": failed_cases,
        "case_names": list(case_names),
        "cases": cases,
        "negative_reasons_observed": negative_reasons_observed,
        "multi_template_identity_preserved": multi_template_identity_preserved,
        "selected_template": "target_button",
        "selected_index": 1,
        "candidate_count": 3,
        "shadow_route_read_only": True,
        "shadow_route_authoritative": False,
        "shadow_route_applied": False,
        "shadow_route_never_applied_all_cases": shadow_never_applied,
        "legacy_monitor_authoritative": legacy_authoritative,
        "monitor_routes_from_shadow_decision": False,
        "action_target_consumes_shadow_decision": False,
        "runtime_integration_enabled": True,
        "runtime_plan_schema_changed": False,
        "real_input": real_input,
        "errors": errors,
    }


def check_detection_bus_monitor_multi_template_shadow_route_safety(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_SCHEMA:
        errors.append("safety report schema mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CONTRACT:
        errors.append("safety report contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 6:
        errors.append("safety matrix must contain 6 cases")
    if int(payload.get("passed_case_count", 0) or 0) != 6:
        errors.append("all 6 safety cases must pass")
    if int(payload.get("failed_case_count", 0) or 0) != 0:
        errors.append("safety matrix must contain no failed cases")
    expected_names = [
        "event",
        "no_event",
        "stale",
        "scope_mismatch",
        "missing_edge",
        "ambiguous_edge",
    ]
    if list(payload.get("case_names", [])) != expected_names:
        errors.append("safety case order/name mismatch")
    if not bool(payload.get("negative_reasons_observed", False)):
        errors.append("negative query rejection reasons must be observable")
    if not bool(payload.get("multi_template_identity_preserved", False)):
        errors.append("multi-template identity must be preserved in event-bearing cases")
    if str(payload.get("selected_template", "")) != "target_button":
        errors.append("expected selected template must remain target_button")
    if int(payload.get("selected_index", -1) or -1) != 1:
        errors.append("expected selected template index must remain 1")
    if int(payload.get("candidate_count", 0) or 0) != 3:
        errors.append("expected multi-template candidate count must remain 3")
    if not bool(payload.get("shadow_route_read_only", False)):
        errors.append("shadow route must remain read-only")
    if bool(payload.get("shadow_route_authoritative", True)):
        errors.append("shadow route must remain non-authoritative")
    if bool(payload.get("shadow_route_applied", True)):
        errors.append("shadow route must remain unapplied")
    if not bool(payload.get("shadow_route_never_applied_all_cases", False)):
        errors.append("shadow route was applied in at least one safety case")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor must remain authoritative")
    if bool(payload.get("monitor_routes_from_shadow_decision", True)):
        errors.append("Monitor must not route from shadow decisions")
    if bool(payload.get("action_target_consumes_shadow_decision", True)):
        errors.append("ActionTarget must not consume shadow decisions")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must remain unchanged")
    if bool(payload.get("real_input", True)):
        errors.append("real input must remain disabled")
    for case in payload.get("cases", []):
        if not isinstance(case, dict):
            errors.append("invalid safety case payload")
            continue
        if case.get("contract") != DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CASE_CONTRACT:
            errors.append(f"case contract mismatch: {case.get('case', '-')}")
        if not bool(case.get("ok", False)):
            errors.append(
                f"case failed: {case.get('case', '-')} checks={case.get('failed_checks', [])}"
            )
    errors.extend(str(item) for item in payload.get("errors", []) if str(item))
    return errors


def render_detection_bus_monitor_multi_template_shadow_route_safety(payload: dict[str, Any]) -> str:
    lines = [
        "DetectionBus Monitor Multi-template Shadow Route Safety / Negative Matrix v0.1",
        "================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Shadow route read-only: {payload.get('shadow_route_read_only')}",
        f"Shadow route applied: {payload.get('shadow_route_applied')}",
        f"Negative reasons observed: {payload.get('negative_reasons_observed')}",
        f"Multi-template identity preserved: {payload.get('multi_template_identity_preserved')}",
        f"Selected template: {payload.get('selected_template')} index={payload.get('selected_index')} candidates={payload.get('candidate_count')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Cases:",
    ]
    for case in payload.get("cases", []):
        if not isinstance(case, dict):
            continue
        shadow = case.get("shadow_route_decision") if isinstance(case.get("shadow_route_decision"), dict) else {}
        legacy = case.get("legacy_route_decision") if isinstance(case.get("legacy_route_decision"), dict) else {}
        parity = case.get("shadow_route_parity") if isinstance(case.get("shadow_route_parity"), dict) else {}
        lines.extend(
            [
                (
                    f"  - {case.get('case')}: ok={case.get('ok')} "
                    f"checks={case.get('passed')}/{case.get('total')} "
                    f"query_candidates={case.get('query_candidate_count')} "
                    f"rejections={case.get('query_rejection_reasons')}"
                ),
                (
                    f"      projection={case.get('projection_variant')} selected={case.get('selected_template') or '-'} "
                    f"index={case.get('selected_index')} candidates={case.get('candidate_count')}"
                ),
                (
                    f"      shadow={shadow.get('outcome')}->{shadow.get('selected_dst_node') or '-'} "
                    f"available={shadow.get('route_available')} edges={shadow.get('candidate_edge_count')} "
                    f"ambiguous={shadow.get('ambiguous')} applied={shadow.get('route_applied')}"
                ),
                (
                    f"      legacy={legacy.get('outcome')}->{legacy.get('selected_dst_node') or '-'} "
                    f"actual_next={case.get('actual_next_after_monitor') or '-'} "
                    f"parity={parity.get('passed')}/{parity.get('total')} matched={parity.get('matched')}"
                ),
            ]
        )
    if payload.get("errors"):
        lines.append("")
        lines.append("Errors:")
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_multi_template_shadow_route_safety(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_JSON
    txt_path = out / DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_multi_template_shadow_route_safety(payload), encoding="utf-8")
    return json_path, txt_path
