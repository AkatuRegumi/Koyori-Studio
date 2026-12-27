from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from automation_studio.human_demonstration_episode_evidence import build_human_demonstration_episode, make_scene_anchor
from automation_studio.human_demonstration_episode_segmentation import project_human_demonstration_segments
from automation_studio.human_demonstration_segment_transition_evidence import project_human_demonstration_segment_transitions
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
from automation_studio import human_demonstration_cross_episode_alignment_evidence as hd8a
from automation_studio import human_demonstration_cross_episode_recurrent_pattern_evidence as hd8b


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _write_png(path: Path, *, square: tuple[int, int, int, int], background, foreground) -> None:
    image = Image.new("RGB", (64, 48), background)
    ImageDraw.Draw(image).rectangle(square, fill=foreground)
    image.save(path, format="PNG")


def _build_hd7(
    tmp_path: Path,
    *,
    tag: str,
    square: tuple[int, int, int, int],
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
    background = (245, 245, 245)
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
        {"sequence": sequence, "offset_ms": key_down_ms, "device": "keyboard", "action": "key_down", "control": "VK_A"},
        {"sequence": sequence + 1, "offset_ms": key_up_ms, "device": "keyboard", "action": "key_up", "control": "VK_A"},
    ])

    episode = build_human_demonstration_episode(
        episode_id=f"hd8b.fixture.{tag}",
        session_id=f"hd8b.fixture.session.{tag}",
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
        episode, segmentation, transition, visual_record, visual_artifact_root=root
    )
    hd7 = project_human_demonstration_semantic_transition_hypotheses(transition, visual_transition)
    assert hd7["semantic_transition_hypothesis_count"] == 1
    return episode, hd7


def _hd8a(tmp_path: Path, specs):
    projections = []
    episodes = []
    for spec in specs:
        episode, projection = _build_hd7(tmp_path, **spec)
        episodes.append(episode)
        projections.append(projection)
    return episodes, hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)


def test_hd8b_three_independent_exact_matches_form_first_higher_order_recurrence_candidate(tmp_path: Path) -> None:
    episodes, source = _hd8a(tmp_path, [
        {"tag": "one", "square": (8, 8, 22, 20), "duration_ms": 1000, "stationary_mouse_samples": 0, "foreground": (20, 40, 220)},
        {"tag": "two-two", "square": (8, 8, 22, 20), "duration_ms": 1350, "stationary_mouse_samples": 4, "foreground": (220, 30, 60)},
        {"tag": "three-three", "square": (8, 8, 22, 20), "duration_ms": 1650, "stationary_mouse_samples": 8, "foreground": (30, 180, 80)},
    ])
    assert len({item["content_hash"] for item in episodes}) == 3
    assert len({tuple(item["artifact_hashes"]) for item in episodes}) == 3

    projection = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(source)
    assert projection["recurrent_pattern_candidate_count"] == 1
    candidate = projection["recurrent_pattern_candidates"][0]
    assert candidate["member_count"] == 3
    assert candidate["distinct_episode_count"] == 3
    assert candidate["complete_cross_episode_pair_support"] is True
    assert candidate["transitive_inference_used"] is False
    assert candidate["generalized_support_envelope"]["all_transition_support_signatures_equal"] is True
    assert candidate["generalized_support_envelope"]["pair_class_counts"][hd8a.PAIR_CLASS_EXACT] == 3
    assert candidate["semantic_identity_claimed"] is False
    assert projection["pair_only_alignment_residual_count"] == 0


def test_hd8b_complete_compatible_triangle_forms_anonymous_generalized_support_envelope(tmp_path: Path) -> None:
    _episodes, source = _hd8a(tmp_path, [
        {"tag": "left", "square": (8, 8, 22, 20)},
        {"tag": "middle", "square": (10, 8, 24, 20)},
        {"tag": "right", "square": (12, 8, 26, 20)},
    ])
    assert source["pair_class_counts"][hd8a.PAIR_CLASS_COMPATIBLE] == 3
    projection = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(source)
    candidate = projection["recurrent_pattern_candidates"][0]
    envelope = candidate["generalized_support_envelope"]
    assert envelope["all_transition_support_signatures_equal"] is False
    assert envelope["pair_class_counts"][hd8a.PAIR_CLASS_COMPATIBLE] == 3
    assert 0.0 < envelope["changed_support_tile_consensus_fraction"] <= 1.0
    assert envelope["episode_identity_used_as_generalization_feature"] is False
    assert envelope["raw_event_density_used_as_generalization_feature"] is False
    assert envelope["artifact_identity_used_as_generalization_feature"] is False


