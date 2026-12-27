from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.learning_workflow_projection import (
    LEARNING_WORKFLOW_PROJECTION_CONTRACT,
    LEARNING_WORKFLOW_PROJECTION_SCHEMA,
    build_learning_workflow_projection,
)
from automation_studio.resident_local_control import (
    CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
    CONTROL_LEARNING_PROJECTION_STATUS,
)


def _wrapped(**results: dict[str, Any]) -> dict[str, Any]:
    return {name: {"ok": True, "result": value} for name, value in results.items()}


def _candidate(*, proposal: str, resolution: str, label: str = "open_panel") -> dict[str, Any]:
    return {
        "source_capability_candidate_admission_assessment_id": f"assessment.{proposal}",
        "source_capability_candidate_proposal_id": proposal,
        "candidate_precondition_normalized_human_literal": "panel closed",
        "candidate_post_effect_normalized_human_literal": "panel open",
        "human_semantic_labels": [label],
        "hd10c_grounded": True,
        "hd10c_resolution_id": resolution,
        "hd10c_blocking_requirement_ids": [],
    }


def test_lwx1_manual_subject_projects_exact_restart_safe_identity_and_verification_progress() -> None:
    source_set = "sha256:manual-source-set"
    resolution = "hd10c.resolution.manual"
    proposal = "hd10a.proposal.manual"
    facets = _wrapped(
        learning_projection={"source_count": 3, "largest_ready_cohort_size": 3, "automatic_batch_size": 3},
        grounding_reviews={"pending_request_count": 0, "pending_requests": []},
        candidate_pending={"source_set_hash": source_set, "candidate_count": 1, "candidates": [_candidate(proposal=proposal, resolution=resolution)]},
        candidate_status={
            "armed_verification_count": 1,
            "armed_verifications": [
                {
                    "arm_id": "hd12b.arm.manual",
                    "source_set_hash": source_set,
                    "source_capability_candidate_grounding_resolution_id": resolution,
                    "blueprint_path": "C:/tmp/manual.blueprint_v2.json",
                    "captured_successful_run_count": 1,
                }
            ],
        },
        realization_reviews={
            "records": [
                {
                    "review_id": "dr4.review.manual",
                    "source_set_hash": source_set,
                    "source_capability_candidate_grounding_resolution_id": resolution,
                    "target_path": "C:/tmp/manual.blueprint_v2.json",
                    "status": "APPROVED",
                    "final_blueprint_sha256": "sha256:manual-blueprint",
                    "registered_at_ms": 100,
                    "reviewed_at_ms": 200,
                }
            ]
        },
        admission_pending={
            "source_set_hash": source_set,
            "candidates": [
                {
                    "source_capability_candidate_grounding_resolution_id": resolution,
                    "source_capability_candidate_verified_evidence_binding_id": "hd10d.binding.manual",
                    "admission_ready": False,
                    "verified_transition_run_count": 1,
                    "minimum_causal_run_count": 2,
                    "blocking_requirement_ids": ["causal_binding_verification"],
                    "explicit_admission_decided": False,
                    "library_membership_installed": False,
                }
            ],
        },
        admission_status={"library_membership_install_count": 0},
        ambient_realization={
            "candidate_count": 0,
            "candidates": [],
            "residuals": [
                {
                    "resolution_id": resolution,
                    "reason": "AL2_AMBIENT_REALIZATION_SOURCE_KIND_NOT_PURE_AMBIENT",
                }
            ],
        },
    )

    first = build_learning_workflow_projection(facets)
    second = build_learning_workflow_projection(deepcopy(facets))
    assert first == second
    assert first["schema"] == LEARNING_WORKFLOW_PROJECTION_SCHEMA
    assert first["contract"] == LEARNING_WORKFLOW_PROJECTION_CONTRACT
    subject = first["current_subject"]
    assert subject["source_kind"] == "human_demonstration"
    assert subject["current_stage"] == "verification"
    assert subject["completed_stages"] == ["evidence", "semantic_grounding", "realization", "blueprint_review"]
    assert subject["next_human_action"]["action_id"] == "authorize_canonical_verification_run"
    verification = next(item for item in subject["stages"] if item["stage_id"] == "verification")
    assert verification["details"]["verified_transition_run_count"] == 1
    assert verification["details"]["minimum_causal_run_count"] == 2
    assert subject["linked_durable_facts"]["review_id"] == "dr4.review.manual"
    assert subject["linked_durable_facts"]["verification_arm_id"] == "hd12b.arm.manual"
    assert first["completion_identity_uses_count_deltas"] is False
    assert first["persistent_state_created"] is False
    assert first["runner_authority"] is False
    assert first["input_authority"] is False


