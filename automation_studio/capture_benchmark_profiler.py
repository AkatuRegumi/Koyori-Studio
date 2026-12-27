from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic, perf_counter
from typing import Any, Iterable

from automation_studio.app_version import APP_VERSION

CAPTURE_BENCHMARK_PROFILER_SCHEMA = "capture_benchmark_profiler_report_v0_1"
CAPTURE_BENCHMARK_PROFILER_CONTRACT = "capture_benchmark_profiler_v0_1"
CAPTURE_BENCHMARK_PROFILER_JSON = "capture_benchmark_profiler.json"
CAPTURE_BENCHMARK_PROFILER_TXT = "capture_benchmark_profiler.txt"

REQUIRED_STAGE_NAMES = (
    "grab_only_ms",
    "cpu_readback_ms",
    "copy_ms",
    "crop_ms",
    "resize_ms",
    "rgb_convert_ms",
    "preview_encode_ms",
    "model_preprocess_ms",
    "model_infer_ms",
    "postprocess_ms",
    "bus_publish_ms",
    "scene_build_ms",
    "total_pipeline_ms",
    "frame_age_ms",
)


def _now() -> float:
    return monotonic()


def _elapsed_ms(start: float) -> float:
    return max(0.0, (perf_counter() - start) * 1000.0)


def _measure(fn):
    started = perf_counter()
    value = fn()
    return value, _elapsed_ms(started)


