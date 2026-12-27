from __future__ import annotations

import ast
from pathlib import Path

from automation_studio.authoritative_visual_data_plane import (
    DATA_PLANE_NO_SUBSCRIBER,
    SharedLatestFrameDataPlane,
)
from automation_studio.authoritative_visual_handoff import (
    AuthoritativeVisualHandoffCoordinator,
)
from automation_studio.authoritative_visual_live_client import (
    LIVE_CANVAS_UNCHANGED,
    AuthoritativeVisualLiveClient,
    authoritative_visual_live_client_authority_facts,
)
from automation_studio.framebus_latest_only import FrameSnapshot
from automation_studio.resident_local_control import (
    CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE,
    CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)


ROOT = Path(__file__).resolve().parents[1]


def _frame(frame_id: int, *, width: int = 8, height: int = 4) -> FrameSnapshot:
    payload = bytes([frame_id % 251]) * (width * height * 3)
    return FrameSnapshot(
        frame_id=frame_id,
        captured_at_monotonic=100.0 + frame_id / 1000.0,
        backend_id="test",
        backend_generation=1,
        coordinate_space="window_client",
        capture_region=(0, 0, width, height),
        content_size=(width, height),
        pixel_format="RGB",
        payload=payload,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="mat-a04",
    )


def _publish_resident_frame(
    coordinator: AuthoritativeVisualHandoffCoordinator,
    session_id: str,
    frame: FrameSnapshot,
) -> dict:
    publisher = coordinator.frame_data_plane_publisher_for_resident_session(
        session_id
    )
    data_result = dict(publisher(frame))
    manifest = dict(frame.manifest())
    manifest.update(
        {
            key: value
            for key, value in data_result.items()
            if key in {"payload_ref", "payload_transport", "payload_byte_size"}
            and value not in (None, "")
        }
    )
    projection = coordinator.publish_resident_scene_state(
        {
            "fresh": True,
            "frame_id": str(frame.frame_id),
            "perception": {"frame_manifest": manifest},
        },
        session_id,
    )
    return {
        "data": data_result,
        "projection": projection.to_dict(),
        "payload": frame.payload,
    }


class _CoordinatorController:
    def __init__(self, coordinator: AuthoritativeVisualHandoffCoordinator) -> None:
        self.coordinator = coordinator
        self.subscribe_calls = 0
        self.snapshot_calls = 0
        self.unsubscribe_calls = 0

    def authoritative_visual_subscribe(self, *, consumer_id: str):
        self.subscribe_calls += 1
        return self.coordinator.subscribe_frame_data_plane(consumer_id)

    def authoritative_visual_snapshot(self):
        self.snapshot_calls += 1
        return self.coordinator.snapshot()

    def authoritative_visual_unsubscribe(self, *, consumer_id: str):
        self.unsubscribe_calls += 1
        return self.coordinator.unsubscribe_frame_data_plane(consumer_id)


