from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any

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
from automation_studio.human_demonstration_segment_visual_transition_evidence import project_human_demonstration_segment_visual_transitions
from automation_studio.human_demonstration_semantic_transition_hypothesis import project_human_demonstration_semantic_transition_hypotheses
from automation_studio import human_demonstration_cross_episode_alignment_evidence as hd8a
from automation_studio import human_demonstration_cross_episode_recurrent_pattern_evidence as hd8b
from automation_studio import human_demonstration_cross_episode_recurrence_consolidation_evidence as hd8c
from automation_studio import human_demonstration_stable_recurrence_core_evidence as hd9a
from automation_studio.human_demonstration_supervised_semantic_grounding_evidence import validate_human_demonstration_supervised_semantic_grounding_evidence
from automation_studio.learning_session_provenance import (
    LEARNING_PURPOSE_PRODUCT,
    LEARNING_PURPOSE_VALIDATION,
    LearningSessionService,
    LearningTargetIdentity,
)
from automation_studio.resident_grounding_review_ingress import (
    REQUEST_COMPLETED,
    REQUEST_FILTERED,
    REQUEST_PENDING,
    ResidentGroundingReviewIngressError,
    ResidentGroundingReviewIngressService,
)
from automation_studio.resident_local_control import (
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_GROUNDING_REVIEW_RECEIPT,
    CONTROL_GROUNDING_REVIEW_STATUS,
    CONTROL_GROUNDING_REVIEW_SUBMIT,
    ResidentLocalControlServer,
)


class _Clock:
    def __init__(self, value: int = 50_000) -> None:
        self.value = value
    def __call__(self) -> int:
        self.value += 1
        return self.value


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _write_image(path: Path, *, square: tuple[int, int, int, int] | None) -> None:
    image = Image.new("RGB", (64, 48), (245, 245, 245))
    if square is not None:
        ImageDraw.Draw(image).rectangle(square, fill=(20, 40, 220))
    image.save(path, format="PNG")


def _build_hd7(tmp_path: Path, *, tag: str):
    root = tmp_path / tag
    root.mkdir(parents=True)
    before = root / "before.png"
    after = root / "after.png"
    _write_image(before, square=None)
    _write_image(after, square=(8, 8, 22, 20))
    anchors = [
        make_scene_anchor(sequence=0, offset_ms=0, phase="before", scene_state_id=f"scene.{tag}.0", scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []}),
        make_scene_anchor(sequence=1, offset_ms=1000, phase="after", scene_state_id=f"scene.{tag}.1", scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []}),
    ]
    episode = build_human_demonstration_episode(
        episode_id=f"gr1.fixture.{tag}",
        session_id=f"gr1.fixture.session.{tag}",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000 + len(tag) * 100,
        ended_at_ms=11_000 + len(tag) * 100,
        environment_ref=f"fixture.environment.{tag}",
        window_binding_ref="fixture.window",
        input_events=[
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
        ],
        scene_anchors=anchors,
        artifact_hashes=[_sha(before), _sha(after)],
        recorded_at_ms=20_000 + len(tag) * 100,
    )
    visual_anchors = []
    for index, (scene, path) in enumerate(zip(anchors, [before, after])):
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


def _hd9a_source(tmp_path: Path):
    projections = [_build_hd7(tmp_path, tag="a"), _build_hd7(tmp_path, tag="bb"), _build_hd7(tmp_path, tag="ccc")]
    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    source = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated)
    assert source["stable_recurrence_core_candidate_count"] == 1
    return source


def _provenance(*, purpose: str = LEARNING_PURPOSE_PRODUCT) -> dict[str, Any]:
    foreground = lambda: {
        "current": {
            "hwnd": 4242,
            "process_id": 77,
            "process_executable": r"C:\Games\demo.exe",
            "title": "Demo",
        }
    }
    learning = LearningSessionService(foreground_provider=foreground, now_ms=_Clock(10_000))
    learning.begin_manual(
        session_id="learning.manual.gr1",
        target=LearningTargetIdentity(
            hwnd=4242,
            process_id=77,
            process_executable=r"C:\Games\demo.exe",
            window_binding_ref="window.demo.exact",
        ),
        demonstration_intent="teach a meaningful action" if purpose == LEARNING_PURPOSE_PRODUCT else "validation only",
        purpose=purpose,
    )
    return learning.provenance()


