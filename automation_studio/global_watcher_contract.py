from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Watcher
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.global_watcher_scheduler import GLOBAL_WATCHER_HANDOFF_ACTION, GLOBAL_WATCHER_HANDOFF_OPS
from automation_studio.nodes.task_flow import DEFAULT_HANDOFF_SPEC

GLOBAL_WATCHER_CONTRACT = "global_watcher_contract_v0_1"
WATCHER_SERVICE_PLAN_CONTRACT = "watcher_service_plan_v0_1"
GLOBAL_WATCHER_SCOPE = "global"
ALLOWED_GLOBAL_WATCHER_ACTIONS = {"publish_event", "jump", GLOBAL_WATCHER_HANDOFF_ACTION}
ALLOWED_GLOBAL_WATCHER_STARTUP_POLICIES = {"with_run", "manual"}
GLOBAL_WATCHER_SCHEDULER_SETTING = "global_watcher_scheduler_enabled"


@dataclass(frozen=True)
class GlobalWatcherIssue:
    severity: str
    code: str
    message: str
    watcher_id: str = ""

    def format(self) -> str:
        subject = f" watcher={self.watcher_id}" if self.watcher_id else ""
        return f"[{self.severity}] {self.code}{subject}: {self.message}"


@dataclass
class GlobalWatcherContractReport:
    issues: list[GlobalWatcherIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[GlobalWatcherIssue]:
        return [item for item in self.issues if item.severity == "ERROR"]

    @property
    def warnings(self) -> list[GlobalWatcherIssue]:
        return [item for item in self.issues if item.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, watcher_id: str = "") -> None:
        self.issues.append(GlobalWatcherIssue("ERROR", code, message, watcher_id))

    def warn(self, code: str, message: str, watcher_id: str = "") -> None:
        self.issues.append(GlobalWatcherIssue("WARN", code, message, watcher_id))


@dataclass(frozen=True)
class WatcherServicePlanEntry:
    watcher_id: str
    name: str
    enabled: bool
    watch_node: str
    watch_spec: str
    scope: str
    action: str
    target_node: str
    priority: int
    interval_ms: int
    stable_hits: int
    cooldown_ms: int
    rearm_on_disappear: bool
    max_event_age_ms: int
    startup_policy: str
    valid: bool
    issue_codes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "watcher_id": self.watcher_id,
            "name": self.name,
            "enabled": self.enabled,
            "watch_node": self.watch_node,
            "watch_spec": self.watch_spec,
            "scope": self.scope,
            "action": self.action,
            "target_node": self.target_node,
            "priority": self.priority,
            "interval_ms": self.interval_ms,
            "stable_hits": self.stable_hits,
            "cooldown_ms": self.cooldown_ms,
            "rearm_on_disappear": self.rearm_on_disappear,
            "max_event_age_ms": self.max_event_age_ms,
            "startup_policy": self.startup_policy,
            "valid": self.valid,
            "issue_codes": list(self.issue_codes),
        }


@dataclass(frozen=True)
class WatcherServicePlan:
    entries: tuple[WatcherServicePlanEntry, ...]
    contract: str = WATCHER_SERVICE_PLAN_CONTRACT
    scheduler_enabled: bool = False
    scheduler_status: str = "contract_only"

    @property
    def enabled_count(self) -> int:
        return sum(1 for item in self.entries if item.enabled)

    @property
    def valid_count(self) -> int:
        return sum(1 for item in self.entries if item.valid)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "scheduler_enabled": self.scheduler_enabled,
            "scheduler_status": self.scheduler_status,
            "definition_count": len(self.entries),
            "enabled_count": self.enabled_count,
            "valid_count": self.valid_count,
            "entries": [item.to_dict() for item in self.entries],
        }


def _is_watcher_node(project: BlueprintV2Project, registry: NodeRegistry, node_id: str) -> tuple[bool, str]:
    node = project.node_map().get(node_id)
    if node is None:
        return False, ""
    if not registry.has(node.spec):
        return False, node.spec
    spec = registry.get(node.spec)
    role_tags = set(getattr(spec, "role_tags", []) or [])
    task_type = str(getattr(getattr(spec, "runtime", None), "task_type", "") or "")
    return bool("watcher" in role_tags or task_type == "watcher"), node.spec


