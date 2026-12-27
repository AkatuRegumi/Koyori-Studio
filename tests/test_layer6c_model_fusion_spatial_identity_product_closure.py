from __future__ import annotations

from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings
import hashlib
import json
import shutil
from pathlib import Path
from unittest.mock import patch

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
from automation_studio.evidence_fusion import EvidenceFusionEngine, EvidenceFusionProfile
from automation_studio.evidence_resolution import ACCEPTED, EvidenceResolutionProfile, EvidenceResolver
from automation_studio.generic_capture_source_window_binding_v4246 import _StaticProvider, _WindowService, _toy_window
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult

BASE_FIXTURE = Path("examples/reactive_approved_yolo_runtime_layer6a.blueprint_v2.json")
BASE_ARTIFACT = Path("examples/models/layer6a_fake_yolo.pt")
TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


def _manifest(frame_id: str = "frame:1") -> dict:
    return {
        "frame_id": frame_id,
        "frame_age_ms": 0,
        "backend_id": "mss_window_client",
        "backend_generation": 7,
        "device_generation": 11,
        "window_generation": 13,
        "source_generation": 17,
        "materialization_id": "materialization:layer6c",
    }


def _envelope(
    event_id: str,
    *,
    observer_id: str,
    model_resource_id: str,
    model_role: str,
    entity_id: str,
    x: float,
    y: float,
    width: float = 20,
    height: float = 20,
    confidence: float = 0.9,
    frame_id: str = "frame:1",
) -> dict:
    return {
        "event_id": event_id,
        "run_id": "layer6c-replay",
        "frame_id": frame_id,
        "source": "layer6c_stack",
        "source_node": observer_id,
        "source_op": "yolo_detect",
        "source_type": "observer",
        "scope": "perception",
        "state": "observed",
        "timestamp_monotonic": 1.0,
        "expires_at_monotonic": 3.0,
        "coordinate_space": "window_content",
        "payload": {
            "matched": True,
            "confidence": confidence,
            "score": confidence,
            "point": {"x": x + width / 2.0, "y": y + height / 2.0},
            "box": {"x": x, "y": y, "width": width, "height": height},
            "entity_id": entity_id,
            "output": {
                "kind": "entity_position",
                "entity_role": "target",
                "entity_id": entity_id,
                "scene_path": "",
                "present_value": True,
                "measurement_unit": "ratio",
            },
        },
        "target_provenance": {
            "observer_id": observer_id,
            "observer_type": "yolo_detect",
            "model_resource_id": model_resource_id,
            "model_role": model_role,
            "model_scope": {"scene_id": "arena"},
            "resource_revision": f"revision:{model_resource_id}",
            "backend_id": "mss_window_client",
            "backend_generation": 7,
            "device_generation": 11,
            "window_generation": 13,
            "source_generation": 17,
            "materialization_id": "materialization:layer6c",
        },
    }


def _resolver() -> EvidenceResolver:
    return EvidenceResolver(EvidenceResolutionProfile.from_dict({
        "profile_id": "layer6c_replay_resolution",
        "required_coordinate_space": "window_content",
        "max_evidence_age_ms": 2000,
        "minimum_confidence": 0.1,
    }))


def _fusion_profile(**overrides) -> EvidenceFusionProfile:
    payload = {
        "profile_id": "layer6c_spatial_fusion",
        "entity_association_mode": "spatial_iou",
        "entity_association_iou_threshold": 0.4,
        "model_role_priorities": {"room_perception": 20, "global_perception": 0},
        "position_merge_distance_px": 8,
        "position_conflict_mode": "held",
        "presence_conflict_mode": "priority_winner",
    }
    payload.update(overrides)
    return EvidenceFusionProfile.from_dict(payload)


def test_replay_spatial_association_merges_same_object_across_models_and_preserves_provenance():
    resolver = _resolver()
    manifest = _manifest()
    global_event = _envelope(
        "event:global:a", observer_id="global_model", model_resource_id="model:global",
        model_role="global_perception", entity_id="target:global-instance", x=10, y=10, confidence=0.84,
    )
    room_event = _envelope(
        "event:room:a", observer_id="room_model", model_resource_id="model:room",
        model_role="room_perception", entity_id="target:room-instance", x=12, y=11, confidence=0.92,
    )
    resolved = resolver.resolve([global_event, room_event], frame_manifest=manifest, now_monotonic=1.1)
    assert all(item.status == ACCEPTED for item in resolved)
    assert all(item.resolved_bbox for item in resolved)
    assert {item.source_provenance[0]["model_resource_id"] for item in resolved} == {"model:global", "model:room"}

    engine = EvidenceFusionEngine(_fusion_profile())
    forward = [item.to_dict() for item in engine.fuse(resolved)]
    reverse = [item.to_dict() for item in engine.fuse(list(reversed(resolved)))]
    assert forward == reverse
    assert len(forward) == 1
    fused = forward[0]
    assert fused["status"] == ACCEPTED
    assert fused["source_count"] == 2
    assert set(fused["source_observer_ids"]) == {"global_model", "room_model"}
    assert {row["model_resource_id"] for row in fused["source_provenance"]} == {"model:global", "model:room"}
    assert fused["fusion_method"] == "spatial_iou_then_confidence_priority_weighted_mean"
    assert fused["resolution_reason"] == "fused_same_object_spatial_iou"
    assert fused["resolved_bbox"] is not None
    assert fused["conflict_details"]["association_mode"] == "spatial_iou"
    assert fused["conflict_details"]["minimum_anchor_iou"] >= 0.4


