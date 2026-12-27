from __future__ import annotations

from automation_studio.koyori_project_context import (
    ROLE_GAMEPLAY_BLUEPRINT,
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    ROLE_WINDOW_TARGET,
)
from automation_studio.koyori_project_workbench_context import (
    KoyoriProjectWorkbenchContext,
    KoyoriProjectWorkbenchRole,
)
from automation_studio.koyori_task_guide import (
    ROUTE_GAMEPLAY,
    ROUTE_WINDOW_TARGET,
    TASK_NEEDS_SETUP,
    TASK_READY,
    TASK_RECOGNIZE,
    build_task_oriented_teach_guide,
)
from automation_studio.gameplay_guided_progression import (
    ACTION_RETURN_PROJECT_GUIDE,
    build_gameplay_guided_progression,
)


def _role(role: str, *, configured: bool, kind: str = "saved_blueprint") -> KoyoriProjectWorkbenchRole:
    return KoyoriProjectWorkbenchRole(
        role=role,
        configured=configured,
        asset_id=(f"asset.{role}" if configured else ""),
        asset_kind=(kind if configured else ""),
        status=("RESOLVED" if configured else "UNSET"),
        resolved_path=(f"/project/{role}" if configured else ""),
        authority=("fixture" if configured else ""),
        stable_identity_type=("model_resource" if role == ROLE_MODEL_RESOURCE and configured else ""),
    )


def _context(*, with_window: bool) -> KoyoriProjectWorkbenchContext:
    return KoyoriProjectWorkbenchContext(
        project_id="kproj_" + "3" * 32,
        project_root="/project",
        manifest_path="/project/koyori.project.json",
        context_revision=12,
        roles={
            ROLE_TRAINING_DATASET: _role(ROLE_TRAINING_DATASET, configured=True, kind="annotation_project"),
            ROLE_MODEL_RESOURCE: _role(ROLE_MODEL_RESOURCE, configured=True),
            ROLE_OBSERVATION_BLUEPRINT: _role(ROLE_OBSERVATION_BLUEPRINT, configured=True),
            ROLE_WINDOW_TARGET: _role(ROLE_WINDOW_TARGET, configured=with_window, kind="product_window_target"),
            ROLE_GAMEPLAY_BLUEPRINT: _role(ROLE_GAMEPLAY_BLUEPRINT, configured=False),
        },
    )


def test_recognition_guide_never_routes_to_gameplay_before_project_window_target_exists() -> None:
    missing = build_task_oriented_teach_guide(_context(with_window=False)).task(TASK_RECOGNIZE)
    assert missing.status == TASK_NEEDS_SETUP
    assert missing.next_route == ROUTE_WINDOW_TARGET
    assert missing.details["next_requirement"] == ROLE_WINDOW_TARGET

    ready = build_task_oriented_teach_guide(_context(with_window=True)).task(TASK_RECOGNIZE)
    assert ready.status == TASK_READY
    assert ready.next_route == ROUTE_GAMEPLAY


def test_inner_gameplay_names_only_the_actual_missing_project_prerequisite() -> None:
    projection = build_gameplay_guided_progression(
        project_context={
            "observation_blueprint_configured": True,
            "observation_blueprint_status": "RESOLVED",
            "observation_blueprint_path": "/project/observation",
            "window_target_configured": False,
            "window_target_status": "UNSET",
            "window_target_profile_id": "",
        },
        runtime_facts={
            "target": {"status": "BOUND_RESOLVED", "profile_id": "runtime.bound"},
            "observation": {"scene_state": {}},
            "environment": {
                "configured_mode": "ON_DEMAND",
                "source_blueprint_path": "/project/observation",
                "observation_count": 1,
            },
            "session": {"state": "IDLE", "terminal": False},
        },
        body_vocabulary={},
        installed_capabilities={},
        verified_skill_status={},
        selected_pp1={},
        goal_drafts=(),
        last_preflight={},
    )
    assert projection["next_action"]["action_id"] == ACTION_RETURN_PROJECT_GUIDE
    assert "项目窗口" in projection["next_action"]["summary"]
    assert "观察配置" not in projection["next_action"]["summary"]