def test_a04_live_client_is_readonly_metadata_plus_shared_memory_only() -> None:
    facts = authoritative_visual_live_client_authority_facts()

    assert facts["control_metadata_only"] is True
    assert facts["opaque_shared_memory_payload_ref"] is True
    assert facts["single_reusable_consumer_buffer"] is True
    assert facts["frame_queue_depth"] == 0
    assert facts["image_file_transport"] is False
    assert facts["png_jpeg_decode"] is False
    assert facts["observe_request_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["scheduler_authority"] is False


def test_a04_subscribe_poll_reuses_one_consumer_buffer_and_drops_unchanged() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    coordinator = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    controller = _CoordinatorController(coordinator)
    client = AuthoritativeVisualLiveClient(
        controller,
        consumer_id="a04-canvas",
        max_consumer_buffer_bytes=4096,
    )
    try:
        started = client.start()
        assert started["started"] is True
        assert controller.subscribe_calls == 1
        assert plane.snapshot()["subscriber_count"] == 1

        first_source = _frame(1)
        first_publish = _publish_resident_frame(
            coordinator,
            "resident-session",
            first_source,
        )
        assert first_publish["data"]["accepted"] is True

        first = client.poll_latest()
        assert first.updated is True
        assert first.buffer is not None
        first_buffer_id = id(first.buffer)
        assert bytes(first.buffer[: len(first_source.payload)]) == first_source.payload

        unchanged = client.poll_latest()
        assert unchanged.updated is False
        assert unchanged.reason == LIVE_CANVAS_UNCHANGED

        second_source = _frame(2)
        second_publish = _publish_resident_frame(
            coordinator,
            "resident-session",
            second_source,
        )
        assert second_publish["data"]["accepted"] is True

        second = client.poll_latest()
        assert second.updated is True
        assert second.buffer is not None
        assert id(second.buffer) == first_buffer_id
        assert bytes(second.buffer[: len(second_source.payload)]) == second_source.payload
        assert controller.snapshot_calls >= 3
        assert client.snapshot()["frame_queue_depth"] == 0
    finally:
        client.stop()
        coordinator.close()


def test_a04_unsubscribe_stops_future_pixel_copy_without_touching_producer() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    coordinator = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    controller = _CoordinatorController(coordinator)
    client = AuthoritativeVisualLiveClient(
        controller,
        consumer_id="a04-canvas",
        max_consumer_buffer_bytes=4096,
    )
    try:
        client.start()
        first = _publish_resident_frame(
            coordinator,
            "resident-session",
            _frame(1),
        )
        assert first["data"]["accepted"] is True
        publish_count = plane.snapshot()["publish_count"]

        stopped = client.stop()
        assert stopped["stopped"] is True
        assert controller.unsubscribe_calls == 1
        assert plane.snapshot()["subscriber_count"] == 0

        publisher = coordinator.frame_data_plane_publisher_for_resident_session(
            "resident-session"
        )
        after = dict(publisher(_frame(2)))
        assert after["accepted"] is False
        assert after["reason"] == DATA_PLANE_NO_SUBSCRIBER
        assert plane.snapshot()["publish_count"] == publish_count
        assert coordinator.snapshot()["resident_writer_present"] is True
    finally:
        coordinator.close()


class _ControlHost:
    def __init__(self) -> None:
        self.subscribed: list[str] = []
        self.unsubscribed: list[str] = []

    def subscribe_authoritative_visual_frames(self, consumer_id: str):
        self.subscribed.append(consumer_id)
        return {
            "subscriber_count": len(self.subscribed) - len(self.unsubscribed),
            "raw_pixels": False,
        }

    def authoritative_visual_projection_snapshot(self):
        return {
            "latest_projection": {
                "authority_epoch": 7,
                "publication_sequence": 9,
                "frame": {
                    "frame_id": "11",
                    "payload_ref": "koyori-shm-v1://opaque",
                },
            },
            "raw_pixel_payload": False,
        }

    def unsubscribe_authoritative_visual_frames(self, consumer_id: str):
        self.unsubscribed.append(consumer_id)
        return {
            "subscriber_count": len(self.subscribed) - len(self.unsubscribed),
            "raw_pixels": False,
        }


def test_a04_typed_local_control_exposes_metadata_subscription_not_pixels(tmp_path) -> None:
    host = _ControlHost()
    server = ResidentLocalControlServer(
        host,  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
    )

    subscribed = server._dispatch(
        CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE,
        {"consumer_id": "gameplay-live-canvas"},
    )
    snapshot = server._dispatch(CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT, {})
    unsubscribed = server._dispatch(
        CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE,
        {"consumer_id": "gameplay-live-canvas"},
    )

    assert host.subscribed == ["gameplay-live-canvas"]
    assert host.unsubscribed == ["gameplay-live-canvas"]
    assert subscribed["raw_pixels"] is False
    assert snapshot["raw_pixel_payload"] is False
    assert snapshot["latest_projection"]["frame"]["payload_ref"].startswith(
        "koyori-shm-v1://"
    )
    assert unsubscribed["raw_pixels"] is False
    assert CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS


def test_a04_gameplay_surface_uses_shared_live_canvas_not_png_feed() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    live_client = (
        ROOT / "automation_studio" / "authoritative_visual_live_client.py"
    ).read_text(encoding="utf-8")
    canvas = (
        ROOT / "automation_studio" / "ui_qt" / "authoritative_live_canvas.py"
    ).read_text(encoding="utf-8")

    assert "AuthoritativeVisualLiveClient" in source
    assert "AuthoritativeLiveCanvasWidget" in source
    assert "live_client.poll_latest(window_target=target)" in source
    assert "QPixmap(path)" not in source
    assert "preview_label.setPixmap" not in source
    assert "controller.observe_once_with_visual()" in source  # deliberate exact-evidence button remains
    assert "poll_latest" in live_client
    assert "observe_once" not in live_client
    assert "LiveCaptureLabelSession" not in live_client
    assert "QImage(" in canvas
    canvas_tree = ast.parse(canvas)
    copy_calls = [
        node
        for node in ast.walk(canvas_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "copy"
    ]
    qpixmap_from_image_calls = [
        node
        for node in ast.walk(canvas_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "fromImage"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "QPixmap"
    ]
    assert not copy_calls, "Live Canvas must not allocate a copied image per frame"
    assert not qpixmap_from_image_calls, "Live Canvas must not materialize a QPixmap per frame"
    assert "LiveCaptureLabelSession" not in canvas


def test_a04_controller_exposes_only_typed_visual_control_methods() -> None:
    source = (
        ROOT / "automation_studio" / "koyori_desktop_shell_controller.py"
    ).read_text(encoding="utf-8")

    assert "def authoritative_visual_subscribe(" in source
    assert "CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE" in source
    assert "def authoritative_visual_snapshot(" in source
    assert "CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT" in source
    assert "def authoritative_visual_unsubscribe(" in source
    assert "CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE" in source
