from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Iterator

DURABLE_STRATEGY_REPOSITORY_SCHEMA = "durable_strategy_repository_v0_1"
DURABLE_STRATEGY_REPOSITORY_CONTRACT = (
    "versioned_revisioned_atomic_cas_startup_restore_corruption_fail_closed_v0_1"
)
DURABLE_STRATEGY_STATE_SCHEMA = "durable_strategy_memory_state_v0_1"
DURABLE_STRATEGY_STATE_CONTRACT = (
    "host_owned_verified_strategy_memory_exact_state_restart_restore_v0_1"
)
DURABLE_STRATEGY_REPOSITORY_ENV = "AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH"
DURABLE_STRATEGY_REPOSITORY_ROOT_ENV = "AUTOMATION_STUDIO_STRATEGY_MEMORY_ROOT"
AUTOMATION_STUDIO_DATA_ROOT_ENV = "AUTOMATION_STUDIO_DATA_ROOT"
DURABLE_STRATEGY_REPOSITORY_FILENAME = "verified_strategy_memory_v1.json"
DURABLE_STRATEGY_REPOSITORY_LOCATION_SCHEMA = "durable_strategy_repository_location_v0_1"
DURABLE_STRATEGY_REPOSITORY_LOCATION_CONTRACT = (
    "explicit_exact_path_or_relocatable_data_root_with_os_fallback_v0_1"
)
DURABLE_STRATEGY_REPOSITORY_MIGRATION_SCHEMA = "durable_strategy_repository_migration_v0_1"
DURABLE_STRATEGY_REPOSITORY_MIGRATION_CONTRACT = (
    "copy_verify_optional_source_remove_without_candidate_hotpath_disk_reads_v0_1"
)


class StrategyMemoryRepositoryError(ValueError):
    pass


def _canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _state_hash(payload: dict[str, Any]) -> str:
    canonical = {key: value for key, value in payload.items() if key != "state_hash"}
    digest = hashlib.sha256(_canonical_payload(canonical).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


@dataclass(frozen=True)
class DurableStrategyRepositoryLocation:
    path: str
    root: str
    source: str
    relocatable: bool
    os_fallback: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": DURABLE_STRATEGY_REPOSITORY_LOCATION_SCHEMA,
            "contract": DURABLE_STRATEGY_REPOSITORY_LOCATION_CONTRACT,
            "path": self.path,
            "root": self.root,
            "source": self.source,
            "relocatable": self.relocatable,
            "os_fallback": self.os_fallback,
            "exact_path_env": DURABLE_STRATEGY_REPOSITORY_ENV,
            "strategy_memory_root_env": DURABLE_STRATEGY_REPOSITORY_ROOT_ENV,
            "data_root_env": AUTOMATION_STUDIO_DATA_ROOT_ENV,
            "automatic_drive_guessing": False,
        }


def strategy_memory_repository_path_from_root(root: str | Path) -> Path:
    base = Path(root).expanduser().resolve(strict=False)
    return base / "strategy_memory" / DURABLE_STRATEGY_REPOSITORY_FILENAME


