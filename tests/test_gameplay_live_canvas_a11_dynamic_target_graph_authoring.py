from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.gameplay_io_profiles import (
    GameplayIOProfileError,
    GameplayIOProfileService,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_local_control import (
    CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET,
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


def _template_observation(service: GameplayIOProfileService) -> dict:
    return service.author_patch_template_observation_profile(
        provider_id="wgc_window",
        template_key="training_target",
        template_rgb=[
            [[20, 21, 22], [23, 24, 25]],
            [[30, 31, 32], [33, 34, 35]],
        ],
        minimum_similarity=0.97,
        anchor_tolerance=20,
        entity_role="target",
    )


def test_a11_product_authors_semantic_scene_entity_to_existing_structured_target_bridge(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    observation = _template_observation(service)

    result = service.author_dynamic_scene_entity_target(
        source_blueprint_path=observation["blueprint_path"],
        entity_id="training_target",
        entity_role="target",
        source_observer_ids=[observation["observer_id"]],
    )

    assert result["ok"] is True
    assert result["kind"] == "dynamic_scene_entity_target_graph"
    assert result["runtime_bridge"] == "target.from_structured_geometry"
    assert result["static_coordinates_authored"] is False
    assert result["static_bbox_authored"] is False
    assert result["static_point_authored"] is False
    assert result["input_node_added"] is False
    assert result["standard_validation_ok"] is True
    assert result["standard_compile_preview_ok"] is True
    assert result["capture_authority"] is False
    assert result["runner_authority"] is False
    assert result["runtime_plan_authority"] is False
    assert result["input_authority"] is False

    project = load_blueprint_v2(Path(result["blueprint_path"]))
    node_by_id = {node.id: node for node in project.nodes}
    scene = next(node for node in project.nodes if node.spec == "orchestrator.scene_state_source")
    get_entities = next(
        node for node in project.nodes
        if node.spec == "data.object_get" and node.params.get("path") == "entities"
    )
    role_filter = next(
        node for node in project.nodes
        if node.spec == "data.collection_filter"
        and node.params.get("field_path") == "role"
        and node.params.get("expected_value") == "target"
    )
    entity_find = next(
        node for node in project.nodes
        if node.spec == "data.collection_find"
        and node.params.get("field_path") == "entity_id"
        and node.params.get("expected_value") == "training_target"
    )
    target = node_by_id[result["target_node_id"]]

    assert scene.params["required_fresh"] is True
    assert target.spec == "target.from_structured_geometry"
    assert target.params["geometry_path"] == "position"
    assert target.params["geometry_kind"] == "point"
    assert target.params["coordinate_space"] == "window_client"
    assert target.params["require_evidence"] is False
    assert "x" not in target.params
    assert "y" not in target.params
    assert "bbox" not in target.params

    edges = project.edges
    assert any(
        edge.kind == "data"
        and edge.src_node == scene.id
        and edge.src_port == "scene_state"
        and edge.dst_node == get_entities.id
        and edge.dst_port == "value"
        for edge in edges
    )
    assert any(
        edge.kind == "data"
        and edge.src_node == get_entities.id
        and edge.src_port == "value"
        and edge.dst_node == role_filter.id
        and edge.dst_port == "collection"
        for edge in edges
    )
    assert any(
        edge.kind == "data"
        and edge.src_node == role_filter.id
        and edge.src_port == "items"
        and edge.dst_node == entity_find.id
        and edge.dst_port == "collection"
        for edge in edges
    )
    assert any(
        edge.kind == "data"
        and edge.src_node == entity_find.id
        and edge.src_port == "item"
        and edge.dst_node == target.id
        and edge.dst_port == "record"
        for edge in edges
    )
    assert all(not node.spec.startswith("input.") for node in project.nodes)
    assert project.meta["gameplay_dynamic_target_static_coordinates_authored"] is False


def test_a11_product_rejects_semantic_identity_not_owned_by_source_observer(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    observation = _template_observation(service)

    with pytest.raises(
        GameplayIOProfileError,
        match="GAMEPLAY_DYNAMIC_TARGET_SEMANTIC_OBSERVER_NOT_FOUND",
    ):
        service.author_dynamic_scene_entity_target(
            source_blueprint_path=observation["blueprint_path"],
            entity_id="different_target",
            entity_role="target",
        )


def _runtime_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="A0.11 Fresh SceneState Semantic Entity Dynamic Target",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "scene",
                "orchestrator.scene_state_source",
                params={"source_id": "a11_scene", "required_fresh": True},
            ),
            BlueprintV2Node(
                "entities",
                "data.object_get",
                params={"path": "entities", "missing_policy": "failure"},
            ),
            BlueprintV2Node(
                "role_filter",
                "data.collection_filter",
                params={
                    "field_path": "role",
                    "operator": "equals",
                    "expected_value": "target",
                    "max_scan": 32,
                    "max_results": 32,
                },
            ),
            BlueprintV2Node(
                "entity_find",
                "data.collection_find",
                params={
                    "field_path": "entity_id",
                    "operator": "equals",
                    "expected_value": "enemy:b",
                    "max_scan": 32,
                },
            ),
            BlueprintV2Node(
                "target",
                "target.from_structured_geometry",
                params={
                    "geometry_path": "position",
                    "geometry_kind": "point",
                    "anchor": "center",
                    "coordinate_space": "window_client",
                    "require_evidence": False,
                    "require_evidence_match": True,
                    "offset_x": 0,
                    "offset_y": 0,
                    "max_issue_source_frame_age_ms": 0,
                    "source_label": "a11_scene_semantic_entity",
                },
            ),
            BlueprintV2Node("done", "core.log", params={"message": "a11 done"}),
            BlueprintV2Node("failed", "core.fail", params={"reason": "A11_FAILED"}),
        ],
        edges=[
            BlueprintV2Edge("e0", "exec", "start", "success", "scene", "exec_in"),
            BlueprintV2Edge("e1", "exec", "scene", "success", "entities", "exec_in"),
            BlueprintV2Edge("d1", "data", "scene", "scene_state", "entities", "value"),
            BlueprintV2Edge("e2", "exec", "entities", "success", "role_filter", "exec_in"),
            BlueprintV2Edge("d2", "data", "entities", "value", "role_filter", "collection"),
            BlueprintV2Edge("e3", "exec", "role_filter", "success", "entity_find", "exec_in"),
            BlueprintV2Edge("d3", "data", "role_filter", "items", "entity_find", "collection"),
            BlueprintV2Edge("e4", "exec", "entity_find", "success", "target", "exec_in"),
            BlueprintV2Edge("d4", "data", "entity_find", "item", "target", "record"),
            BlueprintV2Edge("e5", "exec", "target", "success", "done", "exec_in"),
            BlueprintV2Edge("f0", "exec", "scene", "failure", "failed", "exec_in"),
            BlueprintV2Edge("f1", "exec", "entities", "failure", "failed", "exec_in"),
            BlueprintV2Edge("f2", "exec", "role_filter", "failure", "failed", "exec_in"),
            BlueprintV2Edge("f3", "exec", "entity_find", "failure", "failed", "exec_in"),
            BlueprintV2Edge("f4", "exec", "target", "failure", "failed", "exec_in"),
        ],
    )


def test_a11_runtime_coordinates_come_from_fresh_scene_state_not_saved_blueprint(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a11_runtime.blueprint_v2.json"
    project = _runtime_project()
    save_blueprint_v2(project, path)

    def provider(**_kwargs):
        return {
            "ok": True,
            "scene_state": {
                "schema_version": "scene_state_v0_1",
                "fresh": True,
                "frame_id": "frame:a11:1",
                "coordinate_space": "window_client",
                "entities": [
                    {
                        "entity_id": "enemy:a",
                        "role": "target",
                        "visible": True,
                        "position": {"x": 120.0, "y": 80.0},
                        "evidence_ids": ["evidence:a"],
                    },
                    {
                        "entity_id": "enemy:b",
                        "role": "target",
                        "visible": True,
                        "position": {"x": 420.0, "y": 240.0},
                        "evidence_ids": ["evidence:b"],
                    },
                ],
                "perception": {
                    "frame_manifest": {
                        "frame_id": "frame:a11:1",
                        "coordinate_space": "window_client",
                    }
                },
            },
            "detail": "a11 fresh scene fixture",
        }

    outcome = run_saved_blueprint_product(
        path,
        services=RuntimeServiceBundle(scene_state_provider=provider),
        max_steps=24,
        skip_wait=True,
    )

    assert outcome.result is not None and outcome.result.ok is True
    assert outcome.result.input_results == {}
    target = outcome.result.action_targets["target"]
    assert target["schema_version"] == "action_target_v1"
    assert target["x"] == 420
    assert target["y"] == 240
    assert target["coordinate_space"] == "window_client"
    assert target["source_kind"] == "structured_geometry"
    assert target["source_node"] == "entity_find"
    assert target["source_port"] == "item"
    assert target["metadata"]["structured_geometry_path"] == "position"
    assert target["metadata"]["evidence_attached"] is False

    target_node = next(node for node in project.nodes if node.id == "target")
    assert "x" not in target_node.params
    assert "y" not in target_node.params
    assert "bbox" not in target_node.params


def test_a11_resident_control_is_typed_mutation_and_delegates(tmp_path: Path) -> None:
    service = _service(tmp_path)
    observation = _template_observation(service)
    server = ResidentLocalControlServer(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        gameplay_io_profile_service=service,
    )
    result = server._dispatch(
        CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET,
        {
            "source_blueprint_path": observation["blueprint_path"],
            "entity_id": "training_target",
            "entity_role": "target",
            "source_observer_ids": [observation["observer_id"]],
        },
    )

    assert result["kind"] == "dynamic_scene_entity_target_graph"
    assert result["runtime_bridge"] == "target.from_structured_geometry"
    assert (
        CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET
        in RESIDENT_LOCAL_CONTROL_OPERATIONS
    )
    assert (
        CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET
        not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    )


class _RecordingShell(KoyoriDesktopShellController):
    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root=project_root, state_dir=project_root / "state")
        self.calls: list[tuple[str, dict]] = []

    def _request_result(self, operation, payload=None, *, timeout_s=None):  # type: ignore[override]
        self.calls.append((str(operation), dict(payload or {})))
        return {"ok": True}


def test_a11_shell_facade_forwards_only_semantic_target_identity(tmp_path: Path) -> None:
    shell = _RecordingShell(tmp_path)
    source = tmp_path / "observe.blueprint_v2.json"
    result = shell.author_gameplay_dynamic_scene_entity_target(
        source_blueprint_path=source,
        entity_id="training_target",
        entity_role="target",
        source_observer_ids=["yolo_training_target"],
    )

    assert result["ok"] is True
    assert shell.calls == [
        (
            CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET,
            {
                "source_blueprint_path": str(source.resolve(strict=False)),
                "entity_id": "training_target",
                "entity_role": "target",
                "source_observer_ids": ["yolo_training_target"],
            },
        )
    ]
    assert "x" not in shell.calls[0][1]
    assert "y" not in shell.calls[0][1]
    assert "bbox" not in shell.calls[0][1]
