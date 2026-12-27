from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import importlib.util
from pathlib import Path
import shutil

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2SubBlueprintRef,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.guided_teaching_learned_capability_semantic_reuse import (
    canonicalize_guided_teaching_learned_capability_semantics,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_dependency_closure import load_dependency_closure_manifest
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryError,
    LearnedCapabilityRegistryRepository,
    infer_registry_repository_for_asset_paths,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.reviewed_learned_capability_admission import (
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
    ReviewedLearnedCapabilityAdmissionError,
    ReviewedLearnedCapabilityAdmissionService,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan


ROOT = Path(__file__).resolve().parents[1]
_FIXTURE_PATH = ROOT / "tests" / "test_v4_412_0_gtl6_source_neutral_learned_capability_reviewed_admission.py"
_spec = importlib.util.spec_from_file_location("v4418_ic5_gtl6_fixture", _FIXTURE_PATH)
assert _spec is not None and _spec.loader is not None
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _direct_admission(blueprint_path: Path, result: dict, library: LearnedBehaviorLibraryRepository) -> tuple[dict, object]:
    # Dependencies are part of the executable identity. Verify the final bytes,
    # then obtain an approval from the existing review owner.
    from tests.ic5_fixtures import owned_run, action_facts
    owner, outcome = owned_run(blueprint_path, "ic5.portability." + _sha(blueprint_path)[7:23])
    assert outcome.receipt.ok
    action = action_facts(owner, outcome, session_id=result["action_evidence"]["session_id"],
        contract=result["postcondition"]["verification_contract"], postcondition_template=result["postcondition"])
    verified = deepcopy(result)
    verified.update(run=action["run"], postcondition=action["postcondition"],
        result_ref=action["result_ref"], action_evidence=action["registered_action_evidence"])
    source = _fixture._record(blueprint_path, verified)
    projection = _fixture.GuidedTeachingVerifiedFeedbackConsumerProjectionService(
        recent_feedback=lambda _limit: {"repository_revision": 1, "records": [deepcopy(source)]})
    review = _fixture.GuidedTeachingVerifiedFeedbackCandidateReviewService(
        projection_service=projection, repository_root=library.root.parent / "review", now_ms=lambda: 1000)
    approved = _fixture._approve(review)
    from automation_studio.guided_teaching_reviewed_learned_capability_dispatch import _guided_teaching_source
    reviewed_source = _guided_teaching_source(source)
    result = verified
    project = load_blueprint_v2(blueprint_path)
    export = project.project_capability_exports[0]
    semantics = deepcopy(
        export.metadata["source_authoring_provenance"]["capability_semantics"]
    )
    admission = {
        "schema": REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
        "contract": REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
        "source_kind": "guided_teaching_verified_feedback",
        "feedback_id": _fixture._FEEDBACK_ID,
        "source_subject_id": _fixture._CANDIDATE_ID,
        "source_subject_hash": approved["source_binding_hash"],
        "source_refs": ["verification:ic5", "receipt:ic5"],
        "review_id": approved["review_id"],
        "review_revision": approved["review_revision"],
        "review_decided_at_ms": 1000,
        "capability_id": export.capability_id,
        "blueprint_path": str(blueprint_path),
        "blueprint_sha256": _sha(blueprint_path),
        "run_ref": result["run"]["run_id"],
        "semantic_contract": reviewed_source["semantic_contract"],
        "human_review_approved": True,
        "verified_terminal_success": True,
        "semantic_effect_verified": True,
        "source_neutral": True,
        "source_blueprint_mutated": False,
        "hd12c_human_demonstration_relabelled": False,
        "source_specific_hd12c_route_reused": False,
        "automatic_promotion_requested": False,
    }
    return admission, review


def _add_model_dependency(blueprint_path: Path, *, payload: bytes = b"ic5-model-artifact") -> Path:
    artifact = blueprint_path.parent / "models" / "probe.pt"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(payload)
    project = load_blueprint_v2(blueprint_path)
    project.resources.append(
        BlueprintV2Resource(
            id="model_metadata:ic5_probe",
            resource_type="model_resource",
            value={
                "schema": "model_resource_metadata_v0_1",
                "model_resource_id": "model_resource:ic5_probe",
                "model_role": "verification_probe",
                "scope": {"project_id": "ic5"},
                "approval_status": "approved",
                "approval_source": "saved_explicit_metadata",
                "resource_revision": "rev-ic5-0001",
                "compatible_observer_types": ["yolo_detect"],
                "artifact_descriptor": {
                    "kind": "yolo_local_artifact_v0_1",
                    "path": "models/probe.pt",
                    "sha256": sha256(payload).hexdigest(),
                    "backend_id": "ultralytics",
                    "device": "cpu",
                },
            },
        )
    )
    save_blueprint_v2(project, blueprint_path)
    return artifact


def _add_subblueprint_dependency(blueprint_path: Path) -> Path:
    child = blueprint_path.parent / "modules" / "child.blueprint_v2.json"
    child.parent.mkdir(parents=True, exist_ok=True)
    save_blueprint_v2(BlueprintV2Project(name="ic5-child", entry_node=""), child)
    project = load_blueprint_v2(blueprint_path)
    project.subblueprints.append(
        BlueprintV2SubBlueprintRef(
            id="ic5_child",
            path="modules/child.blueprint_v2.json",
            alias="ic5 child",
            enabled=True,
        )
    )
    save_blueprint_v2(project, blueprint_path)
    return child


def test_ic5_model_dependency_is_exactly_bundled_and_survives_original_source_removal(tmp_path: Path) -> None:
    blueprint_path, result = _fixture._gt5_verified_blueprint(tmp_path)
    source_artifact = _add_model_dependency(blueprint_path)
    source_blueprint_bytes = blueprint_path.read_bytes()
    source_model_bytes = source_artifact.read_bytes()
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 2000)

    admission, review = _direct_admission(blueprint_path, result, library)
    admitted = service.admit(admission, review_owner=review)
    destination = Path(admitted["library_blueprint_path"])
    copied_artifact = destination.parent / "models" / "probe.pt"
    closure_path = Path(admitted["dependency_closure_path"])

    assert admitted["dependency_count"] == 1
    assert admitted["dependency_portability_verified"] is True
    assert destination.parent.parent == library.assets_dir
    assert destination.name == "capability.blueprint_v2.json"
    assert destination.read_bytes() == source_blueprint_bytes
    assert copied_artifact.read_bytes() == source_model_bytes
    assert closure_path.is_file()
    closure = load_dependency_closure_manifest(closure_path)
    assert closure["dependencies"][0]["relative_locator"] == "models/probe.pt"
    assert closure["dependencies"][0]["sha256"] == _sha(copied_artifact)

    # The Library bundle must stand alone after the original authoring/materialization
    # tree disappears.  Standard compilation also uses the Library path as source truth.
    shutil.rmtree(blueprint_path.parent)
    assert not blueprint_path.exists()
    snapshot = library.snapshot(validate_assets=True)
    assert snapshot["stale_entry_count"] == 0
    assert snapshot["entries"][0]["integrity_ok"] is True

    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    state = registry.synchronize()
    assert len(state["entries"]) == 1
    entry = LearnedCapabilityRegistryEntry.from_dict(state["entries"][0])
    resolved = registry.resolve_blueprint_path(entry)
    assert resolved == destination.resolve(strict=False)
    assert copied_artifact.is_file()
    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(resolved),
        default_registry(),
        source_path=resolved,
    )
    assert plan is not None

    inferred = infer_registry_repository_for_asset_paths([resolved])
    assert inferred is not None
    assert inferred.root == library.root


