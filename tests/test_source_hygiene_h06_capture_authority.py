from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from automation_studio.gameplay_trial_workbench import (
    GAMEPLAY_AUTHORITATIVE_VISUAL_SUBSCRIPTION_CONTRACT,
    project_rg1_live_evidence,
)


ROOT = Path(__file__).resolve().parents[1]


def _authoritative_observation_evidence(
    *,
    observation_session_id: str = "resident-session-1",
    detached_session_id: str = "resident-session-1",
    artifact_session_id: str = "resident-session-1",
    frame_id: str = "frame-42",
) -> dict[str, Any]:
    manifest = {
        "frame_id": frame_id,
        "backend_id": "wgc_window",
        "backend_generation": 3,
        "source_generation": 5,
        "device_generation": 2,
        "window_generation": 9,
        "materialization_id": "resident-observation:session-1",
        "coordinate_space": "window_client",
        "capture_region": [0, 0, 1280, 720],
        "content_size": [1280, 720],
        "pixel_format": "RGB",
        "byte_size": 1280 * 720 * 3,
        "frame_age_ms": 4.0,
    }
    scene_manifest = {
        key: value
        for key, value in manifest.items()
        if key
        in {
            "frame_id",
            "backend_generation",
            "source_generation",
            "device_generation",
            "window_generation",
            "materialization_id",
            "coordinate_space",
        }
    }
    source = {
        "ok": True,
        "reason": "VISUAL_FRAME_OK",
        "observation_session_id": detached_session_id,
        "frame_manifest": dict(manifest),
        "payload_byte_size": 1280 * 720 * 3,
        "payload_exposed_in_mapping": False,
        "second_capture_producer": False,
        "framelease_escaped": False,
        "direct_input_authority": False,
        "runner_authority": False,
    }
    artifact = {
        "artifact_id": "resident.visual.h06",
        "path": "C:/temp/resident.visual.h06.png",
        "mime_type": "image/png",
        "width": 1280,
        "height": 720,
        "byte_size": 123456,
        "sha256": "a" * 64,
        "created_at_ms": 1000,
        "expires_at_ms": 121000,
        "source_observation_session_id": artifact_session_id,
        "source_frame_manifest": dict(manifest),
        "role": "desktop_full",
        "ephemeral": True,
        "durable_memory": False,
        "raw_pixel_payload_in_control_response": False,
        "framelease_persisted": False,
        "live_capture_state_persisted": False,
        "second_capture_producer": False,
        "model_invoked": False,
        "execution_authority": False,
        "input_authority": False,
        "shell_authority": False,
    }
    observation = {
        "ok": True,
        "reason": "OBSERVATION_FRESH_CYCLE_OK",
        "observation_session_id": observation_session_id,
        "scene_state": {
            "frame_id": frame_id,
            "fresh": True,
            "observed_at_ms": 900,
            "expires_at_ms": 5900,
            "perception": {"frame_manifest": scene_manifest},
        },
        "session_summary": {
            "capture_activity": {
                "schema": "capture_activity_profile_v0_1",
                "profile": "OTHER",
                "provider_id": "wgc_window",
                "source_kind": "window_client",
                "coordinate_space": "window_client",
                "capture_source_id": "capture.gameplay",
                "transport_id": "transport.gameplay",
                "runtime_materialized": True,
                "read_only": True,
                "provider_selection_authority": False,
                "capture_authority": False,
                "runner_authority": False,
                "input_authority": False,
            },
            "fresh_cycle_requested": True,
            "paired_detached_visual_requested": True,
            "second_capture_producer": False,
        },
    }
    nested_visual = {
        "ok": True,
        "reason": "VISUAL_CONTEXT_OK",
        "source": source,
        "artifact": dict(artifact),
        "artifacts": [dict(artifact)],
        "single_detached_source_frame": True,
        "second_capture_producer": False,
        "framelease_escaped": False,
        "raw_pixel_payload_in_control_response": False,
        "model_invoked": False,
        "execution_authority": False,
    }
    return {
        "ok": True,
        "reason": "OBSERVATION_VISUAL_EVIDENCE_READY",
        "observation_evidence": True,
        "observation": observation,
        "scene_state": deepcopy(observation["scene_state"]),
        "visual": nested_visual,
        "artifact": artifact,
        "artifacts": [dict(artifact)],
        "single_detached_source_frame": True,
        "second_capture_producer": False,
        "framelease_escaped": False,
        "raw_pixel_payload_in_control_response": False,
        "execution_authority": False,
        "input_authority": False,
    }


