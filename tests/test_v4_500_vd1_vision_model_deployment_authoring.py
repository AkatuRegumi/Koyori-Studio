from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.approved_model_runtime_product import (
    _canonical_same_class_duplicate_suppression,
    _yolo_detection_diagnostics,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from automation_studio.unified_perception import (
    DeclarativeObserverProfile,
    ObserverOutputProfile,
)
from automation_studio.resident_local_control import (
    CONTROL_OBSERVE_ONCE,
    CONTROL_OBSERVE_ONCE_WITH_VISUAL,
)
from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
from automation_studio.model_resource_observer_profile_binding_product import (
    inspect_model_observer_binding_context,
)
from automation_studio.vision_model_deployment_binding_product import (
    VisionModelBindingError,
    inspect_vision_model_binding_plan,
    submit_vision_model_bindings,
    vision_model_binding_authority_facts,
)
from automation_studio.vision_model_deployment_admission_product import (
    VisionModelAdmissionError,
    inspect_vision_model_admission_plan,
    submit_vision_model_admissions,
    vision_model_admission_authority_facts,
)
from automation_studio.vision_model_deployment_observe_product import (
    VisionModelObserveError,
    inspect_vision_model_observe_plan,
    observe_vision_model_deployment_once,
    vision_model_observe_authority_facts,
)
from automation_studio.vision_model_deployment_product import (
    VisionModelDeploymentError,
    author_or_reuse_primary_wgc_observation_blueprint,
    inspect_vision_model_deployment_plan,
    vision_model_deployment_authority_facts,
)


ROOT = Path(__file__).resolve().parents[1]


def _prepare_project_root(tmp_path: Path) -> None:
    source = ROOT / "examples" / "koyori_primary_window_wgc_context.blueprint_v2.json"
    target = tmp_path / "examples" / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _approved_model(
    tmp_path: Path,
    *,
    class_names: list[str],
    approval_status: str = "approved",
) -> Path:
    job_dir = tmp_path / "runs" / "training_jobs" / "job"
    model_dir = job_dir / "model_resource"
    artifact_dir = model_dir / "models"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    artifact = artifact_dir / "best.pt"
    artifact.write_bytes(b"vd1-yolo-artifact")
    artifact_sha = sha256(artifact.read_bytes()).hexdigest()

    value = {
        "schema": "model_resource_metadata_v0_1",
        "model_resource_id": "model_resource:vd1_test",
        "model_role": "room_perception",
        "scope": {
            "project_id": "annotation_project.provenance_only",
            "room_id": "training_room_provenance_only",
        },
        "approval_status": approval_status,
        "approval_source": "manual" if approval_status == "approved" else "",
        "resource_revision": "rev-vd1",
        "compatible_observer_types": ["yolo_detect"],
        "artifact_descriptor": {
            "kind": "yolo_local_artifact_v0_1",
            "path": "models/best.pt",
            "sha256": artifact_sha,
            "backend_id": "ultralytics",
            "device": "0",
            "class_map": {str(index): index for index in range(len(class_names))},
            "dataset_snapshot_id": "snapshot.vd1",
            "dataset_snapshot_hash": "sha256:snapshot",
            "training_job_id": "training_job.vd1",
        },
    }
    project = BlueprintV2Project(
        name="VD1 model",
        entry_node="",
        resources=[
            BlueprintV2Resource(
                id="model_metadata_vd1",
                resource_type="model_resource",
                name="VD1 approved model",
                value=value,
                note="test",
            )
        ],
    )
    blueprint = model_dir / "model_resource.blueprint_v2.json"
    save_blueprint_v2(project, blueprint)
    (job_dir / "training_job.json").write_text(
        json.dumps(
            {
                "job_id": "training_job.vd1",
                "status": "completed",
                "class_names": class_names,
                "metrics": {"map50": 0.8},
                "spec": {"base_model": "yolo26n.pt"},
                "snapshot_id": "snapshot.vd1",
                "snapshot_hash": "sha256:snapshot",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return blueprint


def test_vd0_plan_uses_approved_yolo_and_does_not_promote_training_scope_to_runtime(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])

    plan = inspect_vision_model_deployment_plan(
        model,
        project_root=tmp_path,
    )

    assert plan["ok"] is True
    assert plan["model"]["approval_status"] == "approved"
    assert plan["model"]["class_names"] == ["training_target"]
    assert plan["environment"]["provider_id"] == "wgc_window"
    assert plan["environment"]["target_role"] == "primary"
    assert plan["mapping_required"] is False
    assert plan["automatic_class_mappings"] == [
        {
            "class_id": 0,
            "class_name": "training_target",
            "entity_role": "target",
            "entity_id": "training_target",
        }
    ]
    assert plan["model"]["provenance_scope"]["project_id"].startswith("annotation_project.")
    assert plan["observer_profile_scope"] == {}
    assert plan["runtime_scope_inferred_from_training_provenance"] is False
    assert plan["runner_authority"] is False
    assert plan["capture_authority"] is False


def test_vd0_fails_closed_when_model_is_not_approved(tmp_path: Path) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(
        tmp_path,
        class_names=["training_target"],
        approval_status="draft",
    )

    with pytest.raises(VisionModelDeploymentError) as exc_info:
        inspect_vision_model_deployment_plan(model, project_root=tmp_path)

    assert exc_info.value.code == "VISION_DEPLOY_MODEL_NOT_APPROVED"


def test_vd1_authors_primary_wgc_yolo_observation_through_canonical_saved_blueprint(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])

    result = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )

    assert result["ok"] is True
    assert result["reused"] is False
    assert result["canonical_saved_blueprint_compile_ok"] is True
    assert result["runtime_plan_handbuilt"] is False
    assert result["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert result["next_transition"] == "TW4_EXPLICIT_BINDING"
    assert result["binding_present"] is False
    assert result["runner_authority"] is False
    assert result["capture_authority"] is False
    assert result["input_authority"] is False

    authored = load_blueprint_v2(Path(result["blueprint_path"]))
    assert not any(resource.resource_type == "model_resource" for resource in authored.resources)
    profiles = [
        resource
        for resource in authored.resources
        if resource.resource_type == "observer_profile"
    ]
    assert len(profiles) == 1
    profile = dict(profiles[0].value)
    assert profile["observation_mode"] == "observer_scene"
    assert profile["coordinate_space"] == "window_client"
    assert profile["scope"] == {}
    assert profile["model_bindings"] == []
    assert len(profile["observers"]) == 1
    observer = dict(profile["observers"][0])
    assert observer["observer_type"] == "yolo_detect"
    assert observer["params"]["class_filter"] == [0]
    assert observer["output"]["kind"] == "entity_position"
    assert observer["output"]["entity_role"] == "target"
    assert observer["output"]["entity_id"] == "training_target"

    scene = next(
        node for node in authored.nodes if node.spec == "orchestrator.scene_state_source"
    )
    observer_edges = [
        edge
        for edge in authored.edges
        if edge.kind == "resource"
        and edge.dst_node == scene.id
        and edge.dst_port == "observer_profile"
    ]
    assert len(observer_edges) == 1
    assert result["observation_graph"]["provider_id"] == "wgc_window"
    assert result["observation_graph"]["target_role"] == "primary"
    assert result["observation_graph"]["observer_attached"] is True

    # VD1 stops before binding, but its authored target must already be consumable
    # by the sealed TW4 preflight without any expert-side graph repair.
    binding = inspect_model_observer_binding_context(
        model,
        result["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
    )
    compatible = [
        observer
        for profile_row in binding["observer_profiles"]
        for observer in profile_row["compatible_observers"]
    ]
    assert len(compatible) == 1
    assert compatible[0]["observer_type"] == "yolo_detect"


def test_vd1_exact_authoring_is_restart_safe_reuse_not_rewrite(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])

    first = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )
    target = Path(first["blueprint_path"])
    before = target.read_bytes()
    second = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )

    assert second["reused"] is True
    assert Path(second["blueprint_path"]) == target
    assert target.read_bytes() == before


