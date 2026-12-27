from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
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
from automation_studio.resident_ambient_grounding_review_bridge import (
    AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
    AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
    AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
)
from automation_studio import supervised_typed_semantic_transition_proposal as hd9c


def _canonical_json(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(payload) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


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
        episode_id=f"hd9c.fixture.{tag}",
        session_id=f"hd9c.fixture.session.{tag}",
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
    return project_human_demonstration_semantic_transition_hypotheses(transition, visual_transition)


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


def _manual_projection(
    tmp_path: Path,
    *,
    disposition: str = "grounded",
    before: str = "Inventory panel is closed.",
    after: str = "Inventory panel is visible.",
    duplicate: bool = False,
    label: str = "inventory_visibility_change",
):
    source = _hd9a_source(tmp_path, duplicate=duplicate)
    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(source)
    review["human_review_completed"] = True
    item = review["review_items"][0]
    item["review_disposition"] = disposition
    if disposition == "grounded":
        item["human_semantic_label"] = label
        item["human_transition_description"] = "The reviewed interface changes from inventory closed to inventory visible."
        item["human_before_state_description"] = before
        item["human_after_state_description"] = after
        item["human_notes"] = "Explicit human wording only."
    elif disposition == "reject":
        item["human_notes"] = "This repeated pattern should not receive semantic grounding."
    return hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)


