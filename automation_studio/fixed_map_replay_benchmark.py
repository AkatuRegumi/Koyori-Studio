from __future__ import annotations

"""Layer 5I fixed-map replay benchmark foundation.

This module evaluates an explicit, hash-pinned ModelResource against reviewed
AnnotationProject truth.  It is a Training Workbench sidecar: inference is
read-only, benchmark reports are non-authoritative, and no annotation, model
approval, RuntimePlan, Runner, capture session, or input state is mutated.
"""

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import median
import tempfile
import time
from typing import Any, Mapping, Sequence

from .isolated_yolo_inference import ISOLATED_YOLO_INFERENCE_CONTRACT, IsolatedUltralyticsYOLOAdapter
from .model_prelabeling import ModelPrelabelingError, ResolvedPrelabelModel, resolve_prelabel_model
from .runtime_adapters import YOLOBackendRegistry, YOLOImageFrame
from .runtime_plan.yolo_runtime import YOLOBackendRequest
from .services.opencv_image_io import decode_cv_image_file
from .training_dataset_project import AnnotationProject, AnnotationProjectStore, AnnotationRecord, BoundingBox

FIXED_MAP_BENCHMARK_SCHEMA = "fixed_map_replay_benchmark_report_v0_1"
FIXED_MAP_BENCHMARK_MANIFEST_SCHEMA = "fixed_map_replay_benchmark_manifest_v0_1"
FIXED_MAP_BENCHMARK_CONTRACT = (
    "explicit_hash_pinned_modelresource_reviewed_annotation_truth_replay_only_"
    "deterministic_manifest_class_frame_fp_fn_latency_readonly_no_truth_mutation_"
    "no_model_promotion_no_runner_no_runtimeplan_no_input_no_capture_v0_1"
)
DEFAULT_REPORT_DIRNAME = "fixed_map_benchmark_reports"


