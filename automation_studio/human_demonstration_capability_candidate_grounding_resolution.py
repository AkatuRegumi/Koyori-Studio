from __future__ import annotations

"""HD10C explicit authoritative semantic/typed grounding over HD10B assessments.

HD10C is still pre-manifest and pre-admission.  It accepts only explicitly supplied,
source-bound grounding packets and validates a narrow set of manifest-facing facts
against the already-sealed LC1/SC1 contracts.  It never infers semantics from the
opaque HD9 human-state literals, never selects a behavior variant as action identity,
and never treats a grounding packet as proof of execution causality or Capability
boundary/granularity verification.

This slice may resolve only authoring-safe grounding requirements:

* stable logical capability_id (revision/content hash remain deferred),
* intent family/signature,
* typed input/output port signatures,
* canonical SceneState precondition/effect mappings,
* applicability contract shape,
* verification contract shape,
* side-effect policy classification.

Executable Blueprint integrity, semantic/effect verification, causal binding,
Capability boundary/granularity verification, counterevidence review and source
identity ambiguity handling remain blocked for later stages.  No LearnedCapabilityManifest
is materialized and LearnedCapabilityRegistry is never imported or mutated.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.environment_goal_contract import REQUEST_SIDE_EFFECT_CLASSES
from automation_studio.human_demonstration_capability_candidate_admission_assessment import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_admission_assessment,
)
from automation_studio.learned_capability_manifest import LearnedCapabilityPortSignature
from automation_studio.learned_capability_semantic_contract import (
    normalize_scene_state_predicate,
    normalize_scene_state_verification,
    normalize_verified_scene_state_effect,
)


HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA = (
    "human_demonstration_capability_candidate_grounding_packet_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT = (
    "explicit_source_bound_hd10c_human_or_product_authority_grounding_packet_for_narrow_manifest_"
    "facing_candidate_facts_no_automatic_semantic_parsing_no_execution_truth_claim_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA = (
    "human_demonstration_capability_candidate_grounding_resolution_projection_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_RESOLUTION_SCHEMA = (
    "human_demonstration_capability_candidate_grounding_resolution_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_RESIDUAL_SCHEMA = (
    "human_demonstration_capability_candidate_grounding_resolution_residual_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT = (
    "deterministic_fail_closed_hd10c_explicit_candidate_semantic_typed_grounding_resolution_over_"
    "validated_hd10b_assessments_and_explicit_source_bound_grounding_packets_validate_lc1_port_"
    "signatures_sc1_scene_predicate_effect_verification_shapes_and_side_effect_policy_preserve_"
    "opaque_literals_behavior_variants_counterevidence_and_source_ambiguity_resolve_only_narrow_"
    "authoring_safe_grounding_requirements_leave_executable_and_verified_causal_boundary_claims_"
    "blocked_no_manifest_no_registry_no_blueprint_runtime_runner_capture_input_or_model_authority_"
    "v0_1"
)

MAX_SOURCES = 128
MAX_PACKETS = 8192
MAX_RESOLUTIONS = 8192
MAX_RESIDUALS = 32768
MAX_TEXT = 4096

GROUNDING_AUTHORITY_KINDS = frozenset(
    {
        "explicit_human_authoring",
        "approved_project_metadata",
        "canonical_product_fact",
    }
)

# HD10C intentionally resolves only facts whose structure can be validated without
# pretending that an executable path or causal verification has already happened.
HD10C_SUPPORTED_REQUIREMENTS = frozenset(
    {
        "stable_capability_identity_assignment",
        "intent_family_and_signature_grounding",
        "typed_input_contract_grounding",
        "typed_output_contract_grounding",
        "canonical_precondition_semantic_mapping",
        "canonical_effect_semantic_mapping",
        "applicability_contract_grounding",
        "verification_contract_grounding",
        "side_effect_policy_grounding",
    }
)

HD10C_DEFERRED_REQUIREMENTS = frozenset(
    {
        "executable_blueprint_reference_grounding",
        "semantic_precondition_verification",
        "semantic_effect_verification",
        "causal_binding_verification",
        "capability_boundary_verification",
        "capability_granularity_verification",
        "source_identity_ambiguity_resolution_or_admission_policy_handling",
        "counterevidence_review_or_admission_policy_handling",
    }
)


class HumanDemonstrationCapabilityCandidateGroundingResolutionError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _stable_text(value: Any, *, code: str) -> str:
    if not isinstance(value, str):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(code)
    text = value.strip()
    if not text or len(text) > MAX_TEXT:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(code)
    if any(ord(ch) < 32 for ch in text):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(code)
    return text


def _strict_keys(payload: Mapping[str, Any], allowed: set[str], code: str) -> None:
    extra = sorted(str(key) for key in set(payload) - allowed)
    if extra:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            f"{code}:{','.join(extra)}"
        )


def _string_list(value: Any, *, code: str, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(code)
    result = [_stable_text(item, code=code) for item in value]
    if not allow_empty and not result:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(code)
    if len(result) != len(set(result)):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(code)
    return sorted(result)


def _packet_id(packet_hash: str) -> str:
    return "hd10c.grounding." + packet_hash[7:31]


def _resolution_id(source_hash: str, assessment_id: str, packet_ids: Sequence[str]) -> str:
    return "hd10c.resolution." + _sha256(
        {
            "source_hd10b_projection_hash": source_hash,
            "source_capability_candidate_admission_assessment_id": assessment_id,
            "grounding_evidence_ids": sorted(packet_ids),
            "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT,
        }
    )[7:31]


def _residual_id(source_hash: str, upstream_id: str) -> str:
    return "hd10c.residual." + _sha256(
        {
            "source_hd10b_projection_hash": source_hash,
            "source_hd10b_residual_id": upstream_id,
            "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT,
        }
    )[7:31]


def _normalize_port_payload(payload: Any, *, direction: str, code: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(code)
    data = dict(payload)
    _strict_keys(data, {"ports"}, f"{code}_ADDITIONAL_FIELD")
    ports_raw = data.get("ports")
    if not isinstance(ports_raw, list):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(code)
    ports: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in ports_raw:
        try:
            port = LearnedCapabilityPortSignature.from_dict(raw)
        except Exception as exc:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                f"{code}:{exc}"
            ) from exc
        if port.direction != direction:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                f"{code}_DIRECTION_MISMATCH"
            )
        if port.port_id in seen_ids:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                f"{code}_DUPLICATE_PORT_ID"
            )
        seen_ids.add(port.port_id)
        ports.append(port.to_dict())
    ports.sort(key=lambda item: str(item["port_id"]))
    return {"ports": ports}


def _normalize_applicability(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_APPLICABILITY_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(data, {"applicability"}, "HD10C_APPLICABILITY_WRAPPER_ADDITIONAL_FIELD")
    value = data.get("applicability")
    if not isinstance(value, Mapping):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_APPLICABILITY_OBJECT_REQUIRED"
        )
    app = dict(value)
    allowed = {
        "learning_scope_id",
        "environment_contract_id",
        "composition_family",
        "allowed_goal_intents",
        "allowed_side_effect_policies",
        "action_affordance",
    }
    _strict_keys(app, allowed, "HD10C_APPLICABILITY_ADDITIONAL_FIELD")
    normalized: dict[str, Any] = {}
    for key in ("learning_scope_id", "environment_contract_id", "composition_family"):
        if key in app:
            normalized[key] = _stable_text(app[key], code=f"HD10C_APPLICABILITY_{key.upper()}_INVALID")
    if "allowed_goal_intents" in app:
        normalized["allowed_goal_intents"] = _string_list(
            app["allowed_goal_intents"], code="HD10C_APPLICABILITY_GOAL_INTENTS_INVALID"
        )
    if "allowed_side_effect_policies" in app:
        policies = _string_list(
            app["allowed_side_effect_policies"],
            code="HD10C_APPLICABILITY_SIDE_EFFECT_POLICIES_INVALID",
        )
        if any(policy not in REQUEST_SIDE_EFFECT_CLASSES for policy in policies):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_APPLICABILITY_SIDE_EFFECT_POLICY_UNSUPPORTED"
            )
        normalized["allowed_side_effect_policies"] = policies
    if "action_affordance" in app:
        if not isinstance(app["action_affordance"], Mapping):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_APPLICABILITY_ACTION_AFFORDANCE_INVALID"
            )
        normalized["action_affordance"] = deepcopy(dict(app["action_affordance"]))
    if not normalized:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_APPLICABILITY_EMPTY"
        )
    return {"applicability": normalized}


def _normalize_resolution(requirement_id: str, payload: Any) -> dict[str, Any]:
    if requirement_id not in HD10C_SUPPORTED_REQUIREMENTS:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            f"HD10C_REQUIREMENT_NOT_RESOLVABLE_IN_THIS_STAGE:{requirement_id}"
        )
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            f"HD10C_RESOLUTION_OBJECT_REQUIRED:{requirement_id}"
        )
    data = dict(payload)

    if requirement_id == "stable_capability_identity_assignment":
        _strict_keys(
            data,
            {"capability_id", "revision_assignment_deferred_until_manifest_content_identity"},
            "HD10C_CAPABILITY_ID_ADDITIONAL_FIELD",
        )
        if "revision_assignment_deferred_until_manifest_content_identity" in data and data.get(
            "revision_assignment_deferred_until_manifest_content_identity"
        ) is not True:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_CAPABILITY_REVISION_DEFER_FLAG_INVALID"
            )
        return {
            "capability_id": _stable_text(
                data.get("capability_id"), code="HD10C_CAPABILITY_ID_INVALID"
            ),
            "revision_assignment_deferred_until_manifest_content_identity": True,
        }

    if requirement_id == "intent_family_and_signature_grounding":
        _strict_keys(data, {"intent_family", "intent_signature"}, "HD10C_INTENT_ADDITIONAL_FIELD")
        intent_family = _stable_text(
            data.get("intent_family"), code="HD10C_INTENT_FAMILY_INVALID"
        )
        signature = data.get("intent_signature")
        if not isinstance(signature, Mapping) or not signature:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_INTENT_SIGNATURE_INVALID"
            )
        return {"intent_family": intent_family, "intent_signature": deepcopy(dict(signature))}

    if requirement_id == "typed_input_contract_grounding":
        return _normalize_port_payload(data, direction="input", code="HD10C_TYPED_INPUTS_INVALID")

    if requirement_id == "typed_output_contract_grounding":
        return _normalize_port_payload(data, direction="output", code="HD10C_TYPED_OUTPUTS_INVALID")

    if requirement_id == "canonical_precondition_semantic_mapping":
        _strict_keys(
            data,
            {
                "source_state_predicate_proposal_id",
                "predicate",
                "canonical_manifest_precondition",
                "canonical_fact_key",
            },
            "HD10C_PRECONDITION_MAPPING_ADDITIONAL_FIELD",
        )
        source_id = _stable_text(
            data.get("source_state_predicate_proposal_id"),
            code="HD10C_PRECONDITION_SOURCE_ID_INVALID",
        )
        predicate_payload = data.get("predicate")
        if predicate_payload is None and isinstance(data.get("canonical_manifest_precondition"), Mapping):
            canonical = dict(data["canonical_manifest_precondition"])
            canonical.pop("kind", None)
            predicate_payload = canonical
        try:
            predicate = normalize_scene_state_predicate(predicate_payload, require_fresh_default=True)
        except Exception as exc:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                f"HD10C_PRECONDITION_SEMANTIC_INVALID:{exc}"
            ) from exc
        if data.get("canonical_fact_key") not in (None, predicate.fact_key):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_PRECONDITION_FACT_KEY_MISMATCH"
            )
        if predicate.require_fresh is not True:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_PRECONDITION_FRESHNESS_REQUIRED"
            )
        return {
            "source_state_predicate_proposal_id": source_id,
            "canonical_manifest_precondition": {
                "kind": "scene_state_predicate",
                "scene_path": predicate.scene_path,
                "operator": predicate.operator,
                "expected": deepcopy(predicate.expected),
                "require_fresh": True,
            },
            "canonical_fact_key": predicate.fact_key,
        }

    if requirement_id == "canonical_effect_semantic_mapping":
        _strict_keys(
            data,
            {
                "source_state_predicate_proposal_id",
                "effect",
                "canonical_manifest_effect",
                "canonical_fact_key",
            },
            "HD10C_EFFECT_MAPPING_ADDITIONAL_FIELD",
        )
        source_id = _stable_text(
            data.get("source_state_predicate_proposal_id"),
            code="HD10C_EFFECT_SOURCE_ID_INVALID",
        )
        effect_payload = data.get("effect")
        if effect_payload is None and isinstance(data.get("canonical_manifest_effect"), Mapping):
            effect_payload = dict(data["canonical_manifest_effect"])
        try:
            effect = normalize_verified_scene_state_effect(effect_payload)
        except Exception as exc:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                f"HD10C_EFFECT_SEMANTIC_INVALID:{exc}"
            ) from exc
        if data.get("canonical_fact_key") not in (None, effect.fact_key):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_EFFECT_FACT_KEY_MISMATCH"
            )
        return {
            "source_state_predicate_proposal_id": source_id,
            "canonical_manifest_effect": {
                "kind": "verified_scene_state_transition",
                "scene_path": effect.scene_path,
                "operator": effect.operator,
                "expected": deepcopy(effect.expected),
            },
            "canonical_fact_key": effect.fact_key,
        }

    if requirement_id == "applicability_contract_grounding":
        return _normalize_applicability(data)

    if requirement_id == "verification_contract_grounding":
        _strict_keys(
            data,
            {"verification", "canonical_fact_key"},
            "HD10C_VERIFICATION_WRAPPER_ADDITIONAL_FIELD",
        )
        try:
            verification = normalize_scene_state_verification(data.get("verification"))
        except Exception as exc:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                f"HD10C_VERIFICATION_INVALID:{exc}"
            ) from exc
        if data.get("canonical_fact_key") not in (None, verification.predicate.fact_key):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_VERIFICATION_FACT_KEY_MISMATCH"
            )
        if verification.predicate.require_fresh is not True:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_VERIFICATION_FRESHNESS_REQUIRED"
            )
        return {
            "verification": {
                "scene_path": verification.predicate.scene_path,
                "operator": verification.predicate.operator,
                "expected": deepcopy(verification.predicate.expected),
                "require_fresh": True,
                "settle_seconds": verification.settle_seconds,
            },
            "canonical_fact_key": verification.predicate.fact_key,
        }

    if requirement_id == "side_effect_policy_grounding":
        _strict_keys(data, {"side_effect_policy"}, "HD10C_SIDE_EFFECT_POLICY_ADDITIONAL_FIELD")
        policy = _stable_text(
            data.get("side_effect_policy"), code="HD10C_SIDE_EFFECT_POLICY_INVALID"
        )
        if policy not in REQUEST_SIDE_EFFECT_CLASSES:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_SIDE_EFFECT_POLICY_UNSUPPORTED"
            )
        return {"side_effect_policy": policy}

    raise AssertionError(requirement_id)


def validate_human_demonstration_capability_candidate_grounding_packet(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_GROUNDING_PACKET_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(
        data,
        {
            "schema",
            "contract",
            "source_hd10b_projection_hash",
            "source_capability_candidate_admission_assessment_id",
            "source_capability_candidate_proposal_id",
            "authority_kind",
            "authority_reference",
            "evidence_refs",
            "resolutions",
        },
        "HD10C_GROUNDING_PACKET_ADDITIONAL_FIELD",
    )
    if data.get("schema") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_GROUNDING_PACKET_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_GROUNDING_PACKET_CONTRACT_UNSUPPORTED"
        )
    source_hash = _stable_text(
        data.get("source_hd10b_projection_hash"), code="HD10C_SOURCE_HD10B_HASH_INVALID"
    )
    if not source_hash.startswith("sha256:"):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_SOURCE_HD10B_HASH_INVALID"
        )
    assessment_id = _stable_text(
        data.get("source_capability_candidate_admission_assessment_id"),
        code="HD10C_SOURCE_ASSESSMENT_ID_INVALID",
    )
    candidate_id = _stable_text(
        data.get("source_capability_candidate_proposal_id"),
        code="HD10C_SOURCE_CANDIDATE_ID_INVALID",
    )
    authority_kind = _stable_text(
        data.get("authority_kind"), code="HD10C_AUTHORITY_KIND_INVALID"
    )
    if authority_kind not in GROUNDING_AUTHORITY_KINDS:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_AUTHORITY_KIND_UNSUPPORTED"
        )
    authority_reference = _stable_text(
        data.get("authority_reference"), code="HD10C_AUTHORITY_REFERENCE_INVALID"
    )
    evidence_refs = _string_list(
        data.get("evidence_refs"), code="HD10C_EVIDENCE_REFS_INVALID", allow_empty=False
    )
    resolutions_raw = data.get("resolutions")
    if not isinstance(resolutions_raw, Mapping) or not resolutions_raw:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_RESOLUTIONS_REQUIRED"
        )
    normalized_resolutions: dict[str, Any] = {}
    for requirement_id, raw in sorted(resolutions_raw.items(), key=lambda item: str(item[0])):
        requirement = _stable_text(requirement_id, code="HD10C_REQUIREMENT_ID_INVALID")
        if requirement in normalized_resolutions:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_DUPLICATE_REQUIREMENT_IN_PACKET"
            )
        normalized_resolutions[requirement] = _normalize_resolution(requirement, raw)

    base = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT,
        "source_hd10b_projection_hash": source_hash,
        "source_capability_candidate_admission_assessment_id": assessment_id,
        "source_capability_candidate_proposal_id": candidate_id,
        "authority_kind": authority_kind,
        "authority_reference": authority_reference,
        "evidence_refs": evidence_refs,
        "resolutions": normalized_resolutions,
    }
    packet_hash = _sha256(base)
    return {
        **base,
        "grounding_evidence_id": _packet_id(packet_hash),
        "grounding_packet_hash": packet_hash,
        "authority_assertion_explicit": True,
        "underlying_world_truth_verified_by_hd10c": False,
        "model_inference_used_by_hd10c": False,
    }


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_SOURCE_SEQUENCE_REQUIRED"
        )
    if len(sources) > MAX_SOURCES:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_SOURCE_LIMIT_EXCEEDED"
        )
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in sources:
        source = validate_human_demonstration_capability_candidate_admission_assessment(raw)
        source_hash = str(source["projection_hash"])
        if source_hash in seen:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_DUPLICATE_HD10B_SOURCE_HASH"
            )
        seen.add(source_hash)
        normalized.append(source)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def _normalize_packets(packets: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(packets, Sequence):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_GROUNDING_PACKET_SEQUENCE_REQUIRED"
        )
    if len(packets) > MAX_PACKETS:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_GROUNDING_PACKET_LIMIT_EXCEEDED"
        )
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in packets:
        packet = validate_human_demonstration_capability_candidate_grounding_packet(raw)
        packet_hash = str(packet["grounding_packet_hash"])
        if packet_hash in seen:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_DUPLICATE_GROUNDING_PACKET"
            )
        seen.add(packet_hash)
        normalized.append(packet)
    normalized.sort(key=lambda item: str(item["grounding_packet_hash"]))
    return normalized


def _candidate_from_source(source: Mapping[str, Any], candidate_id: str) -> dict[str, Any]:
    for hd10a in source["source_hd10a_projections"]:
        for candidate in hd10a["capability_candidate_proposals"]:
            if str(candidate["capability_candidate_proposal_id"]) == candidate_id:
                return deepcopy(candidate)
    raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
        "HD10C_SOURCE_CANDIDATE_NOT_FOUND_IN_HD10B_CHAIN"
    )


def _cross_validate_grounded_fields(
    *,
    candidate: Mapping[str, Any],
    grounded: Mapping[str, Any],
) -> None:
    pre = grounded.get("canonical_precondition_semantic_mapping")
    if pre is not None:
        if str(pre["source_state_predicate_proposal_id"]) != str(
            candidate["candidate_precondition_state_predicate_proposal_id"]
        ):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_PRECONDITION_SOURCE_PREDICATE_MISMATCH"
            )
    effect = grounded.get("canonical_effect_semantic_mapping")
    if effect is not None:
        if str(effect["source_state_predicate_proposal_id"]) != str(
            candidate["candidate_post_effect_state_predicate_proposal_id"]
        ):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_EFFECT_SOURCE_PREDICATE_MISMATCH"
            )

    verification = grounded.get("verification_contract_grounding")
    if effect is not None and verification is not None:
        if str(effect["canonical_fact_key"]) != str(verification["canonical_fact_key"]):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_EFFECT_VERIFICATION_FACT_MISMATCH"
            )

    side_effect = grounded.get("side_effect_policy_grounding")
    applicability = grounded.get("applicability_contract_grounding")
    if side_effect is not None and applicability is not None:
        allowed = applicability["applicability"].get("allowed_side_effect_policies")
        if allowed is not None and side_effect["side_effect_policy"] not in allowed:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_SIDE_EFFECT_OUTSIDE_APPLICABILITY"
            )


def resolve_human_demonstration_capability_candidate_grounding(
    hd10b_projections: Sequence[Mapping[str, Any]],
    grounding_packets: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    sources = _normalize_sources(hd10b_projections)
    packets = _normalize_packets(grounding_packets)

    source_by_hash = {str(source["projection_hash"]): source for source in sources}
    assessment_index: dict[tuple[str, str], dict[str, Any]] = {}
    for source in sources:
        source_hash = str(source["projection_hash"])
        for assessment in source["capability_candidate_admission_assessments"]:
            assessment_index[(source_hash, str(assessment["capability_candidate_admission_assessment_id"]))] = assessment

    packets_by_assessment: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for packet in packets:
        source_hash = str(packet["source_hd10b_projection_hash"])
        assessment_id = str(packet["source_capability_candidate_admission_assessment_id"])
        key = (source_hash, assessment_id)
        assessment = assessment_index.get(key)
        if assessment is None or source_hash not in source_by_hash:
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_GROUNDING_SOURCE_ASSESSMENT_NOT_FOUND"
            )
        if str(packet["source_capability_candidate_proposal_id"]) != str(
            assessment["source_capability_candidate_proposal_id"]
        ):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_GROUNDING_SOURCE_CANDIDATE_MISMATCH"
            )
        packets_by_assessment.setdefault(key, []).append(packet)

    resolutions: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source in sources:
        source_hash = str(source["projection_hash"])
        for upstream in source["capability_candidate_admission_residuals"]:
            upstream_id = str(upstream["capability_candidate_admission_assessment_residual_id"])
            residuals.append(
                {
                    "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_RESIDUAL_SCHEMA,
                    "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT,
                    "capability_candidate_grounding_resolution_residual_id": _residual_id(
                        source_hash, upstream_id
                    ),
                    "residual_kind": "propagated_hd10b_non_assessment_residual",
                    "source_hd10b_projection_hash": source_hash,
                    "source_hd10b_residual_id": upstream_id,
                    "grounding_resolution_formed": False,
                    "capability_candidate_admitted": False,
                    "learned_capability_manifest_materialized": False,
                    "registry_mutated": False,
                }
            )

        for assessment in source["capability_candidate_admission_assessments"]:
            assessment_id = str(assessment["capability_candidate_admission_assessment_id"])
            candidate_id = str(assessment["source_capability_candidate_proposal_id"])
            key = (source_hash, assessment_id)
            matching_packets = sorted(
                packets_by_assessment.get(key, []),
                key=lambda item: str(item["grounding_packet_hash"]),
            )
            candidate = _candidate_from_source(source, candidate_id)

            grounded: dict[str, Any] = {}
            evidence_refs_by_requirement: dict[str, set[str]] = {}
            authority_refs_by_requirement: dict[str, set[str]] = {}
            packet_ids: list[str] = []
            for packet in matching_packets:
                packet_ids.append(str(packet["grounding_evidence_id"]))
                for requirement_id, value in packet["resolutions"].items():
                    if requirement_id in grounded and grounded[requirement_id] != value:
                        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                            f"HD10C_CONFLICTING_GROUNDING_FOR_REQUIREMENT:{requirement_id}"
                        )
                    grounded[requirement_id] = deepcopy(value)
                    evidence_refs_by_requirement.setdefault(requirement_id, set()).update(
                        str(item) for item in packet["evidence_refs"]
                    )
                    authority_refs_by_requirement.setdefault(requirement_id, set()).add(
                        f"{packet['authority_kind']}:{packet['authority_reference']}"
                    )

            _cross_validate_grounded_fields(candidate=candidate, grounded=grounded)

            matrix: list[dict[str, Any]] = []
            satisfied: list[str] = []
            for original in assessment["evidence_requirement_matrix"]:
                entry = deepcopy(original)
                requirement_id = str(entry["requirement_id"])
                if not bool(entry["blocking"]):
                    satisfied.append(requirement_id)
                    matrix.append(entry)
                    continue
                if requirement_id in grounded:
                    if requirement_id not in HD10C_SUPPORTED_REQUIREMENTS:
                        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                            f"HD10C_INTERNAL_UNSUPPORTED_RESOLUTION:{requirement_id}"
                        )
                    entry["status"] = "satisfied_by_hd10c_explicit_authority_grounding"
                    entry["blocking"] = False
                    entry["evidence_refs"] = sorted(evidence_refs_by_requirement[requirement_id])
                    entry["grounding_authority_refs"] = sorted(
                        authority_refs_by_requirement[requirement_id]
                    )
                    entry["resolved_value"] = deepcopy(grounded[requirement_id])
                    satisfied.append(requirement_id)
                matrix.append(entry)

            blocking = sorted(
                str(entry["requirement_id"]) for entry in matrix if bool(entry["blocking"])
            )
            satisfied = sorted(set(satisfied))
            supported_blockers_remaining = sorted(
                requirement for requirement in blocking if requirement in HD10C_SUPPORTED_REQUIREMENTS
            )
            deferred_blockers = sorted(
                requirement for requirement in blocking if requirement not in HD10C_SUPPORTED_REQUIREMENTS
            )
            grounding_scope_complete = not supported_blockers_remaining
            admission_ready = not blocking

            resolutions.append(
                {
                    "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_RESOLUTION_SCHEMA,
                    "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT,
                    "capability_candidate_grounding_resolution_id": _resolution_id(
                        source_hash, assessment_id, packet_ids
                    ),
                    "source_hd10b_projection_hash": source_hash,
                    "source_capability_candidate_admission_assessment_id": assessment_id,
                    "source_capability_candidate_proposal_id": candidate_id,
                    "source_semantic_capability_boundary_hypothesis_id": str(
                        assessment["source_semantic_capability_boundary_hypothesis_id"]
                    ),
                    "semantic_precondition_effect_signature_hash": str(
                        assessment["semantic_precondition_effect_signature_hash"]
                    ),
                    "grounding_evidence_ids": sorted(packet_ids),
                    "grounding_evidence_count": len(packet_ids),
                    "grounded_manifest_facing_facts": deepcopy(grounded),
                    "grounded_requirement_ids": sorted(grounded),
                    "grounded_requirement_count": len(grounded),
                    "updated_evidence_requirement_matrix": matrix,
                    "requirements_satisfied_through_hd10c": satisfied,
                    "blocking_requirement_ids": blocking,
                    "blocking_requirement_count": len(blocking),
                    "hd10c_supported_blocking_requirement_ids": supported_blockers_remaining,
                    "deferred_blocking_requirement_ids": deferred_blockers,
                    "grounding_scope_complete": grounding_scope_complete,
                    "admission_ready": admission_ready,
                    "admission_readiness": (
                        "ready_for_later_explicit_admission"
                        if admission_ready
                        else "blocked_pending_later_authoritative_evidence"
                    ),
                    "candidate_precondition_opaque_human_literal": str(
                        candidate["candidate_precondition_normalized_human_literal"]
                    ),
                    "candidate_post_effect_opaque_human_literal": str(
                        candidate["candidate_post_effect_normalized_human_literal"]
                    ),
                    "opaque_human_state_literals_preserved": True,
                    "automatic_semantic_parsing_performed": False,
                    "behavior_correspondence_variant_count": int(
                        assessment["behavior_correspondence_variant_count"]
                    ),
                    "behavior_variant_selection_performed": False,
                    "counterevidence_present": bool(assessment["counterevidence_present"]),
                    "counterevidence_preserved": True,
                    "counterevidence_review_performed": False,
                    "source_identity_ambiguity_present": bool(
                        assessment["source_identity_ambiguity_present"]
                    ),
                    "source_identity_ambiguity_preserved": True,
                    "source_identity_resolution_performed": False,
                    "stable_capability_identity_assigned": (
                        "stable_capability_identity_assignment" in grounded
                    ),
                    "revision_assigned": False,
                    "semantic_precondition_verified": False,
                    "semantic_effect_verified": False,
                    "causal_binding_verified": False,
                    "capability_boundary_verified": False,
                    "capability_granularity_verified": False,
                    "manual_or_policy_admission_decision_performed": False,
                    "capability_candidate_admitted": False,
                    "learned_capability_manifest_materialized": False,
                    "registry_mutated": False,
                    "blueprint_materialized": False,
                    "runtime_plan_constructed": False,
                    "runner_invoked": False,
                    "capture_owned": False,
                    "input_observed": False,
                    "input_dispatched": False,
                    "model_inference_performed": False,
                }
            )

    if len(resolutions) > MAX_RESOLUTIONS:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_RESOLUTION_LIMIT_EXCEEDED"
        )
    if len(residuals) > MAX_RESIDUALS:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_RESIDUAL_LIMIT_EXCEEDED"
        )

    resolutions.sort(key=lambda item: str(item["capability_candidate_grounding_resolution_id"]))
    residuals.sort(
        key=lambda item: str(item["capability_candidate_grounding_resolution_residual_id"])
    )

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT,
        "source_hd10b_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_PROJECTION_SCHEMA,
        "source_hd10b_projections": [deepcopy(item) for item in sources],
        "source_hd10b_projection_count": len(sources),
        "authoritative_grounding_evidence_packets": [deepcopy(item) for item in packets],
        "authoritative_grounding_evidence_packet_count": len(packets),
        "capability_candidate_grounding_resolutions": resolutions,
        "capability_candidate_grounding_resolution_count": len(resolutions),
        "grounding_scope_complete_count": sum(
            1 for item in resolutions if bool(item["grounding_scope_complete"])
        ),
        "admission_ready_count": sum(1 for item in resolutions if bool(item["admission_ready"])),
        "capability_candidate_grounding_residuals": residuals,
        "capability_candidate_grounding_residual_count": len(residuals),
        "explicit_grounding_evidence_consumed": bool(packets),
        "automatic_semantic_parsing_performed": False,
        "behavior_variant_selection_performed": False,
        "counterevidence_review_performed": False,
        "source_identity_resolution_performed": False,
        "revision_assignment_performed": False,
        "executable_blueprint_integrity_verified": False,
        "semantic_precondition_verified": False,
        "semantic_effect_verified": False,
        "causal_binding_verified": False,
        "capability_boundary_verified": False,
        "capability_granularity_verified": False,
        "admission_performed": False,
        "learned_capability_manifest_materialized": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "proposal_grounding_only": True,
    }
    return {**payload_without_hash, "projection_hash": _sha256(payload_without_hash)}


def validate_human_demonstration_capability_candidate_grounding_resolution(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_PROJECTION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_PROJECTION_CONTRACT_UNSUPPORTED"
        )
    sources = data.get("source_hd10b_projections")
    packets = data.get("authoritative_grounding_evidence_packets")
    if not isinstance(sources, list):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_SOURCE_HD10B_LIST_REQUIRED"
        )
    if not isinstance(packets, list):
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_GROUNDING_PACKET_LIST_REQUIRED"
        )
    # Stored packets are normalized outputs and include derived identity fields. Strip
    # those fields before feeding the canonical input validator.
    packet_inputs: list[dict[str, Any]] = []
    for packet in packets:
        if not isinstance(packet, Mapping):
            raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
                "HD10C_GROUNDING_PACKET_OBJECT_REQUIRED"
            )
        raw = dict(packet)
        for derived in (
            "grounding_evidence_id",
            "grounding_packet_hash",
            "authority_assertion_explicit",
            "underlying_world_truth_verified_by_hd10c",
            "model_inference_used_by_hd10c",
        ):
            raw.pop(derived, None)
        packet_inputs.append(raw)
    expected = resolve_human_demonstration_capability_candidate_grounding(sources, packet_inputs)
    if data != expected:
        raise HumanDemonstrationCapabilityCandidateGroundingResolutionError(
            "HD10C_PROJECTION_RECOMPUTE_MISMATCH"
        )
    return expected


__all__ = [
    "GROUNDING_AUTHORITY_KINDS",
    "HD10C_SUPPORTED_REQUIREMENTS",
    "HD10C_DEFERRED_REQUIREMENTS",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_RESOLUTION_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT",
    "HumanDemonstrationCapabilityCandidateGroundingResolutionError",
    "validate_human_demonstration_capability_candidate_grounding_packet",
    "resolve_human_demonstration_capability_candidate_grounding",
    "validate_human_demonstration_capability_candidate_grounding_resolution",
]
