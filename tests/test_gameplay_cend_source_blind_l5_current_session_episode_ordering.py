from __future__ import annotations

from automation_studio.gameplay_trial_workbench import (
    project_player1_terminal_human_summary,
    project_rg0_gameplay_trial_facts,
)


def _episode(
    session_id: str,
    sequence: int,
    outcome_class: str,
    outcome_reason: str,
    *,
    run_state: str = "",
) -> dict:
    return {
        "episode_id": f"episode.{session_id}.{sequence}",
        "session_id": session_id,
        "attempt_sequence": sequence,
        "proposal": {"capability_ids": ["capability.demo"]},
        "canonical_run": {
            "run_id": f"run.{session_id}.{sequence}" if run_state else "",
            "lifecycle_state": run_state,
        },
        "outcome": {
            "class": outcome_class,
            "reason": outcome_reason,
        },
    }


def test_rg0_last_episode_is_latest_record_for_current_session_not_records_zero() -> None:
    facts = project_rg0_gameplay_trial_facts(
        window_target={},
        observation={},
        session={
            "session_id": "session.current",
            "state": "FAILED",
            "reason": "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED",
            "terminal": True,
        },
        environment={},
        recent_episodes=[
            _episode(
                "session.previous",
                1,
                "success",
                "PRACTICE_SESSION_POSTCONDITION_OBSERVED",
                run_state="SUCCEEDED",
            ),
            _episode(
                "session.current",
                1,
                "success",
                "PRACTICE_SESSION_POSTCONDITION_OBSERVED",
                run_state="SUCCEEDED",
            ),
            _episode(
                "session.current",
                2,
                "failure",
                "PRACTICE_SESSION_SCENE_UNAVAILABLE:CURRENT_FAILURE",
            ),
        ],
    )

    assert facts["last_episode"]["session_id"] == "session.current"
    assert facts["last_episode"]["attempt_sequence"] == 2
    assert facts["last_episode"]["outcome_class"] == "failure"
    assert facts["last_episode"]["outcome_reason"] == "PRACTICE_SESSION_SCENE_UNAVAILABLE:CURRENT_FAILURE"


def test_rg0_does_not_leak_previous_session_episode_when_current_has_no_ap2_record() -> None:
    facts = project_rg0_gameplay_trial_facts(
        window_target={},
        observation={},
        session={
            "session_id": "session.current",
            "state": "FAILED",
            "reason": "PRACTICE_SESSION_INTERNAL_ERROR",
            "terminal": True,
        },
        environment={},
        recent_episodes=[
            _episode(
                "session.previous",
                1,
                "success",
                "PRACTICE_SESSION_POSTCONDITION_OBSERVED",
                run_state="SUCCEEDED",
            ),
        ],
    )

    assert facts["last_episode"]["episode_id"] == ""
    assert facts["last_episode"]["outcome_class"] == ""


def test_failure_budget_human_summary_points_to_latest_episode_direct_cause() -> None:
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
                "attempt_sequence": 2,
                "outcome_class": "failure",
                "outcome_reason": "PRACTICE_SESSION_SCENE_UNAVAILABLE:CURRENT_FAILURE",
                "canonical_lifecycle_state": "",
            },
        }
    )

    assert "最近 episode 结果：failure" in text
    assert "PRACTICE_SESSION_SCENE_UNAVAILABLE:CURRENT_FAILURE" in text
    assert "真正触发这次失败的直接原因" in text
