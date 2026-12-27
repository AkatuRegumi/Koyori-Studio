from __future__ import annotations

import inspect

from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench


def _source() -> str:
    return inspect.getsource(open_gameplay_trial_workbench)


def test_l17_resume_rearms_dead_low_frequency_worker_without_new_capture_loop() -> None:
    source = _source()
    start = source.index("def _ensure_live_preview_cadence")
    end = source.index("def _restore_live_preview_cadence_if_owned", start)
    helper = source[start:end]

    assert 'worker_alive = bool(snapshot.get("observation_thread_alive", False))' in helper
    assert 'configured == "LOW_FREQUENCY" and not worker_alive' in helper
    assert "needs_worker_rearm" in helper
    assert "controller.configure_observation(" in helper
    assert 'mode="LOW_FREQUENCY"' in helper
    assert "controller.observe_once()" not in helper


def test_l17_existing_product_refresh_surfaces_dead_worker_and_enables_explicit_resume() -> None:
    source = _source()
    start = source.index("def refresh_product_facts")
    end = source.index("def refresh_safe", start)
    helper = source[start:end]

    assert 'environment.get("observation_thread_alive", False)' in helper
    assert 'environment_mode == "LOW_FREQUENCY"' in helper
    assert 'live_view_state == "LIVE"' in helper
    assert 'state["live_canvas_producer_stalled"] = live_worker_stalled' in helper
    assert "live_start_button.setEnabled(True)" in helper
    assert "live_freeze_button.setEnabled(False)" in helper
    assert 'environment.get("last_error")' in helper
    assert "点击「恢复实时画面」重新连接" in helper


def test_l17_stalled_explanation_is_not_overwritten_by_ordinary_stale_overlay_status() -> None:
    source = _source()
    start = source.index("def poll_live_canvas")
    end = source.index("def _same_observation_source", start)
    helper = source[start:end]

    assert 'state.get("live_canvas_producer_stalled", False)' in helper
    assert "ordinary same-lineage STALE overlay" in helper


def test_l17_resume_path_disables_freeze_until_rearmed_worker_is_alive() -> None:
    source = _source()
    start = source.index("def start_live_canvas")
    end = source.index("def freeze_live_canvas", start)
    helper = source[start:end]

    assert 'state["live_canvas_producer_stalled"] = False' in helper
    assert "preview_worker_alive" in helper
    assert "producer_stalled" in helper
    assert "live_start_button.setEnabled(bool(producer_stalled))" in helper
    assert "live_freeze_button.setEnabled(bool(frame_ready and not producer_stalled))" in helper
    assert "controller.observe_once()" in helper  # bounded explicit human prime only
    assert "QTimer" not in helper