def _ambient_receipt(
    *,
    disposition: str = "grounded",
    before: str = "Map overlay is absent.",
    after: str = "Map overlay is visible.",
    ambiguous: bool = False,
    suffix: str = "a",
):
    evidence = {
        "schema": AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
        "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
        "source_pattern_hash": "sha256:" + ("1" * 63) + suffix[0],
        "source_pattern_candidate_id": f"ambient.pattern.{suffix}",
        "transition_support_signature_hash": "sha256:" + ("2" * 63) + suffix[0],
        "application_scope": r"c:\games\ambient-demo.exe",
        "source_learning_session_ids": [f"ambient.{suffix}.1", f"ambient.{suffix}.2", f"ambient.{suffix}.3"],
        "source_learning_provenance_hashes": [
            "sha256:" + "3" * 64,
            "sha256:" + "4" * 64,
            "sha256:" + "5" * 64,
        ],
        "review_disposition": disposition,
        "human_semantic_label": "map_visibility_change" if disposition == "grounded" else "",
        "human_transition_description": "The application changes from no map overlay to a visible map overlay." if disposition == "grounded" else "",
        "human_before_state_description": before if disposition == "grounded" else "",
        "human_after_state_description": after if disposition == "grounded" else "",
        "human_notes": "Human interpretation only." if disposition == "grounded" else ("Not semantically useful." if disposition == "reject" else ""),
        "human_authored": True,
        "human_review_completed": True,
        "within_session_transition_identity_ambiguous": ambiguous,
        "within_session_transition_choice_performed": False,
        "ambient_pattern_rewritten_as_hd9a": False,
        "ambient_pattern_rewritten_as_human_demonstration": False,
        "semantic_grounding_verified": False,
        "human_claim_is_semantic_truth": False,
        "semantic_identity_inferred": False,
        "semantic_effect_inferred": False,
        "causal_attribution_claimed": False,
        "capability_candidate_formed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    evidence["evidence_hash"] = _digest(evidence)
    receipt = {
        "schema": AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
        "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
        "request_id": f"ambient.review.{suffix}",
        "review_source_kind": "ambient_stable_recurrence_pattern",
        "human_review_completed_at_ms": 123456,
        "ambient_semantic_grounding_evidence": evidence,
        "semantic_truth_claimed": False,
        "capability_candidate_formed": False,
        "runner_invoked": False,
        "input_dispatched": False,
    }
    receipt["receipt_hash"] = _digest(receipt)
    return receipt


def test_manual_grounded_before_after_becomes_one_structurally_typed_proposal(tmp_path: Path) -> None:
    source = _manual_projection(tmp_path)
    projection = hd9c.project_supervised_typed_semantic_transition_proposals(manual_hd9b_projections=[source])
    assert projection["typed_semantic_transition_proposal_count"] == 1
    proposal = projection["typed_semantic_transition_proposals"][0]
    assert proposal["source_kind"] == hd9c.SOURCE_KIND_MANUAL_HD9B
    assert proposal["before_state"]["state_role"] == "before"
    assert proposal["after_state"]["state_role"] == "after"
    assert proposal["natural_language_predicate_parsing_performed"] is False
    assert proposal["semantic_transition_verified"] is False
    assert proposal["semantic_effect_proposal_formed"] is True
    assert proposal["semantic_effect_verified"] is False
    assert projection["capability_candidate_formed"] is False


def test_grounded_without_explicit_state_pair_remains_refinement_residual(tmp_path: Path) -> None:
    source = _manual_projection(tmp_path, before="", after="")
    projection = hd9c.project_supervised_typed_semantic_transition_proposals(manual_hd9b_projections=[source])
    assert projection["typed_semantic_transition_proposal_count"] == 0
    assert projection["grounded_but_typed_state_detail_incomplete_count"] == 1
    assert projection["typed_semantic_transition_residuals"][0]["residual_reason"] == hd9c.RESIDUAL_MISSING_STATE_PAIR


def test_rejected_and_deferred_human_review_remain_non_grounded_residuals(tmp_path: Path) -> None:
    rejected = _manual_projection(tmp_path / "rejected", disposition="reject")
    deferred = _manual_projection(tmp_path / "deferred", disposition="defer")
    projection = hd9c.project_supervised_typed_semantic_transition_proposals(manual_hd9b_projections=[rejected, deferred])
    assert projection["typed_semantic_transition_proposal_count"] == 0
    assert projection["human_review_rejected_count"] == 1
    assert projection["human_review_deferred_count"] == 1
    assert {x["residual_reason"] for x in projection["typed_semantic_transition_residuals"]} == {
        hd9c.RESIDUAL_REJECTED,
        hd9c.RESIDUAL_DEFERRED,
    }


def test_ambient_grounded_receipt_expands_reviewed_pattern_into_independent_session_subjects_without_hd9a_rewrite() -> None:
    receipt = _ambient_receipt()
    projection = hd9c.project_supervised_typed_semantic_transition_proposals(ambient_gr2_receipts=[receipt])
    assert projection["typed_semantic_transition_proposal_count"] == 3
    proposals = projection["typed_semantic_transition_proposals"]
    assert {proposal["source_kind"] for proposal in proposals} == {hd9c.SOURCE_KIND_AMBIENT_GR2}
    assert all(proposal["source_provenance_refs"]["application_scope"].endswith("ambient-demo.exe") for proposal in proposals)
    assert {proposal["source_provenance_refs"]["source_learning_session_id"] for proposal in proposals} == {
        "ambient.a.1", "ambient.a.2", "ambient.a.3"
    }
    assert all(proposal["source_provenance_refs"]["ambient_pattern_session_subject_expansion"] is True for proposal in proposals)
    assert len({proposal["source_subject_id"] for proposal in proposals}) == 3
    assert projection["manual_hd9b_source_count"] == 0
    assert projection["ambient_gr2_source_count"] == 1


def test_same_human_label_across_manual_and_ambient_sources_is_not_merged_into_identity(tmp_path: Path) -> None:
    manual = _manual_projection(tmp_path)
    review = manual["source_human_review"]
    review["review_items"][0]["human_semantic_label"] = "shared_label"
    source = manual["source_hd9a_projection"]
    manual = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)
    ambient = _ambient_receipt()
    evidence = ambient["ambient_semantic_grounding_evidence"]
    evidence["human_semantic_label"] = "shared_label"
    evidence_no_hash = dict(evidence)
    evidence_no_hash.pop("evidence_hash", None)
    evidence["evidence_hash"] = _digest(evidence_no_hash)
    ambient_no_hash = dict(ambient)
    ambient_no_hash.pop("receipt_hash", None)
    ambient["receipt_hash"] = _digest(ambient_no_hash)
    projection = hd9c.project_supervised_typed_semantic_transition_proposals(
        manual_hd9b_projections=[manual], ambient_gr2_receipts=[ambient]
    )
    assert projection["typed_semantic_transition_proposal_count"] == 4
    assert projection["human_label_equality_is_semantic_identity_truth"] is False
    assert projection["cross_source_semantic_identity_merge_performed"] is False


