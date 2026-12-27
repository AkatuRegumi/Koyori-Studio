from __future__ import annotations

"""HD8A proposal-only cross-Episode alignment evidence foundation.

HD8A consumes two or more already-valid HD7 anonymous transition-hypothesis
projections from genuinely distinct Human Demonstration Episodes. It compares
hypotheses only across Episode boundaries and emits bounded pairwise alignment
evidence plus provisional two-member alignment candidates.

The comparison deliberately ignores Episode identity, Segment identity, raw hook
density, and raw timing as alignment features. A matching HD7 transition-support
signature is preserved as evidence, never promoted to semantic identity truth.
HD8A does not name transitions, choose a causal source, infer capability
boundaries/effects, form Capability candidates, mutate a Registry, materialize a
Blueprint/RuntimePlan, invoke a Runner, capture frames, observe input, or dispatch
input.
"""

from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json
from typing import Any, Mapping, Sequence

from automation_studio.human_demonstration_semantic_transition_hypothesis import (
    validate_human_demonstration_semantic_transition_hypothesis_projection,
)


HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_SCHEMA = (
    "human_demonstration_cross_episode_alignment_evidence_projection_v0_1"
)
HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_PAIR_SCHEMA = (
    "human_demonstration_cross_episode_alignment_pair_evidence_v0_1"
)
HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CANDIDATE_SCHEMA = (
    "human_demonstration_cross_episode_alignment_candidate_v0_1"
)
HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_AMBIGUITY_SCHEMA = (
    "human_demonstration_cross_episode_alignment_ambiguity_v0_1"
)
HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT = (
    "deterministic_readonly_multi_episode_pairwise_alignment_evidence_over_valid_hd7_anonymous_hypotheses_"
    "distinct_episode_content_episode_and_raw_density_independent_comparison_exact_compatible_incompatible_"
    "unmatched_and_ambiguous_membership_preserved_provisional_pair_candidates_only_no_semantic_identity_"
    "no_causal_attribution_no_capability_boundary_or_candidate_no_registry_blueprint_runtime_capture_or_input_authority_v0_1"
)

MAX_SOURCE_EPISODES = 64
MAX_HYPOTHESES_PER_EPISODE = 512
MAX_PAIRWISE_COMPARISONS = 131_072
VISUAL_TILE_JACCARD_COMPATIBILITY_MIN = 0.50

PAIR_CLASS_EXACT = "exact_support_match"
PAIR_CLASS_COMPATIBLE = "compatible_support_not_exact"
PAIR_CLASS_INCOMPATIBLE = "incompatible_support"
PAIR_CLASSES = (PAIR_CLASS_EXACT, PAIR_CLASS_COMPATIBLE, PAIR_CLASS_INCOMPATIBLE)


class HumanDemonstrationCrossEpisodeAlignmentError(RuntimeError):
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


def _state_structure(shape: Any) -> list[dict[str, Any]]:
    if not isinstance(shape, list):
        return []
    result: list[dict[str, Any]] = []
    for raw in shape:
        if not isinstance(raw, Mapping):
            continue
        result.append({
            "scene_path": str(raw.get("scene_path", "")),
            "change_kind": str(raw.get("change_kind", "")),
            "before_value_type": str(raw.get("before_value_type", "")),
            "after_value_type": str(raw.get("after_value_type", "")),
            "before_inline_scalar_present": bool(raw.get("before_inline_scalar_present", False)),
            "after_inline_scalar_present": bool(raw.get("after_inline_scalar_present", False)),
        })
    result.sort(key=lambda value: (
        value["scene_path"],
        value["change_kind"],
        value["before_value_type"],
        value["after_value_type"],
    ))
    return result


def _tile_set(shape: Mapping[str, Any]) -> set[tuple[int, int]]:
    result: set[tuple[int, int]] = set()
    for raw in shape.get("changed_support_tile_coordinates", []):
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            result.add((int(raw[0]), int(raw[1])))
    return result


def _jaccard(left: set[tuple[int, int]], right: set[tuple[int, int]]) -> float:
    if not left and not right:
        return 1.0
    union = left | right
    if not union:
        return 1.0
    return round(len(left & right) / len(union), 9)


