from __future__ import annotations

import hashlib
import json
import shutil
import time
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
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from automation_studio.unified_perception import (
    OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE,
    OBSERVER_CONTEXT_ACTIVATION_CONTRACT,
    ObserverResult,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
    resolve_contextual_observer_activation,
)

BASE_FIXTURE = Path("examples/reactive_approved_yolo_runtime_layer6a.blueprint_v2.json")
BASE_ARTIFACT = Path("examples/models/layer6a_fake_yolo.pt")
TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


def _profile_payload() -> dict:
    return {
        "schema_version": "unified_perception_profile_v0_2",
        "profile_id": "observer_profile:layer6e",
        "source_id": "layer6e_contextual_stack",
        "scope": {"project_id": "layer6e"},
        "coordinate_space": "window_client",
        "frame_max_age_ms": 5000,
        "event_ttl_ms": 5000,
        "state_ttl_ms": 5000,
        "minimum_confidence": 0.1,
        "context_activation": {
            "schema_version": "observer_context_activation_v0_1",
            "mode": "binding_scope",
            "scope_keys": ["scene_id", "phase_id"],
            "require_fresh_context": True,
        },
        "model_bindings": [
            {
                "observer_id": "global_model",
                "model_resource_id": "model:global",
                "model_role": "global_perception",
                "scope": {"project_id": "layer6e", "scene_id": "*"},
            },
            {
                "observer_id": "arena_model",
                "model_resource_id": "model:arena",
                "model_role": "room_perception",
                "scope": {"project_id": "layer6e", "scene_id": "arena"},
            },
            {
                "observer_id": "boss_model",
                "model_resource_id": "model:boss",
                "model_role": "danger_detector",
                "scope": {"project_id": "layer6e", "scene_id": "arena", "phase_id": "boss_2"},
            },
        ],
        "observers": [
            {
                "observer_id": observer_id,
                "observer_type": "yolo_detect",
                "enabled": True,
                "params": {"confidence_threshold": 0.1, "iou_threshold": 0.45, "max_detections": 8, "class_filter": [0]},
                "output": {"kind": "entity_position", "entity_role": "target", "entity_id": observer_id},
            }
            for observer_id in ("global_model", "arena_model", "boss_model")
        ],
    }


def test_context_activation_schema_is_typed_and_default_profile_behavior_stays_all_enabled():
    profile = UnifiedPerceptionProfile.from_dict(_profile_payload())
    assert profile.context_activation["mode"] == OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE
    assert profile.to_dict()["context_activation"]["scope_keys"] == ["scene_id", "phase_id"]

    active, summary = resolve_contextual_observer_activation(
        profile,
        lambda: {
            "schema_version": "observer_context_activation_v0_1",
            "fresh": True,
            "generation": "scene:8",
            "context": {"scene_id": "arena", "phase_id": "boss_2"},
        },
    )
    assert [item.observer_id for item in active] == ["global_model", "arena_model", "boss_model"]
    assert summary["contract"] == OBSERVER_CONTEXT_ACTIVATION_CONTRACT
    assert summary["context_generation"] == "scene:8"

    legacy_payload = _profile_payload()
    legacy_payload.pop("context_activation")
    legacy = UnifiedPerceptionProfile.from_dict(legacy_payload)
    legacy_active, legacy_summary = resolve_contextual_observer_activation(legacy, None)
    assert len(legacy_active) == 3
    assert legacy_summary["enabled"] is False

    bad = _profile_payload()
    bad["context_activation"]["callable"] = "forbidden"
    with pytest.raises(ValueError, match="unsupported fields"):
        UnifiedPerceptionProfile.from_dict(bad)


def test_context_missing_or_stale_fails_closed_to_wildcard_global_observer_only():
    profile = UnifiedPerceptionProfile.from_dict(_profile_payload())

    active_missing, missing = resolve_contextual_observer_activation(profile, None)
    assert [item.observer_id for item in active_missing] == ["global_model"]
    assert missing["context_fresh"] is False
    assert missing["context_reason"] == "context_provider_missing"
    assert missing["inactive_model_resource_ids"] == ["model:arena", "model:boss"]

    active_stale, stale = resolve_contextual_observer_activation(
        profile,
        lambda: {
            "schema_version": "observer_context_activation_v0_1",
            "fresh": False,
            "context": {"scene_id": "arena", "phase_id": "boss_2"},
            "reason": "classifier_stale",
        },
    )
    assert [item.observer_id for item in active_stale] == ["global_model"]
    assert stale["context_reason"] == "classifier_stale"


