from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_local_control import (
    CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)


ROOT = Path(__file__).resolve().parents[1]


def _service(tmp_path: Path) -> GameplayIOProfileService:
    return GameplayIOProfileService(
        project_root=tmp_path,
        template_root=ROOT,
        node_registry=default_registry(),
    )


def _request() -> dict:
    return {
        "provider_id": "wgc_window",
        "template_key": "training_target_icon",
        "template_rgb": [
            [[20, 21, 22], [23, 24, 25]],
            [[30, 31, 32], [33, 34, 35]],
        ],
        "minimum_similarity": 0.97,
        "anchor_tolerance": 20,
        "search_region": {"x": 100, "y": 40, "width": 320, "height": 180},
        "entity_role": "target",
    }


def test_a08_patch_template_uses_existing_observerprofile_and_saved_blueprint_authority(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    result = service.author_patch_template_observation_profile(**_request())

    assert result["ok"] is True
    assert result["kind"] == "patch_template_observation_profile"
    assert result["observer_type"] == "rgb_patch_template"
    assert result["observer_attached"] is True
    assert result["standard_validation_ok"] is True
    assert result["standard_compile_preview_ok"] is True
    assert result["capture_authority"] is False
    assert result["runner_authority"] is False
    assert result["automatic_backend_selection"] is False

    path = Path(result["blueprint_path"])
    assert path.is_file()
    project = load_blueprint_v2(path)
    observer_resource = next(
        item
        for item in project.resources
        if item.id == result["observer_profile_resource_id"]
    )
    assert observer_resource.resource_type == "observer_profile"
    observer = next(
        item
        for item in observer_resource.value["observers"]
        if item["observer_id"] == result["observer_id"]
    )
    assert observer["observer_type"] == "rgb_patch_template"
    assert observer["params"]["template_rgb"] == _request()["template_rgb"]
    assert observer["params"]["minimum_similarity"] == 0.97
    assert observer["params"]["anchor_tolerance"] == 20
    assert observer["params"]["search_region"] == {
        "x": 100,
        "y": 40,
        "width": 320,
        "height": 180,
    }
    assert observer["output"] == {
        "kind": "entity_position",
        "entity_role": "target",
        "entity_id": "training_target_icon",
    }

    observer_node = next(
        item
        for item in project.nodes
        if item.spec == "resource.observer_profile"
        and item.params.get("resource_id") == observer_resource.id
    )
    scene = next(
        item
        for item in project.nodes
        if item.spec == "orchestrator.scene_state_source"
    )
    assert any(
        edge.kind == "resource"
        and edge.src_node == observer_node.id
        and edge.src_port == "observer_profile"
        and edge.dst_node == scene.id
        and edge.dst_port == "observer_profile"
        for edge in project.edges
    )


def test_a08_patch_template_can_augment_meter_profile_without_replacing_observers(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    meter = service.author_meter_observation_profile(
        provider_id="wgc_window",
        measurement_key="target_hp",
        target_rgb=[214, 52, 62],
        tolerance=18,
        sample_region={"x": 80, "y": 30, "width": 240, "height": 14},
    )

    request = _request()
    request["source_blueprint_path"] = meter["blueprint_path"]
    result = service.author_patch_template_observation_profile(**request)

    assert result["augmented_existing_observer_profile"] is True
    assert result["preserved_observer_count"] == 1
    assert result["observer_count_after"] == 2
    assert result["observer_profile_resource_id"] == meter["observer_profile_resource_id"]

    project = load_blueprint_v2(Path(result["blueprint_path"]))
    observer_resources = [
        item for item in project.resources if item.resource_type == "observer_profile"
    ]
    assert len(observer_resources) == 1
    observers = observer_resources[0].value["observers"]
    assert [item["observer_type"] for item in observers] == [
        "rgb_region_coverage",
        "rgb_patch_template",
    ]


def test_a08_patch_template_resident_control_is_typed_mutation_and_delegates(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    server = ResidentLocalControlServer(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        gameplay_io_profile_service=service,
    )
    result = server._dispatch(
        CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION,
        _request(),
    )

    assert result["observer_type"] == "rgb_patch_template"
    assert result["standard_compile_preview_ok"] is True
    assert (
        CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION
        in RESIDENT_LOCAL_CONTROL_OPERATIONS
    )
    assert (
        CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION
        not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    )


class _RecordingShell(KoyoriDesktopShellController):
    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root=project_root, state_dir=project_root / "state")
        self.calls: list[tuple[str, dict]] = []

    def _request_result(self, operation, payload=None, *, timeout_s=None):  # type: ignore[override]
        self.calls.append((str(operation), dict(payload or {})))
        return {"ok": True}


def test_a08_shell_facade_forwards_patch_template_to_existing_product_control(
    tmp_path: Path,
) -> None:
    shell = _RecordingShell(tmp_path)
    request = _request()
    result = shell.author_gameplay_patch_template_observation_profile(**request)

    assert result["ok"] is True
    assert shell.calls == [
        (CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION, request)
    ]
