from __future__ import annotations

"""CP1 durable append-only product provenance projection.

The Activity Ledger records only typed identities, revisions/hashes and provenance
references that are already authoritative elsewhere in Koyori.  It is deliberately
not a Result/Receipt/Trace/Evidence replacement, not Strategy/User memory, not a
Chain-of-Thought store, and never restores or executes RuntimePlan/Runner/Input state.
"""

from contextlib import closing, contextmanager
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
import sqlite3
import zlib
from pathlib import Path
import tempfile
import threading
import uuid
from typing import Any, Iterator, Mapping, Sequence
from automation_studio.background_work_diagnostics import observe_background_work


_observation_writer = ContextVar("observation_writer", default=None)


@contextmanager
def overlap_observation_writes():
    """Bounded FIFO provenance projection per practice session, drained on exit."""
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="observation-ledger") as pool:
        lock = threading.Lock()
        pending = None
        closed = False

        def submit(append, fields):
            nonlocal pending
            with lock:
                if closed:
                    prev = None
                    fallback = True
                else:
                    prev = pending
                    fallback = False
            if fallback:
                append(**fields)
                return
            if prev is not None:
                prev.result()
            with lock:
                if closed:
                    fallback = True
                else:
                    pending = pool.submit(append, **fields)
                    fallback = False
            if fallback:
                append(**fields)

        token = _observation_writer.set(submit)
        try:
            yield submit
        finally:
            _observation_writer.reset(token)
            with lock:
                closed = True
                tail = pending
                pending = None
            if tail is not None:
                tail.result()


@contextmanager
def use_observation_writer(writer):
    """Share an active practice provenance writer across handoff threads."""
    if writer is None:
        yield
        return
    token = _observation_writer.set(writer)
    try:
        yield
    finally:
        _observation_writer.reset(token)


def project_observation_event(append, **fields):
    writer = _observation_writer.get()
    if writer is None:
        append(**fields)
    else:
        writer(append, fields)


ACTIVITY_LEDGER_SCHEMA = "koyori_activity_ledger_v0_1"
ACTIVITY_LEDGER_CONTRACT = (
    "append_only_typed_product_provenance_reference_projection_restart_replay_queryable_"
    "no_business_truth_cot_memory_runtime_runner_input_or_resume_authority_v0_1"
)
ACTIVITY_RECORD_SCHEMA = "koyori_activity_record_v0_1"
ACTIVITY_RECORD_CONTRACT = (
    "immutable_hash_chained_typed_identity_revision_hash_parent_and_source_reference_record_v0_1"
)
ACTIVITY_LEDGER_STATE_SCHEMA = "koyori_activity_ledger_state_v0_1"
ACTIVITY_LEDGER_STATE_CONTRACT = ACTIVITY_LEDGER_CONTRACT
ACTIVITY_LEDGER_FILENAME = "activity_ledger_v1.json"
# Keep small v1 documents intact. Once the chain reaches a segment, switch
# atomically at the same locator, under the existing cross-process lock.
_ROW_STORAGE_THRESHOLD = 1024

EVENT_GOAL_SUBMITTED = "goal_submitted"
EVENT_GOAL_DISPOSITION = "goal_disposition"
EVENT_OBSERVATION_COMMITTED = "observation_committed"
EVENT_SEMANTIC_PROPOSAL = "semantic_proposal"
EVENT_SEMANTIC_ADMISSION = "semantic_admission"
EVENT_BLUEPRINT_MATERIALIZED = "blueprint_materialized"
EVENT_CANONICAL_RUN_SUBMITTED = "canonical_run_submitted"
EVENT_CANONICAL_RUN_TERMINAL = "canonical_run_terminal"
EVENT_POST_OBSERVATION = "post_observation"
EVENT_LEARNING_EVIDENCE_COMMITTED = "learning_evidence_committed"
EVENT_HUMAN_REVIEW_COMMITTED = "human_review_committed"
EVENT_CAPABILITY_ADMISSION_COMMITTED = "capability_admission_committed"
EVENT_UNRESOLVED_WORK_RECORDED = "unresolved_work_recorded"
EVENT_UNRESOLVED_WORK_TERMINALIZED = "unresolved_work_terminalized"

ACTIVITY_EVENT_TYPES = frozenset(
    {
        EVENT_GOAL_SUBMITTED,
        EVENT_GOAL_DISPOSITION,
        EVENT_OBSERVATION_COMMITTED,
        EVENT_SEMANTIC_PROPOSAL,
        EVENT_SEMANTIC_ADMISSION,
        EVENT_BLUEPRINT_MATERIALIZED,
        EVENT_CANONICAL_RUN_SUBMITTED,
        EVENT_CANONICAL_RUN_TERMINAL,
        EVENT_POST_OBSERVATION,
        EVENT_LEARNING_EVIDENCE_COMMITTED,
        EVENT_HUMAN_REVIEW_COMMITTED,
        EVENT_CAPABILITY_ADMISSION_COMMITTED,
        EVENT_UNRESOLVED_WORK_RECORDED,
        EVENT_UNRESOLVED_WORK_TERMINALIZED,
    }
)

