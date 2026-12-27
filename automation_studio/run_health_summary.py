"""Bounded Run health projection shared by Workbench and the MCP gateway."""
from collections import Counter
from collections.abc import Mapping
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.runtime_plan.task_progress import MAX_TASK_PROGRESS_STAGES


NAVIGATION_NODES = {"player_seen", "door_seen", "minimap_route", "move"}
NAVIGATION_OPS = {"minimap_grid_route": "minimap_route", "continuous_move_to_task": "move"}
MINIMAP_HITS = ("route_ready", "arrived", "success")
MINIMAP_FAILURES = ("failure", "unreachable", "unavailable")
EFFECT_STATE_LABELS = {
    "VERIFIED": "已验证", "REJECTED": "验证未通过", "UNVERIFIED": "效果未证实", "UNKNOWN": "证据不足",
}
_TASK_VERDICTS = {
    "achieved": "目标效果已验证", "executed_unverified": "执行结束，效果未证实",
    "partial": "部分完成", "failed": "失败", "interrupted": "已中断",
}
_RECOVERY_OUTCOMES = {
    "budget_exhausted": "恢复预算耗尽", "retry_limit_exhausted": "步骤重试次数用尽",
    "verified_after_recovery": "经恢复后已验证完成",
}


def public_task_progress(progress):
    """Expose only bounded display facts from a Run Receipt."""
    if not progress:
        return {}
    # Resident's immutable ViewModel carries mappings as lists of pairs on the wire.
    progress = dict(progress)
    counts = ("target_rounds", "completed_rounds", "verified_rounds", "recovery_attempts", "recovery_budget")
    recovery_outcome = progress.get("recovery_outcome")
    live = {}
    if progress.get("overall_verdict") == "running":
        live = {key: bounded_failure_summary_text(progress.get(key)) for key in ("current_node", "current_stage")}
        live.update(current_round=progress["current_round"], elapsed_ms=progress.get("elapsed_ms"),
                    estimated_remaining_ms=progress.get("estimated_remaining_ms"))
        if sample := dict(progress.get("recognition") or ()):
            live["recognition"] = {"node_id": bounded_failure_summary_text(sample["node_id"]),
                                   "matched": sample["matched"], "score": sample["score"]}
    return {
        **live,
        **{key: progress[key] for key in counts if type(progress.get(key)) is int},
        **({"recovery_outcome": recovery_outcome} if recovery_outcome in _RECOVERY_OUTCOMES else {}),
        "overall_verdict": bounded_failure_summary_text(progress.get("overall_verdict")),
        "stages": [
            {"round_index": stage["round_index"],
             **{key: bounded_failure_summary_text(stage.get(key)) for key in
                ("stage_id", "label", "execution_state", "effect_state", "detail")}}
            for stage in map(dict, (progress.get("stages") or ())[:MAX_TASK_PROGRESS_STAGES])
            if type(stage.get("round_index")) is int
        ],
    }


def task_progress_headline(progress, effect_state=""):
    if not progress:
        return EFFECT_STATE_LABELS.get(effect_state, "")
    target = progress["target_rounds"]
    if progress["overall_verdict"] == "running":
        eta = progress.get("estimated_remaining_ms")
        text = (f"第 {progress['current_round']}/{target} 轮 · 已验证 {progress['verified_rounds']} 轮 · "
                f"{progress['current_stage'] or progress['current_node']}")
        if sample := progress.get("recognition"):
            text += f" · {sample['node_id']} {'命中' if sample['matched'] else '未命中'} {sample['score']:.2f}"
        return text + (f" · 预计剩余 {eta / 1000:.0f} 秒" if eta is not None else " · 暂无估算")
    headline = (f"已验证 {progress['verified_rounds']} / {target} 轮 · "
                f"已执行 {progress['completed_rounds']} / {target} 轮 · {_TASK_VERDICTS[progress['overall_verdict']]}")
    if budget := progress.get("recovery_budget"):
        headline += f" · 已尝试恢复 {progress['recovery_attempts']} / {budget} 次"
        if outcome := _RECOVERY_OUTCOMES.get(progress.get("recovery_outcome")):
            headline += f" · {outcome}"
    return headline


def task_progress_lines(progress):
    if not progress:
        return []
    lines = [task_progress_headline(progress)]
    symbols = {"VERIFIED": "✅", "REJECTED": "❌", "UNKNOWN": "⚠️", "UNVERIFIED": "⚠️"}
    for stage in progress["stages"]:
        execution, effect = stage["execution_state"], stage["effect_state"]
        if execution == "not_started":
            status = "⏸️ 未执行"
        else:
            status = f"{symbols[effect]} {EFFECT_STATE_LABELS[effect]}"
            if execution == "interrupted":
                status = f"⏸️ 已中断 · {EFFECT_STATE_LABELS[effect]}"
            elif execution == "failed" and effect != "REJECTED":
                status = f"❌ 执行失败 · {EFFECT_STATE_LABELS[effect]}"
        lines.append(f"第 {stage['round_index']} 轮 · {stage['label'] or stage['stage_id']} · {status}"
                     + (f" · {stage['detail']}" if stage["detail"] else ""))
    return lines


