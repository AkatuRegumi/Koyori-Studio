from __future__ import annotations

from tests.ic5_fixtures import with_effect_boundary, owned_run, effect_services

from pathlib import Path

from automation_studio.behavior_learning import (
    BEHAVIOR_LEARNING_EVIDENCE_SCHEMA,
    VERIFIED_FAILURE,
    VERIFIED_SUCCESS,
    BehaviorLearningEvidenceStore,
    extract_behavior_learning_evidence,
)
from automation_studio.behavior_learning_repository import (
    DurableBehaviorLearningRepository,
    behavior_learning_repository_path_from_root,
    resolve_behavior_learning_repository_location,
)
from automation_studio.blueprint_draft_authoring import BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA


def _project(*, goal_id: str = "goal.semantic.test", failure_reason: str = "SELF_AUTHORED_POSTCONDITION_FAILED") -> BlueprintV2Project:
    return with_effect_boundary(BlueprintV2Project(
        name="Learnable Self-authored Behavior",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(-200, 0)),
            BlueprintV2Node("done", "core.log", "Done", Position(100, 0), {"message": "done"}),
        ],
        edges=[BlueprintV2Edge("e_start_done", "exec", "start", "success", "done", "exec_in")],
        meta={
            "contains_goal_behavior": True,
            "self_authoring_environment_seed_only": False,
            "self_authoring_draft": {
                "schema": BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA,
                "proposal_id": "proposal.test.1",
                "recipe_id": "recipe.test.1",
                "goal_id": goal_id,
                "catalog_revision": "catalog.rev.1",
                "seed_source_sha256": "sha256:seed",
            },
            "self_authoring_environment_contract": {
                "schema": SELF_AUTHORING_ENVIRONMENT_SCHEMA,
                "contract_id": "environment.test",
                "composition_family": "verified_atomic_side_effect",
                "failure_reason": failure_reason,
            },
        },
    ))


def _receipt(path: Path, *, ok: bool = True, run_state: str = "completed", error: str = "", run_id: str = "run-learn-1") -> dict:
    payload = owned_run(path, run_id, negative=not ok)[1].receipt.to_dict()
    payload.update(ok=ok, run_state=run_state, error=error)
    return payload


def test_verified_success_extracts_exact_self_authoring_provenance(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    evidence, reason = extract_behavior_learning_evidence(path, _receipt(path), clock_ms=lambda: 12345)
    assert reason == "learnable_terminal_evidence"
    assert evidence is not None
    assert evidence.schema == BEHAVIOR_LEARNING_EVIDENCE_SCHEMA
    assert evidence.outcome == VERIFIED_SUCCESS
    assert evidence.goal_id == "goal.semantic.test"
    assert evidence.environment_contract_id == "environment.test"
    assert evidence.proposal_id == "proposal.test.1"
    assert evidence.recipe_id == "recipe.test.1"
    assert evidence.catalog_revision == "catalog.rev.1"
    assert evidence.blueprint_sha256.startswith("sha256:")
    assert evidence.recorded_at_ms == 12345
    payload = evidence.to_dict()
    assert payload["runner_write_authority"] is False
    assert payload["blueprint_mutation_authority"] is False
    assert payload["promotion_authority"] is False


def test_declared_postcondition_failure_is_learning_evidence_but_cancel_is_not(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    failure_reason = "SELF_AUTHORED_POSTCONDITION_FAILED"
    save_blueprint_v2(_project(failure_reason=failure_reason), path)
    evidence, reason = extract_behavior_learning_evidence(
        path,
        _receipt(path, ok=False, run_state="failed", error=failure_reason),
        clock_ms=lambda: 200,
    )
    assert reason == "learnable_terminal_evidence"
    assert evidence is not None and evidence.outcome == VERIFIED_FAILURE

    cancelled, cancelled_reason = extract_behavior_learning_evidence(
        path,
        _receipt(path, ok=False, run_state="cancelled", error="RUN_CANCELLED", run_id="run-cancelled"),
    )
    assert cancelled is None
    assert cancelled_reason == "canonical_terminal_cleanup_unproved"


def test_non_self_authored_blueprint_is_not_learnable(tmp_path: Path) -> None:
    path = tmp_path / "ordinary.blueprint_v2.json"
    project = _project()
    project.meta = {}
    save_blueprint_v2(project, path)
    evidence, reason = extract_behavior_learning_evidence(path, _receipt(path))
    assert evidence is None
    assert reason == "not_self_authored"


def test_durable_repository_append_restore_and_duplicate_are_idempotent(tmp_path: Path) -> None:
    blueprint = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), blueprint)
    repository_path = tmp_path / "repo" / "evidence.json"
    repository = DurableBehaviorLearningRepository(repository_path)
    store = BehaviorLearningEvidenceStore(durable_repository=repository)

    first = store.observe_terminal_receipt(blueprint, _receipt(blueprint), application_run_owner=owned_run(blueprint, "run-learn-1", negative=not (True))[0])
    assert first.committed is True
    assert store.snapshot()["revision"] == 1
    assert store.snapshot()["evidence_count"] == 1

    duplicate = store.observe_terminal_receipt(blueprint, _receipt(blueprint), application_run_owner=owned_run(blueprint, "run-learn-1", negative=not (True))[0])
    assert duplicate.committed is False
    assert duplicate.reason == "evidence_already_recorded"
    assert store.snapshot()["revision"] == 1

    restored = BehaviorLearningEvidenceStore(durable_repository=DurableBehaviorLearningRepository(repository_path))
    snapshot = restored.snapshot()
    assert snapshot["evidence_count"] == 1
    assert snapshot["verified_success_count"] == 1
    assert snapshot["promotion_enabled"] is False


def test_behavior_learning_repository_uses_relocatable_application_data_root(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AUTOMATION_STUDIO_BEHAVIOR_LEARNING_PATH", raising=False)
    monkeypatch.delenv("AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT", raising=False)
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    location = resolve_behavior_learning_repository_location()
    assert Path(location.path) == behavior_learning_repository_path_from_root(tmp_path / "data")
    assert location.source == "application_data_root_env"
    assert location.relocatable is True
    assert location.os_fallback is False


def test_canonical_application_service_records_verified_self_authored_success_in_host_store(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    store = BehaviorLearningEvidenceStore()
    service = CanonicalApplicationRunService(behavior_learning_store=store)
    outcome = service.run(
        CanonicalApplicationRunRequest(
            path,
            max_steps=10,
            skip_wait=True,
            requested_run_id="phase13a-canonical-learning",
        ), services=effect_services()
    )
    assert outcome.receipt.ok is True
    learning = dict(outcome.service_diagnostics["behavior_learning_product"])
    assert learning["host_owned"] is True
    assert learning["evidence_count"] == 1
    assert learning["verified_success_count"] == 1
    assert learning["promotion_enabled"] is False
    assert learning["reuse_enabled"] is False
    assert learning["runner_write_enabled"] is False
    assert learning["blueprint_mutation_enabled"] is False
    last = dict(learning["last_observation"])
    assert last["learnable"] is True
    assert last["committed"] is True
    assert last["evidence"]["run_id"] == "phase13a-canonical-learning"


def test_direct_application_service_is_ephemeral_by_default() -> None:
    service = CanonicalApplicationRunService()
    diagnostics = service.behavior_learning_diagnostics()
    assert diagnostics["repository"]["enabled"] is False
    assert diagnostics["promotion_enabled"] is False
