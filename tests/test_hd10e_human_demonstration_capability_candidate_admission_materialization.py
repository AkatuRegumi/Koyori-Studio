from __future__ import annotations

import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio import human_demonstration_capability_candidate_admission_materialization as hd10e
from automation_studio import human_demonstration_capability_candidate_evidence_binding as hd10d
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    load_learned_capability_manifest,
    validate_manifest_blueprint_integrity,
)
from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import (
    ROOT,
    _executable_ref,
    _grounded_source,
    _product_packet,
    _review_packet,
    _run,
)


def _ready_source(*, prefix: str = "hd10e") -> dict:
    source = _grounded_source(prefix=prefix)
    product = _product_packet(
        source,
        runs=[_run(f"run.{prefix}.a"), _run(f"run.{prefix}.b", offset=500)],
        executable_ref=_executable_ref(),
        suffix=f"{prefix}.product",
    )
    review = _review_packet(source, suffix=f"{prefix}.review")
    projection = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [source], [product, review], blueprint_root=ROOT
    )
    assert projection["admission_ready_count"] == 1
    return projection


def _binding(source: dict) -> dict:
    return source["capability_candidate_verified_evidence_bindings"][0]


def _decision(
    source: dict,
    *,
    decision: str = "approve",
    authority_kind: str = "explicit_human_approval",
    suffix: str = "human",
) -> dict:
    payload = {
        "schema": hd10e.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA,
        "contract": hd10e.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_CONTRACT,
        "source_hd10d_projection_hash": source["projection_hash"],
        "source_capability_candidate_verified_evidence_binding_id": _binding(source)[
            "capability_candidate_verified_evidence_binding_id"
        ],
        "decision": decision,
        "authority_kind": authority_kind,
        "authority_reference": f"authority.{suffix}",
        "decided_at_ms": 1_800_000_123_000,
        "evidence_refs": [f"evidence:admission:{suffix}"],
    }
    if authority_kind == "approved_project_policy":
        payload["policy_id"] = "candidate.admission.policy.test"
        payload["policy_revision_or_hash"] = "sha256:" + "a" * 64
    return payload


def test_hd10e_readiness_without_explicit_decision_never_self_promotes(tmp_path: Path) -> None:
    source = _ready_source(prefix="pending")
    projection = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], project_root=ROOT, artifact_root=tmp_path / "artifacts"
    )
    hd10e.validate_human_demonstration_capability_candidate_admission_materialization(projection)
    record = projection["capability_candidate_admission_records"][0]
    assert record["source_admission_ready"] is True
    assert record["manual_or_policy_admission_decision_performed"] is False
    assert record["capability_candidate_admitted"] is False
    assert record["learned_capability_manifest_materialized"] is False
    assert record["admission_status"] == "pending_explicit_admission_decision"
    assert projection["admitted_candidate_count"] == 0
    assert list((tmp_path / "artifacts" / "manifests").glob("*")) == [] if (tmp_path / "artifacts" / "manifests").exists() else True


def test_hd10e_explicit_human_approval_materializes_exact_lc1_manifest_only(tmp_path: Path) -> None:
    source = _ready_source(prefix="approve")
    decision = _decision(source)
    artifact_root = tmp_path / "artifacts"
    projection = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], [decision], project_root=ROOT, artifact_root=artifact_root
    )
    hd10e.validate_human_demonstration_capability_candidate_admission_materialization(projection)
    record = projection["capability_candidate_admission_records"][0]
    assert record["capability_candidate_admitted"] is True
    assert record["learned_capability_manifest_materialized"] is True
    assert projection["admitted_candidate_count"] == 1
    assert projection["materialized_manifest_count"] == 1
    assert projection["library_membership_mutated"] is False
    assert projection["registry_mutated"] is False
    manifest_path = artifact_root / record["learned_capability_manifest_locator"]
    manifest = load_learned_capability_manifest(manifest_path)
    assert manifest.schema == LEARNED_CAPABILITY_MANIFEST_SCHEMA
    assert manifest.admission_state == "approved"
    assert manifest.capability_id == "capability.text_echo"
    assert manifest.content_hash == record["learned_capability_manifest_content_hash"]
    assert manifest.revision == record["learned_capability_revision"]
    validate_manifest_blueprint_integrity(manifest, ROOT / manifest.executable_blueprint_ref.relative_locator)
    assert manifest.provenance["admission"]["authority_kind"] == "explicit_human_approval"
    assert manifest.provenance["source_hd10d_binding_id"] == _binding(source)[
        "capability_candidate_verified_evidence_binding_id"
    ]


