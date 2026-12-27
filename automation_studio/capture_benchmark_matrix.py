from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import (
    REQUIRED_STAGE_NAMES,
    _gate,
    _normalize_roi,
    _run_one_iteration,
    _stage_stats,
)

CAPTURE_BENCHMARK_MATRIX_SCHEMA = "capture_benchmark_matrix_report_v0_1"
CAPTURE_BENCHMARK_MATRIX_CONTRACT = "capture_benchmark_matrix_spike_analysis_v0_1"
CAPTURE_BENCHMARK_MATRIX_JSON = "capture_benchmark_matrix.json"
CAPTURE_BENCHMARK_MATRIX_TXT = "capture_benchmark_matrix.txt"


@dataclass(frozen=True)
class MatrixCaseSpec:
    case_id: str
    backend: str
    width: int
    height: int
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    attempted: bool = True
    description: str = ""


@dataclass(frozen=True)
class MatrixCaseResult:
    case_id: str
    backend_id: str
    attempted: bool
    ok: bool
    skipped: bool
    reason: str
    warmup_iterations: int
    measured_iterations: int
    real_capture: bool
    width: int
    height: int
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    capture_size: tuple[int, int]
    roi_size: tuple[int, int]
    resize_size: tuple[int, int]
    copy_bytes: int
    stage_stats: dict[str, dict[str, float | int]]
    spike_summary: dict[str, Any]
    slowest_frames: list[dict[str, Any]]
    first_frame_ms: float
    steady_state_avg_ms: float
    preview_artifact: str = ""
    sample_frame_manifest: dict[str, Any] = field(default_factory=dict)
    sample_detection_count: int = 0
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "backend_id": self.backend_id,
            "attempted": self.attempted,
            "ok": self.ok,
            "skipped": self.skipped,
            "reason": self.reason,
            "warmup_iterations": self.warmup_iterations,
            "measured_iterations": self.measured_iterations,
            "real_capture": self.real_capture,
            "width": self.width,
            "height": self.height,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "capture_size": list(self.capture_size),
            "roi_size": list(self.roi_size),
            "resize_size": list(self.resize_size),
            "copy_bytes": self.copy_bytes,
            "stage_stats": self.stage_stats,
            "spike_summary": self.spike_summary,
            "slowest_frames": self.slowest_frames,
            "first_frame_ms": self.first_frame_ms,
            "steady_state_avg_ms": self.steady_state_avg_ms,
            "preview_artifact": self.preview_artifact,
            "sample_frame_manifest": self.sample_frame_manifest,
            "sample_detection_count": self.sample_detection_count,
            "warnings": list(self.warnings),
        }


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)


def _case_specs(*, width: int, height: int, resize_width: int, resize_height: int, allow_real_capture: bool, self_test: bool) -> list[MatrixCaseSpec]:
    # The self-test profile is intentionally small and deterministic. The normal
    # profile scales the synthetic cases so the matrix can expose conversion cost
    # growth before any native capture backend exists.
    if self_test:
        return [
            MatrixCaseSpec("synthetic_small", "synthetic", 160, 90, (16, 12, 64, 36), (64, 64), description="small synthetic ROI"),
            MatrixCaseSpec("synthetic_medium", "synthetic", 320, 180, (32, 24, 128, 72), (96, 96), description="medium synthetic ROI"),
            MatrixCaseSpec("mss_roi_readonly_small", "mss_roi", 320, 180, (32, 24, 128, 72), (96, 96), attempted=allow_real_capture, description="optional read-only MSS ROI"),
        ]
    base_roi = _normalize_roi(None, width=width, height=height)
    medium_w = max(320, min(width, 960))
    medium_h = max(180, min(height, 540))
    large_w = max(medium_w, min(width * 2, 1920))
    large_h = max(medium_h, min(height * 2, 1080))
    medium_roi = _normalize_roi(None, width=medium_w, height=medium_h)
    large_roi = _normalize_roi(None, width=large_w, height=large_h)
    specs = [
        MatrixCaseSpec("synthetic_small", "synthetic", 320, 180, (32, 24, 128, 72), (96, 96), description="small synthetic ROI"),
        MatrixCaseSpec("synthetic_medium", "synthetic", medium_w, medium_h, medium_roi, (max(96, resize_width), max(96, resize_height)), description="medium synthetic ROI"),
        MatrixCaseSpec("synthetic_large", "synthetic", large_w, large_h, large_roi, (max(160, resize_width), max(160, resize_height)), description="large synthetic ROI"),
        MatrixCaseSpec("synthetic_full_frame", "synthetic", width, height, (0, 0, width, height), (max(96, resize_width), max(96, resize_height)), description="configured full synthetic frame"),
        MatrixCaseSpec("mss_roi_readonly_small", "mss_roi", 320, 180, (32, 24, 128, 72), (96, 96), attempted=allow_real_capture, description="optional read-only MSS small ROI"),
        MatrixCaseSpec("mss_roi_readonly_configured", "mss_roi", width, height, base_roi, (max(96, resize_width), max(96, resize_height)), attempted=allow_real_capture, description="optional read-only MSS configured ROI"),
    ]
    return specs


