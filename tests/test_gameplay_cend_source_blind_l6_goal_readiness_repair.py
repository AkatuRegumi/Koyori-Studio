from __future__ import annotations

import inspect

from automation_studio import gameplay_trial_workbench as workbench
from automation_studio.gameplay_trial_workbench import (
    project_player1_terminal_human_summary,
)


def test_source_blind_workbench_does_not_silently_seed_placeholder_goal_on_open() -> None:
    source = inspect.getsource(workbench.open_gameplay_trial_workbench)

    assert 'state["goal_drafts"].append(_default_goal_draft())' not in source
    assert 'ACTION_ADD_GOAL' in source
    assert 'add_goal' in source


def test_no_semantic_composition_failure_is_explained_as_goal_skill_mismatch_not_runner_failure() -> None:
    text = project_player1_terminal_human_summary(
        {
            "session": {
                "session_id": "session.current",
                "state": "FAILED",
                "reason": "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED",
                "terminal": True,
            },
            "last_episode": {
                "session_id": "session.current",
                "attempt_sequence": 1,
                "outcome_class": "failure",
                "outcome_reason": "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS",
                "canonical_lifecycle_state": "",
            },
        }
    )

    assert "当前 Goal 无法由现有已安装 capability" in text
    assert "不是 Runner / 输入失败" in text
    assert "不要原样重试" in text
