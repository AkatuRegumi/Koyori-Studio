"""Read-only battle report projection over Canonical results and evidence."""
from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any, Mapping

from automation_studio.action_effect_verification import causal_verdict_matches
from automation_studio.bounded_cycle_gate import BOUNDED_CYCLE_BUDGET_COMPLETION_DETAILS


BATTLE_REPORT_VIEW = "run_battle_report"
KEY_EVENT_LIMIT = 60
TERMINAL_REASON_LABELS = {
    "canonical_product_run_completed": "正常结束（流程自然到达终点）",
    "bounded_elapsed_budget_completed": "循环时间预算已到（循环闸门按最长运行时间自然结束，非业务目标完成）",
    "bounded_cycle_budget_completed": "循环周期预算已满（循环闸门按最大周期数自然结束，非业务目标完成）",
    "bounded_dispatch_budget_completed": "循环派发预算已满（循环闸门按最大派发数自然结束）",
    "canonical_product_run_stopped": "用户手动停止",
    "canonical_product_run_cancelled": "用户取消运行",
    "canonical_product_run_timeout": "整次运行超时（全局时间上限）",
    "runner_step_budget_exceeded": "Runner 总步数上限已耗尽（有限模式）",
    "continuous_no_wait_step_budget_exceeded": "持续模式无协作等待防空转保护触发",
    "canonical_product_run_runner_failed": "Runner 执行失败",
    "canonical_product_run_compile_failed": "蓝图编译失败",
    "canonical_product_run_materialization_failed": "运行资源准备失败",
    "canonical_product_run_execution_failed": "运行期异常失败",
}


def format_terminal_reason(reason: str) -> str:
    code = str(reason or "").strip()
    if not code:
        return "未记录"
    label = TERMINAL_REASON_LABELS.get(code)
    return f"{label} [{code}]" if label else code


def extract_budget_termination_detail(result: Mapping[str, Any] | None, terminal_reason: str) -> dict[str, Any] | None:
    if terminal_reason not in BOUNDED_CYCLE_BUDGET_COMPLETION_DETAILS or not isinstance(result, Mapping):
        return None
    variable_store = result.get("variable_store")
    if not isinstance(variable_store, Mapping):
        return None
    for key, value in reversed(list(variable_store.items())):
        if not str(key).startswith("__bounded_cycle_gate__:") or not isinstance(value, Mapping):
            continue
        if str(value.get("outcome", "") or "") == "completed" and str(value.get("detail", "") or "") == terminal_reason:
            return {
                "gate_id": str(value.get("gate_id") or str(key).split(":", 1)[1]),
                "detail": terminal_reason,
                "elapsed_ms": int(value.get("elapsed_ms", 0) or 0),
                "max_elapsed_ms": int(value.get("max_elapsed_ms", 0) or 0),
                "started_cycles": int(value.get("started_cycles", 0) or 0),
                "max_cycles": int(value.get("max_cycles", 0) or 0),
                "dispatch_count": int(value.get("dispatch_count", 0) or 0),
                "max_dispatches": int(value.get("max_dispatches", 0) or 0),
            }
    return None
EVENT_LABELS = {
    "run_started": "执行开始",
    "stop_requested": "收到停止请求",
    "cancel_requested": "收到取消请求",
    "pause_requested": "暂停请求",
    "resumed": "恢复执行",
    "default_handoff_requested": "请求条件任务交接",
    "default_handoff_release": "默认行为释放结果",
    "default_handoff_return": "条件任务退出与恢复决定",
    "orchestrator_episode_settled": "局部 Episode 因果结算",
    "global_watcher_handoff_candidate": "Watcher 交接候选",
    "global_watcher_trigger": "Watcher 触发",
    "state_transition": "阶段切换",
    "active_goal_dispatch_resolved": "技能派发回执",
    "controller_task_finished": "控制器返回",
    "capability_invocation_terminal": "能力调用返回",
    "subblueprint_call_push": "进入子蓝图",
    "subblueprint_call_return": "子蓝图返回",
    "subblueprint_call_unwind": "子蓝图执行失败",
    "subblueprint_call_interrupt": "子蓝图执行中断",
    "action_effect_verified": "后验效果验证",
    "action_effect_verification_failed": "后验效果未通过",
    "action_effect_verification_timeout": "后验效果验证超时",
    "output_dispatch_cancelled_before_issue": "输入派发前中止",
    "inflight_task_emergency_release": "紧急输入释放",
    "inflight_task_input_ownership_released": "确认输入所有权已释放",
    "explicit_terminal_failure": "执行失败",
}


