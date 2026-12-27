from __future__ import annotations

from pathlib import Path

from tools.learning_workflow_ux_graduation_exam import (
    _manual_grounding_receipt_behavior_signature,
    _manual_grounding_receipt_matches_semantics,
    _workflow_subject_transition_support_signature,
)
from tools import learning_workflow_ux_isolated_session as isolated

ROOT = Path(__file__).resolve().parents[1]


def _pending_subject(signature: str) -> dict:
    return {
        "stages": [
            {
                "stage_id": "evidence",
                "details": {"transition_support_signature_hash": signature},
            }
        ]
    }


def _receipt(signature: str, *, label: str = "lwx_acceptance_open_hatch") -> dict:
    return {
        "hd9b_projection": {
            "supervised_semantic_grounding_claims": [
                {
                    "stable_recurrence_core_candidate_id": "hd9a.core.example",
                    "transition_support_signature_hash": signature,
                    "human_semantic_label": label,
                    "human_transition_description": "open hatch",
                    "human_before_state_description": "hatch_closed",
                    "human_after_state_description": "hatch_open",
                }
            ]
        }
    }


def test_examiner_reads_exact_behavior_signature_before_and_after_human_grounding() -> None:
    signature = "sha256:" + "a" * 64
    assert _workflow_subject_transition_support_signature(_pending_subject(signature)) == signature
    receipt = _receipt(signature)
    assert _manual_grounding_receipt_matches_semantics(receipt) is True
    assert _manual_grounding_receipt_behavior_signature(receipt) == signature
    assert _manual_grounding_receipt_behavior_signature(_receipt(signature, label="wrong")) == ""


def test_examiner_rejects_ambiguous_matching_behavior_signatures() -> None:
    first = _receipt("sha256:" + "1" * 64)
    second_claim = dict(first["hd9b_projection"]["supervised_semantic_grounding_claims"][0])
    second_claim["stable_recurrence_core_candidate_id"] = "hd9a.core.other"
    second_claim["transition_support_signature_hash"] = "sha256:" + "2" * 64
    first["hd9b_projection"]["supervised_semantic_grounding_claims"].append(second_claim)
    assert _manual_grounding_receipt_matches_semantics(first) is True
    assert _manual_grounding_receipt_behavior_signature(first) == ""


def test_acceptance_target_uses_full_client_state_colour_for_deterministic_visual_support_shape() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_acceptance_target.py").read_text(encoding="utf-8")
    assert "state_rgb = active_rgb if active else inactive_rgb" in source
    assert "FillRect(hdc, ctypes.byref(full), bg)" in source
    assert 'active_text = "HATCH"' in source
    assert 'inactive_text = "HATCH"' in source
    assert 'active_text = "BEACON"' in source
    assert 'inactive_text = "BEACON"' in source
    assert "from automation_studio" not in source
    assert "import automation_studio" not in source


def test_examiner_requires_cross_cohort_behavior_signature_alignment_before_grounding() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    assert "LWX6_MANUAL_CROSS_COHORT_BEHAVIOR_SIGNATURE_MISMATCH" in source
    assert "LWX6_MANUAL_GROUNDED_BEHAVIOR_SIGNATURE_CHANGED" in source
    assert "exact_cross_cohort_transition_support_signature_hash" in source
    assert "pending_behavior_signature != manual_behavior_signature" in source
    # Read-only examiner still does not perform the user's authority-bearing decisions.
    for forbidden in (
        ".submit_grounding_review(",
        ".submit_candidate_grounding(",
        ".submit_demonstration_realization_review(",
        ".arm_candidate_verification(",
        ".submit_admission(",
    ):
        assert forbidden not in source


def test_cleanup_retries_transient_windows_lock_release(monkeypatch) -> None:
    class FakeWorkspace:
        def __init__(self) -> None:
            self.calls = 0

        def cleanup(self) -> None:
            self.calls += 1
            if self.calls < 3:
                raise PermissionError("transient lock")

    workspace = FakeWorkspace()
    monkeypatch.setattr(isolated.time, "sleep", lambda _value: None)
    isolated._cleanup_workspace_with_retry(workspace, attempts=4, delay_s=0.0)  # type: ignore[arg-type]
    assert workspace.calls == 3


def test_shell_lock_release_wait_is_bounded_and_rechecks(monkeypatch, tmp_path: Path) -> None:
    states = iter([True, True, False])
    monkeypatch.setattr(isolated, "_shell_lock_held", lambda _state_dir: next(states, False))
    monkeypatch.setattr(isolated.time, "sleep", lambda _value: None)
    assert isolated._wait_shell_lock_released(tmp_path, timeout_s=1.0) is True