def test_vd1_confidence_threshold_is_formal_identity_and_observer_param(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])

    default = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
        confidence_threshold=0.25,
    )
    tuned = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
        confidence_threshold=0.15,
    )

    assert default["blueprint_path"] != tuned["blueprint_path"]
    assert default["identity_hash"] != tuned["identity_hash"]
    assert default["confidence_threshold"] == pytest.approx(0.25)
    assert tuned["confidence_threshold"] == pytest.approx(0.15)

    project = load_blueprint_v2(Path(tuned["blueprint_path"]))
    profile = next(
        resource.value
        for resource in project.resources
        if resource.resource_type == "observer_profile"
    )
    observer = dict(list(profile["observers"])[0])
    assert observer["params"]["confidence_threshold"] == pytest.approx(0.15)
    assert profile["minimum_confidence"] == pytest.approx(0.15)


def test_vd1_multiclass_requires_explicit_mapping_then_authors_one_yolo_observer_per_mapping(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["enemy", "loot"])

    plan = inspect_vision_model_deployment_plan(model, project_root=tmp_path)
    assert plan["mapping_required"] is True
    assert plan["automatic_class_mappings"] == []

    with pytest.raises(VisionModelDeploymentError) as exc_info:
        author_or_reuse_primary_wgc_observation_blueprint(
            model,
            project_root=tmp_path,
        )
    assert exc_info.value.code == "VISION_DEPLOY_CLASS_MAPPING_REQUIRED"

    result = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
        class_mappings=[
            {
                "class_id": 0,
                "class_name": "enemy",
                "entity_role": "target",
                "entity_id": "enemy",
            },
            {
                "class_id": 1,
                "class_name": "loot",
                "entity_role": "entity",
                "entity_id": "loot",
            },
        ],
    )
    authored = load_blueprint_v2(Path(result["blueprint_path"]))
    profile = next(
        resource.value
        for resource in authored.resources
        if resource.resource_type == "observer_profile"
    )
    observers = list(profile["observers"])
    assert len(observers) == 2
    assert [item["params"]["class_filter"] for item in observers] == [[0], [1]]
    assert [item["output"]["entity_role"] for item in observers] == ["target", "entity"]


