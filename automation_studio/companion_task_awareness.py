"""Read-only, path-free task facts for companion conversations and narration."""
from __future__ import annotations

from pathlib import PureWindowsPath
from statistics import mean
from typing import TYPE_CHECKING

from automation_studio.product_run_viewmodel import TERMINAL_LIFECYCLE_STATES
from automation_studio.run_health_summary import EFFECT_STATE_LABELS, public_task_progress, task_progress_headline
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text

if TYPE_CHECKING:
    from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository


MAX_TASK_CONTEXT_CHARS = 1400
_RUN_LIMIT = 5
_CAPABILITY_LIMIT = 12
_RUN_LABELS = {
    "CREATED": "待启动", "COMPILING": "编译中", "MATERIALIZING": "准备中", "READY": "就绪",
    "RUNNING": "运行中", "PAUSED": "已暂停", "STOPPING": "正在停止",
    "SUCCEEDED": "执行结束", "COMPLETED": "执行结束", "FAILED": "失败",
    "CANCELLED": "已取消", "STOPPED": "已停止", "TIMEOUT": "超时", "TIMED_OUT": "超时",
}


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _fact(value: object, limit: int) -> str:
    text = bounded_failure_summary_text(value)
    return _short("路径已隐藏" if text == "[path redacted]" else text, limit)


def companion_run_location(progress, failure) -> str:
    stages = progress.get("stages") or ()
    location = []
    if progress.get("overall_verdict") != "achieved":
        last = next((stage for stage in reversed(stages) if stage["execution_state"] != "not_started"), None)
        if last and (label := _fact(last.get("label") or last.get("stage_id"), 24)):
            state = "停在" if last["execution_state"] in {"failed", "interrupted"} else "最近阶段"
            location.append(f"{state}第 {last['round_index']} 轮 {label}")
    failure = dict(failure or ())
    if node := _fact(failure.get("node_id"), 24):
        location.append(f"失败节点 {node}")
    if code := _fact(failure.get("node_error_code"), 32):
        location.append(code)
    return " · ".join(location)


def _recognition_node(health, *, near_miss_only=False):
    health = dict(health or ())
    nodes = [(node, dict(stats)) for node, stats in dict(health.get("node_stats") or ()).items()]
    if near_miss_only:
        nodes = [(node, stats) for node, stats in nodes if stats["near_miss_count"]]
    return min(nodes, key=lambda row: (not row[1]["near_miss_count"], row[1]["min_score"], row[0]), default=None)


def companion_recognition_note(health, *, near_miss_only=False) -> str:
    sample = _recognition_node(health, near_miss_only=near_miss_only)
    if sample is None:
        return ""
    node, stats = sample
    node = _fact(node, 22)
    score = stats["min_score"]
    if count := stats["near_miss_count"]:
        return f"识别近失 {node} {count} 次，节点最低分 {score:.2f}"
    return f"识别最低分 {score:.2f}（{node}）"


def companion_run_event_facts(receipt, recognition_health) -> dict:
    """Project the terminal facts shared by Studio and Resident narration."""
    verification = dict(receipt.get("semantic_verification") or ())
    cleanup = dict(receipt.get("terminal_cleanup_receipt") or ())
    failure = dict(receipt.get("failure_provenance") or ())
    effect = verification.get("state")
    near_misses = {}
    if sample := _recognition_node(recognition_health, near_miss_only=True):
        node, stats = sample
        near_misses[_fact(node, 22)] = {key: stats[key] for key in ("near_miss_count", "min_score")}
    return {
        "task_progress": public_task_progress(receipt.get("task_progress")),
        "effect_state": effect if effect in EFFECT_STATE_LABELS else "UNVERIFIED",
        "recognition_health": {"node_stats": near_misses},
        "failure_provenance": {
            key: _fact(failure[key], limit)
            for key, limit in (("node_id", 24), ("node_error_code", 32)) if key in failure
        },
        "cleanup_complete": cleanup.get("cleanup_complete"),
        "terminal_input_release_confirmed": cleanup.get("terminal_input_release_confirmed"),
    }


def _run_name(row) -> str:
    return row.get("project_name") or PureWindowsPath(row.get("source_blueprint_path") or "").stem


