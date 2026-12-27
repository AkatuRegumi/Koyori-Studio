from __future__ import annotations

"""PJF8 Koyori Home / Project Hub durable recent-project state.

This is a consumer navigation layer over the already-sealed Project contracts.
It may create a *new* Project by composing the existing PJF1 manifest, PJF2
Asset Index and PJF5 Project Context constructors, and it may remember local
recent-project location hints.

It owns no asset semantics, no Workbench execution, no RuntimePlan/Runner,
Capture/Input, model approval, admission or learning truth.
"""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Any, Callable, Iterator

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetIndexStore,
)
from automation_studio.koyori_project_context import (
    KoyoriProjectContextStore,
)
from automation_studio.koyori_project_manifest import (
    create_koyori_project_manifest,
    load_koyori_project_manifest,
)


KOYORI_PROJECT_HOME_SCHEMA = "koyori_project_home_state_v0_1"
KOYORI_PROJECT_HOME_CONTRACT = (
    "local_consumer_recent_project_location_hints_and_active_project_selection_"
    "over_existing_pjf1_pjf2_pjf5_truth_new_project_composes_existing_stores_"
    "no_second_asset_truth_no_execution_no_runtimeplan_no_runner_no_capture_no_"
    "input_no_model_approval_no_learning_promotion_no_backend_select_v0_1"
)
KOYORI_PROJECT_HOME_FORMAT_VERSION = 1
KOYORI_PROJECT_HOME_FILENAME = "koyori_project_home.json"
DEFAULT_RECENT_PROJECT_LIMIT = 12

RECENT_AVAILABLE = "AVAILABLE"
RECENT_MISSING = "MISSING"
RECENT_INVALID = "INVALID"


class KoyoriProjectHomeError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _local_path_text(value: str | Path) -> str:
    return Path(value).expanduser().resolve(strict=False).as_posix()


def _validate_project_id(value: Any) -> str:
    text = _stable_text(value)
    if not text.startswith("kproj_") or len(text) != 38:
        raise KoyoriProjectHomeError(
            f"KOYORI_PROJECT_HOME_PROJECT_ID_INVALID:{text}"
        )
    suffix = text[6:]
    if any(ch not in "0123456789abcdef" for ch in suffix):
        raise KoyoriProjectHomeError(
            f"KOYORI_PROJECT_HOME_PROJECT_ID_INVALID:{text}"
        )
    return text


@dataclass(frozen=True, slots=True)
class KoyoriProjectHomeEntry:
    project_id: str
    display_name: str
    manifest_path: str
    last_opened_at_ms: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "project_id", _validate_project_id(self.project_id))
        name = _stable_text(self.display_name)
        if not name:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_DISPLAY_NAME_REQUIRED"
            )
        if len(name) > 256:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_DISPLAY_NAME_TOO_LONG"
            )
        object.__setattr__(self, "display_name", name)
        path = _stable_text(self.manifest_path)
        if not path:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_MANIFEST_PATH_REQUIRED"
            )
        object.__setattr__(self, "manifest_path", _local_path_text(path))
        if (
            isinstance(self.last_opened_at_ms, bool)
            or not isinstance(self.last_opened_at_ms, int)
            or self.last_opened_at_ms < 0
        ):
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_LAST_OPENED_INVALID"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "display_name": self.display_name,
            "manifest_path": self.manifest_path,
            "last_opened_at_ms": int(self.last_opened_at_ms),
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "KoyoriProjectHomeEntry":
        if not isinstance(payload, dict):
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_ENTRY_OBJECT_REQUIRED"
            )
        required = {
            "project_id",
            "display_name",
            "manifest_path",
            "last_opened_at_ms",
        }
        extras = sorted(set(payload) - required)
        if extras:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_ENTRY_ADDITIONAL_FIELD:" + ",".join(extras)
            )
        missing = sorted(required - set(payload))
        if missing:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_ENTRY_REQUIRED_FIELD_MISSING:"
                + ",".join(missing)
            )
        return cls(
            project_id=payload["project_id"],
            display_name=payload["display_name"],
            manifest_path=payload["manifest_path"],
            last_opened_at_ms=payload["last_opened_at_ms"],
        )


