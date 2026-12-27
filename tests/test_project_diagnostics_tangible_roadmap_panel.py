from __future__ import annotations

import json
from pathlib import Path

from automation_studio.project_diagnostics_tangible_roadmap_panel import (
    PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT,
    PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_SCHEMA,
    build_project_diagnostics_tangible_roadmap_text,
    render_project_diagnostics_tangible_roadmap_panel,
    run_project_diagnostics_tangible_roadmap_panel,
    validate_project_diagnostics_tangible_roadmap_panel,
    write_project_diagnostics_tangible_roadmap_panel,
)


def _payload() -> dict:
    payload = run_project_diagnostics_tangible_roadmap_panel(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_project_diagnostics_tangible_roadmap_panel(payload)
    assert ok, errors
    return payload


def test_tangible_roadmap_panel_validates_renders_and_writes(tmp_path: Path) -> None:
    payload = _payload()
    assert payload["schema_version"] == PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_SCHEMA
    assert payload["contract"] == PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "project_diagnostics_tangible_roadmap_panel_verified"
    rendered = render_project_diagnostics_tangible_roadmap_panel(payload)
    assert "Project Diagnostics Tangible Roadmap" in rendered
    assert "Runner isolation" in rendered
    json_path, text_path = write_project_diagnostics_tangible_roadmap_panel(payload, tmp_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))["contract"] == PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT
    assert "Next tangible touchpoints" in text_path.read_text(encoding="utf-8")


def test_ui_route_status_text_is_operator_readable() -> None:
    text = build_project_diagnostics_tangible_roadmap_text("V4.36.111")
    assert "路线状态" in text
    assert "摸得着阶段" in text
    assert "Runner 隔离状态" in text
    assert "RuntimePlan: unchanged" in text
    assert "Real capture / real input: disabled" in text


def test_visible_touchpoint_summary_is_read_only_and_safe() -> None:
    payload = _payload()
    summary = payload["visible_touchpoint_summary"]
    assert summary["panel_declared"] is True
    assert summary["tab_label"] == "路线状态"
    assert summary["read_only_text_widget"] is True
    assert summary["touchpoints_safe_to_show"] == summary["touchpoints"]
    for key in (
        "file_read",
        "image_opened",
        "pixel_decoded",
        "query_service_enabled",
        "replay_enabled",
        "clipboard_written",
        "network_exported",
        "runner_hotpath_wired",
        "real_capture_performed",
        "real_input",
    ):
        assert summary[key] == 0


def test_runner_isolation_blocks_old_runner_shit_mountain_risk() -> None:
    payload = _payload()
    summary = payload["runner_isolation_summary"]
    assert summary["passed"] == summary["checks"]
    assert summary["legacy_runner_modified"] == 0
    assert summary["runtime_plan_changed"] == 0
    assert summary["runner_v2_changed"] == 0
    assert summary["detection_bus_changed"] == 0
    assert summary["scene_state_updated"] == 0
    assert summary["runner_hotpath_wired"] == 0
    assert summary["runtime_semantics_changed"] == 0


def test_blocked_attempts_stop_file_image_capture_input_and_hotpath() -> None:
    payload = _payload()
    summary = payload["blocked_attempt_summary"]
    assert summary["blocked"] == summary["attempts"]
    assert summary["fail_closed"] == summary["attempts"]
    assert summary["runner_hotpath_wired"] == 0
    assert summary["legacy_runner_modified"] == 0
    assert summary["file_read"] == 0
    assert summary["image_opened"] == 0
    assert summary["pixel_decoded"] == 0
    assert summary["real_capture_performed"] == 0
    assert summary["real_input"] == 0


def test_top_level_safety_flags_stay_false() -> None:
    payload = _payload()
    for key in (
        "legacy_runner_modified",
        "runtime_semantics_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
        "scene_state_updated",
        "file_read",
        "image_opened",
        "pixel_decoded",
        "replay_enabled",
        "native_capture_host_spawned",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
    ):
        assert payload[key] is False
