from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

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
from automation_studio import human_demonstration_stable_recurrence_core_evidence as hd9a


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _write_image(path: Path, *, square: tuple[int, int, int, int] | None, foreground) -> None:
    image = Image.new("RGB", (64, 48), (245, 245, 245))
    if square is not None:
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
    duplicate_same_signature_atoms: bool = False,
):
    root = tmp_path / tag
    root.mkdir(parents=True)

    if duplicate_same_signature_atoms:
        image_specs = [None, square, None]
        anchor_offsets = [0, 250, 750]
        phases = ["before", "during", "after"]
        raw_events = [
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
            {"sequence": 2, "offset_ms": 500, "device": "keyboard", "action": "key_down", "control": "VK_D"},
            {"sequence": 3, "offset_ms": 540, "device": "keyboard", "action": "key_up", "control": "VK_D"},
        ]
    else:
        image_specs = [None, square]
        anchor_offsets = [0, duration_ms]
        phases = ["before", "after"]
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
            {"sequence": sequence, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": sequence + 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
        ])

    paths: list[Path] = []
    anchors = []
    for index, (image_square, offset_ms, phase) in enumerate(zip(image_specs, anchor_offsets, phases)):
        path = root / f"anchor_{index}.png"
        _write_image(path, square=image_square, foreground=foreground)
        paths.append(path)
        anchors.append(
            make_scene_anchor(
                sequence=index,
                offset_ms=offset_ms,
                phase=phase,
                scene_state_id=f"scene.{tag}.{index}",
                scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []},
            )
        )

    episode = build_human_demonstration_episode(
        episode_id=f"hd9a.fixture.{tag}",
        session_id=f"hd9a.fixture.session.{tag}",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000 + len(tag) * 100,
        ended_at_ms=10_000 + len(tag) * 100 + duration_ms,
        environment_ref=f"fixture.environment.{tag}",
        window_binding_ref="fixture.window",
        input_events=raw_events,
        scene_anchors=anchors,
        artifact_hashes=[_sha(path) for path in paths],
        recorded_at_ms=20_000 + len(tag) * 100,
    )

    visual_anchors = []
    for index, (scene, path) in enumerate(zip(anchors, paths)):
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
    expected = 2 if duplicate_same_signature_atoms else 1
    assert projection["semantic_transition_hypothesis_count"] == expected
    if duplicate_same_signature_atoms:
        assert len({
            item["transition_support_signature_hash"]
            for item in projection["semantic_transition_hypotheses"]
        }) == 1
    return episode, projection


def _hd8c(tmp_path: Path, specs):
    episodes = []
    projections = []
    for spec in specs:
        episode, projection = _build_hd7(tmp_path, **spec)
        episodes.append(episode)
        projections.append(projection)
    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    return episodes, consolidated


def test_hd9a_three_independent_exact_signature_recurrence_becomes_one_grounding_review_core(tmp_path: Path) -> None:
    _episodes, source = _hd8c(tmp_path, [
        {"tag": "core-a", "square": (8, 8, 22, 20)},
        {"tag": "core-bb", "square": (8, 8, 22, 20)},
        {"tag": "core-ccc", "square": (8, 8, 22, 20)},
    ])
    projection = hd9a.project_human_demonstration_stable_recurrence_core_evidence(source)
    assert projection["stable_recurrence_core_candidate_count"] == 1
    candidate = projection["stable_recurrence_core_candidates"][0]
    assert candidate["distinct_episode_count"] == 3
    assert candidate["total_member_hypothesis_option_count"] == 3
    assert candidate["exact_cross_episode_pair_evidence_count"] == 3
    assert candidate["all_cross_episode_pair_evidence_exact"] is True
    assert candidate["semantic_grounding_review_candidate"] is True
    assert candidate["semantic_identity_claimed"] is False
    assert candidate["capability_candidate_formed"] is False