def _bbox_iou(left: Any, right: Any) -> float | None:
    if not isinstance(left, Mapping) or not isinstance(right, Mapping):
        return None
    try:
        l1, t1, r1, b1 = (float(left[key]) for key in ("left", "top", "right", "bottom"))
        l2, t2, r2, b2 = (float(right[key]) for key in ("left", "top", "right", "bottom"))
    except (KeyError, TypeError, ValueError):
        return None
    intersection_w = max(0.0, min(r1, r2) - max(l1, l2))
    intersection_h = max(0.0, min(b1, b2) - max(t1, t2))
    intersection = intersection_w * intersection_h
    area1 = max(0.0, r1 - l1) * max(0.0, b1 - t1)
    area2 = max(0.0, r2 - l2) * max(0.0, b2 - t2)
    union = area1 + area2 - intersection
    if union <= 0.0:
        return 0.0
    return round(intersection / union, 9)


def _has_state_support(kind: str) -> bool:
    return kind in {"state_bearing_structure_only", "multimodal_transition_support"}


def _has_visual_support(kind: str) -> bool:
    return kind in {"visual_pixel_transition_only", "multimodal_transition_support"}


def _snapshot_hypothesis(source: Mapping[str, Any], item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "source_episode_id": str(source["source_episode_id"]),
        "source_episode_content_hash": str(source["source_episode_content_hash"]),
        "source_hd7_projection_hash": str(source["projection_hash"]),
        "source_hd4_transition_projection_hash": str(source["source_segment_transition_projection_hash"]),
        "source_hd6_visual_transition_projection_hash": str(source["source_segment_visual_transition_projection_hash"]),
        "semantic_transition_hypothesis_id": str(item["semantic_transition_hypothesis_id"]),
        "segment_candidate_id": str(item["segment_candidate_id"]),
        "source_hd4_transition_evidence_id": str(item["source_hd4_transition_evidence_id"]),
        "source_hd6_visual_transition_evidence_id": str(item["source_hd6_visual_transition_evidence_id"]),
        "segment_candidate_kind": str(item.get("segment_candidate_kind", "")),
        "segment_atom_kinds": deepcopy(list(item.get("segment_atom_kinds", []))),
        "raw_event_sequences": deepcopy(list(item.get("raw_event_sequences", []))),
        "support_kind": str(item["support_kind"]),
        "transition_support_signature": deepcopy(dict(item["transition_support_signature"])),
        "transition_support_signature_hash": str(item["transition_support_signature_hash"]),
        "state_bearing_support_shape": deepcopy(list(item.get("state_bearing_support_shape", []))),
        "visual_support_shape": deepcopy(dict(item.get("visual_support_shape", {}))),
        "source_causal_ambiguity_present": bool(item.get("causal_ambiguity_present", False)),
        "source_competing_supported_segment_candidate_ids": deepcopy(
            list(item.get("competing_supported_segment_candidate_ids", []))
        ),
    }