def test_spatial_association_is_one_to_one_and_does_not_merge_same_observer_instances():
    resolver = _resolver()
    manifest = _manifest()
    events = [
        _envelope("g:a", observer_id="global", model_resource_id="model:g", model_role="global_perception", entity_id="g:a", x=10, y=10),
        _envelope("g:b", observer_id="global", model_resource_id="model:g", model_role="global_perception", entity_id="g:b", x=100, y=100),
        _envelope("r:a", observer_id="room", model_resource_id="model:r", model_role="room_perception", entity_id="r:a", x=12, y=11),
        _envelope("r:b", observer_id="room", model_resource_id="model:r", model_role="room_perception", entity_id="r:b", x=98, y=101),
    ]
    resolved = resolver.resolve(events, frame_manifest=manifest, now_monotonic=1.1)
    fused = EvidenceFusionEngine(_fusion_profile()).fuse(resolved)
    assert len(fused) == 2
    assert all(item.source_count == 2 for item in fused)
    assert all(len(set(item.source_observer_ids)) == 2 for item in fused)
    centers = sorted(round(float(item.resolved_position["x"])) for item in fused if item.resolved_position)
    assert centers[0] < 40 and centers[1] > 90


def test_model_role_priority_controls_explicit_position_conflict_winner():
    resolver = _resolver()
    manifest = _manifest()
    events = [
        _envelope("global", observer_id="global", model_resource_id="model:g", model_role="global_perception", entity_id="g", x=10, y=10),
        _envelope("room", observer_id="room", model_resource_id="model:r", model_role="room_perception", entity_id="r", x=12, y=10),
    ]
    resolved = resolver.resolve(events, frame_manifest=manifest, now_monotonic=1.1)
    engine = EvidenceFusionEngine(_fusion_profile(position_merge_distance_px=1.0, position_conflict_mode="priority_winner"))
    fused = engine.fuse(resolved)
    assert len(fused) == 1
    item = fused[0]
    assert item.status == ACCEPTED
    assert item.resolution_reason == "position_conflict_priority_winner"
    assert item.selected_source_event_id == "room"
    assert item.resolved_position == resolved[1].resolved_position
    assert item.conflict_details["source_model_roles"][0] == "room_perception"