def test_source_identity_ambiguity_survives_typed_structuring_without_hidden_choice(tmp_path: Path) -> None:
    manual = _manual_projection(tmp_path, duplicate=True)
    assert manual["supervised_semantic_grounding_claims"][0]["within_episode_member_identity_ambiguous"] is True
    ambient = _ambient_receipt(ambiguous=True)
    projection = hd9c.project_supervised_typed_semantic_transition_proposals(
        manual_hd9b_projections=[manual], ambient_gr2_receipts=[ambient]
    )
    assert len(projection["typed_semantic_transition_proposals"]) == 4
    assert all(item["source_identity_ambiguity_present"] is True for item in projection["typed_semantic_transition_proposals"])
    assert all(item["source_identity_choice_performed"] is False for item in projection["typed_semantic_transition_proposals"])


def test_duplicate_exact_source_is_rejected_instead_of_double_counted(tmp_path: Path) -> None:
    manual = _manual_projection(tmp_path)
    with pytest.raises(hd9c.SupervisedTypedSemanticTransitionProposalError, match="HD9C_DUPLICATE_SOURCE_HASH"):
        hd9c.project_supervised_typed_semantic_transition_proposals(manual_hd9b_projections=[manual, manual])


def test_ambient_receipt_and_evidence_hash_tamper_fail_closed() -> None:
    receipt = _ambient_receipt()
    tampered_evidence = deepcopy(receipt)
    tampered_evidence["ambient_semantic_grounding_evidence"]["human_semantic_label"] = "tampered"
    with pytest.raises(hd9c.SupervisedTypedSemanticTransitionProposalError):
        hd9c.project_supervised_typed_semantic_transition_proposals(ambient_gr2_receipts=[tampered_evidence])
    tampered_receipt = deepcopy(receipt)
    tampered_receipt["request_id"] = "tampered"
    with pytest.raises(hd9c.SupervisedTypedSemanticTransitionProposalError):
        hd9c.project_supervised_typed_semantic_transition_proposals(ambient_gr2_receipts=[tampered_receipt])


def test_projection_is_deterministic_across_source_order_and_validator_recomputes(tmp_path: Path) -> None:
    manual_a = _manual_projection(tmp_path / "a")
    manual_b = _manual_projection(tmp_path / "b", label="inventory_visibility_change_variant")
    first = hd9c.project_supervised_typed_semantic_transition_proposals(manual_hd9b_projections=[manual_a, manual_b])
    second = hd9c.project_supervised_typed_semantic_transition_proposals(manual_hd9b_projections=[manual_b, manual_a])
    assert first == second
    assert hd9c.validate_supervised_typed_semantic_transition_proposals(first) == first


def test_validator_rejects_typed_truth_or_capability_escalation_even_if_projection_hash_is_recomputed(tmp_path: Path) -> None:
    manual = _manual_projection(tmp_path)
    projection = hd9c.project_supervised_typed_semantic_transition_proposals(manual_hd9b_projections=[manual])
    tampered = deepcopy(projection)
    tampered["typed_semantic_transition_proposals"][0]["semantic_transition_verified"] = True
    without_hash = deepcopy(tampered)
    without_hash.pop("projection_hash", None)
    tampered["projection_hash"] = _digest(without_hash)
    with pytest.raises(hd9c.SupervisedTypedSemanticTransitionProposalError, match="HD9C_PROJECTION_RECOMPUTE_MISMATCH"):
        hd9c.validate_supervised_typed_semantic_transition_proposals(tampered)


def test_hd9c_architecture_guard_has_no_runner_capture_input_registry_or_model_authority_and_cli_help_works() -> None:
    source = Path("automation_studio/supervised_typed_semantic_transition_proposal.py").read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "learned_capability_registry",
        "CaptureService",
        "input_backend",
        "pyautogui",
        "ollama",
        "OpenAI",
        "SemanticActionExecutor",
    )
    for token in forbidden:
        assert token not in source
    result = subprocess.run(
        [sys.executable, "tools/hd9c_supervised_typed_semantic_transition_proposal.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "--ambient-receipt" in result.stdout