def _recent_runs(controller: KoyoriDesktopShellController) -> list[dict]:
    from automation_studio.run_reports import read_recent_canonical_run_summaries, summarize_canonical_run_record
    from automation_studio.run_storage_settings import resolve_canonical_run_output_dir

    active, completed = [], []
    try:
        for run_id in controller.active_run_ids()[:_RUN_LIMIT]:
            snapshot = controller.run_snapshot(run_id=run_id)
            if snapshot["found"] and (run := snapshot["run"])["lifecycle_state"] not in TERMINAL_LIFECYCLE_STATES:
                active.append(summarize_canonical_run_record(
                    {"run_id": run["run_id"], "project_name": run["project_name"],
                     "source_blueprint_path": run["source_blueprint_path"], "task_progress": run.get("task_progress"),
                     "source_blueprint_sha256": run.get("source_blueprint_sha256", ""),
                     **dict(run.get("receipt_summary") or ())},
                    dict(run.get("result_summary") or ()), lifecycle_state=run["lifecycle_state"],
                ))
        completed = controller.completed_run_summaries()
    except (OSError, RuntimeError, ValueError):
        pass  # Resident is optional. The archive can still answer.
    try:
        archived = read_recent_canonical_run_summaries(resolve_canonical_run_output_dir(), limit=30)
    except (OSError, ValueError):
        archived = []

    by_id = {row["run_id"]: row for row in archived}
    for row in completed:
        archived_row = by_id.get(row["run_id"], {})
        by_id[row["run_id"]] = {
            **row, "recognition_health": row["recognition_health"] or archived_row.get("recognition_health"),
        }
    history = sorted(by_id.values(), key=lambda row: row["finished_at"], reverse=True)
    return [row for row in active if row["run_id"] not in by_id] + history


def _run_lines(rows) -> list[str]:
    from automation_studio.run_reports import completed_run_durations, duration_group, estimate_from_history

    durations = completed_run_durations(rows)

    lines = []
    for row in rows[:_RUN_LIMIT]:
        name = _run_name(row)
        mode = "干跑" if row["dry_run"] else "实跑" if row["real_input"] else ""
        progress = public_task_progress(row["task_progress"])
        times = durations.get(duration_group(row), ())
        progress = estimate_from_history(progress, times)
        lines.append(_short(" · ".join(filter(None, (
            _fact(name, 26) or "蓝图名称暂无记录", _fact(row["run_id"], 24), mode,
            _RUN_LABELS.get(row["run_state"].upper(), _fact(row["run_state"], 16)),
            f"耗时 {row['elapsed_ms'] / 1000:.2f} 秒" if row["elapsed_ms"] is not None else "",
            f"近 {len(times)} 次平均 {mean(times) / 1000:.2f} 秒" if len(times) > 1 else "暂无均耗",
            task_progress_headline(progress, row["effect_state"] if row["finished_at"] else ""),
            companion_run_location(progress, row["failure_provenance"]),
            companion_recognition_note(row["recognition_health"]),
        ))), 210))
    return lines or ["暂无记录"]


def missing_task_step(summary):
    missing = {m["item_id"] for m in summary.get("missing_capabilities", ())}
    return next((row["title"] for row in summary.get("remaining_subtasks", ())
                 if row["item_id"] in missing or (not row.get("skill_binding") and
                     row["completion_kind"] in {"ACTION_VERIFIED", "ACTION_THEN_SCENE"})), "")


