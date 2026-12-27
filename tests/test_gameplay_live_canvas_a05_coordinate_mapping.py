from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.authoritative_visual_coordinates import (
    COORDINATE_FRAME_INVALID,
    COORDINATE_POINT_OUTSIDE_IMAGE,
    AuthoritativeVisualCoordinateError,
    VisualViewportTransform,
    authoritative_visual_coordinate_authority_facts,
    geometry_identity_from_projection,
)


ROOT = Path(__file__).resolve().parents[1]


def _projection(
    *,
    frame_id: str = "17",
    authority_epoch: int = 3,
    publication_sequence: int = 29,
    capture_region=(100, 200, 1280, 720),
    content_size=(1280, 720),
    coordinate_space: str = "window_client",
    source_generation: int = 4,
    window_generation: int = 6,
):
    return {
        "authority_epoch": authority_epoch,
        "publication_sequence": publication_sequence,
        "frame": {
            "frame_id": frame_id,
            "captured_at_monotonic": 123.5,
            "backend_id": "wgc",
            "backend_generation": 2,
            "source_generation": source_generation,
            "device_generation": 5,
            "window_generation": window_generation,
            "materialization_id": "mat-a05",
            "coordinate_space": coordinate_space,
            "capture_region": list(capture_region),
            "content_size": list(content_size),
            "pixel_format": "RGB",
            "payload_ref": "koyori-shm-v1://opaque",
            "payload_transport": "shared_memory_double_buffer_v0_1",
            "payload_byte_size": content_size[0] * content_size[1] * 3,
        },
    }


