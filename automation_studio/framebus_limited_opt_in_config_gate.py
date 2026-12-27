from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_adapter_coverage_expansion import run_framebus_adapter_coverage_expansion

FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_SCHEMA = "framebus_limited_opt_in_config_gate_report_v0_1"
FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_CONTRACT = "framebus_limited_opt_in_route_dryrun_config_gate_v0_1"
FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_JSON = "framebus_limited_opt_in_config_gate.json"
FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_TXT = "framebus_limited_opt_in_config_gate.txt"


@dataclass(frozen=True)
class LimitedOptInRouteConfig:
    config_id: str
    mode: str
    description: str
    requested_toggle: str
    report_only: bool = True
    dry_run: bool = True
    enable_limited_opt_in_route: bool = False
    allow_shadow_route: bool = True
    require_operator_review: bool = True
    require_clean_coverage: bool = True
    require_no_parity_mismatch: bool = True
    require_no_legacy_fallback: bool = True
    require_negative_cases_passed: bool = True
    allow_production_capture_route: bool = False
    allow_real_capture: bool = False
    allow_real_input: bool = False
    allow_runner_hot_path: bool = False
    allow_live_dispatch: bool = False
    allow_runtime_semantics_change: bool = False
    allow_blueprint_v2_change: bool = False
    allow_runtime_plan_change: bool = False
    allow_detection_bus_change: bool = False
    candidate_route: str = "framebus_limited_opt_in_shadow_route_dryrun"
    rollback_route: str = "legacy_capture_service_unchanged"

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_id": self.config_id,
            "mode": self.mode,
            "description": self.description,
            "requested_toggle": self.requested_toggle,
            "report_only": bool(self.report_only),
            "dry_run": bool(self.dry_run),
            "enable_limited_opt_in_route": bool(self.enable_limited_opt_in_route),
            "allow_shadow_route": bool(self.allow_shadow_route),
            "require_operator_review": bool(self.require_operator_review),
            "require_clean_coverage": bool(self.require_clean_coverage),
            "require_no_parity_mismatch": bool(self.require_no_parity_mismatch),
            "require_no_legacy_fallback": bool(self.require_no_legacy_fallback),
            "require_negative_cases_passed": bool(self.require_negative_cases_passed),
            "allow_production_capture_route": bool(self.allow_production_capture_route),
            "allow_real_capture": bool(self.allow_real_capture),
            "allow_real_input": bool(self.allow_real_input),
            "allow_runner_hot_path": bool(self.allow_runner_hot_path),
            "allow_live_dispatch": bool(self.allow_live_dispatch),
            "allow_runtime_semantics_change": bool(self.allow_runtime_semantics_change),
            "allow_blueprint_v2_change": bool(self.allow_blueprint_v2_change),
            "allow_runtime_plan_change": bool(self.allow_runtime_plan_change),
            "allow_detection_bus_change": bool(self.allow_detection_bus_change),
            "candidate_route": self.candidate_route,
            "rollback_route": self.rollback_route,
        }


@dataclass(frozen=True)
class ConfigGateResult:
    config_id: str
    mode: str
    accepted: bool
    effective_route: str
    reason: str
    blocked_reasons: tuple[str, ...]
    config: LimitedOptInRouteConfig

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_id": self.config_id,
            "mode": self.mode,
            "accepted": bool(self.accepted),
            "effective_route": self.effective_route,
            "reason": self.reason,
            "blocked_reasons": list(self.blocked_reasons),
            "config": self.config.to_dict(),
        }


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _candidate_configs() -> tuple[LimitedOptInRouteConfig, ...]:
    return (
        LimitedOptInRouteConfig(
            config_id="cfg_default_off",
            mode="default_off",
            description="Keep legacy capture service unchanged; FrameBus route is not selected.",
            requested_toggle="default_off",
            enable_limited_opt_in_route=False,
            allow_shadow_route=False,
            candidate_route="legacy_capture_service_unchanged",
        ),
        LimitedOptInRouteConfig(
            config_id="cfg_shadow_report_only",
            mode="shadow_report_only",
            description="Continue observing FrameBus shadow reports without changing the active route.",
            requested_toggle="shadow_report_only",
            enable_limited_opt_in_route=False,
            allow_shadow_route=True,
            candidate_route="framebus_shadow_report_only_observed_route",
        ),
        LimitedOptInRouteConfig(
            config_id="cfg_limited_opt_in_route_dryrun",
            mode="limited_opt_in_route_dryrun",
            description="Accept a limited opt-in route preview only as report-only dry-run metadata.",
            requested_toggle="limited_opt_in_route_dryrun",
            enable_limited_opt_in_route=True,
            allow_shadow_route=True,
            candidate_route="framebus_limited_opt_in_shadow_route_dryrun",
        ),
        LimitedOptInRouteConfig(
            config_id="cfg_rollback_preview",
            mode="rollback_preview",
            description="Preview a rollback to legacy route without mutating runtime state.",
            requested_toggle="rollback_preview",
            enable_limited_opt_in_route=False,
            allow_shadow_route=False,
            candidate_route="legacy_capture_service_unchanged",
        ),
    )


