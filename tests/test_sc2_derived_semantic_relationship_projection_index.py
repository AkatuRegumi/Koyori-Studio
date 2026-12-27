from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio.learned_capability_dependency_graph import LearnedCapabilityDependencyGraphRepository
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest,
    compute_learned_capability_content_hash,
    save_learned_capability_manifest,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
from automation_studio.learned_capability_semantic_contract import normalize_scene_state_predicate
from automation_studio.learned_capability_semantic_index import (
    CONFLICTS_WITH_RELATION,
    LEARNED_CAPABILITY_SEMANTIC_INDEX_CONTRACT,
    LEARNED_CAPABILITY_SEMANTIC_INDEX_STATE_SCHEMA,
    PROVIDES_FACT_RELATION,
    REQUIRES_FACT_RELATION,
    VERIFIED_BY_RELATION,
    LearnedCapabilitySemanticIndexError,
    LearnedCapabilitySemanticIndexRepository,
    effect_satisfies_predicate,
    predicates_provably_conflict,
    validate_learned_capability_semantic_index_state,
)


ROOT = Path(__file__).resolve().parents[1]


def _sha(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    return _sha(path.read_bytes())


def _manifest_payload(
    capability_id: str,
    revision: str,
    blueprint_sha: str,
    *,
    required_predicates: list[dict] | None = None,
    effect_path: str = "facts.done",
    effect_operator: str = "eq",
    effect_expected=True,
    dependency_refs: list[dict] | None = None,
    admission_state: str = "promoted",
    legacy_unusable: bool = False,
) -> dict:
    preconditions = [
        {"kind": "environment_contract", "contract_id": "environment.sc2"},
        {"kind": "side_effect_policy", "one_of": ["SEND_INPUT"]},
    ]
    preconditions.extend(deepcopy(required_predicates or []))
    effect = (
        {"state": "done"}
        if legacy_unusable
        else {
            "kind": "verified_scene_state_transition",
            "scene_path": effect_path,
            "operator": effect_operator,
            "expected": deepcopy(effect_expected),
        }
    )
    verification = (
        {"kind": "legacy-fixture"}
        if legacy_unusable
        else {
            "scene_path": effect_path,
            "operator": effect_operator,
            "expected": deepcopy(effect_expected),
            "require_fresh": True,
            "settle_seconds": 0.0,
        }
    )
    applicability = (
        {"scope": "legacy"}
        if legacy_unusable
        else {
            "learning_scope_id": "scope.sc2",
            "environment_contract_id": "environment.sc2",
            "composition_family": "verified_atomic_side_effect",
            "allowed_goal_intents": ["generic_action"],
            "allowed_side_effect_policies": ["SEND_INPUT"],
            "action_affordance": {"required_tags": ["generic"]},
        }
    )
    payload = {
        "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "capability_id": capability_id,
        "revision": revision,
        "content_hash": "pending",
        "intent_family": "generic_action",
        "intent_signature": {
            "goal_id": f"goal.{capability_id}",
            "allowed_goal_intents": ["generic_action"],
            "environment_contract_id": "environment.sc2",
        },
        "typed_inputs": [],
        "typed_outputs": [],
        "preconditions": preconditions,
        "effect_signature": effect,
        "verification": verification,
        "applicability": applicability,
        "executable_blueprint_ref": {
            "blueprint_sha256": blueprint_sha,
            "project_uid": "",
            "definition_document_id": "definition.sc2",
            "capability_export_id": capability_id,
            "capability_export_revision": revision,
            "interface_id": "interface.sc2",
            "interface_revision": "interface.rev1",
            "relative_locator": f"assets/{capability_id}-{revision}.blueprint_v2.json",
        },
        "model_resource_refs": [],
        "observer_profile_refs": [],
        "dependency_refs": deepcopy(dependency_refs or []),
        "provenance": {"source": "sc2-test"},
        "admission_state": admission_state,
        "display_name": capability_id,
        "description": "SC2 semantic relationship fixture",
        "semantic_tags": ["sc2"],
        "role_tags": [],
        "side_effect_policy": "SEND_INPUT",
    }
    payload["content_hash"] = compute_learned_capability_content_hash(payload)
    return payload


def _materialize_manifest(
    root: Path,
    capability_id: str,
    revision: str = "r1",
    **kwargs,
) -> tuple[LearnedCapabilityManifest, LearnedCapabilityRegistryEntry]:
    blueprint_path = root / "assets" / f"{capability_id}-{revision}.blueprint_v2.json"
    blueprint_path.parent.mkdir(parents=True, exist_ok=True)
    blueprint_path.write_text(json.dumps({"capability_id": capability_id, "revision": revision}), encoding="utf-8")
    blueprint_sha = _file_sha(blueprint_path)
    manifest = LearnedCapabilityManifest.from_dict(
        _manifest_payload(capability_id, revision, blueprint_sha, **kwargs)
    )
    manifest_path = root / "manifests" / f"{capability_id}-{revision}.manifest.json"
    save_learned_capability_manifest(manifest, manifest_path)
    entry = LearnedCapabilityRegistryEntry(
        entry_key=f"{capability_id}@{revision}",
        capability_id=capability_id,
        revision=revision,
        content_hash=manifest.content_hash,
        intent_family=manifest.intent_family,
        intent_signature=deepcopy(manifest.intent_signature),
        effect_signature=deepcopy(manifest.effect_signature),
        applicability=deepcopy(manifest.applicability),
        admission_state=manifest.admission_state,
        display_name=manifest.display_name,
        description=manifest.description,
        semantic_tags=tuple(manifest.semantic_tags),
        role_tags=tuple(manifest.role_tags),
        side_effect_policy=manifest.side_effect_policy,
        input_signatures=(),
        output_signatures=(),
        applicability_terms=(),
        semantic_tokens=(),
        manifest_relative_path=manifest_path.relative_to(root).as_posix(),
        manifest_sha256=_file_sha(manifest_path),
        blueprint_relative_path=blueprint_path.relative_to(root).as_posix(),
        blueprint_sha256=blueprint_sha,
        provenance=deepcopy(manifest.provenance),
    )
    return manifest, entry


class _FakeRegistry:
    def __init__(self, entries: list[LearnedCapabilityRegistryEntry]) -> None:
        self.entries = list(entries)
        self.calls = 0

    @property
    def state(self) -> dict:
        payload = [entry.to_dict() for entry in sorted(self.entries, key=lambda item: item.entry_key)]
        return {
            "registry_revision": _sha(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()),
            "entries": payload,
        }

    def synchronize(self) -> dict:
        self.calls += 1
        return deepcopy(self.state)


def _repo(root: Path, entries: list[LearnedCapabilityRegistryEntry]):
    fake = _FakeRegistry(entries)
    dependency = LearnedCapabilityDependencyGraphRepository(root, registry_repository=fake)
    semantic = LearnedCapabilitySemanticIndexRepository(
        root,
        registry_repository=fake,
        dependency_graph_repository=dependency,
    )
    return semantic, dependency, fake


def test_sc2_projects_two_unrelated_domains_and_answers_provider_requirement_verification_queries_without_blueprint_parse(tmp_path: Path, monkeypatch) -> None:
    _, open_warehouse = _materialize_manifest(
        tmp_path,
        "warehouse.open",
        effect_path="warehouse.open",
        effect_operator="eq",
        effect_expected=True,
    )
    _, withdraw = _materialize_manifest(
        tmp_path,
        "warehouse.withdraw",
        required_predicates=[
            {
                "kind": "scene_state_predicate",
                "scene_path": "warehouse.open",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            }
        ],
        effect_path="inventory.item_present",
        effect_operator="eq",
        effect_expected=True,
    )
    _, save_document = _materialize_manifest(
        tmp_path,
        "document.save",
        required_predicates=[
            {
                "kind": "scene_state_predicate",
                "scene_path": "document.locked",
                "operator": "falsy",
                "expected": False,
                "require_fresh": True,
            }
        ],
        effect_path="document.saved",
        effect_operator="eq",
        effect_expected=True,
    )
    repo, _, fake = _repo(tmp_path, [open_warehouse, withdraw, save_document])
    state = repo.synchronize()
    validate_learned_capability_semantic_index_state(state)
    assert state["schema"] == LEARNED_CAPABILITY_SEMANTIC_INDEX_STATE_SCHEMA
    assert state["contract"] == LEARNED_CAPABILITY_SEMANTIC_INDEX_CONTRACT
    registry_revision = fake.state["registry_revision"]

    import automation_studio.learned_capability_semantic_index as semantic_module

    def forbidden_manifest_loader(_path):
        raise AssertionError("semantic relationship query must not reparse Manifest")

    monkeypatch.setattr(semantic_module, "decode_learned_capability_manifest", forbidden_manifest_loader)
    monkeypatch.setattr(
        semantic_module,
        "project_learned_capability_semantics",
        lambda _manifest: (_ for _ in ()).throw(AssertionError("query must reuse persisted SC1 projection")),
    )

    warehouse_open = normalize_scene_state_predicate(
        {"scene_path": "warehouse.open", "operator": "eq", "expected": True, "require_fresh": True}
    )
    inventory_present = normalize_scene_state_predicate(
        {"scene_path": "inventory.item_present", "operator": "truthy", "expected": True, "require_fresh": True}
    )
    document_saved = normalize_scene_state_predicate(
        {"scene_path": "document.saved", "operator": "eq", "expected": True, "require_fresh": True}
    )

    providers = repo.capabilities_providing(
        warehouse_open, expected_registry_revision=registry_revision, ensure_current=False
    )
    assert [item.entry.entry_key for item in providers] == ["warehouse.open@r1"]
    assert providers[0].relation == PROVIDES_FACT_RELATION
    assert providers[0].to_dict()["candidate_only"] is True

    requirements = repo.capabilities_requiring(
        warehouse_open, expected_registry_revision=registry_revision, ensure_current=False
    )
    assert [item.entry.entry_key for item in requirements] == ["warehouse.withdraw@r1"]
    assert requirements[0].relation == REQUIRES_FACT_RELATION

    # eq=True is strong enough to satisfy a truthy goal without changing the stored fact identity.
    assert [item.entry.entry_key for item in repo.capabilities_providing(inventory_present, ensure_current=False)] == [
        "warehouse.withdraw@r1"
    ]
    assert repo.capabilities_providing(document_saved, ensure_current=False)[0].entry.entry_key == "document.save@r1"
    assert repo.capabilities_verifying(document_saved, ensure_current=False)[0].relation == VERIFIED_BY_RELATION

    snapshot = repo.snapshot(ensure_current=False)
    assert snapshot["entry_count"] == 3
    assert snapshot["manifest_parse_on_query"] is False
    assert snapshot["blueprint_parse_on_query"] is False
    assert snapshot["planner_authority"] is False
    assert snapshot["runtime_authority"] is False
    assert snapshot["input_authority"] is False


def test_sc2_semantic_index_is_deterministic_for_same_registry_and_dependency_snapshot(tmp_path: Path) -> None:
    _, first = _materialize_manifest(tmp_path, "cap.first", effect_path="facts.first")
    _, second = _materialize_manifest(tmp_path, "cap.second", effect_path="facts.second")
    repo, _, _ = _repo(tmp_path, [first, second])
    state1 = repo.synchronize()
    state2 = repo.synchronize()
    assert state2["semantic_index_revision"] == state1["semantic_index_revision"]
    assert state2["state_hash"] == state1["state_hash"]
    assert state2 == state1


def test_sc2_unnormalizable_or_unadmitted_manifest_remains_indexed_for_diagnostics_but_not_semantic_relationship_queries(tmp_path: Path) -> None:
    _, unusable = _materialize_manifest(tmp_path, "cap.legacy", legacy_unusable=True)
    _, deprecated = _materialize_manifest(tmp_path, "cap.deprecated", admission_state="deprecated")
    repo, _, _ = _repo(tmp_path, [unusable, deprecated])
    state = repo.synchronize()
    by_key = {item["entry_key"]: item for item in state["entries"]}
    assert by_key["cap.legacy@r1"]["planning_eligible"] is False
    assert by_key["cap.legacy@r1"]["semantic_relationship_eligible"] is False
    assert by_key["cap.deprecated@r1"]["semantic_relationship_eligible"] is False
    goal = normalize_scene_state_predicate(
        {"scene_path": "facts.done", "operator": "eq", "expected": True, "require_fresh": True}
    )
    assert repo.capabilities_providing(goal, ensure_current=False) == ()


def test_sc2_dependency_missing_ambiguous_and_cycle_diagnostics_fail_closed_for_semantic_relationship_eligibility(tmp_path: Path) -> None:
    _, dep1 = _materialize_manifest(tmp_path, "dep", "r1", effect_path="dep.ready")
    _, dep2 = _materialize_manifest(tmp_path, "dep", "r2", effect_path="dep.ready")
    _, ambiguous = _materialize_manifest(
        tmp_path,
        "cap.ambiguous",
        dependency_refs=[{"ref_id": "dep", "revision_or_hash": "", "required": True}],
        effect_path="ambiguous.done",
    )
    _, missing = _materialize_manifest(
        tmp_path,
        "cap.missing",
        dependency_refs=[{"ref_id": "does.not.exist", "revision_or_hash": "", "required": True}],
        effect_path="missing.done",
    )
    _, cycle_a = _materialize_manifest(
        tmp_path,
        "cycle.a",
        dependency_refs=[{"ref_id": "cycle.b", "revision_or_hash": "r1", "required": True}],
        effect_path="cycle.a.done",
    )
    _, cycle_b = _materialize_manifest(
        tmp_path,
        "cycle.b",
        dependency_refs=[{"ref_id": "cycle.a", "revision_or_hash": "r1", "required": True}],
        effect_path="cycle.b.done",
    )
    repo, _, _ = _repo(tmp_path, [dep1, dep2, ambiguous, missing, cycle_a, cycle_b])
    state = repo.synchronize()
    by_key = {item["entry_key"]: item for item in state["entries"]}

    assert by_key["cap.ambiguous@r1"]["planning_eligible"] is True
    assert by_key["cap.ambiguous@r1"]["semantic_relationship_eligible"] is False
    assert any(item.startswith("dependency_ambiguous:dep") for item in repo.dependency_diagnostics_for("cap.ambiguous@r1", ensure_current=False))
    assert any(item.startswith("dependency_missing_required:does.not.exist") for item in repo.dependency_diagnostics_for("cap.missing@r1", ensure_current=False))
    assert any(item.startswith("dependency_cycle:") for item in repo.dependency_diagnostics_for("cycle.a@r1", ensure_current=False))
    assert any(item.startswith("dependency_cycle:") for item in repo.dependency_diagnostics_for("cycle.b@r1", ensure_current=False))


def test_sc2_registry_revision_is_pinned_and_drift_fails_closed(tmp_path: Path) -> None:
    _, first = _materialize_manifest(tmp_path, "cap.first", effect_path="facts.first")
    repo, _, fake = _repo(tmp_path, [first])
    first_state = repo.synchronize()
    pinned_revision = first_state["source_registry_revision"]

    _, second = _materialize_manifest(tmp_path, "cap.second", effect_path="facts.second")
    fake.entries.append(second)
    goal = normalize_scene_state_predicate(
        {"scene_path": "facts.first", "operator": "eq", "expected": True, "require_fresh": True}
    )
    with pytest.raises(LearnedCapabilitySemanticIndexError, match="REGISTRY_REVISION_DRIFT"):
        repo.capabilities_providing(
            goal,
            expected_registry_revision=pinned_revision,
            ensure_current=True,
        )


def test_sc2_provable_conflicts_are_derived_without_claiming_unknown_conflicts(tmp_path: Path) -> None:
    _, enable = _materialize_manifest(
        tmp_path,
        "feature.enable",
        effect_path="feature.enabled",
        effect_operator="eq",
        effect_expected=True,
    )
    _, disable = _materialize_manifest(
        tmp_path,
        "feature.disable",
        effect_path="feature.enabled",
        effect_operator="eq",
        effect_expected=False,
    )
    _, unrelated = _materialize_manifest(
        tmp_path,
        "document.save",
        effect_path="document.saved",
        effect_operator="eq",
        effect_expected=True,
    )
    repo, _, _ = _repo(tmp_path, [enable, disable, unrelated])
    state = repo.synchronize()
    assert len(state["conflicts"]) == 1
    conflict = state["conflicts"][0]
    assert conflict["relation"] == CONFLICTS_WITH_RELATION
    assert {conflict["left_entry_key"], conflict["right_entry_key"]} == {
        "feature.enable@r1",
        "feature.disable@r1",
    }
    assert conflict["scene_path"] == "feature.enabled"
    assert repo.conflicts_for("document.save@r1", ensure_current=False) == ()


def test_sc2_numeric_semantic_implication_and_conflict_rules_are_conservative() -> None:
    gt10 = normalize_scene_state_predicate(
        {"scene_path": "facts.score", "operator": "gt", "expected": 10, "require_fresh": True}
    )
    gt5 = normalize_scene_state_predicate(
        {"scene_path": "facts.score", "operator": "gt", "expected": 5, "require_fresh": True}
    )
    gt20 = normalize_scene_state_predicate(
        {"scene_path": "facts.score", "operator": "gt", "expected": 20, "require_fresh": True}
    )
    lte10 = normalize_scene_state_predicate(
        {"scene_path": "facts.score", "operator": "lte", "expected": 10, "require_fresh": True}
    )
    assert effect_satisfies_predicate(gt10, gt5) is True
    assert effect_satisfies_predicate(gt10, gt20) is False
    assert predicates_provably_conflict(gt10, lte10) is True


def test_sc2_semantic_index_does_not_create_second_graph_or_execution_authority() -> None:
    text = (ROOT / "automation_studio" / "learned_capability_semantic_index.py").read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "RuntimePlan(",
        "canonical_application_run_service",
        "canonical_product_run_service",
        "InputOwnership",
        "PlannerRunner",
        "GraphRuntime",
        "CapabilityExecutor",
        "load_blueprint_v2",
        "save_blueprint_v2",
        "strategy_memory",
        "external_agent",
    )
    assert all(token not in text for token in forbidden)
    assert "LearnedCapabilityDependencyGraphRepository" in text
    assert "semantic index only" in text
