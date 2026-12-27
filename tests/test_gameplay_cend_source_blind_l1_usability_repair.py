from __future__ import annotations

from pathlib import Path

from automation_studio.gameplay_guided_progression import (
    ACTION_RETURN_PROJECT_GUIDE,
    build_gameplay_guided_progression,
)


ROOT = Path(__file__).resolve().parents[1]


def _source() -> str:
    return (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")


def test_l1_guide_polling_does_not_rewrite_unchanged_text_or_force_viewport_top() -> None:
    source = _source()
    helper = source.split(
        "def _set_plain_text_preserving_view(",
        1,
    )[1].split(
        "def _render_guided_progression()",
        1,
    )[0]

    assert "if widget.toPlainText() == rendered:" in helper
    assert "return" in helper
    assert "old_value = int(scrollbar.value())" in helper
    assert "old_maximum = int(scrollbar.maximum())" in helper
    assert "widget.setPlainText(rendered)" in helper
    assert "scrollbar.setValue(min(old_value, int(scrollbar.maximum())))" in helper
    assert "setTextCursor(" not in helper

    renderer = source.split(
        "def _render_guided_progression()",
        1,
    )[1].split(
        "def _refresh_guided_progression_sources()",
        1,
    )[0]
    assert '_set_plain_text_preserving_view(guide_stages, "\\n".join(rows))' in renderer
    assert "guide_stages.setPlainText" not in renderer


def test_l1_player1_controls_are_disabled_without_a_controllable_session() -> None:
    source = _source()

    initial = source.split(
        'pause_button = QPushButton("暂停", dialog)',
        1,
    )[1].split(
        "state: dict[str, Any] = {",
        1,
    )[0]
    assert "button.setEnabled(False)" in initial
    assert "当前没有可控制的实机试跑会话。" in initial

    projection = source.split(
        "def _refresh_session_control_states(",
        1,
    )[1].split(
        "def refresh_product_facts()",
        1,
    )[0]
    assert 'session_state in {"RUNNING", "PAUSED"}' in projection
    assert "pause_button.setEnabled(running)" in projection
    assert 'resume_button.setEnabled(paused and state["gameplay_view_mode"] == "LIVE"' in projection
    assert 'and state["project_execution_admitted"] and not state["execution_context_retired"]' in projection
    assert "takeover_button.setEnabled(active)" in projection
    assert "stop_button.setEnabled(active)" in projection
    assert "emergency_button.setEnabled(active)" in projection

    refresh = source.split(
        "def refresh_product_facts()",
        1,
    )[1].split(
        "def refresh_safe()",
        1,
    )[0]
    assert "_refresh_session_control_states(session_fact)" in refresh


def test_l1_control_race_without_session_is_non_modal_and_non_mutating() -> None:
    source = _source()
    command = source.split(
        "def command(label: str, method: Any) -> None:",
        1,
    )[1].split(
        "advanced_toggle.toggled.connect",
        1,
    )[0]

    assert "session_id = current_controllable_session_id()" in command
    assert 'if label == "Resume" and state["gameplay_view_mode"] != "LIVE":' in command
    assert "if not session_id:" in command
    assert "当前没有运行中的任务。" in command
    assert "outcome_summary_output.setPlainText(message)" in command

    before_remote_call = command.split(
        "result = method(session_id=session_id)",
        1,
    )[0]
    assert "fail(label, exc)" not in before_remote_call
    assert "method(session_id=" not in before_remote_call


def test_l1_blocked_gameplay_has_actionable_route_back_to_existing_project_guide() -> None:
    projection = build_gameplay_guided_progression(
        project_context={
            "observation_blueprint_configured": False,
            "observation_blueprint_status": "UNSET",
            "observation_blueprint_path": "",
            "window_target_configured": False,
            "window_target_status": "UNSET",
            "window_target_profile_id": "",
        },
        runtime_facts={},
        body_vocabulary={},
        installed_capabilities={},
        verified_skill_status={},
        selected_pp1={},
        goal_drafts=[],
        last_preflight={},
    )

    assert projection["stages"][0]["status"] == "BLOCKED"
    assert projection["next_action"]["action_id"] == ACTION_RETURN_PROJECT_GUIDE
    assert projection["next_action"]["enabled"] is True
    assert "主页的项目指南" in projection["next_action"]["summary"]

    source = _source()
    route = source.split(
        "def _return_to_project_guide() -> None:",
        1,
    )[1].split(
        "def _route_guided_next_action()",
        1,
    )[0]
    assert 'getattr(parent, "open_task_guide_dialog", None)' in route
    assert "dialog.close()" in route
    assert "QTimer.singleShot(0, callback)" in route

    router = source.split(
        "def _route_guided_next_action()",
        1,
    )[1].split(
        "def selected_capture_provider_id()",
        1,
    )[0]
    assert "ACTION_RETURN_PROJECT_GUIDE: _return_to_project_guide" in router
