from __future__ import annotations

import inspect

from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
from automation_studio.resident_environment_context import (
    MINIMUM_LOW_FREQUENCY_INTERVAL_MS,
)


def test_l13_gameplay_workbench_is_three_pane_and_center_canvas_is_zoomable() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    assert "QSplitter(Qt.Orientation.Horizontal" in source
    assert "workspace_splitter.addWidget(left_shell)" in source
    assert "workspace_splitter.addWidget(center_shell)" in source
    assert "workspace_splitter.addWidget(right_shell)" in source
    assert "workspace_splitter.setSizes([320, 980, 340])" in source

    assert 'left_tabs.addTab(guide_group, "向导")' in source
    assert 'right_tabs.addTab(outcome_group, "结果")' in source
    assert "center_shell_layout.addWidget(game_group, 1)" in source

    assert "QScrollArea(game_group)" in source
    assert 'canvas_zoom_mode": "FIT"' in source
    assert 'canvas_fit_button = QPushButton("自适应"' in source
    assert 'canvas_one_to_one_button = QPushButton("100%"' in source
    assert "adjust_canvas_zoom" in source
    assert "live_canvas.setFixedSize" in source


def test_l13_live_canvas_uses_existing_resident_low_frequency_producer_not_ui_observe_loop() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    helper_start = source.index("def _ensure_live_preview_cadence")
    start_live = source.index("def start_live_canvas", helper_start)
    helper = source[helper_start:start_live]

    assert "controller.environment_snapshot()" in helper
    assert "controller.authoritative_visual_demand_snapshot()" in helper
    assert 'mode="LOW_FREQUENCY"' in helper
    assert "low_frequency_interval_ms=desired_interval" in helper
    # Explicit human perception-pause state is a product authority boundary:
    # Live Preview may inspect it, but must never silently resume it.
    assert 'demand.get("perception_pause_active", False)' in helper
    assert "controller.authoritative_visual_perception_resume()" not in helper
    assert "controller.authoritative_visual_perception_pause()" not in helper
    assert "controller.observe_once()" not in helper
    assert "QTimer" not in helper
    assert MINIMUM_LOW_FREQUENCY_INTERVAL_MS == 250

    start_end = source.index("def freeze_live_canvas", start_live)
    start_source = source[start_live:start_end]
    assert start_source.index("live_client.start()") < start_source.index(
        "_ensure_live_preview_cadence()"
    )
    assert "live_timer.start()" in start_source and "poll_live_canvas()" in start_source
    poll_start = source.index("def poll_live_canvas()")
    poll_source = source[poll_start:source.index("def _same_observation_source", poll_start)]
    assert "live_client.poll_latest(window_target=target)" in poll_source
    assert "controller.observe" not in poll_source

    freeze_end = source.index("def stop_live_canvas", start_end)
    freeze_source = source[start_end:freeze_end]
    # Sealed A0.7: Freeze is presentation-only and must not mutate perception.
    assert "authoritative_visual_perception_pause" not in freeze_source
    assert "_restore_live_preview_cadence_if_owned()" not in freeze_source

    stop_start = freeze_end
    # Resume Live is intentionally the same start_live_canvas entrypoint; there
    # is no separate resume_live_canvas() function.  Bound the stop function by
    # the next nested function instead of inventing a nonexistent symbol.
    stop_end = source.index("def pause_resident_perception", stop_start)
    stop_source = source[stop_start:stop_end]
    assert "_restore_live_preview_cadence_if_owned()" in stop_source

    cleanup_start = source.index("def cleanup_live_canvas")
    cleanup_end = source.index("live_timer.timeout.connect", cleanup_start)
    cleanup_source = source[cleanup_start:cleanup_end]
    assert "_restore_live_preview_cadence_if_owned()" in cleanup_source
