from __future__ import annotations

"""SA2 explicit final admission for one SA1 semantic composition proposal.

The bridge reuses the existing product freshness + IntentArbiter admission principles,
revalidates the exact Registry/SemanticIndex snapshot on a strictly newer Resident-owned
SceneState, requires the sealed SC3 planner to reproduce the same exact capability chain,
and only then delegates materialization to the already-sealed SC4 bridge.

This module is not an execution surface.  It does not submit a canonical run, create a
RuntimePlan, invoke the Runner, own Controller/Input/Capture authority, or create a second
planner/runtime.  A later explicit normal product submission may execute the returned
Saved Blueprint through the existing canonical path.
"""

from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
import time
from typing import Any, Mapping

from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import (
    CognitionSemanticCompositionActivation,
    CognitionSemanticCompositionEnvelope,
)
from automation_studio.intent_arbiter import (
    RETENTION_REFRESH_REQUIRED_EACH_SCENE,
    BehaviorIntentCandidate,
    arbitrate_intent_candidates,
    scene_identity_from_scene_state,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.scene_state_source import compare_scene_state_recency
from automation_studio.semantic_composition_planner import scene_state_satisfies_predicate
from automation_studio.semantic_composition_product_closure import (
    SemanticCompositionMaterializationAdmission,
    SemanticCompositionMaterializationResult,
    _exact_registry_entries,
    materialize_semantic_composition_proposal,
)


COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_SCHEMA = "cognition_semantic_composition_final_admission_v0_1"
COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_CONTRACT = (
    "explicit_sa1_multistep_candidate_strictly_newer_scene_exact_registry_semantic_index_"
    "same_sc3_revalidation_existing_intent_arbiter_explicit_sc4_materialization_"
    "normal_saved_blueprint_no_automatic_submission_no_runtimeplan_no_runner_no_input_v0_1"
)

SA2_ADMITTED_AND_MATERIALIZED = "SA2_SEMANTIC_COMPOSITION_ADMITTED_AND_MATERIALIZED"
SA2_REVALIDATED = "SA2_SEMANTIC_COMPOSITION_REVALIDATED"
SA2_NO_CANDIDATE = "SA2_SEMANTIC_COMPOSITION_CANDIDATE_UNAVAILABLE"
SA2_SCENE_NOT_FRESH = "SA2_SCENE_NOT_FRESH"
SA2_SCENE_NOT_STRICTLY_NEWER = "SA2_SCENE_NOT_STRICTLY_NEWER"
SA2_PRODUCT_CONTEXT_REQUIRED = "SA2_PRODUCT_CONTEXT_REQUIRED"
SA2_PRODUCT_CONTEXT_MISMATCH = "SA2_PRODUCT_CONTEXT_MISMATCH"
SA2_REGISTRY_REVISION_DRIFT = "SA2_REGISTRY_REVISION_DRIFT_REPLAN_REQUIRED"
SA2_SEMANTIC_INDEX_REVISION_DRIFT = "SA2_SEMANTIC_INDEX_REVISION_DRIFT_REPLAN_REQUIRED"
SA2_GOAL_ALREADY_SATISFIED = "SA2_GOAL_ALREADY_SATISFIED"
SA2_REPLAN_REQUIRED = "SA2_FRESH_REPLAN_REQUIRED"
SA2_REPLAN_CHANGED_PROPOSAL = "SA2_FRESH_REPLAN_CHANGED_PROPOSAL"
SA2_ARBITER_REJECTED = "SA2_EXISTING_INTENT_ARBITER_REJECTED"
SA2_MATERIALIZATION_REJECTED = "SA2_SC4_MATERIALIZATION_REJECTED"


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _context_matches(
    source: CognitionCandidateApplicabilityContext,
    current: CognitionCandidateApplicabilityContext,
    goal_ref: str,
) -> bool:
    if not isinstance(current, CognitionCandidateApplicabilityContext):
        return False
    if current.product_owned is not True or current.caller_declared is not False or current.cognition_declared is not False:
        return False
    return all(
        (
            _stable_text(current.goal_id) == _stable_text(goal_ref),
            _stable_text(current.goal_id) == _stable_text(source.goal_id),
            _stable_text(current.environment_contract_id) == _stable_text(source.environment_contract_id),
            _stable_text(current.learning_scope_id) == _stable_text(source.learning_scope_id),
        )
    )


@dataclass(frozen=True, slots=True)
class CognitionSemanticCompositionFinalAdmissionResult:
    ok: bool
    admitted: bool
    materialized: bool
    reason: str
    proposal_id: str = ""
    source_run_id: str = ""
    registry_revision: str = ""
    semantic_index_revision: str = ""
    arbitration_revision: str = ""
    scene_recency_reason: str = ""
    active_intent: Mapping[str, Any] = field(default_factory=dict)
    materialization: SemanticCompositionMaterializationResult | None = None
    replan_required: bool = False
    retire_candidate: bool = False
    schema: str = COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_SCHEMA
    contract: str = COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_CONTRACT
    automatic_submission: bool = False
    execution_authority: bool = False
    runtime_plan_authority: bool = False
    runner_authority: bool = False
    controller_authority: bool = False
    input_authority: bool = False
    capture_authority: bool = False
    background_thread_present: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "admitted": bool(self.admitted),
            "materialized": bool(self.materialized),
            "reason": self.reason,
            "proposal_id": self.proposal_id,
            "source_run_id": self.source_run_id,
            "registry_revision": self.registry_revision,
            "semantic_index_revision": self.semantic_index_revision,
            "arbitration_revision": self.arbitration_revision,
            "scene_recency_reason": self.scene_recency_reason,
            "active_intent": deepcopy(dict(self.active_intent or {})),
            "materialization": self.materialization.to_dict() if self.materialization is not None else None,
            "replan_required": bool(self.replan_required),
            "retire_candidate": bool(self.retire_candidate),
            "automatic_submission": False,
            "explicit_normal_product_submission_required": bool(self.materialized),
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "background_thread_present": False,
        }


