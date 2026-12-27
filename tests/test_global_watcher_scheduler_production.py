from __future__ import annotations

from automation_studio.blueprint_v2 import make_global_watcher_contract_demo_project
from automation_studio.global_watcher_scheduler import (
    GLOBAL_WATCHER_SCHEDULER_CONTRACT,
    GLOBAL_WATCHER_SHARED_FRAME_CONTRACT,
)
from automation_studio.global_watcher_scheduler_production import (
    run_global_watcher_scheduler_production_matrix,
    validate_global_watcher_scheduler_production,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan


def _project():
    project = make_global_watcher_contract_demo_project()
    project.settings["global_watcher_scheduler_enabled"] = True
    watcher = project.watchers[0]
    watcher.action = "publish_event"
    watcher.stable_hits = 1
    watcher.interval_ms = 50
    watcher.cooldown_ms = 1000
    project.node_map()[watcher.watch_node].params["mock_hit"] = True
    return project


def test_production_matrix_passes_all_scenarios() -> None:
    result = run_global_watcher_scheduler_production_matrix()
    assert result.ok is True
    assert validate_global_watcher_scheduler_production(result) == []
    assert len(result.scenarios) == 10
    assert result.thread_delta == 0


def test_compiler_preserves_project_opt_in_without_default_on() -> None:
    project = make_global_watcher_contract_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    assert plan.meta["global_watcher_scheduler_enabled"] is False
    assert plan.meta["global_watcher_scheduler_default_on"] is False
    assert plan.watchers[0].scheduler_enabled is False

    project.settings["global_watcher_scheduler_enabled"] = True
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    assert plan.meta["global_watcher_scheduler_enabled"] is True
    assert plan.watchers[0].scheduler_enabled is True


def test_runner_requires_project_and_runtime_double_gate() -> None:
    project = make_global_watcher_contract_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    rejected = run_minimal_runtime_plan(
        plan,
        skip_wait=True,
        global_watcher_scheduler_enabled=True,
    )
    assert rejected.ok is False
    assert rejected.error == "GLOBAL_WATCHER_SCHEDULER_PROJECT_SETTING_REQUIRED"
    assert rejected.global_watcher_scheduler["temporary_state_empty"] is True

    project = _project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    closed = run_minimal_runtime_plan(plan, skip_wait=True)
    assert closed.ok is True
    assert closed.global_watcher_scheduler["enabled"] is False
    assert closed.global_watcher_scheduler["trigger_count"] == 0


def test_run_owned_scheduler_publishes_one_fresh_global_event_and_cleans_up() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(_project(), default_registry())
    result = run_minimal_runtime_plan(
        plan,
        skip_wait=True,
        global_watcher_scheduler_enabled=True,
    )
    assert result.ok is True
    snapshot = result.global_watcher_scheduler
    assert snapshot["contract"] == GLOBAL_WATCHER_SCHEDULER_CONTRACT
    assert snapshot["shared_frame_contract"] == GLOBAL_WATCHER_SHARED_FRAME_CONTRACT
    assert snapshot["trigger_count"] == 1
    assert snapshot["background_thread_created"] is False
    assert snapshot["temporary_state_empty"] is True
    assert len(result.detection_events) == 1
    assert len(result.detection_bus_v2_events) == 1
    assert result.detection_bus_v2["claimed_event_count"] == 0
    event = result.detection_events[0]
    assert event["scope"] == "global"
    assert event["matched"] is True
    assert "global_watcher_frame" in event["frame_id"]


def test_invalid_runtime_source_fails_closed_and_cleans_scheduler() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(_project(), default_registry())
    plan.watchers[0].watch_node = "missing"
    result = run_minimal_runtime_plan(
        plan,
        skip_wait=True,
        global_watcher_scheduler_enabled=True,
    )
    assert result.ok is False
    assert result.error.startswith("GLOBAL_WATCHER_SOURCE_NOT_FOUND")
    assert result.global_watcher_scheduler["temporary_state_empty"] is True
