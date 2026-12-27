from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import shutil

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.gameplay_io_profiles import (
    GameplayIOProfileError,
    GameplayIOProfileService,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_local_control import (
    CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)


ROOT = Path(__file__).resolve().parents[1]


def _service(tmp_path: Path) -> GameplayIOProfileService:
    template_src = ROOT / "examples" / "koyori_primary_window_wgc_context.blueprint_v2.json"
    template_dst = tmp_path / "examples" / template_src.name
    template_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template_src, template_dst)
    return GameplayIOProfileService(
        project_root=tmp_path,
        node_registry=default_registry(),
    )


def _request() -> dict:
    return {
        "provider_id": "wgc_window",
        "measurement_key": "target_meter_empty_coverage",
        "target_rgb": [32, 32, 32],
        "tolerance": 12,
        "sample_region": {"x": 100, "y": 40, "width": 320, "height": 18},
    }


def _existing_observer_blueprint(
    service: GameplayIOProfileService,
    tmp_path: Path,
) -> Path:
    base = service.author_observation_profile(provider_id="wgc_window")
    source = Path(base["blueprint_path"])
    project = load_blueprint_v2(source)
    payload = project.to_dict()
    payload["resources"].append(
        {
            "id": "observer_existing",
            "resource_type": "observer_profile",
            "name": "Existing gameplay observer",
            "value": {
                "schema_version": "unified_perception_profile_v0_2",
                "profile_id": "observer_existing",
                "source_id": "existing_gameplay_observer",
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
                        "observer_id": "existing_target",
                        "observer_type": "rgb_color_region",
                        "enabled": True,
                        "params": {
                            "target_rgb": [120, 80, 40],
                            "tolerance": 10,
                            "min_pixels": 8,
                        },
                        "output": {
                            "kind": "entity_position",
                            "entity_role": "target",
                            "entity_id": "existing_target",
                        },
                    }
                ],
                "diagnostics": {},
                "capture_backend": {},
                "scope": {},
                "model_binding": {},
            },
            "enabled": True,
            "note": "Existing observer that must survive meter augmentation.",
        }
    )
    payload["nodes"].append(
        {
            "id": "existing_observer_profile_ref",
            "spec": "resource.observer_profile",
            "title": "Existing ObserverProfile",
            "position": {"x": 0.0, "y": 260.0},
            "params": {"resource_id": "observer_existing"},
            "enabled": True,
            "note": "",
            "ui": {},
        }
    )
    payload["edges"].append(
        {
            "id": "r_existing_observer_profile",
            "kind": "resource",
            "src_node": "existing_observer_profile_ref",
            "src_port": "observer_profile",
            "dst_node": "scene",
            "dst_port": "observer_profile",
            "enabled": True,
            "label": "",
            "note": "",
        }
    )
    authored = type(project).from_dict(payload)
    out = tmp_path / "saved" / "existing_observer.blueprint_v2.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    save_blueprint_v2(authored, out)
    return out


def test_v503_meter_authoring_builds_normal_observer_resource_graph_and_compiles(tmp_path: Path) -> None:
    service = _service(tmp_path)
    result = service.author_meter_observation_profile(**_request())

    assert result["ok"] is True
    assert result["kind"] == "meter_observation_profile"
    assert result["provider_id"] == "wgc_window"
    assert result["observer_type"] == "rgb_region_coverage"
    assert result["scene_path"] == "measurements.target_meter_empty_coverage"
    assert result["measurement_unit"] == "ratio"
    assert result["observer_attached"] is True
    assert result["resource_graph_capture_parity"] is True
    assert result["resource_graph_observer_parity"] is True
    assert result["standard_validation_ok"] is True
    assert result["standard_compile_preview_ok"] is True
    assert result["capture_authority"] is False
    assert result["runner_authority"] is False
    assert result["automatic_backend_selection"] is False

    project = load_blueprint_v2(Path(result["blueprint_path"]))
    scene = next(node for node in project.nodes if node.spec == "orchestrator.scene_state_source")
    observer_node = next(node for node in project.nodes if node.spec == "resource.observer_profile")
    observer_resource = next(
        resource for resource in project.resources if resource.id == result["observer_profile_resource_id"]
    )
    observer = observer_resource.value["observers"][0]

    assert observer_node.params["resource_id"] == observer_resource.id
    assert observer["observer_type"] == "rgb_region_coverage"
    assert observer["params"]["target_rgb"] == [32, 32, 32]
    assert observer["params"]["tolerance"] == 12
    assert observer["params"]["sample_region"] == {
        "x": 100,
        "y": 40,
        "width": 320,
        "height": 18,
    }
    assert observer["output"] == {
        "kind": "scalar_measurement",
        "scene_path": "measurements.target_meter_empty_coverage",
        "measurement_unit": "ratio",
    }

    observer_edges = [
        edge
        for edge in project.edges
        if edge.kind == "resource"
        and edge.src_node == observer_node.id
        and edge.src_port == "observer_profile"
        and edge.dst_node == scene.id
        and edge.dst_port == "observer_profile"
    ]
    assert len(observer_edges) == 1

    inspection = service.inspect_observation_blueprint(
        source_blueprint_path=result["blueprint_path"]
    )
    assert inspection["observer_attached"] is True
    assert inspection["observer_profile_resource_id"] == observer_resource.id
    assert inspection["provider_id"] == "wgc_window"


