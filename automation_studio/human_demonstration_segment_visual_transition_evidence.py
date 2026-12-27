from __future__ import annotations

"""HD6 read-only visual transition evidence over supervised demonstration segments.

HD6 consumes one immutable HD1 Episode, its exact HD3 segmentation projection,
its exact HD4 structural-transition projection, and the matching HD5 durable
visual-anchor sidecar.  It compares only the already-committed visual artifacts
that bracket each segment and adjacent visual anchors inside that bracket.

Observed pixel change is evidence only.  It is not semantic state, causal effect,
object identity, capability truth, or execution authority.  HD6 never captures a
frame, observes input, dispatches input, builds a Blueprint/RuntimePlan, invokes a
Runner, mutates a Registry, or performs capability induction.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping

from PIL import Image, ImageChops, ImageStat

from automation_studio.human_demonstration_episode_evidence import (
    validate_human_demonstration_episode,
)
from automation_studio.human_demonstration_episode_segmentation import (
    validate_human_demonstration_segmentation_projection,
)
from automation_studio.human_demonstration_segment_transition_evidence import (
    validate_human_demonstration_segment_transition_projection,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (
    validate_visual_anchor_record,
)


HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_SCHEMA = (
    "human_demonstration_segment_visual_transition_evidence_projection_v0_1"
)
HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_ITEM_SCHEMA = (
    "human_demonstration_segment_visual_transition_evidence_v0_1"
)
HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT = (
    "deterministic_readonly_pixel_transition_evidence_over_exact_hd1_episode_hd3_segments_hd4_brackets_"
    "and_hd5_durable_visual_anchors_exact_artifact_hash_verification_bounded_grid_support_and_adjacent_edges_"
    "no_semantic_state_no_causal_attribution_no_object_identity_no_capability_induction_"
    "no_registry_blueprint_runtime_capture_or_input_authority_v0_1"
)

VISUAL_SUPPORT_GRID_COLUMNS = 16
VISUAL_SUPPORT_GRID_ROWS = 16
MAX_SUPPORT_TILES = VISUAL_SUPPORT_GRID_COLUMNS * VISUAL_SUPPORT_GRID_ROWS
MAX_SUPPORTING_VISUAL_EDGES = 128


class HumanDemonstrationSegmentVisualTransitionError(RuntimeError):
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


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _artifact_path(root: Path, relative_path: str) -> Path:
    base = root.expanduser().resolve(strict=False)
    candidate = (base / relative_path).resolve(strict=False)
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_ARTIFACT_PATH_ESCAPE") from exc
    return candidate


def _anchor_map(items: list[Mapping[str, Any]], *, key: str, duplicate_code: str) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for raw in items:
        item = dict(raw)
        sequence = int(item[key])
        if sequence in result:
            raise HumanDemonstrationSegmentVisualTransitionError(duplicate_code)
        result[sequence] = item
    return result


def _verified_image(
    *,
    root: Path,
    anchor: Mapping[str, Any],
    cache: dict[tuple[str, str], Image.Image],
) -> Image.Image:
    relative = str(anchor.get("artifact_relative_path", ""))
    expected_hash = str(anchor.get("artifact_sha256", ""))
    cache_key = (relative, expected_hash)
    if cache_key in cache:
        return cache[cache_key]
    path = _artifact_path(root, relative)
    if not path.exists() or not path.is_file():
        raise HumanDemonstrationSegmentVisualTransitionError(f"HD6_VISUAL_ARTIFACT_MISSING:{relative}")
    if _file_sha256(path) != expected_hash:
        raise HumanDemonstrationSegmentVisualTransitionError(f"HD6_VISUAL_ARTIFACT_HASH_MISMATCH:{relative}")
    try:
        with Image.open(path) as image:
            if str(image.format or "").upper() != "PNG":
                raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_ARTIFACT_NOT_PNG")
            rgb = image.convert("RGB").copy()
    except HumanDemonstrationSegmentVisualTransitionError:
        raise
    except Exception as exc:
        raise HumanDemonstrationSegmentVisualTransitionError(
            f"HD6_VISUAL_ARTIFACT_DECODE_FAILED:{relative}"
        ) from exc
    expected_size = (int(anchor["artifact_width"]), int(anchor["artifact_height"]))
    if rgb.size != expected_size:
        raise HumanDemonstrationSegmentVisualTransitionError(
            f"HD6_VISUAL_ARTIFACT_GEOMETRY_MISMATCH:{relative}:{rgb.size}!={expected_size}"
        )
    cache[cache_key] = rgb
    return rgb


def _mask_changed_pixel_count(mask: Image.Image) -> int:
    histogram = mask.histogram()
    return int(sum(histogram[1:]))


def _changed_support_tiles(mask: Image.Image, *, width: int, height: int) -> tuple[int, int, list[dict[str, Any]]]:
    columns = min(VISUAL_SUPPORT_GRID_COLUMNS, max(1, width))
    rows = min(VISUAL_SUPPORT_GRID_ROWS, max(1, height))
    tiles: list[dict[str, Any]] = []
    for row in range(rows):
        top = (row * height) // rows
        bottom = ((row + 1) * height) // rows
        for column in range(columns):
            left = (column * width) // columns
            right = ((column + 1) * width) // columns
            if right <= left or bottom <= top:
                continue
            crop = mask.crop((left, top, right, bottom))
            changed = _mask_changed_pixel_count(crop)
            if changed <= 0:
                continue
            pixels = (right - left) * (bottom - top)
            tiles.append({
                "column": column,
                "row": row,
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "width": right - left,
                "height": bottom - top,
                "changed_pixel_count": changed,
                "tile_pixel_count": pixels,
                "changed_pixel_ratio": round(changed / pixels, 9),
            })
            if len(tiles) >= MAX_SUPPORT_TILES:
                return columns, rows, tiles
    return columns, rows, tiles


def _pixel_transition(
    *,
    before_anchor: Mapping[str, Any],
    after_anchor: Mapping[str, Any],
    artifact_root: Path,
    image_cache: dict[tuple[str, str], Image.Image],
) -> dict[str, Any]:
    before_role = str(before_anchor.get("artifact_role", ""))
    after_role = str(after_anchor.get("artifact_role", ""))
    if not before_role or before_role != after_role:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_ARTIFACT_ROLE_MISMATCH")

    before = _verified_image(root=artifact_root, anchor=before_anchor, cache=image_cache)
    after = _verified_image(root=artifact_root, anchor=after_anchor, cache=image_cache)
    before_size = [int(before.width), int(before.height)]
    after_size = [int(after.width), int(after.height)]
    artifact_hash_changed = str(before_anchor["artifact_sha256"]) != str(after_anchor["artifact_sha256"])

    if before.size != after.size:
        return {
            "artifact_role": before_role,
            "before_size": before_size,
            "after_size": after_size,
            "artifact_hash_changed": artifact_hash_changed,
            "comparison_geometry_equal": False,
            "pixel_comparison_performed": False,
            "geometry_change_observed": True,
            "pixel_change_observed": False,
            "visual_change_observed": True,
            "changed_pixel_count": 0,
            "compared_pixel_count": 0,
            "changed_pixel_ratio": 0.0,
            "mean_absolute_channel_delta": [0.0, 0.0, 0.0],
            "changed_bbox": None,
            "support_grid_columns": 0,
            "support_grid_rows": 0,
            "changed_support_tiles": [],
            "changed_support_tile_count": 0,
            "visual_change_qualification": "visual_geometry_changed",
        }

    difference = ImageChops.difference(before, after)
    mask = difference.convert("L").point(lambda value: 255 if value else 0, mode="L")
    changed_pixels = _mask_changed_pixel_count(mask)
    compared_pixels = before.width * before.height
    bbox = mask.getbbox()
    stat = ImageStat.Stat(difference)
    mean_delta = [round(float(value), 6) for value in stat.mean[:3]]
    columns, rows, tiles = _changed_support_tiles(mask, width=before.width, height=before.height)
    changed = changed_pixels > 0
    return {
        "artifact_role": before_role,
        "before_size": before_size,
        "after_size": after_size,
        "artifact_hash_changed": artifact_hash_changed,
        "comparison_geometry_equal": True,
        "pixel_comparison_performed": True,
        "geometry_change_observed": False,
        "pixel_change_observed": changed,
        "visual_change_observed": changed,
        "changed_pixel_count": changed_pixels,
        "compared_pixel_count": compared_pixels,
        "changed_pixel_ratio": round(changed_pixels / compared_pixels, 9) if compared_pixels else 0.0,
        "mean_absolute_channel_delta": mean_delta,
        "changed_bbox": (
            {
                "left": int(bbox[0]),
                "top": int(bbox[1]),
                "right": int(bbox[2]),
                "bottom": int(bbox[3]),
                "width": int(bbox[2] - bbox[0]),
                "height": int(bbox[3] - bbox[1]),
            }
            if bbox is not None
            else None
        ),
        "support_grid_columns": columns,
        "support_grid_rows": rows,
        "changed_support_tiles": tiles,
        "changed_support_tile_count": len(tiles),
        "visual_change_qualification": "pixel_change_observed" if changed else "no_visual_change",
    }


def _edge_projection(
    *,
    from_anchor: Mapping[str, Any],
    to_anchor: Mapping[str, Any],
    artifact_root: Path,
    image_cache: dict[tuple[str, str], Image.Image],
) -> dict[str, Any]:
    delta = _pixel_transition(
        before_anchor=from_anchor,
        after_anchor=to_anchor,
        artifact_root=artifact_root,
        image_cache=image_cache,
    )
    return {
        "from_anchor_sequence": int(from_anchor["anchor_sequence"]),
        "to_anchor_sequence": int(to_anchor["anchor_sequence"]),
        "from_offset_ms": int(from_anchor["offset_ms"]),
        "to_offset_ms": int(to_anchor["offset_ms"]),
        "from_scene_state_hash": str(from_anchor["scene_state_hash"]),
        "to_scene_state_hash": str(to_anchor["scene_state_hash"]),
        "from_artifact_sha256": str(from_anchor["artifact_sha256"]),
        "to_artifact_sha256": str(to_anchor["artifact_sha256"]),
        **delta,
        "visual_delta_semantics_inferred": False,
        "causal_attribution_claimed": False,
    }


def _supporting_visual_edges(
    visual_by_sequence: Mapping[int, Mapping[str, Any]],
    *,
    from_sequence: int,
    to_sequence: int,
    artifact_root: Path,
    image_cache: dict[tuple[str, str], Image.Image],
    edge_cache: dict[tuple[int, int], dict[str, Any]],
) -> list[dict[str, Any]]:
    sequences = sorted(sequence for sequence in visual_by_sequence if from_sequence <= sequence <= to_sequence)
    edges: list[dict[str, Any]] = []
    for left_sequence, right_sequence in zip(sequences, sequences[1:]):
        key = (left_sequence, right_sequence)
        if key not in edge_cache:
            edge_cache[key] = _edge_projection(
                from_anchor=visual_by_sequence[left_sequence],
                to_anchor=visual_by_sequence[right_sequence],
                artifact_root=artifact_root,
                image_cache=image_cache,
            )
        edges.append(deepcopy(edge_cache[key]))
        if len(edges) >= MAX_SUPPORTING_VISUAL_EDGES:
            break
    return edges


def _validate_source_links(
    episode: Mapping[str, Any],
    segmentation: Mapping[str, Any],
    transition: Mapping[str, Any],
    visual: Mapping[str, Any],
) -> None:
    episode_id = str(episode["episode_id"])
    episode_hash = str(episode["content_hash"])
    if str(segmentation["source_episode_id"]) != episode_id or str(segmentation["source_episode_content_hash"]) != episode_hash:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_HD3_SOURCE_EPISODE_MISMATCH")
    if str(transition["source_episode_id"]) != episode_id or str(transition["source_episode_content_hash"]) != episode_hash:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_HD4_SOURCE_EPISODE_MISMATCH")
    if str(transition["source_segmentation_projection_hash"]) != str(segmentation["projection_hash"]):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_HD4_HD3_HASH_LINK_MISMATCH")
    if str(visual["source_episode_id"]) != episode_id or str(visual["source_episode_content_hash"]) != episode_hash:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_HD5_SOURCE_EPISODE_MISMATCH")


def project_human_demonstration_segment_visual_transitions(
    episode: Mapping[str, Any],
    segmentation_projection: Mapping[str, Any],
    segment_transition_projection: Mapping[str, Any],
    visual_anchor_record: Mapping[str, Any],
    *,
    visual_artifact_root: str | Path,
) -> dict[str, Any]:
    data = validate_human_demonstration_episode(episode)
    segmentation = validate_human_demonstration_segmentation_projection(segmentation_projection)
    transition = validate_human_demonstration_segment_transition_projection(segment_transition_projection)
    visual = validate_visual_anchor_record(visual_anchor_record)
    _validate_source_links(data, segmentation, transition, visual)

    scene_by_sequence = _anchor_map(
        list(data["scene_anchors"]), key="sequence", duplicate_code="HD6_DUPLICATE_SCENE_ANCHOR_SEQUENCE"
    )
    visual_by_sequence = _anchor_map(
        list(visual["anchor_evidence"]), key="anchor_sequence", duplicate_code="HD6_DUPLICATE_VISUAL_ANCHOR_SEQUENCE"
    )
    if set(scene_by_sequence) != set(visual_by_sequence):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_SCENE_VISUAL_ANCHOR_SEQUENCE_COVERAGE_MISMATCH")
    episode_artifact_hashes = set(str(value) for value in data.get("artifact_hashes", []))
    for sequence in sorted(scene_by_sequence):
        scene_anchor = scene_by_sequence[sequence]
        visual_anchor = visual_by_sequence[sequence]
        if int(scene_anchor["offset_ms"]) != int(visual_anchor["offset_ms"]):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_SCENE_VISUAL_ANCHOR_OFFSET_MISMATCH")
        if str(scene_anchor["scene_state_id"]) != str(visual_anchor["scene_state_id"]):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_SCENE_VISUAL_ANCHOR_ID_MISMATCH")
        if str(scene_anchor["scene_state_hash"]) != str(visual_anchor["scene_state_hash"]):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_SCENE_VISUAL_ANCHOR_HASH_MISMATCH")
        if str(visual_anchor["artifact_sha256"]) not in episode_artifact_hashes:
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_EPISODE_VISUAL_ARTIFACT_HASH_LINK_MISSING")

    hd4_by_segment: dict[str, dict[str, Any]] = {}
    for raw in transition["segment_transition_evidence"]:
        item = dict(raw)
        segment_id = str(item["segment_candidate_id"])
        if segment_id in hd4_by_segment:
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_DUPLICATE_HD4_SEGMENT_REFERENCE")
        hd4_by_segment[segment_id] = item
    hd3_ids = {str(item["segment_candidate_id"]) for item in segmentation["segment_candidates"]}
    if set(hd4_by_segment) != hd3_ids:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_HD4_SEGMENT_COVERAGE_MISMATCH")

    artifact_root = Path(visual_artifact_root).expanduser().resolve(strict=False)
    image_cache: dict[tuple[str, str], Image.Image] = {}
    edge_cache: dict[tuple[int, int], dict[str, Any]] = {}
    evidence: list[dict[str, Any]] = []

    for candidate in segmentation["segment_candidates"]:
        segment_id = str(candidate["segment_candidate_id"])
        hd4_item = hd4_by_segment[segment_id]
        before_sequence = int(hd4_item["before_anchor_sequence"])
        after_sequence = int(hd4_item["after_anchor_sequence"])
        if before_sequence not in visual_by_sequence or after_sequence not in visual_by_sequence:
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_SEGMENT_VISUAL_BRACKET_MISSING")
        before_visual = visual_by_sequence[before_sequence]
        after_visual = visual_by_sequence[after_sequence]
        if str(before_visual["scene_state_hash"]) != str(hd4_item["before_scene_state_hash"]):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_BEFORE_HD4_HD5_SCENE_HASH_MISMATCH")
        if str(after_visual["scene_state_hash"]) != str(hd4_item["after_scene_state_hash"]):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_AFTER_HD4_HD5_SCENE_HASH_MISMATCH")

        delta = _pixel_transition(
            before_anchor=before_visual,
            after_anchor=after_visual,
            artifact_root=artifact_root,
            image_cache=image_cache,
        )
        edges = _supporting_visual_edges(
            visual_by_sequence,
            from_sequence=before_sequence,
            to_sequence=after_sequence,
            artifact_root=artifact_root,
            image_cache=image_cache,
            edge_cache=edge_cache,
        )
        semantic_payload = {
            "source_episode_content_hash": str(data["content_hash"]),
            "source_segmentation_projection_hash": str(segmentation["projection_hash"]),
            "source_segment_transition_projection_hash": str(transition["projection_hash"]),
            "source_visual_anchor_record_hash": str(visual["content_hash"]),
            "segment_candidate_id": segment_id,
            "before_anchor_sequence": before_sequence,
            "after_anchor_sequence": after_sequence,
            "before_artifact_sha256": str(before_visual["artifact_sha256"]),
            "after_artifact_sha256": str(after_visual["artifact_sha256"]),
            "contract": HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT,
        }
        item_id = f"hd6.visual_transition.{_sha256(semantic_payload)[7:31]}"
        evidence.append({
            "schema": HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_ITEM_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT,
            "segment_visual_transition_evidence_id": item_id,
            "source_episode_id": str(data["episode_id"]),
            "source_episode_content_hash": str(data["content_hash"]),
            "source_segmentation_projection_hash": str(segmentation["projection_hash"]),
            "source_segment_transition_projection_hash": str(transition["projection_hash"]),
            "source_visual_anchor_record_hash": str(visual["content_hash"]),
            "source_hd4_transition_evidence_id": str(hd4_item["segment_transition_evidence_id"]),
            "segment_candidate_id": segment_id,
            "segment_candidate_kind": str(candidate["candidate_kind"]),
            "segment_atom_kinds": list(candidate.get("atom_kinds", [])),
            "raw_event_sequences": list(candidate["raw_event_sequences"]),
            "start_offset_ms": int(candidate["start_offset_ms"]),
            "end_offset_ms": int(candidate["end_offset_ms"]),
            "before_anchor_sequence": before_sequence,
            "after_anchor_sequence": after_sequence,
            "before_scene_state_hash": str(before_visual["scene_state_hash"]),
            "after_scene_state_hash": str(after_visual["scene_state_hash"]),
            "before_visual_artifact_sha256": str(before_visual["artifact_sha256"]),
            "after_visual_artifact_sha256": str(after_visual["artifact_sha256"]),
            "before_visual_artifact_relative_path": str(before_visual["artifact_relative_path"]),
            "after_visual_artifact_relative_path": str(after_visual["artifact_relative_path"]),
            "exact_hd1_hd4_hd5_anchor_link_proven": True,
            **delta,
            "supporting_adjacent_visual_edges": edges,
            "supporting_visual_edge_count": len(edges),
            "supporting_visual_edges_with_change": sum(1 for edge in edges if edge["visual_change_observed"]),
            "overlapping_segment_candidate_ids": list(hd4_item["overlapping_segment_candidate_ids"]),
            "overlap_ambiguity_present": bool(hd4_item["overlap_ambiguity_present"]),
            "visual_transition_evidence_only": True,
            "visual_pixels_are_semantic_state": False,
            "visual_region_is_object_identity": False,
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
            "second_capture_producer": False,
            "input_observed": False,
            "input_dispatched": False,
        })

    evidence.sort(key=lambda item: (
        int(item["start_offset_ms"]),
        int(item["end_offset_ms"]),
        str(item["segment_candidate_kind"]),
        str(item["segment_visual_transition_evidence_id"]),
    ))
    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT,
        "source_episode_id": str(data["episode_id"]),
        "source_episode_content_hash": str(data["content_hash"]),
        "source_segmentation_projection_hash": str(segmentation["projection_hash"]),
        "source_segment_transition_projection_hash": str(transition["projection_hash"]),
        "source_visual_anchor_record_hash": str(visual["content_hash"]),
        "segment_visual_transition_evidence": evidence,
        "segment_visual_transition_evidence_count": len(evidence),
        "segments_with_visual_change": sum(1 for item in evidence if item["visual_change_observed"]),
        "segments_without_visual_change": sum(1 for item in evidence if not item["visual_change_observed"]),
        "segments_with_pixel_change": sum(1 for item in evidence if item["pixel_change_observed"]),
        "segments_with_geometry_change": sum(1 for item in evidence if item["geometry_change_observed"]),
        "every_hd3_segment_has_visual_transition_evidence": len(evidence) == len(segmentation["segment_candidates"]),
        "exact_hd5_visual_anchor_coverage": len(visual_by_sequence) == len(scene_by_sequence),
        "visual_support_grid": {
            "columns": VISUAL_SUPPORT_GRID_COLUMNS,
            "rows": VISUAL_SUPPORT_GRID_ROWS,
            "meaning": "bounded_spatial_support_only_not_object_or_semantic_identity",
        },
        "visual_transition_evidence_only": True,
        "visual_pixels_are_semantic_state": False,
        "visual_region_is_object_identity": False,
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
        "second_capture_producer": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    return {**payload_without_hash, "projection_hash": _sha256(payload_without_hash)}


def _validate_delta(delta: Mapping[str, Any], *, prefix: str) -> None:
    geometry_equal = delta.get("comparison_geometry_equal")
    pixel_compared = delta.get("pixel_comparison_performed")
    geometry_changed = delta.get("geometry_change_observed")
    pixel_changed = delta.get("pixel_change_observed")
    visual_changed = delta.get("visual_change_observed")
    if not all(isinstance(value, bool) for value in (geometry_equal, pixel_compared, geometry_changed, pixel_changed, visual_changed)):
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_VISUAL_CHANGE_FLAGS_INVALID")
    if geometry_equal is not (not geometry_changed):
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_GEOMETRY_FLAGS_INCONSISTENT")
    if pixel_compared is not geometry_equal:
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_PIXEL_COMPARISON_FLAG_INCONSISTENT")
    if visual_changed is not (geometry_changed or pixel_changed):
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_VISUAL_CHANGE_FLAG_INCONSISTENT")
    qualification = str(delta.get("visual_change_qualification", ""))
    expected_qualification = (
        "visual_geometry_changed" if geometry_changed else "pixel_change_observed" if pixel_changed else "no_visual_change"
    )
    if qualification != expected_qualification:
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_VISUAL_CHANGE_QUALIFICATION_INVALID")
    tiles = delta.get("changed_support_tiles")
    if not isinstance(tiles, list) or len(tiles) > MAX_SUPPORT_TILES:
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_SUPPORT_TILES_INVALID")
    if int(delta.get("changed_support_tile_count", -1)) != len(tiles):
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_SUPPORT_TILE_COUNT_MISMATCH")
    if not geometry_equal and tiles:
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_GEOMETRY_CHANGE_TILES_FORBIDDEN")
    changed_pixels = int(delta.get("changed_pixel_count", -1))
    compared_pixels = int(delta.get("compared_pixel_count", -1))
    if changed_pixels < 0 or compared_pixels < 0 or changed_pixels > compared_pixels:
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_PIXEL_COUNTS_INVALID")
    if pixel_changed is not (changed_pixels > 0):
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_PIXEL_CHANGE_COUNT_FLAG_MISMATCH")
    if not geometry_equal and (changed_pixels != 0 or compared_pixels != 0):
        raise HumanDemonstrationSegmentVisualTransitionError(f"{prefix}_GEOMETRY_CHANGE_PIXEL_COUNTS_FORBIDDEN")


def validate_human_demonstration_segment_visual_transition_projection(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_SCHEMA:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_CONTRACT_UNSUPPORTED")
    if data.get("visual_transition_evidence_only") is not True:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_EVIDENCE_FENCE_INVALID")
    false_fields = (
        "visual_pixels_are_semantic_state", "visual_region_is_object_identity", "causal_attribution_claimed",
        "semantic_effect_inferred", "semantic_precondition_inferred", "capability_candidate_formed",
        "capability_induction_performed", "promotion_performed", "registry_mutated", "blueprint_materialized",
        "runtime_plan_constructed", "runner_invoked", "capture_owned", "second_capture_producer",
        "input_observed", "input_dispatched",
    )
    if any(data.get(key) is not False for key in false_fields):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_AUTHORITY_FENCE_VIOLATION")
    items = data.get("segment_visual_transition_evidence")
    if not isinstance(items, list) or not items:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_EVIDENCE_REQUIRED")
    if int(data.get("segment_visual_transition_evidence_count", -1)) != len(items):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_EVIDENCE_COUNT_MISMATCH")
    if data.get("every_hd3_segment_has_visual_transition_evidence") is not True:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_SEGMENT_COVERAGE_INVALID")
    if data.get("exact_hd5_visual_anchor_coverage") is not True:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_ANCHOR_COVERAGE_INVALID")

    ids: set[str] = set()
    segment_ids: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_ITEM_OBJECT_REQUIRED")
        if item.get("schema") != HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_ITEM_SCHEMA:
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_ITEM_SCHEMA_UNSUPPORTED")
        if item.get("contract") != HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT:
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_ITEM_CONTRACT_UNSUPPORTED")
        item_id = str(item.get("segment_visual_transition_evidence_id", ""))
        segment_id = str(item.get("segment_candidate_id", ""))
        if not item_id or item_id in ids or not segment_id or segment_id in segment_ids:
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_ITEM_ID_INVALID")
        ids.add(item_id)
        segment_ids.add(segment_id)
        if item.get("exact_hd1_hd4_hd5_anchor_link_proven") is not True or item.get("visual_transition_evidence_only") is not True:
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_ITEM_PROVENANCE_FENCE_INVALID")
        if any(item.get(key) is not False for key in false_fields):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_ITEM_AUTHORITY_FENCE_VIOLATION")
        _validate_delta(item, prefix="HD6_ITEM")
        edges = item.get("supporting_adjacent_visual_edges")
        if not isinstance(edges, list) or len(edges) > MAX_SUPPORTING_VISUAL_EDGES:
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_SUPPORTING_EDGES_INVALID")
        if int(item.get("supporting_visual_edge_count", -1)) != len(edges):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_SUPPORTING_EDGE_COUNT_MISMATCH")
        if int(item.get("supporting_visual_edges_with_change", -1)) != sum(1 for edge in edges if edge.get("visual_change_observed") is True):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_SUPPORTING_EDGE_CHANGE_COUNT_MISMATCH")
        for edge in edges:
            if not isinstance(edge, Mapping):
                raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_SUPPORTING_EDGE_OBJECT_REQUIRED")
            _validate_delta(edge, prefix="HD6_EDGE")
            if edge.get("visual_delta_semantics_inferred") is not False or edge.get("causal_attribution_claimed") is not False:
                raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_SUPPORTING_EDGE_SEMANTIC_FENCE_INVALID")
        overlaps = item.get("overlapping_segment_candidate_ids")
        if not isinstance(overlaps, list) or overlaps != sorted(set(str(value) for value in overlaps)):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_OVERLAP_PROVENANCE_INVALID")
        if item.get("overlap_ambiguity_present") is not bool(overlaps):
            raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_OVERLAP_FLAG_MISMATCH")

    if int(data.get("segments_with_visual_change", -1)) != sum(1 for item in items if item["visual_change_observed"]):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_CHANGED_COUNT_MISMATCH")
    if int(data.get("segments_without_visual_change", -1)) != sum(1 for item in items if not item["visual_change_observed"]):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_UNCHANGED_COUNT_MISMATCH")
    if int(data.get("segments_with_pixel_change", -1)) != sum(1 for item in items if item["pixel_change_observed"]):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_PIXEL_COUNT_MISMATCH")
    if int(data.get("segments_with_geometry_change", -1)) != sum(1 for item in items if item["geometry_change_observed"]):
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_GEOMETRY_COUNT_MISMATCH")
    expected_hash = _sha256({key: value for key, value in data.items() if key != "projection_hash"})
    if str(data.get("projection_hash", "")) != expected_hash:
        raise HumanDemonstrationSegmentVisualTransitionError("HD6_VISUAL_TRANSITION_PROJECTION_HASH_MISMATCH")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_SCHEMA",
    "HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_ITEM_SCHEMA",
    "HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT",
    "HumanDemonstrationSegmentVisualTransitionError",
    "project_human_demonstration_segment_visual_transitions",
    "validate_human_demonstration_segment_visual_transition_projection",
]
