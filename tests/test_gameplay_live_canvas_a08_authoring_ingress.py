from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.gameplay_canvas_authoring_ingress import (
    CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE,
    CANVAS_AUTHORING_COORDINATE_SPACE_UNSUPPORTED,
    CANVAS_AUTHORING_GEOMETRY_LINEAGE_STALE,
    CANVAS_AUTHORING_OVERLAY_NOT_CURRENT,
    CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED,
    CANVAS_AUTHORING_TEMPLATE_TOO_LARGE,
    CANVAS_AUTHORING_VIEW_NOT_MANUALLY_FROZEN,
    GameplayCanvasAuthoringIngressError,
    dynamic_target_authoring_intent_from_detection,
    extract_rgb_patch_from_frozen_frame,
    gameplay_canvas_authoring_ingress_authority_facts,
    meter_authoring_request_from_region,
    patch_template_authoring_request_from_region,
    prepare_frozen_detection_candidate,
    prepare_frozen_region_candidate,
)


ROOT = Path(__file__).resolve().parents[1]


def _projection(
    *,
    frame_id: str = "frame-10",
    authority_epoch: int = 3,
    publication_sequence: int = 10,
    source_generation: int = 4,
    window_generation: int = 6,
    materialization_id: str = "mat-a08",
):
    return {
        "authority_epoch": authority_epoch,
        "publication_sequence": publication_sequence,
        "frame": {
            "frame_id": frame_id,
            "backend_generation": 2,
            "source_generation": source_generation,
            "device_generation": 5,
            "window_generation": window_generation,
            "materialization_id": materialization_id,
            "coordinate_space": "window_client",
            "capture_region": [100, 200, 4, 3],
            "content_size": [4, 3],
            "pixel_format": "RGB",
        },
    }


