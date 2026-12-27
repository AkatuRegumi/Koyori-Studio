from __future__ import annotations

import ast
import inspect
from pathlib import Path

from automation_studio.authoritative_visual_handoff import (
    AuthoritativeVisualHandoffCoordinator,
)
from automation_studio.authoritative_visual_overlays import (
    OVERLAY_CURRENT,
    OVERLAY_LINEAGE_MISMATCH,
    OVERLAY_STALE,
    authoritative_visual_overlay_authority_facts,
    project_scene_state_overlays,
)
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunService,
)
from automation_studio.resident_local_control import (
    CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)


ROOT = Path(__file__).resolve().parents[1]


def _manifest(
    frame_id: str = "10",
    *,
    source_generation: int = 3,
    window_generation: int = 5,
    materialization_id: str = "mat-a06",
) -> dict:
    return {
        "frame_id": str(frame_id),
        "captured_at_monotonic": 100.0,
        "backend_id": "wgc",
        "backend_generation": 2,
        "source_generation": source_generation,
        "device_generation": 4,
        "window_generation": window_generation,
        "materialization_id": materialization_id,
        "coordinate_space": "screen",
        "capture_region": [100, 200, 1280, 720],
        "content_size": [1280, 720],
        "pixel_format": "RGB",
        "payload_ref": "koyori-shm-v1://opaque",
        "payload_transport": "shared_memory_double_buffer_v0_1",
        "payload_byte_size": 1280 * 720 * 3,
    }


def _visual(
    frame_id: str = "10",
    *,
    source_generation: int = 3,
    window_generation: int = 5,
    materialization_id: str = "mat-a06",
) -> dict:
    return {
        "authority_epoch": 7,
        "publication_sequence": int(frame_id) + 100,
        "owner_kind": "resident_observation",
        "owner_id": "resident",
        "frame": _manifest(
            frame_id,
            source_generation=source_generation,
            window_generation=window_generation,
            materialization_id=materialization_id,
        ),
    }


def _accepted_record(
    *,
    frame_id: str = "10",
    status: str = "accepted",
    output_kind: str = "entity_position",
    coordinate_space: str = "screen",
    evidence_id: str = "ev-1",
    bbox: dict | None = None,
) -> dict:
    return {
        "evidence_id": evidence_id,
        "frame_id": str(frame_id),
        "observed_at_monotonic": 100.0,
        "expires_at_monotonic": 101.0,
        "class_name": "target",
        "semantic_role": "target",
        "entity_id": "training_target:instance_1",
        "output_kind": output_kind,
        "resolved_position": {"x": 580.0, "y": 470.0},
        "coordinate_space": coordinate_space,
        "source_event_ids": ["det-1"],
        "source_observer_ids": ["observer-yolo"],
        "source_types": ["yolo_detect"],
        "backend_id": "wgc",
        "backend_generation": 2,
        "device_generation": 4,
        "window_generation": 5,
        "confidence": 0.91,
        "status": status,
        "resolution_reason": "accepted_single_source",
        "source_generation": 3,
        "materialization_id": "mat-a06",
        "resolved_bbox": dict(
            bbox
            or {
                "x": 420.0,
                "y": 380.0,
                "width": 320.0,
                "height": 180.0,
            }
        ),
        "source_provenance": [
            {
                "observer_id": "observer-yolo",
                "observer_type": "yolo_detect",
                "class_label": "training_target",
                "model_resource_id": "model-yolo-a",
            }
        ],
    }


