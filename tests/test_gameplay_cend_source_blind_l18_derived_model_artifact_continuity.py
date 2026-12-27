from __future__ import annotations

import hashlib
import inspect
from pathlib import Path
import shutil

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.model_binding_readiness_product import READY, inspect_model_binding_readiness
from automation_studio.model_resource_observer_profile_binding_product import (
    inspect_model_observer_binding_context,
    submit_model_observer_binding,
)
from automation_studio.nodes.builtin import default_registry


ROOT = Path(__file__).resolve().parents[1]


def _service(tmp_path: Path) -> GameplayIOProfileService:
    template_src = ROOT / "examples" / "koyori_primary_window_wgc_context.blueprint_v2.json"
    template_dst = tmp_path / "examples" / template_src.name
    template_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template_src, template_dst)
    return GameplayIOProfileService(project_root=tmp_path, node_registry=default_registry())


def _approved_model(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / "approved_model"
    artifact = root / "models" / "best.pt"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"source-blind-l18-yolo-model")
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    model_id = "model_resource:l18_yolo"
    project = BlueprintV2Project(
        name="L18 approved model",
        entry_node="",
        resources=[
            BlueprintV2Resource(
                id="model_metadata:l18_yolo",
                resource_type="model_resource",
                name="L18 YOLO",
                value={
                    "schema": "model_resource_metadata_v0_1",
                    "model_resource_id": model_id,
                    "model_role": "global_perception",
                    "scope": {},
                    "approval_status": "approved",
                    "approval_source": "manual",
                    "resource_revision": "rev-" + digest[:16],
                    "compatible_observer_types": ["yolo_detect"],
                    "artifact_descriptor": {
                        "kind": "yolo_local_artifact_v0_1",
                        "path": "models/best.pt",
                        "sha256": digest,
                        "backend_id": "ultralytics",
                        "device": "0",
                        "class_map": {"0": 0},
                        "dataset_snapshot_id": "snapshot.l18",
                        "dataset_snapshot_hash": "sha256:" + "8" * 64,
                        "training_job_id": "training_job.l18",
                    },
                },
            )
        ],
    )
    blueprint = root / "model_resource.blueprint_v2.json"
    save_blueprint_v2(project, blueprint)
    return blueprint, model_id, digest


def _model_bound_observation(
    service: GameplayIOProfileService,
    tmp_path: Path,
) -> tuple[Path, str, str]:
    base = service.author_observation_profile(provider_id="wgc_window")
    base_path = Path(str(base["blueprint_path"]))
    project = load_blueprint_v2(base_path)
    payload = project.to_dict()
    scene = next(
        node for node in payload["nodes"]
        if node.get("spec") == "orchestrator.scene_state_source"
    )
    scene.setdefault("params", {})["required_fresh"] = True
    profile_id = "observer_profile:l18"
    observer_id = "yolo_target_0"
    payload["resources"].append(
        {
            "id": profile_id,
            "resource_type": "observer_profile",
            "name": "L18 model-backed observer",
            "value": {
                "schema_version": "unified_perception_profile_v0_2",
                "profile_id": profile_id,
                "source_id": "l18",
                "coordinate_space": "window_client",
                "frame_max_age_ms": 5000,
                "event_ttl_ms": 5000,
                "state_ttl_ms": 5000,
                "target_loss_tolerance_frames": 0,
                "minimum_confidence": 0.0,
                "observation_mode": "observer_scene",
                "observer_evaluation_mode": "all",
                "observers": [
                    {
                        "observer_id": observer_id,
                        "observer_type": "yolo_detect",
                        "enabled": True,
                        "params": {
                            "confidence_threshold": 0.25,
                            "iou_threshold": 0.45,
                            "max_detections": 100,
                            "class_filter": [0],
                        },
                        "output": {
                            "kind": "entity_position",
                            "entity_role": "target",
                            "entity_id": "training_target",
                        },
                    }
                ],
                "diagnostics": {},
                "capture_backend": {},
                "scope": {},
                "model_binding": {},
            },
            "enabled": True,
            "note": "L18 exact model-backed source observation.",
        }
    )
    payload["nodes"].append(
        {
            "id": "l18_observer_profile_ref",
            "spec": "resource.observer_profile",
            "title": "L18 ObserverProfile",
            "position": {"x": 0.0, "y": 260.0},
            "params": {"resource_id": profile_id},
            "enabled": True,
            "note": "",
            "ui": {},
        }
    )
    payload["edges"].append(
        {
            "id": "r_l18_observer_profile",
            "kind": "resource",
            "src_node": "l18_observer_profile_ref",
            "src_port": "observer_profile",
            "dst_node": scene["id"],
            "dst_port": "observer_profile",
            "enabled": True,
            "label": "",
            "note": "",
        }
    )
    source = tmp_path / "source_observation" / "model_bound.blueprint_v2.json"
    source.parent.mkdir(parents=True, exist_ok=True)
    save_blueprint_v2(type(project).from_dict(payload), source)

    model, model_id, digest = _approved_model(tmp_path)
    context = inspect_model_observer_binding_context(
        model, source, model_resource_id=model_id
    )
    submit_model_observer_binding(
        model,
        source,
        observer_profile_id=profile_id,
        observer_id=observer_id,
        expected_model_resource_id=context["model_resource_id"],
        expected_resource_revision=context["resource_revision"],
        expected_artifact_sha256=context["artifact_sha256"],
        expected_model_blueprint_sha256=context["model_blueprint_sha256"],
        expected_target_blueprint_sha256=context["target_blueprint_sha256"],
        reason="L18 derived-artifact continuity proof",
    )
    assert inspect_model_binding_readiness(source)["overall_status"] == READY
    return source, model_id, digest


