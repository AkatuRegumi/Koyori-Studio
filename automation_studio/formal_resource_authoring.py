from __future__ import annotations

"""Formal resource authoring contracts shared by product validation and Qt.

This module is deliberately runtime-neutral.  It describes how saved
``blueprint_v2.resources`` records are authored and validated before they are
committed.  Existing runtime parsers remain authoritative for execution; this
registry turns their stable constraints into field-aware authoring diagnostics
without giving Qt a second execution or permission truth.
"""

from copy import deepcopy
from dataclasses import dataclass, field, replace
import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence, TYPE_CHECKING

from automation_studio.scene_entity_resources import (
    SCENE_ENTITY_ROLES, SCENE_ENTITY_SCHEMA, SCENE_ENTITY_TEMPLATE_MATCH_MODES,
)
from automation_studio.capture_source_registry import (
    CAPTURE_SOURCE_RESOURCE_TYPE,
    CAPTURE_SOURCE_SCHEMA,
    WINDOW_BINDING_RESOURCE_TYPE,
    WINDOW_BINDING_SCHEMA,
    NormalizedRoi,
    WindowBindingResource,
)
from automation_studio.controller_product import (
    BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND,
    BOUNDED_VERIFIED_ACTION_EXECUTOR_REF,
    CONTINUOUS_MOVE_TO_CONTROLLER_KIND,
    CONTINUOUS_MOVE_TO_EXECUTOR_REF,
    CONTROLLER_PROFILE_RESOURCE_TYPE,
    ControllerProfileResource,
)
from automation_studio.external_bounded_input import (
    DEFAULT_BOUNDED_MAX_DISPATCHES,
    MAX_BOUNDED_DISPATCHES,
    DEFAULT_BOUNDED_TOTAL_DURATION_MS,
    MAX_BOUNDED_TOTAL_DURATION_MS,
    DEFAULT_BOUNDED_MAX_PRESS_MS,
    MAX_BOUNDED_MAX_PRESS_MS,
    INPUT_EXECUTION_POLICY_RESOURCE_TYPE,
    INPUT_EXECUTION_POLICY_SCHEMA,
    InputExecutionPolicy,
)
from automation_studio.game_control_profile import (
    GAME_CONTROL_PROFILE_RESOURCE_TYPE,
    GAME_CONTROL_PROFILE_SCHEMA,
    GameControlProfile,
    SemanticControlAction,
    default_wasd_game_control_profile,
)
from automation_studio.model_resource_registry import (
    MODEL_RESOURCE_TYPE, OBSERVER_PROFILE_RESOURCE_TYPE,
    ModelResourceContractError, ModelResourceMetadata, ModelResourceRegistry,
)
from automation_studio.behavior_profile import (
    BEHAVIOR_PROFILE_RESOURCE_TYPE,
    DEFAULT_BEHAVIOR_PROFILE,
    BehaviorProfile,
)
from automation_studio.route_profile import (
    ROUTE_PROFILE_RESOURCE_TYPE,
    DEFAULT_ROUTE_PROFILE,
    RouteProfile,
)
from automation_studio.decision_profile_stack import (
    DECISION_PROFILE_STACK_RESOURCE_TYPE,
    DEFAULT_DECISION_PROFILE_STACK,
    DecisionProfileStack,
)
from automation_studio.scene_profile_resources import (
    DEFAULT_EVIDENCE_FUSION_PROFILE,
    DEFAULT_EVIDENCE_RESOLUTION_PROFILE,
    DEFAULT_TEMPORAL_SCENE_PROFILE,
    DEFAULT_SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE,
    EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE,
    EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE,
    TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE,
    SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
    parse_scene_profile_resource,
)

_OBSERVER_PROFILE_SCHEMA_V2 = "unified_perception_profile_v0_2"

from automation_studio.io_transport_resources import (
    CAPTURE_TRANSPORT_RESOURCE_TYPE,
    CAPTURE_TRANSPORT_SCHEMA,
    OUTPUT_TRANSPORT_RESOURCE_TYPE,
    OUTPUT_TRANSPORT_SCHEMA,
    CaptureTransportResource,
    OutputTransportResource,
)
from automation_studio.external_native_input_backend import EXTERNAL_NATIVE_CAPABILITY_BACKEND
from automation_studio.input_backend_registry import (
    InputBackendDescriptorRegistry,
    default_input_backend_descriptor_registry,
)
from automation_studio.supervised_desktop_io import (
    BROAD_DESKTOP_INPUT_ACTIONS,
    SUPERVISED_DESKTOP_ACTUATION_ACTIONS,
    DEFAULT_SUPERVISED_ACTIONS,
    DEFAULT_SUPERVISED_DURATION_MS,
    MAX_SUPERVISED_ACTIONS,
    MAX_SUPERVISED_ACTIONS_PER_SECOND,
    MAX_SUPERVISED_ACTION_BURST,
    MAX_SUPERVISED_DURATION_MS,
    SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
    SUPPORTED_CAPTURE_SCOPES,
    SUPPORTED_COORDINATE_SPACES,
    SupervisedDesktopIOPolicy,
)

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Resource


from automation_studio.weighted_action_pool import POOL_SCHEMA, POOL_TYPE, parse_actions
from automation_studio.minimap_grid_navigation import (
    MINIMAP_GRID_RESOURCE_TYPE,
    MINIMAP_GRID_SCHEMA,
    parse_minimap_grid_profile,
)

FORMAL_RESOURCE_AUTHORING_SCHEMA = "formal_resource_authoring_registry_v0_1"
_MODEL_RESOURCE_FILENAME = "model_resource.blueprint_v2.json"


@dataclass(frozen=True)
class ResourceValidationIssue:
    path: str
    code: str
    message: str

    def as_text(self) -> str:
        prefix = f"{self.path}: " if self.path else ""
        return f"{prefix}{self.message}"


@dataclass(frozen=True)
class ResourceFieldContract:
    path: str
    label: str
    editor_kind: str = "text"
    required: bool = False
    default: Any = None
    options: tuple[str, ...] = ()
    minimum: int | float | None = None
    maximum: int | float | None = None
    reference_type: str = ""
    read_only: bool = False
    advanced: bool = False
    help_text: str = ""


@dataclass(frozen=True)
class FormalResourceTypeDescriptor:
    type_id: str
    label: str
    default_name: str
    identity_key: str
    default_value: Mapping[str, Any]
    fields: tuple[ResourceFieldContract, ...] = ()
    editor_adapter: str = "generic"
    creation_policy: str = "normal"

    @property
    def legacy_compatibility_only(self) -> bool:
        return self.creation_policy == "legacy_compatibility_only"

    def make_default(self, resource_id: str = "") -> dict[str, Any]:
        value = deepcopy(dict(self.default_value))
        if self.identity_key and resource_id:
            value[self.identity_key] = str(resource_id)
        if self.type_id == GAME_CONTROL_PROFILE_RESOURCE_TYPE and resource_id:
            value["display_name"] = value.get("display_name") or str(resource_id)
        return value


@dataclass
class ResourceAuthoringDraft:
    original_resource_id: str
    resource_id: str
    resource_type: str
    name: str
    note: str
    value: dict[str, Any] = field(default_factory=dict)

    def immutable_payload(self) -> dict[str, Any]:
        return {
            "id": str(self.resource_id),
            "resource_type": str(self.resource_type),
            "name": str(self.name),
            "note": str(self.note),
            "value": deepcopy(dict(self.value)),
        }


def _wasd_default() -> dict[str, Any]:
    profile = default_wasd_game_control_profile().to_dict()
    profile["profile_id"] = ""
    profile["display_name"] = ""
    return profile


