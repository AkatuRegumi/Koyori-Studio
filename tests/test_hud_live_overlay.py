from __future__ import annotations

import json
import os
from pathlib import Path
import time

import pytest

from automation_studio.hud_live_activity import (
    HUD_ACTIVITY_FILENAME,
    HUD_ACTIVITY_PATH_ENV,
    HUD_LIVE_ACTIVITY_SCHEMA,
    clean_blueprint_title,
    format_key_label,
    is_hud_live_activity_active,
    read_hud_live_activity,
    record_hud_input_action,
    record_hud_recognition_hit,
    record_hud_run_state,
    reset_hud_live_activity_cache,
)
from automation_studio.resident_hud_presenter import offline_hud_view, present_resident_state
from automation_studio.resident_state_projection import STATE_IDLE, STATE_OBSERVING, STATE_RUNNING, project_resident_state
from automation_studio.resident_status_hud import (
    HUD_STATUS_FILENAME,
    _create_screen_overlay,
    apply_capture_exclusion,
    build_screen_coordinate_maps,
    physical_to_logical_point,
    physical_to_logical_rect,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.recognition_flight_recorder import RecognitionFlightRecorder


@pytest.fixture(autouse=True)
def _clean_hud_cache(monkeypatch, tmp_path):
    reset_hud_live_activity_cache()
    monkeypatch.delenv(HUD_ACTIVITY_PATH_ENV, raising=False)
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "state"))
    yield
    reset_hud_live_activity_cache()


def test_inactive_hud_short_circuits_with_zero_disk_writes(tmp_path) -> None:
    state_dir = tmp_path / "state"
    assert is_hud_live_activity_active(state_dir) is False
    record_hud_run_state(run_id="r1", project_name="DNF", active=True, real_input=True, force=True)
    record_hud_input_action(action="mouse_click", ok=True, screen_x=100, screen_y=200)
    record_hud_recognition_hit(node_id="watch_retry", label="再次挑战", score=0.92, screen_box=(10, 20, 80, 30))
    assert not (state_dir / HUD_ACTIVITY_FILENAME).exists()


def test_active_hud_records_bounded_actions_markers_and_deduplicates_matches(tmp_path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / HUD_STATUS_FILENAME).write_text(
        json.dumps({"process_state": "RUNNING"}), encoding="utf-8"
    )
    assert is_hud_live_activity_active(state_dir) is True

    record_hud_run_state(
        run_id="run_live_1",
        source_blueprint_path="C:/demo/dnf_abyss.blueprint_v2.json",
        active=True,
        real_input=True,
        task_progress={"current_node": "sub_a/retry_press_num1", "current_round": 3, "target_rounds": 10, "elapsed_ms": 65_000},
        force=True,
    )
    record_hud_recognition_hit(node_id="watch_retry", label="再次挑战", score=0.92, screen_box=(500, 300, 120, 44))
    # Immediate duplicate within 350ms should be ignored
    record_hud_recognition_hit(node_id="watch_retry", label="再次挑战", score=0.91, screen_box=(500, 300, 120, 44))
    record_hud_input_action(action="key_press", ok=True, key="1", hold_ms=40)
    record_hud_input_action(action="hotkey", ok=True, keys=("w", "shift"), hold_ms=500)
    record_hud_input_action(action="mouse_click", ok=True, screen_x=738, screen_y=696, target_label="确认购买")
    record_hud_input_action(action="mouse_drag", ok=True, screen_x=100, screen_y=120, end_x=300, end_y=340)

    data = read_hud_live_activity(state_dir)
    assert data["schema"] == HUD_LIVE_ACTIVITY_SCHEMA
    assert data["run"]["title"] == "dnf_abyss"
    assert data["run"]["current_node"] == "retry_press_num1"
    assert data["run"]["current_round"] == 3
    assert data["run"]["target_rounds"] == 10
    assert len(data["recent"]) == 5  # duplicate match suppressed
    assert data["recent"][0]["kind"] == "match"
    assert "再次挑战" in data["recent"][0]["label"]
    assert data["recent"][1]["label"] == "按键 [1]"
    assert data["recent"][2]["label"] == "组合 [W + Shift] 500ms"
    assert "确认购买" in data["recent"][3]["label"]
    assert data["recent"][4]["kind"] == "drag"
    assert [m["kind"] for m in data["markers"]] == ["box", "key", "key", "click", "drag"]


