from __future__ import annotations

"""Bounded visual artifacts and consultation context for the Koyori Resident.

R5A materializes an *ephemeral* image artifact from the existing Resident
observation session.  It does not capture independently, own FrameLease, invoke
models, create RuntimePlan, or gain Runner/Input/Shell authority.  The raw RGB
payload is detached inside ResidentEnvironmentContext, encoded to PNG here, and
only an artifact descriptor crosses the local control plane.
"""

from dataclasses import dataclass, field
import ast
import binascii
import hashlib
import json
import os
from pathlib import Path
import struct
import threading
import time
import uuid
import zlib
from typing import Any, Callable, Mapping

from automation_studio.capture_activity_profile import capture_pixel_source


RESIDENT_VISUAL_ARTIFACT_SCHEMA = "resident_visual_artifact_v0_1"
RESIDENT_VISUAL_CONTEXT_SCHEMA = "resident_visual_context_v0_1"
RESIDENT_CONSULTATION_CONTEXT_SCHEMA = "resident_consultation_context_v0_1"
RESIDENT_VISUAL_CONTEXT_CONTRACT = (
    "bounded_ephemeral_png_artifact_from_existing_resident_observation_frame_"
    "plus_grounded_foreground_crop_and_bounded_consultation_projection_no_second_capture_"
    "no_live_framelease_no_model_no_runner_no_runtimeplan_no_input_no_shell_v0_2"
)

VISUAL_ARTIFACT_DIRNAME = "visual_context"
DEFAULT_VISUAL_ARTIFACT_RETENTION_MS = 2 * 60 * 1000
DEFAULT_VISUAL_ARTIFACT_MAX_COUNT = 4
DEFAULT_VISUAL_ARTIFACT_MAX_BYTES = 32 * 1024 * 1024
DEFAULT_CONSULTATION_RECENT_LIMIT = 6
MAX_CONSULTATION_RECENT_LIMIT = 12

VISUAL_CONTEXT_OK = "VISUAL_CONTEXT_OK"
OBSERVATION_VISUAL_EVIDENCE_READY = "OBSERVATION_VISUAL_EVIDENCE_READY"
VISUAL_CONTEXT_SOURCE_UNAVAILABLE = "VISUAL_CONTEXT_SOURCE_UNAVAILABLE"
VISUAL_CONTEXT_SOURCE_REJECTED = "VISUAL_CONTEXT_SOURCE_REJECTED"
VISUAL_CONTEXT_ARTIFACT_TOO_LARGE = "VISUAL_CONTEXT_ARTIFACT_TOO_LARGE"
VISUAL_CONTEXT_ENCODING_FAILED = "VISUAL_CONTEXT_ENCODING_FAILED"

NowMs = Callable[[], int]


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temp.write_bytes(payload)
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    body = kind + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(">I", binascii.crc32(body) & 0xFFFFFFFF)


def encode_rgb_png(width: int, height: int, rgb: bytes, *, compression_level: int = 6) -> bytes:
    """Encode tightly-packed RGB8 into PNG using only the Python stdlib."""

    w = int(width)
    h = int(height)
    if w <= 0 or h <= 0:
        raise ValueError("VISUAL_CONTEXT_DIMENSIONS_INVALID")
    expected = w * h * 3
    payload = bytes(rgb)
    if len(payload) != expected:
        raise ValueError(f"VISUAL_CONTEXT_RGB_SIZE_MISMATCH:{len(payload)}!={expected}")
    stride = w * 3
    scanlines = bytearray((stride + 1) * h)
    src = memoryview(payload)
    offset = 0
    for row in range(h):
        scanlines[offset] = 0  # PNG filter: None
        offset += 1
        start = row * stride
        scanlines[offset : offset + stride] = src[start : start + stride]
        offset += stride
    compressed = zlib.compress(bytes(scanlines), max(0, min(9, int(compression_level))))
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return signature + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", compressed) + _png_chunk(b"IEND", b"")


