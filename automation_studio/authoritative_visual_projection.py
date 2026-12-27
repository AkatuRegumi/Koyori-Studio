from __future__ import annotations

"""Producer-neutral authoritative visual projection and subscription contract.

A0.1 introduces only the ownership/projection semantics needed by Gameplay Live
Canvas.  It does not capture frames, execute perception, create RuntimePlan or
Runner authority, dispatch input, schedule work, or transport raw pixel payloads.

Exactly one current writer may publish at a time.  Every writer acquisition gets
a new authority epoch.  Readers keep only a local cursor and always observe the
latest immutable projection; slow readers skip superseded frames instead of
creating queues.
"""

from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, Mapping


AUTHORITATIVE_VISUAL_PROJECTION_SCHEMA = "authoritative_visual_projection_v0_1"
AUTHORITATIVE_VISUAL_PROJECTION_CONTRACT = (
    "producer_neutral_single_writer_authority_epoch_latest_only_readonly_subscription_"
    "bounded_metadata_no_capture_no_runner_no_runtimeplan_no_input_no_scheduler_no_raw_pixels_v0_1"
)

VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION = "resident_observation"
VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN = "canonical_active_run"

VISUAL_PROJECTION_UPDATED = "UPDATED"
VISUAL_PROJECTION_UNCHANGED = "UNCHANGED"
VISUAL_PROJECTION_NO_FRAME = "NO_FRAME"
VISUAL_PROJECTION_HUB_CLOSED = "HUB_CLOSED"
VISUAL_PROJECTION_SUBSCRIPTION_CLOSED = "SUBSCRIPTION_CLOSED"

VISUAL_PUBLISH_ACCEPTED = "VISUAL_PUBLISH_ACCEPTED"
VISUAL_PUBLISH_HUB_CLOSED = "VISUAL_PUBLISH_HUB_CLOSED"
VISUAL_PUBLISH_NO_ACTIVE_AUTHORITY = "VISUAL_PUBLISH_NO_ACTIVE_AUTHORITY"
VISUAL_PUBLISH_STALE_AUTHORITY = "VISUAL_PUBLISH_STALE_AUTHORITY"

NowMonotonic = Callable[[], float]


class AuthoritativeVisualProjectionError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _require_nonempty(value: str, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise AuthoritativeVisualProjectionError(
            "AUTHORITATIVE_VISUAL_FIELD_REQUIRED", field
        )
    return text


def _tuple2(values: tuple[int, int] | list[int], field: str) -> tuple[int, int]:
    if not isinstance(values, (tuple, list)) or len(values) != 2:
        raise AuthoritativeVisualProjectionError(
            "AUTHORITATIVE_VISUAL_GEOMETRY_INVALID", field
        )
    result = tuple(int(value) for value in values)
    if result[0] <= 0 or result[1] <= 0:
        raise AuthoritativeVisualProjectionError(
            "AUTHORITATIVE_VISUAL_GEOMETRY_INVALID", field
        )
    return result  # type: ignore[return-value]


def _tuple4(
    values: tuple[int, int, int, int] | list[int],
    field: str,
) -> tuple[int, int, int, int]:
    if not isinstance(values, (tuple, list)) or len(values) != 4:
        raise AuthoritativeVisualProjectionError(
            "AUTHORITATIVE_VISUAL_GEOMETRY_INVALID", field
        )
    result = tuple(int(value) for value in values)
    if result[2] <= 0 or result[3] <= 0:
        raise AuthoritativeVisualProjectionError(
            "AUTHORITATIVE_VISUAL_GEOMETRY_INVALID", field
        )
    return result  # type: ignore[return-value]


@dataclass(frozen=True, slots=True)
class VisualAuthorityWriterToken:
    authority_epoch: int
    writer_id: str
    owner_kind: str
    owner_id: str
    source_session_id: str
    acquired_at_monotonic: float
    schema: str = AUTHORITATIVE_VISUAL_PROJECTION_SCHEMA
    contract: str = AUTHORITATIVE_VISUAL_PROJECTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "authority_epoch": int(self.authority_epoch),
            "writer_id": self.writer_id,
            "owner_kind": self.owner_kind,
            "owner_id": self.owner_id,
            "source_session_id": self.source_session_id,
            "acquired_at_monotonic": float(self.acquired_at_monotonic),
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "scheduler_authority": False,
        }


