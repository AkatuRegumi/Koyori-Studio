from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

import automation_studio.human_demonstration_episode_segmentation as hd3
from automation_studio.human_demonstration_episode_evidence import (
    build_human_demonstration_episode,
    make_scene_anchor,
)


def _scene(sequence: int, offset_ms: int, phase: str, *, stage: str, cursor_x: int) -> dict:
    return make_scene_anchor(
        sequence=sequence,
        offset_ms=offset_ms,
        phase=phase,
        scene_state_id=f"scene.hd3.{sequence}",
        scene_state={
            "fresh": True,
            "facts": {"stage": stage, "cursor_x": cursor_x},
            "entities": [],
        },
    )


def _real_like_episode(*, dense_mouse: bool = True) -> dict:
    raw: list[dict] = []

    def add(offset: int, device: str, action: str, control: str = "", **extra) -> None:
        raw.append({
            "sequence": len(raw),
            "offset_ms": offset,
            "device": device,
            "action": action,
            "control": control,
            **extra,
        })

    # Same qualitative HD2R demonstration shape: A -> D -> SPACE -> ESCAPE ->
    # left click -> mouse movement.  Mouse sampling density intentionally varies.
    add(120, "keyboard", "key_down", "VK_A")
    add(158, "keyboard", "key_up", "VK_A")
    add(330, "keyboard", "key_down", "VK_D")
    add(367, "keyboard", "key_up", "VK_D")
    add(540, "keyboard", "key_down", "VK_SPACE")
    add(576, "keyboard", "key_up", "VK_SPACE")
    add(760, "keyboard", "key_down", "VK_ESCAPE")
    add(798, "keyboard", "key_up", "VK_ESCAPE")
    add(1_030, "mouse", "mouse_down", "left", x=100, y=90, coordinate_space="bound_client")
    add(1_064, "mouse", "mouse_up", "left", x=100, y=90, coordinate_space="bound_client")

    step = 18 if dense_mouse else 54
    x = 105
    for offset in range(1_240, 1_620, step):
        add(offset, "mouse", "mouse_move", "", x=x, y=90 + (x % 5), coordinate_space="bound_client")
        x += 3

    return build_human_demonstration_episode(
        episode_id="hd2.real.fixture.dense" if dense_mouse else "hd2.real.fixture.sparse",
        session_id="hd2.real.fixture.session.dense" if dense_mouse else "hd2.real.fixture.session.sparse",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000,
        ended_at_ms=12_000,
        environment_ref="hd2.real.smoke.external_win32_host",
        window_binding_ref="hwnd:4242:fixture",
        input_events=raw,
        scene_anchors=[
            _scene(0, 0, "before", stage="before", cursor_x=0),
            _scene(1, 250, "during", stage="keys", cursor_x=0),
            _scene(2, 500, "during", stage="keys", cursor_x=0),
            _scene(3, 750, "during", stage="keys", cursor_x=0),
            _scene(4, 1_000, "during", stage="click", cursor_x=100),
            _scene(5, 1_250, "during", stage="move", cursor_x=105),
            _scene(6, 1_500, "during", stage="move", cursor_x=150),
            _scene(7, 2_000, "after", stage="after", cursor_x=165),
        ],
        recorded_at_ms=13_000,
    )


def test_hd3_empirical_profile_matches_real_episode_shape_without_capability_truth() -> None:
    profile = hd3.build_human_demonstration_empirical_profile(_real_like_episode())
    assert profile["input_event_count"] > 10
    assert profile["device_counts"]["keyboard"] == 8
    assert profile["device_counts"]["mouse"] > 2
    assert len(profile["keyboard_lifecycles"]) == 4
    assert [x["control"] for x in profile["keyboard_lifecycles"]] == ["VK_A", "VK_D", "VK_SPACE", "VK_ESCAPE"]
    assert len(profile["mouse_button_lifecycles"]) == 1
    assert profile["mouse_button_lifecycles"][0]["control"] == "left"
    assert profile["mouse_move"]["event_count"] > 1
    assert profile["mouse_move"]["stroke_count"] == 1
    assert profile["scene_anchor_count"] == 8
    assert profile["raw_input_is_capability_truth"] is False
    assert profile["capability_induction_performed"] is False


