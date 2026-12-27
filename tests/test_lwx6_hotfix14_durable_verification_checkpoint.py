from __future__ import annotations

import inspect

from tools import learning_workflow_ux_graduation_exam as exam


def _subject(*, arm_id: str = "", verified: int = 0) -> dict:
    return {
        "workflow_subject_id": "lwx.subject.example",
        "current_stage": "verification",
        "linked_durable_facts": {"verification_arm_id": arm_id},
        "stages": [
            {
                "stage_id": "verification",
                "status": "PENDING_HUMAN",
                "details": {
                    "arm_id": arm_id,
                    "verified_transition_run_count": verified,
                    "minimum_causal_run_count": 2,
                },
            }
        ],
    }


def test_hotfix14_reads_exact_durable_arm_and_verified_run_count() -> None:
    assert exam._verification_arm_id(_subject()) == ""
    assert exam._verification_arm_id(_subject(arm_id="hd12b.arm.example")) == "hd12b.arm.example"
    assert exam._verified_transition_run_count(_subject(verified=0)) == 0
    assert exam._verified_transition_run_count(_subject(verified=2)) == 2


def test_hotfix14_target_reset_happens_after_durable_verification_wait() -> None:
    source = inspect.getsource(exam._verification_effect_with_durable_checkpoint)
    durable_wait = source.index("durable = _wait_until(")
    private_reset = source.index("_set_target_active(target_info, False)", durable_wait)
    assert durable_wait < private_reset
    assert "verified_transition_run_count" in source or "_verified_transition_run_count" in source
    assert "return effect, durable_subject, False" in source


def test_hotfix14_examiner_requires_arm_and_retries_unaccepted_effects_without_advancing() -> None:
    source = inspect.getsource(exam._run_exam)
    for token in (
        "[VERIFICATION PREP]",
        "verification_arm_id",
        "本次 Enter 不计失败",
        "exact durable HD12B verification",
        "本次不计数，也不会结束考试",
        "[ADMITTED]",
        "本次 Enter 不会判考试失败",
    ):
        assert token in source
    assert "accepted_effects.append(effect)" in source
    assert "accepted_durable_subjects.append(durable_subject)" in source
