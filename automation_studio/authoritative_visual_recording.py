from __future__ import annotations

"""Bounded detached recording consumer of the existing Resident Live plane.

No capture, subscription, observation, input or execution ports live here.
One file worker drains copied Live frames into the existing training sequence
format and AnnotationProjectStore transaction. ReplayReviewSession reads it.
"""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import queue
import tempfile
import threading
import time
from typing import Any, Mapping
import uuid

from automation_studio.authoritative_visual_live_client import LiveCanvasFrame, window_target_visual_identity
from automation_studio.live_capture_label_mode import (
    DEFAULT_MAX_SEQUENCE_FRAMES, MAX_SEQUENCE_FRAMES,
    LivePreviewFrame, SavedLiveSequence, stage_detached_sequence_frame,
)
from automation_studio.training_dataset_project import AnnotationProjectStore


class AuthoritativeVisualRecordingError(RuntimeError):
    pass


@dataclass(frozen=True)
class RecordingLocation:
    """Disposable selection of the existing Store's identity, not a new authority."""
    root: Path
    kind: str
    project_hash: str = ""
    project_id: str = ""
    revision: int | None = None
    display_name: str = ""


def inspect_recording_location(root: str | Path) -> RecordingLocation:
    store = AnnotationProjectStore(root)
    if store.root.exists() and not store.root.is_dir():
        raise AuthoritativeVisualRecordingError("RECORDING_LOCATION_NOT_DIRECTORY")
    if store.path.exists():
        # Confirm manifest identity now; the file worker revalidates full pixel
        # integrity and this exact hash before recording. Never repair a bad
        # manifest or reinterpret it as an ordinary folder.
        project = store.load(verify_frame_files=False)
        return RecordingLocation(store.root, "EXISTING", project.project_hash,
            project.project_id, project.revision, project.display_name)
    if store.root.exists() and any(p != store._lock_path for p in store.root.iterdir()):
        return RecordingLocation(store.root, "NONEMPTY")
    return RecordingLocation(store.root, "NEW")


def recording_subdirectory(parent: str | Path) -> Path:
    """Propose an unused child; selection/confirmation never creates it."""
    parent = Path(parent).expanduser().resolve(strict=True)
    while True:
        child = parent / ("recording_" + datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:12])
        if not child.exists():
            return child


def _source_identity(frame: LiveCanvasFrame) -> tuple[Any, ...]:
    projection = dict(frame.projection or {})
    descriptor = dict(projection.get("frame") or {})
    return (frame.authority_epoch, projection.get("owner_kind"), projection.get("owner_id"),
        projection.get("source_session_id"), descriptor.get("backend_id"),
        descriptor.get("backend_generation"), descriptor.get("source_generation"),
        descriptor.get("device_generation"), descriptor.get("materialization_id"),
        descriptor.get("coordinate_space"), tuple(descriptor.get("capture_region") or ()),
        frame.width, frame.height, frame.pixel_format)


def _validate_frame(frame: LiveCanvasFrame, target: Mapping[str, Any], max_age_ms: float) -> float:
    identity = window_target_visual_identity(target)
    descriptor = dict(dict(frame.projection or {}).get("frame") or {})
    metadata = dict(descriptor.get("metadata") or {})
    if (identity[0] != "BOUND_RESOLVED" or not identity[1] or not identity[4] or identity[5] <= 0
            or metadata.get("product_window_target_profile_id") != identity[1]
            or metadata.get("product_window_target_lease_id") != identity[4]
            or int(metadata.get("product_binding_generation", 0)) != identity[2]
            or int(metadata.get("product_window_generation", 0)) != identity[3]):
        raise AuthoritativeVisualRecordingError("RECORDING_TARGET_CHANGED")
    captured = float(descriptor.get("captured_at_monotonic", 0))
    age = (time.monotonic() - captured) * 1000
    if not math.isfinite(age) or age < 0 or age > max_age_ms:
        raise AuthoritativeVisualRecordingError("RECORDING_STALE_FRAME")
    if (not frame.updated or frame.buffer is None or frame.pixel_format != "RGB"
            or frame.width <= 0 or frame.height <= 0 or frame.stride != frame.width * 3
            or frame.payload_byte_size != frame.width * frame.height * 3
            or len(frame.buffer) < frame.payload_byte_size
            or frame.authority_epoch <= 0 or frame.publication_sequence <= 0 or not frame.frame_id
            or descriptor.get("frame_id") != frame.frame_id
            or int(dict(frame.projection or {}).get("authority_epoch", 0)) != frame.authority_epoch
            or int(dict(frame.projection or {}).get("publication_sequence", 0)) != frame.publication_sequence):
        raise AuthoritativeVisualRecordingError("RECORDING_FRAME_INVALID")
    return captured