def test_ic5_relative_subblueprint_document_is_bundled_without_rewriting_verified_root(tmp_path: Path) -> None:
    blueprint_path, result = _fixture._gt5_verified_blueprint(tmp_path)
    child = _add_subblueprint_dependency(blueprint_path)
    root_bytes = blueprint_path.read_bytes()
    child_bytes = child.read_bytes()
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 2000)

    admission, review = _direct_admission(blueprint_path, result, library)
    admitted = service.admit(admission, review_owner=review)
    destination = Path(admitted["library_blueprint_path"])
    copied_child = destination.parent / "modules" / "child.blueprint_v2.json"

    assert admitted["dependency_count"] == 1
    assert destination.read_bytes() == root_bytes
    assert copied_child.read_bytes() == child_bytes
    assert load_blueprint_v2(copied_child).name == "ic5-child"
    closure = load_dependency_closure_manifest(admitted["dependency_closure_path"])
    assert closure["dependencies"][0]["kind"] == "subblueprint_document"
    assert closure["dependencies"][0]["relative_locator"] == "modules/child.blueprint_v2.json"

    shutil.rmtree(blueprint_path.parent)
    assert library.snapshot(validate_assets=True)["entries"][0]["integrity_ok"] is True
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    state = registry.synchronize()
    entry = LearnedCapabilityRegistryEntry.from_dict(state["entries"][0])
    resolved = registry.resolve_blueprint_path(entry)
    assert resolved.is_file()
    assert copied_child.is_file()
    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(resolved),
        default_registry(),
        source_path=resolved,
    )
    assert plan is not None


