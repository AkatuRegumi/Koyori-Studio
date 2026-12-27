from __future__ import annotations

from pathlib import Path
from typing import Any

from automation_studio.guided_teaching_learning_progress import (
    STAGE_DEMONSTRATION_ACTIVE,
    STAGE_RECURRENCE_COLLECTING,
    GuidedTeachingLearningProgressService,
)
from automation_studio.human_demonstration_primitive_mapper import (
    HUMAN_DEMONSTRATION_PRIMITIVE_MAPPER_ID,
    human_demonstration_primitive_support_profile,
)


ROOT = Path(__file__).resolve().parents[1]


class _Demo:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = dict(payload)

    def status(self) -> dict[str, Any]:
        return dict(self.payload)


class _Evidence:
    def __init__(
        self,
        *,
        ready_count: int = 1,
        observed_atom_kinds: list[str] | None = None,
    ) -> None:
        self.ready_count = int(ready_count)
        self.observed_atom_kinds = list(observed_atom_kinds or [])

    def source_for_learning_session(self, *, learning_session_id: str) -> dict[str, Any]:
        return {
            "found": True,
            "source": {
                "learning_session_id": learning_session_id,
                "episode_id": f"episode.{learning_session_id}",
                "cohort_key": "cohort.oc7",
                "state": "HD7_READY",
            },
        }

    def cohort_progress(self, *, cohort_key: str) -> dict[str, Any]:
        assert cohort_key == "cohort.oc7"
        return {
            "cohort_key": cohort_key,
            "ready_unconsumed_source_count": self.ready_count,
            "automatic_batch_size": 3,
            "batch_count": 0,
            "latest_batch": {},
            "read_only": True,
        }

    def demonstration_shape_for_learning_session(
        self,
        *,
        learning_session_id: str,
    ) -> dict[str, Any]:
        return {
            "found": True,
            "learning_session_id": learning_session_id,
            "projection_ready": True,
            "observed_atom_kinds": list(self.observed_atom_kinds),
            "derived_projection_only": True,
            "semantic_truth_inferred": False,
            "read_only": True,
        }

    def status(self) -> dict[str, Any]:
        return {
            "automatic_batch_size": 3,
            "source_count": self.ready_count,
            "read_only": True,
        }


def _progress(
    *,
    demo: _Demo,
    evidence: _Evidence | None = None,
) -> GuidedTeachingLearningProgressService:
    return GuidedTeachingLearningProgressService(
        demonstration_observation_service=demo,
        learning_evidence_projection_provider=lambda: evidence,
        grounding_review_provider=lambda: None,
        learned_capability_lifecycle_provider=lambda: None,
        candidate_verification_provider=lambda: None,
        realization_review_provider=lambda: None,
        admission_provider=lambda: None,
    )


def test_oc7_primitive_guidance_reuses_current_dr2_family_boundary_without_claiming_mapping_success() -> None:
    profile = human_demonstration_primitive_support_profile(
        ["keyboard_press", "mouse_motion_stroke"]
    )

    assert profile["mapper_id"] == HUMAN_DEMONSTRATION_PRIMITIVE_MAPPER_ID
    assert profile["current_productized_atom_kinds"] == [
        "keyboard_press",
        "mouse_button_click",
        "mouse_motion_stroke",
    ]
    assert profile["observed_supported_atom_kinds"] == [
        "keyboard_press",
        "mouse_motion_stroke",
    ]
    assert profile["observed_not_yet_productized_atom_kinds"] == []
    assert profile["observed_not_yet_productized_labels"] == []
    assert profile["family_scope_is_exact_mapping_success"] is False
    assert profile["exact_mapping_still_required"] is True
    assert profile["semantic_truth_inferred"] is False
    assert profile["read_only"] is True