@dataclass(frozen=True, slots=True)
class VisualFrameDescriptor:
    """Producer-supplied immutable frame identity, never raw pixel ownership."""

    frame_id: str
    captured_at_monotonic: float
    backend_id: str
    backend_generation: int
    source_generation: int
    device_generation: int
    window_generation: int
    materialization_id: str
    coordinate_space: str
    capture_region: tuple[int, int, int, int]
    content_size: tuple[int, int]
    pixel_format: str
    payload_ref: str = ""
    payload_transport: str = ""
    payload_byte_size: int = 0
    product_window_target_profile_id: str = ""
    product_window_target_lease_id: str = ""
    product_binding_generation: int = 0
    product_window_generation: int = 0
    continuous_visual: bool = False

    def __post_init__(self) -> None:
        if type(self.continuous_visual) is not bool:
            raise AuthoritativeVisualProjectionError("AUTHORITATIVE_VISUAL_CONTINUOUS_BOOL_REQUIRED")
        object.__setattr__(self, "frame_id", _require_nonempty(self.frame_id, "frame_id"))
        if float(self.captured_at_monotonic) <= 0.0:
            raise AuthoritativeVisualProjectionError(
                "AUTHORITATIVE_VISUAL_CAPTURE_TIME_INVALID"
            )
        object.__setattr__(self, "backend_id", _require_nonempty(self.backend_id, "backend_id"))
        if int(self.backend_generation) < 0:
            raise AuthoritativeVisualProjectionError("AUTHORITATIVE_VISUAL_GENERATION_INVALID", "backend_generation")
        if int(self.source_generation) < 0:
            raise AuthoritativeVisualProjectionError("AUTHORITATIVE_VISUAL_GENERATION_INVALID", "source_generation")
        if int(self.device_generation) < 0:
            raise AuthoritativeVisualProjectionError("AUTHORITATIVE_VISUAL_GENERATION_INVALID", "device_generation")
        if int(self.window_generation) < 0:
            raise AuthoritativeVisualProjectionError("AUTHORITATIVE_VISUAL_GENERATION_INVALID", "window_generation")
        object.__setattr__(
            self,
            "coordinate_space",
            _require_nonempty(self.coordinate_space, "coordinate_space"),
        )
        object.__setattr__(
            self,
            "capture_region",
            _tuple4(self.capture_region, "capture_region"),
        )
        object.__setattr__(
            self,
            "content_size",
            _tuple2(self.content_size, "content_size"),
        )
        object.__setattr__(self, "pixel_format", _require_nonempty(self.pixel_format, "pixel_format"))
        if int(self.payload_byte_size) < 0:
            raise AuthoritativeVisualProjectionError(
                "AUTHORITATIVE_VISUAL_PAYLOAD_SIZE_INVALID"
            )


