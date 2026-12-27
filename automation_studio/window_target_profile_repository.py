from __future__ import annotations

"""Durable profile store for product-level external window target identity.

This repository stores recognition descriptors only.  It deliberately cannot store
or restore HWND/PID/geometry/focus/generation/runtime lease state and has no Runner,
Capture, Input, Learning, or process-launch authority.
"""

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Iterator, Mapping


WINDOW_TARGET_ROOT_ENV = "AUTOMATION_STUDIO_WINDOW_TARGET_ROOT"
AUTOMATION_STUDIO_DATA_ROOT_ENV = "AUTOMATION_STUDIO_DATA_ROOT"
WINDOW_TARGET_PROFILE_REPOSITORY_SCHEMA = "window_target_profile_repository_v0_1"
WINDOW_TARGET_PROFILE_REPOSITORY_CONTRACT = (
    "durable_window_recognition_profiles_only_atomic_fsync_cross_process_lock_cas_"
    "no_runtime_handle_no_runner_no_capture_no_input_v0_1"
)
WINDOW_TARGET_PROFILE_STATE_SCHEMA = "window_target_profile_state_v0_1"
WINDOW_TARGET_PROFILE_STATE_CONTRACT = (
    "profile_identity_only_revisioned_state_never_persists_active_binding_or_runtime_lease_v0_1"
)


class WindowTargetProfileRepositoryError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _state_hash(payload: Mapping[str, Any]) -> str:
    canonical = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return "sha256:" + sha256(_canonical_json(canonical).encode("utf-8")).hexdigest()


def default_window_target_root() -> Path:
    explicit = _stable_text(os.environ.get(WINDOW_TARGET_ROOT_ENV))
    if explicit:
        return Path(explicit).expanduser().resolve(strict=False)

    data_root = _stable_text(os.environ.get(AUTOMATION_STUDIO_DATA_ROOT_ENV))
    if data_root:
        return Path(data_root).expanduser().resolve(strict=False) / "window_targets"

    if os.name == "nt":
        local = _stable_text(os.environ.get("LOCALAPPDATA"))
        base = (
            Path(local).expanduser().resolve(strict=False)
            if local
            else (Path.home() / "AppData" / "Local").resolve(strict=False)
        )
        return base / "AutomationStudio" / "window_targets"

    xdg = _stable_text(os.environ.get("XDG_STATE_HOME"))
    base = (
        Path(xdg).expanduser().resolve(strict=False)
        if xdg
        else (Path.home() / ".local" / "state").resolve(strict=False)
    )
    return base / "automation_studio" / "window_targets"


def default_window_target_profile_path() -> Path:
    return default_window_target_root() / "profiles.json"


class WindowTargetProfileRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or default_window_target_profile_path()).expanduser().resolve(strict=False)
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._thread_lock = threading.RLock()

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": WINDOW_TARGET_PROFILE_REPOSITORY_SCHEMA,
            "contract": WINDOW_TARGET_PROFILE_REPOSITORY_CONTRACT,
            "path": self.path.as_posix(),
            "relocatable": True,
            "stores_profiles": True,
            "stores_active_binding": False,
            "stores_runtime_lease": False,
            "stores_hwnd": False,
            "stores_pid": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "learning_authority": False,
        }

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        state = {
            "schema": WINDOW_TARGET_PROFILE_STATE_SCHEMA,
            "contract": WINDOW_TARGET_PROFILE_STATE_CONTRACT,
            "revision": 0,
            "profiles": [],
            "state_hash": "",
        }
        state["state_hash"] = _state_hash(state)
        return state

    @staticmethod
    def _validate_state(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise WindowTargetProfileRepositoryError("WINDOW_TARGET_PROFILE_STATE_OBJECT_REQUIRED")
        state = deepcopy(dict(raw))
        if _stable_text(state.get("schema")) != WINDOW_TARGET_PROFILE_STATE_SCHEMA:
            raise WindowTargetProfileRepositoryError("WINDOW_TARGET_PROFILE_STATE_SCHEMA_INVALID")
        if _stable_text(state.get("contract")) != WINDOW_TARGET_PROFILE_STATE_CONTRACT:
            raise WindowTargetProfileRepositoryError("WINDOW_TARGET_PROFILE_STATE_CONTRACT_INVALID")
        revision = state.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise WindowTargetProfileRepositoryError("WINDOW_TARGET_PROFILE_STATE_REVISION_INVALID")
        profiles = state.get("profiles")
        if not isinstance(profiles, list) or any(not isinstance(item, Mapping) for item in profiles):
            raise WindowTargetProfileRepositoryError("WINDOW_TARGET_PROFILE_STATE_PROFILES_INVALID")
        if _stable_text(state.get("state_hash")) != _state_hash(state):
            raise WindowTargetProfileRepositoryError("WINDOW_TARGET_PROFILE_STATE_HASH_MISMATCH")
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
            raise WindowTargetProfileRepositoryError(
                f"WINDOW_TARGET_PROFILE_STATE_READ_FAILED:{type(exc).__name__}:{exc}"
            ) from exc
        return self._validate_state(raw)

    def load(self) -> dict[str, Any]:
        with self._thread_lock:
            if not self.path.exists():
                return self._empty_state()
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def compare_and_swap(self, state: Mapping[str, Any], *, expected_revision: int) -> dict[str, Any]:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise WindowTargetProfileRepositoryError("WINDOW_TARGET_PROFILE_EXPECTED_REVISION_INVALID")
        target = deepcopy(dict(state))
        if int(target.get("revision", -1)) != expected_revision + 1:
            raise WindowTargetProfileRepositoryError("WINDOW_TARGET_PROFILE_TARGET_REVISION_INVALID")
        target["schema"] = WINDOW_TARGET_PROFILE_STATE_SCHEMA
        target["contract"] = WINDOW_TARGET_PROFILE_STATE_CONTRACT
        target["state_hash"] = ""
        target["state_hash"] = _state_hash(target)
        target = self._validate_state(target)

        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                observed = int(current["revision"])
                if observed != expected_revision:
                    raise WindowTargetProfileRepositoryError(
                        f"WINDOW_TARGET_PROFILE_REVISION_CONFLICT:expected={expected_revision}:observed={observed}"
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
    "WINDOW_TARGET_ROOT_ENV",
    "AUTOMATION_STUDIO_DATA_ROOT_ENV",
    "WINDOW_TARGET_PROFILE_REPOSITORY_SCHEMA",
    "WINDOW_TARGET_PROFILE_REPOSITORY_CONTRACT",
    "WINDOW_TARGET_PROFILE_STATE_SCHEMA",
    "WINDOW_TARGET_PROFILE_STATE_CONTRACT",
    "WindowTargetProfileRepositoryError",
    "WindowTargetProfileRepository",
    "default_window_target_root",
    "default_window_target_profile_path",
]
