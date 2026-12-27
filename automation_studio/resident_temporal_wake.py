from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""V4.448.0 durable temporal-wake + continuity state foundation.

This product-owned service persists only stable task intent and temporal event metadata.
It deliberately does *not* serialize or restore RuntimePlan/Runner/Input/FrameLease/Capture/
MCP/worker/authorization state.  The normal ResidentProductProcess poll loop calls
``reconcile``; there is no hidden scheduler thread and no execution authority here.

A due wake becomes a durable event carrying a fresh-reentry requirement.  The event is
an invitation for a later product layer/Brain turn to reassess, never an automatic
continuation of an old run.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import uuid
from typing import Any, Iterator, Mapping, Sequence


TEMPORAL_WAKE_STATE_SCHEMA = "resident_temporal_wake_state_v0_1"
TEMPORAL_WAKE_SERVICE_SCHEMA = "resident_temporal_wake_service_v0_1"
TEMPORAL_WAKE_EVENT_SCHEMA = "resident_temporal_wake_event_v0_1"
TEMPORAL_WAKE_SPEC_SCHEMA = "resident_temporal_wake_spec_v0_1"
TEMPORAL_WAKE_CONTRACT = (
    "product_owned_durable_task_intent_at_time_wake_event_cursor_ack_missed_downtime_reconciliation_"
    "checkpoint_last_verified_step_unknown_effect_revalidation_requirements_fresh_brain_reassessment_only_"
    "no_old_request_runtimeplan_runner_input_framelease_capture_mcp_worker_authorization_restore_no_hidden_scheduler_v0_1"
)

WAKE_KIND_AT_TIME = "AT_TIME"
WAKE_STATUS_SCHEDULED = "SCHEDULED"
WAKE_STATUS_FIRED = "FIRED"
WAKE_STATUS_CANCELLED = "CANCELLED"
EVENT_STATUS_PENDING = "PENDING"
EVENT_STATUS_ACKNOWLEDGED = "ACKNOWLEDGED"

DEFAULT_REVALIDATION_REQUIREMENTS = (
    "PERMISSIONS",
    "TARGET",
    "PROVIDER",
    "ENVIRONMENT",
    "EVIDENCE",
)
ALLOWED_REVALIDATION_REQUIREMENTS = frozenset(DEFAULT_REVALIDATION_REQUIREMENTS)
MAX_RECORDS = 512
MAX_EVENTS = 2048
MAX_TEXT = 1024

_FORBIDDEN_KEYS = frozenset(
    {
        "runner",
        "runner_state",
        "runtime_plan",
        "runtimeplan",
        "runtime_state",
        "input_ownership",
        "inputownership",
        "held_keys",
        "held_mouse_buttons",
        "frame_lease",
        "framelease",
        "capture_subscription",
        "mcp_session",
        "worker_process",
        "authorization",
        "resolved_runtime_target",
        "action_target",
        "window_handle",
        "hwnd",
        "pid",
    }
)

_STATE_FIELDS = frozenset(
    {
        "schema",
        "contract",
        "revision",
        "next_cursor",
        "wake_specs",
        "events",
        "last_reconciled_at_ms",
        "state_hash",
    }
)
_SPEC_FIELDS = frozenset(
    {
        "schema",
        "wake_id",
        "task_ref",
        "goal_ref",
        "wake_kind",
        "due_at_ms",
        "checkpoint_ref",
        "last_verified_step",
        "unknown_effect",
        "revalidation_requirements",
        "continuity_work_id",
        "created_at_ms",
        "updated_at_ms",
        "status",
        "event_id",
        "event_cursor",
        "fired_at_ms",
        "cancelled_at_ms",
    }
)
_EVENT_FIELDS = frozenset(
    {
        "schema",
        "event_id",
        "cursor",
        "event_kind",
        "wake_id",
        "task_ref",
        "goal_ref",
        "due_at_ms",
        "fired_at_ms",
        "missed_during_downtime",
        "checkpoint_ref",
        "last_verified_step",
        "unknown_effect",
        "revalidation_requirements",
        "continuity_work_id",
        "status",
        "acknowledged_at_ms",
        "needs_brain_reassessment",
        "fresh_request_required",
        "fresh_evidence_required",
        "stale_execution_tickets_invalidated",
        "old_request_resumed",
        "old_run_resumed",
        "runtime_plan_restored",
        "runner_restored",
        "input_ownership_restored",
        "framelease_restored",
        "capture_subscription_restored",
        "mcp_session_restored",
        "worker_process_restored",
        "authorization_restored",
        "execution_authority",
    }
)


