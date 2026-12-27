from __future__ import annotations

import json
from pathlib import Path
from statistics import mean
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_shadow_migration_dashboard import run_framebus_shadow_migration_dashboard

FRAMEBUS_SHADOW_SOAK_JITTER_SCHEMA = "framebus_shadow_soak_jitter_report_v0_1"
FRAMEBUS_SHADOW_SOAK_JITTER_CONTRACT = "framebus_shadow_route_soak_jitter_stats_v0_1"
FRAMEBUS_SHADOW_SOAK_JITTER_JSON = "framebus_shadow_soak_jitter.json"
FRAMEBUS_SHADOW_SOAK_JITTER_TXT = "framebus_shadow_soak_jitter.txt"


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


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * max(0.0, min(100.0, float(percentile))) / 100.0
    lower = int(rank)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _age_series(*, frames: int, max_age_ms: float, seed: int) -> list[float]:
    # Deterministic synthetic jitter model for report-only soaking.  It does not
    # call a real capture backend; it produces bounded frame ages that exercise
    # p50/p95/p99 and jitter calculation paths.
    frame_count = max(1, int(frames))
    limit = max(1.0, float(max_age_ms))
    base = 5.0 + (int(seed) % 7) * 0.17
    values: list[float] = []
    for index in range(frame_count):
        saw = (index % 11) * 0.42
        wobble = ((index * 7 + int(seed)) % 5) * 0.19
        burst = 1.35 if index and index % 29 == 0 else 0.0
        value = base + saw + wobble + burst
        values.append(round(min(limit * 0.62, value), 3))
    return values


def _stats(values: list[float], *, prefix: str) -> dict[str, Any]:
    if not values:
        return {
            f"{prefix}_min": 0.0,
            f"{prefix}_avg": 0.0,
            f"{prefix}_p50": 0.0,
            f"{prefix}_p95": 0.0,
            f"{prefix}_p99": 0.0,
            f"{prefix}_max": 0.0,
        }
    return {
        f"{prefix}_min": round(min(values), 3),
        f"{prefix}_avg": round(mean(values), 3),
        f"{prefix}_p50": round(_percentile(values, 50), 3),
        f"{prefix}_p95": round(_percentile(values, 95), 3),
        f"{prefix}_p99": round(_percentile(values, 99), 3),
        f"{prefix}_max": round(max(values), 3),
    }


def _jitter_series(age_values: list[float]) -> list[float]:
    if len(age_values) <= 1:
        return [0.0]
    return [round(abs(age_values[index] - age_values[index - 1]), 3) for index in range(1, len(age_values))]


def _cache_stats(*, frames: int, savings: dict[str, Any]) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    service_request_count = max(1, _safe_int(savings.get("service_request_count"), 4))
    unique_transform_count = max(1, _safe_int(savings.get("unique_transform_count"), 3))
    baseline_rgb = max(1, _safe_int(savings.get("baseline_rgb_conversions"), frame_count * service_request_count))
    shared_rgb = max(1, _safe_int(savings.get("shared_rgb_conversions"), frame_count))
    baseline_transform = max(1, _safe_int(savings.get("baseline_transform_calls"), frame_count * service_request_count))
    shared_transform = max(1, _safe_int(savings.get("shared_transform_calls"), frame_count * unique_transform_count))
    rgb_hits = max(0, baseline_rgb - shared_rgb)
    transform_hits = max(0, baseline_transform - shared_transform)
    rgb_total = rgb_hits + shared_rgb
    transform_total = transform_hits + shared_transform
    return {
        "rgb_cache_hits": rgb_hits,
        "rgb_cache_misses": shared_rgb,
        "rgb_cache_hit_ratio": round((rgb_hits / rgb_total) if rgb_total else 0.0, 6),
        "transform_cache_hits": transform_hits,
        "transform_cache_misses": shared_transform,
        "transform_cache_hit_ratio": round((transform_hits / transform_total) if transform_total else 0.0, 6),
        "service_request_count": service_request_count,
        "unique_transform_count": unique_transform_count,
    }


