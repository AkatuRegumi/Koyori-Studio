from __future__ import annotations

import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio import human_demonstration_learned_capability_library_ingestion as hd11a
from automation_studio import human_demonstration_learned_capability_registry_synchronization as hd11b
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import (
    LEARNED_CAPABILITY_REGISTRY_FILENAME,
    LearnedCapabilityRegistryRepository,
    validate_learned_capability_registry_state,
)
from tests.test_hd11a_human_demonstration_learned_capability_library_ingestion import (
    ROOT,
    _approved_hd10e,
    _residual_hd10e,
)


def _library_from_approved(tmp_path: Path, *, prefix: str = "hd11b") -> tuple[dict, Path]:
    source, artifact_root = _approved_hd10e(tmp_path, prefix=prefix)
    library_root = tmp_path / "library"
    projection = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    assert projection["registered_membership_count"] == 1
    return projection, library_root


def test_hd11b_indexes_hd11a_membership_through_existing_registry_without_execution_authority(tmp_path: Path) -> None:
    source, library_root = _library_from_approved(tmp_path, prefix="positive")
    projection = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source], library_root=library_root
    )
    hd11b.validate_human_demonstration_learned_capability_registry_synchronization(projection)
    assert projection["source_membership_indexed_count"] == 1
    assert projection["registry_entry_count"] == 1
    assert projection["registry_mutated"] is True
    assert projection["registry_is_derived_index"] is True
    assert projection["second_registry_created"] is False
    assert projection["runtime_plan_constructed"] is False
    assert projection["runner_invoked"] is False
    assert projection["input_dispatched"] is False
    record = projection["registry_synchronization_records"][0]
    assert record["capability_id"] == "capability.text_echo"
    assert record["registry_entry_present"] is True
    assert record["registry_entry_is_derived"] is True
    assert record["execution_authority_granted"] is False


def test_hd11b_registry_state_is_exactly_bound_to_library_revision_hash_and_artifacts(tmp_path: Path) -> None:
    source, library_root = _library_from_approved(tmp_path, prefix="exact")
    projection = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source], library_root=library_root
    )
    library_state = LearnedBehaviorLibraryRepository(library_root).load().state
    registry_state = validate_learned_capability_registry_state(
        json.loads((library_root / LEARNED_CAPABILITY_REGISTRY_FILENAME).read_text(encoding="utf-8"))
    )
    assert registry_state["source_library_revision"] == library_state["revision"]
    assert registry_state["source_library_state_hash"] == library_state["state_hash"]
    assert projection["source_library_revision"] == library_state["revision"]
    assert projection["source_library_state_hash"] == library_state["state_hash"]
    assert projection["registry_revision"] == registry_state["registry_revision"]
    assert projection["registry_state_hash"] == registry_state["state_hash"]
    lib_entry = library_state["entries"][0]
    reg_entry = registry_state["entries"][0]
    assert reg_entry["content_hash"] == lib_entry["learned_capability_content_hash"]
    assert reg_entry["manifest_relative_path"] == lib_entry["manifest_relative_path"]
    assert reg_entry["manifest_sha256"] == lib_entry["manifest_sha256"]
    assert reg_entry["blueprint_relative_path"] == lib_entry["relative_path"]
    assert reg_entry["blueprint_sha256"] == lib_entry["promoted_asset_sha256"]


def test_hd11b_exact_replay_is_idempotent_and_restart_safe(tmp_path: Path) -> None:
    source, library_root = _library_from_approved(tmp_path, prefix="idempotent")
    first = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source], library_root=library_root
    )
    # New repository/process-equivalent construction on the second call must reuse
    # the exact current derived index rather than rewriting or reauthoring truth.
    second = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source], library_root=library_root
    )
    assert first["registry_mutated"] is True
    assert second["registry_mutated"] is False
    assert second["registry_idempotent"] is True
    assert first["registry_revision"] == second["registry_revision"]
    assert first["registry_state_hash"] == second["registry_state_hash"]
    assert first["registry_file_sha256_after"] == second["registry_file_sha256_after"]


def test_hd11b_corrupted_derived_registry_is_rebuilt_from_unchanged_library_truth(tmp_path: Path) -> None:
    source, library_root = _library_from_approved(tmp_path, prefix="corrupt-registry")
    first = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source], library_root=library_root
    )
    library_before = deepcopy(LearnedBehaviorLibraryRepository(library_root).load().state)
    registry_path = library_root / LEARNED_CAPABILITY_REGISTRY_FILENAME
    registry_path.write_text('{"broken": true}', encoding="utf-8")
    repaired = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source], library_root=library_root
    )
    assert repaired["registry_corrupted_before"] is True
    assert repaired["registry_rebuilt_from_corruption"] is True
    assert repaired["registry_mutated"] is True
    assert repaired["registry_revision"] == first["registry_revision"]
    assert repaired["registry_state_hash"] == first["registry_state_hash"]
    assert LearnedBehaviorLibraryRepository(library_root).load().state == library_before


