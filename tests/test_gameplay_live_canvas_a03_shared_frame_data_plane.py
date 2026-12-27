from __future__ import annotations

from pathlib import Path
import ast
import inspect

from automation_studio.authoritative_visual_data_plane import (
    DATA_PLANE_NO_SUBSCRIBER,
    DATA_PLANE_PAYLOAD_TOO_LARGE,
    DATA_PLANE_READ_OK,
    DATA_PLANE_SLOT_STALE_OR_BUSY,
    DATA_PLANE_STALE_WRITER,
    SHARED_MEMORY_TRANSPORT,
    SharedFramePayloadRef,
    SharedLatestFrameDataPlane,
    SharedLatestFrameReader,
    authoritative_visual_data_plane_authority_facts,
)
from automation_studio.authoritative_visual_handoff import (
    AuthoritativeVisualHandoffCoordinator,
)
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.capture_backend_v2_runtime import (
    CaptureBackendV2Config,
    CaptureBackendV2Session,
)
from automation_studio.framebus_latest_only import FrameSnapshot


ROOT = Path(__file__).resolve().parents[1]


def _frame(frame_id: int, payload: bytes) -> FrameSnapshot:
    return FrameSnapshot(
        frame_id=frame_id,
        captured_at_monotonic=100.0 + frame_id / 1000.0,
        backend_id="test",
        backend_generation=1,
        coordinate_space="screen",
        capture_region=(0, 0, max(1, len(payload)), 1),
        content_size=(max(1, len(payload)), 1),
        pixel_format="R8",
        payload=payload,
        source_generation=1,
        device_generation=1,
        window_generation=0,
        materialization_id="mat",
    )