AUTHORITY_PRODUCT_REQUEST = "product_request"
AUTHORITY_CANONICAL_APPLICATION = "canonical_application"
AUTHORITY_READONLY_OBSERVATION = "read_only_observation"
AUTHORITY_LEARNING_EVIDENCE = "learning_evidence"
AUTHORITY_EXPLICIT_HUMAN_REVIEW = "explicit_human_review"
AUTHORITY_EXPLICIT_HUMAN_ADMISSION = "explicit_human_admission"
AUTHORITY_CONTINUITY_METADATA = "continuity_metadata"

ACTIVITY_AUTHORITY_CLASSES = frozenset(
    {
        AUTHORITY_PRODUCT_REQUEST,
        AUTHORITY_CANONICAL_APPLICATION,
        AUTHORITY_READONLY_OBSERVATION,
        AUTHORITY_LEARNING_EVIDENCE,
        AUTHORITY_EXPLICIT_HUMAN_REVIEW,
        AUTHORITY_EXPLICIT_HUMAN_ADMISSION,
        AUTHORITY_CONTINUITY_METADATA,
    }
)

QUERY_WHY = "why"
QUERY_WHAT_CHANGED = "what_changed"
QUERY_CAPABILITY_PROVENANCE = "capability_provenance"
QUERY_WHY_NO_ACTION = "why_no_action"
QUERY_RESUME_LINEAGE = "resume_lineage"
QUERY_LINEAGE = "lineage"
ACTIVITY_QUERY_KINDS = frozenset(
    {
        QUERY_WHY,
        QUERY_WHAT_CHANGED,
        QUERY_CAPABILITY_PROVENANCE,
        QUERY_WHY_NO_ACTION,
        QUERY_RESUME_LINEAGE,
        QUERY_LINEAGE,
    }
)

MAX_REF_LENGTH = 1024
MAX_REFS_PER_FIELD = 256
MAX_EVENT_KEY_LENGTH = 1024
MAX_OUTCOME_LENGTH = 256
DEFAULT_QUERY_LIMIT = 256
MAX_QUERY_LIMIT = 2048
DEFAULT_QUERY_DEPTH = 8
MAX_QUERY_DEPTH = 32


class ActivityLedgerError(RuntimeError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def safe_sha256_payload(value: Any) -> str:
    """Return a projection hash without letting serialization failures escape.

    Activity Ledger hooks run strictly after or beside authoritative product work.
    Their argument construction therefore has to be just as fail-soft as
    ``append_best_effort`` itself.  The fallback intentionally hashes only a
    textual diagnostic representation; it never becomes business truth.
    """

    try:
        return sha256_payload(value)
    except Exception:
        try:
            rendered = repr(value)
        except Exception:
            try:
                rendered = f"<{type(value).__module__}.{type(value).__qualname__}>"
            except Exception:
                rendered = "<unrepresentable-projection-value>"
        return "sha256:" + sha256(rendered.encode("utf-8", errors="backslashreplace")).hexdigest()


def file_sha256(path: str | Path) -> str:
    target = Path(path).expanduser().resolve(strict=False)
    digest = sha256()
    try:
        with target.open("rb") as stream:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as exc:
        raise ActivityLedgerError(f"ACTIVITY_LEDGER_SOURCE_READ_FAILED:{type(exc).__name__}:{exc}") from exc
    return "sha256:" + digest.hexdigest()


def _validate_ref(value: Any, *, code: str, allow_empty: bool = False) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > MAX_REF_LENGTH or any(ord(ch) < 32 for ch in text):
        raise ActivityLedgerError(code)
    return text


def _validate_sha256(value: Any, *, code: str, allow_empty: bool = True) -> str:
    text = _stable_text(value).lower()
    if not text and allow_empty:
        return ""
    if not text.startswith("sha256:") or len(text) != 71:
        raise ActivityLedgerError(code)
    try:
        int(text[7:], 16)
    except ValueError as exc:
        raise ActivityLedgerError(code) from exc
    return text


def _normalize_refs(values: Sequence[str] | None, *, code: str) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ActivityLedgerError(code)
    if len(values) > MAX_REFS_PER_FIELD:
        raise ActivityLedgerError(code)
    result: list[str] = []
    for value in values:
        item = _validate_ref(value, code=code)
        if item not in result:
            result.append(item)
    return tuple(result)


def _state_hash(payload: Mapping[str, Any]) -> str:
    semantic = {key: value for key, value in payload.items() if key != "state_hash"}
    return sha256_payload(semantic)


def _record_hash(payload: Mapping[str, Any]) -> str:
    semantic = {key: value for key, value in payload.items() if key != "record_hash"}
    return sha256_payload(semantic)


def activity_record_id(event_key: str) -> str:
    key = _validate_ref(event_key, code="ACTIVITY_LEDGER_EVENT_KEY_INVALID")
    if len(key) > MAX_EVENT_KEY_LENGTH:
        raise ActivityLedgerError("ACTIVITY_LEDGER_EVENT_KEY_INVALID")
    return "activity." + sha256(key.encode("utf-8")).hexdigest()[:32]


def typed_ref(kind: str, value: Any) -> str:
    normalized_kind = _stable_text(kind).lower().replace("_", "-")
    if not normalized_kind or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-." for ch in normalized_kind):
        raise ActivityLedgerError("ACTIVITY_LEDGER_REF_KIND_INVALID")
    normalized_value = _validate_ref(value, code="ACTIVITY_LEDGER_REF_VALUE_INVALID")
    if normalized_value.startswith(normalized_kind + ":"):
        return normalized_value
    return f"{normalized_kind}:{normalized_value}"


def safe_typed_ref(kind: str, value: Any) -> str:
    """Build a typed projection reference without affecting the caller on error."""

    try:
        return typed_ref(kind, value)
    except Exception:
        return typed_ref(kind, safe_sha256_payload(value))


def _is_no_action_outcome(value: Any) -> bool:
    outcome = _stable_text(value).upper()
    if outcome in {
        "NO_ACTION",
        "ALREADY_SATISFIED",
        "GOAL_ALREADY_SATISFIED",
        "NOOP",
        "NO_OP",
    }:
        return True
    return outcome.endswith("_ALREADY_SATISFIED") or outcome.endswith("_NO_ACTION")


@dataclass(frozen=True, slots=True)
class ActivityRecord:
    seq: int
    record_id: str
    event_key: str
    event_type: str
    committed_at_ms: int
    subject_ref: str
    subject_revision: str
    subject_hash: str
    parent_refs: tuple[str, ...]
    source_refs: tuple[str, ...]
    outcome: str
    authority_class: str
    previous_record_hash: str
    record_hash: str
    schema: str = ACTIVITY_RECORD_SCHEMA
    contract: str = ACTIVITY_RECORD_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "seq": int(self.seq),
            "record_id": self.record_id,
            "event_key": self.event_key,
            "event_type": self.event_type,
            "committed_at_ms": int(self.committed_at_ms),
            "subject_ref": self.subject_ref,
            "subject_revision": self.subject_revision,
            "subject_hash": self.subject_hash,
            "parent_refs": list(self.parent_refs),
            "source_refs": list(self.source_refs),
            "outcome": self.outcome,
            "authority_class": self.authority_class,
            "previous_record_hash": self.previous_record_hash,
            "record_hash": self.record_hash,
            "projection_only": True,
            "business_truth_authority": False,
            "chain_of_thought_persisted": False,
            "strategy_memory_authority": False,
            "user_memory_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "automatic_resume_authority": False,
        }


