from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from tests.ic5_fixtures import owned_run, with_effect_boundary
import shutil

from automation_studio.behavior_learning import (
    BehaviorLearningEvidenceStore,
    behavior_learning_scope_id,
    extract_behavior_learning_evidence,
)
from automation_studio.behavior_learning_repository import DurableBehaviorLearningRepository
from automation_studio.behavior_promotion import BehaviorPromotionRequest, BehaviorPromotionService
from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator
from automation_studio.behavior_reuse import (
    REUSE_MODE_LEARNED,
    REUSE_MODE_SELF_AUTHORING,
    compose_reused_or_self_authored_behavior,
    resolve_learned_behavior_reuse,
)
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.environment_goal_contract import (
    ENVIRONMENT_GOAL_REQUEST_SCHEMA,
    TARGET_DESCRIPTOR_SCHEMA,
    canonicalize_environment_goal_request,
    semantic_goal_id,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.phase12d_self_authoring_surface import EXPECTED_TEXT, TITLE
from automation_studio.phase13d_learned_behavior_reuse_product_gate import (
    TRAINING_PREPARATION_SCHEMA,
    prepare_reuse,
    seed_path as phase13d_seed_path,
    surface_report_path as phase13d_surface_report_path,
    training_path as phase13d_training_path,
    training_preparation_path as phase13d_training_preparation_path,
)
from automation_studio.phase13d_learning_surface import SCHEMA as PHASE13D_SURFACE_SCHEMA
from automation_studio.self_authoring_behavior import compose_self_authored_behavior


ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "examples" / "phase12d_self_authoring_product_gate" / "environment_seed.blueprint_v2.json"


def _goal() -> dict:
    raw = {
        "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        "goal_id": "",
        "intent": "type_text",
        "requested_state": EXPECTED_TEXT,
        "target": {
            "schema": TARGET_DESCRIPTOR_SCHEMA,
            "kind": "window",
            "binding_key": "",
            "resource_key": "",
            "application_id": "",
            "process_name": "",
            "title_contains": TITLE,
            "expected_identity": "",
            "metadata": {},
        },
        "side_effect_policy": "SEND_INPUT",
        "preferred_strategies": ["typed_keyboard_input"],
        "constraints": {},
        "metadata": {},
    }
    raw["goal_id"] = semantic_goal_id(raw)
    return canonicalize_environment_goal_request(raw)


def _receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()



def _promoted(tmp_path: Path) -> tuple[Path, Path, str]:
    registry = default_registry()
    source = tmp_path / "self_authored.blueprint_v2.json"
    authored = compose_self_authored_behavior(
        _goal(),
        registry,
        seed_blueprint_path=SEED,
        target_path=source,
    )
    assert authored.saved_path == source.resolve(strict=False)
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    save_blueprint_v2(with_effect_boundary(load_blueprint_v2(source)), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        result = store.observe_terminal_receipt(source, _receipt(source, f"run-phase13d-{index}"), application_run_owner=owned_run(source, f"run-phase13d-{index}")[0])
        assert result.committed is True
    evidence = store.evidence()[0]
    evaluator = BehaviorReliabilityEvaluator(store)
    catalog_revision = build_capability_catalog_snapshot(registry).catalog_revision
    assessment = evaluator.assess_revision(
        evidence.behavior_revision_id,
        current_catalog_revision=catalog_revision,
        verify_source_integrity=True,
    )
    assert assessment.promotion_eligible is True
    promoted = tmp_path / "library" / "learned.blueprint_v2.json"
    promotion = BehaviorPromotionService(evaluator, registry).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=evidence.behavior_revision_id,
            destination_path=promoted,
            explicit_promotion_requested=True,
            request_id="promotion.phase13d",
        ),
        current_catalog_revision=catalog_revision,
    )
    return source, promoted, promotion.capability_id


