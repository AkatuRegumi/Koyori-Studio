from __future__ import annotations

import hashlib
from pathlib import Path
import shutil

import pytest

from automation_studio.blueprint_v2.models import (
    BlueprintV2Project,
    BlueprintV2Resource,
)
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.koyori_project_asset_adoption import (
    KoyoriProjectAssetAdoptionError,
    adopt_annotation_project,
    adopt_approved_model_resource_blueprint,
    adopt_gameplay_blueprint,
    adopt_observation_blueprint,
    adopt_window_target_profile,
    project_asset_adoption_authority_facts,
)
from automation_studio.koyori_project_context import (
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    ROLE_WINDOW_TARGET,
    load_project_context_store,
)
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_manifest import KOYORI_PROJECT_MANIFEST_FILENAME
from automation_studio.koyori_project_workbench_context import (
    load_koyori_project_workbench_context,
)
from automation_studio.product_window_target_binding import WindowTargetProfile
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
from automation_studio.training_dataset_project import AnnotationProjectStore


def _new_project(tmp_path: Path):
    store = KoyoriProjectHomeStore(tmp_path / "home")
    project = store.create_project(
        tmp_path / "project",
        display_name="PJF9 Adoption",
    )
    return project


def _dataset(root: Path, *, project_id: str, name: str) -> Path:
    AnnotationProjectStore(root).create(
        project_id=project_id,
        display_name=name,
        classes=("target",),
    )
    return root


def test_pjf9_dataset_adoption_advances_project_context_and_survives_project_move(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    project_root = Path(project.project_root)
    dataset = _dataset(
        project_root / "Assets" / "Datasets" / "target",
        project_id="annotation_project.pjf9.target",
        name="Target Dataset",
    )

    result = adopt_annotation_project(project.manifest_path, dataset)

    assert result.role == ROLE_TRAINING_DATASET
    assert result.ownership == "internal"
    assert result.asset_added is True
    assert result.selection_changed is True
    context = load_koyori_project_workbench_context(project.manifest_path)
    selected = context.role(ROLE_TRAINING_DATASET)
    assert selected.status == "RESOLVED"
    assert Path(selected.resolved_path).resolve() == dataset.resolve()

    moved_root = tmp_path / "moved" / "PJF9"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(project_root), moved_root)
    moved_manifest = moved_root / KOYORI_PROJECT_MANIFEST_FILENAME
    moved_context = load_koyori_project_workbench_context(moved_manifest)
    moved_dataset = moved_context.role(ROLE_TRAINING_DATASET)
    assert moved_dataset.status == "RESOLVED"
    assert Path(moved_dataset.resolved_path).resolve().is_relative_to(
        moved_root.resolve()
    )


