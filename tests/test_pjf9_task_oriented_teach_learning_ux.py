from __future__ import annotations

import ast
from pathlib import Path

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
    ROUTE_LEARNING,
    ROUTE_PROJECT_REPAIR,
    ROUTE_START_RESIDENT,
    ROUTE_TRAINING_MODELS,
    ROUTE_WINDOW_TARGET,
    TASK_ACTION,
    TASK_BLOCKED,
    TASK_CONTINUE,
    TASK_CONTINUE_AVAILABLE,
    TASK_EMPTY,
    TASK_NEEDS_SETUP,
    TASK_READY,
    TASK_RECOGNIZE,
    build_task_oriented_teach_guide,
    task_guide_authority_facts,
)


def _role(
    role: str,
    *,
    configured: bool = False,
    status: str = "UNSET",
    path: str = "",
    kind: str = "",
    stable_identity_type: str = "",
) -> KoyoriProjectWorkbenchRole:
    return KoyoriProjectWorkbenchRole(
        role=role,
        configured=configured,
        asset_id=(f"asset.{role}" if configured else ""),
        asset_kind=kind,
        status=status,
        resolved_path=path,
        authority=("fixture_authority" if configured else ""),
        stable_identity_type=stable_identity_type,
    )


def _context(
    *,
    dataset: KoyoriProjectWorkbenchRole | None = None,
    model: KoyoriProjectWorkbenchRole | None = None,
    observation: KoyoriProjectWorkbenchRole | None = None,
    window_target: KoyoriProjectWorkbenchRole | None = None,
    gameplay: KoyoriProjectWorkbenchRole | None = None,
) -> KoyoriProjectWorkbenchContext:
    return KoyoriProjectWorkbenchContext(
        project_id="kproj_" + "9" * 32,
        project_root="/fixture/project",
        manifest_path="/fixture/project/koyori.project.json",
        context_revision=7,
        roles={
            ROLE_TRAINING_DATASET: dataset or _role(ROLE_TRAINING_DATASET),
            ROLE_MODEL_RESOURCE: model or _role(ROLE_MODEL_RESOURCE),
            ROLE_OBSERVATION_BLUEPRINT: observation
            or _role(ROLE_OBSERVATION_BLUEPRINT),
            ROLE_WINDOW_TARGET: window_target or _role(ROLE_WINDOW_TARGET),
            ROLE_GAMEPLAY_BLUEPRINT: gameplay or _role(ROLE_GAMEPLAY_BLUEPRINT),
        },
    )


def _resolved(role: str, *, kind: str = "saved_blueprint") -> KoyoriProjectWorkbenchRole:
    return _role(
        role,
        configured=True,
        status="RESOLVED",
        path=f"/fixture/project/{role}",
        kind=kind,
        stable_identity_type=(
            "model_resource" if role == ROLE_MODEL_RESOURCE else ""
        ),
    )


def _active_learning_projection() -> dict:
    return {
        "subjects": [
            {
                "workflow_subject_id": "workflow.demo.attack",
                "workflow_state": "ACTIVE",
                "source_kind": "human_demonstration",
                "current_stage": "semantic_grounding",
                "semantic_identity": {
                    "intent_family": "attack",
                    "environment_contract_id": "game.fixture",
                    "before_human_literal": "enemy alive",
                    "after_human_literal": "enemy hp lower",
                },
                "stages": [
                    {
                        "stage_id": "evidence",
                        "status": "COMPLETE",
                        "summary": "Evidence ready.",
                        "human_authority_required": False,
                    },
                    {
                        "stage_id": "semantic_grounding",
                        "status": "PENDING_HUMAN",
                        "summary": "Needs semantic review.",
                        "human_authority_required": True,
                    },
                ],
                "next_human_action": {
                    "action_id": "ground_candidate_semantics",
                    "authority_kind": "human_judgment",
                    "summary": "Confirm the candidate meaning.",
                },
                "mechanical_steps_before_human_action": [],
                "blocking_reasons": [],
            }
        ],
        "evidence_summary": {
            "source_count": 3,
            "pending_grounding_review_count": 0,
            "candidate_count": 1,
        },
        "facet_health": {},
    }


def test_pjf9_recognition_starts_from_dataset_when_project_is_empty() -> None:
    guide = build_task_oriented_teach_guide(_context())
    task = guide.task(TASK_RECOGNIZE)

    assert task.status == TASK_NEEDS_SETUP
    assert task.next_route == ROUTE_TRAINING_MODELS
    assert task.next_label == "收集 / 导入训练素材"
    assert task.details["next_requirement"] == ROLE_TRAINING_DATASET


def test_pjf9_recognition_reuses_dataset_and_advances_to_model() -> None:
    guide = build_task_oriented_teach_guide(
        _context(
            dataset=_resolved(
                ROLE_TRAINING_DATASET,
                kind="annotation_project",
            )
        )
    )
    task = guide.task(TASK_RECOGNIZE)

    assert task.status == TASK_NEEDS_SETUP
    assert task.next_route == ROUTE_TRAINING_MODELS
    assert task.details["next_requirement"] == ROLE_MODEL_RESOURCE
    assert "不需要重新选择 Dataset" in task.summary


