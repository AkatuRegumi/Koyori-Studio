from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.models import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, Position
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import RuntimeProbeResult, run_minimal_runtime_plan
from automation_studio.watcher_monitor_report import (
    WATCHER_MONITOR_TERMINAL_CONTRACT,
    build_monitor_events,
    build_watcher_monitor_summary,
)

MONITOR_CONSUMPTION_MATRIX_SCHEMA = "monitor_poll_wait_consumption_safety_matrix_report_v0_1"
MONITOR_CONSUMPTION_MATRIX_CONTRACT = WATCHER_MONITOR_TERMINAL_CONTRACT
MONITOR_CONSUMPTION_MATRIX_JSON = "monitor_consumption_safety_matrix.json"
MONITOR_CONSUMPTION_MATRIX_TXT = "monitor_consumption_safety_matrix.txt"

_CASES = ("fresh", "empty", "stale", "scope_mismatch")
_OPS = ("poll", "wait")


def _project(op_kind: str, case: str) -> BlueprintV2Project:
    monitor_spec = "monitor.poll_once" if op_kind == "poll" else "monitor.wait_event"
    reject_port = "no_event" if op_kind == "poll" else "timeout"
    monitor_params: dict[str, Any] = {
        "monitor_name": f"{op_kind}_{case}_monitor",
        "max_age_ms": 100 if case == "stale" else 0,
    }
    if op_kind == "wait":
        monitor_params.update({"timeout_ms": 2, "interval_ms": 1})
    if case == "scope_mismatch":
        monitor_params.update({"scope": "menu", "scope_policy": "explicit_or_any"})

    nodes = [
        BlueprintV2Node("start", "core.start", "Start", Position(0, 0)),
        BlueprintV2Node("monitor", monitor_spec, "Monitor", Position(640, 0), monitor_params),
        BlueprintV2Node("log_event", "core.log", "Event", Position(980, -100), {"message": "event consumed"}),
        BlueprintV2Node("log_reject", "core.log", "Rejected", Position(980, 120), {"message": "event rejected"}),
    ]
    edges: list[BlueprintV2Edge] = [
        BlueprintV2Edge("e_monitor_event", "exec", "monitor", "event", "log_event", "exec_in"),
        BlueprintV2Edge("e_monitor_reject", "exec", "monitor", reject_port, "log_reject", "exec_in"),
    ]
    if case == "empty":
        edges.append(BlueprintV2Edge("e_start_monitor", "exec", "start", "success", "monitor", "exec_in"))
    else:
        nodes.insert(
            1,
            BlueprintV2Node(
                "watch",
                "watcher.color_match",
                "Watcher",
                Position(320, 0),
                {"watcher_name": f"{op_kind}_{case}_watcher", "mock_hit": True, "mock_score": 0.99},
            ),
        )
        edges.extend(
            [
                BlueprintV2Edge("e_start_watch", "exec", "start", "success", "watch", "exec_in"),
                BlueprintV2Edge("e_watch_monitor", "exec", "watch", "success", "monitor", "exec_in"),
                BlueprintV2Edge("e_watch_result_monitor", "data", "watch", "result", "monitor", "watcher_result"),
            ]
        )
    return BlueprintV2Project(
        name=f"V4.27.1 Monitor {op_kind} {case} matrix",
        entry_node="start",
        settings={"description": "Deterministic monitor poll/wait consumption safety matrix."},
        nodes=nodes,
        edges=edges,
    )


def _watcher_executor(case: str, op_kind: str):
    created_at = datetime.now(timezone.utc)
    if case == "stale":
        created_at -= timedelta(seconds=5)

    def execute(node, plan):
        recognition = {
            "schema_version": "recognition_result_v1",
            "result_type": "watcher_color_match",
            "op": "watcher_color_match",
            "source_node": node.id,
            "source_port": "result",
            "ok": True,
            "matched": True,
            "hit": True,
            "score": 0.99,
            "threshold": 0.85,
            "point": {"x": 370, "y": 213},
            "center": {"x": 370, "y": 213},
            "coordinate_space": "screen",
            "created_at": created_at.isoformat(timespec="milliseconds"),
            "watcher_name": f"{op_kind}_{case}_watcher",
            "watcher_outcome": "found",
            "watcher_attempts": 1,
            "watcher_elapsed_ms": 0,
            "stable_hits_required": 1,
            "stable_hits_current": 1,
            "metadata": {"watcher_v2": True, "monitor_v2_ready": True},
        }
        return RuntimeProbeResult(True, True, f"matrix {op_kind}/{case}", recognition)

    return execute


