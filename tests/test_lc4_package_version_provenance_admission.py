from __future__ import annotations

from tests.ic5_fixtures import with_effect_boundary, owned_run

from hashlib import sha256
import json
from pathlib import Path
import time
import zipfile

import pytest

from automation_studio.behavior_learning import BehaviorLearningEvidenceStore
from automation_studio.behavior_promotion import BehaviorPromotionRequest, BehaviorPromotionService
from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator
from automation_studio.blueprint_draft_authoring import BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_manifest import (
    compute_learned_capability_content_hash,
    learned_capability_revision_id,
    load_learned_capability_manifest,
)
from automation_studio.learned_capability_package_admission import (
    LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME,
    LearnedCapabilityAdmissionPolicy,
    LearnedCapabilityAdmissionRepository,
    LearnedCapabilityManualApproval,
    LearnedCapabilityPackageAdmissionService,
    LearnedCapabilityPackageBuilder,
    LearnedCapabilityPackageProvenance,
    compute_learned_capability_package_content_hash,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA


ROOT = Path(__file__).resolve().parents[1]


def _sha(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _catalog_revision() -> str:
    return build_capability_catalog_snapshot(default_registry()).catalog_revision


def _project(message: str, *, proposal_id: str) -> BlueprintV2Project:
    return BlueprintV2Project(
        name="LC4 Package Candidate",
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
                "proposal_id": proposal_id,
                "recipe_id": f"recipe.{proposal_id}",
                "goal_id": f"goal.{proposal_id}",
                "catalog_revision": _catalog_revision(),
                "seed_source_sha256": "sha256:seed-lc4",
            },
            "self_authoring_environment_contract": {
                "schema": SELF_AUTHORING_ENVIRONMENT_SCHEMA,
                "contract_id": f"environment.{proposal_id}",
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
    )


def _receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()


def _register_project(repo: LearnedBehaviorLibraryRepository, work_root: Path, *, token: str, capability_id: str = ""):
    source = work_root / f"{token}.source.blueprint_v2.json"
    save_blueprint_v2(with_effect_boundary(_project(f"lc4 {token}", proposal_id=token)), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        owner, outcome = owned_run(source, f"{token}-run-{index}")
        assert store.observe_terminal_receipt(source, outcome.receipt, application_run_owner=owner).committed is True
    revision_id = store.evidence()[0].behavior_revision_id
    result = BehaviorPromotionService(BehaviorReliabilityEvaluator(store), default_registry()).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=revision_id,
            destination_path=repo.destination_for_revision(revision_id),
            explicit_promotion_requested=True,
            request_id=f"lc4:{token}",
            capability_id=capability_id,
        ),
        current_catalog_revision=_catalog_revision(),
    )
    registration = repo.register_promotion(result)
    assert registration.ok is True
    registry = LearnedCapabilityRegistryRepository(repo.root, library_repository=repo)
    state = registry.synchronize()
    entry = next(item for item in state["entries"] if item["capability_id"] == result.capability_id)
    return result, entry


def _build_package(source_root: Path, entry_key: str, output: Path, *, package_id: str = "package.demo", package_version: str = "1") -> dict:
    return LearnedCapabilityPackageBuilder(source_root).build(
        entry_keys=[entry_key],
        package_id=package_id,
        package_version=package_version,
        provenance=LearnedCapabilityPackageProvenance(
            source_kind="local_export",
            publisher_id="koyori.source",
            source_instance_id="source-instance-1",
            created_at_ms=1_800_000_000_000,
        ),
        output_path=output,
    )


def test_package_identity_separates_logical_version_and_content_and_zip_is_deterministic(tmp_path: Path) -> None:
    source_library = LearnedBehaviorLibraryRepository(tmp_path / "source_library")
    _, entry = _register_project(source_library, tmp_path, token="identity")
    a = _build_package(source_library.root, f"{entry['capability_id']}@{entry['revision']}", tmp_path / "a.zip", package_id="pkg.a", package_version="1")
    b = _build_package(source_library.root, f"{entry['capability_id']}@{entry['revision']}", tmp_path / "b.zip", package_id="pkg.b", package_version="99")
    c = _build_package(source_library.root, f"{entry['capability_id']}@{entry['revision']}", tmp_path / "c.zip", package_id="pkg.a", package_version="1")
    assert a["package"]["package_content_hash"] == b["package"]["package_content_hash"]
    assert a["package"]["package_id"] != b["package"]["package_id"]
    assert a["package"]["package_version"] != b["package"]["package_version"]
    assert a["transport_sha256"] == c["transport_sha256"]


def test_package_inspection_detects_tampering_and_zip_path_traversal_before_admission(tmp_path: Path) -> None:
    source_library = LearnedBehaviorLibraryRepository(tmp_path / "source_library")
    _, entry = _register_project(source_library, tmp_path, token="tamper")
    package_path = tmp_path / "valid.zip"
    built = _build_package(source_library.root, f"{entry['capability_id']}@{entry['revision']}", package_path)

    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(package_path, "r") as src, zipfile.ZipFile(tampered, "w", compression=zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            payload = src.read(info)
            if info.filename != LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME and payload:
                payload = payload[:-1] + bytes([payload[-1] ^ 0x01])
            dst.writestr(info.filename, payload)
    service = LearnedCapabilityPackageAdmissionService(tmp_path / "target_library")
    inspected = service.inspect(tampered)
    assert inspected.ok is False
    assert any("HASH_MISMATCH" in item or "INTEGRITY_FAILED" in item for item in inspected.blocked_reasons)
    assert service.registry_repository.synchronize()["entries"] == []

    traversal = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal, "w") as archive:
        archive.writestr("../evil", b"x")
        archive.writestr(LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME, json.dumps(built["package"]))
    inspected = service.inspect(traversal)
    assert inspected.ok is False
    assert "LEARNED_CAPABILITY_PACKAGE_ZIP_PATH_TRAVERSAL" in inspected.blocked_reasons


def test_manual_admission_preserves_source_provenance_and_projects_approved_local_manifest_into_registry(tmp_path: Path) -> None:
    source_library = LearnedBehaviorLibraryRepository(tmp_path / "source_library")
    source_result, entry = _register_project(source_library, tmp_path, token="manual")
    package_path = tmp_path / "manual.zip"
    built = _build_package(source_library.root, f"{entry['capability_id']}@{entry['revision']}", package_path, package_id="pkg.manual", package_version="7")

    target_root = tmp_path / "target_library"
    service = LearnedCapabilityPackageAdmissionService(target_root)
    inspection = service.inspect(package_path)
    assert inspection.ok is True
    assert inspection.manual_approval_required is True
    pending = service.admit(package_path)
    assert pending.ok is True and pending.admitted is False
    assert pending.error_code == "MANUAL_APPROVAL_REQUIRED"
    assert service.registry_repository.synchronize()["entries"] == []

    package_hash = built["package"]["package_content_hash"]
    admitted = service.admit(
        package_path,
        manual_approval=LearnedCapabilityManualApproval(
            package_content_hash=package_hash,
            approved_by="local-user",
            approved_at_ms=1_800_000_010_000,
        ),
    )
    assert admitted.ok is True and admitted.admitted is True
    assert admitted.decision_mode == "manual"
    assert len(admitted.admitted_entry_keys) == 1
    registry = service.registry_repository.synchronize()
    local_entry = registry["entries"][0]
    assert local_entry["capability_id"] == source_result.capability_id
    assert local_entry["revision"] == source_result.learned_capability_revision
    assert local_entry["content_hash"] == source_result.learned_capability_content_hash
    assert local_entry["admission_state"] == "approved"
    manifest_path = target_root / local_entry["manifest_relative_path"]
    local_manifest = load_learned_capability_manifest(manifest_path)
    assert local_manifest.content_hash == source_result.learned_capability_content_hash
    package_provenance = local_manifest.provenance["package_admission"]
    assert package_provenance["package_id"] == "pkg.manual"
    assert package_provenance["package_version"] == "7"
    assert package_provenance["package_content_hash"] == package_hash
    assert package_provenance["source_package_provenance"]["publisher_id"] == "koyori.source"
    assert package_provenance["approved_by"] == "local-user"
    admission_state = service.admission_repository.snapshot()
    assert admission_state["record_count"] == 1
    assert admission_state["records"][0]["materialized"] is True
    assert admission_state["records"][0]["state"] == "materialized"
    assert service.snapshot()["runtime_authority"] is False

    again = service.admit(
        package_path,
        manual_approval=LearnedCapabilityManualApproval(package_hash, "local-user", 1_800_000_020_000),
    )
    assert again.ok is True and again.admitted is True and again.idempotent is True
    assert service.registry_repository.synchronize()["registry_revision"] == registry["registry_revision"]


def test_trusted_policy_can_admit_without_manual_approval_but_unknown_publisher_cannot(tmp_path: Path) -> None:
    source_library = LearnedBehaviorLibraryRepository(tmp_path / "source_library")
    _, entry = _register_project(source_library, tmp_path, token="trusted")
    package_path = tmp_path / "trusted.zip"
    _build_package(source_library.root, f"{entry['capability_id']}@{entry['revision']}", package_path, package_id="pkg.trusted")
    policy = LearnedCapabilityAdmissionPolicy(
        policy_id="lc4.trusted.fixture",
        trusted_publisher_ids=("koyori.source",),
        allow_trusted_policy_admission=True,
    )
    service = LearnedCapabilityPackageAdmissionService(tmp_path / "target_library")
    inspected = service.inspect(package_path, policy=policy)
    assert inspected.ok is True
    assert inspected.decision_mode == "trusted_policy"
    assert inspected.manual_approval_required is False
    admitted = service.admit(package_path, policy=policy)
    assert admitted.ok is True and admitted.admitted is True
    assert admitted.decision_mode == "trusted_policy"

    manual_only_policy = LearnedCapabilityAdmissionPolicy(
        policy_id="lc4.untrusted.fixture",
        trusted_publisher_ids=("someone.else",),
        allow_trusted_policy_admission=True,
    )
    other = LearnedCapabilityPackageAdmissionService(tmp_path / "target_library_2")
    assert other.inspect(package_path, policy=manual_only_policy).manual_approval_required is True
    pending = other.admit(package_path, policy=manual_only_policy)
    assert pending.error_code == "MANUAL_APPROVAL_REQUIRED"


def test_missing_required_dependency_blocks_before_local_library_membership(tmp_path: Path) -> None:
    source_library = LearnedBehaviorLibraryRepository(tmp_path / "source_library")
    result, entry = _register_project(source_library, tmp_path, token="dependency")
    valid_path = tmp_path / "dependency_valid.zip"
    _build_package(source_library.root, f"{entry['capability_id']}@{entry['revision']}", valid_path)

    with zipfile.ZipFile(valid_path, "r") as src:
        descriptor = json.loads(src.read(LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME).decode("utf-8"))
        cap = descriptor["capabilities"][0]
        manifest_name = f"objects/sha256/{cap['manifest_object_hash'].split(':', 1)[1][:2]}/{cap['manifest_object_hash'].split(':', 1)[1]}"
        blueprint_name = f"objects/sha256/{cap['blueprint_object_hash'].split(':', 1)[1][:2]}/{cap['blueprint_object_hash'].split(':', 1)[1]}"
        manifest = json.loads(src.read(manifest_name).decode("utf-8"))
        blueprint_bytes = src.read(blueprint_name)

    manifest["dependency_refs"] = [{"ref_id": "missing.capability", "revision_or_hash": "", "required": True}]
    manifest["content_hash"] = compute_learned_capability_content_hash(manifest)
    manifest["revision"] = learned_capability_revision_id(
        capability_id=manifest["capability_id"],
        behavior_revision_id=manifest["provenance"]["behavior_revision_id"],
        content_hash=manifest["content_hash"],
    )
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    manifest_hash = _sha(manifest_bytes)
    cap["revision"] = manifest["revision"]
    cap["content_hash"] = manifest["content_hash"]
    cap["manifest_object_hash"] = manifest_hash
    descriptor["package_content_hash"] = compute_learned_capability_package_content_hash(descriptor)
    descriptor_bytes = (json.dumps(descriptor, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    broken_path = tmp_path / "dependency_missing.zip"
    new_manifest_name = f"objects/sha256/{manifest_hash.split(':', 1)[1][:2]}/{manifest_hash.split(':', 1)[1]}"
    with zipfile.ZipFile(broken_path, "w", compression=zipfile.ZIP_DEFLATED) as dst:
        dst.writestr(LEARNED_CAPABILITY_PACKAGE_DESCRIPTOR_NAME, descriptor_bytes)
        dst.writestr(new_manifest_name, manifest_bytes)
        dst.writestr(blueprint_name, blueprint_bytes)

    service = LearnedCapabilityPackageAdmissionService(tmp_path / "target_library")
    inspection = service.inspect(broken_path)
    assert inspection.ok is False
    assert any(item.startswith("DEPENDENCY_MISSING_REQUIRED") for item in inspection.blocked_reasons)
    approval = LearnedCapabilityManualApproval(descriptor["package_content_hash"], "local-user", 1_800_000_030_000)
    blocked = service.admit(broken_path, manual_approval=approval)
    assert blocked.ok is False and blocked.admitted is False
    assert service.registry_repository.synchronize()["entries"] == []


def test_admission_repository_rejects_same_package_version_with_different_content_hash(tmp_path: Path) -> None:
    repo = LearnedCapabilityAdmissionRepository(tmp_path)
    base = {
        "schema": "learned_capability_admission_record_v0_1",
        "admission_record_id": "record.a",
        "package_id": "pkg.same",
        "package_version": "1",
        "package_content_hash": "sha256:" + "1" * 64,
        "transport_sha256": "sha256:" + "2" * 64,
        "descriptor_sha256": "sha256:" + "3" * 64,
        "policy_id": "policy",
        "decision_mode": "manual",
        "approved_by": "user",
        "approved_at_ms": 1,
        "state": "approved",
        "materialized": False,
        "library_revision": 0,
        "registry_revision": "",
        "entry_keys": ["cap@r1"],
        "source_provenance": {"schema": "learned_capability_package_provenance_v0_1"},
    }
    repo.upsert(base)
    conflicting = dict(base)
    conflicting["admission_record_id"] = "record.b"
    conflicting["package_content_hash"] = "sha256:" + "4" * 64
    with pytest.raises(Exception, match="PACKAGE_VERSION_CONTENT_CONFLICT"):
        repo.upsert(conflicting)


def test_lc4_modules_do_not_import_execution_strategy_memory_mcp_or_network_authority() -> None:
    text = (ROOT / "automation_studio/learned_capability_package_admission.py").read_text(encoding="utf-8")
    forbidden = (
        "from automation_studio.runtime_plan.runner",
        "import automation_studio.runtime_plan.runner",
        "from automation_studio.canonical_application_run_service",
        "from automation_studio.canonical_product_run_service",
        "from automation_studio.strategy_memory",
        "import automation_studio.strategy_memory",
        "from automation_studio.external_agent",
        "from automation_studio.resident_local_control",
        "import requests",
        "from urllib",
        "import socket",
    )
    assert all(token not in text for token in forbidden)
