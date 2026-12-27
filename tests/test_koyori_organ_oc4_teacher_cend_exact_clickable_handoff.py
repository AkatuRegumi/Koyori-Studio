from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from automation_studio.desktop_shell_navigation_request import (
    DesktopShellNavigationRequestError,
    consume_learning_review_navigation_request,
    publish_learning_review_navigation_request,
)
from automation_studio.guided_teaching_learning_progress import (
    STAGE_WORKFLOW_SUBJECT_READY,
    GuidedTeachingLearningProgressService,
)


ROOT = Path(__file__).resolve().parents[1]


class _Demo:
    def status(self) -> dict[str, Any]:
        return {}


def _progress_service() -> GuidedTeachingLearningProgressService:
    return GuidedTeachingLearningProgressService(
        demonstration_observation_service=_Demo(),
        learning_evidence_projection_provider=lambda: None,
        grounding_review_provider=lambda: None,
        learned_capability_lifecycle_provider=lambda: None,
        candidate_verification_provider=lambda: None,
        realization_review_provider=lambda: None,
        admission_provider=lambda: None,
    )


def _verification_workflow() -> tuple[dict[str, Any], str]:
    subject_id = "lwx.subject.oc4.verification"
    subject = {
        "workflow_subject_id": subject_id,
        "identity_scope": "candidate_workflow",
        "workflow_state": "ACTIVE",
        "source_kind": "human_demonstration",
        "semantic_identity": {
            "intent_family": "open_panel",
            "environment_contract_id": "env.oc4",
            "before_human_literal": "closed",
            "after_human_literal": "open",
        },
        "current_stage": "verification",
        "stages": [
            {
                "stage_id": "evidence",
                "status": "COMPLETE",
                "summary": "Evidence ready.",
                "human_authority_required": False,
            },
            {
                "stage_id": "semantic_grounding",
                "status": "COMPLETE",
                "summary": "Grounded.",
                "human_authority_required": False,
            },
            {
                "stage_id": "realization",
                "status": "COMPLETE",
                "summary": "Draft exists.",
                "human_authority_required": False,
            },
            {
                "stage_id": "blueprint_review",
                "status": "COMPLETE",
                "summary": "Reviewed.",
                "human_authority_required": False,
            },
            {
                "stage_id": "verification",
                "status": "PENDING_HUMAN",
                "summary": "Authorize canonical verification.",
                "human_authority_required": True,
            },
            {
                "stage_id": "admission",
                "status": "BLOCKED",
                "summary": "Wait verification.",
                "human_authority_required": False,
            },
        ],
        "next_human_action": {
            "action_id": "authorize_canonical_verification_run",
            "authority_kind": "human_authorization",
            "summary": "Authorize the existing canonical verification run.",
        },
        "mechanical_steps_before_human_action": [],
        "blocking_reasons": [],
        "linked_durable_facts": {
            "source_set_hash": "sha256:oc4",
            "resolution_id": "hd10c.resolution.oc4",
        },
    }
    workflow = {
        "subjects": [subject],
        "current_subject": subject,
        "evidence_summary": {
            "source_count": 3,
            "pending_grounding_review_count": 0,
            "candidate_count": 1,
        },
        "facet_health": {},
    }
    return workflow, subject_id


def test_oc4_mt6_exact_handoff_includes_existing_verification_admission_route() -> None:
    service = _progress_service()
    workflow, subject_id = _verification_workflow()
    service.snapshot = lambda *, teaching_session_id: {  # type: ignore[method-assign]
        "stage": STAGE_WORKFLOW_SUBJECT_READY,
        "teaching_session_id": teaching_session_id,
        "workflow_subject_id": subject_id,
        "grounding_review_request_id": "gr1.request.oc4",
        "workflow": workflow,
    }

    result = service.review_handoff(teaching_session_id="teaching.oc4")

    assert result["handoff_available"] is True
    assert result["workflow_subject_id"] == subject_id
    assert result["recommended_inspector_route"] == "verification_admission"
    assert "④ 验证与收录" in result["assistant_message"]
    assert result["review_submitted"] is False
    assert result["verification_armed"] is False
    assert result["canonical_run_submitted"] is False
    assert result["admission_submitted"] is False
    assert result["input_dispatched"] is False


