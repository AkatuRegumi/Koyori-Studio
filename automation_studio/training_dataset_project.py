from __future__ import annotations

"""Layer 5A data-only annotation project and YOLO dataset export foundation.

This module intentionally has no RuntimePlan, Runner, input, capture-session, or
model-promotion authority.  It owns relocatable dataset authoring facts only.
"""

from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct
import tempfile
import threading
from typing import Any, Iterable, Iterator, Mapping, Sequence
import uuid

ANNOTATION_PROJECT_SCHEMA = "annotation_project_v0_1"
ANNOTATION_PROJECT_CONTRACT = (
    "relocatable_versioned_atomic_annotation_project_manual_bbox_hard_sample_"
    "deterministic_split_yolo_detect_export_data_only_no_runner_no_input_v0_1"
)
ANNOTATION_CLASS_SCHEMA = "annotation_class_v0_1"
FRAME_RECORD_SCHEMA = "annotation_frame_record_v0_1"
ANNOTATION_RECORD_SCHEMA = "annotation_record_v0_1"
ANNOTATION_TRACK_SCHEMA = "annotation_track_v0_1"
HARD_SAMPLE_RECORD_SCHEMA = "hard_sample_record_v0_1"
DATASET_VERSION_SCHEMA = "dataset_version_v0_1"
YOLO_EXPORT_RECEIPT_SCHEMA = "yolo_detect_export_receipt_v0_1"

PROJECT_FILENAME = "annotation_project.json"
FRAME_DIRNAME = "frames"
EXPORT_VERSION_FILENAME = "dataset_version.json"
EXPORT_RECEIPT_FILENAME = "export_receipt.json"

ANNOTATION_SOURCES = {
    "manual_keyframe",
    "tracker_propagated",
    "model_prelabeled",
    "asset_synthetic",
    "background_inherited",
    "review_corrected",
}
REVIEW_STATUSES = {"unreviewed", "needs_review", "confirmed", "rejected"}
HARD_SAMPLE_REVIEW_STATUSES = {"pending", "reviewed", "resolved", "rejected"}
SPLIT_NAMES = ("train", "val", "test")
SUPPORTED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
TARGET_FREE_BACKGROUND_REVIEW_KEY = "target_free_background_reviews"
ANNOTATED_BACKGROUND_REVIEW_KEY = "annotated_background_reviews"
CLASS_NAME_HISTORY_KEY = "class_name_history"
SOURCE_PARTITION_KEY = "source_partition_plan_v1"