_RECORD_ALLOWED_FIELDS = frozenset({
    "schema",
    "contract",
    "seq",
    "record_id",
    "event_key",
    "event_type",
    "committed_at_ms",
    "subject_ref",
    "subject_revision",
    "subject_hash",
    "parent_refs",
    "source_refs",
    "outcome",
    "authority_class",
    "previous_record_hash",
    "record_hash",
    "projection_only",
    "business_truth_authority",
    "chain_of_thought_persisted",
    "strategy_memory_authority",
    "user_memory_authority",
    "runtime_plan_authority",
    "runner_authority",
    "input_authority",
    "automatic_resume_authority",
})


def _record_from_mapping(value: Mapping[str, Any]) -> ActivityRecord:
    data = value
    if any(key not in _RECORD_ALLOWED_FIELDS for key in data):
        raise ActivityLedgerError("ACTIVITY_LEDGER_RECORD_ADDITIONAL_FIELD")
    if _stable_text(data.get("schema")) != ACTIVITY_RECORD_SCHEMA:
        raise ActivityLedgerError("ACTIVITY_LEDGER_RECORD_SCHEMA_INVALID")
    if _stable_text(data.get("contract")) != ACTIVITY_RECORD_CONTRACT:
        raise ActivityLedgerError("ACTIVITY_LEDGER_RECORD_CONTRACT_INVALID")
    seq = data.get("seq")
    committed_at_ms = data.get("committed_at_ms")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        raise ActivityLedgerError("ACTIVITY_LEDGER_RECORD_SEQ_INVALID")
    if isinstance(committed_at_ms, bool) or not isinstance(committed_at_ms, int) or committed_at_ms < 0:
        raise ActivityLedgerError("ACTIVITY_LEDGER_RECORD_TIME_INVALID")
    event_key = _validate_ref(data.get("event_key"), code="ACTIVITY_LEDGER_EVENT_KEY_INVALID")
    if len(event_key) > MAX_EVENT_KEY_LENGTH:
        raise ActivityLedgerError("ACTIVITY_LEDGER_EVENT_KEY_INVALID")
    event_type = _stable_text(data.get("event_type"))
    if event_type not in ACTIVITY_EVENT_TYPES:
        raise ActivityLedgerError("ACTIVITY_LEDGER_EVENT_TYPE_INVALID")
    authority_class = _stable_text(data.get("authority_class"))
    if authority_class not in ACTIVITY_AUTHORITY_CLASSES:
        raise ActivityLedgerError("ACTIVITY_LEDGER_AUTHORITY_CLASS_INVALID")
    outcome = _stable_text(data.get("outcome"))
    if not outcome or len(outcome) > MAX_OUTCOME_LENGTH or any(ord(ch) < 32 for ch in outcome):
        raise ActivityLedgerError("ACTIVITY_LEDGER_OUTCOME_INVALID")
    previous_hash = _validate_sha256(
        data.get("previous_record_hash"), code="ACTIVITY_LEDGER_PREVIOUS_HASH_INVALID", allow_empty=True
    )
    record = ActivityRecord(
        seq=int(seq),
        record_id=_validate_ref(data.get("record_id"), code="ACTIVITY_LEDGER_RECORD_ID_INVALID"),
        event_key=event_key,
        event_type=event_type,
        committed_at_ms=int(committed_at_ms),
        subject_ref=_validate_ref(data.get("subject_ref"), code="ACTIVITY_LEDGER_SUBJECT_REF_INVALID"),
        subject_revision=_validate_ref(
            data.get("subject_revision"), code="ACTIVITY_LEDGER_SUBJECT_REVISION_INVALID", allow_empty=True
        ),
        subject_hash=_validate_sha256(
            data.get("subject_hash"), code="ACTIVITY_LEDGER_SUBJECT_HASH_INVALID", allow_empty=True
        ),
        parent_refs=_normalize_refs(data.get("parent_refs", []), code="ACTIVITY_LEDGER_PARENT_REFS_INVALID"),
        source_refs=_normalize_refs(data.get("source_refs", []), code="ACTIVITY_LEDGER_SOURCE_REFS_INVALID"),
        outcome=outcome,
        authority_class=authority_class,
        previous_record_hash=previous_hash,
        record_hash=_validate_sha256(data.get("record_hash"), code="ACTIVITY_LEDGER_RECORD_HASH_INVALID", allow_empty=False),
    )
    expected_id = activity_record_id(record.event_key)
    if record.record_id != expected_id:
        raise ActivityLedgerError("ACTIVITY_LEDGER_RECORD_ID_MISMATCH")
    expected_hash = _record_hash({
        "schema": record.schema,
        "contract": record.contract,
        "seq": int(record.seq),
        "record_id": record.record_id,
        "event_key": record.event_key,
        "event_type": record.event_type,
        "committed_at_ms": int(record.committed_at_ms),
        "subject_ref": record.subject_ref,
        "subject_revision": record.subject_revision,
        "subject_hash": record.subject_hash,
        "parent_refs": list(record.parent_refs),
        "source_refs": list(record.source_refs),
        "outcome": record.outcome,
        "authority_class": record.authority_class,
        "previous_record_hash": record.previous_record_hash,
    })
    if record.record_hash != expected_hash:
        raise ActivityLedgerError("ACTIVITY_LEDGER_RECORD_HASH_MISMATCH")
    return record


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": ACTIVITY_LEDGER_STATE_SCHEMA,
        "contract": ACTIVITY_LEDGER_STATE_CONTRACT,
        "revision": 0,
        "records": [],
        "state_hash": "",
    }
    payload["state_hash"] = _state_hash(payload)
    return payload