@dataclass(frozen=True, slots=True)
class KoyoriProjectHomeState:
    home_revision: int = 0
    active_project_id: str = ""
    entries: tuple[KoyoriProjectHomeEntry, ...] = ()
    schema: str = KOYORI_PROJECT_HOME_SCHEMA
    contract: str = KOYORI_PROJECT_HOME_CONTRACT
    format_version: int = KOYORI_PROJECT_HOME_FORMAT_VERSION

    def __post_init__(self) -> None:
        if self.schema != KOYORI_PROJECT_HOME_SCHEMA:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_SCHEMA_UNSUPPORTED"
            )
        if self.contract != KOYORI_PROJECT_HOME_CONTRACT:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_CONTRACT_UNSUPPORTED"
            )
        if self.format_version != KOYORI_PROJECT_HOME_FORMAT_VERSION:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_FORMAT_UNSUPPORTED"
            )
        if (
            isinstance(self.home_revision, bool)
            or not isinstance(self.home_revision, int)
            or self.home_revision < 0
        ):
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_REVISION_INVALID"
            )
        active = _stable_text(self.active_project_id)
        if active:
            active = _validate_project_id(active)
        object.__setattr__(self, "active_project_id", active)
        entries = tuple(self.entries)
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, KoyoriProjectHomeEntry):
                raise KoyoriProjectHomeError(
                    "KOYORI_PROJECT_HOME_ENTRY_REQUIRED"
                )
            if entry.project_id in seen:
                raise KoyoriProjectHomeError(
                    "KOYORI_PROJECT_HOME_PROJECT_ID_DUPLICATE"
                )
            seen.add(entry.project_id)
        if active and active not in seen:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_ACTIVE_PROJECT_NOT_INDEXED"
            )
        object.__setattr__(self, "entries", entries)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "format_version": int(self.format_version),
            "home_revision": int(self.home_revision),
            "active_project_id": self.active_project_id,
            "entries": [item.to_dict() for item in self.entries],
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "KoyoriProjectHomeState":
        if not isinstance(payload, dict):
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_STATE_OBJECT_REQUIRED"
            )
        required = {
            "schema",
            "contract",
            "format_version",
            "home_revision",
            "active_project_id",
            "entries",
        }
        extras = sorted(set(payload) - required)
        if extras:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_STATE_ADDITIONAL_FIELD:" + ",".join(extras)
            )
        missing = sorted(required - set(payload))
        if missing:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_STATE_REQUIRED_FIELD_MISSING:"
                + ",".join(missing)
            )
        entries_raw = payload["entries"]
        if not isinstance(entries_raw, list):
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_ENTRIES_ARRAY_REQUIRED"
            )
        return cls(
            schema=payload["schema"],
            contract=payload["contract"],
            format_version=payload["format_version"],
            home_revision=payload["home_revision"],
            active_project_id=payload["active_project_id"],
            entries=tuple(
                KoyoriProjectHomeEntry.from_dict(item)
                for item in entries_raw
            ),
        )


@dataclass(frozen=True, slots=True)
class KoyoriProjectHomeProject:
    project_id: str
    display_name: str
    manifest_path: str
    project_root: str
    manifest_revision: int
    asset_index_revision: int
    asset_count: int
    relationship_count: int
    context_revision: int
    context_selection_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "display_name": self.display_name,
            "manifest_path": self.manifest_path,
            "project_root": self.project_root,
            "manifest_revision": int(self.manifest_revision),
            "asset_index_revision": int(self.asset_index_revision),
            "asset_count": int(self.asset_count),
            "relationship_count": int(self.relationship_count),
            "context_revision": int(self.context_revision),
            "context_selection_count": int(self.context_selection_count),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectHomeRecent:
    entry: KoyoriProjectHomeEntry
    status: str
    reason: str = ""

    @property
    def available(self) -> bool:
        return self.status == RECENT_AVAILABLE

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.entry.to_dict(),
            "status": self.status,
            "available": self.available,
            "reason": self.reason,
        }