def validate_global_watcher_definitions(
    project: BlueprintV2Project,
    registry: NodeRegistry,
) -> GlobalWatcherContractReport:
    """Validate saved Watcher definitions before the product host can schedule them."""

    report = GlobalWatcherContractReport()
    node_ids = {node.id for node in project.nodes}
    seen_ids: set[str] = set()
    seen_names: set[str] = set()

    for watcher in project.watchers:
        watcher_id = str(watcher.id or "").strip()
        name = str(watcher.name or "").strip()
        if not watcher_id:
            report.error("GLOBAL_WATCHER_ID_MISSING", "Global Watcher id 不能为空。")
        elif watcher_id in seen_ids:
            report.error("GLOBAL_WATCHER_ID_DUPLICATE", f"Global Watcher id 重复：{watcher_id}", watcher_id)
        seen_ids.add(watcher_id)

        if not name:
            report.error("GLOBAL_WATCHER_NAME_MISSING", "Global Watcher 名称不能为空。", watcher_id)
        elif name.casefold() in seen_names:
            report.warn("GLOBAL_WATCHER_NAME_DUPLICATE", f"Global Watcher 名称重复：{name}", watcher_id)
        seen_names.add(name.casefold())

        action = str(watcher.action or "publish_event")
        handoff = action == GLOBAL_WATCHER_HANDOFF_ACTION
        scope = str(watcher.scope).strip()
        if not scope or (not handoff and scope.lower() != GLOBAL_WATCHER_SCOPE):
            report.error(
                "GLOBAL_WATCHER_SCOPE_INVALID",
                f"交接 Watcher 需要阶段 scope 或 global；其他动作仅支持 global，当前为 {scope!r}。",
                watcher_id,
            )

        watch_node = str(watcher.watch_node or "").strip()
        if not watch_node:
            report.error("GLOBAL_WATCHER_SOURCE_MISSING", "必须绑定一个 watcher.* 观察节点。", watcher_id)
        elif watch_node not in node_ids:
            report.error("GLOBAL_WATCHER_SOURCE_NOT_FOUND", f"观察节点不存在：{watch_node}", watcher_id)
        else:
            allowed, spec_id = _is_watcher_node(project, registry, watch_node)
            if not allowed:
                report.error(
                    "GLOBAL_WATCHER_SOURCE_NOT_WATCHER",
                    f"观察节点 {watch_node} 的 NodeSpec {spec_id!r} 不是 Watcher 节点。",
                    watcher_id,
                )

        if action not in ALLOWED_GLOBAL_WATCHER_ACTIONS:
            report.error(
                "GLOBAL_WATCHER_ACTION_INVALID",
                f"action={action!r} 不受支持；允许值为 publish_event / jump / handoff。",
                watcher_id,
            )
        target_node = str(watcher.target_node or "").strip()
        if (action == "jump" or handoff) and not target_node:
            report.error("GLOBAL_WATCHER_TARGET_REQUIRED", "必须指定目标节点。", watcher_id)
        if target_node and target_node not in node_ids:
            report.error("GLOBAL_WATCHER_TARGET_NOT_FOUND", f"目标节点不存在：{target_node}", watcher_id)
        if handoff and watch_node in node_ids and target_node in node_ids:
            source, target = project.node_map()[watch_node], project.node_map()[target_node]
            if (not registry.has(source.spec)
                    or not registry.get(source.spec).runtime
                    or registry.get(source.spec).runtime.op not in GLOBAL_WATCHER_HANDOFF_OPS
                    or not source.enabled or not target.enabled or target.spec != DEFAULT_HANDOFF_SPEC
                    or target.params.get("trigger_mode") != "watcher"):
                report.error("GLOBAL_WATCHER_HANDOFF_BINDING_INVALID", "交接需要启用的经典观察节点和让出默认行为节点。", watcher_id)
            if not watcher.rearm_on_disappear or watcher.max_event_age_ms <= 0 or watcher.startup_policy != "with_run":
                report.error("GLOBAL_WATCHER_HANDOFF_LIFECYCLE_INVALID", "交接要求随运行启动、正数证据年龄上限、消失后重新武装。", watcher_id)

        priority = int(getattr(watcher, "priority", 50) or 0)
        if not 0 <= priority <= 100:
            report.error("GLOBAL_WATCHER_PRIORITY_RANGE", "priority 必须位于 0..100。", watcher_id)

        interval_ms = int(getattr(watcher, "interval_ms", 300) or 0)
        if interval_ms < 50:
            report.error("GLOBAL_WATCHER_INTERVAL_TOO_SMALL", "interval_ms 不能小于 50。", watcher_id)
        elif interval_ms < 100:
            report.warn("GLOBAL_WATCHER_INTERVAL_HIGH_FREQUENCY", "低于 100ms 的轮询可能造成高截图/识别负载。", watcher_id)

        stable_hits = int(getattr(watcher, "stable_hits", 1) or 0)
        if stable_hits < 1:
            report.error("GLOBAL_WATCHER_STABLE_HITS_RANGE", "stable_hits 必须至少为 1。", watcher_id)

        cooldown_ms = int(getattr(watcher, "cooldown_ms", 2000) or 0)
        if cooldown_ms < 0:
            report.error("GLOBAL_WATCHER_COOLDOWN_RANGE", "cooldown_ms 不能为负数。", watcher_id)

        max_event_age_ms = int(getattr(watcher, "max_event_age_ms", 1000) or 0)
        if max_event_age_ms < 0:
            report.error("GLOBAL_WATCHER_MAX_AGE_RANGE", "max_event_age_ms 不能为负数。", watcher_id)

        startup_policy = str(getattr(watcher, "startup_policy", "with_run") or "with_run").strip().lower()
        if startup_policy not in ALLOWED_GLOBAL_WATCHER_STARTUP_POLICIES:
            report.error(
                "GLOBAL_WATCHER_STARTUP_POLICY_INVALID",
                f"startup_policy={startup_policy!r} 不受支持。",
                watcher_id,
            )

    return report