def _field(record, key, default=None):
    return record.get(key, default) if isinstance(record, Mapping) else getattr(record, key, default)


def run_health_from_counts(row, branches, *, orthogonal_eligible=False):
    navigation = {}
    for label in ("player_seen", "door_seen", "minimap_route"):
        counts = branches.get(label, {})
        if counts:
            hits = MINIMAP_HITS if label == "minimap_route" else ("true",)
            misses = MINIMAP_FAILURES if label == "minimap_route" else ("false", "failure")
            navigation[label] = {
                "hits": sum(counts.get(port, 0) for port in hits),
                "failures": sum(counts.get(port, 0) for port in misses),
                "total": sum(counts.values()),
            }
    moves = branches.get("move", {})
    metrics = {key: row.get(key) for key in ("elapsed_ms", "run_state", "cleanup_complete", "terminal_input_release_confirmed")}
    metrics.update(navigation=navigation, move_branches=dict(moves))
    hints = []
    if metrics["terminal_input_release_confirmed"] is False:
        hints.append("终态输入释放未确认，请检查安全恢复与输入净空。")
    minimap = navigation.get("minimap_route")
    if minimap and minimap["failures"] * 4 >= minimap["total"]:
        hints.append(f"小地图路由失败 {minimap['failures']}/{minimap['total']} 次，可在 L2 查看未命中帧并复核标定。")
    if orthogonal_eligible and moves.get("target_lost", 0) >= 2:
        hints.append(f"MoveTo 丢失目标 {moves['target_lost']} 次，正交脱困预算为 0，可在 L2 对比开启后是否改善。")
    return {"metrics": metrics, "hints": hints}


def summarize_canonical_run(receipt, result):
    cleanup = _field(receipt, "terminal_cleanup_receipt", {}) or {}
    elapsed = _field(result, "run_elapsed_ms")
    state = _field(receipt, "run_state", "")
    general = {"elapsed_ms": elapsed if type(elapsed) is int and elapsed >= 0 else None,
               "run_state": state if isinstance(state, str) and len(state) <= 64 and state.isidentifier() else "",
               **{key: _field(cleanup, key) if type(_field(cleanup, key)) is bool else None
                  for key in ("cleanup_complete", "terminal_input_release_confirmed")}}
    controller_results = _field(result, "controller_task_results", {}) or {}
    moves = {}
    for node, record in controller_results.items():
        payload = record.get("controller_result") or {}
        if payload.get("schema_version") == "continuous_move_to_controller_result_v0_1":
            moves[node] = payload
    branches = {}
    target_losses = Counter()
    move_stuck = 0
    for item in _field(result, "trace", ()) or ():
        node = _field(item, "node_id")
        label = node if node in NAVIGATION_NODES else "move" if node in moves else NAVIGATION_OPS.get(_field(item, "op"))
        outcome = _field(item, "outcome")
        if label and isinstance(outcome, str) and len(outcome) <= 64 and outcome.replace("_", "").isalnum():
            branches.setdefault(label, Counter())[outcome] += 1
            if label == "move" and outcome == "target_lost":
                target_losses[node] += 1
            if label == "move" and (outcome == "stuck" or "STUCK_WITHOUT_PROGRESS" in str(_field(item, "detail", ""))):
                move_stuck += 1
    eligible = sorted(node for node, payload in moves.items() if
        target_losses[node] >= 2 and payload.get("unstick_max_attempts") == 0
        and payload.get("movement_plane") == "xy" and payload.get("hold_mode") == "continuous_differential"
    )
    counts = {label: dict(count.most_common(12)) for label, count in branches.items()}
    summary = run_health_from_counts(general, counts, orthogonal_eligible=bool(eligible))
    summary["metrics"].update(orthogonal_recovery_nodes=eligible, move_stuck=move_stuck)
    return {**summary, "navigation_branches": counts}


def format_run_health(summary):
    metrics = summary["metrics"]
    navigation = metrics["navigation"]

    def hits(name):
        counts = navigation.get(name)
        return f"命中 {counts['hits']} · 失败 {counts['failures']}" if counts else "无观测"

    def state(value):
        return "已确认" if value is True else "未确认" if value is False else "无回执"

    elapsed = metrics["elapsed_ms"]
    duration = f"{elapsed} ms" if elapsed is not None else "耗时未记录"
    moves = " / ".join(f"{outcome} {count}" for outcome, count in metrics["move_branches"].items())
    return [
        f"运行体检 · {metrics['run_state'] or '未知'} · {duration}",
        f"输入释放 {state(metrics['terminal_input_release_confirmed'])} · 终态清理 {state(metrics['cleanup_complete'])}",
        f"玩家 {hits('player_seen')} · 门 {hits('door_seen')}",
        f"小地图 {hits('minimap_route')} · MoveTo {moves or '无执行'}",
        "  ".join(summary["hints"]) or "当前回执未触发诊断提示。",
    ]