class FixedMapReplayBenchmarkError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_value(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _finite(value: Any, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FixedMapReplayBenchmarkError(code)
    result = float(value)
    if not math.isfinite(result):
        raise FixedMapReplayBenchmarkError(code)
    return result


def _percentile(values: Sequence[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(item) for item in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * percentile
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    if low == high:
        return ordered[low]
    weight = rank - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


def _safe_ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return float(numerator) / float(denominator)


def _f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None or precision + recall <= 0.0:
        return None
    return 2.0 * precision * recall / (precision + recall)


def _iou(left: BoundingBox, right: BoundingBox) -> float:
    x1 = max(left.x, right.x)
    y1 = max(left.y, right.y)
    x2 = min(left.x + left.width, right.x + right.width)
    y2 = min(left.y + left.height, right.y + right.height)
    intersection = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if intersection <= 0.0:
        return 0.0
    union = left.width * left.height + right.width * right.height - intersection
    return 0.0 if union <= 0.0 else intersection / union


@dataclass(frozen=True, slots=True)
class BenchmarkParameters:
    confidence_thresholds: tuple[float, ...] = (0.01, 0.25)
    match_iou_threshold: float = 0.50
    backend_nms_iou_threshold: float = 0.45
    max_detections_per_frame: int = 100
    max_frames: int = 0
    max_recorded_failure_candidates: int = 500

    def validate(self) -> "BenchmarkParameters":
        if not self.confidence_thresholds:
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_THRESHOLDS_REQUIRED")
        thresholds = tuple(sorted({_finite(item, "FIXED_MAP_BENCHMARK_THRESHOLD_INVALID") for item in self.confidence_thresholds}))
        if any(item < 0.0 or item > 1.0 for item in thresholds):
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_THRESHOLD_INVALID")
        if len(thresholds) < 2:
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_TWO_CONFIGURATIONS_REQUIRED")
        match_iou = _finite(self.match_iou_threshold, "FIXED_MAP_BENCHMARK_MATCH_IOU_INVALID")
        nms_iou = _finite(self.backend_nms_iou_threshold, "FIXED_MAP_BENCHMARK_NMS_IOU_INVALID")
        if not (0.0 <= match_iou <= 1.0) or not (0.0 <= nms_iou <= 1.0):
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_IOU_INVALID")
        if isinstance(self.max_detections_per_frame, bool) or not isinstance(self.max_detections_per_frame, int):
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_MAX_DETECTIONS_INVALID")
        if not (1 <= self.max_detections_per_frame <= 5000):
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_MAX_DETECTIONS_INVALID")
        if isinstance(self.max_frames, bool) or not isinstance(self.max_frames, int) or self.max_frames < 0:
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_MAX_FRAMES_INVALID")
        if isinstance(self.max_recorded_failure_candidates, bool) or not isinstance(self.max_recorded_failure_candidates, int):
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_FAILURE_RECORD_LIMIT_INVALID")
        if self.max_recorded_failure_candidates < 0:
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_FAILURE_RECORD_LIMIT_INVALID")
        return BenchmarkParameters(
            confidence_thresholds=thresholds,
            match_iou_threshold=match_iou,
            backend_nms_iou_threshold=nms_iou,
            max_detections_per_frame=self.max_detections_per_frame,
            max_frames=self.max_frames,
            max_recorded_failure_candidates=self.max_recorded_failure_candidates,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "confidence_thresholds": list(self.confidence_thresholds),
            "match_iou_threshold": self.match_iou_threshold,
            "backend_nms_iou_threshold": self.backend_nms_iou_threshold,
            "max_detections_per_frame": self.max_detections_per_frame,
            "max_frames": self.max_frames,
            "max_recorded_failure_candidates": self.max_recorded_failure_candidates,
        }


@dataclass(frozen=True, slots=True)
class _Detection:
    class_id: int
    confidence: float
    bbox: BoundingBox
    model_class_id: int
    label: str


@dataclass(frozen=True, slots=True)
class _FrameInference:
    frame_id: str
    latency_ms: float
    detections: tuple[_Detection, ...]
    unmapped_detection_count: int
    isolated_worker_observed: bool
    model_hash_verified_by_backend: bool


def _frame_to_yolo(path: Path, *, frame_id: str, width: int, height: int) -> YOLOImageFrame:
    import cv2  # type: ignore

    image = decode_cv_image_file(path, flags=cv2.IMREAD_COLOR, cv2_module=cv2)
    if image is None:
        raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_FRAME_DECODE_FAILED", str(path))
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_FRAME_ENCODE_FAILED", str(path))
    return YOLOImageFrame(
        png_bytes=encoded.tobytes(),
        width=width,
        height=height,
        frame_id=frame_id,
        coordinate_space="image",
        source_id=frame_id,
        source_type="annotation_project_frame",
        capture_backend="none",
        metadata={"data_side_fixed_map_benchmark": True},
    )


def _truth_by_frame(project: AnnotationProject) -> dict[str, tuple[AnnotationRecord, ...]]:
    by_frame: dict[str, list[AnnotationRecord]] = {frame.frame_id: [] for frame in project.frames}
    for annotation in project.annotations:
        if annotation.review_status == "confirmed":
            by_frame.setdefault(annotation.frame_id, []).append(annotation)
    return {
        frame_id: tuple(sorted(items, key=lambda item: (item.class_id, item.annotation_id)))
        for frame_id, items in by_frame.items()
    }


def _class_summary(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = _safe_ratio(tp, tp + fp)
    recall = _safe_ratio(tp, tp + fn)
    return {
        "true_positive_count": tp,
        "false_positive_count": fp,
        "false_negative_count": fn,
        "precision": precision,
        "recall": recall,
        "f1": _f1(precision, recall),
    }


def _match_frame(
    *,
    frame_id: str,
    truth: Sequence[AnnotationRecord],
    detections: Sequence[_Detection],
    match_iou_threshold: float,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    unmatched_truth = set(range(len(truth)))
    matched: list[tuple[int, int, float]] = []
    false_positive_indices: list[int] = []
    for detection_index, detection in sorted(
        enumerate(detections),
        key=lambda item: (-item[1].confidence, item[1].class_id, item[0]),
    ):
        candidates: list[tuple[float, int]] = []
        for truth_index in sorted(unmatched_truth):
            expected = truth[truth_index]
            if expected.class_id != detection.class_id:
                continue
            overlap = _iou(expected.bbox, detection.bbox)
            if overlap >= match_iou_threshold:
                candidates.append((overlap, truth_index))
        if not candidates:
            false_positive_indices.append(detection_index)
            continue
        best_iou, truth_index = max(candidates, key=lambda item: (item[0], -item[1]))
        unmatched_truth.remove(truth_index)
        matched.append((detection_index, truth_index, best_iou))

    failures: list[dict[str, Any]] = []
    for index in false_positive_indices:
        detection = detections[index]
        failures.append({
            "reason": "benchmark_false_positive",
            "frame_id": frame_id,
            "class_id": detection.class_id,
            "confidence": detection.confidence,
            "bbox": detection.bbox.to_dict(),
        })
    for truth_index in sorted(unmatched_truth):
        expected = truth[truth_index]
        failures.append({
            "reason": "benchmark_false_negative",
            "frame_id": frame_id,
            "class_id": expected.class_id,
            "annotation_id": expected.annotation_id,
            "bbox": expected.bbox.to_dict(),
        })

    frame_summary = {
        "frame_id": frame_id,
        "truth_count": len(truth),
        "prediction_count": len(detections),
        "true_positive_count": len(matched),
        "false_positive_count": len(false_positive_indices),
        "false_negative_count": len(unmatched_truth),
        "matched": [
            {
                "prediction_index": prediction_index,
                "annotation_id": truth[truth_index].annotation_id,
                "class_id": truth[truth_index].class_id,
                "iou": overlap,
            }
            for prediction_index, truth_index, overlap in matched
        ],
    }
    return frame_summary, failures


def fixed_map_replay_benchmark_authority_facts() -> dict[str, bool]:
    return {
        "training_workbench_sidecar": True,
        "annotation_truth_read_only": True,
        "benchmark_report_non_authoritative": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_approval_authority": False,
        "automatic_model_promotion": False,
        "blueprint_mutation_authority": False,
    }


class FixedMapReplayBenchmark:
    def __init__(
        self,
        project_root: str | Path,
        model_blueprint_path: str | Path,
        model_resource_id: str,
        *,
        backend_registry: YOLOBackendRegistry | None = None,
    ) -> None:
        self.store = AnnotationProjectStore(project_root)
        self.model_blueprint_path = Path(model_blueprint_path).expanduser().resolve(strict=False)
        self.model_resource_id = str(model_resource_id or "").strip()
        self._uses_default_isolated_backend = backend_registry is None
        self.backend_registry = backend_registry or YOLOBackendRegistry([IsolatedUltralyticsYOLOAdapter()])

    def _model(self) -> ResolvedPrelabelModel:
        try:
            return resolve_prelabel_model(self.model_blueprint_path, self.model_resource_id)
        except ModelPrelabelingError as exc:
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_MODEL_RESOLUTION_FAILED", str(exc)) from exc

    def _select_frames(self, project: AnnotationProject, max_frames: int) -> tuple[Any, ...]:
        frames = tuple(project.frames)
        if max_frames > 0:
            frames = frames[:max_frames]
        if not frames:
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_NO_FRAMES")
        return frames

    def _infer_once(
        self,
        *,
        project: AnnotationProject,
        model: ResolvedPrelabelModel,
        parameters: BenchmarkParameters,
    ) -> tuple[tuple[_FrameInference, ...], tuple[Any, ...]]:
        selected_frames = self._select_frames(project, parameters.max_frames)
        project_class_ids = {item.class_id for item in project.classes}
        if any(class_id not in project_class_ids for class_id in model.class_map.values()):
            raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_CLASS_MAP_PROJECT_CLASS_MISSING")
        confidence_floor = min(parameters.confidence_thresholds)
        results: list[_FrameInference] = []
        for frame in selected_frames:
            yolo_frame = _frame_to_yolo(
                self.store.root / frame.relative_path,
                frame_id=frame.frame_id,
                width=frame.width,
                height=frame.height,
            )
            request = YOLOBackendRequest(
                node_id="training_workbench_fixed_map_replay_benchmark",
                backend_id=model.backend_id,
                model={
                    "path": str(model.artifact_path),
                    "sha256": model.artifact_sha256,
                    "device": model.device,
                    "resource_id": model.model_resource_id,
                },
                region={"x": 0, "y": 0, "width": frame.width, "height": frame.height, "coordinate_space": "image"},
                capture_source={"source_type": "annotation_project_frame"},
                confidence_threshold=confidence_floor,
                iou_threshold=parameters.backend_nms_iou_threshold,
                class_filter=(),
                max_detections=parameters.max_detections_per_frame,
                selection_mode="first",
                coordinate_space="image",
                params={"training_workbench": True, "fixed_map_replay_benchmark": True, "backend_timeout_ms": 0},
            )
            started = time.perf_counter()
            result = self.backend_registry.execute(model.backend_id, yolo_frame, request)
            latency_ms = (time.perf_counter() - started) * 1000.0
            if not result.ok:
                raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_BACKEND_FAILED", result.detail)
            detections: list[_Detection] = []
            unmapped = 0
            for detection in result.detections:
                try:
                    model_class_id = int(detection.get("class_id", -1))
                except Exception as exc:
                    raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_DETECTION_CLASS_INVALID") from exc
                if model_class_id not in model.class_map:
                    unmapped += 1
                    continue
                raw_box = detection.get("box", {})
                if not isinstance(raw_box, Mapping):
                    raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_DETECTION_BBOX_INVALID")
                bbox = BoundingBox.from_dict(raw_box)
                if (
                    bbox.x < 0
                    or bbox.y < 0
                    or bbox.width <= 0
                    or bbox.height <= 0
                    or bbox.x + bbox.width > frame.width
                    or bbox.y + bbox.height > frame.height
                ):
                    raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_DETECTION_BBOX_OUT_OF_BOUNDS", frame.frame_id)
                confidence = _finite(detection.get("confidence", 0.0), "FIXED_MAP_BENCHMARK_DETECTION_CONFIDENCE_INVALID")
                if not (0.0 <= confidence <= 1.0):
                    raise FixedMapReplayBenchmarkError("FIXED_MAP_BENCHMARK_DETECTION_CONFIDENCE_INVALID")
                detections.append(
                    _Detection(
                        class_id=model.class_map[model_class_id],
                        confidence=confidence,
                        bbox=bbox,
                        model_class_id=model_class_id,
                        label=str(detection.get("label", "") or ""),
                    )
                )
            raw = result.raw if isinstance(result.raw, Mapping) else {}
            results.append(
                _FrameInference(
                    frame_id=frame.frame_id,
                    latency_ms=latency_ms,
                    detections=tuple(detections),
                    unmapped_detection_count=unmapped,
                    isolated_worker_observed=bool(raw.get("worker_metadata")) or raw.get("contract") == ISOLATED_YOLO_INFERENCE_CONTRACT,
                    model_hash_verified_by_backend=bool(raw.get("model_hash_verified")),
                )
            )
        return tuple(results), selected_frames

    def run(
        self,
        *,
        parameters: BenchmarkParameters | None = None,
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        params = (parameters or BenchmarkParameters()).validate()
        project_before = self.store.load(verify_frame_files=True)
        model = self._model()
        inference, selected_frames = self._infer_once(project=project_before, model=model, parameters=params)
        truth = _truth_by_frame(project_before)

        frame_manifest = [
            {
                "frame_id": frame.frame_id,
                "content_sha256": frame.content_sha256,
                "width": frame.width,
                "height": frame.height,
            }
            for frame in selected_frames
        ]
        manifest = {
            "schema": FIXED_MAP_BENCHMARK_MANIFEST_SCHEMA,
            "contract": FIXED_MAP_BENCHMARK_CONTRACT,
            "project": {
                "project_id": project_before.project_id,
                "revision": project_before.revision,
                "project_hash": project_before.project_hash,
                "frames": frame_manifest,
                "truth_policy": "review_status_confirmed_only",
            },
            "model": {
                "model_resource_id": model.model_resource_id,
                "model_role": model.model_role,
                "approval_status": model.approval_status,
                "resource_revision": model.resource_revision,
                "artifact_sha256": model.artifact_sha256,
                "backend_id": model.backend_id,
                "class_map": {str(key): value for key, value in sorted(model.class_map.items())},
            },
            "parameters": params.to_dict(),
        }
        manifest_hash = _sha256_value(manifest)
        benchmark_id = "fixed_map_benchmark." + manifest_hash.split(":", 1)[1][:32]

        inference_by_frame = {item.frame_id: item for item in inference}
        config_results: list[dict[str, Any]] = []
        all_failure_candidates = 0
        recorded_failure_candidates: list[dict[str, Any]] = []
        for threshold in params.confidence_thresholds:
            class_counts: dict[int, dict[str, int]] = {
                item.class_id: {"tp": 0, "fp": 0, "fn": 0} for item in project_before.classes
            }
            frame_results: list[dict[str, Any]] = []
            config_failures: list[dict[str, Any]] = []
            for frame in selected_frames:
                inferred = inference_by_frame[frame.frame_id]
                filtered = tuple(item for item in inferred.detections if item.confidence >= threshold)
                frame_summary, failures = _match_frame(
                    frame_id=frame.frame_id,
                    truth=truth.get(frame.frame_id, ()),
                    detections=filtered,
                    match_iou_threshold=params.match_iou_threshold,
                )
                frame_results.append(frame_summary)
                config_failures.extend(failures)
                for class_record in project_before.classes:
                    class_id = class_record.class_id
                    tp = sum(1 for item in frame_summary["matched"] if item["class_id"] == class_id)
                    fp = sum(1 for item in failures if item["reason"] == "benchmark_false_positive" and item["class_id"] == class_id)
                    fn = sum(1 for item in failures if item["reason"] == "benchmark_false_negative" and item["class_id"] == class_id)
                    class_counts[class_id]["tp"] += tp
                    class_counts[class_id]["fp"] += fp
                    class_counts[class_id]["fn"] += fn
            aggregate_tp = sum(item["tp"] for item in class_counts.values())
            aggregate_fp = sum(item["fp"] for item in class_counts.values())
            aggregate_fn = sum(item["fn"] for item in class_counts.values())
            config_id = f"confidence:{threshold:.6f}"
            class_summary = {
                str(class_record.class_id): {
                    "class_id": class_record.class_id,
                    "class_name": class_record.name,
                    **_class_summary(
                        class_counts[class_record.class_id]["tp"],
                        class_counts[class_record.class_id]["fp"],
                        class_counts[class_record.class_id]["fn"],
                    ),
                }
                for class_record in project_before.classes
            }
            config_results.append(
                {
                    "config_id": config_id,
                    "confidence_threshold": threshold,
                    "aggregate": _class_summary(aggregate_tp, aggregate_fp, aggregate_fn),
                    "class_summary": class_summary,
                    "frame_summary": frame_results,
                    "manual_corrections_count": aggregate_fp + aggregate_fn,
                    "hard_sample_candidate_count": len(config_failures),
                }
            )
            all_failure_candidates += len(config_failures)
            remaining = max(0, params.max_recorded_failure_candidates - len(recorded_failure_candidates))
            for item in config_failures[:remaining]:
                recorded_failure_candidates.append({"config_id": config_id, **item})

        latencies = [item.latency_ms for item in inference]
        unmapped_detection_count = sum(item.unmapped_detection_count for item in inference)
        project_after = self.store.load(verify_frame_files=True)
        truth_unchanged = (
            project_after.revision == project_before.revision
            and project_after.project_hash == project_before.project_hash
            and project_after.annotations == project_before.annotations
            and project_after.hard_samples == project_before.hard_samples
        )
        authority = fixed_map_replay_benchmark_authority_facts()
        isolated_observed = all(item.isolated_worker_observed for item in inference)
        backend_hash_verified = all(item.model_hash_verified_by_backend for item in inference)
        checks = {
            "explicit_model_resource_resolved": bool(model.model_resource_id),
            "model_artifact_hash_verified_at_resolution": True,
            "dataset_identity_pinned": bool(project_before.project_hash and frame_manifest),
            "reviewed_truth_authoritative": True,
            "annotation_truth_not_mutated": truth_unchanged,
            "two_or_more_threshold_configurations_compared": len(config_results) >= 2,
            "report_has_class_and_frame_metrics": bool(config_results),
            "latency_recorded": len(latencies) == len(selected_frames),
            "no_automatic_model_promotion": authority["automatic_model_promotion"] is False,
            "no_model_approval_authority": authority["model_approval_authority"] is False,
            "no_runner_authority": authority["runner_authority"] is False,
            "no_runtime_plan_authority": authority["runtime_plan_authority"] is False,
            "no_input_authority": authority["input_authority"] is False,
            "no_capture_authority": authority["capture_session_authority"] is False,
        }
        if self._uses_default_isolated_backend:
            checks["isolated_inference_observed"] = isolated_observed
            checks["backend_reverified_model_hash"] = backend_hash_verified

        report: dict[str, Any] = {
            "schema": FIXED_MAP_BENCHMARK_SCHEMA,
            "contract": FIXED_MAP_BENCHMARK_CONTRACT,
            "ok": all(checks.values()),
            "benchmark_id": benchmark_id,
            "benchmark_manifest_hash": manifest_hash,
            "manifest": manifest,
            "checks": checks,
            "inference": {
                "backend_id": model.backend_id,
                "frame_count": len(selected_frames),
                "inference_count": len(inference),
                "inference_floor_confidence": min(params.confidence_thresholds),
                "latency_scope": "one_backend_call_end_to_end_per_frame",
                "latency_ms": {
                    "total": sum(latencies),
                    "mean": (sum(latencies) / len(latencies)) if latencies else None,
                    "median": median(latencies) if latencies else None,
                    "p95": _percentile(latencies, 0.95),
                    "max": max(latencies) if latencies else None,
                },
                "unmapped_detection_count": unmapped_detection_count,
                "isolated_worker_observed": isolated_observed,
                "backend_model_hash_verified": backend_hash_verified,
            },
            "configurations": config_results,
            "hard_sample_candidates": {
                "authoritative": False,
                "total_count": all_failure_candidates,
                "recorded_count": len(recorded_failure_candidates),
                "truncated": len(recorded_failure_candidates) < all_failure_candidates,
                "items": recorded_failure_candidates,
            },
            "authority": authority,
            "approval": {
                "model_promotion_performed": False,
                "model_approval_changed": False,
                "user_decision_required": True,
            },
        }
        report["report_hash"] = _sha256_value(report)

        if output_path is None:
            output = self.store.root / DEFAULT_REPORT_DIRNAME / f"{benchmark_id}.json"
        else:
            output = Path(output_path).expanduser().resolve(strict=False)
        output.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent))
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, output)
        finally:
            temp.unlink(missing_ok=True)
        report["report_path"] = str(output)
        return report


__all__ = [
    "FIXED_MAP_BENCHMARK_SCHEMA",
    "FIXED_MAP_BENCHMARK_MANIFEST_SCHEMA",
    "FIXED_MAP_BENCHMARK_CONTRACT",
    "FixedMapReplayBenchmarkError",
    "BenchmarkParameters",
    "FixedMapReplayBenchmark",
    "fixed_map_replay_benchmark_authority_facts",
]