def build_watcher_service_plan(project: BlueprintV2Project, registry: NodeRegistry) -> WatcherServicePlan:
    report = validate_global_watcher_definitions(project, registry)
    issues_by_id: dict[str, list[GlobalWatcherIssue]] = {}
    for issue in report.issues:
        issues_by_id.setdefault(issue.watcher_id, []).append(issue)

    entries: list[WatcherServicePlanEntry] = []
    node_map = project.node_map()
    for watcher in project.watchers:
        watcher_issues = issues_by_id.get(str(watcher.id or ""), [])
        source = node_map.get(watcher.watch_node)
        entries.append(
            WatcherServicePlanEntry(
                watcher_id=str(watcher.id or ""),
                name=str(watcher.name or ""),
                enabled=bool(watcher.enabled),
                watch_node=str(watcher.watch_node or ""),
                watch_spec=str(source.spec if source is not None else ""),
                scope=str(getattr(watcher, "scope", GLOBAL_WATCHER_SCOPE) or GLOBAL_WATCHER_SCOPE),
                action=str(watcher.action or "publish_event"),
                target_node=str(watcher.target_node or ""),
                priority=int(getattr(watcher, "priority", 50) or 0),
                interval_ms=int(getattr(watcher, "interval_ms", 300) or 0),
                stable_hits=int(getattr(watcher, "stable_hits", 1) or 0),
                cooldown_ms=int(getattr(watcher, "cooldown_ms", 2000) or 0),
                rearm_on_disappear=bool(getattr(watcher, "rearm_on_disappear", True)),
                max_event_age_ms=int(getattr(watcher, "max_event_age_ms", 1000) or 0),
                startup_policy=str(getattr(watcher, "startup_policy", "with_run") or "with_run"),
                valid=not any(item.severity == "ERROR" for item in watcher_issues),
                issue_codes=tuple(item.code for item in watcher_issues),
            )
        )
    scheduler_enabled = bool(project.settings.get(GLOBAL_WATCHER_SCHEDULER_SETTING, False))
    scheduler_status = "production_enabled" if scheduler_enabled else "disabled_by_project"
    return WatcherServicePlan(tuple(entries), scheduler_enabled=scheduler_enabled, scheduler_status=scheduler_status)


def render_global_watcher_contract_text(project: BlueprintV2Project, registry: NodeRegistry) -> str:
    report = validate_global_watcher_definitions(project, registry)
    plan = build_watcher_service_plan(project, registry)
    lines = [
        "Global Watcher Contract v0.1",
        "============================",
        f"contract={GLOBAL_WATCHER_CONTRACT}",
        f"service_plan={WATCHER_SERVICE_PLAN_CONTRACT}",
        f"scheduler_enabled={plan.scheduler_enabled}",
        f"scheduler_status={plan.scheduler_status}",
        f"definitions={len(project.watchers)} enabled={plan.enabled_count} valid={plan.valid_count}",
        f"errors={len(report.errors)} warnings={len(report.warnings)}",
        "",
        "Boundary:",
        "  - Blueprint v2 project.watchers stores project-level definitions.",
        "  - watch_node must reference an existing watcher.* node.",
        "  - scope is fixed to global.",
        "  - V4.36.0 may start a bounded run-owned scheduler only when the project setting and Runner feature gate are both enabled.",
        "  - The scheduler is cooperative and creates no background watcher thread.",
    ]
    if report.issues:
        lines.extend(["", "Issues:"])
        lines.extend(f"  - {item.format()}" for item in report.issues)
    if plan.entries:
        lines.extend(["", "Definitions:"])
        for item in plan.entries:
            lines.append(
                "  - "
                f"{item.watcher_id} enabled={item.enabled} valid={item.valid} "
                f"source={item.watch_node}:{item.watch_spec} action={item.action} "
                f"target={item.target_node or '-'} priority={item.priority} interval_ms={item.interval_ms}"
            )
    return "\n".join(lines)


__all__ = [
    "GLOBAL_WATCHER_CONTRACT",
    "WATCHER_SERVICE_PLAN_CONTRACT",
    "GLOBAL_WATCHER_SCOPE",
    "ALLOWED_GLOBAL_WATCHER_ACTIONS",
    "ALLOWED_GLOBAL_WATCHER_STARTUP_POLICIES",
    "GLOBAL_WATCHER_SCHEDULER_SETTING",
    "GlobalWatcherIssue",
    "GlobalWatcherContractReport",
    "WatcherServicePlanEntry",
    "WatcherServicePlan",
    "validate_global_watcher_definitions",
    "build_watcher_service_plan",
    "render_global_watcher_contract_text",
]
