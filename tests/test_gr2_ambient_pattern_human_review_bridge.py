from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
import pytest

from automation_studio.learning_session_provenance import (
    LEARNING_PURPOSE_VALIDATION,
    LearningSessionService,
)
from automation_studio.resident_ambient_grounding_review_bridge import (
    AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
    ResidentAmbientGroundingReviewBridgeError,
    ResidentAmbientGroundingReviewBridgeService,
)
from automation_studio.resident_ambient_learning_evidence_consolidation import (
    ResidentAmbientLearningEvidenceConsolidationService,
)
from automation_studio.resident_grounding_review_ingress import ResidentGroundingReviewIngressService
from automation_studio.resident_learning_orchestration import AmbientLearningObservationRepository
from automation_studio.resident_local_control import (
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_GROUNDING_REVIEW_RECEIPT,
    CONTROL_GROUNDING_REVIEW_STATUS,
    CONTROL_GROUNDING_REVIEW_SUBMIT,
    ResidentLocalControlServer,
)


class _Clock:
    def __init__(self, value: int = 1_000_000) -> None:
        self.value = value

    def __call__(self) -> int:
        return int(self.value)

    def advance(self, value: int) -> None:
        self.value += int(value)


def _file_hex(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _png(path: Path, *, rect: tuple[int, int, int, int] | None, value: int) -> None:
    image = Image.new("RGB", (64, 48), (0, 0, 0))
    if rect is not None:
        draw = ImageDraw.Draw(image)
        draw.rectangle(rect, fill=(value, value // 2, min(255, value + 20)))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")


def _paired(path: Path, sequence: int) -> dict[str, Any]:
    return {
        "ok": True,
        "reason": "READY",
        "scene_state": {
            "fresh": True,
            "observation_id": f"scene.{sequence}",
            "frame_id": f"frame.{sequence}",
            "observed_at_ms": 1_000 + sequence,
        },
        "artifacts": [{
            "path": str(path),
            "sha256": _file_hex(path),
            "mime_type": "image/png",
            "width": 64,
            "height": 48,
            "byte_size": path.stat().st_size,
            "role": "foreground_window",
            "source_frame_manifest": {"frame_id": f"frame.{sequence}"},
            "source_region_screen": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
            "source_region_frame": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
        }],
        "single_detached_source_frame": True,
        "second_capture_producer": False,
        "execution_authority": False,
        "input_authority": False,
    }


def _add_session(
    repo: AmbientLearningObservationRepository,
    service: ResidentAmbientLearningEvidenceConsolidationService,
    root: Path,
    *,
    index: int,
    purpose: str = "product_learning",
    alternating: bool = False,
) -> None:
    exe = r"C:\Games\ambient-review-demo.exe"
    hwnd = 4100 + index
    pid = 810 + index
    current = {"hwnd": hwnd, "process_id": pid, "process_executable": exe, "title": "ignored"}
    clock = _Clock(1_000_000 + index * 20_000)
    learning = LearningSessionService(
        foreground_provider=lambda: {"current": dict(current)},
        idle_probe=lambda: 999_999,
        now_ms=clock,
    )
    learning.begin_ambient(
        session_id=f"ambient.review.{index}",
        allowed_process_executables=[exe],
        idle_threshold_ms=60_000,
        purpose=purpose,
    )
    provenance = learning.provenance()
    eligibility = learning.current_eligibility(refresh=True)
    rects = [None, (8, 8, 23, 23)] if not alternating else [None, (8, 8, 23, 23), None, (8, 8, 23, 23)]
    for step, rect in enumerate(rects):
        path = root / f"s{index}-{step}.png"
        _png(path, rect=rect, value=120 + index * 20)
        clock.advance(1000)
        receipt = repo.append(
            learning_provenance=provenance,
            eligibility=eligibility,
            foreground=current,
            paired_evidence=_paired(path, index * 10 + step),
            recorded_at_ms=clock(),
        ).to_dict()
        service.enqueue_ambient_observation_receipt(receipt, learning_provenance=provenance)


def _build(
    tmp_path: Path,
    *,
    with_bridge: bool = True,
    ambiguous_first: bool = False,
    purpose: str = "product_learning",
):
    repo = AmbientLearningObservationRepository(tmp_path / "ambient")
    bridge = ResidentAmbientGroundingReviewBridgeService(tmp_path / "bridge", now_ms=_Clock()) if with_bridge else None
    service = ResidentAmbientLearningEvidenceConsolidationService(
        tmp_path / "consolidation",
        ambient_observation_repository_root=repo.root,
        now_ms=_Clock(),
        poll_interval_ms=100,
        grounding_review_bridge=bridge,
    )
    for index in range(3):
        _add_session(repo, service, tmp_path / "source", index=index, purpose=purpose, alternating=ambiguous_first and index == 0)
    result = service.process_pending_once()
    return repo, service, bridge, result


def test_three_product_ambient_sessions_auto_submit_one_ls4_pattern_to_gr2_queue(tmp_path: Path) -> None:
    _repo, service, bridge, result = _build(tmp_path)
    assert result["materialized_stable_pattern_count"] == 1
    assert bridge is not None
    pending = bridge.pending()
    assert pending["pending_request_count"] == 1
    request = pending["pending_requests"][0]
    assert request["review_source_kind"] == "ambient_stable_recurrence_pattern"
    assert request["review_context"]["distinct_learning_session_count"] == 3
    status = service.status()
    assert status["grounding_review_bridge_available"] is True
    assert status["grounding_review_submitted_pattern_count"] == 1
    assert status["stable_patterns"][0]["grounding_review_submitted"] is True


def test_grounded_ambient_review_materializes_ambient_specific_evidence_not_hd9b(tmp_path: Path) -> None:
    _repo, _service, bridge, _result = _build(tmp_path)
    assert bridge is not None
    request = bridge.pending()["pending_requests"][0]
    response = bridge.submit_decision(
        request_id=request["request_id"],
        review_subject_id=request["review_subject_id"],
        review_disposition="grounded",
        human_semantic_label="ambient_ui_change",
        human_transition_description="The observed application repeatedly changes within the same bounded region.",
        human_notes="Human-authored interpretation only.",
    )
    evidence = response["finalized_ambient_semantic_grounding_evidence"]
    assert evidence["schema"] == AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA
    assert evidence["human_claim_is_semantic_truth"] is False
    assert evidence["semantic_grounding_verified"] is False
    assert evidence["ambient_pattern_rewritten_as_hd9a"] is False
    assert evidence["ambient_pattern_rewritten_as_human_demonstration"] is False
    assert evidence["capability_candidate_formed"] is False
    assert "hd9b_projection" not in bridge.receipt(request["request_id"])


def test_ambient_reject_and_defer_text_rules_are_fail_closed(tmp_path: Path) -> None:
    _repo, _service, bridge, _result = _build(tmp_path)
    assert bridge is not None
    request = bridge.pending()["pending_requests"][0]
    with pytest.raises(ResidentAmbientGroundingReviewBridgeError, match="GR2_REJECT_HUMAN_NOTES_REQUIRED"):
        bridge.submit_decision(request_id=request["request_id"], review_subject_id=request["review_subject_id"], review_disposition="reject")
    with pytest.raises(ResidentAmbientGroundingReviewBridgeError, match="GR2_DEFER_HUMAN_TEXT_FORBIDDEN"):
        bridge.submit_decision(
            request_id=request["request_id"], review_subject_id=request["review_subject_id"],
            review_disposition="defer", human_notes="later",
        )


def test_ambient_within_session_transition_ambiguity_survives_human_grounding_without_member_choice(tmp_path: Path) -> None:
    _repo, _service, bridge, _result = _build(tmp_path, ambiguous_first=True)
    assert bridge is not None
    request = bridge.pending()["pending_requests"][0]
    assert request["review_context"]["within_session_transition_identity_ambiguous"] is True
    response = bridge.submit_decision(
        request_id=request["request_id"], review_subject_id=request["review_subject_id"],
        review_disposition="grounded", human_semantic_label="repeated_change",
        human_transition_description="A repeated anonymous visual change pattern.",
    )
    evidence = response["finalized_ambient_semantic_grounding_evidence"]
    assert evidence["within_session_transition_identity_ambiguous"] is True
    assert evidence["within_session_transition_choice_performed"] is False


def test_validation_ambient_sessions_never_form_review_eligible_stable_pattern(tmp_path: Path) -> None:
    _repo, service, bridge, _result = _build(tmp_path, purpose=LEARNING_PURPOSE_VALIDATION)
    assert bridge is not None
    assert service.status()["stable_pattern_count"] == 0
    assert bridge.pending()["pending_request_count"] == 0


def test_reprocessing_is_idempotent_and_does_not_duplicate_gr2_request(tmp_path: Path) -> None:
    _repo, service, bridge, _result = _build(tmp_path)
    assert bridge is not None
    assert bridge.status()["request_count"] == 1
    service.process_pending_once()
    assert bridge.status()["request_count"] == 1


def test_durable_ambient_pattern_source_tamper_fails_before_review_completion(tmp_path: Path) -> None:
    _repo, _service, bridge, _result = _build(tmp_path)
    assert bridge is not None
    request = bridge.pending()["pending_requests"][0]
    source = next((tmp_path / "bridge" / "sources").glob("*.json"))
    payload = json.loads(source.read_text(encoding="utf-8"))
    payload["application_scope"] = r"c:\tampered.exe"
    source.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with pytest.raises(ResidentAmbientGroundingReviewBridgeError):
        bridge.submit_decision(
            request_id=request["request_id"], review_subject_id=request["review_subject_id"],
            review_disposition="reject", human_notes="should fail first",
        )


def test_resident_existing_grounding_review_surface_unifies_manual_and_ambient_requests(tmp_path: Path) -> None:
    _repo, _service, ambient_bridge, _result = _build(tmp_path)
    assert ambient_bridge is not None
    manual = ResidentGroundingReviewIngressService(tmp_path / "manual", now_ms=_Clock())
    server = ResidentLocalControlServer(
        object(), object(), state_dir=tmp_path / "resident", request_process_stop=lambda _reason: None,
        started_at_ms=1, now_ms=_Clock(), grounding_review_ingress_service=manual,
        ambient_grounding_review_bridge_service=ambient_bridge,
    )
    status = server._dispatch(CONTROL_GROUNDING_REVIEW_STATUS, {})
    assert status["human_review_surface_unified"] is True
    assert status["pending_request_count"] == 1
    pending = server._dispatch(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": 10})
    assert pending["pending_request_count"] == 1
    request = pending["pending_requests"][0]
    result = server._dispatch(CONTROL_GROUNDING_REVIEW_SUBMIT, {
        "request_id": request["request_id"],
        "stable_recurrence_core_candidate_id": request["review_subject_id"],
        "review_disposition": "reject",
        "human_notes": "Not worth semantic grounding.",
    })
    assert result["state"] == "COMPLETED"
    receipt = server._dispatch(CONTROL_GROUNDING_REVIEW_RECEIPT, {"request_id": request["request_id"]})
    assert receipt["ambient_semantic_grounding_evidence"]["review_disposition"] == "reject"


def test_gr2_architecture_guard_has_no_hd9a_synthesis_runner_capture_input_registry_or_model_imports() -> None:
    source = Path("automation_studio/resident_ambient_grounding_review_bridge.py").read_text(encoding="utf-8")
    forbidden = (
        "human_demonstration_stable_recurrence_core_evidence",
        "prepare_human_demonstration_supervised_semantic_grounding_review",
        "runtime_plan.runner",
        "learned_capability_registry",
        "HumanDemonstrationEpisodeEvidenceStore",
        "CaptureService",
        "input_backend",
        "pyautogui",
        "ollama",
        "OpenAI",
    )
    for token in forbidden:
        assert token not in source