def _scene(
    frame_id: str = "10",
    *,
    records: list[dict] | None = None,
    source_generation: int = 3,
    window_generation: int = 5,
    materialization_id: str = "mat-a06",
    fresh: bool = True,
    expires_at_ms: int = 2000,
) -> dict:
    manifest = _manifest(
        frame_id,
        source_generation=source_generation,
        window_generation=window_generation,
        materialization_id=materialization_id,
    )
    return {
        "schema_version": "scene_state_v0_1",
        "frame_id": str(frame_id),
        "observed_at_ms": 1000,
        "expires_at_ms": int(expires_at_ms),
        "fresh": bool(fresh),
        "coordinate_space": "screen",
        "entities": [],
        "facts": {},
        "measurements": {},
        "perception": {
            "frame_manifest": manifest,
            "resolved_evidence": list(
                records if records is not None else [_accepted_record(frame_id=frame_id)]
            ),
            "raw_detection_events": [
                {
                    "event_id": "raw-must-not-be-overlay-authority",
                    "payload": {
                        "box": {
                            "x": 100,
                            "y": 200,
                            "width": 1000,
                            "height": 600,
                        }
                    },
                }
            ],
            "raw_detection_event_projection_authority": False,
            "scene_state_consumes_only_accepted_resolved_evidence": True,
        },
    }


