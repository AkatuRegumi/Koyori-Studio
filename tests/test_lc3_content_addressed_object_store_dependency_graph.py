from __future__ import annotations

from tests.ic5_fixtures import with_effect_boundary, owned_run

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio.behavior_learning import BehaviorLearningEvidenceStore
from automation_studio.behavior_promotion import BehaviorPromotionRequest, BehaviorPromotionService
from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator
from automation_studio.blueprint_draft_authoring import BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_dependency_graph import (
    CAPABILITY_RELATION,
    MODEL_RELATION,
    OBSERVER_RELATION,
    LearnedCapabilityDependencyGraphError,
    LearnedCapabilityDependencyGraphRepository,
    validate_learned_capability_dependency_graph_state,
)
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest,
    compute_learned_capability_content_hash,
    save_learned_capability_manifest,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
from automation_studio.learned_knowledge_object_store import (
    LearnedKnowledgeObjectStore,
    LearnedKnowledgeObjectStoreError,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA


ROOT = Path(__file__).resolve().parents[1]


def _sha(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    return _sha(path.read_bytes())


def _catalog_revision() -> str:
    return build_capability_catalog_snapshot(default_registry()).catalog_revision


def _project(message: str) -> BlueprintV2Project:
    return BlueprintV2Project(
        name="LC3 Learned Candidate",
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
                "proposal_id": "proposal.lc3",
                "recipe_id": "recipe.lc3",
                "goal_id": "goal.semantic.lc3",
                "catalog_revision": _catalog_revision(),
                "seed_source_sha256": "sha256:seed-lc3",
            },
            "self_authoring_environment_contract": {
                "schema": SELF_AUTHORING_ENVIRONMENT_SCHEMA,
                "contract_id": "environment.lc3",
                "composition_family": "verified_atomic_side_effect",
                "allowed_goal_intents": ["demo_action"],
                "allowed_side_effect_policies": ["SEND_INPUT"],
                "action_affordance": {"required_tags": ["input_action"], "goal_parameter_bindings": {}, "literal_params": {}},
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
    )


def _receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()


def _register_project(repo: LearnedBehaviorLibraryRepository, tmp_path: Path):
    source = tmp_path / "source.blueprint_v2.json"
    save_blueprint_v2(with_effect_boundary(_project("lc3 cas integration")), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        owner, outcome = owned_run(source, f"lc3-run-{index}")
        assert store.observe_terminal_receipt(source, outcome.receipt, application_run_owner=owner).committed is True
    revision_id = store.evidence()[0].behavior_revision_id
    result = BehaviorPromotionService(BehaviorReliabilityEvaluator(store), default_registry()).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=revision_id,
            destination_path=repo.destination_for_revision(revision_id),
            explicit_promotion_requested=True,
            request_id="lc3:cas",
        ),
        current_catalog_revision=_catalog_revision(),
    )
    registration = repo.register_promotion(result)
    assert registration.ok is True
    return result


def test_content_addressed_object_store_deduplicates_by_exact_sha_and_fails_closed_on_corruption(tmp_path: Path) -> None:
    store = LearnedKnowledgeObjectStore(tmp_path)
    payload = b"same immutable learned asset bytes"
    first = store.put_bytes(payload, object_kind="test_asset")
    second = store.put_bytes(payload, object_kind="another_logical_reference")
    assert first.ok is True and first.created is True and first.deduplicated is False
    assert second.ok is True and second.created is False and second.deduplicated is True
    assert first.ref.content_hash == second.ref.content_hash == _sha(payload)
    assert first.object_path == second.object_path
    object_path = Path(first.object_path)
    assert object_path.relative_to(tmp_path).parts[:3] == ("objects", "sha256", first.ref.content_hash.split(":", 1)[1][:2])
    assert store.resolve(first.ref.content_hash) == object_path.resolve()
    snapshot = store.snapshot()
    assert snapshot["content_addressed"] is True
    assert snapshot["deduplicated"] is True
    assert snapshot["runtime_authority"] is False
    assert snapshot["package_admission_authority"] is False

    object_path.write_bytes(b"corrupted")
    assert store.resolve(first.ref.content_hash) is None
    with pytest.raises(LearnedKnowledgeObjectStoreError, match="EXISTING_HASH_MISMATCH"):
        store.put_bytes(payload, expected_hash=first.ref.content_hash)


def test_library_registration_archives_manifest_and_blueprint_into_cas_without_changing_execution_locator(tmp_path: Path) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    result = _register_project(library, tmp_path)
    object_store = LearnedKnowledgeObjectStore(library.root)
    assert object_store.contains(result.promoted_asset_sha256)
    assert object_store.contains(result.learned_capability_manifest_sha256)
    snapshot = library.snapshot(validate_assets=True)
    assert snapshot["object_store"]["content_addressed"] is True
    assert snapshot["entries"][0]["cas_blueprint_present"] is True
    assert snapshot["entries"][0]["cas_manifest_present"] is True
    # LC3 does not replace the normal Library locator or make CAS an execution path.
    assert snapshot["entries"][0]["asset_path"] == Path(result.promoted_asset_path).resolve().as_posix()
    assert snapshot["runtime_authority"] is False


def _manifest_payload(
    capability_id: str,
    revision: str,
    blueprint_sha: str,
    *,
    dependency_refs: list[dict] | None = None,
    model_refs: list[dict] | None = None,
    observer_refs: list[dict] | None = None,
) -> dict:
    payload = {
        "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "capability_id": capability_id,
        "revision": revision,
        "content_hash": "pending",
        "intent_family": "test.intent",
        "intent_signature": {"intent": capability_id},
        "typed_inputs": [],
        "typed_outputs": [],
        "preconditions": [],
        "effect_signature": {"effect": capability_id},
        "verification": {"kind": "fixture"},
        "applicability": {"scope": "fixture"},
        "executable_blueprint_ref": {
            "blueprint_sha256": blueprint_sha,
            "project_uid": "",
            "definition_document_id": "fixture.definition",
            "capability_export_id": capability_id,
            "capability_export_revision": revision,
            "interface_id": "fixture.interface",
            "interface_revision": "fixture.interface.rev1",
            "relative_locator": f"assets/{capability_id}_{revision}.blueprint_v2.json",
        },
        "model_resource_refs": model_refs or [],
        "observer_profile_refs": observer_refs or [],
        "dependency_refs": dependency_refs or [],
        "provenance": {"source": "lc3-fixture"},
        "admission_state": "promoted",
        "display_name": capability_id,
        "description": "dependency graph fixture",
        "semantic_tags": ["fixture"],
        "role_tags": [],
        "side_effect_policy": "OBSERVE",
    }
    payload["content_hash"] = compute_learned_capability_content_hash(payload)
    return payload


def _registry_entry(root: Path, manifest: LearnedCapabilityManifest) -> LearnedCapabilityRegistryEntry:
    manifest_rel = f"manifests/{manifest.capability_id}_{manifest.revision}.learned_capability_manifest.json"
    manifest_path = root / manifest_rel
    save_learned_capability_manifest(manifest, manifest_path)
    blueprint_hash = manifest.executable_blueprint_ref.blueprint_sha256
    return LearnedCapabilityRegistryEntry(
        entry_key=f"{manifest.capability_id}@{manifest.revision}",
        capability_id=manifest.capability_id,
        revision=manifest.revision,
        content_hash=manifest.content_hash,
        intent_family=manifest.intent_family,
        intent_signature=deepcopy(manifest.intent_signature),
        effect_signature=deepcopy(manifest.effect_signature),
        applicability=deepcopy(manifest.applicability),
        admission_state=manifest.admission_state,
        display_name=manifest.display_name,
        description=manifest.description,
        semantic_tags=manifest.semantic_tags,
        role_tags=manifest.role_tags,
        side_effect_policy=manifest.side_effect_policy,
        input_signatures=(),
        output_signatures=(),
        applicability_terms=(),
        semantic_tokens=(),
        manifest_relative_path=manifest_rel,
        manifest_sha256=_file_sha(manifest_path),
        blueprint_relative_path=manifest.executable_blueprint_ref.relative_locator,
        blueprint_sha256=blueprint_hash,
        provenance=deepcopy(manifest.provenance),
    )


class _FakeRegistry:
    def __init__(self, state: dict) -> None:
        self.state = state
        self.calls = 0

    def synchronize(self) -> dict:
        self.calls += 1
        return deepcopy(self.state)


def _graph_repo(root: Path, entries: list[LearnedCapabilityRegistryEntry]):
    state = {
        "registry_revision": _sha(json.dumps([entry.to_dict() for entry in entries], sort_keys=True).encode()),
        "entries": [entry.to_dict() for entry in entries],
    }
    fake = _FakeRegistry(state)
    return LearnedCapabilityDependencyGraphRepository(root, registry_repository=fake), fake


def test_repeated_planning_reads_isolate_results_and_reject_same_size_tampering(tmp_path):
    import os

    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_project(library, tmp_path)
    graph, _ = _graph_repo(tmp_path / "graph", [])
    graph.synchronize()
    library.load().state["entries"].clear()
    graph.load()["nodes"].append({})
    assert len(library.load().state["entries"]) == 1
    assert graph.load()["nodes"] == []

    for repository in (library, graph):
        path = repository.path
        stat = path.stat()
        raw = path.read_bytes()
        digest = json.loads(raw)["state_hash"].encode()
        changed = digest[:-1] + (b"0" if digest[-1:] != b"0" else b"1")
        path.write_bytes(raw.replace(digest, changed))
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert library.load().error_code == "LEARNED_BEHAVIOR_LIBRARY_STATE_HASH_MISMATCH"
    with pytest.raises(LearnedCapabilityDependencyGraphError, match="STATE_HASH_MISMATCH"):
        graph.load()


def test_dependency_graph_resolves_exact_capability_refs_and_projects_model_observer_edges_without_execution(tmp_path: Path) -> None:
    fake_blueprint_sha = _sha(b"blueprint")
    child = LearnedCapabilityManifest.from_dict(_manifest_payload("child", "r1", fake_blueprint_sha))
    parent = LearnedCapabilityManifest.from_dict(
        _manifest_payload(
            "parent", "r1", fake_blueprint_sha,
            dependency_refs=[{"ref_id": "child", "revision_or_hash": "r1", "required": True}],
            model_refs=[{"ref_id": "model.enemy", "revision_or_hash": "model-r2", "required": True}],
            observer_refs=[{"ref_id": "observer.room", "revision_or_hash": "obs-hash", "required": True}],
        )
    )
    entries = [_registry_entry(tmp_path, child), _registry_entry(tmp_path, parent)]
    repo, fake = _graph_repo(tmp_path, entries)
    state = repo.synchronize()
    validate_learned_capability_dependency_graph_state(state)
    parent_edges = repo.dependencies_for("parent@r1", ensure_current=False)
    by_relation = {item["relation"]: item for item in parent_edges}
    assert by_relation[CAPABILITY_RELATION]["resolution_state"] == "resolved"
    assert by_relation[CAPABILITY_RELATION]["target_entry_key"] == "child@r1"
    assert by_relation[MODEL_RELATION]["resolution_state"] == "external_reference"
    assert by_relation[OBSERVER_RELATION]["resolution_state"] == "external_reference"
    assert repo.dependents_for("child@r1", ensure_current=False)[0]["source_entry_key"] == "parent@r1"
    snapshot = repo.snapshot(ensure_current=False)
    assert snapshot["derived_from_manifest"] is True
    assert snapshot["blueprint_body_parsed"] is False
    assert snapshot["scheduling_authority"] is False
    assert snapshot["runtime_authority"] is False
    # unchanged source revision reuses the derived graph file
    before = fake.calls
    repo.synchronize()
    assert fake.calls == before + 1  # source is checked, graph is not rebuilt/reparsed


def test_dependency_graph_reports_missing_ambiguous_and_cycles_without_inventing_revision_policy(tmp_path: Path) -> None:
    bp = _sha(b"bp")
    dep1 = LearnedCapabilityManifest.from_dict(_manifest_payload("dep", "r1", bp))
    dep2 = LearnedCapabilityManifest.from_dict(_manifest_payload("dep", "r2", bp))
    ambiguous = LearnedCapabilityManifest.from_dict(
        _manifest_payload("ambiguous", "r1", bp, dependency_refs=[{"ref_id": "dep", "revision_or_hash": "", "required": True}])
    )
    missing = LearnedCapabilityManifest.from_dict(
        _manifest_payload("missing", "r1", bp, dependency_refs=[{"ref_id": "does.not.exist", "revision_or_hash": "", "required": True}])
    )
    cycle_a = LearnedCapabilityManifest.from_dict(
        _manifest_payload("cycle.a", "r1", bp, dependency_refs=[{"ref_id": "cycle.b", "revision_or_hash": "r1", "required": True}])
    )
    cycle_b = LearnedCapabilityManifest.from_dict(
        _manifest_payload("cycle.b", "r1", bp, dependency_refs=[{"ref_id": "cycle.a", "revision_or_hash": "r1", "required": True}])
    )
    manifests = [dep1, dep2, ambiguous, missing, cycle_a, cycle_b]
    repo, _ = _graph_repo(tmp_path, [_registry_entry(tmp_path, item) for item in manifests])
    state = repo.synchronize()
    edge_by_source = {}
    for edge in state["edges"]:
        edge_by_source.setdefault(edge["source_entry_key"], []).append(edge)
    assert edge_by_source["ambiguous@r1"][0]["resolution_state"] == "ambiguous"
    assert set(edge_by_source["ambiguous@r1"][0]["candidate_target_keys"]) == {"dep@r1", "dep@r2"}
    assert edge_by_source["missing@r1"][0]["resolution_state"] == "missing_required"
    assert state["cycles"] == [["cycle.a@r1", "cycle.b@r1"]]
    snapshot = repo.snapshot(ensure_current=False)
    assert snapshot["ambiguous_count"] == 1
    assert snapshot["missing_required_count"] == 1
    assert snapshot["cycle_count"] == 1
    assert snapshot["package_admission_authority"] is False


def test_lc3_modules_do_not_import_execution_or_external_authority() -> None:
    for relative in (
        "automation_studio/learned_knowledge_object_store.py",
        "automation_studio/learned_capability_dependency_graph.py",
    ):
        text = (ROOT / relative).read_text(encoding="utf-8")
        forbidden = (
            "runtime_plan.runner",
            "canonical_application_run_service",
            "canonical_product_run_service",
            "InputOwnership",
            "strategy_memory",
            "external_agent",
            "resident_local_control",
        )
        assert all(token not in text for token in forbidden)
