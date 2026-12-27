from __future__ import annotations

"""SA1 product-owned activation of the sealed SC3 semantic composition planner.

This module is deliberately a *cognition proposal bridge*, not a runtime.  It takes one
fresh SceneState supplied by an existing Resident/product observation authority, one
explicit typed goal predicate, and one product-owned applicability context.  It then
creates a fresh bounded D1 CognitiveState and delegates all semantic search to the
already-sealed SC3 ``BoundedSemanticCompositionPlanner``.

The result is proposal-only.  SA1 cannot materialize a Blueprint, create a RuntimePlan,
submit a canonical run, invoke the Runner, own Capture/Input/Controller authority, or
perform automatic retries.  SA2 is intentionally left as the later explicit
proposal-admission/materialization bridge.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import threading
import uuid
from typing import Any, Mapping

from automation_studio.background_work_diagnostics import observe_background_work
from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.learned_capability_semantic_contract import (
    CanonicalSceneStatePredicate,
    normalize_scene_state_predicate,
)
from automation_studio.semantic_composition_planner import (
    observed_destination_goal,
    BoundedSemanticCompositionPlanner,
    SemanticCompositionPlanningResult,
    SemanticCompositionProposal,
    SemanticCompositionSearchBudget,
)


COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_SCHEMA = "cognition_semantic_composition_activation_v0_1"
COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_CONTRACT = (
    "product_owned_fresh_scene_exact_semantic_index_bounded_d1_d2_sc3_proposal_only_"
    "no_blueprint_materialization_no_runtimeplan_no_runner_no_input_no_capture_no_retry_v0_1"
)

SA1_COMPOSITION_PROPOSAL_FORMED = "SA1_COMPOSITION_PROPOSAL_FORMED"
SA1_COMPOSITION_NO_PROPOSAL = "SA1_COMPOSITION_NO_PROPOSAL"
SA1_COMPOSITION_ACTIVATION_FAILED = "SA1_COMPOSITION_ACTIVATION_FAILED"
SA1_SCENE_NOT_FRESH = "SA1_SCENE_NOT_FRESH"
SA1_PRODUCT_CONTEXT_REQUIRED = "SA1_PRODUCT_CONTEXT_REQUIRED"
SA1_GOAL_CONTEXT_MISMATCH = "SA1_GOAL_CONTEXT_MISMATCH"
SA1_GOAL_PREDICATE_INVALID = "SA1_GOAL_PREDICATE_INVALID"
SA1_PLANNING_CONTEXT_INVALID = "SA1_PLANNING_CONTEXT_INVALID"

DEFAULT_SA1_DELIBERATION_BUDGET = DeliberationBudget(
    max_cycles=32,
    wall_clock_ms=10_000,
    max_memory_queries=0,
    max_capability_queries=24,
    max_model_calls=0,
    max_external_consults=0,
    max_observation_requests=0,
)
DEFAULT_SA1_SEARCH_BUDGET = SemanticCompositionSearchBudget(
    max_depth=8,
    max_branching=8,
    max_expansions=128,
    max_steps=16,
)


COGNITION_SEMANTIC_COMPOSITION_ENVELOPE_SCHEMA = "cognition_semantic_composition_envelope_v0_1"
COGNITION_SEMANTIC_COMPOSITION_CLAIM_SCHEMA = "cognition_semantic_composition_claim_v0_1"
SA1_COMPOSITION_CLAIMED = "SA1_COMPOSITION_CLAIMED"
SA1_COMPOSITION_CLAIM_UNAVAILABLE = "SA1_COMPOSITION_CLAIM_UNAVAILABLE"
SA1_COMPOSITION_CLAIM_MISMATCH = "SA1_COMPOSITION_CLAIM_MISMATCH"
SA1_COMPOSITION_ALREADY_CLAIMED = "SA1_COMPOSITION_ALREADY_CLAIMED"


@dataclass(frozen=True, slots=True)
class CognitionSemanticCompositionEnvelope:
    """Process-local immutable handoff from SA1 into explicit SA2 admission."""

    activation_ref: str
    goal_ref: str
    root_request_id: str
    goal_predicate: CanonicalSceneStatePredicate
    goal_intent: str
    composition_family: str
    side_effect_policy: str
    product_context: CognitionCandidateApplicabilityContext
    source_scene_state: Mapping[str, Any]
    proposal: SemanticCompositionProposal
    permitted_ids: tuple[str, ...] | None = None
    required_capability_revisions: Mapping[str, str] = field(default_factory=dict)
    required_terminal_entry_key: str = ""
    failed_chains: frozenset[tuple[str, ...]] = frozenset()
    experience_scores: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    preferred_route_keys: tuple[str, ...] = ()
    confirmed_entry: LearnedCapabilityRegistryEntry | None = None
    confirmed_registry_revision: str = ""
    confirmed_registry_root: str = ""
    search_step: Mapping[str, Any] = field(default_factory=dict)
    schema: str = COGNITION_SEMANTIC_COMPOSITION_ENVELOPE_SCHEMA
    candidate_only: bool = True
    execution_authority: bool = False
    runtime_plan_authority: bool = False
    input_authority: bool = False

    @property
    def approach_direction(self) -> str:
        if self.search_step.get("phase") == "RESOLVED" and self.search_step.get("active"):
            return self.search_step["direction"]
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "activation_ref": self.activation_ref,
            "goal_ref": self.goal_ref,
            "root_request_id": self.root_request_id,
            "goal_predicate": self.goal_predicate.to_dict(),
            "goal_intent": self.goal_intent,
            "composition_family": self.composition_family,
            "side_effect_policy": self.side_effect_policy,
            "product_context": self.product_context.to_dict(),
            "source_scene_state": deepcopy(dict(self.source_scene_state or {})),
            "proposal": self.proposal.to_dict(),
            "confirmed_entry": self.confirmed_entry.to_dict() if self.confirmed_entry is not None else None,
            "confirmed_registry_revision": self.confirmed_registry_revision,
            "confirmed_registry_root": self.confirmed_registry_root,
            **({"search_step": deepcopy(dict(self.search_step))} if self.search_step else {}),
            "candidate_only": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


@dataclass(frozen=True, slots=True)
class CognitionSemanticCompositionClaim:
    claimed: bool
    reason: str
    claim_token: str = ""
    envelope: CognitionSemanticCompositionEnvelope | None = None
    schema: str = COGNITION_SEMANTIC_COMPOSITION_CLAIM_SCHEMA
    single_holder: bool = True
    queue_created: bool = False
    worker_created: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "claimed": bool(self.claimed),
            "reason": self.reason,
            "claim_token": self.claim_token,
            "proposal_id": self.envelope.proposal.proposal_id if self.envelope is not None else "",
            "single_holder": True,
            "queue_created": False,
            "worker_created": False,
        }


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_ref(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}:sha256:" + sha256(_canonical_json(dict(payload)).encode("utf-8")).hexdigest()


def _normalize_goal_predicate(value: CanonicalSceneStatePredicate | Mapping[str, Any]) -> CanonicalSceneStatePredicate:
    if isinstance(value, CanonicalSceneStatePredicate):
        predicate = value
    elif isinstance(value, Mapping):
        raw = dict(value)
        # Accept either the SC1 serialized predicate or the compact source shape.
        if _stable_text(raw.get("schema")):
            raw = {
                "scene_path": raw.get("scene_path"),
                "operator": raw.get("operator"),
                "expected": deepcopy(raw.get("expected")),
                "require_fresh": raw.get("require_fresh", True),
                "scope": raw.get("scope", "scene"),
            }
        try:
            predicate = normalize_scene_state_predicate(
                raw,
                kind_required=_stable_text(raw.get("kind")) != "",
            )
        except Exception as exc:  # stable SA1 boundary over SC1 diagnostics
            raise ValueError(f"{SA1_GOAL_PREDICATE_INVALID}:{exc}") from exc
    else:
        raise ValueError(SA1_GOAL_PREDICATE_INVALID)
    if predicate.require_fresh is not True:
        raise ValueError(SA1_GOAL_PREDICATE_INVALID)
    return predicate


def _planning_context(
    *,
    product_context: CognitionCandidateApplicabilityContext,
    goal_intent: str,
    composition_family: str,
    side_effect_policy: str,
) -> dict[str, Any]:
    if not isinstance(product_context, CognitionCandidateApplicabilityContext):
        raise ValueError(SA1_PRODUCT_CONTEXT_REQUIRED)
    if (
        product_context.product_owned is not True
        or product_context.caller_declared is not False
        or product_context.cognition_declared is not False
    ):
        raise ValueError(SA1_PRODUCT_CONTEXT_REQUIRED)
    values = {
        "learning_scope_id": _stable_text(product_context.learning_scope_id),
        "environment_contract_id": _stable_text(product_context.environment_contract_id),
        "composition_family": _stable_text(composition_family),
        "goal_intent": _stable_text(goal_intent),
        "side_effect_policy": _stable_text(side_effect_policy),
    }
    if any(not value for value in values.values()):
        raise ValueError(SA1_PLANNING_CONTEXT_INVALID)
    return values


@dataclass(frozen=True, slots=True)
class CognitionSemanticCompositionActivationResult:
    ok: bool
    activated: bool
    reason: str
    activation_ref: str
    goal_ref: str
    source_run_id: str
    planning_result: Mapping[str, Any] = field(default_factory=dict)
    proposal: Mapping[str, Any] = field(default_factory=dict)
    schema: str = COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_SCHEMA
    contract: str = COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_CONTRACT
    proposal_only: bool = True
    execution_authority: bool = False
    runtime_plan_authority: bool = False
    runner_authority: bool = False
    controller_authority: bool = False
    input_authority: bool = False
    capture_authority: bool = False
    arbiter_submission: bool = False
    blueprint_materialization: bool = False
    product_run_submission: bool = False
    automatic_retry: bool = False
    background_thread_present: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "activated": bool(self.activated),
            "reason": self.reason,
            "activation_ref": self.activation_ref,
            "goal_ref": self.goal_ref,
            "source_run_id": self.source_run_id,
            "planning_result": deepcopy(dict(self.planning_result or {})),
            "proposal": deepcopy(dict(self.proposal or {})),
            "proposal_only": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "arbiter_submission": False,
            "blueprint_materialization": False,
            "product_run_submission": False,
            "automatic_retry": False,
            "background_thread_present": False,
        }


class CognitionSemanticCompositionActivation:
    """One bounded product-owned activation of the existing SC3 planner."""

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    controller_authority = False
    input_authority = False
    capture_authority = False
    arbiter_submission = False
    blueprint_materialization = False
    product_run_submission = False
    automatic_retry = False
    background_thread_present = False

    def __init__(self, *, semantic_index: Any) -> None:
        if not hasattr(semantic_index, "snapshot") or not hasattr(semantic_index, "capabilities_providing"):
            raise ValueError("SA1_SEMANTIC_INDEX_READ_PORT_REQUIRED")
        self._semantic_index = semantic_index
        self._lock = threading.RLock()
        self._latest_envelope: CognitionSemanticCompositionEnvelope | None = None
        self._claim_token = ""
        self._claim_proposal_id = ""

    @staticmethod
    def _copy_envelope(envelope: CognitionSemanticCompositionEnvelope) -> CognitionSemanticCompositionEnvelope:
        return CognitionSemanticCompositionEnvelope(
            activation_ref=envelope.activation_ref,
            goal_ref=envelope.goal_ref,
            root_request_id=envelope.root_request_id,
            goal_predicate=envelope.goal_predicate,
            goal_intent=envelope.goal_intent,
            composition_family=envelope.composition_family,
            side_effect_policy=envelope.side_effect_policy,
            product_context=envelope.product_context,
            source_scene_state=deepcopy(dict(envelope.source_scene_state or {})),
            proposal=envelope.proposal,
            permitted_ids=envelope.permitted_ids,
            required_capability_revisions=dict(envelope.required_capability_revisions or {}),
            required_terminal_entry_key=envelope.required_terminal_entry_key,
            failed_chains=envelope.failed_chains,
            experience_scores=deepcopy(dict(envelope.experience_scores or {})),
            preferred_route_keys=tuple(envelope.preferred_route_keys or ()),
            confirmed_entry=deepcopy(envelope.confirmed_entry),
            confirmed_registry_revision=envelope.confirmed_registry_revision,
            confirmed_registry_root=envelope.confirmed_registry_root,
            search_step=deepcopy(dict(envelope.search_step or {})),
        )

    def latest_proposal_envelope(self) -> CognitionSemanticCompositionEnvelope | None:
        with self._lock:
            if self._latest_envelope is None:
                return None
            return self._copy_envelope(self._latest_envelope)

    def claim_latest_proposal(self, *, expected_proposal_id: str = "") -> CognitionSemanticCompositionClaim:
        with self._lock:
            envelope = self._latest_envelope
            if envelope is None:
                return CognitionSemanticCompositionClaim(False, SA1_COMPOSITION_CLAIM_UNAVAILABLE)
            if _stable_text(expected_proposal_id) and envelope.proposal.proposal_id != _stable_text(expected_proposal_id):
                return CognitionSemanticCompositionClaim(False, SA1_COMPOSITION_CLAIM_MISMATCH)
            if self._claim_token:
                return CognitionSemanticCompositionClaim(False, SA1_COMPOSITION_ALREADY_CLAIMED)
            token = f"sa1-semantic-claim:{uuid.uuid4().hex}"
            self._claim_token = token
            self._claim_proposal_id = envelope.proposal.proposal_id
            return CognitionSemanticCompositionClaim(
                True, SA1_COMPOSITION_CLAIMED, claim_token=token, envelope=self._copy_envelope(envelope)
            )

    def release_latest_proposal_claim(self, claim_token: str) -> bool:
        with self._lock:
            if not self._claim_token or self._claim_token != _stable_text(claim_token):
                return False
            self._claim_token = ""
            self._claim_proposal_id = ""
            return True

    def retire_latest_proposal(self, *, proposal_id: str, claim_token: str) -> bool:
        with self._lock:
            if not self._claim_token or self._claim_token != _stable_text(claim_token):
                return False
            if self._latest_envelope is None or self._latest_envelope.proposal.proposal_id != _stable_text(proposal_id):
                return False
            self._latest_envelope = None
            self._claim_token = ""
            self._claim_proposal_id = ""
            return True

    def plan_for_revalidation(
        self,
        *,
        envelope: CognitionSemanticCompositionEnvelope,
        scene_state: Mapping[str, Any],
        product_context: CognitionCandidateApplicabilityContext,
        deliberation_budget: DeliberationBudget | None = None,
        search_budget: SemanticCompositionSearchBudget | None = None,
        monotonic_ms=None,
        cancel_requested=None,
    ) -> SemanticCompositionPlanningResult:
        context = _planning_context(
            product_context=product_context,
            goal_intent=envelope.goal_intent,
            composition_family=envelope.composition_family,
            side_effect_policy=envelope.side_effect_policy,
        )
        state = create_cognitive_state(goal_ref=envelope.goal_ref, root_request_id=envelope.root_request_id)
        planner = BoundedSemanticCompositionPlanner(
            initial_state=state,
            deliberation_budget=deliberation_budget or DEFAULT_SA1_DELIBERATION_BUDGET,
            search_budget=search_budget or DEFAULT_SA1_SEARCH_BUDGET,
            semantic_index=self._semantic_index,
            scene_state=scene_state,
            planning_context=context,
            permitted_ids=envelope.permitted_ids,
            required_capability_revisions=envelope.required_capability_revisions,
            required_terminal_entry_key=envelope.required_terminal_entry_key,
            failed_chains=envelope.failed_chains,
            experience_scores=envelope.experience_scores,
            preferred_route_keys=envelope.preferred_route_keys,
            monotonic_ms=monotonic_ms,
            cancel_requested=cancel_requested,
        )
        return planner.plan(envelope.goal_predicate, stepwise=bool(envelope.proposal.planned_route),
                            approach_direction=envelope.approach_direction)

    def _plan_navigation_step(
        self,
        *,
        scene_state: Mapping[str, Any],
        product_context: CognitionCandidateApplicabilityContext,
        base_context: Mapping[str, Any],
        goal_ref: str,
        root_request_id: str,
        query: Any,
        resolution: Any,
        permitted_ids: tuple[str, ...] | None,
        required_capability_revisions: Mapping[str, str] | None,
        required_terminal_entry_key: str,
        failed_chains: frozenset[tuple[str, ...]],
        experience_scores: Mapping[str, Mapping[str, Any]] | None,
        preferred_route_keys: tuple[str, ...],
        stepwise: bool,
        deliberation_budget: DeliberationBudget | None,
        search_budget: SemanticCompositionSearchBudget | None,
        monotonic_ms: Any,
        cancel_requested: Any,
    ) -> tuple[SemanticCompositionPlanningResult | None, CanonicalSceneStatePredicate | None, dict[str, Any], str, str]:
        """Resolve the current spatial subgoal against approved SC3 providers."""
        from automation_studio.semantic_navigation_target import (
            search_plan_candidate_directions,
            search_sector_predicates_for_direction,
        )

        search_plan = resolution.search_plan if isinstance(resolution.search_plan, Mapping) else {}
        phase = resolution.status
        if phase == "RESOLVED":
            direction = resolution.selected["cardinal_direction"]
            choices = [(direction, {"scene_path": f"facts.moved_{direction}", "operator": "eq", "expected": True})]
        elif phase == "AT_TARGET_EFFECT_NOT_SATISFIED":
            choices = [("", query.arrival_effect_predicate)]
        else:
            choices = [(d, pred) for d in search_plan_candidate_directions(search_plan)
                       for pred in search_sector_predicates_for_direction(d)]
        for direction, raw_pred in choices:
            search_pred = _normalize_goal_predicate(raw_pred)
            matches = self._semantic_index.capabilities_providing(search_pred, ensure_current=True)
            if permitted_ids is not None:
                matches = tuple(m for m in matches if m.entry.capability_id in permitted_ids)
            if required_capability_revisions:
                matches = tuple(
                    m for m in matches
                    if m.entry.capability_id not in required_capability_revisions
                    or m.entry.revision == required_capability_revisions[m.entry.capability_id]
                )
            if required_terminal_entry_key:
                matches = tuple(m for m in matches if m.entry.entry_key == required_terminal_entry_key)
            if not matches:
                continue
            # Try caller's context first, then compatible authorized context
            # constraints declared by matched permitted search capabilities
            # (never relaxing side_effect_policy, scope, or permitted_ids).
            candidate_contexts: list[tuple[dict[str, Any], str, str]] = [
                (dict(base_context), str(base_context["goal_intent"]), str(base_context["composition_family"]))
            ]
            seen_ctx = {(str(base_context["goal_intent"]), str(base_context["composition_family"]))}
            for match in matches:
                entry = match.entry
                ctx_goal_intent = str(base_context["goal_intent"])
                ctx_family = str(base_context["composition_family"])
                for constraint in entry.context_constraints:
                    ckey = _stable_text(constraint.get("key"))
                    cop = _stable_text(constraint.get("operator"))
                    cexp = constraint.get("expected")
                    if ckey == "composition_family":
                        if cop == "eq" and _stable_text(cexp):
                            ctx_family = _stable_text(cexp)
                        elif cop == "one_of" and isinstance(cexp, (list, tuple)) and cexp:
                            ctx_family = _stable_text(cexp[0])
                    elif ckey == "goal_intent":
                        if cop == "eq" and _stable_text(cexp):
                            ctx_goal_intent = _stable_text(cexp)
                        elif cop == "one_of" and isinstance(cexp, (list, tuple)) and cexp:
                            ctx_goal_intent = _stable_text(cexp[0])
                pair = (ctx_goal_intent, ctx_family)
                if pair not in seen_ctx and ctx_goal_intent and ctx_family:
                    seen_ctx.add(pair)
                    ctx_copy = dict(base_context)
                    ctx_copy["goal_intent"] = ctx_goal_intent
                    ctx_copy["composition_family"] = ctx_family
                    candidate_contexts.append((ctx_copy, ctx_goal_intent, ctx_family))

            for search_ctx, search_intent, search_family in candidate_contexts:
                state = create_cognitive_state(goal_ref=goal_ref, root_request_id=root_request_id)
                planner = BoundedSemanticCompositionPlanner(
                    initial_state=state,
                    deliberation_budget=deliberation_budget or DEFAULT_SA1_DELIBERATION_BUDGET,
                    search_budget=search_budget or DEFAULT_SA1_SEARCH_BUDGET,
                    semantic_index=self._semantic_index,
                    scene_state=scene_state,
                    planning_context=search_ctx,
                    permitted_ids=permitted_ids,
                    required_capability_revisions=required_capability_revisions,
                    required_terminal_entry_key=required_terminal_entry_key,
                    failed_chains=failed_chains,
                    experience_scores=experience_scores,
                    preferred_route_keys=preferred_route_keys,
                    monotonic_ms=monotonic_ms,
                    cancel_requested=cancel_requested,
                )
                planned = planner.plan(search_pred, stepwise=stepwise,
                                       approach_direction=direction if phase == "RESOLVED" else "")
                if planned.ok and planned.proposal is not None:
                    step_meta = {
                        "active": phase != "AT_TARGET_EFFECT_NOT_SATISFIED",
                        "phase": phase,
                        "selected": resolution.selected,
                        "strategy": search_plan.get("strategy", ""),
                        "direction": direction,
                        "target_role": query.target_role,
                        "search_predicate": search_pred.to_dict(),
                        "target_query": query.to_dict(),
                        "unexplored_sectors": list(search_plan.get("unexplored_sectors") or ()),
                        "observed_sectors": list(query.observed_sectors),
                        "execution_authority": False,
                    }
                    return planned, search_pred, step_meta, search_intent, search_family
        return None, None, {}, "", ""

    @observe_background_work("execution_prepare.activation.activate")
    def activate(
        self,
        *,
        scene_state: Mapping[str, Any],
        product_context: CognitionCandidateApplicabilityContext,
        goal_ref: str,
        goal_predicate: CanonicalSceneStatePredicate | Mapping[str, Any],
        goal_intent: str,
        composition_family: str,
        side_effect_policy: str,
        root_request_id: str = "",
        permitted_ids: tuple[str, ...] | None = None,
        required_capability_revisions: Mapping[str, str] | None = None,
        required_terminal_entry_key: str = "",
        failed_chains: frozenset[tuple[str, ...]] = frozenset(),
        experience_scores: Mapping[str, Mapping[str, Any]] | None = None,
        preferred_route_keys: tuple[str, ...] = (),
        stepwise: bool = False,
        observed_sectors: tuple[str, ...] = (),
        confirmed_entry: LearnedCapabilityRegistryEntry | None = None,
        confirmed_registry_revision: str = "",
        confirmed_registry_root: str = "",
        deliberation_budget: DeliberationBudget | None = None,
        search_budget: SemanticCompositionSearchBudget | None = None,
        monotonic_ms=None,
        cancel_requested=None,
    ) -> CognitionSemanticCompositionActivationResult:
        goal = _stable_text(goal_ref)
        source_run_id = _stable_text(getattr(product_context, "source_run_id", ""))
        activation_ref = _stable_ref(
            "cognition-semantic-composition-activation",
            {
                "goal_ref": goal,
                "root_request_id": _stable_text(root_request_id),
                "source_run_id": source_run_id,
            },
        )
        try:
            if not goal:
                raise ValueError("SA1_GOAL_REF_REQUIRED")
            if not isinstance(scene_state, Mapping) or scene_state.get("fresh") is not True:
                raise ValueError(SA1_SCENE_NOT_FRESH)
            context = _planning_context(
                product_context=product_context,
                goal_intent=goal_intent,
                composition_family=composition_family,
                side_effect_policy=side_effect_policy,
            )
            context_goal = _stable_text(product_context.goal_id)
            if context_goal and context_goal != goal:
                raise ValueError(SA1_GOAL_CONTEXT_MISMATCH)
            target_resolution_payload: dict[str, Any] | None = None
            target_resolution_arg: Mapping[str, Any] | None = None
            search_step_meta: dict[str, Any] = {}
            effective_goal_intent = _stable_text(goal_intent)
            effective_composition_family = _stable_text(composition_family)
            planned_override: SemanticCompositionPlanningResult | None = None
            at_target_fallback_reason = ""
            if isinstance(goal_predicate, Mapping) and goal_predicate.get("kind") == "semantic_navigation_target":
                from automation_studio.semantic_navigation_target import (
                    SemanticNavigationTargetQuery,
                    resolve_semantic_navigation_target,
                )
                query_payload = dict(goal_predicate)
                if observed_sectors:
                    merged_sectors = list(dict.fromkeys([
                        *(query_payload.get("observed_sectors") or ()),
                        *observed_sectors,
                    ]))
                    query_payload["observed_sectors"] = merged_sectors
                query = SemanticNavigationTargetQuery.from_dict(query_payload)
                resolution = resolve_semantic_navigation_target(
                    scene_state,
                    query,
                    previous_selection=goal_predicate.get("previous_selection"),
                )
                target_resolution_payload = resolution.to_dict()
                if resolution.status in {"GOAL_SATISFIED", "ALREADY_AT_TARGET"}:
                    return CognitionSemanticCompositionActivationResult(
                        ok=True,
                        activated=False,
                        reason="GOAL_ALREADY_SATISFIED",
                        activation_ref=activation_ref,
                        goal_ref=goal,
                        source_run_id=source_run_id,
                        planning_result={
                            "ok": True,
                            "terminal_reason": "GOAL_ALREADY_SATISFIED",
                            "target_resolution": target_resolution_payload,
                            "diagnostics": [],
                            "runtime_candidate": None,
                        },
                        proposal={},
                    )
                if (resolution.status == "AT_TARGET_EFFECT_NOT_SATISFIED"
                        and (goal_intent, composition_family) != ("reach_destination", "navigation")):
                    # Player is already within stop_radius; plan an approved skill that
                    # satisfies arrival_effect_predicate directly (no redundant MoveTo).
                    predicate = _normalize_goal_predicate(query.arrival_effect_predicate)
                    search_step_meta = {"phase": resolution.status, "selected": resolution.selected, "target_query": query.to_dict()}
                    at_target_fallback_reason = "NAVIGATION_TARGET_AT_TARGET_EFFECT_NOT_SATISFIED"
                elif resolution.status != "RESOLVED" or stepwise:
                    search_plan = resolution.search_plan if isinstance(resolution.search_plan, Mapping) else {}
                    strategy = _stable_text(search_plan.get("strategy"))
                    if strategy == "REOBSERVE_IN_PLACE":
                        return CognitionSemanticCompositionActivationResult(
                            ok=True,
                            activated=False,
                            reason="NAVIGATION_TARGET_REOBSERVE_IN_PLACE",
                            activation_ref=activation_ref,
                            goal_ref=goal,
                            source_run_id=source_run_id,
                            planning_result={
                                "ok": False,
                                "terminal_reason": "NAVIGATION_TARGET_REOBSERVE_IN_PLACE",
                                "target_resolution": target_resolution_payload,
                                "search_plan": deepcopy(dict(search_plan)),
                                "diagnostics": [],
                                "runtime_candidate": None,
                            },
                            proposal={},
                        )
                    if strategy == "EXHAUSTED_LOCAL_SECTORS_REOBSERVE" or bool(search_plan.get("search_exhausted", False)):
                        return CognitionSemanticCompositionActivationResult(
                            ok=True,
                            activated=False,
                            reason="NAVIGATION_TARGET_SEARCH_EXHAUSTED",
                            activation_ref=activation_ref,
                            goal_ref=goal,
                            source_run_id=source_run_id,
                            planning_result={
                                "ok": False,
                                "terminal_reason": "NAVIGATION_TARGET_SEARCH_EXHAUSTED",
                                "target_resolution": target_resolution_payload,
                                "search_plan": deepcopy(dict(search_plan)),
                                "diagnostics": [],
                                "runtime_candidate": None,
                            },
                            proposal={},
                        )
                    planned_search, search_pred, step_meta, s_intent, s_family = self._plan_navigation_step(
                        scene_state=scene_state,
                        product_context=product_context,
                        base_context=context,
                        goal_ref=goal,
                        root_request_id=_stable_text(root_request_id),
                        query=query,
                        resolution=resolution,
                        permitted_ids=permitted_ids,
                        required_capability_revisions=required_capability_revisions,
                        required_terminal_entry_key=required_terminal_entry_key,
                        failed_chains=failed_chains,
                        experience_scores=experience_scores,
                        preferred_route_keys=preferred_route_keys,
                        stepwise=stepwise,
                        deliberation_budget=deliberation_budget,
                        search_budget=search_budget,
                        monotonic_ms=monotonic_ms,
                        cancel_requested=cancel_requested,
                    )
                    if planned_search is not None and search_pred is not None:
                        planned_override = planned_search
                        predicate = search_pred
                        search_step_meta = step_meta
                        effective_goal_intent = s_intent
                        effective_composition_family = s_family
                    else:
                        return CognitionSemanticCompositionActivationResult(
                            ok=True,
                            activated=False,
                            reason=("NAVIGATION_APPROACH_SKILL_REQUIRED" if resolution.status == "RESOLVED" else f"NAVIGATION_TARGET_{resolution.status}"),
                            activation_ref=activation_ref,
                            goal_ref=goal,
                            source_run_id=source_run_id,
                            planning_result={
                                "ok": False,
                                "terminal_reason": f"NAVIGATION_TARGET_{resolution.status}",
                                "target_resolution": target_resolution_payload,
                                **({"search_plan": deepcopy(dict(search_plan)),
                                    "search_resolution_reason": "SEARCH_CAPABILITY_UNAVAILABLE"} if search_plan else {}),
                                "diagnostics": [f"MISSING_SCENE_PATH:{p}" for p in resolution.missing_scene_paths],
                                "runtime_candidate": None,
                            },
                            proposal={},
                        )
                else:
                    selected = dict(resolution.selected or {})
                    selected["stop_radius_px"] = query.stop_radius_px
                    target_resolution_payload["selected"] = selected
                    target_resolution_arg = target_resolution_payload
                    if query.arrival_effect_predicate is not None:
                        predicate = _normalize_goal_predicate(query.arrival_effect_predicate)
                    else:
                        tx = float(selected["position"]["x"])
                        ty = float(selected["position"]["y"])
                        predicate = CanonicalSceneStatePredicate(
                            "player.position",
                            "within_radius_2d",
                            {"x": tx, "y": ty, "radius": float(query.stop_radius_px)},
                        )
            else:
                predicate = (observed_destination_goal(scene_state)
                             if goal_predicate == {"kind": "observed_horizontal_destination"}
                             else _normalize_goal_predicate(goal_predicate))
            if planned_override is not None:
                planned = planned_override
            else:
                state = create_cognitive_state(
                    goal_ref=goal,
                    root_request_id=_stable_text(root_request_id),
                )
                planner = BoundedSemanticCompositionPlanner(
                    initial_state=state,
                    deliberation_budget=deliberation_budget or DEFAULT_SA1_DELIBERATION_BUDGET,
                    search_budget=search_budget or DEFAULT_SA1_SEARCH_BUDGET,
                    semantic_index=self._semantic_index,
                    scene_state=scene_state,
                    planning_context=context,
                    permitted_ids=permitted_ids,
                    required_capability_revisions=required_capability_revisions,
                    required_terminal_entry_key=required_terminal_entry_key,
                    failed_chains=failed_chains,
                    experience_scores=experience_scores,
                    preferred_route_keys=preferred_route_keys,
                    monotonic_ms=monotonic_ms,
                    cancel_requested=cancel_requested,
                )
                planned = planner.plan(
                    predicate,
                    stepwise=stepwise,
                    semantic_target_resolution=target_resolution_arg,
                )
            payload = planned.to_dict()
            if target_resolution_payload is not None:
                payload["target_resolution"] = target_resolution_payload
                if isinstance(target_resolution_payload.get("search_plan"), Mapping):
                    payload["search_plan"] = deepcopy(dict(target_resolution_payload["search_plan"]))
            if search_step_meta:
                payload["search_step"] = deepcopy(search_step_meta)
            proposal = planned.proposal.to_dict() if planned.proposal is not None else {}
            formed = bool(planned.ok and planned.proposal is not None)
            if not formed and at_target_fallback_reason:
                reason = at_target_fallback_reason
                payload["terminal_reason"] = reason
            else:
                reason = SA1_COMPOSITION_PROPOSAL_FORMED if formed else (planned.terminal_reason or SA1_COMPOSITION_NO_PROPOSAL)
            if formed and planned.proposal is not None:
                if confirmed_entry is not None:
                    if (
                        not confirmed_registry_root
                        or planned.proposal.source_registry_revision != confirmed_registry_revision
                        or not any(
                            (step.entry_key, step.capability_id, step.revision, step.content_hash)
                            == (confirmed_entry.entry_key, confirmed_entry.capability_id,
                                confirmed_entry.revision, confirmed_entry.content_hash)
                            for step in planned.proposal.steps
                        )
                    ):
                        raise ValueError("SA1_CONFIRMED_SKILL_IDENTITY_MISMATCH")
                envelope = CognitionSemanticCompositionEnvelope(
                    activation_ref=activation_ref,
                    goal_ref=goal,
                    root_request_id=_stable_text(root_request_id),
                    goal_predicate=predicate,
                    goal_intent=effective_goal_intent,
                    composition_family=effective_composition_family,
                    side_effect_policy=_stable_text(side_effect_policy),
                    product_context=product_context,
                    source_scene_state=deepcopy(dict(scene_state)),
                    proposal=planned.proposal,
                    permitted_ids=permitted_ids,
                    required_capability_revisions=dict(required_capability_revisions or {}),
                    required_terminal_entry_key=_stable_text(required_terminal_entry_key),
                    failed_chains=failed_chains,
                    experience_scores=deepcopy(dict(experience_scores or {})),
                    preferred_route_keys=tuple(preferred_route_keys or ()),
                    confirmed_entry=confirmed_entry,
                    confirmed_registry_revision=confirmed_registry_revision,
                    confirmed_registry_root=confirmed_registry_root,
                    search_step=deepcopy(search_step_meta),
                )
                with self._lock:
                    self._latest_envelope = envelope
                    self._claim_token = ""
                    self._claim_proposal_id = ""
            return CognitionSemanticCompositionActivationResult(
                ok=bool(planned.ok) if not (not formed and at_target_fallback_reason) else True,
                activated=formed,
                reason=reason,
                activation_ref=activation_ref,
                goal_ref=goal,
                source_run_id=source_run_id,
                planning_result=payload,
                proposal=proposal,
            )
        except Exception as exc:
            detail = _stable_text(exc)
            return CognitionSemanticCompositionActivationResult(
                ok=False,
                activated=False,
                reason=detail or SA1_COMPOSITION_ACTIVATION_FAILED,
                activation_ref=activation_ref,
                goal_ref=goal,
                source_run_id=source_run_id,
            )


__all__ = [
    "COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_SCHEMA",
    "COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_CONTRACT",
    "SA1_COMPOSITION_PROPOSAL_FORMED",
    "SA1_COMPOSITION_NO_PROPOSAL",
    "SA1_COMPOSITION_ACTIVATION_FAILED",
    "SA1_SCENE_NOT_FRESH",
    "SA1_PRODUCT_CONTEXT_REQUIRED",
    "SA1_GOAL_CONTEXT_MISMATCH",
    "SA1_GOAL_PREDICATE_INVALID",
    "SA1_PLANNING_CONTEXT_INVALID",
    "DEFAULT_SA1_DELIBERATION_BUDGET",
    "DEFAULT_SA1_SEARCH_BUDGET",
    "COGNITION_SEMANTIC_COMPOSITION_ENVELOPE_SCHEMA",
    "COGNITION_SEMANTIC_COMPOSITION_CLAIM_SCHEMA",
    "SA1_COMPOSITION_CLAIMED",
    "SA1_COMPOSITION_CLAIM_UNAVAILABLE",
    "SA1_COMPOSITION_CLAIM_MISMATCH",
    "SA1_COMPOSITION_ALREADY_CLAIMED",
    "CognitionSemanticCompositionEnvelope",
    "CognitionSemanticCompositionClaim",
    "CognitionSemanticCompositionActivationResult",
    "CognitionSemanticCompositionActivation",
]
