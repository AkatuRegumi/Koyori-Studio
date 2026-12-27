from __future__ import annotations

"""Layer 5B replay-review application model.

The workbench is a data-only editor over Layer 5A ``AnnotationProjectStore``.
It never owns RuntimePlan, Runner, input, capture-session, or model-promotion
authority.  Qt is intentionally kept out of this module so the editor truth can
be tested headlessly and reused by future UI surfaces.
"""

from dataclasses import dataclass
from enum import Enum
import hashlib
from pathlib import Path
import struct
import threading
import time
from typing import Any, Mapping

from .koyori_project_context import (
    ROLE_TRAINING_DATASET,
    require_project_context_role_path,
)
from .training_dataset_project import (
    AnnotationClass,
    AnnotationProject,
    AnnotationProjectStore,
    AnnotationRecord,
    BoundingBox,
    FrameRecord,
    HardSampleRecord,
    TrainingDatasetProjectError,
    YoloExportReceipt,
)

REPLAY_REVIEW_SCHEMA = "replay_review_session_v0_1"
REPLAY_REVIEW_CONTRACT = (
    "layer5a_annotation_project_backed_replay_frame_navigation_manual_bbox_crud_"
    "category_correction_hard_sample_review_yolo_export_data_only_no_runner_no_input_v0_1"
)


class TimelineState(str, Enum):
    EMPTY = "EMPTY"
    MANUAL = "MANUAL"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    TRACKER = "TRACKER"
    MODEL_PRELABEL = "MODEL_PRELABEL"
    HARD_SAMPLE = "HARD_SAMPLE"


@dataclass(frozen=True, slots=True)
class ReplayTimelineItem:
    index: int
    frame_id: str
    source_name: str
    annotation_count: int
    hard_sample_count: int
    state: TimelineState


@dataclass(frozen=True, slots=True)
class ReplayCaptureSequence:
    sequence_id: str
    ordinal: int
    frame_indices: tuple[int, ...]

    @property
    def frame_count(self) -> int:
        return len(self.frame_indices)


@dataclass(frozen=True, slots=True)
class ReplayFrameView:
    index: int
    frame: FrameRecord
    image_path: str
    classes: tuple[AnnotationClass, ...]
    annotations: tuple[AnnotationRecord, ...]
    hard_samples: tuple[HardSampleRecord, ...]
    project_revision: int
    schema: str = REPLAY_REVIEW_SCHEMA
    contract: str = REPLAY_REVIEW_CONTRACT


class _ReplayVideoTimeline:
    def __init__(self, session, images):
        self.session, self.images = session, images

    def __len__(self):
        return self.session.frame_count

    def __getitem__(self, index):
        if isinstance(index, slice): return tuple(self[i] for i in range(*index.indices(len(self))))
        if index < 0: index += len(self)
        if not 0 <= index < len(self): raise IndexError(index)
        if index < len(self.images): return self.images[index]
        frame = self.session._frame_at(index)
        return ReplayTimelineItem(index, frame.frame_id, frame.source_name, 0, 0, TimelineState.EMPTY)


def project_replay_context(project_manifest_path):
    """An explicit Replay role wins; a broken selection never falls back."""
    from .koyori_project_context import ROLE_REPLAY_DATASET
    from .koyori_project_workbench_context import load_koyori_project_workbench_context
    context=load_koyori_project_workbench_context(project_manifest_path,roles=(ROLE_REPLAY_DATASET,ROLE_TRAINING_DATASET))
    role=ROLE_REPLAY_DATASET if context.role(ROLE_REPLAY_DATASET).configured else ROLE_TRAINING_DATASET
    return context,role


def resolve_replay_dataset_from_koyori_project(
    project_manifest_path: str | Path,
) -> Path:
    """Resolve Replay Review's AnnotationProject from the shared PJF5 context."""

    context,role=project_replay_context(project_manifest_path)
    if role=='replay_dataset':
        from .koyori_project_video_resources import resolve_video_resource
        resource=resolve_video_resource(project_manifest_path,role)
        if resource.path is None:raise TrainingDatasetProjectError('REPLAY_REVIEW_SOURCE_UNRESOLVED',resource.reason)
        return resource.path
    return require_project_context_role_path(project_manifest_path,role)


