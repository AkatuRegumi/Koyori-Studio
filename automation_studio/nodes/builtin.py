from __future__ import annotations

from dataclasses import replace
import threading
from automation_studio.evidence_resolution import BBOX_ANCHORS
from automation_studio.input_backend_registry import RELATIVE_MOUSE_MOVE, RELATIVE_MOUSE_PARAMS

from .registry import NodeRegistry, build_registry
from .specs import (
    EXECUTION_CONTEXT_CANONICAL_COMPILE,
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
    EXECUTION_CONTEXT_MANUAL_PREVIEW,
    EXECUTION_CONTEXT_SELF_CHECK,
    ExecutionContextCompatibility,
    AuthoringRequirement,
    NodeSpec,
    ParamSpec,
    PortSpec,
    RuntimeMapping,
)
from .task_flow import task_flow_specs
from automation_studio.ocr_languages import OCR_LANGUAGE_PRESET_VALUES
from automation_studio.behavior_profile import BEHAVIOR_PROFILE_RESOURCE_TYPE
from automation_studio.route_profile import ROUTE_PROFILE_RESOURCE_TYPE, ROUTE_PROFILE_EVALUATOR_OP
from automation_studio.decision_profile_stack import DECISION_PROFILE_STACK_RESOURCE_TYPE, DECISION_PROFILE_STACK_OP
from automation_studio.encounter_state import ENCOUNTER_STATE_OP
from automation_studio.visual_aim import CAMERA_NAVIGATION_OP, VISUAL_AIM_NUMERIC_PARAMS, VISUAL_AIM_STEP_OP
from automation_studio.weighted_action_pool import POOL_TYPE, RESET_SPEC, SELECT_SPEC
from automation_studio.minimap_grid_navigation import (
    MINIMAP_GRID_RESOURCE_TYPE,
    MINIMAP_RESET_OP,
    MINIMAP_RESET_SPEC,
    MINIMAP_ROUTE_OP,
    MINIMAP_ROUTE_SPEC,
)
from automation_studio.runtime_plan.ocr_runtime import OCR_WATCHER_MONITOR_LIMITED_CONTRACT, OCR_WATCHER_OP
from automation_studio.runtime_plan.structured_data_runtime import (
    MAX_STRUCTURED_DATA_ASSOCIATION_COMPARISONS,
    MAX_STRUCTURED_DATA_OBJECT_FIELDS,
    MAX_STRUCTURED_DATA_RESULT_LIMIT,
    MAX_STRUCTURED_DATA_SCAN_LIMIT,
    MAX_STRUCTURED_DATA_TEXT_LENGTH,
    STRUCTURED_DATA_RUNTIME_CONTRACT,
)
from automation_studio.runtime_plan.yolo_runtime import (
    YOLO_RUNTIME_FOUNDATION_CONTRACT,
    YOLO_RUNTIME_OP,
    YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
    YOLO_WATCHER_OP,
)


def _exec_in() -> PortSpec:
    return PortSpec("exec_in", "执行", "exec", "input", "exec")


def _success() -> PortSpec:
    return PortSpec("success", "成功", "exec", "output", "exec")


def _failure() -> PortSpec:
    return PortSpec("failure", "失败", "exec", "output", "exec")


def _recognition_result() -> PortSpec:
    return PortSpec("result", "识别结果", "recognition_result", "output", "data")


def _recognition_result_input(name: str = "recognition", label: str = "识别结果", required: bool = True) -> PortSpec:
    return PortSpec(name, label, "recognition_result", "input", "data", required=required, description="RecognitionResult v1：由 TemplateMatch / ColorMatch / MultiColorMatch / 未来 YOLO/OCR 识别节点输出。")


def _bool_input(name: str = "condition", label: str = "条件", required: bool = False) -> PortSpec:
    return PortSpec(name, label, "bool", "input", "data", required=required)


def _bool_output(name: str = "result", label: str = "布尔结果") -> PortSpec:
    return PortSpec(name, label, "bool", "output", "data")


def _string_input(name: str = "value", label: str = "值", required: bool = False) -> PortSpec:
    return PortSpec(name, label, "string", "input", "data", required=required)


def _string_output(name: str = "value", label: str = "值") -> PortSpec:
    return PortSpec(name, label, "string", "output", "data")


def _number_input(name: str = "value", label: str = "数值", required: bool = False) -> PortSpec:
    return PortSpec(name, label, "number", "input", "data", required=required)


def _number_output(name: str = "value", label: str = "数值") -> PortSpec:
    return PortSpec(name, label, "number", "output", "data")


def _any_input(name: str = "value", label: str = "值", required: bool = False) -> PortSpec:
    return PortSpec(name, label, "any", "input", "data", required=required)


def _any_output(name: str = "value", label: str = "值") -> PortSpec:
    return PortSpec(
        name,
        label,
        "any",
        "output",
        "data",
        type_policy="dynamic_source",
    )


def _pure_blueprint_execution_compatibility() -> ExecutionContextCompatibility:
    """Compatibility for nodes whose semantics are fully Runner-local.

    These nodes compile through the standard Blueprint v2 path, flatten through
    canonical SubBlueprint composition, execute in the unique Runner, and need
    no product host service. Manual preview remains intentionally undeclared.
    """

    return ExecutionContextCompatibility(
        supported_contexts=(
            EXECUTION_CONTEXT_CANONICAL_COMPILE,
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
            EXECUTION_CONTEXT_SELF_CHECK,
        ),
    )


def _pure_data_execution_compatibility() -> ExecutionContextCompatibility:
    return _pure_blueprint_execution_compatibility()


def _passive_resource_execution_compatibility() -> ExecutionContextCompatibility:
    """Compatibility for passive Blueprint resource/reference nodes.

    These nodes are authoring/compile-time facts: they materialize typed
    RuntimeResource/reference data but do not execute, acquire host services,
    grant permissions, or own per-consumer admission policy. Consumer nodes
    remain responsible for their own host-capability requirements.
    """

    return ExecutionContextCompatibility(
        supported_contexts=(
            EXECUTION_CONTEXT_CANONICAL_COMPILE,
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
            EXECUTION_CONTEXT_SELF_CHECK,
        ),
    )


def _classic_vision_probe_execution_compatibility() -> ExecutionContextCompatibility:
    """Compatibility for synchronous classic vision probe nodes.

    Canonical live-product execution must receive one host-owned probe_executor.
    Self-check may keep the Runner's explicit mock semantics, but mock/self-check
    never satisfies live-product admission. Watcher/Monitor families are not
    covered by this helper.
    """

    return ExecutionContextCompatibility(
        supported_contexts=(
            EXECUTION_CONTEXT_CANONICAL_COMPILE,
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
            EXECUTION_CONTEXT_SELF_CHECK,
        ),
        required_host_capabilities_by_context={
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT: ("probe_executor",),
        },
    )


def _yolo_execution_compatibility() -> ExecutionContextCompatibility:
    return ExecutionContextCompatibility(
        supported_contexts=(
            EXECUTION_CONTEXT_CANONICAL_COMPILE,
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            EXECUTION_CONTEXT_SELF_CHECK,
        ),
        required_host_capabilities_by_context={
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT: ("yolo_executor",),
        },
    )


def _classic_watcher_execution_compatibility() -> ExecutionContextCompatibility:
    """Live watchers require their own real probe, never a mock/sync-probe assumption."""
    return ExecutionContextCompatibility(
        supported_contexts=(EXECUTION_CONTEXT_CANONICAL_COMPILE,
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
            EXECUTION_CONTEXT_SELF_CHECK),
        required_host_capabilities_by_context={
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT: ("watcher_probe_executor",)},
    )


def _canonical_input_execution_compatibility() -> ExecutionContextCompatibility:
    """Compatibility for canonical Blueprint input-action consumers.

    The unique Runner consumes one host-owned input_executor surface for
    canonical live-product actuation. Runner-local dry-run/self-check semantics
    remain available without that capability, but they do not count as live
    product actuation admission. Backend selection, privilege/focus checks,
    InputOwnership and run-scoped authorization remain product-host concerns.
    """

    return ExecutionContextCompatibility(
        supported_contexts=(
            EXECUTION_CONTEXT_CANONICAL_COMPILE,
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
            EXECUTION_CONTEXT_SELF_CHECK,
        ),
        required_host_capabilities_by_context={
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT: ("input_executor",),
        },
    )

def _timer_output(name: str = "timer", label: str = "计时器") -> PortSpec:
    return PortSpec(name, label, "timer", "output", "data")


def _template_input(required: bool = True) -> PortSpec:
    return PortSpec("template", "模板图", "template_image", "input", "resource", required=required)


def _template_candidates_input() -> PortSpec:
    return PortSpec(
        "templates",
        "模板候选",
        "template_image",
        "input",
        "resource",
        required=False,
        multiple=True,
        description="MultiTemplateMatch v2：可连接多个 resource.template_image 到同一个 templates 输入端口；每根 templates 连线可拥有独立 binding_options（如 priority），资源/引用节点不拥有消费优先级。",
    )


def _region_input() -> PortSpec:
    return PortSpec("region", "区域", "region", "input", "resource", required=False)


def _capture_source_input() -> PortSpec:
    return PortSpec("capture_source", "截图源", "capture_source", "input", "resource", required=False)


def _capture_transport_input() -> PortSpec:
    return PortSpec(
        "capture_transport",
        "截图传输",
        "capture_transport",
        "input",
        "resource",
        required=False,
        description=(
            "Explicit backend-neutral CaptureTransport resource. CaptureSource defines what is captured; "
            "the transport selects only one host-owned technical provider and forbids silent fallback."
        ),
    )


def _observer_profile_input() -> PortSpec:
    return PortSpec(
        "observer_profile",
        "观察器配置",
        "observer_profile",
        "input",
        "resource",
        required=False,
        description="First-class saved observer profile. The standard compiler resolves it into the existing SceneState profile contract.",
    )


def _evidence_resolution_profile_input() -> PortSpec:
    return PortSpec(
        "evidence_resolution_profile",
        "证据解析配置",
        "evidence_resolution_profile",
        "input",
        "resource",
        required=False,
        description="Saved freshness/provenance admission profile for resolved evidence.",
    )


def _evidence_fusion_profile_input() -> PortSpec:
    return PortSpec(
        "evidence_fusion_profile",
        "证据融合配置",
        "evidence_fusion_profile",
        "input",
        "resource",
        required=False,
        description="Saved deterministic multi-source evidence fusion profile.",
    )


def _temporal_scene_profile_input() -> PortSpec:
    return PortSpec(
        "temporal_scene_profile",
        "时序场景配置",
        "temporal_scene_profile",
        "input",
        "resource",
        required=False,
        description="Saved optional temporal identity/continuity profile.",
    )




def _scene_context_classifier_profile_input() -> PortSpec:
    return PortSpec(
        "scene_context_classifier_profile",
        "场景上下文分类配置",
        "scene_context_classifier_profile",
        "input",
        "resource",
        required=False,
        description="Saved read-only scene/room/phase classifier profile driven by neutral observer signals.",
    )

def _output_transport_input() -> PortSpec:
    return PortSpec(
        "output_transport",
        "输出传输",
        "output_transport",
        "input",
        "resource",
        required=False,
        description=(
            "Explicit backend-neutral OutputTransport resource. Policy controls permission and budgets; "
            "the transport selects only one host-owned InputService backend and forbids silent fallback. "
            "For canonical supervised desktop real input this binding is conditionally REQUIRED exactly once per input consumer; "
            "different consumers may bind different transports."
        ),
    )


def _supervised_desktop_io_policy_input() -> PortSpec:
    return PortSpec(
        "supervised_desktop_io_policy",
        "监督式桌面 I/O 策略",
        "supervised_desktop_io_policy",
        "input",
        "resource",
        required=False,
        description=(
            "P1B 正式准入资源。连接后，该输入动作只能由同一 canonical product path 在"
            "一次 run 范围内按动作/时间预算、fresh ActionTarget、InputOwnership、"
            "Emergency Stop 与 Human Takeover 门控执行。资源本身不授予永久输入权限。"
            "canonical supervised desktop real input 下此绑定为条件必需；同一 supervised run 使用唯一 policy authority。"
        ),
    )


def _color_point_set_input(name: str = "color_points", label: str = "颜色点", required: bool = False) -> PortSpec:
    return PortSpec(
        name,
        label,
        "color_point_set",
        "input",
        "resource",
        required=required,
        description=(
            "颜色点资源输入。color_match / wait_color_match 使用第一个启用点作为单点采样；"
            "multi_color_match / wait_multi_color_match 使用整个点集。未连接时回退到节点参数 mock_x/mock_y/color。"
        ),
    )


def _action_target_input() -> PortSpec:
    return PortSpec(
        "target",
        "动作目标",
        "action_target",
        "input",
        "data",
        required=False,
        description=(
            "Strict Port Contract：此端口只接收 ActionTarget v1。"
            "识别结果必须先经过 target.from_recognition；Watcher/Monitor 结果必须先经过 target.from_watcher_event。"
        ),
    )


def _action_target_v1_input(name: str = "target", label: str = "动作目标", required: bool = True) -> PortSpec:
    return PortSpec(name, label, "action_target", "input", "data", required=required, description="ActionTarget v1：统一动作目标，可由 target.point / target.from_resource_point / target.from_recognition / 未来 YOLO/OCR 转换节点输出。")


def _action_target_v1_output(name: str = "target", label: str = "动作目标") -> PortSpec:
    return PortSpec(name, label, "action_target", "output", "data", description="ActionTarget v1：包含坐标空间、x/y、来源节点与调试元数据。")

def _input_action_outputs() -> list[PortSpec]:
    return [
        _success(),
        PortSpec(
            "cancelled_before_issue",
            "派发前取消",
            "exec",
            "output",
            "exec",
            description=(
                "OutputTransport 在原子输入 issued 边界前重新检查源帧年龄、deadline、代际与目标状态；"
                "失败时不发送输入并从此端口重新观察/仲裁。"
            ),
        ),
        _failure(),
        PortSpec(
            "action_receipt",
            "动作回执",
            "action_receipt",
            "output",
            "data",
            description=(
                "本次 InputService / 监督式桌面 I/O 的原子动作结果。包含单调时钟动作锚点，"
                "可显式连接 perception.await_fresh_observation；不代表动作效果验证成功。"
            ),
        ),
    ]

def _condition_result_output(name: str = "condition_result", label: str = "条件结果") -> PortSpec:
    return PortSpec(name, label, "condition_result", "output", "data", description="ConditionResult v1：条件评估摘要，只作为数据输出，不调度流程。")


def _condition_result_input(name: str = "condition_result", label: str = "条件结果", required: bool = True) -> PortSpec:
    return PortSpec(name, label, "condition_result", "input", "data", required=required, description="ConditionResult v1：由 condition.* / logic.condition_group 输出，用于调试和后续路由。")