def _frame_provider(*, frame_id: int, region=None) -> FrameSnapshot:
    assert region is None
    now = time.monotonic()
    return FrameSnapshot(
        width=16,
        height=12,
        pixel_format="RGB",
        data=bytes(16 * 12 * 3),
        bytes_per_line=16 * 3,
        frame_id=int(frame_id),
        timestamp="2026-08-11T00:00:00Z",
        source="layer6e-test",
        provider_id="layer6e-test",
        coordinate_space="window_client",
        region=(0, 0, 16, 12),
        captured_at_monotonic=now,
        metadata={
            "captured_at_monotonic": now,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
        },
    )


def test_same_scene_source_switches_specialized_observers_without_model_or_runner_replacement():
    profile = UnifiedPerceptionProfile.from_dict(_profile_payload())
    calls = {"global_model": 0, "arena_model": 0, "boss_model": 0}

    def yolo_handler(_frame, observer):
        calls[observer.observer_id] += 1
        return ObserverResult(
            matched=False,
            observer_id=observer.observer_id,
            observer_type=observer.observer_type,
            output=observer.output,
            reason="layer6e_activation_test_no_detection",
        )

    contexts = iter([
        {"scene_id": "arena", "phase_id": "boss_2"},
        {"scene_id": "lobby", "phase_id": "idle"},
    ])
    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=_frame_provider,
        run_id="layer6e-direct",
        backend_id="layer6e-test",
        observer_registry=ObserverRuntimeRegistry({"yolo_detect": yolo_handler}),
        observer_activation_context_provider=lambda: next(contexts),
        product_clock=time.monotonic,
    )
    try:
        source.observe()
        first = dict(source.last_cycle["observer_activation"])
        assert first["active_observer_ids"] == ["global_model", "arena_model", "boss_model"]
        assert calls == {"global_model": 1, "arena_model": 1, "boss_model": 1}

        source.observe()
        second = dict(source.last_cycle["observer_activation"])
        assert second["active_observer_ids"] == ["global_model"]
        assert second["inactive_observer_ids"] == ["arena_model", "boss_model"]
        assert calls == {"global_model": 2, "arena_model": 1, "boss_model": 1}
        assert source.last_scene_state["perception"]["observer_activation"]["context"]["scene_id"] == "lobby"
        assert second["automatic_model_replacement"] is False
        assert second["model_output_direct_action"] is False
    finally:
        source.close()


def _write_product_fixture(root: Path) -> Path:
    payload = json.loads(BASE_FIXTURE.read_text(encoding="utf-8"))
    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    for name in ("global.pt", "arena.pt"):
        shutil.copy2(BASE_ARTIFACT, models / name)

    profile_resource = next(item for item in payload["resources"] if item["resource_type"] == "observer_profile")
    profile_resource["id"] = "observer_profile:layer6e_product"
    profile = profile_resource["value"]
    profile["profile_id"] = "observer_profile:layer6e_product"
    profile["source_id"] = "layer6e_product"
    profile["scope"] = {"project_id": "layer6e"}
    profile["coordinate_space"] = "window_client"
    profile.pop("model_binding", None)
    profile["context_activation"] = {
        "schema_version": "observer_context_activation_v0_1",
        "mode": "binding_scope",
        "scope_keys": ["scene_id"],
        "require_fresh_context": True,
    }
    profile["model_bindings"] = [
        {
            "observer_id": "global_model",
            "model_resource_id": "model:global",
            "model_role": "global_perception",
            "scope": {"project_id": "layer6e", "scene_id": "*"},
        },
        {
            "observer_id": "arena_model",
            "model_resource_id": "model:arena",
            "model_role": "room_perception",
            "scope": {"project_id": "layer6e", "scene_id": "arena"},
        },
    ]
    profile["observers"] = [
        {
            "observer_id": observer_id,
            "observer_type": "yolo_detect",
            "enabled": True,
            "params": {"confidence_threshold": 0.1, "iou_threshold": 0.45, "max_detections": 8, "class_filter": [0]},
            "output": {"kind": "entity_position", "entity_role": "target", "entity_id": observer_id},
        }
        for observer_id in ("global_model", "arena_model")
    ]

    scene = next(item for item in payload["nodes"] if item["id"] == "scene_source")
    scene["params"]["observer_profile_id"] = "observer_profile:layer6e_product"

    base_model = next(item for item in payload["resources"] if item["resource_type"] == "model_resource")
    base_model["id"] = "model_metadata:global"
    base_model["value"] = {
        "schema": "model_resource_metadata_v0_1",
        "model_resource_id": "model:global",
        "model_role": "global_perception",
        "scope": {"project_id": "layer6e", "scene_id": "*"},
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
            "dataset_snapshot_id": "layer6e-global",
            "dataset_snapshot_hash": "sha256:" + "1" * 64,
            "training_job_id": "layer6e-global",
        },
    }
    arena = json.loads(json.dumps(base_model))
    arena["id"] = "model_metadata:arena"
    arena["value"]["model_resource_id"] = "model:arena"
    arena["value"]["model_role"] = "room_perception"
    arena["value"]["scope"] = {"project_id": "layer6e", "scene_id": "arena"}
    arena["value"]["resource_revision"] = "rev-arena"
    arena["value"]["artifact_descriptor"]["path"] = "models/arena.pt"
    arena["value"]["artifact_descriptor"]["sha256"] = hashlib.sha256((models / "arena.pt").read_bytes()).hexdigest()
    arena["value"]["artifact_descriptor"]["dataset_snapshot_id"] = "layer6e-arena"
    arena["value"]["artifact_descriptor"]["dataset_snapshot_hash"] = "sha256:" + "2" * 64
    arena["value"]["artifact_descriptor"]["training_job_id"] = "layer6e-arena"
    payload["resources"].append(arena)

    out = root / "layer6e.blueprint_v2.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


class _ActivationPersistentSession:
    instances: list["_ActivationPersistentSession"] = []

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
        return YOLOBackendResult(
            ok=True,
            detections=[],
            backend_id="ultralytics",
            model_id=str(self.model_path),
            detail="layer6e activation fake model",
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


def test_standard_compiler_preserves_context_activation_and_canonical_product_skips_out_of_scope_model(tmp_path: Path, monkeypatch):
    project = _write_product_fixture(tmp_path)
    admit_all_ready_runtime_model_bindings(project, reason="RM2 migration of sealed Layer6 runtime fixture")
    compiled = compile_saved_blueprint_product(project)
    scene_node = compiled.plan.node_map()["scene_source"]
    compiled_profile = dict(scene_node.params["perception_profile"])
    assert compiled_profile["context_activation"]["mode"] == "binding_scope"
    assert compiled_profile["context_activation"]["scope_keys"] == ["scene_id"]
    assert {item["scope"]["scene_id"] for item in scene_node.params["compiled_model_bindings"]} == {"*", "arena"}

    provider = _StaticProvider("mss_window_client", width=48, height=48, rgb=bytes((0, 255, 0)) * (48 * 48))
    service = _WindowService([_toy_window(width=48, height=48, title=TOY_TITLE, hwnd=6605)])
    import automation_studio.approved_model_runtime_product as model_module

    _ActivationPersistentSession.instances.clear()
    monkeypatch.setattr(model_module, "PersistentUltralyticsYOLOSession", _ActivationPersistentSession)
    context_calls = {"count": 0}

    def context_provider():
        context_calls["count"] += 1
        return {
            "schema_version": "observer_context_activation_v0_1",
            "fresh": True,
            "generation": f"lobby:{context_calls['count']}",
            "context": {"scene_id": "lobby"},
        }

    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=provider):
        run = run_saved_blueprint_product(
            project,
            services=RuntimeServiceBundle(
                capture_window_service=service,
                observer_activation_context_provider=context_provider,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=5000,
            run_timeout_ms=30000,
            skip_wait=True,
        )

    assert run.result.ok
    by_name = {item.model_path.name: item for item in _ActivationPersistentSession.instances}
    # MR5 canonical residency keeps only baseline observers physically resident while
    # an out-of-scope specialized observer remains nonresident and must not warm.
    # This historical Layer6E test owns activation semantics, not pre-MR5 eager timing.
    assert set(by_name) == {"global.pt"}
    assert by_name["global.pt"].request_count > 0
    assert all(item.closed for item in _ActivationPersistentSession.instances)
    model_runtime = dict(run.service_diagnostics.get("approved_model_runtime", {}) or {})
    assert model_runtime["residency_requested_mode"] == "canonical"
    assert model_runtime["residency_promoted_canonical"] is True
    assert model_runtime["resident_model_resource_ids"] == ["model:global"]
    assert model_runtime["nonresident_model_resource_ids"] == ["model:arena"]
    assert model_runtime["warm_start_requested_count"] == 0
    perception = dict(run.service_diagnostics.get("capture_backend_product", {}).get("perception", {}) or {})
    cycle = dict(perception.get("last_cycle", {}) or {})
    activation = dict(cycle.get("observer_activation", {}) or {})
    assert activation["active_observer_ids"] == ["global_model"]
    assert activation["inactive_observer_ids"] == ["arena_model"]
    assert activation["context"]["scene_id"] == "lobby"
    assert activation["automatic_model_replacement"] is False
    assert activation["model_output_direct_action"] is False
