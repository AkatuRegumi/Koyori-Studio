from __future__ import annotations

"""HD8C proposal-only multi-Episode recurrence consolidation evidence.

HD8B proves anonymous recurrent-pattern evidence only in complete three-Episode
triangles. HD8C may consolidate those accepted triangle candidates into larger
anonymous recurrence-set candidates, but only when the whole member set remains
complete under the already-committed HD8A exact/compatible cross-Episode pair
evidence.

The consolidation is deliberately maximal under complete-pair support. Connected
components, overlap, shared triangles, and transitive paths are never treated as
semantic identity. If two maximal recurrence sets overlap but their union is not a
complete supported cross-Episode clique, the non-mergeability is preserved as
counterevidence instead of being hidden by clustering.

The output remains evidence/proposal only. It does not infer semantic identity,
semantic names/effects/preconditions, causal attribution, capability boundaries or
granularity, Capability candidates, Registry truth, Blueprint/RuntimePlan content,
Runner authority, Capture authority, input observation, or input dispatch.
"""

from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping

from automation_studio.human_demonstration_cross_episode_alignment_evidence import (
    PAIR_CLASS_COMPATIBLE,
    PAIR_CLASS_EXACT,
    PAIR_CLASS_INCOMPATIBLE,
)
from automation_studio.human_demonstration_cross_episode_recurrent_pattern_evidence import (
    HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
    HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_SCHEMA,
    validate_human_demonstration_cross_episode_recurrent_pattern_evidence,
)


HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_SCHEMA = (
    "human_demonstration_cross_episode_recurrence_consolidation_evidence_projection_v0_1"
)
HUMAN_DEMONSTRATION_CONSOLIDATED_RECURRENCE_SET_SCHEMA = (
    "human_demonstration_consolidated_recurrence_set_candidate_v0_1"
)
HUMAN_DEMONSTRATION_RECURRENCE_SET_OVERLAP_RESIDUAL_SCHEMA = (
    "human_demonstration_recurrence_set_non_mergeable_overlap_residual_v0_1"
)
HUMAN_DEMONSTRATION_RECURRENCE_SET_MEMBERSHIP_AMBIGUITY_SCHEMA = (
    "human_demonstration_recurrence_set_membership_ambiguity_v0_1"
)
HUMAN_DEMONSTRATION_TRIANGLE_CONSOLIDATION_AMBIGUITY_SCHEMA = (
    "human_demonstration_triangle_consolidation_ambiguity_v0_1"
)
HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT = (
    "deterministic_readonly_hd8b_triangle_to_maximal_multi_episode_complete_pair_recurrence_set_"
    "consolidation_only_no_connected_component_or_transitive_identity_collapse_non_mergeable_overlap_"
    "counterevidence_and_membership_ambiguity_preserved_anonymous_generalized_support_envelope_only_"
    "no_semantic_identity_label_or_effect_no_causal_attribution_no_capability_boundary_candidate_registry_"
    "blueprint_runtime_capture_or_input_authority_v0_1"
)

SUPPORTED_PAIR_CLASSES = {PAIR_CLASS_EXACT, PAIR_CLASS_COMPATIBLE}
MIN_CONSOLIDATED_MEMBER_COUNT = 3
MAX_CONSOLIDATION_SOURCE_NODES = 4096
MAX_CONSOLIDATED_RECURRENCE_SETS = 4096
# Non-mergeable overlap diagnostics are evidence, not a reason to reject an
# otherwise valid recurrence projection.  Real three-Episode runs can produce a
# dense ambiguity graph (many valid triangles sharing members), so enumerating
# every overlapping-set pair can grow quadratically.  Retain a bounded,
# deterministic prefix for inspection while committing the total count and a
# streaming digest over *all* residuals.  The complete residual set remains
# reconstructable from the committed HD8B source plus this deterministic
# contract without allowing diagnostic volume to become semantic truth.
MAX_NON_MERGEABLE_OVERLAP_RESIDUALS = 512


class HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(RuntimeError):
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


def _pair_member_keys(pair: Mapping[str, Any]) -> tuple[str, str]:
    return tuple(sorted((_member_key(pair["left_member"]), _member_key(pair["right_member"]))))


def _pair_lookup_key(left_key: str, right_key: str) -> tuple[str, str]:
    return tuple(sorted((left_key, right_key)))


