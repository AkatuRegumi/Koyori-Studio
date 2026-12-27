from __future__ import annotations

"""PM1 durable scoped UserMemory authority.

UserMemory stores only explicitly admitted durable user facts. Conversation turns,
Resident context, run journals, Strategy Memory, model output, and InteractionEpisode
evidence do not automatically promote into this store.

Correction creates a new revision with provenance/supersede lineage. Forget is a
privacy-erasure operation: all stored payload revisions for the fact are removed and
only a content-free receipt remains.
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


USER_MEMORY_FACT_SCHEMA = "user_memory_fact_v0_1"
USER_MEMORY_FACT_CONTRACT = (
    "scoped_explicit_admitted_user_fact_revisioned_correction_revoke_forget_provenance_no_auto_promotion_v0_1"
)
USER_MEMORY_FORGET_RECEIPT_SCHEMA = "user_memory_forget_receipt_v0_1"
USER_MEMORY_STATE_SCHEMA = "user_memory_state_v0_1"
USER_MEMORY_STATE_CONTRACT = (
    "user_authority_separate_atomic_cas_revision_history_privacy_erasure_receipt_v0_1"
)
USER_MEMORY_FILENAME = "user_memory_v1.json"
USER_MEMORY_PROVENANCE_SOURCES = frozenset({"explicit_user", "manual_operator", "imported_user_profile", "migration"})
USER_MEMORY_PRIVACY_CLASSES = frozenset({"personal", "sensitive"})
USER_MEMORY_RETENTION_POLICIES = frozenset({"long_term", "until_forget", "until_revoked"})
USER_MEMORY_STATUSES = frozenset({"active", "revoked"})
USER_MEMORY_FORGET_REASON_CODES = frozenset({"explicit_user_forget", "privacy_erasure", "scope_reset", "migration_cleanup"})
DEFAULT_USER_SCOPE_ID = "local_owner"


class UserMemoryError(IdentityMemoryRepositoryError):
    pass


def _normalize_user_provenance(value: Any) -> dict[str, Any]:
    try:
        return normalize_provenance(
            value, allowed_source_kinds=USER_MEMORY_PROVENANCE_SOURCES, code_prefix="USER_MEMORY"
        )
    except IdentityMemoryRepositoryError as exc:
        raise UserMemoryError(str(exc)) from exc


def _semantic_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": USER_MEMORY_FACT_SCHEMA,
        "contract": USER_MEMORY_FACT_CONTRACT,
        "user_scope_id": stable_text(record.get("user_scope_id")),
        "fact_id": stable_text(record.get("fact_id")),
        "status": stable_text(record.get("status")),
        "category": stable_text(record.get("category")),
        "predicate": stable_text(record.get("predicate")),
        "value": deepcopy(record.get("value")),
        "provenance": {key: deepcopy(value) for key, value in dict(record.get("provenance", {}) or {}).items() if key != "note"},
        "privacy_class": stable_text(record.get("privacy_class")),
        "retention_policy": stable_text(record.get("retention_policy")),
    }


def compute_user_memory_content_hash(record: Mapping[str, Any]) -> str:
    return sha256_payload(_semantic_payload(record))


def validate_user_memory_fact(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise UserMemoryError("USER_MEMORY_FACT_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "contract", "user_scope_id", "fact_id", "revision", "content_hash", "status",
        "category", "predicate", "value", "provenance", "privacy_class", "retention_policy",
        "created_at_ms", "updated_at_ms", "supersedes_revision",
    }
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise UserMemoryError(f"USER_MEMORY_FACT_ADDITIONAL_FIELD:{','.join(extra)}")
    if stable_text(data.get("schema")) != USER_MEMORY_FACT_SCHEMA:
        raise UserMemoryError("USER_MEMORY_FACT_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != USER_MEMORY_FACT_CONTRACT:
        raise UserMemoryError("USER_MEMORY_FACT_CONTRACT_UNSUPPORTED")
    validate_identifier(data.get("user_scope_id"), code="USER_MEMORY_SCOPE_ID_INVALID")
    validate_identifier(data.get("fact_id"), code="USER_MEMORY_FACT_ID_INVALID")
    validate_identifier(data.get("category"), code="USER_MEMORY_CATEGORY_INVALID")
    validate_identifier(data.get("predicate"), code="USER_MEMORY_PREDICATE_INVALID")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision <= 0:
        raise UserMemoryError("USER_MEMORY_FACT_REVISION_INVALID")
    status = stable_text(data.get("status"))
    if status not in USER_MEMORY_STATUSES:
        raise UserMemoryError("USER_MEMORY_FACT_STATUS_INVALID")
    data["value"] = validate_json_value(data.get("value"), code="USER_MEMORY_VALUE_JSON_INVALID")
    if status == "revoked" and data["value"] is not None:
        raise UserMemoryError("USER_MEMORY_REVOKED_VALUE_MUST_BE_EMPTY")
    data["provenance"] = _normalize_user_provenance(data.get("provenance", {}))
    if stable_text(data.get("privacy_class")) not in USER_MEMORY_PRIVACY_CLASSES:
        raise UserMemoryError("USER_MEMORY_PRIVACY_CLASS_INVALID")
    if stable_text(data.get("retention_policy")) not in USER_MEMORY_RETENTION_POLICIES:
        raise UserMemoryError("USER_MEMORY_RETENTION_POLICY_INVALID")
    for key in ("created_at_ms", "updated_at_ms"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise UserMemoryError(f"USER_MEMORY_{key.upper()}_INVALID")
    supersedes = data.get("supersedes_revision")
    if supersedes is not None and (isinstance(supersedes, bool) or not isinstance(supersedes, int) or supersedes <= 0 or supersedes >= revision):
        raise UserMemoryError("USER_MEMORY_SUPERSEDES_REVISION_INVALID")
    expected_hash = compute_user_memory_content_hash(data)
    if stable_text(data.get("content_hash")).lower() != expected_hash:
        raise UserMemoryError("USER_MEMORY_CONTENT_HASH_MISMATCH")
    return deepcopy(data)


def validate_forget_receipt(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise UserMemoryError("USER_MEMORY_FORGET_RECEIPT_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "user_scope_id", "fact_id", "forgot_at_ms", "removed_revision_count", "last_fact_revision",
        "reason_code", "receipt_id",
    }
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise UserMemoryError(f"USER_MEMORY_FORGET_RECEIPT_ADDITIONAL_FIELD:{','.join(extra)}")
    if stable_text(data.get("schema")) != USER_MEMORY_FORGET_RECEIPT_SCHEMA:
        raise UserMemoryError("USER_MEMORY_FORGET_RECEIPT_SCHEMA_UNSUPPORTED")
    validate_identifier(data.get("user_scope_id"), code="USER_MEMORY_SCOPE_ID_INVALID")
    validate_identifier(data.get("fact_id"), code="USER_MEMORY_FACT_ID_INVALID")
    validate_identifier(data.get("receipt_id"), code="USER_MEMORY_FORGET_RECEIPT_ID_INVALID")
    forgot = data.get("forgot_at_ms")
    if isinstance(forgot, bool) or not isinstance(forgot, int) or forgot <= 0:
        raise UserMemoryError("USER_MEMORY_FORGET_RECEIPT_TIME_INVALID")
    count = data.get("removed_revision_count")
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise UserMemoryError("USER_MEMORY_FORGET_RECEIPT_COUNT_INVALID")
    last_revision = data.get("last_fact_revision")
    if isinstance(last_revision, bool) or not isinstance(last_revision, int) or last_revision <= 0:
        raise UserMemoryError("USER_MEMORY_FORGET_RECEIPT_LAST_REVISION_INVALID")
    reason_code = stable_text(data.get("reason_code"))
    if reason_code not in USER_MEMORY_FORGET_REASON_CODES:
        raise UserMemoryError("USER_MEMORY_FORGET_REASON_CODE_INVALID")
    return deepcopy(data)


def _empty_state() -> dict[str, Any]:
    state = {
        "schema": USER_MEMORY_STATE_SCHEMA,
        "contract": USER_MEMORY_STATE_CONTRACT,
        "revision": 0,
        "records": [],
        "forget_receipts": [],
    }
    state["state_hash"] = state_hash(state)
    return state


def validate_user_memory_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise UserMemoryError("USER_MEMORY_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {"schema", "contract", "revision", "records", "forget_receipts", "state_hash"}
    if set(data) - allowed:
        raise UserMemoryError("USER_MEMORY_STATE_ADDITIONAL_FIELD")
    if stable_text(data.get("schema")) != USER_MEMORY_STATE_SCHEMA:
        raise UserMemoryError("USER_MEMORY_STATE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != USER_MEMORY_STATE_CONTRACT:
        raise UserMemoryError("USER_MEMORY_STATE_CONTRACT_UNSUPPORTED")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise UserMemoryError("USER_MEMORY_STATE_REVISION_INVALID")
    if not isinstance(data.get("records"), list) or not isinstance(data.get("forget_receipts"), list):
        raise UserMemoryError("USER_MEMORY_STATE_COLLECTION_INVALID")
    records = [validate_user_memory_fact(item) for item in data["records"]]
    receipts = [validate_forget_receipt(item) for item in data["forget_receipts"]]
    seen: set[tuple[str, str, int]] = set()
    for item in records:
        key = (item["user_scope_id"], item["fact_id"], int(item["revision"]))
        if key in seen:
            raise UserMemoryError("USER_MEMORY_STATE_DUPLICATE_REVISION")
        seen.add(key)
    receipt_ids = [item["receipt_id"] for item in receipts]
    if len(receipt_ids) != len(set(receipt_ids)):
        raise UserMemoryError("USER_MEMORY_STATE_DUPLICATE_FORGET_RECEIPT")
    data["records"] = records
    data["forget_receipts"] = receipts
    if stable_text(data.get("state_hash")) != state_hash(data):
        raise UserMemoryError("USER_MEMORY_STATE_HASH_MISMATCH")
    return deepcopy(data)


@dataclass(frozen=True, slots=True)
class UserMemorySnapshot:
    repository_revision: int
    user_scope_id: str
    facts: tuple[Mapping[str, Any], ...]
    forget_receipts: tuple[Mapping[str, Any], ...]
    state_hash: str


class UserMemoryStore:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root).expanduser().resolve(strict=False) if root is not None else default_identity_memory_root()
        self.repository = IdentityMemoryAuthorityRepository(
            root=self.root,
            authority_kind="user_memory",
            filename=USER_MEMORY_FILENAME,
            state_schema=USER_MEMORY_STATE_SCHEMA,
            state_contract=USER_MEMORY_STATE_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=validate_user_memory_state,
        )

    def snapshot(self, *, user_scope_id: str = DEFAULT_USER_SCOPE_ID) -> UserMemorySnapshot:
        scope = validate_identifier(user_scope_id, code="USER_MEMORY_SCOPE_ID_INVALID")
        state = self.repository.load()
        latest: dict[str, dict[str, Any]] = {}
        for item in state["records"]:
            if item["user_scope_id"] != scope:
                continue
            current = latest.get(item["fact_id"])
            if current is None or int(item["revision"]) > int(current["revision"]):
                latest[item["fact_id"]] = deepcopy(item)
        active = tuple(deep_freeze(latest[key]) for key in sorted(latest) if latest[key]["status"] == "active")
        receipts = tuple(deep_freeze(x) for x in state["forget_receipts"] if x["user_scope_id"] == scope)
        return UserMemorySnapshot(int(state["revision"]), scope, active, receipts, state["state_hash"])

    def history(self, *, user_scope_id: str, fact_id: str) -> tuple[dict[str, Any], ...]:
        scope = validate_identifier(user_scope_id, code="USER_MEMORY_SCOPE_ID_INVALID")
        fid = validate_identifier(fact_id, code="USER_MEMORY_FACT_ID_INVALID")
        state = self.repository.load()
        return tuple(deepcopy(x) for x in sorted(
            (x for x in state["records"] if x["user_scope_id"] == scope and x["fact_id"] == fid),
            key=lambda x: int(x["revision"]),
        ))

    def _put(
        self,
        *,
        user_scope_id: str,
        fact_id: str,
        category: str,
        predicate: str,
        value: Any,
        provenance: Mapping[str, Any],
        expected_repository_revision: int,
        expected_fact_revision: int,
        privacy_class: str,
        retention_policy: str,
        now_ms: int | None,
    ) -> dict[str, Any]:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise UserMemoryError("USER_MEMORY_REPOSITORY_REVISION_CONFLICT")
        scope = validate_identifier(user_scope_id, code="USER_MEMORY_SCOPE_ID_INVALID")
        fid = validate_identifier(fact_id, code="USER_MEMORY_FACT_ID_INVALID")
        prior = sorted((x for x in state["records"] if x["user_scope_id"] == scope and x["fact_id"] == fid), key=lambda x: int(x["revision"]))
        prior_receipts = [x for x in state["forget_receipts"] if x["user_scope_id"] == scope and x["fact_id"] == fid]
        observed = max(
            [int(x["revision"]) for x in prior] + [int(x["last_fact_revision"]) for x in prior_receipts] + [0]
        )
        if observed != int(expected_fact_revision):
            raise UserMemoryError("USER_MEMORY_RECORD_REVISION_CONFLICT")
        timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
        record = {
            "schema": USER_MEMORY_FACT_SCHEMA,
            "contract": USER_MEMORY_FACT_CONTRACT,
            "user_scope_id": scope,
            "fact_id": fid,
            "revision": observed + 1,
            "content_hash": "",
            "status": "active",
            "category": validate_identifier(category, code="USER_MEMORY_CATEGORY_INVALID"),
            "predicate": validate_identifier(predicate, code="USER_MEMORY_PREDICATE_INVALID"),
            "value": validate_json_value(value, code="USER_MEMORY_VALUE_JSON_INVALID"),
            "provenance": _normalize_user_provenance(provenance),
            "privacy_class": stable_text(privacy_class),
            "retention_policy": stable_text(retention_policy),
            "created_at_ms": int(prior[0]["created_at_ms"]) if prior else timestamp,
            "updated_at_ms": timestamp,
            "supersedes_revision": observed or None,
        }
        record["content_hash"] = compute_user_memory_content_hash(record)
        validate_user_memory_fact(record)
        new_state = {
            "schema": USER_MEMORY_STATE_SCHEMA,
            "contract": USER_MEMORY_STATE_CONTRACT,
            "revision": int(state["revision"]) + 1,
            "records": [*deepcopy(state["records"]), record],
            "forget_receipts": deepcopy(state["forget_receipts"]),
        }
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return deepcopy(record)

    def admit_fact(
        self,
        *,
        user_scope_id: str,
        fact_id: str,
        category: str,
        predicate: str,
        value: Any,
        provenance: Mapping[str, Any],
        expected_repository_revision: int,
        expected_fact_revision: int = 0,
        privacy_class: str = "personal",
        retention_policy: str = "until_forget",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        if self.history(user_scope_id=user_scope_id, fact_id=fact_id):
            raise UserMemoryError("USER_MEMORY_FACT_ALREADY_EXISTS_USE_CORRECTION")
        return self._put(
            user_scope_id=user_scope_id, fact_id=fact_id, category=category, predicate=predicate, value=value,
            provenance=provenance, expected_repository_revision=expected_repository_revision,
            expected_fact_revision=expected_fact_revision, privacy_class=privacy_class, retention_policy=retention_policy, now_ms=now_ms,
        )

    def correct_fact(
        self,
        *,
        user_scope_id: str,
        fact_id: str,
        category: str,
        predicate: str,
        value: Any,
        provenance: Mapping[str, Any],
        expected_repository_revision: int,
        expected_fact_revision: int,
        privacy_class: str = "personal",
        retention_policy: str = "until_forget",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        if not self.history(user_scope_id=user_scope_id, fact_id=fact_id):
            raise UserMemoryError("USER_MEMORY_FACT_NOT_FOUND")
        return self._put(
            user_scope_id=user_scope_id, fact_id=fact_id, category=category, predicate=predicate, value=value,
            provenance=provenance, expected_repository_revision=expected_repository_revision,
            expected_fact_revision=expected_fact_revision, privacy_class=privacy_class,
            retention_policy=retention_policy, now_ms=now_ms,
        )

    def revoke_fact(
        self,
        *,
        user_scope_id: str,
        fact_id: str,
        provenance: Mapping[str, Any],
        expected_repository_revision: int,
        expected_fact_revision: int,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise UserMemoryError("USER_MEMORY_REPOSITORY_REVISION_CONFLICT")
        scope = validate_identifier(user_scope_id, code="USER_MEMORY_SCOPE_ID_INVALID")
        fid = validate_identifier(fact_id, code="USER_MEMORY_FACT_ID_INVALID")
        prior = sorted((x for x in state["records"] if x["user_scope_id"] == scope and x["fact_id"] == fid), key=lambda x: int(x["revision"]))
        if not prior:
            raise UserMemoryError("USER_MEMORY_FACT_NOT_FOUND")
        latest = prior[-1]
        observed = int(latest["revision"])
        if observed != int(expected_fact_revision):
            raise UserMemoryError("USER_MEMORY_RECORD_REVISION_CONFLICT")
        timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
        record = {
            **deepcopy(latest),
            "revision": observed + 1,
            "content_hash": "",
            "status": "revoked",
            "value": None,
            "provenance": _normalize_user_provenance(provenance),
            "updated_at_ms": timestamp,
            "supersedes_revision": observed,
        }
        record["content_hash"] = compute_user_memory_content_hash(record)
        validate_user_memory_fact(record)
        new_state = {
            "schema": USER_MEMORY_STATE_SCHEMA,
            "contract": USER_MEMORY_STATE_CONTRACT,
            "revision": int(state["revision"]) + 1,
            "records": [*deepcopy(state["records"]), record],
            "forget_receipts": deepcopy(state["forget_receipts"]),
        }
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return deepcopy(record)

    def forget_fact(
        self,
        *,
        user_scope_id: str,
        fact_id: str,
        expected_repository_revision: int,
        reason_code: str = "explicit_user_forget",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise UserMemoryError("USER_MEMORY_REPOSITORY_REVISION_CONFLICT")
        scope = validate_identifier(user_scope_id, code="USER_MEMORY_SCOPE_ID_INVALID")
        fid = validate_identifier(fact_id, code="USER_MEMORY_FACT_ID_INVALID")
        matched = [x for x in state["records"] if x["user_scope_id"] == scope and x["fact_id"] == fid]
        if not matched:
            raise UserMemoryError("USER_MEMORY_FACT_NOT_FOUND")
        timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
        receipt = {
            "schema": USER_MEMORY_FORGET_RECEIPT_SCHEMA,
            "user_scope_id": scope,
            "fact_id": fid,
            "forgot_at_ms": timestamp,
            "removed_revision_count": len(matched),
            "last_fact_revision": max(int(x["revision"]) for x in matched),
            "reason_code": stable_text(reason_code),
            "receipt_id": f"forget:{scope}:{fid}:{timestamp}",
        }
        validate_forget_receipt(receipt)
        remaining = [deepcopy(x) for x in state["records"] if not (x["user_scope_id"] == scope and x["fact_id"] == fid)]
        new_state = {
            "schema": USER_MEMORY_STATE_SCHEMA,
            "contract": USER_MEMORY_STATE_CONTRACT,
            "revision": int(state["revision"]) + 1,
            "records": remaining,
            "forget_receipts": [*deepcopy(state["forget_receipts"]), receipt],
        }
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return deepcopy(receipt)


__all__ = [
    "DEFAULT_USER_SCOPE_ID",
    "USER_MEMORY_FACT_CONTRACT",
    "USER_MEMORY_FACT_SCHEMA",
    "USER_MEMORY_FORGET_RECEIPT_SCHEMA",
    "UserMemoryError",
    "UserMemorySnapshot",
    "UserMemoryStore",
    "compute_user_memory_content_hash",
    "validate_forget_receipt",
    "validate_user_memory_fact",
    "validate_user_memory_state",
]
