from __future__ import annotations

from automation_studio.ui_qt.runtime_debug_information_architecture import (
    RUNTIME_DEBUG_INFORMATION_ARCHITECTURE_CONTRACT,
    RuntimeInformationSurface,
    section_owner,
    sections_for,
    validate_information_architecture,
)


def test_runtime_debug_information_architecture_contract_is_complete() -> None:
    assert RUNTIME_DEBUG_INFORMATION_ARCHITECTURE_CONTRACT == "runtime_debug_information_architecture_v0_1"
    ok, errors = validate_information_architecture()
    assert ok is True
    assert errors == ()


def test_run_monitor_debug_center_and_project_diagnostics_have_distinct_ownership() -> None:
    assert [item.section_id for item in sections_for(RuntimeInformationSurface.RUN_MONITOR)] == ["run_state"]
    assert {item.section_id for item in sections_for("debug_center")} == {
        "overview",
        "timeline",
        "recognition",
        "event_state",
        "routing",
        "input",
        "errors",
    }
    assert {item.section_id for item in sections_for("project_diagnostics")} == {
        "validation",
        "compile",
        "runtime_plan",
        "self_check",
        "artifacts",
        "resource_audit",
        "project_bundle",
        "worker_eligibility",
    }
    assert section_owner("routing") is RuntimeInformationSurface.DEBUG_CENTER
    assert section_owner("runtime_plan") is RuntimeInformationSurface.PROJECT_DIAGNOSTICS
