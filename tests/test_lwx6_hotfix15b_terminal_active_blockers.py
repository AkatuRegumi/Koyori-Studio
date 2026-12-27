from __future__ import annotations

from automation_studio.learning_workflow_acceptance import evaluate_learning_workflow_subject_acceptance
from automation_studio.learning_workflow_projection import build_learning_workflow_projection
from automation_studio.resident_learned_capability_grounding_verification import EVIDENCE_COMPLETE


def _wrapped(**results):
    return {name: {"ok": True, "result": value} for name, value in results.items()}


def test_installed_subject_does_not_project_satisfied_historical_requirements_as_active_blockers() -> None:
    source_set = "sha256:" + "a" * 64
    blueprint_sha = "sha256:" + "b" * 64
    resolution = "hd10c.resolution.installed"
    proposal = "hd10a.candidate.installed"
    binding_id = "hd10d.binding.installed"
    admission_id = "hd10e.admission.installed"
    facets = _wrapped(
        learning_projection={"source_count": 9},
        grounding_reviews={"pending_request_count": 0, "pending_requests": []},
        candidate_pending={
            "source_set_hash": source_set,
            "candidate_count": 1,
            "candidates": [{
                "source_capability_candidate_admission_assessment_id": "hd10b.assessment.installed",
                "source_capability_candidate_proposal_id": proposal,
                "candidate_precondition_normalized_human_literal": "hatch_closed",
                "candidate_post_effect_normalized_human_literal": "hatch_open",
                "human_semantic_labels": ["lwx_acceptance_open_hatch"],
                "supporting_grounded_source_kinds": ["manual_hd9b_supervised_semantic_grounding"],
                "hd10c_grounded": True,
                "hd10c_resolution_id": resolution,
                "hd10c_blocking_requirement_ids": [
                    "capability_boundary_verification",
                    "semantic_effect_verification",
                ],
            }],
        },
        candidate_status={
            "verification_arms": [{
                "arm_id": "hd12b.arm.installed",
                "state": EVIDENCE_COMPLETE,
                "source_set_hash": source_set,
                "source_capability_candidate_grounding_resolution_id": resolution,
                "blueprint_path": "C:/tmp/installed.blueprint_v2.json",
                "blueprint_sha256": blueprint_sha,
                "captured_successful_run_count": 2,
            }],
            "armed_verifications": [],
        },
        realization_reviews={
            "records": [{
                "review_id": "dr4.review.installed",
                "source_set_hash": source_set,
                "source_capability_candidate_grounding_resolution_id": resolution,
                "target_path": "C:/tmp/installed.blueprint_v2.json",
                "status": "APPROVED",
                "final_blueprint_sha256": blueprint_sha,
                "registered_at_ms": 100,
                "reviewed_at_ms": 200,
            }],
        },
        admission_pending={
            "source_set_hash": source_set,
            "candidates": [{
                "source_capability_candidate_grounding_resolution_id": resolution,
                "source_capability_candidate_verified_evidence_binding_id": binding_id,
                "admission_ready": True,
                "verified_transition_run_count": 2,
                "minimum_causal_run_count": 2,
                "blocking_requirement_ids": [
                    "causal_binding_verification",
                    "executable_blueprint_reference_grounding",
                    "semantic_effect_verification",
                    "semantic_precondition_verification",
                ],
                "explicit_admission_decided": True,
                "admission_decision": "approve",
                "admission_id": admission_id,
                "library_membership_installed": True,
            }],
        },
        admission_status={"library_membership_install_count": 1},
        ambient_realization={"candidate_count": 0, "candidates": [], "residuals": []},
    )

    subject = build_learning_workflow_projection(facets)["current_subject"]
    assert subject["workflow_state"] == "INSTALLED"
    assert subject["blocking_reasons"] == []
    assert all(stage["status"] == "COMPLETE" for stage in subject["stages"])
    assert subject["next_human_action"]["action_id"] == "none"

    accepted = evaluate_learning_workflow_subject_acceptance(
        subject,
        expected_source_kind="human_demonstration",
        expected_intent_family="lwx_acceptance_open_hatch",
    )
    assert accepted["ok"] is True, accepted["failures"]