def _compare_hypotheses(left: Mapping[str, Any], right: Mapping[str, Any]) -> tuple[str, dict[str, Any], list[str]]:
    if str(left["source_episode_id"]) == str(right["source_episode_id"]):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SAME_EPISODE_PAIR_FORBIDDEN")

    left_kind = str(left.get("support_kind", ""))
    right_kind = str(right.get("support_kind", ""))
    left_visual = left.get("visual_support_shape") if isinstance(left.get("visual_support_shape"), Mapping) else {}
    right_visual = right.get("visual_support_shape") if isinstance(right.get("visual_support_shape"), Mapping) else {}
    left_tiles = _tile_set(left_visual)
    right_tiles = _tile_set(right_visual)
    state_structure_equal = _state_structure(left.get("state_bearing_support_shape")) == _state_structure(
        right.get("state_bearing_support_shape")
    )
    tile_jaccard = _jaccard(left_tiles, right_tiles)
    bbox_iou = _bbox_iou(left_visual.get("normalized_changed_bbox"), right_visual.get("normalized_changed_bbox"))
    left_ratio = round(float(left_visual.get("changed_pixel_ratio", 0.0)), 9)
    right_ratio = round(float(right_visual.get("changed_pixel_ratio", 0.0)), 9)
    left_edge_ratio = round(float(left_visual.get("supporting_visual_edge_change_ratio", 0.0)), 9)
    right_edge_ratio = round(float(right_visual.get("supporting_visual_edge_change_ratio", 0.0)), 9)

    facts = {
        "support_kind_equal": left_kind == right_kind,
        "transition_support_signature_equal": str(left.get("transition_support_signature_hash", ""))
        == str(right.get("transition_support_signature_hash", "")),
        "state_support_structure_equal_without_inline_scalar_values": state_structure_equal,
        "visual_artifact_role_equal": str(left_visual.get("artifact_role", ""))
        == str(right_visual.get("artifact_role", "")),
        "visual_change_qualification_equal": str(left_visual.get("visual_change_qualification", ""))
        == str(right_visual.get("visual_change_qualification", "")),
        "visual_support_grid_equal": (
            int(left_visual.get("support_grid_columns", 0)),
            int(left_visual.get("support_grid_rows", 0)),
        )
        == (
            int(right_visual.get("support_grid_columns", 0)),
            int(right_visual.get("support_grid_rows", 0)),
        ),
        "changed_support_tile_jaccard": tile_jaccard,
        "normalized_changed_bbox_iou": bbox_iou,
        "changed_pixel_ratio_abs_delta": round(abs(left_ratio - right_ratio), 9),
        "supporting_visual_edge_change_ratio_abs_delta": round(abs(left_edge_ratio - right_edge_ratio), 9),
        "source_causal_ambiguity_present_on_either": bool(
            left.get("source_causal_ambiguity_present", False) or right.get("source_causal_ambiguity_present", False)
        ),
        "episode_identity_used_as_alignment_feature": False,
        "segment_identity_used_as_alignment_feature": False,
        "raw_event_sequences_used_as_alignment_feature": False,
        "raw_event_density_used_as_alignment_feature": False,
        "raw_timing_used_as_alignment_feature": False,
    }

    counterevidence: list[str] = []
    if not facts["support_kind_equal"]:
        counterevidence.append("support_kind_mismatch")
    if _has_state_support(left_kind) or _has_state_support(right_kind):
        if not state_structure_equal:
            counterevidence.append("state_support_structure_mismatch")
    if _has_visual_support(left_kind) or _has_visual_support(right_kind):
        if not facts["visual_artifact_role_equal"]:
            counterevidence.append("visual_artifact_role_mismatch")
        if not facts["visual_change_qualification_equal"]:
            counterevidence.append("visual_change_qualification_mismatch")
        if not facts["visual_support_grid_equal"]:
            counterevidence.append("visual_support_grid_mismatch")
        if tile_jaccard < VISUAL_TILE_JACCARD_COMPATIBILITY_MIN:
            counterevidence.append("visual_support_tile_overlap_below_compatibility_threshold")
        if bbox_iou is not None and bbox_iou < 0.25:
            counterevidence.append("normalized_changed_bbox_overlap_low")
        if facts["changed_pixel_ratio_abs_delta"] > 0.25:
            counterevidence.append("changed_pixel_ratio_delta_large")

    if facts["transition_support_signature_equal"]:
        pair_class = PAIR_CLASS_EXACT
    else:
        state_compatible = not _has_state_support(left_kind) or state_structure_equal
        visual_compatible = (
            not _has_visual_support(left_kind)
            or (
                facts["visual_artifact_role_equal"]
                and facts["visual_change_qualification_equal"]
                and facts["visual_support_grid_equal"]
                and tile_jaccard >= VISUAL_TILE_JACCARD_COMPATIBILITY_MIN
            )
        )
        pair_class = (
            PAIR_CLASS_COMPATIBLE
            if facts["support_kind_equal"] and state_compatible and visual_compatible
            else PAIR_CLASS_INCOMPATIBLE
        )
    return pair_class, facts, counterevidence


def _pair_id(left: Mapping[str, Any], right: Mapping[str, Any], pair_class: str, facts: Mapping[str, Any]) -> str:
    members = sorted((_member_key(left), _member_key(right)))
    payload = {
        "members": members,
        "pair_class": pair_class,
        "comparison_facts": dict(facts),
        "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT,
    }
    return f"hd8.pair.{_sha256(payload)[7:31]}"


def _candidate_id(pair_evidence_id: str, pair_class: str) -> str:
    return f"hd8.alignment.{_sha256({'pair_evidence_id': pair_evidence_id, 'pair_class': pair_class})[7:31]}"


