from __future__ import annotations

from copy import deepcopy
from typing import Any

from automation_studio.active_goal_lifecycle import ACTIVE_GOAL_SCHEMA, GOAL_STATE_ACTIVE
from automation_studio.active_goal_dispatch import EXECUTOR_BINDING_SCHEMA
from automation_studio.weighted_action_pool import POOL_TYPE

from .specs import NodeSpec, ParamSpec, PortSpec, RuntimeMapping

TASK_FLOW_SCHEMA = "orchestrator_task_flow_nodes_v0_1"
TASK_FLOW_CONTRACT = (
    "blueprint_v2_high_level_goal_module_reference_capability_invocation_"
    "compiled_to_existing_runtimeplan_unique_runner_v0_1"
)

TASK_GOAL_SPEC_ID = "task.goal"
TASK_MODULE_REFERENCE_SPEC_ID = "task.module_reference"
TASK_CAPABILITY_INVOCATION_SPEC_ID = "task.capability_invocation"
DEFAULT_HANDOFF_SPEC = "task.default_handoff"
DEFAULT_RETURN_SPEC = "task.default_return"
TASK_FLOW_SPEC_IDS = frozenset(
    {
        TASK_GOAL_SPEC_ID,
        TASK_MODULE_REFERENCE_SPEC_ID,
        TASK_CAPABILITY_INVOCATION_SPEC_ID,
        DEFAULT_HANDOFF_SPEC,
        DEFAULT_RETURN_SPEC,
    }
)

TASK_FLOW_CATEGORY = "总控 / Task Flow"
TASK_FLOW_CAPABILITY = "task_flow_high_level"
TASK_FLOW_ROLE = "task_flow"

GOAL_KIND_CHOICES = [
    "move_to",
    "combat",
    "collect",
    "use_potion",
    "open_menu",
    "recover",
    "custom",
]
MODULE_KIND_CHOICES = [
    "orchestrator",
    "movement",
    "combat",
    "items",
    "menu",
    "recovery",
    "observers",
    "control_config",
    "model_resources",
    "run_records",
    "custom",
]
EXECUTOR_KIND_CHOICES = ["stateful_controller", "atomic_action", "semantic_action"]
TASK_TYPE_CHOICES = ["controller", "action", "state"]
TIMED_DIRECTIONAL_ACTION = "timed_directional_action"
TIMED_DIRECTIONAL_BEHAVIOR = "定时方向保持"
TIMED_DIRECTIONAL_EXECUTOR_REF = "executor.timed_directional_action"
TIMED_DIRECTIONAL_BINDING_PARAM = "compiled_timed_directional_binding"
TIMED_DIRECTIONAL_ACTION_MODES = ("hold", "double_tap_hold")
TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS = 30
TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS = 50
WEIGHTED_ACTION_POOL_ACTION = "weighted_action_pool_cycle"
WEIGHTED_ACTION_POOL_BEHAVIOR = "加权动作池循环"
WEIGHTED_ACTION_POOL_EXECUTOR_REF = "executor.weighted_action_pool_cycle"
WEIGHTED_ACTION_POOL_BINDING_PARAM = "compiled_weighted_action_pool_binding"
WEIGHTED_ACTION_POOL_DEFAULT_IDLE_POLL_MS = 50
DEFAULT_BEHAVIOR_EXECUTION_MODES = ("once", "continuous")
TIMED_DIRECTIONAL_ALLOWED_CONTROLLER_PARAMS = (
    "direction",
    "directions",
    "action_mode",
    "hold_ms",
    "tap_hold_ms",
    "tap_gap_ms",
)
TIMED_DIRECTIONAL_SEMANTIC_MOVEMENTS = frozenset({
    "move_left",
    "move_right",
    "move_up",
    "move_down",
})
TIMED_DIRECTIONS = {
    "左": ("move_left",),
    "右": ("move_right",),
    "上": ("move_up",),
    "下": ("move_down",),
    "左上": ("move_left", "move_up"),
    "右上": ("move_right", "move_up"),
    "左下": ("move_left", "move_down"),
    "右下": ("move_right", "move_down"),
}
_TIMED_DIRECTION_ALIASES = {
    **TIMED_DIRECTIONS,
    **{
        "_".join(action.removeprefix("move_") for action in reversed(actions)): actions
        for actions in TIMED_DIRECTIONS.values()
    },
}


def _exec_in() -> PortSpec:
    return PortSpec("exec_in", "任务输入", "exec", "input", "exec")


