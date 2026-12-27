from __future__ import annotations

import ast
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from automation_studio.blueprint_v2 import (
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import ProjectCapabilityExport
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.canonical_blueprint_interface import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
)
from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.learned_capability_dependency_graph import LearnedCapabilityDependencyGraphRepository
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest,
    compute_learned_capability_content_hash,
    manifest_path_for_blueprint,
    save_learned_capability_manifest,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
from automation_studio.learned_capability_semantic_contract import CanonicalSceneStatePredicate
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.project_capability_composition import canonical_port_contracts
from automation_studio.semantic_composition_planner import (
    BoundedSemanticCompositionPlanner,
    SemanticCompositionSearchBudget,
)
from automation_studio.semantic_composition_product_closure import (
    SemanticCompositionMaterializationAdmission,
    SemanticCompositionProductVerification,
    materialize_semantic_composition_proposal,
    run_semantic_composition_product_closure,
)


def _sha(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    return _sha(path.read_bytes())


def _token(text: str) -> str:
    return "sha256:" + sha256(text.encode("utf-8")).hexdigest()


def _predicate(path: str, expected) -> dict:
    return {
        "kind": "scene_state_predicate",
        "scene_path": path,
        "operator": "eq",
        "expected": deepcopy(expected),
        "require_fresh": True,
    }


def _capability_asset(
    root: Path,
    capability_id: str,
    *,
    effect_path: str,
    effect_expected=True,
    required_predicates: list[dict] | None = None,
    required_data_input: bool = False,
    promotion_metadata: dict | None = None,
    admission_state: str = "promoted",
) -> LearnedCapabilityRegistryEntry:
    safe = capability_id.replace(".", "_")
    blueprint_path = root / "assets" / f"{safe}.blueprint_v2.json"
    blueprint_path.parent.mkdir(parents=True, exist_ok=True)
    interface = BlueprintInterfaceDefinition(
        interface_id=f"interface.{safe}",
        definition_document_id=f"definition.{safe}",
        revision_or_hash=_token(f"{capability_id}:interface:v1"),
        ports=[
            BlueprintInterfacePort("start", "Start", "input", "exec", "exec", required=True),
            *(
                [BlueprintInterfacePort("payload", "Payload", "input", "data", "string", required=True)]
                if required_data_input
                else []
            ),
            BlueprintInterfacePort("completed", "Completed", "output", "exec", "exec"),
        ],
        bindings=[
            BlueprintInterfaceBinding("start", "body", "exec_in"),
            BlueprintInterfaceBinding("completed", "body", "success"),
        ],
    )
    export_revision = _token(f"{capability_id}:export:v1")
    export = ProjectCapabilityExport(
        capability_id=capability_id,
        interface_id=interface.interface_id,
        interface_revision_or_hash=interface.revision_or_hash,
        capability_revision_or_hash=export_revision,
        display_name=capability_id,
        description="SC4 reusable learned capability fixture",
        port_contracts=canonical_port_contracts(interface),
        metadata={
            "capability_tags": ["sc4", "learned_behavior"],
            "role_tags": ["logic"],
            "side_effect_policy": "OBSERVE",
        },
    )
    project = BlueprintV2Project(
        name=capability_id,
        entry_node="",
        nodes=[BlueprintV2Node(id="body", spec="core.log", params={"message": capability_id})],
        blueprint_interface=interface,
        project_capability_exports=[export],
        meta={
            "behavior_promotion": promotion_metadata or {
                "schema": "behavior_promotion_metadata_v0_1",
                "contract": "sc4_test_promoted_fixture",
            }
        },
    )
    save_blueprint_v2(project, blueprint_path)
    blueprint_sha = _file_sha(blueprint_path)
    preconditions = [
        {"kind": "environment_contract", "contract_id": "environment.sc4"},
        {"kind": "side_effect_policy", "one_of": ["OBSERVE"]},
    ]
    preconditions.extend(deepcopy(required_predicates or []))
    typed_inputs = [
        {
            "port_id": "start",
            "direction": "input",
            "edge_kind": "exec",
            "port_type": "exec",
            "required": True,
            "multiple": False,
        }
    ]
    if required_data_input:
        typed_inputs.append(
            {
                "port_id": "payload",
                "direction": "input",
                "edge_kind": "data",
                "port_type": "string",
                "required": True,
                "multiple": False,
            }
        )
    payload = {
        "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "capability_id": capability_id,
        "revision": "r1",
        "content_hash": "pending",
        "intent_family": "generic_action",
        "intent_signature": {
            "goal_id": f"goal.{safe}",
            "allowed_goal_intents": ["generic_action"],
            "environment_contract_id": "environment.sc4",
        },
        "typed_inputs": typed_inputs,
        "typed_outputs": [
            {
                "port_id": "completed",
                "direction": "output",
                "edge_kind": "exec",
                "port_type": "exec",
                "required": False,
                "multiple": False,
            }
        ],
        "preconditions": preconditions,
        "effect_signature": {
            "kind": "verified_scene_state_transition",
            "scene_path": effect_path,
            "operator": "eq",
            "expected": deepcopy(effect_expected),
        },
        "verification": {
            "scene_path": effect_path,
            "operator": "eq",
            "expected": deepcopy(effect_expected),
            "require_fresh": True,
            "settle_seconds": 0.0,
        },
        "applicability": {
            "learning_scope_id": "scope.sc4",
            "environment_contract_id": "environment.sc4",
            "composition_family": "verified_atomic_side_effect",
            "allowed_goal_intents": ["generic_action"],
            "allowed_side_effect_policies": ["OBSERVE"],
            "action_affordance": {"required_tags": ["generic"]},
        },
        "executable_blueprint_ref": {
            "blueprint_sha256": blueprint_sha,
            "project_uid": "",
            "definition_document_id": interface.definition_document_id,
            "capability_export_id": capability_id,
            "capability_export_revision": export_revision,
            "interface_id": interface.interface_id,
            "interface_revision": interface.revision_or_hash,
            "relative_locator": blueprint_path.relative_to(root).as_posix(),
        },
        "model_resource_refs": [],
        "observer_profile_refs": [],
        "dependency_refs": [],
        "provenance": {"source": "sc4-test"},
        "admission_state": admission_state,
        "display_name": capability_id,
        "description": "SC4 product closure fixture",
        "semantic_tags": ["sc4"],
        "role_tags": ["logic"],
        "side_effect_policy": "OBSERVE",
    }
    payload["content_hash"] = compute_learned_capability_content_hash(payload)
    manifest = LearnedCapabilityManifest.from_dict(payload)
    manifest_path = manifest_path_for_blueprint(blueprint_path)
    save_learned_capability_manifest(manifest, manifest_path)
    return LearnedCapabilityRegistryEntry(
        entry_key=f"{capability_id}@{manifest.revision}",
        capability_id=capability_id,
        revision=manifest.revision,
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
        input_signatures=tuple(
            f"{item.direction}:{item.edge_kind}:{item.port_type}" for item in manifest.typed_inputs
        ),
        output_signatures=tuple(
            f"{item.direction}:{item.edge_kind}:{item.port_type}" for item in manifest.typed_outputs
        ),
        applicability_terms=(),
        semantic_tokens=(),
        manifest_relative_path=manifest_path.relative_to(root).as_posix(),
        manifest_sha256=_file_sha(manifest_path),
        blueprint_relative_path=blueprint_path.relative_to(root).as_posix(),
        blueprint_sha256=blueprint_sha,
        provenance=deepcopy(manifest.provenance),
    )


class _StaticRegistry:
    def __init__(self, root: Path, entries: list[LearnedCapabilityRegistryEntry]) -> None:
        self.root = root
        self.entries = list(entries)

    @property
    def state(self) -> dict:
        payload = [entry.to_dict() for entry in sorted(self.entries, key=lambda item: item.entry_key)]
        return {
            "registry_revision": _sha(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ),
            "entries": payload,
        }

    def synchronize(self) -> dict:
        return deepcopy(self.state)

    def resolve_blueprint_path(self, entry: LearnedCapabilityRegistryEntry) -> Path:
        path = (self.root / entry.blueprint_relative_path).resolve(strict=False)
        if not path.is_file() or _file_sha(path) != entry.blueprint_sha256:
            raise ValueError("selected blueprint hash mismatch")
        manifest = (self.root / entry.manifest_relative_path).resolve(strict=False)
        if not manifest.is_file() or _file_sha(manifest) != entry.manifest_sha256:
            raise ValueError("selected manifest hash mismatch")
        return path


def _semantic_repo(root: Path, registry: _StaticRegistry):
    dependency = LearnedCapabilityDependencyGraphRepository(root, registry_repository=registry)
    semantic = LearnedCapabilitySemanticIndexRepository(
        root,
        registry_repository=registry,
        dependency_graph_repository=dependency,
    )
    semantic.synchronize()
    return semantic


def _scene(**facts) -> dict:
    scene = {
        "fresh": True,
        "frame_id": "frame.sc4.1",
        "coordinate_space": "window_content",
        "observed_at_ms": 1000,
        "perception": {
            "frame_manifest": {
                "frame_id": "frame.sc4.1",
                "materialization_id": "materialization.sc4",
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
        "learning_scope_id": "scope.sc4",
        "environment_contract_id": "environment.sc4",
        "composition_family": "verified_atomic_side_effect",
        "goal_intent": "generic_action",
        "side_effect_policy": "OBSERVE",
    }


def _proposal(root: Path, entries: list[LearnedCapabilityRegistryEntry], scene: dict, goal_path: str):
    registry = _StaticRegistry(root, entries)
    semantic = _semantic_repo(root, registry)
    planner = BoundedSemanticCompositionPlanner(
        initial_state=create_cognitive_state(goal_ref=f"goal.{goal_path}", now_ms=1000),
        deliberation_budget=DeliberationBudget(
            max_cycles=32,
            wall_clock_ms=10000,
            max_capability_queries=24,
            max_model_calls=0,
            max_external_consults=0,
        ),
        search_budget=SemanticCompositionSearchBudget(),
        semantic_index=semantic,
        scene_state=scene,
        planning_context=_context(),
        monotonic_ms=lambda: 100,
    )
    result = planner.plan(CanonicalSceneStatePredicate(goal_path, "eq", True))
    assert result.ok and result.proposal is not None
    return registry, result.proposal


def _admission(proposal):
    return SemanticCompositionMaterializationAdmission(
        proposal_id=proposal.proposal_id,
        source_registry_revision=proposal.source_registry_revision,
        source_semantic_index_revision=proposal.source_semantic_index_revision,
        approved=True,
    )


def test_sc4_two_step_semantic_plan_materializes_normal_blueprint_and_runs_canonically(tmp_path: Path) -> None:
    first = _capability_asset(tmp_path, "alpha.prepare", effect_path="alpha.ready")
    second = _capability_asset(
        tmp_path,
        "alpha.finish",
        effect_path="alpha.done",
        required_predicates=[_predicate("alpha.ready", True)],
    )
    registry, proposal = _proposal(
        tmp_path, [first, second], _scene(alpha__ready=False, alpha__done=False), "alpha.done"
    )
    assert [step.capability_id for step in proposal.steps] == ["alpha.prepare", "alpha.finish"]

    target = tmp_path / "alpha_composed.blueprint_v2.json"
    materialized = materialize_semantic_composition_proposal(
        proposal,
        _admission(proposal),
        registry,
        default_registry(),
        project_name="SC4 Alpha Product",
        target_blueprint_path=target,
    )
    assert materialized.ok, materialized.to_dict()
    saved = load_blueprint_v2(target)
    assert [item.capability_id for item in saved.project_capability_imports] == [
        "alpha.prepare",
        "alpha.finish",
    ]
    meta = saved.meta["semantic_composition_product_closure"]
    assert meta["proposal_id"] == proposal.proposal_id
    assert meta["explicit_materialization_admission"] is True
    assert meta["planner_runtime_plan_generation"] is False
    assert meta["automatic_product_submission"] is False

    service = CanonicalApplicationRunService()
    closed = run_semantic_composition_product_closure(materialized, application_service=service)
    assert closed.ok, closed.to_dict()
    assert closed.terminal_reason == "SEMANTIC_COMPOSITION_PRODUCT_CLOSED"
    assert closed.canonical_outcome is not None
    receipt = closed.canonical_outcome.receipt
    assert receipt.standard_compiler is True
    assert receipt.unique_runner is True
    assert receipt.second_runner is False
    assert receipt.identity_match is True
    assert service.active_run_ids() == ()


def test_sc4_three_step_unrelated_domain_uses_same_generic_bridge(tmp_path: Path) -> None:
    unlock = _capability_asset(tmp_path, "beta.unlock", effect_path="beta.unlocked")
    prepare = _capability_asset(tmp_path, "beta.prepare", effect_path="beta.prepared")
    commit = _capability_asset(
        tmp_path,
        "beta.commit",
        effect_path="beta.committed",
        required_predicates=[_predicate("beta.unlocked", True), _predicate("beta.prepared", True)],
    )
    registry, proposal = _proposal(
        tmp_path,
        [commit, prepare, unlock],
        _scene(beta__unlocked=False, beta__prepared=False, beta__committed=False),
        "beta.committed",
    )
    ordered = [step.capability_id for step in proposal.steps]
    assert set(ordered[:2]) == {"beta.unlock", "beta.prepare"}
    assert ordered[-1] == "beta.commit"
    target = tmp_path / "beta_composed.blueprint_v2.json"
    materialized = materialize_semantic_composition_proposal(
        proposal,
        _admission(proposal),
        registry,
        default_registry(),
        project_name="SC4 Beta Product",
        target_blueprint_path=target,
    )
    assert materialized.ok, materialized.to_dict()
    closed = run_semantic_composition_product_closure(materialized)
    assert closed.ok, closed.to_dict()
    assert closed.canonical_outcome is not None
    assert closed.canonical_outcome.receipt.unique_runner is True
    assert len(load_blueprint_v2(target).subblueprint_instances) == 3


def test_sc4_requires_explicit_admission_before_any_blueprint_materialization(tmp_path: Path) -> None:
    entry = _capability_asset(tmp_path, "gate.single", effect_path="gate.done")
    registry, proposal = _proposal(tmp_path, [entry], _scene(gate__done=False), "gate.done")
    try:
        SemanticCompositionMaterializationAdmission(
            proposal_id=proposal.proposal_id,
            source_registry_revision=proposal.source_registry_revision,
            source_semantic_index_revision=proposal.source_semantic_index_revision,
            approved=False,
        )
    except Exception as exc:
        assert "SC4_EXPLICIT_ADMISSION_REQUIRED" in str(exc)
    else:
        raise AssertionError("explicit admission must fail closed")
    assert not (tmp_path / "must_not_exist.blueprint_v2.json").exists()


def test_sc4_registry_revision_drift_rejects_before_materialization(tmp_path: Path) -> None:
    entry = _capability_asset(tmp_path, "drift.single", effect_path="drift.done")
    registry, proposal = _proposal(tmp_path, [entry], _scene(drift__done=False), "drift.done")
    registry.entries.append(_capability_asset(tmp_path, "drift.new", effect_path="other.done"))
    target = tmp_path / "drift.blueprint_v2.json"
    result = materialize_semantic_composition_proposal(
        proposal,
        _admission(proposal),
        registry,
        default_registry(),
        project_name="Drift",
        target_blueprint_path=target,
    )
    assert not result.ok
    assert result.error_code == "SC4_REGISTRY_REVISION_DRIFT_REPLAN_REQUIRED"
    assert not target.exists()


def test_sc4_exact_content_hash_drift_rejects_selected_step(tmp_path: Path) -> None:
    entry = _capability_asset(tmp_path, "hash.single", effect_path="hash.done")
    registry, proposal = _proposal(tmp_path, [entry], _scene(hash__done=False), "hash.done")
    pinned_revision = proposal.source_registry_revision
    broken = deepcopy(registry.entries[0])
    object.__setattr__(broken, "content_hash", "sha256:" + "f" * 64)
    # Preserve the proposal-pinned Registry revision to isolate exact selected identity rejection.
    class _PinnedBrokenRegistry(_StaticRegistry):
        def synchronize(self_nonlocal):
            return {"registry_revision": pinned_revision, "entries": [broken.to_dict()]}
    broken_registry = _PinnedBrokenRegistry(tmp_path, [broken])
    result = materialize_semantic_composition_proposal(
        proposal,
        _admission(proposal),
        broken_registry,
        default_registry(),
        project_name="Hash",
        target_blueprint_path=tmp_path / "hash.blueprint_v2.json",
    )
    assert not result.ok
    assert result.error_code == "SC4_EXACT_REGISTRY_IDENTITY_MISMATCH"


def test_sc4_richer_required_data_binding_fails_closed_instead_of_guessing(tmp_path: Path) -> None:
    entry = _capability_asset(
        tmp_path,
        "binding.required",
        effect_path="binding.done",
        required_data_input=True,
    )
    registry, proposal = _proposal(tmp_path, [entry], _scene(binding__done=False), "binding.done")
    result = materialize_semantic_composition_proposal(
        proposal,
        _admission(proposal),
        registry,
        default_registry(),
        project_name="Binding",
        target_blueprint_path=tmp_path / "binding.blueprint_v2.json",
    )
    assert not result.ok
    assert result.error_code == "SC4_REQUIRED_NON_EXEC_BINDING_UNSUPPORTED_V0_1"


def test_sc4_product_submission_is_separate_from_materialization(tmp_path: Path) -> None:
    entry = _capability_asset(tmp_path, "separate.single", effect_path="separate.done")
    registry, proposal = _proposal(tmp_path, [entry], _scene(separate__done=False), "separate.done")
    service = CanonicalApplicationRunService()
    target = tmp_path / "separate.blueprint_v2.json"
    materialized = materialize_semantic_composition_proposal(
        proposal,
        _admission(proposal),
        registry,
        default_registry(),
        project_name="Separate",
        target_blueprint_path=target,
    )
    assert materialized.ok
    assert service.active_run_ids() == ()
    assert materialized.to_dict()["automatic_product_submission"] is False
    closed = run_semantic_composition_product_closure(materialized, application_service=service)
    assert closed.ok


def test_sc4_host_owned_postcondition_can_reject_after_successful_canonical_execution(tmp_path: Path) -> None:
    entry = _capability_asset(tmp_path, "verify.single", effect_path="verify.done")
    registry, proposal = _proposal(tmp_path, [entry], _scene(verify__done=False), "verify.done")
    materialized = materialize_semantic_composition_proposal(
        proposal,
        _admission(proposal),
        registry,
        default_registry(),
        project_name="Verify",
        target_blueprint_path=tmp_path / "verify.blueprint_v2.json",
    )
    assert materialized.ok

    def reject(outcome):
        assert outcome.receipt.ok is True
        return SemanticCompositionProductVerification(
            ok=False,
            code="HOST_POSTCONDITION_NOT_REACHED",
            detail="independent verifier disagreed",
        )

    closed = run_semantic_composition_product_closure(
        materialized, postcondition_verifier=reject
    )
    assert not closed.ok
    assert closed.terminal_reason == "POSTCONDITION_FAILED"
    assert closed.canonical_outcome is not None and closed.canonical_outcome.receipt.ok is True


def test_sc4_module_has_no_direct_runtimeplan_runner_input_capture_or_scenario_names() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "semantic_composition_product_closure.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
    forbidden_imports = (
        "automation_studio.runtime_plan.runner",
        "automation_studio.runtime_plan.contract",
        "automation_studio.generic_input_product",
        "automation_studio.supervised_desktop_io",
        "automation_studio.capture_backend_product",
    )
    assert not any(name.startswith(prefix) for name in imports for prefix in forbidden_imports)
    assert "RuntimePlan(" not in source
    assert "run_minimal_runtime_plan" not in source
    assert "warehouse" not in source.casefold()
    assert "document" not in source.casefold()
    assert "inventory" not in source.casefold()
    assert "PlannerRunner" not in source
    assert "GraphRuntime" not in source