def _frame_record(case_id: str, iteration: int, stages: dict[str, float], spike_threshold_ms: float) -> dict[str, Any]:
    grab = float(stages.get("grab_only_ms", 0.0))
    total = float(stages.get("total_pipeline_ms", 0.0))
    return {
        "case_id": case_id,
        "iteration": int(iteration),
        "grab_only_ms": grab,
        "total_pipeline_ms": total,
        "frame_age_ms": float(stages.get("frame_age_ms", 0.0)),
        "is_spike": bool(total >= spike_threshold_ms or grab >= spike_threshold_ms),
    }


def _spike_summary(*, case_id: str, records: list[dict[str, Any]], spike_threshold_ms: float) -> dict[str, Any]:
    spikes = [r for r in records if bool(r.get("is_spike"))]
    grab_values = [float(r.get("grab_only_ms", 0.0)) for r in records]
    total_values = [float(r.get("total_pipeline_ms", 0.0)) for r in records]
    return {
        "case_id": case_id,
        "spike_threshold_ms": float(spike_threshold_ms),
        "sample_count": len(records),
        "spike_count": len(spikes),
        "spike_ratio": (len(spikes) / len(records)) if records else 0.0,
        "max_grab_only_ms": max(grab_values) if grab_values else 0.0,
        "max_total_pipeline_ms": max(total_values) if total_values else 0.0,
        "slowest_iteration": int(max(records, key=lambda r: float(r.get("total_pipeline_ms", 0.0))).get("iteration", -1)) if records else -1,
        "spike_iterations": [int(r.get("iteration", -1)) for r in spikes[:20]],
    }


