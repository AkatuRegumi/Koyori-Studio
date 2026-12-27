from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.gameplay_canvas_authoring_actions import (
    gameplay_canvas_authoring_actions_authority_facts,
    prepare_frozen_detection_dynamic_target_intent,
)
from automation_studio.gameplay_canvas_authoring_ingress import (
    CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE,
    GameplayCanvasAuthoringIngressError,
)


ROOT = Path(__file__).resolve().parents[1]


def _projection(
    *,
    frame_id: str = "frame-a10",
    authority_epoch: int = 12,
    publication_sequence: int = 30,
):
    return {
        "authority_epoch": authority_epoch,
        "publication_sequence": publication_sequence,
        "frame": {
            "frame_id": frame_id,
            "backend_generation": 2,
            "source_generation": 4,
            "device_generation": 5,
            "window_generation": 6,
            "materialization_id": "mat-a10",
            "coordinate_space": "window_client",
            "capture_region": [100, 200, 640, 360],
            "content_size": [640, 360],
            "pixel_format": "RGB",
        },
    }


def _overlay_snapshot(projection: dict):
    return {
        "scene_state_revision": 7,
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
                    "evidence_id": "evidence-a10-target",
                    "entity_id": "training_target",
                    "semantic_role": "target",
                    "class_label": "training_target",
                    "confidence": 0.91,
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

    def authoritative_visual_snapshot(self):
        self.snapshot_calls += 1
        return {"latest_projection": self.projection}


def test_a10_detection_intent_revalidates_current_authority_without_durable_mutation() -> None:
    frozen = _projection()
    controller = _Controller(
        _projection(frame_id="frame-a10-next", publication_sequence=31)
    )

    result = prepare_frozen_detection_dynamic_target_intent(
        controller,
        view_state="FROZEN",
        automatic_freeze=False,
        evidence_id="evidence-a10-target",
        overlay_snapshot=_overlay_snapshot(frozen),
        frozen_visual_projection=frozen,
        human_confirmed=True,
    )

    assert controller.snapshot_calls == 1
    assert result["delegated_product_mutation_count"] == 0
    assert result["durable_target_mutation"] is False
    assert result["static_bbox_persisted"] is False
    assert result["static_point_persisted"] is False

    intent = result["intent"]
    assert intent["entity_id"] == "training_target"
    assert intent["semantic_role"] == "target"
    assert intent["class_label"] == "training_target"
    assert intent["allowed_runtime_bridges"] == [
        "target.from_structured_geometry",
        "target.from_recognition",
    ]
    assert intent["requires_runtime_fresh_evidence"] is True
    assert "coordinate_rect" not in intent
    assert "x" not in intent
    assert "y" not in intent


def test_a10_detection_intent_fails_closed_after_authority_handoff() -> None:
    frozen = _projection()
    controller = _Controller(
        _projection(
            frame_id="frame-a10-next",
            authority_epoch=13,
            publication_sequence=31,
        )
    )

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        prepare_frozen_detection_dynamic_target_intent(
            controller,
            view_state="FROZEN",
            automatic_freeze=False,
            evidence_id="evidence-a10-target",
            overlay_snapshot=_overlay_snapshot(frozen),
            frozen_visual_projection=frozen,
            human_confirmed=True,
        )

    assert exc_info.value.code == CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE


def test_a10_authority_facts_keep_target_selection_intent_only() -> None:
    facts = gameplay_canvas_authoring_actions_authority_facts()

    assert facts["accepted_detection_target_intent_only"] is True
    assert facts["durable_target_mutation"] is False
    assert facts["static_actiontarget_geometry_authoring"] is False
    assert facts["canvas_writer_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False


def test_a10_qt_surface_selects_accepted_detection_without_becoming_writer() -> None:
    workbench = (ROOT / "automation_studio" / "gameplay_trial_workbench.py").read_text(
        encoding="utf-8"
    )
    canvas = (
        ROOT / "automation_studio" / "ui_qt" / "authoritative_live_canvas.py"
    ).read_text(encoding="utf-8")

    assert 'canvas_tool_select.addItem("点选已识别目标"' in workbench
    assert "Author Dynamic Target from Frozen Detection" in workbench
    assert "commit_frozen_detection_dynamic_target_authoring" in workbench
    assert "INTERACTION_ACCEPTED_DETECTION" in canvas
    assert "LIVE_CANVAS_ACCEPTED_DETECTION_AMBIGUOUS" in canvas
    assert "save_blueprint_v2" not in workbench
    assert "RuntimePlanRunner" not in workbench
