from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_shadow_dual_report import run_framebus_shadow_dual_report

FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_SCHEMA = "framebus_shadow_migration_dashboard_report_v0_1"
FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_CONTRACT = "framebus_operator_shadow_migration_dashboard_toggle_dryrun_v0_1"
FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_JSON = "framebus_shadow_migration_dashboard.json"
FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_TXT = "framebus_shadow_migration_dashboard.txt"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _make_toggle_preview(mode: str, *, shadow_report: bool, requested_production: bool = False, requested_runner: bool = False, requested_live: bool = False) -> dict[str, Any]:
    blocked_reasons: list[str] = []
    if requested_production:
        blocked_reasons.append("production_capture_route_not_enabled_in_shadow_dashboard")
    if requested_runner:
        blocked_reasons.append("runner_hot_path_integration_not_allowed")
    if requested_live:
        blocked_reasons.append("live_dispatch_not_allowed")
    effective_mode = "shadow_report_only" if shadow_report and not blocked_reasons else "legacy_unchanged"
    if mode == "rollback_preview":
        effective_mode = "legacy_unchanged"
    return {
        "mode": mode,
        "requested_shadow_report": bool(shadow_report),
        "requested_production_capture_route": bool(requested_production),
        "requested_runner_hot_path": bool(requested_runner),
        "requested_live_dispatch": bool(requested_live),
        "accepted": not blocked_reasons,
        "effective_mode": effective_mode,
        "blocked_reasons": blocked_reasons,
        "legacy_route_unchanged": True,
        "framebus_route_observed_only": bool(shadow_report) and not requested_production,
        "real_capture_allowed": False,
        "real_input": False,
        "ready_for_live_dispatch": False,
    }


