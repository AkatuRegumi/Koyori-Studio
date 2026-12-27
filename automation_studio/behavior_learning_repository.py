from __future__ import annotations

"""Relocatable durable repository for Phase 13 Behavior learning evidence."""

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

DURABLE_BEHAVIOR_LEARNING_REPOSITORY_SCHEMA = "durable_behavior_learning_repository_v0_1"
DURABLE_BEHAVIOR_LEARNING_REPOSITORY_CONTRACT = (
    "host_owned_versioned_atomic_cross_process_append_terminal_evidence_restart_restore_"
    "corruption_fail_closed_relocatable_data_root_v0_1"
)
DURABLE_BEHAVIOR_LEARNING_STATE_SCHEMA = "durable_behavior_learning_state_v0_1"
DURABLE_BEHAVIOR_LEARNING_STATE_CONTRACT = "terminal_verified_behavior_learning_evidence_state_v0_1"
DURABLE_BEHAVIOR_LEARNING_PATH_ENV = "AUTOMATION_STUDIO_BEHAVIOR_LEARNING_PATH"
DURABLE_BEHAVIOR_LEARNING_ROOT_ENV = "AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT"
AUTOMATION_STUDIO_DATA_ROOT_ENV = "AUTOMATION_STUDIO_DATA_ROOT"
DURABLE_BEHAVIOR_LEARNING_FILENAME = "behavior_learning_evidence_v1.json"
DURABLE_BEHAVIOR_LEARNING_LOCATION_SCHEMA = "durable_behavior_learning_location_v0_1"
DURABLE_BEHAVIOR_LEARNING_LOCATION_CONTRACT = (
    "explicit_exact_path_or_relocatable_data_root_with_os_fallback_v0_1"
)
DURABLE_BEHAVIOR_LEARNING_SOURCE_ARCHIVE_DIRNAME = "blueprint_sources"
DURABLE_BEHAVIOR_LEARNING_SOURCE_ARCHIVE_CONTRACT = (
    "content_addressed_exact_executed_blueprint_source_archive_adjacent_to_relocatable_evidence_repository_v0_1"
)


class BehaviorLearningRepositoryError(ValueError):
    pass


def _canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _state_hash(payload: dict[str, Any]) -> str:
    canonical = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return "sha256:" + hashlib.sha256(_canonical_payload(canonical).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DurableBehaviorLearningLocation:
    path: str
    root: str
    source: str
    relocatable: bool
    os_fallback: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": DURABLE_BEHAVIOR_LEARNING_LOCATION_SCHEMA,
            "contract": DURABLE_BEHAVIOR_LEARNING_LOCATION_CONTRACT,
            "path": self.path,
            "root": self.root,
            "source": self.source,
            "relocatable": self.relocatable,
            "os_fallback": self.os_fallback,
            "exact_path_env": DURABLE_BEHAVIOR_LEARNING_PATH_ENV,
            "behavior_learning_root_env": DURABLE_BEHAVIOR_LEARNING_ROOT_ENV,
            "data_root_env": AUTOMATION_STUDIO_DATA_ROOT_ENV,
            "automatic_drive_guessing": False,
        }


def behavior_learning_repository_path_from_root(root: str | Path) -> Path:
    return Path(root).expanduser().resolve(strict=False) / "behavior_learning" / DURABLE_BEHAVIOR_LEARNING_FILENAME


