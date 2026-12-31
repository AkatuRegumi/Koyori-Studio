from __future__ import annotations

"""Derived, non-executable local index for learned-capability manifests.

LC2 gives Koyori a scalable way to answer "what learned capabilities might fit?"
without crawling directories or parsing every Blueprint body on every query.

Authority boundary:
- LearnedCapabilityManifest remains learned-capability semantic/identity truth.
- LearnedBehaviorLibrary remains explicit local membership/discoverability truth.
- This registry is a rebuildable derived index/cache only.
- A registry match is metadata/candidate information, never execution authority.

The registry deliberately does not import RuntimePlan, Runner, canonical run services,
InputOwnership, Strategy Memory, MCP, or external-agent code.
"""

from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any, Iterable, Iterator, Mapping

from automation_studio.background_work_diagnostics import observe_background_work
from automation_studio.learned_behavior_library import (
    LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
    LearnedBehaviorLibraryRepository,
    create_default_learned_behavior_library_repository,
    read_bounded_metadata_file,
)
from automation_studio.learned_capability_dependency_closure import (
    LearnedCapabilityDependencyClosureError,
    load_dependency_closure_manifest,
    verify_materialized_dependency_closure,
)
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifest,
    LearnedCapabilityManifestError,
    decode_learned_capability_manifest,
)


LEARNED_CAPABILITY_REGISTRY_SCHEMA = "learned_capability_registry_repository_v0_1"
LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA = "learned_capability_registry_state_v0_1"
LEARNED_CAPABILITY_REGISTRY_ENTRY_SCHEMA = "learned_capability_registry_entry_v0_1"
LEARNED_CAPABILITY_REGISTRY_QUERY_SCHEMA = "learned_capability_registry_query_v0_1"
LEARNED_CAPABILITY_REGISTRY_RESULT_SCHEMA = "learned_capability_registry_result_v0_1"
LEARNED_CAPABILITY_REGISTRY_CONTRACT = (
    "derived_manifest_metadata_inverted_index_typed_hard_filter_deterministic_token_retrieval_"
    "no_directory_crawl_no_blueprint_parse_on_query_lazy_materialization_candidate_only_no_runtime_v0_1"
)
LEARNED_CAPABILITY_REGISTRY_FILENAME = "learned_capability_registry_v1.json"


class LearnedCapabilityRegistryError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _state_hash(payload: Mapping[str, Any]) -> str:
    canonical = {str(key): value for key, value in payload.items() if key != "state_hash"}
    return _sha256_payload(canonical)


def _strict_keys(payload: Mapping[str, Any], allowed: set[str], code: str) -> None:
    extra = sorted(str(key) for key in set(payload) - allowed)
    if extra:
        raise LearnedCapabilityRegistryError(f"{code}: {','.join(extra)}")


def _string_tuple(value: Any, *, code: str) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple, set, frozenset)):
        raise LearnedCapabilityRegistryError(code)
    result = tuple(_stable_text(item) for item in value)
    if any(not item for item in result):
        raise LearnedCapabilityRegistryError(code)
    return tuple(sorted(set(result)))


def _flatten_scalars(value: Any, *, prefix: str = "") -> tuple[str, ...]:
    result: list[str] = []
    if isinstance(value, Mapping):
        for key in sorted(value, key=lambda item: str(item)):
            child = f"{prefix}.{key}" if prefix else str(key)
            result.extend(_flatten_scalars(value[key], prefix=child))
    elif isinstance(value, (list, tuple)):
        for item in value:
            result.extend(_flatten_scalars(item, prefix=prefix))
    elif prefix:
        result.append(f"{prefix}={_canonical_json(value)}")
    return tuple(sorted(set(result)))


_TOKEN_RE = re.compile(r"[0-9a-zA-Z_]+|[\u3400-\u9fff]+", re.UNICODE)


def _tokens_from_text(value: str) -> tuple[str, ...]:
    text = _stable_text(value).casefold()
    return tuple(sorted(set(token for token in _TOKEN_RE.findall(text) if token)))


def _authoring_terms(text: str) -> set[str]:
    """Word and phrase overlap for ranking only. Keep exact index filters unchanged."""
    terms = set(_tokens_from_text(text.replace("_", " ")))
    for word in tuple(terms):
        if "\u3400" <= word[0] <= "\u9fff":
            for width in (2, 3, 4):
                terms.update(word[i:i + width] for i in range(len(word) - width + 1))
    return terms


def _semantic_tokens(manifest: LearnedCapabilityManifest) -> tuple[str, ...]:
    fragments: list[str] = [
        manifest.capability_id,
        manifest.intent_family,
        manifest.display_name,
        manifest.description,
        manifest.side_effect_policy,
        *manifest.semantic_tags,
        *manifest.role_tags,
    ]
    for payload in (
        manifest.intent_signature,
        list(manifest.preconditions),
        manifest.effect_signature,
        manifest.verification,
        manifest.applicability,
    ):
        fragments.append(_canonical_json(payload))
    tokens: set[str] = set()
    for fragment in fragments:
        tokens.update(_tokens_from_text(fragment))
    return tuple(sorted(tokens))


def _port_signature(direction: str, edge_kind: str, port_type: str) -> str:
    return f"{_stable_text(direction)}:{_stable_text(edge_kind)}:{_stable_text(port_type)}"


def _entry_key(capability_id: str, revision: str) -> str:
    return f"{_stable_text(capability_id)}@{_stable_text(revision)}"