def test_hd3_mouse_motion_density_projects_to_one_stroke_instead_of_one_segment_per_sample() -> None:
    dense = hd3.project_human_demonstration_segments(_real_like_episode(dense_mouse=True))
    sparse = hd3.project_human_demonstration_segments(_real_like_episode(dense_mouse=False))

    for projection in (dense, sparse):
        atomic = [x for x in projection["segment_candidates"] if x["candidate_kind"] == "interaction_atom"]
        strokes = [x for x in atomic if x["low_level_input_summary"].get("atom_kind") == "mouse_motion_stroke"]
        assert len(strokes) == 1
        assert strokes[0]["raw_event_count"] >= 2
        assert strokes[0]["segment_is_capability_truth"] is False

    # Same qualitative demonstration does not explode merely because LL-hook
    # mouse movement sampling produced many more raw points.
    dense_atomic = [x for x in dense["segment_candidates"] if x["candidate_kind"] == "interaction_atom"]
    sparse_atomic = [x for x in sparse["segment_candidates"] if x["candidate_kind"] == "interaction_atom"]
    assert len(dense_atomic) == len(sparse_atomic) == 6


def test_hd3_preserves_exact_raw_event_and_scene_anchor_provenance() -> None:
    episode = _real_like_episode()
    projection = hd3.project_human_demonstration_segments(episode)
    all_sequences = set(range(len(episode["input_events"])))
    atomic = [x for x in projection["segment_candidates"] if x["candidate_kind"] == "interaction_atom"]
    projected_atomic_sequences = {seq for candidate in atomic for seq in candidate["raw_event_sequences"]}
    assert projected_atomic_sequences == all_sequences

    for candidate in projection["segment_candidates"]:
        assert candidate["source_episode_id"] == episode["episode_id"]
        assert candidate["source_episode_content_hash"] == episode["content_hash"]
        assert candidate["raw_event_sequences"]
        assert candidate["scene_context"]["anchor_sequences"]
        assert candidate["scene_context"]["scene_delta_semantics_inferred"] is False


def test_hd3_allows_overlapping_candidates_and_refuses_unique_partition_claim() -> None:
    projection = hd3.project_human_demonstration_segments(_real_like_episode())
    kinds = {x["candidate_kind"] for x in projection["segment_candidates"]}
    assert "interaction_atom" in kinds
    assert "activity_window" in kinds
    assert projection["overlapping_candidates_allowed"] is True
    assert projection["unique_partition_claimed"] is False
    assert projection["one_episode_one_capability_assumed"] is False
    assert projection["segment_is_capability_truth"] is False
    assert projection["capability_semantics_inferred"] is False


def test_hd3_projection_is_deterministic_for_same_immutable_episode() -> None:
    episode = _real_like_episode()
    first = hd3.project_human_demonstration_segments(episode)
    second = hd3.project_human_demonstration_segments(deepcopy(episode))
    assert first == second
    assert first["projection_hash"] == second["projection_hash"]
    assert [x["segment_candidate_id"] for x in first["segment_candidates"]] == [
        x["segment_candidate_id"] for x in second["segment_candidates"]
    ]
    assert hd3.validate_human_demonstration_segmentation_projection(first) == first


def test_hd3_does_not_mutate_source_episode() -> None:
    episode = _real_like_episode()
    before = deepcopy(episode)
    hd3.project_human_demonstration_segments(episode)
    assert episode == before


def test_hd3_scene_delta_is_structural_evidence_not_semantic_interpretation() -> None:
    profile = hd3.build_human_demonstration_empirical_profile(_real_like_episode())
    markers = profile["scene_delta_markers"]
    assert markers
    assert any(marker["exact_hash_changed"] for marker in markers)
    assert any("facts.stage" in marker["changed_leaf_paths"] for marker in markers)
    assert all(marker["delta_semantics_inferred"] is False for marker in markers)


def test_hd3_idle_gap_threshold_is_episode_derived_and_bounded() -> None:
    profile = hd3.build_human_demonstration_empirical_profile(_real_like_episode())
    threshold = profile["adaptive_activity_idle_gap_ms"]
    assert hd3.DEFAULT_ACTIVITY_IDLE_MIN_GAP_MS <= threshold <= hd3.DEFAULT_ACTIVITY_IDLE_MAX_GAP_MS
    assert isinstance(profile["natural_idle_gap_markers"], list)