GAMEPLAY_HARD_SAMPLE_HANDOFF_SCHEMA = "gameplay_live_canvas_hard_sample_handoff_v0_1"
GAMEPLAY_HARD_SAMPLE_HANDOFF_CONTRACT = (
    "explicit_human_frozen_authoritative_rgb_frame_to_existing_project_training_dataset_"
    "annotation_project_hard_sample_pending_review_no_second_dataset_no_capture_no_runner_"
    "no_input_no_model_promotion_no_ground_truth_annotation_inference_v0_1"
)
GAMEPLAY_HARD_SAMPLE_MAX_FRAME_BYTES = 256 * 1024 * 1024


def _encode_rgb24_bmp(
    frame_buffer: bytes | bytearray | memoryview,
    *,
    width: int,
    height: int,
    stride: int,
    pixel_format: str,
) -> bytes:
    """Encode one already-detached RGB frame as a bounded BMP payload.

    This is an explicit dataset commit path, not a live transport. The caller
    provides the frozen authoritative consumer buffer; no capture/readback occurs.
    """

    if pixel_format != "RGB":
        raise TrainingDatasetProjectError(
            "GAMEPLAY_HARD_SAMPLE_PIXEL_FORMAT_UNSUPPORTED",
            str(pixel_format),
        )
    if (
        isinstance(width, bool)
        or isinstance(height, bool)
        or isinstance(stride, bool)
        or not isinstance(width, int)
        or not isinstance(height, int)
        or not isinstance(stride, int)
        or width <= 0
        or height <= 0
        or stride < width * 3
    ):
        raise TrainingDatasetProjectError("GAMEPLAY_HARD_SAMPLE_FRAME_GEOMETRY_INVALID")
    required = stride * height
    if required > GAMEPLAY_HARD_SAMPLE_MAX_FRAME_BYTES:
        raise TrainingDatasetProjectError(
            "GAMEPLAY_HARD_SAMPLE_FRAME_TOO_LARGE",
            str(required),
        )
    view = memoryview(frame_buffer)
    if len(view) < required:
        raise TrainingDatasetProjectError(
            "GAMEPLAY_HARD_SAMPLE_FRAME_BUFFER_SHORT",
            f"required={required}; actual={len(view)}",
        )

    row_bytes = width * 3
    bmp_row_bytes = (row_bytes + 3) & ~3
    pixel_bytes = bmp_row_bytes * height
    file_size = 14 + 40 + pixel_bytes
    payload = bytearray(file_size)
    struct.pack_into("<2sIHHI", payload, 0, b"BM", file_size, 0, 0, 54)
    struct.pack_into(
        "<IiiHHIIiiII",
        payload,
        14,
        40,
        width,
        height,
        1,
        24,
        0,
        pixel_bytes,
        0,
        0,
        0,
        0,
    )
    offset = 54
    for output_row, source_y in enumerate(range(height - 1, -1, -1)):
        source_offset = source_y * stride
        target_offset = offset + output_row * bmp_row_bytes
        source_row = view[source_offset : source_offset + row_bytes]
        for x in range(width):
            src = x * 3
            dst = target_offset + src
            payload[dst] = source_row[src + 2]
            payload[dst + 1] = source_row[src + 1]
            payload[dst + 2] = source_row[src]
    return bytes(payload)


