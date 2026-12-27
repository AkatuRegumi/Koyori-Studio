from __future__ import annotations

"""PM1 non-promoting InteractionEpisode evidence boundary.

Episodes record compact, bounded evidence that an interaction occurred. They are not
UserMemory truth and this module intentionally has no import or API that promotes an
episode into UserMemory. Raw conversation text is not required or stored by this v0_1
contract; callers provide correlation/evidence hashes and bounded metadata explicitly.
"""

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any, Mapping

from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    default_identity_memory_root,
    deep_freeze,
    sha256_payload,
    stable_text,
    state_hash,
    validate_identifier,
)


INTERACTION_EPISODE_SCHEMA = "interaction_episode_evidence_v0_1"
INTERACTION_EPISODE_CONTRACT = (
    "compact_immutable_bounded_interaction_evidence_no_raw_conversation_no_auto_user_fact_promotion_v0_1"
)
INTERACTION_EPISODE_STATE_SCHEMA = "interaction_episode_evidence_state_v0_1"
INTERACTION_EPISODE_STATE_CONTRACT = (
    "episode_evidence_separate_atomic_cas_retention_cleanup_no_user_memory_authority_v0_1"
)
INTERACTION_EPISODE_FILENAME = "interaction_episodes_v1.json"
INTERACTION_EPISODE_SOURCE_KINDS = frozenset({
    "request_submission", "clarification", "consultation", "user_interaction", "manual_import"
})
INTERACTION_EPISODE_PRIVACY_CLASSES = frozenset({"personal", "sensitive"})
DEFAULT_EPISODE_RETENTION_MS = 7 * 24 * 60 * 60 * 1000
DEFAULT_EPISODE_MAX_RECORDS = 1000


class InteractionEpisodeError(IdentityMemoryRepositoryError):
    pass


def _semantic_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": INTERACTION_EPISODE_SCHEMA,
        "contract": INTERACTION_EPISODE_CONTRACT,
        "episode_id": stable_text(record.get("episode_id")),
        "user_scope_id": stable_text(record.get("user_scope_id")),
        "source_kind": stable_text(record.get("source_kind")),
        "correlation_refs": list(record.get("correlation_refs", []) or []),
        "evidence_hashes": list(record.get("evidence_hashes", []) or []),
        "privacy_class": stable_text(record.get("privacy_class")),
        "retention_ms": int(record.get("retention_ms", 0) or 0),
    }


def compute_interaction_episode_content_hash(record: Mapping[str, Any]) -> str:
    return sha256_payload(_semantic_payload(record))


def _valid_sha(value: str) -> bool:
    if not value.startswith("sha256:") or len(value) != 71:
        return False
    try:
        int(value[7:], 16)
        return True
    except ValueError:
        return False


