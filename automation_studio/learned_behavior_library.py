from __future__ import annotations

"""Durable explicit index for promoted Learned Behavior Blueprint assets.

The library is deliberately an index, not a directory crawler and not an
execution service.  Phase 14D registers assets produced by the sealed Phase 13C
explicit promotion service; LC4 may additionally project an already validated,
locally admitted package into the same explicit membership truth. Goal authoring
may later pass indexed Blueprint paths to the sealed reuse-first authoring service;
this module never creates RuntimePlans, Runners, input authority, package trust,
or automatic promotion.
"""

from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Iterator

from automation_studio.behavior_promotion import (
    BEHAVIOR_PROMOTION_CONTRACT,
    BEHAVIOR_PROMOTION_METADATA_SCHEMA,
    BehaviorPromotionResult,
)
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.behavior_learning_repository import AUTOMATION_STUDIO_DATA_ROOT_ENV
from automation_studio.learned_capability_dependency_closure import (
    LearnedCapabilityDependencyClosureError,
    load_dependency_closure_manifest,
    verify_materialized_dependency_closure,
)
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifestError,
    load_learned_capability_manifest,
    save_learned_capability_manifest,
    validate_manifest_blueprint_integrity,
)
from automation_studio.learned_knowledge_object_store import (
    LearnedKnowledgeObjectStore,
    LearnedKnowledgeObjectStoreError,
)


LEARNED_BEHAVIOR_LIBRARY_SCHEMA = "learned_behavior_library_repository_v0_2"
LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA = "learned_behavior_library_state_v0_2"
LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA = "learned_behavior_library_entry_v0_2"
LEARNED_BEHAVIOR_LIBRARY_CONTRACT = (
    "explicit_promoted_learned_capability_manifest_index_multi_revision_no_directory_crawl_"
    "relative_locator_integrity_projection_no_runtime_no_input_no_auto_promotion_v0_2"
)
LEGACY_LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA = "learned_behavior_library_state_v0_1"
LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA = "learned_behavior_library_entry_v0_1"
LEGACY_LEARNED_BEHAVIOR_LIBRARY_CONTRACT = (
    "explicit_phase13c_promoted_blueprint_asset_index_no_directory_crawl_relative_paths_"
    "relocatable_root_integrity_projection_no_runtime_no_input_no_auto_promotion_v0_1"
)
LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV = "AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT"
LEARNED_BEHAVIOR_LIBRARY_FILENAME = "learned_behavior_library_v1.json"
LEARNED_BEHAVIOR_ASSET_DIRNAME = "assets"


class LearnedBehaviorLibraryError(ValueError):
    pass