def task_agenda_text(summary):
    parts = [f"任务议程 {_fact(summary.get('plan_title') or summary.get('plan_id'), 28)}",
             f"已验证 {summary['verified_count']}/{summary['total_subtasks']}"]
    if cur := summary.get("current_item"):
        parts.append(f"当前 {_fact(cur.get('title'), 24)}({cur.get('state')})")
    parts.append(f"效果 {summary.get('last_effect_state') or 'UNVERIFIED'}")
    state = summary.get("reconciliation_state")
    if summary.get("manual_confirmation_required") or state == "MANUAL_CONFIRM_REQUIRED_UNKNOWN_SIDE_EFFECT":
        parts.append("中断后副作用不确定，需人工确认")
    if summary.get("unresolved_side_effects"):
        parts.append("重启后仍待确认，已阻止重复执行")
    if confirmed := summary.get("user_confirmed_subtasks"):
        parts.append(f"另有 {len(confirmed)} 项由用户确认生效，不计为已验证")
    if ids := summary.get("regressed_items"):
        names = [_fact(r["title"], 18) for r in summary["remaining_subtasks"] if r["item_id"] in ids]
        parts.append(f"世界状态回退待修 {len(ids)} 项（需重做）" + "、".join(names[:3]))
    note = {"HISTORICAL_VERIFIED_RETAINED": "历史已验证成果已保留",
            "RECONCILED_ALREADY_APPLIED": "对账确认动作已生效",
            "RECONCILED_NOT_APPLIED_RETRY_ALLOWED": "对账确认未生效，允许重试"}.get(state)
    if note:
        parts.append(note)
    if title := missing_task_step(summary):
        parts.append("缺能力 " + _fact(title, 24))
    if miss := next((m for m in summary.get("missing_capabilities", ()) if m["capability_id"]), None):
        parts.append(f"缺能力 {_fact(miss['capability_id'], 24)}@{_fact(miss['revision'], 16)}")
    if summary.get("stop_reason"):
        reason = summary["stop_reason"]
        if reason in ("NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS", "B2_PRACTICE_GOAL_INTENT_UNRESOLVED"):
            parts.append("缺少可用技能，请在任务议程检查可逆探索授权")
        elif reason == "EXPLORATION_REVIEW_REQUIRED":
            parts.append("探索结束，请检查待审提案，尚未批准")
        else:
            parts.append("停因 " + _fact(reason, 36))
    return " · ".join(parts)


def read_companion_task_context(
    controller: KoyoriDesktopShellController,
    *,
    registry: LearnedCapabilityRegistryRepository,
    proposals: BlueprintPatchProposalStore,
    practice_session: dict | None = None,
) -> str:
    """Read the current context on the chat worker. Keep no local run history."""
    lines = ["最近运行", *_run_lines(_recent_runs(controller))]
    session = practice_session if isinstance(practice_session, dict) else None
    if session is None:
        getter = getattr(controller, "practice_session_status", None)
        if callable(getter):
            try:
                raw = getter()
                if isinstance(raw, dict) and raw.get("available") is not False and raw.get("session_id"):
                    session = raw
            except (OSError, RuntimeError, ValueError):
                session = None
    if session and session.get("session_id"):
        state = _fact(session.get("state") or "UNKNOWN", 20)
        reason = _fact(session.get("reason") or "", 48)
        actions = int(session.get("action_count", 0) or 0)
        failures = int(session.get("failure_count", 0) or 0)
        lines.append(f"自主目标会话 {state} · 动作 {actions} · 失败 {failures}" + (f" · {reason}" if reason else ""))
    state_dir = getattr(controller, "state_dir", None)
    if state_dir:
        try:
            from automation_studio.project_task_agenda import read_active_project_task_summary
            agenda_summary = read_active_project_task_summary(state_dir, registry=registry, practice_session=session)
            if agenda_summary.get("available"):
                lines.append(_short(task_agenda_text(agenda_summary), 260))
        except (OSError, RuntimeError, ValueError):
            pass
    try:
        approved = [entry for entry in registry.synchronize(persist=False)["entries"]
                    if entry.get("enabled", True) and entry["admission_state"] == "approved"]
        visible = approved[:_CAPABILITY_LIMIT]
        name_limit = min(64, 240 // max(1, len(visible)) - 1)
        names = "、".join(_fact(entry["display_name"], name_limit) for entry in visible)
        lines.append(f"已批准能力 {len(approved)} 项 · {names or '暂无记录'}")
    except (OSError, ValueError):
        lines.append("已批准能力 · 暂无记录")
    try:
        pending = proposals.count_pending()
        lines.append(f"待审外部提案 {pending} 条" if pending else "待审外部提案 0 条 · 暂无记录")
    except (OSError, ValueError, KeyError, TypeError):
        lines.append("待审外部提案 · 暂无记录")
    return "\n".join(lines)[:MAX_TASK_CONTEXT_CHARS]
