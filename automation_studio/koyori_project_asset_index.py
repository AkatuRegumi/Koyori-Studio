from __future__ import annotations

"""PJF2 Koyori Project Asset Index + typed relationship metadata.

The Asset Index is a project-local discovery/ownership/relationship index over
existing domain authorities.  It is deliberately not a Resource Store and does
not copy or reinterpret domain payload truth.

PJF2 stores:
- project-local asset-entry identity;
- internal/external ownership;
- typed existing-domain stable identity metadata;
- a locator (project-relative for internal, non-authoritative hint for external);
- fingerprint metadata;
- the name of the existing semantic authority;
- deliberately small typed relationships between indexed assets.

It does not resolve/relink assets yet (PJF3), move/copy payload bytes, compile a
RuntimePlan, invoke Runner, capture, dispatch input, approve models, promote
learned capabilities, own live window leases, select backends, or silently repair
anything.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
import threading
from types import MappingProxyType
from typing import Any, Iterator, Mapping, Sequence

from automation_studio.koyori_project_manifest import (
    KoyoriProjectManifestDocument,
)


KOYORI_PROJECT_ASSET_INDEX_SCHEMA = "koyori_project_asset_index_v0_1"
KOYORI_PROJECT_ASSET_INDEX_CONTRACT = (
    "project_local_asset_discovery_ownership_and_typed_relationship_metadata_only_"
    "existing_domain_authorities_remain_truth_no_resource_store_no_resolution_no_relink_"
    "no_asset_payload_mutation_no_runtimeplan_no_runner_no_capture_no_input_"
    "no_model_approval_no_learning_promotion_no_live_window_lease_no_backend_autoselect_"
    "no_silent_repair_v0_1"
)
KOYORI_PROJECT_ASSET_INDEX_FORMAT_VERSION = 1

OWNERSHIP_INTERNAL = "internal"
OWNERSHIP_EXTERNAL = "external"
SUPPORTED_OWNERSHIP = frozenset({OWNERSHIP_INTERNAL, OWNERSHIP_EXTERNAL})

RELATION_USES = "uses"
RELATION_PRODUCED_FROM = "produced_from"
RELATION_OBSERVES_WITH = "observes_with"
RELATION_TRAINED_FROM = "trained_from"
RELATION_GENERATED_FROM = "generated_from"
RELATION_REVIEW_EVIDENCE_FOR = "review_evidence_for"
RELATION_LINKED_SHARED_RESOURCE = "linked_shared_resource"
SUPPORTED_RELATION_TYPES = frozenset(
    {
        RELATION_USES,
        RELATION_PRODUCED_FROM,
        RELATION_OBSERVES_WITH,
        RELATION_TRAINED_FROM,
        RELATION_GENERATED_FROM,
        RELATION_REVIEW_EVIDENCE_FOR,
        RELATION_LINKED_SHARED_RESOURCE,
    }
)

_PROJECT_ID_RE = re.compile(r"^kproj_[0-9a-f]{32}$")
_LOCAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,255}$")
_KIND_RE = re.compile(r"^[a-z][a-z0-9._-]{0,127}$")


class KoyoriProjectAssetIndexError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _require_text(value: Any, *, code: str, max_length: int = 512) -> str:
    text = _stable_text(value)
    if not text or len(text) > max_length or any(ord(ch) < 32 for ch in text):
        raise KoyoriProjectAssetIndexError(code)
    return text


def _validate_project_id(value: Any) -> str:
    project_id = _stable_text(value).lower()
    if not _PROJECT_ID_RE.fullmatch(project_id):
        raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_INDEX_PROJECT_ID_INVALID")
    return project_id


def _validate_local_id(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not _LOCAL_ID_RE.fullmatch(text):
        raise KoyoriProjectAssetIndexError(code)
    return text


def _validate_kind(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not _KIND_RE.fullmatch(text):
        raise KoyoriProjectAssetIndexError(code)
    return text


def _json_compatible(value: Any) -> Any:
    """Thaw immutable Mapping/Sequence wrappers into ordinary JSON containers.

    PJF2 freezes persisted metadata with MappingProxyType after validation.  Later
    immutable-object reuse (for example dataclasses.replace during PJF3 relink)
    must be able to feed that already-validated metadata back through the same
    constructor without weakening JSON validation or requiring callers to know
    about the internal frozen representation.
    """

    if isinstance(value, Mapping):
        return {key: _json_compatible(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_compatible(item) for item in value]
    if isinstance(value, list):
        return [_json_compatible(item) for item in value]
    return value


def _json_object(value: Any, *, code: str, allow_empty: bool = True) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise KoyoriProjectAssetIndexError(code)
    try:
        encoded = json.dumps(
            _json_compatible(value),
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
        decoded = json.loads(encoded)
    except Exception as exc:
        raise KoyoriProjectAssetIndexError(f"{code}:{type(exc).__name__}:{exc}") from exc
    if not isinstance(decoded, dict) or (not allow_empty and not decoded):
        raise KoyoriProjectAssetIndexError(code)
    return decoded


def _canonical_relative_path(value: Any) -> str:
    text = _require_text(
        value,
        code="KOYORI_PROJECT_INTERNAL_LOCATOR_RELATIVE_PATH_INVALID",
        max_length=2048,
    )
    windows_path = PureWindowsPath(text)
    normalized_input = text.replace("\\", "/")
    path = Path(normalized_input)
    if (
        path.is_absolute()
        or windows_path.is_absolute()
        or bool(windows_path.drive)
        or bool(windows_path.root)
    ):
        raise KoyoriProjectAssetIndexError(
            "KOYORI_PROJECT_INTERNAL_LOCATOR_ABSOLUTE_PATH_FORBIDDEN"
        )
    if ".." in path.parts or ".." in windows_path.parts:
        raise KoyoriProjectAssetIndexError(
            "KOYORI_PROJECT_INTERNAL_LOCATOR_PARENT_ESCAPE_FORBIDDEN"
        )
    normalized = path.as_posix()
    if normalized in {"", "."}:
        raise KoyoriProjectAssetIndexError(
            "KOYORI_PROJECT_INTERNAL_LOCATOR_RELATIVE_PATH_INVALID"
        )
    return normalized


def _normalize_tags(value: Sequence[Any]) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_TAGS_INVALID")
    tags: list[str] = []
    for raw in value:
        tag = _require_text(
            raw,
            code="KOYORI_PROJECT_ASSET_TAG_INVALID",
            max_length=128,
        )
        if tag in tags:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_TAG_DUPLICATE")
        tags.append(tag)
    return tuple(tags)


@dataclass(frozen=True, slots=True)
class KoyoriProjectStableIdentity:
    identity_type: str
    identity: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "identity_type",
            _validate_kind(
                self.identity_type,
                code="KOYORI_PROJECT_STABLE_IDENTITY_TYPE_INVALID",
            ),
        )
        normalized = _json_object(
            self.identity,
            code="KOYORI_PROJECT_STABLE_IDENTITY_PAYLOAD_INVALID",
            allow_empty=False,
        )
        object.__setattr__(self, "identity", MappingProxyType(normalized))

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "KoyoriProjectStableIdentity":
        data = _json_object(
            payload,
            code="KOYORI_PROJECT_STABLE_IDENTITY_OBJECT_REQUIRED",
            allow_empty=False,
        )
        allowed = {"identity_type", "identity"}
        extra = sorted(set(data) - allowed)
        missing = sorted(allowed - set(data))
        if extra:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_STABLE_IDENTITY_ADDITIONAL_FIELD:" + ",".join(extra)
            )
        if missing:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_STABLE_IDENTITY_REQUIRED_FIELD_MISSING:" + ",".join(missing)
            )
        return cls(
            identity_type=data["identity_type"],
            identity=data["identity"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity_type": self.identity_type,
            "identity": deepcopy(dict(self.identity)),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectAssetLocator:
    ownership: str
    relative_path: str = ""
    location_hint: str = ""
    repository_hint: str = ""

    def __post_init__(self) -> None:
        ownership = _stable_text(self.ownership)
        if ownership not in SUPPORTED_OWNERSHIP:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_OWNERSHIP_UNSUPPORTED")
        object.__setattr__(self, "ownership", ownership)
        if ownership == OWNERSHIP_INTERNAL:
            object.__setattr__(self, "relative_path", _canonical_relative_path(self.relative_path))
            if _stable_text(self.location_hint) or _stable_text(self.repository_hint):
                raise KoyoriProjectAssetIndexError(
                    "KOYORI_PROJECT_INTERNAL_LOCATOR_EXTERNAL_HINT_FORBIDDEN"
                )
            object.__setattr__(self, "location_hint", "")
            object.__setattr__(self, "repository_hint", "")
            return

        location_hint = _require_text(
            self.location_hint,
            code="KOYORI_PROJECT_EXTERNAL_LOCATOR_LOCATION_HINT_REQUIRED",
            max_length=4096,
        )
        repository_hint = _stable_text(self.repository_hint)
        if repository_hint and (
            len(repository_hint) > 4096 or any(ord(ch) < 32 for ch in repository_hint)
        ):
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_EXTERNAL_LOCATOR_REPOSITORY_HINT_INVALID"
            )
        if _stable_text(self.relative_path):
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_EXTERNAL_LOCATOR_RELATIVE_PATH_FORBIDDEN"
            )
        object.__setattr__(self, "relative_path", "")
        object.__setattr__(self, "location_hint", location_hint)
        object.__setattr__(self, "repository_hint", repository_hint)

    @classmethod
    def from_dict(
        cls,
        ownership: str,
        payload: Mapping[str, Any],
    ) -> "KoyoriProjectAssetLocator":
        data = _json_object(
            payload,
            code="KOYORI_PROJECT_ASSET_LOCATOR_OBJECT_REQUIRED",
            allow_empty=False,
        )
        normalized_ownership = _stable_text(ownership)
        if normalized_ownership == OWNERSHIP_INTERNAL:
            allowed = {"relative_path"}
        elif normalized_ownership == OWNERSHIP_EXTERNAL:
            allowed = {"location_hint", "repository_hint"}
        else:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_OWNERSHIP_UNSUPPORTED")
        extra = sorted(set(data) - allowed)
        if extra:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_LOCATOR_ADDITIONAL_FIELD:" + ",".join(extra)
            )
        if normalized_ownership == OWNERSHIP_INTERNAL:
            if "relative_path" not in data:
                raise KoyoriProjectAssetIndexError(
                    "KOYORI_PROJECT_INTERNAL_LOCATOR_RELATIVE_PATH_REQUIRED"
                )
            return cls(
                ownership=normalized_ownership,
                relative_path=data["relative_path"],
            )
        if "location_hint" not in data:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_EXTERNAL_LOCATOR_LOCATION_HINT_REQUIRED"
            )
        return cls(
            ownership=normalized_ownership,
            location_hint=data["location_hint"],
            repository_hint=data.get("repository_hint", ""),
        )

    def to_dict(self) -> dict[str, Any]:
        if self.ownership == OWNERSHIP_INTERNAL:
            return {"relative_path": self.relative_path}
        payload = {"location_hint": self.location_hint}
        if self.repository_hint:
            payload["repository_hint"] = self.repository_hint
        return payload


@dataclass(frozen=True, slots=True)
class KoyoriProjectAssetEntry:
    asset_id: str
    asset_kind: str
    ownership: str
    stable_identity: KoyoriProjectStableIdentity
    locator: KoyoriProjectAssetLocator
    fingerprint: Mapping[str, Any]
    authority: str
    display_name: str
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "asset_id",
            _validate_local_id(
                self.asset_id,
                code="KOYORI_PROJECT_ASSET_ID_INVALID",
            ),
        )
        object.__setattr__(
            self,
            "asset_kind",
            _validate_kind(
                self.asset_kind,
                code="KOYORI_PROJECT_ASSET_KIND_INVALID",
            ),
        )
        ownership = _stable_text(self.ownership)
        if ownership not in SUPPORTED_OWNERSHIP:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_OWNERSHIP_UNSUPPORTED")
        object.__setattr__(self, "ownership", ownership)
        if not isinstance(self.stable_identity, KoyoriProjectStableIdentity):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_STABLE_IDENTITY_REQUIRED")
        if not isinstance(self.locator, KoyoriProjectAssetLocator):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_LOCATOR_REQUIRED")
        if self.locator.ownership != ownership:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_LOCATOR_OWNERSHIP_MISMATCH")
        normalized_fingerprint = _json_object(
            self.fingerprint,
            code="KOYORI_PROJECT_ASSET_FINGERPRINT_INVALID",
            allow_empty=True,
        )
        object.__setattr__(self, "fingerprint", MappingProxyType(normalized_fingerprint))
        object.__setattr__(
            self,
            "authority",
            _validate_kind(
                self.authority,
                code="KOYORI_PROJECT_ASSET_AUTHORITY_INVALID",
            ),
        )
        object.__setattr__(
            self,
            "display_name",
            _require_text(
                self.display_name,
                code="KOYORI_PROJECT_ASSET_DISPLAY_NAME_INVALID",
                max_length=240,
            ),
        )
        object.__setattr__(self, "tags", _normalize_tags(self.tags))

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "KoyoriProjectAssetEntry":
        data = _json_object(
            payload,
            code="KOYORI_PROJECT_ASSET_ENTRY_OBJECT_REQUIRED",
            allow_empty=False,
        )
        allowed = {
            "asset_id",
            "asset_kind",
            "ownership",
            "stable_identity",
            "locator",
            "fingerprint",
            "authority",
            "display_name",
            "tags",
        }
        extra = sorted(set(data) - allowed)
        missing = sorted(allowed - set(data))
        if extra:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_ENTRY_ADDITIONAL_FIELD:" + ",".join(extra)
            )
        if missing:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_ENTRY_REQUIRED_FIELD_MISSING:" + ",".join(missing)
            )
        ownership = _stable_text(data["ownership"])
        return cls(
            asset_id=data["asset_id"],
            asset_kind=data["asset_kind"],
            ownership=ownership,
            stable_identity=KoyoriProjectStableIdentity.from_dict(data["stable_identity"]),
            locator=KoyoriProjectAssetLocator.from_dict(ownership, data["locator"]),
            fingerprint=data["fingerprint"],
            authority=data["authority"],
            display_name=data["display_name"],
            tags=data["tags"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "asset_kind": self.asset_kind,
            "ownership": self.ownership,
            "stable_identity": self.stable_identity.to_dict(),
            "locator": self.locator.to_dict(),
            "fingerprint": deepcopy(dict(self.fingerprint)),
            "authority": self.authority,
            "display_name": self.display_name,
            "tags": list(self.tags),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectAssetRelationship:
    relationship_id: str
    relation_type: str
    source_asset_id: str
    target_asset_id: str
    metadata: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "relationship_id",
            _validate_local_id(
                self.relationship_id,
                code="KOYORI_PROJECT_RELATIONSHIP_ID_INVALID",
            ),
        )
        relation_type = _stable_text(self.relation_type)
        if relation_type not in SUPPORTED_RELATION_TYPES:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_RELATIONSHIP_TYPE_UNSUPPORTED"
            )
        object.__setattr__(self, "relation_type", relation_type)
        object.__setattr__(
            self,
            "source_asset_id",
            _validate_local_id(
                self.source_asset_id,
                code="KOYORI_PROJECT_RELATIONSHIP_SOURCE_ASSET_ID_INVALID",
            ),
        )
        object.__setattr__(
            self,
            "target_asset_id",
            _validate_local_id(
                self.target_asset_id,
                code="KOYORI_PROJECT_RELATIONSHIP_TARGET_ASSET_ID_INVALID",
            ),
        )
        if self.source_asset_id == self.target_asset_id:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_RELATIONSHIP_SELF_REFERENCE_FORBIDDEN"
            )
        normalized_metadata = _json_object(
            self.metadata,
            code="KOYORI_PROJECT_RELATIONSHIP_METADATA_INVALID",
            allow_empty=True,
        )
        object.__setattr__(self, "metadata", MappingProxyType(normalized_metadata))

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "KoyoriProjectAssetRelationship":
        data = _json_object(
            payload,
            code="KOYORI_PROJECT_RELATIONSHIP_OBJECT_REQUIRED",
            allow_empty=False,
        )
        allowed = {
            "relationship_id",
            "relation_type",
            "source_asset_id",
            "target_asset_id",
            "metadata",
        }
        extra = sorted(set(data) - allowed)
        missing = sorted(allowed - set(data))
        if extra:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_RELATIONSHIP_ADDITIONAL_FIELD:" + ",".join(extra)
            )
        if missing:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_RELATIONSHIP_REQUIRED_FIELD_MISSING:" + ",".join(missing)
            )
        return cls(
            relationship_id=data["relationship_id"],
            relation_type=data["relation_type"],
            source_asset_id=data["source_asset_id"],
            target_asset_id=data["target_asset_id"],
            metadata=data["metadata"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "relationship_id": self.relationship_id,
            "relation_type": self.relation_type,
            "source_asset_id": self.source_asset_id,
            "target_asset_id": self.target_asset_id,
            "metadata": deepcopy(dict(self.metadata)),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectAssetIndex:
    project_id: str
    index_revision: int = 0
    assets: tuple[KoyoriProjectAssetEntry, ...] = ()
    relationships: tuple[KoyoriProjectAssetRelationship, ...] = ()
    schema: str = KOYORI_PROJECT_ASSET_INDEX_SCHEMA
    contract: str = KOYORI_PROJECT_ASSET_INDEX_CONTRACT
    format_version: int = KOYORI_PROJECT_ASSET_INDEX_FORMAT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "project_id", _validate_project_id(self.project_id))
        if self.schema != KOYORI_PROJECT_ASSET_INDEX_SCHEMA:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_INDEX_SCHEMA_UNSUPPORTED")
        if self.contract != KOYORI_PROJECT_ASSET_INDEX_CONTRACT:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_INDEX_CONTRACT_UNSUPPORTED")
        if isinstance(self.format_version, bool) or int(self.format_version) != KOYORI_PROJECT_ASSET_INDEX_FORMAT_VERSION:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_INDEX_FORMAT_VERSION_UNSUPPORTED")
        if isinstance(self.index_revision, bool) or not isinstance(self.index_revision, int) or self.index_revision < 0:
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_INDEX_REVISION_INVALID")
        assets = tuple(self.assets)
        if any(not isinstance(item, KoyoriProjectAssetEntry) for item in assets):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_INDEX_ASSET_TYPE_INVALID")
        relationships = tuple(self.relationships)
        if any(not isinstance(item, KoyoriProjectAssetRelationship) for item in relationships):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_INDEX_RELATIONSHIP_TYPE_INVALID")

        asset_ids = [item.asset_id for item in assets]
        if len(asset_ids) != len(set(asset_ids)):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_ID_DUPLICATE")
        relationship_ids = [item.relationship_id for item in relationships]
        if len(relationship_ids) != len(set(relationship_ids)):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_RELATIONSHIP_ID_DUPLICATE")
        known_assets = set(asset_ids)
        for relationship in relationships:
            if relationship.source_asset_id not in known_assets:
                raise KoyoriProjectAssetIndexError(
                    "KOYORI_PROJECT_RELATIONSHIP_SOURCE_ASSET_MISSING"
                )
            if relationship.target_asset_id not in known_assets:
                raise KoyoriProjectAssetIndexError(
                    "KOYORI_PROJECT_RELATIONSHIP_TARGET_ASSET_MISSING"
                )
        object.__setattr__(self, "assets", assets)
        object.__setattr__(self, "relationships", relationships)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "KoyoriProjectAssetIndex":
        data = _json_object(
            payload,
            code="KOYORI_PROJECT_ASSET_INDEX_OBJECT_REQUIRED",
            allow_empty=False,
        )
        allowed = {
            "schema",
            "contract",
            "format_version",
            "project_id",
            "index_revision",
            "assets",
            "relationships",
        }
        extra = sorted(set(data) - allowed)
        missing = sorted(allowed - set(data))
        if extra:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_INDEX_ADDITIONAL_FIELD:" + ",".join(extra)
            )
        if missing:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_INDEX_REQUIRED_FIELD_MISSING:" + ",".join(missing)
            )
        if not isinstance(data["assets"], list):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_INDEX_ASSETS_INVALID")
        if not isinstance(data["relationships"], list):
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_INDEX_RELATIONSHIPS_INVALID"
            )
        return cls(
            project_id=data["project_id"],
            index_revision=data["index_revision"],
            assets=tuple(KoyoriProjectAssetEntry.from_dict(item) for item in data["assets"]),
            relationships=tuple(
                KoyoriProjectAssetRelationship.from_dict(item)
                for item in data["relationships"]
            ),
            schema=data["schema"],
            contract=data["contract"],
            format_version=data["format_version"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "format_version": int(self.format_version),
            "project_id": self.project_id,
            "index_revision": int(self.index_revision),
            "assets": [item.to_dict() for item in self.assets],
            "relationships": [item.to_dict() for item in self.relationships],
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectAssetIndexDocument:
    index: KoyoriProjectAssetIndex
    index_path: Path
    project_root: Path

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": KOYORI_PROJECT_ASSET_INDEX_SCHEMA,
            "project_id": self.index.project_id,
            "index_revision": self.index.index_revision,
            "asset_count": len(self.index.assets),
            "relationship_count": len(self.index.relationships),
            "index_path": self.index_path.as_posix(),
            "project_root": self.project_root.as_posix(),
            "index_metadata_authority": True,
            "domain_asset_semantic_authority": False,
            "asset_payload_mutation_authority": False,
            "asset_resolution_authority": False,
            "relink_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "input_ownership_authority": False,
            "model_approval_authority": False,
            "learned_capability_promotion_authority": False,
            "window_runtime_lease_authority": False,
            "automatic_backend_selection": False,
            "silent_repair": False,
        }


class KoyoriProjectAssetIndexStore:
    """Durable metadata index bound to one PJF1 manifest-declared path."""

    def __init__(self, manifest_document: KoyoriProjectManifestDocument) -> None:
        if not isinstance(manifest_document, KoyoriProjectManifestDocument):
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_INDEX_MANIFEST_DOCUMENT_REQUIRED"
            )
        self.manifest_document = manifest_document
        self.path = manifest_document.asset_index_path
        self.project_root = manifest_document.project_root
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._thread_lock = threading.RLock()

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": KOYORI_PROJECT_ASSET_INDEX_SCHEMA,
            "contract": KOYORI_PROJECT_ASSET_INDEX_CONTRACT,
            "project_id": self.manifest_document.manifest.project_id,
            "path": self.path.as_posix(),
            "project_root": self.project_root.as_posix(),
            "path_from_manifest_only": True,
            **asset_index_authority_facts(),
        }

    @contextmanager
    def _exclusive_file_lock(self, *, create: bool = True) -> Iterator[None]:
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+b" if create else "rb") as handle:
            handle.seek(0, os.SEEK_END)
            if create and handle.tell() == 0:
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

    def _validate_project_binding(
        self,
        index: KoyoriProjectAssetIndex,
    ) -> KoyoriProjectAssetIndex:
        expected = self.manifest_document.manifest.project_id
        if index.project_id != expected:
            raise KoyoriProjectAssetIndexError(
                f"KOYORI_PROJECT_ASSET_INDEX_PROJECT_ID_MISMATCH:expected={expected}:observed={index.project_id}"
            )
        return index

    def _load_unlocked(self) -> KoyoriProjectAssetIndex:
        if not self.path.exists():
            raise KoyoriProjectAssetIndexError(
                f"KOYORI_PROJECT_ASSET_INDEX_NOT_FOUND:{self.path}"
            )
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise KoyoriProjectAssetIndexError(
                f"KOYORI_PROJECT_ASSET_INDEX_READ_FAILED:{type(exc).__name__}:{exc}"
            ) from exc
        return self._validate_project_binding(KoyoriProjectAssetIndex.from_dict(payload))

    def load(self, *, read_only: bool = False) -> KoyoriProjectAssetIndexDocument:
        with self._thread_lock:
            if read_only and not self._lock_path.is_file():
                index = self._load_unlocked()
            else:
                with self._exclusive_file_lock(create=not read_only):
                    index = self._load_unlocked()
        return KoyoriProjectAssetIndexDocument(
            index=index,
            index_path=self.path,
            project_root=self.project_root,
        )

    def _atomic_write_unlocked(self, index: KoyoriProjectAssetIndex) -> None:
        index = self._validate_project_binding(index)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = (
            json.dumps(
                index.to_dict(),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n"
        )
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                dir=self.path.parent,
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            temporary = None
            try:
                directory_fd = os.open(self.path.parent, os.O_RDONLY)
            except (AttributeError, OSError):
                directory_fd = None
            if directory_fd is not None:
                try:
                    os.fsync(directory_fd)
                except OSError:
                    pass
                finally:
                    os.close(directory_fd)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def create(self) -> KoyoriProjectAssetIndexDocument:
        with self._thread_lock:
            with self._exclusive_file_lock():
                if self.path.exists():
                    raise KoyoriProjectAssetIndexError(
                        f"KOYORI_PROJECT_ASSET_INDEX_ALREADY_EXISTS:{self.path}"
                    )
                index = KoyoriProjectAssetIndex(
                    project_id=self.manifest_document.manifest.project_id,
                )
                self._atomic_write_unlocked(index)
        return KoyoriProjectAssetIndexDocument(
            index=index,
            index_path=self.path,
            project_root=self.project_root,
        )

    def compare_and_swap_write(
        self,
        index: KoyoriProjectAssetIndex,
        *,
        expected_revision: int,
    ) -> KoyoriProjectAssetIndexDocument:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_INDEX_EXPECTED_REVISION_INVALID"
            )
        self._validate_project_binding(index)
        if index.index_revision != expected_revision + 1:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_INDEX_TARGET_REVISION_INVALID"
            )
        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                if current.index_revision != expected_revision:
                    raise KoyoriProjectAssetIndexError(
                        "KOYORI_PROJECT_ASSET_INDEX_REVISION_CONFLICT:"
                        f"expected={expected_revision}:observed={current.index_revision}"
                    )
                self._atomic_write_unlocked(index)
        return KoyoriProjectAssetIndexDocument(
            index=index,
            index_path=self.path,
            project_root=self.project_root,
        )

    def add_asset(
        self,
        asset: KoyoriProjectAssetEntry,
        *,
        expected_revision: int,
    ) -> KoyoriProjectAssetIndexDocument:
        if not isinstance(asset, KoyoriProjectAssetEntry):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_ENTRY_REQUIRED")
        current_document = self.load()
        current = current_document.index
        if current.index_revision != expected_revision:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_INDEX_REVISION_CONFLICT:"
                f"expected={expected_revision}:observed={current.index_revision}"
            )
        if any(item.asset_id == asset.asset_id for item in current.assets):
            raise KoyoriProjectAssetIndexError("KOYORI_PROJECT_ASSET_ID_DUPLICATE")
        next_index = KoyoriProjectAssetIndex(
            project_id=current.project_id,
            index_revision=current.index_revision + 1,
            assets=current.assets + (asset,),
            relationships=current.relationships,
        )
        return self.compare_and_swap_write(
            next_index,
            expected_revision=expected_revision,
        )

    def add_relationship(
        self,
        relationship: KoyoriProjectAssetRelationship,
        *,
        expected_revision: int,
    ) -> KoyoriProjectAssetIndexDocument:
        if not isinstance(relationship, KoyoriProjectAssetRelationship):
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_RELATIONSHIP_REQUIRED"
            )
        current_document = self.load()
        current = current_document.index
        if current.index_revision != expected_revision:
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_ASSET_INDEX_REVISION_CONFLICT:"
                f"expected={expected_revision}:observed={current.index_revision}"
            )
        if any(
            item.relationship_id == relationship.relationship_id
            for item in current.relationships
        ):
            raise KoyoriProjectAssetIndexError(
                "KOYORI_PROJECT_RELATIONSHIP_ID_DUPLICATE"
            )
        next_index = KoyoriProjectAssetIndex(
            project_id=current.project_id,
            index_revision=current.index_revision + 1,
            assets=current.assets,
            relationships=current.relationships + (relationship,),
        )
        return self.compare_and_swap_write(
            next_index,
            expected_revision=expected_revision,
        )


def asset_index_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "index_metadata_authority": True,
        "domain_asset_semantic_authority": False,
        "resource_store_authority": False,
        "asset_payload_mutation_authority": False,
        "asset_resolution_authority": False,
        "relink_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_repair": False,
    }


__all__ = [
    "KOYORI_PROJECT_ASSET_INDEX_CONTRACT",
    "KOYORI_PROJECT_ASSET_INDEX_FORMAT_VERSION",
    "KOYORI_PROJECT_ASSET_INDEX_SCHEMA",
    "KoyoriProjectAssetEntry",
    "KoyoriProjectAssetIndex",
    "KoyoriProjectAssetIndexDocument",
    "KoyoriProjectAssetIndexError",
    "KoyoriProjectAssetIndexStore",
    "KoyoriProjectAssetLocator",
    "KoyoriProjectAssetRelationship",
    "KoyoriProjectStableIdentity",
    "OWNERSHIP_EXTERNAL",
    "OWNERSHIP_INTERNAL",
    "RELATION_GENERATED_FROM",
    "RELATION_LINKED_SHARED_RESOURCE",
    "RELATION_OBSERVES_WITH",
    "RELATION_PRODUCED_FROM",
    "RELATION_REVIEW_EVIDENCE_FOR",
    "RELATION_TRAINED_FROM",
    "RELATION_USES",
    "SUPPORTED_OWNERSHIP",
    "SUPPORTED_RELATION_TYPES",
    "asset_index_authority_facts",
]
