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
from automation_studio.behavior_reuse import resolve_learned_behavior_reuse
from automation_studio.blueprint_draft_authoring import BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.environment_goal_contract import (
    ENVIRONMENT_GOAL_REQUEST_SCHEMA,
    TARGET_DESCRIPTOR_SCHEMA,
    canonicalize_environment_goal_request,
    semantic_goal_id,
)
from automation_studio.learned_behavior_library import (
    LEGACY_LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
    LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
    LEGACY_LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
    LearnedBehaviorLibraryRepository,
)
from automation_studio.learned_capability_registry import (
    LEARNED_CAPABILITY_REGISTRY_CONTRACT,
    LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryRepository,
    validate_learned_capability_registry_state,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.phase12d_self_authoring_surface import EXPECTED_TEXT, TITLE
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA, compose_self_authored_behavior


ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "examples" / "phase12d_self_authoring_product_gate" / "environment_seed.blueprint_v2.json"


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _state_hash(payload: dict) -> str:
    canonical = {key: deepcopy(value) for key, value in payload.items() if key != "state_hash"}
    return "sha256:" + sha256(_canonical(canonical).encode("utf-8")).hexdigest()


def _catalog_revision() -> str:
    return build_capability_catalog_snapshot(default_registry()).catalog_revision


def _project(message: str) -> BlueprintV2Project:
    return with_effect_boundary(BlueprintV2Project(
        name="LC2 Learned Candidate",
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
                "proposal_id": "proposal.lc2",
                "recipe_id": "recipe.lc2",
                "goal_id": "goal.semantic.lc2",
                "catalog_revision": _catalog_revision(),
                "seed_source_sha256": "sha256:seed-lc2",
            },
            "self_authoring_environment_contract": {
                "schema": SELF_AUTHORING_ENVIRONMENT_SCHEMA,
                "contract_id": "environment.lc2",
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
    ))


def _receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()


def _register_project(repo: LearnedBehaviorLibraryRepository, source_root: Path, *, name: str, message: str):
    source_root.mkdir(parents=True, exist_ok=True)
    source = source_root / f"{name}.blueprint_v2.json"
    save_blueprint_v2(_project(message), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        assert store.observe_terminal_receipt(source, _receipt(source, f"run-{name}-{index}"), application_run_owner=owned_run(source, f"run-{name}-{index}")[0]).committed is True
    revision_id = store.evidence()[0].behavior_revision_id
    evaluator = BehaviorReliabilityEvaluator(store)
    destination = repo.destination_for_revision(revision_id)
    result = BehaviorPromotionService(evaluator, default_registry()).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=revision_id,
            destination_path=destination,
            explicit_promotion_requested=True,
            request_id=f"lc2:{name}",
        ),
        current_catalog_revision=_catalog_revision(),
    )
    registration = repo.register_promotion(result)
    assert registration.ok is True
    return result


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


def _register_real_reuse_candidate(repo: LearnedBehaviorLibraryRepository, tmp_path: Path):
    source = tmp_path / "self_authored.blueprint_v2.json"
    compose_self_authored_behavior(_goal(), default_registry(), seed_blueprint_path=SEED, target_path=source)
    save_blueprint_v2(with_effect_boundary(load_blueprint_v2(source)), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        assert store.observe_terminal_receipt(source, _receipt(source, f"reuse-{index}"),
            application_run_owner=owned_run(source, f"reuse-{index}")[0]).committed is True
    evidence = store.evidence()[0]
    result = BehaviorPromotionService(BehaviorReliabilityEvaluator(store), default_registry()).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=evidence.behavior_revision_id,
            destination_path=repo.destination_for_revision(evidence.behavior_revision_id),
            explicit_promotion_requested=True,
            request_id="lc2:reuse",
        ),
        current_catalog_revision=_catalog_revision(),
    )
    assert repo.register_promotion(result).ok is True
    return result


def test_registry_sync_is_manifest_index_only_and_query_does_not_reparse_manifest_or_blueprint(tmp_path: Path, monkeypatch) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    result = _register_project(library, tmp_path / "source", name="one", message="registry indexed demo action")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    state = registry.synchronize()
    assert state["schema"] == LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA
    assert state["contract"] == LEARNED_CAPABILITY_REGISTRY_CONTRACT
    assert len(state["entries"]) == 1
    assert state["entries"][0]["capability_id"] == result.capability_id

    import automation_studio.learned_capability_registry as registry_module

    def forbidden_manifest_loader(_path):
        raise AssertionError("indexed query must not reparse Manifest JSON")

    monkeypatch.setattr(registry_module, "decode_learned_capability_manifest", forbidden_manifest_loader)
    query = LearnedCapabilityRegistryQuery.create(
        "query.one",
        required_semantic_tags=["learned_behavior"],
        allowed_side_effect_policies=["SEND_INPUT"],
        required_input_signatures=["input:exec:exec"],
        required_output_signatures=["output:exec:exec"],
        required_applicability={"environment_contract_id": "environment.lc2"},
        allowed_admission_states=["promoted"],
        semantic_terms=["demo_action"],
    )
    found = registry.query(query, ensure_current=False)
    assert len(found.matches) == 1
    assert found.matches[0].entry.capability_id == result.capability_id
    assert found.to_dict()["blueprint_body_parsed"] is False
    assert found.to_dict()["directory_crawl"] is False