def test_learning_scope_helper_matches_terminal_evidence_identity(tmp_path: Path) -> None:
    source, _promoted_path, _capability = _promoted(tmp_path)
    store = BehaviorLearningEvidenceStore()
    assert store.observe_terminal_receipt(source, _receipt(source, "run-scope-check"), application_run_owner=owned_run(source, "run-scope-check")[0]).committed
    evidence = store.evidence()[0]
    project = load_blueprint_v2(source)
    environment_id = project.meta["self_authoring_environment_contract"]["contract_id"]
    assert evidence.learning_scope_id == behavior_learning_scope_id(_goal()["goal_id"], environment_id)


def test_exact_promoted_behavior_is_selected_for_same_goal_environment_and_catalog(tmp_path: Path) -> None:
    _source, promoted, capability_id = _promoted(tmp_path)
    decision = resolve_learned_behavior_reuse(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=[promoted],
    )
    assert decision.reusable is True
    assert decision.reason == "single_compatible_promoted_behavior"
    assert decision.selected_descriptor is not None
    assert decision.selected_descriptor.capability_id == capability_id
    assert decision.selected_behavior_revision_id
    assert decision.selected_behavior_definition_digest.startswith("sha256:")
    assert decision.rejections == ()


def test_reuse_materializes_normal_parent_with_subblueprint_import_and_no_atomic_action_copy(tmp_path: Path) -> None:
    _source, promoted, capability_id = _promoted(tmp_path)
    target = tmp_path / "reuse_parent.blueprint_v2.json"
    result = compose_reused_or_self_authored_behavior(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=[promoted],
        target_path=target,
    )
    assert result.mode == REUSE_MODE_LEARNED
    assert result.saved_path == target.resolve(strict=False)
    project = load_blueprint_v2(target)
    assert [item.capability_id for item in project.project_capability_imports] == [capability_id]
    assert [item.instance_id for item in project.subblueprint_instances] == ["learned_behavior"]
    assert "input.type_text" not in {node.spec for node in project.nodes}
    assert project.meta["behavior_reuse"]["selected_capability_id"] == capability_id
    assert project.meta["behavior_reuse"]["self_authoring_fallback_used"] is False
    compiled = compile_saved_blueprint_product(target)
    assert compiled.plan.meta["compiler"] == "blueprint_v2_to_runtime_plan"
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert compiled.plan.meta.get("second_runner", False) is False
    assert any(str(getattr(node, "op", "") or "") == "type_text" for node in compiled.plan.nodes)


def test_no_learned_asset_falls_back_to_sealed_self_authoring_without_direct_execution(tmp_path: Path) -> None:
    target = tmp_path / "fallback.blueprint_v2.json"
    result = compose_reused_or_self_authored_behavior(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=[],
        target_path=target,
    )
    assert result.mode == REUSE_MODE_SELF_AUTHORING
    assert result.decision.reusable is False
    assert result.fallback is not None
    project = load_blueprint_v2(target)
    assert "input.type_text" in {node.spec for node in project.nodes}
    payload = result.to_dict()
    assert payload["runtime_plan_generated"] is False
    assert payload["runner_created"] is False
    assert payload["direct_input"] is False
    assert payload["promotion_performed"] is False


def test_stale_atomic_catalog_metadata_is_rejected_instead_of_reused(tmp_path: Path) -> None:
    _source, promoted, _capability_id = _promoted(tmp_path)
    project = load_blueprint_v2(promoted)
    project.project_capability_exports[0].metadata["source_catalog_revision"] = "cap_catalog.stale"
    save_blueprint_v2(project, promoted)
    decision = resolve_learned_behavior_reuse(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=[promoted],
    )
    assert decision.reusable is False
    assert any(item.code == "BEHAVIOR_REUSE_ATOMIC_CATALOG_STALE" for item in decision.rejections)


def test_promoted_behavior_body_mutation_is_detected_even_when_export_revision_is_unchanged(tmp_path: Path) -> None:
    _source, promoted, _capability_id = _promoted(tmp_path)
    project = load_blueprint_v2(promoted)
    action = project.node_map()["authored_action"]
    action.params["text"] = "MUTATED_AFTER_PROMOTION"
    save_blueprint_v2(project, promoted)
    decision = resolve_learned_behavior_reuse(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=[promoted],
    )
    assert decision.reusable is False
    assert any(item.code == "BEHAVIOR_REUSE_PROMOTED_ASSET_MUTATED" for item in decision.rejections)


