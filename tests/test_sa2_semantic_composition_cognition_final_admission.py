from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import automation_studio.cognition_semantic_composition_final_admission as sa2_module
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import (
    COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_CONTRACT,
    SA2_ADMITTED_AND_MATERIALIZED,
    SA2_GOAL_ALREADY_SATISFIED,
    SA2_REGISTRY_REVISION_DRIFT,
    SA2_REPLAN_CHANGED_PROPOSAL,
    CognitionSemanticCompositionFinalAdmissionBridge,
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
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT,
    CONTROL_SUBMIT_SAVED_BLUEPRINT,
    ResidentLocalControlServer,
)
from automation_studio.semantic_composition_product_closure import SemanticCompositionMaterializationResult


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


def _entry(root: Path, capability_id: str, *, effect_path: str, required_predicates=None) -> LearnedCapabilityRegistryEntry:
    revision = "r1"
    blueprint_path = root / "assets" / f"{capability_id}.blueprint_v2.json"
    blueprint_path.parent.mkdir(parents=True, exist_ok=True)
    blueprint_path.write_text(json.dumps({"capability_id": capability_id}), encoding="utf-8")
    blueprint_sha = _file_sha(blueprint_path)
    preconditions = [
        {"kind": "environment_contract", "contract_id": "environment.sa2"},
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
            "goal_id": "goal.sa2",
            "allowed_goal_intents": ["generic_action"],
            "environment_contract_id": "environment.sa2",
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
            "learning_scope_id": "scope.sa2",
            "environment_contract_id": "environment.sa2",
            "composition_family": "verified_atomic_side_effect",
            "allowed_goal_intents": ["generic_action"],
            "allowed_side_effect_policies": ["SEND_INPUT"],
            "action_affordance": {"required_tags": ["generic"]},
        },
        "executable_blueprint_ref": {
            "blueprint_sha256": blueprint_sha,
            "project_uid": "",
            "definition_document_id": "definition.sa2",
            "capability_export_id": capability_id,
            "capability_export_revision": revision,
            "interface_id": "interface.sa2",
            "interface_revision": "interface.rev1",
            "relative_locator": blueprint_path.relative_to(root).as_posix(),
        },
        "model_resource_refs": [],
        "observer_profile_refs": [],
        "dependency_refs": [],
        "provenance": {"source": "sa2-test"},
        "admission_state": "promoted",
        "display_name": capability_id,
        "description": "SA2 fixture",
        "semantic_tags": ["sa2"],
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
    def __init__(self, root: Path, entries):
        self.root = root
        self.entries = list(entries)

    def synchronize(self):
        rows = [entry.to_dict() for entry in sorted(self.entries, key=lambda item: item.entry_key)]
        return {
            "registry_revision": _sha(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()),
            "entries": rows,
        }

    def resolve_blueprint_path(self, entry):
        return (self.root / entry.blueprint_relative_path).resolve(strict=False)


def _stack(root: Path):
    prepare = _entry(root, "capability.prepare", effect_path="workspace.ready")
    finish = _entry(root, "capability.finish", effect_path="goal.done", required_predicates=[_predicate("workspace.ready")])
    registry = _Registry(root, [finish, prepare])
    dependency = LearnedCapabilityDependencyGraphRepository(root, registry_repository=registry)
    semantic = LearnedCapabilitySemanticIndexRepository(root, registry_repository=registry, dependency_graph_repository=dependency)
    semantic.synchronize()
    activation = CognitionSemanticCompositionActivation(semantic_index=semantic)
    bridge = CognitionSemanticCompositionFinalAdmissionBridge(
        cognition_activation=activation,
        registry_repository=registry,
        semantic_index=semantic,
        node_registry=default_registry(),
    )
    return registry, semantic, activation, bridge


def _scene(n: int, *, ready=False, done=False) -> dict:
    return {
        "fresh": True,
        "frame_id": f"frame.sa2.{n}",
        "coordinate_space": "window_content",
        "observed_at_ms": 1000 + n,
        "perception": {
            "frame_manifest": {
                "frame_id": f"frame.sa2.{n}",
                "materialization_id": "materialization.sa2",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_content",
                "captured_at_monotonic": float(n),
            }
        },
        "workspace": {"ready": ready},
        "goal": {"done": done},
    }


