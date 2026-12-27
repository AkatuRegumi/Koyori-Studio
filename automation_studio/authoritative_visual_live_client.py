from __future__ import annotations

"""Read-only shell-side consumer for the A0.3 authoritative visual data plane.

The client polls only control metadata and attaches directly to the bounded
shared-memory frame plane through an opaque payload_ref.  It never captures,
requests an observation, starts a Runner, dispatches input, decodes image files,
or retains a frame queue.

Pixels are copied into one caller-owned reusable bytearray so a Live Canvas may
render a stable frame without allocating a new full-frame object every tick.
"""

from dataclasses import dataclass
import math
import time
import uuid
from typing import Any, Mapping, Protocol

from automation_studio.authoritative_visual_data_plane import (
    DEFAULT_SLOT_CAPACITY_BYTES,
    DATA_PLANE_READ_OK,
    DATA_PLANE_REF_PLANE_MISMATCH,
    DATA_PLANE_SLOT_STALE_OR_BUSY,
    SharedFrameReadContention,
    SharedFramePayloadRef,
    SharedLatestFrameReader,
)


AUTHORITATIVE_VISUAL_LIVE_CLIENT_SCHEMA = "authoritative_visual_live_client_v0_1"
AUTHORITATIVE_VISUAL_LIVE_CLIENT_CONTRACT = (
    "readonly_control_metadata_poll_plus_opaque_shared_memory_latest_frame_"
    "single_reusable_consumer_buffer_no_capture_no_observe_request_no_image_file_"
    "no_png_jpeg_no_frame_queue_no_runner_no_runtimeplan_no_input_v0_1"
)

LIVE_CANVAS_UPDATED = "LIVE_CANVAS_UPDATED"
LIVE_CANVAS_UNCHANGED = "LIVE_CANVAS_UNCHANGED"
LIVE_CANVAS_NOT_STARTED = "LIVE_CANVAS_NOT_STARTED"
LIVE_CANVAS_NO_PROJECTION = "LIVE_CANVAS_NO_PROJECTION"
LIVE_CANVAS_NO_PIXEL_REF = "LIVE_CANVAS_NO_PIXEL_REF"
LIVE_CANVAS_UNSUPPORTED_PIXEL_FORMAT = "LIVE_CANVAS_UNSUPPORTED_PIXEL_FORMAT"
LIVE_CANVAS_INVALID_GEOMETRY = "LIVE_CANVAS_INVALID_GEOMETRY"
LIVE_CANVAS_PAYLOAD_TOO_LARGE = "LIVE_CANVAS_PAYLOAD_TOO_LARGE"
LIVE_CANVAS_PAYLOAD_SIZE_MISMATCH = "LIVE_CANVAS_PAYLOAD_SIZE_MISMATCH"
LIVE_CANVAS_TARGET_MISMATCH = "LIVE_CANVAS_TARGET_MISMATCH"
LIVE_CANVAS_STALE_FRAME = "LIVE_CANVAS_STALE_FRAME"


def window_target_visual_identity(target: Mapping[str, Any]) -> tuple[Any, ...]:
    """Disposable consumer comparison of the existing WindowTarget snapshot."""
    lease = dict(target.get("runtime_lease") or {})
    return (str(target.get("status", "")), str(target.get("active_profile_id", "")),
        int(target.get("binding_generation", 0) or 0), int(target.get("window_generation", 0) or 0),
        str(lease.get("lease_id", "")), int(lease.get("runtime_hwnd", 0) or 0), int(lease.get("runtime_pid", 0) or 0), int(target.get("resident_pid", 0) or 0))


class AuthoritativeVisualControlClient(Protocol):
    def authoritative_visual_subscribe(self, *, consumer_id: str) -> Mapping[str, Any]:
        ...

    def authoritative_visual_snapshot(self) -> Mapping[str, Any]:
        ...

    def authoritative_visual_unsubscribe(self, *, consumer_id: str) -> Mapping[str, Any]:
        ...


