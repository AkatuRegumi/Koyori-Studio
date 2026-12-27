from __future__ import annotations

from automation_studio.blueprint_v2 import (
    BlueprintV2Project,
    make_global_watcher_contract_demo_project,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan


def test_global_watcher_fields_roundtrip_through_blueprint_v2_dict() -> None:
    original = make_global_watcher_contract_demo_project()
    restored = BlueprintV2Project.from_dict(original.to_dict())

    assert restored.watchers[0].to_dict() == original.watchers[0].to_dict()
    assert restored.watchers[0].scope == "global"
    assert restored.watchers[0].interval_ms == 300
    assert restored.watchers[0].stable_hits == 2
    assert restored.watchers[0].startup_policy == "with_run"


def test_compiler_preserves_global_watcher_contract_without_enabling_scheduler() -> None:
    project = make_global_watcher_contract_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())

    assert plan.meta["global_watcher_contract"] == "global_watcher_contract_v0_1"
    assert plan.meta["global_watcher_scheduler_enabled"] is False
    assert len(plan.watchers) == 1
    watcher = plan.watchers[0]
    assert watcher.contract == "global_watcher_contract_v0_1"
    assert watcher.scheduler_enabled is False
    assert watcher.watch_node == "watch_disconnect"
    assert watcher.action == "jump"
    assert watcher.target_node == "recover_log"
    assert watcher.cooldown_ms == 3000


def test_legacy_global_watcher_without_action_keeps_jump_default() -> None:
    project = make_global_watcher_contract_demo_project()
    payload = project.to_dict()
    payload["watchers"][0].pop("action", None)

    restored = BlueprintV2Project.from_dict(payload)

    assert restored.watchers[0].action == "jump"