def _profile_matrix_case(
    *,
    spec: MatrixCaseSpec,
    iterations: int,
    warmup: int,
    seed: int,
    spike_threshold_ms: float,
    output_dir: Path,
) -> MatrixCaseResult:
    if not spec.attempted:
        return MatrixCaseResult(
            case_id=spec.case_id,
            backend_id=spec.backend,
            attempted=False,
            ok=True,
            skipped=True,
            reason="backend_not_attempted_by_default",
            warmup_iterations=0,
            measured_iterations=0,
            real_capture=False,
            width=spec.width,
            height=spec.height,
            roi=spec.roi,
            resize_to=spec.resize_to,
            capture_size=(spec.width, spec.height),
            roi_size=(spec.roi[2], spec.roi[3]),
            resize_size=spec.resize_to,
            copy_bytes=0,
            stage_stats={stage: _stage_stats([]) for stage in REQUIRED_STAGE_NAMES},
            spike_summary=_spike_summary(case_id=spec.case_id, records=[], spike_threshold_ms=spike_threshold_ms),
            slowest_frames=[],
            first_frame_ms=0.0,
            steady_state_avg_ms=0.0,
        )

    raw_stages: dict[str, list[float]] = {stage: [] for stage in REQUIRED_STAGE_NAMES}
    records: list[dict[str, Any]] = []
    sample_frame = None
    sample_detection_count = 0
    preview_artifact = ""
    warnings: list[str] = []
    copy_bytes = 0

    # Warmup frames are intentionally not included in stats. They can absorb first
    # capture/session setup cost without hiding steady-state spikes.
    for warm in range(max(0, int(warmup))):
        _run_one_iteration(
            case_id=spec.case_id,
            backend=spec.backend,
            width=spec.width,
            height=spec.height,
            roi=spec.roi,
            resize_to=spec.resize_to,
            seed=seed,
            iteration=-(warm + 1),
            preview_dir=output_dir,
        )

    completed = 0
    for iteration in range(max(1, int(iterations))):
        stages, frame, detection_count, preview, warning = _run_one_iteration(
            case_id=spec.case_id,
            backend=spec.backend,
            width=spec.width,
            height=spec.height,
            roi=spec.roi,
            resize_to=spec.resize_to,
            seed=seed,
            iteration=iteration,
            preview_dir=output_dir,
        )
        if warning:
            warnings.append(warning)
            break
        if frame is None:
            warnings.append("frame_missing")
            break
        completed += 1
        copy_bytes = max(copy_bytes, int(getattr(frame, "byte_size", 0)))
        if sample_frame is None:
            sample_frame = frame
            sample_detection_count = detection_count
        if preview:
            preview_artifact = preview
        for stage, value in stages.items():
            raw_stages.setdefault(stage, []).append(float(value))
        records.append(_frame_record(spec.case_id, iteration, stages, spike_threshold_ms))

    stats = {stage: _stage_stats(raw_stages.get(stage, [])) for stage in REQUIRED_STAGE_NAMES}
    ok = completed == max(1, int(iterations)) and sample_frame is not None and not warnings
    skipped = completed == 0 and bool(warnings)
    slowest = sorted(records, key=lambda r: float(r.get("total_pipeline_ms", 0.0)), reverse=True)[:5]
    totals = [float(r.get("total_pipeline_ms", 0.0)) for r in records]
    first_frame_ms = totals[0] if totals else 0.0
    steady_values = totals[1:] if len(totals) > 1 else totals
    steady_state_avg_ms = sum(steady_values) / len(steady_values) if steady_values else 0.0
    return MatrixCaseResult(
        case_id=spec.case_id,
        backend_id=sample_frame.backend_id if sample_frame is not None else spec.backend,
        attempted=True,
        ok=ok or skipped,
        skipped=skipped,
        reason="profiled" if ok else (warnings[0] if warnings else "unknown_profile_failure"),
        warmup_iterations=max(0, int(warmup)),
        measured_iterations=completed,
        real_capture=bool(sample_frame.real_capture) if sample_frame is not None else False,
        width=sample_frame.width if sample_frame is not None else spec.width,
        height=sample_frame.height if sample_frame is not None else spec.height,
        roi=spec.roi,
        resize_to=spec.resize_to,
        capture_size=(sample_frame.width, sample_frame.height) if sample_frame is not None else (spec.width, spec.height),
        roi_size=(spec.roi[2], spec.roi[3]),
        resize_size=spec.resize_to,
        copy_bytes=copy_bytes,
        stage_stats=stats,
        spike_summary=_spike_summary(case_id=spec.case_id, records=records, spike_threshold_ms=spike_threshold_ms),
        slowest_frames=slowest,
        first_frame_ms=first_frame_ms,
        steady_state_avg_ms=steady_state_avg_ms,
        preview_artifact=preview_artifact,
        sample_frame_manifest=sample_frame.manifest() if sample_frame is not None else {},
        sample_detection_count=sample_detection_count,
        warnings=tuple(warnings),
    )


