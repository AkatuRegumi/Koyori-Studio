from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2.models import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource, Position
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.model_resource_observer_profile_binding_product import (
    MODEL_OBSERVER_BINDING_CONTRACT,
    ModelObserverBindingError,
    inspect_model_observer_binding_context,
    model_observer_binding_authority_facts,
    submit_model_observer_binding,
)
from automation_studio.model_resource_registry import ModelResourceRegistry, resolve_observer_profile_resource

ROOT = Path(__file__).resolve().parents[1]


def _approved_model(tmp_path: Path, *, project_id: str = "tw4.demo") -> tuple[Path, str, str]:
    root = tmp_path / "training_job" / "model_resource"
    artifact = root / "models" / "best.pt"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"tw4-approved-yolo-model")
    sha = hashlib.sha256(artifact.read_bytes()).hexdigest()
    model_id = "model_resource:tw4_approved"
    project = BlueprintV2Project(
        name="TW4 approved model",
        entry_node="",
        resources=[
            BlueprintV2Resource(
                id="model_metadata:tw4_approved",
                resource_type="model_resource",
                name="TW4 approved YOLO",
                value={
                    "schema": "model_resource_metadata_v0_1",
                    "model_resource_id": model_id,
                    "model_role": "global_perception",
                    "scope": {"project_id": project_id},
                    "approval_status": "approved",
                    "approval_source": "manual",
                    "resource_revision": "rev-" + sha[:16],
                    "compatible_observer_types": ["yolo_detect"],
                    "artifact_descriptor": {
                        "kind": "yolo_local_artifact_v0_1",
                        "path": "models/best.pt",
                        "sha256": sha,
                        "backend_id": "ultralytics",
                        "device": "0",
                        "class_map": {"0": 0},
                        "dataset_snapshot_id": "training_snapshot.tw4",
                        "dataset_snapshot_hash": "sha256:" + "4" * 64,
                        "training_job_id": "training_job.tw4",
                    },
                },
            )
        ],
    )
    blueprint = root / "model_resource.blueprint_v2.json"
    save_blueprint_v2(project, blueprint)
    return blueprint, model_id, sha


def _target_blueprint(tmp_path: Path, *, project_id: str = "tw4.demo", two_yolo: bool = False) -> Path:
    observers = [
        {
            "observer_id": "enemy_yolo",
            "observer_type": "yolo_detect",
            "enabled": True,
            "params": {"confidence_threshold": 0.25, "iou_threshold": 0.45, "max_detections": 100, "class_filter": [0]},
            "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "enemy"},
        }
    ]
    if two_yolo:
        observers.append(
            {
                "observer_id": "loot_yolo",
                "observer_type": "yolo_detect",
                "enabled": True,
                "params": {},
                "output": {"kind": "entity_position", "entity_role": "entity", "entity_id": "loot"},
            }
        )
    project = BlueprintV2Project(
        name="TW4 target",
        entry_node="start",
        nodes=[
            BlueprintV2Node(id="start", spec="core.start", title="Start", position=Position(0, 0)),
            BlueprintV2Node(id="log", spec="core.log", title="Log", position=Position(200, 0), params={"message": "tw4"}),
            BlueprintV2Node(
                id="scene",
                spec="orchestrator.scene_state_source",
                title="Scene",
                position=Position(200, -140),
                params={
                    "source_id": "tw4_scene",
                    "required_fresh": False,
                    "observer_profile_id": "observer_profile:tw4",
                    "perception_profile": {},
                },
                enabled=False,
            ),
        ],
        edges=[BlueprintV2Edge(id="e", kind="exec", src_node="start", src_port="success", dst_node="log", dst_port="exec_in")],
        resources=[
            BlueprintV2Resource(
                id="observer_profile:tw4",
                resource_type="observer_profile",
                name="TW4 target ObserverProfile",
                value={
                    "profile_id": "observer_profile:tw4",
                    "schema_version": "unified_perception_profile_v0_2",
                    "source_id": "tw4_profile",
                    "coordinate_space": "window_client",
                    "frame_max_age_ms": 1000,
                    "event_ttl_ms": 1000,
                    "state_ttl_ms": 1000,
                    "target_loss_tolerance_frames": 0,
                    "minimum_confidence": 0.5,
                    "scope": {"project_id": project_id},
                    "observers": observers,
                },
            )
        ],
    )
    target = tmp_path / "target" / "tw4_target.blueprint_v2.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    save_blueprint_v2(project, target)
    return target