def resolve_behavior_learning_repository_location() -> DurableBehaviorLearningLocation:
    exact = str(os.environ.get(DURABLE_BEHAVIOR_LEARNING_PATH_ENV, "") or "").strip()
    if exact:
        path = Path(exact).expanduser().resolve(strict=False)
        return DurableBehaviorLearningLocation(str(path), str(path.parent), "exact_path_env", True, False)
    dedicated_root = str(os.environ.get(DURABLE_BEHAVIOR_LEARNING_ROOT_ENV, "") or "").strip()
    if dedicated_root:
        root = Path(dedicated_root).expanduser().resolve(strict=False)
        path = root / DURABLE_BEHAVIOR_LEARNING_FILENAME
        return DurableBehaviorLearningLocation(str(path), str(root), "behavior_learning_root_env", True, False)
    data_root = str(os.environ.get(AUTOMATION_STUDIO_DATA_ROOT_ENV, "") or "").strip()
    if data_root:
        root = Path(data_root).expanduser().resolve(strict=False)
        path = behavior_learning_repository_path_from_root(root)
        return DurableBehaviorLearningLocation(str(path), str(root), "application_data_root_env", True, False)
    if os.name == "nt":
        base = str(os.environ.get("LOCALAPPDATA", "") or "").strip()
        app_root = (Path(base) / "AutomationStudio" if base else Path.home() / "AppData" / "Local" / "AutomationStudio").resolve(strict=False)
        path = behavior_learning_repository_path_from_root(app_root)
        return DurableBehaviorLearningLocation(str(path), str(app_root), "windows_localappdata_fallback", True, True)
    xdg_state = str(os.environ.get("XDG_STATE_HOME", "") or "").strip()
    app_root = (Path(xdg_state) / "automation_studio" if xdg_state else Path.home() / ".local" / "state" / "automation_studio").resolve(strict=False)
    path = behavior_learning_repository_path_from_root(app_root)
    return DurableBehaviorLearningLocation(str(path), str(app_root), "xdg_state_fallback", True, True)


def _empty_state() -> dict[str, Any]:
    state = {
        "schema": DURABLE_BEHAVIOR_LEARNING_STATE_SCHEMA,
        "contract": DURABLE_BEHAVIOR_LEARNING_STATE_CONTRACT,
        "revision": 0,
        "evidence": [],
    }
    state["state_hash"] = _state_hash(state)
    return state


def validate_behavior_learning_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_STATE_OBJECT_REQUIRED")
    if str(payload.get("schema", "")) != DURABLE_BEHAVIOR_LEARNING_STATE_SCHEMA:
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_STATE_SCHEMA_UNSUPPORTED")
    if str(payload.get("contract", "")) != DURABLE_BEHAVIOR_LEARNING_STATE_CONTRACT:
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_STATE_REVISION_INVALID")
    evidence = payload.get("evidence")
    if not isinstance(evidence, list) or any(not isinstance(item, dict) for item in evidence):
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_STATE_EVIDENCE_INVALID")
    ids = [str(item.get("evidence_id", "") or "") for item in evidence]
    if any(not item for item in ids) or len(ids) != len(set(ids)):
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_STATE_EVIDENCE_ID_INVALID")
    expected_hash = _state_hash(payload)
    if str(payload.get("state_hash", "")) != expected_hash:
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_STATE_HASH_MISMATCH")
    return deepcopy(payload)


@dataclass(frozen=True)
class DurableBehaviorLearningLoadResult:
    ok: bool
    found: bool
    blocked: bool
    path: str
    state: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"schema": DURABLE_BEHAVIOR_LEARNING_REPOSITORY_SCHEMA, "contract": DURABLE_BEHAVIOR_LEARNING_REPOSITORY_CONTRACT, "operation": "load", "ok": self.ok, "found": self.found, "blocked": self.blocked, "path": self.path, "state": deepcopy(self.state), "error_code": self.error_code, "detail": self.detail}


@dataclass(frozen=True)
class DurableBehaviorLearningAppendResult:
    ok: bool
    committed: bool
    duplicate: bool
    path: str
    committed_revision: int
    state: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"schema": DURABLE_BEHAVIOR_LEARNING_REPOSITORY_SCHEMA, "contract": DURABLE_BEHAVIOR_LEARNING_REPOSITORY_CONTRACT, "operation": "append", "ok": self.ok, "committed": self.committed, "duplicate": self.duplicate, "path": self.path, "committed_revision": self.committed_revision, "state": deepcopy(self.state), "error_code": self.error_code, "detail": self.detail}


@dataclass(frozen=True)
class DurableBehaviorLearningSourceArchiveResult:
    ok: bool
    archived: bool
    existing: bool
    source_path: str
    archive_path: str
    blueprint_sha256: str
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": DURABLE_BEHAVIOR_LEARNING_REPOSITORY_SCHEMA,
            "contract": DURABLE_BEHAVIOR_LEARNING_SOURCE_ARCHIVE_CONTRACT,
            "operation": "archive_blueprint_source",
            "ok": self.ok,
            "archived": self.archived,
            "existing": self.existing,
            "source_path": self.source_path,
            "archive_path": self.archive_path,
            "blueprint_sha256": self.blueprint_sha256,
            "error_code": self.error_code,
            "detail": self.detail,
        }