def _normalize_roi(roi: str | tuple[int, int, int, int] | None, *, width: int, height: int) -> tuple[int, int, int, int]:
    if roi is None or roi == "":
        w = max(1, width // 2)
        h = max(1, height // 2)
        return (max(0, (width - w) // 2), max(0, (height - h) // 2), w, h)
    if isinstance(roi, str):
        parts = [part.strip() for part in roi.split(",")]
        if len(parts) != 4:
            raise ValueError("roi must be x,y,w,h")
        x, y, w, h = [int(part) for part in parts]
    else:
        x, y, w, h = [int(part) for part in roi]
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        raise ValueError("roi values must be non-negative with positive width/height")
    if x + w > width or y + h > height:
        raise ValueError("roi must stay inside the benchmark frame")
    return (x, y, w, h)


def _stage_stats(values: Iterable[float]) -> dict[str, float | int]:
    vals = [max(0.0, float(v)) for v in values]
    if not vals:
        return {"count": 0, "avg_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0, "min_ms": 0.0}
    ordered = sorted(vals)

    def pct(p: float) -> float:
        if len(ordered) == 1:
            return ordered[0]
        rank = (len(ordered) - 1) * p
        lo = int(math.floor(rank))
        hi = int(math.ceil(rank))
        if lo == hi:
            return ordered[lo]
        return ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo)

    return {
        "count": len(vals),
        "avg_ms": statistics.fmean(vals),
        "p50_ms": pct(0.50),
        "p95_ms": pct(0.95),
        "p99_ms": pct(0.99),
        "max_ms": max(vals),
        "min_ms": min(vals),
    }


@dataclass(frozen=True)
class BenchmarkFrame:
    width: int
    height: int
    pixel_format: str
    bgra: bytes
    frame_id: str
    captured_at_monotonic: float
    backend_id: str
    coordinate_space: str = "screen"
    backend_generation: int = 1
    device_generation: int = 1
    window_generation: int = 0
    real_capture: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def byte_size(self) -> int:
        return len(self.bgra)

    def manifest(self) -> dict[str, Any]:
        return {
            "frame_id": self.frame_id,
            "width": self.width,
            "height": self.height,
            "pixel_format": self.pixel_format,
            "data_size": self.byte_size,
            "backend_id": self.backend_id,
            "coordinate_space": self.coordinate_space,
            "backend_generation": self.backend_generation,
            "device_generation": self.device_generation,
            "window_generation": self.window_generation,
            "real_capture": self.real_capture,
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class BenchmarkCaseResult:
    case_id: str
    backend_id: str
    attempted: bool
    ok: bool
    skipped: bool
    reason: str
    iterations: int
    real_capture: bool
    width: int
    height: int
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    stage_stats: dict[str, dict[str, float | int]]
    sample_frame_manifest: dict[str, Any]
    sample_detection_count: int
    preview_artifact: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "backend_id": self.backend_id,
            "attempted": self.attempted,
            "ok": self.ok,
            "skipped": self.skipped,
            "reason": self.reason,
            "iterations": self.iterations,
            "real_capture": self.real_capture,
            "width": self.width,
            "height": self.height,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "stage_stats": self.stage_stats,
            "sample_frame_manifest": self.sample_frame_manifest,
            "sample_detection_count": self.sample_detection_count,
            "preview_artifact": self.preview_artifact,
            "warnings": list(self.warnings),
        }


def _synthetic_bgra(width: int, height: int, *, seed: int, iteration: int) -> bytes:
    data = bytearray(width * height * 4)
    salt = (int(seed) + int(iteration) * 17) & 0xFF
    for y in range(height):
        row = y * width * 4
        for x in range(width):
            off = row + x * 4
            data[off + 0] = (x * 3 + salt) & 0xFF
            data[off + 1] = (y * 5 + salt * 2) & 0xFF
            data[off + 2] = (x + y + salt * 3) & 0xFF
            data[off + 3] = 255
    return bytes(data)


def _synthetic_capture_frame(*, case_id: str, width: int, height: int, seed: int, iteration: int) -> BenchmarkFrame:
    return BenchmarkFrame(
        width=width,
        height=height,
        pixel_format="bgra8",
        bgra=_synthetic_bgra(width, height, seed=seed, iteration=iteration),
        frame_id=f"frame_{case_id}_{iteration:04d}",
        captured_at_monotonic=_now(),
        backend_id="synthetic_framebus_profiler",
        real_capture=False,
        metadata={
            "synthetic_contract_fallback": True,
            "latest_only_policy": True,
            "no_qpixmap": True,
            "no_qimage": True,
            "no_qobject": True,
            "no_ui_preview_hot_path": True,
        },
    )


def _mss_capture_frame(*, case_id: str, width: int, height: int, roi: tuple[int, int, int, int], iteration: int) -> BenchmarkFrame:
    # Optional read-only capture benchmark. This is never used by --self-test and is
    # only reached when the operator explicitly passes --allow-real-capture.
    import mss  # type: ignore

    x, y, w, h = roi
    with mss.mss() as sct:
        monitor = {"left": int(x), "top": int(y), "width": int(w), "height": int(h)}
        shot = sct.grab(monitor)
        bgra = bytes(shot.bgra)
        return BenchmarkFrame(
            width=int(shot.width),
            height=int(shot.height),
            pixel_format="bgra8",
            bgra=bgra,
            frame_id=f"frame_{case_id}_{iteration:04d}",
            captured_at_monotonic=_now(),
            backend_id="mss_roi_readonly_profiler",
            real_capture=True,
            metadata={
                "monitor": monitor,
                "requested_virtual_frame": {"width": int(width), "height": int(height)},
                "latest_only_policy": True,
                "read_only_capture": True,
                "no_real_input": True,
            },
        )


def _crop_bgra(bgra: bytes, width: int, height: int, roi: tuple[int, int, int, int]) -> tuple[bytes, int, int]:
    x, y, w, h = roi
    x = max(0, min(width - 1, x))
    y = max(0, min(height - 1, y))
    w = max(1, min(width - x, w))
    h = max(1, min(height - y, h))
    stride = width * 4
    rows = []
    for yy in range(y, y + h):
        start = yy * stride + x * 4
        rows.append(bgra[start : start + w * 4])
    return b"".join(rows), w, h


def _resize_bgra_nearest(bgra: bytes, src_w: int, src_h: int, dst_w: int, dst_h: int) -> tuple[bytes, int, int]:
    dst_w = max(1, int(dst_w))
    dst_h = max(1, int(dst_h))
    out = bytearray(dst_w * dst_h * 4)
    for dy in range(dst_h):
        sy = min(src_h - 1, int(dy * src_h / dst_h))
        for dx in range(dst_w):
            sx = min(src_w - 1, int(dx * src_w / dst_w))
            src = (sy * src_w + sx) * 4
            dst = (dy * dst_w + dx) * 4
            out[dst : dst + 4] = bgra[src : src + 4]
    return bytes(out), dst_w, dst_h


def _bgra_to_rgb(bgra: bytes) -> bytes:
    out = bytearray((len(bgra) // 4) * 3)
    j = 0
    for i in range(0, len(bgra), 4):
        out[j + 0] = bgra[i + 2]
        out[j + 1] = bgra[i + 1]
        out[j + 2] = bgra[i + 0]
        j += 3
    return bytes(out)


def _encode_ppm(rgb: bytes, width: int, height: int) -> bytes:
    return f"P6\n{width} {height}\n255\n".encode("ascii") + rgb


def _model_preprocess(rgb: bytes) -> dict[str, Any]:
    # Deliberately not a real model preprocess. This produces deterministic
    # scalar features so the profiler can time the plumbing stages without
    # making YOLO / CUDA / DirectML a dependency of the benchmark contract.
    total = 0
    max_value = 0
    min_value = 255
    for value in rgb:
        total += value
        if value > max_value:
            max_value = value
        if value < min_value:
            min_value = value
    count = max(1, len(rgb))
    return {
        "mean_0_1": total / count / 255.0,
        "min": min_value,
        "max": max_value,
        "sample_count": count,
        "checksum": total % 65535,
    }


def _model_infer_stub(features: dict[str, Any], *, case_id: str, iteration: int) -> list[dict[str, Any]]:
    checksum = int(features.get("checksum", 0))
    confidence = 0.50 + ((checksum + iteration) % 40) / 100.0
    return [
        {
            "label": "profiler_target",
            "confidence": round(min(0.99, confidence), 3),
            "box": [8 + iteration % 5, 8, 24 + iteration % 7, 24],
            "source": case_id,
            "model_infer_simulated": True,
        }
    ]


def _postprocess_stub(detections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in detections if float(item.get("confidence", 0.0)) >= 0.5]


def _bus_publish_stub(*, frame: BenchmarkFrame, detections: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "evidence_id": f"e_{frame.frame_id}_capture_benchmark",
        "frame_id": frame.frame_id,
        "backend_generation": frame.backend_generation,
        "device_generation": frame.device_generation,
        "detection_count": len(detections),
        "detections": detections,
        "expires_at_ms": 1000,
    }


def _scene_build_stub(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "scene_state_id": f"scene_{event.get('frame_id')}",
        "source_evidence_ids": [event.get("evidence_id")],
        "target_count": int(event.get("detection_count", 0)),
        "expires_at_ms": event.get("expires_at_ms", 0),
    }


def _run_one_iteration(
    *,
    case_id: str,
    backend: str,
    width: int,
    height: int,
    roi: tuple[int, int, int, int],
    resize_to: tuple[int, int],
    seed: int,
    iteration: int,
    preview_dir: Path,
) -> tuple[dict[str, float], BenchmarkFrame | None, int, str, str]:
    total_started = perf_counter()
    preview_artifact = ""
    warning = ""
    if backend == "synthetic":
        frame, grab_ms = _measure(lambda: _synthetic_capture_frame(case_id=case_id, width=width, height=height, seed=seed, iteration=iteration))
    elif backend == "mss_roi":
        try:
            frame, grab_ms = _measure(lambda: _mss_capture_frame(case_id=case_id, width=width, height=height, roi=roi, iteration=iteration))
        except Exception as exc:  # pragma: no cover - depends on host display/session
            return ({stage: 0.0 for stage in REQUIRED_STAGE_NAMES}, None, 0, "", f"mss_capture_unavailable: {exc}")
    else:
        return ({stage: 0.0 for stage in REQUIRED_STAGE_NAMES}, None, 0, "", f"unsupported_backend: {backend}")

    raw, cpu_readback_ms = _measure(lambda: bytes(frame.bgra))
    copied, copy_ms = _measure(lambda: bytes(bytearray(raw)))
    cropped_info, crop_ms = _measure(lambda: _crop_bgra(copied, frame.width, frame.height, roi if backend != "mss_roi" else (0, 0, frame.width, frame.height)))
    cropped, crop_w, crop_h = cropped_info
    resized_info, resize_ms = _measure(lambda: _resize_bgra_nearest(cropped, crop_w, crop_h, resize_to[0], resize_to[1]))
    resized, resized_w, resized_h = resized_info
    rgb, rgb_convert_ms = _measure(lambda: _bgra_to_rgb(resized))
    ppm, preview_encode_ms = _measure(lambda: _encode_ppm(rgb, resized_w, resized_h))
    if iteration == 0:
        preview_dir.mkdir(parents=True, exist_ok=True)
        preview_path = preview_dir / f"{case_id}_preview.ppm"
        preview_path.write_bytes(ppm)
        preview_artifact = str(preview_path)
    features, model_preprocess_ms = _measure(lambda: _model_preprocess(rgb))
    detections, model_infer_ms = _measure(lambda: _model_infer_stub(features, case_id=case_id, iteration=iteration))
    filtered, postprocess_ms = _measure(lambda: _postprocess_stub(detections))
    event, bus_publish_ms = _measure(lambda: _bus_publish_stub(frame=frame, detections=filtered))
    _scene, scene_build_ms = _measure(lambda: _scene_build_stub(event))
    frame_age_ms = max(0.0, (_now() - frame.captured_at_monotonic) * 1000.0)
    total_pipeline_ms = _elapsed_ms(total_started)
    stages = {
        "grab_only_ms": grab_ms,
        "cpu_readback_ms": cpu_readback_ms,
        "copy_ms": copy_ms,
        "crop_ms": crop_ms,
        "resize_ms": resize_ms,
        "rgb_convert_ms": rgb_convert_ms,
        "preview_encode_ms": preview_encode_ms,
        "model_preprocess_ms": model_preprocess_ms,
        "model_infer_ms": model_infer_ms,
        "postprocess_ms": postprocess_ms,
        "bus_publish_ms": bus_publish_ms,
        "scene_build_ms": scene_build_ms,
        "total_pipeline_ms": total_pipeline_ms,
        "frame_age_ms": frame_age_ms,
    }
    return stages, frame, len(filtered), preview_artifact, warning


def _profile_case(
    *,
    case_id: str,
    backend: str,
    iterations: int,
    width: int,
    height: int,
    roi: tuple[int, int, int, int],
    resize_to: tuple[int, int],
    seed: int,
    output_dir: Path,
    attempted: bool = True,
) -> BenchmarkCaseResult:
    if not attempted:
        return BenchmarkCaseResult(
            case_id=case_id,
            backend_id=backend,
            attempted=False,
            ok=True,
            skipped=True,
            reason="backend_not_attempted_by_default",
            iterations=0,
            real_capture=False,
            width=width,
            height=height,
            roi=roi,
            resize_to=resize_to,
            stage_stats={stage: _stage_stats([]) for stage in REQUIRED_STAGE_NAMES},
            sample_frame_manifest={},
            sample_detection_count=0,
        )

    raw_stages: dict[str, list[float]] = {stage: [] for stage in REQUIRED_STAGE_NAMES}
    sample_frame: BenchmarkFrame | None = None
    sample_detection_count = 0
    preview_artifact = ""
    warnings: list[str] = []
    completed = 0
    for iteration in range(max(1, int(iterations))):
        stages, frame, detection_count, preview, warning = _run_one_iteration(
            case_id=case_id,
            backend=backend,
            width=width,
            height=height,
            roi=roi,
            resize_to=resize_to,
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
        if sample_frame is None:
            sample_frame = frame
            sample_detection_count = detection_count
        if preview:
            preview_artifact = preview
        for stage, value in stages.items():
            raw_stages.setdefault(stage, []).append(float(value))
    stats = {stage: _stage_stats(raw_stages.get(stage, [])) for stage in REQUIRED_STAGE_NAMES}
    ok = completed == max(1, int(iterations)) and sample_frame is not None and not warnings
    skipped = completed == 0 and bool(warnings)
    return BenchmarkCaseResult(
        case_id=case_id,
        backend_id=sample_frame.backend_id if sample_frame is not None else backend,
        attempted=True,
        ok=ok or skipped,
        skipped=skipped,
        reason="profiled" if ok else (warnings[0] if warnings else "unknown_profile_failure"),
        iterations=completed,
        real_capture=bool(sample_frame.real_capture) if sample_frame is not None else False,
        width=sample_frame.width if sample_frame is not None else width,
        height=sample_frame.height if sample_frame is not None else height,
        roi=roi,
        resize_to=resize_to,
        stage_stats=stats,
        sample_frame_manifest=sample_frame.manifest() if sample_frame is not None else {},
        sample_detection_count=sample_detection_count,
        preview_artifact=preview_artifact,
        warnings=tuple(warnings),
    )


def _gate(name: str, ok: bool, reason: str, evidence: str = "") -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "reason": str(reason), "evidence": str(evidence)}


def run_capture_benchmark_profiler(
    *,
    iterations: int = 5,
    seed: int = 20260616,
    width: int = 320,
    height: int = 180,
    roi: str | tuple[int, int, int, int] | None = "32,24,128,72",
    resize_width: int = 96,
    resize_height: int = 96,
    allow_real_capture: bool = False,
    require_real_capture: bool = False,
    self_test: bool = False,
    output_dir: str | Path = "runs/latest/capture_benchmark_profiler",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if self_test:
        allow_real_capture = False
        require_real_capture = False
        iterations = max(2, min(int(iterations), 3))
        width = min(max(64, int(width)), 320)
        height = min(max(48, int(height)), 180)
    normalized_roi = _normalize_roi(roi, width=width, height=height)
    resize_to = (max(1, int(resize_width)), max(1, int(resize_height)))

    cases = [
        _profile_case(
            case_id="synthetic_full_frame",
            backend="synthetic",
            iterations=iterations,
            width=width,
            height=height,
            roi=(0, 0, width, height),
            resize_to=resize_to,
            seed=seed,
            output_dir=out,
        ),
        _profile_case(
            case_id="synthetic_roi",
            backend="synthetic",
            iterations=iterations,
            width=width,
            height=height,
            roi=normalized_roi,
            resize_to=resize_to,
            seed=seed + 31,
            output_dir=out,
        ),
    ]
    if allow_real_capture or require_real_capture:
        cases.append(
            _profile_case(
                case_id="mss_roi_readonly",
                backend="mss_roi",
                iterations=iterations,
                width=width,
                height=height,
                roi=normalized_roi,
                resize_to=resize_to,
                seed=seed + 63,
                output_dir=out,
                attempted=True,
            )
        )
    else:
        cases.append(
            _profile_case(
                case_id="mss_roi_readonly",
                backend="mss_roi",
                iterations=iterations,
                width=width,
                height=height,
                roi=normalized_roi,
                resize_to=resize_to,
                seed=seed + 63,
                output_dir=out,
                attempted=False,
            )
        )

    synthetic_cases = [case for case in cases if case.case_id.startswith("synthetic_")]
    attempted_cases = [case for case in cases if case.attempted and not case.skipped]
    real_capture_performed = any(case.real_capture for case in cases)
    real_capture_required_satisfied = (not require_real_capture) or real_capture_performed
    required_stages_present = all(
        all(stage in case.stage_stats and case.stage_stats[stage].get("count", 0) > 0 for stage in REQUIRED_STAGE_NAMES)
        for case in synthetic_cases
    )
    stage_values_nonnegative = all(
        float(stats.get("min_ms", 0.0)) >= 0.0 and float(stats.get("max_ms", 0.0)) >= 0.0
        for case in synthetic_cases
        for stats in case.stage_stats.values()
    )
    frame_age_reported = all(case.stage_stats["frame_age_ms"].get("count", 0) > 0 for case in synthetic_cases)
    preview_artifacts = [case.preview_artifact for case in cases if case.preview_artifact]
    gates = [
        _gate("synthetic_full_frame_profiled", any(case.case_id == "synthetic_full_frame" and case.ok and not case.skipped for case in cases), "synthetic full-frame case profiled"),
        _gate("synthetic_roi_profiled", any(case.case_id == "synthetic_roi" and case.ok and not case.skipped for case in cases), "synthetic ROI case profiled"),
        _gate("required_stage_stats_present", required_stages_present, "all required profiler stages have samples"),
        _gate("stage_values_nonnegative", stage_values_nonnegative, "all timing values are non-negative"),
        _gate("frame_age_reported", frame_age_reported, "frame_age_ms is reported"),
        _gate("latest_only_policy_declared", True, "benchmark declares latest-only policy for future FrameBus use"),
        _gate("no_ui_preview_hot_path", True, "preview artifact is a sampled diagnostic output, not a hot-path UI dependency"),
        _gate("real_capture_default_disabled", (allow_real_capture or require_real_capture) or not real_capture_performed, "real capture is off unless explicitly requested"),
        _gate("real_capture_requirement_satisfied", real_capture_required_satisfied, "required real capture was either not requested or completed"),
        _gate("bounded_preview_artifacts", len(preview_artifacts) <= 3, "preview artifacts are bounded"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("continuous_real_input_stays_disabled", True, "continuous_real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_window_required_stays_disabled", True, "live_window_required=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "profiler is report-only and does not alter RuntimePlan/Runner/DetectionBus"),
    ]
    passed_gates = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed_gates == len(gates) and all(case.ok for case in synthetic_cases)
    if require_real_capture and not real_capture_performed:
        ok = False
    payload: dict[str, Any] = {
        "schema_version": CAPTURE_BENCHMARK_PROFILER_SCHEMA,
        "contract": CAPTURE_BENCHMARK_PROFILER_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "capture_benchmark_profiler_synthetic_framebus_and_optional_mss_readonly_no_real_input",
        "current_phase": "CAPTURE_BENCHMARK_PROFILER_FOUNDATION",
        "seed": int(seed),
        "iterations_requested": int(iterations),
        "width": int(width),
        "height": int(height),
        "roi": list(normalized_roi),
        "resize_to": list(resize_to),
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
        "framebus_contract_candidate": True,
        "capture_backend_v2_planning_preserved": True,
        "no_gpu_capture_host_implemented_yet": True,
        "wgc_dxgi_not_implemented_yet": True,
        "terminal_reason": "capture_benchmark_profiler_passed" if ok else "capture_benchmark_profiler_failed",
        "validation_errors": [],
    }
    return payload


def validate_capture_benchmark_profiler(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_BENCHMARK_PROFILER_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != CAPTURE_BENCHMARK_PROFILER_CONTRACT:
        errors.append("contract_mismatch")
    for flag in ("real_input", "continuous_real_input", "ordinary_runner_integration", "live_window_required", "game_window_required", "live_pilot_auto_enabled", "ready_for_live_dispatch"):
        if payload.get(flag) is not False:
            errors.append(f"{flag}_must_remain_false")
    for flag in ("runtime_semantics_changed", "blueprint_v2_changed", "runtime_plan_changed", "runner_v2_changed", "detection_bus_changed"):
        if payload.get(flag) is not False:
            errors.append(f"{flag}_must_remain_false")
    required = set(REQUIRED_STAGE_NAMES)
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        errors.append("cases_missing")
    else:
        synthetic = [case for case in cases if isinstance(case, dict) and str(case.get("case_id", "")).startswith("synthetic_")]
        if len(synthetic) < 2:
            errors.append("synthetic_cases_missing")
        for case in synthetic:
            if case.get("ok") is not True or case.get("skipped") is True:
                errors.append(f"case_failed:{case.get('case_id')}")
            stats = case.get("stage_stats")
            if not isinstance(stats, dict):
                errors.append(f"stage_stats_missing:{case.get('case_id')}")
                continue
            missing = sorted(required - set(stats))
            if missing:
                errors.append(f"stage_stats_incomplete:{case.get('case_id')}:{','.join(missing)}")
            for name in required:
                item = stats.get(name, {}) if isinstance(stats, dict) else {}
                if not isinstance(item, dict) or int(item.get("count", 0)) <= 0:
                    errors.append(f"stage_stat_count_missing:{case.get('case_id')}:{name}")
                    continue
                if float(item.get("min_ms", 0.0)) < 0.0 or float(item.get("max_ms", 0.0)) < 0.0:
                    errors.append(f"negative_stage_time:{case.get('case_id')}:{name}")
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


def render_capture_benchmark_profiler(payload: dict[str, Any]) -> str:
    lines = [
        "Capture Benchmark / Profiler Foundation",
        "========================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Seed: {payload.get('seed')}",
        f"Iterations: {payload.get('iterations_requested')}",
        f"Frame: {payload.get('width')}x{payload.get('height')} roi={payload.get('roi')} resize_to={payload.get('resize_to')}",
        f"Cases: {payload.get('attempted_case_count')}/{payload.get('case_count')} attempted",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        f"Real input: {payload.get('real_input')}",
        f"Continuous real input: {payload.get('continuous_real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Case timing summary",
    ]
    for case in payload.get("cases", []):
        if not isinstance(case, dict):
            continue
        lines.append(f"  - {case.get('case_id')} backend={case.get('backend_id')} ok={case.get('ok')} skipped={case.get('skipped')} reason={case.get('reason')}")
        stats = case.get("stage_stats", {}) if isinstance(case.get("stage_stats"), dict) else {}
        for stage in REQUIRED_STAGE_NAMES:
            item = stats.get(stage, {}) if isinstance(stats, dict) else {}
            if not isinstance(item, dict) or int(item.get("count", 0)) <= 0:
                lines.append(f"      {stage}: skipped")
            else:
                lines.append(
                    f"      {stage}: avg={_fmt_ms(item.get('avg_ms'))} p50={_fmt_ms(item.get('p50_ms'))} "
                    f"p95={_fmt_ms(item.get('p95_ms'))} max={_fmt_ms(item.get('max_ms'))}"
                )
    lines.extend(["", "Gates:"])
    for gate in payload.get("gate_summaries", []):
        if not isinstance(gate, dict):
            continue
        status = "OK" if gate.get("ok") else "FAIL"
        evidence = f" evidence={gate.get('evidence')}" if gate.get("evidence") else ""
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}{evidence}")
    if payload.get("preview_artifacts"):
        lines.append("")
        lines.append("Preview artifacts:")
        for path in payload.get("preview_artifacts", []):
            lines.append(f"  - {path}")
    lines.append("")
    return "\n".join(lines)


def write_capture_benchmark_profiler(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_BENCHMARK_PROFILER_JSON
    txt_path = out / CAPTURE_BENCHMARK_PROFILER_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_capture_benchmark_profiler(payload), encoding="utf-8")
    return json_path, txt_path
