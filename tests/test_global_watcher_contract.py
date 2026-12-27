from __future__ import annotations

from copy import deepcopy

from automation_studio.blueprint_v2 import make_global_watcher_contract_demo_project
from automation_studio.global_watcher_contract import (
    GLOBAL_WATCHER_CONTRACT,
    WATCHER_SERVICE_PLAN_CONTRACT,
    build_watcher_service_plan,
    validate_global_watcher_definitions,
)
from automation_studio.nodes import default_registry


def test_global_watcher_contract_demo_is_valid_and_scheduler_defaults_disabled() -> None:
    project = make_global_watcher_contract_demo_project()
    registry = default_registry()

    report = validate_global_watcher_definitions(project, registry)
    plan = build_watcher_service_plan(project, registry)

    assert GLOBAL_WATCHER_CONTRACT == "global_watcher_contract_v0_1"
    assert WATCHER_SERVICE_PLAN_CONTRACT == "watcher_service_plan_v0_1"
    assert report.ok is True
    assert report.issues == []
    assert plan.scheduler_enabled is False
    assert plan.scheduler_status == "disabled_by_project"
    assert plan.enabled_count == 1
    assert plan.valid_count == 1
    assert plan.entries[0].watch_spec == "watcher.template_match"


def test_global_watcher_source_must_be_a_watcher_node() -> None:
    project = make_global_watcher_contract_demo_project()
    project.watchers[0].watch_node = "recover_log"

    report = validate_global_watcher_definitions(project, default_registry())

    assert report.ok is False
    assert "GLOBAL_WATCHER_SOURCE_NOT_WATCHER" in {issue.code for issue in report.errors}


def test_global_watcher_jump_requires_existing_target() -> None:
    project = make_global_watcher_contract_demo_project()
    project.watchers[0].target_node = ""

    report = validate_global_watcher_definitions(project, default_registry())

    assert report.ok is False
    assert "GLOBAL_WATCHER_TARGET_REQUIRED" in {issue.code for issue in report.errors}


def test_global_watcher_duplicate_ids_are_rejected() -> None:
    project = make_global_watcher_contract_demo_project()
    duplicate = deepcopy(project.watchers[0])
    duplicate.name = "重复定义"
    project.watchers.append(duplicate)

    report = validate_global_watcher_definitions(project, default_registry())

    assert report.ok is False
    assert "GLOBAL_WATCHER_ID_DUPLICATE" in {issue.code for issue in report.errors}
