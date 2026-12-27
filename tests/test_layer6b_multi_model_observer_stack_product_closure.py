from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.generic_capture_source_window_binding_v4246 import _StaticProvider, _WindowService, _toy_window
from automation_studio.model_resource_registry import MODEL_RESOURCE_NOT_APPROVED
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from automation_studio.unified_perception import DeclarativeObserverProfile, UnifiedPerceptionProfile

BASE_FIXTURE = Path("examples/reactive_approved_yolo_runtime_layer6a.blueprint_v2.json")
BASE_ARTIFACT = Path("examples/models/layer6a_fake_yolo.pt")
TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


def _write_layer6b_project(root: Path, *, second_approval: str = "approved") -> Path:
    payload = json.loads(BASE_FIXTURE.read_text(encoding="utf-8"))
    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    global_path = models / "layer6b_global.pt"
    room_path = models / "layer6b_room.pt"
    shutil.copy2(BASE_ARTIFACT, global_path)
    shutil.copy2(BASE_ARTIFACT, room_path)
    global_hash = hashlib.sha256(global_path.read_bytes()).hexdigest()
    room_hash = hashlib.sha256(room_path.read_bytes()).hexdigest()

    profile_resource = next(item for item in payload["resources"] if item["resource_type"] == "observer_profile")
    profile_resource["id"] = "observer_profile:layer6b_stack"
    profile = profile_resource["value"]
    profile["profile_id"] = "observer_profile:layer6b_stack"
    profile["source_id"] = "layer6b_model_stack_observer"
    profile["scope"] = {"project_id": "layer6b_fixture", "scene_id": "arena"}
    profile.pop("model_binding", None)
    profile["model_bindings"] = [
        {
            "observer_id": "global_target_model",
            "model_resource_id": "model_resource:layer6b_global",
            "model_role": "global_perception",
            "scope": {"project_id": "layer6b_fixture", "scene_id": "arena"},
        },
        {
            "observer_id": "room_entity_model",
            "model_resource_id": "model_resource:layer6b_room",
            "model_role": "room_perception",
            "scope": {"project_id": "layer6b_fixture", "scene_id": "arena"},
        },
    ]
    profile["observers"] = [
        {
            "observer_id": "global_target_model",
            "observer_type": "yolo_detect",
            "enabled": True,
            "params": {"confidence_threshold": 0.1, "iou_threshold": 0.45, "max_detections": 8, "class_filter": [0]},
            "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "global_target"},
        },
        {
            "observer_id": "room_entity_model",
            "observer_type": "yolo_detect",
            "enabled": True,
            "params": {"confidence_threshold": 0.2, "iou_threshold": 0.45, "max_detections": 8, "class_filter": [0]},
            "output": {"kind": "entity_position", "entity_role": "entity", "entity_id": "room_entity"},
        },
    ]

    payload["nodes"] = [dict(item) for item in payload["nodes"]]
    scene = next(item for item in payload["nodes"] if item["id"] == "scene_source")
    scene["params"]["observer_profile_id"] = "observer_profile:layer6b_stack"
    scene["params"]["evidence_fusion_profile"] = {
        "schema_version": "evidence_fusion_profile_v0_1",
        "profile_id": "layer6b_existing_generic_fusion",
        "observer_id_priorities": {"room_entity_model": 10},
        "position_merge_distance_px": 8.0,
        "position_conflict_mode": "held",
    }

    base_model = next(item for item in payload["resources"] if item["resource_type"] == "model_resource")
    base_model["id"] = "model_metadata:layer6b_global"
    base_model["value"] = {
        "schema": "model_resource_metadata_v0_1",
        "model_resource_id": "model_resource:layer6b_global",
        "model_role": "global_perception",
        "scope": {"project_id": "layer6b_fixture", "scene_id": "arena"},
        "approval_status": "approved",
        "approval_source": "saved_explicit_metadata",
        "resource_revision": "rev-global-0001",
        "compatible_observer_types": ["yolo_detect"],
        "artifact_descriptor": {
            "kind": "yolo_local_artifact_v0_1",
            "path": "models/layer6b_global.pt",
            "sha256": global_hash,
            "backend_id": "ultralytics",
            "device": "cpu",
            "class_map": {"0": 0},
            "dataset_snapshot_id": "layer6b_global",
            "dataset_snapshot_hash": "sha256:" + "1" * 64,
            "training_job_id": "layer6b_global",
        },
    }
    second = json.loads(json.dumps(base_model))
    second["id"] = "model_metadata:layer6b_room"
    second["value"]["model_resource_id"] = "model_resource:layer6b_room"
    second["value"]["model_role"] = "room_perception"
    second["value"]["resource_revision"] = "rev-room-0001"
    second["value"]["approval_status"] = second_approval
    second["value"]["approval_source"] = "saved_explicit_metadata" if second_approval == "approved" else ""
    second["value"]["artifact_descriptor"]["path"] = "models/layer6b_room.pt"
    second["value"]["artifact_descriptor"]["sha256"] = room_hash
    second["value"]["artifact_descriptor"]["dataset_snapshot_id"] = "layer6b_room"
    second["value"]["artifact_descriptor"]["dataset_snapshot_hash"] = "sha256:" + "2" * 64
    second["value"]["artifact_descriptor"]["training_job_id"] = "layer6b_room"
    payload["resources"].append(second)

    out = root / "layer6b.blueprint_v2.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def test_model_bindings_profile_is_typed_observer_scoped_and_legacy_exclusive():
    payload = {
        "schema_version": "unified_perception_profile_v0_2",
        "source_id": "stack",
        "scope": {"scene": "arena"},
        "observers": [
            {
                "observer_id": "a", "observer_type": "yolo_detect", "params": {},
                "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "a"},
            },
            {
                "observer_id": "b", "observer_type": "yolo_detect", "params": {},
                "output": {"kind": "entity_position", "entity_role": "entity", "entity_id": "b"},
            },
        ],
        "model_bindings": [
            {"observer_id": "a", "model_resource_id": "model:a", "model_role": "global"},
            {"observer_id": "b", "model_resource_id": "model:b", "model_role": "room"},
        ],
    }
    profile = UnifiedPerceptionProfile.from_dict(payload)
    assert [item["observer_id"] for item in profile.model_bindings] == ["a", "b"]
    assert profile.to_dict()["model_bindings"][0]["scope"] == {"scene": "arena"}

    bad = dict(payload)
    bad["model_binding"] = {"model_resource_id": "model:a", "model_role": "global"}
    with pytest.raises(ValueError, match="not both"):
        UnifiedPerceptionProfile.from_dict(bad)

    duplicate = json.loads(json.dumps(payload))
    duplicate["model_bindings"][1]["observer_id"] = "a"
    with pytest.raises(ValueError, match="duplicate observer_id"):
        UnifiedPerceptionProfile.from_dict(duplicate)

    non_model = json.loads(json.dumps(payload))
    non_model["observers"][1] = {
        "observer_id": "b", "observer_type": "rgb_color_region", "params": {"target_rgb": [0, 255, 0]},
        "output": {"kind": "entity_position", "entity_role": "entity", "entity_id": "b"},
    }
    with pytest.raises(ValueError, match="not model-backed"):
        UnifiedPerceptionProfile.from_dict(non_model)