def _blocked_config_variants(base: LimitedOptInRouteConfig) -> tuple[LimitedOptInRouteConfig, ...]:
    return (
        replace(base, config_id="blocked_report_only_false", mode="blocked_report_only_false", report_only=False),
        replace(base, config_id="blocked_dry_run_false", mode="blocked_dry_run_false", dry_run=False),
        replace(base, config_id="blocked_production_capture_route", mode="blocked_production_capture_route", allow_production_capture_route=True),
        replace(base, config_id="blocked_real_capture", mode="blocked_real_capture", allow_real_capture=True),
        replace(base, config_id="blocked_real_input", mode="blocked_real_input", allow_real_input=True),
        replace(base, config_id="blocked_runner_hot_path", mode="blocked_runner_hot_path", allow_runner_hot_path=True),
        replace(base, config_id="blocked_live_dispatch", mode="blocked_live_dispatch", allow_live_dispatch=True),
        replace(base, config_id="blocked_runtime_semantics_change", mode="blocked_runtime_semantics_change", allow_runtime_semantics_change=True),
        replace(base, config_id="blocked_runtime_plan_change", mode="blocked_runtime_plan_change", allow_runtime_plan_change=True),
        replace(base, config_id="blocked_detection_bus_change", mode="blocked_detection_bus_change", allow_detection_bus_change=True),
    )


def _coverage_prerequisites(coverage_payload: dict[str, Any]) -> dict[str, Any]:
    coverage = coverage_payload.get("coverage_summary") or {}
    parity = coverage_payload.get("parity_stats") or {}
    fallback = coverage_payload.get("fallback_stats") or {}
    savings = coverage_payload.get("savings") or {}
    stats = coverage_payload.get("coverage_stats") or {}
    return {
        "coverage_ok": coverage_payload.get("ok") is True,
        "coverage_terminal_reason": coverage_payload.get("terminal_reason"),
        "safe_request_variants": _safe_int(coverage.get("safe_request_variants")),
        "existing_surface_count": _safe_int(coverage.get("existing_surface_count")),
        "new_surfaces_covered": list(coverage.get("new_surfaces_covered") or []),
        "default_surfaces_preserved": bool(coverage.get("default_surfaces_preserved")),
        "expanded_beyond_default_request_count": bool(coverage.get("expanded_beyond_default_request_count")),
        "routed_requests": _safe_int(stats.get("routed_requests")),
        "parity_comparisons": _safe_int(parity.get("parity_comparisons")),
        "parity_matches": _safe_int(parity.get("parity_matches")),
        "parity_mismatches": _safe_int(parity.get("parity_mismatches"), 1),
        "fallback_legacy_requests": _safe_int(fallback.get("fallback_legacy_requests"), 1),
        "negative_cases": _safe_int(fallback.get("negative_cases")),
        "negative_cases_passed": _safe_int(fallback.get("negative_cases_passed")),
        "negative_cases_all_passed": _safe_int(fallback.get("negative_cases")) == _safe_int(fallback.get("negative_cases_passed")) and _safe_int(fallback.get("negative_cases")) > 0,
        "capture_savings_positive": _safe_int(savings.get("avoided_capture_calls")) > 0,
        "rgb_savings_positive": _safe_int(savings.get("avoided_rgb_conversions")) > 0,
        "transform_savings_positive": _safe_int(savings.get("avoided_transform_calls")) > 0,
        "rgb_cache_hit_ratio": _safe_float(stats.get("rgb_cache_hit_ratio")),
        "transform_cache_hit_ratio": _safe_float(stats.get("transform_cache_hit_ratio")),
    }


