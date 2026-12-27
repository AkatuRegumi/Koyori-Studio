from __future__ import annotations

"""SC3 bounded model-free semantic capability composition planner.

This module adds proposal-only deterministic backward chaining over the SC1/SC2
learned-capability semantic knowledge projection.  It deliberately reuses the D1
``CognitiveState`` and D2 ``DeliberationScheduler`` budget/lifecycle boundary.

It does **not** load Blueprint bodies, materialize Blueprints, create RuntimePlans,
submit product runs, invoke the Runner, own Controller/Input/Capture, mutate the
Registry, or treat model/external advice as semantic truth.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from functools import cache
from hashlib import sha256
import json
import math
from typing import Any, Callable, Mapping, Protocol, Sequence

from automation_studio.cognitive_state import (
    CognitiveCandidateRef,
    CognitiveState,
    evolve_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import (
    DeliberationBudget,
    DeliberationOperationReceipt,
    DeliberationScheduler,
    create_deliberation_operation,
)
from automation_studio.intent_arbiter import (
    normalize_scene_identity,
    scene_identity_complete,
    scene_identity_from_scene_state,
)
from automation_studio.learned_capability_semantic_contract import (
    CANONICAL_SCENE_TRANSITION_OPERATORS,
    CanonicalSceneStatePredicate,
    euclidean_within_radius_2d,
)
from automation_studio.learned_capability_semantic_index import (
    LearnedCapabilitySemanticIndexEntry,
    LearnedCapabilitySemanticIndexError,
    LearnedCapabilitySemanticRelationMatch,
    effect_satisfies_predicate,
    predicates_provably_conflict,
)
from automation_studio.nodes.builtin import default_registry


SEMANTIC_COMPOSITION_PROPOSAL_SCHEMA = "semantic_composition_proposal_v0_1"
SEMANTIC_COMPOSITION_RESULT_SCHEMA = "bounded_semantic_composition_planning_result_v0_1"
SEMANTIC_COMPOSITION_CONTRACT = (
    "d1_d2_reused_model_free_bounded_backward_chaining_exact_registry_revision_fresh_scene_"
    "candidate_only_no_blueprint_materialization_no_runtimeplan_no_runner_no_input_v0_1"
)

SEMANTIC_COMPOSITION_EXECUTION_AUTHORITY = False
SEMANTIC_COMPOSITION_RUNTIME_PLAN_AUTHORITY = False
SEMANTIC_COMPOSITION_RUNNER_AUTHORITY = False
SEMANTIC_COMPOSITION_INPUT_AUTHORITY = False
SEMANTIC_COMPOSITION_CAPTURE_AUTHORITY = False
SEMANTIC_COMPOSITION_CONTROLLER_AUTHORITY = False
SEMANTIC_COMPOSITION_REGISTRY_MUTATION_AUTHORITY = False
SEMANTIC_COMPOSITION_BLUEPRINT_MATERIALIZATION_AUTHORITY = False
SEMANTIC_COMPOSITION_MODEL_TRUTH_AUTHORITY = False


class SemanticCompositionPlanningError(ValueError):
    pass


class SemanticIndexReadPort(Protocol):
    def snapshot(self, *, ensure_current: bool = True) -> dict[str, Any]: ...

    def capabilities_providing(
        self,
        predicate: CanonicalSceneStatePredicate,
        *,
        expected_registry_revision: str = "",
        ensure_current: bool = True,
    ) -> tuple[LearnedCapabilitySemanticRelationMatch, ...]: ...


@dataclass(frozen=True, slots=True)
class SemanticCompositionSearchBudget:
    max_depth: int = 6
    max_branching: int = 8
    max_expansions: int = 64
    max_steps: int = 16

    def __post_init__(self) -> None:
        for name in ("max_depth", "max_branching", "max_expansions", "max_steps"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise SemanticCompositionPlanningError(f"SC3_{name.upper()}_INVALID")
        if self.max_depth > 32 or self.max_branching > 64 or self.max_expansions > 1024 or self.max_steps > 128:
            raise SemanticCompositionPlanningError("SC3_SEARCH_BUDGET_UNBOUNDED")


@dataclass(frozen=True, slots=True)
class SemanticCompositionStep:
    ordinal: int
    entry_key: str
    capability_id: str
    revision: str
    content_hash: str
    establishes_fact_key: str
    establishes_scene_path: str
    state_key: str = ""

    def exact_ref(self) -> str:
        return f"{self.capability_id}@{self.revision}#{self.content_hash}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ordinal": int(self.ordinal),
            "entry_key": self.entry_key,
            "capability_id": self.capability_id,
            "revision": self.revision,
            "content_hash": self.content_hash,
            "exact_ref": self.exact_ref(),
            "establishes_fact_key": self.establishes_fact_key,
            "establishes_scene_path": self.establishes_scene_path,
            **({"state_key": self.state_key} if self.state_key else {}),
        }


ROUTE_HYSTERESIS_MARGIN = 0.35
MAX_EVALUATED_ROUTES = 8
MAX_TRACE_CANDIDATES = 6
MIN_STEP_RELIABILITY_FOR_COST = 0.15


@dataclass(frozen=True, slots=True)
class SemanticCompositionProposal:
    proposal_id: str
    goal_ref: str
    goal_predicate: Mapping[str, Any]
    source_scene_ref: str
    source_scene_identity: Mapping[str, Any]
    source_registry_revision: str
    source_semantic_index_revision: str
    steps: tuple[SemanticCompositionStep, ...]
    # A stepwise decision retains the proof of reachability, not a dispatch queue.
    planned_route: tuple[SemanticCompositionStep, ...] = ()
    diagnostics: tuple[str, ...] = ()
    decision_trace: Mapping[str, Any] | None = None
    schema: str = SEMANTIC_COMPOSITION_PROPOSAL_SCHEMA
    contract: str = SEMANTIC_COMPOSITION_CONTRACT
    candidate_only: bool = True
    execution_authority: bool = False
    runtime_plan_created: bool = False
    blueprint_materialized: bool = False
    product_run_submitted: bool = False
    input_authority: bool = False
    capture_authority: bool = False
    controller_authority: bool = False
    registry_mutated: bool = False
    model_truth_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "proposal_id": self.proposal_id,
            "goal_ref": self.goal_ref,
            "goal_predicate": deepcopy(dict(self.goal_predicate)),
            "source_scene_ref": self.source_scene_ref,
            "source_scene_identity": dict(self.source_scene_identity),
            "source_registry_revision": self.source_registry_revision,
            "source_semantic_index_revision": self.source_semantic_index_revision,
            "steps": [item.to_dict() for item in self.steps],
            **({"planned_route": [item.to_dict() for item in self.planned_route]} if self.planned_route else {}),
            **({"decision_trace": deepcopy(dict(self.decision_trace))} if self.decision_trace else {}),
            "diagnostics": list(self.diagnostics),
            "candidate_only": True,
            "execution_authority": False,
            "runtime_plan_created": False,
            "blueprint_materialized": False,
            "product_run_submitted": False,
            "input_authority": False,
            "capture_authority": False,
            "controller_authority": False,
            "registry_mutated": False,
            "model_truth_used": False,
        }


@dataclass(frozen=True, slots=True)
class SemanticCompositionPlanningResult:
    ok: bool
    terminal_reason: str
    initial_state_revision: int
    final_state: CognitiveState
    scheduler_status: str
    operation_receipts: tuple[DeliberationOperationReceipt, ...]
    proposal: SemanticCompositionProposal | None
    source_scene_ref: str
    source_registry_revision: str
    source_semantic_index_revision: str
    search_expansions: int
    diagnostics: tuple[str, ...] = ()
    schema: str = SEMANTIC_COMPOSITION_RESULT_SCHEMA
    contract: str = SEMANTIC_COMPOSITION_CONTRACT
    candidate_only: bool = True
    execution_authority: bool = False
    runtime_plan_created: bool = False
    blueprint_materialized: bool = False
    product_run_submitted: bool = False
    input_authority: bool = False
    capture_authority: bool = False
    controller_authority: bool = False
    registry_mutated: bool = False
    model_reasoning_used: bool = False
    external_advice_used: bool = False
    runtime_candidate: Mapping[str, Any] | None = None
    decision_trace: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "initial_state_revision": int(self.initial_state_revision),
            "final_state": self.final_state.to_dict(),
            "scheduler_status": self.scheduler_status,
            "operation_receipts": [
                {
                    "operation_id": item.operation_id,
                    "operation_kind": item.operation_kind,
                    "cycle_id": int(item.cycle_id),
                    "outcome": item.outcome,
                    "reason_code": item.reason_code,
                    "result_refs": list(item.result_refs),
                    "started_monotonic_ms": int(item.started_monotonic_ms),
                    "finished_monotonic_ms": int(item.finished_monotonic_ms),
                }
                for item in self.operation_receipts
            ],
            "proposal": self.proposal.to_dict() if self.proposal else None,
            **({"runtime_candidate": deepcopy(self.runtime_candidate)} if self.runtime_candidate else {}),
            **({"decision_trace": deepcopy(dict(self.decision_trace))} if self.decision_trace else {}),
            "source_scene_ref": self.source_scene_ref,
            "source_registry_revision": self.source_registry_revision,
            "source_semantic_index_revision": self.source_semantic_index_revision,
            "search_expansions": int(self.search_expansions),
            "diagnostics": list(self.diagnostics),
            "candidate_only": True,
            "execution_authority": False,
            "runtime_plan_created": False,
            "blueprint_materialized": False,
            "product_run_submitted": False,
            "input_authority": False,
            "capture_authority": False,
            "controller_authority": False,
            "registry_mutated": False,
            "model_reasoning_used": False,
            "external_advice_used": False,
        }


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_id(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}.{sha256(_canonical_json(dict(payload)).encode('utf-8')).hexdigest()[:24]}"


def _scene_projection(scene_state: Mapping[str, Any]) -> dict[str, Any]:
    scene = dict(scene_state)
    perception = dict(scene.get("perception") or {}) if isinstance(scene.get("perception"), Mapping) else {}
    manifest = dict(perception.get("frame_manifest") or {}) if isinstance(perception.get("frame_manifest"), Mapping) else {}
    identity = scene_identity_from_scene_state(scene)
    return {
        "identity": identity,
        "captured_at_monotonic": float(manifest.get("captured_at_monotonic") or 0.0),
        "observed_at_ms": float(scene.get("observed_at_ms") or 0.0),
        "fresh": scene.get("fresh") is True,
    }


def _scene_ref(scene_state: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    projection = _scene_projection(scene_state)
    if projection["fresh"] is not True:
        raise SemanticCompositionPlanningError("SC3_STALE_SCENE_STATE_REPLAN_REQUIRED")
    identity = normalize_scene_identity(projection["identity"])
    if not scene_identity_complete(identity):
        raise SemanticCompositionPlanningError("SC3_COMPLETE_SCENE_IDENTITY_REQUIRED")
    if projection["captured_at_monotonic"] <= 0.0 and projection["observed_at_ms"] <= 0.0:
        raise SemanticCompositionPlanningError("SC3_SCENE_ORDER_FACT_REQUIRED")
    return _stable_id("scene", projection), projection


def _resolve_scene_value(scene_state: Mapping[str, Any], scene_path: str) -> tuple[bool, Any]:
    current: Any = scene_state
    for segment in scene_path.split("."):
        if not isinstance(current, Mapping) or segment not in current:
            return False, None
        current = current[segment]
    return True, current


def _value_satisfies(value: Any, predicate: CanonicalSceneStatePredicate) -> bool:
    op = predicate.operator
    expected = predicate.expected
    if op in CANONICAL_SCENE_TRANSITION_OPERATORS:
        # Transition facts require a before+after pair; current SceneState alone
        # must never make SA1/SA2 conclude GOAL_ALREADY_SATISFIED.
        return False
    if op == "eq":
        return value == expected
    if op == "ne":
        return value != expected
    if op == "truthy":
        return bool(value)
    if op == "falsy":
        return not bool(value)
    if op == "within_radius_2d":
        return euclidean_within_radius_2d(value, expected)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    left = float(value)
    right = float(expected)
    if not math.isfinite(left) or not math.isfinite(right):
        return False
    return {
        "gt": left > right,
        "gte": left >= right,
        "lt": left < right,
        "lte": left <= right,
    }[op]


def scene_state_satisfies_predicate(
    scene_state: Mapping[str, Any], predicate: CanonicalSceneStatePredicate
) -> bool:
    if predicate.scope != "scene":
        return False
    exists, value = _resolve_scene_value(scene_state, predicate.scene_path)
    return bool(exists and _value_satisfies(value, predicate))


def _predicate_from_index_payload(payload: Mapping[str, Any]) -> CanonicalSceneStatePredicate:
    return CanonicalSceneStatePredicate(
        scene_path=_stable_text(payload.get("scene_path")),
        operator=_stable_text(payload.get("operator")),
        expected=deepcopy(payload.get("expected")),
        require_fresh=bool(payload.get("require_fresh", True)),
        scope=payload.get("scope", "scene"),
    )


def _context_allows(entry: LearnedCapabilitySemanticIndexEntry, planning_context: Mapping[str, Any],
                    *, stepwise_prerequisite: bool) -> bool:
    context = dict(planning_context)
    for raw in entry.context_constraints:
        key = _stable_text(raw.get("key"))
        operator = _stable_text(raw.get("operator"))
        if key not in context:
            return False
        value = context.get(key)
        expected = raw.get("expected")
        if (stepwise_prerequisite and key == "composition_family" and operator == "eq"
                and planning_context.get("side_effect_policy") == "SEND_INPUT"
                and (value, expected) in (("verified_visual_click", "verified_atomic_side_effect"),
                                          ("verified_atomic_side_effect", "verified_visual_click"))):
            # AP1 admits one independently verified body at a time. The final
            # provider still has to match the requested family exactly.
            continue
        if operator == "eq" and value != expected:
            return False
        if operator == "one_of":
            if not isinstance(expected, (list, tuple)) or value not in expected:
                return False
    return True


@dataclass(slots=True)
class _SearchState:
    expansions: int = 0
    diagnostics: set[str] = field(default_factory=set)
    runtime_candidate: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class _PlannedEntry:
    entry: LearnedCapabilitySemanticIndexEntry
    establishes: CanonicalSceneStatePredicate


@cache
def _move_to_spec():
    return default_registry().get("controller.continuous_move_to_task")


def observed_destination_goal(scene):
    """Resolve a horizontal arrival from the same observation used for planning."""
    defaults = _move_to_spec().param_defaults()
    path = defaults["player_path"]
    _, player = _resolve_scene_value(scene, path)
    _, target = _resolve_scene_value(scene, defaults["target_path"])
    if not all(type(v) in (float, int) and math.isfinite(v) for v in (player, target)):
        raise ValueError("请先提供同帧的当前位置和目的地观测")
    radius = defaults["stop_radius"]
    if player <= target:
        return CanonicalSceneStatePredicate(path, "gte", target - radius)
    return CanonicalSceneStatePredicate(path, "lte", target + radius)


class BoundedSemanticCompositionPlanner:
    """Deterministic proposal-only SC3 planner over one pinned semantic snapshot."""

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    input_authority = False
    capture_authority = False
    controller_authority = False
    registry_mutation_authority = False
    blueprint_materialization_authority = False
    model_truth_authority = False

    def __init__(
        self,
        *,
        initial_state: CognitiveState,
        deliberation_budget: DeliberationBudget,
        search_budget: SemanticCompositionSearchBudget,
        semantic_index: SemanticIndexReadPort,
        scene_state: Mapping[str, Any],
        planning_context: Mapping[str, Any],
        permitted_ids: tuple[str, ...] | None = None,
        required_capability_revisions: Mapping[str, str] | None = None,
        required_terminal_entry_key: str = "",
        failed_chains: frozenset[tuple[str, ...]] = frozenset(),
        experience_scores: Mapping[str, Mapping[str, Any]] | None = None,
        preferred_route_keys: Sequence[str] = (),
        monotonic_ms: Callable[[], int] | None = None,
        cancel_requested: Callable[[], bool] | None = None,
    ) -> None:
        if not isinstance(initial_state, CognitiveState):
            raise SemanticCompositionPlanningError("SC3_INITIAL_COGNITIVE_STATE_REQUIRED")
        if not isinstance(deliberation_budget, DeliberationBudget):
            raise SemanticCompositionPlanningError("SC3_DELIBERATION_BUDGET_REQUIRED")
        if deliberation_budget.max_model_calls != 0 or deliberation_budget.max_external_consults != 0:
            raise SemanticCompositionPlanningError("SC3_MODEL_FREE_BUDGET_REQUIRED")
        if not isinstance(search_budget, SemanticCompositionSearchBudget):
            raise SemanticCompositionPlanningError("SC3_SEARCH_BUDGET_REQUIRED")
        if not hasattr(semantic_index, "snapshot") or not hasattr(semantic_index, "capabilities_providing"):
            raise SemanticCompositionPlanningError("SC3_SEMANTIC_INDEX_READ_PORT_REQUIRED")
        if not isinstance(scene_state, Mapping):
            raise SemanticCompositionPlanningError("SC3_SCENE_STATE_REQUIRED")
        if not isinstance(planning_context, Mapping):
            raise SemanticCompositionPlanningError("SC3_PLANNING_CONTEXT_REQUIRED")

        self._state = initial_state
        self._stepwise = False
        self._semantic_target_resolution: Mapping[str, Any] | None = None
        self._initial_state_revision = initial_state.state_revision
        self._budget = deliberation_budget
        self._search_budget = search_budget
        self._semantic_index = semantic_index
        self._scene_state = deepcopy(dict(scene_state))
        self._planning_context = deepcopy(dict(planning_context))
        self._permitted_ids = None if permitted_ids is None else frozenset(permitted_ids)
        self._required_capability_revisions: dict[str, str] = {
            _stable_text(k): _stable_text(v)
            for k, v in dict(required_capability_revisions or {}).items()
            if _stable_text(k) and _stable_text(v)
        }
        self._required_terminal_entry_key = _stable_text(required_terminal_entry_key)
        self._failed_chains = failed_chains
        self._experience_scores: dict[str, dict[str, Any]] = {
            str(key): deepcopy(dict(value))
            for key, value in dict(experience_scores or {}).items()
            if isinstance(value, Mapping)
        }
        self._preferred_route_keys: tuple[str, ...] = tuple(
            _stable_text(item) for item in (preferred_route_keys or ()) if _stable_text(item)
        )
        self._allow_partial_collection_stop: bool = False
        self._provider_cache: dict[str, tuple[LearnedCapabilitySemanticRelationMatch, ...]] = {}
        self._cancel_requested = cancel_requested or (lambda: False)
        self._scheduler = DeliberationScheduler(
            initial_state=initial_state,
            budget=deliberation_budget,
            monotonic_ms=monotonic_ms,
        )
        self._scene_ref, self._scene_projection = _scene_ref(self._scene_state)
        snapshot = semantic_index.snapshot(ensure_current=True)
        self._registry_revision = _stable_text(snapshot.get("source_registry_revision"))
        self._semantic_index_revision = _stable_text(snapshot.get("semantic_index_revision"))
        if not self._registry_revision or not self._semantic_index_revision:
            raise SemanticCompositionPlanningError("SC3_SEMANTIC_INDEX_REVISION_REQUIRED")
        self._search = _SearchState()

    def _operation_id(self, kind: str, subject_ref: str) -> str:
        return _stable_id(
            "sc3op",
            {
                "state": self._state.cognitive_state_id,
                "revision": self._state.state_revision,
                "cycle": self._state.cycle_id + 1,
                "kind": kind,
                "subject": subject_ref,
            },
        )

    def _abort_if_cancelled(self) -> None:
        if self._cancel_requested():
            self._scheduler.cancel(reason_code="SC3_CANCELLED")
            raise SemanticCompositionPlanningError("SC3_CANCELLED")
        snapshot = self._scheduler.poll()
        if snapshot.status == "TIMED_OUT":
            raise SemanticCompositionPlanningError("SC3_DELIBERATION_TIMED_OUT")
        if snapshot.status == "BUDGET_EXHAUSTED":
            raise SemanticCompositionPlanningError("SC3_DELIBERATION_BUDGET_EXHAUSTED")

    def _perform_operation(
        self,
        kind: str,
        *,
        subject_ref: str,
        result_refs: Sequence[str],
        plan_candidate: CognitiveCandidateRef | None = None,
    ) -> None:
        self._abort_if_cancelled()
        operation = create_deliberation_operation(
            operation_kind=kind,
            state=self._state,
            subject_ref=subject_ref,
            operation_id=self._operation_id(kind, subject_ref),
        )
        admission = self._scheduler.begin_operation(operation, state=self._state)
        if not admission.admitted:
            reason = admission.reason_code
            if "BUDGET" in reason:
                raise SemanticCompositionPlanningError("SC3_DELIBERATION_BUDGET_EXHAUSTED")
            if "TIMED_OUT" in reason:
                raise SemanticCompositionPlanningError("SC3_DELIBERATION_TIMED_OUT")
            raise SemanticCompositionPlanningError(f"SC3_OPERATION_NOT_ADMITTED:{reason}")
        self._scheduler.complete_operation(
            operation_id=operation.operation_id,
            outcome="SUCCEEDED",
            reason_code="SC3_OPERATION_COMPLETED",
            result_refs=tuple(result_refs),
        )
        plans = self._state.plan_candidates
        evidence = self._state.evidence_refs
        if plan_candidate is not None:
            plans = (*plans, plan_candidate)
            evidence = tuple(dict.fromkeys((*evidence, *plan_candidate.evidence_refs)))
        self._state = evolve_cognitive_state(
            self._state,
            cycle_id=operation.cycle_id,
            plan_candidates=plans,
            evidence_refs=evidence,
            budget=self._scheduler.budget_snapshot(),
            now_ms=self._state.updated_at_ms,
        )

    def _query_providers(
        self, predicate: CanonicalSceneStatePredicate
    ) -> tuple[LearnedCapabilitySemanticRelationMatch, ...]:
        self._perform_operation(
            "QUERY_CAPABILITY_REGISTRY",
            subject_ref=predicate.fact_key,
            result_refs=(self._semantic_index_revision,),
        )
        cached = self._provider_cache.get(predicate.fact_key)
        if cached is not None:
            return cached
        try:
            # __init__ synchronized the semantic index and pinned both revisions,
            # and _final_revision_guard() re-checks ensure_current=True before proposal
            # formation. Avoid redundant full-library disk synchronizations per DFS fact.
            matches = self._semantic_index.capabilities_providing(
                predicate,
                expected_registry_revision=self._registry_revision,
                ensure_current=False,
            )
            self._provider_cache[predicate.fact_key] = matches
            return matches
        except LearnedCapabilitySemanticIndexError as exc:
            text = str(exc)
            if "REGISTRY_REVISION_DRIFT" in text:
                raise SemanticCompositionPlanningError("SC3_REGISTRY_REVISION_DRIFT_REPLAN_REQUIRED") from exc
            raise SemanticCompositionPlanningError(f"SC3_SEMANTIC_INDEX_QUERY_FAILED:{text}") from exc

    def _effective_satisfaction(
        self,
        predicate: CanonicalSceneStatePredicate,
        steps: Sequence[_PlannedEntry],
    ) -> bool:
        # A later planned effect on the same state path supersedes older scene/effect values.
        for planned in reversed(tuple(steps)):
            same_path_effects = [
                _predicate_from_index_payload(raw)
                for raw in planned.entry.provided_effects
                if _stable_text(raw.get("scene_path")) == predicate.scene_path
            ]
            if same_path_effects:
                return any(effect_satisfies_predicate(effect, predicate) for effect in same_path_effects)
        return scene_state_satisfies_predicate(self._scene_state, predicate)

    def _entry_effect_for(
        self,
        entry: LearnedCapabilitySemanticIndexEntry,
        predicate: CanonicalSceneStatePredicate,
    ) -> CanonicalSceneStatePredicate | None:
        for raw in entry.provided_effects:
            effect = _predicate_from_index_payload(raw)
            if effect_satisfies_predicate(effect, predicate):
                return effect
        return None

    def _requirements_conflict(self, entry: LearnedCapabilitySemanticIndexEntry) -> bool:
        predicates = [_predicate_from_index_payload(raw) for raw in entry.required_state_predicates]
        for idx, left in enumerate(predicates):
            for right in predicates[idx + 1 :]:
                if predicates_provably_conflict(left, right):
                    return True
        return False

    def _provider_conflicts_with_sibling_requirements(
        self,
        entry: LearnedCapabilitySemanticIndexEntry,
        active_requirement: CanonicalSceneStatePredicate,
        sibling_requirements: Sequence[CanonicalSceneStatePredicate],
    ) -> bool:
        effects = [_predicate_from_index_payload(raw) for raw in entry.provided_effects]
        for effect in effects:
            for sibling in sibling_requirements:
                if sibling.fact_key == active_requirement.fact_key:
                    continue
                if predicates_provably_conflict(effect, sibling):
                    return True
        return False

    def _resolve_requirements(
        self,
        requirements: Sequence[CanonicalSceneStatePredicate],
        index: int,
        *,
        continuation,
        steps: tuple[_PlannedEntry, ...],
        depth: int,
        fact_stack: tuple[str, ...],
        capability_stack: tuple[str, ...],
    ) -> tuple[_PlannedEntry, ...] | None:
        if index >= len(requirements):
            return continuation(steps)
        requirement = requirements[index]
        # Resident treats a null observation as unavailable. In particular it
        # cannot satisfy a negative (ne/falsy) prerequisite.
        if self._stepwise and _resolve_scene_value(self._scene_state, requirement.scene_path)[1] is None:
            self._search.diagnostics.add("MISSING_SCENE_PATH:" + requirement.scene_path)
            return None
        if self._effective_satisfaction(requirement, steps):
            return self._resolve_requirements(
                requirements,
                index + 1,
                continuation=continuation,
                steps=steps,
                depth=depth,
                fact_stack=fact_stack,
                capability_stack=capability_stack,
            )
        return self._resolve_fact(
            requirement,
            sibling_requirements=requirements,
            continuation=lambda next_steps: self._resolve_requirements(
                requirements,
                index + 1,
                continuation=continuation,
                steps=next_steps,
                depth=depth,
                fact_stack=fact_stack,
                capability_stack=capability_stack,
            ),
            steps=steps,
            depth=depth,
            fact_stack=fact_stack,
            capability_stack=capability_stack,
        )

    def _consider_move_to(self, goal: CanonicalSceneStatePredicate) -> None:
        """A controller can suggest a means, never substitute for an approved revision."""
        if self._planning_context.get("side_effect_policy") != "SEND_INPUT":
            return
        resolution = self._semantic_target_resolution
        if resolution is not None and resolution.get("status") == "RESOLVED":
            selected = resolution.get("selected") or {}
            player_pos = resolution.get("player_position") or {}
            target_pos = selected.get("position") or {}
            px, py = player_pos.get("x"), player_pos.get("y")
            tx, ty = target_pos.get("x"), target_pos.get("y")
            if all(type(x) in (int, float) and math.isfinite(x) for x in (px, py, tx, ty)):
                spec = _move_to_spec()
                defaults = spec.param_defaults()
                radius = float(selected.get("stop_radius_px") or defaults["stop_radius"])
                deadzone = min(float(defaults["axis_deadzone"]), radius / math.sqrt(2.0))
                self._final_revision_guard()
                candidate = {
                    "spec_id": spec.spec_id, "spec_version": spec.version,
                    "goal_predicate": goal.to_dict(),
                    "source_scene_ref": self._scene_ref,
                    "player_x": float(px), "player_y": float(py),
                    "target_x": float(tx), "target_y": float(ty),
                    "coordinate_space": resolution.get("coordinate_space") or self._scene_state.get("coordinate_space"),
                    "params": {
                        "controller_kind": defaults["controller_kind"],
                        "target_mode": "scene_path",
                        "movement_plane": "xy",
                        "require_entity_evidence": True,
                        "player_path": defaults["player_path"],
                        "player_y_path": defaults["player_y_path"],
                        "target_path": defaults["target_path"],
                        "target_y_path": defaults["target_y_path"],
                        "stop_radius": radius,
                        "axis_deadzone": deadzone,
                    },
                    "selected_target": {
                        "entity_id": selected.get("entity_id", ""),
                        "track_id": selected.get("track_id", ""),
                        "role": selected.get("role", ""),
                        "class_name": selected.get("class_name", ""),
                        "distance_px": selected.get("distance_px"),
                        "selection_rule": selected.get("selection_rule", ""),
                        "confidence": selected.get("confidence"),
                        "candidates_considered": resolution.get("candidates_considered", 0),
                        "rejected_candidates": list(resolution.get("rejected_candidates") or ()),
                    },
                    **({"arrival_effect_predicate": deepcopy(selected["arrival_effect_predicate"])}
                       if selected.get("arrival_effect_predicate") else {}),
                    "required_resources": [p.name for p in spec.inputs if p.layer == "resource" and p.required],
                    "applicability": "CONDITIONAL", "execution_authority": False,
                }
                ref = _stable_id("runtime-candidate", candidate)
                self._perform_operation(
                    "FORM_PLAN_CANDIDATE", subject_ref=ref, result_refs=(ref,),
                    plan_candidate=CognitiveCandidateRef(
                        candidate_id=ref, candidate_kind="PLAN", source_ref=spec.spec_id,
                        evidence_refs=(self._scene_ref,), applicability="CONDITIONAL", confidence=0.0,
                    ),
                )
                self._search.runtime_candidate = dict(candidate, candidate_id=ref)
            return
        if goal.scope == "scene" and goal.operator in {"within_radius_2d", "euclidean_within_radius_2d"}:
            if not isinstance(goal.expected, Mapping):
                return
            tx, ty, radius = goal.expected.get("x"), goal.expected.get("y"), goal.expected.get("radius")
            if not all(type(v) in (int, float) and math.isfinite(v) for v in (tx, ty, radius)) or float(radius) <= 0.0:
                return
            spec = _move_to_spec()
            defaults = spec.param_defaults()
            _, px = _resolve_scene_value(self._scene_state, defaults["player_path"])
            _, py = _resolve_scene_value(self._scene_state, defaults["player_y_path"])
            if not all(type(v) in (int, float) and math.isfinite(v) for v in (px, py)):
                found_pos, pos_val = _resolve_scene_value(self._scene_state, goal.scene_path)
                if found_pos and isinstance(pos_val, Mapping):
                    px, py = pos_val.get("x"), pos_val.get("y")
            if not all(type(v) in (int, float) and math.isfinite(v) for v in (px, py)):
                return
            stop_radius = float(radius)
            deadzone = min(float(defaults["axis_deadzone"]), stop_radius / math.sqrt(2.0))
            self._final_revision_guard()
            candidate = {
                "spec_id": spec.spec_id, "spec_version": spec.version,
                "goal_predicate": goal.to_dict(),
                "source_scene_ref": self._scene_ref,
                "player_x": float(px), "player_y": float(py),
                "target_x": float(tx), "target_y": float(ty),
                "coordinate_space": self._scene_state.get("coordinate_space"),
                "params": {
                    "controller_kind": defaults["controller_kind"],
                    "target_mode": "scene_path",
                    "movement_plane": "xy",
                    "player_path": defaults["player_path"],
                    "player_y_path": defaults["player_y_path"],
                    "target_path": defaults["target_path"],
                    "target_y_path": defaults["target_y_path"],
                    "stop_radius": stop_radius,
                    "axis_deadzone": deadzone,
                },
                "required_resources": [p.name for p in spec.inputs if p.layer == "resource" and p.required],
                "applicability": "CONDITIONAL", "execution_authority": False,
            }
            ref = _stable_id("runtime-candidate", candidate)
            self._perform_operation(
                "FORM_PLAN_CANDIDATE", subject_ref=ref, result_refs=(ref,),
                plan_candidate=CognitiveCandidateRef(
                    candidate_id=ref, candidate_kind="PLAN", source_ref=spec.spec_id,
                    evidence_refs=(self._scene_ref,), applicability="CONDITIONAL", confidence=0.0,
                ),
            )
            self._search.runtime_candidate = dict(candidate, candidate_id=ref)
            return
        if goal.scope != "scene" or goal.operator not in {"gt", "gte", "lt", "lte"}:
            return
        spec = _move_to_spec()
        defaults = spec.param_defaults()
        if goal.scene_path != defaults["player_path"]:
            return
        _, player = _resolve_scene_value(self._scene_state, goal.scene_path)
        _, target = _resolve_scene_value(self._scene_state, defaults["target_path"])
        if not all(type(x) in (int, float) and math.isfinite(x) for x in (player, target)):
            return
        # Every possible arrival inside the stop radius must meet the requested bound.
        radius = defaults["stop_radius"]
        bound = (CanonicalSceneStatePredicate(goal.scene_path, "gte", target - radius)
                 if goal.operator in {"gt", "gte"} else
                 CanonicalSceneStatePredicate(goal.scene_path, "lte", target + radius))
        if not effect_satisfies_predicate(bound, goal):
            return
        self._final_revision_guard()
        _, target_y = _resolve_scene_value(self._scene_state, defaults["target_y_path"])
        candidate = {
            "spec_id": spec.spec_id, "spec_version": spec.version,
            "goal_predicate": goal.to_dict(), "arrival_bound": bound.to_dict(),
            "source_scene_ref": self._scene_ref,
            "player_x": player, "target_x": target,
            "coordinate_space": self._scene_state.get("coordinate_space"),
            "target_y": target_y if type(target_y) in (int, float) and math.isfinite(target_y) else None,
            "params": {key: defaults[key] for key in (
                "controller_kind", "target_mode", "movement_plane", "player_path", "target_path", "stop_radius"
            )},
            "required_resources": [p.name for p in spec.inputs if p.layer == "resource" and p.required],
            "applicability": "CONDITIONAL", "execution_authority": False,
        }
        ref = _stable_id("runtime-candidate", candidate)
        self._perform_operation(
            "FORM_PLAN_CANDIDATE", subject_ref=ref, result_refs=(ref,),
            plan_candidate=CognitiveCandidateRef(
                candidate_id=ref, candidate_kind="PLAN", source_ref=spec.spec_id,
                evidence_refs=(self._scene_ref,), applicability="CONDITIONAL", confidence=0.0,
            ),
        )
        self._search.runtime_candidate = dict(candidate, candidate_id=ref)

    def _rank_matches(
        self, matches: tuple[LearnedCapabilitySemanticRelationMatch, ...]
    ) -> tuple[LearnedCapabilitySemanticRelationMatch, ...]:
        """Stably rank providers by exact-revision verified experience; never removes candidates."""
        if not self._experience_scores or len(matches) <= 1:
            return matches
        matched_any = any(match.entry.entry_key in self._experience_scores for match in matches)
        if not matched_any:
            return matches

        def _sort_key(item: tuple[int, LearnedCapabilitySemanticRelationMatch]) -> tuple[float, float, int]:
            idx, match = item
            score = self._experience_scores.get(match.entry.entry_key)
            if score is None:
                return (-0.5, float("inf"), idx)
            raw_rel = score.get("reliability_score", 0.5)
            rel = float(raw_rel) if isinstance(raw_rel, (int, float)) and not isinstance(raw_rel, bool) and math.isfinite(raw_rel) else 0.5
            raw_med = score.get("median_duration_ms")
            dur = (
                float(raw_med)
                if isinstance(raw_med, (int, float)) and not isinstance(raw_med, bool) and math.isfinite(raw_med) and raw_med >= 0
                else float("inf")
            )
            return (-rel, dur, idx)

        ranked = tuple(match for _, match in sorted(enumerate(matches), key=_sort_key))
        self._search.diagnostics.add("EXPERIENCE_RANKING_APPLIED")
        return ranked

    def _resolve_fact(
        self,
        predicate: CanonicalSceneStatePredicate,
        *,
        sibling_requirements: Sequence[CanonicalSceneStatePredicate],
        continuation: Callable[[tuple[_PlannedEntry, ...]], tuple[_PlannedEntry, ...] | None],
        steps: tuple[_PlannedEntry, ...],
        depth: int,
        fact_stack: tuple[str, ...],
        capability_stack: tuple[str, ...],
    ) -> tuple[_PlannedEntry, ...] | None:
        self._abort_if_cancelled()
        if depth > self._search_budget.max_depth:
            self._search.diagnostics.add("SEARCH_DEPTH_EXHAUSTED")
            return None
        if predicate.fact_key in fact_stack:
            self._search.diagnostics.add("SEMANTIC_CYCLE_DETECTED")
            return None

        matches = self._query_providers(predicate)
        if self._permitted_ids is not None:
            matches = tuple(m for m in matches if m.entry.capability_id in self._permitted_ids)
        if self._required_capability_revisions:
            matches = tuple(
                m for m in matches
                if m.entry.capability_id not in self._required_capability_revisions
                or m.entry.revision == self._required_capability_revisions[m.entry.capability_id]
            )
        if depth == 0 and self._required_terminal_entry_key:
            matches = tuple(m for m in matches if m.entry.entry_key == self._required_terminal_entry_key)
        if not matches:
            self._search.diagnostics.add(f"NO_PROVIDER:{predicate.fact_key}")
            if depth == 0:
                self._consider_move_to(predicate)
            return None
        matches = self._rank_matches(matches)
        if len(matches) > self._search_budget.max_branching:
            self._search.diagnostics.add("BRANCHING_BUDGET_TRUNCATED")
            matches = matches[: self._search_budget.max_branching]

        for match in matches:
            self._abort_if_cancelled()
            if self._search.expansions >= self._search_budget.max_expansions:
                if self._allow_partial_collection_stop:
                    self._search.diagnostics.add("SEARCH_EXPANSION_BUDGET_REACHED_WITH_CANDIDATES")
                    return None
                raise SemanticCompositionPlanningError("SC3_SEARCH_EXPANSION_BUDGET_EXHAUSTED")
            self._search.expansions += 1
            entry = match.entry
            if entry.entry_key in capability_stack:
                self._search.diagnostics.add("SEMANTIC_CAPABILITY_CYCLE_DETECTED")
                continue
            if not _context_allows(entry, self._planning_context,
                                   stepwise_prerequisite=self._stepwise and depth > 0):
                self._search.diagnostics.add(f"CONTEXT_MISMATCH:{entry.entry_key}")
                continue
            if self._requirements_conflict(entry):
                self._search.diagnostics.add(f"PRECONDITION_CONFLICT:{entry.entry_key}")
                continue
            if self._provider_conflicts_with_sibling_requirements(entry, predicate, sibling_requirements):
                self._search.diagnostics.add(f"SIBLING_REQUIREMENT_CONFLICT:{entry.entry_key}")
                continue
            effect = self._entry_effect_for(entry, predicate)
            if effect is None:
                continue

            requirements = tuple(
                sorted(
                    (_predicate_from_index_payload(raw) for raw in entry.required_state_predicates),
                    key=lambda item: (item.scene_path, item.operator, _canonical_json(item.expected)),
                )
            )
            def append_provider(resolved):
                if any(item.entry.entry_key == entry.entry_key for item in resolved):
                    self._search.diagnostics.add(f"REPEATED_CAPABILITY_REJECTED:{entry.entry_key}")
                    return None
                if len(resolved) + 1 > self._search_budget.max_steps:
                    self._search.diagnostics.add("SEARCH_STEP_BUDGET_EXHAUSTED")
                    return None
                return continuation((*resolved, _PlannedEntry(entry=entry, establishes=predicate)))

            result = self._resolve_requirements(
                requirements,
                0,
                continuation=append_provider,
                steps=steps,
                depth=depth + 1,
                fact_stack=(*fact_stack, predicate.fact_key),
                capability_stack=(*capability_stack, entry.entry_key),
            )
            if result is not None:
                return result
        return None

    def _final_revision_guard(self) -> None:
        snapshot = self._semantic_index.snapshot(ensure_current=True)
        if _stable_text(snapshot.get("source_registry_revision")) != self._registry_revision:
            raise SemanticCompositionPlanningError("SC3_REGISTRY_REVISION_DRIFT_REPLAN_REQUIRED")
        if _stable_text(snapshot.get("semantic_index_revision")) != self._semantic_index_revision:
            raise SemanticCompositionPlanningError("SC3_SEMANTIC_INDEX_REVISION_DRIFT_REPLAN_REQUIRED")

    def _evaluate_route(
        self,
        steps: tuple[_PlannedEntry, ...],
        states: tuple[str, ...],
        *,
        discovery_index: int,
    ) -> dict[str, Any]:
        """Compute whole-route expected attempt cost, estimated duration, and continuity match."""
        entry_keys = tuple(item.entry.entry_key for item in steps)
        step_costs: list[float] = []
        reliabilities: list[float] = []
        known_duration_ms = 0.0
        known_duration_steps = 0
        for key in entry_keys:
            score = self._experience_scores.get(key)
            raw_rel = score.get("reliability_score", 0.5) if isinstance(score, Mapping) else 0.5
            rel = (
                float(raw_rel)
                if isinstance(raw_rel, (int, float)) and not isinstance(raw_rel, bool) and math.isfinite(raw_rel)
                else 0.5
            )
            clamped_rel = max(MIN_STEP_RELIABILITY_FOR_COST, min(0.99, rel))
            reliabilities.append(rel)
            step_costs.append(1.0 / clamped_rel)
            raw_med = score.get("median_duration_ms") if isinstance(score, Mapping) else None
            if isinstance(raw_med, (int, float)) and not isinstance(raw_med, bool) and math.isfinite(raw_med) and raw_med >= 0:
                known_duration_ms += float(raw_med)
                known_duration_steps += 1
        expected_cost = sum(step_costs)
        estimated_duration_ms = int(round(known_duration_ms)) if known_duration_steps > 0 else None
        dur_sort_key = float(known_duration_ms) if known_duration_steps == len(steps) else float("inf")
        exact_committed = bool(self._preferred_route_keys and entry_keys == self._preferred_route_keys)
        prefix_committed = bool(
            self._preferred_route_keys
            and not exact_committed
            and entry_keys
            and entry_keys[0] == self._preferred_route_keys[0]
            and len(entry_keys) <= len(self._preferred_route_keys)
        )
        return {
            "steps": steps,
            "states": states,
            "entry_keys": entry_keys,
            "step_count": len(steps),
            "expected_cost": expected_cost,
            "min_reliability": min(reliabilities) if reliabilities else 0.5,
            "estimated_duration_ms": estimated_duration_ms,
            "dur_sort_key": dur_sort_key,
            "discovery_index": discovery_index,
            "matches_committed": exact_committed or prefix_committed,
            "exact_committed": exact_committed,
            "sort_key": (round(expected_cost, 6), dur_sort_key, len(steps), discovery_index),
        }

    def _select_best_route(
        self,
        collected: Sequence[tuple[tuple[_PlannedEntry, ...], tuple[str, ...]]],
    ) -> tuple[tuple[_PlannedEntry, ...], tuple[str, ...], dict[str, Any]]:
        """Choose minimum expected-cost route with continuity hysteresis and bounded decision trace."""
        evaluated = [
            self._evaluate_route(steps, states, discovery_index=idx)
            for idx, (steps, states) in enumerate(collected)
        ]
        evaluated.sort(key=lambda item: item["sort_key"])
        best = evaluated[0]
        committed_matches = [item for item in evaluated if item["matches_committed"]]
        committed = (
            next((item for item in committed_matches if item["exact_committed"]), committed_matches[0])
            if committed_matches
            else None
        )

        selected = best
        if committed is not None:
            if committed is best:
                continuity_status = "KEPT_COMMITTED_ROUTE"
            elif best["expected_cost"] + ROUTE_HYSTERESIS_MARGIN < committed["expected_cost"]:
                continuity_status = "SWITCHED_SIGNIFICANTLY_BETTER"
                self._search.diagnostics.add("ROUTE_SWITCHED_BETTER_COST")
            else:
                selected = committed
                continuity_status = "KEPT_COMMITTED_ROUTE_HYSTERESIS"
                self._search.diagnostics.add("ROUTE_CONTINUITY_HYSTERESIS_KEPT")
        elif self._preferred_route_keys:
            continuity_status = "COMMITTED_ROUTE_UNAVAILABLE"
        else:
            continuity_status = "INITIAL_PLAN"

        if len(evaluated) > 1:
            self._search.diagnostics.add("WHOLE_ROUTE_COST_EVALUATED")

        trace_candidates: list[dict[str, Any]] = []
        for item in evaluated[:MAX_TRACE_CANDIDATES]:
            is_selected = item is selected
            if is_selected:
                reason = continuity_status.lower()
            elif committed is not None and item is best and selected is committed:
                reason = "within_hysteresis_margin"
            elif item["step_count"] > selected["step_count"]:
                reason = "more_remaining_steps"
            elif round(item["expected_cost"], 6) > round(selected["expected_cost"], 6):
                reason = "higher_expected_cost"
            elif item["dur_sort_key"] > selected["dur_sort_key"]:
                reason = "slower_estimated_duration"
            else:
                reason = "tie_break_order"
            trace_candidates.append({
                "route": list(item["entry_keys"]),
                "steps": int(item["step_count"]),
                "expected_cost": round(float(item["expected_cost"]), 4),
                "min_reliability": round(float(item["min_reliability"]), 4),
                "estimated_duration_ms": item["estimated_duration_ms"],
                "matches_committed": bool(item["matches_committed"]),
                "selected": is_selected,
                "reason": reason,
            })

        decision_trace = {
            "schema": "sc3_decision_trace_v0_1",
            "selected_route": list(selected["entry_keys"]),
            "selected_cost": round(float(selected["expected_cost"]), 4),
            "selected_steps": int(selected["step_count"]),
            "selected_duration_ms": selected["estimated_duration_ms"],
            "continuity_status": continuity_status,
            "committed_route": list(self._preferred_route_keys),
            "hysteresis_margin": ROUTE_HYSTERESIS_MARGIN,
            "candidates_considered": len(evaluated),
            "candidates": trace_candidates,
        }
        return selected["steps"], selected["states"], decision_trace

    def _result(
        self,
        *,
        ok: bool,
        terminal_reason: str,
        proposal: SemanticCompositionProposal | None,
        decision_trace: Mapping[str, Any] | None = None,
    ) -> SemanticCompositionPlanningResult:
        snap = self._scheduler.snapshot()
        return SemanticCompositionPlanningResult(
            ok=ok,
            terminal_reason=terminal_reason,
            initial_state_revision=self._initial_state_revision,
            final_state=self._state,
            scheduler_status=snap.status,
            operation_receipts=snap.receipts,
            proposal=proposal,
            source_scene_ref=self._scene_ref,
            source_registry_revision=self._registry_revision,
            source_semantic_index_revision=self._semantic_index_revision,
            search_expansions=self._search.expansions,
            runtime_candidate=self._search.runtime_candidate,
            decision_trace=decision_trace,
            diagnostics=tuple(sorted(self._search.diagnostics)),
        )

    def _step_states(self, steps, *, stride_path=""):
        # Compare declared facts, never frame IDs or timestamps. Earlier equality
        # effects predict the state at a later step (e.g. reacquiring a token).
        projected = {}
        for step in steps:
            paths = {raw["scene_path"] for raw in step.entry.required_state_predicates}
            if step.establishes.scene_path == stride_path:
                # A latched direction signal can change without any displacement.
                paths.update(("player.position.x", "player.position.y"))
            else:
                paths.add(step.establishes.scene_path)
            facts = {path: projected[path] if path in projected else _resolve_scene_value(self._scene_state, path)
                     for path in paths}
            yield _stable_id("step", {"entry": step.entry.entry_key, "facts": facts})
            for effect in step.entry.provided_effects:
                if effect["operator"] == "eq":
                    projected[effect["scene_path"]] = (True, effect["expected"])

    def plan(
        self,
        goal_predicate: CanonicalSceneStatePredicate,
        *,
        stepwise: bool = False,
        semantic_target_resolution: Mapping[str, Any] | None = None,
        approach_direction: str = "",
    ) -> SemanticCompositionPlanningResult:
        self._stepwise = stepwise
        self._semantic_target_resolution = semantic_target_resolution
        if not isinstance(goal_predicate, CanonicalSceneStatePredicate):
            raise SemanticCompositionPlanningError("SC3_GOAL_PREDICATE_REQUIRED")
        if goal_predicate.require_fresh is not True:
            raise SemanticCompositionPlanningError("SC3_GOAL_MUST_REQUIRE_FRESH_STATE")

        try:
            self._perform_operation("ASSESS_STATE", subject_ref=goal_predicate.fact_key, result_refs=(self._scene_ref,))
            # A movement flag identifies a provider. Only the spatial resolver
            # can establish arrival, even when the preceding stride was identical.
            stride = (stepwise and approach_direction
                      and goal_predicate.scene_path == f"facts.moved_{approach_direction}")
            if not stride and scene_state_satisfies_predicate(self._scene_state, goal_predicate):
                self._scheduler.finish(reason_code="NO_ACTION")
                return self._result(ok=True, terminal_reason="GOAL_ALREADY_SATISFIED", proposal=None)

            collected: list[tuple[tuple[_PlannedEntry, ...], tuple[str, ...]]] = []
            seen_chains: set[tuple[str, ...]] = set()
            self._allow_partial_collection_stop = False

            def accept_chain(steps):
                chain_states = ()
                if stepwise:
                    chain_states = tuple(self._step_states(
                        steps, stride_path=goal_predicate.scene_path if stride else ""))
                    excluded = any((state,) in self._failed_chains for state in chain_states)
                    if not excluded and ("cycle", chain_states[0]) in self._failed_chains:
                        self._search.diagnostics.add("STEPWISE_STATE_CYCLE")
                        return None
                else:
                    excluded = tuple(step.entry.entry_key for step in steps) in self._failed_chains
                if excluded:
                    self._search.diagnostics.add("PREVIOUS_CHAIN_EFFECT_NOT_OBSERVED")
                    return None
                chain_key = tuple(step.entry.entry_key for step in steps)
                if chain_key not in seen_chains:
                    seen_chains.add(chain_key)
                    collected.append((steps, chain_states))
                    self._allow_partial_collection_stop = True
                if len(collected) >= MAX_EVALUATED_ROUTES:
                    return steps
                return None

            self._resolve_fact(
                goal_predicate,
                sibling_requirements=(goal_predicate,),
                continuation=accept_chain,
                steps=(),
                depth=0,
                fact_stack=(),
                capability_stack=(),
            )
            if not collected:
                if self._search.runtime_candidate:
                    self._scheduler.finish(reason_code="SUSPENDED")
                    return self._result(ok=False, terminal_reason="RUNTIME_CANDIDATE_REQUIRES_BINDING", proposal=None)
                self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
                reason = "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS"
                if "PREVIOUS_CHAIN_EFFECT_NOT_OBSERVED" in self._search.diagnostics:
                    reason = "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT"
                elif "STEPWISE_STATE_CYCLE" in self._search.diagnostics:
                    reason = "STEPWISE_STATE_CYCLE"
                elif any("CONFLICT" in item for item in self._search.diagnostics):
                    reason = "SEMANTIC_CONFLICT_REJECTED"
                elif "SEMANTIC_CYCLE_DETECTED" in self._search.diagnostics or "SEMANTIC_CAPABILITY_CYCLE_DETECTED" in self._search.diagnostics:
                    reason = "SEMANTIC_CYCLE_REJECTED"
                return self._result(ok=False, terminal_reason=reason, proposal=None)

            resolved, states, decision_trace = self._select_best_route(collected)
            self._final_revision_guard()
            steps = tuple(
                SemanticCompositionStep(
                    ordinal=idx + 1,
                    entry_key=item.entry.entry_key,
                    capability_id=item.entry.capability_id,
                    revision=item.entry.revision,
                    content_hash=item.entry.content_hash,
                    establishes_fact_key=item.establishes.fact_key,
                    establishes_scene_path=item.establishes.scene_path,
                    state_key=states[idx] if stepwise else "",
                )
                for idx, item in enumerate(resolved)
            )
            route = steps if stepwise else ()
            if stepwise:
                goal_predicate = resolved[0].establishes
                steps = steps[:1]
            proposal_payload = {
                "goal_ref": self._state.goal_ref,
                "goal_predicate": goal_predicate.to_dict(),
                "source_scene_ref": self._scene_ref,
                "source_registry_revision": self._registry_revision,
                "source_semantic_index_revision": self._semantic_index_revision,
                "steps": [item.to_dict() for item in steps],
                **({"planned_route": [item.to_dict() for item in route]} if route else {}),
            }
            proposal_id = _stable_id("semantic-plan", proposal_payload)
            proposal = SemanticCompositionProposal(
                proposal_id=proposal_id,
                goal_ref=self._state.goal_ref,
                goal_predicate=goal_predicate.to_dict(),
                source_scene_ref=self._scene_ref,
                source_scene_identity=normalize_scene_identity(self._scene_projection["identity"]),
                source_registry_revision=self._registry_revision,
                source_semantic_index_revision=self._semantic_index_revision,
                steps=steps,
                planned_route=route,
                diagnostics=tuple(sorted(self._search.diagnostics)),
                decision_trace=decision_trace,
            )
            candidate = CognitiveCandidateRef(
                candidate_id=proposal_id,
                candidate_kind="PLAN",
                source_ref=proposal_id,
                confidence=1.0,
                evidence_refs=(),
                applicability="APPLICABLE",
            )
            self._perform_operation(
                "FORM_PLAN_CANDIDATE",
                subject_ref=proposal_id,
                result_refs=(proposal_id,),
                plan_candidate=candidate,
            )
            self._scheduler.finish(reason_code="COMPLETED")
            return self._result(
                ok=True,
                terminal_reason="COMPOSITION_PROPOSAL_FORMED",
                proposal=proposal,
                decision_trace=decision_trace,
            )
        except SemanticCompositionPlanningError as exc:
            reason = str(exc)
            snap = self._scheduler.snapshot()
            if snap.status == "OPEN":
                if reason == "SC3_CANCELLED":
                    self._scheduler.cancel(reason_code="SC3_CANCELLED")
                elif "TIMED_OUT" in reason:
                    # Scheduler may already be timed out; poll seals it if deadline elapsed.
                    self._scheduler.poll()
                elif reason in {"SC3_REGISTRY_REVISION_DRIFT_REPLAN_REQUIRED", "SC3_SEMANTIC_INDEX_REVISION_DRIFT_REPLAN_REQUIRED"}:
                    self._scheduler.finish(reason_code="SUSPENDED")
                else:
                    self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
            return self._result(ok=False, terminal_reason=reason, proposal=None)


__all__ = [
    "SEMANTIC_COMPOSITION_PROPOSAL_SCHEMA",
    "SEMANTIC_COMPOSITION_RESULT_SCHEMA",
    "SEMANTIC_COMPOSITION_CONTRACT",
    "SemanticCompositionPlanningError",
    "SemanticCompositionSearchBudget",
    "SemanticCompositionStep",
    "SemanticCompositionProposal",
    "SemanticCompositionPlanningResult",
    "BoundedSemanticCompositionPlanner",
    "scene_state_satisfies_predicate",
]