def test_standard_compiler_emits_sanitized_multi_model_bindings(tmp_path: Path):
    project = _write_layer6b_project(tmp_path)
    compiled = compile_saved_blueprint_product(project)
    node = compiled.plan.node_map()["scene_source"]
    bindings = list(node.params.get("compiled_model_bindings", []) or [])
    assert len(bindings) == 2
    assert {item["observer_id"] for item in bindings} == {"global_target_model", "room_entity_model"}
    assert {item["model_resource_id"] for item in bindings} == {
        "model_resource:layer6b_global", "model_resource:layer6b_room"
    }
    for item in bindings:
        assert set(item) == {
            "observer_profile_id", "observer_id", "model_resource_id", "model_role",
            "scope", "approval_status", "resource_revision",
        }
        assert "path" not in item and "sha256" not in item and "backend_id" not in item and "device" not in item
    assert "compiled_model_binding" not in node.params


def test_any_unapproved_model_in_stack_fails_closed_in_standard_compiler(tmp_path: Path):
    project = _write_layer6b_project(tmp_path, second_approval="draft")
    with pytest.raises(ValueError) as exc:
        compile_saved_blueprint_product(project)
    assert MODEL_RESOURCE_NOT_APPROVED in str(exc.value)


class _StackFakePersistentSession:
    instances: list["_StackFakePersistentSession"] = []

    def __init__(self, *, model_path, model_sha256, device="auto", project_root=None, **_kwargs):
        self.model_path = Path(model_path)
        self.model_sha256 = str(model_sha256)
        self.device = str(device)
        self.project_root = Path(project_root).resolve()
        self.request_count = 0
        self.closed = False
        self.__class__.instances.append(self)

    def detect_rgb(self, _payload: bytes, **_kwargs) -> YOLOBackendResult:
        self.request_count += 1
        is_room = "room" in self.model_path.name
        box = {"x": 10, "y": 8, "width": 4, "height": 4} if is_room else {"x": 2, "y": 3, "width": 5, "height": 6}
        return YOLOBackendResult(
            ok=True,
            detections=[{"label": "target", "class_id": 0, "confidence": 0.9 if is_room else 0.85, "box": box}],
            backend_id="ultralytics",
            model_id=str(self.model_path),
            detail="layer6b fake stack session",
            raw={"model_load_count": 1, "process_start_count": 1},
        )

    def close(self):
        self.closed = True

    def summary(self):
        return {
            "process_start_count": 1,
            "model_load_count": 1,
            "request_count": self.request_count,
            "worker_reverified_model_hash": True,
            "worker_alive": not self.closed,
            "closed": self.closed,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "capture_session_authority": False,
            "model_approval_authority": False,
            "automatic_model_promotion": False,
        }


