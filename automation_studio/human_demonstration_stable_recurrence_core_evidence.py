from __future__ import annotations

"""HD9A proposal-only stable cross-Episode recurrence-core evidence.

HD8A-HD8C deliberately preserve a broad compatibility graph and its ambiguity.
REAL HD8 evidence can therefore contain many compatible recurrence sets that are
useful as comparison evidence but are too ambiguous to hand directly to semantic
or Capability induction.

HD9A extracts only a compact *exact-signature recurrent core* from already-valid
HD8C evidence.  A core exists only when the same bounded HD7 transition-support
signature recurs in at least three genuinely distinct Episodes and the exact
cross-Episode pair evidence required by that signature is present.  If more than
one hypothesis in the same Episode has the same signature, all alternatives stay
explicit; HD9A never picks one as the "real" member.

This is a grounding-review preparation surface only.  Matching support signatures
remain evidence, not semantic identity.  HD9A does not infer a semantic name,
effect, precondition, causal source, Capability boundary/granularity, or
CapabilityCandidate; it does not mutate the Learned Capability Registry,
materialize Blueprint/RuntimePlan content, invoke the Runner, own Capture, observe
input, or dispatch input.
"""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping

from automation_studio.human_demonstration_cross_episode_alignment_evidence import (
    PAIR_CLASS_EXACT,
)
from automation_studio.human_demonstration_cross_episode_recurrence_consolidation_evidence import (
    HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
    HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_SCHEMA,
    validate_human_demonstration_cross_episode_recurrence_consolidation_evidence,
)


HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA = (
    "human_demonstration_stable_recurrence_core_evidence_projection_v0_1"
)
HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_CANDIDATE_SCHEMA = (
    "human_demonstration_stable_recurrence_core_candidate_v0_1"
)
HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_AMBIGUITY_SCHEMA = (
    "human_demonstration_stable_recurrence_core_within_episode_ambiguity_v0_1"
)
HUMAN_DEMONSTRATION_MIXED_SIGNATURE_RECURRENCE_RESIDUAL_SCHEMA = (
    "human_demonstration_mixed_signature_recurrence_residual_v0_1"
)
HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT = (
    "deterministic_readonly_hd9a_exact_transition_support_signature_recurrence_core_projection_over_"
    "accepted_hd8c_maximal_recurrence_evidence_min_three_independent_episodes_per_episode_member_"
    "alternatives_preserved_compatible_only_or_mixed_signature_recurrence_not_promoted_supervised_"
    "semantic_grounding_review_preparation_only_no_semantic_identity_label_effect_precondition_causal_"
    "attribution_capability_boundary_granularity_candidate_registry_blueprint_runtime_capture_or_input_"
    "authority_v0_1"
)

MIN_CORE_EPISODE_COUNT = 3
MAX_STABLE_RECURRENCE_CORES = 4096
MAX_MIXED_SIGNATURE_RESIDUAL_DETAILS = 512


class HumanDemonstrationStableRecurrenceCoreEvidenceError(RuntimeError):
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


def _member_key(member: Mapping[str, Any]) -> str:
    return f"{member['source_episode_id']}::{member['semantic_transition_hypothesis_id']}"


def _member_ref(member: Mapping[str, Any]) -> dict[str, str]:
    return {
        "source_episode_id": str(member["source_episode_id"]),
        "semantic_transition_hypothesis_id": str(member["semantic_transition_hypothesis_id"]),
    }


def _pair_keys(pair: Mapping[str, Any]) -> tuple[str, str]:
    return tuple(sorted((_member_key(pair["left_member"]), _member_key(pair["right_member"]))))


def _core_id(signature_hash: str, episode_options: list[dict[str, Any]], pair_ids: list[str]) -> str:
    return (
        "hd9a.core."
        + _sha256({
            "signature_hash": signature_hash,
            "episode_options": episode_options,
            "exact_pair_ids": pair_ids,
            "contract": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
        })[7:31]
    )


def _ambiguity_id(core_id: str, episode_id: str, option_ids: list[str]) -> str:
    return (
        "hd9a.ambiguity."
        + _sha256({
            "core_id": core_id,
            "episode_id": episode_id,
            "option_ids": option_ids,
            "contract": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
        })[7:31]
    )


def _mixed_residual_id(set_id: str, signature_hashes: list[str]) -> str:
    return (
        "hd9a.mixed."
        + _sha256({
            "set_id": set_id,
            "signature_hashes": signature_hashes,
            "contract": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
        })[7:31]
    )


