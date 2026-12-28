from __future__ import annotations

"""Layer 5E YOLO pre-label proposal/review foundation.

Model inference is a data-side proposal producer only.  It may read an explicit
Saved Blueprint v2 ModelResource and local model artifact, but it cannot mutate
annotation truth until a human-reviewed proposal batch is explicitly committed
through AnnotationProjectStore's CAS boundary.
"""

from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence
import uuid

from .blueprint_v2.serializer import load_blueprint_v2
from .model_resource_registry import ModelResourceRegistry, ModelResourceMetadata
from .runtime_adapters import OnnxRuntimeYOLOAdapter, YOLOBackendRegistry, YOLOImageFrame
from .runtime_plan.yolo_runtime import YOLOBackendRequest
from .isolated_yolo_inference import IsolatedUltralyticsYOLOAdapter
from .services.opencv_image_io import decode_cv_image_file
from .training_dataset_project import AnnotationProject, AnnotationProjectStore, BoundingBox

MODEL_PRELABEL_PROPOSAL_SCHEMA = "model_prelabel_proposal_v0_1"
MODEL_PRELABEL_BATCH_SCHEMA = "model_prelabel_batch_v0_1"
MODEL_PRELABEL_CONTRACT = (
    "saved_blueprint_model_resource_local_hash_pinned_yolo_inference_to_non_authoritative_"
    "proposal_human_review_atomic_annotation_promotion_hard_sample_correction_data_only_"
    "no_runner_no_runtimeplan_no_input_no_capture_no_model_promotion_v0_1"
)
MODEL_PRELABEL_DIRNAME = "model_prelabel_proposals"
YOLO_LOCAL_ARTIFACT_KIND = "yolo_local_artifact_v0_1"

PROPOSAL_RECOMMENDATIONS = {"suggested", "needs_review"}
PROPOSAL_DECISIONS = {"pending", "accepted", "rejected"}
TRAINING_ALLOWED_APPROVAL_STATUSES = {"draft", "approved"}