def _ambient_provenance() -> dict[str, Any]:
    foreground = lambda: {
        "current": {
            "hwnd": 4242,
            "process_id": 77,
            "process_executable": r"C:\Games\demo.exe",
            "title": "Demo",
        }
    }
    learning = LearningSessionService(
        foreground_provider=foreground,
        idle_probe=lambda: 120_000,
        now_ms=_Clock(20_000),
    )
    learning.begin_ambient(
        session_id="learning.ambient.gr1",
        allowed_process_executables=[r"C:\Games\demo.exe"],
        idle_threshold_ms=60_000,
        purpose=LEARNING_PURPOSE_PRODUCT,
    )
    return learning.provenance()



def test_product_learning_enters_typed_pending_human_queue_without_json_edit(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    request = service.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=_provenance())
    assert request["state"] == REQUEST_PENDING
    assert request["human_review_required"] is True
    assert request["review_item_count"] == 1
    assert request["review_items"][0]["review_disposition"] == "pending"
    pending = service.pending()
    assert pending["pending_request_count"] == 1
    assert pending["manual_json_edit_required"] is False


def test_ambient_product_learning_can_enter_same_review_queue_with_distinct_provenance(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    request = service.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=_ambient_provenance())
    assert request["state"] == REQUEST_PENDING
    assert request["learning_provenance"]["learning_origin"] == "autonomous_ambient"
    assert request["learning_provenance"]["semantic_review_eligible"] is True
    assert request["learning_provenance"]["source_learning_provenance"]["ambient_automatic_input_dispatch"] is False


def test_exact_ls1_provenance_hash_tamper_is_rejected_before_queueing(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    provenance = _provenance()
    provenance["demonstration_intent"] = "tampered after hashing"
    with pytest.raises(ResidentGroundingReviewIngressError, match="GR1_SOURCE_LS1_PROVENANCE_HASH_MISMATCH"):
        service.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=provenance)


