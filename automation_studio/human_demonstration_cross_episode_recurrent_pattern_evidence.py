from __future__ import annotations

"""HD8B proposal-only higher-order cross-Episode recurrence evidence.

HD8B consumes one already-valid HD8A cross-Episode alignment projection. HD8A
proves only pairwise exact/compatible/incompatible evidence. HD8B adds the first
higher-order recurrence slice: an anonymous three-Episode recurrent-pattern
candidate exists only when all three cross-Episode hypothesis pairs are already
supported by HD8A.

A connected chain is never collapsed transitively. A-B and B-C support without
A-C support is emitted as a bridge warning, not as a three-member group. Pair-only
support that does not participate in a complete three-Episode triangle remains a
residual. Overlapping complete triangles remain explicit ambiguity.

The output is evidence/proposal only. It does not infer semantic identity, names,
causal attribution, capability boundaries/effects, Capability candidates, Registry
truth, Blueprint/RuntimePlan materialization, Runner authority, Capture authority,
or input authority.
"""

from collections import Counter, defaultdict, deque
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json
from typing import Any, Mapping

from automation_studio.human_demonstration_cross_episode_alignment_evidence import (
    HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT,
    PAIR_CLASS_COMPATIBLE,
    PAIR_CLASS_EXACT,
    PAIR_CLASS_INCOMPATIBLE,
    validate_human_demonstration_cross_episode_alignment_evidence,
)


HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_SCHEMA = (
    "human_demonstration_cross_episode_recurrent_pattern_evidence_projection_v0_1"
)
HUMAN_DEMONSTRATION_ALIGNMENT_NEIGHBORHOOD_SCHEMA = (
    "human_demonstration_alignment_neighborhood_v0_1"
)
HUMAN_DEMONSTRATION_RECURRENT_PATTERN_CANDIDATE_SCHEMA = (
    "human_demonstration_recurrent_transition_pattern_candidate_v0_1"
)
HUMAN_DEMONSTRATION_TRANSITIVE_BRIDGE_WARNING_SCHEMA = (
    "human_demonstration_transitive_alignment_bridge_warning_v0_1"
)
HUMAN_DEMONSTRATION_PAIR_ONLY_RESIDUAL_SCHEMA = (
    "human_demonstration_pair_only_alignment_residual_v0_1"
)
HUMAN_DEMONSTRATION_RECURRENT_PATTERN_AMBIGUITY_SCHEMA = (
    "human_demonstration_recurrent_pattern_membership_ambiguity_v0_1"
)
HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT = (
    "deterministic_readonly_hd8a_higher_order_three_episode_complete_pair_recurrence_evidence_"
    "connected_neighborhoods_are_not_clusters_no_transitive_identity_collapse_pair_only_residuals_"
    "and_bridge_warnings_preserved_anonymous_support_envelope_only_no_semantic_identity_or_label_"
    "no_causal_attribution_no_capability_boundary_candidate_registry_blueprint_runtime_capture_or_input_authority_v0_1"
)

SUPPORTED_PAIR_CLASSES = {PAIR_CLASS_EXACT, PAIR_CLASS_COMPATIBLE}
RECURRENT_PATTERN_MEMBER_COUNT = 3
MAX_RECURRENT_PATTERN_CANDIDATES = 4096
MAX_TRANSITIVE_BRIDGE_WARNINGS = 8192


class HumanDemonstrationCrossEpisodeRecurrentPatternError(RuntimeError):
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


def _tile_set(hypothesis: Mapping[str, Any]) -> set[tuple[int, int]]:
    visual = hypothesis.get("visual_support_shape")
    if not isinstance(visual, Mapping):
        return set()
    result: set[tuple[int, int]] = set()
    for raw in visual.get("changed_support_tile_coordinates", []):
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            result.add((int(raw[0]), int(raw[1])))
    return result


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


def _range(values: list[float]) -> dict[str, float]:
    if not values:
        return {"min": 0.0, "max": 0.0, "span": 0.0}
    minimum = round(min(values), 9)
    maximum = round(max(values), 9)
    return {"min": minimum, "max": maximum, "span": round(maximum - minimum, 9)}


