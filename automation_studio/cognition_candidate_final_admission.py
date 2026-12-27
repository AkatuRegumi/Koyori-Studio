from __future__ import annotations

"""Explicit RA1 cognition-candidate arbitration and final authoring admission.

This module is deliberately *not* an execution surface.  It takes one process-local
RA1 alternate candidate, revalidates it against a strictly newer product SceneState
and the current promoted/approved Learned Capability Registry, asks the existing
IntentArbiter to select that exact candidate, and materializes one normal Saved
Blueprint v2 parent through the existing authoring/compiler preview path.

No RuntimePlan is created for execution, no Runner/Controller/InputOwnership/Capture
is acquired, and the admitted Blueprint is never submitted automatically.  A later
explicit product request may submit the returned Saved Blueprint through the existing
ResidentRequestInbox / Canonical Product Run path.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import time
from typing import Any, Mapping

from automation_studio.behavior_reuse import (
    BEHAVIOR_REUSE_CONTRACT,
    BEHAVIOR_REUSE_METADATA_SCHEMA,
    REUSE_MODE_LEARNED,
)
from automation_studio.blueprint_draft_authoring import (
    BlueprintDraftEdgeSpec,
    BlueprintDraftObjectSpec,
    BlueprintDraftRecipe,
    materialize_blueprint_draft,
    save_materialized_blueprint_draft,
)
from automation_studio.capability_discovery import (
    SOURCE_NODE_SPEC,
    SOURCE_PROJECT_CAPABILITY,
    CapabilityQuery,
    CapabilityRequirement,
    build_capability_catalog_snapshot,
    discover_capabilities,
    propose_composition,
)
from automation_studio.intent_arbiter import (
    RETENTION_REFRESH_REQUIRED_EACH_SCENE,
    BehaviorIntentCandidate,
    arbitrate_intent_candidates,
    scene_identity_from_scene_state,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryQuery,
)
from automation_studio.model_free_deliberation import DeliberationIntentCandidateRef
from automation_studio.nodes import NodeRegistry
from automation_studio.scene_state_source import compare_scene_state_recency


COGNITION_CANDIDATE_FINAL_ADMISSION_SCHEMA = "cognition_candidate_final_admission_v0_1"
COGNITION_CANDIDATE_FINAL_ADMISSION_CONTRACT = (
    "explicit_ra1_candidate_exact_registry_revalidation_strictly_newer_scene_existing_intent_arbiter_"
    "normal_saved_blueprint_authoring_admission_canonical_behavior_reuse_provenance_continuity_"
    "no_automatic_submission_no_runtimeplan_no_runner_no_input_v0_2"
)
COGNITION_CANDIDATE_ENVELOPE_SCHEMA = "cognition_candidate_envelope_v0_1"
COGNITION_CANDIDATE_APPLICABILITY_CONTEXT_SCHEMA = "cognition_candidate_applicability_context_v0_1"

ADMISSION_INTENT_KIND = "cognition.learned_capability_recovery"
ADMISSION_OK = "COGNITION_CANDIDATE_ADMITTED"
ADMISSION_NO_CANDIDATE = "COGNITION_CANDIDATE_UNAVAILABLE"
ADMISSION_SCENE_STALE = "COGNITION_CANDIDATE_SCENE_NOT_STRICTLY_NEWER"
ADMISSION_REGISTRY_MISS = "COGNITION_CANDIDATE_REGISTRY_EXACT_MATCH_MISSING"
ADMISSION_REGISTRY_AMBIGUOUS = "COGNITION_CANDIDATE_REGISTRY_EXACT_MATCH_AMBIGUOUS"
ADMISSION_APPLICABILITY_CONTEXT_MISSING = "COGNITION_CANDIDATE_APPLICABILITY_CONTEXT_MISSING"
ADMISSION_APPLICABILITY_MISMATCH = "COGNITION_CANDIDATE_APPLICABILITY_MISMATCH"
ADMISSION_ARBITER_REJECTED = "COGNITION_CANDIDATE_ARBITER_REJECTED"
ADMISSION_MATERIALIZATION_FAILED = "COGNITION_CANDIDATE_MATERIALIZATION_FAILED"


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _digest(prefix: str, value: Any, *, length: int = 24) -> str:
    return f"{prefix}.{sha256(_canonical_json(value).encode('utf-8')).hexdigest()[:length]}"


def _capability_identity_from_ref(capability_ref: str) -> tuple[str, str]:
    raw = _stable_text(capability_ref)
    if not raw.startswith("capability:"):
        raise ValueError("COGNITION_CANDIDATE_CAPABILITY_REF_UNSUPPORTED")
    entry_key = raw[len("capability:") :]
    if "@" not in entry_key:
        raise ValueError("COGNITION_CANDIDATE_CAPABILITY_REF_REVISION_MISSING")
    capability_id, revision = entry_key.rsplit("@", 1)
    capability_id = _stable_text(capability_id)
    revision = _stable_text(revision)
    if not capability_id or not revision:
        raise ValueError("COGNITION_CANDIDATE_CAPABILITY_REF_INVALID")
    return capability_id, revision


def _scene_from_projection(projection: Mapping[str, Any]) -> dict[str, Any]:
    p = dict(projection or {})
    return {
        "frame_id": _stable_text(p.get("frame_id")),
        "coordinate_space": _stable_text(p.get("coordinate_space")),
        "observed_at_ms": p.get("observed_at_ms", 0),
        "fresh": p.get("fresh") is True,
        "perception": {
            "frame_manifest": {
                "frame_id": _stable_text(p.get("frame_id")),
                "materialization_id": _stable_text(p.get("materialization_id")),
                "source_generation": p.get("source_generation", 0),
                "backend_generation": p.get("backend_generation", 0),
                "device_generation": p.get("device_generation", 0),
                "window_generation": p.get("window_generation", 0),
                "coordinate_space": _stable_text(p.get("coordinate_space")),
                "captured_at_monotonic": p.get("captured_at_monotonic", 0.0),
            }
        },
    }


@dataclass(frozen=True, slots=True)
class CognitionCandidateEnvelope:
    """Process-local immutable handoff from RA1 into explicit final admission."""

    source_run_id: str
    goal_ref: str
    intent_candidate: DeliberationIntentCandidateRef
    failure_fingerprint: str
    source_scene_projection: Mapping[str, Any]
    environment_contract_id: str = ""
    learning_scope_id: str = ""
    source_evidence_refs: tuple[str, ...] = ()
    schema: str = COGNITION_CANDIDATE_ENVELOPE_SCHEMA
    candidate_only: bool = True
    execution_authority: bool = False
    runtime_plan_authority: bool = False
    input_authority: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "source_run_id": self.source_run_id,
            "goal_ref": self.goal_ref,
            "environment_contract_id": self.environment_contract_id,
            "learning_scope_id": self.learning_scope_id,
            "intent_candidate": self.intent_candidate.to_dict(),
            "failure_fingerprint": self.failure_fingerprint,
            "source_scene_projection": deepcopy(dict(self.source_scene_projection or {})),
            "source_evidence_refs": list(self.source_evidence_refs),
            "candidate_only": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


@dataclass(frozen=True, slots=True)
class CognitionCandidateApplicabilityContext:
    """Read-only product fact describing the activation-time applicability context.

    The context is intentionally supplied by the Resident product host rather than
    by cognition or the control caller.  Final admission requires this current
    context to match both the RA1 source envelope and the current Registry entry.
    """

    goal_id: str
    environment_contract_id: str
    learning_scope_id: str
    source_run_id: str = ""
    source_blueprint_path: str = ""
    source_kind: str = "resident_product_context"
    schema: str = COGNITION_CANDIDATE_APPLICABILITY_CONTEXT_SCHEMA
    product_owned: bool = True
    caller_declared: bool = False
    cognition_declared: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "goal_id": self.goal_id,
            "environment_contract_id": self.environment_contract_id,
            "learning_scope_id": self.learning_scope_id,
            "source_run_id": self.source_run_id,
            "source_blueprint_path": self.source_blueprint_path,
            "source_kind": self.source_kind,
            "product_owned": True,
            "caller_declared": False,
            "cognition_declared": False,
        }


@dataclass(frozen=True, slots=True)
class CognitionCandidateFinalAdmissionResult:
    ok: bool
    admitted: bool
    reason: str
    source_run_id: str = ""
    candidate_id: str = ""
    capability_id: str = ""
    capability_revision: str = ""
    registry_revision: str = ""
    arbitration_revision: str = ""
    saved_blueprint_path: str = ""
    scene_recency_reason: str = ""
    active_intent: Mapping[str, Any] = field(default_factory=dict)
    schema: str = COGNITION_CANDIDATE_FINAL_ADMISSION_SCHEMA
    contract: str = COGNITION_CANDIDATE_FINAL_ADMISSION_CONTRACT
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
            "reason": self.reason,
            "source_run_id": self.source_run_id,
            "candidate_id": self.candidate_id,
            "capability_id": self.capability_id,
            "capability_revision": self.capability_revision,
            "registry_revision": self.registry_revision,
            "arbitration_revision": self.arbitration_revision,
            "saved_blueprint_path": self.saved_blueprint_path,
            "scene_recency_reason": self.scene_recency_reason,
            "active_intent": deepcopy(dict(self.active_intent or {})),
            "automatic_submission": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "background_thread_present": False,
        }


class CognitionCandidateFinalAdmissionBridge:
    """Exact, bounded, non-executing final admission for one RA1 candidate."""

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    controller_authority = False
    input_authority = False
    capture_authority = False
    automatic_submission = False
    background_thread_present = False

    def __init__(self, *, capability_registry: Any, node_registry: NodeRegistry) -> None:
        if not hasattr(capability_registry, "query") or not hasattr(capability_registry, "resolve_blueprint_path"):
            raise ValueError("COGNITION_CANDIDATE_REGISTRY_REQUIRED")
        self._registry = capability_registry
        self._nodes = node_registry

    def _resolve_exact_entry(
        self,
        envelope: CognitionCandidateEnvelope,
        candidate: DeliberationIntentCandidateRef,
        current_applicability_context: CognitionCandidateApplicabilityContext,
    ) -> tuple[LearnedCapabilityRegistryEntry, str]:
        capability_id, revision = _capability_identity_from_ref(candidate.capability_ref)
        result = self._registry.query(
            LearnedCapabilityRegistryQuery.create(
                _digest("cognition_candidate_exact_registry", {
                    "candidate_id": candidate.intent_candidate_id,
                    "capability_id": capability_id,
                    "revision": revision,
                }),
                capability_ids=(capability_id,),
                allowed_admission_states=("promoted", "approved"),
                max_results=32,
            )
        )
        exact = [match.entry for match in result.matches if match.entry.capability_id == capability_id and match.entry.revision == revision]
        if not exact:
            raise ValueError(ADMISSION_REGISTRY_MISS)
        if len(exact) != 1:
            raise ValueError(ADMISSION_REGISTRY_AMBIGUOUS)
        entry = exact[0]
        source_environment_contract_id = _stable_text(envelope.environment_contract_id)
        source_learning_scope_id = _stable_text(envelope.learning_scope_id)
        source_goal_id = _stable_text(envelope.goal_ref)
        current_environment_contract_id = _stable_text(
            current_applicability_context.environment_contract_id
        )
        current_learning_scope_id = _stable_text(
            current_applicability_context.learning_scope_id
        )
        current_goal_id = _stable_text(current_applicability_context.goal_id)
        if not all(
            (
                source_environment_contract_id,
                source_learning_scope_id,
                source_goal_id,
                current_environment_contract_id,
                current_learning_scope_id,
                current_goal_id,
            )
        ):
            raise ValueError(ADMISSION_APPLICABILITY_CONTEXT_MISSING)
        source_vs_current = (
            (
                "environment_contract_id",
                source_environment_contract_id,
                current_environment_contract_id,
            ),
            (
                "learning_scope_id",
                source_learning_scope_id,
                current_learning_scope_id,
            ),
            ("goal_id", source_goal_id, current_goal_id),
        )
        for label, source_value, current_value in source_vs_current:
            if source_value != current_value:
                raise ValueError(f"{ADMISSION_APPLICABILITY_MISMATCH}:current_{label}")
        applicability = dict(entry.applicability or {})
        intent_signature = dict(entry.intent_signature or {})
        checks = (
            (
                "environment_contract_id",
                _stable_text(applicability.get("environment_contract_id")),
                current_environment_contract_id,
            ),
            (
                "learning_scope_id",
                _stable_text(applicability.get("learning_scope_id")),
                current_learning_scope_id,
            ),
            ("goal_id", _stable_text(intent_signature.get("goal_id")), current_goal_id),
        )
        for label, actual, expected in checks:
            if not actual or actual != expected:
                raise ValueError(f"{ADMISSION_APPLICABILITY_MISMATCH}:{label}")
        # Resolving the selected path verifies both manifest and Blueprint hashes.
        self._registry.resolve_blueprint_path(entry)
        return entry, result.registry_revision

    def _materialize_exact_parent(
        self,
        *,
        envelope: CognitionCandidateEnvelope,
        entry: LearnedCapabilityRegistryEntry,
        target_path: Path,
        arbitration_revision: str,
    ) -> Path:
        blueprint_path = self._registry.resolve_blueprint_path(entry)
        # Preserve the same current atomic-catalog identity used by normal learned-behavior
        # reuse.  The cognition recovery parent must remain a normal learned-capability
        # attempt so any later canonical success/failure is attributable by the existing
        # P6/RA1 product paths rather than becoming a one-off cognition-only execution.
        atomic_catalog = build_capability_catalog_snapshot(self._nodes)
        catalog = build_capability_catalog_snapshot(self._nodes, blueprint_paths=(blueprint_path,))
        query = CapabilityQuery(
            query_id=_digest("cognition_candidate_composition_query", {
                "candidate_id": envelope.intent_candidate.intent_candidate_id,
                "entry_key": entry.entry_key,
                "catalog_revision": catalog.catalog_revision,
            }),
            goal_id=envelope.goal_ref,
            requirements=(
                CapabilityRequirement.create(
                    "start",
                    capability_id="core.start",
                    accepted_source_kinds=(SOURCE_NODE_SPEC,),
                    require_runtime_mapping=True,
                ),
                CapabilityRequirement.create(
                    "learned",
                    capability_id=entry.capability_id,
                    accepted_source_kinds=(SOURCE_PROJECT_CAPABILITY,),
                    required_input_signatures=("input:exec:exec",),
                    required_output_signatures=("output:exec:exec",),
                    allowed_side_effect_policies=((entry.side_effect_policy,) if entry.side_effect_policy else ()),
                    require_declared_side_effect=True,
                    require_runtime_mapping=True,
                ),
            ),
            max_matches_per_requirement=4,
        )
        discovery = discover_capabilities(query, catalog)
        proposal = propose_composition(query, catalog, discovery=discovery)
        if not proposal.ready_for_blueprint_draft:
            detail = ";".join(f"{gap.code}:{gap.detail}" for gap in proposal.gaps[:8])
            raise ValueError(f"{ADMISSION_MATERIALIZATION_FAILED}:{detail or 'composition_not_ready'}")
        learned_selections = [item for item in proposal.selections if item.requirement_id == "learned"]
        descriptors = {item.descriptor_id: item for item in catalog.descriptors}
        if len(learned_selections) != 1:
            raise ValueError(f"{ADMISSION_MATERIALIZATION_FAILED}:learned_selection_not_exact")
        selected_descriptor = descriptors.get(learned_selections[0].descriptor_id)
        if selected_descriptor is None or selected_descriptor.capability_id != entry.capability_id:
            raise ValueError(f"{ADMISSION_MATERIALIZATION_FAILED}:descriptor_identity_mismatch")

        recipe = BlueprintDraftRecipe(
            recipe_id=_digest("cognition_candidate_recipe", {
                "candidate_id": envelope.intent_candidate.intent_candidate_id,
                "entry_key": entry.entry_key,
                "arbitration_revision": arbitration_revision,
            }),
            project_name=f"Cognition recovery · {entry.capability_id}",
            entry_requirement_id="start",
            objects=(
                BlueprintDraftObjectSpec.create("start", "cognition_start", title="Cognition Start", x=-260, y=0),
                BlueprintDraftObjectSpec.create("learned", "cognition_learned", title=entry.display_name or entry.capability_id, x=100, y=0),
            ),
            edges=(
                BlueprintDraftEdgeSpec(
                    "cognition_e_start_learned",
                    "exec",
                    "start",
                    "success",
                    "learned",
                    "invoke",
                ),
            ),
        )
        draft = materialize_blueprint_draft(proposal, catalog, recipe, self._nodes, target_path=target_path)
        draft.project.meta = dict(draft.project.meta or {})
        provenance = dict(entry.provenance or {})
        # This metadata is the canonical learned-behavior attempt identity consumed by
        # Resident applicability projection, Strategy/attribution surfaces, and RA1's
        # verified-failure attempt loader.  Do not invent a cognition-specific retry
        # provenance format: recovery remains a normal learned-capability reuse attempt.
        draft.project.meta["behavior_reuse"] = {
            "schema": BEHAVIOR_REUSE_METADATA_SCHEMA,
            "contract": BEHAVIOR_REUSE_CONTRACT,
            "mode": REUSE_MODE_LEARNED,
            "goal_id": envelope.goal_ref,
            "environment_contract_id": envelope.environment_contract_id,
            "learning_scope_id": envelope.learning_scope_id,
            "selected_capability_id": entry.capability_id,
            "selected_capability_revision_or_hash": entry.revision,
            "selected_behavior_revision_id": _stable_text(provenance.get("behavior_revision_id")),
            "selected_source_blueprint_sha256": _stable_text(provenance.get("source_blueprint_sha256")),
            "selected_behavior_definition_digest": _stable_text(provenance.get("source_behavior_definition_digest")),
            "current_atomic_catalog_revision": atomic_catalog.catalog_revision,
            "self_authoring_fallback_used": False,
            "runtime_authority": False,
            "input_authority": False,
        }
        draft.project.meta["cognition_candidate_admission"] = {
            "schema": COGNITION_CANDIDATE_FINAL_ADMISSION_SCHEMA,
            "contract": COGNITION_CANDIDATE_FINAL_ADMISSION_CONTRACT,
            "source_run_id": envelope.source_run_id,
            "goal_ref": envelope.goal_ref,
            "environment_contract_id": envelope.environment_contract_id,
            "learning_scope_id": envelope.learning_scope_id,
            "intent_candidate_id": envelope.intent_candidate.intent_candidate_id,
            "capability_id": entry.capability_id,
            "capability_revision": entry.revision,
            "capability_content_hash": entry.content_hash,
            "registry_entry_key": entry.entry_key,
            "arbitration_revision": arbitration_revision,
            "automatic_submission": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }
        return save_materialized_blueprint_draft(draft, self._nodes)

    def admit(
        self,
        *,
        envelope: CognitionCandidateEnvelope | None,
        current_scene_state: Mapping[str, Any],
        current_applicability_context: CognitionCandidateApplicabilityContext | None,
        target_path: str | Path,
        now_ms: int | None = None,
    ) -> CognitionCandidateFinalAdmissionResult:
        if envelope is None:
            return CognitionCandidateFinalAdmissionResult(ok=True, admitted=False, reason=ADMISSION_NO_CANDIDATE)
        candidate = envelope.intent_candidate
        if not isinstance(candidate, DeliberationIntentCandidateRef) or not candidate.candidate_only:
            return CognitionCandidateFinalAdmissionResult(ok=False, admitted=False, reason="COGNITION_CANDIDATE_INVALID")
        current = dict(current_scene_state or {})
        if current.get("fresh") is not True:
            return CognitionCandidateFinalAdmissionResult(
                ok=True,
                admitted=False,
                reason=ADMISSION_SCENE_STALE,
                source_run_id=envelope.source_run_id,
                candidate_id=candidate.intent_candidate_id,
                scene_recency_reason="current_scene_not_fresh",
            )
        recency = compare_scene_state_recency(_scene_from_projection(envelope.source_scene_projection), current)
        if not recency.is_newer:
            return CognitionCandidateFinalAdmissionResult(
                ok=True,
                admitted=False,
                reason=ADMISSION_SCENE_STALE,
                source_run_id=envelope.source_run_id,
                candidate_id=candidate.intent_candidate_id,
                scene_recency_reason=recency.reason,
            )

        if current_applicability_context is None:
            return CognitionCandidateFinalAdmissionResult(
                ok=False,
                admitted=False,
                reason=ADMISSION_APPLICABILITY_CONTEXT_MISSING,
                source_run_id=envelope.source_run_id,
                candidate_id=candidate.intent_candidate_id,
                scene_recency_reason=recency.reason,
            )
        if (
            current_applicability_context.product_owned is not True
            or current_applicability_context.caller_declared is not False
            or current_applicability_context.cognition_declared is not False
        ):
            return CognitionCandidateFinalAdmissionResult(
                ok=False,
                admitted=False,
                reason=ADMISSION_APPLICABILITY_CONTEXT_MISSING,
                source_run_id=envelope.source_run_id,
                candidate_id=candidate.intent_candidate_id,
                scene_recency_reason=recency.reason,
            )

        try:
            entry, registry_revision = self._resolve_exact_entry(
                envelope,
                candidate,
                current_applicability_context,
            )
            capability_id, revision = _capability_identity_from_ref(candidate.capability_ref)
        except Exception as exc:
            return CognitionCandidateFinalAdmissionResult(
                ok=False,
                admitted=False,
                reason=_stable_text(exc) or ADMISSION_REGISTRY_MISS,
                source_run_id=envelope.source_run_id,
                candidate_id=candidate.intent_candidate_id,
                scene_recency_reason=recency.reason,
            )

        current_now = int(now_ms if now_ms is not None else time.monotonic() * 1000)
        observed_at = int(float(current.get("observed_at_ms", 0) or 0))
        projected = BehaviorIntentCandidate(
            candidate_id=candidate.intent_candidate_id,
            intent_kind=ADMISSION_INTENT_KIND,
            priority=0,
            utility=max(0, min(1000, int(round(float(candidate.confidence) * 1000.0)))),
            payload={
                "goal_ref": candidate.goal_ref,
                "capability_ref": candidate.capability_ref,
                "capability_id": capability_id,
                "capability_revision": revision,
                "source_run_id": envelope.source_run_id,
                "candidate_source": "RA1_VERIFIED_EXECUTION_FAILURE",
            },
            source_evidence_ids=tuple(candidate.evidence_refs),
            dedupe_key=f"cognition-ra1:{candidate.intent_candidate_id}",
            created_at_ms=current_now,
            expires_at_ms=current_now + 10_000,
            interruptible=True,
            semantic_kind="learned_capability_recovery",
            target_ref={},
            scene_identity=scene_identity_from_scene_state(current),
            observed_at_ms=observed_at,
            confidence=float(candidate.confidence),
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
            or arbitration.selected_candidate_id != candidate.intent_candidate_id
        ):
            return CognitionCandidateFinalAdmissionResult(
                ok=bool(arbitration.ok),
                admitted=False,
                reason=ADMISSION_ARBITER_REJECTED,
                source_run_id=envelope.source_run_id,
                candidate_id=candidate.intent_candidate_id,
                capability_id=capability_id,
                capability_revision=revision,
                registry_revision=registry_revision,
                arbitration_revision=arbitration.arbitration_revision,
                scene_recency_reason=recency.reason,
                active_intent=(arbitration.active_intent.to_dict() if arbitration.active_intent is not None else {}),
            )

        target = Path(target_path).expanduser().resolve(strict=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            saved = self._materialize_exact_parent(
                envelope=envelope,
                entry=entry,
                target_path=target,
                arbitration_revision=arbitration.arbitration_revision,
            )
        except Exception as exc:
            return CognitionCandidateFinalAdmissionResult(
                ok=False,
                admitted=False,
                reason=f"{ADMISSION_MATERIALIZATION_FAILED}:{type(exc).__name__}:{_stable_text(exc)}",
                source_run_id=envelope.source_run_id,
                candidate_id=candidate.intent_candidate_id,
                capability_id=capability_id,
                capability_revision=revision,
                registry_revision=registry_revision,
                arbitration_revision=arbitration.arbitration_revision,
                scene_recency_reason=recency.reason,
                active_intent=arbitration.active_intent.to_dict(),
            )

        return CognitionCandidateFinalAdmissionResult(
            ok=True,
            admitted=True,
            reason=ADMISSION_OK,
            source_run_id=envelope.source_run_id,
            candidate_id=candidate.intent_candidate_id,
            capability_id=capability_id,
            capability_revision=revision,
            registry_revision=registry_revision,
            arbitration_revision=arbitration.arbitration_revision,
            saved_blueprint_path=str(saved),
            scene_recency_reason=recency.reason,
            active_intent=arbitration.active_intent.to_dict(),
        )


__all__ = [
    "COGNITION_CANDIDATE_FINAL_ADMISSION_SCHEMA",
    "COGNITION_CANDIDATE_FINAL_ADMISSION_CONTRACT",
    "COGNITION_CANDIDATE_ENVELOPE_SCHEMA",
    "COGNITION_CANDIDATE_APPLICABILITY_CONTEXT_SCHEMA",
    "ADMISSION_INTENT_KIND",
    "ADMISSION_OK",
    "ADMISSION_NO_CANDIDATE",
    "ADMISSION_SCENE_STALE",
    "ADMISSION_APPLICABILITY_CONTEXT_MISSING",
    "ADMISSION_APPLICABILITY_MISMATCH",
    "CognitionCandidateEnvelope",
    "CognitionCandidateApplicabilityContext",
    "CognitionCandidateFinalAdmissionResult",
    "CognitionCandidateFinalAdmissionBridge",
]
