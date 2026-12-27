from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

import automation_studio.human_demonstration_episode_segmentation as hd3
import automation_studio.human_demonstration_segment_transition_evidence as hd4
import automation_studio.human_demonstration_segment_visual_transition_evidence as hd6
import automation_studio.human_demonstration_semantic_transition_hypothesis as hd7
from automation_studio.human_demonstration_episode_evidence import build_human_demonstration_episode, make_scene_anchor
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
        scene_state_id=f"scene.hd7.{sequence}",
        scene_state={"fresh": True, "facts": {"stage": stage}, "entities": []},
    )


def _write_png(path: Path, square: tuple[int, int, int, int] | None) -> None:
    image = Image.new("RGB", (64, 48), (245, 245, 245))
    if square is not None:
        ImageDraw.Draw(image).rectangle(square, fill=(20, 40, 220))
    image.save(path, format="PNG")


def _fixture(tmp_path: Path, *, no_final_pixel_change: bool = False, state_bearing_change: bool = True):
    root = tmp_path / "evidence"
    artifacts = root / "visual_anchor_artifacts"
    artifacts.mkdir(parents=True)
    paths = [artifacts / f"f{index}.png" for index in range(4)]
    _write_png(paths[0], None)
    _write_png(paths[1], (8, 8, 22, 20))
    _write_png(paths[2], (8, 8, 22, 20))
    _write_png(paths[3], (8, 8, 22, 20) if no_final_pixel_change else (28, 16, 48, 36))

    stages = ["idle", "one", "one", "two"] if state_bearing_change else ["steady"] * 4
    anchors = [
        _scene(0, 0, "before", stage=stages[0]),
        _scene(1, 200, "during", stage=stages[1]),
        _scene(2, 600, "during", stage=stages[2]),
        _scene(3, 1_000, "after", stage=stages[3]),
    ]
    episode = build_human_demonstration_episode(
        episode_id="hd7.fixture",
        session_id="hd7.fixture.session",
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
        scene_anchors=anchors,
        artifact_hashes=[_sha(path) for path in paths],
        recorded_at_ms=12_000,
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
            "artifact_relative_path": str(path.relative_to(root)).replace("\\", "/"),
            "artifact_byte_size": path.stat().st_size,
            "artifact_width": 64,
            "artifact_height": 48,
            "artifact_mime_type": "image/png",
            "artifact_role": "foreground_window",
            "source_artifact_id": f"fixture.visual.{index}",
            "source_frame_manifest": {"frame_id": f"frame:{index}"},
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
    visual_transition = hd6.project_human_demonstration_segment_visual_transitions(
        episode, segmentation, transition, visual_record, visual_artifact_root=root
    )
    hypothesis = hd7.project_human_demonstration_semantic_transition_hypotheses(transition, visual_transition)
    return transition, visual_transition, hypothesis


def test_hd7_forms_anonymous_hypotheses_only_for_state_or_pixel_supported_segments(tmp_path: Path) -> None:
    _hd4, hd6_projection, projection = _fixture(tmp_path)
    pixel_supported = sum(1 for item in hd6_projection["segment_visual_transition_evidence"] if item["pixel_change_observed"])
    # Every fixture segment also has state-bearing facts.stage evidence, so all are eligible.
    assert projection["semantic_transition_hypothesis_count"] == projection["source_segment_count"]
    assert projection["insufficient_transition_support_count"] == 0
    assert pixel_supported > 0
    for item in projection["semantic_transition_hypotheses"]:
        assert item["semantic_transition_hypothesis_formed"] is True
        assert item["semantic_label"] == ""
        assert item["semantic_label_inferred"] is False
        assert item["causal_attribution_claimed"] is False
        assert item["capability_candidate_formed"] is False


def test_hd7_visual_only_support_is_valid_when_hd4_has_no_state_bearing_paths(tmp_path: Path) -> None:
    transition, visual, projection = _fixture(tmp_path, state_bearing_change=False)
    assert transition["segments_with_state_bearing_change"] == 0
    assert projection["semantic_transition_hypothesis_count"] > 0
    assert all(item["support_kind"] == "visual_pixel_transition_only" for item in projection["semantic_transition_hypotheses"])

def test_hd7_accounts_for_no_support_segments_as_insufficient_without_dropping_them(tmp_path: Path) -> None:
    _transition, _visual, projection = _fixture(
        tmp_path, no_final_pixel_change=True, state_bearing_change=False
    )
    assert projection["every_source_segment_accounted_for_exactly_once"] is True
    assert projection["insufficient_transition_support_count"] >= 1
    assert projection["semantic_transition_hypothesis_count"] + projection["insufficient_transition_support_count"] == projection["source_segment_count"]

def test_hd7_transition_support_signature_excludes_episode_and_raw_density_identity(tmp_path: Path) -> None:
    _transition, _visual, projection = _fixture(tmp_path)
    item = projection["semantic_transition_hypotheses"][0]
    signature = item["transition_support_signature"]
    text = str(signature)
    assert projection["source_episode_id"] not in text
    assert item["segment_candidate_id"] not in text
    assert "raw_event_sequences" not in signature
    assert "artifact_sha256" not in text
    assert hd7._sha256(signature) == item["transition_support_signature_hash"]


def test_hd7_overlap_is_preserved_as_causal_competition_not_resolved(tmp_path: Path) -> None:
    _transition, _visual, projection = _fixture(tmp_path)
    ambiguous = [item for item in projection["semantic_transition_hypotheses"] if item["causal_ambiguity_present"]]
    assert ambiguous
    for item in ambiguous:
        assert item["competing_supported_segment_candidate_ids"]
        assert item["causal_attribution_claimed"] is False


def test_hd7_projection_is_deterministic_and_tamper_evident(tmp_path: Path) -> None:
    transition, visual, projection = _fixture(tmp_path)
    second = hd7.project_human_demonstration_semantic_transition_hypotheses(deepcopy(transition), deepcopy(visual))
    assert second == projection
    broken = deepcopy(projection)
    broken["semantic_transition_hypotheses"][0]["semantic_label"] = "OpenMenu"
    raw = dict(broken); raw.pop("projection_hash", None); broken["projection_hash"] = hd7._sha256(raw)
    with pytest.raises(hd7.HumanDemonstrationSemanticTransitionHypothesisError, match="HD7_SEMANTIC_LABEL_FORBIDDEN"):
        hd7.validate_human_demonstration_semantic_transition_hypothesis_projection(broken)


def test_hd7_rejects_hd4_hd6_hash_link_mismatch(tmp_path: Path) -> None:
    transition, visual, _projection = _fixture(tmp_path)
    broken = deepcopy(visual)
    broken["source_segment_transition_projection_hash"] = "sha256:" + "0" * 64
    raw = dict(broken); raw.pop("projection_hash", None); broken["projection_hash"] = hd6._sha256(raw)
    with pytest.raises(hd7.HumanDemonstrationSemanticTransitionHypothesisError, match="HD7_HD6_HD4_HASH_LINK_MISMATCH"):
        hd7.project_human_demonstration_semantic_transition_hypotheses(transition, broken)


def test_hd7_authority_fences_remain_false(tmp_path: Path) -> None:
    _transition, _visual, projection = _fixture(tmp_path)
    false_fields = (
        "semantic_label_inferred", "causal_attribution_claimed", "semantic_effect_inferred",
        "semantic_precondition_inferred", "cleanup_semantics_inferred", "cross_episode_alignment_performed",
        "cross_episode_verified", "capability_candidate_formed", "capability_induction_performed",
        "promotion_performed", "registry_mutated", "blueprint_materialized", "runtime_plan_constructed",
        "runner_invoked", "capture_owned", "second_capture_producer", "input_observed", "input_dispatched",
    )
    for key in false_fields:
        assert projection[key] is False
    assert hd7.validate_human_demonstration_semantic_transition_hypothesis_projection(projection) == projection


def test_hd7_module_has_no_registry_runtime_capture_input_or_model_authority_imports() -> None:
    source = Path(hd7.__file__).read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner", "canonical_application_run_service", "learned_capability_registry",
        "learned_capability_semantic_contract", "ollama", "OpenAI", "SendInput", "pyautogui", "pynput",
        "SetWindowsHookEx", "capture_session", "FrameLease",
    )
    for token in forbidden:
        assert token not in source
    assert "anonymous* transition hypotheses" in source or "anonymous transition hypotheses" in source or "anonymous*" in source