def test_a06_overlay_contract_uses_accepted_resolved_evidence_only() -> None:
    facts = authoritative_visual_overlay_authority_facts()

    assert facts["accepted_resolved_evidence_only"] is True
    assert facts["raw_detection_event_projection_authority"] is False
    assert facts["exact_current_requires_frame_identity"] is True
    assert facts["stale_requires_same_geometry_lineage"] is True
    assert facts["authoring_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["scheduler_authority"] is False


def test_a06_exact_fresh_scene_projects_current_bbox_in_canonical_coordinate_space() -> None:
    result = project_scene_state_overlays(
        visual_projection=_visual("10"),
        scene_state=_scene("10"),
        now_ms=1500,
    )

    assert result.ok is True
    assert result.state == OVERLAY_CURRENT
    assert result.visual_frame_id == "10"
    assert result.scene_frame_id == "10"
    assert len(result.overlays) == 1

    overlay = result.overlays[0]
    # ResolvedEvidence bbox is already in declared screen coordinates. The
    # capture-region origin must NOT be added a second time.
    assert overlay.coordinate_rect == (420, 380, 320, 180)
    assert overlay.class_label == "training_target"
    assert overlay.confidence == 0.91
    assert overlay.model_resource_ids == ("model-yolo-a",)
    assert overlay.state == OVERLAY_CURRENT


def test_a06_raw_held_rejected_and_non_entity_evidence_never_become_overlays() -> None:
    records = [
        _accepted_record(status="held", evidence_id="held"),
        _accepted_record(status="rejected", evidence_id="rejected"),
        _accepted_record(
            status="accepted",
            output_kind="presence_flag",
            evidence_id="presence",
        ),
    ]
    result = project_scene_state_overlays(
        visual_projection=_visual("10"),
        scene_state=_scene("10", records=records),
        now_ms=1500,
    )

    assert result.ok is True
    assert result.state == OVERLAY_CURRENT
    assert result.overlays == ()


def test_a06_same_lineage_previous_scene_is_explicit_stale_not_current() -> None:
    result = project_scene_state_overlays(
        visual_projection=_visual("11"),
        scene_state=_scene(
            "10",
            records=[_accepted_record(frame_id="10")],
        ),
        now_ms=1500,
    )

    assert result.ok is True
    assert result.state == OVERLAY_STALE
    assert len(result.overlays) == 1
    assert result.overlays[0].state == OVERLAY_STALE


def test_a06_exact_frame_but_expired_scene_is_stale() -> None:
    result = project_scene_state_overlays(
        visual_projection=_visual("10"),
        scene_state=_scene("10", expires_at_ms=1200),
        now_ms=1500,
    )

    assert result.ok is True
    assert result.state == OVERLAY_STALE
    assert len(result.overlays) == 1
    assert result.overlays[0].state == OVERLAY_STALE


def test_a06_generation_or_materialization_mismatch_fails_closed_with_no_boxes() -> None:
    source_mismatch = project_scene_state_overlays(
        visual_projection=_visual("10", source_generation=4),
        scene_state=_scene("10", source_generation=3),
        now_ms=1500,
    )
    assert source_mismatch.ok is False
    assert source_mismatch.state == OVERLAY_LINEAGE_MISMATCH
    assert source_mismatch.overlays == ()

    materialization_mismatch = project_scene_state_overlays(
        visual_projection=_visual("10", materialization_id="mat-new"),
        scene_state=_scene("10", materialization_id="mat-old"),
        now_ms=1500,
    )
    assert materialization_mismatch.ok is False
    assert materialization_mismatch.overlays == ()


def test_a06_coordinator_tracks_resident_scene_and_clears_it_at_run_handoff() -> None:
    coordinator = AuthoritativeVisualHandoffCoordinator()
    try:
        published = coordinator.publish_resident_scene_state(
            _scene("10"),
            "resident-session-a",
        )
        assert published.accepted is True
        scene_snapshot = coordinator.latest_scene_state_snapshot()
        assert scene_snapshot["owner_kind"] == "resident_observation"
        assert scene_snapshot["scene_state"]["frame_id"] == "10"
        revision = scene_snapshot["revision"]

        coordinator.handoff_to_active_run("run-a")
        cleared = coordinator.latest_scene_state_snapshot()
        assert cleared["revision"] > revision
        assert cleared["scene_state"] == {}

        observer = coordinator.scene_state_projection_observer_for_run("run-a")
        assert observer(_scene("20")) is True
        run_scene = coordinator.latest_scene_state_snapshot()
        assert run_scene["owner_kind"] == "canonical_active_run"
        assert run_scene["owner_id"] == "run-a"
        assert run_scene["scene_state"]["frame_id"] == "20"

        coordinator.complete_active_run("run-a")
        assert coordinator.latest_scene_state_snapshot()["scene_state"] == {}
    finally:
        coordinator.close()


def test_a06_runtime_bundle_keeps_new_scene_callback_keyword_only_and_sealed_tail_order() -> None:
    fields = list(RuntimeServiceBundle.__dataclass_fields__)
    assert fields[-7:-1] == [
        "scene_state_projection_observer", "actuation_snapshot_observer", "capture_frame_data_plane_publisher",
        "yolo_executor", "yolo_backend_registry", "yolo_capture_provider",
    ]
    assert fields[-1] == "capture_diagnostics_observer"

    signature = inspect.signature(RuntimeServiceBundle)
    assert (
        signature.parameters["scene_state_projection_observer"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        signature.parameters["actuation_snapshot_observer"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        signature.parameters["capture_frame_data_plane_publisher"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )


def test_a06_canonical_application_accepts_run_scoped_scene_projection_factory() -> None:
    coordinator = AuthoritativeVisualHandoffCoordinator()
    service = CanonicalApplicationRunService(
        scene_state_projection_observer_factory=(
            coordinator.scene_state_projection_observer_for_run
        )
    )
    try:
        assert service._scene_state_projection_observer_factory is not None
        coordinator.handoff_to_active_run("run-factory")
        observer = service._scene_state_projection_observer_factory("run-factory")
        assert observer is not None
        assert observer(_scene("30")) is True
        assert (
            coordinator.latest_scene_state_snapshot()["scene_state"]["frame_id"]
            == "30"
        )
    finally:
        coordinator.close()


class _OverlayControlHost:
    def __init__(self) -> None:
        self.calls = 0

    def authoritative_visual_overlay_snapshot(self):
        self.calls += 1
        return {
            "scene_state_revision": 12,
            "overlay": {
                "state": "CURRENT",
                "overlay_count": 1,
                "overlays": [
                    {
                        "evidence_id": "ev",
                        "coordinate_rect": [1, 2, 3, 4],
                    }
                ],
            },
            "observation_requested": False,
        }


def test_a06_local_control_overlay_snapshot_is_read_only_and_does_not_observe(tmp_path) -> None:
    host = _OverlayControlHost()
    server = ResidentLocalControlServer(
        host,  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
    )

    result = server._dispatch(
        CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT,
        {},
    )

    assert host.calls == 1
    assert result["scene_state_revision"] == 12
    assert result["observation_requested"] is False
    assert (
        CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT
        in RESIDENT_LOCAL_CONTROL_OPERATIONS
    )
    assert (
        CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT
        in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    )


def _find_function(tree: ast.AST, name: str) -> ast.FunctionDef:
    matches = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    assert len(matches) == 1, f"expected one function named {name}, got {len(matches)}"
    return matches[0]


def _call_names(node: ast.AST) -> list[str]:
    names: list[str] = []
    for item in ast.walk(node):
        if not isinstance(item, ast.Call):
            continue
        if isinstance(item.func, ast.Name):
            names.append(item.func.id)
        elif isinstance(item.func, ast.Attribute):
            names.append(item.func.attr)
    return names


def test_a06_workbench_timer_polls_overlay_metadata_without_driving_observation() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    poll = _find_function(tree, "poll_live_canvas")
    calls = _call_names(poll)

    assert "poll_latest" in calls
    assert "authoritative_visual_overlay_snapshot" in calls
    assert "set_scene_overlay_snapshot" in calls
    assert "observe_once" not in calls
    assert "observe_once_with_visual" not in calls
    assert "configure_observation" not in calls
    assert "capture_frame" not in calls


def test_a06_qt_canvas_renders_current_and_stale_metadata_without_product_authority() -> None:
    source_path = (
        ROOT / "automation_studio" / "ui_qt" / "authoritative_live_canvas.py"
    )
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert "set_scene_overlay_snapshot" in source
    assert "coordinate_rect_to_viewport" in source
    assert '"STALE"' in source
    assert "drawRect" in source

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
        "automation_studio.blueprint_author",
    )
    assert not any(
        module.startswith(prefix)
        for module in imported_modules
        for prefix in forbidden
    )

    dispatch_calls = [
        name
        for name in _call_names(tree)
        if "dispatch" in name.lower()
    ]
    assert not dispatch_calls


def test_a06_product_chain_threads_scene_callback_through_existing_perception_materializer() -> None:
    runtime_source = (
        ROOT / "automation_studio" / "blueprint_runtime_product.py"
    ).read_text(encoding="utf-8")
    read_only_source = (
        ROOT / "automation_studio" / "read_only_perception_product.py"
    ).read_text(encoding="utf-8")
    capture_source = (
        ROOT / "automation_studio" / "capture_backend_product.py"
    ).read_text(encoding="utf-8")
    perception_source = (
        ROOT / "automation_studio" / "unified_perception.py"
    ).read_text(encoding="utf-8")

    runtime_tree = ast.parse(runtime_source)
    calls = [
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
    assert calls
    assert any(
        keyword.arg == "scene_state_projection_observer"
        and isinstance(keyword.value, ast.Attribute)
        and keyword.value.attr == "scene_state_projection_observer"
        and isinstance(keyword.value.value, ast.Name)
        and keyword.value.value.id == "services"
        for call in calls
        for keyword in call.keywords
    )

    def _has_forwarded_keyword(source: str, call_name: str) -> bool:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                actual_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                actual_name = node.func.attr
            else:
                actual_name = ""
            if actual_name != call_name:
                continue
            for keyword in node.keywords:
                if (
                    keyword.arg == "scene_state_projection_observer"
                    and isinstance(keyword.value, ast.Name)
                    and keyword.value.id == "scene_state_projection_observer"
                ):
                    return True
        return False

    assert _has_forwarded_keyword(
        read_only_source,
        "materialize_capture_backend_product",
    )
    assert _has_forwarded_keyword(
        capture_source,
        "UnifiedPerceptionSceneSource",
    )
    assert "self.scene_state_projection_observer" in perception_source
    assert "self.last_scene_state = scene_state" in perception_source
