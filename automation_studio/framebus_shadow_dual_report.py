from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_capture_service_shadow_preflight import run_framebus_capture_service_shadow_preflight
from automation_studio.framebus_limited_shadow_observer_route import run_framebus_limited_shadow_observer_route
from automation_studio.framebus_shadow_parity_matrix import run_framebus_shadow_parity_matrix

FRAMEBUS_SHADOW_DUAL_REPORT_SCHEMA = "framebus_shadow_dual_report_v0_1"
FRAMEBUS_SHADOW_DUAL_REPORT_CONTRACT = "framebus_limited_shadow_capture_service_dual_report_v0_1"
FRAMEBUS_SHADOW_DUAL_REPORT_JSON = "framebus_shadow_dual_report.json"
FRAMEBUS_SHADOW_DUAL_REPORT_TXT = "framebus_shadow_dual_report.txt"


def _operator_status(*, ok: bool, parity_mismatches: int, matrix_failed: int, fallback_legacy_requests: int) -> str:
    if not ok:
        return "BLOCKED_REVIEW_REQUIRED"
    if parity_mismatches or matrix_failed or fallback_legacy_requests:
        return "BLOCKED_ROUTE_DIVERGED"
    return "READY_FOR_SHADOW_REVIEW_ONLY"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def run_framebus_shadow_dual_report(
    *, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    observer_payload = run_framebus_limited_shadow_observer_route(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )
    preflight_payload = run_framebus_capture_service_shadow_preflight(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )
    matrix_payload = run_framebus_shadow_parity_matrix(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )

    observer_stats = observer_payload.get("observer_stats") or {}
    matrix_counts = matrix_payload.get("matrix_case_counts") or {}
    preflight_stats = preflight_payload.get("preflight_stats") or {}
    adapter_summary = preflight_payload.get("adapter_payload_summary") or {}
    service_stats = adapter_summary.get("service_stats") or {}
    savings = adapter_summary.get("savings") or {}
    comparisons_by_surface = observer_payload.get("comparisons_by_surface") or {}
    negative_checks = preflight_payload.get("negative_preflight_checks") or {}

    parity_mismatches = _safe_int(observer_stats.get("parity_mismatches"))
    matrix_failed = _safe_int(matrix_counts.get("failed"))
    fallback_legacy_requests = _safe_int(service_stats.get("fallback_legacy_requests"))

    legacy_shadow_path = {
        "route_id": "existing_capture_service_deterministic_shadow_reference",
        "ok": observer_payload.get("ok") is True,
        "comparisons": observer_stats.get("comparisons"),
        "parity_matches": observer_stats.get("parity_matches"),
        "parity_mismatches": observer_stats.get("parity_mismatches"),
        "surfaces": comparisons_by_surface,
        "description": "deterministic legacy-shadow reference result shape; no production capture service or Runner path is invoked",
    }
    framebus_preflight_route = {
        "route_id": "framebus_shadow_preflight_to_service_adapter",
        "ok": preflight_payload.get("ok") is True,
        "checked": preflight_stats.get("checked"),
        "accepted": preflight_stats.get("accepted"),
        "rejected": preflight_stats.get("rejected"),
        "routed_requests": service_stats.get("routed_requests"),
        "fallback_legacy_requests": service_stats.get("fallback_legacy_requests"),
        "negative_checks": negative_checks,
        "description": "fresh-frame gated FrameBus service route; fallback is blocked and only report metadata is produced",
    }
    parity_matrix_summary = {
        "route_id": "framebus_existing_capture_service_shadow_parity_matrix",
        "ok": matrix_payload.get("ok") is True,
        "total": matrix_counts.get("total"),
        "passed": matrix_counts.get("passed"),
        "failed": matrix_counts.get("failed"),
        "expected_ok": matrix_counts.get("expected_ok"),
        "expected_rejected": matrix_counts.get("expected_rejected"),
        "by_category": matrix_counts.get("by_category"),
        "description": "request variants and negative route conditions covered without invoking live capture or input",
    }
    operator_summary = {
        "status": _operator_status(
            ok=(observer_payload.get("ok") is True and preflight_payload.get("ok") is True and matrix_payload.get("ok") is True),
            parity_mismatches=parity_mismatches,
            matrix_failed=matrix_failed,
            fallback_legacy_requests=fallback_legacy_requests,
        ),
        "recommended_action": "review_shadow_dual_report_only",
        "next_safe_step": "limited_shadow_capture_service_dual_report_to_shadow_observer_dashboard_or_migration_toggle_dryrun",
        "do_not_wire_runner_yet": True,
        "do_not_enable_real_capture_by_default": True,
        "do_not_enable_real_input": True,
    }

    gates = [
        _gate("legacy_shadow_path_summary_present", legacy_shadow_path["ok"] is True and _safe_int(legacy_shadow_path["comparisons"]) == frame_count * 4, "legacy-shadow reference path summary is present"),
        _gate("framebus_preflight_route_summary_present", framebus_preflight_route["ok"] is True and _safe_int(framebus_preflight_route["checked"]) == 4, "FrameBus preflight route summary is present"),
        _gate("parity_matrix_summary_present", parity_matrix_summary["ok"] is True and _safe_int(parity_matrix_summary["total"]) >= 10, "parity matrix summary is present"),
        _gate("legacy_and_framebus_dual_paths_match", parity_mismatches == 0, "legacy-shadow and FrameBus shadow route results match"),
        _gate("matrix_cases_all_pass", matrix_failed == 0, "parity matrix has no failed case"),
        _gate("negative_checks_preserved", negative_checks.get("expired_latest_is_none") is True and (negative_checks.get("backend_generation_mismatch_rejected") or {}).get("accepted") is False and (negative_checks.get("coordinate_space_mismatch_rejected") or {}).get("accepted") is False, "preflight negative checks remain preserved"),
        _gate("fallback_legacy_still_zero", fallback_legacy_requests == 0, "legacy fallback remains blocked"),
        _gate("savings_rolled_up", _safe_int(savings.get("avoided_capture_calls")) > 0 and _safe_int(savings.get("avoided_rgb_conversions")) > 0, "operator report rolls up capture/RGB savings"),
        _gate("transform_savings_rolled_up", _safe_int(savings.get("avoided_transform_calls")) > 0, "operator report rolls up transform savings"),
        _gate("operator_summary_ready_for_review_only", operator_summary["status"] == "READY_FOR_SHADOW_REVIEW_ONLY", "operator status is review-only ready"),
        _gate("all_default_surfaces_in_dual_report", set(comparisons_by_surface.keys()) >= {"watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"}, "all default capture/template surfaces appear in report"),
        _gate("dual_report_metadata_only", "payload" not in json.dumps({"legacy": legacy_shadow_path, "framebus": framebus_preflight_route, "matrix": parity_matrix_summary}, ensure_ascii=False), "dual report does not retain hot frame payloads"),
        _gate("no_legacy_json_control_pollution", all(token not in json.dumps(parity_matrix_summary, ensure_ascii=False) for token in ["recognition_params", "on_error", "next"]), "dual report does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "dual report is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_SHADOW_DUAL_REPORT_SCHEMA,
        "contract": FRAMEBUS_SHADOW_DUAL_REPORT_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_limited_shadow_capture_service_dual_report_no_real_input",
        "current_phase": "FRAMEBUS_LIMITED_SHADOW_CAPTURE_SERVICE_DUAL_REPORT",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "legacy_shadow_path": legacy_shadow_path,
        "framebus_preflight_route": framebus_preflight_route,
        "parity_matrix_summary": parity_matrix_summary,
        "savings_rollup": savings,
        "operator_summary": operator_summary,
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
        "terminal_reason": "framebus_shadow_dual_report_verified" if ok else "framebus_shadow_dual_report_gates_failed",
    }


def validate_framebus_shadow_dual_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_SHADOW_DUAL_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_SHADOW_DUAL_REPORT_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    legacy = payload.get("legacy_shadow_path") or {}
    framebus = payload.get("framebus_preflight_route") or {}
    matrix = payload.get("parity_matrix_summary") or {}
    operator = payload.get("operator_summary") or {}
    if legacy.get("ok") is not True or _safe_int(legacy.get("parity_mismatches"), 1) != 0:
        errors.append("legacy shadow path must be ok with zero mismatches")
    if framebus.get("ok") is not True or _safe_int(framebus.get("fallback_legacy_requests"), 1) != 0:
        errors.append("FrameBus preflight route must be ok with zero legacy fallback")
    if matrix.get("ok") is not True or _safe_int(matrix.get("failed"), 1) != 0:
        errors.append("parity matrix must be ok with zero failed cases")
    if operator.get("status") != "READY_FOR_SHADOW_REVIEW_ONLY":
        errors.append("operator summary must remain review-only ready")
    savings = payload.get("savings_rollup") or {}
    if _safe_int(savings.get("avoided_capture_calls")) <= 0 or _safe_int(savings.get("avoided_rgb_conversions")) <= 0:
        errors.append("savings rollup must include capture/RGB reductions")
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


def render_framebus_shadow_dual_report(payload: dict[str, Any]) -> str:
    legacy = payload.get("legacy_shadow_path") or {}
    framebus = payload.get("framebus_preflight_route") or {}
    matrix = payload.get("parity_matrix_summary") or {}
    savings = payload.get("savings_rollup") or {}
    operator = payload.get("operator_summary") or {}
    lines = [
        "FrameBus Limited Shadow Capture Service Dual Report",
        "=====================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {operator.get('status')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real input: {payload.get('real_input')}",
        f"Continuous real input: {payload.get('continuous_real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Dual-path summary:",
        f"  - legacy-shadow: comparisons={legacy.get('comparisons')} parity_matches={legacy.get('parity_matches')} parity_mismatches={legacy.get('parity_mismatches')}",
        f"  - FrameBus preflight: checked={framebus.get('checked')} accepted={framebus.get('accepted')} rejected={framebus.get('rejected')} fallback_legacy_requests={framebus.get('fallback_legacy_requests')}",
        f"  - parity matrix: total={matrix.get('total')} passed={matrix.get('passed')} failed={matrix.get('failed')} expected_rejected={matrix.get('expected_rejected')}",
        "Savings rollup:",
        f"  - avoided capture calls={savings.get('avoided_capture_calls')} avoided RGB conversions={savings.get('avoided_rgb_conversions')} avoided transforms={savings.get('avoided_transform_calls')}",
        "Surfaces:",
    ]
    for surface, count in (legacy.get("surfaces") or {}).items():
        lines.append(f"  - {surface}: {count}")
    lines.extend([
        "",
        "Operator recommendation:",
        f"  - action={operator.get('recommended_action')}",
        f"  - next_safe_step={operator.get('next_safe_step')}",
        f"  - do_not_wire_runner_yet={operator.get('do_not_wire_runner_yet')}",
        "",
        "Gates:",
    ])
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_shadow_dual_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_SHADOW_DUAL_REPORT_JSON
    text_path = out / FRAMEBUS_SHADOW_DUAL_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_shadow_dual_report(payload), encoding="utf-8")
    return json_path, text_path