def _write_product_fixture(root: Path) -> Path:
    payload = json.loads(BASE_FIXTURE.read_text(encoding="utf-8"))
    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    for name in ("global.pt", "room.pt"):
        shutil.copy2(BASE_ARTIFACT, models / name)

    profile_resource = next(item for item in payload["resources"] if item["resource_type"] == "observer_profile")
    profile_resource["id"] = "observer_profile:layer6c_stack"
    profile = profile_resource["value"]
    profile["profile_id"] = "observer_profile:layer6c_stack"
    profile["source_id"] = "layer6c_stack"
    profile["scope"] = {"project_id": "layer6c", "scene_id": "arena"}
    profile.pop("model_binding", None)
    profile["model_bindings"] = [
        {"observer_id": "global_model", "model_resource_id": "model:global", "model_role": "global_perception", "scope": profile["scope"]},
        {"observer_id": "room_model", "model_resource_id": "model:room", "model_role": "room_perception", "scope": profile["scope"]},
    ]
    profile["observers"] = [
        {
            "observer_id": "global_model", "observer_type": "yolo_detect", "enabled": True,
            "params": {"confidence_threshold": 0.1, "iou_threshold": 0.45, "max_detections": 8, "class_filter": [0]},
            "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "global_target"},
        },
        {
            "observer_id": "room_model", "observer_type": "yolo_detect", "enabled": True,
            "params": {"confidence_threshold": 0.1, "iou_threshold": 0.45, "max_detections": 8, "class_filter": [0]},
            "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "room_target"},
        },
    ]

    scene = next(item for item in payload["nodes"] if item["id"] == "scene_source")
    scene["params"]["observer_profile_id"] = "observer_profile:layer6c_stack"
    scene["params"]["evidence_fusion_profile"] = {
        "schema_version": "evidence_fusion_profile_v0_1",
        "profile_id": "layer6c_spatial_fusion",
        "entity_association_mode": "spatial_iou",
        "entity_association_iou_threshold": 0.4,
        "model_role_priorities": {"room_perception": 20, "global_perception": 0},
        "position_merge_distance_px": 8.0,
        "position_conflict_mode": "held",
    }

    base_model = next(item for item in payload["resources"] if item["resource_type"] == "model_resource")
    base_model["id"] = "model_metadata:global"
    base_model["value"] = {
        "schema": "model_resource_metadata_v0_1",
        "model_resource_id": "model:global",
        "model_role": "global_perception",
        "scope": profile["scope"],
        "approval_status": "approved",
        "approval_source": "saved_explicit_metadata",
        "resource_revision": "rev-global",
        "compatible_observer_types": ["yolo_detect"],
        "artifact_descriptor": {
            "kind": "yolo_local_artifact_v0_1",
            "path": "models/global.pt",
            "sha256": hashlib.sha256((models / "global.pt").read_bytes()).hexdigest(),
            "backend_id": "ultralytics",
            "device": "cpu",
            "class_map": {"0": 0},
            "dataset_snapshot_id": "global",
            "dataset_snapshot_hash": "sha256:" + "1" * 64,
            "training_job_id": "global",
        },
    }
    room = json.loads(json.dumps(base_model))
    room["id"] = "model_metadata:room"
    room["value"]["model_resource_id"] = "model:room"
    room["value"]["model_role"] = "room_perception"
    room["value"]["resource_revision"] = "rev-room"
    room["value"]["artifact_descriptor"]["path"] = "models/room.pt"
    room["value"]["artifact_descriptor"]["sha256"] = hashlib.sha256((models / "room.pt").read_bytes()).hexdigest()
    room["value"]["artifact_descriptor"]["dataset_snapshot_id"] = "room"
    room["value"]["artifact_descriptor"]["dataset_snapshot_hash"] = "sha256:" + "2" * 64
    room["value"]["artifact_descriptor"]["training_job_id"] = "room"
    payload["resources"].append(room)

    out = root / "layer6c.blueprint_v2.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


class _OverlapPersistentSession:
    instances: list["_OverlapPersistentSession"] = []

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
        is_room = self.model_path.name == "room.pt"
        box = {"x": 12, "y": 11, "width": 20, "height": 20} if is_room else {"x": 10, "y": 10, "width": 20, "height": 20}
        return YOLOBackendResult(
            ok=True,
            detections=[{"label": "target", "class_id": 0, "confidence": 0.92 if is_room else 0.84, "box": box}],
            backend_id="ultralytics",
            model_id=str(self.model_path),
            detail="layer6c overlapping fake model",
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


def test_canonical_product_preserves_model_provenance_and_fuses_overlapping_model_instances(tmp_path: Path, monkeypatch):
    project = _write_product_fixture(tmp_path)
    admit_all_ready_runtime_model_bindings(project, reason="RM2 migration of sealed Layer6 runtime fixture")
    provider = _StaticProvider("mss_window_client", width=48, height=48, rgb=bytes((0, 255, 0)) * (48 * 48))
    service = _WindowService([_toy_window(width=48, height=48, title=TOY_TITLE, hwnd=6603)])
    import automation_studio.approved_model_runtime_product as model_module

    _OverlapPersistentSession.instances.clear()
    monkeypatch.setattr(model_module, "PersistentUltralyticsYOLOSession", _OverlapPersistentSession)
    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=provider):
        run = run_saved_blueprint_product(
            project,
            services=RuntimeServiceBundle(capture_window_service=service),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=5000,
            run_timeout_ms=30000,
            skip_wait=True,
        )

    assert run.result.ok
    perception = dict(run.service_diagnostics.get("capture_backend_product", {}).get("perception", {}) or {})
    cycle = dict(perception.get("last_cycle", {}) or {})
    raw_events = list(cycle.get("raw_detection_events", []) or [])
    resolved = list(cycle.get("resolved_evidence", []) or [])
    fusion_summary = dict(cycle.get("fusion_summary", {}) or {})

    assert len(raw_events) == 2
    assert {event["target_provenance"]["model_resource_id"] for event in raw_events} == {"model:global", "model:room"}
    assert {event["target_provenance"]["model_role"] for event in raw_events} == {"global_perception", "room_perception"}
    accepted = [item for item in resolved if item.get("status") == ACCEPTED]
    assert len(accepted) == 1
    fused = accepted[0]
    assert fused["source_count"] == 2
    assert fused["fusion_method"] == "spatial_iou_then_confidence_priority_weighted_mean"
    assert {row["model_resource_id"] for row in fused["source_provenance"]} == {"model:global", "model:room"}
    assert fusion_summary["spatial_association_group_count"] == 1
    assert perception.get("active_lease_count") == 0
    assert all(item.closed for item in _OverlapPersistentSession.instances)