def resolve_strategy_memory_repository_location() -> DurableStrategyRepositoryLocation:
    exact = str(os.environ.get(DURABLE_STRATEGY_REPOSITORY_ENV, "") or "").strip()
    if exact:
        path = Path(exact).expanduser().resolve(strict=False)
        return DurableStrategyRepositoryLocation(
            path=str(path),
            root=str(path.parent),
            source="exact_path_env",
            relocatable=True,
            os_fallback=False,
        )

    strategy_root = str(os.environ.get(DURABLE_STRATEGY_REPOSITORY_ROOT_ENV, "") or "").strip()
    if strategy_root:
        root = Path(strategy_root).expanduser().resolve(strict=False)
        path = root / DURABLE_STRATEGY_REPOSITORY_FILENAME
        return DurableStrategyRepositoryLocation(
            path=str(path),
            root=str(root),
            source="strategy_memory_root_env",
            relocatable=True,
            os_fallback=False,
        )

    data_root = str(os.environ.get(AUTOMATION_STUDIO_DATA_ROOT_ENV, "") or "").strip()
    if data_root:
        root = Path(data_root).expanduser().resolve(strict=False)
        path = strategy_memory_repository_path_from_root(root)
        return DurableStrategyRepositoryLocation(
            path=str(path),
            root=str(root),
            source="application_data_root_env",
            relocatable=True,
            os_fallback=False,
        )

    if os.name == "nt":
        base = str(os.environ.get("LOCALAPPDATA", "") or "").strip()
        if base:
            app_root = Path(base).expanduser().resolve(strict=False) / "AutomationStudio"
        else:
            app_root = (Path.home() / "AppData" / "Local" / "AutomationStudio").resolve(strict=False)
        path = strategy_memory_repository_path_from_root(app_root)
        return DurableStrategyRepositoryLocation(
            path=str(path),
            root=str(app_root),
            source="windows_localappdata_fallback",
            relocatable=True,
            os_fallback=True,
        )

    xdg_state = str(os.environ.get("XDG_STATE_HOME", "") or "").strip()
    app_root = (
        Path(xdg_state).expanduser().resolve(strict=False) / "automation_studio"
        if xdg_state
        else (Path.home() / ".local" / "state" / "automation_studio").resolve(strict=False)
    )
    path = strategy_memory_repository_path_from_root(app_root)
    return DurableStrategyRepositoryLocation(
        path=str(path),
        root=str(app_root),
        source="xdg_state_fallback",
        relocatable=True,
        os_fallback=True,
    )


def default_strategy_memory_repository_path() -> Path:
    return Path(resolve_strategy_memory_repository_location().path)


@dataclass(frozen=True)
class DurableStrategyRepositoryLoadResult:
    ok: bool
    found: bool
    blocked: bool
    path: str
    state: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": DURABLE_STRATEGY_REPOSITORY_SCHEMA,
            "contract": DURABLE_STRATEGY_REPOSITORY_CONTRACT,
            "operation": "load",
            "ok": self.ok,
            "found": self.found,
            "blocked": self.blocked,
            "path": self.path,
            "state": deepcopy(self.state),
            "error_code": self.error_code,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class DurableStrategyRepositoryCommitResult:
    ok: bool
    committed: bool
    path: str
    expected_revision: int
    observed_revision: int
    committed_revision: int
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": DURABLE_STRATEGY_REPOSITORY_SCHEMA,
            "contract": DURABLE_STRATEGY_REPOSITORY_CONTRACT,
            "operation": "compare_and_swap_write",
            "ok": self.ok,
            "committed": self.committed,
            "path": self.path,
            "expected_revision": self.expected_revision,
            "observed_revision": self.observed_revision,
            "committed_revision": self.committed_revision,
            "error_code": self.error_code,
            "detail": self.detail,
            "atomic_replace": True,
            "cross_process_lock": True,
        }


@dataclass(frozen=True)
class DurableStrategyRepositoryMigrationResult:
    ok: bool
    copied: bool
    verified: bool
    source_removed: bool
    source_path: str
    destination_path: str
    revision: int = 0
    state_hash: str = ""
    destination_preexisting_equivalent: bool = False
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": DURABLE_STRATEGY_REPOSITORY_MIGRATION_SCHEMA,
            "contract": DURABLE_STRATEGY_REPOSITORY_MIGRATION_CONTRACT,
            "operation": "migrate",
            "ok": self.ok,
            "copied": self.copied,
            "verified": self.verified,
            "source_removed": self.source_removed,
            "source_path": self.source_path,
            "destination_path": self.destination_path,
            "revision": self.revision,
            "state_hash": self.state_hash,
            "destination_preexisting_equivalent": self.destination_preexisting_equivalent,
            "error_code": self.error_code,
            "detail": self.detail,
            "application_stopped_required": True,
            "candidate_hot_path_disk_reads": False,
            "automatic_drive_guessing": False,
        }


def build_durable_strategy_state(
    *,
    revision: int,
    episodes: list[dict[str, Any]],
    performance: list[dict[str, Any]],
    commit_receipts: list[dict[str, Any]],
) -> dict[str, Any]:
    return _build_durable_strategy_state(
        revision=revision,
        episodes=episodes,
        performance=performance,
        commit_receipts=commit_receipts,
        copy_rows=True,
    )