def test_pjf9_recognition_advances_to_observation_window_then_real_scene_verification() -> None:
    dataset = _resolved(ROLE_TRAINING_DATASET, kind="annotation_project")
    model = _resolved(ROLE_MODEL_RESOURCE, kind="saved_blueprint")

    deploy = build_task_oriented_teach_guide(
        _context(dataset=dataset, model=model)
    ).task(TASK_RECOGNIZE)
    assert deploy.status == TASK_NEEDS_SETUP
    assert deploy.details["next_requirement"] == ROLE_OBSERVATION_BLUEPRINT
    assert deploy.next_route == ROUTE_TRAINING_MODELS

    choose_window = build_task_oriented_teach_guide(
        _context(
            dataset=dataset,
            model=model,
            observation=_resolved(ROLE_OBSERVATION_BLUEPRINT),
        )
    ).task(TASK_RECOGNIZE)
    assert choose_window.status == TASK_NEEDS_SETUP
    assert choose_window.details["next_requirement"] == ROLE_WINDOW_TARGET
    assert choose_window.next_route == ROUTE_WINDOW_TARGET
    assert choose_window.next_label == "选择游戏窗口"
    assert "真实画面验证" in choose_window.summary

    ready = build_task_oriented_teach_guide(
        _context(
            dataset=dataset,
            model=model,
            observation=_resolved(ROLE_OBSERVATION_BLUEPRINT),
            window_target=_resolved(
                ROLE_WINDOW_TARGET,
                kind="product_window_target",
            ),
        )
    ).task(TASK_RECOGNIZE)
    assert ready.status == TASK_READY
    assert ready.next_route == ROUTE_GAMEPLAY
    assert ready.next_label == "去真实画面验证识别"


def test_pjf9_generic_model_reference_is_not_mislabeled_as_reviewed_model() -> None:
    task = build_task_oriented_teach_guide(
        _context(
            dataset=_resolved(
                ROLE_TRAINING_DATASET,
                kind="annotation_project",
            ),
            model=_role(
                ROLE_MODEL_RESOURCE,
                configured=True,
                status="RESOLVED",
                path="/fixture/project/model.blueprint_v2.json",
                kind="saved_blueprint",
                stable_identity_type="blueprint_project_uid",
            ),
        )
    ).task(TASK_RECOGNIZE)

    assert task.status == TASK_NEEDS_SETUP
    assert task.next_route == ROUTE_TRAINING_MODELS
    assert task.details["next_requirement"] == ROLE_MODEL_RESOURCE
    assert "不能确认它来自已审核 ModelResource" in task.summary


def test_pjf9_configured_broken_recognition_asset_never_falls_back() -> None:
    broken = _role(
        ROLE_MODEL_RESOURCE,
        configured=True,
        status="MISSING",
        kind="saved_blueprint",
    )
    task = build_task_oriented_teach_guide(
        _context(
            dataset=_resolved(
                ROLE_TRAINING_DATASET,
                kind="annotation_project",
            ),
            model=broken,
        )
    ).task(TASK_RECOGNIZE)

    assert task.status == TASK_BLOCKED
    assert task.next_route == ROUTE_PROJECT_REPAIR
    assert task.actionable is False
    assert task.details["blocked_role"] == ROLE_MODEL_RESOURCE
    assert "不要在其他工作台重新选一个替代品" in task.summary


def test_pjf9_teach_action_routes_to_recognition_when_observation_missing() -> None:
    task = build_task_oriented_teach_guide(
        _context(
            window_target=_resolved(
                ROLE_WINDOW_TARGET,
                kind="product_window_target",
            )
        )
    ).task(TASK_ACTION)

    assert task.status == TASK_NEEDS_SETUP
    assert task.next_route == ROUTE_TRAINING_MODELS
    assert task.next_label == "先建立识别能力"


def test_pjf9_teach_action_routes_to_window_binding_then_gameplay() -> None:
    observation = _resolved(ROLE_OBSERVATION_BLUEPRINT)

    target_missing = build_task_oriented_teach_guide(
        _context(observation=observation)
    ).task(TASK_ACTION)
    assert target_missing.status == TASK_NEEDS_SETUP
    assert target_missing.next_route == ROUTE_WINDOW_TARGET
    assert target_missing.next_label == "选择游戏窗口"

    ready = build_task_oriented_teach_guide(
        _context(
            observation=observation,
            window_target=_resolved(
                ROLE_WINDOW_TARGET,
                kind="product_window_target",
            ),
        )
    ).task(TASK_ACTION)
    assert ready.status == TASK_READY
    assert ready.next_route == ROUTE_GAMEPLAY
    assert ready.next_label == "开始教一个动作"