def test_registry_query_reuses_compiled_process_cache_across_repository_instances(tmp_path: Path, monkeypatch) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_project(library, tmp_path / "source", name="one", message="one")
    first_repo = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    first_repo.synchronize()
    # Warm the compiled immutable projection.
    assert first_repo.query(LearnedCapabilityRegistryQuery.create("warm"), ensure_current=False).matches

    import automation_studio.learned_capability_registry as registry_module

    def forbidden_validator(_payload):
        raise AssertionError("unchanged registry must reuse compiled process cache")

    monkeypatch.setattr(registry_module, "validate_learned_capability_registry_state", forbidden_validator)
    second_repo = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    result = second_repo.query(LearnedCapabilityRegistryQuery.create("cached"), ensure_current=False)
    assert len(result.matches) == 1


def test_registry_uses_inverted_hard_filters_and_semantic_tokens_without_vector_authority(tmp_path: Path) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    first = _register_project(library, tmp_path / "source1", name="first", message="first content")
    second = _register_project(library, tmp_path / "source2", name="second", message="second content")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    snapshot = registry.snapshot()
    assert snapshot["entry_count"] == 2
    assert snapshot["semantic_vector_retrieval"] is False
    assert snapshot["dependency_graph"] is False
    assert snapshot["cas_object_store"] is False
    assert snapshot["package_admission"] is False
    found = registry.query(
        LearnedCapabilityRegistryQuery.create(
            "query.hard",
            capability_ids=[first.capability_id],
            required_applicability={"learning_scope_id": first.learning_scope_id},
            required_intent_signature={"goal_id": "goal.semantic.lc2"},
            required_provenance={"source_catalog_revision": _catalog_revision()},
            semantic_terms=["demo_action"],
        ),
        ensure_current=False,
    )
    assert len(found.matches) == 2  # same logical capability, two revisions
    assert {item.entry.revision for item in found.matches} == {first.learned_capability_revision, second.learned_capability_revision}
    assert all("applicability" in item.reasons for item in found.matches)
    assert all("intent_signature" in item.reasons for item in found.matches)
    assert all("provenance" in item.reasons for item in found.matches)
    assert registry.query(LearnedCapabilityRegistryQuery.create("query.none", semantic_terms=["definitely_missing_token"]), ensure_current=False).matches == ()


def test_registry_rebuilds_only_when_library_revision_changes_and_ignores_unregistered_files(tmp_path: Path, monkeypatch) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_project(library, tmp_path / "source1", name="one", message="one")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    first = registry.synchronize()

    unrelated = library.assets_dir / "unregistered.blueprint_v2.json"
    unrelated.parent.mkdir(parents=True, exist_ok=True)
    save_blueprint_v2(_project("not registered"), unrelated)
    second = registry.synchronize()
    assert second["registry_revision"] == first["registry_revision"]
    assert len(second["entries"]) == 1

    _register_project(library, tmp_path / "source2", name="two", message="two")
    third = registry.synchronize()
    assert third["source_library_revision"] > first["source_library_revision"]
    assert len(third["entries"]) == 2


def test_corrupted_derived_registry_is_rebuilt_from_library_and_manifests(tmp_path: Path) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_project(library, tmp_path / "source", name="one", message="one")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    good = registry.synchronize()
    registry.path.write_text('{"broken": true}', encoding="utf-8")
    rebuilt = registry.synchronize()
    assert rebuilt["registry_revision"] == good["registry_revision"]
    assert validate_learned_capability_registry_state(rebuilt)["state_hash"] == rebuilt["state_hash"]