def test_vd1_authority_surface_has_no_binding_runtime_capture_or_runner_authority() -> None:
    facts = vision_model_deployment_authority_facts()
    assert facts["read_only_deployment_planning"] is True
    assert facts["primary_wgc_observation_blueprint_authoring"] is True
    assert facts["canonical_saved_blueprint_compiler_required"] is True
    assert facts["model_approval_authority"] is False
    assert facts["observer_profile_binding_authority"] is False
    assert facts["runtime_model_admission_authority"] is False
    assert facts["model_load_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["input_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["game_specific_logic"] is False


def test_vd2_binding_plan_is_readonly_and_identifies_exact_vd1_slot(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )
    target = Path(authored["blueprint_path"])
    before = target.read_bytes()

    plan = inspect_vision_model_binding_plan(
        model,
        target,
        model_resource_id="model_resource:vd1_test",
    )

    assert plan["ok"] is True
    assert plan["unbound_count"] == 1
    assert plan["exact_bound_count"] == 0
    assert plan["conflict_count"] == 0
    assert plan["human_confirmation_required"] is True
    assert plan["next_transition"] == "TW4_EXPLICIT_BINDING_CONFIRMATION"
    assert plan["binding_scope"] == {}
    assert plan["planned_bindings"][0]["state"] == "unbound"
    assert plan["planned_bindings"][0]["observer_type"] == "yolo_detect"
    assert target.read_bytes() == before


def test_vd2_requires_explicit_human_confirmation(tmp_path: Path) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )

    with pytest.raises(VisionModelBindingError) as exc_info:
        submit_vision_model_bindings(
            model,
            authored["blueprint_path"],
            model_resource_id="model_resource:vd1_test",
            human_confirmed=False,
        )

    assert exc_info.value.code == "VISION_BIND_EXPLICIT_HUMAN_CONFIRMATION_REQUIRED"


def test_vd2_explicit_bind_uses_tw4_then_tw6_and_stops_before_admission(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )

    result = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
        reason="VD2 test",
    )

    assert result["ok"] is True
    assert result["tw4_receipt_count"] == 1
    assert result["all_expected_bindings_ready"] is True
    assert result["tw6_readiness"]["overall_status"] == "ready"
    assert result["next_transition"] == "RUNTIME_ADMISSION_EXPLICIT_CONFIRMATION"
    assert result["runtime_model_admitted"] is False
    assert result["model_loaded"] is False
    assert result["capture_started"] is False
    assert result["runner_started"] is False

    target = load_blueprint_v2(Path(result["target_blueprint_path"]))
    models = [
        resource
        for resource in target.resources
        if resource.resource_type == "model_resource"
    ]
    assert len(models) == 1
    assert models[0].value["model_resource_id"] == "model_resource:vd1_test"
    profile = next(
        resource.value
        for resource in target.resources
        if resource.resource_type == "observer_profile"
    )
    assert len(profile["model_bindings"]) == 1
    assert profile["model_bindings"][0]["model_resource_id"] == "model_resource:vd1_test"
    assert profile["model_bindings"][0]["scope"] == {}