def test_presenter_is_concise_and_promotes_direct_studio_runs(tmp_path) -> None:
    now = int(time.time() * 1000)
    obs_host = {
        "host_id": "h1", "host_epoch": "e1", "process_id": 100, "state": "IDLE",
        "accepting_submissions": True, "active_run_id": "", "run_thread_alive": False, "last_error": "",
        "canonical_safety": {"state": "SAFE", "quarantined": False, "reason": ""},
        "resident_observation": {
            "configured_mode": "LOW_FREQUENCY", "effective_mode": "LOW_FREQUENCY",
            "observation_thread_alive": True, "observation_count": 277, "observation_generation": 277,
            "source_blueprint_path": "C:/koyori_resident_virtual_desktop_context.blueprint_v2.json",
            "direct_input_enabled": False,
        },
    }
    inbox = {"history_count": 0, "processing_request": False}
    projection = project_resident_state(host_health=obs_host, inbox_health=inbox, now_ms=now).to_dict()

    # Pure observing: clean Chinese headline without developer jargon
    view_obs = present_resident_state(projection, now_ms=now)
    assert view_obs.state == STATE_OBSERVING
    assert view_obs.headline == "留意桌面中（只看不动）"
    assert "LOW_FREQUENCY" not in view_obs.headline
    assert "blueprint_v2" not in view_obs.headline
    assert view_obs.recent_actions == ()

    # Direct Studio/MCP run active while Resident is only observing -> HUD promotes to RUNNING
    live_activity = {
        "schema": HUD_LIVE_ACTIVITY_SCHEMA,
        "updated_at_ms": now,
        "run": {
            "run_id": "run_studio_1",
            "title": "DNF 深渊总控",
            "active": True,
            "state": "running",
            "dry_run": False,
            "real_input": True,
            "current_node": "merch_click_buy",
            "current_round": 4,
            "target_rounds": 20,
            "elapsed_ms": 125_000,
        },
        "recent": [
            {"seq": 1, "ts_ms": now - 500, "kind": "match", "label": "识别「小鸟票」 0.87", "detail": "", "ok": True},
            {"seq": 2, "ts_ms": now - 100, "kind": "click", "label": "点击 (283, 693)", "detail": "", "ok": True},
        ],
        "markers": [
            {"seq": 2, "ts_ms": now - 100, "ttl_ms": 800, "kind": "click", "label": "点击", "x": 283, "y": 693, "ok": True},
        ],
    }
    view_run = present_resident_state(projection, live_activity=live_activity, now_ms=now)
    assert view_run.state == STATE_RUNNING
    assert view_run.headline == "DNF 深渊总控"
    assert view_run.mode_badge == "实操"
    assert "4/20轮" in view_run.progress_badge
    assert len(view_run.recent_actions) == 2
    assert view_run.recent_actions[0]["label"] == "点击 (283, 693)"  # newest first
    assert len(view_run.markers) == 1

    # Even if Resident is offline, an active direct run is still displayed clearly
    view_offline_active = offline_hud_view("offline", live_activity=live_activity, now_ms=now)
    assert view_offline_active.state == STATE_RUNNING
    assert view_offline_active.headline == "DNF 深渊总控"
    assert view_offline_active.recent_actions[0]["label"] == "点击 (283, 693)"