def test_hd10e_explicit_rejection_records_decision_without_manifest(tmp_path: Path) -> None:
    source = _ready_source(prefix="reject")
    projection = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], [_decision(source, decision="reject", suffix="reject")],
        project_root=ROOT,
        artifact_root=tmp_path / "artifacts",
    )
    record = projection["capability_candidate_admission_records"][0]
    assert record["manual_or_policy_admission_decision_performed"] is True
    assert record["admission_status"] == "explicitly_rejected"
    assert record["capability_candidate_admitted"] is False
    assert record["learned_capability_manifest_materialized"] is False
    assert projection["rejected_candidate_count"] == 1


def test_hd10e_approval_of_not_ready_binding_fails_closed(tmp_path: Path) -> None:
    grounded = _grounded_source(prefix="notready")
    not_ready = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [grounded], blueprint_root=ROOT
    )
    assert not_ready["admission_ready_count"] == 0
    with pytest.raises(
        hd10e.HumanDemonstrationCapabilityCandidateAdmissionMaterializationError,
        match="HD10E_APPROVAL_REQUIRES_ADMISSION_READY_VERIFIED_BINDING",
    ):
        hd10e.admit_and_materialize_human_demonstration_capability_candidates(
            [not_ready], [_decision(not_ready)], project_root=ROOT, artifact_root=tmp_path / "artifacts"
        )


def test_hd10e_approved_project_policy_requires_explicit_policy_identity(tmp_path: Path) -> None:
    source = _ready_source(prefix="policy")
    good = _decision(source, authority_kind="approved_project_policy", suffix="policy")
    projection = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], [good], project_root=ROOT, artifact_root=tmp_path / "good"
    )
    assert projection["admitted_candidate_count"] == 1
    manifest = projection["capability_candidate_admission_records"][0]["learned_capability_manifest"]
    assert manifest["provenance"]["admission"]["policy_id"] == "candidate.admission.policy.test"

    bad = deepcopy(good)
    bad.pop("policy_id")
    with pytest.raises(
        hd10e.HumanDemonstrationCapabilityCandidateAdmissionMaterializationError,
        match="HD10E_APPROVED_PROJECT_POLICY_IDENTITY_REQUIRED",
    ):
        hd10e.validate_human_demonstration_capability_candidate_admission_decision(bad)


def test_hd10e_human_approval_cannot_smuggle_project_policy_identity() -> None:
    source = _ready_source(prefix="humanpolicy")
    bad = _decision(source)
    bad["policy_id"] = "unexpected.policy"
    bad["policy_revision_or_hash"] = "sha256:" + "b" * 64
    with pytest.raises(
        hd10e.HumanDemonstrationCapabilityCandidateAdmissionMaterializationError,
        match="HD10E_HUMAN_APPROVAL_CANNOT_CARRY_POLICY_IDENTITY",
    ):
        hd10e.validate_human_demonstration_capability_candidate_admission_decision(bad)


def test_hd10e_source_bound_decision_cannot_target_unknown_binding(tmp_path: Path) -> None:
    source = _ready_source(prefix="unknown")
    bad = _decision(source)
    bad["source_capability_candidate_verified_evidence_binding_id"] = "hd10d.binding.missing"
    with pytest.raises(
        hd10e.HumanDemonstrationCapabilityCandidateAdmissionMaterializationError,
        match="HD10E_ADMISSION_DECISION_SOURCE_BINDING_NOT_FOUND",
    ):
        hd10e.admit_and_materialize_human_demonstration_capability_candidates(
            [source], [bad], project_root=ROOT, artifact_root=tmp_path / "artifacts"
        )


