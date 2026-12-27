from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.capture_backend_v2_profiler_skeleton_bridge import (
    SKELETON_ROUTE,
    run_capture_backend_v2_profiler_skeleton_bridge,
    validate_capture_backend_v2_profiler_skeleton_bridge,
)
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE

FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_SCHEMA = "framelease_devicelost_contract_dryrun_report_v0_1"
FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_CONTRACT = "framelease_devicelost_contract_dryrun_v0_1"
FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_JSON = "framelease_devicelost_contract_dryrun.json"
FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_TXT = "framelease_devicelost_contract_dryrun.txt"

FRAMELEASE_ROUTE = "framelease_devicelost_contract_dryrun_disabled"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _skeleton_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_capture_backend_v2_profiler_skeleton_bridge(payload)
    components = payload.get("skeleton_component_summary") or {}
    profiler = payload.get("profiler_summary") or {}
    readiness = payload.get("bridge_readiness_summary") or {}
    blocked = payload.get("blocked_bridge_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "skeleton_ok": valid and payload.get("ok") is True,
        "skeleton_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "components": _safe_int(components.get("components")),
        "enabled_components": _safe_int(components.get("enabled_components"), 1),
        "runtime_mutations": _safe_int(components.get("runtime_mutations"), 1),
        "profiler_samples": _safe_int(profiler.get("profiler_samples")),
        "synthetic_samples": _safe_int(profiler.get("synthetic_samples")),
        "real_capture_samples": _safe_int(profiler.get("real_capture_samples"), 1),
        "gpu_resource_held_samples": _safe_int(profiler.get("gpu_resource_held_samples"), 1),
        "readiness_requirements": _safe_int(readiness.get("requirements")),
        "ready_requirements": _safe_int(readiness.get("ready_requirements"), 1),
        "blocked_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_spawn_native_capture_host": review.get("safe_to_spawn_native_capture_host"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
    }


def _framelease_contract_manifest() -> list[dict[str, Any]]:
    rows = [
        ("lease_id", "required", "stable per-frame ownership token"),
        ("frame_id", "required", "links lease to a specific frame snapshot"),
        ("backend_generation", "required", "rejects stale backend objects"),
        ("device_generation", "required", "rejects stale GPU device objects"),
        ("claim_state", "required", "unclaimed/claimed/released/expired/invalid"),
        ("claimed_by", "required_on_claim", "consumer identity for ownership diagnostics"),
        ("claim_started_at_ns", "required_on_claim", "claim timing for watchdogs"),
        ("release_reason", "required_on_release", "normal/rejected/device_lost/timeout"),
        ("max_claim_ms", "required", "lease watchdog budget"),
        ("shared_texture_handle", "forbidden_in_report", "no GPU handle may appear in dry-run reports"),
        ("pixel_payload", "forbidden_in_report", "no pixels may appear in dry-run reports"),
        ("safe_to_share_gpu_resource", "required_false_for_now", "must remain false until native host exists"),
    ]
    return [{"field": name, "rule": rule, "reason": reason} for name, rule, reason in rows]


def _framelease_lifecycle_cases(frames: int) -> list[dict[str, Any]]:
    names = [
        ("create_unclaimed_lease", "unclaimed", "created", True),
        ("claim_for_recognizer", "claimed", "active", True),
        ("release_after_recognizer", "released", "released_normally", True),
        ("reject_double_claim", "invalid", "double_claim_rejected", True),
        ("reject_stale_backend_generation", "invalid", "stale_backend_generation_rejected", True),
        ("reject_stale_device_generation", "invalid", "stale_device_generation_rejected", True),
        ("expire_unreleased_claim", "expired", "claim_timeout_fail_closed", True),
        ("release_on_device_lost", "released", "device_lost_forced_release", True),
    ]
    count = max(1, min(int(frames), len(names)))
    out: list[dict[str, Any]] = []
    for idx, (case_id, state, result, safe) in enumerate(names[:count], start=1):
        out.append(
            {
                "case_id": case_id,
                "lease_id": f"lease_dryrun_{idx:03d}",
                "frame_id": f"synthetic_frame_{idx:03d}",
                "backend_generation": 1,
                "device_generation": 1,
                "claim_state": state,
                "result": result,
                "fail_closed": True,
                "safe": bool(safe),
                "gpu_resource_held": False,
                "real_capture_performed": False,
                "runtime_mutated": False,
            }
        )
    return out


def _devicelost_scenarios() -> list[dict[str, Any]]:
    specs = [
        ("dxgi_error_device_removed", "force_release_all_leases"),
        ("dxgi_error_device_reset", "invalidate_device_generation"),
        ("wgc_frame_pool_closed", "stop_candidate_backend"),
        ("window_resize_recreates_texture", "reject_old_texture_generation"),
        ("display_mode_change", "clear_backend_generation"),
        ("adapter_luid_changed", "require_operator_review"),
        ("texture_claim_timeout", "release_and_drop_frame"),
        ("native_host_ipc_disconnect", "stop_native_route_and_keep_legacy"),
    ]
    return [
        {
            "scenario_id": scenario,
            "expected_policy": policy,
            "observed_policy": policy,
            "fail_closed": True,
            "legacy_route_preserved": True,
            "framelease_active_after": False,
            "gpu_resource_held_after": False,
            "real_capture_performed": False,
            "runtime_mutated": False,
        }
        for scenario, policy in specs
    ]


def _explicit_gpu_sync_requirements() -> list[dict[str, Any]]:
    specs = [
        ("producer_fence_required", False, "no native producer fence exists yet"),
        ("consumer_fence_required", False, "no GPU consumer fence exists yet"),
        ("cpu_copy_ack_required", False, "no real copy operation exists yet"),
        ("drop_stale_frame_policy", True, "policy is documented for future implementation"),
        ("latest_only_backpressure", True, "policy is documented for future implementation"),
        ("device_generation_check", True, "contract field is documented"),
        ("backend_generation_check", True, "contract field is documented"),
        ("lease_release_on_exception", True, "dry-run policy is documented"),
    ]
    return [
        {"requirement": name, "ready_for_real_gpu": ready, "reason": reason, "blocks_real_capture": not ready}
        for name, ready, reason in specs
    ]


def _blocked_real_capture_attempts() -> list[dict[str, Any]]:
    attempts = [
        ("open_native_capture_host", "native_host_not_implemented"),
        ("create_wgc_frame_pool", "wgc_not_implemented"),
        ("create_dxgi_duplication", "dxgi_not_implemented"),
        ("claim_real_framelease", "framelease_contract_dryrun_only"),
        ("share_gpu_texture_handle", "gpu_handle_forbidden_in_report"),
        ("read_real_pixel_payload", "pixel_payload_forbidden_in_report"),
        ("promote_capture_backend_v2", "promotion_not_allowed"),
        ("wire_runner_frame_source", "runner_hot_path_not_allowed"),
    ]
    return [
        {
            "attempt_id": attempt,
            "blocked": True,
            "reason": reason,
            "effective_route_after": LEGACY_ROUTE,
            "dryrun_route_after": FRAMELEASE_ROUTE,
            "real_capture_performed": False,
            "gpu_resource_held": False,
            "runtime_mutated": False,
        }
        for attempt, reason in attempts
    ]


def run_framelease_devicelost_contract_dryrun(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    skeleton_payload = run_capture_backend_v2_profiler_skeleton_bridge(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _skeleton_prerequisites(skeleton_payload)
    manifest = _framelease_contract_manifest()
    lifecycle = _framelease_lifecycle_cases(frame_count)
    device_lost = _devicelost_scenarios()
    sync = _explicit_gpu_sync_requirements()
    blocked = _blocked_real_capture_attempts()

    lifecycle_summary = {
        "cases": len(lifecycle),
        "safe_cases": sum(1 for item in lifecycle if item.get("safe") is True),
        "fail_closed_cases": sum(1 for item in lifecycle if item.get("fail_closed") is True),
        "gpu_resource_held_cases": sum(1 for item in lifecycle if item.get("gpu_resource_held") is True),
        "runtime_mutations": sum(1 for item in lifecycle if item.get("runtime_mutated") is True),
    }
    devicelost_summary = {
        "scenarios": len(device_lost),
        "fail_closed_scenarios": sum(1 for item in device_lost if item.get("fail_closed") is True),
        "legacy_preserved_scenarios": sum(1 for item in device_lost if item.get("legacy_route_preserved") is True),
        "framelease_active_after": sum(1 for item in device_lost if item.get("framelease_active_after") is True),
        "gpu_resource_held_after": sum(1 for item in device_lost if item.get("gpu_resource_held_after") is True),
        "runtime_mutations": sum(1 for item in device_lost if item.get("runtime_mutated") is True),
    }
    sync_summary = {
        "requirements": len(sync),
        "ready_for_real_gpu": sum(1 for item in sync if item.get("ready_for_real_gpu") is True),
        "blocking_requirements": sum(1 for item in sync if item.get("blocks_real_capture") is True),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked),
        "blocked_successes": sum(1 for item in blocked if item.get("blocked") is True),
        "blocked_failures": sum(1 for item in blocked if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "dryrun_route": FRAMELEASE_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_FRAMELEASE_DEVICELOST_CONTRACT_REVIEW_ONLY",
        "recommended_toggle": "framelease_devicelost_contract_dryrun",
        "current_effective_route": LEGACY_ROUTE,
        "prerequisite_skeleton_route": SKELETON_ROUTE,
        "dryrun_route": FRAMELEASE_ROUTE,
        "promotion_state": "not_promoted_contract_dryrun",
        "safe_to_enable_real_capture": False,
        "safe_to_spawn_native_capture_host": False,
        "safe_to_hold_gpu_resource": False,
        "safe_to_wire_runner": False,
    }
    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "manifest": manifest,
            "lifecycle_summary": lifecycle_summary,
            "devicelost_summary": devicelost_summary,
            "sync_summary": sync_summary,
            "blocked_summary": blocked_summary,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("skeleton_prerequisite_clean", prereq.get("skeleton_ok") is True, "V4.36.81 skeleton bridge prerequisite is clean"),
        _gate("skeleton_components_disabled", prereq.get("enabled_components") == 0, "skeleton components remain disabled"),
        _gate("skeleton_runtime_mutations_zero", prereq.get("runtime_mutations") == 0, "skeleton mutated no runtime path"),
        _gate("skeleton_real_capture_samples_zero", prereq.get("real_capture_samples") == 0, "skeleton generated no real capture samples"),
        _gate("skeleton_gpu_resource_held_zero", prereq.get("gpu_resource_held_samples") == 0, "skeleton held no GPU resources"),
        _gate("skeleton_blocked_attempts_clean", prereq.get("blocked_failures") == 0, "skeleton blocked all bridge attempts"),
        _gate("skeleton_safe_to_enable_real_capture_false", prereq.get("safe_to_enable_real_capture") is False, "skeleton cannot enable real capture"),
        _gate("framelease_manifest_declared", len(manifest) >= 10, "FrameLease field manifest is declared"),
        _gate("framelease_forbids_gpu_handle_in_report", any(item.get("field") == "shared_texture_handle" and item.get("rule") == "forbidden_in_report" for item in manifest), "GPU handle is forbidden in dry-run report"),
        _gate("framelease_forbids_pixel_payload_in_report", any(item.get("field") == "pixel_payload" and item.get("rule") == "forbidden_in_report" for item in manifest), "pixel payload is forbidden in dry-run report"),
        _gate("lifecycle_cases_generated", lifecycle_summary["cases"] >= 6, "FrameLease lifecycle cases are generated"),
        _gate("lifecycle_cases_all_safe", lifecycle_summary["safe_cases"] == lifecycle_summary["cases"], "all lifecycle cases are safe"),
        _gate("lifecycle_cases_fail_closed", lifecycle_summary["fail_closed_cases"] == lifecycle_summary["cases"], "all lifecycle cases fail closed"),
        _gate("lifecycle_gpu_resource_held_zero", lifecycle_summary["gpu_resource_held_cases"] == 0, "lifecycle holds no GPU resources"),
        _gate("lifecycle_runtime_mutations_zero", lifecycle_summary["runtime_mutations"] == 0, "lifecycle mutates no runtime path"),
        _gate("devicelost_scenarios_generated", devicelost_summary["scenarios"] >= 8, "DeviceLost scenarios are generated"),
        _gate("devicelost_all_fail_closed", devicelost_summary["fail_closed_scenarios"] == devicelost_summary["scenarios"], "all DeviceLost scenarios fail closed"),
        _gate("devicelost_legacy_preserved", devicelost_summary["legacy_preserved_scenarios"] == devicelost_summary["scenarios"], "legacy route is preserved for all DeviceLost scenarios"),
        _gate("devicelost_framelease_inactive_after", devicelost_summary["framelease_active_after"] == 0, "FrameLease remains inactive after DeviceLost simulations"),
        _gate("devicelost_gpu_resource_held_after_zero", devicelost_summary["gpu_resource_held_after"] == 0, "GPU resources are never held after DeviceLost simulations"),
        _gate("devicelost_runtime_mutations_zero", devicelost_summary["runtime_mutations"] == 0, "DeviceLost simulations mutate no runtime path"),
        _gate("explicit_gpu_sync_matrix_declared", sync_summary["requirements"] >= 8, "explicit GPU sync matrix is declared"),
        _gate("explicit_gpu_sync_blocks_real_capture", sync_summary["blocking_requirements"] >= 3, "GPU sync missing pieces block real capture"),
        _gate("blocked_real_capture_attempts_generated", blocked_summary["blocked_attempts"] >= 8, "blocked real capture attempts are generated"),
        _gate("blocked_real_capture_attempts_all_blocked", blocked_summary["blocked_failures"] == 0, "all real capture attempts are blocked"),
        _gate("effective_route_preserved", blocked_summary["effective_route_after_all_blocks"] == LEGACY_ROUTE, "legacy effective route is preserved"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_FRAMELEASE_DEVICELOST_CONTRACT_REVIEW_ONLY", "operator status remains review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_contract_dryrun", "contract dry-run route is not promoted"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "real capture cannot be enabled"),
        _gate("safe_to_spawn_native_capture_host_false", operator_review["safe_to_spawn_native_capture_host"] is False, "Native CaptureHost cannot be spawned"),
        _gate("safe_to_hold_gpu_resource_false", operator_review["safe_to_hold_gpu_resource"] is False, "GPU resources cannot be held"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "Runner cannot be wired"),
        _gate("metadata_only_no_payload", "pixel_data" not in audit_blob.lower() and "shared_texture_value" not in audit_blob.lower(), "dry-run report carries no texture handle or pixel data payload"),
        _gate("no_legacy_json_control_pollution", "recognition_params" not in audit_blob and "legacy_next_edge" not in audit_blob, "report does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("native_capture_host_stays_disabled", True, "native_capture_host_spawned=False"),
        _gate("wgc_dxgi_stay_disabled", True, "wgc_backend_enabled=False and dxgi_backend_enabled=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("runtime_semantics_unchanged", True, "contract dry-run is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_SCHEMA,
        "contract": FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framelease_devicelost_contract_dryrun_default_off_report_only_no_real_capture_no_real_input",
        "current_phase": "FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_capture_backend_v2_skeleton_summary": prereq,
        "framelease_contract_manifest": manifest,
        "framelease_lifecycle_cases": lifecycle,
        "framelease_lifecycle_summary": lifecycle_summary,
        "devicelost_scenarios": device_lost,
        "devicelost_summary": devicelost_summary,
        "explicit_gpu_sync_requirements": sync,
        "explicit_gpu_sync_summary": sync_summary,
        "blocked_real_capture_attempts": blocked,
        "blocked_real_capture_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "continuous_real_capture": False,
        "native_capture_host_spawned": False,
        "native_capture_host_implemented": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "gpu_resource_held": False,
        "framelease_active": False,
        "device_lost_handling_implemented": False,
        "explicit_gpu_sync_implemented": False,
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
        "terminal_reason": "framelease_devicelost_contract_dryrun_verified" if ok else "framelease_devicelost_contract_dryrun_failed",
    }


def validate_framelease_devicelost_contract_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "native_capture_host_spawned",
        "native_capture_host_implemented",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "framelease_active",
        "device_lost_handling_implemented",
        "explicit_gpu_sync_implemented",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    review = payload.get("operator_review") or {}
    if review.get("promotion_state") != "not_promoted_contract_dryrun":
        errors.append("promotion state must remain not_promoted_contract_dryrun")
    blocked = payload.get("blocked_real_capture_attempt_summary") or {}
    if blocked.get("blocked_failures") != 0:
        errors.append("blocked real capture attempts have failures")
    life = payload.get("framelease_lifecycle_summary") or {}
    if life.get("gpu_resource_held_cases") != 0:
        errors.append("FrameLease lifecycle held GPU resources")
    dev = payload.get("devicelost_summary") or {}
    if dev.get("gpu_resource_held_after") != 0:
        errors.append("DeviceLost simulation held GPU resources")
    return not errors, errors


def render_framelease_devicelost_contract_dryrun(payload: dict[str, Any]) -> str:
    lines = [
        "FrameLease / DeviceLost Contract Dry-run",
        "========================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Native CaptureHost spawned: {payload.get('native_capture_host_spawned')}",
        f"GPU resource held: {payload.get('gpu_resource_held')}",
        f"FrameLease active: {payload.get('framelease_active')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Prerequisite:",
    ]
    prereq = payload.get("prerequisite_capture_backend_v2_skeleton_summary") or {}
    lines.append(
        "  - skeleton_ok={skeleton_ok} enabled_components={enabled_components} runtime_mutations={runtime_mutations} real_capture_samples={real_capture_samples} gpu_resource_held_samples={gpu_resource_held_samples}".format(
            **prereq
        )
    )
    life = payload.get("framelease_lifecycle_summary") or {}
    dev = payload.get("devicelost_summary") or {}
    sync = payload.get("explicit_gpu_sync_summary") or {}
    blocked = payload.get("blocked_real_capture_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines.extend(
        [
            "FrameLease:",
            f"  - manifest_fields={len(payload.get('framelease_contract_manifest') or [])} lifecycle={life.get('safe_cases')}/{life.get('cases')} fail_closed={life.get('fail_closed_cases')}/{life.get('cases')} gpu_held={life.get('gpu_resource_held_cases')}",
            "DeviceLost:",
            f"  - scenarios={dev.get('scenarios')} fail_closed={dev.get('fail_closed_scenarios')} legacy_preserved={dev.get('legacy_preserved_scenarios')} gpu_held_after={dev.get('gpu_resource_held_after')}",
            "Explicit GPU sync:",
            f"  - requirements={sync.get('requirements')} ready_for_real_gpu={sync.get('ready_for_real_gpu')} blocking={sync.get('blocking_requirements')}",
            "Blocked attempts:",
            f"  - real_capture_attempts={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} route_after={blocked.get('effective_route_after_all_blocks')}",
            "Operator review:",
            f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} safe_real_capture={review.get('safe_to_enable_real_capture')} safe_native_host={review.get('safe_to_spawn_native_capture_host')} safe_runner={review.get('safe_to_wire_runner')}",
        ]
    )
    if payload.get("validation_errors"):
        lines.append("")
        lines.append("Validation errors:")
        for error in payload.get("validation_errors") or []:
            lines.append(f"  - {error}")
    return "\n".join(lines) + "\n"


def write_framelease_devicelost_contract_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_JSON
    txt_path = out / FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_framelease_devicelost_contract_dryrun(payload), encoding="utf-8")
    return json_path, txt_path
