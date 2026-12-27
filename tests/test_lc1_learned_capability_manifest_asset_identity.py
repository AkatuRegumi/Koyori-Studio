from __future__ import annotations

from tests.ic5_fixtures import with_effect_boundary, owned_run

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest

from automation_studio.behavior_learning import BehaviorLearningEvidenceStore
from automation_studio.behavior_promotion import BehaviorPromotionRequest, BehaviorPromotionService
from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator
from automation_studio.blueprint_draft_authoring import BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.learned_behavior_library import (
    LEGACY_LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
    LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
    LEGACY_LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
    LearnedBehaviorLibraryRepository,
)
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest,
    LearnedCapabilityManifestError,
    compute_learned_capability_content_hash,
    load_learned_capability_manifest,
    manifest_path_for_blueprint,
    validate_manifest_blueprint_integrity,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA


ROOT = Path(__file__).resolve().parents[1]


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _state_hash(payload: dict) -> str:
    canonical = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return "sha256:" + sha256(_canonical(canonical).encode("utf-8")).hexdigest()


def _catalog_revision() -> str:
    return build_capability_catalog_snapshot(default_registry()).catalog_revision


def _project(message: str = "do verified thing") -> BlueprintV2Project:
    return with_effect_boundary(BlueprintV2Project(
        name="LC1 Learned Candidate",
        entry_node="seed_start",
        nodes=[
            BlueprintV2Node("seed_start", "core.start", "Seed Start"),
            BlueprintV2Node("action", "core.log", "Generated Action", params={"message": message}),
            BlueprintV2Node("success", "core.log", "Verified Success", params={"message": "SELF_AUTHORED_GOAL_VERIFIED"}),
            BlueprintV2Node("failure", "core.fail", "Fail Closed", params={"reason": "SELF_AUTHORED_POSTCONDITION_FAILED"}),
        ],
        edges=[
            BlueprintV2Edge("e_seed_action", "exec", "seed_start", "success", "action", "exec_in"),
            BlueprintV2Edge("e_action_success", "exec", "action", "success", "success", "exec_in"),
            BlueprintV2Edge("e_action_failure", "exec", "action", "failure", "failure", "exec_in"),
        ],
        meta={
            "contains_goal_behavior": True,
            "self_authoring_environment_seed_only": False,
            "self_authoring_draft": {
                "schema": BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA,
                "proposal_id": "proposal.lc1",
                "recipe_id": "recipe.lc1",
                "goal_id": "goal.semantic.lc1",
                "catalog_revision": _catalog_revision(),
                "seed_source_sha256": "sha256:seed-lc1",
            },
            "self_authoring_environment_contract": {
                "schema": SELF_AUTHORING_ENVIRONMENT_SCHEMA,
                "contract_id": "environment.lc1",
                "composition_family": "verified_atomic_side_effect",
                "allowed_goal_intents": ["demo_action"],
                "allowed_side_effect_policies": ["SEND_INPUT"],
                "action_affordance": {
                    "required_tags": ["input_action"],
                    "goal_parameter_bindings": {},
                    "literal_params": {},
                },
                "verification": {
                    "scene_path": "facts.done",
                    "operator": "truthy",
                    "expected": True,
                    "require_fresh": True,
                    "settle_seconds": 0.0,
                },
                "success_message": "SELF_AUTHORED_GOAL_VERIFIED",
                "failure_reason": "SELF_AUTHORED_POSTCONDITION_FAILED",
            },
        },
    ))


def _receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()


def _eligible(tmp_path: Path, *, name: str, message: str):
    source = tmp_path / f"{name}.blueprint_v2.json"
    save_blueprint_v2(_project(message), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        observed = store.observe_terminal_receipt(source, _receipt(source, f"run-{name}-{index}"), application_run_owner=owned_run(source, f"run-{name}-{index}")[0])
        assert observed.committed is True
    revision_id = store.evidence()[0].behavior_revision_id
    return source, store, BehaviorReliabilityEvaluator(store), revision_id


def _promote(tmp_path: Path, *, name: str = "one", message: str = "do verified thing", destination: Path | None = None):
    source, store, evaluator, revision_id = _eligible(tmp_path, name=name, message=message)
    target = destination or (tmp_path / f"{name}.learned.blueprint_v2.json")
    result = BehaviorPromotionService(evaluator, default_registry()).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=revision_id,
            destination_path=target,
            explicit_promotion_requested=True,
            request_id=f"lc1:{name}",
        ),
        current_catalog_revision=_catalog_revision(),
    )
    return source, store, result


