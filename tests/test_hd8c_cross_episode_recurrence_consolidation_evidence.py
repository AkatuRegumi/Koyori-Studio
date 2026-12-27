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
from automation_studio import human_demonstration_cross_episode_alignment_evidence as hd8a
from automation_studio import human_demonstration_cross_episode_recurrent_pattern_evidence as hd8b
from automation_studio import human_demonstration_cross_episode_recurrence_consolidation_evidence as hd8c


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
        {
            "sequence": sequence,
            "offset_ms": 100,
            "device": "keyboard",
            "action": "key_down",
            "control": "VK_A",
        },
        {
            "sequence": sequence + 1,
            "offset_ms": 140,
            "device": "keyboard",
            "action": "key_up",
            "control": "VK_A",
        },
    ])

    episode = build_human_demonstration_episode(
        episode_id=f"hd8c.fixture.{tag}",
        session_id=f"hd8c.fixture.session.{tag}",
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
            "source_region_screen": {
                "left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48,
            },
            "source_region_frame": {
                "left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48,
            },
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
    transition = project_human_demonstration_segment_transitions(episode, segmentation)
    visual_transition = project_human_demonstration_segment_visual_transitions(
        episode,
        segmentation,
        transition,
        visual_record,
        visual_artifact_root=root,
    )
    projection = project_human_demonstration_semantic_transition_hypotheses(
        transition,
        visual_transition,
    )
    assert projection["semantic_transition_hypothesis_count"] == 1
    return episode, projection


def _hd8b(tmp_path: Path, specs):
    projections = []
    episodes = []
    for spec in specs:
        episode, projection = _build_hd7(tmp_path, **spec)
        episodes.append(episode)
        projections.append(projection)
    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    return episodes, recurrent


def test_hd8c_four_independent_complete_triangles_consolidate_into_one_maximal_four_episode_set(tmp_path: Path) -> None:
    episodes, source = _hd8b(tmp_path, [
        {"tag": "one", "square": (8, 8, 22, 20), "duration_ms": 1000, "stationary_mouse_samples": 0, "foreground": (20, 40, 220)},
        {"tag": "two-two", "square": (8, 8, 22, 20), "duration_ms": 1250, "stationary_mouse_samples": 3, "foreground": (220, 30, 60)},
        {"tag": "three-three", "square": (8, 8, 22, 20), "duration_ms": 1500, "stationary_mouse_samples": 6, "foreground": (30, 180, 80)},
        {"tag": "four-four-four", "square": (8, 8, 22, 20), "duration_ms": 1750, "stationary_mouse_samples": 9, "foreground": (140, 40, 180)},
    ])
    assert len({item["content_hash"] for item in episodes}) == 4
    assert source["recurrent_pattern_candidate_count"] == 4

    projection = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(source)
    assert projection["consolidated_recurrence_set_candidate_count"] == 1
    assert projection["multi_episode_consolidated_recurrence_set_count"] == 1
    candidate = projection["consolidated_recurrence_set_candidates"][0]
    assert candidate["member_count"] == 4
    assert candidate["distinct_episode_count"] == 4
    assert candidate["required_complete_pair_count"] == 6
    assert candidate["supporting_pair_count"] == 6
    assert candidate["complete_cross_episode_pair_support"] is True
    assert candidate["maximal_under_complete_pair_support"] is True
    assert candidate["source_recurrent_pattern_candidate_count"] == 4
    assert candidate["transitive_inference_used"] is False
    assert candidate["semantic_identity_claimed"] is False


def test_hd8c_three_episode_triangle_remains_a_maximal_three_episode_set_not_promoted_to_semantics(tmp_path: Path) -> None:
    _episodes, source = _hd8b(tmp_path, [
        {"tag": "tri-a", "square": (8, 8, 22, 20)},
        {"tag": "tri-bb", "square": (8, 8, 22, 20)},
        {"tag": "tri-ccc", "square": (8, 8, 22, 20)},
    ])
    projection = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(source)
    assert projection["consolidated_recurrence_set_candidate_count"] == 1
    assert projection["three_episode_maximal_recurrence_set_count"] == 1
    candidate = projection["consolidated_recurrence_set_candidates"][0]
    assert candidate["consolidation_level"] == "three_episode_maximal_recurrence_set"
    assert candidate["source_recurrent_pattern_candidate_count"] == 1
    assert candidate["semantic_pattern_truth_claimed"] is False
    assert candidate["promotion_eligible"] is False


def test_hd8c_two_episode_pair_only_evidence_cannot_be_manufactured_into_a_recurrence_set(tmp_path: Path) -> None:
    _episodes, source = _hd8b(tmp_path, [
        {"tag": "pair-a", "square": (8, 8, 22, 20)},
        {"tag": "pair-bb", "square": (8, 8, 22, 20)},
    ])
    assert source["recurrent_pattern_candidate_count"] == 0
    projection = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(source)
    assert projection["consolidated_recurrence_set_candidate_count"] == 0
    assert projection["source_triangles_required_for_consolidation"] is True
    assert projection["recurrence_verified"] is False


def test_hd8c_overlapping_maximal_sets_preserve_non_mergeable_counterevidence_and_ambiguity(tmp_path: Path) -> None:
    # Core A/B/C sits in the middle. D and E each align with the core but are
    # deliberately too far apart to align with each other. Expected maximal sets:
    # A/B/C/D and A/B/C/E; their union must NOT be collapsed.
    _episodes, source = _hd8b(tmp_path, [
        {"tag": "core-a", "square": (12, 8, 26, 20)},
        {"tag": "core-bb", "square": (12, 8, 26, 20)},
        {"tag": "core-ccc", "square": (12, 8, 26, 20)},
        {"tag": "edge-left", "square": (8, 8, 22, 20)},
        {"tag": "edge-right", "square": (16, 8, 30, 20)},
    ])
    projection = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(source)
    sizes = sorted(item["member_count"] for item in projection["consolidated_recurrence_set_candidates"])
    assert sizes == [4, 4]
    assert projection["non_mergeable_overlap_residual_count"] == 1
    residual = projection["non_mergeable_overlap_residuals"][0]
    assert residual["overlap_member_count"] == 3
    assert residual["union_complete_pair_support"] is False
    assert residual["sets_merged"] is False
    assert residual["transitive_or_overlap_identity_collapse_rejected"] is True
    assert any(item["blocking_reason"] == "pair_incompatible" for item in residual["blocking_cross_member_relations"])
    assert projection["recurrence_set_membership_ambiguity_count"] == 3
    assert projection["triangle_consolidation_ambiguity_count"] >= 1


def test_hd8c_complete_k4_is_not_left_as_four_overlapping_triangle_clusters(tmp_path: Path) -> None:
    _episodes, source = _hd8b(tmp_path, [
        {"tag": "k4-a", "square": (8, 8, 22, 20)},
        {"tag": "k4-bb", "square": (8, 8, 22, 20)},
        {"tag": "k4-ccc", "square": (8, 8, 22, 20)},
        {"tag": "k4-dddd", "square": (8, 8, 22, 20)},
    ])
    assert source["recurrent_pattern_candidate_count"] == 4
    projection = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(source)
    assert projection["consolidated_recurrence_set_candidate_count"] == 1
    assert projection["non_mergeable_overlap_residual_count"] == 0
    assert projection["recurrence_set_membership_ambiguity_count"] == 0
    assert projection["triangle_consolidation_ambiguity_count"] == 0


def test_hd8c_generalized_envelope_ignores_episode_segment_density_timing_and_artifact_identity(tmp_path: Path) -> None:
    _episodes, source = _hd8b(tmp_path, [
        {"tag": "env-a", "square": (8, 8, 22, 20), "duration_ms": 1000, "stationary_mouse_samples": 0, "foreground": (20, 40, 220)},
        {"tag": "env-bb", "square": (8, 8, 22, 20), "duration_ms": 1400, "stationary_mouse_samples": 7, "foreground": (220, 30, 60)},
        {"tag": "env-ccc", "square": (8, 8, 22, 20), "duration_ms": 1800, "stationary_mouse_samples": 11, "foreground": (30, 180, 80)},
        {"tag": "env-dddd", "square": (8, 8, 22, 20), "duration_ms": 2200, "stationary_mouse_samples": 15, "foreground": (140, 40, 180)},
    ])
    projection = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(source)
    envelope = projection["consolidated_recurrence_set_candidates"][0]["generalized_support_envelope"]
    assert envelope["all_transition_support_signatures_equal"] is True
    assert envelope["episode_identity_used_as_generalization_feature"] is False
    assert envelope["segment_identity_used_as_generalization_feature"] is False
    assert envelope["raw_event_sequences_used_as_generalization_feature"] is False
    assert envelope["raw_event_density_used_as_generalization_feature"] is False
    assert envelope["raw_timing_used_as_generalization_feature"] is False
    assert envelope["artifact_identity_used_as_generalization_feature"] is False


def test_hd8c_is_order_invariant_deterministic_and_tamper_evident(tmp_path: Path) -> None:
    specs = [
        {"tag": "ord-a", "square": (8, 8, 22, 20)},
        {"tag": "ord-bb", "square": (8, 8, 22, 20)},
        {"tag": "ord-ccc", "square": (8, 8, 22, 20)},
        {"tag": "ord-dddd", "square": (8, 8, 22, 20)},
    ]
    projections = [_build_hd7(tmp_path, **spec)[1] for spec in specs]
    first_a = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)
    second_a = hd8a.project_human_demonstration_cross_episode_alignment_evidence(list(reversed(projections)))
    first_b = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(first_a)
    second_b = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(second_a)
    assert first_b == second_b

    first = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(first_b)
    second = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(deepcopy(second_b))
    assert first == second
    assert hd8c.validate_human_demonstration_cross_episode_recurrence_consolidation_evidence(first) == first

    broken = deepcopy(first)
    broken["consolidated_recurrence_set_candidates"][0]["semantic_identity_claimed"] = True
    raw = dict(broken)
    raw.pop("projection_hash", None)
    broken["projection_hash"] = hd8c._sha256(raw)
    with pytest.raises(hd8c.HumanDemonstrationCrossEpisodeRecurrenceConsolidationError):
        hd8c.validate_human_demonstration_cross_episode_recurrence_consolidation_evidence(broken)


