from __future__ import annotations

from automation_studio.product_run_viewmodel import thaw_value

from copy import deepcopy
import time
from automation_studio.guided_teaching_product_postcondition_verification import GuidedTeachingProductPostconditionVerifier
from hashlib import sha256
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.guided_teaching_action_teaching import ACTION_CLICK, GuidedTeachingActionTeachingService
from automation_studio.guided_teaching_reviewed_consumer_dispatch_hub import GuidedTeachingReviewedConsumerDispatchHubService
from automation_studio.guided_teaching_learned_capability_semantic_reuse import (
    canonicalize_guided_teaching_learned_capability_semantics,
)
from automation_studio.guided_teaching_product_postcondition_verification import (
    guided_teaching_postcondition_contract_ref,
)
from automation_studio.guided_teaching_reviewed_learned_capability_dispatch import (
    DISPATCH_READY,
    DISPATCHED,
    GuidedTeachingReviewedLearnedCapabilityDispatchError,
    GuidedTeachingReviewedLearnedCapabilityDispatchService,
)
from automation_studio.guided_teaching_verified_feedback_candidate_review import (
    DECISION_APPROVE,
    DECISION_DEFER,
    GuidedTeachingVerifiedFeedbackCandidateReviewService,
)
from automation_studio.guided_teaching_verified_feedback_consumer_projection import (
    CONSUMER_LEARNED_CAPABILITY,
    READY_FOR_EXPLICIT_REVIEW_ADAPTER,
    GuidedTeachingVerifiedFeedbackConsumerProjectionService,
)
from automation_studio.guided_teaching_verified_learning_feedback import (
    CANDIDATE_LEARNED_CAPABILITY,
    GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
    GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA,
    TARGET_LEARNED_CAPABILITY,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.reviewed_learned_capability_admission import (
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
    ReviewedLearnedCapabilityAdmissionService,
)
from automation_studio.teaching_session import TeachingSessionService


_FEEDBACK_ID = "teaching.learning.feedback.gtl6.fixture"
_CANDIDATE_ID = "candidate.learned_capability.gtl6.fixture"


class _FakeGT4Verifier:
    def verify(self, **_kwargs):
        return {
            "ok": True,
            "verified": True,
            "verification_ref": "teaching-correction-verification:sha256:gtl6",
            "correction_evidence_ref": "teaching-correction:sha256:gtl6",
            "reobserve_probe_result_ref": "teaching-visual-probe-result:sha256:gtl6",
            "reobserve_evidence_refs": ["scene:evidence:gtl6"],
            "corrected_reference": {"artifact_role": "desktop_full"},
            "recognition": {"recognized": True, "confidence": 0.999},
            "grounding": {
                "grounded": True,
                "reason": "fresh_scene_artifact_identity_and_screen_region_proven",
                "screen_box": {"x": 100, "y": 200, "width": 40, "height": 20},
            },
            "probe_result": {
                "outcome": "GROUNDED",
                "inspection_source": {
                    "source_frame_manifest": {
                        "materialization_id": "scene.materialization.gtl6",
                        "source_generation": 5,
                        "backend_generation": 3,
                        "device_generation": 2,
                        "window_generation": 4,
                        "coordinate_space": "screen",
                        "frame_id": "frame.gtl6.1",
                    }
                },
            },
        }


def _typed_postcondition() -> dict:
    return {
        "scene_path": "ui.target_clicked",
        "operator": "eq",
        "expected": True,
        "require_fresh": True,
        "settle_seconds": 0.0,
    }


def _gt5_verified_blueprint(tmp_path: Path) -> tuple[Path, dict]:
    teaching = TeachingSessionService(now_ms=lambda: 1_789_200_000_000)
    teaching.start(session_id="teaching.gtl6", goal_ref="goal.gtl6", teaching_subject="click target")
    app = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=app)
    observations = 0
    def observe():
        nonlocal observations
        observations += 1
        return {"ok": True, "scene_state": {"fresh": True,
            "frame_id": f"typed.fixture.{observations}", "observed_at_ms": int(time.monotonic() * 1000),
            "ui": {"target_clicked": observations > 1}}}
    from tests.ic5_fixtures import recording_observation_port
    recording_observation_port(host, observe)
    inbox = ResidentRequestInbox(host, project_root=Path(__file__).resolve().parents[1])
    service = GuidedTeachingActionTeachingService(
        teaching_session_service=teaching,
        correction_verification_service=_FakeGT4Verifier(),  # type: ignore[arg-type]
        request_inbox=inbox,
        resident_host=host,
        materialization_root=tmp_path / "gt5_materialized",
        postcondition_verifier=GuidedTeachingProductPostconditionVerifier(host).verify,
        now_ms=lambda: 1_789_200_000_100,
    )
    try:
        result = service.attempt(
            session_id="teaching.gtl6",
            bundle_id="inspection.bundle.gtl6",
            human_instruction_ref="human-instruction:gtl6-click",
            action_kind=ACTION_CLICK,
            action_params={"button": "left", "duration": 0.0},
            expected_postcondition=_typed_postcondition(),
            execution_mode="dry_run",
            run_wait_timeout_ms=10_000,
        )
        assert result["ok"] is True, result
        path = Path(result["blueprint_path"])
        assert path.is_file()
        return path, deepcopy(result)
    finally:
        host.shutdown()


