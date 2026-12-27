from __future__ import annotations

"""Layer 5D tracker-assisted annotation proposal/review foundation.

The tracker is a data-side proposal producer.  It never mutates annotation truth
until a human-reviewed proposal batch is explicitly committed through the
Layer 5A AnnotationProjectStore CAS boundary.
"""

from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Iterable, Mapping, Sequence
import uuid

from .services.opencv_image_io import decode_cv_image_file
from .training_dataset_project import (
    AnnotationProject,
    AnnotationProjectStore,
    AnnotationRecord,
    BoundingBox,
    FrameRecord,
    TrainingDatasetProjectError,
)

TRACK_PROPOSAL_SCHEMA = "track_proposal_v0_1"
TRACK_PROPOSAL_BATCH_SCHEMA = "track_proposal_batch_v0_1"
TRACK_ASSISTED_CONTRACT = (
    "manual_keyframe_to_bounded_tracker_proposal_review_then_atomic_annotation_track_promotion_"
    "data_only_no_runner_no_input_no_capture_no_model_promotion_v0_1"
)
TRACKER_BACKEND_ID = "opencv_template_match_v0_1"
PROPOSAL_DIRNAME = "track_proposals"

PROPOSAL_RECOMMENDATIONS = {"suggested", "needs_review"}
PROPOSAL_DECISIONS = {"pending", "accepted", "rejected"}


