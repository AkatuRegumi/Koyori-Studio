from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.runtime_plan.runner import RuntimeRunResult
from automation_studio.debug_artifacts import _safe_project_stem
from automation_studio.debug_surface_summary import to_jsonable as _jsonable

WATCHER_MONITOR_SCHEMA_VERSION = "watcher_monitor_report_v1"
WATCHER_MONITOR_CONSUMPTION_CONTRACT = "watcher_monitor_consumption_provenance_v0_1"
WATCHER_MONITOR_TERMINAL_CONTRACT = "monitor_poll_wait_consumption_safety_matrix_v0_1"
DEFAULT_WATCHER_MONITOR_DIR = "runs/latest"

WATCHER_EVENTS_JSON = "watcher_events.json"
MONITOR_EVENTS_JSON = "monitor_events.json"
WATCHER_MONITOR_SUMMARY_JSON = "watcher_monitor_summary.json"
WATCHER_MONITOR_SUMMARY_TXT = "watcher_monitor_summary.txt"

REQUIRED_WATCHER_MONITOR_FILES = (
    WATCHER_EVENTS_JSON,
    MONITOR_EVENTS_JSON,
    WATCHER_MONITOR_SUMMARY_JSON,
    WATCHER_MONITOR_SUMMARY_TXT,
)

REPORT_SEED_HINT = (
    "Watcher / Monitor report artifacts are not ready. "
    "Run scripts/run_watcher_monitor_report.bat, or run: "
    "python main.py watcher-monitor-report --seed-demo --check --print"
)

_WATCHER_OPS = {"watcher_template_match", "watcher_multi_template_match", "watcher_color_match", "watcher_multi_color_match"}
_MONITOR_OPS = {"monitor_poll_once", "monitor_wait_event"}