@dataclass(frozen=True, slots=True)
class LearnedCapabilityRegistryEntry:
    entry_key: str
    capability_id: str
    revision: str
    content_hash: str
    intent_family: str
    intent_signature: dict[str, Any]
    effect_signature: dict[str, Any]
    applicability: dict[str, Any]
    admission_state: str
    display_name: str
    description: str
    semantic_tags: tuple[str, ...]
    role_tags: tuple[str, ...]
    side_effect_policy: str
    input_signatures: tuple[str, ...]
    output_signatures: tuple[str, ...]
    applicability_terms: tuple[str, ...]
    semantic_tokens: tuple[str, ...]
    manifest_relative_path: str
    manifest_sha256: str
    blueprint_relative_path: str
    blueprint_sha256: str
    provenance: dict[str, Any] = field(default_factory=dict)
    intent_terms: tuple[str, ...] = ()
    provenance_terms: tuple[str, ...] = ()
    schema: str = LEARNED_CAPABILITY_REGISTRY_ENTRY_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_REGISTRY_ENTRY_SCHEMA:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_ENTRY_SCHEMA_UNSUPPORTED")
        required = (
            self.entry_key,
            self.capability_id,
            self.revision,
            self.content_hash,
            self.intent_family,
            self.manifest_relative_path,
            self.manifest_sha256,
            self.blueprint_relative_path,
            self.blueprint_sha256,
        )
        if any(not _stable_text(item) for item in required):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_ENTRY_IDENTITY_INCOMPLETE")
        if self.entry_key != _entry_key(self.capability_id, self.revision):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_ENTRY_KEY_MISMATCH")
        for locator in (self.manifest_relative_path, self.blueprint_relative_path):
            path = Path(locator)
            if path.is_absolute() or ".." in path.parts:
                raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_LOCATOR_INVALID")
        if not self.content_hash.startswith("sha256:"):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_CONTENT_HASH_INVALID")
        if not self.manifest_sha256.startswith("sha256:") or not self.blueprint_sha256.startswith("sha256:"):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_ARTIFACT_HASH_INVALID")

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilityRegistryEntry":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_ENTRY_OBJECT_REQUIRED")
        data = dict(payload)
        allowed = {
            "schema", "entry_key", "capability_id", "revision", "content_hash", "intent_family",
            "intent_signature", "effect_signature", "applicability", "admission_state", "display_name",
            "description", "semantic_tags", "role_tags", "side_effect_policy", "input_signatures",
            "output_signatures", "applicability_terms", "semantic_tokens", "manifest_relative_path",
            "manifest_sha256", "blueprint_relative_path", "blueprint_sha256", "provenance", "intent_terms",
            "provenance_terms",
        }
        _strict_keys(data, allowed, "LEARNED_CAPABILITY_REGISTRY_ENTRY_ADDITIONAL_FIELD")
        for key in ("intent_signature", "effect_signature", "applicability", "provenance"):
            if not isinstance(data.get(key, {}), dict):
                raise LearnedCapabilityRegistryError(f"LEARNED_CAPABILITY_REGISTRY_{key.upper()}_INVALID")
        return cls(
            schema=_stable_text(data.get("schema")),
            entry_key=_stable_text(data.get("entry_key")),
            capability_id=_stable_text(data.get("capability_id")),
            revision=_stable_text(data.get("revision")),
            content_hash=_stable_text(data.get("content_hash")),
            intent_family=_stable_text(data.get("intent_family")),
            intent_signature=deepcopy(dict(data.get("intent_signature", {}) or {})),
            effect_signature=deepcopy(dict(data.get("effect_signature", {}) or {})),
            applicability=deepcopy(dict(data.get("applicability", {}) or {})),
            admission_state=_stable_text(data.get("admission_state")),
            display_name=_stable_text(data.get("display_name")),
            description=_stable_text(data.get("description")),
            semantic_tags=_string_tuple(data.get("semantic_tags", []), code="LEARNED_CAPABILITY_REGISTRY_SEMANTIC_TAGS_INVALID"),
            role_tags=_string_tuple(data.get("role_tags", []), code="LEARNED_CAPABILITY_REGISTRY_ROLE_TAGS_INVALID"),
            side_effect_policy=_stable_text(data.get("side_effect_policy")),
            input_signatures=_string_tuple(data.get("input_signatures", []), code="LEARNED_CAPABILITY_REGISTRY_INPUT_SIGNATURES_INVALID"),
            output_signatures=_string_tuple(data.get("output_signatures", []), code="LEARNED_CAPABILITY_REGISTRY_OUTPUT_SIGNATURES_INVALID"),
            applicability_terms=_string_tuple(data.get("applicability_terms", []), code="LEARNED_CAPABILITY_REGISTRY_APPLICABILITY_TERMS_INVALID"),
            semantic_tokens=_string_tuple(data.get("semantic_tokens", []), code="LEARNED_CAPABILITY_REGISTRY_SEMANTIC_TOKENS_INVALID"),
            manifest_relative_path=_stable_text(data.get("manifest_relative_path")),
            manifest_sha256=_stable_text(data.get("manifest_sha256")),
            blueprint_relative_path=_stable_text(data.get("blueprint_relative_path")),
            blueprint_sha256=_stable_text(data.get("blueprint_sha256")),
            provenance=deepcopy(dict(data.get("provenance", {}) or {})),
            intent_terms=_string_tuple(data.get("intent_terms", []), code="LEARNED_CAPABILITY_REGISTRY_INTENT_TERMS_INVALID"),
            provenance_terms=_string_tuple(data.get("provenance_terms", []), code="LEARNED_CAPABILITY_REGISTRY_PROVENANCE_TERMS_INVALID"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "entry_key": self.entry_key,
            "capability_id": self.capability_id,
            "revision": self.revision,
            "content_hash": self.content_hash,
            "intent_family": self.intent_family,
            "intent_signature": deepcopy(self.intent_signature),
            "effect_signature": deepcopy(self.effect_signature),
            "applicability": deepcopy(self.applicability),
            "admission_state": self.admission_state,
            "display_name": self.display_name,
            "description": self.description,
            "semantic_tags": list(self.semantic_tags),
            "role_tags": list(self.role_tags),
            "side_effect_policy": self.side_effect_policy,
            "input_signatures": list(self.input_signatures),
            "output_signatures": list(self.output_signatures),
            "applicability_terms": list(self.applicability_terms),
            "semantic_tokens": list(self.semantic_tokens),
            "manifest_relative_path": self.manifest_relative_path,
            "manifest_sha256": self.manifest_sha256,
            "blueprint_relative_path": self.blueprint_relative_path,
            "blueprint_sha256": self.blueprint_sha256,
            "provenance": deepcopy(self.provenance),
            "intent_terms": list(self.intent_terms),
            "provenance_terms": list(self.provenance_terms),
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilityRegistryQuery:
    query_id: str
    capability_ids: tuple[str, ...] = ()
    intent_families: tuple[str, ...] = ()
    required_semantic_tags: tuple[str, ...] = ()
    required_role_tags: tuple[str, ...] = ()
    allowed_side_effect_policies: tuple[str, ...] = ()
    required_input_signatures: tuple[str, ...] = ()
    required_output_signatures: tuple[str, ...] = ()
    required_applicability: dict[str, Any] = field(default_factory=dict)
    required_intent_signature: dict[str, Any] = field(default_factory=dict)
    required_provenance: dict[str, Any] = field(default_factory=dict)
    allowed_admission_states: tuple[str, ...] = ()
    semantic_terms: tuple[str, ...] = ()
    max_results: int = 32
    schema: str = LEARNED_CAPABILITY_REGISTRY_QUERY_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_REGISTRY_QUERY_SCHEMA:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_QUERY_SCHEMA_UNSUPPORTED")
        if not _stable_text(self.query_id):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_QUERY_ID_EMPTY")
        if isinstance(self.max_results, bool) or not isinstance(self.max_results, int) or self.max_results < 1 or self.max_results > 512:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_QUERY_LIMIT_INVALID")
        if not isinstance(self.required_applicability, dict):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_QUERY_APPLICABILITY_INVALID")
        if not isinstance(self.required_intent_signature, dict):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_QUERY_INTENT_SIGNATURE_INVALID")
        if not isinstance(self.required_provenance, dict):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_QUERY_PROVENANCE_INVALID")

    @classmethod
    def create(
        cls,
        query_id: str,
        *,
        capability_ids: Iterable[str] = (),
        intent_families: Iterable[str] = (),
        required_semantic_tags: Iterable[str] = (),
        required_role_tags: Iterable[str] = (),
        allowed_side_effect_policies: Iterable[str] = (),
        required_input_signatures: Iterable[str] = (),
        required_output_signatures: Iterable[str] = (),
        required_applicability: Mapping[str, Any] | None = None,
        required_intent_signature: Mapping[str, Any] | None = None,
        required_provenance: Mapping[str, Any] | None = None,
        allowed_admission_states: Iterable[str] = (),
        semantic_terms: Iterable[str] = (),
        max_results: int = 32,
    ) -> "LearnedCapabilityRegistryQuery":
        return cls(
            query_id=_stable_text(query_id),
            capability_ids=_string_tuple(tuple(capability_ids), code="LEARNED_CAPABILITY_REGISTRY_QUERY_CAPABILITY_IDS_INVALID"),
            intent_families=_string_tuple(tuple(intent_families), code="LEARNED_CAPABILITY_REGISTRY_QUERY_INTENT_FAMILIES_INVALID"),
            required_semantic_tags=_string_tuple(tuple(required_semantic_tags), code="LEARNED_CAPABILITY_REGISTRY_QUERY_SEMANTIC_TAGS_INVALID"),
            required_role_tags=_string_tuple(tuple(required_role_tags), code="LEARNED_CAPABILITY_REGISTRY_QUERY_ROLE_TAGS_INVALID"),
            allowed_side_effect_policies=_string_tuple(tuple(allowed_side_effect_policies), code="LEARNED_CAPABILITY_REGISTRY_QUERY_SIDE_EFFECTS_INVALID"),
            required_input_signatures=_string_tuple(tuple(required_input_signatures), code="LEARNED_CAPABILITY_REGISTRY_QUERY_INPUT_SIGNATURES_INVALID"),
            required_output_signatures=_string_tuple(tuple(required_output_signatures), code="LEARNED_CAPABILITY_REGISTRY_QUERY_OUTPUT_SIGNATURES_INVALID"),
            required_applicability=deepcopy(dict(required_applicability or {})),
            required_intent_signature=deepcopy(dict(required_intent_signature or {})),
            required_provenance=deepcopy(dict(required_provenance or {})),
            allowed_admission_states=_string_tuple(tuple(allowed_admission_states), code="LEARNED_CAPABILITY_REGISTRY_QUERY_ADMISSION_STATES_INVALID"),
            semantic_terms=_string_tuple(tuple(semantic_terms), code="LEARNED_CAPABILITY_REGISTRY_QUERY_SEMANTIC_TERMS_INVALID"),
            max_results=max_results,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "query_id": self.query_id,
            "capability_ids": list(self.capability_ids),
            "intent_families": list(self.intent_families),
            "required_semantic_tags": list(self.required_semantic_tags),
            "required_role_tags": list(self.required_role_tags),
            "allowed_side_effect_policies": list(self.allowed_side_effect_policies),
            "required_input_signatures": list(self.required_input_signatures),
            "required_output_signatures": list(self.required_output_signatures),
            "required_applicability": deepcopy(self.required_applicability),
            "required_intent_signature": deepcopy(self.required_intent_signature),
            "required_provenance": deepcopy(self.required_provenance),
            "allowed_admission_states": list(self.allowed_admission_states),
            "semantic_terms": list(self.semantic_terms),
            "max_results": int(self.max_results),
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilityRegistryMatch:
    entry: LearnedCapabilityRegistryEntry
    score: int
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"entry": self.entry.to_dict(), "score": int(self.score), "reasons": list(self.reasons)}


@dataclass(frozen=True, slots=True)
class LearnedCapabilityRegistryResult:
    query_id: str
    registry_revision: str
    matches: tuple[LearnedCapabilityRegistryMatch, ...]
    legacy_unindexed_paths: tuple[str, ...] = ()
    schema: str = LEARNED_CAPABILITY_REGISTRY_RESULT_SCHEMA
    contract: str = LEARNED_CAPABILITY_REGISTRY_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "query_id": self.query_id,
            "registry_revision": self.registry_revision,
            "matches": [item.to_dict() for item in self.matches],
            "legacy_unindexed_paths": list(self.legacy_unindexed_paths),
            "blueprint_body_parsed": False,
            "directory_crawl": False,
            "runtime_authority": False,
            "input_authority": False,
            "strategy_memory_authority": False,
            "mcp_authority": False,
        }



@dataclass(frozen=True, slots=True)
class _CompiledRegistrySnapshot:
    signature: tuple[int, int]
    state: dict[str, Any]
    entries: dict[str, LearnedCapabilityRegistryEntry]
    indexes: dict[str, dict[str, frozenset[str]]]


_COMPILED_CACHE_LOCK = threading.RLock()
_COMPILED_CACHE: dict[str, _CompiledRegistrySnapshot] = {}


def _compile_registry_state(path: Path, payload: Mapping[str, Any], signature: tuple[int, int]) -> _CompiledRegistrySnapshot:
    state = validate_learned_capability_registry_state(payload)
    entries = {
        entry.entry_key: entry
        for entry in (LearnedCapabilityRegistryEntry.from_dict(item) for item in list(state.get("entries", []) or []))
    }
    indexes = {
        str(name): {str(value): frozenset(str(key) for key in keys) for value, keys in dict(mapping or {}).items()}
        for name, mapping in dict(state.get("indexes", {}) or {}).items()
    }
    return _CompiledRegistrySnapshot(signature=signature, state=state, entries=entries, indexes=indexes)


def _cached_compiled_registry(path: Path) -> _CompiledRegistrySnapshot | None:
    if not path.is_file():
        return None
    stat = path.stat()
    signature = (int(stat.st_mtime_ns), int(stat.st_size))
    key = path.as_posix().casefold()
    with _COMPILED_CACHE_LOCK:
        cached = _COMPILED_CACHE.get(key)
        if cached is not None and cached.signature == signature:
            return cached
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        compiled = _compile_registry_state(path, payload, signature)
    except Exception as exc:
        raise LearnedCapabilityRegistryError(f"LEARNED_CAPABILITY_REGISTRY_READ_FAILED: {exc}") from exc
    with _COMPILED_CACHE_LOCK:
        _COMPILED_CACHE[key] = compiled
    return compiled


def _invalidate_compiled_registry(path: Path) -> None:
    with _COMPILED_CACHE_LOCK:
        _COMPILED_CACHE.pop(path.as_posix().casefold(), None)

_DERIVED_TERMINAL_EVIDENCE_HEAVY_KEYS = frozenset({
    "postcondition_verification",
    "canonical_terminal_receipt",
})


def _compact_registry_provenance(provenance: Mapping[str, Any]) -> dict[str, Any]:
    """Project manifest provenance into compact derived registry metadata.

    Manifest JSON remains full provenance truth (including raw terminal
    postcondition verification and canonical terminal receipts).  The derived
    registry retains identity/audit provenance fields and replaces those two
    multi-kilobyte raw evidence subtrees with deterministic SHA-256 digests so
    inverted provenance indexes stay bounded.
    """
    compacted = dict(provenance or {})
    tle = compacted.get("terminal_learning_evidence")
    if isinstance(tle, Mapping):
        compact_tle: dict[str, Any] = {}
        for key, value in tle.items():
            if key in _DERIVED_TERMINAL_EVIDENCE_HEAVY_KEYS and isinstance(value, Mapping):
                compact_tle[f"{key}_sha256"] = _sha256_payload(value)
                continue
            compact_tle[key] = value
        compacted["terminal_learning_evidence"] = compact_tle
    return deepcopy(compacted)


def _state_has_uncompacted_provenance(state: Mapping[str, Any]) -> bool:
    for raw in list(state.get("entries", []) or []):
        if not isinstance(raw, Mapping):
            continue
        provenance = raw.get("provenance")
        if not isinstance(provenance, Mapping):
            continue
        tle = provenance.get("terminal_learning_evidence")
        if isinstance(tle, Mapping) and any(
            key in tle and isinstance(tle[key], Mapping)
            for key in _DERIVED_TERMINAL_EVIDENCE_HEAVY_KEYS
        ):
            return True
    return False


def _entry_from_manifest(
    manifest: LearnedCapabilityManifest,
    *,
    manifest_relative_path: str,
    manifest_sha256: str,
    blueprint_relative_path: str,
    blueprint_sha256: str,
) -> LearnedCapabilityRegistryEntry:
    if manifest.executable_blueprint_ref.blueprint_sha256 != blueprint_sha256:
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_MANIFEST_BLUEPRINT_HASH_MISMATCH")
    input_signatures = tuple(sorted(_port_signature(item.direction, item.edge_kind, item.port_type) for item in manifest.typed_inputs))
    output_signatures = tuple(sorted(_port_signature(item.direction, item.edge_kind, item.port_type) for item in manifest.typed_outputs))
    compact_provenance = _compact_registry_provenance(manifest.provenance)
    return LearnedCapabilityRegistryEntry(
        entry_key=_entry_key(manifest.capability_id, manifest.revision),
        capability_id=manifest.capability_id,
        revision=manifest.revision,
        content_hash=manifest.content_hash,
        intent_family=manifest.intent_family,
        intent_signature=deepcopy(manifest.intent_signature),
        effect_signature=deepcopy(manifest.effect_signature),
        applicability=deepcopy(manifest.applicability),
        admission_state=manifest.admission_state,
        display_name=manifest.display_name,
        description=manifest.description,
        semantic_tags=tuple(manifest.semantic_tags),
        role_tags=tuple(manifest.role_tags),
        side_effect_policy=manifest.side_effect_policy,
        input_signatures=input_signatures,
        output_signatures=output_signatures,
        applicability_terms=_flatten_scalars(manifest.applicability),
        semantic_tokens=_semantic_tokens(manifest),
        manifest_relative_path=manifest_relative_path,
        manifest_sha256=manifest_sha256,
        blueprint_relative_path=blueprint_relative_path,
        blueprint_sha256=blueprint_sha256,
        provenance=compact_provenance,
        intent_terms=_flatten_scalars(manifest.intent_signature),
        provenance_terms=_flatten_scalars(compact_provenance),
    )


def _build_indexes(entries: Iterable[LearnedCapabilityRegistryEntry]) -> dict[str, dict[str, list[str]]]:
    index_names = (
        "capability_id", "intent_family", "semantic_tag", "role_tag", "side_effect_policy",
        "input_signature", "output_signature", "admission_state", "applicability_term", "intent_term",
        "provenance_term", "semantic_token",
    )
    indexes: dict[str, dict[str, set[str]]] = {name: {} for name in index_names}

    def add(name: str, value: str, key: str) -> None:
        token = _stable_text(value)
        if not token:
            return
        indexes[name].setdefault(token, set()).add(key)

    for entry in entries:
        add("capability_id", entry.capability_id, entry.entry_key)
        add("intent_family", entry.intent_family, entry.entry_key)
        add("side_effect_policy", entry.side_effect_policy, entry.entry_key)
        add("admission_state", entry.admission_state, entry.entry_key)
        for value in entry.semantic_tags:
            add("semantic_tag", value, entry.entry_key)
        for value in entry.role_tags:
            add("role_tag", value, entry.entry_key)
        for value in entry.input_signatures:
            add("input_signature", value, entry.entry_key)
        for value in entry.output_signatures:
            add("output_signature", value, entry.entry_key)
        for value in entry.applicability_terms:
            add("applicability_term", value, entry.entry_key)
        for value in entry.intent_terms:
            add("intent_term", value, entry.entry_key)
        for value in entry.provenance_terms:
            add("provenance_term", value, entry.entry_key)
        for value in entry.semantic_tokens:
            add("semantic_token", value, entry.entry_key)
    return {
        name: {key: sorted(values) for key, values in sorted(mapping.items())}
        for name, mapping in indexes.items()
    }


def _validate_indexes(entries: tuple[LearnedCapabilityRegistryEntry, ...], indexes: Any) -> dict[str, dict[str, list[str]]]:
    if not isinstance(indexes, Mapping):
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_INDEXES_INVALID")
    expected = _build_indexes(entries)
    if dict(indexes) != expected:
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_INDEX_MISMATCH")
    return expected


def validate_learned_capability_registry_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "contract", "source_library_revision", "source_library_state_hash", "registry_revision",
        "entries", "indexes", "legacy_unindexed_paths", "state_hash",
    }
    _strict_keys(data, allowed, "LEARNED_CAPABILITY_REGISTRY_STATE_ADDITIONAL_FIELD")
    if _stable_text(data.get("schema")) != LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA:
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA_UNSUPPORTED")
    if _stable_text(data.get("contract")) != LEARNED_CAPABILITY_REGISTRY_CONTRACT:
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_STATE_CONTRACT_UNSUPPORTED")
    source_revision = data.get("source_library_revision")
    if isinstance(source_revision, bool) or not isinstance(source_revision, int) or source_revision < 0:
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SOURCE_REVISION_INVALID")
    if not _stable_text(data.get("source_library_state_hash")):
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SOURCE_HASH_EMPTY")
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_ENTRIES_INVALID")
    entries = tuple(LearnedCapabilityRegistryEntry.from_dict(item) for item in raw_entries)
    keys = [entry.entry_key for entry in entries]
    if len(keys) != len(set(keys)):
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_DUPLICATE_ENTRY")
    expected_revision = _sha256_payload([entry.to_dict() for entry in sorted(entries, key=lambda item: item.entry_key)])
    if _stable_text(data.get("registry_revision")) != expected_revision:
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_REVISION_MISMATCH")
    _validate_indexes(entries, data.get("indexes"))
    legacy = data.get("legacy_unindexed_paths", [])
    if not isinstance(legacy, list) or any(not _stable_text(item) for item in legacy):
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_LEGACY_PATHS_INVALID")
    if _stable_text(data.get("state_hash")) != _state_hash(data):
        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_STATE_HASH_MISMATCH")
    return deepcopy(data)


