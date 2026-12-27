from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.gameplay_canvas_authoring_actions import (
    commit_frozen_region_meter_authoring,
    commit_frozen_region_patch_template_authoring,
    gameplay_canvas_authoring_actions_authority_facts,
)
from automation_studio.gameplay_canvas_authoring_ingress import (
    CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE,
    CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED,
    CANVAS_AUTHORING_TEMPLATE_TOO_LARGE,
    GameplayCanvasAuthoringIngressError,
)


ROOT = Path(__file__).resolve().parents[1]


def _projection(
    *,
    frame_id: str = "frame-20",
    authority_epoch: int = 8,
    publication_sequence: int = 20,
    width: int = 4,
    height: int = 3,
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
            "materialization_id": "mat-a09",
            "coordinate_space": "window_client",
            "capture_region": [100, 200, width, height],
            "content_size": [width, height],
            "pixel_format": "RGB",
        },
    }


def _identity(projection: dict) -> dict:
    frame = projection["frame"]
    return {
        "authority_epoch": projection["authority_epoch"],
        "publication_sequence": projection["publication_sequence"],
        "frame_id": frame["frame_id"],
        "coordinate_space": frame["coordinate_space"],
        "capture_region": list(frame["capture_region"]),
        "content_size": list(frame["content_size"]),
        "backend_generation": frame["backend_generation"],
        "source_generation": frame["source_generation"],
        "device_generation": frame["device_generation"],
        "window_generation": frame["window_generation"],
        "materialization_id": frame["materialization_id"],
    }


def _interaction(projection: dict, *, rect=(1, 1, 2, 1)) -> dict:
    x, y, width, height = rect
    capture = projection["frame"]["capture_region"]
    return {
        "kind": "region",
        "ok": True,
        "reason": "COORDINATE_OK",
        "frame_local_rect": [x, y, width, height],
        "coordinate_rect": [
            capture[0] + x,
            capture[1] + y,
            width,
            height,
        ],
        "normalized_rect": [],
        "geometry_identity": _identity(projection),
        "authoring_committed": False,
        "input_dispatched": False,
    }


class _Controller:
    def __init__(self, current_projection: dict) -> None:
        self.current_projection = current_projection
        self.meter_calls: list[dict] = []
        self.template_calls: list[dict] = []
        self.snapshot_calls = 0

    def authoritative_visual_snapshot(self):
        self.snapshot_calls += 1
        return {"latest_projection": self.current_projection}

    def author_gameplay_meter_observation_profile(self, **kwargs):
        self.meter_calls.append(dict(kwargs))
        return {
            "blueprint_path": "C:/Project/generated_blueprints/meter.blueprint_v2.json",
            "observer_type": "rgb_region_coverage",
        }

    def author_gameplay_patch_template_observation_profile(self, **kwargs):
        self.template_calls.append(dict(kwargs))
        return {
            "blueprint_path": "C:/Project/generated_blueprints/template.blueprint_v2.json",
            "observer_type": "rgb_patch_template",
        }


