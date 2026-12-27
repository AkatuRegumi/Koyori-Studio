from __future__ import annotations

"""CC1 restart-safe Unresolved Work authority.

Unresolved Work records only durable metadata needed to remember that work remains
unfinished and to describe the next *legal fresh continuation route*.  It never
serializes or restores live execution state.  Startup discovery is read-only;
continuation preparation produces a proposal requiring a fresh request/user decision.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import time
import uuid
from typing import Any, Callable, Mapping

from automation_studio.unresolved_work_repository import (
    UnresolvedWorkRepository,
    UnresolvedWorkRepositoryError,
)


UNRESOLVED_WORK_RECORD_SCHEMA = "unresolved_work_record_v0_1"
UNRESOLVED_WORK_RECORD_CONTRACT = (
    "restart_safe_unfinished_goal_metadata_explicit_actor_and_fresh_resume_route_no_live_runtime_state_v0_1"
)
UNRESOLVED_WORK_SNAPSHOT_SCHEMA = "unresolved_work_snapshot_v0_1"
UNRESOLVED_WORK_CONTINUATION_SCHEMA = "unresolved_work_continuation_proposal_v0_1"
UNRESOLVED_WORK_CONTINUATION_CONTRACT = (
    "fresh_bounded_continuation_proposal_only_no_old_request_or_runner_resume_v0_1"
)

STATUS_UNRESOLVED = "UNRESOLVED"
STATUS_RESOLVED = "RESOLVED"
STATUS_ABANDONED = "ABANDONED"
TERMINAL_STATUSES = {STATUS_RESOLVED, STATUS_ABANDONED}

NEXT_ACTOR_USER = "USER"
NEXT_ACTOR_RESIDENT = "RESIDENT"
NEXT_ACTOR_EXTERNAL_ADVISOR = "EXTERNAL_ADVISOR"
NEXT_ACTORS = {NEXT_ACTOR_USER, NEXT_ACTOR_RESIDENT, NEXT_ACTOR_EXTERNAL_ADVISOR}

RESUME_ROUTE_USER_DECISION = "USER_DECISION"
RESUME_ROUTE_FRESH_RESIDENT_REQUEST = "FRESH_RESIDENT_REQUEST"
RESUME_ROUTE_READ_ONLY_REVIEW = "READ_ONLY_REVIEW"
RESUME_ROUTES = {
    RESUME_ROUTE_USER_DECISION,
    RESUME_ROUTE_FRESH_RESIDENT_REQUEST,
    RESUME_ROUTE_READ_ONLY_REVIEW,
}

PENDING_KIND_CLARIFICATION = "CLARIFICATION"
PENDING_KIND_OBSERVATION = "OBSERVATION"
PENDING_KIND_EXTERNAL_ADVICE = "EXTERNAL_ADVICE"
PENDING_KIND_USER_DECISION = "USER_DECISION"
PENDING_KIND_RETRY_AFTER_FAILURE = "RETRY_AFTER_FAILURE"
PENDING_KIND_OTHER = "OTHER"
PENDING_KINDS = {
    PENDING_KIND_CLARIFICATION,
    PENDING_KIND_OBSERVATION,
    PENDING_KIND_EXTERNAL_ADVICE,
    PENDING_KIND_USER_DECISION,
    PENDING_KIND_RETRY_AFTER_FAILURE,
    PENDING_KIND_OTHER,
}

FORBIDDEN_PERSISTED_KEYS = frozenset(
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
    }
)


class UnresolvedWorkError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _validate_id(value: Any, *, code: str, allow_empty: bool = False) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > 512 or any(ord(ch) < 32 for ch in text):
        raise UnresolvedWorkError(code)
    return text


def _validate_digest(value: Any, *, code: str, allow_empty: bool = False) -> str:
    text = _stable_text(value).lower()
    if not text and allow_empty:
        return ""
    if text.startswith("sha256:"):
        text = text[7:]
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise UnresolvedWorkError(code)
    return "sha256:" + text


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _content_hash(payload: Mapping[str, Any]) -> str:
    semantic = {
        key: deepcopy(value)
        for key, value in payload.items()
        if key
        not in {
            "record_revision",
            "created_at_ms",
            "updated_at_ms",
            "content_hash",
            "terminal_at_ms",
        }
    }
    return "sha256:" + sha256(_canonical_json(semantic).encode("utf-8")).hexdigest()


def _validate_no_live_runtime_state(value: Any, *, path: str = "record") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            lowered = str(key).strip().lower()
            if lowered in FORBIDDEN_PERSISTED_KEYS:
                raise UnresolvedWorkError(f"UNRESOLVED_WORK_FORBIDDEN_RUNTIME_FIELD:{path}.{key}")
            _validate_no_live_runtime_state(item, path=f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate_no_live_runtime_state(item, path=f"{path}[{index}]")


def _normalize_refs(values: Any, *, code: str, digest: bool = False) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, (list, tuple)):
        raise UnresolvedWorkError(code)
    normalized: list[str] = []
    for item in values:
        text = _validate_digest(item, code=code) if digest else _validate_id(item, code=code)
        if text not in normalized:
            normalized.append(text)
    return tuple(normalized)


@dataclass(frozen=True, slots=True)
class UnresolvedWorkRecord:
    work_id: str
    root_request_id: str
    goal_ref: str
    goal_sha256: str
    current_stage: str
    reason: str
    pending_kind: str
    required_next_actor: str
    allowed_resume_route: str
    self_id: str = "koyori.local"
    user_scope_id: str = "local_owner"
    evidence_refs: tuple[str, ...] = ()
    dialogue_hashes: tuple[str, ...] = ()
    created_at_ms: int = 0
    updated_at_ms: int = 0
    record_revision: int = 1
    status: str = STATUS_UNRESOLVED
    terminal_state: str = ""
    terminal_at_ms: int = 0
    content_hash: str = ""
    schema: str = UNRESOLVED_WORK_RECORD_SCHEMA
    contract: str = UNRESOLVED_WORK_RECORD_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": self.schema,
            "contract": self.contract,
            "work_id": self.work_id,
            "root_request_id": self.root_request_id,
            "goal_ref": self.goal_ref,
            "goal_sha256": self.goal_sha256,
            "current_stage": self.current_stage,
            "reason": self.reason,
            "pending_kind": self.pending_kind,
            "required_next_actor": self.required_next_actor,
            "allowed_resume_route": self.allowed_resume_route,
            "self_id": self.self_id,
            "user_scope_id": self.user_scope_id,
            "evidence_refs": list(self.evidence_refs),
            "dialogue_hashes": list(self.dialogue_hashes),
            "created_at_ms": int(self.created_at_ms),
            "updated_at_ms": int(self.updated_at_ms),
            "record_revision": int(self.record_revision),
            "status": self.status,
            "terminal_state": self.terminal_state,
            "terminal_at_ms": int(self.terminal_at_ms),
            "content_hash": self.content_hash,
        }
        return payload


@dataclass(frozen=True, slots=True)
class UnresolvedWorkSnapshot:
    repository_revision: int
    records: tuple[UnresolvedWorkRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": UNRESOLVED_WORK_SNAPSHOT_SCHEMA,
            "repository_revision": int(self.repository_revision),
            "unresolved_count": len(self.records),
            "records": [record.to_dict() for record in self.records],
            "read_only": True,
            "runtime_state_restored": False,
            "old_request_resumed": False,
            "old_run_resumed": False,
            "input_ownership_restored": False,
            "framelease_restored": False,
            "mcp_session_restored": False,
        }


@dataclass(frozen=True, slots=True)
class UnresolvedWorkContinuationProposal:
    continuation_id: str
    work_id: str
    root_request_id: str
    goal_ref: str
    current_stage: str
    pending_kind: str
    required_next_actor: str
    allowed_resume_route: str
    created_at_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": UNRESOLVED_WORK_CONTINUATION_SCHEMA,
            "contract": UNRESOLVED_WORK_CONTINUATION_CONTRACT,
            "continuation_id": self.continuation_id,
            "work_id": self.work_id,
            "root_request_id": self.root_request_id,
            "goal_ref": self.goal_ref,
            "current_stage": self.current_stage,
            "pending_kind": self.pending_kind,
            "required_next_actor": self.required_next_actor,
            "allowed_resume_route": self.allowed_resume_route,
            "created_at_ms": int(self.created_at_ms),
            "fresh_request_required": True,
            "explicit_user_or_policy_decision_required": True,
            "old_request_resumed": False,
            "old_run_resumed": False,
            "runtime_plan_restored": False,
            "runner_restored": False,
            "input_ownership_restored": False,
            "held_input_restored": False,
            "framelease_restored": False,
            "capture_subscription_restored": False,
            "mcp_session_restored": False,
            "worker_process_restored": False,
            "execution_authority": False,
        }


def _record_from_mapping(value: Mapping[str, Any]) -> UnresolvedWorkRecord:
    data = dict(value)
    _validate_no_live_runtime_state(data)
    if _stable_text(data.get("schema")) != UNRESOLVED_WORK_RECORD_SCHEMA:
        raise UnresolvedWorkError("UNRESOLVED_WORK_RECORD_SCHEMA_INVALID")
    if _stable_text(data.get("contract")) != UNRESOLVED_WORK_RECORD_CONTRACT:
        raise UnresolvedWorkError("UNRESOLVED_WORK_RECORD_CONTRACT_INVALID")
    status = _stable_text(data.get("status"))
    if status not in {STATUS_UNRESOLVED, STATUS_RESOLVED, STATUS_ABANDONED}:
        raise UnresolvedWorkError("UNRESOLVED_WORK_STATUS_INVALID")
    pending_kind = _stable_text(data.get("pending_kind"))
    if pending_kind not in PENDING_KINDS:
        raise UnresolvedWorkError("UNRESOLVED_WORK_PENDING_KIND_INVALID")
    actor = _stable_text(data.get("required_next_actor"))
    if actor not in NEXT_ACTORS:
        raise UnresolvedWorkError("UNRESOLVED_WORK_NEXT_ACTOR_INVALID")
    route = _stable_text(data.get("allowed_resume_route"))
    if route not in RESUME_ROUTES:
        raise UnresolvedWorkError("UNRESOLVED_WORK_RESUME_ROUTE_INVALID")
    revision = data.get("record_revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise UnresolvedWorkError("UNRESOLVED_WORK_RECORD_REVISION_INVALID")
    created = data.get("created_at_ms")
    updated = data.get("updated_at_ms")
    terminal_at = data.get("terminal_at_ms", 0)
    for number, code in ((created, "CREATED"), (updated, "UPDATED"), (terminal_at, "TERMINAL")):
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise UnresolvedWorkError(f"UNRESOLVED_WORK_{code}_AT_INVALID")
    terminal_state = _stable_text(data.get("terminal_state"))
    if status == STATUS_UNRESOLVED:
        if terminal_state or int(terminal_at):
            raise UnresolvedWorkError("UNRESOLVED_WORK_NONTERMINAL_HAS_TERMINAL_STATE")
    else:
        if terminal_state != status or int(terminal_at) <= 0:
            raise UnresolvedWorkError("UNRESOLVED_WORK_TERMINAL_STATE_INVALID")

    record = UnresolvedWorkRecord(
        work_id=_validate_id(data.get("work_id"), code="UNRESOLVED_WORK_ID_INVALID"),
        root_request_id=_validate_id(data.get("root_request_id"), code="UNRESOLVED_WORK_ROOT_REQUEST_ID_INVALID"),
        goal_ref=_validate_id(data.get("goal_ref"), code="UNRESOLVED_WORK_GOAL_REF_INVALID"),
        goal_sha256=_validate_digest(data.get("goal_sha256"), code="UNRESOLVED_WORK_GOAL_HASH_INVALID"),
        current_stage=_validate_id(data.get("current_stage"), code="UNRESOLVED_WORK_STAGE_INVALID"),
        reason=_validate_id(data.get("reason"), code="UNRESOLVED_WORK_REASON_INVALID"),
        pending_kind=pending_kind,
        required_next_actor=actor,
        allowed_resume_route=route,
        self_id=_validate_id(data.get("self_id"), code="UNRESOLVED_WORK_SELF_ID_INVALID"),
        user_scope_id=_validate_id(data.get("user_scope_id"), code="UNRESOLVED_WORK_USER_SCOPE_ID_INVALID"),
        evidence_refs=_normalize_refs(data.get("evidence_refs", []), code="UNRESOLVED_WORK_EVIDENCE_REF_INVALID"),
        dialogue_hashes=_normalize_refs(data.get("dialogue_hashes", []), code="UNRESOLVED_WORK_DIALOGUE_HASH_INVALID", digest=True),
        created_at_ms=int(created),
        updated_at_ms=int(updated),
        record_revision=int(revision),
        status=status,
        terminal_state=terminal_state,
        terminal_at_ms=int(terminal_at),
        content_hash=_validate_digest(data.get("content_hash"), code="UNRESOLVED_WORK_CONTENT_HASH_INVALID"),
    )
    expected = _content_hash(record.to_dict())
    if record.content_hash != expected:
        raise UnresolvedWorkError("UNRESOLVED_WORK_CONTENT_HASH_MISMATCH")
    return record


def _make_record(**kwargs: Any) -> UnresolvedWorkRecord:
    payload = dict(kwargs)
    payload.setdefault("schema", UNRESOLVED_WORK_RECORD_SCHEMA)
    payload.setdefault("contract", UNRESOLVED_WORK_RECORD_CONTRACT)
    payload.setdefault("evidence_refs", [])
    payload.setdefault("dialogue_hashes", [])
    payload.setdefault("terminal_state", "")
    payload.setdefault("terminal_at_ms", 0)
    payload["content_hash"] = ""
    payload["content_hash"] = _content_hash(payload)
    return _record_from_mapping(payload)


class UnresolvedWorkService:
    def __init__(
        self,
        repository: UnresolvedWorkRepository | None = None,
        *,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self.repository = repository or UnresolvedWorkRepository()
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))

    def _load_records(self) -> tuple[dict[str, Any], list[UnresolvedWorkRecord]]:
        state = self.repository.load()
        records = [_record_from_mapping(item) for item in state.get("records", [])]
        ids = [item.work_id for item in records]
        if len(ids) != len(set(ids)):
            raise UnresolvedWorkError("UNRESOLVED_WORK_DUPLICATE_ID")
        return state, records

    def create_unresolved(
        self,
        *,
        root_request_id: str,
        goal_ref: str,
        goal_sha256: str,
        current_stage: str,
        reason: str,
        pending_kind: str,
        required_next_actor: str,
        allowed_resume_route: str,
        self_id: str = "koyori.local",
        user_scope_id: str = "local_owner",
        evidence_refs: tuple[str, ...] | list[str] = (),
        dialogue_hashes: tuple[str, ...] | list[str] = (),
        work_id: str | None = None,
        expected_repository_revision: int | None = None,
    ) -> UnresolvedWorkRecord:
        state, records = self._load_records()
        observed = int(state["revision"])
        if expected_repository_revision is not None and int(expected_repository_revision) != observed:
            raise UnresolvedWorkRepositoryError(
                f"UNRESOLVED_WORK_REVISION_CONFLICT:expected={expected_repository_revision}:observed={observed}"
            )
        identifier = _stable_text(work_id) or f"unresolved.{uuid.uuid4().hex}"
        if any(item.work_id == identifier for item in records):
            raise UnresolvedWorkError("UNRESOLVED_WORK_ID_ALREADY_EXISTS")
        now = int(self._now_ms())
        record = _make_record(
            work_id=identifier,
            root_request_id=root_request_id,
            goal_ref=goal_ref,
            goal_sha256=goal_sha256,
            current_stage=current_stage,
            reason=reason,
            pending_kind=pending_kind,
            required_next_actor=required_next_actor,
            allowed_resume_route=allowed_resume_route,
            self_id=self_id,
            user_scope_id=user_scope_id,
            evidence_refs=list(evidence_refs),
            dialogue_hashes=list(dialogue_hashes),
            created_at_ms=now,
            updated_at_ms=now,
            record_revision=1,
            status=STATUS_UNRESOLVED,
            terminal_state="",
            terminal_at_ms=0,
        )
        records.append(record)
        target = deepcopy(state)
        target["revision"] = observed + 1
        target["records"] = [item.to_dict() for item in records]
        self.repository.compare_and_swap(target, expected_revision=observed)
        return record

    def snapshot_unresolved(self, *, user_scope_id: str | None = None) -> UnresolvedWorkSnapshot:
        state, records = self._load_records()
        scope = _stable_text(user_scope_id)
        active = [
            item
            for item in records
            if item.status == STATUS_UNRESOLVED and (not scope or item.user_scope_id == scope)
        ]
        active.sort(key=lambda item: (item.updated_at_ms, item.created_at_ms, item.work_id), reverse=True)
        return UnresolvedWorkSnapshot(repository_revision=int(state["revision"]), records=tuple(active))

    def startup_discover(self, *, user_scope_id: str | None = None) -> UnresolvedWorkSnapshot:
        """Read-only restart discovery.  It deliberately performs no continuation."""
        return self.snapshot_unresolved(user_scope_id=user_scope_id)

    def prepare_fresh_continuation(self, work_id: str) -> UnresolvedWorkContinuationProposal:
        _state, records = self._load_records()
        target = next((item for item in records if item.work_id == work_id), None)
        if target is None:
            raise UnresolvedWorkError("UNRESOLVED_WORK_NOT_FOUND")
        if target.status != STATUS_UNRESOLVED:
            raise UnresolvedWorkError("UNRESOLVED_WORK_NOT_ACTIVE")
        now = int(self._now_ms())
        return UnresolvedWorkContinuationProposal(
            continuation_id=f"continuation.{uuid.uuid4().hex}",
            work_id=target.work_id,
            root_request_id=target.root_request_id,
            goal_ref=target.goal_ref,
            current_stage=target.current_stage,
            pending_kind=target.pending_kind,
            required_next_actor=target.required_next_actor,
            allowed_resume_route=target.allowed_resume_route,
            created_at_ms=now,
        )

    def update_unresolved(
        self,
        work_id: str,
        *,
        current_stage: str,
        reason: str,
        pending_kind: str,
        required_next_actor: str,
        allowed_resume_route: str,
        evidence_refs: tuple[str, ...] | list[str] = (),
        dialogue_hashes: tuple[str, ...] | list[str] = (),
        expected_record_revision: int,
        expected_repository_revision: int | None = None,
    ) -> UnresolvedWorkRecord:
        state, records = self._load_records()
        observed_repo = int(state["revision"])
        if expected_repository_revision is not None and int(expected_repository_revision) != observed_repo:
            raise UnresolvedWorkRepositoryError(
                f"UNRESOLVED_WORK_REVISION_CONFLICT:expected={expected_repository_revision}:observed={observed_repo}"
            )
        index = next((i for i, item in enumerate(records) if item.work_id == work_id), None)
        if index is None:
            raise UnresolvedWorkError("UNRESOLVED_WORK_NOT_FOUND")
        current = records[index]
        if current.status != STATUS_UNRESOLVED:
            raise UnresolvedWorkError("UNRESOLVED_WORK_NOT_ACTIVE")
        if int(expected_record_revision) != current.record_revision:
            raise UnresolvedWorkError(
                f"UNRESOLVED_WORK_RECORD_REVISION_CONFLICT:expected={expected_record_revision}:observed={current.record_revision}"
            )
        now = int(self._now_ms())
        updated = _make_record(
            work_id=current.work_id,
            root_request_id=current.root_request_id,
            goal_ref=current.goal_ref,
            goal_sha256=current.goal_sha256,
            current_stage=current_stage,
            reason=reason,
            pending_kind=pending_kind,
            required_next_actor=required_next_actor,
            allowed_resume_route=allowed_resume_route,
            self_id=current.self_id,
            user_scope_id=current.user_scope_id,
            evidence_refs=list(evidence_refs),
            dialogue_hashes=list(dialogue_hashes),
            created_at_ms=current.created_at_ms,
            updated_at_ms=now,
            record_revision=current.record_revision + 1,
            status=STATUS_UNRESOLVED,
            terminal_state="",
            terminal_at_ms=0,
        )
        records[index] = updated
        target_state = deepcopy(state)
        target_state["revision"] = observed_repo + 1
        target_state["records"] = [item.to_dict() for item in records]
        self.repository.compare_and_swap(target_state, expected_revision=observed_repo)
        return updated

    def mark_terminal(
        self,
        work_id: str,
        *,
        terminal_state: str,
        expected_record_revision: int,
        reason: str,
    ) -> UnresolvedWorkRecord:
        if terminal_state not in TERMINAL_STATUSES:
            raise UnresolvedWorkError("UNRESOLVED_WORK_TERMINAL_STATUS_INVALID")
        state, records = self._load_records()
        observed_repo = int(state["revision"])
        index = next((i for i, item in enumerate(records) if item.work_id == work_id), None)
        if index is None:
            raise UnresolvedWorkError("UNRESOLVED_WORK_NOT_FOUND")
        current = records[index]
        if current.status != STATUS_UNRESOLVED:
            raise UnresolvedWorkError("UNRESOLVED_WORK_ALREADY_TERMINAL")
        if int(expected_record_revision) != current.record_revision:
            raise UnresolvedWorkError(
                f"UNRESOLVED_WORK_RECORD_REVISION_CONFLICT:expected={expected_record_revision}:observed={current.record_revision}"
            )
        now = int(self._now_ms())
        terminal = _make_record(
            work_id=current.work_id,
            root_request_id=current.root_request_id,
            goal_ref=current.goal_ref,
            goal_sha256=current.goal_sha256,
            current_stage=current.current_stage,
            reason=reason,
            pending_kind=current.pending_kind,
            required_next_actor=current.required_next_actor,
            allowed_resume_route=current.allowed_resume_route,
            self_id=current.self_id,
            user_scope_id=current.user_scope_id,
            evidence_refs=list(current.evidence_refs),
            dialogue_hashes=list(current.dialogue_hashes),
            created_at_ms=current.created_at_ms,
            updated_at_ms=now,
            record_revision=current.record_revision + 1,
            status=terminal_state,
            terminal_state=terminal_state,
            terminal_at_ms=now,
        )
        records[index] = terminal
        receipt = {
            "work_id": terminal.work_id,
            "record_revision": terminal.record_revision,
            "terminal_state": terminal_state,
            "terminal_at_ms": now,
            "content_hash": terminal.content_hash,
            "old_request_resumed": False,
            "old_run_resumed": False,
            "runtime_state_restored": False,
        }
        target_state = deepcopy(state)
        target_state["revision"] = observed_repo + 1
        target_state["records"] = [item.to_dict() for item in records]
        target_state["terminal_receipts"] = list(target_state.get("terminal_receipts", [])) + [receipt]
        self.repository.compare_and_swap(target_state, expected_revision=observed_repo)
        return terminal


__all__ = [
    "UNRESOLVED_WORK_RECORD_SCHEMA",
    "UNRESOLVED_WORK_RECORD_CONTRACT",
    "UNRESOLVED_WORK_SNAPSHOT_SCHEMA",
    "UNRESOLVED_WORK_CONTINUATION_SCHEMA",
    "UNRESOLVED_WORK_CONTINUATION_CONTRACT",
    "STATUS_UNRESOLVED",
    "STATUS_RESOLVED",
    "STATUS_ABANDONED",
    "NEXT_ACTOR_USER",
    "NEXT_ACTOR_RESIDENT",
    "NEXT_ACTOR_EXTERNAL_ADVISOR",
    "RESUME_ROUTE_USER_DECISION",
    "RESUME_ROUTE_FRESH_RESIDENT_REQUEST",
    "RESUME_ROUTE_READ_ONLY_REVIEW",
    "PENDING_KIND_CLARIFICATION",
    "PENDING_KIND_OBSERVATION",
    "PENDING_KIND_EXTERNAL_ADVICE",
    "PENDING_KIND_USER_DECISION",
    "PENDING_KIND_RETRY_AFTER_FAILURE",
    "PENDING_KIND_OTHER",
    "UnresolvedWorkError",
    "UnresolvedWorkRecord",
    "UnresolvedWorkSnapshot",
    "UnresolvedWorkContinuationProposal",
    "UnresolvedWorkService",
]