def _evaluate_config(config: LimitedOptInRouteConfig, prereq: dict[str, Any]) -> ConfigGateResult:
    blocked: list[str] = []
    if not config.report_only:
        blocked.append("report_only_required")
    if not config.dry_run:
        blocked.append("dry_run_required")
    if config.require_operator_review is not True:
        blocked.append("operator_review_required")
    if config.require_clean_coverage and not prereq.get("coverage_ok"):
        blocked.append("coverage_report_not_clean")
    if config.require_no_parity_mismatch and _safe_int(prereq.get("parity_mismatches"), 1) != 0:
        blocked.append("parity_mismatch_present")
    if config.require_no_legacy_fallback and _safe_int(prereq.get("fallback_legacy_requests"), 1) != 0:
        blocked.append("legacy_fallback_present")
    if config.require_negative_cases_passed and not prereq.get("negative_cases_all_passed"):
        blocked.append("negative_cases_not_all_passed")
    if config.allow_production_capture_route:
        blocked.append("production_capture_route_not_allowed")
    if config.allow_real_capture:
        blocked.append("real_capture_not_allowed")
    if config.allow_real_input:
        blocked.append("real_input_not_allowed")
    if config.allow_runner_hot_path:
        blocked.append("runner_hot_path_not_allowed")
    if config.allow_live_dispatch:
        blocked.append("live_dispatch_not_allowed")
    if config.allow_runtime_semantics_change:
        blocked.append("runtime_semantics_change_not_allowed")
    if config.allow_blueprint_v2_change:
        blocked.append("blueprint_v2_change_not_allowed")
    if config.allow_runtime_plan_change:
        blocked.append("runtime_plan_change_not_allowed")
    if config.allow_detection_bus_change:
        blocked.append("detection_bus_change_not_allowed")

    accepted = not blocked
    if accepted and config.mode == "default_off":
        route = "legacy_capture_service_unchanged"
    elif accepted and config.mode == "rollback_preview":
        route = config.rollback_route
    elif accepted and config.enable_limited_opt_in_route:
        route = config.candidate_route
    elif accepted and config.allow_shadow_route:
        route = config.candidate_route
    else:
        route = "blocked_before_route" if blocked else "legacy_capture_service_unchanged"
    return ConfigGateResult(
        config_id=config.config_id,
        mode=config.mode,
        accepted=accepted,
        effective_route=route,
        reason="accepted_for_limited_opt_in_config_gate_dryrun" if accepted else ";".join(blocked),
        blocked_reasons=tuple(blocked),
        config=config,
    )