def test_oc4_ephemeral_shell_navigation_is_exact_single_slot_and_explicit(tmp_path: Path) -> None:
    first = publish_learning_review_navigation_request(
        state_dir=tmp_path,
        workflow_subject_id="lwx.subject.oc4.first",
        recommended_inspector_route="grounding_review",
        now_ms=10_000,
    )
    second = publish_learning_review_navigation_request(
        state_dir=tmp_path,
        workflow_subject_id="lwx.subject.oc4.second",
        recommended_inspector_route="candidate_review",
        now_ms=10_010,
    )

    assert first["request_id"] != second["request_id"]
    consumed = consume_learning_review_navigation_request(
        state_dir=tmp_path,
        now_ms=10_020,
    )
    assert consumed["consumed"] is True
    assert consumed["explicit_user_click"] is True
    assert consumed["workflow_subject_id"] == "lwx.subject.oc4.second"
    assert consumed["recommended_inspector_route"] == "candidate_review"
    assert consumed["review_submitted"] is False
    assert consumed["canonical_run_submitted"] is False
    assert consumed["input_dispatched"] is False
    assert consumed["admission_submitted"] is False
    assert consume_learning_review_navigation_request(
        state_dir=tmp_path,
        now_ms=10_030,
    ) == {}


def test_oc4_ephemeral_shell_navigation_rejects_unsupported_or_stale_requests(tmp_path: Path) -> None:
    with pytest.raises(DesktopShellNavigationRequestError):
        publish_learning_review_navigation_request(
            state_dir=tmp_path,
            workflow_subject_id="lwx.subject.oc4.bad",
            recommended_inspector_route="technical_details",
            now_ms=20_000,
        )

    publish_learning_review_navigation_request(
        state_dir=tmp_path,
        workflow_subject_id="lwx.subject.oc4.stale",
        recommended_inspector_route="verification_admission",
        now_ms=20_000,
    )
    assert consume_learning_review_navigation_request(
        state_dir=tmp_path,
        now_ms=90_001,
    ) == {}


def test_oc4_conversation_exposes_explicit_click_without_importing_review_or_shell_owner() -> None:
    source = (ROOT / "automation_studio" / "resident_conversation_window.py").read_text(
        encoding="utf-8"
    )

    assert "OP_HUMAN_REVIEW_HANDOFF" in source
    assert "learning_handoff_button.clicked.connect(request_exact_learning_review_navigation)" in source
    assert "publish_learning_review_navigation_request(" in source
    assert 'operation_result.get("workflow_subject_id"' in source
    assert 'operation_result.get("recommended_inspector_route"' in source
    assert "from automation_studio.koyori_desktop_shell import" not in source
    assert "from automation_studio.resident_grounding_review_ingress import" not in source
    assert "from automation_studio.resident_demonstration_realization_review import" not in source
    assert "from automation_studio.resident_learned_capability_grounding_verification import" not in source


def test_oc4_desktop_shell_consumes_click_and_reuses_exact_existing_lwx2_router() -> None:
    source = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(
        encoding="utf-8"
    )

    assert "consume_learning_review_navigation_request(" in source
    assert 'self._poll_exact_learning_review_navigation(bundle.get("navigation") or {})' in source
    assert "initial_workflow_subject_id=subject_id" in source
    assert "route_initial_subject=True" in source
    assert "_route_exact_workflow_subject_to_inspector(initial_subject)" in source
    assert 'if route == "grounding_review":' in source
    assert 'if route == "candidate_review":' in source
    assert 'if route == "verification_admission":' in source


def test_oc4_navigation_rendezvous_is_presentation_only_not_a_second_workflow_or_review_owner() -> None:
    helper = (
        ROOT / "automation_studio" / "desktop_shell_navigation_request.py"
    ).read_text(encoding="utf-8")

    for forbidden in (
        "learning_workflow_projection",
        "ResidentGroundingReviewIngressService",
        "GuidedTeachingTurnDispatchBridgeService",
        "submit_review(",
        "submit_decision(",
        "author_draft(",
        "arm_verification(",
        "submit_admission(",
        "submit_saved_blueprint(",
        "RuntimePlan",
        "Runner(",
        "InputService(",
    ):
        assert forbidden not in helper
    assert "single-slot ephemeral UI rendezvous, not a queue" in helper
    assert '"workflow_truth_created": False' in helper


def test_oc4_living_checklist_has_oc3_and_oc4_sealed_once() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)

    assert "## OC3 — Memory Organ Productization" not in active
    assert "## OC4 — Teacher → C-end Exact Clickable Handoff" not in active
    assert ledger.count("OC3 Memory Organ Productization — SEALED") == 1
    assert ledger.count("OC4 Teacher → C-end Exact Clickable Handoff — SEALED") == 1