def battle_trace_for_archive(trace) -> dict[str, Any]:
    """Keep a bounded slice of the existing ordered ProductRunTrace."""
    from automation_studio.product_run_viewmodel import thaw_value

    entries = [entry for entry in trace.entries
               if entry.event in EVENT_LABELS or
               (entry.category == "failure"
                and entry.event not in {"node_exit", "run_finished", "product_run_terminal"})]
    return {
        "run_id": trace.run_id,
        "dropped_trace_entries": trace.dropped_entry_count,
        "omitted_key_events": max(0, len(entries) - KEY_EVENT_LIMIT),
        "entries": [dict(entry.to_dict(), attributes={key: thaw_value(value) for key, value in entry.attributes})
                    for entry in entries[-KEY_EVENT_LIMIT:]],
    }


def project_battle_event(event: Mapping[str, Any], pointer: str, run_id: str) -> dict[str, Any]:
    attributes = event.get("attributes") or {}
    dispatch = attributes.get("dispatch_receipt") or {}
    verification = (attributes.get("verification_result") or
                    (dispatch.get("payload") or {}).get("semantic_action_result") or {})
    proof = verification.get("causal_verification") or {}
    action_id = proof.get("action_id") or ""
    effect_state = "UNVERIFIED" if verification else ""
    if proof and causal_verdict_matches(proof, run_id=run_id, action_id=action_id):
        effect_state = {"CONFIRMED": "VERIFIED", "REJECTED": "REJECTED"}[proof["outcome"]]
    handoff = attributes.get("handoff") or {}
    watcher = handoff.get("watcher_evidence") or {}
    kind = str(event["event"])
    return {
        "event": kind, "label": EVENT_LABELS.get(kind, kind),
        "timestamp": event.get("source_timestamp") or event.get("timestamp") or event.get("observed_at") or "",
        "timestamp_source": "observed" if event.get("observed_at") and not
            (event.get("source_timestamp") or event.get("timestamp")) else "recorded",
        "sequence": event.get("sequence"), "node_id": event.get("node_id") or "",
        "parent_node_id": event.get("parent_node_id") or "",
        "instance_path": attributes.get("instance_path") or "",
        "child_blueprint": attributes.get("child_project") or "",
        "outcome": dispatch.get("status") or event.get("outcome") or event.get("state") or "",
        "detail": str(event.get("detail") or "")[:320],
        "watcher_id": attributes.get("watcher_id") or watcher.get("watcher_id") or "",
        "frame_id": attributes.get("frame_id") or watcher.get("frame_id") or "",
        "before_frame_id": (verification.get("before_scene") or {}).get("frame_id") or "",
        "after_frame_id": (verification.get("after_scene") or {}).get("frame_id") or "",
        "action_id": action_id,
        "dispatch_id": event.get("dispatch_id") or dispatch.get("dispatch_id") or "",
        "receipt_id": dispatch.get("receipt_id") or "",
        "release_confirmed": handoff.get("release_confirmed", attributes.get("input_release_confirmed")),
        "executor_ref": event.get("executor_ref") or dispatch.get("executor_ref") or "",
        "effect_state": effect_state, "effect_evidence_ref": proof.get("evidence_ref") or "",
        "evidence_ref": pointer,
    }