def test_manifest_roundtrip_and_semantic_contract_are_non_executable(tmp_path: Path) -> None:
    _source, _store, result = _promote(tmp_path)
    manifest_path = Path(result.learned_capability_manifest_path)
    assert manifest_path == manifest_path_for_blueprint(result.promoted_asset_path)
    manifest = load_learned_capability_manifest(manifest_path)
    assert manifest.schema == LEARNED_CAPABILITY_MANIFEST_SCHEMA
    assert manifest.contract == LEARNED_CAPABILITY_MANIFEST_CONTRACT
    assert manifest.capability_id == result.capability_id
    assert manifest.revision == result.learned_capability_revision
    assert manifest.content_hash == result.learned_capability_content_hash
    assert manifest.intent_family == "demo_action"
    assert manifest.intent_signature["goal_id"] == "goal.semantic.lc1"
    assert manifest.effect_signature == {
        "kind": "verified_scene_state_transition",
        "scene_path": "facts.done",
        "operator": "truthy",
        "expected": True,
    }
    assert manifest.verification["require_fresh"] is True
    assert [item.port_id for item in manifest.typed_inputs] == ["invoke"]
    assert [item.port_id for item in manifest.typed_outputs] == ["completed"]
    assert manifest.executable_blueprint_ref.capability_export_id == result.capability_id
    assert manifest.executable_blueprint_ref.relative_locator == Path(result.promoted_asset_path).name
    assert manifest.admission_state == "promoted"
    assert compute_learned_capability_content_hash(manifest) == manifest.content_hash
    payload = manifest.to_dict()
    assert "runtime_authority" not in payload
    assert "input_authority" not in payload
    assert "runner" not in _canonical(payload).casefold()


def test_default_logical_capability_id_is_stable_across_behavior_revisions(tmp_path: Path) -> None:
    _s1, _store1, first = _promote(tmp_path / "a", name="a", message="revision one")
    _s2, _store2, second = _promote(tmp_path / "b", name="b", message="revision two")
    assert first.capability_id == second.capability_id
    assert first.behavior_revision_id != second.behavior_revision_id
    assert first.learned_capability_revision != second.learned_capability_revision
    assert first.learned_capability_content_hash != second.learned_capability_content_hash


def test_content_identity_excludes_logical_identity_locator_and_provenance_time(tmp_path: Path) -> None:
    _source, _store, result = _promote(tmp_path)
    manifest = load_learned_capability_manifest(result.learned_capability_manifest_path)
    payload = manifest.to_dict()
    mutated = deepcopy(payload)
    mutated["capability_id"] = "logical.alias.with.same.content"
    mutated["revision"] = "learned.capability.revision.alias"
    mutated["executable_blueprint_ref"]["relative_locator"] = "moved/renamed.blueprint_v2.json"
    mutated["provenance"]["created_at_ms"] += 999999
    clone = LearnedCapabilityManifest.from_dict(mutated)
    assert clone.capability_id != manifest.capability_id
    assert clone.content_hash == manifest.content_hash
    assert compute_learned_capability_content_hash(clone) == manifest.content_hash


def test_manifest_first_catalog_does_not_parse_blueprint_body(tmp_path: Path, monkeypatch) -> None:
    _source, _store, result = _promote(tmp_path)
    import automation_studio.capability_discovery as discovery_module

    def forbidden_loader(_path):
        raise AssertionError("manifest-first discovery must not parse every Blueprint")

    monkeypatch.setattr(discovery_module, "load_blueprint_v2", forbidden_loader)
    catalog = build_capability_catalog_snapshot(default_registry(), blueprint_paths=[result.promoted_asset_path])
    learned = [item for item in catalog.descriptors if item.capability_id == result.capability_id]
    assert len(learned) == 1
    descriptor = learned[0]
    assert descriptor.source_identity == f"learned_manifest:{result.capability_id}@{result.learned_capability_revision}"
    assert descriptor.source_path == Path(result.promoted_asset_path).resolve().as_posix()


