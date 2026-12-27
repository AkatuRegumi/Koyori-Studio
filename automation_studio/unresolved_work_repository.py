from __future__ import annotations

"""Durable mechanical repository for CC1 Unresolved Work.

This module owns only persistence mechanics for restart-safe unresolved-work metadata.
It never stores or restores Runner state, RuntimePlan mutable state, InputOwnership,
held input state, FrameLease/Capture subscriptions, MCP sessions, worker processes,
or live authorization.  It has no execution authority.
"""

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from types import MappingProxyType
import tempfile
import threading
from typing import Any, Iterator, Mapping


COGNITIVE_CONTINUITY_ROOT_ENV = "AUTOMATION_STUDIO_COGNITIVE_CONTINUITY_ROOT"
AUTOMATION_STUDIO_DATA_ROOT_ENV = "AUTOMATION_STUDIO_DATA_ROOT"
UNRESOLVED_WORK_REPOSITORY_SCHEMA = "unresolved_work_repository_v0_1"
UNRESOLVED_WORK_REPOSITORY_CONTRACT = (
    "restart_safe_metadata_only_atomic_fsync_cross_process_lock_cas_immutable_snapshot_no_runtime_resume_v0_1"
)
UNRESOLVED_WORK_STATE_SCHEMA = "unresolved_work_state_v0_1"
UNRESOLVED_WORK_STATE_CONTRACT = (
    "durable_unresolved_work_metadata_with_explicit_fresh_continuation_only_v0_1"
)


class UnresolvedWorkRepositoryError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _state_hash(payload: Mapping[str, Any]) -> str:
    canonical = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return _sha256_payload(canonical)


def _deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _deep_freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_deep_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_deep_freeze(item) for item in value)
    return value


def default_cognitive_continuity_root() -> Path:
    explicit = _stable_text(os.environ.get(COGNITIVE_CONTINUITY_ROOT_ENV))
    if explicit:
        return Path(explicit).expanduser().resolve(strict=False)

    data_root = _stable_text(os.environ.get(AUTOMATION_STUDIO_DATA_ROOT_ENV))
    if data_root:
        return Path(data_root).expanduser().resolve(strict=False) / "cognitive_continuity"

    if os.name == "nt":
        local = _stable_text(os.environ.get("LOCALAPPDATA"))
        base = Path(local).expanduser().resolve(strict=False) if local else (Path.home() / "AppData" / "Local").resolve(strict=False)
        return base / "AutomationStudio" / "cognitive_continuity"

    xdg = _stable_text(os.environ.get("XDG_STATE_HOME"))
    base = Path(xdg).expanduser().resolve(strict=False) if xdg else (Path.home() / ".local" / "state").resolve(strict=False)
    return base / "automation_studio" / "cognitive_continuity"


def default_unresolved_work_path() -> Path:
    return default_cognitive_continuity_root() / "unresolved_work" / "unresolved_work.json"


class UnresolvedWorkRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or default_unresolved_work_path()).expanduser().resolve(strict=False)
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._thread_lock = threading.RLock()

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": UNRESOLVED_WORK_REPOSITORY_SCHEMA,
            "contract": UNRESOLVED_WORK_REPOSITORY_CONTRACT,
            "path": self.path.as_posix(),
            "relocatable": True,
            "shared_authority_store": False,
            "runtime_authority": False,
            "runner_resume_authority": False,
            "input_authority": False,
            "framelease_authority": False,
            "mcp_session_authority": False,
        }

    def _empty_state(self) -> dict[str, Any]:
        state = {
            "schema": UNRESOLVED_WORK_STATE_SCHEMA,
            "contract": UNRESOLVED_WORK_STATE_CONTRACT,
            "revision": 0,
            "records": [],
            "terminal_receipts": [],
            "state_hash": "",
        }
        state["state_hash"] = _state_hash(state)
        return state

    def _validate_state(self, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_STATE_OBJECT_REQUIRED")
        state = deepcopy(dict(raw))
        if _stable_text(state.get("schema")) != UNRESOLVED_WORK_STATE_SCHEMA:
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_STATE_SCHEMA_INVALID")
        if _stable_text(state.get("contract")) != UNRESOLVED_WORK_STATE_CONTRACT:
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_STATE_CONTRACT_INVALID")
        revision = state.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_STATE_REVISION_INVALID")
        if not isinstance(state.get("records"), list):
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_STATE_RECORDS_INVALID")
        if not isinstance(state.get("terminal_receipts"), list):
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_STATE_RECEIPTS_INVALID")
        if _stable_text(state.get("state_hash")) != _state_hash(state):
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_STATE_HASH_MISMATCH")
        return state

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

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_state()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise UnresolvedWorkRepositoryError(f"UNRESOLVED_WORK_STATE_READ_FAILED:{type(exc).__name__}:{exc}") from exc
        return self._validate_state(raw)

    def load(self) -> dict[str, Any]:
        with self._thread_lock:
            # Read-only startup discovery should not create directories/lock files
            # when no unresolved-work store exists yet. Writers still take the
            # cross-process lock before first materialization.
            if not self.path.exists():
                return self._empty_state()
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def immutable_snapshot(self) -> Mapping[str, Any]:
        return _deep_freeze(self.load())

    def compare_and_swap(self, state: Mapping[str, Any], *, expected_revision: int) -> dict[str, Any]:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_EXPECTED_REVISION_INVALID")
        target = deepcopy(dict(state))
        if int(target.get("revision", -1)) != expected_revision + 1:
            raise UnresolvedWorkRepositoryError("UNRESOLVED_WORK_TARGET_REVISION_INVALID")
        target["schema"] = UNRESOLVED_WORK_STATE_SCHEMA
        target["contract"] = UNRESOLVED_WORK_STATE_CONTRACT
        target["state_hash"] = ""
        target["state_hash"] = _state_hash(target)
        target = self._validate_state(target)

        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                observed = int(current["revision"])
                if observed != expected_revision:
                    raise UnresolvedWorkRepositoryError(
                        f"UNRESOLVED_WORK_REVISION_CONFLICT:expected={expected_revision}:observed={observed}"
                    )
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temp_path: Path | None = None
                text = json.dumps(target, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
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
                return deepcopy(target)


__all__ = [
    "COGNITIVE_CONTINUITY_ROOT_ENV",
    "AUTOMATION_STUDIO_DATA_ROOT_ENV",
    "UNRESOLVED_WORK_REPOSITORY_SCHEMA",
    "UNRESOLVED_WORK_REPOSITORY_CONTRACT",
    "UNRESOLVED_WORK_STATE_SCHEMA",
    "UNRESOLVED_WORK_STATE_CONTRACT",
    "UnresolvedWorkRepositoryError",
    "UnresolvedWorkRepository",
    "default_cognitive_continuity_root",
    "default_unresolved_work_path",
]
