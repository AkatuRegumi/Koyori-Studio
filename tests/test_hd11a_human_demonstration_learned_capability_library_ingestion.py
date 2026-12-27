from __future__ import annotations

import ast
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio import human_demonstration_capability_candidate_admission_materialization as hd10e
from automation_studio import human_demonstration_capability_candidate_evidence_binding as hd10d
from automation_studio import human_demonstration_learned_capability_library_ingestion as hd11a
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_manifest import load_learned_capability_manifest
from automation_studio.learned_capability_registry import (
    LEARNED_CAPABILITY_REGISTRY_FILENAME,
    LearnedCapabilityRegistryRepository,
)
from tests.test_hd10e_human_demonstration_capability_candidate_admission_materialization import (
    ROOT,
    _decision,
    _ready_source,
)


def _approved_hd10e(tmp_path: Path, *, prefix: str = "hd11a") -> tuple[dict, Path]:
    source = _ready_source(prefix=prefix)
    artifact_root = tmp_path / "hd10e_artifacts"
    projection = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], [_decision(source, suffix=prefix)], project_root=ROOT, artifact_root=artifact_root
    )
    assert projection["admitted_candidate_count"] == 1
    assert projection["materialized_manifest_count"] == 1
    return projection, artifact_root


def _residual_hd10e(tmp_path: Path) -> tuple[dict, Path]:
    source = _ready_source(prefix="hd11a.residual")
    source = deepcopy(source)
    source["capability_candidate_verified_evidence_bindings"] = []
    source["capability_candidate_verified_evidence_binding_count"] = 0
    source["evidence_scope_complete_count"] = 0
    source["admission_ready_count"] = 0
    source["capability_candidate_verified_evidence_binding_residuals"] = [
        {
            "schema": hd10d.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_RESIDUAL_SCHEMA,
            "contract": hd10d.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
            "capability_candidate_verified_evidence_binding_residual_id": "hd10d.residual.hd11a.fixture",
            "residual_kind": "propagated_hd10c_non_resolution_residual",
            "source_hd10c_projection_hash": source["source_hd10c_projections"][0]["projection_hash"],
            "source_hd10c_residual_id": "hd10c.residual.hd11a.fixture",
            "verified_evidence_binding_formed": False,
            "capability_candidate_admitted": False,
            "learned_capability_manifest_materialized": False,
            "registry_mutated": False,
        }
    ]
    source["capability_candidate_verified_evidence_binding_residual_count"] = 1
    without_hash = deepcopy(source)
    without_hash.pop("projection_hash")
    source["projection_hash"] = hd10d._sha256(without_hash)
    hd10d.validate_human_demonstration_capability_candidate_verified_evidence_binding(source)
    artifact_root = tmp_path / "hd10e_residual"
    projection = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], project_root=ROOT, artifact_root=artifact_root
    )
    assert projection["capability_candidate_admission_record_count"] == 0
    assert projection["capability_candidate_admission_manifest_residual_count"] == 1
    return projection, artifact_root


def test_hd11a_approved_manifest_enters_existing_library_without_registry_sync_or_blueprint_authorship(tmp_path: Path) -> None:
    source, artifact_root = _approved_hd10e(tmp_path, prefix="positive")
    library_root = tmp_path / "library"
    projection = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    hd11a.validate_human_demonstration_learned_capability_library_ingestion(projection)
    assert projection["registered_membership_count"] == 1
    assert projection["library_membership_mutated"] is True
    assert projection["library_revision_before"] == 0
    assert projection["library_revision_after"] == 1
    assert projection["registry_synchronized"] is False
    assert projection["registry_mutated"] is False
    assert projection["blueprint_authored"] is False
    assert not (library_root / LEARNED_CAPABILITY_REGISTRY_FILENAME).exists()

    entry = LearnedBehaviorLibraryRepository(library_root).load().state["entries"][0]
    assert entry["origin_kind"] == "human_demonstration_candidate_admission"
    assert entry["membership_revision_id"].startswith("library.membership.")
    assert entry["behavior_revision_id"] == entry["membership_revision_id"]
    assert entry["promotion_policy_id"] == ""
    blueprint = library_root / entry["relative_path"]
    manifest_path = library_root / entry["manifest_relative_path"]
    manifest = load_learned_capability_manifest(manifest_path)
    assert manifest.capability_id == "capability.text_echo"
    assert manifest.admission_state == "approved"
    assert "behavior_promotion" not in deepcopy(__import__("automation_studio.blueprint_v2", fromlist=["load_blueprint_v2"]).load_blueprint_v2(blueprint).meta)


def test_hd11a_exact_membership_replay_is_idempotent_and_does_not_advance_library_revision(tmp_path: Path) -> None:
    source, artifact_root = _approved_hd10e(tmp_path, prefix="idempotent")
    library_root = tmp_path / "library"
    first = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    second = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    assert first["library_membership_mutated"] is True
    assert second["library_membership_mutated"] is False
    assert second["library_membership_idempotent"] is True
    assert second["library_revision_before"] == 1
    assert second["library_revision_after"] == 1
    record = second["library_membership_records"][0]
    assert record["staged_blueprint_existing_exact_artifact_reused"] is True
    assert record["staged_manifest_existing_exact_artifact_reused"] is True