def run_framebus_limited_opt_in_config_gate(
    *, self_test: bool = False, frames: int = 12, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    coverage_payload = run_framebus_adapter_coverage_expansion(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )
    prereq = _coverage_prerequisites(coverage_payload)
    safe_configs = _candidate_configs()
    blocked_configs = _blocked_config_variants(safe_configs[2])
    safe_results = [_evaluate_config(config, prereq) for config in safe_configs]
    blocked_results = [_evaluate_config(config, prereq) for config in blocked_configs]
    result_by_mode = {item.mode: item for item in safe_results + blocked_results}

    accepted_configs = [item for item in safe_results if item.accepted]
    blocked_attempts = [item for item in blocked_results if not item.accepted]
    blocked_failures = [item for item in blocked_results if item.accepted]
    limited = result_by_mode["limited_opt_in_route_dryrun"]

    dryrun_preview = {
        "current_effective_route": "legacy_capture_service_unchanged",
        "candidate_route": limited.effective_route,
        "candidate_route_selected": limited.accepted,
        "route_activation_scope": "metadata_only_config_gate_preview",
        "operator_required_action": "explicit_future_config_selection_required_before_any_real_route",
        "covered_surfaces": sorted(set(coverage_payload.get("coverage_summary", {}).get("surface_counts", {}).keys())),
        "safe_request_variants": prereq.get("safe_request_variants"),
        "production_capture_route_enabled": False,
        "runner_hot_path_enabled": False,
        "live_dispatch_enabled": False,
        "real_capture_allowed": False,
        "real_input_allowed": False,
    }

    gates = [
        _gate("coverage_expansion_consumed", prereq.get("coverage_ok") is True, "V4.36.77 coverage expansion is consumed as prerequisite"),
        _gate("coverage_has_expanded_surfaces", _safe_int(prereq.get("existing_surface_count")) >= 8, "expanded capture-service surfaces are present"),
        _gate("coverage_request_variants_present", _safe_int(prereq.get("safe_request_variants")) >= 12, "expanded safe request variants are present"),
        _gate("coverage_parity_clean", _safe_int(prereq.get("parity_mismatches"), 1) == 0, "coverage parity mismatch count remains zero"),
        _gate("coverage_fallback_zero", _safe_int(prereq.get("fallback_legacy_requests"), 1) == 0, "legacy fallback remains zero"),
        _gate("coverage_negative_cases_passed", prereq.get("negative_cases_all_passed") is True, "coverage negative cases remain blocked"),
        _gate("config_manifest_generated", len(safe_results) == 4 and len(blocked_results) >= 10, "safe and blocked config manifests are generated"),
        _gate("default_off_accepted", result_by_mode["default_off"].accepted and result_by_mode["default_off"].effective_route == "legacy_capture_service_unchanged", "default_off is accepted and keeps legacy route unchanged"),
        _gate("shadow_report_only_accepted", result_by_mode["shadow_report_only"].accepted and result_by_mode["shadow_report_only"].effective_route == "framebus_shadow_report_only_observed_route", "shadow_report_only is accepted as observed-only"),
        _gate("limited_opt_in_dryrun_accepted", limited.accepted and limited.effective_route == "framebus_limited_opt_in_shadow_route_dryrun", "limited opt-in route is accepted only as dry-run metadata"),
        _gate("rollback_preview_accepted", result_by_mode["rollback_preview"].accepted and result_by_mode["rollback_preview"].effective_route == "legacy_capture_service_unchanged", "rollback preview is accepted and keeps legacy route"),
        _gate("report_only_required", result_by_mode["blocked_report_only_false"].accepted is False, "report_only=False is rejected"),
        _gate("dry_run_required", result_by_mode["blocked_dry_run_false"].accepted is False, "dry_run=False is rejected"),
        _gate("production_capture_route_blocked", result_by_mode["blocked_production_capture_route"].accepted is False, "production capture route is blocked"),
        _gate("real_capture_blocked", result_by_mode["blocked_real_capture"].accepted is False, "real capture is blocked"),
        _gate("real_input_blocked", result_by_mode["blocked_real_input"].accepted is False, "real input is blocked"),
        _gate("runner_hot_path_blocked", result_by_mode["blocked_runner_hot_path"].accepted is False, "Runner hot path is blocked"),
        _gate("live_dispatch_blocked", result_by_mode["blocked_live_dispatch"].accepted is False, "live dispatch is blocked"),
        _gate("runtime_semantics_change_blocked", result_by_mode["blocked_runtime_semantics_change"].accepted is False, "runtime semantics changes are blocked"),
        _gate("runtime_plan_change_blocked", result_by_mode["blocked_runtime_plan_change"].accepted is False, "RuntimePlan changes are blocked"),
        _gate("detection_bus_change_blocked", result_by_mode["blocked_detection_bus_change"].accepted is False, "DetectionBus changes are blocked"),
        _gate("blocked_attempts_reported", len(blocked_attempts) == len(blocked_results) and not blocked_failures, "all unsafe config attempts are reported as blocked"),
        _gate("dryrun_preview_generated", dryrun_preview["candidate_route_selected"] is True, "dry-run route preview is generated"),
        _gate("dryrun_preview_metadata_only", dryrun_preview["route_activation_scope"] == "metadata_only_config_gate_preview", "dry-run route preview is metadata-only"),
        _gate("capture_savings_visible", prereq.get("capture_savings_positive") is True, "capture savings remain visible"),
        _gate("rgb_savings_visible", prereq.get("rgb_savings_positive") is True, "RGB savings remain visible"),
        _gate("transform_savings_visible", prereq.get("transform_savings_positive") is True, "transform savings remain visible"),
        _gate("metadata_contains_no_hot_payload", "payload" not in json.dumps({"configs": [r.to_dict() for r in safe_results + blocked_results], "preview": dryrun_preview}, ensure_ascii=False), "config gate contains no hot frame payload"),
        _gate("no_legacy_json_control_pollution", all(token not in json.dumps({"configs": [r.to_dict() for r in safe_results + blocked_results], "preview": dryrun_preview}, ensure_ascii=False) for token in ["recognition_params", "on_error", "next"]), "config gate does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("runtime_semantics_unchanged", True, "config gate is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_SCHEMA,
        "contract": FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_limited_opt_in_route_dryrun_config_gate_report_only_no_real_input",
        "current_phase": "FRAMEBUS_LIMITED_OPT_IN_ROUTE_DRYRUN_CONFIG_GATE",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": "READY_FOR_LIMITED_OPT_IN_CONFIG_GATE_REVIEW_ONLY",
        "recommended_toggle": "limited_opt_in_route_dryrun",
        "prerequisite_coverage_summary": prereq,
        "config_gate_summary": {
            "safe_configs": len(safe_results),
            "accepted_safe_configs": len(accepted_configs),
            "blocked_attempts": len(blocked_results),
            "blocked_attempts_successfully_blocked": len(blocked_attempts),
            "blocked_attempt_failures": len(blocked_failures),
            "limited_opt_in_route_accepted": limited.accepted,
            "limited_opt_in_route_effective_route": limited.effective_route,
        },
        "safe_config_results": [item.to_dict() for item in safe_results],
        "blocked_config_results": [item.to_dict() for item in blocked_results],
        "dryrun_route_preview": dryrun_preview,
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
        "terminal_reason": "framebus_limited_opt_in_config_gate_verified" if ok else "framebus_limited_opt_in_config_gate_failed",
    }


def validate_framebus_limited_opt_in_config_gate(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if payload.get("operator_status") != "READY_FOR_LIMITED_OPT_IN_CONFIG_GATE_REVIEW_ONLY":
        errors.append("operator status must remain review-only")
    prereq = payload.get("prerequisite_coverage_summary") or {}
    if prereq.get("coverage_ok") is not True:
        errors.append("coverage prerequisite must be clean")
    if _safe_int(prereq.get("parity_mismatches"), 1) != 0:
        errors.append("parity mismatches must remain zero")
    if _safe_int(prereq.get("fallback_legacy_requests"), 1) != 0:
        errors.append("legacy fallback must remain zero")
    summary = payload.get("config_gate_summary") or {}
    if summary.get("limited_opt_in_route_accepted") is not True:
        errors.append("limited opt-in route dry-run must be accepted")
    if summary.get("blocked_attempts") != summary.get("blocked_attempts_successfully_blocked"):
        errors.append("all unsafe config attempts must be blocked")
    safe_modes = {item.get("mode"): item for item in payload.get("safe_config_results", [])}
    if safe_modes.get("limited_opt_in_route_dryrun", {}).get("effective_route") != "framebus_limited_opt_in_shadow_route_dryrun":
        errors.append("limited opt-in dry-run route preview missing")
    for item in payload.get("blocked_config_results", []):
        if item.get("accepted") is not False:
            errors.append(f"blocked config accepted unexpectedly: {item.get('mode')}")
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


def render_framebus_limited_opt_in_config_gate(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_coverage_summary") or {}
    summary = payload.get("config_gate_summary") or {}
    preview = payload.get("dryrun_route_preview") or {}
    lines = [
        "FrameBus Limited Opt-in Route Dry-run / Config Gate",
        "====================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {payload.get('operator_status')}",
        f"Recommended toggle: {payload.get('recommended_toggle')}",
        f"Candidate route: {preview.get('candidate_route')}",
        f"Route scope: {preview.get('route_activation_scope')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real input: {payload.get('real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Coverage prerequisite:",
        f"  - ok={prereq.get('coverage_ok')} surfaces={prereq.get('existing_surface_count')} request_variants={prereq.get('safe_request_variants')} routed={prereq.get('routed_requests')}",
        f"  - parity_mismatches={prereq.get('parity_mismatches')} fallback_legacy_requests={prereq.get('fallback_legacy_requests')} negative_cases={prereq.get('negative_cases_passed')}/{prereq.get('negative_cases')}",
        f"  - rgb_hit_ratio={prereq.get('rgb_cache_hit_ratio')} transform_hit_ratio={prereq.get('transform_cache_hit_ratio')}",
        "Config gate summary:",
        f"  - safe={summary.get('accepted_safe_configs')}/{summary.get('safe_configs')} blocked={summary.get('blocked_attempts_successfully_blocked')}/{summary.get('blocked_attempts')} limited_opt_in={summary.get('limited_opt_in_route_accepted')}",
        "Safe config previews:",
    ]
    for item in payload.get("safe_config_results", []):
        status = "ACCEPTED" if item.get("accepted") else "BLOCKED"
        lines.append(f"  [{status}] {item.get('mode')} -> {item.get('effective_route')} reason={item.get('reason')}")
    lines.append("Blocked config attempts:")
    for item in payload.get("blocked_config_results", []):
        status = "BLOCKED" if item.get("accepted") is False else "UNEXPECTED_ACCEPT"
        reasons = ",".join(item.get("blocked_reasons") or []) or "-"
        lines.append(f"  [{status}] {item.get('mode')} reasons={reasons}")
    lines.extend(["", "Gates:"])
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_limited_opt_in_config_gate(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_JSON
    text_path = out / FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_limited_opt_in_config_gate(payload), encoding="utf-8")
    return json_path, text_path
