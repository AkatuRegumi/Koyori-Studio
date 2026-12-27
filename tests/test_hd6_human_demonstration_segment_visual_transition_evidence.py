from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageDraw, PngImagePlugin
import pytest

import automation_studio.human_demonstration_episode_segmentation as hd3
import automation_studio.human_demonstration_segment_transition_evidence as hd4
import automation_studio.human_demonstration_segment_visual_transition_evidence as hd6
from automation_studio.human_demonstration_episode_evidence import (
    build_human_demonstration_episode,
    make_scene_anchor,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
    compute_visual_anchor_record_hash,
    validate_visual_anchor_record,
)


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _scene(sequence: int, offset_ms: int, phase: str, *, stage: str) -> dict:
    return make_scene_anchor(
        sequence=sequence,
        offset_ms=offset_ms,
        phase=phase,
        scene_state_id=f"scene.hd6.{sequence}",
        scene_state={
            "fresh": True,
            "facts": {"stage": stage},
            "entities": [],
        },
    )


def _write_png(path: Path, *, square: tuple[int, int, int, int] | None = None, size: tuple[int, int] = (64, 48), metadata: str = "") -> None:
    image = Image.new("RGB", size, (245, 245, 245))
    if square is not None:
        draw = ImageDraw.Draw(image)
        draw.rectangle(square, fill=(20, 40, 220))
    info = PngImagePlugin.PngInfo()
    if metadata:
        info.add_text("fixture", metadata)
    image.save(path, format="PNG", pnginfo=info)


