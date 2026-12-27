from __future__ import annotations

"""P2S0 product-owned Resident learned-skill dispatch bridge.

This module closes one product gap only:

    pending BE4 ACTION_PROPOSAL
    + fresh BE1 context
    + existing LearnedCapabilityRegistry
    -> product-owned current learned-skill resolution
    -> ephemeral existing BE5 BrainActionProductBinding
    -> existing BrainActionClosedLoop admission/execution
    -> safe RECENT_ACTION_RESULT for the same Resident session

It is an explicit-call bridge, not a scheduler/runtime.  It never invokes a Brain
provider, authors a Blueprint, imports RuntimePlan/Runner/InputService, crawls a
skill directory, or grants the Brain path/hash/registry/binding authority.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from typing import Any, Mapping, Sequence

from automation_studio.canonical_application_run_service import ApplicationRunOwner
from automation_studio.brain_action_closed_loop import (
    ACTION_ROUTE_OWNER,
    ACTION_WORK_KIND,
    BrainActionClosedLoopCoordinator,
    BrainActionClosedLoopResult,
    BrainActionProductBinding,
)
from automation_studio.brain_context_projection import (
    BrainContextProjection,
    BrainContextSourceFact,
    create_brain_context_source_fact,
)
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskWorkItem
from automation_studio.learned_capability_semantic_contract import PLANNING_ADMISSION_STATES
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryRepository,
)


RESIDENT_LEARNED_SKILL_DISPATCH_CONTRACT = (
    "p2s0_pending_be4_action_plus_fresh_be1_context_to_existing_learned_capability_registry_"
    "bounded_product_owned_semantic_selection_exact_selected_asset_resolution_ephemeral_be5_"
    "binding_existing_brain_action_closed_loop_canonical_product_standard_compiler_unique_runner_"
    "safe_recent_action_result_no_brain_path_hash_registry_binding_runtime_input_or_reauthoring_v0_1"
)
RESIDENT_LEARNED_SKILL_DISPATCH_PLAN_SCHEMA = "resident_learned_skill_dispatch_plan_v0_1"
RESIDENT_LEARNED_SKILL_CANDIDATE_SCHEMA = "resident_learned_skill_candidate_v0_1"
RESIDENT_LEARNED_SKILL_RESULT_SCHEMA = "resident_learned_skill_dispatch_result_v0_1"
RESIDENT_LEARNED_SKILL_SAFE_ACTION_RESULT_SCHEMA = "resident_learned_skill_safe_action_result_v0_1"
RESIDENT_REUSABLE_ADMISSION_STATES = tuple(sorted(PLANNING_ADMISSION_STATES))

_TOKEN_RE = re.compile(r"[0-9a-zA-Z_]+|[\u3400-\u9fff]+", re.UNICODE)
_STOP_TOKENS = frozenset(
    {
        "a", "an", "and", "action", "canonical", "current", "do", "for", "from",
        "in", "of", "on", "or", "perform", "please", "product", "result", "skill",
        "that", "the", "this", "through", "to", "use", "verify", "with",
    }
)


class ResidentLearnedSkillDispatchError(ValueError):
    pass


def resolve_confirmed_learned_skill(capability_registry, entry, *, registry_revision, registry_root):
    """Shared exact Registry resolution for model proposals and explicit user choice."""
    return capability_registry.resolve_exact_entry(entry,
        expected_registry_revision=registry_revision, expected_root=registry_root).resolve(strict=True)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _digest(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _tokens(value: Any) -> tuple[str, ...]:
    text = str(value or "").casefold()
    return tuple(
        sorted(
            {
                token
                for token in _TOKEN_RE.findall(text)
                if token and token not in _STOP_TOKENS and len(token) > 1
            }
        )
    )


def _flatten_text(value: Any, *, depth: int = 0) -> tuple[str, ...]:
    if depth > 5:
        return ()
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (bool, int, float)):
        return (str(value),)
    if isinstance(value, Mapping):
        result: list[str] = []
        for key, item in list(value.items())[:64]:
            result.append(str(key))
            result.extend(_flatten_text(item, depth=depth + 1))
        return tuple(result)
    if isinstance(value, (list, tuple, set, frozenset)):
        result: list[str] = []
        for item in list(value)[:64]:
            result.extend(_flatten_text(item, depth=depth + 1))
        return tuple(result)
    return (str(value),)

def _flatten_semantic_values(value: Any, *, depth: int = 0) -> tuple[str, ...]:
    """Collect bounded scalar values without promoting payload field names.

    Fresh SceneState grounding often carries the decisive action/need in scalar
    values while mapping keys are generic schema vocabulary shared by candidates.
    """
    if depth > 5 or value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (bool, int, float)):
        return (str(value),)
    if isinstance(value, Mapping):
        result: list[str] = []
        for item in list(value.values())[:64]:
            result.extend(_flatten_semantic_values(item, depth=depth + 1))
        return tuple(result)
    if isinstance(value, (list, tuple, set, frozenset)):
        result: list[str] = []
        for item in list(value)[:64]:
            result.extend(_flatten_semantic_values(item, depth=depth + 1))
        return tuple(result)
    return (str(value),)


def _source_token_weights(
    *,
    work: BrainTaskWorkItem,
    goal_summary: str,
    fresh_facts: Sequence[Any],
) -> dict[str, int]:
    weights: dict[str, int] = {}

    def add(value: Any, weight: int) -> None:
        for fragment in _flatten_text(value):
            for token in _tokens(fragment):
                weights[token] = max(weights.get(token, 0), int(weight))

    # Fresh evidence is the strongest reuse-first grounding when the Resident
    # proposal is intentionally generic. Only payload values receive the high
    # weight so shared schema/key vocabulary cannot crowd out scene semantics.
    for item in fresh_facts:
        source = item.source
        for fragment in _flatten_semantic_values(getattr(source, "payload", {})):
            for token in _tokens(fragment):
                weights[token] = max(weights.get(token, 0), 16)
        add(getattr(source, "relevance_terms", ()), 14)
        add(getattr(source, "summary", ""), 8)

    # Explicit proposal semantics remain strong for the sealed P2S0 path.
    add(work.subject_ref, 12)
    add(work.candidate_ref, 12)
    add(work.arguments, 12)
    add(work.summary, 10)
    add(goal_summary, 7)
    return weights


def _decisive_grounding_tokens(
    *,
    work: BrainTaskWorkItem,
    fresh_facts: Sequence[Any],
) -> frozenset[str]:
    """Tokens allowed to make a learned skill actually applicable.

    Goal/summary prose may help ranking but cannot by itself make a skill
    executable. Applicability needs current-world grounding or an explicit
    structured proposal field.
    """

    tokens: set[str] = set()

    def add_values(value: Any, *, depth: int = 0) -> None:
        # Applicability is a stronger boundary than ranking.  Only textual
        # scalar semantics may make a learned skill executable.  Generic
        # booleans/numbers (for example verification "ok": true) are useful
        # context but are shared by unrelated skills and must not become a
        # decisive semantic match.
        if depth > 5 or value is None:
            return
        if isinstance(value, str):
            tokens.update(_tokens(value))
            return
        if isinstance(value, Mapping):
            for item in list(value.values())[:64]:
                add_values(item, depth=depth + 1)
            return
        if isinstance(value, (list, tuple, set, frozenset)):
            for item in list(value)[:64]:
                add_values(item, depth=depth + 1)
            return
        # bool/int/float and other non-text scalars intentionally do not grant
        # applicability.  They can still influence bounded ranking upstream.

    def add_structured_ref(value: Any) -> None:
        text = str(value or "").strip()
        if not text:
            return
        semantic_value = text.rsplit(":", 1)[-1] if ":" in text else text
        tokens.update(_tokens(semantic_value))

    # Explicitly selected identities are not observations of applicability.
    # Fresh body facts must independently justify a human-approved selection.
    if not work.arguments.get("user_approved_at_ms"):
        add_structured_ref(work.subject_ref)
        add_structured_ref(work.candidate_ref)
        add_values(work.arguments)
    for item in fresh_facts:
        source = item.source
        add_values(getattr(source, "payload", {}))
        add_values(getattr(source, "relevance_terms", ()))
    return frozenset(tokens)


def _registry_semantic_scores(
    capability_registry: LearnedCapabilityRegistryRepository,
    *,
    base_entries: Sequence[LearnedCapabilityRegistryEntry],
    source_weights: Mapping[str, int],
    max_results: int,
) -> dict[str, tuple[int, tuple[str, ...]]]:
    """Rank only through the existing Registry semantic-token query surface.

    This bridge does not build a second skill index.  It asks the existing derived
    Registry one bounded token query at a time (after the initial synchronized base
    query) and accumulates deterministic weights from the current action/context.
    """

    base_keys = {entry.entry_key for entry in base_entries}
    scores: dict[str, int] = {entry.entry_key: 0 for entry in base_entries}
    reasons: dict[str, list[str]] = {entry.entry_key: [] for entry in base_entries}
    hints = sorted(source_weights, key=lambda token: (-int(source_weights[token]), token))[:16]
    for index, token in enumerate(hints, start=1):
        query = LearnedCapabilityRegistryQuery.create(
            f"p2s0.semantic.{index}.{sha256(token.encode('utf-8')).hexdigest()[:12]}",
            allowed_admission_states=RESIDENT_REUSABLE_ADMISSION_STATES,
            semantic_terms=(token,),
            max_results=int(max_results),
        )
        result = capability_registry.query(query, ensure_current=False)
        for match in result.matches:
            key = match.entry.entry_key
            if key not in base_keys:
                continue
            scores[key] += int(source_weights[token])
            reasons[key].append(token)
    return {
        key: (int(score), tuple(dict.fromkeys(reasons[key]))[:32])
        for key, score in scores.items()
    }

def _fresh_evidence(projection: BrainContextProjection) -> tuple[Any, ...]:
    return tuple(
        item
        for item in projection.selected
        if item.source.kind == "FRESH_EVIDENCE" and item.effective_freshness == "FRESH"
    )


def _pending_action_work(
    kernel: BrainTaskKernel,
    *,
    session_id: str,
    work_ref: str,
) -> tuple[Any, BrainTaskWorkItem]:
    session = kernel.session(session_id)
    if session.status != "RUNNING":
        raise ResidentLearnedSkillDispatchError("P2S0_SESSION_NOT_RUNNING")
    try:
        work = session.outstanding_work[work_ref]
    except KeyError as exc:
        raise ResidentLearnedSkillDispatchError("P2S0_WORK_NOT_FOUND") from exc
    if work.status != "PENDING":
        raise ResidentLearnedSkillDispatchError("P2S0_WORK_NOT_PENDING")
    if work.work_kind != ACTION_WORK_KIND or work.route_owner != ACTION_ROUTE_OWNER:
        raise ResidentLearnedSkillDispatchError("P2S0_WORK_NOT_ACTION_PROPOSAL")
    return session, work


@dataclass(frozen=True, slots=True)
class ResidentLearnedSkillCandidate:
    safe_ref: str
    display_name: str
    description: str
    intent_family: str
    semantic_tags: tuple[str, ...]
    role_tags: tuple[str, ...]
    side_effect_policy: str
    score: int
    matched_terms: tuple[str, ...]
    schema: str = RESIDENT_LEARNED_SKILL_CANDIDATE_SCHEMA

    def safe_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "skill_ref": self.safe_ref,
            "display_name": self.display_name,
            "description": self.description,
            "intent_family": self.intent_family,
            "semantic_tags": list(self.semantic_tags),
            "role_tags": list(self.role_tags),
            "side_effect_policy": self.side_effect_policy,
            "semantic_score": int(self.score),
            "matched_terms": list(self.matched_terms),
        }


@dataclass(frozen=True, slots=True)
class ResidentLearnedSkillDispatchPlan:
    session_id: str
    work_ref: str
    candidates: tuple[ResidentLearnedSkillCandidate, ...]
    selected_safe_ref: str
    selected_display_name: str
    registry_revision: str = field(repr=False)
    registry_root: Path = field(repr=False)
    projection_digest: str = field(repr=False)
    selected_entry: LearnedCapabilityRegistryEntry = field(repr=False)
    selected_path: Path = field(repr=False)
    binding: BrainActionProductBinding = field(repr=False)
    schema: str = RESIDENT_LEARNED_SKILL_DISPATCH_PLAN_SCHEMA
    contract: str = RESIDENT_LEARNED_SKILL_DISPATCH_CONTRACT

    def safe_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "candidate_count": len(self.candidates),
            "candidates": [item.safe_dict() for item in self.candidates],
            "selected_skill_ref": self.selected_safe_ref,
            "selected_display_name": self.selected_display_name,
            "directory_crawl": False,
            "library_registry_reused": True,
            "exact_selected_asset_resolution": True,
            "ephemeral_be5_binding_product_owned": True,
            "internal_binding_exposed": False,
            "filesystem_locator_exposed": False,
            "artifact_digest_exposed": False,
            "registry_storage_identity_exposed": False,
            "brain_reauthoring_invoked": False,
            "provider_invoked": False,
        }


@dataclass(frozen=True, slots=True)
class ResidentLearnedSkillDispatchOutcome:
    plan: ResidentLearnedSkillDispatchPlan
    be5_result: BrainActionClosedLoopResult = field(repr=False)
    recent_action_fact: BrainContextSourceFact
    schema: str = RESIDENT_LEARNED_SKILL_RESULT_SCHEMA
    contract: str = RESIDENT_LEARNED_SKILL_DISPATCH_CONTRACT

    def safe_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "plan": self.plan.safe_dict(),
            "result": dict(self.recent_action_fact.payload),
            "recent_action_result_kind": self.recent_action_fact.kind,
            "same_session": self.be5_result.session_id == self.plan.session_id,
            "canonical_product_service_reused": True,
            "standard_compiler_required": True,
            "unique_runner_required": True,
            "second_runner": False,
            "direct_runner_fallback": False,
            "background_scheduler": False,
            "automatic_retry": False,
            "brain_reauthoring_invoked": False,
        }


def plan_resident_learned_skill_dispatch(
    kernel: BrainTaskKernel,
    capability_registry: LearnedCapabilityRegistryRepository,
    *,
    session_id: str,
    work_ref: str,
    current_projection: BrainContextProjection,
    max_candidates: int = 32,
) -> ResidentLearnedSkillDispatchPlan:
    if not isinstance(kernel, BrainTaskKernel):
        raise TypeError("P2S0_BRAIN_TASK_KERNEL_REQUIRED")
    if not isinstance(capability_registry, LearnedCapabilityRegistryRepository):
        raise TypeError("P2S0_LEARNED_CAPABILITY_REGISTRY_REQUIRED")
    if not isinstance(current_projection, BrainContextProjection):
        raise TypeError("P2S0_BRAIN_CONTEXT_PROJECTION_REQUIRED")
    if not 1 <= int(max_candidates) <= 64:
        raise ResidentLearnedSkillDispatchError("P2S0_MAX_CANDIDATES_INVALID")

    session, work = _pending_action_work(kernel, session_id=session_id, work_ref=work_ref)
    if current_projection.goal_ref != session.goal_ref:
        raise ResidentLearnedSkillDispatchError("P2S0_PROJECTION_GOAL_MISMATCH")
    fresh = _fresh_evidence(current_projection)
    if not fresh:
        raise ResidentLearnedSkillDispatchError("P2S0_FRESH_CURRENT_EVIDENCE_REQUIRED")

    query_id = "p2s0.query." + _digest(
        {
            "session_id": session.session_id,
            "work_ref": work.work_ref,
            "goal_ref": session.goal_ref,
            "projection_digest": current_projection.projection_digest,
        }
    ).split(":", 1)[1][:24]
    query = LearnedCapabilityRegistryQuery.create(
        query_id,
        allowed_admission_states=RESIDENT_REUSABLE_ADMISSION_STATES,
        max_results=int(max_candidates),
    )
    result = capability_registry.query(query, ensure_current=True)
    pinned_revision = work.arguments.get("selected_registry_revision")
    if pinned_revision and result.registry_revision != pinned_revision:
        raise ResidentLearnedSkillDispatchError("P2S0_PLAN_REGISTRY_REVISION_CHANGED")
    if not result.matches:
        raise ResidentLearnedSkillDispatchError("P2S0_NO_ADMITTED_LEARNED_SKILL")

    source_weights = _source_token_weights(
        work=work,
        goal_summary=session.goal_summary,
        fresh_facts=fresh,
    )
    decisive_tokens = _decisive_grounding_tokens(
        work=work,
        fresh_facts=fresh,
    )
    base_entries = tuple(match.entry for match in result.matches)
    semantic_scores = _registry_semantic_scores(
        capability_registry,
        base_entries=base_entries,
        source_weights=source_weights,
        max_results=int(max_candidates),
    )
    rows: list[tuple[LearnedCapabilityRegistryEntry, int, tuple[str, ...]]] = []
    for entry in base_entries:
        score, reasons = semantic_scores.get(entry.entry_key, (0, ()))
        if not (set(reasons) & set(decisive_tokens)):
            score = 0
        rows.append((entry, score, reasons))
    rows.sort(key=lambda item: (-item[1], item[0].display_name, item[0].revision, item[0].content_hash))

    # An explicit Registry identity is a selection, not another search token.
    # Keep the existing semantic applicability requirement, but do not silently
    # replace the model/user-selected skill with a higher-ranked different one.
    exact = [row for row in rows if row[0].entry_key == work.candidate_ref]
    if "@" in work.candidate_ref and not exact:
        raise ResidentLearnedSkillDispatchError("P2S0_NO_APPLICABLE_LEARNED_SKILL")
    top_score = exact[0][1] if exact else rows[0][1]
    if top_score <= 0:
        raise ResidentLearnedSkillDispatchError("P2S0_NO_APPLICABLE_LEARNED_SKILL")
    tied = exact or [item for item in rows if item[1] == top_score]
    if len(tied) != 1:
        raise ResidentLearnedSkillDispatchError("P2S0_AMBIGUOUS_LEARNED_SKILL_MATCH")

    candidates: list[ResidentLearnedSkillCandidate] = []
    entry_to_safe_ref: dict[str, str] = {}
    for index, (entry, score, matched_terms) in enumerate(rows, start=1):
        safe_ref = f"learned_skill_{index}"
        entry_to_safe_ref[entry.entry_key] = safe_ref
        candidates.append(
            ResidentLearnedSkillCandidate(
                safe_ref=safe_ref,
                display_name=str(entry.display_name or f"Learned Skill {index}")[:120],
                description=str(entry.description or "")[:240],
                intent_family=str(entry.intent_family or "")[:80],
                semantic_tags=tuple(str(item)[:80] for item in entry.semantic_tags),
                role_tags=tuple(str(item)[:80] for item in entry.role_tags),
                side_effect_policy=str(entry.side_effect_policy or "")[:80],
                score=int(score),
                matched_terms=matched_terms,
            )
        )

    selected_entry = tied[0][0]
    if work.arguments.get("selected_blueprint_sha256") and selected_entry.blueprint_sha256 != work.arguments["selected_blueprint_sha256"]:
        raise ResidentLearnedSkillDispatchError("P2S0_APPROVED_SKILL_IDENTITY_CHANGED")
    try:
        selected_path = capability_registry.resolve_blueprint_path(selected_entry).resolve(strict=True)
    except Exception as exc:
        raise ResidentLearnedSkillDispatchError(
            f"P2S0_SELECTED_SKILL_INTEGRITY_INVALID:{type(exc).__name__}:{exc}"
        ) from exc

    binding_id = "p2s0.binding." + _digest(
        {
            "session_id": session.session_id,
            "work_ref": work.work_ref,
            "entry_key": selected_entry.entry_key,
            "registry_revision": result.registry_revision,
            "projection_digest": current_projection.projection_digest,
        }
    ).split(":", 1)[1][:32]
    binding = BrainActionClosedLoopCoordinator.create_binding(
        binding_id=binding_id,
        project_path=selected_path,
        project_root=capability_registry.root,
        allowed_goal_refs=(session.goal_ref,),
    )
    safe_ref = entry_to_safe_ref[selected_entry.entry_key]
    selected_candidate = next(item for item in candidates if item.safe_ref == safe_ref)
    return ResidentLearnedSkillDispatchPlan(
        session_id=session.session_id,
        work_ref=work.work_ref,
        candidates=tuple(candidates),
        selected_safe_ref=safe_ref,
        selected_display_name=selected_candidate.display_name,
        registry_revision=result.registry_revision,
        registry_root=capability_registry.root.resolve(),
        projection_digest=current_projection.projection_digest,
        selected_entry=selected_entry,
        selected_path=selected_path,
        binding=binding,
    )


def _safe_recent_action_fact(
    plan: ResidentLearnedSkillDispatchPlan,
    result: BrainActionClosedLoopResult,
    *,
    now_ms: int | None = None,
) -> BrainContextSourceFact:
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    completed = max(1, int(result.completed_at_ms))
    payload = {
        "schema": RESIDENT_LEARNED_SKILL_SAFE_ACTION_RESULT_SCHEMA,
        "result_ref": result.result_id,
        "status": result.status,
        "verified": bool(result.verified),
        "terminal_reason": result.terminal_reason,
        "semantic_goal_id": result.semantic_goal_id,
        "semantic_terminal_reason": result.semantic_terminal_reason,
        "result_evidence_refs": list(result.result_evidence_refs),
        "execution_completed": bool(result.execution_completed),
        "effect_known": bool(result.effect_known),
        "retry_safe": bool(result.retry_safe),
        "selected_skill_ref": plan.selected_safe_ref,
        "selected_display_name": plan.selected_display_name,
        "blind_retry_allowed": bool(result.retry_safe),
        "canonical_product_service": True,
        "internal_binding_exposed": False,
        "filesystem_locator_exposed": False,
        "artifact_digest_exposed": False,
        "registry_storage_identity_exposed": False,
    }
    return create_brain_context_source_fact(
        kind="RECENT_ACTION_RESULT",
        ref=result.result_id,
        source_schema=RESIDENT_LEARNED_SKILL_SAFE_ACTION_RESULT_SCHEMA,
        payload=payload,
        summary=(
            f"Learned skill action {result.status.lower()}: {plan.selected_display_name}; "
            f"terminal={result.semantic_terminal_reason or result.terminal_reason}."
        ),
        observed_at_ms=min(completed, now),
        expires_at_ms=completed + 5 * 60 * 1000,
        freshness=("FRESH" if now <= completed + 5 * 60 * 1000 else "STALE"),
        priority=100,
        provenance_refs=(result.result_id,),
        relevance_terms=(
            "action",
            "result",
            "learned_skill",
            result.status.lower(),
            *tuple(_tokens(plan.selected_display_name)[:8]),
        ),
    )


def execute_resident_learned_skill_dispatch_plan(
    kernel: BrainTaskKernel,
    capability_registry: LearnedCapabilityRegistryRepository,
    plan: ResidentLearnedSkillDispatchPlan,
    *,
    current_projection: BrainContextProjection,
    services: Any = None,
    execution_settings: Mapping[str, Any] | None = None,
    max_steps: int = 100,
    run_timeout_ms: int = 60_000,
    now_ms: int | None = None,
    application_run_owner: ApplicationRunOwner,
) -> ResidentLearnedSkillDispatchOutcome:
    if application_run_owner is None:
        raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
    if not isinstance(kernel, BrainTaskKernel):
        raise TypeError("P2S0_BRAIN_TASK_KERNEL_REQUIRED")
    if not isinstance(capability_registry, LearnedCapabilityRegistryRepository):
        raise TypeError("P2S0_LEARNED_CAPABILITY_REGISTRY_REQUIRED")
    if not isinstance(plan, ResidentLearnedSkillDispatchPlan):
        raise TypeError("P2S0_DISPATCH_PLAN_REQUIRED")
    if not isinstance(current_projection, BrainContextProjection):
        raise TypeError("P2S0_BRAIN_CONTEXT_PROJECTION_REQUIRED")
    if current_projection.projection_digest != plan.projection_digest:
        raise ResidentLearnedSkillDispatchError("P2S0_PLAN_PROJECTION_DIGEST_MISMATCH")
    if capability_registry.root.resolve() != plan.registry_root:
        raise ResidentLearnedSkillDispatchError("P2S0_PLAN_REGISTRY_ROOT_MISMATCH")

    current_registry = capability_registry.query(
        LearnedCapabilityRegistryQuery.create(
            "p2s0.execute.revision." + _digest(
                {
                    "session_id": plan.session_id,
                    "work_ref": plan.work_ref,
                    "projection_digest": plan.projection_digest,
                    "planned_registry_revision": plan.registry_revision,
                }
            ).split(":", 1)[1][:24],
            allowed_admission_states=RESIDENT_REUSABLE_ADMISSION_STATES,
            max_results=1,
        ),
        ensure_current=True,
    )
    if current_registry.registry_revision != plan.registry_revision:
        raise ResidentLearnedSkillDispatchError("P2S0_PLAN_REGISTRY_REVISION_CHANGED")

    session, work = _pending_action_work(
        kernel,
        session_id=plan.session_id,
        work_ref=plan.work_ref,
    )
    if current_projection.goal_ref != session.goal_ref:
        raise ResidentLearnedSkillDispatchError("P2S0_PROJECTION_GOAL_MISMATCH")
    if not _fresh_evidence(current_projection):
        raise ResidentLearnedSkillDispatchError("P2S0_FRESH_CURRENT_EVIDENCE_REQUIRED")

    # Re-resolve through the same Registry immediately before BE5 construction.
    # This rechecks current Blueprint/Manifest/membership/dependency integrity and
    # prevents a selected asset from drifting between product planning and act.
    try:
        current_path = resolve_confirmed_learned_skill(capability_registry, plan.selected_entry,
            registry_revision=plan.registry_revision, registry_root=plan.registry_root)
    except Exception as exc:
        raise ResidentLearnedSkillDispatchError(
            f"P2S0_SELECTED_SKILL_INTEGRITY_INVALID:{type(exc).__name__}:{exc}"
        ) from exc
    if current_path != plan.selected_path:
        raise ResidentLearnedSkillDispatchError("P2S0_PLANNED_SKILL_PATH_CHANGED")

    coordinator = BrainActionClosedLoopCoordinator(
        kernel,
        (plan.binding,),
        project_root=capability_registry.root,
        application_run_owner=application_run_owner,
    )
    admission = coordinator.admit_action(
        session_id=plan.session_id,
        work_ref=plan.work_ref,
        binding_id=plan.binding.binding_id,
        current_projection=current_projection,
        now_ms=now_ms,
    )
    result = coordinator.execute_admitted_action(
        admission.admission_id,
        services=services,
        execution_admission_check=lambda: capability_registry.resolve_exact_entry(
            plan.selected_entry, expected_registry_revision=plan.registry_revision,
            expected_root=plan.registry_root,
        ),
        execution_settings=execution_settings,
        max_steps=max_steps,
        run_timeout_ms=run_timeout_ms,
        now_ms=now_ms,
    )
    fact = _safe_recent_action_fact(plan, result, now_ms=now_ms)
    return ResidentLearnedSkillDispatchOutcome(
        plan=plan,
        be5_result=result,
        recent_action_fact=fact,
    )


def dispatch_resident_learned_skill_once(
    kernel: BrainTaskKernel,
    capability_registry: LearnedCapabilityRegistryRepository,
    *,
    session_id: str,
    work_ref: str,
    current_projection: BrainContextProjection,
    services: Any = None,
    execution_settings: Mapping[str, Any] | None = None,
    max_candidates: int = 32,
    max_steps: int = 100,
    run_timeout_ms: int = 60_000,
    now_ms: int | None = None,
    application_run_owner: ApplicationRunOwner,
) -> ResidentLearnedSkillDispatchOutcome:
    if application_run_owner is None:
        raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
    plan = plan_resident_learned_skill_dispatch(
        kernel,
        capability_registry,
        session_id=session_id,
        work_ref=work_ref,
        current_projection=current_projection,
        max_candidates=max_candidates,
    )
    return execute_resident_learned_skill_dispatch_plan(
        kernel,
        capability_registry,
        plan,
        current_projection=current_projection,
        services=services,
        execution_settings=execution_settings,
        max_steps=max_steps,
        run_timeout_ms=run_timeout_ms,
        now_ms=now_ms,
        application_run_owner=application_run_owner,
    )


def resident_learned_skill_dispatch_authority_facts() -> dict[str, Any]:
    return {
        "schema": "resident_learned_skill_dispatch_authority_facts_v0_1",
        "contract": RESIDENT_LEARNED_SKILL_DISPATCH_CONTRACT,
        "brain_task_session_reused": True,
        "learned_behavior_library_reused": True,
        "learned_capability_registry_reused": True,
        "registry_semantic_query_reused": True,
        "registry_query_bounded": True,
        "reusable_admission_states": list(RESIDENT_REUSABLE_ADMISSION_STATES),
        "reviewed_approved_learning_reusable": True,
        "decisive_current_grounding_required": True,
        "goal_summary_cannot_alone_make_skill_applicable": True,
        "plan_execute_split_available": True,
        "plan_projection_identity_pinned": True,
        "plan_registry_root_pinned": True,
        "plan_registry_revision_pinned": True,
        "selected_asset_reverified_before_execution": True,
        "directory_crawl": False,
        "exact_selected_asset_resolution": True,
        "ephemeral_be5_binding_product_owned": True,
        "brain_action_closed_loop_reused": True,
        "canonical_product_service_reused": True,
        "standard_compiler_required": True,
        "unique_runner_required": True,
        "second_runtime_present": False,
        "background_scheduler_present": False,
        "provider_invocation_present": False,
        "brain_reauthoring_present": False,
        "brain_path_authority": False,
        "brain_hash_authority": False,
        "brain_registry_identity_authority": False,
        "brain_binding_id_authority": False,
        "direct_runner_authority": False,
        "direct_input_authority": False,
        "automatic_retry": False,
        "effect_unknown_preserved": True,
        "safe_recent_action_result_projection": True,
    }


__all__ = [
    "RESIDENT_LEARNED_SKILL_DISPATCH_CONTRACT",
    "RESIDENT_LEARNED_SKILL_DISPATCH_PLAN_SCHEMA",
    "RESIDENT_LEARNED_SKILL_CANDIDATE_SCHEMA",
    "RESIDENT_LEARNED_SKILL_RESULT_SCHEMA",
    "RESIDENT_LEARNED_SKILL_SAFE_ACTION_RESULT_SCHEMA",
    "RESIDENT_REUSABLE_ADMISSION_STATES",
    "ResidentLearnedSkillDispatchError",
    "ResidentLearnedSkillCandidate",
    "ResidentLearnedSkillDispatchPlan",
    "ResidentLearnedSkillDispatchOutcome",
    "plan_resident_learned_skill_dispatch",
    "execute_resident_learned_skill_dispatch_plan",
    "dispatch_resident_learned_skill_once",
    "resident_learned_skill_dispatch_authority_facts",
]