@dataclass(frozen=True)
class WatcherMonitorIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class WatcherMonitorReport:
    issues: list[WatcherMonitorIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[WatcherMonitorIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[WatcherMonitorIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(WatcherMonitorIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(WatcherMonitorIssue("WARN", code, message, str(path)))

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


# _jsonable is shared from debug_surface_summary.to_jsonable to avoid per-field dumps probes.


def _event_by_node(result: RuntimeRunResult) -> dict[str, Any]:
    return {event.node_id: event for event in result.trace}


def _is_watcher_recognition(node_id: str, recognition: dict[str, Any], op: str = "") -> bool:
    metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    result_type = str(recognition.get("result_type", ""))
    return bool(
        metadata.get("watcher_v2")
        or op in _WATCHER_OPS
        or result_type.startswith("watcher_")
        or str(recognition.get("op", "")) in _WATCHER_OPS
    )


def build_watcher_events(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _event_by_node(result)
    items: list[dict[str, Any]] = []
    for sequence, (node_id, recognition) in enumerate(result.recognition_results.items()):
        if not isinstance(recognition, dict):
            continue
        event = trace.get(node_id)
        op = event.op if event else str(recognition.get("op", ""))
        # Monitor nodes may forward a watcher RecognitionResult and keep its
        # metadata/result_type.  Keep the Watcher event log focused on watcher
        # producer nodes; Monitor consumers are recorded in monitor_events.json.
        if op in _MONITOR_OPS:
            continue
        if not _is_watcher_recognition(node_id, recognition, op):
            continue
        metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        point = recognition.get("point") if isinstance(recognition.get("point"), dict) else recognition.get("center")
        item = {
            "schema_version": "watcher_event_v1",
            "sequence": sequence,
            "node_id": node_id,
            "watcher_name": str(metadata.get("watcher_name", recognition.get("watcher_name", node_id))),
            "op": op,
            "outcome": event.outcome if event else ("success" if recognition.get("matched") else "failure"),
            "result_type": recognition.get("result_type", ""),
            "matched": bool(recognition.get("matched", recognition.get("hit", False))),
            "score": recognition.get("score"),
            "threshold": recognition.get("threshold"),
            "coordinate_space": recognition.get("coordinate_space", ""),
            "point": _jsonable(dict(point)) if isinstance(point, dict) else {},
            "box": _jsonable(dict(recognition.get("box"))) if isinstance(recognition.get("box"), dict) else {},
            "points": _jsonable(recognition.get("points", [])),
            "matched_points": _jsonable(recognition.get("matched_points", metadata.get("matched_points", []))),
            "failed_points": _jsonable(recognition.get("failed_points", metadata.get("failed_points", []))),
            "capture_source": _jsonable(recognition.get("capture_source", metadata.get("capture_source", {}))),
            "source_region": _jsonable(recognition.get("source_region", metadata.get("source_region", {}))),
            "watcher_outcome": recognition.get("watcher_outcome", metadata.get("watcher_outcome", "found" if recognition.get("matched") else "timeout")),
            "watcher_attempts": int(recognition.get("watcher_attempts", metadata.get("watcher_attempts", 1)) or 0),
            "watcher_elapsed_ms": int(recognition.get("watcher_elapsed_ms", metadata.get("watcher_elapsed_ms", 0)) or 0),
            "watcher_timeout": recognition.get("watcher_timeout", metadata.get("watcher_timeout", 0.0)),
            "watcher_interval": recognition.get("watcher_interval", metadata.get("watcher_interval", 0.0)),
            "stable_hits_required": int(recognition.get("stable_hits_required", metadata.get("stable_hits_required", 1)) or 1),
            "stable_hits_current": int(recognition.get("stable_hits_current", metadata.get("stable_hits_current", 1 if recognition.get("matched") else 0)) or 0),
            "watcher_cooldown": recognition.get("watcher_cooldown", metadata.get("watcher_cooldown", 0.0)),
            "cooldown_ms": int(recognition.get("cooldown_ms", metadata.get("cooldown_ms", 0)) or 0),
            "cooldown_remaining_ms": int(recognition.get("cooldown_remaining_ms", metadata.get("cooldown_remaining_ms", 0)) or 0),
            "rearm_on_disappear": bool(recognition.get("rearm_on_disappear", metadata.get("rearm_on_disappear", False))),
            "armed": bool(recognition.get("armed", metadata.get("armed", True))),
            "suppressed_by_cooldown": bool(recognition.get("suppressed_by_cooldown", metadata.get("suppressed_by_cooldown", False))),
            "suppressed_by_disarmed": bool(recognition.get("suppressed_by_disarmed", metadata.get("suppressed_by_disarmed", False))),
            "rearmed_by_disappear": bool(recognition.get("rearmed_by_disappear", metadata.get("rearmed_by_disappear", False))),
            "scope": recognition.get("scope", ""),
            "declared_scope": recognition.get("declared_scope", ""),
            "incoming_scope": recognition.get("incoming_scope", ""),
            "effective_scope": recognition.get("effective_scope", ""),
            "active_scope": recognition.get("active_scope", ""),
            "scope_policy": recognition.get("scope_policy", "explicit_or_any"),
            "scope_gate": _jsonable(dict(recognition.get("metadata", {}).get("scope_gate_v1", recognition.get("scope_gate", {})))) if isinstance(recognition.get("metadata"), dict) else _jsonable(recognition.get("scope_gate", {})),
            "scope_gate_accepted": bool(recognition.get("scope_gate_accepted", True)),
            "scope_gate_rejection_reason": recognition.get("scope_gate_rejection_reason", ""),
            "created_at": recognition.get("created_at"),
            "source_artifact": "recognition_results.json",
        }
        items.append(_jsonable(item))
    return items


def build_monitor_events(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for sequence, event in enumerate(result.trace):
        if event.op not in _MONITOR_OPS:
            continue
        outputs = result.data_outputs.get(event.node_id, {})
        recognition = result.recognition_results.get(event.node_id, {})
        metadata = recognition.get("metadata") if isinstance(recognition, dict) and isinstance(recognition.get("metadata"), dict) else {}
        consumption = outputs.get("consumption") if isinstance(outputs.get("consumption"), dict) else recognition.get("monitor_consumption", {}) if isinstance(recognition, dict) else {}
        if not isinstance(consumption, dict):
            consumption = {}
        point = consumption.get("point") if isinstance(consumption.get("point"), dict) else recognition.get("point") if isinstance(recognition, dict) and isinstance(recognition.get("point"), dict) else recognition.get("center") if isinstance(recognition, dict) else {}
        item = {
            "schema_version": "monitor_event_v1",
            "sequence": sequence,
            "node_id": event.node_id,
            "monitor_name": str(outputs.get("monitor_name", metadata.get("monitor_name", event.node_id))),
            "op": event.op,
            "outcome": event.outcome,
            "detail": event.detail,
            "event_found": bool(outputs.get("event_found", event.outcome == "event")),
            "matched": bool(outputs.get("matched", outputs.get("event_found", False))),
            "recognition_node": recognition.get("source_node", "") if isinstance(recognition, dict) else "",
            "result_type": recognition.get("result_type", "") if isinstance(recognition, dict) else "",
            "score": recognition.get("score") if isinstance(recognition, dict) else None,
            "coordinate_space": recognition.get("coordinate_space", "") if isinstance(recognition, dict) else "",
            "point": _jsonable(dict(point)) if isinstance(point, dict) else {},
            "consumption_contract": WATCHER_MONITOR_CONSUMPTION_CONTRACT,
            "consumption": _jsonable(dict(consumption)),
            "consumption_accepted": bool(outputs.get("consumption_accepted", consumption.get("accepted", outputs.get("event_found", False)))),
            "consumption_rejection_reason": str(outputs.get("consumption_rejection_reason", consumption.get("rejection_reason", "")) or ""),
            "monitor_outcome": str(outputs.get("monitor_outcome", consumption.get("monitor_outcome", event.outcome)) or event.outcome),
            "terminal_status": str(outputs.get("terminal_status", consumption.get("terminal_status", "")) or ""),
            "terminal_reason": str(outputs.get("terminal_reason", consumption.get("terminal_reason", "")) or ""),
            "input_present": bool(outputs.get("input_present", consumption.get("input_present", False))),
            "timeout_ms": int(outputs.get("timeout_ms", consumption.get("timeout_ms", 0)) or 0),
            "interval_ms": int(outputs.get("interval_ms", consumption.get("interval_ms", 0)) or 0),
            "wait_attempted": bool(outputs.get("wait_attempted", consumption.get("wait_attempted", False))),
            "wait_elapsed_ms": int(outputs.get("wait_elapsed_ms", consumption.get("wait_elapsed_ms", 0)) or 0),
            "source_node": str(outputs.get("consumed_source_node", consumption.get("source_node", recognition.get("source_node", "") if isinstance(recognition, dict) else "")) or ""),
            "source_port": str(outputs.get("consumed_source_port", consumption.get("source_port", recognition.get("source_port", "") if isinstance(recognition, dict) else "")) or ""),
            "source_op": str(outputs.get("consumed_source_op", consumption.get("source_op", recognition.get("op", "") if isinstance(recognition, dict) else "")) or ""),
            "source_result_type": str(outputs.get("consumed_result_type", consumption.get("source_result_type", recognition.get("result_type", "") if isinstance(recognition, dict) else "")) or ""),
            "source_watcher_name": str(outputs.get("consumed_watcher_name", consumption.get("source_watcher_name", "")) or ""),
            "source_watcher_outcome": str(outputs.get("consumed_watcher_outcome", consumption.get("source_watcher_outcome", "")) or ""),
            "freshness_gate": _jsonable(consumption.get("freshness_gate", outputs.get("event_freshness_gate", {}))),
            "freshness_gate_accepted": bool(consumption.get("freshness_gate_accepted", outputs.get("event_freshness_gate_accepted", True))),
            "freshness_gate_rejection_reason": str(consumption.get("freshness_gate_rejection_reason", outputs.get("event_freshness_gate_rejection_reason", "")) or ""),
            "scope": outputs.get("scope", recognition.get("scope", "") if isinstance(recognition, dict) else ""),
            "declared_scope": outputs.get("declared_scope", ""),
            "incoming_scope": outputs.get("incoming_scope", ""),
            "effective_scope": outputs.get("effective_scope", outputs.get("scope", "")),
            "active_scope": outputs.get("active_scope", ""),
            "scope_policy": outputs.get("scope_policy", "explicit_or_any"),
            "scope_gate": _jsonable(outputs.get("scope_gate", {})),
            "scope_gate_accepted": bool(outputs.get("scope_gate_accepted", True)),
            "scope_gate_rejection_reason": outputs.get("scope_gate_rejection_reason", ""),
            "result": _jsonable(dict(recognition)) if isinstance(recognition, dict) else {},
            "source_artifact": "runtime_node_results.json",
        }
        items.append(_jsonable(item))
    return items


def _last(items: list[dict[str, Any]]) -> dict[str, Any]:
    return dict(items[-1]) if items else {}


def build_watcher_monitor_summary(result: RuntimeRunResult, *, project_path: str = "") -> dict[str, Any]:
    watcher_events = build_watcher_events(result)
    monitor_events = build_monitor_events(result)
    watcher_hits = [x for x in watcher_events if bool(x.get("matched"))]
    watcher_misses = [x for x in watcher_events if not bool(x.get("matched"))]
    monitor_found = [x for x in monitor_events if bool(x.get("event_found"))]
    monitor_timeouts = [x for x in monitor_events if str(x.get("outcome")) == "timeout"]
    monitor_consumed = [x for x in monitor_events if bool(x.get("consumption_accepted"))]
    monitor_rejected = [x for x in monitor_events if not bool(x.get("consumption_accepted"))]
    rejection_reason_counts: dict[str, int] = {}
    terminal_reason_counts: dict[str, int] = {}
    monitor_op_counts: dict[str, int] = {}
    monitor_outcome_counts: dict[str, int] = {}
    for item in monitor_events:
        op = str(item.get("op", "") or "unknown")
        outcome = str(item.get("monitor_outcome", item.get("outcome", "")) or "unknown")
        terminal_reason = str(item.get("terminal_reason", "") or "unknown")
        monitor_op_counts[op] = monitor_op_counts.get(op, 0) + 1
        monitor_outcome_counts[outcome] = monitor_outcome_counts.get(outcome, 0) + 1
        terminal_reason_counts[terminal_reason] = terminal_reason_counts.get(terminal_reason, 0) + 1
    for item in monitor_rejected:
        reason = str(item.get("consumption_rejection_reason", "") or "watcher_event_not_found")
        rejection_reason_counts[reason] = rejection_reason_counts.get(reason, 0) + 1
    consumption_routes = []
    for item in monitor_events:
        route = {
            "monitor_node": item.get("node_id", ""),
            "monitor_name": item.get("monitor_name", ""),
            "source_node": item.get("source_node", ""),
            "source_op": item.get("source_op", ""),
            "source_watcher_name": item.get("source_watcher_name", ""),
            "accepted": bool(item.get("consumption_accepted")),
            "rejection_reason": item.get("consumption_rejection_reason", ""),
            "monitor_outcome": item.get("monitor_outcome", item.get("outcome", "")),
            "terminal_reason": item.get("terminal_reason", ""),
            "wait_attempted": bool(item.get("wait_attempted", False)),
        }
        consumption_routes.append(route)
    return {
        "schema_version": WATCHER_MONITOR_SCHEMA_VERSION,
        "report_kind": "watcher_monitor_summary",
        "project_path": project_path,
        "mode": result.mode,
        "ok": result.ok,
        "visited": list(result.visited),
        "watcher_event_count": len(watcher_events),
        "watcher_count": len(watcher_events),
        "watcher_hit_count": len(watcher_hits),
        "watcher_miss_count": len(watcher_misses),
        "monitor_event_count": len(monitor_events),
        "monitor_count": len(monitor_events),
        "monitor_found_count": len(monitor_found),
        "monitor_timeout_count": len(monitor_timeouts),
        "monitor_consumed_count": len(monitor_consumed),
        "monitor_rejected_count": len(monitor_rejected),
        "monitor_rejection_reason_counts": rejection_reason_counts,
        "monitor_terminal_reason_counts": terminal_reason_counts,
        "monitor_op_counts": monitor_op_counts,
        "monitor_outcome_counts": monitor_outcome_counts,
        "monitor_wait_attempted_count": sum(1 for x in monitor_events if bool(x.get("wait_attempted"))),
        "monitor_wait_timeout_count": sum(1 for x in monitor_events if str(x.get("terminal_reason", "")) == "monitor_wait_timeout"),
        "monitor_empty_input_count": sum(1 for x in monitor_events if not bool(x.get("input_present"))),
        "consumption_contract": WATCHER_MONITOR_CONSUMPTION_CONTRACT,
        "terminal_contract": WATCHER_MONITOR_TERMINAL_CONTRACT,
        "consumption_routes": _jsonable(consumption_routes),
        "last_consumption": _jsonable(_last(monitor_events).get("consumption", {}) if monitor_events else {}),
        "last_watcher_event": _jsonable(_last(watcher_events)),
        "last_monitor_event": _jsonable(_last(monitor_events)),
        "last_action_target": _jsonable(_last_action_target(result)),
        "watcher_names": sorted({str(x.get("watcher_name", "")) for x in watcher_events if x.get("watcher_name")}),
        "monitor_names": sorted({str(x.get("monitor_name", "")) for x in monitor_events if x.get("monitor_name")}),
    }


def _action_target_provenance(item: dict[str, Any]) -> dict[str, Any]:
    current = dict(item) if isinstance(item, dict) else {}
    for _ in range(8):
        metadata = current.get("metadata") if isinstance(current.get("metadata"), dict) else {}
        if metadata.get("watcher_action_target_v1") or metadata.get("monitor_consumption"):
            consumption = metadata.get("monitor_consumption") if isinstance(metadata.get("monitor_consumption"), dict) else {}
            return {
                "source_monitor_node": str(metadata.get("source_monitor_node", consumption.get("monitor_node", "")) or ""),
                "source_monitor_name": str(metadata.get("source_monitor_name", consumption.get("monitor_name", "")) or ""),
                "source_watcher_node": str(metadata.get("source_watcher_node", consumption.get("source_node", current.get("source_node", ""))) or ""),
                "source_watcher_name": str(metadata.get("source_watcher_name", consumption.get("source_watcher_name", "")) or ""),
                "source_result_type": str(metadata.get("source_result_type", consumption.get("source_result_type", "")) or ""),
                "consumption_accepted": bool(metadata.get("consumption_accepted", consumption.get("accepted", False))),
                "consumption_rejection_reason": str(metadata.get("consumption_rejection_reason", consumption.get("rejection_reason", "")) or ""),
            }
        nested = metadata.get("source_target") if isinstance(metadata.get("source_target"), dict) else None
        if nested is None:
            break
        current = dict(nested)
    return {}


def _last_action_target(result: RuntimeRunResult) -> dict[str, Any]:
    if not result.action_targets:
        return {}
    node_id = next(reversed(result.action_targets))
    item = dict(result.action_targets[node_id])
    item.setdefault("node_id", node_id)
    provenance = _action_target_provenance(item)
    if provenance:
        item["watcher_monitor_provenance"] = provenance
    return item


def render_watcher_monitor_summary_text(summary: dict[str, Any], watcher_events: list[dict[str, Any]], monitor_events: list[dict[str, Any]]) -> str:
    lines = [
        "Watcher / Monitor Summary v1",
        "============================",
        "",
        f"项目      : {summary.get('project_path') or '-'}",
        f"模式      : {summary.get('mode')}",
        f"运行状态  : {'通过' if summary.get('ok') else '失败'}",
        f"Watcher   : {summary.get('watcher_event_count', 0)} events / {summary.get('watcher_hit_count', 0)} hit / {summary.get('watcher_miss_count', 0)} miss",
        f"Monitor   : {summary.get('monitor_event_count', 0)} events / {summary.get('monitor_found_count', 0)} found / {summary.get('monitor_timeout_count', 0)} timeout",
        f"Consumption: {summary.get('monitor_consumed_count', 0)} accepted / {summary.get('monitor_rejected_count', 0)} rejected / contract={summary.get('consumption_contract')}",
        f"Terminal  : reasons={summary.get('monitor_terminal_reason_counts', {})} / wait_attempted={summary.get('monitor_wait_attempted_count', 0)} / contract={summary.get('terminal_contract')}",
        "",
        "Watcher events",
    ]
    if watcher_events:
        for event in watcher_events:
            point = event.get("point") if isinstance(event.get("point"), dict) else {}
            xy = f"({point.get('x')},{point.get('y')})" if point else "-"
            lines.append(
                f"  · {event.get('node_id')} name={event.get('watcher_name')} op={event.get('op')} "
                f"matched={event.get('matched')} score={event.get('score')} xy={xy} space={event.get('coordinate_space')} "
                f"scope={event.get('scope') or '-'} active_scope={event.get('active_scope') or '-'} "
                f"scope_policy={event.get('scope_policy')} scope_gate_accepted={event.get('scope_gate_accepted')} "
                f"scope_reason={event.get('scope_gate_rejection_reason') or '-'} "
                f"outcome={event.get('watcher_outcome')} attempts={event.get('watcher_attempts')} "
                f"stable={event.get('stable_hits_current')}/{event.get('stable_hits_required')} "
                f"cooldown_ms={event.get('cooldown_ms')} remaining_ms={event.get('cooldown_remaining_ms')} "
                f"armed={event.get('armed')} rearm={event.get('rearm_on_disappear')} "
                f"suppressed_cd={event.get('suppressed_by_cooldown')} suppressed_disarmed={event.get('suppressed_by_disarmed')} "
                f"rearmed={event.get('rearmed_by_disappear')} elapsed_ms={event.get('watcher_elapsed_ms')}"
            )
    else:
        lines.append("  · 无")
    lines.extend(["", "Monitor events"])
    if monitor_events:
        for event in monitor_events:
            lines.append(
                f"  · {event.get('node_id')} name={event.get('monitor_name')} op={event.get('op')} "
                f"outcome={event.get('outcome')} event_found={event.get('event_found')} score={event.get('score')} "
                f"scope={event.get('scope') or '-'} active_scope={event.get('active_scope') or '-'} "
                f"scope_policy={event.get('scope_policy')} scope_gate_accepted={event.get('scope_gate_accepted')} "
                f"scope_reason={event.get('scope_gate_rejection_reason') or '-'} "
                f"consumes={event.get('source_node') or '-'}:{event.get('source_op') or '-'} "
                f"watcher={event.get('source_watcher_name') or '-'} consumption_accepted={event.get('consumption_accepted')} "
                f"freshness_accepted={event.get('freshness_gate_accepted')} consumption_reason={event.get('consumption_rejection_reason') or '-'} "
                f"terminal_reason={event.get('terminal_reason') or '-'} input_present={event.get('input_present')} "
                f"wait_attempted={event.get('wait_attempted')} wait_elapsed_ms={event.get('wait_elapsed_ms')}"
            )
    else:
        lines.append("  · 无")
    last_target = summary.get("last_action_target") if isinstance(summary.get("last_action_target"), dict) else {}
    lines.extend(["", "Last ActionTarget"])
    if last_target:
        provenance = last_target.get("watcher_monitor_provenance") if isinstance(last_target.get("watcher_monitor_provenance"), dict) else _action_target_provenance(last_target)
        lines.append(
            f"  · node={last_target.get('node_id', last_target.get('created_by', '-'))} "
            f"xy=({last_target.get('x')},{last_target.get('y')}) space={last_target.get('coordinate_space')} "
            f"monitor={provenance.get('source_monitor_name') or provenance.get('source_monitor_node') or '-'} "
            f"watcher={provenance.get('source_watcher_name') or '-'} producer={provenance.get('source_watcher_node') or last_target.get('source_node') or '-'}"
        )
    else:
        lines.append("  · 无")
    return "\n".join(lines).rstrip() + "\n"


def build_watcher_monitor_payloads(result: RuntimeRunResult, *, project_path: str = "") -> dict[str, Any]:
    watcher_events = build_watcher_events(result)
    monitor_events = build_monitor_events(result)
    summary = build_watcher_monitor_summary(result, project_path=project_path)
    return {
        WATCHER_EVENTS_JSON: {
            "schema_version": WATCHER_MONITOR_SCHEMA_VERSION,
            "report_kind": "watcher_events",
            "consumption_contract": WATCHER_MONITOR_CONSUMPTION_CONTRACT,
            "terminal_contract": WATCHER_MONITOR_TERMINAL_CONTRACT,
            "project_path": project_path,
            "mode": result.mode,
            "count": len(watcher_events),
            "items": watcher_events,
        },
        MONITOR_EVENTS_JSON: {
            "schema_version": WATCHER_MONITOR_SCHEMA_VERSION,
            "report_kind": "monitor_events",
            "consumption_contract": WATCHER_MONITOR_CONSUMPTION_CONTRACT,
            "terminal_contract": WATCHER_MONITOR_TERMINAL_CONTRACT,
            "project_path": project_path,
            "mode": result.mode,
            "count": len(monitor_events),
            "items": monitor_events,
        },
        WATCHER_MONITOR_SUMMARY_JSON: summary,
        WATCHER_MONITOR_SUMMARY_TXT: render_watcher_monitor_summary_text(summary, watcher_events, monitor_events),
    }


def write_watcher_monitor_report(
    result: RuntimeRunResult,
    *,
    project_path: str = "",
    output_dir: str | Path = DEFAULT_WATCHER_MONITOR_DIR,
    include_project_mirror: bool = True,
    preloaded_into: dict[str, Any] | None = None,
) -> dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    payloads = build_watcher_monitor_payloads(result, project_path=project_path)
    if preloaded_into is not None:
        preloaded_into.update(payloads)
    encoded = {
        filename: (
            str(payload)
            if filename.endswith(".txt")
            else (
                json.dumps(payload, ensure_ascii=False) + "\n"
                if isinstance(payload, dict) and isinstance(payload.get("items"), list) and len(payload["items"]) > 100
                else json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
            )
        )
        for filename, payload in payloads.items()
    }
    written: dict[str, Path] = {}
    for filename, body in encoded.items():
        path = output_dir / filename
        path.write_text(body, encoding="utf-8")
        written[filename] = path

    if include_project_mirror:
        run_dir = output_dir / "watcher_monitor_reports" / _safe_project_stem(project_path, result.mode)
        run_dir.mkdir(parents=True, exist_ok=True)
        for filename, body in encoded.items():
            path = run_dir / filename
            path.write_text(body, encoding="utf-8")
            written[f"watcher_monitor_reports/{run_dir.name}/{filename}"] = path
    return written


def _load_json(path: Path, report: WatcherMonitorReport) -> dict[str, Any] | None:
    if not path.exists():
        report.error("WATCHER_MONITOR_FILE_MISSING", f"required file missing: {path.name}", path)
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        report.error("WATCHER_MONITOR_JSON_INVALID", f"failed to parse JSON: {exc}", path)
        return None
    if not isinstance(value, dict):
        report.error("WATCHER_MONITOR_JSON_SHAPE_INVALID", "JSON root must be an object", path)
        return None
    return value


def _items(payload: dict[str, Any] | None) -> list[Any]:
    if not isinstance(payload, dict):
        return []
    value = payload.get("items")
    return value if isinstance(value, list) else []


def check_watcher_monitor_report(root: str | Path = ".", report_dir: str | Path = DEFAULT_WATCHER_MONITOR_DIR) -> WatcherMonitorReport:
    root = Path(root)
    base = Path(report_dir)
    if not base.is_absolute():
        base = root / base
    report = WatcherMonitorReport()

    missing = [filename for filename in REQUIRED_WATCHER_MONITOR_FILES if not (base / filename).exists()]
    if missing:
        report.error(
            "WATCHER_MONITOR_REPORT_NOT_READY",
            f"{REPORT_SEED_HINT} Missing files: {', '.join(missing)}",
            base,
        )
        return report

    for filename in REQUIRED_WATCHER_MONITOR_FILES:
        path = base / filename
        if filename.endswith(".txt") and not path.read_text(encoding="utf-8").strip():
            report.error("WATCHER_MONITOR_TEXT_EMPTY", f"text file is empty: {filename}", path)

    watcher_payload = _load_json(base / WATCHER_EVENTS_JSON, report)
    monitor_payload = _load_json(base / MONITOR_EVENTS_JSON, report)
    summary = _load_json(base / WATCHER_MONITOR_SUMMARY_JSON, report)
    for filename, payload in ((WATCHER_EVENTS_JSON, watcher_payload), (MONITOR_EVENTS_JSON, monitor_payload), (WATCHER_MONITOR_SUMMARY_JSON, summary)):
        if payload is None:
            continue
        if payload.get("schema_version") != WATCHER_MONITOR_SCHEMA_VERSION:
            report.error("WATCHER_MONITOR_SCHEMA_MISMATCH", f"expected schema_version={WATCHER_MONITOR_SCHEMA_VERSION!r}", base / filename)
        if not payload.get("report_kind"):
            report.error("WATCHER_MONITOR_KIND_MISSING", "report_kind is required", base / filename)

    watcher_items = _items(watcher_payload)
    monitor_items = _items(monitor_payload)
    if not watcher_items:
        report.error("WATCHER_EVENTS_EMPTY", "watcher_events.json must contain at least one watcher event", base / WATCHER_EVENTS_JSON)
    if not monitor_items:
        report.error("MONITOR_EVENTS_EMPTY", "monitor_events.json must contain at least one monitor event", base / MONITOR_EVENTS_JSON)

    for idx, item in enumerate(watcher_items):
        if not isinstance(item, dict):
            report.error("WATCHER_EVENT_INVALID", f"watcher event #{idx} must be an object", base / WATCHER_EVENTS_JSON)
            continue
        for field_name in ("schema_version", "node_id", "watcher_name", "op", "matched", "score", "coordinate_space", "watcher_outcome", "cooldown_ms", "cooldown_remaining_ms", "rearm_on_disappear", "armed", "scope_policy", "scope_gate_accepted", "scope_gate_rejection_reason"):
            if field_name not in item:
                report.error("WATCHER_EVENT_FIELD_MISSING", f"watcher event #{idx} missing {field_name!r}", base / WATCHER_EVENTS_JSON)
    for idx, item in enumerate(monitor_items):
        if not isinstance(item, dict):
            report.error("MONITOR_EVENT_INVALID", f"monitor event #{idx} must be an object", base / MONITOR_EVENTS_JSON)
            continue
        for field_name in ("schema_version", "node_id", "monitor_name", "op", "outcome", "event_found", "scope_policy", "scope_gate_accepted", "scope_gate_rejection_reason", "consumption_contract", "consumption", "consumption_accepted", "consumption_rejection_reason", "monitor_outcome", "terminal_status", "terminal_reason", "input_present", "wait_attempted", "wait_elapsed_ms", "source_node", "source_op", "source_watcher_name", "freshness_gate_accepted", "freshness_gate_rejection_reason"):
            if field_name not in item:
                report.error("MONITOR_EVENT_FIELD_MISSING", f"monitor event #{idx} missing {field_name!r}", base / MONITOR_EVENTS_JSON)
    if summary is not None:
        for field_name in ("watcher_event_count", "watcher_hit_count", "monitor_event_count", "monitor_found_count", "monitor_consumed_count", "monitor_rejected_count", "monitor_rejection_reason_counts", "monitor_terminal_reason_counts", "monitor_op_counts", "monitor_outcome_counts", "monitor_wait_attempted_count", "monitor_wait_timeout_count", "monitor_empty_input_count", "consumption_contract", "terminal_contract", "consumption_routes", "last_consumption", "last_watcher_event", "last_monitor_event"):
            if field_name not in summary:
                report.error("WATCHER_MONITOR_SUMMARY_FIELD_MISSING", f"summary missing {field_name!r}", base / WATCHER_MONITOR_SUMMARY_JSON)
    return report


def print_watcher_monitor_report(root: str | Path = ".", *, check: bool = False, report_dir: str | Path = DEFAULT_WATCHER_MONITOR_DIR, print_text: bool = False) -> int:
    base = Path(report_dir)
    if not base.is_absolute():
        base = Path(root) / base
    print("Watcher / Monitor Report v1")
    print("===========================")
    print(f"schema_version={WATCHER_MONITOR_SCHEMA_VERSION}")
    print(f"report_dir={base}")
    print("Required files:")
    for filename in REQUIRED_WATCHER_MONITOR_FILES:
        print(f"  - {filename}")
    if print_text:
        path = base / WATCHER_MONITOR_SUMMARY_TXT
        print("\n--- watcher_monitor_summary.txt ---")
        if path.exists():
            print(path.read_text(encoding="utf-8"), end="")
        else:
            print(f"[MISSING] {path}")
            print(f"[HINT] {REPORT_SEED_HINT}")
    if not check:
        return 0
    report = check_watcher_monitor_report(root=root, report_dir=report_dir)
    for issue in report.issues:
        print(issue.format())
    if report.ok:
        print(f"[OK] watcher monitor report passed: {report.summary_line()}")
        return 0
    print(f"[ERROR] watcher monitor report failed: {report.summary_line()}")
    return 1
