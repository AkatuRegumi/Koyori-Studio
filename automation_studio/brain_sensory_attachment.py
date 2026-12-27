from __future__ import annotations

"""EC0 bounded multimodal sensory-attachment contract.

This module gives the Brain Embodiment stack a first-class way to refer to already
existing local sensory artifacts without placing raw media in BE1 structured
context and without exposing filesystem paths to a Brain Provider.

The contract is deliberately narrow:

* attachment descriptors are immutable, content-addressed, provenance/freshness
  bound and zero-authority;
* a local repository keeps the trusted filesystem locator private;
* provider materialization re-reads the exact file, verifies size/hash/media
  metadata and freshness, and returns bounded in-memory bytes;
* no capture scheduler, observation refresh, RuntimePlan/Runner/Input path,
  memory write, SceneState truth write, capability admission, trust, LAN/public
  network or hidden fallback is introduced here.

EC1 may later decide *what* to observe.  EC0 only attaches sensory artifacts that
already exist.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import base64
import json
from pathlib import Path
import struct
import time
from typing import Any, Iterable, Mapping, Sequence
import wave


BRAIN_SENSORY_ATTACHMENT_CONTRACT = (
    "provider_neutral_local_readonly_content_addressed_sensory_attachment_reference_"
    "freshness_provenance_budget_and_request_bound_private_locator_provider_materialization_"
    "no_raw_be1_media_no_capture_scheduler_no_filesystem_path_exposure_no_execution_truth_"
    "memory_capability_trust_network_authority_v0_1"
)
BRAIN_SENSORY_ATTACHMENT_REF_SCHEMA = "brain_sensory_attachment_ref_v0_1"
BRAIN_SENSORY_ATTACHMENT_MANIFEST_SCHEMA = "brain_sensory_attachment_manifest_v0_1"
BRAIN_SENSORY_PROVIDER_MATERIALIZATION_SCHEMA = "brain_sensory_provider_materialization_v0_1"
BRAIN_SENSORY_ATTACHMENT_DIAGNOSTICS_SCHEMA = "brain_sensory_attachment_diagnostics_v0_1"

SENSORY_ATTACHMENT_KINDS = frozenset({"IMAGE_FRAME", "IMAGE_ROI", "DOCUMENT_PAGE", "AUDIO_CLIP"})
IMAGE_ATTACHMENT_KINDS = frozenset({"IMAGE_FRAME", "IMAGE_ROI", "DOCUMENT_PAGE"})
AUDIO_ATTACHMENT_KINDS = frozenset({"AUDIO_CLIP"})
SENSORY_FRESHNESS_VALUES = frozenset({"FRESH", "STALE", "UNKNOWN"})
SUPPORTED_IMAGE_MEDIA_TYPES = frozenset({"image/png", "image/jpeg"})
SUPPORTED_AUDIO_MEDIA_TYPES = frozenset({"audio/wav", "audio/x-wav"})
SUPPORTED_MEDIA_TYPES = SUPPORTED_IMAGE_MEDIA_TYPES | SUPPORTED_AUDIO_MEDIA_TYPES

MAX_ATTACHMENT_IDENTIFIER_CHARS = 512
MAX_ATTACHMENT_PROVENANCE_REFS = 16
MAX_ATTACHMENT_SOURCE_REFS = 8
MAX_PRIVATE_ATTACHMENT_LOCATORS = 64
_HASH_PREFIX = "sha256:"


class BrainSensoryAttachmentError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_hash(value: Any) -> str:
    return _HASH_PREFIX + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _content_hash(data: bytes) -> str:
    return _HASH_PREFIX + sha256(data).hexdigest()


def _text(value: Any, *, code: str, limit: int = MAX_ATTACHMENT_IDENTIFIER_CHARS, allow_empty: bool = False) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > limit or any(ord(ch) < 9 for ch in result):
        raise BrainSensoryAttachmentError(code)
    return result


def _positive_int(value: Any, *, code: str, allow_zero: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BrainSensoryAttachmentError(code)
    if value < 0 or (value == 0 and not allow_zero):
        raise BrainSensoryAttachmentError(code)
    return int(value)


def _refs(values: Sequence[str] | None, *, code: str, limit: int) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, (tuple, list)) or len(values) > limit:
        raise BrainSensoryAttachmentError(code)
    result: list[str] = []
    for raw in values:
        item = _text(raw, code=code)
        if item not in result:
            result.append(item)
    return tuple(result)


def _read_file_bounded(path: Path, *, limit: int) -> bytes:
    if limit <= 0:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_READ_LIMIT_INVALID")
    try:
        with path.open("rb") as handle:
            data = handle.read(limit + 1)
    except OSError as exc:
        raise BrainSensoryAttachmentError(f"EC0_ATTACHMENT_READ_FAILED:{type(exc).__name__}") from exc
    if len(data) > limit:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_SINGLE_BYTE_BUDGET_EXCEEDED")
    return data


def _sniff_png(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_IMAGE_DIMENSIONS_INVALID")
    return int(width), int(height)


def _sniff_jpeg(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    offset = 2
    while offset + 4 <= len(data):
        if data[offset] != 0xFF:
            offset += 1
            continue
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset >= len(data):
            break
        marker = data[offset]
        offset += 1
        if marker in (0xD8, 0xD9):
            continue
        if marker == 0xDA:  # Start of Scan: dimensions must have appeared before this.
            break
        if offset + 2 > len(data):
            break
        segment_len = int.from_bytes(data[offset:offset + 2], "big")
        if segment_len < 2 or offset + segment_len > len(data):
            break
        if marker in {
            0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
        }:
            if segment_len < 7:
                break
            height = int.from_bytes(data[offset + 3:offset + 5], "big")
            width = int.from_bytes(data[offset + 5:offset + 7], "big")
            if width <= 0 or height <= 0:
                raise BrainSensoryAttachmentError("EC0_ATTACHMENT_IMAGE_DIMENSIONS_INVALID")
            return width, height
        offset += segment_len
    raise BrainSensoryAttachmentError("EC0_ATTACHMENT_JPEG_DIMENSIONS_UNREADABLE")


def inspect_image_bytes(data: bytes, *, media_type: str = "") -> tuple[str, int, int]:
    declared = str(media_type or "").strip().lower()
    png = _sniff_png(data)
    if png is not None:
        detected = "image/png"
        width, height = png
    else:
        jpeg = _sniff_jpeg(data)
        if jpeg is None:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_IMAGE_FORMAT_UNSUPPORTED")
        detected = "image/jpeg"
        width, height = jpeg
    if declared and declared != detected:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_MEDIA_TYPE_MISMATCH")
    return detected, width, height


def inspect_wav_bytes(data: bytes, *, media_type: str = "") -> tuple[str, int]:
    declared = str(media_type or "").strip().lower()
    if declared and declared not in SUPPORTED_AUDIO_MEDIA_TYPES:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_MEDIA_TYPE_UNSUPPORTED")
    # wave.open accepts a file-like object and verifies RIFF/WAVE chunk structure.
    from io import BytesIO

    try:
        with wave.open(BytesIO(data), "rb") as wav:
            frame_count = int(wav.getnframes())
            frame_rate = int(wav.getframerate())
            if frame_count < 0 or frame_rate <= 0:
                raise BrainSensoryAttachmentError("EC0_ATTACHMENT_AUDIO_METADATA_INVALID")
            duration_ms = int(round((frame_count / frame_rate) * 1000.0))
    except BrainSensoryAttachmentError:
        raise
    except Exception as exc:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_AUDIO_FORMAT_UNSUPPORTED") from exc
    return "audio/wav", max(0, duration_ms)


@dataclass(frozen=True, slots=True)
class BrainSensoryAttachmentBudget:
    max_attachment_count: int = 4
    max_total_bytes: int = 8 * 1024 * 1024
    max_single_bytes: int = 4 * 1024 * 1024
    max_image_width: int = 4096
    max_image_height: int = 4096
    max_image_pixels: int = 12_000_000
    max_audio_duration_ms: int = 30_000
    max_fresh_age_ms: int = 120_000

    def __post_init__(self) -> None:
        for name in (
            "max_attachment_count",
            "max_total_bytes",
            "max_single_bytes",
            "max_image_width",
            "max_image_height",
            "max_image_pixels",
            "max_audio_duration_ms",
            "max_fresh_age_ms",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise BrainSensoryAttachmentError(f"EC0_ATTACHMENT_BUDGET_INVALID:{name}")
        if self.max_single_bytes > self.max_total_bytes:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_BUDGET_SINGLE_EXCEEDS_TOTAL")

    def to_dict(self) -> dict[str, int]:
        return {
            "max_attachment_count": self.max_attachment_count,
            "max_total_bytes": self.max_total_bytes,
            "max_single_bytes": self.max_single_bytes,
            "max_image_width": self.max_image_width,
            "max_image_height": self.max_image_height,
            "max_image_pixels": self.max_image_pixels,
            "max_audio_duration_ms": self.max_audio_duration_ms,
            "max_fresh_age_ms": self.max_fresh_age_ms,
        }


@dataclass(frozen=True, slots=True)
class BrainSensoryAttachmentRef:
    attachment_id: str
    kind: str
    content_sha256: str
    media_type: str
    size_bytes: int
    observed_at_ms: int
    expires_at_ms: int
    freshness: str
    source_refs: tuple[str, ...]
    provenance_refs: tuple[str, ...]
    width: int = 0
    height: int = 0
    duration_ms: int = 0
    content_ref: str = ""
    schema: str = BRAIN_SENSORY_ATTACHMENT_REF_SCHEMA
    contract: str = BRAIN_SENSORY_ATTACHMENT_CONTRACT

    def __post_init__(self) -> None:
        _text(self.attachment_id, code="EC0_ATTACHMENT_ID_INVALID")
        if self.kind not in SENSORY_ATTACHMENT_KINDS:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_KIND_UNSUPPORTED")
        if (
            not self.content_sha256.startswith(_HASH_PREFIX)
            or len(self.content_sha256) != len(_HASH_PREFIX) + 64
            or any(ch not in "0123456789abcdef" for ch in self.content_sha256[len(_HASH_PREFIX):])
        ):
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_CONTENT_HASH_INVALID")
        if self.content_ref and self.content_ref != self.content_sha256:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_CONTENT_REF_MISMATCH")
        if self.media_type not in SUPPORTED_MEDIA_TYPES:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_MEDIA_TYPE_UNSUPPORTED")
        if (
            isinstance(self.size_bytes, bool)
            or isinstance(self.observed_at_ms, bool)
            or isinstance(self.expires_at_ms, bool)
            or self.size_bytes <= 0
            or self.observed_at_ms <= 0
            or self.expires_at_ms < 0
        ):
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_METADATA_INVALID")
        if self.expires_at_ms and self.expires_at_ms <= self.observed_at_ms:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_EXPIRY_INVALID")
        if self.freshness not in SENSORY_FRESHNESS_VALUES:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_FRESHNESS_UNSUPPORTED")
        if self.kind in IMAGE_ATTACHMENT_KINDS:
            if self.width <= 0 or self.height <= 0 or self.duration_ms != 0:
                raise BrainSensoryAttachmentError("EC0_ATTACHMENT_IMAGE_METADATA_INVALID")
        elif self.kind in AUDIO_ATTACHMENT_KINDS:
            if self.duration_ms < 0 or self.width != 0 or self.height != 0:
                raise BrainSensoryAttachmentError("EC0_ATTACHMENT_AUDIO_METADATA_INVALID")
        if not self.source_refs:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_SOURCE_REF_REQUIRED")
        _refs(self.source_refs, code="EC0_ATTACHMENT_SOURCE_REFS_INVALID", limit=MAX_ATTACHMENT_SOURCE_REFS)
        _refs(
            self.provenance_refs,
            code="EC0_ATTACHMENT_PROVENANCE_REFS_INVALID",
            limit=MAX_ATTACHMENT_PROVENANCE_REFS,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "attachment_id": self.attachment_id,
            "kind": self.kind,
            "content_ref": self.content_ref or self.content_sha256,
            "content_sha256": self.content_sha256,
            "media_type": self.media_type,
            "size_bytes": self.size_bytes,
            "observed_at_ms": self.observed_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "freshness": self.freshness,
            "source_refs": list(self.source_refs),
            "provenance_refs": list(self.provenance_refs),
            "width": self.width,
            "height": self.height,
            "duration_ms": self.duration_ms,
            "readonly": True,
            "local_only": True,
            "opaque_reference": True,
            "filesystem_path_exposed": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BrainSensoryAttachmentManifest:
    attachments: tuple[BrainSensoryAttachmentRef, ...]
    digest: str
    total_bytes: int
    required_kinds: tuple[str, ...]
    budget: BrainSensoryAttachmentBudget
    schema: str = BRAIN_SENSORY_ATTACHMENT_MANIFEST_SCHEMA
    contract: str = BRAIN_SENSORY_ATTACHMENT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "attachments": [item.to_dict() for item in self.attachments],
            "digest": self.digest,
            "attachment_count": len(self.attachments),
            "total_bytes": self.total_bytes,
            "required_kinds": list(self.required_kinds),
            "budget": self.budget.to_dict(),
            "raw_media_embedded": False,
            "filesystem_path_exposed": False,
            "execution_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BrainSensoryProviderMaterialization:
    attachment: BrainSensoryAttachmentRef
    data: bytes = field(repr=False)
    schema: str = BRAIN_SENSORY_PROVIDER_MATERIALIZATION_SCHEMA

    def provider_dict(self) -> dict[str, Any]:
        descriptor = self.attachment.to_dict()
        return {
            "schema": self.schema,
            "attachment": descriptor,
            "data_base64": base64.b64encode(self.data).decode("ascii"),
            "encoding": "base64",
            "filesystem_path_exposed": False,
            "readonly": True,
        }


@dataclass(frozen=True, slots=True)
class _PrivateAttachmentLocator:
    ref: BrainSensoryAttachmentRef
    resolved_path: Path = field(repr=False)


class BrainSensoryAttachmentRepository:
    """Trusted local locator table for already-existing sensory artifacts.

    Paths are deliberately private implementation details.  Neither ``to_dict``
    representations nor provider materializations contain the path.
    """

    def __init__(
        self,
        *,
        budget: BrainSensoryAttachmentBudget | None = None,
        max_private_locators: int = MAX_PRIVATE_ATTACHMENT_LOCATORS,
    ) -> None:
        self.budget = budget or BrainSensoryAttachmentBudget()
        if isinstance(max_private_locators, bool) or not isinstance(max_private_locators, int) or max_private_locators <= 0:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_REPOSITORY_CAPACITY_INVALID")
        self.max_private_locators = max_private_locators
        self._locators: dict[str, _PrivateAttachmentLocator] = {}

    def register_file(
        self,
        path: str | Path,
        *,
        kind: str,
        source_refs: Sequence[str],
        provenance_refs: Sequence[str] = (),
        observed_at_ms: int | None = None,
        expires_at_ms: int = 0,
        freshness: str = "FRESH",
        media_type: str = "",
        attachment_id: str = "",
    ) -> BrainSensoryAttachmentRef:
        normalized_kind = _text(kind, code="EC0_ATTACHMENT_KIND_INVALID", limit=64).upper()
        if normalized_kind not in SENSORY_ATTACHMENT_KINDS:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_KIND_UNSUPPORTED")
        refs = _refs(source_refs, code="EC0_ATTACHMENT_SOURCE_REFS_INVALID", limit=MAX_ATTACHMENT_SOURCE_REFS)
        if not refs:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_SOURCE_REF_REQUIRED")
        provenance = _refs(
            provenance_refs,
            code="EC0_ATTACHMENT_PROVENANCE_REFS_INVALID",
            limit=MAX_ATTACHMENT_PROVENANCE_REFS,
        )
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_file():
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_FILE_REQUIRED")
        data = _read_file_bounded(resolved, limit=self.budget.max_single_bytes)
        size = len(data)
        content_sha = _content_hash(data)
        declared_media = str(media_type or "").strip().lower()
        width = height = duration_ms = 0
        if normalized_kind in IMAGE_ATTACHMENT_KINDS:
            detected_media, width, height = inspect_image_bytes(data, media_type=declared_media)
            media = detected_media
        else:
            detected_media, duration_ms = inspect_wav_bytes(data, media_type=declared_media)
            media = detected_media

        now = int(observed_at_ms if observed_at_ms is not None else time.time() * 1000)
        _positive_int(now, code="EC0_ATTACHMENT_OBSERVED_AT_INVALID")
        expiry = int(expires_at_ms or 0)
        _positive_int(expiry, code="EC0_ATTACHMENT_EXPIRES_AT_INVALID", allow_zero=True)
        normalized_freshness = _text(freshness, code="EC0_ATTACHMENT_FRESHNESS_INVALID", limit=32).upper()
        if normalized_freshness not in SENSORY_FRESHNESS_VALUES:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_FRESHNESS_UNSUPPORTED")
        if expiry and expiry <= now:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_EXPIRY_INVALID")

        identity_payload = {
            "kind": normalized_kind,
            "content_sha256": content_sha,
            "media_type": media,
            "source_refs": list(refs),
            "observed_at_ms": now,
            "expires_at_ms": expiry,
            "freshness": normalized_freshness,
            "width": width,
            "height": height,
            "duration_ms": duration_ms,
            "provenance_refs": list(provenance),
        }
        generated_id = "sensory.attachment." + _stable_hash(identity_payload).split(":", 1)[1][:40]
        normalized_id = _text(attachment_id or generated_id, code="EC0_ATTACHMENT_ID_INVALID")
        ref = BrainSensoryAttachmentRef(
            attachment_id=normalized_id,
            kind=normalized_kind,
            content_ref=content_sha,
            content_sha256=content_sha,
            media_type=media,
            size_bytes=size,
            observed_at_ms=now,
            expires_at_ms=expiry,
            freshness=normalized_freshness,
            source_refs=refs,
            provenance_refs=provenance,
            width=width,
            height=height,
            duration_ms=duration_ms,
        )
        existing = self._locators.get(normalized_id)
        if existing is not None:
            if existing.ref.to_dict() != ref.to_dict() or existing.resolved_path != resolved:
                raise BrainSensoryAttachmentError("EC0_ATTACHMENT_IDENTITY_COLLISION")
            return existing.ref
        self.prune_unusable(now_ms=now)
        if len(self._locators) >= self.max_private_locators:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_REPOSITORY_CAPACITY_EXCEEDED")
        self._locators[normalized_id] = _PrivateAttachmentLocator(ref=ref, resolved_path=resolved)
        return ref

    def contains(self, attachment_id: str) -> bool:
        return str(attachment_id or "").strip() in self._locators

    def private_locator_count(self) -> int:
        return len(self._locators)

    def discard(self, attachment_id: str) -> bool:
        normalized = str(attachment_id or "").strip()
        if not normalized:
            return False
        return self._locators.pop(normalized, None) is not None

    def clear(self) -> int:
        count = len(self._locators)
        self._locators.clear()
        return count

    def prune_unusable(self, *, now_ms: int | None = None) -> int:
        """Drop locators whose evidence can no longer be legally materialized.

        This is repository-lifetime hygiene only; it never makes evidence fresh.
        """

        now = int(now_ms if now_ms is not None else time.time() * 1000)
        remove: list[str] = []
        for attachment_id, locator in self._locators.items():
            try:
                validate_attachment_freshness(locator.ref, now_ms=now, budget=self.budget)
            except BrainSensoryAttachmentError:
                remove.append(attachment_id)
        for attachment_id in remove:
            self._locators.pop(attachment_id, None)
        return len(remove)

    def materialize(
        self,
        ref: BrainSensoryAttachmentRef,
        *,
        now_ms: int | None = None,
        budget: BrainSensoryAttachmentBudget | None = None,
    ) -> BrainSensoryProviderMaterialization:
        if not isinstance(ref, BrainSensoryAttachmentRef):
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_REF_TYPE_INVALID")
        locator = self._locators.get(ref.attachment_id)
        if locator is None:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_NOT_REGISTERED")
        if locator.ref.to_dict() != ref.to_dict():
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_REFERENCE_BINDING_MISMATCH")
        policy = budget or self.budget
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        validate_attachment_freshness(ref, now_ms=now, budget=policy)
        data = _read_file_bounded(locator.resolved_path, limit=policy.max_single_bytes)
        if len(data) != ref.size_bytes:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_SIZE_CHANGED")
        if _content_hash(data) != ref.content_sha256:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_CONTENT_TAMPERED")
        if ref.kind in IMAGE_ATTACHMENT_KINDS:
            media, width, height = inspect_image_bytes(data, media_type=ref.media_type)
            if media != ref.media_type or width != ref.width or height != ref.height:
                raise BrainSensoryAttachmentError("EC0_ATTACHMENT_IMAGE_METADATA_CHANGED")
        else:
            media, duration_ms = inspect_wav_bytes(data, media_type=ref.media_type)
            if media != "audio/wav" or ref.media_type not in SUPPORTED_AUDIO_MEDIA_TYPES or duration_ms != ref.duration_ms:
                raise BrainSensoryAttachmentError("EC0_ATTACHMENT_AUDIO_METADATA_CHANGED")
        validate_attachment_budget(ref, budget=policy)
        return BrainSensoryProviderMaterialization(attachment=ref, data=data)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": BRAIN_SENSORY_ATTACHMENT_DIAGNOSTICS_SCHEMA,
            "contract": BRAIN_SENSORY_ATTACHMENT_CONTRACT,
            "registered_attachment_count": len(self._locators),
            "max_private_locators": self.max_private_locators,
            "budget": self.budget.to_dict(),
            "filesystem_paths_exposed": False,
            "provider_filesystem_paths_exposed": False,
            "raw_media_in_be1_context": False,
            "capture_scheduler_present": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "lan_public_network_authority": False,
        }


def validate_attachment_freshness(
    ref: BrainSensoryAttachmentRef,
    *,
    now_ms: int,
    budget: BrainSensoryAttachmentBudget,
) -> None:
    if ref.freshness != "FRESH":
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_NOT_FRESH")
    if ref.expires_at_ms and now_ms > ref.expires_at_ms:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_EXPIRED")
    age = max(0, int(now_ms) - int(ref.observed_at_ms))
    if age > budget.max_fresh_age_ms:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_STALE_BY_AGE")


def validate_attachment_budget(ref: BrainSensoryAttachmentRef, *, budget: BrainSensoryAttachmentBudget) -> None:
    if ref.size_bytes > budget.max_single_bytes:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_SINGLE_BYTE_BUDGET_EXCEEDED")
    if ref.kind in IMAGE_ATTACHMENT_KINDS:
        if ref.width > budget.max_image_width or ref.height > budget.max_image_height:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_IMAGE_DIMENSION_BUDGET_EXCEEDED")
        if ref.width * ref.height > budget.max_image_pixels:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_IMAGE_PIXEL_BUDGET_EXCEEDED")
    if ref.kind in AUDIO_ATTACHMENT_KINDS and ref.duration_ms > budget.max_audio_duration_ms:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_AUDIO_DURATION_BUDGET_EXCEEDED")


def build_attachment_manifest(
    attachments: Sequence[BrainSensoryAttachmentRef] = (),
    *,
    budget: BrainSensoryAttachmentBudget | None = None,
) -> BrainSensoryAttachmentManifest:
    policy = budget or BrainSensoryAttachmentBudget()
    if not isinstance(attachments, (tuple, list)):
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_SET_INVALID")
    if len(attachments) > policy.max_attachment_count:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_COUNT_BUDGET_EXCEEDED")
    ids: set[str] = set()
    total = 0
    normalized: list[BrainSensoryAttachmentRef] = []
    required_kinds: list[str] = []
    for ref in attachments:
        if not isinstance(ref, BrainSensoryAttachmentRef):
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_REF_TYPE_INVALID")
        if ref.attachment_id in ids:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_DUPLICATE_IDENTITY")
        ids.add(ref.attachment_id)
        validate_attachment_budget(ref, budget=policy)
        total += ref.size_bytes
        if total > policy.max_total_bytes:
            raise BrainSensoryAttachmentError("EC0_ATTACHMENT_TOTAL_BYTE_BUDGET_EXCEEDED")
        normalized.append(ref)
        if ref.kind not in required_kinds:
            required_kinds.append(ref.kind)
    public = [item.to_dict() for item in normalized]
    digest = _stable_hash({"attachments": public, "budget": policy.to_dict()})
    return BrainSensoryAttachmentManifest(
        attachments=tuple(normalized),
        digest=digest,
        total_bytes=total,
        required_kinds=tuple(required_kinds),
        budget=policy,
    )


def materialize_attachment_manifest(
    repository: BrainSensoryAttachmentRepository,
    manifest: BrainSensoryAttachmentManifest,
    *,
    now_ms: int | None = None,
    budget: BrainSensoryAttachmentBudget | None = None,
) -> tuple[BrainSensoryProviderMaterialization, ...]:
    if not isinstance(repository, BrainSensoryAttachmentRepository):
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_REPOSITORY_REQUIRED")
    if not isinstance(manifest, BrainSensoryAttachmentManifest):
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_MANIFEST_TYPE_INVALID")
    policy = budget or manifest.budget
    rebuilt = build_attachment_manifest(manifest.attachments, budget=policy)
    if rebuilt.digest != manifest.digest:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_MANIFEST_DIGEST_MISMATCH")
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    result = tuple(repository.materialize(ref, now_ms=now, budget=policy) for ref in manifest.attachments)
    if sum(len(item.data) for item in result) > policy.max_total_bytes:
        raise BrainSensoryAttachmentError("EC0_ATTACHMENT_TOTAL_BYTE_BUDGET_EXCEEDED")
    return result


def provider_capability_supports_manifest(
    supported_kinds: Iterable[str],
    manifest: BrainSensoryAttachmentManifest,
) -> bool:
    normalized = {str(item or "").strip().upper() for item in supported_kinds if str(item or "").strip()}
    return set(manifest.required_kinds).issubset(normalized)


def brain_sensory_attachment_authority_facts() -> dict[str, Any]:
    return {
        "schema": "brain_sensory_attachment_authority_facts_v0_1",
        "contract": BRAIN_SENSORY_ATTACHMENT_CONTRACT,
        "provider_neutral_reference_contract_present": True,
        "content_addressed_integrity_required": True,
        "freshness_preserved": True,
        "provenance_preserved": True,
        "strict_budget_required": True,
        "provider_capability_match_required": True,
        "private_local_locator_only": True,
        "provider_receives_filesystem_path": False,
        "raw_media_embedded_in_be1_context": False,
        "capture_scheduler_present": False,
        "continuous_video_runtime_present": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "memory_write_authority": False,
        "scene_truth_authority": False,
        "capability_admission_authority": False,
        "trust_authority": False,
        "lan_public_network_authority": False,
        "nc1_authority": False,
    }


__all__ = [
    "BRAIN_SENSORY_ATTACHMENT_CONTRACT",
    "BRAIN_SENSORY_ATTACHMENT_REF_SCHEMA",
    "BRAIN_SENSORY_ATTACHMENT_MANIFEST_SCHEMA",
    "BRAIN_SENSORY_PROVIDER_MATERIALIZATION_SCHEMA",
    "SENSORY_ATTACHMENT_KINDS",
    "IMAGE_ATTACHMENT_KINDS",
    "AUDIO_ATTACHMENT_KINDS",
    "MAX_PRIVATE_ATTACHMENT_LOCATORS",
    "BrainSensoryAttachmentError",
    "BrainSensoryAttachmentBudget",
    "BrainSensoryAttachmentRef",
    "BrainSensoryAttachmentManifest",
    "BrainSensoryProviderMaterialization",
    "BrainSensoryAttachmentRepository",
    "inspect_image_bytes",
    "inspect_wav_bytes",
    "validate_attachment_freshness",
    "validate_attachment_budget",
    "build_attachment_manifest",
    "materialize_attachment_manifest",
    "provider_capability_supports_manifest",
    "brain_sensory_attachment_authority_facts",
]
