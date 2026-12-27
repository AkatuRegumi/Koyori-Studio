from __future__ import annotations

from automation_studio.learning_workflow_projection import build_learning_workflow_projection
from automation_studio.learning_workflow_resume_clarity import choose_learning_workflow_resume_target
from automation_studio.learning_workflow_ui_model import build_learning_workflow_ui_model


def _candidate() -> dict:
    return {
        "source_capability_candidate_admission_assessment_id": "assessment.old",
        "source_capability_candidate_proposal_id": "proposal.old",
        "human_semantic_labels": ["open_panel"],
        "hd10c_grounded": False,
        "hd10c_resolution_id": "",
        "hd10c_blocking_requirement_ids": ["intent_family_and_signature_grounding"],
    }


def _pending(request_id: str, created_at_ms: int) -> dict:
    return {
        "request_id": request_id,
        "created_at_ms": created_at_ms,
        "review_source_kind": "manual_hd9a_stable_recurrence_core",
        "review_items": [
            {
                "stable_recurrence_core_candidate_id": f"core.{request_id}",
                "review_disposition": "pending",
                "transition_support_signature_hash": f"sha256:{'a' * 64}",
            }
        ],
    }


def _projection(*, pending_requests: list[dict]) -> dict:
    return build_learning_workflow_projection(
        {
            "grounding_reviews": {"pending_request_count": len(pending_requests), "pending_requests": pending_requests},
            "candidate_pending": {"source_set_hash": f"sha256:{'b' * 64}", "candidate_count": 1, "candidates": [_candidate()]},
            "candidate_status": {},
            "realization_reviews": {"records": []},
            "admission_pending": {"candidates": []},
            "admission_status": {},
            "learning_projection": {},
            "ambient_realization": {"candidates": [], "residuals": []},
        }
    )


def test_pending_grounding_review_is_not_hidden_by_existing_candidates() -> None:
    projection = _projection(pending_requests=[_pending("gr1.request.new", 200)])
    subjects = projection["subjects"]
    assert len(subjects) == 2
    assert {item["identity_scope"] for item in subjects} == {"candidate_workflow", "pre_candidate_review"}
    review = next(item for item in subjects if item["identity_scope"] == "pre_candidate_review")
    assert review["linked_durable_facts"]["grounding_request_id"] == "gr1.request.new"
    assert review["current_stage"] == "semantic_grounding"


def test_cold_resume_prefers_newest_pending_review_but_explicit_selection_still_wins() -> None:
    projection = _projection(
        pending_requests=[
            _pending("gr1.request.older", 100),
            _pending("gr1.request.newer", 300),
        ]
    )
    reviews = [item for item in projection["subjects"] if item["identity_scope"] == "pre_candidate_review"]
    newest = next(item for item in reviews if item["linked_durable_facts"]["grounding_request_id"] == "gr1.request.newer")
    older = next(item for item in reviews if item["linked_durable_facts"]["grounding_request_id"] == "gr1.request.older")
    cold = choose_learning_workflow_resume_target(projection)
    assert cold["workflow_subject_id"] == newest["workflow_subject_id"]
    explicit = choose_learning_workflow_resume_target(projection, preferred_subject_id=older["workflow_subject_id"])
    assert explicit["workflow_subject_id"] == older["workflow_subject_id"]
    assert explicit["selection_reason"] == "preserved_explicit_subject_selection"


def test_normal_user_label_disambiguates_pending_review_with_exact_request_suffix() -> None:
    projection = _projection(pending_requests=[_pending("gr1.request.hotfix1-abcdef", 200)])
    ui = build_learning_workflow_ui_model(projection)
    selected = ui["selected_subject"]
    assert "待确认动作含义" in selected["display_name"]
    assert "人工示教" in selected["display_name"]
    assert "fix1-abcdef" in selected["display_name"]
    assert ui["next_action"]["recommended_inspector_route"] == "grounding_review"