def _empty_state(*, source_library_revision: int = 0, source_library_state_hash: str = "") -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    state = {
        "schema": LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA,
        "contract": LEARNED_CAPABILITY_REGISTRY_CONTRACT,
        "source_library_revision": int(source_library_revision),
        "source_library_state_hash": _stable_text(source_library_state_hash) or "sha256:" + "0" * 64,
        "registry_revision": _sha256_payload(entries),
        "entries": entries,
        "indexes": _build_indexes(()),
        "legacy_unindexed_paths": [],
    }
    state["state_hash"] = _state_hash(state)
    return state


class LearnedCapabilityRegistryRepository:
    def __init__(self, root: str | Path, *, library_repository: LearnedBehaviorLibraryRepository | None = None) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.path = self.root / LEARNED_CAPABILITY_REGISTRY_FILENAME
        self.library_repository = library_repository or LearnedBehaviorLibraryRepository(self.root)
        self._lock_path = self.root / f".{LEARNED_CAPABILITY_REGISTRY_FILENAME}.lock"
        self._lock = threading.RLock()

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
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

    def _atomic_write(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        text = json.dumps(state, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False) + "\n"
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n", prefix=f".{self.path.name}.", suffix=".tmp", dir=self.root, delete=False
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            stat = temp_path.stat()
            compiled = _compile_registry_state(self.path, state, (stat.st_mtime_ns, stat.st_size))
            os.replace(temp_path, self.path)
            with _COMPILED_CACHE_LOCK:
                _COMPILED_CACHE[self.path.as_posix().casefold()] = compiled
            temp_path = None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _compiled_unlocked(self) -> _CompiledRegistrySnapshot | None:
        return _cached_compiled_registry(self.path)

    def _load_unlocked(self) -> dict[str, Any] | None:
        compiled = self._compiled_unlocked()
        return deepcopy(compiled.state) if compiled is not None else None

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def peek_metadata(self, *, max_bytes: int = 8_388_608) -> dict[str, Any]:
        """Read indexed facts only. Never synchronize or open a Blueprint/manifest."""
        if not self._lock.acquire(blocking=False):
            raise LearnedCapabilityRegistryError("REGISTRY_METADATA_BUSY")
        try:
            return validate_learned_capability_registry_state(read_bounded_metadata_file(self.path, max_bytes=max_bytes))
        finally:
            self._lock.release()

    def match_approved_chat_trigger(self, text: str) -> LearnedCapabilityRegistryEntry | None:
        """Look up an unambiguous exact cue in the current approved index."""
        if not text.strip() or not self.library_repository.path.is_file():
            return None
        return self.match_approved_trigger(text, self._synchronize_state_readonly(persist=False)["entries"])

    @staticmethod
    def match_approved_trigger(text, entries, *, include_intent=False):
        cue = " ".join(text.casefold().split())
        matches = []
        for raw in entries:
            if raw["admission_state"] != "approved":
                continue
            triggers = raw["intent_signature"].get("exact_goal_or_trigger", [])
            if isinstance(triggers, str):
                triggers = [triggers]
            cues = (raw["display_name"], raw["description"], *raw["semantic_tags"])
            if include_intent:
                cues += (raw["intent_family"],)
            if isinstance(triggers, list):
                cues += tuple(triggers)
            if any(cue == " ".join(value.casefold().split()) for value in cues if isinstance(value, str)):
                matches.append(raw)
        return LearnedCapabilityRegistryEntry.from_dict(matches[0]) if len(matches) == 1 else None

    def load_verified_dependency_closure(self, raw: Mapping[str, Any], blueprint_path: Path) -> dict[str, Any] | None:
        closure_relative = _stable_text(raw.get("dependency_closure_relative_path"))
        closure_expected_sha = _stable_text(raw.get("dependency_closure_sha256"))
        if not closure_relative and not closure_expected_sha:
            return None
        if not closure_relative or not closure_expected_sha:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_DEPENDENCY_CLOSURE_REFERENCE_INCOMPLETE")
        closure_path = (self.root / closure_relative).resolve(strict=False)
        try:
            closure_path.relative_to(self.root)
        except ValueError as exc:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_DEPENDENCY_CLOSURE_OUTSIDE_ROOT") from exc
        if not closure_path.is_file():
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_DEPENDENCY_CLOSURE_MISSING")
        if _file_sha256(closure_path) != closure_expected_sha:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_DEPENDENCY_CLOSURE_HASH_MISMATCH")
        try:
            closure = load_dependency_closure_manifest(closure_path)
            verify_materialized_dependency_closure(blueprint_path, closure)
            return closure
        except LearnedCapabilityDependencyClosureError as exc:
            raise LearnedCapabilityRegistryError(
                f"LEARNED_CAPABILITY_REGISTRY_DEPENDENCY_CLOSURE_INVALID:{exc.code}"
            ) from exc

    @observe_background_work("execution_prepare.registry._synchronize_state_readonly")
    def _synchronize_state_readonly(self, *, persist: bool = True, manifests=None) -> Mapping[str, Any]:
        """Synchronize and return the cached read-only state without deep-copying megabyte indexes."""
        with self._lock:
            with self._exclusive_file_lock() if persist else nullcontext():
                if persist:
                    library = self.library_repository.load()
                    if not library.ok:
                        raise LearnedCapabilityRegistryError(library.error_code or "LEARNED_CAPABILITY_LIBRARY_BLOCKED")
                    library_state = library.state or {}
                else:
                    library_state = self.library_repository.peek_metadata()
                source_revision = int(library_state.get("revision", 0) or 0)
                source_hash = _stable_text(library_state.get("state_hash"))
                try:
                    compiled_current = self._compiled_unlocked()
                    current = compiled_current.state if compiled_current is not None else None
                except LearnedCapabilityRegistryError:
                    # The registry is a derived cache, never capability truth.
                    # Rebuild it from the explicit Library + exact Manifests rather
                    # than preserving a corrupted second source of truth.
                    current = None
                if (
                    current is not None
                    and int(current.get("source_library_revision", -1)) == source_revision
                    and _stable_text(current.get("source_library_state_hash")) == source_hash
                    and not _state_has_uncompacted_provenance(current)
                ):
                    return current

                entries: list[LearnedCapabilityRegistryEntry] = []
                legacy_paths: list[str] = []
                for raw in list(library_state.get("entries", []) or []):
                    if not bool(raw.get("enabled", True)):
                        continue
                    blueprint_relative = _stable_text(raw.get("relative_path"))
                    if not blueprint_relative:
                        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_LIBRARY_BLUEPRINT_LOCATOR_MISSING")
                    blueprint_path = (self.root / blueprint_relative).resolve(strict=False)
                    legacy = bool(raw.get("legacy_asset", False)) or _stable_text(raw.get("schema")) == LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA
                    manifest_relative = _stable_text(raw.get("manifest_relative_path"))
                    if legacy or not manifest_relative:
                        if blueprint_path.is_file():
                            legacy_paths.append(blueprint_relative)
                        continue
                    manifest_path = (self.root / manifest_relative).resolve(strict=False)
                    if not manifest_path.is_file():
                        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_MANIFEST_MISSING")
                    expected_manifest_sha = _stable_text(raw.get("manifest_sha256"))
                    manifest_bytes = manifest_path.read_bytes()
                    actual_manifest_sha = "sha256:" + sha256(manifest_bytes).hexdigest()
                    if actual_manifest_sha != expected_manifest_sha:
                        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_MANIFEST_HASH_MISMATCH")
                    manifest = decode_learned_capability_manifest(manifest_bytes)
                    if manifests is not None:
                        manifests[actual_manifest_sha] = manifest
                    if manifest.capability_id != _stable_text(raw.get("capability_id")):
                        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_MANIFEST_CAPABILITY_MISMATCH")
                    if manifest.revision != _stable_text(raw.get("learned_capability_revision")):
                        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_MANIFEST_REVISION_MISMATCH")
                    if manifest.content_hash != _stable_text(raw.get("learned_capability_content_hash")):
                        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_MANIFEST_CONTENT_HASH_MISMATCH")
                    if not blueprint_path.is_file():
                        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_BLUEPRINT_MISSING")
                    actual_blueprint_sha = _file_sha256(blueprint_path)
                    expected_blueprint_sha = _stable_text(raw.get("promoted_asset_sha256"))
                    if actual_blueprint_sha != expected_blueprint_sha:
                        raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_BLUEPRINT_HASH_MISMATCH")
                    self.load_verified_dependency_closure(raw, blueprint_path)
                    entries.append(
                        _entry_from_manifest(
                            manifest,
                            manifest_relative_path=manifest_relative,
                            manifest_sha256=actual_manifest_sha,
                            blueprint_relative_path=blueprint_relative,
                            blueprint_sha256=actual_blueprint_sha,
                        )
                    )

                entries.sort(key=lambda item: item.entry_key)
                entry_payloads = [item.to_dict() for item in entries]
                state = {
                    "schema": LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA,
                    "contract": LEARNED_CAPABILITY_REGISTRY_CONTRACT,
                    "source_library_revision": source_revision,
                    "source_library_state_hash": source_hash,
                    "registry_revision": _sha256_payload(entry_payloads),
                    "entries": entry_payloads,
                    "indexes": _build_indexes(entries),
                    "legacy_unindexed_paths": sorted(set(legacy_paths)),
                }
                state["state_hash"] = _state_hash(state)
                if persist:
                    self._atomic_write(state)
                else:
                    validate_learned_capability_registry_state(state)
                return state

    def synchronize(self, *, persist: bool = True) -> dict[str, Any]:
        """Rebuild the derived index only when explicit library membership changed.

        Rebuild parses Manifest JSON and exact artifact hashes only.  It performs no
        directory crawl and never parses Blueprint bodies. Read-only callers may
        derive the current index without persisting it.
        """
        return deepcopy(dict(self._synchronize_state_readonly(persist=persist)))

    def ensure_for_explicit_paths(self, paths: Iterable[str | Path]) -> dict[str, Any]:
        """Use the cached index when it already covers the caller's explicit set.

        This avoids re-reading/validating the complete Library on every retrieval.
        A changed enabled path set (promotion, disable, migration) forces one
        authoritative synchronize from the Library.  Exact selected artifact hashes
        are still rechecked at materialization time.
        """
        normalized = {Path(item).expanduser().resolve(strict=False) for item in paths}
        with self._lock:
            with self._exclusive_file_lock():
                try:
                    compiled = self._compiled_unlocked()
                except LearnedCapabilityRegistryError:
                    compiled = None
                if compiled is not None:
                    covered = {
                        (self.root / entry.blueprint_relative_path).resolve(strict=False)
                        for entry in compiled.entries.values()
                    }
                    covered.update(
                        (self.root / _stable_text(item)).resolve(strict=False)
                        for item in list(compiled.state.get("legacy_unindexed_paths", []) or [])
                        if _stable_text(item)
                    )
                    if covered == normalized and not _state_has_uncompacted_provenance(compiled.state):
                        return deepcopy(compiled.state)
        return self.synchronize()

    def snapshot(self, *, ensure_current: bool = True) -> dict[str, Any]:
        if ensure_current:
            state = self._synchronize_state_readonly(persist=True)
        else:
            with self._lock:
                with self._exclusive_file_lock():
                    compiled = self._compiled_unlocked()
            state = compiled.state if compiled is not None else _empty_state()
        return {
            "schema": LEARNED_CAPABILITY_REGISTRY_SCHEMA,
            "contract": LEARNED_CAPABILITY_REGISTRY_CONTRACT,
            "registry_revision": _stable_text(state.get("registry_revision")),
            "source_library_revision": int(state.get("source_library_revision", 0) or 0),
            "source_library_state_hash": _stable_text(state.get("source_library_state_hash")),
            "entry_count": len(list(state.get("entries", []) or [])),
            "legacy_unindexed_count": len(list(state.get("legacy_unindexed_paths", []) or [])),
            "state_hash": _stable_text(state.get("state_hash")),
            "directory_crawl": False,
            "blueprint_parse_on_query": False,
            "semantic_vector_retrieval": False,
            "dependency_graph": False,
            "cas_object_store": False,
            "package_admission": False,
            "runtime_authority": False,
            "input_authority": False,
        }

    def query(self, query: LearnedCapabilityRegistryQuery, *, ensure_current: bool = True,
              rank_semantic_terms: bool = False, persist: bool = True) -> LearnedCapabilityRegistryResult:
        if ensure_current and not persist:
            # A freshly admitted skill may not be in the on-disk index yet.
            live = self._synchronize_state_readonly(persist=False)
            compiled = _compile_registry_state(self.path, live, (0, 0))
        else:
            if ensure_current:
                self._synchronize_state_readonly(persist=True)
            compiled = None
            with self._lock:
                if self.path.is_file():
                    with self._exclusive_file_lock():
                        compiled = self._compiled_unlocked()
        if compiled is None:
            state = _empty_state()
            entries: dict[str, LearnedCapabilityRegistryEntry] = {}
            indexes: dict[str, dict[str, frozenset[str]]] = {name: {} for name in _build_indexes(())}
        else:
            state = compiled.state
            entries = compiled.entries
            indexes = compiled.indexes
        candidate_keys = set(entries)

        def restrict(index_name: str, values: Iterable[str], *, require_all: bool) -> None:
            nonlocal candidate_keys
            normalized = tuple(_stable_text(item) for item in values if _stable_text(item))
            if not normalized:
                return
            index = dict(indexes.get(index_name, {}) or {})
            sets = [set(index.get(value, []) or []) for value in normalized]
            if require_all:
                allowed = set.intersection(*sets) if sets else set()
            else:
                allowed = set.union(*sets) if sets else set()
            candidate_keys &= allowed

        restrict("capability_id", query.capability_ids, require_all=False)
        restrict("intent_family", query.intent_families, require_all=False)
        restrict("semantic_tag", query.required_semantic_tags, require_all=True)
        restrict("role_tag", query.required_role_tags, require_all=True)
        restrict("side_effect_policy", query.allowed_side_effect_policies, require_all=False)
        restrict("input_signature", query.required_input_signatures, require_all=True)
        restrict("output_signature", query.required_output_signatures, require_all=True)
        restrict("admission_state", query.allowed_admission_states, require_all=False)
        applicability_terms = _flatten_scalars(query.required_applicability)
        restrict("applicability_term", applicability_terms, require_all=True)
        intent_terms = _flatten_scalars(query.required_intent_signature)
        restrict("intent_term", intent_terms, require_all=True)
        provenance_terms = _flatten_scalars(query.required_provenance)
        restrict("provenance_term", provenance_terms, require_all=True)

        semantic_tokens: list[str] = []
        for term in query.semantic_terms:
            semantic_tokens.extend(_tokens_from_text(term))
        semantic_tokens = sorted(set(semantic_tokens))
        ranking = _authoring_terms(" ".join(semantic_tokens)) if rank_semantic_terms else set()
        if semantic_tokens and not rank_semantic_terms:
            restrict("semantic_token", semantic_tokens, require_all=True)

        matches: list[LearnedCapabilityRegistryMatch] = []
        for key in candidate_keys:
            entry = entries[key]
            score = 0
            reasons: list[str] = []
            if query.capability_ids and entry.capability_id in query.capability_ids:
                score += 1000
                reasons.append("capability_id")
            if query.intent_families and entry.intent_family in query.intent_families:
                score += 400
                reasons.append("intent_family")
            if query.required_semantic_tags:
                score += 100 * len(query.required_semantic_tags)
                reasons.append("semantic_tags")
            if query.required_role_tags:
                score += 80 * len(query.required_role_tags)
                reasons.append("role_tags")
            if query.allowed_side_effect_policies:
                score += 60
                reasons.append("side_effect_policy")
            if query.required_input_signatures:
                score += 40 * len(query.required_input_signatures)
                reasons.append("input_signatures")
            if query.required_output_signatures:
                score += 40 * len(query.required_output_signatures)
                reasons.append("output_signatures")
            if applicability_terms:
                score += 120 * len(applicability_terms)
                reasons.append("applicability")
            if intent_terms:
                score += 140 * len(intent_terms)
                reasons.append("intent_signature")
            if provenance_terms:
                score += 90 * len(provenance_terms)
                reasons.append("provenance")
            if query.allowed_admission_states:
                score += 20
                reasons.append("admission_state")
            if ranking:
                cues = (entry.display_name, entry.capability_id, entry.intent_family,
                        *entry.semantic_tags, *entry.role_tags)
                shared = ranking & _authoring_terms(" ".join((*cues, entry.description)))
                score += sum(min(len(term), 8) ** 2 for term in shared)
                if not shared:
                    continue
                if any(cue.casefold() in text.casefold() for text in query.semantic_terms for cue in cues if cue):
                    score += 100
                reasons.append("semantic_overlap")
            elif semantic_tokens and not rank_semantic_terms:
                score += 25 * len(semantic_tokens)
                reasons.append("semantic_tokens")
            matches.append(LearnedCapabilityRegistryMatch(entry=entry, score=score, reasons=tuple(reasons)))
        matches.sort(key=lambda item: (-item.score, item.entry.capability_id, item.entry.revision, item.entry.content_hash))
        return LearnedCapabilityRegistryResult(
            query_id=query.query_id,
            registry_revision=_stable_text(state.get("registry_revision")),
            matches=tuple(matches[: query.max_results]),
            legacy_unindexed_paths=tuple(_stable_text(item) for item in state.get("legacy_unindexed_paths", []) if _stable_text(item)),
        )

    def resolve_exact_entry(
        self,
        entry: LearnedCapabilityRegistryEntry,
        *,
        expected_registry_revision: str,
        expected_root: str | Path,
        expected_origin_kind: str = "",
        persist: bool = True,
    ) -> Path:
        """Reprove a retained entry against current Library-derived truth.

        A snapshot change requires fresh confirmation, even if the asset survived.
        The retained entry is an expectation, never membership/admission authority.
        """
        if self.root.resolve() != Path(expected_root).resolve():
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_ROOT_CHANGED")
        state = self._synchronize_state_readonly(persist=persist)
        if not expected_registry_revision or state.get("registry_revision") != expected_registry_revision:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_REVISION_CHANGED")
        current = next((raw for raw in state.get("entries", []) if raw.get("entry_key") == entry.entry_key), None)
        if current is None or LearnedCapabilityRegistryEntry.from_dict(current).to_dict() != entry.to_dict():
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_EXACT_ENTRY_CHANGED")
        return self.resolve_blueprint_path(entry, expected_origin_kind=expected_origin_kind)

    def resolve_blueprint_path(self, entry: LearnedCapabilityRegistryEntry, *, expected_origin_kind: str = "") -> Path:
        path, _ = self.resolve_blueprint_bundle(entry, expected_origin_kind=expected_origin_kind)
        return path

    def resolve_blueprint_bundle(self, entry: LearnedCapabilityRegistryEntry, *,
                                 expected_origin_kind: str = "") -> tuple[Path, dict[str, Any] | None]:
        path = (self.root / entry.blueprint_relative_path).resolve(strict=False)
        if not path.is_file():
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SELECTED_BLUEPRINT_MISSING")
        if _file_sha256(path) != entry.blueprint_sha256:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SELECTED_BLUEPRINT_HASH_MISMATCH")
        manifest_path = (self.root / entry.manifest_relative_path).resolve(strict=False)
        if not manifest_path.is_file() or _file_sha256(manifest_path) != entry.manifest_sha256:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SELECTED_MANIFEST_HASH_MISMATCH")
        library = self.library_repository.load()
        if not library.ok:
            raise LearnedCapabilityRegistryError(library.error_code or "LEARNED_CAPABILITY_LIBRARY_BLOCKED")
        membership = next(
            (
                raw for raw in list((library.state or {}).get("entries", []) or [])
                if _stable_text(raw.get("capability_id")) == entry.capability_id
                and _stable_text(raw.get("learned_capability_revision")) == entry.revision
            ),
            None,
        )
        if membership is None:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SELECTED_LIBRARY_MEMBERSHIP_MISSING")
        if not bool(membership.get("enabled", True)):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SELECTED_LIBRARY_MEMBERSHIP_DISABLED")
        if expected_origin_kind and membership.get("origin_kind") != expected_origin_kind:
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SELECTED_LIBRARY_ORIGIN_MISMATCH")
        if (
            _stable_text(membership.get("learned_capability_content_hash")) != entry.content_hash
            or _stable_text(membership.get("promoted_asset_sha256")) != entry.blueprint_sha256
            or _stable_text(membership.get("manifest_sha256")) != entry.manifest_sha256
        ):
            raise LearnedCapabilityRegistryError("LEARNED_CAPABILITY_REGISTRY_SELECTED_LIBRARY_MEMBERSHIP_CHANGED")
        return path, self.load_verified_dependency_closure(membership, path)


def create_default_learned_capability_registry_repository() -> LearnedCapabilityRegistryRepository:
    library = create_default_learned_behavior_library_repository()
    return LearnedCapabilityRegistryRepository(library.root, library_repository=library)


def infer_registry_repository_for_asset_paths(paths: Iterable[str | Path]) -> LearnedCapabilityRegistryRepository | None:
    normalized = tuple(Path(item).expanduser().resolve(strict=False) for item in paths)
    if not normalized:
        return None
    roots: set[Path] = set()
    for path in normalized:
        asset_ancestor: Path | None = None
        for candidate in (path.parent, *path.parents):
            if candidate.name == "assets":
                asset_ancestor = candidate
                break
        if asset_ancestor is None:
            return None
        root = asset_ancestor.parent.resolve(strict=False)
        try:
            path.relative_to(asset_ancestor)
        except ValueError:
            return None
        roots.add(root)
    if len(roots) != 1:
        return None
    root = next(iter(roots))
    library = LearnedBehaviorLibraryRepository(root)
    if not library.path.is_file():
        return None
    # Do not re-scan Library membership here.  The caller's explicit asset set is
    # compared against the cached registry coverage by ``ensure_for_explicit_paths``;
    # a mismatch triggers one authoritative rebuild.
    return LearnedCapabilityRegistryRepository(root, library_repository=library)


__all__ = [
    "LEARNED_CAPABILITY_REGISTRY_SCHEMA",
    "LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA",
    "LEARNED_CAPABILITY_REGISTRY_ENTRY_SCHEMA",
    "LEARNED_CAPABILITY_REGISTRY_QUERY_SCHEMA",
    "LEARNED_CAPABILITY_REGISTRY_RESULT_SCHEMA",
    "LEARNED_CAPABILITY_REGISTRY_CONTRACT",
    "LEARNED_CAPABILITY_REGISTRY_FILENAME",
    "LearnedCapabilityRegistryError",
    "LearnedCapabilityRegistryEntry",
    "LearnedCapabilityRegistryQuery",
    "LearnedCapabilityRegistryMatch",
    "LearnedCapabilityRegistryResult",
    "LearnedCapabilityRegistryRepository",
    "validate_learned_capability_registry_state",
    "create_default_learned_capability_registry_repository",
    "infer_registry_repository_for_asset_paths",
]
