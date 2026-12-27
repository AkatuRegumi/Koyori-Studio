from __future__ import annotations

import ast
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio import human_demonstration_capability_candidate_grounding_resolution as hd10c
from automation_studio import human_demonstration_capability_candidate_evidence_binding as hd10d
from automation_studio import human_demonstration_capability_candidate_admission_materialization as hd10e
from automation_studio import human_demonstration_learned_capability_library_ingestion as hd11a
from automation_studio import human_demonstration_learned_capability_registry_synchronization as hd11b
from automation_studio import human_demonstration_learned_capability_retrieval_applicability_integration as hd11c
from automation_studio import human_demonstration_learned_capability_saved_blueprint_reuse_closure as hd11d
from automation_studio.blueprint_v2 import load_blueprint_v2, project_uid
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import CognitionSemanticCompositionFinalAdmissionBridge
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT,
    CONTROL_SUBMIT_SAVED_BLUEPRINT,
    ResidentLocalControlServer,
)
from tests.test_hd10c_human_demonstration_capability_candidate_grounding_resolution import _candidate, _hd10b, _packet
from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import _product_packet, _review_packet
from tests.test_hd10e_human_demonstration_capability_candidate_admission_materialization import _decision
from tests.test_hd11a_human_demonstration_learned_capability_library_ingestion import ROOT, _approved_hd10e, _residual_hd10e

LOCAL_COUNTER = ROOT / "examples" / "p4b_capability_invocation_lifecycle_v4323" / "local_counter.blueprint_v2.json"


def _sha_file(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _chain_from_hd10e(source: dict, artifact_root: Path, library_root: Path) -> dict:
    a = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    b = hd11b.synchronize_human_demonstration_learned_capability_registry([a], library_root=library_root)
    return hd11c.integrate_human_demonstration_learned_capability_retrieval_applicability([b], library_root=library_root)


def _ordinary_stack(library_root: Path):
    library = LearnedBehaviorLibraryRepository(library_root)
    registry = LearnedCapabilityRegistryRepository(library_root, library_repository=library)
    semantic = LearnedCapabilitySemanticIndexRepository(library_root, registry_repository=registry)
    activation = CognitionSemanticCompositionActivation(semantic_index=semantic)
    final = CognitionSemanticCompositionFinalAdmissionBridge(
        cognition_activation=activation,
        registry_repository=registry,
        semantic_index=semantic,
        node_registry=default_registry(),
    )
    return activation, final


def _scene(n: int, *, open_panel: bool = False) -> dict:
    return {
        "fresh": True,
        "frame_id": f"frame.hd11d.{n}",
        "coordinate_space": "window_content",
        "observed_at_ms": 1000 + n,
        "perception": {"frame_manifest": {
            "frame_id": f"frame.hd11d.{n}",
            "materialization_id": "materialization.hd11d",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_content",
            "captured_at_monotonic": float(n),
        }},
        "ui": {"panel": {"open": bool(open_panel)}},
    }


def _context() -> CognitionCandidateApplicabilityContext:
    return CognitionCandidateApplicabilityContext(
        goal_id="goal.hd11d",
        environment_contract_id="env.test.panel",
        learning_scope_id="scope.test",
        source_run_id="run.hd11d",
    )


def _receipt(run_id: str) -> dict:
    from tests.ic5_fixtures import owned_run
    owner, outcome = owned_run(LOCAL_COUNTER, run_id)
    return owner.revalidate_terminal_evidence(run_id, expected_receipt=outcome.receipt)


def _run(run_id: str, offset: int) -> dict:
    return {
        "run_id": run_id,
        "canonical_receipt": {**_receipt(run_id), "run_started_monotonic": (1050 + offset) / 1000.0},
        "pre_scene_state": {
            "scene_state_id": f"scene.{run_id}.pre",
            "observed_at_monotonic_ms": 1000 + offset,
            "state": {"fresh": True, "frame_id": f"{run_id}.pre", "observed_at_ms": 1000 + offset, "ui": {"panel": {"open": False}}},
        },
        "post_scene_state": {
            "scene_state_id": f"scene.{run_id}.post",
            "observed_at_monotonic_ms": 1100 + offset,
            "state": {"fresh": True, "frame_id": f"{run_id}.post", "observed_at_ms": 1100 + offset, "ui": {"panel": {"open": True}}},
        },
    }


def _exec_only_approved_hd10e(tmp_path: Path) -> tuple[dict, Path]:
    source_b = _hd10b(prefix="hd11d.exec_only", support_tags=("same", "same", "same"))
    candidate = _candidate(source_b)
    project = load_blueprint_v2(LOCAL_COUNTER)
    interface = project.blueprint_interface
    assert interface is not None
    ports = [{
        "port_id": p.interface_port_id,
        "direction": p.direction,
        "edge_kind": p.edge_kind,
        "port_type": p.port_type,
        "required": bool(p.required),
        "multiple": bool(p.multiple),
    } for p in interface.ports]
    resolutions = {
        "stable_capability_identity_assignment": {"capability_id": "capability.local_counter"},
        "intent_family_and_signature_grounding": {
            "intent_family": "open_panel",
            "intent_signature": {"goal_intent": "open_panel", "environment_contract_id": "env.test.panel"},
        },
        "typed_input_contract_grounding": {"ports": [p for p in ports if p["direction"] == "input"]},
        "typed_output_contract_grounding": {"ports": [p for p in ports if p["direction"] == "output"]},
        "canonical_precondition_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate["candidate_precondition_state_predicate_proposal_id"],
            "predicate": {"scene_path": "ui.panel.open", "operator": "eq", "expected": False, "require_fresh": True},
        },
        "canonical_effect_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate["candidate_post_effect_state_predicate_proposal_id"],
            "effect": {"kind": "verified_scene_state_transition", "scene_path": "ui.panel.open", "operator": "eq", "expected": True},
        },
        "applicability_contract_grounding": {"applicability": {
            "learning_scope_id": "scope.test",
            "environment_contract_id": "env.test.panel",
            "composition_family": "ui_interaction",
            "allowed_goal_intents": ["open_panel"],
            "allowed_side_effect_policies": ["OBSERVE"],
            "action_affordance": {"kind": "bounded_observation"},
        }},
        "verification_contract_grounding": {"verification": {
            "scene_path": "ui.panel.open", "operator": "eq", "expected": True, "require_fresh": True, "settle_seconds": 0.0,
        }},
        "side_effect_policy_grounding": {"side_effect_policy": "OBSERVE"},
    }
    grounded = hd10c.resolve_human_demonstration_capability_candidate_grounding(
        [source_b], [_packet(source_b, resolutions=resolutions, suffix="hd11d")]
    )
    export = next(x for x in project.project_capability_exports if x.capability_id == "capability.local_counter")
    executable_ref = {
        "blueprint_sha256": _sha_file(LOCAL_COUNTER),
        "project_uid": project_uid(project),
        "definition_document_id": interface.definition_document_id,
        "capability_export_id": export.capability_id,
        "capability_export_revision": export.capability_revision_or_hash,
        "interface_id": interface.interface_id,
        "interface_revision": interface.revision_or_hash,
        "relative_locator": str(LOCAL_COUNTER.relative_to(ROOT)),
    }
    product = _product_packet(
        grounded,
        runs=[_run("run.hd11d.a", 0), _run("run.hd11d.b", 500)],
        executable_ref=executable_ref,
        suffix="hd11d.product",
    )
    review = _review_packet(grounded, suffix="hd11d.review")
    bound = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [grounded], [product, review], blueprint_root=ROOT
    )
    assert bound["admission_ready_count"] == 1
    artifact_root = tmp_path / "hd10e_artifacts"
    admitted = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [bound], [_decision(bound, suffix="hd11d")], project_root=ROOT, artifact_root=artifact_root
    )
    assert admitted["admitted_candidate_count"] == 1
    return admitted, artifact_root