def validate_interaction_episode(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise InteractionEpisodeError("INTERACTION_EPISODE_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "contract", "episode_id", "user_scope_id", "source_kind", "content_hash",
        "occurred_at_ms", "expires_at_ms", "retention_ms", "correlation_refs", "evidence_hashes",
        "privacy_class",
    }
    if set(data) - allowed:
        raise InteractionEpisodeError("INTERACTION_EPISODE_ADDITIONAL_FIELD")
    if stable_text(data.get("schema")) != INTERACTION_EPISODE_SCHEMA:
        raise InteractionEpisodeError("INTERACTION_EPISODE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != INTERACTION_EPISODE_CONTRACT:
        raise InteractionEpisodeError("INTERACTION_EPISODE_CONTRACT_UNSUPPORTED")
    validate_identifier(data.get("episode_id"), code="INTERACTION_EPISODE_ID_INVALID")
    validate_identifier(data.get("user_scope_id"), code="INTERACTION_EPISODE_USER_SCOPE_INVALID")
    source = stable_text(data.get("source_kind"))
    if source not in INTERACTION_EPISODE_SOURCE_KINDS:
        raise InteractionEpisodeError("INTERACTION_EPISODE_SOURCE_KIND_UNSUPPORTED")
    occurred = data.get("occurred_at_ms")
    expires = data.get("expires_at_ms")
    retention = data.get("retention_ms")
    for name, value in (("OCCURRED_AT", occurred), ("EXPIRES_AT", expires), ("RETENTION", retention)):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise InteractionEpisodeError(f"INTERACTION_EPISODE_{name}_INVALID")
    if int(expires) != int(occurred) + int(retention):
        raise InteractionEpisodeError("INTERACTION_EPISODE_EXPIRY_MISMATCH")
    refs = data.get("correlation_refs", [])
    hashes = data.get("evidence_hashes", [])
    if not isinstance(refs, list) or not all(stable_text(x) for x in refs):
        raise InteractionEpisodeError("INTERACTION_EPISODE_CORRELATION_REFS_INVALID")
    if not isinstance(hashes, list) or not all(_valid_sha(stable_text(x).lower()) for x in hashes):
        raise InteractionEpisodeError("INTERACTION_EPISODE_EVIDENCE_HASHES_INVALID")
    data["correlation_refs"] = list(dict.fromkeys(stable_text(x) for x in refs))
    data["evidence_hashes"] = list(dict.fromkeys(stable_text(x).lower() for x in hashes))
    if stable_text(data.get("privacy_class")) not in INTERACTION_EPISODE_PRIVACY_CLASSES:
        raise InteractionEpisodeError("INTERACTION_EPISODE_PRIVACY_CLASS_INVALID")
    if stable_text(data.get("content_hash")).lower() != compute_interaction_episode_content_hash(data):
        raise InteractionEpisodeError("INTERACTION_EPISODE_CONTENT_HASH_MISMATCH")
    return deepcopy(data)


def _empty_state() -> dict[str, Any]:
    state = {
        "schema": INTERACTION_EPISODE_STATE_SCHEMA,
        "contract": INTERACTION_EPISODE_STATE_CONTRACT,
        "revision": 0,
        "records": [],
    }
    state["state_hash"] = state_hash(state)
    return state


def validate_interaction_episode_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise InteractionEpisodeError("INTERACTION_EPISODE_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    if set(data) - {"schema", "contract", "revision", "records", "state_hash"}:
        raise InteractionEpisodeError("INTERACTION_EPISODE_STATE_ADDITIONAL_FIELD")
    if stable_text(data.get("schema")) != INTERACTION_EPISODE_STATE_SCHEMA:
        raise InteractionEpisodeError("INTERACTION_EPISODE_STATE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != INTERACTION_EPISODE_STATE_CONTRACT:
        raise InteractionEpisodeError("INTERACTION_EPISODE_STATE_CONTRACT_UNSUPPORTED")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise InteractionEpisodeError("INTERACTION_EPISODE_STATE_REVISION_INVALID")
    if not isinstance(data.get("records"), list):
        raise InteractionEpisodeError("INTERACTION_EPISODE_STATE_RECORDS_INVALID")
    records = [validate_interaction_episode(x) for x in data["records"]]
    ids = [x["episode_id"] for x in records]
    if len(ids) != len(set(ids)):
        raise InteractionEpisodeError("INTERACTION_EPISODE_STATE_DUPLICATE_ID")
    data["records"] = records
    if stable_text(data.get("state_hash")) != state_hash(data):
        raise InteractionEpisodeError("INTERACTION_EPISODE_STATE_HASH_MISMATCH")
    return deepcopy(data)


@dataclass(frozen=True, slots=True)
class InteractionEpisodeSnapshot:
    repository_revision: int
    records: tuple[Mapping[str, Any], ...]
    state_hash: str


class InteractionEpisodeEvidenceStore:
    def __init__(self, root: str | Path | None = None, *, max_records: int = DEFAULT_EPISODE_MAX_RECORDS) -> None:
        self.root = Path(root).expanduser().resolve(strict=False) if root is not None else default_identity_memory_root()
        if isinstance(max_records, bool) or not isinstance(max_records, int) or max_records <= 0:
            raise InteractionEpisodeError("INTERACTION_EPISODE_MAX_RECORDS_INVALID")
        self.max_records = max_records
        self.repository = IdentityMemoryAuthorityRepository(
            root=self.root,
            authority_kind="interaction_episode_evidence",
            filename=INTERACTION_EPISODE_FILENAME,
            state_schema=INTERACTION_EPISODE_STATE_SCHEMA,
            state_contract=INTERACTION_EPISODE_STATE_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=validate_interaction_episode_state,
        )

    def snapshot(self, *, now_ms: int | None = None, include_expired: bool = False) -> InteractionEpisodeSnapshot:
        state = self.repository.load()
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        records = [deepcopy(x) for x in state["records"] if include_expired or int(x["expires_at_ms"]) > now]
        return InteractionEpisodeSnapshot(int(state["revision"]), tuple(deep_freeze(x) for x in records), state["state_hash"])

    def record(
        self,
        *,
        episode_id: str,
        user_scope_id: str,
        source_kind: str,
        correlation_refs: list[str] | tuple[str, ...],
        evidence_hashes: list[str] | tuple[str, ...],
        expected_repository_revision: int,
        privacy_class: str = "personal",
        retention_ms: int = DEFAULT_EPISODE_RETENTION_MS,
        occurred_at_ms: int | None = None,
    ) -> dict[str, Any]:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise InteractionEpisodeError("INTERACTION_EPISODE_REPOSITORY_REVISION_CONFLICT")
        eid = validate_identifier(episode_id, code="INTERACTION_EPISODE_ID_INVALID")
        if any(x["episode_id"] == eid for x in state["records"]):
            raise InteractionEpisodeError("INTERACTION_EPISODE_ID_ALREADY_EXISTS")
        timestamp = int(occurred_at_ms if occurred_at_ms is not None else time.time() * 1000)
        if isinstance(retention_ms, bool) or not isinstance(retention_ms, int) or retention_ms <= 0:
            raise InteractionEpisodeError("INTERACTION_EPISODE_RETENTION_INVALID")
        record = {
            "schema": INTERACTION_EPISODE_SCHEMA,
            "contract": INTERACTION_EPISODE_CONTRACT,
            "episode_id": eid,
            "user_scope_id": validate_identifier(user_scope_id, code="INTERACTION_EPISODE_USER_SCOPE_INVALID"),
            "source_kind": stable_text(source_kind),
            "content_hash": "",
            "occurred_at_ms": timestamp,
            "expires_at_ms": timestamp + int(retention_ms),
            "retention_ms": int(retention_ms),
            "correlation_refs": [validate_identifier(x, code="INTERACTION_EPISODE_CORRELATION_REF_INVALID") for x in correlation_refs],
            "evidence_hashes": [stable_text(x).lower() for x in evidence_hashes],
            "privacy_class": stable_text(privacy_class),
        }
        record["content_hash"] = compute_interaction_episode_content_hash(record)
        validate_interaction_episode(record)
        # Bounded store: prune expired first, then retain the newest N-1 before append.
        current = [deepcopy(x) for x in state["records"] if int(x["expires_at_ms"]) > timestamp]
        current.sort(key=lambda x: (int(x["occurred_at_ms"]), x["episode_id"]))
        if len(current) >= self.max_records:
            current = current[-(self.max_records - 1):] if self.max_records > 1 else []
        new_state = {
            "schema": INTERACTION_EPISODE_STATE_SCHEMA,
            "contract": INTERACTION_EPISODE_STATE_CONTRACT,
            "revision": int(state["revision"]) + 1,
            "records": [*current, record],
        }
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return deepcopy(record)

    def prune_expired(self, *, expected_repository_revision: int, now_ms: int | None = None) -> int:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise InteractionEpisodeError("INTERACTION_EPISODE_REPOSITORY_REVISION_CONFLICT")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        kept = [deepcopy(x) for x in state["records"] if int(x["expires_at_ms"]) > now]
        removed = len(state["records"]) - len(kept)
        if removed == 0:
            return 0
        new_state = {
            "schema": INTERACTION_EPISODE_STATE_SCHEMA,
            "contract": INTERACTION_EPISODE_STATE_CONTRACT,
            "revision": int(state["revision"]) + 1,
            "records": kept,
        }
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return removed


__all__ = [
    "DEFAULT_EPISODE_MAX_RECORDS",
    "DEFAULT_EPISODE_RETENTION_MS",
    "INTERACTION_EPISODE_CONTRACT",
    "INTERACTION_EPISODE_SCHEMA",
    "InteractionEpisodeError",
    "InteractionEpisodeEvidenceStore",
    "InteractionEpisodeSnapshot",
    "compute_interaction_episode_content_hash",
    "validate_interaction_episode",
    "validate_interaction_episode_state",
]
