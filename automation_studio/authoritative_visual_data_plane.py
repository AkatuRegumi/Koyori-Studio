from __future__ import annotations

"""Bounded latest-frame shared-memory data plane for Gameplay Live Canvas A0.3.

This module is intentionally *not* an image queue, image encoder, capture
producer or UI surface.  One product-owned writer copies an already-produced
CPU frame into one of two fixed shared-memory slots.  Readers attach by opaque
payload reference and copy the current slot into a caller-owned reusable buffer.

Memory is bounded by construction:

    header + slot_count * (slot_header + slot_capacity)

No PNG/JPEG encoding, temporary image files, base64/JSON pixel payloads,
per-subscriber frame queues, Runner/RuntimePlan/input authority or capture
authority live here.

The double-buffer slot commit word is a seqlock-style tear detector.  Readers
must observe the same even commit sequence before and after their bounded copy;
otherwise they discard the read and wait for the next latest projection.
"""

from dataclasses import dataclass
from enum import Enum
from multiprocessing import shared_memory
import struct
import threading
import uuid
from typing import Any, Mapping
from urllib.parse import parse_qs, urlencode, urlparse

from automation_studio.framebus_latest_only import FrameSnapshot


AUTHORITATIVE_VISUAL_DATA_PLANE_SCHEMA = "authoritative_visual_data_plane_v0_1"
AUTHORITATIVE_VISUAL_DATA_PLANE_CONTRACT = (
    "fixed_double_buffer_shared_memory_latest_only_reusable_consumer_buffer_"
    "seqlock_torn_read_rejection_no_image_encoding_no_frame_queue_no_capture_"
    "no_runner_no_runtimeplan_no_input_no_scheduler_v0_1"
)
SHARED_MEMORY_TRANSPORT = "shared_memory_double_buffer_v0_1"
PAYLOAD_REF_SCHEME = "koyori-shm-v1"

DEFAULT_SLOT_COUNT = 2
DEFAULT_SLOT_CAPACITY_BYTES = 32 * 1024 * 1024
SLOT_HEADER_STRUCT = struct.Struct("<QQ")  # commit_sequence, payload_size
SLOT_HEADER_SIZE = SLOT_HEADER_STRUCT.size

DATA_PLANE_PUBLISHED = "DATA_PLANE_PUBLISHED"
DATA_PLANE_NO_CPU_PAYLOAD = "DATA_PLANE_NO_CPU_PAYLOAD"
DATA_PLANE_PAYLOAD_TOO_LARGE = "DATA_PLANE_PAYLOAD_TOO_LARGE"
DATA_PLANE_STALE_WRITER = "DATA_PLANE_STALE_WRITER"
DATA_PLANE_NO_SUBSCRIBER = "DATA_PLANE_NO_SUBSCRIBER"
DATA_PLANE_CLOSED = "DATA_PLANE_CLOSED"
DATA_PLANE_REF_INVALID = "DATA_PLANE_REF_INVALID"
DATA_PLANE_REF_PLANE_MISMATCH = "DATA_PLANE_REF_PLANE_MISMATCH"
DATA_PLANE_TARGET_TOO_SMALL = "DATA_PLANE_TARGET_TOO_SMALL"
DATA_PLANE_SLOT_STALE_OR_BUSY = "DATA_PLANE_SLOT_STALE_OR_BUSY"
DATA_PLANE_SLOT_INVALID = "DATA_PLANE_SLOT_INVALID"
DATA_PLANE_READ_OK = "DATA_PLANE_READ_OK"


class SharedFrameReadContention(str, Enum):
    NONE = "none"
    BUSY = "busy"
    OVERWRITTEN = "overwritten"
    CHANGED_DURING_COPY = "changed_during_copy"


class AuthoritativeVisualDataPlaneError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


@dataclass(frozen=True, slots=True)
class DataPlaneWriterToken:
    authority_epoch: int
    writer_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "authority_epoch": int(self.authority_epoch),
            "writer_id": self.writer_id,
        }