def project_human_demonstration_cross_episode_alignment_evidence(
    source_hd7_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if not isinstance(source_hd7_projections, (list, tuple)):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_PROJECTION_LIST_REQUIRED")
    if len(source_hd7_projections) < 2:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AT_LEAST_TWO_EPISODES_REQUIRED")
    if len(source_hd7_projections) > MAX_SOURCE_EPISODES:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODE_LIMIT_EXCEEDED")

    sources = [validate_human_demonstration_semantic_transition_hypothesis_projection(item) for item in source_hd7_projections]
    sources.sort(key=lambda item: (str(item["source_episode_id"]), str(item["source_episode_content_hash"])))

    episode_ids = [str(item["source_episode_id"]) for item in sources]
    episode_hashes = [str(item["source_episode_content_hash"]) for item in sources]
    projection_hashes = [str(item["projection_hash"]) for item in sources]
    if len(set(episode_ids)) != len(episode_ids):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_DUPLICATE_SOURCE_EPISODE_ID")
    if len(set(episode_hashes)) != len(episode_hashes):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODES_NOT_CONTENT_INDEPENDENT")
    if len(set(projection_hashes)) != len(projection_hashes):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_DUPLICATE_HD7_PROJECTION")

    source_episode_refs: list[dict[str, Any]] = []
    source_hypotheses: list[dict[str, Any]] = []
    by_episode: dict[str, list[dict[str, Any]]] = {}
    hypothesis_ids: set[str] = set()

    for source in sources:
        hypotheses = list(source["semantic_transition_hypotheses"])
        if len(hypotheses) > MAX_HYPOTHESES_PER_EPISODE:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_HYPOTHESES_PER_EPISODE_LIMIT_EXCEEDED")
        episode_id = str(source["source_episode_id"])
        source_episode_refs.append({
            "source_episode_id": episode_id,
            "source_episode_content_hash": str(source["source_episode_content_hash"]),
            "source_hd7_projection_hash": str(source["projection_hash"]),
            "source_hd4_transition_projection_hash": str(source["source_segment_transition_projection_hash"]),
            "source_hd6_visual_transition_projection_hash": str(source["source_segment_visual_transition_projection_hash"]),
            "source_hypothesis_count": len(hypotheses),
        })
        snapshots: list[dict[str, Any]] = []
        for item in hypotheses:
            snapshot = _snapshot_hypothesis(source, item)
            hypothesis_id = str(snapshot["semantic_transition_hypothesis_id"])
            if hypothesis_id in hypothesis_ids:
                raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CROSS_EPISODE_HYPOTHESIS_ID_COLLISION")
            hypothesis_ids.add(hypothesis_id)
            snapshots.append(snapshot)
            source_hypotheses.append(snapshot)
        snapshots.sort(key=lambda item: str(item["semantic_transition_hypothesis_id"]))
        by_episode[episode_id] = snapshots

    episodes_with_hypotheses = [episode_id for episode_id, items in by_episode.items() if items]
    if len(episodes_with_hypotheses) < 2:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_TWO_EPISODES_WITH_HYPOTHESES_REQUIRED")

    expected_pair_count = 0
    for left_episode, right_episode in combinations(episode_ids, 2):
        expected_pair_count += len(by_episode[left_episode]) * len(by_episode[right_episode])
    if expected_pair_count > MAX_PAIRWISE_COMPARISONS:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIRWISE_COMPARISON_LIMIT_EXCEEDED")

    pairwise_evidence: list[dict[str, Any]] = []
    alignment_candidates: list[dict[str, Any]] = []
    membership_candidates: dict[str, list[str]] = defaultdict(list)

    for left_episode, right_episode in combinations(episode_ids, 2):
        for left in by_episode[left_episode]:
            for right in by_episode[right_episode]:
                pair_class, facts, counterevidence = _compare_hypotheses(left, right)
                pair_id = _pair_id(left, right, pair_class, facts)
                evidence = {
                    "schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_PAIR_SCHEMA,
                    "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT,
                    "pair_evidence_id": pair_id,
                    "left_member": _member_ref(left),
                    "right_member": _member_ref(right),
                    "pair_class": pair_class,
                    "comparison_facts": facts,
                    "counterevidence": counterevidence,
                    "cross_episode_only": True,
                    "semantic_identity_claimed": False,
                    "semantic_label_inferred": False,
                    "causal_attribution_claimed": False,
                    "capability_candidate_formed": False,
                }
                pairwise_evidence.append(evidence)
                if pair_class == PAIR_CLASS_INCOMPATIBLE:
                    continue
                candidate_id = _candidate_id(pair_id, pair_class)
                candidate = {
                    "schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CANDIDATE_SCHEMA,
                    "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT,
                    "alignment_candidate_id": candidate_id,
                    "member_hypotheses": [_member_ref(left), _member_ref(right)],
                    "member_episode_ids": sorted([left_episode, right_episode]),
                    "support_level": pair_class,
                    "supporting_pair_evidence_id": pair_id,
                    "comparison_facts": deepcopy(facts),
                    "counterevidence": deepcopy(counterevidence),
                    "provisional_pair_group_only": True,
                    "membership_ambiguous": False,
                    "alternative_alignment_candidate_ids": [],
                    "semantic_identity_claimed": False,
                    "semantic_label_inferred": False,
                    "causal_attribution_claimed": False,
                    "semantic_effect_inferred": False,
                    "capability_boundary_inferred": False,
                    "capability_granularity_inferred": False,
                    "capability_candidate_formed": False,
                    "promotion_eligible": False,
                }
                alignment_candidates.append(candidate)
                membership_candidates[_member_key(left)].append(candidate_id)
                membership_candidates[_member_key(right)].append(candidate_id)

    pairwise_evidence.sort(key=lambda item: item["pair_evidence_id"])
    alignment_candidates.sort(key=lambda item: item["alignment_candidate_id"])

    candidate_by_id = {item["alignment_candidate_id"]: item for item in alignment_candidates}
    for candidate in alignment_candidates:
        alternatives: set[str] = set()
        for member in candidate["member_hypotheses"]:
            member_key = f"{member['source_episode_id']}::{member['semantic_transition_hypothesis_id']}"
            alternatives.update(membership_candidates.get(member_key, []))
        alternatives.discard(candidate["alignment_candidate_id"])
        candidate["alternative_alignment_candidate_ids"] = sorted(alternatives)
        candidate["membership_ambiguous"] = bool(alternatives)

    all_member_keys = {_member_key(item) for item in source_hypotheses}
    matched_member_keys = set(membership_candidates)
    snapshot_by_key = {_member_key(item): item for item in source_hypotheses}
    unmatched = [
        _member_ref(snapshot_by_key[key])
        for key in sorted(all_member_keys - matched_member_keys)
    ]

    ambiguous_memberships: list[dict[str, Any]] = []
    for key, candidate_ids in sorted(membership_candidates.items()):
        unique_ids = sorted(set(candidate_ids))
        if len(unique_ids) <= 1:
            continue
        member = snapshot_by_key[key]
        ambiguous_memberships.append({
            "schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_AMBIGUITY_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT,
            "member": _member_ref(member),
            "plausible_alignment_candidate_ids": unique_ids,
            "plausible_candidate_count": len(unique_ids),
            "ambiguity_preserved": True,
            "ambiguity_resolved": False,
            "semantic_identity_claimed": False,
        })

    # Candidate existence is derived from pair evidence; retain this explicit
    # consistency relation so a validator can detect dropped/added proposals.
    supported_pair_ids = {
        item["pair_evidence_id"]
        for item in pairwise_evidence
        if item["pair_class"] in {PAIR_CLASS_EXACT, PAIR_CLASS_COMPATIBLE}
    }
    if set(item["supporting_pair_evidence_id"] for item in candidate_by_id.values()) != supported_pair_ids:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_INTERNAL_CANDIDATE_PAIR_ACCOUNTING_ERROR")

    classification_counts = {
        pair_class: sum(1 for item in pairwise_evidence if item["pair_class"] == pair_class)
        for pair_class in PAIR_CLASSES
    }
    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT,
        "source_episode_refs": source_episode_refs,
        "source_episode_count": len(source_episode_refs),
        "source_hypotheses": sorted(
            source_hypotheses,
            key=lambda item: (str(item["source_episode_id"]), str(item["semantic_transition_hypothesis_id"])),
        ),
        "source_hypothesis_count": len(source_hypotheses),
        "pairwise_alignment_evidence": pairwise_evidence,
        "pairwise_alignment_evidence_count": len(pairwise_evidence),
        "expected_complete_cross_episode_pair_count": expected_pair_count,
        "every_cross_episode_hypothesis_pair_accounted_for": len(pairwise_evidence) == expected_pair_count,
        "pair_class_counts": classification_counts,
        "alignment_candidates": alignment_candidates,
        "alignment_candidate_count": len(alignment_candidates),
        "unmatched_hypotheses": unmatched,
        "unmatched_hypothesis_count": len(unmatched),
        "ambiguous_memberships": ambiguous_memberships,
        "ambiguous_membership_count": len(ambiguous_memberships),
        "multi_episode_comparison_only": True,
        "proposal_only": True,
        "cross_episode_alignment_performed": True,
        "cross_episode_verified": False,
        "semantic_identity_inferred": False,
        "semantic_label_inferred": False,
        "causal_attribution_claimed": False,
        "semantic_effect_inferred": False,
        "semantic_precondition_inferred": False,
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


def validate_human_demonstration_cross_episode_alignment_evidence(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_ALIGNMENT_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_SCHEMA:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_ALIGNMENT_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_ALIGNMENT_CONTRACT_UNSUPPORTED")
    if data.get("multi_episode_comparison_only") is not True or data.get("proposal_only") is not True:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_ALIGNMENT_SCOPE_FENCE_INVALID")
    if data.get("cross_episode_alignment_performed") is not True:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_ALIGNMENT_NOT_PERFORMED")

    false_fields = (
        "cross_episode_verified",
        "semantic_identity_inferred",
        "semantic_label_inferred",
        "causal_attribution_claimed",
        "semantic_effect_inferred",
        "semantic_precondition_inferred",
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
    if any(data.get(key) is not False for key in false_fields):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_ALIGNMENT_AUTHORITY_FENCE_VIOLATION")

    episode_refs = data.get("source_episode_refs")
    source_hypotheses = data.get("source_hypotheses")
    pairwise = data.get("pairwise_alignment_evidence")
    candidates = data.get("alignment_candidates")
    unmatched = data.get("unmatched_hypotheses")
    ambiguous = data.get("ambiguous_memberships")
    if not all(isinstance(value, list) for value in (episode_refs, source_hypotheses, pairwise, candidates, unmatched, ambiguous)):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_ALIGNMENT_LISTS_REQUIRED")
    if len(episode_refs) < 2 or len(episode_refs) > MAX_SOURCE_EPISODES:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODE_COUNT_INVALID")
    if int(data.get("source_episode_count", -1)) != len(episode_refs):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODE_COUNT_MISMATCH")
    if int(data.get("source_hypothesis_count", -1)) != len(source_hypotheses):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_HYPOTHESIS_COUNT_MISMATCH")
    if int(data.get("pairwise_alignment_evidence_count", -1)) != len(pairwise):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIRWISE_COUNT_MISMATCH")
    if int(data.get("alignment_candidate_count", -1)) != len(candidates):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_COUNT_MISMATCH")
    if int(data.get("unmatched_hypothesis_count", -1)) != len(unmatched):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_UNMATCHED_COUNT_MISMATCH")
    if int(data.get("ambiguous_membership_count", -1)) != len(ambiguous):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_COUNT_MISMATCH")
    if data.get("every_cross_episode_hypothesis_pair_accounted_for") is not True:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_ACCOUNTING_FENCE_INVALID")

    episode_by_id: dict[str, dict[str, Any]] = {}
    episode_hashes: set[str] = set()
    projection_hashes: set[str] = set()
    for raw in episode_refs:
        if not isinstance(raw, Mapping):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODE_REF_OBJECT_REQUIRED")
        item = dict(raw)
        episode_id = str(item.get("source_episode_id", ""))
        content_hash = str(item.get("source_episode_content_hash", ""))
        projection_hash = str(item.get("source_hd7_projection_hash", ""))
        if not episode_id or episode_id in episode_by_id:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODE_REF_ID_INVALID")
        if not content_hash or content_hash in episode_hashes:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODE_REF_CONTENT_HASH_INVALID")
        if not projection_hash or projection_hash in projection_hashes:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODE_REF_PROJECTION_HASH_INVALID")
        episode_by_id[episode_id] = item
        episode_hashes.add(content_hash)
        projection_hashes.add(projection_hash)

    hypothesis_by_key: dict[str, dict[str, Any]] = {}
    episode_hypothesis_counts: Counter[str] = Counter()
    for raw in source_hypotheses:
        if not isinstance(raw, Mapping):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_HYPOTHESIS_OBJECT_REQUIRED")
        item = dict(raw)
        episode_id = str(item.get("source_episode_id", ""))
        hypothesis_id = str(item.get("semantic_transition_hypothesis_id", ""))
        if episode_id not in episode_by_id or not hypothesis_id:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_HYPOTHESIS_REFERENCE_INVALID")
        if str(item.get("source_episode_content_hash", "")) != str(episode_by_id[episode_id]["source_episode_content_hash"]):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_HYPOTHESIS_EPISODE_HASH_MISMATCH")
        if str(item.get("source_hd7_projection_hash", "")) != str(episode_by_id[episode_id]["source_hd7_projection_hash"]):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_HYPOTHESIS_PROJECTION_HASH_MISMATCH")
        signature = item.get("transition_support_signature")
        if not isinstance(signature, Mapping) or _sha256(signature) != str(item.get("transition_support_signature_hash", "")):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_HYPOTHESIS_SIGNATURE_INVALID")
        key = _member_key(item)
        if key in hypothesis_by_key:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_HYPOTHESIS_DUPLICATE")
        hypothesis_by_key[key] = item
        episode_hypothesis_counts[episode_id] += 1

    for episode_id, ref in episode_by_id.items():
        if int(ref.get("source_hypothesis_count", -1)) != episode_hypothesis_counts[episode_id]:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SOURCE_EPISODE_HYPOTHESIS_COUNT_MISMATCH")

    expected_pair_count = 0
    for left_episode, right_episode in combinations(sorted(episode_by_id), 2):
        expected_pair_count += episode_hypothesis_counts[left_episode] * episode_hypothesis_counts[right_episode]
    if int(data.get("expected_complete_cross_episode_pair_count", -1)) != expected_pair_count:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_EXPECTED_PAIR_COUNT_INVALID")
    if len(pairwise) != expected_pair_count:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_COVERAGE_INCOMPLETE")

    pair_by_id: dict[str, dict[str, Any]] = {}
    pair_member_sets: set[tuple[str, str]] = set()
    expected_class_counts = Counter()
    for raw in pairwise:
        if not isinstance(raw, Mapping):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_EVIDENCE_OBJECT_REQUIRED")
        item = dict(raw)
        if item.get("schema") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_PAIR_SCHEMA:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_SCHEMA_UNSUPPORTED")
        if item.get("contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_CONTRACT_UNSUPPORTED")
        if item.get("cross_episode_only") is not True:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_SCOPE_INVALID")
        if (
            item.get("semantic_identity_claimed") is not False
            or item.get("semantic_label_inferred") is not False
            or item.get("causal_attribution_claimed") is not False
            or item.get("capability_candidate_formed") is not False
        ):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_AUTHORITY_FENCE_VIOLATION")
        left_ref = item.get("left_member")
        right_ref = item.get("right_member")
        if not isinstance(left_ref, Mapping) or not isinstance(right_ref, Mapping):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_MEMBER_REF_REQUIRED")
        left_key = f"{left_ref.get('source_episode_id')}::{left_ref.get('semantic_transition_hypothesis_id')}"
        right_key = f"{right_ref.get('source_episode_id')}::{right_ref.get('semantic_transition_hypothesis_id')}"
        if left_key not in hypothesis_by_key or right_key not in hypothesis_by_key:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_MEMBER_UNKNOWN")
        if hypothesis_by_key[left_key]["source_episode_id"] == hypothesis_by_key[right_key]["source_episode_id"]:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_SAME_EPISODE_FORBIDDEN")
        member_set = tuple(sorted((left_key, right_key)))
        if member_set in pair_member_sets:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_DUPLICATE_MEMBER_COMBINATION")
        pair_member_sets.add(member_set)
        expected_class, expected_facts, expected_counter = _compare_hypotheses(
            hypothesis_by_key[left_key], hypothesis_by_key[right_key]
        )
        if item.get("pair_class") != expected_class:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_CLASS_INVALID")
        if item.get("comparison_facts") != expected_facts:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_FACTS_INVALID")
        if item.get("counterevidence") != expected_counter:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_COUNTEREVIDENCE_INVALID")
        expected_id = _pair_id(hypothesis_by_key[left_key], hypothesis_by_key[right_key], expected_class, expected_facts)
        pair_id = str(item.get("pair_evidence_id", ""))
        if pair_id != expected_id or pair_id in pair_by_id:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_ID_INVALID")
        pair_by_id[pair_id] = item
        expected_class_counts[expected_class] += 1

    if data.get("pair_class_counts") != {pair_class: expected_class_counts[pair_class] for pair_class in PAIR_CLASSES}:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_PAIR_CLASS_COUNTS_INVALID")

    supported_pair_ids = {
        pair_id for pair_id, item in pair_by_id.items() if item["pair_class"] in {PAIR_CLASS_EXACT, PAIR_CLASS_COMPATIBLE}
    }
    candidate_by_id: dict[str, dict[str, Any]] = {}
    membership: dict[str, list[str]] = defaultdict(list)
    candidate_pair_ids: set[str] = set()
    for raw in candidates:
        if not isinstance(raw, Mapping):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_OBJECT_REQUIRED")
        item = dict(raw)
        if item.get("schema") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CANDIDATE_SCHEMA:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_SCHEMA_UNSUPPORTED")
        if item.get("contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_CONTRACT_UNSUPPORTED")
        pair_id = str(item.get("supporting_pair_evidence_id", ""))
        if pair_id not in supported_pair_ids or pair_id in candidate_pair_ids:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_PAIR_REFERENCE_INVALID")
        candidate_pair_ids.add(pair_id)
        pair = pair_by_id[pair_id]
        members = item.get("member_hypotheses")
        if not isinstance(members, list) or len(members) != 2:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_MEMBER_COUNT_INVALID")
        member_keys = sorted(
            f"{member.get('source_episode_id')}::{member.get('semantic_transition_hypothesis_id')}"
            for member in members if isinstance(member, Mapping)
        )
        pair_member_keys = sorted((
            f"{pair['left_member']['source_episode_id']}::{pair['left_member']['semantic_transition_hypothesis_id']}",
            f"{pair['right_member']['source_episode_id']}::{pair['right_member']['semantic_transition_hypothesis_id']}",
        ))
        if member_keys != pair_member_keys:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_MEMBER_PAIR_MISMATCH")
        if item.get("support_level") != pair["pair_class"]:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_SUPPORT_LEVEL_INVALID")
        if item.get("comparison_facts") != pair["comparison_facts"] or item.get("counterevidence") != pair["counterevidence"]:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_SUPPORT_FACTS_INVALID")
        if item.get("provisional_pair_group_only") is not True:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_SCOPE_INVALID")
        for key in (
            "semantic_identity_claimed",
            "semantic_label_inferred",
            "causal_attribution_claimed",
            "semantic_effect_inferred",
            "capability_boundary_inferred",
            "capability_granularity_inferred",
            "capability_candidate_formed",
            "promotion_eligible",
        ):
            if item.get(key) is not False:
                raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_AUTHORITY_FENCE_VIOLATION")
        expected_id = _candidate_id(pair_id, pair["pair_class"])
        candidate_id = str(item.get("alignment_candidate_id", ""))
        if candidate_id != expected_id or candidate_id in candidate_by_id:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_ID_INVALID")
        candidate_by_id[candidate_id] = item
        for member_key in member_keys:
            membership[member_key].append(candidate_id)

    if candidate_pair_ids != supported_pair_ids:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_SUPPORTED_PAIR_CANDIDATE_ACCOUNTING_MISMATCH")

    for candidate_id, item in candidate_by_id.items():
        alternatives: set[str] = set()
        for member in item["member_hypotheses"]:
            key = f"{member['source_episode_id']}::{member['semantic_transition_hypothesis_id']}"
            alternatives.update(membership.get(key, []))
        alternatives.discard(candidate_id)
        if item.get("alternative_alignment_candidate_ids") != sorted(alternatives):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_ALTERNATIVES_INVALID")
        if item.get("membership_ambiguous") is not bool(alternatives):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_CANDIDATE_AMBIGUITY_FLAG_INVALID")

    expected_unmatched_keys = sorted(set(hypothesis_by_key) - set(membership))
    actual_unmatched_keys = sorted(
        f"{item.get('source_episode_id')}::{item.get('semantic_transition_hypothesis_id')}"
        for item in unmatched if isinstance(item, Mapping)
    )
    if actual_unmatched_keys != expected_unmatched_keys:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_UNMATCHED_SET_INVALID")

    expected_ambiguous: dict[str, list[str]] = {
        key: sorted(set(candidate_ids))
        for key, candidate_ids in membership.items()
        if len(set(candidate_ids)) > 1
    }
    actual_ambiguous: dict[str, list[str]] = {}
    for raw in ambiguous:
        if not isinstance(raw, Mapping):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_OBJECT_REQUIRED")
        item = dict(raw)
        if item.get("schema") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_AMBIGUITY_SCHEMA:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_SCHEMA_UNSUPPORTED")
        if item.get("contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_CONTRACT_UNSUPPORTED")
        member = item.get("member")
        if not isinstance(member, Mapping):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_MEMBER_REQUIRED")
        key = f"{member.get('source_episode_id')}::{member.get('semantic_transition_hypothesis_id')}"
        candidate_ids = item.get("plausible_alignment_candidate_ids")
        if not isinstance(candidate_ids, list):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_CANDIDATE_IDS_REQUIRED")
        if int(item.get("plausible_candidate_count", -1)) != len(candidate_ids):
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_CANDIDATE_COUNT_INVALID")
        if item.get("ambiguity_preserved") is not True or item.get("ambiguity_resolved") is not False:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_FENCE_INVALID")
        if item.get("semantic_identity_claimed") is not False:
            raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_IDENTITY_FENCE_VIOLATION")
        actual_ambiguous[key] = candidate_ids
    if actual_ambiguous != expected_ambiguous:
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_AMBIGUITY_SET_INVALID")

    provided_hash = str(data.get("projection_hash", ""))
    without_hash = dict(data)
    without_hash.pop("projection_hash", None)
    if provided_hash != _sha256(without_hash):
        raise HumanDemonstrationCrossEpisodeAlignmentError("HD8_ALIGNMENT_PROJECTION_HASH_INVALID")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_SCHEMA",
    "HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_PAIR_SCHEMA",
    "HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CANDIDATE_SCHEMA",
    "HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT",
    "HumanDemonstrationCrossEpisodeAlignmentError",
    "project_human_demonstration_cross_episode_alignment_evidence",
    "validate_human_demonstration_cross_episode_alignment_evidence",
]