class TrackAssistedAnnotationError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _required_text(value: Any, code: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise TrackAssistedAnnotationError(code)
    return text


def _finite(value: Any, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TrackAssistedAnnotationError(code)
    result = float(value)
    if not math.isfinite(result):
        raise TrackAssistedAnnotationError(code)
    return result


@dataclass(frozen=True, slots=True)
class TrackerParameters:
    max_frames: int = 30
    search_radius_ratio: float = 1.75
    search_radius_min_px: int = 24
    high_confidence: float = 0.90
    review_confidence: float = 0.72
    max_center_jump_ratio: float = 1.75

    def validate(self) -> "TrackerParameters":
        if isinstance(self.max_frames, bool) or not isinstance(self.max_frames, int) or self.max_frames <= 0 or self.max_frames > 500:
            raise TrackAssistedAnnotationError("TRACKER_MAX_FRAMES_INVALID")
        for value, code in (
            (self.search_radius_ratio, "TRACKER_SEARCH_RADIUS_RATIO_INVALID"),
            (self.high_confidence, "TRACKER_HIGH_CONFIDENCE_INVALID"),
            (self.review_confidence, "TRACKER_REVIEW_CONFIDENCE_INVALID"),
            (self.max_center_jump_ratio, "TRACKER_CENTER_JUMP_INVALID"),
        ):
            _finite(value, code)
        if self.search_radius_ratio <= 0:
            raise TrackAssistedAnnotationError("TRACKER_SEARCH_RADIUS_RATIO_INVALID")
        if isinstance(self.search_radius_min_px, bool) or not isinstance(self.search_radius_min_px, int) or self.search_radius_min_px < 1:
            raise TrackAssistedAnnotationError("TRACKER_SEARCH_RADIUS_MIN_INVALID")
        if not (0 <= self.review_confidence <= self.high_confidence <= 1):
            raise TrackAssistedAnnotationError("TRACKER_CONFIDENCE_THRESHOLDS_INVALID")
        if self.max_center_jump_ratio <= 0:
            raise TrackAssistedAnnotationError("TRACKER_CENTER_JUMP_INVALID")
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_frames": self.max_frames,
            "search_radius_ratio": self.search_radius_ratio,
            "search_radius_min_px": self.search_radius_min_px,
            "high_confidence": self.high_confidence,
            "review_confidence": self.review_confidence,
            "max_center_jump_ratio": self.max_center_jump_ratio,
        }


@dataclass(frozen=True, slots=True)
class TrackProposal:
    proposal_id: str
    frame_id: str
    frame_index: int
    class_id: int
    bbox: BoundingBox
    confidence: float
    recommendation: str
    decision: str = "pending"
    anomaly_codes: tuple[str, ...] = ()
    center_jump_ratio: float = 0.0
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = TRACK_PROPOSAL_SCHEMA

    def __post_init__(self) -> None:
        if not self.proposal_id or not self.frame_id:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_IDENTITY_INVALID")
        if self.recommendation not in PROPOSAL_RECOMMENDATIONS:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_RECOMMENDATION_INVALID", self.recommendation)
        if self.decision not in PROPOSAL_DECISIONS:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_DECISION_INVALID", self.decision)
        if not (0.0 <= self.confidence <= 1.0):
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_CONFIDENCE_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            **deepcopy(self.extras),
            "schema": self.schema,
            "proposal_id": self.proposal_id,
            "frame_id": self.frame_id,
            "frame_index": self.frame_index,
            "class_id": self.class_id,
            "bbox": self.bbox.to_dict(),
            "confidence": self.confidence,
            "recommendation": self.recommendation,
            "decision": self.decision,
            "anomaly_codes": list(self.anomaly_codes),
            "center_jump_ratio": self.center_jump_ratio,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TrackProposal":
        schema = str(payload.get("schema", TRACK_PROPOSAL_SCHEMA) or TRACK_PROPOSAL_SCHEMA)
        if schema != TRACK_PROPOSAL_SCHEMA:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_SCHEMA_UNSUPPORTED", schema)
        known = {
            "schema", "proposal_id", "frame_id", "frame_index", "class_id", "bbox", "confidence",
            "recommendation", "decision", "anomaly_codes", "center_jump_ratio",
        }
        anomalies = payload.get("anomaly_codes", [])
        if not isinstance(anomalies, list):
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_ANOMALIES_INVALID")
        return cls(
            proposal_id=_required_text(payload.get("proposal_id"), "TRACK_PROPOSAL_ID_INVALID"),
            frame_id=_required_text(payload.get("frame_id"), "TRACK_PROPOSAL_FRAME_ID_INVALID"),
            frame_index=int(payload.get("frame_index", -1)),
            class_id=int(payload.get("class_id", -1)),
            bbox=BoundingBox.from_dict(payload.get("bbox", {})),
            confidence=_finite(payload.get("confidence"), "TRACK_PROPOSAL_CONFIDENCE_INVALID"),
            recommendation=str(payload.get("recommendation", "") or ""),
            decision=str(payload.get("decision", "pending") or "pending"),
            anomaly_codes=tuple(str(x) for x in anomalies),
            center_jump_ratio=_finite(payload.get("center_jump_ratio", 0.0), "TRACK_PROPOSAL_CENTER_JUMP_INVALID"),
            extras={str(k): deepcopy(v) for k, v in payload.items() if str(k) not in known},
            schema=schema,
        )


@dataclass(frozen=True, slots=True)
class TrackProposalBatch:
    batch_id: str
    project_id: str
    project_revision: int
    project_hash: str
    keyframe_annotation_id: str
    keyframe_frame_id: str
    keyframe_index: int
    class_id: int
    track_id: str
    backend_id: str
    parameters: TrackerParameters
    proposals: tuple[TrackProposal, ...]
    stopped_reason: str = ""
    stopped_frame_id: str = ""
    batch_hash: str = ""
    schema: str = TRACK_PROPOSAL_BATCH_SCHEMA
    contract: str = TRACK_ASSISTED_CONTRACT

    def to_dict(self, *, include_hash: bool = True) -> dict[str, Any]:
        payload = {
            "schema": self.schema,
            "contract": self.contract,
            "batch_id": self.batch_id,
            "project_id": self.project_id,
            "project_revision": self.project_revision,
            "project_hash": self.project_hash,
            "keyframe_annotation_id": self.keyframe_annotation_id,
            "keyframe_frame_id": self.keyframe_frame_id,
            "keyframe_index": self.keyframe_index,
            "class_id": self.class_id,
            "track_id": self.track_id,
            "backend_id": self.backend_id,
            "parameters": self.parameters.to_dict(),
            "proposals": [item.to_dict() for item in self.proposals],
            "stopped_reason": self.stopped_reason,
            "stopped_frame_id": self.stopped_frame_id,
        }
        if include_hash:
            payload["batch_hash"] = self.batch_hash
        return payload

    def with_hash(self) -> "TrackProposalBatch":
        digest = _sha256(self.to_dict(include_hash=False))
        return replace(self, batch_hash=digest)

    def validate_hash(self) -> None:
        expected = _sha256(self.to_dict(include_hash=False))
        if self.batch_hash != expected:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_HASH_MISMATCH")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TrackProposalBatch":
        if str(payload.get("schema", "")) != TRACK_PROPOSAL_BATCH_SCHEMA:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_SCHEMA_UNSUPPORTED")
        if str(payload.get("contract", "")) != TRACK_ASSISTED_CONTRACT:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_CONTRACT_UNSUPPORTED")
        params_payload = payload.get("parameters", {})
        if not isinstance(params_payload, Mapping):
            raise TrackAssistedAnnotationError("TRACKER_PARAMETERS_INVALID")
        parameters = TrackerParameters(
            max_frames=int(params_payload.get("max_frames", 30)),
            search_radius_ratio=float(params_payload.get("search_radius_ratio", 1.75)),
            search_radius_min_px=int(params_payload.get("search_radius_min_px", 24)),
            high_confidence=float(params_payload.get("high_confidence", 0.90)),
            review_confidence=float(params_payload.get("review_confidence", 0.72)),
            max_center_jump_ratio=float(params_payload.get("max_center_jump_ratio", 1.75)),
        ).validate()
        proposals_payload = payload.get("proposals", [])
        if not isinstance(proposals_payload, list):
            raise TrackAssistedAnnotationError("TRACK_PROPOSALS_INVALID")
        batch = cls(
            batch_id=_required_text(payload.get("batch_id"), "TRACK_PROPOSAL_BATCH_ID_INVALID"),
            project_id=_required_text(payload.get("project_id"), "TRACK_PROPOSAL_PROJECT_ID_INVALID"),
            project_revision=int(payload.get("project_revision", -1)),
            project_hash=_required_text(payload.get("project_hash"), "TRACK_PROPOSAL_PROJECT_HASH_INVALID"),
            keyframe_annotation_id=_required_text(payload.get("keyframe_annotation_id"), "TRACK_PROPOSAL_KEYFRAME_INVALID"),
            keyframe_frame_id=_required_text(payload.get("keyframe_frame_id"), "TRACK_PROPOSAL_KEYFRAME_FRAME_INVALID"),
            keyframe_index=int(payload.get("keyframe_index", -1)),
            class_id=int(payload.get("class_id", -1)),
            track_id=_required_text(payload.get("track_id"), "TRACK_PROPOSAL_TRACK_ID_INVALID"),
            backend_id=_required_text(payload.get("backend_id"), "TRACKER_BACKEND_ID_INVALID"),
            parameters=parameters,
            proposals=tuple(TrackProposal.from_dict(x) for x in proposals_payload),
            stopped_reason=str(payload.get("stopped_reason", "") or ""),
            stopped_frame_id=str(payload.get("stopped_frame_id", "") or ""),
            batch_hash=str(payload.get("batch_hash", "") or ""),
        )
        batch.validate_hash()
        return batch


class TrackProposalStore:
    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.root = self.project_root / PROPOSAL_DIRNAME

    def path_for(self, batch_id: str) -> Path:
        safe = "".join(ch for ch in str(batch_id) if ch.isalnum() or ch in "._-")
        if not safe:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_ID_INVALID")
        return self.root / f"{safe}.json"

    def save(self, batch: TrackProposalBatch) -> Path:
        batch = batch.with_hash()
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path_for(batch.batch_id)
        text = json.dumps(batch.to_dict(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        temp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=self.root, prefix=".track.", suffix=".tmp", delete=False) as h:
                temp = Path(h.name)
                h.write(text)
                h.flush()
                os.fsync(h.fileno())
            os.replace(temp, path)
            temp = None
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return path

    def load(self, batch_id: str) -> TrackProposalBatch:
        path = self.path_for(batch_id)
        if not path.is_file():
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_NOT_FOUND", str(path))
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_READ_FAILED", str(exc)) from exc
        if not isinstance(payload, Mapping):
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_OBJECT_REQUIRED")
        return TrackProposalBatch.from_dict(payload)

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


class OpenCvTemplateTracker:
    backend_id = TRACKER_BACKEND_ID

    def __init__(self, *, cv2_module: Any | None = None, np_module: Any | None = None) -> None:
        self.cv2 = cv2_module
        self.np = np_module

    def _modules(self) -> tuple[Any, Any]:
        cv2 = self.cv2
        np = self.np
        if cv2 is None:
            import cv2 as cv2_import  # type: ignore
            cv2 = cv2_import
        if np is None:
            import numpy as np_import  # type: ignore
            np = np_import
        return cv2, np

    def _load_gray(self, path: Path) -> Any:
        cv2, _np = self._modules()
        image = decode_cv_image_file(path, flags=cv2.IMREAD_GRAYSCALE, cv2_module=cv2, np_module=self.np)
        if image is None:
            raise TrackAssistedAnnotationError("TRACKER_FRAME_DECODE_FAILED", str(path))
        return image

    @staticmethod
    def _int_bbox(bbox: BoundingBox, width: int, height: int) -> tuple[int, int, int, int]:
        x = max(0, min(int(round(bbox.x)), width - 1))
        y = max(0, min(int(round(bbox.y)), height - 1))
        w = max(2, min(int(round(bbox.width)), width - x))
        h = max(2, min(int(round(bbox.height)), height - y))
        return x, y, w, h

    def propose_forward(
        self,
        *,
        project_root: Path,
        frames: Sequence[FrameRecord],
        keyframe_index: int,
        keyframe_bbox: BoundingBox,
        class_id: int,
        batch_id: str,
        parameters: TrackerParameters,
        frame_loader: Any | None = None,
        stop_on_anomaly: bool = False,
        cancelled: Any | None = None,
    ) -> tuple[tuple[TrackProposal, ...], str, str]:
        cv2, _np = self._modules()
        params = parameters.validate()
        if keyframe_index < 0 or keyframe_index >= len(frames):
            raise TrackAssistedAnnotationError("TRACKER_KEYFRAME_INDEX_INVALID")
        current_frame = frames[keyframe_index]
        load = frame_loader or (lambda frame: self._load_gray(project_root / frame.relative_path))
        current_image = load(current_frame)
        x, y, w, h = self._int_bbox(keyframe_bbox, current_image.shape[1], current_image.shape[0])
        if w < 2 or h < 2:
            raise TrackAssistedAnnotationError("TRACKER_KEYFRAME_BBOX_INVALID")
        current_bbox = BoundingBox(float(x), float(y), float(w), float(h))
        sequence_payload = current_frame.extras.get("capture_sequence", {})
        sequence_id = (
            str(sequence_payload.get("sequence_id", "") or "")
            if isinstance(sequence_payload, Mapping)
            else ""
        )
        proposals: list[TrackProposal] = []
        stop_reason = "END_OF_SEQUENCE"
        stop_frame = ""

        end_index = min(len(frames), keyframe_index + 1 + params.max_frames)
        for frame_index in range(keyframe_index + 1, end_index):
            if cancelled is not None and cancelled():
                stop_reason = "CANCELLED"
                break
            target_frame = frames[frame_index]
            if sequence_id:
                target_sequence_payload = target_frame.extras.get("capture_sequence", {})
                target_sequence_id = (
                    str(target_sequence_payload.get("sequence_id", "") or "")
                    if isinstance(target_sequence_payload, Mapping)
                    else ""
                )
                if target_sequence_id != sequence_id:
                    stop_reason = "SEQUENCE_BOUNDARY_REACHED"
                    stop_frame = target_frame.frame_id
                    break
            target_image = load(target_frame)
            if target_image.shape != current_image.shape:
                stop_reason = "FRAME_DIMENSIONS_CHANGED"
                stop_frame = target_frame.frame_id
                break
            cx, cy, cw, ch = self._int_bbox(current_bbox, current_image.shape[1], current_image.shape[0])
            template = current_image[cy:cy + ch, cx:cx + cw]
            if template.size == 0 or template.shape[0] < 2 or template.shape[1] < 2:
                stop_reason = "TEMPLATE_EMPTY"
                stop_frame = target_frame.frame_id
                break
            if stop_on_anomaly and float(template.std()) < 2:
                stop_reason = "TEMPLATE_UNINFORMATIVE"
                stop_frame = target_frame.frame_id
                break

            radius = max(params.search_radius_min_px, int(round(max(cw, ch) * params.search_radius_ratio)))
            sx0 = max(0, cx - radius)
            sy0 = max(0, cy - radius)
            sx1 = min(target_image.shape[1], cx + cw + radius)
            sy1 = min(target_image.shape[0], cy + ch + radius)
            search = target_image[sy0:sy1, sx0:sx1]
            if search.shape[0] < ch or search.shape[1] < cw:
                stop_reason = "SEARCH_REGION_TOO_SMALL"
                stop_frame = target_frame.frame_id
                break

            # SQDIFF_NORMED behaves sensibly even on low-texture templates; map
            # the minimum cost back into a [0,1] confidence.
            scores = cv2.matchTemplate(search, template, cv2.TM_SQDIFF_NORMED)
            min_val, _max_val, min_loc, _max_loc = cv2.minMaxLoc(scores)
            confidence = max(0.0, min(1.0, 1.0 - float(min_val)))
            nx = sx0 + int(min_loc[0])
            ny = sy0 + int(min_loc[1])
            predicted = BoundingBox(float(nx), float(ny), float(cw), float(ch))

            prior_cx = current_bbox.x + current_bbox.width / 2.0
            prior_cy = current_bbox.y + current_bbox.height / 2.0
            next_cx = predicted.x + predicted.width / 2.0
            next_cy = predicted.y + predicted.height / 2.0
            jump = math.hypot(next_cx - prior_cx, next_cy - prior_cy)
            diagonal = max(math.hypot(current_bbox.width, current_bbox.height), 1.0)
            jump_ratio = jump / diagonal
            anomalies: list[str] = []
            if jump_ratio > params.max_center_jump_ratio:
                anomalies.append("CENTER_JUMP")
            if predicted.x <= 0 or predicted.y <= 0 or predicted.x + predicted.width >= target_frame.width or predicted.y + predicted.height >= target_frame.height:
                anomalies.append("TOUCHES_FRAME_EDGE")

            if confidence < params.review_confidence:
                stop_reason = "LOW_CONFIDENCE"
                stop_frame = target_frame.frame_id
                break
            if stop_on_anomaly and anomalies:
                stop_reason = anomalies[0]
                stop_frame = target_frame.frame_id
                break
            recommendation = "suggested" if confidence >= params.high_confidence and not anomalies else "needs_review"
            proposal_id = "proposal." + _sha256({
                "batch_id": batch_id,
                "frame_id": target_frame.frame_id,
                "bbox": predicted.to_dict(),
                "backend": self.backend_id,
            }).split(":", 1)[1][:32]
            proposals.append(
                TrackProposal(
                    proposal_id=proposal_id,
                    frame_id=target_frame.frame_id,
                    frame_index=frame_index,
                    class_id=class_id,
                    bbox=predicted,
                    confidence=confidence,
                    recommendation=recommendation,
                    anomaly_codes=tuple(anomalies),
                    center_jump_ratio=jump_ratio,
                )
            )
            current_image = target_image
            current_bbox = predicted
        else:
            if end_index < len(frames):
                stop_reason = "MAX_FRAMES_REACHED"
                stop_frame = frames[end_index - 1].frame_id if end_index > 0 else ""
        return tuple(proposals), stop_reason, stop_frame


class TrackAssistedAnnotationSession:
    """Headless proposal/review session over one AnnotationProject."""

    def __init__(self, project_root: str | Path, *, tracker: OpenCvTemplateTracker | None = None) -> None:
        self.store = AnnotationProjectStore(project_root)
        self.project = self.store.load(verify_frame_files=True)
        self.proposal_store = TrackProposalStore(project_root)
        self.tracker = tracker or OpenCvTemplateTracker()
        self.active_batch: TrackProposalBatch | None = None
        self.restore_latest_compatible_batch()

    def restore_latest_compatible_batch(self) -> TrackProposalBatch | None:
        for batch_id in self.proposal_store.list_batch_ids():
            try:
                batch = self.proposal_store.load(batch_id)
            except Exception:
                continue
            if (
                batch.project_id == self.project.project_id
                and batch.project_revision == self.project.revision
                and batch.project_hash == self.project.project_hash
            ):
                self.active_batch = batch
                return batch
        self.active_batch = None
        return None

    def reload(self) -> AnnotationProject:
        self.project = self.store.load(verify_frame_files=True)
        return self.project

    def _annotation(self, annotation_id: str) -> AnnotationRecord:
        resolved = str(annotation_id or "").strip()
        item = next((x for x in self.project.annotations if x.annotation_id == resolved), None)
        if item is None:
            raise TrackAssistedAnnotationError("TRACKER_KEYFRAME_ANNOTATION_NOT_FOUND", resolved)
        return item

    def generate_forward(
        self,
        keyframe_annotation_id: str,
        *,
        parameters: TrackerParameters | None = None,
    ) -> TrackProposalBatch:
        self.reload()
        if self.active_batch is not None:
            batch = self.active_batch
            if (
                batch.project_id == self.project.project_id
                and batch.project_revision == self.project.revision
                and batch.project_hash == self.project.project_hash
            ):
                raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_ACTIVE", batch.batch_id)
            raise TrackAssistedAnnotationError(
                "TRACK_PROPOSAL_BATCH_STALE",
                f"{batch.batch_id}; proposal_revision={batch.project_revision}; current_revision={self.project.revision}",
            )
        keyframe = self._annotation(keyframe_annotation_id)
        if keyframe.track_id:
            raise TrackAssistedAnnotationError("TRACKER_KEYFRAME_ALREADY_TRACKED", keyframe.track_id)
        frame_index = next((i for i, f in enumerate(self.project.frames) if f.frame_id == keyframe.frame_id), None)
        if frame_index is None:
            raise TrackAssistedAnnotationError("TRACKER_KEYFRAME_FRAME_NOT_FOUND", keyframe.frame_id)
        params = (parameters or TrackerParameters()).validate()
        batch_id = f"track_batch.{uuid.uuid4().hex}"
        track_id = f"track.{uuid.uuid4().hex}"
        proposals, stopped_reason, stopped_frame_id = self.tracker.propose_forward(
            project_root=self.store.root,
            frames=self.project.frames,
            keyframe_index=frame_index,
            keyframe_bbox=keyframe.bbox,
            class_id=keyframe.class_id,
            batch_id=batch_id,
            parameters=params,
        )
        batch = TrackProposalBatch(
            batch_id=batch_id,
            project_id=self.project.project_id,
            project_revision=self.project.revision,
            project_hash=self.project.project_hash,
            keyframe_annotation_id=keyframe.annotation_id,
            keyframe_frame_id=keyframe.frame_id,
            keyframe_index=frame_index,
            class_id=keyframe.class_id,
            track_id=track_id,
            backend_id=self.tracker.backend_id,
            parameters=params,
            proposals=proposals,
            stopped_reason=stopped_reason,
            stopped_frame_id=stopped_frame_id,
        ).with_hash()
        self.proposal_store.save(batch)
        self.active_batch = batch
        return batch

    def load_batch(self, batch_id: str) -> TrackProposalBatch:
        self.active_batch = self.proposal_store.load(batch_id)
        return self.active_batch

    def _save_batch(self, batch: TrackProposalBatch) -> TrackProposalBatch:
        batch = batch.with_hash()
        self.proposal_store.save(batch)
        self.active_batch = batch
        return batch

    def set_decisions(
        self, proposal_ids: Sequence[str], decision: str, *,
        expected_batch_id: str | None = None,
        expected_batch_hash: str | None = None,
    ) -> TrackProposalBatch:
        """Review an explicit set atomically; this never promotes annotation truth."""
        return self._review_decisions(
            proposal_ids, decision, expected_batch_id=expected_batch_id,
            expected_batch_hash=expected_batch_hash,
        )

    def set_decision(self, proposal_id: str, decision: str, *, bbox: BoundingBox | Mapping[str, Any] | None = None) -> TrackProposalBatch:
        return self._review_decisions((proposal_id,), decision, bbox=bbox)

    def _review_decisions(
        self, proposal_ids: Sequence[str], decision: str, *,
        bbox: BoundingBox | Mapping[str, Any] | None = None,
        expected_batch_id: str | None = None,
        expected_batch_hash: str | None = None,
    ) -> TrackProposalBatch:
        batch = self.active_batch
        if batch is None:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_NOT_ACTIVE")
        batch.validate_hash()
        if decision not in PROPOSAL_DECISIONS:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_DECISION_INVALID", decision)
        ids = frozenset(proposal_ids)
        if not ids:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_SELECTION_EMPTY")
        if expected_batch_id is not None and expected_batch_id != batch.batch_id:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_ID_MISMATCH")
        if expected_batch_hash is not None and expected_batch_hash != batch.batch_hash:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_REVISION_CONFLICT")
        available = {item.proposal_id for item in batch.proposals}
        if len(available) != len(batch.proposals):
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_DUPLICATE_ID")
        if not ids <= available:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_NOT_FOUND", ", ".join(sorted(ids - available)))
        # Persist the same numeric representation used by the formal loader;
        # integer-valued GUI corrections must survive batch hash round trips.
        parsed_bbox = None if bbox is None else BoundingBox.from_dict(
            bbox.to_dict() if isinstance(bbox, BoundingBox) else bbox
        )
        # Share the Dataset Owner's cross-process lock with revision-changing
        # writes. Validate both the source snapshot and persisted review batch
        # before replacing a single proposal file; a stale reviewer writes nothing.
        with self.store._thread_lock, self.store._exclusive_file_lock():
            current = self.store._load_unlocked(verify_frame_files=True)
            if current.project_id != batch.project_id:
                raise TrackAssistedAnnotationError("TRACK_PROPOSAL_PROJECT_ID_MISMATCH")
            if current.revision != batch.project_revision or current.project_hash != batch.project_hash:
                raise TrackAssistedAnnotationError("TRACK_PROPOSAL_PROJECT_REVISION_CONFLICT")
            persisted = self.proposal_store.load(batch.batch_id)
            if persisted.batch_hash != batch.batch_hash:
                raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_REVISION_CONFLICT")
            items = tuple(
                replace(item, decision=decision, bbox=parsed_bbox or item.bbox)
                if item.proposal_id in ids else item for item in batch.proposals
            )
            if items == batch.proposals:
                return batch
            return self._save_batch(replace(batch, proposals=items, batch_hash=""))

    def accept_suggested(self) -> TrackProposalBatch:
        batch = self.active_batch
        if batch is None:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_NOT_ACTIVE")
        ids = tuple(item.proposal_id for item in batch.proposals
                    if item.recommendation == "suggested" and item.decision == "pending")
        return self.set_decisions(ids, "accepted") if ids else batch

    def discard_active_batch(self) -> str:
        batch = self.active_batch
        if batch is None:
            return ""
        batch_id = batch.batch_id
        self.proposal_store.delete(batch_id)
        self.active_batch = None
        return batch_id

    def accepted(self) -> tuple[TrackProposal, ...]:
        if self.active_batch is None:
            return ()
        return tuple(item for item in self.active_batch.proposals if item.decision == "accepted")

    def pending_review(self) -> tuple[TrackProposal, ...]:
        if self.active_batch is None:
            return ()
        return tuple(item for item in self.active_batch.proposals if item.recommendation == "needs_review" and item.decision == "pending")

    def commit_track(self) -> AnnotationProject:
        batch = self.active_batch
        if batch is None:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_BATCH_NOT_ACTIVE")
        batch.validate_hash()
        current = self.store.load(verify_frame_files=True)
        if current.project_id != batch.project_id:
            raise TrackAssistedAnnotationError("TRACK_PROPOSAL_PROJECT_ID_MISMATCH")
        if current.revision != batch.project_revision or current.project_hash != batch.project_hash:
            raise TrackAssistedAnnotationError(
                "TRACK_PROPOSAL_PROJECT_REVISION_CONFLICT",
                f"proposal_revision={batch.project_revision}; current_revision={current.revision}",
            )
        accepted = self.accepted()
        if not accepted:
            raise TrackAssistedAnnotationError("TRACKER_TRACK_NO_ACCEPTED_PROPOSALS")
        project = self.store.commit_tracker_track(
            keyframe_annotation_id=batch.keyframe_annotation_id,
            proposal_records=[
                {
                    "proposal_id": item.proposal_id,
                    "frame_id": item.frame_id,
                    "bbox": item.bbox.to_dict(),
                    "confidence": item.confidence,
                    "review_decision": item.decision,
                }
                for item in accepted
            ],
            track_id=batch.track_id,
            tracker_backend_id=batch.backend_id,
            proposal_batch_id=batch.batch_id,
            expected_revision=batch.project_revision,
        )
        self.project = project
        self.proposal_store.delete(batch.batch_id)
        self.active_batch = None
        return project


def track_assisted_annotation_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "tracker_proposal_only": True,
        "human_review_required_before_truth_promotion": True,
        "atomic_track_promotion": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_promotion_authority": False,
    }