def test_validation_harness_is_filtered_before_human_queue_not_faked_as_human_reject(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    request = service.enqueue_hd9a_projection(
        _hd9a_source(tmp_path / "source"), learning_provenance=_provenance(purpose=LEARNING_PURPOSE_VALIDATION)
    )
    assert request["state"] == REQUEST_FILTERED
    assert request["filtered_before_human_queue"] is True
    assert service.pending()["pending_request_count"] == 0
    receipt = service.receipt(request["request_id"])
    assert receipt["human_semantic_rejection_claimed"] is False
    assert receipt["human_review_performed"] is False
    assert receipt["semantic_grounding_evidence_materialized"] is False


def test_submit_grounded_decision_finalizes_exact_hd9b_projection_and_immutable_receipt(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    request = service.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=_provenance())
    core_id = request["review_items"][0]["stable_recurrence_core_candidate_id"]
    result = service.submit_decision(
        request_id=request["request_id"],
        stable_recurrence_core_candidate_id=core_id,
        review_disposition="grounded",
        human_semantic_label="opened_inventory",
        human_transition_description="The reviewed target changes from the normal game view to the inventory view.",
        human_before_state_description="Normal game view.",
        human_after_state_description="Inventory visible.",
        human_notes="Explicit human teaching claim only.",
    )
    assert result["state"] == REQUEST_COMPLETED
    assert result["human_review_completed"] is True
    projection = result["finalized_hd9b_projection"]
    assert projection["supervised_semantic_grounding_claim_count"] == 1
    validate_human_demonstration_supervised_semantic_grounding_evidence(projection)
    receipt = service.receipt(request["request_id"])
    assert receipt["hd9b_projection"] == projection
    assert receipt["semantic_grounding_verified"] is False
    assert receipt["capability_candidate_formed"] is False


def test_reject_requires_reason_and_defer_requires_no_human_text(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    request = service.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=_provenance())
    core_id = request["review_items"][0]["stable_recurrence_core_candidate_id"]
    with pytest.raises(ResidentGroundingReviewIngressError, match="GR1_REJECT_HUMAN_NOTES_REQUIRED"):
        service.submit_decision(request_id=request["request_id"], stable_recurrence_core_candidate_id=core_id, review_disposition="reject")
    with pytest.raises(ResidentGroundingReviewIngressError, match="GR1_DEFER_HUMAN_TEXT_FORBIDDEN"):
        service.submit_decision(
            request_id=request["request_id"], stable_recurrence_core_candidate_id=core_id,
            review_disposition="defer", human_notes="maybe later"
        )


def test_explicit_reject_is_human_review_residual_not_semantic_truth(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    request = service.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=_provenance())
    core_id = request["review_items"][0]["stable_recurrence_core_candidate_id"]
    result = service.submit_decision(
        request_id=request["request_id"], stable_recurrence_core_candidate_id=core_id,
        review_disposition="reject", human_notes="This repeated shape is not meaningful enough to ground."
    )
    projection = result["finalized_hd9b_projection"]
    assert projection["supervised_semantic_grounding_claim_count"] == 0
    assert projection["rejected_stable_recurrence_core_candidate_ids"] == [core_id]
    assert projection["human_claim_is_semantic_truth"] is False


def test_durable_restart_recovers_request_and_receipt_without_replaying_human_review(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    first = ResidentGroundingReviewIngressService(root, now_ms=_Clock())
    request = first.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=_provenance())
    core_id = request["review_items"][0]["stable_recurrence_core_candidate_id"]
    first.submit_decision(
        request_id=request["request_id"], stable_recurrence_core_candidate_id=core_id,
        review_disposition="reject", human_notes="Not a meaningful product semantic transition."
    )
    second = ResidentGroundingReviewIngressService(root, now_ms=_Clock(90_000))
    assert second.request_snapshot(request["request_id"])["state"] == REQUEST_COMPLETED
    assert second.receipt(request["request_id"])["request_id"] == request["request_id"]


def test_durable_source_tamper_fails_closed_before_finalization(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    request = service.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=_provenance())
    source_path = next((tmp_path / "repo" / "sources").glob("*.json"))
    payload = source_path.read_text(encoding="utf-8")
    source_path.write_text(payload.replace('"proposal_only": true', '"proposal_only": false', 1), encoding="utf-8")
    core_id = request["review_items"][0]["stable_recurrence_core_candidate_id"]
    with pytest.raises(Exception):
        service.submit_decision(
            request_id=request["request_id"], stable_recurrence_core_candidate_id=core_id,
            review_disposition="reject", human_notes="Should fail before final projection."
        )


def test_resident_local_control_exposes_review_queue_and_typed_submit_but_no_member_selection_field(tmp_path: Path) -> None:
    service = ResidentGroundingReviewIngressService(tmp_path / "repo", now_ms=_Clock())
    request = service.enqueue_hd9a_projection(_hd9a_source(tmp_path / "source"), learning_provenance=_provenance())
    core_id = request["review_items"][0]["stable_recurrence_core_candidate_id"]
    server = ResidentLocalControlServer(
        object(), object(), state_dir=tmp_path / "resident", request_process_stop=lambda _reason: None,
        started_at_ms=1, now_ms=_Clock(), grounding_review_ingress_service=service,
    )
    status = server._dispatch(CONTROL_GROUNDING_REVIEW_STATUS, {})
    assert status["pending_request_count"] == 1
    pending = server._dispatch(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": 10})
    assert pending["pending_request_count"] == 1
    with pytest.raises(ValueError):
        server._dispatch(CONTROL_GROUNDING_REVIEW_SUBMIT, {
            "request_id": request["request_id"],
            "stable_recurrence_core_candidate_id": core_id,
            "review_disposition": "reject",
            "human_notes": "test",
            "selected_member_hypothesis_id": "forbidden.hidden.choice",
        })
    completed = server._dispatch(CONTROL_GROUNDING_REVIEW_SUBMIT, {
        "request_id": request["request_id"],
        "stable_recurrence_core_candidate_id": core_id,
        "review_disposition": "reject",
        "human_notes": "Human explicitly rejects this candidate.",
    })
    assert completed["state"] == REQUEST_COMPLETED
    receipt = server._dispatch(CONTROL_GROUNDING_REVIEW_RECEIPT, {"request_id": request["request_id"]})
    assert receipt["request_id"] == request["request_id"]


def test_gr1_source_guard_has_no_runtime_capture_input_registry_or_model_authority_imports() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "resident_grounding_review_ingress.py").read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner", "RuntimePlan", "InputOwnership", "capture_service", "CaptureService",
        "learned_capability_registry", "default_registry", "ollama", "model_provider", "automation_studio.input",
    )
    for token in forbidden:
        assert token not in source
    assert "project_human_demonstration_supervised_semantic_grounding_evidence" in source
    assert "validate_human_demonstration_supervised_semantic_grounding_evidence" in source