def _record(blueprint_path: Path, result: dict) -> dict:
    candidate = {
        "candidate_id": _CANDIDATE_ID,
        "candidate_kind": CANDIDATE_LEARNED_CAPABILITY,
        "target_authority": TARGET_LEARNED_CAPABILITY,
        "source_feedback_id": _FEEDBACK_ID,
        "source_refs": ["verification:gtl6", "receipt:gtl6", "postcondition:evidence:gtl6"],
        "review_required": True,
        "candidate_only": True,
        "authoritative": False,
        "automatic_promotion_performed": False,
    }
    run = deepcopy(result["run"])
    run["blueprint_path"] = str(blueprint_path)
    return {
        "schema": GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA,
        "contract": GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
        "feedback_id": _FEEDBACK_ID,
        "feedback_content_hash": "sha256:" + "6" * 64,
        "session_id": "teaching.gtl6",
        "source_session_revision": 21,
        "source_session_content_hash": "sha256:" + "7" * 64,
        "goal_ref": "goal.gtl6",
        "cognitive_state_ref": "",
        "teaching_subject": "gtl6 fixture",
        "correction_evidence_ref": "correction:gtl6",
        "correction_verification_ref": "verification:gtl6",
        "visual_verification": {"verified": True},
        "action_verification": {
            "present": True,
            "semantic_effect_verified": True,
            "run": run,
            "postcondition": deepcopy(result["postcondition"]),
            "result_ref": result["result_ref"],
            "registered_action_evidence": deepcopy(result["action_evidence"]),
            "canonical_owner_receipt": thaw_value(tuple(result["run"]["receipt_summary"])),
        },
        "source_refs": candidate["source_refs"],
        "candidates": [candidate],
        "durable_verified_learning_feedback": True,
        "public_structured_facts_only": True,
        "restart_safe_evidence_only": True,
        "downstream_review_required": True,
        "private_chain_of_thought_persisted": False,
        "training_dataset_mutated": False,
        "observer_profile_mutated": False,
        "model_resource_mutated": False,
        "strategy_memory_mutated": False,
        "learned_capability_mutated": False,
        "blueprint_mutated": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "shell_authority": False,
        "mcp_plugin_execution_authority": False,
        "automatic_promotion_performed": False,
        "committed_at_ms": 1,
    }