def _exec_out(name: str, label: str) -> PortSpec:
    return PortSpec(name, label, "exec", "output", "exec")


def task_flow_specs() -> list[NodeSpec]:
    return [
        NodeSpec(
            spec_id=TASK_GOAL_SPEC_ID,
            label="任务目标",
            category=TASK_FLOW_CATEGORY,
            description=(
                "为任务编排流创建一个显式高层活动目标（ActiveGoal），经标准编译器与唯一 Runner 仅作为数据输出，"
                "不选择执行器也不发送输入。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "active_intent",
                    "活动意图",
                    "active_intent",
                    "input",
                    "data",
                    required=False,
                    description="可选：接收来自 Intent Arbiter 的已批准策略意图，自动生成关联该策略身份与参数的 ActiveGoal。",
                ),
            ],
            outputs=[
                _exec_out("success", "目标已建立"),
                _exec_out("failure", "目标无效"),
                PortSpec("active_goal", "活动目标", "active_goal", "output", "data"),
            ],
            params=[
                ParamSpec("goal_name", "目标名称", "string", default="Task Goal"),
                ParamSpec(
                    "intent_kind",
                    "目标类型",
                    "choice",
                    default="move_to",
                    choices=GOAL_KIND_CHOICES,
                ),
                ParamSpec("priority", "优先级", "int", default=30),
                ParamSpec("utility", "效用", "int", default=0),
                ParamSpec("payload", "目标参数", "json", default={}),
                ParamSpec("dedupe_key", "去重键", "string", default=""),
                ParamSpec("interruptible", "允许抢占", "bool", default=True),
                ParamSpec("created_at_ms", "构造时间毫秒", "int", default=0, min_value=0),
            ],
            capabilities=[
                TASK_FLOW_CAPABILITY,
                "task_goal",
                "blueprint_v2_saved",
                "runtimeplan_compiled",
                "runner_emitted",
                "no_direct_input",
            ],
            role_tags=[TASK_FLOW_ROLE, "goal", "orchestrator", "state"],
            runtime=RuntimeMapping(op="data_literal", task_type="state"),
            card_rows=["Task Flow: Goal", "执行: standard compiler → unique Runner"],
        ),
        NodeSpec(
            spec_id=TASK_MODULE_REFERENCE_SPEC_ID,
            label="模块引用",
            category=TASK_FLOW_CATEGORY,
            description=(
                "在高层任务流中声明一条显式项目模块能力绑定数据，供「能力调用」节点消费，"
                "不是运行时拓扑边，也不授予控制器或输入权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "direction", "动态保持方向", "string", "input", "data",
                    required=False,
                    description="仅用于定时方向保持。接受中文方向或 up、down、left、right 及斜方向（如 up_left）；空值使用保持方向设置。",
                ),
                PortSpec(
                    "decision_profile_stack",
                    "决策配置栈",
                    "decision_profile_stack",
                    "input",
                    "resource",
                    required=False,
                    description="可选：绑定已保存的 DecisionProfileStack，在每个新阶段周期按经验选择已批准策略参数变体。",
                ),
                PortSpec(
                    "behavior_profile",
                    "行为策略配置",
                    "behavior_profile",
                    "input",
                    "resource",
                    required=False,
                    description="可选：直接绑定单个已保存的 BehaviorProfile 策略候选集，由标准编译器降级为不可变决策栈。",
                ),
                PortSpec(
                    "optimization_policy",
                    "策略优化配置",
                    "strategy_optimization_policy",
                    "input",
                    "resource",
                    required=False,
                ),
                PortSpec(
                    POOL_TYPE,
                    "动作池",
                    POOL_TYPE,
                    "input",
                    "resource",
                    required=False,
                    description="可选：为「加权动作池循环」阶段行为绑定已保存的加权动作池资源。",
                ),
            ],
            outputs=[
                _exec_out("success", "引用已解析"),
                _exec_out("failure", "引用无效"),
                PortSpec(
                    "module_reference",
                    "模块引用",
                    "task_module_reference",
                    "output",
                    "resource",
                ),
            ],
            params=[
                ParamSpec("module_id", "模块 ID", "string", default="movement"),
                ParamSpec(
                    "module_kind",
                    "模块类型",
                    "choice",
                    default="movement",
                    choices=MODULE_KIND_CHOICES,
                ),
                ParamSpec(
                    "intent_kind",
                    "可接收目标类型",
                    "choice",
                    default="move_to",
                    choices=GOAL_KIND_CHOICES,
                ),
                ParamSpec("executor_ref", "执行器引用", "string", default="controller.move_to_task"),
                ParamSpec("behavior", "通用行为", "choice", default="手动绑定",
                          choices=["手动绑定", TIMED_DIRECTIONAL_BEHAVIOR, WEIGHTED_ACTION_POOL_BEHAVIOR],
                          description="选择定时方向保持或加权动作池循环后，编译器按下方参数与已连接资源绑定正式执行器。"),
                ParamSpec("direction", "保持方向", "choice", default="左上", choices=list(TIMED_DIRECTIONS)),
                ParamSpec("hold_ms", "保持时间（毫秒）", "int", default=3000, min_value=1, max_value=120000),
                ParamSpec(
                    "action_mode",
                    "方向动作模式",
                    "choice",
                    default="hold",
                    choices=list(TIMED_DIRECTIONAL_ACTION_MODES),
                    description="hold：直接按下方向键并保持；double_tap_hold：先点按一次方向键并释放，间隔后再按下并持续保持。",
                ),
                ParamSpec(
                    "tap_hold_ms",
                    "首次点按时长（毫秒）",
                    "int",
                    default=TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS,
                    min_value=1,
                    max_value=1000,
                    description="double_tap_hold 模式下第一次按下方向键的持续时间。",
                ),
                ParamSpec(
                    "tap_gap_ms",
                    "双击间隔（毫秒）",
                    "int",
                    default=TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS,
                    min_value=1,
                    max_value=2000,
                    description="double_tap_hold 模式下第一次释放与第二次按下之间的间隔。",
                ),
                ParamSpec(
                    "idle_poll_ms",
                    "全冷却轮询等待（毫秒）",
                    "int",
                    default=WEIGHTED_ACTION_POOL_DEFAULT_IDLE_POLL_MS,
                    min_value=20,
                    max_value=2000,
                    description="加权动作池循环下，所有启用技能均在冷却时的协作式等待上限。",
                ),
                ParamSpec(
                    "reset_pool_on_stage_cycle",
                    "每轮阶段周期重置冷却",
                    "bool",
                    default=False,
                    description="启用后，每次开启新阶段周期（非辅助抢占恢复）时清空该动作池的软件冷却。",
                ),
                ParamSpec(
                    "executor_kind",
                    "执行器类型",
                    "choice",
                    default="stateful_controller",
                    choices=EXECUTOR_KIND_CHOICES,
                ),
                ParamSpec(
                    "task_type",
                    "Runtime 任务类型",
                    "choice",
                    default="controller",
                    choices=TASK_TYPE_CHOICES,
                ),
                ParamSpec("enabled", "启用", "bool", default=True),
                ParamSpec("dry_run_only", "仅空跑", "bool", default=True),
                ParamSpec("binding_priority", "绑定优先级", "int", default=0),
                ParamSpec("payload_defaults", "默认参数", "json", default={}),
            ],
            capabilities=[
                TASK_FLOW_CAPABILITY,
                "task_module_reference",
                "explicit_executor_binding",
                "editing_reference_not_spatial_relation",
                "no_direct_input",
            ],
            role_tags=[TASK_FLOW_ROLE, "module_reference", "orchestrator", "resource"],
            runtime=RuntimeMapping(op="data_literal", task_type="state"),
            card_rows=["Task Flow: Module Reference", "关系: explicit saved binding"],
        ),
        NodeSpec(
            spec_id=TASK_CAPABILITY_INVOCATION_SPEC_ID,
            label="能力调用",
            category=TASK_FLOW_CATEGORY,
            description=(
                "通过正式活动目标派发契约，为指定活动目标调用一个显式模块引用；"
                "仍由标准编译器产出普通节点并由唯一 Runner 负责绑定与执行。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("active_goal", "活动目标", "active_goal", "input", "data", required=True),
                PortSpec(
                    "executor_bindings",
                    "模块引用",
                    "task_module_reference",
                    "input",
                    "resource",
                    required=True,
                ),
                PortSpec(
                    "dispatch_allowed",
                    "派发许可",
                    "bool",
                    "input",
                    "data",
                    required=False,
                ),
                PortSpec("game_control_profile", "游戏控制配置", "game_control_profile", "input", "resource"),
                PortSpec("supervised_desktop_io_policy", "监督式桌面 I/O 策略",
                         "supervised_desktop_io_policy", "input", "resource"),
                PortSpec("output_transport", "输出传输", "output_transport", "input", "resource"),
                PortSpec(
                    "active_intent",
                    "活动意图",
                    "active_intent",
                    "input",
                    "data",
                    required=False,
                    description="可选：显式传入来自 Intent Arbiter 的策略意图，用于本周期参数化派发与因果归因。",
                ),
                PortSpec(
                    "scene_state",
                    "场景状态",
                    "scene_state",
                    "input",
                    "data",
                    required=False,
                    description="可选：提供给绑定策略配置栈的新鲜场景状态；省略时由唯一 Runner 注入当前状态机阶段上下文。",
                ),
                PortSpec("stage_baseline", "阶段开始前的观察证据", "recognition_result", "input", "data", required=False),
                PortSpec(
                    "decision_profile_stack",
                    "决策配置栈",
                    "decision_profile_stack",
                    "input",
                    "resource",
                    required=False,
                ),
                PortSpec(
                    "behavior_profile",
                    "行为策略配置",
                    "behavior_profile",
                    "input",
                    "resource",
                    required=False,
                ),
                PortSpec(
                    "optimization_policy",
                    "策略优化配置",
                    "strategy_optimization_policy",
                    "input",
                    "resource",
                    required=False,
                ),
                PortSpec(
                    POOL_TYPE,
                    "动作池",
                    POOL_TYPE,
                    "input",
                    "resource",
                    required=False,
                ),
            ],
            outputs=[
                _exec_out("bound", "已绑定"),
                _exec_out("dispatched", "已派发"),
                _exec_out("succeeded", "已完成"),
                _exec_out("rejected", "已拒绝"),
                _exec_out("unbound", "无可用模块"),
                _exec_out("no_goal", "无目标"),
                _exec_out("terminal_goal", "目标已终止"),
                _exec_out("budget_exhausted", "预算耗尽"),
                _exec_out("failure", "失败"),
                PortSpec(
                    "dispatch_envelope",
                    "派发信封",
                    "active_goal_dispatch_envelope",
                    "output",
                    "data",
                ),
                PortSpec(
                    "dispatch_receipt",
                    "派发回执",
                    "goal_dispatch_receipt",
                    "output",
                    "data",
                ),
                PortSpec("inflight_task", "在途任务身份", "inflight_task_identity", "output", "data"),
                PortSpec(
                    "goal_result_feedback",
                    "目标反馈",
                    "goal_result_feedback",
                    "output",
                    "data",
                ),
                PortSpec(
                    "dispatch_result",
                    "调用结果",
                    "active_goal_dispatch_result",
                    "output",
                    "data",
                ),
                PortSpec("strategy_dispatch_evidence", "策略派发证据", "strategy_dispatch_evidence", "output", "data"),
                PortSpec(
                    "selected_active_intent",
                    "本周期选中策略意图",
                    "active_intent",
                    "output",
                    "data",
                    authoring_role="diagnostic_only",
                    description="只读诊断输出：当前 Stage Cycle 启动时选定并冻结的已批准 ActiveIntent。",
                ),
            ],
            params=[
                ParamSpec(
                    "execute",
                    "执行能力",
                    "bool",
                    default=False,
                    description="默认仅解析并生成 DispatchEnvelope；开启后仍只由唯一 Runner 执行。",
                ),
                ParamSpec(
                    "dispatch_by_binding_kind",
                    "按绑定类型派发",
                    "bool",
                    default=True,
                ),
                ParamSpec(
                    "runner_managed_inflight",
                    "Runner 管理运行中任务",
                    "bool",
                    default=False,
                ),
                ParamSpec(
                    "default_execution_mode",
                    "默认行为执行模式",
                    "choice",
                    default="once",
                    choices=list(DEFAULT_BEHAVIOR_EXECUTION_MODES),
                    description="once：默认在途动作自然到期后退出监听；continuous：正常完成且输入洁净后自动重新派发下一轮默认行为。",
                ),
                ParamSpec("cancellation_timeout_ms", "取消超时毫秒", "int", default=500, min_value=1),
                ParamSpec("allow_real_input", "允许真实输入", "bool", default=False),
                ParamSpec("now_ms", "当前时间毫秒", "int", default=0, min_value=0),
                ParamSpec("ttl_ms", "派发有效期毫秒", "int", default=1000, min_value=1),
            ],
            capabilities=[
                TASK_FLOW_CAPABILITY,
                "task_capability_invocation",
                "active_goal_dispatch_contract",
                "runner_owned",
                "no_qt_dispatch",
            ],
            role_tags=[TASK_FLOW_ROLE, "capability_invocation", "orchestrator", "dispatch"],
            runtime=RuntimeMapping(op="active_goal_dispatch", task_type="state"),
            card_rows=["Task Flow: Capability Invocation", "执行: existing ActiveGoal Dispatch"],
        ),
        NodeSpec(
            spec_id=DEFAULT_HANDOFF_SPEC,
            label="让出默认行为",
            category=TASK_FLOW_CATEGORY,
            description="在条件命中时取消已派发的定时方向行为。输入确认释放后进入条件任务。可使用流程触发或正式 Watcher 触发。",
            inputs=[
                _exec_in(),
                PortSpec(
                    "default_dispatch",
                    "默认行为在途身份",
                    "inflight_task_identity",
                    "input",
                    "data",
                    required=True,
                ),
                PortSpec(
                    "active_intent",
                    "阶段策略意图",
                    "active_intent",
                    "input",
                    "data",
                    required=False,
                ),
                PortSpec(
                    "optimization_policy",
                    "阶段策略优化配置",
                    "strategy_optimization_policy",
                    "input",
                    "resource",
                    required=False,
                ),
            ],
            outputs=[
                _exec_out("released", "已释放 · 执行条件任务"),
                _exec_out("corridor_room_changed", "已释放 · 核对新房间"),
                _exec_out("skipped", "已处理 · 继续默认流程"),
                _exec_out("reposition_required", "已释放 · 需要走位"),
                PortSpec("engagement", "就绪技能的走位范围", "any", "output", "data"),
                PortSpec("handoff", "本次交接", "default_behavior_handoff", "output", "data"),
                PortSpec(
                    "stage_episode_receipt",
                    "阶段周期回执",
                    "orchestrator_episode_receipt",
                    "output",
                    "data",
                    authoring_role="diagnostic_only",
                    description="只读局部阶段周期因果回执（与子蓝图结果解耦）。",
                ),
            ],
            params=[
                ParamSpec("trigger_mode", "触发模式", "choice", default="flow", choices=["flow", "watcher"]),
                ParamSpec(
                    "stage_cycle_resolution",
                    "阶段周期结算角色",
                    "choice",
                    default="none",
                    choices=["none", "goal_reached", "stalled_failure", "precondition_unmet"],
                    description="可选：显式声明此次交接如何结算前置阶段周期。默认 none 不自动推断业务成功。",
                ),
                ParamSpec(
                    "stage_goal_predicate",
                    "阶段后验谓词",
                    "json",
                    default={},
                    description="可选：显式声明阶段周期的业务后验目标谓词。未声明时保守保持 UNKNOWN。",
                ),
                ParamSpec(
                    "auxiliary_suspend_stage_cycle",
                    "辅助抢占挂起阶段周期",
                    "bool",
                    default=False,
                    description="启用后，该交接期间挂起外层阶段周期并在恢复默认行为后继续同一周期，不分裂周期。",
                ),
                ParamSpec(
                    "stage_checkpoint_commit",
                    "阶段结算中段提交记忆",
                    "bool",
                    default=False,
                    description="可选：仅当阶段周期已合法归因到已批准策略并获得提交授权时，于结算边界执行 CAS 持久化。",
                ),
            ],
            runtime=RuntimeMapping(op="default_behavior_handoff", task_type="state"),
        ),
        NodeSpec(
            spec_id=DEFAULT_RETURN_SPEC,
            label="条件任务返回",
            category=TASK_FLOW_CATEGORY,
            description="确认条件任务释放输入。只有本次交接仍有效、阶段未变化且输入重新获准时，才可返回原能力调用。",
            inputs=[
                _exec_in(),
                PortSpec(
                    "handoff",
                    "本次交接",
                    "default_behavior_handoff",
                    "input",
                    "data",
                    required=True,
                ),
                PortSpec(
                    "post_observation",
                    "后验观察证据",
                    "any",
                    "input",
                    "data",
                    required=False,
                ),
                PortSpec("postcondition_expected", "后验期望值", "any", "input", "data", required=False),
                PortSpec("corridor_approach", "房间内末次位移观察", "recognition_result", "input", "data",
                         description="可选。与阶段入口和已验证过门回执绑定，用于走廊位移归因。"),
                PortSpec(
                    "active_intent",
                    "策略意图",
                    "active_intent",
                    "input",
                    "data",
                    required=False,
                ),
                PortSpec(
                    "optimization_policy",
                    "策略优化配置",
                    "strategy_optimization_policy",
                    "input",
                    "resource",
                    required=False,
                ),
            ],
            outputs=[
                _exec_out("resume", "重新进入默认行为"),
                _exec_out("finished", "不恢复 · 继续所选出口"),
                PortSpec(
                    "handoff_episode_receipt",
                    "交接子任务回执",
                    "orchestrator_episode_receipt",
                    "output",
                    "data",
                    authoring_role="diagnostic_only",
                    description="只读局部交接子任务因果回执；下游策略提交应消费 strategy_dispatch_evidence。",
                ),
                PortSpec(
                    "stage_episode_receipt",
                    "阶段周期回执",
                    "orchestrator_episode_receipt",
                    "output",
                    "data",
                    authoring_role="diagnostic_only",
                    description="只读局部阶段周期因果回执（与子蓝图结果解耦）。",
                ),
                PortSpec(
                    "strategy_dispatch_evidence",
                    "策略派发证据",
                    "strategy_dispatch_evidence",
                    "output",
                    "data",
                ),
            ],
            params=[
                ParamSpec("resume_default", "尝试恢复默认行为", "bool", default=True),
                ParamSpec(
                    "settle_stage_cycle", "在此结算默认行为阶段", "bool", default=False,
                    description="结算已由本次交接挂起的阶段，从默认行为派发计时，以此处的后验观察判定。",
                ),
                ParamSpec(
                    "handoff_postcondition",
                    "子任务后验谓词",
                    "json",
                    default={},
                    description="可选：显式声明子蓝图交接的业务后验目标谓词。未声明时保守保持 UNKNOWN。",
                ),
                ParamSpec(
                    "outcome_classification",
                    "返回结果分类",
                    "choice",
                    default="evaluate",
                    choices=["evaluate", "environment_precondition_unmet"],
                    description="evaluate 按后验谓词评估；environment_precondition_unmet 表示资源或环境前置条件不足（固定 UNKNOWN，不记策略失败）。",
                ),
                ParamSpec(
                    "checkpoint_commit_enabled",
                    "结算中段提交记忆",
                    "bool",
                    default=False,
                    description="可选：仅当本次交接已合法归因到已批准策略并获得提交授权时，于结算边界执行 CAS 持久化。",
                ),
            ],
            runtime=RuntimeMapping(op="default_behavior_return", task_type="state"),
        ),
    ]