class ModelPrelabelingError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_value(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _required_text(value: Any, code: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ModelPrelabelingError(code)
    return text


def _finite(value: Any, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelPrelabelingError(code)
    result = float(value)
    if not math.isfinite(result):
        raise ModelPrelabelingError(code)
    return result


def _normalized_sha256(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("sha256:"):
        text = text.split(":", 1)[1]
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise ModelPrelabelingError("MODEL_PRELABEL_ARTIFACT_SHA256_INVALID")
    return text


def _project_relative_file(base_dir: Path, value: Any) -> Path:
    text = _required_text(value, "MODEL_PRELABEL_ARTIFACT_PATH_REQUIRED").replace("\\", "/")
    candidate = Path(text)
    if candidate.is_absolute() or text.startswith("/"):
        raise ModelPrelabelingError("MODEL_PRELABEL_ARTIFACT_PATH_NOT_RELATIVE", text)
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ModelPrelabelingError("MODEL_PRELABEL_ARTIFACT_PATH_ESCAPES_PROJECT", text)
    root = base_dir.resolve(strict=False)
    resolved = (root / Path(*parts)).resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ModelPrelabelingError("MODEL_PRELABEL_ARTIFACT_PATH_ESCAPES_PROJECT", text) from exc
    if not resolved.is_file():
        raise ModelPrelabelingError("MODEL_PRELABEL_ARTIFACT_NOT_FOUND", str(resolved))
    return resolved


@dataclass(frozen=True, slots=True)
class PrelabelParameters:
    confidence_threshold: float = 0.25
    high_confidence: float = 0.85
    iou_threshold: float = 0.45
    max_detections_per_frame: int = 100
    max_frames: int = 200

    def validate(self) -> "PrelabelParameters":
        conf = _finite(self.confidence_threshold, "MODEL_PRELABEL_CONFIDENCE_THRESHOLD_INVALID")
        high = _finite(self.high_confidence, "MODEL_PRELABEL_HIGH_CONFIDENCE_INVALID")
        iou = _finite(self.iou_threshold, "MODEL_PRELABEL_IOU_THRESHOLD_INVALID")
        if not (0.0 <= conf <= high <= 1.0):
            raise ModelPrelabelingError("MODEL_PRELABEL_CONFIDENCE_THRESHOLDS_INVALID")
        if not (0.0 <= iou <= 1.0):
            raise ModelPrelabelingError("MODEL_PRELABEL_IOU_THRESHOLD_INVALID")
        if isinstance(self.max_detections_per_frame, bool) or not isinstance(self.max_detections_per_frame, int):
            raise ModelPrelabelingError("MODEL_PRELABEL_MAX_DETECTIONS_INVALID")
        if not (1 <= self.max_detections_per_frame <= 2000):
            raise ModelPrelabelingError("MODEL_PRELABEL_MAX_DETECTIONS_INVALID")
        if isinstance(self.max_frames, bool) or not isinstance(self.max_frames, int) or not (1 <= self.max_frames <= 5000):
            raise ModelPrelabelingError("MODEL_PRELABEL_MAX_FRAMES_INVALID")
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "confidence_threshold": self.confidence_threshold,
            "high_confidence": self.high_confidence,
            "iou_threshold": self.iou_threshold,
            "max_detections_per_frame": self.max_detections_per_frame,
            "max_frames": self.max_frames,
        }


@dataclass(frozen=True, slots=True)
class ResolvedPrelabelModel:
    model_resource_id: str
    model_role: str
    approval_status: str
    resource_revision: str
    backend_id: str
    artifact_path: Path
    artifact_sha256: str
    class_map: dict[int, int]
    device: str
    blueprint_path: Path
    class_names: tuple[str, ...] = ()

    def provenance(self) -> dict[str, Any]:
        return {
            "model_resource_id": self.model_resource_id,
            "model_role": self.model_role,
            "approval_status": self.approval_status,
            "resource_revision": self.resource_revision,
            "backend_id": self.backend_id,
            "artifact_sha256": self.artifact_sha256,
            "class_map": {str(k): v for k, v in sorted(self.class_map.items())},
            "device": self.device,
            "artifact_path_persisted": False,
            "blueprint_path_persisted": False,
        }


def resolve_prelabel_model(model_blueprint_path: str | Path, model_resource_id: str) -> ResolvedPrelabelModel:
    blueprint_path = Path(model_blueprint_path).expanduser().resolve(strict=False)
    if not blueprint_path.is_file():
        raise ModelPrelabelingError("MODEL_PRELABEL_BLUEPRINT_NOT_FOUND", str(blueprint_path))
    project = load_blueprint_v2(blueprint_path)
    registry = ModelResourceRegistry.from_project(project)
    metadata: ModelResourceMetadata = registry.resolve(_required_text(model_resource_id, "MODEL_PRELABEL_MODEL_RESOURCE_ID_REQUIRED"))
    if metadata.approval_status not in TRAINING_ALLOWED_APPROVAL_STATUSES:
        raise ModelPrelabelingError(
            "MODEL_PRELABEL_MODEL_RESOURCE_STATUS_FORBIDDEN",
            f"approval_status={metadata.approval_status}",
        )
    descriptor = metadata.artifact_descriptor
    if not isinstance(descriptor, Mapping):
        raise ModelPrelabelingError("MODEL_PRELABEL_ARTIFACT_DESCRIPTOR_REQUIRED")
    if str(descriptor.get("kind", "") or "") != YOLO_LOCAL_ARTIFACT_KIND:
        raise ModelPrelabelingError("MODEL_PRELABEL_ARTIFACT_KIND_UNSUPPORTED", str(descriptor.get("kind", "") or ""))
    artifact_path = _project_relative_file(blueprint_path.parent, descriptor.get("path"))
    expected_sha = _normalized_sha256(descriptor.get("sha256"))
    actual_sha = _sha256_file(artifact_path)
    if actual_sha != expected_sha:
        raise ModelPrelabelingError(
            "MODEL_PRELABEL_ARTIFACT_HASH_MISMATCH",
            f"expected={expected_sha}; actual={actual_sha}",
        )
    backend_id = _required_text(descriptor.get("backend_id", "ultralytics"), "MODEL_PRELABEL_BACKEND_ID_REQUIRED")
    raw_map = descriptor.get("class_map")
    if not isinstance(raw_map, Mapping) or not raw_map:
        raise ModelPrelabelingError("MODEL_PRELABEL_CLASS_MAP_REQUIRED")
    class_map: dict[int, int] = {}
    for raw_model, raw_project in raw_map.items():
        try:
            model_class = int(raw_model)
            project_class = int(raw_project)
        except Exception as exc:
            raise ModelPrelabelingError("MODEL_PRELABEL_CLASS_MAP_INVALID") from exc
        if model_class < 0 or project_class < 0:
            raise ModelPrelabelingError("MODEL_PRELABEL_CLASS_MAP_INVALID")
        class_map[model_class] = project_class
    return ResolvedPrelabelModel(
        model_resource_id=metadata.model_resource_id,
        model_role=metadata.model_role,
        approval_status=metadata.approval_status,
        resource_revision=metadata.resource_revision,
        backend_id=backend_id,
        artifact_path=artifact_path,
        artifact_sha256=actual_sha,
        class_map=class_map,
        device=str(descriptor.get("device", "auto") or "auto"),
        class_names=(OnnxRuntimeYOLOAdapter.class_names(descriptor["class_names"])
                     if backend_id == "onnx_yolo" and "class_names" in descriptor else ()),
        blueprint_path=blueprint_path,
    )


@dataclass(frozen=True, slots=True)
class ModelPrelabelProposal:
    proposal_id: str
    frame_id: str
    frame_index: int
    model_class_id: int
    model_label: str
    class_id: int
    bbox: BoundingBox
    original_class_id: int
    original_bbox: BoundingBox
    confidence: float
    recommendation: str
    decision: str = "pending"
    corrected: bool = False
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = MODEL_PRELABEL_PROPOSAL_SCHEMA

    def __post_init__(self) -> None:
        if not self.proposal_id or not self.frame_id:
            raise ModelPrelabelingError("MODEL_PRELABEL_PROPOSAL_IDENTITY_INVALID")
        if self.recommendation not in PROPOSAL_RECOMMENDATIONS:
            raise ModelPrelabelingError("MODEL_PRELABEL_PROPOSAL_RECOMMENDATION_INVALID")
        if self.decision not in PROPOSAL_DECISIONS:
            raise ModelPrelabelingError("MODEL_PRELABEL_PROPOSAL_DECISION_INVALID")
        if not (0.0 <= self.confidence <= 1.0):
            raise ModelPrelabelingError("MODEL_PRELABEL_PROPOSAL_CONFIDENCE_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            **deepcopy(self.extras),
            "schema": self.schema,
            "proposal_id": self.proposal_id,
            "frame_id": self.frame_id,
            "frame_index": self.frame_index,
            "model_class_id": self.model_class_id,
            "model_label": self.model_label,
            "class_id": self.class_id,
            "bbox": self.bbox.to_dict(),
            "original_class_id": self.original_class_id,
            "original_bbox": self.original_bbox.to_dict(),
            "confidence": self.confidence,
            "recommendation": self.recommendation,
            "decision": self.decision,
            "corrected": self.corrected,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ModelPrelabelProposal":
        if str(payload.get("schema", "")) != MODEL_PRELABEL_PROPOSAL_SCHEMA:
            raise ModelPrelabelingError("MODEL_PRELABEL_PROPOSAL_SCHEMA_UNSUPPORTED")
        known = {
            "schema", "proposal_id", "frame_id", "frame_index", "model_class_id", "model_label", "class_id",
            "bbox", "original_class_id", "original_bbox", "confidence", "recommendation", "decision", "corrected",
        }
        return cls(
            proposal_id=_required_text(payload.get("proposal_id"), "MODEL_PRELABEL_PROPOSAL_ID_INVALID"),
            frame_id=_required_text(payload.get("frame_id"), "MODEL_PRELABEL_PROPOSAL_FRAME_ID_INVALID"),
            frame_index=int(payload.get("frame_index", -1)),
            model_class_id=int(payload.get("model_class_id", -1)),
            model_label=str(payload.get("model_label", "") or ""),
            class_id=int(payload.get("class_id", -1)),
            bbox=BoundingBox.from_dict(payload.get("bbox", {})),
            original_class_id=int(payload.get("original_class_id", -1)),
            original_bbox=BoundingBox.from_dict(payload.get("original_bbox", {})),
            confidence=_finite(payload.get("confidence"), "MODEL_PRELABEL_PROPOSAL_CONFIDENCE_INVALID"),
            recommendation=str(payload.get("recommendation", "") or ""),
            decision=str(payload.get("decision", "pending") or "pending"),
            corrected=bool(payload.get("corrected", False)),
            extras={str(k): deepcopy(v) for k, v in payload.items() if str(k) not in known},
        )


@dataclass(frozen=True, slots=True)
class ModelPrelabelBatch:
    batch_id: str
    project_id: str
    project_revision: int
    project_hash: str
    model_resource_id: str
    model_resource_revision: str
    model_artifact_sha256: str
    backend_id: str
    parameters: PrelabelParameters
    proposals: tuple[ModelPrelabelProposal, ...]
    frame_count: int
    inference_count: int
    unmapped_detection_count: int = 0
    batch_hash: str = ""
    schema: str = MODEL_PRELABEL_BATCH_SCHEMA
    contract: str = MODEL_PRELABEL_CONTRACT

    def to_dict(self, *, include_hash: bool = True) -> dict[str, Any]:
        payload = {
            "schema": self.schema,
            "contract": self.contract,
            "batch_id": self.batch_id,
            "project_id": self.project_id,
            "project_revision": self.project_revision,
            "project_hash": self.project_hash,
            "model_resource_id": self.model_resource_id,
            "model_resource_revision": self.model_resource_revision,
            "model_artifact_sha256": self.model_artifact_sha256,
            "backend_id": self.backend_id,
            "parameters": self.parameters.to_dict(),
            "proposals": [item.to_dict() for item in self.proposals],
            "frame_count": self.frame_count,
            "inference_count": self.inference_count,
            "unmapped_detection_count": self.unmapped_detection_count,
        }
        if include_hash:
            payload["batch_hash"] = self.batch_hash
        return payload

    def with_hash(self) -> "ModelPrelabelBatch":
        return replace(self, batch_hash=_sha256_value(self.to_dict(include_hash=False)))

    def validate_hash(self) -> None:
        if self.batch_hash != _sha256_value(self.to_dict(include_hash=False)):
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_HASH_MISMATCH")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ModelPrelabelBatch":
        if str(payload.get("schema", "")) != MODEL_PRELABEL_BATCH_SCHEMA:
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_SCHEMA_UNSUPPORTED")
        if str(payload.get("contract", "")) != MODEL_PRELABEL_CONTRACT:
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_CONTRACT_UNSUPPORTED")
        params_raw = payload.get("parameters", {})
        if not isinstance(params_raw, Mapping):
            raise ModelPrelabelingError("MODEL_PRELABEL_PARAMETERS_INVALID")
        params = PrelabelParameters(
            confidence_threshold=float(params_raw.get("confidence_threshold", 0.25)),
            high_confidence=float(params_raw.get("high_confidence", 0.85)),
            iou_threshold=float(params_raw.get("iou_threshold", 0.45)),
            max_detections_per_frame=int(params_raw.get("max_detections_per_frame", 100)),
            max_frames=int(params_raw.get("max_frames", 200)),
        ).validate()
        proposals_raw = payload.get("proposals", [])
        if not isinstance(proposals_raw, list):
            raise ModelPrelabelingError("MODEL_PRELABEL_PROPOSALS_INVALID")
        batch = cls(
            batch_id=_required_text(payload.get("batch_id"), "MODEL_PRELABEL_BATCH_ID_INVALID"),
            project_id=_required_text(payload.get("project_id"), "MODEL_PRELABEL_PROJECT_ID_INVALID"),
            project_revision=int(payload.get("project_revision", -1)),
            project_hash=_required_text(payload.get("project_hash"), "MODEL_PRELABEL_PROJECT_HASH_INVALID"),
            model_resource_id=_required_text(payload.get("model_resource_id"), "MODEL_PRELABEL_MODEL_RESOURCE_ID_REQUIRED"),
            model_resource_revision=_required_text(payload.get("model_resource_revision"), "MODEL_PRELABEL_MODEL_RESOURCE_REVISION_REQUIRED"),
            model_artifact_sha256=_normalized_sha256(payload.get("model_artifact_sha256")),
            backend_id=_required_text(payload.get("backend_id"), "MODEL_PRELABEL_BACKEND_ID_REQUIRED"),
            parameters=params,
            proposals=tuple(ModelPrelabelProposal.from_dict(item) for item in proposals_raw),
            frame_count=int(payload.get("frame_count", 0)),
            inference_count=int(payload.get("inference_count", 0)),
            unmapped_detection_count=int(payload.get("unmapped_detection_count", 0)),
            batch_hash=str(payload.get("batch_hash", "") or ""),
        )
        batch.validate_hash()
        return batch


class ModelPrelabelProposalStore:
    def __init__(self, project_root: str | Path) -> None:
        self.root = Path(project_root).expanduser().resolve(strict=False) / MODEL_PRELABEL_DIRNAME

    def path_for(self, batch_id: str) -> Path:
        text = _required_text(batch_id, "MODEL_PRELABEL_BATCH_ID_INVALID")
        if any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for ch in text):
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_ID_INVALID")
        return self.root / f"{text}.json"

    def save(self, batch: ModelPrelabelBatch) -> Path:
        batch.validate_hash()
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path_for(batch.batch_id)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(self.root))
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(batch.to_dict(), handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return path

    def load(self, batch_id: str) -> ModelPrelabelBatch:
        path = self.path_for(batch_id)
        if not path.is_file():
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_NOT_FOUND", str(path))
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_READ_FAILED", str(exc)) from exc
        if not isinstance(payload, Mapping):
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_OBJECT_REQUIRED")
        return ModelPrelabelBatch.from_dict(payload)

    def delete(self, batch_id: str) -> None:
        self.path_for(batch_id).unlink(missing_ok=True)

    def list_batch_ids(self) -> tuple[str, ...]:
        if not self.root.is_dir():
            return ()
        paths = sorted(
            (path for path in self.root.glob("*.json") if path.is_file()),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
            reverse=True,
        )
        return tuple(path.stem for path in paths)


class ModelPrelabelingSession:
    def __init__(
        self,
        project_root: str | Path,
        model_blueprint_path: str | Path,
        model_resource_id: str,
        *,
        backend_registry: YOLOBackendRegistry | None = None,
    ) -> None:
        self.store = AnnotationProjectStore(project_root)
        self.project = self.store.load(verify_frame_files=True)
        self.model_blueprint_path = Path(model_blueprint_path).expanduser().resolve(strict=False)
        self.model_resource_id = str(model_resource_id or "").strip()
        # ONNX runs locally. Only the separate training worker may import Torch/Ultralytics.
        self.backend_registry = backend_registry or YOLOBackendRegistry([
            OnnxRuntimeYOLOAdapter(), IsolatedUltralyticsYOLOAdapter(),
        ])
        self.proposal_store = ModelPrelabelProposalStore(project_root)
        self.active_batch: ModelPrelabelBatch | None = None
        self.restore_latest_compatible_batch()

    def reload(self) -> AnnotationProject:
        self.project = self.store.load(verify_frame_files=True)
        return self.project

    def _model(self) -> ResolvedPrelabelModel:
        return resolve_prelabel_model(self.model_blueprint_path, self.model_resource_id)

    def restore_latest_compatible_batch(self) -> ModelPrelabelBatch | None:
        try:
            model = self._model()
        except Exception:
            model = None
        for batch_id in self.proposal_store.list_batch_ids():
            try:
                batch = self.proposal_store.load(batch_id)
            except Exception:
                continue
            if (
                model is not None
                and batch.project_id == self.project.project_id
                and batch.project_revision == self.project.revision
                and batch.project_hash == self.project.project_hash
                and batch.model_resource_id == model.model_resource_id
                and batch.model_resource_revision == model.resource_revision
                and batch.model_artifact_sha256 == model.artifact_sha256
            ):
                self.active_batch = batch
                return batch
        self.active_batch = None
        return None

    @staticmethod
    def _png_frame(path: Path, *, frame_id: str, width: int, height: int) -> YOLOImageFrame:
        import cv2  # type: ignore
        image = decode_cv_image_file(path, flags=cv2.IMREAD_COLOR, cv2_module=cv2)
        if image is None:
            raise ModelPrelabelingError("MODEL_PRELABEL_FRAME_DECODE_FAILED", str(path))
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            raise ModelPrelabelingError("MODEL_PRELABEL_FRAME_ENCODE_FAILED", str(path))
        return YOLOImageFrame(
            png_bytes=encoded.tobytes(),
            width=width,
            height=height,
            frame_id=frame_id,
            coordinate_space="image",
            source_id=frame_id,
            source_type="annotation_project_frame",
            capture_backend="none",
            metadata={"data_side_training_frame": True},
        )

    def generate(
        self,
        *,
        frame_ids: Sequence[str] | None = None,
        parameters: PrelabelParameters | None = None,
    ) -> ModelPrelabelBatch:
        self.reload()
        model = self._model()
        params = (parameters or PrelabelParameters()).validate()
        class_ids = {item.class_id for item in self.project.classes}
        if any(project_class not in class_ids for project_class in model.class_map.values()):
            raise ModelPrelabelingError("MODEL_PRELABEL_CLASS_MAP_PROJECT_CLASS_MISSING")
        frames_by_id = {frame.frame_id: frame for frame in self.project.frames}
        frame_indices = {frame.frame_id: index for index, frame in enumerate(self.project.frames)}
        if frame_ids is None:
            selected = list(self.project.frames[: params.max_frames])
        else:
            selected = []
            seen: set[str] = set()
            for frame_id in frame_ids:
                resolved = str(frame_id or "").strip()
                if resolved in seen:
                    continue
                seen.add(resolved)
                frame = frames_by_id.get(resolved)
                if frame is None:
                    raise ModelPrelabelingError("MODEL_PRELABEL_FRAME_NOT_FOUND", resolved)
                selected.append(frame)
                if len(selected) >= params.max_frames:
                    break
        if not selected:
            raise ModelPrelabelingError("MODEL_PRELABEL_NO_FRAMES_SELECTED")

        batch_id = f"prelabel_batch.{uuid.uuid4().hex}"
        proposals: list[ModelPrelabelProposal] = []
        unmapped = 0
        inference_count = 0
        for frame in selected:
            yolo_frame = self._png_frame(
                self.store.root / frame.relative_path,
                frame_id=frame.frame_id,
                width=frame.width,
                height=frame.height,
            )
            request = YOLOBackendRequest(
                node_id="training_workbench_model_prelabel",
                backend_id=model.backend_id,
                model={"path": str(model.artifact_path), "sha256": model.artifact_sha256, "device": model.device,
                       "resource_id": model.model_resource_id, "class_names": model.class_names},
                region={"x": 0, "y": 0, "width": frame.width, "height": frame.height, "coordinate_space": "image"},
                capture_source={"source_type": "annotation_project_frame"},
                confidence_threshold=params.confidence_threshold,
                iou_threshold=params.iou_threshold,
                class_filter=(),
                max_detections=params.max_detections_per_frame,
                selection_mode="first",
                coordinate_space="image",
                params={"training_workbench": True, "backend_timeout_ms": 0},
            )
            result = self.backend_registry.execute(model.backend_id, yolo_frame, request)
            inference_count += 1
            if not result.ok:
                raise ModelPrelabelingError("MODEL_PRELABEL_BACKEND_FAILED", result.detail)
            for detection_index, detection in enumerate(result.detections):
                try:
                    model_class_id = int(detection.get("class_id", -1))
                except Exception:
                    raise ModelPrelabelingError("MODEL_PRELABEL_DETECTION_CLASS_INVALID")
                if model_class_id not in model.class_map:
                    unmapped += 1
                    continue
                box_raw = detection.get("box", {})
                if not isinstance(box_raw, Mapping):
                    raise ModelPrelabelingError("MODEL_PRELABEL_DETECTION_BBOX_INVALID")
                bbox = BoundingBox.from_dict(box_raw)
                if bbox.x < 0 or bbox.y < 0 or bbox.width <= 0 or bbox.height <= 0 or bbox.x + bbox.width > frame.width or bbox.y + bbox.height > frame.height:
                    raise ModelPrelabelingError("MODEL_PRELABEL_DETECTION_BBOX_OUT_OF_BOUNDS", frame.frame_id)
                confidence = _finite(detection.get("confidence", 0.0), "MODEL_PRELABEL_DETECTION_CONFIDENCE_INVALID")
                if confidence < 0.0 or confidence > 1.0:
                    raise ModelPrelabelingError("MODEL_PRELABEL_DETECTION_CONFIDENCE_INVALID")
                project_class_id = model.class_map[model_class_id]
                proposal_id = "model_proposal." + _sha256_value({
                    "batch_id": batch_id,
                    "frame_id": frame.frame_id,
                    "model_class_id": model_class_id,
                    "project_class_id": project_class_id,
                    "bbox": bbox.to_dict(),
                    "detection_index": detection_index,
                }).split(":", 1)[1][:32]
                proposals.append(
                    ModelPrelabelProposal(
                        proposal_id=proposal_id,
                        frame_id=frame.frame_id,
                        frame_index=frame_indices[frame.frame_id],
                        model_class_id=model_class_id,
                        model_label=str(detection.get("label", "") or ""),
                        class_id=project_class_id,
                        bbox=bbox,
                        original_class_id=project_class_id,
                        original_bbox=bbox,
                        confidence=confidence,
                        recommendation="suggested" if confidence >= params.high_confidence else "needs_review",
                        extras={
                            "model_detection_index": detection_index,
                            "coordinate_space": str(detection.get("coordinate_space", "region") or "region"),
                        },
                    )
                )
        batch = ModelPrelabelBatch(
            batch_id=batch_id,
            project_id=self.project.project_id,
            project_revision=self.project.revision,
            project_hash=self.project.project_hash,
            model_resource_id=model.model_resource_id,
            model_resource_revision=model.resource_revision,
            model_artifact_sha256=model.artifact_sha256,
            backend_id=model.backend_id,
            parameters=params,
            proposals=tuple(proposals),
            frame_count=len(selected),
            inference_count=inference_count,
            unmapped_detection_count=unmapped,
        ).with_hash()
        self.proposal_store.save(batch)
        self.active_batch = batch
        return batch

    def _save_batch(self, batch: ModelPrelabelBatch) -> ModelPrelabelBatch:
        batch = replace(batch, batch_hash="").with_hash()
        self.proposal_store.save(batch)
        self.active_batch = batch
        return batch

    def set_decision(
        self,
        proposal_id: str,
        decision: str,
        *,
        bbox: BoundingBox | Mapping[str, Any] | None = None,
        class_id: int | None = None,
    ) -> ModelPrelabelBatch:
        batch = self.active_batch
        if batch is None:
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_NOT_ACTIVE")
        if decision not in PROPOSAL_DECISIONS:
            raise ModelPrelabelingError("MODEL_PRELABEL_PROPOSAL_DECISION_INVALID", decision)
        parsed_bbox = None if bbox is None else (bbox if isinstance(bbox, BoundingBox) else BoundingBox.from_dict(bbox))
        changed = False
        items: list[ModelPrelabelProposal] = []
        project_classes = {item.class_id for item in self.project.classes}
        for item in batch.proposals:
            if item.proposal_id != proposal_id:
                items.append(item)
                continue
            next_bbox = parsed_bbox or item.bbox
            next_class = item.class_id if class_id is None else int(class_id)
            if next_class not in project_classes:
                raise ModelPrelabelingError("MODEL_PRELABEL_PROJECT_CLASS_NOT_FOUND", str(next_class))
            corrected = item.corrected or next_class != item.original_class_id or next_bbox.to_dict() != item.original_bbox.to_dict()
            items.append(replace(item, decision=decision, bbox=next_bbox, class_id=next_class, corrected=corrected))
            changed = True
        if not changed:
            raise ModelPrelabelingError("MODEL_PRELABEL_PROPOSAL_NOT_FOUND", proposal_id)
        return self._save_batch(replace(batch, proposals=tuple(items)))

    def accept_suggested(self) -> ModelPrelabelBatch:
        batch = self.active_batch
        if batch is None:
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_NOT_ACTIVE")
        items = tuple(
            replace(item, decision="accepted")
            if item.recommendation == "suggested" and item.decision == "pending"
            else item
            for item in batch.proposals
        )
        return self._save_batch(replace(batch, proposals=items))

    def accepted(self) -> tuple[ModelPrelabelProposal, ...]:
        if self.active_batch is None:
            return ()
        return tuple(item for item in self.active_batch.proposals if item.decision == "accepted")

    def rejected(self) -> tuple[ModelPrelabelProposal, ...]:
        if self.active_batch is None:
            return ()
        return tuple(item for item in self.active_batch.proposals if item.decision == "rejected")

    def commit_reviewed(self) -> AnnotationProject:
        batch = self.active_batch
        if batch is None:
            raise ModelPrelabelingError("MODEL_PRELABEL_BATCH_NOT_ACTIVE")
        batch.validate_hash()
        current = self.store.load(verify_frame_files=True)
        if current.project_id != batch.project_id:
            raise ModelPrelabelingError("MODEL_PRELABEL_PROJECT_ID_MISMATCH")
        if current.revision != batch.project_revision or current.project_hash != batch.project_hash:
            raise ModelPrelabelingError(
                "MODEL_PRELABEL_PROJECT_REVISION_CONFLICT",
                f"proposal_revision={batch.project_revision}; current_revision={current.revision}",
            )
        model = self._model()
        if (
            model.model_resource_id != batch.model_resource_id
            or model.resource_revision != batch.model_resource_revision
            or model.artifact_sha256 != batch.model_artifact_sha256
        ):
            raise ModelPrelabelingError("MODEL_PRELABEL_MODEL_RESOURCE_CHANGED")
        accepted = self.accepted()
        rejected = self.rejected()
        if not accepted and not rejected:
            raise ModelPrelabelingError("MODEL_PRELABEL_NO_REVIEWED_PROPOSALS")
        project = self.store.commit_model_prelabels(
            accepted_records=[item.to_dict() for item in accepted],
            rejected_records=[item.to_dict() for item in rejected],
            proposal_batch_id=batch.batch_id,
            model_resource_id=batch.model_resource_id,
            model_resource_revision=batch.model_resource_revision,
            model_artifact_sha256=batch.model_artifact_sha256,
            backend_id=batch.backend_id,
            expected_revision=batch.project_revision,
        )
        self.project = project
        self.proposal_store.delete(batch.batch_id)
        self.active_batch = None
        return project


def model_prelabeling_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "model_resource_required": True,
        "model_artifact_hash_pinned": True,
        "model_proposal_only": True,
        "human_review_required_before_truth_promotion": True,
        "correction_to_hard_sample": True,
        "atomic_prelabel_promotion": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_promotion_authority": False,
    }
