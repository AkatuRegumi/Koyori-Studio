from __future__ import annotations

"""PJF9 task-oriented Teach / Learning guide.

This module is a read-only consumer projection over the sealed Project Context
(PJF5/PJF6) and the existing LWX learning workflow projection.  It answers one
consumer question: "I want to do X; what is the next existing product step?"

It never creates Dataset/Model/Observer/Blueprint truth, never executes a
workflow step, never authorizes real input, and never admits a learned
capability.  Routes are UI navigation hints to existing product surfaces only.
"""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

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
    WORKBENCH_CONTEXT_UNSET,
    load_koyori_project_workbench_context,
)
from automation_studio.learning_workflow_ui_model import (
    build_learning_workflow_ui_model,
)


TASK_GUIDE_SCHEMA = "koyori_task_oriented_teach_guide_v0_1"
TASK_GUIDE_CONTRACT = (
    "readonly_consumer_intent_to_existing_product_route_projection_over_project_"
    "context_and_lwx_truth_no_second_workflow_no_mutation_no_auto_training_no_auto_"
    "review_no_auto_run_no_auto_input_no_auto_admission_no_backend_select_v0_1"
)

TASK_RECOGNIZE = "teach_recognition"
TASK_ACTION = "teach_action"
TASK_CONTINUE = "continue_learning"

TASK_READY = "READY"
TASK_NEEDS_SETUP = "NEEDS_SETUP"
TASK_CONTINUE_AVAILABLE = "CONTINUE_AVAILABLE"
TASK_EMPTY = "EMPTY"
TASK_BLOCKED = "BLOCKED"

ROUTE_TRAINING_MODELS = "training_models"
ROUTE_GAMEPLAY = "gameplay_trial"
ROUTE_WINDOW_TARGET = "window_target"
ROUTE_LEARNING = "learning_control_center"
ROUTE_START_RESIDENT = "start_resident"
ROUTE_PROJECT_REPAIR = "project_repair"
ROUTE_NONE = "none"


@dataclass(frozen=True, slots=True)
class TaskGuideRole:
    role: str
    label: str
    configured: bool
    status: str
    ready: bool
    asset_id: str = ""
    asset_kind: str = ""
    stable_identity_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "label": self.label,
            "configured": bool(self.configured),
            "status": self.status,
            "ready": bool(self.ready),
            "asset_id": self.asset_id,
            "asset_kind": self.asset_kind,
            "stable_identity_type": self.stable_identity_type,
        }


@dataclass(frozen=True, slots=True)
class TaskGuideTask:
    task_id: str
    title: str
    status: str
    summary: str
    next_label: str
    next_route: str
    prerequisites: tuple[TaskGuideRole, ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "details",
            MappingProxyType(dict(self.details or {})),
        )

    @property
    def actionable(self) -> bool:
        return self.next_route not in {"", ROUTE_NONE, ROUTE_PROJECT_REPAIR}

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "status": self.status,
            "summary": self.summary,
            "next_label": self.next_label,
            "next_route": self.next_route,
            "actionable": self.actionable,
            "prerequisites": [item.to_dict() for item in self.prerequisites],
            "details": dict(self.details),
        }


@dataclass(frozen=True, slots=True)
class KoyoriTaskGuide:
    project_id: str
    context_revision: int
    tasks: Mapping[str, TaskGuideTask]
    learning_read_error: str = ""
    schema: str = TASK_GUIDE_SCHEMA
    contract: str = TASK_GUIDE_CONTRACT

    def __post_init__(self) -> None:
        object.__setattr__(self, "tasks", MappingProxyType(dict(self.tasks)))

    def task(self, task_id: str) -> TaskGuideTask:
        try:
            return self.tasks[task_id]
        except KeyError as exc:
            raise ValueError(f"KOYORI_TASK_GUIDE_TASK_UNKNOWN:{task_id}") from exc

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "project_id": self.project_id,
            "context_revision": int(self.context_revision),
            "learning_read_error": self.learning_read_error,
            "tasks": {
                key: value.to_dict()
                for key, value in sorted(self.tasks.items())
            },
        }


_ROLE_LABELS = {
    ROLE_TRAINING_DATASET: "训练素材",
    ROLE_MODEL_RESOURCE: "识别模型",
    ROLE_OBSERVATION_BLUEPRINT: "观察配置",
    ROLE_WINDOW_TARGET: "游戏窗口",
    ROLE_GAMEPLAY_BLUEPRINT: "动作 / Gameplay Blueprint",
}