@dataclass(frozen=True, slots=True)
class SharedFramePayloadRef:
    shm_name: str
    plane_generation: str
    slot_index: int
    commit_sequence: int
    payload_size: int
    slot_capacity_bytes: int
    slot_count: int = DEFAULT_SLOT_COUNT
    slot_header_size: int = SLOT_HEADER_SIZE

    def encode(self) -> str:
        query = urlencode(
            {
                "generation": self.plane_generation,
                "slot": int(self.slot_index),
                "commit": int(self.commit_sequence),
                "size": int(self.payload_size),
                "capacity": int(self.slot_capacity_bytes),
                "slots": int(self.slot_count),
                "slot_header": int(self.slot_header_size),
            }
        )
        return f"{PAYLOAD_REF_SCHEME}://{self.shm_name}?{query}"

    @classmethod
    def decode(cls, value: str) -> "SharedFramePayloadRef":
        parsed = urlparse(str(value or ""))
        if parsed.scheme != PAYLOAD_REF_SCHEME or not parsed.netloc:
            raise AuthoritativeVisualDataPlaneError(DATA_PLANE_REF_INVALID)
        values = parse_qs(parsed.query, strict_parsing=True)
        try:
            return cls(
                shm_name=str(parsed.netloc),
                plane_generation=str(values["generation"][0]),
                slot_index=int(values["slot"][0]),
                commit_sequence=int(values["commit"][0]),
                payload_size=int(values["size"][0]),
                slot_capacity_bytes=int(values["capacity"][0]),
                slot_count=int(values["slots"][0]),
                slot_header_size=int(values["slot_header"][0]),
            )
        except Exception as exc:
            raise AuthoritativeVisualDataPlaneError(
                DATA_PLANE_REF_INVALID,
                f"{type(exc).__name__}: {exc}",
            ) from exc


@dataclass(frozen=True, slots=True)
class DataPlanePublishResult:
    accepted: bool
    reason: str
    payload_ref: str = ""
    payload_transport: str = ""
    payload_byte_size: int = 0
    plane_generation: str = ""
    slot_index: int = -1
    commit_sequence: int = 0

    def to_manifest_fields(self) -> dict[str, Any]:
        if not self.accepted:
            return {}
        return {
            "payload_ref": self.payload_ref,
            "payload_transport": self.payload_transport,
            "payload_byte_size": int(self.payload_byte_size),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_VISUAL_DATA_PLANE_SCHEMA,
            "contract": AUTHORITATIVE_VISUAL_DATA_PLANE_CONTRACT,
            "accepted": bool(self.accepted),
            "reason": self.reason,
            "payload_ref": self.payload_ref,
            "payload_transport": self.payload_transport,
            "payload_byte_size": int(self.payload_byte_size),
            "plane_generation": self.plane_generation,
            "slot_index": int(self.slot_index),
            "commit_sequence": int(self.commit_sequence),
            "image_encoded": False,
            "temporary_file": False,
            "json_pixel_payload": False,
            "frame_queue_depth": 0,
        }


@dataclass(frozen=True, slots=True)
class DataPlaneReadResult:
    ok: bool
    reason: str
    payload_byte_size: int = 0
    commit_sequence: int = 0
    slot_index: int = -1
    contention: SharedFrameReadContention = SharedFrameReadContention.NONE

    @property
    def transient(self) -> bool:
        return (not self.ok and self.reason == DATA_PLANE_SLOT_STALE_OR_BUSY
            and isinstance(self.contention, SharedFrameReadContention)
            and self.contention in (SharedFrameReadContention.BUSY,
                SharedFrameReadContention.OVERWRITTEN, SharedFrameReadContention.CHANGED_DURING_COPY))

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "reason": self.reason,
            "payload_byte_size": int(self.payload_byte_size),
            "commit_sequence": int(self.commit_sequence),
            "slot_index": int(self.slot_index),
            "contention": self.contention.value,
            "transient": self.transient,
            "consumer_buffer_reused": True,
            "image_decoded": False,
        }