def commit_detached_rgb_hard_sample(
    project_root: str | Path,
    *,
    frame_buffer: bytes | bytearray | memoryview,
    frame_width: int,
    frame_height: int,
    frame_stride: int,
    pixel_format: str,
    reason: str,
    visual_provenance: Mapping[str, Any],
    selected_detection: Mapping[str, Any],
) -> dict[str, Any]:
    """Commit one frozen Gameplay frame to the existing AnnotationProject truth."""

    reason_text = str(reason or "").strip()
    if not reason_text:
        raise TrainingDatasetProjectError("GAMEPLAY_HARD_SAMPLE_REASON_REQUIRED")
    provenance = dict(visual_provenance or {})
    detection = dict(selected_detection or {})
    evidence_id = str(detection.get("evidence_id", "") or "").strip()
    model_ids = [
        str(item or "").strip()
        for item in list(detection.get("model_resource_ids", []) or [])
        if str(item or "").strip()
    ]
    model_resource_id = model_ids[0] if model_ids else ""

    encoded = _encode_rgb24_bmp(
        frame_buffer,
        width=frame_width,
        height=frame_height,
        stride=frame_stride,
        pixel_format=pixel_format,
    )
    store = AnnotationProjectStore(project_root)
    before = store.load(verify_frame_files=False)
    imported = store.import_detached_frame(
        encoded,
        suffix=".bmp",
        source_kind="gameplay_live_canvas_hard_sample",
        source_name=str(provenance.get("frame_id", "") or "gameplay_live_canvas"),
        extras={
            "gameplay_hard_sample_handoff": {
                "schema": GAMEPLAY_HARD_SAMPLE_HANDOFF_SCHEMA,
                "visual_provenance": provenance,
            }
        },
        expected_revision=before.revision,
    )
    hard_sample_identity = (
        f"{imported.frame.frame_id}\0{reason_text}\0{evidence_id}\0{model_resource_id}\0"
        f"{provenance.get('frame_id', '')}\0{provenance.get('authority_epoch', '')}\0"
        f"{provenance.get('publication_sequence', '')}"
    )
    hard_sample_id = (
        "hard_sample.gameplay."
        + hashlib.sha256(hard_sample_identity.encode("utf-8")).hexdigest()[:32]
    )
    record = store.add_hard_sample(
        frame_id=imported.frame.frame_id,
        reason=reason_text,
        review_status="pending",
        model_resource_id=model_resource_id,
        failure_reason=reason_text,
        hard_sample_id=hard_sample_id,
        metadata={
            "schema": GAMEPLAY_HARD_SAMPLE_HANDOFF_SCHEMA,
            "contract": GAMEPLAY_HARD_SAMPLE_HANDOFF_CONTRACT,
            "visual_provenance": provenance,
            "selected_detection": detection,
            "raw_pixels_in_metadata": False,
            "ground_truth_annotation_authored": False,
            "review_required": True,
        },
        expected_revision=imported.project.revision,
    )
    after = store.load(verify_frame_files=False)
    return {
        "schema": GAMEPLAY_HARD_SAMPLE_HANDOFF_SCHEMA,
        "contract": GAMEPLAY_HARD_SAMPLE_HANDOFF_CONTRACT,
        "ok": True,
        "annotation_project_root": store.root.as_posix(),
        "project_id": after.project_id,
        "project_revision": after.revision,
        "frame_id": imported.frame.frame_id,
        "frame_imported": bool(imported.imported),
        "hard_sample_id": record.hard_sample_id,
        "review_status": record.review_status,
        "reason": record.reason,
        "model_resource_id": record.model_resource_id,
        "ground_truth_annotation_authored": False,
        "raw_pixels_in_metadata": False,
        "replay_review_truth": True,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "model_promotion_authority": False,
        "second_dataset_truth": False,
    }