def _validated_sha256_text(value: str) -> str:
    text = str(value or "").strip().lower()
    if not text.startswith("sha256:") or len(text) != 71:
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_BLUEPRINT_SHA256_INVALID")
    digest = text.split(":", 1)[1]
    if any(ch not in "0123456789abcdef" for ch in digest):
        raise BehaviorLearningRepositoryError("BEHAVIOR_LEARNING_BLUEPRINT_SHA256_INVALID")
    return text


class DurableBehaviorLearningRepository:
    def __init__(self, path: str | Path, *, location: DurableBehaviorLearningLocation | None = None) -> None:
        self.path = Path(path).expanduser().resolve(strict=False)
        self._thread_lock = threading.RLock()
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._location = location or DurableBehaviorLearningLocation(str(self.path), str(self.path.parent), "explicit_constructor", True, False)

    def location_diagnostics(self) -> dict[str, Any]:
        return self._location.to_dict()

    def source_archive_path(self, blueprint_sha256: str) -> Path:
        digest = _validated_sha256_text(blueprint_sha256).split(":", 1)[1]
        return self.path.parent / DURABLE_BEHAVIOR_LEARNING_SOURCE_ARCHIVE_DIRNAME / f"{digest}.blueprint_v2.json"

    def resolve_blueprint_source(self, blueprint_sha256: str) -> Path | None:
        try:
            archive = self.source_archive_path(blueprint_sha256)
        except BehaviorLearningRepositoryError:
            return None
        if not archive.is_file():
            return None
        try:
            actual = "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest()
        except OSError:
            return None
        return archive.resolve(strict=False) if actual == _validated_sha256_text(blueprint_sha256) else None

    def archive_blueprint_source(
        self,
        source_path: str | Path,
        blueprint_sha256: str,
    ) -> DurableBehaviorLearningSourceArchiveResult:
        source = Path(source_path).expanduser().resolve(strict=False)
        try:
            expected = _validated_sha256_text(blueprint_sha256)
            archive = self.source_archive_path(expected)
        except BehaviorLearningRepositoryError as exc:
            return DurableBehaviorLearningSourceArchiveResult(
                False, False, False, str(source), "", str(blueprint_sha256 or ""),
                error_code=str(exc), detail=str(exc),
            )
        if not source.is_file():
            return DurableBehaviorLearningSourceArchiveResult(
                False, False, False, str(source), str(archive), expected,
                error_code="BEHAVIOR_LEARNING_SOURCE_BLUEPRINT_MISSING",
                detail=str(source),
            )
        try:
            source_bytes = source.read_bytes()
        except OSError as exc:
            return DurableBehaviorLearningSourceArchiveResult(
                False, False, False, str(source), str(archive), expected,
                error_code="BEHAVIOR_LEARNING_SOURCE_BLUEPRINT_UNREADABLE",
                detail=str(exc),
            )
        actual = "sha256:" + hashlib.sha256(source_bytes).hexdigest()
        if actual != expected:
            return DurableBehaviorLearningSourceArchiveResult(
                False, False, False, str(source), str(archive), expected,
                error_code="BEHAVIOR_LEARNING_SOURCE_BLUEPRINT_HASH_MISMATCH",
                detail=f"expected={expected}; actual={actual}",
            )
        with self._thread_lock:
            with self._exclusive_file_lock():
                if archive.exists():
                    try:
                        archive_actual = "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest()
                    except OSError as exc:
                        return DurableBehaviorLearningSourceArchiveResult(
                            False, False, True, str(source), str(archive), expected,
                            error_code="BEHAVIOR_LEARNING_SOURCE_ARCHIVE_UNREADABLE",
                            detail=str(exc),
                        )
                    if archive_actual != expected:
                        return DurableBehaviorLearningSourceArchiveResult(
                            False, False, True, str(source), str(archive), expected,
                            error_code="BEHAVIOR_LEARNING_SOURCE_ARCHIVE_HASH_MISMATCH",
                            detail=f"expected={expected}; actual={archive_actual}",
                        )
                    return DurableBehaviorLearningSourceArchiveResult(
                        True, False, True, str(source), str(archive), expected
                    )
                archive.parent.mkdir(parents=True, exist_ok=True)
                temp_path: Path | None = None
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="wb",
                        prefix=f".{archive.name}.",
                        suffix=".tmp",
                        dir=archive.parent,
                        delete=False,
                    ) as handle:
                        temp_path = Path(handle.name)
                        handle.write(source_bytes)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temp_path, archive)
                    temp_path = None
                except OSError as exc:
                    return DurableBehaviorLearningSourceArchiveResult(
                        False, False, False, str(source), str(archive), expected,
                        error_code="BEHAVIOR_LEARNING_SOURCE_ARCHIVE_WRITE_FAILED",
                        detail=str(exc),
                    )
                finally:
                    if temp_path is not None:
                        try:
                            temp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                return DurableBehaviorLearningSourceArchiveResult(
                    True, True, False, str(source), str(archive.resolve(strict=False)), expected
                )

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

    def _load_unlocked(self) -> DurableBehaviorLearningLoadResult:
        if not self.path.exists():
            return DurableBehaviorLearningLoadResult(True, False, False, str(self.path), state=_empty_state())
        try:
            state = validate_behavior_learning_state(json.loads(self.path.read_text(encoding="utf-8")))
            return DurableBehaviorLearningLoadResult(True, True, False, str(self.path), state=state)
        except Exception as exc:
            return DurableBehaviorLearningLoadResult(False, True, True, str(self.path), error_code=str(exc).split(":", 1)[0], detail=str(exc))

    def load(self) -> DurableBehaviorLearningLoadResult:
        with self._thread_lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def _atomic_write_unlocked(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent, delete=False) as handle:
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

    def append_evidence(self, evidence: dict[str, Any]) -> DurableBehaviorLearningAppendResult:
        if not isinstance(evidence, dict) or not str(evidence.get("evidence_id", "") or ""):
            return DurableBehaviorLearningAppendResult(False, False, False, str(self.path), 0, error_code="BEHAVIOR_LEARNING_EVIDENCE_INVALID", detail="evidence_id required")
        with self._thread_lock:
            with self._exclusive_file_lock():
                loaded = self._load_unlocked()
                if not loaded.ok:
                    return DurableBehaviorLearningAppendResult(False, False, False, str(self.path), 0, error_code=loaded.error_code, detail=loaded.detail)
                state = deepcopy(loaded.state or _empty_state())
                records = list(state.get("evidence", []) or [])
                evidence_id = str(evidence.get("evidence_id"))
                if any(str(item.get("evidence_id", "")) == evidence_id for item in records):
                    return DurableBehaviorLearningAppendResult(True, False, True, str(self.path), int(state.get("revision", 0) or 0), state=state)
                records.append(deepcopy(evidence))
                state = {
                    "schema": DURABLE_BEHAVIOR_LEARNING_STATE_SCHEMA,
                    "contract": DURABLE_BEHAVIOR_LEARNING_STATE_CONTRACT,
                    "revision": int(state.get("revision", 0) or 0) + 1,
                    "evidence": records,
                }
                state["state_hash"] = _state_hash(state)
                self._atomic_write_unlocked(state)
                return DurableBehaviorLearningAppendResult(True, True, False, str(self.path), int(state["revision"]), state=state)


