from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

import automation_studio.human_demonstration_episode_segmentation as hd3
import automation_studio.human_demonstration_segment_transition_evidence as hd4
from automation_studio.human_demonstration_episode_evidence import (
    build_human_demonstration_episode,
    make_scene_anchor,
)


def _scene(sequence: int, offset_ms: int, phase: str, *, stage: str, menu_open: bool, score: int) -> dict:
    return make_scene_anchor(
        sequence=sequence,
        offset_ms=offset_ms,
        phase=phase,
        scene_state_id=f"scene.hd4.{sequence}",
        scene_state={
            "fresh": True,
            "facts": {"stage": stage, "menu_open": menu_open, "score": score},
            "entities": [],
        },
    )


def _episode() -> dict:
    events = [
        {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_M"},
        {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_M"},
        {"sequence": 2, "offset_ms": 700, "device": "mouse", "action": "mouse_down", "control": "left", "x": 80, "y": 90, "coordinate_space": "bound_client"},
        {"sequence": 3, "offset_ms": 735, "device": "mouse", "action": "mouse_up", "control": "left", "x": 80, "y": 90, "coordinate_space": "bound_client"},
    ]
    return build_human_demonstration_episode(
        episode_id="hd4.fixture",
        session_id="hd4.fixture.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000,
        ended_at_ms=11_200,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=events,
        scene_anchors=[
            _scene(0, 0, "before", stage="idle", menu_open=False, score=1),
            _scene(1, 200, "during", stage="menu", menu_open=True, score=1),
            _scene(2, 600, "during", stage="menu", menu_open=True, score=1),
            _scene(3, 800, "during", stage="clicked", menu_open=True, score=2),
            _scene(4, 1_200, "after", stage="after", menu_open=True, score=2),
        ],
        recorded_at_ms=12_000,
    )


def _projection() -> tuple[dict, dict, dict]:
    episode = _episode()
    segmentation = hd3.project_human_demonstration_segments(episode)
    transition = hd4.project_human_demonstration_segment_transitions(episode, segmentation)
    return episode, segmentation, transition


def test_hd4_projects_one_structural_transition_evidence_item_per_hd3_segment() -> None:
    _episode_data, segmentation, transition = _projection()
    assert transition["segment_transition_evidence_count"] == segmentation["candidate_count"]
    assert transition["every_hd3_segment_has_transition_evidence"] is True
    assert transition["structural_state_transition_evidence_only"] is True
    assert hd4.validate_human_demonstration_segment_transition_projection(transition) == transition


def test_hd4_preserves_exact_before_after_anchor_hashes_and_path_values() -> None:
    _episode_data, _segmentation, transition = _projection()
    key_item = next(
        item for item in transition["segment_transition_evidence"]
        if item["segment_atom_kinds"] == ["keyboard_press"]
    )
    assert key_item["before_anchor_sequence"] == 0
    assert key_item["after_anchor_sequence"] == 1
    assert "facts.menu_open" in key_item["changed_leaf_paths"]
    menu_change = next(x for x in key_item["path_changes"] if x["scene_path"] == "facts.menu_open")
    assert menu_change["change_kind"] == "modified"
    assert menu_change["before"]["inline_scalar"] is False
    assert menu_change["after"]["inline_scalar"] is True
    assert menu_change["effect_meaning_inferred"] is False


def test_hd4_adjacent_anchor_edges_show_where_structural_change_was_observed_without_causal_claim() -> None:
    _episode_data, _segmentation, transition = _projection()
    window = next(
        item for item in transition["segment_transition_evidence"]
        if item["segment_candidate_kind"] == "activity_window"
    )
    assert window["supporting_edge_count"] >= 1
    assert any(edge["exact_hash_changed"] for edge in window["supporting_adjacent_fresh_anchor_edges"])
    assert window["causal_attribution_claimed"] is False
    assert window["semantic_effect_inferred"] is False


def test_hd4_overlap_is_explicit_ambiguity_not_ownership_or_unique_cause() -> None:
    _episode_data, _segmentation, transition = _projection()
    assert any(item["overlap_ambiguity_present"] for item in transition["segment_transition_evidence"])
    for item in transition["segment_transition_evidence"]:
        assert item["causal_attribution_claimed"] is False
        assert item["capability_candidate_formed"] is False


def test_hd4_is_deterministic_and_does_not_mutate_hd1_or_hd3_sources() -> None:
    episode = _episode()
    segmentation = hd3.project_human_demonstration_segments(episode)
    episode_before = deepcopy(episode)
    segmentation_before = deepcopy(segmentation)
    first = hd4.project_human_demonstration_segment_transitions(episode, segmentation)
    second = hd4.project_human_demonstration_segment_transitions(deepcopy(episode), deepcopy(segmentation))
    assert first == second
    assert episode == episode_before
    assert segmentation == segmentation_before


def test_hd4_rejects_segmentation_from_different_episode() -> None:
    episode = _episode()
    segmentation = hd3.project_human_demonstration_segments(episode)
    other = build_human_demonstration_episode(
        episode_id="hd4.other",
        session_id="hd4.other.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=20_000,
        ended_at_ms=21_200,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=deepcopy(episode["input_events"]),
        scene_anchors=deepcopy(episode["scene_anchors"]),
        recorded_at_ms=22_000,
    )
    with pytest.raises(hd4.HumanDemonstrationSegmentTransitionError, match="HD4_SOURCE_EPISODE"):
        hd4.project_human_demonstration_segment_transitions(other, segmentation)


def test_hd4_projection_hash_detects_tampering_even_when_authority_flags_stay_false() -> None:
    _episode_data, _segmentation, transition = _projection()
    broken = deepcopy(transition)
    broken["segment_transition_evidence"][0]["changed_leaf_paths"].append("facts.invented")
    with pytest.raises(hd4.HumanDemonstrationSegmentTransitionError, match="HD4_TRANSITION_PATH_EVIDENCE_INVALID|HD4_TRANSITION_PROJECTION_HASH_MISMATCH"):
        hd4.validate_human_demonstration_segment_transition_projection(broken)


def test_hd4_authority_fences_remain_false() -> None:
    _episode_data, _segmentation, transition = _projection()
    false_fields = (
        "causal_attribution_claimed", "semantic_effect_inferred", "semantic_precondition_inferred",
        "capability_candidate_formed", "capability_induction_performed", "promotion_performed",
        "registry_mutated", "blueprint_materialized", "runtime_plan_constructed", "runner_invoked",
        "capture_owned", "input_observed", "input_dispatched",
    )
    for key in false_fields:
        assert transition[key] is False
    for item in transition["segment_transition_evidence"]:
        for key in false_fields:
            assert item[key] is False


def test_hd4_module_has_no_registry_runtime_capture_input_or_semantic_contract_authority_imports() -> None:
    source = Path(hd4.__file__).read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "learned_capability_registry",
        "learned_capability_semantic_contract",
        "behavior_promotion",
        "human_demonstration_recording_session",
        "SendInput",
        "pyautogui",
        "pynput",
        "SetWindowsHookEx",
    )
    for token in forbidden:
        assert token not in source
    assert "This is evidence, not causal attribution and not capability semantics." in source


def _transport_scene(
    sequence: int,
    offset_ms: int,
    phase: str,
    *,
    frame: int,
    menu_open: bool,
    domain_frame_id: str = "domain-stable",
) -> dict:
    return make_scene_anchor(
        sequence=sequence,
        offset_ms=offset_ms,
        phase=phase,
        scene_state_id=f"scene.hd4.transport.{sequence}",
        scene_state={
            "fresh": True,
            "frame_id": f"frame:{frame}",
            "observed_at_ms": 1000 + frame * 10,
            "expires_at_ms": 2000 + frame * 10,
            "facts": {
                "menu_open": menu_open,
                # Same terminal name as a transport field, but under domain facts.
                "frame_id": domain_frame_id,
            },
            "perception": {
                "frame_manifest": {
                    "frame_id": f"manifest:{frame}",
                    "captured_at_monotonic": 1.0 + frame / 10.0,
                    "frame_age_ms": float(frame),
                    "backend_id": "fixture",
                },
                "scene_projection": {"frame_id": f"projection:{frame}"},
            },
            "entities": [],
        },
    )


def _transport_episode(*, menu_changes: bool = True, domain_frame_changes: bool = False) -> dict:
    events = [
        {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_M"},
        {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_M"},
    ]
    return build_human_demonstration_episode(
        episode_id=f"hd4.transport.{int(menu_changes)}.{int(domain_frame_changes)}",
        session_id="hd4.transport.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000,
        ended_at_ms=10_500,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=events,
        scene_anchors=[
            _transport_scene(0, 0, "before", frame=1, menu_open=False, domain_frame_id="domain-a"),
            _transport_scene(
                1,
                250,
                "after",
                frame=2,
                menu_open=menu_changes,
                domain_frame_id="domain-b" if domain_frame_changes else "domain-a",
            ),
        ],
        recorded_at_ms=11_000,
    )


def test_hd4_separates_observation_transport_metadata_from_state_bearing_structure() -> None:
    episode = _transport_episode(menu_changes=True)
    segmentation = hd3.project_human_demonstration_segments(episode)
    transition = hd4.project_human_demonstration_segment_transitions(episode, segmentation)
    item = transition["segment_transition_evidence"][0]

    assert item["state_bearing_changed_leaf_paths"] == ["facts.menu_open"]
    assert set(item["observation_transport_changed_leaf_paths"]) == {
        "expires_at_ms",
        "frame_id",
        "observed_at_ms",
        "perception.frame_manifest.captured_at_monotonic",
        "perception.frame_manifest.frame_age_ms",
        "perception.frame_manifest.frame_id",
        "perception.scene_projection.frame_id",
    }
    assert item["state_bearing_transition_observed"] is True
    assert item["transport_only_transition_observed"] is False
    assert item["transition_support_qualification"] == "state_bearing_structure"
    menu_change = next(change for change in item["path_changes"] if change["scene_path"] == "facts.menu_open")
    assert menu_change["evidence_role"] == "state_bearing_structure"
    assert menu_change["state_bearing_support_eligible"] is True


def test_hd4_transport_only_freshness_and_frame_churn_is_not_state_bearing_support() -> None:
    episode = _transport_episode(menu_changes=False)
    segmentation = hd3.project_human_demonstration_segments(episode)
    transition = hd4.project_human_demonstration_segment_transitions(episode, segmentation)
    assert transition["segments_with_structural_change"] >= 1
    assert transition["segments_with_state_bearing_change"] == 0
    assert transition["segments_with_transport_only_change"] == transition["segment_transition_evidence_count"]
    for item in transition["segment_transition_evidence"]:
        assert item["scene_transition_observed"] is True
        assert item["state_bearing_transition_observed"] is False
        assert item["transport_only_transition_observed"] is True
        assert item["transition_support_qualification"] == "observation_transport_only"
        assert item["state_bearing_changed_leaf_paths"] == []


def test_hd4_transport_filter_is_exact_path_not_terminal_name_suppression() -> None:
    episode = _transport_episode(menu_changes=False, domain_frame_changes=True)
    segmentation = hd3.project_human_demonstration_segments(episode)
    transition = hd4.project_human_demonstration_segment_transitions(episode, segmentation)
    item = transition["segment_transition_evidence"][0]
    assert "frame_id" in item["observation_transport_changed_leaf_paths"]
    assert "facts.frame_id" in item["state_bearing_changed_leaf_paths"]
    assert item["state_bearing_transition_observed"] is True


def test_hd4_validator_rejects_transport_state_bearing_partition_tamper_even_with_rehashed_payload() -> None:
    episode = _transport_episode(menu_changes=True)
    segmentation = hd3.project_human_demonstration_segments(episode)
    transition = hd4.project_human_demonstration_segment_transitions(episode, segmentation)
    broken = deepcopy(transition)
    item = broken["segment_transition_evidence"][0]
    item["state_bearing_changed_leaf_paths"].append("frame_id")
    # Rehash the outer payload so the semantic validator, not only the content hash, must reject it.
    broken["projection_hash"] = hd4._sha256({key: value for key, value in broken.items() if key != "projection_hash"})
    with pytest.raises(hd4.HumanDemonstrationSegmentTransitionError, match="HD4_TRANSITION_SUPPORT_PARTITION_INVALID"):
        hd4.validate_human_demonstration_segment_transition_projection(broken)