def _generalized_support_envelope(members: list[Mapping[str, Any]], pairs: list[Mapping[str, Any]]) -> dict[str, Any]:
    support_kinds = sorted({str(item.get("support_kind", "")) for item in members})
    signature_hashes = sorted({str(item.get("transition_support_signature_hash", "")) for item in members})
    state_structures = [_state_structure(item) for item in members]
    state_consensus = state_structures[0] if state_structures and all(value == state_structures[0] for value in state_structures) else None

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
    edge_ratios = [round(float(_visual_value(item, "supporting_visual_edge_change_ratio", 0.0) or 0.0), 9) for item in members]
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
        "changed_support_tile_consensus_fraction": round(len(tile_intersection) / len(tile_union), 9) if tile_union else 1.0,
        "changed_pixel_ratio_range": _range(pixel_ratios),
        "supporting_visual_edge_change_ratio_range": _range(edge_ratios),
        "pair_class_counts": {
            PAIR_CLASS_EXACT: pair_classes.count(PAIR_CLASS_EXACT),
            PAIR_CLASS_COMPATIBLE: pair_classes.count(PAIR_CLASS_COMPATIBLE),
        },
        "source_causal_ambiguity_present_count": sum(1 for item in members if item.get("source_causal_ambiguity_present") is True),
        "episode_identity_used_as_generalization_feature": False,
        "segment_identity_used_as_generalization_feature": False,
        "raw_event_sequences_used_as_generalization_feature": False,
        "raw_event_density_used_as_generalization_feature": False,
        "raw_timing_used_as_generalization_feature": False,
        "artifact_identity_used_as_generalization_feature": False,
    }


def _neighborhood_id(member_keys: list[str]) -> str:
    return f"hd8b.neighborhood.{_sha256({'members': member_keys, 'contract': HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT})[7:31]}"


def _candidate_id(member_keys: list[str], pair_ids: list[str]) -> str:
    return f"hd8b.recurrence.{_sha256({'members': member_keys, 'pairs': pair_ids, 'contract': HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT})[7:31]}"


def _bridge_id(center_key: str, outer_keys: list[str], relation: str) -> str:
    return f"hd8b.bridge.{_sha256({'center': center_key, 'outer': outer_keys, 'relation': relation, 'contract': HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT})[7:31]}"