def test_moving_blueprint_and_manifest_does_not_change_descriptor_identity(tmp_path: Path) -> None:
    _source, _store, result = _promote(tmp_path / "original")
    original_blueprint = Path(result.promoted_asset_path)
    original_manifest = Path(result.learned_capability_manifest_path)
    original_catalog = build_capability_catalog_snapshot(default_registry(), blueprint_paths=[original_blueprint])
    original_descriptor = next(item for item in original_catalog.descriptors if item.capability_id == result.capability_id)

    moved_dir = tmp_path / "moved" / "somewhere_else"
    moved_dir.mkdir(parents=True)
    moved_blueprint = moved_dir / original_blueprint.name
    moved_manifest = manifest_path_for_blueprint(moved_blueprint)
    shutil.copy2(original_blueprint, moved_blueprint)
    shutil.copy2(original_manifest, moved_manifest)
    moved_catalog = build_capability_catalog_snapshot(default_registry(), blueprint_paths=[moved_blueprint])
    moved_descriptor = next(item for item in moved_catalog.descriptors if item.capability_id == result.capability_id)
    assert moved_descriptor.descriptor_id == original_descriptor.descriptor_id
    assert moved_descriptor.source_identity == original_descriptor.source_identity
    assert moved_descriptor.source_path != original_descriptor.source_path


def test_library_v02_allows_same_logical_capability_multiple_revisions(tmp_path: Path) -> None:
    repo = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _s1, _store1, first = _promote(tmp_path / "src1", name="r1", message="revision one", destination=repo.destination_for_revision("behavior-revision-r1"))
    _s2, _store2, second = _promote(tmp_path / "src2", name="r2", message="revision two", destination=repo.destination_for_revision("behavior-revision-r2"))
    # The promotion destination is independent of the evidence revision token used
    # by this test; the logical identity still comes from the same semantic scope.
    assert first.capability_id == second.capability_id
    assert first.learned_capability_revision != second.learned_capability_revision
    assert repo.register_promotion(first).ok is True
    assert repo.register_promotion(second).ok is True
    snapshot = repo.snapshot(validate_assets=True)
    assert snapshot["entry_count"] == 2
    assert snapshot["usable_entry_count"] == 2
    entries = snapshot["entries"]
    assert {item["capability_id"] for item in entries} == {first.capability_id}
    assert len({item["learned_capability_revision"] for item in entries}) == 2
    assert all(item["legacy_asset"] is False for item in entries)
    assert all(item["manifest_path"] for item in entries)


