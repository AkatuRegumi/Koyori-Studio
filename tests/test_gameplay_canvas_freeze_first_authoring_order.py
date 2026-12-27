from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _source() -> str:
    return (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")


def test_freeze_first_tools_are_disarmed_while_live_and_rearmed_after_manual_freeze() -> None:
    source = _source()

    helper_start = source.index("def _manual_frozen_authoring_frame_ready")
    helper_end = source.index("def _refresh_canvas_authoring_controls", helper_start)
    helper = source[helper_start:helper_end]
    assert '"FROZEN"' in helper
    assert 'live_canvas_auto_frozen' in helper
    assert 'live_frame_refs.get("frozen") is not None' in helper

    tool_start = source.index("def set_canvas_tool()")
    tool_end = source.index("def clear_canvas_interaction()", tool_start)
    tool = source[tool_start:tool_end]
    assert "freeze_first_tool" in tool
    assert "INTERACTION_REGION" in tool
    assert "INTERACTION_ACCEPTED_DETECTION" in tool
    assert "not _manual_frozen_authoring_frame_ready()" in tool
    assert "live_canvas.set_interaction_mode(INTERACTION_NONE)" in tool
    assert "_canvas_authoring_block_reason()" in tool
    assert "先点击「冻结画面」，再框选区域或点选识别框" in source

    freeze_start = source.index("def freeze_live_canvas")
    freeze_end = source.index("def stop_live_canvas", freeze_start)
    freeze = source[freeze_start:freeze_end]
    assert 'state["live_canvas_view_state"] = "FROZEN"' in freeze
    assert "set_canvas_tool()" in freeze


def test_frozen_region_surfaces_actionable_next_step_instead_of_geometry_only_status() -> None:
    source = _source()
    start = source.index("def on_canvas_interaction")
    end = source.index("def _manual_frozen_frame_or_raise", start)
    section = source[start:end]

    assert "_manual_frozen_authoring_frame_ready()" in section
    assert "已框选" in section
    assert "可制作数值条" in section
    assert "当前选区仅供预览" in section


def test_resume_live_reapplies_freeze_first_tool_gate() -> None:
    source = _source()
    start = source.index("def start_live_canvas")
    end = source.index("def freeze_live_canvas", start)
    section = source[start:end]

    live_state = section.index('state["live_canvas_view_state"] = "LIVE"')
    reapply = section.index("set_canvas_tool()", live_state)
    assert live_state < reapply
