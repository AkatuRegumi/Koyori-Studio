from __future__ import annotations

from pathlib import Path

from tools.learning_workflow_ux_graduation_exam import (
    _workflow_evidence_int,
    _workflow_evidence_summary,
)

ROOT = Path(__file__).resolve().parents[1]


def test_examiner_reads_manual_recurrence_facts_from_lwx1_evidence_summary() -> None:
    projection = {
        "schema": "koyori_learning_workflow_projection_v0_1",
        "automatic_batch_size": 0,
        "source_count": 0,
        "evidence_summary": {
            "automatic_batch_size": 3,
            "source_count": 17,
        },
    }
    assert _workflow_evidence_summary(projection) == {
        "automatic_batch_size": 3,
        "source_count": 17,
    }
    assert _workflow_evidence_int(projection, "automatic_batch_size") == 3
    assert _workflow_evidence_int(projection, "source_count") == 17


def test_examiner_does_not_fall_back_to_wrong_top_level_aggregate_shape() -> None:
    projection = {
        "automatic_batch_size": 9,
        "source_count": 99,
        "evidence_summary": {},
    }
    assert _workflow_evidence_int(projection, "automatic_batch_size") == 0
    assert _workflow_evidence_int(projection, "source_count") == 0


def test_all_manual_ingestion_count_reads_use_the_same_public_evidence_summary_accessor() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    assert 'manual_batch_size = _workflow_evidence_int(baseline_projection, "automatic_batch_size")' in source
    assert 'baseline_manual_source_count = _workflow_evidence_int(baseline_projection, "source_count")' in source
    assert 'int(baseline_projection.get("automatic_batch_size", 0)' not in source
    assert 'int(baseline_projection.get("source_count", 0)' not in source
    assert 'int(projection_after.get("source_count", 0)' not in source
    assert source.count('_workflow_evidence_int(projection_after, "source_count")') >= 2
    assert '_workflow_evidence_int(value, "source_count") >= expected_source_count' in source


def test_hotfix5_changes_examiner_read_contract_only() -> None:
    examiner = (ROOT / "tools" / "learning_workflow_ux_graduation_exam.py").read_text(encoding="utf-8")
    assert "learning_workflow_ux_graduation_exam_v0_" in examiner
    for forbidden in (
        "from automation_studio.runtime_plan.runner import",
        "from automation_studio.canonical_application_run_service import",
        "from automation_studio.input_ownership import",
    ):
        assert forbidden not in examiner