def test_hd8b_rejects_transitive_chain_collapse_and_preserves_bridge_warning(tmp_path: Path) -> None:
    # A-B compatible, B-C compatible, A-C incompatible.
    _episodes, source = _hd8a(tmp_path, [
        {"tag": "chain-a", "square": (8, 8, 22, 20)},
        {"tag": "chain-b", "square": (10, 8, 24, 20)},
        {"tag": "chain-c", "square": (16, 8, 30, 20)},
    ])
    assert source["pair_class_counts"][hd8a.PAIR_CLASS_COMPATIBLE] == 2
    assert source["pair_class_counts"][hd8a.PAIR_CLASS_INCOMPATIBLE] == 1

    projection = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(source)
    assert projection["alignment_neighborhood_count"] == 1
    assert projection["alignment_neighborhoods"][0]["member_count"] == 3
    assert projection["alignment_neighborhoods"][0]["cluster_claimed"] is False
    assert projection["recurrent_pattern_candidate_count"] == 0
    assert projection["transitive_bridge_warning_count"] == 1
    warning = projection["transitive_bridge_warnings"][0]
    assert warning["outer_relation"] == "outer_pair_incompatible"
    assert warning["transitive_grouping_rejected"] is True
    assert projection["pair_only_alignment_residual_count"] == 2
    assert projection["transitive_identity_collapse_performed"] is False


def test_hd8b_two_episode_pair_support_remains_pair_only_residual_not_recurrence_truth(tmp_path: Path) -> None:
    _episodes, source = _hd8a(tmp_path, [
        {"tag": "pair-one", "square": (8, 8, 22, 20)},
        {"tag": "pair-two", "square": (8, 8, 22, 20)},
    ])
    projection = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(source)
    assert projection["recurrent_pattern_candidate_count"] == 0
    assert projection["pair_only_alignment_residual_count"] == 1
    assert projection["pair_only_alignment_residuals"][0]["higher_order_recurrence_supported"] is False
    assert projection["recurrence_verified"] is False


def test_hd8b_overlapping_complete_triangles_preserve_membership_ambiguity_instead_of_forcing_one_cluster(tmp_path: Path) -> None:
    _episodes, source = _hd8a(tmp_path, [
        {"tag": "e1", "square": (8, 8, 22, 20), "duration_ms": 1000},
        {"tag": "e22", "square": (8, 8, 22, 20), "duration_ms": 1200},
        {"tag": "e333", "square": (8, 8, 22, 20), "duration_ms": 1400},
        {"tag": "e4444", "square": (8, 8, 22, 20), "duration_ms": 1600},
    ])
    projection = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(source)
    assert projection["recurrent_pattern_candidate_count"] == 4
    assert projection["recurrent_pattern_membership_ambiguity_count"] == 4
    assert all(item["plausible_candidate_count"] == 3 for item in projection["recurrent_pattern_membership_ambiguities"])
    assert all(item["ambiguity_resolved"] is False for item in projection["recurrent_pattern_membership_ambiguities"])
    assert all(item["membership_ambiguous"] is True for item in projection["recurrent_pattern_candidates"])


def test_hd8b_is_order_invariant_deterministic_and_tamper_evident(tmp_path: Path) -> None:
    specs = [
        {"tag": "ord-a", "square": (8, 8, 22, 20)},
        {"tag": "ord-bb", "square": (10, 8, 24, 20)},
        {"tag": "ord-ccc", "square": (12, 8, 26, 20)},
    ]
    projections = [_build_hd7(tmp_path, **spec)[1] for spec in specs]
    source = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)
    reordered_source = hd8a.project_human_demonstration_cross_episode_alignment_evidence(list(reversed(projections)))
    assert source == reordered_source

    first = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(source)
    second = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(deepcopy(reordered_source))
    assert first == second
    assert hd8b.validate_human_demonstration_cross_episode_recurrent_pattern_evidence(first) == first

    broken = deepcopy(first)
    broken["recurrent_pattern_candidates"][0]["semantic_identity_claimed"] = True
    raw = dict(broken)
    raw.pop("projection_hash", None)
    broken["projection_hash"] = hd8b._sha256(raw)
    with pytest.raises(hd8b.HumanDemonstrationCrossEpisodeRecurrentPatternError):
        hd8b.validate_human_demonstration_cross_episode_recurrent_pattern_evidence(broken)


def test_hd8b_authority_fences_stop_before_semantics_causality_capability_or_execution(tmp_path: Path) -> None:
    _episodes, source = _hd8a(tmp_path, [
        {"tag": "f-a", "square": (8, 8, 22, 20)},
        {"tag": "f-bb", "square": (8, 8, 22, 20)},
        {"tag": "f-ccc", "square": (8, 8, 22, 20)},
    ])
    projection = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(source)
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
    assert all(projection[key] is False for key in false_fields)
    assert projection["higher_order_cross_episode_grouping_performed"] is True
    assert projection["proposal_only"] is True


def test_hd8b_module_has_no_registry_runtime_capture_input_or_model_authority_imports() -> None:
    source = Path(hd8b.__file__).read_text(encoding="utf-8")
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
    assert "connected chain is never collapsed transitively" in source
