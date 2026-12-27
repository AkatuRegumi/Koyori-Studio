from __future__ import annotations

"""V4.449 fresh wake re-entry plus V4.450 cold-start recovery closure.

This product-owned service consumes only pending V4.448 temporal wake events.  It
performs fresh *current-process* revalidation for the event's declared requirements,
then asks the existing Resident Brain lifecycle to create a brand-new bounded BE4
session.  It never restores an old request, active turn, RuntimePlan, Runner, input
lease, target handle, capture subscription, worker, MCP session, or authorization.

A wake event is acknowledged only after the new Brain session has actually consumed
at least one provider turn. Until that safe handoff point the durable wake event
remains pending. On the next cold start, an incomplete prior session is abandoned
and must be freshly revalidated into a different bounded session; an already durable
wake ACK can repair only the handoff record without resurrecting the old session.
"""

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Iterator, Mapping

from automation_studio.resident_temporal_wake import (
    EVENT_STATUS_ACKNOWLEDGED,
    EVENT_STATUS_PENDING,
    ResidentTemporalWakeService,
)


WAKE_REENTRY_STATE_SCHEMA = "resident_temporal_wake_reentry_state_v0_1"
WAKE_REENTRY_RECORD_SCHEMA = "resident_temporal_wake_reentry_record_v0_1"
WAKE_REENTRY_SERVICE_SCHEMA = "resident_temporal_wake_reentry_service_v0_1"
WAKE_REENTRY_CONTRACT = (
    "product_owned_pending_temporal_wake_to_fresh_provider_permission_target_environment_evidence_"
    "revalidation_then_new_bounded_be4_session_safe_handoff_ack_after_first_provider_consumption_"
    "unknown_effect_surface_before_retry_no_old_request_turn_runtimeplan_runner_input_target_capture_"
    "mcp_worker_authorization_restore_no_execution_authority_no_hidden_scheduler_v0_1"
)

REENTRY_STATUS_BLOCKED = "BLOCKED"
REENTRY_STATUS_RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
REENTRY_STATUS_SESSION_STARTED = "SESSION_STARTED"
REENTRY_STATUS_HANDED_OFF = "HANDED_OFF"

MAX_RECORDS = 512
MAX_TEXT = 2048
DEFAULT_FRESH_CONTEXT_MAX_AGE_MS = 10_000

_STATE_FIELDS = frozenset({"schema", "contract", "revision", "records", "state_hash"})
_RECORD_FIELDS = frozenset(
    {
        "schema",
        "event_id",
        "event_cursor",
        "wake_id",
        "task_ref",
        "goal_ref",
        "checkpoint_ref",
        "last_verified_step",
        "unknown_effect",
        "continuity_work_id",
        "revalidation_requirements",
        "revalidation",
        "revalidation_digest",
        "status",
        "block_reason",
        "fresh_brain_session_id",
        "attempt_count",
        "created_at_ms",
        "updated_at_ms",
        "safe_handoff_at_ms",
        "event_acknowledged",
        "recovery_count",
        "last_recovery_reason",
        "last_recovered_session_id",
        "last_recovered_at_ms",
        "fresh_revalidation_required_after_restart",
        "old_session_resumed",
        "event_ack_recovered",
    }
)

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
        "path",
        "filesystem_path",
    }
)


class ResidentTemporalWakeReentryError(ValueError):
    pass


def _now_ms() -> int:
    return max(1, int(time.time() * 1000))


def _text(value: Any, *, code: str, allow_empty: bool = False, limit: int = MAX_TEXT) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 32 for ch in text):
        raise ResidentTemporalWakeReentryError(code)
    return text


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical(value).encode("utf-8")).hexdigest()


def _state_hash(payload: Mapping[str, Any]) -> str:
    return _hash({key: deepcopy(value) for key, value in payload.items() if key != "state_hash"})