@dataclass(frozen=True, slots=True)
class AuthoritativeVisualFrameProjection:
    authority_epoch: int
    publication_sequence: int
    owner_kind: str
    owner_id: str
    source_session_id: str
    frame: VisualFrameDescriptor
    published_at_monotonic: float
    schema: str = AUTHORITATIVE_VISUAL_PROJECTION_SCHEMA
    contract: str = AUTHORITATIVE_VISUAL_PROJECTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        frame = self.frame
        return {
            "schema": self.schema,
            "contract": self.contract,
            "authority_epoch": int(self.authority_epoch),
            "publication_sequence": int(self.publication_sequence),
            "owner_kind": self.owner_kind,
            "owner_id": self.owner_id,
            "source_session_id": self.source_session_id,
            "published_at_monotonic": float(self.published_at_monotonic),
            "frame": {
                "frame_id": frame.frame_id,
                "captured_at_monotonic": float(frame.captured_at_monotonic),
                "backend_id": frame.backend_id,
                "backend_generation": int(frame.backend_generation),
                "source_generation": int(frame.source_generation),
                "device_generation": int(frame.device_generation),
                "window_generation": int(frame.window_generation),
                "materialization_id": frame.materialization_id,
                "coordinate_space": frame.coordinate_space,
                "capture_region": list(frame.capture_region),
                "content_size": list(frame.content_size),
                "pixel_format": frame.pixel_format,
                "payload_ref": frame.payload_ref,
                "payload_transport": frame.payload_transport,
                "payload_byte_size": int(frame.payload_byte_size),
                "continuous_visual": frame.continuous_visual,
                "metadata": {
                    "continuous_visual": frame.continuous_visual,
                    "product_window_target_profile_id": frame.product_window_target_profile_id,
                    "product_window_target_lease_id": frame.product_window_target_lease_id,
                    "product_binding_generation": int(frame.product_binding_generation),
                    "product_window_generation": int(frame.product_window_generation),
                },
            },
            "raw_pixel_payload_embedded": False,
            "framelease_owned": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "scheduler_authority": False,
        }


@dataclass(frozen=True, slots=True)
class AuthoritativeVisualPublishResult:
    accepted: bool
    reason: str
    authority_epoch: int
    publication_sequence: int
    projection: AuthoritativeVisualFrameProjection | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": bool(self.accepted),
            "reason": self.reason,
            "authority_epoch": int(self.authority_epoch),
            "publication_sequence": int(self.publication_sequence),
            "projection": self.projection.to_dict() if self.projection is not None else {},
        }


@dataclass(frozen=True, slots=True)
class AuthoritativeVisualPollResult:
    status: str
    authority_changed: bool
    skipped_publications: int
    projection: AuthoritativeVisualFrameProjection | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "authority_changed": bool(self.authority_changed),
            "skipped_publications": int(self.skipped_publications),
            "projection": self.projection.to_dict() if self.projection is not None else {},
        }