def _assert_derived_model_ready(path: Path, model_id: str, digest: str) -> None:
    project = load_blueprint_v2(path)
    resource = next(
        item
        for item in project.resources
        if item.resource_type == "model_resource"
        and str(item.value.get("model_resource_id", "") or "") == model_id
    )
    descriptor = dict(resource.value.get("artifact_descriptor", {}) or {})
    artifact = path.parent / str(descriptor["path"])
    assert artifact.is_file()
    assert descriptor["sha256"] == digest
    assert hashlib.sha256(artifact.read_bytes()).hexdigest() == digest
    readiness = inspect_model_binding_readiness(path)
    assert readiness["overall_status"] == READY


def test_l18_meter_derivation_preserves_bound_model_artifact_sidecar(tmp_path: Path) -> None:
    service = _service(tmp_path)
    source, model_id, digest = _model_bound_observation(service, tmp_path)

    result = service.author_meter_observation_profile(
        provider_id="wgc_window",
        measurement_key="target_meter_empty_coverage",
        target_rgb=[32, 32, 32],
        tolerance=12,
        sample_region={"x": 100, "y": 40, "width": 320, "height": 18},
        source_blueprint_path=source,
    )

    assert result["inherited_model_artifact_count"] == 1
    assert result["resource_local_model_artifact_continuity"] is True
    derived = Path(str(result["blueprint_path"]))
    _assert_derived_model_ready(derived, model_id, digest)
    # Source Blueprint and its own sidecar remain intact.
    assert inspect_model_binding_readiness(source)["overall_status"] == READY


def test_l18_template_derivation_preserves_model_artifact_from_meter_derived_source(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    source, model_id, digest = _model_bound_observation(service, tmp_path)
    meter = service.author_meter_observation_profile(
        provider_id="wgc_window",
        measurement_key="target_meter_empty_coverage",
        target_rgb=[32, 32, 32],
        tolerance=12,
        sample_region={"x": 100, "y": 40, "width": 320, "height": 18},
        source_blueprint_path=source,
    )
    meter_path = Path(str(meter["blueprint_path"]))

    template = service.author_patch_template_observation_profile(
        provider_id="wgc_window",
        template_key="merchant_patch",
        template_rgb=[
            [[10, 20, 30], [11, 21, 31]],
            [[12, 22, 32], [13, 23, 33]],
        ],
        minimum_similarity=0.98,
        anchor_tolerance=24,
        source_blueprint_path=meter_path,
    )

    assert template["inherited_model_artifact_count"] == 1
    assert template["resource_local_model_artifact_continuity"] is True
    _assert_derived_model_ready(Path(str(template["blueprint_path"])), model_id, digest)


def test_l18_all_observation_derived_product_paths_use_same_sidecar_continuity_helper() -> None:
    source = inspect.getsource(GameplayIOProfileService)
    assert source.count("_inherit_relative_model_artifacts(") >= 3
    assert "GAMEPLAY_DERIVED_MODEL_ARTIFACT_SOURCE_HASH_MISMATCH" in inspect.getsource(
        __import__(
            "automation_studio.gameplay_io_profiles",
            fromlist=["_inherit_relative_model_artifacts"],
        )._inherit_relative_model_artifacts
    )