def _context() -> CognitionCandidateApplicabilityContext:
    return CognitionCandidateApplicabilityContext(
        goal_id="goal.sa2",
        environment_contract_id="environment.sa2",
        learning_scope_id="scope.sa2",
        source_run_id="run.sa2",
    )


def _activate(activation, scene=None):
    return activation.activate(
        scene_state=scene or _scene(1),
        product_context=_context(),
        goal_ref="goal.sa2",
        goal_predicate=_predicate("goal.done"),
        goal_intent="generic_action",
        composition_family="verified_atomic_side_effect",
        side_effect_policy="SEND_INPUT",
        root_request_id="request.sa2",
        monotonic_ms=lambda: 100,
    )


def _fake_materialization(proposal_id: str, target_path: str | Path) -> SemanticCompositionMaterializationResult:
    return SemanticCompositionMaterializationResult(
        ok=True,
        terminal_reason="MATERIALIZED_NORMAL_SAVED_BLUEPRINT",
        proposal_id=proposal_id,
        admission_id="admission.sa2",
        target_blueprint_path=Path(target_path).as_posix(),
    )


def test_sa2_exact_fresh_revalidation_arbiter_and_sc4_materialization(monkeypatch, tmp_path: Path) -> None:
    registry, semantic, activation, bridge = _stack(tmp_path)
    formed = _activate(activation)
    assert formed.activated is True
    claim = activation.claim_latest_proposal()
    assert claim.claimed and claim.envelope is not None
    monkeypatch.setattr(
        sa2_module,
        "materialize_semantic_composition_proposal",
        lambda proposal, admission, registry_repository, node_registry, **kwargs: _fake_materialization(proposal.proposal_id, kwargs["target_blueprint_path"]),
    )
    result = bridge.admit_and_materialize(
        envelope=claim.envelope,
        current_scene_state=_scene(2),
        current_applicability_context=_context(),
        target_path=tmp_path / "admitted.blueprint_v2.json",
        now_ms=2000,
    )
    assert result.ok is True
    assert result.admitted is True
    assert result.materialized is True
    assert result.reason == SA2_ADMITTED_AND_MATERIALIZED
    assert result.materialization is not None
    assert result.active_intent["candidate_id"] == claim.envelope.proposal.proposal_id
    payload = result.to_dict()
    assert payload["contract"] == COGNITION_SEMANTIC_COMPOSITION_FINAL_ADMISSION_CONTRACT
    assert payload["automatic_submission"] is False
    assert payload["explicit_normal_product_submission_required"] is True
    for key in ("execution_authority", "runtime_plan_authority", "runner_authority", "controller_authority", "input_authority", "capture_authority"):
        assert payload[key] is False


def test_sa2_goal_already_satisfied_retires_stale_candidate_without_materialization(tmp_path: Path) -> None:
    _, _, activation, bridge = _stack(tmp_path)
    _activate(activation)
    envelope = activation.latest_proposal_envelope()
    result = bridge.admit_and_materialize(
        envelope=envelope,
        current_scene_state=_scene(2, done=True),
        current_applicability_context=_context(),
        target_path=tmp_path / "unused.blueprint_v2.json",
    )
    assert result.ok is True
    assert result.admitted is False
    assert result.reason == SA2_GOAL_ALREADY_SATISFIED
    assert result.retire_candidate is True


def test_sa2_fresh_replan_must_reproduce_same_exact_chain(tmp_path: Path) -> None:
    _, _, activation, bridge = _stack(tmp_path)
    _activate(activation)
    envelope = activation.latest_proposal_envelope()
    result = bridge.admit_and_materialize(
        envelope=envelope,
        current_scene_state=_scene(2, ready=True, done=False),
        current_applicability_context=_context(),
        target_path=tmp_path / "unused.blueprint_v2.json",
    )
    assert result.admitted is False
    assert result.reason == SA2_REPLAN_CHANGED_PROPOSAL
    assert result.replan_required is True
    assert result.retire_candidate is True