class AuthoritativeVisualProjectionHub:
    """Single-writer, latest-only projection hub with no producer authority."""

    def __init__(self, *, now_monotonic: NowMonotonic | None = None) -> None:
        self._lock = threading.RLock()
        self._now_monotonic = now_monotonic or time.monotonic
        self._closed = False
        self._authority_epoch = 0
        self._publication_sequence = 0
        self._active_writer: VisualAuthorityWriterToken | None = None
        self._latest: AuthoritativeVisualFrameProjection | None = None
        self._publish_count = 0
        self._rejected_publish_count = 0
        self._writer_acquire_count = 0
        self._writer_release_count = 0

    @staticmethod
    def _same_writer(
        left: VisualAuthorityWriterToken | None,
        right: VisualAuthorityWriterToken | None,
    ) -> bool:
        return bool(
            left is not None
            and right is not None
            and int(left.authority_epoch) == int(right.authority_epoch)
            and left.writer_id == right.writer_id
            and left.owner_kind == right.owner_kind
            and left.owner_id == right.owner_id
            and left.source_session_id == right.source_session_id
        )

    def acquire_writer(
        self,
        *,
        owner_kind: str,
        owner_id: str,
        source_session_id: str = "",
    ) -> VisualAuthorityWriterToken:
        owner_kind = _require_nonempty(owner_kind, "owner_kind")
        owner_id = _require_nonempty(owner_id, "owner_id")
        with self._lock:
            if self._closed:
                raise AuthoritativeVisualProjectionError(
                    "AUTHORITATIVE_VISUAL_HUB_CLOSED"
                )
            if self._active_writer is not None:
                raise AuthoritativeVisualProjectionError(
                    "AUTHORITATIVE_VISUAL_AUTHORITY_ALREADY_OWNED",
                    f"{self._active_writer.owner_kind}:{self._active_writer.owner_id}",
                )
            self._authority_epoch += 1
            epoch = int(self._authority_epoch)
            writer = VisualAuthorityWriterToken(
                authority_epoch=epoch,
                writer_id=f"visual-writer-{epoch}",
                owner_kind=owner_kind,
                owner_id=owner_id,
                source_session_id=str(source_session_id or ""),
                acquired_at_monotonic=float(self._now_monotonic()),
            )
            self._active_writer = writer
            # A new epoch must never inherit the previous owner's last frame.
            self._latest = None
            self._writer_acquire_count += 1
            return writer

    def release_writer(
        self,
        writer: VisualAuthorityWriterToken,
        *,
        reason: str = "authority_released",
    ) -> dict[str, Any]:
        with self._lock:
            if not self._same_writer(self._active_writer, writer):
                return {
                    "released": False,
                    "reason": "AUTHORITATIVE_VISUAL_STALE_WRITER_RELEASE",
                    "requested_reason": str(reason or ""),
                    "authority_epoch": int(self._authority_epoch),
                }
            self._active_writer = None
            # Clear the frame at the ownership boundary. Consumers may retain
            # their immutable local copy, but the hub no longer presents it as
            # current authority.
            self._latest = None
            self._writer_release_count += 1
            return {
                "released": True,
                "reason": str(reason or "authority_released"),
                "authority_epoch": int(writer.authority_epoch),
            }

    def publish(
        self,
        writer: VisualAuthorityWriterToken,
        frame: VisualFrameDescriptor,
    ) -> AuthoritativeVisualPublishResult:
        with self._lock:
            if self._closed:
                self._rejected_publish_count += 1
                return AuthoritativeVisualPublishResult(
                    False,
                    VISUAL_PUBLISH_HUB_CLOSED,
                    int(self._authority_epoch),
                    int(self._publication_sequence),
                    None,
                )
            if self._active_writer is None:
                self._rejected_publish_count += 1
                return AuthoritativeVisualPublishResult(
                    False,
                    VISUAL_PUBLISH_NO_ACTIVE_AUTHORITY,
                    int(self._authority_epoch),
                    int(self._publication_sequence),
                    None,
                )
            if not self._same_writer(self._active_writer, writer):
                self._rejected_publish_count += 1
                return AuthoritativeVisualPublishResult(
                    False,
                    VISUAL_PUBLISH_STALE_AUTHORITY,
                    int(self._authority_epoch),
                    int(self._publication_sequence),
                    None,
                )
            self._publication_sequence += 1
            projection = AuthoritativeVisualFrameProjection(
                authority_epoch=int(writer.authority_epoch),
                publication_sequence=int(self._publication_sequence),
                owner_kind=writer.owner_kind,
                owner_id=writer.owner_id,
                source_session_id=writer.source_session_id,
                frame=frame,
                published_at_monotonic=float(self._now_monotonic()),
            )
            # Latest-only: assignment replaces the sole retained projection.
            self._latest = projection
            self._publish_count += 1
            return AuthoritativeVisualPublishResult(
                True,
                VISUAL_PUBLISH_ACCEPTED,
                int(writer.authority_epoch),
                int(self._publication_sequence),
                projection,
            )

    def subscribe(self, consumer_id: str) -> "AuthoritativeVisualSubscription":
        return AuthoritativeVisualSubscription(
            self,
            consumer_id=_require_nonempty(consumer_id, "consumer_id"),
        )

    def latest(self) -> AuthoritativeVisualFrameProjection | None:
        with self._lock:
            return self._latest

    def _poll(
        self,
        *,
        last_authority_epoch: int,
        last_publication_sequence: int,
    ) -> AuthoritativeVisualPollResult:
        with self._lock:
            if self._closed:
                return AuthoritativeVisualPollResult(
                    VISUAL_PROJECTION_HUB_CLOSED,
                    False,
                    0,
                    None,
                )
            current = self._latest
            if self._active_writer is None or current is None:
                return AuthoritativeVisualPollResult(
                    VISUAL_PROJECTION_NO_FRAME,
                    False,
                    0,
                    None,
                )
            if int(current.publication_sequence) == int(last_publication_sequence):
                return AuthoritativeVisualPollResult(
                    VISUAL_PROJECTION_UNCHANGED,
                    False,
                    0,
                    current,
                )
            authority_changed = bool(
                int(last_authority_epoch) > 0
                and int(current.authority_epoch) != int(last_authority_epoch)
            )
            skipped = 0
            if (
                not authority_changed
                and int(last_publication_sequence) > 0
                and int(current.publication_sequence) > int(last_publication_sequence)
            ):
                skipped = max(
                    0,
                    int(current.publication_sequence)
                    - int(last_publication_sequence)
                    - 1,
                )
            return AuthoritativeVisualPollResult(
                VISUAL_PROJECTION_UPDATED,
                authority_changed,
                skipped,
                current,
            )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            writer = self._active_writer
            latest = self._latest
            return {
                "schema": AUTHORITATIVE_VISUAL_PROJECTION_SCHEMA,
                "contract": AUTHORITATIVE_VISUAL_PROJECTION_CONTRACT,
                "closed": bool(self._closed),
                "authority_epoch": int(self._authority_epoch),
                "publication_sequence": int(self._publication_sequence),
                "active_writer": writer.to_dict() if writer is not None else {},
                "latest_projection": latest.to_dict() if latest is not None else {},
                "retained_projection_count": 1 if latest is not None else 0,
                "retained_frame_queue_depth": 0,
                "subscriber_queue_count": 0,
                "writer_acquire_count": int(self._writer_acquire_count),
                "writer_release_count": int(self._writer_release_count),
                "publish_count": int(self._publish_count),
                "rejected_publish_count": int(self._rejected_publish_count),
                "single_writer": True,
                "latest_only": True,
                "slow_consumer_drop_old": True,
                "raw_pixel_payload_retained": False,
                "capture_authority": False,
                "runner_authority": False,
                "runtime_plan_authority": False,
                "input_authority": False,
                "scheduler_authority": False,
            }

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._active_writer = None
            self._latest = None


