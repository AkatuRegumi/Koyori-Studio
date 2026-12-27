from __future__ import annotations

"""PM1 durable SelfKnowledge authority for stable Koyori self facts.

SelfKnowledge is not runtime state, project identity, release identity, Strategy Memory,
or a duplicate learned-capability store.  Facts are explicitly admitted, revisioned,
provenance-bearing, and can be superseded or revoked without silently rewriting history.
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
    normalize_provenance,
    sha256_payload,
    stable_text,
    state_hash,
    validate_identifier,
    validate_json_value,
)


SELF_KNOWLEDGE_SCHEMA = "self_knowledge_record_v0_1"
SELF_KNOWLEDGE_CONTRACT = (
    "stable_self_fact_revisioned_provenance_explicit_admission_no_runtime_or_capability_duplication_v0_1"
)
SELF_KNOWLEDGE_STATE_SCHEMA = "self_knowledge_state_v0_1"
SELF_KNOWLEDGE_STATE_CONTRACT = (
    "self_authority_separate_atomic_cas_supersede_revoke_history_v0_1"
)
SELF_KNOWLEDGE_FILENAME = "self_knowledge_v1.json"
SELF_KNOWLEDGE_PROVENANCE_SOURCES = frozenset({"product_seed", "manual_confirmed", "migration"})
SELF_KNOWLEDGE_PRIVACY_CLASSES = frozenset({"internal", "personal"})
SELF_KNOWLEDGE_RETENTION_POLICIES = frozenset({"long_term", "until_revoked"})
SELF_KNOWLEDGE_STATUSES = frozenset({"active", "revoked"})
DEFAULT_SELF_ID = "koyori.local"


class SelfKnowledgeError(IdentityMemoryRepositoryError):
    pass


def _semantic_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": SELF_KNOWLEDGE_SCHEMA,
        "contract": SELF_KNOWLEDGE_CONTRACT,
        "self_id": stable_text(record.get("self_id")),
        "fact_id": stable_text(record.get("fact_id")),
        "status": stable_text(record.get("status")),
        "category": stable_text(record.get("category")),
        "predicate": stable_text(record.get("predicate")),
        "value": deepcopy(record.get("value")),
        "core_identity": bool(record.get("core_identity", False)),
        "provenance": {key: deepcopy(value) for key, value in dict(record.get("provenance", {}) or {}).items() if key != "note"},
        "privacy_class": stable_text(record.get("privacy_class")),
        "retention_policy": stable_text(record.get("retention_policy")),
    }


def compute_self_knowledge_content_hash(record: Mapping[str, Any]) -> str:
    return sha256_payload(_semantic_payload(record))


def validate_self_knowledge_record(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SelfKnowledgeError("SELF_KNOWLEDGE_RECORD_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "contract", "self_id", "fact_id", "revision", "content_hash", "status", "category",
        "predicate", "value", "core_identity", "provenance", "privacy_class", "retention_policy",
        "created_at_ms", "updated_at_ms", "supersedes_revision",
    }
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise SelfKnowledgeError(f"SELF_KNOWLEDGE_RECORD_ADDITIONAL_FIELD:{','.join(extra)}")
    if stable_text(data.get("schema")) != SELF_KNOWLEDGE_SCHEMA:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != SELF_KNOWLEDGE_CONTRACT:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_CONTRACT_UNSUPPORTED")
    validate_identifier(data.get("self_id"), code="SELF_KNOWLEDGE_SELF_ID_INVALID")
    validate_identifier(data.get("fact_id"), code="SELF_KNOWLEDGE_FACT_ID_INVALID")
    validate_identifier(data.get("category"), code="SELF_KNOWLEDGE_CATEGORY_INVALID")
    validate_identifier(data.get("predicate"), code="SELF_KNOWLEDGE_PREDICATE_INVALID")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision <= 0:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_REVISION_INVALID")
    status = stable_text(data.get("status"))
    if status not in SELF_KNOWLEDGE_STATUSES:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_STATUS_INVALID")
    data["value"] = validate_json_value(data.get("value"), code="SELF_KNOWLEDGE_VALUE_JSON_INVALID")
    if status == "revoked" and data["value"] is not None:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_REVOKED_VALUE_MUST_BE_EMPTY")
    if not isinstance(data.get("core_identity"), bool):
        raise SelfKnowledgeError("SELF_KNOWLEDGE_CORE_IDENTITY_INVALID")
    data["provenance"] = normalize_provenance(
        data.get("provenance", {}), allowed_source_kinds=SELF_KNOWLEDGE_PROVENANCE_SOURCES, code_prefix="SELF_KNOWLEDGE"
    )
    if stable_text(data.get("privacy_class")) not in SELF_KNOWLEDGE_PRIVACY_CLASSES:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_PRIVACY_CLASS_INVALID")
    if stable_text(data.get("retention_policy")) not in SELF_KNOWLEDGE_RETENTION_POLICIES:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_RETENTION_POLICY_INVALID")
    for key in ("created_at_ms", "updated_at_ms"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise SelfKnowledgeError(f"SELF_KNOWLEDGE_{key.upper()}_INVALID")
    supersedes = data.get("supersedes_revision")
    if supersedes is not None and (isinstance(supersedes, bool) or not isinstance(supersedes, int) or supersedes <= 0 or supersedes >= revision):
        raise SelfKnowledgeError("SELF_KNOWLEDGE_SUPERSEDES_REVISION_INVALID")
    expected_hash = compute_self_knowledge_content_hash(data)
    if stable_text(data.get("content_hash")).lower() != expected_hash:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_CONTENT_HASH_MISMATCH")
    return deepcopy(data)


def _empty_state() -> dict[str, Any]:
    state = {
        "schema": SELF_KNOWLEDGE_STATE_SCHEMA,
        "contract": SELF_KNOWLEDGE_STATE_CONTRACT,
        "revision": 0,
        "records": [],
    }
    state["state_hash"] = state_hash(state)
    return state


def validate_self_knowledge_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SelfKnowledgeError("SELF_KNOWLEDGE_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    if set(data) - {"schema", "contract", "revision", "records", "state_hash"}:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_STATE_ADDITIONAL_FIELD")
    if stable_text(data.get("schema")) != SELF_KNOWLEDGE_STATE_SCHEMA:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_STATE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != SELF_KNOWLEDGE_STATE_CONTRACT:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_STATE_CONTRACT_UNSUPPORTED")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise SelfKnowledgeError("SELF_KNOWLEDGE_STATE_REVISION_INVALID")
    records = data.get("records")
    if not isinstance(records, list):
        raise SelfKnowledgeError("SELF_KNOWLEDGE_STATE_RECORDS_INVALID")
    normalized = [validate_self_knowledge_record(item) for item in records]
    seen: set[tuple[str, str, int]] = set()
    for item in normalized:
        key = (item["self_id"], item["fact_id"], int(item["revision"]))
        if key in seen:
            raise SelfKnowledgeError("SELF_KNOWLEDGE_STATE_DUPLICATE_REVISION")
        seen.add(key)
    data["records"] = normalized
    if stable_text(data.get("state_hash")) != state_hash(data):
        raise SelfKnowledgeError("SELF_KNOWLEDGE_STATE_HASH_MISMATCH")
    return deepcopy(data)


@dataclass(frozen=True, slots=True)
class SelfKnowledgeSnapshot:
    repository_revision: int
    self_id: str
    facts: tuple[Mapping[str, Any], ...]
    state_hash: str


class SelfKnowledgeStore:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root).expanduser().resolve(strict=False) if root is not None else default_identity_memory_root()
        self.repository = IdentityMemoryAuthorityRepository(
            root=self.root,
            authority_kind="self_knowledge",
            filename=SELF_KNOWLEDGE_FILENAME,
            state_schema=SELF_KNOWLEDGE_STATE_SCHEMA,
            state_contract=SELF_KNOWLEDGE_STATE_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=validate_self_knowledge_state,
        )

    def snapshot(self, *, self_id: str = DEFAULT_SELF_ID) -> SelfKnowledgeSnapshot:
        sid = validate_identifier(self_id, code="SELF_KNOWLEDGE_SELF_ID_INVALID")
        state = self.repository.load()
        latest: dict[str, dict[str, Any]] = {}
        for item in state["records"]:
            if item["self_id"] != sid:
                continue
            current = latest.get(item["fact_id"])
            if current is None or int(item["revision"]) > int(current["revision"]):
                latest[item["fact_id"]] = deepcopy(item)
        active = tuple(deep_freeze(latest[key]) for key in sorted(latest) if latest[key]["status"] == "active")
        return SelfKnowledgeSnapshot(int(state["revision"]), sid, active, state["state_hash"])

    def history(self, *, self_id: str, fact_id: str) -> tuple[dict[str, Any], ...]:
        sid = validate_identifier(self_id, code="SELF_KNOWLEDGE_SELF_ID_INVALID")
        fid = validate_identifier(fact_id, code="SELF_KNOWLEDGE_FACT_ID_INVALID")
        state = self.repository.load()
        return tuple(deepcopy(x) for x in sorted(
            (x for x in state["records"] if x["self_id"] == sid and x["fact_id"] == fid), key=lambda x: int(x["revision"])
        ))

    def put_fact(
        self,
        *,
        self_id: str,
        fact_id: str,
        category: str,
        predicate: str,
        value: Any,
        provenance: Mapping[str, Any],
        expected_repository_revision: int,
        expected_fact_revision: int,
        core_identity: bool = False,
        privacy_class: str = "internal",
        retention_policy: str = "long_term",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise SelfKnowledgeError("SELF_KNOWLEDGE_REPOSITORY_REVISION_CONFLICT")
        sid = validate_identifier(self_id, code="SELF_KNOWLEDGE_SELF_ID_INVALID")
        fid = validate_identifier(fact_id, code="SELF_KNOWLEDGE_FACT_ID_INVALID")
        prior = sorted((x for x in state["records"] if x["self_id"] == sid and x["fact_id"] == fid), key=lambda x: int(x["revision"]))
        observed = int(prior[-1]["revision"]) if prior else 0
        if observed != int(expected_fact_revision):
            raise SelfKnowledgeError("SELF_KNOWLEDGE_RECORD_REVISION_CONFLICT")
        if prior and bool(prior[-1].get("core_identity")) and not core_identity:
            raise SelfKnowledgeError("SELF_KNOWLEDGE_CORE_IDENTITY_DOWNGRADE_FORBIDDEN")
        timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
        record = {
            "schema": SELF_KNOWLEDGE_SCHEMA,
            "contract": SELF_KNOWLEDGE_CONTRACT,
            "self_id": sid,
            "fact_id": fid,
            "revision": observed + 1,
            "content_hash": "",
            "status": "active",
            "category": validate_identifier(category, code="SELF_KNOWLEDGE_CATEGORY_INVALID"),
            "predicate": validate_identifier(predicate, code="SELF_KNOWLEDGE_PREDICATE_INVALID"),
            "value": validate_json_value(value, code="SELF_KNOWLEDGE_VALUE_JSON_INVALID"),
            "core_identity": bool(core_identity),
            "provenance": normalize_provenance(provenance, allowed_source_kinds=SELF_KNOWLEDGE_PROVENANCE_SOURCES, code_prefix="SELF_KNOWLEDGE"),
            "privacy_class": stable_text(privacy_class),
            "retention_policy": stable_text(retention_policy),
            "created_at_ms": int(prior[0]["created_at_ms"]) if prior else timestamp,
            "updated_at_ms": timestamp,
            "supersedes_revision": observed or None,
        }
        record["content_hash"] = compute_self_knowledge_content_hash(record)
        validate_self_knowledge_record(record)
        new_state = {"schema": SELF_KNOWLEDGE_STATE_SCHEMA, "contract": SELF_KNOWLEDGE_STATE_CONTRACT, "revision": int(state["revision"]) + 1, "records": [*deepcopy(state["records"]), record]}
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return deepcopy(record)

    def revoke_fact(
        self,
        *,
        self_id: str,
        fact_id: str,
        provenance: Mapping[str, Any],
        expected_repository_revision: int,
        expected_fact_revision: int,
        allow_core_identity_revoke: bool = False,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise SelfKnowledgeError("SELF_KNOWLEDGE_REPOSITORY_REVISION_CONFLICT")
        sid = validate_identifier(self_id, code="SELF_KNOWLEDGE_SELF_ID_INVALID")
        fid = validate_identifier(fact_id, code="SELF_KNOWLEDGE_FACT_ID_INVALID")
        prior = sorted((x for x in state["records"] if x["self_id"] == sid and x["fact_id"] == fid), key=lambda x: int(x["revision"]))
        if not prior:
            raise SelfKnowledgeError("SELF_KNOWLEDGE_FACT_NOT_FOUND")
        latest = prior[-1]
        observed = int(latest["revision"])
        if observed != int(expected_fact_revision):
            raise SelfKnowledgeError("SELF_KNOWLEDGE_RECORD_REVISION_CONFLICT")
        if bool(latest.get("core_identity")) and not allow_core_identity_revoke:
            raise SelfKnowledgeError("SELF_KNOWLEDGE_CORE_IDENTITY_REVOKE_REQUIRES_EXPLICIT_OVERRIDE")
        timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
        record = {
            **deepcopy(latest),
            "revision": observed + 1,
            "content_hash": "",
            "status": "revoked",
            "value": None,
            "provenance": normalize_provenance(provenance, allowed_source_kinds=SELF_KNOWLEDGE_PROVENANCE_SOURCES, code_prefix="SELF_KNOWLEDGE"),
            "updated_at_ms": timestamp,
            "supersedes_revision": observed,
        }
        record["content_hash"] = compute_self_knowledge_content_hash(record)
        validate_self_knowledge_record(record)
        new_state = {"schema": SELF_KNOWLEDGE_STATE_SCHEMA, "contract": SELF_KNOWLEDGE_STATE_CONTRACT, "revision": int(state["revision"]) + 1, "records": [*deepcopy(state["records"]), record]}
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return deepcopy(record)


__all__ = [
    "DEFAULT_SELF_ID",
    "SELF_KNOWLEDGE_CONTRACT",
    "SELF_KNOWLEDGE_SCHEMA",
    "SelfKnowledgeError",
    "SelfKnowledgeSnapshot",
    "SelfKnowledgeStore",
    "compute_self_knowledge_content_hash",
    "validate_self_knowledge_record",
    "validate_self_knowledge_state",
]