def _build_durable_strategy_state(
    *,
    revision: int,
    episodes: list[dict[str, Any]],
    performance: list[dict[str, Any]],
    commit_receipts: list[dict[str, Any]],
    copy_rows: bool,
) -> dict[str, Any]:
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise StrategyMemoryRepositoryError("DURABLE_STRATEGY_STATE_REVISION_INVALID")
    if copy_rows:
        episodes = deepcopy(episodes)
        performance = deepcopy(performance)
        commit_receipts = deepcopy(commit_receipts)
    payload = {
        "schema": DURABLE_STRATEGY_STATE_SCHEMA,
        "contract": DURABLE_STRATEGY_STATE_CONTRACT,
        "revision": int(revision),
        "episode_count": len(episodes),
        "episodes": episodes,
        "performance": performance,
        "commit_receipts": commit_receipts,
    }
    payload["state_hash"] = _state_hash(payload)
    return payload


def migrate_durable_strategy_state(payload: Any) -> dict[str, Any]:
    """Explicit compatibility boundary for durable memory schemas.

    Phase 10D ships only v0_1. Unknown versions are rejected rather than guessed,
    keeping corrupted or future state from silently influencing strategy choice.
    """
    return deepcopy(_require_durable_strategy_state_v0_1(payload))


def _require_durable_strategy_state_v0_1(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise StrategyMemoryRepositoryError("DURABLE_STRATEGY_STATE_ROOT_INVALID")
    schema = str(payload.get("schema", "") or "").strip()
    if schema != DURABLE_STRATEGY_STATE_SCHEMA:
        raise StrategyMemoryRepositoryError(
            f"DURABLE_STRATEGY_STATE_SCHEMA_UNSUPPORTED:{schema or '<empty>'}"
        )
    return payload


def validate_durable_strategy_state(payload: Any) -> dict[str, Any]:
    return _validate_durable_strategy_state(migrate_durable_strategy_state(payload))


def _validate_durable_strategy_state(state: dict[str, Any]) -> dict[str, Any]:
    if state.get("contract") != DURABLE_STRATEGY_STATE_CONTRACT:
        raise StrategyMemoryRepositoryError("DURABLE_STRATEGY_STATE_CONTRACT_UNSUPPORTED")
    revision = state.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise StrategyMemoryRepositoryError("DURABLE_STRATEGY_STATE_REVISION_INVALID")
    for key in ("episodes", "performance", "commit_receipts"):
        if not isinstance(state.get(key), list) or not all(isinstance(item, dict) for item in state[key]):
            raise StrategyMemoryRepositoryError(f"DURABLE_STRATEGY_STATE_{key.upper()}_INVALID")
    if state.get("episode_count") != len(state["episodes"]):
        raise StrategyMemoryRepositoryError("DURABLE_STRATEGY_STATE_EPISODE_COUNT_MISMATCH")
    actual_hash = str(state.get("state_hash", "") or "")
    if not actual_hash or actual_hash != _state_hash(state):
        raise StrategyMemoryRepositoryError("DURABLE_STRATEGY_STATE_HASH_MISMATCH")
    return state


class DurableStrategyRepository:
    """Versioned host-owned durable store used only at startup and terminal commit."""

    def __init__(
        self,
        path: str | Path,
        *,
        location: DurableStrategyRepositoryLocation | None = None,
    ) -> None:
        self.path = Path(path).expanduser().resolve(strict=False)
        self._thread_lock = threading.RLock()
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._location = location or DurableStrategyRepositoryLocation(
            path=str(self.path),
            root=str(self.path.parent),
            source="explicit_constructor",
            relocatable=True,
            os_fallback=False,
        )

    def location_diagnostics(self) -> dict[str, Any]:
        return self._location.to_dict()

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

    def _load_unlocked(self) -> DurableStrategyRepositoryLoadResult:
        if not self.path.exists():
            return DurableStrategyRepositoryLoadResult(
                True,
                found=False,
                blocked=False,
                path=str(self.path),
            )
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            state = _validate_durable_strategy_state(_require_durable_strategy_state_v0_1(raw))
            return DurableStrategyRepositoryLoadResult(
                True,
                found=True,
                blocked=False,
                path=str(self.path),
                state=state,
            )
        except Exception as exc:
            code = str(exc).split(":", 1)[0] or "DURABLE_STRATEGY_STATE_LOAD_FAILED"
            return DurableStrategyRepositoryLoadResult(
                False,
                found=True,
                blocked=True,
                path=str(self.path),
                error_code=code,
                detail=str(exc),
            )

    def load(self) -> DurableStrategyRepositoryLoadResult:
        with self._thread_lock:
            # Startup reads do not require a file to exist, but take the same lock
            # as commit when present so another process cannot replace it mid-read.
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def _atomic_write_unlocked(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(
            state,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ) + "\n"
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

    def compare_and_swap_write(
        self,
        state: dict[str, Any],
        *,
        expected_revision: int,
    ) -> DurableStrategyRepositoryCommitResult:
        try:
            # Detach the caller's data before waiting for the file lock.
            validated = validate_durable_strategy_state(state)
        except Exception as exc:
            return DurableStrategyRepositoryCommitResult(
                False,
                committed=False,
                path=str(self.path),
                expected_revision=int(expected_revision) if isinstance(expected_revision, int) else -1,
                observed_revision=-1,
                committed_revision=-1,
                error_code=str(exc).split(":", 1)[0] or "DURABLE_STRATEGY_STATE_INVALID",
                detail=str(exc),
            )
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            return DurableStrategyRepositoryCommitResult(
                False,
                committed=False,
                path=str(self.path),
                expected_revision=-1,
                observed_revision=-1,
                committed_revision=-1,
                error_code="DURABLE_STRATEGY_EXPECTED_REVISION_INVALID",
                detail="expected_revision must be a non-negative integer",
            )
        target_revision = int(validated["revision"])
        if target_revision != int(expected_revision) + 1:
            return DurableStrategyRepositoryCommitResult(
                False,
                committed=False,
                path=str(self.path),
                expected_revision=int(expected_revision),
                observed_revision=-1,
                committed_revision=-1,
                error_code="DURABLE_STRATEGY_TARGET_REVISION_INVALID",
                detail="state revision must advance exactly once from expected_revision",
            )

        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                if not current.ok:
                    return DurableStrategyRepositoryCommitResult(
                        False,
                        committed=False,
                        path=str(self.path),
                        expected_revision=int(expected_revision),
                        observed_revision=int(current.state.get("revision", -1) or -1),
                        committed_revision=-1,
                        error_code=current.error_code or "DURABLE_STRATEGY_REPOSITORY_BLOCKED",
                        detail=current.detail,
                    )
                observed_revision = int(current.state.get("revision", 0) or 0) if current.found else 0
                if observed_revision != int(expected_revision):
                    return DurableStrategyRepositoryCommitResult(
                        False,
                        committed=False,
                        path=str(self.path),
                        expected_revision=int(expected_revision),
                        observed_revision=observed_revision,
                        committed_revision=-1,
                        error_code="DURABLE_STRATEGY_REPOSITORY_CAS_REVISION_MISMATCH",
                        detail="durable repository revision changed since startup snapshot",
                    )
                try:
                    self._atomic_write_unlocked(validated)
                except Exception as exc:
                    return DurableStrategyRepositoryCommitResult(
                        False,
                        committed=False,
                        path=str(self.path),
                        expected_revision=int(expected_revision),
                        observed_revision=observed_revision,
                        committed_revision=-1,
                        error_code="DURABLE_STRATEGY_REPOSITORY_ATOMIC_WRITE_FAILED",
                        detail=str(exc),
                    )
                return DurableStrategyRepositoryCommitResult(
                    True,
                    committed=True,
                    path=str(self.path),
                    expected_revision=int(expected_revision),
                    observed_revision=observed_revision,
                    committed_revision=target_revision,
                )

    def diagnostics(self) -> dict[str, Any]:
        loaded = self.load()
        return {
            "schema": DURABLE_STRATEGY_REPOSITORY_SCHEMA,
            "contract": DURABLE_STRATEGY_REPOSITORY_CONTRACT,
            "path": str(self.path),
            "load_ok": loaded.ok,
            "found": loaded.found,
            "blocked": loaded.blocked,
            "revision": int(loaded.state.get("revision", 0) or 0) if loaded.ok and loaded.found else 0,
            "error_code": loaded.error_code,
            "detail": loaded.detail,
            "candidate_hot_path_disk_reads": False,
            "startup_restore": True,
            "terminal_commit_only": True,
            "atomic_write": True,
            "cas": True,
            "repository_relocatable": True,
            "migration_supported": True,
            "automatic_drive_guessing": False,
            "location": self.location_diagnostics(),
        }


def migrate_strategy_memory_repository(
    source_path: str | Path,
    destination_path: str | Path,
    *,
    remove_source: bool = False,
) -> DurableStrategyRepositoryMigrationResult:
    """Copy one validated repository to a new location and verify exact state.

    This is a maintenance boundary, not a runtime decision path.  The Automation
    Studio application must be stopped while migration runs.  By default the
    source remains intact; callers may request removal only after destination
    verification succeeds and the source state is rechecked unchanged.
    """

    source = DurableStrategyRepository(source_path)
    destination = DurableStrategyRepository(destination_path)
    source_text = str(source.path)
    destination_text = str(destination.path)
    if source.path == destination.path:
        return DurableStrategyRepositoryMigrationResult(
            False, False, False, False, source_text, destination_text,
            error_code="DURABLE_STRATEGY_MIGRATION_SAME_PATH",
            detail="source and destination resolve to the same repository path",
        )

    loaded = source.load()
    if not loaded.ok:
        return DurableStrategyRepositoryMigrationResult(
            False, False, False, False, source_text, destination_text,
            error_code=loaded.error_code or "DURABLE_STRATEGY_MIGRATION_SOURCE_BLOCKED",
            detail=loaded.detail,
        )
    if not loaded.found:
        return DurableStrategyRepositoryMigrationResult(
            False, False, False, False, source_text, destination_text,
            error_code="DURABLE_STRATEGY_MIGRATION_SOURCE_MISSING",
            detail="source repository does not exist",
        )
    try:
        state = validate_durable_strategy_state(loaded.state)
    except Exception as exc:
        return DurableStrategyRepositoryMigrationResult(
            False, False, False, False, source_text, destination_text,
            error_code=str(exc).split(":", 1)[0] or "DURABLE_STRATEGY_MIGRATION_SOURCE_INVALID",
            detail=str(exc),
        )
    revision = int(state.get("revision", 0) or 0)
    state_hash = str(state.get("state_hash", "") or "")
    copied = False
    preexisting_equivalent = False

    with destination._thread_lock:
        with destination._exclusive_file_lock():
            existing = destination._load_unlocked()
            if not existing.ok:
                return DurableStrategyRepositoryMigrationResult(
                    False, False, False, False, source_text, destination_text,
                    revision=revision, state_hash=state_hash,
                    error_code=existing.error_code or "DURABLE_STRATEGY_MIGRATION_DESTINATION_BLOCKED",
                    detail=existing.detail,
                )
            if existing.found:
                existing_state = validate_durable_strategy_state(existing.state)
                if str(existing_state.get("state_hash", "") or "") != state_hash:
                    return DurableStrategyRepositoryMigrationResult(
                        False, False, False, False, source_text, destination_text,
                        revision=revision, state_hash=state_hash,
                        error_code="DURABLE_STRATEGY_MIGRATION_DESTINATION_NOT_EMPTY",
                        detail="destination contains a different durable strategy state",
                    )
                preexisting_equivalent = True
            else:
                try:
                    destination._atomic_write_unlocked(state)
                    copied = True
                except Exception as exc:
                    return DurableStrategyRepositoryMigrationResult(
                        False, False, False, False, source_text, destination_text,
                        revision=revision, state_hash=state_hash,
                        error_code="DURABLE_STRATEGY_MIGRATION_DESTINATION_WRITE_FAILED",
                        detail=str(exc),
                    )

    verified = destination.load()
    if (
        not verified.ok
        or not verified.found
        or int(verified.state.get("revision", -1) or -1) != revision
        or str(verified.state.get("state_hash", "") or "") != state_hash
    ):
        return DurableStrategyRepositoryMigrationResult(
            False, copied, False, False, source_text, destination_text,
            revision=revision, state_hash=state_hash,
            destination_preexisting_equivalent=preexisting_equivalent,
            error_code="DURABLE_STRATEGY_MIGRATION_VERIFY_FAILED",
            detail=verified.detail or "destination revision/hash verification failed",
        )

    source_after_copy = source.load()
    if (
        not source_after_copy.ok
        or not source_after_copy.found
        or int(source_after_copy.state.get("revision", -1) or -1) != revision
        or str(source_after_copy.state.get("state_hash", "") or "") != state_hash
    ):
        return DurableStrategyRepositoryMigrationResult(
            False, copied, True, False, source_text, destination_text,
            revision=revision, state_hash=state_hash,
            destination_preexisting_equivalent=preexisting_equivalent,
            error_code="DURABLE_STRATEGY_MIGRATION_SOURCE_CHANGED",
            detail="source changed during migration; source was retained",
        )

    source_removed = False
    if remove_source:
        with source._thread_lock:
            with source._exclusive_file_lock():
                current_source = source._load_unlocked()
                if (
                    not current_source.ok
                    or not current_source.found
                    or int(current_source.state.get("revision", -1) or -1) != revision
                    or str(current_source.state.get("state_hash", "") or "") != state_hash
                ):
                    return DurableStrategyRepositoryMigrationResult(
                        False, copied, True, False, source_text, destination_text,
                        revision=revision, state_hash=state_hash,
                        destination_preexisting_equivalent=preexisting_equivalent,
                        error_code="DURABLE_STRATEGY_MIGRATION_SOURCE_CHANGED",
                        detail="source changed after destination copy; source was retained",
                    )
                try:
                    source.path.unlink()
                    source_removed = True
                    try:
                        directory_fd = os.open(source.path.parent, os.O_RDONLY)
                    except (AttributeError, OSError):
                        directory_fd = None
                    if directory_fd is not None:
                        try:
                            os.fsync(directory_fd)
                        except OSError:
                            pass
                        finally:
                            os.close(directory_fd)
                except Exception as exc:
                    return DurableStrategyRepositoryMigrationResult(
                        False, copied, True, False, source_text, destination_text,
                        revision=revision, state_hash=state_hash,
                        destination_preexisting_equivalent=preexisting_equivalent,
                        error_code="DURABLE_STRATEGY_MIGRATION_SOURCE_REMOVE_FAILED",
                        detail=str(exc),
                    )

    return DurableStrategyRepositoryMigrationResult(
        True, copied, True, source_removed, source_text, destination_text,
        revision=revision, state_hash=state_hash,
        destination_preexisting_equivalent=preexisting_equivalent,
    )


def create_default_durable_strategy_repository() -> DurableStrategyRepository:
    location = resolve_strategy_memory_repository_location()
    return DurableStrategyRepository(location.path, location=location)


__all__ = [
    "DURABLE_STRATEGY_REPOSITORY_SCHEMA",
    "DURABLE_STRATEGY_REPOSITORY_CONTRACT",
    "DURABLE_STRATEGY_STATE_SCHEMA",
    "DURABLE_STRATEGY_STATE_CONTRACT",
    "DURABLE_STRATEGY_REPOSITORY_ENV",
    "DURABLE_STRATEGY_REPOSITORY_ROOT_ENV",
    "AUTOMATION_STUDIO_DATA_ROOT_ENV",
    "DURABLE_STRATEGY_REPOSITORY_FILENAME",
    "DURABLE_STRATEGY_REPOSITORY_LOCATION_SCHEMA",
    "DURABLE_STRATEGY_REPOSITORY_LOCATION_CONTRACT",
    "DURABLE_STRATEGY_REPOSITORY_MIGRATION_SCHEMA",
    "DURABLE_STRATEGY_REPOSITORY_MIGRATION_CONTRACT",
    "StrategyMemoryRepositoryError",
    "DurableStrategyRepositoryLocation",
    "DurableStrategyRepositoryLoadResult",
    "DurableStrategyRepositoryCommitResult",
    "DurableStrategyRepositoryMigrationResult",
    "DurableStrategyRepository",
    "build_durable_strategy_state",
    "migrate_durable_strategy_state",
    "validate_durable_strategy_state",
    "strategy_memory_repository_path_from_root",
    "resolve_strategy_memory_repository_location",
    "default_strategy_memory_repository_path",
    "migrate_strategy_memory_repository",
    "create_default_durable_strategy_repository",
]
