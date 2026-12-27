from __future__ import annotations

import json
from pathlib import Path

from automation_studio.capture_profiler_c0_backend_foundation import (
    CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_CONTRACT,
    CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_SCHEMA,
    render_capture_profiler_c0_backend_foundation,
    run_capture_profiler_c0_backend_foundation,
    validate_capture_profiler_c0_backend_foundation,
    write_capture_profiler_c0_backend_foundation,
)


def _payload() -> dict:
    payload = run_capture_profiler_c0_backend_foundation(self_test=True, iterations=3, seed=20260616)
    ok, errors = validate_capture_profiler_c0_backend_foundation(payload)
    assert ok, errors
    return payload


def test_capture_profiler_c0_backend_foundation_validates_renders_and_writes(tmp_path: Path) -> None:
    payload = _payload()
    assert payload["schema_version"] == CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_SCHEMA
    assert payload["contract"] == CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_CONTRACT
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "capture_profiler_c0_backend_foundation_verified"
    rendered = render_capture_profiler_c0_backend_foundation(payload)
    assert "Capture Profiler C0 Backend Foundation" in rendered
    assert "Backend-first decision" in rendered
    json_path, text_path = write_capture_profiler_c0_backend_foundation(payload, tmp_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))["contract"] == CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_CONTRACT
    assert "UI deferred" in text_path.read_text(encoding="utf-8")


def test_capture_profiler_prerequisite_is_synthetic_only_and_stage_counts_are_present() -> None:
    payload = _payload()
    prereq = payload["prerequisite_capture_benchmark_profiler_summary"]
    assert prereq["ok"] is True
    assert prereq["synthetic_cases"] >= 2
    assert prereq["stage_names"] >= 14
    assert prereq["stage_counts_ok"] is True
    assert prereq["real_capture_allowed"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["real_input"] is False
    assert prereq["runtime_semantics_changed"] is False


def test_stage_requirements_are_backend_contract_not_ui_dependency() -> None:
    payload = _payload()
    summary = payload["stage_requirement_summary"]
    assert summary["stages"] == summary["required"]
    assert summary["stages"] >= 14
    assert summary["ui_dependency_allowed"] == 0
    assert summary["hotpath_candidates"] >= 10


def test_backend_candidates_disable_real_capture_until_explicit_gate() -> None:
    payload = _payload()
    summary = payload["backend_candidate_summary"]
    assert summary["candidates"] >= 8
    assert summary["self_test_enabled"] == 1
    assert summary["real_capture_enabled"] == 0
    assert summary["native_host_required_candidates"] >= 5
    assert summary["gpu_resource_required_candidates"] >= 5
    assert summary["obs_reference_only"] == 1


def test_runner_isolation_and_ui_deferred_are_preserved() -> None:
    payload = _payload()
    runner = payload["runner_isolation_summary"]
    assert runner["passed"] == runner["checks"]
    assert runner["legacy_runner_modified"] == 0
    assert runner["runtime_plan_changed"] == 0
    assert runner["runner_v2_changed"] == 0
    assert runner["detection_bus_changed"] == 0
    assert runner["scene_state_updated"] == 0
    assert runner["runner_hotpath_wired"] == 0
    assert runner["runtime_semantics_changed"] == 0
    ui = payload["ui_deferred_summary"]
    assert ui["declared"] == ui["rules"]
    assert ui["ui_integration_deferred"] == ui["rules"]
    assert ui["ui_panel_added"] == 0
    assert ui["qimage_created"] == 0
    assert ui["qpixmap_created"] == 0


def test_blocked_attempts_stop_real_capture_native_host_runner_and_input() -> None:
    payload = _payload()
    blocked = payload["blocked_attempt_summary"]
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    assert blocked["real_capture_performed"] == 0
    assert blocked["native_capture_host_spawned"] == 0
    assert blocked["ipc_channel_open"] == 0
    assert blocked["wgc_backend_enabled"] == 0
    assert blocked["dxgi_backend_enabled"] == 0
    assert blocked["gpu_resource_held"] == 0
    assert blocked["runner_hotpath_wired"] == 0
    assert blocked["detection_bus_changed"] == 0
    assert blocked["scene_state_updated"] == 0
    assert blocked["real_input"] == 0


def test_top_level_safety_flags_stay_false() -> None:
    payload = _payload()
    for key in (
        "ui_panel_added",
        "qimage_created",
        "qpixmap_created",
        "real_capture_performed",
        "real_input",
        "native_capture_host_spawned",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "shared_texture_claimed",
        "gpu_resource_held",
        "frame_payload_attached",
        "runner_hotpath_wired",
        "runtime_semantics_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "legacy_runner_modified",
        "detection_bus_changed",
        "scene_state_updated",
        "ready_for_live_dispatch",
    ):
        assert payload[key] is False