def test_hd11d_projection_preserves_hd11c_lineage_and_only_declares_existing_product_surface(tmp_path: Path) -> None:
    source, artifacts = _approved_hd10e(tmp_path, prefix="hd11d-projection")
    library_root = tmp_path / "library"
    hd11c_source = _chain_from_hd10e(source, artifacts, library_root)
    projection = hd11d.project_human_demonstration_learned_capability_saved_blueprint_reuse_closure(
        [hd11c_source], library_root=library_root
    )
    hd11d.validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure(projection)
    assert projection["saved_blueprint_reuse_record_count"] == 1
    assert projection["normal_product_sa2_revalidation_candidate_count"] == 1
    assert projection["blueprint_materialized_by_projection"] is False
    assert projection["existing_resident_sa1_surface_reused"] is True
    assert projection["existing_sa2_final_admission_surface_reused"] is True
    assert projection["existing_sc4_materialization_surface_reused"] is True


def test_hd11d_full_hd_learned_exec_complete_capability_materializes_through_normal_resident_sa1_sa2_sc4(tmp_path: Path) -> None:
    admitted, artifacts = _exec_only_approved_hd10e(tmp_path / "chain")
    library_root = tmp_path / "library"
    hd11c_source = _chain_from_hd10e(admitted, artifacts, library_root)
    projection = hd11d.project_human_demonstration_learned_capability_saved_blueprint_reuse_closure(
        [hd11c_source], library_root=library_root
    )
    assert projection["normal_product_sa2_revalidation_candidate_count"] == 1

    activation, final = _ordinary_stack(library_root)

    class _Observed:
        def __init__(self, scene_state):
            self.ok = True; self.reason = "OK"; self.scene_state = scene_state

    class _Host:
        def __init__(self): self.observe_count = 0
        def observe_environment_fresh_once(self):
            self.observe_count += 1
            return _Observed(_scene(self.observe_count))
        def current_cognition_applicability_context(self): return _context()

    class _Inbox: pass

    host = _Host()
    server = ResidentLocalControlServer(
        host, _Inbox(), state_dir=tmp_path / "resident", request_process_stop=lambda reason: None,
        started_at_ms=1, now_ms=lambda: 2000,
        cognition_semantic_composition_activation=activation,
        cognition_semantic_composition_final_admission=final,
    )
    proposed = server._dispatch(CONTROL_COGNITION_SEMANTIC_COMPOSITION, {
        "goal_ref": "goal.hd11d",
        "goal_predicate": {"kind":"scene_state_predicate","scene_path":"ui.panel.open","operator":"eq","expected":True,"require_fresh":True},
        "goal_intent": "open_panel",
        "composition_family": "ui_interaction",
        "side_effect_policy": "OBSERVE",
        "root_request_id": "request.hd11d",
    })
    assert proposed["activated"] is True
    assert proposed["proposal"]["steps"][0]["capability_id"] == "capability.local_counter"
    admitted_payload = server._dispatch(CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT, {})
    assert host.observe_count == 2
    assert admitted_payload["ok"] is True
    assert admitted_payload["admitted"] is True
    assert admitted_payload["materialized"] is True
    assert admitted_payload["automatic_submission"] is False
    assert admitted_payload["automatic_run_submission"] is False
    assert admitted_payload["next_product_operation"] == CONTROL_SUBMIT_SAVED_BLUEPRINT
    materialization = admitted_payload["materialization"]
    assert materialization["terminal_reason"] == "MATERIALIZED_NORMAL_SAVED_BLUEPRINT"
    assert materialization["standard_validation_ok"] is True
    assert materialization["standard_compile_preview_ok"] is True
    saved = Path(materialization["saved_blueprint_path"])
    assert saved.is_file()
    project = load_blueprint_v2(saved)
    meta = dict(project.meta.get("semantic_composition_product_closure") or {})
    assert meta["explicit_materialization_admission"] is True
    assert meta["automatic_product_submission"] is False
    assert meta["registry_direct_execution"] is False


