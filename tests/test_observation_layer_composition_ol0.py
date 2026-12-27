from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_compiled_blueprint_product,
)
from automation_studio.generic_capture_source_window_binding_v4246 import (
    _StaticProvider,
    _WindowService,
    _toy_window,
)
from automation_studio.observation_layer_composition import (
    OBSERVATION_LAYER_CONTRACT,
    OBSERVATION_LAYER_SCHEMA,
    ObservationLayerCompositionError,
    save_observation_authoring_layer,
)
from automation_studio.runtime_model_admission_product import (
    ADMISSION_ADMITTED,
    inspect_runtime_model_admission_context,
    submit_runtime_model_admission,
)
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "reactive_approved_yolo_runtime_layer6a.blueprint_v2.json"
ARTIFACT = ROOT / "examples" / "models" / "layer6a_fake_yolo.pt"
TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


def _copy_admitted_base(root: Path) -> tuple[Path, str]:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    profile = next(
        item for item in payload["resources"]
        if item["resource_type"] == "observer_profile"
    )
    value = profile["value"]
    legacy = dict(value.pop("model_binding"))
    observer_id = str(value["observers"][0]["observer_id"])
    value["model_bindings"] = [{"observer_id": observer_id, **legacy}]

    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ARTIFACT, models / ARTIFACT.name)

    target = root / "base_observation.blueprint_v2.json"
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    context = inspect_runtime_model_admission_context(target)
    assert len(context["bindings"]) == 1
    row = dict(context["bindings"][0])
    committed = submit_runtime_model_admission(
        target,
        action="admit",
        observer_profile_id=row["observer_profile_id"],
        observer_id=row["observer_id"],
        expected_target_blueprint_sha256=context["target_blueprint_sha256"],
        expected_model_resource_id=row["model_resource_id"],
        expected_resource_revision=row["resource_revision"],
        expected_artifact_sha256=row["artifact_sha256"],
        expected_admission_revision=int(row.get("admission_revision", 0) or 0),
        reason="OL0 stable-base admission proof",
    )
    assert committed["state"] == ADMISSION_ADMITTED
    return target, str(profile["id"])


def _meter_layer(base: Path, profile_id: str, path: Path) -> Path:
    return save_observation_authoring_layer(
        {
            "schema": OBSERVATION_LAYER_SCHEMA,
            "contract": OBSERVATION_LAYER_CONTRACT,
            "layer_id": "meter.target_empty",
            "layer_revision": "rev-0001",
            "base_observation_sha256": "sha256:" + hashlib.sha256(base.read_bytes()).hexdigest(),
            "target_observer_profile_id": profile_id,
            "coordinate_space": "window_client",
            "enabled": True,
            "observers": [
                {
                    "observer_id": "meter_target_empty",
                    "observer_type": "rgb_region_coverage",
                    "enabled": True,
                    "params": {
                        "target_rgb": [0, 255, 0],
                        "tolerance": 0,
                        "sample_region": {
                            "x": 0,
                            "y": 0,
                            "width": 16,
                            "height": 16,
                        },
                    },
                    "output": {
                        "kind": "scalar_measurement",
                        "scene_path": "measurements.target_empty",
                        "measurement_unit": "ratio",
                    },
                }
            ],
        },
        path,
    )


class _FakePersistentSession:
    instances: list["_FakePersistentSession"] = []

    def __init__(self, *, model_path, model_sha256, device="auto", project_root=None, **_kwargs):
        self.model_path = Path(model_path)
        self.model_sha256 = str(model_sha256)
        self.device = str(device)
        self.request_count = 0
        self.closed = False
        self.__class__.instances.append(self)

    def detect_rgb(self, _payload: bytes, **_kwargs) -> YOLOBackendResult:
        self.request_count += 1
        return YOLOBackendResult(
            ok=True,
            detections=[
                {
                    "label": "target",
                    "class_id": 0,
                    "confidence": 0.91,
                    "box": {"x": 2, "y": 3, "width": 5, "height": 6},
                }
            ],
            backend_id="ultralytics",
            model_id=str(self.model_path),
            detail="OL0 fake persistent session",
            raw={"model_load_count": 1, "process_start_count": 1},
        )

    def close(self) -> None:
        self.closed = True

    def summary(self) -> dict:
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


def test_ol0_layer_composition_keeps_base_bytes_and_model_admission_identity(tmp_path: Path) -> None:
    base, profile_id = _copy_admitted_base(tmp_path)
    layer = _meter_layer(base, profile_id, tmp_path / "layers" / "target_empty.observation_layer.json")
    before = base.read_bytes()
    before_context = inspect_runtime_model_admission_context(base)

    compiled = compile_saved_blueprint_product(
        base,
        observation_layer_paths=[layer],
    )

    assert base.read_bytes() == before
    assert hashlib.sha256(base.read_bytes()).hexdigest() == hashlib.sha256(before).hexdigest()
    after_context = inspect_runtime_model_admission_context(base)
    assert after_context["target_blueprint_sha256"] == before_context["target_blueprint_sha256"]
    assert after_context["bindings"][0]["admission_state"] == ADMISSION_ADMITTED

    scene = compiled.plan.node_map()["scene_source"]
    profile = dict(scene.params["perception_profile"])
    observers = list(profile["observers"])
    assert [item["observer_id"] for item in observers] == [
        "approved_yolo_target_model",
        "meter_target_empty",
    ]
    assert [item["observer_type"] for item in observers] == [
        "yolo_detect",
        "rgb_region_coverage",
    ]
    assert len(scene.params["compiled_model_bindings"]) == 1
    assert scene.params["compiled_model_bindings"][0]["observer_id"] == "approved_yolo_target_model"

    composition = dict(compiled.plan.meta["observation_layer_composition"])
    assert composition["active"] if "active" in composition else True
    assert composition["base_blueprint_mutated"] is False
    assert composition["model_authority_mutated"] is False
    assert composition["observer_added_count"] == 1
    assert len(list(tmp_path.rglob("*.pt"))) == 1


