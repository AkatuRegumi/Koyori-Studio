from __future__ import annotations

"""Layer 5F data-only local asset importer for synthetic dataset authoring.

The importer accepts only user-selected local image files. It extracts a bounded
mask/bbox/sprite representation and stores it as a relocatable sidecar under an
existing AnnotationProject. It has no Runner, RuntimePlan, input, capture-session,
model-inference, or model-promotion authority.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import io
import json
import math
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Iterator, Mapping, Sequence
import uuid

import cv2
import numpy as np
from PIL import Image

from .training_dataset_project import AnnotationProjectStore, BoundingBox, TrainingDatasetProjectError

ASSET_LIBRARY_SCHEMA = "training_asset_library_v0_1"
ASSET_LIBRARY_CONTRACT = (
    "user_selected_local_asset_alpha_or_chroma_key_mask_bbox_sprite_sheet_split_relocatable_"
    "hash_pinned_data_only_no_runner_no_runtimeplan_no_input_no_capture_no_model_promotion_v0_1"
)
ASSET_RECORD_SCHEMA = "training_asset_record_v0_1"
ASSET_IMPORTER_PROFILE_SCHEMA = "asset_import_profile_v0_1"
ASSET_LIBRARY_FILENAME = "asset_library.json"
ASSET_LIBRARY_DIRNAME = "asset_library"
ASSET_SPRITE_DIRNAME = "sprites"
ASSET_MASK_DIRNAME = "masks"
SUPPORTED_ASSET_SUFFIXES = {".png", ".webp", ".bmp", ".tga", ".jpg", ".jpeg"}
MASK_CLASS_CORRECTIONS = "mask_class_corrections"
EXTRACTION_MODES = {"alpha", "chroma_key"}
SPRITE_BLEND_MODES = ("normal", "additive", "screen")


class AssetDatasetImporterError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_bytes(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _sha256_value(value: Any) -> str:
    return _sha256_bytes(_canonical_json(value).encode("utf-8"))


def _extras(payload: Mapping[str, Any], known: set[str]) -> dict[str, Any]:
    return {str(k): deepcopy(v) for k, v in payload.items() if str(k) not in known}


def _merged(extras: Mapping[str, Any], canonical: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(dict(extras))
    result.update(deepcopy(dict(canonical)))
    return result


def _relative_posix(value: str) -> str:
    text = str(value or "").replace("\\", "/").strip()
    path = Path(text)
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not text or path.is_absolute() or text.startswith("/") or not parts or any(part == ".." for part in parts):
        raise AssetDatasetImporterError("ASSET_PATH_INVALID", text)
    return "/".join(parts)


def _library_hash(payload: Mapping[str, Any]) -> str:
    canonical = {str(k): deepcopy(v) for k, v in payload.items() if str(k) != "library_hash"}
    return _sha256_value(canonical)


@dataclass(frozen=True)
class AssetImportProfile:
    mode: str = "alpha"
    alpha_threshold: int = 1
    key_color_rgb: tuple[int, int, int] = (0, 0, 0)
    color_tolerance: int = 12
    min_component_area: int = 1
    erode_px: int = 0
    dilate_px: int = 0
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = ASSET_IMPORTER_PROFILE_SCHEMA
    blend_mode: str = "normal"

    def __post_init__(self) -> None:
        if self.mode not in EXTRACTION_MODES:
            raise AssetDatasetImporterError("ASSET_EXTRACTION_MODE_UNSUPPORTED", self.mode)
        if self.blend_mode not in SPRITE_BLEND_MODES:
            raise AssetDatasetImporterError("ASSET_BLEND_MODE_UNSUPPORTED", self.blend_mode)
        for name, value, minimum, maximum in (
            ("alpha_threshold", self.alpha_threshold, 0, 255),
            ("color_tolerance", self.color_tolerance, 0, 255),
            ("min_component_area", self.min_component_area, 1, 1_000_000_000),
            ("erode_px", self.erode_px, 0, 64),
            ("dilate_px", self.dilate_px, 0, 64),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not (minimum <= value <= maximum):
                raise AssetDatasetImporterError("ASSET_IMPORT_PROFILE_INVALID", name)
        if len(self.key_color_rgb) != 3 or any(
            isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 255 for v in self.key_color_rgb
        ):
            raise AssetDatasetImporterError("ASSET_KEY_COLOR_INVALID")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AssetImportProfile":
        if not isinstance(payload, Mapping):
            raise AssetDatasetImporterError("ASSET_IMPORT_PROFILE_OBJECT_REQUIRED")
        schema = str(payload.get("schema", ASSET_IMPORTER_PROFILE_SCHEMA) or ASSET_IMPORTER_PROFILE_SCHEMA)
        if schema != ASSET_IMPORTER_PROFILE_SCHEMA:
            raise AssetDatasetImporterError("ASSET_IMPORT_PROFILE_SCHEMA_UNSUPPORTED", schema)
        key = payload.get("key_color_rgb", [0, 0, 0])
        if not isinstance(key, Sequence) or isinstance(key, (str, bytes)) or len(key) != 3:
            raise AssetDatasetImporterError("ASSET_KEY_COLOR_INVALID")
        return cls(
            mode=str(payload.get("mode", "alpha") or "alpha"),
            alpha_threshold=int(payload.get("alpha_threshold", 1)),
            key_color_rgb=(int(key[0]), int(key[1]), int(key[2])),
            color_tolerance=int(payload.get("color_tolerance", 12)),
            min_component_area=int(payload.get("min_component_area", 1)),
            erode_px=int(payload.get("erode_px", 0)),
            dilate_px=int(payload.get("dilate_px", 0)),
            blend_mode=str(payload.get("blend_mode", "normal")),
            extras=_extras(
                payload,
                {
                    "schema", "mode", "alpha_threshold", "key_color_rgb", "color_tolerance",
                    "min_component_area", "erode_px", "dilate_px", "blend_mode",
                },
            ),
            schema=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            {key: value for key, value in self.extras.items() if key != "blend_mode"},
            {
                "schema": self.schema,
                "mode": self.mode,
                "alpha_threshold": self.alpha_threshold,
                "key_color_rgb": list(self.key_color_rgb),
                "color_tolerance": self.color_tolerance,
                "min_component_area": self.min_component_area,
                "erode_px": self.erode_px,
                "dilate_px": self.dilate_px,
                **({"blend_mode": self.blend_mode} if self.blend_mode != "normal" else {}),
            },
        )


@dataclass(frozen=True)
class TrainingAssetRecord:
    asset_id: str
    source_name: str
    source_sha256: str
    source_width: int
    source_height: int
    source_region: BoundingBox
    sprite_relative_path: str
    mask_relative_path: str
    sprite_width: int
    sprite_height: int
    opaque_pixel_count: int
    extraction_profile: AssetImportProfile
    source_kind: str = "local_image"
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = ASSET_RECORD_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TrainingAssetRecord":
        if not isinstance(payload, Mapping):
            raise AssetDatasetImporterError("ASSET_RECORD_OBJECT_REQUIRED")
        schema = str(payload.get("schema", ASSET_RECORD_SCHEMA) or ASSET_RECORD_SCHEMA)
        if schema != ASSET_RECORD_SCHEMA:
            raise AssetDatasetImporterError("ASSET_RECORD_SCHEMA_UNSUPPORTED", schema)
        record = cls(
            asset_id=str(payload.get("asset_id", "") or "").strip(),
            source_name=str(payload.get("source_name", "") or "").strip(),
            source_sha256=str(payload.get("source_sha256", "") or "").lower(),
            source_width=int(payload.get("source_width", 0)),
            source_height=int(payload.get("source_height", 0)),
            source_region=BoundingBox.from_dict(payload.get("source_region", {})),
            sprite_relative_path=_relative_posix(str(payload.get("sprite_relative_path", "") or "")),
            mask_relative_path=_relative_posix(str(payload.get("mask_relative_path", "") or "")),
            sprite_width=int(payload.get("sprite_width", 0)),
            sprite_height=int(payload.get("sprite_height", 0)),
            opaque_pixel_count=int(payload.get("opaque_pixel_count", 0)),
            extraction_profile=AssetImportProfile.from_dict(payload.get("extraction_profile", {})),
            source_kind=str(payload.get("source_kind", "local_image") or "local_image"),
            extras=_extras(
                payload,
                {
                    "schema", "asset_id", "source_name", "source_sha256", "source_width", "source_height",
                    "source_region", "sprite_relative_path", "mask_relative_path", "sprite_width", "sprite_height",
                    "opaque_pixel_count", "extraction_profile", "source_kind",
                },
            ),
            schema=schema,
        )
        if not record.asset_id or not record.source_name:
            raise AssetDatasetImporterError("ASSET_RECORD_IDENTITY_INVALID")
        if not record.source_sha256.startswith("sha256:") or len(record.source_sha256) != 71:
            raise AssetDatasetImporterError("ASSET_SOURCE_HASH_INVALID", record.asset_id)
        if record.source_width <= 0 or record.source_height <= 0 or record.sprite_width <= 0 or record.sprite_height <= 0:
            raise AssetDatasetImporterError("ASSET_DIMENSIONS_INVALID", record.asset_id)
        if record.opaque_pixel_count <= 0:
            raise AssetDatasetImporterError("ASSET_MASK_EMPTY", record.asset_id)
        return record

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            self.extras,
            {
                "schema": self.schema,
                "asset_id": self.asset_id,
                "source_name": self.source_name,
                "source_sha256": self.source_sha256,
                "source_width": self.source_width,
                "source_height": self.source_height,
                "source_region": self.source_region.to_dict(),
                "sprite_relative_path": self.sprite_relative_path,
                "mask_relative_path": self.mask_relative_path,
                "sprite_width": self.sprite_width,
                "sprite_height": self.sprite_height,
                "opaque_pixel_count": self.opaque_pixel_count,
                "extraction_profile": self.extraction_profile.to_dict(),
                "source_kind": self.source_kind,
            },
        )


@dataclass(frozen=True)
class TrainingAssetLibrary:
    project_id: str
    revision: int
    assets: tuple[TrainingAssetRecord, ...]
    library_hash: str
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = ASSET_LIBRARY_SCHEMA
    contract: str = ASSET_LIBRARY_CONTRACT

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TrainingAssetLibrary":
        if not isinstance(payload, Mapping):
            raise AssetDatasetImporterError("ASSET_LIBRARY_OBJECT_REQUIRED")
        schema = str(payload.get("schema", "") or "")
        contract = str(payload.get("contract", "") or "")
        if schema != ASSET_LIBRARY_SCHEMA:
            raise AssetDatasetImporterError("ASSET_LIBRARY_SCHEMA_UNSUPPORTED", schema)
        if contract != ASSET_LIBRARY_CONTRACT:
            raise AssetDatasetImporterError("ASSET_LIBRARY_CONTRACT_UNSUPPORTED", contract)
        revision = payload.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise AssetDatasetImporterError("ASSET_LIBRARY_REVISION_INVALID")
        asset_payloads = payload.get("assets", [])
        if not isinstance(asset_payloads, list):
            raise AssetDatasetImporterError("ASSET_LIBRARY_ASSETS_INVALID")
        library = cls(
            project_id=str(payload.get("project_id", "") or "").strip(),
            revision=revision,
            assets=tuple(TrainingAssetRecord.from_dict(item) for item in asset_payloads),
            library_hash=str(payload.get("library_hash", "") or "").lower(),
            extras=_extras(payload, {"schema", "contract", "project_id", "revision", "assets", "library_hash"}),
            schema=schema,
            contract=contract,
        )
        if not library.project_id:
            raise AssetDatasetImporterError("ASSET_LIBRARY_PROJECT_ID_INVALID")
        ids = [item.asset_id for item in library.assets]
        if len(ids) != len(set(ids)):
            raise AssetDatasetImporterError("ASSET_LIBRARY_DUPLICATE_ASSET_ID")
        if library.library_hash != _library_hash(library.to_dict()):
            raise AssetDatasetImporterError("ASSET_LIBRARY_HASH_MISMATCH")
        return library

    def to_dict(self) -> dict[str, Any]:
        return _merged(
            self.extras,
            {
                "schema": self.schema,
                "contract": self.contract,
                "project_id": self.project_id,
                "revision": self.revision,
                "assets": [item.to_dict() for item in self.assets],
                "library_hash": self.library_hash,
            },
        )


@dataclass(frozen=True)
class AssetImportResult:
    library: TrainingAssetLibrary
    imported_assets: tuple[TrainingAssetRecord, ...]
    deduplicated_asset_ids: tuple[str, ...] = ()
    skipped_sources: tuple[str, ...] = ()
    candidate_count: int = 0


@dataclass(frozen=True)
class AssetRemovalResult:
    library: TrainingAssetLibrary
    removed_assets: tuple[TrainingAssetRecord, ...]
    orphaned_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class _PreparedAsset:
    record: TrainingAssetRecord
    sprite_png: bytes
    mask_png: bytes
    auxiliary_files: tuple[tuple[str, bytes], ...] = ()


class TrainingAssetLibraryStore:
    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.annotation_store = AnnotationProjectStore(self.project_root)
        self.root = self.project_root / ASSET_LIBRARY_DIRNAME
        self.path = self.root / ASSET_LIBRARY_FILENAME
        self.sprite_root = self.root / ASSET_SPRITE_DIRNAME
        self.mask_root = self.root / ASSET_MASK_DIRNAME
        self._lock_path = self.root / f".{ASSET_LIBRARY_FILENAME}.lock"
        self._thread_lock = threading.RLock()

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _with_hash(project_id: str, revision: int, assets: Sequence[TrainingAssetRecord], extras: Mapping[str, Any] | None = None) -> TrainingAssetLibrary:
        payload = {
            **deepcopy(dict(extras or {})),
            "schema": ASSET_LIBRARY_SCHEMA,
            "contract": ASSET_LIBRARY_CONTRACT,
            "project_id": project_id,
            "revision": revision,
            "assets": [item.to_dict() for item in assets],
            "library_hash": "sha256:" + "0" * 64,
        }
        payload["library_hash"] = _library_hash(payload)
        return TrainingAssetLibrary.from_dict(payload)

    def _load_unlocked(self) -> TrainingAssetLibrary:
        annotation_project = self.annotation_store.load(verify_frame_files=False)
        if not self.path.exists():
            return self._with_hash(annotation_project.project_id, 0, ())
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AssetDatasetImporterError("ASSET_LIBRARY_READ_FAILED", str(exc)) from exc
        library = TrainingAssetLibrary.from_dict(payload)
        if library.project_id != annotation_project.project_id:
            raise AssetDatasetImporterError("ASSET_LIBRARY_PROJECT_MISMATCH")
        self._verify_files_unlocked(library)
        return library

    def load(self) -> TrainingAssetLibrary:
        with self._thread_lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def _verify_files_unlocked(self, library: TrainingAssetLibrary) -> None:
        for asset in library.assets:
            files=[(asset.sprite_relative_path,asset.extras.get("sprite_sha256","")),
                (asset.mask_relative_path,asset.extras.get("mask_sha256",""))]
            if "reviewed_mask_provenance" in asset.extras:
                files.extend((_relative_posix(f["path"]),f["sha256"]) for f in asset.extras.get("provenance_files",[]))
            for relative,expected in files:
                path = (self.project_root / relative).resolve(strict=False)
                try:
                    path.relative_to(self.project_root)
                except ValueError as exc:
                    raise AssetDatasetImporterError("ASSET_FILE_ESCAPES_PROJECT", relative) from exc
                if not path.is_file():
                    raise AssetDatasetImporterError("ASSET_FILE_MISSING", relative)
                expected_key = relative
                expected = str(expected or "")
                if not expected.startswith("sha256:"):
                    raise AssetDatasetImporterError("ASSET_FILE_HASH_MISSING", f"{asset.asset_id}:{expected_key}")
                actual = _sha256_bytes(path.read_bytes())
                if actual != expected:
                    raise AssetDatasetImporterError(
                        "ASSET_FILE_HASH_MISMATCH",
                        f"asset_id={asset.asset_id};path={relative};expected={expected};actual={actual}",
                    )

    def _atomic_write_library(self, library: TrainingAssetLibrary) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        text = json.dumps(library.to_dict(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n", prefix=".asset_library.", suffix=".tmp", dir=self.root, delete=False
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    @staticmethod
    def _value_contains_asset_id(value: Any, asset_id: str) -> bool:
        if isinstance(value, Mapping):
            return any(
                TrainingAssetLibraryStore._value_contains_asset_id(item, asset_id)
                for item in value.values()
            )
        if isinstance(value, (list, tuple, set)):
            return any(
                TrainingAssetLibraryStore._value_contains_asset_id(item, asset_id)
                for item in value
            )
        return isinstance(value, str) and value == asset_id

    def remove_assets(
        self,
        asset_ids: Sequence[str],
        *,
        expected_revision: int | None = None,
    ) -> AssetRemovalResult:
        """Remove unreferenced asset-library entries in one revision.

        Existing synthetic provenance is protected: if an AnnotationProject frame,
        annotation, track, or project extra still references an asset id, removal
        fails closed rather than making historical synthetic truth unverifiable.
        """

        requested = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in asset_ids
                if str(item or "").strip()
            )
        )
        if not requested:
            raise AssetDatasetImporterError("ASSET_REMOVE_SELECTION_REQUIRED")

        with self._thread_lock:
            with self._exclusive_file_lock():
                library = self._load_unlocked()
                if expected_revision is not None and library.revision != expected_revision:
                    raise AssetDatasetImporterError(
                        "ASSET_LIBRARY_REVISION_CONFLICT",
                        f"expected={expected_revision};actual={library.revision}",
                    )
                by_id = {item.asset_id: item for item in library.assets}
                missing = [asset_id for asset_id in requested if asset_id not in by_id]
                if missing:
                    raise AssetDatasetImporterError(
                        "ASSET_REMOVE_NOT_FOUND",
                        ",".join(missing[:20]),
                    )

                project = self.annotation_store.load(verify_frame_files=False)
                project_payload = project.to_dict()
                if any(self._value_contains_asset_id(library.extras.get(MASK_CLASS_CORRECTIONS,{}), a)
                        for a in requested):
                    raise AssetDatasetImporterError('ASSET_REMOVE_REFERENCED_BY_CLASS_CORRECTION')
                referenced = [
                    asset_id
                    for asset_id in requested
                    if self._value_contains_asset_id(project_payload, asset_id)
                ]
                if referenced:
                    raise AssetDatasetImporterError(
                        "ASSET_REMOVE_REFERENCED_BY_ANNOTATION_PROJECT",
                        ",".join(referenced[:20]),
                    )

                requested_set = set(requested)
                removed = tuple(
                    item for item in library.assets if item.asset_id in requested_set
                )
                remaining = tuple(
                    item for item in library.assets if item.asset_id not in requested_set
                )
                committed = self._with_hash(
                    library.project_id,
                    library.revision + 1,
                    remaining,
                    library.extras,
                )
                # Publish library truth first. If a later best-effort file cleanup
                # fails, an unreferenced orphan file is harmless; the reverse order
                # could leave the durable library pointing at a missing file.
                self._atomic_write_library(committed)

                orphaned: list[str] = []
                for asset in removed:
                    for relative in (
                        asset.sprite_relative_path,
                        asset.mask_relative_path,
                    ):
                        target = self.project_root / relative
                        try:
                            target.unlink(missing_ok=True)
                        except OSError:
                            orphaned.append(relative)

                return AssetRemovalResult(
                    library=committed,
                    removed_assets=removed,
                    orphaned_files=tuple(orphaned),
                )

    def import_asset(
        self,
        source_path: str | Path,
        *,
        profile: AssetImportProfile,
        expected_revision: int | None = None,
    ) -> AssetImportResult:
        path = Path(source_path).expanduser().resolve(strict=True)
        if path.suffix.lower() not in SUPPORTED_ASSET_SUFFIXES:
            raise AssetDatasetImporterError("ASSET_FORMAT_UNSUPPORTED", path.suffix)
        source_bytes = path.read_bytes()
        image, had_alpha = _decode_rgba(source_bytes)
        prepared = _prepare_asset(
            image,
            source_sha256=_sha256_bytes(source_bytes),
            source_name=path.name,
            source_region=BoundingBox(0.0, 0.0, float(image.shape[1]), float(image.shape[0])),
            profile=profile,
            had_alpha=had_alpha,
            source_kind="local_image",
        )
        result = self._commit_prepared((prepared,), expected_revision=expected_revision)
        return AssetImportResult(
            library=result.library,
            imported_assets=result.imported_assets,
            deduplicated_asset_ids=result.deduplicated_asset_ids,
            candidate_count=1,
        )

    def review_mask_candidates(self, bundle_path, candidate_ids, *, decision, visibility="UNKNOWN",
            class_name="", inspected=False, correction_path=None, expected_revision=None,source_root=None):
        """Explicit human review, persisted in the existing library extras/CAS."""
        from .reviewed_mask_assets import load_mask_bundle,mask_review_receipt,read_binary_mask,REVIEW_KEY,require_separate_destination
        bundle=load_mask_bundle(bundle_path,source_root=source_root)
        require_separate_destination(bundle,self.project_root)
        ids=tuple(dict.fromkeys(candidate_ids))
        if not ids: raise AssetDatasetImporterError("MASK_REVIEW_SELECTION_REQUIRED")
        rows=[bundle.candidate(identity) for identity in ids]
        receipts=[mask_review_receipt(bundle,row,decision=decision,visibility=visibility,
            class_name=class_name,inspected=inspected) for row in rows]
        if decision=="QUALIFIED":self.require_mask_class(class_name.strip())
        correction=None
        if correction_path:
            if len(rows)!=1: raise AssetDatasetImporterError("MASK_REVIEW_SINGLE_CORRECTION_REQUIRED")
            path=Path(correction_path).resolve(strict=True)
            if path.stat().st_size>32*1024**2:raise AssetDatasetImporterError("MASK_REVIEW_FILE_BUDGET")
            read_binary_mask(path,(rows[0]["width"],rows[0]["height"]))
            payload=path.read_bytes();sha=_sha256_bytes(payload)
            relative=f"asset_library/masks/review.{sha.split(':')[1]}.png"
            receipts[0].update(correction_relative_path=relative,effective_mask_sha256=sha)
            correction=(relative,payload)
        with self._thread_lock:
            with self._exclusive_file_lock():
                library=self._load_unlocked()
                if expected_revision is not None and library.revision!=expected_revision:
                    raise AssetDatasetImporterError("ASSET_LIBRARY_REVISION_CONFLICT")
                extras=deepcopy(library.extras);reviews=extras.setdefault(REVIEW_KEY,{})
                if correction is None:
                    for receipt in receipts:
                        prior=reviews.get(receipt["candidate_id"],{})
                        if prior.get("bundle_hash")==receipt["bundle_hash"] and prior.get("correction_relative_path"):
                            receipt.update({k:prior[k] for k in ("correction_relative_path","effective_mask_sha256")})
                reviews.update({r["candidate_id"]:r for r in receipts})
                if len(reviews)>2000:raise AssetDatasetImporterError("MASK_REVIEW_HISTORY_BUDGET")
                if extras==library.extras:return library
                published=None;temp=None
                try:
                    if correction:
                        relative,payload=correction;target=self.project_root/relative
                        target.parent.mkdir(parents=True,exist_ok=True)
                        if target.exists():
                            if target.read_bytes()!=payload:raise AssetDatasetImporterError("ASSET_FILE_COLLISION")
                        else:
                            temp=target.with_name('.'+target.name+'.'+uuid.uuid4().hex+'.tmp')
                            temp.write_bytes(payload);os.replace(temp,target);published=target
                    committed=self._with_hash(library.project_id,library.revision+1,library.assets,extras)
                    self._atomic_write_library(committed)
                    return committed
                except Exception:
                    if published is not None:published.unlink(missing_ok=True)
                    raise
                finally:
                    if temp is not None:temp.unlink(missing_ok=True)

    def import_reviewed_masks(self,bundle_path,candidate_ids,*,expected_revision=None,source_root=None):
        from .reviewed_mask_assets import load_mask_bundle,prepare_reviewed_asset,verify_bundle_source,REVIEW_KEY,require_separate_destination
        bundle=load_mask_bundle(bundle_path,source_root=source_root);ids=tuple(dict.fromkeys(candidate_ids))
        require_separate_destination(bundle,self.project_root)
        if not ids:raise AssetDatasetImporterError("MASK_REVIEW_SELECTION_REQUIRED")
        library=self.load()
        if expected_revision is not None and library.revision!=expected_revision:
            raise AssetDatasetImporterError("ASSET_LIBRARY_REVISION_CONFLICT")
        prepared=[]
        for identity in ids:
            row=bundle.candidate(identity);receipt=library.extras.get(REVIEW_KEY,{}).get(identity,{})
            if receipt.get('decision') == 'QUALIFIED':
                self.require_mask_class(receipt.get('semantic_class_name', ''), historical=True)
            prepared.append(prepare_reviewed_asset(bundle,row,receipt,self.project_root))
        verify_bundle_source(bundle)
        result=self._commit_prepared(prepared,expected_revision=library.revision)
        return replace(result,candidate_count=len(prepared))

    def require_mask_class(self, name, *, historical=False):
        project = self.annotation_store.load(verify_frame_files=False)
        names = project.class_ids_by_name() if historical else {c.name for c in project.classes}
        if name not in names:
            raise AssetDatasetImporterError("MASK_REVIEW_CLASS_NOT_IN_DATASET",
                f"{name!r}；请通过‘纠正历史误填类别…’预检后改类，不会自动映射。")

    @staticmethod
    def active_assets(library):
        """Historical records remain addressable; new composition uses successors."""
        superseded = {old for h in library.extras.get(MASK_CLASS_CORRECTIONS, {}).values()
            if h.get('status') == 'APPLIED' for old in h['asset_replacements']}
        return tuple(a for a in library.assets if a.asset_id not in superseded)

    def _class_successor(self, asset, review):
        # The formal reviewed-mask importer always starts from the full RGB frame.
        # Verify that exact identity before deriving a new metadata revision. Do
        # not reconstruct RGB pixels, recrop, reencode, or guess an old endpoint.
        proof = deepcopy(asset.extras.get('reviewed_mask_provenance', {}))
        profile = asset.extraction_profile
        if (asset.source_kind != 'human_reviewed_video_mask' or
                profile.extras.get('reviewed_mask_identity') != _sha256_value(proof)):
            raise AssetDatasetImporterError('MASK_CLASS_ASSET_IDENTITY_UNPROVEN', asset.asset_id)
        original_region = BoundingBox(0., 0., float(asset.source_width), float(asset.source_height))
        def identity(p):
            return 'asset.' + _sha256_value({'source_sha256': asset.source_sha256,
                'source_name': asset.source_name, 'source_region': original_region.to_dict(),
                'profile': p.to_dict(), 'mask_sha256': asset.extras['mask_sha256']}).split(':')[1][:32]
        if identity(profile) != asset.asset_id:
            raise AssetDatasetImporterError('MASK_CLASS_ASSET_IDENTITY_UNPROVEN', asset.asset_id)
        proof['review'] = deepcopy(review)
        profile = replace(profile, extras={**profile.extras, 'reviewed_mask_identity': _sha256_value(proof)})
        new_id = identity(profile)
        extras = deepcopy(asset.extras);extras['reviewed_mask_provenance'] = proof
        auxiliary = []
        original_path = f'asset_library/masks/{asset.asset_id}.original.png'
        for f in extras.get('provenance_files', []):
            if f['path'] == original_path:
                payload = (self.project_root / original_path).read_bytes()
                f['path'] = f'asset_library/masks/{new_id}.original.png'
                auxiliary.append((f['path'], payload))
        if len(auxiliary) != 1:
            raise AssetDatasetImporterError('MASK_CLASS_ORIGINAL_MASK_REQUIRED', asset.asset_id)
        record = replace(asset, asset_id=new_id, extraction_profile=profile, extras=extras,
            sprite_relative_path=f'asset_library/sprites/{new_id}.png',
            mask_relative_path=f'asset_library/masks/{new_id}.png')
        return _PreparedAsset(record, (self.project_root/asset.sprite_relative_path).read_bytes(),
            (self.project_root/asset.mask_relative_path).read_bytes(), tuple(auxiliary))

    def _mask_class_plan(self, library, source_class, target_class, candidate_ids):
        from .reviewed_mask_assets import REVIEW_KEY
        project = self.annotation_store.load(verify_frame_files=False)
        if target_class not in {c.name for c in project.classes} or source_class == target_class:
            raise AssetDatasetImporterError('MASK_CLASS_TARGET_INVALID')
        reviews = library.extras.get(REVIEW_KEY, {})
        ids = tuple(sorted(set(candidate_ids))) if candidate_ids is not None else tuple(sorted(
            k for k, r in reviews.items() if r.get('semantic_class_name') == source_class))
        if not ids:raise AssetDatasetImporterError('MASK_CLASS_SELECTION_REQUIRED')
        corrected = {};prepared = [];replacements = {};frames = []
        for cid in ids:
            r = reviews.get(cid, {})
            if (r.get('candidate_id') != cid or r.get('semantic_class_name') != source_class or
                    r.get('decision') != 'QUALIFIED' or r.get('human_inspected') is not True or
                    r.get('origin') != 'explicit_human_review' or r.get('visibility') not in ('COMPLETE','PARTIAL')):
                raise AssetDatasetImporterError('MASK_CLASS_REVIEW_NOT_QUALIFIED', cid)
            corrected[cid] = {**deepcopy(r), 'semantic_class_name': target_class}
            for a in library.assets:
                proof = a.extras.get('reviewed_mask_provenance', {})
                if proof.get('candidate_id') != cid or proof.get('review',{}).get('semantic_class_name') != source_class:continue
                if proof['review'] != r:
                    raise AssetDatasetImporterError('MASK_CLASS_HISTORICAL_REVIEW_CONFLICT', a.asset_id)
                item = self._class_successor(a, corrected[cid]);prepared.append(item)
                replacements[a.asset_id] = item.record.asset_id
                frames.append({'candidate_id':cid,'frame':proof['frame_one_based'],
                    'sequence_id':proof['source']['sequence_id'],'old_asset_id':a.asset_id,'new_asset_id':item.record.asset_id})
        refs = [a for a in replacements if self._value_contains_asset_id(project.to_dict(), a)]
        plan = {'project_id':library.project_id,'project_hash':project.project_hash,
            'library_revision':library.revision,'library_hash':library.library_hash,
            'source_class':source_class,'target_class':target_class,'candidate_ids':list(ids),
            'review_count':len(ids),'asset_replacements':replacements,'frames':frames,
            'historically_referenced_assets':refs,'preserve_old_assets':True}
        return plan, corrected, prepared

    def preview_mask_class_correction(self, source_class, target_class, *, candidate_ids=None):
        with self._thread_lock, self._exclusive_file_lock():
            library = self._load_unlocked()
            return self._mask_class_plan(library,source_class,target_class,candidate_ids)[0]

    def correct_mask_review_classes(self, preview, *, confirmed=False):
        """One CAS publication: corrected reviews + immutable asset successors.

        Old asset identities, provenance, references and files are never rewritten.
        Exact metadata backup is published before the ordinary library transaction.
        """
        from .reviewed_mask_assets import REVIEW_KEY
        if confirmed is not True:raise AssetDatasetImporterError('MASK_CLASS_CONFIRMATION_REQUIRED')
        with self._thread_lock, self._exclusive_file_lock():
            library = self._load_unlocked()
            operation = 'class.' + _sha256_value(preview).split(':')[1][:32]
            prior = library.extras.get(MASK_CLASS_CORRECTIONS, {}).get(operation)
            if prior and prior['status'] == 'APPLIED':return library
            if library.revision != preview['library_revision'] or library.library_hash != preview['library_hash']:
                raise AssetDatasetImporterError('ASSET_LIBRARY_REVISION_CONFLICT')
            plan, reviews, prepared = self._mask_class_plan(library,preview['source_class'],
                preview['target_class'],preview['candidate_ids'])
            if plan != preview:raise AssetDatasetImporterError('MASK_CLASS_PREVIEW_CHANGED')
            relative = f'asset_library/class_correction_backups/{operation}.json'
            backup = self.project_root/relative
            if not backup.resolve().is_relative_to(self.project_root):
                raise AssetDatasetImporterError('MASK_CLASS_BACKUP_ESCAPES_PROJECT')
            backup.parent.mkdir(parents=True,exist_ok=True)
            payload = (json.dumps(library.to_dict(),ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode('utf8')
            if backup.exists():
                if backup.read_bytes()!=payload:raise AssetDatasetImporterError('MASK_CLASS_BACKUP_CONFLICT')
            else:
                with backup.open('xb') as handle:
                    handle.write(payload);handle.flush();os.fsync(handle.fileno())
            extras = deepcopy(library.extras)
            old_reviews = {k:deepcopy(extras[REVIEW_KEY][k]) for k in reviews}
            extras[REVIEW_KEY].update(reviews)
            existing_ids = {a.asset_id for a in library.assets}
            extras.setdefault(MASK_CLASS_CORRECTIONS,{})[operation] = {**deepcopy(plan),
                'status':'APPLIED','committed_revision':library.revision+1,'before_reviews':old_reviews,
                'backup_path':relative,'backup_sha256':_sha256_bytes(payload),
                'added_asset_ids':sorted({p.record.asset_id for p in prepared}-existing_ids)}
            return self._commit_prepared_unlocked(library,prepared,extras=extras,reuse_exact_files=True).library

    def rollback_mask_class_correction(self, operation, *, expected_revision, expected_hash, confirmed=False):
        """Immediate compensating CAS only; retain all media, including new files.

        Later edits or Dataset use require an independent repair, never a file rollback.
        """
        from .reviewed_mask_assets import REVIEW_KEY,local_file
        if confirmed is not True:raise AssetDatasetImporterError('MASK_CLASS_CONFIRMATION_REQUIRED')
        with self._thread_lock, self._exclusive_file_lock():
            library = self._load_unlocked();h=library.extras.get(MASK_CLASS_CORRECTIONS,{}).get(operation)
            if library.revision!=expected_revision or library.library_hash!=expected_hash:
                raise AssetDatasetImporterError('ASSET_LIBRARY_REVISION_CONFLICT')
            if not h:raise AssetDatasetImporterError('MASK_CLASS_CORRECTION_NOT_FOUND')
            if h['status']=='ROLLED_BACK':return library
            project=self.annotation_store.load(verify_frame_files=False)
            if library.revision!=h['committed_revision'] or project.project_hash!=h['project_hash']:
                raise AssetDatasetImporterError('MASK_CLASS_ROLLBACK_LATER_WORK_EXISTS')
            if any(self._value_contains_asset_id(project.to_dict(),a) for a in h['added_asset_ids']):
                raise AssetDatasetImporterError('MASK_CLASS_ROLLBACK_ASSET_REFERENCED')
            backup=local_file(self.project_root,h['backup_path']);payload=backup.read_bytes()
            if _sha256_bytes(payload)!=h['backup_sha256']:raise AssetDatasetImporterError('MASK_CLASS_BACKUP_CHANGED')
            before=TrainingAssetLibrary.from_dict(json.loads(payload))
            if before.library_hash!=h['library_hash']:raise AssetDatasetImporterError('MASK_CLASS_BACKUP_CHANGED')
            extras=deepcopy(library.extras);extras[REVIEW_KEY].update(h['before_reviews'])
            extras[MASK_CLASS_CORRECTIONS][operation]['status']='ROLLED_BACK'
            committed=self._with_hash(library.project_id,library.revision+1,
                tuple(a for a in library.assets if a.asset_id not in h['added_asset_ids']),extras)
            self._atomic_write_library(committed)
            return committed

    def import_asset_folder(
        self,
        source_root: str | Path,
        *,
        profile: AssetImportProfile,
        recursive: bool = True,
        skip_empty: bool = True,
        expected_revision: int | None = None,
        max_files: int = 20_000,
    ) -> AssetImportResult:
        """Import a user-selected folder of ordinary image files in one library revision.

        This is intentionally a folder-of-images intake, not an archive/resource
        unpacker.  Every candidate is fully prepared in memory first; only after
        all non-skipped candidates validate do we cross the single durable
        TrainingAssetLibrary commit boundary.
        """

        root = Path(source_root).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise AssetDatasetImporterError("ASSET_FOLDER_REQUIRED", str(root))
        if isinstance(max_files, bool) or not isinstance(max_files, int) or not 1 <= max_files <= 100_000:
            raise AssetDatasetImporterError("ASSET_FOLDER_MAX_FILES_INVALID")
        iterator = root.rglob("*") if bool(recursive) else root.glob("*")
        candidates = sorted(
            (
                path
                for path in iterator
                if path.is_file() and path.suffix.lower() in SUPPORTED_ASSET_SUFFIXES
            ),
            key=lambda path: path.relative_to(root).as_posix().lower(),
        )
        if not candidates:
            raise AssetDatasetImporterError("ASSET_FOLDER_NO_SUPPORTED_IMAGES", str(root))
        if len(candidates) > max_files:
            raise AssetDatasetImporterError(
                "ASSET_FOLDER_TOO_MANY_FILES",
                f"count={len(candidates)};max_files={max_files}",
            )

        prepared: list[_PreparedAsset] = []
        skipped: list[str] = []
        for path in candidates:
            relative_name = path.relative_to(root).as_posix()
            source_bytes = path.read_bytes()
            image, had_alpha = _decode_rgba(source_bytes)
            try:
                item = _prepare_asset(
                    image,
                    source_sha256=_sha256_bytes(source_bytes),
                    source_name=relative_name,
                    source_region=BoundingBox(
                        0.0,
                        0.0,
                        float(image.shape[1]),
                        float(image.shape[0]),
                    ),
                    profile=profile,
                    had_alpha=had_alpha,
                    source_kind="local_image_folder",
                )
            except AssetDatasetImporterError as exc:
                if skip_empty and exc.code == "ASSET_MASK_EMPTY":
                    skipped.append(relative_name)
                    continue
                raise
            prepared.append(item)

        if not prepared:
            raise AssetDatasetImporterError(
                "ASSET_FOLDER_NO_NONEMPTY_ASSETS",
                f"candidate_count={len(candidates)};skipped={len(skipped)}",
            )
        result = self._commit_prepared(
            tuple(prepared),
            expected_revision=expected_revision,
        )
        return AssetImportResult(
            library=result.library,
            imported_assets=result.imported_assets,
            deduplicated_asset_ids=result.deduplicated_asset_ids,
            skipped_sources=tuple(skipped),
            candidate_count=len(candidates),
        )

    def import_sprite_sheet(
        self,
        source_path: str | Path,
        *,
        rows: int,
        columns: int,
        profile: AssetImportProfile,
        skip_empty: bool = True,
        expected_revision: int | None = None,
    ) -> AssetImportResult:
        if isinstance(rows, bool) or not isinstance(rows, int) or rows <= 0 or rows > 256:
            raise AssetDatasetImporterError("SPRITE_SHEET_ROWS_INVALID")
        if isinstance(columns, bool) or not isinstance(columns, int) or columns <= 0 or columns > 256:
            raise AssetDatasetImporterError("SPRITE_SHEET_COLUMNS_INVALID")
        path = Path(source_path).expanduser().resolve(strict=True)
        if path.suffix.lower() not in SUPPORTED_ASSET_SUFFIXES:
            raise AssetDatasetImporterError("ASSET_FORMAT_UNSUPPORTED", path.suffix)
        source_bytes = path.read_bytes()
        image, had_alpha = _decode_rgba(source_bytes)
        height, width = image.shape[:2]
        if width % columns != 0 or height % rows != 0:
            raise AssetDatasetImporterError(
                "SPRITE_SHEET_GRID_NOT_EVEN", f"width={width},height={height},rows={rows},columns={columns}"
            )
        cell_w = width // columns
        cell_h = height // rows
        source_sha = _sha256_bytes(source_bytes)
        prepared: list[_PreparedAsset] = []
        for row in range(rows):
            for column in range(columns):
                x = column * cell_w
                y = row * cell_h
                cell = image[y:y + cell_h, x:x + cell_w].copy()
                source_region = BoundingBox(float(x), float(y), float(cell_w), float(cell_h))
                source_name = f"{path.name}#r{row + 1}c{column + 1}"
                try:
                    item = _prepare_asset(
                        cell,
                        source_sha256=source_sha,
                        source_name=source_name,
                        source_region=source_region,
                        profile=profile,
                        had_alpha=had_alpha,
                        source_kind="sprite_sheet_cell",
                    )
                except AssetDatasetImporterError as exc:
                    if skip_empty and exc.code == "ASSET_MASK_EMPTY":
                        continue
                    raise
                prepared.append(item)
        if not prepared:
            raise AssetDatasetImporterError("SPRITE_SHEET_NO_NONEMPTY_CELLS")
        result = self._commit_prepared(tuple(prepared), expected_revision=expected_revision)
        return AssetImportResult(
            library=result.library,
            imported_assets=result.imported_assets,
            deduplicated_asset_ids=result.deduplicated_asset_ids,
            candidate_count=rows * columns,
        )

    def _commit_prepared(self, prepared: Sequence[_PreparedAsset], *, expected_revision: int | None) -> AssetImportResult:
        with self._thread_lock, self._exclusive_file_lock():
            library = self._load_unlocked()
            if expected_revision is not None and library.revision != expected_revision:
                raise AssetDatasetImporterError("ASSET_LIBRARY_REVISION_CONFLICT",
                    f"expected={expected_revision};actual={library.revision}")
            return self._commit_prepared_unlocked(library, prepared)

    def _commit_prepared_unlocked(self, library, prepared, *, extras=None, reuse_exact_files=False):
        extras = library.extras if extras is None else extras
        existing = {item.asset_id: item for item in library.assets}
        new_items: list[_PreparedAsset] = []
        deduped: list[str] = []
        for item in prepared:
            proof = item.record.extras.get("reviewed_mask_provenance")
            if proof is not None:
                self.require_mask_class(proof.get("review", {}).get("semantic_class_name", ""), historical=True)
            prior = existing.get(item.record.asset_id)
            if prior is not None:
                if prior.to_dict() != item.record.to_dict():
                    raise AssetDatasetImporterError("ASSET_ID_CONFLICT", item.record.asset_id)
                deduped.append(item.record.asset_id)
                continue
            existing[item.record.asset_id] = item.record
            new_items.append(item)
        if not new_items and extras == library.extras:
            return AssetImportResult(library=library, imported_assets=(), deduplicated_asset_ids=tuple(deduped))

        staged: list[tuple[Path, Path]] = []
        published: list[Path] = []
        try:
            for item in new_items:
                for relative, payload in (
                    (item.record.sprite_relative_path, item.sprite_png),
                    (item.record.mask_relative_path, item.mask_png),
                ) + item.auxiliary_files:
                    target = self.project_root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.exists():
                        if reuse_exact_files and target.read_bytes() == payload:continue
                        raise AssetDatasetImporterError("ASSET_FILE_COLLISION", relative)
                    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                    temp.write_bytes(payload)
                    staged.append((temp, target))
            for temp, target in staged:
                os.replace(temp, target)
                published.append(target)
            assets = list(library.assets) + [item.record for item in new_items]
            committed = self._with_hash(library.project_id, library.revision + 1, assets, extras)
            self._atomic_write_library(committed)
            return AssetImportResult(
                library=committed,
                imported_assets=tuple(item.record for item in new_items),
                deduplicated_asset_ids=tuple(deduped),
            )
        except Exception:
            for path in published:
                path.unlink(missing_ok=True)
            raise
        finally:
            for temp, _target in staged:
                temp.unlink(missing_ok=True)



def _decode_rgba(payload: bytes) -> tuple[np.ndarray, bool]:
    try:
        with Image.open(io.BytesIO(payload)) as image:
            had_alpha = "A" in image.getbands() or "transparency" in image.info
            rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8).copy()
    except Exception as exc:
        raise AssetDatasetImporterError("ASSET_IMAGE_DECODE_FAILED", str(exc)) from exc
    if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.shape[0] <= 0 or rgba.shape[1] <= 0:
        raise AssetDatasetImporterError("ASSET_IMAGE_INVALID")
    return rgba, had_alpha


def _mask_for(image_rgba: np.ndarray, profile: AssetImportProfile, *, had_alpha: bool) -> np.ndarray:
    if profile.mode == "alpha":
        if not had_alpha:
            raise AssetDatasetImporterError("ASSET_ALPHA_CHANNEL_REQUIRED")
        mask = np.where(image_rgba[:, :, 3] > profile.alpha_threshold, 255, 0).astype(np.uint8)
    else:
        rgb = image_rgba[:, :, :3].astype(np.int16)
        key = np.array(profile.key_color_rgb, dtype=np.int16).reshape((1, 1, 3))
        distance = np.max(np.abs(rgb - key), axis=2)
        mask = np.where(distance > profile.color_tolerance, 255, 0).astype(np.uint8)

    if profile.min_component_area > 1 and np.any(mask):
        count, labels, stats, _centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
        filtered = np.zeros_like(mask)
        for label in range(1, count):
            if int(stats[label, cv2.CC_STAT_AREA]) >= profile.min_component_area:
                filtered[labels == label] = 255
        mask = filtered
    if profile.erode_px > 0 and np.any(mask):
        kernel = np.ones((profile.erode_px * 2 + 1, profile.erode_px * 2 + 1), dtype=np.uint8)
        mask = cv2.erode(mask, kernel, iterations=1)
    if profile.dilate_px > 0 and np.any(mask):
        kernel = np.ones((profile.dilate_px * 2 + 1, profile.dilate_px * 2 + 1), dtype=np.uint8)
        mask = cv2.dilate(mask, kernel, iterations=1)
    return mask


def _prepare_asset(
    image_rgba: np.ndarray,
    *,
    source_sha256: str,
    source_name: str,
    source_region: BoundingBox,
    profile: AssetImportProfile,
    had_alpha: bool,
    source_kind: str,
) -> _PreparedAsset:
    mask = _mask_for(image_rgba, profile, had_alpha=had_alpha)
    if not mask.any():
        raise AssetDatasetImporterError("ASSET_MASK_EMPTY", source_name)
    # Both planes use the same crop origin. Keep render-only fringes as well
    # as mask-only pixels created by dilation.
    render_alpha = image_rgba[:, :, 3] if profile.mode == "alpha" else mask
    ys, xs = np.where((render_alpha > 0) | (mask > 0))
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    crop = image_rgba[y0:y1, x0:x1].copy()
    crop_mask = mask[y0:y1, x0:x1].copy()
    crop[:, :, 3] = render_alpha[y0:y1, x0:x1]

    sprite_buffer = io.BytesIO()
    Image.fromarray(crop, mode="RGBA").save(sprite_buffer, format="PNG", optimize=False)
    mask_buffer = io.BytesIO()
    Image.fromarray(crop_mask, mode="L").save(mask_buffer, format="PNG", optimize=False)
    sprite_bytes = sprite_buffer.getvalue()
    sprite_sha256 = _sha256_bytes(sprite_bytes)
    mask_bytes = mask_buffer.getvalue()

    asset_identity = {
        "source_sha256": source_sha256,
        "source_name": source_name,
        "source_region": source_region.to_dict(),
        "profile": profile.to_dict(),
        "mask_sha256": _sha256_bytes(mask_bytes),
    }
    # A repaired sprite can share the old binary mask. Give only materially
    # different RGBA a new identity so existing assets and recipes stay readable.
    if not np.array_equal(crop[:, :, 3], crop_mask):
        asset_identity["sprite_sha256"] = sprite_sha256
    asset_id = "asset." + _sha256_value(asset_identity).split(":", 1)[1][:32]
    sprite_rel = f"{ASSET_LIBRARY_DIRNAME}/{ASSET_SPRITE_DIRNAME}/{asset_id}.png"
    mask_rel = f"{ASSET_LIBRARY_DIRNAME}/{ASSET_MASK_DIRNAME}/{asset_id}.png"
    source_height, source_width = image_rgba.shape[:2]
    record = TrainingAssetRecord(
        asset_id=asset_id,
        source_name=source_name,
        source_sha256=source_sha256,
        source_width=source_width,
        source_height=source_height,
        source_region=BoundingBox(
            source_region.x + x0,
            source_region.y + y0,
            float(x1 - x0),
            float(y1 - y0),
        ),
        sprite_relative_path=sprite_rel,
        mask_relative_path=mask_rel,
        sprite_width=x1 - x0,
        sprite_height=y1 - y0,
        opaque_pixel_count=int(np.count_nonzero(crop_mask)),
        extraction_profile=profile,
        source_kind=source_kind,
        extras={
            "sprite_sha256": sprite_sha256,
            "mask_sha256": _sha256_bytes(mask_bytes),
        },
    )
    return _PreparedAsset(record=record, sprite_png=sprite_bytes, mask_png=mask_bytes)


def asset_importer_authority_facts() -> dict[str, Any]:
    return {
        "data_only": True,
        "user_selected_local_files_only": True,
        "folder_batch_import": True,
        "folder_batch_single_library_revision": True,
        "explicit_unreferenced_asset_removal": True,
        "referenced_asset_removal_fails_closed": True,
        "archive_unpacking": False,
        "encrypted_asset_unpacking": False,
        "drm_bypass": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_inference_authority": False,
        "model_promotion_authority": False,
    }
