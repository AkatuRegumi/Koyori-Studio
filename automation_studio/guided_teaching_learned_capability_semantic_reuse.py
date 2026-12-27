from __future__ import annotations

from automation_studio.action_effect_verification import causal_verdict_matches

"""Canonical semantic reuse projection for reviewed Guided Teaching capabilities.

IC4 closes the gap between GT5's source-authoring metadata and the existing
source-neutral Learned Capability semantic contract used by SC1/SC2/SC3/SA1.
The translator consumes only already-verified typed GT5 postcondition facts and
normal Saved Blueprint authoring metadata.  It owns no Registry, SemanticIndex,
Runner, RuntimePlan, capture, input, or promotion authority.
"""

from copy import deepcopy
from typing import Any, Mapping

from automation_studio.guided_teaching_action_contract import guided_teaching_action_spec
from automation_studio.guided_teaching_product_postcondition_verification import (
    GuidedTeachingProductPostconditionVerificationError,
    guided_teaching_postcondition_contract_ref,
    normalize_guided_teaching_postcondition_contract,
)


GUIDED_TEACHING_CANONICAL_SEMANTIC_REUSE_SCHEMA = (
    "guided_teaching_canonical_learned_capability_semantic_reuse_v0_1"
)
GUIDED_TEACHING_CANONICAL_SEMANTIC_REUSE_CONTRACT = (
    "verified_typed_gt5_scene_state_postcondition_to_existing_source_neutral_sc1_semantic_contract_"
    "environment_and_side_effect_context_only_action_realization_claim_not_promoted_as_effect_"
    "no_runtime_registry_index_input_capture_or_automatic_promotion_v0_1"
)
CANONICAL_COMPOSITION_FAMILY = "verified_atomic_side_effect"


class GuidedTeachingCanonicalSemanticReuseError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "GTL6_CANONICAL_SEMANTIC_REUSE_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _text(value: Any, *, code: str) -> str:
    result = str(value or "").strip()
    if not result or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingCanonicalSemanticReuseError(code)
    return result


def _mapping(value: Any, *, code: str, allow_empty: bool = False) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingCanonicalSemanticReuseError(code)
    result = deepcopy(dict(value))
    if not allow_empty and not result:
        raise GuidedTeachingCanonicalSemanticReuseError(code)
    return result


def _semantic_tags(value: Any, *, action_kind: str, runtime_op: str) -> list[str]:
    source = list(value or []) if isinstance(value, (list, tuple)) else []
    result: list[str] = []
    for item in source:
        text = str(item or "").strip()
        if not text or "guided_teaching" in text.lower():
            continue
        if text not in result:
            result.append(text)
    for text in ("verified_postcondition", "grounded_target_action", action_kind, runtime_op):
        if text and text not in result:
            result.append(text)
    return result


