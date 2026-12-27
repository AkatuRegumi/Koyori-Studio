from __future__ import annotations

"""BE1 bounded read-only context projection for provider-neutral Brain Embodiment.

BE1 converts already-existing Koyori read-only facts into one deterministic, bounded
context bundle for the BE0 Brain Turn Contract.  It does not invoke a model, create a
scheduler, refresh capture, query the network, mutate SceneState/CognitiveState/memory,
admit capabilities, create RuntimePlan, dispatch Runner work, or own InputService.

The projection is deliberately snapshot-oriented: callers hand BE1 detached/public
snapshots or typed values that already exist.  BE1 may compact those facts, rank them
against the current goal, reject stale/expired/oversized material, and bind the selected
facts to the BE0 request by content hash.  A later provider host may render this bounded
bundle for a model only after validating the request/projection binding.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import re
import time
import uuid
from typing import Any, Iterable, Mapping, Sequence

from automation_studio.brain_embodiment_contract import (
    BRAIN_CONTEXT_KINDS,
    BrainAuthorityFence,
    BrainContextItem,
    BrainTurnRequest,
    create_brain_context_item,
    create_brain_turn_request,
)
from automation_studio.brain_sensory_attachment import (
    BrainSensoryAttachmentBudget,
    BrainSensoryAttachmentRef,
)


BRAIN_CONTEXT_PROJECTION_CONTRACT = (
    "read_only_snapshot_only_goal_relevant_bounded_context_projection_with_freshness_"
    "provenance_content_hash_budget_and_deterministic_selection_no_provider_invocation_"
    "no_capture_refresh_no_truth_mutation_no_memory_write_no_capability_admission_no_"
    "runtimeplan_runner_input_shell_network_or_trust_authority_v0_1"
)
BRAIN_CONTEXT_SOURCE_FACT_SCHEMA = "brain_context_source_fact_v0_1"
BRAIN_CONTEXT_PROJECTION_POLICY_SCHEMA = "brain_context_projection_policy_v0_1"
BRAIN_CONTEXT_DROP_SCHEMA = "brain_context_drop_v0_1"
BRAIN_CONTEXT_PROJECTION_SCHEMA = "brain_context_projection_v0_1"

SYSTEM_OWNED_CONTEXT_KINDS = frozenset({"GOAL", "AUTHORITY", "CONSTRAINT"})
SOURCE_CONTEXT_KINDS = frozenset(BRAIN_CONTEXT_KINDS - SYSTEM_OWNED_CONTEXT_KINDS)

DEFAULT_MAX_ITEMS = 24
DEFAULT_MAX_PER_KIND = 6
DEFAULT_MAX_TOTAL_PAYLOAD_BYTES = 48 * 1024
DEFAULT_MAX_TOTAL_SUMMARY_CHARS = 16_000
MAX_SOURCE_PAYLOAD_BYTES = 12 * 1024
MAX_SOURCE_SUMMARY_CHARS = 1_500
MAX_SOURCE_PROVENANCE_REFS = 16
MAX_SOURCE_RELEVANCE_TERMS = 32
MAX_SOURCE_REF_CHARS = 512
MAX_SOURCE_SCHEMA_CHARS = 256
MAX_SOURCE_REVISION_CHARS = 256
MAX_COMPACT_STRING_CHARS = 1_200
MAX_COMPACT_LIST_ITEMS = 24
MAX_COMPACT_MAPPING_KEYS = 64
MAX_COMPACT_DEPTH = 5
MAX_CLOCK_SKEW_MS = 5_000
DEFAULT_FRESH_MAX_AGE_MS = 5 * 60 * 1000

_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_WORD_RE = re.compile(r"[a-z0-9_./:+-]+", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")

_KIND_BASE_SCORE = {
    "WORLD_STATE": 800,
    "FRESH_EVIDENCE": 850,
    "RECENT_ACTION_RESULT": 780,
    "OUTSTANDING_WORK": 760,
    "COGNITIVE_STATE": 740,
    "AVAILABLE_CAPABILITY": 620,
    "RELEVANT_MEMORY": 560,
    "HONEYCOMB_ADVICE": 500,
    "SELF_CONTEXT": 420,
    "USER_CONTEXT": 420,
}


class BrainContextProjectionError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BrainContextProjectionError("BE1_CONTEXT_VALUE_NOT_JSON_SAFE") from exc


def _hash_value(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _validate_hash(value: str, *, code: str) -> str:
    text = str(value or "").strip()
    if not _HASH_RE.fullmatch(text):
        raise BrainContextProjectionError(code)
    return text


def _text(value: Any, *, code: str, limit: int, allow_empty: bool = False) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit:
        raise BrainContextProjectionError(code)
    return text


def _positive_timestamp(value: Any, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise BrainContextProjectionError(code)
    return int(value)


def _optional_timestamp(value: Any, *, code: str) -> int:
    if value in (None, 0):
        return 0
    return _positive_timestamp(value, code=code)


def _priority(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise BrainContextProjectionError("BE1_CONTEXT_PRIORITY_INVALID")
    return int(value)


def _refs(values: Iterable[Any], *, code: str, limit: int) -> tuple[str, ...]:
    result: list[str] = []
    for value in values:
        raw = str(value or "").strip()
        if not raw:
            continue
        text = _text(raw, code=code, limit=MAX_SOURCE_REF_CHARS)
        if text not in result:
            result.append(text)
        if len(result) > limit:
            raise BrainContextProjectionError(code)
    return tuple(result)


def _detached_mapping(value: Any, *, code: str) -> dict[str, Any]:
    if hasattr(value, "to_dict") and callable(value.to_dict):
        value = value.to_dict()
    elif hasattr(value, "projection") and callable(value.projection):
        value = value.projection()
    if not isinstance(value, Mapping):
        raise BrainContextProjectionError(code)
    try:
        return json.loads(_canonical_json(dict(value)))
    except json.JSONDecodeError as exc:  # defensive; canonical JSON is produced above
        raise BrainContextProjectionError(code) from exc


def _contains_binary(value: Any) -> bool:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True
    if isinstance(value, Mapping):
        return any(_contains_binary(k) or _contains_binary(v) for k, v in value.items())
    if isinstance(value, (list, tuple, set)):
        return any(_contains_binary(item) for item in value)
    return False


def _compact_value(value: Any, *, depth: int = 0) -> Any:
    """Create a deterministic bounded metadata view without carrying raw binary objects."""
    if depth > MAX_COMPACT_DEPTH:
        return "<depth-limited>"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "<binary-omitted>"
    if value is None or isinstance(value, (bool, int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        return value
    if isinstance(value, str):
        return value if len(value) <= MAX_COMPACT_STRING_CHARS else value[: MAX_COMPACT_STRING_CHARS - 16] + "…<truncated>"
    if hasattr(value, "to_dict") and callable(value.to_dict):
        value = value.to_dict()
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for index, key in enumerate(sorted((str(k) for k in value.keys()))):
            if index >= MAX_COMPACT_MAPPING_KEYS:
                result["__omitted_keys__"] = len(value) - MAX_COMPACT_MAPPING_KEYS
                break
            raw = value.get(key) if key in value else next((v for k, v in value.items() if str(k) == key), None)
            lowered = key.lower()
            if any(token in lowered for token in ("pixel_payload", "image_bytes", "frame_bytes", "raw_frame", "bitmap_bytes")):
                result[key] = "<raw-visual-payload-omitted>"
            else:
                result[key] = _compact_value(raw, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        items = list(value)
        compacted = [_compact_value(item, depth=depth + 1) for item in items[:MAX_COMPACT_LIST_ITEMS]]
        if len(items) > MAX_COMPACT_LIST_ITEMS:
            compacted.append({"__omitted_items__": len(items) - MAX_COMPACT_LIST_ITEMS})
        return compacted
    return str(value)[:MAX_COMPACT_STRING_CHARS]


def _semantic_terms(*values: Any) -> tuple[str, ...]:
    terms: set[str] = set()
    for value in values:
        text = str(value or "").lower()
        for token in _WORD_RE.findall(text):
            if len(token) >= 2:
                terms.add(token)
        for block in _CJK_RE.findall(text):
            if len(block) == 1:
                terms.add(block)
            else:
                terms.update(block[i : i + 2] for i in range(len(block) - 1))
    return tuple(sorted(terms))


def _freshness_rank(value: str) -> int:
    return {"FRESH": 3, "UNKNOWN": 2, "NOT_APPLICABLE": 1, "STALE": 0}.get(value, -1)


@dataclass(frozen=True, slots=True)
class BrainContextSourceFact:
    kind: str
    ref: str
    source_schema: str
    summary: str
    observed_at_ms: int
    expires_at_ms: int
    freshness: str
    priority: int
    required: bool
    source_revision: str
    source_content_hash: str
    projection_content_hash: str
    payload_json: str
    provenance_refs: tuple[str, ...] = ()
    relevance_terms: tuple[str, ...] = ()
    schema: str = BRAIN_CONTEXT_SOURCE_FACT_SCHEMA

    @property
    def payload(self) -> dict[str, Any]:
        value = json.loads(self.payload_json)
        return dict(value) if isinstance(value, Mapping) else {}

    @property
    def payload_bytes(self) -> int:
        return len(self.payload_json.encode("utf-8"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "kind": self.kind,
            "ref": self.ref,
            "source_schema": self.source_schema,
            "summary": self.summary,
            "observed_at_ms": self.observed_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "freshness": self.freshness,
            "priority": self.priority,
            "required": self.required,
            "source_revision": self.source_revision,
            "source_content_hash": self.source_content_hash,
            "projection_content_hash": self.projection_content_hash,
            "payload": self.payload,
            "payload_bytes": self.payload_bytes,
            "provenance_refs": list(self.provenance_refs),
            "relevance_terms": list(self.relevance_terms),
            "snapshot_only": True,
            "local_truth_mutated": False,
            "execution_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BrainContextProjectionPolicy:
    max_items: int = DEFAULT_MAX_ITEMS
    max_per_kind: int = DEFAULT_MAX_PER_KIND
    max_total_payload_bytes: int = DEFAULT_MAX_TOTAL_PAYLOAD_BYTES
    max_total_summary_chars: int = DEFAULT_MAX_TOTAL_SUMMARY_CHARS
    fresh_max_age_ms: int = DEFAULT_FRESH_MAX_AGE_MS
    include_stale: bool = False
    schema: str = BRAIN_CONTEXT_PROJECTION_POLICY_SCHEMA

    def __post_init__(self) -> None:
        if not 3 <= int(self.max_items) <= 96:
            raise BrainContextProjectionError("BE1_POLICY_MAX_ITEMS_INVALID")
        if not 1 <= int(self.max_per_kind) <= 32:
            raise BrainContextProjectionError("BE1_POLICY_MAX_PER_KIND_INVALID")
        if not 4 * 1024 <= int(self.max_total_payload_bytes) <= 512 * 1024:
            raise BrainContextProjectionError("BE1_POLICY_PAYLOAD_BUDGET_INVALID")
        if not 1_000 <= int(self.max_total_summary_chars) <= 128_000:
            raise BrainContextProjectionError("BE1_POLICY_SUMMARY_BUDGET_INVALID")
        if not 1_000 <= int(self.fresh_max_age_ms) <= 24 * 60 * 60 * 1000:
            raise BrainContextProjectionError("BE1_POLICY_FRESH_MAX_AGE_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "max_items": int(self.max_items),
            "max_per_kind": int(self.max_per_kind),
            "max_total_payload_bytes": int(self.max_total_payload_bytes),
            "max_total_summary_chars": int(self.max_total_summary_chars),
            "fresh_max_age_ms": int(self.fresh_max_age_ms),
            "include_stale": bool(self.include_stale),
        }


@dataclass(frozen=True, slots=True)
class BrainContextDrop:
    ref: str
    kind: str
    reason: str
    schema: str = BRAIN_CONTEXT_DROP_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {"schema": self.schema, "ref": self.ref, "kind": self.kind, "reason": self.reason}


@dataclass(frozen=True, slots=True)
class BrainContextProjectedFact:
    source: BrainContextSourceFact
    effective_freshness: str
    relevance_score: int
    selection_score: int

    def to_context_item(self) -> BrainContextItem:
        return create_brain_context_item(
            kind=self.source.kind,
            ref=self.source.ref,
            source_schema=self.source.source_schema,
            content_hash=self.source.projection_content_hash,
            freshness=self.effective_freshness,
            summary=self.source.summary,
            created_at_ms=self.source.observed_at_ms,
            expires_at_ms=self.source.expires_at_ms,
            provenance_refs=self.source.provenance_refs,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = self.source.to_dict()
        payload.update(
            {
                "effective_freshness": self.effective_freshness,
                "relevance_score": self.relevance_score,
                "selection_score": self.selection_score,
                "selected": True,
            }
        )
        return payload


@dataclass(frozen=True, slots=True)
class BrainContextProjection:
    projection_id: str
    goal_ref: str
    goal_summary: str
    generated_at_ms: int
    selected: tuple[BrainContextProjectedFact, ...]
    dropped: tuple[BrainContextDrop, ...]
    policy: BrainContextProjectionPolicy
    projection_digest: str
    total_payload_bytes: int
    total_summary_chars: int
    schema: str = BRAIN_CONTEXT_PROJECTION_SCHEMA
    contract: str = BRAIN_CONTEXT_PROJECTION_CONTRACT

    @property
    def context_items(self) -> tuple[BrainContextItem, ...]:
        return tuple(item.to_context_item() for item in self.selected)

    def build_turn_request(
        self,
        *,
        session_id: str,
        constraints: Sequence[str] = (),
        sensory_attachments: Sequence[BrainSensoryAttachmentRef] = (),
        sensory_attachment_budget: BrainSensoryAttachmentBudget | None = None,
        turn_id: str | None = None,
        request_id: str | None = None,
        ttl_ms: int = 30_000,
    ) -> BrainTurnRequest:
        request = create_brain_turn_request(
            session_id=session_id,
            goal_ref=self.goal_ref,
            goal_summary=self.goal_summary,
            context_items=self.context_items,
            constraints=constraints,
            sensory_attachments=sensory_attachments,
            sensory_attachment_budget=sensory_attachment_budget,
            turn_id=turn_id,
            request_id=request_id,
            created_at_ms=self.generated_at_ms,
            ttl_ms=ttl_ms,
        )
        validate_projection_request_binding(self, request)
        return request

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "projection_id": self.projection_id,
            "goal_ref": self.goal_ref,
            "goal_summary": self.goal_summary,
            "generated_at_ms": self.generated_at_ms,
            "selected": [item.to_dict() for item in self.selected],
            "context_items": [item.to_dict() for item in self.context_items],
            "dropped": [item.to_dict() for item in self.dropped],
            "policy": self.policy.to_dict(),
            "projection_digest": self.projection_digest,
            "selected_count": len(self.selected),
            "dropped_count": len(self.dropped),
            "total_payload_bytes": self.total_payload_bytes,
            "total_summary_chars": self.total_summary_chars,
            "snapshot_only": True,
            "provider_invoked": False,
            "capture_refreshed": False,
            "source_store_mutated": False,
            "scene_state_mutated": False,
            "cognitive_state_mutated": False,
            "memory_mutated": False,
            "capability_admitted": False,
            "runtime_plan_created": False,
            "runner_dispatched": False,
            "input_authority": False,
            "network_authority": False,
            "trust_authority": False,
        }


def create_brain_context_source_fact(
    *,
    kind: str,
    ref: str,
    source_schema: str,
    payload: Mapping[str, Any],
    summary: str,
    observed_at_ms: int,
    expires_at_ms: int = 0,
    freshness: str = "UNKNOWN",
    priority: int = 50,
    required: bool = False,
    source_revision: str = "",
    source_content_hash: str = "",
    provenance_refs: Sequence[str] = (),
    relevance_terms: Sequence[str] = (),
) -> BrainContextSourceFact:
    normalized_kind = _text(kind, code="BE1_CONTEXT_KIND_INVALID", limit=64)
    if normalized_kind not in SOURCE_CONTEXT_KINDS:
        if normalized_kind in SYSTEM_OWNED_CONTEXT_KINDS:
            raise BrainContextProjectionError("BE1_SYSTEM_CONTEXT_KIND_CALLER_OWNERSHIP_FORBIDDEN")
        raise BrainContextProjectionError("BE1_CONTEXT_KIND_UNSUPPORTED")
    normalized_freshness = _text(freshness, code="BE1_CONTEXT_FRESHNESS_INVALID", limit=32)
    if normalized_freshness not in {"FRESH", "STALE", "UNKNOWN", "NOT_APPLICABLE"}:
        raise BrainContextProjectionError("BE1_CONTEXT_FRESHNESS_UNSUPPORTED")
    observed = _positive_timestamp(observed_at_ms, code="BE1_CONTEXT_OBSERVED_AT_INVALID")
    expires = _optional_timestamp(expires_at_ms, code="BE1_CONTEXT_EXPIRES_AT_INVALID")
    if expires and expires <= observed:
        raise BrainContextProjectionError("BE1_CONTEXT_EXPIRY_INVALID")
    if _contains_binary(payload):
        raise BrainContextProjectionError("BE1_BINARY_CONTEXT_PAYLOAD_FORBIDDEN")
    detached = _detached_mapping(payload, code="BE1_CONTEXT_PAYLOAD_INVALID")
    payload_json = _canonical_json(detached)
    payload_bytes = len(payload_json.encode("utf-8"))
    if payload_bytes > MAX_SOURCE_PAYLOAD_BYTES:
        raise BrainContextProjectionError("BE1_CONTEXT_PAYLOAD_TOO_LARGE")
    projection_hash = _hash_value(detached)
    source_hash = _validate_hash(source_content_hash, code="BE1_SOURCE_CONTENT_HASH_INVALID") if source_content_hash else projection_hash
    normalized_terms = _refs(relevance_terms, code="BE1_CONTEXT_RELEVANCE_TERM_INVALID", limit=MAX_SOURCE_RELEVANCE_TERMS)
    return BrainContextSourceFact(
        kind=normalized_kind,
        ref=_text(ref, code="BE1_CONTEXT_REF_INVALID", limit=MAX_SOURCE_REF_CHARS),
        source_schema=_text(source_schema, code="BE1_CONTEXT_SOURCE_SCHEMA_INVALID", limit=MAX_SOURCE_SCHEMA_CHARS),
        summary=_text(summary, code="BE1_CONTEXT_SUMMARY_INVALID", limit=MAX_SOURCE_SUMMARY_CHARS),
        observed_at_ms=observed,
        expires_at_ms=expires,
        freshness=normalized_freshness,
        priority=_priority(priority),
        required=bool(required),
        source_revision=_text(source_revision, code="BE1_SOURCE_REVISION_INVALID", limit=MAX_SOURCE_REVISION_CHARS, allow_empty=True),
        source_content_hash=source_hash,
        projection_content_hash=projection_hash,
        payload_json=payload_json,
        provenance_refs=_refs(provenance_refs, code="BE1_CONTEXT_PROVENANCE_REF_INVALID", limit=MAX_SOURCE_PROVENANCE_REFS),
        relevance_terms=normalized_terms,
    )


def _system_fact(
    *,
    kind: str,
    ref: str,
    payload: Mapping[str, Any],
    summary: str,
    now_ms: int,
) -> BrainContextSourceFact:
    detached = _detached_mapping(payload, code="BE1_SYSTEM_CONTEXT_PAYLOAD_INVALID")
    payload_json = _canonical_json(detached)
    projection_hash = _hash_value(detached)
    return BrainContextSourceFact(
        kind=kind,
        ref=ref,
        source_schema=f"brain_{kind.lower()}_context_v0_1",
        summary=summary,
        observed_at_ms=now_ms,
        expires_at_ms=0,
        freshness="NOT_APPLICABLE",
        priority=100,
        required=True,
        source_revision="",
        source_content_hash=projection_hash,
        projection_content_hash=projection_hash,
        payload_json=payload_json,
        provenance_refs=(),
        relevance_terms=(),
    )


def _effective_freshness(fact: BrainContextSourceFact, *, now_ms: int, policy: BrainContextProjectionPolicy) -> tuple[str, str]:
    if fact.observed_at_ms > now_ms + MAX_CLOCK_SKEW_MS:
        return fact.freshness, "FUTURE_SOURCE_TIME"
    if fact.expires_at_ms and now_ms >= fact.expires_at_ms:
        # Explicitly downgraded history keeps its original expiry. It can be
        # presented as STALE, never reused as current FRESH evidence.
        if policy.include_stale and fact.freshness == "STALE":
            return "STALE", ""
        return "STALE", "EXPIRED"
    freshness = fact.freshness
    if freshness == "FRESH" and now_ms - fact.observed_at_ms > policy.fresh_max_age_ms:
        freshness = "STALE"
    if freshness == "STALE" and not policy.include_stale:
        return freshness, "STALE_EXCLUDED"
    return freshness, ""


def _goal_relevance(goal_terms: set[str], fact: BrainContextSourceFact) -> int:
    if not goal_terms:
        return 0
    candidate_terms = set(fact.relevance_terms)
    candidate_terms.update(_semantic_terms(fact.summary, fact.ref, fact.source_schema, fact.payload_json))
    overlap = len(goal_terms & candidate_terms)
    return min(1000, int(round(1000.0 * overlap / max(1, len(goal_terms)))))


def _selection_score(fact: BrainContextSourceFact, *, relevance: int, freshness: str, now_ms: int) -> int:
    age_ms = max(0, now_ms - fact.observed_at_ms)
    recency = max(0, 300 - min(300, age_ms // 1000))
    return (
        (1_000_000 if fact.required else 0)
        + fact.priority * 1_000
        + _KIND_BASE_SCORE.get(fact.kind, 0)
        + relevance * 10
        + _freshness_rank(freshness) * 200
        + int(recency)
    )


def _projection_digest(selected: Sequence[BrainContextProjectedFact]) -> str:
    return _hash_value(
        [
            {
                "kind": item.source.kind,
                "ref": item.source.ref,
                "projection_content_hash": item.source.projection_content_hash,
                "source_content_hash": item.source.source_content_hash,
                "effective_freshness": item.effective_freshness,
            }
            for item in selected
        ]
    )


def project_brain_context(
    *,
    goal_ref: str,
    goal_summary: str,
    source_facts: Sequence[BrainContextSourceFact] = (),
    constraints: Sequence[str] = (),
    policy: BrainContextProjectionPolicy | None = None,
    now_ms: int | None = None,
    projection_id: str | None = None,
) -> BrainContextProjection:
    policy = policy or BrainContextProjectionPolicy()
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    _positive_timestamp(now, code="BE1_PROJECTION_TIME_INVALID")
    normalized_goal_ref = _text(goal_ref, code="BE1_GOAL_REF_INVALID", limit=MAX_SOURCE_REF_CHARS)
    normalized_goal_summary = _text(goal_summary, code="BE1_GOAL_SUMMARY_INVALID", limit=4_000)
    normalized_constraints = tuple(
        dict.fromkeys(_text(item, code="BE1_CONSTRAINT_INVALID", limit=1_000) for item in constraints)
    )

    system_facts = [
        _system_fact(
            kind="GOAL",
            ref=normalized_goal_ref,
            payload={"goal_ref": normalized_goal_ref, "goal_summary": normalized_goal_summary},
            summary=normalized_goal_summary,
            now_ms=now,
        ),
        _system_fact(
            kind="AUTHORITY",
            ref="brain.authority.local-body-fence",
            payload=BrainAuthorityFence().to_dict(),
            summary="Brain output is advisory only; local admission and the canonical product path remain required.",
            now_ms=now,
        ),
    ]
    if normalized_constraints:
        system_facts.append(
            _system_fact(
                kind="CONSTRAINT",
                ref="brain.constraints.current-turn",
                payload={"constraints": list(normalized_constraints)},
                summary="Current turn constraints: " + "; ".join(normalized_constraints),
                now_ms=now,
            )
        )

    for fact in source_facts:
        if not isinstance(fact, BrainContextSourceFact):
            raise BrainContextProjectionError("BE1_SOURCE_FACT_TYPE_INVALID")
        if fact.kind in SYSTEM_OWNED_CONTEXT_KINDS:
            raise BrainContextProjectionError("BE1_SYSTEM_CONTEXT_KIND_CALLER_OWNERSHIP_FORBIDDEN")

    drops: list[BrainContextDrop] = []
    deduped: dict[tuple[str, str], BrainContextSourceFact] = {}
    for fact in source_facts:
        key = (fact.kind, fact.ref)
        current = deduped.get(key)
        if current is None:
            deduped[key] = fact
            continue
        winner = max(
            (current, fact),
            key=lambda item: (item.observed_at_ms, item.priority, item.projection_content_hash),
        )
        loser = fact if winner is current else current
        deduped[key] = winner
        drops.append(BrainContextDrop(ref=loser.ref, kind=loser.kind, reason="DUPLICATE_LOWER_RANK"))

    goal_terms = set(_semantic_terms(normalized_goal_ref, normalized_goal_summary))
    ranked: list[BrainContextProjectedFact] = []
    for fact in deduped.values():
        freshness, rejected = _effective_freshness(fact, now_ms=now, policy=policy)
        if rejected:
            drops.append(BrainContextDrop(ref=fact.ref, kind=fact.kind, reason=rejected))
            continue
        relevance = _goal_relevance(goal_terms, fact)
        ranked.append(
            BrainContextProjectedFact(
                source=fact,
                effective_freshness=freshness,
                relevance_score=relevance,
                selection_score=_selection_score(fact, relevance=relevance, freshness=freshness, now_ms=now),
            )
        )
    ranked.sort(
        key=lambda item: (
            -item.selection_score,
            -item.source.observed_at_ms,
            item.source.kind,
            item.source.ref,
            item.source.projection_content_hash,
        )
    )

    selected: list[BrainContextProjectedFact] = []
    total_bytes = 0
    total_summary = 0
    kind_counts: dict[str, int] = {}

    def consider(item: BrainContextProjectedFact, *, mandatory_system: bool = False) -> None:
        nonlocal total_bytes, total_summary
        source = item.source
        mandatory = mandatory_system or source.required
        if len(selected) >= policy.max_items:
            if mandatory:
                raise BrainContextProjectionError("BE1_REQUIRED_CONTEXT_EXCEEDS_ITEM_BUDGET")
            drops.append(BrainContextDrop(ref=source.ref, kind=source.kind, reason="ITEM_COUNT_BUDGET"))
            return
        if kind_counts.get(source.kind, 0) >= policy.max_per_kind:
            if mandatory:
                raise BrainContextProjectionError("BE1_REQUIRED_CONTEXT_EXCEEDS_KIND_QUOTA")
            drops.append(BrainContextDrop(ref=source.ref, kind=source.kind, reason="KIND_QUOTA"))
            return
        next_bytes = total_bytes + source.payload_bytes
        next_summary = total_summary + len(source.summary)
        if next_bytes > policy.max_total_payload_bytes:
            if mandatory_system or source.required:
                raise BrainContextProjectionError("BE1_REQUIRED_CONTEXT_EXCEEDS_PAYLOAD_BUDGET")
            drops.append(BrainContextDrop(ref=source.ref, kind=source.kind, reason="PAYLOAD_BUDGET"))
            return
        if next_summary > policy.max_total_summary_chars:
            if mandatory_system or source.required:
                raise BrainContextProjectionError("BE1_REQUIRED_CONTEXT_EXCEEDS_SUMMARY_BUDGET")
            drops.append(BrainContextDrop(ref=source.ref, kind=source.kind, reason="SUMMARY_BUDGET"))
            return
        selected.append(item)
        total_bytes = next_bytes
        total_summary = next_summary
        kind_counts[source.kind] = kind_counts.get(source.kind, 0) + 1

    for fact in system_facts:
        consider(
            BrainContextProjectedFact(
                source=fact,
                effective_freshness="NOT_APPLICABLE",
                relevance_score=1000,
                selection_score=2_000_000,
            ),
            mandatory_system=True,
        )
    for item in ranked:
        consider(item)

    projection = BrainContextProjection(
        projection_id=_text(
            projection_id or f"brain.context.projection.{uuid.uuid4().hex}",
            code="BE1_PROJECTION_ID_INVALID",
            limit=MAX_SOURCE_REF_CHARS,
        ),
        goal_ref=normalized_goal_ref,
        goal_summary=normalized_goal_summary,
        generated_at_ms=now,
        selected=tuple(selected),
        dropped=tuple(drops),
        policy=policy,
        projection_digest=_projection_digest(selected),
        total_payload_bytes=total_bytes,
        total_summary_chars=total_summary,
    )
    return projection


def validate_projection_request_binding(projection: BrainContextProjection, request: BrainTurnRequest) -> None:
    if not isinstance(projection, BrainContextProjection) or not isinstance(request, BrainTurnRequest):
        raise BrainContextProjectionError("BE1_REQUEST_BINDING_TYPE_INVALID")
    if request.goal_ref != projection.goal_ref or request.goal_summary != projection.goal_summary:
        raise BrainContextProjectionError("BE1_REQUEST_GOAL_BINDING_MISMATCH")
    projected_items = [item.to_dict() for item in projection.context_items]
    request_items = [item.to_dict() for item in request.context_items]
    if projected_items != request_items:
        raise BrainContextProjectionError("BE1_REQUEST_CONTEXT_BINDING_MISMATCH")
    for selected, request_item in zip(projection.selected, request.context_items):
        if selected.source.projection_content_hash != request_item.content_hash:
            raise BrainContextProjectionError("BE1_REQUEST_CONTENT_HASH_BINDING_MISMATCH")


def _schema_of(payload: Mapping[str, Any], fallback: str) -> str:
    return str(payload.get("schema", "") or fallback).strip()[:MAX_SOURCE_SCHEMA_CHARS]


def _selected_mapping(payload: Mapping[str, Any], keys: Sequence[str]) -> dict[str, Any]:
    return {key: _compact_value(payload[key]) for key in keys if key in payload}


def brain_source_facts_from_resident_context(value: Any, *, now_ms: int | None = None) -> tuple[BrainContextSourceFact, ...]:
    """Adapt an already-existing Resident context sample/current snapshot without refreshing capture."""
    outer = _detached_mapping(value, code="BE1_RESIDENT_CONTEXT_INVALID")
    if "sample" in outer and isinstance(outer.get("sample"), Mapping):
        sample = dict(outer["sample"])
    else:
        sample = outer
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    sampled_at = int(sample.get("sampled_at_ms", 0) or now)
    if sampled_at <= 0:
        sampled_at = now
    projection = dict(sample.get("projection", {}) or {}) if isinstance(sample.get("projection"), Mapping) else {}
    observation = dict(sample.get("observation", {}) or {}) if isinstance(sample.get("observation"), Mapping) else {}
    facts: list[BrainContextSourceFact] = []

    if projection:
        world_payload = _selected_mapping(
            projection,
            (
                "state", "why", "intent", "action", "active_run_id", "active_request_id",
                "active_request_kind", "observation_mode", "observation_count", "capture_profile",
                "capture_backend_id", "capture_source_kind", "canonical_safety_state", "quarantined",
                "warnings", "updated_at_ms", "revision_signature",
            ),
        )
        state = str(projection.get("state", "") or "unknown")
        facts.append(
            create_brain_context_source_fact(
                kind="WORLD_STATE",
                ref=str(sample.get("sample_id", "") or f"resident.world.{sampled_at}"),
                source_schema=_schema_of(projection, "resident_state_projection_v0_1"),
                payload=world_payload,
                summary=f"Resident world state is {state}; this is a detached read-only product projection.",
                observed_at_ms=sampled_at,
                expires_at_ms=sampled_at + 30_000,
                freshness="FRESH",
                priority=90,
                source_revision=str(projection.get("revision_signature", "") or ""),
                provenance_refs=tuple(
                    str(item) for item in (
                        projection.get("active_run_id", ""), projection.get("active_request_id", "")
                    ) if str(item or "").strip()
                ),
                relevance_terms=(state, str(projection.get("active_request_kind", "") or "")),
            )
        )
        if projection.get("active_run_id") or projection.get("active_request_id"):
            work_payload = _selected_mapping(
                projection,
                ("active_run_id", "active_request_id", "active_request_kind", "intent", "action", "canonical_safety_state"),
            )
            facts.append(
                create_brain_context_source_fact(
                    kind="OUTSTANDING_WORK",
                    ref=f"resident.work:{projection.get('active_request_id') or projection.get('active_run_id')}",
                    source_schema=_schema_of(projection, "resident_state_projection_v0_1"),
                    payload=work_payload,
                    summary="Resident has active work that remains in the canonical product lifecycle.",
                    observed_at_ms=sampled_at,
                    expires_at_ms=sampled_at + 30_000,
                    freshness="FRESH",
                    priority=92,
                    provenance_refs=tuple(
                        str(item) for item in (
                            projection.get("active_request_id", ""), projection.get("active_run_id", "")
                        ) if str(item or "").strip()
                    ),
                    relevance_terms=(str(projection.get("active_request_kind", "") or ""),),
                )
            )

    if observation:
        compact_observation = _compact_value(observation)
        if not isinstance(compact_observation, Mapping):
            compact_observation = {"value": compact_observation}
        frame_ref = str(observation.get("frame_id", "") or sample.get("sample_id", "") or f"resident.observation.{sampled_at}")
        facts.append(
            create_brain_context_source_fact(
                kind="FRESH_EVIDENCE",
                ref=frame_ref,
                source_schema=_schema_of(observation, "resident_observation_v0_1"),
                payload=dict(compact_observation),
                summary="Recent Resident observation metadata is available; raw pixels are not carried by BE1.",
                observed_at_ms=sampled_at,
                expires_at_ms=sampled_at + 15_000,
                freshness="FRESH",
                priority=95,
                provenance_refs=(frame_ref,),
                relevance_terms=_semantic_terms(observation.get("source_kind", ""), observation.get("window_title", "")),
            )
        )
    return tuple(facts)


def brain_source_fact_from_cognitive_state(value: Any, *, now_ms: int | None = None) -> BrainContextSourceFact:
    payload = _detached_mapping(value, code="BE1_COGNITIVE_STATE_INVALID")
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    observed = int(payload.get("updated_at_ms", 0) or now)
    if observed <= 0:
        observed = now
    compact = _selected_mapping(
        payload,
        (
            "cognitive_state_id", "goal_ref", "root_request_id", "state_revision", "cycle_id",
            "beliefs", "evidence_refs", "hypotheses", "open_questions", "capability_candidates",
            "plan_candidates", "rejected_candidates", "uncertainties", "contradictions",
            "active_investigation", "confidence_summary", "budget", "content_hash",
        ),
    )
    state_id = str(payload.get("cognitive_state_id", "") or f"cognitive.state.{observed}")
    return create_brain_context_source_fact(
        kind="COGNITIVE_STATE",
        ref=state_id,
        source_schema=_schema_of(payload, "cognitive_state_v0_1"),
        payload=compact,
        summary=(
            f"Current CognitiveState revision {payload.get('state_revision', 0)} cycle {payload.get('cycle_id', 0)} "
            f"with {len(list(payload.get('open_questions', []) or []))} open questions and "
            f"{len(list(payload.get('uncertainties', []) or []))} uncertainties."
        ),
        observed_at_ms=observed,
        freshness="FRESH",
        priority=88,
        source_revision=str(payload.get("state_revision", "") or ""),
        source_content_hash=str(payload.get("content_hash", "") or ""),
        provenance_refs=tuple(str(item) for item in list(payload.get("evidence_refs", []) or [])[:MAX_SOURCE_PROVENANCE_REFS]),
        relevance_terms=(str(payload.get("goal_ref", "") or ""),),
    )



def brain_source_facts_from_user_memory_snapshot(value: Any, *, now_ms: int | None = None) -> tuple[BrainContextSourceFact, ...]:
    """Project detached, explicitly admitted UserMemory facts into BE1.

    This adapter is read-only.  It accepts the PM1 snapshot object or an equivalent
    detached mapping and never opens or mutates the UserMemory repository.
    """
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    if isinstance(value, Mapping):
        scope_id = str(value.get("user_scope_id", "") or "")
        repository_revision = int(value.get("repository_revision", value.get("revision", 0)) or 0)
        state_hash = str(value.get("state_hash", "") or "")
        raw_facts = list(value.get("facts", []) or [])
    else:
        scope_id = str(getattr(value, "user_scope_id", "") or "")
        repository_revision = int(getattr(value, "repository_revision", 0) or 0)
        state_hash = str(getattr(value, "state_hash", "") or "")
        raw_facts = list(getattr(value, "facts", ()) or ())
    if not scope_id:
        raise BrainContextProjectionError("BE1_USER_MEMORY_SCOPE_REQUIRED")

    facts: list[BrainContextSourceFact] = []
    for index, raw in enumerate(raw_facts[:32]):
        if not isinstance(raw, Mapping):
            continue
        item = dict(raw)
        if str(item.get("status", "active") or "active") != "active":
            continue
        fact_id = str(item.get("fact_id", "") or f"user.memory.{index}")
        category = str(item.get("category", "") or "")
        predicate = str(item.get("predicate", "") or "")
        compact_value = _compact_value(item.get("value"))
        payload = {
            "user_scope_id": scope_id,
            "fact_id": fact_id,
            "category": category,
            "predicate": predicate,
            "value": compact_value,
            "privacy_class": str(item.get("privacy_class", "") or ""),
            "retention_policy": str(item.get("retention_policy", "") or ""),
            "fact_revision": int(item.get("revision", 0) or 0),
            "explicitly_admitted": True,
        }
        value_text = _canonical_json(compact_value)
        if len(value_text) > 400:
            value_text = value_text[:397] + "..."
        facts.append(
            create_brain_context_source_fact(
                kind="USER_CONTEXT",
                ref=f"user.memory:{scope_id}:{fact_id}",
                source_schema=str(item.get("schema", "") or "user_memory_fact_v0_1"),
                payload=payload,
                summary=f"Approved user memory [{category}/{predicate}]: {value_text}",
                observed_at_ms=now,
                freshness="NOT_APPLICABLE",
                priority=max(60, 86 - index),
                source_revision=str(repository_revision),
                source_content_hash=str(item.get("content_hash", "") or state_hash),
                provenance_refs=tuple(
                    str(ref)
                    for ref in list(dict(item.get("provenance", {}) or {}).get("evidence_refs", []) or [])[:MAX_SOURCE_PROVENANCE_REFS]
                    if str(ref or "").strip()
                ),
                relevance_terms=tuple(
                    term
                    for term in (scope_id, fact_id, category, predicate)
                    if str(term or "").strip()
                ),
            )
        )
    return tuple(facts)

def brain_source_facts_from_strategy_memory_snapshot(value: Any, *, now_ms: int | None = None) -> tuple[BrainContextSourceFact, ...]:
    snapshot = _detached_mapping(value, code="BE1_STRATEGY_MEMORY_SNAPSHOT_INVALID")
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    facts: list[BrainContextSourceFact] = []
    for index, raw in enumerate(list(snapshot.get("performance", []) or [])):
        if not isinstance(raw, Mapping):
            continue
        item = dict(raw)
        payload = _selected_mapping(
            item,
            (
                "performance_key", "memory_scope_id", "strategy_set_revision", "goal_signature_id",
                "environment_context_signature_id", "strategy_id", "verified_successes", "verified_failures",
                "verified_episode_count", "reliability", "recent_reliability", "recent_successes", "recent_failures",
                "average_duration_ms", "p95_duration_ms", "optimization_state", "current_success_streak",
                "current_failure_streak", "last_optimization_transition",
            ),
        )
        strategy_id = str(item.get("strategy_id", "") or f"strategy.{index}")
        reliability = float(item.get("reliability", 0.0) or 0.0)
        priority = max(35, min(80, 45 + int(round(reliability * 30))))
        facts.append(
            create_brain_context_source_fact(
                kind="RELEVANT_MEMORY",
                ref=str(item.get("performance_key", "") or f"strategy.memory:{strategy_id}:{index}"),
                source_schema=str(item.get("schema", "") or "strategy_performance_v0_1"),
                payload=payload,
                summary=(
                    f"Verified strategy memory for {strategy_id}: reliability={reliability:.3f}, "
                    f"episodes={int(item.get('verified_episode_count', 0) or 0)}."
                ),
                observed_at_ms=now,
                freshness="NOT_APPLICABLE",
                priority=priority,
                source_revision=str(snapshot.get("revision", "") or ""),
                source_content_hash=str(snapshot.get("snapshot_hash", "") or ""),
                provenance_refs=(str(snapshot.get("snapshot_id", "") or ""),) if snapshot.get("snapshot_id") else (),
                relevance_terms=(
                    strategy_id,
                    str(item.get("goal_signature_id", "") or ""),
                    str(item.get("environment_context_signature_id", "") or ""),
                    str(item.get("memory_scope_id", "") or ""),
                ),
            )
        )
    return tuple(facts)


def brain_source_facts_from_capability_result(value: Any, *, now_ms: int | None = None) -> tuple[BrainContextSourceFact, ...]:
    result = _detached_mapping(value, code="BE1_CAPABILITY_RESULT_INVALID")
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    facts: list[BrainContextSourceFact] = []
    for index, raw_match in enumerate(list(result.get("matches", []) or [])):
        if not isinstance(raw_match, Mapping):
            continue
        match = dict(raw_match)
        entry = dict(match.get("entry", {}) or {}) if isinstance(match.get("entry"), Mapping) else {}
        if not entry:
            continue
        payload = _selected_mapping(
            entry,
            (
                "entry_key", "capability_id", "revision", "content_hash", "intent_family", "intent_signature",
                "effect_signature", "applicability", "admission_state", "display_name", "description",
                "semantic_tags", "role_tags", "side_effect_policy", "input_signatures", "output_signatures",
            ),
        )
        payload["query_score"] = int(match.get("score", 0) or 0)
        payload["query_reasons"] = _compact_value(list(match.get("reasons", []) or []))
        capability_id = str(entry.get("capability_id", "") or f"capability.{index}")
        ref = str(entry.get("entry_key", "") or f"capability:{capability_id}:{entry.get('revision', index)}")
        facts.append(
            create_brain_context_source_fact(
                kind="AVAILABLE_CAPABILITY",
                ref=ref,
                source_schema=str(entry.get("schema", "") or "learned_capability_registry_entry_v0_1"),
                payload=payload,
                summary=(
                    f"Available admitted capability {entry.get('display_name') or capability_id} "
                    f"for intent family {entry.get('intent_family') or 'unspecified'}."
                ),
                observed_at_ms=now,
                freshness="NOT_APPLICABLE",
                priority=max(45, min(85, 55 + int(match.get("score", 0) or 0) // 100)),
                source_revision=str(entry.get("revision", "") or result.get("registry_revision", "") or ""),
                source_content_hash=str(entry.get("content_hash", "") or ""),
                provenance_refs=tuple(
                    str(v) for v in (
                        entry.get("manifest_sha256", ""), entry.get("blueprint_sha256", "")
                    ) if str(v or "").strip()
                ),
                relevance_terms=tuple(
                    str(v) for v in (
                        capability_id,
                        entry.get("display_name", ""),
                        entry.get("description", ""),
                        entry.get("intent_family", ""),
                        *list(entry.get("semantic_tags", []) or []),
                        *list(entry.get("role_tags", []) or []),
                    ) if str(v or "").strip()
                ),
            )
        )
    return tuple(facts)


def brain_source_facts_from_honeycomb_advice(values: Sequence[Any], *, now_ms: int | None = None) -> tuple[BrainContextSourceFact, ...]:
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    facts: list[BrainContextSourceFact] = []
    for index, value in enumerate(values):
        payload = _detached_mapping(value, code="BE1_HONEYCOMB_ADVICE_INVALID")
        compact = _compact_value(payload)
        if not isinstance(compact, Mapping):
            compact = {"value": compact}
        ref = str(
            payload.get("advisory_id", "")
            or payload.get("contribution_id", "")
            or payload.get("message_id", "")
            or f"honeycomb.advice.{index}"
        )
        summary = str(payload.get("summary", "") or payload.get("rationale", "") or "Honeycomb advisory candidate.")
        facts.append(
            create_brain_context_source_fact(
                kind="HONEYCOMB_ADVICE",
                ref=ref,
                source_schema=_schema_of(payload, "honeycomb_advisory_v0_1"),
                payload=dict(compact),
                summary=summary[:MAX_SOURCE_SUMMARY_CHARS],
                observed_at_ms=int(payload.get("received_at_ms", 0) or payload.get("created_at_ms", 0) or now),
                expires_at_ms=int(payload.get("expires_at_ms", 0) or 0),
                freshness="FRESH" if int(payload.get("expires_at_ms", 0) or 0) else "UNKNOWN",
                priority=55,
                source_revision=str(payload.get("revision", "") or ""),
                source_content_hash=str(payload.get("content_hash", "") or payload.get("payload_hash", "") or ""),
                provenance_refs=tuple(
                    str(v) for v in list(payload.get("evidence_refs", []) or [])[:MAX_SOURCE_PROVENANCE_REFS]
                ),
                relevance_terms=_semantic_terms(summary, payload.get("intent_kind", ""), payload.get("candidate_kind", "")),
            )
        )
    return tuple(facts)


def brain_source_fact_from_recent_action_result(value: Any, *, now_ms: int | None = None) -> BrainContextSourceFact:
    payload = _detached_mapping(value, code="BE1_ACTION_RESULT_INVALID")
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    observed = int(payload.get("finished_at_ms", 0) or payload.get("updated_at_ms", 0) or payload.get("created_at_ms", 0) or now)
    compact = _compact_value(payload)
    if not isinstance(compact, Mapping):
        compact = {"value": compact}
    ref = str(payload.get("receipt_id", "") or payload.get("run_id", "") or payload.get("action_id", "") or f"action.result.{observed}")
    ok = payload.get("ok")
    outcome = "succeeded" if ok is True else "failed" if ok is False else "completed"
    return create_brain_context_source_fact(
        kind="RECENT_ACTION_RESULT",
        ref=ref,
        source_schema=_schema_of(payload, "canonical_action_result_v0_1"),
        payload=dict(compact),
        summary=f"Recent canonical action/result {ref} {outcome}; inspect the bounded receipt facts before replanning.",
        observed_at_ms=observed,
        expires_at_ms=observed + 2 * 60 * 1000,
        freshness="FRESH",
        priority=94,
        source_revision=str(payload.get("revision", "") or ""),
        source_content_hash=str(payload.get("content_hash", "") or payload.get("receipt_hash", "") or ""),
        provenance_refs=tuple(
            str(v) for v in (
                payload.get("request_id", ""), payload.get("run_id", ""), payload.get("evidence_ref", "")
            ) if str(v or "").strip()
        ),
        relevance_terms=_semantic_terms(payload.get("action_kind", ""), payload.get("status", ""), payload.get("error_code", "")),
    )


def brain_source_fact_from_named_context(
    *,
    kind: str,
    ref: str,
    value: Mapping[str, Any],
    summary: str,
    now_ms: int | None = None,
    priority: int = 40,
) -> BrainContextSourceFact:
    if kind not in {"SELF_CONTEXT", "USER_CONTEXT"}:
        raise BrainContextProjectionError("BE1_NAMED_CONTEXT_KIND_INVALID")
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    compact = _compact_value(value)
    if not isinstance(compact, Mapping):
        compact = {"value": compact}
    return create_brain_context_source_fact(
        kind=kind,
        ref=ref,
        source_schema=f"brain_{kind.lower()}_snapshot_v0_1",
        payload=dict(compact),
        summary=summary,
        observed_at_ms=now,
        freshness="NOT_APPLICABLE",
        priority=priority,
        relevance_terms=_semantic_terms(summary, _canonical_json(compact)),
    )


def brain_source_fact_from_task_plan(plan):
    """B1 bounded USER_CONTEXT definition; not EC3/BE4 work or scene evidence.