def test_pjf9_existing_learning_workflow_is_resumed_before_new_action_teaching() -> None:
    guide = build_task_oriented_teach_guide(
        _context(
            observation=_resolved(ROLE_OBSERVATION_BLUEPRINT),
            window_target=_resolved(
                ROLE_WINDOW_TARGET,
                kind="product_window_target",
            ),
        ),
        learning_projection=_active_learning_projection(),
    )

    action = guide.task(TASK_ACTION)
    resume = guide.task(TASK_CONTINUE)

    assert action.status == TASK_CONTINUE_AVAILABLE
    assert action.next_route == ROUTE_LEARNING
    assert "优先继续现有能力" in action.summary

    assert resume.status == TASK_CONTINUE_AVAILABLE
    assert resume.next_route == ROUTE_LEARNING
    assert resume.details["workflow_subject_id"] == "workflow.demo.attack"
    assert resume.details["current_stage"] == "semantic_grounding"


def test_pjf9_continue_learning_never_guesses_when_resident_is_offline() -> None:
    task = build_task_oriented_teach_guide(
        _context(),
        resident_connected=False,
    ).task(TASK_CONTINUE)

    assert task.status == TASK_NEEDS_SETUP
    assert task.next_route == ROUTE_START_RESIDENT
    assert task.next_label == "启动 Resident"
    assert "不会因为离线就猜测" in task.summary


def test_pjf9_continue_learning_distinguishes_read_failure_from_empty_workflow() -> None:
    failed = build_task_oriented_teach_guide(
        _context(),
        learning_read_error="TimeoutError: resident read timed out",
    ).task(TASK_CONTINUE)
    assert failed.status == TASK_BLOCKED
    assert failed.next_route == ROUTE_LEARNING
    assert "不会把读取失败解释成“没有未完成任务”" in failed.summary

    empty = build_task_oriented_teach_guide(
        _context(),
        learning_projection={
            "subjects": [],
            "evidence_summary": {},
            "facet_health": {},
        },
    ).task(TASK_CONTINUE)
    assert empty.status == TASK_EMPTY
    assert empty.next_route == ROUTE_LEARNING


def test_pjf9_real_home_exposes_one_guided_teach_entry_and_existing_routes() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "koyori_desktop_shell.py"
    ).read_text(encoding="utf-8")

    assert 'QPushButton("我想教 Koyori…", home_frame)' in source
    assert 'dialog.setWindowTitle("コヨリ · 你想教我什么？")' in source
    assert '"用模型识别目标"' in source
    assert '"学会一个动作"' in source
    assert '"继续学习"' in source
    assert "load_task_oriented_teach_guide(" in source
    assert "controller.learning_workflow_projection()" in source

    # Guide navigation delegates to the already-existing product surfaces.
    assert "self.open_training_models_control_center" in source
    assert "self.open_gameplay_trial_workbench" in source
    assert "self.bind_project_window_target_for_guide" in source
    assert "adopt_window_target_profile(" in source
    assert "self.open_learning_control_center" in source
    assert "controller.ensure_resident_running" in source


def test_pjf9_guided_training_focus_and_project_bookkeeping_are_real_product_wiring() -> None:
    root = Path(__file__).resolve().parents[1]
    training_source = (
        root / "automation_studio" / "training_models_product_surface.py"
    ).read_text(encoding="utf-8")
    shell_source = (
        root / "automation_studio" / "koyori_desktop_shell.py"
    ).read_text(encoding="utf-8")

    assert "initial_guide_step" in training_source
    assert "tabs.setCurrentWidget(project_page)" in training_source
    assert "tabs.setCurrentWidget(train_page)" in training_source
    assert "tabs.setCurrentWidget(vision_page)" in training_source
    assert "adopt_annotation_project(" in training_source
    assert "adopt_approved_model_resource_blueprint(" in training_source
    assert "adopt_observation_blueprint(" in training_source
    assert 'QPushButton("设为项目默认识别模型", jobs_page)' in training_source
    assert '"设为当前项目识别配置"' in training_source
    assert "replace_selection=True" in training_source
    assert "模型已批准，但未能登记到项目" in training_source
    assert "加载已获批准，但未能登记到项目" in training_source
    assert 'project_asset_root / "Assets" / "Datasets"' in training_source
    assert 'project_root / "Assets" / "TrainingJobs"' in training_source
    assert "initial_guide_step=guide_step" in shell_source
    assert "bind_project_window_target_for_guide" in shell_source
    assert "窗口绑定本身已经完成，但 Project Context 没有更新" in shell_source


def test_pjf9_task_guide_authority_is_read_only_navigation_only() -> None:
    assert task_guide_authority_facts() == {
        "data_only": True,
        "task_guidance_projection_authority": True,
        "project_context_mutation_authority": False,
        "learning_workflow_mutation_authority": False,
        "training_authority": False,
        "review_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }

    source_path = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "koyori_task_guide.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    assert {
        name for name in imported if name.startswith("automation_studio.")
    } == {
        "automation_studio.koyori_project_context",
        "automation_studio.koyori_project_workbench_context",
        "automation_studio.learning_workflow_ui_model",
    }

    source = source_path.read_text(encoding="utf-8")
    for forbidden in (
        "RuntimePlanRunner(",
        "InputService(",
        "CaptureService(",
        "ReviewedLearnedCapabilityAdmissionService(",
        "submit_saved_blueprint(",
        "prepare_learning_workflow_mechanical_step(",
    ):
        assert forbidden not in source