def test_v503_meter_augments_existing_observer_profile_without_replacing_it(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    source = _existing_observer_blueprint(service, tmp_path)
    source_sha = sha256(source.read_bytes()).hexdigest()

    request = _request()
    result = service.author_meter_observation_profile(
        **request,
        source_blueprint_path=source,
    )

    assert result["augmented_existing_observer_profile"] is True
    assert result["preserved_observer_count"] == 1
    assert result["observer_count_after"] == 2
    assert result["observer_profile_resource_id"] == "observer_existing"
    assert result["source_blueprint_path"] == source.resolve(strict=False).as_posix()
    assert sha256(source.read_bytes()).hexdigest() == source_sha

    project = load_blueprint_v2(Path(result["blueprint_path"]))
    observer_resources = [
        resource
        for resource in project.resources
        if resource.resource_type == "observer_profile"
    ]
    assert len(observer_resources) == 1
    observers = observer_resources[0].value["observers"]
    assert [item["observer_id"] for item in observers] == [
        "existing_target",
        "meter_target_meter_empty_coverage",
    ]
    assert observers[0]["observer_type"] == "rgb_color_region"
    assert observers[1]["observer_type"] == "rgb_region_coverage"
    assert observers[1]["output"]["scene_path"] == (
        "measurements.target_meter_empty_coverage"
    )


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("measurement_key", "measurements.bad.path", "GAMEPLAY_METER_MEASUREMENT_KEY_INVALID"),
        ("target_rgb", [0, 0, 300], "GAMEPLAY_METER_TARGET_RGB_INVALID"),
        ("tolerance", 300, "GAMEPLAY_METER_TOLERANCE_INVALID"),
        (
            "sample_region",
            {"x": 0, "y": 0, "width": 0, "height": 10},
            "GAMEPLAY_METER_SAMPLE_REGION_INVALID",
        ),
    ],
)
def test_v503_meter_authoring_rejects_invalid_typed_inputs(
    tmp_path: Path, field: str, value, code: str
) -> None:
    request = _request()
    request[field] = value
    with pytest.raises(GameplayIOProfileError, match=code):
        _service(tmp_path).author_meter_observation_profile(**request)


def test_v503_resident_control_exposes_meter_authoring_as_typed_mutation(tmp_path: Path) -> None:
    service = _service(tmp_path)
    server = ResidentLocalControlServer(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        gameplay_io_profile_service=service,
    )
    result = server._dispatch(CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION, _request())
    assert result["observer_attached"] is True
    assert result["scene_path"] == "measurements.target_meter_empty_coverage"
    assert CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS


class _RecordingShell(KoyoriDesktopShellController):
    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root=project_root, state_dir=project_root / "state")
        self.calls: list[tuple[str, dict]] = []

    def _request_result(self, operation, payload=None, *, timeout_s=None):  # type: ignore[override]
        self.calls.append((str(operation), dict(payload or {})))
        return {"ok": True}


def test_v503_shell_facade_forwards_exact_meter_authoring_contract(tmp_path: Path) -> None:
    shell = _RecordingShell(tmp_path)
    result = shell.author_gameplay_meter_observation_profile(**_request())
    assert result["ok"] is True
    assert shell.calls == [(CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION, _request())]
