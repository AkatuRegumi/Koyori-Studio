from __future__ import annotations

import ast
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio import human_demonstration_learned_capability_library_ingestion as hd11a
from automation_studio import human_demonstration_learned_capability_registry_synchronization as hd11b
from automation_studio import human_demonstration_learned_capability_retrieval_applicability_integration as hd11c
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import (
    SA1_COMPOSITION_PROPOSAL_FORMED,
    CognitionSemanticCompositionActivation,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    ResidentLocalControlServer,
)
from tests.test_hd11a_human_demonstration_learned_capability_library_ingestion import (
    ROOT,
    _approved_hd10e,
    _residual_hd10e,
)


def _chain_from_approved(tmp_path: Path, *, prefix: str = "hd11c") -> tuple[dict, Path]:
    hd10e_source, artifact_root = _approved_hd10e(tmp_path, prefix=prefix)
    library_root = tmp_path / "library"
    source_a = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [hd10e_source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    source_b = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source_a], library_root=library_root
    )
    return source_b, library_root


def _semantic_service(library_root: Path) -> CognitionSemanticCompositionActivation:
    # Deliberately reconstruct the ordinary repositories after the HD pipeline has
    # finished.  No HD report, episode id, candidate id, or helper is passed into SA1.
    library = LearnedBehaviorLibraryRepository(library_root)
    registry = LearnedCapabilityRegistryRepository(library_root, library_repository=library)
    semantic = LearnedCapabilitySemanticIndexRepository(library_root, registry_repository=registry)
    return CognitionSemanticCompositionActivation(semantic_index=semantic)


def _scene(*, open_panel: bool = False, fresh: bool = True) -> dict:
    return {
        "fresh": fresh,
        "frame_id": "frame.hd11c.1",
        "coordinate_space": "window_content",
        "observed_at_ms": 1000,
        "perception": {
            "frame_manifest": {
                "frame_id": "frame.hd11c.1",
                "materialization_id": "materialization.hd11c",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_content",
                "captured_at_monotonic": 1.0,
            }
        },
        "ui": {"panel": {"open": bool(open_panel)}},
    }


def _context(*, environment: str = "env.test.panel", goal: str = "goal.hd11c") -> CognitionCandidateApplicabilityContext:
    return CognitionCandidateApplicabilityContext(
        goal_id=goal,
        environment_contract_id=environment,
        learning_scope_id="scope.test",
        source_run_id="run.hd11c",
    )