def _role_projection(
    context: KoyoriProjectWorkbenchContext,
    role: str,
) -> TaskGuideRole:
    item: KoyoriProjectWorkbenchRole = context.role(role)
    ready = bool(
        item.configured
        and item.status == "RESOLVED"
        and item.resolved_path
    )
    return TaskGuideRole(
        role=role,
        label=_ROLE_LABELS[role],
        configured=bool(item.configured),
        status=item.status,
        ready=ready,
        asset_id=item.asset_id,
        asset_kind=item.asset_kind,
        stable_identity_type=item.stable_identity_type,
    )


def _first_broken(
    rows: tuple[TaskGuideRole, ...],
) -> TaskGuideRole | None:
    for row in rows:
        if row.configured and row.status not in {"RESOLVED", WORKBENCH_CONTEXT_UNSET}:
            return row
    return None


def _learning_ui(
    learning_projection: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(learning_projection, Mapping):
        return {}
    return build_learning_workflow_ui_model(learning_projection)


def build_task_oriented_teach_guide(
    context: KoyoriProjectWorkbenchContext,
    *,
    learning_projection: Mapping[str, Any] | None = None,
    learning_read_error: str = "",
    resident_connected: bool = True,
) -> KoyoriTaskGuide:
    """Build the three PJF9 consumer task cards from existing facts only."""

    dataset = _role_projection(context, ROLE_TRAINING_DATASET)
    model = _role_projection(context, ROLE_MODEL_RESOURCE)
    observation = _role_projection(context, ROLE_OBSERVATION_BLUEPRINT)
    window_target = _role_projection(context, ROLE_WINDOW_TARGET)
    gameplay_blueprint = _role_projection(context, ROLE_GAMEPLAY_BLUEPRINT)

    recognition_title = "用模型识别目标"
    recognition_prereqs = (dataset, model, observation, window_target)
    recognition_broken = _first_broken(recognition_prereqs)
    if recognition_broken is not None:
        recognize = TaskGuideTask(
            task_id=TASK_RECOGNIZE,
            title=recognition_title,
            status=TASK_BLOCKED,
            summary=(
                f"Project 已经选择了「{recognition_broken.label}」，但当前状态是 "
                f"{recognition_broken.status}。先修复这条 Project 资产关系，"
                "不要在其他工作台重新选一个替代品。"
            ),
            next_label="先修复 Project 素材",
            next_route=ROUTE_PROJECT_REPAIR,
            prerequisites=recognition_prereqs,
            details={"blocked_role": recognition_broken.role},
        )
    elif not dataset.configured:
        recognize = TaskGuideTask(
            task_id=TASK_RECOGNIZE,
            title=recognition_title,
            status=TASK_NEEDS_SETUP,
            summary=(
                "先准备这个 Project 的训练素材。可以录一段训练序列、导入现有素材，"
                "或继续已有 Dataset；之后的模型与观察配置会沿用同一 Project。"
            ),
            next_label="收集 / 导入训练素材",
            next_route=ROUTE_TRAINING_MODELS,
            prerequisites=recognition_prereqs,
            details={"next_requirement": ROLE_TRAINING_DATASET},
        )
    elif (
        not model.configured
        or model.stable_identity_type != "model_resource"
    ):
        recognize = TaskGuideTask(
            task_id=TASK_RECOGNIZE,
            title=recognition_title,
            status=TASK_NEEDS_SETUP,
            summary=(
                "训练素材已经在 Project 里了。下一步是训练并审核一个识别模型，"
                "不需要重新选择 Dataset。"
                + (
                    " Project 虽然已有模型引用，但当前引导 metadata 不能确认它来自已审核 ModelResource；"
                    "请在 Training & Models 中确认/审核后再继续。"
                    if model.configured
                    else ""
                )
            ),
            next_label="训练 / 审核识别模型",
            next_route=ROUTE_TRAINING_MODELS,
            prerequisites=recognition_prereqs,
            details={"next_requirement": ROLE_MODEL_RESOURCE},
        )
    elif not observation.configured:
        recognize = TaskGuideTask(
            task_id=TASK_RECOGNIZE,
            title=recognition_title,
            status=TASK_NEEDS_SETUP,
            summary=(
                "Dataset 和模型已经准备好。现在把已审核模型接进 Observation Blueprint，"
                "让 Koyori 在真实画面里产出 SceneState。"
            ),
            next_label="部署为观察配置",
            next_route=ROUTE_TRAINING_MODELS,
            prerequisites=recognition_prereqs,
            details={"next_requirement": ROLE_OBSERVATION_BLUEPRINT},
        )
    elif not window_target.configured:
        recognize = TaskGuideTask(
            task_id=TASK_RECOGNIZE,
            title=recognition_title,
            status=TASK_NEEDS_SETUP,
            summary=(
                "训练素材、识别模型和 Observation Blueprint 已经准备好。"
                "真实画面验证还需要把这个 Project 明确关联到要观察的游戏窗口；"
                "先完成 Product Window Target 选择，再进入 Gameplay。"
            ),
            next_label="选择游戏窗口",
            next_route=ROUTE_WINDOW_TARGET,
            prerequisites=recognition_prereqs,
            details={"next_requirement": ROLE_WINDOW_TARGET},
        )
    else:
        recognize = TaskGuideTask(
            task_id=TASK_RECOGNIZE,
            title=recognition_title,
            status=TASK_READY,
            summary=(
                "这个 Project 已经有训练素材、识别模型、Observation Blueprint 和游戏窗口。"
                "下一步不再训练一遍，而是去真实画面里确认 Koyori 能稳定看见它。"
            ),
            next_label="去真实画面验证识别",
            next_route=ROUTE_GAMEPLAY,
            prerequisites=recognition_prereqs,
            details={"next_requirement": "real_scene_verification"},
        )

    learning_ui = _learning_ui(learning_projection)
    selected_subject = (
        dict(learning_ui.get("selected_subject", {}))
        if isinstance(learning_ui.get("selected_subject"), Mapping)
        else {}
    )
    learning_next = (
        dict(learning_ui.get("next_action", {}))
        if isinstance(learning_ui.get("next_action"), Mapping)
        else {}
    )
    active_subject_id = str(
        selected_subject.get("workflow_subject_id", "") or ""
    )
    active_learning = bool(
        active_subject_id
        and str(learning_next.get("action_id", "none") or "none") != "none"
    )

    action_prereqs = (observation, window_target, gameplay_blueprint)
    action_broken = _first_broken(action_prereqs)
    if action_broken is not None:
        teach_action = TaskGuideTask(
            task_id=TASK_ACTION,
            title="教 Koyori 一个动作",
            status=TASK_BLOCKED,
            summary=(
                f"Project 中「{action_broken.label}」当前是 {action_broken.status}。"
                "先修复这条引用，避免教学过程使用另一份隐式替代资源。"
            ),
            next_label="先修复 Project 素材",
            next_route=ROUTE_PROJECT_REPAIR,
            prerequisites=action_prereqs,
            details={"blocked_role": action_broken.role},
        )
    elif active_learning:
        teach_action = TaskGuideTask(
            task_id=TASK_ACTION,
            title="教 Koyori 一个动作",
            status=TASK_CONTINUE_AVAILABLE,
            summary=(
                "已经有一条未完成的学习流程。优先继续现有能力，避免重复示范、"
                "重复 Candidate 或把两条教学证据混在一起。"
            ),
            next_label="继续当前动作教学",
            next_route=ROUTE_LEARNING,
            prerequisites=action_prereqs,
            details={
                "workflow_subject_id": active_subject_id,
                "workflow_next_action": learning_next,
            },
        )
    elif not observation.configured:
        teach_action = TaskGuideTask(
            task_id=TASK_ACTION,
            title="教 Koyori 一个动作",
            status=TASK_NEEDS_SETUP,
            summary=(
                "动作教学需要看得见动作前后的游戏状态。当前 Project 还没有 Observation Blueprint，"
                "先把要验证的目标 / 状态教会 Koyori 识别。"
            ),
            next_label="先建立识别能力",
            next_route=ROUTE_TRAINING_MODELS,
            prerequisites=action_prereqs,
            details={"next_requirement": ROLE_OBSERVATION_BLUEPRINT},
        )
    elif not window_target.configured:
        teach_action = TaskGuideTask(
            task_id=TASK_ACTION,
            title="教 Koyori 一个动作",
            status=TASK_NEEDS_SETUP,
            summary=(
                "观察配置已经有了，但这个 Project 还没有选择要操作的游戏窗口。"
                "先在 Gameplay 中完成 Product Window Target 绑定。"
            ),
            next_label="选择游戏窗口",
            next_route=ROUTE_WINDOW_TARGET,
            prerequisites=action_prereqs,
            details={"next_requirement": ROLE_WINDOW_TARGET},
        )
    else:
        teach_action = TaskGuideTask(
            task_id=TASK_ACTION,
            title="教 Koyori 一个动作",
            status=TASK_READY,
            summary=(
                "观察和游戏窗口都已经准备好。"
                + (
                    "Project 也已有 Gameplay Blueprint，可以直接复用现有身体词汇开始验证。"
                    if gameplay_blueprint.ready
                    else
                    "还没有 Gameplay Blueprint 也没关系：进入 Gameplay / Teaching 后可用现有正式入口创建或导入动作。"
                )
            ),
            next_label="开始教一个动作",
            next_route=ROUTE_GAMEPLAY,
            prerequisites=action_prereqs,
            details={
                "gameplay_blueprint_reusable": bool(gameplay_blueprint.ready)
            },
        )

    if not resident_connected:
        continue_learning = TaskGuideTask(
            task_id=TASK_CONTINUE,
            title="继续上次学习",
            status=TASK_NEEDS_SETUP,
            summary=(
                "Resident 当前不在线，因此 Koyori 不能读取现有 durable learning workflow。"
                "先启动 Resident；不会因为离线就猜测你上次学到哪一步。"
            ),
            next_label="启动 Resident",
            next_route=ROUTE_START_RESIDENT,
            details={"learning_truth_read": False},
        )
    elif learning_read_error:
        continue_learning = TaskGuideTask(
            task_id=TASK_CONTINUE,
            title="继续上次学习",
            status=TASK_BLOCKED,
            summary=(
                "学习事实读取失败。Koyori 不会把读取失败解释成“没有未完成任务”。"
                "打开学习中心查看 durable workflow 与技术详情。"
            ),
            next_label="打开学习中心检查",
            next_route=ROUTE_LEARNING,
            details={"learning_read_error": learning_read_error},
        )
    elif active_learning:
        action_summary = str(learning_next.get("summary", "") or "").strip()
        continue_learning = TaskGuideTask(
            task_id=TASK_CONTINUE,
            title="继续上次学习",
            status=TASK_CONTINUE_AVAILABLE,
            summary=(
                "找到了未完成的学习流程。"
                + (f" 当前下一步：{action_summary}" if action_summary else "")
            ),
            next_label="继续这条学习流程",
            next_route=ROUTE_LEARNING,
            details={
                "workflow_subject_id": active_subject_id,
                "display_name": str(
                    selected_subject.get("display_name", "") or ""
                ),
                "current_stage": str(
                    selected_subject.get("current_stage", "") or ""
                ),
                "workflow_next_action": learning_next,
            },
        )
    else:
        empty_summary = str(learning_ui.get("empty_summary", "") or "").strip()
        continue_learning = TaskGuideTask(
            task_id=TASK_CONTINUE,
            title="继续上次学习",
            status=TASK_EMPTY,
            summary=(
                empty_summary
                or "当前没有可以继续的未完成学习流程。可以从“教 Koyori 一个动作”开始新的教学。"
            ),
            next_label="打开学习中心",
            next_route=ROUTE_LEARNING,
            details={"workflow_subject_id": ""},
        )

    return KoyoriTaskGuide(
        project_id=context.project_id,
        context_revision=context.context_revision,
        learning_read_error=str(learning_read_error or ""),
        tasks={
            TASK_RECOGNIZE: recognize,
            TASK_ACTION: teach_action,
            TASK_CONTINUE: continue_learning,
        },
    )


def load_task_oriented_teach_guide(
    project_manifest_path: str,
    *,
    learning_projection: Mapping[str, Any] | None = None,
    learning_read_error: str = "",
    resident_connected: bool = True,
) -> KoyoriTaskGuide:
    context = load_koyori_project_workbench_context(project_manifest_path)
    return build_task_oriented_teach_guide(
        context,
        learning_projection=learning_projection,
        learning_read_error=learning_read_error,
        resident_connected=resident_connected,
    )


def task_guide_authority_facts() -> dict[str, bool]:
    return {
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


__all__ = [
    "KoyoriTaskGuide",
    "ROUTE_GAMEPLAY",
    "ROUTE_LEARNING",
    "ROUTE_NONE",
    "ROUTE_PROJECT_REPAIR",
    "ROUTE_START_RESIDENT",
    "ROUTE_TRAINING_MODELS",
    "ROUTE_WINDOW_TARGET",
    "TASK_ACTION",
    "TASK_BLOCKED",
    "TASK_CONTINUE",
    "TASK_CONTINUE_AVAILABLE",
    "TASK_EMPTY",
    "TASK_GUIDE_CONTRACT",
    "TASK_GUIDE_SCHEMA",
    "TASK_NEEDS_SETUP",
    "TASK_READY",
    "TASK_RECOGNIZE",
    "TaskGuideRole",
    "TaskGuideTask",
    "build_task_oriented_teach_guide",
    "load_task_oriented_teach_guide",
    "task_guide_authority_facts",
]
