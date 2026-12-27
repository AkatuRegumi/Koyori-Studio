from __future__ import annotations

"""EC4 episodic task memory + stable self model for Brain Embodiment.

EC4 closes two local embodiment gaps without turning a replaceable Brain provider
into a memory authority:

* a bounded, durable, provenance-bearing task-episode history that records admitted
  local product facts such as what Koyori did, what worked/failed and what the user
  corrected; and
* a provider-neutral StableSelfModel that projects already-admitted SelfKnowledge
  plus *references* to current body capabilities / authority constraints.

A BE0 ``PROPOSE_MEMORY`` response remains a candidate after BE3/BE4.  This module's
``BrainMemoryReviewOwner`` may materialize that candidate for local review, but no
write occurs until an explicit product-owned ``MemoryAdmissionDecision`` approves
one exact target write.  Self facts are written only through the already-existing
PM1 ``SelfKnowledgeStore``.  Task episodes use their own authority-separated local
store.  Provider/model replacement therefore cannot erase or silently rewrite
Koyori's stable self.

This module has no RuntimePlan, Runner, InputService, Capture, shell/subprocess,
SceneState-truth, capability-admission, trust, network, Honeycomb, or scheduler
authority.  It stores no chain-of-thought, raw conversation transcript, raw media,
filesystem handle or executable command.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from types import MappingProxyType
from typing import Any, Iterable, Iterator, Mapping, Sequence

from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskSessionError, BrainTaskWorkItem
from automation_studio.self_knowledge import DEFAULT_SELF_ID, SelfKnowledgeSnapshot, SelfKnowledgeStore
from automation_studio.unresolved_work_repository import default_cognitive_continuity_root


BRAIN_EPISODIC_SELF_MODEL_CONTRACT = (
    "ec4_product_owned_explicit_memory_review_admission_bounded_durable_task_episode_history_"
    "separate_selfknowledge_authority_provider_neutral_stable_self_projection_content_hash_"
    "provenance_searchable_bounded_summaries_capability_refs_only_no_raw_conversation_media_"
    "chainofthought_provider_truth_autowrite_runtimeplan_runner_input_capture_shell_scene_"
    "capability_trust_network_second_runtime_scheduler_or_hidden_fallback_authority_v0_1"
)
BRAIN_TASK_EPISODE_SCHEMA = "brain_task_episode_v0_1"
BRAIN_TASK_EPISODE_STATE_SCHEMA = "brain_task_episode_state_v0_1"
BRAIN_TASK_EPISODE_STATE_CONTRACT = (
    "authority_separated_task_episode_atomic_cas_bounded_history_product_admission_only_v0_1"
)
BRAIN_MEMORY_PROPOSAL_CANDIDATE_SCHEMA = "brain_memory_review_candidate_v0_1"
BRAIN_MEMORY_ADMISSION_DECISION_SCHEMA = "brain_memory_admission_decision_v0_1"
BRAIN_STABLE_SELF_MODEL_SCHEMA = "brain_stable_self_model_v0_1"
BRAIN_EPISODE_QUERY_SCHEMA = "brain_episode_query_result_v0_1"
BRAIN_TASK_EPISODE_FILENAME = "brain_task_episodes_v1.json"

MEMORY_ROUTE_OWNER = "memory.review_candidate"
MEMORY_WORK_KIND = "MEMORY_REVIEW_PROPOSAL"

EPISODE_EVENT_KINDS = frozenset(
    {
        "ACTION_RESULT",
        "OBSERVATION_RESULT",
        "TOOL_RESULT",
        "USER_CORRECTION",
        "CHECKPOINT",
        "TASK_COMPLETION",
        "TASK_FAILURE",
        "MEMORY_REVIEW",
    }
)
EPISODE_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "PARTIAL", "CORRECTED", "COMPLETED", "UNKNOWN"})
EPISODE_SOURCE_KINDS = frozenset({"canonical_product", "brain_memory_review", "user_correction", "manual_import"})
REVIEWER_KINDS = frozenset({"PRODUCT_POLICY", "LOCAL_OWNER", "USER_APPROVED"})

DEFAULT_MAX_EPISODES = 2048
DEFAULT_QUERY_LIMIT = 12
MAX_QUERY_LIMIT = 32
MAX_SUMMARY_CHARS = 2000
MAX_REFS = 32
MAX_BODY_CAPABILITY_REFS = 128
MAX_SELF_FACTS = 128
MAX_ARCHITECTURE_CONSTRAINTS = 32
MAX_STATE_BYTES = 8 * 1024 * 1024
_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_WORD_RE = re.compile(r"[a-z0-9_./:+-]+", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")


class BrainEpisodicSelfModelError(ValueError):
    pass


def _stable_text(value: Any, *, code: str, allow_empty: bool = False, limit: int = 512) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise BrainEpisodicSelfModelError(code)
    return text


def _identifier(value: Any, *, code: str, allow_empty: bool = False) -> str:
    return _stable_text(value, code=code, allow_empty=allow_empty, limit=512)


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BrainEpisodicSelfModelError("EC4_JSON_INVALID") from exc


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _state_hash(payload: Mapping[str, Any]) -> str:
    return _sha256_payload({k: deepcopy(v) for k, v in payload.items() if k != "state_hash"})


def _deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): _deep_freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_deep_freeze(v) for v in value)
    if isinstance(value, tuple):
        return tuple(_deep_freeze(v) for v in value)
    return value


def _thaw_jsonish(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _thaw_jsonish(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_thaw_jsonish(v) for v in value]
    if isinstance(value, list):
        return [_thaw_jsonish(v) for v in value]
    return value


def _json_safe(value: Any, *, code: str) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise BrainEpisodicSelfModelError(code)
    try:
        encoded = json.dumps(_thaw_jsonish(value), ensure_ascii=False, sort_keys=True, allow_nan=False)
        return json.loads(encoded)
    except Exception as exc:  # pragma: no cover - concrete JSON encoder error varies
        raise BrainEpisodicSelfModelError(code) from exc


def _refs(values: Iterable[Any], *, code: str, limit: int = MAX_REFS) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray, memoryview)):
        raise BrainEpisodicSelfModelError(code)
    result: list[str] = []
    for value in values:
        item = _identifier(value, code=code)
        if item not in result:
            result.append(item)
        if len(result) > limit:
            raise BrainEpisodicSelfModelError(code)
    return tuple(result)


def _tokens(*values: Any) -> set[str]:
    result: set[str] = set()
    for raw in values:
        text = str(raw or "").lower()
        result.update(token for token in _WORD_RE.findall(text) if len(token) >= 2)
        for block in _CJK_RE.findall(text):
            if len(block) <= 2:
                result.add(block)
            else:
                result.update(block[index : index + 2] for index in range(len(block) - 1))
    return result


def default_brain_task_episode_path() -> Path:
    return default_cognitive_continuity_root() / "episodic_memory" / BRAIN_TASK_EPISODE_FILENAME


@dataclass(frozen=True, slots=True)
class MemoryAdmissionDecision:
    decision_ref: str
    approved: bool
    reviewer_kind: str
    reason_ref: str
    decided_at_ms: int
    schema: str = BRAIN_MEMORY_ADMISSION_DECISION_SCHEMA
    contract: str = BRAIN_EPISODIC_SELF_MODEL_CONTRACT

    def __post_init__(self) -> None:
        _identifier(self.decision_ref, code="EC4_DECISION_REF_INVALID")
        if not isinstance(self.approved, bool):
            raise BrainEpisodicSelfModelError("EC4_DECISION_APPROVED_INVALID")
        normalized_reviewer = _stable_text(self.reviewer_kind, code="EC4_REVIEWER_KIND_INVALID", limit=64).upper()
        if normalized_reviewer not in REVIEWER_KINDS:
            raise BrainEpisodicSelfModelError("EC4_REVIEWER_KIND_UNSUPPORTED")
        object.__setattr__(self, "reviewer_kind", normalized_reviewer)
        _identifier(self.reason_ref, code="EC4_DECISION_REASON_REF_INVALID")
        if isinstance(self.decided_at_ms, bool) or not isinstance(self.decided_at_ms, int) or self.decided_at_ms <= 0:
            raise BrainEpisodicSelfModelError("EC4_DECISION_TIMESTAMP_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "decision_ref": self.decision_ref,
            "approved": self.approved,
            "reviewer_kind": self.reviewer_kind,
            "reason_ref": self.reason_ref,
            "decided_at_ms": self.decided_at_ms,
            "product_owned": True,
            "provider_mutable": False,
        }


@dataclass(frozen=True, slots=True)
class BrainMemoryProposalCandidate:
    candidate_id: str
    session_id: str
    goal_ref: str
    work_ref: str
    route_ticket_id: str
    source_turn_id: str
    summary: str
    subject_ref: str
    candidate_ref: str
    evidence_refs: tuple[str, ...]
    constraint_refs: tuple[str, ...]
    provider_id: str
    model_id: str
    created_at_ms: int
    schema: str = BRAIN_MEMORY_PROPOSAL_CANDIDATE_SCHEMA
    contract: str = BRAIN_EPISODIC_SELF_MODEL_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "candidate_id": self.candidate_id,
            "session_id": self.session_id,
            "goal_ref": self.goal_ref,
            "work_ref": self.work_ref,
            "route_ticket_id": self.route_ticket_id,
            "source_turn_id": self.source_turn_id,
            "summary": self.summary,
            "subject_ref": self.subject_ref,
            "candidate_ref": self.candidate_ref,
            "evidence_refs": list(self.evidence_refs),
            "constraint_refs": list(self.constraint_refs),
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "created_at_ms": self.created_at_ms,
            "candidate_only": True,
            "durable_truth_admitted": False,
            "memory_write_authority": False,
        }


def _episode_semantic_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": BRAIN_TASK_EPISODE_SCHEMA,
        "contract": BRAIN_EPISODIC_SELF_MODEL_CONTRACT,
        "episode_id": str(record.get("episode_id", "") or ""),
        "session_id": str(record.get("session_id", "") or ""),
        "goal_ref": str(record.get("goal_ref", "") or ""),
        "event_kind": str(record.get("event_kind", "") or ""),
        "outcome": str(record.get("outcome", "") or ""),
        "summary": str(record.get("summary", "") or ""),
        "subject_ref": str(record.get("subject_ref", "") or ""),
        "evidence_refs": list(record.get("evidence_refs", []) or []),
        "result_refs": list(record.get("result_refs", []) or []),
        "capability_refs": list(record.get("capability_refs", []) or []),
        "body_state_ref": str(record.get("body_state_ref", "") or ""),
        "source_kind": str(record.get("source_kind", "") or ""),
        "source_ref": str(record.get("source_ref", "") or ""),
        "admission_decision_ref": str(record.get("admission_decision_ref", "") or ""),
        "provider_id": str(record.get("provider_id", "") or ""),
        "model_id": str(record.get("model_id", "") or ""),
        "occurred_at_ms": int(record.get("occurred_at_ms", 0) or 0),
    }


def validate_task_episode(record: Any) -> dict[str, Any]:
    if not isinstance(record, Mapping):
        raise BrainEpisodicSelfModelError("EC4_EPISODE_OBJECT_REQUIRED")
    data = deepcopy(dict(record))
    allowed = {
        "schema", "contract", "episode_id", "session_id", "goal_ref", "event_kind", "outcome",
        "summary", "subject_ref", "evidence_refs", "result_refs", "capability_refs", "body_state_ref",
        "source_kind", "source_ref", "admission_decision_ref", "provider_id", "model_id",
        "occurred_at_ms", "content_hash",
    }
    if set(data) - allowed:
        raise BrainEpisodicSelfModelError("EC4_EPISODE_ADDITIONAL_FIELD")
    if data.get("schema") != BRAIN_TASK_EPISODE_SCHEMA:
        raise BrainEpisodicSelfModelError("EC4_EPISODE_SCHEMA_UNSUPPORTED")
    if data.get("contract") != BRAIN_EPISODIC_SELF_MODEL_CONTRACT:
        raise BrainEpisodicSelfModelError("EC4_EPISODE_CONTRACT_UNSUPPORTED")
    for key, code, allow_empty in (
        ("episode_id", "EC4_EPISODE_ID_INVALID", False),
        ("session_id", "EC4_EPISODE_SESSION_ID_INVALID", False),
        ("goal_ref", "EC4_EPISODE_GOAL_REF_INVALID", False),
        ("subject_ref", "EC4_EPISODE_SUBJECT_REF_INVALID", True),
        ("body_state_ref", "EC4_EPISODE_BODY_STATE_REF_INVALID", True),
        ("source_ref", "EC4_EPISODE_SOURCE_REF_INVALID", False),
        ("admission_decision_ref", "EC4_EPISODE_DECISION_REF_INVALID", False),
        ("provider_id", "EC4_EPISODE_PROVIDER_ID_INVALID", True),
        ("model_id", "EC4_EPISODE_MODEL_ID_INVALID", True),
    ):
        _identifier(data.get(key), code=code, allow_empty=allow_empty)
    event_kind = _stable_text(data.get("event_kind"), code="EC4_EPISODE_EVENT_KIND_INVALID", limit=64).upper()
    if event_kind not in EPISODE_EVENT_KINDS:
        raise BrainEpisodicSelfModelError("EC4_EPISODE_EVENT_KIND_UNSUPPORTED")
    outcome = _stable_text(data.get("outcome"), code="EC4_EPISODE_OUTCOME_INVALID", limit=64).upper()
    if outcome not in EPISODE_OUTCOMES:
        raise BrainEpisodicSelfModelError("EC4_EPISODE_OUTCOME_UNSUPPORTED")
    source_kind = _stable_text(data.get("source_kind"), code="EC4_EPISODE_SOURCE_KIND_INVALID", limit=64)
    if source_kind not in EPISODE_SOURCE_KINDS:
        raise BrainEpisodicSelfModelError("EC4_EPISODE_SOURCE_KIND_UNSUPPORTED")
    data["summary"] = _stable_text(data.get("summary"), code="EC4_EPISODE_SUMMARY_INVALID", limit=MAX_SUMMARY_CHARS)
    data["evidence_refs"] = list(_refs(data.get("evidence_refs", []), code="EC4_EPISODE_EVIDENCE_REFS_INVALID"))
    data["result_refs"] = list(_refs(data.get("result_refs", []), code="EC4_EPISODE_RESULT_REFS_INVALID"))
    data["capability_refs"] = list(_refs(data.get("capability_refs", []), code="EC4_EPISODE_CAPABILITY_REFS_INVALID"))
    occurred = data.get("occurred_at_ms")
    if isinstance(occurred, bool) or not isinstance(occurred, int) or occurred <= 0:
        raise BrainEpisodicSelfModelError("EC4_EPISODE_OCCURRED_AT_INVALID")
    expected = _sha256_payload(_episode_semantic_payload(data))
    if str(data.get("content_hash", "") or "").lower() != expected:
        raise BrainEpisodicSelfModelError("EC4_EPISODE_CONTENT_HASH_MISMATCH")
    return data


class BrainTaskEpisodeStore:
    """Authority-separated durable task-episode journal with bounded retention."""

    def __init__(self, path: str | Path | None = None, *, max_records: int = DEFAULT_MAX_EPISODES) -> None:
        if isinstance(max_records, bool) or not isinstance(max_records, int) or not 1 <= max_records <= 100_000:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_MAX_RECORDS_INVALID")
        self.path = Path(path or default_brain_task_episode_path()).expanduser().resolve(strict=False)
        self.max_records = int(max_records)
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._thread_lock = threading.RLock()

    def _empty_state(self) -> dict[str, Any]:
        state = {
            "schema": BRAIN_TASK_EPISODE_STATE_SCHEMA,
            "contract": BRAIN_TASK_EPISODE_STATE_CONTRACT,
            "revision": 0,
            "records": [],
            "state_hash": "",
        }
        state["state_hash"] = _state_hash(state)
        return state

    def _validate_state(self, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_OBJECT_REQUIRED")
        state = deepcopy(dict(raw))
        if set(state) - {"schema", "contract", "revision", "records", "state_hash"}:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_ADDITIONAL_FIELD")
        if state.get("schema") != BRAIN_TASK_EPISODE_STATE_SCHEMA:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_SCHEMA_UNSUPPORTED")
        if state.get("contract") != BRAIN_TASK_EPISODE_STATE_CONTRACT:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_CONTRACT_UNSUPPORTED")
        revision = state.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_REVISION_INVALID")
        if not isinstance(state.get("records"), list):
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_RECORDS_INVALID")
        records = [validate_task_episode(item) for item in state["records"]]
        ids = [item["episode_id"] for item in records]
        if len(ids) != len(set(ids)):
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_DUPLICATE_ID")
        if len(records) > self.max_records:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_RECORD_BUDGET_EXCEEDED")
        state["records"] = records
        if str(state.get("state_hash", "") or "") != _state_hash(state):
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_HASH_MISMATCH")
        if len(_canonical_json(state).encode("utf-8")) > MAX_STATE_BYTES:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STATE_BYTE_BUDGET_EXCEEDED")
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
            raise BrainEpisodicSelfModelError(f"EC4_EPISODE_STATE_READ_FAILED:{type(exc).__name__}:{exc}") from exc
        return self._validate_state(raw)

    def load(self) -> Mapping[str, Any]:
        with self._thread_lock:
            if not self.path.exists():
                return _deep_freeze(self._empty_state())
            with self._exclusive_file_lock():
                return _deep_freeze(self._load_unlocked())

    def _compare_and_swap(self, target: Mapping[str, Any], *, expected_revision: int) -> dict[str, Any]:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_EXPECTED_REVISION_INVALID")
        normalized = deepcopy(dict(target))
        normalized["schema"] = BRAIN_TASK_EPISODE_STATE_SCHEMA
        normalized["contract"] = BRAIN_TASK_EPISODE_STATE_CONTRACT
        if int(normalized.get("revision", -1)) != expected_revision + 1:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_TARGET_REVISION_INVALID")
        normalized["state_hash"] = ""
        normalized["state_hash"] = _state_hash(normalized)
        normalized = self._validate_state(normalized)
        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                if int(current["revision"]) != expected_revision:
                    raise BrainEpisodicSelfModelError("EC4_EPISODE_REPOSITORY_REVISION_CONFLICT")
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temp_path: Path | None = None
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="w", encoding="utf-8", newline="\n", prefix=f".{self.path.name}.",
                        suffix=".tmp", dir=self.path.parent, delete=False,
                    ) as handle:
                        temp_path = Path(handle.name)
                        handle.write(json.dumps(normalized, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n")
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
                return deepcopy(normalized)

    def append(
        self,
        *,
        episode_id: str,
        session_id: str,
        goal_ref: str,
        event_kind: str,
        outcome: str,
        summary: str,
        subject_ref: str = "",
        evidence_refs: Sequence[str] = (),
        result_refs: Sequence[str] = (),
        capability_refs: Sequence[str] = (),
        body_state_ref: str = "",
        source_kind: str,
        source_ref: str,
        admission_decision_ref: str,
        provider_id: str = "",
        model_id: str = "",
        occurred_at_ms: int | None = None,
        expected_repository_revision: int,
    ) -> dict[str, Any]:
        state = self._load_unlocked() if not self.path.exists() else dict(self.load())
        if int(state["revision"]) != expected_repository_revision:
            raise BrainEpisodicSelfModelError("EC4_EPISODE_REPOSITORY_REVISION_CONFLICT")
        eid = _identifier(episode_id, code="EC4_EPISODE_ID_INVALID")
        if any(str(item.get("episode_id", "")) == eid for item in state["records"]):
            raise BrainEpisodicSelfModelError("EC4_EPISODE_ID_ALREADY_EXISTS")
        timestamp = int(occurred_at_ms if occurred_at_ms is not None else time.time() * 1000)
        record = {
            "schema": BRAIN_TASK_EPISODE_SCHEMA,
            "contract": BRAIN_EPISODIC_SELF_MODEL_CONTRACT,
            "episode_id": eid,
            "session_id": _identifier(session_id, code="EC4_EPISODE_SESSION_ID_INVALID"),
            "goal_ref": _identifier(goal_ref, code="EC4_EPISODE_GOAL_REF_INVALID"),
            "event_kind": _stable_text(event_kind, code="EC4_EPISODE_EVENT_KIND_INVALID", limit=64).upper(),
            "outcome": _stable_text(outcome, code="EC4_EPISODE_OUTCOME_INVALID", limit=64).upper(),
            "summary": _stable_text(summary, code="EC4_EPISODE_SUMMARY_INVALID", limit=MAX_SUMMARY_CHARS),
            "subject_ref": _identifier(subject_ref, code="EC4_EPISODE_SUBJECT_REF_INVALID", allow_empty=True),
            "evidence_refs": list(_refs(evidence_refs, code="EC4_EPISODE_EVIDENCE_REFS_INVALID")),
            "result_refs": list(_refs(result_refs, code="EC4_EPISODE_RESULT_REFS_INVALID")),
            "capability_refs": list(_refs(capability_refs, code="EC4_EPISODE_CAPABILITY_REFS_INVALID")),
            "body_state_ref": _identifier(body_state_ref, code="EC4_EPISODE_BODY_STATE_REF_INVALID", allow_empty=True),
            "source_kind": _stable_text(source_kind, code="EC4_EPISODE_SOURCE_KIND_INVALID", limit=64),
            "source_ref": _identifier(source_ref, code="EC4_EPISODE_SOURCE_REF_INVALID"),
            "admission_decision_ref": _identifier(admission_decision_ref, code="EC4_EPISODE_DECISION_REF_INVALID"),
            "provider_id": _identifier(provider_id, code="EC4_EPISODE_PROVIDER_ID_INVALID", allow_empty=True),
            "model_id": _identifier(model_id, code="EC4_EPISODE_MODEL_ID_INVALID", allow_empty=True),
            "occurred_at_ms": timestamp,
            "content_hash": "",
        }
        record["content_hash"] = _sha256_payload(_episode_semantic_payload(record))
        record = validate_task_episode(record)
        records = [deepcopy(dict(item)) for item in state["records"]]
        records.append(record)
        records.sort(key=lambda item: (int(item["occurred_at_ms"]), item["episode_id"]))
        if len(records) > self.max_records:
            records = records[-self.max_records :]
        target = {
            "schema": BRAIN_TASK_EPISODE_STATE_SCHEMA,
            "contract": BRAIN_TASK_EPISODE_STATE_CONTRACT,
            "revision": expected_repository_revision + 1,
            "records": records,
            "state_hash": "",
        }
        self._compare_and_swap(target, expected_revision=expected_repository_revision)
        return deepcopy(record)

    def query(
        self,
        *,
        goal_ref: str = "",
        session_id: str = "",
        terms: Sequence[str] = (),
        event_kinds: Sequence[str] = (),
        outcomes: Sequence[str] = (),
        limit: int = DEFAULT_QUERY_LIMIT,
    ) -> "BrainEpisodeQueryResult":
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_QUERY_LIMIT:
            raise BrainEpisodicSelfModelError("EC4_QUERY_LIMIT_INVALID")
        goal = _identifier(goal_ref, code="EC4_QUERY_GOAL_REF_INVALID", allow_empty=True)
        session = _identifier(session_id, code="EC4_QUERY_SESSION_ID_INVALID", allow_empty=True)
        query_terms = _refs(terms, code="EC4_QUERY_TERMS_INVALID", limit=32)
        event_filter = tuple(_stable_text(x, code="EC4_QUERY_EVENT_KIND_INVALID", limit=64).upper() for x in event_kinds)
        if any(item not in EPISODE_EVENT_KINDS for item in event_filter):
            raise BrainEpisodicSelfModelError("EC4_QUERY_EVENT_KIND_UNSUPPORTED")
        outcome_filter = tuple(_stable_text(x, code="EC4_QUERY_OUTCOME_INVALID", limit=64).upper() for x in outcomes)
        if any(item not in EPISODE_OUTCOMES for item in outcome_filter):
            raise BrainEpisodicSelfModelError("EC4_QUERY_OUTCOME_UNSUPPORTED")
        wanted = _tokens(*query_terms)
        state = self.load()
        scored: list[tuple[int, int, str, Mapping[str, Any]]] = []
        for record in state["records"]:
            if goal and record["goal_ref"] != goal:
                continue
            if session and record["session_id"] != session:
                continue
            if event_filter and record["event_kind"] not in event_filter:
                continue
            if outcome_filter and record["outcome"] not in outcome_filter:
                continue
            haystack = _tokens(
                record["summary"], record["event_kind"], record["outcome"], record["subject_ref"],
                *record["evidence_refs"], *record["result_refs"], *record["capability_refs"],
            )
            overlap = len(wanted & haystack) if wanted else 0
            if wanted and overlap == 0:
                continue
            score = overlap * 100 + (25 if goal and record["goal_ref"] == goal else 0) + (25 if session and record["session_id"] == session else 0)
            scored.append((score, int(record["occurred_at_ms"]), record["episode_id"], record))
        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        selected = tuple(_deep_freeze(deepcopy(dict(item[3]))) for item in scored[:limit])
        query_payload = {
            "goal_ref": goal,
            "session_id": session,
            "terms": list(query_terms),
            "event_kinds": list(event_filter),
            "outcomes": list(outcome_filter),
            "limit": limit,
            "repository_revision": int(state["revision"]),
            "record_ids": [record["episode_id"] for record in selected],
        }
        return BrainEpisodeQueryResult(
            query_id="brain.episode.query." + sha256(_canonical_json(query_payload).encode("utf-8")).hexdigest()[:32],
            repository_revision=int(state["revision"]),
            state_hash=str(state["state_hash"]),
            records=selected,
            terms=query_terms,
            goal_ref=goal,
            session_id=session,
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": BRAIN_TASK_EPISODE_STATE_SCHEMA,
            "contract": BRAIN_EPISODIC_SELF_MODEL_CONTRACT,
            "path": self.path.as_posix(),
            "max_records": self.max_records,
            "relocatable": True,
            "product_admission_required": True,
            "provider_write_authority": False,
            "raw_conversation_persisted": False,
            "raw_media_persisted": False,
            "chain_of_thought_persisted": False,
            "runtime_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BrainEpisodeQueryResult:
    query_id: str
    repository_revision: int
    state_hash: str
    records: tuple[Mapping[str, Any], ...]
    terms: tuple[str, ...]
    goal_ref: str = ""
    session_id: str = ""
    schema: str = BRAIN_EPISODE_QUERY_SCHEMA
    contract: str = BRAIN_EPISODIC_SELF_MODEL_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "query_id": self.query_id,
            "repository_revision": self.repository_revision,
            "state_hash": self.state_hash,
            "records": [dict(record) for record in self.records],
            "terms": list(self.terms),
            "goal_ref": self.goal_ref,
            "session_id": self.session_id,
            "bounded": True,
            "read_only": True,
        }

    def to_be1_source_facts(self, *, now_ms: int | None = None) -> tuple[Any, ...]:
        """Create normal BE1 RELEVANT_MEMORY facts without giving the store to BE1."""
        from automation_studio.brain_context_projection import create_brain_context_source_fact

        now = int(now_ms if now_ms is not None else time.time() * 1000)
        facts = []
        for index, record in enumerate(self.records):
            facts.append(
                create_brain_context_source_fact(
                    kind="RELEVANT_MEMORY",
                    ref=str(record["episode_id"]),
                    source_schema=BRAIN_TASK_EPISODE_SCHEMA,
                    payload={
                        "event_kind": record["event_kind"],
                        "outcome": record["outcome"],
                        "summary": record["summary"],
                        "subject_ref": record["subject_ref"],
                        "evidence_refs": list(record["evidence_refs"]),
                        "result_refs": list(record["result_refs"]),
                        "capability_refs": list(record["capability_refs"]),
                        "body_state_ref": record["body_state_ref"],
                        "occurred_at_ms": record["occurred_at_ms"],
                    },
                    summary=str(record["summary"]),
                    observed_at_ms=now,
                    freshness="NOT_APPLICABLE",
                    priority=max(45, 70 - index),
                    source_revision=str(self.repository_revision),
                    source_content_hash=str(record["content_hash"]),
                    provenance_refs=tuple(record["evidence_refs"][:16]),
                    relevance_terms=tuple(
                        str(value) for value in (
                            record["goal_ref"], record["event_kind"], record["outcome"], record["subject_ref"],
                            *record["capability_refs"],
                        ) if str(value or "").strip()
                    ),
                )
            )
        return tuple(facts)


@dataclass(frozen=True, slots=True)
class BrainStableSelfModel:
    self_id: str
    self_repository_revision: int
    self_state_hash: str
    durable_self_facts: tuple[Mapping[str, Any], ...]
    body_capability_refs: tuple[str, ...]
    current_provider_id: str
    current_model_id: str
    authority_envelope: Mapping[str, Any]
    architecture_constraints: tuple[str, ...]
    stable_identity_hash: str
    snapshot_hash: str
    generated_at_ms: int
    schema: str = BRAIN_STABLE_SELF_MODEL_SCHEMA
    contract: str = BRAIN_EPISODIC_SELF_MODEL_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "self_id": self.self_id,
            "self_repository_revision": self.self_repository_revision,
            "self_state_hash": self.self_state_hash,
            "durable_self_facts": [_thaw_jsonish(item) for item in self.durable_self_facts],
            "body_capability_refs": list(self.body_capability_refs),
            "current_brain_binding": {
                "provider_id": self.current_provider_id,
                "model_id": self.current_model_id,
                "ephemeral_binding_only": True,
                "stable_identity_authority": False,
            },
            "authority_envelope": dict(self.authority_envelope),
            "architecture_constraints": list(self.architecture_constraints),
            "stable_identity_hash": self.stable_identity_hash,
            "snapshot_hash": self.snapshot_hash,
            "generated_at_ms": self.generated_at_ms,
            "truth_ownership": {
                "durable_self": "SelfKnowledgeStore",
                "capability_definitions": "external_capability_authorities_by_reference_only",
                "provider_binding": "current_runtime_binding_not_durable_self",
            },
            "provider_replacement_preserves_stable_identity": True,
        }

    def to_be1_self_context(self) -> Mapping[str, Any]:
        # The BE1 self-context deliberately carries refs / admitted facts, not a
        # writable SelfKnowledge store and not capability definitions.
        return _deep_freeze(self.to_dict())


def build_stable_self_model(
    self_snapshot: SelfKnowledgeSnapshot,
    *,
    body_capability_refs: Sequence[str] = (),
    current_provider_id: str = "",
    current_model_id: str = "",
    authority_envelope: Mapping[str, Any] | None = None,
    architecture_constraints: Sequence[str] = (),
    now_ms: int | None = None,
) -> BrainStableSelfModel:
    if not isinstance(self_snapshot, SelfKnowledgeSnapshot):
        raise BrainEpisodicSelfModelError("EC4_SELF_SNAPSHOT_REQUIRED")
    if len(self_snapshot.facts) > MAX_SELF_FACTS:
        raise BrainEpisodicSelfModelError("EC4_SELF_FACT_BUDGET_EXCEEDED")
    facts: list[Mapping[str, Any]] = []
    for raw in self_snapshot.facts:
        item = dict(raw)
        facts.append(
            _deep_freeze(
                {
                    "fact_id": _identifier(item.get("fact_id"), code="EC4_SELF_FACT_ID_INVALID"),
                    "revision": int(item.get("revision", 0) or 0),
                    "content_hash": _stable_text(item.get("content_hash"), code="EC4_SELF_FACT_HASH_INVALID", limit=80),
                    "category": _identifier(item.get("category"), code="EC4_SELF_FACT_CATEGORY_INVALID"),
                    "predicate": _identifier(item.get("predicate"), code="EC4_SELF_FACT_PREDICATE_INVALID"),
                    "value": _json_safe(item.get("value"), code="EC4_SELF_FACT_VALUE_INVALID"),
                    "core_identity": bool(item.get("core_identity", False)),
                }
            )
        )
    capabilities = _refs(body_capability_refs, code="EC4_BODY_CAPABILITY_REFS_INVALID", limit=MAX_BODY_CAPABILITY_REFS)
    constraints = _refs(architecture_constraints, code="EC4_ARCHITECTURE_CONSTRAINTS_INVALID", limit=MAX_ARCHITECTURE_CONSTRAINTS)
    provider = _identifier(current_provider_id, code="EC4_PROVIDER_ID_INVALID", allow_empty=True)
    model = _identifier(current_model_id, code="EC4_MODEL_ID_INVALID", allow_empty=True)
    envelope = _json_safe(dict(authority_envelope or {}), code="EC4_AUTHORITY_ENVELOPE_INVALID")
    if not isinstance(envelope, dict):
        raise BrainEpisodicSelfModelError("EC4_AUTHORITY_ENVELOPE_INVALID")
    stable_payload = {
        "self_id": self_snapshot.self_id,
        "durable_self_facts": [_thaw_jsonish(item) for item in facts],
    }
    stable_hash = _sha256_payload(stable_payload)
    timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
    snapshot_payload = {
        **stable_payload,
        "body_capability_refs": list(capabilities),
        "current_provider_id": provider,
        "current_model_id": model,
        "authority_envelope": envelope,
        "architecture_constraints": list(constraints),
        "self_repository_revision": self_snapshot.repository_revision,
        "self_state_hash": self_snapshot.state_hash,
    }
    return BrainStableSelfModel(
        self_id=self_snapshot.self_id,
        self_repository_revision=int(self_snapshot.repository_revision),
        self_state_hash=str(self_snapshot.state_hash),
        durable_self_facts=tuple(facts),
        body_capability_refs=capabilities,
        current_provider_id=provider,
        current_model_id=model,
        authority_envelope=_deep_freeze(envelope),
        architecture_constraints=constraints,
        stable_identity_hash=stable_hash,
        snapshot_hash=_sha256_payload(snapshot_payload),
        generated_at_ms=timestamp,
    )


class BrainMemoryReviewOwner:
    """Explicit local owner for BE4 ``MEMORY_REVIEW_PROPOSAL`` work."""

    def __init__(
        self,
        task_kernel: BrainTaskKernel,
        episode_store: BrainTaskEpisodeStore,
        self_store: SelfKnowledgeStore,
    ) -> None:
        if not isinstance(task_kernel, BrainTaskKernel):
            raise BrainEpisodicSelfModelError("EC4_TASK_KERNEL_REQUIRED")
        if not isinstance(episode_store, BrainTaskEpisodeStore):
            raise BrainEpisodicSelfModelError("EC4_EPISODE_STORE_REQUIRED")
        if not isinstance(self_store, SelfKnowledgeStore):
            raise BrainEpisodicSelfModelError("EC4_SELF_STORE_REQUIRED")
        self._task_kernel = task_kernel
        self._episode_store = episode_store
        self._self_store = self_store

    def _pending_memory_work(self, session_id: str, work_ref: str) -> tuple[Any, BrainTaskWorkItem]:
        session = self._task_kernel.session(session_id)
        try:
            work = session.outstanding_work[work_ref]
        except KeyError as exc:
            raise BrainEpisodicSelfModelError("EC4_MEMORY_WORK_NOT_FOUND") from exc
        if work.status != "PENDING":
            raise BrainEpisodicSelfModelError("EC4_MEMORY_WORK_NOT_PENDING")
        if work.work_kind != MEMORY_WORK_KIND or work.route_owner != MEMORY_ROUTE_OWNER:
            raise BrainEpisodicSelfModelError("EC4_MEMORY_WORK_KIND_OR_OWNER_MISMATCH")
        return session, work

    def materialize_candidate(self, session_id: str, work_ref: str) -> BrainMemoryProposalCandidate:
        session, work = self._pending_memory_work(session_id, work_ref)
        payload = {
            "session_id": session.session_id,
            "goal_ref": session.goal_ref,
            "work_ref": work.work_ref,
            "route_ticket_id": work.route_ticket_id,
            "source_turn_id": work.source_turn_id,
            "candidate_ref": work.candidate_ref,
            "evidence_refs": list(work.evidence_refs),
        }
        return BrainMemoryProposalCandidate(
            candidate_id="brain.memory.review." + sha256(_canonical_json(payload).encode("utf-8")).hexdigest()[:32],
            session_id=session.session_id,
            goal_ref=session.goal_ref,
            work_ref=work.work_ref,
            route_ticket_id=work.route_ticket_id,
            source_turn_id=work.source_turn_id,
            summary=work.summary,
            subject_ref=work.subject_ref,
            candidate_ref=work.candidate_ref,
            evidence_refs=tuple(work.evidence_refs),
            constraint_refs=tuple(work.constraint_refs),
            provider_id=work.provider_id,
            model_id=work.model_id,
            created_at_ms=work.created_at_ms,
        )

    @staticmethod
    def _approved(decision: MemoryAdmissionDecision) -> None:
        if not isinstance(decision, MemoryAdmissionDecision):
            raise BrainEpisodicSelfModelError("EC4_MEMORY_DECISION_REQUIRED")
        if not decision.approved:
            raise BrainEpisodicSelfModelError("EC4_MEMORY_DECISION_NOT_APPROVED")

    def reject(
        self,
        candidate: BrainMemoryProposalCandidate,
        *,
        decision: MemoryAdmissionDecision,
    ) -> BrainTaskWorkItem:
        if not isinstance(candidate, BrainMemoryProposalCandidate):
            raise BrainEpisodicSelfModelError("EC4_MEMORY_CANDIDATE_REQUIRED")
        if not isinstance(decision, MemoryAdmissionDecision) or decision.approved:
            raise BrainEpisodicSelfModelError("EC4_REJECTION_DECISION_INVALID")
        self._pending_memory_work(candidate.session_id, candidate.work_ref)
        return self._task_kernel.resolve_work(
            candidate.session_id,
            candidate.work_ref,
            resolution_ref=f"memory.review.rejected:{decision.decision_ref}",
            now_ms=decision.decided_at_ms,
        )

    def resolve_after_external_admission(
        self,
        candidate: BrainMemoryProposalCandidate,
        *,
        decision: MemoryAdmissionDecision,
        resolution_ref: str,
    ) -> BrainTaskWorkItem:
        """Close this EC4 review work after a separate approved authority committed truth.

        This method owns only the EC4 work lifecycle.  It does not write the external
        authority and therefore does not merge UserMemory/SelfKnowledge/task-episode
        truth ownership.
        """
        if not isinstance(candidate, BrainMemoryProposalCandidate):
            raise BrainEpisodicSelfModelError("EC4_MEMORY_CANDIDATE_REQUIRED")
        self._approved(decision)
        self._pending_memory_work(candidate.session_id, candidate.work_ref)
        admitted_ref = _identifier(
            resolution_ref,
            code="EC4_EXTERNAL_ADMISSION_RESOLUTION_REF_INVALID",
        )
        return self._task_kernel.resolve_work(
            candidate.session_id,
            candidate.work_ref,
            resolution_ref=admitted_ref,
            now_ms=decision.decided_at_ms,
        )

    def admit_task_episode(
        self,
        candidate: BrainMemoryProposalCandidate,
        *,
        decision: MemoryAdmissionDecision,
        episode_id: str,
        event_kind: str,
        outcome: str,
        summary: str,
        result_refs: Sequence[str] = (),
        capability_refs: Sequence[str] = (),
        body_state_ref: str = "",
        source_kind: str = "brain_memory_review",
        expected_repository_revision: int,
    ) -> dict[str, Any]:
        if not isinstance(candidate, BrainMemoryProposalCandidate):
            raise BrainEpisodicSelfModelError("EC4_MEMORY_CANDIDATE_REQUIRED")
        self._approved(decision)
        self._pending_memory_work(candidate.session_id, candidate.work_ref)
        episode = self._episode_store.append(
            episode_id=episode_id,
            session_id=candidate.session_id,
            goal_ref=candidate.goal_ref,
            event_kind=event_kind,
            outcome=outcome,
            summary=summary,
            subject_ref=candidate.subject_ref,
            evidence_refs=candidate.evidence_refs,
            result_refs=result_refs,
            capability_refs=capability_refs,
            body_state_ref=body_state_ref,
            source_kind=source_kind,
            source_ref=candidate.candidate_id,
            admission_decision_ref=decision.decision_ref,
            provider_id=candidate.provider_id,
            model_id=candidate.model_id,
            occurred_at_ms=decision.decided_at_ms,
            expected_repository_revision=expected_repository_revision,
        )
        self._task_kernel.resolve_work(
            candidate.session_id,
            candidate.work_ref,
            resolution_ref=episode["episode_id"],
            now_ms=decision.decided_at_ms,
        )
        return episode

    def admit_self_fact(
        self,
        candidate: BrainMemoryProposalCandidate,
        *,
        decision: MemoryAdmissionDecision,
        fact_id: str,
        category: str,
        predicate: str,
        value: Any,
        expected_repository_revision: int,
        expected_fact_revision: int,
        self_id: str = DEFAULT_SELF_ID,
        core_identity: bool = False,
        privacy_class: str = "internal",
        retention_policy: str = "long_term",
    ) -> dict[str, Any]:
        if not isinstance(candidate, BrainMemoryProposalCandidate):
            raise BrainEpisodicSelfModelError("EC4_MEMORY_CANDIDATE_REQUIRED")
        self._approved(decision)
        self._pending_memory_work(candidate.session_id, candidate.work_ref)
        source_kind = "manual_confirmed" if decision.reviewer_kind in {"USER_APPROVED", "LOCAL_OWNER"} else "product_seed"
        fact = self._self_store.put_fact(
            self_id=self_id,
            fact_id=fact_id,
            category=category,
            predicate=predicate,
            value=value,
            provenance={
                "source_kind": source_kind,
                "source_id": decision.decision_ref,
                "evidence_refs": list(candidate.evidence_refs),
                "note": "EC4 explicit local memory admission; provider proposal was candidate-only.",
            },
            expected_repository_revision=expected_repository_revision,
            expected_fact_revision=expected_fact_revision,
            core_identity=core_identity,
            privacy_class=privacy_class,
            retention_policy=retention_policy,
            now_ms=decision.decided_at_ms,
        )
        self._task_kernel.resolve_work(
            candidate.session_id,
            candidate.work_ref,
            resolution_ref=f"self.knowledge:{fact['fact_id']}:{fact['revision']}",
            now_ms=decision.decided_at_ms,
        )
        return fact


def brain_episodic_self_model_authority_facts() -> dict[str, Any]:
    return {
        "schema": BRAIN_STABLE_SELF_MODEL_SCHEMA,
        "contract": BRAIN_EPISODIC_SELF_MODEL_CONTRACT,
        "episodic_task_history_present": True,
        "searchable_bounded_summary_present": True,
        "explicit_memory_review_owner_present": True,
        "brain_memory_proposal_candidate_only": True,
        "automatic_memory_admission": False,
        "selfknowledge_authority_reused": True,
        "duplicate_self_truth_store_present": False,
        "stable_self_model_present": True,
        "provider_replacement_preserves_stable_identity": True,
        "body_capabilities_are_refs_only": True,
        "raw_conversation_persisted": False,
        "raw_media_persisted": False,
        "chain_of_thought_persisted": False,
        "user_memory_auto_promotion_present": False,
        "strategy_memory_mutation_present": False,
        "learned_capability_mutation_present": False,
        "provider_invocation_present": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "capture_authority": False,
        "shell_authority": False,
        "scene_truth_authority": False,
        "capability_admission_authority": False,
        "trust_authority": False,
        "network_authority": False,
        "second_runtime_present": False,
        "background_scheduler_present": False,
    }


__all__ = [
    "BRAIN_EPISODIC_SELF_MODEL_CONTRACT",
    "BRAIN_TASK_EPISODE_SCHEMA",
    "BRAIN_TASK_EPISODE_STATE_SCHEMA",
    "BRAIN_MEMORY_PROPOSAL_CANDIDATE_SCHEMA",
    "BRAIN_MEMORY_ADMISSION_DECISION_SCHEMA",
    "BRAIN_STABLE_SELF_MODEL_SCHEMA",
    "BRAIN_EPISODE_QUERY_SCHEMA",
    "EPISODE_EVENT_KINDS",
    "EPISODE_OUTCOMES",
    "BrainEpisodicSelfModelError",
    "MemoryAdmissionDecision",
    "BrainMemoryProposalCandidate",
    "BrainTaskEpisodeStore",
    "BrainEpisodeQueryResult",
    "BrainStableSelfModel",
    "BrainMemoryReviewOwner",
    "build_stable_self_model",
    "default_brain_task_episode_path",
    "validate_task_episode",
    "brain_episodic_self_model_authority_facts",
]
