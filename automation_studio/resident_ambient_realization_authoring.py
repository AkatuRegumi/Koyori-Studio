from __future__ import annotations

"""Product-owned Ambient realization authoring with explicit human primitive correction.

AL2 intentionally leaves causal input unresolved because Ambient observation does not
record what input caused a reviewed state transition.  This service closes that gap
only when a human supplies an explicit primitive correction.  The resulting mapped
fragment is handed to the same canonical normal Blueprint v2 authoring function and
existing DR4 review service used by Human Demonstration realization.

No execution, RuntimePlan, Runner, Capture, input dispatch, Registry mutation, or
capability admission occurs here.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from automation_studio.action_realization import ActionRealizationService
from automation_studio.action_realization_primitive_mapping import (
    MAPPING_STATUS_MAPPED,
    ActionRealizationPrimitiveMappingService,
)
from automation_studio.ambient_learning_action_realization_provider import (
    AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
    AmbientLearningActionRealizationProvider,
)
from automation_studio.ambient_learning_explicit_primitive_mapper import (
    AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_CONTRACT,
    AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_SCHEMA,
    AmbientLearningExplicitHumanPrimitiveMapper,
)
from automation_studio.blueprint_draft_authoring import (
    ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT,
    materialize_action_realization_fragment_draft,
    save_materialized_action_realization_fragment_draft,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.resident_demonstration_realization_review import (
    ResidentDemonstrationRealizationReviewService,
)
from automation_studio.resident_learned_capability_grounding_verification import (
    ResidentLearnedCapabilityGroundingVerificationService,
)


RESIDENT_AMBIENT_REALIZATION_AUTHORING_SCHEMA = "resident_ambient_realization_authoring_result_v0_1"
RESIDENT_AMBIENT_REALIZATION_AUTHORING_CONTRACT = (
    "resident_product_owned_pure_ambient_hd10c_candidate_plus_explicit_human_primitive_"
    "correction_to_existing_dr2_fragment_and_canonical_normal_saved_blueprint_then_existing_"
    "human_review_no_ambient_causal_input_inference_no_runtimeplan_no_runner_no_capture_no_"
    "input_dispatch_no_registry_mutation_no_admission_v0_1"
)


class ResidentAmbientRealizationAuthoringError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "AL2_AMBIENT_AUTHORING_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _text(value: Any, *, code: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ResidentAmbientRealizationAuthoringError(code)
    return text


@dataclass(frozen=True, slots=True)
class ResidentAmbientRealizationAuthoringResult:
    source_set_hash: str
    resolution_id: str
    target_path: str
    realization: dict[str, Any]
    primitive_mapping: dict[str, Any]
    human_primitive_correction: dict[str, Any]
    materialized: bool
    reason: str
    draft: dict[str, Any] | None = None
    review: dict[str, Any] | None = None
    schema: str = RESIDENT_AMBIENT_REALIZATION_AUTHORING_SCHEMA
    contract: str = RESIDENT_AMBIENT_REALIZATION_AUTHORING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": True,
            "source_set_hash": self.source_set_hash,
            "resolution_id": self.resolution_id,
            "target_path": self.target_path,
            "realization": self.realization,
            "primitive_mapping": self.primitive_mapping,
            "human_primitive_correction": self.human_primitive_correction,
            "materialized": bool(self.materialized),
            "reason": self.reason,
            "draft": self.draft,
            "review": self.review,
            "normal_saved_blueprint": bool(self.materialized),
            "ambient_provenance_preserved": True,
            "ambient_rewritten_as_human_demonstration": False,
            "causal_input_inferred_from_ambient_transition": False,
            "explicit_human_primitive_correction_required": True,
            "human_review_required": bool(self.materialized),
            "automatic_execution": False,
            "verification_armed": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "execution_authority": False,
            "registry_mutated": False,
            "admission_performed": False,
        }


class ResidentAmbientRealizationAuthoringService:
    def __init__(
        self,
        *,
        grounding_verification: ResidentLearnedCapabilityGroundingVerificationService,
        node_registry: NodeRegistry,
        review_service: ResidentDemonstrationRealizationReviewService,
    ) -> None:
        if not isinstance(grounding_verification, ResidentLearnedCapabilityGroundingVerificationService):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_GROUNDING_VERIFICATION_SERVICE_REQUIRED")
        if not isinstance(node_registry, NodeRegistry):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_NODE_REGISTRY_REQUIRED")
        if not isinstance(review_service, ResidentDemonstrationRealizationReviewService):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_REVIEW_SERVICE_REQUIRED")
        self._grounding = grounding_verification
        self._registry = node_registry
        self._review = review_service
        self._realization = ActionRealizationService([AmbientLearningActionRealizationProvider()])
        self._mapping = ActionRealizationPrimitiveMappingService(
            node_registry, [AmbientLearningExplicitHumanPrimitiveMapper()]
        )

    def author_draft(
        self,
        *,
        resolution_id: str,
        target_path: str | Path,
        human_primitive_correction: Mapping[str, Any],
        source_set_hash: str = "",
        project_name: str = "",
        seed_blueprint_path: str | Path | None = None,
    ) -> dict[str, Any]:
        resolution = _text(resolution_id, code="AL2_AMBIENT_RESOLUTION_ID_REQUIRED")
        target = Path(target_path).expanduser().resolve(strict=False)
        if not target.name:
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_TARGET_PATH_REQUIRED")
        if target.exists():
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_TARGET_ALREADY_EXISTS", str(target))
        correction = dict(human_primitive_correction or {})
        correction.setdefault("schema", AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_SCHEMA)
        correction.setdefault("contract", AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_CONTRACT)

        status = self._grounding.status()
        resolved_source_set = str(source_set_hash or "").strip() or str(
            status.get("latest_source_set_hash", "") or ""
        ).strip()
        if not resolved_source_set:
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_SOURCE_SET_HASH_UNAVAILABLE")
        projection = self._grounding.projection("hd10c", source_set_hash=resolved_source_set)
        resolution_record = next(
            (
                item
                for item in projection.get("capability_candidate_grounding_resolutions", [])
                if str(item.get("capability_candidate_grounding_resolution_id", "")) == resolution
            ),
            None,
        )
        if not isinstance(resolution_record, Mapping):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_GROUNDING_RESOLUTION_NOT_FOUND", resolution)
        grounded = resolution_record.get("grounded_manifest_facing_facts")
        if not isinstance(grounded, Mapping):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_GROUNDED_MANIFEST_FACTS_REQUIRED", resolution)
        identity = grounded.get("stable_capability_identity_assignment")
        typed_inputs = grounded.get("typed_input_contract_grounding")
        typed_outputs = grounded.get("typed_output_contract_grounding")
        side_effect = grounded.get("side_effect_policy_grounding")
        if not isinstance(identity, Mapping):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_STABLE_CAPABILITY_IDENTITY_REQUIRED", resolution)
        if not isinstance(typed_inputs, Mapping) or not isinstance(typed_inputs.get("ports"), list):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_TYPED_INPUT_CONTRACT_REQUIRED", resolution)
        if not isinstance(typed_outputs, Mapping) or not isinstance(typed_outputs.get("ports"), list):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_TYPED_OUTPUT_CONTRACT_REQUIRED", resolution)
        if not isinstance(side_effect, Mapping):
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_SIDE_EFFECT_POLICY_REQUIRED", resolution)
        capability_id = _text(identity.get("capability_id"), code="AL2_AMBIENT_CAPABILITY_ID_REQUIRED")
        side_effect_policy = _text(
            side_effect.get("side_effect_policy"), code="AL2_AMBIENT_SIDE_EFFECT_POLICY_REQUIRED"
        )

        realization_result = self._realization.realize(
            source_kind=AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
            source_payload={"projection": projection, "resolution_id": resolution},
        )
        if len(realization_result.candidates) != 1:
            raise ResidentAmbientRealizationAuthoringError(
                "AL2_AMBIENT_REALIZATION_CANDIDATE_COUNT_INVALID", str(len(realization_result.candidates))
            )
        candidate = realization_result.candidates[0]
        mapping_result = self._mapping.map_candidate(
            candidate=candidate,
            source_payload={
                "projection": projection,
                "resolution_id": resolution,
                "human_primitive_correction": correction,
            },
        )
        realization_payload = realization_result.to_dict()
        mapping_payload = mapping_result.to_dict()
        if not bool(mapping_payload.get("ready_for_blueprint_draft", False)):
            return ResidentAmbientRealizationAuthoringResult(
                source_set_hash=resolved_source_set,
                resolution_id=resolution,
                target_path=target.as_posix(),
                realization=realization_payload,
                primitive_mapping=mapping_payload,
                human_primitive_correction=correction,
                materialized=False,
                reason="AL2_AMBIENT_PRIMITIVE_CORRECTION_NOT_READY",
            ).to_dict()
        mappings = mapping_result.mappings
        if len(mappings) != 1 or mappings[0].mapping_status != MAPPING_STATUS_MAPPED or mappings[0].fragment is None:
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_READY_MAPPING_INVARIANT_BROKEN")
        fragment = mappings[0].fragment
        name = str(project_name or "").strip() or f"Koyori Ambient Realized {candidate.semantic_action_role}"
        correction_provenance = dict(mappings[0].provenance)
        correction_provenance.update(
            {
                "source_kind": AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
                "ambient_provenance_preserved": True,
                "ambient_rewritten_as_human_demonstration": False,
                "causal_input_inferred_from_ambient_transition": False,
            }
        )
        draft = materialize_action_realization_fragment_draft(
            fragment,
            self._registry,
            target_path=target,
            project_name=name,
            source_candidate_id=candidate.candidate_id,
            environment_contract_id=candidate.environment_contract_id,
            semantic_action_role=candidate.semantic_action_role,
            capability_id=capability_id,
            typed_input_ports=typed_inputs.get("ports", []),
            typed_output_ports=typed_outputs.get("ports", []),
            side_effect_policy=side_effect_policy,
            seed_blueprint_path=seed_blueprint_path,
            realization_source_kind=AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
            source_authoring_provenance=correction_provenance,
        )
        if draft.contract != ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT:
            raise ResidentAmbientRealizationAuthoringError("AL2_AMBIENT_AUTHORING_CONTRACT_MISMATCH")
        saved = save_materialized_action_realization_fragment_draft(draft, self._registry)
        if saved != target or not saved.is_file():
            raise ResidentAmbientRealizationAuthoringError(
                "AL2_AMBIENT_SAVED_BLUEPRINT_IDENTITY_MISMATCH", f"expected={target} actual={saved}"
            )
        review = self._review.register_machine_draft(
            target_path=target,
            source_set_hash=resolved_source_set,
            resolution_id=resolution,
        )
        return ResidentAmbientRealizationAuthoringResult(
            source_set_hash=resolved_source_set,
            resolution_id=resolution,
            target_path=target.as_posix(),
            realization=realization_payload,
            primitive_mapping=mapping_payload,
            human_primitive_correction=correction,
            materialized=True,
            reason="AL2_AMBIENT_NORMAL_SAVED_BLUEPRINT_MATERIALIZED_AFTER_EXPLICIT_HUMAN_PRIMITIVE_CORRECTION",
            draft=draft.to_dict(),
            review=review,
        ).to_dict()


__all__ = [
    "RESIDENT_AMBIENT_REALIZATION_AUTHORING_SCHEMA",
    "RESIDENT_AMBIENT_REALIZATION_AUTHORING_CONTRACT",
    "ResidentAmbientRealizationAuthoringError",
    "ResidentAmbientRealizationAuthoringResult",
    "ResidentAmbientRealizationAuthoringService",
]
