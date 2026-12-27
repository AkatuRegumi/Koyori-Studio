from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import (
    COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_CONTRACT,
    SA1_COMPOSITION_PROPOSAL_FORMED,
    SA1_GOAL_CONTEXT_MISMATCH,
    SA1_SCENE_NOT_FRESH,
    CognitionSemanticCompositionActivation,
)
from automation_studio.learned_capability_dependency_graph import LearnedCapabilityDependencyGraphRepository
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest,
    compute_learned_capability_content_hash,
    save_learned_capability_manifest,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    ResidentLocalControlServer,
)


def _sha(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    return _sha(path.read_bytes())


def _predicate(path: str, expected=True) -> dict:
    return {
        "kind": "scene_state_predicate",
        "scene_path": path,
        "operator": "eq",
        "expected": expected,
        "require_fresh": True,
    }


def _entry(
    root: Path,
    capability_id: str,
    *,
    effect_path: str,
    required_predicates: list[dict] | None = None,
) -> LearnedCapabilityRegistryEntry:
    revision = "r1"
    blueprint_path = root / "assets" / f"{capability_id}.blueprint_v2.json"
    blueprint_path.parent.mkdir(parents=True, exist_ok=True)
    blueprint_path.write_text(json.dumps({"capability_id": capability_id}), encoding="utf-8")
    blueprint_sha = _file_sha(blueprint_path)
    preconditions = [
        {"kind": "environment_contract", "contract_id": "environment.sa1"},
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
            "goal_id": "goal.sa1",
            "allowed_goal_intents": ["generic_action"],
            "environment_contract_id": "environment.sa1",
        },
        "typed_inputs": [],
        "typed_outputs": [],
        "preconditions": preconditions,
        "effect_signature": {
            "kind": "verified_scene_state_transition",
            "scene_path": effect_path,
            "operator": "eq",
            "expected": True,
        },
        "verification": {
            "scene_path": effect_path,
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
            "settle_seconds": 0.0,
        },
        "applicability": {
            "learning_scope_id": "scope.sa1",
            "environment_contract_id": "environment.sa1",
            "composition_family": "verified_atomic_side_effect",
            "allowed_goal_intents": ["generic_action"],
            "allowed_side_effect_policies": ["SEND_INPUT"],
            "action_affordance": {"required_tags": ["generic"]},
        },
        "executable_blueprint_ref": {
            "blueprint_sha256": blueprint_sha,
            "project_uid": "",
            "definition_document_id": "definition.sa1",
            "capability_export_id": capability_id,
            "capability_export_revision": revision,
            "interface_id": "interface.sa1",
            "interface_revision": "interface.rev1",
            "relative_locator": blueprint_path.relative_to(root).as_posix(),
        },
        "model_resource_refs": [],
        "observer_profile_refs": [],
        "dependency_refs": [],
        "provenance": {"source": "sa1-test"},
        "admission_state": "promoted",
        "display_name": capability_id,
        "description": "SA1 fixture",
        "semantic_tags": ["sa1"],
        "role_tags": [],
        "side_effect_policy": "SEND_INPUT",
    }
    payload["content_hash"] = compute_learned_capability_content_hash(payload)
    manifest = LearnedCapabilityManifest.from_dict(payload)
    manifest_path = root / "manifests" / f"{capability_id}.manifest.json"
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


class _Registry:
    def __init__(self, entries):
        self.entries = list(entries)

    def synchronize(self):
        rows = [entry.to_dict() for entry in sorted(self.entries, key=lambda item: item.entry_key)]
        return {
            "registry_revision": _sha(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()),
            "entries": rows,
        }


def _service(root: Path) -> CognitionSemanticCompositionActivation:
    a = _entry(root, "capability.prepare", effect_path="workspace.ready")
    b = _entry(
        root,
        "capability.finish",
        effect_path="goal.done",
        required_predicates=[_predicate("workspace.ready")],
    )
    registry = _Registry([b, a])
    dependency = LearnedCapabilityDependencyGraphRepository(root, registry_repository=registry)
    semantic = LearnedCapabilitySemanticIndexRepository(
        root,
        registry_repository=registry,
        dependency_graph_repository=dependency,
    )
    semantic.synchronize()
    return CognitionSemanticCompositionActivation(semantic_index=semantic)


def _scene(*, fresh=True) -> dict:
    return {
        "fresh": fresh,
        "frame_id": "frame.sa1.1",
        "coordinate_space": "window_content",
        "observed_at_ms": 1000,
        "perception": {
            "frame_manifest": {
                "frame_id": "frame.sa1.1",
                "materialization_id": "materialization.sa1",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_content",
                "captured_at_monotonic": 1.0,
            }
        },
        "workspace": {"ready": False},
        "goal": {"done": False},
    }


def _context(goal="goal.sa1") -> CognitionCandidateApplicabilityContext:
    return CognitionCandidateApplicabilityContext(
        goal_id=goal,
        environment_contract_id="environment.sa1",
        learning_scope_id="scope.sa1",
        source_run_id="run.sa1",
    )


