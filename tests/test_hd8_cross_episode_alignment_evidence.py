from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from automation_studio.human_demonstration_episode_evidence import (
    build_human_demonstration_episode,
    make_scene_anchor,
)
from automation_studio.human_demonstration_episode_segmentation import (
    project_human_demonstration_segments,
)
from automation_studio.human_demonstration_segment_transition_evidence import (
    project_human_demonstration_segment_transitions,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
    compute_visual_anchor_record_hash,
    validate_visual_anchor_record,
)
from automation_studio.human_demonstration_segment_visual_transition_evidence import (
    project_human_demonstration_segment_visual_transitions,
)
from automation_studio.human_demonstration_semantic_transition_hypothesis import (
    project_human_demonstration_semantic_transition_hypotheses,
)
from automation_studio import human_demonstration_cross_episode_alignment_evidence as hd8


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _write_png(path: Path, *, square: tuple[int, int, int, int], background, foreground) -> None:
    image = Image.new("RGB", (64, 48), background)
    ImageDraw.Draw(image).rectangle(square, fill=foreground)
    image.save(path, format="PNG")


def _build_independent_hd7_projection(
    tmp_path: Path,
    *,
    tag: str,
    square: tuple[int, int, int, int],
    background=(245, 245, 245),
    foreground=(20, 40, 220),
    duration_ms: int = 1000,
    key_down_ms: int = 100,
    key_up_ms: int = 140,
    stationary_mouse_samples: int = 0,
):
    root = tmp_path / tag
    root.mkdir(parents=True)
    before = root / "before.png"
    after = root / "after.png"
    Image.new("RGB", (64, 48), background).save(before, format="PNG")
    _write_png(after, square=square, background=background, foreground=foreground)

    anchors = [
        make_scene_anchor(
            sequence=0,
            offset_ms=0,
            phase="before",
            scene_state_id=f"scene.{tag}.before",
            scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []},
        ),
        make_scene_anchor(
            sequence=1,
            offset_ms=duration_ms,
            phase="after",
            scene_state_id=f"scene.{tag}.after",
            scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []},
        ),
    ]

    raw_events = []
    sequence = 0
    for index in range(stationary_mouse_samples):
        raw_events.append({
            "sequence": sequence,
            "offset_ms": 10 + index * 5,
            "device": "mouse",
            "action": "mouse_move",
            "control": "",
            "x": 5,
            "y": 5,
            "coordinate_space": "bound_client",
        })
        sequence += 1
    raw_events.extend([
        {
            "sequence": sequence,
            "offset_ms": key_down_ms,
            "device": "keyboard",
            "action": "key_down",
            "control": "VK_A",
        },
        {
            "sequence": sequence + 1,
            "offset_ms": key_up_ms,
            "device": "keyboard",
            "action": "key_up",
            "control": "VK_A",
        },
    ])

    episode = build_human_demonstration_episode(
        episode_id=f"hd8.fixture.{tag}",
        session_id=f"hd8.fixture.session.{tag}",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000 + len(tag) * 100,
        ended_at_ms=10_000 + len(tag) * 100 + duration_ms,
        environment_ref=f"fixture.environment.{tag}",
        window_binding_ref="fixture.window",
        input_events=raw_events,
        scene_anchors=anchors,
        artifact_hashes=[_sha(before), _sha(after)],
        recorded_at_ms=20_000 + len(tag) * 100,
    )

    visual_anchors = []
    for index, (scene, path) in enumerate(zip(anchors, (before, after))):
        visual_anchors.append({
            "anchor_sequence": index,
            "offset_ms": int(scene["offset_ms"]),
            "phase": str(scene["phase"]),
            "scene_state_id": str(scene["scene_state_id"]),
            "scene_state_hash": str(scene["scene_state_hash"]),
            "artifact_sha256": _sha(path),
            "artifact_relative_path": path.name,
            "artifact_byte_size": path.stat().st_size,
            "artifact_width": 64,
            "artifact_height": 48,
            "artifact_mime_type": "image/png",
            "artifact_role": "foreground_window",
            "source_artifact_id": f"fixture.visual.{tag}.{index}",
            "source_frame_manifest": {"frame_id": f"frame:{tag}:{index}"},
            "source_region_screen": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
            "source_region_frame": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
            "identity_fields_compared": ["frame_id"],
            "scene_visual_identity_proven": True,
        })
    visual_record = {
        "schema": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
        "source_episode_id": episode["episode_id"],
        "source_episode_content_hash": episode["content_hash"],
        "anchor_evidence": visual_anchors,
        "recorded_at_ms": 30_000 + len(tag) * 100,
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

    segmentation = project_human_demonstration_segments(episode)
    assert segmentation["candidate_count"] == 1
    transition = project_human_demonstration_segment_transitions(episode, segmentation)
    visual_transition = project_human_demonstration_segment_visual_transitions(
        episode,
        segmentation,
        transition,
        visual_record,
        visual_artifact_root=root,
    )
    projection = project_human_demonstration_semantic_transition_hypotheses(transition, visual_transition)
    assert projection["semantic_transition_hypothesis_count"] == 1
    return episode, projection


def test_hd8_exact_support_match_survives_independent_episode_timing_density_and_artifact_hashes(tmp_path: Path) -> None:
    episode_a, a = _build_independent_hd7_projection(
        tmp_path,
        tag="a",
        square=(8, 8, 22, 20),
        duration_ms=1000,
        key_down_ms=100,
        key_up_ms=140,
        stationary_mouse_samples=0,
        foreground=(20, 40, 220),
    )
    episode_b, b = _build_independent_hd7_projection(
        tmp_path,
        tag="bbbb",
        square=(8, 8, 22, 20),
        duration_ms=1450,
        key_down_ms=260,
        key_up_ms=335,
        stationary_mouse_samples=7,
        foreground=(220, 30, 60),
    )
    assert episode_a["content_hash"] != episode_b["content_hash"]
    assert len(episode_a["input_events"]) != len(episode_b["input_events"])
    assert episode_a["artifact_hashes"] != episode_b["artifact_hashes"]

    projection = hd8.project_human_demonstration_cross_episode_alignment_evidence([a, b])
    assert projection["source_episode_count"] == 2
    assert projection["pairwise_alignment_evidence_count"] == 1
    pair = projection["pairwise_alignment_evidence"][0]
    assert pair["pair_class"] == hd8.PAIR_CLASS_EXACT
    assert pair["comparison_facts"]["transition_support_signature_equal"] is True
    assert pair["comparison_facts"]["episode_identity_used_as_alignment_feature"] is False
    assert pair["comparison_facts"]["raw_event_sequences_used_as_alignment_feature"] is False
    assert pair["comparison_facts"]["raw_event_density_used_as_alignment_feature"] is False
    assert pair["comparison_facts"]["raw_timing_used_as_alignment_feature"] is False
    assert projection["alignment_candidate_count"] == 1


def test_hd8_forms_compatible_but_not_exact_pair_for_small_support_shape_variation(tmp_path: Path) -> None:
    _episode_a, a = _build_independent_hd7_projection(tmp_path, tag="left", square=(8, 8, 22, 20))
    _episode_b, b = _build_independent_hd7_projection(tmp_path, tag="shift", square=(10, 8, 24, 20))
    projection = hd8.project_human_demonstration_cross_episode_alignment_evidence([a, b])
    pair = projection["pairwise_alignment_evidence"][0]
    assert pair["comparison_facts"]["transition_support_signature_equal"] is False
    assert pair["comparison_facts"]["changed_support_tile_jaccard"] >= hd8.VISUAL_TILE_JACCARD_COMPATIBILITY_MIN
    assert pair["pair_class"] == hd8.PAIR_CLASS_COMPATIBLE
    assert projection["alignment_candidates"][0]["support_level"] == hd8.PAIR_CLASS_COMPATIBLE


def test_hd8_preserves_unmatched_hypotheses_instead_of_forcing_cluster_membership(tmp_path: Path) -> None:
    _episode_a, a = _build_independent_hd7_projection(tmp_path, tag="near", square=(4, 4, 16, 16))
    _episode_b, b = _build_independent_hd7_projection(tmp_path, tag="far", square=(46, 31, 62, 46))
    projection = hd8.project_human_demonstration_cross_episode_alignment_evidence([a, b])
    assert projection["pairwise_alignment_evidence"][0]["pair_class"] == hd8.PAIR_CLASS_INCOMPATIBLE
    assert projection["alignment_candidate_count"] == 0
    assert projection["unmatched_hypothesis_count"] == 2
    assert projection["unmatched_hypotheses"]


def test_hd8_preserves_ambiguous_membership_when_one_hypothesis_has_multiple_plausible_cross_episode_groups(tmp_path: Path) -> None:
    projections = [
        _build_independent_hd7_projection(
            tmp_path,
            tag=tag,
            square=(8, 8, 22, 20),
            duration_ms=duration,
            key_down_ms=down,
            key_up_ms=up,
            stationary_mouse_samples=samples,
            foreground=color,
        )[1]
        for tag, duration, down, up, samples, color in (
            ("one", 1000, 100, 140, 0, (20, 40, 220)),
            ("two-two", 1300, 180, 250, 3, (220, 30, 60)),
            ("three-three-three", 1600, 300, 390, 6, (30, 180, 80)),
        )
    ]
    projection = hd8.project_human_demonstration_cross_episode_alignment_evidence(projections)
    assert projection["alignment_candidate_count"] == 3
    assert projection["ambiguous_membership_count"] == 3
    assert all(item["plausible_candidate_count"] == 2 for item in projection["ambiguous_memberships"])
    assert all(item["ambiguity_resolved"] is False for item in projection["ambiguous_memberships"])
    assert all(item["membership_ambiguous"] is True for item in projection["alignment_candidates"])


def test_hd8_output_is_order_invariant_deterministic_and_tamper_evident(tmp_path: Path) -> None:
    _episode_a, a = _build_independent_hd7_projection(tmp_path, tag="order-a", square=(8, 8, 22, 20))
    _episode_b, b = _build_independent_hd7_projection(tmp_path, tag="order-bbbb", square=(10, 8, 24, 20))
    first = hd8.project_human_demonstration_cross_episode_alignment_evidence([a, b])
    second = hd8.project_human_demonstration_cross_episode_alignment_evidence([deepcopy(b), deepcopy(a)])
    assert first == second
    assert hd8.validate_human_demonstration_cross_episode_alignment_evidence(first) == first

    broken = deepcopy(first)
    broken["alignment_candidates"][0]["semantic_identity_claimed"] = True
    raw = dict(broken)
    raw.pop("projection_hash", None)
    broken["projection_hash"] = hd8._sha256(raw)
    with pytest.raises(hd8.HumanDemonstrationCrossEpisodeAlignmentError, match="HD8_CANDIDATE_AUTHORITY_FENCE_VIOLATION"):
        hd8.validate_human_demonstration_cross_episode_alignment_evidence(broken)


def test_hd8_rejects_reusing_same_episode_projection_as_fake_multi_episode_evidence(tmp_path: Path) -> None:
    _episode, projection = _build_independent_hd7_projection(tmp_path, tag="same", square=(8, 8, 22, 20))
    with pytest.raises(hd8.HumanDemonstrationCrossEpisodeAlignmentError, match="HD8_DUPLICATE_SOURCE_EPISODE_ID"):
        hd8.project_human_demonstration_cross_episode_alignment_evidence([projection, deepcopy(projection)])


def test_hd8_authority_fences_stop_before_semantics_causality_capability_or_execution(tmp_path: Path) -> None:
    _episode_a, a = _build_independent_hd7_projection(tmp_path, tag="fence-a", square=(8, 8, 22, 20))
    _episode_b, b = _build_independent_hd7_projection(tmp_path, tag="fence-bb", square=(8, 8, 22, 20))
    projection = hd8.project_human_demonstration_cross_episode_alignment_evidence([a, b])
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
    for key in false_fields:
        assert projection[key] is False
    assert projection["cross_episode_alignment_performed"] is True
    assert projection["proposal_only"] is True
    for candidate in projection["alignment_candidates"]:
        assert candidate["semantic_identity_claimed"] is False
        assert candidate["capability_boundary_inferred"] is False
        assert candidate["capability_candidate_formed"] is False


def test_hd8_module_has_no_registry_runtime_capture_input_or_model_authority_imports() -> None:
    source = Path(hd8.__file__).read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "learned_capability_registry",
        "learned_capability_semantic_contract",
        "ollama",
        "OpenAI",
        "SendInput",
        "pyautogui",
        "pynput",
        "SetWindowsHookEx",
        "capture_session",
        "FrameLease",
    )
    for token in forbidden:
        assert token not in source
    assert "proposal-only cross-Episode alignment evidence" in source