def test_a03_contract_is_fixed_bounded_latest_only_not_image_queue() -> None:
    facts = authoritative_visual_data_plane_authority_facts()

    assert facts["transport"] == SHARED_MEMORY_TRANSPORT
    assert facts["slot_count"] == 2
    assert facts["latest_only"] is True
    assert facts["fixed_capacity"] is True
    assert facts["double_buffer"] is True
    assert facts["reusable_consumer_buffer"] is True
    assert facts["torn_read_rejected"] is True
    assert facts["frame_queue_depth"] == 0
    assert facts["subscriber_queue_count"] == 0
    assert facts["demand_driven"] is True
    assert facts["no_pixel_copy_without_subscriber"] is True
    assert facts["png_jpeg_encoding"] is False
    assert facts["temporary_image_files"] is False
    assert facts["json_or_base64_pixel_payload"] is False
    assert facts["capture_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["scheduler_authority"] is False


def test_a03_plane_is_lazy_and_allocation_stays_constant_across_many_frames() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    token = plane.activate_writer(authority_epoch=1, writer_id="writer-1")
    try:
        before = plane.snapshot()
        assert before["allocated"] is False
        assert before["allocated_bytes"] == 0

        skipped = plane.publish_frame(token, _frame(1, b"a" * 1024))
        assert skipped.accepted is False
        assert skipped.reason == DATA_PLANE_NO_SUBSCRIBER
        still_idle = plane.snapshot()
        assert still_idle["allocated"] is False
        assert still_idle["allocated_bytes"] == 0
        assert still_idle["no_subscriber_skip_count"] == 1

        plane.subscribe("gameplay-live-canvas")
        first = plane.publish_frame(token, _frame(2, b"a" * 1024))
        assert first.accepted is True
        allocated = plane.snapshot()
        shm_name = allocated["shm_name"]
        allocated_bytes = allocated["allocated_bytes"]
        assert allocated_bytes == plane.total_capacity_bytes
        assert allocated["frame_queue_depth"] == 0

        for frame_id in range(3, 103):
            payload = bytes([frame_id % 251]) * (512 + frame_id)
            result = plane.publish_frame(token, _frame(frame_id, payload))
            assert result.accepted is True

        after = plane.snapshot()
        assert after["shm_name"] == shm_name
        assert after["allocated_bytes"] == allocated_bytes
        assert after["maximum_allocated_bytes"] == allocated_bytes
        assert after["publish_count"] == 101
        assert after["frame_queue_depth"] == 0
        assert after["subscriber_queue_count"] == 0
    finally:
        plane.close()


def test_a03_no_subscriber_means_no_shared_memory_allocation_or_pixel_copy() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    token = plane.activate_writer(authority_epoch=1, writer_id="writer-1")
    try:
        for frame_id in range(1, 101):
            result = plane.publish_frame(
                token,
                _frame(frame_id, bytes([frame_id % 251]) * 2048),
            )
            assert result.accepted is False
            assert result.reason == DATA_PLANE_NO_SUBSCRIBER

        snapshot = plane.snapshot()
        assert snapshot["allocated"] is False
        assert snapshot["allocated_bytes"] == 0
        assert snapshot["publish_count"] == 0
        assert snapshot["no_subscriber_skip_count"] == 100
        assert snapshot["subscriber_count"] == 0
        assert snapshot["frame_queue_depth"] == 0
    finally:
        plane.close()


def test_a03_unsubscribed_plane_stops_pixel_copy_without_growing_storage() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    token = plane.activate_writer(authority_epoch=1, writer_id="writer-1")
    try:
        plane.subscribe("gameplay-live-canvas")
        assert plane.publish_frame(token, _frame(1, b"a" * 1024)).accepted is True
        allocated = plane.snapshot()["allocated_bytes"]
        publish_count = plane.snapshot()["publish_count"]

        plane.unsubscribe("gameplay-live-canvas")
        skipped = plane.publish_frame(token, _frame(2, b"b" * 1024))
        assert skipped.accepted is False
        assert skipped.reason == DATA_PLANE_NO_SUBSCRIBER

        snapshot = plane.snapshot()
        assert snapshot["subscriber_count"] == 0
        assert snapshot["publish_count"] == publish_count
        assert snapshot["allocated_bytes"] == allocated
        assert snapshot["maximum_allocated_bytes"] == allocated
        assert snapshot["no_subscriber_skip_count"] == 1
    finally:
        plane.close()


def test_a03_reader_reuses_caller_buffer_without_decoding_or_temp_file() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    token = plane.activate_writer(authority_epoch=1, writer_id="writer-1")
    reader = SharedLatestFrameReader()
    target = bytearray(4096)
    plane.subscribe("gameplay-live-canvas")
    try:
        payload = bytes(range(64)) * 16
        published = plane.publish_frame(token, _frame(1, payload))
        assert published.accepted is True

        parsed = SharedFramePayloadRef.decode(published.payload_ref)
        assert parsed.shm_name
        assert parsed.payload_size == len(payload)
        assert published.payload_transport == SHARED_MEMORY_TRANSPORT

        result = reader.read_latest_into(published.payload_ref, target)
        assert result.ok is True
        assert result.reason == DATA_PLANE_READ_OK
        assert bytes(target[: len(payload)]) == payload

        second_payload = b"z" * 777
        second = plane.publish_frame(token, _frame(2, second_payload))
        assert second.accepted is True
        result2 = reader.read_latest_into(second.payload_ref, target)
        assert result2.ok is True
        assert bytes(target[: len(second_payload)]) == second_payload
        assert id(target) == id(target)
    finally:
        reader.close()
        plane.close()


def test_a03_overwritten_slot_ref_fails_closed_instead_of_returning_torn_pixels() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    token = plane.activate_writer(authority_epoch=1, writer_id="writer-1")
    reader = SharedLatestFrameReader()
    target = bytearray(4096)
    plane.subscribe("gameplay-live-canvas")
    try:
        first = plane.publish_frame(token, _frame(1, b"1" * 128))
        plane.publish_frame(token, _frame(2, b"2" * 128))
        latest = plane.publish_frame(token, _frame(3, b"3" * 128))

        stale = reader.read_latest_into(first.payload_ref, target)
        assert stale.ok is False
        assert stale.reason == DATA_PLANE_SLOT_STALE_OR_BUSY

        current = reader.read_latest_into(latest.payload_ref, target)
        assert current.ok is True
        assert bytes(target[:128]) == b"3" * 128
    finally:
        reader.close()
        plane.close()


def test_a03_oversized_frame_is_rejected_without_hot_path_resize() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=1024)
    token = plane.activate_writer(authority_epoch=1, writer_id="writer-1")
    plane.subscribe("gameplay-live-canvas")
    try:
        small = plane.publish_frame(token, _frame(1, b"a" * 512))
        assert small.accepted is True
        before = plane.snapshot()

        oversized = plane.publish_frame(token, _frame(2, b"b" * 2048))
        assert oversized.accepted is False
        assert oversized.reason == DATA_PLANE_PAYLOAD_TOO_LARGE

        after = plane.snapshot()
        assert after["shm_name"] == before["shm_name"]
        assert after["allocated_bytes"] == before["allocated_bytes"]
        assert after["maximum_allocated_bytes"] == before["maximum_allocated_bytes"]
    finally:
        plane.close()


