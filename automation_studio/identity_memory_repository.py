from __future__ import annotations

"""Shared mechanical persistence for Persona/Self/User memory authorities.

PM1 deliberately shares only storage mechanics: relocatable roots, exact schema/
contract validation, state hashes, atomic replace, cross-process locking, CAS, and
immutable snapshots.  Every authority module owns a distinct schema, file, lock,
validator, and writer API; this module is not a shared fact store.

This module has no RuntimePlan, Runner, Controller, InputOwnership, Strategy Memory,
Learned Capability, MCP, or Qt authority.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from types import MappingProxyType
import tempfile
import threading
from typing import Any, Callable, Iterator, Mapping


IDENTITY_MEMORY_ROOT_ENV = "AUTOMATION_STUDIO_IDENTITY_MEMORY_ROOT"
AUTOMATION_STUDIO_DATA_ROOT_ENV = "AUTOMATION_STUDIO_DATA_ROOT"
IDENTITY_MEMORY_LOCATION_SCHEMA = "identity_memory_repository_location_v0_1"
IDENTITY_MEMORY_LOCATION_CONTRACT = (
    "explicit_relocatable_identity_memory_root_with_application_data_fallback_v0_1"
)
IDENTITY_MEMORY_REPOSITORY_SCHEMA = "identity_memory_repository_engine_v0_1"
IDENTITY_MEMORY_REPOSITORY_CONTRACT = (
    "authority_separated_schema_exact_atomic_fsync_cross_process_lock_cas_immutable_snapshot_v0_1"
)


class IdentityMemoryRepositoryError(ValueError):
    pass


def stable_text(value: Any) -> str:
    return str(value or "").strip()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_bytes(payload: bytes) -> str:
    return "sha256:" + sha256(payload).hexdigest()


def sha256_payload(value: Any) -> str:
    return sha256_bytes(canonical_json(value).encode("utf-8"))


def state_hash(payload: Mapping[str, Any]) -> str:
    canonical = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return sha256_payload(canonical)


def validate_json_value(value: Any, *, code: str = "IDENTITY_MEMORY_JSON_VALUE_INVALID") -> Any:
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        return json.loads(encoded)
    except Exception as exc:  # pragma: no cover - exact JSON encoder exception varies
        raise IdentityMemoryRepositoryError(f"{code}: {exc}") from exc


def deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): deep_freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(deep_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(deep_freeze(item) for item in value)
    return value


def deep_thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): deep_thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [deep_thaw(item) for item in value]
    return deepcopy(value)


def validate_identifier(value: Any, *, code: str) -> str:
    text = stable_text(value)
    if not text or len(text) > 256 or any(ord(ch) < 32 for ch in text):
        raise IdentityMemoryRepositoryError(code)
    return text


def normalize_provenance(
    value: Any,
    *,
    allowed_source_kinds: set[str] | frozenset[str],
    code_prefix: str,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise IdentityMemoryRepositoryError(f"{code_prefix}_PROVENANCE_OBJECT_REQUIRED")
    data = dict(value)
    allowed = {"source_kind", "source_id", "evidence_refs", "note"}
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise IdentityMemoryRepositoryError(f"{code_prefix}_PROVENANCE_ADDITIONAL_FIELD:{','.join(extra)}")
    source_kind = stable_text(data.get("source_kind"))
    if source_kind not in allowed_source_kinds:
        raise IdentityMemoryRepositoryError(f"{code_prefix}_PROVENANCE_SOURCE_UNSUPPORTED")
    source_id = validate_identifier(data.get("source_id"), code=f"{code_prefix}_PROVENANCE_SOURCE_ID_INVALID")
    raw_refs = data.get("evidence_refs", [])
    if not isinstance(raw_refs, (list, tuple)):
        raise IdentityMemoryRepositoryError(f"{code_prefix}_PROVENANCE_EVIDENCE_REFS_INVALID")
    refs = []
    for item in raw_refs:
        refs.append(validate_identifier(item, code=f"{code_prefix}_PROVENANCE_EVIDENCE_REF_INVALID"))
    return {
        "source_kind": source_kind,
        "source_id": source_id,
        "evidence_refs": list(dict.fromkeys(refs)),
        "note": stable_text(data.get("note")),
    }


@dataclass(frozen=True, slots=True)
class IdentityMemoryRepositoryLocation:
    root: str
    source: str
    relocatable: bool
    os_fallback: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": IDENTITY_MEMORY_LOCATION_SCHEMA,
            "contract": IDENTITY_MEMORY_LOCATION_CONTRACT,
            "root": self.root,
            "source": self.source,
            "relocatable": self.relocatable,
            "os_fallback": self.os_fallback,
            "identity_memory_root_env": IDENTITY_MEMORY_ROOT_ENV,
            "application_data_root_env": AUTOMATION_STUDIO_DATA_ROOT_ENV,
            "automatic_drive_guessing": False,
        }


def resolve_identity_memory_repository_location() -> IdentityMemoryRepositoryLocation:
    explicit = stable_text(os.environ.get(IDENTITY_MEMORY_ROOT_ENV))
    if explicit:
        root = Path(explicit).expanduser().resolve(strict=False)
        return IdentityMemoryRepositoryLocation(str(root), "identity_memory_root_env", True, False)

    data_root = stable_text(os.environ.get(AUTOMATION_STUDIO_DATA_ROOT_ENV))
    if data_root:
        root = Path(data_root).expanduser().resolve(strict=False) / "identity_memory"
        return IdentityMemoryRepositoryLocation(str(root), "application_data_root_env", True, False)

    if os.name == "nt":
        local = stable_text(os.environ.get("LOCALAPPDATA"))
        base = Path(local).expanduser().resolve(strict=False) if local else (Path.home() / "AppData" / "Local").resolve(strict=False)
        root = base / "AutomationStudio" / "identity_memory"
        return IdentityMemoryRepositoryLocation(str(root), "windows_localappdata_fallback", True, True)

    xdg = stable_text(os.environ.get("XDG_STATE_HOME"))
    base = Path(xdg).expanduser().resolve(strict=False) if xdg else (Path.home() / ".local" / "state").resolve(strict=False)
    root = base / "automation_studio" / "identity_memory"
    return IdentityMemoryRepositoryLocation(str(root), "xdg_state_fallback", True, True)


def default_identity_memory_root() -> Path:
    return Path(resolve_identity_memory_repository_location().root)


StateValidator = Callable[[Any], dict[str, Any]]
EmptyStateFactory = Callable[[], dict[str, Any]]


class IdentityMemoryAuthorityRepository:
    """Mechanical CAS repository parameterized by one authority-specific schema.

    Callers must instantiate a separate repository object/path/spec for each authority.
    The engine intentionally does not know Persona/Self/User record semantics.
    """

    def __init__(
        self,
        *,
        root: str | Path,
        authority_kind: str,
        filename: str,
        state_schema: str,
        state_contract: str,
        empty_state_factory: EmptyStateFactory,
        state_validator: StateValidator,
    ) -> None:
        kind = stable_text(authority_kind)
        if not kind or any(token in kind for token in ("/", "\\", "..")):
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_AUTHORITY_KIND_INVALID")
        name = stable_text(filename)
        if not name or Path(name).name != name:
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_FILENAME_INVALID")
        if not stable_text(state_schema) or not stable_text(state_contract):
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_STATE_SPEC_EMPTY")
        self.root = Path(root).expanduser().resolve(strict=False)
        self.authority_kind = kind
        self.path = self.root / kind / name
        self.state_schema = state_schema
        self.state_contract = state_contract
        self._empty_state_factory = empty_state_factory
        self._state_validator = state_validator
        self._thread_lock = threading.RLock()
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": IDENTITY_MEMORY_REPOSITORY_SCHEMA,
            "contract": IDENTITY_MEMORY_REPOSITORY_CONTRACT,
            "authority_kind": self.authority_kind,
            "path": self.path.as_posix(),
            "state_schema": self.state_schema,
            "state_contract": self.state_contract,
            "shared_mechanics_only": True,
            "shared_authority_store": False,
            "runtime_authority": False,
            "input_authority": False,
            "strategy_memory_authority": False,
            "learned_capability_authority": False,
            "mcp_authority": False,
        }

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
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

    def _validate_state(self, payload: Any) -> dict[str, Any]:
        state = self._state_validator(payload)
        if stable_text(state.get("schema")) != self.state_schema:
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_STATE_SCHEMA_CROSS_AUTHORITY_REJECTED")
        if stable_text(state.get("contract")) != self.state_contract:
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_STATE_CONTRACT_CROSS_AUTHORITY_REJECTED")
        revision = state.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_STATE_REVISION_INVALID")
        if stable_text(state.get("state_hash")) != state_hash(state):
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_STATE_HASH_MISMATCH")
        return deepcopy(state)

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._validate_state(self._empty_state_factory())
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise IdentityMemoryRepositoryError(f"IDENTITY_MEMORY_STATE_READ_FAILED: {exc}") from exc
        return self._validate_state(raw)

    def load(self) -> dict[str, Any]:
        with self._thread_lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def immutable_snapshot(self) -> Mapping[str, Any]:
        return deep_freeze(self.load())

    def _atomic_write_unlocked(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        temp_path: Path | None = None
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
                temp_path = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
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
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def compare_and_swap_write(self, state: Mapping[str, Any], *, expected_revision: int) -> dict[str, Any]:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_EXPECTED_REVISION_INVALID")
        validated = self._validate_state(deepcopy(dict(state)))
        if int(validated["revision"]) != int(expected_revision) + 1:
            raise IdentityMemoryRepositoryError("IDENTITY_MEMORY_TARGET_REVISION_INVALID")
        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                observed = int(current["revision"])
                if observed != int(expected_revision):
                    raise IdentityMemoryRepositoryError(
                        f"IDENTITY_MEMORY_REVISION_CONFLICT:expected={expected_revision}:observed={observed}"
                    )
                self._atomic_write_unlocked(validated)
        return deepcopy(validated)


__all__ = [
    "AUTOMATION_STUDIO_DATA_ROOT_ENV",
    "IDENTITY_MEMORY_LOCATION_CONTRACT",
    "IDENTITY_MEMORY_LOCATION_SCHEMA",
    "IDENTITY_MEMORY_REPOSITORY_CONTRACT",
    "IDENTITY_MEMORY_REPOSITORY_SCHEMA",
    "IDENTITY_MEMORY_ROOT_ENV",
    "IdentityMemoryAuthorityRepository",
    "IdentityMemoryRepositoryError",
    "IdentityMemoryRepositoryLocation",
    "canonical_json",
    "deep_freeze",
    "deep_thaw",
    "default_identity_memory_root",
    "resolve_identity_memory_repository_location",
    "sha256_bytes",
    "sha256_payload",
    "stable_text",
    "state_hash",
    "validate_json_value",
    "validate_identifier",
    "normalize_provenance",
]
