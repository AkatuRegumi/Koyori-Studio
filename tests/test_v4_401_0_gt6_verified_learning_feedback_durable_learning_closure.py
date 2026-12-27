from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio.guided_teaching_action_teaching import (
    GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
    GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
)
from automation_studio.guided_teaching_correction_verification import (
    GUIDED_TEACHING_CORRECTION_VERIFICATION_CONTRACT,
    GUIDED_TEACHING_CORRECTION_VERIFICATION_SCHEMA,
)
from automation_studio.guided_teaching_verified_learning_feedback import (
    CANDIDATE_LEARNED_CAPABILITY,
    CANDIDATE_STRATEGY,
    CANDIDATE_TRAINING_CORRECTION,
    CANDIDATE_VISUAL_EXEMPLAR,
    GuidedTeachingLearningFeedbackError,
    GuidedTeachingVerifiedLearningFeedbackService,
)
from automation_studio.teaching_session import (
    ATTEMPT_ACTION,
    OUTCOME_LEARNED,
    STATE_ACTIVE,
    STATE_AWAITING_CORRECTION,
    STATE_COMPLETED,
    STATE_DIAGNOSING,
    STATE_VERIFYING,
    TeachingSessionService,
)


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _prepare_session(now=1_789_300_000_000):
    teaching = TeachingSessionService(now_ms=lambda: now)
    session = teaching.start(
        session_id="teaching.gt6",
        goal_ref="goal.gt6.open_target",
        cognitive_state_ref="cognitive.gt6.1",
        teaching_subject="identify and open the corrected target",
        reference_evidence_refs=["reference:image:gt6"],
    )
    session = teaching.transition(
        session_id="teaching.gt6",
        to_state=STATE_DIAGNOSING,
        reason_code="test_failure_diagnosis",
        expected_revision=session["session_revision"],
    )
    session = teaching.transition(
        session_id="teaching.gt6",
        to_state=STATE_AWAITING_CORRECTION,
        reason_code="test_awaiting_correction",
        expected_revision=session["session_revision"],
    )
    correction_ref = "teaching-correction-evidence:sha256:gt6-correction"
    session = teaching.record_human_correction(
        session_id="teaching.gt6",
        correction_kind="visual_target_bbox",
        subject_ref="probe:failed:gt6",
        evidence_refs=[correction_ref],
        summary="the human confirmed the exact target bbox",
        expected_revision=session["session_revision"],
    )
    session = teaching.transition(
        session_id="teaching.gt6",
        to_state=STATE_VERIFYING,
        reason_code="test_reobserve",
        expected_revision=session["session_revision"],
    )
    verification = _verification_payload(correction_ref)
    session = teaching.record_verification_reference(
        session_id="teaching.gt6",
        verification_ref=verification["verification_ref"],
        expected_revision=session["session_revision"],
    )
    session = teaching.transition(
        session_id="teaching.gt6",
        to_state=STATE_ACTIVE,
        reason_code="test_verified",
        expected_revision=session["session_revision"],
    )
    return teaching, session, verification