class AuthoritativeVisualSubscription:
    """Consumer-local cursor. The hub retains no per-subscriber frame queue."""

    def __init__(
        self,
        hub: AuthoritativeVisualProjectionHub,
        *,
        consumer_id: str,
    ) -> None:
        self._hub = hub
        self.consumer_id = str(consumer_id)
        self._lock = threading.RLock()
        self._closed = False
        self._last_authority_epoch = 0
        self._last_publication_sequence = 0

    def poll_latest(self) -> AuthoritativeVisualPollResult:
        with self._lock:
            if self._closed:
                return AuthoritativeVisualPollResult(
                    VISUAL_PROJECTION_SUBSCRIPTION_CLOSED,
                    False,
                    0,
                    None,
                )
            result = self._hub._poll(
                last_authority_epoch=self._last_authority_epoch,
                last_publication_sequence=self._last_publication_sequence,
            )
            if result.status == VISUAL_PROJECTION_UPDATED and result.projection is not None:
                self._last_authority_epoch = int(result.projection.authority_epoch)
                self._last_publication_sequence = int(result.projection.publication_sequence)
            return result

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "consumer_id": self.consumer_id,
                "closed": bool(self._closed),
                "last_authority_epoch": int(self._last_authority_epoch),
                "last_publication_sequence": int(self._last_publication_sequence),
                "owns_capture": False,
                "owns_framelease": False,
                "owns_runner": False,
                "owns_input": False,
                "owns_scheduler": False,
                "retained_frame_queue_depth": 0,
            }