def _services(tmp_path: Path):
    blueprint_path, result = _gt5_verified_blueprint(tmp_path)
    source = _record(blueprint_path, result)
    library = LearnedBehaviorLibraryRepository(tmp_path / "learned_library")
    admission = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 3000)
    def _recent(limit: int):
        assert 1 <= limit <= 1000
        return {"repository_revision": 12, "records": [deepcopy(source)][-limit:]}

    def _exact(feedback_id: str):
        return {
            "found": feedback_id == _FEEDBACK_ID,
            "feedback_id": feedback_id,
            "record": deepcopy(source) if feedback_id == _FEEDBACK_ID else {},
            "durable": True,
            "read_only": True,
        }

    projection = GuidedTeachingVerifiedFeedbackConsumerProjectionService(
        recent_feedback=_recent,
        consumer_status_providers={
            CONSUMER_LEARNED_CAPABILITY: admission.status,
        },
    )
    review = GuidedTeachingVerifiedFeedbackCandidateReviewService(
        projection_service=projection,
        repository_root=tmp_path / "gtl2",
        now_ms=lambda: 1000,
    )
    dispatch = GuidedTeachingReviewedLearnedCapabilityDispatchService(
        review_service=review,
        recent_feedback=_recent,
        admission_service=admission,
        feedback_snapshot=_exact,
        repository_root=tmp_path / "gtl6",
        now_ms=lambda: 2000,
    )
    projection.register_review_adapter_status_provider(CONSUMER_LEARNED_CAPABILITY, dispatch.status)
    hub = GuidedTeachingReviewedConsumerDispatchHubService(review_service=review, route_services=[dispatch])
    return projection, review, library, admission, dispatch, hub, blueprint_path, result


def _approve(review: GuidedTeachingVerifiedFeedbackCandidateReviewService) -> dict:
    source = review.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)
    review.submit(
        feedback_id=_FEEDBACK_ID,
        candidate_id=_CANDIDATE_ID,
        decision=DECISION_APPROVE,
        expected_feedback_content_hash=source["feedback_content_hash"],
        expected_source_binding_hash=source["source_binding_hash"],
        expected_review_revision=0,
        review_note="admit exact verified learned capability",
    )
    return review.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)


def test_gtl6_gt5_verified_blueprint_contains_source_neutral_capability_export_before_admission(tmp_path: Path) -> None:
    _projection, review, _library, _admission, _dispatch, _hub, blueprint_path, result = _services(tmp_path)
    approved = _approve(review)
    project = load_blueprint_v2(blueprint_path)
    assert result["run"]["canonical_product_service"] is True
    assert result["run"]["unique_runner"] is True
    assert result["run"]["second_runner"] is False
    assert result["postcondition"]["observed"] is True
    assert project.blueprint_interface is not None
    assert len(project.project_capability_exports) == 1
    export = project.project_capability_exports[0]
    assert export.enabled is True
    assert export.capability_id.startswith("capability.guided_teaching.")
    assert export.metadata["schema"] == "dr3_source_neutral_capability_export_v0_1"
    assert export.metadata["realization_source_kind"] == "guided_teaching_action_instruction"
    provenance = export.metadata["source_authoring_provenance"]
    assert provenance["gt5"] is True
    assert provenance["capability_semantics"]["side_effect_policy"] == "SEND_INPUT"
    assert export.metadata["admission_performed"] is False