def test_ol0_canonical_product_run_projects_yolo_and_meter_from_same_scene_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import automation_studio.approved_model_runtime_product as model_module

    base, profile_id = _copy_admitted_base(tmp_path)
    layer = _meter_layer(base, profile_id, tmp_path / "layers" / "target_empty.observation_layer.json")
    compiled = compile_saved_blueprint_product(
        base,
        observation_layer_paths=[layer],
    )

    provider = _StaticProvider(
        "mss_window_client",
        width=16,
        height=16,
        rgb=bytes((0, 255, 0)) * 256,
    )
    window_service = _WindowService(
        [_toy_window(width=16, height=16, title=TOY_TITLE, hwnd=7357)]
    )
    states: list[dict] = []
    _FakePersistentSession.instances.clear()
    monkeypatch.setattr(
        model_module,
        "PersistentUltralyticsYOLOSession",
        _FakePersistentSession,
    )
    with patch(
        "automation_studio.capture_backend_product.create_explicit_mss_provider",
        return_value=provider,
    ):
        run = run_compiled_blueprint_product(
            compiled,
            services=RuntimeServiceBundle(
                capture_window_service=window_service,
                scene_state_projection_observer=states.append,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=5000,
            run_timeout_ms=30000,
            skip_wait=True,
        )

    assert run.result.ok, run.result.error
    assert states
    scene = states[-1]
    assert scene["measurements"]["target_empty"]["value"] == pytest.approx(1.0)
    assert scene["measurements"]["target_empty"]["unit"] == "ratio"
    assert scene["navigation"]["target_visible"] is True
    assert scene["navigation"]["target_position"] is not None

    model = dict(run.service_diagnostics["approved_model_runtime"])
    assert model["runtime_model_admission_enforced"] is True
    assert model["runtime_admissions"][0]["state"] == ADMISSION_ADMITTED
    assert model["runtime_admissions"][0]["observer_id"] == "approved_yolo_target_model"
    assert len(_FakePersistentSession.instances) == 1
    assert _FakePersistentSession.instances[0].closed is True


def test_ol0_layer_rejects_model_authority_and_base_observer_collision(tmp_path: Path) -> None:
    base, profile_id = _copy_admitted_base(tmp_path)
    base_sha = hashlib.sha256(base.read_bytes()).hexdigest()

    with pytest.raises(
        ObservationLayerCompositionError,
        match="OBSERVATION_LAYER_MODEL_AUTHORITY_FORBIDDEN",
    ):
        save_observation_authoring_layer(
            {
                "schema": OBSERVATION_LAYER_SCHEMA,
                "contract": OBSERVATION_LAYER_CONTRACT,
                "layer_id": "bad.model",
                "layer_revision": "rev-0001",
                "base_observation_sha256": "sha256:" + base_sha,
                "target_observer_profile_id": profile_id,
                "coordinate_space": "window_client",
                "enabled": True,
                "observers": [
                    {
                        "observer_id": "bad",
                        "observer_type": "rgb_region_coverage",
                        "enabled": True,
                        "params": {
                            "target_rgb": [0, 0, 0],
                            "tolerance": 0,
                            "sample_region": {"x": 0, "y": 0, "width": 1, "height": 1},
                            "model_resource_id": "forbidden",
                        },
                        "output": {
                            "kind": "scalar_measurement",
                            "scene_path": "measurements.bad",
                            "measurement_unit": "ratio",
                        },
                    }
                ],
            },
            tmp_path / "bad_model.observation_layer.json",
        )

    collision = save_observation_authoring_layer(
        {
            "schema": OBSERVATION_LAYER_SCHEMA,
            "contract": OBSERVATION_LAYER_CONTRACT,
            "layer_id": "bad.collision",
            "layer_revision": "rev-0001",
            "base_observation_sha256": "sha256:" + base_sha,
            "target_observer_profile_id": profile_id,
            "coordinate_space": "window_client",
            "enabled": True,
            "observers": [
                {
                    "observer_id": "approved_yolo_target_model",
                    "observer_type": "rgb_region_coverage",
                    "enabled": True,
                    "params": {
                        "target_rgb": [0, 0, 0],
                        "tolerance": 0,
                        "sample_region": {"x": 0, "y": 0, "width": 1, "height": 1},
                    },
                    "output": {
                        "kind": "scalar_measurement",
                        "scene_path": "measurements.collision",
                        "measurement_unit": "ratio",
                    },
                }
            ],
        },
        tmp_path / "collision.observation_layer.json",
    )
    with pytest.raises(
        ObservationLayerCompositionError,
        match="OBSERVATION_LAYER_BASE_OBSERVER_ID_CONFLICT",
    ):
        compile_saved_blueprint_product(
            base,
            observation_layer_paths=[collision],
        )