def test_hd3_keeps_unpaired_input_visible_instead_of_silently_dropping() -> None:
    episode = _real_like_episode()
    events = deepcopy(episode["input_events"])
    # Rebuild a valid HD1 episode with one additional unpaired key-down event.
    events.append({
        "sequence": len(events),
        "offset_ms": 1_700,
        "device": "keyboard",
        "action": "key_down",
        "control": "VK_F1",
    })
    altered = build_human_demonstration_episode(
        episode_id="hd3.unpaired.fixture",
        session_id="hd3.unpaired.fixture.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=20_000,
        ended_at_ms=22_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=events,
        scene_anchors=deepcopy(episode["scene_anchors"]),
        recorded_at_ms=23_000,
    )
    projection = hd3.project_human_demonstration_segments(altered)
    atomic = [x for x in projection["segment_candidates"] if x["candidate_kind"] == "interaction_atom"]
    assert not any(x["low_level_input_summary"].get("atom_kind") == "unpaired_input_event" for x in atomic)
    residual = [x for x in projection["residual_evidence"] if x["atom_kind"] == "unpaired_input_event"]
    assert len(residual) == 1
    assert residual[0]["boundary_integrity"] == "unpaired"
    assert residual[0]["residual_reason"] == "incomplete_input_lifecycle"
    assert residual[0]["raw_evidence_preserved"] is True
    assert residual[0]["interaction_candidate_eligible"] is False


def test_hd3_rejects_tampered_hd1_scene_evidence_before_projection() -> None:
    episode = _real_like_episode()
    episode["scene_anchors"][2]["scene_state"]["facts"]["stage"] = "tampered"
    with pytest.raises(Exception, match="SCENE_STATE_HASH_MISMATCH"):
        hd3.project_human_demonstration_segments(episode)


def test_hd3_projection_hash_detects_candidate_tampering() -> None:
    projection = hd3.project_human_demonstration_segments(_real_like_episode())
    broken = deepcopy(projection)
    broken["segment_candidates"][0]["boundary_reasons"].append("invented")
    with pytest.raises(hd3.HumanDemonstrationSegmentationError, match="PROJECTION_HASH_MISMATCH"):
        hd3.validate_human_demonstration_segmentation_projection(broken)


def test_hd3_authority_fences_remain_false() -> None:
    projection = hd3.project_human_demonstration_segments(_real_like_episode())
    for key in (
        "raw_input_is_capability_truth",
        "segment_is_capability_truth",
        "capability_semantics_inferred",
        "capability_induction_performed",
        "promotion_performed",
        "registry_mutated",
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_owned",
        "input_dispatched",
    ):
        assert projection[key] is False


def test_hd3_module_has_no_registry_runtime_capture_or_input_authority_imports() -> None:
    source = Path(hd3.__file__).read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "learned_capability_registry",
        "behavior_promotion",
        "resident_environment_context",
        "human_demonstration_recording_session",
        "SendInput",
        "pyautogui",
        "pynput",
        "SetWindowsHookEx",
    )
    for token in forbidden:
        assert token not in source
    assert "Episode is evidence. SegmentCandidate is derived evidence." in source


def _curve_episode(sample_count: int) -> dict:
    raw: list[dict] = []
    for index in range(sample_count):
        t = index / max(1, sample_count - 1)
        x = 100.0 + 420.0 * t
        y = 240.0 + 90.0 * (4.0 * t * (1.0 - t))
        raw.append({
            "sequence": index,
            "offset_ms": int(round(100 + 1_000 * t)),
            "device": "mouse",
            "action": "mouse_move",
            "control": "",
            "x": x,
            "y": y,
            "coordinate_space": "bound_client",
        })
    return build_human_demonstration_episode(
        episode_id=f"hd3.curve.{sample_count}",
        session_id=f"hd3.curve.{sample_count}.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=30_000,
        ended_at_ms=32_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=raw,
        scene_anchors=[
            _scene(0, 0, "before", stage="before", cursor_x=0),
            _scene(1, 700, "during", stage="move", cursor_x=300),
            _scene(2, 2_000, "after", stage="after", cursor_x=520),
        ],
        recorded_at_ms=33_000,
    )