def test_mixed_dpi_and_negative_secondary_monitor_projection() -> None:
    # Primary monitor: 2560x1440 at 125% (logical 2048x1152 at 0,0)
    # Left secondary monitor: 1920x1080 at 100% at physical (-1920, 0)
    qt_screens = [
        (0.0, 0.0, 2048.0, 1152.0, 1.25),
        (-1920.0, 0.0, 1920.0, 1080.0, 1.0),
    ]
    win32_monitors = [
        (0, 0, 2560, 1440, True),
        (-1920, 0, 1920, 1080, False),
    ]
    maps = build_screen_coordinate_maps(qt_screens, win32_monitors)
    assert physical_to_logical_point(1250, 625, maps) == pytest.approx((1000.0, 500.0))
    assert physical_to_logical_point(-960, 540, maps) == pytest.approx((-960.0, 540.0))
    rx, ry, rw, rh = physical_to_logical_rect(125, 250, 250, 125, maps)
    assert (rx, ry, rw, rh) == pytest.approx((100.0, 200.0, 200.0, 100.0))


def test_recognition_flight_recorder_emits_screen_box_when_hud_active(tmp_path, monkeypatch) -> None:
    activity_path = tmp_path / "live.json"
    monkeypatch.setenv(HUD_ACTIVITY_PATH_ENV, str(activity_path))

    recorder = RecognitionFlightRecorder()
    frame = FrameSnapshot(
        width=1600, height=900, coordinate_space="window_client",
        metadata={"client_rect": {"left": 500, "top": 100, "right": 2100, "bottom": 1000}},
    )
    recorder.record(
        "merch_wait_ticket",
        "wait_template_match",
        step_index=5,
        recognition={
            "matched": True, "score": 0.91, "threshold": 0.85,
            "coordinate_space": "window_client",
            "label": "小鸟票",
            "box": {"x": 200, "y": 300, "width": 44, "height": 42},
        },
        frame=frame,
    )
    data = read_hud_live_activity()
    assert len(data["markers"]) == 1
    m = data["markers"][0]
    assert m["kind"] == "box"
    assert (m["x"], m["y"], m["width"], m["height"]) == (700, 400, 44, 42)
    assert "小鸟票" in m["label"]


def test_screen_overlay_fails_closed_when_capture_exclusion_denied(monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("automation_studio.resident_status_hud.apply_capture_exclusion", lambda _hwnd: False)
    overlay = _create_screen_overlay(app)
    try:
        assert overlay.activate_capture_shield() is False
        assert overlay.overlay_enabled is False
        assert not overlay.isVisible()
        overlay.ingest_markers([{"seq": 1, "ts_ms": int(time.time() * 1000), "ttl_ms": 800, "kind": "click", "x": 100, "y": 100}])
        assert not overlay.isVisible()
    finally:
        overlay.close()


def test_screen_overlay_renders_all_marker_kinds_offscreen() -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    overlay = _create_screen_overlay(app)
    try:
        assert overlay.activate_capture_shield() is True
        overlay.set_keycap_anchor(40.0, 90.0)
        now = int(time.time() * 1000)
        overlay.ingest_markers(
            [
                {"seq": 1, "ts_ms": now, "ttl_ms": 800, "kind": "click", "label": "点击", "x": 120, "y": 150, "ok": True},
                {"seq": 2, "ts_ms": now, "ttl_ms": 800, "kind": "double_click", "label": "双击", "x": 220, "y": 180, "ok": True},
                {"seq": 3, "ts_ms": now, "ttl_ms": 900, "kind": "drag", "x": 100, "y": 100, "x2": 300, "y2": 220, "ok": True},
                {"seq": 4, "ts_ms": now, "ttl_ms": 900, "kind": "box", "label": "再次挑战 0.92", "x": 400, "y": 200, "width": 90, "height": 40, "ok": True},
                {"seq": 5, "ts_ms": now, "ttl_ms": 950, "kind": "key", "label": "W + Shift", "ok": True},
            ],
            now_ms=now,
        )
        assert overlay.isVisible()
        overlay.repaint()
    finally:
        overlay.set_user_enabled(False)
        overlay.close()


def test_helpers_format_labels_cleanly() -> None:
    assert clean_blueprint_title("", "C:/demo/weiyang_enter.blueprint_v2.json") == "weiyang_enter"
    assert format_key_label("escape") == "Esc"
    assert format_key_label("f12") == "F12"
    assert format_key_label("left") == "←"
    assert apply_capture_exclusion(0) is True  # offscreen test env