def test_hd11a_tampered_hd10e_manifest_bytes_fail_closed_before_membership(tmp_path: Path) -> None:
    source, artifact_root = _approved_hd10e(tmp_path, prefix="tamper")
    record = source["capability_candidate_admission_records"][0]
    manifest_path = artifact_root / record["learned_capability_manifest_locator"]
    manifest_path.write_bytes(manifest_path.read_bytes() + b"\n")
    library_root = tmp_path / "library"
    with pytest.raises(hd11a.HumanDemonstrationLearnedCapabilityLibraryIngestionError, match="HD11A_SOURCE_MANIFEST_HASH_MISMATCH"):
        hd11a.ingest_human_demonstration_learned_capability_library_membership(
            [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
        )
    assert not (library_root / "learned_behavior_library_v1.json").exists()


def test_hd11a_conflicting_preexisting_library_stage_path_fails_closed(tmp_path: Path) -> None:
    source, artifact_root = _approved_hd10e(tmp_path, prefix="conflict")
    record = source["capability_candidate_admission_records"][0]
    manifest = load_learned_capability_manifest(artifact_root / record["learned_capability_manifest_locator"])
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    destination = library.destination_for_capability_revision(manifest.capability_id, manifest.revision)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("conflict", encoding="utf-8")
    with pytest.raises(hd11a.HumanDemonstrationLearnedCapabilityLibraryIngestionError, match="HD11A_LIBRARY_STAGE_PATH_CONFLICT"):
        hd11a.ingest_human_demonstration_learned_capability_library_membership(
            [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library.root
        )


def test_hd11a_pending_source_record_is_not_ingested_and_does_not_touch_library(tmp_path: Path) -> None:
    ready = _ready_source(prefix="pending")
    artifact_root = tmp_path / "hd10e_pending"
    source = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [ready], project_root=ROOT, artifact_root=artifact_root
    )
    assert source["pending_decision_count"] == 1
    library_root = tmp_path / "library"
    projection = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    assert projection["registered_membership_count"] == 0
    assert projection["non_ingested_source_record_count"] == 1
    assert projection["library_membership_mutated"] is False
    assert not library_root.exists()


def test_hd11a_propagates_hd10e_residual_without_fabricating_library_membership(tmp_path: Path) -> None:
    source, artifact_root = _residual_hd10e(tmp_path)
    library_root = tmp_path / "library"
    projection = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    assert projection["registered_membership_count"] == 0
    assert projection["library_membership_record_count"] == 0
    assert projection["library_ingestion_residual_count"] == 1
    assert projection["library_ingestion_residuals"][0]["library_membership_registered"] is False
    assert projection["registry_mutated"] is False
    assert not library_root.exists()


def test_hd11a_result_is_compatible_with_existing_registry_but_does_not_synchronize_it_itself(tmp_path: Path) -> None:
    source, artifact_root = _approved_hd10e(tmp_path, prefix="registrycompat")
    library_root = tmp_path / "library"
    projection = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    assert projection["registry_synchronized"] is False
    assert not (library_root / LEARNED_CAPABILITY_REGISTRY_FILENAME).exists()
    registry = LearnedCapabilityRegistryRepository(
        library_root, library_repository=LearnedBehaviorLibraryRepository(library_root)
    )
    state = registry.synchronize()
    assert len(state["entries"]) == 1
    assert state["entries"][0]["capability_id"] == "capability.text_echo"


def test_hd11a_projection_tamper_is_detected(tmp_path: Path) -> None:
    source, artifact_root = _approved_hd10e(tmp_path, prefix="projectiontamper")
    projection = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=tmp_path / "library"
    )
    tampered = deepcopy(projection)
    tampered["registry_mutated"] = True
    with pytest.raises(hd11a.HumanDemonstrationLearnedCapabilityLibraryIngestionError):
        hd11a.validate_human_demonstration_learned_capability_library_ingestion(tampered)


def test_hd11a_source_boundary_imports_library_but_not_registry_runner_capture_input_or_model_authority() -> None:
    source_path = ROOT / "automation_studio" / "human_demonstration_learned_capability_library_ingestion.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imports: list[str] = []
    calls: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                calls.append(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                calls.append(node.func.attr)
    assert any("learned_behavior_library" in item for item in imports)
    assert not any("learned_capability_registry" in item for item in imports)
    forbidden_calls = {"synchronize", "compile_blueprint", "build_runtime_plan", "run", "dispatch", "capture", "infer"}
    assert forbidden_calls.isdisjoint(calls)


def test_hd11a_direct_script_entry_bootstraps_project_root_and_help_works() -> None:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "tools/hd11a_human_demonstration_learned_capability_library_ingestion.py", "--help"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "HD11A approved HD10E LC1 Manifest" in completed.stdout


def test_hd11a_library_destination_is_deterministic_and_capability_revision_scoped(tmp_path: Path) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    first = library.destination_for_capability_revision("capability.a", "revision.1")
    again = library.destination_for_capability_revision("capability.a", "revision.1")
    second = library.destination_for_capability_revision("capability.a", "revision.2")
    other = library.destination_for_capability_revision("capability.b", "revision.1")
    assert first == again
    assert len({first, second, other}) == 3