def _motion_atom(projection: dict) -> dict:
    atoms = [
        candidate
        for candidate in projection["segment_candidates"]
        if candidate["candidate_kind"] == "interaction_atom"
        and candidate["low_level_input_summary"].get("atom_kind") == "mouse_motion_stroke"
    ]
    assert len(atoms) == 1
    return atoms[0]


def test_hd3_motion_normalization_is_stable_across_30_100_500_point_sampling_density() -> None:
    traces = []
    for count in (30, 100, 500):
        projection = hd3.project_human_demonstration_segments(_curve_episode(count))
        atom = _motion_atom(projection)
        trace = atom["low_level_input_summary"]["motion_trace"]
        assert atom["raw_event_count"] == count
        assert trace["raw_coordinate_sample_count"] == count
        assert 2 < trace["canonical_point_count"] <= hd3.MAX_CANONICAL_MOTION_POINTS
        assert trace["raw_motion_evidence_preserved"] is True
        assert trace["motion_semantics_inferred"] is False
        traces.append(trace)

    # Canonical traces retain the curve but no longer scale with raw sample count.
    assert {trace["canonical_point_count"] for trace in traces} == {traces[0]["canonical_point_count"]}
    reference = traces[0]["canonical_points"]
    for trace in traces[1:]:
        assert len(trace["canonical_points"]) == len(reference)
        for left, right in zip(reference, trace["canonical_points"]):
            assert ((left["x"] - right["x"]) ** 2 + (left["y"] - right["y"]) ** 2) ** 0.5 <= 3.0
        assert trace["net_delta"] == traces[0]["net_delta"]