def _condition_group_params(case_count: int = 5) -> list[ParamSpec]:
    params: list[ParamSpec] = [
        ParamSpec("evaluation_mode", "评估模式", "choice", default="priority", choices=["priority", "order"], description="priority=按优先级从高到低；order=按 case_1..case_5 顺序。"),
    ]
    for i in range(1, case_count + 1):
        prefix = f"case_{i}"
        params.extend([
            ParamSpec(f"{prefix}_enabled", f"Case {i} 启用", "bool", default=False),
            ParamSpec(f"{prefix}_name", f"Case {i} 名称", "string", default=f"case_{i}"),
            ParamSpec(
                f"{prefix}_type",
                f"Case {i} 类型",
                "choice",
                default="bool",
                choices=["bool", "expression", "recognition_result", "template_match", "color_match", "action_target_exists"],
                description="流程输出只走 case_i；数据输出通过 condition_result / recognition_result / action_target 单独端口。V4.15.9.5 起新建条件组不再默认 Case 1=True，避免未接线时误命中。",
            ),
            ParamSpec(f"{prefix}_priority", f"Case {i} 优先级", "int", default=(100 - i), min_value=-9999),
            ParamSpec(f"{prefix}_bool", f"Case {i} 布尔默认", "bool", default=False),
            ParamSpec(f"{prefix}_expression", f"Case {i} 表达式", "string", default="False"),
            ParamSpec(f"{prefix}_min_score", f"Case {i} 最低分", "float", default=0.85, min_value=0.0, max_value=1.0),
            ParamSpec(f"{prefix}_mock_hit", f"Case {i} 模拟命中", "bool", default=False),
            ParamSpec(f"{prefix}_mock_score", f"Case {i} 模拟分数", "float", default=0.0, min_value=0.0, max_value=1.0),
            ParamSpec(f"{prefix}_mock_x", f"Case {i} 模拟 X", "int", default=320),
            ParamSpec(f"{prefix}_mock_y", f"Case {i} 模拟 Y", "int", default=180),
            ParamSpec(f"{prefix}_mock_width", f"Case {i} 模拟框宽", "int", default=40, min_value=0),
            ParamSpec(f"{prefix}_mock_height", f"Case {i} 模拟框高", "int", default=30, min_value=0),
            ParamSpec(f"{prefix}_coordinate_space", f"Case {i} 坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
        ])
    return params


def _condition_case_bool_inputs(case_count: int = 5) -> list[PortSpec]:
    return [PortSpec(f"case_{i}_bool", f"Case {i} 布尔输入", "bool", "input", "data", required=False) for i in range(1, case_count + 1)]


def _condition_case_exec_outputs(case_count: int = 5) -> list[PortSpec]:
    return [PortSpec(f"case_{i}", f"Case {i}", "exec", "output", "exec") for i in range(1, case_count + 1)]



def _wait_any_params(condition_count: int = 5) -> list[ParamSpec]:
    params: list[ParamSpec] = [
        ParamSpec("evaluation_mode", "评估顺序", "choice", default="priority", choices=["priority", "order"], description="priority=按优先级从高到低；order=按 condition_1..condition_5 顺序。"),
        ParamSpec("timeout_ms", "超时毫秒", "int", default=1000, min_value=0, description="等待任意条件的最大等待时间；0 表示只检查一轮。"),
        ParamSpec("interval_ms", "轮询毫秒", "int", default=100, min_value=0, description="每轮条件检查之间的间隔；0 表示不重复轮询。"),
        ParamSpec("max_attempts", "最多轮询次数", "int", default=0, min_value=0, description="0 表示按 timeout/interval 自动计算；用于防止极端配置导致过多轮询。"),
    ]
    for i in range(1, condition_count + 1):
        prefix = f"condition_{i}"
        params.extend([
            ParamSpec(f"{prefix}_enabled", f"条件 {i} 启用", "bool", default=False),
            ParamSpec(f"{prefix}_name", f"条件 {i} 名称", "string", default=f"condition_{i}"),
            ParamSpec(
                f"{prefix}_type",
                f"条件 {i} 类型",
                "choice",
                default="bool",
                choices=["bool", "expression", "recognition_result", "action_target_exists"],
                description="WaitAny v2 推荐连接外部 predicate graph 到 condition_i_bool；默认值均为 False，避免未接线误命中。",
            ),
            ParamSpec(f"{prefix}_priority", f"条件 {i} 优先级", "int", default=(100 - i), min_value=-9999),
            ParamSpec(f"{prefix}_bool", f"条件 {i} 布尔默认", "bool", default=False),
            ParamSpec(f"{prefix}_expression", f"条件 {i} 表达式", "string", default="False"),
            ParamSpec(f"{prefix}_min_score", f"条件 {i} 最低分", "float", default=0.85, min_value=0.0, max_value=1.0),
        ])
    return params


def _wait_any_condition_bool_inputs(condition_count: int = 5) -> list[PortSpec]:
    return [PortSpec(f"condition_{i}_bool", f"条件 {i} 布尔输入", "bool", "input", "data", required=False) for i in range(1, condition_count + 1)]

def _point_resource_input(name: str = "point", label: str = "点资源", required: bool = True) -> PortSpec:
    return PortSpec(name, label, "point", "input", "resource", required=required, description="显式点资源，通常来自 resource.point。")


def _coordinate_space_choices(include_source: bool = False) -> list[str]:
    choices = ["screen", "window_client", "capture", "region"]
    if include_source:
        choices.append("source")
    return choices


def _probe_params() -> list[ParamSpec]:
    """Common simulator parameters for clean RuntimePlan smoke tests.

    These are explicit v2 params, not legacy fallback. They let the minimal
    runner validate control-flow before real capture/vision services are wired.
    """
    return [
        ParamSpec("threshold", "阈值", "float", default=0.85, min_value=0.0, max_value=1.0),
        ParamSpec("mock_hit", "模拟命中", "bool", default=True),
        ParamSpec("mock_score", "模拟分数", "float", default=1.0, min_value=0.0, max_value=1.0),
        ParamSpec("mock_x", "模拟X", "int", default=0),
        ParamSpec("mock_y", "模拟Y", "int", default=0),
        ParamSpec("mock_width", "模拟框宽", "int", default=0, min_value=0),
        ParamSpec("mock_height", "模拟框高", "int", default=0, min_value=0),
    ]




def _watcher_lifecycle_params() -> list[ParamSpec]:
    return [
        ParamSpec("timeout", "超时秒", "float", default=0.0, min_value=0.0, description="0 表示保持 V4.15.1 的单次检测；大于 0 时在超时前按 interval 轮询。"),
        ParamSpec("interval", "轮询间隔秒", "float", default=0.1, min_value=0.0, description="Watcher v2 轮询间隔。interval=0 表示不重复轮询。"),
        ParamSpec("stable_hits", "稳定命中次数", "int", default=1, min_value=1, description="连续命中多少次后才算 Watcher found。"),
        ParamSpec("cooldown", "冷却秒", "float", default=0.0, min_value=0.0, description="命中后进入冷却期；冷却期间同名 Watcher 不重复触发。"),
        ParamSpec("rearm_on_disappear", "消失后重新武装", "bool", default=False, description="启用后，Watcher 命中后会解除武装，必须先观察到目标消失才允许再次触发。"),
    ]


def _watcher_scope_params() -> list[ParamSpec]:
    return [
        ParamSpec("scope", "Watcher 作用域", "string", default="", description="V4.17.3：留空保持旧 watcher 行为；填写 menu/battle/global 时按 scope_policy 与当前 active_scope 做本地 gate。"),
        ParamSpec("scope_policy", "作用域策略", "choice", default="explicit_or_any", choices=["explicit_or_any", "active_scope", "active_scope_or_global", "global_only"], description="explicit_or_any=旧兼容，空 scope 不拦；active_scope=只允许当前 active_scope；active_scope_or_global=当前 active_scope 或 global；global_only=只允许 global。"),
    ]


def _monitor_scope_params() -> list[ParamSpec]:
    return [
        ParamSpec("scope", "Monitor 作用域", "string", default="", description="V4.17.3：留空保持旧 monitor 行为；填写后会和连接的 watcher_result scope 以及当前 active_scope 一起 gate。"),
        ParamSpec("scope_policy", "作用域策略", "choice", default="explicit_or_any", choices=["explicit_or_any", "active_scope", "active_scope_or_global", "global_only"], description="explicit_or_any=旧兼容，空 scope 不拦；active_scope=只允许当前 active_scope；active_scope_or_global=当前 active_scope 或 global；global_only=只允许 global。"),
    ]


def _build_builtin_specs() -> tuple[NodeSpec, ...]:
    from automation_studio.subblueprint_gateways import subblueprint_gateway_specs
    specs = [
        *subblueprint_gateway_specs(),
        *task_flow_specs(),
        # ------------------------------------------------------------------
        # Core
        # ------------------------------------------------------------------
        NodeSpec(
            spec_id="core.start",
            label="开始",
            category="基础",
            description="Blueprint v2 流程起点标记，编译后为空操作入口节点。",
            outputs=[_success()],
            capabilities=["entry", "no_screen_change"],
            role_tags=["entry"],
            runtime=RuntimeMapping(op="noop", task_type="diagnostic"),
            card_rows=["Spec: 开始", "动作: Noop"],
            execution_compatibility=ExecutionContextCompatibility(
                supported_contexts=(
                    EXECUTION_CONTEXT_CANONICAL_COMPILE,
                    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
                    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
                    EXECUTION_CONTEXT_SELF_CHECK,
                ),
            ),
        ),
        NodeSpec(
            spec_id="core.log",
            label="日志",
            category="基础",
            description="向运行日志输出一条调试或状态消息。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure()],
            params=[ParamSpec("message", "文本", "string", default="hello", description="Message to print.")],
            capabilities=["debug", "no_screen_change", "safe_to_retry"],
            role_tags=["action", "debug"],
            runtime=RuntimeMapping(op="log", task_type="diagnostic"),
            card_rows=["Spec: 日志", "动作: Log"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="core.fail",
            label="终止失败",
            category="基础",
            description="以显式失败终态立即结束当前正式 RuntimePlan 运行。",
            inputs=[_exec_in()],
            outputs=[],
            params=[ParamSpec("reason", "失败原因", "string", default="EXPLICIT_TERMINAL_FAILURE")],
            capabilities=["terminal_failure", "no_screen_change"],
            role_tags=["terminal", "failure"],
            runtime=RuntimeMapping(op="terminal_fail", task_type="diagnostic"),
            card_rows=["Spec: 终止失败", "动作: Explicit terminal failure"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="core.wait",
            label="等待",
            category="基础",
            description="按设定的固定秒数休眠等待。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure()],
            params=[ParamSpec("seconds", "秒", "float", default=1.0, min_value=0.0, description="Wait duration.")],
            capabilities=["consumes_time", "no_screen_change", "safe_to_retry"],
            role_tags=["action", "wait"],
            runtime=RuntimeMapping(op="wait", task_type="wait"),
            card_rows=["Spec: 等待", "动作: Wait"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="perception.await_fresh_observation",
            label="等待新鲜观察",
            category="感知",
            description=(
                "在显式动作回执之后，于同一唯一 Runner 内等待比动作生效时刻更晚的新鲜 SceneState，保持代次一致但不判定业务成功。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("action_receipt", "动作回执", "action_receipt", "input", "data", required=True),
                PortSpec(
                    "reference_scene_state",
                    "参考场景状态",
                    "scene_state",
                    "input",
                    "data",
                    required=False,
                    description="可选：为键盘等无 ActionTarget 动作提供动作前的捕获代际身份。",
                ),
            ],
            outputs=[
                _success(),
                PortSpec("timeout", "超时", "exec", "output", "exec"),
                _failure(),
                PortSpec("scene_state", "新鲜场景状态", "scene_state", "output", "data"),
                PortSpec("frame_manifest", "帧清单", "json", "output", "data", authoring_role="diagnostic_only", description="只读诊断清单；正式后续决策应消费 scene_state。"),
                PortSpec("barrier_result", "观察屏障结果", "observation_barrier_result", "output", "data"),
                _bool_output("fresh", "新鲜观察"),
            ],
            params=[
                ParamSpec("timeout_ms", "超时毫秒", "int", default=1000, min_value=0),
                ParamSpec("minimum_delta_ms", "动作后最小时间差毫秒", "float", default=0.0, min_value=0.0),
                ParamSpec("require_same_generation", "要求同一捕获代际", "bool", default=True),
                ParamSpec(
                    "prefetch_for_next_scene_source",
                    "供下一场景源复用",
                    "bool",
                    default=True,
                    description="成功后由同一 SceneState provider 仅复用一次，避免下一节点重复捕获；不改变 SceneState 内容。",
                ),
            ],
            capabilities=[
                "observation_barrier",
                "post_action_causality",
                "fresh_frame_required",
                "same_generation_guard",
                "host_capability",
                "no_input",
                "no_verification_authority",
                "single_runner_wait",
            ],
            role_tags=["perception", "wait", "freshness", "host_boundary"],
            runtime=RuntimeMapping(op="await_fresh_observation", task_type="wait"),
            card_rows=["Spec: Fresh Observation Barrier", "因果: ActionReceipt -> newer SceneState"],
        ),
        NodeSpec(
            spec_id="perception.verify_action_effect",
            label="验证动作效果",
            category="感知",
            description=(
                "在动作成功回执与后置 SceneState 基础上验证声明的通用效果；尚未生效时沿观察屏障持续等待更新帧，直至验证通过或超时，不发送输入。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("action_receipt", "动作回执", "action_receipt", "input", "data", required=True),
                _action_target_v1_input("action_target", "动作目标", required=False),
                PortSpec("admission_result", "派发准入结果", "intent_dispatch_admission_result", "input", "data", required=False, description="可选：从正式 Intent Dispatch Admission 结果中读取已派发 ActionTarget。"),
                PortSpec("scene_state", "动作后场景状态", "scene_state", "input", "data", required=True),
            ],
            outputs=[
                _success(),
                PortSpec("timeout", "超时", "exec", "output", "exec"),
                _failure(),
                PortSpec("scene_state", "已验证场景状态", "scene_state", "output", "data"),
                PortSpec("verification_result", "效果验证结果", "action_effect_verification_result", "output", "data"),
                _bool_output("verified", "效果已验证"),
            ],
            params=[
                ParamSpec(
                    "effect_kind",
                    "效果类型",
                    "choice",
                    default="target_absent",
                    choices=["target_absent", "target_present", "scene_path_equals", "scene_path_not_equals"],
                ),
                ParamSpec("scene_path", "场景路径", "string", default=""),
                ParamSpec("expected_value", "期望值", "json", default=None),
                ParamSpec("timeout_ms", "验证超时毫秒", "int", default=1200, min_value=0),
                ParamSpec("require_same_generation", "要求同一捕获代际", "bool", default=True),
                ParamSpec("prefetch_for_next_scene_source", "供下一场景源复用", "bool", default=True),
                ParamSpec("change_signature", "已复验的变化特征", "json", default=None),
                ParamSpec("calibration_only", "仅测量变化，不确认效果", "bool", default=False),
                ParamSpec("calibration_source", "本次测量节点", "string", default=""),
                ParamSpec("visibility_path", "效果可见性布尔事实（可选）", "string", default=""),
            ],
            capabilities=[
                "post_action_effect_verification",
                "receipt_anchored",
                "progressively_newer_observation",
                "same_generation_guard",
                "no_input",
                "single_runner_wait",
            ],
            role_tags=["perception", "verification", "wait", "host_boundary"],
            runtime=RuntimeMapping(op="verify_action_effect", task_type="wait"),
            card_rows=["Spec: Action Effect Verification", "语义: Freshness != Effect success"],
        ),
        NodeSpec(
            spec_id="data.literal",
            label="数据字面量",
            category="数据",
            description=(
                "通用蓝图常量数据源，通过标准 Runner 输出 JSON 兼容数据，用于配置、回放或参数传递，无输入或采集权限。"
            ),
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), PortSpec("value", "值", "any", "output", "data", type_policy="dynamic_source")],
            params=[ParamSpec("value", "值", "json", default=None)],
            capabilities=["pure_data", "saved_project_value", "no_input", "no_screen_change"],
            role_tags=["data", "literal", "diagnostic"],
            runtime=RuntimeMapping(op="data_literal", task_type="diagnostic"),
            card_rows=["Spec: Data Literal", "执行: Runner data output / zero input"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.parse_scalar",
            label="标量解析",
            category="数据",
            description=(
                "将运行期标量解析为显式的字符串、整数、浮点数或布尔值；纯本地有界转换，不使用 eval 或外部采集。"
            ),
            inputs=[
                _exec_in(),
                _any_input("value", "运行时标量", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                _any_output("value", "解析值"),
                _bool_output("ok", "解析成功"),
                _string_output("parsed_type", "目标类型"),
                _bool_output("used_default", "使用默认值"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec(
                    "target_type",
                    "目标类型",
                    "choice",
                    default="string",
                    choices=["string", "integer", "float", "boolean"],
                    description="显式目标标量类型；数字解析使用 locale-neutral 语法。",
                ),
                ParamSpec(
                    "trim_whitespace",
                    "去除首尾空白",
                    "bool",
                    default=True,
                    description="仅对文本输入应用；关闭后空白属于原始文本的一部分。",
                ),
                ParamSpec(
                    "empty_policy",
                    "空值策略",
                    "choice",
                    default="failure",
                    choices=["failure", "default"],
                ),
                ParamSpec(
                    "invalid_policy",
                    "无效值策略",
                    "choice",
                    default="failure",
                    choices=["failure", "default"],
                ),
                ParamSpec(
                    "default_value",
                    "默认值",
                    "json",
                    default=None,
                    description="仅 policy=default 时使用，并再次按目标类型验证。",
                ),
                ParamSpec(
                    "max_chars",
                    "最大文本长度",
                    "int",
                    default=4096,
                    min_value=1,
                    max_value=MAX_STRUCTURED_DATA_TEXT_LENGTH,
                    description="对文本输入施加硬上限，避免无界解析。",
                ),
            ],
            capabilities=[
                "pure_data",
                "structured_data",
                "scalar_parse",
                "runtime_value_transform",
                STRUCTURED_DATA_RUNTIME_CONTRACT,
                "no_input",
                "no_screen_change",
                "safe_to_retry",
                "subscription_consumer_only",
            ],
            role_tags=["data", "structured", "parse", "scalar"],
            runtime=RuntimeMapping(op="data_parse_scalar", task_type="diagnostic"),
            card_rows=["Spec: Scalar Parse", "转换: bounded / locale-neutral / no eval"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.object_set",
            label="对象字段构造",
            category="数据",
            description=(
                "基于输入对象复制并写入指定字段键，输出新的 JSON 兼容对象（不原地修改原对象），显式约束重名策略与字段上限。"
            ),
            inputs=[
                _exec_in(),
                _any_input("object", "基础对象", required=False),
                _any_input("value", "字段值", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                _any_output("object", "对象"),
                _number_output("field_count", "字段数量"),
                _bool_output("replaced", "覆盖已有字段"),
                _bool_output("kept_existing", "保留已有字段"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec(
                    "key",
                    "字段键",
                    "string",
                    default="field",
                    description="一个精确字段名；不接受点号路径、首尾空白或空键。",
                ),
                ParamSpec(
                    "duplicate_policy",
                    "重复字段策略",
                    "choice",
                    default="failure",
                    choices=["failure", "overwrite", "keep_existing"],
                ),
                ParamSpec(
                    "max_fields",
                    "最大字段数量",
                    "int",
                    default=64,
                    min_value=1,
                    max_value=MAX_STRUCTURED_DATA_OBJECT_FIELDS,
                ),
            ],
            capabilities=[
                "pure_data",
                "structured_data",
                "record_construction",
                "runtime_value_transform",
                "bounded_object",
                STRUCTURED_DATA_RUNTIME_CONTRACT,
                "no_input",
                "no_screen_change",
                "safe_to_retry",
                "subscription_consumer_only",
            ],
            role_tags=["data", "structured", "object", "record", "construct"],
            runtime=RuntimeMapping(op="data_object_set", task_type="diagnostic"),
            card_rows=["Spec: Object Set", "构造: copied / bounded / JSON-compatible"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.object_get",
            label="对象字段读取",
            category="数据",
            description=(
                "使用有界点路径语法读取结构化对象的指定字段（不执行 Python 表达式），缺失时按策略失败或返回默认值。"
            ),
            inputs=[_exec_in(), _any_input("value", "对象 / 结构值", required=True)],
            outputs=[
                _success(),
                _failure(),
                _any_output("value", "字段值"),
                _bool_output("found", "已找到"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec("path", "字段路径", "string", default="", description="点号路径，例如 box.center_x；$ 或空字符串表示根值。"),
                ParamSpec("missing_policy", "缺失策略", "choice", default="failure", choices=["failure", "default"]),
                ParamSpec("default_value", "默认值", "json", default=None),
            ],
            capabilities=["pure_data", "structured_data", STRUCTURED_DATA_RUNTIME_CONTRACT, "no_input", "no_screen_change", "safe_to_retry"],
            role_tags=["data", "structured", "object"],
            runtime=RuntimeMapping(op="data_object_get", task_type="diagnostic"),
            card_rows=["Spec: Object Get", "路径: bounded dot-path / no eval"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.collection_info",
            label="集合信息",
            category="数据",
            description="只读获取集合的长度与是否为空，不遍历也不修改原集合。",
            inputs=[_exec_in(), _any_input("collection", "集合", required=True)],
            outputs=[
                _success(),
                _failure(),
                _number_output("length", "长度"),
                _bool_output("empty", "为空"),
                _string_output("error_code", "错误代码"),
            ],
            params=[],
            capabilities=["pure_data", "structured_data", STRUCTURED_DATA_RUNTIME_CONTRACT, "no_input", "no_screen_change", "safe_to_retry"],
            role_tags=["data", "structured", "collection"],
            runtime=RuntimeMapping(op="data_collection_info", task_type="diagnostic"),
            card_rows=["Spec: Collection Info", "输出: length / empty"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.collection_get",
            label="集合索引读取",
            category="数据",
            description=(
                "按显式索引读取集合中的单个元素；默认禁用负索引，越界时按策略报错或返回默认值。"
            ),
            inputs=[
                _exec_in(),
                _any_input("collection", "集合", required=True),
                _number_input("index", "动态索引", required=False),
            ],
            outputs=[
                _success(),
                _failure(),
                _any_output("item", "元素"),
                _bool_output("found", "已找到"),
                _number_output("index", "实际索引"),
                _number_output("length", "集合长度"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec("index", "默认索引", "int", default=0),
                ParamSpec("allow_negative", "允许负索引", "bool", default=False),
                ParamSpec("out_of_bounds", "越界策略", "choice", default="failure", choices=["failure", "default"]),
                ParamSpec("default_value", "越界默认值", "json", default=None),
            ],
            capabilities=["pure_data", "structured_data", STRUCTURED_DATA_RUNTIME_CONTRACT, "bounded_index", "no_input", "no_screen_change", "safe_to_retry"],
            role_tags=["data", "structured", "collection"],
            runtime=RuntimeMapping(op="data_collection_get", task_type="diagnostic"),
            card_rows=["Spec: Collection Get", "边界: explicit index policy"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.collection_associate_nearest",
            label="集合最近关联",
            category="数据",
            description=(
                "按指定数值坐标路径将两个有界集合中的元素做确定性最近邻配对；纯数据运算，不重新触发采集或识别。"
            ),
            inputs=[
                _exec_in(),
                _any_input("anchors", "锚点集合", required=True),
                _any_input("candidates", "候选集合", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                _any_output("pairs", "关联结果"),
                _number_output("count", "关联数量"),
                _number_output("unmatched_count", "未关联锚点数量"),
                _number_output("comparisons", "比较次数"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec(
                    "metric",
                    "距离度量",
                    "choice",
                    default="absolute_y",
                    choices=["absolute_y", "absolute_x", "euclidean"],
                    description="只使用显式坐标字段；不执行隐式视觉/几何推理。",
                ),
                ParamSpec("anchor_x_path", "锚点 X 路径", "string", default="box.x"),
                ParamSpec("anchor_y_path", "锚点 Y 路径", "string", default="box.y"),
                ParamSpec("candidate_x_path", "候选 X 路径", "string", default="box.x"),
                ParamSpec("candidate_y_path", "候选 Y 路径", "string", default="box.y"),
                ParamSpec(
                    "max_distance",
                    "最大关联距离",
                    "float",
                    default=64.0,
                    min_value=0.0,
                ),
                ParamSpec(
                    "unmatched_policy",
                    "未命中策略",
                    "choice",
                    default="failure",
                    choices=["failure", "skip"],
                ),
                ParamSpec(
                    "reuse_candidates",
                    "允许候选复用",
                    "bool",
                    default=False,
                    description="false 时每个候选最多被一个锚点消费；相同距离按候选原始顺序稳定决胜。",
                ),
                ParamSpec(
                    "max_scan",
                    "每侧最大扫描项",
                    "int",
                    default=256,
                    min_value=1,
                    max_value=MAX_STRUCTURED_DATA_SCAN_LIMIT,
                ),
                ParamSpec(
                    "max_results",
                    "最大关联结果",
                    "int",
                    default=256,
                    min_value=1,
                    max_value=MAX_STRUCTURED_DATA_RESULT_LIMIT,
                ),
                ParamSpec(
                    "max_comparisons",
                    "最大比较次数",
                    "int",
                    default=65536,
                    min_value=1,
                    max_value=MAX_STRUCTURED_DATA_ASSOCIATION_COMPARISONS,
                ),
            ],
            capabilities=[
                "pure_data",
                "structured_data",
                "bounded_collection_association",
                "nearest_spatial_association",
                "runtime_value_transform",
                STRUCTURED_DATA_RUNTIME_CONTRACT,
                "no_input",
                "no_screen_change",
                "safe_to_retry",
                "subscription_consumer_only",
            ],
            role_tags=["data", "structured", "collection", "association", "spatial"],
            runtime=RuntimeMapping(
                op="data_collection_associate_nearest",
                task_type="diagnostic",
            ),
            card_rows=[
                "Spec: Collection Associate Nearest",
                "关联: bounded / deterministic / no producer",
            ],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.collection_find",
            label="集合查找首项",
            category="数据",
            description=(
                "在集合中查找第一个满足通用字段条件的元素；扫描步数受 max_scan 硬性约束，不使用 eval 或回调。"
            ),
            inputs=[
                _exec_in(),
                _any_input("collection", "集合", required=True),
                _any_input("expected", "动态期望值", required=False),
            ],
            outputs=[
                _success(),
                _failure(),
                _any_output("item", "首个命中项"),
                _bool_output("found", "已找到"),
                _number_output("index", "命中索引"),
                _number_output("scanned", "扫描数量"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec("field_path", "字段路径", "string", default=""),
                ParamSpec("operator", "比较操作", "choice", default="equals", choices=["equals", "not_equals", "contains", "not_contains", "exists", "not_exists", "gt", "gte", "lt", "lte"]),
                ParamSpec("expected_value", "默认期望值", "json", default=None),
                ParamSpec("max_scan", "最大扫描项", "int", default=256, min_value=1, max_value=MAX_STRUCTURED_DATA_SCAN_LIMIT),
            ],
            capabilities=["pure_data", "structured_data", "bounded_collection_query", STRUCTURED_DATA_RUNTIME_CONTRACT, "no_input", "no_screen_change", "safe_to_retry"],
            role_tags=["data", "structured", "collection", "query"],
            runtime=RuntimeMapping(op="data_collection_find", task_type="diagnostic"),
            card_rows=["Spec: Collection Find", "扫描: bounded / first match"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.collection_filter",
            label="集合过滤",
            category="数据",
            description=(
                "按通用字段条件筛选结构化集合，扫描量与输出条数均受有界上限约束，超限时失败关闭。"
            ),
            inputs=[
                _exec_in(),
                _any_input("collection", "集合", required=True),
                _any_input("expected", "动态期望值", required=False),
            ],
            outputs=[
                _success(),
                _failure(),
                _any_output("items", "命中集合"),
                _number_output("count", "命中数量"),
                _number_output("scanned", "扫描数量"),
                _bool_output("empty", "结果为空"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec("field_path", "字段路径", "string", default=""),
                ParamSpec("operator", "比较操作", "choice", default="equals", choices=["equals", "not_equals", "contains", "not_contains", "exists", "not_exists", "gt", "gte", "lt", "lte"]),
                ParamSpec("expected_value", "默认期望值", "json", default=None),
                ParamSpec("max_scan", "最大扫描项", "int", default=256, min_value=1, max_value=MAX_STRUCTURED_DATA_SCAN_LIMIT),
                ParamSpec("max_results", "最大结果项", "int", default=256, min_value=1, max_value=MAX_STRUCTURED_DATA_RESULT_LIMIT),
            ],
            capabilities=["pure_data", "structured_data", "bounded_collection_query", STRUCTURED_DATA_RUNTIME_CONTRACT, "no_input", "no_screen_change", "safe_to_retry"],
            role_tags=["data", "structured", "collection", "query"],
            runtime=RuntimeMapping(op="data_collection_filter", task_type="diagnostic"),
            card_rows=["Spec: Collection Filter", "扫描/结果: bounded"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.collection_quantifier",
            label="集合 Any / All",
            category="数据",
            description=(
                "对集合执行有界存在性（any）或全称（all）判定；空集合时 any 为假、all 为真。"
            ),
            inputs=[
                _exec_in(),
                _any_input("collection", "集合", required=True),
                _any_input("expected", "动态期望值", required=False),
            ],
            outputs=[
                _success(),
                _failure(),
                _bool_output("result", "量词结果"),
                _bool_output("matched", "条件成立"),
                _number_output("match_count", "命中数量"),
                _number_output("scanned", "扫描数量"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec("mode", "量词", "choice", default="any", choices=["any", "all"]),
                ParamSpec("field_path", "字段路径", "string", default=""),
                ParamSpec("operator", "比较操作", "choice", default="equals", choices=["equals", "not_equals", "contains", "not_contains", "exists", "not_exists", "gt", "gte", "lt", "lte"]),
                ParamSpec("expected_value", "默认期望值", "json", default=None),
                ParamSpec("max_scan", "最大扫描项", "int", default=256, min_value=1, max_value=MAX_STRUCTURED_DATA_SCAN_LIMIT),
            ],
            capabilities=["pure_data", "structured_data", "bounded_collection_query", STRUCTURED_DATA_RUNTIME_CONTRACT, "no_input", "no_screen_change", "safe_to_retry"],
            role_tags=["data", "structured", "collection", "query", "predicate"],
            runtime=RuntimeMapping(op="data_collection_quantifier", task_type="branch"),
            card_rows=["Spec: Collection Any / All", "扫描: bounded"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.collection_project",
            label="集合字段投影",
            category="数据",
            description=(
                "从集合的每个元素中提取指定字段路径构成新列表；缺失字段按策略报错、跳过或填充默认值。"
            ),
            inputs=[_exec_in(), _any_input("collection", "集合", required=True)],
            outputs=[
                _success(),
                _failure(),
                _any_output("values", "投影值集合"),
                _number_output("count", "结果数量"),
                _number_output("scanned", "扫描数量"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec("field_path", "字段路径", "string", default=""),
                ParamSpec("missing_policy", "缺失策略", "choice", default="failure", choices=["failure", "skip", "default"]),
                ParamSpec("default_value", "默认值", "json", default=None),
                ParamSpec("max_scan", "最大扫描项", "int", default=256, min_value=1, max_value=MAX_STRUCTURED_DATA_SCAN_LIMIT),
                ParamSpec("max_results", "最大结果项", "int", default=256, min_value=1, max_value=MAX_STRUCTURED_DATA_RESULT_LIMIT),
            ],
            capabilities=["pure_data", "structured_data", "bounded_collection_query", STRUCTURED_DATA_RUNTIME_CONTRACT, "no_input", "no_screen_change", "safe_to_retry"],
            role_tags=["data", "structured", "collection", "projection"],
            runtime=RuntimeMapping(op="data_collection_project", task_type="diagnostic"),
            card_rows=["Spec: Collection Project", "路径: bounded dot-path / no eval"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="data.collection_transform_records",
            label="集合记录变换",
            category="数据",
            description=(
                "按声明式字段规则把集合逐项转换为新的 JSON 记录，仅支持有界路径复制与标量解析，无脚本或额外采集。"
            ),
            inputs=[
                _exec_in(),
                _any_input("collection", "集合", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                _any_output("records", "记录集合"),
                _number_output("count", "结果数量"),
                _number_output("scanned", "扫描数量"),
                _number_output("skipped", "跳过记录数量"),
                _number_output("field_count", "每条字段数量"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec(
                    "field_rules",
                    "字段规则",
                    "json",
                    default=[],
                    required=True,
                    description=(
                        "非空 JSON 数组。每项格式：{key, path, transform, missing_policy?, invalid_policy?, "
                        "default_value?, trim_whitespace?}。key 为输出字段；path 为 bounded dot-path；"
                        "transform 仅允许 copy/string/integer/float/boolean。"
                    ),
                ),
                ParamSpec(
                    "missing_policy",
                    "默认缺失策略",
                    "choice",
                    default="failure",
                    choices=["failure", "skip_record", "default"],
                ),
                ParamSpec(
                    "invalid_policy",
                    "默认解析失败策略",
                    "choice",
                    default="failure",
                    choices=["failure", "skip_record", "default"],
                ),
                ParamSpec("max_scan", "最大扫描项", "int", default=256, min_value=1, max_value=MAX_STRUCTURED_DATA_SCAN_LIMIT),
                ParamSpec("max_results", "最大结果项", "int", default=256, min_value=1, max_value=MAX_STRUCTURED_DATA_RESULT_LIMIT),
                ParamSpec("max_fields", "每条最大字段数", "int", default=32, min_value=1, max_value=MAX_STRUCTURED_DATA_OBJECT_FIELDS),
                ParamSpec("max_chars", "标量最大字符数", "int", default=4096, min_value=1, max_value=MAX_STRUCTURED_DATA_TEXT_LENGTH),
            ],
            capabilities=[
                "pure_data",
                "structured_data",
                "bounded_collection_transform",
                "declarative_record_mapping",
                "runtime_value_transform",
                "record_construction",
                STRUCTURED_DATA_RUNTIME_CONTRACT,
                "no_eval",
                "no_callback",
                "no_input",
                "no_screen_change",
                "safe_to_retry",
                "subscription_consumer_only",
            ],
            role_tags=["data", "structured", "collection", "transform", "record"],
            runtime=RuntimeMapping(op="data_collection_transform_records", task_type="diagnostic"),
            card_rows=["Spec: Collection Transform Records", "逐项: bounded declarative field rules / no eval"],
            execution_compatibility=_pure_data_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="workspace.guarded_replace",
            label="受控工作区精确修改",
            category="工具",
            description=(
                "在已授权工作区内执行经产品准入的受控精确文本替换，仅由唯一 Runner 调用受控工作区执行器，禁止模型自带任意路径或 Shell。"
            ),
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), PortSpec("receipt", "修改回执", "json", "output", "data", authoring_role="receipt_or_result_terminal")],
            params=[ParamSpec("request", "受控修改请求", "json", default={})],
            capabilities=["workspace_mutation", "guarded_hash_compare", "atomic_replace", "canonical_runner_service"],
            role_tags=["action", "workspace", "controlled_side_effect"],
            runtime=RuntimeMapping(op="workspace_guarded_replace", task_type="action"),
            card_rows=["Spec: Guarded Workspace Replace", "执行: canonical Runner -> product-owned workspace executor"],
        ),
        NodeSpec(
            spec_id="workspace.run_registered_task",
            label="运行已注册构建/测试任务",
            category="工具",
            description=(
                "在已授权工作区内运行预先注册的构建或测试任务；参数受模式约束，进程超时、取消与隔离由宿主执行器统一管控。"
            ),
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), PortSpec("receipt", "任务回执", "json", "output", "data", authoring_role="receipt_or_result_terminal")],
            params=[ParamSpec("request", "已注册任务请求", "json", default={})],
            capabilities=["registered_build_test", "bounded_process", "process_containment", "canonical_runner_service"],
            role_tags=["action", "build_test", "controlled_side_effect"],
            runtime=RuntimeMapping(op="workspace_run_registered_task", task_type="action"),
            card_rows=["Spec: Registered Workspace Task", "执行: canonical Runner -> product-owned task executor"],
        ),
        NodeSpec(
            spec_id="goal.adapt_natural_language",
            label="自然语言目标适配",
            category="目标适配",
            description=(
                "经由宿主受控适配器将自然语言目标转换为类型化的环境目标请求、目标描述与适配回执；模型输出仍须通过标准准入且无执行权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("user_goal_text", "用户目标文本", "user_goal_text", "input", "data", required=False, description="可选 typed 输入；未连接时使用本节点保存的 text/locale 参数。"),
                PortSpec("goal_adapter_profile", "目标适配配置", "goal_adapter_profile", "input", "resource", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("environment_goal_request", "环境目标请求", "environment_goal_request", "output", "data"),
                PortSpec("target_descriptor", "目标描述符", "target_descriptor", "output", "data"),
                PortSpec("adapter_receipt", "目标适配回执", "goal_adapter_receipt", "output", "data"),
                PortSpec("adaptation_disposition", "适配处置", "string", "output", "data"),
                PortSpec("clarification_request", "澄清请求", "any", "output", "data"),
            ],
            params=[
                ParamSpec("text", "用户目标", "string", default=""),
                ParamSpec(
                    "locale",
                    "语言",
                    "choice",
                    default="zh-CN",
                    choices=["zh-CN", "en-US", "ja-JP"],
                ),
            ],
            capabilities=[
                "natural_language_goal_adapter",
                "saved_user_goal_text_fallback",
                "typed_goal_request",
                "profile_bounded_adapter",
                "schema_constrained_llm_candidate",
                "no_provider_direct_execution",
                "no_input",
                "no_shell",
                "no_memory_write",
                "no_blueprint_mutation",
            ],
            role_tags=["goal_adapter", "natural_language", "diagnostic"],
            runtime=RuntimeMapping(op="goal_adapt_natural_language", task_type="diagnostic"),
            card_rows=[
                "Spec: Natural-language Goal Adapter",
                "输出: GoalRequest / TargetDescriptor / Receipt",
            ],
        ),
        NodeSpec(
            spec_id="goal.admit_adapted_goal",
            label="准入已适配目标",
            category="目标适配",
            description=(
                "校验自然语言目标适配产物的身份、哈希与回执一致性后准入主流程，不解析窗口、不发输入也不修改记忆。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("environment_goal_request", "环境目标请求", "environment_goal_request", "input", "data", required=True),
                PortSpec("target_descriptor", "目标描述符", "target_descriptor", "input", "data", required=True),
                PortSpec("adapter_receipt", "目标适配回执", "goal_adapter_receipt", "input", "data", required=True),
                PortSpec("goal_adapter_profile", "目标适配配置", "goal_adapter_profile", "input", "resource", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("admitted_goal_request", "已准入环境目标请求", "environment_goal_request", "output", "data"),
            ],
            params=[],
            capabilities=[
                "natural_language_goal_admission",
                "typed_receipt_consumer",
                "exact_profile_revalidation",
                "canonical_semantic_goal_identity",
                "identity_hash_linkage_gate",
                "no_input",
                "no_shell",
                "no_memory_write",
                "no_blueprint_mutation",
            ],
            role_tags=["goal_adapter", "goal_admission", "diagnostic"],
            runtime=RuntimeMapping(op="goal_admit_adapted", task_type="diagnostic"),
            card_rows=[
                "Spec: Adapted Goal Admission",
                "输入: GoalRequest + TargetDescriptor + Receipt",
            ],
        ),
        NodeSpec(
            spec_id="goal.bind_admitted_candidate_context",
            label="绑定已准入目标上下文",
            category="目标适配",
            description=(
                "将已准入的环境目标以只读根目标溯源信息附加到候选规则载荷中，不改优先级、效用、策略记忆作用域或输入权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "admitted_goal_request",
                    "已准入环境目标请求",
                    "environment_goal_request",
                    "input",
                    "data",
                    required=True,
                ),
                PortSpec(
                    "rules",
                    "声明式候选规则",
                    "declarative_candidate_rule_list",
                    "input",
                    "data",
                    required=True,
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec(
                    "bound_rules",
                    "已绑定目标上下文的规则",
                    "declarative_candidate_rule_list",
                    "output",
                    "data",
                ),
                PortSpec(
                    "root_goal_context",
                    "根目标上下文",
                    "any",
                    "output",
                    "data",
                    authoring_role="diagnostic_only",
                ),
            ],
            params=[],
            capabilities=[
                "typed_goal_context_projection",
                "candidate_rule_provenance_binding",
                "no_candidate_selection",
                "no_priority_mutation",
                "no_utility_mutation",
                "no_strategy_memory_scope_mutation",
                "no_input",
                "no_shell",
                "no_memory_write",
                "no_blueprint_mutation",
            ],
            role_tags=["goal_adapter", "goal_context", "candidate_provenance"],
            runtime=RuntimeMapping(op="goal_bind_candidate_context", task_type="diagnostic"),
            card_rows=[
                "Spec: Admitted Goal → Candidate Context",
                "投影: Root goal provenance only / zero authority",
            ],
        ),
        NodeSpec(
            spec_id="strategy.select_approved_strategy",
            label="选择已批准策略",
            category="策略记忆",
            description=(
                "只读消费不可变策略记忆快照，仅在已批准策略白名单内确定性重排候选顺序，不修改蓝图、不写记忆也不执行动作。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "goal_request",
                    "环境目标请求",
                    "environment_goal_request",
                    "input",
                    "data",
                    required=True,
                ),
                PortSpec(
                    "operator_profile",
                    "桌面操作器策略",
                    "desktop_operator_profile",
                    "input",
                    "resource",
                    required=True,
                ),
                PortSpec(
                    "optimization_policy",
                    "策略优化策略",
                    "strategy_optimization_policy",
                    "input",
                    "resource",
                    required=True,
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec(
                    "optimized_goal_request",
                    "优化后的环境目标请求",
                    "environment_goal_request",
                    "output",
                    "data",
                ),
                PortSpec(
                    "selection_receipt",
                    "策略选择回执",
                    "strategy_selection_receipt",
                    "output",
                    "data",
                ),
            ],
            params=[],
            capabilities=[
                "immutable_strategy_snapshot",
                "approved_strategy_reordering",
                "reliability_first",
                "no_memory_write",
                "no_blueprint_mutation",
                "no_input",
                "no_shell",
            ],
            role_tags=["strategy_memory", "strategy_selection", "diagnostic"],
            runtime=RuntimeMapping(op="strategy_select_approved", task_type="diagnostic"),
            card_rows=[
                "Spec: Verified Strategy Selection",
                "读取: Immutable snapshot / 不写长期记忆",
            ],
        ),
        NodeSpec(
            spec_id="strategy.commit_verified_episode",
            label="提交已验证策略回合",
            category="策略记忆",
            description=(
                "汇总策略选择、目标绑定与真实消费回执构建策略回合，经稳定性与人工纠偏核验后请求宿主以 CAS 提交记忆，Runner 不直接写库。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("selection_receipt", "策略选择回执", "strategy_selection_receipt", "input", "data", required=True),
                PortSpec("resolved_binding", "已解析目标绑定", "resolved_target_binding", "input", "data", required=True),
                PortSpec("ready_receipt", "目标就绪回执", "target_ready_receipt", "input", "data", required=True),
                PortSpec("health_snapshot", "目标健康快照", "target_health_snapshot", "input", "data", required=True),
                PortSpec("consumption_receipt", "目标消费回执", "target_consumption_receipt", "input", "data", required=True),
                PortSpec(
                    "target_unavailable_signal",
                    "目标不可用信号",
                    "target_unavailable_signal",
                    "input",
                    "data",
                    required=False,
                ),
                PortSpec("optimization_policy", "策略优化策略", "strategy_optimization_policy", "input", "resource", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("episode_receipt", "策略回合回执", "strategy_episode_receipt", "output", "data"),
                PortSpec("commit_receipt", "策略记忆提交回执", "strategy_memory_commit_receipt", "output", "data"),
            ],
            params=[],
            capabilities=[
                "verified_strategy_episode",
                "terminal_cas_commit",
                "downstream_consumption_required",
                "no_runner_memory_write",
                "no_blueprint_mutation",
                "no_input",
                "no_shell",
            ],
            role_tags=["strategy_memory", "episode_commit", "terminal_receipt"],
            runtime=RuntimeMapping(op="strategy_commit_verified_episode", task_type="diagnostic"),
            card_rows=[
                "Spec: Verified Strategy Episode",
                "提交: Terminal CAS / Host-owned memory",
            ],
        ),
        NodeSpec(
            spec_id="strategy.commit_candidate_dispatch_episode",
            label="提交候选策略回合",
            category="策略记忆",
            description=(
                "消费候选意图与已到达终态执行器回执的派发证据，拒收取消/超时/过期/未真发结果后，向宿主策略记忆服务暂存已验证回合待终态 CAS 提交。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("active_intent", "活动意图", "active_intent", "input", "data", required=True),
                PortSpec(
                    "dispatch_evidence",
                    "策略派发证据",
                    "strategy_dispatch_evidence",
                    "input",
                    "data",
                    required=True,
                ),
                PortSpec(
                    "optimization_policy",
                    "策略优化策略",
                    "strategy_optimization_policy",
                    "input",
                    "resource",
                    required=True,
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("episode_receipt", "策略回合回执", "strategy_episode_receipt", "output", "data"),
                PortSpec("commit_receipt", "策略记忆提交回执", "strategy_memory_commit_receipt", "output", "data"),
            ],
            params=[],
            capabilities=[
                "generic_behavior_strategy_episode",
                "candidate_arbitration_dispatch_attribution",
                "actual_terminal_dispatch_required",
                "cancel_preissue_stale_rejected_no_learning",
                "terminal_cas_commit",
                "no_runner_memory_write",
                "no_blueprint_mutation",
                "no_input",
                "no_shell",
            ],
            role_tags=["strategy_memory", "candidate_episode", "terminal_receipt"],
            runtime=RuntimeMapping(op="strategy_commit_candidate_dispatch_episode", task_type="diagnostic"),
            card_rows=[
                "Spec: Generic Candidate Strategy Episode",
                "归因: Candidate → Arbitration → Dispatch → Result",
            ],
        ),
        NodeSpec(
            spec_id="strategy.confirm_memory_commit",
            label="确认策略记忆提交",
            category="策略记忆",
            description=(
                "核对策略回合回执与记忆提交回执是否指向同一已验证回合及已提交版本，通过后才允许继续主流程，无写库权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("episode_receipt", "策略回合回执", "strategy_episode_receipt", "input", "data", required=True),
                PortSpec("commit_receipt", "策略记忆提交回执", "strategy_memory_commit_receipt", "input", "data", required=True),
            ],
            outputs=[_success(), _failure()],
            params=[],
            capabilities=[
                "strategy_memory_commit_confirmation",
                "typed_receipt_consumer",
                "no_memory_write",
                "no_blueprint_mutation",
                "no_input",
                "no_shell",
            ],
            role_tags=["strategy_memory", "commit_confirmation", "diagnostic"],
            runtime=RuntimeMapping(op="strategy_confirm_memory_commit", task_type="diagnostic"),
            card_rows=[
                "Spec: Strategy Memory Commit Confirmation",
                "输入: Episode Receipt + CAS Commit Receipt",
            ],
        ),
        NodeSpec(
            spec_id="desktop.resolve_target",
            label="解析桌面目标",
            category="桌面操作器",
            description=(
                "通过宿主确定性目标解析服务解析环境目标请求，仅返回签名绑定、就绪回执与健康快照，不发输入也不启进程。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "goal_request",
                    "环境目标请求",
                    "environment_goal_request",
                    "input",
                    "data",
                    required=True,
                ),
                PortSpec(
                    "operator_profile",
                    "桌面操作器策略",
                    "desktop_operator_profile",
                    "input",
                    "resource",
                    required=True,
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec(
                    "resolved_binding",
                    "已解析目标绑定",
                    "resolved_target_binding",
                    "output",
                    "data",
                ),
                PortSpec(
                    "ready_receipt",
                    "目标就绪回执",
                    "target_ready_receipt",
                    "output",
                    "data",
                ),
                PortSpec(
                    "health_snapshot",
                    "目标健康快照",
                    "target_health_snapshot",
                    "output",
                    "data",
                ),
            ],
            params=[],
            capabilities=[
                "desktop_operator_target_resolution",
                "host_capability",
                "typed_goal_request",
                "no_input",
                "no_shell",
                "no_business_orchestration",
            ],
            role_tags=["desktop_operator", "target_resolution", "diagnostic"],
            runtime=RuntimeMapping(op="desktop_resolve_target", task_type="diagnostic"),
            card_rows=[
                "Spec: Deterministic Target Resolution",
                "输出: Binding / Ready Receipt / Health",
            ],
        ),
        NodeSpec(
            spec_id="desktop.admit_target_binding",
            label="准入已解析桌面目标",
            category="桌面操作器",
            description=(
                "校验已解析桌面目标的身份、代次与契约一致性并控制流程准入，纯门控节点，不切窗口、不发输入也不修改绑定。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "resolved_binding",
                    "已解析目标绑定",
                    "resolved_target_binding",
                    "input",
                    "data",
                    required=True,
                ),
                PortSpec(
                    "ready_receipt",
                    "目标就绪回执",
                    "target_ready_receipt",
                    "input",
                    "data",
                    required=True,
                ),
                PortSpec(
                    "health_snapshot",
                    "目标健康快照",
                    "target_health_snapshot",
                    "input",
                    "data",
                    required=True,
                ),
            ],
            outputs=[_success(), _failure()],
            params=[],
            capabilities=[
                "desktop_operator_target_admission",
                "typed_binding_consumer",
                "identity_generation_contract_gate",
                "no_input",
                "no_shell",
                "no_process_launch",
                "no_business_orchestration",
            ],
            role_tags=["desktop_operator", "target_admission", "diagnostic"],
            runtime=RuntimeMapping(op="desktop_admit_target_binding", task_type="diagnostic"),
            card_rows=[
                "Spec: Target Binding Admission",
                "输入: Binding + Ready Receipt + Health",
            ],
        ),
        NodeSpec(
            spec_id="desktop.consume_target_binding",
            label="消费桌面目标绑定",
            category="桌面操作器",
            description=(
                "在下游能力中正式消费已准入的桌面目标绑定并记录消费回执；目标代次失效时发出有界恢复请求，实机受控输入下会先释放旧目标并激活验证窗口。"
            ),
            inputs=[
                _exec_in(),
                _output_transport_input(),
                _supervised_desktop_io_policy_input(),
                PortSpec("resolved_binding", "已解析目标绑定", "resolved_target_binding", "input", "data", required=True),
                PortSpec("ready_receipt", "目标就绪回执", "target_ready_receipt", "input", "data", required=True),
                PortSpec("health_snapshot", "目标健康快照", "target_health_snapshot", "input", "data", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("consumption_receipt", "目标消费回执", "target_consumption_receipt", "output", "data"),
                PortSpec("target_unavailable_signal", "目标不可用信号", "target_unavailable_signal", "output", "data"),
                PortSpec("recovery_request", "恢复请求", "recovery_request", "output", "data"),
            ],
            params=[],
            capabilities=[
                "desktop_target_downstream_consumption",
                "typed_target_lifecycle",
                "target_loss_signal",
                "no_input",
                "no_shell",
                "no_process_launch",
                "no_business_orchestration",
            ],
            role_tags=["desktop_operator", "target_consumer", "target_lifecycle"],
            runtime=RuntimeMapping(op="desktop_consume_target_binding", task_type="diagnostic"),
            card_rows=[
                "Spec: Downstream Target Consumption",
                "输出: Consumption / Unavailable / Recovery Request",
            ],
        ),
        NodeSpec(
            spec_id="desktop.recover_target",
            label="重新绑定桌面目标",
            category="桌面操作器",
            description=(
                "消费目标失效信号与恢复请求，向宿主目标生命周期服务申请新代次替换绑定及恢复回执，不执行 Shell 也不发输入。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("target_unavailable_signal", "目标不可用信号", "target_unavailable_signal", "input", "data", required=True),
                PortSpec("recovery_request", "恢复请求", "recovery_request", "input", "data", required=True),
                PortSpec("operator_profile", "桌面操作器策略", "desktop_operator_profile", "input", "resource", required=True),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("resolved_binding", "新目标绑定", "resolved_target_binding", "output", "data"),
                PortSpec("ready_receipt", "新目标就绪回执", "target_ready_receipt", "output", "data"),
                PortSpec("health_snapshot", "新目标健康快照", "target_health_snapshot", "output", "data"),
                PortSpec("recovery_completed_receipt", "恢复完成回执", "recovery_completed_receipt", "output", "data"),
            ],
            params=[],
            capabilities=[
                "desktop_operator_target_rebind",
                "typed_recovery_request",
                "generation_aware_binding_replacement",
                "no_input",
                "no_shell",
                "no_business_orchestration",
            ],
            role_tags=["desktop_operator", "target_recovery", "target_rebind"],
            runtime=RuntimeMapping(op="desktop_recover_target", task_type="diagnostic"),
            card_rows=[
                "Spec: Deterministic Target Rebind",
                "输出: New Binding + Recovery Receipt",
            ],
        ),
        NodeSpec(
            spec_id="desktop.confirm_recovery",
            label="确认桌面目标恢复",
            category="桌面操作器",
            description=(
                "确认下游能力已实际消费恢复回执所指的新代次替换绑定；纯终态契约校验节点，无输入或修改权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("recovery_completed_receipt", "恢复完成回执", "recovery_completed_receipt", "input", "data", required=True),
                PortSpec("target_consumption_receipt", "新目标消费回执", "target_consumption_receipt", "input", "data", required=True),
            ],
            outputs=[_success(), _failure()],
            params=[],
            capabilities=[
                "desktop_target_recovery_confirmation",
                "typed_recovery_terminal_gate",
                "no_input",
                "no_shell",
                "no_process_launch",
                "no_business_orchestration",
            ],
            role_tags=["desktop_operator", "target_recovery", "terminal_gate"],
            runtime=RuntimeMapping(op="desktop_confirm_recovery", task_type="diagnostic"),
            card_rows=[
                "Spec: Recovery Confirmation",
                "输入: Recovery Receipt + Downstream Consumption",
            ],
        ),
        NodeSpec(
            spec_id="orchestrator.scene_state_source",
            label="场景状态源",
            category="总控 / 感知输入",
            description=(
                "Runner 托管的环境感知入口，为当前周期请求一份新鲜 SceneState 快照；仅提供环境事实，不选意图也不发输入。"
            ),
            inputs=[
                _exec_in(),
                _capture_source_input(),
                _capture_transport_input(),
                _observer_profile_input(),
                PortSpec("scene_entities", "场景单位", "scene_entity", "input", "resource", multiple=True),
                _evidence_resolution_profile_input(),
                _evidence_fusion_profile_input(),
                _temporal_scene_profile_input(),
                _scene_context_classifier_profile_input(),
                PortSpec("target_direction", "目标方向扇区", "string", "input", "data", required=False),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("scene_state", "场景状态", "scene_state", "output", "data"),
                PortSpec("source_result", "场景源结果", "scene_state_source_result", "output", "data"),
            ],
            params=[
                ParamSpec("source_id", "场景源 ID", "string", default="default_scene_state_source"),
                ParamSpec("target_entity_role", "跟踪单位角色", "choice", default="",
                          choices=["", "enemy", "boss", "door", "loot", "interactable"]),
                ParamSpec("target_entity_id", "跟踪单位 ID（可选）", "string", default=""),
                ParamSpec("entity_selector", "多目标选择", "choice", default="", choices=["", "nearest_to_player"]),
                ParamSpec("required_fresh", "要求新鲜状态", "bool", default=False),
                ParamSpec(
                    "require_strictly_newer_on_reentry",
                    "循环重入要求严格更新场景",
                    "bool",
                    default=False,
                    description=(
                        "同一 SceneStateSource 在一次 canonical run 内第二次及以后执行时，要求当前 committed SceneState "
                        "严格晚于该节点上一次成功输出。优先复用 Capture/Controller 已提交或预取的新场景，不强制额外截图；"
                        "无法证明更新时 fail-closed。用于 execute → observe → re-arbitrate 正式循环。"
                    ),
                ),
                ParamSpec(
                    "capture_source_id",
                    "CaptureSource 资源 ID",
                    "string",
                    default="",
                    description=(
                        "Optional saved backend-neutral CaptureSource resource reference. WindowBinding is resolved "
                        "at runtime through WindowService; HWND/PID/live geometry are never permanent saved identity."
                    ),
                ),
                ParamSpec(
                    "observer_profile_id",
                    "ObserverProfile 资源 ID",
                    "string",
                    default="",
                    description=(
                        "Optional saved ObserverProfile resource reference. The standard compiler validates and resolves "
                        "metadata-only ModelResource binding while preserving legacy inline perception_profile behavior."
                    ),
                ),
                ParamSpec(
                    "evidence_resolution_profile_id",
                    "EvidenceResolutionProfile 资源 ID",
                    "string",
                    default="",
                    description="Optional saved evidence_resolution_profile reference. A connected resource port takes precedence.",
                ),
                ParamSpec(
                    "evidence_fusion_profile_id",
                    "EvidenceFusionProfile 资源 ID",
                    "string",
                    default="",
                    description="Optional saved evidence_fusion_profile reference. A connected resource port takes precedence.",
                ),
                ParamSpec(
                    "temporal_scene_profile_id",
                    "TemporalSceneProfile 资源 ID",
                    "string",
                    default="",
                    description="Optional saved temporal_scene_profile reference. A connected resource port takes precedence.",
                ),
                ParamSpec(
                    "scene_context_classifier_profile_id",
                    "SceneContextClassifierProfile 资源 ID",
                    "string",
                    default="",
                    description="Optional saved scene_context_classifier_profile reference. A connected resource port takes precedence.",
                ),
                ParamSpec(
                    "perception_profile",
                    "感知配置",
                    "json",
                    default={},
                    description=(
                        "Saved Blueprint generic observer registry/profile data consumed by the injected scene-state provider. "
                        "Observer types declare detection parameters and neutral output projection; optional "
                        "diagnostics.telemetry records bounded correlated spans and capture_backend transports an "
                        "explicit read-only capture provider request without backend selection authority. "
                        "Runner transports this parameter but does not interpret colors, entities, intents, thresholds, or actions."
                    ),
                ),
                ParamSpec(
                    "evidence_resolution_profile",
                    "证据解析配置",
                    "json",
                    default={},
                    description=(
                        "Saved Blueprint generic DetectionEvent provenance/freshness gate. The injected perception "
                        "service validates frame identity, age, coordinate space, capture generations and confidence "
                        "into accepted/held/rejected ResolvedEvidence before SceneState projection."
                    ),
                ),
                ParamSpec(
                    "evidence_fusion_profile",
                    "多来源证据融合配置",
                    "json",
                    default={},
                    description=(
                        "Saved Blueprint generic multi-source fusion policy. Accepted ResolvedEvidence for one semantic "
                        "identity is merged or conflict-resolved deterministically by source priority, confidence and "
                        "kind-specific tolerances before accepted-only SceneState projection."
                    ),
                ),
                ParamSpec(
                    "scene_context_classifier_profile",
                    "场景上下文分类配置",
                    "json",
                    default={},
                    description=(
                        "Optional saved read-only rule classifier over neutral observer results. It emits only scene/room/phase-like "
                        "activation context for the next observation cycle and has no Runner, input, capture, model approval or business authority."
                    ),
                ),
                ParamSpec(
                    "temporal_scene_profile",
                    "时序场景身份配置",
                    "json",
                    default={},
                    description=(
                        "Optional saved Blueprint neutral temporal SceneState profile. It tracks accepted entity evidence "
                        "across consecutive frames with stable track identity, bounded loss tolerance, age and replacement "
                        "semantics. It has no model, policy, Controller or input authority and resets across capture source identity changes."
                    ),
                ),
            ],
            capabilities=["scene_state_source", "host_capability", "declarative_perception_profile", "generic_observer_registry", "rgb_patch_template_observer", "rgb_region_coverage_observer", "ocr_text_observer", "neutral_text_observation_projection", "generic_evidence_resolution_profile", "resolved_evidence_provenance_gate", "declarative_multi_source_fusion_policy", "deterministic_evidence_fusion", "resolved_evidence_scene_projection", "accepted_only_scene_state_projection", "source_stack_conflict_diagnostics", "temporal_scene_state_projection", "stable_target_identity", "continuity_age_loss_replacement", "bounded_correlated_perception_telemetry", "telemetry_semantic_parity", "explicit_readonly_capture_backend_request", "observer_profile_resource_reference", "evidence_resolution_profile_resource_reference", "evidence_fusion_profile_resource_reference", "temporal_scene_profile_resource_reference", "scene_context_classifier_profile_resource_reference", "readonly_scene_context_classifier", "approved_model_resource_metadata_binding", "capture_source_resource_reference", "window_binding_resource_reference", "neutral_scene_state_projection", "neutral_scalar_measurement_projection", "no_input", "no_business_orchestration"],
            role_tags=["orchestrator", "scene_state_source", "host_boundary"],
            runtime=RuntimeMapping(op="scene_state_source", task_type="diagnostic"),
            card_rows=["Spec: SceneState Source", "执行: Runner host capability / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.encounter_state_reducer",
            label="遭遇状态归约器",
            category="总控 / 状态",
            description=(
                "纯运行期遭遇状态归约节点，综合新鲜 SceneState 与可选已验证目标终态生成紧凑不可变遭遇快照，无控制或输入权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("scene_state", "新鲜场景状态", "scene_state", "input", "data", required=True),
                PortSpec(
                    "verified_terminal_fact",
                    "已验证目标终态事实",
                    "verified_terminal_fact",
                    "input",
                    "data",
                    required=False,
                    description=(
                        "Compact immutable projection from a verified semantic Controller terminal. It carries exact "
                        "target identity and verification provenance without exposing the full terminal/audit result."
                    ),
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("encounter_state", "遭遇状态", "encounter_state", "output", "data"),
                PortSpec(
                    "encounter_transition",
                    "遭遇转换",
                    "encounter_transition",
                    "output",
                    "data",
                    authoring_role="diagnostic_only",
                ),
                PortSpec(
                    "reduction_result",
                    "归约结果",
                    "encounter_reduction_result",
                    "output",
                    "data",
                    authoring_role="receipt_or_result_terminal",
                ),
            ],
            params=[
                ParamSpec(
                    "encounter_policy",
                    "遭遇成员策略",
                    "json",
                    default={
                        "schema_version": "encounter_policy_v0_1",
                        "member_roles": ["encounter_member"],
                        "transient_fact_paths": [],
                        "max_tracked_members": 16,
                    },
                    description=(
                        "Declarative encounter membership and bounded-state policy. Core reducer logic never hardcodes "
                        "enemy/loot/danger names; projects may declare other semantic roles and transient fact paths."
                    ),
                ),
            ],
            capabilities=[
                "pure_state_reducer",
                "run_scoped_state",
                "immutable_encounter_snapshot",
                "strictly_newer_scene_required",
                "target_verified_completion_only",
                "bounded_member_state",
                "no_input",
                "no_capture",
                "no_arbitration",
                "no_controller_selection",
            ],
            role_tags=["orchestrator", "state", "encounter"],
            runtime=RuntimeMapping(op=ENCOUNTER_STATE_OP, task_type="state"),
            card_rows=["Spec: EncounterState Reducer", "执行: pure reducer / run-local state"],
        ),
        NodeSpec(
            spec_id="orchestrator.bounded_cycle_gate",
            label="有界反应循环门",
            category="总控 / 控制",
            description=(
                "通用有界循环门，按周期数、唯一派发数与单调耗时预算控制循环体，输出继续、正常完成或失败分支。"
            ),
            inputs=[_exec_in()],
            outputs=[
                PortSpec("continue", "继续循环", "exec", "output", "exec"),
                PortSpec("completed", "循环完成", "exec", "output", "exec"),
                _failure(),
                PortSpec("cycle_state", "循环状态", "bounded_cycle_state", "output", "data"),
                PortSpec("cycle_index", "周期序号", "int", "output", "data"),
                PortSpec("dispatch_allowed", "允许派发", "bool", "output", "data"),
                PortSpec("remaining_dispatches", "剩余派发次数", "int", "output", "data"),
            ],
            params=[
                ParamSpec("max_cycles", "最大周期数", "int", default=3, min_value=1),
                ParamSpec(
                    "max_elapsed_ms",
                    "最大运行毫秒",
                    "int",
                    default=0,
                    min_value=0,
                    max_value=86_400_000,
                    description=(
                        "0 disables the time budget; positive values (up to 24h / 86,400,000 ms) complete "
                        "normally via bounded_elapsed_budget_completed after this monotonic elapsed duration."
                    ),
                ),
                ParamSpec("max_dispatches", "最大派发数", "int", default=1, min_value=0),
                ParamSpec(
                    "complete_on_dispatch_budget",
                    "派发预算达成即完成",
                    "bool",
                    default=False,
                    description=(
                        "When enabled, a positive max_dispatches becomes a normal completion condition once the exact "
                        "number of unique dispatch receipts has been observed. Disabled by default so observation-only "
                        "or post-dispatch verification loops can continue until their cycle/time budget closes."
                    ),
                ),
            ],
            capabilities=["bounded_loop_gate", "monotonic_time_budget", "dispatch_budget_completion", "runner_owned", "no_input", "deterministic"],
            role_tags=["orchestrator", "bounded_cycle", "branch"],
            runtime=RuntimeMapping(op="bounded_cycle_gate", task_type="branch", output_success="continue", output_failure="failure"),
            card_rows=["Spec: Bounded Cycle Gate", "执行: Blueprint loop budget / zero input"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="orchestrator.behavior_profile",
            label="运行 BehaviorProfile",
            category="总控 / 决策",
            description=(
                "结合新鲜 SceneState 与已保存的行为配置（BehaviorProfile）产出语义意图候选；只定义策略，不含控制器、采集或输入权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("scene_state", "场景状态", "scene_state", "input", "data", required=True),
                PortSpec(
                    "behavior_profile",
                    "行为配置",
                    BEHAVIOR_PROFILE_RESOURCE_TYPE,
                    "input",
                    "resource",
                    required=True,
                    description="Saved BehaviorProfile authoring resource; compiler lowers it to existing declarative candidate rules.",
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("candidates", "候选意图", "intent_candidate_list", "output", "data"),
                PortSpec("evaluation_result", "评估结果", "declarative_candidate_evaluation_result", "output", "data"),
                PortSpec(
                    "revalidation_context",
                    "派发前重验证上下文",
                    "declarative_candidate_revalidation_context",
                    "output",
                    "data",
                ),
                PortSpec("scene_fresh", "场景新鲜", "bool", "output", "data"),
            ],
            params=[
                ParamSpec("behavior_profile_id", "BehaviorProfile ID", "string", default=""),
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0, description="0 使用唯一 Runner 注入的运行时单调时钟；正值仅保留给确定性测试。"),
            ],
            capabilities=[
                "pure_decision",
                "behavior_profile",
                "saved_resource_policy",
                "candidate_producer",
                "no_input",
                "no_executor_authority",
                "no_model_authority",
            ],
            role_tags=["orchestrator", "behavior_profile", "candidate_producer"],
            runtime=RuntimeMapping(op="declarative_candidate_evaluator", task_type="diagnostic"),
            card_rows=["Spec: BehaviorProfile", "执行: Saved policy → candidates / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.route_profile",
            label="运行 RouteProfile",
            category="总控 / 决策",
            description=(
                "结合只读 SceneState 与已保存路线配置（RouteProfile）产出前往下一路点的语义导航候选，不含执行或输入权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("scene_state", "场景状态", "scene_state", "input", "data", required=True),
                PortSpec(
                    "route_profile",
                    "路线配置",
                    ROUTE_PROFILE_RESOURCE_TYPE,
                    "input",
                    "resource",
                    required=True,
                    description="Saved RouteProfile resource; compiler lowers it to the pure route candidate evaluator.",
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("candidates", "路线候选意图", "intent_candidate_list", "output", "data"),
                PortSpec("evaluation_result", "路线评估结果", "route_profile_candidate_evaluation_result", "output", "data"),
                PortSpec(
                    "revalidation_context",
                    "派发前路线重验证上下文",
                    "route_profile_revalidation_context",
                    "output",
                    "data",
                    authoring_role="diagnostic_only",
                    description=(
                        "Layer 6H 仅作为只读诊断/因果证据暴露；当前正式 Blueprint 尚无 route-specific "
                        "pre-issue revalidation consumer，因此禁止新建 authoring edge。待正式 Intent Dispatch "
                        "Admission 路线重验证闭包落地后，再以精确类型消费者重新开放连线。"
                    ),
                ),
                PortSpec("scene_fresh", "场景新鲜", "bool", "output", "data"),
            ],
            params=[
                ParamSpec("route_profile_id", "RouteProfile ID", "string", default=""),
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0, description="0 使用唯一 Runner 注入的运行时单调时钟；正值仅保留给确定性测试。"),
            ],
            capabilities=[
                "pure_decision",
                "route_profile",
                "saved_resource_policy",
                "navigation_candidate_producer",
                "read_only_route_progress",
                "no_input",
                "no_executor_authority",
                "no_model_authority",
            ],
            role_tags=["orchestrator", "route_profile", "candidate_producer"],
            runtime=RuntimeMapping(op=ROUTE_PROFILE_EVALUATOR_OP, task_type="diagnostic"),
            card_rows=["Spec: RouteProfile", "执行: Saved route → waypoint candidate / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.contextual_decision_profile_stack",
            label="上下文决策配置栈",
            category="总控 / 决策",
            description=(
                "根据当前场景上下文从决策配置栈（DecisionProfileStack）中选出匹配的策略与路线配置，合并输出统一语义候选池，无输入或模型权限。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("scene_state", "场景状态", "scene_state", "input", "data", required=False),
                PortSpec(
                    "encounter_state",
                    "遭遇上下文",
                    "encounter_state",
                    "input",
                    "data",
                    required=False,
                    description=(
                        "Optional compact EncounterState context. Layer 6P RC1 transports and summarizes it only; "
                        "BehaviorProfile/RouteProfile candidate semantics remain unchanged until a later explicit contract."
                    ),
                ),
                PortSpec(
                    "decision_profile_stack",
                    "决策配置栈",
                    DECISION_PROFILE_STACK_RESOURCE_TYPE,
                    "input",
                    "resource",
                    required=True,
                ),
                PortSpec(
                    "behavior_profiles",
                    "星型决策小脑订阅",
                    BEHAVIOR_PROFILE_RESOURCE_TYPE,
                    "input",
                    "resource",
                    required=False,
                    multiple=True,
                    description=(
                        "可选星型多小脑资源订阅端口：可同时连接多个只读 BehaviorProfile 资源，"
                        "每条 resource 边的 binding_options 声明通道、优先级上限、冷却与预算铭牌。"
                    ),
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("candidates", "统一候选意图", "intent_candidate_list", "output", "data"),
                PortSpec(
                    "evaluation_result",
                    "上下文选择结果",
                    "decision_profile_stack_evaluation_result",
                    "output",
                    "data",
                    authoring_role="receipt_or_result_terminal",
                ),
                PortSpec(
                    "revalidation_context",
                    "派发前决策栈重验证上下文",
                    "decision_profile_stack_revalidation_context",
                    "output",
                    "data",
                    description=(
                        "由标准编译后的 Behavior/Route profile stack 生成，可连接到 Intent Dispatch Admission。"
                        "仅用于 exact pre-issue 候选连续性与更高优先级重验证，无输入/执行权限。"
                    ),
                ),
                PortSpec("scene_fresh", "场景新鲜", "bool", "output", "data"),
            ],
            params=[
                ParamSpec("decision_profile_stack_id", "DecisionProfileStack ID", "string", default=""),
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0),
            ],
            capabilities=[
                "pure_decision",
                "contextual_profile_selection",
                "behavior_route_composition",
                "candidate_producer",
                "saved_resource_policy",
                "no_input",
                "no_executor_authority",
                "no_controller_authority",
                "no_model_authority",
                "no_second_runner",
            ],
            role_tags=["orchestrator", "contextual_profile_selection", "candidate_producer"],
            runtime=RuntimeMapping(op=DECISION_PROFILE_STACK_OP, task_type="diagnostic"),
            card_rows=["Spec: Contextual Decision Profile Stack", "执行: Scene context → Behavior + Route candidates / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.declarative_candidate_evaluator",
            label="声明式候选评估器",
            category="总控 / 决策",
            description=(
                "纯声明式策略评估器，读取 SceneState 与规则表产出语义意图候选，并可按策略记忆快照计算软效用投影，不绑定具体游戏按键或后端。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("scene_state", "场景状态", "scene_state", "input", "data"),
                PortSpec("rules", "声明式规则", "declarative_candidate_rule_list", "input", "data"),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("candidates", "候选意图", "intent_candidate_list", "output", "data"),
                PortSpec("evaluation_result", "评估结果", "declarative_candidate_evaluation_result", "output", "data"),
                PortSpec(
                    "revalidation_context",
                    "派发前重验证上下文",
                    "declarative_candidate_revalidation_context",
                    "output",
                    "data",
                    description="从正式保存的声明式规则生成，可连接到 Intent Dispatch Admission 供 exact pre-issue 最新场景重仲裁。",
                ),
                PortSpec("scene_fresh", "场景新鲜", "bool", "output", "data"),
            ],
            params=[
                ParamSpec("rules", "声明式规则", "json", default=[]),
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0, description="0 使用唯一 Runner 注入的运行时单调时钟；正值仅保留给确定性测试/历史夹具覆盖。"),
                ParamSpec("default_candidate_ttl_ms", "默认候选有效期毫秒", "int", default=800, min_value=1),
            ],
            capabilities=[
                "pure_decision",
                "declarative_policy",
                "candidate_producer",
                "anchored_absolute_deadline",
                "strategy_memory_soft_utility_projection",
                "no_input",
                "no_business_names",
            ],
            role_tags=["orchestrator", "condition_evaluator", "declarative_policy"],
            runtime=RuntimeMapping(op="declarative_candidate_evaluator", task_type="diagnostic"),
            card_rows=["Spec: Declarative Candidate Evaluator", "执行: Saved policy / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.scene_condition_evaluator",
            label="场景条件评估器",
            category="总控 / 决策",
            description=(
                "纯 SceneState 条件评估器，产出移动、使用道具或打开菜单等语义候选，不排序、不发输入也不启动控制器。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("scene_state", "场景状态", "scene_state", "input", "data"),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("candidates", "候选意图", "intent_candidate_list", "output", "data"),
                PortSpec("evaluation_result", "条件评估结果", "condition_evaluation_result", "output", "data"),
                PortSpec("scene_fresh", "场景新鲜", "bool", "output", "data"),
                PortSpec("entity_visible", "单位可见（未知时无值）", "bool", "output", "data"),
                PortSpec("entity_count", "当前可见数量（未知时无值）", "int", "output", "data"),
                PortSpec("entity_count_known", "单位数量已确认", "bool", "output", "data"),
            ],
            params=[
                ParamSpec("target_entity_role", "条件单位角色", "choice", default="",
                          choices=["", "player", "enemy", "boss", "door", "loot", "interactable"]),
                ParamSpec("target_entity_id", "条件单位 ID（可选）", "string", default=""),
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0, description="0 使用唯一 Runner 注入的运行时单调时钟；正值仅保留给确定性测试/历史夹具覆盖。"),
                ParamSpec("hp_low_threshold", "低血量阈值", "float", default=0.30, min_value=0.0, max_value=1.0),
                ParamSpec("move_priority", "移动优先级", "int", default=30),
                ParamSpec("potion_priority", "吃药优先级", "int", default=80),
                ParamSpec("open_menu_priority", "菜单优先级", "int", default=20),
                ParamSpec("candidate_ttl_ms", "候选有效期毫秒", "int", default=800, min_value=1),
            ],
            capabilities=["pure_decision", "scene_state_consumer", "candidate_producer", "no_input"],
            role_tags=["orchestrator", "condition_evaluator", "candidate_producer"],
            runtime=RuntimeMapping(op="scene_condition_evaluator", task_type="diagnostic"),
            card_rows=["Spec: Scene Condition Evaluator", "执行: Candidate production / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.intent_arbiter",
            label="意图仲裁器",
            category="总控 / 决策",
            description=(
                "纯语义仲裁节点，对候选意图做校验、去重与确定性排序，输出唯一胜出意图（ActiveIntent）或无候选，绝不直接发输入。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("candidates", "候选意图", "intent_candidate_list", "input", "data"),
                PortSpec("current_active_intent", "当前活动意图", "active_intent", "input", "data"),
                PortSpec("terminal_goal_record", "上一终态目标", "active_goal", "input", "data", required=False),
                PortSpec("scene_state", "当前场景状态", "scene_state", "input", "data", required=False, description="可选但推荐：用于目标存在性、Scene identity 与 generation 的强类型准入。"),
                PortSpec("scene_fresh", "场景新鲜", "bool", "input", "data"),
            ],
            outputs=[
                PortSpec("selected", "已选择", "exec", "output", "exec"),
                PortSpec("kept_active", "保持当前", "exec", "output", "exec"),
                PortSpec("no_candidate", "无候选", "exec", "output", "exec"),
                _failure(),
                PortSpec("active_intent", "活动意图", "active_intent", "output", "data"),
                PortSpec("arbitration_result", "仲裁结果", "intent_arbitration_result", "output", "data"),
                PortSpec("arbitration_revision", "仲裁修订", "string", "output", "data", description="不可变选择修订，供派发准入验证。"),
                PortSpec("invalidated_intent_id", "已失效意图", "string", "output", "data", description="因目标消失、代际变化或当前 Scene 未刷新而失效的旧意图身份。"),
            ],
            params=[
                ParamSpec("scene_fresh", "场景状态新鲜", "bool", default=True),
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0, description="0 使用唯一 Runner 注入的运行时单调时钟；正值仅保留给确定性测试/历史夹具覆盖。"),
                ParamSpec("min_utility", "最低效用门槛", "float", default=None, required=False, description="可选效用下限；低于此效用的候选意图将被弃权，不触发输出动作。"),
            ],
            capabilities=["pure_decision", "semantic_intent", "deterministic", "no_input"],
            role_tags=["orchestrator", "arbiter", "branch"],
            runtime=RuntimeMapping(op="intent_arbiter", task_type="branch", output_success="selected", output_failure="failure"),
            card_rows=["Spec: Intent Arbiter", "执行: Pure decision / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.intent_dispatch_admission",
            label="意图派发准入",
            category="总控 / 决策",
            description=(
                "失败关闭的派发准入门，用当前新鲜 SceneState 重核实体/空间目标、仲裁版本、有效期与采集代次，并附带派发前复核策略，不直接发输入。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("active_intent", "活动意图", "active_intent", "input", "data", required=True),
                PortSpec("scene_state", "当前场景状态", "scene_state", "input", "data", required=True),
                PortSpec("arbitration_revision", "预期仲裁修订", "string", "input", "data", required=False),
                PortSpec(
                    "candidate_revalidation_context",
                    "候选重验证上下文",
                    "declarative_candidate_revalidation_context",
                    "input",
                    "data",
                    required=False,
                    description="可选：携带正式保存的声明式候选规则，使 OutputTransport 在 exact pre-issue 时刻对最新 SceneState 执行全局高优先级重仲裁。",
                ),
                PortSpec(
                    "decision_profile_revalidation_context",
                    "决策配置栈重验证上下文",
                    "decision_profile_stack_revalidation_context",
                    "input",
                    "data",
                    required=False,
                    description=(
                        "可选：来自 Contextual Decision Profile Stack 的纯数据重验证上下文。"
                        "允许 Behavior + Route 统一候选在 exact pre-issue 时检查 selected candidate 连续性和更高优先级候选。"
                    ),
                ),
            ],
            outputs=[
                PortSpec("admitted", "准入", "exec", "output", "exec"),
                PortSpec("semantic_admitted", "语义动作准入", "exec", "output", "exec"),
                PortSpec("rejected", "拒绝", "exec", "output", "exec"),
                _failure(),
                _action_target_v1_output("action_target", "当前动作目标"),
                PortSpec(
                    "semantic_action_request",
                    "已准入语义动作请求",
                    "semantic_action_request",
                    "output",
                    "data",
                    description=(
                        "Behavior intent 的纯数据语义派发请求。可为 targetless，也可携带正式 entity target binding；"
                        "只包含语义动作、目标身份/来源、效果验证与 exact pre-issue 决策重验证元数据，不包含物理按键、输入后端或执行权限。"
                    ),
                ),
                PortSpec("admission_result", "准入结果", "intent_dispatch_admission_result", "output", "data", authoring_role="diagnostic_only", description="只读诊断结果；正式执行消费 action_target 或 semantic_action_request。"),
                _string_output("reason", "原因"),
                _string_output("arbitration_revision", "仲裁修订"),
            ],
            params=[
                ParamSpec("arbitration_revision", "仲裁修订覆盖（测试）", "string", default=""),
                ParamSpec("max_source_frame_age_ms", "准入节点最大源帧年龄", "float", default=0.0, min_value=0.0, description="0 不在纯准入节点提前拒绝；正值要求 SceneState 在此节点执行时不超过该年龄。"),
                ParamSpec("max_issue_source_frame_age_ms", "真实派发最大源帧年龄", "float", default=0.0, min_value=0.0, description="由 OutputTransport 在原子输入 issued 边界前精确复核。0 兼容继承 max_source_frame_age_ms；两者均为 0 时仅执行 deadline/代际/目标复核。"),
                ParamSpec("max_revalidated_source_frame_age_ms", "新鲜场景复核后的最大源帧年龄", "float", default=0.0, min_value=0.0, description="仅在最新 SceneState 仍新鲜、同代、目标仍可见且位置漂移不超过预算时，允许源帧年龄从严格预算扩展到该上限；0 禁用。"),
                ParamSpec("max_scene_observation_age_ms", "场景提交到 issued 的最大年龄", "float", default=0.0, min_value=0.0, description="配合新鲜场景复核使用，限制 SceneState 从 observed_at_ms 到原子 issued 边界的时间；0 禁用复核宽限。"),
                ParamSpec("max_target_revalidation_delta_px", "复核目标最大位置漂移", "float", default=0.0, min_value=0.0, description="最新 SceneState 中同一 target identity 与已物化 ActionTarget 的欧氏距离上限。0 要求坐标完全一致。"),
                ParamSpec(
                    "require_latest_priority_revalidation",
                    "派发前要求最新优先级重仲裁",
                    "bool",
                    default=False,
                    description="启用后，候选评估结果必须携带正式声明式规则；OutputTransport 会在原子 issued 边界前对最新 SceneState 重新生成候选，并在发现更高优先级候选时取消旧输入。",
                ),
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0, description="0 使用唯一 Runner 注入的运行时单调时钟；正值仅保留给确定性测试/历史夹具覆盖。"),
            ],
            capabilities=["pure_decision", "dispatch_admission", "target_reresolution", "spatial_target_admission", "targetless_semantic_action_admission", "target_bound_semantic_action_admission", "generation_guard", "deadline_guard", "issue_boundary_policy_handoff", "fresh_scene_revalidation_grace", "latest_priority_revalidation", "decision_profile_stack_revalidation", "no_input"],
            role_tags=["orchestrator", "admission", "target"],
            runtime=RuntimeMapping(op="intent_dispatch_admission", task_type="branch", output_success="admitted", output_failure="failure"),
            card_rows=["Spec: Intent Dispatch Admission", "执行: Pure admission / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.active_goal_lifecycle",
            label="活动目标生命周期",
            category="总控 / 决策",
            description=(
                "纯活动目标状态机，负责将胜出意图物化为 ACTIVE 目标、维持或替换，并依据执行反馈结算为 RESOLVED / FAILED / CANCELLED。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("active_intent", "活动意图", "active_intent", "input", "data", required=False),
                PortSpec("current_active_goal", "当前活动目标", "active_goal", "input", "data", required=False),
                PortSpec("result_feedback", "结果反馈", "goal_result_feedback", "input", "data", required=False),
            ],
            outputs=[
                PortSpec("activated", "已激活", "exec", "output", "exec"),
                PortSpec("kept_active", "保持活动", "exec", "output", "exec"),
                PortSpec("replaced", "已替换", "exec", "output", "exec"),
                PortSpec("resolved", "已解决", "exec", "output", "exec"),
                PortSpec("goal_failed", "目标失败", "exec", "output", "exec"),
                PortSpec("cancelled", "已取消", "exec", "output", "exec"),
                PortSpec("no_goal", "无目标", "exec", "output", "exec"),
                _failure(),
                PortSpec("goal_record", "目标记录", "active_goal", "output", "data"),
                PortSpec("current_active_goal", "当前活动目标", "active_goal", "output", "data"),
                PortSpec("closed_goal", "已关闭目标", "active_goal", "output", "data"),
                PortSpec("lifecycle_result", "生命周期结果", "active_goal_lifecycle_result", "output", "data"),
            ],
            params=[
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0, description="0 使用唯一 Runner 注入的运行时单调时钟；正值仅保留给确定性测试/历史夹具覆盖。"),
            ],
            capabilities=["pure_state_transition", "goal_lifecycle", "result_feedback_resolver", "no_input"],
            role_tags=["orchestrator", "active_goal", "state_transition"],
            runtime=RuntimeMapping(op="active_goal_lifecycle", task_type="state"),
            card_rows=["Spec: ActiveGoal Lifecycle", "执行: Pure state transition / zero input"],
        ),
        NodeSpec(
            spec_id="orchestrator.active_goal_dispatch",
            label="活动目标派发",
            category="总控 / 执行边界",
            description=(
                "将活动目标映射到唯一显式执行器绑定，由唯一 Runner 调用派发并输出可追溯的派发信封与回执，不引入第二执行器。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("active_goal", "活动目标", "active_goal", "input", "data", required=False),
                PortSpec("executor_bindings", "执行器绑定", "executor_binding_list", "input", "data", required=False),
                PortSpec("dispatch_allowed", "派发许可", "bool", "input", "data", required=False),
                PortSpec(
                    "game_control_profile",
                    "游戏控制配置",
                    "game_control_profile",
                    "input",
                    "resource",
                    required=False,
                    description=(
                        "Optional saved GameControlProfile resource. It defines semantic-to-physical mapping only and grants no input permission."
                    ),
                ),
                PortSpec(
                    "input_execution_policy",
                    "输入执行策略",
                    "input_execution_policy",
                    "input",
                    "resource",
                    required=False,
                    description=(
                        "Optional bounded foreground-input policy. Real input still requires runtime opt-in, an exact product target role or legacy WindowBinding, and host authorization."
                    ),
                ),
                _output_transport_input(),
                PortSpec(
                    "window_binding",
                    "输入窗口绑定",
                    "window_binding",
                    "input",
                    "resource",
                    required=False,
                    description=(
                        "Legacy saved window identity compatibility path. New product-owned targeting uses the InputExecutionPolicy target_role and Product Window Target Authority."
                    ),
                ),
                PortSpec(
                    "controller_profile",
                    "控制器配置",
                    "controller_profile",
                    "input",
                    "resource",
                    required=False,
                    multiple=True,
                    description=(
                        "Explicit saved ControllerProfile resources. Product materialization validates and freezes one immutable executor registry before the unique Runner starts."
                    ),
                ),
            ],
            outputs=[
                PortSpec("bound", "已绑定", "exec", "output", "exec"),
                PortSpec("dispatched", "已派发", "exec", "output", "exec"),
                PortSpec("rejected", "已拒绝", "exec", "output", "exec"),
                PortSpec("unbound", "未绑定", "exec", "output", "exec"),
                PortSpec("no_goal", "无目标", "exec", "output", "exec"),
                PortSpec("terminal_goal", "终态目标", "exec", "output", "exec"),
                PortSpec("budget_exhausted", "派发预算耗尽", "exec", "output", "exec"),
                _failure(),
                PortSpec("dispatch_envelope", "派发信封", "active_goal_dispatch_envelope", "output", "data"),
                PortSpec("dispatch_receipt", "派发回执", "goal_dispatch_receipt", "output", "data"),
                PortSpec("goal_result_feedback", "目标结果反馈", "goal_result_feedback", "output", "data"),
                PortSpec("cancelled_goal_result_feedback", "被替换目标取消反馈", "goal_result_feedback", "output", "data"),
                PortSpec("cancellation_receipt", "运行中任务取消回执", "runner_inflight_task_cancellation_receipt", "output", "data"),
                PortSpec("cancelled_task_dispatch_receipt", "被取消任务派发回执", "goal_dispatch_receipt", "output", "data"),
                PortSpec("inflight_task_state", "运行中任务状态", "runner_inflight_task_state", "output", "data"),
                PortSpec("replacement_dispatch_barrier_open", "替换派发屏障已打开", "bool", "output", "data"),
                PortSpec("dispatch_result", "派发结果", "active_goal_dispatch_result", "output", "data"),
                PortSpec(
                    "strategy_dispatch_evidence",
                    "策略派发证据",
                    "strategy_dispatch_evidence",
                    "output",
                    "data",
                    description="Runner-owned exact dispatch evidence projection for explicit StrategyEpisode attribution; carries no memory-write authority.",
                ),
            ],
            params=[
                ParamSpec("executor_bindings", "执行器绑定列表", "json", default=[]),
                ParamSpec("execute", "执行派发", "bool", default=False),
                ParamSpec(
                    "dispatch_via_controller_task",
                    "通过 ControllerTask 派发",
                    "bool",
                    default=False,
                    description="由唯一 RuntimePlan Runner 将显式 DispatchEnvelope 转换为现有 Runner-managed ControllerTask。",
                ),
                ParamSpec(
                    "dispatch_by_binding_kind",
                    "按绑定类型选择派发路径",
                    "bool",
                    default=False,
                    description=(
                        "默认关闭。启用后由唯一 Runner 根据已解析 ExecutorBinding 的 task_type / executor_kind "
                        "在现有 ControllerTask 与 Atomic Executor 路径之间选择，不允许 Qt、Provider 或测试夹具决定执行器。"
                    ),
                ),
                ParamSpec(
                    "runner_managed_inflight",
                    "Runner 管理运行中任务",
                    "bool",
                    default=False,
                    description=(
                        "默认关闭。启用后由唯一 Runner 持有一个 ControllerTask，并在更高优先级 Goal 替换时"
                        "发送独立于全局 RunControl 的协作取消请求；旧任务终态回执与 InputOwnership 释放确认前"
                        "禁止派发替换任务。"
                    ),
                ),
                ParamSpec(
                    "cancellation_timeout_ms",
                    "运行中任务取消超时毫秒",
                    "int",
                    default=500,
                    min_value=1,
                    description="取消未在该边界内返回终态与输入释放确认时 fail-closed。",
                ),
                ParamSpec(
                    "allow_real_input",
                    "允许真实输入回执",
                    "bool",
                    default=False,
                    description="仅在 plan.settings.real_input=true 且 ExecutorBinding.dry_run_only=false 时允许。",
                ),
                ParamSpec("now_ms", "单调时间覆盖（测试）", "int", default=0, min_value=0, description="0 使用唯一 Runner 注入的运行时单调时钟；正值仅保留给确定性测试/历史夹具覆盖。"),
                ParamSpec("ttl_ms", "派发信封有效期毫秒", "int", default=1000, min_value=1),
            ],
            capabilities=[
                "executor_binding",
                "dispatch_envelope",
                "runner_owned",
                "controller_task_bridge",
                "cooperative_inflight_cancellation",
                "input_ownership_release_barrier",
                "fail_closed",
            ],
            role_tags=["orchestrator", "dispatch", "executor_binding"],
            runtime=RuntimeMapping(op="active_goal_dispatch", task_type="state"),
            card_rows=["Spec: ActiveGoal Dispatch", "执行: Runner-owned binding / receipt"],
        ),
        NodeSpec(
            spec_id="controller.move_to_task",
            label="移动到目标（ControllerTask）",
            category="控制器",
            description=(
                "由唯一 Runner 托管的长生命周期移动控制器任务，等待终态结果后按成功/失败/取消/超时路由，内部控制节拍不展开为蓝图节点。"
            ),
            inputs=[_exec_in()],
            outputs=[
                _success(),
                _failure(),
                PortSpec("cancelled", "已取消", "exec", "output", "exec"),
                PortSpec("timeout", "超时", "exec", "output", "exec"),
                PortSpec("controller_result", "控制器结果", "controller_result", "output", "data"),
            ],
            params=[
                ParamSpec("controller_kind", "控制器类型", "string", default="move_to", required=True),
                ParamSpec("stop_radius", "停止半径", "float", default=18.0, min_value=0.0),
                ParamSpec("max_ticks", "最大 Tick", "int", default=80, min_value=1),
                ParamSpec(
                    "max_duration_ms",
                    "兼容性 Controller 本地持续时间毫秒",
                    "int",
                    default=8000,
                    min_value=0,
                    description=(
                        "仅用于未启用 Runner TaskSupervisionPolicy 的旧直连 ControllerTask。"
                        "当 task_supervision_policy.task_deadline_ms > 0 时由唯一 Runner 统一管理总期限，"
                        "该本地整体 deadline 自动禁用，避免双 deadline 竞争。"
                    ),
                ),
                ParamSpec(
                    "task_supervision_policy",
                    "Runner 任务监督策略",
                    "json",
                    default={},
                    description=(
                        "由保存 Blueprint / ExecutorBinding 显式声明 startup_grace_ms、heartbeat_timeout_ms、"
                        "progress_timeout_ms 与 task_deadline_ms；只适用于 Stateful ControllerTask。"
                    ),
                ),
                ParamSpec("pulse_ms", "方向脉冲毫秒", "int", default=90, min_value=1),
            ],
            capabilities=[
                "stateful_controller",
                "runner_managed",
                "consumes_time",
                "semantic_control",
                "identity_bound_task_signals",
                "runner_task_supervision",
            ],
            role_tags=["controller", "move_to", "long_lifecycle"],
            runtime=RuntimeMapping(op="controller_task", task_type="controller"),
            card_rows=["Spec: MoveTo ControllerTask", "执行: Runner-managed"],
        ),
        NodeSpec(
            spec_id="controller.bounded_verified_action_task",
            label="有界验证动作（ControllerTask）",
            category="控制器",
            description=(
                "直接在已保存蓝图中编排“观察—执行—再观察”有界验效闭环，每次尝试执行单个语义动作并核验后置 SceneState，不直连输入或采集后端。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "semantic_action_request",
                    "已准入语义动作请求",
                    "semantic_action_request",
                    "input",
                    "data",
                    required=False,
                    description=(
                        "仅 semantic_action_mode=admitted_request 时使用；必须精确来自 Intent Dispatch Admission.semantic_action_request。"
                    ),
                ),
                PortSpec(
                    "action_target", "鼠标动作目标", "action_target", "input", "data",
                    required=False, description="鼠标语义动作使用的新鲜 ActionTarget，须连接受监督的输出传输。",
                ),
                PortSpec(
                    "game_control_profile",
                    "游戏控制配置",
                    "game_control_profile",
                    "input",
                    "resource",
                    required=True,
                    description="Required saved semantic-to-physical mapping; grants no input permission by itself.",
                ),
                PortSpec(
                    "controller_profile",
                    "控制器配置（可选）",
                    "controller_profile",
                    "input",
                    "resource",
                    required=False,
                    description="Optional saved ControllerProfile defaults. Node-authored limits and verification remain explicit and authoritative for this task.",
                ),
                PortSpec(
                    "input_execution_policy",
                    "输入执行策略（绑定窗口单动作实测）",
                    "input_execution_policy",
                    "input",
                    "resource",
                    required=False,
                    description=(
                        "P1A-style one-dispatch authority. Mutually exclusive with supervised_desktop_io_policy."
                    ),
                ),
                PortSpec(
                    "supervised_desktop_io_policy",
                    "监督桌面输入策略（多动作实测）",
                    "supervised_desktop_io_policy",
                    "input",
                    "resource",
                    required=False,
                    description=(
                        "Run-scoped supervised input authority for composing multiple bounded verified actions. "
                        "Mutually exclusive with input_execution_policy."
                    ),
                ),
                _output_transport_input(),
                PortSpec(
                    "window_binding",
                    "窗口绑定（兼容旧蓝图）",
                    "window_binding",
                    "input",
                    "resource",
                    required=False,
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("cancelled", "已取消", "exec", "output", "exec"),
                PortSpec("timeout", "超时", "exec", "output", "exec"),
                PortSpec(
                    "controller_result",
                    "控制器结果",
                    "controller_result",
                    "output",
                    "data",
                    authoring_role="receipt_or_result_terminal",
                ),
                PortSpec(
                    "verified_terminal_fact",
                    "已验证目标终态事实",
                    "verified_terminal_fact",
                    "output",
                    "data",
                    description=(
                        "Compact non-executing completion fact for downstream state reducers. The full controller_result "
                        "remains terminal/audit-only."
                    ),
                ),
            ],
            params=[
                ParamSpec(
                    "controller_kind",
                    "控制器类型",
                    "choice",
                    default="bounded_verified_action",
                    choices=["bounded_verified_action"],
                    required=True,
                ),
                ParamSpec(
                    "semantic_action_mode",
                    "语义动作来源",
                    "choice",
                    default="fixed",
                    required=True,
                    choices=["fixed", "admitted_request"],
                    description=(
                        "fixed 保持历史节点参数行为；admitted_request 只消费 Intent Dispatch Admission 已准入的 semantic request，可为 targetless 或正式 entity-target-bound。"
                    ),
                ),
                ParamSpec(
                    "semantic_action",
                    "语义动作",
                    "string",
                    default="open_menu",
                    required=True,
                    description="必须在绑定的 GameControlProfile 中声明；四方向保留给结构型移动，其他游戏动作可自定义。",
                ),
                ParamSpec("verification_path", "验证路径", "string", default="ui.menu_open", required=True),
                ParamSpec(
                    "verification_operator",
                    "验证运算",
                    "choice",
                    default="eq",
                    required=True,
                    choices=["eq", "ne", "changed", "truthy", "falsy", "gt", "gte", "lt", "lte", "gt_before", "lt_before"],
                ),
                ParamSpec("verification_expected", "期望值", "json", default=True),
                ParamSpec(
                    "retry_policy",
                    "重试策略",
                    "choice",
                    default="until_verified",
                    choices=["until_verified", "single_attempt"],
                ),
                ParamSpec("max_attempts", "最大尝试次数", "int", default=2, min_value=1, max_value=16),
                ParamSpec("max_duration_ms", "总时限毫秒", "int", default=3000, min_value=1, max_value=120000),
                ParamSpec("required_newer_scene", "要求更新后的 SceneState", "bool", default=True),
                ParamSpec("press_ms", "动作持续毫秒", "int", default=60, min_value=1, max_value=10000),
                ParamSpec(
                    "post_action_verify_attempts",
                    "动作后观察次数",
                    "int",
                    default=6,
                    min_value=1,
                    max_value=20,
                    description="One physical dispatch may wait for several newer captured frames before declaring verification timeout.",
                ),
                ParamSpec(
                    "post_action_verify_interval_ms",
                    "动作后观察间隔毫秒",
                    "int",
                    default=80,
                    min_value=0,
                    max_value=1000,
                    description="Delay between post-action observations; does not permit another input dispatch.",
                ),
                ParamSpec(
                    "task_supervision_policy",
                    "Runner 任务监督策略",
                    "json",
                    default={
                        "enabled": True,
                        "startup_grace_ms": 500,
                        "heartbeat_timeout_ms": 1000,
                        "progress_timeout_ms": 1500,
                        "task_deadline_ms": 5000,
                    },
                ),
            ],
            capabilities=[
                "stateful_controller",
                "runner_managed",
                "bounded_verified_action",
                "observe_action_observe",
                "post_action_verification",
                "semantic_action_request_exact_preissue_revalidation",
                "target_bound_semantic_action",
                "target_aware_post_action_verification",
                "no_direct_input_backend",
                "no_direct_capture",
            ],
            role_tags=["controller", "verified_action", "authorable_real_action"],
            runtime=RuntimeMapping(op="controller_task", task_type="controller"),
            card_rows=["Spec: Bounded Verified Action", "执行: canonical ControllerTask / post-verify"],
        ),
        NodeSpec(
            spec_id="controller.continuous_move_to_task",
            label="连续移动到目标（ControllerTask）",
            category="控制器",
            description=(
                "有界连续多帧移动闭环控制器：每步消费新鲜 SceneState 纠偏，经宿主受控输入发脉冲并验证新帧位移进展，退出时确定性释键清理。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "game_control_profile",
                    "游戏控制配置",
                    "game_control_profile",
                    "input",
                    "resource",
                    required=True,
                    description="Required saved move_left/move_right semantic bindings; grants no input permission.",
                ),
                PortSpec(
                    "supervised_desktop_io_policy",
                    "监督式桌面输入策略",
                    "supervised_desktop_io_policy",
                    "input",
                    "resource",
                    required=True,
                ),
                _output_transport_input(),
                PortSpec(
                    "window_binding",
                    "窗口绑定",
                    "window_binding",
                    "input",
                    "resource",
                    required=False,
                    description="Legacy matcher only when the input policy references it. Modern exact-window input uses the Host Product WindowTarget lease; this port grants no authority.",
                ),
                PortSpec(
                    "action_target",
                    "动作目标",
                    "action_target",
                    "input",
                    "data",
                    required=False,
                    description=(
                        "Optional safety-admitted ActionTarget. Required in target_mode=action_target; "
                        "may also be bound in target_mode=scene_path to supply IntentDispatchAdmission provenance, "
                        "bounded controller_params, and Final Admission preemption while keeping live scene_path tracking "
                        "(e.g. follow-camera XY or world coordinates). Must originate from Intent Dispatch Admission or "
                        "target.from_recognition."
                    ),
                ),
                PortSpec("engagement", "技能走位范围", "any", "input", "data", required=False),
                PortSpec("active_intent", "走位策略", "active_intent", "input", "data", required=False),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec("cancelled", "已取消", "exec", "output", "exec"),
                PortSpec("timeout", "超时", "exec", "output", "exec"),
                PortSpec("observation_lost_before_input", "发键前实体漏检", "exec", "output", "exec",
                         description="新鲜场景缺少当前玩家或目标，且本次移动未尝试发键。可接等待后重新观察。"),
                PortSpec("target_lost", "目标丢失、重获结束（输入已释放）", "exec", "output", "exec"),
                PortSpec("identity_lost_released", "轨迹丢失且已释键", "exec", "output", "exec",
                         description="仅在轨迹身份丢失且输入释放已确认时分流，供下游只读复核。"),
                PortSpec("movement_blocked_released", "移动受阻或局部超时，已释键", "exec", "output", "exec",
                         description="仅在移动无进展或本次 MoveTo 超时且已确认释键时分流，可等待并重新观察。"),
                PortSpec(
                    "controller_result",
                    "控制器结果",
                    "controller_result",
                    "output",
                    "data",
                    authoring_role="receipt_or_result_terminal",
                ),
                PortSpec(
                    "strategy_dispatch_evidence",
                    "策略派发证据",
                    "strategy_dispatch_evidence",
                    "output",
                    "data",
                    description="Runner-owned ControllerTask dispatch evidence projection for explicit StrategyEpisode attribution; carries no memory-write authority.",
                ),
            ],
            params=[
                ParamSpec(
                    "controller_kind",
                    "控制器类型",
                    "choice",
                    default="continuous_move_to",
                    choices=["continuous_move_to"],
                    required=True,
                ),
                ParamSpec("target_entity_role", "目标单位角色", "choice", default="",
                          choices=["", "enemy", "boss", "door", "loot", "interactable"]),
                ParamSpec("target_entity_id", "目标单位 ID（可选）", "string", default=""),
                ParamSpec("entity_selector", "多目标选择", "choice", default="", choices=["", "nearest_to_player"]),
                ParamSpec("on_arrival_semantic_action", "到达后语义动作", "string", default=""),
                ParamSpec("on_arrival_press_ms", "到达动作脉冲（毫秒）", "int", default=80, min_value=1, max_value=1000),
                ParamSpec("on_arrival_max_presses", "到达动作最多次数", "int", default=1, min_value=1, max_value=5),
                ParamSpec(
                    "target_mode",
                    "目标来源",
                    "choice",
                    default="scene_path",
                    choices=["scene_path", "action_target", "spatial_action_target"],
                    required=True,
                    description=(
                        "scene_path preserves the sealed legacy controller contract; action_target consumes one safety-admitted "
                        "typed ActionTarget; spatial_action_target consumes one sealed 2D spatial ActionTarget (e.g. minimap doorway) "
                        "while requiring live player entity evidence."
                    ),
                ),
                ParamSpec("player_path", "玩家位置路径", "string", default="player.position.x", required=True),
                ParamSpec("target_path", "目标位置路径", "string", default="navigation.target_position.x", required=True),
                ParamSpec("movement_plane", "移动平面", "choice", default="horizontal", choices=["horizontal", "xy"]),
                ParamSpec("player_y_path", "玩家 Y 路径", "string", default="player.position.y"),
                ParamSpec("target_y_path", "目标 Y 路径", "string", default="navigation.target_position.y"),
                ParamSpec("axis_deadzone", "单轴死区", "float", default=6.0, min_value=0.0, max_value=10000.0),
                ParamSpec("require_entity_evidence", "要求同帧实体与时序身份", "bool", default=False,
                          description="Opt-in strict horizontal navigation over accepted player/target evidence. Rejects ambiguous, lost, changed-source or expired tracks; no new input permission."),
                ParamSpec("latch_target_on_occlusion", "静止目标近距遮挡时锁存续行", "bool", default=False,
                          description="XY 客户区目标。先见到静止目标；仅目标遮挡时，用新鲜的同一玩家轨迹继续接近最后确认的位置。"),
                ParamSpec("latch_max_distance_px", "允许锁存的最后确认距离（像素）", "float", default=240.0,
                          min_value=1.0, max_value=10000.0),
                ParamSpec("calibrate_stationary_target_velocity", "通过静止目标标定移速", "bool", default=False,
                          description="仅适用于 XY、同帧实体证据及静止目标。根据已释放的单轴动作与前后相对像素位移估计移速。"),
                ParamSpec("require_scene_context", "要求场景身份", "bool", default=False,
                          description="With strict entity evidence, require a current classified scene/room/phase identity. Recommended for room-based games; unknown context blocks movement."),
                ParamSpec("stop_radius", "停止半径", "float", default=18.0, min_value=0.0, max_value=10000.0),
                ParamSpec("stop_radius_x", "横向停止范围（可选）", "float", default=None, min_value=0.0, max_value=10000.0,
                          description="XY 模式。两轴均留空时使用原圆形停止半径，填写任一轴后使用矩形范围。"),
                ParamSpec("stop_radius_y", "纵向停止范围（可选）", "float", default=None, min_value=0.0, max_value=10000.0,
                          description="XY 模式。留空时使用停止半径作为此轴的最大偏差。"),
                ParamSpec("face_target_on_arrival", "到位后面向目标", "bool", default=False),
                ParamSpec("max_ticks", "最大修正次数", "int", default=24, min_value=1, max_value=2048),
                ParamSpec("max_duration_ms", "总时限毫秒", "int", default=15000, min_value=1, max_value=120000),
                ParamSpec("pulse_ms", "方向脉冲毫秒", "int", default=70, min_value=1, max_value=10000),
                ParamSpec(
                    "hold_mode",
                    "持键控制模式",
                    "choice",
                    default="discrete_pulse",
                    choices=["discrete_pulse", "continuous_differential"],
                    description=(
                        "discrete_pulse preserves per-tick key_down/key_up pulse semantics; "
                        "continuous_differential keeps unchanged movement keys held across fresh observations "
                        "under a bounded lease within the same InputOwnership and allows XY dual-axis holds."
                    ),
                ),
                ParamSpec(
                    "hold_lease_ms",
                    "连续差分持键租约毫秒（可选）",
                    "int",
                    default=None,
                    min_value=40,
                    max_value=2000,
                    description="Watchdog hold lease upper bound for continuous_differential mode; releases held keys if fresh observation stalls.",
                ),
                ParamSpec("player_occlusion_hold_ms", "玩家短遮挡保留方向（毫秒）", "int", default=0,
                          min_value=0, max_value=450,
                          description="0 关闭。只在差速移动中保留已有持键，不发新键或延长持键租约。"),
                ParamSpec("player_occlusion_hold_max_frames", "玩家短遮挡最大帧数", "int", default=4,
                          min_value=1, max_value=8),
                ParamSpec("unstick_max_attempts", "差速正交脱困次数（0 关闭）", "int", default=0, min_value=0, max_value=4),
                ParamSpec("unstick_pulse_ms", "差速正交脱困脉冲（毫秒）", "int", default=240, min_value=60, max_value=1000),
                ParamSpec(
                    "preemption_probe_interval_ms",
                    "持键抢占探测间隔毫秒",
                    "int",
                    default=16,
                    min_value=1,
                    max_value=1000,
                    description=(
                        "While a continuous semantic key is held, re-observe at this bounded interval and rerun the "
                        "existing exact final-admission rule. This preserves the authored pulse length while allowing "
                        "higher-priority SceneState changes to stop the hold before the next normal pulse boundary."
                    ),
                ),
                ParamSpec("arrival_confirmation_frames", "到达确认帧数", "int", default=2, min_value=1, max_value=16),
                ParamSpec("minimum_progress", "最小进展（位置单位）", "float", default=1.0, min_value=0.0, max_value=10000.0),
                ParamSpec("stuck_tick_limit", "无进展上限", "int", default=3, min_value=1, max_value=64),
                ParamSpec("max_direction_changes", "轴向反转上限（组合开关不计）", "int", default=8, min_value=0, max_value=128),
                ParamSpec("post_action_verify_attempts", "动作后观察次数", "int", default=5, min_value=1, max_value=20),
                ParamSpec("post_action_verify_interval_ms", "动作后观察间隔毫秒", "int", default=60, min_value=0, max_value=1000),
                ParamSpec('reacquire_timeout_ms', '短暂漏检重获取时限（0关闭）', 'int', default=0,
                    min_value=0, max_value=120000,
                    description='Wait without input only while Temporal retains the pinned player/target identity. '
                                'Consumes the existing tick/time budgets; never authorizes retained coordinates or replays an uncertain action.'),
                ParamSpec('concurrent_action', '移动期间单次动作（空对象关闭）', 'json', default={},
                    description='One independent semantic press after after_move_pulses; press_ms requests its release '
                                'within the movement pulse deadline. Receipts report actual timing, not an OS timing guarantee. '
                                'Requires its own fresh scene verification. '
                                'No retry on unknown effect; keys and conflicts come from GameControlProfile.'),
                ParamSpec(
                    "recovery_policy",
                    "有限恢复策略",
                    "json",
                    default={"enabled": False},
                    description=(
                        "Optional bounded recovery for no-progress failure. When enabled, the Controller releases input, "
                        "invalidates the consumed SceneState fact, invokes one allowlisted semantic action, requires a "
                        "newer recovery-verification SceneState, then resumes or terminates fail-closed."
                    ),
                ),
            ],
            capabilities=[
                "stateful_controller",
                "runner_managed",
                "continuous_scene_observation",
                "semantic_control",
                "newer_frame_progress",
                "bounded_ticks",
                "bounded_duration",
                "optional_bounded_recovery",
                "scene_fact_invalidation",
                "recovery_newer_frame_revalidation",
                "terminal_input_release",
                "action_target_exact_preissue_revalidation",
                "recognition_action_target_exact_issue_guard",
                "intra_pulse_exact_preemption_probe",
                "no_direct_input_backend",
                "no_direct_capture",
            ],
            role_tags=["controller", "continuous_move_to", "real_product_closure"],
            runtime=RuntimeMapping(op="controller_task", task_type="controller"),
            card_rows=["Spec: Continuous MoveTo", "执行: unique Runner / fresh SceneState"],
        ),
        NodeSpec(
            spec_id="subblueprint.call",
            label="调用子蓝图",
            category="流程 / 组合",
            description=(
                "在蓝图调用点绑定一个显式子蓝图引用；受严格白名单与受控 Runner 约束，默认不开放未授权生产直跑或隐式输入继承。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "arguments",
                    "调用参数",
                    "subblueprint_arguments",
                    "input",
                    "data",
                    required=False,
                    description="未来调用栈使用的显式参数包；当前仅记录接口绑定，不参与运行。",
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                PortSpec(
                    "result",
                    "调用结果",
                    "subblueprint_result",
                    "output",
                    "data",
                    description="未来调用栈使用的显式结果包；当前仅记录接口绑定，不参与运行。",
                ),
            ],
            params=[
                ParamSpec(
                    "reference_id",
                    "子蓝图引用",
                    "string",
                    default="",
                    required=True,
                    description="必须匹配当前 Blueprint v2 的 project.subblueprints[].id。",
                ),
                ParamSpec(
                    "input_bindings",
                    "输入接口绑定",
                    "json",
                    default={},
                    description="JSON 对象：child_input_name -> arguments 字段名。必填子接口必须绑定或具有默认值。",
                ),
                ParamSpec(
                    "output_bindings",
                    "输出接口绑定",
                    "json",
                    default={},
                    description="JSON 对象：child_output_name -> result 字段名。",
                ),
                ParamSpec(
                    "navigation_label",
                    "导航标签",
                    "string",
                    default="",
                    description="可选：父/子蓝图导航提示文字，不进入 RuntimePlan。",
                ),
            ],
            capabilities=[
                "subblueprint_call_binding",
                "editor_navigation",
                "not_runtime_node",
                "no_screen_change",
            ],
            role_tags=["subblueprint", "call", "composition"],
            runtime=None,
            card_rows=["Spec: 子蓝图调用", "Runtime: production disabled / limited candidate default-off"],
        ),
        # ------------------------------------------------------------------
        # Logic nodes. V4.14.0 keeps control flow explicit via exec/data ports.
        # These are not legacy next/on_error fields; they compile into RuntimePlan
        # branch/wait tasks and are executed by the minimal RuntimePlan runner.
        # ------------------------------------------------------------------
        NodeSpec(
            spec_id="logic.compare",
            label="比较",
            category="逻辑",
            description="比较显式参数或连线传入的数据值，输出布尔结果（纯显式数据流）。",
            inputs=[_exec_in(), PortSpec("left_value", "左值输入", "any", "input", "data"), PortSpec("right_value", "右值输入", "any", "input", "data")],
            outputs=[_success(), _failure(), _bool_output("result", "比较结果")],
            params=[
                ParamSpec("left", "左值", "string", default="1"),
                ParamSpec("operator", "比较", "choice", default="==", choices=["==", "!=", ">", ">=", "<", "<=", "contains"]),
                ParamSpec("right", "右值", "string", default="1"),
                ParamSpec("value_type", "值类型", "choice", default="number", choices=["number", "string", "bool"]),
            ],
            capabilities=["logic_node", "no_screen_change", "safe_to_retry"],
            role_tags=["branch", "logic"],
            runtime=RuntimeMapping(op="compare", task_type="branch"),
            card_rows=["Spec: 比较", "逻辑: Compare"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="logic.scene_state_path_condition",
            label="场景状态路径判断",
            category="逻辑",
            description=(
                "读取连线 SceneState 中的指定点路径并按条件走真/假分支；纯条件判断，无采集、策略或输入权限。"
            ),
            inputs=[_exec_in(), PortSpec("scene_state", "场景状态", "scene_state", "input", "data", required=True)],
            outputs=[
                PortSpec("true", "True", "exec", "output", "exec"),
                PortSpec("false", "False", "exec", "output", "exec"),
                _failure(),
                _bool_output("result", "判断结果"),
                PortSpec("actual", "实际值", "any", "output", "data", type_policy="dynamic_source"),
            ],
            params=[
                ParamSpec("path", "状态路径", "string", default="measurements.success.value", required=True),
                ParamSpec("operator", "比较", "choice", default=">=", choices=["==", "!=", ">", ">=", "<", "<=", "contains", "within_radius_2d"]),
                ParamSpec("expected", "期望值", "json", default=0.5),
                ParamSpec("require_fresh", "要求新鲜 SceneState", "bool", default=True),
            ],
            capabilities=["logic_node", "scene_state_condition", "branching", "no_input", "no_screen_change"],
            role_tags=["branch", "logic", "scene_state"],
            runtime=RuntimeMapping(op="scene_state_path_condition", task_type="branch", output_success="true", output_failure="false"),
            card_rows=["Spec: SceneState Path Condition", "逻辑: dotted path compare / zero input"],
        ),
        NodeSpec(
            spec_id="logic.branch",
            label="布尔分支",
            category="逻辑",
            description="根据输入的布尔数据或参数值，将执行流路由到真或假分支。",
            inputs=[_exec_in(), _bool_input("condition", "条件")],
            outputs=[
                PortSpec("true", "True", "exec", "output", "exec"),
                PortSpec("false", "False", "exec", "output", "exec"),
                _failure(),
            ],
            params=[ParamSpec("default_condition", "默认条件", "bool", default=False, description="没有连接 bool 数据输入时使用。")],
            capabilities=["logic_node", "branching", "no_screen_change", "safe_to_retry"],
            role_tags=["branch", "logic"],
            runtime=RuntimeMapping(op="branch", task_type="branch", output_success="true", output_failure="false"),
            card_rows=["Spec: 布尔分支", "逻辑: Branch"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="logic.wait_until",
            label="等待条件",
            category="逻辑",
            description="持续等待布尔条件或识别结果变为真；超过时限时从超时端口退出。",
            inputs=[
                _exec_in(),
                _bool_input("condition", "布尔条件"),
                PortSpec("recognition", "识别结果", "recognition_result", "input", "data", required=False),
            ],
            outputs=[
                _success(),
                PortSpec("timeout", "超时", "exec", "output", "exec"),
                _failure(),
            ],
            params=[
                ParamSpec("mock_condition", "模拟条件", "bool", default=True, description="未连接条件输入时使用。"),
                ParamSpec("timeout_ms", "超时毫秒", "int", default=1000, min_value=0),
                ParamSpec("interval_ms", "轮询毫秒", "int", default=100, min_value=0),
            ],
            capabilities=["logic_node", "wait", "branching", "consumes_time", "safe_to_retry"],
            role_tags=["wait", "branch", "logic"],
            runtime=RuntimeMapping(op="wait_until", task_type="wait"),
            card_rows=["Spec: 等待条件", "逻辑: WaitUntil"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="logic.selector",
            label="多路选择",
            category="逻辑",
            description="按顺序评估最多三个显式布尔条件，并路由到首个命中的执行分支。",
            inputs=[
                _exec_in(),
                _bool_input("case_a", "候选A"),
                _bool_input("case_b", "候选B"),
                _bool_input("case_c", "候选C"),
            ],
            outputs=[
                PortSpec("case_a", "A", "exec", "output", "exec"),
                PortSpec("case_b", "B", "exec", "output", "exec"),
                PortSpec("case_c", "C", "exec", "output", "exec"),
                PortSpec("fallback", "默认", "exec", "output", "exec"),
                _failure(),
            ],
            params=[
                ParamSpec("default_a", "默认A", "bool", default=False),
                ParamSpec("default_b", "默认B", "bool", default=False),
                ParamSpec("default_c", "默认C", "bool", default=False),
            ],
            capabilities=["logic_node", "branching", "no_screen_change", "safe_to_retry"],
            role_tags=["branch", "logic"],
            runtime=RuntimeMapping(op="selector", task_type="branch", output_success="case_a", output_failure="fallback"),
            card_rows=["Spec: 多路选择", "逻辑: Selector"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="logic.wait_any",
            label="等待任意条件",
            category="逻辑",
            description=(
                "WaitAny v2：激活后持续轮询最多 5 条外部条件链；任意条件成立即走 success，"
                "全部未命中直到 timeout 走 timeout。用于补齐一代目等待任意条件语义，并为后续 EventBus polling/timeout 打前置。"
            ),
            inputs=[
                _exec_in(),
                _recognition_result_input("recognition", "识别结果", required=False),
                _action_target_v1_input("target", "动作目标", required=False),
                *_wait_any_condition_bool_inputs(),
            ],
            outputs=[
                _success(),
                PortSpec("timeout", "超时/未命中", "exec", "output", "exec"),
                _failure(),
                _condition_result_output("condition_result", "等待结果"),
                PortSpec("recognition_result", "识别结果", "recognition_result", "output", "data"),
                _action_target_v1_output("action_target", "动作目标"),
                _number_output("matched_index", "命中序号"),
                _string_output("matched_name", "命中名称"),
                _number_output("matched_score", "命中分数"),
                _number_output("attempts", "轮询次数"),
            ],
            params=_wait_any_params(),
            capabilities=["logic_node", "wait", "branching", "wait_any_v2", "consumes_time", "safe_to_retry", "strict_port_contract"],
            role_tags=["wait", "branch", "logic", "wait_any"],
            runtime=RuntimeMapping(op="wait_any", task_type="wait"),
            card_rows=[
                "Spec: 等待任意条件",
                "语义: 任意条件命中 -> success / 超时 -> timeout",
                "边界: 固定 5 条条件，动态端口后续",
            ],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),

        NodeSpec(
            spec_id="logic.condition_group",
            label="条件组判断",
            category="逻辑",
            description=(
                "ConditionGroup v2：立即评估固定 5 条条件，按 priority/order 路由到 case_1..case_5 或 none_matched。"
                "流程输出不携带数据；condition_result / recognition_result / action_target 均为独立数据端口。"
            ),
            inputs=[
                _exec_in(),
                _recognition_result_input("recognition", "识别结果", required=False),
                _action_target_v1_input("target", "动作目标", required=False),
                *_condition_case_bool_inputs(),
            ],
            outputs=[
                *_condition_case_exec_outputs(),
                PortSpec("none_matched", "未命中", "exec", "output", "exec"),
                _failure(),
                _condition_result_output("condition_result", "条件结果"),
                PortSpec("recognition_result", "识别结果", "recognition_result", "output", "data"),
                _action_target_v1_output("action_target", "动作目标"),
                _number_output("matched_index", "命中序号"),
                _string_output("matched_name", "命中名称"),
                _number_output("matched_score", "命中分数"),
            ],
            params=_condition_group_params(),
            capabilities=["logic_node", "branching", "condition_group_v2", "no_screen_change", "safe_to_retry", "strict_port_contract"],
            role_tags=["branch", "logic", "condition_group"],
            runtime=RuntimeMapping(op="condition_group", task_type="branch"),
            card_rows=[
                "Spec: 条件组判断",
                "布局: data 上半区 / exec 下半区",
                "边界: 固定 5 cases，动态端口后续",
            ],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),

        NodeSpec(
            spec_id="condition.from_recognition",
            label="识别转条件",
            category="逻辑",
            description=(
                "Condition Predicate Adapter：把 recognition_result 显式整理成 bool / condition_result，"
                "并可同步输出 action_target。ConditionGroup 只消费整理后的 bool，不直接负责截图识别。"
            ),
            inputs=[_exec_in(), _recognition_result_input("recognition", "识别结果", required=True)],
            outputs=[
                _success(),
                _failure(),
                _bool_output("result", "条件成立"),
                _condition_result_output("condition_result", "条件结果"),
                PortSpec("recognition_result", "识别结果", "recognition_result", "output", "data"),
                _action_target_v1_output("action_target", "动作目标"),
                _number_output("score", "分数"),
            ],
            params=[
                ParamSpec("min_score", "最低分", "float", default=0.85, min_value=0.0, max_value=1.0),
                ParamSpec("require_match", "要求命中", "bool", default=True),
                ParamSpec("anchor", "目标锚点", "choice", default="center", choices=list(BBOX_ANCHORS)),
                ParamSpec("offset_x", "偏移X", "int", default=0),
                ParamSpec("offset_y", "偏移Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="source", choices=_coordinate_space_choices(include_source=True)),
                ParamSpec("emit_action_target", "输出动作目标", "bool", default=True),
            ],
            capabilities=["condition_predicate", "logic_node", "no_screen_change", "safe_to_retry", "strict_port_contract"],
            role_tags=["condition", "adapter", "logic"],
            runtime=RuntimeMapping(op="condition_from_recognition", task_type="branch"),
            card_rows=["Spec: 识别转条件", "输入: recognition_result", "输出: bool / condition_result / action_target"],
        ),
        NodeSpec(
            spec_id="condition.score_check",
            label="识别分数判断",
            category="逻辑",
            description="Condition Predicate Adapter：判断 recognition_result 的 matched/score 是否达到阈值，输出 bool / condition_result。",
            inputs=[_exec_in(), _recognition_result_input("recognition", "识别结果", required=True)],
            outputs=[
                _success(),
                _failure(),
                _bool_output("result", "条件成立"),
                _condition_result_output("condition_result", "条件结果"),
                _number_output("score", "分数"),
            ],
            params=[
                ParamSpec("min_score", "最低分", "float", default=0.85, min_value=0.0, max_value=1.0),
                ParamSpec("require_match", "要求命中", "bool", default=True),
            ],
            capabilities=["condition_predicate", "logic_node", "no_screen_change", "safe_to_retry", "strict_port_contract"],
            role_tags=["condition", "adapter", "logic"],
            runtime=RuntimeMapping(op="condition_score_check", task_type="branch"),
            card_rows=["Spec: 识别分数判断", "输入: recognition_result", "输出: bool / condition_result"],
        ),
        NodeSpec(
            spec_id="condition.action_target_exists",
            label="动作目标存在",
            category="逻辑",
            description="Condition Predicate Adapter：判断 ActionTarget v1 是否存在且有可用坐标，输出 bool / condition_result。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标", required=False)],
            outputs=[
                _success(),
                _failure(),
                _bool_output("result", "目标存在"),
                _condition_result_output("condition_result", "条件结果"),
                _action_target_v1_output("action_target", "动作目标"),
            ],
            params=[ParamSpec("require_valid_xy", "要求有效坐标", "bool", default=True)],
            capabilities=["condition_predicate", "logic_node", "no_screen_change", "safe_to_retry", "strict_port_contract"],
            role_tags=["condition", "adapter", "logic"],
            runtime=RuntimeMapping(op="condition_action_target_exists", task_type="branch"),
            card_rows=["Spec: 动作目标存在", "输入: action_target", "输出: bool / condition_result"],
        ),
        NodeSpec(
            spec_id="condition.action_effect_verified",
            label="动作效果已验证",
            category="逻辑",
            description=(
                "Condition Predicate Adapter：消费 Action Effect Verification 的正式类型化结果，"
                "仅在结果明确 verified=true 时成立，并输出 bool / condition_result。"
            ),
            inputs=[
                _exec_in(),
                PortSpec(
                    "verification_result",
                    "效果验证结果",
                    "action_effect_verification_result",
                    "input",
                    "data",
                    required=True,
                ),
            ],
            outputs=[
                _success(),
                _failure(),
                _bool_output("result", "效果已验证"),
                _condition_result_output("condition_result", "条件结果"),
            ],
            params=[],
            capabilities=[
                "condition_predicate",
                "post_action_effect_verification",
                "logic_node",
                "no_screen_change",
                "safe_to_retry",
                "strict_port_contract",
            ],
            role_tags=["condition", "verification", "adapter", "logic"],
            runtime=RuntimeMapping(op="condition_action_effect_verified", task_type="branch"),
            card_rows=["Spec: 动作效果已验证", "输入: action_effect_verification_result"],
        ),
        NodeSpec(
            spec_id="logic.bool_and",
            label="布尔 AND",
            category="逻辑",
            description="显式布尔组合节点：a AND b。用于把多个 predicate 合并后接入 ConditionGroup case_bool。",
            inputs=[_exec_in(), _bool_input("a", "A"), _bool_input("b", "B")],
            outputs=[_success(), _failure(), _bool_output("result", "A AND B")],
            params=[ParamSpec("default_a", "默认A", "bool", default=False), ParamSpec("default_b", "默认B", "bool", default=False)],
            capabilities=["logic_node", "boolean_operator", "no_screen_change", "safe_to_retry"],
            role_tags=["logic", "bool"],
            runtime=RuntimeMapping(op="logic_bool_and", task_type="branch"),
            card_rows=["Spec: 布尔 AND", "输出: bool"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="logic.bool_or",
            label="布尔 OR",
            category="逻辑",
            description="显式布尔组合节点：a OR b。用于把多个 predicate 合并后接入 ConditionGroup case_bool。",
            inputs=[_exec_in(), _bool_input("a", "A"), _bool_input("b", "B")],
            outputs=[_success(), _failure(), _bool_output("result", "A OR B")],
            params=[ParamSpec("default_a", "默认A", "bool", default=False), ParamSpec("default_b", "默认B", "bool", default=False)],
            capabilities=["logic_node", "boolean_operator", "no_screen_change", "safe_to_retry"],
            role_tags=["logic", "bool"],
            runtime=RuntimeMapping(op="logic_bool_or", task_type="branch"),
            card_rows=["Spec: 布尔 OR", "输出: bool"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="logic.bool_not",
            label="布尔 NOT",
            category="逻辑",
            description="显式布尔反相节点：NOT value。用于构造否定条件。",
            inputs=[_exec_in(), _bool_input("value", "输入")],
            outputs=[_success(), _failure(), _bool_output("result", "NOT 输入")],
            params=[ParamSpec("default_value", "默认输入", "bool", default=False)],
            capabilities=["logic_node", "boolean_operator", "no_screen_change", "safe_to_retry"],
            role_tags=["logic", "bool"],
            runtime=RuntimeMapping(op="logic_bool_not", task_type="branch"),
            card_rows=["Spec: 布尔 NOT", "输出: bool"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="condition.debug_log",
            label="条件调试日志",
            category="逻辑",
            description="打印 ConditionResult v1 的关键字段，方便确认条件为什么成立/不成立。",
            inputs=[_exec_in(), _condition_result_input("condition_result", "条件结果", required=True)],
            outputs=[_success(), _failure()],
            params=[ParamSpec("prefix", "日志前缀", "string", default="[COND_DEBUG]")],
            capabilities=["debug", "condition_predicate", "no_screen_change", "safe_to_retry"],
            role_tags=["debug", "condition"],
            runtime=RuntimeMapping(op="condition_debug_log", task_type="diagnostic"),
            card_rows=["Spec: 条件调试日志", "输入: condition_result"],
        ),
        NodeSpec(
            spec_id="state.set",
            label="设置状态",
            category="状态机",
            description="StateMachine v0.1：设置当前状态和作用域。用于把局部流程开始收束为可观察的状态流，不启动后台调度。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _string_output("state", "当前状态"), _string_output("scope", "当前作用域")],
            params=[
                ParamSpec("state_id", "状态 ID", "string", default="default", description="例如 menu / battle / loot / recovery。"),
                ParamSpec("scope", "作用域", "string", default="", description="留空时按 MonitorScope 配置或 default_scope 自动选择。"),
            ],
            capabilities=["state_machine_v0_1", "state_node", "monitor_scope_v1", "no_screen_change", "safe_to_retry"],
            role_tags=["state", "state_machine", "scope"],
            runtime=RuntimeMapping(op="state_set", task_type="state"),
            card_rows=["Spec: 设置状态", "状态机: set current_state / active_scope"],
        ),
        NodeSpec(
            spec_id="state.transition",
            label="状态切换",
            category="状态机",
            description="StateMachine v0.1：可选校验 from_state 后切换到 to_state，并记录 transition history。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _string_output("state", "当前状态"), _string_output("scope", "当前作用域")],
            params=[
                ParamSpec("from_state", "来源状态", "string", default="", description="留空表示任意当前状态都可切换。"),
                ParamSpec("to_state", "目标状态", "string", default="default"),
                ParamSpec("scope", "目标作用域", "string", default="", description="留空时按 MonitorScope 配置或 default_scope 自动选择。"),
            ],
            capabilities=["state_machine_v0_1", "state_node", "monitor_scope_v1", "branching", "no_screen_change", "safe_to_retry"],
            role_tags=["state", "state_machine", "transition"],
            runtime=RuntimeMapping(op="state_transition", task_type="state"),
            card_rows=["Spec: 状态切换", "状态机: transition current_state"],
        ),
        NodeSpec(
            spec_id="state.assert",
            label="状态断言",
            category="状态机",
            description="StateMachine v0.1：检查当前状态是否为 expected_state。通过走 success，不通过走 failure。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _string_output("state", "当前状态"), _string_output("scope", "当前作用域")],
            params=[ParamSpec("expected_state", "期望状态", "string", default="default")],
            capabilities=["state_machine_v0_1", "state_node", "branching", "no_screen_change", "safe_to_retry"],
            role_tags=["state", "state_machine", "assert"],
            runtime=RuntimeMapping(op="state_assert", task_type="state"),
            card_rows=["Spec: 状态断言", "状态机: assert current_state"],
        ),
        NodeSpec(
            spec_id="monitor.scope_status",
            label="作用域状态",
            category="Watcher / Monitor",
            description="MonitorScope v1：输出当前状态机作用域摘要，用于调试 watcher/monitor 作用域收束。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _string_output("state", "当前状态"), _string_output("scope", "当前作用域")],
            params=[],
            capabilities=["monitor_scope_v1", "state_machine_v0_1", "monitor_v2", "no_screen_change", "safe_to_retry"],
            role_tags=["monitor", "scope", "state_machine"],
            runtime=RuntimeMapping(op="monitor_scope_status", task_type="monitor"),
            card_rows=["Spec: 作用域状态", "MonitorScope: current scope"],
        ),

        NodeSpec(
            spec_id="flow.sequence",
            label="流程序列",
            category="流程",
            description=(
                "将一条执行流按固定先后顺序依次分发到多个顺序执行分支（then_1～then_4），数据连线仍显式连接。"
            ),
            inputs=[_exec_in()],
            outputs=[
                PortSpec("then_1", "Then 1", "exec", "output", "exec"),
                PortSpec("then_2", "Then 2", "exec", "output", "exec"),
                PortSpec("then_3", "Then 3", "exec", "output", "exec"),
                PortSpec("then_4", "Then 4", "exec", "output", "exec"),
                _failure(),
            ],
            params=[],
            capabilities=["flow_control", "branching", "no_screen_change", "safe_to_retry"],
            role_tags=["flow", "logic"],
            runtime=RuntimeMapping(op="flow_sequence", task_type="branch"),
            card_rows=["Spec: 流程序列", "流程: Sequence"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        # ------------------------------------------------------------------
        # Variables / timers / expressions. V4.14.1 adds stateful flow support
        # through explicit NodeSpec/PortSpec/RuntimeTask boundaries. This is not
        # the old ctx.vars hidden protocol; the runner uses dedicated stores.
        # ------------------------------------------------------------------
        NodeSpec(
            spec_id="variable.set",
            label="设置变量",
            category="变量系统",
            description="向当前运行上下文的变量表写入指定名称的变量值。",
            inputs=[_exec_in(), _string_input("value", "输入值")],
            outputs=[_success(), _failure(), _string_output("value", "变量值")],
            params=[
                ParamSpec("name", "变量名", "string", default="count", required=True),
                ParamSpec("value", "值", "string", default="1"),
                ParamSpec("value_type", "值类型", "choice", default="number", choices=["number", "string", "bool"]),
            ],
            capabilities=["state_node", "variable_node", "no_screen_change", "safe_to_retry"],
            role_tags=["variable", "state"],
            runtime=RuntimeMapping(op="variable_set", task_type="variable"),
            card_rows=["Spec: 设置变量", "状态: Variable Set"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="variable.get",
            label="读取变量",
            category="变量系统",
            description="从当前运行上下文的变量表读取指定名称的变量值。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _string_output("value", "变量值"), _bool_output("exists", "存在")],
            params=[
                ParamSpec("name", "变量名", "string", default="count", required=True),
                ParamSpec("default", "默认值", "string", default="0"),
                ParamSpec("value_type", "值类型", "choice", default="number", choices=["number", "string", "bool"]),
            ],
            capabilities=["state_node", "variable_node", "no_screen_change", "safe_to_retry"],
            role_tags=["variable", "state"],
            runtime=RuntimeMapping(op="variable_get", task_type="variable"),
            card_rows=["Spec: 读取变量", "状态: Variable Get"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="variable.add",
            label="变量加法",
            category="变量系统",
            description="给运行上下文中指定名称的数值变量加上增量并写回。",
            inputs=[_exec_in(), _number_input("delta_value", "增量输入")],
            outputs=[_success(), _failure(), _string_output("value", "变量值")],
            params=[
                ParamSpec("name", "变量名", "string", default="count", required=True),
                ParamSpec("delta", "增量", "float", default=1.0),
                ParamSpec("initial", "初始值", "float", default=0.0),
            ],
            capabilities=["state_node", "variable_node", "no_screen_change", "safe_to_retry"],
            role_tags=["variable", "state"],
            runtime=RuntimeMapping(op="variable_add", task_type="variable"),
            card_rows=["Spec: 变量加法", "状态: Variable Add"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="timer.start",
            label="启动计时器",
            category="计时器",
            description="在当前运行上下文中启动或重置指定名称的计时器。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _timer_output("timer", "计时器")],
            params=[ParamSpec("name", "计时器名", "string", default="main_timer", required=True)],
            capabilities=["state_node", "timer_node", "no_screen_change", "safe_to_retry"],
            role_tags=["timer", "state"],
            runtime=RuntimeMapping(op="timer_start", task_type="timer"),
            card_rows=["Spec: 启动计时器", "状态: Timer Start"],
        ),
        NodeSpec(
            spec_id="timer.read",
            label="读取计时器",
            category="计时器",
            description="读取指定名称计时器已流逝的毫秒数。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _number_output("elapsed_ms", "耗时ms"), _bool_output("exists", "存在")],
            params=[ParamSpec("name", "计时器名", "string", default="main_timer", required=True)],
            capabilities=["state_node", "timer_node", "no_screen_change", "safe_to_retry"],
            role_tags=["timer", "state"],
            runtime=RuntimeMapping(op="timer_read", task_type="timer"),
            card_rows=["Spec: 读取计时器", "状态: Timer Read"],
        ),
        NodeSpec(
            spec_id="timer.check",
            label="计时判断",
            category="计时器",
            description="将指定计时器已流逝毫秒数与阈值比较，按结果走真/假分支。",
            inputs=[_exec_in(), _number_input("elapsed_ms", "耗时输入")],
            outputs=[PortSpec("true", "True", "exec", "output", "exec"), PortSpec("false", "False", "exec", "output", "exec"), _failure(), _bool_output("result", "判断结果"), _number_output("elapsed_ms", "耗时ms")],
            params=[
                ParamSpec("name", "计时器名", "string", default="main_timer", required=True),
                ParamSpec("operator", "比较", "choice", default=">=", choices=["==", "!=", ">", ">=", "<", "<="]),
                ParamSpec("threshold_ms", "阈值ms", "float", default=0.0, min_value=0.0),
            ],
            capabilities=["state_node", "timer_node", "branching", "no_screen_change", "safe_to_retry"],
            role_tags=["timer", "branch", "state"],
            runtime=RuntimeMapping(op="timer_check", task_type="branch", output_success="true", output_failure="false"),
            card_rows=["Spec: 计时判断", "状态: Timer Check"],
        ),
        NodeSpec(
            spec_id="logic.expression",
            label="表达式判断",
            category="逻辑",
            description="基于当前运行上下文变量表求值安全表达式，并路由到真/假分支。",
            inputs=[_exec_in()],
            outputs=[PortSpec("true", "True", "exec", "output", "exec"), PortSpec("false", "False", "exec", "output", "exec"), _failure(), _bool_output("result", "表达式结果"), _string_output("value", "表达式值")],
            params=[ParamSpec("expression", "表达式", "string", default="count >= 3 and flag == True")],
            capabilities=["logic_node", "expression_node", "branching", "no_screen_change", "safe_to_retry"],
            role_tags=["branch", "logic", "expression"],
            runtime=RuntimeMapping(op="expression", task_type="branch", output_success="true", output_failure="false"),
            card_rows=["Spec: 表达式判断", "逻辑: Expression"],
        ),

        # ------------------------------------------------------------------
        # ActionTarget v1. These nodes create explicit reusable action-target
        # data objects. Input nodes consume ActionTarget instead of mixing
        # x/y/resource/recognition fallback fields into action params.
        # ------------------------------------------------------------------
        NodeSpec(
            spec_id="target.from_scene_state",
            label="场景状态动态目标",
            category="动作目标",
            description=(
                "从新鲜 SceneState 的导航目标生成动态 ActionTarget v1；坐标与溯源完全来自当帧视觉或结构化观察，不使用写死坐标。"
            ),
            inputs=[_exec_in(), PortSpec("scene_state", "场景状态", "scene_state", "input", "data", required=True)],
            outputs=[
                _success(),
                _failure(),
                _action_target_v1_output("target", "动作目标"),
                _number_output("x", "X"),
                _number_output("y", "Y"),
                _bool_output("visible", "目标可见"),
            ],
            params=[
                ParamSpec("navigation_path", "目标路径", "string", default="navigation.target_position"),
                ParamSpec("require_exact_entity_evidence", "要求当前实体证据和发出前复核", "bool", default=False),
                ParamSpec("max_issue_source_frame_age_ms", "发出前最大观察年龄 ms", "int", default=500, min_value=1, max_value=10000),
                ParamSpec(
                    "expected_target_id",
                    "期望目标 ID",
                    "string",
                    default="",
                    description=(
                        "可选稳定 SceneState navigation.target_id 约束；非空时当前 fresh SceneState "
                        "必须仍选择同一目标 ID，否则 fail-closed。不会按坐标猜测或重新识别。"
                    ),
                ),
                ParamSpec("require_visible", "要求目标可见", "bool", default=True),
                ParamSpec("require_fresh", "要求新鲜 SceneState", "bool", default=True),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
            ],
            capabilities=["target_node", "scene_state_target_bridge", "dynamic_action_target", "fresh_evidence_required", "coordinate_sensitive", "no_input"],
            role_tags=["target", "scene_state", "dynamic"],
            runtime=RuntimeMapping(op="target_from_scene_state", task_type="target"),
            card_rows=["Spec: SceneState Dynamic Target", "目标: fresh SceneState -> ActionTarget"],
        ),
        NodeSpec(
            spec_id="target.tactical_group_from_scene_state",
            label="场景多单位战术目标",
            category="动作目标",
            description=(
                "将新鲜 SceneState 投影为多单位框选目标（起止点）与战术右键目标（集火高威胁/残血、单兵侦察、方向避障或后撤），纯只读投影无输入权限。"
            ),
            inputs=[_exec_in(), PortSpec("scene_state", "场景状态", "scene_state", "input", "data", required=True)],
            outputs=[
                _success(),
                _failure(),
                _action_target_v1_output("from_target", "框选起点"),
                _action_target_v1_output("to_target", "框选终点"),
                _action_target_v1_output("order_target", "指令目标"),
                _string_output("decision", "战术决策"),
                _number_output("member_count", "选中单位数"),
                _number_output("power_ratio", "战力比"),
            ],
            params=[
                ParamSpec("mode", "模式", "choice", default="tactical_engagement", choices=["tactical_engagement", "group_select_only", "single_scout_unit", "directional_anchor_offset"]),
                ParamSpec("friendly_role", "友方角色", "string", default="ally"),
                ParamSpec("enemy_role", "敌方角色", "string", default="enemy"),
                ParamSpec("friendly_selector", "友方筛选", "string", default=""),
                ParamSpec("enemy_selector", "敌方筛选", "string", default=""),
                ParamSpec("focus_rule", "集火规则", "choice", default="highest_threat", choices=["highest_threat", "threat_priority_focus", "lowest_hp", "nearest_to_player", "highest_confidence", "unique"]),
                ParamSpec("scout_rule", "单兵侦察规则", "choice", default="closest_to_destination", choices=["closest_to_destination", "fringe_farthest_from_centroid", "lowest_threat", "highest_hp"]),
                ParamSpec("offset_mode", "方向偏移模式", "choice", default="toward_threat", choices=["toward_threat", "away_from_threat", "flank_left", "flank_right"]),
                ParamSpec("offset_distance_px", "方向偏移距离px", "float", default=140.0, min_value=1.0, max_value=2000.0),
                ParamSpec("clearance_px", "避障安全边距px", "float", default=24.0, min_value=0.0, max_value=400.0),
                ParamSpec("retreat_hp_ratio", "残血后撤阈值", "float", default=0.35, min_value=0.0, max_value=1.0),
                ParamSpec("retreat_power_ratio", "劣势全撤战力比", "float", default=0.65, min_value=0.0, max_value=10.0),
                ParamSpec("retreat_distance_px", "后撤距离px", "float", default=160.0, min_value=1.0, max_value=2000.0),
                ParamSpec("retreat_anchor_x", "后撤锚点X(-1自动)", "int", default=-1),
                ParamSpec("retreat_anchor_y", "后撤锚点Y(-1自动)", "int", default=-1),
                ParamSpec("max_cluster_radius_px", "聚类半径px(0不限)", "float", default=0.0, min_value=0.0, max_value=4000.0),
                ParamSpec("box_padding_px", "框选边距px", "float", default=12.0, min_value=0.0, max_value=200.0),
                ParamSpec("bounds_x", "视口X", "int", default=0),
                ParamSpec("bounds_y", "视口Y", "int", default=0),
                ParamSpec("bounds_width", "视口宽(0不限)", "int", default=0, min_value=0),
                ParamSpec("bounds_height", "视口高(0不限)", "int", default=0, min_value=0),
                ParamSpec("require_fresh", "要求新鲜 SceneState", "bool", default=True),
            ],
            capabilities=["target_node", "scene_state_target_bridge", "dynamic_action_target", "fresh_evidence_required", "coordinate_sensitive", "no_input"],
            role_tags=["target", "scene_state", "dynamic", "multi_unit"],
            runtime=RuntimeMapping(op="target_tactical_group_from_scene_state", task_type="target"),
            card_rows=["Spec: Multi-Unit Tactical Target", "目标: SceneState -> DragBox + Order"],
        ),
        NodeSpec(
            spec_id="target.hazard_evasion_from_scene_state",
            label="Boss 机制躲避判定（红圈 / 跳跃）",
            category="动作目标",
            description=(
                "基于新鲜 SceneState 实时判断玩家是否处于红圈危险区或触发震波/跳跃信号，"
                "自动计算最短安全脱困方向与目标点，分流至 jump_telegraph / evade_hazard / safe_window。纯只读判定，不持有输入权限。"
            ),
            inputs=[_exec_in(), PortSpec("scene_state", "场景状态", "scene_state", "input", "data", required=True)],
            outputs=[
                PortSpec("jump_telegraph", "触发跳跃/无敌帧", "exec", "output", "exec"),
                PortSpec("evade_hazard", "红圈走位躲避", "exec", "output", "exec"),
                PortSpec("safe_window", "安全窗口", "exec", "output", "exec"),
                _failure(),
                _action_target_v1_output("evasion_target", "安全脱困目标"),
                _action_target_v1_output("boss_target", "Boss 目标"),
                _string_output("decision", "机制决策"),
                _string_output("escape_key", "主脱困方向键"),
                _string_output("escape_direction", "脱困方向"),
                _bool_output("in_hazard", "处于危险区"),
                _bool_output("jump_required", "需要跳跃"),
                _bool_output("safe_to_attack", "可安全输出"),
                _number_output("hazard_count", "危险区数量"),
            ],
            params=[
                ParamSpec("player_role", "玩家角色", "string", default="player"),
                ParamSpec("hazard_role", "红圈/危险区角色", "string", default="hazard"),
                ParamSpec("telegraph_role", "跳跃信号角色", "string", default="telegraph"),
                ParamSpec("telegraph_fact_path", "跳跃信号事实路径", "string", default="facts.boss.jump_telegraph"),
                ParamSpec("boss_role", "Boss 角色", "string", default="boss"),
                ParamSpec("safety_margin_px", "安全外扩边距px", "float", default=28.0, min_value=0.0, max_value=300.0),
                ParamSpec("escape_step_px", "单次脱困步距px", "float", default=135.0, min_value=10.0, max_value=1000.0),
                ParamSpec("up_key", "上键", "string", default="w"),
                ParamSpec("down_key", "下键", "string", default="s"),
                ParamSpec("left_key", "左键", "string", default="a"),
                ParamSpec("right_key", "右键", "string", default="d"),
                ParamSpec("bounds_x", "场地X", "int", default=0),
                ParamSpec("bounds_y", "场地Y", "int", default=0),
                ParamSpec("bounds_width", "场地宽(0不限)", "int", default=0, min_value=0),
                ParamSpec("bounds_height", "场地高(0不限)", "int", default=0, min_value=0),
                ParamSpec("require_fresh", "要求新鲜 SceneState", "bool", default=True),
            ],
            capabilities=["target_node", "scene_state_target_bridge", "dynamic_action_target", "fresh_evidence_required", "coordinate_sensitive", "no_input"],
            role_tags=["target", "scene_state", "dynamic", "hazard_evasion", "boss_mechanic"],
            runtime=RuntimeMapping(op="target_hazard_evasion_from_scene_state", task_type="target"),
            card_rows=["Spec: Boss Mechanic Evasion", "分支: 跳跃 / 红圈走位 / 安全输出"],
        ),
        NodeSpec(
            spec_id="target.point",
            label="固定点目标",
            category="动作目标",
            description="按显式给定的 X / Y 坐标创建一个固定点 ActionTarget v1。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _action_target_v1_output("target", "动作目标"), _number_output("x", "X"), _number_output("y", "Y")],
            params=[
                ParamSpec("x", "X", "int", default=0),
                ParamSpec("y", "Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("source_label", "来源标记", "string", default="manual_point"),
            ],
            capabilities=["target_node", "coordinate_sensitive", "no_screen_change", "safe_to_retry"],
            role_tags=["target"],
            runtime=RuntimeMapping(op="target_point", task_type="target"),
            card_rows=["Spec: 固定点目标", "目标: ActionTarget Point"],
        ),
        NodeSpec(
            spec_id="target.from_resource_point",
            label="点资源转目标",
            category="动作目标",
            description="由已保存的点资源创建对应的 ActionTarget v1。",
            inputs=[_exec_in(), _point_resource_input("point", "点资源")],
            outputs=[_success(), _failure(), _action_target_v1_output("target", "动作目标"), _number_output("x", "X"), _number_output("y", "Y")],
            params=[
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec("fallback_x", "备用 X", "int", default=0),
                ParamSpec("fallback_y", "备用 Y", "int", default=0),
                ParamSpec("fallback_coordinate_space", "备用坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ],
            capabilities=["target_node", "coordinate_sensitive", "no_screen_change", "safe_to_retry"],
            role_tags=["target"],
            runtime=RuntimeMapping(op="target_from_resource_point", task_type="target"),
            card_rows=["Spec: 点资源转目标", "目标: ResourcePoint -> ActionTarget"],
        ),
        NodeSpec(
            spec_id="target.from_structured_geometry",
            label="结构化几何转目标",
            category="动作目标",
            description=(
                "从运行期结构化记录中按有界路径提取点或框几何并构造 ActionTarget v1，可选附带识别证据保留采集溯源。"
            ),
            inputs=[
                _exec_in(),
                _any_input("record", "结构化记录", required=True),
                _recognition_result_input("evidence", "可选识别证据", required=False),
            ],
            outputs=[
                _success(),
                _failure(),
                _action_target_v1_output("target", "动作目标"),
                _number_output("x", "X"),
                _number_output("y", "Y"),
                _string_output("geometry_kind", "几何类型"),
                _bool_output("evidence_attached", "已附加证据"),
                _string_output("error_code", "错误代码"),
            ],
            params=[
                ParamSpec(
                    "geometry_path",
                    "几何路径",
                    "string",
                    default="box",
                    description="结构化记录内 point/box 对象的 bounded dot-path；$ 或空字符串表示记录根对象。",
                ),
                ParamSpec(
                    "geometry_kind",
                    "几何类型",
                    "choice",
                    default="auto",
                    choices=["auto", "point", "box"],
                    description="auto 根据 width/height/right/bottom 判断 box，否则使用 x/y point；不执行语义猜测。",
                ),
                ParamSpec(
                    "anchor",
                    "框锚点",
                    "choice",
                    default="center",
                    choices=list(BBOX_ANCHORS),
                    description="geometry_kind=box 时从结构化框选择动作点；point 模式忽略此参数。",
                ),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="source", choices=_coordinate_space_choices(include_source=True), description="source 要求连接 evidence 并继承其 coordinate_space；其他值为显式作者声明。"),
                ParamSpec("require_evidence", "要求识别证据", "bool", default=False, description="为 true 时 evidence 未连接/无效即走 failure；节点本身不会重新识别。"),
                ParamSpec("require_evidence_match", "要求证据命中", "bool", default=True, description="连接 evidence 时可要求 matched/hit/ok 为真。"),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec(
                    "max_issue_source_frame_age_ms",
                    "发出输入时来源帧最大年龄 ms",
                    "int",
                    default=0,
                    min_value=0,
                    max_value=10000,
                    description="0=不启用额外 exact-issue 来源帧年龄刹车；正值要求 evidence 带正式 frame lineage，并投影进既有 Output Final Admission。",
                ),
                ParamSpec("source_label", "来源标记", "string", default="structured_geometry"),
            ],
            capabilities=[
                "target_node",
                "structured_geometry_target_bridge",
                "dynamic_action_target",
                "runtime_value_transform",
                "coordinate_sensitive",
                "no_input",
                "no_screen_change",
                "safe_to_retry",
                "subscription_consumer_only",
            ],
            role_tags=["target", "structured", "geometry", "dynamic"],
            runtime=RuntimeMapping(op="target_from_structured_geometry", task_type="target"),
            card_rows=["Spec: Structured Geometry Target", "目标: runtime record point/box -> ActionTarget"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="target.from_recognition",
            label="识别结果转目标",
            category="动作目标",
            description="将模板匹配、颜色匹配、YOLO 或 OCR 的识别结果（RecognitionResult）转换为可供输入节点使用的 ActionTarget v1。",
            inputs=[_exec_in(), _recognition_result_input("recognition", "识别结果")],
            outputs=[_success(), _failure(), _action_target_v1_output("target", "动作目标"), _number_output("x", "X"), _number_output("y", "Y"), _bool_output("matched", "已命中")],
            params=[
                ParamSpec("anchor", "锚点", "choice", default="center", choices=list(BBOX_ANCHORS)),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="screen", choices=_coordinate_space_choices(include_source=True)),
                ParamSpec("require_match", "要求命中", "bool", default=True, description="为 true 时，识别未命中会走 failure。"),
                ParamSpec("allow_fallback", "允许备用点", "bool", default=False),
                ParamSpec(
                    "max_issue_source_frame_age_ms",
                    "发出输入时来源帧最大年龄 ms",
                    "int",
                    default=0,
                    min_value=0,
                    max_value=10000,
                    description=(
                        "0=不启用额外 exact-issue 来源帧年龄刹车；正值会把 RecognitionResult 的 "
                        "frame lineage 投影进 ActionTarget，并由现有 Output Final Admission 在真正输入前复核。"
                    ),
                ),
                ParamSpec(
                    "revalidate_position_on_newer_scene",
                    "新帧出现时复核目标位置",
                    "bool",
                    default=False,
                    description=(
                        "仅当 RecognitionResult 自身携带稳定 target/track/entity identity 时生效。"
                        "若 exact-issue 前缓存中已存在同代更新 SceneState，则复核同一目标位置；"
                        "不会等待、截图、重新识别或自动改写坐标。"
                    ),
                ),
                ParamSpec(
                    "max_target_revalidation_delta_px",
                    "目标位置复核最大漂移 px",
                    "float",
                    default=0.0,
                    min_value=0.0,
                    max_value=4096.0,
                    description=(
                        "仅与 revalidate_position_on_newer_scene 配合；0 表示必须保持同一坐标。"
                        "超出预算时由既有 Output Final Admission 在真正输入前取消。"
                    ),
                ),
                ParamSpec("fallback_x", "备用 X", "int", default=0),
                ParamSpec("fallback_y", "备用 Y", "int", default=0),
                ParamSpec("fallback_coordinate_space", "备用坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ],
            capabilities=["target_node", "recognition_target_bridge", "coordinate_sensitive", "no_screen_change", "safe_to_retry", "optional_exact_issue_final_admission", "optional_newer_scene_position_revalidation"],
            role_tags=["target", "recognition"],
            runtime=RuntimeMapping(op="target_from_recognition", task_type="target"),
            card_rows=["Spec: 识别结果转目标", "目标: Recognition -> ActionTarget"],
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="target.from_watcher_event",
            label="Watcher 事件转目标",
            category="动作目标",
            description="将来自观察器/监控器的识别结果结合偏移、随机扰动与回退配置转换为 ActionTarget v1（局部绑定）。",
            inputs=[_exec_in(), _recognition_result_input("watcher_result", "Watcher/Monitor 结果")],
            outputs=[_success(), _failure(), _action_target_v1_output("target", "动作目标"), _number_output("x", "X"), _number_output("y", "Y"), _bool_output("event_found", "事件命中")],
            params=[
                ParamSpec("watcher_name", "期望 Watcher 名称", "string", default="", description="留空表示接受连接过来的任意 Watcher 结果；填写后会校验 watcher_name。"),
                ParamSpec("anchor", "锚点", "choice", default="center", choices=list(BBOX_ANCHORS)),
                ParamSpec("box_random", "框内随机", "bool", default=False, description="若识别结果带 box，则在框内随机取点；否则退回锚点。"),
                ParamSpec("random_radius", "随机半径", "int", default=0, min_value=0, description="在偏移后的目标点周围追加随机扰动。"),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="source", choices=_coordinate_space_choices(include_source=True)),
                ParamSpec("require_event", "要求事件命中", "bool", default=True, description="为 true 时，Watcher 未 found / Monitor 未 event 会走 failure。"),
                ParamSpec("fallback_to_recognition_result", "允许识别备用点", "bool", default=False, description="事件未命中时仍可按当前 RecognitionResult/fallback 生成目标，用于容错路径。"),
                ParamSpec("allow_fallback", "允许固定备用点", "bool", default=False),
                ParamSpec("fallback_x", "备用 X", "int", default=0),
                ParamSpec("fallback_y", "备用 Y", "int", default=0),
                ParamSpec("fallback_coordinate_space", "备用坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ],
            capabilities=["target_node", "watcher_target_bridge", "recognition_target_bridge", "coordinate_sensitive", "no_screen_change", "safe_to_retry", "no_detection_bus"],
            role_tags=["target", "watcher", "monitor"],
            runtime=RuntimeMapping(op="target_from_watcher_event", task_type="target"),
            card_rows=["Spec: Watcher 事件转目标", "目标: WatcherEvent -> ActionTarget"],
        ),
        NodeSpec(
            spec_id="target.from_event_bus",
            label="事件总线转目标",
            category="动作目标",
            description="从事件总线的最新安全检测事件（DetectionEvent）构造 ActionTarget v1（需显式选用，不影响默认识别连线）。",
            inputs=[_exec_in()],
            outputs=[_success(), _failure(), _action_target_v1_output("target", "动作目标"), _number_output("x", "X"), _number_output("y", "Y"), _string_output("event_id", "事件 ID")],
            params=[
                ParamSpec("source_node", "来源节点过滤", "string", default="", description="留空表示接受当前 run 中任意来源；填写后只消费指定 source_node 的事件。"),
                ParamSpec("source_type", "来源类型过滤", "choice", default="recognition", choices=["", "recognition", "watcher", "yolo", "ocr"], description="默认只消费 recognition 事件；留空表示不限。"),
                ParamSpec("source", "来源过滤", "string", default="", description="可选：template_match / color_match 等 source 字段过滤。"),
                ParamSpec("scope", "作用域过滤", "string", default="", description="可选：inline / battle / menu 等 scope。scope_policy=explicit_or_any 时留空表示不限；active_scope 系列策略下留空表示使用当前 active_scope。"),
                ParamSpec("scope_policy", "作用域策略", "choice", default="explicit_or_any", choices=["explicit_or_any", "active_scope", "active_scope_or_global", "global_only"], description="explicit_or_any=沿用旧行为；active_scope=只消费当前状态作用域；active_scope_or_global=当前作用域或 global；global_only=只消费全局事件。"),
                ParamSpec("coordinate_space_filter", "坐标空间过滤", "choice", default="", choices=["", "screen", "window_client", "window", "region", "capture"], description="只消费指定坐标空间的事件；留空表示不限。"),
                ParamSpec("coordinate_space", "输出坐标空间", "choice", default="source", choices=_coordinate_space_choices(include_source=True), description="source=沿用事件坐标空间；其它值仅标记输出空间，真实转换仍由 target.convert_space / backend 服务负责。"),
                ParamSpec("min_score", "最低事件分数", "float", default=0.0, min_value=0.0, max_value=1.0),
                ParamSpec("max_age_ms", "消费最大年龄ms", "int", default=1000, min_value=0, description="额外消费者安全线；0 表示不限制。事件本身 ttl/max_age 仍会被 EventBus 判定。"),
                ParamSpec("active_only", "只消费未过期事件", "bool", default=True),
                ParamSpec("matched_only", "只消费命中事件", "bool", default=True),
                ParamSpec("require_point", "要求事件有坐标点", "bool", default=True),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec("random_radius", "随机半径", "int", default=0, min_value=0),
            ],
            capabilities=["target_node", "event_bus_consumer", "coordinate_sensitive", "no_screen_change", "safe_to_retry", "opt_in_event_bus"],
            role_tags=["target", "event_bus"],
            runtime=RuntimeMapping(op="target_from_event_bus", task_type="target"),
            card_rows=["Spec: 事件总线转目标", "目标: EventBus -> ActionTarget"],
        ),
        NodeSpec(
            spec_id="target.offset",
            label="目标偏移",
            category="动作目标",
            description="在保留原坐标空间上下文的前提下，对 ActionTarget v1 施加像素偏移。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=[_success(), _failure(), _action_target_v1_output("target", "偏移后目标"), _number_output("x", "X"), _number_output("y", "Y")],
            params=[
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
            ],
            capabilities=["target_node", "coordinate_sensitive", "coordinate_space_v1", "no_screen_change", "safe_to_retry"],
            role_tags=["target", "coordinate"],
            runtime=RuntimeMapping(op="target_offset", task_type="target"),
            card_rows=["Spec: 目标偏移", "目标: Offset ActionTarget"],
        ),
        NodeSpec(
            spec_id="target.convert_space",
            label="目标坐标空间转换",
            category="动作目标",
            description="在不同坐标空间（CoordinateSpace v1）之间转换 ActionTarget；真实窗口坐标换算由底层服务层完成。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=[_success(), _failure(), _action_target_v1_output("target", "转换后目标"), _number_output("x", "X"), _number_output("y", "Y"), PortSpec("transform", "转换信息", "coordinate_transform", "output", "data")],
            params=[ParamSpec("to_space", "目标坐标空间", "choice", default="screen", choices=_coordinate_space_choices(include_source=True))],
            capabilities=["target_node", "coordinate_sensitive", "coordinate_space_v1", "coordinate_transform", "no_screen_change", "safe_to_retry"],
            role_tags=["target", "coordinate"],
            runtime=RuntimeMapping(op="target_convert_space", task_type="target"),
            card_rows=["Spec: 目标坐标空间转换", "目标: Convert CoordinateSpace"],
        ),
        NodeSpec(
            spec_id="target.debug_log",
            label="目标调试日志",
            category="动作目标",
            description="将 ActionTarget v1 及其坐标空间、采集区域上下文打印到日志并原样透传输出。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=[_success(), _failure(), _action_target_v1_output("target", "动作目标"), _number_output("x", "X"), _number_output("y", "Y")],
            params=[],
            capabilities=["debug", "target_node", "coordinate_sensitive", "coordinate_space_v1", "no_screen_change", "safe_to_retry"],
            role_tags=["target", "debug", "coordinate"],
            runtime=RuntimeMapping(op="target_debug_log", task_type="diagnostic"),
            card_rows=["Spec: 目标调试日志", "调试: ActionTarget"],
        ),
        NodeSpec(
            spec_id="input.click_target",
            label="点击目标",
            category="输入",
            description="点击指定的 ActionTarget v1；默认仅演练（Dry-run），真实点击受 InputService 安全门控约束。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("button", "按钮", "choice", default="left", choices=["left", "right", "middle"]),
                ParamSpec("duration", "点击前停留秒", "float", default=0.0, min_value=0.0, description="鼠标移动到目标后、按下按钮前的停留时间。"),
                ParamSpec("hold_ms", "按下持续ms", "int", default=50, min_value=0, max_value=1000, description="鼠标按钮从 down 到 up 的持续时间；0 表示瞬时点击。"),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen", "action_target_consumer"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="click_target", task_type="action"),
            card_rows=["Spec: 点击目标", "动作: Click ActionTarget"],
            execution_compatibility=_canonical_input_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="input.move_to_target",
            label="移动到目标",
            category="输入",
            description="将鼠标指针移动到指定的 ActionTarget v1；默认仅演练（Dry-run）。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=_input_action_outputs(),
            params=[ParamSpec("duration", "移动秒", "float", default=0.0, min_value=0.0)],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "action_target_consumer"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="move_to_target", task_type="action"),
            card_rows=["Spec: 移动到目标", "动作: MoveTo ActionTarget"],
        ),
        # ------------------------------------------------------------------
        # Complex input actions v1. These are ActionTarget-aware dry-run nodes
        # for mouse/keyboard operations. Real input remains behind InputService
        # safety gates; RuntimePlan only carries explicit action intent.
        # ------------------------------------------------------------------
        NodeSpec(
            spec_id="input.click_target_adv",
            label="高级点击目标",
            category="输入",
            description="按自定义点击次数与间隔参数点击指定 ActionTarget；默认仅演练（Dry-run）。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("button", "按钮", "choice", default="left", choices=["left", "right", "middle"]),
                ParamSpec("click_count", "点击次数", "int", default=1, min_value=1),
                ParamSpec("interval_ms", "间隔ms", "int", default=80, min_value=0),
                ParamSpec("duration_ms", "按住ms", "int", default=0, min_value=0),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen", "action_target_consumer", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="click_target_adv", task_type="action"),
            card_rows=["Spec: 高级点击目标", "动作: Click Target Adv"],
        ),
        NodeSpec(
            spec_id="input.double_click_target",
            label="双击目标",
            category="输入",
            description="双击指定的 ActionTarget v1；默认仅演练（Dry-run）。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("button", "按钮", "choice", default="left", choices=["left", "right", "middle"]),
                ParamSpec("interval_ms", "双击间隔ms", "int", default=80, min_value=0),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen", "action_target_consumer", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="double_click_target", task_type="action"),
            card_rows=["Spec: 双击目标", "动作: DoubleClick Target"],
        ),
        NodeSpec(
            spec_id="input.press_target",
            label="长按目标",
            category="输入",
            description="移动到指定 ActionTarget 并按住鼠标按键指定毫秒数；默认仅演练（Dry-run）。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("button", "按钮", "choice", default="left", choices=["left", "right", "middle"]),
                ParamSpec("hold_ms", "长按ms", "int", default=500, min_value=0),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen", "action_target_consumer", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="press_target", task_type="action"),
            card_rows=["Spec: 长按目标", "动作: Press Target"],
        ),
        NodeSpec(
            spec_id="input.drag_target",
            label="拖拽目标",
            category="输入",
            description="从一个 ActionTarget 按住拖拽到另一个 ActionTarget；默认仅演练（Dry-run）。",
            inputs=[_exec_in(), _action_target_v1_input("from_target", "起点目标"), _action_target_v1_input("to_target", "终点目标")],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("button", "按钮", "choice", default="left", choices=["left", "right", "middle"]),
                ParamSpec("duration_ms", "拖拽ms", "int", default=300, min_value=0),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen", "action_target_consumer", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="drag_target", task_type="action"),
            card_rows=["Spec: 拖拽目标", "动作: Drag Target"],
        ),
        NodeSpec(
            spec_id="input.scroll_target",
            label="目标滚轮",
            category="输入",
            description="在指定 ActionTarget 处滚动鼠标滚轮（正值向上、负值向下）；默认仅演练（Dry-run）。",
            inputs=[_exec_in(), _action_target_v1_input("target", "动作目标")],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("clicks", "滚轮格数", "int", default=-3),
                ParamSpec("duration_ms", "移动到目标ms", "int", default=0, min_value=0),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen", "action_target_consumer", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="scroll_target", task_type="action"),
            card_rows=["Spec: 目标滚轮", "动作: Scroll Target"],
        ),
        NodeSpec(
            spec_id="input.hotkey",
            label="热键组合",
            category="输入",
            description="发送组合快捷键（例如 ctrl+s）；默认仅演练（Dry-run）。",
            inputs=[_exec_in()],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("keys", "组合键", "string", default="ctrl+s", description="用 + 分隔，例如 ctrl+s、shift+f4。"),
                ParamSpec("hold_ms", "保持时长（ms）", "int", default=0, min_value=0, max_value=2000,
                          description="0 为短按，20–2000 为组合按住。"),
            ],
            capabilities=["input_action", "keyboard_action", "may_change_screen", "needs_focus", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="hotkey", task_type="action"),
            card_rows=["Spec: 热键组合", "动作: Hotkey"],
            execution_compatibility=_canonical_input_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="control.camera_navigation_step",
            label="视角对准与相机相对走位",
            category="总控 / 控制",
            description=(
                "只读本帧视口与角色观测。震波优先跳跃，危险区内侧步或后撤，视外依据方位标记转向。"
                "目标框面积占视口比例仅作远近代理。默认丢失目标即失败。开启搜索后，短暂遮挡时等待，"
                "确认本视野未命中时仅建议转向，需连接有界循环并重新观察。"
            ),
            inputs=[_exec_in(), PortSpec("scene_state", "场景状态", "scene_state", "input", "data", required=True),
                    PortSpec("probe_out", "正向探针", "action_receipt", "input", "data"),
                    PortSpec("probe_back", "回程探针", "action_receipt", "input", "data"),
                    PortSpec("probe_scene", "回程画面", "scene_state", "input", "data"),
                    PortSpec("probe_effect", "延迟测量", "action_effect_verification_result", "input", "data")],
            outputs=[
                PortSpec(name, label, "exec", "output", "exec")
                for name, label in (("turn", "转向"), ("advance", "向前"), ("retreat", "后撤"),
                                    ("strafe_left", "左移"), ("strafe_right", "右移"), ("jump", "跳跃"),
                                    ("engage", "攻击窗口"), ("hold", "保持"))
            ] + [
                _failure(), _string_output("decision", "走位决策"), _string_output("move_key", "相机相对按键"),
                _number_output("dx", "水平整数位移"), _number_output("dy", "垂直整数位移"),
                _number_output("error_x", "水平偏差"), _number_output("error_y", "垂直偏差"),
                _bool_output("aligned", "已对准"), _bool_output("safe_to_attack", "可攻击"),
            ],
            params=[
                ParamSpec("target_role", "目标角色", "string", default="boss"),
                ParamSpec("telegraph_fact_path", "震波事实", "string", default="facts.boss.jump_telegraph"),
                ParamSpec("far_area", "推进面积占比下限", "float", default=.003, min_value=0., max_value=1.),
                ParamSpec("near_area", "后撤面积占比上限", "float", default=.008, min_value=0., max_value=1.),
                ParamSpec("search_on_loss", "丢失目标时搜索视野", "bool", default=False),
                ParamSpec("calibration_landmark", "静止参照物 ID（留空不校准）", "string", default=""),
                ParamSpec("prediction_ms", "转向预判时长（毫秒）", "int", default=0, min_value=0, max_value=250),
            ] + [
                ParamSpec(name, label, kind, default=default, min_value=minimum, max_value=maximum)
                for name, label, kind, default, minimum, maximum in VISUAL_AIM_NUMERIC_PARAMS
            ] + [ParamSpec("invert_x", "反转水平", "bool", default=False),
                 ParamSpec("invert_y", "反转垂直", "bool", default=False)],
            capabilities=["deterministic", "fresh_evidence_required", "no_screen_change", "no_input"],
            role_tags=["vision", "control", "scene_state"],
            runtime=RuntimeMapping(op=CAMERA_NAVIGATION_OP, task_type="diagnostic"),
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="control.visual_aim_step",
            label="计算视觉对准步",
            category="总控 / 控制",
            description="读取识别框和本次采集帧边界，计算有界相对位移。失配或无有效框走失败端口。",
            inputs=[_exec_in(), _recognition_result_input()],
            outputs=[
                _success(), _failure(), _bool_output("has_target", "目标有效"), _bool_output("aligned", "已对准"),
                _number_output("dx", "水平整数位移"), _number_output("dy", "垂直整数位移"),
                _number_output("error_x", "水平误差"), _number_output("error_y", "垂直误差"),
            ],
            params=[
                ParamSpec(name, label, kind, default=default, min_value=minimum, max_value=maximum)
                for name, label, kind, default, minimum, maximum in VISUAL_AIM_NUMERIC_PARAMS
            ] + [ParamSpec("invert_x", "反转水平", "bool", default=False),
                 ParamSpec("invert_y", "反转垂直", "bool", default=False)],
            capabilities=["no_screen_change", "deterministic"],
            role_tags=["vision", "control"],
            runtime=RuntimeMapping(op=VISUAL_AIM_STEP_OP, task_type="diagnostic"),
            execution_compatibility=_pure_blueprint_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="input.mouse_move_relative",
            label="相对鼠标移动",
            category="输入",
            description="向当前精确前台目标发送有界 Win32 相对位移。dx/dy 数据端口须提供整数像素。",
            inputs=[_exec_in(), PortSpec("dx", "计算水平位移", "number", "input", "data"),
                    PortSpec("dy", "计算垂直位移", "number", "input", "data")],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec(name, label, "int", default=default, min_value=minimum, max_value=maximum)
                for name, label in (("dx", "水平位移"), ("dy", "垂直位移"), ("steps", "步数"),
                                    ("step_interval_ms", "步间隔（ms）"))
                for minimum, maximum, default in (RELATIVE_MOUSE_PARAMS[name],)
            ],
            capabilities=["input_action", "mouse_action", "may_change_screen", "needs_focus", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op=RELATIVE_MOUSE_MOVE, task_type="action"),
            card_rows=["Spec: 相对鼠标移动", "动作: Relative Mouse Move"],
            execution_compatibility=_canonical_input_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="input.key_sequence",
            label="按键序列",
            category="输入",
            description="按先后顺序依次按下多个键盘按键；默认仅演练（Dry-run）。",
            inputs=[_exec_in()],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("sequence", "按键序列", "string", default="w,a,s,d", description="用逗号或空格分隔，例如 w,a,s,d 或 f1 enter。"),
                ParamSpec("interval_ms", "间隔ms", "int", default=80, min_value=0),
            ],
            capabilities=["input_action", "keyboard_action", "may_change_screen", "needs_focus", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="key_sequence", task_type="action"),
            card_rows=["Spec: 按键序列", "动作: Key Sequence"],
        ),
        NodeSpec(
            spec_id="input.type_text",
            label="输入文本",
            category="输入",
            description="通过输入后端键入指定文本内容；默认仅演练（Dry-run）。",
            inputs=[_exec_in()],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("text", "文本", "string", default="hello"),
                ParamSpec("interval_ms", "字符间隔ms", "int", default=0, min_value=0),
            ],
            capabilities=["input_action", "keyboard_action", "may_change_screen", "needs_focus", "complex_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="type_text", task_type="action"),
            card_rows=["Spec: 输入文本", "动作: Type Text"],
            execution_compatibility=_canonical_input_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="input.external_capability_invoke",
            label="调用外部原生能力",
            category="输入",
            description=(
                "经由 OutputTransport 调用宿主外部集成注册表中的指定原生能力；本节点仅传 JSON 参数，不擅自回退后端。"
            ),
            inputs=[_exec_in()],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("arguments", "调用参数", "json", default={}, description="发送给已绑定 MCP/Plugin capability 的 JSON object。"),
            ],
            capabilities=["input_action", "external_native_action", "may_change_external_state", "complex_input"],
            role_tags=["action", "input", "external_native"],
            runtime=RuntimeMapping(op="external_capability_invoke", task_type="action"),
            card_rows=["Spec: 外部原生能力", "动作: External Capability Invoke"],
        ),


        # ------------------------------------------------------------------
        # Input actions. V4.13.5 wires keyboard and mouse through InputService; dry_run stays default, foreground_pyautogui requires the safety gate.
        # ------------------------------------------------------------------
        NodeSpec(
            spec_id=SELECT_SPEC,
            label="加权动作池",
            category="输入",
            description="每次从已启用且冷却结束的动作中按权重选择一项，通过普通按键派发。语义动作需要连接游戏控制配置。",
            inputs=[_exec_in(), PortSpec(POOL_TYPE, "动作池", POOL_TYPE, "input", "resource", required=True),
                PortSpec("game_control_profile", "游戏控制配置", "game_control_profile", "input", "resource"),
                _output_transport_input(),
                PortSpec("scene_state", "当前场景", "scene_state", "input", "data", required=False),
                PortSpec("active_intent", "策略意图", "active_intent", "input", "data", required=False)],
            outputs=[*_input_action_outputs(),
                PortSpec("no_available_action", "无可用动作", "exec", "output", "exec"),
                PortSpec("reposition_required", "需要走位", "exec", "output", "exec"),
                PortSpec("engagement", "就绪技能的走位范围", "any", "output", "data"),
                PortSpec("pool_result", "选择结果", "any", "output", "data"),
                PortSpec("available_count", "可用动作数量", "number", "output", "data"),
                PortSpec("remaining_ms", "最短剩余冷却（毫秒）", "number", "output", "data")],
            capabilities=["input_action", "keyboard_action", "may_change_screen", "needs_focus"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="weighted_action_pool", task_type="action"),
            card_rows=["动作: 单次加权选择", "冷却: 本次运行内共享"],
            execution_compatibility=_canonical_input_execution_compatibility(),
        ),
        NodeSpec(
            spec_id=RESET_SPEC,
            label="重置动作池冷却",
            category="逻辑",
            description="清空所连接动作池在本次运行中的软件冷却。",
            inputs=[_exec_in(), PortSpec(POOL_TYPE, "动作池", POOL_TYPE, "input", "resource", required=True)],
            outputs=[_success()],
            runtime=RuntimeMapping(op="reset_weighted_action_pool", task_type="state"),
        ),
        NodeSpec(
            spec_id=MINIMAP_RESET_SPEC,
            label="重置小地图路由状态",
            category="逻辑",
            description="清空所连接小地图网格配置在本次运行中的历史访问格子与上一房间记录。",
            inputs=[_exec_in(), PortSpec(MINIMAP_GRID_RESOURCE_TYPE, "小地图网格配置", MINIMAP_GRID_RESOURCE_TYPE, "input", "resource", required=True)],
            outputs=[_success()],
            runtime=RuntimeMapping(op=MINIMAP_RESET_OP, task_type="state"),
        ),
        NodeSpec(
            spec_id=MINIMAP_ROUTE_SPEC,
            label="小地图网格路由",
            category="视觉",
            description="基于实时画面裁剪小地图网格 ROI，识别当前房间、目标房间与已访问房间，按 BFS 输出下一门方向与可选方向门目标。",
            inputs=[
                _exec_in(),
                PortSpec(MINIMAP_GRID_RESOURCE_TYPE, "小地图网格配置", MINIMAP_GRID_RESOURCE_TYPE, "input", "resource", required=True),
                _capture_source_input(),
            ],
            outputs=[
                PortSpec("route_ready", "需要过门", "exec", "output", "exec"),
                PortSpec("arrived", "已到目标房", "exec", "output", "exec"),
                _failure(),
                PortSpec("minimap_result", "小地图路由结果", "any", "output", "data"),
                PortSpec("recognition_result", "房间观察证据", "recognition_result", "output", "data"),
                _string_output("next_direction", "下一门方向"),
                _string_output("current_cell_id", "当前房间ID"),
                _string_output("layout_id", "小地图布局指纹"),
                _bool_output("room_changed", "房间已切换"),
                _bool_output("at_target", "已到目标房"),
                _number_output("remaining_hops", "剩余房间步数"),
                PortSpec("door_target", "方向门目标", "action_target", "output", "data"),
            ],
            params=[
                ParamSpec("require_fresh_frame", "请求新鲜帧", "bool", default=False,
                          description="向捕获来源显式请求新鲜帧，适用于过门后的房间确认。"),
            ],
            capabilities=["state_probe", "has_capture_source", "minimap_grid_route", "result_binding"],
            role_tags=["state_probe", "vision", "navigation", "minimap"],
            runtime=RuntimeMapping(op=MINIMAP_ROUTE_OP, task_type="probe"),
            card_rows=["Spec: 小地图网格路由", "导航: 无内存 BFS 多房间路由"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="input.key_press",
            label="按键",
            category="输入",
            description="按下并松开单个键盘按键；默认仅演练，真实键盘输入须通过安全授权门控。",
            inputs=[_exec_in(), _action_target_input(), _output_transport_input()],
            outputs=_input_action_outputs(),
            params=[ParamSpec("key", "按键", "string", default="f4", description="PyAutoGUI 风格按键名，例如 f、enter、space、esc、tab、up、f1。"), ParamSpec("duration", "持续秒", "float", default=0.0, min_value=0.0, description="key_press 保持按下的时间；0 表示普通 press。")],
            capabilities=["input_action", "keyboard_action", "may_change_screen", "needs_focus", "action_target_consumer"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="key_press", task_type="action"),
            card_rows=["Spec: 按键", "动作: KeyPress"],
            execution_compatibility=_canonical_input_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="input.key_down",
            label="按下按键",
            category="输入",
            description="按下并保持单个键盘按键；默认仅演练，真实输入须通过安全门控且终态强制释键。",
            inputs=[_exec_in(), _action_target_input()],
            outputs=_input_action_outputs(),
            params=[ParamSpec("key", "按键", "string", default="w", description="PyAutoGUI 风格按键名，例如 w、shift、ctrl、enter、space。")],
            capabilities=["input_action", "keyboard_action", "may_change_screen", "needs_focus", "stateful_input", "action_target_consumer"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="key_down", task_type="action"),
            card_rows=["Spec: 按下按键", "动作: KeyDown"],
        ),
        NodeSpec(
            spec_id="input.key_up",
            label="松开按键",
            category="输入",
            description="松开指定键盘按键；默认仅演练，真实输入须通过安全门控。",
            inputs=[_exec_in(), _action_target_input()],
            outputs=_input_action_outputs(),
            params=[ParamSpec("key", "按键", "string", default="w", description="与 key_down 配套释放同一个按键。")],
            capabilities=["input_action", "keyboard_action", "may_change_screen", "needs_focus", "stateful_input", "action_target_consumer"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="key_up", task_type="action"),
            card_rows=["Spec: 松开按键", "动作: KeyUp"],
        ),
        NodeSpec(
            spec_id="input.mouse_move",
            label="鼠标移动",
            category="输入",
            description="移动鼠标到指定坐标；默认仅演练记录动作。",
            inputs=[_exec_in(), _action_target_input()],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("target_mode", "目标来源", "choice", default="explicit", choices=["explicit", "connected_action_target"], description="Strict Port Contract：explicit 使用本节点 X/Y；connected_action_target 只消费 data/action_target，不再直接消费 RecognitionResult。"),
                ParamSpec("target_node", "保留字段", "string", default="", description="保留给旧项目显示；新主线不得用它隐式读取识别节点。请使用 target.from_recognition 显式转换。"),
                ParamSpec("x", "X", "int", default=0),
                ParamSpec("y", "Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="screen", choices=_coordinate_space_choices(), description="explicit 模式下声明 X/Y 的坐标空间；connected_action_target 模式继承 ActionTarget.coordinate_space。"),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec("random_radius", "随机半径", "int", default=0, min_value=0),
                ParamSpec("max_age_ms", "目标最大有效期 ms", "int", default=1000, min_value=0, description="保留诊断字段；新主线鼠标动作应消费 ActionTarget，不直接消费 RecognitionResult。"),
                ParamSpec("duration", "移动秒", "float", default=0.0, min_value=0.0),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="mouse_move", task_type="action"),
            card_rows=["Spec: 鼠标移动", "动作: MouseMove"],
        ),
        NodeSpec(
            spec_id="input.mouse_click",
            label="鼠标点击",
            category="输入",
            description="在指定坐标、连线 ActionTarget 或当前鼠标位置执行单击（原地点击不移动指针）。",
            inputs=[_exec_in(), _action_target_input()],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("resource_id", "引用资源", "string", default="", description="可选：绑定 blueprint_v2.resources 中的 region 资源。"),
                ParamSpec(
                    "target_mode",
                    "目标来源",
                    "choice",
                    default="explicit",
                    choices=["explicit", "connected_action_target", "current_pointer"],
                    description=(
                        "Strict Port Contract：explicit 使用本节点 X/Y；connected_action_target 只消费 data/action_target；"
                        "current_pointer 不读取 X/Y 或 ActionTarget，由精确绑定的前台输入后端在物理 issue-time "
                        "确认当前鼠标仍位于绑定窗口内，并在当前位置原地点击。"
                    ),
                ),
                ParamSpec("target_node", "保留字段", "string", default="", description="保留给旧项目显示；新主线不得用它隐式读取识别节点。请使用 target.from_recognition 显式转换。"),
                ParamSpec("x", "X", "int", default=0),
                ParamSpec("y", "Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="screen", choices=_coordinate_space_choices(), description="explicit 模式下声明 X/Y 的坐标空间；connected_action_target 模式继承 ActionTarget.coordinate_space；current_pointer 固定按 issue-time 屏幕指针解释。"),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec("random_radius", "随机半径", "int", default=0, min_value=0),
                ParamSpec("max_age_ms", "目标最大有效期 ms", "int", default=1000, min_value=0, description="保留诊断字段；新主线鼠标动作应消费 ActionTarget，不直接消费 RecognitionResult。"),
                ParamSpec("duration", "点击前等待秒", "float", default=0.0, min_value=0.0, description="current_pointer 模式下在 issue-time 指针校验前等待，用于让应用自行移动鼠标完成后再原地点击；不会主动移动指针。"),
                ParamSpec("hold_ms", "按下持续 ms", "int", default=50, min_value=0, max_value=1000, description="本次 mouse_click 从 down 到 up 的持续时间；覆盖 OutputTransport 的默认 mouse_click_hold_ms。0 表示瞬时点击。"),
                ParamSpec("button", "按钮", "choice", default="left", choices=["left", "right", "middle"]),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="mouse_click", task_type="action"),
            card_rows=["Spec: 鼠标点击", "动作: MouseClick"],
        ),
        NodeSpec(
            spec_id="input.mouse_down",
            label="按下鼠标按钮",
            category="输入",
            description="在指定位置按下并保持鼠标按键；受控实机执行须通过桌面 I/O 策略准入。",
            inputs=[_exec_in(), _action_target_input()],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("target_mode", "目标来源", "choice", default="explicit", choices=["explicit", "connected_action_target"]),
                ParamSpec("x", "X", "int", default=0),
                ParamSpec("y", "Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="screen", choices=_coordinate_space_choices(), description="explicit 模式下声明 X/Y 的坐标空间；connected_action_target 模式继承 ActionTarget.coordinate_space。"),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec("random_radius", "随机半径", "int", default=0, min_value=0),
                ParamSpec("button", "按钮", "choice", default="left", choices=["left", "right", "middle"]),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen", "stateful_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="mouse_down", task_type="action"),
            card_rows=["Spec: 按下鼠标按钮", "动作: MouseDown"],
        ),
        NodeSpec(
            spec_id="input.mouse_up",
            label="松开鼠标按钮",
            category="输入",
            description="松开已按下的鼠标按键（可选指定位置）；运行终态清理仍会兜底释放任何残留按键。",
            inputs=[_exec_in(), _action_target_input()],
            outputs=_input_action_outputs(),
            params=[
                ParamSpec("target_mode", "目标来源", "choice", default="explicit", choices=["explicit", "connected_action_target"]),
                ParamSpec("x", "X", "int", default=0),
                ParamSpec("y", "Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="screen", choices=_coordinate_space_choices(), description="explicit 模式下声明 X/Y 的坐标空间；connected_action_target 模式继承 ActionTarget.coordinate_space。"),
                ParamSpec("offset_x", "偏移 X", "int", default=0),
                ParamSpec("offset_y", "偏移 Y", "int", default=0),
                ParamSpec("random_radius", "随机半径", "int", default=0, min_value=0),
                ParamSpec("button", "按钮", "choice", default="left", choices=["left", "right", "middle"]),
            ],
            capabilities=["input_action", "mouse_action", "coordinate_sensitive", "may_change_screen", "stateful_input"],
            role_tags=["action", "input"],
            runtime=RuntimeMapping(op="mouse_up", task_type="action"),
            card_rows=["Spec: 松开鼠标按钮", "动作: MouseUp"],
        ),
        # ------------------------------------------------------------------
        # Resource nodes. They never execute; compiler exports them as RuntimeResource.
        # ------------------------------------------------------------------

        NodeSpec(
            spec_id="resource.point",
            label="点资源",
            category="资源",
            description="可复用的坐标点资源节点，供 ActionTarget 引用（资源节点本身不执行）。",
            outputs=[PortSpec("point", "点", "point", "output", "resource")],
            params=[
                ParamSpec("x", "X", "int", default=0),
                ParamSpec("y", "Y", "int", default=0),
                ParamSpec("coordinate_space", "坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("name", "名称", "string", default="point"),
            ],
            capabilities=["resource_node", "not_runtime_node", "coordinate_sensitive"],
            role_tags=["resource"],
            runtime=None,
            card_rows=["Spec: 点资源"],
        ),
        NodeSpec(
            spec_id="resource.template_image",
            label="模板图资源",
            category="资源",
            description="模板图片资源节点，供找图与观察器引用（资源节点本身不执行）。",
            outputs=[PortSpec("template", "模板图", "template_image", "output", "resource")],
            params=[
                ParamSpec("resource_id", "引用资源", "string", default="", description="可选：绑定 blueprint_v2.resources 中的 template_image 资源。"),
                ParamSpec("path", "路径", "path", default="", description="未绑定资源时的手动路径 fallback。"),
                ParamSpec("name", "候选名称", "string", default="", description="连接到多模板节点时用于 matched_template 显示。"),
                ParamSpec("enabled", "启用", "bool", default=True),
                ParamSpec("threshold", "匹配阈值", "float", default=0.85, min_value=0.0, max_value=1.0),
                ParamSpec("mock_hit", "模拟命中", "bool", default=True),
                ParamSpec("mock_score", "模拟分数", "float", default=1.0, min_value=0.0, max_value=1.0),
                ParamSpec("mock_x", "模拟X", "int", default=0),
                ParamSpec("mock_y", "模拟Y", "int", default=0),
                ParamSpec("mock_width", "模拟框宽", "int", default=0, min_value=0),
                ParamSpec("mock_height", "模拟框高", "int", default=0, min_value=0),
                ParamSpec("coordinate_space", "模拟坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ],
            capabilities=["resource_node", "not_runtime_node"],
            role_tags=["resource"],
            runtime=None,
            card_rows=["Spec: 模板图资源"],
            execution_compatibility=_passive_resource_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="resource.region",
            label="区域资源",
            category="资源",
            description="矩形区域资源节点，用于约束截图、找图或 OCR 范围（资源节点本身不执行）。",
            outputs=[PortSpec("region", "区域", "region", "output", "resource")],
            params=[
                ParamSpec("resource_id", "引用资源", "string", default="", description="可选：绑定 blueprint_v2.resources 中的 region 资源。"),
                ParamSpec("x", "X", "int", default=0),
                ParamSpec("y", "Y", "int", default=0),
                ParamSpec("width", "宽", "int", default=0),
                ParamSpec("height", "高", "int", default=0),
                ParamSpec("space", "坐标空间", "choice", default="screen", choices=["screen", "window_client", "capture", "region"]),
            ],
            capabilities=["resource_node", "not_runtime_node", "coordinate_sensitive"],
            role_tags=["resource"],
            runtime=None,
            card_rows=["Spec: 区域资源"],
            execution_compatibility=_passive_resource_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="resource.color_point_set",
            label="颜色点集资源",
            category="资源",
            description="多点颜色采样资源节点，显式保存多个目标点坐标与 RGB 规则。",
            outputs=[PortSpec("color_points", "颜色点集", "color_point_set", "output", "resource")],
            params=[
                ParamSpec("resource_id", "引用资源", "string", default="", description="可选：绑定 blueprint_v2.resources 中的 color_point_set 资源。"),
                ParamSpec("points", "点集", "json", default=[]),
                ParamSpec("space", "坐标空间", "choice", default="screen", choices=["screen", "window_client", "capture", "region"]),
            ],
            capabilities=["resource_node", "not_runtime_node", "coordinate_sensitive"],
            role_tags=["resource"],
            runtime=None,
            card_rows=["Spec: 颜色点集资源"],
        ),
        NodeSpec(
            spec_id="resource.capture_source",
            label="截图源资源",
            category="资源",
            description="画面采集源资源节点，声明要捕获的窗口或区域范围。",
            outputs=[PortSpec("capture_source", "截图源", "capture_source", "output", "resource")],
            params=[
                ParamSpec("resource_id", "引用资源", "string", default="", description="可选：绑定 blueprint_v2.resources 中的 capture_source 资源。"),
                ParamSpec(
                    "source",
                    "来源",
                    "choice",
                    default="screen",
                    choices=[
                        "screen",
                        "window_client",
                        "wgc_window",
                        "mss_window_client",
                        "bound_printwindow",
                        "bound_mss",
                        "bound_auto",
                    ],
                    description=(
                        "screen=全局屏幕；window_client=当前 Product Window Target 客户区。"
                        "wgc_window/mss_window_client 为显式无回退产品截图提供方；"
                        "bound_* 为旧作者化别名，保留兼容。"
                    ),
                ),
            ],
            capabilities=["resource_node", "not_runtime_node", "capture_source"],
            role_tags=["resource"],
            runtime=None,
            card_rows=["Spec: 截图源资源"],
            execution_compatibility=_passive_resource_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="resource.goal_adapter_profile",
            label="自然语言目标适配配置资源",
            category="资源",
            description=(
                "已保存的自然语言目标适配配置，可指定确定性短语映射或受模式约束的宿主模型；本身不授予输入、写记忆或改蓝图权限。"
            ),
            outputs=[
                PortSpec(
                    "goal_adapter_profile",
                    "目标适配配置",
                    "goal_adapter_profile",
                    "output",
                    "resource",
                )
            ],
            params=[
                ParamSpec("schema", "契约", "string", default="goal_adapter_profile_v0_1"),
                ParamSpec("profile_id", "配置 ID", "string", default="goal.adapter.default"),
                ParamSpec(
                    "adapter_mode",
                    "适配模式",
                    "choice",
                    default="deterministic_phrase_map",
                    choices=["deterministic_phrase_map", "schema_constrained_llm"],
                ),
                ParamSpec("model_provider_id", "模型提供方 ID", "string", default=""),
                ParamSpec("model_id", "模型 ID", "string", default=""),
                ParamSpec(
                    "response_schema_id",
                    "响应 Schema",
                    "string",
                    default="goal_model_candidate_v0_1",
                ),
                ParamSpec("provider_timeout_ms", "模型超时 ms", "int", default=5000, min_value=1, max_value=120000),
                ParamSpec("max_candidate_count", "候选数量上限", "int", default=1, min_value=1, max_value=1),
                ParamSpec("require_schema_constrained_output", "要求 Schema 约束输出", "bool", default=True),
                ParamSpec("allow_provider_fallback", "允许模型提供方回退", "bool", default=False),
                ParamSpec(
                    "preferred_strategy_allowlist",
                    "允许的首选策略",
                    "json",
                    default=["known_binding", "window_rebind"],
                ),
                ParamSpec("allowed_locales", "允许语言", "json", default=["zh-CN", "en-US"]),
                ParamSpec("intent_allowlist", "意图白名单", "json", default=["observe"]),
                ParamSpec("target_kind_allowlist", "目标类型白名单", "json", default=["window"]),
                ParamSpec("side_effect_allowlist", "副作用白名单", "json", default=["OBSERVE"]),
                ParamSpec("minimum_confidence", "最低适配置信度", "float", default=0.0, min_value=0.0, max_value=1.0),
                ParamSpec("max_text_length", "最大文本长度", "int", default=256, min_value=1, max_value=4096),
                ParamSpec("require_exact_phrase_match", "要求精确短语匹配", "bool", default=True),
                ParamSpec("phrase_mappings", "批准短语映射", "json", default=[]),
            ],
            capabilities=[
                "resource_node",
                "not_runtime_node",
                "natural_language_goal_adapter_profile",
                "deterministic_or_schema_constrained_mode",
                "model_candidate_only",
                "no_provider_direct_execution_authority",
                "no_side_effect_authority",
            ],
            role_tags=["resource", "goal_adapter"],
            runtime=None,
            card_rows=["Spec: Natural-language Goal Adapter Profile"],
        ),
        NodeSpec(
            spec_id="resource.strategy_optimization_policy",
            label="策略记忆优化策略资源",
            category="资源",
            description=(
                "有界已验证策略优化配置，声明可靠度优先排序、最小验证证据数、稳定性窗口与 CAS 规则，不存储历史也不授予副作用权限。"
            ),
            outputs=[
                PortSpec(
                    "strategy_optimization_policy",
                    "策略优化策略",
                    "strategy_optimization_policy",
                    "output",
                    "resource",
                )
            ],
            params=[
                ParamSpec("schema", "契约", "string", default="strategy_optimization_policy_v0_1"),
                ParamSpec("policy_id", "策略 ID", "string", default="strategy.memory.default"),
                ParamSpec("min_verified_episodes", "最少已验证回合", "int", default=1, min_value=0, max_value=1000),
                ParamSpec("minimum_stable_window_ms", "最小稳定窗口 ms", "int", default=100, min_value=0),
                ParamSpec("max_history_per_signature", "每签名最大历史", "int", default=64, min_value=1),
                ParamSpec("reliability_first", "可靠性优先", "bool", default=True),
                ParamSpec("reject_user_correction", "用户纠正时拒绝提交", "bool", default=True),
                ParamSpec("require_downstream_consumption", "要求下游实际消费", "bool", default=True),
                ParamSpec("require_binding_verified", "要求绑定验证", "bool", default=True),
                ParamSpec("cas_commit_required", "要求 CAS 提交", "bool", default=True),
                ParamSpec("bounded_promotion_demotion", "有界晋升/降级", "bool", default=False),
                ParamSpec("recent_window_size", "近期回合窗口", "int", default=4, min_value=1, max_value=256),
                ParamSpec("promotion_min_recent_successes", "晋升所需近期成功", "int", default=2, min_value=1, max_value=256),
                ParamSpec("promotion_recent_reliability_floor", "晋升近期可靠性下限", "float", default=0.75, min_value=0.0, max_value=1.0),
                ParamSpec("demotion_consecutive_failures", "降级连续失败阈值", "int", default=2, min_value=1, max_value=256),
                ParamSpec("rehabilitation_consecutive_successes", "恢复中性连续成功阈值", "int", default=2, min_value=1, max_value=256),
            ],
            capabilities=[
                "resource_node",
                "not_runtime_node",
                "strategy_memory_policy",
                "no_learned_history",
                "no_side_effect_authority",
            ],
            role_tags=["resource", "strategy_memory"],
            runtime=None,
            card_rows=["Spec: Strategy Optimization Policy"],
        ),
        NodeSpec(
            spec_id="resource.desktop_operator_profile",
            label="桌面操作器策略资源",
            category="资源",
            description=(
                "确定性桌面操作器策略配置，声明允许的目标解析策略、副作用类别与尝试上限，不授予常驻权限或输入能力。"
            ),
            outputs=[
                PortSpec(
                    "desktop_operator_profile",
                    "桌面操作器策略",
                    "desktop_operator_profile",
                    "output",
                    "resource",
                )
            ],
            params=[
                ParamSpec(
                    "schema",
                    "契约",
                    "string",
                    default="desktop_operator_profile_v0_1",
                ),
                ParamSpec(
                    "profile_id",
                    "策略 ID",
                    "string",
                    default="desktop.operator.default",
                ),
                ParamSpec(
                    "strategy_allowlist",
                    "策略白名单",
                    "json",
                    default=["known_binding", "window_rebind"],
                ),
                ParamSpec(
                    "side_effect_allowlist",
                    "副作用白名单",
                    "json",
                    default=["OBSERVE"],
                ),
                ParamSpec("max_attempts", "最多尝试", "int", default=2, min_value=1, max_value=32),
                ParamSpec(
                    "binding_ttl_ms",
                    "绑定有效期 ms",
                    "int",
                    default=5000,
                    min_value=1,
                ),
                ParamSpec(
                    "require_exact_identity",
                    "要求精确身份",
                    "bool",
                    default=True,
                ),
                ParamSpec(
                    "manual_approval_required_for_launch",
                    "启动应用需要人工批准",
                    "bool",
                    default=True,
                ),
            ],
            capabilities=[
                "resource_node",
                "not_runtime_node",
                "desktop_operator_profile",
                "no_input_permission",
                "no_shell",
            ],
            role_tags=["resource", "desktop_operator", "policy"],
            runtime=None,
            card_rows=["Spec: DesktopOperatorProfile", "权限: none / strategy only"],
        ),
        NodeSpec(
            spec_id="resource.capture_transport",
            label="截图传输资源",
            category="资源",
            description=(
                "后端无关的画面采集传输配置，显式指定宿主采集后端（如 WGC 或 MSS），禁止静默回退。"
            ),
            outputs=[PortSpec("capture_transport", "截图传输", "capture_transport", "output", "resource")],
            params=[
                ParamSpec(
                    "resource_id",
                    "引用资源",
                    "string",
                    default="",
                    description="Bind a blueprint_v2.resources capture_transport record.",
                ),
            ],
            capabilities=["resource_node", "not_runtime_node", "capture_transport", "no_business_orchestration"],
            role_tags=["resource", "capture_transport"],
            runtime=None,
            card_rows=["Spec: CaptureTransport", "Fallback: none"],
            execution_compatibility=_passive_resource_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="resource.output_transport",
            label="输出传输资源",
            category="资源",
            description=(
                "后端无关的输出传输配置，交由宿主 InputService 解析真实输入通道，本身不授予输入权限也不含业务逻辑。"
            ),
            outputs=[PortSpec("output_transport", "输出传输", "output_transport", "output", "resource")],
            params=[
                ParamSpec(
                    "resource_id",
                    "引用资源",
                    "string",
                    default="",
                    description="Bind a blueprint_v2.resources output_transport record.",
                ),
            ],
            capabilities=["resource_node", "not_runtime_node", "output_transport", "no_input_permission"],
            role_tags=["resource", "output_transport"],
            runtime=None,
            card_rows=["Spec: OutputTransport", "权限: none / transport only"],
            execution_compatibility=_passive_resource_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="resource.supervised_desktop_io_policy",
            label="监督式桌面 I/O 策略资源",
            category="资源",
            description=(
                "受控宽桌面输入/采集准入策略，限定允许的坐标空间与动作范围；每次真实运行仍须单次人工授权、急停与人工接管优先。"
            ),
            outputs=[PortSpec("supervised_desktop_io_policy", "监督式桌面 I/O 策略", "supervised_desktop_io_policy", "output", "resource")],
            params=[
                ParamSpec(
                    "resource_id",
                    "引用资源",
                    "string",
                    default="",
                    description="Bind a blueprint_v2.resources supervised_desktop_io_policy record.",
                ),
            ],
            capabilities=["resource_node", "not_runtime_node", "supervised_desktop_io_policy", "no_standing_input_permission"],
            role_tags=["resource", "input_policy", "supervision"],
            runtime=None,
            card_rows=["Spec: SupervisedDesktopIOPolicy", "权限: run-scoped authorization only"],
            execution_compatibility=_passive_resource_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="resource.scene_entity",
            label="场景单位资源",
            category="资源",
            description="连接到场景状态源，在标准编译时生成正式观察器。",
            outputs=[PortSpec("scene_entity", "场景单位", "scene_entity", "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node"],
            role_tags=["resource", "scene_entity"],
            runtime=None,
            card_rows=["场景单位 · 编译期观察器"],
        ),
        NodeSpec(
            spec_id="resource.observer_profile",
            label="观察器配置资源",
            category="资源",
            description=(
                "一等通用观察器配置资源，由标准编译器解析为 SceneState 感知配置。"
            ),
            outputs=[PortSpec("observer_profile", "观察器配置", "observer_profile", "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "observer_profile", "no_business_orchestration"],
            role_tags=["resource", "observer_profile"],
            runtime=None,
            card_rows=["Spec: ObserverProfile", "编辑: 结构化观察器表"],
        ),
        NodeSpec(
            spec_id="resource.evidence_resolution_profile",
            label="证据解析配置资源",
            category="资源",
            description="一等证据解析配置资源，定义视觉/结构化证据的新鲜度与溯源准入规则。",
            outputs=[PortSpec("evidence_resolution_profile", "证据解析配置", "evidence_resolution_profile", "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "evidence_resolution_profile", "no_business_orchestration"],
            role_tags=["resource", "evidence_resolution_profile"],
            runtime=None,
            card_rows=["Spec: EvidenceResolutionProfile"],
        ),
        NodeSpec(
            spec_id="resource.evidence_fusion_profile",
            label="证据融合配置资源",
            category="资源",
            description="一等确定性多源证据融合配置资源。",
            outputs=[PortSpec("evidence_fusion_profile", "证据融合配置", "evidence_fusion_profile", "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "evidence_fusion_profile", "no_business_orchestration"],
            role_tags=["resource", "evidence_fusion_profile"],
            runtime=None,
            card_rows=["Spec: EvidenceFusionProfile"],
        ),
        NodeSpec(
            spec_id="resource.temporal_scene_profile",
            label="时序场景配置资源",
            category="资源",
            description="一等可选时序场景连续性配置资源，用于跨帧实体追踪与短时遮挡保持。",
            outputs=[PortSpec("temporal_scene_profile", "时序场景配置", "temporal_scene_profile", "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "temporal_scene_profile", "no_business_orchestration"],
            role_tags=["resource", "temporal_scene_profile"],
            runtime=None,
            card_rows=["Spec: TemporalSceneProfile"],
        ),
        NodeSpec(
            spec_id="resource.scene_context_classifier_profile",
            label="场景上下文分类配置资源",
            category="资源",
            description="一等只读场景上下文分类配置资源，将观察信号映射为场景/房间/阶段候选标签。",
            outputs=[PortSpec("scene_context_classifier_profile", "场景上下文分类配置", "scene_context_classifier_profile", "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "scene_context_classifier_profile", "no_business_orchestration"],
            role_tags=["resource", "scene_context_classifier_profile"],
            runtime=None,
            card_rows=["Spec: SceneContextClassifierProfile"],
        ),
        NodeSpec(
            spec_id="resource.behavior_profile",
            label="行为配置资源",
            category="资源",
            description=(
                "一等行为配置资源，仅以声明式规则定义从 SceneState 到语义意图候选的映射，不含执行或输入权限。"
            ),
            outputs=[PortSpec("behavior_profile", "行为配置", BEHAVIOR_PROFILE_RESOURCE_TYPE, "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "behavior_profile", "no_business_execution_authority"],
            role_tags=["resource", "behavior_profile"],
            runtime=None,
            card_rows=["Spec: BehaviorProfile", "编辑: SceneState → semantic candidates"],
        ),
        NodeSpec(
            spec_id="resource.decision_profile_stack",
            label="决策配置栈",
            category="资源 / 决策",
            description="上下文决策配置栈资源，按场景绑定多组行为配置与路线配置；纯编排资源，无运行权限。",
            outputs=[PortSpec("decision_profile_stack", "决策配置栈", DECISION_PROFILE_STACK_RESOURCE_TYPE, "output", "resource")],
            params=[ParamSpec("resource_id", "资源 ID", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "decision_profile_stack", "no_business_execution_authority"],
            role_tags=["resource", "decision_profile_stack"],
            runtime=None,
            card_rows=["Spec: DecisionProfileStack Resource", "执行: none / saved authoring resource"],
        ),
        NodeSpec(
            spec_id="resource.route_profile",
            label="路线配置资源",
            category="资源",
            description=(
                "一等路线配置资源，声明坐标空间内的路点路径、作用域与恢复元数据；纯数据，无执行权限。"
            ),
            outputs=[PortSpec("route_profile", "路线配置", ROUTE_PROFILE_RESOURCE_TYPE, "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "route_profile", "no_business_execution_authority"],
            role_tags=["resource", "route_profile"],
            runtime=None,
            card_rows=["Spec: RouteProfile", "编辑: waypoint path / fallback / recovery"],
        ),
        NodeSpec(
            spec_id="resource.weighted_action_pool",
            label="动作池资源",
            category="资源",
            description="引用已保存的加权动作池。连到多个动作池节点可共享本次运行的冷却。",
            outputs=[PortSpec(POOL_TYPE, "动作池", POOL_TYPE, "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node"],
            card_rows=["配置: 加权动作池"],
        ),
        NodeSpec(
            spec_id="resource.minimap_grid_profile",
            label="小地图网格配置资源",
            category="资源",
            description="引用已保存的小地图网格定位与 BFS 路由配置，用于无内存多房间导航。",
            outputs=[PortSpec(MINIMAP_GRID_RESOURCE_TYPE, "小地图网格配置", MINIMAP_GRID_RESOURCE_TYPE, "output", "resource")],
            params=[ParamSpec("resource_id", "引用资源", "string", default="")],
            capabilities=["resource_node", "not_runtime_node", "minimap_grid_profile", "no_input_permission"],
            card_rows=["配置: 小地图网格路由"],
        ),
        NodeSpec(
            spec_id="resource.game_control_profile",
            label="游戏控制配置资源",
            category="资源",
            description=(
                "后端无关的语义动作到物理按键映射配置；本身不授予输入权限，执行模式由产品策略与运行授权决定。"
            ),
            outputs=[PortSpec("game_control_profile", "游戏控制配置", "game_control_profile", "output", "resource")],
            params=[
                ParamSpec(
                    "resource_id",
                    "引用资源",
                    "string",
                    default="",
                    description="Bind a blueprint_v2.resources game_control_profile record.",
                ),
            ],
            capabilities=["resource_node", "not_runtime_node", "game_control_profile", "no_input_permission"],
            role_tags=["resource", "input_profile"],
            runtime=None,
            card_rows=["Spec: GameControlProfile", "权限: none / mapping only"],
        ),
        NodeSpec(
            spec_id="resource.controller_profile",
            label="控制器配置资源",
            category="资源",
            description=(
                "类型化控制器配置资源，声明控制器有界生命周期参数与执行器引用，不包含按键、句柄或授权。"
            ),
            outputs=[PortSpec("controller_profile", "控制器配置", "controller_profile", "output", "resource")],
            params=[
                ParamSpec(
                    "resource_id",
                    "引用资源",
                    "string",
                    default="",
                    description="Bind a blueprint_v2.resources controller_profile record.",
                ),
            ],
            capabilities=[
                "resource_node",
                "not_runtime_node",
                "controller_profile",
                "no_input_permission",
                "no_runtime_registration",
            ],
            role_tags=["resource", "controller_profile"],
            runtime=None,
            card_rows=["Spec: ControllerProfile", "注册: pre-run immutable registry"],
        ),
        NodeSpec(
            spec_id="resource.input_execution_policy",
            label="输入执行策略资源",
            category="资源",
            description=(
                "有界前台输入执行策略，限制后端、允许的语义动作、单次派发预算、按住时长与授权有效期；单靠资源不会开启真实输入。"
            ),
            outputs=[PortSpec("input_execution_policy", "输入执行策略", "input_execution_policy", "output", "resource")],
            params=[
                ParamSpec(
                    "resource_id",
                    "引用资源",
                    "string",
                    default="",
                    description="Bind a blueprint_v2.resources input_execution_policy record.",
                ),
            ],
            capabilities=["resource_node", "not_runtime_node", "bounded_input_policy", "no_input_permission"],
            role_tags=["resource", "input_policy"],
            runtime=None,
            card_rows=["Spec: InputExecutionPolicy", "权限: none / fail-closed constraints only"],
        ),
        NodeSpec(
            spec_id="resource.window_binding",
            label="窗口绑定资源",
            category="资源",
            description=(
                "稳定的已保存目标窗口身份规则；运行时实时解析 HWND/PID 并固定单一句柄，拒绝静默换绑。"
            ),
            outputs=[PortSpec("window_binding", "窗口绑定", "window_binding", "output", "resource")],
            params=[
                ParamSpec(
                    "resource_id",
                    "引用资源",
                    "string",
                    default="",
                    description="Bind a blueprint_v2.resources window_binding record.",
                ),
            ],
            capabilities=["resource_node", "not_runtime_node", "window_binding", "no_input_permission"],
            role_tags=["resource", "window_binding"],
            runtime=None,
            card_rows=["Spec: WindowBinding", "运行时: exact live HWND / no silent rebind"],
        ),
        NodeSpec(
            spec_id="resource.yolo_model",
            label="YOLO 模型资源",
            category="资源",
            description="可复用的 YOLO 模型元数据与权重路径引用，不直接序列化模型对象。",
            outputs=[PortSpec("model", "YOLO 模型", "yolo_model", "output", "resource")],
            params=[
                ParamSpec("resource_id", "引用资源", "string", default="", description="可选：绑定 blueprint_v2.resources 中的 yolo_model 资源。"),
                ParamSpec("path", "模型路径", "path", default="", description="显式本地模型文件路径。支持项目相对路径；不会自动下载模型。"),
                ParamSpec("backend_id", "后端意图", "choice", default="auto", choices=["auto", "onnx_yolo", "ultralytics", "host"], description="auto 按模型格式选择，.onnx 使用本地 ONNX Runtime；ultralytics=明确使用 Ultralytics；host=兼容宿主自动解析别名。"),
                ParamSpec("device", "设备意图", "choice", default="auto", choices=["auto", "cpu", "cuda", "dml"]),
                ParamSpec("labels", "类别表", "json", default=[]),
                ParamSpec("enabled", "启用", "bool", default=True),
            ],
            capabilities=["resource_node", "not_runtime_node", "yolo_model_resource"],
            role_tags=["resource", "model"],
            runtime=None,
            card_rows=["Spec: YOLO 模型资源"],
        ),
        # ------------------------------------------------------------------
        # Vision/state probe nodes. V4.9.1 minimal runner uses explicit mock params.
        # ------------------------------------------------------------------
        NodeSpec(
            spec_id="vision.template_match",
            label="找图判断",
            category="视觉",
            description="模板找图探针，输出 RecognitionResult v1 以及匹配状态、置信度与中心坐标供下游比较或构造目标。",
            inputs=[_exec_in(), _template_input(True), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("box", "匹配框", "box", "output", "data"),
            ],
            params=_probe_params() + [
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("require_unique", "要求唯一命中", "bool", default=False),
                ParamSpec("require_fresh_frame", "要求新鲜采集帧", "bool", default=False),
            ],
            capabilities=["state_probe", "has_template", "has_capture_source", "coordinate_sensitive", "recognition_result", "template_match_v2", "result_binding"],
            role_tags=["state_probe", "vision", "template_match"],
            runtime=RuntimeMapping(op="template_match", task_type="probe"),
            card_rows=["Spec: 找图判断", "识别: TemplateMatch v2"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="vision.wait_template_match",
            label="等待找图",
            category="视觉",
            description="持续等待直到模板图匹配成功，输出与找图判断一致的识别结果与绑定数据。",
            inputs=[_exec_in(), _template_input(True), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("box", "匹配框", "box", "output", "data"),
            ],
            params=_probe_params() + [
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("timeout", "超时秒", "float", default=3.0, min_value=0.0),
                ParamSpec("interval", "间隔秒", "float", default=0.2, min_value=0.0),
                ParamSpec("active_target_client", "只搜索当前交接窗口客户区", "bool", default=False),
                ParamSpec("require_unique", "要求唯一命中", "bool", default=False),
            ],
            capabilities=["state_probe", "wait_probe", "has_template", "has_capture_source", "coordinate_sensitive", "recognition_result", "template_match_v2", "result_binding", "consumes_time"],
            role_tags=["state_probe", "wait", "vision", "template_match"],
            runtime=RuntimeMapping(op="wait_template_match", task_type="probe"),
            card_rows=["Spec: 等待找图", "识别: WaitTemplateMatch v2"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
        ),

        NodeSpec(
            spec_id="vision.multi_template_match",
            label="多模板找图",
            category="视觉",
            description="多模板同帧找图探针：每次尝试只抓取一帧真实画面，在该同帧上评估全部连接模板并输出最优 RecognitionResult v1。",
            inputs=[_exec_in(), _template_candidates_input(), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("box", "匹配框", "box", "output", "data"),
                _string_output("matched_template", "命中模板"),
                _number_output("matched_index", "命中索引"),
                PortSpec("candidates", "候选摘要", "any", "output", "data"),
            ],
            params=[
                ParamSpec("templates", "内联模板候选", "json", default=[], description="可选内联候选列表。也可把多个 resource.template_image 连到 templates 输入端口；连线资源会优先作为多模板候选。"),
                ParamSpec("selection_mode", "选择策略", "choice", default="priority_then_score", choices=["first_hit", "best_score", "priority_then_score"]),
                ParamSpec("threshold", "默认阈值", "float", default=0.85, min_value=0.0, max_value=1.0),
                ParamSpec("mock_hit", "默认模拟命中", "bool", default=True),
                ParamSpec("mock_score", "默认模拟分数", "float", default=1.0, min_value=0.0, max_value=1.0),
                ParamSpec("mock_x", "默认模拟X", "int", default=0),
                ParamSpec("mock_y", "默认模拟Y", "int", default=0),
                ParamSpec("mock_width", "默认模拟框宽", "int", default=0, min_value=0),
                ParamSpec("mock_height", "默认模拟框高", "int", default=0, min_value=0),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ],
            capabilities=["state_probe", "has_template_candidates", "has_capture_source", "coordinate_sensitive", "recognition_result", "template_match_v2", "multi_template_match_v2", "result_binding"],
            role_tags=["state_probe", "vision", "template_match", "multi_template_match"],
            runtime=RuntimeMapping(op="multi_template_match", task_type="probe"),
            card_rows=["Spec: 多模板找图", "识别: MultiTemplateMatch v2", "执行: Real Capture · Mock仅测试"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="vision.wait_multi_template_match",
            label="等待多模板找图",
            category="视觉",
            description="多模板等待找图探针：按超时与轮询间隔抓新鲜帧并在每帧评估全部连接模板，直到命中或超时。",
            inputs=[_exec_in(), _template_candidates_input(), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("box", "匹配框", "box", "output", "data"),
                _string_output("matched_template", "命中模板"),
                _number_output("matched_index", "命中索引"),
                PortSpec("candidates", "候选摘要", "any", "output", "data"),
            ],
            params=[
                ParamSpec("templates", "内联模板候选", "json", default=[], description="可选内联候选列表。也可把多个 resource.template_image 连到 templates 输入端口；连线资源会优先作为多模板候选。"),
                ParamSpec("selection_mode", "选择策略", "choice", default="priority_then_score", choices=["first_hit", "best_score", "priority_then_score"]),
                ParamSpec("threshold", "默认阈值", "float", default=0.85, min_value=0.0, max_value=1.0),
                ParamSpec("mock_hit", "默认模拟命中", "bool", default=True),
                ParamSpec("mock_score", "默认模拟分数", "float", default=1.0, min_value=0.0, max_value=1.0),
                ParamSpec("mock_x", "默认模拟X", "int", default=0),
                ParamSpec("mock_y", "默认模拟Y", "int", default=0),
                ParamSpec("mock_width", "默认模拟框宽", "int", default=0, min_value=0),
                ParamSpec("mock_height", "默认模拟框高", "int", default=0, min_value=0),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("timeout", "超时秒", "float", default=3.0, min_value=0.0),
                ParamSpec("interval", "间隔秒", "float", default=0.2, min_value=0.0),
            ],
            capabilities=["state_probe", "wait_probe", "has_template_candidates", "has_capture_source", "coordinate_sensitive", "recognition_result", "template_match_v2", "multi_template_match_v2", "result_binding", "consumes_time"],
            role_tags=["state_probe", "wait", "vision", "template_match", "multi_template_match"],
            runtime=RuntimeMapping(op="wait_multi_template_match", task_type="probe"),
            card_rows=["Spec: 等待多模板找图", "识别: WaitMultiTemplateMatch v2", "执行: Real Capture · Mock仅测试"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="vision.color_match",
            label="颜色判断",
            category="视觉",
            description="单点/区域颜色匹配探针，输出 RecognitionResult v1 以及匹配状态、得分与命中点坐标。",
            inputs=[_exec_in(), _color_point_set_input(), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("point", "命中点", "point", "output", "data"),
                PortSpec("box", "匹配范围", "box", "output", "data"),
                PortSpec("points", "颜色点", "any", "output", "data"),
                PortSpec("matched_points", "命中颜色点", "any", "output", "data"),
                PortSpec("failed_points", "失败颜色点", "any", "output", "data"),
                _number_output("matched_count", "命中点数"),
                _number_output("failed_count", "失败点数"),
            ],
            params=_probe_params() + [
                ParamSpec("color", "颜色", "string", default="#FFFFFF"),
                ParamSpec("tolerance", "容差", "int", default=20, min_value=0),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ],
            capabilities=["state_probe", "color_probe", "has_color_points", "has_capture_source", "coordinate_sensitive", "recognition_result", "color_match_v2", "color_point_resource_input_v0_1", "result_binding"],
            role_tags=["state_probe", "vision", "color_match"],
            runtime=RuntimeMapping(op="color_match", task_type="probe"),
            card_rows=["Spec: 颜色判断", "识别: ColorMatch v2"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="vision.wait_color_match",
            label="等待颜色",
            category="视觉",
            description="持续等待直到颜色匹配成功，输出与颜色判断一致的识别结果。",
            inputs=[_exec_in(), _color_point_set_input(), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("point", "命中点", "point", "output", "data"),
                PortSpec("box", "匹配范围", "box", "output", "data"),
                PortSpec("points", "颜色点", "any", "output", "data"),
                PortSpec("matched_points", "命中颜色点", "any", "output", "data"),
                PortSpec("failed_points", "失败颜色点", "any", "output", "data"),
                _number_output("matched_count", "命中点数"),
                _number_output("failed_count", "失败点数"),
            ],
            params=_probe_params() + [
                ParamSpec("color", "颜色", "string", default="#FFFFFF"),
                ParamSpec("tolerance", "容差", "int", default=20, min_value=0),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("timeout", "超时秒", "float", default=3.0, min_value=0.0),
                ParamSpec("interval", "间隔秒", "float", default=0.2, min_value=0.0),
            ],
            capabilities=["state_probe", "wait_probe", "color_probe", "has_color_points", "has_capture_source", "coordinate_sensitive", "recognition_result", "color_match_v2", "color_point_resource_input_v0_1", "result_binding", "consumes_time"],
            role_tags=["state_probe", "wait", "vision", "color_match"],
            runtime=RuntimeMapping(op="wait_color_match", task_type="probe"),
            card_rows=["Spec: 等待颜色", "识别: WaitColorMatch v2"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
        ),
        NodeSpec(
            spec_id="vision.multi_color_match",
            label="多点颜色判断",
            category="视觉",
            description="多点颜色组合探针，输出 RecognitionResult v1 以及各采样点的命中与未命中明细。",
            inputs=[
                _exec_in(),
                PortSpec("color_points", "颜色点集", "color_point_set", "input", "resource", required=True),
                _capture_source_input(),
            ],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("point", "命中点", "point", "output", "data"),
                PortSpec("box", "匹配范围", "box", "output", "data"),
                PortSpec("points", "颜色点", "any", "output", "data"),
                PortSpec("matched_points", "命中颜色点", "any", "output", "data"),
                PortSpec("failed_points", "失败颜色点", "any", "output", "data"),
                _number_output("matched_count", "命中点数"),
                _number_output("failed_count", "失败点数"),
            ],
            params=_probe_params() + [
                ParamSpec("tolerance", "容差", "int", default=20, min_value=0),
                ParamSpec("match_mode", "匹配模式", "choice", default="all", choices=["all", "any"]),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ],
            capabilities=["state_probe", "color_probe", "has_color_points", "has_capture_source", "coordinate_sensitive", "recognition_result", "color_match_v2", "result_binding"],
            role_tags=["state_probe", "vision", "multi_color_match"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
            runtime=RuntimeMapping(op="multi_color_match", task_type="probe"),
            card_rows=["Spec: 多点颜色判断", "识别: MultiColorMatch v2"],
        ),
        NodeSpec(
            spec_id="vision.wait_multi_color_match",
            label="等待多点颜色",
            category="视觉",
            description="持续等待直到多点颜色匹配成功，输出与多点颜色判断一致的识别结果。",
            inputs=[
                _exec_in(),
                PortSpec("color_points", "颜色点集", "color_point_set", "input", "resource", required=True),
                _capture_source_input(),
            ],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("point", "命中点", "point", "output", "data"),
                PortSpec("box", "匹配范围", "box", "output", "data"),
                PortSpec("points", "颜色点", "any", "output", "data"),
                PortSpec("matched_points", "命中颜色点", "any", "output", "data"),
                PortSpec("failed_points", "失败颜色点", "any", "output", "data"),
                _number_output("matched_count", "命中点数"),
                _number_output("failed_count", "失败点数"),
            ],
            params=_probe_params() + [
                ParamSpec("tolerance", "容差", "int", default=20, min_value=0),
                ParamSpec("match_mode", "匹配模式", "choice", default="all", choices=["all", "any"]),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("timeout", "超时秒", "float", default=3.0, min_value=0.0),
                ParamSpec("interval", "间隔秒", "float", default=0.2, min_value=0.0),
            ],
            capabilities=["state_probe", "wait_probe", "color_probe", "has_color_points", "has_capture_source", "coordinate_sensitive", "recognition_result", "color_match_v2", "result_binding", "consumes_time"],
            role_tags=["state_probe", "wait", "vision", "multi_color_match"],
            execution_compatibility=_classic_vision_probe_execution_compatibility(),
            runtime=RuntimeMapping(op="wait_multi_color_match", task_type="probe"),
            card_rows=["Spec: 等待多点颜色", "识别: WaitMultiColorMatch v2"],
        ),

        NodeSpec(
            spec_id="vision.ocr_read",
            label="OCR 文字识别",
            category="视觉",
            description=(
                "通过宿主真实 OCR 后端读取显式限定区域内的文字并输出只读 RecognitionResult v1；不静默伪造结果、不发送输入，子蓝图复用同一正式服务。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("region", "识别区域", "region", "input", "resource", description="静态 OCR 必须连接 Region。交接窗口 OCR 可读取整个客户区。"),
                _capture_source_input(),
            ],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "文本条件命中"),
                _string_output("text", "识别文本"),
                _number_output("confidence", "置信度"),
                PortSpec("lines", "文本行", "any", "output", "data"),
                PortSpec("words", "词结果", "any", "output", "data"),
                PortSpec("boxes", "文字框", "any", "output", "data"),
                PortSpec("box", "识别区域框", "box", "output", "data"),
            ],
            params=[
                ParamSpec("backend_id", "OCR 后端", "choice", default="auto", choices=["auto", "tesseract_cli", "rapidocr"], description="宿主 OCR adapter registry。auto 只选择已通过可用性探测的真实后端，不会回退到模拟识别。"),
                ParamSpec("backend_timeout_ms", "后端超时毫秒", "int", default=10000, min_value=100, max_value=120000, description="单次 OCR 后端执行超时；不创建持久后台任务。"),
                ParamSpec("active_target_client", "使用当前交接窗口客户区", "bool", default=False),
                ParamSpec("tesseract_psm", "Tesseract PSM", "int", default=6, min_value=0, max_value=13, description="仅 tesseract_cli 使用；6=单一统一文本块。"),
                ParamSpec("languages", "语言", "choice", default="eng", choices=list(OCR_LANGUAGE_PRESET_VALUES), description="选择 OCR 语言预设。Tesseract 必须安装对应 traineddata；RapidOCR 使用内置中英模型，选择项仅保留协议意图。"),
                ParamSpec("match_mode", "文本条件", "choice", default="non_empty", choices=["non_empty", "contains", "equals", "regex", "always"]),
                ParamSpec("expected_text", "期望文本", "string", default=""),
                ParamSpec("case_sensitive", "区分大小写", "bool", default=False),
                ParamSpec("min_confidence", "最低置信度", "float", default=0.0, min_value=0.0, max_value=1.0),
                ParamSpec("max_chars", "最大文本长度", "int", default=4096, min_value=1, max_value=100000),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("mock_ok", "自检模拟成功", "bool", default=True, description="仅结构自检使用；普通运行不会自动使用模拟 OCR。"),
                ParamSpec("mock_text", "自检模拟文本", "string", default="Automation Studio OCR", description="仅 self-check 使用。"),
                ParamSpec("mock_confidence", "自检模拟置信度", "float", default=0.98, min_value=0.0, max_value=1.0),
            ],
            capabilities=[
                "state_probe",
                "ocr_probe",
                "has_capture_source",
                "coordinate_sensitive",
                "recognition_result",
                "ocr_runtime_foundation_v0_1",
                "ocr_host_backend_adapter_v0_1",
                "ocr_ui_preview_v0_1",
                "result_binding",
                "read_only_result",
                "requires_explicit_region",
                "requires_injected_backend",
            ],
            role_tags=["state_probe", "vision", "ocr"],
            runtime=RuntimeMapping(op="ocr_read", task_type="probe"),
            card_rows=["Spec: OCR 文字识别", "识别: OCR Host Adapter / Preview v0.1"],
            execution_compatibility=ExecutionContextCompatibility(
                supported_contexts=(
                    EXECUTION_CONTEXT_CANONICAL_COMPILE,
                    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
                    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
                    EXECUTION_CONTEXT_SELF_CHECK,
                    EXECUTION_CONTEXT_MANUAL_PREVIEW,
                ),
                required_host_capabilities_by_context={
                    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT: ("ocr_executor",),
                    EXECUTION_CONTEXT_MANUAL_PREVIEW: ("ocr_host_backend",),
                },
            ),
        ),

        NodeSpec(
            spec_id="vision.yolo_detect",
            label="YOLO 目标检测",
            category="视觉",
            description=(
                "通过正式 YOLO 宿主后端在新鲜画面上检测目标，输出 RecognitionResult v1 与检测事件供下游目标和输入节点使用。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("model", "YOLO 模型", "yolo_model", "input", "resource", required=True, description="必须显式连接 resource.yolo_model。"),
                PortSpec("region", "检测区域", "region", "input", "resource", description="可选。未连接时使用 CaptureSource 的整帧范围。"),
                _capture_source_input(),
            ],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "检测命中"),
                _number_output("confidence", "最高置信度"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("point", "目标点", "point", "output", "data"),
                PortSpec("box", "目标框", "box", "output", "data"),
                PortSpec("detections", "检测结果", "any", "output", "data"),
                _number_output("detection_count", "检测数量"),
                _string_output("label", "类别"),
                _number_output("class_id", "类别ID"),
            ],
            params=[
                ParamSpec("backend_id", "YOLO 后端", "choice", default="auto", choices=["auto", "onnx_yolo", "ultralytics", "host"], description="auto 按模型格式选择，.onnx 使用本地 ONNX Runtime；ultralytics=明确使用本地 Ultralytics；host=宿主自动解析别名。"),
                ParamSpec("backend_timeout_ms", "后端超时毫秒", "int", default=15000, min_value=100, max_value=120000),
                ParamSpec("performance_budget_ms", "软性能预算毫秒", "int", default=15000, min_value=1, max_value=120000, description="只用于性能观测/诊断分类，不授予硬超时或取消权限。"),
                ParamSpec("confidence_threshold", "置信度阈值", "float", default=0.25, min_value=0.0, max_value=1.0),
                ParamSpec("iou_threshold", "NMS IoU 阈值", "float", default=0.45, min_value=0.0, max_value=1.0),
                ParamSpec("class_filter", "类别过滤", "json", default=[], description="类别名称或 class_id 列表；空列表表示不过滤。"),
                ParamSpec("max_detections", "最大检测数", "int", default=100, min_value=1, max_value=10000),
                ParamSpec("selection_mode", "主目标选择", "choice", default="best_confidence", choices=["best_confidence", "largest_area", "first"]),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("active_target_client", "活动窗口客户区", "bool", default=False),
                ParamSpec("mock_ok", "自检模拟成功", "bool", default=True, description="仅结构自检使用；普通运行不会自动使用模拟 YOLO。"),
                ParamSpec("mock_label", "自检模拟类别", "string", default="target"),
                ParamSpec("mock_class_id", "自检模拟类别ID", "int", default=0),
                ParamSpec("mock_confidence", "自检模拟置信度", "float", default=0.95, min_value=0.0, max_value=1.0),
                ParamSpec("mock_x", "自检模拟X", "int", default=12),
                ParamSpec("mock_y", "自检模拟Y", "int", default=18),
                ParamSpec("mock_width", "自检模拟宽", "int", default=64, min_value=1),
                ParamSpec("mock_height", "自检模拟高", "int", default=48, min_value=1),
            ],
            capabilities=[
                "state_probe",
                "yolo_probe",
                "has_capture_source",
                "coordinate_sensitive",
                "recognition_result",
                YOLO_RUNTIME_FOUNDATION_CONTRACT,
                "result_binding",
                "read_only_result",
                "requires_explicit_model",
                "requires_injected_backend",
            ],
            role_tags=["state_probe", "vision", "yolo"],
            runtime=RuntimeMapping(op=YOLO_RUNTIME_OP, task_type="probe"),
            card_rows=["Spec: YOLO 目标检测", "识别: YOLO Runtime Foundation v0.1"],
            execution_compatibility=_yolo_execution_compatibility(),
        ),

        NodeSpec(
            spec_id="watcher.yolo_detect",
            label="Watcher YOLO 目标观察",
            category="Watcher / Monitor",
            description=(
                "复用与 YOLO 目标检测相同的采集与模型后端，持续产出观察供单次轮询或全局观察器调度器消费。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("model", "YOLO 模型", "yolo_model", "input", "resource", required=True, description="必须显式连接 resource.yolo_model。"),
                PortSpec("region", "检测区域", "region", "input", "resource", description="可选。未连接时使用 CaptureSource 的整帧范围。"),
                _capture_source_input(),
            ],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "检测命中"),
                _number_output("confidence", "最高置信度"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("point", "目标点", "point", "output", "data"),
                PortSpec("box", "目标框", "box", "output", "data"),
                PortSpec("detections", "检测结果", "any", "output", "data"),
                _number_output("detection_count", "检测数量"),
                _string_output("label", "类别"),
                _number_output("class_id", "类别ID"),
            ],
            params=[
                ParamSpec("backend_id", "YOLO 后端", "choice", default="auto", choices=["auto", "onnx_yolo", "ultralytics", "host"]),
                ParamSpec("backend_timeout_ms", "后端超时毫秒", "int", default=15000, min_value=100, max_value=120000),
                ParamSpec("performance_budget_ms", "软性能预算毫秒", "int", default=15000, min_value=1, max_value=120000, description="只用于性能观测/诊断分类，不授予硬超时或取消权限。"),
                ParamSpec("confidence_threshold", "置信度阈值", "float", default=0.25, min_value=0.0, max_value=1.0),
                ParamSpec("iou_threshold", "NMS IoU 阈值", "float", default=0.45, min_value=0.0, max_value=1.0),
                ParamSpec("class_filter", "类别过滤", "json", default=[]),
                ParamSpec("max_detections", "最大检测数", "int", default=100, min_value=1, max_value=10000),
                ParamSpec("selection_mode", "主目标选择", "choice", default="best_confidence", choices=["best_confidence", "largest_area", "first"]),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("watcher_name", "Watcher 名称", "string", default="yolo_detect_watcher"),
                ParamSpec("active_target_client", "活动窗口客户区", "bool", default=False),
                ParamSpec("mock_ok", "自检模拟成功", "bool", default=True),
                ParamSpec("mock_label", "自检模拟类别", "string", default="target"),
                ParamSpec("mock_class_id", "自检模拟类别ID", "int", default=0),
                ParamSpec("mock_confidence", "自检模拟置信度", "float", default=0.95, min_value=0.0, max_value=1.0),
                ParamSpec("mock_x", "自检模拟X", "int", default=12),
                ParamSpec("mock_y", "自检模拟Y", "int", default=18),
                ParamSpec("mock_width", "自检模拟宽", "int", default=64, min_value=1),
                ParamSpec("mock_height", "自检模拟高", "int", default=48, min_value=1),
            ] + _watcher_lifecycle_params() + _watcher_scope_params(),
            capabilities=[
                "watcher_v2", "state_probe", "yolo_probe", "has_capture_source", "coordinate_sensitive",
                "recognition_result", "result_binding", "scope_gated_watcher", "read_only_result",
                "requires_explicit_model", "requires_injected_backend",
                YOLO_RUNTIME_FOUNDATION_CONTRACT, YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
            ],
            role_tags=["watcher", "vision", "yolo"],
            runtime=RuntimeMapping(op=YOLO_WATCHER_OP, task_type="watcher"),
            card_rows=["Spec: Watcher YOLO 目标观察", "Watcher: YOLO Detect Limited v0.1"],
            execution_compatibility=_yolo_execution_compatibility(),
        ),

        NodeSpec(
            spec_id="watcher.ocr_text",
            label="Watcher OCR 文字观察",
            category="Watcher / Monitor",
            description=(
                "受限只读 OCR 观察器，复用宿主真实 OCR 后端读取限定区域文字，仅在显式开启对应受限门控时供轮询或调度器消费。"
            ),
            inputs=[
                _exec_in(),
                PortSpec("region", "识别区域", "region", "input", "resource", required=True, description="OCR Watcher 必须使用显式非空区域。"),
                _capture_source_input(),
            ],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "文本条件命中"),
                _string_output("text", "识别文本"),
                _number_output("confidence", "置信度"),
                PortSpec("lines", "文本行", "any", "output", "data"),
                PortSpec("words", "词结果", "any", "output", "data"),
                PortSpec("boxes", "文字框", "any", "output", "data"),
                PortSpec("box", "识别区域框", "box", "output", "data"),
            ],
            params=[
                ParamSpec("backend_id", "OCR 后端", "choice", default="auto", choices=["auto", "tesseract_cli", "rapidocr"]),
                ParamSpec("backend_timeout_ms", "后端超时毫秒", "int", default=10000, min_value=100, max_value=120000),
                ParamSpec("tesseract_psm", "Tesseract PSM", "int", default=6, min_value=0, max_value=13),
                ParamSpec("languages", "语言", "choice", default="eng", choices=list(OCR_LANGUAGE_PRESET_VALUES)),
                ParamSpec("match_mode", "文本条件", "choice", default="non_empty", choices=["non_empty", "contains", "equals", "regex", "always"]),
                ParamSpec("expected_text", "期望文本", "string", default=""),
                ParamSpec("case_sensitive", "区分大小写", "bool", default=False),
                ParamSpec("min_confidence", "最低置信度", "float", default=0.0, min_value=0.0, max_value=1.0),
                ParamSpec("max_chars", "最大文本长度", "int", default=4096, min_value=1, max_value=100000),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
                ParamSpec("watcher_name", "Watcher 名称", "string", default="ocr_text_watcher"),
                ParamSpec("mock_ok", "自检模拟成功", "bool", default=True),
                ParamSpec("mock_text", "自检模拟文本", "string", default="Automation Studio OCR Watcher"),
                ParamSpec("mock_confidence", "自检模拟置信度", "float", default=0.98, min_value=0.0, max_value=1.0),
            ] + _watcher_lifecycle_params() + _watcher_scope_params(),
            capabilities=[
                "watcher_v2", "state_probe", "ocr_probe", "has_capture_source", "coordinate_sensitive",
                "recognition_result", "result_binding", "scope_gated_watcher", "read_only_result",
                "requires_explicit_region", "requires_injected_backend", OCR_WATCHER_MONITOR_LIMITED_CONTRACT,
            ],
            role_tags=["watcher", "vision", "ocr"],
            runtime=RuntimeMapping(op=OCR_WATCHER_OP, task_type="watcher"),
            card_rows=["Spec: Watcher OCR 文字观察", "Watcher: OCR Text Limited v0.1"],
        ),

        # ------------------------------------------------------------------
        # Watcher / Monitor v2 foundation. V4.15.0 keeps this minimal and
        # explicit: watcher nodes produce RecognitionResult v1, monitor nodes
        # poll/wait on a connected RecognitionResult. There is no DetectionBus,
        # no hidden last_found, and no legacy watcher pipeline semantics here.
        # ------------------------------------------------------------------
        NodeSpec(
            spec_id="watcher.template_match",
            label="Watcher 模板观察",
            category="Watcher / Monitor",
            description="模板观察器节点，产出带观察器元数据的 RecognitionResult v1，供监控或预览报告使用。",
            inputs=[_exec_in(), _template_input(True), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("box", "匹配框", "box", "output", "data"),
            ],
            params=_probe_params() + [
                ParamSpec("watcher_name", "Watcher 名称", "string", default="template_watcher"),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ] + _watcher_lifecycle_params() + _watcher_scope_params(),
            capabilities=["watcher_v2", "state_probe", "wait_probe", "has_template", "has_capture_source", "coordinate_sensitive", "recognition_result", "result_binding", "scope_gated_watcher", "consumes_time", "detection_bus_publish_v0_1"],
            role_tags=["watcher", "vision", "template_match"],
            runtime=RuntimeMapping(op="watcher_template_match", task_type="watcher"),
            execution_compatibility=_classic_watcher_execution_compatibility(),
            card_rows=["Spec: Watcher 模板观察", "Watcher: TemplateMatch v2"],
        ),

        NodeSpec(
            spec_id="watcher.multi_template_match",
            label="Watcher 多模板观察",
            category="Watcher / Monitor",
            description="多模板观察器节点，复用局部观察器生命周期参数，并可通过显式 Runner 集成向检测事件总线发布事件。",
            inputs=[_exec_in(), _template_candidates_input(), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("box", "匹配框", "box", "output", "data"),
                _string_output("matched_template", "命中模板"),
                _number_output("matched_index", "命中索引"),
                PortSpec("candidates", "候选摘要", "any", "output", "data"),
            ],
            params=[
                ParamSpec("watcher_name", "Watcher 名称", "string", default="multi_template_watcher"),
                ParamSpec("templates", "内联模板候选", "json", default=[], description="可选内联候选列表。也可把多个 resource.template_image 连到 templates 输入端口；连线资源会优先作为多模板候选。"),
                ParamSpec("selection_mode", "选择策略", "choice", default="priority_then_score", choices=["first_hit", "best_score", "priority_then_score"]),
                ParamSpec("threshold", "默认阈值", "float", default=0.85, min_value=0.0, max_value=1.0),
                ParamSpec("mock_hit", "默认模拟命中", "bool", default=True),
                ParamSpec("mock_score", "默认模拟分数", "float", default=1.0, min_value=0.0, max_value=1.0),
                ParamSpec("mock_x", "默认模拟X", "int", default=0),
                ParamSpec("mock_y", "默认模拟Y", "int", default=0),
                ParamSpec("mock_width", "默认模拟框宽", "int", default=0, min_value=0),
                ParamSpec("mock_height", "默认模拟框高", "int", default=0, min_value=0),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ] + _watcher_lifecycle_params() + _watcher_scope_params(),
            capabilities=["watcher_v2", "state_probe", "wait_probe", "has_template_candidates", "has_capture_source", "coordinate_sensitive", "recognition_result", "template_match_v2", "multi_template_match_v2", "result_binding", "scope_gated_watcher", "consumes_time", "detection_bus_publish_v0_1"],
            role_tags=["watcher", "vision", "template_match", "multi_template_match"],
            runtime=RuntimeMapping(op="watcher_multi_template_match", task_type="watcher"),
            execution_compatibility=_classic_watcher_execution_compatibility(),
            card_rows=["Spec: Watcher 多模板观察", "Watcher: MultiTemplateMatch v2"],
        ),
        NodeSpec(
            spec_id="watcher.color_match",
            label="Watcher 颜色观察",
            category="Watcher / Monitor",
            description="颜色观察器节点，产出带色点元数据的 RecognitionResult v1；可连接颜色点集资源作为优先采样点。",
            inputs=[_exec_in(), _color_point_set_input(), _region_input(), _capture_source_input()],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("point", "命中点", "point", "output", "data"),
                PortSpec("matched_points", "命中颜色点", "any", "output", "data"),
                PortSpec("failed_points", "失败颜色点", "any", "output", "data"),
            ],
            params=_probe_params() + [
                ParamSpec("watcher_name", "Watcher 名称", "string", default="color_watcher"),
                ParamSpec("color", "颜色", "string", default="#FFFFFF"),
                ParamSpec("tolerance", "容差", "int", default=20, min_value=0),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ] + _watcher_lifecycle_params() + _watcher_scope_params(),
            capabilities=["watcher_v2", "state_probe", "wait_probe", "color_probe", "has_color_points", "has_capture_source", "coordinate_sensitive", "recognition_result", "color_point_resource_input_v0_1", "result_binding", "scope_gated_watcher", "consumes_time", "no_detection_bus"],
            role_tags=["watcher", "vision", "color_match"],
            runtime=RuntimeMapping(op="watcher_color_match", task_type="watcher"),
            execution_compatibility=_classic_watcher_execution_compatibility(),
            card_rows=["Spec: Watcher 颜色观察", "Watcher: ColorMatch v2"],
        ),
        NodeSpec(
            spec_id="watcher.multi_color_match",
            label="Watcher 多点颜色观察",
            category="Watcher / Monitor",
            description="基于显式多点颜色资源运行的多点颜色观察器，输出 RecognitionResult v1。",
            inputs=[
                _exec_in(),
                PortSpec("color_points", "颜色点集", "color_point_set", "input", "resource", required=True),
                _capture_source_input(),
            ],
            outputs=[
                _success(),
                _failure(),
                _recognition_result(),
                _bool_output("matched", "已命中"),
                _number_output("score", "匹配分数"),
                _number_output("center_x", "中心X"),
                _number_output("center_y", "中心Y"),
                PortSpec("points", "颜色点", "any", "output", "data"),
                PortSpec("matched_points", "命中颜色点", "any", "output", "data"),
                PortSpec("failed_points", "失败颜色点", "any", "output", "data"),
                _number_output("matched_count", "命中点数"),
                _number_output("failed_count", "失败点数"),
            ],
            params=_probe_params() + [
                ParamSpec("watcher_name", "Watcher 名称", "string", default="multi_color_watcher"),
                ParamSpec("tolerance", "容差", "int", default=20, min_value=0),
                ParamSpec("match_mode", "匹配模式", "choice", default="all", choices=["all", "any"]),
                ParamSpec("coordinate_space", "结果坐标空间", "choice", default="screen", choices=_coordinate_space_choices()),
            ] + _watcher_lifecycle_params() + _watcher_scope_params(),
            capabilities=["watcher_v2", "state_probe", "wait_probe", "color_probe", "has_color_points", "has_capture_source", "coordinate_sensitive", "recognition_result", "result_binding", "scope_gated_watcher", "consumes_time", "no_detection_bus"],
            role_tags=["watcher", "vision", "multi_color_match"],
            runtime=RuntimeMapping(op="watcher_multi_color_match", task_type="watcher"),
            execution_compatibility=_classic_watcher_execution_compatibility(),
            card_rows=["Spec: Watcher 多点颜色观察", "Watcher: MultiColorMatch v2"],
        ),
        NodeSpec(
            spec_id="monitor.poll_once",
            label="Monitor 单次轮询",
            category="Watcher / Monitor",
            description="对已连接的观察器或受限 OCR 识别结果执行一次同步轮询，并按有事件/无事件分支路由。",
            inputs=[_exec_in(), _recognition_result_input("watcher_result", "Watcher / OCR 结果", required=False)],
            outputs=[
                PortSpec("event", "有事件", "exec", "output", "exec"),
                PortSpec("no_event", "无事件", "exec", "output", "exec"),
                _failure(),
                _recognition_result(),
                _bool_output("event_found", "事件命中"),
            ],
            params=[
                ParamSpec("mock_event", "模拟事件", "bool", default=False),
                ParamSpec("monitor_name", "Monitor 名称", "string", default="poll_once"),
                ParamSpec("max_age_ms", "事件最大年龄毫秒", "int", default=0, min_value=0, description="0 表示不启用额外年龄门；大于 0 时拒绝过期 Watcher 结果。"),
            ] + _monitor_scope_params(),
            capabilities=["monitor_v2", "watcher_consumer", "branching", "scope_gated_monitor", "no_detection_bus", "safe_to_retry"],
            role_tags=["monitor", "watcher", "branch"],
            runtime=RuntimeMapping(op="monitor_poll_once", task_type="monitor", output_success="event", output_failure="no_event"),
            card_rows=["Spec: Monitor 单次轮询", "Monitor: Poll Once"],
        ),
        NodeSpec(
            spec_id="monitor.wait_event",
            label="Monitor 等待事件",
            category="Watcher / Monitor",
            description="等待所连观察器或识别结果触发事件，支持超时控制与显式输入参数。",
            inputs=[_exec_in(), _recognition_result_input("watcher_result", "Watcher 结果", required=False)],
            outputs=[
                PortSpec("event", "有事件", "exec", "output", "exec"),
                PortSpec("timeout", "超时", "exec", "output", "exec"),
                _failure(),
                _recognition_result(),
                _bool_output("event_found", "事件命中"),
            ],
            params=[
                ParamSpec("mock_event", "模拟事件", "bool", default=False),
                ParamSpec("timeout_ms", "超时毫秒", "int", default=1000, min_value=0),
                ParamSpec("interval_ms", "轮询毫秒", "int", default=100, min_value=0),
                ParamSpec("monitor_name", "Monitor 名称", "string", default="wait_event"),
                ParamSpec("max_age_ms", "事件最大年龄毫秒", "int", default=0, min_value=0, description="0 表示不启用额外年龄门；大于 0 时拒绝过期 Watcher 结果。"),
            ] + _monitor_scope_params(),
            capabilities=["monitor_v2", "watcher_consumer", "branching", "wait", "scope_gated_monitor", "consumes_time", "no_detection_bus", "safe_to_retry"],
            role_tags=["monitor", "watcher", "wait", "branch"],
            runtime=RuntimeMapping(op="monitor_wait_event", task_type="monitor", output_success="event", output_failure="timeout"),
            card_rows=["Spec: Monitor 等待事件", "Monitor: Wait Event"],
        ),
    ]
    return _apply_authoring_contracts(specs)


_TERMINAL_OBSERVABLE_OUTPUT_TYPES = frozenset({
    "active_goal_dispatch_envelope",
})
_RECEIPT_OR_RESULT_TERMINAL_OUTPUT_TYPES = frozenset({
    "active_goal_dispatch_result",
    "active_goal_lifecycle_result",
    "condition_evaluation_result",
    "controller_result",
    "declarative_candidate_evaluation_result",
    "route_profile_candidate_evaluation_result",
    "goal_dispatch_receipt",
    "input_result",
    "observation_barrier_result",
    "intent_arbitration_result",
    "runner_inflight_task_cancellation_receipt",
    "scene_state_source_result",
})
_DIAGNOSTIC_ONLY_OUTPUT_TYPES = frozenset({
    "bounded_cycle_state",
    "coordinate_transform",
    "int",
    "runner_inflight_task_state",
})
_DEPRECATED_DATA_OUTPUT_TYPES = frozenset({
    "box",
    "point",
})
_DEPRECATED_OUTPUT_TYPES = frozenset({
    "subblueprint_result",
    "timer",
})


def _authoring_role_for_output(port: PortSpec) -> str:
    if port.layer == "exec":
        return port.authoring_role
    if port.port_type in _TERMINAL_OBSERVABLE_OUTPUT_TYPES:
        return "terminal_observable"
    if port.port_type in _RECEIPT_OR_RESULT_TERMINAL_OUTPUT_TYPES:
        return "receipt_or_result_terminal"
    if port.port_type in _DIAGNOSTIC_ONLY_OUTPUT_TYPES:
        return "diagnostic_only"
    if port.layer == "data" and port.port_type in _DEPRECATED_DATA_OUTPUT_TYPES:
        return "deprecated"
    if port.port_type in _DEPRECATED_OUTPUT_TYPES:
        return "deprecated"
    return port.authoring_role


_SUPERVISED_DESKTOP_RUNTIME_OPS = frozenset({
    "mouse_move", RELATIVE_MOUSE_MOVE, "mouse_click", "mouse_down", "mouse_up",
    "click_target", "move_to_target", "click_target_adv", "double_click_target",
    "press_target", "drag_target", "scroll_target",
    "key_press", "weighted_action_pool", "key_down", "key_up", "hotkey", "key_sequence", "type_text",
    "external_capability_invoke",
})


def _apply_authoring_contracts(specs: list[NodeSpec]) -> list[NodeSpec]:
    """Attach authoring truth without teaching Qt business-specific port names."""

    normalized: list[NodeSpec] = []
    for spec in specs:
        outputs = [
            replace(port, authoring_role=_authoring_role_for_output(port))
            for port in spec.outputs
        ]
        inputs = list(spec.inputs)
        capabilities = list(spec.capabilities)
        authoring_requirements = list(spec.authoring_requirements)
        runtime_op = str(spec.runtime.op if spec.runtime is not None else "")
        if runtime_op in _SUPERVISED_DESKTOP_RUNTIME_OPS and "supervised_input_consumer" not in capabilities:
            capabilities.append("supervised_input_consumer")
        if runtime_op in _SUPERVISED_DESKTOP_RUNTIME_OPS and "explicit_per_consumer_output_transport" not in capabilities:
            capabilities.append("explicit_per_consumer_output_transport")
        if runtime_op in _SUPERVISED_DESKTOP_RUNTIME_OPS and "shared_supervised_policy_authority" not in capabilities:
            capabilities.append("shared_supervised_policy_authority")
        execution_compatibility = spec.execution_compatibility
        if (
            runtime_op in _SUPERVISED_DESKTOP_RUNTIME_OPS
            and not execution_compatibility.declared
        ):
            # Broad desktop input already executes through the canonical host-owned
            # input_executor / supervised product path. Keep B06 authoring truth
            # aligned with that product capability for the whole generic family,
            # including stateful key/mouse down/up. Explicit classifications on a
            # particular NodeSpec still win and are never overwritten here.
            execution_compatibility = _canonical_input_execution_compatibility()
        if runtime_op in _SUPERVISED_DESKTOP_RUNTIME_OPS and not any(
            port.name == "supervised_desktop_io_policy" for port in inputs
        ):
            inputs.append(_supervised_desktop_io_policy_input())
        if runtime_op in _SUPERVISED_DESKTOP_RUNTIME_OPS and not any(
            port.name == "output_transport" for port in inputs
        ):
            inputs.append(_output_transport_input())
        if runtime_op in _SUPERVISED_DESKTOP_RUNTIME_OPS:
            if not any(
                item.kind == "conditional_resource_binding"
                and item.port_name == "supervised_desktop_io_policy"
                for item in authoring_requirements
            ):
                authoring_requirements.append(
                    AuthoringRequirement(
                        kind="conditional_resource_binding",
                        condition="canonical_supervised_desktop_real_input",
                        port_name="supervised_desktop_io_policy",
                        resource_type="supervised_desktop_io_policy",
                        cardinality="exactly_one_shared_run_policy",
                        required=True,
                        fallback_policy="none",
                        description=(
                            "Required on every supervised input consumer when canonical supervised desktop real input is materialized; "
                            "all consumers in the run must resolve to one policy authority."
                        ),
                    )
                )
            if not any(
                item.kind == "conditional_resource_binding"
                and item.port_name == "output_transport"
                for item in authoring_requirements
            ):
                authoring_requirements.append(
                    AuthoringRequirement(
                        kind="conditional_resource_binding",
                        condition="canonical_supervised_desktop_real_input",
                        port_name="output_transport",
                        resource_type="output_transport",
                        cardinality="exactly_one_per_consumer",
                        required=True,
                        fallback_policy="none",
                        description=(
                            "Required exactly once per supervised input consumer; different consumers may bind different transports, "
                            "and no consumer may inherit or auto-select another consumer transport."
                        ),
                    )
                )
        visibility = "legacy_hidden" if spec.spec_id == "subblueprint.call" else spec.authoring_visibility
        normalized.append(
            replace(
                spec,
                inputs=inputs,
                outputs=outputs,
                capabilities=capabilities,
                authoring_requirements=authoring_requirements,
                execution_compatibility=execution_compatibility,
                authoring_visibility=visibility,
            )
        )
    return tuple(normalized)


_BUILTIN_SPECS_LOCK = threading.Lock()
_CACHED_BUILTIN_SPECS: tuple[NodeSpec, ...] | None = None
_CACHED_DEFAULT_SPECS_MAP: dict[str, NodeSpec] | None = None


def _ensure_builtin_specs_cached() -> tuple[tuple[NodeSpec, ...], dict[str, NodeSpec]]:
    global _CACHED_BUILTIN_SPECS, _CACHED_DEFAULT_SPECS_MAP
    specs = _CACHED_BUILTIN_SPECS
    spec_map = _CACHED_DEFAULT_SPECS_MAP
    if specs is not None and spec_map is not None:
        return specs, spec_map
    with _BUILTIN_SPECS_LOCK:
        if _CACHED_BUILTIN_SPECS is None or _CACHED_DEFAULT_SPECS_MAP is None:
            built = _build_builtin_specs()
            mapping: dict[str, NodeSpec] = {}
            for spec in built:
                if spec.spec_id in mapping:
                    raise ValueError(f"duplicate NodeSpec: {spec.spec_id}")
                mapping[spec.spec_id] = spec
            _CACHED_BUILTIN_SPECS = built
            _CACHED_DEFAULT_SPECS_MAP = mapping
        return _CACHED_BUILTIN_SPECS, _CACHED_DEFAULT_SPECS_MAP


def builtin_specs() -> list[NodeSpec]:
    specs, _ = _ensure_builtin_specs_cached()
    return list(specs)


def default_registry() -> NodeRegistry:
    _, spec_map = _ensure_builtin_specs_cached()
    return NodeRegistry(_specs=dict(spec_map))
