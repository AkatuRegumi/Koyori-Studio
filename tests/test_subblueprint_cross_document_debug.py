from __future__ import annotations

import json
from pathlib import Path

from automation_studio.nodes import default_registry
from automation_studio.run_reports import build_failure_report, build_run_summary
from automation_studio.subblueprint_cross_document_debug import (
    SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT,
    render_subblueprint_cross_document_debug,
    run_subblueprint_cross_document_debug_self_test,
    validate_subblueprint_cross_document_debug,
    write_subblueprint_cross_document_debug,
)
from automation_studio.subblueprint_large_dry_run_project_closure import (
    run_subblueprint_large_dry_run_project_closure_self_test,
)


def test_cross_document_debug_self_test_builds_success_and_failure_traces(tmp_path: Path) -> None:
    result = run_subblueprint_cross_document_debug_self_test(tmp_path / "fixture", default_registry())

    assert result.contract == SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT
    assert result.ok is True
    assert result.cross_document_debug_ready is True
    assert validate_subblueprint_cross_document_debug(result) == []
    assert len(result.runs) == 2

    success, failure = result.runs
    assert success.name == "large_success"
    assert success.project_count == 8
    assert len(success.frames) == 7
    assert success.failure_trace == []
    assert success.stack_empty is True

    assert failure.name == "deep_failure"
    assert len(failure.frames) == 4
    assert failure.failure_trace
    assert Path(failure.deepest_failure_target["project_path"]).name == "stage_b.json"
    assert failure.deepest_failure_target["node_id"] == "call_leaf_b2"
    assert failure.stack_empty is True


def test_cross_document_debug_report_roundtrip(tmp_path: Path) -> None:
    result = run_subblueprint_cross_document_debug_self_test(tmp_path / "fixture", default_registry())
    json_path, text_path = write_subblueprint_cross_document_debug(result, tmp_path / "report")

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["cross_document_debug_ready"] is True
    assert payload["run_count"] == 2
    assert payload["runs"][1]["deepest_failure_target"]["node_id"] == "call_leaf_b2"
    assert text_path.read_text(encoding="utf-8") == render_subblueprint_cross_document_debug(result)


def test_runtime_reports_include_attached_cross_document_failure_trace(tmp_path: Path) -> None:
    closure = run_subblueprint_large_dry_run_project_closure_self_test(
        tmp_path / "fixture",
        default_registry(),
    )
    failed = next(item for item in closure.scenarios if item.name == "deep_failure_contained")
    assert failed.runtime is not None
    payload = failed.runtime.subblueprint_cross_document_debug
    assert payload["deepest_failure_target"]["node_id"] == "call_leaf_b2"

    summary = build_run_summary(failed.runtime, project_path=closure.project)
    failure = build_failure_report(failed.runtime, project_path=closure.project, summary=summary)
    assert summary["subblueprint_cross_document_contract"] == SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT
    assert summary["subblueprint_cross_document_failure_count"] > 0
    assert summary["subblueprint_cross_document_deepest_failure"]["node_id"] == "call_leaf_b2"
    assert failure["subblueprint_deepest_failure_target"]["node_id"] == "call_leaf_b2"
    assert failure["subblueprint_failure_trace"]