def test_a03_old_authority_writer_cannot_overwrite_new_epoch_pixels() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    old = plane.activate_writer(authority_epoch=1, writer_id="writer-old")
    plane.subscribe("gameplay-live-canvas")
    try:
        assert plane.publish_frame(old, _frame(1, b"a" * 128)).accepted is True
        assert plane.deactivate_writer(old) is True

        new = plane.activate_writer(authority_epoch=2, writer_id="writer-new")
        stale = plane.publish_frame(old, _frame(2, b"x" * 128))
        assert stale.accepted is False
        assert stale.reason == DATA_PLANE_STALE_WRITER
        assert plane.publish_frame(new, _frame(3, b"b" * 128)).accepted is True
    finally:
        plane.close()


def test_a03_capture_session_enriches_manifest_with_opaque_shared_ref() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=32 * 1024)
    coordinator = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    publisher = coordinator.frame_data_plane_publisher_for_resident_session(
        "resident-session-a"
    )
    session = CaptureBackendV2Session(
        CaptureBackendV2Config(),
        frame_data_plane_publisher=publisher,
    )
    reader = SharedLatestFrameReader()
    plane.subscribe("gameplay-live-canvas")
    try:
        session.start()
        event = session.capture_once()
        assert event.ok is True
        assert event.event == "frame_published"
        manifest = event.frame_manifest
        assert manifest["payload_transport"] == SHARED_MEMORY_TRANSPORT
        assert manifest["payload_ref"]
        assert int(manifest["payload_byte_size"]) > 0

        latest = session.bus.latest()
        assert latest is not None
        target = bytearray(len(latest.payload))
        read = reader.read_latest_into(manifest["payload_ref"], target)
        assert read.ok is True
        assert bytes(target[: len(latest.payload)]) == latest.payload

        scene = {
            "frame_id": str(manifest["frame_id"]),
            "perception": {"frame_manifest": dict(manifest)},
        }
        projected = coordinator.publish_resident_scene_state(
            scene,
            "resident-session-a",
        )
        assert projected.accepted is True
        latest_projection = coordinator.snapshot()["latest_projection"]
        assert latest_projection["frame"]["payload_ref"] == manifest["payload_ref"]
        assert latest_projection["frame"]["payload_transport"] == SHARED_MEMORY_TRANSPORT
    finally:
        reader.close()
        session.stop("test_complete")
        coordinator.close()


def test_a03_data_plane_failure_never_changes_accepted_capture_semantics() -> None:
    def broken_publisher(_frame):
        raise RuntimeError("presentation transport failed")

    session = CaptureBackendV2Session(
        CaptureBackendV2Config(),
        frame_data_plane_publisher=broken_publisher,
    )
    try:
        session.start()
        event = session.capture_once()
        assert event.ok is True
        assert event.event == "frame_published"
        assert "payload_ref" not in event.frame_manifest
        summary = session.summary()
        assert summary["frame_data_plane"]["drop_count"] == 1
        assert summary["published_frame_count"] == 1
    finally:
        session.stop("test_complete")