def test_hd9a_four_episode_exact_recurrence_stays_one_signature_core_not_combinatorial_triangles(tmp_path: Path) -> None:
    _episodes, source = _hd8c(tmp_path, [
        {"tag": "four-a", "square": (8, 8, 22, 20)},
        {"tag": "four-bb", "square": (8, 8, 22, 20)},
        {"tag": "four-ccc", "square": (8, 8, 22, 20)},
        {"tag": "four-dddd", "square": (8, 8, 22, 20)},
    ])
    projection = hd9a.project_human_demonstration_stable_recurrence_core_evidence(source)
    assert projection["stable_recurrence_core_candidate_count"] == 1
    candidate = projection["stable_recurrence_core_candidates"][0]
    assert candidate["distinct_episode_count"] == 4
    assert candidate["exact_cross_episode_pair_evidence_count"] == 6
    assert candidate["source_hd8c_recurrence_set_candidate_count"] >= 1


def test_hd9a_same_signature_multiplicity_inside_each_episode_is_preserved_as_options_not_identity_choice(tmp_path: Path) -> None:
    _episodes, source = _hd8c(tmp_path, [
        {"tag": "multi-a", "square": (8, 8, 22, 20), "duplicate_same_signature_atoms": True},
        {"tag": "multi-bb", "square": (8, 8, 22, 20), "duplicate_same_signature_atoms": True},
        {"tag": "multi-ccc", "square": (8, 8, 22, 20), "duplicate_same_signature_atoms": True},
    ])
    projection = hd9a.project_human_demonstration_stable_recurrence_core_evidence(source)
    assert projection["stable_recurrence_core_candidate_count"] == 1
    candidate = projection["stable_recurrence_core_candidates"][0]
    assert candidate["distinct_episode_count"] == 3
    assert candidate["total_member_hypothesis_option_count"] == 6
    assert candidate["exact_cross_episode_pair_evidence_count"] == 12
    assert candidate["within_episode_member_identity_ambiguous"] is True
    assert [item["member_hypothesis_option_count"] for item in candidate["episode_member_options"]] == [2, 2, 2]
    assert projection["stable_recurrence_core_within_episode_ambiguity_count"] == 3
    assert projection["within_episode_member_choice_performed"] is False


def test_hd9a_compatible_but_non_exact_recurrence_is_residual_not_core(tmp_path: Path) -> None:
    _episodes, source = _hd8c(tmp_path, [
        {"tag": "mixed-a", "square": (8, 8, 22, 20)},
        {"tag": "mixed-bb", "square": (10, 8, 24, 20)},
        {"tag": "mixed-ccc", "square": (12, 8, 26, 20)},
    ])
    assert source["consolidated_recurrence_set_candidate_count"] >= 1
    projection = hd9a.project_human_demonstration_stable_recurrence_core_evidence(source)
    assert projection["stable_recurrence_core_candidate_count"] == 0
    assert projection["mixed_signature_recurrence_residual_count"] >= 1
    assert projection["compatible_recurrence_promoted_to_core"] is False
    assert all(
        item["stable_exact_signature_core_formed_from_whole_set"] is False
        for item in projection["mixed_signature_recurrence_residuals"]
    )


def test_hd9a_two_episode_evidence_never_becomes_a_stable_core(tmp_path: Path) -> None:
    _episodes, source = _hd8c(tmp_path, [
        {"tag": "pair-a", "square": (8, 8, 22, 20)},
        {"tag": "pair-bb", "square": (8, 8, 22, 20)},
    ])
    projection = hd9a.project_human_demonstration_stable_recurrence_core_evidence(source)
    assert projection["stable_recurrence_core_candidate_count"] == 0
    assert projection["semantic_grounding_review_queue_prepared"] is False
    assert projection["capability_candidate_formed"] is False