def is_task_flow_spec(spec_id: str) -> bool:
    return str(spec_id or "") in TASK_FLOW_SPEC_IDS


def compile_task_goal_value(
    *,
    project_name: str,
    node_id: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    intent_kind = str(params.get("intent_kind", "") or "").strip()
    if not intent_kind:
        raise ValueError(f"task goal {node_id} requires intent_kind")
    goal_name = str(params.get("goal_name", "") or node_id).strip()
    payload = deepcopy(dict(params.get("payload", {}) or {}))
    payload.setdefault("goal_name", goal_name)
    payload.setdefault("task_flow_node_id", node_id)
    payload.setdefault("project_name", project_name)
    created_at_ms = int(params.get("created_at_ms", 0) or 0)
    return {
        "goal_id": f"task_goal:{node_id}",
        "intent_id": f"task_intent:{node_id}",
        "candidate_id": f"task_candidate:{node_id}",
        "intent_kind": intent_kind,
        "state": GOAL_STATE_ACTIVE,
        "priority": int(params.get("priority", 0) or 0),
        "utility": int(params.get("utility", 0) or 0),
        "payload": payload,
        "source_evidence_ids": [],
        "dedupe_key": str(params.get("dedupe_key", "") or f"task:{project_name}:{node_id}"),
        "created_at_ms": created_at_ms,
        "updated_at_ms": created_at_ms,
        "attempt_count": 1,
        "interruptible": bool(params.get("interruptible", True)),
        "schema_version": ACTIVE_GOAL_SCHEMA,
        "task_flow_schema": TASK_FLOW_SCHEMA,
        "task_flow_contract": TASK_FLOW_CONTRACT,
    }


def compile_task_module_reference_value(
    *,
    project_name: str,
    node_id: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    module_kind = str(params.get("module_kind", "") or "").strip()
    module_id = str(params.get("module_id", "") or module_kind).strip()
    intent_kind = str(params.get("intent_kind", "") or "").strip()
    if params.get("behavior") == TIMED_DIRECTIONAL_BEHAVIOR:
        executor_ref, executor_kind, task_type = TIMED_DIRECTIONAL_EXECUTOR_REF, "stateful_controller", "controller"
        action_mode = str(params.get("action_mode", "hold") or "hold")
        if action_mode not in TIMED_DIRECTIONAL_ACTION_MODES:
            raise ValueError(f"task module reference {node_id} unsupported action_mode={action_mode!r}")
        payload_defaults = {
            "controller_kind": TIMED_DIRECTIONAL_ACTION,
            "directions": list(TIMED_DIRECTIONS[params["direction"]]),
            "hold_ms": params["hold_ms"],
            "action_mode": action_mode,
        }
        if action_mode == "double_tap_hold":
            tap_hold_ms = int(params.get("tap_hold_ms", TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS))
            tap_gap_ms = int(params.get("tap_gap_ms", TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS))
            if not 1 <= tap_hold_ms <= 1000:
                raise ValueError(f"task module reference {node_id} tap_hold_ms must be within 1..1000")
            if not 1 <= tap_gap_ms <= 2000:
                raise ValueError(f"task module reference {node_id} tap_gap_ms must be within 1..2000")
            payload_defaults["tap_hold_ms"] = tap_hold_ms
            payload_defaults["tap_gap_ms"] = tap_gap_ms
    elif params.get("behavior") == WEIGHTED_ACTION_POOL_BEHAVIOR:
        executor_ref, executor_kind, task_type = (
            WEIGHTED_ACTION_POOL_EXECUTOR_REF,
            "stateful_controller",
            "controller",
        )
        idle_poll_ms = int(params.get("idle_poll_ms", WEIGHTED_ACTION_POOL_DEFAULT_IDLE_POLL_MS))
        if not 20 <= idle_poll_ms <= 2000:
            raise ValueError(
                f"task module reference {node_id} idle_poll_ms must be within 20..2000"
            )
        payload_defaults = {
            "controller_kind": WEIGHTED_ACTION_POOL_ACTION,
            "idle_poll_ms": idle_poll_ms,
            "reset_pool_on_stage_cycle": bool(params.get("reset_pool_on_stage_cycle", False)),
        }
    else:
        executor_ref = str(params.get("executor_ref", "") or "").strip()
        executor_kind = str(params.get("executor_kind", "") or "").strip()
        task_type = str(params.get("task_type", "") or "").strip()
        if task_type == "action" and executor_kind in {"atomic_action", "semantic_action"}:
            executor_kind = "atomic_executor"
        payload_defaults = deepcopy(dict(params.get("payload_defaults", {}) or {}))
    if not all((module_id, module_kind, intent_kind, executor_ref, executor_kind, task_type)):
        raise ValueError(
            f"task module reference {node_id} requires module_id/module_kind/intent_kind/"
            "executor_ref/executor_kind/task_type"
        )
    binding_id = f"task_module_binding:{node_id}:{module_id}:{intent_kind}"
    binding = {
        "binding_id": binding_id,
        "intent_kind": intent_kind,
        "executor_ref": executor_ref,
        "executor_kind": executor_kind,
        "task_type": task_type,
        "enabled": bool(params.get("enabled", True)),
        "dry_run_only": bool(params.get("dry_run_only", True)),
        "priority": int(params.get("binding_priority", 0) or 0),
        "payload_defaults": payload_defaults,
        "schema_version": EXECUTOR_BINDING_SCHEMA,
    }
    return {
        "schema_version": "task_module_reference_v0_1",
        "contract": TASK_FLOW_CONTRACT,
        "project_name": project_name,
        "task_flow_node_id": node_id,
        "module_id": module_id,
        "module_kind": module_kind,
        "intent_kind": intent_kind,
        "executor_bindings": [binding],
        "bindings": [binding],
        "editing_reference": True,
        "spatial_relation": False,
        "runtime_topology_edge": False,
        "compiled_by_standard_compiler": True,
    }


def resolve_timed_directional_controller_params(
    base_config: dict[str, Any],
    controller_params: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate and apply whitelisted overrides for timed_directional_action.

    Any key outside TIMED_DIRECTIONAL_ALLOWED_CONTROLLER_PARAMS or out-of-range
    value raises ValueError fail-closed. Physical keys, output transport, and
    real-input authorization fields can never be overridden.
    """
    effective: dict[str, Any] = {
        "directions": tuple(base_config.get("directions") or ()),
        "hold_ms": int(base_config.get("hold_ms", 3000)),
        "action_mode": str(base_config.get("action_mode", "hold") or "hold"),
        "tap_hold_ms": int(base_config.get("tap_hold_ms", TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS)),
        "tap_gap_ms": int(base_config.get("tap_gap_ms", TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS)),
    }
    if not controller_params:
        return effective, {}
    if not isinstance(controller_params, dict):
        raise ValueError("TIMED_DIRECTIONAL_ADMITTED_CONTROLLER_PARAM_INVALID: controller_params must be an object")
    unsupported = sorted(
        set(str(k) for k in controller_params) - set(TIMED_DIRECTIONAL_ALLOWED_CONTROLLER_PARAMS)
    )
    if unsupported:
        raise ValueError(
            f"TIMED_DIRECTIONAL_ADMITTED_CONTROLLER_PARAM_UNSUPPORTED: {','.join(unsupported)}"
        )
    applied: dict[str, Any] = {}
    resolved_from_direction: tuple[str, ...] | None = None
    if "direction" in controller_params:
        raw_dir = controller_params["direction"]
        direction = raw_dir.strip().lower() if isinstance(raw_dir, str) else ""
        if direction not in _TIMED_DIRECTION_ALIASES:
            raise ValueError(f"TIMED_DIRECTIONAL_DIRECTION_INVALID: unsupported direction={raw_dir!r}")
        resolved_from_direction = _TIMED_DIRECTION_ALIASES[direction]
        effective["directions"] = resolved_from_direction
        applied["direction"] = direction
        applied["directions"] = list(resolved_from_direction)
    if "directions" in controller_params:
        raw_dirs = controller_params["directions"]
        if not isinstance(raw_dirs, (list, tuple)) or not raw_dirs:
            raise ValueError("TIMED_DIRECTIONAL_DIRECTIONS_INVALID: directions must be a non-empty list")
        parsed_dirs = tuple(str(item or "").strip() for item in raw_dirs)
        if any(item not in TIMED_DIRECTIONAL_SEMANTIC_MOVEMENTS for item in parsed_dirs):
            raise ValueError(f"TIMED_DIRECTIONAL_DIRECTIONS_INVALID: unsupported directions={parsed_dirs!r}")
        if resolved_from_direction is not None and parsed_dirs != resolved_from_direction:
            raise ValueError("TIMED_DIRECTIONAL_DIRECTIONS_CONFLICT: direction and directions disagree")
        effective["directions"] = parsed_dirs
        applied["directions"] = list(parsed_dirs)
    if "action_mode" in controller_params:
        mode = str(controller_params["action_mode"] or "")
        if mode not in TIMED_DIRECTIONAL_ACTION_MODES:
            raise ValueError(f"TIMED_DIRECTIONAL_ACTION_MODE_INVALID: unsupported action_mode={mode!r}")
        effective["action_mode"] = mode
        applied["action_mode"] = mode
    if "hold_ms" in controller_params:
        raw_hold = controller_params["hold_ms"]
        if isinstance(raw_hold, bool) or not isinstance(raw_hold, int) or not 1 <= raw_hold <= 120000:
            raise ValueError(f"TIMED_DIRECTIONAL_HOLD_MS_INVALID: hold_ms={raw_hold!r} must be int in 1..120000")
        effective["hold_ms"] = raw_hold
        applied["hold_ms"] = raw_hold
    if "tap_hold_ms" in controller_params:
        raw_th = controller_params["tap_hold_ms"]
        if isinstance(raw_th, bool) or not isinstance(raw_th, int) or not 1 <= raw_th <= 1000:
            raise ValueError(f"TIMED_DIRECTIONAL_TAP_HOLD_MS_INVALID: tap_hold_ms={raw_th!r} must be int in 1..1000")
        effective["tap_hold_ms"] = raw_th
        applied["tap_hold_ms"] = raw_th
    if "tap_gap_ms" in controller_params:
        raw_tg = controller_params["tap_gap_ms"]
        if isinstance(raw_tg, bool) or not isinstance(raw_tg, int) or not 1 <= raw_tg <= 2000:
            raise ValueError(f"TIMED_DIRECTIONAL_TAP_GAP_MS_INVALID: tap_gap_ms={raw_tg!r} must be int in 1..2000")
        effective["tap_gap_ms"] = raw_tg
        applied["tap_gap_ms"] = raw_tg
    return effective, applied