def _activate(service: CognitionSemanticCompositionActivation, *, scene=None, context=None):
    return service.activate(
        scene_state=scene or _scene(),
        product_context=context or _context(),
        goal_ref="goal.hd11c",
        goal_predicate={
            "kind": "scene_state_predicate",
            "scene_path": "ui.panel.open",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        goal_intent="open_panel",
        composition_family="ui_interaction",
        side_effect_policy="OBSERVE",
        root_request_id="request.hd11c",
        monotonic_ms=lambda: 100,
    )


def test_hd11c_projects_hd11b_entry_into_existing_sc1_sc2_semantic_stack_without_new_retriever(tmp_path: Path) -> None:
    source, library_root = _chain_from_approved(tmp_path, prefix="positive")
    projection = hd11c.integrate_human_demonstration_learned_capability_retrieval_applicability(
        [source], library_root=library_root
    )
    hd11c.validate_human_demonstration_learned_capability_retrieval_applicability_integration(projection)
    assert projection["source_registry_entry_projected_count"] == 1
    assert projection["semantic_index_entry_count"] == 1
    assert projection["planning_eligible_entry_count"] == 1
    assert projection["normal_product_retrieval_candidate_eligible_count"] == 1
    assert projection["existing_semantic_contract_reused"] is True
    assert projection["existing_semantic_index_reused"] is True
    assert projection["normal_product_sa1_surface_reused"] is True
    assert projection["hd_specific_retriever_created"] is False
    record = projection["retrieval_applicability_records"][0]
    assert record["capability_id"] == "capability.text_echo"
    assert record["planning_eligible"] is True
    assert record["semantic_relationship_eligible"] is True
    assert record["normal_product_retrieval_candidate_eligible"] is True
    assert record["execution_authority_granted"] is False
    assert any(item["scene_path"] == "ui.panel.open" and item["expected"] is False for item in record["required_state_predicates"])
    assert any(item["scene_path"] == "ui.panel.open" and item["expected"] is True for item in record["provided_effects"])


def test_hd11c_fresh_goal_recall_uses_existing_sa1_after_hd_pipeline_is_gone(tmp_path: Path) -> None:
    source, library_root = _chain_from_approved(tmp_path, prefix="fresh-recall")
    hd11c.integrate_human_demonstration_learned_capability_retrieval_applicability(
        [source], library_root=library_root
    )

    # New ordinary repositories, no HD source supplied from here onward.
    result = _activate(_semantic_service(library_root))
    assert result.ok is True
    assert result.activated is True
    assert result.reason == SA1_COMPOSITION_PROPOSAL_FORMED
    assert [row["capability_id"] for row in result.proposal["steps"]] == ["capability.text_echo"]
    assert result.proposal["steps"][0]["entry_key"].startswith("capability.text_echo@")
    assert result.planning_result["candidate_only"] is True
    assert result.planning_result["blueprint_materialized"] is False
    assert result.planning_result["runtime_plan_created"] is False
    assert result.planning_result["product_run_submitted"] is False


def test_hd11c_context_mismatch_rejects_semantically_matching_learned_capability(tmp_path: Path) -> None:
    source, library_root = _chain_from_approved(tmp_path, prefix="context-mismatch")
    hd11c.integrate_human_demonstration_learned_capability_retrieval_applicability(
        [source], library_root=library_root
    )
    result = _activate(_semantic_service(library_root), context=_context(environment="env.other"))
    assert result.ok is False
    assert result.activated is False
    assert result.reason == "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS"
    diagnostics = list(result.planning_result.get("diagnostics", []) or [])
    assert any(item.startswith("CONTEXT_MISMATCH:capability.text_echo@") for item in diagnostics)
    assert result.proposal == {}


def test_hd11c_fresh_scene_precondition_is_required_not_bypassed_by_registry_similarity(tmp_path: Path) -> None:
    source, library_root = _chain_from_approved(tmp_path, prefix="scene-precondition")
    hd11c.integrate_human_demonstration_learned_capability_retrieval_applicability(
        [source], library_root=library_root
    )
    # The learned action requires ui.panel.open == False.  Presenting the already
    # open state means the goal is satisfied and no action proposal is emitted.
    result = _activate(_semantic_service(library_root), scene=_scene(open_panel=True))
    assert result.ok is True
    assert result.activated is False
    assert result.reason == "GOAL_ALREADY_SATISFIED"
    assert result.proposal == {}


def test_hd11c_normal_resident_control_surface_retrieves_hd_learned_capability_from_host_owned_fresh_scene(tmp_path: Path) -> None:
    source, library_root = _chain_from_approved(tmp_path, prefix="resident-product")
    hd11c.integrate_human_demonstration_learned_capability_retrieval_applicability(
        [source], library_root=library_root
    )
    service = _semantic_service(library_root)

    class _Observed:
        ok = True
        reason = "OK"
        scene_state = _scene()

    class _Host:
        def __init__(self) -> None:
            self.observe_count = 0

        def observe_environment_fresh_once(self):
            self.observe_count += 1
            return _Observed()

        def current_cognition_applicability_context(self):
            return _context()

    class _Inbox:
        pass

    host = _Host()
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
            "goal_ref": "goal.hd11c",
            "goal_predicate": {
                "kind": "scene_state_predicate",
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            },
            "goal_intent": "open_panel",
            "composition_family": "ui_interaction",
            "side_effect_policy": "OBSERVE",
            "root_request_id": "request.hd11c.product",
        },
    )
    assert host.observe_count == 1
    assert payload["activated"] is True
    assert payload["proposal"]["steps"][0]["capability_id"] == "capability.text_echo"
    assert payload["explicit_materialization_required"] is True
    assert payload["automatic_materialization"] is False
    assert payload["automatic_run_submission"] is False
    assert payload["next_product_operation"] == ""