def test_hd11d_residual_lineage_stays_residual_and_fabricates_no_blueprint(tmp_path: Path) -> None:
    source, artifacts = _residual_hd10e(tmp_path)
    library_root = tmp_path / "library"
    hd11c_source = _chain_from_hd10e(source, artifacts, library_root)
    projection = hd11d.project_human_demonstration_learned_capability_saved_blueprint_reuse_closure(
        [hd11c_source], library_root=library_root
    )
    assert projection["saved_blueprint_reuse_record_count"] == 0
    assert projection["saved_blueprint_reuse_residual_count"] == 1
    assert projection["saved_blueprint_reuse_residuals"][0]["saved_blueprint_fabricated"] is False


def test_hd11d_semantic_revision_drift_requires_fresh_hd11c(tmp_path: Path) -> None:
    source, artifacts = _approved_hd10e(tmp_path, prefix="hd11d-drift")
    library_root = tmp_path / "library"
    hd11c_source = _chain_from_hd10e(source, artifacts, library_root)
    stale = deepcopy(hd11c_source)
    stale["semantic_index_revision"] = "sha256:" + "0" * 64
    without = deepcopy(stale); without.pop("projection_hash")
    stale["projection_hash"] = "sha256:" + sha256(__import__("json").dumps(without, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    # stale projection validates internally only if its own hash is coherent, then HD11D rejects against current truth.
    with pytest.raises(Exception):
        hd11d.project_human_demonstration_learned_capability_saved_blueprint_reuse_closure([stale], library_root=library_root)


def test_hd11d_projection_tamper_is_detected(tmp_path: Path) -> None:
    source, artifacts = _approved_hd10e(tmp_path, prefix="hd11d-tamper")
    library_root = tmp_path / "library"
    projection = hd11d.project_human_demonstration_learned_capability_saved_blueprint_reuse_closure(
        [_chain_from_hd10e(source, artifacts, library_root)], library_root=library_root
    )
    tampered = deepcopy(projection); tampered["runner_invoked"] = True
    with pytest.raises(hd11d.HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError):
        hd11d.validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure(tampered)


def test_hd11d_is_validation_only_and_normal_product_runtime_does_not_depend_on_hd11d() -> None:
    module = (ROOT / "automation_studio" / "human_demonstration_learned_capability_saved_blueprint_reuse_closure.py").read_text(encoding="utf-8")
    assert "ResidentLocalControlServer" not in module
    assert "materialize_semantic_composition_proposal" not in module
    assert "CanonicalApplicationRunService" not in module
    assert "runtime_plan.runner" not in module
    for path in (
        ROOT / "automation_studio" / "resident_product_process.py",
        ROOT / "automation_studio" / "resident_local_control.py",
        ROOT / "automation_studio" / "cognition_semantic_composition_final_admission.py",
        ROOT / "automation_studio" / "semantic_composition_product_closure.py",
    ):
        assert "human_demonstration_learned_capability_saved_blueprint_reuse_closure" not in path.read_text(encoding="utf-8")


def test_hd11d_direct_script_entry_bootstraps_project_root_and_help_works() -> None:
    env = os.environ.copy(); env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "tools/hd11d_human_demonstration_learned_capability_saved_blueprint_reuse_closure.py", "--help"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=10, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Resident SA1" in completed.stdout
    assert "Saved Blueprint" in completed.stdout
