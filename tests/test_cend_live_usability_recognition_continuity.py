from __future__ import annotations

import hashlib
from pathlib import Path

from automation_studio.blueprint_v2.models import (
    BlueprintV2Project,
    BlueprintV2Resource,
)
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.koyori_project_asset_adoption import (
    adopt_annotation_project,
    adopt_approved_model_resource_blueprint,
    adopt_observation_blueprint,
)
from automation_studio.koyori_project_context import (
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    load_project_context_store,
)
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_workbench_context import (
    load_koyori_project_workbench_context,
)
from automation_studio.koyori_task_guide import (
    ROUTE_WINDOW_TARGET,
    TASK_NEEDS_SETUP,
    TASK_RECOGNIZE,
    load_task_oriented_teach_guide,
)
from automation_studio.training_dataset_project import AnnotationProjectStore


def _approved_model_resource_blueprint(root: Path) -> Path:
    model_root = root / "Assets" / "TrainingJobs" / "recognition" / "model_resource"
    artifact = model_root / "models" / "best.pt"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"cend-recognition-continuity-model")
    artifact_sha = hashlib.sha256(artifact.read_bytes()).hexdigest()

    blueprint = BlueprintV2Project(
        name="C-end Recognition Continuity Model",
        entry_node="",
        resources=[
            BlueprintV2Resource(
                id="model_metadata:cend-recognition-continuity",
                resource_type="model_resource",
                name="Recognition Continuity Model",
                value={
                    "schema": "model_resource_metadata_v0_1",
                    "model_resource_id": "model_resource:cend-recognition-continuity",
                    "model_role": "global_perception",
                    "scope": {"project_id": "fixture"},
                    "approval_status": "approved",
                    "approval_source": "manual",
                    "resource_revision": "rev-cend-recognition-continuity",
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
    path = model_root / "model_resource.blueprint_v2.json"
    save_blueprint_v2(blueprint, path)
    return path


def _vision_observation_blueprint(root: Path) -> Path:
    blueprint = BlueprintV2Project(
        name="C-end Recognition Continuity Observation",
        entry_node="",
        meta={
            "vision_model_deployment": {
                "identity_hash": "cend-recognition-continuity-observation",
            }
        },
    )
    path = (
        root
        / "generated_blueprints"
        / "vision_model_deployment"
        / "primary_wgc_yolo.cend-recognition-continuity.blueprint_v2.json"
    )
    save_blueprint_v2(blueprint, path)
    return path


def test_recognition_project_roles_survive_home_restart_and_remain_ready(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "home_state"
    first_home = KoyoriProjectHomeStore(state_dir)
    project = first_home.create_project(
        tmp_path / "dnf_project",
        display_name="DNF Recognition Continuity",
    )
    project_root = Path(project.project_root)

    dataset = project_root / "Assets" / "Datasets" / "training_target"
    AnnotationProjectStore(dataset).create(
        project_id="annotation_project.cend.recognition.continuity",
        display_name="Training Target",
        classes=("training_target",),
    )
    dataset_adoption = adopt_annotation_project(project.manifest_path, dataset)

    model_path = _approved_model_resource_blueprint(project_root)
    model_adoption = adopt_approved_model_resource_blueprint(
        project.manifest_path,
        model_path,
        model_resource_id="model_resource:cend-recognition-continuity",
    )

    observation_path = _vision_observation_blueprint(project_root)
    observation_adoption = adopt_observation_blueprint(
        project.manifest_path,
        observation_path,
    )

    before_context = load_project_context_store(project.manifest_path).load()
    assert before_context.context_revision == 3
    assert before_context.selections == {
        ROLE_MODEL_RESOURCE: model_adoption.asset_id,
        ROLE_OBSERVATION_BLUEPRINT: observation_adoption.asset_id,
        ROLE_TRAINING_DATASET: dataset_adoption.asset_id,
    }

    before_guide = load_task_oriented_teach_guide(project.manifest_path)
    before_task = before_guide.task(TASK_RECOGNIZE)
    assert before_task.status == TASK_NEEDS_SETUP
    assert before_task.next_route == ROUTE_WINDOW_TARGET
    assert before_task.next_label == "选择游戏窗口"
    assert before_task.details["next_requirement"] == "window_target"
    assert [item.ready for item in before_task.prerequisites] == [True, True, True, False]

    # Process-restart simulation: discard all in-memory Home/Context/Guide objects,
    # construct a fresh Home store from the same durable state directory, and
    # continue the same Project through its persisted active Project identity.
    restarted_home = KoyoriProjectHomeStore(state_dir)
    reopened = restarted_home.continue_project()
    assert reopened.project_id == project.project_id
    assert Path(reopened.manifest_path).resolve() == Path(project.manifest_path).resolve()

    after_context = load_project_context_store(reopened.manifest_path).load()
    assert after_context.context_revision == before_context.context_revision
    assert dict(after_context.selections) == dict(before_context.selections)

    workbench = load_koyori_project_workbench_context(reopened.manifest_path)
    dataset_role = workbench.role(ROLE_TRAINING_DATASET)
    model_role = workbench.role(ROLE_MODEL_RESOURCE)
    observation_role = workbench.role(ROLE_OBSERVATION_BLUEPRINT)
    assert dataset_role.status == "RESOLVED"
    assert model_role.status == "RESOLVED"
    assert model_role.stable_identity_type == "model_resource"
    assert observation_role.status == "RESOLVED"

    after_guide = load_task_oriented_teach_guide(reopened.manifest_path)
    after_task = after_guide.task(TASK_RECOGNIZE)
    assert after_task.status == TASK_NEEDS_SETUP
    assert after_task.next_route == ROUTE_WINDOW_TARGET
    assert after_task.next_label == "选择游戏窗口"
    assert after_task.details["next_requirement"] == "window_target"
    assert [item.ready for item in after_task.prerequisites] == [True, True, True, False]


def test_home_teach_surface_projects_task_guide_ready_state_without_internal_ids() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "koyori_desktop_shell.py"
    ).read_text(encoding="utf-8")

    assert 'QPushButton("我想教 Koyori…", home_frame)' in source
    assert '(TASK_RECOGNIZE, "用模型识别目标")' in source
    assert 'status = QLabel(f"当前状态：{task.status}", page)' in source
    assert 'next_button = QPushButton(task.next_label, page)' in source
    assert "ObserverProfile id" not in source[
        source.index("def open_task_guide_dialog("):
        source.index("def open_learning_control_center(")
    ]
    assert "RuntimePlan id" not in source[
        source.index("def open_task_guide_dialog("):
        source.index("def open_learning_control_center(")
    ]