def test_h06_gameplay_visual_projection_proves_one_resident_session_and_frame() -> None:
    payload = _authoritative_observation_evidence()
    evidence = project_rg1_live_evidence(visual=payload)

    assert evidence["ok"] is True
    assert (
        evidence["visual_subscription_contract"]
        == GAMEPLAY_AUTHORITATIVE_VISUAL_SUBSCRIPTION_CONTRACT
    )
    assert evidence["authoritative_visual_subscription_required"] is True
    assert evidence["authoritative_visual_subscription_proven"] is True
    assert evidence["scene_visual_frame_identity_match"] is True
    assert evidence["overlay_admitted"] is True
    accounting = evidence["producer_accounting"]
    assert accounting["session_identity_count"] == 1
    assert accounting["same_observation_session"] is True
    assert accounting["single_detached_source_frame"] is True
    assert accounting["frame_id"] == "frame-42"
    assert accounting["materialization_id"] == "resident-observation:session-1"
    assert accounting["capture_activity"]["provider_id"] == "wgc_window"
    assert evidence["second_capture_producer"] is False
    assert evidence["capture_authority"] is False


def test_h06_gameplay_visual_projection_fails_closed_on_session_identity_split() -> None:
    payload = _authoritative_observation_evidence(
        artifact_session_id="different-session"
    )
    evidence = project_rg1_live_evidence(visual=payload)

    assert evidence["authoritative_visual_subscription_required"] is True
    assert evidence["authoritative_visual_subscription_proven"] is False
    assert evidence["ok"] is False
    assert evidence["reason"] == "GAMEPLAY_AUTHORITATIVE_VISUAL_ACCOUNTING_UNPROVEN"
    assert evidence["producer_accounting"]["same_observation_session"] is False
    assert evidence["producer_accounting"]["session_identity_count"] == 2
    assert evidence["overlay_admitted"] is False


def test_h06_gameplay_visual_projection_requires_real_capture_activity_accounting() -> None:
    payload = _authoritative_observation_evidence()
    payload["observation"]["session_summary"]["capture_activity"] = {}
    evidence = project_rg1_live_evidence(visual=payload)

    assert evidence["authoritative_visual_subscription_required"] is True
    assert evidence["authoritative_visual_subscription_proven"] is False
    assert evidence["ok"] is False
    assert evidence["reason"] == "GAMEPLAY_AUTHORITATIVE_VISUAL_ACCOUNTING_UNPROVEN"


def test_h06_gameplay_surface_uses_resident_pair_and_never_constructs_capture_producer() -> None:
    gameplay = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    start = gameplay.index("    def refresh_live_evidence() -> None:")
    end = gameplay.index("    def configure_observation() -> None:", start)
    refresh = gameplay[start:end]

    assert "controller.observe_once_with_visual()" in refresh
    assert "controller.visual_current(" not in refresh
    assert "controller.environment_snapshot()" in refresh  # read-only projection; not a capture producer
    assert "CaptureService(" not in gameplay
    assert "LiveCaptureLabelSession(" not in gameplay
    assert "mss" not in gameplay.lower()
    assert "windows_capture" not in gameplay.lower()


def test_h06_training_capture_and_studio_manual_preview_remain_explicit_independent_uses() -> None:
    training_ui = (
        ROOT / "automation_studio" / "ui_qt" / "live_capture_label_mode.py"
    ).read_text(encoding="utf-8")
    studio_capture = (
        ROOT / "automation_studio" / "ui_qt" / "capture_service.py"
    ).read_text(encoding="utf-8")

    assert "LiveCaptureLabelSession(" in training_ui
    assert "self.live.capture_once()" in training_ui
    assert "实时采集标注工作台" in training_ui
    assert "class CaptureService:" in studio_capture
    assert "preview/debug helper" in studio_capture
    assert "manual screenshot" in studio_capture


def test_h06_paired_resident_observation_exports_actual_capture_activity_fact() -> None:
    source = (
        ROOT / "automation_studio" / "resident_environment_context.py"
    ).read_text(encoding="utf-8")
    start = source.index("def observe_fresh_with_detached_visual_frame(")
    end = source.index("    def enter_active_task(", start)
    block = source[start:end]

    assert "self._runtime_capture_activity(" in block
    assert '"capture_activity": capture_activity' in block
    assert '"paired_detached_visual_requested": True' in block
    assert '"second_capture_producer": False' in block
