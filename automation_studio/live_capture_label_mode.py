from __future__ import annotations

"""Layer 5C data-only live-capture labeling boundary.

The training workbench may materialize an explicitly authored capture source from
one normal Saved Blueprint v2, but it never executes that RuntimePlan and never
owns Runner/input/model-promotion authority. Live frames are presentation-only. An explicit paused snapshot may cross into
AnnotationProject as one detached immutable keyframe; an explicitly started,
bounded training sequence may stage those same detached preview frames and
atomically append them to AnnotationProject when the human stops recording.
"""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import os
import shutil
import struct
from typing import Any, Mapping
import uuid

from automation_studio.blueprint_runtime_product import CompiledBlueprintProduct, compile_saved_blueprint_product
from automation_studio.capture_backend_product import CaptureBackendProductRuntime, materialize_capture_backend_product
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.training_dataset_project import (
    AnnotationProjectStore,
    DetachedFrameImportResult,
    DetachedFrameSequenceImportResult,
    DetachedFrameSequenceSpec,
    TrainingDatasetProjectError,
)

LIVE_CAPTURE_LABEL_SCHEMA = "live_capture_label_session_v0_1"
LIVE_CAPTURE_LABEL_CONTRACT = (
    "saved_blueprint_standard_compile_explicit_start_lazy_readonly_capture_preview_pause_detached_keyframe_"
    "annotation_project_commit_no_runner_no_input_no_live_dispatch_no_model_promotion_v0_2"
)
LIVE_PREVIEW_FRAME_SCHEMA = "live_capture_preview_frame_v0_1"
LIVE_KEYFRAME_PROVENANCE_SCHEMA = "live_keyframe_capture_provenance_v0_1"
LIVE_CAPTURE_SEQUENCE_SCHEMA = "live_capture_training_sequence_v0_1"
LIVE_CAPTURE_SEQUENCE_CONTRACT = (
    "explicit_bounded_same_capture_session_detached_frame_sequence_atomic_annotation_project_append_"
    "no_second_capture_no_runner_no_input_no_live_dispatch_no_model_promotion_v0_1"
)
LIVE_CAPTURE_SEQUENCE_STAGING_DIR = ".training_capture_sequence_staging"
DEFAULT_MAX_SEQUENCE_FRAMES = 150
MAX_SEQUENCE_FRAMES = 500


class LiveCaptureLabelError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


class LiveCaptureState(str, Enum):
    READY = "READY"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    CLOSED = "CLOSED"


@dataclass(frozen=True, slots=True)
class LivePreviewFrame:
    capture_index: int
    frame_id: int | str
    width: int
    height: int
    rgb: bytes
    timestamp: str
    provider_id: str
    coordinate_space: str
    region: tuple[int, int, int, int]
    source_generation: int
    backend_generation: int
    source_kind: str
    schema: str = LIVE_PREVIEW_FRAME_SCHEMA

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise LiveCaptureLabelError("LIVE_PREVIEW_DIMENSIONS_INVALID")
        if len(self.rgb) != self.width * self.height * 3:
            raise LiveCaptureLabelError(
                "LIVE_PREVIEW_RGB_SIZE_MISMATCH",
                f"expected={self.width * self.height * 3}; actual={len(self.rgb)}",
            )
        if len(self.region) != 4:
            raise LiveCaptureLabelError("LIVE_PREVIEW_REGION_INVALID")

    def provenance(self) -> dict[str, Any]:
        """Privacy-bounded provenance safe to retain in AnnotationProject."""

        return {
            "schema": LIVE_KEYFRAME_PROVENANCE_SCHEMA,
            "capture_index": self.capture_index,
            "source_frame_id": self.frame_id,
            "timestamp": self.timestamp,
            "provider_id": self.provider_id,
            "coordinate_space": self.coordinate_space,
            "region": list(self.region),
            "source_generation": self.source_generation,
            "backend_generation": self.backend_generation,
            "source_kind": self.source_kind,
            "window_title_persisted": False,
            "window_hwnd_persisted": False,
            "live_provider_object_persisted": False,
            "framelease_persisted": False,
        }


