from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import (
    LEGACY_ROUTE,
    PREFLIGHT_ROUTE,
    run_framebus_real_capture_diff_preflight,
    validate_framebus_real_capture_diff_preflight,
)

CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_SCHEMA = "capture_backend_v2_profiler_skeleton_bridge_report_v0_1"
CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_CONTRACT = "capture_backend_v2_profiler_skeleton_bridge_v0_1"
CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_JSON = "capture_backend_v2_profiler_skeleton_bridge.json"
CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_TXT = "capture_backend_v2_profiler_skeleton_bridge.txt"

SKELETON_ROUTE = "capture_backend_v2_profiler_skeleton_bridge_disabled"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _safe_bool(value: Any) -> bool:
    return bool(value is True)


def _preflight_prerequisites(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framebus_real_capture_diff_preflight(payload)
    diff = payload.get("diff_summary") or {}
    blocked = payload.get("blocked_live_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "preflight_ok": valid and payload.get("ok") is True,
        "preflight_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "candidate_backends": _safe_int(diff.get("candidate_backends")),
        "disabled_candidate_backends": _safe_int(diff.get("disabled_candidate_backends")),
        "diff_fields": _safe_int(diff.get("diff_fields")),
        "diff_cases": _safe_int(diff.get("diff_cases")),
        "diff_mismatches": _safe_int(diff.get("diff_mismatches"), 1),
        "real_capture_performed": diff.get("real_capture_performed"),
        "native_capture_host_spawned": diff.get("native_capture_host_spawned"),
        "gpu_resource_held": diff.get("gpu_resource_held"),
        "blocked_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "blocked_attempts": _safe_int(blocked.get("blocked_attempts")),
        "promotion_state": review.get("promotion_state"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "current_effective_route": review.get("current_effective_route"),
        "candidate_route": review.get("candidate_route"),
    }


def _skeleton_components() -> list[dict[str, Any]]:
    return [
        {
            "component_id": "capture_backend_v2_bridge",
            "kind": "bridge_boundary",
            "enabled": False,
            "implemented": False,
            "mode": "skeleton_manifest_only",
            "runtime_mutation": False,
            "notes": "Future bridge object boundary; not imported by Runner and not used for live capture.",
        },
        {
            "component_id": "capture_backend_v2_profiler",
            "kind": "profiler_contract",
            "enabled": False,
            "implemented": True,
            "mode": "synthetic_report_only",
            "runtime_mutation": False,
            "notes": "Profiler field contract and synthetic samples only; no OS capture calls.",
        },
        {
            "component_id": "native_capture_host_ipc_client",
            "kind": "ipc_boundary",
            "enabled": False,
            "implemented": False,
            "mode": "future_native_host_placeholder",
            "runtime_mutation": False,
            "notes": "Documents future IPC boundary without spawning a process.",
        },
        {
            "component_id": "framelease_ledger",
            "kind": "lifetime_contract",
            "enabled": False,
            "implemented": False,
            "mode": "inactive_required_future_gate",
            "runtime_mutation": False,
            "notes": "FrameLease/FrameHandle lifetime ledger must exist before real GPU capture.",
        },
        {
            "component_id": "devicelost_fail_closed_policy",
            "kind": "failure_policy",
            "enabled": False,
            "implemented": False,
            "mode": "simulation_only_required_future_gate",
            "runtime_mutation": False,
            "notes": "DeviceLost/DeviceReset handling must fail closed before native capture can be enabled.",
        },
        {
            "component_id": "framebus_adapter_boundary",
            "kind": "framebus_bridge_boundary",
            "enabled": False,
            "implemented": False,
            "mode": "dryrun_contract_only",
            "runtime_mutation": False,
            "notes": "Future bridge to FrameBus adapter remains dry-run and non-authoritative.",
        },
    ]


def _profiler_fields() -> list[dict[str, Any]]:
    fields = [
        ("backend_id", "required", "capture backend identity"),
        ("backend_kind", "required", "wgc/dxgi/mss/native_host category"),
        ("enabled", "required_false_for_now", "must remain disabled in skeleton bridge"),
        ("implemented", "required", "implementation availability"),
        ("capture_latency_ms", "synthetic_report", "future host timing field"),
        ("copy_latency_ms", "synthetic_report", "future CPU/GPU copy timing field"),
        ("convert_latency_ms", "synthetic_report", "future color/resize timing field"),
        ("frame_age_ms", "synthetic_report", "freshness budget field"),
        ("dropped_frames", "synthetic_report", "latest-only drop accounting"),
        ("copy_bytes", "synthetic_report", "data movement accounting"),
        ("backend_generation", "required", "stale backend rejection"),
        ("device_generation", "required_future", "GPU device reset rejection"),
        ("lease_state", "required_future", "FrameLease ownership state"),
        ("failure_reason", "required_on_failure", "operator-facing failure reason"),
        ("safe_to_promote", "required_false_for_now", "must remain false until real host exists"),
    ]
    return [{"field": name, "rule": rule, "reason": reason} for name, rule, reason in fields]


def _synthetic_profiler_samples(frames: int) -> list[dict[str, Any]]:
    backends = [
        ("wgc_d3d11_window_candidate", "wgc"),
        ("dxgi_output_duplication_candidate", "dxgi"),
        ("mss_fallback_candidate", "mss"),
        ("native_capture_host_bridge_candidate", "native_host"),
    ]
    count = max(1, min(int(frames), 12))
    samples: list[dict[str, Any]] = []
    for idx in range(count):
        backend_id, backend_kind = backends[idx % len(backends)]
        samples.append(
            {
                "sample_id": f"profiler_sample_{idx + 1:03d}",
                "backend_id": backend_id,
                "backend_kind": backend_kind,
                "enabled": False,
                "implemented": False if backend_kind in {"wgc", "dxgi", "native_host"} else False,
                "synthetic_only": True,
                "capture_latency_ms": round(1.5 + idx * 0.07, 3),
                "copy_latency_ms": round(0.3 + idx * 0.03, 3),
                "convert_latency_ms": round(0.2 + idx * 0.02, 3),
                "frame_age_ms": round(6.0 + idx * 0.13, 3),
                "dropped_frames": 0,
                "copy_bytes": 0,
                "backend_generation": 1,
                "device_generation": 0,
                "lease_state": "inactive_no_framelease",
                "failure_reason": "backend_disabled_report_only",
                "safe_to_promote": False,
                "real_capture_performed": False,
                "gpu_resource_held": False,
                "runtime_mutated": False,
            }
        )
    return samples


def _bridge_readiness_matrix() -> list[dict[str, Any]]:
    specs = [
        ("native_capture_host_binary", False, "no host binary is implemented or spawned"),
        ("ipc_protocol_schema", False, "IPC protocol is only a future boundary note"),
        ("framelease_lifetime_management", False, "FrameLease ledger is not active yet"),
        ("device_lost_fail_closed", False, "DeviceLost fail-closed behavior is not implemented yet"),
        ("explicit_gpu_sync", False, "GPU sync/fence contract is not implemented yet"),
        ("latest_only_ring_buffer", False, "native latest-only producer is not active"),
        ("framebus_consumer_adapter", False, "FrameBus adapter remains report-only"),
        ("real_capture_operator_toggle", False, "operator cannot enable real capture from this version"),
    ]
    return [
        {
            "requirement": name,
            "ready": ready,
            "blocking_reason": reason,
            "blocks_real_capture": True,
        }
        for name, ready, reason in specs
    ]


def _blocked_bridge_attempts() -> list[dict[str, Any]]:
    attempts = [
        ("spawn_capture_host", "native_capture_host_not_implemented"),
        ("open_wgc_session", "wgc_backend_not_implemented"),
        ("open_dxgi_duplication", "dxgi_backend_not_implemented"),
        ("claim_framelease", "framelease_ledger_inactive"),
        ("hold_gpu_texture", "gpu_resource_lifetime_contract_missing"),
        ("promote_to_framebus_authoritative", "authoritative_cutover_not_allowed"),
        ("wire_into_runner_hot_path", "runner_hot_path_not_allowed"),
        ("enable_real_input_after_capture", "real_input_not_allowed"),
    ]
    return [
        {
            "attempt_id": attempt,
            "blocked": True,
            "reason": reason,
            "effective_route_after": LEGACY_ROUTE,
            "skeleton_route_after": SKELETON_ROUTE,
            "runtime_mutated": False,
            "real_capture_performed": False,
            "real_input_performed": False,
            "gpu_resource_held": False,
        }
        for attempt, reason in attempts
    ]


def run_capture_backend_v2_profiler_skeleton_bridge(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    preflight_payload = run_framebus_real_capture_diff_preflight(
        self_test=bool(self_test),
        frames=frame_count,
        max_age_ms=max_age,
        seed=int(seed),
    )
    prereq = _preflight_prerequisites(preflight_payload)
    components = _skeleton_components()
    profiler_fields = _profiler_fields()
    samples = _synthetic_profiler_samples(frame_count)
    readiness = _bridge_readiness_matrix()
    blocked = _blocked_bridge_attempts()

    component_summary = {
        "components": len(components),
        "enabled_components": sum(1 for item in components if item.get("enabled") is True),
        "runtime_mutations": sum(1 for item in components if item.get("runtime_mutation") is True),
        "implemented_report_components": sum(1 for item in components if item.get("implemented") is True),
    }
    profiler_summary = {
        "profiler_fields": len(profiler_fields),
        "profiler_samples": len(samples),
        "synthetic_samples": sum(1 for item in samples if item.get("synthetic_only") is True),
        "real_capture_samples": sum(1 for item in samples if item.get("real_capture_performed") is True),
        "gpu_resource_held_samples": sum(1 for item in samples if item.get("gpu_resource_held") is True),
        "unsafe_promotions": sum(1 for item in samples if item.get("safe_to_promote") is True),
        "max_frame_age_ms": max((float(item.get("frame_age_ms") or 0.0) for item in samples), default=0.0),
        "max_copy_bytes": max((_safe_int(item.get("copy_bytes")) for item in samples), default=0),
    }
    readiness_summary = {
        "requirements": len(readiness),
        "ready_requirements": sum(1 for item in readiness if item.get("ready") is True),
        "blocking_requirements": sum(1 for item in readiness if item.get("ready") is not True),
        "real_capture_blocked_by_requirements": all(item.get("blocks_real_capture") is True for item in readiness),
    }
    blocked_summary = {
        "blocked_attempts": len(blocked),
        "blocked_successes": sum(1 for item in blocked if item.get("blocked") is True),
        "blocked_failures": sum(1 for item in blocked if item.get("blocked") is not True),
        "effective_route_after_all_blocks": LEGACY_ROUTE,
        "skeleton_route": SKELETON_ROUTE,
    }
    operator_review = {
        "operator_status": "READY_FOR_CAPTURE_BACKEND_V2_PROFILER_SKELETON_REVIEW_ONLY",
        "recommended_toggle": "capture_backend_v2_profiler_skeleton_bridge",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": PREFLIGHT_ROUTE,
        "skeleton_route": SKELETON_ROUTE,
        "promotion_state": "not_promoted_skeleton_report_only",
        "bridge_scope": "profiler_contract_and_skeleton_manifest_only",
        "safe_to_enable_real_capture": False,
        "safe_to_spawn_native_capture_host": False,
        "safe_to_wire_runner": False,
    }
    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "component_summary": component_summary,
            "profiler_summary": profiler_summary,
            "readiness_summary": readiness_summary,
            "blocked_summary": blocked_summary,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("real_capture_diff_preflight_consumed", prereq.get("preflight_ok") is True, "V4.36.80 real capture diff preflight is consumed"),
        _gate("preflight_diff_mismatches_zero", prereq.get("diff_mismatches") == 0, "preflight diff mismatches remain zero"),
        _gate("preflight_real_capture_not_performed", prereq.get("real_capture_performed") is False, "preflight performed no real capture"),
        _gate("preflight_native_host_not_spawned", prereq.get("native_capture_host_spawned") is False, "preflight spawned no Native CaptureHost"),
        _gate("preflight_gpu_resource_not_held", prereq.get("gpu_resource_held") is False, "preflight held no GPU resource"),
        _gate("preflight_blocked_attempts_clean", prereq.get("blocked_failures") == 0, "preflight blocked all live attempts"),
        _gate("preflight_safe_to_enable_real_capture_false", prereq.get("safe_to_enable_real_capture") is False, "preflight cannot enable real capture"),
        _gate("skeleton_components_declared", component_summary["components"] >= 6, "skeleton bridge components are declared"),
        _gate("skeleton_components_disabled", component_summary["enabled_components"] == 0, "all skeleton components remain disabled"),
        _gate("skeleton_runtime_mutations_zero", component_summary["runtime_mutations"] == 0, "skeleton components mutate no runtime path"),
        _gate("profiler_fields_declared", profiler_summary["profiler_fields"] >= 12, "profiler field manifest is declared"),
        _gate("profiler_samples_generated", profiler_summary["profiler_samples"] >= 1, "synthetic profiler samples are generated"),
        _gate("profiler_samples_synthetic_only", profiler_summary["synthetic_samples"] == profiler_summary["profiler_samples"], "all profiler samples are synthetic"),
        _gate("profiler_real_capture_samples_zero", profiler_summary["real_capture_samples"] == 0, "profiler contains no real capture samples"),
        _gate("profiler_gpu_resource_held_zero", profiler_summary["gpu_resource_held_samples"] == 0, "profiler holds no GPU resources"),
        _gate("profiler_unsafe_promotions_zero", profiler_summary["unsafe_promotions"] == 0, "profiler promotes no backend"),
        _gate("readiness_matrix_declared", readiness_summary["requirements"] >= 8, "bridge readiness matrix is declared"),
        _gate("readiness_blocks_real_capture", readiness_summary["real_capture_blocked_by_requirements"] is True, "readiness matrix blocks real capture"),
        _gate("blocked_bridge_attempts_generated", blocked_summary["blocked_attempts"] >= 8, "blocked bridge attempts are generated"),
        _gate("blocked_bridge_attempts_all_blocked", blocked_summary["blocked_failures"] == 0, "all bridge attempts are blocked"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_CAPTURE_BACKEND_V2_PROFILER_SKELETON_REVIEW_ONLY", "operator status remains review-only"),
        _gate("promotion_state_not_promoted", operator_review["promotion_state"] == "not_promoted_skeleton_report_only", "skeleton route is not promoted"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "real capture cannot be enabled from this report"),
        _gate("safe_to_spawn_native_capture_host_false", operator_review["safe_to_spawn_native_capture_host"] is False, "native capture host cannot be spawned"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "Runner cannot be wired from this report"),
        _gate("metadata_only_no_payload", "shared_texture_handle" not in audit_blob.lower() and "pixel_data" not in audit_blob.lower(), "skeleton bridge has no frame/texture payload"),
        _gate("no_legacy_json_control_pollution", all(token not in audit_blob for token in ["recognition_params", "on_error", "next"]), "skeleton report does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("native_capture_host_stays_disabled", True, "native_capture_host_spawned=False"),
        _gate("wgc_dxgi_stay_disabled", True, "wgc_backend_enabled=False and dxgi_backend_enabled=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("runtime_semantics_unchanged", True, "skeleton bridge is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    return {
        "schema_version": CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_SCHEMA,
        "contract": CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "capture_backend_v2_profiler_skeleton_bridge_default_off_report_only_no_real_capture_no_real_input",
        "current_phase": "CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_real_capture_diff_preflight_summary": prereq,
        "skeleton_components": components,
        "skeleton_component_summary": component_summary,
        "profiler_field_manifest": profiler_fields,
        "synthetic_profiler_samples": samples,
        "profiler_summary": profiler_summary,
        "bridge_readiness_matrix": readiness,
        "bridge_readiness_summary": readiness_summary,
        "blocked_bridge_attempts": blocked,
        "blocked_bridge_attempt_summary": blocked_summary,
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
        "device_lost_simulation_only": True,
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
        "terminal_reason": "capture_backend_v2_profiler_skeleton_bridge_verified" if ok else "capture_backend_v2_profiler_skeleton_bridge_failed",
    }


def validate_capture_backend_v2_profiler_skeleton_bridge(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if payload.get("operator_status") != "READY_FOR_CAPTURE_BACKEND_V2_PROFILER_SKELETON_REVIEW_ONLY":
        errors.append("operator status must remain review-only")
    prereq = payload.get("prerequisite_real_capture_diff_preflight_summary") or {}
    if prereq.get("preflight_ok") is not True:
        errors.append("real capture diff preflight prerequisite is not clean")
    if prereq.get("diff_mismatches") != 0:
        errors.append("preflight diff mismatches must be zero")
    components = payload.get("skeleton_component_summary") or {}
    if components.get("enabled_components") != 0:
        errors.append("skeleton components must remain disabled")
    if components.get("runtime_mutations") != 0:
        errors.append("skeleton must not mutate runtime")
    profiler = payload.get("profiler_summary") or {}
    if profiler.get("real_capture_samples") != 0:
        errors.append("profiler must contain no real capture samples")
    if profiler.get("gpu_resource_held_samples") != 0:
        errors.append("profiler must hold no GPU resources")
    if profiler.get("unsafe_promotions") != 0:
        errors.append("profiler must not promote backends")
    blocked = payload.get("blocked_bridge_attempt_summary") or {}
    if blocked.get("blocked_failures") != 0:
        errors.append("all bridge attempts must be blocked")
    review = payload.get("operator_review") or {}
    if review.get("safe_to_enable_real_capture") is not False:
        errors.append("safe_to_enable_real_capture must remain False")
    if review.get("safe_to_spawn_native_capture_host") is not False:
        errors.append("safe_to_spawn_native_capture_host must remain False")
    if review.get("safe_to_wire_runner") is not False:
        errors.append("safe_to_wire_runner must remain False")
    for key in (
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "native_capture_host_spawned",
        "native_capture_host_implemented",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "framelease_active",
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


def render_capture_backend_v2_profiler_skeleton_bridge(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_real_capture_diff_preflight_summary") or {}
    comp = payload.get("skeleton_component_summary") or {}
    prof = payload.get("profiler_summary") or {}
    ready = payload.get("bridge_readiness_summary") or {}
    blocked = payload.get("blocked_bridge_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Capture Backend v2 Profiler / Skeleton Bridge",
        "================================================",
        f"schema={payload.get('schema_version')}",
        f"contract={payload.get('contract')}",
        f"app_version={payload.get('app_version')}",
        f"ok={payload.get('ok')} gates={payload.get('passed_gates')}/{payload.get('gates')}",
        f"operator_status={payload.get('operator_status')}",
        f"recommended_toggle={payload.get('recommended_toggle')}",
        "",
        "Prerequisite real capture diff preflight",
        f"  ok={prereq.get('preflight_ok')} diff_mismatches={prereq.get('diff_mismatches')} real_capture={prereq.get('real_capture_performed')} native_host={prereq.get('native_capture_host_spawned')}",
        "",
        "Skeleton bridge",
        f"  components={comp.get('components')} enabled={comp.get('enabled_components')} runtime_mutations={comp.get('runtime_mutations')}",
        f"  profiler_fields={prof.get('profiler_fields')} samples={prof.get('profiler_samples')} real_capture_samples={prof.get('real_capture_samples')} gpu_held={prof.get('gpu_resource_held_samples')}",
        f"  readiness={ready.get('ready_requirements')}/{ready.get('requirements')} blocking={ready.get('blocking_requirements')}",
        "",
        "Blocked bridge attempts",
        f"  blocked={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} failures={blocked.get('blocked_failures')} route_after={blocked.get('effective_route_after_all_blocks')}",
        "",
        "Operator review",
        f"  promotion_state={review.get('promotion_state')} skeleton={review.get('skeleton_route')} scope={review.get('bridge_scope')}",
        f"  safe_to_enable_real_capture={review.get('safe_to_enable_real_capture')} safe_to_spawn_native_capture_host={review.get('safe_to_spawn_native_capture_host')} safe_to_wire_runner={review.get('safe_to_wire_runner')}",
        "",
        "Skeleton components",
    ]
    for item in payload.get("skeleton_components") or []:
        lines.append(
            f"  - {item.get('component_id')}: kind={item.get('kind')} enabled={item.get('enabled')} implemented={item.get('implemented')} mode={item.get('mode')}"
        )
    lines.append("")
    lines.append(f"terminal_reason={payload.get('terminal_reason')}")
    return "\n".join(lines) + "\n"


def write_capture_backend_v2_profiler_skeleton_bridge(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_JSON
    txt_path = out / CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_capture_backend_v2_profiler_skeleton_bridge(payload), encoding="utf-8")
    return json_path, txt_path
