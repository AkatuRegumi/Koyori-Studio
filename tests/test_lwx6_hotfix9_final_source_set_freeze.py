from __future__ import annotations

from pathlib import Path

from automation_studio.resident_learned_capability_lifecycle import (
    STAGE_HD10A,
    ResidentLearnedCapabilityLifecycleService,
)
from tests.test_al2_ambient_realization_bridge import _AmbientReceiptSource
from tests.test_hd12a_resident_learned_capability_lifecycle import _Clock, _build_three_completed_sources
from tests.test_hd9c_supervised_typed_semantic_transition_proposal import _ambient_receipt

ROOT = Path(__file__).resolve().parents[1]


def test_real_source_set_extension_changes_manual_candidate_identity_before_authoring(tmp_path: Path) -> None:
    """Prove why LWX6 must finish evidence collection before HD10C/DR3/DR4."""

    manual = _build_three_completed_sources(tmp_path)
    manual_only = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "manual-only-lifecycle",
        grounding_review_ingress=manual,
        now_ms=_Clock(100_000),
    )
    manual_result = manual_only.process_pending_once()
    manual_hd10a = manual_only.projection(STAGE_HD10A)
    manual_candidates = list(manual_hd10a.get("capability_candidate_proposals", []) or [])
    assert len(manual_candidates) == 1
    manual_proposal_id = str(manual_candidates[0]["capability_candidate_proposal_id"])

    ambient = _AmbientReceiptSource([_ambient_receipt(suffix="hotfix9-source-set-freeze")])
    mixed = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "mixed-lifecycle",
        grounding_review_ingress=manual,
        ambient_grounding_review_bridge=ambient,  # type: ignore[arg-type]
        now_ms=_Clock(200_000),
    )
    mixed_result = mixed.process_pending_once()
    mixed_hd10a = mixed.projection(STAGE_HD10A)
    mixed_candidates = list(mixed_hd10a.get("capability_candidate_proposals", []) or [])

    assert manual_result["source_set_hash"] != mixed_result["source_set_hash"]
    assert len(mixed_candidates) == 2
    assert manual_proposal_id not in {
        str(item.get("capability_candidate_proposal_id", "") or "") for item in mixed_candidates
    }
    assert {
        tuple(sorted({
            str(subject.get("source_kind", "") or "")
            for subject in list(item.get("supporting_grounded_source_subjects", []) or [])
        }))
        for item in mixed_candidates
    } == {
        ("ambient_gr2_supervised_semantic_grounding",),
        ("manual_hd9b_supervised_semantic_grounding",),
    }


class _MutableAmbientReceiptSource:
    def __init__(self) -> None:
        self.revision = 0
        self.receipts: list[dict] = []

    def status(self) -> dict:
        return {"revision": self.revision}

    def completed_receipts(self, *, limit: int) -> dict:
        values = list(self.receipts[:limit])
        return {
            "completed_receipts": values,
            "completed_receipt_count": len(self.receipts),
            "returned_receipt_count": len(values),
        }

    def install(self, receipt: dict) -> None:
        self.receipts = [receipt]
        self.revision += 1


def test_same_lifecycle_replaces_latest_candidate_snapshot_when_ambient_evidence_extends_source_set(tmp_path: Path) -> None:
    from automation_studio.resident_learned_capability_grounding_verification import (
        ResidentLearnedCapabilityGroundingVerificationService,
    )

    manual = _build_three_completed_sources(tmp_path)
    ambient = _MutableAmbientReceiptSource()
    lifecycle = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "evolving-lifecycle",
        grounding_review_ingress=manual,
        ambient_grounding_review_bridge=ambient,  # type: ignore[arg-type]
        now_ms=_Clock(300_000),
    )
    first = lifecycle.process_pending_once()
    first_hd10a = lifecycle.projection(STAGE_HD10A)
    first_proposal = str(first_hd10a["capability_candidate_proposals"][0]["capability_candidate_proposal_id"])

    ambient.install(_ambient_receipt(suffix="hotfix9-evolving-source-set"))
    second = lifecycle.process_pending_once()
    assert second["source_set_hash"] != first["source_set_hash"]

    service = ResidentLearnedCapabilityGroundingVerificationService(
        tmp_path / "evolving-hd12b",
        learned_capability_lifecycle=lifecycle,
        now_ms=_Clock(310_000),
        monotonic_ms=_Clock(320_000),
    )
    pending = service.pending_grounding()
    assert pending["source_set_hash"] == second["source_set_hash"]
    assert pending["candidate_count"] == 2
    assert first_proposal not in {
        str(item.get("source_capability_candidate_proposal_id", "") or "")
        for item in pending["candidates"]
    }
    assert {
        tuple(item.get("supporting_grounded_source_kinds", []) or [])
        for item in pending["candidates"]
    } == {
        ("ambient_gr2_supervised_semantic_grounding",),
        ("manual_hd9b_supervised_semantic_grounding",),
    }


def test_source_set_hazard_contract_survives_acceptance_deduplication_without_living_doc_truth() -> None:
    resident = (ROOT / "automation_studio" / "resident_learned_capability_grounding_verification.py").read_text(encoding="utf-8")
    workflow = (ROOT / "automation_studio" / "learning_workflow_projection.py").read_text(encoding="utf-8")
    examiner = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    assert '"source_set_hash": resolved' in resident
    assert '"supporting_grounded_source_kinds": supporting_source_kinds' in resident
    assert 'candidate.get("supporting_grounded_source_kinds", [])' in workflow
    # The active LWX6 examiner deliberately inherits the already-sealed Ambient
    # component instead of forcing a mixed final source set during graduation.
    assert "LWX6_FINAL_STABLE_SOURCE_SET_TWO_CANDIDATES_NOT_OBSERVED" not in examiner
    assert '"live_ambient_regraduation_performed": False' in examiner


def test_hotfix9_upstream_candidate_provenance_contract_survives_forward() -> None:
    workflow = (ROOT / "automation_studio" / "learning_workflow_projection.py").read_text(encoding="utf-8")
    assert 'candidate.get("supporting_grounded_source_kinds", [])' in workflow
    assert 'raw_source_kinds == ["manual_hd9b_supervised_semantic_grounding"]' in workflow
    assert 'raw_source_kinds == ["ambient_gr2_supervised_semantic_grounding"]' in workflow