def test_a03_active_run_handoff_revokes_resident_pixel_writer() -> None:
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    coordinator = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    resident_publish = coordinator.frame_data_plane_publisher_for_resident_session(
        "resident-session"
    )
    plane.subscribe("gameplay-live-canvas")
    try:
        first = resident_publish(_frame(1, b"a" * 128))
        assert first["accepted"] is True
        before = plane.snapshot()["publish_count"]

        coordinator.handoff_to_active_run("run-1")
        stale = resident_publish(_frame(2, b"x" * 128))
        assert stale["accepted"] is False
        assert plane.snapshot()["publish_count"] == before

        run_publish = coordinator.frame_data_plane_publisher_for_run("run-1")
        current = run_publish(_frame(3, b"b" * 128))
        assert current["accepted"] is True
        assert plane.snapshot()["publish_count"] == before + 1
    finally:
        coordinator.close()


def test_a03_runtime_service_bundle_preserves_a02_final_field_and_keeps_new_capability_keyword_only() -> None:
    fields = list(RuntimeServiceBundle.__dataclass_fields__)
    assert fields[-5:-1] == ["capture_frame_data_plane_publisher", "yolo_executor",
                            "yolo_backend_registry", "yolo_capture_provider"]
    assert fields[-1] == "capture_diagnostics_observer"

    signature = inspect.signature(RuntimeServiceBundle)
    for name in fields[-4:-1]:
        assert signature.parameters[name].kind is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["capture_frame_data_plane_publisher"].kind is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["capture_diagnostics_observer"].kind is not inspect.Parameter.KEYWORD_ONLY


def test_a03_product_chain_threads_data_plane_without_second_capture_path() -> None:
    runtime_product = (
        ROOT / "automation_studio" / "blueprint_runtime_product.py"
    ).read_text(encoding="utf-8")
    read_only = (
        ROOT / "automation_studio" / "read_only_perception_product.py"
    ).read_text(encoding="utf-8")
    capture_product = (
        ROOT / "automation_studio" / "capture_backend_product.py"
    ).read_text(encoding="utf-8")
    perception = (
        ROOT / "automation_studio" / "unified_perception.py"
    ).read_text(encoding="utf-8")
    resident = (
        ROOT / "automation_studio" / "resident_environment_context.py"
    ).read_text(encoding="utf-8")

    runtime_tree = ast.parse(runtime_product)
    runtime_calls = [
        node
        for node in ast.walk(runtime_tree)
        if isinstance(node, ast.Call)
        and (
            (
                isinstance(node.func, ast.Name)
                and node.func.id == "materialize_read_only_perception_product"
            )
            or (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "materialize_read_only_perception_product"
            )
        )
    ]
    assert runtime_calls, "canonical product must materialize the shared read-only perception product"

    def _is_services_data_plane(value: ast.AST) -> bool:
        return (
            isinstance(value, ast.Attribute)
            and value.attr == "capture_frame_data_plane_publisher"
            and isinstance(value.value, ast.Name)
            and value.value.id == "services"
        )

    assert any(
        keyword.arg == "frame_data_plane_publisher"
        and _is_services_data_plane(keyword.value)
        for call in runtime_calls
        for keyword in call.keywords
    ), "canonical product must thread services.capture_frame_data_plane_publisher into the existing perception materializer"

    assert "frame_data_plane_publisher=frame_data_plane_publisher" in read_only.replace(" ", "")
    assert "frame_data_plane_publisher=frame_data_plane_publisher" in capture_product.replace(" ", "")
    assert "frame_data_plane_publisher=frame_data_plane_publisher" in perception.replace(" ", "")
    assert "visual_frame_publisher_factory" in resident
    assert "materialize_read_only_perception_product(" in resident


def test_a03_data_plane_source_has_no_image_codec_qt_or_capture_authority_imports() -> None:
    source = (
        ROOT / "automation_studio" / "authoritative_visual_data_plane.py"
    ).read_text(encoding="utf-8")

    assert "from PySide6" not in source
    assert "import cv2" not in source
    assert "from PIL" not in source
    assert "LiveCaptureLabelSession" not in source
    assert "CaptureBackendV2Session" not in source
    assert "runtime_plan.runner" not in source