def test_gtl6_reviewed_admission_preserves_exact_blueprint_bytes_and_is_idempotent(tmp_path: Path) -> None:
    _projection, review, _library, _admission, _dispatch, _hub, blueprint_path, result = _services(tmp_path)
    approved = _approve(review)
    project = load_blueprint_v2(blueprint_path)
    export = project.project_capability_exports[0]
    provenance = export.metadata["source_authoring_provenance"]
    semantics = provenance["capability_semantics"]
    source_sha = "sha256:" + sha256(blueprint_path.read_bytes()).hexdigest()
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 9999)
    admission = {
        "schema": REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
        "contract": REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
        "source_kind": "guided_teaching_verified_feedback",
        "source_subject_id": _CANDIDATE_ID,
        "source_subject_hash": "sha256:" + "8" * 64,
        "source_refs": ["verification:gtl6", "receipt:gtl6"],
        "review_id": "review.gtl6.fixture",
        "review_revision": 1,
        "review_decided_at_ms": 1000,
        "capability_id": export.capability_id,
        "blueprint_path": str(blueprint_path),
        "blueprint_sha256": source_sha,
        "run_ref": result["run"]["run_id"],
        "semantic_contract": canonicalize_guided_teaching_learned_capability_semantics(
            semantics,
            result["postcondition"],
            source_run_id=result["run"]["run_id"],
        ),
        "human_review_approved": True,
        "verified_terminal_success": True,
        "semantic_effect_verified": True,
        "source_neutral": True,
        "source_blueprint_mutated": False,
        "hd12c_human_demonstration_relabelled": False,
        "source_specific_hd12c_route_reused": False,
        "automatic_promotion_requested": False,
    }
    admission.update(feedback_id=_FEEDBACK_ID, review_id=approved["review_id"],
        review_revision=approved["review_revision"], source_subject_hash=approved["source_binding_hash"])
    from automation_studio.guided_teaching_reviewed_learned_capability_dispatch import _guided_teaching_source
    admission["semantic_contract"] = _guided_teaching_source(_record(blueprint_path, result))["semantic_contract"]
    before = blueprint_path.read_bytes()
    first = service.admit(admission, review_owner=review)
    assert first["ok"] is True
    assert first["changed"] is True
    assert first["library_blueprint_sha256"] == source_sha
    assert Path(first["library_blueprint_path"]).read_bytes() == before
    assert blueprint_path.read_bytes() == before
    second = service.admit(admission, review_owner=review)
    assert second["ok"] is True
    assert second["idempotent"] is True
    assert second["library_revision"] == first["library_revision"]
    assert second["library_manifest_sha256"] == first["library_manifest_sha256"]


def test_gtl6_exact_approved_candidate_dispatches_once_via_source_neutral_route(tmp_path: Path) -> None:
    projection, review, library, _admission, dispatch, hub, blueprint_path, _result = _services(tmp_path)
    projected = projection.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)["candidate_projections"][0]
    assert projected["readiness"] == READY_FOR_EXPLICIT_REVIEW_ADAPTER
    assert projected["source_neutral_review_adapter_available"] is True
    assert "GTL1_HD12C_SOURCE_SPECIFIC_ROUTE_REUSE_FORBIDDEN" not in projected["blocking_reasons"]
    approved = _approve(review)
    snap = dispatch.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)
    assert snap["dispatch_state"] == DISPATCH_READY
    source_bytes = blueprint_path.read_bytes()
    result = hub.dispatch(
        feedback_id=_FEEDBACK_ID,
        candidate_id=_CANDIDATE_ID,
        expected_feedback_content_hash=approved["feedback_content_hash"],
        expected_source_binding_hash=approved["source_binding_hash"],
        expected_review_revision=approved["review_revision"],
    )
    assert result["consumer_dispatch_performed"] is True
    assert result["learned_capability_mutated"] is True
    assert result["multi_consumer_fanout_performed"] is False
    receipt = result["dispatch_receipt"]
    assert receipt["source_blueprint_sha256"] == receipt["library_blueprint_sha256"]
    assert Path(receipt["library_blueprint_path"]).read_bytes() == source_bytes
    assert blueprint_path.read_bytes() == source_bytes
    assert receipt["hd12c_human_demonstration_relabelled"] is False
    assert receipt["source_specific_hd12c_route_reused"] is False
    assert receipt["automatic_promotion_performed"] is False
    assert library.load().state["revision"] == 1
    again = hub.dispatch(
        feedback_id=_FEEDBACK_ID,
        candidate_id=_CANDIDATE_ID,
        expected_feedback_content_hash=approved["feedback_content_hash"],
        expected_source_binding_hash=approved["source_binding_hash"],
        expected_review_revision=approved["review_revision"],
    )
    assert again["idempotent"] is True
    assert again["learned_capability_mutated"] is False
    assert library.load().state["revision"] == 1
    assert dispatch.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)["dispatch_state"] == DISPATCHED