def _run_case(op_kind: str, case: str) -> dict[str, Any]:
    project = _project(op_kind, case)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    executor = None if case == "empty" else _watcher_executor(case, op_kind)
    result = run_minimal_runtime_plan(plan, watcher_probe_executor=executor, skip_wait=False)
    events = build_monitor_events(result)
    event = dict(events[0]) if events else {}
    summary = build_watcher_monitor_summary(result)

    expected_outcome = "event" if case == "fresh" else ("no_event" if op_kind == "poll" else "timeout")
    expected_accepted = case == "fresh"
    expected_rejection = {
        "fresh": "",
        "empty": "watcher_event_not_found",
        "stale": "event_stale_or_expired",
        "scope_mismatch": "scope_mismatch",
    }[case]
    expected_terminal = {
        "fresh": "event_consumed",
        "empty": "watcher_event_not_found" if op_kind == "poll" else "monitor_wait_timeout",
        "stale": "event_stale_or_expired",
        "scope_mismatch": "scope_mismatch",
    }[case]
    expected_wait_attempted = op_kind == "wait" and case == "empty"

    action_target_created = bool(result.action_targets)
    input_executed = bool(result.input_results)
    passed = bool(
        result.ok
        and event
        and str(event.get("monitor_outcome")) == expected_outcome
        and bool(event.get("consumption_accepted")) == expected_accepted
        and str(event.get("consumption_rejection_reason", "")) == expected_rejection
        and str(event.get("terminal_reason", "")) == expected_terminal
        and bool(event.get("wait_attempted")) == expected_wait_attempted
        and not action_target_created
        and not input_executed
    )
    return {
        "schema_version": "monitor_consumption_safety_case_v0_1",
        "case": case,
        "monitor_kind": op_kind,
        "monitor_op": event.get("op", ""),
        "ok": passed,
        "run_ok": result.ok,
        "visited": list(result.visited),
        "monitor_outcome": event.get("monitor_outcome", event.get("outcome", "")),
        "expected_outcome": expected_outcome,
        "consumption_accepted": bool(event.get("consumption_accepted")),
        "expected_accepted": expected_accepted,
        "consumption_rejection_reason": event.get("consumption_rejection_reason", ""),
        "expected_rejection_reason": expected_rejection,
        "terminal_status": event.get("terminal_status", ""),
        "terminal_reason": event.get("terminal_reason", ""),
        "expected_terminal_reason": expected_terminal,
        "input_present": bool(event.get("input_present")),
        "wait_attempted": bool(event.get("wait_attempted")),
        "expected_wait_attempted": expected_wait_attempted,
        "wait_elapsed_ms": int(event.get("wait_elapsed_ms", 0) or 0),
        "timeout_ms": int(event.get("timeout_ms", 0) or 0),
        "freshness_gate_accepted": bool(event.get("freshness_gate_accepted", True)),
        "scope_gate_accepted": bool(event.get("scope_gate_accepted", True)),
        "source_node": event.get("source_node", ""),
        "source_op": event.get("source_op", ""),
        "action_target_created": action_target_created,
        "input_executed": input_executed,
        "real_input": False,
        "summary_terminal_reason_counts": summary.get("monitor_terminal_reason_counts", {}),
    }


def build_monitor_consumption_safety_matrix() -> dict[str, Any]:
    cases = [_run_case(op_kind, case) for op_kind in _OPS for case in _CASES]
    errors = [
        f"{item['monitor_kind']}/{item['case']} mismatch"
        for item in cases
        if not bool(item.get("ok"))
    ]
    return {
        "schema_version": MONITOR_CONSUMPTION_MATRIX_SCHEMA,
        "contract": MONITOR_CONSUMPTION_MATRIX_CONTRACT,
        "ok": not errors,
        "case_count": len(cases),
        "poll_case_count": sum(1 for x in cases if x.get("monitor_kind") == "poll"),
        "wait_case_count": sum(1 for x in cases if x.get("monitor_kind") == "wait"),
        "accepted_count": sum(1 for x in cases if x.get("consumption_accepted")),
        "rejected_count": sum(1 for x in cases if not x.get("consumption_accepted")),
        "safe_no_action_target": not any(x.get("action_target_created") for x in cases),
        "safe_no_input": not any(x.get("input_executed") for x in cases),
        "real_input": False,
        "cases": cases,
        "errors": errors,
        "boundary": [
            "Monitor poll/wait matrix only; no RuntimePlan schema change.",
            "Rejected/empty/stale/scope-mismatched events never create ActionTarget or input.",
            "No real click/input, bound-window capture, DetectionBus, YOLO, OCR, or LLM migration.",
        ],
    }


def check_monitor_consumption_safety_matrix(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != MONITOR_CONSUMPTION_MATRIX_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != MONITOR_CONSUMPTION_MATRIX_CONTRACT:
        errors.append("contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 8:
        errors.append("expected 8 cases")
    if not bool(payload.get("safe_no_action_target", False)):
        errors.append("rejected matrix created ActionTarget")
    if not bool(payload.get("safe_no_input", False)):
        errors.append("rejected matrix executed input")
    if bool(payload.get("real_input", True)):
        errors.append("real_input must remain False")
    for item in payload.get("cases", []) or []:
        if not isinstance(item, dict) or not bool(item.get("ok")):
            errors.append(f"case failed: {getattr(item, 'get', lambda *_: '?')('monitor_kind')}/{getattr(item, 'get', lambda *_: '?')('case')}")
    errors.extend(str(x) for x in payload.get("errors", []) or [])
    return errors


def render_monitor_consumption_safety_matrix(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Monitor Poll / Wait Consumption Safety Matrix v0.1",
        "===================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('case_count')} accepted={payload.get('accepted_count')} rejected={payload.get('rejected_count')}",
        f"Safe no ActionTarget: {payload.get('safe_no_action_target')}",
        f"Safe no input: {payload.get('safe_no_input')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Cases:",
    ]
    for item in payload.get("cases", []) or []:
        lines.append(
            "  - {monitor_kind}/{case}: ok={ok} outcome={monitor_outcome} accepted={consumption_accepted} "
            "reason={consumption_rejection_reason} terminal={terminal_reason} input_present={input_present} "
            "wait_attempted={wait_attempted} wait_elapsed_ms={wait_elapsed_ms}".format(**item)
        )
    if payload.get("errors"):
        lines.extend(["", "Errors:"] + [f"  - {x}" for x in payload.get("errors", [])])
    return "\n".join(lines).rstrip() + "\n"


def write_monitor_consumption_safety_matrix(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / MONITOR_CONSUMPTION_MATRIX_JSON
    txt_path = out / MONITOR_CONSUMPTION_MATRIX_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_monitor_consumption_safety_matrix(payload), encoding="utf-8")
    return {MONITOR_CONSUMPTION_MATRIX_JSON: json_path, MONITOR_CONSUMPTION_MATRIX_TXT: txt_path}
