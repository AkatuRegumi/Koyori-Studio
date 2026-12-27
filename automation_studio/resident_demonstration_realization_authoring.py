from __future__ import annotations

"""DR3 Resident-owned Human Demonstration realization authoring bridge.

This service closes the product reachability gap left intentionally by DR1/DR2:
Resident-owned durable HD10C + HumanDemonstrationEpisode evidence is consumed
through the source-neutral realization/mapping seams, then the existing canonical
Blueprint authoring module materializes one normal Saved Blueprint v2 draft.

It does not execute the draft, arm HD verification, admit a capability, mutate a
Registry, create a RuntimePlan, invoke Runner, own Capture, or dispatch input.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from automation_studio.action_realization import ActionRealizationService
from automation_studio.action_realization_primitive_mapping import (
    MAPPING_STATUS_MAPPED,
    ActionRealizationPrimitiveMappingService,
)
from automation_studio.blueprint_draft_authoring import (
    ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT,
    materialize_action_realization_fragment_draft,
    save_materialized_action_realization_fragment_draft,
)
from automation_studio.human_demonstration_action_realization_provider import (
    HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND,
    HumanDemonstrationActionRealizationProvider,
)
from automation_studio.human_demonstration_episode_evidence import (
    HumanDemonstrationEpisodeEvidenceStore,
)
from automation_studio.human_demonstration_primitive_mapper import (
    HumanDemonstrationPrimitiveMapper,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.resident_learned_capability_grounding_verification import (
    ResidentLearnedCapabilityGroundingVerificationService,
)
from automation_studio.resident_demonstration_realization_review import (
    ResidentDemonstrationRealizationReviewService,
)


RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_SCHEMA = (
    "resident_demonstration_realization_authoring_result_v0_1"
)
RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_CONTRACT = (
    "resident_product_owned_hd10c_plus_durable_human_episode_to_dr1_dr2_existing_canonical_"
    "blueprint_authoring_normal_saved_blueprint_registered_for_durable_human_review_no_runtimeplan_no_runner_"
    "no_capture_no_input_dispatch_no_registry_mutation_no_admission_v0_2"
)


class ResidentDemonstrationRealizationAuthoringError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "DR3_RESIDENT_AUTHORING_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _text(value: Any, *, code: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ResidentDemonstrationRealizationAuthoringError(code)
    return text


@dataclass(frozen=True, slots=True)
class ResidentDemonstrationRealizationAuthoringResult:
    source_set_hash: str
    resolution_id: str
    target_path: str
    realization: dict[str, Any]
    primitive_mapping: dict[str, Any]
    materialized: bool
    reason: str
    draft: dict[str, Any] | None = None
    review: dict[str, Any] | None = None
    schema: str = RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_SCHEMA
    contract: str = RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_CONTRACT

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
            "materialized": bool(self.materialized),
            "reason": self.reason,
            "draft": self.draft,
            "review": self.review,
            "normal_saved_blueprint": bool(self.materialized),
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


class ResidentDemonstrationRealizationAuthoringService:
    """Product-owned consumer that closes DR1/DR2 into normal authoring."""

    def __init__(
        self,
        *,
        grounding_verification: ResidentLearnedCapabilityGroundingVerificationService,
        episode_store: HumanDemonstrationEpisodeEvidenceStore,
        node_registry: NodeRegistry,
        review_service: ResidentDemonstrationRealizationReviewService,
    ) -> None:
        if not isinstance(
            grounding_verification, ResidentLearnedCapabilityGroundingVerificationService
        ):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_GROUNDING_VERIFICATION_SERVICE_REQUIRED"
            )
        if not isinstance(episode_store, HumanDemonstrationEpisodeEvidenceStore):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_HUMAN_EPISODE_STORE_REQUIRED"
            )
        if not isinstance(node_registry, NodeRegistry):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_NODE_REGISTRY_REQUIRED"
            )
        if not isinstance(review_service, ResidentDemonstrationRealizationReviewService):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR4_REVIEW_SERVICE_REQUIRED"
            )
        self._grounding = grounding_verification
        self._episodes = episode_store
        self._registry = node_registry
        self._review = review_service
        self._realization = ActionRealizationService(
            [HumanDemonstrationActionRealizationProvider()]
        )
        self._mapping = ActionRealizationPrimitiveMappingService(
            node_registry, [HumanDemonstrationPrimitiveMapper()]
        )

    def author_draft(
        self,
        *,
        resolution_id: str,
        target_path: str | Path,
        source_set_hash: str = "",
        project_name: str = "",
        seed_blueprint_path: str | Path | None = None,
    ) -> dict[str, Any]:
        resolution = _text(resolution_id, code="DR3_RESOLUTION_ID_REQUIRED")
        target = Path(target_path).expanduser().resolve(strict=False)
        if not target.name:
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_TARGET_PATH_REQUIRED"
            )
        if target.exists():
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_TARGET_ALREADY_EXISTS", str(target)
            )

        status = self._grounding.status()
        resolved_source_set = str(source_set_hash or "").strip() or str(
            status.get("latest_source_set_hash", "") or ""
        ).strip()
        if not resolved_source_set:
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_SOURCE_SET_HASH_UNAVAILABLE"
            )
        projection = self._grounding.projection(
            "hd10c", source_set_hash=resolved_source_set
        )
        resolution_record = next(
            (
                item
                for item in projection.get("capability_candidate_grounding_resolutions", [])
                if str(item.get("capability_candidate_grounding_resolution_id", "")) == resolution
            ),
            None,
        )
        if not isinstance(resolution_record, Mapping):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_GROUNDING_RESOLUTION_NOT_FOUND", resolution
            )
        grounded = resolution_record.get("grounded_manifest_facing_facts")
        if not isinstance(grounded, Mapping):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_GROUNDED_MANIFEST_FACTS_REQUIRED", resolution
            )
        identity = grounded.get("stable_capability_identity_assignment")
        typed_inputs = grounded.get("typed_input_contract_grounding")
        typed_outputs = grounded.get("typed_output_contract_grounding")
        side_effect = grounded.get("side_effect_policy_grounding")
        if not isinstance(identity, Mapping):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_STABLE_CAPABILITY_IDENTITY_REQUIRED", resolution
            )
        if not isinstance(typed_inputs, Mapping) or not isinstance(typed_inputs.get("ports"), list):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_TYPED_INPUT_CONTRACT_REQUIRED", resolution
            )
        if not isinstance(typed_outputs, Mapping) or not isinstance(typed_outputs.get("ports"), list):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_TYPED_OUTPUT_CONTRACT_REQUIRED", resolution
            )
        if not isinstance(side_effect, Mapping):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_SIDE_EFFECT_POLICY_REQUIRED", resolution
            )
        capability_id = _text(identity.get("capability_id"), code="DR3_CAPABILITY_ID_REQUIRED")
        side_effect_policy = _text(
            side_effect.get("side_effect_policy"), code="DR3_SIDE_EFFECT_POLICY_REQUIRED"
        )
        snapshot = self._episodes.snapshot()

        realization_result = self._realization.realize(
            source_kind=HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND,
            source_payload={"projection": projection, "resolution_id": resolution},
        )
        if len(realization_result.candidates) != 1:
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_REALIZATION_CANDIDATE_COUNT_INVALID",
                str(len(realization_result.candidates)),
            )
        candidate = realization_result.candidates[0]
        mapping_result = self._mapping.map_candidate(
            candidate=candidate,
            source_payload={
                "projection": projection,
                "resolution_id": resolution,
                "episode_snapshot": snapshot,
            },
        )
        mapping_payload = mapping_result.to_dict()
        realization_payload = realization_result.to_dict()
        ready = bool(mapping_payload.get("ready_for_blueprint_draft", False))
        if not ready:
            return ResidentDemonstrationRealizationAuthoringResult(
                source_set_hash=resolved_source_set,
                resolution_id=resolution,
                target_path=target.as_posix(),
                realization=realization_payload,
                primitive_mapping=mapping_payload,
                materialized=False,
                reason="DR3_PRIMITIVE_MAPPING_NOT_READY",
                draft=None,
                review=None,
            ).to_dict()

        mappings = mapping_result.mappings
        if (
            len(mappings) != 1
            or mappings[0].mapping_status != MAPPING_STATUS_MAPPED
            or mappings[0].fragment is None
        ):
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_READY_MAPPING_INVARIANT_BROKEN"
            )
        fragment = mappings[0].fragment
        name = str(project_name or "").strip() or f"Koyori Realized {candidate.semantic_action_role}"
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
        )
        if draft.contract != ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT:
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_AUTHORING_CONTRACT_MISMATCH"
            )
        saved = save_materialized_action_realization_fragment_draft(
            draft, self._registry
        )
        if saved != target or not saved.is_file():
            raise ResidentDemonstrationRealizationAuthoringError(
                "DR3_SAVED_BLUEPRINT_IDENTITY_MISMATCH",
                f"expected={target} actual={saved}",
            )
        review = self._review.register_machine_draft(
            target_path=target,
            source_set_hash=resolved_source_set,
            resolution_id=resolution,
        )
        return ResidentDemonstrationRealizationAuthoringResult(
            source_set_hash=resolved_source_set,
            resolution_id=resolution,
            target_path=target.as_posix(),
            realization=realization_payload,
            primitive_mapping=mapping_payload,
            materialized=True,
            reason="DR3_NORMAL_SAVED_BLUEPRINT_MATERIALIZED",
            draft=draft.to_dict(),
            review=review,
        ).to_dict()


__all__ = [
    "RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_SCHEMA",
    "RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_CONTRACT",
    "ResidentDemonstrationRealizationAuthoringError",
    "ResidentDemonstrationRealizationAuthoringResult",
    "ResidentDemonstrationRealizationAuthoringService",
]
