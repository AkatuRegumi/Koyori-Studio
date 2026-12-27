from __future__ import annotations

import inspect

from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench


def test_l15_canvas_tools_fit_the_normal_left_pane_without_horizontal_clipping() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    assert 'authoring_row = QVBoxLayout()' in source
    assert 'QPushButton("制作数值条测量…"' in source
    assert 'QPushButton("制作图像模板…"' in source
    assert '"制作动态目标…"' in source
    assert '"误识别 → 加入困难样本…"' in source

    assert "Author Meter from Frozen Region" in source
    assert "Author Template from Frozen Region" in source
    assert "Author Dynamic Target from Frozen Detection" in source
    assert "Wrong Detection → Add Hard Sample" in source

    assert "left_tools_scroll.setHorizontalScrollBarPolicy(" in source
    assert "Qt.ScrollBarPolicy.ScrollBarAlwaysOff" in source


def test_l15_guided_measurement_opens_canvas_tools_surface_automatically() -> None:
    source = inspect.getsource(open_gameplay_trial_workbench)

    start = source.index("def _prepare_goal_measurement_from_guide")
    end = source.index("def _route_guided_next_action", start)
    helper = source[start:end]

    assert "left_tabs.setCurrentIndex(left_tools_tab_index)" in helper
    assert "INTERACTION_REGION" in helper
    assert "start_live_canvas(prime_once=True)" in helper