def _validate_state(value: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(value)
    if _stable_text(data.get("schema")) != ACTIVITY_LEDGER_STATE_SCHEMA:
        raise ActivityLedgerError("ACTIVITY_LEDGER_STATE_SCHEMA_INVALID")
    if _stable_text(data.get("contract")) != ACTIVITY_LEDGER_STATE_CONTRACT:
        raise ActivityLedgerError("ACTIVITY_LEDGER_STATE_CONTRACT_INVALID")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ActivityLedgerError("ACTIVITY_LEDGER_STATE_REVISION_INVALID")
    records_raw = data.get("records")
    if not isinstance(records_raw, list) or any(not isinstance(item, Mapping) for item in records_raw):
        raise ActivityLedgerError("ACTIVITY_LEDGER_STATE_RECORDS_INVALID")
    records = [_record_from_mapping(item) for item in records_raw]
    if int(revision) != len(records):
        raise ActivityLedgerError("ACTIVITY_LEDGER_STATE_REVISION_RECORD_COUNT_MISMATCH")
    previous_hash = ""
    event_keys: set[str] = set()
    record_ids: set[str] = set()
    for index, record in enumerate(records, start=1):
        if record.seq != index:
            raise ActivityLedgerError("ACTIVITY_LEDGER_SEQUENCE_GAP")
        if record.previous_record_hash != previous_hash:
            raise ActivityLedgerError("ACTIVITY_LEDGER_HASH_CHAIN_BROKEN")
        if record.event_key in event_keys or record.record_id in record_ids:
            raise ActivityLedgerError("ACTIVITY_LEDGER_DUPLICATE_EVENT_IDENTITY")
        event_keys.add(record.event_key)
        record_ids.add(record.record_id)
        previous_hash = record.record_hash
    if _stable_text(data.get("state_hash")) != _state_hash(data):
        raise ActivityLedgerError("ACTIVITY_LEDGER_STATE_HASH_MISMATCH")
    data["records"] = [record.to_dict() for record in records]
    return data


class ActivityLedgerRepository:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.path = self.root / ACTIVITY_LEDGER_FILENAME
        self._lock_path = self.root / f".{ACTIVITY_LEDGER_FILENAME}.lock"
        self._thread_lock = threading.RLock()
        self._validated: tuple[bytes, dict[str, Any], bytes] | None = None
        self._row_cache = None

    @contextmanager
    def _exclusive_file_lock(self, *, create: bool = True) -> Iterator[None]:
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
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

    @observe_background_work("execution_prepare.ledger.load")
    def _load_unlocked(self, *, for_append: bool = False) -> dict[str, Any]:
        if not self.path.exists():
            return _empty_state()
        try:
            raw = self.path.read_bytes()
            # Only an exact match under the writer lock proves the same chain.
            # Public reads always decode their own independent records.
            if for_append and self._validated and raw == self._validated[0]:
                previous = self._validated[1]
                return dict(previous, records=list(previous["records"]))
            if raw.startswith(b"SQLite format 3\0"):
                return self._read_rows(raw, for_append)
            payload = json.loads(raw.decode("utf-8"))
        except ActivityLedgerError:
            raise
        except (OSError, ValueError, TypeError, sqlite3.Error, zlib.error) as exc:
            raise ActivityLedgerError(f"ACTIVITY_LEDGER_READ_FAILED:{type(exc).__name__}:{exc}") from exc
        if not isinstance(payload, Mapping):
            raise ActivityLedgerError("ACTIVITY_LEDGER_STATE_OBJECT_REQUIRED")
        return _validate_state(payload)

    def _read_rows(self, raw, for_append):
        # A rollback journal must be recovered by SQLite before accepting a cache hit.
        if (for_append and self._row_cache and raw == self._row_cache[0]
                and not Path(str(self.path) + "-journal").exists()):
            return self._row_cache[1]
        with closing(sqlite3.connect(self.path)) as db:
            revision, digest = db.execute("SELECT revision,digest FROM head WHERE id=1").fetchone()
            records = [json.loads(zlib.decompress(body)) for body, in
                       db.execute("SELECT body FROM events ORDER BY seq")]
        state = _validate_state(dict(_empty_state(), records=records, revision=revision, state_hash=digest))
        if for_append:
            self._cache_chain(state)
        return state

    def _cache_chain(self, state):
        # Canonical sorted JSON places revision AFTER records. Keep the SHA
        # prefix open so appending does not re-encode or re-hash history.
        header = dict(state, records=[])
        del header["state_hash"]
        prefix = _canonical_json(header).split('"records":[]', 1)[0] + '"records":['
        digest = sha256(prefix.encode())
        entries = {}
        for item in state["records"]:
            if entries:
                digest.update(b",")
            digest.update(_canonical_json(item).encode())
            entries[item["event_key"]] = item
        self._row_cache = (self.path.read_bytes(), state, digest, entries)

    @staticmethod
    def _write_rows(db, records, revision, digest):
        db.executemany("INSERT INTO events VALUES (?,?)", (
            (item["seq"], zlib.compress(_canonical_json(item).encode(), 1)) for item in records))
        db.execute("INSERT OR REPLACE INTO head VALUES (1,?,?)", (revision, digest))

    def _convert_chain(self, state):
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False, suffix=".tmp") as handle:
            temp = Path(handle.name)
        try:
            with closing(sqlite3.connect(temp)) as db, db:
                db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY, body BLOB NOT NULL)")
                db.execute("CREATE TABLE head(id INTEGER PRIMARY KEY, revision INTEGER, digest TEXT)")
                self._write_rows(db, state["records"], state["revision"], state["state_hash"])
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)
        self._validated = None
        self._cache_chain(state)

    @observe_background_work("execution_prepare.ledger.append_row")
    def _append_row(self, state, record):
        _, _, prefix, entries = self._row_cache
        item = record.to_dict()
        prefix = prefix.copy()
        prefix.update(b"," + _canonical_json(item).encode())
        digest = prefix.copy()
        header = dict(state, records=[], revision=record.seq)
        del header["state_hash"]
        digest.update(b"]" + _canonical_json(header).split('"records":[]', 1)[1].encode())
        value = "sha256:" + digest.hexdigest()
        with closing(sqlite3.connect(self.path)) as db, db:
            self._write_rows(db, (item,), record.seq, value)
        raw = self.path.read_bytes()
        state["records"].append(item)
        state.update(revision=record.seq, state_hash=value)
        entries[record.event_key] = item
        self._row_cache = (raw, state, prefix, entries)

    def counts(self) -> tuple[int, int]:
        """Report health from the exact validated chain without exporting its mutable rows."""
        with self._thread_lock:
            if not self._lock_path.is_file():
                state = self._load_unlocked()
            else:
                with self._exclusive_file_lock(create=False):
                    state = self._load_unlocked(for_append=True)
            return state["revision"], len(state["records"])

    def load(self) -> dict[str, Any]:
        with self._thread_lock:
            if not self._lock_path.is_file():
                return self._load_unlocked()
            with self._exclusive_file_lock(create=False):
                return self._load_unlocked()

    def _atomic_write_unlocked(self, payload: Mapping[str, Any]) -> None:
        state = _validate_state(payload)
        self._validated = None
        self._persist_validated_state_unlocked(state)

    def _encoded_parts(self, state: dict[str, Any]) -> tuple[bytes, bytes, bytes]:
        # Reuse the canonical array prefix only for an append to the validated
        # chain. Keep the v1 state hash over exactly the original sorted JSON.
        rows = state["records"]
        if rows and self._validated and rows[:-1] == self._validated[1]["records"]:
            prefix = self._validated[2]
            records = b"".join((prefix, b"," if prefix else b"", _canonical_json(rows[-1]).encode()))
        else:
            records = _canonical_json(rows)[1:-1].encode()
        header = dict(state, records=[])
        left, right = _canonical_json(header).encode().split(b'"records":[]', 1)
        return left + b'"records":[', records, b']' + right

    @observe_background_work("execution_prepare.ledger.write")
    def _persist_validated_state_unlocked(self, state: dict[str, Any]) -> None:
        prefix, records, suffix = self._encoded_parts(state)
        encoded = b"".join((prefix, records, suffix, b"\n"))
        self.root.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                dir=self.root,
                delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            self._validated = (encoded, state, records)
            temp_path = None
            try:
                directory_fd = os.open(self.root, os.O_RDONLY)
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

    def append(
        self,
        *,
        event_key: str,
        event_type: str,
        committed_at_ms: int,
        subject_ref: str,
        subject_revision: str = "",
        subject_hash: str = "",
        parent_refs: Sequence[str] = (),
        source_refs: Sequence[str] = (),
        outcome: str,
        authority_class: str,
    ) -> tuple[ActivityRecord, bool]:
        with self._thread_lock:
            with self._exclusive_file_lock():
                state = self._load_unlocked(for_append=True)
                normalized_event_key = _validate_ref(event_key, code="ACTIVITY_LEDGER_EVENT_KEY_INVALID")
                row_mode = self._row_cache is not None and state is self._row_cache[1]
                existing_raw = self._row_cache[3].get(normalized_event_key) if row_mode else next(
                    (item for item in state["records"] if _stable_text(item.get("event_key")) == normalized_event_key),
                    None,
                )
                previous_hash = _stable_text(state["records"][-1].get("record_hash")) if state["records"] else ""
                seq = int(state["revision"]) + 1
                base = {
                    "schema": ACTIVITY_RECORD_SCHEMA,
                    "contract": ACTIVITY_RECORD_CONTRACT,
                    "seq": seq,
                    "record_id": activity_record_id(normalized_event_key),
                    "event_key": normalized_event_key,
                    "event_type": _stable_text(event_type),
                    "committed_at_ms": int(committed_at_ms),
                    "subject_ref": _validate_ref(subject_ref, code="ACTIVITY_LEDGER_SUBJECT_REF_INVALID"),
                    "subject_revision": _validate_ref(
                        subject_revision, code="ACTIVITY_LEDGER_SUBJECT_REVISION_INVALID", allow_empty=True
                    ),
                    "subject_hash": _validate_sha256(
                        subject_hash, code="ACTIVITY_LEDGER_SUBJECT_HASH_INVALID", allow_empty=True
                    ),
                    "parent_refs": list(_normalize_refs(parent_refs, code="ACTIVITY_LEDGER_PARENT_REFS_INVALID")),
                    "source_refs": list(_normalize_refs(source_refs, code="ACTIVITY_LEDGER_SOURCE_REFS_INVALID")),
                    "outcome": _stable_text(outcome),
                    "authority_class": _stable_text(authority_class),
                    "previous_record_hash": previous_hash,
                    "record_hash": "",
                }
                if base["event_type"] not in ACTIVITY_EVENT_TYPES:
                    raise ActivityLedgerError("ACTIVITY_LEDGER_EVENT_TYPE_INVALID")
                if base["authority_class"] not in ACTIVITY_AUTHORITY_CLASSES:
                    raise ActivityLedgerError("ACTIVITY_LEDGER_AUTHORITY_CLASS_INVALID")
                if not base["outcome"] or len(base["outcome"]) > MAX_OUTCOME_LENGTH:
                    raise ActivityLedgerError("ACTIVITY_LEDGER_OUTCOME_INVALID")
                if isinstance(committed_at_ms, bool) or int(committed_at_ms) < 0:
                    raise ActivityLedgerError("ACTIVITY_LEDGER_RECORD_TIME_INVALID")
                base["record_hash"] = _record_hash(base)
                record = _record_from_mapping(base)
                if existing_raw is not None:
                    existing = _record_from_mapping(existing_raw)
                    semantic_fields = (
                        "event_type",
                        "subject_ref",
                        "subject_revision",
                        "subject_hash",
                        "parent_refs",
                        "source_refs",
                        "outcome",
                        "authority_class",
                    )
                    if any(getattr(existing, field) != getattr(record, field) for field in semantic_fields):
                        raise ActivityLedgerError("ACTIVITY_LEDGER_EVENT_KEY_CONFLICT")
                    return existing, True
                if row_mode:
                    self._append_row(state, record)
                    return record, False
                state["records"].append(record.to_dict())
                state["revision"] = seq
                del state["state_hash"]
                digest = sha256()
                for part in self._encoded_parts(state):
                    digest.update(part)
                state["state_hash"] = "sha256:" + digest.hexdigest()
                if seq >= _ROW_STORAGE_THRESHOLD:
                    self._convert_chain(state)
                else:
                    self._persist_validated_state_unlocked(state)
                return record, False