class CognitionSemanticCompositionFinalAdmissionBridge:
    """Fresh, exact, non-executing final admission for one multi-step SA1 proposal."""

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    controller_authority = False
    input_authority = False
    capture_authority = False
    automatic_submission = False
    background_thread_present = False

    def __init__(
        self,
        *,
        cognition_activation: CognitionSemanticCompositionActivation,
        registry_repository: Any,
        semantic_index: Any,
        node_registry: NodeRegistry,
    ) -> None:
        if not isinstance(cognition_activation, CognitionSemanticCompositionActivation):
            raise ValueError("SA2_COGNITION_ACTIVATION_REQUIRED")
        if not hasattr(registry_repository, "synchronize") or not hasattr(registry_repository, "resolve_blueprint_path"):
            raise ValueError("SA2_EXACT_REGISTRY_PORT_REQUIRED")
        if not hasattr(semantic_index, "snapshot"):
            raise ValueError("SA2_SEMANTIC_INDEX_READ_PORT_REQUIRED")
        self._activation = cognition_activation
        self._registry = registry_repository
        self._semantic_index = semantic_index
        self._node_registry = node_registry
        self._structure_scope = None
        self._catalogs = {}

    def revalidate(
        self,
        *,
        envelope: CognitionSemanticCompositionEnvelope | None,
        current_scene_state: Mapping[str, Any],
        current_applicability_context: CognitionCandidateApplicabilityContext | None,
        now_ms: int | None = None,
    ) -> CognitionSemanticCompositionFinalAdmissionResult:
        """Recheck one exact chain without repeating its static materialization."""
        if envelope is None:
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=True, admitted=False, materialized=False, reason=SA2_NO_CANDIDATE
            )
        proposal = envelope.proposal
        if envelope.confirmed_entry is not None:
            try:
                self._registry.resolve_exact_entry(
                    envelope.confirmed_entry,
                    expected_registry_revision=envelope.confirmed_registry_revision,
                    expected_root=envelope.confirmed_registry_root,
                )
            except Exception as exc:
                return CognitionSemanticCompositionFinalAdmissionResult(
                    ok=True, admitted=False, materialized=False,
                    reason=f"SA2_CONFIRMED_SKILL_IDENTITY_CHANGED:{exc}",
                    proposal_id=proposal.proposal_id, retire_candidate=True, replan_required=True,
                )
        proposal_id = _stable_text(proposal.proposal_id)
        source_run_id = _stable_text(envelope.product_context.source_run_id)
        current = dict(current_scene_state or {})
        if current.get("fresh") is not True:
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=True,
                admitted=False,
                materialized=False,
                reason=SA2_SCENE_NOT_FRESH,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
            )

        recency = compare_scene_state_recency(dict(envelope.source_scene_state or {}), current)
        if not recency.is_newer:
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=True,
                admitted=False,
                materialized=False,
                reason=SA2_SCENE_NOT_STRICTLY_NEWER,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                scene_recency_reason=recency.reason,
            )

        if current_applicability_context is None:
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=False,
                admitted=False,
                materialized=False,
                reason=SA2_PRODUCT_CONTEXT_REQUIRED,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                scene_recency_reason=recency.reason,
            )
        if not _context_matches(envelope.product_context, current_applicability_context, envelope.goal_ref):
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=False,
                admitted=False,
                materialized=False,
                reason=SA2_PRODUCT_CONTEXT_MISMATCH,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                scene_recency_reason=recency.reason,
                replan_required=True,
                retire_candidate=True,
            )

        snapshot = dict(self._semantic_index.snapshot(ensure_current=True) or {})
        registry_revision = _stable_text(snapshot.get("source_registry_revision"))
        semantic_index_revision = _stable_text(snapshot.get("semantic_index_revision"))
        if registry_revision != _stable_text(proposal.source_registry_revision):
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=True,
                admitted=False,
                materialized=False,
                reason=SA2_REGISTRY_REVISION_DRIFT,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                registry_revision=registry_revision,
                semantic_index_revision=semantic_index_revision,
                scene_recency_reason=recency.reason,
                replan_required=True,
                retire_candidate=True,
            )
        if semantic_index_revision != _stable_text(proposal.source_semantic_index_revision):
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=True,
                admitted=False,
                materialized=False,
                reason=SA2_SEMANTIC_INDEX_REVISION_DRIFT,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                registry_revision=registry_revision,
                semantic_index_revision=semantic_index_revision,
                scene_recency_reason=recency.reason,
                replan_required=True,
                retire_candidate=True,
            )

        if not envelope.approach_direction and scene_state_satisfies_predicate(current, envelope.goal_predicate):
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=True,
                admitted=False,
                materialized=False,
                reason=SA2_GOAL_ALREADY_SATISFIED,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                registry_revision=registry_revision,
                semantic_index_revision=semantic_index_revision,
                scene_recency_reason=recency.reason,
                retire_candidate=True,
            )

        # If this envelope is a bounded search step and the target has already
        # appeared or been satisfied on the fresher SceneState, force a replan
        # so Koyori skips redundant search input and navigates directly.
        search_step = getattr(envelope, "search_step", None)
        if search_step:
            raw_target_query = search_step.get("target_query")
            if isinstance(raw_target_query, Mapping):
                from automation_studio.semantic_navigation_target import (
                    SemanticNavigationTargetQuery,
                    resolve_semantic_navigation_target,
                )
                fresh_target = resolve_semantic_navigation_target(
                    current,
                    SemanticNavigationTargetQuery.from_dict(raw_target_query),
                    previous_selection=search_step.get("selected"),
                )
                selected = search_step.get("selected")
                if selected:
                    current_target = fresh_target.selected or {}
                    stale = (fresh_target.status != search_step["phase"]
                             or any(current_target.get(k) != selected.get(k) for k in ("track_id", "entity_id"))
                             or (search_step["phase"] == "RESOLVED"
                                 and current_target.get("cardinal_direction") != search_step["direction"]))
                else:
                    stale = fresh_target.status in {"RESOLVED", "GOAL_SATISFIED", "ALREADY_AT_TARGET", "AT_TARGET_EFFECT_NOT_SATISFIED"}
                if stale:
                    return CognitionSemanticCompositionFinalAdmissionResult(
                        ok=True,
                        admitted=False,
                        materialized=False,
                        reason=SA2_REPLAN_REQUIRED,
                        proposal_id=proposal_id,
                        source_run_id=source_run_id,
                        registry_revision=registry_revision,
                        semantic_index_revision=semantic_index_revision,
                        scene_recency_reason=recency.reason,
                        replan_required=True,
                        retire_candidate=True,
                    )

        fresh_plan = self._activation.plan_for_revalidation(
            envelope=envelope,
            scene_state=current,
            product_context=current_applicability_context,
        )
        if not fresh_plan.ok or fresh_plan.proposal is None:
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=True,
                admitted=False,
                materialized=False,
                reason=SA2_REPLAN_REQUIRED,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                registry_revision=registry_revision,
                semantic_index_revision=semantic_index_revision,
                scene_recency_reason=recency.reason,
                replan_required=True,
                retire_candidate=True,
            )
        if (fresh_plan.proposal.steps != proposal.steps
                or fresh_plan.proposal.planned_route != proposal.planned_route):
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=True,
                admitted=False,
                materialized=False,
                reason=SA2_REPLAN_CHANGED_PROPOSAL,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                registry_revision=registry_revision,
                semantic_index_revision=semantic_index_revision,
                scene_recency_reason=recency.reason,
                replan_required=True,
                retire_candidate=True,
            )

        current_now = int(now_ms if now_ms is not None else time.monotonic() * 1000)
        observed_at = int(float(current.get("observed_at_ms", 0) or 0))
        exact_refs = tuple(item.exact_ref() for item in proposal.steps)
        projected = BehaviorIntentCandidate(
            candidate_id=proposal_id,
            intent_kind="cognition.semantic_capability_composition",
            priority=0,
            utility=1000,
            payload={
                "goal_ref": proposal.goal_ref,
                "proposal_id": proposal_id,
                "step_count": len(proposal.steps),
                "exact_capability_refs": list(exact_refs),
                "candidate_source": "SA1_SEMANTIC_COMPOSITION",
            },
            source_evidence_ids=tuple([proposal.source_scene_ref, *exact_refs]),
            dedupe_key=f"cognition-semantic-composition:{proposal_id}",
            created_at_ms=current_now,
            expires_at_ms=current_now + 10_000,
            interruptible=True,
            semantic_kind="semantic_capability_composition",
            target_ref={},
            scene_identity=scene_identity_from_scene_state(current),
            observed_at_ms=observed_at,
            confidence=1.0,
            retention_policy=RETENTION_REFRESH_REQUIRED_EACH_SCENE,
        )
        arbitration = arbitrate_intent_candidates(
            (projected,),
            now_ms=current_now,
            scene_fresh=True,
            current_active_intent=None,
            current_scene_state=current,
        )
        if (
            not arbitration.ok
            or arbitration.outcome != "selected"
            or arbitration.active_intent is None
            or arbitration.selected_candidate_id != proposal_id
        ):
            return CognitionSemanticCompositionFinalAdmissionResult(
                ok=bool(arbitration.ok),
                admitted=False,
                materialized=False,
                reason=SA2_ARBITER_REJECTED,
                proposal_id=proposal_id,
                source_run_id=source_run_id,
                registry_revision=registry_revision,
                semantic_index_revision=semantic_index_revision,
                arbitration_revision=arbitration.arbitration_revision,
                scene_recency_reason=recency.reason,
                active_intent=(arbitration.active_intent.to_dict() if arbitration.active_intent is not None else {}),
            )

        return CognitionSemanticCompositionFinalAdmissionResult(
            ok=True,
            admitted=True,
            materialized=False,
            reason=SA2_REVALIDATED,
            proposal_id=proposal_id,
            source_run_id=source_run_id,
            registry_revision=registry_revision,
            semantic_index_revision=semantic_index_revision,
            arbitration_revision=arbitration.arbitration_revision,
            scene_recency_reason=recency.reason,
            active_intent=arbitration.active_intent.to_dict(),
        )

    def verify_saved_atom(self, proposal, resolved):
        """Recheck current membership and bundle bytes before reusing static SC4 output."""
        entry = _exact_registry_entries(self._registry, expected_revision=proposal.source_registry_revision,
                                        required_keys={resolved.entry_key})[resolved.entry_key]
        path, _ = self._registry.resolve_blueprint_bundle(entry)
        if (entry.content_hash != resolved.content_hash or entry.blueprint_sha256 != resolved.blueprint_sha256
                or path.as_posix() != resolved.blueprint_path):
            raise ValueError("SC4_SELECTED_ATOM_CHANGED")

    def prewarm_atomic_capability(
        self,
        *,
        capability_id: str,
        target_dir: str | Path,
    ) -> tuple[tuple[str, str, str, str], str, Any] | None:
        """Statically materialize one promoted/approved single-step atomic SC4 blueprint.

        Pure static preparation: grants no execution, Runner, Capture, or Input authority.
        """
        from automation_studio.semantic_composition_planner import (
            SemanticCompositionProposal,
            SemanticCompositionStep,
        )

        cap_id = _stable_text(capability_id)
        if not cap_id:
            return None
        sync_index = getattr(self._semantic_index, "_synchronize_readonly", self._semantic_index.synchronize)
        index_state = sync_index()
        registry_rev = _stable_text(index_state.get("source_registry_revision"))
        semantic_rev = _stable_text(index_state.get("semantic_index_revision"))
        if not registry_rev or not semantic_rev:
            return None
        def _has_atomic_family(item: Mapping[str, Any]) -> bool:
            for c in list(item.get("context_constraints", ()) or ()):
                if (
                    isinstance(c, Mapping)
                    and _stable_text(c.get("key")) == "composition_family"
                    and _stable_text(c.get("operator")) == "eq"
                    and _stable_text(c.get("expected")) == "verified_atomic_side_effect"
                ):
                    return True
            return False

        matches = [
            item for item in list(index_state.get("entries", ()) or ())
            if isinstance(item, Mapping)
            and _stable_text(item.get("capability_id")) == cap_id
            and bool(item.get("planning_eligible"))
            and _has_atomic_family(item)
        ]
        if len(matches) != 1:
            return None
        raw_entry = matches[0]
        entry_key = _stable_text(raw_entry.get("entry_key"))
        revision = _stable_text(raw_entry.get("revision"))
        content_hash = _stable_text(raw_entry.get("content_hash"))
        if not (entry_key and revision and content_hash):
            return None
        effects = list(raw_entry.get("provided_effects", ()) or ())
        if not effects or not isinstance(effects[0], Mapping):
            return None
        effect_pred = dict(effects[0])
        step = SemanticCompositionStep(
            ordinal=1,
            entry_key=entry_key,
            capability_id=cap_id,
            revision=revision,
            content_hash=content_hash,
            establishes_fact_key=_stable_text(effect_pred.get("fact_key") or effect_pred.get("scene_path")),
            establishes_scene_path=_stable_text(effect_pred.get("scene_path")),
        )
        exact_ref = step.exact_ref()
        atom_key = (registry_rev, semantic_rev, entry_key, exact_ref)
        out_dir = Path(target_dir).expanduser().resolve(strict=False)
        out_dir.mkdir(parents=True, exist_ok=True)
        digest_tag = sha256(f"{registry_rev}|{semantic_rev}|{exact_ref}".encode("utf-8")).hexdigest()[:16]
        target_path = out_dir / f"atom_{digest_tag}.blueprint_v2.json"
        proposal_id = f"prewarm-atom.{digest_tag}"
        proposal = SemanticCompositionProposal(
            proposal_id=proposal_id,
            goal_ref=f"prewarm:{cap_id}",
            goal_predicate=effect_pred,
            source_scene_ref="scene:static-prewarm",
            source_scene_identity={},
            source_registry_revision=registry_rev,
            source_semantic_index_revision=semantic_rev,
            steps=(step,),
            planned_route=(step,),
        )
        admission = SemanticCompositionMaterializationAdmission(
            proposal_id=proposal.proposal_id,
            source_registry_revision=registry_rev,
            source_semantic_index_revision=semantic_rev,
            approved=True,
        )
        scope = (out_dir, registry_rev, semantic_rev, tuple(self._node_registry.all()))
        if scope != self._structure_scope:
            self._catalogs = {}
            self._structure_scope = scope
        materialized = materialize_semantic_composition_proposal(
            proposal,
            admission,
            self._registry,
            self._node_registry,
            project_name=f"Cognition Semantic Composition - {cap_id}",
            target_blueprint_path=target_path,
            overwrite_target=True,
            _catalogs=self._catalogs,
        )
        if not materialized.ok or not materialized.resolved_steps:
            return None
        resolved_step = materialized.resolved_steps[0]
        if resolved_step.visual_click or _stable_text(resolved_step.side_effect_policy) != "SEND_INPUT":
            return None
        saved_path = _stable_text(
            getattr(getattr(materialized, "authoring", None), "saved_path", "")
        ) or _stable_text(materialized.target_blueprint_path)
        if not saved_path:
            return None
        return atom_key, saved_path, resolved_step

    def admit_and_materialize(
        self,
        *,
        envelope: CognitionSemanticCompositionEnvelope | None,
        current_scene_state: Mapping[str, Any],
        current_applicability_context: CognitionCandidateApplicabilityContext | None,
        target_path: str | Path,
        now_ms: int | None = None,
    ) -> CognitionSemanticCompositionFinalAdmissionResult:
        # Share exactly the same admission when AP1 revalidates a prepared
        # chain on its final Before. Revalidation never rewrites a Blueprint,
        # creates a RuntimePlan, or grants execution/input authority.
        checked = self.revalidate(
            envelope=envelope,
            current_scene_state=current_scene_state,
            current_applicability_context=current_applicability_context,
            now_ms=now_ms,
        )
        if not checked.admitted:
            return checked
        proposal = envelope.proposal
        admission = SemanticCompositionMaterializationAdmission(
            proposal_id=proposal.proposal_id,
            source_registry_revision=proposal.source_registry_revision,
            source_semantic_index_revision=proposal.source_semantic_index_revision,
            approved=True,
        )
        # AP1 gives each session its own output directory. Reuse only immutable
        # catalog descriptors, never goal IDs, scenes, admissions or documents.
        scope = (Path(target_path).resolve().parent, proposal.source_registry_revision,
                 proposal.source_semantic_index_revision, tuple(self._node_registry.all()))
        if scope != self._structure_scope:
            self._catalogs = {}
            self._structure_scope = scope
        materialized = materialize_semantic_composition_proposal(
            proposal,
            admission,
            self._registry,
            self._node_registry,
            project_name=f"Cognition Semantic Composition - {proposal.goal_ref}",
            target_blueprint_path=target_path,
            _catalogs=self._catalogs,
        )
        if not materialized.ok:
            return replace(
                checked,
                ok=False,
                admitted=False,
                materialized=False,
                reason=SA2_MATERIALIZATION_REJECTED,
                materialization=materialized,
            )

        return replace(
            checked,
            ok=True,
            admitted=True,
            materialized=True,
            reason=SA2_ADMITTED_AND_MATERIALIZED,
            materialization=materialized,
            retire_candidate=True,
        )


__all__ = [
    "COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_SCHEMA",
    "COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_CONTRACT",
    "SA2_ADMITTED_AND_MATERIALIZED",
    "SA2_REVALIDATED",
    "SA2_NO_CANDIDATE",
    "SA2_SCENE_NOT_FRESH",
    "SA2_SCENE_NOT_STRICTLY_NEWER",
    "SA2_PRODUCT_CONTEXT_REQUIRED",
    "SA2_PRODUCT_CONTEXT_MISMATCH",
    "SA2_REGISTRY_REVISION_DRIFT",
    "SA2_SEMANTIC_INDEX_REVISION_DRIFT",
    "SA2_GOAL_ALREADY_SATISFIED",
    "SA2_REPLAN_REQUIRED",
    "SA2_REPLAN_CHANGED_PROPOSAL",
    "SA2_ARBITER_REJECTED",
    "SA2_MATERIALIZATION_REJECTED",
    "CognitionSemanticCompositionFinalAdmissionResult",
    "CognitionSemanticCompositionFinalAdmissionBridge",
]