class ResidentTemporalWakeError(ValueError):
    pass


def _now_ms() -> int:
    return max(1, int(time.time() * 1000))


def _text(value: Any, *, code: str, allow_empty: bool = False, limit: int = MAX_TEXT) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 32 for ch in text):
        raise ResidentTemporalWakeError(code)
    return text


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _state_hash(payload: Mapping[str, Any]) -> str:
    clean = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return "sha256:" + sha256(_canonical(clean).encode("utf-8")).hexdigest()


def _validate_no_live_state(value: Any, *, path: str = "state") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized = str(key).strip().lower()
            if normalized in _FORBIDDEN_KEYS:
                raise ResidentTemporalWakeError(f"TEMPORAL_WAKE_FORBIDDEN_RUNTIME_FIELD:{path}.{key}")
            _validate_no_live_state(item, path=f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate_no_live_state(item, path=f"{path}[{index}]")


def _require_exact_fields(data: Mapping[str, Any], allowed: frozenset[str], *, code: str) -> None:
    extras = sorted(str(key) for key in data.keys() if str(key) not in allowed)
    if extras:
        raise ResidentTemporalWakeError(f"{code}:{','.join(extras[:8])}")


def _normalize_requirements(values: Sequence[str] | None) -> tuple[str, ...]:
    source = values if values is not None else DEFAULT_REVALIDATION_REQUIREMENTS
    result: list[str] = []
    for item in source:
        value = _text(item, code="TEMPORAL_WAKE_REVALIDATION_REQUIREMENT_INVALID", limit=64).upper()
        if value not in ALLOWED_REVALIDATION_REQUIREMENTS:
            raise ResidentTemporalWakeError(f"TEMPORAL_WAKE_REVALIDATION_REQUIREMENT_UNSUPPORTED:{value}")
        if value not in result:
            result.append(value)
    if not result:
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_REVALIDATION_REQUIREMENTS_REQUIRED")
    return tuple(result)


@dataclass(frozen=True, slots=True)
class TemporalWakeSpec:
    wake_id: str
    task_ref: str
    goal_ref: str
    due_at_ms: int
    checkpoint_ref: str
    last_verified_step: str
    unknown_effect: bool
    revalidation_requirements: tuple[str, ...]
    continuity_work_id: str
    created_at_ms: int
    updated_at_ms: int
    status: str = WAKE_STATUS_SCHEDULED
    event_id: str = ""
    event_cursor: int = 0
    fired_at_ms: int = 0
    cancelled_at_ms: int = 0
    schema: str = TEMPORAL_WAKE_SPEC_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "wake_id": self.wake_id,
            "task_ref": self.task_ref,
            "goal_ref": self.goal_ref,
            "wake_kind": WAKE_KIND_AT_TIME,
            "due_at_ms": int(self.due_at_ms),
            "checkpoint_ref": self.checkpoint_ref,
            "last_verified_step": self.last_verified_step,
            "unknown_effect": bool(self.unknown_effect),
            "revalidation_requirements": list(self.revalidation_requirements),
            "continuity_work_id": self.continuity_work_id,
            "created_at_ms": int(self.created_at_ms),
            "updated_at_ms": int(self.updated_at_ms),
            "status": self.status,
            "event_id": self.event_id,
            "event_cursor": int(self.event_cursor),
            "fired_at_ms": int(self.fired_at_ms),
            "cancelled_at_ms": int(self.cancelled_at_ms),
        }


