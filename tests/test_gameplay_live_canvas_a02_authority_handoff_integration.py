from __future__ import annotations

import ast
from pathlib import Path

from automation_studio.authoritative_visual_handoff import (
    HANDOFF_ACTIVE_RUN_PUBLISHED,
    HANDOFF_CAPTURE_EVENT_IGNORED,
    HANDOFF_RESIDENT_DEFERRED_ACTIVE_RUN,
    HANDOFF_RESIDENT_PUBLISHED,
    AuthoritativeVisualHandoffCoordinator,
    authoritative_visual_handoff_authority_facts,
)
from automation_studio.authoritative_visual_projection import (
    VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN,
    VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION,
)
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunService,
)
from automation_studio.resident_environment_context import ResidentEnvironmentContext


ROOT = Path(__file__).resolve().parents[1]


def _manifest(frame_id: int, *, materialization_id: str = "mat-resident") -> dict:
    return {
        "frame_id": frame_id,
        "captured_at_monotonic": 100.0 + frame_id / 1000.0,
        "backend_id": "wgc",
        "backend_generation": 2,
        "source_generation": 3,
        "device_generation": 4,
        "window_generation": 5,
        "materialization_id": materialization_id,
        "coordinate_space": "window_client",
        "capture_region": [0, 0, 1280, 720],
        "content_size": [1280, 720],
        "pixel_format": "RGB",
        "byte_size": 1280 * 720 * 3,
        "metadata": {"provider_id": "wgc"},
    }


def _scene(frame_id: int, *, materialization_id: str = "mat-resident") -> dict:
    manifest = _manifest(frame_id, materialization_id=materialization_id)
    return {
        "fresh": True,
        "frame_id": str(frame_id),
        "coordinate_space": "window_client",
        "perception": {"frame_manifest": manifest},
    }


def _capture_event(frame_id: int, *, materialization_id: str = "mat-run") -> dict:
    return {
        "ok": True,
        "event": "frame_published",
        "frame_id": frame_id,
        "frame_manifest": _manifest(
            frame_id,
            materialization_id=materialization_id,
        ),
    }