def test_hd11b_tampered_library_manifest_fails_closed_in_existing_registry_sync(tmp_path: Path) -> None:
    source, library_root = _library_from_approved(tmp_path, prefix="tamper-manifest")
    library_state = LearnedBehaviorLibraryRepository(library_root).load().state
    manifest_path = library_root / library_state["entries"][0]["manifest_relative_path"]
    manifest_path.write_bytes(manifest_path.read_bytes() + b"\n")
    with pytest.raises(
        hd11b.HumanDemonstrationLearnedCapabilityRegistrySynchronizationError,
        match="LEARNED_CAPABILITY_REGISTRY_MANIFEST_HASH_MISMATCH",
    ):
        hd11b.synchronize_human_demonstration_learned_capability_registry(
            [source], library_root=library_root
        )


def test_hd11b_tampered_library_blueprint_fails_closed_in_existing_registry_sync(tmp_path: Path) -> None:
    source, library_root = _library_from_approved(tmp_path, prefix="tamper-blueprint")
    library_state = LearnedBehaviorLibraryRepository(library_root).load().state
    blueprint_path = library_root / library_state["entries"][0]["relative_path"]
    blueprint_path.write_bytes(blueprint_path.read_bytes() + b"\n")
    with pytest.raises(
        hd11b.HumanDemonstrationLearnedCapabilityRegistrySynchronizationError,
        match="LEARNED_CAPABILITY_REGISTRY_BLUEPRINT_HASH_MISMATCH",
    ):
        hd11b.synchronize_human_demonstration_learned_capability_registry(
            [source], library_root=library_root
        )


def test_hd11b_residual_lineage_propagates_without_fabricating_registry_entry(tmp_path: Path) -> None:
    hd10e_source, artifact_root = _residual_hd10e(tmp_path)
    library_root = tmp_path / "library"
    source = hd11a.ingest_human_demonstration_learned_capability_library_membership(
        [hd10e_source], project_root=ROOT, artifact_roots=[artifact_root], library_root=library_root
    )
    assert source["registered_membership_count"] == 0
    assert source["library_ingestion_residual_count"] == 1
    projection = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source], library_root=library_root
    )
    assert projection["source_membership_indexed_count"] == 0
    assert projection["registry_entry_count"] == 0
    assert projection["registry_synchronization_residual_count"] == 1
    residual = projection["registry_synchronization_residuals"][0]
    assert residual["registry_entry_fabricated"] is False
    assert residual["execution_authority_granted"] is False


def test_hd11b_existing_registry_repository_can_query_synchronized_hd11a_entry(tmp_path: Path) -> None:
    source, library_root = _library_from_approved(tmp_path, prefix="query-compatible")
    hd11b.synchronize_human_demonstration_learned_capability_registry([source], library_root=library_root)
    repo = LearnedCapabilityRegistryRepository(
        library_root, library_repository=LearnedBehaviorLibraryRepository(library_root)
    )
    snapshot = repo.snapshot(ensure_current=False)
    assert snapshot["entry_count"] == 1
    assert snapshot["runtime_authority"] is False
    assert snapshot["input_authority"] is False


def test_hd11b_projection_tamper_is_detected(tmp_path: Path) -> None:
    source, library_root = _library_from_approved(tmp_path, prefix="projection-tamper")
    projection = hd11b.synchronize_human_demonstration_learned_capability_registry(
        [source], library_root=library_root
    )
    tampered = deepcopy(projection)
    tampered["runner_invoked"] = True
    with pytest.raises(hd11b.HumanDemonstrationLearnedCapabilityRegistrySynchronizationError):
        hd11b.validate_human_demonstration_learned_capability_registry_synchronization(tampered)


def test_hd11b_source_boundary_uses_existing_library_and_registry_only_not_execution_stack() -> None:
    source_path = ROOT / "automation_studio" / "human_demonstration_learned_capability_registry_synchronization.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
    assert any("learned_behavior_library" in item for item in imports)
    assert any("learned_capability_registry" in item for item in imports)
    forbidden = (
        "runtime_plan",
        "runner",
        "canonical_product_run",
        "capture",
        "input_ownership",
        "model_resource",
        "external_agent",
    )
    assert not any(any(token in item for token in forbidden) for item in imports)


def test_hd11b_direct_script_entry_bootstraps_project_root_and_help_works() -> None:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "tools/hd11b_human_demonstration_learned_capability_registry_synchronization.py", "--help"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "existing LearnedBehaviorLibrary" in completed.stdout
