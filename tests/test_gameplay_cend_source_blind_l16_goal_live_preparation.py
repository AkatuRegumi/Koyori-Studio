from __future__ import annotations

import inspect

from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench


def test_l16_explicit_resume_may_prime_one_existing_on_demand_observation_before_live_preview() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    start = source.index("def start_live_canvas(*, prime_once: bool = False)")
    freeze = source.index("def freeze_live_canvas", start)
    body = source[start:freeze]

    assert "live_client.start()" in body
    assert "if prime_once:" in body
    assert '_text(before.get("configured_mode")).upper() == "ON_DEMAND"' in body
    assert "controller.observe_once()" in body
    assert body.index("controller.observe_once()") < body.index(
        "preview_environment = _ensure_live_preview_cadence()"
    )
    assert "QTimer" not in body
    assert "second producer" in body


def test_l16_guided_measurement_recovers_live_but_empty_subscription_and_reports_stall() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    start = source.index("def _prepare_goal_measurement_from_guide")
    end = source.index("def _route_guided_next_action", start)
    helper = source[start:end]

    assert 'view_state == "LIVE" and live_frame_refs.get("latest") is None' in helper
    assert "stop_live_canvas()" in helper
    assert "start_live_canvas(prime_once=True)" in helper
    assert "QTimer.singleShot(" in helper
    assert "_guided_live_wait_diagnostic" in helper

    diagnostic_start = source.index("def _guided_live_wait_diagnostic")
    start_live = source.index("def start_live_canvas", diagnostic_start)
    diagnostic = source[diagnostic_start:start_live]
    assert "controller.environment_snapshot()" in diagnostic
    assert "controller.authoritative_visual_snapshot()" in diagnostic
    assert "controller.authoritative_visual_demand_snapshot()" in diagnostic
    assert "observation_thread_alive" in diagnostic
    assert "observation_count" in diagnostic
    assert "subscriber_count" in diagnostic
    assert "publish_count" in diagnostic
    assert "rejected_count" in diagnostic
    assert "active_run_writer_present" in diagnostic
    assert "last_error" in diagnostic
    assert "无需继续重复点击" in diagnostic


def test_l16_manual_resume_button_uses_prime_but_auto_show_does_not() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    assert "lambda: start_live_canvas(prime_once=True)" in source
    assert "QTimer.singleShot(0, start_live_canvas)" in source