def create_default_durable_behavior_learning_repository() -> DurableBehaviorLearningRepository:
    location = resolve_behavior_learning_repository_location()
    return DurableBehaviorLearningRepository(location.path, location=location)


__all__ = [
    "DURABLE_BEHAVIOR_LEARNING_REPOSITORY_SCHEMA",
    "DURABLE_BEHAVIOR_LEARNING_STATE_SCHEMA",
    "DURABLE_BEHAVIOR_LEARNING_PATH_ENV",
    "DURABLE_BEHAVIOR_LEARNING_ROOT_ENV",
    "AUTOMATION_STUDIO_DATA_ROOT_ENV",
    "DURABLE_BEHAVIOR_LEARNING_FILENAME",
    "DURABLE_BEHAVIOR_LEARNING_SOURCE_ARCHIVE_DIRNAME",
    "DURABLE_BEHAVIOR_LEARNING_SOURCE_ARCHIVE_CONTRACT",
    "BehaviorLearningRepositoryError",
    "DurableBehaviorLearningLocation",
    "DurableBehaviorLearningLoadResult",
    "DurableBehaviorLearningAppendResult",
    "DurableBehaviorLearningSourceArchiveResult",
    "DurableBehaviorLearningRepository",
    "behavior_learning_repository_path_from_root",
    "resolve_behavior_learning_repository_location",
    "validate_behavior_learning_state",
    "create_default_durable_behavior_learning_repository",
]