class AuthoritativeVisualRecording:
    """Disposable file job, fenced by one explicit target/source and save intent.

    Qt submits an immutable RGB copy with put_nowait; the worker performs all
    encoding, fsync, dataset validation and import. Queue pressure drops samples,
    never invents a video clock. Limits pause sampling pending explicit Save.
    """

    def __init__(self, dataset_root: str | Path, *, target: Mapping[str, Any],
                 anchor: LiveCanvasFrame, max_frames: int = DEFAULT_MAX_SEQUENCE_FRAMES,
                 max_bytes: int = 256 * 1024 * 1024, max_frame_bytes: int = 16 * 1024 * 1024,
                 max_duration_s: float = 120, queue_frames: int = 2,
                 location: RecordingLocation | None = None) -> None:
        _validate_frame(anchor, target, 2000)
        if (type(max_frames) is not int or not 1 <= max_frames <= MAX_SEQUENCE_FRAMES
                or type(queue_frames) is not int or not 1 <= queue_frames <= 4
                or type(max_bytes) is not int or not 1 <= max_bytes <= 512 * 1024 * 1024
                or type(max_frame_bytes) is not int or not 1 <= max_frame_bytes <= 32 * 1024 * 1024
                or not 0 < max_duration_s <= 300):
            raise AuthoritativeVisualRecordingError("RECORDING_BUDGET_INVALID")
        self.store = AnnotationProjectStore(dataset_root)
        self._location = location
        if location is not None and location.root != self.store.root:
            raise AuthoritativeVisualRecordingError("RECORDING_LOCATION_CHANGED")
        self.sequence_id = f"capture_sequence.{uuid.uuid4().hex}"
        self.target_identity = window_target_visual_identity(target)
        self.source_identity = _source_identity(anchor)
        self.max_frames, self.max_bytes, self.max_frame_bytes = max_frames, max_bytes, max_frame_bytes
        self.max_duration_s = max_duration_s
        self.started_at = time.monotonic()
        self._last_sequence = anchor.publication_sequence
        self._last_frame_id = anchor.frame_id
        self._last_captured = float(dict(anchor.projection or {})["frame"]["captured_at_monotonic"])
        self._seen_ids = {anchor.frame_id}
        self._queue: queue.Queue = queue.Queue(maxsize=queue_frames)
        self._lock = threading.RLock()
        self._abort = threading.Event()
        self._save = threading.Event()
        self._done = threading.Event()
        self._state = "RECORDING"
        self._reason = ""
        self._accepted = self._written = self._bytes = self._dropped = 0
        self._saved: SavedLiveSequence | None = None
        self._worker = threading.Thread(target=self._write, name="resident-detached-frame-writer", daemon=False)
        self._worker.start()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"state": self._state, "reason": self._reason, "accepted_frames": self._accepted,
                "written_frames": self._written, "dropped_frames": self._dropped,
                "staged_bytes_budget": self._bytes, "queue_depth": self._queue.qsize(),
                "sequence_id": self.sequence_id, "dataset_root": str(self.store.root),
                "elapsed_s": time.monotonic() - self.started_at, "done": self._done.is_set(),
                "saved": self._saved, "max_frames": self.max_frames,
                "location": self._location,
                "max_bytes": self.max_bytes, "max_duration_s": self.max_duration_s}

    def validate_target(self, target: Mapping[str, Any]) -> bool:
        if window_target_visual_identity(target) != self.target_identity:
            self.abort("RECORDING_TARGET_CHANGED")
            return False
        return True

    def offer(self, frame: LiveCanvasFrame, *, target: Mapping[str, Any]) -> bool:
        if not self.validate_target(target):
            return False
        with self._lock:
            if self._state not in {"RECORDING", "LIMIT_REACHED", "SAVING"}:
                return False
            if not frame.updated:
                if frame.reason != "LIVE_CANVAS_UNCHANGED":
                    self.abort(frame.reason)
                return False
            try:
                captured = _validate_frame(frame, target, 2000)
                if _source_identity(frame) != self.source_identity:
                    raise AuthoritativeVisualRecordingError("RECORDING_SOURCE_CHANGED")
                if self._state in {"LIMIT_REACHED", "SAVING"}:
                    return False
                if frame.publication_sequence == self._last_sequence and frame.frame_id == self._last_frame_id:
                    return False
                if (frame.publication_sequence <= self._last_sequence or frame.frame_id in self._seen_ids
                        or captured < self._last_captured):
                    raise AuthoritativeVisualRecordingError("RECORDING_FRAME_ORDER_INVALID")
                self._last_sequence, self._last_frame_id, self._last_captured = (
                    frame.publication_sequence, frame.frame_id, captured)
                # Already-rendered/pre-start evidence is not a newly recorded sample.
                if captured < self.started_at:
                    return False
                if len(self._seen_ids) >= MAX_SEQUENCE_FRAMES * 16:
                    self._state, self._reason = "LIMIT_REACHED", "观察序列预算已满；请停止并保存"
                    return False
                self._seen_ids.add(frame.frame_id)
                size = 54 + ((frame.width * 3 + 3) & ~3) * frame.height
                if frame.payload_byte_size > self.max_frame_bytes:
                    raise AuthoritativeVisualRecordingError("RECORDING_FRAME_TOO_LARGE")
                if (self._accepted >= self.max_frames or self._bytes + size > self.max_bytes
                        or time.monotonic() - self.started_at >= self.max_duration_s):
                    self._state, self._reason = "LIMIT_REACHED", "录制预算已满；请停止并保存"
                    return False
                if self._queue.full():
                    self._dropped += 1
                    return False
                # Detach before the Live client's single buffer is overwritten.
                self._queue.put_nowait((bytes(memoryview(frame.buffer)[:frame.payload_byte_size]),
                    frame.width, frame.height, deepcopy(dict(frame.projection or {})), captured,
                    datetime.now(timezone.utc).isoformat()))
                self._accepted += 1
                self._bytes += size
                if self._accepted >= self.max_frames:
                    self._state, self._reason = "LIMIT_REACHED", "录制帧数已满；请停止并保存"
                return True
            except Exception as exc:
                self.abort(str(exc))
                return False

    def stop_and_save(self, *, target: Mapping[str, Any]) -> None:
        if not self.validate_target(target):
            return
        with self._lock:
            if self._state not in {"RECORDING", "LIMIT_REACHED"}:
                return
            if not self._accepted:
                self.abort("RECORDING_EMPTY")
                return
            self._state = "SAVING"
            self._save.set()

    def abort(self, reason: str = "RECORDING_ABORTED") -> None:
        with self._lock:
            if self._done.is_set() or self._state in {"COMMITTING", "SAVED", "ABORTED", "FAILED"}:
                # AnnotationProject's atomic transaction is the save boundary.
                # An already-entered explicit save is never called cancelled.
                return
            self._state, self._reason = "ABORTING", str(reason)
            self._abort.set()

    def _write(self) -> None:
        try:
            location = self._location or inspect_recording_location(self.store.root)
            if location.kind == "NONEMPTY":
                raise AuthoritativeVisualRecordingError("RECORDING_NEW_LOCATION_NOT_EMPTY")
            if location.kind == "EXISTING":
                project = self.store.load(verify_frame_files=True)
                if project.project_hash != location.project_hash or project.project_id != location.project_id:
                    raise AuthoritativeVisualRecordingError("RECORDING_DATASET_CHANGED")
            elif location.kind == "NEW":
                if inspect_recording_location(self.store.root).kind != "NEW":
                    raise AuthoritativeVisualRecordingError("RECORDING_LOCATION_CHANGED")
            else:
                raise AuthoritativeVisualRecordingError("RECORDING_LOCATION_INVALID")
            with self._lock:
                self._location = location
            # System-configured scratch space: no Dataset or file is created at
            # the chosen destination before explicit Save. The same bounded BMP
            # sequence contract is used, without a new persistent store.
            with tempfile.TemporaryDirectory(prefix=self.sequence_id + ".") as staging:
                specs = []
                while not self._abort.is_set():
                    try:
                        rgb, width, height, projection, captured, detached_at = self._queue.get(timeout=0.05)
                    except queue.Empty:
                        if self._save.is_set():
                            break
                        with self._lock:
                            if self._state == "RECORDING" and time.monotonic() - self.started_at >= self.max_duration_s:
                                self._state, self._reason = "LIMIT_REACHED", "录制时限已满；请停止并保存"
                        continue
                    frame = projection["frame"]
                    preview = LivePreviewFrame(capture_index=len(specs) + 1, frame_id=frame["frame_id"],
                        width=width, height=height, rgb=rgb, timestamp=f"monotonic:{captured:.9f}",
                        provider_id=frame["backend_id"], coordinate_space=frame["coordinate_space"],
                        region=tuple(frame["capture_region"]), source_generation=frame["source_generation"],
                        backend_generation=frame["backend_generation"], source_kind="resident_authoritative_visual")
                    evidence = {"authority_epoch": projection["authority_epoch"],
                        "publication_sequence": projection["publication_sequence"], "frame_id": frame["frame_id"],
                        "captured_at_monotonic": captured, "detached_at_utc": detached_at,
                        "source_session_id": projection.get("source_session_id", ""),
                        "materialization_id": frame.get("materialization_id", ""),
                        "device_generation": frame.get("device_generation", 0),
                        **dict(frame["metadata"]), "runtime_lease_persisted": False}
                    specs.append(stage_detached_sequence_frame(preview, stage_root=Path(staging),
                        sequence_id=self.sequence_id, sequence_index=len(specs), evidence=evidence))
                    with self._lock:
                        self._written = len(specs)
                    self._queue.task_done()
                with self._lock:
                    if self._abort.is_set():
                        self._state = "ABORTED"
                        return
                    if not specs:
                        raise AuthoritativeVisualRecordingError("RECORDING_EMPTY")
                    # Explicit Save is now committed to the existing atomic owner.
                    self._state = "COMMITTING"
                if location.kind == "EXISTING":
                    result = self.store.import_detached_frame_sequence(tuple(specs), expected_revision=project.revision,
                        expected_project_hash=project.project_hash)
                else:
                    result = self.store.import_detached_frame_sequence(tuple(specs), new_project={
                        "project_id": f"dataset.{uuid.uuid4().hex}",
                        "display_name": self.store.root.name or "Gameplay recording", "classes": []})
                with self._lock:
                    self._location = RecordingLocation(self.store.root, "EXISTING", result.project.project_hash,
                        result.project.project_id, result.project.revision, result.project.display_name)
                    self._saved = SavedLiveSequence(sequence_id=self.sequence_id,
                        frame_ids=tuple(f.frame_id for f in result.frames), imported_frame_ids=result.imported_frame_ids,
                        reused_frame_ids=result.reused_frame_ids, frame_count=len(result.frames),
                        project_revision=result.project.revision, committed=result.committed)
                    self._state = "SAVED"
        except Exception as exc:
            with self._lock:
                self._state, self._reason = "FAILED", f"{type(exc).__name__}: {exc}"
        finally:
            # No queued raw pixels or shared payload references survive termination.
            while not self._queue.empty():
                self._queue.get_nowait()
                self._queue.task_done()
            self._done.set()