def test_a02_authority_facts_add_no_capture_runner_input_or_pixel_transport() -> None:
    facts = authoritative_visual_handoff_authority_facts()

    assert facts["resident_to_run_to_resident_handoff"] is True
    assert facts["single_writer"] is True
    assert facts["resident_and_run_overlap_admitted"] is False
    assert facts["manifest_projection_only"] is True
    assert facts["raw_pixel_transport_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["scheduler_authority"] is False
    assert facts["model_authority"] is False


def test_a02_resident_run_resident_handoff_mints_distinct_epochs() -> None:
    coordinator = AuthoritativeVisualHandoffCoordinator()

    resident_first = coordinator.publish_resident_scene_state(
        _scene(1),
        "resident-session-a",
    )
    assert resident_first.accepted is True
    assert resident_first.reason == HANDOFF_RESIDENT_PUBLISHED
    assert resident_first.authority_epoch == 1
    snapshot = coordinator.snapshot()
    assert snapshot["active_writer"]["owner_kind"] == (
        VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION
    )

    coordinator.handoff_to_active_run("run-42")
    snapshot = coordinator.snapshot()
    assert snapshot["authority_epoch"] == 2
    assert snapshot["active_run_id"] == "run-42"
    assert snapshot["active_writer"]["owner_kind"] == (
        VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN
    )
    assert snapshot["retained_projection_count"] == 0

    run_frame = coordinator.publish_active_run_capture_event(
        "run-42",
        _capture_event(1),
    )
    assert run_frame.accepted is True
    assert run_frame.reason == HANDOFF_ACTIVE_RUN_PUBLISHED
    assert run_frame.authority_epoch == 2

    coordinator.complete_active_run("run-42")
    snapshot = coordinator.snapshot()
    assert snapshot["active_run_writer_present"] is False
    assert snapshot["retained_projection_count"] == 0

    resident_second = coordinator.publish_resident_scene_state(
        _scene(10, materialization_id="mat-resident-b"),
        "resident-session-b",
    )
    assert resident_second.accepted is True
    assert resident_second.authority_epoch == 3
    snapshot = coordinator.snapshot()
    assert snapshot["active_writer"]["owner_kind"] == (
        VISUAL_AUTHORITY_OWNER_RESIDENT_OBSERVATION
    )
    assert snapshot["active_writer"]["source_session_id"] == "resident-session-b"


def test_a02_resident_callback_cannot_overlap_current_active_run_writer() -> None:
    coordinator = AuthoritativeVisualHandoffCoordinator()
    coordinator.publish_resident_scene_state(_scene(1), "resident-session")
    coordinator.handoff_to_active_run("run-1")

    deferred = coordinator.publish_resident_scene_state(
        _scene(2),
        "resident-session",
    )

    assert deferred.accepted is False
    assert deferred.reason == HANDOFF_RESIDENT_DEFERRED_ACTIVE_RUN
    snapshot = coordinator.snapshot()
    assert snapshot["active_run_id"] == "run-1"
    assert snapshot["active_writer"]["owner_kind"] == (
        VISUAL_AUTHORITY_OWNER_CANONICAL_ACTIVE_RUN
    )


def test_a02_active_run_adapter_ignores_non_published_capture_events() -> None:
    coordinator = AuthoritativeVisualHandoffCoordinator()
    coordinator.handoff_to_active_run("run-1")

    ignored = coordinator.publish_active_run_capture_event(
        "run-1",
        {
            "ok": True,
            "event": "capture_idle",
            "reason": "no_new_frame",
        },
    )

    assert ignored.accepted is False
    assert ignored.reason == HANDOFF_CAPTURE_EVENT_IGNORED
    assert coordinator.snapshot()["retained_projection_count"] == 0


class _ResidentRuntime:
    def __init__(self) -> None:
        self.closed = False

    def scene_state_provider(self):
        return {"scene_state": _scene(7)}

    def close(self, _reason: str = "") -> None:
        self.closed = True

    def materialization_fact(self, **_kwargs):
        return {"capture_activity": {"active": True}}


def test_a02_resident_environment_projects_only_after_existing_observation() -> None:
    captured: list[tuple[dict, str]] = []
    runtime = _ResidentRuntime()
    context = ResidentEnvironmentContext(
        session_factory=lambda _path, _session_id: runtime,
        visual_projection_observer=lambda scene, session_id: captured.append(
            (dict(scene), str(session_id))
        ),
    )

    # Configure a real path identity without materializing any product capture.
    context._source_path = ROOT / "examples" / "minimal_demo.blueprint_v2.json"
    context._configured_mode = "ON_DEMAND"
    context._effective_mode = "ON_DEMAND"

    result = context.observe_once()

    assert result.ok is True
    assert len(captured) == 1
    assert captured[0][0]["frame_id"] == "7"
    assert captured[0][1] == result.observation_session_id
    assert runtime.closed is True


def test_a02_projection_observer_failure_does_not_turn_observation_into_failure() -> None:
    runtime = _ResidentRuntime()

    def broken_projection(_scene, _session_id):
        raise RuntimeError("projection consumer failed")

    context = ResidentEnvironmentContext(
        session_factory=lambda _path, _session_id: runtime,
        visual_projection_observer=broken_projection,
    )
    context._source_path = ROOT / "examples" / "minimal_demo.blueprint_v2.json"
    context._configured_mode = "ON_DEMAND"
    context._effective_mode = "ON_DEMAND"

    result = context.observe_once()

    assert result.ok is True
    assert result.scene_state["frame_id"] == "7"


def test_a02_runtime_service_bundle_exposes_capture_diagnostics_as_last_field() -> None:
    callback = lambda _event: True
    services = RuntimeServiceBundle(capture_diagnostics_observer=callback)

    assert services.capture_diagnostics_observer is callback
    fields = list(RuntimeServiceBundle.__dataclass_fields__)
    assert fields[-1] == "capture_diagnostics_observer"


def test_a02_application_service_accepts_product_owned_capture_observer_factory() -> None:
    coordinator = AuthoritativeVisualHandoffCoordinator()
    service = CanonicalApplicationRunService(
        capture_diagnostics_observer_factory=(
            coordinator.capture_diagnostics_observer_for_run
        )
    )

    factory = service._capture_diagnostics_observer_factory
    assert factory is not None
    coordinator.handoff_to_active_run("run-factory")
    observer = factory("run-factory")
    assert observer is not None
    assert observer(_capture_event(3)) is True
    latest = coordinator.snapshot()["latest_projection"]
    assert latest["frame"]["frame_id"] == "3"


def test_a02_runtime_product_passes_capture_observer_into_existing_perception_materializer() -> None:
    source = (
        ROOT / "automation_studio" / "blueprint_runtime_product.py"
    ).read_text(encoding="utf-8")

    assert (
        "capture_diagnostics_observer=services.capture_diagnostics_observer"
        in source
    )
    assert "materialize_read_only_perception_product(" in source


def test_a02_host_handoff_orders_capture_quiesce_before_run_writer_and_release_before_resume() -> None:
    source = (
        ROOT / "automation_studio" / "resident_application_host.py"
    ).read_text(encoding="utf-8")

    enter_start = source.index("def enter_active_task_observation_handoff(")
    enter_end = source.index("def exit_active_task_observation_handoff(", enter_start)
    enter_body = source[enter_start:enter_end]
    assert enter_body.index("self._environment_context.enter_active_task()") < (
        enter_body.index("handoff_to_active_run(")
    )

    exit_start = enter_end
    exit_end = source.index(
        "def authoritative_visual_projection_snapshot(",
        exit_start,
    )
    exit_body = source[exit_start:exit_end]
    assert exit_body.index("complete_active_run(") < (
        exit_body.index("self._environment_context.exit_active_task()")
    )


def test_a02_explicit_resident_invalidation_clears_old_projection_and_mints_new_epoch() -> None:
    coordinator = AuthoritativeVisualHandoffCoordinator()
    first = coordinator.publish_resident_scene_state(
        _scene(1),
        "resident-session-a",
    )
    assert first.accepted is True
    assert first.authority_epoch == 1
    assert coordinator.snapshot()["retained_projection_count"] == 1

    invalidated = coordinator.release_resident(
        reason="resident_observation_reconfigured"
    )
    assert invalidated["resident_writer_present"] is False
    assert invalidated["retained_projection_count"] == 0

    second = coordinator.publish_resident_scene_state(
        _scene(2, materialization_id="mat-resident-b"),
        "resident-session-b",
    )
    assert second.accepted is True
    assert second.authority_epoch == 2
    assert coordinator.snapshot()["latest_projection"]["frame"]["frame_id"] == "2"


def test_a02_host_invalidates_resident_projection_before_observation_or_target_reconfiguration() -> None:
    source = (
        ROOT / "automation_studio" / "resident_application_host.py"
    ).read_text(encoding="utf-8")

    configure_start = source.index("def configure_environment_observation(")
    configure_end = source.index("def observe_environment_once(", configure_start)
    configure_body = source[configure_start:configure_end]
    assert configure_body.index(
        "self._authoritative_visual_handoff.release_resident("
    ) < configure_body.index("self._environment_context.configure(")

    for method_name, next_method_name in (
        ("def bind_window_target_profile(", "def bind_window_target_window("),
        ("def bind_window_target_window(", "def bind_window_target_hwnd("),
        ("def bind_window_target_hwnd(", "def reresolve_window_target("),
        ("def reresolve_window_target(", "def unbind_window_target("),
        ("def unbind_window_target(", "def configure_environment_observation("),
    ):
        start = source.index(method_name)
        end = source.index(next_method_name, start)
        body = source[start:end]
        assert "self._authoritative_visual_handoff.release_resident(" in body
        assert body.index(
            "self._authoritative_visual_handoff.release_resident("
        ) < body.index(
            "self._environment_context.notify_window_target_binding_changed("
        )


def test_a02_modules_do_not_import_qt_live_capture_or_runner_implementation() -> None:
    handoff_path = (
        ROOT / "automation_studio" / "authoritative_visual_handoff.py"
    )
    tree = ast.parse(handoff_path.read_text(encoding="utf-8"))
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(str(node.module or ""))

    forbidden = (
        "PySide6",
        "automation_studio.live_capture_label_mode",
        "automation_studio.runtime_plan.runner",
        "automation_studio.capture_backend_product",
        "automation_studio.capture_backend_v2_runtime",
        "automation_studio.unified_perception",
    )
    assert not any(
        module.startswith(prefix)
        for module in imports
        for prefix in forbidden
    )
