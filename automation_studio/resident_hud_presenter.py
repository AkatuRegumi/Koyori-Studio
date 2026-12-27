from __future__ import annotations

"""Deterministic human-readable presentation of Resident State Projection facts.

This module localizes state/fact *codes* and projects bounded live activity
telemetry into concise, human-scannable HUD fields. It never asks a model to
explain why Koyori acted. The source of truth remains resident_state_projection_v0_1
plus the read-only live activity feed.
"""

from dataclasses import dataclass
import time
from typing import Any, Mapping

from automation_studio.hud_live_activity import clean_blueprint_title, clean_node_label


STATE_LABELS_ZH_CN = {
    "IDLE": "待机",
    "OBSERVING": "观察中",
    "LEARNING": "学习中",
    "THINKING": "思考中",
    "RUNNING": "执行中",
    "PAUSED": "已暂停",
    "STOPPING": "停止中",
    "QUARANTINED": "安全隔离",
    "SHUTTING_DOWN": "正在休眠",
    "STOPPED": "已停止",
    "OFFLINE": "未连接",
}

FACT_SUMMARY_ZH_CN = {
    "CANONICAL_SAFETY_QUARANTINED": "安全隔离已触发",
    "PRESERVE_SAFETY": "优先保持安全，不接受新的执行",
    "WAIT_FOR_OPERATOR_RECOVERY": "等待安全状态恢复",
    "HOST_LIFECYCLE_STOP": "后台驻场正在停止",
    "ORDERLY_SHUTDOWN": "完成正常退出",
    "CANONICAL_CLEANUP": "清理观察与运行状态",
    "REQUEST_MATERIALIZATION_ACTIVE": "正在处理一个正式请求",
    "MATERIALIZE_TYPED_REQUEST": "把请求整理为正式可执行事实",
    "REQUEST_PREFLIGHT_OR_AUTHORING": "正在验证或生成任务蓝图",
    "CANONICAL_RUN_ADMITTED": "一个正式任务正在运行",
    "COMPLETE_NATURAL_LANGUAGE_REQUEST": "完成当前自然语言任务",
    "EXECUTE_SAVED_BLUEPRINT": "执行当前提交的蓝图",
    "COMPLETE_CANONICAL_RUN": "完成当前正式运行",
    "WAITING_WHILE_PAUSED": "任务已暂停，等待继续或停止",
    "CANONICAL_RUN_STOPPING": "正在完成停止与清理",
    "LATEST_CANONICAL_RUN_FACT": "正在推进当前正式任务",
    "CANONICAL_RUN_ACTIVE": "正在执行当前正式任务",
    "RESIDENT_OBSERVATION_ACTIVE": "后台环境观察正在工作",
    "MAINTAIN_ENVIRONMENT_CONTEXT": "保持桌面环境上下文新鲜",
    "READ_ONLY_OBSERVATION": "只观察，不发送输入",
    "NO_ACTIVE_REQUEST_OR_RUN": "当前没有正在处理的任务",
    "AWAIT_TYPED_REQUEST": "等待新的请求",
    "IDLE_NO_EXECUTION": "保持待机，不主动发送输入",
}

_ACTION_ICONS = {
    "click": "🖱",
    "double_click": "🖱",
    "drag": "↗",
    "scroll": "↕",
    "move_relative": "◎",
    "key": "⌨",
    "hotkey": "⌨",
    "text": "⌨",
    "match": "🎯",
    "ocr": "🔎",
}

_LIVE_ACTIVITY_STALE_MS = 15_000
_RECENT_DISPLAY_RETENTION_MS = 10_000


@dataclass(frozen=True)
class ResidentHudView:
    state: str
    state_label: str
    why: str
    intent: str
    action: str
    detail: str
    revision_signature: str
    connected: bool
    warning: str = ""
    headline: str = ""
    subline: str = ""
    mode_badge: str = ""
    progress_badge: str = ""
    recent_actions: tuple[dict[str, Any], ...] = ()
    markers: tuple[dict[str, Any], ...] = ()


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _display_fact(value: Any) -> str:
    fact = _mapping(value)
    code = str(fact.get("code", "") or "")
    summary = FACT_SUMMARY_ZH_CN.get(code) or str(fact.get("summary", "") or code or "—")
    detail = str(fact.get("detail", "") or "").strip()
    # Keep detail short and factual. Long trace/error details belong in diagnostics.
    if detail and len(detail) <= 96 and detail.lower() != summary.lower():
        return f"{summary} · {detail}"
    return summary


