"""Pure read-only spatial projection and causal battle-report mapping for H2.

Projects Saved Blueprint v2 structure (via ``TaskWorkspaceAuthoring``) and
real L3 Battle Report evidence into deterministic world coordinates and
semantic-zoom data models. Owns no independent task store and no runtime state.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF

from automation_studio.nodes.task_flow import (
    TASK_GOAL_SPEC_ID, TASK_MODULE_REFERENCE_SPEC_ID,
)
from automation_studio.task_outline_authoring import OUTLINE_SCHEMA
from automation_studio.task_workspace_authoring import TaskWorkspaceAuthoring
from automation_studio.ui_qt.dialogs.task_workspace_dialog import summarize_watcher_battle


_RESOURCE_LABELS: tuple[tuple[str, str, bool], ...] = (
    ("capture_source", "截图源", True),
    ("game_control_profile", "控制配置", True),
    ("supervised_desktop_io_policy", "监督策略", True),
    ("output_transport", "输出通道", True),
    ("template_image", "模板图", False),
    ("color_point_set", "颜色点集", False),
    ("region", "区域 ROI", False),
)

_OBSERVER_KIND_LABELS: dict[str, str] = {
    "watcher_template_match": "模板观察",
    "watcher_multi_template_match": "多模板观察",
    "watcher_color_match": "颜色观察",
    "watcher_multi_color_match": "多颜色观察",
    "template_match": "模板判断",
    "multi_template_match": "多模板判断",
    "color_match": "颜色判断",
    "branch": "条件分支",
    "state_assert": "状态断言",
}


@dataclass(frozen=True)
class PhaseOrganelle:
    phase_id: str
    title: str
    scope: str
    state_id: str
    default_entry: str
    invoke_id: str
    direction: str
    hold_ms: int
    dry_run_only: bool
    allow_real_input: bool
    is_supported_default: bool
    battle_switches: int
    task_count: int
    active_now: bool
    action_mode: str = "hold"
    default_execution_mode: str = "once"


@dataclass(frozen=True)
class TaskOrganelle:
    key: str
    phase_id: str
    kind: str  # "watched" | "flow"
    name: str
    watcher_id: str
    observer_id: str
    observer_label: str
    observer_kind: str
    observer_resource_summary: str
    handoff_node_id: str
    child_instance_id: str
    child_label: str
    target_phase_id: str
    target_phase_title: str
    check_node_id: str
    check_label: str
    failure_exit_label: str
    interval_ms: int
    stable_hits: int
    cooldown_ms: int
    priority: int
    enabled: bool
    battle: dict[str, Any] | None
    active_now: bool


@dataclass(frozen=True)
class ResourcePodItem:
    kind: str
    label: str
    required: bool
    count: int


@dataclass(frozen=True)
class PartialAnchorItem:
    node_id: str
    kind: str  # "goal" | "subblueprint"
    title: str
    subtitle: str


@dataclass(frozen=True)
class CausalStepProjection:
    """One truthful event from real L3 Battle Report mapped onto spatial identities."""

    index: int
    event: str
    label: str
    semantic_stage: str  # "start" | "phase" | "default" | "watch" | "release" | "skill" | "effect" | "resume" | "stop" | "failure" | "terminal"
    phase_id: str
    task_key: str
    highlight_path: str  # "" | "handoff" | "resume" | "transition" | "safety"
    outcome: str
    effect_state: str
    release_confirmed: bool | None
    node_id: str
    watcher_id: str
    frame_id: str
    instance_path: str
    detail: str
    timestamp: str
    evidence_ref: str


@dataclass(frozen=True)
class OutlineStageProjection:
    stage_id: str
    order: int
    title: str
    goal: str
    hold_keys: tuple[str, ...]
    exits: tuple[tuple[str, str, str], ...]
    group_id: str
    filled: bool
    entry: bool


@dataclass(frozen=True)
class SpatialTaskSnapshot:
    mode: str  # "blank" | "staged" | "partial" | "legacy" | "outline"
    project_name: str
    saved: bool
    goal_name: str
    goal_node_id: str
    node_count: int
    edge_count: int
    instance_count: int
    phases: tuple[PhaseOrganelle, ...] = ()
    active_phase_id: str = ""
    tasks_by_phase: tuple[tuple[str, tuple[TaskOrganelle, ...]], ...] = ()
    tasks: tuple[TaskOrganelle, ...] = ()  # tasks of active phase (or all when no phase)
    all_tasks: tuple[TaskOrganelle, ...] = ()
    partial_anchors: tuple[PartialAnchorItem, ...] = ()
    resources: tuple[ResourcePodItem, ...] = ()
    battle_bound: bool = False
    battle_historical_override: bool = False
    battle_provenance_warning: str = ""
    battle_run_id: str = ""
    battle_run_state: str = ""
    battle_effect_state: str = ""
    battle_input_release: bool | None = None
    battle_total_handoffs: int = 0
    battle_total_releases: int = 0
    battle_total_resumes: int = 0
    battle_error: str = ""
    causal_steps: tuple[CausalStepProjection, ...] = ()
    running: bool = False
    live_state: str = "idle"
    live_run_id: str = ""
    live_node_id: str = ""
    outline_stages: tuple[OutlineStageProjection, ...] = ()

    def phase_tasks(self, phase_id: str) -> tuple[TaskOrganelle, ...]:
        for pid, items in self.tasks_by_phase:
            if pid == phase_id:
                return items
        return ()

    def find_task(self, task_key: str) -> TaskOrganelle | None:
        for item in self.all_tasks:
            if item.key == task_key:
                return item
        return None

    def find_phase(self, phase_id: str) -> PhaseOrganelle | None:
        for item in self.phases:
            if item.phase_id == phase_id:
                return item
        return None


def _phase_title(graph: TaskWorkspaceAuthoring, phase_id: str) -> str:
    node = graph.phases.get(phase_id)
    if node is None:
        return phase_id
    param = "state_id" if node.spec == "state.set" else "to_state"
    return str(node.title or node.params.get(param) or phase_id)


def _observer_resource_summary(graph: TaskWorkspaceAuthoring, observer_id: str) -> str:
    parts: list[str] = []
    for port in ("template", "templates", "color_points", "region"):
        for edge in graph.bindings.get((observer_id, port), ()):
            src = graph.nodes.get(edge.src_node)
            if src is not None:
                parts.append(src.title or src.id)
    if not parts:
        return "使用画布已绑定观察源"
    return " · ".join(parts[:3]) + (f" (+{len(parts) - 3})" if len(parts) > 3 else "")


def _find_return_anatomy(
    graph: TaskWorkspaceAuthoring, watcher_target_node: str
) -> tuple[str, str, str, str, str]:
    """Return (target_phase_id, target_phase_title, check_id, check_label, failure_exit_label)."""
    target_phase_id = ""
    target_phase_title = ""
    check_node_id = ""
    check_label = ""
    failure_exit_label = ""

    for edge in graph.project.edges:
        if (
            edge.enabled
            and edge.kind == "data"
            and edge.src_node == watcher_target_node
            and edge.src_port == "handoff"
            and edge.dst_port == "handoff"
        ):
            ret_node = graph.nodes.get(edge.dst_node)
            if ret_node is None:
                continue
            finished = graph._single_route((ret_node.id, "finished"))
            if finished:
                if finished[0] in graph.phases:
                    target_phase_id = finished[0]
                    target_phase_title = _phase_title(graph, target_phase_id)
                elif not ret_node.params.get("resume_default", True):
                    failure_exit_label = graph.labels.get(finished[0], finished[0])
            for in_edge in graph.project.edges:
                if (
                    in_edge.enabled
                    and in_edge.kind == "exec"
                    and in_edge.dst_node == ret_node.id
                    and in_edge.src_node in graph.conditions
                    and in_edge.src_node != watcher_target_node
                ):
                    check_node_id = in_edge.src_node
                    check_label = graph.labels.get(check_node_id, check_node_id)

    if not failure_exit_label:
        skipped = graph._single_route((watcher_target_node, "skipped"))
        if skipped:
            failure_exit_label = graph.labels.get(skipped[0], skipped[0])
    return target_phase_id, target_phase_title, check_node_id, check_label, failure_exit_label


def build_causal_steps_from_battle_report(
    graph: TaskWorkspaceAuthoring,
    battle: dict[str, Any],
    phases: tuple[PhaseOrganelle, ...],
    all_tasks: tuple[TaskOrganelle, ...],
) -> tuple[CausalStepProjection, ...]:
    """Map real L3 Battle Report timeline events onto Blueprint spatial identities."""
    timeline = battle.get("timeline")
    if not isinstance(timeline, (list, tuple)) or not timeline:
        return ()

    phase_by_node: dict[str, str] = {}
    for p in phases:
        phase_by_node[p.phase_id] = p.phase_id
        if p.default_entry:
            phase_by_node[p.default_entry] = p.phase_id
        if p.invoke_id:
            phase_by_node[p.invoke_id] = p.phase_id

    task_by_watcher: dict[str, TaskOrganelle] = {}
    task_by_node: dict[str, TaskOrganelle] = {}
    task_by_instance: dict[str, TaskOrganelle] = {}
    for t in all_tasks:
        if t.watcher_id:
            task_by_watcher[t.watcher_id] = t
        if t.observer_id:
            task_by_node[t.observer_id] = t
        if t.handoff_node_id:
            task_by_node[t.handoff_node_id] = t
            for edge in graph.project.edges:
                if (
                    edge.enabled
                    and edge.kind == "data"
                    and edge.src_node == t.handoff_node_id
                    and edge.src_port == "handoff"
                    and edge.dst_port == "handoff"
                ):
                    task_by_node[edge.dst_node] = t
        if t.check_node_id:
            task_by_node[t.check_node_id] = t
        if t.child_instance_id:
            task_by_instance[t.child_instance_id] = t

    steps: list[CausalStepProjection] = []
    current_phase_id = phases[0].phase_id if phases else ""

    for idx, row in enumerate(timeline):
        if not isinstance(row, dict):
            continue
        ev = str(row.get("event", "") or "")
        label = str(row.get("label", "") or ev)
        node_id = str(row.get("node_id", "") or "")
        watcher_id = str(row.get("watcher_id", "") or "")
        instance_path = str(row.get("instance_path", "") or "")
        outcome = str(row.get("outcome", "") or "")
        effect_state = str(row.get("effect_state", "") or "")
        rel = row.get("release_confirmed")
        release_confirmed = rel if isinstance(rel, bool) else None

        matched_task: TaskOrganelle | None = None
        if watcher_id and watcher_id in task_by_watcher:
            matched_task = task_by_watcher[watcher_id]
        elif node_id and node_id in task_by_node:
            matched_task = task_by_node[node_id]
        elif instance_path:
            for inst_id, candidate in task_by_instance.items():
                if instance_path == inst_id or instance_path.startswith(inst_id + ".") or instance_path.startswith(inst_id + "/"):
                    matched_task = candidate
                    break

        if node_id in phase_by_node:
            current_phase_id = phase_by_node[node_id]
        elif matched_task is not None and matched_task.phase_id:
            current_phase_id = matched_task.phase_id

        semantic_stage = "default"
        highlight_path = ""
        if ev == "run_started":
            semantic_stage = "start"
        elif ev == "state_transition":
            semantic_stage = "phase"
            highlight_path = "transition"
        elif ev in {"active_goal_dispatch_resolved", "controller_task_finished", "capability_invocation_terminal"}:
            semantic_stage = "default"
        elif ev in {"global_watcher_handoff_candidate", "global_watcher_trigger", "default_handoff_requested"}:
            semantic_stage = "watch"
            highlight_path = "handoff"
        elif ev in {"default_handoff_release", "inflight_task_input_ownership_released", "inflight_task_emergency_release"}:
            semantic_stage = "release"
            highlight_path = "handoff" if matched_task else "safety"
        elif ev in {"subblueprint_call_push", "subblueprint_call_return"}:
            semantic_stage = "skill"
            highlight_path = "handoff"
        elif ev in {"subblueprint_call_unwind", "subblueprint_call_interrupt", "explicit_terminal_failure", "output_dispatch_cancelled_before_issue"}:
            semantic_stage = "failure"
            highlight_path = "safety"
        elif ev in {"action_effect_verified", "action_effect_verification_failed", "action_effect_verification_timeout"}:
            semantic_stage = "effect"
            highlight_path = "handoff"
        elif ev == "default_handoff_return":
            if outcome == "resume":
                semantic_stage = "resume"
                highlight_path = "resume"
            elif matched_task and matched_task.target_phase_id:
                semantic_stage = "phase"
                highlight_path = "transition"
            else:
                semantic_stage = "stop"
                highlight_path = "safety"
        elif ev in {"stop_requested", "cancel_requested", "pause_requested"}:
            semantic_stage = "stop"
            highlight_path = "safety"
        elif ev == "terminal":
            semantic_stage = "terminal"
            highlight_path = "safety"

        steps.append(
            CausalStepProjection(
                index=idx,
                event=ev,
                label=label,
                semantic_stage=semantic_stage,
                phase_id=current_phase_id,
                task_key=matched_task.key if matched_task else "",
                highlight_path=highlight_path,
                outcome=outcome,
                effect_state=effect_state,
                release_confirmed=release_confirmed,
                node_id=node_id,
                watcher_id=watcher_id,
                frame_id=str(row.get("frame_id", "") or ""),
                instance_path=instance_path,
                detail=str(row.get("detail", "") or ""),
                timestamp=str(row.get("timestamp", "") or ""),
                evidence_ref=str(row.get("evidence_ref", "") or ""),
            )
        )
    return tuple(steps)


def build_spatial_task_snapshot(
    graph: TaskWorkspaceAuthoring,
    *,
    saved: bool,
    battle_report: dict[str, Any] | None = None,
    battle_historical_override: bool = False,
    battle_provenance_warning: str = "",
    runtime_live: dict[str, Any] | None = None,
    focused_phase_id: str = "",
) -> SpatialTaskSnapshot:
    """Build a pure read-only spatial projection directly from Blueprint v2."""
    project = graph.project
    battle = battle_report if isinstance(battle_report, dict) and battle_report.get("run_id") else {}
    live = runtime_live if isinstance(runtime_live, dict) else {}
    running = bool(live.get("running", False))
    live_node = str(live.get("current_node", "") or "")
    live_state = str(live.get("state", "running" if running else "idle") or "idle")
    live_run_id = str(live.get("run_id", "") or "")

    outline = project.meta.get("task_outline")
    if isinstance(outline, dict) and outline.get("schema") == OUTLINE_SCHEMA:
        stages = tuple(OutlineStageProjection(
            row["stage_id"], row["order"], row["title"], row["goal"], tuple(row["hold_keys"]),
            tuple((name, exit_["label"], exit_["target_stage_id"]) for name, exit_ in row["exits"].items()),
            row["group_id"], row["filled"], row["stage_id"] == outline["entry_stage_id"],
        ) for row in sorted(outline["stages"], key=lambda row: row["order"]))
        return SpatialTaskSnapshot(
            mode="outline", project_name=project.name, saved=saved, goal_name="", goal_node_id="",
            node_count=len(project.nodes), edge_count=len(project.edges),
            instance_count=len(project.subblueprint_instances), running=running, live_state=live_state,
            live_run_id=live_run_id, live_node_id=live_node, outline_stages=stages,
        )

    goal_node = graph.goal()
    goal_name = str(goal_node.params.get("goal_name", "") or "") if goal_node else ""
    goal_node_id = goal_node.id if goal_node else ""

    all_watched = graph.watched_tasks("")
    all_flow = list(graph.flow_tasks())

    is_blank = (
        not project.nodes
        and not project.entry_node
        and not project.subblueprint_instances
    )
    has_phases_or_tasks = bool(graph.phases or all_watched or all_flow)
    # Distinguish: blank vs staged (real phases/tasks) vs partial (only goal markers / legacy custom graph)
    extra_goals = [n for n in graph.nodes.values() if n.spec == TASK_GOAL_SPEC_ID]
    is_partial = (
        not is_blank
        and not has_phases_or_tasks
        and (
            (goal_node is not None and len(project.nodes) > 5)
            or len(extra_goals) > 1
        )
    )
    if is_blank:
        mode = "blank"
    elif has_phases_or_tasks or (goal_node is not None and len(project.nodes) <= 5):
        mode = "staged"
    elif is_partial:
        mode = "partial"
    else:
        mode = "legacy"

    timeline = battle.get("timeline", ()) if battle else ()

    phase_items: list[PhaseOrganelle] = []
    for phase_id, phase_node in graph.phases.items():
        entry = graph.phase_entry(phase_id)
        invoke_id = graph.defaults.get(entry, "") if entry else ""
        direction = ""
        hold_ms = 0
        action_mode = "hold"
        default_execution_mode = "once"
        dry_run_only = True
        allow_real_input = False
        if invoke_id and invoke_id in graph.nodes:
            inv = graph.nodes[invoke_id]
            allow_real_input = bool(inv.params.get("allow_real_input", False))
            default_execution_mode = str(inv.params.get("default_execution_mode", "once") or "once")
            mod = graph._provider(invoke_id, "executor_bindings", TASK_MODULE_REFERENCE_SPEC_ID, "module_reference")
            if mod is not None:
                direction = str(mod.params.get("direction", "") or "")
                hold_ms = int(mod.params.get("hold_ms", 0) or 0)
                action_mode = str(mod.params.get("action_mode", "hold") or "hold")
                dry_run_only = bool(mod.params.get("dry_run_only", True))
        scope = str(phase_node.params.get("scope", "") or "")
        state_id = str(
            phase_node.params.get("state_id" if phase_node.spec == "state.set" else "to_state", "") or ""
        )
        switches = sum(
            1 for row in timeline
            if row.get("event") == "state_transition" and row.get("node_id") == phase_id
        )
        p_tasks = graph.watched_tasks(phase_id) if entry else []
        active_now = running and bool(live_node and live_node in {phase_id, entry, invoke_id})
        phase_items.append(
            PhaseOrganelle(
                phase_id=phase_id,
                title=_phase_title(graph, phase_id),
                scope=scope,
                state_id=state_id,
                default_entry=entry,
                invoke_id=invoke_id,
                direction=direction,
                hold_ms=hold_ms,
                dry_run_only=dry_run_only,
                allow_real_input=allow_real_input,
                is_supported_default=bool(entry and invoke_id),
                battle_switches=switches,
                task_count=len(p_tasks),
                active_now=active_now,
                action_mode=action_mode,
                default_execution_mode=default_execution_mode,
            )
        )

    valid_phase_ids = [item.phase_id for item in phase_items]
    active_phase_id = (
        focused_phase_id
        if focused_phase_id in valid_phase_ids
        else (valid_phase_ids[0] if valid_phase_ids else "")
    )

    def _build_watched_organelle(watcher, instance_id: str, owner_phase_id: str) -> TaskOrganelle:
        obs_node = graph.nodes.get(watcher.watch_node)
        obs_op = ""
        if obs_node and graph.registry.has(obs_node.spec):
            rt = graph.registry.get(obs_node.spec).runtime
            obs_op = rt.op if rt else ""
        obs_kind = _OBSERVER_KIND_LABELS.get(obs_op, obs_op or "观察器")
        t_phase_id, t_phase_title, check_id, check_label, fail_label = _find_return_anatomy(
            graph, watcher.target_node
        )
        metrics = summarize_watcher_battle(graph, battle, watcher.id, instance_id) if battle else None
        active_now = running and bool(
            live_node
            and (
                live_node in {watcher.watch_node, watcher.target_node, check_id}
                or (instance_id and live_node.startswith(instance_id))
            )
        )
        return TaskOrganelle(
            key=f"watcher:{watcher.id}",
            phase_id=owner_phase_id,
            kind="watched",
            name=str(watcher.name or watcher.id),
            watcher_id=watcher.id,
            observer_id=watcher.watch_node,
            observer_label=graph.labels.get(watcher.watch_node, watcher.watch_node),
            observer_kind=obs_kind,
            observer_resource_summary=_observer_resource_summary(graph, watcher.watch_node),
            handoff_node_id=str(watcher.target_node or ""),
            child_instance_id=instance_id,
            child_label=graph.labels.get(instance_id, "画布自定义流程" if not instance_id else instance_id),
            target_phase_id=t_phase_id,
            target_phase_title=t_phase_title,
            check_node_id=check_id,
            check_label=check_label,
            failure_exit_label=fail_label or "独立安全出口",
            interval_ms=int(watcher.interval_ms),
            stable_hits=int(watcher.stable_hits),
            cooldown_ms=int(watcher.cooldown_ms),
            priority=int(watcher.priority),
            enabled=bool(watcher.enabled),
            battle=metrics,
            active_now=active_now,
        )

    def _build_flow_organelle(node_id: str, instance_id: str, owner_phase_id: str) -> TaskOrganelle:
        obs_node = graph.nodes.get(node_id)
        obs_op = ""
        if obs_node and graph.registry.has(obs_node.spec):
            rt = graph.registry.get(obs_node.spec).runtime
            obs_op = rt.op if rt else ""
        return TaskOrganelle(
            key=f"flow:{node_id}",
            phase_id=owner_phase_id,
            kind="flow",
            name=graph.labels.get(node_id, node_id),
            watcher_id="",
            observer_id=node_id,
            observer_label=graph.labels.get(node_id, node_id),
            observer_kind=_OBSERVER_KIND_LABELS.get(obs_op, "到达时判断"),
            observer_resource_summary=_observer_resource_summary(graph, node_id),
            handoff_node_id="",
            child_instance_id=instance_id,
            child_label=graph.labels.get(instance_id, instance_id),
            target_phase_id="",
            target_phase_title="",
            check_node_id="",
            check_label="",
            failure_exit_label="节点画布默认出口",
            interval_ms=0,
            stable_hits=1,
            cooldown_ms=0,
            priority=50,
            enabled=True,
            battle=None,
            active_now=running and bool(live_node and (live_node == node_id or live_node.startswith(instance_id))),
        )

    tasks_by_phase_list: list[tuple[str, tuple[TaskOrganelle, ...]]] = []
    all_tasks_list: list[TaskOrganelle] = []
    seen_task_keys: set[str] = set()

    if phase_items:
        for idx, p in enumerate(phase_items):
            p_list: list[TaskOrganelle] = []
            for watcher, inst in graph.watched_tasks(p.phase_id):
                org = _build_watched_organelle(watcher, inst, p.phase_id)
                p_list.append(org)
                if org.key not in seen_task_keys:
                    all_tasks_list.append(org)
                    seen_task_keys.add(org.key)
            if idx == 0:
                for node_id, inst in all_flow:
                    org = _build_flow_organelle(node_id, inst, p.phase_id)
                    p_list.append(org)
                    if org.key not in seen_task_keys:
                        all_tasks_list.append(org)
                        seen_task_keys.add(org.key)
            p_list.sort(key=lambda item: (-item.priority, item.name))
            tasks_by_phase_list.append((p.phase_id, tuple(p_list)))
    else:
        p_list = [_build_watched_organelle(w, inst, "") for w, inst in all_watched]
        p_list.extend(_build_flow_organelle(nid, inst, "") for nid, inst in all_flow)
        p_list.sort(key=lambda item: (-item.priority, item.name))
        tasks_by_phase_list.append(("", tuple(p_list)))
        all_tasks_list.extend(p_list)

    active_tasks = next((items for pid, items in tasks_by_phase_list if pid == active_phase_id), ())

    # Partial anchors for old complex blueprints (strictly from real Blueprint nodes/instances)
    partial_anchors: list[PartialAnchorItem] = []
    if mode == "partial":
        for gnode in extra_goals[:8]:
            gtitle = str(gnode.params.get("goal_name") or gnode.title or gnode.id)
            partial_anchors.append(
                PartialAnchorItem(
                    node_id=gnode.id,
                    kind="goal",
                    title=gtitle,
                    subtitle=gnode.note[:64] if gnode.note else f"task.goal · {gnode.id}",
                )
            )
        for inst in project.subblueprint_instances[:6]:
            if inst.enabled:
                partial_anchors.append(
                    PartialAnchorItem(
                        node_id=inst.instance_id,
                        kind="subblueprint",
                        title=graph.labels.get(inst.instance_id, inst.instance_id),
                        subtitle=f"正式子蓝图实例 · {inst.definition_ref}",
                    )
                )

    resource_pods = tuple(
        ResourcePodItem(
            kind=kind,
            label=label,
            required=required,
            count=len(graph.resources_for(kind)),
        )
        for kind, label, required in _RESOURCE_LABELS
    )

    handoffs_map = battle.get("handoffs") if isinstance(battle.get("handoffs"), dict) else {}
    total_handoffs = sum(int(v or 0) for v in handoffs_map.values())
    total_releases = sum(
        1 for row in timeline
        if row.get("event") == "default_handoff_release" and row.get("release_confirmed") is True
    )
    total_resumes = sum(
        1 for row in timeline
        if row.get("event") == "default_handoff_return" and row.get("outcome") == "resume"
    )
    battle_state = str(battle.get("state") or battle.get("run_state") or "")
    battle_effect = str(battle.get("effect_state") or "")
    raw_release = battle.get("input_release")
    battle_input_release = raw_release if isinstance(raw_release, bool) else None
    battle_error = str(battle.get("error") or battle.get("terminal_reason") or "")

    phases_tuple = tuple(phase_items)
    all_tasks_tuple = tuple(all_tasks_list)
    causal_steps = (
        build_causal_steps_from_battle_report(graph, battle, phases_tuple, all_tasks_tuple)
        if battle else ()
    )

    return SpatialTaskSnapshot(
        mode=mode,
        project_name=str(project.name or "未命名蓝图"),
        saved=bool(saved),
        goal_name=goal_name,
        goal_node_id=goal_node_id,
        node_count=len(project.nodes),
        edge_count=len(project.edges),
        instance_count=len(project.subblueprint_instances),
        phases=phases_tuple,
        active_phase_id=active_phase_id,
        tasks_by_phase=tuple(tasks_by_phase_list),
        tasks=active_tasks,
        all_tasks=all_tasks_tuple,
        partial_anchors=tuple(partial_anchors),
        resources=resource_pods,
        battle_bound=bool(battle),
        battle_historical_override=bool(battle and battle_historical_override),
        battle_provenance_warning=str(battle_provenance_warning or ""),
        battle_run_id=str(battle.get("run_id", "") or ""),
        battle_run_state=battle_state,
        battle_effect_state=battle_effect,
        battle_input_release=battle_input_release,
        battle_total_handoffs=total_handoffs,
        battle_total_releases=total_releases,
        battle_total_resumes=total_resumes,
        battle_error=battle_error,
        causal_steps=causal_steps,
        running=running,
        live_state=live_state,
        live_run_id=live_run_id,
        live_node_id=live_node,
    )


# ---------------------------------------------------------------------------
# Deterministic Continuous Multi-Cell World Geometry
# ---------------------------------------------------------------------------
def compute_continuous_world_layout(snap: SpatialTaskSnapshot) -> dict[str, Any]:
    """Compute stable, non-overlapping continuous world coordinates for all cells.

    Every phase cell and every conditional task organelle occupies a fixed,
    deterministic position in the continuous world space so zooming/focusing
    glides smoothly into and out of cells without ever reshuffling layout.
    """
    if snap.mode == "outline":
        cards = {}
        y = 0.0
        for stage in snap.outline_stages:
            height = 98.0 + 22.0 * len(stage.exits)
            cards[stage.stage_id] = QRectF(-260, y, 490, height)
            y += height + 28
        return {"outline_cards": cards, "bounds": QRectF(-290, -30, 670, y + 32)}

    if snap.mode == "blank":
        membrane = QRectF(-380, -230, 760, 460)
        core = QRectF(-180, -110, 360, 184)
        res_rect = QRectF(-336, 108, 306, 84)
        safety_rect = QRectF(30, 108, 306, 84)
        return {
            "membrane": membrane,
            "core": core,
            "resources": res_rect,
            "safety": safety_rect,
            "bounds": membrane.adjusted(-48, -44, 48, 44),
        }

    if snap.mode in {"partial", "legacy"}:
        anchors = snap.partial_anchors
        cols = min(3, max(1, len(anchors)))
        rows = math.ceil(len(anchors) / cols) if anchors else 0
        anchor_h = rows * 76.0 + max(0, rows - 1) * 14.0 if rows else 0.0
        core_y = -190.0 if rows else -112.0
        core = QRectF(-270.0, core_y, 540.0, 154.0)
        anchor_rects: list[tuple[PartialAnchorItem, QRectF]] = []
        if anchors:
            card_w = 216.0
            gap_x = 16.0
            total_w = cols * card_w + (cols - 1) * gap_x
            start_x = -total_w * 0.5
            start_y = core.bottom() + 26.0
            for i, item in enumerate(anchors):
                r_idx, c_idx = divmod(i, cols)
                rect = QRectF(start_x + c_idx * (card_w + gap_x), start_y + r_idx * 90.0, card_w, 76.0)
                anchor_rects.append((item, rect))
        bottom_y = (core.bottom() + 34.0 + anchor_h + 18.0) if rows else (core.bottom() + 34.0)
        half_w = max(360.0, (cols * 232.0) * 0.5 + 48.0)
        res_rect = QRectF(-half_w + 32.0, bottom_y, half_w - 48.0, 78.0)
        safety_rect = QRectF(16.0, bottom_y, half_w - 48.0, 78.0)
        membrane = QRectF(-half_w, core.top() - 40.0, half_w * 2.0, (safety_rect.bottom() + 30.0) - (core.top() - 40.0))
        return {
            "membrane": membrane,
            "core": core,
            "partial_anchors": anchor_rects,
            "resources": res_rect,
            "safety": safety_rect,
            "bounds": membrane.adjusted(-48, -44, 48, 44),
        }

    # Continuous Multicellular Staged Space:
    # Each Phase lives as its own full cellular chamber arranged horizontally in
    # world space, containing its own Default Behavior Nucleus and orbital
    # Conditional Task Organelles. Zooming out shows the whole organism; zooming
    # or clicking into a Phase glides smoothly into that cell's interior;
    # zooming deeper into an Organelle opens its 4-stage internal anatomy!
    phase_cells: dict[str, dict[str, Any]] = {}
    phase_gap = 120.0
    cursor_x = 0.0

    phases = snap.phases
    if not phases:
        # Staged blueprint with goal (and optional flow tasks) before first phase is added
        flow_tasks = snap.phase_tasks("")
        cell_w = 720.0
        cell_h = max(360.0, len(flow_tasks) * 136.0 + 140.0)
        cell_rect = QRectF(-cell_w * 0.5, -cell_h * 0.5, cell_w, cell_h)
        nucleus_center = QPointF(cell_rect.left() + 170.0, cell_rect.center().y())
        nucleus_r = 96.0
        task_rects: dict[str, QRectF] = {}
        t_y = cell_rect.top() + 68.0
        for t in flow_tasks:
            task_rects[t.key] = QRectF(cell_rect.left() + 340.0, t_y, 336.0, 114.0)
            t_y += 134.0
        phase_cells[""] = {
            "rect": cell_rect,
            "nucleus_center": nucleus_center,
            "nucleus_r": nucleus_r,
            "nucleus_rect": QRectF(nucleus_center.x() - nucleus_r, nucleus_center.y() - nucleus_r, nucleus_r * 2, nucleus_r * 2),
            "tasks": task_rects,
            "add_task": None,
        }
        cells_left, cells_right = cell_rect.left(), cell_rect.right()
        cells_top, cells_bottom = cell_rect.top(), cell_rect.bottom()
    else:
        raw_cells: list[tuple[str, float, float, tuple[TaskOrganelle, ...], bool]] = []
        for p in phases:
            ptasks = snap.phase_tasks(p.phase_id)
            can_add = bool(p.is_supported_default and p.scope and p.scope != "global")
            slot_count = len(ptasks) + (1 if can_add else 0)
            stack_h = max(250.0, len(ptasks) * 138.0 + (78.0 if can_add else 0.0) + max(0, slot_count - 1) * 14.0)
            cell_h = max(364.0, stack_h + 112.0)
            cell_w = 736.0
            raw_cells.append((p.phase_id, cell_w, cell_h, ptasks, can_add))

        total_w = sum(c[1] for c in raw_cells) + phase_gap * max(0, len(raw_cells) - 1)
        cursor_x = -total_w * 0.5
        cells_top = 0.0
        cells_bottom = 0.0
        for idx, (pid, cw, ch, ptasks, can_add) in enumerate(raw_cells):
            rect = QRectF(cursor_x, -ch * 0.5, cw, ch)
            cells_top = min(cells_top, rect.top()) if idx > 0 else rect.top()
            cells_bottom = max(cells_bottom, rect.bottom()) if idx > 0 else rect.bottom()

            nucleus_center = QPointF(rect.left() + 168.0, rect.center().y() + 8.0)
            nucleus_r = 102.0
            nucleus_rect = QRectF(
                nucleus_center.x() - nucleus_r,
                nucleus_center.y() - nucleus_r,
                nucleus_r * 2.0,
                nucleus_r * 2.0,
            )

            task_w = 344.0
            task_h = 124.0
            task_gap = 20.0
            add_h = 56.0
            total_stack = len(ptasks) * task_h + max(0, len(ptasks) - 1) * task_gap + ((task_gap + add_h) if can_add else 0.0)
            ty = rect.center().y() - total_stack * 0.5 + 10.0
            mid_y = rect.center().y()
            task_rects = {}
            for t in ptasks:
                norm = (ty + task_h * 0.5 - mid_y) / max(180.0, total_stack * 0.6)
                arc_dx = -16.0 * (norm * norm)
                task_rects[t.key] = QRectF(rect.left() + 354.0 + arc_dx, ty, task_w, task_h)
                ty += task_h + task_gap

            add_task_rect = QRectF(rect.left() + 354.0, ty, task_w, add_h) if can_add else None

            phase_cells[pid] = {
                "rect": rect,
                "nucleus_center": nucleus_center,
                "nucleus_r": nucleus_r,
                "nucleus_rect": nucleus_rect,
                "tasks": task_rects,
                "add_task": add_task_rect,
            }
            cursor_x += cw + phase_gap
        cells_left = -total_w * 0.5
        cells_right = total_w * 0.5

    # Outer Organism Membrane wrapping Goal Crest + Left Resource Pod + All Phase Cells + Bottom Safety Floor
    res_w = 186.0
    res_rect = QRectF(cells_left - res_w - 42.0, -112.0, res_w, 224.0)

    goal_y = cells_top - 104.0
    goal_rect = QRectF(res_rect.left(), goal_y, 310.0, 58.0)
    add_phase_rect = QRectF(goal_rect.right() + 20.0, goal_y + 8.0, 132.0, 42.0)

    safety_y = max(cells_bottom, res_rect.bottom()) + 40.0
    safety_rect = QRectF(res_rect.left(), safety_y, (cells_right - res_rect.left()), 64.0)

    membrane = QRectF(
        res_rect.left() - 42.0,
        goal_y - 38.0,
        (cells_right + 42.0) - (res_rect.left() - 42.0),
        (safety_rect.bottom() + 34.0) - (goal_y - 38.0),
    )

    return {
        "membrane": membrane,
        "goal": goal_rect,
        "add_phase": add_phase_rect,
        "resources": res_rect,
        "phase_cells": phase_cells,
        "safety": safety_rect,
        "bounds": membrane.adjusted(-48.0, -40.0, 48.0, 40.0),
    }


__all__ = [
    "CausalStepProjection",
    "PartialAnchorItem",
    "PhaseOrganelle",
    "ResourcePodItem",
    "SpatialTaskSnapshot",
    "TaskOrganelle",
    "build_causal_steps_from_battle_report",
    "build_spatial_task_snapshot",
    "compute_continuous_world_layout",
]