class TrainingDatasetProjectError(ValueError):
    """Structured fail-closed error for Layer 5A dataset authoring."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_bytes(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _sha256_value(value: Any) -> str:
    return _sha256_bytes(_canonical_json(value).encode("utf-8"))


def _is_sha256(value: str) -> bool:
    text = str(value or "").lower()
    if len(text) != 71 or not text.startswith("sha256:"):
        return False
    return all(ch in "0123456789abcdef" for ch in text.split(":", 1)[1])


def _extras(payload: Mapping[str, Any], known: set[str]) -> dict[str, Any]:
    return {str(key): deepcopy(value) for key, value in payload.items() if str(key) not in known}


def _merged(extras: Mapping[str, Any], canonical: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(dict(extras))
    result.update(deepcopy(dict(canonical)))
    return result


def _required_string(value: Any, *, code: str, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise TrainingDatasetProjectError(code, f"{field_name} is required")
    return text


def _finite_number(value: Any, *, code: str, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TrainingDatasetProjectError(code, f"{field_name} must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise TrainingDatasetProjectError(code, f"{field_name} must be finite")
    return result


def _relative_posix_path(value: Any, *, code: str, field_name: str) -> str:
    text = _required_string(value, code=code, field_name=field_name).replace("\\", "/")
    candidate = Path(text)
    if candidate.is_absolute() or text.startswith("/"):
        raise TrainingDatasetProjectError(code, f"{field_name} must be project-relative")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise TrainingDatasetProjectError(code, f"{field_name} must not escape project root")
    return "/".join(parts)


def _project_hash(payload: Mapping[str, Any]) -> str:
    canonical = {str(key): value for key, value in payload.items() if str(key) != "project_hash"}
    return _sha256_value(canonical)


def _safe_yaml_scalar(value: str) -> str:
    # JSON string syntax is valid YAML and keeps arbitrary class names safe.
    return json.dumps(str(value), ensure_ascii=False)


@dataclass(frozen=True)
class AnnotationClass:
    class_id: int
    name: str
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = ANNOTATION_CLASS_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AnnotationClass":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("ANNOTATION_CLASS_OBJECT_REQUIRED")
        schema = str(payload.get("schema", ANNOTATION_CLASS_SCHEMA) or ANNOTATION_CLASS_SCHEMA)
        if schema != ANNOTATION_CLASS_SCHEMA:
            raise TrainingDatasetProjectError("ANNOTATION_CLASS_SCHEMA_UNSUPPORTED", schema)
        class_id = payload.get("class_id")
        if isinstance(class_id, bool) or not isinstance(class_id, int) or class_id < 0:
            raise TrainingDatasetProjectError("ANNOTATION_CLASS_ID_INVALID")
        name = _required_string(payload.get("name"), code="ANNOTATION_CLASS_NAME_INVALID", field_name="name")
        return cls(
            class_id=class_id,
            name=name,
            extras=_extras(payload, {"schema", "class_id", "name"}),
            schema=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return _merged(self.extras, {"schema": self.schema, "class_id": self.class_id, "name": self.name})


@dataclass(frozen=True)
class FrameRecord:
    frame_id: str
    relative_path: str
    width: int
    height: int
    content_sha256: str
    source_kind: str = "imported_image"
    source_name: str = ""
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = FRAME_RECORD_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "FrameRecord":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("FRAME_RECORD_OBJECT_REQUIRED")
        schema = str(payload.get("schema", FRAME_RECORD_SCHEMA) or FRAME_RECORD_SCHEMA)
        if schema != FRAME_RECORD_SCHEMA:
            raise TrainingDatasetProjectError("FRAME_RECORD_SCHEMA_UNSUPPORTED", schema)
        frame_id = _required_string(payload.get("frame_id"), code="FRAME_ID_INVALID", field_name="frame_id")
        relative_path = _relative_posix_path(
            payload.get("relative_path"), code="FRAME_PATH_INVALID", field_name="relative_path"
        )
        width = payload.get("width")
        height = payload.get("height")
        if isinstance(width, bool) or not isinstance(width, int) or width <= 0:
            raise TrainingDatasetProjectError("FRAME_DIMENSIONS_INVALID", "width")
        if isinstance(height, bool) or not isinstance(height, int) or height <= 0:
            raise TrainingDatasetProjectError("FRAME_DIMENSIONS_INVALID", "height")
        content_sha256 = str(payload.get("content_sha256", "") or "").lower()
        if not _is_sha256(content_sha256):
            raise TrainingDatasetProjectError("FRAME_HASH_INVALID", frame_id)
        source_kind = _required_string(
            payload.get("source_kind", "imported_image"), code="FRAME_SOURCE_KIND_INVALID", field_name="source_kind"
        )
        source_name = str(payload.get("source_name", "") or "")
        return cls(
            frame_id=frame_id,
            relative_path=relative_path,
            width=width,
            height=height,
            content_sha256=content_sha256,
            source_kind=source_kind,
            source_name=source_name,
            extras=_extras(
                payload,
                {"schema", "frame_id", "relative_path", "width", "height", "content_sha256", "source_kind", "source_name"},
            ),
            schema=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            self.extras,
            {
                "schema": self.schema,
                "frame_id": self.frame_id,
                "relative_path": self.relative_path,
                "width": self.width,
                "height": self.height,
                "content_sha256": self.content_sha256,
                "source_kind": self.source_kind,
                "source_name": self.source_name,
            },
        )


@dataclass(frozen=True)
class BoundingBox:
    x: float
    y: float
    width: float
    height: float
    extras: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "BoundingBox":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("ANNOTATION_BBOX_OBJECT_REQUIRED")
        x = _finite_number(payload.get("x"), code="ANNOTATION_BBOX_INVALID", field_name="x")
        y = _finite_number(payload.get("y"), code="ANNOTATION_BBOX_INVALID", field_name="y")
        width = _finite_number(payload.get("width"), code="ANNOTATION_BBOX_INVALID", field_name="width")
        height = _finite_number(payload.get("height"), code="ANNOTATION_BBOX_INVALID", field_name="height")
        if x < 0 or y < 0 or width <= 0 or height <= 0:
            raise TrainingDatasetProjectError("ANNOTATION_BBOX_INVALID", "bbox must have non-negative origin and positive size")
        return cls(x=x, y=y, width=width, height=height, extras=_extras(payload, {"x", "y", "width", "height"}))

    def to_dict(self) -> dict[str, Any]:
        return _merged(self.extras, {"x": self.x, "y": self.y, "width": self.width, "height": self.height})


@dataclass(frozen=True)
class AnnotationRecord:
    annotation_id: str
    frame_id: str
    class_id: int
    bbox: BoundingBox
    source: str = "manual_keyframe"
    review_status: str = "confirmed"
    track_id: str = ""
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = ANNOTATION_RECORD_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AnnotationRecord":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("ANNOTATION_RECORD_OBJECT_REQUIRED")
        schema = str(payload.get("schema", ANNOTATION_RECORD_SCHEMA) or ANNOTATION_RECORD_SCHEMA)
        if schema != ANNOTATION_RECORD_SCHEMA:
            raise TrainingDatasetProjectError("ANNOTATION_RECORD_SCHEMA_UNSUPPORTED", schema)
        annotation_id = _required_string(
            payload.get("annotation_id"), code="ANNOTATION_ID_INVALID", field_name="annotation_id"
        )
        frame_id = _required_string(payload.get("frame_id"), code="ANNOTATION_FRAME_ID_INVALID", field_name="frame_id")
        class_id = payload.get("class_id")
        if isinstance(class_id, bool) or not isinstance(class_id, int) or class_id < 0:
            raise TrainingDatasetProjectError("ANNOTATION_CLASS_ID_INVALID")
        source = _required_string(payload.get("source"), code="ANNOTATION_SOURCE_INVALID", field_name="source")
        if source not in ANNOTATION_SOURCES:
            raise TrainingDatasetProjectError("ANNOTATION_SOURCE_INVALID", source)
        review_status = _required_string(
            payload.get("review_status", "confirmed"), code="ANNOTATION_REVIEW_STATUS_INVALID", field_name="review_status"
        )
        if review_status not in REVIEW_STATUSES:
            raise TrainingDatasetProjectError("ANNOTATION_REVIEW_STATUS_INVALID", review_status)
        return cls(
            annotation_id=annotation_id,
            frame_id=frame_id,
            class_id=class_id,
            bbox=BoundingBox.from_dict(payload.get("bbox", {})),
            source=source,
            review_status=review_status,
            track_id=str(payload.get("track_id", "") or ""),
            extras=_extras(
                payload,
                {"schema", "annotation_id", "frame_id", "class_id", "bbox", "source", "review_status", "track_id"},
            ),
            schema=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            self.extras,
            {
                "schema": self.schema,
                "annotation_id": self.annotation_id,
                "frame_id": self.frame_id,
                "class_id": self.class_id,
                "bbox": self.bbox.to_dict(),
                "source": self.source,
                "review_status": self.review_status,
                "track_id": self.track_id,
            },
        )


@dataclass(frozen=True)
class AnnotationTrack:
    track_id: str
    class_id: int
    annotation_ids: tuple[str, ...] = ()
    review_status: str = "unreviewed"
    source: str = "manual_keyframe"
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = ANNOTATION_TRACK_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AnnotationTrack":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("ANNOTATION_TRACK_OBJECT_REQUIRED")
        schema = str(payload.get("schema", ANNOTATION_TRACK_SCHEMA) or ANNOTATION_TRACK_SCHEMA)
        if schema != ANNOTATION_TRACK_SCHEMA:
            raise TrainingDatasetProjectError("ANNOTATION_TRACK_SCHEMA_UNSUPPORTED", schema)
        track_id = _required_string(payload.get("track_id"), code="ANNOTATION_TRACK_ID_INVALID", field_name="track_id")
        class_id = payload.get("class_id")
        if isinstance(class_id, bool) or not isinstance(class_id, int) or class_id < 0:
            raise TrainingDatasetProjectError("ANNOTATION_TRACK_CLASS_ID_INVALID")
        annotation_ids = payload.get("annotation_ids", [])
        if not isinstance(annotation_ids, list) or any(not str(item or "").strip() for item in annotation_ids):
            raise TrainingDatasetProjectError("ANNOTATION_TRACK_ANNOTATION_IDS_INVALID")
        source = _required_string(payload.get("source"), code="ANNOTATION_TRACK_SOURCE_INVALID", field_name="source")
        if source not in ANNOTATION_SOURCES:
            raise TrainingDatasetProjectError("ANNOTATION_TRACK_SOURCE_INVALID", source)
        review_status = _required_string(
            payload.get("review_status", "unreviewed"), code="ANNOTATION_TRACK_REVIEW_STATUS_INVALID", field_name="review_status"
        )
        if review_status not in REVIEW_STATUSES:
            raise TrainingDatasetProjectError("ANNOTATION_TRACK_REVIEW_STATUS_INVALID", review_status)
        return cls(
            track_id=track_id,
            class_id=class_id,
            annotation_ids=tuple(str(item) for item in annotation_ids),
            review_status=review_status,
            source=source,
            extras=_extras(
                payload,
                {"schema", "track_id", "class_id", "annotation_ids", "review_status", "source"},
            ),
            schema=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            self.extras,
            {
                "schema": self.schema,
                "track_id": self.track_id,
                "class_id": self.class_id,
                "annotation_ids": list(self.annotation_ids),
                "review_status": self.review_status,
                "source": self.source,
            },
        )


@dataclass(frozen=True)
class HardSampleRecord:
    hard_sample_id: str
    frame_id: str
    reason: str
    review_status: str = "pending"
    annotation_ids: tuple[str, ...] = ()
    model_resource_id: str = ""
    failure_reason: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = HARD_SAMPLE_RECORD_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "HardSampleRecord":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("HARD_SAMPLE_OBJECT_REQUIRED")
        schema = str(payload.get("schema", HARD_SAMPLE_RECORD_SCHEMA) or HARD_SAMPLE_RECORD_SCHEMA)
        if schema != HARD_SAMPLE_RECORD_SCHEMA:
            raise TrainingDatasetProjectError("HARD_SAMPLE_SCHEMA_UNSUPPORTED", schema)
        hard_sample_id = _required_string(
            payload.get("hard_sample_id"), code="HARD_SAMPLE_ID_INVALID", field_name="hard_sample_id"
        )
        frame_id = _required_string(payload.get("frame_id"), code="HARD_SAMPLE_FRAME_ID_INVALID", field_name="frame_id")
        reason = _required_string(payload.get("reason"), code="HARD_SAMPLE_REASON_INVALID", field_name="reason")
        review_status = _required_string(
            payload.get("review_status", "pending"), code="HARD_SAMPLE_REVIEW_STATUS_INVALID", field_name="review_status"
        )
        if review_status not in HARD_SAMPLE_REVIEW_STATUSES:
            raise TrainingDatasetProjectError("HARD_SAMPLE_REVIEW_STATUS_INVALID", review_status)
        annotation_ids = payload.get("annotation_ids", [])
        if not isinstance(annotation_ids, list) or any(not str(item or "").strip() for item in annotation_ids):
            raise TrainingDatasetProjectError("HARD_SAMPLE_ANNOTATION_IDS_INVALID")
        metadata = payload.get("metadata", {})
        if not isinstance(metadata, Mapping):
            raise TrainingDatasetProjectError("HARD_SAMPLE_METADATA_INVALID")
        return cls(
            hard_sample_id=hard_sample_id,
            frame_id=frame_id,
            reason=reason,
            review_status=review_status,
            annotation_ids=tuple(str(item) for item in annotation_ids),
            model_resource_id=str(payload.get("model_resource_id", "") or ""),
            failure_reason=str(payload.get("failure_reason", "") or ""),
            metadata=deepcopy(dict(metadata)),
            extras=_extras(
                payload,
                {
                    "schema",
                    "hard_sample_id",
                    "frame_id",
                    "reason",
                    "review_status",
                    "annotation_ids",
                    "model_resource_id",
                    "failure_reason",
                    "metadata",
                },
            ),
            schema=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            self.extras,
            {
                "schema": self.schema,
                "hard_sample_id": self.hard_sample_id,
                "frame_id": self.frame_id,
                "reason": self.reason,
                "review_status": self.review_status,
                "annotation_ids": list(self.annotation_ids),
                "model_resource_id": self.model_resource_id,
                "failure_reason": self.failure_reason,
                "metadata": deepcopy(self.metadata),
            },
        )


@dataclass(frozen=True)
class SplitConfig:
    seed: str = "automation-studio-default"
    train: float = 0.8
    val: float = 0.1
    test: float = 0.1
    extras: dict[str, Any] = field(default_factory=dict)
    group_by: str = "frame"

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "SplitConfig":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("DATASET_SPLIT_OBJECT_REQUIRED")
        seed = _required_string(payload.get("seed"), code="DATASET_SPLIT_SEED_INVALID", field_name="seed")
        train = _finite_number(payload.get("train"), code="DATASET_SPLIT_RATIO_INVALID", field_name="train")
        val = _finite_number(payload.get("val"), code="DATASET_SPLIT_RATIO_INVALID", field_name="val")
        test = _finite_number(payload.get("test"), code="DATASET_SPLIT_RATIO_INVALID", field_name="test")
        if min(train, val, test) < 0 or train <= 0:
            raise TrainingDatasetProjectError("DATASET_SPLIT_RATIO_INVALID", "ratios must be non-negative and train must be positive")
        if abs((train + val + test) - 1.0) > 1e-9:
            raise TrainingDatasetProjectError("DATASET_SPLIT_RATIO_INVALID", "ratios must sum to 1.0")
        group_by = payload.get("group_by", "frame")
        if group_by not in ("frame", "recording"):
            raise TrainingDatasetProjectError("DATASET_SPLIT_GROUP_BY_INVALID")
        return cls(seed=seed, train=train, val=val, test=test, group_by=group_by,
                   extras=_extras(payload, {"seed", "train", "val", "test", "group_by"}))

    def to_dict(self) -> dict[str, Any]:
        fields = {"seed": self.seed, "train": self.train, "val": self.val, "test": self.test}
        payload = _merged(self.extras, fields)
        if self.group_by != "frame":
            payload["group_by"] = self.group_by
        else:
            payload.pop("group_by", None)
        return payload

    def split_score(self, key: str) -> float:
        digest = hashlib.sha256(f"{self.seed}\0{key}".encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big") / float(1 << 64)

    def split_for(self, frame_id: str, *, group_key: str | None = None) -> str:
        score = self.split_score(group_key or frame_id)
        if score < self.train:
            return "train"
        if score < self.train + self.val:
            return "val"
        return "test"


def frame_source_media_ids(project, frame, *, seen=()):
    """Video origin keys, including Sprite and background ancestry; never identity proof."""
    if frame.frame_id in seen or len(seen) > 16:
        raise TrainingDatasetProjectError("DATASET_SOURCE_ANCESTRY_CYCLE")
    keys = set()
    direct = frame.extras.get("reviewed_video_source", {})
    if direct:
        value = direct.get("video_sha256")
        if not _is_sha256(value): raise TrainingDatasetProjectError("DATASET_SOURCE_HASH_INVALID")
        keys.add(value)
    recipe = frame.extras.get("synthetic_recipe", {})
    if recipe:
        for obj in recipe.get("objects", []):
            source = obj.get("reviewed_source", {}).get("source", {})
            if source:
                value = source.get("video_sha256")
                if not _is_sha256(value): raise TrainingDatasetProjectError("DATASET_SOURCE_HASH_INVALID")
                keys.add(value)
        background = next((f for f in project.frames if f.frame_id == recipe.get("background_frame_id")), None)
        if background is not None:
            keys.update(frame_source_media_ids(project, background, seen=(*seen,frame.frame_id)))
    return keys


def background_split_roots(project: AnnotationProject) -> dict[str, FrameRecord]:
    """Resolve each generated frame to its original background for split assignment."""
    frames = {frame.frame_id: frame for frame in project.frames}
    roots = {}
    for frame in project.frames:
        lineage = set()
        current = frame
        while current.frame_id not in roots:
            parent = current.extras.get("synthetic_recipe", {}).get("background_frame_id")
            if current.source_kind != "synthetic_composite" or not parent:
                roots[current.frame_id] = current
                break
            if current.frame_id in lineage or parent not in frames:
                raise TrainingDatasetProjectError("DATASET_BACKGROUND_LINEAGE_INVALID", frame.frame_id)
            lineage.add(current.frame_id)
            current = frames[parent]
        root = roots[current.frame_id]
        for frame_id in lineage:
            roots[frame_id] = root
    return roots


def source_partitioned_splits(project, frames=None):
    """Opt-in source holdout. Legacy records retain their existing split behavior.

    In this mode unattributed images are train-only, all derived images follow
    their source, and validation/test images must be human-reviewed real scenes.
    No automatic validation repair can move a frame out of its video group.
    """
    plan = project.split.extras.get(SOURCE_PARTITION_KEY)
    if plan is None: return None
    if (not isinstance(plan, dict) or set(plan) != {"schema", "sources"}
            or plan["schema"] != "dataset_source_partition_plan_v1"
            or not isinstance(plan["sources"], dict) or not 1 <= len(plan["sources"]) <= 256
            or any(not _is_sha256(k) or v not in SPLIT_NAMES for k,v in plan["sources"].items())):
        raise TrainingDatasetProjectError("DATASET_SOURCE_PARTITION_INVALID")
    result = {};content_parts = {}
    for frame in project.frames if frames is None else frames:
        keys = frame_source_media_ids(project,frame)
        if keys - plan["sources"].keys():
            raise TrainingDatasetProjectError("DATASET_SOURCE_PARTITION_MISSING", frame.frame_id)
        parts = {plan["sources"][key] for key in keys} or {"train"}
        if len(parts) != 1: raise TrainingDatasetProjectError("DATASET_SOURCE_PARTITION_CONFLICT", frame.frame_id)
        part = next(iter(parts))
        if part != "train" and (frame.source_kind != "human_reviewed_video_frame"
                or frame.extras.get("reviewed_video_source",{}).get("full_scene_reviewed") is not True):
            raise TrainingDatasetProjectError("DATASET_SOURCE_HOLDOUT_REQUIRES_REAL_REVIEWED_FRAME", frame.frame_id)
        if frame.content_sha256 in content_parts and content_parts[frame.content_sha256] != part:
            raise TrainingDatasetProjectError("DATASET_SOURCE_CONTENT_OVERLAP", frame.frame_id)
        content_parts[frame.content_sha256] = part;result[frame.frame_id] = part
    return result


def _recording_split_keys(project: AnnotationProject, roots: dict[str, FrameRecord]) -> dict[str, str]:
    from automation_studio.gameplay_video import video_assets

    video_by_sequence = {asset["sequence_id"]: asset["media_sha256"] for asset in video_assets(project)}
    source_by_root = {}
    for root in {frame.frame_id: frame for frame in roots.values()}.values():
        capture = root.extras.get("capture_sequence", {})
        reviewed = root.extras.get("reviewed_video_source", {})
        if not isinstance(capture, Mapping) or not isinstance(reviewed, Mapping):
            raise TrainingDatasetProjectError("DATASET_RECORDING_SPLIT_SOURCE_INVALID", root.frame_id)
        sequence = capture.get("sequence_id", "")
        reviewed_sequence = reviewed.get("sequence_id", "")
        if (not isinstance(sequence, str) or not isinstance(reviewed_sequence, str)
                or (capture and not sequence.strip())):
            raise TrainingDatasetProjectError("DATASET_RECORDING_SPLIT_SOURCE_INVALID", root.frame_id)
        if sequence and reviewed_sequence and sequence != reviewed_sequence:
            raise TrainingDatasetProjectError("DATASET_RECORDING_SPLIT_CONFLICT", root.frame_id)
        sequence = sequence or reviewed_sequence
        if not sequence and not reviewed:
            for field_name in ("recording_id", "sequence_id", "session_id"):
                value = root.extras.get(field_name, "")
                if not isinstance(value, str):
                    raise TrainingDatasetProjectError("DATASET_RECORDING_SPLIT_SOURCE_INVALID", root.frame_id)
                if value.strip():
                    sequence = value.strip()
                    break
        media = reviewed.get("video_sha256", "")
        if reviewed and not _is_sha256(media):
            raise TrainingDatasetProjectError("DATASET_SOURCE_HASH_INVALID", root.frame_id)
        media = media.lower()
        if sequence and media and video_by_sequence.setdefault(sequence, media) != media:
            raise TrainingDatasetProjectError("DATASET_RECORDING_SPLIT_CONFLICT", root.frame_id)
        source_by_root[root.frame_id] = (sequence, media)

    keys = {}
    for root_id, (sequence, media) in source_by_root.items():
        video = video_by_sequence.get(sequence, media)
        keys[root_id] = f"video:{video}" if video else f"recording:{sequence}" if sequence else root_id
    # Content dedup may reuse a frame that was already imported as a still.
    # Its hard-sample receipt retains the recording identity in that case.
    for sample in project.hard_samples:
        group = sample.metadata.get("recording_group") if sample.reason == "l2_replay_missed_detection" else None
        if group is None:
            continue
        root_id = roots[sample.frame_id].frame_id
        category, _, value = str(group).partition(":")
        if not ((category == "video" and _is_sha256(value)) or
                (category == "recording" and value.startswith("l2.images.")
                 and _is_sha256("sha256:" + value.removeprefix("l2.images.")))):
            raise TrainingDatasetProjectError("DATASET_RECORDING_SPLIT_SOURCE_INVALID", root_id)
        if keys[root_id] not in {root_id, group}:
            raise TrainingDatasetProjectError("DATASET_RECORDING_SPLIT_CONFLICT", root_id)
        keys[root_id] = group
    return keys


def resolve_frame_splits(
    project: AnnotationProject,
    frames: Sequence[FrameRecord] | None = None,
    *,
    legacy_content_groups: bool = False,
) -> tuple[dict[str, str], dict[str, str] | None]:
    """Resolve assignments and hash groups. Explicit source partitions have no movable groups."""
    selected = project.frames if frames is None else frames
    source_splits = source_partitioned_splits(project, selected)
    if source_splits is not None:
        return source_splits, None

    roots = background_split_roots(project)
    recording = project.split.group_by == "recording"
    if recording:
        recording_keys = _recording_split_keys(project, roots)
        groups = {frame.frame_id: recording_keys[roots[frame.frame_id].frame_id] for frame in selected}
    elif legacy_content_groups:
        groups = {frame.frame_id: roots[frame.frame_id].content_sha256 for frame in selected}
    else:
        groups = {frame.frame_id: roots[frame.frame_id].frame_id for frame in selected}

    by_group = {key: project.split.split_for(key) for key in set(groups.values())}
    assignments = {frame_id: by_group[key] for frame_id, key in groups.items()}
    if recording:
        # Separate capture segments can contain byte-identical still frames.
        content_parts = {}
        for frame in selected:
            part = assignments[frame.frame_id]
            if content_parts.setdefault(frame.content_sha256, part) != part:
                raise TrainingDatasetProjectError("DATASET_RECORDING_SPLIT_CONTENT_OVERLAP", frame.frame_id)
    return assignments, groups


def has_single_recording_group(
    project: AnnotationProject, assignments: Mapping[str, str], groups: Mapping[str, str] | None,
) -> bool:
    if len(set(assignments.values())) != 1:
        return False
    if groups is not None:
        keys = set(groups.values())
        return (project.split.group_by == "recording" and len(keys) == 1
                and next(iter(keys)).startswith(("recording:", "video:")))
    # Explicit source partitions are already validated. Check the actual frames,
    # since the plan may also list sources absent from this export or snapshot.
    sources = {frozenset(frame_source_media_ids(project, frame))
               for frame in project.frames if frame.frame_id in assignments}
    return len(sources) == 1 and len(next(iter(sources))) == 1


@dataclass(frozen=True)
class DatasetVersion:
    dataset_version_id: str
    project_id: str
    project_revision: int
    project_hash: str
    format: str
    class_map: tuple[tuple[int, str], ...]
    split: SplitConfig
    frame_ids: tuple[str, ...]
    annotation_ids: tuple[str, ...]
    dataset_hash: str
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = DATASET_VERSION_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "DatasetVersion":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("DATASET_VERSION_OBJECT_REQUIRED")
        schema = str(payload.get("schema", "") or "")
        if schema != DATASET_VERSION_SCHEMA:
            raise TrainingDatasetProjectError("DATASET_VERSION_SCHEMA_UNSUPPORTED", schema)
        project_revision = payload.get("project_revision")
        if isinstance(project_revision, bool) or not isinstance(project_revision, int) or project_revision < 0:
            raise TrainingDatasetProjectError("DATASET_VERSION_PROJECT_REVISION_INVALID")
        project_hash = str(payload.get("project_hash", "") or "").lower()
        dataset_hash = str(payload.get("dataset_hash", "") or "").lower()
        if not _is_sha256(project_hash):
            raise TrainingDatasetProjectError("DATASET_VERSION_PROJECT_HASH_INVALID")
        if not _is_sha256(dataset_hash):
            raise TrainingDatasetProjectError("DATASET_VERSION_HASH_INVALID")
        class_map_raw = payload.get("class_map", [])
        if not isinstance(class_map_raw, list):
            raise TrainingDatasetProjectError("DATASET_VERSION_CLASS_MAP_INVALID")
        class_map: list[tuple[int, str]] = []
        for item in class_map_raw:
            parsed = AnnotationClass.from_dict({"schema": ANNOTATION_CLASS_SCHEMA, **dict(item)}) if isinstance(item, Mapping) else None
            if parsed is None:
                raise TrainingDatasetProjectError("DATASET_VERSION_CLASS_MAP_INVALID")
            class_map.append((parsed.class_id, parsed.name))
        if [item[0] for item in class_map] != list(range(len(class_map))):
            raise TrainingDatasetProjectError("DATASET_VERSION_CLASS_MAP_INVALID")
        frame_ids = payload.get("frame_ids", [])
        annotation_ids = payload.get("annotation_ids", [])
        if not isinstance(frame_ids, list) or any(not str(item or "").strip() for item in frame_ids):
            raise TrainingDatasetProjectError("DATASET_VERSION_FRAME_IDS_INVALID")
        if not isinstance(annotation_ids, list) or any(not str(item or "").strip() for item in annotation_ids):
            raise TrainingDatasetProjectError("DATASET_VERSION_ANNOTATION_IDS_INVALID")
        return cls(
            dataset_version_id=_required_string(payload.get("dataset_version_id"), code="DATASET_VERSION_ID_INVALID", field_name="dataset_version_id"),
            project_id=_required_string(payload.get("project_id"), code="DATASET_VERSION_PROJECT_ID_INVALID", field_name="project_id"),
            project_revision=project_revision,
            project_hash=project_hash,
            format=_required_string(payload.get("format"), code="DATASET_VERSION_FORMAT_INVALID", field_name="format"),
            class_map=tuple(class_map),
            split=SplitConfig.from_dict(payload.get("split", {})),
            frame_ids=tuple(str(item) for item in frame_ids),
            annotation_ids=tuple(str(item) for item in annotation_ids),
            dataset_hash=dataset_hash,
            extras=_extras(payload, {"schema", "dataset_version_id", "project_id", "project_revision", "project_hash", "format", "class_map", "split", "frame_ids", "annotation_ids", "dataset_hash"}),
            schema=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            self.extras,
            {
                "schema": self.schema,
                "dataset_version_id": self.dataset_version_id,
                "project_id": self.project_id,
                "project_revision": self.project_revision,
                "project_hash": self.project_hash,
                "format": self.format,
                "class_map": [{"class_id": class_id, "name": name} for class_id, name in self.class_map],
                "split": self.split.to_dict(),
                "frame_ids": list(self.frame_ids),
                "annotation_ids": list(self.annotation_ids),
                "dataset_hash": self.dataset_hash,
            },
        )


@dataclass(frozen=True)
class AnnotationProject:
    project_id: str
    display_name: str
    revision: int
    project_hash: str
    classes: tuple[AnnotationClass, ...]
    frames: tuple[FrameRecord, ...]
    annotations: tuple[AnnotationRecord, ...]
    tracks: tuple[AnnotationTrack, ...]
    hard_samples: tuple[HardSampleRecord, ...]
    split: SplitConfig
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = ANNOTATION_PROJECT_SCHEMA
    contract: str = ANNOTATION_PROJECT_CONTRACT

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AnnotationProject":
        if not isinstance(payload, Mapping):
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_OBJECT_REQUIRED")
        schema = str(payload.get("schema", "") or "")
        contract = str(payload.get("contract", "") or "")
        if schema != ANNOTATION_PROJECT_SCHEMA:
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_SCHEMA_UNSUPPORTED", schema)
        if contract != ANNOTATION_PROJECT_CONTRACT:
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_CONTRACT_UNSUPPORTED", contract)
        project_id = _required_string(payload.get("project_id"), code="ANNOTATION_PROJECT_ID_INVALID", field_name="project_id")
        display_name = _required_string(
            payload.get("display_name"), code="ANNOTATION_PROJECT_DISPLAY_NAME_INVALID", field_name="display_name"
        )
        revision = payload.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_REVISION_INVALID")
        project_hash = str(payload.get("project_hash", "") or "").lower()
        if not _is_sha256(project_hash):
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_HASH_INVALID")
        for field_name in ("classes", "frames", "annotations", "tracks", "hard_samples"):
            if not isinstance(payload.get(field_name, []), list):
                raise TrainingDatasetProjectError("ANNOTATION_PROJECT_COLLECTION_INVALID", field_name)
        project = cls(
            project_id=project_id,
            display_name=display_name,
            revision=revision,
            project_hash=project_hash,
            classes=tuple(AnnotationClass.from_dict(item) for item in payload.get("classes", [])),
            frames=tuple(FrameRecord.from_dict(item) for item in payload.get("frames", [])),
            annotations=tuple(AnnotationRecord.from_dict(item) for item in payload.get("annotations", [])),
            tracks=tuple(AnnotationTrack.from_dict(item) for item in payload.get("tracks", [])),
            hard_samples=tuple(HardSampleRecord.from_dict(item) for item in payload.get("hard_samples", [])),
            split=SplitConfig.from_dict(payload.get("split", {})),
            extras=_extras(
                payload,
                {
                    "schema",
                    "contract",
                    "project_id",
                    "display_name",
                    "revision",
                    "project_hash",
                    "classes",
                    "frames",
                    "annotations",
                    "tracks",
                    "hard_samples",
                    "split",
                },
            ),
            schema=schema,
            contract=contract,
        )
        validate_annotation_project(project)
        expected_hash = _project_hash(project.to_dict())
        if project.project_hash != expected_hash:
            raise TrainingDatasetProjectError(
                "ANNOTATION_PROJECT_HASH_MISMATCH",
                f"expected={expected_hash}; actual={project.project_hash}",
            )
        return project

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            self.extras,
            {
                "schema": self.schema,
                "contract": self.contract,
                "project_id": self.project_id,
                "display_name": self.display_name,
                "revision": self.revision,
                "project_hash": self.project_hash,
                "classes": [item.to_dict() for item in self.classes],
                "frames": [item.to_dict() for item in self.frames],
                "annotations": [item.to_dict() for item in self.annotations],
                "tracks": [item.to_dict() for item in self.tracks],
                "hard_samples": [item.to_dict() for item in self.hard_samples],
                "split": self.split.to_dict(),
            },
        )

    def with_commit_hash(self) -> "AnnotationProject":
        payload = self.to_dict()
        payload["project_hash"] = _project_hash(payload)
        return AnnotationProject.from_dict(payload)

    def class_ids_by_name(self) -> dict[str, int]:
        """Resolve current names and historical names recorded in class-bound evidence."""
        return {**self.extras.get(CLASS_NAME_HISTORY_KEY, {}),
                **{item.name: item.class_id for item in self.classes}}


def validate_annotation_project(project: AnnotationProject) -> None:
    class_ids = [item.class_id for item in project.classes]
    class_names = [item.name for item in project.classes]
    if len(class_ids) != len(set(class_ids)):
        raise TrainingDatasetProjectError("ANNOTATION_CLASS_ID_DUPLICATE")
    if len(class_names) != len(set(class_names)):
        raise TrainingDatasetProjectError("ANNOTATION_CLASS_NAME_DUPLICATE")
    if sorted(class_ids) != list(range(len(class_ids))):
        raise TrainingDatasetProjectError("ANNOTATION_CLASS_IDS_MUST_BE_CONTIGUOUS", repr(class_ids))
    class_id_set = set(class_ids)
    history = project.extras.get(CLASS_NAME_HISTORY_KEY, {})
    if not isinstance(history, Mapping) or any(
        not isinstance(name, str) or not name or name != name.strip() or name in class_names
        or type(class_id) is not int or class_id not in class_id_set
        for name, class_id in history.items()
    ):
        raise TrainingDatasetProjectError("ANNOTATION_CLASS_NAME_HISTORY_INVALID")

    frames_by_id = {item.frame_id: item for item in project.frames}
    if len(frames_by_id) != len(project.frames):
        raise TrainingDatasetProjectError("FRAME_ID_DUPLICATE")
    paths = [item.relative_path for item in project.frames]
    if len(paths) != len(set(paths)):
        raise TrainingDatasetProjectError("FRAME_PATH_DUPLICATE")

    annotations_by_id = {item.annotation_id: item for item in project.annotations}
    if len(annotations_by_id) != len(project.annotations):
        raise TrainingDatasetProjectError("ANNOTATION_ID_DUPLICATE")
    for annotation in project.annotations:
        frame = frames_by_id.get(annotation.frame_id)
        if frame is None:
            raise TrainingDatasetProjectError("ANNOTATION_FRAME_NOT_FOUND", annotation.frame_id)
        if annotation.class_id not in class_id_set:
            raise TrainingDatasetProjectError("ANNOTATION_CLASS_NOT_FOUND", str(annotation.class_id))
        bbox = annotation.bbox
        if bbox.x + bbox.width > frame.width + 1e-9 or bbox.y + bbox.height > frame.height + 1e-9:
            raise TrainingDatasetProjectError(
                "ANNOTATION_BBOX_OUT_OF_BOUNDS",
                f"annotation_id={annotation.annotation_id}; frame={frame.width}x{frame.height}; bbox={bbox.to_dict()}",
            )

    tracks_by_id = {item.track_id: item for item in project.tracks}
    if len(tracks_by_id) != len(project.tracks):
        raise TrainingDatasetProjectError("ANNOTATION_TRACK_ID_DUPLICATE")
    for track in project.tracks:
        if track.class_id not in class_id_set:
            raise TrainingDatasetProjectError("ANNOTATION_TRACK_CLASS_NOT_FOUND", str(track.class_id))
        if len(track.annotation_ids) != len(set(track.annotation_ids)):
            raise TrainingDatasetProjectError("ANNOTATION_TRACK_ANNOTATION_DUPLICATE", track.track_id)
        for annotation_id in track.annotation_ids:
            annotation = annotations_by_id.get(annotation_id)
            if annotation is None:
                raise TrainingDatasetProjectError("ANNOTATION_TRACK_ANNOTATION_NOT_FOUND", annotation_id)
            if annotation.class_id != track.class_id:
                raise TrainingDatasetProjectError("ANNOTATION_TRACK_CLASS_MISMATCH", annotation_id)
            if annotation.track_id and annotation.track_id != track.track_id:
                raise TrainingDatasetProjectError("ANNOTATION_TRACK_BACKREF_MISMATCH", annotation_id)

    hard_samples_by_id = {item.hard_sample_id: item for item in project.hard_samples}
    if len(hard_samples_by_id) != len(project.hard_samples):
        raise TrainingDatasetProjectError("HARD_SAMPLE_ID_DUPLICATE")
    for sample in project.hard_samples:
        if sample.frame_id not in frames_by_id:
            raise TrainingDatasetProjectError("HARD_SAMPLE_FRAME_NOT_FOUND", sample.frame_id)
        for annotation_id in sample.annotation_ids:
            if annotation_id not in annotations_by_id:
                raise TrainingDatasetProjectError("HARD_SAMPLE_ANNOTATION_NOT_FOUND", annotation_id)

    if "gameplay_strategy_teaching" in project.extras:
        from automation_studio.gameplay_strategy_teaching import teaching_records
        teaching_records(project)  # typed shape/identity; source links are revalidated by consumers
    if "gameplay_mechanic_teaching" in project.extras:
        from automation_studio.gameplay_mechanic_teaching import mechanic_records
        mechanic_records(project)
    if "gameplay_video_recordings" in project.extras:
        from automation_studio.gameplay_video import video_assets
        video_assets(project)


def background_annotation_sets(project: AnnotationProject) -> dict[str, list[AnnotationRecord]]:
    """Use the same non-rejected label set as YOLO export."""
    result: dict[str, list[AnnotationRecord]] = {}
    for annotation in sorted(project.annotations, key=lambda item: item.annotation_id):
        if annotation.review_status != "rejected":
            result.setdefault(annotation.frame_id, []).append(annotation)
    return result


def annotated_background_review_matches(
    review: Mapping[str, Any], frame: FrameRecord, project: AnnotationProject,
    annotations: Sequence[AnnotationRecord],
) -> bool:
    return bool(
        isinstance(review, Mapping) and review.get("schema") == "human_annotated_background_review_v0_1"
        and review.get("human_inspected") is True
        and review.get("frame_id") == frame.frame_id
        and review.get("content_sha256") == frame.content_sha256
        and review.get("class_ids") == sorted(item.class_id for item in project.classes)
        and annotations and all(item.review_status == "confirmed" for item in annotations)
        and review.get("annotations_sha256") == _sha256_value([item.to_dict() for item in annotations])
    )


def _empty_project(
    *,
    project_id: str,
    display_name: str,
    classes: Sequence[str],
    split: SplitConfig,
    extras: Mapping[str, Any] | None = None,
) -> AnnotationProject:
    class_records = tuple(AnnotationClass(index, str(name).strip()) for index, name in enumerate(classes))
    if any(not item.name for item in class_records):
        raise TrainingDatasetProjectError("ANNOTATION_CLASS_NAME_INVALID")
    project = AnnotationProject(
        project_id=_required_string(project_id, code="ANNOTATION_PROJECT_ID_INVALID", field_name="project_id"),
        display_name=_required_string(display_name, code="ANNOTATION_PROJECT_DISPLAY_NAME_INVALID", field_name="display_name"),
        revision=0,
        project_hash="sha256:" + ("0" * 64),
        classes=class_records,
        frames=(),
        annotations=(),
        tracks=(),
        hard_samples=(),
        split=split,
        extras=deepcopy(dict(extras or {})),
    )
    payload = project.to_dict()
    payload["project_hash"] = _project_hash(payload)
    return AnnotationProject.from_dict(payload)


def _read_image_dimensions(payload: bytes, suffix: str) -> tuple[int, int]:
    suffix = suffix.lower()
    if suffix == ".png":
        if len(payload) < 24 or payload[:8] != b"\x89PNG\r\n\x1a\n":
            raise TrainingDatasetProjectError("IMAGE_FORMAT_INVALID", "png")
        return struct.unpack(">II", payload[16:24])
    if suffix in {".jpg", ".jpeg"}:
        if len(payload) < 4 or payload[:2] != b"\xff\xd8":
            raise TrainingDatasetProjectError("IMAGE_FORMAT_INVALID", "jpeg")
        index = 2
        while index + 4 <= len(payload):
            if payload[index] != 0xFF:
                index += 1
                continue
            while index < len(payload) and payload[index] == 0xFF:
                index += 1
            if index >= len(payload):
                break
            marker = payload[index]
            index += 1
            if marker in {0xD8, 0xD9}:
                continue
            if index + 2 > len(payload):
                break
            segment_length = int.from_bytes(payload[index:index + 2], "big")
            if segment_length < 2 or index + segment_length > len(payload):
                break
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                if segment_length < 7:
                    break
                height = int.from_bytes(payload[index + 3:index + 5], "big")
                width = int.from_bytes(payload[index + 5:index + 7], "big")
                if width > 0 and height > 0:
                    return width, height
                break
            index += segment_length
        raise TrainingDatasetProjectError("IMAGE_DIMENSIONS_UNREADABLE", "jpeg")
    if suffix == ".bmp":
        if len(payload) < 26 or payload[:2] != b"BM":
            raise TrainingDatasetProjectError("IMAGE_FORMAT_INVALID", "bmp")
        width = int.from_bytes(payload[18:22], "little", signed=True)
        height = abs(int.from_bytes(payload[22:26], "little", signed=True))
        if width <= 0 or height <= 0:
            raise TrainingDatasetProjectError("IMAGE_DIMENSIONS_UNREADABLE", "bmp")
        return width, height
    if suffix == ".gif":
        if len(payload) < 10 or payload[:6] not in {b"GIF87a", b"GIF89a"}:
            raise TrainingDatasetProjectError("IMAGE_FORMAT_INVALID", "gif")
        width = int.from_bytes(payload[6:8], "little")
        height = int.from_bytes(payload[8:10], "little")
        if width <= 0 or height <= 0:
            raise TrainingDatasetProjectError("IMAGE_DIMENSIONS_UNREADABLE", "gif")
        return width, height
    if suffix == ".webp":
        if len(payload) < 30 or payload[:4] != b"RIFF" or payload[8:12] != b"WEBP":
            raise TrainingDatasetProjectError("IMAGE_FORMAT_INVALID", "webp")
        chunk = payload[12:16]
        if chunk == b"VP8X" and len(payload) >= 30:
            width = 1 + int.from_bytes(payload[24:27], "little")
            height = 1 + int.from_bytes(payload[27:30], "little")
            return width, height
        if chunk == b"VP8L" and len(payload) >= 25 and payload[20] == 0x2F:
            bits = int.from_bytes(payload[21:25], "little")
            width = 1 + (bits & 0x3FFF)
            height = 1 + ((bits >> 14) & 0x3FFF)
            return width, height
        if chunk == b"VP8 ":
            marker = payload.find(b"\x9d\x01\x2a", 20)
            if marker >= 0 and marker + 7 <= len(payload):
                width = int.from_bytes(payload[marker + 3:marker + 5], "little") & 0x3FFF
                height = int.from_bytes(payload[marker + 5:marker + 7], "little") & 0x3FFF
                if width > 0 and height > 0:
                    return width, height
        raise TrainingDatasetProjectError("IMAGE_DIMENSIONS_UNREADABLE", "webp")
    raise TrainingDatasetProjectError("IMAGE_FORMAT_UNSUPPORTED", suffix)


@dataclass(frozen=True)
class ProjectCommitResult:
    ok: bool
    committed: bool
    project: AnnotationProject | None
    path: str
    error_code: str = ""
    detail: str = ""


@dataclass(frozen=True)
class ImageImportResult:
    imported: tuple[FrameRecord, ...]
    existing: tuple[FrameRecord, ...]
    project: AnnotationProject


@dataclass(frozen=True)
class DetachedFrameImportResult:
    frame: FrameRecord
    imported: bool
    project: AnnotationProject


@dataclass(frozen=True)
class DetachedFrameSequenceSpec:
    """One already-detached image file in an ordered acquisition sequence."""

    source_path: str
    source_kind: str = "detached_frame_sequence"
    source_name: str = ""
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DetachedFrameSequenceImportResult:
    project: AnnotationProject
    frames: tuple[FrameRecord, ...]
    imported_frame_ids: tuple[str, ...]
    reused_frame_ids: tuple[str, ...]
    committed: bool


@dataclass(frozen=True)
class GeneratedAnnotationSpec:
    class_id: int
    bbox: BoundingBox
    source: str = "asset_synthetic"
    review_status: str = "confirmed"
    annotation_id: str = ""
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GeneratedFrameSpec:
    payload: bytes
    annotations: tuple[GeneratedAnnotationSpec, ...]
    suffix: str = ".png"
    source_kind: str = "synthetic_composite"
    source_name: str = ""
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GeneratedFrameCommitResult:
    project: AnnotationProject
    frames: tuple[FrameRecord, ...]
    annotations: tuple[AnnotationRecord, ...]
    imported_frame_ids: tuple[str, ...]
    reused_frame_ids: tuple[str, ...]
    committed: bool


@dataclass(frozen=True)
class GeneratedFrameRemovalResult:
    project: AnnotationProject
    removed_frames: tuple[FrameRecord, ...]
    removed_annotations: tuple[AnnotationRecord, ...]
    orphaned_files: tuple[str, ...]
    committed: bool


@dataclass(frozen=True)
class BackgroundCandidateRemovalPreview:
    project_id: str
    project_revision: int
    project_hash: str
    frames: tuple[FrameRecord, ...]
    files: tuple[tuple[str, str, int], ...]
    references: tuple[tuple[str, str, int], ...]
    fingerprint: str

    @property
    def can_remove(self) -> bool:
        return not self.references


@dataclass(frozen=True)
class RecordingSequenceDeletionPreview:
    project_id: str
    project_revision: int
    project_hash: str
    sequence_id: str
    frame_count: int
    kind: str
    files: tuple[tuple[str, str, int], ...]
    references: tuple[tuple[str, int], ...]
    fingerprint: str

    @property
    def can_delete(self) -> bool:
        return not self.references

    @property
    def reclaimable_bytes(self) -> int:
        return sum(size for _path, _digest, size in self.files) if self.can_delete else 0


@dataclass(frozen=True)
class RecordingSequenceDeletionResult:
    project: AnnotationProject
    sequence_id: str
    frame_count: int
    reclaimed_bytes: int
    pending_files: tuple[str, ...]
    committed: bool = True


@dataclass(frozen=True)
class RecordingFileIntegrity:
    relative_path: str
    expected_hash: str
    actual_hash: str
    size: int
    status: str
    reason: str = ""


@dataclass(frozen=True)
class RecordingSequenceIntegrity:
    sequence_id: str
    frame_count: int
    kind: str
    files: tuple[RecordingFileIntegrity, ...]
    problems: tuple[str, ...]
    references: tuple[tuple[str, int], ...]

    @property
    def can_remove_registration(self) -> bool:
        # Unsafe/ambiguous identity is not repair authority. Intact recordings
        # must use the normal deletion transaction, never this restricted path.
        return bool(self.sequence_id and self.problems) and not self.references and bool(self.files) and all(
            f.status in {"NORMAL", "MISSING", "HASH_MISMATCH"} for f in self.files)


@dataclass(frozen=True)
class RecordingIntegrityReport:
    project_id: str
    project_revision: int
    project_hash: str
    sequences: tuple[RecordingSequenceIntegrity, ...]
    fingerprint: str


@dataclass(frozen=True)
class RecordingRegistrationRepairResult:
    project: AnnotationProject
    sequence_id: str
    backup_path: str
    integrity_ok: bool
    integrity_error: str
    commit_warning: str = ""


@dataclass(frozen=True)
class YoloExportReceipt:
    ok: bool
    output_dir: str
    dataset_version_id: str
    dataset_hash: str
    project_id: str
    project_revision: int
    project_hash: str
    image_count: int
    annotation_count: int
    split_counts: dict[str, int]
    no_runner: bool = True
    no_input: bool = True
    no_model_promotion: bool = True
    schema: str = YOLO_EXPORT_RECEIPT_SCHEMA
    contract: str = ANNOTATION_PROJECT_CONTRACT
    single_recording_group_warning: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": self.schema,
            "contract": self.contract,
            "ok": self.ok,
            "output_dir": self.output_dir,
            "dataset_version_id": self.dataset_version_id,
            "dataset_hash": self.dataset_hash,
            "project_id": self.project_id,
            "project_revision": self.project_revision,
            "project_hash": self.project_hash,
            "image_count": self.image_count,
            "annotation_count": self.annotation_count,
            "split_counts": dict(self.split_counts),
            "no_runner": self.no_runner,
            "no_input": self.no_input,
            "no_model_promotion": self.no_model_promotion,
        }
        if self.single_recording_group_warning:
            payload["single_recording_group_warning"] = True
        return payload


class AnnotationProjectStore:
    """Relocatable, atomic, cross-process locked annotation-project store."""

    def __init__(self, project_root: str | Path, *, read_only=False) -> None:
        self.read_only = read_only
        self.root = Path(project_root).expanduser().resolve(strict=False)
        self.path = self.root / PROJECT_FILENAME
        self.frame_root = self.root / FRAME_DIRNAME
        self._lock_path = self.root / f".{PROJECT_FILENAME}.lock"
        self._thread_lock = threading.RLock()
        self._frame_snapshot: tuple[tuple[int, int, int, int], str, dict[str, FrameRecord]] | None = None

    def _project_file_stamp(self) -> tuple[int, int, int, int]:
        stat = self.path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns, stat.st_ino

    def _remember_frame_snapshot(self, project: AnnotationProject, stamp: tuple[int, int, int, int]) -> None:
        self._frame_snapshot = (stamp, project.project_hash, {frame.frame_id: frame for frame in project.frames})

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        if self.read_only:
            raise TrainingDatasetProjectError('ANNOTATION_PROJECT_READ_ONLY')
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def create(
        self,
        *,
        project_id: str,
        display_name: str,
        classes: Sequence[str],
        split: SplitConfig | None = None,
        extras: Mapping[str, Any] | None = None,
    ) -> AnnotationProject:
        with self._thread_lock:
            with self._exclusive_file_lock():
                if self.path.exists():
                    raise TrainingDatasetProjectError("ANNOTATION_PROJECT_ALREADY_EXISTS", str(self.path))
                self.frame_root.mkdir(parents=True, exist_ok=True)
                project = _empty_project(
                    project_id=project_id,
                    display_name=display_name,
                    classes=classes,
                    split=split or SplitConfig(),
                    extras=extras,
                )
                self._atomic_write_unlocked(project)
                return project

    def load(self, *, verify_frame_files: bool = True) -> AnnotationProject:
        with self._thread_lock:
            if self.read_only:
                before = self.path.read_bytes()
                project = self._load_unlocked(verify_frame_files=verify_frame_files)
                if self.path.read_bytes() != before:
                    raise TrainingDatasetProjectError('ANNOTATION_PROJECT_CHANGED_DURING_READ')
                return project
            with self._exclusive_file_lock():
                return self._load_unlocked(verify_frame_files=verify_frame_files)

    def _load_unlocked(self, *, verify_frame_files: bool = True) -> AnnotationProject:
        if not self.path.is_file():
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_NOT_FOUND", str(self.path))
        try:
            stamp = self._project_file_stamp()
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_READ_FAILED", str(exc)) from exc
        project = AnnotationProject.from_dict(payload)
        if verify_frame_files:
            self._verify_frame_files_unlocked(project)
        if self._project_file_stamp() != stamp:
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_CHANGED_DURING_READ")
        self._remember_frame_snapshot(project, stamp)
        return project

    def _verify_frame_files_unlocked(self, project: AnnotationProject) -> None:
        for frame in project.frames:
            self._read_frame_bytes_unlocked(frame)
        from automation_studio.gameplay_video import video_assets
        for asset in video_assets(project):
            self._verify_video_files_unlocked(asset)

    def _verify_video_files_unlocked(self, asset: Mapping[str, Any]) -> None:
        from automation_studio.gameplay_video import media_path, file_hash, read_index
        for path_key, hash_key in (("media_path", "media_sha256"), ("index_path", "index_sha256")):
            path = media_path(self.root, asset[path_key])
            if file_hash(path) != asset[hash_key]:
                raise TrainingDatasetProjectError("VIDEO_CONTENT_CHANGED")
        read_index(media_path(self.root, asset["index_path"]), frame_count=asset["frame_count"])

    def _verify_teaching_recording_unlocked(self, project: AnnotationProject, sequence_id: str) -> None:
        from automation_studio.gameplay_video import video_assets
        from automation_studio.gameplay_strategy_teaching import sequence_frames

        asset = next((asset for asset in video_assets(project) if asset["sequence_id"] == sequence_id), None)
        if asset is not None:
            self._verify_video_files_unlocked(asset)
        else:
            for frame in sequence_frames(project, sequence_id):
                self._read_frame_bytes_unlocked(frame)

    def import_video_recording(self, media_source: Path, index_source: Path, asset: Mapping[str, Any], *,
            expected_revision: int | None = None, expected_project_hash: str | None = None,
            new_project: Mapping[str, Any] | None = None) -> AnnotationProject:
        """Publish compressed evidence through this existing Dataset transaction.

        No empty Dataset is published before Save. All files are relative and
        content bound; failures roll back only this import's unique directory.
        """
        from automation_studio.gameplay_video import VIDEO_KEY, video_assets, read_index, validate_video, file_hash
        normalized = deepcopy(dict(asset))
        initial = (_empty_project(**dict(new_project), split=SplitConfig()) if new_project is not None else None)
        if initial is not None and (expected_revision is not None or expected_project_hash is not None):
            raise TrainingDatasetProjectError("VIDEO_NEW_PROJECT_INVALID")
        video_assets(replace(initial or _empty_project(project_id="validation", display_name="validation",
            classes=[], split=SplitConfig()), extras={VIDEO_KEY: [normalized]}))
        rows = read_index(index_source, frame_count=normalized["frame_count"])
        validate_video(media_source, normalized, rows)
        if file_hash(media_source) != normalized["media_sha256"] or file_hash(index_source) != normalized["index_sha256"]:
            raise TrainingDatasetProjectError("VIDEO_SOURCE_CHANGED")
        # Destination names are allocated by this owner, never by caller metadata.
        directory = self.root / "videos" / normalized["sequence_id"]
        if not directory.resolve().is_relative_to(self.root):
            raise TrainingDatasetProjectError("VIDEO_PATH_ESCAPES_DATASET")
        normalized.update(media_path=f"videos/{normalized['sequence_id']}/recording.mp4",
            index_path=f"videos/{normalized['sequence_id']}/frames.json")
        with self._thread_lock:
            with self._exclusive_file_lock():
                if initial is not None:
                    if self.path.exists() or any(p != self._lock_path for p in self.root.iterdir()):
                        raise TrainingDatasetProjectError("VIDEO_NEW_LOCATION_NOT_EMPTY")
                    project = initial
                else:
                    project = self._load_unlocked(verify_frame_files=True)
                    if expected_revision is None or expected_project_hash != project.project_hash:
                        raise TrainingDatasetProjectError("VIDEO_PROJECT_CHANGED")
                    self._ensure_expected_revision(project, expected_revision)
                if any(a["sequence_id"] == normalized["sequence_id"] for a in video_assets(project)):
                    raise TrainingDatasetProjectError("VIDEO_ID_DUPLICATE")
                directory.mkdir(parents=True, exist_ok=False)
                try:
                    for source, name, digest in ((media_source, "recording.mp4", normalized["media_sha256"]),
                            (index_source, "frames.json", normalized["index_sha256"])):
                        destination = directory / name
                        shutil.copyfile(source, destination)
                        with destination.open("r+b") as handle:
                            os.fsync(handle.fileno())
                        if file_hash(destination) != digest:
                            raise TrainingDatasetProjectError("VIDEO_SOURCE_CHANGED")
                    committed = self._committed_project(project,
                        **{VIDEO_KEY: [*video_assets(project), normalized]})
                    self._atomic_write_unlocked(committed)
                    return committed
                except Exception:
                    for name in ("recording.mp4", "frames.json"):
                        (directory / name).unlink(missing_ok=True)
                    directory.rmdir()
                    raise

    def _read_frame_bytes_unlocked(self, frame: FrameRecord) -> bytes:
        path = (self.root / Path(frame.relative_path)).resolve(strict=False)
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise TrainingDatasetProjectError("FRAME_PATH_ESCAPES_PROJECT", frame.relative_path) from exc
        if not path.is_file():
            raise TrainingDatasetProjectError("FRAME_FILE_MISSING", frame.relative_path)
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise TrainingDatasetProjectError("FRAME_FILE_UNREADABLE", str(exc)) from exc
        actual = _sha256_bytes(payload)
        if actual != frame.content_sha256:
            raise TrainingDatasetProjectError(
                "FRAME_FILE_HASH_MISMATCH",
                f"frame_id={frame.frame_id}; expected={frame.content_sha256}; actual={actual}",
            )
        return payload

    def _verify_frame_unlocked(self, project: AnnotationProject, frame_id: str, *, missing_code: str) -> None:
        frame = next((frame for frame in project.frames if frame.frame_id == frame_id), None)
        if frame is None:
            raise TrainingDatasetProjectError(missing_code, frame_id)
        self._read_frame_bytes_unlocked(frame)

    def read_frame_bytes(self, frame_id: str, *, expected_project_hash: str) -> bytes:
        """Return exact durable pixels for a review cursor, never a live frame.

        Decode these same verified bytes rather than reopening an unchecked file.
        Checking one selected frame avoids rehashing an entire recording per seek.
        """
        with self._thread_lock, (nullcontext() if self.read_only else self._exclusive_file_lock()):
            snapshot = self._frame_snapshot
            if (snapshot is None or snapshot[1] != expected_project_hash
                    or not self.path.is_file() or self._project_file_stamp() != snapshot[0]):
                project = self._load_unlocked(verify_frame_files=False)
                if project.project_hash != expected_project_hash:
                    raise TrainingDatasetProjectError("REPLAY_REVIEW_PROJECT_CHANGED")
                snapshot = self._frame_snapshot
            frame = snapshot[2].get(frame_id)
            if frame is None:
                raise TrainingDatasetProjectError("REPLAY_REVIEW_FRAME_NOT_FOUND", frame_id)
            data = self._read_frame_bytes_unlocked(frame)
            if self.read_only and self._project_file_stamp() != snapshot[0]:
                raise TrainingDatasetProjectError("ANNOTATION_PROJECT_CHANGED_DURING_READ")
            return data

    def _atomic_write_unlocked(self, project: AnnotationProject) -> None:
        validate_annotation_project(project)
        payload = project.to_dict()
        expected_hash = _project_hash(payload)
        if project.project_hash != expected_hash:
            raise TrainingDatasetProjectError(
                "ANNOTATION_PROJECT_HASH_MISMATCH",
                f"expected={expected_hash}; actual={project.project_hash}",
            )
        self.root.mkdir(parents=True, exist_ok=True)
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=f".{PROJECT_FILENAME}.",
                suffix=".tmp",
                dir=self.root,
                delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
            self._remember_frame_snapshot(project, self._project_file_stamp())
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _committed_project(base: AnnotationProject, **updates: Any) -> AnnotationProject:
        payload = base.to_dict()
        payload.update(deepcopy(updates))
        payload["revision"] = base.revision + 1
        payload["project_hash"] = "sha256:" + ("0" * 64)
        payload["project_hash"] = _project_hash(payload)
        return AnnotationProject.from_dict(payload)

    def _ensure_expected_revision(self, project: AnnotationProject, expected_revision: int | None) -> None:
        if expected_revision is None:
            return
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise TrainingDatasetProjectError("ANNOTATION_PROJECT_EXPECTED_REVISION_INVALID")
        if project.revision != expected_revision:
            raise TrainingDatasetProjectError(
                "ANNOTATION_PROJECT_REVISION_CONFLICT",
                f"expected={expected_revision}; actual={project.revision}",
            )

    def _recording_delete_path(self, relative: str) -> Path:
        """Exact Store-owned file only; never follow links or remove a tree."""
        normalized = _relative_posix_path(relative, code="RECORDING_DELETE_PATH_INVALID", field_name="file")
        parts = Path(normalized).parts
        if len(parts) < 2 or parts[0] not in {FRAME_DIRNAME, "videos"}:
            raise TrainingDatasetProjectError("RECORDING_DELETE_PATH_NOT_OWNED", relative)
        path = self.root / normalized
        if path.resolve(strict=False) != path or not path.is_relative_to(self.root):
            raise TrainingDatasetProjectError("RECORDING_DELETE_PATH_LINK_OR_ESCAPE", relative)
        for item in (path, *path.parents):
            if item == self.root: break
            try: info = item.lstat()
            except FileNotFoundError: continue
            if item.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                raise TrainingDatasetProjectError("RECORDING_DELETE_PATH_LINK_OR_ESCAPE", relative)
        if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
            raise TrainingDatasetProjectError("RECORDING_DELETE_FILE_NOT_EXCLUSIVE", relative)
        return path

    def _recording_references(self, project: AnnotationProject, sequence_id: str, frame_ids: set[str],
            paths: set[str], *, omit_selected: bool = False, fingerprint: str = "") -> tuple[tuple[str, int], ...]:
        from automation_studio.gameplay_video import VIDEO_KEY
        annotations = {a.annotation_id for a in project.annotations if a.frame_id in frame_ids}
        tokens = {sequence_id, fingerprint, *frame_ids, *annotations, *paths} - {""}
        path_tokens = {os.path.normcase(p) for p in paths}
        path_tokens.update(os.path.normcase(str(self.root / p)) for p in paths)
        def referenced(value, depth=0):
            if depth > 100:
                raise TrainingDatasetProjectError("RECORDING_DELETE_REFERENCE_DEPTH_UNSUPPORTED")
            if isinstance(value, str):
                if (value in tokens or value.replace("\\", "/") in tokens
                    or os.path.normcase(value) in path_tokens
                    or value.startswith(sequence_id + ".frame.")): return True
                if value.replace("\\", "/").startswith(("frames/", "videos/")) or Path(value).is_absolute():
                    try: resolved = os.path.normcase(str((self.root / value).resolve(strict=False)))
                    except (OSError, RuntimeError) as exc:
                        raise TrainingDatasetProjectError("RECORDING_DELETE_REFERENCE_PATH_UNPROVEN", type(exc).__name__) from exc
                    return resolved in path_tokens
                return False
            if isinstance(value, Mapping):
                return any(referenced(k, depth+1) or referenced(v, depth+1) for k, v in value.items())
            if isinstance(value, (list, tuple)):
                return any(referenced(v, depth+1) for v in value)
            return False
        payload = project.to_dict()
        if omit_selected:
            payload["frames"] = [f.to_dict() for f in project.frames if f.frame_id not in frame_ids]
            if VIDEO_KEY in payload:
                payload[VIDEO_KEY] = [a for a in payload[VIDEO_KEY] if a["sequence_id"] != sequence_id]
        labels = {"annotations": "标注", "tracks": "AnnotationTrack", "hard_samples": "HardSample",
            "gameplay_strategy_teaching": "教学", "gameplay_mechanic_teaching": "机制"}
        found = []
        for key, value in payload.items():
            # Count records, while also examining unknown preserved extensions.
            values = value if isinstance(value, list) else [value]
            if isinstance(value, Mapping):
                records = value.get("records", value.get("mechanics"))
                if isinstance(records, list): values = records
            count = sum(bool(referenced(v)) for v in values)
            if count: found.append((labels.get(key, "其他正式引用：" + key), count))
        return tuple(sorted(found))

    def _recording_delete_preview_unlocked(self, project: AnnotationProject, sequence_id: str) -> RecordingSequenceDeletionPreview:
        from automation_studio.gameplay_strategy_teaching import sequence_frames, sequence_fingerprint
        from automation_studio.gameplay_video import video_assets, file_hash, read_index
        if not isinstance(sequence_id, str) or not sequence_id.strip():
            raise TrainingDatasetProjectError("RECORDING_DELETE_SELECT_SEQUENCE", "全部保存帧不能删除")
        assets = video_assets(project)
        asset = next((a for a in assets if a["sequence_id"] == sequence_id), None)
        images = tuple(f for f in project.frames if isinstance(f.extras.get("capture_sequence"), Mapping)
            and f.extras["capture_sequence"].get("sequence_id") == sequence_id)
        if asset and images:
            raise TrainingDatasetProjectError("RECORDING_DELETE_SEQUENCE_ID_AMBIGUOUS")
        frames = sequence_frames(project, sequence_id)  # existing exact order/identity contract
        ids = {f.frame_id for f in images}
        files = ([(asset["media_path"], asset["media_sha256"]), (asset["index_path"], asset["index_sha256"])]
            if asset else [(f.relative_path, f.content_sha256) for f in images])
        if len(files) > 200_000:
            raise TrainingDatasetProjectError("RECORDING_DELETE_FILE_BUDGET")
        if len({os.path.normcase(p) for p, _h in files}) != len(files):
            raise TrainingDatasetProjectError("RECORDING_DELETE_FILE_IDENTITY_AMBIGUOUS")
        checked = []
        for relative, digest in files:
            path = self._recording_delete_path(relative)
            if file_hash(path) != digest:
                raise TrainingDatasetProjectError("RECORDING_DELETE_FILE_CHANGED", relative)
            checked.append((relative, digest, path.stat().st_size))
        if asset:
            read_index(self._recording_delete_path(asset["index_path"]), frame_count=asset["frame_count"],
                expected_sha256=asset["index_sha256"])
        refs = self._recording_references(project, sequence_id, ids, {p for p, _h in files},
            omit_selected=True, fingerprint=sequence_fingerprint(project, sequence_id))
        pin = _sha256_value({"root": str(self.root), "project_id": project.project_id,
            "project_hash": project.project_hash, "sequence_id": sequence_id, "files": checked, "references": refs})
        return RecordingSequenceDeletionPreview(project.project_id, project.revision, project.project_hash,
            sequence_id, len(frames), "H.264 视频" if asset else "离散帧序列", tuple(checked), refs, pin)

    def _recording_integrity_unlocked(self, project: AnnotationProject) -> RecordingIntegrityReport:
        """Metadata-only load is confined to diagnosis; never a Replay session.

        Check every declared sequence, including preserved extension references.
        No decoder, manifest edit, deletion recovery or orphan-file sweep occurs.
        """
        from dataclasses import asdict
        from automation_studio.gameplay_strategy_teaching import sequence_frames, sequence_fingerprint
        from automation_studio.gameplay_video import video_assets, file_hash, read_index
        assets = {a["sequence_id"]: a for a in video_assets(project)}
        image_ids, unsegmented = [], []
        for frame in project.frames:
            capture = frame.extras.get("capture_sequence", {})
            sid = capture.get("sequence_id") if isinstance(capture, Mapping) else None
            if not capture:
                unsegmented.append(frame)
                sid = ""
            elif not isinstance(sid, str) or not sid:
                raise TrainingDatasetProjectError("RECORDING_REPAIR_FRAME_IDENTITY_INVALID", frame.frame_id)
            if sid not in image_ids: image_ids.append(sid)
        if set(image_ids) & set(assets):
            raise TrainingDatasetProjectError("RECORDING_DELETE_SEQUENCE_ID_AMBIGUOUS")
        rows = []
        for sid in [*image_ids, *assets]:
            frames = sequence_frames(project, sid) if sid else tuple(unsegmented)  # metadata only
            asset = assets.get(sid)
            declared = ([(asset["media_path"], asset["media_sha256"]), (asset["index_path"], asset["index_sha256"])]
                if asset else [(f.relative_path, f.content_sha256) for f in frames])
            if len(declared) > 200_000 or len({os.path.normcase(p) for p, _h in declared}) != len(declared):
                raise TrainingDatasetProjectError("RECORDING_REPAIR_FILE_IDENTITY_INVALID")
            checked, problems = [], []
            for relative, digest in declared:
                actual, size, state, reason = "", 0, "NORMAL", ""
                try:
                    path = self._recording_delete_path(relative)
                    if not path.exists():
                        state, reason = "MISSING", "登记文件缺失"
                    else:
                        before = path.stat()
                        actual, size = file_hash(path), before.st_size
                        after = self._recording_delete_path(relative).stat()
                        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                            raise TrainingDatasetProjectError("RECORDING_REPAIR_FILE_CHANGED_DURING_CHECK")
                        if actual != digest: state, reason = "HASH_MISMATCH", "文件与登记哈希不符"
                except (OSError, TrainingDatasetProjectError) as exc:
                    state, reason = "UNSAFE_OR_UNREADABLE", f"{type(exc).__name__}: {exc}"
                checked.append(RecordingFileIntegrity(relative, digest, actual, size, state, reason))
                if state != "NORMAL": problems.append(f"{relative}：{state} · {reason}")
            if asset and all(f.status == "NORMAL" for f in checked):
                try:
                    read_index(self._recording_delete_path(asset["index_path"]), frame_count=asset["frame_count"],
                        expected_sha256=asset["index_sha256"])
                except (OSError, ValueError, TrainingDatasetProjectError) as exc:
                    problems.append(f"PTS 索引无效：{type(exc).__name__}: {exc}")
            refs = self._recording_references(project, sid, set() if asset else {f.frame_id for f in frames},
                {p for p, _h in declared}, omit_selected=True,
                fingerprint=sequence_fingerprint(project, sid) if sid else "")
            rows.append(RecordingSequenceIntegrity(sid, len(frames), "H.264 视频" if asset else "离散帧序列",
                tuple(checked), tuple(problems), refs))
        pin = _sha256_value({"root": str(self.root), "project_id": project.project_id,
            "project_hash": project.project_hash, "sequences": [asdict(r) for r in rows]})
        return RecordingIntegrityReport(project.project_id, project.revision, project.project_hash, tuple(rows), pin)

    def diagnose_recording_sequences(self, *, expected_project_id: str = "") -> RecordingIntegrityReport:
        """Explicit restricted inspection of a structurally valid, possibly incomplete Dataset."""
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=False)
            if expected_project_id and expected_project_id != project.project_id:
                raise TrainingDatasetProjectError("RECORDING_REPAIR_PROJECT_CHANGED")
            return self._recording_integrity_unlocked(project)

    @staticmethod
    def _without_recording_sequence(project: AnnotationProject, sequence_id: str) -> AnnotationProject:
        from automation_studio.gameplay_video import VIDEO_KEY, video_assets
        frames = [f.to_dict() for f in project.frames if not (isinstance(f.extras.get("capture_sequence"), Mapping)
            and f.extras["capture_sequence"].get("sequence_id") == sequence_id)]
        updates = {"frames": frames}
        if VIDEO_KEY in project.extras:
            updates[VIDEO_KEY] = [a for a in video_assets(project) if a["sequence_id"] != sequence_id]
        return AnnotationProjectStore._committed_project(project, **updates)

    def remove_invalid_recording_registration(self, report: RecordingIntegrityReport,
            sequence_id: str) -> RecordingRegistrationRepairResult:
        """Remove only one explicitly confirmed invalid, unreferenced registration.

        Reuses Store locking/CAS, reference checks and atomic persistence. A full
        metadata backup is durable before commit. Surviving media are NEVER
        unlinked: restoring files or resolving a failure must remain possible.
        No automatic rollback can resurrect a deleted registration on restart.
        """
        if not isinstance(report, RecordingIntegrityReport):
            raise TrainingDatasetProjectError("RECORDING_REPAIR_REPORT_REQUIRED")
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=False)
            self._ensure_expected_revision(project, report.project_revision)
            if project.project_id != report.project_id or project.project_hash != report.project_hash:
                raise TrainingDatasetProjectError("RECORDING_REPAIR_PROJECT_CHANGED")
            if any(self.root.glob(".recording-delete-*.json")):
                raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_PENDING")
            current = self._recording_integrity_unlocked(project)
            if current.fingerprint != report.fingerprint:
                raise TrainingDatasetProjectError("RECORDING_REPAIR_DIAGNOSIS_CHANGED", "文件可能已恢复或变化；请重新检查")
            row = next((r for r in current.sequences if r.sequence_id == sequence_id), None)
            if row is None or not row.can_remove_registration:
                raise TrainingDatasetProjectError("RECORDING_REPAIR_REFUSED", "只允许无依赖、身份明确的失效录像段；正常段不可在此移除")
            committed = self._without_recording_sequence(project, sequence_id)
            backup = self.root / (".recording-repair-" + uuid.uuid4().hex + ".backup.json")
            data = {"schema": "recording_registration_repair_backup_v1", "project_id": project.project_id,
                "sequence_id": sequence_id, "before_hash": project.project_hash,
                "after_hash": committed.project_hash, "after_revision": committed.revision,
                "before_manifest": project.to_dict(), "diagnosis_fingerprint": current.fingerprint}
            self._write_recording_delete_journal(backup, data)  # same bounded fsync + atomic writer
            if json.loads(backup.read_text(encoding="utf-8")) != data:
                raise TrainingDatasetProjectError("RECORDING_REPAIR_BACKUP_CHANGED")
            # The backup itself may take time. Recheck filesystem and metadata
            # after it, rather than consuming the first diagnosis indefinitely.
            latest = self._load_unlocked(verify_frame_files=False)
            if latest.project_hash != project.project_hash or self._recording_integrity_unlocked(latest).fingerprint != current.fingerprint:
                raise TrainingDatasetProjectError("RECORDING_REPAIR_DIAGNOSIS_CHANGED_BEFORE_COMMIT")
            warning = ""
            try:
                self._atomic_write_unlocked(committed)
            except Exception as exc:
                actual = self._load_unlocked(verify_frame_files=False)
                if actual.project_hash != committed.project_hash: raise
                warning = f"元数据已经提交；提交后回执异常：{type(exc).__name__}: {exc}"
            # Truthful post-commit state: other invalid segments or concurrent
            # filesystem edits still block Replay. Never label that a rollback.
            error = ""
            try:
                self._verify_frame_files_unlocked(committed)
                latest = self._load_unlocked(verify_frame_files=False)
                if latest.project_hash != committed.project_hash:
                    raise TrainingDatasetProjectError("RECORDING_REPAIR_PROJECT_CHANGED_AFTER_COMMIT")
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            return RecordingRegistrationRepairResult(committed, sequence_id, str(backup), not error, error, warning)

    def inspect_recording_sequence_deletion(self, sequence_id: str, *, expected_project_id: str,
            expected_revision: int, expected_project_hash: str) -> RecordingSequenceDeletionPreview:
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=False)
            self._ensure_expected_revision(project, expected_revision)
            if project.project_id != expected_project_id or project.project_hash != expected_project_hash:
                raise TrainingDatasetProjectError("RECORDING_DELETE_PROJECT_CHANGED")
            return self._recording_delete_preview_unlocked(project, sequence_id)

    def _write_recording_delete_journal(self, path: Path, payload: dict) -> None:
        encoded = json.dumps(payload, sort_keys=True, allow_nan=False).encode("utf-8")
        if len(encoded) > 32 * 1024**2:
            raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_BUDGET")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=self.root,
                    prefix=".recording-delete-", suffix=".tmp", delete=False) as f:
                temporary = Path(f.name)
                f.write(encoded)
                f.flush(); os.fsync(f.fileno())
            os.replace(temporary, path)
            temporary = None
        finally:
            if temporary is not None: temporary.unlink(missing_ok=True)

    def _finish_recording_delete_unlocked(self, project: AnnotationProject, journal: Path, data: dict) -> tuple[int, tuple[str, ...]]:
        from automation_studio.gameplay_video import file_hash
        if data["state"] == "prepared":
            if project.project_hash == data["before_hash"]:
                journal.unlink()  # never committed: all source bytes stay untouched
                return 0, ()
            if project.project_hash != data["after_hash"]:
                return 0, ("删除提交状态无法证明；保留文件和恢复记录",)
            data = dict(data, state="committed")
            self._write_recording_delete_journal(journal, data)
        if project.project_id != data["project_id"] or project.revision < data["after_revision"]:
            raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_IDENTITY_MISMATCH")
        paths = {p for p, _h, _size in data["files"]}
        if self._recording_references(project, data["sequence_id"], set(data["frame_ids"]), paths,
                fingerprint=data["sequence_fingerprint"]):
            return 0, ("文件仍被当前 Dataset 引用；保留文件和恢复记录",)
        reclaimed = 0
        pending = []
        for relative, digest, size in data["files"]:
            try:
                path = self._recording_delete_path(relative)
                if not path.exists(): continue  # already cleaned before an interruption
                before = path.stat()
                if before.st_size != size or file_hash(path) != digest:
                    raise TrainingDatasetProjectError("RECORDING_DELETE_FILE_CHANGED", relative)
                after = self._recording_delete_path(relative).stat()
                if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                        != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
                    raise TrainingDatasetProjectError("RECORDING_DELETE_FILE_CHANGED", relative)
                path.unlink()
                reclaimed += size
            except (OSError, TrainingDatasetProjectError) as exc:
                pending.append(f"{relative}：{type(exc).__name__}: {exc}")
        if not pending: journal.unlink()
        return reclaimed, tuple(pending)

    def recover_recording_deletions(self, *, expected_project_id: str) -> tuple[str, ...]:
        """Finish only a previously committed, explicit deletion; no tree sweep.

        Before-commit interruptions discard the journal without deleting bytes.
        After-commit interruptions retain a valid manifest and resume exact,
        hash-pinned file cleanup. Changed/referenced files are never removed.
        """
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=False)
            if project.project_id != expected_project_id:
                raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_IDENTITY_MISMATCH")
            pending = []
            journals = []
            for path in self.root.glob(".recording-delete-*.json"):
                if len(journals) >= 100:
                    raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_BUDGET")
                journals.append(path)
            journals.sort()
            for journal in journals:
                try:
                    info = journal.lstat()
                    identity = journal.name.removeprefix(".recording-delete-").removesuffix(".json")
                    if (not journal.is_file() or journal.is_symlink() or info.st_nlink != 1
                            or getattr(info, "st_file_attributes", 0) & 0x400 or info.st_size > 32 * 1024**2
                            or len(identity) != 32 or any(c not in "0123456789abcdef" for c in identity)):
                        raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_INVALID")
                    data = json.loads(journal.read_text(encoding="utf-8"))
                    if (set(data) != {"schema", "state", "project_id", "sequence_id", "sequence_fingerprint", "frame_ids",
                            "before_hash", "after_hash", "after_revision", "files"}
                            or data["schema"] != "recording_sequence_delete_v1" or data["state"] not in {"prepared", "committed"}
                            or data["project_id"] != project.project_id or not data["sequence_id"]
                            or not _is_sha256(data["before_hash"]) or not _is_sha256(data["after_hash"])
                            or not _is_sha256(data["sequence_fingerprint"])
                            or not isinstance(data["frame_ids"], list) or len(data["frame_ids"]) > 200_000
                            or any(not isinstance(f, str) or not f for f in data["frame_ids"])
                            or type(data["after_revision"]) is not int or data["after_revision"] < 1
                            or not isinstance(data["files"], list) or not 0 < len(data["files"]) <= 200_000):
                        raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_INVALID")
                    for row in data["files"]:
                        if (not isinstance(row, list) or len(row) != 3 or not isinstance(row[0], str)
                                or not _is_sha256(row[1]) or type(row[2]) is not int or row[2] < 0):
                            raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_INVALID")
                        self._recording_delete_path(row[0])
                    _bytes, remaining = self._finish_recording_delete_unlocked(project, journal, data)
                    pending.extend(remaining)
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    pending.append(f"{journal.name}：{type(exc).__name__}: {exc}")
            return tuple(pending)

    def delete_recording_sequence(self, preview: RecordingSequenceDeletionPreview) -> RecordingSequenceDeletionResult:
        """CAS delete one dependency-free sequence. Never cascade or unlink first."""
        if not isinstance(preview, RecordingSequenceDeletionPreview):
            raise TrainingDatasetProjectError("RECORDING_DELETE_PREVIEW_REQUIRED")
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=False)
            self._ensure_expected_revision(project, preview.project_revision)
            if project.project_id != preview.project_id or project.project_hash != preview.project_hash:
                raise TrainingDatasetProjectError("RECORDING_DELETE_PROJECT_CHANGED")
            if any(self.root.glob(".recording-delete-*.json")):
                raise TrainingDatasetProjectError("RECORDING_DELETE_RECOVERY_PENDING", "请先刷新或重新打开 Replay 完成上次清理")
            current = self._recording_delete_preview_unlocked(project, preview.sequence_id)
            if current.fingerprint != preview.fingerprint:
                raise TrainingDatasetProjectError("RECORDING_DELETE_PREVIEW_CHANGED")
            if current.references:
                raise TrainingDatasetProjectError("RECORDING_DELETE_REFERENCED", repr(current.references))
            from automation_studio.gameplay_strategy_teaching import sequence_fingerprint
            removed_ids = {f.frame_id for f in project.frames if isinstance(f.extras.get("capture_sequence"), Mapping)
                and f.extras["capture_sequence"].get("sequence_id") == preview.sequence_id}
            committed = self._without_recording_sequence(project, preview.sequence_id)
            journal = self.root / (".recording-delete-" + uuid.uuid4().hex + ".json")
            data = {"schema": "recording_sequence_delete_v1", "state": "prepared", "project_id": project.project_id,
                "sequence_id": preview.sequence_id, "before_hash": project.project_hash, "after_hash": committed.project_hash,
                "sequence_fingerprint": sequence_fingerprint(project, preview.sequence_id),
                "frame_ids": sorted(removed_ids),
                "after_revision": committed.revision, "files": [list(f) for f in current.files]}
            self._write_recording_delete_journal(journal, data)
            try:
                self._atomic_write_unlocked(committed)
            except Exception:
                # A writer can fail after os.replace. Report durable truth, not
                # a fictional rollback; leave the journal for the next reopen.
                actual = self._load_unlocked(verify_frame_files=False)
                if actual.project_hash == committed.project_hash:
                    return RecordingSequenceDeletionResult(actual, preview.sequence_id, preview.frame_count, 0,
                        ("索引已删除；文件清理将在重新打开或刷新 Replay 时重试",))
                raise
            try:
                reclaimed, pending = self._finish_recording_delete_unlocked(committed, journal, data)
            except (OSError, TrainingDatasetProjectError) as exc:
                reclaimed, pending = 0, (f"索引已删除；清理待恢复：{type(exc).__name__}: {exc}",)
            return RecordingSequenceDeletionResult(committed, preview.sequence_id, preview.frame_count, reclaimed, pending)

    def save_gameplay_teaching(self, record: Any, *, expected_revision: int,
            expected_project_hash: str, expected_record_revision: int | None = None) -> AnnotationProject:
        """Human evidence only, in this same Dataset transaction; never YOLO truth."""
        from automation_studio.gameplay_strategy_teaching import (
            GameplayTeachingRecord, MAX_TEACHING_RECORDS, TEACHING_KEY, TEACHING_SCHEMA,
            teaching_records, validate_teaching_reference,
        )
        if type(expected_revision) is not int or expected_revision < 0 or not _is_sha256(expected_project_hash):
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_SNAPSHOT_REQUIRED")
        if not isinstance(record, GameplayTeachingRecord):
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RECORD_INVALID")
        record = GameplayTeachingRecord.from_dict(record.to_dict())
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                if not expected_project_hash or project.project_hash != expected_project_hash:
                    raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_PROJECT_CHANGED")
                validate_teaching_reference(project, record, root=self.root)
                self._verify_teaching_recording_unlocked(project, record.sequence_id)
                records = list(teaching_records(project))
                prior = next((r for r in records if r.record_id == record.record_id), None)
                if prior is not None:
                    if (type(expected_record_revision) is not int or expected_record_revision != prior.revision
                            or record.revision != prior.revision):
                        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RECORD_CONFLICT")
                    if (record.sequence_id, record.sequence_fingerprint) != (prior.sequence_id, prior.sequence_fingerprint):
                        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_REFERENCE_CHANGED")
                    if prior == record:
                        return project  # identical repeat Save has no new revision or duplicate
                    records[records.index(prior)] = replace(record, revision=prior.revision + 1)
                else:
                    if expected_record_revision is not None or record.revision != 1:
                        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RECORD_CONFLICT")
                    if len(records) >= MAX_TEACHING_RECORDS:
                        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_BUDGET_EXCEEDED")
                    records.append(record)
                committed = self._committed_project(project, **{TEACHING_KEY: {
                    "schema": TEACHING_SCHEMA, "records": [r.to_dict() for r in records]}})
                self._atomic_write_unlocked(committed)
                return committed

    def delete_gameplay_teaching(self, record_id: str, *, expected_revision: int,
            expected_project_hash: str, expected_record_revision: int) -> AnnotationProject:
        from automation_studio.gameplay_strategy_teaching import TEACHING_KEY, TEACHING_SCHEMA, teaching_records
        if type(expected_revision) is not int or expected_revision < 0 or not _is_sha256(expected_project_hash):
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_SNAPSHOT_REQUIRED")
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                if not expected_project_hash or project.project_hash != expected_project_hash:
                    raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_PROJECT_CHANGED")
                records = teaching_records(project)
                prior = next((r for r in records if r.record_id == record_id), None)
                if prior is None or type(expected_record_revision) is not int or prior.revision != expected_record_revision:
                    raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RECORD_CONFLICT")
                committed = self._committed_project(project, **{TEACHING_KEY: {"schema": TEACHING_SCHEMA,
                    "records": [r.to_dict() for r in records if r.record_id != record_id]}})
                self._atomic_write_unlocked(committed)
                return committed

    def read_gameplay_teaching(self, sequence_id: str, *, expected_project_id: str) -> tuple[Any, ...]:
        """GTW3 evidence interface: reread official manifest/pixels and source links.

        Human review remains human review; this method grants no execution or
        verification/admission authority. Fingerprints are integrity links.
        """
        from automation_studio.gameplay_strategy_teaching import teaching_records, validate_teaching_reference, sequence_frames
        project = self.load(verify_frame_files=True)
        if not expected_project_id or project.project_id != expected_project_id:
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_DATASET_IDENTITY_MISMATCH")
        sequence_frames(project, sequence_id)
        records = tuple(r for r in teaching_records(project) if r.sequence_id == sequence_id)
        for record in records:
            validate_teaching_reference(project, record, root=self.root)
        return records

    def save_gameplay_mechanic(self, mechanic: Any, *, expected_revision: int,
            expected_project_hash: str, expected_mechanic_revision: int | None = None) -> AnnotationProject:
        """Same manifest lock, CAS and atomic write as three-track teaching."""
        from automation_studio.gameplay_mechanic_teaching import (
            GameplayMechanicTeaching, MECHANIC_KEY, MECHANIC_SCHEMA, mechanic_records, validate_mechanic_reference,
        )
        if type(expected_revision) is not int or expected_revision < 0 or not _is_sha256(expected_project_hash):
            raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_SNAPSHOT_REQUIRED")
        if not isinstance(mechanic, GameplayMechanicTeaching):
            raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_INVALID")
        mechanic = GameplayMechanicTeaching.from_dict(mechanic.to_dict())
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                if project.project_hash != expected_project_hash:
                    raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_PROJECT_CHANGED")
                validate_mechanic_reference(project, mechanic, root=self.root)
                self._verify_teaching_recording_unlocked(project, mechanic.sequence_id)
                records = list(mechanic_records(project))
                prior = next((m for m in records if m.mechanic_id == mechanic.mechanic_id), None)
                if prior is not None:
                    if (type(expected_mechanic_revision) is not int or expected_mechanic_revision != prior.revision
                            or mechanic.revision != prior.revision):
                        raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_REVISION_CONFLICT")
                    if (mechanic.sequence_id, mechanic.sequence_fingerprint) != (prior.sequence_id, prior.sequence_fingerprint):
                        raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_REFERENCE_CHANGED")
                    if prior == mechanic: return project
                    records[records.index(prior)] = replace(mechanic, revision=prior.revision + 1)
                else:
                    if expected_mechanic_revision is not None or mechanic.revision != 1 or len(records) >= 100:
                        raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_REVISION_OR_BUDGET_INVALID")
                    records.append(mechanic)
                committed = self._committed_project(project, **{MECHANIC_KEY: {
                    "schema": MECHANIC_SCHEMA, "mechanics": [m.to_dict() for m in records]}})
                self._atomic_write_unlocked(committed)
                return committed

    def delete_gameplay_mechanic(self, mechanic_id: str, *, expected_revision: int,
            expected_project_hash: str, expected_mechanic_revision: int) -> AnnotationProject:
        from automation_studio.gameplay_mechanic_teaching import MECHANIC_KEY, MECHANIC_SCHEMA, mechanic_records
        if type(expected_revision) is not int or expected_revision < 0 or not _is_sha256(expected_project_hash):
            raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_SNAPSHOT_REQUIRED")
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                if project.project_hash != expected_project_hash:
                    raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_PROJECT_CHANGED")
                records = mechanic_records(project)
                prior = next((m for m in records if m.mechanic_id == mechanic_id), None)
                if prior is None or type(expected_mechanic_revision) is not int or prior.revision != expected_mechanic_revision:
                    raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_REVISION_CONFLICT")
                committed = self._committed_project(project, **{MECHANIC_KEY: {"schema": MECHANIC_SCHEMA,
                    "mechanics": [m.to_dict() for m in records if m.mechanic_id != mechanic_id]}})
                self._atomic_write_unlocked(committed)
                return committed

    def read_gameplay_mechanics(self, sequence_id: str, *, expected_project_id: str) -> tuple[Any, ...]:
        from automation_studio.gameplay_mechanic_teaching import mechanic_records, validate_mechanic_reference
        from automation_studio.gameplay_strategy_teaching import sequence_frames
        project = self.load(verify_frame_files=True)
        if project.project_id != expected_project_id:
            raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_DATASET_IDENTITY_MISMATCH")
        sequence_frames(project, sequence_id)
        records = tuple(m for m in mechanic_records(project) if m.sequence_id == sequence_id)
        for mechanic in records: validate_mechanic_reference(project, mechanic, root=self.root)
        return records

    def import_image_folder(
        self,
        source_dir: str | Path,
        *,
        recursive: bool = False,
        expected_revision: int | None = None,
    ) -> ImageImportResult:
        source_root = Path(source_dir).expanduser().resolve(strict=False)
        if not source_root.is_dir():
            raise TrainingDatasetProjectError("IMAGE_IMPORT_SOURCE_NOT_FOUND", str(source_root))
        iterator = source_root.rglob("*") if recursive else source_root.glob("*")
        candidates = sorted(
            (path for path in iterator if path.is_file() and path.suffix.lower() in SUPPORTED_IMAGE_SUFFIXES),
            key=lambda item: item.as_posix().lower(),
        )
        if not candidates:
            raise TrainingDatasetProjectError("IMAGE_IMPORT_NO_SUPPORTED_FILES", str(source_root))

        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=True)
                self._ensure_expected_revision(project, expected_revision)
                existing_by_hash = {item.content_sha256: item for item in project.frames}
                frames = list(project.frames)
                imported: list[FrameRecord] = []
                existing: list[FrameRecord] = []
                staged: list[tuple[Path, Path]] = []
                self.frame_root.mkdir(parents=True, exist_ok=True)
                try:
                    for source in candidates:
                        try:
                            payload = source.read_bytes()
                        except OSError as exc:
                            raise TrainingDatasetProjectError("IMAGE_IMPORT_READ_FAILED", f"{source}: {exc}") from exc
                        digest = _sha256_bytes(payload)
                        prior = existing_by_hash.get(digest)
                        if prior is not None:
                            existing.append(prior)
                            continue
                        width, height = _read_image_dimensions(payload, source.suffix.lower())
                        frame_id = "frame." + digest.split(":", 1)[1][:32]
                        suffix = source.suffix.lower()
                        relative_path = f"{FRAME_DIRNAME}/{frame_id}{suffix}"
                        target = self.root / Path(relative_path)
                        if target.exists():
                            raise TrainingDatasetProjectError("FRAME_IMPORT_TARGET_COLLISION", relative_path)
                        temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with open(temp, "wb") as handle:
                            handle.write(payload)
                            handle.flush()
                            os.fsync(handle.fileno())
                        staged.append((temp, target))
                        record = FrameRecord(
                            frame_id=frame_id,
                            relative_path=relative_path,
                            width=width,
                            height=height,
                            content_sha256=digest,
                            source_kind="imported_image",
                            source_name=source.name,
                        )
                        frames.append(record)
                        imported.append(record)
                        existing_by_hash[digest] = record
                    if imported:
                        for temp, target in staged:
                            os.replace(temp, target)
                        staged.clear()
                        committed = self._committed_project(project, frames=[item.to_dict() for item in frames])
                        self._atomic_write_unlocked(committed)
                    else:
                        committed = project
                    return ImageImportResult(tuple(imported), tuple(existing), committed)
                finally:
                    for temp, _target in staged:
                        try:
                            temp.unlink(missing_ok=True)
                        except OSError:
                            pass

    def update_classes(
        self, *, renames: Mapping[int, str], appended_names: Sequence[str],
        expected_revision: int, expected_project_hash: str,
    ) -> AnnotationProject:
        """Rename by stable ID and append classes in one manifest transaction."""
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=False)
            self._ensure_expected_revision(project, expected_revision)
            if project.project_hash != expected_project_hash:
                raise TrainingDatasetProjectError("ANNOTATION_CLASS_PROJECT_CHANGED")
            if renames.keys() - {item.class_id for item in project.classes}:
                raise TrainingDatasetProjectError("ANNOTATION_CLASS_ID_UNKNOWN")

            classes = tuple(replace(item, name=_required_string(
                renames.get(item.class_id, item.name), code="ANNOTATION_CLASS_NAME_INVALID", field_name="name",
            )) for item in project.classes) + tuple(
                AnnotationClass(class_id=class_id, name=_required_string(
                    name, code="ANNOTATION_CLASS_NAME_INVALID", field_name="name",
                )) for class_id, name in enumerate(appended_names, start=len(project.classes))
            )
            if classes == project.classes:
                return project

            # Immutable reviews and asset provenance can still refer to any previous name.
            known_names = project.class_ids_by_name()
            for item in classes:
                if item.name in known_names and known_names[item.name] != item.class_id:
                    raise TrainingDatasetProjectError("ANNOTATION_CLASS_NAME_RESERVED", item.name)
            for item in classes:
                known_names.pop(item.name, None)
            updates = {"classes": [item.to_dict() for item in classes]}
            if known_names or CLASS_NAME_HISTORY_KEY in project.extras:
                updates[CLASS_NAME_HISTORY_KEY] = known_names
            committed = self._committed_project(project, **updates)
            self._atomic_write_unlocked(committed)
            return committed

    def set_split(
        self, split: SplitConfig, *, expected_revision: int, expected_project_hash: str,
    ) -> AnnotationProject:
        """Apply an explicit split configuration to the current project revision."""
        split = SplitConfig.from_dict(split.to_dict())
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=False)
            self._ensure_expected_revision(project, expected_revision)
            if project.project_hash != expected_project_hash:
                raise TrainingDatasetProjectError("DATASET_SPLIT_PROJECT_CHANGED")
            if split == project.split:
                return project
            resolve_frame_splits(replace(project, split=split))
            committed = self._committed_project(project, split=split.to_dict())
            self._atomic_write_unlocked(committed)
            return committed

    def review_target_free_backgrounds(self, frame_hashes: Mapping[str,str], class_names: Sequence[str], *,
            inspected: bool, target_free: bool = True, expected_revision: int, expected_project_hash: str) -> AnnotationProject:
        """Explicit human background declaration, same manifest/lock/CAS; no label inference."""
        if not isinstance(frame_hashes, Mapping) or not frame_hashes:
            raise TrainingDatasetProjectError("BACKGROUND_REVIEW_SELECTION_REQUIRED")
        if isinstance(class_names,(str,bytes)) or not class_names or any(not isinstance(n,str) or not n.strip() for n in class_names):
            raise TrainingDatasetProjectError("BACKGROUND_REVIEW_CLASS_NAMES_REQUIRED")
        names=tuple(sorted(set(n.strip() for n in class_names)))
        if type(target_free) is not bool or type(inspected) is not bool or (target_free and not inspected):
            raise TrainingDatasetProjectError("BACKGROUND_REVIEW_EXPLICIT_INSPECTION_REQUIRED")
        with self._thread_lock:
            with self._exclusive_file_lock():
                project=self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project,expected_revision)
                if not expected_project_hash or project.project_hash!=expected_project_hash:
                    raise TrainingDatasetProjectError("BACKGROUND_REVIEW_PROJECT_CHANGED")
                if not set(names).issubset({c.name for c in project.classes}):
                    raise TrainingDatasetProjectError("BACKGROUND_REVIEW_CLASS_MISMATCH")
                frames={f.frame_id:f for f in project.frames}
                annotated_frames = {annotation.frame_id for annotation in project.annotations}
                reviews=deepcopy(project.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY,{}))
                for identity,expected_hash in frame_hashes.items():
                    frame=frames.get(identity)
                    if frame is None or frame.source_kind=="synthetic_composite":
                        raise TrainingDatasetProjectError("BACKGROUND_REVIEW_FRAME_INVALID",str(identity))
                    if frame.content_sha256!=expected_hash:
                        raise TrainingDatasetProjectError("BACKGROUND_REVIEW_FRAME_CHANGED",str(identity))
                    if target_free and identity in annotated_frames:
                        raise TrainingDatasetProjectError("BACKGROUND_REVIEW_ANNOTATED_FRAME",str(identity))
                    self._read_frame_bytes_unlocked(frame)
                    reviews[identity]={"schema":"human_target_free_background_review_v0_1","frame_id":identity,
                        "content_sha256":frame.content_sha256,"class_names":list(names),"human_inspected":inspected,
                        "target_free":target_free,"origin":"explicit_human_background_review"}
                if reviews==project.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY,{}):return project
                committed=self._committed_project(project,**{TARGET_FREE_BACKGROUND_REVIEW_KEY:reviews})
                self._atomic_write_unlocked(committed)
                return committed

    def review_annotated_backgrounds(
        self, frame_hashes: Mapping[str, str], *, inspected: bool,
        expected_revision: int, expected_project_hash: str,
    ) -> AnnotationProject:
        """Confirm or revoke full-frame label completeness for the current dataset classes."""
        if not frame_hashes:
            raise TrainingDatasetProjectError("BACKGROUND_REVIEW_SELECTION_REQUIRED")
        if type(inspected) is not bool:
            raise TrainingDatasetProjectError("BACKGROUND_REVIEW_EXPLICIT_INSPECTION_REQUIRED")
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=False)
            self._ensure_expected_revision(project, expected_revision)
            if project.project_hash != expected_project_hash:
                raise TrainingDatasetProjectError("BACKGROUND_REVIEW_PROJECT_CHANGED")
            reviews = dict(project.extras.get(ANNOTATED_BACKGROUND_REVIEW_KEY, {}))
            frames = {frame.frame_id: frame for frame in project.frames}
            labels = background_annotation_sets(project)
            for frame_id, expected_hash in frame_hashes.items():
                frame = frames.get(frame_id)
                if frame is None or frame.source_kind == "synthetic_composite":
                    raise TrainingDatasetProjectError("BACKGROUND_REVIEW_FRAME_INVALID", frame_id)
                if frame.content_sha256 != expected_hash:
                    raise TrainingDatasetProjectError("BACKGROUND_REVIEW_FRAME_CHANGED", frame_id)
                self._read_frame_bytes_unlocked(frame)
                annotations = labels.get(frame_id, ())
                if inspected:
                    if not annotations or any(item.review_status != "confirmed" for item in annotations):
                        raise TrainingDatasetProjectError("BACKGROUND_REVIEW_CONFIRMED_LABELS_REQUIRED", frame_id)
                    if annotated_background_review_matches(reviews.get(frame_id, {}), frame, project, annotations):
                        continue
                    reviews[frame_id] = {
                        "schema": "human_annotated_background_review_v0_1",
                        "frame_id": frame_id,
                        "content_sha256": frame.content_sha256,
                        "class_ids": sorted(item.class_id for item in project.classes),
                        "annotations_sha256": _sha256_value([item.to_dict() for item in annotations]),
                        "human_inspected": True,
                        "source_project_id": project.project_id,
                        "source_project_revision": project.revision,
                        "source_project_hash": project.project_hash,
                    }
                else:
                    reviews.pop(frame_id, None)
            if reviews == project.extras.get(ANNOTATED_BACKGROUND_REVIEW_KEY, {}):
                return project
            committed = self._committed_project(project, **{ANNOTATED_BACKGROUND_REVIEW_KEY: reviews})
            self._atomic_write_unlocked(committed)
            return committed

    def _background_candidate_removal_preview_unlocked(
        self, project: AnnotationProject, frame_ids: Sequence[str],
    ) -> BackgroundCandidateRemovalPreview:
        from automation_studio.gameplay_video import file_hash

        if (isinstance(frame_ids, (str, bytes)) or not isinstance(frame_ids, Sequence)
                or not 1 <= len(frame_ids) <= 20
                or any(not isinstance(i, str) or not i.strip() for i in frame_ids)):
            raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_SELECTION_REQUIRED", "请选择 1–20 个候选")
        ids = tuple(dict.fromkeys(frame_ids))
        by_id = {f.frame_id: f for f in project.frames}
        reviews = project.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY, {})
        if not isinstance(reviews, Mapping):
            raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_REVIEW_INVALID")
        frames, files, references = [], [], []
        for identity in ids:
            frame = by_id.get(identity)
            if frame is None:
                raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_NOT_FOUND", identity)
            if (frame.source_kind != "user_background_candidate"
                    or any(k in frame.extras for k in ("capture_sequence", "synthetic_recipe", "reviewed_mask_provenance"))):
                raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_SOURCE_KIND", f"{frame.source_name}: {frame.source_kind}")
            path = self._recording_delete_path(frame.relative_path)
            if path.parent != self.frame_root or file_hash(path) != frame.content_sha256:
                raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_FILE_CHANGED", frame.relative_path)
            frames.append(frame)
            files.append((frame.relative_path, frame.content_sha256, path.stat().st_size))

            # A revoked self-review is candidate-owned metadata, not permission
            # to cascade through any other review, recipe or preserved extension.
            remaining_reviews = dict(reviews)
            review = reviews.get(identity)
            if review is not None:
                revoked = (isinstance(review, Mapping)
                    and review.get("schema") == "human_target_free_background_review_v0_1"
                    and review.get("frame_id") == identity
                    and review.get("content_sha256") == frame.content_sha256
                    and review.get("target_free") is False)
                if revoked:
                    remaining_reviews.pop(identity)
            projection = replace(project, extras={**project.extras, TARGET_FREE_BACKGROUND_REVIEW_KEY: remaining_reviews})
            refs = self._recording_references(projection, "", {identity}, {frame.relative_path}, omit_selected=True)
            labels = {"其他正式引用：frames": "其他帧 / Synthetic Recipe",
                      "其他正式引用：" + TARGET_FREE_BACKGROUND_REVIEW_KEY: "背景审核（已确认或来源不符，须先处理）"}
            references.extend((identity, labels.get(label, label), count) for label, count in refs)
        pin = _sha256_value({"root": str(self.root), "project_id": project.project_id,
            "project_hash": project.project_hash, "frame_ids": ids, "files": files, "references": references})
        return BackgroundCandidateRemovalPreview(project.project_id, project.revision, project.project_hash,
            tuple(frames), tuple(files), tuple(references), pin)

    def preview_background_candidate_removal(self, frame_ids: Sequence[str], *, expected_revision: int,
            expected_project_hash: str) -> BackgroundCandidateRemovalPreview:
        """Read-only, exact candidate/dependency preview; never a generic frame delete."""
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=True)
            self._ensure_expected_revision(project, expected_revision)
            if project.project_hash != expected_project_hash:
                raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_PROJECT_CHANGED")
            return self._background_candidate_removal_preview_unlocked(project, frame_ids)

    def remove_background_candidates(self, preview: BackgroundCandidateRemovalPreview) -> GeneratedFrameRemovalResult:
        """CAS commit first, then exact hash-pinned best-effort file cleanup.

        No annotations/tracks/samples/recipes are cascaded. As with generated
        frame removal, cleanup failure returns orphaned_files, not a rollback
        claim or permission to sweep the Dataset directory.
        """
        from automation_studio.gameplay_video import file_hash

        if not isinstance(preview, BackgroundCandidateRemovalPreview):
            raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_PREVIEW_REQUIRED")
        with self._thread_lock, self._exclusive_file_lock():
            project = self._load_unlocked(verify_frame_files=True)
            self._ensure_expected_revision(project, preview.project_revision)
            if project.project_id != preview.project_id or project.project_hash != preview.project_hash:
                raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_PROJECT_CHANGED")
            current = self._background_candidate_removal_preview_unlocked(project, [f.frame_id for f in preview.frames])
            if current.fingerprint != preview.fingerprint:
                raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_PREVIEW_CHANGED")
            if current.references:
                names = {f.frame_id: f.source_name or f.frame_id for f in current.frames}
                detail = "; ".join(f"{names[i]}: {label} ({count})" for i, label, count in current.references)
                raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_REFERENCED", detail)
            ids = {f.frame_id for f in current.frames}
            reviews = dict(project.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY, {}))
            for identity in ids:
                reviews.pop(identity, None)  # only the validated revoked self-reviews
            updates = {"frames": [f.to_dict() for f in project.frames if f.frame_id not in ids]}
            if TARGET_FREE_BACKGROUND_REVIEW_KEY in project.extras:
                updates[TARGET_FREE_BACKGROUND_REVIEW_KEY] = reviews
            committed = self._committed_project(project, **updates)
            try:
                self._atomic_write_unlocked(committed)
            except Exception:
                actual = self._load_unlocked(verify_frame_files=True)
                if actual.project_hash == committed.project_hash:
                    return GeneratedFrameRemovalResult(actual, current.frames, (),
                        tuple(f.relative_path for f in current.frames), True)
                raise
            orphaned = []
            for frame in current.frames:
                try:
                    path = self._recording_delete_path(frame.relative_path)
                    before = path.stat()
                    if file_hash(path) != frame.content_sha256:
                        raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_FILE_CHANGED")
                    after = self._recording_delete_path(frame.relative_path).stat()
                    if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                            != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
                        raise TrainingDatasetProjectError("BACKGROUND_CANDIDATE_REMOVE_FILE_CHANGED")
                    path.unlink()
                except (OSError, TrainingDatasetProjectError):
                    orphaned.append(frame.relative_path)
            return GeneratedFrameRemovalResult(committed, current.frames, (), tuple(orphaned), True)

    def import_detached_frame(
        self,
        payload: bytes,
        *,
        suffix: str = ".bmp",
        source_kind: str = "detached_frame",
        source_name: str = "",
        extras: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> DetachedFrameImportResult:
        """Atomically persist one immutable frame payload inside the project.

        The caller owns any live/capture lifecycle. This store receives detached
        bytes only, verifies the image container itself, and never retains a live
        FrameSnapshot/FrameLease/provider object. Content-identical frames are
        deduplicated by SHA-256 so repeated pauses cannot silently bloat datasets.
        """

        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise TrainingDatasetProjectError("DETACHED_FRAME_PAYLOAD_INVALID")
        data = bytes(payload)
        if not data:
            raise TrainingDatasetProjectError("DETACHED_FRAME_PAYLOAD_EMPTY")
        normalized_suffix = str(suffix or "").strip().lower()
        if not normalized_suffix.startswith("."):
            normalized_suffix = "." + normalized_suffix
        if normalized_suffix not in SUPPORTED_IMAGE_SUFFIXES:
            raise TrainingDatasetProjectError("IMAGE_FORMAT_UNSUPPORTED", normalized_suffix)
        width, height = _read_image_dimensions(data, normalized_suffix)
        digest = _sha256_bytes(data)
        resolved_source_kind = _required_string(
            source_kind, code="FRAME_SOURCE_KIND_INVALID", field_name="source_kind"
        )

        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                prior = next((item for item in project.frames if item.content_sha256 == digest), None)
                if prior is not None:
                    self._read_frame_bytes_unlocked(prior)
                    return DetachedFrameImportResult(frame=prior, imported=False, project=project)

                frame_id = "frame." + digest.split(":", 1)[1][:32]
                relative_path = f"{FRAME_DIRNAME}/{frame_id}{normalized_suffix}"
                target = self.root / Path(relative_path)
                if target.exists():
                    raise TrainingDatasetProjectError("FRAME_IMPORT_TARGET_COLLISION", relative_path)
                target.parent.mkdir(parents=True, exist_ok=True)
                temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                try:
                    with open(temp, "wb") as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temp, target)
                    temp = None
                    record = FrameRecord(
                        frame_id=frame_id,
                        relative_path=relative_path,
                        width=width,
                        height=height,
                        content_sha256=digest,
                        source_kind=resolved_source_kind,
                        source_name=str(source_name or ""),
                        extras=deepcopy(dict(extras or {})),
                    )
                    committed = self._committed_project(
                        project, frames=[item.to_dict() for item in (*project.frames, record)]
                    )
                    self._atomic_write_unlocked(committed)
                    return DetachedFrameImportResult(frame=record, imported=True, project=committed)
                except Exception:
                    # If the JSON commit fails after the payload move, remove the
                    # unreferenced frame before propagating the failure.
                    if target.exists():
                        try:
                            target.unlink()
                        except OSError:
                            pass
                    raise
                finally:
                    if isinstance(temp, Path):
                        try:
                            temp.unlink(missing_ok=True)
                        except OSError:
                            pass

    def import_detached_frame_sequence(
        self,
        samples: Sequence[DetachedFrameSequenceSpec],
        *,
        expected_revision: int | None = None,
        expected_project_hash: str | None = None,
        new_project: Mapping[str, Any] | None = None,
    ) -> DetachedFrameSequenceImportResult:
        """Atomically append a sequence, or publish a new project with its first sequence.

        Temporal acquisition deliberately preserves repeated identical pixels as
        distinct positions by including explicit sequence provenance in frame
        identity. The store owns no live FrameSnapshot/FrameLease/provider.
        An explicit new_project never publishes an empty manifest and never
        falls back to appending if a destination appears concurrently.
        """

        if not isinstance(samples, Sequence) or isinstance(samples, (str, bytes, bytearray)) or not samples:
            raise TrainingDatasetProjectError("DETACHED_SEQUENCE_BATCH_INVALID")
        initial = None
        if new_project is not None:
            if (not isinstance(new_project, Mapping) or set(new_project) != {"project_id", "display_name", "classes"}
                    or expected_revision is not None or expected_project_hash is not None):
                raise TrainingDatasetProjectError("DETACHED_SEQUENCE_NEW_PROJECT_INVALID")
            initial = _empty_project(**dict(new_project), split=SplitConfig())

        normalized: list[tuple[DetachedFrameSequenceSpec, Path, str, int, int, str, str, str, dict[str, Any]]] = []
        for index, sample in enumerate(samples):
            if not isinstance(sample, DetachedFrameSequenceSpec):
                raise TrainingDatasetProjectError("DETACHED_SEQUENCE_SPEC_INVALID", str(index))
            source_path = Path(sample.source_path).expanduser().resolve(strict=False)
            if not source_path.is_file():
                raise TrainingDatasetProjectError("DETACHED_SEQUENCE_SOURCE_NOT_FOUND", str(source_path))
            suffix = source_path.suffix.lower()
            if suffix not in SUPPORTED_IMAGE_SUFFIXES:
                raise TrainingDatasetProjectError("IMAGE_FORMAT_UNSUPPORTED", suffix)
            try:
                payload = source_path.read_bytes()
            except OSError as exc:
                raise TrainingDatasetProjectError("DETACHED_SEQUENCE_SOURCE_UNREADABLE", str(source_path)) from exc
            if not payload:
                raise TrainingDatasetProjectError("DETACHED_SEQUENCE_PAYLOAD_EMPTY", str(index))
            width, height = _read_image_dimensions(payload, suffix)
            digest = _sha256_bytes(payload)
            source_kind = _required_string(
                sample.source_kind,
                code="FRAME_SOURCE_KIND_INVALID",
                field_name="source_kind",
            )
            source_name = str(sample.source_name or source_path.name)
            extras = deepcopy(dict(sample.extras or {}))
            identity = {
                "content_sha256": digest,
                "source_kind": source_kind,
                "source_name": source_name,
                "extras": extras,
            }
            frame_id = "frame." + _sha256_value(identity).split(":", 1)[1][:32]
            normalized.append(
                (sample, source_path, suffix, width, height, digest, frame_id, source_name, extras)
            )

        with self._thread_lock:
            with self._exclusive_file_lock():
                if initial is not None:
                    if self.path.exists():
                        raise TrainingDatasetProjectError("ANNOTATION_PROJECT_ALREADY_EXISTS", str(self.path))
                    if any(entry != self._lock_path for entry in self.root.iterdir()):
                        raise TrainingDatasetProjectError("DETACHED_SEQUENCE_NEW_LOCATION_NOT_EMPTY")
                    project = initial
                else:
                    project = self._load_unlocked(verify_frame_files=True)
                self._ensure_expected_revision(project, expected_revision)
                if expected_project_hash is not None and project.project_hash != expected_project_hash:
                    raise TrainingDatasetProjectError("DETACHED_SEQUENCE_PROJECT_CHANGED")
                frames = list(project.frames)
                frames_by_id = {item.frame_id: item for item in frames}
                committed_frames: list[FrameRecord] = []
                imported_ids: list[str] = []
                reused_ids: list[str] = []
                staged: list[tuple[Path, Path]] = []
                published: list[Path] = []

                try:
                    for sample, source_path, suffix, width, height, digest, frame_id, source_name, extras in normalized:
                        source_kind = _required_string(
                            sample.source_kind,
                            code="FRAME_SOURCE_KIND_INVALID",
                            field_name="source_kind",
                        )
                        prior = frames_by_id.get(frame_id)
                        if prior is not None:
                            expected_record = FrameRecord(
                                frame_id=frame_id,
                                relative_path=prior.relative_path,
                                width=width,
                                height=height,
                                content_sha256=digest,
                                source_kind=source_kind,
                                source_name=source_name,
                                extras=deepcopy(extras),
                            )
                            if prior.to_dict() != expected_record.to_dict():
                                raise TrainingDatasetProjectError("DETACHED_SEQUENCE_FRAME_ID_CONFLICT", frame_id)
                            committed_frames.append(prior)
                            reused_ids.append(prior.frame_id)
                            continue

                        try:
                            payload = source_path.read_bytes()
                        except OSError as exc:
                            raise TrainingDatasetProjectError("DETACHED_SEQUENCE_SOURCE_UNREADABLE", str(source_path)) from exc
                        if _sha256_bytes(payload) != digest:
                            raise TrainingDatasetProjectError("DETACHED_SEQUENCE_SOURCE_CHANGED", str(source_path))
                        relative_path = f"{FRAME_DIRNAME}/{frame_id}{suffix}"
                        target = self.root / relative_path
                        if target.exists():
                            raise TrainingDatasetProjectError("FRAME_IMPORT_TARGET_COLLISION", relative_path)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                        # Register before write/fsync so failure also removes a
                        # partially written temporary image.
                        staged.append((temp, target))
                        with open(temp, "wb") as handle:
                            handle.write(payload)
                            handle.flush()
                            os.fsync(handle.fileno())
                        record = FrameRecord(
                            frame_id=frame_id,
                            relative_path=relative_path,
                            width=width,
                            height=height,
                            content_sha256=digest,
                            source_kind=source_kind,
                            source_name=source_name,
                            extras=deepcopy(extras),
                        )
                        frames.append(record)
                        frames_by_id[record.frame_id] = record
                        committed_frames.append(record)
                        imported_ids.append(record.frame_id)

                    if not imported_ids:
                        return DetachedFrameSequenceImportResult(
                            project=project,
                            frames=tuple(committed_frames),
                            imported_frame_ids=(),
                            reused_frame_ids=tuple(reused_ids),
                            committed=False,
                        )

                    for temp, target in staged:
                        os.replace(temp, target)
                        published.append(target)
                    staged.clear()
                    committed = self._committed_project(
                        project,
                        frames=[item.to_dict() for item in frames],
                    )
                    self._atomic_write_unlocked(committed)
                    return DetachedFrameSequenceImportResult(
                        project=committed,
                        frames=tuple(committed_frames),
                        imported_frame_ids=tuple(imported_ids),
                        reused_frame_ids=tuple(reused_ids),
                        committed=True,
                    )
                except Exception:
                    for target in published:
                        try:
                            target.unlink(missing_ok=True)
                        except OSError:
                            pass
                    raise
                finally:
                    for temp, _target in staged:
                        try:
                            temp.unlink(missing_ok=True)
                        except OSError:
                            pass
                    if initial is not None and not self.path.exists():
                        try:
                            self.frame_root.rmdir()  # only an empty directory from this failed import
                        except OSError:
                            pass

    def commit_generated_frames(
        self,
        samples: Sequence[GeneratedFrameSpec],
        *,
        expected_revision: int | None = None,
        expected_project_hash: str | None = None,
        source_partitions: Mapping[str, str] | None = None,
    ) -> GeneratedFrameCommitResult:
        """Atomically persist generated image payloads and their annotation truth.

        This is a data-only authoring boundary for synthetic/augmentation producers.
        The store receives detached image bytes plus explicit annotation facts and
        commits every new frame and annotation in one project revision. Identical
        reruns are idempotent. It owns no generator, model, capture, Runner, or
        RuntimePlan lifecycle.
        """
        if not isinstance(samples, Sequence) or isinstance(samples, (str, bytes, bytearray)) or not samples:
            raise TrainingDatasetProjectError("GENERATED_FRAME_BATCH_INVALID")

        normalized: list[tuple[GeneratedFrameSpec, bytes, str, int, int, str]] = []
        for index, sample in enumerate(samples):
            if not isinstance(sample, GeneratedFrameSpec):
                raise TrainingDatasetProjectError("GENERATED_FRAME_SPEC_INVALID", str(index))
            if not isinstance(sample.payload, (bytes, bytearray, memoryview)):
                raise TrainingDatasetProjectError("GENERATED_FRAME_PAYLOAD_INVALID", str(index))
            payload = bytes(sample.payload)
            if not payload:
                raise TrainingDatasetProjectError("GENERATED_FRAME_PAYLOAD_EMPTY", str(index))
            suffix = str(sample.suffix or "").strip().lower()
            if not suffix.startswith("."):
                suffix = "." + suffix
            if suffix not in SUPPORTED_IMAGE_SUFFIXES:
                raise TrainingDatasetProjectError("IMAGE_FORMAT_UNSUPPORTED", suffix)
            width, height = _read_image_dimensions(payload, suffix)
            digest = _sha256_bytes(payload)
            if not sample.annotations:
                raise TrainingDatasetProjectError("GENERATED_FRAME_ANNOTATIONS_REQUIRED", str(index))
            for annotation in sample.annotations:
                if not isinstance(annotation, GeneratedAnnotationSpec):
                    raise TrainingDatasetProjectError("GENERATED_ANNOTATION_SPEC_INVALID", str(index))
            normalized.append((sample, payload, suffix, width, height, digest))

        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=True)
                self._ensure_expected_revision(project, expected_revision)
                if expected_project_hash is not None and project.project_hash != expected_project_hash:
                    raise TrainingDatasetProjectError("GENERATED_FRAME_PROJECT_CHANGED")
                split = project.split
                if source_partitions is not None:
                    if (not isinstance(source_partitions, Mapping) or not source_partitions
                            or any(not _is_sha256(k) or v not in SPLIT_NAMES for k,v in source_partitions.items())):
                        raise TrainingDatasetProjectError("DATASET_SOURCE_PARTITION_INVALID")
                    prior = split.extras.get(SOURCE_PARTITION_KEY, {"schema":"dataset_source_partition_plan_v1","sources":{}})
                    source_partitioned_splits(project)
                    sources = dict(prior["sources"])
                    if any(k in sources and sources[k] != v for k,v in source_partitions.items()):
                        raise TrainingDatasetProjectError("DATASET_SOURCE_PARTITION_CONFLICT", "同一视频不得跨训练和验证")
                    sources.update(source_partitions)
                    split = replace(split, extras={**split.extras, SOURCE_PARTITION_KEY:{"schema":"dataset_source_partition_plan_v1","sources":sources}})
                class_ids = {item.class_id for item in project.classes}
                frames = list(project.frames)
                annotations = list(project.annotations)
                frames_by_hash = {item.content_sha256: item for item in frames}
                annotations_by_id = {item.annotation_id: item for item in annotations}
                committed_frames: list[FrameRecord] = []
                committed_annotations: list[AnnotationRecord] = []
                imported_ids: list[str] = []
                reused_ids: list[str] = []
                staged: list[tuple[Path, Path]] = []
                published: list[Path] = []
                changed = split != project.split
                committed = None

                try:
                    for sample, payload, suffix, width, height, digest in normalized:
                        frame = frames_by_hash.get(digest)
                        if frame is None:
                            frame_id = "frame." + digest.split(":", 1)[1][:32]
                            relative_path = f"{FRAME_DIRNAME}/{frame_id}{suffix}"
                            target = self.root / relative_path
                            if target.exists():
                                raise TrainingDatasetProjectError("FRAME_IMPORT_TARGET_COLLISION", relative_path)
                            target.parent.mkdir(parents=True, exist_ok=True)
                            temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                            with open(temp, "wb") as handle:
                                handle.write(payload)
                                handle.flush()
                                os.fsync(handle.fileno())
                            staged.append((temp, target))
                            frame = FrameRecord(
                                frame_id=frame_id,
                                relative_path=relative_path,
                                width=width,
                                height=height,
                                content_sha256=digest,
                                source_kind=_required_string(
                                    sample.source_kind, code="FRAME_SOURCE_KIND_INVALID", field_name="source_kind"
                                ),
                                source_name=str(sample.source_name or ""),
                                extras=deepcopy(dict(sample.extras or {})),
                            )
                            frames.append(frame)
                            frames_by_hash[digest] = frame
                            imported_ids.append(frame.frame_id)
                            changed = True
                        else:
                            if frame.width != width or frame.height != height:
                                raise TrainingDatasetProjectError("GENERATED_FRAME_HASH_DIMENSION_CONFLICT", frame.frame_id)
                            if sample.source_kind == "human_reviewed_video_frame" and (
                                    frame.source_kind != sample.source_kind or frame.extras != sample.extras):
                                raise TrainingDatasetProjectError("GENERATED_FRAME_SOURCE_CONFLICT", frame.frame_id)
                            if sample.source_kind == "synthetic_composite" and (
                                    frame.source_kind != sample.source_kind or
                                    frame.extras.get("synthetic_recipe") != sample.extras.get("synthetic_recipe")):
                                raise TrainingDatasetProjectError("GENERATED_FRAME_SOURCE_CONFLICT", frame.frame_id)
                            reused_ids.append(frame.frame_id)

                        committed_frames.append(frame)
                        for spec in sample.annotations:
                            if spec.class_id not in class_ids:
                                raise TrainingDatasetProjectError("ANNOTATION_CLASS_NOT_FOUND", str(spec.class_id))
                            bbox = spec.bbox if isinstance(spec.bbox, BoundingBox) else BoundingBox.from_dict(spec.bbox)
                            if bbox.x + bbox.width > frame.width + 1e-9 or bbox.y + bbox.height > frame.height + 1e-9:
                                raise TrainingDatasetProjectError("ANNOTATION_BBOX_OUT_OF_BOUNDS", frame.frame_id)
                            source = _required_string(spec.source, code="ANNOTATION_SOURCE_INVALID", field_name="source")
                            identity = {
                                "frame_id": frame.frame_id,
                                "class_id": spec.class_id,
                                "bbox": bbox.to_dict(),
                                "source": source,
                                "track_id": "",
                            }
                            annotation_id = str(spec.annotation_id or "").strip() or (
                                "annotation." + _sha256_value(identity).split(":", 1)[1][:32]
                            )
                            record = AnnotationRecord.from_dict(
                                {
                                    **deepcopy(dict(spec.extras or {})),
                                    "schema": ANNOTATION_RECORD_SCHEMA,
                                    "annotation_id": annotation_id,
                                    "frame_id": frame.frame_id,
                                    "class_id": spec.class_id,
                                    "bbox": bbox.to_dict(),
                                    "source": source,
                                    "review_status": spec.review_status,
                                    "track_id": "",
                                }
                            )
                            prior = annotations_by_id.get(annotation_id)
                            if prior is None:
                                annotations.append(record)
                                annotations_by_id[annotation_id] = record
                                changed = True
                                committed_annotations.append(record)
                            elif prior.to_dict() == record.to_dict():
                                committed_annotations.append(prior)
                            else:
                                raise TrainingDatasetProjectError("ANNOTATION_ID_CONFLICT", annotation_id)

                    if not changed:
                        return GeneratedFrameCommitResult(
                            project=project,
                            frames=tuple(committed_frames),
                            annotations=tuple(committed_annotations),
                            imported_frame_ids=(),
                            reused_frame_ids=tuple(dict.fromkeys(reused_ids)),
                            committed=False,
                        )

                    source_partitioned_splits(replace(project, frames=tuple(frames), split=split))
                    for temp, target in staged:
                        os.replace(temp, target)
                        published.append(target)
                    staged.clear()
                    committed = self._committed_project(
                        project,
                        frames=[item.to_dict() for item in frames],
                        annotations=[item.to_dict() for item in annotations],
                        split=split.to_dict(),
                    )
                    self._atomic_write_unlocked(committed)
                    return GeneratedFrameCommitResult(
                        project=committed,
                        frames=tuple(committed_frames),
                        annotations=tuple(committed_annotations),
                        imported_frame_ids=tuple(imported_ids),
                        reused_frame_ids=tuple(dict.fromkeys(reused_ids)),
                        committed=True,
                    )
                except Exception:
                    if committed is not None and self._load_unlocked(verify_frame_files=False).project_hash == committed.project_hash:
                        raise TrainingDatasetProjectError("GENERATED_FRAME_COMMITTED_RELOAD_REQUIRED", "登记已提交，保留文件；请刷新核对")
                    for target in published:
                        try:
                            target.unlink(missing_ok=True)
                        except OSError:
                            pass
                    raise
                finally:
                    for temp, _target in staged:
                        try:
                            temp.unlink(missing_ok=True)
                        except OSError:
                            pass

    def remove_generated_frames(
        self,
        frame_ids: Sequence[str],
        *,
        expected_revision: int | None = None,
        required_source_kind: str = "synthetic_composite",
    ) -> GeneratedFrameRemovalResult:
        """Remove one explicit set of generated frames and their exact annotations.

        This is intentionally limited to generated source kinds and fails closed
        when tracks or hard-sample records still reference the selected truth.
        The project JSON is committed before best-effort file cleanup so durable
        project truth never points at a deleted frame.
        """

        requested = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in frame_ids
                if str(item or "").strip()
            )
        )
        if not requested:
            raise TrainingDatasetProjectError("GENERATED_FRAME_REMOVE_SELECTION_REQUIRED")
        source_kind = _required_string(
            required_source_kind,
            code="FRAME_SOURCE_KIND_INVALID",
            field_name="required_source_kind",
        )

        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=True)
                self._ensure_expected_revision(project, expected_revision)
                by_id = {item.frame_id: item for item in project.frames}
                missing = [frame_id for frame_id in requested if frame_id not in by_id]
                if missing:
                    raise TrainingDatasetProjectError(
                        "GENERATED_FRAME_REMOVE_NOT_FOUND",
                        ",".join(missing[:20]),
                    )
                removed_frames = tuple(by_id[frame_id] for frame_id in requested)
                wrong_kind = [
                    item.frame_id
                    for item in removed_frames
                    if item.source_kind != source_kind
                ]
                if wrong_kind:
                    raise TrainingDatasetProjectError(
                        "GENERATED_FRAME_REMOVE_SOURCE_KIND_MISMATCH",
                        ",".join(wrong_kind[:20]),
                    )

                requested_set = set(requested)
                removed_annotations = tuple(
                    item
                    for item in project.annotations
                    if item.frame_id in requested_set
                )
                removed_annotation_ids = {
                    item.annotation_id for item in removed_annotations
                }
                track_refs = [
                    track.track_id
                    for track in project.tracks
                    if any(
                        annotation_id in removed_annotation_ids
                        for annotation_id in track.annotation_ids
                    )
                ]
                hard_refs = [
                    sample.hard_sample_id
                    for sample in project.hard_samples
                    if sample.frame_id in requested_set
                    or any(
                        annotation_id in removed_annotation_ids
                        for annotation_id in sample.annotation_ids
                    )
                ]
                if track_refs:
                    raise TrainingDatasetProjectError(
                        "GENERATED_FRAME_REMOVE_TRACK_REFERENCED",
                        ",".join(track_refs[:20]),
                    )
                if hard_refs:
                    raise TrainingDatasetProjectError(
                        "GENERATED_FRAME_REMOVE_HARD_SAMPLE_REFERENCED",
                        ",".join(hard_refs[:20]),
                    )

                remaining_frames = [
                    item for item in project.frames if item.frame_id not in requested_set
                ]
                remaining_annotations = [
                    item
                    for item in project.annotations
                    if item.annotation_id not in removed_annotation_ids
                ]
                committed = self._committed_project(
                    project,
                    frames=[item.to_dict() for item in remaining_frames],
                    annotations=[item.to_dict() for item in remaining_annotations],
                )
                self._atomic_write_unlocked(committed)

                orphaned: list[str] = []
                for frame in removed_frames:
                    target = self.root / frame.relative_path
                    try:
                        target.unlink(missing_ok=True)
                    except OSError:
                        orphaned.append(frame.relative_path)

                return GeneratedFrameRemovalResult(
                    project=committed,
                    removed_frames=removed_frames,
                    removed_annotations=removed_annotations,
                    orphaned_files=tuple(orphaned),
                    committed=True,
                )

    def add_annotation(
        self,
        *,
        frame_id: str,
        class_id: int,
        bbox: BoundingBox | Mapping[str, Any],
        source: str = "manual_keyframe",
        review_status: str = "confirmed",
        track_id: str = "",
        annotation_id: str = "",
        extras: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> AnnotationRecord:
        parsed_bbox = bbox if isinstance(bbox, BoundingBox) else BoundingBox.from_dict(bbox)
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                identity_payload = {
                    "frame_id": frame_id,
                    "class_id": class_id,
                    "bbox": parsed_bbox.to_dict(),
                    "source": source,
                    "track_id": track_id,
                }
                resolved_id = str(annotation_id or "").strip() or "annotation." + _sha256_value(identity_payload).split(":", 1)[1][:32]
                record = AnnotationRecord.from_dict(
                    {
                        **deepcopy(dict(extras or {})),
                        "schema": ANNOTATION_RECORD_SCHEMA,
                        "annotation_id": resolved_id,
                        "frame_id": frame_id,
                        "class_id": class_id,
                        "bbox": parsed_bbox.to_dict(),
                        "source": source,
                        "review_status": review_status,
                        "track_id": track_id,
                    }
                )
                records = list(project.annotations)
                self._verify_frame_unlocked(project, record.frame_id, missing_code="ANNOTATION_FRAME_NOT_FOUND")
                prior_index = next((index for index, item in enumerate(records) if item.annotation_id == resolved_id), None)
                if prior_index is None:
                    records.append(record)
                elif records[prior_index].to_dict() == record.to_dict():
                    return records[prior_index]
                else:
                    raise TrainingDatasetProjectError("ANNOTATION_ID_CONFLICT", resolved_id)
                committed = self._committed_project(project, annotations=[item.to_dict() for item in records])
                self._atomic_write_unlocked(committed)
                return record

    def add_track(
        self,
        *,
        class_id: int,
        annotation_ids: Sequence[str] = (),
        source: str = "manual_keyframe",
        review_status: str = "unreviewed",
        track_id: str = "",
        extras: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> AnnotationTrack:
        resolved_id = str(track_id or "").strip() or f"track.{uuid.uuid4().hex}"
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=True)
                self._ensure_expected_revision(project, expected_revision)
                record = AnnotationTrack.from_dict(
                    {
                        **deepcopy(dict(extras or {})),
                        "schema": ANNOTATION_TRACK_SCHEMA,
                        "track_id": resolved_id,
                        "class_id": class_id,
                        "annotation_ids": list(annotation_ids),
                        "source": source,
                        "review_status": review_status,
                    }
                )
                records = list(project.tracks)
                if any(item.track_id == resolved_id for item in records):
                    raise TrainingDatasetProjectError("ANNOTATION_TRACK_ID_CONFLICT", resolved_id)
                records.append(record)
                # If annotations already carry the same back-reference, project validation closes the relation.
                committed = self._committed_project(project, tracks=[item.to_dict() for item in records])
                self._atomic_write_unlocked(committed)
                return record

    def commit_tracker_track(
        self,
        *,
        keyframe_annotation_id: str,
        proposal_records: Sequence[Mapping[str, Any]],
        track_id: str,
        tracker_backend_id: str,
        proposal_batch_id: str,
        expected_revision: int | None = None,
    ) -> AnnotationProject:
        """Atomically promote reviewed tracker proposals into annotation truth.

        Tracker output is never annotation truth by itself.  This method is the
        single durable promotion boundary: it attaches the manual keyframe to a
        new track and materializes only caller-reviewed proposal records as
        ``tracker_propagated`` annotations in one CAS commit.
        """
        resolved_keyframe_id = _required_string(
            keyframe_annotation_id,
            code="ANNOTATION_ID_INVALID",
            field_name="keyframe_annotation_id",
        )
        resolved_track_id = _required_string(track_id, code="ANNOTATION_TRACK_ID_INVALID", field_name="track_id")
        backend_id = _required_string(
            tracker_backend_id,
            code="TRACKER_BACKEND_ID_INVALID",
            field_name="tracker_backend_id",
        )
        batch_id = _required_string(
            proposal_batch_id,
            code="TRACK_PROPOSAL_BATCH_ID_INVALID",
            field_name="proposal_batch_id",
        )
        proposals = list(proposal_records)
        if not proposals:
            raise TrainingDatasetProjectError("TRACKER_TRACK_NO_ACCEPTED_PROPOSALS")

        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=True)
                self._ensure_expected_revision(project, expected_revision)
                if any(item.track_id == resolved_track_id for item in project.tracks):
                    raise TrainingDatasetProjectError("ANNOTATION_TRACK_ID_CONFLICT", resolved_track_id)

                annotations = list(project.annotations)
                key_index = next(
                    (idx for idx, item in enumerate(annotations) if item.annotation_id == resolved_keyframe_id),
                    None,
                )
                if key_index is None:
                    raise TrainingDatasetProjectError("ANNOTATION_NOT_FOUND", resolved_keyframe_id)
                keyframe = annotations[key_index]
                if keyframe.track_id:
                    raise TrainingDatasetProjectError(
                        "ANNOTATION_ALREADY_TRACKED",
                        f"annotation_id={resolved_keyframe_id}; track_id={keyframe.track_id}",
                    )

                frames_by_id = {item.frame_id: item for item in project.frames}
                seen_frames = {keyframe.frame_id}
                propagated: list[AnnotationRecord] = []
                confidences: list[float] = []
                proposal_ids: list[str] = []
                for raw in proposals:
                    if not isinstance(raw, Mapping):
                        raise TrainingDatasetProjectError("TRACKER_PROPOSAL_OBJECT_REQUIRED")
                    proposal_id = _required_string(
                        raw.get("proposal_id"),
                        code="TRACKER_PROPOSAL_ID_INVALID",
                        field_name="proposal_id",
                    )
                    frame_id = _required_string(
                        raw.get("frame_id"),
                        code="TRACKER_PROPOSAL_FRAME_ID_INVALID",
                        field_name="frame_id",
                    )
                    if frame_id not in frames_by_id:
                        raise TrainingDatasetProjectError("TRACKER_PROPOSAL_FRAME_NOT_FOUND", frame_id)
                    if frame_id in seen_frames:
                        raise TrainingDatasetProjectError("TRACKER_PROPOSAL_FRAME_DUPLICATE", frame_id)
                    seen_frames.add(frame_id)
                    bbox = BoundingBox.from_dict(raw.get("bbox", {}))
                    confidence = _finite_number(
                        raw.get("confidence"),
                        code="TRACKER_PROPOSAL_CONFIDENCE_INVALID",
                        field_name="confidence",
                    )
                    if confidence < 0.0 or confidence > 1.0:
                        raise TrainingDatasetProjectError("TRACKER_PROPOSAL_CONFIDENCE_INVALID", str(confidence))
                    annotation_id = "annotation." + _sha256_value(
                        {
                            "track_id": resolved_track_id,
                            "frame_id": frame_id,
                            "bbox": bbox.to_dict(),
                            "proposal_id": proposal_id,
                        }
                    ).split(":", 1)[1][:32]
                    if any(item.annotation_id == annotation_id for item in annotations) or any(
                        item.annotation_id == annotation_id for item in propagated
                    ):
                        raise TrainingDatasetProjectError("ANNOTATION_ID_CONFLICT", annotation_id)
                    record = AnnotationRecord.from_dict(
                        {
                            "schema": ANNOTATION_RECORD_SCHEMA,
                            "annotation_id": annotation_id,
                            "frame_id": frame_id,
                            "class_id": keyframe.class_id,
                            "bbox": bbox.to_dict(),
                            "source": "tracker_propagated",
                            "review_status": "confirmed",
                            "track_id": resolved_track_id,
                            "tracker_provenance": {
                                "proposal_id": proposal_id,
                                "proposal_batch_id": batch_id,
                                "tracker_backend_id": backend_id,
                                "confidence": confidence,
                                "review_decision": str(raw.get("review_decision", "accepted") or "accepted"),
                            },
                        }
                    )
                    propagated.append(record)
                    confidences.append(confidence)
                    proposal_ids.append(proposal_id)

                key_payload = keyframe.to_dict()
                key_payload["track_id"] = resolved_track_id
                annotations[key_index] = AnnotationRecord.from_dict(key_payload)
                annotations.extend(propagated)
                ordered_annotation_ids = [resolved_keyframe_id] + [item.annotation_id for item in propagated]
                track = AnnotationTrack.from_dict(
                    {
                        "schema": ANNOTATION_TRACK_SCHEMA,
                        "track_id": resolved_track_id,
                        "class_id": keyframe.class_id,
                        "annotation_ids": ordered_annotation_ids,
                        "source": "tracker_propagated",
                        "review_status": "confirmed",
                        "tracker_provenance": {
                            "proposal_batch_id": batch_id,
                            "tracker_backend_id": backend_id,
                            "proposal_ids": proposal_ids,
                            "accepted_count": len(propagated),
                            "confidence_min": min(confidences),
                            "confidence_mean": sum(confidences) / len(confidences),
                            "confidence_max": max(confidences),
                        },
                    }
                )
                tracks = list(project.tracks)
                tracks.append(track)
                committed = self._committed_project(
                    project,
                    annotations=[item.to_dict() for item in annotations],
                    tracks=[item.to_dict() for item in tracks],
                )
                self._atomic_write_unlocked(committed)
                return committed

    def commit_model_prelabels(
        self,
        *,
        accepted_records: Sequence[Mapping[str, Any]],
        rejected_records: Sequence[Mapping[str, Any]],
        proposal_batch_id: str,
        model_resource_id: str,
        model_resource_revision: str,
        model_artifact_sha256: str,
        backend_id: str,
        expected_revision: int | None = None,
    ) -> AnnotationProject:
        """Atomically promote reviewed model proposals and correction hard samples.

        Model detections remain non-authoritative until this explicit review
        boundary. Accepted proposals become ``model_prelabeled`` or
        ``review_corrected`` annotations. Corrected accepted proposals and
        rejected false positives enter Hard Sample Queue in the same CAS commit.
        """
        batch_id = _required_string(
            proposal_batch_id,
            code="MODEL_PRELABEL_BATCH_ID_INVALID",
            field_name="proposal_batch_id",
        )
        resource_id = _required_string(
            model_resource_id,
            code="MODEL_PRELABEL_MODEL_RESOURCE_ID_INVALID",
            field_name="model_resource_id",
        )
        resource_revision = _required_string(
            model_resource_revision,
            code="MODEL_PRELABEL_MODEL_RESOURCE_REVISION_INVALID",
            field_name="model_resource_revision",
        )
        artifact_sha = _required_string(
            model_artifact_sha256,
            code="MODEL_PRELABEL_ARTIFACT_SHA256_INVALID",
            field_name="model_artifact_sha256",
        )
        resolved_backend = _required_string(
            backend_id,
            code="MODEL_PRELABEL_BACKEND_ID_INVALID",
            field_name="backend_id",
        )
        accepted = list(accepted_records)
        rejected = list(rejected_records)
        if not accepted and not rejected:
            raise TrainingDatasetProjectError("MODEL_PRELABEL_NO_REVIEWED_PROPOSALS")

        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=True)
                self._ensure_expected_revision(project, expected_revision)
                frames_by_id = {item.frame_id: item for item in project.frames}
                class_ids = {item.class_id for item in project.classes}
                annotations = list(project.annotations)
                hard_samples = list(project.hard_samples)
                new_annotations: list[AnnotationRecord] = []
                proposal_ids: set[str] = set()

                def parse(raw: Mapping[str, Any]) -> tuple[str, str, int, BoundingBox, float, bool, int, BoundingBox]:
                    if not isinstance(raw, Mapping):
                        raise TrainingDatasetProjectError("MODEL_PRELABEL_PROPOSAL_OBJECT_REQUIRED")
                    proposal_id = _required_string(raw.get("proposal_id"), code="MODEL_PRELABEL_PROPOSAL_ID_INVALID", field_name="proposal_id")
                    if proposal_id in proposal_ids:
                        raise TrainingDatasetProjectError("MODEL_PRELABEL_PROPOSAL_ID_DUPLICATE", proposal_id)
                    proposal_ids.add(proposal_id)
                    frame_id = _required_string(raw.get("frame_id"), code="MODEL_PRELABEL_FRAME_ID_INVALID", field_name="frame_id")
                    frame = frames_by_id.get(frame_id)
                    if frame is None:
                        raise TrainingDatasetProjectError("MODEL_PRELABEL_FRAME_NOT_FOUND", frame_id)
                    class_id = raw.get("class_id")
                    if isinstance(class_id, bool) or not isinstance(class_id, int) or class_id not in class_ids:
                        raise TrainingDatasetProjectError("MODEL_PRELABEL_CLASS_ID_INVALID", str(class_id))
                    bbox = BoundingBox.from_dict(raw.get("bbox", {}))
                    if bbox.x + bbox.width > frame.width + 1e-9 or bbox.y + bbox.height > frame.height + 1e-9:
                        raise TrainingDatasetProjectError(
                            "ANNOTATION_BBOX_OUT_OF_BOUNDS",
                            f"frame={frame.width}x{frame.height}; bbox={bbox.to_dict()}",
                        )
                    confidence = _finite_number(raw.get("confidence"), code="MODEL_PRELABEL_CONFIDENCE_INVALID", field_name="confidence")
                    if confidence < 0.0 or confidence > 1.0:
                        raise TrainingDatasetProjectError("MODEL_PRELABEL_CONFIDENCE_INVALID", str(confidence))
                    corrected = bool(raw.get("corrected", False))
                    original_class_id = raw.get("original_class_id", class_id)
                    if isinstance(original_class_id, bool) or not isinstance(original_class_id, int):
                        raise TrainingDatasetProjectError("MODEL_PRELABEL_ORIGINAL_CLASS_ID_INVALID")
                    original_bbox = BoundingBox.from_dict(raw.get("original_bbox", raw.get("bbox", {})))
                    return proposal_id, frame_id, class_id, bbox, confidence, corrected, original_class_id, original_bbox

                for raw in accepted:
                    proposal_id, frame_id, class_id, bbox, confidence, corrected, original_class_id, original_bbox = parse(raw)
                    for prior in annotations + new_annotations:
                        if prior.frame_id == frame_id and prior.class_id == class_id and prior.bbox.to_dict() == bbox.to_dict():
                            raise TrainingDatasetProjectError("MODEL_PRELABEL_DUPLICATE_ANNOTATION", proposal_id)
                    annotation_id = "annotation." + _sha256_value({
                        "proposal_batch_id": batch_id,
                        "proposal_id": proposal_id,
                        "frame_id": frame_id,
                        "class_id": class_id,
                        "bbox": bbox.to_dict(),
                    }).split(":", 1)[1][:32]
                    if any(item.annotation_id == annotation_id for item in annotations + new_annotations):
                        raise TrainingDatasetProjectError("ANNOTATION_ID_CONFLICT", annotation_id)
                    record = AnnotationRecord.from_dict({
                        "schema": ANNOTATION_RECORD_SCHEMA,
                        "annotation_id": annotation_id,
                        "frame_id": frame_id,
                        "class_id": class_id,
                        "bbox": bbox.to_dict(),
                        "source": "review_corrected" if corrected else "model_prelabeled",
                        "review_status": "confirmed",
                        "track_id": "",
                        "model_prelabel_provenance": {
                            "proposal_id": proposal_id,
                            "proposal_batch_id": batch_id,
                            "model_resource_id": resource_id,
                            "model_resource_revision": resource_revision,
                            "model_artifact_sha256": artifact_sha,
                            "backend_id": resolved_backend,
                            "confidence": confidence,
                            "corrected": corrected,
                        },
                    })
                    new_annotations.append(record)
                    if corrected:
                        hard_id = "hard_sample." + _sha256_value({
                            "proposal_batch_id": batch_id,
                            "proposal_id": proposal_id,
                            "reason": "model_prelabel_corrected",
                        }).split(":", 1)[1][:32]
                        hard_samples.append(HardSampleRecord.from_dict({
                            "schema": HARD_SAMPLE_RECORD_SCHEMA,
                            "hard_sample_id": hard_id,
                            "frame_id": frame_id,
                            "reason": "model_prelabel_corrected",
                            "review_status": "pending",
                            "annotation_ids": [annotation_id],
                            "model_resource_id": resource_id,
                            "failure_reason": "model_proposal_corrected_by_human",
                            "metadata": {
                                "proposal_id": proposal_id,
                                "proposal_batch_id": batch_id,
                                "confidence": confidence,
                                "original_class_id": original_class_id,
                                "original_bbox": original_bbox.to_dict(),
                                "corrected_class_id": class_id,
                                "corrected_bbox": bbox.to_dict(),
                            },
                        }))

                for raw in rejected:
                    proposal_id, frame_id, class_id, bbox, confidence, _corrected, original_class_id, original_bbox = parse(raw)
                    hard_id = "hard_sample." + _sha256_value({
                        "proposal_batch_id": batch_id,
                        "proposal_id": proposal_id,
                        "reason": "model_prelabel_rejected_false_positive",
                    }).split(":", 1)[1][:32]
                    hard_samples.append(HardSampleRecord.from_dict({
                        "schema": HARD_SAMPLE_RECORD_SCHEMA,
                        "hard_sample_id": hard_id,
                        "frame_id": frame_id,
                        "reason": "model_prelabel_rejected_false_positive",
                        "review_status": "pending",
                        "annotation_ids": [],
                        "model_resource_id": resource_id,
                        "failure_reason": "model_false_positive_rejected_by_human",
                        "metadata": {
                            "proposal_id": proposal_id,
                            "proposal_batch_id": batch_id,
                            "confidence": confidence,
                            "model_class_id": int(raw.get("model_class_id", -1)),
                            "model_label": str(raw.get("model_label", "") or ""),
                            "proposed_project_class_id": class_id,
                            "proposed_bbox": bbox.to_dict(),
                            "original_class_id": original_class_id,
                            "original_bbox": original_bbox.to_dict(),
                        },
                    }))

                annotations.extend(new_annotations)
                committed = self._committed_project(
                    project,
                    annotations=[item.to_dict() for item in annotations],
                    hard_samples=[item.to_dict() for item in hard_samples],
                )
                self._atomic_write_unlocked(committed)
                return committed

    def add_hard_sample(
        self,
        *,
        frame_id: str,
        reason: str,
        annotation_ids: Sequence[str] = (),
        review_status: str = "pending",
        model_resource_id: str = "",
        failure_reason: str = "",
        metadata: Mapping[str, Any] | None = None,
        hard_sample_id: str = "",
        extras: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> HardSampleRecord:
        identity_payload = {
            "frame_id": frame_id,
            "reason": reason,
            "annotation_ids": list(annotation_ids),
            "model_resource_id": model_resource_id,
            "failure_reason": failure_reason,
        }
        resolved_id = str(hard_sample_id or "").strip() or "hard_sample." + _sha256_value(identity_payload).split(":", 1)[1][:32]
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                record = HardSampleRecord.from_dict(
                    {
                        **deepcopy(dict(extras or {})),
                        "schema": HARD_SAMPLE_RECORD_SCHEMA,
                        "hard_sample_id": resolved_id,
                        "frame_id": frame_id,
                        "reason": reason,
                        "review_status": review_status,
                        "annotation_ids": list(annotation_ids),
                        "model_resource_id": model_resource_id,
                        "failure_reason": failure_reason,
                        "metadata": deepcopy(dict(metadata or {})),
                    }
                )
                records = list(project.hard_samples)
                self._verify_frame_unlocked(project, record.frame_id, missing_code="HARD_SAMPLE_FRAME_NOT_FOUND")
                prior = next((item for item in records if item.hard_sample_id == resolved_id), None)
                if prior is not None:
                    if prior.to_dict() == record.to_dict():
                        return prior
                    raise TrainingDatasetProjectError("HARD_SAMPLE_ID_CONFLICT", resolved_id)
                records.append(record)
                committed = self._committed_project(project, hard_samples=[item.to_dict() for item in records])
                self._atomic_write_unlocked(committed)
                return record

    def update_annotation(
        self,
        annotation_id: str,
        *,
        class_id: int | None = None,
        bbox: BoundingBox | Mapping[str, Any] | None = None,
        source: str | None = None,
        review_status: str | None = None,
        track_id: str | None = None,
        expected_revision: int | None = None,
    ) -> AnnotationRecord:
        """Atomically correct one annotation while preserving its stable identity.

        Class changes on tracked annotations are fail-closed unless the referenced
        track already has the requested class.  The store never silently detaches
        track relations while performing a bbox/category correction.
        """
        resolved_id = _required_string(
            annotation_id,
            code="ANNOTATION_ID_INVALID",
            field_name="annotation_id",
        )
        parsed_bbox = None if bbox is None else (bbox if isinstance(bbox, BoundingBox) else BoundingBox.from_dict(bbox))
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                records = list(project.annotations)
                index = next((idx for idx, item in enumerate(records) if item.annotation_id == resolved_id), None)
                if index is None:
                    raise TrainingDatasetProjectError("ANNOTATION_NOT_FOUND", resolved_id)
                prior = records[index]
                self._verify_frame_unlocked(project, prior.frame_id, missing_code="ANNOTATION_FRAME_NOT_FOUND")
                resolved_class_id = prior.class_id if class_id is None else class_id
                resolved_track_id = prior.track_id if track_id is None else str(track_id or "")
                if resolved_track_id:
                    track = next((item for item in project.tracks if item.track_id == resolved_track_id), None)
                    if track is None:
                        raise TrainingDatasetProjectError("ANNOTATION_TRACK_NOT_FOUND", resolved_track_id)
                    if resolved_class_id != track.class_id:
                        raise TrainingDatasetProjectError(
                            "ANNOTATION_CLASS_CHANGE_TRACK_CONFLICT",
                            f"annotation_id={resolved_id}; track_id={resolved_track_id}; track_class={track.class_id}; requested={resolved_class_id}",
                        )
                replacement = AnnotationRecord.from_dict(
                    {
                        **deepcopy(prior.extras),
                        "schema": ANNOTATION_RECORD_SCHEMA,
                        "annotation_id": prior.annotation_id,
                        "frame_id": prior.frame_id,
                        "class_id": resolved_class_id,
                        "bbox": (parsed_bbox or prior.bbox).to_dict(),
                        "source": prior.source if source is None else source,
                        "review_status": prior.review_status if review_status is None else review_status,
                        "track_id": resolved_track_id,
                    }
                )
                if replacement.to_dict() == prior.to_dict():
                    return prior
                records[index] = replacement
                committed = self._committed_project(project, annotations=[item.to_dict() for item in records])
                self._atomic_write_unlocked(committed)
                return replacement

    def delete_annotation(
        self,
        annotation_id: str,
        *,
        detach_references: bool = False,
        expected_revision: int | None = None,
    ) -> AnnotationProject:
        """Delete an annotation with explicit reference-detachment semantics.

        By default any track/hard-sample reference blocks deletion.  Review tools
        may opt into one atomic detach+delete transaction; this is never implicit.
        """
        resolved_id = _required_string(
            annotation_id,
            code="ANNOTATION_ID_INVALID",
            field_name="annotation_id",
        )
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                prior = next((item for item in project.annotations if item.annotation_id == resolved_id), None)
                if prior is None:
                    raise TrainingDatasetProjectError("ANNOTATION_NOT_FOUND", resolved_id)
                self._verify_frame_unlocked(project, prior.frame_id, missing_code="ANNOTATION_FRAME_NOT_FOUND")
                track_refs = [item.track_id for item in project.tracks if resolved_id in item.annotation_ids]
                hard_refs = [item.hard_sample_id for item in project.hard_samples if resolved_id in item.annotation_ids]
                if (track_refs or hard_refs) and not detach_references:
                    raise TrainingDatasetProjectError(
                        "ANNOTATION_DELETE_REFERENCED",
                        f"annotation_id={resolved_id}; tracks={track_refs}; hard_samples={hard_refs}",
                    )
                annotations = [item for item in project.annotations if item.annotation_id != resolved_id]
                tracks = []
                for item in project.tracks:
                    if resolved_id not in item.annotation_ids:
                        tracks.append(item)
                        continue
                    payload = item.to_dict()
                    payload["annotation_ids"] = [value for value in item.annotation_ids if value != resolved_id]
                    tracks.append(AnnotationTrack.from_dict(payload))
                hard_samples = []
                for item in project.hard_samples:
                    if resolved_id not in item.annotation_ids:
                        hard_samples.append(item)
                        continue
                    payload = item.to_dict()
                    payload["annotation_ids"] = [value for value in item.annotation_ids if value != resolved_id]
                    hard_samples.append(HardSampleRecord.from_dict(payload))
                committed = self._committed_project(
                    project,
                    annotations=[item.to_dict() for item in annotations],
                    tracks=[item.to_dict() for item in tracks],
                    hard_samples=[item.to_dict() for item in hard_samples],
                )
                self._atomic_write_unlocked(committed)
                return committed

    def update_hard_sample(
        self,
        hard_sample_id: str,
        *,
        reason: str | None = None,
        review_status: str | None = None,
        failure_reason: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> HardSampleRecord:
        resolved_id = _required_string(
            hard_sample_id,
            code="HARD_SAMPLE_ID_INVALID",
            field_name="hard_sample_id",
        )
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                records = list(project.hard_samples)
                index = next((idx for idx, item in enumerate(records) if item.hard_sample_id == resolved_id), None)
                if index is None:
                    raise TrainingDatasetProjectError("HARD_SAMPLE_NOT_FOUND", resolved_id)
                prior = records[index]
                self._verify_frame_unlocked(project, prior.frame_id, missing_code="HARD_SAMPLE_FRAME_NOT_FOUND")
                replacement = HardSampleRecord.from_dict(
                    {
                        **deepcopy(prior.extras),
                        "schema": HARD_SAMPLE_RECORD_SCHEMA,
                        "hard_sample_id": prior.hard_sample_id,
                        "frame_id": prior.frame_id,
                        "reason": prior.reason if reason is None else reason,
                        "review_status": prior.review_status if review_status is None else review_status,
                        "annotation_ids": list(prior.annotation_ids),
                        "model_resource_id": prior.model_resource_id,
                        "failure_reason": prior.failure_reason if failure_reason is None else failure_reason,
                        "metadata": deepcopy(prior.metadata if metadata is None else dict(metadata)),
                    }
                )
                if replacement.to_dict() == prior.to_dict():
                    return prior
                records[index] = replacement
                committed = self._committed_project(project, hard_samples=[item.to_dict() for item in records])
                self._atomic_write_unlocked(committed)
                return replacement

    def delete_hard_sample(
        self,
        hard_sample_id: str,
        *,
        expected_revision: int | None = None,
    ) -> AnnotationProject:
        resolved_id = _required_string(
            hard_sample_id,
            code="HARD_SAMPLE_ID_INVALID",
            field_name="hard_sample_id",
        )
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=False)
                self._ensure_expected_revision(project, expected_revision)
                prior = next((item for item in project.hard_samples if item.hard_sample_id == resolved_id), None)
                if prior is None:
                    raise TrainingDatasetProjectError("HARD_SAMPLE_NOT_FOUND", resolved_id)
                self._verify_frame_unlocked(project, prior.frame_id, missing_code="HARD_SAMPLE_FRAME_NOT_FOUND")
                records = [item for item in project.hard_samples if item.hard_sample_id != resolved_id]
                committed = self._committed_project(project, hard_samples=[item.to_dict() for item in records])
                self._atomic_write_unlocked(committed)
                return committed

    def export_yolo_detect(self, output_dir: str | Path) -> YoloExportReceipt:
        output = Path(output_dir).expanduser().resolve(strict=False)
        with self._thread_lock:
            with self._exclusive_file_lock():
                project = self._load_unlocked(verify_frame_files=True)
                frame_splits, groups = resolve_frame_splits(project)
                if output.exists():
                    raise TrainingDatasetProjectError("YOLO_EXPORT_OUTPUT_EXISTS", str(output))
                annotations_by_frame: dict[str, list[AnnotationRecord]] = {}
                for annotation in project.annotations:
                    if annotation.review_status == "rejected":
                        continue
                    annotations_by_frame.setdefault(annotation.frame_id, []).append(annotation)
                snapshot = {
                    "project_id": project.project_id,
                    "project_revision": project.revision,
                    "project_hash": project.project_hash,
                    "format": "yolo_detect",
                    "class_map": [item.to_dict() for item in project.classes],
                    "split": project.split.to_dict(),
                    "frames": [
                        {
                            "frame_id": frame.frame_id,
                            "content_sha256": frame.content_sha256,
                            "split": frame_splits[frame.frame_id],
                        }
                        for frame in project.frames
                    ],
                    "annotations": [item.to_dict() for item in project.annotations if item.review_status != "rejected"],
                }
                dataset_hash = _sha256_value(snapshot)
                dataset_version_id = "dataset." + dataset_hash.split(":", 1)[1][:32]
                dataset_version = DatasetVersion(
                    dataset_version_id=dataset_version_id,
                    project_id=project.project_id,
                    project_revision=project.revision,
                    project_hash=project.project_hash,
                    format="yolo_detect",
                    class_map=tuple((item.class_id, item.name) for item in project.classes),
                    split=project.split,
                    frame_ids=tuple(item.frame_id for item in project.frames),
                    annotation_ids=tuple(
                        item.annotation_id for item in project.annotations if item.review_status != "rejected"
                    ),
                    dataset_hash=dataset_hash,
                )
                staging = output.with_name(f".{output.name}.{uuid.uuid4().hex}.staging")
                split_counts = {name: 0 for name in SPLIT_NAMES}
                try:
                    for split_name in SPLIT_NAMES:
                        (staging / "images" / split_name).mkdir(parents=True, exist_ok=True)
                        (staging / "labels" / split_name).mkdir(parents=True, exist_ok=True)
                    for frame in project.frames:
                        split_name = frame_splits[frame.frame_id]
                        split_counts[split_name] += 1
                        source = self.root / Path(frame.relative_path)
                        suffix = source.suffix.lower()
                        image_name = f"{frame.frame_id}{suffix}"
                        label_name = f"{frame.frame_id}.txt"
                        shutil.copyfile(source, staging / "images" / split_name / image_name)
                        lines: list[str] = []
                        for annotation in sorted(
                            annotations_by_frame.get(frame.frame_id, []), key=lambda item: item.annotation_id
                        ):
                            bbox = annotation.bbox
                            cx = (bbox.x + bbox.width / 2.0) / frame.width
                            cy = (bbox.y + bbox.height / 2.0) / frame.height
                            nw = bbox.width / frame.width
                            nh = bbox.height / frame.height
                            values = (cx, cy, nw, nh)
                            if any(value < -1e-12 or value > 1.0 + 1e-12 for value in values):
                                raise TrainingDatasetProjectError("YOLO_EXPORT_NORMALIZATION_INVALID", annotation.annotation_id)
                            lines.append(
                                f"{annotation.class_id} {cx:.8f} {cy:.8f} {nw:.8f} {nh:.8f}"
                            )
                        (staging / "labels" / split_name / label_name).write_text(
                            "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n"
                        )
                    yaml_lines = [
                        "train: images/train",
                        "val: images/val",
                        "test: images/test",
                        "names:",
                    ]
                    for item in project.classes:
                        yaml_lines.append(f"  {item.class_id}: {_safe_yaml_scalar(item.name)}")
                    (staging / "data.yaml").write_text("\n".join(yaml_lines) + "\n", encoding="utf-8", newline="\n")
                    (staging / EXPORT_VERSION_FILENAME).write_text(
                        json.dumps(dataset_version.to_dict(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n",
                        encoding="utf-8",
                        newline="\n",
                    )
                    receipt = YoloExportReceipt(
                        ok=True,
                        output_dir=str(output),
                        dataset_version_id=dataset_version_id,
                        dataset_hash=dataset_hash,
                        project_id=project.project_id,
                        project_revision=project.revision,
                        project_hash=project.project_hash,
                        image_count=len(project.frames),
                        annotation_count=sum(len(items) for items in annotations_by_frame.values()),
                        split_counts=split_counts,
                        single_recording_group_warning=has_single_recording_group(project, frame_splits, groups),
                    )
                    (staging / EXPORT_RECEIPT_FILENAME).write_text(
                        json.dumps(receipt.to_dict(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n",
                        encoding="utf-8",
                        newline="\n",
                    )
                    output.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(staging, output)
                    return receipt
                except Exception:
                    shutil.rmtree(staging, ignore_errors=True)
                    raise


def project_authority_facts() -> dict[str, bool]:
    """Stable read-only architecture facts for tests/UI projection."""

    return {
        "data_only": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_promotion_authority": False,
    }


__all__ = [
    "ANNOTATION_PROJECT_SCHEMA",
    "ANNOTATION_PROJECT_CONTRACT",
    "ANNOTATION_CLASS_SCHEMA",
    "FRAME_RECORD_SCHEMA",
    "ANNOTATION_RECORD_SCHEMA",
    "ANNOTATION_TRACK_SCHEMA",
    "HARD_SAMPLE_RECORD_SCHEMA",
    "DATASET_VERSION_SCHEMA",
    "YOLO_EXPORT_RECEIPT_SCHEMA",
    "PROJECT_FILENAME",
    "FRAME_DIRNAME",
    "ANNOTATION_SOURCES",
    "REVIEW_STATUSES",
    "HARD_SAMPLE_REVIEW_STATUSES",
    "SPLIT_NAMES",
    "SUPPORTED_IMAGE_SUFFIXES",
    "TrainingDatasetProjectError",
    "AnnotationClass",
    "FrameRecord",
    "BoundingBox",
    "AnnotationRecord",
    "AnnotationTrack",
    "HardSampleRecord",
    "SplitConfig",
    "DatasetVersion",
    "AnnotationProject",
    "ProjectCommitResult",
    "ImageImportResult",
    "DetachedFrameImportResult",
    "DetachedFrameSequenceSpec",
    "DetachedFrameSequenceImportResult",
    "YoloExportReceipt",
    "AnnotationProjectStore",
    "resolve_frame_splits",
    "validate_annotation_project",
    "project_authority_facts",
]