def _bind(model: Path, target: Path, model_id: str, *, observer_id: str = "enemy_yolo") -> dict[str, object]:
    context = inspect_model_observer_binding_context(model, target, model_resource_id=model_id)
    return submit_model_observer_binding(
        model,
        target,
        observer_profile_id="observer_profile:tw4",
        observer_id=observer_id,
        expected_model_resource_id=context["model_resource_id"],
        expected_resource_revision=context["resource_revision"],
        expected_artifact_sha256=context["artifact_sha256"],
        expected_model_blueprint_sha256=context["model_blueprint_sha256"],
        expected_target_blueprint_sha256=context["target_blueprint_sha256"],
        reason="explicit TW4 acceptance",
    )


def test_tw4_context_lists_only_compatible_model_backed_observers(tmp_path: Path) -> None:
    model, model_id, sha = _approved_model(tmp_path)
    target = _target_blueprint(tmp_path, two_yolo=True)
    context = inspect_model_observer_binding_context(model, target, model_resource_id=model_id)
    assert context["model_resource_id"] == model_id
    assert context["artifact_sha256"] == sha
    assert context["resource_revision"].startswith("rev-")
    profile = context["observer_profiles"][0]
    assert profile["observer_profile_id"] == "observer_profile:tw4"
    assert [item["observer_id"] for item in profile["compatible_observers"]] == ["enemy_yolo", "loot_yolo"]
    assert profile["model_bindings"] == []


def test_tw4_context_filters_scope_incompatible_profiles_before_submit(tmp_path: Path) -> None:
    model, model_id, _sha = _approved_model(tmp_path, project_id="source.project")
    target = _target_blueprint(tmp_path, project_id="different.project")
    context = inspect_model_observer_binding_context(model, target, model_resource_id=model_id)
    profile = context["observer_profiles"][0]
    assert profile["scope_compatible"] is False
    assert profile["compatible_observers"] == []
    with pytest.raises(ModelObserverBindingError, match="MODEL_BIND_OBSERVER_INCOMPATIBLE"):
        _bind(model, target, model_id)


def test_tw4_explicit_binding_imports_exact_artifact_and_compiles_canonical_saved_blueprint(tmp_path: Path) -> None:
    model, model_id, sha = _approved_model(tmp_path)
    target = _target_blueprint(tmp_path)
    receipt = _bind(model, target, model_id)
    assert receipt["state"] == "committed"
    assert receipt["operator_kind"] == "human"
    assert receipt["standard_validator_passed"] is True
    assert receipt["canonical_compiler_passed"] is True
    assert receipt["runtime_run_started"] is False
    assert receipt["model_loaded"] is False
    assert receipt["model_inference"] is False
    assert receipt["runtime_model_replaced"] is False
    assert Path(str(receipt["receipt_path"])).is_file()

    project = load_blueprint_v2(target)
    metadata = ModelResourceRegistry.from_project(project).resolve(model_id)
    assert metadata.approval_status == "approved"
    assert metadata.resource_revision == receipt["resource_revision"]
    descriptor = dict(metadata.artifact_descriptor)
    assert descriptor["sha256"] == sha
    copied = target.parent / descriptor["path"]
    assert copied.is_file()
    assert hashlib.sha256(copied.read_bytes()).hexdigest() == sha

    resolved = resolve_observer_profile_resource(project, "observer_profile:tw4")
    assert len(resolved.compiled_model_bindings) == 1
    binding = dict(resolved.compiled_model_bindings[0])
    assert binding["observer_id"] == "enemy_yolo"
    assert binding["model_resource_id"] == model_id
    assert binding["approval_status"] == "approved"

    compiled = compile_saved_blueprint_product(target)
    scene = compiled.plan.node_map()["scene"]
    assert scene.params["compiled_model_bindings"][0]["model_resource_id"] == model_id
    serialized = json.dumps(compiled.plan.to_dict(), ensure_ascii=False, sort_keys=True)
    assert "models/best.pt" not in serialized
    assert not any(resource.resource_type in {"model_resource", "observer_profile"} for resource in compiled.plan.resources)