def test_hd3_keyboard_interleaving_does_not_split_continuous_mouse_motion() -> None:
    raw = [
        {"sequence": 0, "offset_ms": 100, "device": "mouse", "action": "mouse_move", "control": "", "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 1, "offset_ms": 120, "device": "mouse", "action": "mouse_move", "control": "", "x": 110, "y": 103, "coordinate_space": "bound_client"},
        {"sequence": 2, "offset_ms": 130, "device": "keyboard", "action": "key_down", "control": "VK_W"},
        {"sequence": 3, "offset_ms": 145, "device": "mouse", "action": "mouse_move", "control": "", "x": 122, "y": 107, "coordinate_space": "bound_client"},
        {"sequence": 4, "offset_ms": 165, "device": "mouse", "action": "mouse_move", "control": "", "x": 135, "y": 111, "coordinate_space": "bound_client"},
        {"sequence": 5, "offset_ms": 175, "device": "keyboard", "action": "key_up", "control": "VK_W"},
        {"sequence": 6, "offset_ms": 190, "device": "mouse", "action": "mouse_move", "control": "", "x": 150, "y": 116, "coordinate_space": "bound_client"},
    ]
    episode = build_human_demonstration_episode(
        episode_id="hd3.keyboard.interleave",
        session_id="hd3.keyboard.interleave.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=40_000,
        ended_at_ms=41_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=raw,
        scene_anchors=[
            _scene(0, 0, "before", stage="before", cursor_x=0),
            _scene(1, 150, "during", stage="move", cursor_x=120),
            _scene(2, 1_000, "after", stage="after", cursor_x=150),
        ],
        recorded_at_ms=42_000,
    )
    projection = hd3.project_human_demonstration_segments(episode)
    atom = _motion_atom(projection)
    summary = atom["low_level_input_summary"]
    assert atom["raw_event_sequences"] == [0, 1, 3, 4, 6]
    assert summary["concurrent_keyboard_event_sequences"] == [2, 5]
    assert summary["concurrent_keyboard_controls"] == ["VK_W"]
    assert summary["concurrent_keyboard_held_controls"] == ["VK_W"]
    assert summary["start_boundary_reason"] == "first_mouse_move"
    assert summary["end_boundary_reason"] == "last_mouse_move"


def test_hd3_mouse_button_state_change_can_split_motion_without_keyboard_side_effect() -> None:
    raw = [
        {"sequence": 0, "offset_ms": 100, "device": "mouse", "action": "mouse_move", "control": "", "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 1, "offset_ms": 120, "device": "mouse", "action": "mouse_move", "control": "", "x": 110, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 2, "offset_ms": 130, "device": "mouse", "action": "mouse_down", "control": "left", "x": 110, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 3, "offset_ms": 140, "device": "mouse", "action": "mouse_move", "control": "", "x": 120, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 4, "offset_ms": 160, "device": "keyboard", "action": "key_down", "control": "VK_SHIFT"},
        {"sequence": 5, "offset_ms": 175, "device": "mouse", "action": "mouse_move", "control": "", "x": 135, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 6, "offset_ms": 185, "device": "keyboard", "action": "key_up", "control": "VK_SHIFT"},
        {"sequence": 7, "offset_ms": 190, "device": "mouse", "action": "mouse_up", "control": "left", "x": 135, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 8, "offset_ms": 205, "device": "mouse", "action": "mouse_move", "control": "", "x": 145, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 9, "offset_ms": 225, "device": "mouse", "action": "mouse_move", "control": "", "x": 155, "y": 100, "coordinate_space": "bound_client"},
    ]
    episode = build_human_demonstration_episode(
        episode_id="hd3.button.boundary",
        session_id="hd3.button.boundary.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=50_000,
        ended_at_ms=51_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=raw,
        scene_anchors=[
            _scene(0, 0, "before", stage="before", cursor_x=0),
            _scene(1, 160, "during", stage="drag", cursor_x=130),
            _scene(2, 1_000, "after", stage="after", cursor_x=145),
        ],
        recorded_at_ms=52_000,
    )
    projection = hd3.project_human_demonstration_segments(episode)
    strokes = [
        candidate["low_level_input_summary"]
        for candidate in projection["segment_candidates"]
        if candidate["candidate_kind"] == "interaction_atom"
        and candidate["low_level_input_summary"].get("atom_kind") == "mouse_motion_stroke"
    ]
    assert len(strokes) == 3
    assert strokes[0]["held_mouse_buttons"] == []
    assert strokes[1]["held_mouse_buttons"] == ["left"]
    assert strokes[1]["concurrent_keyboard_controls"] == ["VK_SHIFT"]
    assert strokes[1]["concurrent_keyboard_held_controls"] == ["VK_SHIFT"]
    assert strokes[2]["held_mouse_buttons"] == []
    assert strokes[0]["end_boundary_reason"] == "held_mouse_button_state_changed"
    assert strokes[1]["start_boundary_reason"] == "held_mouse_button_state_changed"
    assert strokes[1]["end_boundary_reason"] == "held_mouse_button_state_changed"


def test_hd3_empirical_atom_diagnostics_explain_wheel_gesture_without_residual_single_event() -> None:
    episode = _real_like_episode()
    events = deepcopy(episode["input_events"])
    events.append({
        "sequence": len(events),
        "offset_ms": 1_700,
        "device": "mouse",
        "action": "mouse_wheel",
        "control": "wheel",
        "x": 160,
        "y": 95,
        "delta": 120,
        "coordinate_space": "bound_client",
    })
    altered = build_human_demonstration_episode(
        episode_id="hd3.atom.diagnostics",
        session_id="hd3.atom.diagnostics.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=60_000,
        ended_at_ms=62_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=events,
        scene_anchors=deepcopy(episode["scene_anchors"]),
        recorded_at_ms=63_000,
    )
    profile = hd3.build_human_demonstration_empirical_profile(altered)
    diagnostics = profile["activity_atom_diagnostics"]
    assert diagnostics["atom_kind_counts"]["mouse_wheel_gesture"] == 1
    assert profile["mouse_wheel"]["event_count"] == 1
    assert profile["mouse_wheel"]["gesture_count"] == 1
    assert diagnostics["residual_event_count"] == 0
    assert diagnostics["candidate_eligibility_counts"]["eligible"] >= 1
    assert diagnostics["diagnostics_are_evidence_only"] is True
    assert diagnostics["residual_evidence_is_not_interaction_candidate"] is True
    assert diagnostics["capability_semantics_inferred"] is False



def test_hd3_wheel_ticks_cluster_into_temporal_gestures_instead_of_one_atom_per_tick() -> None:
    raw = [
        {"sequence": 0, "offset_ms": 100, "device": "mouse", "action": "mouse_wheel", "control": "wheel", "delta": 120, "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 1, "offset_ms": 112, "device": "mouse", "action": "mouse_wheel", "control": "wheel", "delta": 120, "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 2, "offset_ms": 126, "device": "mouse", "action": "mouse_wheel", "control": "wheel", "delta": 120, "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 3, "offset_ms": 420, "device": "mouse", "action": "mouse_wheel", "control": "wheel", "delta": -120, "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 4, "offset_ms": 432, "device": "mouse", "action": "mouse_wheel", "control": "wheel", "delta": -120, "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 5, "offset_ms": 445, "device": "mouse", "action": "mouse_wheel", "control": "wheel", "delta": -120, "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 6, "offset_ms": 458, "device": "mouse", "action": "mouse_wheel", "control": "wheel", "delta": -120, "x": 100, "y": 100, "coordinate_space": "bound_client"},
    ]
    episode = build_human_demonstration_episode(
        episode_id="hd3.wheel.bursts",
        session_id="hd3.wheel.bursts.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=70_000,
        ended_at_ms=71_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=raw,
        scene_anchors=[
            _scene(0, 0, "before", stage="before", cursor_x=0),
            _scene(1, 300, "during", stage="scroll", cursor_x=100),
            _scene(2, 1_000, "after", stage="after", cursor_x=100),
        ],
        recorded_at_ms=72_000,
    )
    projection = hd3.project_human_demonstration_segments(episode)
    profile = projection["empirical_profile"]
    assert profile["mouse_wheel"]["event_count"] == 7
    assert profile["mouse_wheel"]["gesture_count"] == 2
    assert [x["event_count"] for x in profile["mouse_wheel"]["gestures"]] == [3, 4]
    assert [x["total_delta"] for x in profile["mouse_wheel"]["gestures"]] == [360, -480]
    atomic = [
        x for x in projection["segment_candidates"]
        if x["candidate_kind"] == "interaction_atom"
        and x["low_level_input_summary"].get("atom_kind") == "mouse_wheel_gesture"
    ]
    assert len(atomic) == 2
    assert atomic[0]["raw_event_sequences"] == [0, 1, 2]
    assert atomic[1]["raw_event_sequences"] == [3, 4, 5, 6]
    assert projection["residual_evidence"] == []


def test_hd3_stationary_and_episode_relative_micro_motion_stay_as_residual_evidence() -> None:
    raw = [
        {"sequence": 0, "offset_ms": 100, "device": "mouse", "action": "mouse_move", "control": "", "x": 100, "y": 100, "coordinate_space": "bound_client"},
        {"sequence": 1, "offset_ms": 120, "device": "mouse", "action": "mouse_move", "control": "", "x": 500, "y": 300, "coordinate_space": "bound_client"},
        {"sequence": 2, "offset_ms": 400, "device": "mouse", "action": "mouse_move", "control": "", "x": 500, "y": 300, "coordinate_space": "bound_client"},
        {"sequence": 3, "offset_ms": 420, "device": "mouse", "action": "mouse_move", "control": "", "x": 500, "y": 300, "coordinate_space": "bound_client"},
        {"sequence": 4, "offset_ms": 700, "device": "mouse", "action": "mouse_move", "control": "", "x": 500, "y": 300, "coordinate_space": "bound_client"},
        {"sequence": 5, "offset_ms": 715, "device": "mouse", "action": "mouse_move", "control": "", "x": 502, "y": 300, "coordinate_space": "bound_client"},
        {"sequence": 6, "offset_ms": 1_000, "device": "mouse", "action": "mouse_move", "control": "", "x": 502, "y": 300, "coordinate_space": "bound_client"},
        {"sequence": 7, "offset_ms": 1_020, "device": "mouse", "action": "mouse_move", "control": "", "x": 900, "y": 600, "coordinate_space": "bound_client"},
    ]
    episode = build_human_demonstration_episode(
        episode_id="hd3.motion.noise",
        session_id="hd3.motion.noise.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=80_000,
        ended_at_ms=82_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=raw,
        scene_anchors=[
            _scene(0, 0, "before", stage="before", cursor_x=0),
            _scene(1, 600, "during", stage="mid", cursor_x=500),
            _scene(2, 2_000, "after", stage="after", cursor_x=900),
        ],
        recorded_at_ms=83_000,
    )
    projection = hd3.project_human_demonstration_segments(episode)
    profile = projection["empirical_profile"]
    assert profile["mouse_move"]["stroke_count"] == 4
    assert profile["mouse_move"]["candidate_eligible_stroke_count"] == 2
    assert profile["mouse_move"]["residual_stroke_count"] == 2
    classes = [stroke["motion_evidence_class"] for stroke in profile["mouse_move"]["strokes"]]
    assert classes == [
        "informative_motion_fragment",
        "stationary_motion_observation",
        "micro_motion_fragment",
        "informative_motion_fragment",
    ]
    residual = projection["residual_evidence"]
    assert len(residual) == 2
    assert [x["motion_evidence_class"] for x in residual] == [
        "stationary_motion_observation",
        "micro_motion_fragment",
    ]
    assert all(x["scene_context"]["anchor_sequences"] for x in residual)
    assert all(x["raw_evidence_preserved"] is True for x in residual)


def test_hd3_candidate_plus_residual_provenance_covers_every_raw_event_exactly_once_at_atomic_layer() -> None:
    episode = _real_like_episode()
    events = deepcopy(episode["input_events"])
    events.append({
        "sequence": len(events),
        "offset_ms": 1_700,
        "device": "mouse",
        "action": "mouse_down",
        "control": "left",
        "x": 160,
        "y": 95,
        "coordinate_space": "bound_client",
    })
    altered = build_human_demonstration_episode(
        episode_id="hd3.coverage",
        session_id="hd3.coverage.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=90_000,
        ended_at_ms=92_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=events,
        scene_anchors=deepcopy(episode["scene_anchors"]),
        recorded_at_ms=93_000,
    )
    projection = hd3.project_human_demonstration_segments(altered)
    atomic_sequences = {
        seq
        for candidate in projection["segment_candidates"]
        if candidate["candidate_kind"] == "interaction_atom"
        for seq in candidate["raw_event_sequences"]
    }
    residual_sequences = {
        seq for residual in projection["residual_evidence"] for seq in residual["raw_event_sequences"]
    }
    assert not (atomic_sequences & residual_sequences)
    assert atomic_sequences | residual_sequences == set(range(len(events)))
    assert projection["raw_event_provenance_coverage_complete"] is True
    assert projection["residual_evidence_preserved"] is True


def test_hd3_validator_rejects_residual_promoted_into_candidate_overlap() -> None:
    episode = _real_like_episode()
    events = deepcopy(episode["input_events"])
    events.append({
        "sequence": len(events),
        "offset_ms": 1_700,
        "device": "keyboard",
        "action": "key_down",
        "control": "VK_F1",
    })
    altered = build_human_demonstration_episode(
        episode_id="hd3.residual.overlap",
        session_id="hd3.residual.overlap.session",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=100_000,
        ended_at_ms=102_000,
        environment_ref="fixture",
        window_binding_ref="fixture",
        input_events=events,
        scene_anchors=deepcopy(episode["scene_anchors"]),
        recorded_at_ms=103_000,
    )
    projection = hd3.project_human_demonstration_segments(altered)
    assert projection["residual_evidence"]
    tampered = deepcopy(projection)
    residual_sequence = tampered["residual_evidence"][0]["raw_event_sequences"][0]
    atomic = next(x for x in tampered["segment_candidates"] if x["candidate_kind"] == "interaction_atom")
    atomic["raw_event_sequences"] = sorted(set(atomic["raw_event_sequences"] + [residual_sequence]))
    # Recompute hash so the validator reaches the provenance fence rather than
    # failing only because the projection hash changed.
    semantic = deepcopy(tampered)
    semantic.pop("projection_hash", None)
    tampered["projection_hash"] = hd3._sha256(semantic)
    with pytest.raises(hd3.HumanDemonstrationSegmentationError, match="HD3_ELIGIBLE_RESIDUAL_EVENT_OVERLAP"):
        hd3.validate_human_demonstration_segmentation_projection(tampered)
