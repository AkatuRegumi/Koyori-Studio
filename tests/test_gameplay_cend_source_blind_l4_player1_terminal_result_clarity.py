from __future__ import annotations

from automation_studio.gameplay_trial_workbench import (
    project_player1_terminal_human_summary,
)


def test_terminal_failed_session_is_human_readable_and_not_confused_with_episode_success() -> None:
    text = project_player1_terminal_human_summary(
        {
            "session": {
                "session_id": "session.failed",
                "state": "FAILED",
                "reason": "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED",
                "terminal": True,
            },
            "last_episode": {
                "outcome_class": "success",
                "outcome_reason": "canonical_action_succeeded",
                "canonical_lifecycle_state": "SUCCEEDED",
            },
        }
    )

    assert "Player-1 会话已结束：FAILED" in text
    assert "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED" in text
    assert "最近 episode 结果：success" in text
    assert "最近 canonical run：SUCCEEDED" in text
    assert "不等于整个 Player-1 会话成功" in text


def test_nonterminal_session_does_not_replace_normal_result_surface() -> None:
    assert (
        project_player1_terminal_human_summary(
            {
                "session": {
                    "session_id": "session.running",
                    "state": "RUNNING",
                    "terminal": False,
                }
            }
        )
        == ""
    )


def test_terminal_success_summary_includes_conclusion_and_postcondition_values() -> None:
    text = project_player1_terminal_human_summary(
        {
            "session": {
                "session_id": "session.success",
                "state": "COMPLETED",
                "reason": "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS",
                "terminal": True,
                "last_postcondition_verification": {
                    "observed": True,
                    "reason": "SCENE_POSTCONDITION_OBSERVED",
                    "scene_path": "measurements.target_meter_empty_coverage.value",
                    "operator": "delta_gt",
                    "before_actual": 0.0492,
                    "after_actual": 0.1933,
                    "transition_delta": 0.1441,
                },
            },
            "last_episode": {
                "outcome_class": "success",
                "outcome_reason": "PRACTICE_SESSION_POSTCONDITION_OBSERVED",
                "canonical_lifecycle_state": "SUCCEEDED",
            },
        }
    )

    assert "结论：本轮 Player-1 已证明 Goal 达成。" in text
    assert "后验验证：PASS" in text
    assert "measurements.target_meter_empty_coverage.value" in text
    assert "before=0.0492 → after=0.1933" in text
    assert "Δ=0.1441" in text


def test_terminal_completed_without_goal_satisfaction_is_not_reported_as_success() -> None:
    text = project_player1_terminal_human_summary(
        {
            "session": {
                "session_id": "session.budget",
                "state": "COMPLETED",
                "reason": "PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED",
                "terminal": True,
            },
            "last_episode": {
                "outcome_class": "failure",
                "outcome_reason": "SCENE_POSTCONDITION_NOT_OBSERVED",
                "canonical_lifecycle_state": "SUCCEEDED",
            },
        }
    )

    assert "结论：本轮会话已结束，但没有证明 Goal 达成。" in text
    assert "已证明 Goal 达成" not in text.splitlines()[0]


def test_terminal_result_is_mirrored_and_focused_once_in_workbench_source() -> None:
    import inspect
    from automation_studio import gameplay_trial_workbench as workbench

    source = inspect.getsource(workbench.open_gameplay_trial_workbench)
    marker = "terminal_summary = project_player1_terminal_human_summary(facts)"
    start = source.index(marker)
    end = source.index("budget = session_fact.get", start)
    section = source[start:end]

    assert section.count("_set_plain_text_preserving_view(") >= 2
    assert "outcome_summary_output" in section
    assert "human_summary_output" in section
    assert section.index("outcome_summary_output") < section.index(
        "human_summary_output"
    )
    assert "right_tabs.setCurrentIndex(right_result_tab_index)" in section
    assert "diagnostics_tabs.setCurrentWidget(human_summary_output)" in section
    assert 'state["last_terminal_result_session_id"] = terminal_session_id' in section


def test_rg0_projection_carries_last_postcondition_verification_into_terminal_summary_facts() -> None:
    from automation_studio.gameplay_trial_workbench import project_rg0_gameplay_trial_facts

    facts = project_rg0_gameplay_trial_facts(
        window_target={},
        observation={},
        session={
            "session_id": "session.verify",
            "state": "COMPLETED",
            "reason": "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS",
            "terminal": True,
            "last_postcondition_verification": {
                "observed": True,
                "reason": "SCENE_POSTCONDITION_OBSERVED",
                "scene_path": "measurements.target_meter_empty_coverage.value",
                "operator": "delta_gt",
                "before_actual": 0.0492,
                "after_actual": 0.1933,
                "transition_delta": 0.1441,
            },
        },
        recent_episodes=[],
    )

    verification = facts["session"]["last_postcondition_verification"]
    assert verification["observed"] is True
    assert verification["before_actual"] == 0.0492
    assert verification["after_actual"] == 0.1933
    assert verification["transition_delta"] == 0.1441