def _verification_payload(correction_ref: str) -> dict:
    payload = {
        "schema": GUIDED_TEACHING_CORRECTION_VERIFICATION_SCHEMA,
        "contract": GUIDED_TEACHING_CORRECTION_VERIFICATION_CONTRACT,
        "bundle_id": "inspection.bundle.gt6",
        "session_id": "teaching.gt6",
        "correction_evidence_ref": correction_ref,
        "source_probe_result_ref": "teaching-visual-probe-result:sha256:failed",
        "corrected_reference": {
            "artifact_role": "desktop_full",
            "source_frame_sha256": "sha256:" + "a" * 64,
            "bbox": {"x": 10, "y": 20, "width": 32, "height": 18},
        },
        "reobserve_probe_result_ref": "teaching-visual-probe-result:sha256:verified",
        "reobserve_evidence_refs": ["scene:evidence:fresh", "observer:evidence:matched"],
        "fresh_scene": {"frame_id": "frame.gt6.fresh", "source_generation": 7},
        "recognition": {"recognized": True, "confidence": 0.997},
        "grounding": {
            "grounded": True,
            "reason": "fresh_scene_artifact_identity_and_screen_region_proven",
            "screen_box": {"x": 100, "y": 200, "width": 32, "height": 18},
        },
        "outcome": "VERIFIED",
        "verified": True,
        "reason": "GT4_HUMAN_CORRECTION_FRESH_REOBSERVATION_GROUNDED",
        "fresh_observation_request_count": 1,
        "positive_verification_requires_grounding": True,
        "recognition_alone_is_verification": False,
        "execution_authority": False,
        "capture_authority": False,
        "model_provider_invocation_authority": False,
        "blueprint_mutation_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "shell_authority": False,
        "mcp_plugin_execution_authority": False,
        "model_promotion_authority": False,
        "strategy_memory_mutation_authority": False,
        "learned_capability_promotion_authority": False,
        "learning_promotion_authority": False,
    }
    semantic = deepcopy(payload)
    payload["created_at_ms"] = 1_789_300_000_050
    payload["verification_ref"] = "teaching-correction-verification:sha256:" + sha256(
        _canonical(semantic).encode("utf-8")
    ).hexdigest()
    payload["ok"] = True
    payload["probe_result"] = {"outcome": "GROUNDED"}
    payload["teaching_session"] = {"session_id": "teaching.gt6"}
    payload["second_capture_producer"] = False
    return payload


def _action_result(teaching: TeachingSessionService, verification: dict, *, postcondition=True, tmp_path: Path) -> dict:
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
    from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, save_blueprint_v2
    from automation_studio.blueprint_v2.models import Position
    from tests.ic5_fixtures import action_facts, owned_run
    path = tmp_path / "gt6.blueprint_v2.json"
    save_blueprint_v2(BlueprintV2Project(name="GT6 run", entry_node="action",
        nodes=[BlueprintV2Node("action", "core.log", "Action", Position(), {"message": "recording action"})]), path)
    owner, outcome = owned_run(path, "run.gt6.fixture")
    teaching.application_owner = owner
    facts = action_facts(owner, outcome, session_id="teaching.gt6", requested=postcondition,
        verification_ref=verification["verification_ref"])
    payload = facts["registered_action_evidence"]
    session = teaching.snapshot(session_id="teaching.gt6")["session"]
    session = teaching.record_attempt(session_id="teaching.gt6", attempt_kind=ATTEMPT_ACTION, outcome="SUCCEEDED",
        subject_ref="human-instruction:double-click-open", result_ref=facts["result_ref"],
        evidence_refs=[verification["verification_ref"]], reason_code="GT5_CANONICAL_ACTION_ATTEMPT_SUCCEEDED",
        expected_revision=session["session_revision"])
    return {"schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA, "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
        "ok": True, "stage": "completed", "verification": {"verification_ref": verification["verification_ref"]},
        "run": facts["run"], "postcondition": facts["postcondition"], "result_ref": facts["result_ref"],
        "action_evidence": payload, "teaching_session": session}


def _service(tmp_path: Path, teaching: TeachingSessionService):
    return GuidedTeachingVerifiedLearningFeedbackService(
        teaching_session_service=teaching,
        repository_root=tmp_path / "gt6_repo",
        application_run_owner=getattr(teaching, "application_owner", None),
        now_ms=lambda: 1_789_300_000_100,
    )


