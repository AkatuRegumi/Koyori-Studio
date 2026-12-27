from __future__ import annotations

from tests.ic5_fixtures import with_effect_boundary, owned_run, effect_services

from dataclasses import replace
from pathlib import Path

import pytest

from automation_studio.behavior_learning import (
    VERIFIED_FAILURE,
    BehaviorLearningEvidenceStore,
    extract_behavior_learning_evidence,
)
from automation_studio.behavior_learning_repository import DurableBehaviorLearningRepository
from automation_studio.behavior_reliability import (
    RELIABILITY_BLOCKED,
    RELIABILITY_ELIGIBLE,
    RELIABILITY_NOT_READY,
    RELIABILITY_STALE,
    BehaviorReliabilityError,
    BehaviorReliabilityEvaluator,
    BehaviorReliabilityPolicy,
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
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA


def _current_catalog_revision() -> str:
    return build_capability_catalog_snapshot(default_registry()).catalog_revision


def _project(*, catalog_revision: str | None = None) -> BlueprintV2Project:
    return with_effect_boundary(BlueprintV2Project(
        name="Phase 13B Learnable Behavior",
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
                "proposal_id": "proposal.phase13b.1",
                "recipe_id": "recipe.phase13b.1",
                "goal_id": "goal.semantic.phase13b",
                "catalog_revision": catalog_revision or _current_catalog_revision(),
                "seed_source_sha256": "sha256:seed-phase13b",
            },
            "self_authoring_environment_contract": {
                "schema": SELF_AUTHORING_ENVIRONMENT_SCHEMA,
                "contract_id": "environment.phase13b",
                "composition_family": "verified_atomic_side_effect",
                "failure_reason": "SELF_AUTHORED_POSTCONDITION_FAILED",
            },
        },
    ))


def _receipt(path: Path, run_id: str, *, ok: bool = True) -> dict:
    return owned_run(path, run_id, negative=not ok)[1].receipt.to_dict()


def _store_with_runs(path: Path, count: int, *, failure_runs: tuple[int, ...] = ()) -> BehaviorLearningEvidenceStore:
    store = BehaviorLearningEvidenceStore()
    for index in range(count):
        result = store.observe_terminal_receipt(
            path,
            _receipt(path, f"run-phase13b-{index}", ok=index not in set(failure_runs)),
        application_run_owner=owned_run(path, f"run-phase13b-{index}", negative=not (index not in set(failure_runs)))[0])
        assert result.learnable is True
        assert result.committed is True
    return store


def test_default_policy_is_explicit_conservative_and_non_authoritative() -> None:
    policy = BehaviorReliabilityPolicy()
    payload = policy.to_dict()
    assert policy.min_verified_successes == 3
    assert policy.max_verified_failures == 0
    assert policy.min_success_ratio == 1.0
    assert payload["promotion_authority"] is False
    assert payload["asset_mutation_authority"] is False
    assert payload["reuse_authority"] is False
    assert payload["runner_authority"] is False


@pytest.mark.parametrize(
    "kwargs",
    [
        {"min_verified_successes": 0},
        {"max_verified_failures": -1},
        {"min_success_ratio": -0.1},
        {"min_success_ratio": 1.1},
    ],
)
def test_policy_rejects_invalid_thresholds(kwargs: dict) -> None:
    with pytest.raises(BehaviorReliabilityError):
        BehaviorReliabilityPolicy(**kwargs)