def test_lwx1_ambient_subject_requires_explicit_causal_primitive_without_guessing_input() -> None:
    source_set = "sha256:ambient-source-set"
    resolution = "hd10c.resolution.ambient"
    proposal = "hd10a.proposal.ambient"
    ambient_candidate = {
        "candidate_id": "realization.candidate.ambient",
        "source_kind": "ambient_learning",
        "environment_contract_id": "env.ui.lamp.v1",
        "semantic_action_role": "activate_lamp",
        "provenance": {
            "source_capability_candidate_proposal_id": proposal,
            "source_capability_candidate_grounding_resolution_id": resolution,
        },
    }
    facets = _wrapped(
        learning_projection={"source_count": 3, "largest_ready_cohort_size": 3, "automatic_batch_size": 3},
        grounding_reviews={"pending_request_count": 0, "pending_requests": []},
        candidate_pending={"source_set_hash": source_set, "candidate_count": 1, "candidates": [_candidate(proposal=proposal, resolution=resolution, label="activate_lamp")]},
        candidate_status={"armed_verification_count": 0, "armed_verifications": []},
        realization_reviews={"records": []},
        admission_pending={"source_set_hash": source_set, "candidates": []},
        admission_status={"library_membership_install_count": 0},
        ambient_realization={"candidate_count": 1, "candidates": [ambient_candidate], "residuals": []},
    )
    projection = build_learning_workflow_projection(facets)
    subject = projection["current_subject"]
    assert subject["source_kind"] == "ambient_learning"
    assert subject["semantic_identity"]["intent_family"] == "activate_lamp"
    assert subject["semantic_identity"]["environment_contract_id"] == "env.ui.lamp.v1"
    assert subject["current_stage"] == "realization"
    assert subject["next_human_action"]["action_id"] == "confirm_causal_primitive"
    realization = next(item for item in subject["stages"] if item["stage_id"] == "realization")
    assert realization["status"] == "PENDING_HUMAN"
    assert realization["human_authority_required"] is True
    assert subject["mechanical_steps_before_human_action"] == []
    assert projection["mutation_authority"] is False
    assert projection["blueprint_authority"] is False


def test_lwx1_pre_candidate_manual_and_ambient_grounding_requests_share_one_generic_projection_shape() -> None:
    manual = build_learning_workflow_projection(
        _wrapped(
            learning_projection={"source_count": 1},
            grounding_reviews={
                "pending_request_count": 1,
                "pending_requests": [
                    {
                        "request_id": "gr1.request.manual",
                        "review_source_kind": "manual_hd9a_stable_recurrence_core",
                        "created_at_ms": 100,
                        "review_items": [
                            {
                                "stable_recurrence_core_candidate_id": "hd9a.core.manual",
                                "review_disposition": "pending",
                                "transition_support_signature_hash": "sha256:manual",
                            }
                        ],
                    }
                ],
            },
            candidate_pending={"source_set_hash": "", "candidate_count": 0, "candidates": []},
            candidate_status={}, realization_reviews={}, admission_pending={}, admission_status={}, ambient_realization={},
        )
    )
    ambient = build_learning_workflow_projection(
        _wrapped(
            learning_projection={"source_count": 3},
            grounding_reviews={
                "pending_request_count": 1,
                "pending_requests": [
                    {
                        "request_id": "gr2.ambient.request.fixture",
                        "review_source_kind": "ambient_stable_recurrence_pattern",
                        "review_subject_id": "ls4.pattern.ambient",
                        "review_disposition": "pending",
                        "created_at_ms": 200,
                        "review_context": {"transition_support_signature_hash": "sha256:ambient"},
                    }
                ],
            },
            candidate_pending={"source_set_hash": "", "candidate_count": 0, "candidates": []},
            candidate_status={}, realization_reviews={}, admission_pending={}, admission_status={}, ambient_realization={},
        )
    )
    for projection, source_kind in ((manual, "human_demonstration"), (ambient, "ambient_learning")):
        subject = projection["current_subject"]
        assert subject["identity_scope"] == "pre_candidate_review"
        assert subject["source_kind"] == source_kind
        assert subject["current_stage"] == "semantic_grounding"
        assert subject["next_human_action"]["action_id"] == "review_semantic_grounding"
        assert [stage["stage_id"] for stage in subject["stages"]] == [
            "evidence", "semantic_grounding", "realization", "blueprint_review", "verification", "admission"
        ]


class _FakeClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.timeout_s = 0.35

    def request(self, operation: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((operation, dict(payload or {})))
        if not self.responses:
            raise AssertionError(f"unexpected request: {operation}")
        return self.responses.pop(0)


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "reason": "CONTROL_OK", "result": result}


def test_lwx1_desktop_controller_uses_only_existing_readonly_typed_controls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    responses = [
        _ok({"source_count": 0}),
        _ok({"pending_request_count": 0, "pending_requests": []}),
        _ok({"armed_verifications": []}),
        _ok({"source_set_hash": "", "candidate_count": 0, "candidates": []}),
        _ok({"records": []}),
        _ok({"library_membership_install_count": 0}),
        _ok({"source_set_hash": "", "candidate_count": 0, "candidates": []}),
        _ok({"source_set_hash": "", "candidate_count": 0, "candidates": [], "residuals": []}),
    ]
    client = _FakeClient(responses)
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    monkeypatch.setattr(controller, "_client", lambda: client)
    projected = controller.learning_workflow_projection()
    assert projected["subject_count"] == 0
    assert projected["persistent_state_created"] is False
    assert [name for name, _payload in client.calls] == [
        CONTROL_LEARNING_PROJECTION_STATUS,
        CONTROL_GROUNDING_REVIEW_PENDING,
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
        CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
        CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
        CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
        CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    ]
    assert all("submit" not in name and "author" not in name and "arm" not in name for name, _ in client.calls)
