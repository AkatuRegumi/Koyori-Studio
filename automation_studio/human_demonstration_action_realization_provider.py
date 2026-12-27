from __future__ import annotations

"""DR1 Human Demonstration provider for the source-neutral Action Realization seam.

This provider consumes the already-grounded HD10C projection.  It copies only
explicitly grounded semantic facts plus exact recurrent behavior evidence identities
into an ``ActionRealizationCandidate``.  It does not interpret raw key/mouse events,
select a NodeSpec, choose parameters, select one behavior variant, materialize a
Blueprint, or gain any execution authority.

Primitive mapping is deliberately deferred to DR2.
"""

from copy import deepcopy
from typing import Any, Mapping

from automation_studio.action_realization import (
    ActionRealizationCandidate,
    ActionRealizationError,
    ActionRealizationPrimitiveRequirement,
    build_action_realization_candidate,
)
from automation_studio.human_demonstration_capability_candidate_grounding_resolution import (
    validate_human_demonstration_capability_candidate_grounding_resolution,
)
from automation_studio.supervised_typed_semantic_transition_proposal import (
    SOURCE_KIND_MANUAL_HD9B,
)


HUMAN_DEMONSTRATION_REALIZATION_PROVIDER_ID = (
    "human_demonstration_grounded_realization_provider_v0_1"
)
HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND = "human_demonstration"