def _identity(projection: dict) -> dict:
    root = projection
    frame = root["frame"]
    return {
        "authority_epoch": root["authority_epoch"],
        "publication_sequence": root["publication_sequence"],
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


def _region_interaction(projection: dict) -> dict:
    return {
        "kind": "region",
        "ok": True,
        "reason": "COORDINATE_OK",
        "frame_local_rect": [1, 1, 2, 1],
        "coordinate_rect": [101, 201, 2, 1],
        "normalized_rect": [0.25, 1.0 / 3.0, 0.5, 1.0 / 3.0],
        "geometry_identity": _identity(projection),
        "authoring_committed": False,
        "input_dispatched": False,
    }


def _overlay_snapshot(projection: dict, *, state: str = "CURRENT") -> dict:
    identity = _identity(projection)
    return {
        "schema": "authoritative_visual_overlay_snapshot_v0_1",
        "scene_state_revision": 7,
        "overlay": {
            "ok": True,
            "reason": "OVERLAY_OK",
            "state": state,
            "authority_epoch": identity["authority_epoch"],
            "publication_sequence": identity["publication_sequence"],
            "visual_frame_id": identity["frame_id"],
            "scene_frame_id": identity["frame_id"],
            "coordinate_space": identity["coordinate_space"],
            "overlay_count": 1,
            "overlays": [
                {
                    "evidence_id": "evidence-target-1",
                    "entity_id": "training_target",
                    "semantic_role": "target",
                    "class_label": "training_target",
                    "confidence": 0.82,
                    "coordinate_rect": [101, 201, 2, 1],
                    "state": state,
                    "source_frame_id": identity["frame_id"],
                    "source_observer_ids": ["dnf_yolo"],
                    "source_types": ["yolo"],
                    "model_resource_ids": ["dnf_training_target_model"],
                }
            ],
        },
    }


def test_a08_authority_is_ingress_only_and_never_a_canvas_writer() -> None:
    facts = gameplay_canvas_authoring_ingress_authority_facts()

    assert facts["manual_freeze_required"] is True
    assert facts["automatic_freeze_authoring_admitted"] is False
    assert facts["same_authority_epoch_required"] is True
    assert facts["same_current_geometry_lineage_required"] is True
    assert facts["stale_overlay_authoring_admitted"] is False
    assert facts["accepted_resolved_evidence_only"] is True
    assert facts["meter_uses_frame_local_roi"] is True
    assert facts["detection_bbox_persisted_as_action_target"] is False
    assert facts["canvas_json_writer"] is False
    assert facts["automatic_authoring"] is False
    assert facts["project_asset_index_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False


def test_a08_region_requires_manual_freeze_but_allows_newer_same_lineage_frame() -> None:
    frozen = _projection()
    current = _projection(frame_id="frame-11", publication_sequence=11)

    candidate = prepare_frozen_region_candidate(
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_region_interaction(frozen),
        frozen_visual_projection=frozen,
        current_visual_projection={"latest_projection": current},
    )

    assert candidate.frame_local_rect == (1, 1, 2, 1)
    assert candidate.coordinate_rect == (101, 201, 2, 1)
    assert candidate.geometry_identity.frame_id == "frame-10"
    assert candidate.to_dict()["authoring_committed"] is False

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        prepare_frozen_region_candidate(
            view_state="LIVE",
            automatic_freeze=False,
            interaction=_region_interaction(frozen),
            frozen_visual_projection=frozen,
            current_visual_projection=current,
        )
    assert exc_info.value.code == CANVAS_AUTHORING_VIEW_NOT_MANUALLY_FROZEN

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        prepare_frozen_region_candidate(
            view_state="FROZEN",
            automatic_freeze=True,
            interaction=_region_interaction(frozen),
            frozen_visual_projection=frozen,
            current_visual_projection=current,
        )
    assert exc_info.value.code == CANVAS_AUTHORING_VIEW_NOT_MANUALLY_FROZEN


def test_a08_region_fails_closed_after_visual_authority_epoch_handoff() -> None:
    frozen = _projection(authority_epoch=3)
    new_owner = _projection(
        frame_id="frame-11",
        authority_epoch=4,
        publication_sequence=11,
    )

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        prepare_frozen_region_candidate(
            view_state="FROZEN",
            automatic_freeze=False,
            interaction=_region_interaction(frozen),
            frozen_visual_projection=frozen,
            current_visual_projection=new_owner,
        )

    assert exc_info.value.code == CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE


def test_a08_region_fails_closed_when_current_geometry_lineage_changed() -> None:
    frozen = _projection()
    changed = _projection(
        frame_id="frame-11",
        publication_sequence=11,
        source_generation=5,
    )

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        prepare_frozen_region_candidate(
            view_state="FROZEN",
            automatic_freeze=False,
            interaction=_region_interaction(frozen),
            frozen_visual_projection=frozen,
            current_visual_projection=changed,
        )

    assert exc_info.value.code == CANVAS_AUTHORING_GEOMETRY_LINEAGE_STALE


def test_a08_meter_request_uses_frame_local_roi_not_canonical_rect() -> None:
    frozen = _projection()
    candidate = prepare_frozen_region_candidate(
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_region_interaction(frozen),
        frozen_visual_projection=frozen,
        current_visual_projection=frozen,
    )

    request = meter_authoring_request_from_region(
        candidate,
        human_confirmed=True,
        provider_id="wgc_window",
        measurement_key="target_hp",
        target_rgb=[214, 52, 62],
        tolerance=18,
        source_blueprint_path="C:/Project/observe.blueprint_v2.json",
    )

    assert request["sample_region"] == {
        "x": 1,
        "y": 1,
        "width": 2,
        "height": 1,
    }
    assert request["sample_region"] != {
        "x": 101,
        "y": 201,
        "width": 2,
        "height": 1,
    }


def test_a08_meter_and_template_commit_require_human_confirmation_and_window_client() -> None:
    frozen = _projection()
    candidate = prepare_frozen_region_candidate(
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_region_interaction(frozen),
        frozen_visual_projection=frozen,
        current_visual_projection=frozen,
    )

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        meter_authoring_request_from_region(
            candidate,
            human_confirmed=False,
            provider_id="wgc_window",
            measurement_key="target_hp",
            target_rgb=[214, 52, 62],
            tolerance=18,
        )
    assert exc_info.value.code == CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED

    non_window = _projection()
    non_window["frame"]["coordinate_space"] = "screen"
    non_window_candidate = prepare_frozen_region_candidate(
        view_state="FROZEN",
        automatic_freeze=False,
        interaction={
            **_region_interaction(non_window),
            "geometry_identity": _identity(non_window),
        },
        frozen_visual_projection=non_window,
        current_visual_projection=non_window,
    )

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        meter_authoring_request_from_region(
            non_window_candidate,
            human_confirmed=True,
            provider_id="mss_virtual_desktop",
            measurement_key="target_hp",
            target_rgb=[214, 52, 62],
            tolerance=18,
        )
    assert exc_info.value.code == CANVAS_AUTHORING_COORDINATE_SPACE_UNSUPPORTED

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        patch_template_authoring_request_from_region(
            non_window_candidate,
            human_confirmed=True,
            provider_id="mss_virtual_desktop",
            template_key="target_icon",
            template_rgb=[[[1, 2, 3]]],
        )
    assert exc_info.value.code == CANVAS_AUTHORING_COORDINATE_SPACE_UNSUPPORTED


def test_a08_frozen_region_can_copy_bounded_rgb_patch_without_new_capture() -> None:
    frozen = _projection()
    candidate = prepare_frozen_region_candidate(
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_region_interaction(frozen),
        frozen_visual_projection=frozen,
        current_visual_projection=frozen,
    )
    # 4x3 tightly packed RGB image. Pixel values are [n,n+1,n+2].
    pixels = bytes(range(36))

    patch = extract_rgb_patch_from_frozen_frame(
        candidate,
        frame_buffer=pixels,
        frame_width=4,
        frame_height=3,
        frame_stride=12,
        pixel_format="RGB",
    )

    assert patch == [
        [
            [15, 16, 17],
            [18, 19, 20],
        ]
    ]
    request = patch_template_authoring_request_from_region(
        candidate,
        human_confirmed=True,
        provider_id="wgc_window",
        template_key="training_target_icon",
        template_rgb=patch,
        minimum_similarity=0.97,
        anchor_tolerance=20,
    )
    assert request["template_rgb"] == patch
    assert request["template_key"] == "training_target_icon"


def test_a08_template_selection_never_silently_resizes_over_64px() -> None:
    frozen = _projection()
    candidate = prepare_frozen_region_candidate(
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_region_interaction(frozen),
        frozen_visual_projection=frozen,
        current_visual_projection=frozen,
    )
    oversized = type(candidate)(
        kind=candidate.kind,
        geometry_identity=candidate.geometry_identity,
        frame_local_rect=(0, 0, 65, 1),
        coordinate_rect=(100, 200, 65, 1),
    )

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        extract_rgb_patch_from_frozen_frame(
            oversized,
            frame_buffer=bytes(65 * 3),
            frame_width=65,
            frame_height=1,
            frame_stride=65 * 3,
        )

    assert exc_info.value.code == CANVAS_AUTHORING_TEMPLATE_TOO_LARGE


def test_a08_detection_accepts_only_current_a06_resolved_evidence() -> None:
    frozen = _projection()
    candidate = prepare_frozen_detection_candidate(
        view_state="FROZEN",
        automatic_freeze=False,
        evidence_id="evidence-target-1",
        overlay_snapshot=_overlay_snapshot(frozen, state="CURRENT"),
        frozen_visual_projection=frozen,
        current_visual_projection=_projection(
            frame_id="frame-11",
            publication_sequence=11,
        ),
    )

    assert candidate.evidence_id == "evidence-target-1"
    assert candidate.semantic_role == "target"
    assert candidate.source_types == ("yolo",)

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        prepare_frozen_detection_candidate(
            view_state="FROZEN",
            automatic_freeze=False,
            evidence_id="evidence-target-1",
            overlay_snapshot=_overlay_snapshot(frozen, state="STALE"),
            frozen_visual_projection=frozen,
            current_visual_projection=frozen,
        )
    assert exc_info.value.code == CANVAS_AUTHORING_OVERLAY_NOT_CURRENT


def test_a08_detection_projects_dynamic_target_semantics_not_static_bbox() -> None:
    frozen = _projection()
    candidate = prepare_frozen_detection_candidate(
        view_state="FROZEN",
        automatic_freeze=False,
        evidence_id="evidence-target-1",
        overlay_snapshot=_overlay_snapshot(frozen),
        frozen_visual_projection=frozen,
        current_visual_projection=frozen,
    )

    intent = dynamic_target_authoring_intent_from_detection(
        candidate,
        human_confirmed=True,
    )

    assert intent["allowed_runtime_bridges"] == [
        "target.from_structured_geometry",
        "target.from_recognition",
    ]
    assert intent["static_bbox_persisted"] is False
    assert intent["static_point_persisted"] is False
    assert intent["requires_runtime_fresh_evidence"] is True
    assert "coordinate_rect" not in intent
    assert "x" not in intent
    assert "y" not in intent


def test_a08_ingress_imports_no_writer_runner_input_or_project_asset_authority() -> None:
    source_path = ROOT / "automation_studio" / "gameplay_canvas_authoring_ingress.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(str(node.module or ""))

    forbidden_prefixes = (
        "automation_studio.blueprint_v2.serializer",
        "automation_studio.runtime_plan.runner",
        "automation_studio.koyori_project_asset_index",
        "automation_studio.koyori_project_asset_adoption",
        "automation_studio.input",
        "automation_studio.capture_backend",
    )
    assert not any(
        module.startswith(prefix)
        for module in imported
        for prefix in forbidden_prefixes
    )
    assert "save_blueprint_v2" not in source
    assert "json.dump" not in source
    assert "write_text" not in source
    assert "open(" not in source
