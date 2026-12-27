from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

RUNTIME_DEBUG_INFORMATION_ARCHITECTURE_CONTRACT = (
    "runtime_debug_information_architecture_v0_1"
)


class RuntimeInformationSurface(str, Enum):
    RUN_MONITOR = "run_monitor"
    DEBUG_CENTER = "debug_center"
    PROJECT_DIAGNOSTICS = "project_diagnostics"


@dataclass(frozen=True)
class RuntimeInformationSection:
    section_id: str
    label: str
    surface: RuntimeInformationSurface
    purpose: str


SECTIONS: tuple[RuntimeInformationSection, ...] = (
    RuntimeInformationSection("run_state", "运行状态", RuntimeInformationSurface.RUN_MONITOR, "运行状态、当前节点、耗时和协作式运行控制"),
    RuntimeInformationSection("overview", "概览", RuntimeInformationSurface.DEBUG_CENTER, "当前运行摘要和最近关键结果"),
    RuntimeInformationSection("timeline", "时间线", RuntimeInformationSurface.DEBUG_CENTER, "运行、节点和状态事件的时间顺序"),
    RuntimeInformationSection("recognition", "识别", RuntimeInformationSurface.DEBUG_CENTER, "截图、识别摘要与 RecognitionResult"),
    RuntimeInformationSection("event_state", "事件 / 状态", RuntimeInformationSurface.DEBUG_CENTER, "Watcher、Monitor、Scope 与 StateMachine"),
    RuntimeInformationSection("routing", "路由", RuntimeInformationSurface.DEBUG_CENTER, "访问路径、运行报告与调试路由摘要"),
    RuntimeInformationSection("input", "输入", RuntimeInformationSurface.DEBUG_CENTER, "输入后端结果和授权状态"),
    RuntimeInformationSection("errors", "错误", RuntimeInformationSurface.DEBUG_CENTER, "运行错误与失败报告"),
    RuntimeInformationSection("validation", "验证", RuntimeInformationSurface.PROJECT_DIAGNOSTICS, "Blueprint v2 验证"),
    RuntimeInformationSection("compile", "编译", RuntimeInformationSurface.PROJECT_DIAGNOSTICS, "RuntimePlan 编译摘要"),
    RuntimeInformationSection("runtime_plan", "RuntimePlan", RuntimeInformationSurface.PROJECT_DIAGNOSTICS, "RuntimePlan 原始结构"),
    RuntimeInformationSection("self_check", "自检", RuntimeInformationSurface.PROJECT_DIAGNOSTICS, "结构自检结果"),
    RuntimeInformationSection("artifacts", "原始产物", RuntimeInformationSurface.PROJECT_DIAGNOSTICS, "预览索引与调试产物索引"),
    RuntimeInformationSection("resource_audit", "资源审计", RuntimeInformationSurface.PROJECT_DIAGNOSTICS, "资源引用与缺失项审计"),
    RuntimeInformationSection("project_bundle", "Project Bundle", RuntimeInformationSurface.PROJECT_DIAGNOSTICS, "Bundle manifest 与导出诊断"),
    RuntimeInformationSection("worker_eligibility", "组件与捕获资格", RuntimeInformationSurface.PROJECT_DIAGNOSTICS, "Worker、Capture Provider 与服务依赖资格"),
)


def sections_for(surface: RuntimeInformationSurface | str) -> tuple[RuntimeInformationSection, ...]:
    resolved = surface if isinstance(surface, RuntimeInformationSurface) else RuntimeInformationSurface(str(surface))
    return tuple(section for section in SECTIONS if section.surface is resolved)


def section_owner(section_id: str) -> RuntimeInformationSurface:
    target = str(section_id or "")
    for section in SECTIONS:
        if section.section_id == target:
            return section.surface
    raise KeyError(target)


def validate_information_architecture() -> tuple[bool, tuple[str, ...]]:
    errors: list[str] = []
    ids = [section.section_id for section in SECTIONS]
    if len(ids) != len(set(ids)):
        errors.append("duplicate_section_id")
    required = {
        RuntimeInformationSurface.RUN_MONITOR: {"run_state"},
        RuntimeInformationSurface.DEBUG_CENTER: {"overview", "timeline", "recognition", "event_state", "routing", "input", "errors"},
        RuntimeInformationSurface.PROJECT_DIAGNOSTICS: {"validation", "compile", "runtime_plan", "self_check", "artifacts", "resource_audit", "project_bundle", "worker_eligibility"},
    }
    for surface, expected in required.items():
        actual = {section.section_id for section in sections_for(surface)}
        missing = sorted(expected - actual)
        if missing:
            errors.append(f"{surface.value}:missing={','.join(missing)}")
    return not errors, tuple(errors)


__all__ = [
    "RUNTIME_DEBUG_INFORMATION_ARCHITECTURE_CONTRACT",
    "RuntimeInformationSurface",
    "RuntimeInformationSection",
    "SECTIONS",
    "sections_for",
    "section_owner",
    "validate_information_architecture",
]