def test_hd11c_residual_lineage_stays_residual_and_fabricates_no_semantic_entry_or_candidate(tmp_path: Path) -> None:
    hd10e_source, artifact_root = _residual_hd10e(tmp_path)
    library_root = tmp_path / "library"
    source_a = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [hd10e_source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    source_b = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source_a], library_root=library_root
    )
    projection = hd11c.integrate_human_demonstration_learned_capability_retrieval_applicability(
        [source_b], library_root=library_root
    )
    assert projection["source_registry_entry_projected_count"] == 0
    assert projection["semantic_index_entry_count"] == 0
    assert projection["normal_product_retrieval_candidate_eligible_count"] == 0
    assert projection["retrieval_applicability_residual_count"] == 1
    residual = projection["retrieval_applicability_residuals"][0]
    assert residual["semantic_index_entry_fabricated"] is False
    assert residual["retrieval_candidate_fabricated"] is False
    assert residual["execution_authority_granted"] is False


def test_hd11c_projection_tamper_is_detected(tmp_path: Path) -> None:
    source, library_root = _chain_from_approved(tmp_path, prefix="tamper")
    projection = hd11c.integrate_human_demonstration_learned_capability_retrieval_applicability(
        [source], library_root=library_root
    )
    tampered = deepcopy(projection)
    tampered["runner_invoked"] = True
    with pytest.raises(hd11c.HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError):
        hd11c.validate_human_demonstration_learned_capability_retrieval_applicability_integration(tampered)


def test_hd11c_is_evidence_integration_only_and_product_runtime_does_not_depend_on_hd11c() -> None:
    source_path = ROOT / "automation_studio" / "human_demonstration_learned_capability_retrieval_applicability_integration.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
    assert any("learned_capability_semantic_index" in item for item in imports)
    forbidden_imports = (
        "cognition_semantic_composition_activation",
        "resident_local_control",
        "resident_product_process",
        "runtime_plan",
        "runner",
        "canonical_product_run",
        "capture",
        "input_ownership",
        "model_resource",
    )
    assert not any(any(token in item for token in forbidden_imports) for item in imports)

    product = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    control = (ROOT / "automation_studio" / "resident_local_control.py").read_text(encoding="utf-8")
    activation = (ROOT / "automation_studio" / "cognition_semantic_composition_activation.py").read_text(encoding="utf-8")
    hd11c_name = "human_demonstration_learned_capability_retrieval_applicability_integration"
    assert hd11c_name not in product
    assert hd11c_name not in control
    assert hd11c_name not in activation
    assert "LearnedCapabilitySemanticIndexRepository(" in product
    assert "CognitionSemanticCompositionActivation(" in product
    assert "CONTROL_COGNITION_SEMANTIC_COMPOSITION" in control



def test_hd11c_cli_consumes_hd11b_harness_report_and_writes_standard_latest_report(tmp_path: Path) -> None:
    source, library_root = _chain_from_approved(tmp_path / "chain", prefix="cli-harness")
    hd11b_report = tmp_path / "hd11b_report.json"
    hd11b_report.write_text(
        __import__("json").dumps({
            "schema": "hd11b_human_demonstration_learned_capability_registry_synchronization_harness_v0_1",
            "contract": "fixture",
            "ok": True,
            "library_root": str(library_root),
            "projection": source,
        }),
        encoding="utf-8",
    )
    project_root = tmp_path / "project"
    project_root.mkdir()
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "hd11c_human_demonstration_learned_capability_retrieval_applicability_integration.py"),
            "--project-root",
            str(project_root),
            "--report",
            str(hd11b_report),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    latest = project_root / "runs" / "latest" / "hd11c_learned_capability_retrieval_applicability_integration" / "latest_report.json"
    assert latest.is_file()
    payload = __import__("json").loads(latest.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["summary"]["source_registry_entry_projected_count"] == 1
    assert payload["summary"]["normal_product_retrieval_candidate_eligible_count"] == 1

def test_hd11c_direct_script_entry_bootstraps_project_root_and_help_works() -> None:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "tools/hd11c_human_demonstration_learned_capability_retrieval_applicability_integration.py", "--help"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "SC1/SC2 semantic index" in completed.stdout
    assert "normal SA1 product retrieval/applicability" in completed.stdout