def crop_rgb_screen_region(
    width: int,
    height: int,
    rgb: bytes,
    *,
    capture_region: list[int] | tuple[int, int, int, int],
    region_screen: Mapping[str, Any],
) -> tuple[int, int, bytes, dict[str, int], dict[str, int]]:
    """Crop a screen-space rectangle from a detached full-frame RGB payload."""

    if len(capture_region) != 4:
        raise ValueError("VISUAL_CONTEXT_CAPTURE_REGION_INVALID")
    frame_left, frame_top, frame_width, frame_height = (int(v) for v in capture_region)
    if frame_width != int(width) or frame_height != int(height):
        raise ValueError("VISUAL_CONTEXT_CAPTURE_REGION_SIZE_MISMATCH")
    left = max(frame_left, int(region_screen.get("left", frame_left)))
    top = max(frame_top, int(region_screen.get("top", frame_top)))
    right = min(frame_left + frame_width, int(region_screen.get("right", frame_left + frame_width)))
    bottom = min(frame_top + frame_height, int(region_screen.get("bottom", frame_top + frame_height)))
    if right <= left or bottom <= top:
        raise ValueError("VISUAL_CONTEXT_CROP_EMPTY")
    x0, y0 = left - frame_left, top - frame_top
    crop_w, crop_h = right - left, bottom - top
    if crop_w < 16 or crop_h < 16:
        raise ValueError("VISUAL_CONTEXT_CROP_TOO_SMALL")
    src = memoryview(bytes(rgb))
    expected = int(width) * int(height) * 3
    if len(src) != expected:
        raise ValueError("VISUAL_CONTEXT_RGB_SIZE_MISMATCH")
    stride = int(width) * 3
    crop_stride = crop_w * 3
    out = bytearray(crop_stride * crop_h)
    for row in range(crop_h):
        start = (y0 + row) * stride + x0 * 3
        dest = row * crop_stride
        out[dest : dest + crop_stride] = src[start : start + crop_stride]
    return (
        crop_w,
        crop_h,
        bytes(out),
        {"left": left, "top": top, "right": right, "bottom": bottom, "width": crop_w, "height": crop_h},
        {"left": x0, "top": y0, "right": x0 + crop_w, "bottom": y0 + crop_h, "width": crop_w, "height": crop_h},
    )


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def project_capture_provenance(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Bounded source facts from the formal frame, never model observations."""
    metadata = _mapping(manifest.get("metadata"))
    backend = str(manifest.get("backend_id", "UNKNOWN") or "UNKNOWN")
    fields = ("provider_id", "capture_source_id", "capture_source_kind", "window_target_role",
              "product_window_target_profile_id", "product_window_target_lease_id",
              "product_binding_generation", "product_window_generation", "runtime_resolved_hwnd", "capture_target_selection",
              "product_window_target_authority_consumed", "live_client_rect", "client_rect", "dpi",
              "client_crop_mode", "geometry_source", "geometry_warning", "fallback_used",
              "source_sequence", "source_frame_captured_at_monotonic")
    selected = {key: _bounded_scalar(metadata[key], max_text=256) for key in fields if key in metadata
                and isinstance(metadata[key], (str, int, float, bool, list, tuple))}
    result = {key: manifest[key] for key in (
        "backend_id", "backend_generation", "source_generation", "device_generation", "window_generation",
        "materialization_id", "frame_id", "coordinate_space", "capture_region", "content_size",
        "pixel_format", "frame_age_ms", "captured_at_monotonic",
    ) if key in manifest}
    result.update(pixel_source=capture_pixel_source(backend), occlusion_status="UNKNOWN", source_metadata=selected)
    return result


def _bounded_scalar(value: Any, *, max_text: int = 512) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:max_text]
    return str(value)[:max_text]


def _bounded_mapping(value: Any, *, max_items: int = 48, depth: int = 2) -> dict[str, Any]:
    if not isinstance(value, Mapping) or depth < 0:
        return {}
    result: dict[str, Any] = {}
    for index, (key, item) in enumerate(value.items()):
        if index >= max_items:
            result["__truncated__"] = True
            break
        name = str(key)[:128]
        if isinstance(item, Mapping) and depth > 0:
            result[name] = _bounded_mapping(item, max_items=max_items, depth=depth - 1)
        elif isinstance(item, (list, tuple)) and depth > 0:
            result[name] = [
                _bounded_mapping(entry, max_items=max_items, depth=depth - 1)
                if isinstance(entry, Mapping)
                else _bounded_scalar(entry)
                for entry in list(item)[:32]
            ]
        else:
            result[name] = _bounded_scalar(item)
    return result


def _fact_projection(value: Any) -> dict[str, Any]:
    fact = _mapping(value)
    return {
        "code": str(fact.get("code", "") or "")[:128],
        "summary": str(fact.get("summary", "") or "")[:512],
        "detail": str(fact.get("detail", "") or "")[:512],
        "source": str(fact.get("source", "") or "")[:128],
        "model_generated": bool(fact.get("model_generated", False)),
    }


def project_context_sample_for_consultation(sample: Mapping[str, Any]) -> dict[str, Any]:
    """Project the very large R4 sample into a bounded provider/UI envelope."""

    sample_map = _mapping(sample)
    projection = _mapping(sample_map.get("projection"))
    observation = _mapping(sample_map.get("observation"))
    perception = _mapping(observation.get("perception"))
    manifest = _mapping(perception.get("frame_manifest"))
    environment = _mapping(sample_map.get("environment"))
    attention = _mapping(sample_map.get("attention_session"))
    return {
        "sample_id": str(sample_map.get("sample_id", "") or ""),
        "sampled_at_ms": int(sample_map.get("sampled_at_ms", 0) or 0),
        "resident": {
            "state": str(projection.get("state", "") or ""),
            "canonical_safety_state": str(projection.get("canonical_safety_state", "") or ""),
            "quarantined": bool(projection.get("quarantined", False)),
            "active_request_id": str(projection.get("active_request_id", "") or ""),
            "active_request_kind": str(projection.get("active_request_kind", "") or ""),
            "active_run_id": str(projection.get("active_run_id", "") or ""),
            "observation_mode": str(projection.get("observation_mode", "") or ""),
            "why": _fact_projection(projection.get("why")),
            "intent": _fact_projection(projection.get("intent")),
            "action": _fact_projection(projection.get("action")),
        },
        "attention": {
            "session_id": str(attention.get("session_id", "") or ""),
            "active": bool(attention.get("active", False)),
            "reason": str(attention.get("reason", "") or "")[:512],
            "focus": str(attention.get("focus", "") or "")[:512],
            "expires_at_ms": int(attention.get("expires_at_ms", 0) or 0),
        },
        "environment": {
            "configured_mode": str(environment.get("configured_mode", "") or ""),
            "effective_mode": str(environment.get("effective_mode", "") or ""),
            "observation_generation": int(environment.get("observation_generation", 0) or 0),
            "observation_count": int(environment.get("observation_count", 0) or 0),
            "observation_thread_alive": bool(environment.get("observation_thread_alive", False)),
            "last_error": str(environment.get("last_error", "") or "")[:512],
        },
        "scene": {
            "frame_id": str(observation.get("frame_id", "") or ""),
            "fresh": bool(observation.get("fresh", False)),
            "observed_at_ms": int(observation.get("observed_at_ms", 0) or 0),
            "expires_at_ms": int(observation.get("expires_at_ms", 0) or 0),
            "coordinate_space": str(observation.get("coordinate_space", "") or ""),
            "facts": _bounded_mapping(observation.get("facts"), max_items=48, depth=2),
            "measurements": _bounded_mapping(observation.get("measurements"), max_items=48, depth=2),
            "ui": _bounded_mapping(observation.get("ui"), max_items=24, depth=2),
            "navigation": _bounded_mapping(observation.get("navigation"), max_items=32, depth=2),
            "entities": [
                _bounded_mapping(item, max_items=32, depth=2)
                for item in list(observation.get("entities", []) or [])[:32]
                if isinstance(item, Mapping)
            ],
        },
        "frame": {
            key: manifest.get(key)
            for key in (
                "frame_id", "backend_id", "backend_generation", "source_generation",
                "device_generation", "window_generation", "materialization_id",
                "coordinate_space", "capture_region", "content_size", "pixel_format",
                "byte_size", "frame_age_ms",
            )
            if key in manifest
        },
        "raw_pixel_payload_in_projection": False,
    }


@dataclass(frozen=True)
class ResidentVisualArtifact:
    artifact_id: str
    path: str
    mime_type: str
    width: int
    height: int
    byte_size: int
    sha256: str
    created_at_ms: int
    expires_at_ms: int
    source_observation_session_id: str
    source_frame_manifest: Mapping[str, Any] = field(default_factory=dict)
    role: str = "desktop_full"
    source_region_screen: Mapping[str, Any] = field(default_factory=dict)
    source_region_frame: Mapping[str, Any] = field(default_factory=dict)
    schema: str = RESIDENT_VISUAL_ARTIFACT_SCHEMA
    contract: str = RESIDENT_VISUAL_CONTEXT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "artifact_id": self.artifact_id,
            "path": self.path,
            "mime_type": self.mime_type,
            "width": int(self.width),
            "height": int(self.height),
            "byte_size": int(self.byte_size),
            "sha256": self.sha256,
            "created_at_ms": int(self.created_at_ms),
            "expires_at_ms": int(self.expires_at_ms),
            "source_observation_session_id": self.source_observation_session_id,
            "source_frame_manifest": dict(self.source_frame_manifest or {}),
            "role": str(self.role or "desktop_full"),
            "source_region_screen": dict(self.source_region_screen or {}),
            "source_region_frame": dict(self.source_region_frame or {}),
            "ephemeral": True,
            "durable_memory": False,
            "raw_pixel_payload_in_control_response": False,
            "framelease_persisted": False,
            "live_capture_state_persisted": False,
            "second_capture_producer": False,
            "model_invoked": False,
            "execution_authority": False,
            "input_authority": False,
            "shell_authority": False,
        }


class ResidentVisualArtifactStore:
    def __init__(
        self,
        root: str | Path,
        *,
        now_ms: NowMs | None = None,
        retention_ms: int = DEFAULT_VISUAL_ARTIFACT_RETENTION_MS,
        max_count: int = DEFAULT_VISUAL_ARTIFACT_MAX_COUNT,
        max_artifact_bytes: int = DEFAULT_VISUAL_ARTIFACT_MAX_BYTES,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.root.mkdir(parents=True, exist_ok=True)
        # Visual artifacts are explicitly non-durable. A crash may leave files
        # behind, but a new Resident epoch never adopts them as live context.
        for stale in self.root.glob("resident.visual.*.png"):
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._retention_ms = max(1_000, int(retention_ms))
        self._max_count = max(1, int(max_count))
        self._max_artifact_bytes = max(1_048_576, int(max_artifact_bytes))
        self._lock = threading.RLock()
        self._artifacts: list[ResidentVisualArtifact] = []

    def _delete(self, artifact: ResidentVisualArtifact) -> None:
        try:
            Path(artifact.path).unlink(missing_ok=True)
        except OSError:
            pass

    def _prune_locked(self, now: int) -> None:
        kept: list[ResidentVisualArtifact] = []
        for artifact in self._artifacts:
            if artifact.expires_at_ms <= now or not Path(artifact.path).exists():
                self._delete(artifact)
            else:
                kept.append(artifact)
        self._artifacts = kept
        while len(self._artifacts) > self._max_count:
            oldest = self._artifacts.pop(0)
            self._delete(oldest)

    def _create_artifact(
        self,
        detached_frame: Any,
        *,
        width: int,
        height: int,
        payload: bytes,
        role: str,
        source_region_screen: Mapping[str, Any] | None = None,
        source_region_frame: Mapping[str, Any] | None = None,
    ) -> ResidentVisualArtifact:
        manifest = _mapping(getattr(detached_frame, "frame_manifest", {}))
        try:
            png = encode_rgb_png(width, height, payload)
        except Exception as exc:
            raise RuntimeError(f"{VISUAL_CONTEXT_ENCODING_FAILED}:{type(exc).__name__}:{exc}") from exc
        if len(png) > self._max_artifact_bytes:
            raise RuntimeError(f"{VISUAL_CONTEXT_ARTIFACT_TOO_LARGE}:{len(png)}>{self._max_artifact_bytes}")
        now = int(self._now_ms())
        artifact_id = f"resident.visual.{uuid.uuid4().hex}"
        path = self.root / f"{artifact_id}.png"
        _atomic_write_bytes(path, png)
        artifact = ResidentVisualArtifact(
            artifact_id=artifact_id,
            path=str(path),
            mime_type="image/png",
            width=int(width),
            height=int(height),
            byte_size=len(png),
            sha256=hashlib.sha256(png).hexdigest(),
            created_at_ms=now,
            expires_at_ms=now + self._retention_ms,
            source_observation_session_id=str(getattr(detached_frame, "observation_session_id", "") or ""),
            source_frame_manifest={
                "capture_provenance": project_capture_provenance(manifest),
                **{
                key: manifest.get(key)
                for key in (
                    "frame_id", "backend_id", "backend_generation", "source_generation",
                    "device_generation", "window_generation", "materialization_id",
                    "coordinate_space", "capture_region", "content_size", "pixel_format",
                    "byte_size", "frame_age_ms", "captured_at_monotonic",
                )
                if key in manifest
                },
            },
            role=str(role or "desktop_full")[:128],
            source_region_screen=dict(source_region_screen or {}),
            source_region_frame=dict(source_region_frame or {}),
        )
        with self._lock:
            self._prune_locked(now)
            self._artifacts.append(artifact)
            self._prune_locked(now)
        return artifact

    def create(self, detached_frame: Any) -> ResidentVisualArtifact:
        if not bool(getattr(detached_frame, "ok", False)):
            raise RuntimeError(str(getattr(detached_frame, "reason", VISUAL_CONTEXT_SOURCE_REJECTED)))
        manifest = _mapping(getattr(detached_frame, "frame_manifest", {}))
        size = list(manifest.get("content_size", []) or [])
        if len(size) != 2:
            raise RuntimeError("VISUAL_CONTEXT_FRAME_SIZE_MISSING")
        width, height = int(size[0]), int(size[1])
        payload = bytes(getattr(detached_frame, "payload", b"") or b"")
        capture = list(manifest.get("capture_region", []) or [])
        screen = {}
        frame = {"left": 0, "top": 0, "right": width, "bottom": height, "width": width, "height": height}
        if len(capture) == 4:
            left, top, cw, ch = (int(v) for v in capture)
            screen = {"left": left, "top": top, "right": left + cw, "bottom": top + ch, "width": cw, "height": ch}
        return self._create_artifact(detached_frame, width=width, height=height, payload=payload, role="desktop_full", source_region_screen=screen, source_region_frame=frame)

    def create_crop(self, detached_frame: Any, *, region_screen: Mapping[str, Any], role: str = "foreground_window") -> ResidentVisualArtifact:
        if not bool(getattr(detached_frame, "ok", False)):
            raise RuntimeError(str(getattr(detached_frame, "reason", VISUAL_CONTEXT_SOURCE_REJECTED)))
        manifest = _mapping(getattr(detached_frame, "frame_manifest", {}))
        size = list(manifest.get("content_size", []) or [])
        capture = list(manifest.get("capture_region", []) or [])
        if len(size) != 2 or len(capture) != 4:
            raise RuntimeError("VISUAL_CONTEXT_FRAME_GEOMETRY_MISSING")
        payload = bytes(getattr(detached_frame, "payload", b"") or b"")
        crop_w, crop_h, crop, screen, frame = crop_rgb_screen_region(
            int(size[0]), int(size[1]), payload, capture_region=capture, region_screen=region_screen
        )
        return self._create_artifact(detached_frame, width=crop_w, height=crop_h, payload=crop, role=role, source_region_screen=screen, source_region_frame=frame)

    def create_bound_client(self, detached_frame: Any, lease: Any) -> ResidentVisualArtifact:
        """Consume a full client frame only with exact formal target provenance."""
        manifest = _mapping(getattr(detached_frame, "frame_manifest", {}))
        metadata = _mapping(manifest.get("metadata"))
        identity = {
            "product_window_target_profile_id": lease.profile_id,
            "product_window_target_lease_id": lease.lease_id,
            "product_binding_generation": lease.binding_generation,
            "product_window_generation": lease.window_generation,
            "runtime_resolved_hwnd": lease.resolved_hwnd,
        }
        if (str(metadata.get("product_window_target_authority_consumed")) not in {"True", "true"}
                or any(str(metadata.get(k)) != str(v) for k, v in identity.items())):
            raise RuntimeError("CONVERSATION_CAPTURE_TARGET_IDENTITY_MISMATCH")
        if manifest.get("backend_id") == "wgc_window" and metadata.get("capture_target_selection") != "exact_hwnd":
            raise RuntimeError("CONVERSATION_CAPTURE_EXACT_TARGET_UNPROVEN")
        width, height = int(lease.client_rect["width"]), int(lease.client_rect["height"])
        if (list(manifest.get("content_size", [])) != [width, height]
                or list(manifest.get("capture_region", [])) != [0, 0, width, height]):
            raise RuntimeError("CONVERSATION_OBSERVATION_TARGET_NOT_FULLY_CAPTURED")
        raw_rect = metadata.get("live_client_rect", metadata.get("client_rect"))
        rect = ast.literal_eval(raw_rect) if isinstance(raw_rect, str) else raw_rect
        expected = [int(lease.client_rect[k]) for k in ("left", "top", "right", "bottom")]
        if "live_client_rect" not in metadata:
            expected = [int(lease.client_rect[k]) for k in ("left", "top", "width", "height")]
        if not isinstance(rect, (list, tuple)) or list(rect) != expected or int(metadata.get("dpi", 0)) != lease.dpi:
            raise RuntimeError("CONVERSATION_OBSERVATION_TARGET_GEOMETRY_CHANGED")
        return self._create_artifact(
            detached_frame, width=width, height=height, payload=bytes(detached_frame.payload), role="bound_window",
            source_region_screen=dict(lease.client_rect),
            source_region_frame={"left":0, "top":0, "right":width, "bottom":height, "width":width, "height":height},
        )

    def summary(self) -> dict[str, Any]:
        now = int(self._now_ms())
        with self._lock:
            self._prune_locked(now)
            return {
                "artifact_count": len(self._artifacts),
                "max_count": self._max_count,
                "retention_ms": self._retention_ms,
                "max_artifact_bytes": self._max_artifact_bytes,
                "artifact_ids": [item.artifact_id for item in self._artifacts],
                "ephemeral": True,
                "durable_memory": False,
            }

    def close(self) -> None:
        with self._lock:
            items = list(self._artifacts)
            self._artifacts.clear()
        for artifact in items:
            self._delete(artifact)


class ResidentVisualContextService:
    """Create visual artifacts and bounded consultation envelopes without models."""

    def __init__(
        self,
        host: Any,
        context_service: Any,
        *,
        state_dir: str | Path,
        now_ms: NowMs | None = None,
        foreground_context_service: Any | None = None,
    ) -> None:
        self._host = host
        self._context_service = context_service
        self._foreground_context_service = foreground_context_service
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._store = ResidentVisualArtifactStore(
            Path(state_dir).expanduser().resolve(strict=False) / VISUAL_ARTIFACT_DIRNAME,
            now_ms=self._now_ms,
        )
        self._lock = threading.RLock()
        self._materialization_count = 0
        self._last_error = ""

    def materialize_current(self, *, refresh_observation: bool = True) -> dict[str, Any]:
        detached = self._host.detach_environment_visual_frame(
            refresh_observation=bool(refresh_observation)
        )
        detached_mapping = detached.to_dict() if hasattr(detached, "to_dict") else {}
        if not bool(detached_mapping.get("ok", False)):
            reason = str(detached_mapping.get("reason", VISUAL_CONTEXT_SOURCE_REJECTED) or VISUAL_CONTEXT_SOURCE_REJECTED)
            with self._lock:
                self._last_error = reason
            return {
                "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
                "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                "ok": False,
                "reason": reason,
                "source": detached_mapping,
                "artifact": {},
                "second_capture_producer": False,
                "framelease_escaped": False,
                "raw_pixel_payload_in_control_response": False,
                "model_invoked": False,
                "execution_authority": False,
            }
        try:
            artifact = self._store.create(detached)
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self._last_error = reason
            return {
                "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
                "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                "ok": False,
                "reason": reason,
                "source": detached_mapping,
                "artifact": {},
                "second_capture_producer": False,
                "framelease_escaped": False,
                "raw_pixel_payload_in_control_response": False,
                "model_invoked": False,
                "execution_authority": False,
            }
        with self._lock:
            self._materialization_count += 1
            self._last_error = ""
        return {
            "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
            "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
            "ok": True,
            "reason": VISUAL_CONTEXT_OK,
            "source": detached_mapping,
            "artifact": artifact.to_dict(),
            "second_capture_producer": False,
            "framelease_escaped": False,
            "raw_pixel_payload_in_control_response": False,
            "model_invoked": False,
            "execution_authority": False,
        }

    def materialize_evidence_set(self, *, refresh_observation: bool = True) -> dict[str, Any]:
        """Create full-desktop + optional foreground crop from one detached frame."""
        detached = self._host.detach_environment_visual_frame(refresh_observation=bool(refresh_observation))
        return self._materialize_evidence_set_from_detached(detached)

    def _materialize_evidence_set_from_detached(self, detached: Any, *, window_lease: Any = None) -> dict[str, Any]:
        """Create visual artifacts from an already-detached frame.

        HD5 uses this path after the environment authority atomically pairs one
        fresh SceneState with one detached frame.  No additional observation or
        capture cycle is started here.
        """
        detached_mapping = detached.to_dict() if hasattr(detached, "to_dict") else {}
        if not bool(detached_mapping.get("ok", False)):
            return {
                "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
                "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                "ok": False,
                "reason": str(detached_mapping.get("reason", VISUAL_CONTEXT_SOURCE_REJECTED) or VISUAL_CONTEXT_SOURCE_REJECTED),
                "artifact": {},
                "artifacts": [],
                "foreground": {},
                "source": detached_mapping,
                "second_capture_producer": False,
                "framelease_escaped": False,
                "raw_pixel_payload_in_control_response": False,
                "model_invoked": False,
                "execution_authority": False,
            }
        artifacts: list[ResidentVisualArtifact] = []
        foreground = self._foreground_context_service.snapshot(refresh=True) if window_lease is None and self._foreground_context_service is not None else {}
        target = _mapping(foreground.get("target"))
        region = _mapping(target.get("target_region_screen"))
        try:
            if window_lease is not None:
                manifest = _mapping(detached_mapping.get("frame_manifest"))
                space = manifest.get("coordinate_space")
                metadata = _mapping(manifest.get("metadata"))
                if metadata.get("provider_id") and metadata["provider_id"] != manifest.get("backend_id"):
                    raise RuntimeError("CONVERSATION_CAPTURE_BACKEND_IDENTITY_MISMATCH")
                if str(metadata.get("fallback_used", "False")).lower() != "false":
                    raise RuntimeError("CONVERSATION_CAPTURE_FALLBACK_FORBIDDEN")
                window = self._host.validate_window_target_lease(window_lease)
                rect = window.client_rect
                region = {key:int(getattr(rect,key)) for key in ("left","top","right","bottom","width","height")}
                if region != dict(window_lease.client_rect) or window.dpi != window_lease.dpi:
                    raise RuntimeError("CONVERSATION_OBSERVATION_TARGET_GEOMETRY_CHANGED")
                if space == "window_client":
                    crop = self._store.create_bound_client(detached, window_lease)
                elif space == "screen":
                    crop = self._store.create_crop(detached, region_screen=region, role="bound_window")
                else:
                    raise RuntimeError("CONVERSATION_CAPTURE_COORDINATES_UNSUPPORTED")
                if dict(crop.source_region_screen) != region:
                    raise RuntimeError("CONVERSATION_OBSERVATION_TARGET_NOT_FULLY_CAPTURED")
                artifacts.append(crop)
                foreground = {"target":{"title":window_lease.current_title,"target_region_screen":region}}
            else:
                full = self._store.create(detached)
                if region:
                    try:
                        artifacts.append(self._store.create_crop(detached, region_screen=region, role="foreground_window"))
                    except Exception:
                        pass
                artifacts.append(full)
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self._last_error = reason
            return {
                "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA, "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                "ok": False, "reason": reason, "artifact": {}, "artifacts": [], "foreground": foreground,
                "source": detached_mapping, "second_capture_producer": False, "framelease_escaped": False,
                "raw_pixel_payload_in_control_response": False, "model_invoked": False, "execution_authority": False,
            }
        with self._lock:
            self._materialization_count += len(artifacts)
            self._last_error = ""
        payloads = [item.to_dict() for item in artifacts]
        return {
            "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
            "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
            "ok": True,
            "reason": VISUAL_CONTEXT_OK,
            "source": detached_mapping,
            "artifact": payloads[0],
            "artifacts": payloads,
            "evidence_roles": [str(item.get("role", "")) for item in payloads],
            "foreground": foreground,
            "single_detached_source_frame": True,
            "second_capture_producer": False,
            "framelease_escaped": False,
            "raw_pixel_payload_in_control_response": False,
            "model_invoked": False,
            "execution_authority": False,
        }

    def materialize_cognition_evidence(self, *, window_lease: Any = None) -> dict[str, Any]:
        """Return one fresh SceneState plus approved detached artifact metadata.

        The visual artifact(s) and SceneState are obtained from one atomically paired
        observation cycle through the existing Resident observation lifetime.  This
        prevents the low-frequency worker from advancing ``last_observation`` between
        frame detachment and SceneState selection.  Frame identity is still checked
        before the pair is exposed; mismatch fails closed instead of asking cognition
        to guess or starting another capture cycle.
        """

        observation: dict[str, Any] = {}
        paired = getattr(self._host, "observe_environment_fresh_with_detached_visual_frame", None)
        if callable(paired):
            observation_obj, detached = paired()
            observation = (
                observation_obj.to_dict()
                if hasattr(observation_obj, "to_dict")
                else _mapping(observation_obj)
            )
            if not bool(observation.get("ok", False)):
                return {
                    "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
                    "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                    "ok": False,
                    "reason": str(observation.get("reason", VISUAL_CONTEXT_SOURCE_REJECTED) or VISUAL_CONTEXT_SOURCE_REJECTED),
                    "scene_state": {},
                    "artifacts": [],
                    "visual": {},
                    "single_detached_source_frame": True,
                    "second_capture_producer": False,
                    "framelease_escaped": False,
                    "raw_pixel_payload_in_control_response": False,
                    "execution_authority": False,
                    "input_authority": False,
                }
            visual = self._materialize_evidence_set_from_detached(detached, window_lease=window_lease)
            scene = _mapping(observation.get("scene_state"))
        else:
            if window_lease is not None:
                raise RuntimeError("CONVERSATION_ATOMIC_OBSERVATION_REQUIRED")
            # Compatibility path for narrow test doubles and legacy embedders.
            # The product ResidentApplicationHost always provides the atomic pair
            # method above; HD5 does not use this fallback in normal product flow.
            visual = self.materialize_evidence_set(refresh_observation=True)
            snapshot_obj = self._host.environment_snapshot()
            snapshot = snapshot_obj.to_dict() if hasattr(snapshot_obj, "to_dict") else _mapping(snapshot_obj)
            scene = _mapping(snapshot.get("last_observation"))
        if not bool(visual.get("ok", False)):
            return {
                "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
                "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                "ok": False,
                "reason": str(visual.get("reason", VISUAL_CONTEXT_SOURCE_REJECTED) or VISUAL_CONTEXT_SOURCE_REJECTED),
                "scene_state": {},
                "artifacts": [],
                "visual": visual,
                "single_detached_source_frame": bool(visual.get("single_detached_source_frame", False)),
                "second_capture_producer": False,
                "framelease_escaped": False,
                "raw_pixel_payload_in_control_response": False,
                "execution_authority": False,
                "input_authority": False,
            }

        artifacts = [dict(item) for item in list(visual.get("artifacts", []) or []) if isinstance(item, Mapping)]
        if not scene or scene.get("fresh") is not True or not artifacts:
            return {
                "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
                "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                "ok": False,
                "reason": "COGNITION_FRESH_SCENE_AND_VISUAL_REQUIRED",
                "scene_state": scene,
                "artifacts": artifacts,
                "visual": visual,
                "single_detached_source_frame": True,
                "second_capture_producer": False,
                "framelease_escaped": False,
                "raw_pixel_payload_in_control_response": False,
                "execution_authority": False,
                "input_authority": False,
            }

        perception = _mapping(scene.get("perception"))
        scene_manifest = _mapping(perception.get("frame_manifest"))
        artifact_manifest = _mapping(artifacts[0].get("source_frame_manifest"))
        comparable = 0
        for key in (
            "frame_id",
            "backend_id",
            "materialization_id",
            "source_generation",
            "backend_generation",
            "device_generation",
            "window_generation",
            "coordinate_space",
            "capture_region", "content_size", "pixel_format",
        ):
            left = scene.get(key) if key in {"frame_id", "coordinate_space"} else None
            if left in (None, "", 0):
                left = scene_manifest.get(key)
            right = artifact_manifest.get(key)
            if left not in (None, "", 0) and right not in (None, "", 0):
                comparable += 1
                if str(left) != str(right):
                    return {
                        "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
                        "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                        "ok": False,
                        "reason": "COGNITION_SCENE_VISUAL_IDENTITY_MISMATCH",
                        "scene_state": scene,
                        "artifacts": artifacts,
                        "visual": visual,
                        "single_detached_source_frame": True,
                        "second_capture_producer": False,
                        "framelease_escaped": False,
                        "raw_pixel_payload_in_control_response": False,
                        "execution_authority": False,
                        "input_authority": False,
                    }
        if comparable == 0:
            return {
                "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
                "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
                "ok": False,
                "reason": "COGNITION_SCENE_VISUAL_IDENTITY_UNPROVEN",
                "scene_state": scene,
                "artifacts": artifacts,
                "visual": visual,
                "single_detached_source_frame": True,
                "second_capture_producer": False,
                "framelease_escaped": False,
                "raw_pixel_payload_in_control_response": False,
                "execution_authority": False,
                "input_authority": False,
            }

        return {
            "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
            "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
            "ok": True,
            "reason": "COGNITION_EVIDENCE_READY",
            "observation": observation,
            "scene_state": scene,
            "artifacts": artifacts,
            "visual": visual,
            "single_detached_source_frame": True,
            "second_capture_producer": False,
            "framelease_escaped": False,
            "raw_pixel_payload_in_control_response": False,
            "execution_authority": False,
            "input_authority": False,
        }

    def materialize_observation_evidence(self) -> dict[str, Any]:
        """Return one exact fresh Observe + detached PNG artifact pair.

        This reuses the same atomic Resident scene/frame pairing used by cognition,
        but exposes it as a generic read-only product surface for diagnostics/UI.
        No second capture producer is created and no raw pixels cross local control.
        """

        payload = dict(self.materialize_cognition_evidence() or {})
        payload["observation_evidence"] = True
        payload["cognition_authority"] = False
        artifacts = [
            dict(item)
            for item in list(payload.get("artifacts", []) or [])
            if isinstance(item, Mapping)
        ]
        full = next(
            (item for item in artifacts if str(item.get("role", "") or "") == "desktop_full"),
            artifacts[0] if artifacts else {},
        )
        payload["artifact"] = dict(full)
        if payload.get("ok") is True:
            payload["reason"] = OBSERVATION_VISUAL_EVIDENCE_READY
        payload["execution_authority"] = False
        payload["input_authority"] = False
        payload["second_capture_producer"] = False
        payload["framelease_escaped"] = False
        payload["raw_pixel_payload_in_control_response"] = False
        return payload

    def consultation_context(
        self,
        *,
        user_text: str = "",
        recent_limit: int = DEFAULT_CONSULTATION_RECENT_LIMIT,
        include_visual: bool = True,
        refresh_visual: bool = True,
        window_lease: Any = None,
    ) -> dict[str, Any]:
        if window_lease is not None:
            self._host.validate_window_target_lease(window_lease)
            paired = self.materialize_cognition_evidence(window_lease=window_lease)
            self._host.validate_window_target_lease(window_lease)
            visual = _mapping(paired.get("visual"))
            if paired.get("ok") is not True:
                raise RuntimeError(str(paired.get("reason") or "CONVERSATION_FRESH_OBSERVATION_REQUIRED"))
            scene = paired["scene_state"]
            # Desktop-wide facts/entities have no proven relationship to this crop.
            frame_only = {key:scene[key] for key in ("fresh","frame_id","coordinate_space") if key in scene}
            frame_only["perception"] = {"frame_manifest":_mapping(_mapping(scene.get("perception")).get("frame_manifest"))}
            return {"schema":RESIDENT_CONSULTATION_CONTEXT_SCHEMA,"contract":RESIDENT_VISUAL_CONTEXT_CONTRACT,
                "created_at_ms":int(self._now_ms()),"current":project_context_sample_for_consultation({
                    "observation":frame_only,"sampled_at_ms":int(self._now_ms())}),
                "recent":[],"visual":visual,"foreground":visual.get("foreground",{}),
                "provider_ready":True,"execution_authority":False,"input_authority":False}
        limit = max(1, min(MAX_CONSULTATION_RECENT_LIMIT, int(recent_limit)))
        current = self._context_service.current(refresh_observation=False)
        current_sample = _mapping(current.get("sample"))
        recent = self._context_service.recent(limit=limit, since_ms=0)
        recent_samples = [
            project_context_sample_for_consultation(item)
            for item in list(recent.get("samples", []) or [])[-limit:]
            if isinstance(item, Mapping)
        ]
        visual = self.materialize_evidence_set(refresh_observation=refresh_visual) if include_visual else {
            "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
            "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
            "ok": True,
            "reason": "VISUAL_CONTEXT_NOT_REQUESTED",
            "artifact": {},
            "model_invoked": False,
            "execution_authority": False,
        }
        return {
            "schema": RESIDENT_CONSULTATION_CONTEXT_SCHEMA,
            "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
            "created_at_ms": int(self._now_ms()),
            "user_text": str(user_text or "")[:4096],
            "current": project_context_sample_for_consultation(current_sample),
            "recent": recent_samples,
            "visual": visual,
            "foreground": _mapping(visual.get("foreground")),
            "provider_ready": bool(visual.get("ok", False) or not include_visual),
            "model_invoked": False,
            "model_authority": False,
            "second_capture_producer": False,
            "framelease_escaped": False,
            "raw_pixel_payload_in_control_response": False,
            "runtime_plan_generation_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
        }

    def health(self) -> dict[str, Any]:
        with self._lock:
            count = int(self._materialization_count)
            last_error = self._last_error
        return {
            "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
            "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
            "materialization_count": count,
            "last_error": last_error,
            "artifact_store": self._store.summary(),
            "foreground_context": (self._foreground_context_service.health() if self._foreground_context_service is not None else {}),
            "second_capture_producer": False,
            "framelease_escaped": False,
            "raw_pixel_payload_in_control_response": False,
            "model_invoked": False,
            "runtime_plan_generation_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
        }

    def close(self) -> None:
        self._store.close()


__all__ = [
    "RESIDENT_VISUAL_ARTIFACT_SCHEMA",
    "RESIDENT_VISUAL_CONTEXT_SCHEMA",
    "RESIDENT_CONSULTATION_CONTEXT_SCHEMA",
    "RESIDENT_VISUAL_CONTEXT_CONTRACT",
    "VISUAL_ARTIFACT_DIRNAME",
    "DEFAULT_VISUAL_ARTIFACT_RETENTION_MS",
    "DEFAULT_VISUAL_ARTIFACT_MAX_COUNT",
    "DEFAULT_VISUAL_ARTIFACT_MAX_BYTES",
    "VISUAL_CONTEXT_OK",
    "OBSERVATION_VISUAL_EVIDENCE_READY",
    "encode_rgb_png",
    "crop_rgb_screen_region",
    "project_context_sample_for_consultation",
    "ResidentVisualArtifact",
    "ResidentVisualArtifactStore",
    "ResidentVisualContextService",
]
