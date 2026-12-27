from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.runtime_plan.runner import RuntimeRunResult, RuntimeTraceEvent

DEBUG_SURFACE_SUMMARY_SCHEMA_VERSION = "debug_surface_summary_v1"
SCOPE_CONTRACT_VERSION = "watcher_monitor_scope_contract_v1"
DEFAULT_DEBUG_SURFACE_DIR = "runs/latest"

DEBUG_SURFACE_SUMMARY_JSON = "debug_surface_summary.json"
DEBUG_SURFACE_SUMMARY_TXT = "debug_surface_summary.txt"

REQUIRED_DEBUG_SURFACE_FILES = (
    DEBUG_SURFACE_SUMMARY_JSON,
    DEBUG_SURFACE_SUMMARY_TXT,
)


@dataclass(frozen=True)
class DebugSurfaceSummaryIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class DebugSurfaceSummaryReport:
    issues: list[DebugSurfaceSummaryIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[DebugSurfaceSummaryIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[DebugSurfaceSummaryIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(DebugSurfaceSummaryIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(DebugSurfaceSummaryIssue("WARN", code, message, str(path)))

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


def to_jsonable(value: Any) -> Any:
    """Recursively coerce arbitrary values to JSON-native structures without json.dumps probes."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {
            (k if isinstance(k, str) else str(k)): to_jsonable(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v) for v in value]
    return str(value)


_jsonable = to_jsonable


def _trace_by_node(result: RuntimeRunResult) -> dict[str, RuntimeTraceEvent]:
    return {event.node_id: event for event in result.trace}


def _point(item: dict[str, Any]) -> dict[str, Any]:
    point = item.get("center") if isinstance(item.get("center"), dict) else item.get("point")
    if isinstance(point, dict):
        return {"x": point.get("x"), "y": point.get("y")}
    box = item.get("box")
    if isinstance(box, dict):
        return {"x": box.get("center_x"), "y": box.get("center_y")}
    return {}


def _box(item: dict[str, Any]) -> dict[str, Any]:
    box = item.get("box")
    return _jsonable(dict(box)) if isinstance(box, dict) else {}


def _candidate_summary(recognition: dict[str, Any], *, limit: int = 8) -> list[dict[str, Any]]:
    raw = recognition.get("all_candidates_summary", recognition.get("candidates", []))
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for candidate in raw[:limit]:
        if not isinstance(candidate, dict):
            continue
        out.append(
            _jsonable(
                {
                    "index": candidate.get("index"),
                    "name": candidate.get("name", ""),
                    "matched": bool(candidate.get("matched", False)),
                    "score": candidate.get("score"),
                    "threshold": candidate.get("threshold"),
                    "priority": candidate.get("priority"),
                    "center": candidate.get("center", {}),
                    "resource_id": candidate.get("resource_id", ""),
                    "source_node": candidate.get("source_node", ""),
                    "candidate_source": candidate.get("candidate_source", ""),
                }
            )
        )
    return out


def _recognition_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    items: list[dict[str, Any]] = []
    for seq, (node_id, recognition) in enumerate(result.recognition_results.items()):
        rec = dict(recognition)
        metadata = rec.get("metadata") if isinstance(rec.get("metadata"), dict) else {}
        event = trace.get(node_id)
        candidates = _candidate_summary(rec)
        watcher_outcome = rec.get("watcher_outcome", metadata.get("watcher_outcome", ""))
        connected_candidates = [candidate for candidate in candidates if str(candidate.get("candidate_source", "")) == "resource_binding"]
        connected_template_names = [str(candidate.get("name", "") or candidate.get("resource_id", "") or candidate.get("source_node", "")) for candidate in connected_candidates]
        selected_source = ""
        selected_priority = None
        for candidate in candidates:
            try:
                if int(candidate.get("index", -999)) == int(rec.get("matched_index", metadata.get("matched_index", -1))):
                    selected_source = str(candidate.get("candidate_source", "") or "")
                    selected_priority = candidate.get("priority")
                    break
            except Exception:
                continue
        headless_metadata = metadata if isinstance(metadata, dict) else {}
        headless_center = rec.get("headless_center") if isinstance(rec.get("headless_center"), dict) else headless_metadata.get("headless_center") if isinstance(headless_metadata.get("headless_center"), dict) else {}
        region_offset = rec.get("region_offset") if isinstance(rec.get("region_offset"), dict) else headless_metadata.get("region_offset") if isinstance(headless_metadata.get("region_offset"), dict) else {}
        frame_size = rec.get("frame_size") if isinstance(rec.get("frame_size"), dict) else headless_metadata.get("frame_size") if isinstance(headless_metadata.get("frame_size"), dict) else {}
        template_size = rec.get("template_size") if isinstance(rec.get("template_size"), dict) else headless_metadata.get("template_size") if isinstance(headless_metadata.get("template_size"), dict) else {}
        item = {
            "sequence": seq,
            "node_id": node_id,
            "op": event.op if event else rec.get("op", ""),
            "outcome": event.outcome if event else "",
            "result_type": rec.get("result_type", ""),
            "matched": bool(rec.get("matched", rec.get("hit", False))),
            "score": rec.get("score"),
            "threshold": rec.get("threshold"),
            "coordinate_space": rec.get("coordinate_space", ""),
            "point": _point(rec),
            "box": _box(rec),
            "matched_template": rec.get("matched_template", metadata.get("matched_template", "")),
            "matched_index": rec.get("matched_index", metadata.get("matched_index", -1)),
            "selection_mode": rec.get("selection_mode", metadata.get("selection_mode", "")),
            "evidence_origin": rec.get("evidence_origin", metadata.get("evidence_origin", "")),
            "wait_attempts": rec.get("wait_attempts", metadata.get("wait_attempts", 0)),
            "wait_matched_at": rec.get("wait_matched_at", metadata.get("wait_matched_at", 0)),
            "wait_timeout": rec.get("wait_timeout", metadata.get("wait_timeout", False)),
            "wait_outcome": rec.get("wait_outcome", metadata.get("wait_outcome", "")),
            "candidate_count": len(candidates),
            "candidates": candidates,
            "connected_template_count": len(connected_candidates),
            "connected_templates": connected_template_names,
            "selected_template_source": selected_source,
            "selected_template_priority": selected_priority,
            "watcher_name": rec.get("watcher_name", metadata.get("watcher_name", "")),
            "monitor_name": metadata.get("monitor_name", "") if isinstance(metadata, dict) else "",
            "source_node": rec.get("source_node", ""),
            "source_port": rec.get("source_port", ""),
            "watcher_outcome": watcher_outcome,
            "scope": rec.get("scope", ""),
            "declared_scope": rec.get("declared_scope", ""),
            "incoming_scope": rec.get("incoming_scope", ""),
            "effective_scope": rec.get("effective_scope", ""),
            "active_scope": rec.get("active_scope", ""),
            "scope_policy": rec.get("scope_policy", "explicit_or_any"),
            "scope_gate_accepted": bool(rec.get("scope_gate_accepted", True)),
            "scope_gate_rejection_reason": rec.get("scope_gate_rejection_reason", ""),
            "monitor_scope_gate_accepted": bool(rec.get("monitor_scope_gate_accepted", True)),
            "monitor_scope_gate_rejection_reason": rec.get("monitor_scope_gate_rejection_reason", ""),
            "watcher_attempts": rec.get("watcher_attempts", metadata.get("watcher_attempts", 0)),
            "stable_hits_current": rec.get("stable_hits_current", metadata.get("stable_hits_current", 0)),
            "stable_hits_required": rec.get("stable_hits_required", metadata.get("stable_hits_required", 0)),
            "cooldown_remaining_ms": rec.get("cooldown_remaining_ms", metadata.get("cooldown_remaining_ms", 0)),
            "rearm_on_disappear": rec.get("rearm_on_disappear", metadata.get("rearm_on_disappear", False)),
            "headless_runtime_route": bool(rec.get("headless_runtime_route", metadata.get("headless_runtime_route", False))),
            "headless_template_coordinate_guard": rec.get("headless_template_coordinate_guard", metadata.get("headless_template_coordinate_guard", "")),
            "coordinate_contract": rec.get("coordinate_contract", metadata.get("coordinate_contract", "")),
            "headless_runtime_provider": rec.get("headless_runtime_provider", metadata.get("provider_id", "")),
            "headless_center": headless_center,
            "region_offset": region_offset,
            "frame_size": frame_size,
            "template_size": template_size,
            "frame_region": rec.get("frame_region", metadata.get("frame_region", None)),
            "source_artifact": "recognition_results.json",
        }
        items.append(_jsonable(item))
    return items


def _headless_template_coordinate_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for seq, (node_id, recognition) in enumerate(result.recognition_results.items()):
        if not isinstance(recognition, dict):
            continue
        metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        guard = recognition.get("headless_template_coordinate_guard", metadata.get("headless_template_coordinate_guard", ""))
        if not guard and not bool(recognition.get("headless_runtime_route", metadata.get("headless_runtime_route", False))):
            continue
        box = recognition.get("box") if isinstance(recognition.get("box"), dict) else {}
        item = {
            "schema_version": "headless_template_coordinate_focus_v0_1",
            "sequence": seq,
            "node_id": node_id,
            "op": recognition.get("op", ""),
            "matched": bool(recognition.get("matched", recognition.get("hit", False))),
            "score": recognition.get("score"),
            "threshold": recognition.get("threshold"),
            "coordinate_space": recognition.get("coordinate_space", "screen"),
            "coordinate_guard": guard,
            "coordinate_contract": recognition.get("coordinate_contract", metadata.get("coordinate_contract", "")),
            "provider": recognition.get("headless_runtime_provider", metadata.get("provider_id", "")),
            "center": recognition.get("headless_center", recognition.get("center", {})),
            "box": dict(box),
            "local_center": recognition.get("headless_local_center", metadata.get("local_center", {})),
            "region_offset": recognition.get("region_offset", metadata.get("region_offset", {})),
            "frame_size": recognition.get("frame_size", metadata.get("frame_size", {})),
            "template_size": recognition.get("template_size", metadata.get("template_size", {})),
            "frame_region": recognition.get("frame_region", metadata.get("frame_region", None)),
            "capture_source": recognition.get("capture_source", {}),
            "headless_runtime_route": bool(recognition.get("headless_runtime_route", metadata.get("headless_runtime_route", False))),
            "source_artifact": "recognition_results.json",
        }
        items.append(_jsonable(item))
    return items


def _target_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    items: list[dict[str, Any]] = []
    for seq, (node_id, target) in enumerate(result.action_targets.items()):
        tgt = dict(target)
        metadata = tgt.get("metadata") if isinstance(tgt.get("metadata"), dict) else {}
        recognition = metadata.get("recognition") if isinstance(metadata.get("recognition"), dict) else {}
        consumed = metadata.get("consumed_watcher") if isinstance(metadata.get("consumed_watcher"), dict) else {}
        consumed_detection = metadata.get("consumed_detection_event") if isinstance(metadata.get("consumed_detection_event"), dict) else {}
        event = trace.get(node_id)
        item = {
            "sequence": seq,
            "node_id": node_id,
            "op": event.op if event else "",
            "outcome": event.outcome if event else "",
            "x": tgt.get("x"),
            "y": tgt.get("y"),
            "coordinate_space": tgt.get("coordinate_space", ""),
            "source_kind": tgt.get("source_kind", ""),
            "source_node": tgt.get("source_node", ""),
            "source_result": tgt.get("source_result", ""),
            "matched_template": recognition.get("matched_template", consumed.get("matched_template", "")),
            "matched_index": recognition.get("matched_index", consumed.get("matched_index", -1)),
            "selection_mode": recognition.get("selection_mode", consumed.get("selection_mode", "")),
            "consumed_watcher_name": metadata.get("consumed_watcher_name", consumed.get("watcher_name", "")),
            "consumed_event_node": metadata.get("consumed_event_node", ""),
            "consumed_event_outcome": metadata.get("consumed_event_outcome", consumed.get("watcher_outcome", "")),
            "event_found": metadata.get("event_found"),
            "consumed_detection_event_id": metadata.get("consumed_event_id", consumed_detection.get("event_id", "")),
            "consumed_detection_frame_id": metadata.get("consumed_event_frame_id", consumed_detection.get("frame_id", "")),
            "consumed_detection_age_ms": metadata.get("consumed_event_age_ms", consumed_detection.get("age_ms", 0)),
            "consumed_detection_source_node": metadata.get("consumed_event_source_node", consumed_detection.get("source_node", "")),
            "consumed_detection_source_type": metadata.get("consumed_event_source_type", consumed_detection.get("source_type", "")),
            "event_consumer_guard": metadata.get("event_consumer_guard", {}),
            "scope": recognition.get("scope", consumed.get("scope", metadata.get("consumed_event_scope", ""))),
            "active_scope": recognition.get("active_scope", metadata.get("active_scope", "")),
            "scope_policy": recognition.get("scope_policy", metadata.get("scope_policy", "")),
            "scope_gate_accepted": recognition.get("scope_gate_accepted", ""),
            "scope_gate_rejection_reason": recognition.get("scope_gate_rejection_reason", ""),
            "target_before_offset": metadata.get("target_before_offset", {}),
            "target_after_offset": metadata.get("target_after_offset", {}),
            "target_after_random": metadata.get("target_after_random", {}),
            "final_target": metadata.get("final_target", {"x": tgt.get("x"), "y": tgt.get("y"), "coordinate_space": tgt.get("coordinate_space", "")}),
            "used_fallback": bool(metadata.get("used_fallback", False)),
            "anchor": metadata.get("anchor", ""),
            "anchor_source": metadata.get("anchor_source", ""),
            "offset_x": metadata.get("offset_x", 0),
            "offset_y": metadata.get("offset_y", 0),
            "random_radius": metadata.get("random_radius", 0),
            "headless_template_action_target_dry_run_integration": metadata.get("headless_template_action_target_dry_run_integration", ""),
            "headless_template_source": bool(metadata.get("headless_template_source", False)),
            "headless_runtime_route": bool(metadata.get("headless_runtime_route", False)),
            "headless_runtime_provider": metadata.get("headless_runtime_provider", ""),
            "coordinate_contract": metadata.get("coordinate_contract", ""),
            "headless_center": metadata.get("headless_center", {}),
            "headless_box": metadata.get("headless_box", {}),
            "region_offset": metadata.get("region_offset", {}),
            "frame_size": metadata.get("frame_size", {}),
            "template_size": metadata.get("template_size", {}),
            "source_artifact": "action_targets.json",
        }
        items.append(_jsonable(item))
    return items


def _input_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    items: list[dict[str, Any]] = []
    for seq, (node_id, input_result) in enumerate(result.input_results.items()):
        item = dict(input_result)
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        dispatch_audit = item.get("controlled_real_input_dispatch_audit")
        if not isinstance(dispatch_audit, dict):
            dispatch_audit = metadata.get("controlled_real_input_dispatch_audit")
        if not isinstance(dispatch_audit, dict):
            dispatch_audit = {}
        target = metadata.get("action_target") if isinstance(metadata.get("action_target"), dict) else metadata.get("from_target")
        if not isinstance(target, dict):
            target = {}
        event = trace.get(node_id)
        items.append(
            _jsonable(
                {
                    "sequence": seq,
                    "node_id": node_id,
                    "op": event.op if event else "",
                    "outcome": event.outcome if event else "",
                    "action": item.get("action", ""),
                    "target_mode": item.get("target_mode", ""),
                    "x": item.get("x"),
                    "y": item.get("y"),
                    "requested_xy": item.get("requested_xy", {}),
                    "resolved_xy": item.get("resolved_xy", {}),
                    "coordinate_space": item.get("coordinate_space", ""),
                    "target_space_before": item.get("target_space_before", ""),
                    "target_space_after": item.get("target_space_after", ""),
                    "resolved_window": item.get("resolved_window", {}),
                    "activation_result": item.get("activation_result", {}),
                    "window_target_transform": metadata.get("window_target_transform", {}),
                    "button": item.get("button", ""),
                    "key": item.get("key", ""),
                    "backend": item.get("backend", ""),
                    "dry_run": item.get("dry_run", True),
                    "real_input_enabled": item.get("real_input_enabled", False),
                    "requires_foreground": item.get("requires_foreground", False),
                    "foreground_activated": item.get("foreground_activated", False),
                    "background": item.get("background", False),
                    "risk_level": item.get("risk_level", ""),
                    "output_backend_v1": item.get("output_backend_v1", False),
                    "backend_capabilities": item.get("backend_capabilities", {}),
                    "target_source_kind": target.get("source_kind", ""),
                    "target_source_node": target.get("source_node", ""),
                    "headless_template_action_target_dry_run_integration": metadata.get("headless_template_action_target_dry_run_integration", ""),
                    "headless_template_source": bool(metadata.get("headless_template_source", False)),
                    "headless_runtime_route": bool(metadata.get("headless_runtime_route", False)),
                    "headless_runtime_provider": metadata.get("headless_runtime_provider", ""),
                    "coordinate_contract": metadata.get("coordinate_contract", ""),
                    "headless_center": metadata.get("headless_center", {}),
                    "final_target": metadata.get("final_target", {}),
                    "controlled_real_input_dispatch_audit": dispatch_audit,
                    "controlled_real_input_dispatch_outcome": dispatch_audit.get("outcome", ""),
                    "controlled_real_input_dispatch_reason": dispatch_audit.get("terminal_reason", ""),
                    "controlled_real_input_dispatch_budget_consumed": bool(dispatch_audit.get("dispatch_budget_consumed", False)),
                    "controlled_real_input_real_dispatched": (
                        None if metadata.get("input_issue_state") == "UNKNOWN" and "real_input_dispatched" not in dispatch_audit
                        else bool(dispatch_audit.get("real_input_dispatched", False))
                    ),
                    "input_issue_state": metadata.get("input_issue_state", ""),
                    "input_issued": metadata.get("input_issued"),
                    "source_artifact": "runtime_node_results.json",
                }
            )
        )
    return items


def _headless_template_action_target_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    inputs_by_target_source: dict[str, list[dict[str, Any]]] = {}
    for input_node, input_result in result.input_results.items():
        if not isinstance(input_result, dict):
            continue
        metadata = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
        if metadata.get("headless_template_action_target_dry_run_integration") != "headless_template_action_target_dry_run_integration_v0_1":
            continue
        target = metadata.get("action_target") if isinstance(metadata.get("action_target"), dict) else {}
        target_created_by = str(target.get("created_by", target.get("source_node", "")) or "")
        item = {
            "input_node": input_node,
            "input_action": input_result.get("action", ""),
            "input_backend": input_result.get("backend", ""),
            "input_dry_run": bool(input_result.get("dry_run", True)),
            "real_input_enabled": bool(input_result.get("real_input_enabled", False)),
            "input_x": (input_result.get("resolved_xy", {}) if isinstance(input_result.get("resolved_xy"), dict) else {}).get("x", input_result.get("x")),
            "input_y": (input_result.get("resolved_xy", {}) if isinstance(input_result.get("resolved_xy"), dict) else {}).get("y", input_result.get("y")),
            "input_coordinate_space": input_result.get("coordinate_space", ""),
            "final_target": metadata.get("final_target", {}),
        }
        inputs_by_target_source.setdefault(target_created_by, []).append(item)

    items: list[dict[str, Any]] = []
    for seq, (node_id, target) in enumerate(result.action_targets.items()):
        if node_id in result.input_results:
            continue
        if not isinstance(target, dict):
            continue
        metadata = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
        if metadata.get("headless_template_action_target_dry_run_integration") != "headless_template_action_target_dry_run_integration_v0_1":
            continue
        recognition = metadata.get("recognition") if isinstance(metadata.get("recognition"), dict) else {}
        center = recognition.get("center") if isinstance(recognition.get("center"), dict) else {}
        final_target = metadata.get("final_target") if isinstance(metadata.get("final_target"), dict) else {"x": target.get("x"), "y": target.get("y"), "coordinate_space": target.get("coordinate_space", "")}
        items.append(_jsonable({
            "schema_version": "headless_template_action_target_focus_v0_1",
            "sequence": seq,
            "integration": "headless_template_action_target_dry_run_integration_v0_1",
            "target_node": node_id,
            "recognition_node": target.get("source_node", recognition.get("source_node", "")),
            "source_kind": target.get("source_kind", ""),
            "matched": bool(recognition.get("matched", False)),
            "score": recognition.get("score"),
            "recognition_center": center,
            "target_xy": {"x": target.get("x"), "y": target.get("y")},
            "final_target": final_target,
            "coordinate_space": target.get("coordinate_space", ""),
            "provider": metadata.get("headless_runtime_provider", recognition.get("headless_runtime_provider", "")),
            "coordinate_contract": metadata.get("coordinate_contract", recognition.get("coordinate_contract", "")),
            "headless_runtime_route": bool(metadata.get("headless_runtime_route", recognition.get("headless_runtime_route", False))),
            "dry_run_inputs": inputs_by_target_source.get(node_id, []),
            "source_artifact": "action_targets.json/runtime_node_results.json",
        }))
    return items


def _attention_items(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for seq, event in enumerate(result.trace):
        if event.outcome in {"failure", "timeout", "false", "cooldown", "disarmed_waiting_disappear"}:
            items.append(
                {
                    "sequence": seq,
                    "node_id": event.node_id,
                    "op": event.op,
                    "outcome": event.outcome,
                    "detail": event.detail,
                }
            )
    return items


def _condition_group_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    items: list[dict[str, Any]] = []
    for seq, (node_id, outputs) in enumerate(result.data_outputs.items()):
        if not isinstance(outputs, dict):
            continue
        condition = outputs.get("condition_result")
        if not isinstance(condition, dict):
            continue
        if not condition.get("condition_group_debug_surface_v1") and "case_bindings" not in outputs:
            continue
        evaluated = condition.get("evaluated_conditions", outputs.get("evaluated_conditions", []))
        case_bindings = condition.get("case_bindings", outputs.get("case_bindings", []))
        if not isinstance(evaluated, list) or not isinstance(case_bindings, list):
            continue
        event = trace.get(node_id)
        normalized_evaluated = [dict(item) for item in evaluated if isinstance(item, dict)] if isinstance(evaluated, list) else []
        normalized_bindings = [dict(item) for item in case_bindings if isinstance(item, dict)] if isinstance(case_bindings, list) else []
        connected_ports = [str(item.get("port", "")) for item in normalized_bindings if item.get("connected")]
        skipped_unbound = [
            item for item in normalized_evaluated
            if str(item.get("error", "")) == "CASE_BOOL_UNBOUND_STRICT"
            or str(item.get("source", "")) == "unbound_external_bool"
        ]
        matched_items = [item for item in normalized_evaluated if bool(item.get("matched", False))]
        items.append(_jsonable({
            "schema_version": "condition_group_debug_surface_v1",
            "sequence": seq,
            "node_id": node_id,
            "op": event.op if event else "condition_group",
            "outcome": event.outcome if event else condition.get("route", ""),
            "route": condition.get("route", outputs.get("matched_case", "")),
            "matched": bool(condition.get("matched", outputs.get("matched", False))),
            "matched_case": condition.get("matched_case", outputs.get("matched_case", "")),
            "matched_index": condition.get("matched_index", outputs.get("matched_index", 0)),
            "matched_name": condition.get("matched_name", outputs.get("matched_name", "")),
            "matched_type": condition.get("matched_type", ""),
            "matched_score": condition.get("matched_score", outputs.get("matched_score")),
            "evaluated_case_count": len(normalized_evaluated),
            "evaluated_conditions": normalized_evaluated,
            "case_bindings": normalized_bindings,
            "connected_case_bool_ports": connected_ports,
            "unbound_skipped_count": len(skipped_unbound),
            "matched_evaluated_cases": [str(item.get("case", "")) for item in matched_items],
            "source_artifact": "runtime_node_results.condition_group",
        }))
    return items



def _wait_any_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    items: list[dict[str, Any]] = []
    for seq, (node_id, outputs) in enumerate(result.data_outputs.items()):
        if not isinstance(outputs, dict):
            continue
        condition = outputs.get("condition_result")
        if not isinstance(condition, dict):
            continue
        if not condition.get("wait_any_debug_surface_v1") and "condition_bindings" not in outputs:
            continue
        evaluated = condition.get("evaluated_conditions", outputs.get("evaluated_conditions", []))
        condition_bindings = condition.get("condition_bindings", outputs.get("condition_bindings", []))
        if not isinstance(evaluated, list) or not isinstance(condition_bindings, list):
            continue
        event = trace.get(node_id)
        normalized_evaluated = [dict(item) for item in evaluated if isinstance(item, dict)]
        normalized_bindings = [dict(item) for item in condition_bindings if isinstance(item, dict)]
        connected_ports = [str(item.get("port", "")) for item in normalized_bindings if item.get("connected")]
        skipped_unbound = [
            item for item in normalized_evaluated
            if str(item.get("error", "")) == "WAIT_ANY_BOOL_UNBOUND_STRICT"
            or str(item.get("source", "")) == "unbound_external_bool"
        ]
        matched_items = [item for item in normalized_evaluated if bool(item.get("matched", False))]
        items.append(_jsonable({
            "schema_version": "wait_any_debug_surface_v1",
            "sequence": seq,
            "node_id": node_id,
            "op": event.op if event else "wait_any",
            "outcome": event.outcome if event else condition.get("route", ""),
            "route": condition.get("route", ""),
            "matched": bool(condition.get("matched", outputs.get("matched", False))),
            "matched_condition": condition.get("matched_condition", ""),
            "matched_index": condition.get("matched_index", outputs.get("matched_index", 0)),
            "matched_name": condition.get("matched_name", outputs.get("matched_name", "")),
            "matched_type": condition.get("matched_type", ""),
            "matched_score": condition.get("matched_score", outputs.get("matched_score")),
            "attempts": condition.get("attempts", outputs.get("attempts", 0)),
            "elapsed_ms": condition.get("elapsed_ms", outputs.get("elapsed_ms", 0)),
            "timeout_ms": condition.get("timeout_ms", 0),
            "interval_ms": condition.get("interval_ms", 0),
            "evaluated_condition_count": len(normalized_evaluated),
            "evaluated_conditions": normalized_evaluated,
            "condition_bindings": normalized_bindings,
            "connected_condition_bool_ports": connected_ports,
            "unbound_skipped_count": len(skipped_unbound),
            "matched_evaluated_conditions": [str(item.get("condition", item.get("case", ""))) for item in matched_items],
            "source_artifact": "runtime_node_results.wait_any",
        }))
    return items

def _scope_focus(recognition_focus: list[dict[str, Any]], target_focus: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build a UI-only Watcher / Monitor scope map.

    V4.15.6 deliberately keeps this as report data. It does not create a
    background monitor, DetectionBus, frame_id, ttl, or any RuntimePlan side
    effect. It only lets the UI explain which local Watcher event was observed
    by which Monitor node and consumed by which Target node.
    """

    watcher_items = [
        item for item in recognition_focus
        if isinstance(item, dict) and (item.get("watcher_name") or str(item.get("result_type", "")).startswith("watcher_"))
    ]
    monitor_items = [
        item for item in recognition_focus
        if isinstance(item, dict) and str(item.get("op", "")).startswith("monitor_")
    ]
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in watcher_items:
        watcher_name = str(item.get("watcher_name", "") or item.get("node_id", ""))
        watch_node = str(item.get("source_node", "") or item.get("node_id", ""))
        if str(item.get("op", "")).startswith("monitor_") and watch_node != item.get("node_id"):
            # This is a monitor's consumed copy of a watcher result, not the
            # defining watch node itself. It still helps owner detection below.
            continue
        key = (watcher_name, watch_node)
        if key in seen:
            continue
        seen.add(key)
        owners = [
            mon for mon in monitor_items
            if str(mon.get("watcher_name", "") or watcher_name) == watcher_name
            or (watch_node and str(mon.get("source_node", "")) == watch_node)
        ]
        consumers = [
            tgt for tgt in target_focus
            if str(tgt.get("consumed_watcher_name", "") or "") == watcher_name
            or (watch_node and str(tgt.get("source_node", "")) == watch_node)
        ]
        scope_type = "monitor_owned" if owners else "inline"
        owner_monitor_nodes = [str(mon.get("node_id", "")) for mon in owners if mon.get("node_id")]
        owner_monitor_names = [str(mon.get("monitor_name", "")) for mon in owners if mon.get("monitor_name")]
        consumed_by = [str(tgt.get("node_id", "")) for tgt in consumers if tgt.get("node_id")]
        out.append(_jsonable({
            "schema_version": SCOPE_CONTRACT_VERSION,
            "watcher_name": watcher_name,
            "watch_node": watch_node,
            "watch_op": item.get("op", ""),
            "scope_type": scope_type,
            "owner_scope": "",
            "owner_monitor_nodes": owner_monitor_nodes,
            "owner_monitor_names": owner_monitor_names,
            "subscribed_by_monitor": bool(owners),
            "consumed_by": consumed_by,
            "consumed_count": len(consumers),
            "event_visibility": "local_branch",
            "global_enabled": False,
            "global_state": "global_future_disabled_until_detection_bus",
            "runtime_semantics": "ui_contract_only",
            "lifecycle": "inline_once_or_monitor_owned",
            "range_rule": "Watcher is not global by default. Monitor owns only connected or explicit watcher results; future MonitorScope boxes may wrap a node range.",
            "matched_template": item.get("matched_template", ""),
            "watcher_outcome": item.get("watcher_outcome", ""),
            "scope": item.get("scope", ""),
            "declared_scope": item.get("declared_scope", ""),
            "effective_scope": item.get("effective_scope", ""),
            "active_scope": item.get("active_scope", ""),
            "scope_policy": item.get("scope_policy", ""),
            "scope_gate_accepted": item.get("scope_gate_accepted", True),
            "scope_gate_rejection_reason": item.get("scope_gate_rejection_reason", ""),
            "final_targets": [tgt.get("final_target", {}) for tgt in consumers],
            "source_artifact": "debug_surface_summary.scope_focus",
        }))
    return out


def _run_control_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    if not result.run_control and not result.run_id:
        return []
    snapshot = dict(result.run_control or {})
    return [_jsonable({
        "schema_version": "run_control_focus_v0_1",
        "run_id": result.run_id or snapshot.get("run_id", ""),
        "state": result.run_state or snapshot.get("state", ""),
        "started_at": result.run_started_at or snapshot.get("started_at", ""),
        "finished_at": result.run_finished_at or snapshot.get("finished_at", ""),
        "elapsed_ms": result.run_elapsed_ms or snapshot.get("elapsed_ms", 0),
        "tick_index": snapshot.get("tick_index", 0),
        "run_timeout_ms": snapshot.get("run_timeout_ms", 0),
        "stop_requested": snapshot.get("stop_requested", False),
        "cancel_requested": snapshot.get("cancel_requested", False),
        "pause_requested": snapshot.get("pause_requested", False),
        "event_count": len(result.control_events),
        "events": list(result.control_events)[-12:],
        "source_artifact": "runtime_run_result.run_control",
    })]





def _runtime_worker_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    metadata = getattr(result, "metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
    has_worker_marker = bool(
        metadata.get("worker_run_lifecycle_trace")
        or metadata.get("runtime_worker_thread")
        or metadata.get("runtime_worker_mode")
        or metadata.get("safe_ui_run_migration_decision")
        or str(getattr(result, "mode", "")).endswith("_worker")
    )
    if not has_worker_marker:
        return []
    state_snapshot = metadata.get("runtime_worker_state_snapshot") if isinstance(metadata.get("runtime_worker_state_snapshot"), dict) else {}
    decision = metadata.get("safe_ui_run_migration_decision") if isinstance(metadata.get("safe_ui_run_migration_decision"), dict) else {}
    run_control = dict(result.run_control or {})
    item = {
        "schema_version": "runtime_worker_lifecycle_focus_v0_1",
        "worker_run_lifecycle_trace": "worker_run_lifecycle_trace_v0_1",
        "runtime_worker_thread": bool(metadata.get("runtime_worker_thread", False)),
        "runtime_worker_version": metadata.get("runtime_worker_version", "runtime_worker_thread_v0_1" if metadata.get("runtime_worker_thread") else ""),
        "runtime_worker_label": metadata.get("runtime_worker_label", state_snapshot.get("label", "")),
        "runtime_worker_mode": metadata.get("runtime_worker_mode", ""),
        "runtime_worker_source_run_path": metadata.get("runtime_worker_source_run_path", ""),
        "runtime_worker_safe_ui_migration": bool(metadata.get("runtime_worker_safe_ui_migration", False)),
        "runtime_worker_fallback_reason": metadata.get("runtime_worker_fallback_reason", ""),
        "safe_ui_run_migration": metadata.get("safe_ui_run_migration", ""),
        "safe_ui_run_migration_decision": decision,
        "worker_state": state_snapshot,
        "run_id": result.run_id,
        "run_state": result.run_state,
        "mode": result.mode,
        "elapsed_ms": result.run_elapsed_ms,
        "stop_requested": bool(metadata.get("worker_stop_requested", run_control.get("stop_requested", False))),
        "cancel_requested": bool(metadata.get("worker_cancel_requested", run_control.get("cancel_requested", False))),
        "pause_requested": bool(metadata.get("worker_pause_requested", run_control.get("pause_requested", False))),
        "control_event_count": len(result.control_events),
        "control_events": list(result.control_events)[-12:],
        "boundary": metadata.get("worker_boundary", []),
        "source_artifact": "runtime_run_result.metadata",
    }
    return [_jsonable(item)]




def _worker_eligibility_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    metadata = getattr(result, "metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
    audit = metadata.get("runtime_service_requirement_audit")
    if not isinstance(audit, dict):
        audit = metadata.get("worker_eligibility_analysis")
    if not isinstance(audit, dict):
        audit = metadata.get("safe_ui_run_migration_decision")
    if not isinstance(audit, dict) or not audit:
        return []
    item = {
        "schema_version": "worker_eligibility_focus_v0_1",
        "runtime_service_requirement_audit": audit.get("schema_version", "runtime_service_requirement_audit_v0_1"),
        "worker_boundary_contract": audit.get("worker_boundary_contract", metadata.get("capture_vision_worker_boundary_contract", "")),
        "worker_eligibility_schema": audit.get("worker_eligibility_schema", "worker_eligibility_analysis_v0_1"),
        "worker_eligible": bool(audit.get("worker_eligible", audit.get("safe", False))),
        "safe_for_worker": bool(audit.get("safe_for_worker", audit.get("safe", False))),
        "fallback_reason": audit.get("fallback_reason", metadata.get("runtime_worker_fallback_reason", "")),
        "unsafe_reasons": list(audit.get("unsafe_reasons", [])) if isinstance(audit.get("unsafe_reasons", []), list) else [],
        "required_services": list(audit.get("required_services", [])) if isinstance(audit.get("required_services", []), list) else [],
        "service_counts": dict(audit.get("service_counts", {})) if isinstance(audit.get("service_counts", {}), dict) else {},
        "blocking_node_count": int(audit.get("blocking_node_count", 0) or 0),
        "blocking_nodes": list(audit.get("blocking_nodes", [])) if isinstance(audit.get("blocking_nodes", []), list) else [],
        "blocking_node_requirements": list(audit.get("blocking_node_requirements", [])) if isinstance(audit.get("blocking_node_requirements", []), list) else [],
        "policy": audit.get("policy", ""),
        "gated_headless_template_runtime_routing": audit.get("gated_headless_template_runtime_routing", {}) if isinstance(audit.get("gated_headless_template_runtime_routing", {}), dict) else {},
        "gated_headless_template_runtime_routing_contract": audit.get("gated_headless_template_runtime_routing_contract", ""),
        "headless_template_runtime_route_enabled": bool(audit.get("headless_template_runtime_route_enabled", False)),
        "worker_eligible_via_headless_template": bool(audit.get("worker_eligible_via_headless_template", False)),
        "source_artifact": "runtime_run_result.metadata.runtime_service_requirement_audit",
    }
    return [_jsonable(item)]


def _capture_provider_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    metadata = getattr(result, "metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
    audit = metadata.get("runtime_service_requirement_audit")
    if not isinstance(audit, dict):
        audit = metadata.get("worker_eligibility_analysis")
    if not isinstance(audit, dict):
        audit = metadata.get("safe_ui_run_migration_decision")
    if not isinstance(audit, dict):
        return []
    capture = audit.get("capture_provider_audit") if isinstance(audit.get("capture_provider_audit"), dict) else {}
    if not capture:
        return []
    item = {
        "schema_version": "capture_provider_focus_v0_1",
        "capture_provider_audit": capture.get("schema_version", "capture_provider_audit_v0_1"),
        "capture_provider_split_contract": capture.get("capture_provider_split_contract", ""),
        "headless_frame_schema": capture.get("headless_frame_schema", ""),
        "headless_template_probe_prototype": capture.get("headless_template_probe_prototype", ""),
        "current_capture_path_worker_safe": bool(capture.get("current_capture_path_worker_safe", True)),
        "blocking_node_count": int(capture.get("blocking_node_count", 0) or 0),
        "blocking_nodes": list(capture.get("blocking_nodes", [])) if isinstance(capture.get("blocking_nodes", []), list) else [],
        "headless_candidate_count": int(capture.get("headless_candidate_count", 0) or 0),
        "headless_candidate_nodes": list(capture.get("headless_candidate_nodes", [])) if isinstance(capture.get("headless_candidate_nodes", []), list) else [],
        "headless_template_probe_candidate_count": int(capture.get("headless_template_probe_candidate_count", 0) or 0),
        "headless_template_probe_candidate_nodes": list(capture.get("headless_template_probe_candidate_nodes", [])) if isinstance(capture.get("headless_template_probe_candidate_nodes", []), list) else [],
        "headless_template_node_adapter_schema": capture.get("headless_template_node_adapter_schema", ""),
        "headless_template_probe_request_schema": capture.get("headless_template_probe_request_schema", ""),
        "template_match_headless_node_adapter": (capture.get("headless_template_node_adapter", {}) if isinstance(capture.get("headless_template_node_adapter", {}), dict) else {}).get("adapter", capture.get("template_match_headless_node_adapter", "")),
        "headless_template_request_ready_count": int(capture.get("headless_template_request_ready_count", 0) or 0),
        "headless_template_request_ready_nodes": list(capture.get("headless_template_request_ready_nodes", [])) if isinstance(capture.get("headless_template_request_ready_nodes", []), list) else [],
        "headless_template_blocked_count": int(capture.get("headless_template_blocked_count", 0) or 0),
        "headless_template_blocked_nodes": list(capture.get("headless_template_blocked_nodes", [])) if isinstance(capture.get("headless_template_blocked_nodes", []), list) else [],
        "headless_template_node_adapter": capture.get("headless_template_node_adapter", {}) if isinstance(capture.get("headless_template_node_adapter", {}), dict) else {},
        "required_current_surfaces": list(capture.get("required_current_surfaces", [])) if isinstance(capture.get("required_current_surfaces", []), list) else [],
        "proposed_headless_providers": list(capture.get("proposed_headless_providers", [])) if isinstance(capture.get("proposed_headless_providers", []), list) else [],
        "provider_counts": dict(capture.get("provider_counts", {})) if isinstance(capture.get("provider_counts", {}), dict) else {},
        "provider_items": list(capture.get("provider_items", [])) if isinstance(capture.get("provider_items", []), list) else [],
        "gated_headless_template_runtime_routing": capture.get("gated_headless_template_runtime_routing", {}) if isinstance(capture.get("gated_headless_template_runtime_routing", {}), dict) else {},
        "gated_headless_template_runtime_routing_contract": capture.get("gated_headless_template_runtime_routing_contract", ""),
        "source_artifact": "runtime_run_result.metadata.runtime_service_requirement_audit.capture_provider_audit",
    }
    return [_jsonable(item)]


def _event_bus_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    snapshot = dict(result.event_bus or {})
    if not snapshot and not result.detection_events:
        return []
    events = list(result.detection_events or snapshot.get("events", []))
    matched = [event for event in events if isinstance(event, dict) and bool(event.get("matched", False))]
    expired = [event for event in events if isinstance(event, dict) and bool(event.get("expired", False))]
    return [_jsonable({
        "schema_version": "event_bus_focus_v1",
        "run_id": result.run_id or snapshot.get("run_id", ""),
        "event_count": len(events),
        "active_event_count": snapshot.get("active_event_count", len(events) - len(expired)),
        "expired_event_count": snapshot.get("expired_event_count", len(expired)),
        "matched_event_count": len(matched),
        "default_ttl_ms": snapshot.get("default_ttl_ms", 0),
        "default_max_age_ms": snapshot.get("default_max_age_ms", 0),
        "latest_event": snapshot.get("latest_event", events[-1] if events else {}),
        "latest_active_event": snapshot.get("latest_active_event", {}),
        "latest_matched_event": snapshot.get("latest_matched_event", {}),
        "consumer_guard": snapshot.get("consumer_guard", {}),
        "consumer_candidate_count": (snapshot.get("consumer_guard", {}) if isinstance(snapshot.get("consumer_guard", {}), dict) else {}).get("candidate_count", 0),
        "consumer_rejected_count": (snapshot.get("consumer_guard", {}) if isinstance(snapshot.get("consumer_guard", {}), dict) else {}).get("rejected_count", 0),
        "events": events[-12:],
        "source_artifact": "runtime_run_result.event_bus",
    })]


def _state_assert_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    items: list[dict[str, Any]] = []
    for node_id, outputs in result.data_outputs.items():
        if not isinstance(outputs, dict):
            continue
        record = outputs.get("state_assert")
        if isinstance(record, dict):
            event = trace.get(node_id)
            item = dict(record)
            item.setdefault("schema_version", "state_assert_focus_v0_1")
            item.setdefault("node_id", node_id)
            item.setdefault("outcome", getattr(event, "outcome", "") if event else ("success" if item.get("matched") else "failure"))
            item.setdefault("detail", getattr(event, "detail", "") if event else "")
            item["source_artifact"] = "runtime_run_result.data_outputs.state_assert"
            items.append(_jsonable(item))
            continue
        event = trace.get(node_id)
        if event is not None and getattr(event, "op", "") == "state_assert":
            items.append(_jsonable({
                "schema_version": "state_assert_focus_v0_1",
                "node_id": node_id,
                "expected_state": "",
                "current_state": "",
                "active_scope": "",
                "matched": getattr(event, "outcome", "") == "success",
                "outcome": getattr(event, "outcome", ""),
                "detail": getattr(event, "detail", ""),
                "source_artifact": "runtime_trace.state_assert",
            }))
    return items


def _state_machine_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    snapshot = dict(result.state_machine or {})
    if not snapshot:
        return []
    return [_jsonable({
        "schema_version": "state_machine_focus_v0_1",
        "run_id": result.run_id or snapshot.get("run_id", ""),
        "enabled": snapshot.get("enabled", True),
        "initial_state": snapshot.get("initial_state", ""),
        "current_state": snapshot.get("current_state", ""),
        "default_scope": snapshot.get("default_scope", ""),
        "active_scope": snapshot.get("active_scope", ""),
        "transition_count": snapshot.get("transition_count", 0),
        "transitions": list(snapshot.get("transitions", []))[-12:] if isinstance(snapshot.get("transitions"), list) else [],
        "last_transition": (list(snapshot.get("transitions", []))[-1] if isinstance(snapshot.get("transitions"), list) and snapshot.get("transitions") else {}),
        "transition_path": " -> ".join([str(t.get("to_state", "")) for t in snapshot.get("transitions", []) if isinstance(t, dict) and t.get("to_state")]) if isinstance(snapshot.get("transitions"), list) else "",
        "scopes": list(snapshot.get("scopes", [])) if isinstance(snapshot.get("scopes"), list) else [],
        "source_artifact": "runtime_run_result.state_machine",
    })]


def _monitor_scope_focus_v1(result: RuntimeRunResult) -> list[dict[str, Any]]:
    snapshot = dict(result.monitor_scope or {})
    if not snapshot:
        return []
    return [_jsonable({
        "schema_version": "monitor_scope_focus_v1",
        "run_id": result.run_id or snapshot.get("run_id", ""),
        "current_state": snapshot.get("current_state", ""),
        "active_scope": snapshot.get("active_scope", ""),
        "scope_count": snapshot.get("scope_count", 0),
        "active_scope_record": snapshot.get("active_scope_record", {}),
        "scopes": list(snapshot.get("scopes", [])) if isinstance(snapshot.get("scopes"), list) else [],
        "source_artifact": "runtime_run_result.monitor_scope",
    })]

def build_debug_surface_summary(result: RuntimeRunResult, *, project_path: str = "") -> dict[str, Any]:
    recognition_focus = _recognition_focus(result)
    target_focus = _target_focus(result)
    input_focus = _input_focus(result)
    attention = _attention_items(result)
    scope_focus = _scope_focus(recognition_focus, target_focus)
    condition_group_focus = _condition_group_focus(result)
    wait_any_focus = _wait_any_focus(result)
    run_control_focus = _run_control_focus(result)
    runtime_worker_focus = _runtime_worker_focus(result)
    worker_eligibility_focus = _worker_eligibility_focus(result)
    capture_provider_focus = _capture_provider_focus(result)
    headless_template_coordinate_focus = _headless_template_coordinate_focus(result)
    headless_template_action_target_focus = _headless_template_action_target_focus(result)
    event_bus_focus = _event_bus_focus(result)
    state_machine_focus = _state_machine_focus(result)
    monitor_scope_focus_v1 = _monitor_scope_focus_v1(result)
    state_assert_focus = _state_assert_focus(result)
    multi_template_nodes = [item for item in recognition_focus if item.get("matched_template") or item.get("candidate_count")]
    watcher_nodes = [item for item in recognition_focus if str(item.get("result_type", "")).startswith("watcher_") or item.get("watcher_name")]
    return {
        "schema_version": DEBUG_SURFACE_SUMMARY_SCHEMA_VERSION,
        "summary_kind": "debug_surface_summary",
        "project_path": project_path,
        "mode": result.mode,
        "ok": result.ok,
        "error": result.error,
        "visited": list(result.visited),
        "visited_count": len(result.visited),
        "recognition_focus": recognition_focus,
        "target_focus": target_focus,
        "input_focus": input_focus,
        "attention_focus": attention,
        "scope_focus": scope_focus,
        "condition_group_focus": condition_group_focus,
        "wait_any_focus": wait_any_focus,
        "run_control_focus": run_control_focus,
        "runtime_worker_focus": runtime_worker_focus,
        "worker_eligibility_focus": worker_eligibility_focus,
        "capture_provider_focus": capture_provider_focus,
        "headless_template_coordinate_focus": headless_template_coordinate_focus,
        "headless_template_action_target_focus": headless_template_action_target_focus,
        "event_bus_focus": event_bus_focus,
        "state_machine_focus": state_machine_focus,
        "monitor_scope_focus_v1": monitor_scope_focus_v1,
        "state_assert_focus": state_assert_focus,
        "scope_contract": {
            "schema_version": SCOPE_CONTRACT_VERSION,
            "default_scope": "inline",
            "monitor_owned_scope": "connected_or_explicit_watchers_only",
            "global_scope": "global_future_requires_detection_bus",
            "runtime_semantics": "ui_contract_only",
            "rule": "Watcher 默认不全局；Monitor 只调度连接/显式订阅 Watcher；ActionTarget 只消费指定或上游事件。",
        },
        "counts": {
            "recognition": len(recognition_focus),
            "target": len(target_focus),
            "input": len(input_focus),
            "attention": len(attention),
            "multi_template": len(multi_template_nodes),
            "watcher": len(watcher_nodes),
            "scope": len(scope_focus),
            "condition_group": len(condition_group_focus),
            "wait_any": len(wait_any_focus),
            "run_control": len(run_control_focus),
            "runtime_worker": len(runtime_worker_focus),
            "worker_eligibility": len(worker_eligibility_focus),
            "capture_provider": len(capture_provider_focus),
            "headless_template_coordinate": len(headless_template_coordinate_focus),
            "headless_template_action_target": len(headless_template_action_target_focus),
            "event_bus": len(event_bus_focus),
            "detection_event": len(result.detection_events),
            "state_machine": len(state_machine_focus),
            "monitor_scope_v1": len(monitor_scope_focus_v1),
            "state_assert": len(state_assert_focus),
        },
        "last_condition_group_focus": condition_group_focus[-1] if condition_group_focus else {},
        "last_wait_any_focus": wait_any_focus[-1] if wait_any_focus else {},
        "last_run_control_focus": run_control_focus[-1] if run_control_focus else {},
        "last_runtime_worker_focus": runtime_worker_focus[-1] if runtime_worker_focus else {},
        "last_worker_eligibility_focus": worker_eligibility_focus[-1] if worker_eligibility_focus else {},
        "last_capture_provider_focus": capture_provider_focus[-1] if capture_provider_focus else {},
        "last_headless_template_coordinate_focus": headless_template_coordinate_focus[-1] if headless_template_coordinate_focus else {},
        "last_headless_template_action_target_focus": headless_template_action_target_focus[-1] if headless_template_action_target_focus else {},
        "last_event_bus_focus": event_bus_focus[-1] if event_bus_focus else {},
        "last_state_machine_focus": state_machine_focus[-1] if state_machine_focus else {},
        "last_monitor_scope_focus_v1": monitor_scope_focus_v1[-1] if monitor_scope_focus_v1 else {},
        "last_state_assert_focus": state_assert_focus[-1] if state_assert_focus else {},
        "last_recognition_focus": recognition_focus[-1] if recognition_focus else {},
        "last_target_focus": target_focus[-1] if target_focus else {},
        "last_input_focus": input_focus[-1] if input_focus else {},
        "ui_hint": {
            "primary_tabs": ["运行报告", "预览索引", "Watcher / Monitor", "Scope / 范围", "调试产物"],
            "recommended_cards": ["run_control", "runtime_worker", "worker_lifecycle", "worker_eligibility", "capture_provider", "headless_frame", "headless_template_probe", "headless_template_coordinate", "headless_template_action_target", "capture_vision_boundary", "state_machine", "monitor_scope", "state_assert", "matched_template", "candidates", "connected_templates", "resource_binding", "condition_group_cases", "condition_group_bindings", "wait_any_conditions", "wait_any_bindings", "consumed_watcher", "watcher_scope", "owner_monitor", "final_target", "input_focus"],
            "layout_note": "This file is a UI-readable summary. It does not change RuntimePlan semantics.",
        },
    }


def render_debug_surface_summary_text(summary: dict[str, Any]) -> str:
    counts = summary.get("counts", {}) if isinstance(summary.get("counts"), dict) else {}
    lines = [
        "Automation Studio Debug Surface Summary v1",
        "==========================================",
        f"Project: {summary.get('project_path', '')}",
        f"Mode: {summary.get('mode', '')}",
        f"OK: {summary.get('ok')}",
        f"Visited: {summary.get('visited_count')} nodes",
        f"Counts: recognition={counts.get('recognition', 0)} target={counts.get('target', 0)} input={counts.get('input', 0)} attention={counts.get('attention', 0)} multi_template={counts.get('multi_template', 0)} watcher={counts.get('watcher', 0)} scope={counts.get('scope', 0)} condition_group={counts.get('condition_group', 0)} wait_any={counts.get('wait_any', 0)} run_control={counts.get('run_control', 0)} runtime_worker={counts.get('runtime_worker', 0)} worker_eligibility={counts.get('worker_eligibility', 0)} event_bus={counts.get('event_bus', 0)} detection_event={counts.get('detection_event', 0)} state_machine={counts.get('state_machine', 0)} monitor_scope_v1={counts.get('monitor_scope_v1', 0)} state_assert={counts.get('state_assert', 0)} capture_provider={counts.get('capture_provider', 0)} headless_template_coordinate={counts.get('headless_template_coordinate', 0)} headless_template_action_target={counts.get('headless_template_action_target', 0)}",
        "",
        "RunControl focus:",
    ]
    for item in summary.get("run_control_focus", [])[:4]:
        if isinstance(item, dict):
            lines.append(
                f"  - run_id={item.get('run_id')} state={item.get('state')} ticks={item.get('tick_index')} elapsed_ms={item.get('elapsed_ms')} timeout_ms={item.get('run_timeout_ms')} events={item.get('event_count')}"
            )
    lines.extend(["", "Runtime Worker focus:"])
    for item in summary.get("runtime_worker_focus", [])[:4]:
        if isinstance(item, dict):
            lines.append(
                f"  - worker={item.get('runtime_worker_thread')} mode={item.get('runtime_worker_mode') or '-'} source={item.get('runtime_worker_source_run_path') or '-'} safe_migration={item.get('runtime_worker_safe_ui_migration')} fallback={item.get('runtime_worker_fallback_reason') or '-'} state={item.get('run_state')} events={item.get('control_event_count')}"
            )
    lines.extend(["", "Worker Eligibility focus:"])
    for item in summary.get("worker_eligibility_focus", [])[:4]:
        if isinstance(item, dict):
            lines.append(
                f"  - eligible={item.get('worker_eligible')} boundary={item.get('worker_boundary_contract') or '-'} fallback={item.get('fallback_reason') or '-'} services={','.join(str(x) for x in item.get('required_services', []) or []) or '-'} blocking={','.join(str(x) for x in item.get('blocking_nodes', []) or []) or '-'}"
            )
    lines.extend(["", "Capture Provider / Headless Frame focus:"])
    for item in summary.get("capture_provider_focus", [])[:4]:
        if isinstance(item, dict):
            lines.append(
                f"  - contract={item.get('capture_provider_split_contract') or '-'} headless_frame={item.get('headless_frame_schema') or '-'} current_worker_safe={item.get('current_capture_path_worker_safe')} blocking={','.join(str(x) for x in item.get('blocking_nodes', []) or []) or '-'} headless_candidates={','.join(str(x) for x in item.get('headless_candidate_nodes', []) or []) or '-'} headless_template_probe={item.get('headless_template_probe_prototype') or '-'}"
            )
            surfaces = ",".join(str(x) for x in item.get("required_current_surfaces", []) or []) or "-"
            proposed = ",".join(str(x) for x in item.get("proposed_headless_providers", []) or []) or "-"
            headless_template_nodes = ",".join(str(x) for x in item.get("headless_template_probe_candidate_nodes", []) or []) or "-"
            lines.append(f"    · current_surfaces={surfaces} proposed_headless={proposed} headless_template_probe_candidates={headless_template_nodes}")
            ready = ",".join(str(x) for x in item.get("headless_template_request_ready_nodes", []) or []) or "-"
            blocked = ",".join(str(x) for x in item.get("headless_template_blocked_nodes", []) or []) or "-"
            lines.append(f"    · headless_node_adapter={item.get('template_match_headless_node_adapter') or '-'} request_schema={item.get('headless_template_probe_request_schema') or '-'} ready={ready} blocked={blocked}")
            routing = item.get("gated_headless_template_runtime_routing") if isinstance(item.get("gated_headless_template_runtime_routing"), dict) else {}
            if routing:
                route_nodes = ",".join(str(x) for x in routing.get("route_nodes", []) or []) or "-"
                lines.append(f"    · gated_headless_runtime={routing.get('contract', '-')} enabled={routing.get('routing_enabled')} route_nodes={route_nodes} fallback={routing.get('fallback_reason') or '-'}")
    lines.extend(["", "Headless Template Coordinate focus:"])
    for item in summary.get("headless_template_coordinate_focus", [])[:8]:
        if isinstance(item, dict):
            center = item.get("center") if isinstance(item.get("center"), dict) else {}
            offset = item.get("region_offset") if isinstance(item.get("region_offset"), dict) else {}
            frame_size = item.get("frame_size") if isinstance(item.get("frame_size"), dict) else {}
            template_size = item.get("template_size") if isinstance(item.get("template_size"), dict) else {}
            lines.append(
                f"  - {item.get('node_id')} provider={item.get('provider') or '-'} center=({center.get('x')},{center.get('y')}) space={item.get('coordinate_space')} offset=({offset.get('x')},{offset.get('y')}) frame={frame_size.get('width','-')}x{frame_size.get('height','-')} template={template_size.get('width','-')}x{template_size.get('height','-')} contract={item.get('coordinate_contract') or '-'}"
            )
    lines.extend(["", "Headless Template ActionTarget focus:"])
    for item in summary.get("headless_template_action_target_focus", [])[:8]:
        if isinstance(item, dict):
            rec = item.get("recognition_center") if isinstance(item.get("recognition_center"), dict) else {}
            tgt = item.get("target_xy") if isinstance(item.get("target_xy"), dict) else {}
            final = item.get("final_target") if isinstance(item.get("final_target"), dict) else {}
            inputs = item.get("dry_run_inputs") if isinstance(item.get("dry_run_inputs"), list) else []
            input_part = ""
            if inputs and isinstance(inputs[0], dict):
                inp = inputs[0]
                input_part = f" input={inp.get('input_node')} ({inp.get('input_x')},{inp.get('input_y')}) backend={inp.get('input_backend')} dry_run={inp.get('input_dry_run')} real={inp.get('real_input_enabled')}"
            lines.append(
                f"  - target={item.get('target_node')} source={item.get('source_kind')} rec=({rec.get('x')},{rec.get('y')}) target=({tgt.get('x')},{tgt.get('y')}) final=({final.get('x')},{final.get('y')}) space={item.get('coordinate_space')} provider={item.get('provider') or '-'} contract={item.get('coordinate_contract') or '-'}{input_part}"
            )
    lines.extend(["", "EventBus focus:"])
    for item in summary.get("event_bus_focus", [])[:4]:
        if isinstance(item, dict):
            lines.append(
                f"  - run_id={item.get('run_id')} events={item.get('event_count')} active={item.get('active_event_count')} expired={item.get('expired_event_count')} matched={item.get('matched_event_count')}"
            )
    lines.extend(["", "StateMachine / MonitorScope focus:"])
    for item in summary.get("state_machine_focus", [])[:4]:
        if isinstance(item, dict):
            path = item.get("transition_path") or "-"
            lines.append(
                f"  - state current={item.get('current_state')} initial={item.get('initial_state')} scope={item.get('active_scope')} transitions={item.get('transition_count')} path={path}"
            )
            for transition in item.get("transitions", [])[:6]:
                if isinstance(transition, dict):
                    lines.append(
                        f"    · transition {transition.get('from_state')} -> {transition.get('to_state')} scope={transition.get('scope')} node={transition.get('node_id')}"
                    )
    for item in summary.get("monitor_scope_focus_v1", [])[:4]:
        if isinstance(item, dict):
            lines.append(
                f"  - monitor_scope current_state={item.get('current_state')} active_scope={item.get('active_scope')} scopes={item.get('scope_count')}"
            )
    for item in summary.get("state_assert_focus", [])[:8]:
        if isinstance(item, dict):
            lines.append(
                f"  - assert node={item.get('node_id')} expected={item.get('expected_state') or '<any>'} current={item.get('current_state')} scope={item.get('active_scope')} matched={item.get('matched')} outcome={item.get('outcome')}"
            )
    lines.extend(["", "Recognition focus:"])
    for item in summary.get("recognition_focus", [])[:12]:
        if not isinstance(item, dict):
            continue
        point = item.get("point") if isinstance(item.get("point"), dict) else {}
        extra = ""
        if item.get("matched_template") or item.get("candidate_count"):
            extra += f" matched_template={item.get('matched_template') or '-'} index={item.get('matched_index')} mode={item.get('selection_mode') or '-'} candidates={item.get('candidate_count')}"
        if item.get("evidence_origin"):
            extra += f" origin={item.get('evidence_origin')}"
        if item.get("wait_attempts") or item.get("wait_timeout"):
            extra += f" wait_attempts={item.get('wait_attempts')} matched_at={item.get('wait_matched_at')} wait_timeout={item.get('wait_timeout')} wait_outcome={item.get('wait_outcome') or '-'}"
        if item.get("connected_template_count"):
            extra += f" connected_templates={item.get('connected_template_count')} selected_source={item.get('selected_template_source') or '-'} priority={item.get('selected_template_priority')}"
        if item.get("watcher_outcome"):
            extra += f" watcher_outcome={item.get('watcher_outcome')} stable={item.get('stable_hits_current')}/{item.get('stable_hits_required')}"
        if item.get("scope") or item.get("active_scope"):
            extra += f" scope={item.get('scope') or '-'} active_scope={item.get('active_scope') or '-'} scope_policy={item.get('scope_policy') or '-'} scope_gate={item.get('scope_gate_accepted')} reason={item.get('scope_gate_rejection_reason') or '-'}"
        lines.append(
            f"  - {item.get('node_id')} op={item.get('op')} matched={item.get('matched')} score={item.get('score')} point=({point.get('x')},{point.get('y')}) space={item.get('coordinate_space')}{extra}"
        )
    lines.append("")
    lines.append("Target focus:")
    for item in summary.get("target_focus", [])[:12]:
        if not isinstance(item, dict):
            continue
        final = item.get("final_target") if isinstance(item.get("final_target"), dict) else {}
        extra = ""
        if item.get("consumed_watcher_name"):
            extra += f" watcher={item.get('consumed_watcher_name')} event={item.get('consumed_event_outcome')}"
        if item.get("matched_template"):
            extra += f" matched_template={item.get('matched_template')}"
        lines.append(
            f"  - {item.get('node_id')} source={item.get('source_kind')} target=({item.get('x')},{item.get('y')}) final=({final.get('x')},{final.get('y')}) space={item.get('coordinate_space')} anchor={item.get('anchor_source')}{extra}"
        )
    lines.append("")
    lines.append("Input focus:")
    for item in summary.get("input_focus", [])[:12]:
        if not isinstance(item, dict):
            continue
        xy = item.get("resolved_xy") if isinstance(item.get("resolved_xy"), dict) else {}
        target_x = xy.get("x", item.get("x"))
        target_y = xy.get("y", item.get("y"))
        transform = ""
        if item.get("target_space_before") or item.get("target_space_after"):
            transform = f" transform={item.get('target_space_before')}->{item.get('target_space_after')}"
        window = item.get("resolved_window") if isinstance(item.get("resolved_window"), dict) else {}
        window_part = f" hwnd={window.get('hwnd')}" if window.get("hwnd") else ""
        lines.append(
            f"  - {item.get('node_id')} action={item.get('action')} backend={item.get('backend')} dry_run={item.get('dry_run')} target=({target_x},{target_y}) space={item.get('coordinate_space')}{transform}{window_part} source={item.get('target_source_kind')} risk={item.get('risk_level')}"
        )
    lines.append("")
    lines.append("ConditionGroup focus:")
    for item in summary.get("condition_group_focus", [])[:12]:
        if not isinstance(item, dict):
            continue
        connected = ",".join(str(x) for x in item.get("connected_case_bool_ports", []) if x) or "-"
        lines.append(
            f"  - {item.get('node_id')} route={item.get('route')} matched={item.get('matched')} case={item.get('matched_case')} checked={item.get('evaluated_case_count')} connected={connected} unbound_skipped={item.get('unbound_skipped_count')}"
        )
        for case in item.get("evaluated_conditions", [])[:5]:
            if isinstance(case, dict):
                lines.append(
                    f"      · {case.get('case')} enabled={case.get('enabled')} matched={case.get('matched')} source={case.get('source')} ready={case.get('ready')} detail={case.get('detail', '')}"
                )

    lines.append("")
    lines.append("WaitAny focus:")
    for item in summary.get("wait_any_focus", [])[:12]:
        if not isinstance(item, dict):
            continue
        connected = ",".join(str(x) for x in item.get("connected_condition_bool_ports", []) if x) or "-"
        lines.append(
            f"  - {item.get('node_id')} route={item.get('route')} matched={item.get('matched')} condition={item.get('matched_condition')} attempts={item.get('attempts')} checked={item.get('evaluated_condition_count')} connected={connected}"
        )
        for cond in item.get("evaluated_conditions", [])[:5]:
            if isinstance(cond, dict):
                lines.append(
                    f"      · {cond.get('condition', cond.get('case'))} attempt={cond.get('attempt')} matched={cond.get('matched')} source={cond.get('source')} ready={cond.get('ready')} detail={cond.get('detail', '')}"
                )

    lines.append("")
    lines.append("Watcher / Monitor Scope focus:")
    for item in summary.get("scope_focus", [])[:12]:
        if not isinstance(item, dict):
            continue
        owners = ",".join(str(x) for x in item.get("owner_monitor_nodes", []) if x) or "-"
        consumers = ",".join(str(x) for x in item.get("consumed_by", []) if x) or "-"
        lines.append(
            f"  - watcher={item.get('watcher_name')} node={item.get('watch_node')} scope={item.get('scope_type')} owners={owners} consumed_by={consumers} global={item.get('global_enabled')} rule={item.get('range_rule')} declared_scope={item.get('declared_scope') or '-'} effective_scope={item.get('effective_scope') or item.get('scope') or '-'} active_scope={item.get('active_scope') or '-'} scope_policy={item.get('scope_policy') or '-'} scope_gate={item.get('scope_gate_accepted')} reason={item.get('scope_gate_rejection_reason') or '-'}"
        )
    if summary.get("attention_focus"):
        lines.append("")
        lines.append("Attention focus:")
        for item in summary.get("attention_focus", [])[:12]:
            if isinstance(item, dict):
                lines.append(f"  - {item.get('node_id')} op={item.get('op')} outcome={item.get('outcome')} {item.get('detail', '')}")
    return "\n".join(lines).rstrip() + "\n"


def write_debug_surface_summary(
    result: RuntimeRunResult,
    *,
    project_path: str = "",
    output_dir: str | Path = DEFAULT_DEBUG_SURFACE_DIR,
    summary: dict[str, Any] | None = None,
    preloaded_into: dict[str, Any] | None = None,
) -> dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = summary if summary is not None else build_debug_surface_summary(result, project_path=project_path)
    payloads: dict[str, Any] = {
        DEBUG_SURFACE_SUMMARY_JSON: summary,
        DEBUG_SURFACE_SUMMARY_TXT: render_debug_surface_summary_text(summary),
    }
    if preloaded_into is not None:
        preloaded_into.update(payloads)
    written: dict[str, Path] = {}
    for filename, payload in payloads.items():
        path = output_dir / filename
        if filename.endswith(".json"):
            rec_focus = payload.get("recognition_focus", []) if isinstance(payload, dict) else []
            if isinstance(rec_focus, list) and len(rec_focus) > 200:
                path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
            else:
                path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        else:
            path.write_text(str(payload), encoding="utf-8")
        written[filename] = path
    return written


def _load_json(path: Path, report: DebugSurfaceSummaryReport) -> dict[str, Any] | None:
    if not path.exists():
        report.error("DEBUG_SURFACE_SUMMARY_FILE_MISSING", f"required summary missing: {path.name}", path)
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        report.error("DEBUG_SURFACE_SUMMARY_JSON_INVALID", f"failed to parse JSON: {exc}", path)
        return None
    if not isinstance(value, dict):
        report.error("DEBUG_SURFACE_SUMMARY_SHAPE_INVALID", "summary root must be an object", path)
        return None
    return value


def check_debug_surface_summary(root: str | Path = ".", summary_dir: str | Path = DEFAULT_DEBUG_SURFACE_DIR) -> DebugSurfaceSummaryReport:
    root = Path(root)
    base = Path(summary_dir)
    if not base.is_absolute():
        base = root / base
    report = DebugSurfaceSummaryReport()
    for filename in REQUIRED_DEBUG_SURFACE_FILES:
        path = base / filename
        if not path.exists():
            report.error("DEBUG_SURFACE_SUMMARY_FILE_MISSING", f"required summary missing: {filename}", path)
        elif filename.endswith(".txt") and not path.read_text(encoding="utf-8").strip():
            report.error("DEBUG_SURFACE_SUMMARY_TEXT_EMPTY", f"text summary is empty: {filename}", path)
    payload = _load_json(base / DEBUG_SURFACE_SUMMARY_JSON, report)
    if payload is None:
        return report
    if payload.get("schema_version") != DEBUG_SURFACE_SUMMARY_SCHEMA_VERSION:
        report.error("DEBUG_SURFACE_SUMMARY_SCHEMA_MISMATCH", f"expected schema_version={DEBUG_SURFACE_SUMMARY_SCHEMA_VERSION!r}", base / DEBUG_SURFACE_SUMMARY_JSON)
    for key in ("recognition_focus", "target_focus", "input_focus", "attention_focus", "scope_focus", "condition_group_focus", "wait_any_focus", "run_control_focus", "runtime_worker_focus", "worker_eligibility_focus", "capture_provider_focus", "headless_template_coordinate_focus", "headless_template_action_target_focus", "event_bus_focus", "scope_contract", "counts", "ui_hint"):
        if key not in payload:
            report.error("DEBUG_SURFACE_SUMMARY_FIELD_MISSING", f"summary missing {key!r}", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("recognition_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_RECOGNITION_INVALID", "recognition_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("target_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_TARGET_INVALID", "target_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("input_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_INPUT_INVALID", "input_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("scope_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_SCOPE_INVALID", "scope_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("condition_group_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_CONDITION_GROUP_INVALID", "condition_group_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("wait_any_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_WAIT_ANY_INVALID", "wait_any_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("run_control_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_RUN_CONTROL_INVALID", "run_control_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("runtime_worker_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_RUNTIME_WORKER_INVALID", "runtime_worker_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("worker_eligibility_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_WORKER_ELIGIBILITY_INVALID", "worker_eligibility_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("capture_provider_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_CAPTURE_PROVIDER_INVALID", "capture_provider_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("headless_template_coordinate_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_HEADLESS_TEMPLATE_COORDINATE_INVALID", "headless_template_coordinate_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    if not isinstance(payload.get("headless_template_action_target_focus"), list):
        report.error("DEBUG_SURFACE_SUMMARY_HEADLESS_TEMPLATE_ACTION_TARGET_INVALID", "headless_template_action_target_focus must be a list", base / DEBUG_SURFACE_SUMMARY_JSON)
    for idx, item in enumerate(payload.get("recognition_focus", []) if isinstance(payload.get("recognition_focus"), list) else []):
        if not isinstance(item, dict):
            report.error("DEBUG_SURFACE_SUMMARY_RECOGNITION_ITEM_INVALID", f"recognition_focus item #{idx} is not an object", base / DEBUG_SURFACE_SUMMARY_JSON)
            continue
        for key in ("node_id", "op", "matched", "score", "point", "coordinate_space", "matched_template", "candidate_count", "connected_template_count", "connected_templates"):
            if key not in item:
                report.error("DEBUG_SURFACE_SUMMARY_RECOGNITION_FIELD_MISSING", f"recognition_focus item #{idx} missing {key!r}", base / DEBUG_SURFACE_SUMMARY_JSON)
    for idx, item in enumerate(payload.get("target_focus", []) if isinstance(payload.get("target_focus"), list) else []):
        if not isinstance(item, dict):
            report.error("DEBUG_SURFACE_SUMMARY_TARGET_ITEM_INVALID", f"target_focus item #{idx} is not an object", base / DEBUG_SURFACE_SUMMARY_JSON)
            continue
        for key in ("node_id", "x", "y", "coordinate_space", "source_kind", "final_target"):
            if key not in item:
                report.error("DEBUG_SURFACE_SUMMARY_TARGET_FIELD_MISSING", f"target_focus item #{idx} missing {key!r}", base / DEBUG_SURFACE_SUMMARY_JSON)

    for idx, item in enumerate(payload.get("scope_focus", []) if isinstance(payload.get("scope_focus"), list) else []):
        if not isinstance(item, dict):
            report.error("DEBUG_SURFACE_SUMMARY_SCOPE_ITEM_INVALID", f"scope_focus item #{idx} is not an object", base / DEBUG_SURFACE_SUMMARY_JSON)
            continue
        for key in ("watcher_name", "watch_node", "scope_type", "runtime_semantics", "global_enabled", "range_rule"):
            if key not in item:
                report.error("DEBUG_SURFACE_SUMMARY_SCOPE_FIELD_MISSING", f"scope_focus item #{idx} missing {key!r}", base / DEBUG_SURFACE_SUMMARY_JSON)
    return report


def print_debug_surface_summary(root: str | Path = ".", *, check: bool = False, summary_dir: str | Path = DEFAULT_DEBUG_SURFACE_DIR, print_text: bool = False) -> int:
    base = Path(summary_dir)
    if not base.is_absolute():
        base = Path(root) / base
    print("Debug Surface Summary v1")
    print("========================")
    print(f"summary_dir={base}")
    print("Required files:")
    for filename in REQUIRED_DEBUG_SURFACE_FILES:
        print(f"  - {filename}")
    if print_text:
        path = base / DEBUG_SURFACE_SUMMARY_TXT
        print()
        print(f"--- {DEBUG_SURFACE_SUMMARY_TXT} ---")
        if path.exists():
            print(path.read_text(encoding="utf-8"), end="")
        else:
            print(f"[MISSING] {path}")
    if not check:
        return 0
    check_report = check_debug_surface_summary(root=root, summary_dir=summary_dir)
    for issue in check_report.issues:
        print(issue.format())
    if check_report.ok:
        print(f"[OK] debug surface summary passed: {check_report.summary_line()}")
        return 0
    print(f"[ERROR] debug surface summary failed: {check_report.summary_line()}")
    return 1