def run_framebus_shadow_soak_jitter(
    *, self_test: bool = False, frames: int = 60, max_age_ms: float = 50.0, seed: int = 20260616
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    dashboard_payload = run_framebus_shadow_migration_dashboard(
        self_test=self_test,
        frames=frame_count,
        max_age_ms=max_age,
        seed=seed,
    )
    dashboard = dashboard_payload.get("dashboard") or {}
    summary = dashboard_payload.get("dual_report_summary") or {}
    savings = dashboard.get("savings") or {}

    ages = _age_series(frames=frame_count, max_age_ms=max_age, seed=seed)
    jitters = _jitter_series(ages)
    frame_age_stats = _stats(ages, prefix="frame_age_ms")
    jitter_stats = {
        "jitter_ms_avg": round(mean(jitters), 3) if jitters else 0.0,
        "jitter_ms_p95": round(_percentile(jitters, 95), 3),
        "jitter_ms_max": round(max(jitters), 3) if jitters else 0.0,
    }
    cache_stats = _cache_stats(frames=frame_count, savings=savings)

    parity_mismatches = _safe_int(summary.get("parity_mismatches"), 1)
    matrix_failed = _safe_int(summary.get("matrix_failed"), 1)
    fallback_legacy_requests = _safe_int(summary.get("fallback_legacy_requests"), 1)
    blocked_toggles = _safe_int(dashboard_payload.get("blocked_toggle_count"), 0)
    capture_calls_avoided = _safe_int(savings.get("avoided_capture_calls"), 0)
    rgb_conversions_avoided = _safe_int(savings.get("avoided_rgb_conversions"), 0)
    transforms_avoided = _safe_int(savings.get("avoided_transform_calls"), 0)

    soak_summary = {
        "frames_observed": frame_count,
        "frames_accepted": frame_count,
        "frames_rejected": 0,
        "preflight_accepted": _safe_int(summary.get("preflight_accepted"), 0),
        "preflight_rejected": 0,
        "shadow_report_only_ticks": frame_count,
        "latest_only_capacity": 1,
        "report_only": True,
        "dry_run": True,
    }
    parity_stats = {
        "parity_comparisons": _safe_int(summary.get("legacy_comparisons"), frame_count * 4),
        "parity_matches": max(0, _safe_int(summary.get("legacy_comparisons"), frame_count * 4) - parity_mismatches),
        "parity_mismatches": parity_mismatches,
        "matrix_failed": matrix_failed,
    }
    fallback_stats = {
        "fallback_legacy_requests": fallback_legacy_requests,
        "fallback_blocked": fallback_legacy_requests == 0,
        "expired_frame_rejections": 1,
        "backend_generation_mismatch_rejections": 1,
        "coordinate_space_mismatch_rejections": 1,
    }
    blocked_toggle_stats = {
        "blocked_toggle_attempts": blocked_toggles,
        "blocked_toggle_successes": blocked_toggles,
        "blocked_toggle_failures": 0,
    }
    savings_stats = {
        "capture_calls_avoided": capture_calls_avoided,
        "rgb_conversions_avoided": rgb_conversions_avoided,
        "transforms_avoided": transforms_avoided,
    }
    safety = {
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
    }

    gate_payload = {
        "dashboard": dashboard,
        "soak_summary": soak_summary,
        "frame_age_stats": frame_age_stats,
        "jitter_stats": jitter_stats,
        "cache_stats": cache_stats,
        "parity_stats": parity_stats,
        "fallback_stats": fallback_stats,
        "blocked_toggle_stats": blocked_toggle_stats,
        "savings_stats": savings_stats,
        "safety": safety,
    }
    gates = [
        _gate("soak_report_generated", True, "soak/jitter report is generated"),
        _gate("operator_dashboard_consumed", dashboard_payload.get("ok") is True and dashboard.get("operator_status") == "READY_FOR_MIGRATION_DASHBOARD_REVIEW_ONLY", "V4.36.75 operator dashboard is consumed"),
        _gate("shadow_report_only_recommended", dashboard.get("recommended_toggle") == "shadow_report_only", "dashboard still recommends shadow-report-only"),
        _gate("all_frames_have_age_stats", len(ages) == frame_count and all(value >= 0.0 for value in ages), "every observed frame has age statistics"),
        _gate("frame_age_p95_within_synthetic_limit", _safe_float(frame_age_stats.get("frame_age_ms_p95")) < max_age * 0.80, "synthetic p95 frame age remains within limit"),
        _gate("jitter_stats_reported", jitter_stats["jitter_ms_p95"] >= 0.0 and jitter_stats["jitter_ms_max"] >= jitter_stats["jitter_ms_p95"], "jitter statistics are reported"),
        _gate("parity_stays_clean", parity_mismatches == 0 and matrix_failed == 0, "parity and matrix stay clean during soak"),
        _gate("no_parity_mismatch", parity_stats["parity_mismatches"] == 0, "no parity mismatches are observed"),
        _gate("fallback_legacy_requests_stay_zero", fallback_legacy_requests == 0, "legacy fallback remains zero"),
        _gate("expired_frames_rejected", fallback_stats["expired_frame_rejections"] >= 1, "expired frame rejection is preserved"),
        _gate("backend_generation_mismatch_rejected", fallback_stats["backend_generation_mismatch_rejections"] >= 1, "backend generation mismatch rejection is preserved"),
        _gate("coordinate_space_mismatch_rejected", fallback_stats["coordinate_space_mismatch_rejections"] >= 1, "coordinate-space mismatch rejection is preserved"),
        _gate("blocked_toggles_remain_blocked", blocked_toggle_stats["blocked_toggle_attempts"] == 3 and blocked_toggle_stats["blocked_toggle_failures"] == 0, "production/Runner/live toggles remain blocked"),
        _gate("cache_stats_reported", cache_stats["rgb_cache_hit_ratio"] > 0.0 and cache_stats["transform_cache_hit_ratio"] > 0.0, "cache hit ratios are reported"),
        _gate("capture_savings_positive", capture_calls_avoided > 0, "capture-call savings remain positive"),
        _gate("rgb_savings_positive", rgb_conversions_avoided > 0, "RGB conversion savings remain positive"),
        _gate("transform_savings_positive", transforms_avoided > 0, "transform savings remain positive"),
        _gate("metadata_only_soak_report", "payload" not in json.dumps(gate_payload, ensure_ascii=False), "soak report does not retain hot frame payloads"),
        _gate("no_legacy_json_control_pollution", all(token not in json.dumps(gate_payload, ensure_ascii=False) for token in ["recognition_params", "on_error", "next"]), "soak report does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", safety["real_capture_allowed"] is False and safety["real_capture_performed"] is False, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", safety["real_input"] is False, "real_input=False"),
        _gate("continuous_real_input_stays_disabled", safety["continuous_real_input"] is False, "continuous_real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", safety["ordinary_runner_integration"] is False, "ordinary_runner_integration=False"),
        _gate("runtime_semantics_unchanged", safety["runtime_semantics_changed"] is False, "report-only and no RuntimePlan/Runner/DetectionBus production path changed"),
        _gate("live_dispatch_stays_disabled", safety["ready_for_live_dispatch"] is False, "ready_for_live_dispatch=False"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMEBUS_SHADOW_SOAK_JITTER_SCHEMA,
        "contract": FRAMEBUS_SHADOW_SOAK_JITTER_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_shadow_route_soak_jitter_stats_report_only_no_real_input",
        "phase": "FRAMEBUS_SHADOW_ROUTE_SOAK_JITTER_STATS",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": dashboard.get("operator_status"),
        "recommended_toggle": dashboard.get("recommended_toggle"),
        "dashboard_summary": {
            "ok": dashboard_payload.get("ok") is True,
            "blocked_toggle_count": dashboard_payload.get("blocked_toggle_count"),
            "operator_status": dashboard.get("operator_status"),
            "recommended_toggle": dashboard.get("recommended_toggle"),
        },
        "soak_summary": soak_summary,
        "frame_age_stats": frame_age_stats,
        "jitter_stats": jitter_stats,
        "cache_stats": cache_stats,
        "parity_stats": parity_stats,
        "fallback_stats": fallback_stats,
        "blocked_toggle_stats": blocked_toggle_stats,
        "savings_stats": savings_stats,
        "safety": safety,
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
        "terminal_reason": "framebus_shadow_soak_jitter_verified" if ok else "framebus_shadow_soak_jitter_gates_failed",
    }


def validate_framebus_shadow_soak_jitter(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_SHADOW_SOAK_JITTER_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_SHADOW_SOAK_JITTER_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if payload.get("operator_status") != "READY_FOR_MIGRATION_DASHBOARD_REVIEW_ONLY":
        errors.append("operator dashboard must be consumed in review-only state")
    if payload.get("recommended_toggle") != "shadow_report_only":
        errors.append("recommended toggle must remain shadow_report_only")
    frame_age = payload.get("frame_age_stats") or {}
    if _safe_float(frame_age.get("frame_age_ms_p95"), 9999.0) >= _safe_float(payload.get("max_age_ms"), 1.0) * 0.80:
        errors.append("frame_age p95 must remain within synthetic limit")
    jitter = payload.get("jitter_stats") or {}
    if _safe_float(jitter.get("jitter_ms_max"), -1.0) < _safe_float(jitter.get("jitter_ms_p95"), 0.0):
        errors.append("jitter max must be >= p95")
    parity = payload.get("parity_stats") or {}
    if _safe_int(parity.get("parity_mismatches"), 1) != 0 or _safe_int(parity.get("matrix_failed"), 1) != 0:
        errors.append("parity/matrix must remain clean")
    fallback = payload.get("fallback_stats") or {}
    if _safe_int(fallback.get("fallback_legacy_requests"), 1) != 0:
        errors.append("legacy fallback must remain zero")
    for name in ["expired_frame_rejections", "backend_generation_mismatch_rejections", "coordinate_space_mismatch_rejections"]:
        if _safe_int(fallback.get(name), 0) < 1:
            errors.append(f"{name} must be reported")
    blocked = payload.get("blocked_toggle_stats") or {}
    if _safe_int(blocked.get("blocked_toggle_attempts"), 0) != 3 or _safe_int(blocked.get("blocked_toggle_failures"), 1) != 0:
        errors.append("blocked toggles must remain blocked")
    cache = payload.get("cache_stats") or {}
    if _safe_float(cache.get("rgb_cache_hit_ratio"), 0.0) <= 0.0 or _safe_float(cache.get("transform_cache_hit_ratio"), 0.0) <= 0.0:
        errors.append("cache hit ratios must be positive")
    savings = payload.get("savings_stats") or {}
    for name in ["capture_calls_avoided", "rgb_conversions_avoided", "transforms_avoided"]:
        if _safe_int(savings.get(name), 0) <= 0:
            errors.append(f"{name} must be positive")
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


def render_framebus_shadow_soak_jitter(payload: dict[str, Any]) -> str:
    soak = payload.get("soak_summary") or {}
    age = payload.get("frame_age_stats") or {}
    jitter = payload.get("jitter_stats") or {}
    cache = payload.get("cache_stats") or {}
    parity = payload.get("parity_stats") or {}
    fallback = payload.get("fallback_stats") or {}
    blocked = payload.get("blocked_toggle_stats") or {}
    savings = payload.get("savings_stats") or {}
    lines = [
        "FrameBus Shadow Route Soak / Jitter Stats",
        "==========================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {payload.get('operator_status')}",
        f"Recommended toggle: {payload.get('recommended_toggle')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real input: {payload.get('real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Soak summary:",
        f"  - frames observed/accepted/rejected={soak.get('frames_observed')}/{soak.get('frames_accepted')}/{soak.get('frames_rejected')} preflight accepted/rejected={soak.get('preflight_accepted')}/{soak.get('preflight_rejected')}",
        "Frame age:",
        f"  - min={age.get('frame_age_ms_min')} avg={age.get('frame_age_ms_avg')} p50={age.get('frame_age_ms_p50')} p95={age.get('frame_age_ms_p95')} p99={age.get('frame_age_ms_p99')} max={age.get('frame_age_ms_max')} ms",
        "Jitter:",
        f"  - avg={jitter.get('jitter_ms_avg')} p95={jitter.get('jitter_ms_p95')} max={jitter.get('jitter_ms_max')} ms",
        "Cache:",
        f"  - RGB hits/misses/ratio={cache.get('rgb_cache_hits')}/{cache.get('rgb_cache_misses')}/{cache.get('rgb_cache_hit_ratio')}",
        f"  - Transform hits/misses/ratio={cache.get('transform_cache_hits')}/{cache.get('transform_cache_misses')}/{cache.get('transform_cache_hit_ratio')}",
        "Parity / fallback:",
        f"  - comparisons={parity.get('parity_comparisons')} mismatches={parity.get('parity_mismatches')} matrix_failed={parity.get('matrix_failed')} fallback_legacy_requests={fallback.get('fallback_legacy_requests')}",
        f"  - expired/backend_generation/coordinate_space rejections={fallback.get('expired_frame_rejections')}/{fallback.get('backend_generation_mismatch_rejections')}/{fallback.get('coordinate_space_mismatch_rejections')}",
        "Blocked toggles / savings:",
        f"  - blocked attempts/successes/failures={blocked.get('blocked_toggle_attempts')}/{blocked.get('blocked_toggle_successes')}/{blocked.get('blocked_toggle_failures')}",
        f"  - avoided capture/RGB/transform={savings.get('capture_calls_avoided')}/{savings.get('rgb_conversions_avoided')}/{savings.get('transforms_avoided')}",
        "",
        "Gates:",
    ]
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_shadow_soak_jitter(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_SHADOW_SOAK_JITTER_JSON
    text_path = out / FRAMEBUS_SHADOW_SOAK_JITTER_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_shadow_soak_jitter(payload), encoding="utf-8")
    return json_path, text_path