def test_hd9a_projection_is_deterministic_across_independent_source_input_order(tmp_path: Path) -> None:
    specs = [
        {"tag": "order-a", "square": (8, 8, 22, 20), "duration_ms": 1000, "stationary_mouse_samples": 0},
        {"tag": "order-bb", "square": (8, 8, 22, 20), "duration_ms": 1400, "stationary_mouse_samples": 5},
        {"tag": "order-ccc", "square": (8, 8, 22, 20), "duration_ms": 1800, "stationary_mouse_samples": 9},
    ]
    episodes_a = []
    projections_a = []
    for spec in specs:
        episode, projection = _build_hd7(tmp_path / "left", **spec)
        episodes_a.append(episode)
        projections_a.append(projection)
    aligned_a = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections_a)
    recurrent_a = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned_a)
    consolidated_a = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent_a)
    first = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated_a)

    projections_b = []
    for spec in reversed(specs):
        _episode, projection = _build_hd7(tmp_path / "right", **spec)
        projections_b.append(projection)
    aligned_b = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections_b)
    recurrent_b = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned_b)
    consolidated_b = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent_b)
    second = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated_b)

    assert first["stable_recurrence_core_candidate_count"] == second["stable_recurrence_core_candidate_count"] == 1
    assert [
        item["transition_support_signature_hash"] for item in first["stable_recurrence_core_candidates"]
    ] == [
        item["transition_support_signature_hash"] for item in second["stable_recurrence_core_candidates"]
    ]


def test_hd9a_mixed_signature_diagnostic_retention_is_bounded_without_promoting_or_rejecting_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _episodes, source = _hd8c(tmp_path, [
        {"tag": "bounded-a", "square": (8, 8, 22, 20)},
        {"tag": "bounded-bb", "square": (10, 8, 24, 20)},
        {"tag": "bounded-ccc", "square": (12, 8, 26, 20)},
    ])
    monkeypatch.setattr(hd9a, "MAX_MIXED_SIGNATURE_RESIDUAL_DETAILS", 0)
    projection = hd9a.project_human_demonstration_stable_recurrence_core_evidence(source)
    assert projection["mixed_signature_recurrence_residual_count"] >= 1
    assert projection["mixed_signature_recurrence_residual_retained_count"] == 0
    assert projection["mixed_signature_recurrence_residuals_truncated"] is True
    assert projection["mixed_signature_counterevidence_reconstructable_from_source"] is True
    assert projection["stable_recurrence_core_candidate_count"] == 0


def test_hd9a_validator_rejects_authority_escalation_even_if_projection_hash_is_recomputed(tmp_path: Path) -> None:
    _episodes, source = _hd8c(tmp_path, [
        {"tag": "tamper-a", "square": (8, 8, 22, 20)},
        {"tag": "tamper-bb", "square": (8, 8, 22, 20)},
        {"tag": "tamper-ccc", "square": (8, 8, 22, 20)},
    ])
    projection = hd9a.project_human_demonstration_stable_recurrence_core_evidence(source)
    tampered = deepcopy(projection)
    tampered["capability_candidate_formed"] = True
    payload_without_hash = {key: value for key, value in tampered.items() if key != "projection_hash"}
    tampered["projection_hash"] = hd9a._sha256(payload_without_hash)
    with pytest.raises(hd9a.HumanDemonstrationStableRecurrenceCoreEvidenceError, match="AUTHORITY_FENCE"):
        hd9a.validate_human_demonstration_stable_recurrence_core_evidence(tampered)


def test_hd9a_has_no_registry_runner_capture_input_or_model_authority_and_launcher_is_source_first() -> None:
    source = Path(hd9a.__file__).read_text(encoding="utf-8")
    for token in (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "learned_capability_registry",
        "semantic_composition_planner",
        "SendInput",
        "pyautogui",
        "pynput",
        "SetWindowsHookEx",
        "WindowsGraphicsCapture",
        "FrameLease",
    ):
        assert token not in source
    root = Path(hd9a.__file__).resolve().parents[1]
    launcher = (root / "scripts" / "run_hd9a_stable_recurrence_core_evidence_keep_open.bat").read_text(encoding="utf-8")
    assert "test_hd9a_stable_recurrence_core_evidence.py" in launcher
    assert "tools\\hd9a_human_demonstration_stable_recurrence_core_evidence.py" in launcher
    assert "semantic grounding review" in launcher.lower()


def test_hd9a_direct_script_entry_bootstraps_project_root_and_help_works() -> None:
    root = Path(hd9a.__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "tools/hd9a_human_demonstration_stable_recurrence_core_evidence.py", "--help"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Koyori HD9A stable recurrence-core evidence" in completed.stdout
