from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.authoritative_visual_projection import (
    AUTHORITATIVE_VISUAL_PROJECTION_CONTRACT,
    VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
    VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
    VISUAL_PROJECTION_NO_FRAME,
    VISUAL_PROJECTION_SUBSCRIPTION_CLOSED,
    VISUAL_PROJECTION_UNCHANGED,
    VISUAL_PROJECTION_UPDATED,
    VISUAL_PUBLISH_ACCEPTED,
    VISUAL_PUBLISH_STALE_AUTHORITY,
    AuthoritativeVisualProjectionError,
    AuthoritativeVisualProjectionHub,
    VisualFrameDescriptor,
    authoritative_visual_projection_authority_facts,
    project_scene_visual_identity_match,
)


def _clock():
    value = [100.0]

    def now() -> float:
        value[0] += 0.001
        return value[0]

    return now


def _frame(frame_id: int, *, materialization_id: str = "mat-1") -> VisualFrameDescriptor:
    return VisualFrameDescriptor(
        frame_id=str(frame_id),
        captured_at_monotonic=10.0 + frame_id / 1000.0,
        backend_id="wgc",
        backend_generation=3,
        source_generation=4,
        device_generation=5,
        window_generation=6,
        materialization_id=materialization_id,
        coordinate_space="window_client",
        capture_region=(0, 0, 1280, 720),
        content_size=(1280, 720),
        pixel_format="RGB",
        payload_ref=f"slot:{frame_id}",
        payload_transport="future_shared_latest_frame_plane",
        payload_byte_size=1280 * 720 * 3,
    )


