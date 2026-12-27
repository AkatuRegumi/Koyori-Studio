from __future__ import annotations

"""Typed human teaching evidence in the existing AnnotationProject document.

No persistence or execution lives here. AnnotationProjectStore owns the payload,
revision, lock and commit. A reviewed explanation is not a verified action, input
fact, detector label, fresh SceneState or admitted skill.
"""

from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any, Mapping
import uuid

from automation_studio.training_dataset_project import BoundingBox, TrainingDatasetProjectError

TEACHING_KEY = "gameplay_strategy_teaching"
TEACHING_SCHEMA = "gameplay_strategy_teaching_v0_1"
TEACHING_KINDS = ("observation", "danger_action", "result_verification")
TEACHING_REVIEW_STATUSES = ("draft", "human_reviewed", "rejected")
MAX_TEACHING_RECORDS = 2000


def _text(value: Any, name: str, *, optional: bool = False) -> str:
    if not isinstance(value, str) or len(value) > 2000 or "\x00" in value:
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_TEXT_INVALID", name)
    value = value.strip()
    if not optional and not value:
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_TEXT_REQUIRED", name)
    return value


@dataclass(frozen=True)
class GameplayTeachingRecord:
    record_id: str
    dataset_project_id: str
    sequence_id: str
    sequence_fingerprint: str
    start_frame_id: str
    end_frame_id: str
    kind: str
    description: str
    suggestion: str = ""
    success_note: str = ""
    region: BoundingBox | None = None
    region_frame_id: str = ""
    source: str = "human_annotation"
    review_status: str = "draft"
    revision: int = 1
    spatial_keyframes: tuple = ()

    def to_dict(self) -> dict[str, Any]:
        result = {"record_id": self.record_id, "dataset_project_id": self.dataset_project_id,
            "sequence_id": self.sequence_id, "sequence_fingerprint": self.sequence_fingerprint,
            "start_frame_id": self.start_frame_id, "end_frame_id": self.end_frame_id,
            "kind": self.kind, "description": self.description, "suggestion": self.suggestion,
            "success_note": self.success_note, "region": self.region.to_dict() if self.region else None,
            "region_frame_id": self.region_frame_id, "source": self.source,
            "review_status": self.review_status, "revision": self.revision}
        # Preserve the old document/hash representation when no extension exists.
        if self.spatial_keyframes:
            result["spatial_keyframes"] = [item.to_dict() for item in self.spatial_keyframes]
        return result

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "GameplayTeachingRecord":
        keys = set(cls.__dataclass_fields__)
        if not isinstance(data, Mapping) or set(data) not in (keys, keys - {"spatial_keyframes"}):
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RECORD_FIELDS_INVALID")
        if not isinstance(data["record_id"], str) or not re.fullmatch(r"teaching\.[0-9a-f]{32}", data["record_id"]):
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RECORD_ID_INVALID")
        if type(data["revision"]) is not int or data["revision"] < 1:
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_REVISION_INVALID")
        if data["kind"] not in TEACHING_KINDS or data["review_status"] not in TEACHING_REVIEW_STATUSES:
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_CATEGORY_INVALID")
        if data["source"] != "human_annotation":
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_SOURCE_INVALID")
        if not isinstance(data["sequence_fingerprint"], str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", data["sequence_fingerprint"]):
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_FINGERPRINT_INVALID")
        values = dict(data)
        from automation_studio.gameplay_spatial_teaching import SpatialTeachingKeyframe, MAX_SPATIAL_KEYFRAMES
        spatial = data.get("spatial_keyframes", [])
        if not isinstance(spatial, list) or len(spatial) > MAX_SPATIAL_KEYFRAMES:
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_BUDGET_INVALID")
        values["spatial_keyframes"] = tuple(SpatialTeachingKeyframe.from_dict(item) for item in spatial)
        if len({(s.frame_id, s.role) for s in values["spatial_keyframes"]}) != len(spatial):
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_ANCHOR_DUPLICATE")
        for key in ("dataset_project_id", "sequence_id", "start_frame_id", "end_frame_id", "description"):
            values[key] = _text(data[key], key)
        for key in ("suggestion", "success_note", "region_frame_id"):
            values[key] = _text(data[key], key, optional=True)
        if data["region"] is not None and (not isinstance(data["region"], Mapping)
                or set(data["region"]) != {"x", "y", "width", "height"}):
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_REGION_INVALID")
        values["region"] = BoundingBox.from_dict(data["region"]) if data["region"] is not None else None
        if bool(values["region"]) != bool(values["region_frame_id"]):
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_REGION_ANCHOR_REQUIRED")
        return cls(**values)


def teaching_records(project: Any) -> tuple[GameplayTeachingRecord, ...]:
    if TEACHING_KEY not in project.extras:
        return ()
    payload = project.extras[TEACHING_KEY]
    if (not isinstance(payload, Mapping) or set(payload) != {"schema", "records"}
            or payload["schema"] != TEACHING_SCHEMA or not isinstance(payload["records"], list)
            or len(payload["records"]) > MAX_TEACHING_RECORDS):
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_DOCUMENT_INVALID")
    records = tuple(GameplayTeachingRecord.from_dict(item) for item in payload["records"])
    if len({r.record_id for r in records}) != len(records):
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RECORD_ID_DUPLICATE")
    if any(r.dataset_project_id != project.project_id for r in records):
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_DATASET_IDENTITY_MISMATCH")
    return records


def sequence_frames(project: Any, sequence_id: str) -> tuple[Any, ...]:
    if not sequence_id:
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_SELECT_RECORDING")
    from automation_studio.gameplay_video import video_assets, VideoFrames
    asset = next((a for a in video_assets(project) if a["sequence_id"] == sequence_id), None)
    if asset is not None:
        return VideoFrames(asset)
    frames = tuple(f for f in project.frames if isinstance(f.extras.get("capture_sequence"), Mapping)
        and f.extras["capture_sequence"].get("sequence_id") == sequence_id)
    if not frames:
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_SEQUENCE_MISSING")
    # Formal sequence order is stored acquisition order, never an inferred FPS.
    positions = [f.extras["capture_sequence"].get("sequence_index") for f in frames]
    if (any(type(i) is not int or i < 0 for i in positions)
            or positions != list(range(len(frames)))):
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_SEQUENCE_ORDER_INVALID")
    return frames


def sequence_fingerprint(project: Any, sequence_id: str) -> str:
    from automation_studio.gameplay_video import video_assets
    asset = next((a for a in video_assets(project) if a["sequence_id"] == sequence_id), None)
    payload = {"dataset_project_id": project.project_id, "sequence_id": sequence_id,
        **({"video": asset} if asset is not None else
            {"frames": [f.to_dict() for f in sequence_frames(project, sequence_id)]})}
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_teaching_reference(project: Any, record: GameplayTeachingRecord, *, root=None) -> tuple[int, int]:
    if record.dataset_project_id != project.project_id:
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_DATASET_IDENTITY_MISMATCH")
    if record.sequence_fingerprint != sequence_fingerprint(project, record.sequence_id):
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RECORDING_CHANGED")
    frames = sequence_frames(project, record.sequence_id)
    start, end = frame_position(frames, record.start_frame_id), frame_position(frames, record.end_frame_id)
    if end < start:
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_RANGE_REVERSED")
    if record.region is not None:
        region_index = frame_position(frames, record.region_frame_id)
        if not start <= region_index <= end:
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_REGION_NOT_IN_RANGE")
        frame = frames[region_index]
        box = record.region
        if box.x + box.width > frame.width + 1e-9 or box.y + box.height > frame.height + 1e-9:
            raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_REGION_OUT_OF_BOUNDS")
    from automation_studio.gameplay_spatial_teaching import validate_spatial_references
    validate_spatial_references(project, record, frames, start, end, root=root)
    return start, end


def frame_position(frames: Any, frame_id: str) -> int:
    if hasattr(frames, "frame_position"):
        return frames.frame_position(frame_id)
    for index, frame in enumerate(frames):
        if frame.frame_id == frame_id: return index
    raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_FRAME_NOT_IN_RECORDING")


def make_teaching_record(project: Any, *, sequence_id: str, start_frame_id: str, end_frame_id: str,
        kind: str, description: str, suggestion: str = "", success_note: str = "",
        region: BoundingBox | None = None, region_frame_id: str = "",
        review_status: str = "draft", spatial_keyframes: tuple = ()) -> GameplayTeachingRecord:
    record = GameplayTeachingRecord(record_id="teaching." + uuid.uuid4().hex,
        dataset_project_id=project.project_id, sequence_id=sequence_id,
        sequence_fingerprint=sequence_fingerprint(project, sequence_id),
        start_frame_id=start_frame_id, end_frame_id=end_frame_id, kind=kind,
        description=description, suggestion=suggestion, success_note=success_note,
        region=region, region_frame_id=region_frame_id, review_status=review_status,
        spatial_keyframes=spatial_keyframes)
    record = GameplayTeachingRecord.from_dict(record.to_dict())
    validate_teaching_reference(project, record)
    return record