def test_gt6_visual_verified_feedback_is_durable_candidate_only_and_finalizes_session(tmp_path: Path) -> None:
    teaching, session, verification = _prepare_session()
    service = _service(tmp_path, teaching)
    result = service.commit(
        session_id="teaching.gt6",
        correction_verification=verification,
        expected_session_revision=session["session_revision"],
    )
    assert result["ok"] is True
    assert result["changed"] is True
    record = result["record"]
    kinds = {item["candidate_kind"] for item in record["candidates"]}
    assert kinds == {CANDIDATE_VISUAL_EXEMPLAR, CANDIDATE_TRAINING_CORRECTION}
    assert record["durable_verified_learning_feedback"] is True
    assert record["automatic_promotion_performed"] is False
    assert record["strategy_memory_mutated"] is False
    assert record["learned_capability_mutated"] is False
    assert result["teaching_session"]["state"] == STATE_COMPLETED
    assert result["teaching_session"]["outcome"] == OUTCOME_LEARNED
    assert result["learning_outcome_semantics"] == "durable_verified_feedback_recorded_not_downstream_truth_promoted"

    restarted = GuidedTeachingVerifiedLearningFeedbackService(
        teaching_session_service=TeachingSessionService(),
        repository_root=tmp_path / "gt6_repo",
    )
    recent = restarted.recent(limit=10)
    assert recent["count"] == 1
    assert recent["records"][0]["feedback_id"] == record["feedback_id"]
    assert restarted.status()["active_teaching_session_persisted"] is False


def test_gt6_verified_action_with_observed_postcondition_adds_strategy_and_capability_candidates(tmp_path: Path) -> None:
    teaching, _session, verification = _prepare_session()
    action = _action_result(teaching, verification, postcondition=True, tmp_path=tmp_path)
    current = teaching.snapshot(session_id="teaching.gt6")["session"]
    result = _service(tmp_path, teaching).commit(
        session_id="teaching.gt6",
        correction_verification=verification,
        action_result=action,
        expected_session_revision=current["session_revision"],
    )
    kinds = {item["candidate_kind"] for item in result["record"]["candidates"]}
    assert CANDIDATE_VISUAL_EXEMPLAR in kinds
    assert CANDIDATE_TRAINING_CORRECTION in kinds
    assert CANDIDATE_STRATEGY in kinds
    assert CANDIDATE_LEARNED_CAPABILITY in kinds
    assert result["record"]["action_verification"]["semantic_effect_verified"] is True
    persisted_run = result["record"]["action_verification"]["run"]
    assert persisted_run["verified_executable_identity"] == action["run"]["verified_executable_identity"]
    assert persisted_run["executable_identity_pinned_before_submission"] is True
    assert persisted_run["terminal_executable_identity_confirmed"] is True
    assert all(item["candidate_only"] is True for item in result["record"]["candidates"])
    assert all(item["review_required"] is True for item in result["record"]["candidates"])


def test_gt6_canonical_action_without_postcondition_does_not_claim_semantic_strategy_or_capability(tmp_path: Path) -> None:
    teaching, _session, verification = _prepare_session()
    action = _action_result(teaching, verification, postcondition=False, tmp_path=tmp_path)
    current = teaching.snapshot(session_id="teaching.gt6")["session"]
    result = _service(tmp_path, teaching).commit(
        session_id="teaching.gt6",
        correction_verification=verification,
        action_result=action,
        expected_session_revision=current["session_revision"],
    )
    kinds = {item["candidate_kind"] for item in result["record"]["candidates"]}
    assert kinds == {CANDIDATE_VISUAL_EXEMPLAR, CANDIDATE_TRAINING_CORRECTION}
    assert result["record"]["action_verification"]["present"] is True
    assert result["record"]["action_verification"]["semantic_effect_verified"] is False


def test_gt6_rejects_unverified_or_tampered_gt4_feedback_before_durable_write(tmp_path: Path) -> None:
    teaching, session, verification = _prepare_session()
    service = _service(tmp_path, teaching)
    bad = deepcopy(verification)
    bad["grounding"]["grounded"] = False
    with pytest.raises(GuidedTeachingLearningFeedbackError, match="GT6_GT4_VERIFICATION_REF_MISMATCH|GT6_GT4_FRESH_GROUNDING_REQUIRED"):
        service.commit(
            session_id="teaching.gt6",
            correction_verification=bad,
            expected_session_revision=session["session_revision"],
        )
    assert service.status()["record_count"] == 0