def test_vd2_multiclass_binds_all_vd1_slots_with_fresh_per_slot_cas(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["enemy", "loot"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
        class_mappings=[
            {
                "class_id": 0,
                "class_name": "enemy",
                "entity_role": "target",
                "entity_id": "enemy",
            },
            {
                "class_id": 1,
                "class_name": "loot",
                "entity_role": "entity",
                "entity_id": "loot",
            },
        ],
    )

    result = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )

    assert result["tw4_receipt_count"] == 2
    assert result["tw6_readiness"]["binding_count"] == 2
    assert result["tw6_readiness"]["ready_binding_count"] == 2
    assert result["final_plan"]["unbound_count"] == 0
    assert result["final_plan"]["exact_bound_count"] == 2
    target = load_blueprint_v2(Path(result["target_blueprint_path"]))
    assert len(
        [
            resource
            for resource in target.resources
            if resource.resource_type == "model_resource"
        ]
    ) == 1


def test_vd2_exact_repeat_is_restart_safe_idempotent_tw4_replay(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )
    first = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )
    target = Path(first["target_blueprint_path"])
    before = target.read_bytes()

    second = submit_vision_model_bindings(
        model,
        target,
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )

    assert second["tw4_receipt_count"] == 1
    assert second["tw4_receipts"][0]["idempotent_replay"] is True
    assert second["final_plan"]["exact_bound_count"] == 1
    assert target.read_bytes() == before


def test_vd2_authority_surface_wraps_tw4_without_runtime_or_admission_authority() -> None:
    facts = vision_model_binding_authority_facts()
    assert facts["explicit_human_guided_binding_authority"] is True
    assert facts["sealed_tw4_is_only_binding_writer"] is True
    assert facts["fresh_per_slot_target_cas"] is True
    assert facts["tw6_readonly_postcheck"] is True
    assert facts["automatic_binding_authority"] is False
    assert facts["direct_blueprint_write_authority"] is False
    assert facts["runtime_model_admission_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["model_load_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["input_authority"] is False


def test_vd3_plan_requires_explicit_human_admission_after_tw6_ready(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )
    bound = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )

    plan = inspect_vision_model_admission_plan(bound["target_blueprint_path"])

    assert plan["ok"] is True
    assert plan["tw6_readiness_status"] == "ready"
    assert plan["binding_count"] == 1
    assert plan["admitted_count"] == 0
    assert plan["ready_unadmitted_count"] == 1
    assert plan["human_confirmation_required"] is True
    assert plan["next_transition"] == "RUNTIME_ADMISSION_EXPLICIT_CONFIRMATION"


def test_vd3_refuses_admission_without_explicit_confirmation(tmp_path: Path) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )
    bound = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )

    with pytest.raises(VisionModelAdmissionError) as exc_info:
        submit_vision_model_admissions(
            bound["target_blueprint_path"],
            human_confirmed=False,
        )

    assert exc_info.value.code == "VISION_ADMIT_EXPLICIT_HUMAN_CONFIRMATION_REQUIRED"


def test_vd3_explicit_admission_delegates_to_rm1_and_does_not_mutate_blueprint(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )
    bound = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )
    target = Path(bound["target_blueprint_path"])
    before = target.read_bytes()

    result = submit_vision_model_admissions(
        target,
        human_confirmed=True,
        reason="VD3 test",
    )

    assert result["ok"] is True
    assert result["transition_count"] == 1
    assert result["all_expected_slots_admitted"] is True
    assert result["final_plan"]["admitted_count"] == 1
    assert result["final_plan"]["ready_unadmitted_count"] == 0
    assert result["next_transition"] == "OBSERVE_SCENESTATE_ONCE"
    assert result["blueprint_mutated"] is False
    assert result["model_loaded"] is False
    assert result["capture_started"] is False
    assert result["runner_started"] is False
    assert target.read_bytes() == before


def test_vd3_multiclass_admits_exact_vd1_slot_set(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["enemy", "loot"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
        class_mappings=[
            {
                "class_id": 0,
                "class_name": "enemy",
                "entity_role": "target",
                "entity_id": "enemy",
            },
            {
                "class_id": 1,
                "class_name": "loot",
                "entity_role": "entity",
                "entity_id": "loot",
            },
        ],
    )
    bound = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )

    result = submit_vision_model_admissions(
        bound["target_blueprint_path"],
        human_confirmed=True,
    )

    assert result["transition_count"] == 2
    assert result["final_plan"]["binding_count"] == 2
    assert result["final_plan"]["admitted_count"] == 2
    assert result["final_plan"]["ready_unadmitted_count"] == 0