def test_hd8c_authority_fences_stop_before_semantics_capability_or_execution(tmp_path: Path) -> None:
    _episodes, source = _hd8b(tmp_path, [
        {"tag": "f-a", "square": (8, 8, 22, 20)},
        {"tag": "f-bb", "square": (8, 8, 22, 20)},
        {"tag": "f-ccc", "square": (8, 8, 22, 20)},
    ])
    projection = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(source)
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
    assert projection["recurrence_consolidation_performed"] is True
    assert projection["maximal_complete_pair_sets_only"] is True
    assert projection["proposal_only"] is True


def test_hd8c_module_has_no_registry_runtime_capture_input_or_model_authority_imports() -> None:
    source = Path(hd8c.__file__).read_text(encoding="utf-8")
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
    assert "Connected\ncomponents, overlap, shared triangles, and transitive paths are never treated as\nsemantic identity" in source


def test_hd8c_overlap_diagnostic_retention_is_bounded_without_rejecting_valid_recurrence_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The same non-mergeable-overlap shape used by the normal counterevidence
    # test is forced through a zero-detail retention budget.  The projection must
    # remain valid: diagnostic volume is bounded, while the total count and a
    # deterministic digest preserve tamper-evident evidence that omitted details
    # exist and are reconstructable from the committed HD8B source.
    _episodes, source = _hd8b(tmp_path, [
        {"tag": "bounded-core-a", "square": (12, 8, 26, 20)},
        {"tag": "bounded-core-bb", "square": (12, 8, 26, 20)},
        {"tag": "bounded-core-ccc", "square": (12, 8, 26, 20)},
        {"tag": "bounded-edge-left", "square": (8, 8, 22, 20)},
        {"tag": "bounded-edge-right", "square": (16, 8, 30, 20)},
    ])
    monkeypatch.setattr(hd8c, "MAX_NON_MERGEABLE_OVERLAP_RESIDUALS", 0)

    projection = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(source)

    assert projection["non_mergeable_overlap_residual_count"] == 1
    assert projection["non_mergeable_overlap_residual_retained_count"] == 0
    assert projection["non_mergeable_overlap_residual_retention_limit"] == 0
    assert projection["non_mergeable_overlap_residuals"] == []
    assert projection["non_mergeable_overlap_residuals_truncated"] is True
    assert projection["non_mergeable_overlap_residual_stream_digest"].startswith("sha256:")
    assert projection["non_mergeable_overlap_counterevidence_reconstructable_from_source"] is True
    assert hd8c.validate_human_demonstration_cross_episode_recurrence_consolidation_evidence(projection) == projection
