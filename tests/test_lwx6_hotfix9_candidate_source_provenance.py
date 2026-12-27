from __future__ import annotations

from pathlib import Path

from automation_studio.learning_workflow_projection import (
    SOURCE_AMBIENT,
    SOURCE_HUMAN,
    SOURCE_UNKNOWN,
    build_learning_workflow_projection,
)
from tests.test_hd12b_resident_learned_capability_grounding_verification import _service


def _facets(candidate_pending: dict) -> dict:
    return {
        "learning_projection": {"ok": True, "result": {"source_count": 9}},
        "grounding_reviews": {"ok": True, "result": {"pending_request_count": 0, "pending_requests": []}},
        "candidate_pending": {"ok": True, "result": candidate_pending},
        "candidate_status": {"ok": True, "result": {}},
        "realization_reviews": {"ok": True, "result": {"records": []}},
        "admission_pending": {"ok": True, "result": {"candidates": []}},
        "admission_status": {"ok": True, "result": {"library_membership_install_count": 0}},
        "ambient_realization": {"ok": True, "result": {"candidates": [], "residuals": []}},
    }


def _candidate_with_source_kinds(kinds: list[str], *, label: str) -> dict:
    return {
        "source_capability_candidate_admission_assessment_id": "hd10b.assessment.fixture",
        "source_capability_candidate_proposal_id": "hd10a.proposal.fixture",
        "candidate_precondition_normalized_human_literal": "off",
        "candidate_post_effect_normalized_human_literal": "on",
        "human_semantic_labels": [label],
        "supporting_grounded_source_kinds": kinds,
        "supporting_grounded_source_subject_count": 3,
        "hd10c_grounded": False,
        "hd10c_resolution_id": "",
        "hd10c_blocking_requirement_ids": [],
    }


def test_real_hd10a_pending_projection_exposes_manual_source_provenance_before_hd10c(tmp_path: Path) -> None:
    service, source_set_hash, _source, _lifecycle, _clock = _service(tmp_path, tag="hotfix9-manual-provenance")
    pending = service.pending_grounding(source_set_hash=source_set_hash)
    assert pending["candidate_count"] == 1
    candidate = pending["candidates"][0]
    assert candidate["hd10c_grounded"] is False
    assert candidate["supporting_grounded_source_kinds"] == [
        "manual_hd9b_supervised_semantic_grounding"
    ]
    assert candidate["supporting_grounded_source_subject_count"] == 3

    workflow = build_learning_workflow_projection(_facets(pending))
    assert workflow["subject_count"] == 1
    subject = workflow["current_subject"]
    assert subject["identity_scope"] == "candidate_workflow"
    assert subject["source_kind"] == SOURCE_HUMAN
    assert subject["current_stage"] == "semantic_grounding"
    assert subject["next_human_action"]["action_id"] == "ground_candidate_semantics"


def test_pre_hd10c_pure_ambient_candidate_is_classified_from_upstream_provenance() -> None:
    pending = {
        "source_set_hash": "sha256:ambient",
        "candidate_count": 1,
        "candidates": [
            _candidate_with_source_kinds(
                ["ambient_gr2_supervised_semantic_grounding"],
                label="lwx_acceptance_activate_beacon",
            )
        ],
    }
    workflow = build_learning_workflow_projection(_facets(pending))
    subject = workflow["current_subject"]
    assert subject["source_kind"] == SOURCE_AMBIENT
    assert subject["semantic_identity"]["intent_family"] == "lwx_acceptance_activate_beacon"
    assert subject["current_stage"] == "semantic_grounding"


def test_mixed_source_candidate_remains_unknown_instead_of_guessing_manual_or_ambient() -> None:
    pending = {
        "source_set_hash": "sha256:mixed",
        "candidate_count": 1,
        "candidates": [
            _candidate_with_source_kinds(
                [
                    "manual_hd9b_supervised_semantic_grounding",
                    "ambient_gr2_supervised_semantic_grounding",
                ],
                label="mixed",
            )
        ],
    }
    workflow = build_learning_workflow_projection(_facets(pending))
    assert workflow["current_subject"]["source_kind"] == SOURCE_UNKNOWN


def test_legacy_downstream_source_classification_fallback_remains_available() -> None:
    candidate = _candidate_with_source_kinds([], label="open_panel")
    candidate["hd10c_grounded"] = True
    candidate["hd10c_resolution_id"] = "hd10c.resolution.legacy"
    pending = {
        "source_set_hash": "sha256:legacy",
        "candidate_count": 1,
        "candidates": [candidate],
    }
    facets = _facets(pending)
    facets["ambient_realization"] = {
        "ok": True,
        "result": {
            "candidates": [],
            "residuals": [
                {
                    "resolution_id": "hd10c.resolution.legacy",
                    "reason": "AL2_AMBIENT_REALIZATION_SOURCE_KIND_NOT_PURE_AMBIENT",
                }
            ],
        },
    }
    workflow = build_learning_workflow_projection(facets)
    assert workflow["current_subject"]["source_kind"] == SOURCE_HUMAN


def test_final_mixed_source_set_exposes_independent_manual_and_ambient_candidates_before_hd10c(tmp_path: Path) -> None:
    from tests.test_hd12a_resident_learned_capability_lifecycle import _build_three_completed_sources, _Clock
    from tests.test_al2_ambient_realization_bridge import _AmbientReceiptSource, _ambient_receipt
    from automation_studio.resident_learned_capability_lifecycle import ResidentLearnedCapabilityLifecycleService
    from automation_studio.resident_learned_capability_grounding_verification import (
        ResidentLearnedCapabilityGroundingVerificationService,
    )

    manual = _build_three_completed_sources(tmp_path)
    ambient = _AmbientReceiptSource([_ambient_receipt(suffix="hotfix9-mixed")])
    lifecycle = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "mixed-lifecycle",
        grounding_review_ingress=manual,
        ambient_grounding_review_bridge=ambient,  # type: ignore[arg-type]
        now_ms=_Clock(900_000),
    )
    result = lifecycle.process_pending_once()
    assert result["hd10a_capability_candidate_proposal_count"] == 2

    service = ResidentLearnedCapabilityGroundingVerificationService(
        tmp_path / "mixed-hd12b",
        learned_capability_lifecycle=lifecycle,
        now_ms=_Clock(910_000),
        monotonic_ms=_Clock(920_000),
    )
    pending = service.pending_grounding()
    assert pending["candidate_count"] == 2
    workflow = build_learning_workflow_projection(_facets(pending))
    kinds = {item["source_kind"] for item in workflow["subjects"]}
    assert kinds == {SOURCE_HUMAN, SOURCE_AMBIENT}
    assert {item["current_stage"] for item in workflow["subjects"]} == {"semantic_grounding"}