@dataclass(frozen=True, slots=True)
class LiveCanvasFrame:
    updated: bool
    reason: str
    authority_epoch: int = 0
    publication_sequence: int = 0
    frame_id: str = ""
    width: int = 0
    height: int = 0
    stride: int = 0
    pixel_format: str = ""
    payload_byte_size: int = 0
    buffer: bytearray | None = None
    projection: Mapping[str, Any] | None = None
    read_contention: SharedFrameReadContention = SharedFrameReadContention.NONE

    @property
    def transient_read(self) -> bool:
        """Only the formal seqlock reader classifies a recoverable read."""
        return (not self.updated and self.buffer is None and self.reason == DATA_PLANE_SLOT_STALE_OR_BUSY
            and isinstance(self.read_contention, SharedFrameReadContention)
            and self.read_contention in (SharedFrameReadContention.BUSY,
                SharedFrameReadContention.OVERWRITTEN, SharedFrameReadContention.CHANGED_DURING_COPY))

    def metadata(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_VISUAL_LIVE_CLIENT_SCHEMA,
            "contract": AUTHORITATIVE_VISUAL_LIVE_CLIENT_CONTRACT,
            "updated": bool(self.updated),
            "reason": self.reason,
            "shared_read_contention": self.read_contention.value,
            "transient_read": self.transient_read,
            "authority_epoch": int(self.authority_epoch),
            "publication_sequence": int(self.publication_sequence),
            "frame_id": self.frame_id,
            "width": int(self.width),
            "height": int(self.height),
            "stride": int(self.stride),
            "pixel_format": self.pixel_format,
            "payload_byte_size": int(self.payload_byte_size),
            "consumer_buffer_present": self.buffer is not None,
            "raw_pixels_in_control_response": False,
            "image_file_transport": False,
            "frame_queue_depth": 0,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


class AuthoritativeVisualLiveClient:
    def __init__(
        self,
        controller: AuthoritativeVisualControlClient,
        *,
        consumer_id: str | None = None,
        max_consumer_buffer_bytes: int = DEFAULT_SLOT_CAPACITY_BYTES,
    ) -> None:
        self.controller = controller
        self.consumer_id = str(
            consumer_id or f"gameplay-live-canvas-{uuid.uuid4().hex}"
        )
        self.max_consumer_buffer_bytes = max(1, int(max_consumer_buffer_bytes))
        self._reader = SharedLatestFrameReader()
        self._buffer: bytearray | None = None
        self._started = False
        self._last_authority_epoch = 0
        self._last_publication_sequence = 0
        self._last_frame_id = ""

    @property
    def started(self) -> bool:
        return bool(self._started)

    @property
    def buffer_capacity_bytes(self) -> int:
        return len(self._buffer) if self._buffer is not None else 0

    def start(self, *, continuous_fps: float | None = None, duration_s: float = 60,
              session_duration_s: float | None = None) -> dict[str, Any]:
        if self._started:
            return {
                "started": True,
                "consumer_id": self.consumer_id,
                "buffer_capacity_bytes": self.buffer_capacity_bytes,
            }
        demand = {} if continuous_fps is None else {
            "continuous_fps": continuous_fps, "duration_s": duration_s,
            "session_duration_s": session_duration_s}
        result = dict(
            self.controller.authoritative_visual_subscribe(
                consumer_id=self.consumer_id, **demand
            )
            or {}
        )
        self._started = True
        return {
            "started": True,
            "consumer_id": self.consumer_id,
            "subscription": result,
            "buffer_capacity_bytes": self.buffer_capacity_bytes,
            "capture_authority": False,
            "input_authority": False,
        }

    def stop(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        try:
            if self._started:
                result = dict(
                    self.controller.authoritative_visual_unsubscribe(
                        consumer_id=self.consumer_id
                    )
                    or {}
                )
                self._started = False
        finally:
            # Failed unsubscribe is not confirmed release. Retain the existing
            # consumer identity for cleanup retry, but retire local pixels now.
            self._reader.close()
            self._buffer = None
            self._last_authority_epoch = 0
            self._last_publication_sequence = 0
            self._last_frame_id = ""
        return {
            "stopped": True,
            "consumer_id": self.consumer_id,
            "subscription": result,
            "buffer_capacity_bytes": 0,
            "capture_authority": False,
            "input_authority": False,
        }

    def _ensure_buffer(self, slot_capacity_bytes: int) -> bytearray:
        capacity = int(slot_capacity_bytes)
        if capacity <= 0 or capacity > self.max_consumer_buffer_bytes:
            raise ValueError(LIVE_CANVAS_PAYLOAD_TOO_LARGE)
        if self._buffer is None:
            self._buffer = bytearray(capacity)
        elif len(self._buffer) < capacity:
            # This can happen only when a replacement product data-plane
            # generation advertises a larger bounded slot. The configured hard
            # cap still prevents unbounded UI-side growth.
            self._buffer = bytearray(capacity)
        return self._buffer

    def poll_latest(self, *, window_target: Mapping[str, Any] | None = None,
                    max_frame_age_ms: float = 2000.0) -> LiveCanvasFrame:
        if not self._started:
            return LiveCanvasFrame(False, LIVE_CANVAS_NOT_STARTED)

        snapshot = dict(self.controller.authoritative_visual_snapshot() or {})
        projection_raw = snapshot.get("latest_projection")
        projection = (
            dict(projection_raw)
            if isinstance(projection_raw, Mapping)
            else {}
        )
        if not projection:
            return LiveCanvasFrame(False, LIVE_CANVAS_NO_PROJECTION)

        authority_epoch = int(projection.get("authority_epoch", 0) or 0)
        publication_sequence = int(
            projection.get("publication_sequence", 0) or 0
        )
        frame_raw = projection.get("frame")
        frame = dict(frame_raw) if isinstance(frame_raw, Mapping) else {}
        frame_id = str(frame.get("frame_id", "") or "")

        if window_target is not None:
            identity = window_target_visual_identity(window_target)
            metadata = dict(frame.get("metadata") or {})
            if (identity[0] != "BOUND_RESOLVED" or not identity[1] or not identity[4]
                    or metadata.get("product_window_target_profile_id") != identity[1]
                    or int(metadata.get("product_binding_generation", 0) or 0) != identity[2]
                    or int(metadata.get("product_window_generation", 0) or 0) != identity[3]
                    or metadata.get("product_window_target_lease_id") != identity[4]):
                return LiveCanvasFrame(False, LIVE_CANVAS_TARGET_MISMATCH, projection=projection)

        payload_ref = str(frame.get("payload_ref", "") or "")
        if not payload_ref:
            return LiveCanvasFrame(
                False,
                LIVE_CANVAS_NO_PIXEL_REF,
                authority_epoch=authority_epoch,
                publication_sequence=publication_sequence,
                frame_id=frame_id,
                projection=projection,
            )

        pixel_format = str(frame.get("pixel_format", "") or "").upper()
        if pixel_format != "RGB":
            return LiveCanvasFrame(
                False,
                LIVE_CANVAS_UNSUPPORTED_PIXEL_FORMAT,
                authority_epoch=authority_epoch,
                publication_sequence=publication_sequence,
                frame_id=frame_id,
                pixel_format=pixel_format,
                projection=projection,
            )

        content_size = frame.get("content_size")
        if not isinstance(content_size, (list, tuple)) or len(content_size) != 2:
            return LiveCanvasFrame(
                False,
                LIVE_CANVAS_INVALID_GEOMETRY,
                authority_epoch=authority_epoch,
                publication_sequence=publication_sequence,
                frame_id=frame_id,
                pixel_format=pixel_format,
                projection=projection,
            )
        width, height = (int(content_size[0]), int(content_size[1]))
        if width <= 0 or height <= 0:
            return LiveCanvasFrame(
                False,
                LIVE_CANVAS_INVALID_GEOMETRY,
                authority_epoch=authority_epoch,
                publication_sequence=publication_sequence,
                frame_id=frame_id,
                pixel_format=pixel_format,
                projection=projection,
            )

        ref = SharedFramePayloadRef.decode(payload_ref)
        plane = dict(snapshot.get("data_plane") or {})
        if (ref.plane_generation != plane.get("plane_generation") or ref.shm_name != plane.get("shm_name")
                or ref.slot_capacity_bytes != plane.get("slot_capacity_bytes")
                or ref.slot_count != plane.get("slot_count") or ref.slot_header_size != plane.get("slot_header_size")):
            return LiveCanvasFrame(False, DATA_PLANE_REF_PLANE_MISMATCH, projection=projection)
        expected_size = width * height * 3
        if (
            ref.payload_size != expected_size
            or int(frame.get("payload_byte_size", ref.payload_size) or 0)
            != expected_size
        ):
            return LiveCanvasFrame(
                False,
                LIVE_CANVAS_PAYLOAD_SIZE_MISMATCH,
                authority_epoch=authority_epoch,
                publication_sequence=publication_sequence,
                frame_id=frame_id,
                width=width,
                height=height,
                stride=width * 3,
                pixel_format=pixel_format,
                payload_byte_size=ref.payload_size,
                projection=projection,
            )

        # Staleness is recoverable absence only after the plane/geometry
        # contracts have passed; it must not conceal a terminal source failure.
        if window_target is not None:
            age_ms = (time.monotonic() - float(frame.get("captured_at_monotonic", 0))) * 1000
            if not math.isfinite(age_ms) or age_ms < 0 or age_ms > max_frame_age_ms:
                return LiveCanvasFrame(False, LIVE_CANVAS_STALE_FRAME, projection=projection)

        # Unchanged publication is not permission to ignore a replaced plane
        # or malformed reference/geometry. Check contracts before this shortcut.
        if (authority_epoch == self._last_authority_epoch
                and publication_sequence == self._last_publication_sequence
                and frame_id == self._last_frame_id):
            return LiveCanvasFrame(False, LIVE_CANVAS_UNCHANGED, authority_epoch=authority_epoch,
                publication_sequence=publication_sequence, frame_id=frame_id, projection=projection)

        try:
            target = self._ensure_buffer(ref.slot_capacity_bytes)
        except ValueError:
            return LiveCanvasFrame(
                False,
                LIVE_CANVAS_PAYLOAD_TOO_LARGE,
                authority_epoch=authority_epoch,
                publication_sequence=publication_sequence,
                frame_id=frame_id,
                width=width,
                height=height,
                stride=width * 3,
                pixel_format=pixel_format,
                payload_byte_size=ref.payload_size,
                projection=projection,
            )

        read = self._reader.read_latest_into(payload_ref, target)
        if not read.ok:
            return LiveCanvasFrame(
                False,
                read.reason,
                authority_epoch=authority_epoch,
                publication_sequence=publication_sequence,
                frame_id=frame_id,
                width=width,
                height=height,
                stride=width * 3,
                pixel_format=pixel_format,
                payload_byte_size=ref.payload_size,
                projection=projection,
                read_contention=read.contention,
            )

        self._last_authority_epoch = authority_epoch
        self._last_publication_sequence = publication_sequence
        self._last_frame_id = frame_id
        return LiveCanvasFrame(
            True,
            DATA_PLANE_READ_OK,
            authority_epoch=authority_epoch,
            publication_sequence=publication_sequence,
            frame_id=frame_id,
            width=width,
            height=height,
            stride=width * 3,
            pixel_format=pixel_format,
            payload_byte_size=ref.payload_size,
            buffer=target,
            projection=projection,
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_VISUAL_LIVE_CLIENT_SCHEMA,
            "contract": AUTHORITATIVE_VISUAL_LIVE_CLIENT_CONTRACT,
            "consumer_id": self.consumer_id,
            "started": bool(self._started),
            "buffer_capacity_bytes": self.buffer_capacity_bytes,
            "last_authority_epoch": int(self._last_authority_epoch),
            "last_publication_sequence": int(
                self._last_publication_sequence
            ),
            "last_frame_id": self._last_frame_id,
            "frame_queue_depth": 0,
            "image_file_transport": False,
            "png_jpeg_decode": False,
            "control_plane_raw_pixels": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


def authoritative_visual_live_client_authority_facts() -> dict[str, Any]:
    return {
        "schema": AUTHORITATIVE_VISUAL_LIVE_CLIENT_SCHEMA,
        "contract": AUTHORITATIVE_VISUAL_LIVE_CLIENT_CONTRACT,
        "control_metadata_only": True,
        "opaque_shared_memory_payload_ref": True,
        "single_reusable_consumer_buffer": True,
        "frame_queue_depth": 0,
        "image_file_transport": False,
        "png_jpeg_decode": False,
        "observe_request_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


__all__ = [
    "AUTHORITATIVE_VISUAL_LIVE_CLIENT_SCHEMA",
    "AUTHORITATIVE_VISUAL_LIVE_CLIENT_CONTRACT",
    "LIVE_CANVAS_UPDATED",
    "LIVE_CANVAS_UNCHANGED",
    "LIVE_CANVAS_NOT_STARTED",
    "LIVE_CANVAS_NO_PROJECTION",
    "LIVE_CANVAS_NO_PIXEL_REF",
    "LIVE_CANVAS_UNSUPPORTED_PIXEL_FORMAT",
    "LIVE_CANVAS_INVALID_GEOMETRY",
    "LIVE_CANVAS_PAYLOAD_TOO_LARGE",
    "LIVE_CANVAS_PAYLOAD_SIZE_MISMATCH",
    "AuthoritativeVisualControlClient",
    "LiveCanvasFrame",
    "AuthoritativeVisualLiveClient",
    "authoritative_visual_live_client_authority_facts",
]