def test_a09_authority_is_thin_explicit_delegate_only() -> None:
    facts = gameplay_canvas_authoring_actions_authority_facts()

    assert facts["manual_freeze_required"] is True
    assert facts["explicit_human_commit_required"] is True
    assert facts["current_visual_revalidation_before_product_delegate"] is True
    assert facts["product_delegate_only"] is True
    assert facts["canvas_writer_authority"] is False
    assert facts["project_asset_index_authority"] is False
    assert facts["automatic_authoring"] is False
    assert facts["static_actiontarget_geometry_authoring"] is False
    assert facts["capture_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["scheduler_authority"] is False


def test_a09_meter_revalidates_then_delegates_frame_local_roi_once() -> None:
    frozen = _projection()
    controller = _Controller(
        _projection(frame_id="frame-21", publication_sequence=21)
    )

    result = commit_frozen_region_meter_authoring(
        controller,
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_interaction(frozen),
        frozen_visual_projection=frozen,
        human_confirmed=True,
        provider_id="wgc_window",
        measurement_key="target_meter",
        target_rgb=[214, 52, 62],
        tolerance=18,
        source_blueprint_path="C:/Project/observe.blueprint_v2.json",
    )

    assert controller.snapshot_calls == 1
    assert len(controller.meter_calls) == 1
    call = controller.meter_calls[0]
    assert call["sample_region"] == {"x": 1, "y": 1, "width": 2, "height": 1}
    assert call["sample_region"]["x"] != 101
    assert result["delegated_product_mutation_count"] == 1
    assert result["product_result"]["observer_type"] == "rgb_region_coverage"


def test_a09_human_confirmation_and_epoch_staleness_block_before_mutation() -> None:
    frozen = _projection()
    controller = _Controller(frozen)

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        commit_frozen_region_meter_authoring(
            controller,
            view_state="FROZEN",
            automatic_freeze=False,
            interaction=_interaction(frozen),
            frozen_visual_projection=frozen,
            human_confirmed=False,
            provider_id="wgc_window",
            measurement_key="target_meter",
            target_rgb=[1, 2, 3],
            tolerance=8,
        )
    assert exc_info.value.code == CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED
    assert controller.meter_calls == []

    controller.current_projection = _projection(
        frame_id="frame-21",
        authority_epoch=9,
        publication_sequence=21,
    )
    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        commit_frozen_region_meter_authoring(
            controller,
            view_state="FROZEN",
            automatic_freeze=False,
            interaction=_interaction(frozen),
            frozen_visual_projection=frozen,
            human_confirmed=True,
            provider_id="wgc_window",
            measurement_key="target_meter",
            target_rgb=[1, 2, 3],
            tolerance=8,
        )
    assert exc_info.value.code == CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE
    assert controller.meter_calls == []


def test_a09_template_copies_exact_frozen_pixels_and_never_returns_raw_patch() -> None:
    frozen = _projection()
    controller = _Controller(frozen)
    pixels = bytes(range(36))

    result = commit_frozen_region_patch_template_authoring(
        controller,
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_interaction(frozen),
        frozen_visual_projection=frozen,
        frame_buffer=pixels,
        frame_width=4,
        frame_height=3,
        frame_stride=12,
        pixel_format="RGB",
        human_confirmed=True,
        provider_id="wgc_window",
        template_key="training_target_icon",
        minimum_similarity=0.97,
        anchor_tolerance=20,
        source_blueprint_path="C:/Project/observe.blueprint_v2.json",
    )

    assert len(controller.template_calls) == 1
    call = controller.template_calls[0]
    assert call["template_rgb"] == [[[15, 16, 17], [18, 19, 20]]]
    assert result["request"]["template_size"] == [2, 1]
    assert "template_rgb" not in result["request"]
    assert result["raw_template_pixels_returned"] is False
    assert result["product_result"]["observer_type"] == "rgb_patch_template"


def test_a09_oversized_template_fails_before_product_mutation() -> None:
    frozen = _projection(width=65, height=1)
    controller = _Controller(frozen)
    pixels = bytes((index % 256 for index in range(65 * 3)))

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        commit_frozen_region_patch_template_authoring(
            controller,
            view_state="FROZEN",
            automatic_freeze=False,
            interaction=_interaction(frozen, rect=(0, 0, 65, 1)),
            frozen_visual_projection=frozen,
            frame_buffer=pixels,
            frame_width=65,
            frame_height=1,
            frame_stride=65 * 3,
            pixel_format="RGB",
            human_confirmed=True,
            provider_id="wgc_window",
            template_key="too_big",
        )

    assert exc_info.value.code == CANVAS_AUTHORING_TEMPLATE_TOO_LARGE
    assert controller.template_calls == []


def test_a09_gameplay_qt_surface_uses_thin_actions_without_becoming_writer() -> None:
    source = (ROOT / "automation_studio" / "gameplay_trial_workbench.py").read_text(
        encoding="utf-8"
    )

    assert "Author Meter from Frozen Region" in source
    assert "Author Template from Frozen Region" in source
    assert "commit_frozen_region_meter_authoring" in source
    assert "commit_frozen_region_patch_template_authoring" in source
    assert "save_blueprint_v2" not in source
    assert "RuntimePlanRunner" not in source