@dataclass(frozen=True, slots=True)
class TemporalWakeEvent:
    event_id: str
    cursor: int
    wake_id: str
    task_ref: str
    goal_ref: str
    due_at_ms: int
    fired_at_ms: int
    missed_during_downtime: bool
    checkpoint_ref: str
    last_verified_step: str
    unknown_effect: bool
    revalidation_requirements: tuple[str, ...]
    continuity_work_id: str
    status: str = EVENT_STATUS_PENDING
    acknowledged_at_ms: int = 0
    schema: str = TEMPORAL_WAKE_EVENT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "event_id": self.event_id,
            "cursor": int(self.cursor),
            "event_kind": "TEMPORAL_WAKE_DUE",
            "wake_id": self.wake_id,
            "task_ref": self.task_ref,
            "goal_ref": self.goal_ref,
            "due_at_ms": int(self.due_at_ms),
            "fired_at_ms": int(self.fired_at_ms),
            "missed_during_downtime": bool(self.missed_during_downtime),
            "checkpoint_ref": self.checkpoint_ref,
            "last_verified_step": self.last_verified_step,
            "unknown_effect": bool(self.unknown_effect),
            "revalidation_requirements": list(self.revalidation_requirements),
            "continuity_work_id": self.continuity_work_id,
            "status": self.status,
            "acknowledged_at_ms": int(self.acknowledged_at_ms),
            "needs_brain_reassessment": True,
            "fresh_request_required": True,
            "fresh_evidence_required": True,
            "stale_execution_tickets_invalidated": True,
            "old_request_resumed": False,
            "old_run_resumed": False,
            "runtime_plan_restored": False,
            "runner_restored": False,
            "input_ownership_restored": False,
            "framelease_restored": False,
            "capture_subscription_restored": False,
            "mcp_session_restored": False,
            "worker_process_restored": False,
            "authorization_restored": False,
            "execution_authority": False,
        }


def _spec_from_mapping(raw: Mapping[str, Any]) -> TemporalWakeSpec:
    data = dict(raw)
    _validate_no_live_state(data, path="wake_spec")
    _require_exact_fields(data, _SPEC_FIELDS, code="TEMPORAL_WAKE_SPEC_UNKNOWN_FIELD")
    if str(data.get("schema", "")) != TEMPORAL_WAKE_SPEC_SCHEMA:
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_SPEC_SCHEMA_INVALID")
    if str(data.get("wake_kind", "")) != WAKE_KIND_AT_TIME:
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_KIND_UNSUPPORTED")
    status = _text(data.get("status"), code="TEMPORAL_WAKE_STATUS_INVALID", limit=32).upper()
    if status not in {WAKE_STATUS_SCHEDULED, WAKE_STATUS_FIRED, WAKE_STATUS_CANCELLED}:
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATUS_UNSUPPORTED")
    due_at_ms = int(data.get("due_at_ms", 0) or 0)
    if due_at_ms <= 0:
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_DUE_AT_INVALID")
    return TemporalWakeSpec(
        wake_id=_text(data.get("wake_id"), code="TEMPORAL_WAKE_ID_INVALID", limit=256),
        task_ref=_text(data.get("task_ref"), code="TEMPORAL_WAKE_TASK_REF_INVALID", limit=512),
        goal_ref=_text(data.get("goal_ref"), code="TEMPORAL_WAKE_GOAL_REF_INVALID", limit=512),
        due_at_ms=due_at_ms,
        checkpoint_ref=_text(data.get("checkpoint_ref"), code="TEMPORAL_WAKE_CHECKPOINT_REF_INVALID", allow_empty=True, limit=512),
        last_verified_step=_text(data.get("last_verified_step"), code="TEMPORAL_WAKE_LAST_VERIFIED_STEP_INVALID", allow_empty=True, limit=1024),
        unknown_effect=bool(data.get("unknown_effect", False)),
        revalidation_requirements=_normalize_requirements(tuple(data.get("revalidation_requirements", []) or [])),
        continuity_work_id=_text(data.get("continuity_work_id"), code="TEMPORAL_WAKE_CONTINUITY_WORK_ID_INVALID", allow_empty=True, limit=512),
        created_at_ms=int(data.get("created_at_ms", 0) or 0),
        updated_at_ms=int(data.get("updated_at_ms", 0) or 0),
        status=status,
        event_id=_text(data.get("event_id"), code="TEMPORAL_WAKE_EVENT_ID_INVALID", allow_empty=True, limit=256),
        event_cursor=int(data.get("event_cursor", 0) or 0),
        fired_at_ms=int(data.get("fired_at_ms", 0) or 0),
        cancelled_at_ms=int(data.get("cancelled_at_ms", 0) or 0),
    )


