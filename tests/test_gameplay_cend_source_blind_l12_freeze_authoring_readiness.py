from __future__ import annotations

import inspect

from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench


def test_l12_freeze_waits_for_authoring_capable_authoritative_frame() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    start = source.index("def start_live_canvas")
    freeze = source.index("def freeze_live_canvas", start)
    start_source = source[start:freeze]
    assert "live_freeze_button.setEnabled(False)" in start_source
    assert 'live_frame_refs.get("latest") is not None' in start_source
    assert 'getattr(live_frame_refs.get("latest"), "buffer", None) is not None' in start_source
    assert "live_freeze_button.setEnabled(bool(frame_ready and not producer_stalled))" in start_source

    poll = source.index("def poll_live_canvas()")
    poll_source = source[poll:start]
    assert 'live_frame_refs["latest"] = frame' in poll_source
    assert "live_freeze_button.setEnabled(True)" in poll_source

    stop = source.index("def stop_live_canvas", freeze)
    freeze_source = source[freeze:stop]
    assert 'if live_frame_refs.get("latest") is None:' in freeze_source
    assert "poll_live_canvas()" in freeze_source
    assert "candidate is None" in freeze_source
    assert 'state["live_canvas_view_state"] = "LIVE"' in freeze_source
    assert "尚未收到可用于标定的新画面" in freeze_source


def test_l12_guided_measurement_recovers_from_stale_frozen_view_and_explains_dead_candidate() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    prepare = source.index("def _prepare_goal_measurement_from_guide()")
    route = source.index("def _route_guided_next_action()", prepare)
    prepare_source = source[prepare:route]
    assert 'view_state = _text(state.get("live_canvas_view_state"))' in prepare_source
    assert 'view_state == "LIVE" and live_frame_refs.get("latest") is None' in prepare_source
    assert 'elif view_state != "LIVE":' in prepare_source
    assert "start_live_canvas(prime_once=True)" in prepare_source
    assert "frame_ready =" in prepare_source
    assert "收到新画面后，「冻结画面」才会可用" in prepare_source

    reason = source.index("def _canvas_authoring_block_reason()")
    refresh = source.index("def _refresh_canvas_authoring_controls()", reason)
    assert "缺少可用的冻结帧" in source[reason:refresh]
    assert "窗口隐藏时自动冻结的画面仅供查看" in source[reason:refresh]
    assert "已手动冻结。请框选区域" in source[refresh:source.index("def fail(", refresh)]