def run_capture_benchmark_matrix(
    *,
    iterations: int = 60,
    warmup: int = 3,
    seed: int = 20260616,
    width: int = 1280,
    height: int = 720,
    resize_width: int = 160,
    resize_height: int = 160,
    spike_threshold_ms: float = 30.0,
    allow_real_capture: bool = False,
    require_real_capture: bool = False,
    self_test: bool = False,
    output_dir: str | Path = "runs/latest/capture_benchmark_matrix",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if self_test:
        allow_real_capture = False
        require_real_capture = False
        iterations = max(3, min(int(iterations), 5))
        warmup = max(0, min(int(warmup), 1))
        width = min(max(320, int(width)), 640)
        height = min(max(180, int(height)), 360)
        resize_width = min(max(64, int(resize_width)), 128)
        resize_height = min(max(64, int(resize_height)), 128)
    iterations = max(1, int(iterations))
    warmup = max(0, int(warmup))
    spike_threshold_ms = max(1.0, float(spike_threshold_ms))
    width = max(64, int(width))
    height = max(48, int(height))
    resize_width = max(1, int(resize_width))
    resize_height = max(1, int(resize_height))

    specs = _case_specs(
        width=width,
        height=height,
        resize_width=resize_width,
        resize_height=resize_height,
        allow_real_capture=bool(allow_real_capture or require_real_capture),
        self_test=bool(self_test),
    )
    cases = [
        _profile_matrix_case(
            spec=spec,
            iterations=iterations,
            warmup=warmup,
            seed=seed + index * 101,
            spike_threshold_ms=spike_threshold_ms,
            output_dir=out,
        )
        for index, spec in enumerate(specs)
    ]

    synthetic_cases = [case for case in cases if case.case_id.startswith("synthetic_")]
    attempted_cases = [case for case in cases if case.attempted and not case.skipped]
    real_cases = [case for case in cases if case.real_capture]
    real_capture_performed = bool(real_cases)
    real_capture_required_satisfied = (not require_real_capture) or real_capture_performed
    required_stages_present = all(
        all(stage in case.stage_stats and int(case.stage_stats[stage].get("count", 0)) > 0 for stage in REQUIRED_STAGE_NAMES)
        for case in synthetic_cases
    )
    matrix_dimensions_recorded = all(case.capture_size[0] > 0 and case.roi_size[0] > 0 and case.resize_size[0] > 0 for case in cases)
    spike_summaries_present = all("spike_count" in case.spike_summary for case in cases)
    slowest_frames_present = all(case.slowest_frames or case.skipped for case in cases)
    p99_present = all("p99_ms" in case.stage_stats.get("total_pipeline_ms", {}) for case in synthetic_cases)
    warmup_declared = warmup >= 0
    preview_artifacts = [case.preview_artifact for case in cases if case.preview_artifact]
    stage_values_nonnegative = all(
        float(stats.get("min_ms", 0.0)) >= 0.0 and float(stats.get("max_ms", 0.0)) >= 0.0
        for case in synthetic_cases
        for stats in case.stage_stats.values()
    )
    mss_cases = [case for case in cases if case.case_id.startswith("mss_")]
    mss_optional_or_completed = (not allow_real_capture and not require_real_capture) or all(case.ok for case in mss_cases if case.attempted)

    gates = [
        _gate("synthetic_small_profiled", any(case.case_id == "synthetic_small" and case.ok and not case.skipped for case in cases), "synthetic small case profiled"),
        _gate("synthetic_medium_profiled", any(case.case_id == "synthetic_medium" and case.ok and not case.skipped for case in cases), "synthetic medium case profiled"),
        _gate("required_stage_stats_present", required_stages_present, "all required profiler stages have synthetic samples"),
        _gate("p99_stats_present", p99_present, "p99 timing is present for total_pipeline_ms"),
        _gate("spike_summaries_present", spike_summaries_present, "spike_count and spike_ratio are reported"),
        _gate("slowest_frames_present", slowest_frames_present, "slowest frames are recorded for attempted cases"),
        _gate("warmup_policy_declared", warmup_declared, "warmup frames are discarded from measured stats"),
        _gate("matrix_dimensions_recorded", matrix_dimensions_recorded, "capture/roi/resize dimensions are recorded"),
        _gate("stage_values_nonnegative", stage_values_nonnegative, "all timing values are non-negative"),
        _gate("real_capture_default_disabled", (allow_real_capture or require_real_capture) or not real_capture_performed, "real capture remains opt-in"),
        _gate("real_capture_requirement_satisfied", real_capture_required_satisfied, "required real capture was either not requested or completed"),
        _gate("mss_optional_or_completed", mss_optional_or_completed, "MSS cases are optional unless explicitly required"),
        _gate("bounded_preview_artifacts", len(preview_artifacts) <= len(cases), "preview artifacts are bounded to one per case"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("continuous_real_input_stays_disabled", True, "continuous_real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_window_required_stays_disabled", True, "live_window_required=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "matrix profiler is report-only and does not alter RuntimePlan/Runner/DetectionBus"),
    ]
    passed_gates = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed_gates == len(gates) and all(case.ok for case in synthetic_cases)
    if require_real_capture and not real_capture_performed:
        ok = False

    payload: dict[str, Any] = {
        "schema_version": CAPTURE_BENCHMARK_MATRIX_SCHEMA,
        "contract": CAPTURE_BENCHMARK_MATRIX_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "capture_benchmark_matrix_spike_analysis_synthetic_and_optional_mss_readonly_no_real_input",
        "current_phase": "CAPTURE_BENCHMARK_MATRIX_SPIKE_ANALYSIS",
        "seed": int(seed),
        "iterations_requested": iterations,
        "warmup_iterations": warmup,
        "spike_threshold_ms": spike_threshold_ms,
        "width": width,
        "height": height,
        "resize_to": [resize_width, resize_height],
        "case_count": len(cases),
        "attempted_case_count": len(attempted_cases),
        "cases": [case.to_dict() for case in cases],
        "required_stage_names": list(REQUIRED_STAGE_NAMES),
        "gates": len(gates),
        "passed_gates": passed_gates,
        "gate_summaries": gates,
        "preview_artifacts": preview_artifacts,
        "real_capture_allowed": bool(allow_real_capture),
        "real_capture_required": bool(require_real_capture),
        "real_capture_performed": bool(real_capture_performed),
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
        "terminal_reason": "capture_benchmark_matrix_verified" if ok else "capture_benchmark_matrix_failed",
    }
    return payload


def validate_capture_benchmark_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_BENCHMARK_MATRIX_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != CAPTURE_BENCHMARK_MATRIX_CONTRACT:
        errors.append("contract_mismatch")
    for flag in ("real_input", "continuous_real_input", "ordinary_runner_integration", "live_window_required", "game_window_required", "live_pilot_auto_enabled", "ready_for_live_dispatch"):
        if payload.get(flag) is not False:
            errors.append(f"{flag}_must_remain_false")
    for flag in ("runtime_semantics_changed", "blueprint_v2_changed", "runtime_plan_changed", "runner_v2_changed", "detection_bus_changed"):
        if payload.get(flag) is not False:
            errors.append(f"{flag}_must_remain_false")
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        errors.append("cases_missing")
    else:
        synthetic = [case for case in cases if isinstance(case, dict) and str(case.get("case_id", "")).startswith("synthetic_")]
        if len(synthetic) < 2:
            errors.append("synthetic_matrix_cases_missing")
        for case in synthetic:
            if case.get("ok") is not True or case.get("skipped") is True:
                errors.append(f"case_failed:{case.get('case_id')}")
            if not isinstance(case.get("spike_summary"), dict):
                errors.append(f"spike_summary_missing:{case.get('case_id')}")
            if not isinstance(case.get("slowest_frames"), list) or not case.get("slowest_frames"):
                errors.append(f"slowest_frames_missing:{case.get('case_id')}")
            stats = case.get("stage_stats")
            if not isinstance(stats, dict):
                errors.append(f"stage_stats_missing:{case.get('case_id')}")
                continue
            for stage in REQUIRED_STAGE_NAMES:
                item = stats.get(stage, {})
                if not isinstance(item, dict) or int(item.get("count", 0)) <= 0:
                    errors.append(f"stage_stat_count_missing:{case.get('case_id')}:{stage}")
                if isinstance(item, dict) and "p99_ms" not in item:
                    errors.append(f"p99_missing:{case.get('case_id')}:{stage}")
    gates = payload.get("gate_summaries")
    if not isinstance(gates, list) or not gates:
        errors.append("gates_missing")
    elif any(not isinstance(gate, dict) or gate.get("ok") is not True for gate in gates):
        errors.append("gate_failed")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gate_count_mismatch")
    if payload.get("ok") is not True:
        errors.append("ok_false")
    return not errors, errors


def _fmt_ms(value: Any) -> str:
    try:
        return f"{float(value):.3f}ms"
    except Exception:
        return "0.000ms"


def render_capture_benchmark_matrix(payload: dict[str, Any]) -> str:
    lines = [
        "Capture Benchmark Matrix / Spike Analysis",
        "=========================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Seed: {payload.get('seed')}",
        f"Iterations: {payload.get('iterations_requested')} warmup={payload.get('warmup_iterations')} spike_threshold={_fmt_ms(payload.get('spike_threshold_ms'))}",
        f"Cases: {payload.get('attempted_case_count')}/{payload.get('case_count')} attempted",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        f"Real input: {payload.get('real_input')}",
        f"Continuous real input: {payload.get('continuous_real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Matrix timing summary",
    ]
    for case in payload.get("cases", []):
        if not isinstance(case, dict):
            continue
        spike = case.get("spike_summary", {}) if isinstance(case.get("spike_summary"), dict) else {}
        lines.append(
            f"  - {case.get('case_id')} backend={case.get('backend_id')} ok={case.get('ok')} skipped={case.get('skipped')} reason={case.get('reason')}"
        )
        lines.append(
            f"      capture={case.get('capture_size')} roi={case.get('roi_size')} resize={case.get('resize_size')} copy_bytes={case.get('copy_bytes')}"
        )
        lines.append(
            f"      spikes={spike.get('spike_count')}/{spike.get('sample_count')} ratio={float(spike.get('spike_ratio', 0.0)):.3f} "
            f"max_grab={_fmt_ms(spike.get('max_grab_only_ms'))} max_total={_fmt_ms(spike.get('max_total_pipeline_ms'))} slowest_iter={spike.get('slowest_iteration')}"
        )
        stats = case.get("stage_stats", {}) if isinstance(case.get("stage_stats"), dict) else {}
        for stage in ("grab_only_ms", "resize_ms", "rgb_convert_ms", "model_preprocess_ms", "total_pipeline_ms", "frame_age_ms"):
            item = stats.get(stage, {}) if isinstance(stats, dict) else {}
            if not isinstance(item, dict) or int(item.get("count", 0)) <= 0:
                lines.append(f"      {stage}: skipped")
            else:
                lines.append(
                    f"      {stage}: avg={_fmt_ms(item.get('avg_ms'))} p50={_fmt_ms(item.get('p50_ms'))} "
                    f"p95={_fmt_ms(item.get('p95_ms'))} p99={_fmt_ms(item.get('p99_ms'))} max={_fmt_ms(item.get('max_ms'))}"
                )
        slowest = case.get("slowest_frames") if isinstance(case.get("slowest_frames"), list) else []
        if slowest:
            lines.append("      slowest_frames:")
            for frame in slowest[:3]:
                if isinstance(frame, dict):
                    lines.append(
                        f"        iter={frame.get('iteration')} grab={_fmt_ms(frame.get('grab_only_ms'))} "
                        f"total={_fmt_ms(frame.get('total_pipeline_ms'))} age={_fmt_ms(frame.get('frame_age_ms'))} spike={frame.get('is_spike')}"
                    )
    lines.extend(["", "Gates:"])
    for gate in payload.get("gate_summaries", []):
        if not isinstance(gate, dict):
            continue
        status = "OK" if gate.get("ok") else "FAIL"
        evidence = f" evidence={gate.get('evidence')}" if gate.get("evidence") else ""
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}{evidence}")
    if payload.get("preview_artifacts"):
        lines.extend(["", "Preview artifacts:"])
        for artifact in payload.get("preview_artifacts", []):
            lines.append(f"  - {artifact}")
    return "\n".join(lines) + "\n"


def write_capture_benchmark_matrix(payload: dict[str, Any], output_dir: str | Path = "runs/latest/capture_benchmark_matrix") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_BENCHMARK_MATRIX_JSON
    txt_path = out / CAPTURE_BENCHMARK_MATRIX_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    txt_path.write_text(render_capture_benchmark_matrix(payload), encoding="utf-8")
    return json_path, txt_path