def canonicalize_guided_teaching_learned_capability_semantics(
    capability_semantics: Mapping[str, Any],
    postcondition: Mapping[str, Any],
    *,
    source_run_id: str,
) -> dict[str, Any]:
    """Return one SC1-compatible manifest-facing semantic contract.

    The action-realization ``effect_signature`` from GT5 is intentionally *not*
    promoted as world-state truth.  The provided effect comes exclusively from
    the typed, fresh, observed postcondition fact sealed by IC3.
    """

    semantics = _mapping(
        capability_semantics,
        code="GTL6_CANONICAL_SOURCE_SEMANTICS_REQUIRED",
    )
    post = _mapping(postcondition, code="GTL6_TYPED_POSTCONDITION_REQUIRED")
    run_id = _text(source_run_id, code="GTL6_CANONICAL_SOURCE_RUN_ID_REQUIRED")

    if post.get("requested") is not True or post.get("observed") is not True:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_OBSERVED_REQUIRED"
        )
    if post.get("typed_contract") is not True:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_CONTRACT_REQUIRED"
        )

    raw_contract = _mapping(
        post.get("verification_contract"),
        code="GTL6_TYPED_POSTCONDITION_VERIFICATION_CONTRACT_REQUIRED",
    )
    try:
        verification = normalize_guided_teaching_postcondition_contract(raw_contract)
    except GuidedTeachingProductPostconditionVerificationError as exc:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_VERIFICATION_CONTRACT_INVALID",
            exc.code,
        ) from exc
    contract_ref = guided_teaching_postcondition_contract_ref(verification)
    if str(post.get("verification_contract_ref", "") or "").strip() != contract_ref:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_CONTRACT_REF_MISMATCH"
        )
    if str(post.get("expected_postcondition_ref", "") or "").strip() != contract_ref:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_EXPECTED_REF_MISMATCH"
        )

    verification_result = _mapping(
        post.get("verification_result"),
        code="GTL6_TYPED_POSTCONDITION_VERIFICATION_RESULT_REQUIRED",
    )
    if verification_result.get("observed") is not True:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_VERIFICATION_RESULT_NOT_OBSERVED"
        )
    if verification_result.get("fresh_observation") is not True:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_FRESH_OBSERVATION_REQUIRED"
        )
    if str(verification_result.get("source_run_id", "") or "").strip() != run_id:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_SOURCE_RUN_MISMATCH"
        )
    proof = verification_result.get("causal_verification", {})
    if (not causal_verdict_matches(proof, run_id=run_id, action_id=run_id, effect_contract=verification)
            or proof.get("outcome") != "CONFIRMED"):
        raise GuidedTeachingCanonicalSemanticReuseError("GTL6_CAUSALLY_ADMISSIBLE_EFFECT_REQUIRED")
    observed_contract = verification_result.get("verification_contract")
    if not isinstance(observed_contract, Mapping) or dict(observed_contract) != verification:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_OBSERVED_CONTRACT_MISMATCH"
        )
    if str(verification_result.get("verification_contract_ref", "") or "").strip() != contract_ref:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_TYPED_POSTCONDITION_OBSERVED_CONTRACT_REF_MISMATCH"
        )

    intent_signature = _mapping(
        semantics.get("intent_signature"),
        code="GTL6_CANONICAL_INTENT_SIGNATURE_REQUIRED",
    )
    action_kind = _text(
        intent_signature.get("action_kind"),
        code="GTL6_CANONICAL_ACTION_KIND_REQUIRED",
    )
    action_spec = guided_teaching_action_spec(action_kind)
    if action_spec is None:
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_CANONICAL_ACTION_KIND_UNSUPPORTED",
            action_kind,
        )
    environment_contract_id = _text(
        intent_signature.get("environment_contract_id"),
        code="GTL6_CANONICAL_ENVIRONMENT_CONTRACT_REQUIRED",
    )
    action_params = _mapping(
        intent_signature.get("action_params"),
        code="GTL6_CANONICAL_ACTION_PARAMS_REQUIRED",
        allow_empty=True,
    )
    side_effect_policy = _text(
        semantics.get("side_effect_policy"),
        code="GTL6_CANONICAL_SIDE_EFFECT_POLICY_REQUIRED",
    )
    if side_effect_policy != "SEND_INPUT":
        raise GuidedTeachingCanonicalSemanticReuseError(
            "GTL6_CANONICAL_SIDE_EFFECT_POLICY_UNSUPPORTED",
            side_effect_policy,
        )

    role_tags = [
        str(item or "").strip()
        for item in list(semantics.get("role_tags", []) or [])
        if str(item or "").strip()
    ]
    if "interactive_action" not in role_tags:
        role_tags.append("interactive_action")

    # The existing SC1/SC2/SC3/SA1 vocabulary is intentionally reused verbatim.
    # No Guided-Teaching-specific predicate kind, verification kind, or
    # applicability field is admitted into the Learned Capability manifest.
    return {
        "schema": GUIDED_TEACHING_CANONICAL_SEMANTIC_REUSE_SCHEMA,
        "contract": GUIDED_TEACHING_CANONICAL_SEMANTIC_REUSE_CONTRACT,
        "intent_family": action_spec.runtime_op,
        "intent_signature": {
            "goal_intent": action_spec.runtime_op,
            "environment_contract_id": environment_contract_id,
            "action_kind": action_kind,
            "runtime_op": action_spec.runtime_op,
            "action_params": deepcopy(action_params),
        },
        "preconditions": [
            {
                "kind": "environment_contract",
                "contract_id": environment_contract_id,
            },
            {
                "kind": "side_effect_policy",
                "one_of": [side_effect_policy],
            },
        ],
        "effect_signature": {
            "kind": "verified_scene_state_transition",
            "scene_path": verification["scene_path"],
            "operator": verification["operator"],
            "expected": deepcopy(verification.get("expected")),
        },
        "verification": deepcopy(verification),
        "applicability": {
            "environment_contract_id": environment_contract_id,
            "composition_family": CANONICAL_COMPOSITION_FAMILY,
            "allowed_goal_intents": [action_spec.runtime_op],
            "allowed_side_effect_policies": [side_effect_policy],
            "action_affordance": {
                "required_tags": ["grounded_target_action", action_spec.runtime_op],
                "action_kind": action_kind,
                "runtime_op": action_spec.runtime_op,
                "fresh_grounded_target_was_required_at_teaching_time": True,
            },
        },
        "side_effect_policy": side_effect_policy,
        "semantic_tags": _semantic_tags(
            semantics.get("semantic_tags", []),
            action_kind=action_kind,
            runtime_op=action_spec.runtime_op,
        ),
        "role_tags": role_tags,
        "semantic_effect_source": "typed_fresh_gt5_postcondition_fact",
        "action_realization_effect_claim_promoted": False,
        "source_neutral_manifest_contract": True,
        "runtime_authority": False,
        "registry_authority": False,
        "semantic_index_authority": False,
        "input_authority": False,
        "capture_authority": False,
        "automatic_promotion_authority": False,
    }


__all__ = [
    "GUIDED_TEACHING_CANONICAL_SEMANTIC_REUSE_SCHEMA",
    "GUIDED_TEACHING_CANONICAL_SEMANTIC_REUSE_CONTRACT",
    "CANONICAL_COMPOSITION_FAMILY",
    "GuidedTeachingCanonicalSemanticReuseError",
    "canonicalize_guided_teaching_learned_capability_semantics",
]