def _event_from_mapping(raw: Mapping[str, Any]) -> TemporalWakeEvent:
    data = dict(raw)
    _validate_no_live_state(data, path="wake_event")
    _require_exact_fields(data, _EVENT_FIELDS, code="TEMPORAL_WAKE_EVENT_UNKNOWN_FIELD")
    if str(data.get("schema", "")) != TEMPORAL_WAKE_EVENT_SCHEMA:
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_EVENT_SCHEMA_INVALID")
    if str(data.get("event_kind", "")) != "TEMPORAL_WAKE_DUE":
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_EVENT_KIND_INVALID")
    status = _text(data.get("status"), code="TEMPORAL_WAKE_EVENT_STATUS_INVALID", limit=32).upper()
    if status not in {EVENT_STATUS_PENDING, EVENT_STATUS_ACKNOWLEDGED}:
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_EVENT_STATUS_UNSUPPORTED")
    cursor = int(data.get("cursor", 0) or 0)
    if cursor <= 0:
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_EVENT_CURSOR_INVALID")
    return TemporalWakeEvent(
        event_id=_text(data.get("event_id"), code="TEMPORAL_WAKE_EVENT_ID_INVALID", limit=256),
        cursor=cursor,
        wake_id=_text(data.get("wake_id"), code="TEMPORAL_WAKE_ID_INVALID", limit=256),
        task_ref=_text(data.get("task_ref"), code="TEMPORAL_WAKE_TASK_REF_INVALID", limit=512),
        goal_ref=_text(data.get("goal_ref"), code="TEMPORAL_WAKE_GOAL_REF_INVALID", limit=512),
        due_at_ms=int(data.get("due_at_ms", 0) or 0),
        fired_at_ms=int(data.get("fired_at_ms", 0) or 0),
        missed_during_downtime=bool(data.get("missed_during_downtime", False)),
        checkpoint_ref=_text(data.get("checkpoint_ref"), code="TEMPORAL_WAKE_CHECKPOINT_REF_INVALID", allow_empty=True, limit=512),
        last_verified_step=_text(data.get("last_verified_step"), code="TEMPORAL_WAKE_LAST_VERIFIED_STEP_INVALID", allow_empty=True, limit=1024),
        unknown_effect=bool(data.get("unknown_effect", False)),
        revalidation_requirements=_normalize_requirements(tuple(data.get("revalidation_requirements", []) or [])),
        continuity_work_id=_text(data.get("continuity_work_id"), code="TEMPORAL_WAKE_CONTINUITY_WORK_ID_INVALID", allow_empty=True, limit=512),
        status=status,
        acknowledged_at_ms=int(data.get("acknowledged_at_ms", 0) or 0),
    )