def test_gt6_rejects_action_result_not_registered_on_exact_teaching_session(tmp_path: Path) -> None:
    teaching, session, verification = _prepare_session()
    action = {
        "schema": GUIDED_TEACHING_ACTION_TEACHING_SCHEMA,
        "contract": GUIDED_TEACHING_ACTION_TEACHING_CONTRACT,
        "ok": True,
        "stage": "completed",
        "verification": {"verification_ref": verification["verification_ref"]},
        "run": {"lifecycle_state": "SUCCEEDED", "canonical_product_service": True, "unique_runner": True, "second_runner": False},
        "postcondition": {"requested": True, "observed": True, "evidence_refs": []},
        "result_ref": "teaching-action-attempt-result:sha256:not-registered",
    }
    with pytest.raises(GuidedTeachingLearningFeedbackError, match="GT6_GT5_ACTION_RESULT_NOT_REGISTERED_ON_SESSION"):
        _service(tmp_path, teaching).commit(
            session_id="teaching.gt6",
            correction_verification=verification,
            action_result=action,
            expected_session_revision=session["session_revision"],
        )


def test_gt6_commit_is_idempotent_after_terminalization_and_never_duplicates_record(tmp_path: Path) -> None:
    teaching, session, verification = _prepare_session()
    service = _service(tmp_path, teaching)
    first = service.commit(
        session_id="teaching.gt6",
        correction_verification=verification,
        expected_session_revision=session["session_revision"],
    )
    second = service.commit(
        session_id="teaching.gt6",
        correction_verification=verification,
    )
    assert first["changed"] is True
    assert second["changed"] is False
    assert second["idempotent"] is True
    assert second["record"]["feedback_id"] == first["record"]["feedback_id"]
    assert service.status()["record_count"] == 1
    assert service.status()["repository_revision"] == 1


def test_gt6_status_has_no_execution_or_downstream_truth_authority(tmp_path: Path) -> None:
    teaching, _session, _verification = _prepare_session()
    status = _service(tmp_path, teaching).status()
    assert status["durable"] is True
    assert status["verified_sources_only"] is True
    assert status["candidate_only_downstream_projection"] is True
    assert status["active_teaching_session_persisted"] is False
    assert status["runner_or_input_state_persisted"] is False
    assert status["private_chain_of_thought_persisted"] is False
    for key in (
        "training_dataset_mutation_authority",
        "observer_profile_mutation_authority",
        "model_resource_mutation_authority",
        "strategy_memory_mutation_authority",
        "learned_capability_mutation_authority",
        "blueprint_mutation_authority",
        "runtime_plan_authority",
        "runner_authority",
        "input_authority",
        "shell_authority",
        "mcp_plugin_execution_authority",
        "automatic_promotion_authority",
    ):
        assert status[key] is False


def test_gt6_resident_control_exposes_readonly_status_recent_and_mutating_commit_boundary(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from automation_studio.resident_local_control import (
        CONTROL_TEACHING_LEARNING_FEEDBACK_COMMIT,
        CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT,
        CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS,
        RESIDENT_LOCAL_CONTROL_OPERATIONS,
        RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
        ResidentLocalControlServer,
    )

    teaching, _session, _verification = _prepare_session()
    feedback = _service(tmp_path, teaching)

    class FakeHost:
        def health(self):
            return SimpleNamespace(to_dict=lambda: {"state": "IDLE"})

    class FakeInbox:
        def health(self):
            return SimpleNamespace(to_dict=lambda: {"processing_request": False})

    server = ResidentLocalControlServer(
        FakeHost(),  # type: ignore[arg-type]
        FakeInbox(),  # type: ignore[arg-type]
        state_dir=tmp_path / "resident_control",
        request_process_stop=lambda _reason: None,
        started_at_ms=123,
        teaching_session_service=teaching,
        teaching_learning_feedback_service=feedback,
    )
    assert CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_TEACHING_LEARNING_FEEDBACK_COMMIT in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_TEACHING_LEARNING_FEEDBACK_COMMIT not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert server._dispatch(CONTROL_TEACHING_LEARNING_FEEDBACK_STATUS, {})["available"] is True
    assert server._dispatch(CONTROL_TEACHING_LEARNING_FEEDBACK_RECENT, {"limit": 5})["count"] == 0