class KoyoriProjectHomeStore:
    def __init__(
        self,
        state_dir: str | Path,
        *,
        recent_limit: int = DEFAULT_RECENT_PROJECT_LIMIT,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self.state_dir = Path(state_dir).expanduser().resolve(strict=False)
        self.path = self.state_dir / KOYORI_PROJECT_HOME_FILENAME
        self._lock_path = self.state_dir / f".{KOYORI_PROJECT_HOME_FILENAME}.lock"
        self.recent_limit = max(1, min(100, int(recent_limit)))
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._thread_lock = threading.RLock()

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.state_dir.mkdir(parents=True, exist_ok=True)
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

    def _load_unlocked(self) -> KoyoriProjectHomeState:
        if not self.path.is_file():
            return KoyoriProjectHomeState()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise KoyoriProjectHomeError(
                f"KOYORI_PROJECT_HOME_READ_FAILED:{type(exc).__name__}:{exc}"
            ) from exc
        return KoyoriProjectHomeState.from_dict(payload)

    def load(self, *, read_only: bool = False) -> KoyoriProjectHomeState:
        with self._thread_lock:
            with (nullcontext() if read_only else self._exclusive_file_lock()):
                return self._load_unlocked()

    def _atomic_write_unlocked(self, state: KoyoriProjectHomeState) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        text = (
            json.dumps(
                state.to_dict(),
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
                dir=self.state_dir,
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            temporary = None
            try:
                directory_fd = os.open(self.state_dir, os.O_RDONLY)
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

    def inspect_project(
        self,
        project_manifest_path: str | Path,
    ) -> KoyoriProjectHomeProject:
        manifest = load_koyori_project_manifest(project_manifest_path)
        index_document = KoyoriProjectAssetIndexStore(manifest).load()
        context = KoyoriProjectContextStore(manifest).load()
        return KoyoriProjectHomeProject(
            project_id=manifest.manifest.project_id,
            display_name=manifest.manifest.display_name,
            manifest_path=manifest.manifest_path.as_posix(),
            project_root=manifest.project_root.as_posix(),
            manifest_revision=manifest.manifest.manifest_revision,
            asset_index_revision=index_document.index.index_revision,
            asset_count=len(index_document.index.assets),
            relationship_count=len(index_document.index.relationships),
            context_revision=context.context_revision,
            context_selection_count=len(context.selections),
        )

    def _record_project_unlocked(
        self,
        project: KoyoriProjectHomeProject,
    ) -> KoyoriProjectHomeState:
        current = self._load_unlocked()
        timestamp = int(self._now_ms())
        entry = KoyoriProjectHomeEntry(
            project_id=project.project_id,
            display_name=project.display_name,
            manifest_path=project.manifest_path,
            last_opened_at_ms=timestamp,
        )
        remaining = [
            item
            for item in current.entries
            if item.project_id != project.project_id
        ]
        ordered = [entry, *remaining]
        ordered.sort(
            key=lambda item: (
                -int(item.last_opened_at_ms),
                item.project_id,
            )
        )
        ordered = ordered[: self.recent_limit]
        state = KoyoriProjectHomeState(
            home_revision=current.home_revision + 1,
            active_project_id=project.project_id,
            entries=tuple(ordered),
        )
        self._atomic_write_unlocked(state)
        return state

    def open_project(
        self,
        project_manifest_path: str | Path,
        *,
        expected_revision: int | None = None,
        expected_project_id: str | None = None,
    ) -> KoyoriProjectHomeProject:
        project = self.inspect_project(project_manifest_path)
        if expected_project_id is not None and project.project_id != expected_project_id:
            raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_PROJECT_ID_MISMATCH")
        with self._thread_lock:
            with self._exclusive_file_lock():
                if expected_revision is not None:
                    if self._load_unlocked().home_revision != expected_revision:
                        raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_REVISION_CONFLICT")
                self._record_project_unlocked(project)
        return project

    def inspect_recent_project(
        self, project_id: str, *, expected_manifest_path: str | Path,
    ) -> KoyoriProjectHomeProject:
        """Resolve a saved recent locator, never a caller-supplied folder command."""
        state = self.load()
        entry = next((item for item in state.entries if item.project_id == project_id), None)
        if entry is None or entry.manifest_path != _local_path_text(expected_manifest_path):
            raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_RECENT_CHANGED")
        project = self.inspect_project(entry.manifest_path)
        if project.project_id != entry.project_id:
            raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_PROJECT_ID_MISMATCH")
        return project

    def remove_recent_project(
        self, project_id: str, *, expected_revision: int,
        expected_manifest_path: str | Path, close_active_project: bool = False,
    ) -> KoyoriProjectHomeState:
        """Remove one local hint; explicit active closure never deletes Project files."""
        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                if current.home_revision != expected_revision:
                    raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_REVISION_CONFLICT")
                entry = next((item for item in current.entries if item.project_id == project_id), None)
                if entry is None or entry.manifest_path != _local_path_text(expected_manifest_path):
                    raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_RECENT_CHANGED")
                active = current.active_project_id == project_id
                if active and not close_active_project:
                    raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_ACTIVE_PROJECT_CLOSE_REQUIRED")
                state = KoyoriProjectHomeState(
                    home_revision=current.home_revision + 1,
                    active_project_id="" if active else current.active_project_id,
                    entries=tuple(item for item in current.entries if item.project_id != project_id),
                )
                self._atomic_write_unlocked(state)
                return state

    def register_existing_project(
        self,
        project_manifest_or_root: str | Path,
    ) -> KoyoriProjectHomeProject:
        """Register an already-existing PJF Project; never copy/unpack assets."""

        return self.open_project(project_manifest_or_root)

    def validate_new_project_root(self, project_root: str | Path) -> Path:
        """Read-only preflight; creation rechecks after any user interaction."""

        root = Path(project_root).expanduser().resolve(strict=False)
        if root.exists():
            if not root.is_dir():
                raise KoyoriProjectHomeError(
                    f"KOYORI_PROJECT_HOME_NEW_ROOT_NOT_DIRECTORY:{root}"
                )
            if any(root.iterdir()):
                raise KoyoriProjectHomeError(
                    f"KOYORI_PROJECT_HOME_NEW_ROOT_NOT_EMPTY:{root}"
                )
        return root

    def create_project(
        self,
        project_root: str | Path,
        *,
        display_name: str,
    ) -> KoyoriProjectHomeProject:
        root = self.validate_new_project_root(project_root)
        existed_before = root.exists()
        try:
            manifest = create_koyori_project_manifest(
                root,
                display_name=display_name,
            )
            KoyoriProjectAssetIndexStore(manifest).create()
            KoyoriProjectContextStore(manifest).create()
            project = self.inspect_project(manifest.manifest_path)
        except Exception:
            if root.exists():
                try:
                    shutil.rmtree(root)
                except OSError:
                    pass
            if existed_before:
                try:
                    root.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
            raise

        with self._thread_lock:
            with self._exclusive_file_lock():
                self._record_project_unlocked(project)
        return project

    def continue_project(self) -> KoyoriProjectHomeProject:
        state = self.load()
        if not state.active_project_id:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_NO_ACTIVE_PROJECT"
            )
        entry = next(
            (
                item
                for item in state.entries
                if item.project_id == state.active_project_id
            ),
            None,
        )
        if entry is None:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_ACTIVE_PROJECT_NOT_INDEXED"
            )
        try:
            project = self.inspect_project(entry.manifest_path)
        except Exception as exc:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_ACTIVE_PROJECT_UNAVAILABLE:"
                f"{type(exc).__name__}:{exc}"
            ) from exc
        if project.project_id != entry.project_id:
            raise KoyoriProjectHomeError(
                "KOYORI_PROJECT_HOME_ACTIVE_PROJECT_ID_MISMATCH"
            )
        with self._thread_lock:
            with self._exclusive_file_lock():
                self._record_project_unlocked(project)
        return project

    def clear_active_project(self, *, expected_revision: int) -> KoyoriProjectHomeState:
        """Remember explicit projectless Home selection; preserve all recents."""
        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                if current.home_revision != expected_revision:
                    raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_REVISION_CONFLICT")
                if not current.active_project_id:
                    return current
                state = KoyoriProjectHomeState(
                    home_revision=current.home_revision + 1,
                    active_project_id="",
                    entries=current.entries,
                )
                self._atomic_write_unlocked(state)
                return state

    def recent_projects(self) -> tuple[KoyoriProjectHomeRecent, ...]:
        state = self.load()
        rows: list[KoyoriProjectHomeRecent] = []
        for entry in state.entries:
            manifest_path = Path(entry.manifest_path)
            if not manifest_path.is_file():
                rows.append(
                    KoyoriProjectHomeRecent(
                        entry=entry,
                        status=RECENT_MISSING,
                        reason="PROJECT_MANIFEST_NOT_FOUND",
                    )
                )
                continue
            try:
                project = self.inspect_project(manifest_path)
            except Exception as exc:
                rows.append(
                    KoyoriProjectHomeRecent(
                        entry=entry,
                        status=RECENT_INVALID,
                        reason=f"{type(exc).__name__}:{exc}",
                    )
                )
                continue
            if project.project_id != entry.project_id:
                rows.append(
                    KoyoriProjectHomeRecent(
                        entry=entry,
                        status=RECENT_INVALID,
                        reason="PROJECT_ID_MISMATCH",
                    )
                )
                continue
            rows.append(
                KoyoriProjectHomeRecent(
                    entry=entry,
                    status=RECENT_AVAILABLE,
                )
            )
        return tuple(rows)


def project_home_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "recent_project_location_hint_authority": True,
        "new_project_composition_authority": True,
        "project_manifest_semantic_authority": False,
        "asset_index_semantic_authority": False,
        "project_context_semantic_authority": False,
        "asset_payload_mutation_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }


__all__ = [
    "DEFAULT_RECENT_PROJECT_LIMIT",
    "KOYORI_PROJECT_HOME_CONTRACT",
    "KOYORI_PROJECT_HOME_FILENAME",
    "KOYORI_PROJECT_HOME_FORMAT_VERSION",
    "KOYORI_PROJECT_HOME_SCHEMA",
    "KoyoriProjectHomeEntry",
    "KoyoriProjectHomeError",
    "KoyoriProjectHomeProject",
    "KoyoriProjectHomeRecent",
    "KoyoriProjectHomeState",
    "KoyoriProjectHomeStore",
    "RECENT_AVAILABLE",
    "RECENT_INVALID",
    "RECENT_MISSING",
    "project_home_authority_facts",
]
