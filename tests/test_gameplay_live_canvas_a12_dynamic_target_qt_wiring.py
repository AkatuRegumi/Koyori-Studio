from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.gameplay_canvas_authoring_actions import (
    commit_frozen_detection_dynamic_target_authoring,
)
from automation_studio.gameplay_canvas_authoring_ingress import (
    CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE,
    GameplayCanvasAuthoringIngressError,
)


ROOT = Path(__file__).resolve().parents[1]


def _projection(
    *,
    frame_id: str = "frame-a12",
    authority_epoch: int = 21,
    publication_sequence: int = 40,
) -> dict:
    return {
        "authority_epoch": authority_epoch,
        "publication_sequence": publication_sequence,
        "frame": {
            "frame_id": frame_id,
            "backend_generation": 2,
            "source_generation": 4,
            "device_generation": 5,
            "window_generation": 6,
            "materialization_id": "mat-a12",
            "coordinate_space": "window_client",
            "capture_region": [100, 200, 640, 360],
            "content_size": [640, 360],
            "pixel_format": "RGB",
        },
    }


def _overlay_snapshot(projection: dict) -> dict:
    return {
        "scene_state_revision": 9,
        "overlay": {
            "ok": True,
            "state": "CURRENT",
            "authority_epoch": projection["authority_epoch"],
            "publication_sequence": projection["publication_sequence"],
            "visual_frame_id": projection["frame"]["frame_id"],
            "coordinate_space": "window_client",
            "overlay_count": 1,
            "overlays": [
                {
                    "state": "CURRENT",
                    "evidence_id": "evidence-a12-target",
                    "entity_id": "training_target",
                    "semantic_role": "target",
                    "class_label": "training_target",
                    "confidence": 0.93,
                    "source_frame_id": projection["frame"]["frame_id"],
                    "coordinate_rect": [220, 260, 80, 60],
                    "source_observer_ids": ["yolo_training_target"],
                    "source_types": ["observer"],
                    "model_resource_ids": ["model:training-target"],
                }
            ],
        },
    }


class _Controller:
    def __init__(self, projection: dict) -> None:
        self.projection = projection
        self.snapshot_calls = 0
        self.author_calls: list[dict] = []

    def authoritative_visual_snapshot(self):
        self.snapshot_calls += 1
        return {"latest_projection": self.projection}

    def author_gameplay_dynamic_scene_entity_target(self, **kwargs):
        self.author_calls.append(dict(kwargs))
        return {
            "ok": True,
            "kind": "dynamic_scene_entity_target_graph",
            "blueprint_path": "generated_blueprints/gameplay_io/target/scene_entity_target_training_target.blueprint_v2.json",
            "runtime_bridge": "target.from_structured_geometry",
            "entity_id": kwargs["entity_id"],
            "entity_role": kwargs["entity_role"],
            "source_observer_ids": list(kwargs["source_observer_ids"]),
            "static_coordinates_authored": False,
            "static_bbox_authored": False,
            "static_point_authored": False,
            "input_node_added": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


def test_a12_reviewed_detection_commits_only_semantic_identity_to_existing_product_authoring() -> None:
    frozen = _projection()
    controller = _Controller(
        _projection(frame_id="frame-a12-next", publication_sequence=41)
    )
    source = "F:/KoyoriProject/generated_blueprints/gameplay_io/observe.blueprint_v2.json"

    result = commit_frozen_detection_dynamic_target_authoring(
        controller,
        view_state="FROZEN",
        automatic_freeze=False,
        evidence_id="evidence-a12-target",
        overlay_snapshot=_overlay_snapshot(frozen),
        frozen_visual_projection=frozen,
        human_confirmed=True,
        source_blueprint_path=source,
    )

    assert controller.snapshot_calls == 1
    assert controller.author_calls == [
        {
            "source_blueprint_path": source,
            "entity_id": "training_target",
            "entity_role": "target",
            "source_observer_ids": ["yolo_training_target"],
        }
    ]
    forwarded = controller.author_calls[0]
    assert "coordinate_rect" not in forwarded
    assert "x" not in forwarded
    assert "y" not in forwarded
    assert "bbox" not in forwarded

    assert result["kind"] == "dynamic_scene_entity_target_graph"
    assert result["delegated_product_mutation_count"] == 1
    assert result["durable_target_mutation"] is True
    assert result["static_bbox_persisted"] is False
    assert result["static_point_persisted"] is False
    assert result["canvas_writer_authority"] is False
    assert result["project_asset_index_authority"] is False
    assert result["capture_authority"] is False
    assert result["runner_authority"] is False
    assert result["runtime_plan_authority"] is False
    assert result["input_authority"] is False
    assert result["scheduler_authority"] is False

    intent = result["intent"]
    assert intent["selected_evidence_id"] == "evidence-a12-target"
    assert intent["entity_id"] == "training_target"
    assert intent["semantic_role"] == "target"
    assert "coordinate_rect" not in intent
    assert "x" not in intent
    assert "y" not in intent

    product = result["product_result"]
    assert product["runtime_bridge"] == "target.from_structured_geometry"
    assert product["input_node_added"] is False


def test_a12_missing_observation_blueprint_rejects_before_visual_or_product_mutation() -> None:
    controller = _Controller(_projection())

    with pytest.raises(
        ValueError,
        match="CANVAS_DYNAMIC_TARGET_SOURCE_BLUEPRINT_REQUIRED",
    ):
        commit_frozen_detection_dynamic_target_authoring(
            controller,
            view_state="FROZEN",
            automatic_freeze=False,
            evidence_id="evidence-a12-target",
            overlay_snapshot=_overlay_snapshot(_projection()),
            frozen_visual_projection=_projection(),
            human_confirmed=True,
            source_blueprint_path="",
        )

    assert controller.snapshot_calls == 0
    assert controller.author_calls == []


def test_a12_authority_handoff_still_fails_closed_before_product_mutation() -> None:
    frozen = _projection()
    controller = _Controller(
        _projection(
            frame_id="frame-a12-next",
            authority_epoch=22,
            publication_sequence=41,
        )
    )

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        commit_frozen_detection_dynamic_target_authoring(
            controller,
            view_state="FROZEN",
            automatic_freeze=False,
            evidence_id="evidence-a12-target",
            overlay_snapshot=_overlay_snapshot(frozen),
            frozen_visual_projection=frozen,
            human_confirmed=True,
            source_blueprint_path="observe.blueprint_v2.json",
        )

    assert exc_info.value.code == CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE
    assert controller.author_calls == []


def test_a12_qt_surface_is_thin_commit_wiring_not_a_blueprint_writer() -> None:
    workbench = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    actions = (
        ROOT / "automation_studio" / "gameplay_canvas_authoring_actions.py"
    ).read_text(encoding="utf-8")

    assert "Author Dynamic Target from Frozen Detection" in workbench
    assert "author_dynamic_target_from_frozen_detection" in workbench
    assert "commit_frozen_detection_dynamic_target_authoring" in workbench
    assert "controller.author_gameplay_dynamic_scene_entity_target" not in workbench
    assert "save_blueprint_v2" not in workbench
    assert "RuntimePlanRunner" not in workbench

    assert "controller.author_gameplay_dynamic_scene_entity_target" in actions
    assert '"coordinate_rect"' not in actions.split(
        "def commit_frozen_detection_dynamic_target_authoring",
        1,
    )[1].split(
        "def gameplay_canvas_authoring_actions_authority_facts",
        1,
    )[0]
