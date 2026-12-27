from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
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
from automation_studio import human_demonstration_supervised_semantic_grounding_evidence as hd9b


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _write_image(path: Path, *, square: tuple[int, int, int, int] | None) -> None:
    image = Image.new("RGB", (64, 48), (245, 245, 245))
    if square is not None:
        ImageDraw.Draw(image).rectangle(square, fill=(20, 40, 220))
    image.save(path, format="PNG")


def _build_hd7(tmp_path: Path, *, tag: str, duplicate: bool = False):
    root = tmp_path / tag
    root.mkdir(parents=True)
    square = (8, 8, 22, 20)
    if duplicate:
        image_specs = [None, square, None]
        offsets = [0, 250, 750]
        phases = ["before", "during", "after"]
        raw_events = [
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
            {"sequence": 2, "offset_ms": 500, "device": "keyboard", "action": "key_down", "control": "VK_D"},
            {"sequence": 3, "offset_ms": 540, "device": "keyboard", "action": "key_up", "control": "VK_D"},
        ]
    else:
        image_specs = [None, square]
        offsets = [0, 1000]
        phases = ["before", "after"]
        raw_events = [
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
        ]

    paths: list[Path] = []
    anchors = []
    for index, (image_square, offset, phase) in enumerate(zip(image_specs, offsets, phases)):
        path = root / f"anchor_{index}.png"
        _write_image(path, square=image_square)
        paths.append(path)
        anchors.append(
            make_scene_anchor(
                sequence=index,
                offset_ms=offset,
                phase=phase,
                scene_state_id=f"scene.{tag}.{index}",
                scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []},
            )
        )

    episode = build_human_demonstration_episode(
        episode_id=f"hd9b.fixture.{tag}",
        session_id=f"hd9b.fixture.session.{tag}",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000 + len(tag) * 100,
        ended_at_ms=11_000 + len(tag) * 100,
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
    transition = project_human_demonstration_segment_transitions(episode, segmentation)
    visual_transition = project_human_demonstration_segment_visual_transitions(
        episode, segmentation, transition, visual_record, visual_artifact_root=root
    )
    projection = project_human_demonstration_semantic_transition_hypotheses(
        transition, visual_transition
    )
    assert projection["semantic_transition_hypothesis_count"] == (2 if duplicate else 1)
    return projection


def _hd9a_source(tmp_path: Path, *, duplicate: bool = False):
    projections = [
        _build_hd7(tmp_path, tag="a", duplicate=duplicate),
        _build_hd7(tmp_path, tag="bb", duplicate=duplicate),
        _build_hd7(tmp_path, tag="ccc", duplicate=duplicate),
    ]
    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    source = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated)
    assert source["stable_recurrence_core_candidate_count"] == 1
    return source


def _complete_review(source, *, disposition="grounded"):
    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(source)
    review["human_review_completed"] = True
    item = review["review_items"][0]
    item["review_disposition"] = disposition
    if disposition == "grounded":
        item["human_semantic_label"] = "visible_state_changed"
        item["human_transition_description"] = "The visible target changes from the reviewed before state to the reviewed after state."
        item["human_before_state_description"] = "Reviewed visible state before the transition."
        item["human_after_state_description"] = "Reviewed visible state after the transition."
        item["human_notes"] = "Human-authored wording only."
    elif disposition == "reject":
        item["human_notes"] = "The recurrence core is not semantically coherent enough to ground."
    return review


def test_hd9b_review_template_covers_every_core_and_starts_deferred(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path)
    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(source)
    assert review["review_item_count"] == source["stable_recurrence_core_candidate_count"] == 1
    assert review["human_review_completed"] is False
    item = review["review_items"][0]
    assert item["review_disposition"] == "defer"
    assert item["human_semantic_label"] == ""
    assert item["review_context"]["distinct_episode_count"] == 3
    assert item["review_context"]["source_segment_atom_kinds"] == ["keyboard_press"]


def test_hd9b_grounded_human_claim_is_recorded_but_never_semantic_truth(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path)
    review = _complete_review(source)
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)
    assert projection["supervised_semantic_grounding_claim_count"] == 1
    claim = projection["supervised_semantic_grounding_claims"][0]
    assert claim["human_authored"] is True
    assert claim["human_semantic_label"] == "visible_state_changed"
    assert claim["semantic_grounding_evidence_recorded"] is True
    assert claim["semantic_grounding_verified"] is False
    assert claim["human_claim_is_semantic_truth"] is False
    assert projection["semantic_effect_inferred"] is False
    assert projection["capability_candidate_formed"] is False


def test_hd9b_within_episode_member_ambiguity_survives_human_grounding_without_hidden_choice(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path, duplicate=True)
    assert source["stable_recurrence_core_candidates"][0]["within_episode_member_identity_ambiguous"] is True
    review = _complete_review(source)
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)
    claim = projection["supervised_semantic_grounding_claims"][0]
    assert claim["within_episode_member_identity_ambiguous"] is True
    assert claim["within_episode_member_choice_performed"] is False
    assert projection["within_episode_member_choice_performed"] is False