def test_pjf9_dataset_replacement_requires_explicit_replace_selection(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    root = Path(project.project_root)
    first = _dataset(
        root / "Assets" / "Datasets" / "first",
        project_id="annotation_project.pjf9.first",
        name="First",
    )
    second = _dataset(
        root / "Assets" / "Datasets" / "second",
        project_id="annotation_project.pjf9.second",
        name="Second",
    )

    first_result = adopt_annotation_project(project.manifest_path, first)
    with pytest.raises(
        KoyoriProjectAssetAdoptionError,
        match="ROLE_ALREADY_SELECTED",
    ):
        adopt_annotation_project(project.manifest_path, second)

    second_result = adopt_annotation_project(
        project.manifest_path,
        second,
        replace_selection=True,
    )
    assert second_result.asset_id != first_result.asset_id
    context = load_project_context_store(project.manifest_path).load()
    assert context.selections[ROLE_TRAINING_DATASET] == second_result.asset_id


def test_pjf9_same_domain_identity_at_new_locator_requires_pjf3_relink(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    external_a = _dataset(
        tmp_path / "external_a",
        project_id="annotation_project.pjf9.same",
        name="Same Dataset",
    )
    adopt_annotation_project(project.manifest_path, external_a)

    external_b = tmp_path / "external_b"
    shutil.copytree(external_a, external_b)

    with pytest.raises(
        KoyoriProjectAssetAdoptionError,
        match="EXISTING_IDENTITY_LOCATOR_CHANGED_USE_RELINK",
    ):
        adopt_annotation_project(
            project.manifest_path,
            external_b,
            replace_selection=True,
        )


def test_pjf9_approved_model_resource_can_be_adopted_without_becoming_approval_authority(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    root = Path(project.project_root)
    model_root = root / "Assets" / "TrainingJobs" / "job" / "model_resource"
    artifact = model_root / "models" / "best.pt"
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"pjf9-model-weights")
    artifact_sha = hashlib.sha256(artifact.read_bytes()).hexdigest()

    blueprint = BlueprintV2Project(
        name="PJF9 Approved Model",
        entry_node="",
        resources=[
            BlueprintV2Resource(
                id="model_metadata:pjf9",
                resource_type="model_resource",
                name="PJF9 Model",
                value={
                    "schema": "model_resource_metadata_v0_1",
                    "model_resource_id": "model_resource:pjf9",
                    "model_role": "global_perception",
                    "scope": {"project_id": "fixture"},
                    "approval_status": "approved",
                    "approval_source": "manual",
                    "resource_revision": "rev-pjf9",
                    "compatible_observer_types": ["yolo_detect"],
                    "artifact_descriptor": {
                        "kind": "yolo_local_artifact_v0_1",
                        "path": "models/best.pt",
                        "sha256": artifact_sha,
                        "backend_id": "ultralytics",
                        "device": "0",
                        "class_map": {"0": 0},
                    },
                },
            )
        ],
    )
    blueprint_path = model_root / "model_resource.blueprint_v2.json"
    save_blueprint_v2(blueprint, blueprint_path)

    result = adopt_approved_model_resource_blueprint(
        project.manifest_path,
        blueprint_path,
        model_resource_id="model_resource:pjf9",
    )

    assert result.role == ROLE_MODEL_RESOURCE
    assert result.ownership == "internal"
    selected = load_koyori_project_workbench_context(
        project.manifest_path
    ).role(ROLE_MODEL_RESOURCE)
    assert selected.status == "RESOLVED"
    assert selected.stable_identity_type == "model_resource"


def test_pjf9_generated_vision_blueprint_identity_is_adoptable_but_legacy_blueprint_is_not_mutated(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    root = Path(project.project_root)

    observation = BlueprintV2Project(
        name="PJF9 Observation",
        entry_node="",
        meta={
            "vision_model_deployment": {
                "identity_hash": "abc123def456",
            }
        },
    )
    observation_path = (
        root
        / "generated_blueprints"
        / "vision_model_deployment"
        / "primary_wgc_yolo.abc123def456.blueprint_v2.json"
    )
    save_blueprint_v2(observation, observation_path)
    result = adopt_observation_blueprint(
        project.manifest_path,
        observation_path,
    )
    assert result.role == ROLE_OBSERVATION_BLUEPRINT
    role = load_koyori_project_workbench_context(
        project.manifest_path
    ).role(ROLE_OBSERVATION_BLUEPRINT)
    assert role.status == "RESOLVED"
    assert role.stable_identity_type == "vision_observation_blueprint"

    legacy = BlueprintV2Project(name="Legacy Gameplay", entry_node="")
    legacy_path = root / "Blueprints" / "legacy.blueprint_v2.json"
    save_blueprint_v2(legacy, legacy_path)
    before = legacy_path.read_bytes()
    with pytest.raises(
        KoyoriProjectAssetAdoptionError,
        match="SAVED_BLUEPRINT_STABLE_IDENTITY_MISSING",
    ):
        adopt_gameplay_blueprint(project.manifest_path, legacy_path)
    assert legacy_path.read_bytes() == before


def test_pjf9_window_target_profile_adoption_uses_durable_profile_not_runtime_hwnd(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    repo_path = tmp_path / "resident" / "window_target_profiles.json"

    profile = WindowTargetProfile(
        profile_id="window.dnf.training",
        display_name="DNF Training",
        title_mode="exact",
        title_value="Dungeon & Fighter",
        process_executable="dnf.exe",
    ).to_dict()
    WindowTargetProfileRepository(repo_path).compare_and_swap(
        {"revision": 1, "profiles": [profile]}, expected_revision=0,
    )

    result = adopt_window_target_profile(
        project.manifest_path,
        profile,
        repository_path=repo_path,
    )

    assert result.role == ROLE_WINDOW_TARGET
    assert result.ownership == "external"
    selected = load_koyori_project_workbench_context(
        project.manifest_path
    ).role(ROLE_WINDOW_TARGET)
    assert selected.status == "RESOLVED"
    assert selected.stable_identity["profile_id"] == "window.dnf.training"
    assert "hwnd" not in selected.stable_identity
    assert "pid" not in selected.stable_identity


def test_pjf9_asset_adoption_authority_is_project_bookkeeping_only() -> None:
    assert project_asset_adoption_authority_facts() == {
        "data_only": True,
        "project_index_bookkeeping_authority": True,
        "project_context_selection_authority": True,
        "domain_asset_payload_mutation_authority": False,
        "asset_relink_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }
