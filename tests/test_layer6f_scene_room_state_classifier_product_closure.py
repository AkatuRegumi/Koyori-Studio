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
from automation_studio.scene_context_classifier import (
    SCENE_CONTEXT_CLASSIFIER_CONTRACT,
    SceneContextClassifier,
    SceneContextClassifierProfile,
)
from automation_studio.scene_profile_resources import SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE
from automation_studio.unified_perception import (
    ObserverResult,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)

BASE_FIXTURE = Path("examples/reactive_approved_yolo_runtime_layer6a.blueprint_v2.json")
BASE_ARTIFACT = Path("examples/models/layer6a_fake_yolo.pt")
TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


def _classifier_payload(confirmation_frames: int = 1) -> dict:
    return {
        "schema_version": "scene_context_classifier_profile_v0_1",
        "profile_id": "scene_context_classifier:layer6f",
        "rules": [
            {
                "rule_id": "arena",
                "priority": 100,
                "context": {"scene_id": "arena", "room_id": "room_a", "phase_id": "combat"},
                "all_of": [
                    {
                        "observer_id": "scene_anchor",
                        "matched": True,
                        "minimum_confidence": 0.8,
                    }
                ],
                "none_of": [],
            },
        ],
        "confirmation_frames": confirmation_frames,
        "max_context_age_ms": 5000,
        "reset_on_source_identity_change": True,
    }


def test_classifier_is_deterministic_confirmed_and_fail_closed_on_missing_signal():
    profile = SceneContextClassifierProfile.from_dict(_classifier_payload(confirmation_frames=2))
    classifier = SceneContextClassifier(profile)
    assert profile.observer_ids == ("scene_anchor",)

    record = {
        "observer_id": "scene_anchor",
        "matched": True,
        "confidence": 0.95,
    }
    first = classifier.update([record], observed_at_monotonic=10.0, source_identity={"source_generation": 1})
    assert first["reason"] == "context_confirmation_pending"
    assert first["context_fresh"] is False

    second = classifier.update([record], observed_at_monotonic=10.1, source_identity={"source_generation": 1})
    assert second["confirmed_rule_id"] == "arena"
    assert second["confirmed_context"]["scene_id"] == "arena"
    assert second["activation_context"]["fresh"] is True
    assert second["contract"] == SCENE_CONTEXT_CLASSIFIER_CONTRACT

    missing = classifier.update([], observed_at_monotonic=10.2, source_identity={"source_generation": 1})
    assert missing["context_fresh"] is False
    assert missing["confirmed_context"] == {}
    assert missing["reason"] == "no_rule_matched"


def test_classifier_resets_across_capture_source_identity_change():
    profile = SceneContextClassifierProfile.from_dict(_classifier_payload())
    classifier = SceneContextClassifier(profile)
    record = {"observer_id": "scene_anchor", "matched": True, "confidence": 1.0}
    classifier.update([record], observed_at_monotonic=1.0, source_identity={"materialization_id": "a", "source_generation": 1})
    assert classifier.activation_context(now_monotonic=1.0)["fresh"] is True
    reset = classifier.update([], observed_at_monotonic=1.1, source_identity={"materialization_id": "b", "source_generation": 2})
    assert reset["reset_count"] == 1
    assert reset["context_fresh"] is False


def _profile_payload() -> dict:
    return {
        "schema_version": "unified_perception_profile_v0_2",
        "profile_id": "observer_profile:layer6f",
        "source_id": "layer6f_self_context",
        "scope": {"project_id": "layer6f"},
        "coordinate_space": "window_client",
        "frame_max_age_ms": 5000,
        "event_ttl_ms": 5000,
        "state_ttl_ms": 5000,
        "minimum_confidence": 0.1,
        "observer_evaluation_mode": "all",
        "context_activation": {
            "schema_version": "observer_context_activation_v0_1",
            "mode": "binding_scope",
            "scope_keys": ["scene_id"],
            "require_fresh_context": True,
        },
        "model_bindings": [
            {
                "observer_id": "global_model",
                "model_resource_id": "model:global",
                "model_role": "global_perception",
                "scope": {"project_id": "layer6f", "scene_id": "*"},
            },
            {
                "observer_id": "arena_model",
                "model_resource_id": "model:arena",
                "model_role": "room_perception",
                "scope": {"project_id": "layer6f", "scene_id": "arena"},
            },
        ],
        "observers": [
            {
                "observer_id": "scene_anchor",
                "observer_type": "rgb_color_region",
                "enabled": True,
                "params": {"target_rgb": [0, 255, 0], "tolerance": 0, "min_pixels": 16},
                "output": {"kind": "presence_flag", "scene_path": "facts.scene_anchor", "present_value": True},
            },
            *[
                {
                    "observer_id": observer_id,
                    "observer_type": "yolo_detect",
                    "enabled": True,
                    "params": {"confidence_threshold": 0.1, "iou_threshold": 0.45, "max_detections": 8, "class_filter": [0]},
                    "output": {"kind": "entity_position", "entity_role": "target", "entity_id": observer_id},
                }
                for observer_id in ("global_model", "arena_model")
            ],
        ],
    }


def _frame_provider(*, frame_id: int, region=None) -> FrameSnapshot:
    assert region is None
    now = time.monotonic()
    return FrameSnapshot(
        width=8,
        height=8,
        pixel_format="RGB",
        data=bytes((0, 255, 0)) * (8 * 8),
        bytes_per_line=8 * 3,
        frame_id=int(frame_id),
        timestamp="2026-08-12T00:00:00Z",
        source="layer6f-test",
        provider_id="layer6f-test",
        coordinate_space="window_client",
        region=(0, 0, 8, 8),
        captured_at_monotonic=now,
        metadata={
            "captured_at_monotonic": now,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
        },
    )


def test_unified_perception_self_classifies_then_activates_specialized_model_next_cycle():
    profile = UnifiedPerceptionProfile.from_dict(_profile_payload())
    calls = {"global_model": 0, "arena_model": 0}

    def yolo_handler(_frame, observer):
        calls[observer.observer_id] += 1
        return ObserverResult(False, observer.observer_id, observer.observer_type, observer.output, reason="no_detection")

    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=_frame_provider,
        run_id="layer6f-direct",
        backend_id="layer6f-test",
        observer_registry=ObserverRuntimeRegistry({"yolo_detect": yolo_handler}),
        scene_context_classifier_profile=SceneContextClassifierProfile.from_dict(_classifier_payload()),
        product_clock=time.monotonic,
    )
    try:
        source.observe()
        first_activation = dict(source.last_cycle["observer_activation"])
        first_classifier = dict(source.last_cycle["scene_context_classifier"])
        assert first_activation["active_observer_ids"] == ["scene_anchor", "global_model"]
        assert calls == {"global_model": 1, "arena_model": 0}
        assert first_classifier["confirmed_context"]["scene_id"] == "arena"
        assert source.last_scene_state["scene_id"] == "arena"

        source.observe()
        second_activation = dict(source.last_cycle["observer_activation"])
        assert second_activation["context_source"] == "internal_scene_context_classifier_previous_cycle"
        assert second_activation["context"]["scene_id"] == "arena"
        assert second_activation["active_observer_ids"] == ["scene_anchor", "global_model", "arena_model"]
        assert calls == {"global_model": 2, "arena_model": 1}
        assert source.last_scene_state["perception"]["scene_context_classifier"]["model_output_direct_action"] is False
    finally:
        source.close()


def _write_product_fixture(root: Path) -> Path:
    payload = json.loads(BASE_FIXTURE.read_text(encoding="utf-8"))
    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    for name in ("global.pt", "arena.pt"):
        shutil.copy2(BASE_ARTIFACT, models / name)

    profile_resource = next(item for item in payload["resources"] if item["resource_type"] == "observer_profile")
    profile_resource["id"] = "observer_profile:layer6f_product"
    profile = profile_resource["value"]
    profile.update(_profile_payload())
    profile.pop("model_binding", None)
    profile["profile_id"] = "observer_profile:layer6f_product"

    scene = next(item for item in payload["nodes"] if item["id"] == "scene_source")
    scene["params"]["observer_profile_id"] = "observer_profile:layer6f_product"
    scene["params"]["scene_context_classifier_profile_id"] = "scene_context_classifier:layer6f_product"

    classifier = _classifier_payload()
    classifier["profile_id"] = "scene_context_classifier:layer6f_product"
    payload["resources"].append({
        "id": "scene_context_classifier:layer6f_product",
        "resource_type": SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
        "name": "Layer6F Scene Context Classifier",
        "value": classifier,
        "note": "",
    })

    base_model = next(item for item in payload["resources"] if item["resource_type"] == "model_resource")
    base_model["id"] = "model_metadata:global"
    base_model["value"] = {
        "schema": "model_resource_metadata_v0_1",
        "model_resource_id": "model:global",
        "model_role": "global_perception",
        "scope": {"project_id": "layer6f", "scene_id": "*"},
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
            "dataset_snapshot_id": "layer6f-global",
            "dataset_snapshot_hash": "sha256:" + "1" * 64,
            "training_job_id": "layer6f-global",
        },
    }
    arena = json.loads(json.dumps(base_model))
    arena["id"] = "model_metadata:arena"
    arena["value"]["model_resource_id"] = "model:arena"
    arena["value"]["model_role"] = "room_perception"
    arena["value"]["scope"] = {"project_id": "layer6f", "scene_id": "arena"}
    arena["value"]["resource_revision"] = "rev-arena"
    arena["value"]["artifact_descriptor"]["path"] = "models/arena.pt"
    arena["value"]["artifact_descriptor"]["sha256"] = hashlib.sha256((models / "arena.pt").read_bytes()).hexdigest()
    arena["value"]["artifact_descriptor"]["dataset_snapshot_id"] = "layer6f-arena"
    arena["value"]["artifact_descriptor"]["dataset_snapshot_hash"] = "sha256:" + "2" * 64
    arena["value"]["artifact_descriptor"]["training_job_id"] = "layer6f-arena"
    payload["resources"].append(arena)

    out = root / "layer6f.blueprint_v2.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


class _PersistentSession:
    instances: list["_PersistentSession"] = []

    def __init__(self, *, model_path, model_sha256, device="auto", project_root=None, **_kwargs):
        self.model_path = Path(model_path)
        self.model_sha256 = str(model_sha256)
        self.project_root = Path(project_root).resolve()
        self.request_count = 0
        self.closed = False
        self.__class__.instances.append(self)

    def detect_rgb(self, _payload: bytes, **_kwargs) -> YOLOBackendResult:
        self.request_count += 1
        return YOLOBackendResult(ok=True, detections=[], backend_id="ultralytics", model_id=str(self.model_path), detail="layer6f fake", raw={})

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


def test_standard_compiler_and_canonical_product_self_classify_then_activate_room_model(tmp_path: Path, monkeypatch):
    project = _write_product_fixture(tmp_path)
    admit_all_ready_runtime_model_bindings(project, reason="RM2 migration of sealed Layer6 runtime fixture")
    compiled = compile_saved_blueprint_product(project)
    scene_node = compiled.plan.node_map()["scene_source"]
    classifier = dict(scene_node.params["scene_context_classifier_profile"])
    assert classifier["profile_id"] == "scene_context_classifier:layer6f_product"
    assert classifier["rules"][0]["context"]["scene_id"] == "arena"

    provider = _StaticProvider("mss_window_client", width=48, height=48, rgb=bytes((0, 255, 0)) * (48 * 48))
    service = _WindowService([_toy_window(width=48, height=48, title=TOY_TITLE, hwnd=6606)])
    import automation_studio.approved_model_runtime_product as model_module
    import automation_studio.device_health_admission as health_module

    monkeypatch.setattr(
        health_module,
        "require_device_health_admission",
        lambda **_kwargs: {
            "schema": "device_health_new_work_admission_v0_1",
            "source": "DeviceHealthBodyService",
            "workload": "model_materialization",
            "device": "0",
            "admitted": True,
            "reason": "HEALTH_ADMITTED",
            "fresh": True,
        },
    )
    _PersistentSession.instances.clear()
    monkeypatch.setattr(model_module, "PersistentUltralyticsYOLOSession", _PersistentSession)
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
    by_name = {item.model_path.name: item for item in _PersistentSession.instances}
    assert by_name["global.pt"].request_count == 2
    # MR5 canonical residency preserves the Layer6F activation decision but makes the
    # first specialized physical start non-blocking. This two-cycle historical fixture
    # therefore owns "activation -> bounded warm requested" rather than requiring a
    # pre-MR5 synchronous arena inference in the same final cycle.
    assert by_name["arena.pt"].request_count == 0
    assert all(item.closed for item in _PersistentSession.instances)
    model_runtime = dict(run.service_diagnostics.get("approved_model_runtime", {}) or {})
    assert model_runtime["residency_requested_mode"] == "canonical"
    assert model_runtime["residency_promoted_canonical"] is True
    assert model_runtime["warm_start_requested_count"] == 1
    assert model_runtime["warming_observation_skip_count"] >= 1
    assert model_runtime["automatic_model_replacement"] is False
    perception = dict(run.service_diagnostics.get("capture_backend_product", {}).get("perception", {}) or {})
    cycle = dict(perception.get("last_cycle", {}) or {})
    activation = dict(cycle.get("observer_activation", {}) or {})
    classifier_summary = dict(cycle.get("scene_context_classifier", {}) or {})
    assert activation["context_source"] == "internal_scene_context_classifier_previous_cycle"
    assert activation["context"]["scene_id"] == "arena"
    assert "arena_model" in activation["active_observer_ids"]
    arena_observation = next(item for item in cycle["observations"] if item["observer_id"] == "arena_model")
    assert arena_observation["component_extraction_complete"] is False
    assert arena_observation["authoritative_absence"] is False
    assert arena_observation["authoritative_negative"] is False
    assert arena_observation["source_metadata"]["model_warming"] is True
    assert classifier_summary["confirmed_context"]["scene_id"] == "arena"
    assert classifier_summary["runner_authority"] is False
    assert classifier_summary["input_authority"] is False


def test_classifier_profile_rejects_executable_fields_and_model_signal_observer():
    bad = _classifier_payload()
    bad["callable"] = "evil"
    with pytest.raises(ValueError, match="unsupported fields"):
        SceneContextClassifierProfile.from_dict(bad)

    profile = _profile_payload()
    bad_classifier = _classifier_payload()
    bad_classifier["rules"][0]["all_of"][0]["observer_id"] = "global_model"
    with pytest.raises(ValueError, match="must be non-model"):
        UnifiedPerceptionSceneSource(
            profile=UnifiedPerceptionProfile.from_dict(profile),
            capture_provider=_frame_provider,
            run_id="layer6f-reject",
            backend_id="layer6f-test",
            observer_registry=ObserverRuntimeRegistry({"yolo_detect": lambda *_args: None}),
            scene_context_classifier_profile=SceneContextClassifierProfile.from_dict(bad_classifier),
        )