def test_legacy_v01_library_remains_readable_without_auto_identity_rewrite(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    asset = root / "assets" / "legacy.blueprint_v2.json"
    asset.parent.mkdir(parents=True)
    save_blueprint_v2(_project(), asset)
    asset_sha = "sha256:" + sha256(asset.read_bytes()).hexdigest()
    state = {
        "schema": LEGACY_LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
        "contract": LEGACY_LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
        "revision": 3,
        "entries": [
            {
                "schema": LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
                "behavior_revision_id": "legacy-behavior-revision",
                "learning_scope_id": "legacy-scope",
                "capability_id": "legacy-capability-id-do-not-rewrite",
                "capability_revision_or_hash": "legacy-capability-revision",
                "relative_path": "assets/legacy.blueprint_v2.json",
                "promoted_asset_sha256": asset_sha,
                "source_blueprint_sha256": asset_sha,
                "promotion_policy_id": "legacy-policy",
                "evidence_ids": ["legacy-evidence"],
                "registered_at_ms": 1,
                "enabled": True,
            }
        ],
    }
    state["state_hash"] = _state_hash(state)
    (root / "learned_behavior_library_v1.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
    repo = LearnedBehaviorLibraryRepository(root)
    loaded = repo.load()
    assert loaded.ok is True
    assert loaded.state["entries"][0]["capability_id"] == "legacy-capability-id-do-not-rewrite"
    assert repo.discoverable_asset_paths() == (asset.resolve(),)
    snapshot = repo.snapshot(validate_assets=True)
    assert snapshot["usable_entry_count"] == 1
    assert snapshot["entries"][0]["integrity_reason"] == "legacy_exact_hash"


def test_unknown_manifest_schema_fails_closed(tmp_path: Path) -> None:
    _source, _store, result = _promote(tmp_path)
    path = Path(result.learned_capability_manifest_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema"] = "learned_capability_manifest_future_unknown"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(LearnedCapabilityManifestError, match="SCHEMA_UNSUPPORTED"):
        load_learned_capability_manifest(path)


def test_mutable_blueprint_is_rejected_by_manifest_exact_hash(tmp_path: Path) -> None:
    _source, _store, result = _promote(tmp_path)
    manifest = load_learned_capability_manifest(result.learned_capability_manifest_path)
    blueprint = Path(result.promoted_asset_path)
    project = load_blueprint_v2(blueprint)
    project.node_map()["action"].params["message"] = "mutated after manifest"
    save_blueprint_v2(project, blueprint)
    with pytest.raises(LearnedCapabilityManifestError, match="BLUEPRINT_HASH_MISMATCH"):
        validate_manifest_blueprint_integrity(manifest, blueprint, load_project=False)


def test_manifest_resource_and_dependency_refs_roundtrip_without_authority() -> None:
    payload = {
        "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "capability_id": "capability.test.refs",
        "revision": "learned.capability.revision.refs",
        "content_hash": "pending",
        "intent_family": "test",
        "intent_signature": {"goal_id": "goal.refs"},
        "typed_inputs": [],
        "typed_outputs": [],
        "preconditions": [{"kind": "test", "value": True}],
        "effect_signature": {"kind": "test_effect", "value": True},
        "verification": {"kind": "test_verification", "value": True},
        "applicability": {"environment_contract_id": "env.refs"},
        "executable_blueprint_ref": {
            "blueprint_sha256": "sha256:" + "a" * 64,
            "project_uid": "",
            "definition_document_id": "definition.refs",
            "capability_export_id": "capability.test.refs",
            "capability_export_revision": "sha256:" + "b" * 64,
            "interface_id": "interface.refs",
            "interface_revision": "sha256:" + "c" * 64,
            "relative_locator": "refs.blueprint_v2.json",
        },
        "model_resource_refs": [{"ref_id": "model:one", "revision_or_hash": "rev1", "required": True}],
        "observer_profile_refs": [{"ref_id": "observer:one", "revision_or_hash": "", "required": True}],
        "dependency_refs": [{"ref_id": "capability:dependency", "revision_or_hash": "rev2", "required": True}],
        "provenance": {"evidence_ids": ["e1"]},
        "admission_state": "promoted",
        "display_name": "Refs",
        "description": "",
        "semantic_tags": ["learned_behavior"],
        "role_tags": ["behavior"],
        "side_effect_policy": "OBSERVE",
    }
    payload["content_hash"] = compute_learned_capability_content_hash(payload)
    manifest = LearnedCapabilityManifest.from_dict(payload)
    clone = LearnedCapabilityManifest.from_dict(manifest.to_dict())
    assert clone.model_resource_refs[0].ref_id == "model:one"
    assert clone.observer_profile_refs[0].ref_id == "observer:one"
    assert clone.dependency_refs[0].ref_id == "capability:dependency"


def test_lc1_modules_have_no_execution_mcp_or_strategy_authority_imports() -> None:
    targets = [
        ROOT / "automation_studio" / "learned_capability_manifest.py",
        ROOT / "automation_studio" / "learned_behavior_library.py",
        ROOT / "automation_studio" / "capability_discovery.py",
    ]
    forbidden_import_tokens = (
        "runtime_plan.runner",
        "canonical_product_run_service",
        "canonical_application_run_service",
        "input_ownership",
        "external_agent_",
        "external_integration",
        "strategy_memory_repository",
    )
    for path in targets:
        source = path.read_text(encoding="utf-8").casefold()
        import_lines = "\n".join(line for line in source.splitlines() if line.lstrip().startswith(("from ", "import ")))
        for token in forbidden_import_tokens:
            assert token not in import_lines, f"{path.name} imported forbidden authority token {token}"