def test_hd10e_multiple_decisions_for_same_binding_fail_closed(tmp_path: Path) -> None:
    source = _ready_source(prefix="conflict")
    approve = _decision(source, suffix="a")
    reject = _decision(source, decision="reject", suffix="b")
    with pytest.raises(
        hd10e.HumanDemonstrationCapabilityCandidateAdmissionMaterializationError,
        match="HD10E_MULTIPLE_ADMISSION_DECISIONS_FOR_BINDING",
    ):
        hd10e.admit_and_materialize_human_demonstration_capability_candidates(
            [source], [approve, reject], project_root=ROOT, artifact_root=tmp_path / "artifacts"
        )


def test_hd10e_projection_identity_is_artifact_root_independent_and_existing_exact_manifest_is_idempotent(tmp_path: Path) -> None:
    source = _ready_source(prefix="deterministic")
    decision = _decision(source, suffix="deterministic")
    first = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], [decision], project_root=ROOT, artifact_root=tmp_path / "a"
    )
    second = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], [decision], project_root=ROOT, artifact_root=tmp_path / "b"
    )
    assert first == second

    again = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], [decision], project_root=ROOT, artifact_root=tmp_path / "a"
    )
    assert again["projection_hash"] != first["projection_hash"]
    record = again["capability_candidate_admission_records"][0]
    assert record["manifest_existing_exact_artifact_reused"] is True


def test_hd10e_preexisting_manifest_conflict_fails_closed(tmp_path: Path) -> None:
    source = _ready_source(prefix="preexisting")
    decision = _decision(source, suffix="preexisting")
    artifact_root = tmp_path / "artifacts"
    first = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], [decision], project_root=ROOT, artifact_root=artifact_root
    )
    record = first["capability_candidate_admission_records"][0]
    path = artifact_root / record["learned_capability_manifest_locator"]
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["provenance"]["admission"]["note"] = "tampered"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with pytest.raises(Exception):
        hd10e.admit_and_materialize_human_demonstration_capability_candidates(
            [source], [decision], project_root=ROOT, artifact_root=artifact_root
        )


def test_hd10e_propagates_hd10d_residuals_without_candidate_or_manifest(tmp_path: Path) -> None:
    source = _ready_source(prefix="residual")
    source = deepcopy(source)
    source["capability_candidate_verified_evidence_bindings"] = []
    source["capability_candidate_verified_evidence_binding_count"] = 0
    source["evidence_scope_complete_count"] = 0
    source["admission_ready_count"] = 0
    source["capability_candidate_verified_evidence_binding_residuals"] = [
        {
            "schema": hd10d.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_RESIDUAL_SCHEMA,
            "contract": hd10d.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
            "capability_candidate_verified_evidence_binding_residual_id": "hd10d.residual.fixture",
            "residual_kind": "propagated_hd10c_non_resolution_residual",
            "source_hd10c_projection_hash": source["source_hd10c_projections"][0]["projection_hash"],
            "source_hd10c_residual_id": "hd10c.residual.fixture",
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
    projection = hd10e.admit_and_materialize_human_demonstration_capability_candidates(
        [source], project_root=ROOT, artifact_root=tmp_path / "artifacts"
    )
    assert projection["capability_candidate_admission_record_count"] == 0
    assert projection["capability_candidate_admission_manifest_residual_count"] == 1
    residual = projection["capability_candidate_admission_manifest_residuals"][0]
    assert residual["capability_candidate_admitted"] is False
    assert residual["learned_capability_manifest_materialized"] is False
    assert residual["registry_mutated"] is False


def test_hd10e_source_boundary_has_no_registry_library_runner_capture_input_or_model_authority() -> None:
    source_path = ROOT / "automation_studio" / "human_demonstration_capability_candidate_admission_materialization.py"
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
    assert not any("learned_capability_registry" in item for item in imports)
    assert not any("learned_behavior_library" in item for item in imports)
    forbidden_calls = {
        "synchronize",
        "register_promotion",
        "compile_blueprint",
        "build_runtime_plan",
        "run",
        "dispatch",
        "capture",
        "infer",
    }
    assert forbidden_calls.isdisjoint(calls)

def test_hd10e_direct_script_entry_bootstraps_project_root_and_help_works() -> None:
    root = Path(hd10e.__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [
            sys.executable,
            "tools/hd10e_human_demonstration_capability_candidate_admission_materialization.py",
            "--help",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Koyori HD10E explicit CapabilityCandidate admission" in completed.stdout
    assert "LC1 manifest" in completed.stdout