def _fixture(tmp_path: Path, *, geometry_change: bool = False, metadata_only_hash_change: bool = False):
    root = tmp_path / "evidence"
    artifact_dir = root / "visual_anchor_artifacts"
    artifact_dir.mkdir(parents=True)
    paths = [artifact_dir / f"frame-{index}.png" for index in range(4)]
    _write_png(paths[0], metadata="a")
    _write_png(paths[1], square=(8, 8, 22, 20), metadata="b")
    if metadata_only_hash_change:
        _write_png(paths[2], square=(8, 8, 22, 20), metadata="different-png-metadata")
    else:
        _write_png(paths[2], square=(8, 8, 22, 20), metadata="b")
    _write_png(paths[3], square=(28, 16, 48, 36), size=(72, 48) if geometry_change else (64, 48), metadata="c")

    scene_anchors = [
        _scene(0, 0, "before", stage="idle"),
        _scene(1, 200, "during", stage="one"),
        _scene(2, 600, "during", stage="one"),
        _scene(3, 1_000, "after", stage="two"),
    ]
    artifact_hashes = [_sha(path) for path in paths]
    episode = build_human_demonstration_episode(
        episode_id="hd6.fixture",
        session_id="hd6.fixture.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000,
        ended_at_ms=11_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=[
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
            {"sequence": 2, "offset_ms": 700, "device": "mouse", "action": "mouse_down", "control": "left", "x": 20, "y": 20, "coordinate_space": "bound_client"},
            {"sequence": 3, "offset_ms": 740, "device": "mouse", "action": "mouse_up", "control": "left", "x": 20, "y": 20, "coordinate_space": "bound_client"},
        ],
        scene_anchors=scene_anchors,
        artifact_hashes=artifact_hashes,
        recorded_at_ms=12_000,
    )

    visual_anchors = []
    for index, (scene, path) in enumerate(zip(scene_anchors, paths)):
        with Image.open(path) as image:
            width, height = image.size
        visual_anchors.append({
            "anchor_sequence": index,
            "offset_ms": int(scene["offset_ms"]),
            "phase": str(scene["phase"]),
            "scene_state_id": str(scene["scene_state_id"]),
            "scene_state_hash": str(scene["scene_state_hash"]),
            "artifact_sha256": _sha(path),
            "artifact_relative_path": str(path.relative_to(root)).replace("\\", "/"),
            "artifact_byte_size": path.stat().st_size,
            "artifact_width": width,
            "artifact_height": height,
            "artifact_mime_type": "image/png",
            "artifact_role": "foreground_window",
            "source_artifact_id": f"fixture.visual.{index}",
            "source_frame_manifest": {"frame_id": f"frame:{index}"},
            "source_region_screen": {"left": 0, "top": 0, "right": width, "bottom": height, "width": width, "height": height},
            "source_region_frame": {"left": 0, "top": 0, "right": width, "bottom": height, "width": width, "height": height},
            "identity_fields_compared": ["frame_id"],
            "scene_visual_identity_proven": True,
        })
    visual_record = {
        "schema": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
        "source_episode_id": episode["episode_id"],
        "source_episode_content_hash": episode["content_hash"],
        "anchor_evidence": visual_anchors,
        "recorded_at_ms": 12_001,
        "visual_pixels_are_semantic_state": False,
        "causal_attribution_claimed": False,
        "capability_candidate_formed": False,
        "capability_induction_performed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "second_capture_producer": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    visual_record["content_hash"] = compute_visual_anchor_record_hash(visual_record)
    visual_record = validate_visual_anchor_record(visual_record)
    segmentation = hd3.project_human_demonstration_segments(episode)
    transition = hd4.project_human_demonstration_segment_transitions(episode, segmentation)
    projection = hd6.project_human_demonstration_segment_visual_transitions(
        episode,
        segmentation,
        transition,
        visual_record,
        visual_artifact_root=root,
    )
    return root, episode, segmentation, transition, visual_record, projection


def test_hd6_projects_one_visual_transition_evidence_item_per_hd3_segment(tmp_path: Path) -> None:
    _root, _episode, segmentation, _transition, _visual, projection = _fixture(tmp_path)
    assert projection["segment_visual_transition_evidence_count"] == segmentation["candidate_count"]
    assert projection["every_hd3_segment_has_visual_transition_evidence"] is True
    assert projection["exact_hd5_visual_anchor_coverage"] is True
    assert hd6.validate_human_demonstration_segment_visual_transition_projection(projection) == projection


def test_hd6_detects_real_pixel_change_and_bounded_spatial_support_without_semantics(tmp_path: Path) -> None:
    _root, _episode, _segmentation, _transition, _visual, projection = _fixture(tmp_path)
    changed = [item for item in projection["segment_visual_transition_evidence"] if item["pixel_change_observed"]]
    assert changed
    item = changed[0]
    assert item["changed_pixel_count"] > 0
    assert 0.0 < item["changed_pixel_ratio"] <= 1.0
    assert item["changed_bbox"] is not None
    assert 1 <= item["changed_support_tile_count"] <= 256
    assert item["visual_region_is_object_identity"] is False
    assert item["semantic_effect_inferred"] is False
    assert item["causal_attribution_claimed"] is False


def test_hd6_distinguishes_png_byte_hash_change_from_pixel_change(tmp_path: Path) -> None:
    _root, _episode, _segmentation, _transition, visual, _projection = _fixture(
        tmp_path, metadata_only_hash_change=True
    )
    # Directly compare the two anchors with equal RGB pixels but different PNG metadata/hashes.
    assert visual["anchor_evidence"][1]["artifact_sha256"] != visual["anchor_evidence"][2]["artifact_sha256"]
    root = tmp_path / "evidence"
    cache = {}
    delta = hd6._pixel_transition(
        before_anchor=visual["anchor_evidence"][1],
        after_anchor=visual["anchor_evidence"][2],
        artifact_root=root,
        image_cache=cache,
    )
    assert delta["artifact_hash_changed"] is True
    assert delta["pixel_change_observed"] is False
    assert delta["visual_change_observed"] is False
    assert delta["visual_change_qualification"] == "no_visual_change"


def test_hd6_geometry_change_is_preserved_without_top_left_pixel_alignment_claim(tmp_path: Path) -> None:
    _root, _episode, _segmentation, _transition, visual, _projection = _fixture(tmp_path, geometry_change=True)
    delta = hd6._pixel_transition(
        before_anchor=visual["anchor_evidence"][2],
        after_anchor=visual["anchor_evidence"][3],
        artifact_root=tmp_path / "evidence",
        image_cache={},
    )
    assert delta["comparison_geometry_equal"] is False
    assert delta["geometry_change_observed"] is True
    assert delta["visual_change_observed"] is True
    assert delta["pixel_comparison_performed"] is False
    assert delta["changed_support_tiles"] == []
    assert delta["visual_change_qualification"] == "visual_geometry_changed"


def test_hd6_preserves_hd4_overlap_and_adjacent_visual_edges(tmp_path: Path) -> None:
    _root, _episode, _segmentation, transition, _visual, projection = _fixture(tmp_path)
    by_segment = {item["segment_candidate_id"]: item for item in transition["segment_transition_evidence"]}
    for item in projection["segment_visual_transition_evidence"]:
        source = by_segment[item["segment_candidate_id"]]
        assert item["overlapping_segment_candidate_ids"] == source["overlapping_segment_candidate_ids"]
        assert item["overlap_ambiguity_present"] is source["overlap_ambiguity_present"]
        assert item["supporting_visual_edge_count"] == len(item["supporting_adjacent_visual_edges"])
        for edge in item["supporting_adjacent_visual_edges"]:
            assert edge["visual_delta_semantics_inferred"] is False
            assert edge["causal_attribution_claimed"] is False


def test_hd6_rejects_missing_or_tampered_durable_visual_artifact(tmp_path: Path) -> None:
    root, episode, segmentation, transition, visual, _projection = _fixture(tmp_path)
    first = visual["anchor_evidence"][0]
    path = root / first["artifact_relative_path"]
    path.write_bytes(b"tampered")
    with pytest.raises(hd6.HumanDemonstrationSegmentVisualTransitionError, match="HD6_VISUAL_ARTIFACT_HASH_MISMATCH"):
        hd6.project_human_demonstration_segment_visual_transitions(
            episode, segmentation, transition, visual, visual_artifact_root=root
        )


def test_hd6_rejects_hd5_sidecar_from_different_episode(tmp_path: Path) -> None:
    root, episode, segmentation, transition, visual, _projection = _fixture(tmp_path)
    broken = deepcopy(visual)
    broken["source_episode_id"] = "different.episode"
    broken["content_hash"] = compute_visual_anchor_record_hash(broken)
    with pytest.raises(hd6.HumanDemonstrationSegmentVisualTransitionError, match="HD6_HD5_SOURCE_EPISODE_MISMATCH"):
        hd6.project_human_demonstration_segment_visual_transitions(
            episode, segmentation, transition, broken, visual_artifact_root=root
        )


def test_hd6_projection_is_deterministic_and_tamper_evident(tmp_path: Path) -> None:
    root, episode, segmentation, transition, visual, projection = _fixture(tmp_path)
    second = hd6.project_human_demonstration_segment_visual_transitions(
        deepcopy(episode), deepcopy(segmentation), deepcopy(transition), deepcopy(visual), visual_artifact_root=root
    )
    assert projection == second
    broken = deepcopy(projection)
    broken["segment_visual_transition_evidence"][0]["changed_pixel_count"] += 1
    with pytest.raises(hd6.HumanDemonstrationSegmentVisualTransitionError):
        hd6.validate_human_demonstration_segment_visual_transition_projection(broken)


def test_hd6_authority_fences_remain_false(tmp_path: Path) -> None:
    _root, _episode, _segmentation, _transition, _visual, projection = _fixture(tmp_path)
    false_fields = (
        "visual_pixels_are_semantic_state", "visual_region_is_object_identity", "causal_attribution_claimed",
        "semantic_effect_inferred", "semantic_precondition_inferred", "capability_candidate_formed",
        "capability_induction_performed", "promotion_performed", "registry_mutated", "blueprint_materialized",
        "runtime_plan_constructed", "runner_invoked", "capture_owned", "second_capture_producer",
        "input_observed", "input_dispatched",
    )
    for key in false_fields:
        assert projection[key] is False
    for item in projection["segment_visual_transition_evidence"]:
        for key in false_fields:
            assert item[key] is False


def test_hd6_module_has_no_registry_runtime_capture_input_or_semantic_authority_imports() -> None:
    source = Path(hd6.__file__).read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "learned_capability_registry",
        "learned_capability_semantic_contract",
        "human_demonstration_recording_session",
        "SendInput",
        "pyautogui",
        "pynput",
        "SetWindowsHookEx",
        "FrameLease",
        "capture_session",
    )
    for token in forbidden:
        assert token not in source
    assert "Observed pixel change is evidence only." in source


def test_hd6_harness_resolves_timestamped_temporary_resident_visual_root(tmp_path: Path) -> None:
    from tools import hd6_human_demonstration_segment_visual_transition_evidence as tool

    run_root = tmp_path / "runs" / "latest" / "hd5_real_visual_anchor_evidence_smoke"
    timestamp_dir = run_root / "20260825-022511"
    timestamp_dir.mkdir(parents=True)
    root, episode, _segmentation, _transition, visual, _projection = _fixture(timestamp_dir)
    latest = run_root / "latest_report.json"
    latest.write_text("{}", encoding="utf-8")
    resolved = tool._resolve_visual_root(
        report_path=latest,
        report={"resident_mode": "temporary_isolated_resident"},
        record=visual,
        explicit_root=None,
    )
    assert resolved == root.resolve(strict=False)
