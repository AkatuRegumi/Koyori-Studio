from __future__ import annotations

"""PM1 explicit PersonaProfile authority.

Persona is curated, slow-changing product/user-approved identity configuration. It is
not derived from Qt preferences, provider/model settings, Strategy Memory, runtime
history, conversation turns, or learned capabilities.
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
    deep_thaw,
    normalize_provenance,
    sha256_payload,
    stable_text,
    state_hash,
    validate_identifier,
    validate_json_value,
)


PERSONA_PROFILE_SCHEMA = "persona_profile_v0_1"
PERSONA_PROFILE_CONTRACT = (
    "explicit_curated_stable_persona_revisioned_provenance_no_implicit_inference_no_runtime_v0_1"
)
PERSONA_PROFILE_STATE_SCHEMA = "persona_profile_state_v0_1"
PERSONA_PROFILE_STATE_CONTRACT = (
    "persona_authority_separate_atomic_cas_history_reset_default_v0_1"
)
PERSONA_PROFILE_FILENAME = "persona_profiles_v1.json"
PERSONA_PRIVACY_CLASSES = frozenset({"internal", "personal"})
PERSONA_RETENTION_POLICIES = frozenset({"long_term", "until_reset"})
PERSONA_PROVENANCE_SOURCES = frozenset({"builtin", "manual_admin", "user_approved", "migration"})
PERSONA_STATUSES = frozenset({"active", "reset_to_default"})
DEFAULT_PERSONA_ID = "koyori.default"


class PersonaProfileError(IdentityMemoryRepositoryError):
    pass


def _semantic_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": PERSONA_PROFILE_SCHEMA,
        "contract": PERSONA_PROFILE_CONTRACT,
        "persona_id": stable_text(record.get("persona_id")),
        "status": stable_text(record.get("status")),
        "display_name": stable_text(record.get("display_name")),
        "summary": stable_text(record.get("summary")),
        "traits": list(record.get("traits", []) or []),
        "interaction_style": deepcopy(dict(record.get("interaction_style", {}) or {})),
        "values": list(record.get("values", []) or []),
        "provenance": {key: deepcopy(value) for key, value in dict(record.get("provenance", {}) or {}).items() if key != "note"},
        "privacy_class": stable_text(record.get("privacy_class")),
        "retention_policy": stable_text(record.get("retention_policy")),
    }


def compute_persona_content_hash(record: Mapping[str, Any]) -> str:
    """Semantic hash excludes timestamps/repository and record revision metadata."""
    return sha256_payload(_semantic_payload(record))


def validate_persona_profile(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise PersonaProfileError("PERSONA_PROFILE_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "contract", "persona_id", "revision", "content_hash", "status",
        "display_name", "summary", "traits", "interaction_style", "values", "provenance",
        "privacy_class", "retention_policy", "created_at_ms", "updated_at_ms", "supersedes_revision",
    }
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise PersonaProfileError(f"PERSONA_PROFILE_ADDITIONAL_FIELD:{','.join(extra)}")
    if stable_text(data.get("schema")) != PERSONA_PROFILE_SCHEMA:
        raise PersonaProfileError("PERSONA_PROFILE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != PERSONA_PROFILE_CONTRACT:
        raise PersonaProfileError("PERSONA_PROFILE_CONTRACT_UNSUPPORTED")
    validate_identifier(data.get("persona_id"), code="PERSONA_PROFILE_ID_INVALID")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision <= 0:
        raise PersonaProfileError("PERSONA_PROFILE_REVISION_INVALID")
    status = stable_text(data.get("status"))
    if status not in PERSONA_STATUSES:
        raise PersonaProfileError("PERSONA_PROFILE_STATUS_INVALID")
    traits = data.get("traits", [])
    values = data.get("values", [])
    if not isinstance(traits, list) or not all(stable_text(x) for x in traits):
        raise PersonaProfileError("PERSONA_PROFILE_TRAITS_INVALID")
    if not isinstance(values, list) or not all(stable_text(x) for x in values):
        raise PersonaProfileError("PERSONA_PROFILE_VALUES_INVALID")
    if not isinstance(data.get("interaction_style", {}), Mapping):
        raise PersonaProfileError("PERSONA_PROFILE_INTERACTION_STYLE_INVALID")
    validate_json_value(dict(data.get("interaction_style", {}) or {}), code="PERSONA_PROFILE_INTERACTION_STYLE_JSON_INVALID")
    provenance = normalize_provenance(
        data.get("provenance", {}), allowed_source_kinds=PERSONA_PROVENANCE_SOURCES, code_prefix="PERSONA_PROFILE"
    )
    data["provenance"] = provenance
    privacy = stable_text(data.get("privacy_class"))
    retention = stable_text(data.get("retention_policy"))
    if privacy not in PERSONA_PRIVACY_CLASSES:
        raise PersonaProfileError("PERSONA_PROFILE_PRIVACY_CLASS_INVALID")
    if retention not in PERSONA_RETENTION_POLICIES:
        raise PersonaProfileError("PERSONA_PROFILE_RETENTION_POLICY_INVALID")
    for key in ("created_at_ms", "updated_at_ms"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise PersonaProfileError(f"PERSONA_PROFILE_{key.upper()}_INVALID")
    supersedes = data.get("supersedes_revision")
    if supersedes is not None and (isinstance(supersedes, bool) or not isinstance(supersedes, int) or supersedes <= 0 or supersedes >= revision):
        raise PersonaProfileError("PERSONA_PROFILE_SUPERSEDES_REVISION_INVALID")
    if status == "reset_to_default" and any(
        [stable_text(data.get("display_name")), stable_text(data.get("summary")), traits, dict(data.get("interaction_style", {}) or {}), values]
    ):
        raise PersonaProfileError("PERSONA_PROFILE_RESET_MUST_NOT_CARRY_CUSTOM_PAYLOAD")
    expected_hash = compute_persona_content_hash(data)
    if stable_text(data.get("content_hash")).lower() != expected_hash:
        raise PersonaProfileError("PERSONA_PROFILE_CONTENT_HASH_MISMATCH")
    return deepcopy(data)


def _empty_state() -> dict[str, Any]:
    state = {
        "schema": PERSONA_PROFILE_STATE_SCHEMA,
        "contract": PERSONA_PROFILE_STATE_CONTRACT,
        "revision": 0,
        "records": [],
    }
    state["state_hash"] = state_hash(state)
    return state


def validate_persona_profile_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise PersonaProfileError("PERSONA_PROFILE_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {"schema", "contract", "revision", "records", "state_hash"}
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise PersonaProfileError(f"PERSONA_PROFILE_STATE_ADDITIONAL_FIELD:{','.join(extra)}")
    if stable_text(data.get("schema")) != PERSONA_PROFILE_STATE_SCHEMA:
        raise PersonaProfileError("PERSONA_PROFILE_STATE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != PERSONA_PROFILE_STATE_CONTRACT:
        raise PersonaProfileError("PERSONA_PROFILE_STATE_CONTRACT_UNSUPPORTED")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise PersonaProfileError("PERSONA_PROFILE_STATE_REVISION_INVALID")
    records = data.get("records")
    if not isinstance(records, list):
        raise PersonaProfileError("PERSONA_PROFILE_STATE_RECORDS_INVALID")
    normalized = [validate_persona_profile(item) for item in records]
    seen: set[tuple[str, int]] = set()
    for item in normalized:
        key = (item["persona_id"], int(item["revision"]))
        if key in seen:
            raise PersonaProfileError("PERSONA_PROFILE_STATE_DUPLICATE_REVISION")
        seen.add(key)
    data["records"] = normalized
    if stable_text(data.get("state_hash")) != state_hash(data):
        raise PersonaProfileError("PERSONA_PROFILE_STATE_HASH_MISMATCH")
    return deepcopy(data)


@dataclass(frozen=True, slots=True)
class PersonaProfileSnapshot:
    repository_revision: int
    profiles: tuple[Mapping[str, Any], ...]
    state_hash: str


class PersonaProfileStore:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root).expanduser().resolve(strict=False) if root is not None else default_identity_memory_root()
        self.repository = IdentityMemoryAuthorityRepository(
            root=self.root,
            authority_kind="persona",
            filename=PERSONA_PROFILE_FILENAME,
            state_schema=PERSONA_PROFILE_STATE_SCHEMA,
            state_contract=PERSONA_PROFILE_STATE_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=validate_persona_profile_state,
        )

    def snapshot(self) -> PersonaProfileSnapshot:
        state = self.repository.load()
        latest: dict[str, dict[str, Any]] = {}
        for item in state["records"]:
            current = latest.get(item["persona_id"])
            if current is None or int(item["revision"]) > int(current["revision"]):
                latest[item["persona_id"]] = deepcopy(item)
        return PersonaProfileSnapshot(
            repository_revision=int(state["revision"]),
            profiles=tuple(deep_freeze(latest[key]) for key in sorted(latest)),
            state_hash=state["state_hash"],
        )

    def get(self, persona_id: str) -> dict[str, Any] | None:
        pid = validate_identifier(persona_id, code="PERSONA_PROFILE_ID_INVALID")
        matches = [item for item in self.snapshot().profiles if item["persona_id"] == pid]
        return deep_thaw(matches[0]) if matches else None

    def put_profile(
        self,
        *,
        persona_id: str,
        display_name: str,
        summary: str,
        traits: list[str] | tuple[str, ...],
        interaction_style: Mapping[str, Any],
        values: list[str] | tuple[str, ...],
        provenance: Mapping[str, Any],
        expected_repository_revision: int,
        expected_profile_revision: int,
        privacy_class: str = "internal",
        retention_policy: str = "long_term",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise PersonaProfileError("PERSONA_PROFILE_REPOSITORY_REVISION_CONFLICT")
        pid = validate_identifier(persona_id, code="PERSONA_PROFILE_ID_INVALID")
        prior = sorted((x for x in state["records"] if x["persona_id"] == pid), key=lambda x: int(x["revision"]))
        observed = int(prior[-1]["revision"]) if prior else 0
        if observed != int(expected_profile_revision):
            raise PersonaProfileError("PERSONA_PROFILE_RECORD_REVISION_CONFLICT")
        timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
        record = {
            "schema": PERSONA_PROFILE_SCHEMA,
            "contract": PERSONA_PROFILE_CONTRACT,
            "persona_id": pid,
            "revision": observed + 1,
            "content_hash": "",
            "status": "active",
            "display_name": stable_text(display_name),
            "summary": stable_text(summary),
            "traits": [validate_identifier(x, code="PERSONA_PROFILE_TRAIT_INVALID") for x in traits],
            "interaction_style": validate_json_value(dict(interaction_style), code="PERSONA_PROFILE_INTERACTION_STYLE_JSON_INVALID"),
            "values": [validate_identifier(x, code="PERSONA_PROFILE_VALUE_INVALID") for x in values],
            "provenance": normalize_provenance(provenance, allowed_source_kinds=PERSONA_PROVENANCE_SOURCES, code_prefix="PERSONA_PROFILE"),
            "privacy_class": stable_text(privacy_class),
            "retention_policy": stable_text(retention_policy),
            "created_at_ms": int(prior[0]["created_at_ms"]) if prior else timestamp,
            "updated_at_ms": timestamp,
            "supersedes_revision": observed or None,
        }
        record["content_hash"] = compute_persona_content_hash(record)
        validate_persona_profile(record)
        new_state = {
            "schema": PERSONA_PROFILE_STATE_SCHEMA,
            "contract": PERSONA_PROFILE_STATE_CONTRACT,
            "revision": int(state["revision"]) + 1,
            "records": [*deepcopy(state["records"]), record],
        }
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return deepcopy(record)

    def reset_to_default(
        self,
        *,
        persona_id: str,
        provenance: Mapping[str, Any],
        expected_repository_revision: int,
        expected_profile_revision: int,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        state = self.repository.load()
        if int(state["revision"]) != int(expected_repository_revision):
            raise PersonaProfileError("PERSONA_PROFILE_REPOSITORY_REVISION_CONFLICT")
        pid = validate_identifier(persona_id, code="PERSONA_PROFILE_ID_INVALID")
        prior = sorted((x for x in state["records"] if x["persona_id"] == pid), key=lambda x: int(x["revision"]))
        observed = int(prior[-1]["revision"]) if prior else 0
        if observed != int(expected_profile_revision):
            raise PersonaProfileError("PERSONA_PROFILE_RECORD_REVISION_CONFLICT")
        timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
        record = {
            "schema": PERSONA_PROFILE_SCHEMA,
            "contract": PERSONA_PROFILE_CONTRACT,
            "persona_id": pid,
            "revision": observed + 1,
            "content_hash": "",
            "status": "reset_to_default",
            "display_name": "",
            "summary": "",
            "traits": [],
            "interaction_style": {},
            "values": [],
            "provenance": normalize_provenance(provenance, allowed_source_kinds=PERSONA_PROVENANCE_SOURCES, code_prefix="PERSONA_PROFILE"),
            "privacy_class": "internal",
            "retention_policy": "long_term",
            "created_at_ms": int(prior[0]["created_at_ms"]) if prior else timestamp,
            "updated_at_ms": timestamp,
            "supersedes_revision": observed or None,
        }
        record["content_hash"] = compute_persona_content_hash(record)
        validate_persona_profile(record)
        new_state = {
            "schema": PERSONA_PROFILE_STATE_SCHEMA,
            "contract": PERSONA_PROFILE_STATE_CONTRACT,
            "revision": int(state["revision"]) + 1,
            "records": [*deepcopy(state["records"]), record],
        }
        new_state["state_hash"] = state_hash(new_state)
        self.repository.compare_and_swap_write(new_state, expected_revision=int(expected_repository_revision))
        return deepcopy(record)


__all__ = [
    "DEFAULT_PERSONA_ID",
    "PERSONA_PROFILE_CONTRACT",
    "PERSONA_PROFILE_SCHEMA",
    "PersonaProfileError",
    "PersonaProfileSnapshot",
    "PersonaProfileStore",
    "compute_persona_content_hash",
    "validate_persona_profile",
    "validate_persona_profile_state",
]