class HumanDemonstrationActionRealizationProvider:
    provider_id = HUMAN_DEMONSTRATION_REALIZATION_PROVIDER_ID
    source_kind = HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND

    @staticmethod
    def _candidate_from_projection(
        projection: Mapping[str, Any], candidate_id: str
    ) -> dict[str, Any]:
        matches: list[dict[str, Any]] = []
        for hd10b in projection["source_hd10b_projections"]:
            for hd10a in hd10b["source_hd10a_projections"]:
                for candidate in hd10a["capability_candidate_proposals"]:
                    if str(candidate["capability_candidate_proposal_id"]) == candidate_id:
                        matches.append(deepcopy(candidate))
        if len(matches) != 1:
            raise ActionRealizationError(
                "HD_REALIZATION_SOURCE_CANDIDATE_REQUIRED_OR_AMBIGUOUS", candidate_id
            )
        return matches[0]

    @staticmethod
    def _resolution(
        projection: Mapping[str, Any], resolution_id: str
    ) -> dict[str, Any]:
        matches = [
            deepcopy(item)
            for item in projection["capability_candidate_grounding_resolutions"]
            if str(item["capability_candidate_grounding_resolution_id"]) == resolution_id
        ]
        if len(matches) != 1:
            raise ActionRealizationError(
                "HD_REALIZATION_GROUNDING_RESOLUTION_REQUIRED_OR_AMBIGUOUS", resolution_id
            )
        return matches[0]

    @staticmethod
    def _grounded_fact(
        grounded: Mapping[str, Any], requirement_id: str
    ) -> dict[str, Any]:
        value = grounded.get(requirement_id)
        if not isinstance(value, Mapping) or not value:
            raise ActionRealizationError(
                "HD_REALIZATION_REQUIRED_GROUNDING_MISSING", requirement_id
            )
        return deepcopy(dict(value))

    def realize(
        self, source_payload: Mapping[str, Any]
    ) -> tuple[ActionRealizationCandidate, ...]:
        if not isinstance(source_payload, Mapping):
            raise ActionRealizationError("HD_REALIZATION_SOURCE_PAYLOAD_OBJECT_REQUIRED")
        projection_raw = source_payload.get("projection")
        resolution_id = str(source_payload.get("resolution_id", "") or "").strip()
        if not resolution_id:
            raise ActionRealizationError("HD_REALIZATION_RESOLUTION_ID_REQUIRED")
        projection = validate_human_demonstration_capability_candidate_grounding_resolution(
            projection_raw
        )
        resolution = self._resolution(projection, resolution_id)
        candidate_id = str(resolution["source_capability_candidate_proposal_id"])
        source_candidate = self._candidate_from_projection(projection, candidate_id)
        if str(source_candidate["semantic_precondition_effect_signature_hash"]) != str(
            resolution["semantic_precondition_effect_signature_hash"]
        ):
            raise ActionRealizationError("HD_REALIZATION_SEMANTIC_SIGNATURE_MISMATCH")

        grounded_subjects = source_candidate.get("supporting_grounded_source_subjects")
        if not isinstance(grounded_subjects, list) or not grounded_subjects:
            raise ActionRealizationError("HD_REALIZATION_GROUNDED_SOURCE_SUBJECTS_REQUIRED")
        grounded_source_kinds = tuple(
            sorted(
                {
                    str(subject.get("source_kind", "") or "").strip()
                    for subject in grounded_subjects
                    if isinstance(subject, Mapping)
                    and str(subject.get("source_kind", "") or "").strip()
                }
            )
        )
        # Source authority stays explicit.  The generic HD9C+ semantic chain also
        # accepts Ambient GR2 evidence, but this provider is specifically the Human
        # Demonstration provider.  Mixed or ambient-only evidence must wait for a
        # separate source provider instead of being relabelled as human demonstration.
        if grounded_source_kinds != (SOURCE_KIND_MANUAL_HD9B,):
            detail = ",".join(grounded_source_kinds) or "missing_source_kind"
            raise ActionRealizationError(
                "HD_REALIZATION_SOURCE_KIND_NOT_PURE_HUMAN_DEMONSTRATION", detail
            )

        grounded = resolution["grounded_manifest_facing_facts"]
        intent = self._grounded_fact(grounded, "intent_family_and_signature_grounding")
        precondition_wrapper = self._grounded_fact(
            grounded, "canonical_precondition_semantic_mapping"
        )
        effect_wrapper = self._grounded_fact(
            grounded, "canonical_effect_semantic_mapping"
        )
        applicability_wrapper = self._grounded_fact(
            grounded, "applicability_contract_grounding"
        )

        semantic_role = str(intent.get("intent_family", "") or "").strip()
        if not semantic_role:
            raise ActionRealizationError("HD_REALIZATION_INTENT_FAMILY_REQUIRED")
        intent_signature = intent.get("intent_signature")
        if not isinstance(intent_signature, Mapping) or not intent_signature:
            raise ActionRealizationError("HD_REALIZATION_INTENT_SIGNATURE_REQUIRED")

        applicability = applicability_wrapper.get("applicability")
        if not isinstance(applicability, Mapping):
            raise ActionRealizationError("HD_REALIZATION_APPLICABILITY_REQUIRED")
        environment_contract_id = str(
            applicability.get("environment_contract_id", "") or ""
        ).strip()
        if not environment_contract_id:
            raise ActionRealizationError("HD_REALIZATION_ENVIRONMENT_CONTRACT_REQUIRED")
        intent_environment = str(
            intent_signature.get("environment_contract_id", "") or ""
        ).strip()
        if intent_environment and intent_environment != environment_contract_id:
            raise ActionRealizationError("HD_REALIZATION_ENVIRONMENT_CONTRACT_MISMATCH")

        precondition = precondition_wrapper.get("canonical_manifest_precondition")
        effect = effect_wrapper.get("canonical_manifest_effect")
        if not isinstance(precondition, Mapping) or not precondition:
            raise ActionRealizationError("HD_REALIZATION_PRECONDITION_REQUIRED")
        if not isinstance(effect, Mapping) or not effect:
            raise ActionRealizationError("HD_REALIZATION_EFFECT_REQUIRED")

        behavior_signatures = tuple(
            sorted(
                {
                    str(value).strip()
                    for value in source_candidate[
                        "distinct_transition_support_signature_hashes"
                    ]
                    if str(value).strip()
                }
            )
        )
        if not behavior_signatures:
            raise ActionRealizationError("HD_REALIZATION_BEHAVIOR_SUPPORT_REQUIRED")
        requirements = tuple(
            ActionRealizationPrimitiveRequirement.create(
                requirement_family="observed_interaction_realization",
                evidence_refs=(f"transition_support_signature:{signature}",),
            )
            for signature in behavior_signatures
        )

        ambiguities: list[dict[str, Any]] = []
        if int(source_candidate["behavior_correspondence_variant_count"]) > 1:
            ambiguities.append(
                {
                    "kind": "multiple_observed_behavior_variants",
                    "variant_count": int(
                        source_candidate["behavior_correspondence_variant_count"]
                    ),
                    "transition_support_signature_hashes": list(behavior_signatures),
                    "selection_performed": False,
                }
            )
        if bool(source_candidate["source_identity_ambiguity_present"]):
            ambiguities.append(
                {
                    "kind": "source_identity_ambiguity",
                    "selection_performed": False,
                }
            )
        if bool(source_candidate["observed_counterevidence_present"]):
            ambiguities.append(
                {
                    "kind": "observed_counterevidence",
                    "counterevidence_kinds": list(
                        source_candidate["observed_counterevidence_kinds"]
                    ),
                    "selection_performed": False,
                }
            )

        source_refs = {
            f"hd10c.projection:{projection['projection_hash']}",
            f"hd10c.resolution:{resolution_id}",
            f"hd10a.candidate:{candidate_id}",
            f"hd9i.boundary:{resolution['source_semantic_capability_boundary_hypothesis_id']}",
        }
        source_refs.update(
            f"hd10c.grounding:{value}" for value in resolution["grounding_evidence_ids"]
        )
        source_refs.update(
            f"transition_support_signature:{value}" for value in behavior_signatures
        )

        support = {
            "semantic_precondition_effect_signature_hash": str(
                resolution["semantic_precondition_effect_signature_hash"]
            ),
            "supporting_grounded_source_subject_count": int(
                source_candidate["supporting_grounded_source_subject_count"]
            ),
            "behavior_correspondence_variant_count": int(
                source_candidate["behavior_correspondence_variant_count"]
            ),
            "distinct_transition_support_signature_count": len(behavior_signatures),
            "grounding_evidence_count": int(resolution["grounding_evidence_count"]),
            "grounding_scope_complete": bool(resolution["grounding_scope_complete"]),
            "behavior_variant_selection_performed": False,
            "grounded_source_kinds": list(grounded_source_kinds),
            "pure_human_demonstration_source": True,
        }
        provenance = {
            "source_hd10c_projection_hash": str(projection["projection_hash"]),
            "source_capability_candidate_grounding_resolution_id": resolution_id,
            "source_capability_candidate_proposal_id": candidate_id,
            "source_semantic_capability_boundary_hypothesis_id": str(
                resolution["source_semantic_capability_boundary_hypothesis_id"]
            ),
            "grounding_evidence_ids": list(resolution["grounding_evidence_ids"]),
            "human_semantic_labels": list(source_candidate["human_semantic_labels"]),
            "human_labels_used_for_realization_identity": False,
            "raw_input_interpreted_as_capability_truth": False,
            "behavior_variant_selected": False,
            "grounded_source_kinds": list(grounded_source_kinds),
            "ambient_evidence_relabelled_as_human_demonstration": False,
        }

        return (
            build_action_realization_candidate(
                source_kind=self.source_kind,
                source_evidence_refs=sorted(source_refs),
                environment_contract_id=environment_contract_id,
                semantic_action_role=semantic_role,
                precondition_signature=precondition,
                effect_signature=effect,
                primitive_requirements=requirements,
                ambiguities=ambiguities,
                support=support,
                provenance=provenance,
            ),
        )


__all__ = [
    "HUMAN_DEMONSTRATION_REALIZATION_PROVIDER_ID",
    "HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND",
    "HumanDemonstrationActionRealizationProvider",
]