class ActivityLedgerService:
    """Product provenance projection with no execution or business-truth authority."""

    def __init__(self, root: str | Path, *, now_ms=None) -> None:
        self.repository = ActivityLedgerRepository(root)
        self._now_ms = now_ms or (lambda: __import__("time").time_ns() // 1_000_000)
        self._health_lock = threading.RLock()
        self._last_error = ""
        self._append_failure_count = 0
        # The ledger is a projection, never product business truth.  Existing
        # corruption must therefore degrade the projection rather than prevent
        # Resident/product startup.  Every read/append still validates the durable
        # chain and will fail closed for the ledger itself.
        try:
            self.repository.counts()
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}:{exc}"

    @property
    def root(self) -> Path:
        return self.repository.root

    def append(
        self,
        *,
        event_key: str,
        event_type: str,
        subject_ref: str,
        subject_revision: str = "",
        subject_hash: str = "",
        parent_refs: Sequence[str] = (),
        source_refs: Sequence[str] = (),
        outcome: str,
        authority_class: str,
        committed_at_ms: int | None = None,
    ) -> dict[str, Any]:
        record, already_recorded = self.repository.append(
            event_key=event_key,
            event_type=event_type,
            committed_at_ms=int(self._now_ms() if committed_at_ms is None else committed_at_ms),
            subject_ref=subject_ref,
            subject_revision=subject_revision,
            subject_hash=subject_hash,
            parent_refs=parent_refs,
            source_refs=source_refs,
            outcome=outcome,
            authority_class=authority_class,
        )
        with self._health_lock:
            self._last_error = ""
        return {
            "record": record.to_dict(),
            "already_recorded": bool(already_recorded),
            "append_only": True,
            "projection_only": True,
            "business_truth_authority": False,
        }

    def append_best_effort(self, **kwargs: Any) -> dict[str, Any]:
        try:
            return {"ok": True, **self.append(**kwargs)}
        except Exception as exc:
            with self._health_lock:
                self._append_failure_count += 1
                self._last_error = f"{type(exc).__name__}:{exc}"
            return {
                "ok": False,
                "reason": "ACTIVITY_LEDGER_PROJECTION_APPEND_FAILED",
                "detail": f"{type(exc).__name__}:{exc}",
                "projection_only": True,
                "business_operation_changed": False,
                "business_truth_authority": False,
            }

    def health(self) -> dict[str, Any]:
        try:
            revision, count = self.repository.counts()
            durable_error = ""
        except Exception as exc:
            revision, count = -1, 0
            durable_error = f"{type(exc).__name__}:{exc}"
        with self._health_lock:
            last_error = durable_error or self._last_error
            failure_count = int(self._append_failure_count)
        return {
            "schema": ACTIVITY_LEDGER_SCHEMA,
            "contract": ACTIVITY_LEDGER_CONTRACT,
            "available": not bool(durable_error),
            "degraded": bool(last_error),
            "revision": revision,
            "record_count": count,
            "path": str(self.repository.path),
            "last_error": last_error,
            "append_failure_count": failure_count,
            "append_only": True,
            "projection_only": True,
            "restart_replay_queryable": True,
            "business_truth_authority": False,
            "result_receipt_trace_evidence_replaced": False,
            "chain_of_thought_persisted": False,
            "strategy_memory_authority": False,
            "user_memory_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "automatic_resume_authority": False,
        }

    def recent(self, *, limit: int = 50) -> dict[str, Any]:
        requested = int(limit)
        if requested < 1 or requested > MAX_QUERY_LIMIT:
            raise ActivityLedgerError("ACTIVITY_LEDGER_QUERY_LIMIT_INVALID")
        state = self.repository.load()
        records = list(state.get("records", []) or [])[-requested:]
        return self._projection("recent", "", records, state)

    @staticmethod
    def _record_refs(record: Mapping[str, Any]) -> set[str]:
        refs = {_stable_text(record.get("subject_ref"))}
        refs.update(_stable_text(item) for item in list(record.get("parent_refs", []) or []))
        refs.update(_stable_text(item) for item in list(record.get("source_refs", []) or []))
        return {item for item in refs if item}

    def query(
        self,
        *,
        query_kind: str,
        subject_ref: str,
        max_depth: int = DEFAULT_QUERY_DEPTH,
        limit: int = DEFAULT_QUERY_LIMIT,
    ) -> dict[str, Any]:
        kind = _stable_text(query_kind)
        if kind not in ACTIVITY_QUERY_KINDS:
            raise ActivityLedgerError("ACTIVITY_LEDGER_QUERY_KIND_INVALID")
        subject = _validate_ref(subject_ref, code="ACTIVITY_LEDGER_QUERY_SUBJECT_INVALID")
        depth_limit = int(max_depth)
        record_limit = int(limit)
        if depth_limit < 0 or depth_limit > MAX_QUERY_DEPTH:
            raise ActivityLedgerError("ACTIVITY_LEDGER_QUERY_DEPTH_INVALID")
        if record_limit < 1 or record_limit > MAX_QUERY_LIMIT:
            raise ActivityLedgerError("ACTIVITY_LEDGER_QUERY_LIMIT_INVALID")
        state = self.repository.load()
        records = [dict(item) for item in list(state.get("records", []) or [])]

        def seed_matches(record: Mapping[str, Any]) -> bool:
            refs = self._record_refs(record)
            if subject not in refs:
                return False
            if kind == QUERY_WHY_NO_ACTION:
                return _stable_text(record.get("event_type")) == EVENT_GOAL_DISPOSITION and _stable_text(
                    record.get("outcome")
                ) and _is_no_action_outcome(record.get("outcome"))
            return True

        selected_ids: set[str] = set()
        frontier_refs: set[str] = {subject}
        visited_refs: set[str] = set()
        for depth in range(depth_limit + 1):
            if not frontier_refs or len(selected_ids) >= record_limit:
                break
            current_refs = frontier_refs - visited_refs
            if not current_refs:
                break
            visited_refs.update(current_refs)
            next_refs: set[str] = set()
            for record in reversed(records):
                if len(selected_ids) >= record_limit:
                    break
                refs = self._record_refs(record)
                matches = bool(refs & current_refs)
                if depth == 0 and kind == QUERY_WHY_NO_ACTION:
                    matches = seed_matches(record)
                if not matches:
                    continue
                record_id = _stable_text(record.get("record_id"))
                if record_id in selected_ids:
                    continue
                selected_ids.add(record_id)
                next_refs.update(refs)
            frontier_refs.update(next_refs)
        selected = [record for record in records if _stable_text(record.get("record_id")) in selected_ids]
        if kind == QUERY_WHY_NO_ACTION:
            no_action_ids = {
                _stable_text(record.get("record_id"))
                for record in selected
                if _stable_text(record.get("event_type")) == EVENT_GOAL_DISPOSITION
                and _is_no_action_outcome(record.get("outcome"))
            }
            if not no_action_ids:
                selected = []
        return self._projection(kind, subject, selected[-record_limit:], state)

    @staticmethod
    def _projection(query_kind: str, subject_ref: str, records: Sequence[Mapping[str, Any]], state: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "schema": ACTIVITY_LEDGER_SCHEMA,
            "contract": ACTIVITY_LEDGER_CONTRACT,
            "query_kind": str(query_kind),
            "subject_ref": str(subject_ref),
            "repository_revision": int(state.get("revision", 0)),
            "record_count": len(records),
            "records": [deepcopy(dict(item)) for item in records],
            "read_only": True,
            "append_only": True,
            "restart_replay_queryable": True,
            "projection_only": True,
            "business_truth_authority": False,
            "result_receipt_trace_evidence_replaced": False,
            "chain_of_thought_persisted": False,
            "runtime_state_restored": False,
            "runner_restored": False,
            "input_ownership_restored": False,
            "automatic_resume": False,
            "automatic_resume_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "execution_authority": False,
        }