def _derive(source: Mapping[str, Any]) -> dict[str, Any]:
    hypotheses = [deepcopy(dict(item)) for item in source["source_hypotheses"]]
    hypotheses.sort(key=_member_key)
    hypothesis_by_key = {_member_key(item): item for item in hypotheses}

    pairs = [deepcopy(dict(item)) for item in source["source_pairwise_alignment_evidence"]]
    pairs.sort(key=lambda item: str(item["pair_evidence_id"]))
    pair_by_keys = {_pair_keys(item): item for item in pairs}

    recurrence_sets = [
        deepcopy(dict(item)) for item in source["consolidated_recurrence_set_candidates"]
    ]
    recurrence_sets.sort(key=lambda item: str(item["consolidated_recurrence_set_candidate_id"]))
    recurrence_set_by_id = {
        str(item["consolidated_recurrence_set_candidate_id"]): item for item in recurrence_sets
    }

    eligible_keys: set[str] = set()
    member_to_recurrence_sets: dict[str, set[str]] = defaultdict(set)
    for recurrence_set in recurrence_sets:
        set_id = str(recurrence_set["consolidated_recurrence_set_candidate_id"])
        for member in recurrence_set["member_hypotheses"]:
            key = _member_key(member)
            if key not in hypothesis_by_key:
                raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                    "HD9A_SOURCE_RECURRENCE_MEMBER_UNKNOWN"
                )
            eligible_keys.add(key)
            member_to_recurrence_sets[key].add(set_id)

    by_signature_episode: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    signature_payloads: dict[str, dict[str, Any]] = {}
    for key in sorted(eligible_keys):
        hypothesis = hypothesis_by_key[key]
        signature_hash = str(hypothesis.get("transition_support_signature_hash", ""))
        signature = hypothesis.get("transition_support_signature")
        if not signature_hash or not isinstance(signature, Mapping):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                "HD9A_SOURCE_SIGNATURE_REQUIRED"
            )
        if _sha256(signature) != signature_hash:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                "HD9A_SOURCE_SIGNATURE_HASH_MISMATCH"
            )
        signature_payloads.setdefault(signature_hash, deepcopy(dict(signature)))
        if signature_payloads[signature_hash] != dict(signature):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                "HD9A_EQUAL_SIGNATURE_HASH_PAYLOAD_MISMATCH"
            )
        by_signature_episode[signature_hash][str(hypothesis["source_episode_id"])].append(hypothesis)

    core_candidates: list[dict[str, Any]] = []
    within_episode_ambiguities: list[dict[str, Any]] = []
    insufficient_signature_groups: list[dict[str, Any]] = []

    for signature_hash in sorted(by_signature_episode):
        by_episode = by_signature_episode[signature_hash]
        episode_ids = sorted(by_episode)
        for episode_id in episode_ids:
            by_episode[episode_id].sort(key=lambda item: str(item["semantic_transition_hypothesis_id"]))

        if len(episode_ids) < MIN_CORE_EPISODE_COUNT:
            insufficient_signature_groups.append({
                "transition_support_signature_hash": signature_hash,
                "distinct_episode_count": len(episode_ids),
                "minimum_required_episode_count": MIN_CORE_EPISODE_COUNT,
                "core_candidate_formed": False,
                "reason": "insufficient_independent_episode_recurrence",
                "semantic_identity_claimed": False,
            })
            continue

        episode_options: list[dict[str, Any]] = []
        candidate_member_keys: list[str] = []
        for episode_id in episode_ids:
            options = by_episode[episode_id]
            refs = [_member_ref(item) for item in options]
            episode_options.append({
                "source_episode_id": episode_id,
                "member_hypothesis_options": refs,
                "member_hypothesis_option_count": len(refs),
                "member_identity_resolved": len(refs) == 1,
            })
            candidate_member_keys.extend(_member_key(item) for item in options)

        exact_pair_ids: list[str] = []
        for left_index, left_episode in enumerate(episode_ids):
            for right_episode in episode_ids[left_index + 1 :]:
                for left in by_episode[left_episode]:
                    for right in by_episode[right_episode]:
                        key_pair = tuple(sorted((_member_key(left), _member_key(right))))
                        pair = pair_by_keys.get(key_pair)
                        if pair is None or str(pair.get("pair_class", "")) != PAIR_CLASS_EXACT:
                            raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                                "HD9A_EXACT_SIGNATURE_GROUP_MISSING_EXACT_PAIR_EVIDENCE"
                            )
                        exact_pair_ids.append(str(pair["pair_evidence_id"]))
        exact_pair_ids = sorted(set(exact_pair_ids))

        source_set_ids = sorted({
            set_id
            for member_key in candidate_member_keys
            for set_id in member_to_recurrence_sets.get(member_key, set())
            if set_id in recurrence_set_by_id
        })
        if not source_set_ids:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                "HD9A_CORE_WITHOUT_ACCEPTED_HD8C_RECURRENCE_SOURCE"
            )

        signature_payload = signature_payloads[signature_hash]
        support_kinds = sorted({str(item.get("support_kind", "")) for episode in by_episode.values() for item in episode})
        if len(support_kinds) != 1:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                "HD9A_SIGNATURE_SUPPORT_KIND_CONSENSUS_REQUIRED"
            )

        core_id = _core_id(signature_hash, episode_options, exact_pair_ids)
        candidate = {
            "schema": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_CANDIDATE_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
            "stable_recurrence_core_candidate_id": core_id,
            "transition_support_signature": deepcopy(signature_payload),
            "transition_support_signature_hash": signature_hash,
            "support_kind": support_kinds[0],
            "episode_member_options": episode_options,
            "distinct_episode_count": len(episode_ids),
            "total_member_hypothesis_option_count": sum(
                int(item["member_hypothesis_option_count"]) for item in episode_options
            ),
            "minimum_required_episode_count": MIN_CORE_EPISODE_COUNT,
            "exact_cross_episode_pair_evidence_ids": exact_pair_ids,
            "exact_cross_episode_pair_evidence_count": len(exact_pair_ids),
            "all_cross_episode_pair_evidence_exact": True,
            "compatible_only_pair_evidence_used": False,
            "source_hd8c_recurrence_set_candidate_ids": source_set_ids,
            "source_hd8c_recurrence_set_candidate_count": len(source_set_ids),
            "source_causal_ambiguity_present": any(
                bool(item.get("source_causal_ambiguity_present", False))
                for episode in by_episode.values()
                for item in episode
            ),
            "within_episode_member_identity_ambiguous": any(
                int(item["member_hypothesis_option_count"]) > 1 for item in episode_options
            ),
            "exact_signature_recurrence_core_evidence": True,
            "semantic_grounding_review_candidate": True,
            "semantic_grounding_performed": False,
            "semantic_pattern_truth_claimed": False,
            "semantic_identity_claimed": False,
            "semantic_label_inferred": False,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "semantic_precondition_inferred": False,
            "cleanup_semantics_inferred": False,
            "capability_boundary_inferred": False,
            "capability_granularity_inferred": False,
            "capability_candidate_formed": False,
            "capability_induction_performed": False,
            "promotion_eligible": False,
        }
        core_candidates.append(candidate)

        for episode_option in episode_options:
            if int(episode_option["member_hypothesis_option_count"]) <= 1:
                continue
            option_ids = sorted(
                str(item["semantic_transition_hypothesis_id"])
                for item in episode_option["member_hypothesis_options"]
            )
            within_episode_ambiguities.append({
                "schema": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_AMBIGUITY_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
                "stable_recurrence_core_candidate_id": core_id,
                "source_episode_id": str(episode_option["source_episode_id"]),
                "candidate_member_hypothesis_ids": option_ids,
                "candidate_member_hypothesis_count": len(option_ids),
                "ambiguity_id": _ambiguity_id(
                    core_id,
                    str(episode_option["source_episode_id"]),
                    option_ids,
                ),
                "member_identity_resolved": False,
                "semantic_identity_claimed": False,
            })

    core_candidates.sort(key=lambda item: str(item["stable_recurrence_core_candidate_id"]))
    within_episode_ambiguities.sort(key=lambda item: str(item["ambiguity_id"]))
    insufficient_signature_groups.sort(key=lambda item: str(item["transition_support_signature_hash"]))
    if len(core_candidates) > MAX_STABLE_RECURRENCE_CORES:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
            "HD9A_STABLE_RECURRENCE_CORE_LIMIT_EXCEEDED"
        )

    mixed_signature_residuals: list[dict[str, Any]] = []
    mixed_total = 0
    mixed_digest = sha256()
    for recurrence_set in recurrence_sets:
        set_id = str(recurrence_set["consolidated_recurrence_set_candidate_id"])
        signature_hashes = sorted({
            str(hypothesis_by_key[_member_key(member)]["transition_support_signature_hash"])
            for member in recurrence_set["member_hypotheses"]
        })
        if len(signature_hashes) <= 1:
            continue
        residual = {
            "schema": HUMAN_DEMONSTRATION_MIXED_SIGNATURE_RECURRENCE_RESIDUAL_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
            "mixed_signature_recurrence_residual_id": _mixed_residual_id(set_id, signature_hashes),
            "source_hd8c_recurrence_set_candidate_id": set_id,
            "distinct_transition_support_signature_hashes": signature_hashes,
            "distinct_transition_support_signature_count": len(signature_hashes),
            "stable_exact_signature_core_formed_from_whole_set": False,
            "compatibility_evidence_preserved": True,
            "semantic_identity_claimed": False,
        }
        mixed_total += 1
        mixed_digest.update(_canonical_json(residual))
        mixed_digest.update(b"\n")
        if len(mixed_signature_residuals) < MAX_MIXED_SIGNATURE_RESIDUAL_DETAILS:
            mixed_signature_residuals.append(residual)
    mixed_signature_residuals.sort(
        key=lambda item: str(item["mixed_signature_recurrence_residual_id"])
    )

    source_refs = {
        "source_hd8c_projection_hash": str(source["projection_hash"]),
        "source_hd8c_schema": str(source["schema"]),
        "source_hd8c_contract": str(source["contract"]),
        "source_episode_refs": deepcopy(list(source["source_episode_refs"])),
        "source_hypotheses": hypotheses,
        "source_pairwise_alignment_evidence": pairs,
        "source_consolidated_recurrence_set_candidates": recurrence_sets,
    }

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
        **source_refs,
        "stable_recurrence_core_candidates": core_candidates,
        "stable_recurrence_core_candidate_count": len(core_candidates),
        "stable_recurrence_core_distinct_signature_count": len(core_candidates),
        "stable_recurrence_core_within_episode_ambiguities": within_episode_ambiguities,
        "stable_recurrence_core_within_episode_ambiguity_count": len(within_episode_ambiguities),
        "insufficient_exact_signature_recurrence_groups": insufficient_signature_groups,
        "insufficient_exact_signature_recurrence_group_count": len(insufficient_signature_groups),
        "mixed_signature_recurrence_residuals": mixed_signature_residuals,
        "mixed_signature_recurrence_residual_count": mixed_total,
        "mixed_signature_recurrence_residual_retained_count": len(mixed_signature_residuals),
        "mixed_signature_recurrence_residual_retention_limit": MAX_MIXED_SIGNATURE_RESIDUAL_DETAILS,
        "mixed_signature_recurrence_residuals_truncated": mixed_total > len(mixed_signature_residuals),
        "mixed_signature_recurrence_residual_stream_digest": "sha256:" + mixed_digest.hexdigest(),
        "mixed_signature_counterevidence_reconstructable_from_source": True,
        "exact_signature_recurrence_core_projection_performed": True,
        "semantic_grounding_review_queue_prepared": bool(core_candidates),
        "support_signature_is_semantic_identity": False,
        "compatible_recurrence_promoted_to_core": False,
        "within_episode_member_choice_performed": False,
        "proposal_only": True,
        "semantic_grounding_performed": False,
        "semantic_pattern_truth_inferred": False,
        "semantic_identity_inferred": False,
        "semantic_label_inferred": False,
        "causal_attribution_claimed": False,
        "semantic_effect_inferred": False,
        "semantic_precondition_inferred": False,
        "cleanup_semantics_inferred": False,
        "capability_boundary_inferred": False,
        "capability_granularity_inferred": False,
        "capability_candidate_formed": False,
        "capability_induction_performed": False,
        "promotion_performed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "second_capture_producer": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    return {**payload_without_hash, "projection_hash": _sha256(payload_without_hash)}