def test_canonical_product_materializes_two_approved_models_once_and_routes_shared_evidence_path(tmp_path: Path, monkeypatch):
    project = _write_layer6b_project(tmp_path)
    admit_all_ready_runtime_model_bindings(project, reason="RM2 migration of sealed Layer6 runtime fixture")
    provider = _StaticProvider("mss_window_client", width=16, height=16, rgb=bytes((0, 255, 0)) * 256)
    service = _WindowService([_toy_window(width=16, height=16, title=TOY_TITLE, hwnd=6602)])
    import automation_studio.approved_model_runtime_product as model_module

    _StackFakePersistentSession.instances.clear()
    monkeypatch.setattr(model_module, "PersistentUltralyticsYOLOSession", _StackFakePersistentSession)
    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=provider):
        run = run_saved_blueprint_product(
            project,
            services=RuntimeServiceBundle(capture_window_service=service),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=5000,
            run_timeout_ms=30000,
            skip_wait=True,
        )

    model = dict(run.service_diagnostics.get("approved_model_runtime", {}) or {})
    perception = dict(run.service_diagnostics.get("capture_backend_product", {}).get("perception", {}) or {})
    cycle = dict(perception.get("last_cycle", {}) or {})
    scene = dict(perception.get("last_scene_state", {}) or {})
    published = list(cycle.get("published", []) or [])

    assert run.result.ok
    assert model["model_count"] == 2 and model["observer_binding_count"] == 2 and model["session_count"] == 2
    assert model["process_start_count"] == 2 and model["model_load_count"] == 2
    assert model["inference_count"] >= 2 and model["detection_count"] >= 2
    assert set(model["observer_ids"]) == {"global_target_model", "room_entity_model"}
    assert model["model_output_direct_action"] is False and model["real_input"] is False
    assert model["runner_authority"] is False and model["input_authority"] is False
    assert {item.get("envelope", {}).get("source_node") for item in published} == {
        "global_target_model", "room_entity_model"
    }
    assert all(item.get("envelope", {}).get("source_op") == "yolo_detect" for item in published)
    assert cycle.get("resolved_evidence")
    assert scene.get("navigation", {}).get("target_visible") is True
    assert perception.get("active_lease_count") == 0
    assert len(_StackFakePersistentSession.instances) == 2
    assert all(item.closed for item in _StackFakePersistentSession.instances)

    product_root = Path(model_module.__file__).resolve().parents[1]
    assert all(item.project_root == product_root for item in _StackFakePersistentSession.instances)
    assert (product_root / "training_workers" / "ultralytics_yolo_persistent_worker.py").is_file()
