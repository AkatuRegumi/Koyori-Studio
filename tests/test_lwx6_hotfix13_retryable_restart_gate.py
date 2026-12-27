from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path

from tools.learning_workflow_ux_graduation_exam import (
    _fresh_resident_restart_proven,
    _resident_process_identity,
)

ROOT = Path(__file__).resolve().parents[1]


def _status(*, connected: bool, process_id: int, started_at_ms: int) -> SimpleNamespace:
    return SimpleNamespace(
        connected=connected,
        process_id=process_id,
        started_at_ms=started_at_ms,
    )


def test_restart_identity_requires_connected_positive_authenticated_process_identity() -> None:
    before = _status(connected=True, process_id=100, started_at_ms=1000)
    assert _resident_process_identity(before) == (100, 1000)
    assert not _fresh_resident_restart_proven(
        before,
        _status(connected=False, process_id=0, started_at_ms=0),
    )
    assert not _fresh_resident_restart_proven(
        before,
        _status(connected=True, process_id=100, started_at_ms=1000),
    )


def test_restart_identity_accepts_new_pid_or_safe_pid_reuse_with_new_start_identity() -> None:
    before = _status(connected=True, process_id=100, started_at_ms=1000)
    assert _fresh_resident_restart_proven(
        before,
        _status(connected=True, process_id=200, started_at_ms=2000),
    )
    assert _fresh_resident_restart_proven(
        before,
        _status(connected=True, process_id=100, started_at_ms=3000),
    )


def test_examiner_restart_checkpoint_is_retryable_instead_of_terminal_on_early_enter() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    assert "while True:" in source
    assert "_fresh_resident_restart_proven(old_status, restarted_status)" in source
    assert "本次 Enter 不会判考试失败" in source
    assert "LWX6_FRESH_RESIDENT_RESTART_NOT_PROVEN" not in source
    assert "examiner_no_grounding_no_candidate_authoring_no_blueprint_review_no_verification_arm_no_run_" in source