def _validate_no_live_state(value: Any, *, where: str = "state") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized = str(key).strip().lower()
            if normalized in _FORBIDDEN_KEYS:
                raise ResidentTemporalWakeReentryError(f"WAKE_REENTRY_FORBIDDEN_RUNTIME_FIELD:{where}.{key}")
            _validate_no_live_state(item, where=f"{where}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate_no_live_state(item, where=f"{where}[{index}]")


def _strict_fields(payload: Mapping[str, Any], allowed: frozenset[str], *, code: str) -> None:
    extras = sorted(str(key) for key in payload if str(key) not in allowed)
    if extras:
        raise ResidentTemporalWakeReentryError(f"{code}:{','.join(extras[:8])}")


class ResidentTemporalWakeReentryService:
    def __init__(
        self,
        root: str | Path,
        *,
        temporal_wake: ResidentTemporalWakeService,
        brain_lifecycle: Any,
        context_service: Any,
        foreground_context_service: Any | None,
        now_ms: Any | None = None,
        fresh_context_max_age_ms: int = DEFAULT_FRESH_CONTEXT_MAX_AGE_MS,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.path = self.root / "wake_reentry.json"
        self._lock_path = self.root / ".wake_reentry.lock"
        self._thread_lock = threading.RLock()
        self._temporal_wake = temporal_wake
        self._brain_lifecycle = brain_lifecycle
        self._context_service = context_service
        self._foreground_context_service = foreground_context_service
        self._now_ms = now_ms or _now_ms
        self._fresh_context_max_age_ms = max(1_000, min(120_000, int(fresh_context_max_age_ms)))
        self._admission_count = 0
        self._blocked_count = 0
        self._safe_handoff_count = 0
        self._startup_recovery_count = 0
        self._startup_recovery_ack_repair_count = 0
        self._startup_recovery_session_abandon_count = 0
        self._last_startup_recovery: dict[str, Any] = {}
        self._last_error = ""
        self._last_result: dict[str, Any] = {}

    def _empty_state(self) -> dict[str, Any]:
        payload = {
            "schema": WAKE_REENTRY_STATE_SCHEMA,
            "contract": WAKE_REENTRY_CONTRACT,
            "revision": 0,
            "records": [],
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

    def _validate_record(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        data = deepcopy(dict(raw))
        _validate_no_live_state(data, where="record")
        _strict_fields(data, _RECORD_FIELDS, code="WAKE_REENTRY_RECORD_UNKNOWN_FIELD")
        if str(data.get("schema", "")) != WAKE_REENTRY_RECORD_SCHEMA:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_RECORD_SCHEMA_INVALID")
        for key in ("event_id", "wake_id", "task_ref", "goal_ref"):
            _text(data.get(key), code=f"WAKE_REENTRY_{key.upper()}_INVALID", limit=512)
        if int(data.get("event_cursor", 0) or 0) <= 0:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_EVENT_CURSOR_INVALID")
        status = str(data.get("status", "") or "").strip().upper()
        if status not in {REENTRY_STATUS_BLOCKED, REENTRY_STATUS_RECOVERY_REQUIRED, REENTRY_STATUS_SESSION_STARTED, REENTRY_STATUS_HANDED_OFF}:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_STATUS_INVALID")
        requirements = data.get("revalidation_requirements", [])
        if not isinstance(requirements, list) or not requirements:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_REQUIREMENTS_INVALID")
        revalidation = data.get("revalidation", {})
        if not isinstance(revalidation, Mapping):
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_REVALIDATION_INVALID")
        digest = str(data.get("revalidation_digest", "") or "")
        if not digest.startswith("sha256:") or digest != _hash(revalidation):
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_REVALIDATION_DIGEST_MISMATCH")
        if int(data.get("attempt_count", 0) or 0) <= 0:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_ATTEMPT_COUNT_INVALID")
        if status in {REENTRY_STATUS_SESSION_STARTED, REENTRY_STATUS_HANDED_OFF}:
            _text(data.get("fresh_brain_session_id"), code="WAKE_REENTRY_FRESH_SESSION_ID_INVALID", limit=512)
        if int(data.get("recovery_count", 0) or 0) < 0:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_RECOVERY_COUNT_INVALID")
        if bool(data.get("old_session_resumed", False)):
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_OLD_SESSION_RESUME_FORBIDDEN")
        if status == REENTRY_STATUS_HANDED_OFF and not bool(data.get("event_acknowledged", False)):
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_HANDOFF_ACK_REQUIRED")
        return data

    def _validate_state(self, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_STATE_OBJECT_REQUIRED")
        state = deepcopy(dict(raw))
        _validate_no_live_state(state)
        _strict_fields(state, _STATE_FIELDS, code="WAKE_REENTRY_STATE_UNKNOWN_FIELD")
        if str(state.get("schema", "")) != WAKE_REENTRY_STATE_SCHEMA:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_STATE_SCHEMA_INVALID")
        if str(state.get("contract", "")) != WAKE_REENTRY_CONTRACT:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_STATE_CONTRACT_INVALID")
        if int(state.get("revision", -1)) < 0:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_STATE_REVISION_INVALID")
        records = state.get("records")
        if not isinstance(records, list) or len(records) > MAX_RECORDS:
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_STATE_RECORDS_INVALID")
        validated = [self._validate_record(item) for item in records if isinstance(item, Mapping)]
        if len(validated) != len(records):
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_STATE_RECORD_INVALID")
        if len({str(item["event_id"]) for item in validated}) != len(validated):
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_DUPLICATE_EVENT_RECORD")
        if str(state.get("state_hash", "")) != _state_hash(state):
            raise ResidentTemporalWakeReentryError("WAKE_REENTRY_STATE_HASH_MISMATCH")
        return state

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_state()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ResidentTemporalWakeReentryError(f"WAKE_REENTRY_STATE_READ_FAILED:{type(exc).__name__}:{exc}") from exc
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
                prefix=".wake_reentry.",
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
            return payload
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except Exception:
                    pass

    def load(self) -> dict[str, Any]:
        with self._thread_lock:
            if not self.path.exists():
                return self._empty_state()
            with self._file_lock():
                return self._load_unlocked()

    @staticmethod
    def _mapping(value: Any) -> dict[str, Any]:
        if hasattr(value, "to_dict") and callable(value.to_dict):
            value = value.to_dict()
        return dict(value or {}) if isinstance(value, Mapping) else {}

    def _all_temporal_events(self) -> dict[str, dict[str, Any]]:
        """Read the bounded durable wake event ledger without a first-page blind spot."""
        events: dict[str, dict[str, Any]] = {}
        cursor = 0
        for _ in range(16):  # temporal wake store is bounded to 2048 events; 16*256 is defensive headroom.
            snapshot = self._temporal_wake.snapshot(
                after_cursor=cursor,
                include_acknowledged=True,
                limit=256,
            )
            rows = [dict(item) for item in list(snapshot.get("events", []) or []) if isinstance(item, Mapping)]
            if not rows:
                break
            next_cursor = cursor
            for item in rows:
                event_id = str(item.get("event_id", "") or "")
                if event_id:
                    events[event_id] = item
                next_cursor = max(next_cursor, int(item.get("cursor", 0) or 0))
            if next_cursor <= cursor:
                raise ResidentTemporalWakeReentryError("WAKE_REENTRY_TEMPORAL_EVENT_CURSOR_NOT_ADVANCING")
            cursor = next_cursor
            if len(rows) < 256:
                break
        return events

    def _fresh_revalidation(self, event: Mapping[str, Any]) -> tuple[dict[str, Any], bool, str]:
        now = int(self._now_ms())
        requirements = [str(item or "").strip().upper() for item in list(event.get("revalidation_requirements", []) or [])]
        readiness = self._mapping(self._brain_lifecycle.wake_reentry_readiness())
        context = self._mapping(self._context_service.current(refresh_observation=False))
        sample = self._mapping(context.get("sample"))
        sampled_at_ms = int(sample.get("sampled_at_ms", 0) or 0)
        context_age_ms = max(0, now - sampled_at_ms) if sampled_at_ms > 0 else 2**31 - 1
        sample_id = str(sample.get("sample_id", "") or "")
        foreground = (
            self._mapping(self._foreground_context_service.snapshot(refresh=True))
            if self._foreground_context_service is not None
            else {"supported": False, "target": {}, "target_reason": "UNAVAILABLE"}
        )
        target = self._mapping(foreground.get("target"))
        target_fresh = bool(target.get("fresh", False))
        target_state = "READY" if target_fresh else "UNBOUND_COGNITIVE_REENTRY_ONLY"

        checks: dict[str, Any] = {}
        checks["PERMISSIONS"] = {
            "status": "PASS" if bool(readiness.get("cognitive_reentry_permitted", False)) else "BLOCKED",
            "current_product_policy": True,
            "old_authorization_reused": False,
            "execution_permission_granted": False,
            "checked_at_ms": now,
        }
        checks["PROVIDER"] = {
            "status": "PASS" if bool(readiness.get("provider_registered", False)) else "BLOCKED",
            "provider_id": str(readiness.get("provider_id", "") or ""),
            "model_id": str(readiness.get("model_id", "") or ""),
            "provider_registered": bool(readiness.get("provider_registered", False)),
            "provider_invoked": False,
            "checked_at_ms": now,
        }
        checks["TARGET"] = {
            "status": "PASS",
            "target_state": target_state,
            "target_fresh": target_fresh,
            "execution_target_ready": target_fresh,
            "stale_target_reused": False,
            "target_reason": str(foreground.get("target_reason", "") or "")[:256],
            "checked_at_ms": now,
        }
        environment_ok = sampled_at_ms > 0 and context_age_ms <= self._fresh_context_max_age_ms
        checks["ENVIRONMENT"] = {
            "status": "PASS" if environment_ok else "BLOCKED",
            "context_sample_ref": sample_id,
            "context_age_ms": int(context_age_ms),
            "fresh_context_required": True,
            "old_scene_state_reused": False,
            "checked_at_ms": now,
        }
        evidence_ok = environment_ok and bool(sample_id)
        checks["EVIDENCE"] = {
            "status": "PASS" if evidence_ok else "BLOCKED",
            "fresh_evidence_ref": sample_id,
            "fresh_evidence_required": True,
            "old_evidence_ticket_reused": False,
            "checked_at_ms": now,
        }

        selected = {name: checks[name] for name in requirements if name in checks}
        unsupported = [name for name in requirements if name not in checks]
        if unsupported:
            return selected, False, "WAKE_REENTRY_REVALIDATION_REQUIREMENT_UNSUPPORTED:" + ",".join(unsupported)
        blockers = [name for name, item in selected.items() if str(item.get("status", "")) != "PASS"]
        if blockers:
            return selected, False, "WAKE_REENTRY_REVALIDATION_BLOCKED:" + ",".join(blockers)
        return selected, True, ""

    def _upsert_record(
        self,
        *,
        event: Mapping[str, Any],
        revalidation: Mapping[str, Any],
        status: str,
        block_reason: str = "",
        fresh_brain_session_id: str = "",
        event_acknowledged: bool = False,
        safe_handoff_at_ms: int = 0,
    ) -> dict[str, Any]:
        now = int(self._now_ms())
        with self._thread_lock:
            with self._file_lock():
                state = self._load_unlocked()
                records = list(state["records"])
                event_id = str(event.get("event_id", "") or "")
                index = next((i for i, item in enumerate(records) if str(item.get("event_id", "")) == event_id), None)
                previous = dict(records[index]) if index is not None else {}
                attempt_count = int(previous.get("attempt_count", 0) or 0) + (0 if status == REENTRY_STATUS_HANDED_OFF else 1)
                if attempt_count <= 0:
                    attempt_count = 1
                record = {
                    "schema": WAKE_REENTRY_RECORD_SCHEMA,
                    "event_id": _text(event_id, code="WAKE_REENTRY_EVENT_ID_INVALID", limit=512),
                    "event_cursor": int(event.get("cursor", 0) or 0),
                    "wake_id": _text(event.get("wake_id"), code="WAKE_REENTRY_WAKE_ID_INVALID", limit=512),
                    "task_ref": _text(event.get("task_ref"), code="WAKE_REENTRY_TASK_REF_INVALID", limit=512),
                    "goal_ref": _text(event.get("goal_ref"), code="WAKE_REENTRY_GOAL_REF_INVALID", limit=512),
                    "checkpoint_ref": _text(event.get("checkpoint_ref"), code="WAKE_REENTRY_CHECKPOINT_INVALID", allow_empty=True, limit=512),
                    "last_verified_step": _text(event.get("last_verified_step"), code="WAKE_REENTRY_LAST_STEP_INVALID", allow_empty=True, limit=1024),
                    "unknown_effect": bool(event.get("unknown_effect", False)),
                    "continuity_work_id": _text(event.get("continuity_work_id"), code="WAKE_REENTRY_WORK_ID_INVALID", allow_empty=True, limit=512),
                    "revalidation_requirements": [str(item) for item in list(event.get("revalidation_requirements", []) or [])],
                    "revalidation": deepcopy(dict(revalidation)),
                    "revalidation_digest": _hash(revalidation),
                    "status": status,
                    "block_reason": str(block_reason or "")[:1024],
                    "fresh_brain_session_id": str(fresh_brain_session_id or previous.get("fresh_brain_session_id", "") or "")[:512],
                    "attempt_count": attempt_count,
                    "created_at_ms": int(previous.get("created_at_ms", now) or now),
                    "updated_at_ms": now,
                    "safe_handoff_at_ms": int(safe_handoff_at_ms or previous.get("safe_handoff_at_ms", 0) or 0),
                    "event_acknowledged": bool(event_acknowledged),
                    "recovery_count": int(previous.get("recovery_count", 0) or 0),
                    "last_recovery_reason": str(previous.get("last_recovery_reason", "") or "")[:1024],
                    "last_recovered_session_id": str(previous.get("last_recovered_session_id", "") or "")[:512],
                    "last_recovered_at_ms": int(previous.get("last_recovered_at_ms", 0) or 0),
                    "fresh_revalidation_required_after_restart": bool(previous.get("fresh_revalidation_required_after_restart", False)),
                    "old_session_resumed": False,
                    "event_ack_recovered": bool(previous.get("event_ack_recovered", False)),
                }
                self._validate_record(record)
                if index is None:
                    if len(records) >= MAX_RECORDS:
                        raise ResidentTemporalWakeReentryError("WAKE_REENTRY_RECORD_BUDGET_EXHAUSTED")
                    records.append(record)
                else:
                    records[index] = record
                state["records"] = records
                state["revision"] = int(state["revision"]) + 1
                self._write_unlocked(state)
                return record

    def reconcile_startup_recovery(self) -> dict[str, Any]:
        """Repair only durable wake/re-entry state at Resident cold start.

        A prior ``SESSION_STARTED`` record is never treated as a resumable BE4
        session.  If its wake is still pending, the prior session is declared
        abandoned and the event must pass fresh revalidation before a brand-new
        session may be created.  If the wake event is already durably
        acknowledged, that acknowledgement proves the V4.449 safe-handoff step
        happened before the old process stopped; only the re-entry record is
        repaired to ``HANDED_OFF`` and no new session is created.
        """
        now = int(self._now_ms())
        events = self._all_temporal_events()
        recovered_pending = 0
        repaired_ack = 0
        unresolved = 0
        changed = False
        with self._thread_lock:
            with self._file_lock():
                state = self._load_unlocked()
                records = list(state.get("records", []) or [])
                for index, raw in enumerate(records):
                    if not isinstance(raw, Mapping):
                        continue
                    record = dict(raw)
                    if str(record.get("status", "") or "") != REENTRY_STATUS_SESSION_STARTED:
                        continue
                    event_id = str(record.get("event_id", "") or "")
                    event = events.get(event_id)
                    if event is None:
                        unresolved += 1
                        continue
                    event_status = str(event.get("status", "") or "")
                    prior_session_id = str(record.get("fresh_brain_session_id", "") or "")
                    record["recovery_count"] = int(record.get("recovery_count", 0) or 0) + 1
                    record["last_recovered_session_id"] = prior_session_id[:512]
                    record["last_recovered_at_ms"] = now
                    record["old_session_resumed"] = False
                    if event_status == EVENT_STATUS_PENDING:
                        record["status"] = REENTRY_STATUS_RECOVERY_REQUIRED
                        record["block_reason"] = "WAKE_REENTRY_RECOVERY_REQUIRED:PRIOR_SESSION_NOT_SAFE_HANDED_OFF"
                        record["fresh_brain_session_id"] = ""
                        record["last_recovery_reason"] = "PRIOR_SESSION_NOT_SAFE_HANDED_OFF"
                        record["fresh_revalidation_required_after_restart"] = True
                        record["event_ack_recovered"] = False
                        record["event_acknowledged"] = False
                        recovered_pending += 1
                    elif event_status == EVENT_STATUS_ACKNOWLEDGED:
                        record["status"] = REENTRY_STATUS_HANDED_OFF
                        record["block_reason"] = ""
                        record["last_recovery_reason"] = "DURABLE_WAKE_ACK_REPAIRED_HANDOFF_RECORD"
                        record["fresh_revalidation_required_after_restart"] = False
                        record["event_ack_recovered"] = True
                        record["event_acknowledged"] = True
                        record["safe_handoff_at_ms"] = int(event.get("acknowledged_at_ms", 0) or now)
                        repaired_ack += 1
                    else:
                        unresolved += 1
                        continue
                    record["updated_at_ms"] = now
                    self._validate_record(record)
                    records[index] = record
                    changed = True
                if changed:
                    state["records"] = records
                    state["revision"] = int(state.get("revision", 0) or 0) + 1
                    self._write_unlocked(state)

        self._startup_recovery_count += recovered_pending + repaired_ack
        self._startup_recovery_session_abandon_count += recovered_pending
        self._startup_recovery_ack_repair_count += repaired_ack
        result = {
            "startup_reconciled": True,
            "prior_session_abandoned_count": recovered_pending,
            "acknowledged_event_record_repair_count": repaired_ack,
            "unresolved_count": unresolved,
            "fresh_revalidation_required_count": recovered_pending,
            "old_session_resumed": False,
            "old_active_turn_restored": False,
            "runtime_plan_restored": False,
            "runner_restored": False,
            "input_ownership_restored": False,
            "automatic_execution_resume": False,
            "execution_authority": False,
        }
        self._last_startup_recovery = deepcopy(result)
        return result

    def admit_next_pending(self) -> dict[str, Any]:
        """Freshly validate and create at most one new bounded Brain session.

        This method is called explicitly by ResidentProductProcess startup.  It has no
        background scheduler and never invokes Runtime/Runner/input execution.
        """
        try:
            snapshot = self._temporal_wake.snapshot(include_acknowledged=False, limit=1)
            events = list(snapshot.get("events", []) or [])
            if not events:
                result = {
                    "event_present": False,
                    "session_started": False,
                    "blocked": False,
                    "reason": "NO_PENDING_WAKE_EVENT",
                    "automatic_resume": False,
                    "execution_authority": False,
                }
                self._last_result = result
                return result
            event = dict(events[0])
            if str(event.get("status", "")) != EVENT_STATUS_PENDING:
                raise ResidentTemporalWakeReentryError("WAKE_REENTRY_EVENT_NOT_PENDING")

            revalidation, admitted, reason = self._fresh_revalidation(event)
            if not admitted:
                record = self._upsert_record(
                    event=event,
                    revalidation=revalidation,
                    status=REENTRY_STATUS_BLOCKED,
                    block_reason=reason,
                )
                self._blocked_count += 1
                result = {
                    "event_present": True,
                    "event_id": event["event_id"],
                    "event_cursor": int(event["cursor"]),
                    "session_started": False,
                    "blocked": True,
                    "reason": reason,
                    "revalidation_digest": record["revalidation_digest"],
                    "event_acknowledged": False,
                    "unknown_effect": bool(event.get("unknown_effect", False)),
                    "fresh_request_required": True,
                    "automatic_resume": False,
                    "execution_authority": False,
                }
                self._last_result = result
                return result

            handoff = {
                "event_id": event["event_id"],
                "event_cursor": int(event["cursor"]),
                "wake_id": event["wake_id"],
                "task_ref": event["task_ref"],
                "goal_ref": event["goal_ref"],
                "checkpoint_ref": str(event.get("checkpoint_ref", "") or ""),
                "last_verified_step": str(event.get("last_verified_step", "") or ""),
                "unknown_effect": bool(event.get("unknown_effect", False)),
                "continuity_work_id": str(event.get("continuity_work_id", "") or ""),
                "revalidation_requirements": list(event.get("revalidation_requirements", []) or []),
                "revalidation": revalidation,
                "revalidation_digest": _hash(revalidation),
                "fresh_request_required": True,
                "fresh_evidence_required": True,
                "stale_execution_tickets_invalidated": True,
                "old_request_resumed": False,
                "old_run_resumed": False,
                "unknown_effect_must_be_reassessed_before_retry": bool(event.get("unknown_effect", False)),
            }
            session_id = str(self._brain_lifecycle.start_wake_reentry(handoff) or "").strip()
            if not session_id:
                raise ResidentTemporalWakeReentryError("WAKE_REENTRY_FRESH_SESSION_NOT_CREATED")
            record = self._upsert_record(
                event=event,
                revalidation=revalidation,
                status=REENTRY_STATUS_SESSION_STARTED,
                fresh_brain_session_id=session_id,
            )
            self._admission_count += 1
            result = {
                "event_present": True,
                "event_id": event["event_id"],
                "event_cursor": int(event["cursor"]),
                "session_started": True,
                "fresh_brain_session_id": session_id,
                "blocked": False,
                "reason": "FRESH_WAKE_REENTRY_SESSION_STARTED",
                "revalidation_digest": record["revalidation_digest"],
                "event_acknowledged": False,
                "unknown_effect": bool(event.get("unknown_effect", False)),
                "fresh_request_required": True,
                "old_request_resumed": False,
                "old_run_resumed": False,
                "automatic_resume": False,
                "execution_authority": False,
            }
            self._last_result = result
            return result
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"[:2048]
            raise

    def reconcile_safe_handoff(self) -> dict[str, Any]:
        """Acknowledge a wake only after its fresh Brain session consumed a provider turn."""
        state = self.load()
        active = [
            dict(item)
            for item in state.get("records", [])
            if isinstance(item, Mapping) and str(item.get("status", "")) == REENTRY_STATUS_SESSION_STARTED
        ]
        if not active:
            return {"handoff_completed": False, "reason": "NO_SESSION_STARTED_REENTRY"}
        health = self._mapping(self._brain_lifecycle.health())
        session_id = str(health.get("session_id", "") or "")
        provider = self._mapping(health.get("provider"))
        completed_count = int(provider.get("completed_count", 0) or 0)
        for record in sorted(active, key=lambda item: (int(item.get("event_cursor", 0)), str(item.get("event_id", "")))):
            if str(record.get("fresh_brain_session_id", "")) != session_id:
                continue
            if completed_count <= 0:
                return {"handoff_completed": False, "reason": "FRESH_PROVIDER_TURN_NOT_YET_CONSUMED"}
            event_id = str(record.get("event_id", "") or "")
            event = self._all_temporal_events().get(event_id)
            if event is None:
                raise ResidentTemporalWakeReentryError("WAKE_REENTRY_EVENT_DISAPPEARED")
            ack = self._temporal_wake.acknowledge(event_id)
            now = int(self._now_ms())
            updated = self._upsert_record(
                event=event,
                revalidation=dict(record.get("revalidation", {}) or {}),
                status=REENTRY_STATUS_HANDED_OFF,
                fresh_brain_session_id=session_id,
                event_acknowledged=True,
                safe_handoff_at_ms=now,
            )
            self._safe_handoff_count += 1
            result = {
                "handoff_completed": True,
                "event_id": event_id,
                "event_cursor": int(record.get("event_cursor", 0) or 0),
                "fresh_brain_session_id": session_id,
                "event_status": ack.status,
                "event_acknowledged": True,
                "safe_handoff_at_ms": now,
                "unknown_effect": bool(updated.get("unknown_effect", False)),
                "old_request_resumed": False,
                "old_run_resumed": False,
                "automatic_resume": False,
                "execution_authority": False,
            }
            self._last_result = result
            return result
        return {"handoff_completed": False, "reason": "FRESH_SESSION_ID_NOT_CURRENT"}

    def snapshot(self) -> dict[str, Any]:
        state = self.load()
        records = [dict(item) for item in state.get("records", []) if isinstance(item, Mapping)]
        return {
            "schema": WAKE_REENTRY_SERVICE_SCHEMA,
            "contract": WAKE_REENTRY_CONTRACT,
            "available": True,
            "repository_revision": int(state.get("revision", 0) or 0),
            "record_count": len(records),
            "blocked_count": sum(1 for item in records if item.get("status") == REENTRY_STATUS_BLOCKED),
            "recovery_required_count": sum(1 for item in records if item.get("status") == REENTRY_STATUS_RECOVERY_REQUIRED),
            "session_started_count": sum(1 for item in records if item.get("status") == REENTRY_STATUS_SESSION_STARTED),
            "handed_off_count": sum(1 for item in records if item.get("status") == REENTRY_STATUS_HANDED_OFF),
            "records": records[-16:],
            "fresh_revalidation_required": True,
            "safe_handoff_ack_required": True,
            "unknown_effect_surface_required": True,
            "cold_start_recovery_present": True,
            "fresh_revalidation_after_incomplete_session_restart_required": True,
            "durable_ack_record_repair_present": True,
            "old_session_resumed": False,
            "old_request_resumed": False,
            "old_run_resumed": False,
            "runtime_plan_restored": False,
            "runner_restored": False,
            "input_ownership_restored": False,
            "capture_subscription_restored": False,
            "mcp_session_restored": False,
            "worker_process_restored": False,
            "authorization_restored": False,
            "automatic_resume": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "background_thread_present": False,
            "hidden_scheduler_present": False,
        }

    def health(self) -> dict[str, Any]:
        try:
            snap = self.snapshot()
            error = ""
        except Exception as exc:
            snap = {"record_count": 0, "blocked_count": 0, "recovery_required_count": 0, "session_started_count": 0, "handed_off_count": 0, "records": []}
            error = f"{type(exc).__name__}: {exc}"
            self._last_error = error
        return {
            "schema": WAKE_REENTRY_SERVICE_SCHEMA,
            "contract": WAKE_REENTRY_CONTRACT,
            "available": not bool(error),
            "last_error": error or self._last_error,
            **{key: value for key, value in snap.items() if key not in {"schema", "contract", "available"}},
            "admission_count_process": int(self._admission_count),
            "blocked_count_process": int(self._blocked_count),
            "safe_handoff_count_process": int(self._safe_handoff_count),
            "startup_recovery_count_process": int(self._startup_recovery_count),
            "startup_recovery_session_abandon_count_process": int(self._startup_recovery_session_abandon_count),
            "startup_recovery_ack_repair_count_process": int(self._startup_recovery_ack_repair_count),
            "last_startup_recovery": deepcopy(self._last_startup_recovery),
            "last_result": deepcopy(self._last_result),
            "product_startup_and_poll_owned": True,
            "background_thread_present": False,
            "hidden_scheduler_present": False,
            "automatic_resume": False,
            "execution_authority": False,
        }


def resident_temporal_wake_reentry_authority_facts() -> dict[str, Any]:
    return {
        "fresh_provider_revalidation_required": True,
        "fresh_permission_revalidation_required": True,
        "fresh_target_revalidation_required": True,
        "fresh_environment_revalidation_required": True,
        "fresh_evidence_revalidation_required": True,
        "new_bounded_brain_session_required": True,
        "unknown_effect_surface_before_retry_required": True,
        "safe_handoff_before_event_ack_required": True,
        "cold_start_recovery_present": True,
        "incomplete_prior_session_abandoned_on_restart": True,
        "fresh_revalidation_after_restart_required": True,
        "durable_ack_repairs_handoff_record_without_new_session": True,
        "old_session_resume_present": False,
        "old_request_resume_present": False,
        "old_active_turn_restore_present": False,
        "runtime_plan_restore_present": False,
        "runner_restore_present": False,
        "input_ownership_restore_present": False,
        "stale_target_restore_present": False,
        "capture_subscription_restore_present": False,
        "mcp_session_restore_present": False,
        "worker_process_restore_present": False,
        "authorization_restore_present": False,
        "automatic_execution_resume": False,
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
    "WAKE_REENTRY_CONTRACT",
    "WAKE_REENTRY_SERVICE_SCHEMA",
    "WAKE_REENTRY_STATE_SCHEMA",
    "WAKE_REENTRY_RECORD_SCHEMA",
    "REENTRY_STATUS_BLOCKED",
    "REENTRY_STATUS_RECOVERY_REQUIRED",
    "REENTRY_STATUS_SESSION_STARTED",
    "REENTRY_STATUS_HANDED_OFF",
    "ResidentTemporalWakeReentryError",
    "ResidentTemporalWakeReentryService",
    "resident_temporal_wake_reentry_authority_facts",
]