def project_scene_visual_identity_match(
    projection: AuthoritativeVisualFrameProjection | None,
    scene_state: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Compare a projected visual frame with canonical SceneState provenance."""

    if projection is None or not isinstance(scene_state, Mapping):
        return {
            "matched": False,
            "checks": {},
            "reason": "VISUAL_SCENE_IDENTITY_UNAVAILABLE",
        }
    scene = dict(scene_state)
    perception_raw = scene.get("perception")
    perception = dict(perception_raw) if isinstance(perception_raw, Mapping) else {}
    manifest_raw = perception.get("frame_manifest")
    manifest = dict(manifest_raw) if isinstance(manifest_raw, Mapping) else {}
    frame = projection.frame

    scene_frame_id = str(scene.get("frame_id", "") or manifest.get("frame_id", "") or "")
    checks: dict[str, bool] = {
        "frame_id": bool(scene_frame_id and scene_frame_id == frame.frame_id),
    }
    expected = {
        "backend_id": frame.backend_id,
        "backend_generation": frame.backend_generation,
        "source_generation": frame.source_generation,
        "device_generation": frame.device_generation,
        "window_generation": frame.window_generation,
        "materialization_id": frame.materialization_id,
        "coordinate_space": frame.coordinate_space,
    }
    for key, value in expected.items():
        if value in ("", 0) and key in {"materialization_id"}:
            continue
        checks[key] = bool(
            key in manifest and str(manifest.get(key)) == str(value)
        )
    matched = bool(checks) and all(checks.values())
    return {
        "matched": matched,
        "checks": checks,
        "reason": "VISUAL_SCENE_IDENTITY_MATCH" if matched else "VISUAL_SCENE_IDENTITY_MISMATCH",
        "authority_epoch": int(projection.authority_epoch),
        "publication_sequence": int(projection.publication_sequence),
    }


def authoritative_visual_projection_authority_facts() -> dict[str, Any]:
    return {
        "schema": AUTHORITATIVE_VISUAL_PROJECTION_SCHEMA,
        "contract": AUTHORITATIVE_VISUAL_PROJECTION_CONTRACT,
        "producer_neutral": True,
        "single_writer": True,
        "authority_epoch": True,
        "latest_only": True,
        "slow_consumer_drop_old": True,
        "bounded_retained_projection_count": 1,
        "subscriber_queue_count": 0,
        "raw_pixel_transport_owned": False,
        "raw_pixel_payload_embedded": False,
        "capture_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
        "model_authority": False,
    }


__all__ = [
    "AUTHORITATIVE_VISUAL_PROJECTION_SCHEMA",
    "AUTHORITATIVE_VISUAL_PROJECTION_CONTRACT",
    "VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION",
    "VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN",
    "VISUAL_PROJECTION_UPDATED",
    "VISUAL_PROJECTION_UNCHANGED",
    "VISUAL_PROJECTION_NO_FRAME",
    "VISUAL_PROJECTION_HUB_CLOSED",
    "VISUAL_PROJECTION_SUBSCRIPTION_CLOSED",
    "VISUAL_PUBLISH_ACCEPTED",
    "VISUAL_PUBLISH_HUB_CLOSED",
    "VISUAL_PUBLISH_NO_ACTIVE_AUTHORITY",
    "VISUAL_PUBLISH_STALE_AUTHORITY",
    "AuthoritativeVisualProjectionError",
    "VisualAuthorityWriterToken",
    "VisualFrameDescriptor",
    "AuthoritativeVisualFrameProjection",
    "AuthoritativeVisualPublishResult",
    "AuthoritativeVisualPollResult",
    "AuthoritativeVisualProjectionHub",
    "AuthoritativeVisualSubscription",
    "project_scene_visual_identity_match",
    "authoritative_visual_projection_authority_facts",
]