def test_wrong_environment_provenance_is_not_reused(tmp_path: Path) -> None:
    _source, promoted, _capability_id = _promoted(tmp_path)
    project = load_blueprint_v2(promoted)
    project.project_capability_exports[0].metadata["environment_contract_id"] = "environment.other"
    save_blueprint_v2(project, promoted)
    decision = resolve_learned_behavior_reuse(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=[promoted],
    )
    assert decision.reusable is False
    assert any(item.code == "BEHAVIOR_REUSE_ENVIRONMENT_MISMATCH" for item in decision.rejections)


def test_multiple_exact_compatible_learned_assets_fail_closed_to_no_selection(tmp_path: Path) -> None:
    _source, promoted, _capability_id = _promoted(tmp_path)
    duplicate = tmp_path / "library2" / "learned_copy.blueprint_v2.json"
    duplicate.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(promoted, duplicate)
    decision = resolve_learned_behavior_reuse(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=[promoted, duplicate],
    )
    assert decision.reusable is False
    assert decision.reason == "multiple_compatible_promoted_behaviors_fail_closed"
    assert sum(item.code == "BEHAVIOR_REUSE_COMPATIBLE_CANDIDATE_AMBIGUOUS" for item in decision.rejections) == 2


def test_reuse_metadata_does_not_grant_runtime_input_or_promotion_authority(tmp_path: Path) -> None:
    _source, promoted, _capability_id = _promoted(tmp_path)
    target = tmp_path / "reuse_parent.blueprint_v2.json"
    result = compose_reused_or_self_authored_behavior(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=[promoted],
        target_path=target,
    )
    payload = result.to_dict()
    assert payload["learned_behavior_reused"] is True
    assert payload["runtime_plan_generated"] is False
    assert payload["runner_created"] is False
    assert payload["direct_input"] is False
    assert payload["side_effect_authority_granted"] is False
    assert payload["strategy_memory_write"] is False
    assert payload["promotion_performed"] is False
    meta = load_blueprint_v2(target).meta["behavior_reuse"]
    assert meta["runtime_authority"] is False
    assert meta["input_authority"] is False


def test_legacy_ephemeral_evidence_can_backfill_exact_stable_training_source_without_new_evidence(tmp_path: Path) -> None:
    registry = default_registry()
    stable = tmp_path / "phase13d_training_self_authored.blueprint_v2.json"
    authored = compose_self_authored_behavior(
        _goal(),
        registry,
        seed_blueprint_path=SEED,
        target_path=stable,
    )
    assert authored.saved_path == stable.resolve(strict=False)

    save_blueprint_v2(with_effect_boundary(load_blueprint_v2(stable)), stable)
    ephemeral = tmp_path / ".phase13d_training_self_authored.canonical_run_deadbeef.blueprint_v2.json"
    ephemeral.write_bytes(stable.read_bytes())
    repository_path = tmp_path / "learning" / "behavior_learning_evidence_v1.json"
    repository = DurableBehaviorLearningRepository(repository_path)
    revision_id = ""
    for index in range(3):
        evidence, reason = extract_behavior_learning_evidence(
            ephemeral, _receipt(ephemeral, f"run-legacy-{index}")
        )
        assert reason == "learnable_terminal_evidence"
        assert evidence is not None
        revision_id = evidence.behavior_revision_id
        owner, outcome = owned_run(ephemeral, f"run-legacy-{index}")
        accepted = BehaviorLearningEvidenceStore().observe_terminal_receipt(ephemeral, outcome.receipt, application_run_owner=owner)
        assert accepted.committed
        evidence = accepted.evidence
        commit = repository.append_evidence(evidence.to_dict())
        assert commit.ok is True
    ephemeral.unlink()

    restored = BehaviorLearningEvidenceStore(
        durable_repository=DurableBehaviorLearningRepository(repository_path)
    )
    before = BehaviorReliabilityEvaluator(restored).assess_revision(
        revision_id,
        current_catalog_revision=build_capability_catalog_snapshot(registry).catalog_revision,
        verify_source_integrity=True,
    )
    assert before.status != "ELIGIBLE"
    assert before.source_integrity_ok is False

    evidence_count_before = len(restored.evidence())
    backfill = restored.ensure_durable_source_archive(stable)
    assert backfill["ok"] is True
    assert backfill["matched"] is True
    assert len(restored.evidence()) == evidence_count_before

    after = BehaviorReliabilityEvaluator(restored).assess_revision(
        revision_id,
        current_catalog_revision=build_capability_catalog_snapshot(registry).catalog_revision,
        verify_source_integrity=True,
    )
    assert after.status == "ELIGIBLE"
    assert after.source_integrity_ok is True
    assert Path(after.source_blueprint_path).is_file()