@dataclass(frozen=True, slots=True)
class LiveCaptureSnapshot:
    state: LiveCaptureState
    capture_count: int
    latest_frame_id: int
    paused_frame_available: bool
    retained_preview_frame_count: int
    retained_preview_payload_bytes: int
    provider_id: str
    source_kind: str
    coordinate_space: str
    capture_blueprint_path: str
    project_root: str
    sequence_recording: bool
    sequence_id: str
    sequence_frame_count: int
    sequence_max_frames: int
    schema: str = LIVE_CAPTURE_LABEL_SCHEMA
    contract: str = LIVE_CAPTURE_LABEL_CONTRACT


@dataclass(frozen=True, slots=True)
class SavedLiveKeyframe:
    frame_id: str
    imported: bool
    project_revision: int
    relative_path: str
    width: int
    height: int
    source_kind: str


@dataclass(frozen=True, slots=True)
class SavedLiveSequence:
    sequence_id: str
    frame_ids: tuple[str, ...]
    imported_frame_ids: tuple[str, ...]
    reused_frame_ids: tuple[str, ...]
    frame_count: int
    project_revision: int
    committed: bool
    schema: str = LIVE_CAPTURE_SEQUENCE_SCHEMA
    contract: str = LIVE_CAPTURE_SEQUENCE_CONTRACT


def _rgb24_to_bmp_bytes(frame: LivePreviewFrame) -> bytes:
    """Encode immutable RGB24 bytes to a simple uncompressed 24-bit BMP."""

    width = int(frame.width)
    height = int(frame.height)
    row_rgb = width * 3
    row_bmp = (row_rgb + 3) & ~3
    image_size = row_bmp * height
    pixel_offset = 14 + 40
    file_size = pixel_offset + image_size
    header = bytearray()
    header += b"BM"
    header += struct.pack("<IHHI", file_size, 0, 0, pixel_offset)
    header += struct.pack("<IIIHHIIIIII", 40, width, height, 1, 24, 0, image_size, 2835, 2835, 0, 0)
    pixels = bytearray(image_size)
    src = memoryview(frame.rgb)
    dst = 0
    padding = row_bmp - row_rgb
    for source_y in range(height - 1, -1, -1):
        row_start = source_y * row_rgb
        # Channel slices preserve the same BMP bytes without a Python loop per
        # pixel. Both the training preview and Resident recording use this.
        row_end = row_start + row_rgb
        pixels[dst:dst + row_rgb:3] = src[row_start + 2:row_end:3]
        pixels[dst + 1:dst + row_rgb:3] = src[row_start + 1:row_end:3]
        pixels[dst + 2:dst + row_rgb:3] = src[row_start:row_end:3]
        dst += row_rgb
        if padding:
            dst += padding
    return bytes(header + pixels)


def stage_detached_sequence_frame(
    frame: LivePreviewFrame, *, stage_root: Path, sequence_id: str,
    sequence_index: int, evidence: Mapping[str, Any] | None = None,
) -> DetachedFrameSequenceSpec:
    """Shared training/Resident sequence format; no capture or store authority."""
    stage_path = stage_root / f"{sequence_index:06d}.bmp"
    payload = _rgb24_to_bmp_bytes(frame)
    with open(stage_path, "xb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    extras = {
        "capture_sequence": {
            "schema": LIVE_CAPTURE_SEQUENCE_SCHEMA,
            "contract": LIVE_CAPTURE_SEQUENCE_CONTRACT,
            "sequence_id": sequence_id,
            "sequence_index": sequence_index,
            "capture_index": frame.capture_index,
            "source_frame_id": frame.frame_id,
            "timestamp": frame.timestamp,
            "provider_id": frame.provider_id,
            "source_kind": frame.source_kind,
            "coordinate_space": frame.coordinate_space,
            "source_generation": frame.source_generation,
            "backend_generation": frame.backend_generation,
            "region": list(frame.region),
            "framelease_persisted": False,
        },
        "capture_provenance": frame.provenance(),
    }
    if evidence:
        extras["authoritative_visual"] = dict(evidence)
    return DetachedFrameSequenceSpec(source_path=str(stage_path),
        source_kind="live_capture_sequence",
        source_name=f"{sequence_id}.{sequence_index:06d}.bmp", extras=extras)