def test_a05_coordinate_contract_is_geometry_only() -> None:
    facts = authoritative_visual_coordinate_authority_facts()

    assert facts["letterbox_aware"] is True
    assert facts["source_pixel_roundtrip"] is True
    assert facts["canonical_coordinate_roundtrip"] is True
    assert facts["geometry_lineage_bound"] is True
    assert facts["exact_frame_identity_available"] is True
    assert facts["authoring_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["scheduler_authority"] is False


def test_a05_letterbox_transform_maps_viewport_center_to_exact_source_and_canonical_center() -> None:
    transform = VisualViewportTransform.build(
        _projection(),
        viewport_width=1000,
        viewport_height=1000,
    )

    left, top, width, height = transform.image_viewport_rect
    assert left == pytest.approx(0.0)
    assert top == pytest.approx(218.75)
    assert width == pytest.approx(1000.0)
    assert height == pytest.approx(562.5)

    point = transform.viewport_to_source(500.0, 500.0)
    assert point.ok is True
    assert point.frame_local_point == pytest.approx((640.0, 360.0))
    assert point.coordinate_point == pytest.approx((740.0, 560.0))
    assert point.normalized_point == pytest.approx((0.5, 0.5))


def test_a05_letterbox_area_is_not_mistaken_for_source_pixels() -> None:
    transform = VisualViewportTransform.build(
        _projection(),
        viewport_width=1000,
        viewport_height=1000,
    )

    outside = transform.viewport_to_source(500.0, 100.0)
    assert outside.ok is False
    assert outside.reason == COORDINATE_POINT_OUTSIDE_IMAGE
    assert outside.frame_local_point is None
    assert outside.coordinate_point is None


def test_a05_region_drag_returns_frame_local_canonical_and_normalized_geometry() -> None:
    transform = VisualViewportTransform.build(
        _projection(capture_region=(50, 70, 1280, 720)),
        viewport_width=1280,
        viewport_height=720,
    )

    selection = transform.viewport_rect_to_selection(
        320.2,
        180.2,
        640.0,
        360.0,
        minimum_source_span=2,
    )

    assert selection.ok is True
    assert selection.frame_local_rect == (320, 180, 320, 180)
    assert selection.coordinate_rect == (370, 250, 320, 180)
    assert selection.normalized_rect == pytest.approx(
        (0.25, 0.25, 0.25, 0.25)
    )
    assert selection.geometry_identity is not None
    assert selection.geometry_identity.coordinate_space == "window_client"
    assert selection.to_dict()["authoring_committed"] is False


def test_a05_region_mapping_is_direction_independent_and_clamps_to_image_edges() -> None:
    transform = VisualViewportTransform.build(
        _projection(capture_region=(10, 20, 100, 50), content_size=(100, 50)),
        viewport_width=200,
        viewport_height=200,
    )

    # Displayed image rect is x=0..200, y=50..150. Drag ends outside the image.
    selection = transform.viewport_rect_to_selection(
        160.0,
        120.0,
        -50.0,
        300.0,
        minimum_source_span=2,
    )

    assert selection.ok is True
    assert selection.frame_local_rect == (0, 35, 80, 15)
    assert selection.coordinate_rect == (10, 55, 80, 15)


def test_a05_coordinate_rect_roundtrips_to_viewport_under_letterboxing() -> None:
    transform = VisualViewportTransform.build(
        _projection(capture_region=(100, 200, 1280, 720)),
        viewport_width=1000,
        viewport_height=1000,
    )

    viewport_rect = transform.coordinate_rect_to_viewport(
        (420, 380, 320, 180)
    )
    selection = transform.viewport_rect_to_selection(
        viewport_rect[0],
        viewport_rect[1],
        viewport_rect[0] + viewport_rect[2],
        viewport_rect[1] + viewport_rect[3],
    )

    assert selection.ok is True
    assert selection.coordinate_rect == (420, 380, 320, 180)


def test_a05_geometry_lineage_changes_when_capture_identity_changes_but_not_each_frame() -> None:
    first = geometry_identity_from_projection(
        _projection(frame_id="1", publication_sequence=10)
    )
    next_frame = geometry_identity_from_projection(
        _projection(frame_id="2", publication_sequence=11)
    )
    new_source = geometry_identity_from_projection(
        _projection(
            frame_id="3",
            publication_sequence=12,
            source_generation=5,
        )
    )

    assert first.lineage_key == next_frame.lineage_key
    assert first.exact_frame_key != next_frame.exact_frame_key
    assert first.lineage_key != new_source.lineage_key


def test_a05_mismatched_capture_region_and_content_size_fail_closed() -> None:
    with pytest.raises(AuthoritativeVisualCoordinateError) as exc_info:
        geometry_identity_from_projection(
            _projection(
                capture_region=(0, 0, 640, 360),
                content_size=(1280, 720),
            )
        )

    assert exc_info.value.code == COORDINATE_FRAME_INVALID


def test_a05_qt_canvas_interaction_is_presentation_only_and_uses_mapping_contract() -> None:
    source_path = (
        ROOT / "automation_studio" / "ui_qt" / "authoritative_live_canvas.py"
    )
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert "VisualViewportTransform" in source
    assert "mousePressEvent" in source
    assert "mouseMoveEvent" in source
    assert "mouseReleaseEvent" in source
    assert "interactionCommitted" in source
    assert "viewport_rect_to_selection" in source
    assert "coordinate_rect_to_viewport" in source

    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.append(str(node.module or ""))

    forbidden = (
        "automation_studio.capture_backend",
        "automation_studio.live_capture_label_mode",
        "automation_studio.runtime_plan.runner",
        "automation_studio.gameplay_io_profiles",
    )
    assert not any(
        module.startswith(prefix)
        for module in imported_modules
        for prefix in forbidden
    )
    assert "author_observation_profile" not in source
    assert "author_meter_observation_profile" not in source

    # Prove behavior, not spelling: fields such as "input_dispatched": False
    # are explicit negative authority evidence and legitimately contain the
    # word "dispatch". Reject only executable dispatch-shaped APIs/calls.
    dispatch_calls: list[str] = []
    dispatch_definitions: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if "dispatch" in node.name.lower():
                dispatch_definitions.append(node.name)
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                call_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                call_name = node.func.attr
            else:
                call_name = ""
            if "dispatch" in call_name.lower():
                dispatch_calls.append(call_name)

    assert not dispatch_definitions, (
        "Live Canvas presentation module must not define dispatch authority: "
        + ",".join(dispatch_definitions)
    )
    assert not dispatch_calls, (
        "Live Canvas presentation module must not call dispatch APIs: "
        + ",".join(dispatch_calls)
    )


def test_a05_gameplay_surface_exposes_inspect_region_clear_without_auto_authoring() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert "② 录制素材或冻结标定" in source
    assert 'canvas_tool_select.addItem("查看点位坐标"' in source
    assert 'canvas_tool_select.addItem("框选区域"' in source
    assert 'canvas_tool_select.addItem("仅浏览画面"' in source
    assert "live_canvas.interactionCommitted.connect(on_canvas_interaction)" in source
    assert "只记录像素与标准坐标" in source