def test_a01_contract_is_projection_only_and_authority_free() -> None:
    facts = authoritative_visual_projection_authority_facts()

    assert facts["contract"] == AUTHORITATIVE_VISUAL_PROJECTION_CONTRACT
    assert facts["producer_neutral"] is True
    assert facts["single_writer"] is True
    assert facts["authority_epoch"] is True
    assert facts["latest_only"] is True
    assert facts["slow_consumer_drop_old"] is True
    assert facts["bounded_retained_projection_count"] == 1
    assert facts["subscriber_queue_count"] == 0
    assert facts["raw_pixel_transport_owned"] is False
    assert facts["raw_pixel_payload_embedded"] is False
    assert facts["capture_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["input_authority"] is False
    assert facts["scheduler_authority"] is False
    assert facts["model_authority"] is False


def test_a01_exactly_one_writer_may_own_an_epoch() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    writer = hub.acquire_writer(
        owner_kind=VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
        owner_id="resident",
        source_session_id="resident-session-1",
    )

    assert writer.authority_epoch == 1
    with pytest.raises(AuthoritativeVisualProjectionError) as exc_info:
        hub.acquire_writer(
            owner_kind=VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
            owner_id="run-1",
            source_session_id="run-session-1",
        )

    assert exc_info.value.code == "AUTHORITATIVE_VISUAL_AUTHORITY_ALREADY_OWNED"
    snapshot = hub.snapshot()
    assert snapshot["active_writer"]["writer_id"] == writer.writer_id
    assert snapshot["retained_projection_count"] == 0


def test_a01_latest_only_subscription_never_builds_a_consumer_queue() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    writer = hub.acquire_writer(
        owner_kind=VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
        owner_id="resident",
    )
    subscription = hub.subscribe("gameplay-live-canvas")

    assert hub.publish(writer, _frame(1)).reason == VISUAL_PUBLISH_ACCEPTED
    first = subscription.poll_latest()
    assert first.status == VISUAL_PROJECTION_UPDATED
    assert first.projection is not None
    assert first.projection.frame.frame_id == "1"

    for frame_id in (2, 3, 4):
        assert hub.publish(writer, _frame(frame_id)).accepted is True

    latest = subscription.poll_latest()
    assert latest.status == VISUAL_PROJECTION_UPDATED
    assert latest.projection is not None
    assert latest.projection.frame.frame_id == "4"
    assert latest.skipped_publications == 2

    snapshot = hub.snapshot()
    assert snapshot["retained_projection_count"] == 1
    assert snapshot["retained_frame_queue_depth"] == 0
    assert snapshot["subscriber_queue_count"] == 0
    assert snapshot["publish_count"] == 4


def test_a01_unchanged_poll_does_not_duplicate_publications() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    writer = hub.acquire_writer(owner_kind="test-producer", owner_id="test-owner")
    subscription = hub.subscribe("consumer")

    hub.publish(writer, _frame(1))
    assert subscription.poll_latest().status == VISUAL_PROJECTION_UPDATED
    unchanged = subscription.poll_latest()

    assert unchanged.status == VISUAL_PROJECTION_UNCHANGED
    assert unchanged.skipped_publications == 0
    assert unchanged.projection is not None
    assert unchanged.projection.frame.frame_id == "1"


def test_a01_release_clears_current_authority_and_stale_writer_cannot_publish() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    writer = hub.acquire_writer(
        owner_kind=VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
        owner_id="resident",
    )
    subscription = hub.subscribe("gameplay-live-canvas")
    assert hub.publish(writer, _frame(1)).accepted is True
    assert subscription.poll_latest().status == VISUAL_PROJECTION_UPDATED

    released = hub.release_writer(writer, reason="yield_to_active_run")
    assert released["released"] is True
    assert hub.snapshot()["retained_projection_count"] == 0
    assert subscription.poll_latest().status == VISUAL_PROJECTION_NO_FRAME

    rejected = hub.publish(writer, _frame(2))
    assert rejected.accepted is False
    assert rejected.reason != VISUAL_PUBLISH_ACCEPTED


def test_a01_handoff_mints_new_epoch_and_old_callback_fails_closed() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    resident = hub.acquire_writer(
        owner_kind=VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
        owner_id="resident",
        source_session_id="resident-session",
    )
    subscription = hub.subscribe("gameplay-live-canvas")
    hub.publish(resident, _frame(1))
    first = subscription.poll_latest()
    assert first.projection is not None and first.projection.authority_epoch == 1

    assert hub.release_writer(resident, reason="yield_to_active_run")["released"] is True
    active_run = hub.acquire_writer(
        owner_kind=VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
        owner_id="canonical-run-42",
        source_session_id="run-session",
    )
    assert active_run.authority_epoch == 2

    stale = hub.publish(resident, _frame(2))
    assert stale.accepted is False
    assert stale.reason == VISUAL_PUBLISH_STALE_AUTHORITY

    current = hub.publish(active_run, _frame(1, materialization_id="run-mat"))
    assert current.accepted is True
    polled = subscription.poll_latest()
    assert polled.status == VISUAL_PROJECTION_UPDATED
    assert polled.authority_changed is True
    assert polled.skipped_publications == 0
    assert polled.projection is not None
    assert polled.projection.authority_epoch == 2
    assert polled.projection.owner_id == "canonical-run-42"


def test_a01_run_to_resident_reentry_gets_third_epoch_without_old_frame_reuse() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    resident_1 = hub.acquire_writer(owner_kind="resident_observation", owner_id="resident")
    hub.publish(resident_1, _frame(1))
    assert hub.release_writer(resident_1, reason="yield")["released"] is True

    run = hub.acquire_writer(owner_kind="canonical_active_run", owner_id="run")
    hub.publish(run, _frame(1, materialization_id="run-mat"))
    assert hub.release_writer(run, reason="run_terminal_cleanup")["released"] is True

    resident_2 = hub.acquire_writer(owner_kind="resident_observation", owner_id="resident")
    assert resident_2.authority_epoch == 3
    assert hub.latest() is None

    hub.publish(resident_2, _frame(10, materialization_id="resident-mat-2"))
    latest = hub.latest()
    assert latest is not None
    assert latest.authority_epoch == 3
    assert latest.frame.frame_id == "10"


def test_a01_projection_contains_descriptor_not_raw_pixels_or_framelease() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    writer = hub.acquire_writer(owner_kind="resident_observation", owner_id="resident")
    result = hub.publish(writer, _frame(1))

    payload = result.projection.to_dict() if result.projection is not None else {}
    assert payload["raw_pixel_payload_embedded"] is False
    assert payload["framelease_owned"] is False
    assert payload["frame"]["payload_ref"] == "slot:1"
    assert "payload" not in payload["frame"]
    assert payload["capture_authority"] is False
    assert payload["runner_authority"] is False
    assert payload["input_authority"] is False


def test_a01_scene_overlay_requires_exact_frame_identity() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    writer = hub.acquire_writer(owner_kind="resident_observation", owner_id="resident")
    published = hub.publish(writer, _frame(7))
    projection = published.projection
    assert projection is not None

    scene = {
        "frame_id": "7",
        "perception": {
            "frame_manifest": {
                "frame_id": 7,
                "backend_id": "wgc",
                "backend_generation": 3,
                "source_generation": 4,
                "device_generation": 5,
                "window_generation": 6,
                "materialization_id": "mat-1",
                "coordinate_space": "window_client",
            }
        },
    }
    matched = project_scene_visual_identity_match(projection, scene)
    assert matched["matched"] is True
    assert all(matched["checks"].values())

    stale_scene = {
        **scene,
        "frame_id": "6",
    }
    mismatch = project_scene_visual_identity_match(projection, stale_scene)
    assert mismatch["matched"] is False
    assert mismatch["checks"]["frame_id"] is False


def test_a01_subscription_close_has_no_producer_side_effect() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    writer = hub.acquire_writer(owner_kind="resident_observation", owner_id="resident")
    first = hub.subscribe("canvas-a")
    second = hub.subscribe("diagnostics-b")

    first.close()
    assert first.poll_latest().status == VISUAL_PROJECTION_SUBSCRIPTION_CLOSED

    published = hub.publish(writer, _frame(1))
    assert published.accepted is True
    assert second.poll_latest().status == VISUAL_PROJECTION_UPDATED
    assert hub.snapshot()["active_writer"]["writer_id"] == writer.writer_id


def test_a01_hub_close_revokes_projection_without_closing_external_producer() -> None:
    hub = AuthoritativeVisualProjectionHub(now_monotonic=_clock())
    writer = hub.acquire_writer(owner_kind="resident_observation", owner_id="resident")
    hub.publish(writer, _frame(1))

    hub.close()
    snapshot = hub.snapshot()
    assert snapshot["closed"] is True
    assert snapshot["active_writer"] == {}
    assert snapshot["latest_projection"] == {}
    assert snapshot["retained_projection_count"] == 0

    rejected = hub.publish(writer, _frame(2))
    assert rejected.accepted is False


def test_a01_module_imports_no_capture_runner_input_or_qt_authority() -> None:
    source_path = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "authoritative_visual_projection.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.append(str(node.module or ""))

    forbidden_prefixes = (
        "automation_studio.capture",
        "automation_studio.runtime_plan",
        "automation_studio.unified_perception",
        "automation_studio.resident",
        "automation_studio.live_capture_label_mode",
        "PySide6",
    )
    assert not any(
        module.startswith(forbidden_prefixes)
        for module in imported_modules
    )