def project_run_battle_report(archive: Mapping[str, Any], *, evidence_path: str | Path) -> dict[str, Any]:
    """Expose compact facts and pointers without copying the recognition history."""
    run_id = archive["run_id"]
    receipt = archive["receipt"]
    result = archive.get("result") or {}
    if receipt["run_id"] != run_id or (result and result["run_id"] != run_id):
        raise ValueError("运行证据中的 Run ID 不一致")
    cleanup = receipt.get("terminal_cleanup_receipt") or {}
    verification = receipt.get("semantic_verification") or {}
    retained = result.get("history_retention") or {}
    visits = retained.get("visited") or {}
    # The persisted audit trace is ordered by the canonical projector.
    trace = archive.get("battle_trace")
    if trace is not None:
        if trace["run_id"] != run_id:
            raise ValueError("运行战报时间线与回执的 Run ID 不一致")
        timeline = [project_battle_event(event, f"#/battle_trace/entries/{i}", run_id)
                    for i, event in enumerate(trace["entries"])]
        omitted = trace["omitted_key_events"]
        dropped = trace["dropped_trace_entries"]
    else:
        # Legacy archives have an ordered RunControl stream. Its timestamps
        # and indices are independent of the separate diagnostic event list.
        rows = deque(maxlen=KEY_EVENT_LIMIT)
        found = 0
        for i, event in enumerate(result.get("control_events") or ()):
            if event.get("event") in EVENT_LABELS and event["event"] != "run_started":
                found += 1
                rows.append(project_battle_event(event, f"#/result/control_events/{i}", run_id))
        timeline = list(rows)
        omitted = max(0, found - KEY_EVENT_LIMIT)
        dropped = None
    started_at = result.get("run_started_at") or ""
    finished_at = result.get("run_finished_at") or ""
    if started_at and not any(row["event"] == "run_started" for row in timeline):
        timeline.insert(0, project_battle_event({"event": "run_started", "timestamp": started_at},
                                      "#/result/run_started_at", run_id))
    state = receipt.get("run_state") or result.get("run_state") or ""
    timeline.append({
        **project_battle_event({"event": "terminal", "timestamp": finished_at, "state": state,
                      "detail": receipt.get("terminal_reason") or ""}, "#/receipt", run_id),
        "label": "正式终态",
    })
    provenance = receipt.get("failure_provenance") or {}
    confirmed_node = ""
    if (provenance.get("runner_owned") is True
            and provenance.get("reason") == receipt.get("error")
            and provenance.get("kind") in {"NODE_FAILURE", "PORT_INPUT_FAILURE", "EDGE_DATA_FAILURE", "ROUTE_TERMINATED"}):
        confirmed_node = provenance.get("node_id") or ""
    proof = verification.get("causal_verification") or {}
    terminal_reason = receipt.get("terminal_reason") or ""
    budget_termination = extract_budget_termination_detail(result, terminal_reason)
    return {
        "run_id": run_id, "blueprint": receipt.get("project_name") or "",
        "source_blueprint_path": receipt.get("source_blueprint_path") or "",
        "source_blueprint_sha256": receipt.get("source_blueprint_sha256") or "",
        "state": state, "started_at": started_at, "elapsed_ms": result.get("run_elapsed_ms"),
        "execution_ok": receipt.get("ok"),
        "budget_mode": (result.get("run_budget") or {}).get("mode", "finite") if result else "",
        "steps": visits.get("total", len(result["visited"]) if "visited" in result else None),
        "step_source": "累计访问计数" if "total" in visits else "Result.visited" if "visited" in result else "未记录",
        "omitted_visits": visits.get("omitted", 0 if "visited" in result else None),
        "input_release": cleanup.get("terminal_input_release_confirmed"),
        "cleanup_complete": cleanup.get("cleanup_complete"),
        "effect_state": verification.get("state") or "UNVERIFIED",
        "action_id": proof.get("action_id") or "",
        "effect_evidence_refs": list(verification.get("evidence_refs") or ()),
        "terminal_reason": terminal_reason,
        "terminal_reason_label": format_terminal_reason(terminal_reason),
        "budget_termination": budget_termination,
        "error": receipt.get("error") or result.get("error") or "",
        "failure_node": confirmed_node,
        "handoffs": result.get("condition_handoff_counts"),
        "skill_dispatch_receipts": result.get("skill_dispatch_receipt_counts"),
        "episode_verification_summary": receipt.get("episode_verification_summary") or result.get("orchestrator_episode_summary") or {},
        "evidence_path": str(evidence_path),
        "timeline": timeline,
        "timeline_source": "ProductRunTrace" if trace is not None else "旧归档的 RunControl、Result 与 Receipt",
        "dropped_trace_entries": dropped, "omitted_key_events": omitted,
    }