def _activate(service, *, scene=None, context=None):
    return service.activate(
        scene_state=scene or _scene(),
        product_context=context or _context(),
        goal_ref="goal.sa1",
        goal_predicate={
            "kind": "scene_state_predicate",
            "scene_path": "goal.done",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        goal_intent="generic_action",
        composition_family="verified_atomic_side_effect",
        side_effect_policy="SEND_INPUT",
        root_request_id="request.sa1",
        monotonic_ms=lambda: 100,
    )


def test_sa1_product_owned_cognition_activation_forms_multistep_sc3_proposal(tmp_path: Path) -> None:
    result = _activate(_service(tmp_path))
    assert result.ok is True
    assert result.activated is True
    assert result.reason == SA1_COMPOSITION_PROPOSAL_FORMED
    assert [row["capability_id"] for row in result.proposal["steps"]] == [
        "capability.prepare",
        "capability.finish",
    ]
    assert result.planning_result["candidate_only"] is True
    assert result.planning_result["runtime_plan_created"] is False
    assert result.planning_result["blueprint_materialized"] is False
    assert result.planning_result["product_run_submitted"] is False


def test_sa1_keeps_all_execution_authorities_false(tmp_path: Path) -> None:
    payload = _activate(_service(tmp_path)).to_dict()
    assert payload["contract"] == COGNITION_SEMANTIC_COMPOSITION_ACTIVATION_CONTRACT
    for key in (
        "execution_authority", "runtime_plan_authority", "runner_authority",
        "controller_authority", "input_authority", "capture_authority",
        "arbiter_submission", "blueprint_materialization", "product_run_submission",
        "automatic_retry", "background_thread_present",
    ):
        assert payload[key] is False


def test_sa1_stale_scene_fails_closed_before_planning(tmp_path: Path) -> None:
    result = _activate(_service(tmp_path), scene=_scene(fresh=False))
    assert result.ok is False
    assert result.activated is False
    assert result.reason == SA1_SCENE_NOT_FRESH
    assert result.proposal == {}


def test_sa1_product_goal_context_must_match_requested_goal(tmp_path: Path) -> None:
    result = _activate(_service(tmp_path), context=_context(goal="goal.other"))
    assert result.ok is False
    assert result.reason == SA1_GOAL_CONTEXT_MISMATCH


def test_sa1_exact_registry_and_semantic_index_revisions_are_exposed(tmp_path: Path) -> None:
    result = _activate(_service(tmp_path))
    assert result.proposal["source_registry_revision"]
    assert result.proposal["source_semantic_index_revision"]
    assert result.planning_result["source_registry_revision"] == result.proposal["source_registry_revision"]
    assert result.planning_result["source_semantic_index_revision"] == result.proposal["source_semantic_index_revision"]


class _Observed:
    ok = True
    reason = "OK"
    scene_state = _scene()


class _Host:
    def __init__(self):
        self.observe_count = 0
        self.fresh_goal_context_count = 0
        self._current_context = _context()

    def observe_environment_fresh_once(self):
        self.observe_count += 1
        return _Observed()

    def current_cognition_applicability_context(self):
        return self._current_context

    def begin_fresh_cognition_applicability_context(self):
        self.fresh_goal_context_count += 1
        self._current_context = _context(f"goal.sa1.fresh.{self.fresh_goal_context_count}")
        return self._current_context


class _Inbox:
    pass


def test_sa1_resident_control_uses_one_host_owned_fresh_scene_and_never_accepts_scene_payload(tmp_path: Path) -> None:
    host = _Host()
    service = _service(tmp_path / "knowledge")
    server = ResidentLocalControlServer(
        host,
        _Inbox(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda reason: None,
        started_at_ms=1,
        cognition_semantic_composition_activation=service,
    )
    payload = server._dispatch(
        CONTROL_COGNITION_SEMANTIC_COMPOSITION,
        {
            "goal_ref": "goal.sa1",
            "goal_predicate": {
                "kind": "scene_state_predicate",
                "scene_path": "goal.done",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            },
            "goal_intent": "generic_action",
            "composition_family": "verified_atomic_side_effect",
            "side_effect_policy": "SEND_INPUT",
        },
    )
    assert host.observe_count == 1
    assert payload["activated"] is True
    assert payload["explicit_materialization_required"] is True
    assert payload["automatic_materialization"] is False
    assert payload["automatic_run_submission"] is False
    assert payload["next_product_operation"] == ""


def test_g1_resident_discovers_moveto_from_goal_only_in_both_arena_families(tmp_path):
    from tools.layer6q_dynamic_encounter_arena import DEFAULT_SEEDS, DynamicEncounterWorld

    host = _Host()
    service = _service(tmp_path / "knowledge")
    server = ResidentLocalControlServer(
        host, _Inbox(), state_dir=tmp_path / "resident", request_process_stop=lambda reason: None,
        started_at_ms=1, cognition_semantic_composition_activation=service,
    )
    for family, seeds in DEFAULT_SEEDS.items():
        for seed in seeds:
            world = DynamicEncounterWorld(family=family, seed=seed)
            observed = _Observed()
            observed.scene_state = world.provider()["scene_state"]
            host.observe_environment_fresh_once = lambda: observed
            result = server._dispatch(CONTROL_COGNITION_SEMANTIC_COMPOSITION, {
                "goal_ref": "goal.sa1", "goal_intent": "reach_destination",
                "composition_family": "gameplay", "side_effect_policy": "SEND_INPUT",
                "goal_predicate": dict(_predicate("player.position.x", 748), operator="gte"),
            })
            assert result["reason"] == "RUNTIME_CANDIDATE_REQUIRES_BINDING"
            plan = result["planning_result"]
            move = plan["runtime_candidate"]
            assert move["spec_id"] == "controller.continuous_move_to_task"
            assert move["target_x"] == observed.scene_state["navigation"]["target_position"]["x"]
            assert move["target_x"] - move["params"]["stop_radius"] >= 748
            assert move["required_resources"] == ["game_control_profile", "supervised_desktop_io_policy"]
            state = plan["final_state"]
            assert state["plan_candidates"][-1]["candidate_id"] == move["candidate_id"]
            assert move["source_scene_ref"] in state["evidence_refs"]
            assert not result["activated"] and not result["proposal"]
            assert not result["automatic_run_submission"] and not move["execution_authority"]
            assert service.latest_proposal_envelope() is None


def test_g1_movement_requires_evidence_policy_and_sufficient_arrival_precision(tmp_path):
    from automation_studio.learned_capability_semantic_contract import CanonicalSceneStatePredicate

    service = _service(tmp_path)
    scene = dict(_scene(), player={"position": {"x": 200}}, navigation={"target_position": {"x": 40}})

    def ask(limit, *, policy="SEND_INPUT", scope="scene", path="player.position.x"):
        return service.activate(
            scene_state=scene, product_context=_context(), goal_ref="goal.sa1",
            goal_predicate=CanonicalSceneStatePredicate(path, "lte", limit, scope=scope).to_dict(),
            goal_intent="reach_destination", composition_family="gameplay", side_effect_policy=policy,
        )

    assert ask(58).planning_result["runtime_candidate"]["target_x"] == 40
    assert ask(200).reason == "GOAL_ALREADY_SATISFIED"
    for result in (ask(57), ask(58, policy="READ_ONLY"), ask(58, scope="bound_target"),
                   ask(0, path="entity_counts.enemy")):
        assert result.reason == "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS"
        assert "runtime_candidate" not in result.planning_result
    del scene["navigation"]
    assert "runtime_candidate" not in ask(58).planning_result
    scene["fresh"] = False
    assert ask(58).reason == SA1_SCENE_NOT_FRESH


def test_sa1_resident_control_mints_goal_identity_when_caller_omits_goal_ref(tmp_path: Path) -> None:
    host = _Host()
    service = _service(tmp_path / "knowledge")
    server = ResidentLocalControlServer(
        host,
        _Inbox(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda reason: None,
        started_at_ms=1,
        cognition_semantic_composition_activation=service,
    )
    payload = server._dispatch(
        CONTROL_COGNITION_SEMANTIC_COMPOSITION,
        {
            "goal_predicate": {
                "kind": "scene_state_predicate",
                "scene_path": "goal.done",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            },
            "goal_intent": "generic_action",
            "composition_family": "verified_atomic_side_effect",
            "side_effect_policy": "SEND_INPUT",
        },
    )
    assert host.observe_count == 1
    assert host.fresh_goal_context_count == 1
    assert payload["activated"] is True
    assert payload["goal_identity_product_owned"] is True
    assert payload["goal_ref"] == "goal.sa1.fresh.1"
    assert payload["product_goal_context"]["goal_id"] == "goal.sa1.fresh.1"
    assert payload["automatic_run_submission"] is False


def test_sa1_resident_product_source_wires_existing_registry_into_semantic_index_only() -> None:
    source = Path("automation_studio/resident_product_process.py").read_text(encoding="utf-8")
    control = Path("automation_studio/resident_local_control.py").read_text(encoding="utf-8")
    module = Path("automation_studio/cognition_semantic_composition_activation.py").read_text(encoding="utf-8")
    assert "LearnedCapabilitySemanticIndexRepository(" in source
    assert "registry_repository=cognition_capability_registry" in source
    assert "CognitionSemanticCompositionActivation(" in source
    assert "CONTROL_COGNITION_SEMANTIC_COMPOSITION" in control
    assert "observe_environment_fresh_once()" in control
    assert "run_semantic_composition_product_closure" not in module
    assert "materialize_semantic_composition_proposal" not in module
    assert "runtime_plan.runner" not in module