def test_hd9b_review_must_cover_every_core_exactly_once(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path)
    review = _complete_review(source)
    review["review_items"] = []
    review["review_item_count"] = 0
    with pytest.raises(hd9b.HumanDemonstrationSupervisedSemanticGroundingEvidenceError, match="COVER_EVERY_CORE"):
        hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)


def test_hd9b_defer_and_reject_are_explicit_residuals_not_grounding_claims(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path)
    deferred = _complete_review(source, disposition="defer")
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, deferred)
    assert projection["supervised_semantic_grounding_claim_count"] == 0
    assert projection["deferred_stable_recurrence_core_candidate_ids"]

    rejected = _complete_review(source, disposition="reject")
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, rejected)
    assert projection["supervised_semantic_grounding_claim_count"] == 0
    assert projection["rejected_stable_recurrence_core_candidate_ids"]
    assert projection["capability_candidate_formed"] is False


def test_hd9b_review_source_hash_signature_and_context_are_fail_closed(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path)
    review = _complete_review(source)
    tampered = deepcopy(review)
    tampered["source_hd9a_projection_hash"] = "sha256:" + "0" * 64
    with pytest.raises(hd9b.HumanDemonstrationSupervisedSemanticGroundingEvidenceError, match="SOURCE_HASH"):
        hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, tampered)

    tampered = deepcopy(review)
    tampered["review_items"][0]["transition_support_signature_hash"] = "sha256:" + "1" * 64
    with pytest.raises(hd9b.HumanDemonstrationSupervisedSemanticGroundingEvidenceError, match="SIGNATURE_HASH"):
        hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, tampered)

    tampered = deepcopy(review)
    tampered["review_items"][0]["review_context"]["source_segment_atom_kinds"] = ["invented"]
    with pytest.raises(hd9b.HumanDemonstrationSupervisedSemanticGroundingEvidenceError, match="CONTEXT_TAMPERED"):
        hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, tampered)


def test_hd9b_review_cannot_add_hidden_member_selection_or_capability_fields(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path, duplicate=True)
    review = _complete_review(source)
    review["review_items"][0]["selected_member_hypothesis_id"] = "fake"
    with pytest.raises(hd9b.HumanDemonstrationSupervisedSemanticGroundingEvidenceError, match="ITEM_SHAPE_INVALID"):
        hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)


def test_hd9b_grounded_review_requires_human_words_and_defer_requires_empty_words(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path)
    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(source)
    review["human_review_completed"] = True
    review["review_items"][0]["review_disposition"] = "grounded"
    with pytest.raises(hd9b.HumanDemonstrationSupervisedSemanticGroundingEvidenceError, match="REQUIRES_LABEL"):
        hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)

    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(source)
    review["human_review_completed"] = True
    review["review_items"][0]["human_notes"] = "hidden claim"
    with pytest.raises(hd9b.HumanDemonstrationSupervisedSemanticGroundingEvidenceError, match="DEFER_REVIEW"):
        hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)


def test_hd9b_projection_is_deterministic_and_validator_recomputes_source_plus_review(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path)
    review = _complete_review(source)
    first = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)
    second = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, deepcopy(review))
    assert first == second
    assert hd9b.validate_human_demonstration_supervised_semantic_grounding_evidence(first) == first


def test_hd9b_validator_rejects_authority_escalation_even_with_recomputed_hash(tmp_path: Path) -> None:
    source = _hd9a_source(tmp_path)
    review = _complete_review(source)
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)
    tampered = deepcopy(projection)
    tampered["capability_candidate_formed"] = True
    payload_without_hash = {key: value for key, value in tampered.items() if key != "projection_hash"}
    tampered["projection_hash"] = hd9b._sha256(payload_without_hash)
    with pytest.raises(hd9b.HumanDemonstrationSupervisedSemanticGroundingEvidenceError, match="AUTHORITY_FENCE"):
        hd9b.validate_human_demonstration_supervised_semantic_grounding_evidence(tampered)


def test_hd9b_has_no_registry_runner_capture_input_or_model_authority_and_cli_help_works() -> None:
    source_text = Path(hd9b.__file__).read_text(encoding="utf-8")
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
        "ollama",
        "openai",
    ):
        assert token not in source_text
    root = Path(hd9b.__file__).resolve().parents[1]
    launcher = (root / "scripts" / "run_hd9b_supervised_semantic_grounding_evidence_keep_open.bat").read_text(encoding="utf-8")
    assert "test_hd9b_supervised_semantic_grounding_evidence.py" in launcher
    assert "human words" in launcher.lower()

    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "tools/hd9b_human_demonstration_supervised_semantic_grounding_evidence.py", "--help"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Koyori HD9B supervised semantic grounding evidence" in completed.stdout