def project_human_demonstration_stable_recurrence_core_evidence(
    source_hd8c_projection: Mapping[str, Any],
) -> dict[str, Any]:
    source = validate_human_demonstration_cross_episode_recurrence_consolidation_evidence(
        source_hd8c_projection
    )
    return _derive(source)


def validate_human_demonstration_stable_recurrence_core_evidence(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CONTRACT_UNSUPPORTED")
    if data.get("source_hd8c_schema") != HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_SCHEMA:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_SOURCE_HD8C_SCHEMA_INVALID")
    if data.get("source_hd8c_contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_SOURCE_HD8C_CONTRACT_INVALID")
    if data.get("exact_signature_recurrence_core_projection_performed") is not True:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_PROJECTION_NOT_PERFORMED")
    if data.get("support_signature_is_semantic_identity") is not False:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_SIGNATURE_IDENTITY_FENCE_VIOLATION")
    if data.get("compatible_recurrence_promoted_to_core") is not False:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_COMPATIBILITY_PROMOTION_FENCE_VIOLATION")
    if data.get("within_episode_member_choice_performed") is not False:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_WITHIN_EPISODE_CHOICE_FENCE_VIOLATION")
    if data.get("proposal_only") is not True:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_PROPOSAL_SCOPE_FENCE_INVALID")

    forbidden_true = (
        "semantic_grounding_performed",
        "semantic_pattern_truth_inferred",
        "semantic_identity_inferred",
        "semantic_label_inferred",
        "causal_attribution_claimed",
        "semantic_effect_inferred",
        "semantic_precondition_inferred",
        "cleanup_semantics_inferred",
        "capability_boundary_inferred",
        "capability_granularity_inferred",
        "capability_candidate_formed",
        "capability_induction_performed",
        "promotion_performed",
        "registry_mutated",
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_owned",
        "second_capture_producer",
        "input_observed",
        "input_dispatched",
    )
    for field in forbidden_true:
        if data.get(field) is not False:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                f"HD9A_AUTHORITY_FENCE_VIOLATION:{field}"
            )

    hypotheses = data.get("source_hypotheses")
    pairs = data.get("source_pairwise_alignment_evidence")
    recurrence_sets = data.get("source_consolidated_recurrence_set_candidates")
    cores = data.get("stable_recurrence_core_candidates")
    ambiguities = data.get("stable_recurrence_core_within_episode_ambiguities")
    residuals = data.get("mixed_signature_recurrence_residuals")
    if not all(isinstance(value, list) for value in (hypotheses, pairs, recurrence_sets, cores, ambiguities, residuals)):
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_REQUIRED_LISTS_MISSING")

    hypothesis_by_key = {_member_key(item): item for item in hypotheses if isinstance(item, Mapping)}
    pair_by_id = {
        str(item.get("pair_evidence_id", "")): item for item in pairs if isinstance(item, Mapping)
    }
    set_ids = {
        str(item.get("consolidated_recurrence_set_candidate_id", ""))
        for item in recurrence_sets
        if isinstance(item, Mapping)
    }

    seen_core_ids: set[str] = set()
    for core in cores:
        if not isinstance(core, Mapping):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_OBJECT_REQUIRED")
        if core.get("schema") != HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_CANDIDATE_SCHEMA:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_SCHEMA_UNSUPPORTED")
        if core.get("contract") != HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_CONTRACT_UNSUPPORTED")
        signature = core.get("transition_support_signature")
        signature_hash = str(core.get("transition_support_signature_hash", ""))
        if not isinstance(signature, Mapping) or _sha256(signature) != signature_hash:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_SIGNATURE_INVALID")
        options = core.get("episode_member_options")
        if not isinstance(options, list) or len(options) < MIN_CORE_EPISODE_COUNT:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_EPISODE_OPTIONS_INVALID")
        episode_ids = [str(item.get("source_episode_id", "")) for item in options if isinstance(item, Mapping)]
        if len(episode_ids) != len(options) or len(set(episode_ids)) != len(episode_ids):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_EPISODE_IDENTITY_INVALID")
        if int(core.get("distinct_episode_count", 0)) != len(options):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_EPISODE_COUNT_MISMATCH")

        option_count_total = 0
        for episode_option in options:
            if not isinstance(episode_option, Mapping):
                raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_EPISODE_OPTION_OBJECT_REQUIRED")
            refs = episode_option.get("member_hypothesis_options")
            if not isinstance(refs, list) or not refs:
                raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_MEMBER_OPTIONS_REQUIRED")
            option_count_total += len(refs)
            if int(episode_option.get("member_hypothesis_option_count", 0)) != len(refs):
                raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_MEMBER_OPTION_COUNT_MISMATCH")
            if bool(episode_option.get("member_identity_resolved")) != (len(refs) == 1):
                raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_MEMBER_RESOLUTION_FLAG_INVALID")
            for ref in refs:
                if not isinstance(ref, Mapping):
                    raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_MEMBER_REF_OBJECT_REQUIRED")
                key = _member_key(ref)
                source_hypothesis = hypothesis_by_key.get(key)
                if source_hypothesis is None:
                    raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_MEMBER_UNKNOWN")
                if str(source_hypothesis.get("transition_support_signature_hash", "")) != signature_hash:
                    raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_MEMBER_SIGNATURE_MISMATCH")
                if str(ref.get("source_episode_id", "")) != str(episode_option.get("source_episode_id", "")):
                    raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_MEMBER_EPISODE_MISMATCH")
        if int(core.get("total_member_hypothesis_option_count", 0)) != option_count_total:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_TOTAL_OPTION_COUNT_MISMATCH")

        pair_ids = core.get("exact_cross_episode_pair_evidence_ids")
        if not isinstance(pair_ids, list):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_PAIR_IDS_REQUIRED")
        if int(core.get("exact_cross_episode_pair_evidence_count", -1)) != len(pair_ids):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_PAIR_COUNT_MISMATCH")
        for pair_id in pair_ids:
            pair = pair_by_id.get(str(pair_id))
            if pair is None or str(pair.get("pair_class", "")) != PAIR_CLASS_EXACT:
                raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_NON_EXACT_PAIR_REFERENCE")

        source_set_ids = core.get("source_hd8c_recurrence_set_candidate_ids")
        if not isinstance(source_set_ids, list) or not source_set_ids:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_SOURCE_SET_REQUIRED")
        if any(str(value) not in set_ids for value in source_set_ids):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_SOURCE_SET_UNKNOWN")
        if int(core.get("source_hd8c_recurrence_set_candidate_count", 0)) != len(source_set_ids):
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_SOURCE_SET_COUNT_MISMATCH")

        if core.get("all_cross_episode_pair_evidence_exact") is not True:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_EXACT_PAIR_FENCE_INVALID")
        if core.get("compatible_only_pair_evidence_used") is not False:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_COMPATIBILITY_FENCE_INVALID")
        if core.get("semantic_grounding_review_candidate") is not True:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_REVIEW_CANDIDATE_REQUIRED")
        for field in (
            "semantic_grounding_performed",
            "semantic_pattern_truth_claimed",
            "semantic_identity_claimed",
            "semantic_label_inferred",
            "causal_attribution_claimed",
            "semantic_effect_inferred",
            "semantic_precondition_inferred",
            "cleanup_semantics_inferred",
            "capability_boundary_inferred",
            "capability_granularity_inferred",
            "capability_candidate_formed",
            "capability_induction_performed",
            "promotion_eligible",
        ):
            if core.get(field) is not False:
                raise HumanDemonstrationStableRecurrenceCoreEvidenceError(
                    f"HD9A_CORE_AUTHORITY_FENCE_VIOLATION:{field}"
                )

        expected_core_id = _core_id(signature_hash, [dict(item) for item in options], [str(value) for value in pair_ids])
        core_id = str(core.get("stable_recurrence_core_candidate_id", ""))
        if core_id != expected_core_id or core_id in seen_core_ids:
            raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_ID_INVALID")
        seen_core_ids.add(core_id)

    if int(data.get("stable_recurrence_core_candidate_count", -1)) != len(cores):
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_CORE_ACCOUNTING_MISMATCH")
    if int(data.get("stable_recurrence_core_within_episode_ambiguity_count", -1)) != len(ambiguities):
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_AMBIGUITY_ACCOUNTING_MISMATCH")
    if int(data.get("mixed_signature_recurrence_residual_count", -1)) < len(residuals):
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_MIXED_RESIDUAL_ACCOUNTING_INVALID")
    if bool(data.get("mixed_signature_recurrence_residuals_truncated")) != (
        int(data.get("mixed_signature_recurrence_residual_count", 0)) > len(residuals)
    ):
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_MIXED_RESIDUAL_TRUNCATION_FLAG_INVALID")
    digest = str(data.get("mixed_signature_recurrence_residual_stream_digest", ""))
    if not digest.startswith("sha256:") or len(digest) != 71:
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_MIXED_RESIDUAL_DIGEST_INVALID")

    projection_hash = str(data.get("projection_hash", ""))
    payload_without_hash = {key: value for key, value in data.items() if key != "projection_hash"}
    if projection_hash != _sha256(payload_without_hash):
        raise HumanDemonstrationStableRecurrenceCoreEvidenceError("HD9A_PROJECTION_HASH_INVALID")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA",
    "HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_CANDIDATE_SCHEMA",
    "HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_AMBIGUITY_SCHEMA",
    "HUMAN_DEMONSTRATION_MIXED_SIGNATURE_RECURRENCE_RESIDUAL_SCHEMA",
    "HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT",
    "HumanDemonstrationStableRecurrenceCoreEvidenceError",
    "project_human_demonstration_stable_recurrence_core_evidence",
    "validate_human_demonstration_stable_recurrence_core_evidence",
]