def _read_bool_setting(compiled: CompiledBlueprintProduct, key: str, default: bool = False) -> bool:
    value = dict(compiled.plan.settings or {}).get(key, default)
    return bool(value)


class LiveCaptureLabelSession:
    """One explicit read-only capture session attached to one AnnotationProject."""

    def __init__(
        self,
        project_root: str | Path,
        capture_blueprint_path: str | Path,
        *,
        run_id: str = "",
        window_service: Any | None = None,
        windows_capture_module: Any | None = None,
        mss_provider: Any | None = None,
        capture_provider_registry: Any | None = None,
    ) -> None:
        self.store = AnnotationProjectStore(project_root)
        # Project integrity is checked before any live provider is opened.
        self.store.load(verify_frame_files=True)
        self.capture_blueprint_path = Path(capture_blueprint_path).expanduser().resolve(strict=True)
        self.compiled = compile_saved_blueprint_product(self.capture_blueprint_path)
        if _read_bool_setting(self.compiled, "real_input", False):
            raise LiveCaptureLabelError("LIVE_CAPTURE_BLUEPRINT_REAL_INPUT_FORBIDDEN")
        self.run_id = str(run_id or f"training_live_capture.{uuid.uuid4().hex}")
        self.runtime: CaptureBackendProductRuntime | None = None
        self._materialization_kwargs = {
            "window_service": window_service,
            "windows_capture_module": windows_capture_module,
            "mss_provider": mss_provider,
            "capture_provider_registry": capture_provider_registry,
        }
        self._source_kind = ""
        self._coordinate_space = ""
        self._state = LiveCaptureState.READY
        self._capture_count = 0
        self._latest: LivePreviewFrame | None = None
        self._sequence_id = ""
        self._sequence_project_id = ""
        self._sequence_stage_root: Path | None = None
        self._sequence_specs: list[DetachedFrameSequenceSpec] = []
        self._sequence_identity: dict[str, Any] | None = None
        self._sequence_max_frames = 0

    @property
    def state(self) -> LiveCaptureState:
        return self._state

    @property
    def latest_frame(self) -> LivePreviewFrame | None:
        return self._latest

    @property
    def provider_id(self) -> str:
        if self.runtime is None:
            return ""
        return str(self.runtime.binding.provider_id or "")

    @property
    def sequence_recording(self) -> bool:
        return bool(self._sequence_id)

    @property
    def sequence_frame_count(self) -> int:
        return len(self._sequence_specs)

    def snapshot(self) -> LiveCaptureSnapshot:
        return LiveCaptureSnapshot(
            state=self._state,
            capture_count=self._capture_count,
            latest_frame_id=int(self._latest.frame_id if self._latest else 0),
            paused_frame_available=self._state is LiveCaptureState.PAUSED and self._latest is not None,
            retained_preview_frame_count=1 if self._latest is not None else 0,
            retained_preview_payload_bytes=len(self._latest.rgb) if self._latest is not None else 0,
            provider_id=self.provider_id,
            source_kind=self._source_kind,
            coordinate_space=self._coordinate_space,
            capture_blueprint_path=str(self.capture_blueprint_path),
            project_root=str(self.store.root),
            sequence_recording=self.sequence_recording,
            sequence_id=self._sequence_id,
            sequence_frame_count=self.sequence_frame_count,
            sequence_max_frames=self._sequence_max_frames,
        )

    def start(self) -> LiveCaptureSnapshot:
        if self._state is LiveCaptureState.CLOSED:
            raise LiveCaptureLabelError("LIVE_CAPTURE_SESSION_CLOSED")
        if self._state is not LiveCaptureState.READY:
            raise LiveCaptureLabelError("LIVE_CAPTURE_ALREADY_STARTED", self._state.value)

        runtime: CaptureBackendProductRuntime | None = materialize_capture_backend_product(
            self.compiled.plan,
            run_id=self.run_id,
            **self._materialization_kwargs,
        )
        if runtime is None:
            raise LiveCaptureLabelError("LIVE_CAPTURE_SOURCE_NOT_MATERIALIZED")
        try:
            if bool(runtime.binding.allow_fallback):
                raise LiveCaptureLabelError("LIVE_CAPTURE_FALLBACK_FORBIDDEN")
            if str(runtime.transport.fallback_policy or "") != "none":
                raise LiveCaptureLabelError("LIVE_CAPTURE_FALLBACK_FORBIDDEN")
            source = dict(getattr(runtime.provider, "compiled_source", {}) or {})
            source_kind = str(source.get("source_kind", "") or "")
            coordinate_space = str(source.get("coordinate_space", "") or runtime.binding.coordinate_space)
            if not source_kind:
                raise LiveCaptureLabelError("LIVE_CAPTURE_SOURCE_KIND_UNAVAILABLE")
        except Exception:
            runtime.close("training_live_capture_admission_failed")
            raise

        self.runtime = runtime
        self._source_kind = source_kind
        self._coordinate_space = coordinate_space
        self._state = LiveCaptureState.RUNNING
        return self.snapshot()

    def _require_open_runtime(self) -> CaptureBackendProductRuntime:
        if self._state is LiveCaptureState.CLOSED:
            raise LiveCaptureLabelError("LIVE_CAPTURE_SESSION_CLOSED")
        if self.runtime is None:
            raise LiveCaptureLabelError("LIVE_CAPTURE_NOT_STARTED")
        return self.runtime

    def capture_once(self) -> LivePreviewFrame:
        runtime = self._require_open_runtime()
        if self._state is not LiveCaptureState.RUNNING:
            raise LiveCaptureLabelError("LIVE_CAPTURE_SESSION_NOT_RUNNING", self._state.value)
        next_index = self._capture_count + 1
        frame: FrameSnapshot | None = None
        try:
            frame = runtime.provider.capture_frame(frame_id=next_index, region=None)
            if not isinstance(frame, FrameSnapshot):
                raise LiveCaptureLabelError("LIVE_CAPTURE_FRAME_CONTRACT_INVALID")
            pixel_format = str(frame.pixel_format or "").upper()
            if pixel_format != "RGB":
                raise LiveCaptureLabelError("LIVE_CAPTURE_CPU_RGB_REQUIRED", pixel_format)
            if not frame.data:
                if frame.gpu_surface is not None:
                    raise LiveCaptureLabelError(
                        "LIVE_CAPTURE_GPU_ONLY_PREVIEW_UNSUPPORTED",
                        "Layer 5C RC1 does not introduce a GPU readback/preview fallback",
                    )
                raise LiveCaptureLabelError("LIVE_CAPTURE_EMPTY_CPU_FRAME")
            rgb = bytes(frame.data)
            region = tuple(int(value) for value in (frame.region or (0, 0, frame.width, frame.height)))
            metadata = dict(frame.metadata or {})
            preview = LivePreviewFrame(
                capture_index=next_index,
                frame_id=int(frame.frame_id),
                width=int(frame.width),
                height=int(frame.height),
                rgb=rgb,
                timestamp=str(frame.timestamp or ""),
                provider_id=str(frame.provider_id or runtime.binding.provider_id),
                coordinate_space=str(frame.coordinate_space or self._coordinate_space),
                region=region,
                source_generation=int(metadata.get("source_generation", 1) or 1),
                backend_generation=int(metadata.get("backend_generation", 1) or 1),
                source_kind=self._source_kind,
            )
            if self.sequence_recording:
                try:
                    self._stage_sequence_frame(preview)
                except Exception:
                    self.abort_sequence_recording("training_sequence_stage_failed")
                    raise
            self._capture_count = next_index
            self._latest = preview
            return preview
        finally:
            # A preview keeps only copied CPU bytes. Any run-scoped native frame
            # resource is released immediately; no FrameLease reaches the project.
            if frame is not None and frame.gpu_surface is not None:
                releaser = getattr(runtime.provider, "release_frame_resource", None)
                if callable(releaser):
                    releaser(frame, "training_live_preview_detached")

    def start_sequence_recording(
        self,
        *,
        max_frames: int = DEFAULT_MAX_SEQUENCE_FRAMES,
    ) -> LiveCaptureSnapshot:
        self._require_open_runtime()
        if self._state is not LiveCaptureState.RUNNING:
            raise LiveCaptureLabelError("LIVE_SEQUENCE_REQUIRES_RUNNING_CAPTURE", self._state.value)
        if self.sequence_recording:
            raise LiveCaptureLabelError("LIVE_SEQUENCE_ALREADY_RECORDING", self._sequence_id)
        if isinstance(max_frames, bool) or not isinstance(max_frames, int) or not (1 <= max_frames <= MAX_SEQUENCE_FRAMES):
            raise LiveCaptureLabelError("LIVE_SEQUENCE_MAX_FRAMES_INVALID", str(max_frames))
        project = self.store.load(verify_frame_files=True)
        sequence_id = f"capture_sequence.{uuid.uuid4().hex}"
        stage_root = self.store.root / LIVE_CAPTURE_SEQUENCE_STAGING_DIR / sequence_id
        if stage_root.exists():
            raise LiveCaptureLabelError("LIVE_SEQUENCE_STAGING_COLLISION", str(stage_root))
        stage_root.mkdir(parents=True, exist_ok=False)
        self._sequence_id = sequence_id
        self._sequence_project_id = project.project_id
        self._sequence_stage_root = stage_root
        self._sequence_specs = []
        self._sequence_identity = None
        self._sequence_max_frames = max_frames
        return self.snapshot()

    @staticmethod
    def _sequence_frame_identity(frame: LivePreviewFrame) -> dict[str, Any]:
        return {
            "provider_id": frame.provider_id,
            "source_kind": frame.source_kind,
            "coordinate_space": frame.coordinate_space,
            "source_generation": frame.source_generation,
            "backend_generation": frame.backend_generation,
            "region": list(frame.region),
            "width": frame.width,
            "height": frame.height,
        }

    def _stage_sequence_frame(self, frame: LivePreviewFrame) -> bool:
        if not self.sequence_recording:
            return False
        if len(self._sequence_specs) >= self._sequence_max_frames:
            return False
        identity = self._sequence_frame_identity(frame)
        if self._sequence_identity is None:
            self._sequence_identity = identity
        elif identity != self._sequence_identity:
            changed = sorted(
                key
                for key in set(identity) | set(self._sequence_identity)
                if identity.get(key) != self._sequence_identity.get(key)
            )
            raise LiveCaptureLabelError("LIVE_SEQUENCE_FRAME_IDENTITY_CHANGED", ",".join(changed))
        stage_root = self._sequence_stage_root
        if stage_root is None:
            raise LiveCaptureLabelError("LIVE_SEQUENCE_STAGING_UNAVAILABLE")
        sequence_index = len(self._sequence_specs)
        self._sequence_specs.append(
            stage_detached_sequence_frame(frame, stage_root=stage_root,
                sequence_id=self._sequence_id, sequence_index=sequence_index)
        )
        return True

    def commit_sequence_recording(self) -> SavedLiveSequence:
        self._require_open_runtime()
        if not self.sequence_recording:
            raise LiveCaptureLabelError("LIVE_SEQUENCE_NOT_RECORDING")
        if not self._sequence_specs:
            raise LiveCaptureLabelError("LIVE_SEQUENCE_EMPTY")
        sequence_id = self._sequence_id
        project = self.store.load(verify_frame_files=True)
        if project.project_id != self._sequence_project_id:
            raise LiveCaptureLabelError(
                "LIVE_SEQUENCE_PROJECT_ID_CHANGED",
                f"expected={self._sequence_project_id}; actual={project.project_id}",
            )
        result: DetachedFrameSequenceImportResult = self.store.import_detached_frame_sequence(
            tuple(self._sequence_specs)
        )
        saved = SavedLiveSequence(
            sequence_id=sequence_id,
            frame_ids=tuple(item.frame_id for item in result.frames),
            imported_frame_ids=result.imported_frame_ids,
            reused_frame_ids=result.reused_frame_ids,
            frame_count=len(result.frames),
            project_revision=result.project.revision,
            committed=result.committed,
        )
        self._clear_sequence_state(remove_staging=True)
        return saved

    def _clear_sequence_state(self, *, remove_staging: bool) -> None:
        stage_root = self._sequence_stage_root
        self._sequence_id = ""
        self._sequence_project_id = ""
        self._sequence_stage_root = None
        self._sequence_specs = []
        self._sequence_identity = None
        self._sequence_max_frames = 0
        if remove_staging and stage_root is not None:
            shutil.rmtree(stage_root, ignore_errors=True)
            try:
                stage_root.parent.rmdir()
            except OSError:
                pass

    def abort_sequence_recording(self, reason: str = "training_sequence_aborted") -> None:
        _ = str(reason or "training_sequence_aborted")
        if not self.sequence_recording and self._sequence_stage_root is None:
            return
        self._clear_sequence_state(remove_staging=True)

    def pause(self) -> LivePreviewFrame:
        self._require_open_runtime()
        if self.sequence_recording:
            raise LiveCaptureLabelError("LIVE_SEQUENCE_STOP_BEFORE_PAUSE")
        if self._latest is None:
            raise LiveCaptureLabelError("LIVE_CAPTURE_PAUSE_REQUIRES_FRAME")
        self._state = LiveCaptureState.PAUSED
        return self._latest

    def resume(self) -> None:
        self._require_open_runtime()
        self._state = LiveCaptureState.RUNNING

    def save_paused_keyframe(self) -> SavedLiveKeyframe:
        self._require_open_runtime()
        if self._state is not LiveCaptureState.PAUSED:
            raise LiveCaptureLabelError("LIVE_KEYFRAME_REQUIRES_PAUSED_CAPTURE")
        if self._latest is None:
            raise LiveCaptureLabelError("LIVE_KEYFRAME_FRAME_UNAVAILABLE")
        project = self.store.load(verify_frame_files=True)
        frame = self._latest
        payload = _rgb24_to_bmp_bytes(frame)
        result: DetachedFrameImportResult = self.store.import_detached_frame(
            payload,
            suffix=".bmp",
            source_kind="live_capture_keyframe",
            source_name=f"live_{frame.provider_id}_{frame.frame_id}.bmp",
            extras={"capture_provenance": frame.provenance()},
            expected_revision=project.revision,
        )
        return SavedLiveKeyframe(
            frame_id=result.frame.frame_id,
            imported=result.imported,
            project_revision=result.project.revision,
            relative_path=result.frame.relative_path,
            width=result.frame.width,
            height=result.frame.height,
            source_kind=result.frame.source_kind,
        )

    def close(self, reason: str = "training_live_capture_closed") -> None:
        if self._state is LiveCaptureState.CLOSED:
            return
        runtime = self.runtime
        self.runtime = None
        self.abort_sequence_recording("training_live_capture_closed")
        try:
            if runtime is not None:
                runtime.close(reason)
        finally:
            self._latest = None
            self._state = LiveCaptureState.CLOSED

    def __enter__(self) -> "LiveCaptureLabelSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close("training_live_capture_context_exit")


def live_capture_label_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "saved_blueprint_standard_compile": True,
        "readonly_capture_session_authority": True,
        "automatic_capture_start": False,
        "runtime_plan_execution_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "live_dispatch_authority": False,
        "model_promotion_authority": False,
        "hidden_capture_fallback": False,
        "durable_live_capture_state": False,
    }


__all__ = [
    "LIVE_CAPTURE_LABEL_SCHEMA",
    "LIVE_CAPTURE_LABEL_CONTRACT",
    "LIVE_PREVIEW_FRAME_SCHEMA",
    "LIVE_KEYFRAME_PROVENANCE_SCHEMA",
    "LIVE_CAPTURE_SEQUENCE_SCHEMA",
    "LIVE_CAPTURE_SEQUENCE_CONTRACT",
    "DEFAULT_MAX_SEQUENCE_FRAMES",
    "MAX_SEQUENCE_FRAMES",
    "LiveCaptureLabelError",
    "LiveCaptureState",
    "LivePreviewFrame",
    "LiveCaptureSnapshot",
    "SavedLiveKeyframe",
    "SavedLiveSequence",
    "LiveCaptureLabelSession",
    "live_capture_label_authority_facts",
]