def _triangle_member_keys(candidate: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(sorted(_member_key(item) for item in candidate["member_hypotheses"]))


def _state_structure(hypothesis: Mapping[str, Any]) -> list[dict[str, Any]]:
    shape = hypothesis.get("state_bearing_support_shape")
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
    result.sort(key=lambda item: (
        item["scene_path"],
        item["change_kind"],
        item["before_value_type"],
        item["after_value_type"],
    ))
    return result


def _visual_value(hypothesis: Mapping[str, Any], key: str, default: Any = None) -> Any:
    visual = hypothesis.get("visual_support_shape")
    if not isinstance(visual, Mapping):
        return default
    return visual.get(key, default)


def _tile_set(hypothesis: Mapping[str, Any]) -> set[tuple[int, int]]:
    visual = hypothesis.get("visual_support_shape")
    if not isinstance(visual, Mapping):
        return set()
    result: set[tuple[int, int]] = set()
    for raw in visual.get("changed_support_tile_coordinates", []):
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            result.add((int(raw[0]), int(raw[1])))
    return result


def _range(values: list[float]) -> dict[str, float]:
    if not values:
        return {"min": 0.0, "max": 0.0, "span": 0.0}
    minimum = round(min(values), 9)
    maximum = round(max(values), 9)
    return {"min": minimum, "max": maximum, "span": round(maximum - minimum, 9)}


def _generalized_support_envelope(
    members: list[Mapping[str, Any]],
    pairs: list[Mapping[str, Any]],
) -> dict[str, Any]:
    support_kinds = sorted({str(item.get("support_kind", "")) for item in members})
    signature_hashes = sorted({str(item.get("transition_support_signature_hash", "")) for item in members})
    state_structures = [_state_structure(item) for item in members]
    state_consensus = (
        state_structures[0]
        if state_structures and all(value == state_structures[0] for value in state_structures)
        else None
    )

    tile_sets = [_tile_set(item) for item in members]
    tile_union = set().union(*tile_sets) if tile_sets else set()
    tile_intersection = set(tile_sets[0]) if tile_sets else set()
    for value in tile_sets[1:]:
        tile_intersection &= value

    roles = sorted({str(_visual_value(item, "artifact_role", "")) for item in members})
    qualifications = sorted({str(_visual_value(item, "visual_change_qualification", "")) for item in members})
    grids = sorted({(
        int(_visual_value(item, "support_grid_columns", 0) or 0),
        int(_visual_value(item, "support_grid_rows", 0) or 0),
    ) for item in members})
    pixel_ratios = [round(float(_visual_value(item, "changed_pixel_ratio", 0.0) or 0.0), 9) for item in members]
    edge_ratios = [
        round(float(_visual_value(item, "supporting_visual_edge_change_ratio", 0.0) or 0.0), 9)
        for item in members
    ]
    pair_classes = [str(item["pair_class"]) for item in pairs]

    return {
        "support_kinds": support_kinds,
        "support_kind_consensus": support_kinds[0] if len(support_kinds) == 1 else None,
        "transition_support_signature_hashes": signature_hashes,
        "all_transition_support_signatures_equal": len(signature_hashes) == 1,
        "state_support_structure_consensus_without_inline_scalar_values": deepcopy(state_consensus),
        "visual_artifact_roles": roles,
        "visual_artifact_role_consensus": roles[0] if len(roles) == 1 else None,
        "visual_change_qualifications": qualifications,
        "visual_change_qualification_consensus": qualifications[0] if len(qualifications) == 1 else None,
        "visual_support_grids": [[cols, rows] for cols, rows in grids],
        "visual_support_grid_consensus": list(grids[0]) if len(grids) == 1 else None,
        "changed_support_tile_intersection": [list(value) for value in sorted(tile_intersection)],
        "changed_support_tile_union": [list(value) for value in sorted(tile_union)],
        "changed_support_tile_consensus_fraction": (
            round(len(tile_intersection) / len(tile_union), 9) if tile_union else 1.0
        ),
        "changed_pixel_ratio_range": _range(pixel_ratios),
        "supporting_visual_edge_change_ratio_range": _range(edge_ratios),
        "pair_class_counts": {
            PAIR_CLASS_EXACT: pair_classes.count(PAIR_CLASS_EXACT),
            PAIR_CLASS_COMPATIBLE: pair_classes.count(PAIR_CLASS_COMPATIBLE),
        },
        "source_causal_ambiguity_present_count": sum(
            1 for item in members if item.get("source_causal_ambiguity_present") is True
        ),
        "episode_identity_used_as_generalization_feature": False,
        "segment_identity_used_as_generalization_feature": False,
        "raw_event_sequences_used_as_generalization_feature": False,
        "raw_event_density_used_as_generalization_feature": False,
        "raw_timing_used_as_generalization_feature": False,
        "artifact_identity_used_as_generalization_feature": False,
    }


def _set_id(member_keys: list[str], pair_ids: list[str]) -> str:
    return (
        "hd8c.recurrence_set."
        + _sha256({
            "members": member_keys,
            "pairs": pair_ids,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
        })[7:31]
    )


def _overlap_id(left_id: str, right_id: str, overlap_keys: list[str]) -> str:
    return (
        "hd8c.overlap."
        + _sha256({
            "sets": sorted((left_id, right_id)),
            "overlap": overlap_keys,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
        })[7:31]
    )


def _enumerate_maximal_cliques(adjacency: Mapping[str, set[str]]) -> list[tuple[str, ...]]:
    """Deterministic Bron-Kerbosch maximal-clique enumeration with a bounded output."""

    output: list[tuple[str, ...]] = []

    def visit(r: set[str], p: set[str], x: set[str]) -> None:
        if len(output) > MAX_CONSOLIDATED_RECURRENCE_SETS:
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_CONSOLIDATED_RECURRENCE_SET_LIMIT_EXCEEDED"
            )
        if not p and not x:
            if len(r) >= MIN_CONSOLIDATED_MEMBER_COUNT:
                output.append(tuple(sorted(r)))
            return

        pivot_candidates = p | x
        pivot = None
        if pivot_candidates:
            pivot = min(
                pivot_candidates,
                key=lambda key: (-len(p & adjacency.get(key, set())), key),
            )
        candidates = sorted(p - (adjacency.get(pivot, set()) if pivot is not None else set()))
        for vertex in candidates:
            neighbors = adjacency.get(vertex, set())
            visit(r | {vertex}, p & neighbors, x & neighbors)
            p.remove(vertex)
            x.add(vertex)

    visit(set(), set(adjacency), set())
    unique = sorted(set(output))
    if len(unique) > MAX_CONSOLIDATED_RECURRENCE_SETS:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_CONSOLIDATED_RECURRENCE_SET_LIMIT_EXCEEDED"
        )
    return unique