def _format_duration_short(elapsed_ms: int) -> str:
    seconds = max(0, int(elapsed_ms) // 1000)
    if seconds < 60:
        return f"{seconds}s"
    minutes, rem = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m{rem:02d}s" if minutes < 10 else f"{minutes}m"
    hours, mins = divmod(minutes, 60)
    return f"{hours}h{mins:02d}m"


def _extract_live_context(
    live_activity: Mapping[str, Any] | None,
    *,
    now_ms: int,
) -> tuple[dict[str, Any], tuple[dict[str, Any], ...], tuple[dict[str, Any], ...], int]:
    activity = _mapping(live_activity)
    if not activity:
        return {}, (), (), 0
    updated_at_ms = int(activity.get("updated_at_ms", 0) or 0)
    age_ms = (now_ms - updated_at_ms) if updated_at_ms > 0 else 0
    run_info = _mapping(activity.get("run"))
    run_active = bool(run_info.get("active", False)) and (updated_at_ms == 0 or age_ms <= _LIVE_ACTIVITY_STALE_MS)
    if not run_active:
        run_info = {**run_info, "active": False} if run_info else {}

    recent_raw = activity.get("recent", ())
    recent_items: list[dict[str, Any]] = []
    if isinstance(recent_raw, (list, tuple)):
        for item in reversed(recent_raw):
            if not isinstance(item, Mapping):
                continue
            ts_ms = int(item.get("ts_ms", 0) or 0)
            if not run_active and ts_ms > 0 and (now_ms - ts_ms) > _RECENT_DISPLAY_RETENTION_MS:
                continue
            kind = str(item.get("kind", "") or "")
            label = str(item.get("label", "") or "").strip()
            if not label:
                continue
            detail = str(item.get("detail", "") or "").strip()
            recent_items.append(
                {
                    "seq": int(item.get("seq", 0) or 0),
                    "kind": kind,
                    "icon": _ACTION_ICONS.get(kind, "•"),
                    "label": label,
                    "detail": detail,
                    "ok": bool(item.get("ok", True)),
                    "ts_ms": ts_ms,
                }
            )
            if len(recent_items) >= 3:
                break

    markers_raw = activity.get("markers", ())
    markers_items: list[dict[str, Any]] = []
    if isinstance(markers_raw, (list, tuple)):
        for item in markers_raw:
            if not isinstance(item, Mapping):
                continue
            ts_ms = int(item.get("ts_ms", 0) or 0)
            ttl_ms = max(250, int(item.get("ttl_ms", 900) or 900))
            if ts_ms > 0 and (now_ms - ts_ms) > ttl_ms + 300:
                continue
            markers_items.append(dict(item))
    return run_info, tuple(recent_items), tuple(markers_items), updated_at_ms


def _progress_badge(run_info: Mapping[str, Any]) -> str:
    target_rounds = int(run_info.get("target_rounds", 0) or 0)
    current_round = int(run_info.get("current_round", 0) or 0)
    if target_rounds > 1 and current_round > 0:
        return f"{min(current_round, target_rounds)}/{target_rounds}轮"
    elapsed_ms = int(run_info.get("elapsed_ms", 0) or 0)
    if elapsed_ms >= 1000:
        return _format_duration_short(elapsed_ms)
    return ""


def present_resident_state(
    projection: Mapping[str, Any],
    learning_status: Mapping[str, Any] | None = None,
    live_activity: Mapping[str, Any] | None = None,
    *,
    now_ms: int | None = None,
) -> ResidentHudView:
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    payload = _mapping(projection)
    learning = _mapping(learning_status)
    state = str(payload.get("state", "OFFLINE") or "OFFLINE").upper()
    warnings = payload.get("warnings", [])
    warning = ""
    if isinstance(warnings, (list, tuple)) and warnings:
        warning = str(warnings[0] or "")
        if len(warning) > 120:
            warning = warning[:117] + "…"
    detail_parts: list[str] = []
    run_id = str(payload.get("active_run_id", "") or "")
    if run_id:
        detail_parts.append(f"Run {run_id}")
    observation_mode = str(payload.get("observation_mode", "") or "")
    if observation_mode and observation_mode != "DISABLED":
        detail_parts.append(f"观察 {observation_mode}")
    capture_profile = str(payload.get("capture_profile", "") or "").upper()
    capture_backend = str(payload.get("capture_backend_id", "") or "")
    if capture_profile and capture_profile != "NONE":
        capture_text = f"捕获 {capture_profile}"
        if capture_backend:
            capture_text += f" / {capture_backend}"
        detail_parts.append(capture_text)
    base_why = _display_fact(payload.get("why"))
    base_intent = _display_fact(payload.get("intent"))
    base_action = _display_fact(payload.get("action"))
    revision_signature = str(payload.get("revision_signature", "") or "")

    run_info, recent_actions, markers, live_updated_ms = _extract_live_context(live_activity, now_ms=now)
    live_run_active = bool(run_info.get("active", False))

    mode_badge = ""
    progress_badge = ""
    headline = ""
    subline = ""

    if bool(learning.get("armed", False)):
        mode = str(learning.get("mode", "") or "")
        session_id = str(learning.get("session_id", "") or "")
        eligibility = _mapping(learning.get("eligibility"))
        learning_state = str(learning.get("state", "") or eligibility.get("state", "") or "ACTIVE").upper()
        provenance = _mapping(learning.get("provenance"))
        demonstration_intent = str(provenance.get("demonstration_intent", "") or "").strip()
        orchestration = _mapping(learning.get("orchestration"))
        recording = _mapping(orchestration.get("human_demonstration_recording"))
        recording_active = bool(recording.get("active", False))
        state = "LEARNING"
        mode_badge = "学习"
        if mode == "manual_supervised":
            base_why = "手动学习会话已由操作者显式开启"
            base_intent = demonstration_intent or "收集当前目标的人类演示证据"
            if recording_active:
                base_action = "正在记录目标前台的人类演示"
                headline = demonstration_intent or "正在记录你的演示操作"
                subline = "已开启录制 · 完成后可整理成能力"
            elif learning_state == "PAUSED":
                base_action = "目标暂不满足学习门槛，录制已暂停"
                headline = demonstration_intent or "学习录制已暂停"
                subline = "切回目标窗口后自动继续"
            else:
                base_action = "等待目标进入可记录状态"
                headline = demonstration_intent or "等待开始记录演示"
        else:
            base_why = "学习会话正在运行"
            base_intent = demonstration_intent or "收集受策略约束的学习证据"
            base_action = "正在观察符合学习策略的环境状态"
            headline = demonstration_intent or "正在学习观察环境"
        if session_id:
            detail_parts.insert(0, f"学习 Session {session_id}")
        revision_signature = (
            f"{revision_signature}|learning:{mode}:{learning_state}:{session_id}:{int(recording_active)}:{demonstration_intent}"
        )
    else:
        if state in {"IDLE", "OBSERVING"} and live_run_active:
            state = "RUNNING"
        intent_facts = _mapping(_mapping(payload.get("intent")).get("facts"))
        action_facts = _mapping(_mapping(payload.get("action")).get("facts"))
        task_title = (
            str(run_info.get("title", "") or "").strip()
            or clean_blueprint_title(
                str(intent_facts.get("project_name", "") or ""),
                str(intent_facts.get("blueprint_path", "") or ""),
            )
            or str(_mapping(payload.get("intent")).get("detail", "") or "").strip()
        )
        current_node = str(run_info.get("current_node", "") or "").strip() or clean_node_label(
            str(action_facts.get("node_id", "") or "")
        )

        if state == "QUARANTINED":
            headline = "安全隔离 · 已停止全部键鼠操作"
            reason = str(_mapping(payload.get("why")).get("detail", "") or "").strip()
            subline = f"原因：{reason}" if reason else "请到 Home 核验并手动恢复"
        elif state == "RUNNING":
            headline = task_title or "正在执行任务"
            if run_info:
                mode_badge = "演练" if run_info.get("dry_run") else ("实操" if run_info.get("real_input") else "")
                progress_badge = _progress_badge(run_info)
            if current_node and not recent_actions:
                subline = f"当前节点 · {current_node}"
        elif state == "PAUSED":
            headline = f"已暂停 · {task_title}" if task_title else "任务已暂停"
            subline = "等待继续或停止"
        elif state == "STOPPING":
            headline = "正在安全停机并确认释键…"
            subline = task_title
        elif state == "THINKING":
            headline = "正在整理任务与方案…"
        elif state == "OBSERVING":
            headline = "留意桌面中（只看不动）"
        elif state in {"SHUTTING_DOWN", "STOPPED"}:
            headline = "后台服务正在停止" if state == "SHUTTING_DOWN" else "后台服务已停止"
        else:
            headline = "待机中 · 等待你的指令"

    if live_updated_ms or recent_actions or markers:
        latest_seq = recent_actions[0]["seq"] if recent_actions else 0
        latest_marker_seq = markers[-1].get("seq", 0) if markers else 0
        revision_signature = (
            f"{revision_signature}|live:{state}:{int(live_run_active)}:{mode_badge}:{progress_badge}"
            f":{latest_seq}:{latest_marker_seq}:{len(recent_actions)}:{len(markers)}"
        )

    return ResidentHudView(
        state=state,
        state_label=STATE_LABELS_ZH_CN.get(state, state),
        why=base_why,
        intent=base_intent,
        action=base_action,
        detail="  ·  ".join(detail_parts),
        revision_signature=revision_signature,
        connected=True,
        warning=warning,
        headline=headline,
        subline=subline,
        mode_badge=mode_badge,
        progress_badge=progress_badge,
        recent_actions=recent_actions,
        markers=markers,
    )


def offline_hud_view(
    detail: str = "Resident IPC 未连接",
    live_activity: Mapping[str, Any] | None = None,
    *,
    now_ms: int | None = None,
) -> ResidentHudView:
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    run_info, recent_actions, markers, _ = _extract_live_context(live_activity, now_ms=now)
    if bool(run_info.get("active", False)):
        title = str(run_info.get("title", "") or "").strip() or "正在执行任务"
        mode_badge = "演练" if run_info.get("dry_run") else ("实操" if run_info.get("real_input") else "")
        progress_badge = _progress_badge(run_info)
        current_node = str(run_info.get("current_node", "") or "").strip()
        latest_seq = recent_actions[0]["seq"] if recent_actions else 0
        latest_marker_seq = markers[-1].get("seq", 0) if markers else 0
        return ResidentHudView(
            state="RUNNING",
            state_label=STATE_LABELS_ZH_CN["RUNNING"],
            why="检测到本机蓝图或外部任务正在执行",
            intent=title,
            action=recent_actions[0]["label"] if recent_actions else "正在执行任务",
            detail=str(detail or ""),
            revision_signature=f"direct:{title}:{mode_badge}:{progress_badge}:{latest_seq}:{latest_marker_seq}",
            connected=False,
            headline=title,
            subline=(f"当前节点 · {current_node}" if current_node and not recent_actions else ""),
            mode_badge=mode_badge,
            progress_badge=progress_badge,
            recent_actions=recent_actions,
            markers=markers,
        )
    return ResidentHudView(
        state="OFFLINE",
        state_label=STATE_LABELS_ZH_CN["OFFLINE"],
        why="没有连接到正在运行的コヨリ Resident",
        intent="等待后台驻场启动",
        action="不会发送任何输入",
        detail=str(detail or ""),
        revision_signature="offline",
        connected=False,
        headline="后台未连接",
        subline="启动 Koyori Home 后自动连接",
        recent_actions=recent_actions,
        markers=markers,
    )


__all__ = [
    "STATE_LABELS_ZH_CN",
    "FACT_SUMMARY_ZH_CN",
    "ResidentHudView",
    "present_resident_state",
    "offline_hud_view",
]
