from __future__ import annotations

from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings
import hashlib
import json
import shutil
from pathlib import Path
from unittest.mock import patch

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
from automation_studio.evidence_fusion import EvidenceFusionEngine, EvidenceFusionProfile
from automation_studio.evidence_resolution import ACCEPTED, HELD, REJECTED, EvidenceResolutionProfile, EvidenceResolver
from automation_studio.generic_capture_source_window_binding_v4246 import _StaticProvider, _WindowService, _toy_window
from automation_studio.resolved_evidence_scene_projection import ResolvedEvidenceSceneProjector
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult

BASE_FIXTURE = Path("examples/reactive_approved_yolo_runtime_layer6a.blueprint_v2.json")
BASE_ARTIFACT = Path("examples/models/layer6a_fake_yolo.pt")
TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


def _manifest(frame_id: str) -> dict:
    return {
        "frame_id": frame_id,
        "frame_age_ms": 0,
        "backend_id": "mss_window_client",
        "backend_generation": 7,
        "device_generation": 11,
        "window_generation": 13,
        "source_generation": 17,
        "materialization_id": "materialization:layer6d",
    }


def _event(
    event_id: str,
    *,
    frame_id: str,
    observer_id: str = "observer",
    model_resource_id: str = "model:a",
    model_role: str = "global_perception",
    model_scope: dict | None = None,
    class_id: int = 0,
    confidence: float = 0.9,
    x: float = 10,
    y: float = 10,
    entity_id: str | None = None,
) -> dict:
    return {
        "event_id": event_id,
        "run_id": "layer6d",
        "frame_id": frame_id,
        "source": "layer6d",
        "source_node": observer_id,
        "source_op": "yolo_detect",
        "source_type": "observer",
        "scope": "perception",
        "state": "observed",
        "timestamp_monotonic": float(int(frame_id) if frame_id.isdigit() else 1),
        "expires_at_monotonic": 100.0,
        "coordinate_space": "window_content",
        "payload": {
            "matched": True,
            "confidence": confidence,
            "score": confidence,
            "class_id": class_id,
            "model_class_id": class_id,
            "class_label": f"class-{class_id}",
            "point": {"x": x + 10, "y": y + 10},
            "box": {"x": x, "y": y, "width": 20, "height": 20},
            "entity_id": entity_id or f"target:{event_id}",
            "output": {
                "kind": "entity_position",
                "entity_role": "target",
                "entity_id": entity_id or f"target:{event_id}",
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
            "model_scope": dict(model_scope or {"project_id": "layer6d", "scene_id": "arena"}),
            "resource_revision": f"rev:{model_resource_id}",
            "backend_id": "mss_window_client",
            "backend_generation": 7,
            "device_generation": 11,
            "window_generation": 13,
            "source_generation": 17,
            "materialization_id": "materialization:layer6d",
        },
    }


def _resolver(minimum_confidence: float = 0.1) -> EvidenceResolver:
    return EvidenceResolver(EvidenceResolutionProfile.from_dict({
        "profile_id": "layer6d-resolution",
        "required_coordinate_space": "window_content",
        "max_evidence_age_ms": 100000,
        "minimum_confidence": minimum_confidence,
        "low_confidence_status": HELD,
    }))


def _resolve(events: list[dict], frame_id: str, *, minimum_confidence: float = 0.1):
    return _resolver(minimum_confidence).resolve(events, frame_manifest=_manifest(frame_id), now_monotonic=float(int(frame_id)) + 0.01)


def _profile(**updates) -> EvidenceFusionProfile:
    payload = {
        "profile_id": "layer6d-fusion",
        "entity_association_mode": "spatial_iou",
        "entity_association_iou_threshold": 0.4,
        "position_merge_distance_px": 8,
        "position_conflict_mode": HELD,
        "class_disagreement_mode": HELD,
        "model_role_conflict_mode": HELD,
        "scope_mismatch_mode": REJECTED,
    }
    payload.update(updates)
    return EvidenceFusionProfile.from_dict(payload)


def test_structured_detector_class_disagreement_is_held_before_scene_state_commit():
    resolved = _resolve([
        _event("global", frame_id="1", observer_id="global", model_resource_id="model:g", class_id=0, x=10, y=10),
        _event("room", frame_id="1", observer_id="room", model_resource_id="model:r", model_role="room_perception", class_id=1, x=12, y=11),
    ], "1")
    assert {row["class_id"] for item in resolved for row in item.source_provenance} == {0, 1}

    fused = EvidenceFusionEngine(_profile()).fuse(resolved)
    assert len(fused) == 1
    item = fused[0]
    assert item.status == HELD
    assert item.resolution_reason == "class_disagreement_held"
    assert item.resolved_position is None
    assert item.conflict_details["distinct_class_ids"] == [0, 1]

    projection = ResolvedEvidenceSceneProjector().project(fused, frame_id="1", coordinate_space="window_content")
    assert projection.ok
    assert not projection.entities
    assert projection.conflict_summary["held_count"] == 1


def test_required_model_scope_mismatch_fails_closed_before_fusion():
    resolved = _resolve([
        _event(
            "wrong-room", frame_id="1", model_role="room_perception",
            model_scope={"project_id": "layer6d", "scene_id": "other-room"},
        )
    ], "1")
    fused = EvidenceFusionEngine(_profile(required_model_scope={"scene_id": "arena"})).fuse(resolved)
    assert len(fused) == 1
    item = fused[0]
    assert item.status == REJECTED
    assert item.resolution_reason == "room_scope_mismatch_rejected"
    assert item.resolved_position is None
    assert item.conflict_details["required_model_scope"] == {"scene_id": "arena"}


def test_declared_incompatible_model_roles_surface_model_role_conflict():
    resolved = _resolve([
        _event("loot", frame_id="1", observer_id="loot", model_resource_id="model:loot", model_role="loot_detector", class_id=0, x=10, y=10),
        _event("danger", frame_id="1", observer_id="danger", model_resource_id="model:danger", model_role="danger_detector", class_id=0, x=11, y=10),
    ], "1")
    fused = EvidenceFusionEngine(_profile(
        incompatible_model_role_pairs=[["loot_detector", "danger_detector"]],
        model_role_conflict_mode=HELD,
    )).fuse(resolved)
    assert len(fused) == 1
    item = fused[0]
    assert item.status == HELD
    assert item.resolution_reason == "model_role_conflict_held"
    assert item.conflict_details["incompatible_model_role_pair"] == ["danger_detector", "loot_detector"]


def test_low_confidence_detection_remains_candidate_and_never_projects():
    records = _resolve([
        _event("weak", frame_id="1", confidence=0.35),
    ], "1", minimum_confidence=0.5)
    assert len(records) == 1
    item = records[0]
    assert item.status == HELD
    assert item.resolution_reason == "low_confidence_candidate"
    projection = ResolvedEvidenceSceneProjector().project(records, frame_id="1", coordinate_space="window_content")
    assert projection.ok
    assert projection.held_records
    assert not projection.entities


def test_role_temporal_confirmation_requires_consecutive_frames_and_resets_after_gap():
    engine = EvidenceFusionEngine(_profile(
        temporal_confirmation_frames_by_model_role={"loot_detector": 2},
        temporal_confirmation_iou_threshold=0.3,
    ))
    first = _resolve([
        _event("loot-1", frame_id="1", model_role="loot_detector", model_resource_id="model:loot", x=10, y=10),
    ], "1")
    out1 = engine.fuse(first)
    assert len(out1) == 1
    assert out1[0].status == HELD
    assert out1[0].resolution_reason == "temporal_confirmation_pending"
    assert out1[0].conflict_details["temporal_confirmation_consecutive_hits"] == 1

    second = _resolve([
        _event("loot-2", frame_id="2", model_role="loot_detector", model_resource_id="model:loot", x=11, y=10),
    ], "2")
    out2 = engine.fuse(second)
    assert out2[0].status == ACCEPTED
    assert out2[0].resolution_reason == "temporal_confirmation_satisfied"
    assert out2[0].conflict_details["temporal_confirmation_consecutive_hits"] == 2
    assert out2[0].resolved_position is not None

    # One empty observation cycle breaks consecutive confirmation.
    assert engine.fuse([]) == []
    fourth = _resolve([
        _event("loot-4", frame_id="4", model_role="loot_detector", model_resource_id="model:loot", x=11, y=10),
    ], "4")
    out4 = engine.fuse(fourth)
    assert out4[0].status == HELD
    assert out4[0].conflict_details["temporal_confirmation_consecutive_hits"] == 1


def _write_product_fixture(root: Path) -> Path:
    payload = json.loads(BASE_FIXTURE.read_text(encoding="utf-8"))
    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    for name in ("global.pt", "room.pt"):
        shutil.copy2(BASE_ARTIFACT, models / name)

    profile_resource = next(item for item in payload["resources"] if item["resource_type"] == "observer_profile")
    profile_resource["id"] = "observer_profile:layer6d_stack"
    profile = profile_resource["value"]
    profile["profile_id"] = "observer_profile:layer6d_stack"
    profile["source_id"] = "layer6d_stack"
    profile["scope"] = {"project_id": "layer6d", "scene_id": "arena"}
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
    scene["params"]["observer_profile_id"] = "observer_profile:layer6d_stack"
    scene["params"]["evidence_fusion_profile"] = {
        "schema_version": "evidence_fusion_profile_v0_1",
        "profile_id": "layer6d_conflict_fusion",
        "entity_association_mode": "spatial_iou",
        "entity_association_iou_threshold": 0.4,
        "class_disagreement_mode": "held",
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
    room["value"]["artifact_descriptor"]["class_map"] = {"0": 1}
    room["value"]["artifact_descriptor"]["dataset_snapshot_id"] = "room"
    room["value"]["artifact_descriptor"]["dataset_snapshot_hash"] = "sha256:" + "2" * 64
    room["value"]["artifact_descriptor"]["training_job_id"] = "room"
    payload["resources"].append(room)

    out = root / "layer6d.blueprint_v2.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


class _ClassConflictPersistentSession:
    instances: list["_ClassConflictPersistentSession"] = []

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
            detections=[{"label": "model-class-zero", "class_id": 0, "confidence": 0.92 if is_room else 0.84, "box": box}],
            backend_id="ultralytics",
            model_id=str(self.model_path),
            detail="layer6d class conflict fake model",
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


def test_canonical_product_surfaces_cross_model_project_class_disagreement_without_scene_commit(tmp_path: Path, monkeypatch):
    project = _write_product_fixture(tmp_path)
    admit_all_ready_runtime_model_bindings(project, reason="RM2 migration of sealed Layer6 runtime fixture")
    provider = _StaticProvider("mss_window_client", width=48, height=48, rgb=bytes((0, 255, 0)) * (48 * 48))
    service = _WindowService([_toy_window(width=48, height=48, title=TOY_TITLE, hwnd=6604)])
    import automation_studio.approved_model_runtime_product as model_module

    _ClassConflictPersistentSession.instances.clear()
    monkeypatch.setattr(model_module, "PersistentUltralyticsYOLOSession", _ClassConflictPersistentSession)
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
    conflict_summary = dict(cycle.get("conflict_summary", {}) or {})

    assert len(raw_events) == 2
    assert {int(event["payload"]["class_id"]) for event in raw_events} == {0, 1}
    assert {row["class_id"] for item in resolved for row in item.get("source_provenance", []) if "class_id" in row} == {0, 1}
    conflicts = [item for item in resolved if item.get("resolution_reason") == "class_disagreement_held"]
    assert len(conflicts) == 1
    assert conflicts[0]["status"] == HELD
    assert not list(cycle.get("scene_state", {}).get("entities", []) or [])
    assert conflict_summary["held_count"] >= 1
    assert all(item.closed for item in _ClassConflictPersistentSession.instances)
