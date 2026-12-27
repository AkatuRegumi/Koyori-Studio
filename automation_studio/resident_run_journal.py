from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import logging
import os
import sqlite3
from pathlib import Path
import threading
import uuid
from typing import Any, Mapping
from automation_studio.background_work_diagnostics import observe_background_work

RESIDENT_RUN_JOURNAL_SCHEMA = "resident_run_journal_v0_1"
RESIDENT_RUN_JOURNAL_CONTRACT = (
    "durable_host_epoch_nonterminal_run_restart_terminalization_without_runtime_resume_v0_1"
)
RESIDENT_RUN_JOURNAL_ENV = "AUTOMATION_STUDIO_RESIDENT_STATE_DIR"
ABORTED_HOST_RESTART = "ABORTED_HOST_RESTART"
HOST_RESTART_INPUT_SAFETY_UNCERTAIN = "HOST_RESTART_INPUT_SAFETY_UNCERTAIN"
_SQLITE_HEADER = b"SQLite format 3\x00"
_RECLAIM_PAGES = 256
_LOGGER = logging.getLogger(__name__)


class ResidentRunJournalError(RuntimeError):
    pass


def os_process_identity_alive(pid: int, started_at_ms: int) -> bool | None:
    """OS evidence only; access denied or error returns None (UNKNOWN)."""
    pid = int(pid or 0)
    started_at_ms = int(started_at_ms or 0)
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel.WaitForSingleObject.restype = wintypes.DWORD
            kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            kernel.GetProcessTimes.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel.CloseHandle.restype = wintypes.BOOL
            handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)
            if not handle:
                return False if ctypes.get_last_error() == 87 else None
            try:
                state = kernel.WaitForSingleObject(handle, 0)
                if state == 0:
                    return False
                if state != 258:
                    return None
                times = [wintypes.FILETIME() for _ in range(4)]
                if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                    return None
                created_ms = (
                    ((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime) / 10000
                    - 11644473600000
                )
                return not (started_at_ms > 0 and created_ms > started_at_ms)
            finally:
                kernel.CloseHandle(handle)
        import psutil

        process = psutil.Process(pid)
        if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
            return False
        return not (started_at_ms > 0 and process.create_time() * 1000 > started_at_ms)
    except (ProcessLookupError,):
        return False
    except ImportError:
        return None
    except Exception as exc:
        if type(exc).__name__ == "NoSuchProcess":
            return False
        return None


def blueprint_document_sha256(project: Any) -> str:
    """Saved-document content identity, independent of a snapshot's filename."""
    return "sha256:" + sha256(json.dumps(project.to_dict(), ensure_ascii=False,
        sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ResidentStartupReconciliation:
    previous_host_epoch: str = ""
    previous_host_unclean: bool = False
    recovered_run_id: str = ""
    recovered_terminal_reason: str = ""
    input_safety_uncertain: bool = False
    safety_blocked: bool = False
    safety_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "previous_host_epoch": str(self.previous_host_epoch),
            "previous_host_unclean": bool(self.previous_host_unclean),
            "recovered_run_id": str(self.recovered_run_id),
            "recovered_terminal_reason": str(self.recovered_terminal_reason),
            "input_safety_uncertain": bool(self.input_safety_uncertain),
            "safety_blocked": bool(self.safety_blocked),
            "safety_reason": str(self.safety_reason),
            "runtime_resume_attempted": False,
            "authorization_restored": False,
            "input_ownership_restored": False,
            "framelease_restored": False,
        }


def default_resident_run_journal_path() -> Path | None:
    """Return the configured durable journal path without hard-coding a drive.

    Phase 15C intentionally does not force resident state into ``LOCALAPPDATA``
    or any particular Windows drive. Users/products may point the state root at
    another disk through ``AUTOMATION_STUDIO_RESIDENT_STATE_DIR``.
    """

    root = str(os.environ.get(RESIDENT_RUN_JOURNAL_ENV, "") or "").strip()
    if not root:
        return None
    return Path(root).expanduser() / "resident_run_journal.json"


class ResidentRunJournalRepository:
    def __init__(self, path: str | Path, *, history_retention: int = 64) -> None:
        self.path = Path(path).expanduser().resolve(strict=False)
        self.history_retention = max(8, int(history_retention or 8))
        self._lock = threading.RLock()
        self._event_connection: sqlite3.Connection | None = None
        self._unindexed_terminal_unknown_cache: dict[tuple[int, int, int, str, int], tuple[bool, bool]] = {}

    def _empty(self) -> dict[str, Any]:
        return {
            "schema": RESIDENT_RUN_JOURNAL_SCHEMA,
            "contract": RESIDENT_RUN_JOURNAL_CONTRACT,
            "revision": 0,
            "current_host": {},
            "active_run": {},
            "last_reconciliation": {},
            "safety": {
                "blocked": False,
                "reason": "",
                "run_id": "",
                "input_safety_uncertain": False,
            },
            "history": [],
        }

    def read(self) -> dict[str, Any]:
        with self._lock:
            if not self.path.exists():
                return self._empty()
            try:
                # Keep one handle across legacy detection/read so an atomic
                # upgrade cannot mix an old header with new database bytes.
                with self.path.open("rb") as stream:
                    prefix = stream.read(16)
                    legacy = None if prefix == _SQLITE_HEADER else prefix + stream.read()
                if legacy is None:
                    with self._database() as connection:
                        connection.execute("BEGIN")
                        raw = self._database_snapshot(connection)
                else:
                    # Read-only access never upgrades an existing user's JSON.
                    raw = json.loads(legacy)
            except Exception as exc:
                raise ResidentRunJournalError(
                    f"RESIDENT_RUN_JOURNAL_READ_FAILED:{type(exc).__name__}:{exc}"
                ) from exc
            if not isinstance(raw, dict):
                raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_NOT_OBJECT")
            if str(raw.get("schema", "") or "") != RESIDENT_RUN_JOURNAL_SCHEMA:
                raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_SCHEMA_INVALID")
            if str(raw.get("contract", "") or "") != RESIDENT_RUN_JOURNAL_CONTRACT:
                raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_CONTRACT_INVALID")
            # json.loads already owns a fresh tree. No repository state aliases
            # this result; copying the entire retained history again is redundant.
            return raw

    def _is_database(self) -> bool:
        if not self.path.exists():
            return False
        with self.path.open("rb") as stream:
            return stream.read(16) == _SQLITE_HEADER

    @contextmanager
    def _database(self, path: Path | None = None, *, for_events: bool = False):
        # SQLite owns rollback, sync and transaction recovery. No application
        # queue/cache or second writer; the existing OS writer lock still applies.
        # The RLock serializes a Run's event connection across its worker and
        # cleanup thread. Each event still commits before returning.
        if for_events:
            if self._event_connection is None:
                self._event_connection = sqlite3.connect(self.path, check_same_thread=False)
                self._event_connection.execute("PRAGMA synchronous=EXTRA")
            connection = self._event_connection
        else:
            connection = sqlite3.connect(path or self.path)
            connection.execute("PRAGMA synchronous=EXTRA")
        try:
            with connection:
                yield connection
        finally:
            if not for_events:
                connection.close()

    def _close_event_connection(self) -> None:
        if self._event_connection is not None:
            self._event_connection.close()
            self._event_connection = None

    @staticmethod
    def _encode(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

    @classmethod
    def _ensure_continuity_index(cls, connection) -> None:
        connection.execute(
            f"CREATE INDEX IF NOT EXISTS {cls._CONTINUITY_INDEX_NAME} "
            f"ON steps(run_id,ordinal) WHERE {cls._SQL_CONTINUITY_CANDIDATE}"
        )

    @classmethod
    def _create_database(cls, connection) -> None:
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
        connection.execute("PRAGMA user_version=1")
        connection.execute("CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL, active_id INTEGER)")
        connection.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, position INTEGER, has_steps INTEGER NOT NULL, identity TEXT NOT NULL, payload TEXT NOT NULL)")
        connection.execute("CREATE TABLE steps (run_id INTEGER NOT NULL, ordinal INTEGER NOT NULL, tick INTEGER, node TEXT, payload TEXT NOT NULL, PRIMARY KEY(run_id,ordinal))")
        connection.execute("CREATE INDEX step_identity ON steps(run_id,tick,node,ordinal)")
        cls._ensure_continuity_index(connection)

    @staticmethod
    def _reclaim_pruned_pages(connection: sqlite3.Connection) -> None:
        if connection.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
            return
        freelist = int(connection.execute("PRAGMA freelist_count").fetchone()[0] or 0)
        if freelist >= _RECLAIM_PAGES:
            # Drain large post-long-run freelist bloat proportionally while remaining bounded per run.
            reclaim_budget = min(freelist, max(_RECLAIM_PAGES, min(4096, freelist // 4)))
            # Retention and terminal truth must be durable even if maintenance fails.
            connection.commit()
            try:
                # sqlite3.execute() steps this rowless pragma once. sqlite3_exec
                # (via executescript) drains it through the requested page limit.
                connection.executescript(f"PRAGMA incremental_vacuum({reclaim_budget});")
            except sqlite3.Error:
                _LOGGER.warning("Run journal incremental page reclaim failed", exc_info=True)

    def compact_database(self) -> dict[str, Any]:
        """Reclaim space while the caller holds the journal's process writer lease."""
        with self._lock:
            if not self._is_database():
                return {"ok": False, "error_code": "RESIDENT_RUN_JOURNAL_SQLITE_REQUIRED"}
            self._close_event_connection()
            with self._database() as connection:
                active_id = connection.execute("SELECT active_id FROM state WHERE id=1").fetchone()[0]
                if active_id is not None:
                    return {"ok": False, "error_code": "RESIDENT_RUN_JOURNAL_ACTIVE_RUN_PRESENT"}
                bytes_before = self.path.stat().st_size
                freelist_before = connection.execute("PRAGMA freelist_count").fetchone()[0]
                if connection.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
                    connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
                    connection.execute("VACUUM")
                elif freelist_before:
                    connection.executescript("PRAGMA incremental_vacuum;")
                freelist_after = connection.execute("PRAGMA freelist_count").fetchone()[0]
            self.read()
            return {"ok": True, "bytes_before": bytes_before, "bytes_after": self.path.stat().st_size,
                    "freelist_before": freelist_before, "freelist_after": freelist_after}

    def _replace_database_snapshot(self, connection, payload: Mapping[str, Any]) -> None:
        """Cold lifecycle publication; node events use indexed row transactions."""
        connection.execute("DELETE FROM steps")
        connection.execute("DELETE FROM runs")
        active_id = None
        runs = [(position, run) for position, run in enumerate(payload["history"])]
        if payload["active_run"]:
            runs.append((None, payload["active_run"]))
        for run_id, (position, run) in enumerate(runs, 1):
            header = dict(run)
            identity = {key: header.pop(key) for key in ("run_id", "host_epoch") if key in header}
            steps = header.get("steps")
            has_steps = isinstance(steps, list)
            if has_steps:
                header.pop("steps")
            connection.execute("INSERT INTO runs VALUES (?,?,?,?,?)",
                (run_id, position, int(has_steps), self._encode(identity), self._encode(header)))
            if has_steps:
                connection.executemany("INSERT INTO steps VALUES (?,?,?,?,?)", [
                    (run_id, index, step.get("tick_index"), step.get("node_id"), self._encode(step))
                    for index, step in enumerate(steps)])
            if position is None:
                active_id = run_id
        header = {key: value for key, value in payload.items() if key not in {"history", "active_run"}}
        connection.execute("INSERT OR REPLACE INTO state VALUES (1,?,?)", (self._encode(header), active_id))

    @staticmethod
    def _database_snapshot(connection) -> dict[str, Any]:
        state, active_id = connection.execute("SELECT payload,active_id FROM state WHERE id=1").fetchone()
        payload = json.loads(state)
        payload.update(history=[], active_run={})
        for run_id, position, has_steps, identity, raw in connection.execute("SELECT id,position,has_steps,identity,payload FROM runs ORDER BY position,id"):
            run = json.loads(raw)
            run.update(json.loads(identity))
            if has_steps:
                run["steps"] = [json.loads(step[0]) for step in connection.execute(
                    "SELECT payload FROM steps WHERE run_id=? ORDER BY ordinal", (run_id,))]
            if run_id == active_id:
                payload["active_run"] = run
            else:
                payload["history"].append(run)
        return payload

    def _publish_database(self, payload: Mapping[str, Any]) -> None:
        """One-time atomic publication; legacy bytes are evidence, never fallback."""
        token = uuid.uuid4().hex
        if self.path.exists():
            original = self.path.read_bytes()
            backup = self.path.with_name(f"{self.path.name}.legacy-{token}.json")
            temporary_backup = backup.with_suffix(".tmp")
            with temporary_backup.open("xb") as stream:
                stream.write(original)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_backup, backup)
        temporary = self.path.with_name(f".{self.path.name}.migration-{token}.sqlite")
        with self._database(temporary) as connection:
            self._create_database(connection)
            self._replace_database_snapshot(connection, payload)
        with self._database(temporary) as connection:
            if self._database_snapshot(connection) != payload:
                raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_MIGRATION_CONTENT_MISMATCH")
        # A failed/interrupted migration leaves the old authority intact and
        # retains its backup/temp artifacts; readers never select those files.
        os.replace(temporary, self.path)

    def _write_locked(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        target = self.path
        target.parent.mkdir(parents=True, exist_ok=True)
        # Mutators pass their freshly read tree. Only top-level publication
        # fields change here; nested caller inputs are detached by the mutators.
        normalized = dict(payload)
        normalized["schema"] = RESIDENT_RUN_JOURNAL_SCHEMA
        normalized["contract"] = RESIDENT_RUN_JOURNAL_CONTRACT
        normalized["revision"] = int(normalized.get("revision", 0) or 0) + 1
        history = list(normalized.get("history", []) or [])[-self.history_retention :]
        normalized["history"] = history

        try:
            if self._is_database():
                with self._database() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    self._replace_database_snapshot(connection, normalized)
            else:
                self._publish_database(normalized)
        except Exception as exc:
            raise ResidentRunJournalError(
                f"RESIDENT_RUN_JOURNAL_WRITE_FAILED:{type(exc).__name__}:{exc}"
            ) from exc
        return normalized

    def begin_host_epoch(
        self,
        *,
        host_epoch: str,
        host_id: str,
        process_id: int,
        started_at_ms: int,
    ) -> ResidentStartupReconciliation:
        with self._lock:
            self._close_event_connection()
            if self._is_database():
                try:
                    with self._database() as connection:
                        self._ensure_continuity_index(connection)
                        connection.execute("BEGIN IMMEDIATE")
                        raw, active_id = connection.execute(
                            "SELECT payload,active_id FROM state WHERE id=1"
                        ).fetchone()
                        payload = json.loads(raw)
                        previous_host = dict(payload.get("current_host", {}) or {})
                        safety = dict(payload.get("safety", {}) or {})
                        previous_epoch = str(previous_host.get("host_epoch", "") or "")
                        previous_unclean = bool(previous_host) and not bool(
                            previous_host.get("shutdown_confirmed", False)
                        )
                        row = (
                            connection.execute(
                                "SELECT identity,payload FROM runs WHERE id=?",
                                (active_id,),
                            ).fetchone()
                            if active_id is not None
                            else None
                        )
                        active_run = (
                            {**json.loads(row[1]), **json.loads(row[0])} if row else {}
                        )
                        recovered_run_id = ""
                        recovered_reason = ""
                        input_uncertain = False
                        if active_run and not bool(
                            active_run.get("terminal_confirmed", False)
                        ):
                            recovered_run_id = str(active_run.get("run_id", "") or "")
                            recovered_reason = ABORTED_HOST_RESTART
                            may_have_real_input = bool(
                                active_run.get("may_have_real_input", False)
                            )
                            input_release_confirmed = bool(
                                active_run.get(
                                    "terminal_input_release_confirmed", False
                                )
                            )
                            input_uncertain = bool(
                                may_have_real_input and not input_release_confirmed
                            )
                            recovered = {
                                **active_run,
                                "host_epoch": str(
                                    active_run.get("host_epoch", previous_epoch)
                                    or previous_epoch
                                ),
                                "run_id": recovered_run_id,
                                "execution_mode": str(
                                    active_run.get("execution_mode", "") or ""
                                ),
                                "source_blueprint_path": str(
                                    active_run.get("source_blueprint_path", "") or ""
                                ),
                                "terminal_confirmed": True,
                                "terminal_reason": ABORTED_HOST_RESTART,
                                "reconciled_at_ms": int(started_at_ms),
                                "input_safety_uncertain": input_uncertain,
                                "runtime_resume_attempted": False,
                            }
                            identity = {
                                key: recovered.pop(key)
                                for key in ("run_id", "host_epoch")
                                if key in recovered
                            }
                            position = connection.execute(
                                "SELECT COALESCE(MAX(position),-1)+1 FROM runs"
                            ).fetchone()[0]
                            connection.execute(
                                "UPDATE runs SET position=?,identity=?,payload=? WHERE id=?",
                                (
                                    position,
                                    self._encode(identity),
                                    self._encode(recovered),
                                    active_id,
                                ),
                            )
                            expired = connection.execute(
                                "SELECT id FROM runs WHERE position IS NOT NULL ORDER BY position DESC LIMIT -1 OFFSET ?",
                                (self.history_retention,),
                            ).fetchall()
                            for (expired_id,) in expired:
                                connection.execute(
                                    "DELETE FROM steps WHERE run_id=?", (expired_id,)
                                )
                                connection.execute(
                                    "DELETE FROM runs WHERE id=?", (expired_id,)
                                )
                            if input_uncertain:
                                safety = {
                                    "blocked": True,
                                    "reason": HOST_RESTART_INPUT_SAFETY_UNCERTAIN,
                                    "run_id": recovered_run_id,
                                    "host_epoch": str(recovered.get("host_epoch", previous_epoch) or previous_epoch),
                                    "previous_host_epoch": previous_epoch,
                                    "previous_host_pid": int(previous_host.get("process_id", 0) or 0),
                                    "previous_host_started_at_ms": int(previous_host.get("started_at_ms", 0) or 0),
                                    "terminal_reason": recovered_reason,
                                    "terminal_input_release_confirmed": False,
                                    "execution_mode": str(recovered.get("execution_mode", "") or ""),
                                    "source_blueprint_path": str(recovered.get("source_blueprint_path", "") or ""),
                                    "blocked_at_ms": int(started_at_ms),
                                    "input_safety_uncertain": True,
                                }
                        elif active_id is not None:
                            connection.execute(
                                "DELETE FROM steps WHERE run_id=?", (active_id,)
                            )
                            connection.execute(
                                "DELETE FROM runs WHERE id=?", (active_id,)
                            )
                        reconciliation = ResidentStartupReconciliation(
                            previous_host_epoch=previous_epoch,
                            previous_host_unclean=previous_unclean,
                            recovered_run_id=recovered_run_id,
                            recovered_terminal_reason=recovered_reason,
                            input_safety_uncertain=input_uncertain,
                            safety_blocked=bool(safety.get("blocked", False)),
                            safety_reason=str(safety.get("reason", "") or ""),
                        )
                        payload["current_host"] = {
                            "host_epoch": str(host_epoch),
                            "host_id": str(host_id),
                            "process_id": int(process_id),
                            "state": "STARTING",
                            "started_at_ms": int(started_at_ms),
                            "updated_at_ms": int(started_at_ms),
                            "shutdown_confirmed": False,
                        }
                        payload["last_reconciliation"] = reconciliation.to_dict()
                        payload["safety"] = safety
                        payload["revision"] = int(payload.get("revision", 0) or 0) + 1
                        connection.execute(
                            "UPDATE state SET payload=?,active_id=NULL WHERE id=1",
                            (self._encode(payload),),
                        )
                        if active_id is not None:
                            self._reclaim_pruned_pages(connection)
                except ResidentRunJournalError:
                    raise
                except Exception as exc:
                    raise ResidentRunJournalError(
                        f"RESIDENT_RUN_JOURNAL_WRITE_FAILED:{type(exc).__name__}:{exc}"
                    ) from exc
                return reconciliation
            payload = self.read()
            previous_host = dict(payload.get("current_host", {}) or {})
            active_run = dict(payload.get("active_run", {}) or {})
            safety = dict(payload.get("safety", {}) or {})
            previous_epoch = str(previous_host.get("host_epoch", "") or "")
            previous_unclean = bool(previous_host) and not bool(
                previous_host.get("shutdown_confirmed", False)
            )

            recovered_run_id = ""
            recovered_reason = ""
            input_uncertain = False
            if active_run and not bool(active_run.get("terminal_confirmed", False)):
                recovered_run_id = str(active_run.get("run_id", "") or "")
                recovered_reason = ABORTED_HOST_RESTART
                may_have_real_input = bool(active_run.get("may_have_real_input", False))
                input_release_confirmed = bool(
                    active_run.get("terminal_input_release_confirmed", False)
                )
                input_uncertain = bool(may_have_real_input and not input_release_confirmed)
                recovered = {**active_run,
                    "host_epoch": str(active_run.get("host_epoch", previous_epoch) or previous_epoch),
                    "run_id": recovered_run_id,
                    "execution_mode": str(active_run.get("execution_mode", "") or ""),
                    "source_blueprint_path": str(active_run.get("source_blueprint_path", "") or ""),
                    "terminal_confirmed": True,
                    "terminal_reason": ABORTED_HOST_RESTART,
                    "reconciled_at_ms": int(started_at_ms),
                    "input_safety_uncertain": input_uncertain,
                    "runtime_resume_attempted": False,
                }
                history = list(payload.get("history", []) or [])
                history.append(recovered)
                payload["history"] = history
                if input_uncertain:
                    safety = {
                        "blocked": True,
                        "reason": HOST_RESTART_INPUT_SAFETY_UNCERTAIN,
                        "run_id": recovered_run_id,
                        "host_epoch": str(recovered.get("host_epoch", previous_epoch) or previous_epoch),
                        "previous_host_epoch": previous_epoch,
                        "previous_host_pid": int(previous_host.get("process_id", 0) or 0),
                        "previous_host_started_at_ms": int(previous_host.get("started_at_ms", 0) or 0),
                        "terminal_reason": recovered_reason,
                        "terminal_input_release_confirmed": False,
                        "execution_mode": str(recovered.get("execution_mode", "") or ""),
                        "source_blueprint_path": str(recovered.get("source_blueprint_path", "") or ""),
                        "blocked_at_ms": int(started_at_ms),
                        "input_safety_uncertain": True,
                    }

            reconciliation = ResidentStartupReconciliation(
                previous_host_epoch=previous_epoch,
                previous_host_unclean=previous_unclean,
                recovered_run_id=recovered_run_id,
                recovered_terminal_reason=recovered_reason,
                input_safety_uncertain=input_uncertain,
                safety_blocked=bool(safety.get("blocked", False)),
                safety_reason=str(safety.get("reason", "") or ""),
            )
            payload["current_host"] = {
                "host_epoch": str(host_epoch),
                "host_id": str(host_id),
                "process_id": int(process_id),
                "state": "STARTING",
                "started_at_ms": int(started_at_ms),
                "updated_at_ms": int(started_at_ms),
                "shutdown_confirmed": False,
            }
            payload["active_run"] = {}
            payload["last_reconciliation"] = reconciliation.to_dict()
            payload["safety"] = safety
            self._write_locked(payload)
            return reconciliation

    def mark_host_state(
        self,
        *,
        host_epoch: str,
        state: str,
        updated_at_ms: int,
        shutdown_confirmed: bool | None = None,
        include_snapshot: bool = True,
    ) -> dict[str, Any] | None:
        with self._lock:
            if shutdown_confirmed:
                self._close_event_connection()
            if self._is_database():
                try:
                    with self._database() as connection:
                        connection.execute("BEGIN IMMEDIATE")
                        payload = json.loads(connection.execute("SELECT payload FROM state WHERE id=1").fetchone()[0])
                        current = payload["current_host"]
                        if str(current.get("host_epoch", "") or "") != str(host_epoch):
                            raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_HOST_EPOCH_MISMATCH")
                        current.update(state=str(state), updated_at_ms=int(updated_at_ms))
                        if shutdown_confirmed is not None:
                            current["shutdown_confirmed"] = bool(shutdown_confirmed)
                        payload["revision"] += 1
                        connection.execute("UPDATE state SET payload=? WHERE id=1", (self._encode(payload),))
                except ResidentRunJournalError:
                    raise
                except Exception as exc:
                    raise ResidentRunJournalError(f"RESIDENT_RUN_JOURNAL_WRITE_FAILED:{type(exc).__name__}:{exc}") from exc
                return self.read() if include_snapshot else None
            payload = self.read()
            current = dict(payload.get("current_host", {}) or {})
            if str(current.get("host_epoch", "") or "") != str(host_epoch):
                raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_HOST_EPOCH_MISMATCH")
            current["state"] = str(state)
            current["updated_at_ms"] = int(updated_at_ms)
            if shutdown_confirmed is not None:
                current["shutdown_confirmed"] = bool(shutdown_confirmed)
            payload["current_host"] = current
            snapshot = self._write_locked(payload)
            return snapshot if include_snapshot else None

    @observe_background_work("execution_prepare.journal.admit")
    def mark_run_admitted(
        self,
        *,
        host_epoch: str,
        run_id: str,
        execution_mode: str,
        source_blueprint_path: str,
        admitted_at_ms: int,
        may_have_real_input: bool,
        task_id: str = "",
        goal_ref: str = "",
        goal_revision: str = "",
        task_source: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._is_database():
                try:
                    with self._database() as connection:
                        self._ensure_continuity_index(connection)
                        connection.execute("BEGIN IMMEDIATE")
                        raw, previous_active_id = connection.execute(
                            "SELECT payload,active_id FROM state WHERE id=1"
                        ).fetchone()
                        payload = json.loads(raw)
                        current = dict(payload.get("current_host", {}) or {})
                        if str(current.get("host_epoch", "") or "") != str(host_epoch):
                            raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_HOST_EPOCH_MISMATCH")
                        if previous_active_id is not None:
                            connection.execute(
                                "DELETE FROM steps WHERE run_id=?", (previous_active_id,)
                            )
                            connection.execute(
                                "DELETE FROM runs WHERE id=?", (previous_active_id,)
                            )
                        identity = {"host_epoch": str(host_epoch), "run_id": str(run_id)}
                        header = {
                            "process_id": current.get("process_id"),
                            "host_id": current.get("host_id"),
                            "execution_mode": str(execution_mode),
                            "source_blueprint_path": str(source_blueprint_path),
                            "admitted_at_ms": int(admitted_at_ms),
                            "terminal_confirmed": False,
                            "terminal_reason": "",
                            "may_have_real_input": bool(may_have_real_input),
                            "terminal_input_release_confirmed": False,
                            "cleanup_complete": False,
                            "task_id": str(task_id or source_blueprint_path),
                            "goal_ref": str(goal_ref),
                            "goal_revision": str(goal_revision),
                            "task_source": deepcopy(dict(task_source or {})),
                        }
                        cursor = connection.execute(
                            "INSERT INTO runs(position,has_steps,identity,payload) VALUES (NULL,1,?,?)",
                            (self._encode(identity), self._encode(header)),
                        )
                        current["state"] = "RUNNING"
                        current["updated_at_ms"] = int(admitted_at_ms)
                        payload["current_host"] = current
                        payload["revision"] = int(payload.get("revision", 0) or 0) + 1
                        connection.execute(
                            "UPDATE state SET payload=?,active_id=? WHERE id=1",
                            (self._encode(payload), cursor.lastrowid),
                        )
                        return {
                            **payload,
                            "active_run": {**header, **identity, "steps": []},
                            "history": [],
                        }
                except ResidentRunJournalError:
                    raise
                except Exception as exc:
                    raise ResidentRunJournalError(
                        f"RESIDENT_RUN_JOURNAL_WRITE_FAILED:{type(exc).__name__}:{exc}"
                    ) from exc
            payload = self.read()
            current = dict(payload.get("current_host", {}) or {})
            if str(current.get("host_epoch", "") or "") != str(host_epoch):
                raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_HOST_EPOCH_MISMATCH")
            payload["active_run"] = {
                "host_epoch": str(host_epoch),
                "run_id": str(run_id),
                "process_id": current.get("process_id"),
                "host_id": current.get("host_id"),
                "execution_mode": str(execution_mode),
                "source_blueprint_path": str(source_blueprint_path),
                "admitted_at_ms": int(admitted_at_ms),
                "terminal_confirmed": False,
                "terminal_reason": "",
                "may_have_real_input": bool(may_have_real_input),
                "terminal_input_release_confirmed": False,
                "cleanup_complete": False,
                "task_id": str(task_id or source_blueprint_path),
                "goal_ref": str(goal_ref),
                "goal_revision": str(goal_revision),
                "task_source": deepcopy(dict(task_source or {})),
                "steps": [],
            }
            current["state"] = "RUNNING"
            current["updated_at_ms"] = int(admitted_at_ms)
            payload["current_host"] = current
            return self._write_locked(payload)

    def record_execution_evidence(self, *, host_epoch: str, evidence: dict[str, Any]) -> None:
        """Persist detached facts from the canonical compile / unique Runner.

        These are historical receipts, never a resumable plan or a SceneState
        provider. A write failure propagates to canonical terminal cleanup.
        """
        with self._lock:
            try:
                if self._event_connection is None and not self._is_database():
                    legacy = self.read()
                    active = legacy.get("active_run", {})
                    if active.get("host_epoch") != host_epoch or active.get("run_id") != evidence.get("run_id"):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_EVIDENCE_IDENTITY_MISMATCH")
                    self._publish_database(legacy)
                expected_identity = self._encode(
                    {"host_epoch": host_epoch, "run_id": evidence.get("run_id")}
                )
                with self._database(for_events=True) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT r.id,r.payload FROM state s JOIN runs r ON r.id=s.active_id WHERE s.id=1 AND r.identity=?",
                        (expected_identity,),
                    ).fetchone()
                    if row is None:
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_EVIDENCE_IDENTITY_MISMATCH")
                    active_id, raw_run = row
                    if evidence["event"] == "run_compiled":
                        active = json.loads(raw_run)
                        active.update(source_blueprint_sha256=evidence["source_blueprint_sha256"],
                            blueprint_document_sha256=evidence.get("blueprint_document_sha256", ""),
                            blueprint_identity=evidence["blueprint_identity"], step_definitions=evidence["steps"])
                        connection.execute("UPDATE runs SET payload=? WHERE id=?", (self._encode(active), active_id))
                    else:
                        tick, node_id = int(evidence["tick_index"]), str(evidence["node_id"])
                        existing = connection.execute(
                            "SELECT ordinal,payload FROM steps WHERE run_id=? AND tick=? AND node=? ORDER BY ordinal LIMIT 1",
                            (active_id, tick, node_id)).fetchone()
                        if existing is None:
                            ordinal = connection.execute("SELECT COALESCE(MAX(ordinal)+1,0) FROM steps WHERE run_id=?",
                                (active_id,)).fetchone()[0]
                            step = {"node_id": node_id, "tick_index": tick, "provenance": evidence.get("provenance", {})}
                        else:
                            ordinal, raw = existing
                            step = json.loads(raw)
                        for key in ("node_op", "outcome", "dispatch_envelope", "dispatch_receipt",
                                    "goal_result_feedback", "controller_task_result", "input_result", "handoff",
                                    "state_transition"):
                            if evidence.get(key) is not None:
                                step[key] = evidence[key]
                        if evidence["event"] == "default_handoff_return":
                            step["default_handoff_return"] = {key: evidence[key]
                                for key in ("outcome", "input_release_confirmed", "default_node")}
                        if evidence.get("capability_terminal_evidence") is not None:
                            step.setdefault("capability_terminal_receipts", []).append(
                                evidence["capability_terminal_evidence"])
                        step["last_event"] = evidence["event"]
                        if evidence["event"] == "node_exit":
                            step["execution_returned"] = True
                        connection.execute("INSERT OR REPLACE INTO steps VALUES (?,?,?,?,?)",
                            (active_id, ordinal, tick, node_id, self._encode(step)))
                    connection.execute("UPDATE state SET payload=json_set(payload,'$.revision',json_extract(payload,'$.revision')+1) WHERE id=1")
            except ResidentRunJournalError:
                raise
            except Exception as exc:
                raise ResidentRunJournalError(
                    f"RESIDENT_RUN_JOURNAL_WRITE_FAILED:{type(exc).__name__}:{exc}"
                ) from exc

    def mark_run_terminal(
        self,
        *,
        host_epoch: str,
        run_id: str,
        terminal_reason: str,
        terminal_at_ms: int,
        cleanup_complete: bool,
        terminal_input_release_confirmed: bool,
        canonical_receipt: dict[str, Any] | None = None,
        execution_error: str = "",
        include_snapshot: bool = True,
    ) -> dict[str, Any] | None:
        with self._lock:
            self._close_event_connection()
            try:
                if not self._is_database():
                    legacy = self.read()
                    if str(legacy.get("current_host", {}).get("host_epoch", "") or "") != str(host_epoch):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_HOST_EPOCH_MISMATCH")
                    if legacy.get("active_run") and legacy["active_run"].get("run_id") != str(run_id):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_RUN_ID_MISMATCH")
                    self._publish_database(legacy)
                with self._database() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    raw, active_id = connection.execute("SELECT payload,active_id FROM state WHERE id=1").fetchone()
                    payload = json.loads(raw)
                    current = payload["current_host"]
                    if str(current.get("host_epoch", "") or "") != str(host_epoch):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_HOST_EPOCH_MISMATCH")
                    row = connection.execute("SELECT identity,payload FROM runs WHERE id=?", (active_id,)).fetchone()
                    active = {**json.loads(row[1]), **json.loads(row[0])} if row else {}
                    if active and str(active.get("run_id", "") or "") != str(run_id):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_RUN_ID_MISMATCH")
                    terminal = {**active,
                        "host_epoch": str(host_epoch),
                        "run_id": str(run_id),
                        "execution_mode": str(active.get("execution_mode", "") or ""),
                        "source_blueprint_path": str(active.get("source_blueprint_path", "") or ""),
                        "terminal_confirmed": True,
                        "terminal_reason": str(terminal_reason),
                        "execution_error": str(execution_error),
                        "terminal_at_ms": int(terminal_at_ms),
                        "cleanup_complete": bool(cleanup_complete),
                        "terminal_input_release_confirmed": bool(terminal_input_release_confirmed),
                        "input_safety_uncertain": bool(
                            active.get("may_have_real_input", False)
                            and not terminal_input_release_confirmed
                        ),
                    }
                    if canonical_receipt is not None:
                        terminal["canonical_receipt"] = canonical_receipt
                    identity = {key: terminal.pop(key) for key in ("run_id", "host_epoch")}
                    position = connection.execute("SELECT COALESCE(MAX(position),-1)+1 FROM runs").fetchone()[0]
                    if row:
                        connection.execute("UPDATE runs SET position=?,identity=?,payload=? WHERE id=?",
                            (position, self._encode(identity), self._encode(terminal), active_id))
                    else:
                        connection.execute("INSERT INTO runs(position,has_steps,identity,payload) VALUES (?,0,?,?)",
                            (position, self._encode(identity), self._encode(terminal)))
                    # Keep persisted Steps in place. Only retention-expired runs
                    # are removed, in this same synchronous terminal transaction.
                    expired = connection.execute("SELECT id FROM runs ORDER BY position DESC LIMIT -1 OFFSET ?",
                        (self.history_retention,)).fetchall()
                    for (expired_id,) in expired:
                        connection.execute("DELETE FROM steps WHERE run_id=?", (expired_id,))
                        connection.execute("DELETE FROM runs WHERE id=?", (expired_id,))
                    current.update(state="IDLE", updated_at_ms=int(terminal_at_ms))
                    if not cleanup_complete or not terminal_input_release_confirmed:
                        payload["safety"] = {
                            "blocked": True,
                            "reason": (
                                "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
                                if not terminal_input_release_confirmed
                                else "TERMINAL_CLEANUP_INCOMPLETE"
                            ),
                            "run_id": str(run_id),
                            "input_safety_uncertain": not terminal_input_release_confirmed,
                        }
                    payload["revision"] += 1
                    connection.execute("UPDATE state SET payload=?,active_id=NULL WHERE id=1", (self._encode(payload),))
                    if expired:
                        self._reclaim_pruned_pages(connection)
            except ResidentRunJournalError:
                raise
            except Exception as exc:
                raise ResidentRunJournalError(f"RESIDENT_RUN_JOURNAL_WRITE_FAILED:{type(exc).__name__}:{exc}") from exc
            # Compatibility readback is explicit. Product lifecycle callers only
            # need the committed result, not a materialization of all old Steps.
            return self.read() if include_snapshot else None

    def mark_safety_blocked(
        self,
        *,
        reason: str,
        run_id: str,
        input_safety_uncertain: bool,
    ) -> dict[str, Any]:
        with self._lock:
            if self._is_database():
                try:
                    with self._database() as connection:
                        connection.execute("BEGIN IMMEDIATE")
                        payload = json.loads(
                            connection.execute("SELECT payload FROM state WHERE id=1").fetchone()[0]
                        )
                        payload["safety"] = {
                            "blocked": True,
                            "reason": str(reason),
                            "run_id": str(run_id),
                            "input_safety_uncertain": bool(input_safety_uncertain),
                        }
                        payload["revision"] = int(payload.get("revision", 0) or 0) + 1
                        connection.execute(
                            "UPDATE state SET payload=? WHERE id=1",
                            (self._encode(payload),),
                        )
                        return {**payload, "active_run": {}, "history": []}
                except ResidentRunJournalError:
                    raise
                except Exception as exc:
                    raise ResidentRunJournalError(
                        f"RESIDENT_RUN_JOURNAL_WRITE_FAILED:{type(exc).__name__}:{exc}"
                    ) from exc
            payload = self.read()
            payload["safety"] = {
                "blocked": True,
                "reason": str(reason),
                "run_id": str(run_id),
                "input_safety_uncertain": bool(input_safety_uncertain),
            }
            return self._write_locked(payload)

    def snapshot(self) -> dict[str, Any]:
        return self.read()

    @staticmethod
    def _lookup_run_header(connection, run_id: str) -> dict[str, Any]:
        target_run_id = str(run_id or "")
        if not target_run_id:
            return {}
        for identity_raw, payload_raw in connection.execute(
            "SELECT identity, payload FROM runs ORDER BY position DESC, id DESC"
        ):
            identity = json.loads(identity_raw)
            if str(identity.get("run_id", "") or "") == target_run_id:
                run = json.loads(payload_raw)
                run.update(identity)
                return run
        return {}

    @classmethod
    def _enrich_safety_record(
        cls,
        safety: Mapping[str, Any],
        *,
        connection=None,
        runs: list[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        enriched = dict(safety or {})
        if not bool(enriched.get("blocked", False)):
            return enriched
        run_id = str(enriched.get("run_id", "") or "")
        if not run_id:
            return enriched
        if all(
            key in enriched
            for key in (
                "host_epoch",
                "previous_host_epoch",
                "previous_host_pid",
                "execution_mode",
                "terminal_reason",
                "terminal_input_release_confirmed",
            )
        ):
            return enriched
        run: Mapping[str, Any] = {}
        if connection is not None:
            run = cls._lookup_run_header(connection, run_id)
        elif runs:
            for candidate in reversed(runs):
                if str(candidate.get("run_id", "") or "") == run_id:
                    run = candidate
                    break
        if not run:
            return enriched
        run_epoch = str(run.get("host_epoch", "") or "")
        if run_epoch:
            enriched.setdefault("host_epoch", run_epoch)
            enriched.setdefault("previous_host_epoch", run_epoch)
        run_pid = int(run.get("process_id", 0) or 0)
        if run_pid > 0 and int(enriched.get("previous_host_pid", 0) or 0) <= 0:
            enriched["previous_host_pid"] = run_pid
        enriched.setdefault("terminal_reason", str(run.get("terminal_reason", "") or ""))
        enriched.setdefault(
            "terminal_input_release_confirmed",
            bool(run.get("terminal_input_release_confirmed", False)),
        )
        enriched.setdefault("execution_mode", str(run.get("execution_mode", "") or ""))
        enriched.setdefault("source_blueprint_path", str(run.get("source_blueprint_path", "") or ""))
        blocked_at = int(run.get("terminal_at_ms", 0) or run.get("reconciled_at_ms", 0) or 0)
        if blocked_at > 0:
            enriched.setdefault("blocked_at_ms", blocked_at)
        return enriched

    def safety_snapshot(self) -> dict[str, Any]:
        """O(1) read-only projection of journal safety, reconciliation, and recovery audit."""
        with self._lock:
            if not self.path.exists():
                empty = self._empty()
                return {
                    "schema": RESIDENT_RUN_JOURNAL_SCHEMA,
                    "revision": 0,
                    "current_host": empty["current_host"],
                    "last_reconciliation": empty["last_reconciliation"],
                    "safety": empty["safety"],
                    "safety_recoveries": [],
                }
            if self._is_database():
                with self._database() as connection:
                    connection.execute("BEGIN")
                    row = connection.execute(
                        "SELECT payload FROM state WHERE id=1"
                    ).fetchone()
                    raw = json.loads(row[0]) if row else self._empty()
                    safety = self._enrich_safety_record(
                        raw.get("safety", {}) or {},
                        connection=connection,
                    )
            else:
                raw = self.read()
                safety = self._enrich_safety_record(
                    raw.get("safety", {}) or {},
                    runs=list(raw.get("history", []) or []),
                )
            return {
                "schema": str(raw.get("schema", RESIDENT_RUN_JOURNAL_SCHEMA) or RESIDENT_RUN_JOURNAL_SCHEMA),
                "revision": int(raw.get("revision", 0) or 0),
                "current_host": dict(raw.get("current_host", {}) or {}),
                "last_reconciliation": dict(raw.get("last_reconciliation", {}) or {}),
                "safety": safety,
                "safety_recoveries": list(raw.get("safety_recoveries", []) or []),
            }

    def acknowledge_safety_recovery(
        self,
        *,
        expected_host_epoch: str,
        recovered_at_ms: int,
        operator_confirmed: bool,
        expected_blocked_run_id: str = "",
        expected_blocked_host_epoch: str = "",
        operator_note: str = "",
        verification: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record explicit verified operator safety recovery while preserving historical uncertainty."""
        if operator_confirmed is not True:
            raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_OPERATOR_CONFIRMATION_REQUIRED")
        with self._lock:
            self._close_event_connection()
            try:
                if not self.path.exists():
                    raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_NOT_SAFETY_BLOCKED")
                if not self._is_database():
                    legacy = self.read()
                    if expected_host_epoch and str(legacy.get("current_host", {}).get("host_epoch", "") or "") != str(expected_host_epoch):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_HOST_EPOCH_MISMATCH")
                    self._publish_database(legacy)
                with self._database() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute("SELECT payload FROM state WHERE id=1").fetchone()
                    if not row:
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_NOT_SAFETY_BLOCKED")
                    payload = json.loads(row[0])
                    current_host = dict(payload.get("current_host", {}) or {})
                    if expected_host_epoch and str(current_host.get("host_epoch", "") or "") != str(expected_host_epoch):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_HOST_EPOCH_MISMATCH")
                    safety = self._enrich_safety_record(
                        payload.get("safety", {}) or {},
                        connection=connection,
                    )
                    if not bool(safety.get("blocked", False)):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_NOT_SAFETY_BLOCKED")
                    blocked_run_id = str(safety.get("run_id", "") or "")
                    if expected_blocked_run_id and blocked_run_id != str(expected_blocked_run_id):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_SAFETY_TARGET_MISMATCH")
                    last_rec = dict(payload.get("last_reconciliation", {}) or {})
                    blocked_host_epoch = str(
                        safety.get("host_epoch")
                        or safety.get("previous_host_epoch")
                        or last_rec.get("previous_host_epoch")
                        or ""
                    )
                    if expected_blocked_host_epoch and blocked_host_epoch != str(expected_blocked_host_epoch):
                        raise ResidentRunJournalError("RESIDENT_RUN_JOURNAL_SAFETY_TARGET_MISMATCH")
                    blocked_reason = str(safety.get("reason", "") or "")
                    recovery_record = {
                        "recovered_at_ms": int(recovered_at_ms),
                        "operator_confirmed": True,
                        "operator_note": str(operator_note or "")[:500],
                        "host_epoch": str(current_host.get("host_epoch", "") or ""),
                        "blocked_run_id": blocked_run_id,
                        "blocked_reason": blocked_reason,
                        "blocked_host_epoch": blocked_host_epoch,
                        "input_safety_uncertain": bool(safety.get("input_safety_uncertain", False)),
                        "verification": dict(verification or {}),
                        "historical_run_preserved_uncertain": True,
                        "forged_historical_release_confirmation": False,
                        "runtime_resume_attempted": False,
                    }
                    recoveries = list(payload.get("safety_recoveries", []) or [])
                    recoveries.append(recovery_record)
                    payload["safety_recoveries"] = recoveries[-self.history_retention :]
                    payload["safety"] = {
                        "blocked": False,
                        "reason": "",
                        "run_id": "",
                        "input_safety_uncertain": False,
                        "last_recovered_run_id": blocked_run_id,
                        "last_recovered_reason": blocked_reason,
                        "last_recovered_at_ms": int(recovered_at_ms),
                        "last_recovered_host_epoch": blocked_host_epoch,
                    }
                    payload["revision"] = int(payload.get("revision", 0) or 0) + 1
                    connection.execute(
                        "UPDATE state SET payload=? WHERE id=1",
                        (self._encode(payload),),
                    )
                    return {
                        **payload,
                        "recovery": dict(recovery_record),
                        "active_run": {},
                        "history": [],
                    }
            except ResidentRunJournalError:
                raise
            except Exception as exc:
                raise ResidentRunJournalError(
                    f"RESIDENT_RUN_JOURNAL_WRITE_FAILED:{type(exc).__name__}:{exc}"
                ) from exc

    @staticmethod
    def _classify_continuity_step(
        step: Mapping[str, Any],
        *,
        run_id: str,
        definitions: Mapping[str, str],
        causal_verdict_matches,
    ) -> dict[str, Any]:
        receipt = step.get("dispatch_receipt") or {}
        if not isinstance(receipt, Mapping):
            receipt = {}
        payload = receipt.get("payload") or {}
        if not isinstance(payload, Mapping):
            payload = {}
        semantic = payload.get("semantic_action_result") or {}
        if not isinstance(semantic, Mapping):
            semantic = {}
        proof = semantic.get("causal_verification") or {}
        if not isinstance(proof, Mapping):
            proof = {}
        qualified = (
            semantic.get("input_ok") is True
            and semantic.get("input_clean") is True
            and causal_verdict_matches(
                proof,
                run_id=run_id,
                action_id=receipt.get("dispatch_id", ""),
            )
        )
        node_id = str(step.get("node_id", "") or "")
        tick_index = step.get("tick_index")
        op = str(step.get("node_op") or definitions.get(node_id, "") or "")
        ref = {
            "node_id": node_id,
            "tick_index": tick_index,
            "receipt_id": str(receipt.get("receipt_id", "") or ""),
        }
        error_text = str(step.get("error", "") or semantic.get("error", "") or "")
        category = "complete"
        unknown_kind = ""
        if qualified and proof.get("outcome") == "CONFIRMED":
            category = "verified"
        elif qualified and proof.get("outcome") == "REJECTED":
            category = "rejected"
        elif receipt or step.get("controller_task_result") or not step.get("execution_returned"):
            category = "unknown"
            if op == "wait" and not receipt and not step.get("controller_task_result"):
                unknown_kind = "incomplete_non_effect"
            elif (
                semantic.get("input_ok") is False
                and payload.get("input_receipt_scope") == "semantic_action_invocation"
                and payload.get("input_receipt_count") == 0
            ):
                unknown_kind = "not_dispatched"
            else:
                unknown_kind = "unknown_effect"
        failed = bool(
            category in {"rejected", "unknown"}
            or error_text
            or semantic.get("input_ok") is False
            or step.get("execution_returned") is False
        )
        return {
            "ref": ref,
            "category": category,
            "unknown_kind": unknown_kind,
            "failed": failed,
            "node_id": node_id,
            "node_op": op,
            "tick_index": tick_index,
            "receipt_id": ref["receipt_id"],
            "input_ok": semantic.get("input_ok"),
            "effect_outcome": str(proof.get("outcome", "") or ""),
            "execution_returned": step.get("execution_returned"),
            "error": error_text,
        }

    def task_continuity(self, *, task_id: str = "", source_blueprint_sha256: str = "",
                        goal_ref: str = "", goal_revision: str = "", document_sha256: str = "") -> dict[str, Any]:
        """Read-only recovery assessment over original receipts, not a scheduler."""
        from automation_studio.action_effect_verification import causal_verdict_matches

        payload = self.read()
        runs = list(payload["history"])
        if payload["active_run"]:
            runs.append(payload["active_run"])
        runs = [run for run in runs if not task_id or run.get("task_id") == task_id]
        assessments = []
        for run in runs:
            verified, rejected, unknown = [], [], []
            incomplete_non_effect, not_dispatched, unknown_effect = [], [], []
            definitions = {row["node_id"]: row["op"] for row in run.get("step_definitions", [])}
            for step in run.get("steps", []):
                info = self._classify_continuity_step(
                    step,
                    run_id=run["run_id"],
                    definitions=definitions,
                    causal_verdict_matches=causal_verdict_matches,
                )
                ref = info["ref"]
                if info["category"] == "verified":
                    verified.append(ref)
                elif info["category"] == "rejected":
                    rejected.append(ref)
                elif info["category"] == "unknown":
                    unknown.append(ref)
                    kind = info["unknown_kind"]
                    if kind == "incomplete_non_effect":
                        # A wait has no external effect. Preserve its unknown return
                        # fact without suggesting that an action may have happened.
                        incomplete_non_effect.append(ref)
                    elif kind == "not_dispatched":
                        not_dispatched.append(ref)
                    else:
                        unknown_effect.append(ref)
            blockers = []
            if source_blueprint_sha256 and run.get("source_blueprint_sha256") != source_blueprint_sha256:
                blockers.append("BLUEPRINT_CHANGED")
            if document_sha256 and run.get("blueprint_document_sha256") != document_sha256:
                blockers.append("BLUEPRINT_DOCUMENT_CHANGED")
            if ((goal_ref and goal_ref != run.get("goal_ref"))
                    or (goal_revision and goal_revision != run.get("goal_revision"))):
                blockers.append("GOAL_CHANGED")
            if payload["safety"].get("blocked"):
                blockers.append(payload["safety"].get("reason") or "INPUT_SAFETY_UNCERTAIN")
            assessments.append({"run": run, "verified_steps": verified, "rejected_steps": rejected,
                "unknown_steps": unknown, "identity_blockers": blockers,
                "incomplete_non_effect_steps": incomplete_non_effect,
                "not_dispatched_steps": not_dispatched, "unknown_effect_steps": unknown_effect,
                "next_action": self._continuity_next_action(
                    blockers,
                    has_unknown_effect=bool(unknown_effect),
                    has_unknown=bool(unknown),
                ),
                "fresh_observation_required": True, "fresh_request_required": True,
                "new_input_authorization_required": True, "execution_authority": False})
        return {"schema": "resident_task_continuity_v0_1", "journal_revision": payload["revision"],
            "history_retention": self.history_retention,
            "current_host_epoch": payload["current_host"].get("host_epoch", ""),
            "previous_host_epoch": payload["last_reconciliation"].get("previous_host_epoch", ""),
            "runs": assessments, "read_only": True, "runtime_resume_attempted": False,
            "authorization_restored": False, "input_ownership_restored": False, "framelease_restored": False}

    @staticmethod
    def _run_header_blockers(
        run: Mapping[str, Any],
        *,
        safety: Mapping[str, Any],
        source_blueprint_sha256: str = "",
        document_sha256: str = "",
        goal_ref: str = "",
        goal_revision: str = "",
    ) -> list[str]:
        blockers: list[str] = []
        if source_blueprint_sha256 and run.get("source_blueprint_sha256") != source_blueprint_sha256:
            blockers.append("BLUEPRINT_CHANGED")
        if document_sha256 and run.get("blueprint_document_sha256") != document_sha256:
            blockers.append("BLUEPRINT_DOCUMENT_CHANGED")
        if (goal_ref and goal_ref != run.get("goal_ref")) or (
            goal_revision and goal_revision != run.get("goal_revision")
        ):
            blockers.append("GOAL_CHANGED")
        if safety.get("blocked"):
            blockers.append(str(safety.get("reason", "") or "INPUT_SAFETY_UNCERTAIN"))
        return blockers

    @staticmethod
    def _step_page_entry(ordinal: int, info: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "ordinal": int(ordinal),
            "tick_index": info["tick_index"],
            "node_id": info["node_id"],
            "node_op": info["node_op"],
            "category": info["category"],
            "unknown_kind": info["unknown_kind"],
            "failed": info["failed"],
            "receipt_id": info["receipt_id"],
            "input_ok": info["input_ok"],
            "effect_outcome": info["effect_outcome"],
            "execution_returned": info["execution_returned"],
            "error": info["error"],
        }

    @staticmethod
    def _step_matches_continuity_filter(
        info: Mapping[str, Any],
        normalized_filter: str,
        query_lower: str = "",
    ) -> bool:
        if query_lower and query_lower not in str(info.get("node_id", "") or "").lower():
            return False
        if normalized_filter == "all":
            return True
        if normalized_filter == "rejected":
            return info.get("category") == "rejected"
        if normalized_filter == "unknown":
            return info.get("category") == "unknown"
        if normalized_filter == "failed":
            return bool(info.get("failed") or info.get("category") == "rejected")
        if normalized_filter == "anomalies":
            return bool(info.get("failed") or info.get("category") in {"rejected", "unknown"})
        return True

    @staticmethod
    def _sql_truthy(path: str) -> str:
        return (
            f"(CASE json_type(payload,{path!r})"
            f" WHEN 'true' THEN 1"
            f" WHEN 'integer' THEN json_extract(payload,{path!r})!=0"
            f" WHEN 'real' THEN json_extract(payload,{path!r})!=0"
            f" WHEN 'text' THEN json_extract(payload,{path!r})!=''"
            f" WHEN 'object' THEN EXISTS(SELECT 1 FROM json_each(payload,{path!r}))"
            f" WHEN 'array' THEN json_array_length(payload,{path!r})>0"
            f" ELSE 0 END = 1)"
        )

    @staticmethod
    def _sql_nonempty_object(path: str) -> str:
        return (
            f"(CASE WHEN COALESCE(json_type(payload,{path!r}),'')='object'"
            f" THEN EXISTS(SELECT 1 FROM json_each(payload,{path!r})) ELSE 0 END = 1)"
        )

    _CONTINUITY_INDEX_NAME = "step_continuity_candidates"
    _SQL_CONTINUITY_CANDIDATE = (
        "(COALESCE(json_type(payload,'$.execution_returned'),'')!='true'"
        " OR json_type(payload,'$.dispatch_receipt') IS NOT NULL"
        " OR json_type(payload,'$.controller_task_result') IS NOT NULL"
        " OR json_type(payload,'$.error') IS NOT NULL)"
    )
    _P_RCPT = "$.dispatch_receipt"
    _P_PL = "$.dispatch_receipt.payload"
    _P_SEM = "$.dispatch_receipt.payload.semantic_action_result"
    _P_PROOF = "$.dispatch_receipt.payload.semantic_action_result.causal_verification"
    _SQL_HAS_RCPT = _sql_nonempty_object.__func__(_P_RCPT)
    _SQL_HAS_CTRL = _sql_truthy.__func__("$.controller_task_result")
    _SQL_EXEC_RET_TRUTHY = _sql_truthy.__func__("$.execution_returned")
    _SQL_EXEC_RET_IS_FALSE = "COALESCE(json_type(payload,'$.execution_returned'),'')='false'"
    _SQL_IN_OK_IS_FALSE = f"COALESCE(json_type(payload,'{_P_SEM}.input_ok'),'')='false'"
    _SQL_PROOF_IS_OBJECT = f"COALESCE(json_type(payload,'{_P_PROOF}'),'')='object'"
    _SQL_ERR = f"({_sql_truthy.__func__('$.error')} OR {_sql_truthy.__func__(f'{_P_SEM}.error')})"
    _SQL_VERDICT = (
        f"(CASE WHEN {_SQL_PROOF_IS_OBJECT}"
        f" THEN _koyori_causal_verdict(rowid,run_id,json_extract(payload,'{_P_RCPT}'))"
        f" ELSE 0 END)"
    )
    _SQL_REJECTED = (
        f"({_SQL_PROOF_IS_OBJECT}"
        f" AND COALESCE(json_type(payload,'{_P_PROOF}.outcome'),'')='text'"
        f" AND json_extract(payload,'{_P_PROOF}.outcome')='REJECTED'"
        f" AND {_SQL_VERDICT}=2)"
    )
    _SQL_UNKNOWN = (
        f"({_SQL_VERDICT}=0 AND ({_SQL_HAS_RCPT} OR {_SQL_HAS_CTRL} OR NOT {_SQL_EXEC_RET_TRUTHY}))"
    )
    _SQL_FAILED = (
        f"(CASE WHEN ({_SQL_ERR} OR {_SQL_IN_OK_IS_FALSE} OR {_SQL_EXEC_RET_IS_FALSE})"
        f" THEN 1 ELSE (CASE {_SQL_VERDICT}"
        f" WHEN 2 THEN 1 WHEN 1 THEN 0"
        f" ELSE ({_SQL_HAS_RCPT} OR {_SQL_HAS_CTRL} OR NOT {_SQL_EXEC_RET_TRUTHY}) END)"
        f" END = 1)"
    )
    _SQL_FILTER_MAP = {
        "rejected": _SQL_REJECTED,
        "unknown": _SQL_UNKNOWN,
        "failed": _SQL_FAILED,
        "anomalies": _SQL_FAILED,
    }

    @staticmethod
    def _continuity_next_action(
        blockers: list[str] | tuple[str, ...],
        *,
        has_unknown_effect: bool,
        has_unknown: bool,
    ) -> str:
        if blockers:
            return "REVIEW_IDENTITY_OR_INPUT_SAFETY"
        if has_unknown_effect:
            return "REVIEW_UNKNOWN_EFFECT_BEFORE_NEW_RUN"
        if has_unknown:
            return "REVIEW_INCOMPLETE_EXECUTION_BEFORE_NEW_RUN"
        return "REOBSERVE_AND_DECIDE_NEW_RUN"

    @classmethod
    def _continuity_run_header(
        cls,
        run_obj: Mapping[str, Any],
        *,
        is_active: bool,
        step_count: int,
        safety: Mapping[str, Any],
        source_blueprint_sha256: str = "",
        document_sha256: str = "",
        goal_ref: str = "",
        goal_revision: str = "",
        has_unknown_effect: bool = False,
        has_unknown: bool = False,
    ) -> dict[str, Any]:
        blockers = cls._run_header_blockers(
            run_obj,
            safety=safety,
            source_blueprint_sha256=source_blueprint_sha256,
            document_sha256=document_sha256,
            goal_ref=goal_ref,
            goal_revision=goal_revision,
        )
        return {
            "run_id": str(run_obj.get("run_id", "") or ""),
            "host_epoch": str(run_obj.get("host_epoch", "") or ""),
            "is_active": bool(is_active),
            "task_id": str(run_obj.get("task_id", "") or ""),
            "execution_mode": str(run_obj.get("execution_mode", "") or ""),
            "source_blueprint_path": str(run_obj.get("source_blueprint_path", "") or ""),
            "terminal_confirmed": bool(run_obj.get("terminal_confirmed", False)),
            "terminal_reason": str(run_obj.get("terminal_reason", "") or ""),
            "execution_error": str(run_obj.get("execution_error", "") or ""),
            "terminal_input_release_confirmed": bool(
                run_obj.get("terminal_input_release_confirmed", False)
            ),
            "input_safety_uncertain": bool(run_obj.get("input_safety_uncertain", False)),
            "started_at_ms": int(run_obj.get("started_at_ms", 0) or 0),
            "terminal_at_ms": int(
                run_obj.get("terminal_at_ms", 0) or run_obj.get("reconciled_at_ms", 0) or 0
            ),
            "step_count": int(step_count),
            "has_unknown": bool(has_unknown),
            "has_unknown_effect": bool(has_unknown_effect),
            "identity_blockers": blockers,
            "next_action": cls._continuity_next_action(
                blockers,
                has_unknown_effect=has_unknown_effect,
                has_unknown=has_unknown,
            ),
            "fresh_observation_required": True,
            "fresh_request_required": True,
            "new_input_authorization_required": True,
            "execution_authority": False,
        }

    def _continuity_page_envelope(
        self,
        *,
        state_payload: Mapping[str, Any],
        safety: Mapping[str, Any],
        runs: list[dict[str, Any]],
        selected_run: dict[str, Any] | None,
        steps: list[dict[str, Any]],
        page: int,
        page_size: int,
        total_steps: int,
        total_matching: int,
        total_pages: int,
        step_filter: str,
        node_query: str,
    ) -> dict[str, Any]:
        return {
            "schema": "resident_task_continuity_page_v0_1",
            "journal_revision": int(state_payload.get("revision", 0) or 0),
            "history_retention": self.history_retention,
            "current_host_epoch": str((state_payload.get("current_host") or {}).get("host_epoch", "") or ""),
            "previous_host_epoch": str((state_payload.get("last_reconciliation") or {}).get("previous_host_epoch", "") or ""),
            "safety": dict(safety),
            "runs": runs,
            "selected_run": selected_run,
            "steps": steps,
            "page": page,
            "page_size": page_size,
            "total_steps": total_steps,
            "total_matching_steps": total_matching,
            "total_pages": total_pages,
            "step_filter": step_filter,
            "node_query": node_query,
            "read_only": True,
            "runtime_resume_attempted": False,
            "authorization_restored": False,
            "input_ownership_restored": False,
            "framelease_restored": False,
            "execution_authority": False,
        }

    def task_continuity_page(
        self,
        *,
        task_id: str = "",
        source_blueprint_sha256: str = "",
        goal_ref: str = "",
        goal_revision: str = "",
        document_sha256: str = "",
        run_id: str = "",
        page: int = 1,
        page_size: int = 50,
        step_filter: str = "all",
        node_query: str = "",
    ) -> dict[str, Any]:
        """Bounded, SQLite-paginated continuity inspection without loading all historical steps."""
        from automation_studio.action_effect_verification import causal_verdict_matches

        bounded_size = max(1, min(int(page_size or 50), 200))
        requested_page = max(1, int(page or 1))
        normalized_filter = str(step_filter or "all").strip().lower()
        if normalized_filter not in {"all", "anomalies", "failed", "rejected", "unknown"}:
            normalized_filter = "all"
        query_lower = str(node_query or "").strip().lower()

        with self._lock:
            if not self.path.exists():
                empty = self._empty()
                return self._continuity_page_envelope(
                    state_payload=empty,
                    safety=empty["safety"],
                    runs=[],
                    selected_run=None,
                    steps=[],
                    page=1,
                    page_size=bounded_size,
                    total_steps=0,
                    total_matching=0,
                    total_pages=0,
                    step_filter=normalized_filter,
                    node_query=str(node_query or ""),
                )

            run_headers: list[dict[str, Any]] = []
            selected_db_run_id: int | None = None
            if self._is_database():
                with self._database() as connection:
                    connection.execute("BEGIN")
                    state_raw, active_id = connection.execute(
                        "SELECT payload, active_id FROM state WHERE id=1"
                    ).fetchone()
                    state_payload = json.loads(state_raw)
                    safety = self._enrich_safety_record(
                        state_payload.get("safety", {}) or {},
                        connection=connection,
                    )
                    step_counts = {
                        int(row[0]): int(row[1])
                        for row in connection.execute(
                            "SELECT run_id, COUNT(*) FROM steps GROUP BY run_id"
                        )
                    }
                    rows = connection.execute(
                        "SELECT id, position, has_steps, identity, payload FROM runs ORDER BY position DESC, id DESC"
                    ).fetchall()
                    db_runs: list[tuple[int, dict[str, Any], list[Any]]] = []
                    for db_id, _position, _has_steps, identity_raw, payload_raw in rows:
                        run_obj = json.loads(payload_raw)
                        run_obj.update(json.loads(identity_raw))
                        if task_id and run_obj.get("task_id") != task_id:
                            continue
                        header = self._continuity_run_header(
                            run_obj,
                            is_active=int(db_id) == active_id,
                            step_count=step_counts.get(int(db_id), 0),
                            safety=safety,
                            source_blueprint_sha256=source_blueprint_sha256,
                            document_sha256=document_sha256,
                            goal_ref=goal_ref,
                            goal_revision=goal_revision,
                        )
                        db_runs.append((int(db_id), header, list(run_obj.get("step_definitions", []) or [])))
                    if active_id is not None:
                        db_runs.sort(key=lambda item: (0 if item[0] == active_id else 1))
                    run_id_by_db_id = {db_id: header["run_id"] for db_id, header, _ in db_runs}
                    causal_cache: dict[int, int] = {}

                    def _check_causal_verdict_sql(rowid: Any, db_run_id: Any, receipt_raw: Any) -> int:
                        try:
                            cache_key = int(rowid)
                            cached = causal_cache.get(cache_key)
                            if cached is not None:
                                return cached
                            rid = run_id_by_db_id.get(int(db_run_id), "")
                            verdict = 0
                            if isinstance(receipt_raw, str) and rid:
                                receipt_obj = json.loads(receipt_raw)
                                if isinstance(receipt_obj, Mapping):
                                    pl_obj = receipt_obj.get("payload") or {}
                                    sem_obj = pl_obj.get("semantic_action_result") if isinstance(pl_obj, Mapping) else {}
                                    if isinstance(sem_obj, Mapping) and sem_obj.get("input_ok") is True and sem_obj.get("input_clean") is True:
                                        proof_obj = sem_obj.get("causal_verification") or {}
                                        if isinstance(proof_obj, Mapping) and causal_verdict_matches(
                                            proof_obj,
                                            run_id=rid,
                                            action_id=receipt_obj.get("dispatch_id", ""),
                                        ):
                                            outcome = proof_obj.get("outcome")
                                            if outcome == "CONFIRMED":
                                                verdict = 1
                                            elif outcome == "REJECTED":
                                                verdict = 2
                            causal_cache[cache_key] = verdict
                            return verdict
                        except Exception:
                            return 0

                    connection.create_function("_koyori_causal_verdict", 3, _check_causal_verdict_sql)

                    selected_header: dict[str, Any] | None = None
                    selected_defs: list[Any] = []
                    if db_runs:
                        match = (
                            next((item for item in db_runs if item[1]["run_id"] == str(run_id)), None)
                            if run_id
                            else None
                        )
                        selected_db_run_id, selected_header, selected_defs = match or db_runs[0]

                    non_blocked_ids = [
                        db_id for db_id, header, _ in db_runs if not header["identity_blockers"]
                    ]
                    single_pass_selected_unknown = (
                        selected_db_run_id is not None
                        and selected_db_run_id in non_blocked_ids
                        and not query_lower
                        and normalized_filter in ("anomalies", "failed", "unknown")
                    )
                    header_scan_ids = [
                        db_id
                        for db_id in non_blocked_ids
                        if not (single_pass_selected_unknown and db_id == selected_db_run_id)
                    ]
                    defs_by_id = {
                        db_id: {
                            str(row.get("node_id", "") or ""): str(row.get("op", "") or "")
                            for row in defs
                            if isinstance(row, Mapping)
                        }
                        for db_id, _, defs in db_runs
                    }
                    unknown_flags: dict[int, list[bool]] = {
                        db_id: [False, False] for db_id in non_blocked_ids
                    }

                    def _accumulate_unknown_row(
                        s_run_id: int,
                        s_op: Any,
                        s_node: Any,
                        has_rcpt: Any,
                        has_ctrl: Any,
                        in_ok_false: Any,
                        scope: Any,
                        rcpt_cnt_zero: Any,
                    ) -> None:
                        flags = unknown_flags.get(int(s_run_id))
                        if flags is None:
                            return
                        flags[0] = True
                        if flags[1]:
                            return
                        op = str(s_op or "") or defs_by_id.get(int(s_run_id), {}).get(str(s_node or ""), "")
                        if op == "wait" and not has_rcpt and not has_ctrl:
                            return
                        if in_ok_false and scope == "semantic_action_invocation" and rcpt_cnt_zero:
                            return
                        flags[1] = True

                    node_id_expr = (
                        f"CASE WHEN json_type(payload,'$.node_id') IS NOT NULL"
                        f" THEN CASE WHEN {self._sql_truthy('$.node_id')} THEN CAST(json_extract(payload,'$.node_id') AS TEXT) ELSE '' END"
                        f" ELSE COALESCE(node,'') END"
                    )
                    op_expr = (
                        "CASE WHEN COALESCE(json_type(payload,'$.node_op'),'')='text'"
                        " THEN json_extract(payload,'$.node_op') ELSE '' END"
                    )
                    scope_expr = (
                        f"CASE WHEN COALESCE(json_type(payload,'{self._P_PL}.input_receipt_scope'),'')='text'"
                        f" THEN json_extract(payload,'{self._P_PL}.input_receipt_scope') ELSE '' END"
                    )
                    rcpt_cnt_zero_expr = (
                        f"CASE WHEN COALESCE(json_type(payload,'{self._P_PL}.input_receipt_count'),'') IN ('integer','real','false')"
                        f" AND json_extract(payload,'{self._P_PL}.input_receipt_count')=0 THEN 1 ELSE 0 END"
                    )
                    unknown_meta_cols = (
                        f"{op_expr}, "
                        f"{node_id_expr}, "
                        f"CASE WHEN {self._SQL_HAS_RCPT} THEN 1 ELSE 0 END, "
                        f"CASE WHEN {self._SQL_HAS_CTRL} THEN 1 ELSE 0 END, "
                        f"CASE WHEN {self._SQL_IN_OK_IS_FALSE} THEN 1 ELSE 0 END, "
                        f"{scope_expr}, "
                        f"{rcpt_cnt_zero_expr}"
                    )
                    if header_scan_ids:
                        has_candidate_index = (
                            connection.execute(
                                "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                                (self._CONTINUITY_INDEX_NAME,),
                            ).fetchone()
                            is not None
                        )
                        scan_ids = list(header_scan_ids)
                        unindexed_keys: dict[int, tuple[int, int, int, str, int]] = {}
                        stat_sig: tuple[int, int] | None = None
                        if not has_candidate_index:
                            try:
                                st = self.path.stat()
                                stat_sig = (int(st.st_mtime_ns), int(st.st_size))
                            except OSError:
                                stat_sig = None
                            if stat_sig is not None:
                                header_by_db_id = {db_id: header for db_id, header, _ in db_runs}
                                remaining_ids: list[int] = []
                                for db_id in scan_ids:
                                    hdr = header_by_db_id.get(db_id)
                                    if (
                                        hdr is not None
                                        and db_id != active_id
                                        and bool(hdr.get("terminal_confirmed", False))
                                    ):
                                        cache_key = (
                                            stat_sig[0],
                                            stat_sig[1],
                                            db_id,
                                            str(hdr.get("run_id", "") or ""),
                                            int(hdr.get("step_count", 0) or 0),
                                        )
                                        cached = self._unindexed_terminal_unknown_cache.get(cache_key)
                                        if cached is not None:
                                            unknown_flags[db_id] = [cached[0], cached[1]]
                                            continue
                                        unindexed_keys[db_id] = cache_key
                                    remaining_ids.append(db_id)
                                scan_ids = remaining_ids
                        if scan_ids:
                            placeholders = ",".join("?" for _ in scan_ids)
                            unknown_rows = connection.execute(
                                f"SELECT DISTINCT run_id, {unknown_meta_cols} "
                                f"FROM steps WHERE run_id IN ({placeholders}) "
                                f"AND {self._SQL_CONTINUITY_CANDIDATE} AND {self._SQL_UNKNOWN}",
                                tuple(scan_ids),
                            ).fetchall()
                            for row in unknown_rows:
                                _accumulate_unknown_row(*row)
                            if unindexed_keys and stat_sig is not None:
                                if any(
                                    k[0] != stat_sig[0] or k[1] != stat_sig[1]
                                    for k in self._unindexed_terminal_unknown_cache
                                ):
                                    self._unindexed_terminal_unknown_cache.clear()
                                for db_id, cache_key in unindexed_keys.items():
                                    flags = unknown_flags.get(db_id)
                                    if flags is not None:
                                        self._unindexed_terminal_unknown_cache[cache_key] = (
                                            bool(flags[0]),
                                            bool(flags[1]),
                                        )

                    steps_page: list[dict[str, Any]] = []
                    total_steps = 0
                    total_matching = 0
                    total_pages = 0
                    effective_page = 1
                    if selected_db_run_id is not None and selected_header is not None:
                        total_steps = int(selected_header.get("step_count", 0) or 0)
                        definitions = defs_by_id.get(selected_db_run_id, {})
                        selected_run_id_str = str(selected_header.get("run_id", "") or "")
                        if query_lower:
                            where_sql = f"run_id=? AND instr(lower({node_id_expr}), ?) > 0"
                            where_params: tuple[Any, ...] = (selected_db_run_id, query_lower)
                        else:
                            where_sql = "run_id=?"
                            where_params = (selected_db_run_id,)
                        sql_filter_cond = self._SQL_FILTER_MAP.get(normalized_filter)
                        if sql_filter_cond or query_lower:
                            full_where = (
                                f"{where_sql} AND {self._SQL_CONTINUITY_CANDIDATE} AND {sql_filter_cond}"
                                if sql_filter_cond
                                else where_sql
                            )
                            if single_pass_selected_unknown:
                                filter_rows = connection.execute(
                                    f"SELECT ordinal, CASE WHEN {self._SQL_UNKNOWN} THEN 1 ELSE 0 END, {unknown_meta_cols} "
                                    f"FROM steps WHERE {full_where} ORDER BY ordinal ASC",
                                    where_params,
                                ).fetchall()
                                matching_ordinals = []
                                for row in filter_rows:
                                    matching_ordinals.append(int(row[0]))
                                    if row[1]:
                                        _accumulate_unknown_row(selected_db_run_id, *row[2:])
                            else:
                                matching_ordinals = [
                                    int(r[0])
                                    for r in connection.execute(
                                        f"SELECT ordinal FROM steps WHERE {full_where} ORDER BY ordinal ASC",
                                        where_params,
                                    ).fetchall()
                                ]
                            total_matching = len(matching_ordinals)
                            total_pages = max(1, (total_matching + bounded_size - 1) // bounded_size) if total_matching else 0
                            effective_page = min(requested_page, max(1, total_pages)) if total_matching else 1
                            offset = (effective_page - 1) * bounded_size
                            page_ordinals = matching_ordinals[offset : offset + bounded_size]
                            if page_ordinals:
                                ord_placeholders = ",".join("?" for _ in page_ordinals)
                                page_rows = connection.execute(
                                    f"SELECT ordinal, payload FROM steps WHERE run_id=? AND ordinal IN ({ord_placeholders}) ORDER BY ordinal ASC",
                                    (selected_db_run_id, *page_ordinals),
                                ).fetchall()
                            else:
                                page_rows = []
                        else:
                            total_matching = total_steps
                            total_pages = max(1, (total_matching + bounded_size - 1) // bounded_size) if total_matching else 0
                            effective_page = min(requested_page, max(1, total_pages)) if total_matching else 1
                            offset = (effective_page - 1) * bounded_size
                            page_rows = connection.execute(
                                "SELECT ordinal, payload FROM steps WHERE run_id=? ORDER BY ordinal ASC LIMIT ? OFFSET ?",
                                (selected_db_run_id, bounded_size, offset),
                            ).fetchall()
                        for ordinal, raw_step in page_rows:
                            info = self._classify_continuity_step(
                                json.loads(raw_step),
                                run_id=selected_run_id_str,
                                definitions=definitions,
                                causal_verdict_matches=causal_verdict_matches,
                            )
                            steps_page.append(self._step_page_entry(ordinal, info))
                    for db_id, header, _ in db_runs:
                        flags = unknown_flags.get(db_id)
                        if flags is not None:
                            header["has_unknown"] = bool(flags[0])
                            header["has_unknown_effect"] = bool(flags[1])
                            header["next_action"] = self._continuity_next_action(
                                header["identity_blockers"],
                                has_unknown_effect=bool(flags[1]),
                                has_unknown=bool(flags[0]),
                            )
                    run_headers = [header for _, header, _ in db_runs]
                    return self._continuity_page_envelope(
                        state_payload=state_payload,
                        safety=safety,
                        runs=run_headers,
                        selected_run=selected_header,
                        steps=steps_page,
                        page=effective_page,
                        page_size=bounded_size,
                        total_steps=total_steps,
                        total_matching=total_matching,
                        total_pages=total_pages,
                        step_filter=normalized_filter,
                        node_query=str(node_query or ""),
                    )

            # Legacy JSON journal fallback
            legacy = self.read()
            safety = self._enrich_safety_record(
                legacy.get("safety", {}) or {},
                runs=list(legacy.get("history", []) or []),
            )
            legacy_runs = list(reversed(legacy.get("history", []) or []))
            if legacy.get("active_run"):
                legacy_runs.insert(0, legacy["active_run"])
            if task_id:
                legacy_runs = [item for item in legacy_runs if item.get("task_id") == task_id]
            for idx, run_obj in enumerate(legacy_runs):
                steps_list = list(run_obj.get("steps", []) or [])
                defs_map = {
                    str(row.get("node_id", "") or ""): str(row.get("op", "") or "")
                    for row in run_obj.get("step_definitions", [])
                    if isinstance(row, Mapping)
                }
                rid_str = str(run_obj.get("run_id", "") or "")
                has_unknown = False
                has_unknown_effect = False
                for step_obj in steps_list:
                    s_info = self._classify_continuity_step(
                        step_obj,
                        run_id=rid_str,
                        definitions=defs_map,
                        causal_verdict_matches=causal_verdict_matches,
                    )
                    if s_info["category"] == "unknown":
                        has_unknown = True
                        if s_info["unknown_kind"] == "unknown_effect":
                            has_unknown_effect = True
                            break
                run_headers.append(
                    self._continuity_run_header(
                        run_obj,
                        is_active=bool(idx == 0 and legacy.get("active_run") and run_obj is legacy.get("active_run")),
                        step_count=len(steps_list),
                        safety=safety,
                        source_blueprint_sha256=source_blueprint_sha256,
                        document_sha256=document_sha256,
                        goal_ref=goal_ref,
                        goal_revision=goal_revision,
                        has_unknown_effect=has_unknown_effect,
                        has_unknown=has_unknown,
                    )
                )
            selected_legacy = None
            selected_idx = 0
            if legacy_runs:
                if run_id:
                    for idx, item in enumerate(legacy_runs):
                        if str(item.get("run_id", "") or "") == str(run_id):
                            selected_legacy = item
                            selected_idx = idx
                            break
                if selected_legacy is None:
                    selected_legacy = legacy_runs[0]
                    selected_idx = 0
            clean_selected = run_headers[selected_idx] if run_headers and selected_legacy is not None else None
            selected_run_steps_source = list((selected_legacy or {}).get("steps", []) or [])
            definitions = {
                str(row.get("node_id", "") or ""): str(row.get("op", "") or "")
                for row in (selected_legacy or {}).get("step_definitions", [])
                if isinstance(row, Mapping)
            }
            selected_run_id_str = str((selected_legacy or {}).get("run_id", "") or "")
            matched_items = []
            for ordinal, step_obj in enumerate(selected_run_steps_source):
                info = self._classify_continuity_step(
                    step_obj,
                    run_id=selected_run_id_str,
                    definitions=definitions,
                    causal_verdict_matches=causal_verdict_matches,
                )
                if self._step_matches_continuity_filter(info, normalized_filter, query_lower):
                    matched_items.append(self._step_page_entry(ordinal, info))
            total_steps = len(selected_run_steps_source)
            total_matching = len(matched_items)
            total_pages = max(1, (total_matching + bounded_size - 1) // bounded_size) if total_matching else 0
            effective_page = min(requested_page, max(1, total_pages)) if total_matching else 1
            offset = (effective_page - 1) * bounded_size
            return self._continuity_page_envelope(
                state_payload=legacy,
                safety=safety,
                runs=run_headers,
                selected_run=clean_selected,
                steps=matched_items[offset : offset + bounded_size],
                page=effective_page,
                page_size=bounded_size,
                total_steps=total_steps,
                total_matching=total_matching,
                total_pages=total_pages,
                step_filter=normalized_filter,
                node_query=str(node_query or ""),
            )

    def read_step_detail(
        self,
        *,
        run_id: str,
        ordinal: int | None = None,
        tick_index: int | None = None,
        node_id: str = "",
    ) -> dict[str, Any] | None:
        """Read a single canonical Step receipt without loading the full journal."""
        target_run_id = str(run_id or "")
        if not target_run_id:
            return None
        with self._lock:
            if not self.path.exists():
                return None
            if self._is_database():
                with self._database() as connection:
                    connection.execute("BEGIN")
                    db_run_id: int | None = None
                    run_header: dict[str, Any] = {}
                    for row_id, identity_raw, payload_raw in connection.execute(
                        "SELECT id, identity, payload FROM runs ORDER BY position DESC, id DESC"
                    ):
                        identity = json.loads(identity_raw)
                        if str(identity.get("run_id", "") or "") == target_run_id:
                            db_run_id = int(row_id)
                            run_header = json.loads(payload_raw)
                            run_header.update(identity)
                            break
                    if db_run_id is None:
                        return None
                    step_row = None
                    if ordinal is not None:
                        step_row = connection.execute(
                            "SELECT ordinal, payload FROM steps WHERE run_id=? AND ordinal=?",
                            (db_run_id, int(ordinal)),
                        ).fetchone()
                    elif tick_index is not None and node_id:
                        step_row = connection.execute(
                            "SELECT ordinal, payload FROM steps WHERE run_id=? AND tick=? AND node=? ORDER BY ordinal DESC LIMIT 1",
                            (db_run_id, int(tick_index), str(node_id)),
                        ).fetchone()
                    elif node_id:
                        step_row = connection.execute(
                            "SELECT ordinal, payload FROM steps WHERE run_id=? AND node=? ORDER BY ordinal DESC LIMIT 1",
                            (db_run_id, str(node_id)),
                        ).fetchone()
                    if step_row is None:
                        return None
                    return {
                        "run_id": target_run_id,
                        "ordinal": int(step_row[0]),
                        "run": {k: v for k, v in run_header.items() if k != "steps"},
                        "step": json.loads(step_row[1]),
                        "read_only": True,
                    }
            legacy = self.read()
            runs = list(legacy.get("history", []) or [])
            if legacy.get("active_run"):
                runs.append(legacy["active_run"])
            for run in runs:
                if str(run.get("run_id", "") or "") != target_run_id:
                    continue
                steps_list = list(run.get("steps", []) or [])
                if ordinal is not None and 0 <= int(ordinal) < len(steps_list):
                    return {
                        "run_id": target_run_id,
                        "ordinal": int(ordinal),
                        "run": {k: v for k, v in run.items() if k != "steps"},
                        "step": dict(steps_list[int(ordinal)]),
                        "read_only": True,
                    }
                for idx in range(len(steps_list) - 1, -1, -1):
                    item = steps_list[idx]
                    if tick_index is not None and item.get("tick_index") != tick_index:
                        continue
                    if node_id and item.get("node_id") != node_id:
                        continue
                    return {
                        "run_id": target_run_id,
                        "ordinal": idx,
                        "run": {k: v for k, v in run.items() if k != "steps"},
                        "step": dict(item),
                        "read_only": True,
                    }
            return None


__all__ = [
    "RESIDENT_RUN_JOURNAL_SCHEMA",
    "RESIDENT_RUN_JOURNAL_CONTRACT",
    "RESIDENT_RUN_JOURNAL_ENV",
    "ABORTED_HOST_RESTART",
    "HOST_RESTART_INPUT_SAFETY_UNCERTAIN",
    "ResidentRunJournalError",
    "ResidentStartupReconciliation",
    "ResidentRunJournalRepository",
    "blueprint_document_sha256",
    "default_resident_run_journal_path",
    "os_process_identity_alive",
]