def test_vd3_exact_repeat_is_safe_noop_when_all_slots_already_admitted(
    tmp_path: Path,
) -> None:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )
    bound = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )
    first = submit_vision_model_admissions(
        bound["target_blueprint_path"],
        human_confirmed=True,
    )
    second = submit_vision_model_admissions(
        bound["target_blueprint_path"],
        human_confirmed=True,
    )

    assert first["transition_count"] == 1
    assert second["transition_count"] == 0
    assert second["already_admitted_observer_ids"]
    assert second["all_expected_slots_admitted"] is True


def test_vd3_authority_surface_keeps_rm1_as_only_writer_and_has_no_runtime_authority() -> None:
    facts = vision_model_admission_authority_facts()
    assert facts["explicit_human_guided_admission_authority"] is True
    assert facts["existing_rm1_tw7_is_only_admission_writer"] is True
    assert facts["fresh_tw6_readiness_required"] is True
    assert facts["exact_vd1_observer_set_required"] is True
    assert facts["automatic_admission_authority"] is False
    assert facts["blueprint_mutation_authority"] is False
    assert facts["binding_mutation_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["model_load_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["input_authority"] is False



class _VisionObserveController:
    def __init__(self, target: str | Path, *, detection_count: int = 1) -> None:
        self.target = str(Path(target).resolve(strict=False))
        self.detection_count = int(detection_count)
        self.calls: list[tuple[str, str]] = []

    def inspect_gameplay_observation_blueprint(
        self,
        *,
        source_blueprint_path: str | Path,
    ) -> dict:
        path = str(Path(source_blueprint_path).resolve(strict=False))
        self.calls.append(("inspect", path))
        return {
            "blueprint_path": path,
            "provider_id": "wgc_window",
            "target_role": "primary",
            "observer_attached": True,
            "resource_graph_capture_parity": True,
            "resource_graph_observer_parity": True,
            "capture_source_resource_id": "capture_source_primary_window",
            "capture_transport_resource_id": "capture_transport_primary_wgc",
            "observer_profile_resource_id": "observer_profile.test",
        }

    def window_target_status(self) -> dict:
        self.calls.append(("target_status", self.target))
        return {
            "status": "BOUND_RESOLVED",
            "active_profile_id": "product_window_target.test",
            "binding_generation": 7,
            "window_generation": 11,
        }

    def configure_observation(
        self,
        *,
        source_blueprint_path: str | Path,
        mode: str = "ON_DEMAND",
        low_frequency_interval_ms: int | None = None,
    ) -> dict:
        path = str(Path(source_blueprint_path).resolve(strict=False))
        self.calls.append(("configure", path))
        assert mode == "ON_DEMAND"
        assert low_frequency_interval_ms is None
        return {
            "configured_mode": "ON_DEMAND",
            "effective_mode": "ON_DEMAND",
            "source_blueprint_path": path,
            "runner_enabled": False,
            "direct_input_enabled": False,
        }

    def observe_once(self) -> dict:
        self.calls.append(("observe_once", self.target))
        return {
            "ok": True,
            "reason": "OBSERVATION_OK",
            "configured_mode": "ON_DEMAND",
            "effective_mode": "ON_DEMAND",
            "observation_session_id": "vd4-test-session",
            "source_blueprint_path": self.target,
            "observed_at_ms": 123456,
            "scene_state": {
                "scene_id": "vd4-test-scene",
                "entities": {
                    "target": {
                        "present": bool(self.detection_count),
                    }
                },
            },
            "session_summary": {
                "approved_model_runtime_present": True,
                "approved_model_runtime": {
                    "runtime_model_admission_enforced": True,
                    "model_load_count": 1,
                    "inference_count": 1,
                    "detection_count": self.detection_count,
                    "observer_diagnostics": {
                        "schema": "approved_yolo_detection_diagnostics_v0_1",
                        "observer_id": "yolo_training_target_0",
                        "confidence_threshold": 0.25,
                        "iou_threshold": 0.45,
                        "max_detections": 100,
                        "class_filter": [0],
                        "frame_width": 1600,
                        "frame_height": 900,
                        "accepted_detection_count": self.detection_count,
                        "accepted_detection_details": (
                            [{
                                "label": "training_target",
                                "class_id": 0,
                                "confidence": 0.73,
                                "box": {"x": 300, "y": 350, "width": 120, "height": 260},
                            }]
                            if self.detection_count
                            else []
                        ),
                        "accepted_detection_details_truncated": False,
                        "highest_accepted_confidence": (
                            0.73 if self.detection_count else 0.0
                        ),
                        "worker_detection_count": self.detection_count,
                        "canonical_detection_count": self.detection_count,
                        "canonical_detection_details": (
                            [{
                                "label": "training_target",
                                "class_id": 0,
                                "confidence": 0.73,
                                "box": {"x": 300, "y": 350, "width": 120, "height": 260},
                            }]
                            if self.detection_count
                            else []
                        ),
                        "duplicate_suppressed_count": 0,
                        "duplicate_suppressions": [],
                        "canonical_nms_iou_threshold": 0.45,
                        "post_worker_duplicate_suppression": True,
                        "model_predict_ms": 12.5,
                        "worker_postprocess_ms": 0.4,
                        "worker_request_total_ms": 13.2,
                        "host_roundtrip_ms": 14.0,
                        "pre_threshold_candidates_available": False,
                        "below_threshold_rejected_count": None,
                        "threshold_probe_requires_new_observer_configuration": True,
                        "projected_detection_count": self.detection_count,
                        "projection_rejected_count": 0,
                        "diagnostics_only": True,
                    },
                    "runner_authority": False,
                    "input_authority": False,
                },
                "runner_authority": False,
                "input_authority": False,
                "second_capture_producer": False,
            },
        }

    def observe_once_with_visual(self) -> dict:
        observation = self.observe_once()
        # The fake reuses the same payload builder but records one product-level
        # paired operation, matching the real Resident control surface.
        self.calls[-1] = ("observe_once_with_visual", self.target)
        return {
            "ok": True,
            "reason": "OBSERVATION_VISUAL_EVIDENCE_READY",
            "observation": observation,
            "scene_state": dict(observation["scene_state"]),
            "artifact": {
                "artifact_id": "resident.visual.vd4-test",
                "path": "/tmp/vd4-test.png",
                "mime_type": "image/png",
                "width": 1600,
                "height": 900,
                "role": "desktop_full",
                "source_frame_manifest": {
                    "frame_id": "frame-vd4-test",
                    "content_size": [1600, 900],
                },
                "ephemeral": True,
                "second_capture_producer": False,
            },
            "artifacts": [
                {
                    "artifact_id": "resident.visual.vd4-test",
                    "path": "/tmp/vd4-test.png",
                    "mime_type": "image/png",
                    "width": 1600,
                    "height": 900,
                    "role": "desktop_full",
                    "source_frame_manifest": {
                        "frame_id": "frame-vd4-test",
                        "content_size": [1600, 900],
                    },
                    "ephemeral": True,
                    "second_capture_producer": False,
                }
            ],
            "single_detached_source_frame": True,
            "second_capture_producer": False,
            "framelease_escaped": False,
            "raw_pixel_payload_in_control_response": False,
        }


def _single_class_deployment_bound(
    tmp_path: Path,
) -> tuple[Path, Path]:
    _prepare_project_root(tmp_path)
    model = _approved_model(tmp_path, class_names=["training_target"])
    authored = author_or_reuse_primary_wgc_observation_blueprint(
        model,
        project_root=tmp_path,
    )
    bound = submit_vision_model_bindings(
        model,
        authored["blueprint_path"],
        model_resource_id="model_resource:vd1_test",
        human_confirmed=True,
    )
    return model, Path(bound["target_blueprint_path"])


def test_vd4_observe_plan_blocks_before_exact_runtime_admission(
    tmp_path: Path,
) -> None:
    _model, target = _single_class_deployment_bound(tmp_path)
    controller = _VisionObserveController(target)

    with pytest.raises(VisionModelObserveError) as exc_info:
        inspect_vision_model_observe_plan(controller, target)

    assert exc_info.value.code == "VISION_OBSERVE_EXACT_RUNTIME_ADMISSION_REQUIRED"
    assert controller.calls == []


def test_vd4_plan_reuses_gameplay_observation_inspection_after_admission(
    tmp_path: Path,
) -> None:
    _model, target = _single_class_deployment_bound(tmp_path)
    submit_vision_model_admissions(target, human_confirmed=True)
    controller = _VisionObserveController(target)

    plan = inspect_vision_model_observe_plan(controller, target)

    assert plan["ok"] is True
    assert plan["all_expected_slots_admitted"] is True
    assert plan["provider_id"] == "wgc_window"
    assert plan["target_role"] == "primary"
    assert plan["observation_graph"]["observer_attached"] is True
    assert plan["window_target_snapshot"]["status"] == "BOUND_RESOLVED"
    assert plan["window_target_snapshot"]["active_profile_id"] == "product_window_target.test"
    assert plan["next_transition"] == "RESIDENT_CONFIGURE_ON_DEMAND_THEN_OBSERVE_ONCE"
    assert plan["direct_capture_authority"] is False
    assert plan["direct_model_runtime_authority"] is False
    assert plan["runtime_plan_authority"] is False
    assert plan["runner_authority"] is False
    assert plan["input_authority"] is False
    assert plan["second_capture_producer"] is False
    assert controller.calls[0][0] == "inspect"


def test_vd4_observe_once_uses_existing_resident_typed_controls_and_returns_scene_state(
    tmp_path: Path,
) -> None:
    _model, target = _single_class_deployment_bound(tmp_path)
    submit_vision_model_admissions(target, human_confirmed=True)
    controller = _VisionObserveController(target, detection_count=1)

    result = observe_vision_model_deployment_once(controller, target)

    assert result["ok"] is True
    assert result["status"] == "SCENESTATE_OBSERVED"
    assert result["scene_state"]["scene_id"] == "vd4-test-scene"
    assert result["approved_model_runtime_present"] is True
    assert result["runtime_model_admission_enforced"] is True
    assert result["inference_count"] == 1
    assert result["detection_count"] == 1
    assert result["worker_detection_count"] == 1
    assert result["accepted_detection_count"] == 1
    assert result["canonical_detection_count"] == 1
    assert result["duplicate_suppressed_count"] == 0
    assert result["highest_accepted_confidence"] == pytest.approx(0.73)
    assert result["visual_artifact"]["artifact_id"] == "resident.visual.vd4-test"
    assert result["visual_artifact"]["role"] == "desktop_full"
    assert result["single_detached_source_frame"] is True
    assert result["scene_entity_count"] == 1
    assert len(result["detection_diagnostics"]) == 1
    assert result["detection_diagnostics"][0]["confidence_threshold"] == pytest.approx(0.25)
    assert result["detection_diagnostics"][0]["accepted_detection_details"][0]["box"]["x"] == 300
    assert result["detection_diagnostics"][0]["pre_threshold_candidates_available"] is False
    assert result["direct_capture"] is False
    assert result["direct_model_runtime"] is False
    assert result["runtime_plan_handbuilt"] is False
    assert result["runner_started_by_wizard"] is False
    assert result["input_sent"] is False
    assert result["second_capture_producer"] is False
    assert [name for name, _value in controller.calls] == [
        "inspect",
        "target_status",
        "configure",
        "observe_once_with_visual",
    ]


def test_vd4_zero_detection_is_valid_observation_not_transport_failure(
    tmp_path: Path,
) -> None:
    _model, target = _single_class_deployment_bound(tmp_path)
    submit_vision_model_admissions(target, human_confirmed=True)
    controller = _VisionObserveController(target, detection_count=0)

    result = observe_vision_model_deployment_once(controller, target)

    assert result["ok"] is True
    assert result["detection_count"] == 0
    assert result["scene_match_required_for_success"] is False
    assert result["no_detection_is_not_transport_failure"] is True


def test_vd4_runtime_detection_diagnostics_are_bounded_and_truthful() -> None:
    profile = DeclarativeObserverProfile(
        observer_id="yolo_training_target_0",
        observer_type="yolo_detect",
        params={
            "confidence_threshold": 0.25,
            "iou_threshold": 0.45,
            "max_detections": 100,
            "class_filter": [0],
        },
        output=ObserverOutputProfile(
            kind="entity_position",
            entity_role="target",
            entity_id="training_target",
        ),
        enabled=True,
    )
    result = YOLOBackendResult(
        ok=True,
        detections=[
            {
                "label": "training_target",
                "class_id": 0,
                "confidence": 0.61,
                "box": {"x": 10, "y": 20, "width": 30, "height": 40},
            },
            {
                "label": "training_target",
                "class_id": 0,
                "confidence": 0.44,
                "box": {"x": 110, "y": 120, "width": 50, "height": 60},
            },
        ],
        backend_id="ultralytics",
        model_id="model.pt",
        raw={
            "worker_metadata": {
                "detection_count": 2,
                "model_predict_ms": 8.5,
                "postprocess_ms": 0.3,
                "worker_request_total_ms": 9.1,
            },
            "request_timing_ms": {"host_roundtrip_ms": 10.2},
        },
    )

    diagnostics = _yolo_detection_diagnostics(
        profile,
        result,
        width=1600,
        height=900,
    )

    assert diagnostics["accepted_detection_count"] == 2
    assert diagnostics["highest_accepted_confidence"] == pytest.approx(0.61)
    assert diagnostics["confidence_threshold"] == pytest.approx(0.25)
    assert diagnostics["class_filter"] == [0]
    assert diagnostics["frame_width"] == 1600
    assert diagnostics["frame_height"] == 900
    assert diagnostics["accepted_detection_details"][1]["box"]["x"] == 110
    assert diagnostics["model_predict_ms"] == pytest.approx(8.5)
    assert diagnostics["host_roundtrip_ms"] == pytest.approx(10.2)
    assert diagnostics["pre_threshold_candidates_available"] is False
    assert diagnostics["below_threshold_rejected_count"] is None
    assert diagnostics["threshold_probe_requires_new_observer_configuration"] is True


def test_vd4_canonical_duplicate_suppression_collapses_real_overlap_case() -> None:
    detections = [
        {"class_id": 0, "confidence": 0.9381734132766724, "box": {"x": 149, "y": 358, "width": 185, "height": 343}},
        {"class_id": 0, "confidence": 0.9196018576622009, "box": {"x": 653, "y": 359, "width": 185, "height": 347}},
        {"class_id": 0, "confidence": 0.8964706063270569, "box": {"x": 1072, "y": 509, "width": 181, "height": 340}},
        {"class_id": 0, "confidence": 0.6027459502220154, "box": {"x": 405, "y": 497, "width": 193, "height": 350}},
        {"class_id": 0, "confidence": 0.49191805720329285, "box": {"x": 418, "y": 490, "width": 180, "height": 341}},
    ]

    kept, suppressed = _canonical_same_class_duplicate_suppression(
        detections,
        iou_threshold=0.45,
    )

    assert len(kept) == 4
    assert len(suppressed) == 1
    assert suppressed[0]["iou"] > 0.8
    assert suppressed[0]["kept_confidence"] == pytest.approx(0.6027459502220154)
    assert suppressed[0]["suppressed_confidence"] == pytest.approx(0.49191805720329285)
    assert kept[-1]["box"]["x"] == 405


def test_vd4_authority_surface_has_no_direct_capture_model_input_or_runner_authority() -> None:
    facts = vision_model_observe_authority_facts()
    assert facts["existing_resident_observation_route_only"] is True
    assert facts["existing_gameplay_observation_inspection_only"] is True
    assert facts["exact_runtime_admission_required"] is True
    assert facts["configure_on_demand_via_typed_control"] is True
    assert facts["observe_once_via_typed_control"] is True
    assert facts["exact_detached_visual_via_existing_resident_pairing"] is True
    assert facts["visual_artifact_projection_only"] is True
    assert facts["accepted_detection_diagnostics_projection_only"] is True
    assert facts["pre_threshold_candidate_inference"] is False
    assert facts["direct_capture_authority"] is False
    assert facts["direct_model_runtime_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["input_authority"] is False
    assert facts["second_capture_producer"] is False

class _VD4FakeLocalControlClient:
    def __init__(self, timeout_s: float) -> None:
        self.timeout_s = float(timeout_s)
        self.calls: list[tuple[str, dict[str, object]]] = []

    def request(self, operation: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        self.calls.append((str(operation), dict(payload or {})))
        return {
            "ok": True,
            "result": {
                "ok": True,
                "source_blueprint_path": "",
                "scene_state": {},
            },
        }


def test_vd4_desktop_shell_observe_once_uses_dedicated_bounded_transport_budget(
    tmp_path: Path,
) -> None:
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "resident_state",
        control_timeout_s=0.2,
        observation_control_timeout_s=3.25,
    )
    fake = _VD4FakeLocalControlClient(controller.control_timeout_s)
    controller._client = lambda: fake  # type: ignore[method-assign]

    result = controller.observe_once()

    assert result["ok"] is True
    assert fake.calls == [(CONTROL_OBSERVE_ONCE, {})]
    assert fake.timeout_s == pytest.approx(3.25)
    assert fake.timeout_s > controller.control_timeout_s


def test_vd4_desktop_shell_observe_once_with_visual_uses_same_bounded_budget(
    tmp_path: Path,
) -> None:
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "resident_state",
        control_timeout_s=0.2,
        observation_control_timeout_s=3.25,
    )
    fake = _VD4FakeLocalControlClient(controller.control_timeout_s)
    controller._client = lambda: fake  # type: ignore[method-assign]

    result = controller.observe_once_with_visual()

    assert result["ok"] is True
    assert fake.calls == [(CONTROL_OBSERVE_ONCE_WITH_VISUAL, {})]
    assert fake.timeout_s == pytest.approx(3.25)
    assert fake.timeout_s > controller.control_timeout_s