def test_three_successes_require_explicit_compatibility_checks_before_eligibility(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    store = _store_with_runs(path, 3)
    revision_id = store.evidence()[0].behavior_revision_id
    evaluator = BehaviorReliabilityEvaluator(store)

    unchecked = evaluator.assess_revision(revision_id)
    assert unchecked.status == RELIABILITY_NOT_READY
    assert "source_integrity_not_checked" in unchecked.reasons
    assert "catalog_compatibility_not_checked" in unchecked.reasons

    checked = evaluator.assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert checked.status == RELIABILITY_ELIGIBLE
    assert checked.promotion_eligible is True
    assert checked.verified_success_count == 3
    assert checked.verified_failure_count == 0
    payload = checked.to_dict()
    assert payload["promotion_performed"] is False
    assert payload["asset_mutated"] is False
    assert payload["behavior_reused"] is False
    assert payload["runner_write"] is False


def test_threshold_is_policy_data_not_evaluator_hardcode(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    store = _store_with_runs(path, 2)
    revision_id = store.evidence()[0].behavior_revision_id
    evaluator = BehaviorReliabilityEvaluator(
        store,
        policy=BehaviorReliabilityPolicy(
            policy_id="behavior.promotion.test.two-successes",
            min_verified_successes=2,
            max_verified_failures=0,
            min_success_ratio=1.0,
        ),
    )
    assessment = evaluator.assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_ELIGIBLE
    assert assessment.policy_id == "behavior.promotion.test.two-successes"


def test_verified_failure_blocks_revision_under_default_policy(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    store = _store_with_runs(path, 4, failure_runs=(1,))
    revision_id = store.evidence()[0].behavior_revision_id
    assessment = BehaviorReliabilityEvaluator(store).assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_BLOCKED
    assert assessment.verified_success_count == 3
    assert assessment.verified_failure_count == 1
    assert "verified_failure_limit_exceeded" in assessment.reasons
    assert assessment.promotion_eligible is False


def test_source_blueprint_hash_change_marks_revision_stale(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    store = _store_with_runs(path, 3)
    revision_id = store.evidence()[0].behavior_revision_id
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    assessment = BehaviorReliabilityEvaluator(store).assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_STALE
    assert assessment.source_integrity_checked is True
    assert assessment.source_integrity_ok is False
    assert "source_blueprint_hash_mismatch" in assessment.reasons


def test_catalog_revision_change_marks_revision_stale(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    store = _store_with_runs(path, 3)
    revision_id = store.evidence()[0].behavior_revision_id
    assessment = BehaviorReliabilityEvaluator(store).assess_revision(
        revision_id,
        current_catalog_revision="cap_catalog.different",
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_STALE
    assert assessment.catalog_compatibility_checked is True
    assert assessment.catalog_compatible is False
    assert "catalog_revision_mismatch" in assessment.reasons


def test_conflicting_terminal_outcomes_for_same_run_block_revision(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    evidence, reason = extract_behavior_learning_evidence(path, _receipt(path, "run-conflict"))
    assert reason == "learnable_terminal_evidence"
    assert evidence is not None
    evidence = replace(evidence, canonical_owner_revalidated=True)
    contradictory = replace(
        evidence,
        evidence_id=evidence.evidence_id + ".contradictory",
        outcome=VERIFIED_FAILURE,
        error="SELF_AUTHORED_POSTCONDITION_FAILED",
    )
    evaluator = BehaviorReliabilityEvaluator((evidence, contradictory))
    assessment = evaluator.assess_revision(
        evidence.behavior_revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_BLOCKED
    assert "conflicting_terminal_outcomes_for_run" in assessment.reasons



def test_same_revision_can_accumulate_across_relocated_exact_blueprint_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path_a = tmp_path / "a.blueprint_v2.json"
    path_b = tmp_path / "nested" / "b.blueprint_v2.json"
    path_b.parent.mkdir(parents=True)
    # Reproduce the original flake deterministically: both commits share the exact
    # same millisecond, so latest-source selection must follow store commit order
    # rather than the content-derived evidence_id hash.
    monkeypatch.setattr("automation_studio.behavior_learning.time.time", lambda: 1_700_000_000.123)
    save_blueprint_v2(_project(), path_a)
    path_b.write_bytes(path_a.read_bytes())
    store = BehaviorLearningEvidenceStore()
    assert store.observe_terminal_receipt(path_a, _receipt(path_a, "run-copy-a"), application_run_owner=owned_run(path_a, "run-copy-a", negative=not (True))[0]).committed
    assert store.observe_terminal_receipt(path_b, _receipt(path_b, "run-copy-b"), application_run_owner=owned_run(path_b, "run-copy-b", negative=not (True))[0]).committed
    assert len({item.behavior_revision_id for item in store.evidence()}) == 1
    revision_id = store.evidence()[0].behavior_revision_id
    assessment = BehaviorReliabilityEvaluator(
        store,
        policy=BehaviorReliabilityPolicy(min_verified_successes=2),
    ).assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_ELIGIBLE
    assert Path(assessment.source_blueprint_path) == path_b.resolve()
    assert "inconsistent_source_blueprint_path" not in assessment.reasons

def test_same_millisecond_commit_order_survives_durable_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path_a = tmp_path / "a.blueprint_v2.json"
    path_b = tmp_path / "nested" / "b.blueprint_v2.json"
    path_b.parent.mkdir(parents=True)
    monkeypatch.setattr("automation_studio.behavior_learning.time.time", lambda: 1_700_000_000.123)
    save_blueprint_v2(_project(), path_a)
    path_b.write_bytes(path_a.read_bytes())
    repository_path = tmp_path / "learning" / "behavior_learning_evidence_v1.json"
    store = BehaviorLearningEvidenceStore(
        durable_repository=DurableBehaviorLearningRepository(repository_path)
    )
    assert store.observe_terminal_receipt(path_a, _receipt(path_a, "run-durable-copy-a"), application_run_owner=owned_run(path_a, "run-durable-copy-a", negative=not (True))[0]).committed
    assert store.observe_terminal_receipt(path_b, _receipt(path_b, "run-durable-copy-b"), application_run_owner=owned_run(path_b, "run-durable-copy-b", negative=not (True))[0]).committed
    revision_id = store.evidence()[0].behavior_revision_id

    restored = BehaviorLearningEvidenceStore(
        durable_repository=DurableBehaviorLearningRepository(repository_path)
    )
    records = restored.evidence()
    assert [Path(item.source_blueprint_path) for item in records] == [path_a.resolve(), path_b.resolve()]
    assessment = BehaviorReliabilityEvaluator(
        restored,
        policy=BehaviorReliabilityPolicy(min_verified_successes=2),
    ).assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_ELIGIBLE
    assert Path(assessment.source_blueprint_path) == path_b.resolve()


def test_snapshot_groups_evidence_by_exact_behavior_revision_not_only_goal_scope(tmp_path: Path) -> None:
    path_a = tmp_path / "a.blueprint_v2.json"
    path_b = tmp_path / "b.blueprint_v2.json"
    save_blueprint_v2(_project(), path_a)
    project_b = _project()
    project_b.nodes[1].params["message"] = "different revision"
    save_blueprint_v2(project_b, path_b)
    store = BehaviorLearningEvidenceStore()
    assert store.observe_terminal_receipt(path_a, _receipt(path_a, "run-a"), application_run_owner=owned_run(path_a, "run-a", negative=not (True))[0]).committed
    assert store.observe_terminal_receipt(path_b, _receipt(path_b, "run-b"), application_run_owner=owned_run(path_b, "run-b", negative=not (True))[0]).committed

    snapshot = BehaviorReliabilityEvaluator(store).snapshot()
    assert snapshot["behavior_revision_count"] == 2
    assert snapshot["eligible_revision_count"] == 0
    assert all(item["status"] == RELIABILITY_NOT_READY for item in snapshot["assessments"])
    assert snapshot["promotion_performed"] is False
    assert snapshot["asset_mutation_enabled"] is False
    assert snapshot["reuse_enabled"] is False


def test_canonical_product_reaches_eligibility_after_three_verified_runs_without_promoting(tmp_path: Path) -> None:
    path = tmp_path / "learn.blueprint_v2.json"
    save_blueprint_v2(_project(catalog_revision=_current_catalog_revision()), path)
    store = BehaviorLearningEvidenceStore()
    service = CanonicalApplicationRunService(behavior_learning_store=store)

    outcomes = []
    for index in range(3):
        outcomes.append(
            service.run(
                CanonicalApplicationRunRequest(
                    path,
                    max_steps=10,
                    skip_wait=True,
                    requested_run_id=f"phase13b-canonical-{index}",
                ), services=effect_services()
            )
        )
    assert all(item.receipt.ok for item in outcomes)
    learning = dict(outcomes[-1].service_diagnostics["behavior_learning_product"])
    assessment = dict(learning["current_revision_assessment"])
    assert learning["evidence_count"] == 3
    assert learning["promotion_eligibility_evaluation"] is True
    assert assessment["status"] == RELIABILITY_ELIGIBLE
    assert assessment["promotion_eligible"] is True
    assert assessment["source_integrity_ok"] is True
    assert assessment["catalog_compatible"] is True
    assert learning["promotion_enabled"] is False
    assert learning["promotion_performed"] is False
    assert learning["reuse_enabled"] is False
    assert learning["runner_write_enabled"] is False
    assert learning["blueprint_mutation_enabled"] is False


def test_behavior_learning_diagnostics_exposes_policy_but_never_promotion_authority() -> None:
    service = CanonicalApplicationRunService()
    diagnostics = service.behavior_learning_diagnostics()
    reliability = dict(diagnostics["reliability"])
    assert reliability["promotion_eligibility_evaluation"] is True
    assert reliability["policy"]["min_verified_successes"] == 3
    assert reliability["promotion_performed"] is False
    assert reliability["asset_mutation_enabled"] is False
    assert reliability["reuse_enabled"] is False
    assert reliability["runner_write_enabled"] is False


def test_durable_source_archive_keeps_exact_revision_eligible_after_ephemeral_source_cleanup(tmp_path: Path) -> None:
    source = tmp_path / "qt_ephemeral.canonical_run.blueprint_v2.json"
    save_blueprint_v2(_project(), source)
    repository_path = tmp_path / "learning" / "behavior_learning_evidence_v1.json"
    store = BehaviorLearningEvidenceStore(
        durable_repository=DurableBehaviorLearningRepository(repository_path)
    )
    for index in range(3):
        result = store.observe_terminal_receipt(
            source,
            _receipt(source, f"run-ephemeral-{index}"),
        application_run_owner=owned_run(source, f"run-ephemeral-{index}", negative=not (True))[0])
        assert result.committed is True
        assert result.repository_result is not None
        assert result.repository_result["source_archive"]["ok"] is True

    revision_id = store.evidence()[0].behavior_revision_id
    source.unlink()
    archive_path = store.resolve_integrity_source_path(store.evidence()[-1])
    assert archive_path.is_file()
    assert archive_path != source.resolve()

    restored = BehaviorLearningEvidenceStore(
        durable_repository=DurableBehaviorLearningRepository(repository_path)
    )
    assessment = BehaviorReliabilityEvaluator(restored).assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_ELIGIBLE
    assert assessment.source_integrity_ok is True
    assert Path(assessment.source_blueprint_path).is_file()
    assert "blueprint_sources" in Path(assessment.source_blueprint_path).parts


def test_durable_source_archive_remains_resolvable_when_repository_tree_is_relocated(tmp_path: Path) -> None:
    source = tmp_path / "source.blueprint_v2.json"
    save_blueprint_v2(_project(), source)
    first_root = tmp_path / "first_root"
    repository_path = first_root / "behavior_learning_evidence_v1.json"
    store = BehaviorLearningEvidenceStore(
        durable_repository=DurableBehaviorLearningRepository(repository_path)
    )
    for index in range(3):
        assert store.observe_terminal_receipt(
            source, _receipt(source, f"run-relocate-{index}")
        , application_run_owner=owned_run(source, f"run-relocate-{index}", negative=not (True))[0]).committed
    revision_id = store.evidence()[0].behavior_revision_id
    source.unlink()

    second_root = tmp_path / "second_root"
    first_root.rename(second_root)
    restored = BehaviorLearningEvidenceStore(
        durable_repository=DurableBehaviorLearningRepository(
            second_root / "behavior_learning_evidence_v1.json"
        )
    )
    assessment = BehaviorReliabilityEvaluator(restored).assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_ELIGIBLE
    assert Path(assessment.source_blueprint_path).is_file()
    assert second_root in Path(assessment.source_blueprint_path).parents


def test_durable_archive_does_not_hide_mutation_while_original_verified_source_still_exists(tmp_path: Path) -> None:
    source = tmp_path / "editable_source.blueprint_v2.json"
    save_blueprint_v2(_project(), source)
    repository_path = tmp_path / "learning" / "behavior_learning_evidence_v1.json"
    store = BehaviorLearningEvidenceStore(
        durable_repository=DurableBehaviorLearningRepository(repository_path)
    )
    for index in range(3):
        assert store.observe_terminal_receipt(
            source, _receipt(source, f"run-editable-{index}")
        , application_run_owner=owned_run(source, f"run-editable-{index}", negative=not (True))[0]).committed
    revision_id = store.evidence()[0].behavior_revision_id
    source.write_text(source.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    assessment = BehaviorReliabilityEvaluator(store).assess_revision(
        revision_id,
        current_catalog_revision=_current_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_STALE
    assert assessment.source_integrity_ok is False
    assert Path(assessment.source_blueprint_path) == source.resolve()
