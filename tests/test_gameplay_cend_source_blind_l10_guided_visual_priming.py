from __future__ import annotations

import inspect

from automation_studio import gameplay_trial_workbench as workbench


def test_l10_guided_goal_measurement_primes_current_authoritative_live_path() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)

    helper_start = source.index("def _prepare_goal_measurement_from_guide")
    route_start = source.index("def _route_guided_next_action", helper_start)
    helper = source[helper_start:route_start]

    assert "start_live_canvas(prime_once=True)" in helper
    assert "poll_live_canvas()" in helper
    # L16 restores one bounded human-triggered prime inside the existing
    # start-live entrypoint, then leases the same Resident LOW_FREQUENCY
    # producer. The guide helper itself still owns no observe/capture cadence.
    assert "controller.observe_once()" not in helper

    live_start = source.index("def start_live_canvas")
    live_freeze = source.index("def freeze_live_canvas", live_start)
    live_body = source[live_start:live_freeze]
    assert "if prime_once:" in live_body
    assert "controller.observe_once()" in live_body
    assert "preview_environment = _ensure_live_preview_cadence()" in live_body
    assert live_body.index("controller.observe_once()") < live_body.index(
        "preview_environment = _ensure_live_preview_cadence()"
    )
    assert "same Resident observation authority" in live_body
    assert "second producer" in live_body


def test_l10_guided_measurement_status_tells_human_when_authoritative_frame_is_ready() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)
    assert "画面已到，请点击「冻结画面」，框选区域后制作数值条测量。" in source
    assert "实时画面已连接，更新间隔" in source
    assert "收到新画面后，「冻结画面」才会可用" in source
    assert "live_freeze_button.setEnabled(bool(frame_ready))" in source
    assert 'canvas_meter_button = QPushButton("制作数值条测量…"' in source