def read_bounded_metadata_file(path: Path, *, max_bytes: int = 1_048_576) -> Any:
    """Read one atomic metadata file without asset traversal or writer locks."""
    before = path.stat()
    if before.st_size > max_bytes:
        raise LearnedBehaviorLibraryError("METADATA_READ_BOUND")
    with path.open("rb") as stream:
        raw = stream.read(max_bytes + 1)
    after = path.stat()
    if len(raw) > max_bytes or (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise LearnedBehaviorLibraryError("METADATA_CHANGED_OR_BOUND")
    return json.loads(raw.decode("utf-8"))


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _state_hash(payload: dict[str, Any]) -> str:
    canonical = {key: value for key, value in payload.items() if key != "state_hash"}
    return "sha256:" + sha256(_canonical_payload(canonical).encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def resolve_learned_behavior_library_root() -> Path:
    explicit = _stable_text(os.environ.get(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV))
    if explicit:
        return Path(explicit).expanduser().resolve(strict=False)
    data_root = _stable_text(os.environ.get(AUTOMATION_STUDIO_DATA_ROOT_ENV))
    if data_root:
        return (Path(data_root).expanduser().resolve(strict=False) / "learned_behavior_library")
    if os.name == "nt":
        base = _stable_text(os.environ.get("LOCALAPPDATA"))
        app_root = Path(base) / "AutomationStudio" if base else Path.home() / "AppData" / "Local" / "AutomationStudio"
    else:
        xdg_state = _stable_text(os.environ.get("XDG_STATE_HOME"))
        app_root = Path(xdg_state) / "automation_studio" if xdg_state else Path.home() / ".local" / "state" / "automation_studio"
    return (app_root / "learned_behavior_library").expanduser().resolve(strict=False)


def _empty_state() -> dict[str, Any]:
    state = {
        "schema": LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
        "contract": LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
        "revision": 0,
        "entries": [],
    }
    state["state_hash"] = _state_hash(state)
    return state


def validate_learned_behavior_library_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_STATE_OBJECT_REQUIRED")
    schema = _stable_text(payload.get("schema"))
    contract = _stable_text(payload.get("contract"))
    legacy = schema == LEGACY_LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA
    if schema not in {LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA, LEGACY_LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA}:
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA_UNSUPPORTED")
    expected_contract = LEGACY_LEARNED_BEHAVIOR_LIBRARY_CONTRACT if legacy else LEARNED_BEHAVIOR_LIBRARY_CONTRACT
    if contract != expected_contract:
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_STATE_REVISION_INVALID")
    entries = payload.get("entries")
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_STATE_ENTRIES_INVALID")
    revision_ids: list[str] = []
    capability_revision_keys: list[tuple[str, str]] = []
    capability_ids: list[str] = []
    relative_paths: list[str] = []
    manifest_paths: list[str] = []
    for item in entries:
        expected_entry_schema = LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA if legacy else LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA
        if _stable_text(item.get("schema")) != expected_entry_schema:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA_UNSUPPORTED")
        revision_id = _stable_text(item.get("behavior_revision_id"))
        capability_id = _stable_text(item.get("capability_id"))
        relative_path = _stable_text(item.get("relative_path"))
        if not revision_id or not capability_id or not relative_path:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_IDENTITY_INVALID")
        rel = Path(relative_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_PATH_INVALID")
        revision_ids.append(revision_id)
        capability_ids.append(capability_id)
        relative_paths.append(rel.as_posix())
        if legacy:
            capability_revision = _stable_text(item.get("capability_revision_or_hash"))
        else:
            capability_revision = _stable_text(item.get("learned_capability_revision"))
            content_hash = _stable_text(item.get("learned_capability_content_hash"))
            legacy_asset = bool(item.get("legacy_asset", False))
            manifest_relative = _stable_text(item.get("manifest_relative_path"))
            manifest_sha = _stable_text(item.get("manifest_sha256"))
            if not capability_revision or not content_hash:
                raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_MANIFEST_IDENTITY_INVALID")
            if not legacy_asset:
                if not manifest_relative or not manifest_sha:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_MANIFEST_REFERENCE_INVALID")
                manifest_rel = Path(manifest_relative)
                if manifest_rel.is_absolute() or ".." in manifest_rel.parts:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_MANIFEST_PATH_INVALID")
                manifest_paths.append(manifest_rel.as_posix())
            closure_relative = _stable_text(item.get("dependency_closure_relative_path"))
            closure_sha = _stable_text(item.get("dependency_closure_sha256"))
            if bool(closure_relative) != bool(closure_sha):
                raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_DEPENDENCY_CLOSURE_REFERENCE_INCOMPLETE")
            if closure_relative:
                closure_rel = Path(closure_relative)
                if closure_rel.is_absolute() or ".." in closure_rel.parts:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_DEPENDENCY_CLOSURE_PATH_INVALID")
        if not capability_revision:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ENTRY_CAPABILITY_REVISION_INVALID")
        capability_revision_keys.append((capability_id, capability_revision))
    if len(revision_ids) != len(set(revision_ids)):
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DUPLICATE_REVISION")
    if legacy and len(capability_ids) != len(set(capability_ids)):
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DUPLICATE_CAPABILITY")
    if len(capability_revision_keys) != len(set(capability_revision_keys)):
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DUPLICATE_CAPABILITY_REVISION")
    if len(relative_paths) != len(set(relative_paths)):
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DUPLICATE_PATH")
    if len(manifest_paths) != len(set(manifest_paths)):
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DUPLICATE_MANIFEST_PATH")
    if _stable_text(payload.get("state_hash")) != _state_hash(payload):
        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_STATE_HASH_MISMATCH")
    return deepcopy(payload)


def _upgrade_legacy_entry(item: dict[str, Any]) -> dict[str, Any]:
    if _stable_text(item.get("schema")) != LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA:
        return deepcopy(item)
    return {
        "schema": LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
        "behavior_revision_id": _stable_text(item.get("behavior_revision_id")),
        "learning_scope_id": _stable_text(item.get("learning_scope_id")),
        "capability_id": _stable_text(item.get("capability_id")),
        "capability_revision_or_hash": _stable_text(item.get("capability_revision_or_hash")),
        "learned_capability_revision": _stable_text(item.get("capability_revision_or_hash")),
        "learned_capability_content_hash": _stable_text(item.get("promoted_asset_sha256")),
        "relative_path": _stable_text(item.get("relative_path")),
        "manifest_relative_path": "",
        "manifest_sha256": "",
        "promoted_asset_sha256": _stable_text(item.get("promoted_asset_sha256")),
        "source_blueprint_sha256": _stable_text(item.get("source_blueprint_sha256")),
        "promotion_policy_id": _stable_text(item.get("promotion_policy_id")),
        "evidence_ids": list(item.get("evidence_ids", []) or []),
        "registered_at_ms": int(item.get("registered_at_ms", 0) or 0),
        "enabled": bool(item.get("enabled", True)),
        "legacy_asset": True,
    }


@dataclass(frozen=True, slots=True)
class LearnedBehaviorLibraryLoadResult:
    ok: bool
    found: bool
    blocked: bool
    path: str
    root: str
    state: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": LEARNED_BEHAVIOR_LIBRARY_SCHEMA,
            "contract": LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
            "operation": "load",
            "ok": self.ok,
            "found": self.found,
            "blocked": self.blocked,
            "path": self.path,
            "root": self.root,
            "state": deepcopy(self.state),
            "error_code": self.error_code,
            "detail": self.detail,
            "directory_crawl": False,
            "runtime_authority": False,
            "input_authority": False,
        }


@dataclass(frozen=True, slots=True)
class LearnedBehaviorLibraryRegistrationResult:
    ok: bool
    registered: bool
    already_registered: bool
    revision: int
    entry: dict[str, Any]
    path: str
    root: str
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": LEARNED_BEHAVIOR_LIBRARY_SCHEMA,
            "contract": LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
            "operation": "register",
            "ok": self.ok,
            "registered": self.registered,
            "already_registered": self.already_registered,
            "revision": self.revision,
            "entry": deepcopy(self.entry),
            "path": self.path,
            "root": self.root,
            "directory_crawl": False,
            "auto_promotion": False,
            "runtime_authority": False,
            "input_authority": False,
            "error_code": self.error_code,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class LearnedBehaviorLibraryAdmittedAsset:
    """One already-validated external package asset ready for explicit Library membership.

    LC4 keeps package/admission authority outside the Library.  This record only
    carries exact local files plus the minimum provenance needed to project that
    approved capability into the existing explicit membership index.
    """

    behavior_revision_id: str
    learning_scope_id: str
    capability_id: str
    capability_revision_or_hash: str
    learned_capability_revision: str
    learned_capability_content_hash: str
    asset_path: str
    manifest_path: str
    promoted_asset_sha256: str
    manifest_sha256: str
    source_blueprint_sha256: str
    promotion_policy_id: str
    evidence_ids: tuple[str, ...] = ()
    package_id: str = ""
    package_version: str = ""
    package_content_hash: str = ""
    admission_record_id: str = ""


@dataclass(frozen=True, slots=True)
class LearnedBehaviorLibraryManifestAsset:
    """One exact LC1 Manifest + Blueprint pair approved for explicit Library membership.

    This generic path is intentionally independent from historical BehaviorPromotion
    metadata and from package admission.  The caller must already own the admission
    decision; the Library only validates immutable artifact identity and records
    explicit membership.  ``membership_revision_id`` is projected into the legacy
    ``behavior_revision_id`` entry field solely as a repository-compatibility alias;
    it does not claim a BehaviorLearning revision.
    """

    membership_revision_id: str
    capability_id: str
    learned_capability_revision: str
    learned_capability_content_hash: str
    asset_path: str
    manifest_path: str
    blueprint_sha256: str
    manifest_sha256: str
    source_kind: str
    source_reference: str
    evidence_ids: tuple[str, ...] = ()
    membership_policy_id: str = ""
    dependency_closure_path: str = ""
    dependency_closure_sha256: str = ""


@dataclass(frozen=True, slots=True)
class LearnedBehaviorLibraryBatchRegistrationResult:
    ok: bool
    changed: bool
    idempotent: bool
    revision: int
    entries: tuple[dict[str, Any], ...]
    path: str
    root: str
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "changed": bool(self.changed),
            "idempotent": bool(self.idempotent),
            "revision": int(self.revision),
            "entries": [deepcopy(item) for item in self.entries],
            "path": self.path,
            "root": self.root,
            "runtime_authority": False,
            "input_authority": False,
            "package_admission_authority": False,
            "error_code": self.error_code,
            "detail": self.detail,
        }


class LearnedBehaviorLibraryRepository:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.path = self.root / LEARNED_BEHAVIOR_LIBRARY_FILENAME
        self.assets_dir = self.root / LEARNED_BEHAVIOR_ASSET_DIRNAME
        self._lock_path = self.root / f".{LEARNED_BEHAVIOR_LIBRARY_FILENAME}.lock"
        self._lock = threading.RLock()
        self._validated_bytes: bytes | None = None

    def destination_for_revision(self, behavior_revision_id: str) -> Path:
        revision_id = _stable_text(behavior_revision_id)
        if not revision_id:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_REVISION_ID_EMPTY")
        token = sha256(revision_id.encode("utf-8")).hexdigest()[:24]
        return self.assets_dir / f"learned_behavior_{token}.blueprint_v2.json"

    def destination_for_capability_revision(self, capability_id: str, learned_capability_revision: str) -> Path:
        capability = _stable_text(capability_id)
        revision = _stable_text(learned_capability_revision)
        if not capability or not revision:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_CAPABILITY_REVISION_IDENTITY_EMPTY")
        token = sha256(f"{capability}\0{revision}".encode("utf-8")).hexdigest()[:24]
        return self.assets_dir / f"learned_capability_{token}" / "capability.blueprint_v2.json"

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

    def _load_unlocked(self) -> LearnedBehaviorLibraryLoadResult:
        if not self.path.exists():
            return LearnedBehaviorLibraryLoadResult(True, False, False, str(self.path), str(self.root), _empty_state())
        try:
            # Every read still checks the exact locked file and owns its decoded
            # tree. Only identical bytes can reuse the previous integrity check.
            raw = self.path.read_bytes()
            state = json.loads(raw.decode("utf-8"))
            if raw != self._validated_bytes:
                validate_learned_behavior_library_state(state)
                self._validated_bytes = raw
            return LearnedBehaviorLibraryLoadResult(True, True, False, str(self.path), str(self.root), state)
        except Exception as exc:
            code = str(exc).split(":", 1)[0]
            return LearnedBehaviorLibraryLoadResult(False, True, True, str(self.path), str(self.root), {}, code, str(exc))

    def load(self) -> LearnedBehaviorLibraryLoadResult:
        with self._lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def peek_metadata(self, *, max_bytes: int = 1_048_576) -> dict[str, Any]:
        """Bounded atomic-file read; no lock-file write, asset validation or repair."""
        if not self._lock.acquire(blocking=False):
            raise LearnedBehaviorLibraryError("LIBRARY_METADATA_BUSY")
        try:
            if not self.path.exists():
                return _empty_state()
            return validate_learned_behavior_library_state(read_bounded_metadata_file(self.path, max_bytes=max_bytes))
        finally:
            self._lock.release()

    def _atomic_write(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n", prefix=f".{self.path.name}.", suffix=".tmp", dir=self.root, delete=False
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(text)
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

    def _entry_from_result(self, result: BehaviorPromotionResult) -> dict[str, Any]:
        asset = Path(result.promoted_asset_path).expanduser().resolve(strict=False)
        manifest_path = Path(result.learned_capability_manifest_path).expanduser().resolve(strict=False)
        try:
            relative = asset.relative_to(self.root).as_posix()
            manifest_relative = manifest_path.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ASSET_OUTSIDE_ROOT") from exc
        if not asset.is_file():
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ASSET_MISSING")
        if not manifest_path.is_file():
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_MISSING")
        actual_sha = _file_sha256(asset)
        if actual_sha != _stable_text(result.promoted_asset_sha256):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ASSET_HASH_MISMATCH")
        actual_manifest_sha = _file_sha256(manifest_path)
        if actual_manifest_sha != _stable_text(result.learned_capability_manifest_sha256):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_HASH_MISMATCH")
        manifest = load_learned_capability_manifest(manifest_path)
        if manifest.capability_id != result.capability_id:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_CAPABILITY_MISMATCH")
        if manifest.revision != result.learned_capability_revision or manifest.content_hash != result.learned_capability_content_hash:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_REVISION_MISMATCH")
        try:
            project = validate_manifest_blueprint_integrity(manifest, asset, load_project=True)
        except LearnedCapabilityManifestError as exc:
            raise LearnedBehaviorLibraryError(str(exc)) from exc
        assert project is not None
        meta = dict(project.meta.get("behavior_promotion", {}) or {})
        if _stable_text(meta.get("schema")) != BEHAVIOR_PROMOTION_METADATA_SCHEMA:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_PROMOTION_METADATA_MISSING")
        if _stable_text(meta.get("contract")) != BEHAVIOR_PROMOTION_CONTRACT:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_PROMOTION_CONTRACT_MISMATCH")
        if _stable_text(meta.get("behavior_revision_id")) != result.behavior_revision_id:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_PROMOTION_REVISION_MISMATCH")
        # LC3: persist exact immutable bytes into the generic content-addressed
        # object store.  Existing Library paths remain membership/locator truth;
        # the SHA fields below are already the stable CAS keys, so no second
        # semantic identity is introduced.
        object_store = LearnedKnowledgeObjectStore(self.root)
        try:
            object_store.put_file(
                asset,
                expected_hash=result.promoted_asset_sha256,
                object_kind="learned_blueprint",
            )
            object_store.put_file(
                manifest_path,
                expected_hash=result.learned_capability_manifest_sha256,
                object_kind="learned_capability_manifest",
            )
        except LearnedKnowledgeObjectStoreError as exc:
            raise LearnedBehaviorLibraryError(str(exc)) from exc
        return {
            "schema": LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
            "behavior_revision_id": result.behavior_revision_id,
            "learning_scope_id": result.learning_scope_id,
            "capability_id": result.capability_id,
            "capability_revision_or_hash": result.capability_revision_or_hash,
            "learned_capability_revision": result.learned_capability_revision,
            "learned_capability_content_hash": result.learned_capability_content_hash,
            "relative_path": relative,
            "manifest_relative_path": manifest_relative,
            "manifest_sha256": result.learned_capability_manifest_sha256,
            "promoted_asset_sha256": result.promoted_asset_sha256,
            "source_blueprint_sha256": result.source_blueprint_sha256,
            "promotion_policy_id": result.policy_id,
            "evidence_ids": list(result.evidence_ids),
            "registered_at_ms": int(time.time() * 1000),
            "enabled": True,
            "legacy_asset": False,
        }


    def register_promotion(self, result: BehaviorPromotionResult) -> LearnedBehaviorLibraryRegistrationResult:
        entry = self._entry_from_result(result)
        with self._lock:
            with self._exclusive_file_lock():
                loaded = self._load_unlocked()
                if not loaded.ok:
                    return LearnedBehaviorLibraryRegistrationResult(
                        False, False, False, 0, entry, str(self.path), str(self.root), loaded.error_code, loaded.detail
                    )
                state = deepcopy(loaded.state or _empty_state())
                entries = [_upgrade_legacy_entry(dict(item)) for item in list(state.get("entries", []) or [])]
                existing_index = next(
                    (index for index, item in enumerate(entries) if _stable_text(item.get("behavior_revision_id")) == result.behavior_revision_id),
                    None,
                )
                if existing_index is not None:
                    existing = entries[existing_index]
                    same = all(
                        _stable_text(existing.get(key)) == _stable_text(entry.get(key))
                        for key in (
                            "capability_id", "capability_revision_or_hash", "learned_capability_revision",
                            "learned_capability_content_hash", "relative_path", "manifest_relative_path",
                            "promoted_asset_sha256", "manifest_sha256",
                        )
                    )
                    if same:
                        return LearnedBehaviorLibraryRegistrationResult(
                            True, False, True, int(state.get("revision", 0) or 0), deepcopy(existing), str(self.path), str(self.root)
                        )
                    entries[existing_index] = entry
                else:
                    duplicate_revision = next(
                        (item for item in entries
                         if _stable_text(item.get("capability_id")) == result.capability_id
                         and _stable_text(item.get("learned_capability_revision")) == result.learned_capability_revision),
                        None,
                    )
                    if duplicate_revision is not None:
                        if _stable_text(duplicate_revision.get("learned_capability_content_hash")) == result.learned_capability_content_hash:
                            return LearnedBehaviorLibraryRegistrationResult(
                                True, False, True, int(state.get("revision", 0) or 0), deepcopy(duplicate_revision), str(self.path), str(self.root)
                            )
                        raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_CAPABILITY_REVISION_CONTENT_CONFLICT")
                    entries.append(entry)
                state = {
                    "schema": LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
                    "contract": LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
                    "revision": int(state.get("revision", 0) or 0) + 1,
                    "entries": entries,
                }
                state["state_hash"] = _state_hash(state)
                self._atomic_write(state)
                return LearnedBehaviorLibraryRegistrationResult(
                    True, True, False, int(state["revision"]), deepcopy(entry), str(self.path), str(self.root)
                )

    def _entry_from_admitted_asset(self, item: LearnedBehaviorLibraryAdmittedAsset) -> dict[str, Any]:
        asset = Path(item.asset_path).expanduser().resolve(strict=False)
        manifest_path = Path(item.manifest_path).expanduser().resolve(strict=False)
        try:
            relative = asset.relative_to(self.root).as_posix()
            manifest_relative = manifest_path.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_ASSET_OUTSIDE_ROOT") from exc
        if not asset.is_file() or not manifest_path.is_file():
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_ASSET_MISSING")
        if _file_sha256(asset) != _stable_text(item.promoted_asset_sha256):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_ASSET_HASH_MISMATCH")
        if _file_sha256(manifest_path) != _stable_text(item.manifest_sha256):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_MANIFEST_HASH_MISMATCH")
        manifest = load_learned_capability_manifest(manifest_path)
        if manifest.capability_id != _stable_text(item.capability_id):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_CAPABILITY_MISMATCH")
        if manifest.revision != _stable_text(item.learned_capability_revision):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_REVISION_MISMATCH")
        if manifest.content_hash != _stable_text(item.learned_capability_content_hash):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_CONTENT_HASH_MISMATCH")
        try:
            project = validate_manifest_blueprint_integrity(manifest, asset, load_project=True)
        except LearnedCapabilityManifestError as exc:
            raise LearnedBehaviorLibraryError(str(exc)) from exc
        assert project is not None
        meta = dict(project.meta.get("behavior_promotion", {}) or {})
        if _stable_text(meta.get("schema")) != BEHAVIOR_PROMOTION_METADATA_SCHEMA:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_PROMOTION_METADATA_MISSING")
        if _stable_text(meta.get("contract")) != BEHAVIOR_PROMOTION_CONTRACT:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_PROMOTION_CONTRACT_MISMATCH")
        if _stable_text(meta.get("behavior_revision_id")) != _stable_text(item.behavior_revision_id):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_BEHAVIOR_REVISION_MISMATCH")
        object_store = LearnedKnowledgeObjectStore(self.root)
        try:
            object_store.put_file(asset, expected_hash=item.promoted_asset_sha256, object_kind="learned_blueprint")
            object_store.put_file(manifest_path, expected_hash=item.manifest_sha256, object_kind="learned_capability_manifest")
        except LearnedKnowledgeObjectStoreError as exc:
            raise LearnedBehaviorLibraryError(str(exc)) from exc
        return {
            "schema": LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
            "behavior_revision_id": _stable_text(item.behavior_revision_id),
            "learning_scope_id": _stable_text(item.learning_scope_id),
            "capability_id": _stable_text(item.capability_id),
            "capability_revision_or_hash": _stable_text(item.capability_revision_or_hash),
            "learned_capability_revision": _stable_text(item.learned_capability_revision),
            "learned_capability_content_hash": _stable_text(item.learned_capability_content_hash),
            "relative_path": relative,
            "manifest_relative_path": manifest_relative,
            "manifest_sha256": _stable_text(item.manifest_sha256),
            "promoted_asset_sha256": _stable_text(item.promoted_asset_sha256),
            "source_blueprint_sha256": _stable_text(item.source_blueprint_sha256),
            "promotion_policy_id": _stable_text(item.promotion_policy_id),
            "evidence_ids": list(item.evidence_ids),
            "registered_at_ms": int(time.time() * 1000),
            "enabled": True,
            "legacy_asset": False,
            "origin_kind": "package_admission",
            "package_id": _stable_text(item.package_id),
            "package_version": _stable_text(item.package_version),
            "package_content_hash": _stable_text(item.package_content_hash),
            "admission_record_id": _stable_text(item.admission_record_id),
        }

    def register_admitted_assets(
        self,
        items: tuple[LearnedBehaviorLibraryAdmittedAsset, ...] | list[LearnedBehaviorLibraryAdmittedAsset],
    ) -> LearnedBehaviorLibraryBatchRegistrationResult:
        prepared = tuple(self._entry_from_admitted_asset(item) for item in items)
        if not prepared:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_ITEMS_EMPTY")
        with self._lock:
            with self._exclusive_file_lock():
                loaded = self._load_unlocked()
                if not loaded.ok:
                    return LearnedBehaviorLibraryBatchRegistrationResult(
                        False, False, False, 0, prepared, str(self.path), str(self.root), loaded.error_code, loaded.detail
                    )
                state = deepcopy(loaded.state or _empty_state())
                entries = [_upgrade_legacy_entry(dict(raw)) for raw in list(state.get("entries", []) or [])]
                changed = False
                projected: list[dict[str, Any]] = []
                for entry in prepared:
                    behavior_id = _stable_text(entry.get("behavior_revision_id"))
                    cap_key = (
                        _stable_text(entry.get("capability_id")),
                        _stable_text(entry.get("learned_capability_revision")),
                    )
                    by_behavior = next((raw for raw in entries if _stable_text(raw.get("behavior_revision_id")) == behavior_id), None)
                    by_cap_revision = next(
                        (raw for raw in entries if (
                            _stable_text(raw.get("capability_id")),
                            _stable_text(raw.get("learned_capability_revision")),
                        ) == cap_key),
                        None,
                    )
                    existing = by_behavior or by_cap_revision
                    if existing is not None:
                        same = all(
                            _stable_text(existing.get(key)) == _stable_text(entry.get(key))
                            for key in (
                                "capability_id", "learned_capability_revision", "learned_capability_content_hash",
                                "relative_path", "manifest_relative_path", "promoted_asset_sha256", "manifest_sha256",
                            )
                        )
                        if not same:
                            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_ADMITTED_IDENTITY_CONFLICT")
                        projected.append(deepcopy(existing))
                        continue
                    entries.append(deepcopy(entry))
                    projected.append(deepcopy(entry))
                    changed = True
                if changed:
                    new_state = {
                        "schema": LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
                        "contract": LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
                        "revision": int(state.get("revision", 0) or 0) + 1,
                        "entries": entries,
                    }
                    new_state["state_hash"] = _state_hash(new_state)
                    validate_learned_behavior_library_state(new_state)
                    self._atomic_write(new_state)
                    revision = int(new_state["revision"])
                else:
                    revision = int(state.get("revision", 0) or 0)
                return LearnedBehaviorLibraryBatchRegistrationResult(
                    True, changed, not changed, revision, tuple(projected), str(self.path), str(self.root)
                )


    def _entry_from_manifest_asset(self, item: LearnedBehaviorLibraryManifestAsset) -> dict[str, Any]:
        asset = Path(item.asset_path).expanduser().resolve(strict=False)
        manifest_path = Path(item.manifest_path).expanduser().resolve(strict=False)
        try:
            relative = asset.relative_to(self.root).as_posix()
            manifest_relative = manifest_path.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_OUTSIDE_ROOT") from exc
        membership_revision_id = _stable_text(item.membership_revision_id)
        source_kind = _stable_text(item.source_kind)
        source_reference = _stable_text(item.source_reference)
        if not membership_revision_id or not source_kind or not source_reference:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_SOURCE_IDENTITY_INVALID")
        if not asset.is_file() or not manifest_path.is_file():
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_MISSING")
        actual_blueprint_sha = _file_sha256(asset)
        actual_manifest_sha = _file_sha256(manifest_path)
        if actual_blueprint_sha != _stable_text(item.blueprint_sha256):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_BLUEPRINT_HASH_MISMATCH")
        if actual_manifest_sha != _stable_text(item.manifest_sha256):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_MANIFEST_HASH_MISMATCH")
        closure_relative = ""
        closure_sha = ""
        if _stable_text(item.dependency_closure_path) or _stable_text(item.dependency_closure_sha256):
            closure_path = Path(item.dependency_closure_path).expanduser().resolve(strict=False)
            try:
                closure_relative = closure_path.relative_to(self.root).as_posix()
            except ValueError as exc:
                raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DEPENDENCY_CLOSURE_OUTSIDE_ROOT") from exc
            if not closure_path.is_file():
                raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DEPENDENCY_CLOSURE_MISSING")
            closure_sha = _file_sha256(closure_path)
            if closure_sha != _stable_text(item.dependency_closure_sha256):
                raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DEPENDENCY_CLOSURE_HASH_MISMATCH")
            try:
                closure = load_dependency_closure_manifest(closure_path)
                verify_materialized_dependency_closure(asset, closure)
            except LearnedCapabilityDependencyClosureError as exc:
                raise LearnedBehaviorLibraryError(f"LEARNED_BEHAVIOR_LIBRARY_DEPENDENCY_CLOSURE_INVALID:{exc.code}") from exc
        manifest = load_learned_capability_manifest(manifest_path)
        if manifest.capability_id != _stable_text(item.capability_id):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_CAPABILITY_MISMATCH")
        if manifest.revision != _stable_text(item.learned_capability_revision):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_REVISION_MISMATCH")
        if manifest.content_hash != _stable_text(item.learned_capability_content_hash):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_CONTENT_HASH_MISMATCH")
        try:
            validate_manifest_blueprint_integrity(manifest, asset, load_project=True)
        except LearnedCapabilityManifestError as exc:
            raise LearnedBehaviorLibraryError(str(exc)) from exc
        object_store = LearnedKnowledgeObjectStore(self.root)
        try:
            object_store.put_file(asset, expected_hash=actual_blueprint_sha, object_kind="learned_blueprint")
            object_store.put_file(manifest_path, expected_hash=actual_manifest_sha, object_kind="learned_capability_manifest")
            if closure_relative:
                object_store.put_file(
                    self.root / closure_relative,
                    expected_hash=closure_sha,
                    object_kind="learned_capability_dependency_closure",
                )
        except LearnedKnowledgeObjectStoreError as exc:
            raise LearnedBehaviorLibraryError(str(exc)) from exc
        return {
            "schema": LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
            # Compatibility alias retained for the current v0_2 state schema.
            "behavior_revision_id": membership_revision_id,
            "membership_revision_id": membership_revision_id,
            "learning_scope_id": "",
            "capability_id": manifest.capability_id,
            "capability_revision_or_hash": manifest.executable_blueprint_ref.capability_export_revision,
            "learned_capability_revision": manifest.revision,
            "learned_capability_content_hash": manifest.content_hash,
            "relative_path": relative,
            "manifest_relative_path": manifest_relative,
            "manifest_sha256": actual_manifest_sha,
            "dependency_closure_relative_path": closure_relative,
            "dependency_closure_sha256": closure_sha,
            "promoted_asset_sha256": actual_blueprint_sha,
            "source_blueprint_sha256": manifest.executable_blueprint_ref.blueprint_sha256,
            "promotion_policy_id": "",
            "membership_policy_id": _stable_text(item.membership_policy_id),
            "evidence_ids": list(item.evidence_ids),
            "registered_at_ms": int(time.time() * 1000),
            "enabled": True,
            "legacy_asset": False,
            "origin_kind": source_kind,
            "source_reference": source_reference,
        }

    def register_manifest_assets(
        self,
        items: tuple[LearnedBehaviorLibraryManifestAsset, ...] | list[LearnedBehaviorLibraryManifestAsset],
    ) -> LearnedBehaviorLibraryBatchRegistrationResult:
        """Register already-approved exact LC1 assets without inventing promotion truth."""
        prepared = tuple(self._entry_from_manifest_asset(item) for item in items)
        if not prepared:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_ITEMS_EMPTY")
        with self._lock:
            with self._exclusive_file_lock():
                loaded = self._load_unlocked()
                if not loaded.ok:
                    return LearnedBehaviorLibraryBatchRegistrationResult(
                        False, False, False, 0, prepared, str(self.path), str(self.root), loaded.error_code, loaded.detail
                    )
                state = deepcopy(loaded.state or _empty_state())
                entries = [_upgrade_legacy_entry(dict(raw)) for raw in list(state.get("entries", []) or [])]
                changed = False
                projected: list[dict[str, Any]] = []
                for entry in prepared:
                    membership_id = _stable_text(entry.get("membership_revision_id")) or _stable_text(entry.get("behavior_revision_id"))
                    cap_key = (
                        _stable_text(entry.get("capability_id")),
                        _stable_text(entry.get("learned_capability_revision")),
                    )
                    by_membership = next(
                        (raw for raw in entries if (
                            _stable_text(raw.get("membership_revision_id")) or _stable_text(raw.get("behavior_revision_id"))
                        ) == membership_id),
                        None,
                    )
                    by_cap_revision = next(
                        (raw for raw in entries if (
                            _stable_text(raw.get("capability_id")),
                            _stable_text(raw.get("learned_capability_revision")),
                        ) == cap_key),
                        None,
                    )
                    existing = by_membership or by_cap_revision
                    if existing is not None:
                        same = all(
                            _stable_text(existing.get(key)) == _stable_text(entry.get(key))
                            for key in (
                                "capability_id", "learned_capability_revision", "learned_capability_content_hash",
                                "relative_path", "manifest_relative_path", "promoted_asset_sha256", "manifest_sha256",
                                "dependency_closure_relative_path", "dependency_closure_sha256",
                            )
                        )
                        if not same:
                            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_ASSET_IDENTITY_CONFLICT")
                        if not bool(existing.get("enabled", True)):
                            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MEMBERSHIP_REVOKED")
                        projected.append(deepcopy(existing))
                        continue
                    entries.append(deepcopy(entry))
                    projected.append(deepcopy(entry))
                    changed = True
                if changed:
                    new_state = {
                        "schema": LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
                        "contract": LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
                        "revision": int(state.get("revision", 0) or 0) + 1,
                        "entries": entries,
                    }
                    new_state["state_hash"] = _state_hash(new_state)
                    validate_learned_behavior_library_state(new_state)
                    self._atomic_write(new_state)
                    revision = int(new_state["revision"])
                else:
                    revision = int(state.get("revision", 0) or 0)
                return LearnedBehaviorLibraryBatchRegistrationResult(
                    True, changed, not changed, revision, tuple(projected), str(self.path), str(self.root)
                )


    def revoke_membership(
        self, *, capability_id: str, learned_capability_revision: str,
        expected_content_hash: str, expected_library_revision: int,
        human_confirmed: bool, reason: str = "",
    ) -> dict[str, Any]:
        """Disable exact membership, preserving all executable/evidence assets."""
        if human_confirmed is not True:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_REVOKE_CONFIRMATION_REQUIRED")
        if (
            isinstance(expected_library_revision, bool)
            or not isinstance(expected_library_revision, int)
            or expected_library_revision < 0
        ):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_REVOKE_REVISION_INVALID")
        if not all(isinstance(value, str) and value.strip() for value in (
            capability_id, learned_capability_revision, expected_content_hash,
        )):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_REVOKE_IDENTITY_REQUIRED")
        if not isinstance(reason, str) or len(reason) > 2048:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_REVOKE_REASON_INVALID")
        with self._lock:
            with self._exclusive_file_lock():
                loaded = self._load_unlocked()
                if not loaded.ok:
                    raise LearnedBehaviorLibraryError(loaded.error_code or "LEARNED_BEHAVIOR_LIBRARY_BLOCKED")
                state = deepcopy(loaded.state or _empty_state())
                if state["revision"] != expected_library_revision:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_REVOKE_STALE_REVIEW")
                entries = [_upgrade_legacy_entry(dict(raw)) for raw in state["entries"]]
                entry = next((item for item in entries if (
                    item["capability_id"] == capability_id
                    and item["learned_capability_revision"] == learned_capability_revision
                )), None)
                if entry is None:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_REVOKE_MEMBERSHIP_NOT_FOUND")
                if entry["learned_capability_content_hash"] != expected_content_hash:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_REVOKE_CONTENT_MISMATCH")
                changed = bool(entry.get("enabled", True))
                if changed:
                    entry["enabled"] = False
                    entry["revocation"] = {
                        "capability_id": capability_id,
                        "learned_capability_revision": learned_capability_revision,
                        "content_hash": expected_content_hash,
                        "previous_library_revision": expected_library_revision,
                        "library_revision": expected_library_revision + 1,
                        "human_confirmed": True,
                        "reason": reason,
                        "revoked_at_ms": int(time.time() * 1000),
                    }
                    state.update(
                        schema=LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
                        contract=LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
                        revision=expected_library_revision + 1, entries=entries,
                    )
                    state["state_hash"] = _state_hash(state)
                    validate_learned_behavior_library_state(state)
                    self._atomic_write(state)
                return {
                    "schema": "learned_behavior_library_revocation_result_v0_1",
                    "ok": True, "changed": changed, "idempotent": not changed,
                    "library_revision": state["revision"], "entry": deepcopy(entry),
                    "assets_deleted": False, "execution_authority": False,
                    "inflight_actions_cancelled": False, "automatic_readmission": False,
                }

    def update_presentation(
        self, *, capability_id: str, learned_capability_revision: str,
        expected_content_hash: str, expected_library_revision: int,
        display_name: str, description: str = "", human_confirmed: bool,
    ) -> dict[str, Any]:
        """Update non-executable presentation fields (display_name / description) on an exact membership."""
        if human_confirmed is not True:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_UPDATE_CONFIRMATION_REQUIRED")
        if (
            isinstance(expected_library_revision, bool)
            or not isinstance(expected_library_revision, int)
            or expected_library_revision < 0
        ):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_UPDATE_REVISION_INVALID")
        if not all(isinstance(value, str) and value.strip() for value in (
            capability_id, learned_capability_revision, expected_content_hash,
        )):
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_UPDATE_IDENTITY_REQUIRED")
        clean_name = _stable_text(display_name) if isinstance(display_name, str) else ""
        if not clean_name or len(clean_name) > 160:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DISPLAY_NAME_INVALID")
        if not isinstance(description, str) or len(description.strip()) > 1000:
            raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_DESCRIPTION_INVALID")
        clean_description = description.strip()
        with self._lock:
            with self._exclusive_file_lock():
                loaded = self._load_unlocked()
                if not loaded.ok:
                    raise LearnedBehaviorLibraryError(loaded.error_code or "LEARNED_BEHAVIOR_LIBRARY_BLOCKED")
                state = deepcopy(loaded.state or _empty_state())
                if state["revision"] != expected_library_revision:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_UPDATE_STALE_REVIEW")
                entries = [_upgrade_legacy_entry(dict(raw)) for raw in state["entries"]]
                entry = next((item for item in entries if (
                    item["capability_id"] == capability_id
                    and item["learned_capability_revision"] == learned_capability_revision
                )), None)
                if entry is None:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_UPDATE_MEMBERSHIP_NOT_FOUND")
                if entry["learned_capability_content_hash"] != expected_content_hash:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_UPDATE_CONTENT_MISMATCH")
                manifest_relative = _stable_text(entry.get("manifest_relative_path"))
                if bool(entry.get("legacy_asset", False)) or not manifest_relative:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_REQUIRED")
                manifest_path = (self.root / manifest_relative).resolve(strict=False)
                try:
                    manifest_path.relative_to(self.root)
                except ValueError as exc:
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_OUTSIDE_ROOT") from exc
                if not manifest_path.is_file():
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_MISSING")
                if _file_sha256(manifest_path) != _stable_text(entry.get("manifest_sha256")):
                    raise LearnedBehaviorLibraryError("LEARNED_BEHAVIOR_LIBRARY_MANIFEST_HASH_MISMATCH")
                manifest = load_learned_capability_manifest(manifest_path)
                changed = (manifest.display_name != clean_name or manifest.description != clean_description)
                if changed:
                    updated = replace(manifest, display_name=clean_name, description=clean_description)
                    save_learned_capability_manifest(updated, manifest_path, overwrite=True)
                    new_manifest_sha = _file_sha256(manifest_path)
                    try:
                        LearnedKnowledgeObjectStore(self.root).put_file(
                            manifest_path,
                            expected_hash=new_manifest_sha,
                            object_kind="learned_capability_manifest",
                        )
                    except LearnedKnowledgeObjectStoreError as exc:
                        raise LearnedBehaviorLibraryError(str(exc)) from exc
                    entry["manifest_sha256"] = new_manifest_sha
                    state.update(
                        schema=LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
                        contract=LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
                        revision=expected_library_revision + 1, entries=entries,
                    )
                    state["state_hash"] = _state_hash(state)
                    validate_learned_behavior_library_state(state)
                    self._atomic_write(state)
                return {
                    "schema": "learned_behavior_library_presentation_update_result_v0_1",
                    "ok": True, "changed": changed, "idempotent": not changed,
                    "library_revision": state["revision"], "entry": deepcopy(entry),
                    "display_name": clean_name, "description": clean_description,
                    "content_hash_unchanged": True, "execution_authority": False,
                }

    def snapshot(self, *, validate_assets: bool = True) -> dict[str, Any]:
        loaded = self.load()
        payload = loaded.to_dict()
        entries = list((loaded.state or {}).get("entries", []) or []) if loaded.ok else []
        projected: list[dict[str, Any]] = []
        usable = 0
        stale = 0
        for raw in entries:
            item = deepcopy(raw)
            asset = (self.root / _stable_text(item.get("relative_path"))).resolve(strict=False)
            manifest_relative = _stable_text(item.get("manifest_relative_path"))
            manifest_path = (self.root / manifest_relative).resolve(strict=False) if manifest_relative else None
            item["asset_path"] = asset.as_posix()
            item["manifest_path"] = manifest_path.as_posix() if manifest_path is not None else ""
            integrity = None
            manifest = None
            reason = "not_checked"
            legacy_asset = bool(item.get("legacy_asset", False)) or _stable_text(item.get("schema")) == LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA
            if validate_assets:
                if not asset.is_file():
                    integrity = False
                    reason = "asset_missing"
                else:
                    try:
                        asset_ok = _file_sha256(asset) == _stable_text(item.get("promoted_asset_sha256"))
                        if legacy_asset:
                            integrity = asset_ok
                            reason = "legacy_exact_hash" if integrity else "asset_hash_mismatch"
                        elif manifest_path is None or not manifest_path.is_file():
                            integrity = False
                            reason = "manifest_missing"
                        else:
                            manifest_sha_ok = _file_sha256(manifest_path) == _stable_text(item.get("manifest_sha256"))
                            manifest = load_learned_capability_manifest(manifest_path) if manifest_sha_ok else None
                            manifest_identity_ok = bool(
                                manifest is not None
                                and manifest.capability_id == _stable_text(item.get("capability_id"))
                                and manifest.revision == _stable_text(item.get("learned_capability_revision"))
                                and manifest.content_hash == _stable_text(item.get("learned_capability_content_hash"))
                            )
                            blueprint_ok = False
                            dependency_closure_ok = True
                            closure_relative = _stable_text(item.get("dependency_closure_relative_path"))
                            closure_expected_sha = _stable_text(item.get("dependency_closure_sha256"))
                            if asset_ok and manifest_identity_ok and manifest is not None:
                                validate_manifest_blueprint_integrity(manifest, asset, load_project=False)
                                blueprint_ok = True
                            if closure_relative or closure_expected_sha:
                                dependency_closure_ok = False
                                closure_path = (self.root / closure_relative).resolve(strict=False) if closure_relative else None
                                if (
                                    closure_path is not None
                                    and closure_path.is_file()
                                    and _file_sha256(closure_path) == closure_expected_sha
                                ):
                                    closure = load_dependency_closure_manifest(closure_path)
                                    verify_materialized_dependency_closure(asset, closure)
                                    dependency_closure_ok = True
                            integrity = bool(
                                asset_ok
                                and manifest_sha_ok
                                and manifest_identity_ok
                                and blueprint_ok
                                and dependency_closure_ok
                            )
                            reason = (
                                "manifest_asset_and_dependency_closure_exact_hash"
                                if integrity and (closure_relative or closure_expected_sha)
                                else "manifest_and_asset_exact_hash"
                                if integrity
                                else "manifest_asset_or_dependency_integrity_mismatch"
                            )
                    except (OSError, LearnedCapabilityManifestError, LearnedCapabilityDependencyClosureError):
                        integrity = False
                        reason = "asset_or_manifest_unreadable"
            item["integrity_checked"] = bool(validate_assets)
            item["integrity_ok"] = integrity
            item["integrity_reason"] = reason
            if manifest is not None:
                item["display_name"] = manifest.display_name
                item["description"] = manifest.description
                item["effect_signature"] = deepcopy(manifest.effect_signature)
            item["availability"] = (
                "REVOKED" if not bool(item.get("enabled", True))
                else "AVAILABLE" if integrity is True
                else "UNAVAILABLE" if validate_assets else "NOT_CHECKED"
            )
            object_store = LearnedKnowledgeObjectStore(self.root)
            item["cas_blueprint_present"] = object_store.contains(_stable_text(item.get("promoted_asset_sha256")), verify=validate_assets) if _stable_text(item.get("promoted_asset_sha256")) else False
            item["cas_manifest_present"] = (
                object_store.contains(_stable_text(item.get("manifest_sha256")), verify=validate_assets)
                if _stable_text(item.get("manifest_sha256")) else False
            )
            item["cas_dependency_closure_present"] = (
                object_store.contains(_stable_text(item.get("dependency_closure_sha256")), verify=validate_assets)
                if _stable_text(item.get("dependency_closure_sha256")) else False
            )
            item["discoverable"] = bool(item.get("enabled", True)) and asset.is_file() and (legacy_asset or (manifest_path is not None and manifest_path.is_file()))
            if bool(item.get("enabled", True)) and (integrity is True or not validate_assets):
                usable += 1
            elif validate_assets:
                stale += 1
            projected.append(item)
        payload.update(
            {
                "entry_count": len(projected),
                "library_revision": int((loaded.state or {}).get("revision", 0)),
                "usable_entry_count": usable,
                "stale_entry_count": stale,
                "entries": projected,
                "asset_root": self.assets_dir.as_posix(),
                "object_store": LearnedKnowledgeObjectStore(self.root).snapshot(),
                "directory_crawl": False,
                "auto_promotion": False,
                "runtime_authority": False,
                "input_authority": False,
                "package_admission_authority": False,
                "admitted_package_membership_supported": True,
                "direct_lc1_manifest_membership_supported": True,
            }
        )
        return payload

    def discoverable_asset_paths(self) -> tuple[Path, ...]:
        loaded = self.load()
        if not loaded.ok:
            raise LearnedBehaviorLibraryError(loaded.error_code or "LEARNED_BEHAVIOR_LIBRARY_BLOCKED")
        paths: list[Path] = []
        for item in list((loaded.state or {}).get("entries", []) or []):
            if not bool(item.get("enabled", True)):
                continue
            path = (self.root / _stable_text(item.get("relative_path"))).resolve(strict=False)
            legacy_asset = bool(item.get("legacy_asset", False)) or _stable_text(item.get("schema")) == LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA
            manifest_relative = _stable_text(item.get("manifest_relative_path"))
            manifest_path = (self.root / manifest_relative).resolve(strict=False) if manifest_relative else None
            if path.is_file() and (legacy_asset or (manifest_path is not None and manifest_path.is_file())):
                paths.append(path)
        return tuple(paths)


def create_default_learned_behavior_library_repository() -> LearnedBehaviorLibraryRepository:
    return LearnedBehaviorLibraryRepository(resolve_learned_behavior_library_root())


__all__ = [
    "LEARNED_BEHAVIOR_LIBRARY_SCHEMA",
    "LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA",
    "LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA",
    "LEARNED_BEHAVIOR_LIBRARY_CONTRACT",
    "LEGACY_LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA",
    "LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA",
    "LEGACY_LEARNED_BEHAVIOR_LIBRARY_CONTRACT",
    "LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV",
    "LEARNED_BEHAVIOR_LIBRARY_FILENAME",
    "LEARNED_BEHAVIOR_ASSET_DIRNAME",
    "LearnedBehaviorLibraryError",
    "LearnedBehaviorLibraryLoadResult",
    "LearnedBehaviorLibraryRegistrationResult",
    "LearnedBehaviorLibraryAdmittedAsset",
    "LearnedBehaviorLibraryManifestAsset",
    "LearnedBehaviorLibraryBatchRegistrationResult",
    "LearnedBehaviorLibraryRepository",
    "resolve_learned_behavior_library_root",
    "validate_learned_behavior_library_state",
    "create_default_learned_behavior_library_repository",
]