def _derive(source: Mapping[str, Any]) -> dict[str, Any]:
    hypotheses = [deepcopy(dict(item)) for item in source["source_hypotheses"]]
    hypotheses.sort(key=_member_key)
    hypothesis_by_key = {_member_key(item): item for item in hypotheses}

    pairs = [deepcopy(dict(item)) for item in source["source_pairwise_alignment_evidence"]]
    pairs.sort(key=lambda item: str(item["pair_evidence_id"]))
    pair_by_members = {_pair_member_keys(item): item for item in pairs}

    triangles = [deepcopy(dict(item)) for item in source["recurrent_pattern_candidates"]]
    triangles.sort(key=lambda item: str(item["recurrent_pattern_candidate_id"]))

    triangle_member_keys: dict[str, tuple[str, ...]] = {
        str(item["recurrent_pattern_candidate_id"]): _triangle_member_keys(item)
        for item in triangles
    }
    eligible_keys = sorted({key for keys in triangle_member_keys.values() for key in keys})
    if len(eligible_keys) > MAX_CONSOLIDATION_SOURCE_NODES:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_CONSOLIDATION_SOURCE_NODE_LIMIT_EXCEEDED"
        )

    # HD8C never manufactures recurrence from pair-only evidence. Only hypotheses
    # already participating in at least one accepted HD8B complete triangle may be
    # consolidated further.
    adjacency: dict[str, set[str]] = {key: set() for key in eligible_keys}
    for pair in pairs:
        left_key, right_key = _pair_member_keys(pair)
        if (
            left_key in adjacency
            and right_key in adjacency
            and pair["pair_class"] in SUPPORTED_PAIR_CLASSES
        ):
            adjacency[left_key].add(right_key)
            adjacency[right_key].add(left_key)

    maximal_cliques = _enumerate_maximal_cliques(adjacency) if eligible_keys else []

    consolidated_sets: list[dict[str, Any]] = []
    member_to_sets: dict[str, list[str]] = defaultdict(list)
    triangle_to_sets: dict[str, list[str]] = defaultdict(list)

    for clique in maximal_cliques:
        member_keys = list(clique)
        episode_ids = [str(hypothesis_by_key[key]["source_episode_id"]) for key in member_keys]
        if len(set(episode_ids)) != len(member_keys):
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SAME_EPISODE_MEMBER_IN_COMPLETE_SET"
            )

        supporting_pairs: list[dict[str, Any]] = []
        for left_index, left_key in enumerate(member_keys):
            for right_key in member_keys[left_index + 1 :]:
                pair = pair_by_members.get(_pair_lookup_key(left_key, right_key))
                if pair is None or pair.get("pair_class") not in SUPPORTED_PAIR_CLASSES:
                    raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                        "HD8C_INTERNAL_COMPLETE_PAIR_SUPPORT_ERROR"
                    )
                supporting_pairs.append(pair)
        supporting_pairs.sort(key=lambda item: str(item["pair_evidence_id"]))
        pair_ids = [str(item["pair_evidence_id"]) for item in supporting_pairs]
        set_id = _set_id(member_keys, pair_ids)

        source_triangle_ids = sorted(
            triangle_id
            for triangle_id, triangle_keys in triangle_member_keys.items()
            if set(triangle_keys).issubset(set(member_keys))
        )
        if not source_triangle_ids:
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SET_WITHOUT_HD8B_TRIANGLE_SUPPORT"
            )

        members = [hypothesis_by_key[key] for key in member_keys]
        required_pair_count = len(member_keys) * (len(member_keys) - 1) // 2
        candidate = {
            "schema": HUMAN_DEMONSTRATION_CONSOLIDATED_RECURRENCE_SET_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
            "consolidated_recurrence_set_candidate_id": set_id,
            "member_hypotheses": [_member_ref(item) for item in members],
            "member_episode_ids": sorted(episode_ids),
            "member_count": len(member_keys),
            "distinct_episode_count": len(set(episode_ids)),
            "required_complete_pair_count": required_pair_count,
            "supporting_pair_evidence_ids": pair_ids,
            "supporting_pair_count": len(pair_ids),
            "complete_cross_episode_pair_support": len(pair_ids) == required_pair_count,
            "maximal_under_complete_pair_support": True,
            "transitive_inference_used": False,
            "connected_component_used_as_cluster_truth": False,
            "source_recurrent_pattern_candidate_ids": source_triangle_ids,
            "source_recurrent_pattern_candidate_count": len(source_triangle_ids),
            "consolidation_level": (
                "three_episode_maximal_recurrence_set"
                if len(member_keys) == 3
                else "multi_episode_maximal_complete_pair_recurrence_set"
            ),
            "generalized_support_envelope": _generalized_support_envelope(members, supporting_pairs),
            "membership_ambiguous": False,
            "alternative_consolidated_recurrence_set_candidate_ids": [],
            "semantic_pattern_truth_claimed": False,
            "semantic_identity_claimed": False,
            "semantic_label_inferred": False,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "semantic_precondition_inferred": False,
            "capability_boundary_inferred": False,
            "capability_granularity_inferred": False,
            "capability_candidate_formed": False,
            "promotion_eligible": False,
        }
        consolidated_sets.append(candidate)
        for key in member_keys:
            member_to_sets[key].append(set_id)
        for triangle_id in source_triangle_ids:
            triangle_to_sets[triangle_id].append(set_id)

    consolidated_sets.sort(key=lambda item: item["consolidated_recurrence_set_candidate_id"])
    set_by_id = {
        str(item["consolidated_recurrence_set_candidate_id"]): item
        for item in consolidated_sets
    }

    membership_ambiguities: list[dict[str, Any]] = []
    for member_key in sorted(member_to_sets):
        candidate_ids = sorted(set(member_to_sets[member_key]))
        if len(candidate_ids) <= 1:
            continue
        membership_ambiguities.append({
            "schema": HUMAN_DEMONSTRATION_RECURRENCE_SET_MEMBERSHIP_AMBIGUITY_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
            "member_hypothesis": _member_ref(hypothesis_by_key[member_key]),
            "plausible_consolidated_recurrence_set_candidate_ids": candidate_ids,
            "plausible_candidate_count": len(candidate_ids),
            "ambiguity_resolved": False,
            "semantic_identity_claimed": False,
        })
        for candidate_id in candidate_ids:
            candidate = set_by_id[candidate_id]
            candidate["membership_ambiguous"] = True
            candidate["alternative_consolidated_recurrence_set_candidate_ids"] = [
                value for value in candidate_ids if value != candidate_id
            ]

    triangle_ambiguities: list[dict[str, Any]] = []
    for triangle_id in sorted(triangle_to_sets):
        candidate_ids = sorted(set(triangle_to_sets[triangle_id]))
        if len(candidate_ids) <= 1:
            continue
        triangle_ambiguities.append({
            "schema": HUMAN_DEMONSTRATION_TRIANGLE_CONSOLIDATION_AMBIGUITY_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
            "source_recurrent_pattern_candidate_id": triangle_id,
            "containing_consolidated_recurrence_set_candidate_ids": candidate_ids,
            "containing_set_count": len(candidate_ids),
            "ambiguity_resolved": False,
            "semantic_identity_claimed": False,
        })

    # Preserve counterevidence whenever maximal recurrence sets overlap but cannot
    # be merged into one complete-pair set. The blocked union is evidence against
    # naive transitive/connected-component collapse.
    overlap_residuals: list[dict[str, Any]] = []
    overlap_residual_total_count = 0
    overlap_residual_digest = sha256()
    for left_index, left in enumerate(consolidated_sets):
        left_id = str(left["consolidated_recurrence_set_candidate_id"])
        left_keys = {_member_key(item) for item in left["member_hypotheses"]}
        for right in consolidated_sets[left_index + 1 :]:
            right_id = str(right["consolidated_recurrence_set_candidate_id"])
            right_keys = {_member_key(item) for item in right["member_hypotheses"]}
            overlap = sorted(left_keys & right_keys)
            if not overlap:
                continue
            union = sorted(left_keys | right_keys)
            blocked: list[dict[str, Any]] = []
            for left_member_index, left_key in enumerate(union):
                left_episode = str(hypothesis_by_key[left_key]["source_episode_id"])
                for right_key in union[left_member_index + 1 :]:
                    right_episode = str(hypothesis_by_key[right_key]["source_episode_id"])
                    if left_episode == right_episode:
                        blocked.append({
                            "left_member": _member_ref(hypothesis_by_key[left_key]),
                            "right_member": _member_ref(hypothesis_by_key[right_key]),
                            "blocking_reason": "same_episode_distinct_hypotheses",
                            "pair_evidence_id": None,
                            "pair_class": None,
                        })
                        continue
                    pair = pair_by_members.get(_pair_lookup_key(left_key, right_key))
                    if pair is None or pair.get("pair_class") not in SUPPORTED_PAIR_CLASSES:
                        blocked.append({
                            "left_member": _member_ref(hypothesis_by_key[left_key]),
                            "right_member": _member_ref(hypothesis_by_key[right_key]),
                            "blocking_reason": (
                                "pair_evidence_missing" if pair is None else "pair_incompatible"
                            ),
                            "pair_evidence_id": None if pair is None else str(pair["pair_evidence_id"]),
                            "pair_class": None if pair is None else str(pair["pair_class"]),
                        })
            if not blocked:
                raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                    "HD8C_OVERLAPPING_MAXIMAL_SETS_SHOULD_HAVE_MERGED"
                )
            residual = {
                "schema": HUMAN_DEMONSTRATION_RECURRENCE_SET_OVERLAP_RESIDUAL_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
                "overlap_residual_id": _overlap_id(left_id, right_id, overlap),
                "left_consolidated_recurrence_set_candidate_id": left_id,
                "right_consolidated_recurrence_set_candidate_id": right_id,
                "overlap_member_hypotheses": [
                    _member_ref(hypothesis_by_key[key]) for key in overlap
                ],
                "overlap_member_count": len(overlap),
                "union_member_count": len(union),
                "blocking_cross_member_relations": blocked,
                "blocking_relation_count": len(blocked),
                "union_complete_pair_support": False,
                "sets_merged": False,
                "transitive_or_overlap_identity_collapse_rejected": True,
                "semantic_identity_claimed": False,
            }
            overlap_residual_total_count += 1
            overlap_residual_digest.update(_canonical_json(residual))
            overlap_residual_digest.update(b"\n")
            if len(overlap_residuals) < MAX_NON_MERGEABLE_OVERLAP_RESIDUALS:
                overlap_residuals.append(residual)
    overlap_residuals.sort(key=lambda item: item["overlap_residual_id"])
    overlap_residuals_truncated = overlap_residual_total_count > len(overlap_residuals)

    source_refs = {
        "source_hd8b_projection_hash": str(source["projection_hash"]),
        "source_hd8b_schema": str(source["schema"]),
        "source_hd8b_contract": str(source["contract"]),
        "source_episode_refs": deepcopy(list(source["source_episode_refs"])),
        "source_hypotheses": hypotheses,
        "source_pairwise_alignment_evidence": pairs,
        "source_recurrent_pattern_candidates": triangles,
        "source_recurrent_pattern_candidate_count": int(source["recurrent_pattern_candidate_count"]),
        "source_recurrent_pattern_membership_ambiguities": deepcopy(
            list(source["recurrent_pattern_membership_ambiguities"])
        ),
        "source_recurrent_pattern_membership_ambiguity_count": int(
            source["recurrent_pattern_membership_ambiguity_count"]
        ),
    }

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
        **source_refs,
        "consolidated_recurrence_set_candidates": consolidated_sets,
        "consolidated_recurrence_set_candidate_count": len(consolidated_sets),
        "multi_episode_consolidated_recurrence_set_count": sum(
            1 for item in consolidated_sets if int(item["member_count"]) > 3
        ),
        "three_episode_maximal_recurrence_set_count": sum(
            1 for item in consolidated_sets if int(item["member_count"]) == 3
        ),
        "non_mergeable_overlap_residuals": overlap_residuals,
        "non_mergeable_overlap_residual_count": overlap_residual_total_count,
        "non_mergeable_overlap_residual_retained_count": len(overlap_residuals),
        "non_mergeable_overlap_residual_retention_limit": MAX_NON_MERGEABLE_OVERLAP_RESIDUALS,
        "non_mergeable_overlap_residuals_truncated": overlap_residuals_truncated,
        "non_mergeable_overlap_residual_stream_digest": (
            "sha256:" + overlap_residual_digest.hexdigest()
        ),
        "non_mergeable_overlap_counterevidence_reconstructable_from_source": True,
        "recurrence_set_membership_ambiguities": membership_ambiguities,
        "recurrence_set_membership_ambiguity_count": len(membership_ambiguities),
        "triangle_consolidation_ambiguities": triangle_ambiguities,
        "triangle_consolidation_ambiguity_count": len(triangle_ambiguities),
        "consolidated_pair_class_counts": dict(Counter(
            pair_class
            for candidate in consolidated_sets
            for pair_class, count in candidate["generalized_support_envelope"]["pair_class_counts"].items()
            for _ in range(int(count))
        )),
        "recurrence_consolidation_performed": True,
        "source_triangles_required_for_consolidation": True,
        "maximal_complete_pair_sets_only": True,
        "connected_components_are_clusters": False,
        "transitive_identity_collapse_performed": False,
        "proposal_only": True,
        "recurrence_verified": False,
        "semantic_pattern_truth_inferred": False,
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