def test_gtl6_fails_closed_for_unapproved_stale_or_missing_verified_blueprint(tmp_path: Path) -> None:
    _projection, review, library, _admission, dispatch, hub, blueprint_path, _result = _services(tmp_path)
    source = review.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)
    review.submit(
        feedback_id=_FEEDBACK_ID,
        candidate_id=_CANDIDATE_ID,
        decision=DECISION_DEFER,
        expected_feedback_content_hash=source["feedback_content_hash"],
        expected_source_binding_hash=source["source_binding_hash"],
        expected_review_revision=0,
        review_note="not yet",
    )
    deferred = review.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)
    with pytest.raises(GuidedTeachingReviewedLearnedCapabilityDispatchError, match="GTL6_CURRENT_REVIEW_MUST_BE_APPROVE"):
        hub.dispatch(
            feedback_id=_FEEDBACK_ID,
            candidate_id=_CANDIDATE_ID,
            expected_feedback_content_hash=deferred["feedback_content_hash"],
            expected_source_binding_hash=deferred["source_binding_hash"],
            expected_review_revision=deferred["review_revision"],
        )
    assert library.load().state["revision"] == 0
    review.submit(
        feedback_id=_FEEDBACK_ID,
        candidate_id=_CANDIDATE_ID,
        decision=DECISION_APPROVE,
        expected_feedback_content_hash=deferred["feedback_content_hash"],
        expected_source_binding_hash=deferred["source_binding_hash"],
        expected_review_revision=deferred["review_revision"],
        review_note="approved now",
    )
    approved = review.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)
    with pytest.raises(GuidedTeachingReviewedLearnedCapabilityDispatchError, match="GTL6_SOURCE_BINDING_HASH_CONFLICT"):
        hub.dispatch(
            feedback_id=_FEEDBACK_ID,
            candidate_id=_CANDIDATE_ID,
            expected_feedback_content_hash=approved["feedback_content_hash"],
            expected_source_binding_hash="sha256:" + "f" * 64,
            expected_review_revision=approved["review_revision"],
        )
    blueprint_path.unlink()
    assert dispatch.snapshot(feedback_id=_FEEDBACK_ID, candidate_id=_CANDIDATE_ID)["dispatch_ready"] is False
    with pytest.raises(GuidedTeachingReviewedLearnedCapabilityDispatchError, match="GTL6_SAVED_BLUEPRINT_MISSING"):
        hub.dispatch(
            feedback_id=_FEEDBACK_ID,
            candidate_id=_CANDIDATE_ID,
            expected_feedback_content_hash=approved["feedback_content_hash"],
            expected_source_binding_hash=approved["source_binding_hash"],
            expected_review_revision=approved["review_revision"],
        )
    assert library.load().state["revision"] == 0


def test_gtl6_status_exposes_only_reviewed_library_membership_mutation_not_hd12c_runtime_or_auto_promotion(tmp_path: Path) -> None:
    _projection, _review, _library, admission, dispatch, hub, _blueprint_path, _result = _services(tmp_path)
    admission_status = admission.status()
    assert admission_status["source_neutral_reviewed_admission"] is True
    assert admission_status["source_blueprint_mutation_authority"] is False
    assert admission_status["registry_direct_mutation_authority"] is False
    assert admission_status["semantic_index_direct_mutation_authority"] is False
    assert admission_status["runtime_plan_authority"] is False
    assert admission_status["runner_authority"] is False
    assert admission_status["automatic_promotion_authority"] is False
    status = dispatch.status()
    assert status["learned_capability_mutation_authority"] is True
    assert status["hd12c_human_demonstration_relabel_authority"] is False
    assert status["source_specific_hd12c_route_reuse_authority"] is False
    assert status["source_blueprint_mutation_authority"] is False
    assert status["registry_direct_mutation_authority"] is False
    assert status["semantic_index_direct_mutation_authority"] is False
    assert status["runtime_plan_authority"] is False
    assert status["runner_authority"] is False
    assert status["input_authority"] is False
    assert status["shell_authority"] is False
    assert status["mcp_plugin_execution_authority"] is False
    assert status["automatic_promotion_authority"] is False
    assert hub.status()["opened_consumer_route_count"] == 1
    assert hub.status()["multi_consumer_fanout_authority"] is False
