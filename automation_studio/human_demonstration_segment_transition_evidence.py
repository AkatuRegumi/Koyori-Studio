from __future__ import annotations

"""HD4 read-only structural SceneState transition evidence over HD3 segments.

HD4 consumes one immutable HD1 HumanDemonstrationEpisode together with the exact
validated HD3 segmentation projection derived from that Episode.  For every HD3
SegmentCandidate it materializes a bounded, provenance-preserving description of
what SceneState structure was observed before/after the candidate bracket and on
adjacent fresh-anchor edges inside that bracket.

This is evidence, not causal attribution and not capability semantics.  HD4 does
not infer intent, effect meaning, preconditions, cleanup, capability identity,
Blueprints, Registry entries, RuntimePlans, or executable behavior.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping

from automation_studio.human_demonstration_episode_evidence import (
    validate_human_demonstration_episode,
)
from automation_studio.human_demonstration_episode_segmentation import (
    validate_human_demonstration_segmentation_projection,
)


HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_SCHEMA = "human_demonstration_segment_transition_evidence_projection_v0_2"
HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_CONTRACT = (
    "deterministic_readonly_structural_scenestate_transition_evidence_over_exact_hd1_episode_and_hd3_segments_"
    "bounded_path_value_fingerprints_adjacent_fresh_anchor_support_overlap_ambiguity_preserved_"
    "canonical_observation_transport_metadata_separated_from_state_bearing_structure_without_suppressing_raw_evidence_"
    "no_causal_attribution_no_capability_semantics_no_induction_no_registry_blueprint_runtime_or_input_authority_v0_2"
)
HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_ITEM_SCHEMA = "human_demonstration_segment_transition_evidence_v0_2"
MAX_CHANGED_PATHS = 128
MAX_SUPPORTING_EDGES = 128
MAX_INLINE_SCALAR_TEXT = 256
_SCALAR_TYPES = (str, int, float, bool, type(None))
_MISSING = object()

# Exact canonical SceneState envelope paths whose values necessarily change as a
# fresh observation is transported through the system.  These are not learned
# from the demonstration and are not matched by terminal field name: e.g. a
# domain fact such as ``facts.frame_id`` remains state-bearing evidence.
OBSERVATION_TRANSPORT_VOLATILE_SCENE_PATHS = frozenset({
    "observed_at_ms",
    "expires_at_ms",
    "frame_id",
    "perception.frame_manifest.captured_at_monotonic",
    "perception.frame_manifest.frame_age_ms",
    "perception.frame_manifest.frame_id",
    "perception.scene_projection.frame_id",
})
OBSERVATION_TRANSPORT_CLASSIFIER = "canonical_exact_scenestate_observation_envelope_paths_v0_1"



class HumanDemonstrationSegmentTransitionError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _leaf_delta_paths(left: Any, right: Any, *, limit: int = MAX_CHANGED_PATHS) -> list[str]:
    result: list[str] = []

    def visit(a: Any, b: Any, path: str) -> None:
        if len(result) >= limit:
            return
        if isinstance(a, Mapping) and isinstance(b, Mapping):
            for key in sorted(set(a) | set(b), key=str):
                child = f"{path}.{key}" if path else str(key)
                if key not in a or key not in b:
                    result.append(child)
                else:
                    visit(a[key], b[key], child)
                if len(result) >= limit:
                    return
            return
        if isinstance(a, list) and isinstance(b, list):
            if a != b:
                result.append(path or "$")
            return
        if a != b:
            result.append(path or "$")

    visit(left, right, "")
    return result[:limit]


def _path_value(root: Any, path: str) -> Any:
    if path == "$":
        return root
    current = root
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return _MISSING
        current = current[part]
    return current


def _value_fingerprint(value: Any) -> dict[str, Any]:
    if value is _MISSING:
        return {
            "present": False,
            "value_type": "missing",
            "value_hash": "",
            "inline_scalar": None,
            "inline_scalar_present": False,
        }
    payload: dict[str, Any] = {
        "present": True,
        "value_type": type(value).__name__,
        "value_hash": _sha256(value),
        "inline_scalar": None,
        "inline_scalar_present": False,
    }
    if isinstance(value, _SCALAR_TYPES):
        if not isinstance(value, str) or len(value) <= MAX_INLINE_SCALAR_TEXT:
            payload["inline_scalar"] = deepcopy(value)
            payload["inline_scalar_present"] = True
    if isinstance(value, Mapping):
        payload["container_size"] = len(value)
    elif isinstance(value, list):
        payload["container_size"] = len(value)
    return payload


def _path_evidence_role(path: str) -> str:
    return (
        "observation_transport_metadata"
        if path in OBSERVATION_TRANSPORT_VOLATILE_SCENE_PATHS
        else "state_bearing_structure"
    )


def _partition_changed_paths(paths: list[str]) -> tuple[list[str], list[str]]:
    transport = [path for path in paths if _path_evidence_role(path) == "observation_transport_metadata"]
    state_bearing = [path for path in paths if _path_evidence_role(path) == "state_bearing_structure"]
    return transport, state_bearing


def _path_change(path: str, before_state: Mapping[str, Any], after_state: Mapping[str, Any]) -> dict[str, Any]:
    before = _path_value(before_state, path)
    after = _path_value(after_state, path)
    before_fp = _value_fingerprint(before)
    after_fp = _value_fingerprint(after)
    if before is _MISSING:
        kind = "added"
    elif after is _MISSING:
        kind = "removed"
    else:
        kind = "modified"
    return {
        "scene_path": path,
        "change_kind": kind,
        "before": before_fp,
        "after": after_fp,
        "evidence_role": _path_evidence_role(path),
        "state_bearing_support_eligible": _path_evidence_role(path) == "state_bearing_structure",
        "semantic_operator_inferred": False,
        "effect_meaning_inferred": False,
    }


def _anchor_map(anchors: list[Mapping[str, Any]]) -> dict[int, Mapping[str, Any]]:
    result: dict[int, Mapping[str, Any]] = {}
    for anchor in anchors:
        sequence = int(anchor["sequence"])
        if sequence in result:
            raise HumanDemonstrationSegmentTransitionError("HD4_DUPLICATE_SCENE_ANCHOR_SEQUENCE")
        result[sequence] = anchor
    return result


def _supporting_edges(
    anchors: list[Mapping[str, Any]], *, from_sequence: int, to_sequence: int
) -> list[dict[str, Any]]:
    ordered = [anchor for anchor in anchors if from_sequence <= int(anchor["sequence"]) <= to_sequence]
    ordered.sort(key=lambda item: int(item["sequence"]))
    edges: list[dict[str, Any]] = []
    for left, right in zip(ordered, ordered[1:]):
        paths = _leaf_delta_paths(left.get("scene_state", {}), right.get("scene_state", {}))
        transport_paths, state_bearing_paths = _partition_changed_paths(paths)
        edges.append({
            "from_anchor_sequence": int(left["sequence"]),
            "to_anchor_sequence": int(right["sequence"]),
            "from_offset_ms": int(left["offset_ms"]),
            "to_offset_ms": int(right["offset_ms"]),
            "from_scene_state_hash": str(left["scene_state_hash"]),
            "to_scene_state_hash": str(right["scene_state_hash"]),
            "exact_hash_changed": str(left["scene_state_hash"]) != str(right["scene_state_hash"]),
            "changed_leaf_paths": paths,
            "changed_leaf_path_count_capped": len(paths),
            "observation_transport_changed_leaf_paths": transport_paths,
            "state_bearing_changed_leaf_paths": state_bearing_paths,
            "state_bearing_change_observed": bool(state_bearing_paths),
            "transport_only_change_observed": bool(paths) and not state_bearing_paths,
            "observation_transport_classifier": OBSERVATION_TRANSPORT_CLASSIFIER,
            "delta_semantics_inferred": False,
        })
        if len(edges) >= MAX_SUPPORTING_EDGES:
            break
    return edges


def _overlap_ids(candidate: Mapping[str, Any], candidates: list[Mapping[str, Any]]) -> list[str]:
    start = int(candidate["start_offset_ms"])
    end = int(candidate["end_offset_ms"])
    own_id = str(candidate["segment_candidate_id"])
    overlaps: list[str] = []
    for other in candidates:
        other_id = str(other["segment_candidate_id"])
        if other_id == own_id:
            continue
        other_start = int(other["start_offset_ms"])
        other_end = int(other["end_offset_ms"])
        if max(start, other_start) <= min(end, other_end):
            overlaps.append(other_id)
    return sorted(overlaps)


def project_human_demonstration_segment_transitions(
    episode: Mapping[str, Any], segmentation_projection: Mapping[str, Any]
) -> dict[str, Any]:
    data = validate_human_demonstration_episode(episode)
    segmentation = validate_human_demonstration_segmentation_projection(segmentation_projection)
    if str(segmentation["source_episode_id"]) != str(data["episode_id"]):
        raise HumanDemonstrationSegmentTransitionError("HD4_SOURCE_EPISODE_ID_MISMATCH")
    if str(segmentation["source_episode_content_hash"]) != str(data["content_hash"]):
        raise HumanDemonstrationSegmentTransitionError("HD4_SOURCE_EPISODE_HASH_MISMATCH")

    anchors = list(data["scene_anchors"])
    by_sequence = _anchor_map(anchors)
    candidates = [dict(item) for item in segmentation["segment_candidates"]]
    evidence: list[dict[str, Any]] = []

    for candidate in candidates:
        context = candidate.get("scene_context")
        if not isinstance(context, Mapping):
            raise HumanDemonstrationSegmentTransitionError("HD4_SEGMENT_SCENE_CONTEXT_REQUIRED")
        before_sequence = int(context["preceding_anchor_sequence"])
        after_sequence = int(context["following_anchor_sequence"])
        if before_sequence not in by_sequence or after_sequence not in by_sequence:
            raise HumanDemonstrationSegmentTransitionError("HD4_SEGMENT_SCENE_ANCHOR_REFERENCE_INVALID")
        before_anchor = by_sequence[before_sequence]
        after_anchor = by_sequence[after_sequence]
        before_state = before_anchor["scene_state"]
        after_state = after_anchor["scene_state"]
        changed_paths = _leaf_delta_paths(before_state, after_state)
        transport_changed_paths, state_bearing_changed_paths = _partition_changed_paths(changed_paths)
        path_changes = [_path_change(path, before_state, after_state) for path in changed_paths]
        edges = _supporting_edges(anchors, from_sequence=before_sequence, to_sequence=after_sequence)
        overlaps = _overlap_ids(candidate, candidates)
        semantic_payload = {
            "source_episode_content_hash": str(data["content_hash"]),
            "source_segmentation_projection_hash": str(segmentation["projection_hash"]),
            "segment_candidate_id": str(candidate["segment_candidate_id"]),
            "before_anchor_sequence": before_sequence,
            "after_anchor_sequence": after_sequence,
            "changed_paths": changed_paths,
            "transport_changed_paths": transport_changed_paths,
            "state_bearing_changed_paths": state_bearing_changed_paths,
            "supporting_edge_hashes": [
                _sha256({
                    "from": edge["from_scene_state_hash"],
                    "to": edge["to_scene_state_hash"],
                    "paths": edge["changed_leaf_paths"],
                })
                for edge in edges
            ],
            "contract": HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_CONTRACT,
        }
        item_id = f"hd4.transition.{_sha256(semantic_payload)[7:31]}"
        evidence.append({
            "schema": HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_ITEM_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_CONTRACT,
            "segment_transition_evidence_id": item_id,
            "source_episode_id": str(data["episode_id"]),
            "source_episode_content_hash": str(data["content_hash"]),
            "source_segmentation_projection_hash": str(segmentation["projection_hash"]),
            "segment_candidate_id": str(candidate["segment_candidate_id"]),
            "segment_candidate_kind": str(candidate["candidate_kind"]),
            "segment_atom_kinds": list(candidate.get("atom_kinds", [])),
            "raw_event_sequences": list(candidate["raw_event_sequences"]),
            "start_offset_ms": int(candidate["start_offset_ms"]),
            "end_offset_ms": int(candidate["end_offset_ms"]),
            "before_anchor_sequence": before_sequence,
            "after_anchor_sequence": after_sequence,
            "before_anchor_offset_ms": int(before_anchor["offset_ms"]),
            "after_anchor_offset_ms": int(after_anchor["offset_ms"]),
            "before_scene_state_id": str(before_anchor["scene_state_id"]),
            "after_scene_state_id": str(after_anchor["scene_state_id"]),
            "before_scene_state_hash": str(before_anchor["scene_state_hash"]),
            "after_scene_state_hash": str(after_anchor["scene_state_hash"]),
            "scene_transition_observed": bool(changed_paths),
            "changed_leaf_paths": changed_paths,
            "changed_leaf_path_count_capped": len(changed_paths),
            "observation_transport_changed_leaf_paths": transport_changed_paths,
            "state_bearing_changed_leaf_paths": state_bearing_changed_paths,
            "state_bearing_transition_observed": bool(state_bearing_changed_paths),
            "transport_only_transition_observed": bool(changed_paths) and not state_bearing_changed_paths,
            "transition_support_qualification": (
                "state_bearing_structure"
                if state_bearing_changed_paths
                else "observation_transport_only"
                if changed_paths
                else "no_structural_change"
            ),
            "observation_transport_classifier": OBSERVATION_TRANSPORT_CLASSIFIER,
            "path_changes": path_changes,
            "supporting_adjacent_fresh_anchor_edges": edges,
            "supporting_edge_count": len(edges),
            "overlapping_segment_candidate_ids": overlaps,
            "overlap_ambiguity_present": bool(overlaps),
            "structural_state_transition_evidence_only": True,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "semantic_precondition_inferred": False,
            "cleanup_semantics_inferred": False,
            "capability_candidate_formed": False,
            "capability_induction_performed": False,
            "promotion_performed": False,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "input_observed": False,
            "input_dispatched": False,
        })

    evidence.sort(key=lambda item: (
        int(item["start_offset_ms"]),
        int(item["end_offset_ms"]),
        str(item["segment_candidate_kind"]),
        str(item["segment_transition_evidence_id"]),
    ))
    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_CONTRACT,
        "source_episode_id": str(data["episode_id"]),
        "source_episode_content_hash": str(data["content_hash"]),
        "source_segmentation_projection_hash": str(segmentation["projection_hash"]),
        "segment_transition_evidence": evidence,
        "segment_transition_evidence_count": len(evidence),
        "segments_with_structural_change": sum(1 for item in evidence if item["scene_transition_observed"]),
        "segments_with_state_bearing_change": sum(1 for item in evidence if item["state_bearing_transition_observed"]),
        "segments_with_transport_only_change": sum(1 for item in evidence if item["transport_only_transition_observed"]),
        "segments_without_structural_change": sum(1 for item in evidence if not item["scene_transition_observed"]),
        "observation_transport_classifier": OBSERVATION_TRANSPORT_CLASSIFIER,
        "every_hd3_segment_has_transition_evidence": len(evidence) == len(candidates),
        "structural_state_transition_evidence_only": True,
        "causal_attribution_claimed": False,
        "semantic_effect_inferred": False,
        "semantic_precondition_inferred": False,
        "capability_candidate_formed": False,
        "capability_induction_performed": False,
        "promotion_performed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    return {
        **payload_without_hash,
        "projection_hash": _sha256(payload_without_hash),
    }


def validate_human_demonstration_segment_transition_projection(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_SCHEMA:
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_CONTRACT:
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_CONTRACT_UNSUPPORTED")
    false_fields = (
        "causal_attribution_claimed", "semantic_effect_inferred", "semantic_precondition_inferred",
        "capability_candidate_formed", "capability_induction_performed", "promotion_performed",
        "registry_mutated", "blueprint_materialized", "runtime_plan_constructed", "runner_invoked",
        "capture_owned", "input_observed", "input_dispatched",
    )
    if data.get("structural_state_transition_evidence_only") is not True or any(data.get(key) is not False for key in false_fields):
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_AUTHORITY_FENCE_VIOLATION")
    items = data.get("segment_transition_evidence")
    if not isinstance(items, list) or not items:
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_EVIDENCE_REQUIRED")
    if int(data.get("segment_transition_evidence_count", -1)) != len(items):
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_EVIDENCE_COUNT_MISMATCH")
    if data.get("every_hd3_segment_has_transition_evidence") is not True:
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SEGMENT_COVERAGE_INVALID")
    ids: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_EVIDENCE_OBJECT_REQUIRED")
        if item.get("schema") != HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_ITEM_SCHEMA:
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_ITEM_SCHEMA_UNSUPPORTED")
        item_id = str(item.get("segment_transition_evidence_id", ""))
        if not item_id or item_id in ids:
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_ITEM_ID_INVALID")
        ids.add(item_id)
        if item.get("structural_state_transition_evidence_only") is not True:
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_ITEM_EVIDENCE_FENCE_INVALID")
        for key in false_fields:
            if item.get(key) is not False:
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_ITEM_AUTHORITY_FENCE_VIOLATION")
        paths = item.get("changed_leaf_paths")
        changes = item.get("path_changes")
        if not isinstance(paths, list) or not isinstance(changes, list) or len(paths) != len(changes):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_PATH_EVIDENCE_INVALID")
        if int(item.get("changed_leaf_path_count_capped", -1)) != len(paths):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_PATH_COUNT_MISMATCH")
        if item.get("scene_transition_observed") is not bool(paths):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_OBSERVED_FLAG_MISMATCH")
        transport_paths = item.get("observation_transport_changed_leaf_paths")
        state_bearing_paths = item.get("state_bearing_changed_leaf_paths")
        if not isinstance(transport_paths, list) or not isinstance(state_bearing_paths, list):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORT_PARTITION_REQUIRED")
        expected_transport, expected_state_bearing = _partition_changed_paths([str(path) for path in paths])
        if transport_paths != expected_transport or state_bearing_paths != expected_state_bearing:
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORT_PARTITION_INVALID")
        if set(transport_paths) & set(state_bearing_paths) or set(transport_paths) | set(state_bearing_paths) != set(paths):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORT_PARTITION_COVERAGE_INVALID")
        if item.get("state_bearing_transition_observed") is not bool(state_bearing_paths):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_STATE_BEARING_FLAG_MISMATCH")
        if item.get("transport_only_transition_observed") is not (bool(paths) and not state_bearing_paths):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_TRANSPORT_ONLY_FLAG_MISMATCH")
        expected_qualification = (
            "state_bearing_structure" if state_bearing_paths else "observation_transport_only" if paths else "no_structural_change"
        )
        if item.get("transition_support_qualification") != expected_qualification:
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORT_QUALIFICATION_INVALID")
        if item.get("observation_transport_classifier") != OBSERVATION_TRANSPORT_CLASSIFIER:
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_TRANSPORT_CLASSIFIER_INVALID")
        for change in changes:
            if not isinstance(change, Mapping):
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_PATH_CHANGE_OBJECT_REQUIRED")
            path = str(change.get("scene_path", ""))
            if change.get("evidence_role") != _path_evidence_role(path):
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_PATH_ROLE_INVALID")
            if change.get("state_bearing_support_eligible") is not (_path_evidence_role(path) == "state_bearing_structure"):
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_PATH_SUPPORT_ELIGIBILITY_INVALID")
        edges = item.get("supporting_adjacent_fresh_anchor_edges")
        if not isinstance(edges, list) or int(item.get("supporting_edge_count", -1)) != len(edges):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORTING_EDGE_INVALID")
        for edge in edges:
            if not isinstance(edge, Mapping):
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORTING_EDGE_OBJECT_REQUIRED")
            edge_paths = edge.get("changed_leaf_paths")
            edge_transport = edge.get("observation_transport_changed_leaf_paths")
            edge_state_bearing = edge.get("state_bearing_changed_leaf_paths")
            if not isinstance(edge_paths, list) or not isinstance(edge_transport, list) or not isinstance(edge_state_bearing, list):
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORTING_EDGE_PARTITION_REQUIRED")
            expected_edge_transport, expected_edge_state = _partition_changed_paths([str(path) for path in edge_paths])
            if edge_transport != expected_edge_transport or edge_state_bearing != expected_edge_state:
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORTING_EDGE_PARTITION_INVALID")
            if edge.get("state_bearing_change_observed") is not bool(edge_state_bearing):
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORTING_EDGE_STATE_FLAG_INVALID")
            if edge.get("transport_only_change_observed") is not (bool(edge_paths) and not edge_state_bearing):
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORTING_EDGE_TRANSPORT_FLAG_INVALID")
            if edge.get("observation_transport_classifier") != OBSERVATION_TRANSPORT_CLASSIFIER:
                raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_SUPPORTING_EDGE_CLASSIFIER_INVALID")
        overlaps = item.get("overlapping_segment_candidate_ids")
        if not isinstance(overlaps, list) or overlaps != sorted(set(str(x) for x in overlaps)):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_OVERLAP_PROVENANCE_INVALID")
        if item.get("overlap_ambiguity_present") is not bool(overlaps):
            raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_OVERLAP_FLAG_MISMATCH")
    if data.get("observation_transport_classifier") != OBSERVATION_TRANSPORT_CLASSIFIER:
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_TOP_LEVEL_CLASSIFIER_INVALID")
    if int(data.get("segments_with_state_bearing_change", -1)) != sum(1 for item in items if item.get("state_bearing_transition_observed") is True):
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_STATE_BEARING_COUNT_MISMATCH")
    if int(data.get("segments_with_transport_only_change", -1)) != sum(1 for item in items if item.get("transport_only_transition_observed") is True):
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_TRANSPORT_ONLY_COUNT_MISMATCH")
    expected = _sha256({key: value for key, value in data.items() if key != "projection_hash"})
    if str(data.get("projection_hash", "")) != expected:
        raise HumanDemonstrationSegmentTransitionError("HD4_TRANSITION_PROJECTION_HASH_MISMATCH")
    return data
