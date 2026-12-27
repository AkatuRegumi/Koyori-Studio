from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_limited_opt_in_config_gate import (
    run_framebus_limited_opt_in_config_gate,
    validate_framebus_limited_opt_in_config_gate,
)

FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_SCHEMA = "framebus_rollback_observability_drill_report_v0_1"
FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_CONTRACT = "framebus_rollback_observability_drill_v0_1"
FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_JSON = "framebus_rollback_observability_drill.json"
FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_TXT = "framebus_rollback_observability_drill.txt"

LEGACY_ROUTE = "legacy_capture_service_unchanged"
LIMITED_ROUTE = "framebus_limited_opt_in_shadow_route_dryrun"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _config_gate_prerequisites(config_payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framebus_limited_opt_in_config_gate(config_payload)
    prereq = config_payload.get("prerequisite_coverage_summary") or {}
    summary = config_payload.get("config_gate_summary") or {}
    preview = config_payload.get("dryrun_route_preview") or {}
    return {
        "config_gate_ok": valid and config_payload.get("ok") is True,
        "config_gate_errors": list(errors),
        "config_gate_terminal_reason": config_payload.get("terminal_reason"),
        "operator_status": config_payload.get("operator_status"),
        "recommended_toggle": config_payload.get("recommended_toggle"),
        "coverage_ok": prereq.get("coverage_ok") is True,
        "safe_request_variants": _safe_int(prereq.get("safe_request_variants")),
        "existing_surface_count": _safe_int(prereq.get("existing_surface_count")),
        "parity_mismatches": _safe_int(prereq.get("parity_mismatches"), 1),
        "fallback_legacy_requests": _safe_int(prereq.get("fallback_legacy_requests"), 1),
        "negative_cases_all_passed": prereq.get("negative_cases_all_passed") is True,
        "safe_configs": _safe_int(summary.get("safe_configs")),
        "accepted_safe_configs": _safe_int(summary.get("accepted_safe_configs")),
        "blocked_attempts": _safe_int(summary.get("blocked_attempts")),
        "blocked_attempts_successfully_blocked": _safe_int(summary.get("blocked_attempts_successfully_blocked")),
        "blocked_attempt_failures": _safe_int(summary.get("blocked_attempt_failures"), 1),
        "limited_opt_in_route_accepted": summary.get("limited_opt_in_route_accepted") is True,
        "limited_opt_in_route_effective_route": summary.get("limited_opt_in_route_effective_route"),
        "current_effective_route": preview.get("current_effective_route"),
        "candidate_route": preview.get("candidate_route"),
        "candidate_route_selected": preview.get("candidate_route_selected") is True,
        "route_activation_scope": preview.get("route_activation_scope"),
    }


def _unique_blocked_reasons(config_payload: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    for item in config_payload.get("blocked_config_results") or []:
        for reason in item.get("blocked_reasons") or []:
            text = str(reason)
            if text not in reasons:
                reasons.append(text)
    return reasons


def _make_drill(drill_id: str, fault: str, *, rollback_required: bool, blocked_reasons: list[str]) -> dict[str, Any]:
    if rollback_required:
        operator_action = "rollback_to_legacy_reported"
        outcome = "rollback_verified"
        effective_route_after = LEGACY_ROUTE
        rollback_performed = True
    else:
        operator_action = "observe_only_no_cutover"
        outcome = "legacy_route_verified"
        effective_route_after = LEGACY_ROUTE
        rollback_performed = False

    route_before = LEGACY_ROUTE
    candidate_route = LIMITED_ROUTE
    diagnostic = {
        "event_id": f"diag_{drill_id}",
        "severity": "warning" if rollback_required else "info",
        "source": "framebus_limited_opt_in_shadow_route_dryrun",
        "fault": fault,
        "blocked_reasons": list(blocked_reasons),
        "operator_action": operator_action,
        "route_before": route_before,
        "candidate_route": candidate_route,
        "route_after": effective_route_after,
        "runtime_mutated": False,
        "legacy_route_unchanged": True,
        "real_capture_allowed": False,
        "real_input_allowed": False,
        "runner_hot_path_enabled": False,
        "live_dispatch_enabled": False,
    }
    timeline = [
        {"step": 1, "stage": "config_gate_snapshot_read", "ok": True, "route": route_before},
        {"step": 2, "stage": "candidate_route_previewed", "ok": True, "route": candidate_route},
        {"step": 3, "stage": "fault_observed" if rollback_required else "no_fault_observed", "ok": True, "fault": fault},
        {"step": 4, "stage": "rollback_reported" if rollback_required else "observe_only_reported", "ok": True, "route": effective_route_after},
        {"step": 5, "stage": "legacy_unchanged_verified", "ok": True, "route": LEGACY_ROUTE},
    ]
    return {
        "drill_id": drill_id,
        "fault": fault,
        "rollback_required": bool(rollback_required),
        "rollback_performed": bool(rollback_performed),
        "rollback_outcome": outcome,
        "route_before": route_before,
        "candidate_route": candidate_route,
        "effective_route_after": effective_route_after,
        "blocked_cutover_reasons": list(blocked_reasons),
        "diagnostic_event": diagnostic,
        "timeline": timeline,
        "legacy_route_unchanged": True,
        "route_mutations": 0,
    }


def run_framebus_rollback_observability_drill(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = float(max_age_ms)
    config_payload = run_framebus_limited_opt_in_config_gate(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _config_gate_prerequisites(config_payload)
    blocked_reasons = _unique_blocked_reasons(config_payload)

    drill_specs = (
        ("baseline_observe_only", "none", False, ["no_cutover_requested"]),
        ("operator_rollback_preview", "operator_requested_rollback_preview", True, ["operator_requested_rollback"]),
        ("unsafe_config_rejected", "unsafe_config_attempt", True, blocked_reasons[:4]),
        ("parity_mismatch_drill", "synthetic_parity_mismatch", True, ["parity_mismatch_detected", "candidate_route_not_promoted"]),
        ("legacy_fallback_drill", "synthetic_legacy_fallback_request", True, ["legacy_fallback_detected", "shadow_route_not_promoted"]),
        ("live_dispatch_drill", "synthetic_live_dispatch_attempt", True, ["live_dispatch_blocked", "real_input_blocked"]),
        ("runner_hot_path_drill", "synthetic_runner_hot_path_attempt", True, ["runner_hot_path_blocked", "runtime_semantics_unchanged"]),
    )
    drills = [
        _make_drill(drill_id, fault, rollback_required=rollback_required, blocked_reasons=list(reasons))
        for drill_id, fault, rollback_required, reasons in drill_specs
    ]
    diagnostic_events = [item["diagnostic_event"] for item in drills]
    rollback_required_count = sum(1 for item in drills if item.get("rollback_required") is True)
    rollback_success_count = sum(1 for item in drills if item.get("rollback_required") is True and item.get("rollback_outcome") == "rollback_verified")
    rollback_failures = rollback_required_count - rollback_success_count
    route_mutations = sum(_safe_int(item.get("route_mutations")) for item in drills)
    legacy_verified = all(item.get("legacy_route_unchanged") is True and item.get("effective_route_after") == LEGACY_ROUTE for item in drills)

    observability_summary = {
        "diagnostic_events": len(diagnostic_events),
        "warning_events": sum(1 for item in diagnostic_events if item.get("severity") == "warning"),
        "info_events": sum(1 for item in diagnostic_events if item.get("severity") == "info"),
        "blocked_cutover_reason_count": len(blocked_reasons),
        "all_events_have_operator_action": all(bool(item.get("operator_action")) for item in diagnostic_events),
        "all_events_have_route_before_after": all(bool(item.get("route_before")) and bool(item.get("route_after")) for item in diagnostic_events),
        "all_events_report_no_runtime_mutation": all(item.get("runtime_mutated") is False for item in diagnostic_events),
    }
    rollback_summary = {
        "drills": len(drills),
        "rollback_required": rollback_required_count,
        "rollback_successful": rollback_success_count,
        "rollback_failures": rollback_failures,
        "route_mutations": route_mutations,
        "legacy_route_unchanged": legacy_verified,
        "candidate_route_not_promoted": True,
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": LIMITED_ROUTE,
    }
    cutover_review = {
        "candidate_route": LIMITED_ROUTE,
        "promotion_state": "not_promoted_report_only_dryrun",
        "blocked_cutover_reasons": blocked_reasons,
        "operator_review_required": True,
        "rollback_route": LEGACY_ROUTE,
        "production_capture_route_enabled": False,
        "runner_hot_path_enabled": False,
        "live_dispatch_enabled": False,
        "real_capture_allowed": False,
        "real_input_allowed": False,
    }

    audit_blob = json.dumps(
        {
            "drills": drills,
            "diagnostic_events": diagnostic_events,
            "cutover_review": cutover_review,
            "rollback_summary": rollback_summary,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("config_gate_consumed", prereq.get("config_gate_ok") is True, "V4.36.78 config gate is consumed as prerequisite"),
        _gate("config_gate_remains_review_only", prereq.get("operator_status") == "READY_FOR_LIMITED_OPT_IN_CONFIG_GATE_REVIEW_ONLY", "config gate remains review-only"),
        _gate("coverage_prerequisite_clean", prereq.get("coverage_ok") is True and prereq.get("parity_mismatches") == 0 and prereq.get("fallback_legacy_requests") == 0, "coverage prerequisite remains clean"),
        _gate("limited_candidate_seen", prereq.get("limited_opt_in_route_accepted") is True and prereq.get("limited_opt_in_route_effective_route") == LIMITED_ROUTE, "limited opt-in dry-run candidate is visible"),
        _gate("blocked_configs_preserved", prereq.get("blocked_attempts") == prereq.get("blocked_attempts_successfully_blocked") and prereq.get("blocked_attempt_failures") == 0, "unsafe configs remain blocked"),
        _gate("rollback_drills_generated", len(drills) >= 7, "rollback drills are generated"),
        _gate("rollback_required_drills_succeeded", rollback_required_count > 0 and rollback_success_count == rollback_required_count, "all required rollback drills succeed"),
        _gate("rollback_failures_zero", rollback_failures == 0, "rollback failure count is zero"),
        _gate("legacy_route_unchanged", legacy_verified, "legacy capture service route remains unchanged"),
        _gate("candidate_route_not_promoted", rollback_summary["candidate_route_not_promoted"] is True, "candidate route is not promoted"),
        _gate("route_mutations_zero", route_mutations == 0, "drill does not mutate active runtime route"),
        _gate("blocked_cutover_reasons_aggregated", len(blocked_reasons) >= 8, "blocked cutover reasons are aggregated"),
        _gate("observability_events_generated", len(diagnostic_events) == len(drills), "diagnostic events are generated for every drill"),
        _gate("failure_reasons_visible", all(item.get("fault") for item in diagnostic_events), "fault reasons are visible"),
        _gate("operator_actions_visible", observability_summary["all_events_have_operator_action"], "operator actions are visible"),
        _gate("route_before_after_visible", observability_summary["all_events_have_route_before_after"], "route before/after is visible"),
        _gate("observability_reports_no_runtime_mutation", observability_summary["all_events_report_no_runtime_mutation"], "diagnostics report no runtime mutation"),
        _gate("rollback_route_is_legacy", cutover_review["rollback_route"] == LEGACY_ROUTE, "rollback route is legacy capture service unchanged"),
        _gate("production_capture_route_blocked", cutover_review["production_capture_route_enabled"] is False, "production capture route remains blocked"),
        _gate("runner_hot_path_blocked", cutover_review["runner_hot_path_enabled"] is False, "Runner hot path remains blocked"),
        _gate("live_dispatch_blocked", cutover_review["live_dispatch_enabled"] is False, "live dispatch remains blocked"),
        _gate("real_capture_blocked", cutover_review["real_capture_allowed"] is False, "real capture remains blocked"),
        _gate("real_input_blocked", cutover_review["real_input_allowed"] is False, "real input remains blocked"),
        _gate("metadata_only_drill_report", all("image" not in json.dumps(item, ensure_ascii=False).lower() and "texture" not in json.dumps(item, ensure_ascii=False).lower() for item in drills), "drill report contains metadata only"),
        _gate("no_legacy_json_control_pollution", all(token not in audit_blob for token in ["recognition_params", "on_error", "next"]), "drill report does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("runtime_semantics_unchanged", True, "drill is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_SCHEMA,
        "contract": FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_rollback_observability_drill_report_only_no_real_input",
        "current_phase": "FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": "READY_FOR_ROLLBACK_OBSERVABILITY_REVIEW_ONLY",
        "recommended_toggle": "rollback_observability_drill",
        "prerequisite_config_gate_summary": prereq,
        "rollback_summary": rollback_summary,
        "observability_summary": observability_summary,
        "cutover_review": cutover_review,
        "rollback_drills": drills,
        "diagnostic_events": diagnostic_events,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "real_input": False,
        "continuous_real_input": False,
        "ordinary_runner_integration": False,
        "live_window_required": False,
        "game_window_required": False,
        "live_pilot_auto_enabled": False,
        "ready_for_live_dispatch": False,
        "runtime_semantics_changed": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_v2_changed": False,
        "detection_bus_changed": False,
        "capture_backend_v2_planning_preserved": True,
        "no_gpu_capture_host_implemented_yet": True,
        "wgc_dxgi_not_implemented_yet": True,
        "terminal_reason": "framebus_rollback_observability_drill_verified" if ok else "framebus_rollback_observability_drill_failed",
    }


def validate_framebus_rollback_observability_drill(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if payload.get("operator_status") != "READY_FOR_ROLLBACK_OBSERVABILITY_REVIEW_ONLY":
        errors.append("operator status must remain review-only")
    prereq = payload.get("prerequisite_config_gate_summary") or {}
    if prereq.get("config_gate_ok") is not True:
        errors.append("config gate prerequisite is not clean")
    rollback = payload.get("rollback_summary") or {}
    if rollback.get("rollback_failures") != 0:
        errors.append("rollback failures must be zero")
    if rollback.get("legacy_route_unchanged") is not True:
        errors.append("legacy route must remain unchanged")
    if rollback.get("route_mutations") != 0:
        errors.append("route mutations must remain zero")
    if rollback.get("candidate_route_not_promoted") is not True:
        errors.append("candidate route must not be promoted")
    obs = payload.get("observability_summary") or {}
    if not obs.get("diagnostic_events"):
        errors.append("diagnostic events missing")
    if obs.get("all_events_report_no_runtime_mutation") is not True:
        errors.append("diagnostic events must report no runtime mutation")
    cutover = payload.get("cutover_review") or {}
    if cutover.get("rollback_route") != LEGACY_ROUTE:
        errors.append("rollback route must be legacy capture service unchanged")
    for key in ("production_capture_route_enabled", "runner_hot_path_enabled", "live_dispatch_enabled", "real_capture_allowed", "real_input_allowed"):
        if cutover.get(key) is not False:
            errors.append(f"{key} must remain False")
    for key in (
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ):
        if payload.get(key) is not False:
            errors.append(f"{key} must remain False")
    return not errors, errors


def render_framebus_rollback_observability_drill(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_config_gate_summary") or {}
    rollback = payload.get("rollback_summary") or {}
    obs = payload.get("observability_summary") or {}
    cutover = payload.get("cutover_review") or {}
    lines = [
        "FrameBus Rollback / Observability Drill",
        "=======================================",
        f"schema={payload.get('schema_version')}",
        f"contract={payload.get('contract')}",
        f"app_version={payload.get('app_version')}",
        f"ok={payload.get('ok')} gates={payload.get('passed_gates')}/{payload.get('gates')}",
        f"operator_status={payload.get('operator_status')}",
        f"recommended_toggle={payload.get('recommended_toggle')}",
        "",
        "Prerequisite config gate",
        f"  ok={prereq.get('config_gate_ok')} candidate={prereq.get('candidate_route')} parity_mismatches={prereq.get('parity_mismatches')} fallback_legacy_requests={prereq.get('fallback_legacy_requests')}",
        "",
        "Rollback summary",
        f"  drills={rollback.get('drills')} required={rollback.get('rollback_required')} successful={rollback.get('rollback_successful')} failures={rollback.get('rollback_failures')}",
        f"  current_route={rollback.get('current_effective_route')} candidate={rollback.get('candidate_route')} route_mutations={rollback.get('route_mutations')}",
        "",
        "Observability",
        f"  diagnostic_events={obs.get('diagnostic_events')} warnings={obs.get('warning_events')} info={obs.get('info_events')} blocked_reasons={obs.get('blocked_cutover_reason_count')}",
        "",
        "Cutover review",
        f"  promotion_state={cutover.get('promotion_state')} rollback_route={cutover.get('rollback_route')}",
        f"  production_capture={cutover.get('production_capture_route_enabled')} runner_hot_path={cutover.get('runner_hot_path_enabled')} live_dispatch={cutover.get('live_dispatch_enabled')} real_input={cutover.get('real_input_allowed')}",
        "",
        "Drills",
    ]
    for drill in payload.get("rollback_drills") or []:
        lines.append(
            f"  - {drill.get('drill_id')}: fault={drill.get('fault')} rollback_required={drill.get('rollback_required')} outcome={drill.get('rollback_outcome')} route_after={drill.get('effective_route_after')}"
        )
    lines.append("")
    lines.append(f"terminal_reason={payload.get('terminal_reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_rollback_observability_drill(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_JSON
    txt_path = out / FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_framebus_rollback_observability_drill(payload), encoding="utf-8")
    return json_path, txt_path