class ResidentTemporalWakeService:
    def __init__(self, root: str | Path, *, now_ms: Any | None = None) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.path = self.root / "temporal_wake.json"
        self._lock_path = self.root / ".temporal_wake.lock"
        self._thread_lock = threading.RLock()
        self._now_ms = now_ms or _now_ms
        self._startup_reconciled = False
        self._reconcile_count = 0
        self._startup_missed_event_count = 0
        self._last_error = ""

    def _empty_state(self) -> dict[str, Any]:
        payload = {
            "schema": TEMPORAL_WAKE_STATE_SCHEMA,
            "contract": TEMPORAL_WAKE_CONTRACT,
            "revision": 0,
            "next_cursor": 1,
            "wake_specs": [],
            "events": [],
            "last_reconciled_at_ms": 0,
            "state_hash": "",
        }
        payload["state_hash"] = _state_hash(payload)
        return payload

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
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

    def _validate_state(self, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATE_OBJECT_REQUIRED")
        state = deepcopy(dict(raw))
        _validate_no_live_state(state)
        _require_exact_fields(state, _STATE_FIELDS, code="TEMPORAL_WAKE_STATE_UNKNOWN_FIELD")
        if str(state.get("schema", "")) != TEMPORAL_WAKE_STATE_SCHEMA:
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATE_SCHEMA_INVALID")
        if str(state.get("contract", "")) != TEMPORAL_WAKE_CONTRACT:
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATE_CONTRACT_INVALID")
        revision = int(state.get("revision", -1))
        next_cursor = int(state.get("next_cursor", 0))
        if revision < 0 or next_cursor <= 0:
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATE_REVISION_INVALID")
        wakes = state.get("wake_specs")
        events = state.get("events")
        if not isinstance(wakes, list) or not isinstance(events, list):
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATE_COLLECTION_INVALID")
        if len(wakes) > MAX_RECORDS or len(events) > MAX_EVENTS:
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATE_BUDGET_EXCEEDED")
        parsed_wakes = [_spec_from_mapping(item) for item in wakes if isinstance(item, Mapping)]
        parsed_events = [_event_from_mapping(item) for item in events if isinstance(item, Mapping)]
        if len(parsed_wakes) != len(wakes) or len(parsed_events) != len(events):
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATE_RECORD_INVALID")
        if len({item.wake_id for item in parsed_wakes}) != len(parsed_wakes):
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_DUPLICATE_WAKE_ID")
        if len({item.event_id for item in parsed_events}) != len(parsed_events):
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_DUPLICATE_EVENT_ID")
        if len({item.cursor for item in parsed_events}) != len(parsed_events):
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_DUPLICATE_EVENT_CURSOR")
        max_cursor = max((item.cursor for item in parsed_events), default=0)
        if next_cursor <= max_cursor:
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_NEXT_CURSOR_NOT_AHEAD")
        event_by_id = {item.event_id: item for item in parsed_events}
        fired_wake_ids: set[str] = set()
        for spec in parsed_wakes:
            if spec.status == WAKE_STATUS_FIRED:
                event = event_by_id.get(spec.event_id)
                if event is None:
                    raise ResidentTemporalWakeError("TEMPORAL_WAKE_FIRED_SPEC_EVENT_MISSING")
                if spec.event_cursor != event.cursor or spec.wake_id != event.wake_id:
                    raise ResidentTemporalWakeError("TEMPORAL_WAKE_FIRED_SPEC_EVENT_MISMATCH")
                if spec.fired_at_ms != event.fired_at_ms:
                    raise ResidentTemporalWakeError("TEMPORAL_WAKE_FIRED_TIMESTAMP_MISMATCH")
                fired_wake_ids.add(spec.wake_id)
            elif spec.event_id or spec.event_cursor or spec.fired_at_ms:
                raise ResidentTemporalWakeError("TEMPORAL_WAKE_NONFIRED_SPEC_HAS_EVENT")
        for event in parsed_events:
            if event.wake_id not in fired_wake_ids:
                raise ResidentTemporalWakeError("TEMPORAL_WAKE_ORPHAN_EVENT")
        if str(state.get("state_hash", "")) != _state_hash(state):
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_STATE_HASH_MISMATCH")
        return state

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_state()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ResidentTemporalWakeError(f"TEMPORAL_WAKE_STATE_READ_FAILED:{type(exc).__name__}:{exc}") from exc
        return self._validate_state(raw)

    def _write_unlocked(self, state: Mapping[str, Any]) -> dict[str, Any]:
        payload = deepcopy(dict(state))
        payload["state_hash"] = ""
        payload["state_hash"] = _state_hash(payload)
        payload = self._validate_state(payload)
        self.root.mkdir(parents=True, exist_ok=True)
        temp: Path | None = None
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=".temporal_wake.",
                suffix=".tmp",
                dir=self.root,
                delete=False,
            ) as handle:
                temp = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self.path)
            temp = None
            try:
                directory_fd = os.open(self.root, os.O_RDONLY)
            except (AttributeError, OSError):
                directory_fd = None
            if directory_fd is not None:
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            return payload
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except Exception:
                    pass

    def record_diagnostic_error(self, exc: BaseException | str) -> None:
        """Record fail-soft product-loop diagnostics without changing durable wake truth."""
        if isinstance(exc, BaseException):
            message = f"{type(exc).__name__}: {exc}"
        else:
            message = str(exc or "").strip()
        with self._thread_lock:
            self._last_error = message[:2048]

    def load(self) -> dict[str, Any]:
        with self._thread_lock:
            if not self.path.exists():
                return self._empty_state()
            with self._file_lock():
                return self._load_unlocked()

    def schedule(
        self,
        *,
        task_ref: str,
        goal_ref: str,
        due_at_ms: int,
        checkpoint_ref: str = "",
        last_verified_step: str = "",
        unknown_effect: bool = False,
        revalidation_requirements: Sequence[str] | None = None,
        continuity_work_id: str = "",
        wake_id: str | None = None,
    ) -> TemporalWakeSpec:
        task = _text(task_ref, code="TEMPORAL_WAKE_TASK_REF_INVALID", limit=512)
        goal = _text(goal_ref, code="TEMPORAL_WAKE_GOAL_REF_INVALID", limit=512)
        due = int(due_at_ms)
        if due <= 0:
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_DUE_AT_INVALID")
        wake = _text(wake_id or f"wake.{uuid.uuid4().hex}", code="TEMPORAL_WAKE_ID_INVALID", limit=256)
        checkpoint = _text(checkpoint_ref, code="TEMPORAL_WAKE_CHECKPOINT_REF_INVALID", allow_empty=True, limit=512)
        last_step = _text(last_verified_step, code="TEMPORAL_WAKE_LAST_VERIFIED_STEP_INVALID", allow_empty=True, limit=1024)
        continuity = _text(continuity_work_id, code="TEMPORAL_WAKE_CONTINUITY_WORK_ID_INVALID", allow_empty=True, limit=512)
        requirements = _normalize_requirements(revalidation_requirements)
        now = int(self._now_ms())
        record = TemporalWakeSpec(
            wake_id=wake,
            task_ref=task,
            goal_ref=goal,
            due_at_ms=due,
            checkpoint_ref=checkpoint,
            last_verified_step=last_step,
            unknown_effect=bool(unknown_effect),
            revalidation_requirements=requirements,
            continuity_work_id=continuity,
            created_at_ms=now,
            updated_at_ms=now,
        )
        with self._thread_lock:
            with self._file_lock():
                state = self._load_unlocked()
                if any(str(item.get("wake_id", "")) == wake for item in state["wake_specs"]):
                    raise ResidentTemporalWakeError("TEMPORAL_WAKE_ID_ALREADY_EXISTS")
                if len(state["wake_specs"]) >= MAX_RECORDS:
                    raise ResidentTemporalWakeError("TEMPORAL_WAKE_SPEC_BUDGET_EXHAUSTED")
                state["wake_specs"].append(record.to_dict())
                state["revision"] = int(state["revision"]) + 1
                self._write_unlocked(state)
        return record

    def cancel(self, wake_id: str) -> TemporalWakeSpec:
        target = _text(wake_id, code="TEMPORAL_WAKE_ID_INVALID", limit=256)
        now = int(self._now_ms())
        with self._thread_lock:
            with self._file_lock():
                state = self._load_unlocked()
                for index, raw in enumerate(state["wake_specs"]):
                    current = _spec_from_mapping(raw)
                    if current.wake_id != target:
                        continue
                    if current.status == WAKE_STATUS_FIRED:
                        raise ResidentTemporalWakeError("TEMPORAL_WAKE_ALREADY_FIRED")
                    if current.status == WAKE_STATUS_CANCELLED:
                        return current
                    updated = TemporalWakeSpec(
                        wake_id=current.wake_id,
                        task_ref=current.task_ref,
                        goal_ref=current.goal_ref,
                        due_at_ms=current.due_at_ms,
                        checkpoint_ref=current.checkpoint_ref,
                        last_verified_step=current.last_verified_step,
                        unknown_effect=current.unknown_effect,
                        revalidation_requirements=current.revalidation_requirements,
                        continuity_work_id=current.continuity_work_id,
                        created_at_ms=current.created_at_ms,
                        updated_at_ms=now,
                        status=WAKE_STATUS_CANCELLED,
                        event_id=current.event_id,
                        event_cursor=current.event_cursor,
                        fired_at_ms=current.fired_at_ms,
                        cancelled_at_ms=now,
                    )
                    state["wake_specs"][index] = updated.to_dict()
                    state["revision"] = int(state["revision"]) + 1
                    self._write_unlocked(state)
                    return updated
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_NOT_FOUND")

    @observe_background_work('resident_temporal_wake.ResidentTemporalWakeService.reconcile', counter='')
    def reconcile(self, *, startup: bool = False, now_ms: int | None = None) -> tuple[TemporalWakeEvent, ...]:
        now = int(self._now_ms() if now_ms is None else now_ms)
        if now <= 0:
            raise ResidentTemporalWakeError("TEMPORAL_WAKE_RECONCILE_TIME_INVALID")
        emitted: list[TemporalWakeEvent] = []
        with self._thread_lock:
            with self._file_lock():
                state = self._load_unlocked()
                event_ids = {str(item.get("event_id", "")) for item in state["events"]}
                for index, raw in enumerate(list(state["wake_specs"])):
                    spec = _spec_from_mapping(raw)
                    if spec.status != WAKE_STATUS_SCHEDULED or spec.due_at_ms > now:
                        continue
                    cursor = int(state["next_cursor"])
                    event_id = f"wake.event.{cursor}.{sha256(spec.wake_id.encode('utf-8')).hexdigest()[:12]}"
                    if event_id in event_ids:
                        raise ResidentTemporalWakeError("TEMPORAL_WAKE_EVENT_ID_COLLISION")
                    event = TemporalWakeEvent(
                        event_id=event_id,
                        cursor=cursor,
                        wake_id=spec.wake_id,
                        task_ref=spec.task_ref,
                        goal_ref=spec.goal_ref,
                        due_at_ms=spec.due_at_ms,
                        fired_at_ms=now,
                        missed_during_downtime=bool(startup and spec.due_at_ms < now),
                        checkpoint_ref=spec.checkpoint_ref,
                        last_verified_step=spec.last_verified_step,
                        unknown_effect=spec.unknown_effect,
                        revalidation_requirements=spec.revalidation_requirements,
                        continuity_work_id=spec.continuity_work_id,
                    )
                    if len(state["events"]) >= MAX_EVENTS:
                        raise ResidentTemporalWakeError("TEMPORAL_WAKE_EVENT_BUDGET_EXHAUSTED")
                    state["events"].append(event.to_dict())
                    updated = TemporalWakeSpec(
                        wake_id=spec.wake_id,
                        task_ref=spec.task_ref,
                        goal_ref=spec.goal_ref,
                        due_at_ms=spec.due_at_ms,
                        checkpoint_ref=spec.checkpoint_ref,
                        last_verified_step=spec.last_verified_step,
                        unknown_effect=spec.unknown_effect,
                        revalidation_requirements=spec.revalidation_requirements,
                        continuity_work_id=spec.continuity_work_id,
                        created_at_ms=spec.created_at_ms,
                        updated_at_ms=now,
                        status=WAKE_STATUS_FIRED,
                        event_id=event.event_id,
                        event_cursor=event.cursor,
                        fired_at_ms=now,
                        cancelled_at_ms=0,
                    )
                    state["wake_specs"][index] = updated.to_dict()
                    state["next_cursor"] = cursor + 1
                    event_ids.add(event_id)
                    emitted.append(event)
                state["last_reconciled_at_ms"] = now
                if emitted or startup or int(state.get("revision", 0)) == 0:
                    state["revision"] = int(state["revision"]) + 1
                    self._write_unlocked(state)
                self._startup_reconciled = self._startup_reconciled or bool(startup)
                self._reconcile_count += 1
                self._startup_missed_event_count += sum(1 for item in emitted if item.missed_during_downtime)
        return tuple(emitted)

    def acknowledge(self, event_id: str) -> TemporalWakeEvent:
        target = _text(event_id, code="TEMPORAL_WAKE_EVENT_ID_INVALID", limit=256)
        now = int(self._now_ms())
        with self._thread_lock:
            with self._file_lock():
                state = self._load_unlocked()
                for index, raw in enumerate(state["events"]):
                    current = _event_from_mapping(raw)
                    if current.event_id != target:
                        continue
                    if current.status == EVENT_STATUS_ACKNOWLEDGED:
                        return current
                    updated = TemporalWakeEvent(
                        event_id=current.event_id,
                        cursor=current.cursor,
                        wake_id=current.wake_id,
                        task_ref=current.task_ref,
                        goal_ref=current.goal_ref,
                        due_at_ms=current.due_at_ms,
                        fired_at_ms=current.fired_at_ms,
                        missed_during_downtime=current.missed_during_downtime,
                        checkpoint_ref=current.checkpoint_ref,
                        last_verified_step=current.last_verified_step,
                        unknown_effect=current.unknown_effect,
                        revalidation_requirements=current.revalidation_requirements,
                        continuity_work_id=current.continuity_work_id,
                        status=EVENT_STATUS_ACKNOWLEDGED,
                        acknowledged_at_ms=now,
                    )
                    state["events"][index] = updated.to_dict()
                    state["revision"] = int(state["revision"]) + 1
                    self._write_unlocked(state)
                    return updated
        raise ResidentTemporalWakeError("TEMPORAL_WAKE_EVENT_NOT_FOUND")

    def snapshot(self, *, after_cursor: int = 0, include_acknowledged: bool = False, limit: int = 64) -> dict[str, Any]:
        state = self.load()
        cursor = max(0, int(after_cursor))
        bounded_limit = max(1, min(256, int(limit)))
        specs = [_spec_from_mapping(item) for item in state["wake_specs"]]
        events = [_event_from_mapping(item) for item in state["events"]]
        selected = [
            item
            for item in events
            if item.cursor > cursor and (include_acknowledged or item.status != EVENT_STATUS_ACKNOWLEDGED)
        ][:bounded_limit]
        return {
            "schema": TEMPORAL_WAKE_SERVICE_SCHEMA,
            "contract": TEMPORAL_WAKE_CONTRACT,
            "available": True,
            "repository_revision": int(state["revision"]),
            "next_cursor": int(state["next_cursor"]),
            "last_reconciled_at_ms": int(state.get("last_reconciled_at_ms", 0) or 0),
            "scheduled_count": sum(1 for item in specs if item.status == WAKE_STATUS_SCHEDULED),
            "fired_count": sum(1 for item in specs if item.status == WAKE_STATUS_FIRED),
            "cancelled_count": sum(1 for item in specs if item.status == WAKE_STATUS_CANCELLED),
            "pending_event_count": sum(1 for item in events if item.status == EVENT_STATUS_PENDING),
            "acknowledged_event_count": sum(1 for item in events if item.status == EVENT_STATUS_ACKNOWLEDGED),
            "events": [item.to_dict() for item in selected],
            "read_only_projection": True,
            "fresh_brain_reassessment_required": True,
            "automatic_resume": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "network_authority": False,
            "hidden_scheduler_present": False,
        }

    def health(self) -> dict[str, Any]:
        try:
            snapshot = self.snapshot(limit=16)
            error = ""
        except Exception as exc:
            snapshot = {
                "scheduled_count": 0,
                "fired_count": 0,
                "cancelled_count": 0,
                "pending_event_count": 0,
                "acknowledged_event_count": 0,
                "events": [],
            }
            error = f"{type(exc).__name__}: {exc}"
            self._last_error = error
        return {
            "schema": TEMPORAL_WAKE_SERVICE_SCHEMA,
            "contract": TEMPORAL_WAKE_CONTRACT,
            "available": not bool(error),
            "last_error": error or self._last_error,
            "path": self.path.as_posix(),
            "startup_reconciled": bool(self._startup_reconciled),
            "reconcile_count": int(self._reconcile_count),
            "startup_missed_event_count": int(self._startup_missed_event_count),
            **{key: value for key, value in snapshot.items() if key not in {"schema", "contract"}},
            "product_poll_owned": True,
            "background_thread_present": False,
            "hidden_scheduler_present": False,
            "automatic_resume": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "framelease_authority": False,
            "mcp_session_authority": False,
        }