One item uses the existing BE1 payload/item/summary budgets. saved_at is document
provenance, never environmental freshness; changes retain their content identity.
    """
    from automation_studio.project_task_plan import TaskPlanDefinition
    if not isinstance(plan, TaskPlanDefinition):
        raise BrainContextProjectionError("BE1_TASK_PLAN_DEFINITION_REQUIRED")
    d = plan.payload
    names = {i["item_id"]: i["title"] for i in d["items"]}
    def completion(value):
        result = {"kind": value["kind"]}
        if "predicate" in value:
            p = value["predicate"]
            result["declaration"] = f"{p['scene_path']} {p['operator']} {_canonical_json(p['expected'])}"[:280]
        return result
    payload = {"schema": "project_task_plan_readonly_context_v1", "plan_id": d["plan_id"],
        "revision": d["revision"], "content_hash": d["content_hash"],
        "goal": {"title": d["goal"]["title"][:160], "description": d["goal"]["description"][:400],
                 "completion": completion(d["goal"]["completion"])},
        "definition_only": True, "execution_state_known": False, "execution_authorized": False,
        "completion_evidence_consumed": False, "items": [], "total_items": len(d["items"]),
        "omitted_items": len(d["items"])}
    for item in d["items"][:8]:
        deps = item["dependencies"]
        row = {"item_id": item["item_id"], "kind": item["kind"], "parent_id": item["parent_id"],
            "title": item["title"][:96], "description": item["description"][:200],
            "dependencies": [{"item_id": r, "title": names[r][:64]} for r in deps[:8]],
            "omitted_dependencies": max(0, len(deps) - 8), "completion": completion(item["completion"])}
        if item.get("skill_binding"): row["skill_binding"] = item["skill_binding"]
        candidate = {**payload, "items": payload["items"] + [row],
                     "omitted_items": len(d["items"]) - len(payload["items"]) - 1}
        if len(_canonical_json(candidate).encode("utf-8")) > 8 * 1024: break
        payload = candidate
    return create_brain_context_source_fact(kind="USER_CONTEXT", ref="project.task-plan." + d["plan_id"],
        source_schema=d["schema"], payload=payload,
        summary=("Saved task plan definition, not live progress or execution permission: " + d["goal"]["title"]),
        observed_at_ms=d["saved_at_ms"], freshness="NOT_APPLICABLE", expires_at_ms=0,
        source_revision=str(d["revision"]), source_content_hash=d["content_hash"], priority=85,
        relevance_terms=("task", "plan", "任务", "计划"))


def collect_brain_context_source_facts(
    *,
    resident_context: Any | None = None,
    cognitive_state: Any | None = None,
    strategy_memory_snapshot: Any | None = None,
    capability_result: Any | None = None,
    honeycomb_advice: Sequence[Any] = (),
    recent_action_results: Sequence[Any] = (),
    self_context: Mapping[str, Any] | None = None,
    user_context: Mapping[str, Any] | None = None,
    now_ms: int | None = None,
) -> tuple[BrainContextSourceFact, ...]:
    """Collect only caller-supplied existing snapshots; never calls capture/network/store writes."""
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    facts: list[BrainContextSourceFact] = []
    if resident_context is not None:
        facts.extend(brain_source_facts_from_resident_context(resident_context, now_ms=now))
    if cognitive_state is not None:
        facts.append(brain_source_fact_from_cognitive_state(cognitive_state, now_ms=now))
    if strategy_memory_snapshot is not None:
        facts.extend(brain_source_facts_from_strategy_memory_snapshot(strategy_memory_snapshot, now_ms=now))
    if capability_result is not None:
        facts.extend(brain_source_facts_from_capability_result(capability_result, now_ms=now))
    if honeycomb_advice:
        facts.extend(brain_source_facts_from_honeycomb_advice(honeycomb_advice, now_ms=now))
    for result in recent_action_results:
        facts.append(brain_source_fact_from_recent_action_result(result, now_ms=now))
    if self_context is not None:
        facts.append(
            brain_source_fact_from_named_context(
                kind="SELF_CONTEXT",
                ref="brain.self-context.current",
                value=self_context,
                summary="Current bounded Koyori self-context facts.",
                now_ms=now,
                priority=45,
            )
        )
    if user_context is not None:
        facts.append(
            brain_source_fact_from_named_context(
                kind="USER_CONTEXT",
                ref="brain.user-context.current",
                value=user_context,
                summary="Current bounded user-context facts explicitly supplied to the cognition layer.",
                now_ms=now,
                priority=45,
            )
        )
    return tuple(facts)


def brain_context_projection_authority_facts() -> dict[str, Any]:
    return {
        "schema": BRAIN_CONTEXT_PROJECTION_SCHEMA,
        "contract": BRAIN_CONTEXT_PROJECTION_CONTRACT,
        "context_projection_present": True,
        "snapshot_only": True,
        "provider_invocation_present": False,
        "cognitive_session_loop_present": False,
        "capture_refresh_present": False,
        "source_store_write_present": False,
        "scene_state_mutation_present": False,
        "cognitive_state_mutation_present": False,
        "memory_mutation_present": False,
        "capability_admission_present": False,
        "runtime_plan_creation_present": False,
        "runner_dispatch_present": False,
        "input_authority": False,
        "shell_authority": False,
        "network_authority": False,
        "trust_authority": False,
    }


__all__ = [
    "BRAIN_CONTEXT_PROJECTION_CONTRACT",
    "BRAIN_CONTEXT_SOURCE_FACT_SCHEMA",
    "BRAIN_CONTEXT_PROJECTION_POLICY_SCHEMA",
    "BRAIN_CONTEXT_DROP_SCHEMA",
    "BRAIN_CONTEXT_PROJECTION_SCHEMA",
    "SYSTEM_OWNED_CONTEXT_KINDS",
    "SOURCE_CONTEXT_KINDS",
    "BrainContextProjectionError",
    "BrainContextSourceFact",
    "BrainContextProjectionPolicy",
    "BrainContextDrop",
    "BrainContextProjectedFact",
    "BrainContextProjection",
    "create_brain_context_source_fact",
    "project_brain_context",
    "validate_projection_request_binding",
    "brain_source_facts_from_resident_context",
    "brain_source_fact_from_cognitive_state",
    "brain_source_facts_from_user_memory_snapshot",
    "brain_source_facts_from_strategy_memory_snapshot",
    "brain_source_facts_from_capability_result",
    "brain_source_facts_from_honeycomb_advice",
    "brain_source_fact_from_recent_action_result",
    "brain_source_fact_from_named_context",
    "collect_brain_context_source_facts",
    "brain_context_projection_authority_facts",
]