class SharedLatestFrameDataPlane:
    """One lazy fixed-size shared-memory double buffer.

    The plane has no idea how a frame was captured.  The current visual
    authority layer activates exactly one writer token; only that token may copy
    already-produced CPU payloads into the plane.
    """

    def __init__(
        self,
        *,
        slot_capacity_bytes: int = DEFAULT_SLOT_CAPACITY_BYTES,
        slot_count: int = DEFAULT_SLOT_COUNT,
    ) -> None:
        self._lock = threading.RLock()
        self.slot_capacity_bytes = max(1, int(slot_capacity_bytes))
        self.slot_count = int(slot_count)
        if self.slot_count != DEFAULT_SLOT_COUNT:
            raise AuthoritativeVisualDataPlaneError(
                "DATA_PLANE_SLOT_COUNT_UNSUPPORTED",
                "A0.3 contract requires exactly two fixed slots",
            )
        self.plane_generation = uuid.uuid4().hex
        self._shm: shared_memory.SharedMemory | None = None
        self._active_writer: DataPlaneWriterToken | None = None
        self._subscriptions: set[str] = set()
        self._publication_sequence = 0
        self._closed = False
        self._publish_count = 0
        self._rejected_count = 0
        self._no_subscriber_skip_count = 0
        self._allocated_bytes = 0

    @property
    def total_capacity_bytes(self) -> int:
        return self.slot_count * (SLOT_HEADER_SIZE + self.slot_capacity_bytes)

    def _ensure_allocated_locked(self) -> shared_memory.SharedMemory:
        if self._shm is None:
            self._shm = shared_memory.SharedMemory(
                create=True,
                size=self.total_capacity_bytes,
            )
            self._allocated_bytes = int(self.total_capacity_bytes)
            # SharedMemory is OS-created; initialize only the two tiny slot
            # headers. Never allocate a second full-frame-sized zero buffer.
            for slot_index in range(self.slot_count):
                slot_base = slot_index * (
                    SLOT_HEADER_SIZE + self.slot_capacity_bytes
                )
                SLOT_HEADER_STRUCT.pack_into(self._shm.buf, slot_base, 0, 0)
        return self._shm

    def subscribe(self, consumer_id: str) -> dict[str, Any]:
        consumer = str(consumer_id or "").strip()
        if not consumer:
            raise AuthoritativeVisualDataPlaneError(
                "DATA_PLANE_CONSUMER_ID_REQUIRED"
            )
        with self._lock:
            if self._closed:
                raise AuthoritativeVisualDataPlaneError(DATA_PLANE_CLOSED)
            self._subscriptions.add(consumer)
            return self.snapshot()

    def unsubscribe(self, consumer_id: str) -> dict[str, Any]:
        consumer = str(consumer_id or "").strip()
        with self._lock:
            self._subscriptions.discard(consumer)
            return self.snapshot()

    def activate_writer(
        self,
        *,
        authority_epoch: int,
        writer_id: str,
    ) -> DataPlaneWriterToken:
        token = DataPlaneWriterToken(
            authority_epoch=int(authority_epoch),
            writer_id=str(writer_id or ""),
        )
        if token.authority_epoch <= 0 or not token.writer_id:
            raise AuthoritativeVisualDataPlaneError(
                "DATA_PLANE_WRITER_IDENTITY_INVALID"
            )
        with self._lock:
            if self._closed:
                raise AuthoritativeVisualDataPlaneError(DATA_PLANE_CLOSED)
            if self._active_writer is not None:
                raise AuthoritativeVisualDataPlaneError(
                    "DATA_PLANE_WRITER_ALREADY_ACTIVE",
                    self._active_writer.writer_id,
                )
            self._active_writer = token
            return token

    def deactivate_writer(self, token: DataPlaneWriterToken) -> bool:
        with self._lock:
            if self._active_writer != token:
                return False
            self._active_writer = None
            return True

    def publish_frame(
        self,
        token: DataPlaneWriterToken,
        frame: FrameSnapshot,
    ) -> DataPlanePublishResult:
        payload = frame.payload
        payload_size = len(payload)
        with self._lock:
            if self._closed:
                self._rejected_count += 1
                return DataPlanePublishResult(False, DATA_PLANE_CLOSED)
            if self._active_writer != token:
                self._rejected_count += 1
                return DataPlanePublishResult(False, DATA_PLANE_STALE_WRITER)
            if not self._subscriptions:
                self._no_subscriber_skip_count += 1
                return DataPlanePublishResult(False, DATA_PLANE_NO_SUBSCRIBER)
            if payload_size <= 0:
                self._rejected_count += 1
                return DataPlanePublishResult(False, DATA_PLANE_NO_CPU_PAYLOAD)
            if payload_size > self.slot_capacity_bytes:
                self._rejected_count += 1
                return DataPlanePublishResult(
                    False,
                    DATA_PLANE_PAYLOAD_TOO_LARGE,
                    payload_byte_size=payload_size,
                    plane_generation=self.plane_generation,
                )

            shm = self._ensure_allocated_locked()
            self._publication_sequence += 1
            publication_sequence = int(self._publication_sequence)
            slot_index = (publication_sequence - 1) % self.slot_count
            commit_sequence = publication_sequence * 2
            busy_sequence = commit_sequence - 1
            slot_base = slot_index * (SLOT_HEADER_SIZE + self.slot_capacity_bytes)
            payload_base = slot_base + SLOT_HEADER_SIZE

            # Odd commit marks the slot as being rewritten.
            SLOT_HEADER_STRUCT.pack_into(
                shm.buf,
                slot_base,
                busy_sequence,
                payload_size,
            )
            shm.buf[payload_base : payload_base + payload_size] = payload
            # Even commit publishes the complete slot.
            SLOT_HEADER_STRUCT.pack_into(
                shm.buf,
                slot_base,
                commit_sequence,
                payload_size,
            )

            ref = SharedFramePayloadRef(
                shm_name=shm.name,
                plane_generation=self.plane_generation,
                slot_index=slot_index,
                commit_sequence=commit_sequence,
                payload_size=payload_size,
                slot_capacity_bytes=self.slot_capacity_bytes,
                slot_count=self.slot_count,
            )
            self._publish_count += 1
            return DataPlanePublishResult(
                True,
                DATA_PLANE_PUBLISHED,
                payload_ref=ref.encode(),
                payload_transport=SHARED_MEMORY_TRANSPORT,
                payload_byte_size=payload_size,
                plane_generation=self.plane_generation,
                slot_index=slot_index,
                commit_sequence=commit_sequence,
            )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": AUTHORITATIVE_VISUAL_DATA_PLANE_SCHEMA,
                "contract": AUTHORITATIVE_VISUAL_DATA_PLANE_CONTRACT,
                "plane_generation": self.plane_generation,
                "allocated": self._shm is not None,
                "shm_name": self._shm.name if self._shm is not None else "",
                "slot_count": int(self.slot_count),
                "slot_capacity_bytes": int(self.slot_capacity_bytes),
                "slot_header_size": int(SLOT_HEADER_SIZE),
                "allocated_bytes": int(self._allocated_bytes),
                "maximum_allocated_bytes": int(self.total_capacity_bytes),
                "publication_sequence": int(self._publication_sequence),
                "publish_count": int(self._publish_count),
                "rejected_count": int(self._rejected_count),
                "no_subscriber_skip_count": int(self._no_subscriber_skip_count),
                "subscriber_count": len(self._subscriptions),
                "subscribers": sorted(self._subscriptions),
                "active_writer": (
                    self._active_writer.to_dict()
                    if self._active_writer is not None
                    else {}
                ),
                "latest_only": True,
                "fixed_capacity": True,
                "double_buffer": True,
                "frame_queue_depth": 0,
                "subscriber_queue_count": 0,
                "demand_driven": True,
                "no_pixel_copy_without_subscriber": True,
                "png_jpeg_encoding": False,
                "temporary_image_files": False,
                "json_or_base64_pixel_payload": False,
                "per_consumer_frame_copy_retained": False,
                "capture_authority": False,
                "runner_authority": False,
                "runtime_plan_authority": False,
                "input_authority": False,
                "scheduler_authority": False,
            }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._active_writer = None
            self._subscriptions.clear()
            shm = self._shm
            self._shm = None
        if shm is not None:
            try:
                shm.close()
            finally:
                try:
                    shm.unlink()
                except FileNotFoundError:
                    pass


