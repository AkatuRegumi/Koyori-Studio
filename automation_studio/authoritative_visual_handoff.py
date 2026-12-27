from __future__ import annotations

"""A0.2 producer adapters and explicit Resident/run visual-authority handoff.

This module never captures a frame and never owns Runner, RuntimePlan, input,
model or scheduler authority.  It only adapts already-produced frame manifests
from the current Resident observation lifetime or the canonical active run into
A0.1's producer-neutral authoritative visual projection hub.

The ownership sequence is intentionally strict:

Resident observation -> release -> canonical active run -> release -> Resident.

A stale callback from an older producer epoch may never publish into a newer
authority epoch.
"""

from dataclasses import dataclass
import threading
from typing import Any, Callable, Mapping

from automation_studio.authoritative_visual_data_plane import (
    DataPlaneWriterToken,
    SharedLatestFrameDataPlane,
)
from automation_studio.framebus_latest_only import FrameSnapshot
from automation_studio.authoritative_visual_projection import (
    VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
    VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
    AuthoritativeVisualProjectionError,
    AuthoritativeVisualProjectionHub,
    AuthoritativeVisualPublishResult,
    VisualAuthorityWriterToken,
    VisualFrameDescriptor,
)


AUTHORITATIVE_VISUAL_HANDOFF_SCHEMA = "authoritative_visual_handoff_v0_1"
AUTHORITATIVE_VISUAL_HANDOFF_CONTRACT = (
    "resident_observation_then_canonical_active_run_then_resident_single_writer_"
    "authority_epoch_handoff_manifest_projection_only_no_second_capture_no_runner_"
    "no_runtimeplan_no_input_no_scheduler_no_raw_pixels_v0_1"
)

HANDOFF_RESIDENT_PUBLISHED = "HANDOFF_RESIDENT_PUBLISHED"
HANDOFF_ACTIVE_RUN_PUBLISHED = "HANDOFF_ACTIVE_RUN_PUBLISHED"
HANDOFF_CAPTURE_EVENT_IGNORED = "HANDOFF_CAPTURE_EVENT_IGNORED"
HANDOFF_FRAME_MANIFEST_UNAVAILABLE = "HANDOFF_FRAME_MANIFEST_UNAVAILABLE"
HANDOFF_RESIDENT_DEFERRED_ACTIVE_RUN = "HANDOFF_RESIDENT_DEFERRED_ACTIVE_RUN"
HANDOFF_ACTIVE_RUN_NOT_CURRENT = "HANDOFF_ACTIVE_RUN_NOT_CURRENT"
HANDOFF_ACTIVE_RUN_RELEASED = "HANDOFF_ACTIVE_RUN_RELEASED"
HANDOFF_RESIDENT_RELEASED = "HANDOFF_RESIDENT_RELEASED"

CaptureDiagnosticsObserver = Callable[[Mapping[str, Any]], Any]


@dataclass(frozen=True, slots=True)
class VisualHandoffResult:
    accepted: bool
    reason: str
    authority_epoch: int
    publication_sequence: int
    owner_kind: str = ""
    owner_id: str = ""
    frame_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_VISUAL_HANDOFF_SCHEMA,
            "contract": AUTHORITATIVE_VISUAL_HANDOFF_CONTRACT,
            "accepted": bool(self.accepted),
            "reason": self.reason,
            "authority_epoch": int(self.authority_epoch),
            "publication_sequence": int(self.publication_sequence),
            "owner_kind": self.owner_kind,
            "owner_id": self.owner_id,
            "frame_id": self.frame_id,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "scheduler_authority": False,
            "raw_pixel_payload": False,
        }