def project_human_demonstration_cross_episode_recurrence_consolidation_evidence(
    source_hd8b_projection: Mapping[str, Any],
) -> dict[str, Any]:
    source = validate_human_demonstration_cross_episode_recurrent_pattern_evidence(
        source_hd8b_projection
    )
    return _derive(source)


def validate_human_demonstration_cross_episode_recurrence_consolidation_evidence(
    payload: Any,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_SCHEMA:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_CONTRACT_UNSUPPORTED"
        )
    if data.get("recurrence_consolidation_performed") is not True:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_CONSOLIDATION_NOT_PERFORMED"
        )
    if data.get("source_triangles_required_for_consolidation") is not True:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_SOURCE_TRIANGLE_FENCE_INVALID"
        )
    if data.get("maximal_complete_pair_sets_only") is not True:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_MAXIMAL_COMPLETE_PAIR_FENCE_INVALID"
        )
    if data.get("connected_components_are_clusters") is not False:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_CONNECTED_COMPONENT_CLUSTER_FENCE_VIOLATION"
        )
    if data.get("transitive_identity_collapse_performed") is not False or data.get("proposal_only") is not True:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_PROPOSAL_SCOPE_FENCE_INVALID"
        )

    false_fields = (
        "recurrence_verified",
        "semantic_pattern_truth_inferred",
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
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_AUTHORITY_FENCE_VIOLATION"
        )

    required_lists = (
        "source_episode_refs",
        "source_hypotheses",
        "source_pairwise_alignment_evidence",
        "source_recurrent_pattern_candidates",
        "source_recurrent_pattern_membership_ambiguities",
        "consolidated_recurrence_set_candidates",
        "non_mergeable_overlap_residuals",
        "recurrence_set_membership_ambiguities",
        "triangle_consolidation_ambiguities",
    )
    if any(not isinstance(data.get(key), list) for key in required_lists):
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_LISTS_REQUIRED"
        )
    if data.get("source_hd8b_schema") != HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_SCHEMA:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_SOURCE_HD8B_SCHEMA_INVALID"
        )
    if data.get("source_hd8b_contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_SOURCE_HD8B_CONTRACT_INVALID"
        )

    source = {
        "projection_hash": str(data.get("source_hd8b_projection_hash", "")),
        "schema": str(data.get("source_hd8b_schema", "")),
        "contract": str(data.get("source_hd8b_contract", "")),
        "source_episode_refs": deepcopy(data["source_episode_refs"]),
        "source_hypotheses": deepcopy(data["source_hypotheses"]),
        "source_pairwise_alignment_evidence": deepcopy(data["source_pairwise_alignment_evidence"]),
        "recurrent_pattern_candidates": deepcopy(data["source_recurrent_pattern_candidates"]),
        "recurrent_pattern_candidate_count": int(data.get("source_recurrent_pattern_candidate_count", -1)),
        "recurrent_pattern_membership_ambiguities": deepcopy(
            data["source_recurrent_pattern_membership_ambiguities"]
        ),
        "recurrent_pattern_membership_ambiguity_count": int(
            data.get("source_recurrent_pattern_membership_ambiguity_count", -1)
        ),
    }

    episode_ids = {
        str(item.get("source_episode_id", ""))
        for item in source["source_episode_refs"]
        if isinstance(item, Mapping)
    }
    if len(episode_ids) < 2 or "" in episode_ids:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_SOURCE_EPISODE_REFS_INVALID"
        )

    hypothesis_keys: set[str] = set()
    for item in source["source_hypotheses"]:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SOURCE_HYPOTHESIS_OBJECT_REQUIRED"
            )
        key = _member_key(item)
        if key in hypothesis_keys or str(item.get("source_episode_id", "")) not in episode_ids:
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SOURCE_HYPOTHESIS_IDENTITY_INVALID"
            )
        hypothesis_keys.add(key)

    pair_member_sets: set[tuple[str, str]] = set()
    for item in source["source_pairwise_alignment_evidence"]:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SOURCE_PAIR_OBJECT_REQUIRED"
            )
        if item.get("pair_class") not in {
            PAIR_CLASS_EXACT,
            PAIR_CLASS_COMPATIBLE,
            PAIR_CLASS_INCOMPATIBLE,
        }:
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SOURCE_PAIR_CLASS_INVALID"
            )
        member_keys = _pair_member_keys(item)
        if (
            member_keys[0] not in hypothesis_keys
            or member_keys[1] not in hypothesis_keys
            or member_keys in pair_member_sets
        ):
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SOURCE_PAIR_MEMBERS_INVALID"
            )
        pair_member_sets.add(member_keys)

    triangle_ids: set[str] = set()
    for item in source["recurrent_pattern_candidates"]:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SOURCE_TRIANGLE_OBJECT_REQUIRED"
            )
        triangle_id = str(item.get("recurrent_pattern_candidate_id", ""))
        member_keys = _triangle_member_keys(item)
        if (
            not triangle_id
            or triangle_id in triangle_ids
            or len(member_keys) != 3
            or any(key not in hypothesis_keys for key in member_keys)
            or item.get("complete_cross_episode_pair_support") is not True
        ):
            raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
                "HD8C_SOURCE_TRIANGLE_INVALID"
            )
        triangle_ids.add(triangle_id)

    expected = _derive(source)
    if str(data.get("projection_hash", "")) != expected["projection_hash"]:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_PROJECTION_HASH_INVALID"
        )
    if data != expected:
        raise HumanDemonstrationCrossEpisodeRecurrenceConsolidationError(
            "HD8C_PROJECTION_CONTENT_INVALID"
        )
    return data