def test_sa2_registry_or_semantic_revision_drift_requires_new_cognition_proposal(tmp_path: Path) -> None:
    registry, _, activation, bridge = _stack(tmp_path)
    _activate(activation)
    envelope = activation.latest_proposal_envelope()
    registry.entries.append(_entry(tmp_path, "capability.unrelated", effect_path="other.done"))
    result = bridge.admit_and_materialize(
        envelope=envelope,
        current_scene_state=_scene(2),
        current_applicability_context=_context(),
        target_path=tmp_path / "unused.blueprint_v2.json",
    )
    assert result.admitted is False
    assert result.reason == SA2_REGISTRY_REVISION_DRIFT
    assert result.replan_required is True


def test_sa1_semantic_proposal_handoff_is_process_local_single_holder(tmp_path: Path) -> None:
    _, _, activation, _ = _stack(tmp_path)
    _activate(activation)
    first = activation.claim_latest_proposal()
    second = activation.claim_latest_proposal()
    assert first.claimed is True
    assert second.claimed is False
    assert activation.release_latest_proposal_claim(first.claim_token) is True
    third = activation.claim_latest_proposal(expected_proposal_id=first.envelope.proposal.proposal_id)
    assert third.claimed is True
    assert activation.retire_latest_proposal(proposal_id=third.envelope.proposal.proposal_id, claim_token=third.claim_token) is True
    assert activation.latest_proposal_envelope() is None


class _Observed:
    ok = True
    reason = "OK"
    scene_state = _scene(2)


class _Host:
    def __init__(self):
        self.observe_count = 0

    def observe_environment_fresh_once(self):
        self.observe_count += 1
        return _Observed()

    def current_cognition_applicability_context(self):
        return _context()


class _Inbox:
    pass


class _FakeFinalBridge:
    def admit_and_materialize(self, *, envelope, current_scene_state, current_applicability_context, target_path, now_ms):
        return sa2_module.CognitionSemanticCompositionFinalAdmissionResult(
            ok=True,
            admitted=True,
            materialized=True,
            reason=SA2_ADMITTED_AND_MATERIALIZED,
            proposal_id=envelope.proposal.proposal_id,
            materialization=_fake_materialization(envelope.proposal.proposal_id, target_path),
            retire_candidate=True,
        )


def test_sa2_resident_control_uses_latest_product_owned_candidate_and_fresh_host_scene(tmp_path: Path) -> None:
    _, _, activation, _ = _stack(tmp_path / "knowledge")
    _activate(activation)
    host = _Host()
    server = ResidentLocalControlServer(
        host,
        _Inbox(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda reason: None,
        started_at_ms=1,
        cognition_semantic_composition_activation=activation,
        cognition_semantic_composition_final_admission=_FakeFinalBridge(),
    )
    payload = server._dispatch(CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT, {})
    assert host.observe_count == 1
    assert payload["admitted"] is True
    assert payload["materialized"] is True
    assert payload["automatic_run_submission"] is False
    assert payload["next_product_operation"] == CONTROL_SUBMIT_SAVED_BLUEPRINT
    assert activation.latest_proposal_envelope() is None


def test_sa2_source_has_no_runner_runtimeplan_capture_input_or_automatic_product_submission() -> None:
    module = Path("automation_studio/cognition_semantic_composition_final_admission.py").read_text(encoding="utf-8")
    process = Path("automation_studio/resident_product_process.py").read_text(encoding="utf-8")
    control = Path("automation_studio/resident_local_control.py").read_text(encoding="utf-8")
    assert "runtime_plan.runner" not in module
    assert "CanonicalApplicationRunService" not in module
    assert "run_semantic_composition_product_closure" not in module
    assert "InputOwnership" not in module
    assert "CognitionSemanticCompositionFinalAdmissionBridge(" in process
    assert "CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT" in control
    assert "observe_environment_fresh_once()" in control