class SharedLatestFrameReader:
    """Read-only attach client using caller-owned reusable output memory."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._shm: shared_memory.SharedMemory | None = None
        self._shm_name = ""
        self._plane_generation = ""

    def _ensure_attached(self, ref: SharedFramePayloadRef) -> shared_memory.SharedMemory:
        with self._lock:
            if (self._shm is not None and self._shm_name == ref.shm_name
                    and self._plane_generation != ref.plane_generation):
                raise AuthoritativeVisualDataPlaneError(DATA_PLANE_REF_PLANE_MISMATCH)
            if (
                self._shm is not None
                and self._shm_name == ref.shm_name
                and self._plane_generation == ref.plane_generation
            ):
                return self._shm
            self.close()
            self._shm = shared_memory.SharedMemory(
                name=ref.shm_name,
                create=False,
            )
            self._shm_name = ref.shm_name
            self._plane_generation = ref.plane_generation
            return self._shm

    def read_latest_into(
        self,
        payload_ref: str,
        target: bytearray | memoryview,
    ) -> DataPlaneReadResult:
        try:
            ref = SharedFramePayloadRef.decode(payload_ref)
        except AuthoritativeVisualDataPlaneError as exc:
            return DataPlaneReadResult(False, exc.code)
        if ref.slot_count != DEFAULT_SLOT_COUNT or ref.slot_header_size != SLOT_HEADER_SIZE:
            return DataPlaneReadResult(False, DATA_PLANE_REF_INVALID)
        if ref.slot_index < 0 or ref.slot_index >= ref.slot_count:
            return DataPlaneReadResult(False, DATA_PLANE_REF_INVALID)
        if (ref.payload_size <= 0 or ref.payload_size > ref.slot_capacity_bytes
                or ref.commit_sequence <= 0 or ref.commit_sequence % 2):
            return DataPlaneReadResult(False, DATA_PLANE_REF_INVALID)

        view = memoryview(target)
        if view.readonly or view.nbytes < ref.payload_size:
            return DataPlaneReadResult(
                False,
                DATA_PLANE_TARGET_TOO_SMALL,
                payload_byte_size=ref.payload_size,
                commit_sequence=ref.commit_sequence,
                slot_index=ref.slot_index,
            )

        try:
            shm = self._ensure_attached(ref)
        except FileNotFoundError:
            return DataPlaneReadResult(False, DATA_PLANE_REF_PLANE_MISMATCH)
        except AuthoritativeVisualDataPlaneError as exc:
            return DataPlaneReadResult(False, exc.code)

        slot_base = ref.slot_index * (
            ref.slot_header_size + ref.slot_capacity_bytes
        )
        payload_base = slot_base + ref.slot_header_size
        if payload_base + ref.payload_size > len(shm.buf):
            return DataPlaneReadResult(False, DATA_PLANE_REF_INVALID)

        before_commit, before_size = SLOT_HEADER_STRUCT.unpack_from(
            shm.buf,
            slot_base,
        )
        if not before_commit % 2 and not 0 < before_size <= ref.slot_capacity_bytes:
            return DataPlaneReadResult(False, DATA_PLANE_SLOT_INVALID)
        if before_commit % 2 or before_commit > ref.commit_sequence:
            return DataPlaneReadResult(
                False,
                DATA_PLANE_SLOT_STALE_OR_BUSY,
                payload_byte_size=ref.payload_size,
                commit_sequence=ref.commit_sequence,
                slot_index=ref.slot_index,
                contention=(SharedFrameReadContention.BUSY if before_commit % 2
                    else SharedFrameReadContention.OVERWRITTEN),
            )
        if before_commit != ref.commit_sequence or before_size != ref.payload_size:
            return DataPlaneReadResult(False, DATA_PLANE_SLOT_INVALID)

        view[: ref.payload_size] = shm.buf[
            payload_base : payload_base + ref.payload_size
        ]

        after_commit, after_size = SLOT_HEADER_STRUCT.unpack_from(
            shm.buf,
            slot_base,
        )
        if not after_commit % 2 and not 0 < after_size <= ref.slot_capacity_bytes:
            return DataPlaneReadResult(False, DATA_PLANE_SLOT_INVALID)
        if after_commit % 2 or after_commit > before_commit:
            return DataPlaneReadResult(
                False,
                DATA_PLANE_SLOT_STALE_OR_BUSY,
                payload_byte_size=ref.payload_size,
                commit_sequence=ref.commit_sequence,
                slot_index=ref.slot_index,
                contention=SharedFrameReadContention.CHANGED_DURING_COPY,
            )
        if after_commit != before_commit or after_size != before_size:
            return DataPlaneReadResult(False, DATA_PLANE_SLOT_INVALID)
        return DataPlaneReadResult(
            True,
            DATA_PLANE_READ_OK,
            payload_byte_size=ref.payload_size,
            commit_sequence=ref.commit_sequence,
            slot_index=ref.slot_index,
        )

    def close(self) -> None:
        with self._lock:
            shm = self._shm
            self._shm = None
            self._shm_name = ""
            self._plane_generation = ""
        if shm is not None:
            shm.close()


def authoritative_visual_data_plane_authority_facts() -> dict[str, Any]:
    return {
        "schema": AUTHORITATIVE_VISUAL_DATA_PLANE_SCHEMA,
        "contract": AUTHORITATIVE_VISUAL_DATA_PLANE_CONTRACT,
        "transport": SHARED_MEMORY_TRANSPORT,
        "slot_count": DEFAULT_SLOT_COUNT,
        "latest_only": True,
        "fixed_capacity": True,
        "double_buffer": True,
        "reusable_consumer_buffer": True,
        "torn_read_rejected": True,
        "frame_queue_depth": 0,
        "subscriber_queue_count": 0,
        "demand_driven": True,
        "no_pixel_copy_without_subscriber": True,
        "png_jpeg_encoding": False,
        "temporary_image_files": False,
        "json_or_base64_pixel_payload": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
        "gpu_zero_copy_future_compatible": True,
    }


__all__ = [
    "AUTHORITATIVE_VISUAL_DATA_PLANE_SCHEMA",
    "AUTHORITATIVE_VISUAL_DATA_PLANE_CONTRACT",
    "SHARED_MEMORY_TRANSPORT",
    "DEFAULT_SLOT_COUNT",
    "DEFAULT_SLOT_CAPACITY_BYTES",
    "SLOT_HEADER_SIZE",
    "DATA_PLANE_PUBLISHED",
    "DATA_PLANE_NO_CPU_PAYLOAD",
    "DATA_PLANE_PAYLOAD_TOO_LARGE",
    "DATA_PLANE_STALE_WRITER",
    "DATA_PLANE_NO_SUBSCRIBER",
    "DATA_PLANE_CLOSED",
    "DATA_PLANE_REF_INVALID",
    "DATA_PLANE_REF_PLANE_MISMATCH",
    "DATA_PLANE_TARGET_TOO_SMALL",
    "DATA_PLANE_SLOT_STALE_OR_BUSY",
    "DATA_PLANE_SLOT_INVALID",
    "SharedFrameReadContention",
    "DATA_PLANE_READ_OK",
    "AuthoritativeVisualDataPlaneError",
    "DataPlaneWriterToken",
    "SharedFramePayloadRef",
    "DataPlanePublishResult",
    "DataPlaneReadResult",
    "SharedLatestFrameDataPlane",
    "SharedLatestFrameReader",
    "authoritative_visual_data_plane_authority_facts",
]