def _manifest_from_scene_state(scene_state: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(scene_state, Mapping):
        return {}
    scene = dict(scene_state)
    perception_raw = scene.get("perception")
    perception = dict(perception_raw) if isinstance(perception_raw, Mapping) else {}
    manifest_raw = perception.get("frame_manifest")
    return dict(manifest_raw) if isinstance(manifest_raw, Mapping) else {}


def _manifest_from_capture_event(event: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(event, Mapping):
        return {}
    raw = event.get("frame_manifest")
    return dict(raw) if isinstance(raw, Mapping) else {}


def _int_pair(value: Any) -> tuple[int, int]:
    try:
        values = tuple(int(item) for item in value)
    except Exception:
        return (0, 0)
    return values if len(values) == 2 else (0, 0)


def _int_quad(value: Any) -> tuple[int, int, int, int]:
    try:
        values = tuple(int(item) for item in value)
    except Exception:
        return (0, 0, 0, 0)
    return values if len(values) == 4 else (0, 0, 0, 0)


def frame_descriptor_from_manifest(
    manifest: Mapping[str, Any],
) -> VisualFrameDescriptor:
    """Adapt one canonical frame manifest without owning its payload."""

    payload = dict(manifest or {})
    metadata_raw = payload.get("metadata")
    metadata = dict(metadata_raw) if isinstance(metadata_raw, Mapping) else {}
    return VisualFrameDescriptor(
        frame_id=str(payload.get("frame_id", "") or ""),
        captured_at_monotonic=float(payload.get("captured_at_monotonic", 0.0) or 0.0),
        backend_id=str(payload.get("backend_id", "") or ""),
        backend_generation=int(payload.get("backend_generation", 0) or 0),
        source_generation=int(payload.get("source_generation", 0) or 0),
        device_generation=int(payload.get("device_generation", 0) or 0),
        window_generation=int(payload.get("window_generation", 0) or 0),
        materialization_id=str(payload.get("materialization_id", "") or ""),
        coordinate_space=str(payload.get("coordinate_space", "") or ""),
        capture_region=_int_quad(payload.get("capture_region", ())),
        content_size=_int_pair(payload.get("content_size", ())),
        pixel_format=str(payload.get("pixel_format", "") or ""),
        product_window_target_profile_id=str(metadata.get("product_window_target_profile_id", "") or ""),
        product_window_target_lease_id=str(metadata.get("product_window_target_lease_id", "") or ""),
        product_binding_generation=int(metadata.get("product_binding_generation", 0) or 0),
        product_window_generation=int(metadata.get("product_window_generation", 0) or 0),
        # Typed Capture Owner provenance, never inferred from provider metadata.
        continuous_visual=payload.get("continuous_visual", False),
        # A0.3 binds only an opaque fixed-capacity shared-memory ref.
        # The projection still owns no pixel bytes or transport lifetime.
        payload_ref=str(payload.get("payload_ref", "") or ""),
        payload_transport=str(payload.get("payload_transport", "") or ""),
        payload_byte_size=int(
            payload.get(
                "payload_byte_size",
                payload.get("byte_size", metadata.get("byte_size", 0)),
            )
            or 0
        ),
    )


class AuthoritativeVisualHandoffCoordinator:
    """Own only the visual projection writer tokens and their handoff order."""

    def __init__(
        self,
        *,
        hub: AuthoritativeVisualProjectionHub | None = None,
        data_plane: SharedLatestFrameDataPlane | None = None,
        resident_owner_id: str = "resident",
    ) -> None:
        self._lock = threading.RLock()
        self._scene_changed = threading.Condition(self._lock)
        self.hub = hub or AuthoritativeVisualProjectionHub()
        self.data_plane = data_plane or SharedLatestFrameDataPlane()
        self._resident_owner_id = str(resident_owner_id or "resident")
        self._resident_writer: VisualAuthorityWriterToken | None = None
        self._resident_data_writer: DataPlaneWriterToken | None = None
        self._active_run_writer: VisualAuthorityWriterToken | None = None
        self._active_run_data_writer: DataPlaneWriterToken | None = None
        self._active_run_id = ""
        self._resident_projection_allowed = True
        self._latest_scene_state: dict[str, Any] = {}
        self._latest_scene_state_owner_kind = ""
        self._latest_scene_state_owner_id = ""
        self._latest_scene_state_revision = 0
        self._last_result: dict[str, Any] = {}

    @staticmethod
    def _projection_result(
        published: AuthoritativeVisualPublishResult,
        *,
        reason: str,
        owner_kind: str,
        owner_id: str,
        frame_id: str,
    ) -> VisualHandoffResult:
        return VisualHandoffResult(
            accepted=bool(published.accepted),
            reason=(reason if published.accepted else str(published.reason or reason)),
            authority_epoch=int(published.authority_epoch),
            publication_sequence=int(published.publication_sequence),
            owner_kind=owner_kind,
            owner_id=owner_id,
            frame_id=frame_id,
        )

    def _record(self, result: VisualHandoffResult) -> VisualHandoffResult:
        self._last_result = result.to_dict()
        return result

    def _clear_scene_state_locked(self) -> None:
        self._latest_scene_state = {}
        self._latest_scene_state_owner_kind = ""
        self._latest_scene_state_owner_id = ""
        self._latest_scene_state_revision += 1
        self._scene_changed.notify_all()

    def _deactivate_resident_writer_locked(self, *, reason: str) -> None:
        if self._latest_scene_state_owner_kind == VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION:
            self._clear_scene_state_locked()
        if self._resident_data_writer is not None:
            self.data_plane.deactivate_writer(self._resident_data_writer)
            self._resident_data_writer = None
        if self._resident_writer is not None:
            self.hub.release_writer(self._resident_writer, reason=reason)
            self._resident_writer = None

    def _deactivate_active_run_writer_locked(self, *, reason: str) -> dict[str, Any]:
        writer = self._active_run_writer
        if writer is None:
            return {}
        if self._latest_scene_state_owner_kind == VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN:
            self._clear_scene_state_locked()
        if self._active_run_data_writer is not None:
            self.data_plane.deactivate_writer(self._active_run_data_writer)
            self._active_run_data_writer = None
        release = self.hub.release_writer(writer, reason=reason)
        self._active_run_writer = None
        self._active_run_id = ""
        return dict(release)

    def _ensure_resident_writer(
        self,
        *,
        source_session_id: str,
    ) -> VisualAuthorityWriterToken:
        if not self._resident_projection_allowed:
            raise AuthoritativeVisualProjectionError(
                "AUTHORITATIVE_VISUAL_RESIDENT_PROJECTION_SUSPENDED"
            )
        current = self._resident_writer
        if (
            current is not None
            and current.source_session_id == str(source_session_id or "")
        ):
            return current
        if current is not None:
            self._deactivate_resident_writer_locked(
                reason="resident_observation_session_changed"
            )
        writer = self.hub.acquire_writer(
            owner_kind=VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
            owner_id=self._resident_owner_id,
            source_session_id=str(source_session_id or ""),
        )
        try:
            data_writer = self.data_plane.activate_writer(
                authority_epoch=writer.authority_epoch,
                writer_id=writer.writer_id,
            )
        except Exception:
            self.hub.release_writer(
                writer,
                reason="resident_data_plane_writer_activation_failed",
            )
            raise
        self._resident_writer = writer
        self._resident_data_writer = data_writer
        return writer

    def suspend_resident_projection(
        self,
        *,
        reason: str = "resident_visual_projection_suspended",
    ) -> dict[str, Any]:
        with self._lock:
            self._resident_projection_allowed = False
            self._deactivate_resident_writer_locked(reason=reason)
            return self.snapshot()

    def resume_resident_projection(self) -> dict[str, Any]:
        with self._lock:
            if self._active_run_writer is not None:
                # Presentation state must never make a valid product operation
                # fail. Keep Resident projection suspended until run release.
                return self.snapshot()
            self._resident_projection_allowed = True
            return self.snapshot()

    def subscribe_frame_data_plane(self, consumer_id: str) -> dict[str, Any]:
        """Register one read-only visual consumer without creating capture work."""

        return self.data_plane.subscribe(consumer_id)

    def unsubscribe_frame_data_plane(self, consumer_id: str) -> dict[str, Any]:
        """Remove one visual consumer; producer/capture lifetime is unaffected."""

        return self.data_plane.unsubscribe(consumer_id)

    def frame_data_plane_publisher_for_resident_session(
        self,
        source_session_id: str,
    ) -> Callable[[FrameSnapshot], Mapping[str, Any]]:
        normalized_session_id = str(source_session_id or "")

        def publish(frame: FrameSnapshot) -> Mapping[str, Any]:
            with self._lock:
                if (
                    not self._resident_projection_allowed
                    or self._active_run_writer is not None
                ):
                    return {
                        "accepted": False,
                        "reason": HANDOFF_RESIDENT_DEFERRED_ACTIVE_RUN,
                    }
                try:
                    self._ensure_resident_writer(
                        source_session_id=normalized_session_id
                    )
                except AuthoritativeVisualProjectionError as exc:
                    return {"accepted": False, "reason": exc.code}
                token = self._resident_data_writer
                if token is None:
                    return {
                        "accepted": False,
                        "reason": "DATA_PLANE_RESIDENT_WRITER_UNAVAILABLE",
                    }
                plane = self.data_plane.publish_frame(token, frame).to_dict()
                if plane.get("accepted") is True and frame.continuous_visual:
                    # Pixels and descriptor share this exact capture, under the
                    # existing exclusive writer. SceneState is NOT synthesized.
                    manifest = frame.manifest()
                    for key in ("payload_ref", "payload_transport", "payload_byte_size"):
                        if key in plane:
                            manifest[key] = plane[key]
                    try:
                        published = self.hub.publish(
                            self._resident_writer, frame_descriptor_from_manifest(manifest),
                        )
                        plane["descriptor_published"] = published.accepted
                        plane["descriptor_reason"] = published.reason
                    except Exception as exc:
                        # Pixel publication and descriptor publication are separate facts.
                        plane["descriptor_published"] = False
                        plane["descriptor_reason"] = f"{type(exc).__name__}:{exc}"
                return plane

        return publish

    def frame_data_plane_publisher_for_run(
        self,
        run_id: str,
    ) -> Callable[[FrameSnapshot], Mapping[str, Any]]:
        normalized_run_id = str(run_id or "")

        def publish(frame: FrameSnapshot) -> Mapping[str, Any]:
            with self._lock:
                if (
                    self._active_run_writer is None
                    or self._active_run_id != normalized_run_id
                    or self._active_run_data_writer is None
                ):
                    return {
                        "accepted": False,
                        "reason": HANDOFF_ACTIVE_RUN_NOT_CURRENT,
                    }
                return self.data_plane.publish_frame(
                    self._active_run_data_writer,
                    frame,
                ).to_dict()

        return publish

    def publish_resident_scene_state(
        self,
        scene_state: Mapping[str, Any],
        source_session_id: str,
    ) -> VisualHandoffResult:
        """Project a Resident-produced SceneState frame manifest.

        This method does not trigger observation or capture. It is called only
        after the Resident observation authority already produced the scene.
        """

        with self._lock:
            if self._active_run_writer is not None:
                snapshot = self.hub.snapshot()
                return self._record(
                    VisualHandoffResult(
                        False,
                        HANDOFF_RESIDENT_DEFERRED_ACTIVE_RUN,
                        int(snapshot.get("authority_epoch", 0) or 0),
                        int(snapshot.get("publication_sequence", 0) or 0),
                        VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
                        self._resident_owner_id,
                        "",
                    )
                )
            manifest = _manifest_from_scene_state(scene_state)
            if not manifest:
                snapshot = self.hub.snapshot()
                return self._record(
                    VisualHandoffResult(
                        False,
                        HANDOFF_FRAME_MANIFEST_UNAVAILABLE,
                        int(snapshot.get("authority_epoch", 0) or 0),
                        int(snapshot.get("publication_sequence", 0) or 0),
                        VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
                        self._resident_owner_id,
                        "",
                    )
                )
            try:
                descriptor = frame_descriptor_from_manifest(manifest)
                writer = self._ensure_resident_writer(
                    source_session_id=str(source_session_id or "")
                )
                current = self.hub.snapshot()
                latest = dict(dict(current.get("latest_projection", {}) or {}).get("frame", {}) or {})
                if (descriptor.continuous_visual
                    or (latest.get("continuous_visual") is True
                        and descriptor.captured_at_monotonic <= float(latest.get("captured_at_monotonic", 0)))):
                    # A slow observer may finish after several newer captures.
                    # Keep its truthful timestamp/frame identity for overlays;
                    # never republish it over the latest continuous pixels.
                    compatible = bool(latest) and all(latest.get(key) == getattr(descriptor, key)
                        for key in ("backend_id", "backend_generation", "source_generation",
                                    "device_generation", "window_generation", "materialization_id"))
                    compatible = compatible and all(dict(latest.get("metadata", {}) or {}).get(key) == getattr(descriptor, key)
                        for key in ("product_window_target_profile_id", "product_window_target_lease_id",
                                    "product_binding_generation", "product_window_generation"))
                    if compatible:
                        self._latest_scene_state = dict(scene_state or {})
                        self._latest_scene_state_owner_kind = VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION
                        self._latest_scene_state_owner_id = self._resident_owner_id
                        self._latest_scene_state_revision += 1
                    return self._record(VisualHandoffResult(
                        compatible, "RESIDENT_SCENE_STATE_SEPARATE_VISUAL_CADENCE",
                        int(current.get("authority_epoch", 0)), int(current.get("publication_sequence", 0)),
                        VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION, self._resident_owner_id, descriptor.frame_id,
                    ))
                published = self.hub.publish(writer, descriptor)
            except AuthoritativeVisualProjectionError as exc:
                snapshot = self.hub.snapshot()
                return self._record(
                    VisualHandoffResult(
                        False,
                        exc.code,
                        int(snapshot.get("authority_epoch", 0) or 0),
                        int(snapshot.get("publication_sequence", 0) or 0),
                        VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
                        self._resident_owner_id,
                        str(manifest.get("frame_id", "") or ""),
                    )
                )
            result = self._projection_result(
                published,
                reason=HANDOFF_RESIDENT_PUBLISHED,
                owner_kind=VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
                owner_id=self._resident_owner_id,
                frame_id=descriptor.frame_id,
            )
            if result.accepted:
                self._latest_scene_state = dict(scene_state or {})
                self._latest_scene_state_owner_kind = (
                    VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION
                )
                self._latest_scene_state_owner_id = self._resident_owner_id
                self._latest_scene_state_revision += 1
            return self._record(result)

    def handoff_to_active_run(self, run_id: str) -> dict[str, Any]:
        """Move projection ownership only after Resident capture was quiesced."""

        normalized_run_id = str(run_id or "").strip()
        if not normalized_run_id:
            raise AuthoritativeVisualProjectionError(
                "AUTHORITATIVE_VISUAL_FIELD_REQUIRED",
                "run_id",
            )
        with self._lock:
            if self._active_run_writer is not None:
                if self._active_run_id == normalized_run_id:
                    return self.snapshot()
                raise AuthoritativeVisualProjectionError(
                    "AUTHORITATIVE_VISUAL_ACTIVE_RUN_ALREADY_OWNED",
                    self._active_run_id,
                )
            self._resident_projection_allowed = False
            self._deactivate_resident_writer_locked(
                reason="resident_yield_to_canonical_active_run"
            )
            writer = self.hub.acquire_writer(
                owner_kind=VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
                owner_id=normalized_run_id,
                source_session_id=normalized_run_id,
            )
            try:
                data_writer = self.data_plane.activate_writer(
                    authority_epoch=writer.authority_epoch,
                    writer_id=writer.writer_id,
                )
            except Exception:
                self.hub.release_writer(
                    writer,
                    reason="active_run_data_plane_writer_activation_failed",
                )
                raise
            self._active_run_writer = writer
            self._active_run_data_writer = data_writer
            self._active_run_id = normalized_run_id
            return self.snapshot()

    def publish_active_run_capture_event(
        self,
        run_id: str,
        event: Mapping[str, Any],
    ) -> VisualHandoffResult:
        """Project one already-produced canonical capture event."""

        normalized_run_id = str(run_id or "").strip()
        with self._lock:
            writer = self._active_run_writer
            if (
                writer is None
                or self._active_run_id != normalized_run_id
            ):
                snapshot = self.hub.snapshot()
                return self._record(
                    VisualHandoffResult(
                        False,
                        HANDOFF_ACTIVE_RUN_NOT_CURRENT,
                        int(snapshot.get("authority_epoch", 0) or 0),
                        int(snapshot.get("publication_sequence", 0) or 0),
                        VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
                        normalized_run_id,
                        "",
                    )
                )
            event_map = dict(event or {})
            if str(event_map.get("event", "") or "") != "frame_published":
                snapshot = self.hub.snapshot()
                return self._record(
                    VisualHandoffResult(
                        False,
                        HANDOFF_CAPTURE_EVENT_IGNORED,
                        int(snapshot.get("authority_epoch", 0) or 0),
                        int(snapshot.get("publication_sequence", 0) or 0),
                        VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
                        normalized_run_id,
                        "",
                    )
                )
            manifest = _manifest_from_capture_event(event_map)
            if not manifest:
                snapshot = self.hub.snapshot()
                return self._record(
                    VisualHandoffResult(
                        False,
                        HANDOFF_FRAME_MANIFEST_UNAVAILABLE,
                        int(snapshot.get("authority_epoch", 0) or 0),
                        int(snapshot.get("publication_sequence", 0) or 0),
                        VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
                        normalized_run_id,
                        "",
                    )
                )
            try:
                descriptor = frame_descriptor_from_manifest(manifest)
                published = self.hub.publish(writer, descriptor)
            except AuthoritativeVisualProjectionError as exc:
                snapshot = self.hub.snapshot()
                return self._record(
                    VisualHandoffResult(
                        False,
                        exc.code,
                        int(snapshot.get("authority_epoch", 0) or 0),
                        int(snapshot.get("publication_sequence", 0) or 0),
                        VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
                        normalized_run_id,
                        str(manifest.get("frame_id", "") or ""),
                    )
                )
            return self._record(
                self._projection_result(
                    published,
                    reason=HANDOFF_ACTIVE_RUN_PUBLISHED,
                    owner_kind=VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
                    owner_id=normalized_run_id,
                    frame_id=descriptor.frame_id,
                )
            )

    def publish_active_run_scene_state(
        self,
        run_id: str,
        scene_state: Mapping[str, Any],
    ) -> bool:
        """Retain one latest canonical active-run SceneState for read-only overlays."""

        normalized_run_id = str(run_id or "").strip()
        with self._lock:
            if (
                self._active_run_writer is None
                or self._active_run_id != normalized_run_id
            ):
                return False
            scene = dict(scene_state or {})
            manifest = _manifest_from_scene_state(scene)
            if not manifest:
                return False
            hub_snapshot = self.hub.snapshot()
            latest_raw = hub_snapshot.get("latest_projection")
            latest = dict(latest_raw) if isinstance(latest_raw, Mapping) else {}
            frame_raw = latest.get("frame")
            frame = dict(frame_raw) if isinstance(frame_raw, Mapping) else {}
            if str(frame.get("frame_id", "") or "") != str(
                scene.get("frame_id", manifest.get("frame_id", "")) or ""
            ):
                # Capture may already have advanced. Keep the previous scene
                # until a matching/new scene arrives; overlay projection will
                # explicitly mark it stale against the newer frame.
                self._latest_scene_state = scene
            else:
                self._latest_scene_state = scene
            self._latest_scene_state_owner_kind = (
                VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN
            )
            self._latest_scene_state_owner_id = normalized_run_id
            self._latest_scene_state_revision += 1
            self._scene_changed.notify_all()
            return True

    def wait_for_run_scene(self, run_id: str, revision: int, timeout: float) -> None:
        """Wake on publication or writer release, including changes before wait entry."""
        with self._scene_changed:
            self._scene_changed.wait_for(
                lambda: (self._latest_scene_state_revision != revision
                         and self._latest_scene_state_owner_id in (run_id, "")),
                timeout=timeout,
            )

    def scene_state_projection_observer_for_run(
        self,
        run_id: str,
    ) -> Callable[[Mapping[str, Any]], Any]:
        normalized_run_id = str(run_id or "")

        def observe(scene_state: Mapping[str, Any]) -> bool:
            return self.publish_active_run_scene_state(
                normalized_run_id,
                scene_state,
            )

        return observe

    def latest_scene_state_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "revision": int(self._latest_scene_state_revision),
                "owner_kind": self._latest_scene_state_owner_kind,
                "owner_id": self._latest_scene_state_owner_id,
                "scene_state": dict(self._latest_scene_state),
                "capture_authority": False,
                "runner_authority": False,
                "input_authority": False,
            }

    def capture_diagnostics_observer_for_run(
        self,
        run_id: str,
    ) -> CaptureDiagnosticsObserver:
        normalized_run_id = str(run_id or "")

        def observe(event: Mapping[str, Any]) -> bool:
            result = self.publish_active_run_capture_event(
                normalized_run_id,
                event,
            )
            # Diagnostics observers are non-authoritative. Ignored capture-idle
            # events are still accepted by the callback transport itself.
            return bool(
                result.accepted
                or result.reason == HANDOFF_CAPTURE_EVENT_IGNORED
            )

        return observe

    def complete_active_run(
        self,
        run_id: str,
        *,
        reason: str = "canonical_active_run_terminal",
        allow_resident_reentry: bool = True,
    ) -> dict[str, Any]:
        normalized_run_id = str(run_id or "").strip()
        with self._lock:
            writer = self._active_run_writer
            if writer is None:
                return self.snapshot()
            if self._active_run_id != normalized_run_id:
                raise AuthoritativeVisualProjectionError(
                    "AUTHORITATIVE_VISUAL_ACTIVE_RUN_ID_MISMATCH",
                    f"current={self._active_run_id}; requested={normalized_run_id}",
                )
            release = self._deactivate_active_run_writer_locked(reason=reason)
            # The run writer is gone. Host safety decides whether Resident
            # projection may re-enter; unsafe/quarantined terminal paths keep
            # this false while observation remains yielded.
            self._resident_projection_allowed = bool(allow_resident_reentry)
            self._last_result = {
                "schema": AUTHORITATIVE_VISUAL_HANDOFF_SCHEMA,
                "contract": AUTHORITATIVE_VISUAL_HANDOFF_CONTRACT,
                "accepted": bool(release.get("released", False)),
                "reason": HANDOFF_ACTIVE_RUN_RELEASED,
                "authority_epoch": int(release.get("authority_epoch", 0) or 0),
                "publication_sequence": int(
                    self.hub.snapshot().get("publication_sequence", 0) or 0
                ),
            }
            return self.snapshot()

    def release_resident(
        self,
        *,
        reason: str = "resident_visual_authority_released",
        suspend: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if suspend:
                self._resident_projection_allowed = False
            self._deactivate_resident_writer_locked(reason=reason)
            return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            hub = self.hub.snapshot()
            return {
                "schema": AUTHORITATIVE_VISUAL_HANDOFF_SCHEMA,
                "contract": AUTHORITATIVE_VISUAL_HANDOFF_CONTRACT,
                "active_run_id": self._active_run_id,
                "resident_writer_present": self._resident_writer is not None,
                "active_run_writer_present": self._active_run_writer is not None,
                "resident_projection_allowed": bool(self._resident_projection_allowed),
                "data_plane": self.data_plane.snapshot(),
                "projection_stats": {"publish_count": int(hub.get("publish_count", 0)),
                    "rejected_publish_count": int(hub.get("rejected_publish_count", 0)),
                    "counters_scope": "projection_hub_lifetime"},
                "authority_epoch": int(hub.get("authority_epoch", 0) or 0),
                "publication_sequence": int(
                    hub.get("publication_sequence", 0) or 0
                ),
                "active_writer": dict(hub.get("active_writer", {}) or {}),
                "latest_projection": dict(
                    hub.get("latest_projection", {}) or {}
                ),
                "scene_state_revision": int(self._latest_scene_state_revision),
                "scene_state_owner_kind": self._latest_scene_state_owner_kind,
                "scene_state_owner_id": self._latest_scene_state_owner_id,
                "retained_scene_state_count": 1 if self._latest_scene_state else 0,
                "retained_projection_count": int(
                    hub.get("retained_projection_count", 0) or 0
                ),
                "last_result": dict(self._last_result),
                "single_writer": True,
                "resident_and_run_overlap_admitted": False,
                "capture_authority": False,
                "runner_authority": False,
                "runtime_plan_authority": False,
                "input_authority": False,
                "scheduler_authority": False,
                "raw_pixel_transport_authority": False,
            }

    def close(self) -> None:
        with self._lock:
            self._resident_projection_allowed = False
            self._deactivate_active_run_writer_locked(
                reason="visual_handoff_coordinator_closed"
            )
            self._deactivate_resident_writer_locked(
                reason="visual_handoff_coordinator_closed"
            )
            self.hub.close()
            self.data_plane.close()


def authoritative_visual_handoff_authority_facts() -> dict[str, Any]:
    return {
        "schema": AUTHORITATIVE_VISUAL_HANDOFF_SCHEMA,
        "contract": AUTHORITATIVE_VISUAL_HANDOFF_CONTRACT,
        "resident_to_run_to_resident_handoff": True,
        "single_writer": True,
        "resident_and_run_overlap_admitted": False,
        "manifest_projection_only": True,
        "raw_pixel_transport_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
        "model_authority": False,
    }


__all__ = [
    "AUTHORITATIVE_VISUAL_HANDOFF_SCHEMA",
    "AUTHORITATIVE_VISUAL_HANDOFF_CONTRACT",
    "HANDOFF_RESIDENT_PUBLISHED",
    "HANDOFF_ACTIVE_RUN_PUBLISHED",
    "HANDOFF_CAPTURE_EVENT_IGNORED",
    "HANDOFF_FRAME_MANIFEST_UNAVAILABLE",
    "HANDOFF_RESIDENT_DEFERRED_ACTIVE_RUN",
    "HANDOFF_ACTIVE_RUN_NOT_CURRENT",
    "HANDOFF_ACTIVE_RUN_RELEASED",
    "HANDOFF_RESIDENT_RELEASED",
    "VisualHandoffResult",
    "frame_descriptor_from_manifest",
    "AuthoritativeVisualHandoffCoordinator",
    "authoritative_visual_handoff_authority_facts",
]