def test_prepare_reuse_recovers_legacy_qt_ephemeral_evidence_from_exact_training_blueprint(tmp_path: Path, monkeypatch) -> None:
    registry = default_registry()
    seed_target = phase13d_seed_path(tmp_path)
    seed_target.parent.mkdir(parents=True, exist_ok=True)
    seed_target.write_bytes(SEED.read_bytes())

    training = phase13d_training_path(tmp_path)
    training.parent.mkdir(parents=True, exist_ok=True)
    authored = compose_self_authored_behavior(
        _goal(),
        registry,
        seed_blueprint_path=seed_target,
        target_path=training,
    )
    assert authored.saved_path == training.resolve(strict=False)

    prep = {
        "schema": TRAINING_PREPARATION_SCHEMA,
        "prepared_at_epoch_ms": 0,
        "admission": {"admitted_goal_request": _goal()},
    }
    phase13d_training_preparation_path(tmp_path).write_text(
        __import__("json").dumps(prep), encoding="utf-8"
    )
    phase13d_surface_report_path(tmp_path).write_text(
        __import__("json").dumps(
            {
                "schema": PHASE13D_SURFACE_SCHEMA,
                "title": "Automation Studio Phase 13D Learned Behavior Surface",
                "success_count": 3,
            }
        ),
        encoding="utf-8",
    )

    learning_root = tmp_path / "durable_learning"
    monkeypatch.setenv("AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT", str(learning_root))
    monkeypatch.delenv("AUTOMATION_STUDIO_BEHAVIOR_LEARNING_PATH", raising=False)
    monkeypatch.delenv("AUTOMATION_STUDIO_DATA_ROOT", raising=False)
    repository = DurableBehaviorLearningRepository(
        learning_root / "behavior_learning_evidence_v1.json"
    )
    save_blueprint_v2(with_effect_boundary(load_blueprint_v2(training)), training)
    ephemeral = tmp_path / ".training.canonical_run_legacy.blueprint_v2.json"
    ephemeral.write_bytes(training.read_bytes())
    for index in range(3):
        evidence, reason = extract_behavior_learning_evidence(
            ephemeral, _receipt(ephemeral, f"run-prepare-reuse-legacy-{index}")
        )
        assert reason == "learnable_terminal_evidence"
        assert evidence is not None
        owner, outcome = owned_run(ephemeral, f"run-prepare-reuse-legacy-{index}")
        accepted = BehaviorLearningEvidenceStore().observe_terminal_receipt(ephemeral, outcome.receipt, application_run_owner=owner)
        assert accepted.committed
        evidence = accepted.evidence
        assert repository.append_evidence(evidence.to_dict()).ok
    ephemeral.unlink()

    result = prepare_reuse(tmp_path)
    assert result["source_archive_backfill"]["ok"] is True
    assert result["source_archive_backfill"]["matched"] is True
    assert result["selected_assessment"]["status"] == "ELIGIBLE"
    assert result["promotion"]["capability_discovery_ok"] is True
    assert result["reuse"]["mode"] == REUSE_MODE_LEARNED