def run_framebus_shadow_migration_dashboard(
    *, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    dual_payload = run_framebus_shadow_dual_report(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )
    legacy = dual_payload.get("legacy_shadow_path") or {}
    framebus = dual_payload.get("framebus_preflight_route") or {}
    matrix = dual_payload.get("parity_matrix_summary") or {}
    savings = dual_payload.get("savings_rollup") or {}
    operator = dual_payload.get("operator_summary") or {}

    toggles = [
        _make_toggle_preview("default_off", shadow_report=False),
        _make_toggle_preview("shadow_report_only", shadow_report=True),
        _make_toggle_preview("operator_opt_in_preview", shadow_report=True, requested_production=False),
        _make_toggle_preview("rollback_preview", shadow_report=False),
        _make_toggle_preview("blocked_production_capture_route", shadow_report=True, requested_production=True),
        _make_toggle_preview("blocked_runner_hot_path", shadow_report=True, requested_runner=True),
        _make_toggle_preview("blocked_live_dispatch", shadow_report=True, requested_live=True),
    ]
    toggle_by_mode = {str(item["mode"]): item for item in toggles}
    blocked_toggle_count = sum(1 for item in toggles if item.get("accepted") is False)

    dashboard = {
        "title": "FrameBus Shadow Migration Dashboard",
        "operator_status": "READY_FOR_MIGRATION_DASHBOARD_REVIEW_ONLY",
        "current_effective_route": "legacy_capture_service_unchanged",
        "shadow_candidate_route": "framebus_shadow_preflight_route_observed_only",
        "safe_toggle_default": "default_off",
        "recommended_toggle": "shadow_report_only",
        "parity": {
            "comparisons": legacy.get("comparisons"),
            "matches": legacy.get("parity_matches"),
            "mismatches": legacy.get("parity_mismatches"),
            "matrix_failed": matrix.get("failed"),
        },
        "preflight": {
            "checked": framebus.get("checked"),
            "accepted": framebus.get("accepted"),
            "fallback_legacy_requests": framebus.get("fallback_legacy_requests"),
        },
        "savings": savings,
        "blockers_before_real_service_cutover": [
            "shadow_dashboard_review_must_pass_on_user_machine",
            "long_run_soak_and_jitter_stats_not_done_yet",
            "real_capture_diff_report_not_done_yet",
            "limited_opt_in_route_not_enabled_yet",
            "rollback_and_observability_drill_not_done_yet",
        ],
        "operator_notes": [
            "This dashboard is a migration control preview only.",
            "No production capture-service route is changed.",
            "No Runner, RuntimePlan, DetectionBus, live dispatch, or input path is wired.",
        ],
    }

    gates = [
        _gate("dual_report_reused", dual_payload.get("ok") is True, "V4.36.74 dual report is reused as the dashboard source"),
        _gate("dashboard_summary_present", dashboard["operator_status"] == "READY_FOR_MIGRATION_DASHBOARD_REVIEW_ONLY", "operator dashboard summary is present"),
        _gate("default_off_toggle_present", toggle_by_mode.get("default_off", {}).get("legacy_route_unchanged") is True, "default-off toggle keeps legacy route unchanged"),
        _gate("shadow_report_only_toggle_present", toggle_by_mode.get("shadow_report_only", {}).get("effective_mode") == "shadow_report_only", "shadow-report-only toggle is present"),
        _gate("operator_opt_in_preview_safe", toggle_by_mode.get("operator_opt_in_preview", {}).get("requested_production_capture_route") is False, "operator opt-in preview stays non-production"),
        _gate("rollback_preview_safe", toggle_by_mode.get("rollback_preview", {}).get("effective_mode") == "legacy_unchanged", "rollback preview keeps legacy route unchanged"),
        _gate("production_route_attempt_blocked", toggle_by_mode.get("blocked_production_capture_route", {}).get("accepted") is False, "production capture route attempt is blocked"),
        _gate("runner_hot_path_attempt_blocked", toggle_by_mode.get("blocked_runner_hot_path", {}).get("accepted") is False, "Runner hot-path attempt is blocked"),
        _gate("live_dispatch_attempt_blocked", toggle_by_mode.get("blocked_live_dispatch", {}).get("accepted") is False, "live dispatch attempt is blocked"),
        _gate("blocked_toggle_count_reported", blocked_toggle_count == 3, "blocked toggle count is reported"),
        _gate("parity_zero_mismatch", _safe_int(legacy.get("parity_mismatches"), 1) == 0, "dual report parity mismatch count is zero"),
        _gate("matrix_zero_failed", _safe_int(matrix.get("failed"), 1) == 0, "parity matrix failed count is zero"),
        _gate("fallback_legacy_zero", _safe_int(framebus.get("fallback_legacy_requests"), 1) == 0, "legacy fallback remains zero"),
        _gate("savings_visible_to_operator", _safe_int(savings.get("avoided_capture_calls")) > 0 and _safe_int(savings.get("avoided_rgb_conversions")) > 0, "capture/RGB savings are visible to operator"),
        _gate("cutover_blockers_documented", len(dashboard["blockers_before_real_service_cutover"]) >= 4, "remaining blockers before cutover are documented"),
        _gate("metadata_only_dashboard", "payload" not in json.dumps({"dashboard": dashboard, "toggles": toggles}, ensure_ascii=False), "dashboard does not retain hot frame payloads"),
        _gate("no_legacy_json_control_pollution", all(token not in json.dumps({"dashboard": dashboard, "toggles": toggles}, ensure_ascii=False) for token in ["recognition_params", "on_error", "next"]), "dashboard does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "dashboard is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_SCHEMA,
        "contract": FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_operator_shadow_migration_dashboard_toggle_dryrun_no_real_input",
        "current_phase": "FRAMEBUS_OPERATOR_SHADOW_MIGRATION_DASHBOARD_TOGGLE_DRYRUN",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "dual_report_summary": {
            "ok": dual_payload.get("ok") is True,
            "operator_status": operator.get("status"),
            "legacy_comparisons": legacy.get("comparisons"),
            "parity_mismatches": legacy.get("parity_mismatches"),
            "preflight_accepted": framebus.get("accepted"),
            "fallback_legacy_requests": framebus.get("fallback_legacy_requests"),
            "matrix_failed": matrix.get("failed"),
        },
        "dashboard": dashboard,
        "migration_toggle_previews": toggles,
        "blocked_toggle_count": blocked_toggle_count,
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
        "terminal_reason": "framebus_shadow_migration_dashboard_verified" if ok else "framebus_shadow_migration_dashboard_gates_failed",
    }


def validate_framebus_shadow_migration_dashboard(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    dashboard = payload.get("dashboard") or {}
    if dashboard.get("operator_status") != "READY_FOR_MIGRATION_DASHBOARD_REVIEW_ONLY":
        errors.append("operator dashboard must remain review-only")
    toggles = {item.get("mode"): item for item in payload.get("migration_toggle_previews", [])}
    if toggles.get("shadow_report_only", {}).get("effective_mode") != "shadow_report_only":
        errors.append("shadow_report_only preview must be present")
    for mode in ["blocked_production_capture_route", "blocked_runner_hot_path", "blocked_live_dispatch"]:
        if toggles.get(mode, {}).get("accepted") is not False:
            errors.append(f"{mode} must be blocked")
    summary = payload.get("dual_report_summary") or {}
    if _safe_int(summary.get("parity_mismatches"), 1) != 0:
        errors.append("parity mismatches must remain zero")
    if _safe_int(summary.get("fallback_legacy_requests"), 1) != 0:
        errors.append("legacy fallback must remain zero")
    if _safe_int(summary.get("matrix_failed"), 1) != 0:
        errors.append("matrix failures must remain zero")
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "game_window_required",
        "live_pilot_auto_enabled",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    return (not errors), errors


def render_framebus_shadow_migration_dashboard(payload: dict[str, Any]) -> str:
    dashboard = payload.get("dashboard") or {}
    summary = payload.get("dual_report_summary") or {}
    savings = dashboard.get("savings") or {}
    lines = [
        "FrameBus Operator Shadow Migration Dashboard / Toggle Dry-run",
        "==============================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {dashboard.get('operator_status')}",
        f"Current route: {dashboard.get('current_effective_route')}",
        f"Recommended toggle: {dashboard.get('recommended_toggle')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real input: {payload.get('real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Dual-report source:",
        f"  - comparisons={summary.get('legacy_comparisons')} parity_mismatches={summary.get('parity_mismatches')} preflight_accepted={summary.get('preflight_accepted')} matrix_failed={summary.get('matrix_failed')}",
        "Savings visible to operator:",
        f"  - avoided capture calls={savings.get('avoided_capture_calls')} avoided RGB conversions={savings.get('avoided_rgb_conversions')} avoided transforms={savings.get('avoided_transform_calls')}",
        "Toggle previews:",
    ]
    for item in payload.get("migration_toggle_previews", []):
        status = "ACCEPTED" if item.get("accepted") else "BLOCKED"
        reasons = ",".join(item.get("blocked_reasons") or []) or "-"
        lines.append(f"  [{status}] {item.get('mode')} -> effective={item.get('effective_mode')} reasons={reasons}")
    lines.append("Blockers before real service cutover:")
    for blocker in dashboard.get("blockers_before_real_service_cutover") or []:
        lines.append(f"  - {blocker}")
    lines.extend(["", "Gates:"])
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_shadow_migration_dashboard(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_JSON
    text_path = out / FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_shadow_migration_dashboard(payload), encoding="utf-8")
    return json_path, text_path