def resident_temporal_wake_authority_facts() -> dict[str, Any]:
    return {
        "persistent_task_identity_present": True,
        "wake_specification_present": True,
        "event_id_cursor_ack_present": True,
        "missed_event_downtime_reconciliation_present": True,
        "checkpoint_last_verified_step_present": True,
        "unknown_effect_marker_present": True,
        "revalidation_requirements_present": True,
        "fresh_brain_reassessment_required": True,
        "old_request_resume_present": False,
        "old_runner_restore_present": False,
        "runtime_plan_restore_present": False,
        "input_ownership_restore_present": False,
        "framelease_restore_present": False,
        "mcp_session_restore_present": False,
        "authorization_restore_present": False,
        "automatic_resume": False,
        "product_poll_owned": True,
        "background_thread_present": False,
        "hidden_scheduler_present": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "capture_authority": False,
        "network_authority": False,
    }


__all__ = [
    "TEMPORAL_WAKE_CONTRACT",
    "TEMPORAL_WAKE_SERVICE_SCHEMA",
    "TEMPORAL_WAKE_EVENT_SCHEMA",
    "TEMPORAL_WAKE_SPEC_SCHEMA",
    "WAKE_KIND_AT_TIME",
    "WAKE_STATUS_SCHEDULED",
    "WAKE_STATUS_FIRED",
    "WAKE_STATUS_CANCELLED",
    "EVENT_STATUS_PENDING",
    "EVENT_STATUS_ACKNOWLEDGED",
    "DEFAULT_REVALIDATION_REQUIREMENTS",
    "ResidentTemporalWakeError",
    "TemporalWakeSpec",
    "TemporalWakeEvent",
    "ResidentTemporalWakeService",
    "resident_temporal_wake_authority_facts",
]