def test_legacy_library_asset_is_not_semantically_invented_and_remains_explicit_fallback(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    asset = root / "assets" / "legacy.blueprint_v2.json"
    asset.parent.mkdir(parents=True)
    save_blueprint_v2(_project("legacy"), asset)
    asset_sha = "sha256:" + sha256(asset.read_bytes()).hexdigest()
    state = {
        "schema": LEGACY_LEARNED_BEHAVIOR_LIBRARY_STATE_SCHEMA,
        "contract": LEGACY_LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
        "revision": 1,
        "entries": [
            {
                "schema": LEGACY_LEARNED_BEHAVIOR_LIBRARY_ENTRY_SCHEMA,
                "behavior_revision_id": "legacy-revision",
                "learning_scope_id": "legacy-scope",
                "capability_id": "legacy-capability",
                "capability_revision_or_hash": "legacy-cap-rev",
                "relative_path": "assets/legacy.blueprint_v2.json",
                "promoted_asset_sha256": asset_sha,
                "source_blueprint_sha256": asset_sha,
                "promotion_policy_id": "legacy-policy",
                "evidence_ids": ["e1"],
                "registered_at_ms": 1,
                "enabled": True,
            }
        ],
    }
    state["state_hash"] = _state_hash(state)
    (root / "learned_behavior_library_v1.json").write_text(json.dumps(state), encoding="utf-8")
    library = LearnedBehaviorLibraryRepository(root)
    registry = LearnedCapabilityRegistryRepository(root, library_repository=library)
    indexed = registry.synchronize()
    assert indexed["entries"] == []
    assert indexed["legacy_unindexed_paths"] == ["assets/legacy.blueprint_v2.json"]
    result = registry.query(LearnedCapabilityRegistryQuery.create("legacy.query"), ensure_current=False)
    assert result.matches == ()
    assert result.legacy_unindexed_paths == ("assets/legacy.blueprint_v2.json",)


def test_product_reuse_uses_registry_filter_and_only_parses_the_single_selected_blueprint(tmp_path: Path, monkeypatch) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    result = _register_real_reuse_candidate(library, tmp_path / "source")
    paths = library.discoverable_asset_paths()
    assert paths == (Path(result.promoted_asset_path).resolve(),)

    import automation_studio.behavior_reuse as reuse_module
    original_loader = reuse_module.load_blueprint_v2
    calls: list[Path] = []

    def counting_loader(path):
        calls.append(Path(path).resolve())
        return original_loader(path)

    monkeypatch.setattr(reuse_module, "load_blueprint_v2", counting_loader)
    decision = resolve_learned_behavior_reuse(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=paths,
    )
    assert decision.reusable is True
    assert decision.reason == "single_compatible_promoted_behavior"
    assert calls == [Path(result.promoted_asset_path).resolve()]


def test_multiple_registry_revisions_fail_ambiguous_before_blueprint_body_parse(tmp_path: Path, monkeypatch) -> None:
    # LC2 indexes revisions but deliberately does not invent a ranking policy.  If
    # exact metadata leaves multiple candidates, reuse remains fail-closed and no
    # candidate Blueprint body is parsed merely to break the tie.
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    first = _register_real_reuse_candidate(library, tmp_path / "source1")
    # Create a second exact-compatible revision by changing only the authored body
    # after producing a second normal self-authored Blueprint/evidence chain.
    source2 = tmp_path / "source2" / "self_authored.blueprint_v2.json"
    source2.parent.mkdir(parents=True)
    compose_self_authored_behavior(_goal(), default_registry(), seed_blueprint_path=SEED, target_path=source2)
    project = load_blueprint_v2(source2)
    # Change an ordinary body literal while preserving the same Goal/environment.
    for node in project.nodes:
        if node.spec == "core.log":
            node.params["message"] = str(node.params.get("message", "")) + " revision-two"
            break
    save_blueprint_v2(with_effect_boundary(project), source2)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        owner, outcome = owned_run(source2, f"reuse2-{index}")
        assert store.observe_terminal_receipt(source2, outcome.receipt, application_run_owner=owner).committed is True
    evidence = store.evidence()[0]
    second = BehaviorPromotionService(BehaviorReliabilityEvaluator(store), default_registry()).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=evidence.behavior_revision_id,
            destination_path=library.destination_for_revision(evidence.behavior_revision_id),
            explicit_promotion_requested=True,
            request_id="lc2:reuse2",
        ),
        current_catalog_revision=_catalog_revision(),
    )
    assert first.capability_id == second.capability_id
    assert first.learned_capability_revision != second.learned_capability_revision
    assert library.register_promotion(second).ok is True

    import automation_studio.behavior_reuse as reuse_module

    def forbidden_loader(_path):
        raise AssertionError("ambiguous manifest-indexed candidates must not parse Blueprint bodies")

    monkeypatch.setattr(reuse_module, "load_blueprint_v2", forbidden_loader)
    decision = resolve_learned_behavior_reuse(
        _goal(),
        default_registry(),
        seed_blueprint_path=SEED,
        learned_behavior_paths=library.discoverable_asset_paths(),
    )
    assert decision.reusable is False
    assert decision.reason == "multiple_compatible_promoted_behaviors_fail_closed"
    assert len([item for item in decision.rejections if item.code == "BEHAVIOR_REUSE_COMPATIBLE_CANDIDATE_AMBIGUOUS"]) == 2


def test_lc2_registry_has_no_execution_memory_mcp_or_model_authority_imports() -> None:
    path = ROOT / "automation_studio" / "learned_capability_registry.py"
    source = path.read_text(encoding="utf-8").casefold()
    imports = "\n".join(line for line in source.splitlines() if line.lstrip().startswith(("from ", "import ")))
    forbidden = (
        "runtime_plan",
        "runner",
        "canonical_product_run_service",
        "canonical_application_run_service",
        "input_ownership",
        "strategy_memory",
        "external_agent",
        "external_integration",
        "model_resource_registry",
    )
    for token in forbidden:
        assert token not in imports
