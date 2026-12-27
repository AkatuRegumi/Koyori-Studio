from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.learned_capability_dependency_graph import LearnedCapabilityDependencyGraphRepository
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest,
    compute_learned_capability_content_hash,
    save_learned_capability_manifest,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
from automation_studio.learned_capability_semantic_contract import CanonicalSceneStatePredicate
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.semantic_composition_planner import (
    BoundedSemanticCompositionPlanner,
    SemanticCompositionPlanningError,
    SemanticCompositionSearchBudget,
)


def _sha(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    return _sha(path.read_bytes())


def _predicate(path: str, operator: str, expected) -> dict:
    return {
        "kind": "scene_state_predicate",
        "scene_path": path,
        "operator": operator,
        "expected": deepcopy(expected),
        "require_fresh": True,
    }


def _materialize_manifest(
    root: Path,
    capability_id: str,
    *,
    effect_path: str,
    effect_operator: str = "eq",
    effect_expected=True,
    required_predicates: list[dict] | None = None,
    revision: str = "r1",
) -> LearnedCapabilityRegistryEntry:
    blueprint_path = root / "assets" / f"{capability_id}-{revision}.blueprint_v2.json"
    blueprint_path.parent.mkdir(parents=True, exist_ok=True)
    blueprint_path.write_text(json.dumps({"capability_id": capability_id, "revision": revision}), encoding="utf-8")
    blueprint_sha = _file_sha(blueprint_path)
    preconditions = [
        {"kind": "environment_contract", "contract_id": "environment.sc3"},
        {"kind": "side_effect_policy", "one_of": ["SEND_INPUT"]},
    ]
    preconditions.extend(deepcopy(required_predicates or []))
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
            "environment_contract_id": "environment.sc3",
        },
        "typed_inputs": [],
        "typed_outputs": [],
        "preconditions": preconditions,
        "effect_signature": {
            "kind": "verified_scene_state_transition",
            "scene_path": effect_path,
            "operator": effect_operator,
            "expected": deepcopy(effect_expected),
        },
        "verification": {
            "scene_path": effect_path,
            "operator": effect_operator,
            "expected": deepcopy(effect_expected),
            "require_fresh": True,
            "settle_seconds": 0.0,
        },
        "applicability": {
            "learning_scope_id": "scope.sc3",
            "environment_contract_id": "environment.sc3",
            "composition_family": "verified_atomic_side_effect",
            "allowed_goal_intents": ["generic_action"],
            "allowed_side_effect_policies": ["SEND_INPUT"],
            "action_affordance": {"required_tags": ["generic"]},
        },
        "executable_blueprint_ref": {
            "blueprint_sha256": blueprint_sha,
            "project_uid": "",
            "definition_document_id": "definition.sc3",
            "capability_export_id": capability_id,
            "capability_export_revision": revision,
            "interface_id": "interface.sc3",
            "interface_revision": "interface.rev1",
            "relative_locator": blueprint_path.relative_to(root).as_posix(),
        },
        "model_resource_refs": [],
        "observer_profile_refs": [],
        "dependency_refs": [],
        "provenance": {"source": "sc3-test"},
        "admission_state": "promoted",
        "display_name": capability_id,
        "description": "SC3 semantic composition fixture",
        "semantic_tags": ["sc3"],
        "role_tags": [],
        "side_effect_policy": "SEND_INPUT",
    }
    payload["content_hash"] = compute_learned_capability_content_hash(payload)
    manifest = LearnedCapabilityManifest.from_dict(payload)
    manifest_path = root / "manifests" / f"{capability_id}-{revision}.manifest.json"
    save_learned_capability_manifest(manifest, manifest_path)
    return LearnedCapabilityRegistryEntry(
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


class _FakeRegistry:
    def __init__(self, entries: list[LearnedCapabilityRegistryEntry]) -> None:
        self.entries = list(entries)

    @property
    def state(self) -> dict:
        payload = [entry.to_dict() for entry in sorted(self.entries, key=lambda item: item.entry_key)]
        return {
            "registry_revision": _sha(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()),
            "entries": payload,
        }

    def synchronize(self) -> dict:
        return deepcopy(self.state)


def _semantic_repo(root: Path, entries: list[LearnedCapabilityRegistryEntry]):
    registry = _FakeRegistry(entries)
    dependency = LearnedCapabilityDependencyGraphRepository(root, registry_repository=registry)
    semantic = LearnedCapabilitySemanticIndexRepository(
        root,
        registry_repository=registry,
        dependency_graph_repository=dependency,
    )
    semantic.synchronize()
    return semantic, registry


def _scene(**facts) -> dict:
    scene = {
        "fresh": True,
        "frame_id": "frame.sc3.1",
        "coordinate_space": "window_content",
        "observed_at_ms": 1000,
        "perception": {
            "frame_manifest": {
                "frame_id": "frame.sc3.1",
                "materialization_id": "materialization.sc3",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_content",
                "captured_at_monotonic": 1.0,
            }
        },
    }
    for path, value in facts.items():
        current = scene
        parts = path.split("__")
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = value
    return scene


def _context() -> dict:
    return {
        "learning_scope_id": "scope.sc3",
        "environment_contract_id": "environment.sc3",
        "composition_family": "verified_atomic_side_effect",
        "goal_intent": "generic_action",
        "side_effect_policy": "SEND_INPUT",
    }


def _planner(repo, scene: dict, *, goal_ref: str = "goal.sc3", search_budget=None, deliberation_budget=None, cancel=None):
    return BoundedSemanticCompositionPlanner(
        initial_state=create_cognitive_state(goal_ref=goal_ref, now_ms=1000),
        deliberation_budget=deliberation_budget
        or DeliberationBudget(
            max_cycles=32,
            wall_clock_ms=10000,
            max_capability_queries=24,
            max_model_calls=0,
            max_external_consults=0,
        ),
        search_budget=search_budget or SemanticCompositionSearchBudget(),
        semantic_index=repo,
        scene_state=scene,
        planning_context=_context(),
        monotonic_ms=lambda: 100,
        cancel_requested=cancel,
    )


def test_sc3_single_missing_precondition_chain_is_deterministic_candidate_only(tmp_path: Path) -> None:
    open_warehouse = _materialize_manifest(tmp_path, "warehouse.open", effect_path="warehouse.open")
    withdraw = _materialize_manifest(
        tmp_path,
        "warehouse.withdraw",
        effect_path="inventory.item_present",
        required_predicates=[_predicate("warehouse.open", "eq", True)],
    )
    repo, _ = _semantic_repo(tmp_path, [withdraw, open_warehouse])
    goal = CanonicalSceneStatePredicate("inventory.item_present", "eq", True)

    first = _planner(repo, _scene(warehouse__open=False, inventory__item_present=False)).plan(goal)
    second = _planner(repo, _scene(warehouse__open=False, inventory__item_present=False)).plan(goal)

    assert first.ok and second.ok
    assert first.terminal_reason == "COMPOSITION_PROPOSAL_FORMED"
    assert first.proposal is not None and second.proposal is not None
    assert [step.capability_id for step in first.proposal.steps] == ["warehouse.open", "warehouse.withdraw"]
    assert first.proposal.proposal_id == second.proposal.proposal_id
    payload = first.proposal.to_dict()
    assert payload["candidate_only"] is True
    assert payload["runtime_plan_created"] is False
    assert payload["blueprint_materialized"] is False
    assert payload["product_run_submitted"] is False
    assert payload["execution_authority"] is False
    assert first.final_state.plan_candidates[-1].candidate_kind == "PLAN"


def test_sc3_multi_precondition_chain_composes_unrelated_document_domain(tmp_path: Path) -> None:
    unlock = _materialize_manifest(tmp_path, "document.unlock", effect_path="document.locked", effect_expected=False)
    writable = _materialize_manifest(tmp_path, "document.make_writable", effect_path="document.writable", effect_expected=True)
    save = _materialize_manifest(
        tmp_path,
        "document.save",
        effect_path="document.saved",
        required_predicates=[
            _predicate("document.locked", "eq", False),
            _predicate("document.writable", "eq", True),
        ],
    )
    repo, _ = _semantic_repo(tmp_path, [save, writable, unlock])
    result = _planner(repo, _scene(document__locked=True, document__writable=False, document__saved=False)).plan(
        CanonicalSceneStatePredicate("document.saved", "eq", True)
    )
    assert result.ok
    assert result.proposal is not None
    assert [step.capability_id for step in result.proposal.steps] == [
        "document.unlock",
        "document.make_writable",
        "document.save",
    ]


def test_sc3_current_scene_fact_skips_unneeded_provider(tmp_path: Path) -> None:
    open_warehouse = _materialize_manifest(tmp_path, "warehouse.open", effect_path="warehouse.open")
    withdraw = _materialize_manifest(
        tmp_path,
        "warehouse.withdraw",
        effect_path="inventory.item_present",
        required_predicates=[_predicate("warehouse.open", "eq", True)],
    )
    repo, _ = _semantic_repo(tmp_path, [withdraw, open_warehouse])
    result = _planner(repo, _scene(warehouse__open=True, inventory__item_present=False)).plan(
        CanonicalSceneStatePredicate("inventory.item_present", "eq", True)
    )
    assert result.ok and result.proposal is not None
    assert [step.capability_id for step in result.proposal.steps] == ["warehouse.withdraw"]


def test_g1_approved_provider_takes_precedence_over_unbound_controller(tmp_path):
    provider = _materialize_manifest(tmp_path, "route.arrive", effect_path="player.position.x",
                                     effect_operator="gte", effect_expected=900)
    repo, _ = _semantic_repo(tmp_path, [provider])
    scene = _scene(player__position__x=45, navigation__target_position__x=950)
    goal = CanonicalSceneStatePredicate("player.position.x", "gte", 850)
    result = _planner(repo, scene).plan(goal)
    assert result.ok and result.proposal.steps[0].capability_id == "route.arrive"
    assert result.runtime_candidate is None


def test_sc3_no_solution_returns_bounded_failure_without_execution_authority(tmp_path: Path) -> None:
    unrelated = _materialize_manifest(tmp_path, "unrelated", effect_path="other.fact")
    repo, _ = _semantic_repo(tmp_path, [unrelated])
    result = _planner(repo, _scene(target__done=False)).plan(
        CanonicalSceneStatePredicate("target.done", "eq", True)
    )
    assert not result.ok
    assert result.terminal_reason == "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS"
    assert result.proposal is None
    payload = result.to_dict()
    assert payload["runtime_plan_created"] is False
    assert payload["input_authority"] is False


def test_sc3_semantic_cycle_is_rejected(tmp_path: Path) -> None:
    cap_a = _materialize_manifest(
        tmp_path,
        "cycle.a",
        effect_path="cycle.a_ready",
        required_predicates=[_predicate("cycle.b_ready", "eq", True)],
    )
    cap_b = _materialize_manifest(
        tmp_path,
        "cycle.b",
        effect_path="cycle.b_ready",
        required_predicates=[_predicate("cycle.a_ready", "eq", True)],
    )
    repo, _ = _semantic_repo(tmp_path, [cap_a, cap_b])
    result = _planner(repo, _scene(cycle__a_ready=False, cycle__b_ready=False)).plan(
        CanonicalSceneStatePredicate("cycle.a_ready", "eq", True)
    )
    assert not result.ok
    assert result.terminal_reason == "SEMANTIC_CYCLE_REJECTED"
    assert any("CYCLE" in item for item in result.diagnostics)


def test_sc3_conflicting_simultaneous_preconditions_are_rejected(tmp_path: Path) -> None:
    mode_a = _materialize_manifest(tmp_path, "mode.a", effect_path="mode.value", effect_expected="a")
    mode_b = _materialize_manifest(tmp_path, "mode.b", effect_path="mode.value", effect_expected="b")
    target = _materialize_manifest(
        tmp_path,
        "mode.target",
        effect_path="target.done",
        required_predicates=[
            _predicate("mode.value", "eq", "a"),
            _predicate("mode.value", "eq", "b"),
        ],
    )
    repo, _ = _semantic_repo(tmp_path, [mode_a, mode_b, target])
    result = _planner(repo, _scene(mode__value="none", target__done=False)).plan(
        CanonicalSceneStatePredicate("target.done", "eq", True)
    )
    assert not result.ok
    assert result.terminal_reason == "SEMANTIC_CONFLICT_REJECTED"
    assert any("PRECONDITION_CONFLICT" in item for item in result.diagnostics)


def test_sc3_depth_and_expansion_budgets_terminate(tmp_path: Path) -> None:
    entries = []
    for idx in range(5):
        req = [] if idx == 0 else [_predicate(f"chain.f{idx-1}", "eq", True)]
        entries.append(
            _materialize_manifest(
                tmp_path,
                f"chain.c{idx}",
                effect_path=f"chain.f{idx}",
                required_predicates=req,
            )
        )
    repo, _ = _semantic_repo(tmp_path, entries)
    result = _planner(
        repo,
        _scene(chain__f0=False, chain__f1=False, chain__f2=False, chain__f3=False, chain__f4=False),
        search_budget=SemanticCompositionSearchBudget(max_depth=2, max_branching=4, max_expansions=20, max_steps=10),
    ).plan(CanonicalSceneStatePredicate("chain.f4", "eq", True))
    assert not result.ok
    assert "SEARCH_DEPTH_EXHAUSTED" in result.diagnostics

    expansion_result = _planner(
        repo,
        _scene(chain__f0=False, chain__f1=False, chain__f2=False, chain__f3=False, chain__f4=False),
        search_budget=SemanticCompositionSearchBudget(max_depth=10, max_branching=4, max_expansions=1, max_steps=10),
    ).plan(CanonicalSceneStatePredicate("chain.f4", "eq", True))
    assert not expansion_result.ok
    assert expansion_result.terminal_reason == "SC3_SEARCH_EXPANSION_BUDGET_EXHAUSTED"


def test_sc3_stale_scene_fails_closed_before_search(tmp_path: Path) -> None:
    cap = _materialize_manifest(tmp_path, "target", effect_path="target.done")
    repo, _ = _semantic_repo(tmp_path, [cap])
    scene = _scene(target__done=False)
    scene["fresh"] = False
    with pytest.raises(SemanticCompositionPlanningError, match="SC3_STALE_SCENE_STATE_REPLAN_REQUIRED"):
        _planner(repo, scene)


def test_sc3_registry_revision_drift_rejected_before_proposal(tmp_path: Path) -> None:
    cap = _materialize_manifest(tmp_path, "target", effect_path="target.done")
    repo, registry = _semantic_repo(tmp_path, [cap])

    class _DriftingIndex:
        def __init__(self):
            self.snapshot_calls = 0

        def snapshot(self, *, ensure_current=True):
            self.snapshot_calls += 1
            payload = repo.snapshot(ensure_current=ensure_current)
            if self.snapshot_calls >= 2:
                payload = dict(payload)
                payload["source_registry_revision"] = "sha256:" + "f" * 64
            return payload

        def capabilities_providing(self, predicate, *, expected_registry_revision="", ensure_current=True):
            return repo.capabilities_providing(
                predicate,
                expected_registry_revision=expected_registry_revision,
                ensure_current=ensure_current,
            )

    result = _planner(_DriftingIndex(), _scene(target__done=False)).plan(
        CanonicalSceneStatePredicate("target.done", "eq", True)
    )
    assert not result.ok
    assert result.terminal_reason == "SC3_REGISTRY_REVISION_DRIFT_REPLAN_REQUIRED"
    assert result.proposal is None


def test_sc3_context_mismatch_and_cancel_are_bounded_fail_closed(tmp_path: Path) -> None:
    cap = _materialize_manifest(tmp_path, "target", effect_path="target.done")
    repo, _ = _semantic_repo(tmp_path, [cap])
    state = create_cognitive_state(goal_ref="goal.context", now_ms=1000)
    planner = BoundedSemanticCompositionPlanner(
        initial_state=state,
        deliberation_budget=DeliberationBudget(
            max_cycles=8,
            wall_clock_ms=10000,
            max_capability_queries=4,
            max_model_calls=0,
            max_external_consults=0,
        ),
        search_budget=SemanticCompositionSearchBudget(),
        semantic_index=repo,
        scene_state=_scene(target__done=False),
        planning_context={**_context(), "environment_contract_id": "wrong.environment"},
        monotonic_ms=lambda: 100,
    )
    result = planner.plan(CanonicalSceneStatePredicate("target.done", "eq", True))
    assert not result.ok
    assert any(item.startswith("CONTEXT_MISMATCH") for item in result.diagnostics)

    cancelled = _planner(repo, _scene(target__done=False), cancel=lambda: True).plan(
        CanonicalSceneStatePredicate("target.done", "eq", True)
    )
    assert not cancelled.ok
    assert cancelled.terminal_reason == "SC3_CANCELLED"
    assert cancelled.scheduler_status == "CANCELLED"


def test_sc3_source_has_no_execution_or_materialization_authority_imports() -> None:
    source = (Path(__file__).resolve().parents[1] / "automation_studio" / "semantic_composition_planner.py").read_text(encoding="utf-8")
    forbidden = (
        "from automation_studio.runtime_plan",
        "import automation_studio.runtime_plan",
        "runtime_plan.runner",
        "CanonicalApplicationRunService",
        "CanonicalProductRunService",
        "InputOwnership",
        "input_backend",
        "CaptureBackend",
        "materialize_blueprint",
        "submit_product_run",
    )
    assert not [token for token in forbidden if token in source]