def test_oc7_active_demonstration_says_which_pass_remaining_and_exact_existing_hotkey() -> None:
    service = _progress(
        demo=_Demo(
            {
                "latest_teaching_session_id": "teaching.oc7",
                "latest_learning_session_id": "learning.oc7.2",
                "guided_teaching_demonstration_armed": True,
                "foreground_safe_completion_hotkey": "Ctrl+Alt+Shift+F10",
                "current_demonstration_number": 2,
                "automatic_recurrence_batch_size": 3,
                "remaining_demonstrations_after_current": 1,
                "recurrence_progress_from_existing_ls3": True,
            }
        )
    )

    result = service.snapshot(teaching_session_id="teaching.oc7")

    assert result["stage"] == STAGE_DEMONSTRATION_ACTIVE
    assert result["current_demonstration_number"] == 2
    assert result["automatic_batch_size"] == 3
    assert result["remaining_demonstrations_after_current"] == 1
    assert "第 2/3 遍" in result["assistant_message"]
    assert "Ctrl+Alt+Shift+F10" in result["assistant_message"]
    assert "保持目标窗口在前台" in result["assistant_message"]
    assert "不要切回对话让我结束录制" in result["assistant_message"]
    assert result["automatic_followup"] is False
    assert result["input_dispatched"] is False
    assert result["runner_invoked"] is False


def test_oc7_committed_demo_uses_ls3_count_and_explains_expanded_dr2_family_scope() -> None:
    evidence = _Evidence(
        ready_count=1,
        observed_atom_kinds=["keyboard_press", "mouse_motion_stroke"],
    )
    service = _progress(
        demo=_Demo(
            {
                "latest_teaching_session_id": "teaching.oc7",
                "latest_learning_session_id": "learning.oc7.1",
                "guided_teaching_demonstration_armed": False,
            }
        ),
        evidence=evidence,
    )

    result = service.snapshot(teaching_session_id="teaching.oc7")

    assert result["stage"] == STAGE_RECURRENCE_COLLECTING
    assert result["ready_recurrence_source_count"] == 1
    assert result["completed_demonstration_number"] == 1
    assert result["automatic_batch_size"] == 3
    assert result["remaining_demonstrations_for_next_batch"] == 2
    assert "第 1/3 遍" in result["assistant_message"]
    assert "还需要 2 遍" in result["assistant_message"]
    assert "鼠标移动/拖动轨迹" in result["assistant_message"]
    assert "动作族范围内" in result["assistant_message"]
    assert "不代表具体按键、目标或最终技能已经审核通过" in result["assistant_message"]
    assert result["primitive_support_guidance"][
        "observed_not_yet_productized_atom_kinds"
    ] == []
    assert result["capability_promoted"] is False
    assert result["blueprint_materialized"] is False
    assert result["canonical_run_submitted"] is False


def test_oc7_keeps_foreground_safe_completion_and_recurrence_authorities_in_existing_owners() -> None:
    demo_source = (
        ROOT / "automation_studio" / "guided_teaching_demonstration_observation.py"
    ).read_text(encoding="utf-8")
    progress_source = (
        ROOT / "automation_studio" / "guided_teaching_learning_progress.py"
    ).read_text(encoding="utf-8")
    ls3_source = (
        ROOT / "automation_studio" / "resident_learning_evidence_projection.py"
    ).read_text(encoding="utf-8")

    assert "MANUAL_LEARNING_COMPLETE_HOTKEY" in demo_source
    assert '"conversation_may_stop_recording": False' in demo_source
    assert "cohort_progress_for_learning_provenance" in ls3_source
    assert "ready_unconsumed_source_count" in ls3_source
    assert "human_demonstration_primitive_support_profile" in progress_source
    assert "class GuidedTeachingDemonstrationWorkflow" not in demo_source
    assert "class DemonstrationRecurrenceCounter" not in progress_source


def test_oc7_living_checklist_tracks_active_or_single_sealed_history_after_oc6_seal() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)

    assert "## OC6 — Installed Skill Normal Reuse Closure" not in active
    assert ledger.count("OC6 Installed Skill Normal Reuse Closure — SEALED") == 1

    active_count = active.count("## OC7 — Human Demonstration Product Guidance")
    sealed_count = ledger.count("OC7 Human Demonstration Product Guidance — SEALED")
    assert (active_count, sealed_count) in {(1, 0), (0, 1)}
    if active_count:
        assert (
            "**OC7 STATUS: SOURCE IMPLEMENTED / USER-LOCAL FOCUSED GATE PENDING**"
            in active
        )