def test_ic5_missing_relative_dependency_fails_before_library_membership_mutation(tmp_path: Path) -> None:
    blueprint_path, result = _fixture._gt5_verified_blueprint(tmp_path)
    artifact = _add_model_dependency(blueprint_path)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 2000)
    admission, review = _direct_admission(blueprint_path, result, library)
    artifact.unlink()

    with pytest.raises(ReviewedLearnedCapabilityAdmissionError, match="DEPENDENCY_CLOSURE_INVALID"):
        service.admit(admission, review_owner=review)

    loaded = library.load()
    assert loaded.ok is True
    assert int((loaded.state or {}).get("revision", 0)) == 0
    assert list((loaded.state or {}).get("entries", []) or []) == []


def test_ic5_tampered_bundled_dependency_fails_library_and_registry_use_after_restart(tmp_path: Path) -> None:
    blueprint_path, result = _fixture._gt5_verified_blueprint(tmp_path)
    _add_model_dependency(blueprint_path)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 2000)
    admission, review = _direct_admission(blueprint_path, result, library)
    admitted = service.admit(admission, review_owner=review)
    destination = Path(admitted["library_blueprint_path"])
    copied_artifact = destination.parent / "models" / "probe.pt"

    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    state = registry.synchronize()
    entry = LearnedCapabilityRegistryEntry.from_dict(state["entries"][0])
    assert registry.resolve_blueprint_path(entry) == destination.resolve(strict=False)

    copied_artifact.write_bytes(b"tampered")
    snapshot = LearnedBehaviorLibraryRepository(library.root).snapshot(validate_assets=True)
    assert snapshot["stale_entry_count"] == 1
    assert snapshot["entries"][0]["integrity_ok"] is False

    restarted_registry = LearnedCapabilityRegistryRepository(
        library.root,
        library_repository=LearnedBehaviorLibraryRepository(library.root),
    )
    restarted_state = restarted_registry.synchronize()
    restarted_entry = LearnedCapabilityRegistryEntry.from_dict(restarted_state["entries"][0])
    with pytest.raises(LearnedCapabilityRegistryError, match="DEPENDENCY_CLOSURE_INVALID"):
        restarted_registry.resolve_blueprint_path(restarted_entry)


def test_ic5_existing_pre_ic5_self_contained_membership_remains_idempotent(tmp_path: Path) -> None:
    blueprint_path, result = _fixture._gt5_verified_blueprint(tmp_path)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 2000)
    admission, review = _direct_admission(blueprint_path, result, library)

    first = service.admit(admission, review_owner=review)
    second = service.admit(admission, review_owner=review)
    assert first["changed"] is True
    assert second["idempotent"] is True
    assert second["library_revision"] == first["library_revision"]
    assert Path(second["dependency_closure_path"]).is_file()
