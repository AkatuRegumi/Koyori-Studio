from __future__ import annotations

"""HD7 proposal-only semantic-transition hypothesis foundation.

HD7 consumes already-validated HD4 structural transition evidence and HD6 visual
transition evidence for the exact same supervised demonstration Episode.  It
forms bounded *anonymous* transition hypotheses only when there is state-bearing
structural support and/or pixel-change support.  The hypothesis says only that a
segment is associated with a potentially reusable transition pattern worth
cross-Episode comparison later.

HD7 does not name the transition, claim that the segment caused it, infer a
precondition/effect operator, form a Capability candidate, promote Registry
truth, capture pixels, observe/dispatch input, build Blueprint/RuntimePlan, or
invoke a Runner.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping

from automation_studio.human_demonstration_segment_transition_evidence import (
    validate_human_demonstration_segment_transition_projection,
)
from automation_studio.human_demonstration_segment_visual_transition_evidence import (
    validate_human_demonstration_segment_visual_transition_projection,
)


HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_SCHEMA = (
    "human_demonstration_semantic_transition_hypothesis_projection_v0_1"
)
HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_ITEM_SCHEMA = (
    "human_demonstration_semantic_transition_hypothesis_v0_1"
)
HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_INSUFFICIENT_SUPPORT_SCHEMA = (
    "human_demonstration_semantic_transition_insufficient_support_v0_1"
)
HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT = (
    "deterministic_readonly_single_episode_anonymous_transition_hypothesis_over_exact_hd4_state_support_"
    "and_hd6_pixel_support_normalized_signature_overlap_competition_and_complete_segment_accounting_"
    "proposal_only_no_semantic_label_no_causal_attribution_no_capability_induction_no_registry_blueprint_"
    "runtime_capture_or_input_authority_v0_1"
)

MAX_STATE_BEARING_PATHS = 128
MAX_VISUAL_SUPPORT_TILES = 256
MAX_COMPETING_SEGMENTS = 128


class HumanDemonstrationSemanticTransitionHypothesisError(RuntimeError):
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


def _segment_map(items: list[Mapping[str, Any]], *, duplicate_code: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for raw in items:
        item = dict(raw)
        segment_id = str(item.get("segment_candidate_id", ""))
        if not segment_id or segment_id in result:
            raise HumanDemonstrationSemanticTransitionHypothesisError(duplicate_code)
        result[segment_id] = item
    return result


def _normalized_bbox(item: Mapping[str, Any]) -> dict[str, float] | None:
    bbox = item.get("changed_bbox")
    before_size = item.get("before_size")
    if not isinstance(bbox, Mapping) or not isinstance(before_size, list) or len(before_size) != 2:
        return None
    width = int(before_size[0])
    height = int(before_size[1])
    if width <= 0 or height <= 0:
        return None
    return {
        "left": round(int(bbox["left"]) / width, 6),
        "top": round(int(bbox["top"]) / height, 6),
        "right": round(int(bbox["right"]) / width, 6),
        "bottom": round(int(bbox["bottom"]) / height, 6),
    }


def _state_support_shape(hd4_item: Mapping[str, Any]) -> list[dict[str, Any]]:
    eligible = set(str(path) for path in hd4_item.get("state_bearing_changed_leaf_paths", []))
    result: list[dict[str, Any]] = []
    for raw in hd4_item.get("path_changes", []):
        if not isinstance(raw, Mapping):
            continue
        path = str(raw.get("scene_path", ""))
        if path not in eligible:
            continue
        before = raw.get("before", {})
        after = raw.get("after", {})
        before_map = before if isinstance(before, Mapping) else {}
        after_map = after if isinstance(after, Mapping) else {}
        result.append({
            "scene_path": path,
            "change_kind": str(raw.get("change_kind", "")),
            "before_value_type": str(before_map.get("value_type", "")),
            "after_value_type": str(after_map.get("value_type", "")),
            "before_inline_scalar_present": bool(before_map.get("inline_scalar_present", False)),
            "before_inline_scalar": deepcopy(before_map.get("inline_scalar")) if before_map.get("inline_scalar_present") is True else None,
            "after_inline_scalar_present": bool(after_map.get("inline_scalar_present", False)),
            "after_inline_scalar": deepcopy(after_map.get("inline_scalar")) if after_map.get("inline_scalar_present") is True else None,
        })
        if len(result) >= MAX_STATE_BEARING_PATHS:
            break
    result.sort(key=lambda value: (value["scene_path"], value["change_kind"]))
    return result


def _visual_support_shape(hd6_item: Mapping[str, Any]) -> dict[str, Any]:
    tiles: list[list[int]] = []
    for raw in hd6_item.get("changed_support_tiles", []):
        if not isinstance(raw, Mapping):
            continue
        tiles.append([int(raw.get("column", -1)), int(raw.get("row", -1))])
        if len(tiles) >= MAX_VISUAL_SUPPORT_TILES:
            break
    tiles.sort()
    edge_count = int(hd6_item.get("supporting_visual_edge_count", 0))
    changed_edges = int(hd6_item.get("supporting_visual_edges_with_change", 0))
    return {
        "artifact_role": str(hd6_item.get("artifact_role", "")),
        "visual_change_qualification": str(hd6_item.get("visual_change_qualification", "")),
        "support_grid_columns": int(hd6_item.get("support_grid_columns", 0)),
        "support_grid_rows": int(hd6_item.get("support_grid_rows", 0)),
        "changed_support_tile_coordinates": tiles,
        "normalized_changed_bbox": _normalized_bbox(hd6_item),
        "changed_pixel_ratio": round(float(hd6_item.get("changed_pixel_ratio", 0.0)), 9),
        "supporting_visual_edge_count": edge_count,
        "supporting_visual_edges_with_change": changed_edges,
        "supporting_visual_edge_change_ratio": round(changed_edges / edge_count, 9) if edge_count > 0 else 0.0,
    }


def _support_signature_payload(
    *, support_kind: str, state_shape: list[dict[str, Any]], visual_shape: Mapping[str, Any]
) -> dict[str, Any]:
    # Keep the cross-Episode signature intentionally independent of Episode ids,
    # Segment ids, exact artifact hashes, raw event density, and exact changed-pixel count.
    # HD8 may use this bounded shape as one alignment feature, never as identity truth.
    return {
        "support_kind": support_kind,
        "state_bearing_shape": deepcopy(state_shape),
        "visual_shape": {
            "artifact_role": str(visual_shape.get("artifact_role", "")),
            "visual_change_qualification": str(visual_shape.get("visual_change_qualification", "")),
            "support_grid_columns": int(visual_shape.get("support_grid_columns", 0)),
            "support_grid_rows": int(visual_shape.get("support_grid_rows", 0)),
            "changed_support_tile_coordinates": deepcopy(list(visual_shape.get("changed_support_tile_coordinates", []))),
        },
    }


def _support_kind(*, state_supported: bool, visual_supported: bool) -> str:
    if state_supported and visual_supported:
        return "multimodal_transition_support"
    if state_supported:
        return "state_bearing_structure_only"
    if visual_supported:
        return "visual_pixel_transition_only"
    return "insufficient_transition_support"


def project_human_demonstration_semantic_transition_hypotheses(
    segment_transition_projection: Mapping[str, Any],
    segment_visual_transition_projection: Mapping[str, Any],
) -> dict[str, Any]:
    hd4 = validate_human_demonstration_segment_transition_projection(segment_transition_projection)
    hd6 = validate_human_demonstration_segment_visual_transition_projection(segment_visual_transition_projection)

    if str(hd4["source_episode_id"]) != str(hd6["source_episode_id"]):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_SOURCE_EPISODE_ID_MISMATCH")
    if str(hd4["source_episode_content_hash"]) != str(hd6["source_episode_content_hash"]):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_SOURCE_EPISODE_HASH_MISMATCH")
    if str(hd6["source_segment_transition_projection_hash"]) != str(hd4["projection_hash"]):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HD6_HD4_HASH_LINK_MISMATCH")

    hd4_by_segment = _segment_map(
        list(hd4["segment_transition_evidence"]), duplicate_code="HD7_DUPLICATE_HD4_SEGMENT_REFERENCE"
    )
    hd6_by_segment = _segment_map(
        list(hd6["segment_visual_transition_evidence"]), duplicate_code="HD7_DUPLICATE_HD6_SEGMENT_REFERENCE"
    )
    if set(hd4_by_segment) != set(hd6_by_segment):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HD4_HD6_SEGMENT_COVERAGE_MISMATCH")

    eligibility: dict[str, bool] = {}
    for segment_id in hd4_by_segment:
        hd4_item = hd4_by_segment[segment_id]
        hd6_item = hd6_by_segment[segment_id]
        state_supported = bool(hd4_item.get("state_bearing_transition_observed", False))
        # Geometry-only change is preserved by HD6 but is not enough for an
        # anonymous semantic-transition hypothesis until a later alignment stage.
        visual_supported = bool(hd6_item.get("pixel_change_observed", False))
        eligibility[segment_id] = state_supported or visual_supported

    hypotheses: list[dict[str, Any]] = []
    insufficient: list[dict[str, Any]] = []

    for segment_id in sorted(
        hd4_by_segment,
        key=lambda value: (
            int(hd4_by_segment[value].get("start_offset_ms", 0)),
            int(hd4_by_segment[value].get("end_offset_ms", 0)),
            str(hd4_by_segment[value].get("segment_candidate_kind", "")),
            value,
        ),
    ):
        hd4_item = hd4_by_segment[segment_id]
        hd6_item = hd6_by_segment[segment_id]
        state_supported = bool(hd4_item.get("state_bearing_transition_observed", False))
        visual_supported = bool(hd6_item.get("pixel_change_observed", False))
        kind = _support_kind(state_supported=state_supported, visual_supported=visual_supported)
        overlaps = sorted(set(str(value) for value in hd4_item.get("overlapping_segment_candidate_ids", [])))
        competing = [value for value in overlaps if eligibility.get(value, False)][:MAX_COMPETING_SEGMENTS]

        provenance = {
            "source_hd4_transition_evidence_id": str(hd4_item["segment_transition_evidence_id"]),
            "source_hd6_visual_transition_evidence_id": str(hd6_item["segment_visual_transition_evidence_id"]),
            "segment_candidate_id": segment_id,
            "segment_candidate_kind": str(hd4_item.get("segment_candidate_kind", "")),
            "segment_atom_kinds": list(hd4_item.get("segment_atom_kinds", [])),
            "raw_event_sequences": list(hd4_item.get("raw_event_sequences", [])),
            "start_offset_ms": int(hd4_item.get("start_offset_ms", 0)),
            "end_offset_ms": int(hd4_item.get("end_offset_ms", 0)),
            "before_anchor_sequence": int(hd4_item.get("before_anchor_sequence", 0)),
            "after_anchor_sequence": int(hd4_item.get("after_anchor_sequence", 0)),
            "overlapping_segment_candidate_ids": overlaps,
            "competing_supported_segment_candidate_ids": competing,
            "causal_ambiguity_present": bool(competing),
        }

        if not eligibility[segment_id]:
            reasons = ["no_state_bearing_structural_support", "no_pixel_change_support"]
            if bool(hd6_item.get("geometry_change_observed", False)):
                reasons.append("visual_geometry_only_requires_alignment")
            residual_payload = {
                "source_episode_content_hash": str(hd4["source_episode_content_hash"]),
                "segment_candidate_id": segment_id,
                "reasons": reasons,
                "contract": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT,
            }
            insufficient.append({
                "schema": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_INSUFFICIENT_SUPPORT_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT,
                "insufficient_support_id": f"hd7.insufficient.{_sha256(residual_payload)[7:31]}",
                **provenance,
                "support_kind": kind,
                "insufficient_support_reasons": reasons,
                "semantic_transition_hypothesis_formed": False,
                "semantic_label_inferred": False,
                "causal_attribution_claimed": False,
                "capability_candidate_formed": False,
            })
            continue

        state_shape = _state_support_shape(hd4_item)
        visual_shape = _visual_support_shape(hd6_item)
        signature_payload = _support_signature_payload(
            support_kind=kind,
            state_shape=state_shape,
            visual_shape=visual_shape,
        )
        signature_hash = _sha256(signature_payload)
        id_payload = {
            "source_episode_content_hash": str(hd4["source_episode_content_hash"]),
            "segment_candidate_id": segment_id,
            "transition_support_signature_hash": signature_hash,
            "contract": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT,
        }
        hypotheses.append({
            "schema": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_ITEM_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT,
            "semantic_transition_hypothesis_id": f"hd7.hypothesis.{_sha256(id_payload)[7:31]}",
            **provenance,
            "support_kind": kind,
            "state_bearing_support_observed": state_supported,
            "visual_pixel_support_observed": visual_supported,
            "state_bearing_support_shape": state_shape,
            "visual_support_shape": visual_shape,
            "transition_support_signature": signature_payload,
            "transition_support_signature_hash": signature_hash,
            "single_episode_support_only": True,
            "association_hypothesis_only": True,
            "semantic_transition_hypothesis_formed": True,
            "semantic_label": "",
            "semantic_label_inferred": False,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "semantic_precondition_inferred": False,
            "cleanup_semantics_inferred": False,
            "cross_episode_alignment_performed": False,
            "cross_episode_verified": False,
            "capability_candidate_formed": False,
            "capability_induction_performed": False,
            "promotion_eligible": False,
            "promotion_performed": False,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "second_capture_producer": False,
            "input_observed": False,
            "input_dispatched": False,
        })

    accounted = {item["segment_candidate_id"] for item in hypotheses} | {
        item["segment_candidate_id"] for item in insufficient
    }
    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT,
        "source_episode_id": str(hd4["source_episode_id"]),
        "source_episode_content_hash": str(hd4["source_episode_content_hash"]),
        "source_segment_transition_projection_hash": str(hd4["projection_hash"]),
        "source_segment_visual_transition_projection_hash": str(hd6["projection_hash"]),
        "semantic_transition_hypotheses": hypotheses,
        "semantic_transition_hypothesis_count": len(hypotheses),
        "insufficient_transition_support_segments": insufficient,
        "insufficient_transition_support_count": len(insufficient),
        "source_segment_count": len(hd4_by_segment),
        "every_source_segment_accounted_for_exactly_once": accounted == set(hd4_by_segment) and (
            len(hypotheses) + len(insufficient) == len(hd4_by_segment)
        ),
        "support_kind_counts": {
            key: sum(1 for item in hypotheses if item["support_kind"] == key)
            for key in (
                "multimodal_transition_support",
                "state_bearing_structure_only",
                "visual_pixel_transition_only",
            )
        },
        "single_episode_hypothesis_only": True,
        "anonymous_transition_hypothesis_only": True,
        "semantic_label_inferred": False,
        "causal_attribution_claimed": False,
        "semantic_effect_inferred": False,
        "semantic_precondition_inferred": False,
        "cleanup_semantics_inferred": False,
        "cross_episode_alignment_performed": False,
        "cross_episode_verified": False,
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


def validate_human_demonstration_semantic_transition_hypothesis_projection(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_SCHEMA:
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT:
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_CONTRACT_UNSUPPORTED")
    if data.get("single_episode_hypothesis_only") is not True or data.get("anonymous_transition_hypothesis_only") is not True:
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_SCOPE_FENCE_INVALID")
    false_fields = (
        "semantic_label_inferred", "causal_attribution_claimed", "semantic_effect_inferred",
        "semantic_precondition_inferred", "cleanup_semantics_inferred", "cross_episode_alignment_performed",
        "cross_episode_verified", "capability_candidate_formed", "capability_induction_performed",
        "promotion_performed", "registry_mutated", "blueprint_materialized", "runtime_plan_constructed",
        "runner_invoked", "capture_owned", "second_capture_producer", "input_observed", "input_dispatched",
    )
    if any(data.get(key) is not False for key in false_fields):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_AUTHORITY_FENCE_VIOLATION")

    hypotheses = data.get("semantic_transition_hypotheses")
    insufficient = data.get("insufficient_transition_support_segments")
    if not isinstance(hypotheses, list) or not isinstance(insufficient, list):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_LISTS_REQUIRED")
    if int(data.get("semantic_transition_hypothesis_count", -1)) != len(hypotheses):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_COUNT_MISMATCH")
    if int(data.get("insufficient_transition_support_count", -1)) != len(insufficient):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_INSUFFICIENT_SUPPORT_COUNT_MISMATCH")
    if int(data.get("source_segment_count", -1)) != len(hypotheses) + len(insufficient):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_SOURCE_SEGMENT_COUNT_MISMATCH")
    if data.get("every_source_segment_accounted_for_exactly_once") is not True:
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_SEGMENT_ACCOUNTING_FENCE_INVALID")

    hypothesis_ids: set[str] = set()
    segment_ids: set[str] = set()
    for item in hypotheses:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_ITEM_OBJECT_REQUIRED")
        if item.get("schema") != HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_ITEM_SCHEMA:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_ITEM_SCHEMA_UNSUPPORTED")
        if item.get("contract") != HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_ITEM_CONTRACT_UNSUPPORTED")
        hypothesis_id = str(item.get("semantic_transition_hypothesis_id", ""))
        segment_id = str(item.get("segment_candidate_id", ""))
        if not hypothesis_id or hypothesis_id in hypothesis_ids or not segment_id or segment_id in segment_ids:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_ITEM_ID_INVALID")
        hypothesis_ids.add(hypothesis_id)
        segment_ids.add(segment_id)
        if item.get("semantic_transition_hypothesis_formed") is not True or item.get("association_hypothesis_only") is not True:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_ITEM_SCOPE_INVALID")
        if str(item.get("semantic_label", "")) != "" or item.get("semantic_label_inferred") is not False:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_SEMANTIC_LABEL_FORBIDDEN")
        for key in false_fields:
            if item.get(key) is not False:
                raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_ITEM_AUTHORITY_FENCE_VIOLATION")
        state_supported = bool(item.get("state_bearing_support_observed", False))
        visual_supported = bool(item.get("visual_pixel_support_observed", False))
        expected_kind = _support_kind(state_supported=state_supported, visual_supported=visual_supported)
        if expected_kind == "insufficient_transition_support" or item.get("support_kind") != expected_kind:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_SUPPORT_KIND_INVALID")
        signature = item.get("transition_support_signature")
        if not isinstance(signature, Mapping) or _sha256(signature) != str(item.get("transition_support_signature_hash", "")):
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_SIGNATURE_INVALID")
        competitors = item.get("competing_supported_segment_candidate_ids")
        if not isinstance(competitors, list) or len(competitors) > MAX_COMPETING_SEGMENTS:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_COMPETITION_INVALID")
        if item.get("causal_ambiguity_present") is not bool(competitors):
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_CAUSAL_AMBIGUITY_FLAG_INVALID")

    insufficient_ids: set[str] = set()
    for item in insufficient:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_INSUFFICIENT_ITEM_OBJECT_REQUIRED")
        if item.get("schema") != HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_INSUFFICIENT_SUPPORT_SCHEMA:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_INSUFFICIENT_ITEM_SCHEMA_UNSUPPORTED")
        segment_id = str(item.get("segment_candidate_id", ""))
        residual_id = str(item.get("insufficient_support_id", ""))
        if not segment_id or segment_id in segment_ids or segment_id in insufficient_ids or not residual_id:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_INSUFFICIENT_ITEM_ID_INVALID")
        insufficient_ids.add(segment_id)
        if item.get("semantic_transition_hypothesis_formed") is not False:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_INSUFFICIENT_HYPOTHESIS_FLAG_INVALID")
        reasons = item.get("insufficient_support_reasons")
        if not isinstance(reasons, list) or not reasons:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_INSUFFICIENT_REASONS_REQUIRED")
        if item.get("support_kind") != "insufficient_transition_support":
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_INSUFFICIENT_SUPPORT_KIND_INVALID")
        if item.get("semantic_label_inferred") is not False or item.get("causal_attribution_claimed") is not False or item.get("capability_candidate_formed") is not False:
            raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_INSUFFICIENT_AUTHORITY_FENCE_VIOLATION")

    if len(segment_ids | insufficient_ids) != int(data["source_segment_count"]):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_SEGMENT_ACCOUNTING_MISMATCH")

    expected_counts = {
        key: sum(1 for item in hypotheses if item.get("support_kind") == key)
        for key in (
            "multimodal_transition_support",
            "state_bearing_structure_only",
            "visual_pixel_transition_only",
        )
    }
    if data.get("support_kind_counts") != expected_counts:
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_SUPPORT_KIND_COUNTS_INVALID")

    provided_hash = str(data.get("projection_hash", ""))
    without_hash = dict(data)
    without_hash.pop("projection_hash", None)
    if provided_hash != _sha256(without_hash):
        raise HumanDemonstrationSemanticTransitionHypothesisError("HD7_HYPOTHESIS_PROJECTION_HASH_INVALID")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_SCHEMA",
    "HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_ITEM_SCHEMA",
    "HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT",
    "HumanDemonstrationSemanticTransitionHypothesisError",
    "project_human_demonstration_semantic_transition_hypotheses",
    "validate_human_demonstration_semantic_transition_hypothesis_projection",
]