def _derive(source: Mapping[str, Any]) -> dict[str, Any]:
    hypotheses = [deepcopy(dict(item)) for item in source["source_hypotheses"]]
    hypotheses.sort(key=_member_key)
    hypothesis_by_key = {_member_key(item): item for item in hypotheses}

    pairs = [deepcopy(dict(item)) for item in source["pairwise_alignment_evidence"]]
    pairs.sort(key=lambda item: str(item["pair_evidence_id"]))
    pair_by_members = {_pair_member_keys(item): item for item in pairs}
    supported_pairs = [item for item in pairs if item["pair_class"] in SUPPORTED_PAIR_CLASSES]

    adjacency: dict[str, set[str]] = {key: set() for key in hypothesis_by_key}
    for pair in supported_pairs:
        left_key, right_key = _pair_member_keys(pair)
        adjacency[left_key].add(right_key)
        adjacency[right_key].add(left_key)

    neighborhoods: list[dict[str, Any]] = []
    visited: set[str] = set()
    for start in sorted(adjacency):
        if start in visited or not adjacency[start]:
            continue
        queue: deque[str] = deque([start])
        component: set[str] = set()
        while queue:
            key = queue.popleft()
            if key in component:
                continue
            component.add(key)
            for neighbor in sorted(adjacency[key]):
                if neighbor not in component:
                    queue.append(neighbor)
        visited.update(component)
        member_keys = sorted(component)
        component_pairs = [
            pair for pair in pairs
            if _pair_member_keys(pair)[0] in component and _pair_member_keys(pair)[1] in component
        ]
        supported_count = sum(1 for pair in component_pairs if pair["pair_class"] in SUPPORTED_PAIR_CLASSES)
        incompatible_count = sum(1 for pair in component_pairs if pair["pair_class"] == PAIR_CLASS_INCOMPATIBLE)
        episode_ids = sorted({str(hypothesis_by_key[key]["source_episode_id"]) for key in member_keys})
        neighborhoods.append({
            "schema": HUMAN_DEMONSTRATION_ALIGNMENT_NEIGHBORHOOD_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
            "alignment_neighborhood_id": _neighborhood_id(member_keys),
            "member_hypotheses": [_member_ref(hypothesis_by_key[key]) for key in member_keys],
            "member_count": len(member_keys),
            "member_episode_ids": episode_ids,
            "distinct_episode_count": len(episode_ids),
            "supported_pair_count": supported_count,
            "incompatible_cross_episode_pair_count": incompatible_count,
            "connected_by_supported_pair_evidence": True,
            "cluster_claimed": False,
            "semantic_identity_claimed": False,
        })
    neighborhoods.sort(key=lambda item: item["alignment_neighborhood_id"])

    recurrent_candidates: list[dict[str, Any]] = []
    triangle_pair_coverage: dict[str, list[str]] = defaultdict(list)
    membership_candidates: dict[str, list[str]] = defaultdict(list)

    # Enumerate only complete supported triangles. This is the deliberate HD8B
    # higher-order gate: three independent Episodes, every pair already supported.
    for left_key in sorted(adjacency):
        higher_neighbors = sorted(key for key in adjacency[left_key] if key > left_key)
        for middle_key, right_key in combinations(higher_neighbors, 2):
            if right_key not in adjacency[middle_key]:
                continue
            member_keys = [left_key, middle_key, right_key]
            episode_ids = [str(hypothesis_by_key[key]["source_episode_id"]) for key in member_keys]
            if len(set(episode_ids)) != RECURRENT_PATTERN_MEMBER_COUNT:
                continue
            member_pair_keys = [
                _pair_lookup_key(left_key, middle_key),
                _pair_lookup_key(left_key, right_key),
                _pair_lookup_key(middle_key, right_key),
            ]
            member_pairs = [pair_by_members[key] for key in member_pair_keys]
            if any(pair["pair_class"] not in SUPPORTED_PAIR_CLASSES for pair in member_pairs):
                raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_INTERNAL_TRIANGLE_SUPPORT_ERROR")
            pair_ids = sorted(str(pair["pair_evidence_id"]) for pair in member_pairs)
            candidate_id = _candidate_id(member_keys, pair_ids)
            members = [hypothesis_by_key[key] for key in member_keys]
            candidate = {
                "schema": HUMAN_DEMONSTRATION_RECURRENT_PATTERN_CANDIDATE_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
                "recurrent_pattern_candidate_id": candidate_id,
                "member_hypotheses": [_member_ref(item) for item in members],
                "member_episode_ids": sorted(episode_ids),
                "member_count": RECURRENT_PATTERN_MEMBER_COUNT,
                "distinct_episode_count": RECURRENT_PATTERN_MEMBER_COUNT,
                "supporting_pair_evidence_ids": pair_ids,
                "complete_cross_episode_pair_support": True,
                "transitive_inference_used": False,
                "recurrence_evidence_level": "three_episode_complete_pair_support",
                "generalized_support_envelope": _generalized_support_envelope(members, member_pairs),
                "membership_ambiguous": False,
                "alternative_recurrent_pattern_candidate_ids": [],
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
            recurrent_candidates.append(candidate)
            for pair_id in pair_ids:
                triangle_pair_coverage[pair_id].append(candidate_id)
            for key in member_keys:
                membership_candidates[key].append(candidate_id)
            if len(recurrent_candidates) > MAX_RECURRENT_PATTERN_CANDIDATES:
                raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_RECURRENT_PATTERN_CANDIDATE_LIMIT_EXCEEDED")

    recurrent_candidates.sort(key=lambda item: item["recurrent_pattern_candidate_id"])
    for candidate in recurrent_candidates:
        alternatives: set[str] = set()
        for member in candidate["member_hypotheses"]:
            alternatives.update(membership_candidates.get(_member_key(member), []))
        alternatives.discard(candidate["recurrent_pattern_candidate_id"])
        candidate["alternative_recurrent_pattern_candidate_ids"] = sorted(alternatives)
        candidate["membership_ambiguous"] = bool(alternatives)

    ambiguities: list[dict[str, Any]] = []
    for member_key, candidate_ids in sorted(membership_candidates.items()):
        unique_ids = sorted(set(candidate_ids))
        if len(unique_ids) <= 1:
            continue
        ambiguities.append({
            "schema": HUMAN_DEMONSTRATION_RECURRENT_PATTERN_AMBIGUITY_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
            "member": _member_ref(hypothesis_by_key[member_key]),
            "plausible_recurrent_pattern_candidate_ids": unique_ids,
            "plausible_candidate_count": len(unique_ids),
            "ambiguity_preserved": True,
            "ambiguity_resolved": False,
            "semantic_identity_claimed": False,
        })

    pair_only_residuals: list[dict[str, Any]] = []
    for pair in supported_pairs:
        pair_id = str(pair["pair_evidence_id"])
        if pair_id in triangle_pair_coverage:
            continue
        left_key, right_key = _pair_member_keys(pair)
        pair_only_residuals.append({
            "schema": HUMAN_DEMONSTRATION_PAIR_ONLY_RESIDUAL_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
            "source_pair_evidence_id": pair_id,
            "member_hypotheses": [_member_ref(hypothesis_by_key[left_key]), _member_ref(hypothesis_by_key[right_key])],
            "pair_class": str(pair["pair_class"]),
            "higher_order_recurrence_supported": False,
            "semantic_identity_claimed": False,
        })
    pair_only_residuals.sort(key=lambda item: item["source_pair_evidence_id"])

    bridge_warnings: list[dict[str, Any]] = []
    bridge_ids: set[str] = set()
    for center_key in sorted(adjacency):
        neighbors = sorted(adjacency[center_key])
        for left_key, right_key in combinations(neighbors, 2):
            outer_relation: str | None = None
            outer_pair_id: str | None = None
            if str(hypothesis_by_key[left_key]["source_episode_id"]) == str(hypothesis_by_key[right_key]["source_episode_id"]):
                outer_relation = "same_episode_uncompared_alternative"
            else:
                outer_pair = pair_by_members[_pair_lookup_key(left_key, right_key)]
                outer_pair_id = str(outer_pair["pair_evidence_id"])
                if outer_pair["pair_class"] == PAIR_CLASS_INCOMPATIBLE:
                    outer_relation = "outer_pair_incompatible"
            if outer_relation is None:
                continue
            outer_keys = sorted([left_key, right_key])
            bridge_id = _bridge_id(center_key, outer_keys, outer_relation)
            if bridge_id in bridge_ids:
                continue
            bridge_ids.add(bridge_id)
            left_pair = pair_by_members[_pair_lookup_key(center_key, left_key)]
            right_pair = pair_by_members[_pair_lookup_key(center_key, right_key)]
            bridge_warnings.append({
                "schema": HUMAN_DEMONSTRATION_TRANSITIVE_BRIDGE_WARNING_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
                "bridge_warning_id": bridge_id,
                "center_member": _member_ref(hypothesis_by_key[center_key]),
                "outer_members": [_member_ref(hypothesis_by_key[key]) for key in outer_keys],
                "supporting_pair_evidence_ids": sorted([
                    str(left_pair["pair_evidence_id"]),
                    str(right_pair["pair_evidence_id"]),
                ]),
                "outer_relation": outer_relation,
                "outer_pair_evidence_id": outer_pair_id,
                "transitive_grouping_rejected": True,
                "semantic_identity_claimed": False,
            })
            if len(bridge_warnings) > MAX_TRANSITIVE_BRIDGE_WARNINGS:
                raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_TRANSITIVE_BRIDGE_WARNING_LIMIT_EXCEEDED")
    bridge_warnings.sort(key=lambda item: item["bridge_warning_id"])

    source_refs = {
        "source_hd8a_projection_hash": str(source["projection_hash"]),
        "source_hd8a_schema": str(source["schema"]),
        "source_hd8a_contract": str(source["contract"]),
        "source_episode_refs": deepcopy(list(source["source_episode_refs"])),
        "source_hypotheses": hypotheses,
        "source_pairwise_alignment_evidence": pairs,
        "source_pair_class_counts": deepcopy(dict(source["pair_class_counts"])),
        "source_alignment_candidate_count": int(source["alignment_candidate_count"]),
        "source_ambiguous_membership_count": int(source["ambiguous_membership_count"]),
    }

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
        **source_refs,
        "alignment_neighborhoods": neighborhoods,
        "alignment_neighborhood_count": len(neighborhoods),
        "recurrent_pattern_candidates": recurrent_candidates,
        "recurrent_pattern_candidate_count": len(recurrent_candidates),
        "pair_only_alignment_residuals": pair_only_residuals,
        "pair_only_alignment_residual_count": len(pair_only_residuals),
        "transitive_bridge_warnings": bridge_warnings,
        "transitive_bridge_warning_count": len(bridge_warnings),
        "recurrent_pattern_membership_ambiguities": ambiguities,
        "recurrent_pattern_membership_ambiguity_count": len(ambiguities),
        "candidate_pair_class_counts": dict(Counter(
            pair_class
            for candidate in recurrent_candidates
            for pair_class, count in candidate["generalized_support_envelope"]["pair_class_counts"].items()
            for _ in range(int(count))
        )),
        "higher_order_cross_episode_grouping_performed": True,
        "three_episode_complete_pair_recurrence_only": True,
        "connected_neighborhoods_are_clusters": False,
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


def project_human_demonstration_cross_episode_recurrent_pattern_evidence(
    source_hd8a_projection: Mapping[str, Any],
) -> dict[str, Any]:
    source = validate_human_demonstration_cross_episode_alignment_evidence(source_hd8a_projection)
    return _derive(source)


def validate_human_demonstration_cross_episode_recurrent_pattern_evidence(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_SCHEMA:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_CONTRACT_UNSUPPORTED")
    if data.get("higher_order_cross_episode_grouping_performed") is not True:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_GROUPING_NOT_PERFORMED")
    if data.get("three_episode_complete_pair_recurrence_only") is not True:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_RECURRENCE_SCOPE_INVALID")
    if data.get("connected_neighborhoods_are_clusters") is not False:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_NEIGHBORHOOD_CLUSTER_FENCE_VIOLATION")
    if data.get("transitive_identity_collapse_performed") is not False or data.get("proposal_only") is not True:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_PROPOSAL_SCOPE_FENCE_INVALID")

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
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_AUTHORITY_FENCE_VIOLATION")

    required_lists = (
        "source_episode_refs",
        "source_hypotheses",
        "source_pairwise_alignment_evidence",
        "alignment_neighborhoods",
        "recurrent_pattern_candidates",
        "pair_only_alignment_residuals",
        "transitive_bridge_warnings",
        "recurrent_pattern_membership_ambiguities",
    )
    if any(not isinstance(data.get(key), list) for key in required_lists):
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_LISTS_REQUIRED")
    if data.get("source_hd8a_contract") != HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_SOURCE_HD8A_CONTRACT_INVALID")

    # Reconstruct a minimal already-validated HD8A-equivalent source snapshot only
    # for deterministic HD8B derivation. Upstream authenticity remains anchored by
    # source_hd8a_projection_hash/provenance from the validated creation boundary.
    source = {
        "projection_hash": str(data.get("source_hd8a_projection_hash", "")),
        "schema": str(data.get("source_hd8a_schema", "")),
        "contract": str(data.get("source_hd8a_contract", "")),
        "source_episode_refs": deepcopy(data["source_episode_refs"]),
        "source_hypotheses": deepcopy(data["source_hypotheses"]),
        "pairwise_alignment_evidence": deepcopy(data["source_pairwise_alignment_evidence"]),
        "pair_class_counts": deepcopy(data.get("source_pair_class_counts")),
        "alignment_candidate_count": int(data.get("source_alignment_candidate_count", -1)),
        "ambiguous_membership_count": int(data.get("source_ambiguous_membership_count", -1)),
    }

    # Basic source-snapshot fences needed by _derive. The full HD8A projection was
    # already validated before HD8B creation; here we reject malformed/tampered
    # snapshots and then compare every derived HD8B field deterministically.
    hypothesis_keys: set[str] = set()
    episode_ids = {str(item.get("source_episode_id", "")) for item in source["source_episode_refs"] if isinstance(item, Mapping)}
    if len(episode_ids) < 2 or "" in episode_ids:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_SOURCE_EPISODE_REFS_INVALID")
    for item in source["source_hypotheses"]:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_SOURCE_HYPOTHESIS_OBJECT_REQUIRED")
        key = _member_key(item)
        if key in hypothesis_keys or str(item.get("source_episode_id", "")) not in episode_ids:
            raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_SOURCE_HYPOTHESIS_IDENTITY_INVALID")
        hypothesis_keys.add(key)
    pair_member_sets: set[tuple[str, str]] = set()
    for item in source["pairwise_alignment_evidence"]:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_SOURCE_PAIR_OBJECT_REQUIRED")
        if item.get("pair_class") not in {PAIR_CLASS_EXACT, PAIR_CLASS_COMPATIBLE, PAIR_CLASS_INCOMPATIBLE}:
            raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_SOURCE_PAIR_CLASS_INVALID")
        member_keys = _pair_member_keys(item)
        if member_keys[0] not in hypothesis_keys or member_keys[1] not in hypothesis_keys or member_keys in pair_member_sets:
            raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_SOURCE_PAIR_MEMBERS_INVALID")
        pair_member_sets.add(member_keys)

    expected = _derive(source)
    expected_hash = expected["projection_hash"]
    if str(data.get("projection_hash", "")) != expected_hash:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_PROJECTION_HASH_INVALID")
    if data != expected:
        raise HumanDemonstrationCrossEpisodeRecurrentPatternError("HD8B_PROJECTION_CONTENT_INVALID")
    return data