FORMAL_RESOURCE_TYPE_DESCRIPTORS: tuple[FormalResourceTypeDescriptor, ...] = (
    FormalResourceTypeDescriptor(
        type_id=MODEL_RESOURCE_TYPE,
        label="模型资源",
        default_name="模型资源",
        # This card selects a complete saved model declaration; its outer resource ID anchors the Blueprint.
        identity_key="",
        default_value={},
        editor_adapter="model_resource",
    ),
    FormalResourceTypeDescriptor(
        type_id="scene_entity",
        label="场景单位",
        default_name="新场景单位",
        identity_key="",
        editor_adapter="scene_entity",
        default_value={
            "schema": SCENE_ENTITY_SCHEMA, "entity_id": "", "entity_role": "player",
            "source_kind": "color", "red": 235, "green": 40, "blue": 210,
            "tolerance": 12, "min_pixels": 8, "confidence": 0.95, "multi_instance": True,
            "anchor": "center", "offset_x": 0.0, "offset_y": 0.0, "loss_tolerance_frames": 4,
        },
        fields=(
            ResourceFieldContract("entity_id", "单位 ID", required=True),
            ResourceFieldContract("entity_role", "单位角色", "enum", required=True,
                                  options=SCENE_ENTITY_ROLES),
            ResourceFieldContract("source_kind", "识别来源", "enum", required=True, options=("color", "template", "yolo")),
            ResourceFieldContract("template_image", "PNG 模板", "resource_ref", reference_type="template_image"),
            ResourceFieldContract("template_match_mode", "模板匹配模式", "enum",
                                  default=SCENE_ENTITY_TEMPLATE_MATCH_MODES[0],
                                  options=SCENE_ENTITY_TEMPLATE_MATCH_MODES),
            ResourceFieldContract("yolo_model", "YOLO 模型", "resource_ref", reference_type="yolo_model"),
            ResourceFieldContract("label", "YOLO 类别标签"),
            ResourceFieldContract("confidence", "场景单位阈值（相似度 / 置信度）", "float", default=0.95, minimum=0, maximum=1),
            ResourceFieldContract("red", "红色", "int", default=235, minimum=0, maximum=255),
            ResourceFieldContract("green", "绿色", "int", default=40, minimum=0, maximum=255),
            ResourceFieldContract("blue", "蓝色", "int", default=210, minimum=0, maximum=255),
            ResourceFieldContract("tolerance", "颜色容差", "int", default=12, minimum=0, maximum=255),
            ResourceFieldContract("min_pixels", "最小像素面积", "int", default=8, minimum=1),
            ResourceFieldContract("roi", "可选识别区域", "resource_ref", reference_type="region"),
            ResourceFieldContract("anchor", "定位锚点", "enum", required=True,
                                  options=("center", "bottom_center", "top_center")),
            ResourceFieldContract("offset_x", "水平偏移（像素）", "float", default=0),
            ResourceFieldContract("offset_y", "垂直偏移（像素）", "float", default=0),
            ResourceFieldContract("multi_instance", "识别同类的多个实例", "bool", default=True),
            ResourceFieldContract("loss_tolerance_frames", "遮挡容忍帧数", "int", default=4, minimum=0, maximum=120),
            ResourceFieldContract("activation_scope", "启用作用域（留空为全部）"),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=WINDOW_BINDING_RESOURCE_TYPE,
        label="窗口绑定 window_binding（兼容旧蓝图）",
        default_name="新窗口绑定",
        identity_key="binding_id",
        editor_adapter="window_binding",
        creation_policy="legacy_compatibility_only",
        default_value={
            "schema": WINDOW_BINDING_SCHEMA,
            "binding_id": "",
            "title_match": {"mode": "exact", "value": ""},
            "window_class": "",
            "process_executable": "",
            "selected_window_role": "primary",
            "ambiguity_policy": "fail_closed",
            "resource_revision": "rev-0001",
        },
        fields=(
            ResourceFieldContract("schema", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("binding_id", "绑定 ID", "identity", required=True, read_only=True),
            ResourceFieldContract(
                "title_match.mode",
                "标题匹配方式",
                "enum",
                required=True,
                options=("exact", "contains", "prefix", "suffix"),
                help_text="推荐通过“选择当前窗口”自动填写。",
            ),
            ResourceFieldContract("title_match.value", "窗口标题", "text", required=True),
            ResourceFieldContract("window_class", "窗口类", "text"),
            ResourceFieldContract("process_executable", "进程文件", "text"),
            ResourceFieldContract("selected_window_role", "窗口角色", "text", default="primary"),
            ResourceFieldContract("ambiguity_policy", "歧义处理", "fixed", read_only=True),
            ResourceFieldContract("resource_revision", "资源修订", "fixed", read_only=True, advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=CAPTURE_SOURCE_RESOURCE_TYPE,
        label="截图源 capture_source",
        default_name="新截图源",
        identity_key="source_id",
        editor_adapter="capture_source",
        default_value={
            "schema": CAPTURE_SOURCE_SCHEMA,
            "source_id": "",
            "source_kind": "virtual_desktop",
            "window_binding_id": "",
            "target_role": "",
            "coordinate_space": "screen",
            "roi": {
                "unit": "normalized",
                "x": 0.0,
                "y": 0.0,
                "width": 1.0,
                "height": 1.0,
            },
            "resource_revision": "rev-0001",
        },
        fields=(
            ResourceFieldContract("schema", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("source_id", "截图源 ID", "identity", required=True, read_only=True),
            ResourceFieldContract(
                "source_kind",
                "捕获对象",
                "enum",
                required=True,
                options=("virtual_desktop", "window_client", "display"),
                help_text=(
                    "virtual_desktop=虚拟桌面；display=指定显示器；window_client=当前 Product Window Target 的窗口客户区。"
                    "窗口已经绑定并不会自动改变这个 Saved Blueprint 选择。"
                ),
            ),
            ResourceFieldContract("monitor_index", "显示器编号", "int", minimum=1,
                                  help_text="仅 display 使用，从 1 开始。"),
            ResourceFieldContract(
                "target_role",
                "产品窗口目标",
                "enum",
                options=("", "primary"),
                help_text=(
                    "window_client 新产品路径使用 primary；运行时由 Product Window Target authority 解析当前窗口。"
                    "不会把 HWND/PID 写入 Blueprint。"
                ),
            ),
            ResourceFieldContract(
                "window_binding_id",
                "兼容 WindowBinding",
                "resource_ref",
                reference_type=WINDOW_BINDING_RESOURCE_TYPE,
                advanced=True,
                help_text="仅旧 Blueprint 兼容；新 authoring 请使用 target_role=primary。",
            ),
            ResourceFieldContract(
                "coordinate_space",
                "坐标空间",
                "enum",
                required=True,
                options=("screen", "window_client"),
                read_only=True,
            ),
            ResourceFieldContract("roi.unit", "ROI 单位", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("roi.x", "ROI X", "float", required=True, minimum=0.0, maximum=1.0),
            ResourceFieldContract("roi.y", "ROI Y", "float", required=True, minimum=0.0, maximum=1.0),
            ResourceFieldContract("roi.width", "ROI 宽度", "float", required=True, minimum=0.0001, maximum=1.0),
            ResourceFieldContract("roi.height", "ROI 高度", "float", required=True, minimum=0.0001, maximum=1.0),
            ResourceFieldContract("resource_revision", "资源修订", "fixed", read_only=True, advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=CAPTURE_TRANSPORT_RESOURCE_TYPE,
        label="截图传输 capture_transport",
        editor_adapter="capture_transport",
        default_name="新截图传输",
        identity_key="transport_id",
        default_value={
            "schema": CAPTURE_TRANSPORT_SCHEMA,
            "transport_id": "",
            "provider_id": "mss_virtual_desktop",
            "enabled": True,
            "allow_real_capture": True,
            "fallback_policy": "none",
            "settings": {},
            "resource_revision": "rev-0001",
        },
        fields=(
            ResourceFieldContract("schema", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("transport_id", "传输 ID", "identity", required=True, read_only=True),
            ResourceFieldContract(
                "provider_id",
                "截图后端",
                "enum",
                required=True,
                options=("mss_virtual_desktop", "native_dxgi_gpu_surface", "mss_window_client", "wgc_window", "native_wgc_gpu_surface"),
            ),
            ResourceFieldContract("enabled", "启用", "bool", read_only=True),
            ResourceFieldContract("allow_real_capture", "允许真实截图", "bool", read_only=True),
            ResourceFieldContract("fallback_policy", "回退策略", "fixed", read_only=True),
            ResourceFieldContract("settings", "高级后端设置", "json", advanced=True),
            ResourceFieldContract("resource_revision", "资源修订", "fixed", read_only=True, advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=OUTPUT_TRANSPORT_RESOURCE_TYPE,
        label="输出传输 output_transport",
        default_name="新输出传输",
        identity_key="transport_id",
        editor_adapter="output_transport",
        default_value={
            "schema": OUTPUT_TRANSPORT_SCHEMA,
            "transport_id": "",
            "backend_id": "foreground_pyautogui",
            "enabled": True,
            "fallback_policy": "none",
            "settings": {},
            "resource_revision": "rev-0001",
        },
        fields=(
            ResourceFieldContract("schema", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("transport_id", "传输 ID", "identity", required=True, read_only=True),
            ResourceFieldContract(
                "backend_id",
                "输入后端",
                "enum",
                required=True,
                options=default_input_backend_descriptor_registry().ids(),
            ),
            ResourceFieldContract("enabled", "启用", "bool", read_only=True),
            ResourceFieldContract("fallback_policy", "回退策略", "fixed", read_only=True),
            ResourceFieldContract("settings", "高级后端设置", "json", advanced=True),
            ResourceFieldContract("resource_revision", "资源修订", "fixed", read_only=True, advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=INPUT_EXECUTION_POLICY_RESOURCE_TYPE,
        label="输入执行策略 input_execution_policy",
        default_name="新输入执行策略",
        identity_key="policy_id",
        default_value={
            "schema": INPUT_EXECUTION_POLICY_SCHEMA,
            "policy_id": "",
            "window_binding_id": "",
            "target_role": "primary",
            "allowed_actions": ["interact"],
            "max_dispatches": DEFAULT_BOUNDED_MAX_DISPATCHES,
            "max_total_duration_ms": DEFAULT_BOUNDED_TOTAL_DURATION_MS,
            "max_press_ms": DEFAULT_BOUNDED_MAX_PRESS_MS,
            "resource_revision": "rev-0001",
        },
        fields=(
            ResourceFieldContract("schema", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("policy_id", "策略 ID", "identity", required=True, read_only=True),
            ResourceFieldContract(
                "window_binding_id",
                "窗口绑定（兼容旧蓝图）",
                "resource_ref",
                required=False,
                reference_type=WINDOW_BINDING_RESOURCE_TYPE,
                help_text="仅用于兼容/显式迁移旧蓝图；新建产品策略使用 target_role。",
                advanced=True,
            ),
            ResourceFieldContract(
                "target_role",
                "产品窗口目标角色",
                "enum",
                required=False,
                options=("", "primary"),
                help_text="由 Product Window Target Authority 解析当前实例；不授予输入权限。",
            ),
            ResourceFieldContract("allowed_actions", "允许的语义动作", "action_id_set", required=True,
                help_text="逗号分隔，必须与 GameControlProfile 的动作绑定一致；此处仅声明许可范围，不自动授权真实输入。"),
            ResourceFieldContract(
                "max_dispatches",
                "最大派发次数",
                "int",
                minimum=1,
                maximum=MAX_BOUNDED_DISPATCHES,
                help_text="会话级实控许可下的有限派发预算；不再限定为一次。",
            ),
            ResourceFieldContract("max_total_duration_ms", "最长总时长 (ms)", "int", minimum=100, maximum=MAX_BOUNDED_TOTAL_DURATION_MS),
            ResourceFieldContract("max_press_ms", "最长按压 (ms)", "int", minimum=1, maximum=MAX_BOUNDED_MAX_PRESS_MS),
            ResourceFieldContract("resource_revision", "资源修订", "fixed", read_only=True, advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
        label="监督式桌面 I/O 策略 supervised_desktop_io_policy",
        default_name="新监督式桌面 I/O 策略",
        identity_key="policy_id",
        default_value={
            "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
            "policy_id": "",
            "mode": SUPERVISED_DESKTOP_REAL_MODE,
            "capture_scope": "virtual_desktop",
            "window_binding_id": "",
            "monitor_index": 0,
            "allowed_actions": ["mouse_move", "mouse_click"],
            "allowed_coordinate_spaces": ["screen"],
            "max_actions": DEFAULT_SUPERVISED_ACTIONS,
            "max_total_duration_ms": DEFAULT_SUPERVISED_DURATION_MS,
            "max_actions_per_second": 64,
            "max_action_burst": 64,
            "max_target_age_ms": 2500,
            "require_fresh_action_target": True,
            "require_operator_presence": False,
            "require_emergency_stop": False,
            "allow_human_takeover": True,
            "resource_revision": "rev-0001",
        },
        fields=(
            ResourceFieldContract("schema", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("policy_id", "策略 ID", "identity", required=True, read_only=True),
            ResourceFieldContract("mode", "模式", "fixed", read_only=True),
            ResourceFieldContract("capture_scope", "截图范围", "enum", options=tuple(sorted(SUPPORTED_CAPTURE_SCOPES))),
            ResourceFieldContract(
                "window_binding_id",
                "窗口绑定",
                "resource_ref",
                reference_type=WINDOW_BINDING_RESOURCE_TYPE,
                help_text="窗口/ROI 范围或 bound_foreground 后端时必填。",
            ),
            ResourceFieldContract("monitor_index", "显示器序号", "int", minimum=0, maximum=64),
            ResourceFieldContract("allowed_actions", "允许的原子动作", "enum_set", required=True, options=tuple(sorted(SUPERVISED_DESKTOP_ACTUATION_ACTIONS))),
            ResourceFieldContract("allowed_coordinate_spaces", "允许的坐标空间", "enum_set", required=True, options=tuple(sorted(SUPPORTED_COORDINATE_SPACES))),
            ResourceFieldContract("max_actions", "最大动作数", "int", minimum=1, maximum=MAX_SUPERVISED_ACTIONS),
            ResourceFieldContract("max_total_duration_ms", "最长总时长 (ms)", "int", minimum=100, maximum=MAX_SUPERVISED_DURATION_MS),
            ResourceFieldContract(
                "max_actions_per_second",
                "每秒最大动作数",
                "int",
                minimum=1,
                maximum=MAX_SUPERVISED_ACTIONS_PER_SECOND,
                help_text="通用监督输入速率上限；适用于键盘、鼠标与混合动作。",
            ),
            ResourceFieldContract(
                "max_action_burst",
                "最大突发动作数",
                "int",
                minimum=1,
                maximum=MAX_SUPERVISED_ACTION_BURST,
                help_text="令牌桶容量；允许短时 move+click 等原子组合，但不取消持续速率约束。",
            ),
            ResourceFieldContract("max_target_age_ms", "目标最大年龄 (ms)", "int", minimum=1, maximum=10000),
            ResourceFieldContract("require_fresh_action_target", "要求新鲜目标", "bool"),
            ResourceFieldContract(
                "require_operator_presence",
                "旧版：要求操作者在场",
                "bool",
                advanced=True,
                help_text="兼容字段；DA0 后不再作为本机实控授权门阀。",
            ),
            ResourceFieldContract(
                "require_emergency_stop",
                "旧版：要求紧急停止已武装",
                "bool",
                advanced=True,
                help_text="兼容字段；Stop/Cancel 与终态释放仍有效，但本字段不再是运行许可。",
            ),
            ResourceFieldContract(
                "allow_human_takeover",
                "旧版：允许人工接管",
                "bool",
                advanced=True,
                help_text="兼容字段；显式 takeover callback 仍可中止运行，但本字段不再是运行许可。",
            ),
            ResourceFieldContract("resource_revision", "资源修订", "fixed", read_only=True, advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=OBSERVER_PROFILE_RESOURCE_TYPE,
        label="观察器配置 observer_profile",
        default_name="新观察器配置",
        identity_key="profile_id",
        editor_adapter="observer_profile",
        default_value={
            "schema_version": _OBSERVER_PROFILE_SCHEMA_V2,
            "profile_id": "",
            "source_id": "visual_observer",
            "coordinate_space": "window_client",
            "frame_max_age_ms": 1000,
            "event_ttl_ms": 1000,
            "state_ttl_ms": 1000,
            "target_loss_tolerance_frames": 0,
            "minimum_confidence": 0.35,
            "observation_mode": "observer_scene",
            "observer_evaluation_mode": "all",
            "observers": [
                {
                    "observer_id": "target_color",
                    "observer_type": "rgb_color_region",
                    "enabled": True,
                    "params": {
                        "target_rgb": [75, 219, 106],
                        "tolerance": 10,
                        "min_pixels": 64,
                        "multi_instance": False,
                        "component_connectivity": 8,
                        "component_min_pixels": 64,
                        "component_max_instances": 64,
                        "component_density_threshold": 0.65,
                        "component_max_queries": 96,
                        "component_max_depth": 10,
                        "component_merge_gap_px": 1,
                    },
                    "output": {
                        "kind": "entity_position",
                        "entity_role": "target",
                        "entity_id": "visual_target",
                    },
                }
            ],
            "diagnostics": {},
            "capture_backend": {},
            "scope": {},
            "model_binding": {},
        },
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("profile_id", "配置 ID", "identity", required=True, read_only=True),
            ResourceFieldContract("source_id", "场景源 ID", "text", required=True),
            ResourceFieldContract(
                "coordinate_space",
                "坐标空间",
                "enum",
                required=True,
                options=("window_client", "screen", "capture", "toy_window_content", "world"),
            ),
            ResourceFieldContract("frame_max_age_ms", "帧最大年龄 (ms)", "int", minimum=1, maximum=10000),
            ResourceFieldContract("event_ttl_ms", "事件 TTL (ms)", "int", minimum=1, maximum=10000),
            ResourceFieldContract("state_ttl_ms", "状态 TTL (ms)", "int", minimum=1, maximum=10000),
            ResourceFieldContract("target_loss_tolerance_frames", "目标丢失容忍帧", "int", minimum=0, maximum=120),
            ResourceFieldContract("minimum_confidence", "最低置信度", "float", minimum=0.0, maximum=1.0),
            ResourceFieldContract("observers", "观察器", "observer_profile_table", required=True),
            ResourceFieldContract("coordinate_reference", "World position reference", "json", advanced=True),
            ResourceFieldContract("observation_coordinate_space", "Capture pixel space", "text", advanced=True),
            ResourceFieldContract("diagnostics", "诊断设置", "json", advanced=True),
            ResourceFieldContract("capture_backend", "旧内联截图后端", "json", advanced=True),
            ResourceFieldContract("scope", "模型作用域", "json", advanced=True),
            ResourceFieldContract("model_binding", "模型绑定", "json", advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE,
        label="证据解析配置 evidence_resolution_profile",
        default_name="新证据解析配置",
        identity_key="profile_id",
        default_value=DEFAULT_EVIDENCE_RESOLUTION_PROFILE,
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("profile_id", "配置 ID", "identity", required=True, read_only=True),
            ResourceFieldContract(
                "required_coordinate_space",
                "要求坐标空间",
                "enum",
                required=True,
                options=("window_client", "screen", "capture", "toy_window_content", "world"),
            ),
            ResourceFieldContract("max_evidence_age_ms", "证据最大年龄 (ms)", "int", minimum=1, maximum=10000),
            ResourceFieldContract("minimum_confidence", "最低置信度", "float", minimum=0.0, maximum=1.0),
            ResourceFieldContract("low_confidence_status", "低置信度处理", "enum", options=("held", "rejected")),
            ResourceFieldContract("required_scope", "要求作用域", "text", required=True),
            ResourceFieldContract("required_source_type", "要求来源类型", "text", required=True),
            ResourceFieldContract("require_frame_match", "要求帧一致", "bool"),
            ResourceFieldContract("required_coordinate_reference", "Required world reference", "json", advanced=True),
            ResourceFieldContract("require_generation_match", "要求代际一致", "bool"),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE,
        label="证据融合配置 evidence_fusion_profile",
        default_name="新证据融合配置",
        identity_key="profile_id",
        default_value=DEFAULT_EVIDENCE_FUSION_PROFILE,
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("profile_id", "配置 ID", "identity", required=True, read_only=True),
            ResourceFieldContract("default_priority", "默认优先级", "int", minimum=-10000, maximum=10000),
            ResourceFieldContract("position_merge_distance_px", "位置合并距离 (px)", "float", minimum=0.0, maximum=10000.0),
            ResourceFieldContract("position_conflict_mode", "位置冲突处理", "enum", options=("held", "rejected", "priority_winner")),
            ResourceFieldContract("scalar_merge_tolerance", "标量合并容差", "float", minimum=0.0, maximum=1.0),
            ResourceFieldContract("scalar_conflict_mode", "标量冲突处理", "enum", options=("held", "rejected", "priority_winner")),
            ResourceFieldContract("presence_conflict_mode", "存在性冲突处理", "enum", options=("held", "rejected", "priority_winner")),
            ResourceFieldContract("observer_id_priorities", "观察器优先级", "json", advanced=True),
            ResourceFieldContract("observer_type_priorities", "观察器类型优先级", "json", advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE,
        label="时序场景配置 temporal_scene_profile",
        default_name="新时序场景配置",
        identity_key="",
        default_value=DEFAULT_TEMPORAL_SCENE_PROFILE,
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("enabled", "启用时序跟踪", "bool"),
            ResourceFieldContract("association_distance_px", "关联距离 (px)", "float", minimum=0.0, maximum=10000.0),
            ResourceFieldContract("replacement_distance_px", "替换距离 (px)", "float", minimum=0.0, maximum=10000.0),
            ResourceFieldContract("loss_tolerance_frames", "丢失容忍帧", "int", minimum=0, maximum=120),
            ResourceFieldContract("max_retained_age_ms", "最大保留年龄 (ms)", "int", minimum=0, maximum=120000),
            ResourceFieldContract("allow_spatial_reassociation", "允许空间重关联", "bool"),
            ResourceFieldContract("reset_on_source_identity_change", "来源变化时重置", "bool", read_only=True),
            ResourceFieldContract("selection_policy", "选择策略", "fixed", read_only=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
        label="场景上下文分类配置 scene_context_classifier_profile",
        default_name="新场景上下文分类配置",
        identity_key="profile_id",
        default_value=DEFAULT_SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE,
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("profile_id", "配置 ID", "identity", required=True, read_only=True),
            ResourceFieldContract("rules", "分类规则", "json_list", required=True),
            ResourceFieldContract("confirmation_frames", "确认帧数", "int", minimum=1, maximum=120),
            ResourceFieldContract("max_context_age_ms", "上下文最大年龄 (ms)", "int", minimum=1, maximum=120000),
            ResourceFieldContract("reset_on_source_identity_change", "来源变化时重置", "bool", read_only=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=BEHAVIOR_PROFILE_RESOURCE_TYPE,
        label="行为配置 behavior_profile",
        default_name="新行为配置",
        identity_key="profile_id",
        default_value=DEFAULT_BEHAVIOR_PROFILE,
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("profile_id", "配置 ID", "identity", required=True, read_only=True),
            ResourceFieldContract("display_name", "显示名称", "text"),
            ResourceFieldContract("scope", "适用范围", "json", advanced=True),
            ResourceFieldContract("default_candidate_ttl_ms", "默认候选有效期 (ms)", "int", minimum=1, maximum=120000),
            ResourceFieldContract("candidate_rules", "候选规则", "json_list", required=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=ROUTE_PROFILE_RESOURCE_TYPE,
        label="路线配置 route_profile",
        default_name="新路线配置",
        identity_key="profile_id",
        default_value=DEFAULT_ROUTE_PROFILE,
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("profile_id", "配置 ID", "identity", required=True, read_only=True),
            ResourceFieldContract("display_name", "显示名称", "text"),
            ResourceFieldContract("scope", "适用范围", "json", advanced=True),
            ResourceFieldContract("coordinate_space", "坐标空间", "text", required=True),
            ResourceFieldContract("default_candidate_ttl_ms", "默认候选有效期 (ms)", "int", minimum=1, maximum=120000),
            ResourceFieldContract("routes", "路线 / waypoint path", "json_list", required=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=DECISION_PROFILE_STACK_RESOURCE_TYPE,
        label="上下文决策配置栈 decision_profile_stack",
        default_name="新上下文决策配置栈",
        identity_key="stack_id",
        default_value=DEFAULT_DECISION_PROFILE_STACK,
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("stack_id", "配置栈 ID", "identity", required=True, read_only=True),
            ResourceFieldContract("display_name", "显示名称", "text"),
            ResourceFieldContract("scope", "配置栈适用范围", "json", advanced=True),
            ResourceFieldContract("selection_mode", "选择模式", "fixed", read_only=True),
            ResourceFieldContract("profile_bindings", "Behavior/Route 配置绑定", "json_list", required=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=POOL_TYPE,
        label="加权动作池",
        default_name="新动作池",
        identity_key="",
        default_value={"schema_version": POOL_SCHEMA, "actions": []},
        fields=(ResourceFieldContract("actions", "动作", "weighted_action_table"),),
    ),
    FormalResourceTypeDescriptor(
        type_id=MINIMAP_GRID_RESOURCE_TYPE,
        label="小地图网格路由配置 minimap_grid_profile",
        default_name="新小地图网格配置",
        identity_key="",
        default_value={
            "schema_version": MINIMAP_GRID_SCHEMA,
            "rows": 3,
            "cols": 3,
            "roi": {"x": 0.75, "y": 0.0, "width": 0.25, "height": 0.25, "unit": "normalized", "coordinate_space": "window_client"},
            "cell_inset_ratio": 0.15,
            "player_markers": [{"color": "#00E5FF", "tolerance": 24, "min_ratio": 0.05}],
            "target_markers": [{"color": "#FF3B30", "tolerance": 24, "min_ratio": 0.05}],
            "room_markers": [],
            "goal_mode": "target_marker",
            "door_targets_by_direction": {},
            "door_target_max_age_ms": 2500,
        },
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("rows", "网格行数", "int", required=True, minimum=1, maximum=16),
            ResourceFieldContract("cols", "网格列数", "int", required=True, minimum=1, maximum=16),
            ResourceFieldContract("roi", "小地图区域 ROI", "json", required=True),
            ResourceFieldContract("cell_inset_ratio", "格内缩采样比例", "float", default=0.15,
                                  minimum=0.0, maximum=0.4499),
            ResourceFieldContract("player_markers", "玩家格子颜色标记", "json_list", required=True),
            ResourceFieldContract("target_markers", "目标/Boss格子颜色标记", "json_list"),
            ResourceFieldContract("waypoint_markers", "途经格子颜色标记", "json_list"),
            ResourceFieldContract("visit_waypoint_markers_first", "优先访问未到过的途经格", "bool", default=False),
            ResourceFieldContract("room_markers", "房间格子颜色标记", "json_list"),
            ResourceFieldContract("goal_mode", "目标模式", "enum", default="target_marker",
                                  options=("target_marker", "explore_unvisited", "fixed_cell")),
            ResourceFieldContract("fallback_explore_unvisited", "目标缺失或不可达时探索未访问房间", "bool", default=False),
            ResourceFieldContract("fixed_target_cell", "固定目标格 [行, 列]（从 0 开始）", "json", advanced=True),
            ResourceFieldContract("door_targets_by_direction", "方向门锚点坐标", "json"),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=GAME_CONTROL_PROFILE_RESOURCE_TYPE,
        label="游戏控制配置 game_control_profile",
        default_name="新游戏控制配置",
        identity_key="profile_id",
        editor_adapter="game_control",
        default_value=_wasd_default(),
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("profile_id", "配置 ID", "identity", required=True, read_only=True),
            ResourceFieldContract("display_name", "显示名称", "text"),
            ResourceFieldContract("bindings", "按键映射", "game_control_table", required=True),
            ResourceFieldContract("world_movement", "World axes to semantic movement", "json", advanced=True),
        ),
    ),
    FormalResourceTypeDescriptor(
        type_id=CONTROLLER_PROFILE_RESOURCE_TYPE,
        label="控制器配置 controller_profile",
        default_name="新控制器配置",
        identity_key="profile_id",
        default_value={
            "schema_version": "controller_profile_resource_v0_1",
            "profile_id": "",
            "controller_kind": BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND,
            "executor_ref": BOUNDED_VERIFIED_ACTION_EXECUTOR_REF,
            "enabled": True,
            "max_attempts": 1,
            "max_duration_ms": 5000,
            "required_newer_scene": True,
            "verification": {"path": "ui.expected_state", "operator": "eq", "expected": True},
        },
        fields=(
            ResourceFieldContract("schema_version", "Schema", "fixed", read_only=True, advanced=True),
            ResourceFieldContract("profile_id", "配置 ID", "identity", required=True, read_only=True),
            ResourceFieldContract(
                "controller_kind",
                "控制器类型",
                "enum_open",
                required=True,
                options=(BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND, CONTINUOUS_MOVE_TO_CONTROLLER_KIND),
            ),
            ResourceFieldContract(
                "executor_ref",
                "执行器引用",
                "enum_open",
                required=True,
                options=(BOUNDED_VERIFIED_ACTION_EXECUTOR_REF, CONTINUOUS_MOVE_TO_EXECUTOR_REF),
            ),
            ResourceFieldContract("enabled", "启用", "bool"),
            ResourceFieldContract("max_attempts", "最大尝试次数", "int", minimum=1, maximum=16),
            ResourceFieldContract("max_duration_ms", "最长时长 (ms)", "int", minimum=1, maximum=120000),
            ResourceFieldContract("required_newer_scene", "要求更新后的 SceneState", "bool"),
            ResourceFieldContract("verification.path", "验证路径", "text"),
            ResourceFieldContract(
                "verification.operator",
                "验证操作符",
                "enum",
                options=("eq", "ne", "changed", "truthy", "falsy", "gt", "gte", "lt", "lte"),
            ),
            ResourceFieldContract("verification.expected", "预期值", "json_scalar"),
        ),
    ),
)

FORMAL_RESOURCE_DESCRIPTOR_BY_TYPE = {item.type_id: item for item in FORMAL_RESOURCE_TYPE_DESCRIPTORS}
FORMAL_RESOURCE_TYPE_IDS = tuple(FORMAL_RESOURCE_DESCRIPTOR_BY_TYPE)
IDENTITY_KEY_BY_TYPE = {item.type_id: item.identity_key for item in FORMAL_RESOURCE_TYPE_DESCRIPTORS}
REFERENCE_PATHS_BY_TYPE = {
    INPUT_EXECUTION_POLICY_RESOURCE_TYPE: {"window_binding_id": WINDOW_BINDING_RESOURCE_TYPE},
    SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE: {"window_binding_id": WINDOW_BINDING_RESOURCE_TYPE},
}


def descriptor_for_resource_type(
    resource_type: str,
    *,
    input_backend_registry: InputBackendDescriptorRegistry | None = None,
) -> FormalResourceTypeDescriptor | None:
    """Return one authoring descriptor, projecting backend choices from one registry."""

    type_id = str(resource_type or "").strip()
    descriptor = FORMAL_RESOURCE_DESCRIPTOR_BY_TYPE.get(type_id)
    if descriptor is None or type_id != OUTPUT_TRANSPORT_RESOURCE_TYPE:
        return descriptor
    registry = (
        input_backend_registry
        if input_backend_registry is not None
        else default_input_backend_descriptor_registry()
    )
    fields = tuple(
        replace(field_contract, options=registry.ids())
        if field_contract.path == "backend_id"
        else field_contract
        for field_contract in descriptor.fields
    )
    return replace(descriptor, fields=fields)


def default_formal_resource_value(resource_type: str, resource_id: str = "") -> dict[str, Any] | None:
    descriptor = descriptor_for_resource_type(resource_type)
    return descriptor.make_default(resource_id) if descriptor else None


def get_path(value: Mapping[str, Any], path: str, default: Any = None) -> Any:
    current: Any = value
    for part in [piece for piece in str(path or "").split(".") if piece]:
        if not isinstance(current, Mapping) or part not in current:
            return default
        current = current[part]
    return current


def set_path(value: dict[str, Any], path: str, item: Any) -> None:
    parts = [piece for piece in str(path or "").split(".") if piece]
    if not parts:
        return
    current = value
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = item


def initialize_resource_identity(
    resource_type: str,
    resource_id: str,
    value: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Initialize a missing formal identity without rewriting an existing one.

    ``BlueprintV2Resource.id`` is the authoring record identity.  Formal
    resource payloads also carry a domain identity such as ``binding_id`` or
    ``policy_id``.  New resources commonly start with both values equal, but
    historical and imported product resources are allowed to keep a stable
    domain identity that differs from the outer record ID.

    This helper is therefore creation/defaulting only: it fills a missing
    identity, and never treats ``value.identity == resource.id`` as a permanent
    invariant.
    """

    copied = deepcopy(dict(value or {}))
    identity_key = IDENTITY_KEY_BY_TYPE.get(str(resource_type or "").strip(), "")
    if identity_key and not str(copied.get(identity_key, "") or "").strip():
        copied[identity_key] = str(resource_id or "").strip()
    if resource_type == GAME_CONTROL_PROFILE_RESOURCE_TYPE and not str(copied.get("display_name", "") or "").strip():
        copied["display_name"] = str(resource_id or "").strip()
    return copied


def synchronize_resource_identity(
    resource_type: str,
    resource_id: str,
    value: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Backward-compatible alias for creation-time identity initialization.

    The old implementation unconditionally overwrote an existing domain
    identity.  Keep the public name for downstream callers, but make the
    operation preservation-safe.
    """

    return initialize_resource_identity(resource_type, resource_id, value)


def formal_resource_identity(resource_type: str, value: Mapping[str, Any] | None) -> tuple[str, str]:
    """Return ``(identity_key, normalized_identity)`` for one formal payload."""

    identity_key = IDENTITY_KEY_BY_TYPE.get(str(resource_type or "").strip(), "")
    if not identity_key or not isinstance(value, Mapping):
        return identity_key, ""
    return identity_key, str(value.get(identity_key, "") or "").strip()


def validate_formal_resource_identity_stability(
    resource_type: str,
    original_value: Mapping[str, Any] | None,
    candidate_value: Mapping[str, Any] | None,
) -> list[ResourceValidationIssue]:
    """Reject implicit domain-identity changes while editing a saved resource.

    Identity migration is a separate, typed, project-level transaction.  The
    normal guided editor and its raw JSON projection are intentionally not such
    a migration surface.
    """

    identity_key, original_identity = formal_resource_identity(resource_type, original_value)
    if not identity_key or not original_identity:
        return []
    _candidate_key, candidate_identity = formal_resource_identity(resource_type, candidate_value)
    if candidate_identity == original_identity:
        return []
    return [
        _field_issue(
            identity_key,
            "FORMAL_RESOURCE_IDENTITY_CHANGE_NOT_ALLOWED",
            f"正式身份必须保持为 {original_identity}；普通编辑不能改写 {identity_key}",
        )
    ]


def _resource_index(resources: Sequence["BlueprintV2Resource"] | None) -> dict[str, "BlueprintV2Resource"]:
    """Index both persisted resource IDs and formal internal identities.

    Historical product resources sometimes use a stable binding_id/policy_id
    that differs from the BlueprintV2Resource.id.  Authoring must preserve that
    compatible contract while new guided resources keep both identities synced.
    """

    result: dict[str, "BlueprintV2Resource"] = {}
    for item in resources or ():
        result[str(item.id)] = item
        identity_key = IDENTITY_KEY_BY_TYPE.get(str(item.resource_type), "")
        value = item.value if isinstance(item.value, Mapping) else {}
        if identity_key:
            identity = str(value.get(identity_key, "") or "").strip()
            if identity:
                result.setdefault(identity, item)
    return result


def _field_issue(path: str, code: str, message: str) -> ResourceValidationIssue:
    return ResourceValidationIssue(path=path, code=code, message=message)


def _validate_field_contracts(
    descriptor: FormalResourceTypeDescriptor,
    value: Mapping[str, Any],
    resources: Sequence["BlueprintV2Resource"] | None,
) -> list[ResourceValidationIssue]:
    issues: list[ResourceValidationIssue] = []
    by_id = _resource_index(resources)
    for contract in descriptor.fields:
        actual = get_path(value, contract.path, None)
        if contract.required and (actual is None or actual == "" or actual == []):
            issues.append(_field_issue(contract.path, "RESOURCE_FIELD_REQUIRED", f"{contract.label}不能为空"))
            continue
        if actual is None:
            continue
        if contract.editor_kind in {"enum", "fixed"} and contract.options and str(actual) not in contract.options:
            issues.append(
                _field_issue(
                    contract.path,
                    "RESOURCE_FIELD_ENUM_INVALID",
                    f"{contract.label}必须是：{', '.join(contract.options)}",
                )
            )
        if contract.editor_kind == "bool" and not isinstance(actual, bool):
            issues.append(_field_issue(contract.path, "RESOURCE_FIELD_BOOLEAN_REQUIRED", f"{contract.label}必须是 true/false"))
        if contract.editor_kind == "enum_set":
            if not isinstance(actual, (list, tuple, set)):
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_LIST_REQUIRED", f"{contract.label}必须是列表"))
            else:
                unknown = sorted({str(item) for item in actual} - set(contract.options))
                if unknown:
                    issues.append(
                        _field_issue(
                            contract.path,
                            "RESOURCE_FIELD_ENUM_SET_INVALID",
                            f"{contract.label}包含不支持的值：{', '.join(unknown)}",
                        )
                    )
        if contract.editor_kind == "action_id_set":
            if not isinstance(actual, (list, tuple)):
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_LIST_REQUIRED", f"{contract.label}必须是列表"))
            else:
                for action_id in actual:
                    try:
                        SemanticControlAction.parse(action_id)
                    except ValueError:
                        issues.append(_field_issue(contract.path, "RESOURCE_ACTION_ID_INVALID", f"不支持的语义动作：{action_id}"))
        if contract.editor_kind == "json" and not isinstance(actual, Mapping):
            issues.append(_field_issue(contract.path, "RESOURCE_FIELD_OBJECT_REQUIRED", f"{contract.label}必须是 JSON 对象"))
        if contract.editor_kind == "json_list" and not isinstance(actual, list):
            issues.append(_field_issue(contract.path, "RESOURCE_FIELD_LIST_REQUIRED", f"{contract.label}必须是 JSON 列表"))
        if contract.editor_kind == "game_control_table" and not isinstance(actual, list):
            issues.append(_field_issue(contract.path, "RESOURCE_FIELD_LIST_REQUIRED", f"{contract.label}必须是列表"))
        if contract.editor_kind == "int":
            if isinstance(actual, bool):
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_INTEGER_REQUIRED", f"{contract.label}必须是整数"))
                continue
            try:
                number = int(actual)
            except (TypeError, ValueError):
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_INTEGER_REQUIRED", f"{contract.label}必须是整数"))
                continue
            if contract.minimum is not None and number < contract.minimum:
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_RANGE", f"{contract.label}不能小于 {contract.minimum}"))
            if contract.maximum is not None and number > contract.maximum:
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_RANGE", f"{contract.label}不能大于 {contract.maximum}"))
        if contract.editor_kind == "float":
            if isinstance(actual, bool):
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_FLOAT_REQUIRED", f"{contract.label}必须是数值"))
                continue
            try:
                number = float(actual)
            except (TypeError, ValueError):
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_FLOAT_REQUIRED", f"{contract.label}必须是数值"))
                continue
            if contract.minimum is not None and number < float(contract.minimum):
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_RANGE", f"{contract.label}不能小于 {contract.minimum}"))
            if contract.maximum is not None and number > float(contract.maximum):
                issues.append(_field_issue(contract.path, "RESOURCE_FIELD_RANGE", f"{contract.label}不能大于 {contract.maximum}"))
        if contract.editor_kind == "observer_profile_table" and not isinstance(actual, list):
            issues.append(_field_issue(contract.path, "RESOURCE_FIELD_LIST_REQUIRED", f"{contract.label}必须是列表"))
        if contract.editor_kind == "resource_ref" and str(actual or "").strip():
            target = by_id.get(str(actual))
            if target is None:
                issues.append(_field_issue(contract.path, "RESOURCE_REFERENCE_NOT_FOUND", f"引用资源不存在：{actual}"))
            elif contract.reference_type and target.resource_type != contract.reference_type:
                issues.append(
                    _field_issue(
                        contract.path,
                        "RESOURCE_REFERENCE_TYPE_MISMATCH",
                        f"必须引用 {contract.reference_type}，实际为 {target.resource_type}",
                    )
                )
            elif target is not None and descriptor_for_resource_type(str(target.resource_type)) is not None:
                target_issues = validate_formal_resource_candidate(
                    str(target.resource_type),
                    str(target.id),
                    target.value if isinstance(target.value, Mapping) else {},
                    resources,
                )
                if target_issues:
                    issues.append(
                        _field_issue(
                            contract.path,
                            "RESOURCE_REFERENCE_TARGET_INVALID",
                            f"引用资源 {target.id} 尚未配置完成：{target_issues[0].as_text()}",
                        )
                    )
    return issues


def validate_formal_resource_candidate(
    resource_type: str,
    resource_id: str,
    value: Mapping[str, Any] | None,
    resources: Sequence["BlueprintV2Resource"] | None = None,
) -> list[ResourceValidationIssue]:
    """Validate one saved resource candidate before model mutation.

    Unknown future types are intentionally accepted here and remain raw/lossless.
    Their own future validators may be introduced without older Qt rewriting them.
    """

    resource_type = str(resource_type or "").strip()
    if (
        resource_type == CAPTURE_SOURCE_RESOURCE_TYPE
        and isinstance(value, Mapping)
        and "schema" not in value
        and "source_type" in value
    ):
        # Historical Qt capture_source used source_type/region_space and is kept
        # load-only compatible.  Product authoring uses capture_source_resource_v0_1.
        return []
    descriptor = descriptor_for_resource_type(resource_type)
    if descriptor is None:
        return []
    if not isinstance(value, Mapping):
        return [_field_issue("value", "RESOURCE_VALUE_OBJECT_REQUIRED", "资源 value 必须是 JSON 对象")]

    # Validation must be observational.  Do not normalize or rewrite the
    # candidate before checking it, otherwise a missing/changed formal identity
    # can be hidden by the validator itself.
    candidate = deepcopy(dict(value))
    issues = _validate_field_contracts(descriptor, candidate, resources)

    # Conditional constraints that generic field metadata cannot express alone.
    if resource_type == CAPTURE_SOURCE_RESOURCE_TYPE:
        source_kind = str(candidate.get("source_kind", "") or "").strip()
        binding_id = str(candidate.get("window_binding_id", "") or "").strip()
        target_role = str(candidate.get("target_role", "") or "").strip()
        coordinate_space = str(candidate.get("coordinate_space", "") or "").strip()
        if source_kind == "window_client":
            if bool(binding_id) == bool(target_role):
                issues.append(
                    _field_issue(
                        "target_role",
                        "CAPTURE_SOURCE_WINDOW_TARGET_REQUIRED",
                        "窗口截图需要且只能选择一个目标：新产品 target_role=primary，或兼容 WindowBinding",
                    )
                )
            if target_role and target_role != "primary":
                issues.append(
                    _field_issue(
                        "target_role",
                        "CAPTURE_SOURCE_TARGET_ROLE_UNSUPPORTED",
                        "当前产品窗口目标只支持 primary",
                    )
                )
            if coordinate_space != "window_client":
                issues.append(
                    _field_issue(
                        "coordinate_space",
                        "CAPTURE_SOURCE_COORDINATE_SPACE_MISMATCH",
                        "window_client 截图必须使用 window_client 坐标空间",
                    )
                )
        elif source_kind in {"virtual_desktop", "display"}:
            if binding_id or target_role:
                issues.append(
                    _field_issue(
                        "target_role",
                        "CAPTURE_SOURCE_DESKTOP_TARGET_FORBIDDEN",
                        "桌面或显示器截图不应声明窗口目标",
                    )
                )
            if coordinate_space != "screen":
                issues.append(
                    _field_issue(
                        "coordinate_space",
                        "CAPTURE_SOURCE_COORDINATE_SPACE_MISMATCH",
                        "桌面或显示器截图必须使用 screen 坐标空间",
                    )
                )
        monitor_index = candidate.get("monitor_index")
        if source_kind == "display" and (type(monitor_index) is not int or monitor_index < 1):
            issues.append(_field_issue("monitor_index", "CAPTURE_SOURCE_DISPLAY_INDEX_REQUIRED", "请填写从 1 开始的显示器编号"))
        elif source_kind != "display" and monitor_index is not None:
            issues.append(_field_issue("monitor_index", "CAPTURE_SOURCE_DISPLAY_INDEX_FORBIDDEN", "仅显示器截图可填写显示器编号"))
        try:
            NormalizedRoi.from_value(candidate.get("roi"))
        except Exception as exc:
            issues.append(_field_issue("roi", "CAPTURE_SOURCE_ROI_INVALID", str(exc)))

    if resource_type == INPUT_EXECUTION_POLICY_RESOURCE_TYPE:
        binding_id = str(candidate.get("window_binding_id", "") or "").strip()
        target_role = str(candidate.get("target_role", "") or "").strip()
        if not binding_id and not target_role:
            issues.append(
                _field_issue(
                    "window_binding_id",
                    "RESOURCE_FIELD_REQUIRED_ALTERNATIVE",
                    "需要选择产品窗口目标角色 target_role，或填写兼容 WindowBinding；两者必须且只能有一个",
                )
            )
        elif binding_id and target_role:
            issues.append(
                _field_issue(
                    "target_role",
                    "RESOURCE_FIELD_MUTUALLY_EXCLUSIVE",
                    "target_role 与兼容 window_binding_id 不能同时存在",
                )
            )

    if resource_type == SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE:
        scope = str(candidate.get("capture_scope", "") or "")
        binding_id = str(candidate.get("window_binding_id", "") or "").strip()
        if "backend" in candidate:
            issues.append(
                _field_issue(
                    "backend",
                    "SUPERVISED_DESKTOP_IO_BACKEND_AUTHORITY_FORBIDDEN",
                    "SupervisedDesktopIOPolicy 只负责监督/预算/freshness；后端必须由显式 OutputTransport.backend_id 选择",
                )
            )
        if scope in {"window", "roi"} and not binding_id:
            issues.append(_field_issue("window_binding_id", "RESOURCE_FIELD_REQUIRED", "当前截图范围需要选择窗口绑定"))
        if scope == "monitor" and int(candidate.get("monitor_index", 0) or 0) < 1:
            issues.append(_field_issue("monitor_index", "RESOURCE_FIELD_RANGE", "显示器范围要求序号 >= 1"))
        try:
            max_actions = int(candidate.get("max_actions", 0) or 0)
            duration_ms = int(candidate.get("max_total_duration_ms", 0) or 0)
            rate = int(candidate.get("max_actions_per_second", 0) or 0)
            burst = int(candidate.get("max_action_burst", 0) or 0)
            rate_envelope = (duration_ms * rate + 999) // 1000 + burst
            if max_actions > 0 and duration_ms > 0 and rate > 0 and burst > 0 and max_actions > rate_envelope:
                issues.append(
                    _field_issue(
                        "max_actions",
                        "SUPERVISED_ACTION_BUDGET_EXCEEDS_RATE_ENVELOPE",
                        "最大动作数超过总时长、持续速率与突发容量共同允许的安全包络",
                    )
                )
        except (TypeError, ValueError):
            # Generic field validators already own exact integer diagnostics.
            pass

    if resource_type == OUTPUT_TRANSPORT_RESOURCE_TYPE:
        backend_id = str(candidate.get("backend_id", "") or "").strip()
        settings_raw = candidate.get("settings", {})
        if not isinstance(settings_raw, Mapping):
            issues.append(_field_issue("settings", "OUTPUT_TRANSPORT_SETTINGS_OBJECT_REQUIRED", "后端设置必须是 JSON 对象"))
        else:
            settings = dict(settings_raw)
            numeric_limits = {
                "foreground_settle_ms": (0.0, 1000.0),
                "post_action_pause_ms": (0.0, 1000.0),
                "message_timeout_ms": (0.0, 1000.0),
            }
            for key, (minimum, maximum) in numeric_limits.items():
                if key not in settings:
                    continue
                value = settings.get(key)
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    number = float("nan")
                if isinstance(value, bool) or not (minimum <= number <= maximum):
                    issues.append(_field_issue(
                        f"settings.{key}",
                        "OUTPUT_TRANSPORT_SETTING_RANGE_INVALID",
                        f"{key} 必须是 {int(minimum)}～{int(maximum)} ms 的数值",
                    ))
            activation_mode = settings.get("foreground_activation_mode")
            if activation_mode not in (None, "", "if_needed", "always"):
                issues.append(_field_issue(
                    "settings.foreground_activation_mode",
                    "OUTPUT_TRANSPORT_FOREGROUND_ACTIVATION_MODE_INVALID",
                    "foreground_activation_mode 只能是 if_needed 或 always",
                ))
            if backend_id == EXTERNAL_NATIVE_CAPABILITY_BACKEND:
                if not str(settings.get("provider_id", "") or "").strip():
                    issues.append(_field_issue(
                        "settings.provider_id",
                        "EXTERNAL_NATIVE_PROVIDER_ID_REQUIRED",
                        "External-native 输出必须显式选择 provider_id；不会自动选择 MCP/Plugin provider",
                    ))
                if not str(settings.get("capability_id", "") or "").strip():
                    issues.append(_field_issue(
                        "settings.capability_id",
                        "EXTERNAL_NATIVE_CAPABILITY_ID_REQUIRED",
                        "External-native 输出必须显式选择 host-admitted capability_id",
                    ))
                if "timeout_ms" in settings:
                    timeout_raw = settings.get("timeout_ms")
                    try:
                        timeout_ms = int(timeout_raw)
                    except (TypeError, ValueError):
                        timeout_ms = 0
                    if isinstance(timeout_raw, bool) or timeout_ms < 1 or timeout_ms > 120_000:
                        issues.append(_field_issue(
                            "settings.timeout_ms",
                            "EXTERNAL_NATIVE_TIMEOUT_INVALID",
                            "External-native timeout_ms 必须在 1～120000 ms",
                        ))

    if resource_type == "scene_entity":
        if candidate.get("schema") != SCENE_ENTITY_SCHEMA:
            issues.append(_field_issue("schema", "SCENE_ENTITY_SCHEMA_INVALID", "场景单位资源版本无效"))
        source_kind = candidate.get("source_kind")
        identity = str(candidate.get("entity_id", "") or "").strip()
        if ":" in identity or "." in identity:
            issues.append(_field_issue("entity_id", "SCENE_ENTITY_ID_INVALID", "单位 ID 不能包含冒号或点"))
        required_fields = {"template": ("template_image",), "yolo": ("yolo_model", "label")}
        for path in required_fields.get(source_kind, ()):
            if not str(candidate.get(path, "") or "").strip():
                issues.append(_field_issue(path, "SCENE_ENTITY_SOURCE_REQUIRED", "请选择该识别来源所需的资源或类别"))

    if resource_type == GAME_CONTROL_PROFILE_RESOURCE_TYPE:
        bindings = candidate.get("bindings")
        if isinstance(bindings, list):
            for index, item in enumerate(bindings):
                path = f"bindings[{index}]"
                if not isinstance(item, Mapping):
                    issues.append(_field_issue(path, "GAME_CONTROL_BINDING_OBJECT_REQUIRED", "每条按键映射必须是对象"))
                    continue
                if not str(item.get("binding", "") or "").strip():
                    issues.append(_field_issue(f"{path}.binding", "GAME_CONTROL_BINDING_REQUIRED", "按键不能为空"))
                if not isinstance(item.get("simultaneous_allowed", True), bool):
                    issues.append(_field_issue(f"{path}.simultaneous_allowed", "RESOURCE_FIELD_BOOLEAN_REQUIRED", "允许同时必须是 true/false"))
                action_mode = str(item.get("action_mode", "hold") or "hold")
                if action_mode not in {"hold", "press", "toggle"}:
                    issues.append(_field_issue(f"{path}.action_mode", "GAME_CONTROL_ACTION_MODE_INVALID", "动作模式不受支持"))
                release_policy = str(item.get("release_policy", "explicit") or "explicit")
                if release_policy not in {"explicit", "after_press", "controller_terminal"}:
                    issues.append(_field_issue(f"{path}.release_policy", "GAME_CONTROL_RELEASE_POLICY_INVALID", "释放策略不受支持"))

    if resource_type == CONTROLLER_PROFILE_RESOURCE_TYPE:
        kind = str(candidate.get("controller_kind", "") or "")
        executor = str(candidate.get("executor_ref", "") or "")
        expected = {
            BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND: BOUNDED_VERIFIED_ACTION_EXECUTOR_REF,
            CONTINUOUS_MOVE_TO_CONTROLLER_KIND: CONTINUOUS_MOVE_TO_EXECUTOR_REF,
        }.get(kind)
        if expected and executor != expected:
            issues.append(_field_issue("executor_ref", "CONTROLLER_EXECUTOR_MISMATCH", f"{kind} 必须使用 {expected}"))
        operator = str(get_path(candidate, "verification.operator", "eq") or "eq")
        if operator not in {"eq", "ne", "changed", "truthy", "falsy", "gt", "gte", "lt", "lte"}:
            issues.append(_field_issue("verification.operator", "CONTROLLER_OPERATOR_INVALID", "验证操作符不受支持"))

    # Runtime parsers remain the final semantics authority.  Convert their stable
    # failures into one resource-level issue when field prechecks did not already
    # identify the exact path.
    if not issues:
        try:
            from automation_studio.blueprint_v2.models import BlueprintV2Resource

            resource = BlueprintV2Resource(
                id=str(resource_id),
                resource_type=resource_type,
                name="authoring candidate",
                value=deepcopy(candidate),
                note="",
            )
            if resource_type == WINDOW_BINDING_RESOURCE_TYPE:
                WindowBindingResource.from_blueprint_resource(resource)
            elif resource_type == CAPTURE_SOURCE_RESOURCE_TYPE:
                from automation_studio.capture_source_registry import CaptureSourceResource

                CaptureSourceResource.from_blueprint_resource(resource)
            elif resource_type == CAPTURE_TRANSPORT_RESOURCE_TYPE:
                CaptureTransportResource.from_blueprint_resource(resource)
            elif resource_type == OUTPUT_TRANSPORT_RESOURCE_TYPE:
                OutputTransportResource.from_blueprint_resource(resource)
            elif resource_type == INPUT_EXECUTION_POLICY_RESOURCE_TYPE:
                InputExecutionPolicy.from_dict(candidate)
            elif resource_type == SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE:
                SupervisedDesktopIOPolicy.from_dict(candidate)
            elif resource_type == GAME_CONTROL_PROFILE_RESOURCE_TYPE:
                GameControlProfile.from_dict(candidate)
            elif resource_type == MODEL_RESOURCE_TYPE:
                ModelResourceMetadata.from_blueprint_resource(resource)
            elif resource_type == POOL_TYPE:
                parse_actions(candidate)
            elif resource_type == MINIMAP_GRID_RESOURCE_TYPE:
                parse_minimap_grid_profile(candidate)
            elif resource_type == CONTROLLER_PROFILE_RESOURCE_TYPE:
                ControllerProfileResource.from_dict(candidate)
            elif resource_type == BEHAVIOR_PROFILE_RESOURCE_TYPE:
                BehaviorProfile.from_dict(candidate)
            elif resource_type == ROUTE_PROFILE_RESOURCE_TYPE:
                RouteProfile.from_dict(candidate)
            elif resource_type == DECISION_PROFILE_STACK_RESOURCE_TYPE:
                DecisionProfileStack.from_dict(candidate)
            elif resource_type == OBSERVER_PROFILE_RESOURCE_TYPE:
                # Keep the authoring registry import-light.  UnifiedPerception
                # owns capture runtime adapters, so importing it at module load
                # would recreate the historical CaptureBackendV2/validator cycle.
                from automation_studio.unified_perception import UnifiedPerceptionProfile

                UnifiedPerceptionProfile.from_dict(candidate)
            elif resource_type in {
                EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE,
                EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE,
                TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE,
                SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
            }:
                parse_scene_profile_resource(resource)
        except Exception as exc:
            issues.append(_field_issue("value", "FORMAL_RESOURCE_SCHEMA_INVALID", str(exc)))
    return issues


def validate_project_formal_resources(project: Any) -> list[str]:
    errors: list[str] = []
    resources = list(getattr(project, "resources", ()) or ())
    seen: set[str] = set()
    for resource in resources:
        resource_id = str(getattr(resource, "id", "") or "")
        if resource_id in seen:
            continue
        seen.add(resource_id)
        issues = validate_formal_resource_candidate(
            str(getattr(resource, "resource_type", "") or ""),
            resource_id,
            getattr(resource, "value", {}),
            resources,
        )
        errors.extend(f"resource {resource_id}: {issue.as_text()}" for issue in issues)
    return errors


def validate_project_authoring_resource_closure(project: Any) -> list[str]:
    """Validate formal resources plus known legacy inbound references.

    The authoring stop gate is intentionally narrower than full Blueprint
    compilation: it protects saved resource identity/reference integrity while
    still allowing an otherwise incomplete graph draft to be saved.
    """

    errors = list(validate_project_formal_resources(project))
    if not errors:
        try:
            ModelResourceRegistry.from_project(project)
        except ModelResourceContractError as exc:
            errors.append(str(exc))
    resources = list(getattr(project, "resources", ()) or ())
    by_id = _resource_index(resources)
    for resource in resources:
        if str(getattr(resource, "resource_type", "") or "") != CAPTURE_SOURCE_RESOURCE_TYPE:
            continue
        value = getattr(resource, "value", {})
        if not isinstance(value, Mapping):
            continue
        binding_id = str(value.get("window_binding_id", "") or "").strip()
        if not binding_id:
            continue
        target = by_id.get(binding_id)
        if target is None:
            errors.append(
                f"resource {resource.id}: window_binding_id: 引用资源不存在：{binding_id}"
            )
        elif str(target.resource_type) != WINDOW_BINDING_RESOURCE_TYPE:
            errors.append(
                f"resource {resource.id}: window_binding_id: 必须引用 {WINDOW_BINDING_RESOURCE_TYPE}，"
                f"实际为 {target.resource_type}"
            )
    return errors


def compatible_resources(
    resources: Sequence["BlueprintV2Resource"] | None,
    resource_type: str,
    *,
    exclude_id: str = "",
) -> list["BlueprintV2Resource"]:
    return sorted(
        [
            item
            for item in (resources or ())
            if str(item.resource_type) == str(resource_type) and str(item.id) != str(exclude_id)
        ],
        key=lambda item: (str(item.name or ""), str(item.id)),
    )


def local_yolo_model_blueprints(blueprint_dir: Path) -> list[Path]:
    from automation_studio.koyori_project_manifest import KOYORI_PROJECT_MANIFEST_FILENAME

    project_dir = next(
        (directory for directory in (blueprint_dir, *blueprint_dir.parents)
         if (directory / KOYORI_PROJECT_MANIFEST_FILENAME).is_file()
         or (directory / "Assets" / "TrainingJobs").is_dir()),
        blueprint_dir,
    )
    patterns = (
        f"Assets/TrainingJobs/*/model_resource/{_MODEL_RESOURCE_FILENAME}",
        f"TrainingJobs/*/model_resource/{_MODEL_RESOURCE_FILENAME}",
        f"runs/training_jobs/*/model_resource/{_MODEL_RESOURCE_FILENAME}",
        f"model_resource/{_MODEL_RESOURCE_FILENAME}",
        _MODEL_RESOURCE_FILENAME,
    )
    return sorted({
        path.resolve() for directory in {blueprint_dir, blueprint_dir.parent, project_dir}
        for pattern in patterns for path in directory.glob(pattern) if path.is_file()
    })


def load_local_yolo_model(path: Path, blueprint_dir: Path) -> tuple[BlueprintV2Resource, str]:
    """Read the saved model declaration and rebase its artifact location for authoring."""
    from automation_studio.blueprint_v2 import load_blueprint_v2

    project = load_blueprint_v2(path)
    models = [resource for resource in project.resources if resource.resource_type == MODEL_RESOURCE_TYPE]
    if len(models) != 1:
        raise ValueError("请选择包含一个模型资源的已保存蓝图。")
    resource = models[0]
    metadata = ModelResourceMetadata.from_blueprint_resource(resource)
    descriptor = metadata.artifact_descriptor
    if (not isinstance(descriptor, Mapping) or descriptor.get("kind") != "yolo_local_artifact_v0_1"
            or not isinstance(descriptor.get("path"), str) or not descriptor["path"].strip()):
        raise ValueError("模型资源缺少本地 YOLO 权重描述。")

    artifact = (path.parent / Path(descriptor["path"]).expanduser()).resolve()
    resource.value["artifact_descriptor"]["path"] = (
        artifact.relative_to(blueprint_dir).as_posix() if artifact.is_relative_to(blueprint_dir) else str(artifact)
    )

    job_id = str(descriptor.get("training_job_id") or "")
    job_dir = path.parent.parent if path.parent.name == "model_resource" else path.parent
    job_path = path.parent / "training_job.json"
    if not job_path.is_file():
        job_path = job_dir / "training_job.json"
    job = {}
    if job_path.is_file():
        try:
            record = json.loads(job_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = None
        if isinstance(record, dict) and (not job_id or record.get("job_id") == job_id):
            job = record
    class_names = job.get("class_names")
    classes = ", ".join(map(str, class_names)) if isinstance(class_names, list) else ""
    metrics = job.get("metrics")
    scores = [
        f"{label} {metrics[key]:.3f}" for label, key in (
            ("mAP50", "metrics/mAP50(B)"), ("P", "metrics/precision(B)"), ("R", "metrics/recall(B)"),
        ) if isinstance(metrics, dict) and isinstance(metrics.get(key), (int, float))
    ]
    label = " · ".join([
        classes or resource.name or resource.id, metadata.approval_status,
        *scores, metadata.resource_revision[:20], job_id or str(job.get("job_id") or path.name),
    ])
    return resource, label


def replace_known_resource_references(value: Any, old_id: str, new_id: str) -> Any:
    if isinstance(value, str):
        return new_id if value == old_id else value
    if isinstance(value, dict):
        return {key: replace_known_resource_references(child, old_id, new_id) for key, child in value.items()}
    if isinstance(value, list):
        return [replace_known_resource_references(child, old_id, new_id) for child in value]
    return value


__all__ = [
    "FORMAL_RESOURCE_AUTHORING_SCHEMA",
    "FORMAL_RESOURCE_TYPE_DESCRIPTORS",
    "FORMAL_RESOURCE_TYPE_IDS",
    "FormalResourceTypeDescriptor",
    "ResourceAuthoringDraft",
    "ResourceFieldContract",
    "ResourceValidationIssue",
    "compatible_resources",
    "default_formal_resource_value",
    "descriptor_for_resource_type",
    "get_path",
    "formal_resource_identity",
    "initialize_resource_identity",
    "replace_known_resource_references",
    "set_path",
    "synchronize_resource_identity",
    "validate_formal_resource_candidate",
    "validate_formal_resource_identity_stability",
    "validate_project_authoring_resource_closure",
    "validate_project_formal_resources",
]
