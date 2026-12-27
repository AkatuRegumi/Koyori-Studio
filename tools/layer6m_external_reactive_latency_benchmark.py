from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.canonical_application_run_service import (  # noqa: E402
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.services.window_service import WindowService  # noqa: E402

HOST_TITLE = "Automation Studio Layer 6M External Reactive Latency Benchmark"
HOST_EXE = ROOT / "native" / "reactive_latency_benchmark_host" / "bin" / "Release" / "automation_reactive_latency_benchmark_host.exe"
WGC_HOST_EXE = ROOT / "native" / "capture_host_wgc_gpu" / "bin" / "Release" / "automation_capture_host_wgc_gpu.exe"
TIER_A_PROJECT = ROOT / "examples" / "layer6m_tier_a_reflex_skeleton_wgc.blueprint_v2.json"
TIER_C_PROJECT = ROOT / "examples" / "layer6m_tier_c_full_6l_preemption_wgc.blueprint_v2.json"
RUNS_DIR = ROOT / "runs" / "latest" / "layer6m_external_reactive_latency"
ARM_PHRASE = "ARM LAYER6M REAL INPUT"


def nearest_rank(values: Iterable[float], percentile: float) -> float | None:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    rank = max(1, int(math.ceil((float(percentile) / 100.0) * len(ordered))))
    return ordered[min(len(ordered) - 1, rank - 1)]


def distribution(values: Iterable[float], *, include_p90: bool = True) -> dict[str, Any]:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        payload: dict[str, Any] = {"count": 0, "p50": None, "p95": None, "p99": None, "max": None}
        if include_p90:
            payload["p90"] = None
        return payload
    payload = {
        "count": len(ordered),
        "p50": nearest_rank(ordered, 50),
        "p95": nearest_rank(ordered, 95),
        "p99": nearest_rank(ordered, 99),
        "max": max(ordered),
    }
    if include_p90:
        payload["p90"] = nearest_rank(ordered, 90)
    return payload


def _thaw(value: Any) -> Any:
    if is_dataclass(value):
        return _thaw(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        if all(isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str) for item in value):
            return {str(key): _thaw(item) for key, item in value}
        return [_thaw(item) for item in value]
    if isinstance(value, list):
        return [_thaw(item) for item in value]
    return value


def _walk(value: Any, path: str = ""):
    value = _thaw(value)
    if isinstance(value, Mapping):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            yield child, item
            yield from _walk(item, child)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            child = f"{path}[{index}]"
            yield child, item
            yield from _walk(item, child)


def _numeric_exact_key_sources(value: Any, keys: set[str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for path, item in _walk(value):
        key = path.rsplit(".", 1)[-1]
        if "[" in key:
            key = key.split("[", 1)[0]
        if key not in keys or isinstance(item, bool):
            continue
        try:
            numeric = float(item)
        except (TypeError, ValueError):
            continue
        found.append({"path": path, "value": numeric})
    return found


def _external_summary(host_payload: Mapping[str, Any]) -> dict[str, Any]:
    samples = [dict(item) for item in host_payload.get("samples", []) if isinstance(item, Mapping)]
    measured = [
        float(item.get("latency_ms", 0.0))
        for item in samples
        if not bool(item.get("warmup", False)) and bool(item.get("responded", False))
    ]
    warmup = [
        float(item.get("latency_ms", 0.0))
        for item in samples
        if bool(item.get("warmup", False)) and bool(item.get("responded", False))
    ]
    return {
        "sample_count_requested": int(host_payload.get("sample_count", 0) or 0),
        "warmup_count_requested": int(host_payload.get("warmup_count", 0) or 0),
        "recorded_sample_count": len(samples),
        "measured_response_count": len(measured),
        "warmup_response_count": len(warmup),
        "timeout_count": int(host_payload.get("timeout_count", 0) or 0),
        "external_end_to_end_ms": distribution(measured),
        "warmup_external_end_to_end_ms": distribution(warmup),
        "present_boundary": str(host_payload.get("present_boundary", "") or ""),
        "input_boundary": str(host_payload.get("input_boundary", "") or ""),
        "qpc_frequency": int(host_payload.get("qpc_frequency", 0) or 0),
        "measurement_start_policy": str(host_payload.get("measurement_start_policy", "") or ""),
        "arm_on_movement_input": bool(host_payload.get("arm_on_movement_input", False)),
        "measurement_armed": bool(host_payload.get("measurement_armed", False)),
        "measurement_armed_qpc": int(host_payload.get("measurement_armed_qpc", 0) or 0),
        "first_movement_input_qpc": int(host_payload.get("first_movement_input_qpc", 0) or 0),
        "movement_input_count": int(host_payload.get("movement_input_count", 0) or 0),
        "wm_keydown_count": int(host_payload.get("wm_keydown_count", 0) or 0),
        "wm_keyup_count": int(host_payload.get("wm_keyup_count", 0) or 0),
        "wm_setfocus_count": int(host_payload.get("wm_setfocus_count", 0) or 0),
        "wm_killfocus_count": int(host_payload.get("wm_killfocus_count", 0) or 0),
        "wm_activate_count": int(host_payload.get("wm_activate_count", 0) or 0),
        "last_keydown_vk": int(host_payload.get("last_keydown_vk", 0) or 0),
        "last_keyup_vk": int(host_payload.get("last_keyup_vk", 0) or 0),
        "last_keydown_scan_code": int(host_payload.get("last_keydown_scan_code", 0) or 0),
        "last_effective_keydown_vk": int(host_payload.get("last_effective_keydown_vk", 0) or 0),
        "process_keydown_count": int(host_payload.get("process_keydown_count", 0) or 0),
        "authoritative": True,
    }


def _trace_explanatory_metrics(outcome: Any) -> dict[str, Any]:
    trace = getattr(outcome, "run_trace", None)
    trace_payload = trace.to_dict() if trace is not None and hasattr(trace, "to_dict") else {}
    diagnostics = _thaw(getattr(outcome, "service_diagnostics", {}) or {})

    # Keep target-source age separate from the age of the *latest revalidation
    # scene*.  `source_frame_age_ms` in OutputDispatchFinalAdmission is the age
    # of the original ActionTarget source frame, so it naturally grows while a
    # long-lived route action remains active and must not be mislabeled as the
    # age of the newly observed danger SceneState.
    target_source_age_keys = {
        "source_frame_age_ms",
        "issue_source_frame_age_ms",
        "revalidated_source_frame_age_ms",
    }
    target_source_age_sources = _numeric_exact_key_sources(trace_payload, target_source_age_keys)
    target_source_age_values = [
        item["value"] for item in target_source_age_sources if item["value"] >= 0.0
    ]

    latest_scene_age_sources = _numeric_exact_key_sources(
        trace_payload, {"scene_observation_age_ms"}
    )
    semantic_input_receipt_count_sources = _numeric_exact_key_sources(
        trace_payload, {"input_receipt_count"}
    )
    semantic_input_receipt_count_values = [
        item["value"] for item in semantic_input_receipt_count_sources if item["value"] >= 0.0
    ]
    latest_scene_age_values = [
        item["value"] for item in latest_scene_age_sources if item["value"] >= 0.0
    ]

    explicit_frame_age_sources = _numeric_exact_key_sources(
        trace_payload, {"frame_age_at_decision_ms"}
    )
    explicit_frame_age_values = [
        item["value"] for item in explicit_frame_age_sources if item["value"] >= 0.0
    ]

    dropped_sources = _numeric_exact_key_sources(
        diagnostics,
        {"dropped_frame_count", "dropped_frames", "frame_drop_count", "old_frame_drop_count"},
    )
    stale_sources = _numeric_exact_key_sources(
        diagnostics,
        {"stale_rejection_count", "stale_frame_rejection_count", "stale_detection_rejection_count"},
    )

    run_result = getattr(outcome, "result", None)
    capture_product = (
        dict(diagnostics.get("capture_backend_product", {}) or {})
        if isinstance(diagnostics, Mapping)
        else {}
    )
    capture_provider = dict(capture_product.get("provider", {}) or {})
    native_accounting = dict(capture_provider.get("native_producer_accounting", {}) or {})
    native_accounting_keys = (
        "frame_arrived_count",
        "frame_acquired_count",
        "frame_publish_count",
        "last_frame_arrived_age_ms",
        "frame_callback_lock_wait_ms",
        "frame_callback_lock_wait_max_ms",
        "frame_callback_lock_hold_ms",
        "frame_callback_lock_hold_max_ms",
        "observer_capture_lock_wait_ms",
        "observer_capture_lock_wait_max_ms",
        "observer_capture_lock_hold_ms",
        "observer_capture_lock_hold_max_ms",
        "surface_build_total_ms",
        "surface_build_total_max_ms",
        "copy_resource_submit_ms",
        "copy_resource_submit_max_ms",
        "active_surface_registry_size",
        "peak_surface_registry_size",
    )
    native_wgc_contention = {
        "available": bool(native_accounting),
        "snapshot_source": str(
            capture_provider.get("native_accounting_snapshot_source", "") or ""
        ),
        "gpu_observer_dispatch_count": int(
            capture_provider.get("gpu_observer_dispatch_count", 0) or 0
        ),
        "metrics": {
            key: native_accounting.get(key)
            for key in native_accounting_keys
            if key in native_accounting
        },
        "interpretation": (
            "existing terminal/status producer accounting only; explanatory, not external benchmark truth"
        ),
    }
    supervised = dict(diagnostics.get("supervised_desktop_io", {}) or {}) if isinstance(diagnostics, Mapping) else {}
    input_dispatch_durations: list[float] = []
    for raw_receipt in list(supervised.get("receipts", []) or []):
        if not isinstance(raw_receipt, Mapping):
            continue
        receipt = dict(raw_receipt)
        input_result = dict(receipt.get("input_result", {}) or {})
        input_metadata = dict(input_result.get("metadata", {}) or {})
        try:
            started_at = float(input_metadata.get("input_dispatch_started_at_monotonic", 0.0) or 0.0)
            completed_at = float(input_metadata.get("input_dispatch_completed_at_monotonic", 0.0) or 0.0)
        except (TypeError, ValueError):
            continue
        if started_at > 0.0 and completed_at >= started_at:
            input_dispatch_durations.append((completed_at - started_at) * 1000.0)

    supervised_receipts: list[dict[str, Any]] = []
    for raw_receipt in list(supervised.get("receipts", []) or [])[:16]:
        if not isinstance(raw_receipt, Mapping):
            continue
        receipt = dict(raw_receipt)
        input_result = dict(receipt.get("input_result", {}) or {})
        input_metadata = dict(input_result.get("metadata", {}) or {})
        activation = dict(input_metadata.get("foreground_activation", {}) or {})
        supervised_receipts.append({
            "action": str(receipt.get("action", "") or ""),
            "reason": str(receipt.get("reason", "") or ""),
            "ok": bool(receipt.get("ok", False)),
            "input_key": str(input_result.get("key", "") or ""),
            "input_hwnd": int(input_result.get("hwnd", 0) or 0),
            "input_backend": str(input_result.get("backend", "") or ""),
            "foreground_activated": bool(input_result.get("foreground_activated", False)),
            "input_error": str(input_result.get("error", "") or ""),
            "activation": {
                "hwnd": int(activation.get("hwnd", 0) or 0),
                "foreground_hwnd_before": int(activation.get("foreground_hwnd_before", 0) or 0),
                "foreground_hwnd_after": int(activation.get("foreground_hwnd_after", 0) or 0),
                "activation_attempted": bool(activation.get("activation_attempted", False)),
                "activation_skipped_already_foreground": bool(activation.get("activation_skipped_already_foreground", False)),
                "ok": bool(activation.get("ok", False)),
                "method": str(activation.get("method", "") or ""),
            },
        })

    controller_summaries: list[dict[str, Any]] = []
    for node_id, raw in dict(getattr(run_result, "controller_task_results", {}) or {}).items():
        payload = raw.to_dict() if hasattr(raw, "to_dict") else dict(raw) if isinstance(raw, Mapping) else {}
        controller_result = dict(payload.get("controller_result", {}) or {})
        last_final_admission = dict(controller_result.get("last_final_admission", {}) or {})
        last_hold_admission = dict(controller_result.get("last_hold_preemption_admission", {}) or {})
        controller_summaries.append({
            "node_id": str(node_id),
            "ok": bool(controller_result.get("ok", payload.get("ok", False))),
            "outcome": str(controller_result.get("outcome", payload.get("outcome", "")) or ""),
            "reason": str(controller_result.get("reason", payload.get("detail", "")) or ""),
            "final_admission_admitted": last_final_admission.get("admitted"),
            "final_admission_reason": str(last_final_admission.get("reason", "") or ""),
            "atomic_action_count": int(controller_result.get("atomic_action_count", 0) or 0),
            "hold_preemption_probe_count": int(controller_result.get("hold_preemption_probe_count", 0) or 0),
            "hold_preemption_new_scene_count": int(controller_result.get("hold_preemption_new_scene_count", 0) or 0),
            "hold_preemption_rejection_count": int(controller_result.get("hold_preemption_rejection_count", 0) or 0),
            "hold_preemption_prefetch_success_count": int(controller_result.get("hold_preemption_prefetch_success_count", 0) or 0),
            "transient_capture_idle_observation_count": int(controller_result.get("transient_capture_idle_observation_count", 0) or 0),
            "hold_preemption_capture_idle_count": int(controller_result.get("hold_preemption_capture_idle_count", 0) or 0),
            "last_hold_preemption_admitted": last_hold_admission.get("admitted"),
            "last_hold_preemption_reason": str(last_hold_admission.get("reason", "") or ""),
            "latest_scene_peek_reuse_count": int(controller_result.get("latest_scene_peek_reuse_count", 0) or 0),
        })

    return {
        "authority": "explanatory_only_not_benchmark_truth",
        "product_trace_available": bool(trace_payload),
        "trace_entry_count": len(trace_payload.get("entries", [])) if isinstance(trace_payload, Mapping) else 0,
        "frame_age_at_decision_ms": {
            "available": bool(explicit_frame_age_values),
            "distribution": distribution(explicit_frame_age_values),
            "source_count": len(explicit_frame_age_sources),
            "sources": explicit_frame_age_sources[:128],
            "interpretation": "only explicit frame_age_at_decision_ms fields; ActionTarget source age is reported separately",
        },
        "action_target_source_age_ms": {
            "available": bool(target_source_age_values),
            "distribution": distribution(target_source_age_values),
            "source_count": len(target_source_age_sources),
            "sources": target_source_age_sources[:128],
            "interpretation": "age of the originally selected ActionTarget source frame at issue/revalidation; not the latest revalidation SceneState age",
        },
        "latest_revalidation_scene_observation_age_ms": {
            "available": bool(latest_scene_age_values),
            "distribution": distribution(latest_scene_age_values),
            "source_count": len(latest_scene_age_sources),
            "sources": latest_scene_age_sources[:128],
            "interpretation": "age of the latest SceneState observation fact at exact admission; includes perception/scene processing after observation timestamp",
        },
        "input_dispatch_duration_ms": {
            "available": bool(input_dispatch_durations),
            "distribution": distribution(input_dispatch_durations),
            "sample_count": len(input_dispatch_durations),
            "interpretation": "existing supervised input dispatch start/completion anchors; explanatory only",
        },
        "semantic_action_invocation_input_receipt_count": {
            "available": bool(semantic_input_receipt_count_values),
            "distribution": distribution(semantic_input_receipt_count_values),
            "source_count": len(semantic_input_receipt_count_sources),
            "sources": semantic_input_receipt_count_sources[:128],
            "interpretation": "per semantic-action invocation only; must not grow with run lifetime",
        },
        "dropped_frame_count": {
            "available": bool(dropped_sources),
            "value": None if not dropped_sources else max(item["value"] for item in dropped_sources),
            "sources": dropped_sources,
            "aggregation_note": "max exact-key counter is reported to avoid double-counting layered diagnostics",
            "interpretation": "LatestOnlyFrameBus increments dropped_frames when an accepted new frame replaces the previous single-slot latest frame; this counter is not synonymous with native producer frame loss",
        },
        "stale_rejection_count": {
            "available": bool(stale_sources),
            "value": None if not stale_sources else max(item["value"] for item in stale_sources),
            "sources": stale_sources,
            "aggregation_note": "max exact-key counter is reported to avoid double-counting layered diagnostics",
        },
        "native_wgc_contention": native_wgc_contention,
        "run_result": {
            "ok": bool(getattr(run_result, "ok", False)),
            "visited_node_ids": list(getattr(run_result, "visited", []) or []),
            "error": str(getattr(run_result, "error", "") or ""),
            "run_elapsed_ms": float(getattr(run_result, "run_elapsed_ms", 0.0) or 0.0),
        },
        "controller_terminal_summaries": controller_summaries,
        "supervised_desktop_io": {
            "action_count": int(supervised.get("action_count", 0) or 0),
            "receipt_count": int(supervised.get("receipt_count", 0) or 0),
            "input_clean": bool(supervised.get("input_clean", False)),
            "closed": bool(supervised.get("closed", False)),
            "terminal_reason": str(supervised.get("terminal_reason", "") or ""),
            "resolved_window": dict(supervised.get("resolved_window", {}) or {}),
            "receipts": supervised_receipts,
        },
        "instrumentation_detached": bool(
            diagnostics.get("canonical_event_projection_telemetry", {}).get("internal_stage_telemetry_enabled") is False
        ) if isinstance(diagnostics, Mapping) else False,
    }


def _wait_for_window(title_contains: str, timeout_s: float = 10.0) -> int:
    service = WindowService()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        matches = [
            item for item in service.list_windows(include_noise=True)
            if title_contains.casefold() in str(getattr(item, "title", "") or "").casefold()
        ]
        if len(matches) == 1:
            return int(matches[0].hwnd)
        if len(matches) > 1:
            raise RuntimeError(f"benchmark window title became ambiguous: {len(matches)} matches")
        time.sleep(0.05)
    raise TimeoutError(f"benchmark window not found within {timeout_s:.1f}s: {title_contains}")


def _request_host_close(hwnd: int) -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        ctypes.windll.user32.PostMessageW(int(hwnd), 0x0010, 0, 0)  # WM_CLOSE
    except Exception:
        pass


def _load_json_when_ready(path: Path, timeout_s: float = 8.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                return dict(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                pass
        time.sleep(0.05)
    raise TimeoutError(f"benchmark host report not available: {path}")


def _start_host(
    *,
    calibration: bool,
    output_path: Path,
    samples: int,
    warmup: int,
    initial_delay_ms: int,
    arm_on_movement_input: bool = False,
) -> subprocess.Popen:
    if os.name != "nt":
        raise RuntimeError("Layer 6M external benchmark host requires Windows")
    if not HOST_EXE.is_file():
        raise FileNotFoundError(f"Layer 6M host missing; build it first: {HOST_EXE}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()
    args = [
        str(HOST_EXE),
        "--calibration" if calibration else "--measure",
        "--output", str(output_path),
        "--samples", str(int(samples)),
        "--warmup", str(int(warmup)),
        "--initial-delay-ms", str(int(initial_delay_ms)),
    ]
    if arm_on_movement_input:
        args.append("--arm-on-movement-input")
    return subprocess.Popen(args, cwd=str(ROOT))


def _require_arm(noninteractive_arm: bool) -> None:
    if noninteractive_arm:
        return
    print("[SAFETY] This Tier uses the normal supervised real-input product path.")
    print(f"[SAFETY] Type exactly: {ARM_PHRASE}")
    typed = input("> ").strip()
    if typed != ARM_PHRASE:
        raise RuntimeError("Layer 6M real-input run was not armed")


def run_calibration(args: argparse.Namespace) -> dict[str, Any]:
    output = RUNS_DIR / "calibration_host_raw.json"
    process = _start_host(
        calibration=True,
        output_path=output,
        samples=args.samples,
        warmup=args.warmup,
        initial_delay_ms=max(800, args.initial_delay_ms),
    )
    try:
        hwnd = _wait_for_window(HOST_TITLE)
        print(f"[INFO] Calibration host ready: hwnd={hwnd}")
        rc = process.wait(timeout=args.timeout_s)
        if rc != 0:
            raise RuntimeError(f"calibration host exited with code {rc}")
    finally:
        if process.poll() is None:
            process.terminate()
    payload = _load_json_when_ready(output)
    summary = _external_summary(payload)
    report = {
        "schema": "layer6m_external_reactive_latency_benchmark_report_v0_1",
        "mode": "calibration",
        "calibration_floor_ms": summary["external_end_to_end_ms"],
        "external": summary,
        "product_capability_proof": False,
        "purpose": "measurement instrument/OS floor only",
    }
    return report


def _project_for_tier(tier: str, explicit: str) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    if tier == "a":
        return TIER_A_PROJECT
    if tier == "c":
        return TIER_C_PROJECT
    raise ValueError("Tier B requires --project pointing at a normal Saved Blueprint with the approved persistent model path")


def run_product_tier(args: argparse.Namespace) -> dict[str, Any]:
    _require_arm(args.arm)
    if not WGC_HOST_EXE.is_file():
        raise FileNotFoundError(f"Native WGC GPU surface host missing; build it first: {WGC_HOST_EXE}")
    project = _project_for_tier(args.tier, args.project)
    if not project.is_file():
        raise FileNotFoundError(project)

    output = RUNS_DIR / f"tier_{args.tier}_host_raw.json"
    tier_c_route_arm = args.tier == "c"
    effective_initial_delay_ms = (
        max(100, int(args.tier_c_post_arm_delay_ms))
        if tier_c_route_arm
        else max(1800, int(args.initial_delay_ms))
    )
    process = _start_host(
        calibration=False,
        output_path=output,
        samples=args.samples,
        warmup=args.warmup,
        initial_delay_ms=effective_initial_delay_ms,
        arm_on_movement_input=tier_c_route_arm,
    )
    hwnd = 0
    outcome = None
    try:
        hwnd = _wait_for_window(HOST_TITLE)
        print(f"[INFO] External benchmark host ready: hwnd={hwnd}")
        print(f"[INFO] Normal Saved Blueprint: {project}")
        request = CanonicalApplicationRunRequest(
            project_path=project,
            max_steps=args.max_steps,
            run_timeout_ms=args.run_timeout_ms,
            skip_wait=True,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True,
            emergency_stop_armed=True,
            human_takeover_priority=True,
            requested_run_id=f"layer6m-tier-{args.tier}-{int(time.time())}",
            source_surface="layer6m_external_black_box_benchmark_tool",
            event_retention=256,
        )
        outcome = CanonicalApplicationRunService().run(request, detailed_view_projection=False)
        if not bool(getattr(outcome, "unique_runner", False)) or bool(getattr(outcome, "second_runner", True)):
            raise RuntimeError("canonical execution identity violated during Layer 6M run")
        # The host lingers after showing its visible green completion marker so the
        # normal Blueprint can observe completion. It is allowed to finish after the
        # product run; no benchmark state is fed into Koyori.
        try:
            process.wait(timeout=8.0)
        except subprocess.TimeoutExpired:
            _request_host_close(hwnd)
            process.wait(timeout=3.0)
    finally:
        if process.poll() is None:
            _request_host_close(hwnd)
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.terminate()

    host_payload = _load_json_when_ready(output)
    external = _external_summary(host_payload)
    requested_total = int(external.get("sample_count_requested", 0) or 0) + int(
        external.get("warmup_count_requested", 0) or 0
    )
    recorded_total = int(external.get("recorded_sample_count", 0) or 0)
    external["measurement_valid"] = int(external.get("measured_response_count", 0) or 0) > 0
    external["measurement_complete"] = bool(requested_total > 0 and recorded_total >= requested_total)
    external["measurement_clean"] = bool(
        external["measurement_complete"]
        and int(external.get("timeout_count", 0) or 0) == 0
        and int(external.get("measured_response_count", 0) or 0)
            == int(external.get("sample_count_requested", 0) or 0)
        and int(external.get("warmup_response_count", 0) or 0)
            == int(external.get("warmup_count_requested", 0) or 0)
    )
    receipt = getattr(outcome, "receipt", None)
    report = {
        "schema": "layer6m_external_reactive_latency_benchmark_report_v0_1",
        "contract": "external_qpc_authoritative_internal_trace_explanatory_only_v0_1",
        "tier": args.tier.upper(),
        "project_path": str(project),
        "external": external,
        "runtime_explanatory": _trace_explanatory_metrics(outcome),
        "canonical_product": {
            "run_id": str(getattr(outcome, "run_id", "") or ""),
            "receipt_ok": bool(getattr(receipt, "ok", False)),
            "unique_runner": bool(getattr(outcome, "unique_runner", False)),
            "second_runner": bool(getattr(outcome, "second_runner", True)),
            "direct_runner_fallback": bool(getattr(outcome, "direct_runner_fallback", True)),
            "benchmark_host_in_product_hot_path": False,
            "benchmark_specific_runtime_instrumentation": False,
        },
        "interpretation_boundary": (
            "external T0/T1 is authoritative; internal timestamps explain only where time went"
        ),
    }
    return report


def write_report(report: Mapping[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(report), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def print_summary(report: Mapping[str, Any]) -> None:
    mode = str(report.get("mode", "") or "")
    if mode == "calibration":
        stats = dict(report.get("calibration_floor_ms", {}) or {})
        print("[OK] Layer 6M calibration complete")
        print(f"     p50={stats.get('p50')} ms  p95={stats.get('p95')} ms  p99={stats.get('p99')} ms  max={stats.get('max')} ms")
        return
    stats = dict(report.get("external", {}).get("external_end_to_end_ms", {}) or {})
    canonical = dict(report.get("canonical_product", {}) or {})
    external = dict(report.get("external", {}) or {})
    measurement_valid = bool(external.get("measurement_valid", False))
    measurement_complete = bool(external.get("measurement_complete", False))
    measurement_clean = bool(external.get("measurement_clean", False))
    if measurement_clean:
        status = "[OK]"
    elif measurement_valid and measurement_complete:
        status = "[DEGRADED]"
    elif measurement_valid:
        status = "[INCOMPLETE]"
    else:
        status = "[INVALID]"
    print(f"{status} Layer 6M Tier {report.get('tier')} black-box run complete")
    print(f"     p50={stats.get('p50')} ms  p90={stats.get('p90')} ms  p95={stats.get('p95')} ms  p99={stats.get('p99')} ms  max={stats.get('max')} ms")
    print(
        f"     responses={external.get('measured_response_count')} measured + "
        f"{external.get('warmup_response_count')} warmup  timeouts={external.get('timeout_count')} "
        f"recorded={external.get('recorded_sample_count')}/"
        f"{int(external.get('sample_count_requested', 0) or 0) + int(external.get('warmup_count_requested', 0) or 0)} "
        f"movement_inputs={external.get('movement_input_count')} "
        f"wm_keydown={external.get('wm_keydown_count')} processkey={external.get('process_keydown_count')} "
        f"effective_vk={external.get('last_effective_keydown_vk')} "
        f"focus={external.get('wm_setfocus_count')}/{external.get('wm_killfocus_count')}"
    )
    print(f"     unique_runner={canonical.get('unique_runner')} second_runner={canonical.get('second_runner')} receipt_ok={canonical.get('receipt_ok')}")


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Layer 6M external reactive latency benchmark launcher/report builder")
    sub = value.add_subparsers(dest="command", required=True)
    calibration = sub.add_parser("calibration", help="validate host/OS measurement floor without Koyori")
    calibration.add_argument("--samples", type=int, default=50)
    calibration.add_argument("--warmup", type=int, default=5)
    calibration.add_argument("--initial-delay-ms", type=int, default=1000)
    calibration.add_argument("--timeout-s", type=float, default=90.0)

    run = sub.add_parser("run", help="run an external black-box product tier")
    run.add_argument("--tier", choices=("a", "b", "c"), required=True)
    run.add_argument("--project", default="", help="required for Tier B; optional explicit Saved Blueprint for A/C")
    run.add_argument("--samples", type=int, default=50)
    run.add_argument("--warmup", type=int, default=5)
    run.add_argument("--initial-delay-ms", type=int, default=2500)
    run.add_argument(
        "--tier-c-post-arm-delay-ms",
        type=int,
        default=120,
        help="Tier C only: delay after the external host first receives normal A/D route input before presenting the first stimulus",
    )
    run.add_argument("--timeout-s", type=float, default=180.0)
    run.add_argument("--run-timeout-ms", type=int, default=120000)
    run.add_argument("--max-steps", type=int, default=80000)
    run.add_argument("--arm", action="store_true", help="non-interactive explicit arm; BAT launchers intentionally do not pass this")
    return value


def main() -> int:
    args = parser().parse_args()
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    if args.command == "calibration":
        report = run_calibration(args)
        path = RUNS_DIR / "calibration_report.json"
    else:
        report = run_product_tier(args)
        path = RUNS_DIR / f"tier_{args.tier}_report.json"
    write_report(report, path)
    print_summary(report)
    print(f"[INFO] Report: {path}")
    if args.command == "run":
        external = dict(report.get("external", {}) or {})
        if not bool(external.get("measurement_valid", False)):
            return 3
        if not bool(external.get("measurement_clean", False)):
            return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