__all__ = [
    "ACTIVITY_AUTHORITY_CLASSES",
    "ACTIVITY_EVENT_TYPES",
    "ACTIVITY_LEDGER_CONTRACT",
    "ACTIVITY_LEDGER_SCHEMA",
    "ACTIVITY_QUERY_KINDS",
    "AUTHORITY_CANONICAL_APPLICATION",
    "AUTHORITY_CONTINUITY_METADATA",
    "AUTHORITY_EXPLICIT_HUMAN_ADMISSION",
    "AUTHORITY_EXPLICIT_HUMAN_REVIEW",
    "AUTHORITY_LEARNING_EVIDENCE",
    "AUTHORITY_PRODUCT_REQUEST",
    "AUTHORITY_READONLY_OBSERVATION",
    "EVENT_BLUEPRINT_MATERIALIZED",
    "EVENT_CANONICAL_RUN_SUBMITTED",
    "EVENT_CANONICAL_RUN_TERMINAL",
    "EVENT_CAPABILITY_ADMISSION_COMMITTED",
    "EVENT_GOAL_DISPOSITION",
    "EVENT_GOAL_SUBMITTED",
    "EVENT_HUMAN_REVIEW_COMMITTED",
    "EVENT_LEARNING_EVIDENCE_COMMITTED",
    "EVENT_OBSERVATION_COMMITTED",
    "EVENT_POST_OBSERVATION",
    "EVENT_SEMANTIC_ADMISSION",
    "EVENT_SEMANTIC_PROPOSAL",
    "EVENT_UNRESOLVED_WORK_RECORDED",
    "EVENT_UNRESOLVED_WORK_TERMINALIZED",
    "QUERY_CAPABILITY_PROVENANCE",
    "QUERY_LINEAGE",
    "QUERY_RESUME_LINEAGE",
    "QUERY_WHAT_CHANGED",
    "QUERY_WHY",
    "QUERY_WHY_NO_ACTION",
    "ActivityLedgerError",
    "ActivityLedgerRepository",
    "ActivityLedgerService",
    "ActivityRecord",
    "activity_record_id",
    "file_sha256",
    "safe_sha256_payload",
    "safe_typed_ref",
    "sha256_payload",
    "typed_ref",
]
