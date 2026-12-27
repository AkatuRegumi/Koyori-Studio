from __future__ import annotations

"""LC4 learned-capability package, provenance, version, and admission contracts.

This module is intentionally outside the product execution chain.  It validates and
admits immutable learned-capability packages into the existing explicit local
Library/Registry, but it never creates a RuntimePlan, calls a Runner, grants input
ownership, writes Strategy Memory, or exposes network/MCP authority.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import threading
import time
from typing import Any, Iterable, Iterator, Mapping
import zipfile

from automation_studio.behavior_promotion import BEHAVIOR_PROMOTION_CONTRACT
from automation_studio.environment_goal_contract import REQUEST_SIDE_EFFECT_CLASSES
from automation_studio.learned_behavior_library import (
    LearnedBehaviorLibraryAdmittedAsset,
    LearnedBehaviorLibraryRepository,
)
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest,
    LearnedCapabilityManifestError,
    load_learned_capability_manifest,
    manifest_path_for_blueprint,
    save_learned_capability_manifest,
    validate_manifest_blueprint_integrity,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryRepository,
)
from automation_studio.learned_knowledge_object_store import (
    LearnedKnowledgeObjectStore,
    LearnedKnowledgeObjectStoreError,
)


LEARNED_CAPABILITY_PACKAGE_SCHEMA = "learned_capability_package_v0_1"
LEARNED_CAPABILITY_PACKAGE_CONTRACT = (
    "explicit_versioned_content_hashed_learned_capability_transport_exact_objects_"
    "provenance_dependency_compatibility_manual_or_trusted_policy_admission_no_runtime_v0_1"
)
LEARNED_CAPABILITY_PACKAGE_CAPABILITY_SCHEMA = "learned_capability_package_capability_v0_1"
LEARNED_CAPABILITY_PACKAGE_PROVENANCE_SCHEMA = "learned_capability_package_provenance_v0_1"
LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME = "package.json"
LEARNED_CAPABILITY_PACKAGE_SUFFIX = ".koyori_learned_capability_package.zip"

LEARNED_CAPABILITY_ADMISSION_STATE_SCHEMA = "learned_capability_admission_state_v0_1"
LEARNED_CAPABILITY_ADMISSION_RECORD_SCHEMA = "learned_capability_admission_record_v0_1"
LEARNED_CAPABILITY_ADMISSION_CONTRACT = (
    "local_explicit_package_admission_truth_manual_or_trusted_policy_exact_hash_provenance_"
    "atomic_state_no_runtime_no_input_no_mcp_v0_1"
)
LEARNED_CAPABILITY_ADMISSION_FILENAME = "learned_capability_admissions_v1.json"

PACKAGE_SOURCE_KINDS = frozenset({"local_export", "manual_import", "peer_koyori", "external_package"})
PACKAGE_DECISION_MODES = frozenset({"manual", "trusted_policy"})
PACKAGE_RECORD_STATES = frozenset({"approved", "materialized"})
_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_OBJECT_PATH_RE = re.compile(r"^objects/sha256/([0-9a-f]{2})/([0-9a-f]{64})$")


class LearnedCapabilityPackageError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha_bytes(payload: bytes) -> str:
    return "sha256:" + sha256(payload).hexdigest()


def _sha_payload(value: Any) -> str:
    return _sha_bytes(_canonical_json(value).encode("utf-8"))


def _file_sha(path: Path) -> str:
    return _sha_bytes(path.read_bytes())


def _strict_keys(payload: Mapping[str, Any], allowed: set[str], code: str) -> None:
    extra = sorted(str(key) for key in set(payload) - allowed)
    if extra:
        raise LearnedCapabilityPackageError(f"{code}: {','.join(extra)}")


def _validated_hash(value: str, *, code: str) -> str:
    text = _stable_text(value).lower()
    if not _HASH_RE.fullmatch(text):
        raise LearnedCapabilityPackageError(code)
    return text


def _string_tuple(value: Any, *, code: str) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple)):
        raise LearnedCapabilityPackageError(code)
    result = tuple(_stable_text(item) for item in value)
    if any(not item for item in result):
        raise LearnedCapabilityPackageError(code)
    return result


def _object_arcname(content_hash: str) -> str:
    normalized = _validated_hash(content_hash, code="LEARNED_CAPABILITY_PACKAGE_OBJECT_HASH_INVALID")
    digest = normalized.split(":", 1)[1]
    return f"objects/sha256/{digest[:2]}/{digest}"


@dataclass(frozen=True, slots=True)
class LearnedCapabilityPackageProvenance:
    source_kind: str
    publisher_id: str
    source_instance_id: str
    created_at_ms: int
    note: str = ""
    schema: str = LEARNED_CAPABILITY_PACKAGE_PROVENANCE_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_PACKAGE_PROVENANCE_SCHEMA:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_PROVENANCE_SCHEMA_UNSUPPORTED")
        if self.source_kind not in PACKAGE_SOURCE_KINDS:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_SOURCE_KIND_UNSUPPORTED")
        if not _stable_text(self.publisher_id) or not _stable_text(self.source_instance_id):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_PROVENANCE_IDENTITY_EMPTY")
        if isinstance(self.created_at_ms, bool) or not isinstance(self.created_at_ms, int) or self.created_at_ms <= 0:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_PROVENANCE_TIME_INVALID")

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilityPackageProvenance":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_PROVENANCE_OBJECT_REQUIRED")
        data = dict(payload)
        _strict_keys(data, {"schema", "source_kind", "publisher_id", "source_instance_id", "created_at_ms", "note"}, "LEARNED_CAPABILITY_PACKAGE_PROVENANCE_ADDITIONAL_FIELD")
        return cls(
            schema=_stable_text(data.get("schema")),
            source_kind=_stable_text(data.get("source_kind")),
            publisher_id=_stable_text(data.get("publisher_id")),
            source_instance_id=_stable_text(data.get("source_instance_id")),
            created_at_ms=data.get("created_at_ms"),
            note=_stable_text(data.get("note")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "source_kind": self.source_kind,
            "publisher_id": self.publisher_id,
            "source_instance_id": self.source_instance_id,
            "created_at_ms": int(self.created_at_ms),
            "note": self.note,
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilityPackageCapability:
    capability_id: str
    revision: str
    content_hash: str
    manifest_object_hash: str
    blueprint_object_hash: str
    schema: str = LEARNED_CAPABILITY_PACKAGE_CAPABILITY_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_PACKAGE_CAPABILITY_SCHEMA:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_CAPABILITY_SCHEMA_UNSUPPORTED")
        if not _stable_text(self.capability_id) or not _stable_text(self.revision):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_CAPABILITY_IDENTITY_EMPTY")
        _validated_hash(self.content_hash, code="LEARNED_CAPABILITY_PACKAGE_CAPABILITY_CONTENT_HASH_INVALID")
        _validated_hash(self.manifest_object_hash, code="LEARNED_CAPABILITY_PACKAGE_MANIFEST_OBJECT_HASH_INVALID")
        _validated_hash(self.blueprint_object_hash, code="LEARNED_CAPABILITY_PACKAGE_BLUEPRINT_OBJECT_HASH_INVALID")

    @property
    def entry_key(self) -> str:
        return f"{self.capability_id}@{self.revision}"

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilityPackageCapability":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_CAPABILITY_OBJECT_REQUIRED")
        data = dict(payload)
        _strict_keys(data, {"schema", "capability_id", "revision", "content_hash", "manifest_object_hash", "blueprint_object_hash"}, "LEARNED_CAPABILITY_PACKAGE_CAPABILITY_ADDITIONAL_FIELD")
        return cls(
            schema=_stable_text(data.get("schema")),
            capability_id=_stable_text(data.get("capability_id")),
            revision=_stable_text(data.get("revision")),
            content_hash=_stable_text(data.get("content_hash")),
            manifest_object_hash=_stable_text(data.get("manifest_object_hash")),
            blueprint_object_hash=_stable_text(data.get("blueprint_object_hash")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "capability_id": self.capability_id,
            "revision": self.revision,
            "content_hash": self.content_hash,
            "manifest_object_hash": self.manifest_object_hash,
            "blueprint_object_hash": self.blueprint_object_hash,
        }


def _package_content_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "compatibility": deepcopy(dict(payload.get("compatibility", {}) or {})),
        "capabilities": sorted(
            [deepcopy(dict(item)) for item in list(payload.get("capabilities", []) or [])],
            key=lambda item: (_stable_text(item.get("capability_id")), _stable_text(item.get("revision"))),
        ),
    }


def compute_learned_capability_package_content_hash(payload: Mapping[str, Any]) -> str:
    """Return immutable package-content identity, excluding logical package id/version/provenance."""
    return _sha_payload(_package_content_payload(payload))


@dataclass(frozen=True, slots=True)
class LearnedCapabilityPackage:
    package_id: str
    package_version: str
    package_content_hash: str
    provenance: LearnedCapabilityPackageProvenance
    capabilities: tuple[LearnedCapabilityPackageCapability, ...]
    compatibility: dict[str, Any] = field(default_factory=dict)
    schema: str = LEARNED_CAPABILITY_PACKAGE_SCHEMA
    contract: str = LEARNED_CAPABILITY_PACKAGE_CONTRACT

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_PACKAGE_SCHEMA:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_SCHEMA_UNSUPPORTED")
        if self.contract != LEARNED_CAPABILITY_PACKAGE_CONTRACT:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_CONTRACT_UNSUPPORTED")
        if not _stable_text(self.package_id) or not _stable_text(self.package_version):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_IDENTITY_EMPTY")
        if not self.capabilities:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_CAPABILITIES_EMPTY")
        keys = [item.entry_key for item in self.capabilities]
        if len(keys) != len(set(keys)):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_DUPLICATE_CAPABILITY_REVISION")
        expected = compute_learned_capability_package_content_hash(self.to_dict(include_hash=False))
        if self.package_content_hash != expected:
            raise LearnedCapabilityPackageError(
                f"LEARNED_CAPABILITY_PACKAGE_CONTENT_HASH_MISMATCH: expected={expected} actual={self.package_content_hash}"
            )

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilityPackage":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_OBJECT_REQUIRED")
        data = dict(payload)
        _strict_keys(data, {"schema", "contract", "package_id", "package_version", "package_content_hash", "provenance", "capabilities", "compatibility"}, "LEARNED_CAPABILITY_PACKAGE_ADDITIONAL_FIELD")
        compatibility = data.get("compatibility", {})
        if not isinstance(compatibility, dict):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_COMPATIBILITY_INVALID")
        raw_capabilities = data.get("capabilities", [])
        if not isinstance(raw_capabilities, list):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_CAPABILITIES_INVALID")
        return cls(
            schema=_stable_text(data.get("schema")),
            contract=_stable_text(data.get("contract")),
            package_id=_stable_text(data.get("package_id")),
            package_version=_stable_text(data.get("package_version")),
            package_content_hash=_stable_text(data.get("package_content_hash")),
            provenance=LearnedCapabilityPackageProvenance.from_dict(data.get("provenance")),
            capabilities=tuple(LearnedCapabilityPackageCapability.from_dict(item) for item in raw_capabilities),
            compatibility=deepcopy(compatibility),
        )

    def to_dict(self, *, include_hash: bool = True) -> dict[str, Any]:
        data = {
            "schema": self.schema,
            "contract": self.contract,
            "package_id": self.package_id,
            "package_version": self.package_version,
            "package_content_hash": self.package_content_hash if include_hash else "",
            "provenance": self.provenance.to_dict(),
            "capabilities": [item.to_dict() for item in self.capabilities],
            "compatibility": deepcopy(self.compatibility),
        }
        return data


@dataclass(frozen=True, slots=True)
class LearnedCapabilityAdmissionPolicy:
    policy_id: str = "lc4.manual_default"
    allowed_source_kinds: tuple[str, ...] = tuple(sorted(PACKAGE_SOURCE_KINDS))
    allowed_side_effect_policies: tuple[str, ...] = tuple(sorted(REQUEST_SIDE_EFFECT_CLASSES))
    trusted_publisher_ids: tuple[str, ...] = ()
    allow_trusted_policy_admission: bool = False
    require_external_resource_resolution: bool = True
    max_entries: int = 256
    max_total_uncompressed_bytes: int = 256 * 1024 * 1024
    max_single_object_bytes: int = 128 * 1024 * 1024

    def __post_init__(self) -> None:
        if not _stable_text(self.policy_id):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_POLICY_ID_EMPTY")
        if any(item not in PACKAGE_SOURCE_KINDS for item in self.allowed_source_kinds):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_POLICY_SOURCE_KIND_INVALID")
        if any(item not in REQUEST_SIDE_EFFECT_CLASSES for item in self.allowed_side_effect_policies):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_POLICY_SIDE_EFFECT_INVALID")
        if self.max_entries <= 0 or self.max_total_uncompressed_bytes <= 0 or self.max_single_object_bytes <= 0:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_POLICY_BUDGET_INVALID")


@dataclass(frozen=True, slots=True)
class LearnedCapabilityAdmissionContext:
    available_model_resources: tuple[tuple[str, str], ...] = ()
    available_observer_profiles: tuple[tuple[str, str], ...] = ()

    @staticmethod
    def _matches(candidates: tuple[tuple[str, str], ...], ref_id: str, revision_or_hash: str) -> bool:
        rid = _stable_text(ref_id)
        rev = _stable_text(revision_or_hash)
        for candidate_id, candidate_rev in candidates:
            if _stable_text(candidate_id) != rid:
                continue
            if not rev or _stable_text(candidate_rev) == rev:
                return True
        return False

    def model_available(self, ref_id: str, revision_or_hash: str) -> bool:
        return self._matches(self.available_model_resources, ref_id, revision_or_hash)

    def observer_available(self, ref_id: str, revision_or_hash: str) -> bool:
        return self._matches(self.available_observer_profiles, ref_id, revision_or_hash)


@dataclass(frozen=True, slots=True)
class LearnedCapabilityManualApproval:
    package_content_hash: str
    approved_by: str
    approved_at_ms: int
    note: str = ""

    def __post_init__(self) -> None:
        _validated_hash(self.package_content_hash, code="LEARNED_CAPABILITY_MANUAL_APPROVAL_HASH_INVALID")
        if not _stable_text(self.approved_by):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_MANUAL_APPROVER_EMPTY")
        if isinstance(self.approved_at_ms, bool) or not isinstance(self.approved_at_ms, int) or self.approved_at_ms <= 0:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_MANUAL_APPROVAL_TIME_INVALID")


@dataclass(frozen=True, slots=True)
class LearnedCapabilityPackageInspection:
    ok: bool
    package: LearnedCapabilityPackage | None
    transport_sha256: str
    descriptor_sha256: str
    decision_mode: str
    manual_approval_required: bool
    dependency_diagnostics: tuple[dict[str, Any], ...]
    compatibility_diagnostics: tuple[str, ...]
    blocked_reasons: tuple[str, ...]
    manifests: tuple[LearnedCapabilityManifest, ...]
    object_payloads: dict[str, bytes]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "package": self.package.to_dict() if self.package is not None else None,
            "transport_sha256": self.transport_sha256,
            "descriptor_sha256": self.descriptor_sha256,
            "decision_mode": self.decision_mode,
            "manual_approval_required": bool(self.manual_approval_required),
            "dependency_diagnostics": [deepcopy(item) for item in self.dependency_diagnostics],
            "compatibility_diagnostics": list(self.compatibility_diagnostics),
            "blocked_reasons": list(self.blocked_reasons),
            "runtime_authority": False,
            "input_authority": False,
            "mcp_authority": False,
            "cloud_registry": False,
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilityPackageAdmissionResult:
    ok: bool
    admitted: bool
    idempotent: bool
    package_id: str
    package_version: str
    package_content_hash: str
    admission_record_id: str
    decision_mode: str
    library_revision: int
    registry_revision: str
    admitted_entry_keys: tuple[str, ...]
    already_present_entry_keys: tuple[str, ...]
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "admitted": bool(self.admitted),
            "idempotent": bool(self.idempotent),
            "package_id": self.package_id,
            "package_version": self.package_version,
            "package_content_hash": self.package_content_hash,
            "admission_record_id": self.admission_record_id,
            "decision_mode": self.decision_mode,
            "library_revision": int(self.library_revision),
            "registry_revision": self.registry_revision,
            "admitted_entry_keys": list(self.admitted_entry_keys),
            "already_present_entry_keys": list(self.already_present_entry_keys),
            "runtime_authority": False,
            "input_authority": False,
            "strategy_memory_write_authority": False,
            "mcp_authority": False,
            "error_code": self.error_code,
            "detail": self.detail,
        }


def _admission_state_hash(payload: Mapping[str, Any]) -> str:
    canonical = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return _sha_payload(canonical)


def _empty_admission_state() -> dict[str, Any]:
    state = {
        "schema": LEARNED_CAPABILITY_ADMISSION_STATE_SCHEMA,
        "contract": LEARNED_CAPABILITY_ADMISSION_CONTRACT,
        "revision": 0,
        "records": [],
    }
    state["state_hash"] = _admission_state_hash(state)
    return state


def validate_learned_capability_admission_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    _strict_keys(data, {"schema", "contract", "revision", "records", "state_hash"}, "LEARNED_CAPABILITY_ADMISSION_STATE_ADDITIONAL_FIELD")
    if _stable_text(data.get("schema")) != LEARNED_CAPABILITY_ADMISSION_STATE_SCHEMA:
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_STATE_SCHEMA_UNSUPPORTED")
    if _stable_text(data.get("contract")) != LEARNED_CAPABILITY_ADMISSION_CONTRACT:
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_STATE_CONTRACT_UNSUPPORTED")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_STATE_REVISION_INVALID")
    records = data.get("records")
    if not isinstance(records, list) or any(not isinstance(item, Mapping) for item in records):
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_RECORDS_INVALID")
    ids: set[str] = set()
    versions: dict[tuple[str, str], str] = {}
    for raw in records:
        record = dict(raw)
        required = {
            "schema", "admission_record_id", "package_id", "package_version", "package_content_hash",
            "transport_sha256", "descriptor_sha256", "policy_id", "decision_mode", "approved_by",
            "approved_at_ms", "state", "materialized", "library_revision", "registry_revision",
            "entry_keys", "source_provenance",
        }
        if not required.issubset(record):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_RECORD_INCOMPLETE")
        if _stable_text(record.get("schema")) != LEARNED_CAPABILITY_ADMISSION_RECORD_SCHEMA:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_RECORD_SCHEMA_UNSUPPORTED")
        record_id = _stable_text(record.get("admission_record_id"))
        if not record_id or record_id in ids:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_RECORD_ID_INVALID")
        ids.add(record_id)
        package_hash = _validated_hash(_stable_text(record.get("package_content_hash")), code="LEARNED_CAPABILITY_ADMISSION_PACKAGE_HASH_INVALID")
        key = (_stable_text(record.get("package_id")), _stable_text(record.get("package_version")))
        if not all(key):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_PACKAGE_IDENTITY_EMPTY")
        previous = versions.get(key)
        if previous is not None and previous != package_hash:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_PACKAGE_VERSION_CONTENT_CONFLICT")
        versions[key] = package_hash
        if _stable_text(record.get("decision_mode")) not in PACKAGE_DECISION_MODES:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_DECISION_MODE_INVALID")
        if _stable_text(record.get("state")) not in PACKAGE_RECORD_STATES:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_RECORD_STATE_INVALID")
        if not isinstance(record.get("entry_keys"), list):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_RECORD_ENTRY_KEYS_INVALID")
        if not isinstance(record.get("source_provenance"), Mapping):
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_RECORD_PROVENANCE_INVALID")
    if _stable_text(data.get("state_hash")) != _admission_state_hash(data):
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_STATE_HASH_MISMATCH")
    return deepcopy(data)


class LearnedCapabilityAdmissionRepository:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.path = self.root / LEARNED_CAPABILITY_ADMISSION_FILENAME
        self._lock_path = self.root / f".{LEARNED_CAPABILITY_ADMISSION_FILENAME}.lock"
        self._lock = threading.RLock()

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

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.path.is_file():
            return _empty_admission_state()
        try:
            return validate_learned_capability_admission_state(json.loads(self.path.read_text(encoding="utf-8")))
        except Exception as exc:
            raise LearnedCapabilityPackageError(f"LEARNED_CAPABILITY_ADMISSION_STATE_READ_FAILED: {exc}") from exc

    def load(self) -> dict[str, Any]:
        with self._lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def _atomic_write(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", prefix=f".{self.path.name}.", suffix=".tmp", dir=self.root, delete=False) as handle:
                temp_path = Path(handle.name)
                handle.write(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def upsert(self, record: Mapping[str, Any]) -> dict[str, Any]:
        candidate = deepcopy(dict(record))
        if _stable_text(candidate.get("schema")) != LEARNED_CAPABILITY_ADMISSION_RECORD_SCHEMA:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_RECORD_SCHEMA_UNSUPPORTED")
        with self._lock:
            with self._exclusive_file_lock():
                state = self._load_unlocked()
                records = [deepcopy(dict(item)) for item in list(state.get("records", []) or [])]
                package_key = (_stable_text(candidate.get("package_id")), _stable_text(candidate.get("package_version")))
                package_hash = _stable_text(candidate.get("package_content_hash"))
                for item in records:
                    if (_stable_text(item.get("package_id")), _stable_text(item.get("package_version"))) == package_key and _stable_text(item.get("package_content_hash")) != package_hash:
                        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_ADMISSION_PACKAGE_VERSION_CONTENT_CONFLICT")
                record_id = _stable_text(candidate.get("admission_record_id"))
                index = next((i for i, item in enumerate(records) if _stable_text(item.get("admission_record_id")) == record_id), None)
                if index is None:
                    records.append(candidate)
                else:
                    records[index] = candidate
                new_state = {
                    "schema": LEARNED_CAPABILITY_ADMISSION_STATE_SCHEMA,
                    "contract": LEARNED_CAPABILITY_ADMISSION_CONTRACT,
                    "revision": int(state.get("revision", 0) or 0) + 1,
                    "records": records,
                }
                new_state["state_hash"] = _admission_state_hash(new_state)
                validate_learned_capability_admission_state(new_state)
                self._atomic_write(new_state)
                return deepcopy(candidate)

    def snapshot(self) -> dict[str, Any]:
        state = self.load()
        return {
            **deepcopy(state),
            "record_count": len(state.get("records", []) or []),
            "runtime_authority": False,
            "input_authority": False,
            "strategy_memory_authority": False,
            "mcp_authority": False,
            "cloud_registry": False,
        }


def _compatibility_payload() -> dict[str, Any]:
    return {
        "manifest_schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "manifest_contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "behavior_promotion_contract": BEHAVIOR_PROMOTION_CONTRACT,
        "package_object_algorithm": "sha256",
        "execution_authority_transferred": False,
    }


def _make_package(
    *,
    package_id: str,
    package_version: str,
    provenance: LearnedCapabilityPackageProvenance,
    capabilities: Iterable[LearnedCapabilityPackageCapability],
) -> LearnedCapabilityPackage:
    items = tuple(sorted(capabilities, key=lambda item: item.entry_key))
    base = {
        "schema": LEARNED_CAPABILITY_PACKAGE_SCHEMA,
        "contract": LEARNED_CAPABILITY_PACKAGE_CONTRACT,
        "package_id": _stable_text(package_id),
        "package_version": _stable_text(package_version),
        "package_content_hash": "",
        "provenance": provenance.to_dict(),
        "capabilities": [item.to_dict() for item in items],
        "compatibility": _compatibility_payload(),
    }
    content_hash = compute_learned_capability_package_content_hash(base)
    return LearnedCapabilityPackage(
        package_id=_stable_text(package_id),
        package_version=_stable_text(package_version),
        package_content_hash=content_hash,
        provenance=provenance,
        capabilities=items,
        compatibility=_compatibility_payload(),
    )


def _write_deterministic_zip(output_path: Path, descriptor_bytes: bytes, objects: Mapping[str, bytes]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(f".{output_path.name}.{os.getpid()}.tmp")
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for name, payload in [(LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME, descriptor_bytes), *sorted(objects.items())]:
                info = zipfile.ZipInfo(filename=name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                archive.writestr(info, payload)
        os.replace(temp_path, output_path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


class LearnedCapabilityPackageBuilder:
    def __init__(
        self,
        root: str | Path,
        *,
        registry_repository: LearnedCapabilityRegistryRepository | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.library_repository = LearnedBehaviorLibraryRepository(self.root)
        self.registry_repository = registry_repository or LearnedCapabilityRegistryRepository(self.root, library_repository=self.library_repository)
        self.object_store = LearnedKnowledgeObjectStore(self.root)

    def build(
        self,
        *,
        entry_keys: Iterable[str],
        package_id: str,
        package_version: str,
        provenance: LearnedCapabilityPackageProvenance,
        output_path: str | Path,
    ) -> dict[str, Any]:
        requested = tuple(dict.fromkeys(_stable_text(item) for item in entry_keys if _stable_text(item)))
        if not requested:
            raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_ENTRY_KEYS_EMPTY")
        registry_state = self.registry_repository.synchronize()
        by_key = {
            entry.entry_key: entry
            for entry in (LearnedCapabilityRegistryEntry.from_dict(item) for item in list(registry_state.get("entries", []) or []))
        }
        package_caps: list[LearnedCapabilityPackageCapability] = []
        objects: dict[str, bytes] = {}
        for key in requested:
            entry = by_key.get(key)
            if entry is None:
                raise LearnedCapabilityPackageError(f"LEARNED_CAPABILITY_PACKAGE_ENTRY_NOT_FOUND: {key}")
            manifest_path = (self.root / entry.manifest_relative_path).resolve(strict=False)
            blueprint_path = (self.root / entry.blueprint_relative_path).resolve(strict=False)
            if not manifest_path.is_file() or not blueprint_path.is_file():
                raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_SOURCE_ASSET_MISSING")
            if _file_sha(manifest_path) != entry.manifest_sha256 or _file_sha(blueprint_path) != entry.blueprint_sha256:
                raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_SOURCE_ASSET_HASH_MISMATCH")
            manifest = load_learned_capability_manifest(manifest_path)
            validate_manifest_blueprint_integrity(manifest, blueprint_path, load_project=True)
            manifest_put = self.object_store.put_file(manifest_path, expected_hash=entry.manifest_sha256, object_kind="learned_capability_manifest")
            blueprint_put = self.object_store.put_file(blueprint_path, expected_hash=entry.blueprint_sha256, object_kind="learned_blueprint")
            manifest_bytes = Path(manifest_put.object_path).read_bytes()
            blueprint_bytes = Path(blueprint_put.object_path).read_bytes()
            objects[_object_arcname(entry.manifest_sha256)] = manifest_bytes
            objects[_object_arcname(entry.blueprint_sha256)] = blueprint_bytes
            package_caps.append(LearnedCapabilityPackageCapability(
                capability_id=entry.capability_id,
                revision=entry.revision,
                content_hash=entry.content_hash,
                manifest_object_hash=entry.manifest_sha256,
                blueprint_object_hash=entry.blueprint_sha256,
            ))
        package = _make_package(
            package_id=package_id,
            package_version=package_version,
            provenance=provenance,
            capabilities=package_caps,
        )
        descriptor_bytes = (json.dumps(package.to_dict(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        output = Path(output_path).expanduser().resolve(strict=False)
        _write_deterministic_zip(output, descriptor_bytes, objects)
        return {
            "package": package.to_dict(),
            "output_path": output.as_posix(),
            "transport_sha256": _file_sha(output),
            "descriptor_sha256": _sha_bytes(descriptor_bytes),
            "object_count": len(objects),
            "runtime_authority": False,
            "input_authority": False,
            "cloud_registry": False,
        }


def _read_secure_package_zip(path: Path, policy: LearnedCapabilityAdmissionPolicy) -> tuple[bytes, dict[str, bytes], str]:
    if not path.is_file():
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_FILE_MISSING")
    transport_hash = _file_sha(path)
    descriptor: bytes | None = None
    objects: dict[str, bytes] = {}
    seen: set[str] = set()
    total = 0
    try:
        with zipfile.ZipFile(path, "r") as archive:
            infos = archive.infolist()
            if len(infos) > policy.max_entries:
                raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_ENTRY_BUDGET_EXCEEDED")
            for info in infos:
                name = info.filename
                if name in seen:
                    raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_DUPLICATE_ZIP_ENTRY")
                seen.add(name)
                if info.is_dir() or "\\" in name:
                    raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_ZIP_ENTRY_INVALID")
                posix = PurePosixPath(name)
                if posix.is_absolute() or ".." in posix.parts:
                    raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_ZIP_PATH_TRAVERSAL")
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode not in (0, 0o100000):
                    raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_ZIP_SPECIAL_FILE_FORBIDDEN")
                if info.file_size > policy.max_single_object_bytes:
                    raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_OBJECT_BUDGET_EXCEEDED")
                total += int(info.file_size)
                if total > policy.max_total_uncompressed_bytes:
                    raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_TOTAL_BUDGET_EXCEEDED")
                if name != LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME and not _OBJECT_PATH_RE.fullmatch(name):
                    raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_UNEXPECTED_ZIP_ENTRY")
                payload = archive.read(info)
                if len(payload) != info.file_size:
                    raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_ZIP_READ_SIZE_MISMATCH")
                if name == LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME:
                    descriptor = payload
                else:
                    objects[name] = payload
    except zipfile.BadZipFile as exc:
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_BAD_ZIP") from exc
    if descriptor is None:
        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_MISSING")
    return descriptor, objects, transport_hash


def _resolve_capability_dependencies(
    manifests: tuple[LearnedCapabilityManifest, ...],
    local_entries: tuple[LearnedCapabilityRegistryEntry, ...],
    context: LearnedCapabilityAdmissionContext,
    policy: LearnedCapabilityAdmissionPolicy,
) -> tuple[dict[str, Any], ...]:
    package_entries = {
        f"{manifest.capability_id}@{manifest.revision}": (manifest.capability_id, manifest.revision, manifest.content_hash)
        for manifest in manifests
    }
    candidates: dict[str, list[tuple[str, str, str, str]]] = {}
    for key, (cap_id, revision, content_hash) in package_entries.items():
        candidates.setdefault(cap_id, []).append((key, revision, content_hash, "package"))
    for entry in local_entries:
        candidates.setdefault(entry.capability_id, []).append((entry.entry_key, entry.revision, entry.content_hash, "local"))
    diagnostics: list[dict[str, Any]] = []
    for manifest in manifests:
        source_key = f"{manifest.capability_id}@{manifest.revision}"
        for ref in manifest.dependency_refs:
            pool = list(candidates.get(ref.ref_id, []))
            requested = _stable_text(ref.revision_or_hash)
            if requested:
                pool = [item for item in pool if item[1] == requested or item[2] == requested]
            unique = {item[0]: item for item in pool}
            state = "resolved" if len(unique) == 1 else ("missing_required" if not unique and ref.required else ("optional_missing" if not unique else "ambiguous"))
            diagnostics.append({
                "source_entry_key": source_key,
                "relation": "requires_capability",
                "ref_id": ref.ref_id,
                "revision_or_hash": ref.revision_or_hash,
                "required": bool(ref.required),
                "resolution_state": state,
                "candidate_target_keys": sorted(unique),
            })
        for ref in manifest.model_resource_refs:
            available = context.model_available(ref.ref_id, ref.revision_or_hash)
            state = "resolved" if available else ("missing_required" if ref.required else "optional_missing")
            if not policy.require_external_resource_resolution and not available:
                state = "external_unverified"
            diagnostics.append({
                "source_entry_key": source_key,
                "relation": "uses_model_resource",
                "ref_id": ref.ref_id,
                "revision_or_hash": ref.revision_or_hash,
                "required": bool(ref.required),
                "resolution_state": state,
                "candidate_target_keys": [],
            })
        for ref in manifest.observer_profile_refs:
            available = context.observer_available(ref.ref_id, ref.revision_or_hash)
            state = "resolved" if available else ("missing_required" if ref.required else "optional_missing")
            if not policy.require_external_resource_resolution and not available:
                state = "external_unverified"
            diagnostics.append({
                "source_entry_key": source_key,
                "relation": "uses_observer_profile",
                "ref_id": ref.ref_id,
                "revision_or_hash": ref.revision_or_hash,
                "required": bool(ref.required),
                "resolution_state": state,
                "candidate_target_keys": [],
            })
    return tuple(diagnostics)


class LearnedCapabilityPackageAdmissionService:
    def __init__(
        self,
        root: str | Path,
        *,
        library_repository: LearnedBehaviorLibraryRepository | None = None,
        registry_repository: LearnedCapabilityRegistryRepository | None = None,
        admission_repository: LearnedCapabilityAdmissionRepository | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.library_repository = library_repository or LearnedBehaviorLibraryRepository(self.root)
        self.registry_repository = registry_repository or LearnedCapabilityRegistryRepository(self.root, library_repository=self.library_repository)
        self.admission_repository = admission_repository or LearnedCapabilityAdmissionRepository(self.root)
        self.object_store = LearnedKnowledgeObjectStore(self.root)

    def inspect(
        self,
        package_path: str | Path,
        *,
        policy: LearnedCapabilityAdmissionPolicy | None = None,
        context: LearnedCapabilityAdmissionContext | None = None,
    ) -> LearnedCapabilityPackageInspection:
        policy = policy or LearnedCapabilityAdmissionPolicy()
        context = context or LearnedCapabilityAdmissionContext()
        blocked: list[str] = []
        compatibility_diagnostics: list[str] = []
        try:
            descriptor_bytes, object_payloads, transport_hash = _read_secure_package_zip(Path(package_path).expanduser().resolve(strict=False), policy)
            descriptor_sha = _sha_bytes(descriptor_bytes)
            try:
                payload = json.loads(descriptor_bytes.decode("utf-8"))
            except Exception as exc:
                raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_JSON_INVALID") from exc
            package = LearnedCapabilityPackage.from_dict(payload)
            if package.provenance.source_kind not in policy.allowed_source_kinds:
                blocked.append("SOURCE_KIND_NOT_ALLOWED")
            compatibility = dict(package.compatibility or {})
            if _stable_text(compatibility.get("manifest_schema")) != LEARNED_CAPABILITY_MANIFEST_SCHEMA:
                blocked.append("MANIFEST_SCHEMA_INCOMPATIBLE")
            if _stable_text(compatibility.get("manifest_contract")) != LEARNED_CAPABILITY_MANIFEST_CONTRACT:
                blocked.append("MANIFEST_CONTRACT_INCOMPATIBLE")
            if _stable_text(compatibility.get("behavior_promotion_contract")) != BEHAVIOR_PROMOTION_CONTRACT:
                blocked.append("BEHAVIOR_PROMOTION_CONTRACT_INCOMPATIBLE")
            if bool(compatibility.get("execution_authority_transferred", True)):
                blocked.append("EXECUTION_AUTHORITY_TRANSFER_FORBIDDEN")

            expected_object_names = {
                _object_arcname(ref.manifest_object_hash) for ref in package.capabilities
            } | {
                _object_arcname(ref.blueprint_object_hash) for ref in package.capabilities
            }
            if set(object_payloads) != expected_object_names:
                blocked.append("OBJECT_SET_MISMATCH")
            manifests: list[LearnedCapabilityManifest] = []
            with tempfile.TemporaryDirectory(prefix="koyori_lc4_inspect_") as temp_dir:
                temp_root = Path(temp_dir)
                for ref in package.capabilities:
                    manifest_name = _object_arcname(ref.manifest_object_hash)
                    blueprint_name = _object_arcname(ref.blueprint_object_hash)
                    manifest_bytes = object_payloads.get(manifest_name)
                    blueprint_bytes = object_payloads.get(blueprint_name)
                    if manifest_bytes is None or blueprint_bytes is None:
                        blocked.append(f"OBJECT_MISSING:{ref.entry_key}")
                        continue
                    if _sha_bytes(manifest_bytes) != ref.manifest_object_hash:
                        blocked.append(f"MANIFEST_OBJECT_HASH_MISMATCH:{ref.entry_key}")
                        continue
                    if _sha_bytes(blueprint_bytes) != ref.blueprint_object_hash:
                        blocked.append(f"BLUEPRINT_OBJECT_HASH_MISMATCH:{ref.entry_key}")
                        continue
                    manifest_path = temp_root / f"{sha256(ref.entry_key.encode()).hexdigest()}.manifest.json"
                    blueprint_path = temp_root / f"{sha256((ref.entry_key+'bp').encode()).hexdigest()}.blueprint_v2.json"
                    manifest_path.write_bytes(manifest_bytes)
                    blueprint_path.write_bytes(blueprint_bytes)
                    try:
                        manifest = load_learned_capability_manifest(manifest_path)
                        project = validate_manifest_blueprint_integrity(manifest, blueprint_path, load_project=True)
                    except (LearnedCapabilityManifestError, OSError, ValueError) as exc:
                        blocked.append(f"CAPABILITY_INTEGRITY_FAILED:{ref.entry_key}:{str(exc).split(':',1)[0]}")
                        continue
                    assert project is not None
                    if manifest.capability_id != ref.capability_id or manifest.revision != ref.revision or manifest.content_hash != ref.content_hash:
                        blocked.append(f"CAPABILITY_IDENTITY_MISMATCH:{ref.entry_key}")
                        continue
                    if manifest.executable_blueprint_ref.blueprint_sha256 != ref.blueprint_object_hash:
                        blocked.append(f"CAPABILITY_BLUEPRINT_REFERENCE_MISMATCH:{ref.entry_key}")
                        continue
                    if manifest.side_effect_policy not in policy.allowed_side_effect_policies:
                        blocked.append(f"SIDE_EFFECT_POLICY_NOT_ALLOWED:{ref.entry_key}")
                    provenance = dict(manifest.provenance or {})
                    for required_key in ("behavior_revision_id", "learning_scope_id", "source_blueprint_sha256", "promotion_policy_id"):
                        if not _stable_text(provenance.get(required_key)):
                            blocked.append(f"PROMOTION_PROVENANCE_INCOMPLETE:{ref.entry_key}:{required_key}")
                    promotion_meta = dict(project.meta.get("behavior_promotion", {}) or {})
                    if _stable_text(promotion_meta.get("contract")) != BEHAVIOR_PROMOTION_CONTRACT:
                        blocked.append(f"PROMOTION_METADATA_CONTRACT_MISMATCH:{ref.entry_key}")
                    for manifest_key, meta_key in (
                        ("behavior_revision_id", "behavior_revision_id"),
                        ("learning_scope_id", "learning_scope_id"),
                        ("source_blueprint_sha256", "source_blueprint_sha256"),
                        ("promotion_policy_id", "promotion_policy_id"),
                    ):
                        if _stable_text(provenance.get(manifest_key)) != _stable_text(promotion_meta.get(meta_key)):
                            blocked.append(f"PROMOTION_PROVENANCE_MISMATCH:{ref.entry_key}:{manifest_key}")
                    export = next(
                        item for item in project.project_capability_exports
                        if bool(item.enabled) and _stable_text(item.capability_id) == manifest.executable_blueprint_ref.capability_export_id
                    )
                    if _stable_text((export.metadata or {}).get("side_effect_policy")) != manifest.side_effect_policy:
                        blocked.append(f"SIDE_EFFECT_PROVENANCE_MISMATCH:{ref.entry_key}")
                    environment_meta = dict(project.meta.get("self_authoring_environment_contract", {}) or {})
                    allowed_effects = tuple(
                        _stable_text(item) for item in list(environment_meta.get("allowed_side_effect_policies", []) or []) if _stable_text(item)
                    )
                    if allowed_effects and manifest.side_effect_policy not in allowed_effects:
                        blocked.append(f"SIDE_EFFECT_ENVIRONMENT_CONTRACT_MISMATCH:{ref.entry_key}")
                    manifests.append(manifest)

            registry_state = self.registry_repository.synchronize()
            local_entries = tuple(LearnedCapabilityRegistryEntry.from_dict(item) for item in list(registry_state.get("entries", []) or []))
            local_by_key = {item.entry_key: item for item in local_entries}
            for ref in package.capabilities:
                existing = local_by_key.get(ref.entry_key)
                if existing is not None and existing.content_hash != ref.content_hash:
                    blocked.append(f"LOCAL_CAPABILITY_REVISION_CONTENT_CONFLICT:{ref.entry_key}")
            dependency_diagnostics = _resolve_capability_dependencies(tuple(manifests), local_entries, context, policy)
            for diagnostic in dependency_diagnostics:
                if diagnostic["resolution_state"] in {"missing_required", "ambiguous"}:
                    blocked.append(
                        f"DEPENDENCY_{diagnostic['resolution_state'].upper()}:{diagnostic['source_entry_key']}:{diagnostic['ref_id']}"
                    )
            trusted = package.provenance.publisher_id in set(policy.trusted_publisher_ids)
            decision_mode = "trusted_policy" if (trusted and policy.allow_trusted_policy_admission) else "manual"
            compatibility_diagnostics.extend([
                "package_schema_ok",
                "package_contract_ok",
                "manifest_contract_ok" if "MANIFEST_CONTRACT_INCOMPATIBLE" not in blocked else "manifest_contract_blocked",
                "exact_object_hashes_required",
                "standard_blueprint_integrity_checked",
            ])
            return LearnedCapabilityPackageInspection(
                ok=not blocked,
                package=package,
                transport_sha256=transport_hash,
                descriptor_sha256=descriptor_sha,
                decision_mode=decision_mode,
                manual_approval_required=decision_mode == "manual",
                dependency_diagnostics=dependency_diagnostics,
                compatibility_diagnostics=tuple(compatibility_diagnostics),
                blocked_reasons=tuple(sorted(set(blocked))),
                manifests=tuple(manifests),
                object_payloads=object_payloads,
            )
        except LearnedCapabilityPackageError as exc:
            return LearnedCapabilityPackageInspection(
                ok=False,
                package=None,
                transport_sha256="",
                descriptor_sha256="",
                decision_mode="manual",
                manual_approval_required=True,
                dependency_diagnostics=(),
                compatibility_diagnostics=(),
                blocked_reasons=(str(exc).split(":", 1)[0],),
                manifests=(),
                object_payloads={},
            )

    def admit(
        self,
        package_path: str | Path,
        *,
        policy: LearnedCapabilityAdmissionPolicy | None = None,
        context: LearnedCapabilityAdmissionContext | None = None,
        manual_approval: LearnedCapabilityManualApproval | None = None,
    ) -> LearnedCapabilityPackageAdmissionResult:
        policy = policy or LearnedCapabilityAdmissionPolicy()
        inspection = self.inspect(package_path, policy=policy, context=context)
        if not inspection.ok or inspection.package is None:
            return LearnedCapabilityPackageAdmissionResult(
                False, False, False, "", "", "", "", inspection.decision_mode, 0, "", (), (),
                "LEARNED_CAPABILITY_PACKAGE_ADMISSION_BLOCKED", ";".join(inspection.blocked_reasons),
            )
        package = inspection.package
        approved_by = ""
        approved_at_ms = int(time.time() * 1000)
        if inspection.manual_approval_required:
            if manual_approval is None:
                return LearnedCapabilityPackageAdmissionResult(
                    True, False, False, package.package_id, package.package_version, package.package_content_hash,
                    "", "manual", 0, "", (), (), "MANUAL_APPROVAL_REQUIRED", "",
                )
            if manual_approval.package_content_hash != package.package_content_hash:
                return LearnedCapabilityPackageAdmissionResult(
                    False, False, False, package.package_id, package.package_version, package.package_content_hash,
                    "", "manual", 0, "", (), (), "MANUAL_APPROVAL_PACKAGE_HASH_MISMATCH", "",
                )
            approved_by = manual_approval.approved_by
            approved_at_ms = manual_approval.approved_at_ms
        else:
            approved_by = f"trusted_policy:{package.provenance.publisher_id}"

        admission_digest = sha256(_canonical_json({
            "package_id": package.package_id,
            "package_version": package.package_version,
            "package_content_hash": package.package_content_hash,
            "descriptor_sha256": inspection.descriptor_sha256,
        }).encode("utf-8")).hexdigest()[:24]
        admission_record_id = f"learned.capability.admission.{admission_digest}"
        entry_keys = tuple(item.entry_key for item in package.capabilities)
        record = {
            "schema": LEARNED_CAPABILITY_ADMISSION_RECORD_SCHEMA,
            "admission_record_id": admission_record_id,
            "package_id": package.package_id,
            "package_version": package.package_version,
            "package_content_hash": package.package_content_hash,
            "transport_sha256": inspection.transport_sha256,
            "descriptor_sha256": inspection.descriptor_sha256,
            "policy_id": policy.policy_id,
            "decision_mode": inspection.decision_mode,
            "approved_by": approved_by,
            "approved_at_ms": int(approved_at_ms),
            "state": "approved",
            "materialized": False,
            "library_revision": 0,
            "registry_revision": "",
            "entry_keys": list(entry_keys),
            "source_provenance": package.provenance.to_dict(),
        }
        try:
            self.admission_repository.upsert(record)
        except LearnedCapabilityPackageError as exc:
            return LearnedCapabilityPackageAdmissionResult(
                False, False, False, package.package_id, package.package_version, package.package_content_hash,
                admission_record_id, inspection.decision_mode, 0, "", (), (), str(exc).split(":", 1)[0], str(exc),
            )

        current_registry = self.registry_repository.synchronize()
        local_entries = {
            item.entry_key: item
            for item in (LearnedCapabilityRegistryEntry.from_dict(raw) for raw in list(current_registry.get("entries", []) or []))
        }
        already_present = tuple(sorted(key for key in entry_keys if key in local_entries))
        to_materialize = [
            (ref, manifest)
            for ref, manifest in zip(package.capabilities, inspection.manifests)
            if ref.entry_key not in local_entries
        ]
        admitted_items: list[LearnedBehaviorLibraryAdmittedAsset] = []
        created_paths: list[Path] = []
        try:
            for ref, source_manifest in to_materialize:
                provenance = deepcopy(source_manifest.provenance)
                package_provenance = {
                    "schema": "learned_capability_package_admission_provenance_v0_1",
                    "admission_record_id": admission_record_id,
                    "package_id": package.package_id,
                    "package_version": package.package_version,
                    "package_content_hash": package.package_content_hash,
                    "source_manifest_sha256": ref.manifest_object_hash,
                    "source_blueprint_sha256": ref.blueprint_object_hash,
                    "source_package_provenance": package.provenance.to_dict(),
                    "policy_id": policy.policy_id,
                    "decision_mode": inspection.decision_mode,
                    "approved_by": approved_by,
                    "approved_at_ms": int(approved_at_ms),
                }
                provenance["package_admission"] = package_provenance
                local_manifest = replace(source_manifest, provenance=provenance, admission_state="approved")
                behavior_revision_id = _stable_text(source_manifest.provenance.get("behavior_revision_id"))
                destination = self.library_repository.destination_for_revision(behavior_revision_id)
                manifest_destination = manifest_path_for_blueprint(destination)
                destination.parent.mkdir(parents=True, exist_ok=True)
                blueprint_bytes = inspection.object_payloads[_object_arcname(ref.blueprint_object_hash)]
                if destination.exists():
                    if _file_sha(destination) != ref.blueprint_object_hash:
                        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_LOCAL_BLUEPRINT_PATH_CONFLICT")
                else:
                    temp = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
                    temp.write_bytes(blueprint_bytes)
                    if _file_sha(temp) != ref.blueprint_object_hash:
                        temp.unlink(missing_ok=True)
                        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_LOCAL_BLUEPRINT_STAGE_HASH_MISMATCH")
                    os.replace(temp, destination)
                    created_paths.append(destination)
                if manifest_destination.exists():
                    existing = load_learned_capability_manifest(manifest_destination)
                    if existing.capability_id != local_manifest.capability_id or existing.revision != local_manifest.revision or existing.content_hash != local_manifest.content_hash:
                        raise LearnedCapabilityPackageError("LEARNED_CAPABILITY_PACKAGE_LOCAL_MANIFEST_PATH_CONFLICT")
                    local_manifest_sha = _file_sha(manifest_destination)
                else:
                    save_learned_capability_manifest(local_manifest, manifest_destination)
                    created_paths.append(manifest_destination)
                    local_manifest_sha = _file_sha(manifest_destination)
                validate_manifest_blueprint_integrity(local_manifest, destination, load_project=True)
                self.object_store.put_bytes(
                    inspection.object_payloads[_object_arcname(ref.manifest_object_hash)],
                    expected_hash=ref.manifest_object_hash,
                    object_kind="source_package_manifest",
                )
                self.object_store.put_bytes(
                    blueprint_bytes,
                    expected_hash=ref.blueprint_object_hash,
                    object_kind="learned_blueprint",
                )
                self.object_store.put_file(
                    manifest_destination,
                    expected_hash=local_manifest_sha,
                    object_kind="admitted_learned_capability_manifest",
                )
                admitted_items.append(LearnedBehaviorLibraryAdmittedAsset(
                    behavior_revision_id=behavior_revision_id,
                    learning_scope_id=_stable_text(source_manifest.provenance.get("learning_scope_id")),
                    capability_id=source_manifest.capability_id,
                    capability_revision_or_hash=source_manifest.executable_blueprint_ref.capability_export_revision,
                    learned_capability_revision=source_manifest.revision,
                    learned_capability_content_hash=source_manifest.content_hash,
                    asset_path=destination.as_posix(),
                    manifest_path=manifest_destination.as_posix(),
                    promoted_asset_sha256=ref.blueprint_object_hash,
                    manifest_sha256=local_manifest_sha,
                    source_blueprint_sha256=_stable_text(source_manifest.provenance.get("source_blueprint_sha256")),
                    promotion_policy_id=_stable_text(source_manifest.provenance.get("promotion_policy_id")),
                    evidence_ids=tuple(_stable_text(item) for item in list(source_manifest.provenance.get("evidence_ids", []) or []) if _stable_text(item)),
                    package_id=package.package_id,
                    package_version=package.package_version,
                    package_content_hash=package.package_content_hash,
                    admission_record_id=admission_record_id,
                ))
            library_result = None
            if admitted_items:
                library_result = self.library_repository.register_admitted_assets(tuple(admitted_items))
                if not library_result.ok:
                    raise LearnedCapabilityPackageError(library_result.error_code or "LEARNED_CAPABILITY_PACKAGE_LIBRARY_REGISTRATION_FAILED")
                library_revision = library_result.revision
            else:
                library_revision = int(self.library_repository.load().state.get("revision", 0) or 0)
            registry_state = self.registry_repository.synchronize()
            registry_revision = _stable_text(registry_state.get("registry_revision"))
            record.update({
                "state": "materialized",
                "materialized": True,
                "library_revision": int(library_revision),
                "registry_revision": registry_revision,
            })
            self.admission_repository.upsert(record)
            admitted_keys = tuple(sorted(item.entry_key for item in self._entries_from_registry(registry_state) if item.entry_key in entry_keys and item.entry_key not in already_present))
            return LearnedCapabilityPackageAdmissionResult(
                True,
                True,
                not bool(admitted_items),
                package.package_id,
                package.package_version,
                package.package_content_hash,
                admission_record_id,
                inspection.decision_mode,
                library_revision,
                registry_revision,
                admitted_keys,
                already_present,
            )
        except (LearnedCapabilityPackageError, LearnedKnowledgeObjectStoreError, LearnedCapabilityManifestError, OSError, ValueError) as exc:
            # Any files created before explicit Library membership are harmless orphans;
            # the explicit Library remains the only product-discovery membership truth.
            return LearnedCapabilityPackageAdmissionResult(
                False, False, False, package.package_id, package.package_version, package.package_content_hash,
                admission_record_id, inspection.decision_mode, 0, "", (), already_present,
                str(exc).split(":", 1)[0], str(exc),
            )

    @staticmethod
    def _entries_from_registry(state: Mapping[str, Any]) -> tuple[LearnedCapabilityRegistryEntry, ...]:
        return tuple(LearnedCapabilityRegistryEntry.from_dict(item) for item in list(state.get("entries", []) or []))

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "learned_capability_package_admission_service_v0_1",
            "contract": LEARNED_CAPABILITY_PACKAGE_CONTRACT,
            "admissions": self.admission_repository.snapshot(),
            "package_admission": True,
            "versioned_packages": True,
            "provenance_preserved": True,
            "exact_hash_verification": True,
            "dependency_resolution": True,
            "manual_or_trusted_policy_admission": True,
            "cloud_registry": False,
            "cross_koyori_transport": False,
            "network_transport": False,
            "mcp_write_authority": False,
            "runtime_authority": False,
            "input_authority": False,
            "strategy_memory_write_authority": False,
        }


__all__ = [
    "LEARNED_CAPABILITY_PACKAGE_SCHEMA",
    "LEARNED_CAPABILITY_PACKAGE_CONTRACT",
    "LEARNED_CAPABILITY_PACKAGE_CAPABILITY_SCHEMA",
    "LEARNED_CAPABILITY_PACKAGE_PROVENANCE_SCHEMA",
    "LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME",
    "LEARNED_CAPABILITY_PACKAGE_SUFFIX",
    "LEARNED_CAPABILITY_ADMISSION_STATE_SCHEMA",
    "LEARNED_CAPABILITY_ADMISSION_RECORD_SCHEMA",
    "LEARNED_CAPABILITY_ADMISSION_CONTRACT",
    "LEARNED_CAPABILITY_ADMISSION_FILENAME",
    "LearnedCapabilityPackageError",
    "compute_learned_capability_package_content_hash",
    "LearnedCapabilityPackageProvenance",
    "LearnedCapabilityPackageCapability",
    "LearnedCapabilityPackage",
    "LearnedCapabilityAdmissionPolicy",
    "LearnedCapabilityAdmissionContext",
    "LearnedCapabilityManualApproval",
    "LearnedCapabilityPackageInspection",
    "LearnedCapabilityPackageAdmissionResult",
    "LearnedCapabilityAdmissionRepository",
    "LearnedCapabilityPackageBuilder",
    "LearnedCapabilityPackageAdmissionService",
    "validate_learned_capability_admission_state",
]