def test_tw4_requires_approved_model_and_exact_target_identity(tmp_path: Path) -> None:
    model, model_id, _sha = _approved_model(tmp_path)
    target = _target_blueprint(tmp_path)
    source_project = load_blueprint_v2(model)
    source_project.resources[0].value.update({"approval_status": "draft", "approval_source": ""})
    save_blueprint_v2(source_project, model)
    with pytest.raises(ModelObserverBindingError, match="MODEL_BIND_MODEL_NOT_APPROVED"):
        inspect_model_observer_binding_context(model, target, model_resource_id=model_id)

    model, model_id, _sha = _approved_model(tmp_path / "fresh")
    target = _target_blueprint(tmp_path / "fresh")
    context = inspect_model_observer_binding_context(model, target, model_resource_id=model_id)
    target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ModelObserverBindingError, match="MODEL_BIND_STALE_IDENTITY"):
        submit_model_observer_binding(
            model,
            target,
            observer_profile_id="observer_profile:tw4",
            observer_id="enemy_yolo",
            expected_model_resource_id=context["model_resource_id"],
            expected_resource_revision=context["resource_revision"],
            expected_artifact_sha256=context["artifact_sha256"],
            expected_model_blueprint_sha256=context["model_blueprint_sha256"],
            expected_target_blueprint_sha256=context["target_blueprint_sha256"],
        )


def test_tw4_does_not_silently_replace_existing_observer_binding(tmp_path: Path) -> None:
    model, model_id, _sha = _approved_model(tmp_path)
    target = _target_blueprint(tmp_path)
    first = _bind(model, target, model_id)
    receipt_path = Path(str(first["receipt_path"]))
    receipt_bytes_before = receipt_path.read_bytes()
    target_bytes_before = target.read_bytes()
    context = inspect_model_observer_binding_context(model, target, model_resource_id=model_id)
    second = submit_model_observer_binding(
        model,
        target,
        observer_profile_id="observer_profile:tw4",
        observer_id="enemy_yolo",
        expected_model_resource_id=context["model_resource_id"],
        expected_resource_revision=context["resource_revision"],
        expected_artifact_sha256=context["artifact_sha256"],
        expected_model_blueprint_sha256=context["model_blueprint_sha256"],
        expected_target_blueprint_sha256=context["target_blueprint_sha256"],
    )
    assert second["binding_id"] == first["binding_id"]
    assert second["idempotent_replay"] is True
    assert receipt_path.read_bytes() == receipt_bytes_before
    assert target.read_bytes() == target_bytes_before

    project = load_blueprint_v2(target)
    profile = next(item for item in project.resources if item.resource_type == "observer_profile")
    profile.value["model_bindings"][0]["model_resource_id"] = "model_resource:some_other_model"
    save_blueprint_v2(project, target)
    context2 = inspect_model_observer_binding_context(model, target, model_resource_id=model_id)
    with pytest.raises(ModelObserverBindingError, match="MODEL_BIND_OBSERVER_SLOT_OCCUPIED"):
        submit_model_observer_binding(
            model,
            target,
            observer_profile_id="observer_profile:tw4",
            observer_id="enemy_yolo",
            expected_model_resource_id=context2["model_resource_id"],
            expected_resource_revision=context2["resource_revision"],
            expected_artifact_sha256=context2["artifact_sha256"],
            expected_model_blueprint_sha256=context2["model_blueprint_sha256"],
            expected_target_blueprint_sha256=context2["target_blueprint_sha256"],
        )


def test_tw4_authority_is_saved_blueprint_binding_only() -> None:
    assert "explicit_human_approved_modelresource_to_existing_observerprofile_saved_blueprint_binding" in MODEL_OBSERVER_BINDING_CONTRACT
    facts = model_observer_binding_authority_facts()
    assert facts["explicit_human_saved_blueprint_binding_authority"] is True
    assert facts["approved_model_required"] is True
    assert facts["standard_blueprint_validator_required"] is True
    assert facts["canonical_saved_blueprint_compiler_required"] is True
    for key in (
        "runtime_plan_authority",
        "product_runner_authority",
        "runtime_model_replacement_authority",
        "model_loading_authority",
        "model_inference_authority",
        "capture_session_authority",
        "input_authority",
        "automatic_binding",
        "automatic_model_promotion",
    ):
        assert facts[key] is False


def test_v4353_release_contract_does_not_pin_exact_app_version_equality() -> None:
    path = Path(__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    offenders: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name):
            if node.left.id == "APP_VERSION" and any(isinstance(op, ast.Eq) for op in node.ops):
                offenders.append(node.lineno)
    assert offenders == []
