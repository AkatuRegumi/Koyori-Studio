from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from automation_studio.autonomous_practice_episode import (
    OUTCOME_FAILURE,
    OUTCOME_NO_ACTION,
    OUTCOME_SUCCESS,
    AutonomousPracticeEpisodeEvidenceStore,
    build_autonomous_practice_episode,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.practice_learning_feedback import (
    FEEDBACK_HARD_SAMPLE,
    FEEDBACK_RECURRENCE,
    FEEDBACK_STRATEGY_CANDIDATE,
    MIN_INDEPENDENT_SESSIONS_FOR_STRATEGY_CANDIDATE,
    PRACTICE_HARD_SAMPLE_CANDIDATE_SCHEMA,
    PRACTICE_LEARNING_FEEDBACK_SCHEMA,
    PRACTICE_RECURRENCE_CANDIDATE_SCHEMA,
    PRACTICE_STRATEGY_CANDIDATE_SCHEMA,
    PracticeLearningFeedbackService,
)
from automation_studio.resident_local_control import (
    CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)


def _episode_fields(
    *,
    session_id: str,
    sequence: int,
    outcome: str = OUTCOME_SUCCESS,
    reason: str = "CANONICAL_RUN_SUCCEEDED",
    capability_ids: tuple[str, ...] = ("capability.move",),
) -> dict[str, Any]:
    success = outcome == OUTCOME_SUCCESS
    return {
        "episode_key": f"{session_id}:attempt:{sequence}",
        "session_id": session_id,
        "attempt_sequence": sequence,
        "goal_spec_id": "goal.move",
        "goal_spec_hash": "sha256:" + "1" * 64,
        "goal_intent": "activate_target",
        "composition_family": "ui_interaction",
        "side_effect_policy": "SEND_INPUT",
        "permission_profile_id": "practice.game.basic",
        "permission_revision": 3,
        "permission_content_hash": "sha256:" + "2" * 64,
        "target_profile_id": "window.target.game",
        "binding_generation": sequence,
        "window_generation": sequence,
        "started_at_ms": 100 * sequence,
        "terminal_at_ms": 100 * sequence + 50,
        "outcome_class": outcome,
        "outcome_reason": reason,
        "before_scene_ref": f"scene-state:before:{sequence}",
        "before_scene_hash": "sha256:" + "3" * 64,
        "decision_scene_ref": f"scene-state:decision:{sequence}",
        "decision_scene_hash": "sha256:" + "4" * 64,
        "after_scene_ref": f"scene-state:after:{sequence}" if success else "",
        "after_scene_hash": ("sha256:" + "9" * 64) if success else "",
        "postcondition_verification_ref": (
            f"postcondition-verification:practice-run-{session_id}-{sequence}"
            if success else ""
        ),
        "postcondition_verification_hash": ("sha256:" + "a" * 64) if success else "",
        "postcondition_observed": bool(success),
        "postcondition_fresh_observation": bool(success),
        "postcondition_source_run_id": (
            f"practice-run-{session_id}-{sequence}" if success else ""
        ),
        "postcondition_evidence_refs": (
            [f"scene-evidence:post:{session_id}:{sequence}"] if success else []
        ),
        "proposal_ref": "semantic-proposal:proposal.move" if capability_ids else "",
        "proposal_hash": ("sha256:" + "5" * 64) if capability_ids else "",
        "capability_ids": list(capability_ids),
        "blueprint_ref": "blueprint:/tmp/move.blueprint_v2.json" if success else "",
        "blueprint_hash": ("sha256:" + "6" * 64) if success else "",
        "canonical_run_id": f"practice-run-{session_id}-{sequence}" if success else "",
        "canonical_lifecycle_state": "SUCCEEDED" if success else "",
        "result_ref": f"result:practice-run-{session_id}-{sequence}" if success else "",
        "result_hash": ("sha256:" + "7" * 64) if success else "",
        "receipt_ref": f"receipt:practice-run-{session_id}-{sequence}" if success else "",
        "receipt_hash": ("sha256:" + "8" * 64) if success else "",
    }


def _append(store: AutonomousPracticeEpisodeEvidenceStore, **fields: Any) -> dict[str, Any]:
    owner = None
    if fields.get("outcome_class") == OUTCOME_SUCCESS:
        from tests.ic5_fixtures import owned_run, recorded_verification
        from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import BLUEPRINT
        from automation_studio.identity_memory_repository import sha256_payload
        owner, outcome = owned_run(BLUEPRINT, fields["canonical_run_id"])
        receipt = outcome.receipt.to_dict()
        proof = recorded_verification(owner, receipt)
        fields.update(canonical_terminal_receipt=receipt, postcondition_verification=proof,
            receipt_hash=sha256_payload(receipt), postcondition_verification_hash=sha256_payload(proof))
    episode = build_autonomous_practice_episode(**fields)
    store.append(episode, application_run_owner=owner)
    return episode


def test_lf1_single_success_never_forms_recurrence_or_strategy_candidate(tmp_path: Path) -> None:
    store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
    _append(store, **_episode_fields(session_id="practice.session.1", sequence=1))
    feedback = PracticeLearningFeedbackService(store).snapshot()

    assert feedback["schema"] == PRACTICE_LEARNING_FEEDBACK_SCHEMA
    assert feedback["source_episode_count"] == 1
    assert feedback["recurrence_candidate_count"] == 0
    assert feedback["strategy_candidate_count"] == 0
    assert feedback["single_success_can_promote"] is False
    assert feedback["strategy_memory_mutated"] is False
    assert feedback["capability_registry_mutated"] is False
    assert feedback["automatic_promotion_performed"] is False


def test_lf1_two_independent_success_sessions_form_recurrence_and_review_only_strategy_candidate(tmp_path: Path) -> None:
    store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
    _append(store, **_episode_fields(session_id="practice.session.1", sequence=1))
    _append(store, **_episode_fields(session_id="practice.session.2", sequence=2))

    feedback = PracticeLearningFeedbackService(store).snapshot()
    assert feedback["recurrence_candidate_count"] == 1
    recurrence = feedback["recurrence_candidates"][0]
    assert recurrence["schema"] == PRACTICE_RECURRENCE_CANDIDATE_SCHEMA
    assert recurrence["outcome_class"] == OUTCOME_SUCCESS
    assert recurrence["independent_session_count"] == 2
    assert recurrence["candidate_only"] is True

    assert feedback["strategy_candidate_count"] == 1
    candidate = feedback["strategy_candidates"][0]
    assert candidate["schema"] == PRACTICE_STRATEGY_CANDIDATE_SCHEMA
    assert candidate["independent_success_session_count"] == MIN_INDEPENDENT_SESSIONS_FOR_STRATEGY_CANDIDATE
    assert candidate["support_count"] == 2
    assert candidate["human_review_required"] is True
    assert candidate["verified_admission_required"] is True
    assert candidate["strategy_memory_mutated"] is False
    assert candidate["capability_registry_mutated"] is False
    assert candidate["automatic_promotion_performed"] is False


def test_lf1_repeated_successes_inside_one_session_cannot_self_confirm(tmp_path: Path) -> None:
    store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
    _append(store, **_episode_fields(session_id="practice.session.same", sequence=1))
    _append(store, **_episode_fields(session_id="practice.session.same", sequence=2))
    feedback = PracticeLearningFeedbackService(store).snapshot()
    assert feedback["recurrence_candidate_count"] == 0
    assert feedback["strategy_candidate_count"] == 0


def test_lf1_failure_becomes_review_only_hard_sample_candidate_not_training_data(tmp_path: Path) -> None:
    store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
    _append(
        store,
        **_episode_fields(
            session_id="practice.session.fail",
            sequence=1,
            outcome=OUTCOME_FAILURE,
            reason="PRACTICE_SESSION_NO_FRESH_SCENE",
            capability_ids=(),
        ),
    )
    feedback = PracticeLearningFeedbackService(store).snapshot()
    assert feedback["hard_sample_candidate_count"] == 1
    hard = feedback["hard_sample_candidates"][0]
    assert hard["schema"] == PRACTICE_HARD_SAMPLE_CANDIDATE_SCHEMA
    assert hard["failure_reason"] == "PRACTICE_SESSION_NO_FRESH_SCENE"
    assert hard["training_workbench_candidate"] is True
    assert hard["training_workbench_review_required"] is True
    assert hard["training_dataset_mutated"] is False
    assert hard["frame_or_annotation_materialization_required"] is True
    assert hard["capability_truth"] is False
    assert feedback["strategy_candidate_count"] == 0


def test_lf1_noop_is_not_misclassified_as_failure_or_strategy_learning(tmp_path: Path) -> None:
    store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
    _append(store, **_episode_fields(session_id="practice.session.noop.1", sequence=1, outcome=OUTCOME_NO_ACTION, reason="GOAL_ALREADY_SATISFIED", capability_ids=()))
    _append(store, **_episode_fields(session_id="practice.session.noop.2", sequence=2, outcome=OUTCOME_NO_ACTION, reason="GOAL_ALREADY_SATISFIED", capability_ids=()))
    feedback = PracticeLearningFeedbackService(store).snapshot()
    assert feedback["hard_sample_candidate_count"] == 0
    assert feedback["strategy_candidate_count"] == 0
    assert feedback["recurrence_candidate_count"] == 1
    assert feedback["recurrence_candidates"][0]["outcome_class"] == OUTCOME_NO_ACTION


def test_lf1_counterexample_is_preserved_beside_success_candidate_instead_of_hidden(tmp_path: Path) -> None:
    store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
    _append(store, **_episode_fields(session_id="practice.session.ok.1", sequence=1))
    _append(store, **_episode_fields(session_id="practice.session.ok.2", sequence=2))
    _append(store, **_episode_fields(session_id="practice.session.bad", sequence=3, outcome=OUTCOME_FAILURE, reason="CANONICAL_RUN_FAILED", capability_ids=("capability.move",)))
    candidate = PracticeLearningFeedbackService(store).snapshot()["strategy_candidates"][0]
    assert candidate["support_count"] == 2
    assert candidate["counterexample_count"] == 1
    assert len(candidate["counterexample_episodes"]) == 1
    assert candidate["human_review_required"] is True


def test_lf1_restart_rebuilds_same_projection_from_durable_ap2_source(tmp_path: Path) -> None:
    root = tmp_path / "episodes"
    store = AutonomousPracticeEpisodeEvidenceStore(root)
    _append(store, **_episode_fields(session_id="practice.session.1", sequence=1))
    _append(store, **_episode_fields(session_id="practice.session.2", sequence=2))
    first = PracticeLearningFeedbackService(store).snapshot()

    restarted_store = AutonomousPracticeEpisodeEvidenceStore(root)
    second = PracticeLearningFeedbackService(restarted_store).snapshot()
    assert first["source_repository_revision"] == second["source_repository_revision"] == 2
    assert first["projection_hash"] == second["projection_hash"]
    assert first["strategy_candidates"] == second["strategy_candidates"]


def test_lf1_query_is_source_aware_and_filterable(tmp_path: Path) -> None:
    store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
    _append(store, **_episode_fields(session_id="practice.session.1", sequence=1))
    _append(store, **_episode_fields(session_id="practice.session.2", sequence=2))
    _append(store, **_episode_fields(session_id="practice.session.fail", sequence=3, outcome=OUTCOME_FAILURE, reason="CANONICAL_RUN_FAILED", capability_ids=("capability.move",)))
    service = PracticeLearningFeedbackService(store)

    strategy = service.query(feedback_kind=FEEDBACK_STRATEGY_CANDIDATE, capability_id="capability.move")
    assert strategy["item_count"] == 1
    assert strategy["items"][0]["feedback_kind"] == FEEDBACK_STRATEGY_CANDIDATE
    hard = service.query(feedback_kind=FEEDBACK_HARD_SAMPLE, goal_spec_id="goal.move")
    assert hard["item_count"] == 1
    recurrence = service.query(feedback_kind=FEEDBACK_RECURRENCE)
    assert recurrence["item_count"] >= 1


def test_lf1_local_control_and_desktop_shell_are_readonly_projection_surfaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
    _append(store, **_episode_fields(session_id="practice.session.1", sequence=1))
    feedback = PracticeLearningFeedbackService(store)
    server = ResidentLocalControlServer(
        SimpleNamespace(),
        SimpleNamespace(),
        state_dir=tmp_path / "control",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        practice_learning_feedback_service=feedback,
    )
    operations = {
        CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS,
        CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT,
        CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY,
    }
    assert operations <= RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert server._dispatch(CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS, {})["available"] is True
    assert server._dispatch(CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT, {"limit": 10})["source_episode_count"] == 1
    assert server._dispatch(CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY, {"feedback_kind": FEEDBACK_STRATEGY_CANDIDATE})["item_count"] == 0

    calls: list[str] = []

    class _Client:
        timeout_s = 0.35

        def request(self, operation: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
            calls.append(operation)
            if operation == CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS:
                result = {"available": True}
            elif operation == CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT:
                result = {"source_episode_count": 1}
            else:
                result = {"items": [], "item_count": 0}
            return {"ok": True, "reason": "CONTROL_OK", "result": result}

    controller = KoyoriDesktopShellController(state_dir=tmp_path)
    monkeypatch.setattr(controller, "_client", lambda: _Client())
    assert controller.practice_learning_feedback_status()["available"] is True
    assert controller.practice_learning_feedback_snapshot(limit=5)["source_episode_count"] == 1
    assert controller.query_practice_learning_feedback(feedback_kind=FEEDBACK_STRATEGY_CANDIDATE)["item_count"] == 0
    assert calls == [
        CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS,
        CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT,
        CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY,
    ]


def test_lf1_module_has_no_strategy_memory_training_dataset_runner_or_input_authority() -> None:
    root = Path(__file__).resolve().parents[1]
    path = root / "automation_studio" / "practice_learning_feedback.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
    assert not any("strategy_memory" in name for name in imports)
    assert not any("training_dataset" in name for name in imports)
    assert not any("runtime_plan.runner" in name for name in imports)
    assert not any("input_ownership" in name.lower() for name in imports)
    assert "StrategyEpisodeCommitService" not in source
    assert "add_hard_sample(" not in source
    assert "ResidentRunSavedBlueprintRequest" not in source