class ReplayReviewSession:
    """Stateful editor cursor over one durable AnnotationProject.

    The cursor is process-local presentation state. All durable edits are CAS
    commits through ``AnnotationProjectStore`` and then reloaded from disk.
    """

    def __init__(self, project_root: str | Path, *, cache_budget_bytes=128 * 1024 * 1024,
            health_provider=None, read_only=False) -> None:
        self.store = AnnotationProjectStore(project_root,read_only=read_only)
        self._project = self.store.load(verify_frame_files=False)
        from automation_studio.gameplay_video import media_path, video_assets
        self._assets = video_assets(self._project)
        # Missing registered recording files still lead to the repair surface.
        # Content is verified by the frame reader or an explicit integrity check.
        recording_paths = [
            media_path(self.store.root, asset[key])
            for asset in self._assets for key in ("media_path", "index_path")
        ]
        recording_paths.extend(
            self.store.root / frame.relative_path
            for frame in self._project.frames if frame.extras.get("capture_sequence")
        )
        for path in recording_paths:
            if not path.is_file():
                raise TrainingDatasetProjectError("REPLAY_RECORDING_FILE_MISSING", str(path))
        self.deletion_cleanup_pending = (() if read_only else
            self.store.recover_recording_deletions(expected_project_id=self._project.project_id))
        self._video_decoder = None
        self._video_asset = None
        self._decode_lock = threading.RLock()
        self._cache_budget = cache_budget_bytes
        self._health_provider = health_provider
        self._health_checked_at = -float("inf")
        self._prefetch_allowed = False
        self._health_reason = "OFFLINE_CONSERVATIVE_BUDGET"
        self._decode_retired = threading.Event()
        self._sequences_cache = None
        self._current_index = 0
        if not self.frame_count:
            self._current_index = -1

    @property
    def project(self) -> AnnotationProject:
        return self._project

    @property
    def current_index(self) -> int:
        return self._current_index

    @property
    def frame_count(self) -> int:
        from automation_studio.gameplay_video import video_assets
        return len(self._project.frames) + sum(a["frame_count"] for a in self._assets)

    def close(self) -> None:
        with self._decode_lock:
            if self._video_decoder is not None:
                self._video_decoder.close()
            self._video_decoder = self._video_asset = None

    def retire_reads(self):
        self._decode_retired.set()

    def configure_video_cache(self, byte_budget):
        if type(byte_budget) is not int or not 0 <= byte_budget <= 256 * 1024 * 1024:
            raise TrainingDatasetProjectError("VIDEO_CACHE_BUDGET_INVALID")
        self._cache_budget = byte_budget
        self._health_checked_at = -float("inf")

    def _apply_replay_health_budget(self):
        if time.monotonic() - self._health_checked_at < 2: return
        self._health_checked_at = time.monotonic()
        facts = {}
        try:
            if self._health_provider:
                snapshot = self._health_provider()
                row = snapshot.get("capabilities", {}).get("device_health", {})
                if row.get("source") == "DeviceHealthBodyService" and row.get("currently_valid") is True:
                    facts = row.get("facts", {})
        except Exception: pass
        state = facts.get("state", "UNKNOWN") if facts.get("fresh") is True else "UNKNOWN"
        # Offline viewing grants no new workload authority. Unknown telemetry
        # disables speculation; hot/critical states stop costly cache misses.
        self._prefetch_allowed = state == "HEALTHY"
        self._health_reason = state
        budget = self._cache_budget if state == "HEALTHY" or self._health_provider is None else min(self._cache_budget, 32 * 1024 * 1024)
        if state in {"HOT", "CRITICAL", "COOLDOWN"}: budget = 0
        self._video_decoder.set_cache_budget(budget)
        codec = self._video_decoder._stream.codec_context
        if not codec.is_open: codec.thread_count = 2 if state == "HEALTHY" else 1

    def _video_address(self, frame_id):
        from automation_studio.gameplay_video import video_assets, VideoFrames
        for asset in self._assets:
            if frame_id.startswith(asset["sequence_id"] + ".frame."):
                return asset, VideoFrames(asset).frame_position(frame_id)
        raise TrainingDatasetProjectError("REPLAY_REVIEW_VIDEO_FRAME_NOT_FOUND")

    def cached_video_frame(self, frame_id):
        if self._decode_retired.is_set() or self._video_decoder is None: return None
        if time.monotonic() - self._health_checked_at >= 2: return None
        asset, index = self._video_address(frame_id)
        if self._video_asset != asset: return None
        return self._video_decoder.cached(index)

    def video_frame_for_id(self, frame_id, *, expected_project_hash, cancelled=None):
        """Bounded shared RGB reader for UI, prefetch and teaching. No cursor move."""
        from automation_studio.gameplay_video import VideoDecoder, VideoReadCancelled
        with self._decode_lock:
            if self._decode_retired.is_set() or cancelled and cancelled(): raise VideoReadCancelled()
            if self._project.project_hash != expected_project_hash:
                raise TrainingDatasetProjectError("REPLAY_REVIEW_PROJECT_CHANGED")
            asset, index = self._video_address(frame_id)
            if self._video_asset != asset:
                self.close()
                self._video_decoder = VideoDecoder(self.store.root, asset, cache_budget_bytes=self._cache_budget)
                self._video_asset = asset
                self._health_checked_at = -float("inf")
            self._apply_replay_health_budget()
            if self._health_reason in {"HOT", "CRITICAL", "COOLDOWN"}:
                raise TrainingDatasetProjectError("REPLAY_DEVICE_HEALTH_DEGRADED", self._health_reason)
            result = self._video_decoder.decode_rgb(index, cancelled=lambda: self._decode_retired.is_set()
                or bool(cancelled and cancelled()))
            if self._project.project_hash != expected_project_hash:
                raise TrainingDatasetProjectError("REPLAY_REVIEW_PROJECT_CHANGED")
            return result

    def replay_decode_stats(self):
        if self._video_decoder is None: return {"bytes": 0, "entries": 0}
        return dict(self._video_decoder.stats(), health=self._health_reason, prefetch_allowed=self._prefetch_allowed)

    def _frame_at(self, index: int) -> FrameRecord:
        from automation_studio.gameplay_video import video_assets, VideoFrames
        if index < len(self._project.frames):
            return self._project.frames[index]
        offset = len(self._project.frames)
        for asset in self._assets:
            if index < offset + asset["frame_count"]:
                return VideoFrames(asset)[index - offset]
            offset += asset["frame_count"]
        raise TrainingDatasetProjectError("REPLAY_REVIEW_INDEX_OUT_OF_RANGE")

    def reload(self, *, preserve_frame_id: str = "", verify_frame_files: bool = False) -> AnnotationProject:
        current_id = preserve_frame_id or self.current_frame_id
        project = self.store.load(verify_frame_files=verify_frame_files)
        self.deletion_cleanup_pending = (() if self.store.read_only else
            self.store.recover_recording_deletions(expected_project_id=project.project_id))
        with self._decode_lock:
            from automation_studio.gameplay_video import video_assets
            if self._video_asset is not None and self._video_asset not in video_assets(project): self.close()
            self._project = project
            self._assets = video_assets(project)
            self._sequences_cache = None
        if not self.frame_count:
            self._current_index = -1
        elif current_id:
            try: self.seek_frame(current_id)
            except TrainingDatasetProjectError:
                self._current_index = min(max(self._current_index, 0), self.frame_count - 1)
        else:
            self._current_index = min(max(self._current_index, 0), self.frame_count - 1)
        return self._project

    @property
    def current_frame_id(self) -> str:
        if self._current_index < 0 or self._current_index >= self.frame_count:
            return ""
        return self._frame_at(self._current_index).frame_id

    def _require_frame(self) -> FrameRecord:
        if self._current_index < 0 or self._current_index >= self.frame_count:
            raise TrainingDatasetProjectError("REPLAY_REVIEW_FRAME_UNAVAILABLE")
        return self._frame_at(self._current_index)

    def seek_index(self, index: int) -> ReplayFrameView:
        if isinstance(index, bool) or not isinstance(index, int):
            raise TrainingDatasetProjectError("REPLAY_REVIEW_INDEX_INVALID")
        if index < 0 or index >= self.frame_count:
            raise TrainingDatasetProjectError("REPLAY_REVIEW_INDEX_OUT_OF_RANGE", str(index))
        self._current_index = index
        return self.current_view()

    def seek_frame(self, frame_id: str) -> ReplayFrameView:
        target = str(frame_id or "").strip()
        index = next((i for i, item in enumerate(self._project.frames) if item.frame_id == target), None)
        if index is None:
            from automation_studio.gameplay_video import video_assets
            offset = len(self._project.frames)
            for asset in self._assets:
                prefix = asset["sequence_id"] + ".frame."
                suffix = target.removeprefix(prefix)
                if target.startswith(prefix) and suffix.isdigit() and str(int(suffix)) == suffix and int(suffix) < asset["frame_count"]:
                    index = offset + int(suffix)
                    break
                offset += asset["frame_count"]
        if index is None:
            raise TrainingDatasetProjectError("REPLAY_REVIEW_FRAME_NOT_FOUND", target)
        return self.seek_index(index)

    def next_frame(self) -> ReplayFrameView:
        return self.seek_index(min(self._current_index + 1, self.frame_count - 1))

    def previous_frame(self) -> ReplayFrameView:
        return self.seek_index(max(self._current_index - 1, 0))

    def current_view(self) -> ReplayFrameView:
        frame = self._require_frame()
        annotations = tuple(item for item in self._project.annotations if item.frame_id == frame.frame_id)
        hard_samples = tuple(item for item in self._project.hard_samples if item.frame_id == frame.frame_id)
        return ReplayFrameView(
            index=self._current_index,
            frame=frame,
            image_path=str((self.store.root / frame.relative_path).resolve(strict=False)),
            classes=self._project.classes,
            annotations=annotations,
            hard_samples=hard_samples,
            project_revision=self._project.revision,
        )

    def current_image_bytes(self) -> bytes:
        """Verified saved pixels from the existing Dataset owner, not SceneState."""
        frame = self._require_frame()
        if frame.source_kind == "recorded_video":
            result = self.video_frame_for_id(frame.frame_id, expected_project_hash=self._project.project_hash)
            return _encode_rgb24_bmp(result.rgb, width=result.width, height=result.height,
                stride=result.width * 3, pixel_format="RGB")
        return self.store.read_frame_bytes(
            self._require_frame().frame_id,
            expected_project_hash=self._project.project_hash,
        )

    def capture_sequences(self) -> tuple[ReplayCaptureSequence, ...]:
        """Group explicit capture recordings without splitting dataset truth.

        AnnotationProject remains the one durable dataset.  Sequence provenance
        only gives replay/annotation UX a safe per-recording timeline view.
        """

        if self._sequences_cache is not None: return self._sequences_cache
        order: list[str] = []
        grouped: dict[str, list[int]] = {}
        for index, frame in enumerate(self._project.frames):
            payload = frame.extras.get("capture_sequence", {})
            if not isinstance(payload, Mapping):
                continue
            sequence_id = str(payload.get("sequence_id", "") or "").strip()
            if not sequence_id:
                continue
            if sequence_id not in grouped:
                order.append(sequence_id)
                grouped[sequence_id] = []
            grouped[sequence_id].append(index)
        image_sequences = tuple(
            ReplayCaptureSequence(
                sequence_id=sequence_id,
                ordinal=ordinal,
                frame_indices=tuple(grouped[sequence_id]),
            )
            for ordinal, sequence_id in enumerate(order, start=1)
        )
        from automation_studio.gameplay_video import video_assets
        result = list(image_sequences)
        offset = len(self._project.frames)
        for asset in self._assets:
            result.append(ReplayCaptureSequence(asset["sequence_id"], len(result) + 1,
                range(offset, offset + asset["frame_count"])))
            offset += asset["frame_count"]
        self._sequences_cache = tuple(result)
        return self._sequences_cache

    def current_video_time_us(self) -> int | None:
        frame = self._require_frame()
        if frame.source_kind != "recorded_video" or self._video_decoder is None:
            return None
        return self._video_decoder.rows[frame.extras["video_position"]["frame_index"]][0]

    def video_pts_for_frame(self, frame_id: str) -> int | None:
        if self._video_decoder is None or self._video_asset is None: return None
        from automation_studio.gameplay_video import VideoFrames
        try: index = VideoFrames(self._video_asset).frame_position(frame_id)
        except TrainingDatasetProjectError: return None
        return self._video_decoder.rows[index][0]

    def save_gameplay_teaching(self, record: Any, *, expected_revision: int,
            expected_project_hash: str, expected_record_revision: int | None = None) -> AnnotationProject:
        project = self.store.save_gameplay_teaching(record, expected_revision=expected_revision,
            expected_project_hash=expected_project_hash, expected_record_revision=expected_record_revision)
        self.reload()
        return project

    def inspect_recording_sequence_deletion(self, sequence_id: str):
        return self.store.inspect_recording_sequence_deletion(sequence_id,
            expected_project_id=self.project.project_id, expected_revision=self.project.revision,
            expected_project_hash=self.project.project_hash)

    def delete_recording_sequence(self, preview):
        # Release our decoder before Windows file cleanup. Other readers may
        # still hold handles; the Store reports committed/pending separately.
        with self._decode_lock:
            self.close()
            result = self.store.delete_recording_sequence(preview)
            # Consume the Store's committed receipt first. A later reload may
            # fail on unrelated missing evidence; that cannot undo deletion.
            from automation_studio.gameplay_video import video_assets
            self._project = result.project
            self._assets = video_assets(result.project)
            self._sequences_cache = None
            self._current_index = 0 if self.frame_count else -1
            self.deletion_cleanup_pending = result.pending_files
            return result

    def delete_gameplay_teaching(self, record_id: str, *, expected_revision: int,
            expected_project_hash: str, expected_record_revision: int) -> AnnotationProject:
        project = self.store.delete_gameplay_teaching(record_id, expected_revision=expected_revision,
            expected_project_hash=expected_project_hash, expected_record_revision=expected_record_revision)
        self.reload()
        return project

    def timeline(self) -> tuple[ReplayTimelineItem, ...]:
        annotations_by_frame: dict[str, list[AnnotationRecord]] = {}
        samples_by_frame: dict[str, list[HardSampleRecord]] = {}
        for item in self._project.annotations:
            annotations_by_frame.setdefault(item.frame_id, []).append(item)
        for item in self._project.hard_samples:
            samples_by_frame.setdefault(item.frame_id, []).append(item)
        result: list[ReplayTimelineItem] = []
        for index, frame in enumerate(self._project.frames):
            annotations = annotations_by_frame.get(frame.frame_id, [])
            samples = samples_by_frame.get(frame.frame_id, [])
            state = TimelineState.EMPTY
            if annotations:
                state = TimelineState.MANUAL
            if any(item.source == "model_prelabeled" for item in annotations):
                state = TimelineState.MODEL_PRELABEL
            if any(item.source == "tracker_propagated" for item in annotations):
                state = TimelineState.TRACKER
            if any(item.review_status in {"needs_review", "rejected"} for item in annotations):
                state = TimelineState.NEEDS_REVIEW
            if any(item.review_status == "pending" for item in samples):
                state = TimelineState.HARD_SAMPLE
            result.append(
                ReplayTimelineItem(
                    index=index,
                    frame_id=frame.frame_id,
                    source_name=frame.source_name,
                    annotation_count=len(annotations),
                    hard_sample_count=len(samples),
                    state=state,
                )
            )
        images = tuple(result)
        return _ReplayVideoTimeline(self, images) if self.frame_count > len(images) else images

    def add_bbox(
        self,
        *,
        class_id: int,
        bbox: BoundingBox | Mapping[str, Any],
        review_status: str = "confirmed",
    ) -> AnnotationRecord:
        frame = self._require_frame()
        record = self.store.add_annotation(
            frame_id=frame.frame_id,
            class_id=class_id,
            bbox=bbox,
            source="manual_keyframe",
            review_status=review_status,
            expected_revision=self._project.revision,
        )
        self.reload(preserve_frame_id=frame.frame_id)
        return record

    def correct_annotation(
        self,
        annotation_id: str,
        *,
        class_id: int | None = None,
        bbox: BoundingBox | Mapping[str, Any] | None = None,
        review_status: str = "confirmed",
    ) -> AnnotationRecord:
        frame_id = self.current_frame_id
        record = self.store.update_annotation(
            annotation_id,
            class_id=class_id,
            bbox=bbox,
            source="review_corrected",
            review_status=review_status,
            expected_revision=self._project.revision,
        )
        self.reload(preserve_frame_id=frame_id)
        return record

    def delete_annotation(self, annotation_id: str, *, detach_references: bool = True) -> AnnotationProject:
        frame_id = self.current_frame_id
        project = self.store.delete_annotation(
            annotation_id,
            detach_references=detach_references,
            expected_revision=self._project.revision,
        )
        self._project = project
        self.reload(preserve_frame_id=frame_id)
        return self._project

    def mark_hard_sample(
        self,
        *,
        reason: str = "manual_review",
        annotation_ids: tuple[str, ...] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> HardSampleRecord:
        frame = self._require_frame()
        record = self.store.add_hard_sample(
            frame_id=frame.frame_id,
            reason=reason,
            annotation_ids=annotation_ids,
            review_status="pending",
            metadata=metadata,
            expected_revision=self._project.revision,
        )
        self.reload(preserve_frame_id=frame.frame_id)
        return record

    def set_hard_sample_status(self, hard_sample_id: str, review_status: str) -> HardSampleRecord:
        frame_id = self.current_frame_id
        record = self.store.update_hard_sample(
            hard_sample_id,
            review_status=review_status,
            expected_revision=self._project.revision,
        )
        self.reload(preserve_frame_id=frame_id)
        return record

    def delete_hard_sample(self, hard_sample_id: str) -> AnnotationProject:
        frame_id = self.current_frame_id
        project = self.store.delete_hard_sample(hard_sample_id, expected_revision=self._project.revision)
        self._project = project
        self.reload(preserve_frame_id=frame_id)
        return self._project

    def hard_sample_queue(self, *, pending_only: bool = False) -> tuple[HardSampleRecord, ...]:
        values = self._project.hard_samples
        if pending_only:
            values = tuple(item for item in values if item.review_status == "pending")
        return tuple(values)

    def export_yolo_detect(self, output_dir: str | Path) -> YoloExportReceipt:
        return self.store.export_yolo_detect(output_dir)


def replay_review_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_promotion_authority": False,
    }
