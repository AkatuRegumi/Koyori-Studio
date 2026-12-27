from __future__ import annotations

import gzip
from collections import Counter
from hashlib import sha256
import json
import os
import shutil
import zlib
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any, Mapping

from automation_studio.runtime_plan.runner import RuntimeRunResult, RuntimeTraceEvent
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.debug_surface_summary import build_debug_surface_summary, to_jsonable as _jsonable
from automation_studio.run_battle_report import (
    BATTLE_REPORT_VIEW, battle_trace_for_archive, project_battle_event, project_run_battle_report,
)

if TYPE_CHECKING:
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunOutcome

REPORT_SCHEMA_VERSION = "run_report_v2"
DEFAULT_REPORT_DIR = "runs/latest"

RUN_SUMMARY_JSON = "run_summary.json"
RUN_SUMMARY_TXT = "run_summary.txt"
FAILURE_REPORT_JSON = "failure_report.json"
FAILURE_REPORT_TXT = "failure_report.txt"
DEBUG_TIMELINE_JSON = "debug_timeline.json"
CANONICAL_RUN_EVIDENCE_JSON = "canonical_run_evidence.json"
CANONICAL_RUN_EVIDENCE_JSON_GZ = "canonical_run_evidence.json.gz"
CANONICAL_RUN_SUMMARY_JSON = "canonical_run_summary.json"

_DETECTION_FIELDS_TO_SHARE = (
    ("payload", "capture_source"),
    ("metadata", "headless_template_candidate"),
    ("metadata", "headless_template_probe_request"),
    ("metadata", "routing_report"),
)

_SUPERVISED_RECEIPT_FIELDS_TO_SHARE = (
    ("input_result", "backend_capabilities"),
    ("input_result", "activation_result"),
    ("input_result", "resolved_window"),
    ("metadata", "process_integrity_parity"),
    ("metadata", "foreground_activation"),
    ("metadata", "sendinput_scancode"),
    ("metadata", "bound_window"),
    ("metadata", "foreground_stability"),
    ("metadata", "hybrid_input_backend"),
    ("metadata", "process_integrity_target_identity"),
    ("metadata", "keyboard_validation"),
    ("metadata", "foreground_preissue_check"),
    ("metadata", "output_transport_settings"),
    ("metadata", "key_press_release"),
)

REQUIRED_REPORT_FILES = (
    RUN_SUMMARY_JSON,
    RUN_SUMMARY_TXT,
    FAILURE_REPORT_JSON,
    FAILURE_REPORT_TXT,
    DEBUG_TIMELINE_JSON,
)

_OK_OUTCOMES = {"success", "true", "case_a", "case_b", "case_c", "case_1", "case_2", "case_3", "case_4", "case_5", "none_matched", "fallback", "skipped"}
_ATTENTION_OUTCOMES = {"failure", "timeout", "false"}


@dataclass(frozen=True)
class RunReportIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class RunReportCheckReport:
    issues: list[RunReportIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[RunReportIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[RunReportIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(RunReportIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(RunReportIssue("WARN", code, message, str(path)))

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


# _jsonable is shared from debug_surface_summary.to_jsonable to avoid duplicate per-field dumps probes.


def _safe_project_stem(project_path: str | Path | None, mode: str) -> str:
    if not project_path:
        return f"runtime_{mode}"
    stem = Path(str(project_path).replace("\\", "/")).stem
    if stem.endswith(".blueprint_v2"):
        stem = stem[: -len(".blueprint_v2")]
    safe = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in stem)
    return f"{safe}_{mode}"


def _score_values(result: RuntimeRunResult) -> list[float]:
    scores: list[float] = []
    for recognition in result.recognition_results.values():
        try:
            scores.append(float(recognition.get("score", 0.0)))
        except Exception:
            continue
    return scores


def _last_value(values: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not values:
        return {}
    key = next(reversed(values))
    item = dict(values[key])
    item.setdefault("node_id", key)
    return _jsonable(item)


def _coordinate_transforms(result: RuntimeRunResult) -> list[dict[str, Any]]:
    transforms: list[dict[str, Any]] = []
    for node_id, outputs in result.data_outputs.items():
        transform = outputs.get("transform")
        if isinstance(transform, dict):
            item = dict(transform)
            item.setdefault("node_id", node_id)
            item.setdefault("schema_version", item.get("schema_version", "coordinate_transform_v1"))
            transforms.append(_jsonable(item))
            continue
        target = outputs.get("target")
        if isinstance(target, dict):
            metadata = target.get("metadata")
            if isinstance(metadata, dict) and isinstance(metadata.get("coordinate_transform"), dict):
                item = dict(metadata.get("coordinate_transform") or {})
                item.setdefault("node_id", node_id)
                item.setdefault("schema_version", item.get("schema_version", "coordinate_transform_v1"))
                transforms.append(_jsonable(item))
    return transforms



def _headless_template_coordinate_focus(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for seq, (node_id, recognition) in enumerate(result.recognition_results.items()):
        if not isinstance(recognition, dict):
            continue
        metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        guard = recognition.get("headless_template_coordinate_guard", metadata.get("headless_template_coordinate_guard", ""))
        if not guard and not bool(recognition.get("headless_runtime_route", metadata.get("headless_runtime_route", False))):
            continue
        items.append(_jsonable({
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
            "box": recognition.get("headless_box", recognition.get("box", {})),
            "local_center": recognition.get("headless_local_center", metadata.get("local_center", {})),
            "region_offset": recognition.get("region_offset", metadata.get("region_offset", {})),
            "frame_size": recognition.get("frame_size", metadata.get("frame_size", {})),
            "template_size": recognition.get("template_size", metadata.get("template_size", {})),
            "frame_region": recognition.get("frame_region", metadata.get("frame_region", None)),
            "headless_runtime_route": bool(recognition.get("headless_runtime_route", metadata.get("headless_runtime_route", False))),
        }))
    return items



def _runtime_worker_metadata(result: RuntimeRunResult) -> dict[str, Any]:
    metadata = getattr(result, "metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
    state_snapshot = metadata.get("runtime_worker_state_snapshot") if isinstance(metadata.get("runtime_worker_state_snapshot"), dict) else {}
    decision = metadata.get("safe_ui_run_migration_decision") if isinstance(metadata.get("safe_ui_run_migration_decision"), dict) else {}
    return _jsonable({
        "schema_version": "runtime_worker_lifecycle_summary_v0_1",
        "worker_run_lifecycle_trace": metadata.get("worker_run_lifecycle_trace", ""),
        "runtime_worker_thread": bool(metadata.get("runtime_worker_thread", False)),
        "runtime_worker_version": metadata.get("runtime_worker_version", ""),
        "runtime_worker_label": metadata.get("runtime_worker_label", state_snapshot.get("label", "")),
        "runtime_worker_mode": metadata.get("runtime_worker_mode", ""),
        "runtime_worker_source_run_path": metadata.get("runtime_worker_source_run_path", ""),
        "runtime_worker_safe_ui_migration": bool(metadata.get("runtime_worker_safe_ui_migration", False)),
        "runtime_worker_fallback_reason": metadata.get("runtime_worker_fallback_reason", ""),
        "safe_ui_run_migration": metadata.get("safe_ui_run_migration", ""),
        "safe_ui_run_migration_decision": decision,
        "worker_state": state_snapshot,
        "worker_stop_requested": bool(metadata.get("worker_stop_requested", False)),
        "worker_cancel_requested": bool(metadata.get("worker_cancel_requested", False)),
        "worker_pause_requested": bool(metadata.get("worker_pause_requested", False)),
        "gated_headless_template_runtime_routing": metadata.get("gated_headless_template_runtime_routing", ""),
        "headless_template_runtime_route_enabled": bool(metadata.get("headless_template_runtime_route_enabled", False)),
        "headless_template_routing_report": metadata.get("headless_template_routing_report", {}) if isinstance(metadata.get("headless_template_routing_report", {}), dict) else {},
    })


def _capture_provider_metadata_from_audit(audit: dict[str, Any]) -> dict[str, Any]:
    capture = audit.get("capture_provider_audit") if isinstance(audit.get("capture_provider_audit"), dict) else {}
    if not capture:
        return {}
    return _jsonable({
        "schema_version": capture.get("schema_version", "capture_provider_audit_v0_1"),
        "capture_provider_split_contract": capture.get("capture_provider_split_contract", ""),
        "headless_frame_schema": capture.get("headless_frame_schema", ""),
        "headless_template_probe_prototype": capture.get("headless_template_probe_prototype", ""),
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
        "current_capture_path_worker_safe": bool(capture.get("current_capture_path_worker_safe", True)),
        "blocking_nodes": list(capture.get("blocking_nodes", [])) if isinstance(capture.get("blocking_nodes", []), list) else [],
        "headless_candidate_nodes": list(capture.get("headless_candidate_nodes", [])) if isinstance(capture.get("headless_candidate_nodes", []), list) else [],
        "required_current_surfaces": list(capture.get("required_current_surfaces", [])) if isinstance(capture.get("required_current_surfaces", []), list) else [],
        "proposed_headless_providers": list(capture.get("proposed_headless_providers", [])) if isinstance(capture.get("proposed_headless_providers", []), list) else [],
        "vision_node_count": int(capture.get("vision_node_count", 0) or 0),
        "provider_counts": dict(capture.get("provider_counts", {})) if isinstance(capture.get("provider_counts", {}), dict) else {},
        "provider_items": list(capture.get("provider_items", [])) if isinstance(capture.get("provider_items", []), list) else [],
        "gated_headless_template_runtime_routing": capture.get("gated_headless_template_runtime_routing", {}) if isinstance(capture.get("gated_headless_template_runtime_routing", {}), dict) else {},
        "gated_headless_template_runtime_routing_contract": capture.get("gated_headless_template_runtime_routing_contract", ""),
    })


def _runtime_service_requirement_metadata(result: RuntimeRunResult) -> dict[str, Any]:
    metadata = getattr(result, "metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
    audit = metadata.get("runtime_service_requirement_audit")
    if not isinstance(audit, dict):
        audit = metadata.get("worker_eligibility_analysis")
    if not isinstance(audit, dict):
        audit = metadata.get("safe_ui_run_migration_decision")
    if not isinstance(audit, dict):
        audit = {}
    capture_provider = _capture_provider_metadata_from_audit(audit) if audit else {}
    return _jsonable({
        "schema_version": audit.get("schema_version", "runtime_service_requirement_audit_v0_1" if audit else ""),
        "worker_boundary_contract": audit.get("worker_boundary_contract", metadata.get("capture_vision_worker_boundary_contract", "")),
        "worker_eligibility_schema": audit.get("worker_eligibility_schema", "worker_eligibility_analysis_v0_1" if audit else ""),
        "worker_eligible": bool(audit.get("worker_eligible", audit.get("safe", False))) if audit else False,
        "safe_for_worker": bool(audit.get("safe_for_worker", audit.get("safe", False))) if audit else False,
        "fallback_reason": audit.get("fallback_reason", metadata.get("runtime_worker_fallback_reason", "")),
        "unsafe_reasons": list(audit.get("unsafe_reasons", [])) if isinstance(audit.get("unsafe_reasons", []), list) else [],
        "required_services": list(audit.get("required_services", [])) if isinstance(audit.get("required_services", []), list) else [],
        "service_counts": dict(audit.get("service_counts", {})) if isinstance(audit.get("service_counts", {}), dict) else {},
        "blocking_node_count": int(audit.get("blocking_node_count", 0) or 0) if audit else 0,
        "blocking_nodes": list(audit.get("blocking_nodes", [])) if isinstance(audit.get("blocking_nodes", []), list) else [],
        "blocking_node_requirements": list(audit.get("blocking_node_requirements", [])) if isinstance(audit.get("blocking_node_requirements", []), list) else [],
        "node_count": int(audit.get("node_count", 0) or 0) if audit else 0,
        "enabled_node_count": int(audit.get("enabled_node_count", 0) or 0) if audit else 0,
        "input_backend": audit.get("input_backend", ""),
        "source_run_path": audit.get("source_run_path", metadata.get("runtime_worker_source_run_path", "")),
        "policy": audit.get("policy", ""),
        "capture_provider_audit": capture_provider,
        "capture_provider_split_contract": capture_provider.get("capture_provider_split_contract", ""),
        "headless_frame_schema": capture_provider.get("headless_frame_schema", ""),
        "capture_current_worker_safe": bool(capture_provider.get("current_capture_path_worker_safe", True)) if capture_provider else True,
        "capture_provider_blocking_nodes": list(capture_provider.get("blocking_nodes", [])) if isinstance(capture_provider.get("blocking_nodes", []), list) else [],
        "capture_provider_headless_candidate_nodes": list(capture_provider.get("headless_candidate_nodes", [])) if isinstance(capture_provider.get("headless_candidate_nodes", []), list) else [],
        "capture_provider_current_surfaces": list(capture_provider.get("required_current_surfaces", [])) if isinstance(capture_provider.get("required_current_surfaces", []), list) else [],
        "capture_provider_proposed_headless": list(capture_provider.get("proposed_headless_providers", [])) if isinstance(capture_provider.get("proposed_headless_providers", []), list) else [],
        "headless_template_probe_prototype": capture_provider.get("headless_template_probe_prototype", ""),
        "headless_template_probe_candidate_nodes": list(capture_provider.get("headless_template_probe_candidate_nodes", [])) if isinstance(capture_provider.get("headless_template_probe_candidate_nodes", []), list) else [],
        "headless_template_probe_candidate_count": int(capture_provider.get("headless_template_probe_candidate_count", 0) or 0),
        "headless_template_node_adapter_schema": capture_provider.get("headless_template_node_adapter_schema", ""),
        "headless_template_probe_request_schema": capture_provider.get("headless_template_probe_request_schema", ""),
        "template_match_headless_node_adapter": capture_provider.get("template_match_headless_node_adapter", ""),
        "headless_template_request_ready_nodes": list(capture_provider.get("headless_template_request_ready_nodes", [])) if isinstance(capture_provider.get("headless_template_request_ready_nodes", []), list) else [],
        "headless_template_request_ready_count": int(capture_provider.get("headless_template_request_ready_count", 0) or 0),
        "headless_template_blocked_nodes": list(capture_provider.get("headless_template_blocked_nodes", [])) if isinstance(capture_provider.get("headless_template_blocked_nodes", []), list) else [],
        "headless_template_blocked_count": int(capture_provider.get("headless_template_blocked_count", 0) or 0),
        "headless_template_node_adapter": capture_provider.get("headless_template_node_adapter", {}) if isinstance(capture_provider.get("headless_template_node_adapter", {}), dict) else {},
        "gated_headless_template_runtime_routing": audit.get("gated_headless_template_runtime_routing", capture_provider.get("gated_headless_template_runtime_routing", {})) if isinstance(audit.get("gated_headless_template_runtime_routing", capture_provider.get("gated_headless_template_runtime_routing", {})), dict) else {},
        "gated_headless_template_runtime_routing_contract": audit.get("gated_headless_template_runtime_routing_contract", capture_provider.get("gated_headless_template_runtime_routing_contract", "")),
        "headless_template_runtime_route_enabled": bool(audit.get("headless_template_runtime_route_enabled", False)),
        "worker_eligible_via_headless_template": bool(audit.get("worker_eligible_via_headless_template", False)),
    })


def _attention_events(trace: list[RuntimeTraceEvent]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for index, event in enumerate(trace):
        outcome = str(event.outcome or "")
        if outcome in _ATTENTION_OUTCOMES or outcome not in _OK_OUTCOMES:
            items.append(
                {
                    "sequence": index,
                    "node_id": event.node_id,
                    "op": event.op,
                    "outcome": event.outcome,
                    "detail": event.detail,
                }
            )
    return items


def build_debug_timeline(result: RuntimeRunResult, *, project_path: str = "") -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for index, event in enumerate(result.trace):
        data_outputs = result.data_outputs.get(event.node_id, {})
        recognition_result = result.recognition_results.get(event.node_id, {})
        action_target = result.action_targets.get(event.node_id, {})
        input_result = result.input_results.get(event.node_id, {})
        item = {
            "schema_version": "debug_timeline_item_v1",
            "run_id": result.run_id,
            "run_state": result.run_state,
            "sequence": index,
            "node_id": event.node_id,
            "op": event.op,
            "outcome": event.outcome,
            "detail": event.detail,
            "has_recognition_result": bool(recognition_result),
            "has_action_target": bool(action_target),
            "has_input_result": bool(input_result),
            "data_output_keys": sorted(str(k) for k in data_outputs.keys()),
            "recognition_matched": recognition_result.get("matched") if isinstance(recognition_result, dict) else None,
            "recognition_score": recognition_result.get("score") if isinstance(recognition_result, dict) else None,
            "action_target_xy": {"x": action_target.get("x"), "y": action_target.get("y")} if isinstance(action_target, dict) and action_target else None,
            "coordinate_space": (
                action_target.get("coordinate_space")
                if isinstance(action_target, dict) and action_target
                else recognition_result.get("coordinate_space") if isinstance(recognition_result, dict) else None
            ),
            "condition_group_route": (
                data_outputs.get("condition_result", {}).get("route")
                if isinstance(data_outputs.get("condition_result"), dict) else None
            ),
            "condition_group_evaluated_count": (
                len(data_outputs.get("evaluated_conditions", []))
                if isinstance(data_outputs.get("evaluated_conditions"), list) else 0
            ),
            "condition_group_connected_ports": (
                [str(item.get("port", "")) for item in data_outputs.get("case_bindings", []) if isinstance(item, dict) and item.get("connected")]
                if isinstance(data_outputs.get("case_bindings"), list) else []
            ),
            "wait_any_route": (
                data_outputs.get("condition_result", {}).get("route")
                if isinstance(data_outputs.get("condition_result"), dict) and data_outputs.get("condition_result", {}).get("wait_any_debug_surface_v1") else None
            ),
            "wait_any_evaluated_count": (
                len(data_outputs.get("evaluated_conditions", []))
                if isinstance(data_outputs.get("evaluated_conditions"), list) and isinstance(data_outputs.get("condition_result"), dict) and data_outputs.get("condition_result", {}).get("wait_any_debug_surface_v1") else 0
            ),
            "wait_any_connected_ports": (
                [str(item.get("port", "")) for item in data_outputs.get("condition_bindings", []) if isinstance(item, dict) and item.get("connected")]
                if isinstance(data_outputs.get("condition_bindings"), list) else []
            ),
            "current_state": data_outputs.get("current_state") or data_outputs.get("state"),
            "active_scope": data_outputs.get("active_scope") or data_outputs.get("scope"),
            "state_assert": data_outputs.get("state_assert", {}) if isinstance(data_outputs.get("state_assert"), dict) else {},
            "state_transition": data_outputs.get("transition", {}) if isinstance(data_outputs.get("transition"), dict) else {},
        }
        items.append(_jsonable(item))
    cross_document = getattr(result, "subblueprint_cross_document_debug", {})
    if not isinstance(cross_document, dict):
        cross_document = {}
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_kind": "debug_timeline",
        "project_path": project_path,
        "mode": result.mode,
        "count": len(items),
        "items": items,
        "subblueprint_cross_document_debug": _jsonable(cross_document),
        "subblueprint_failure_trace": _jsonable(cross_document.get("failure_trace", [])),
    }



def _controlled_real_input_dispatch_audits(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for node_id, input_result in result.input_results.items():
        if not isinstance(input_result, dict):
            continue
        metadata = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
        audit = input_result.get("controlled_real_input_dispatch_audit")
        if not isinstance(audit, dict):
            audit = metadata.get("controlled_real_input_dispatch_audit")
        if not isinstance(audit, dict):
            continue
        item = dict(audit)
        item.setdefault("node_id", str(node_id))
        items.append(_jsonable(item))
    return items

def build_run_summary(
    result: RuntimeRunResult,
    *,
    project_path: str = "",
    debug_surface_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    recognitions = list(result.recognition_results.values())
    matched_count = sum(1 for item in recognitions if bool(item.get("matched", item.get("hit", False))))
    missed_count = sum(1 for item in recognitions if not bool(item.get("matched", item.get("hit", False))))
    scores = _score_values(result)
    transforms = _coordinate_transforms(result)
    headless_template_coordinates = _headless_template_coordinate_focus(result)
    attention = _attention_events(result.trace)
    surface = debug_surface_summary if debug_surface_summary is not None else build_debug_surface_summary(result, project_path=project_path)
    headless_template_action_targets = surface.get("headless_template_action_target_focus", []) if isinstance(surface.get("headless_template_action_target_focus", []), list) else []
    worker_meta = _runtime_worker_metadata(result)
    service_meta = _runtime_service_requirement_metadata(result)
    controlled_audits = _controlled_real_input_dispatch_audits(result)
    cross_document = getattr(result, "subblueprint_cross_document_debug", {})
    if not isinstance(cross_document, dict):
        cross_document = {}
    controlled_outcome_counts: dict[str, int] = {}
    for audit in controlled_audits:
        outcome = str(audit.get("outcome", "") or "")
        controlled_outcome_counts[outcome] = controlled_outcome_counts.get(outcome, 0) + 1
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_kind": "run_summary",
        "project_path": project_path,
        "mode": result.mode,
        "ok": result.ok,
        "error": result.error,
        "failure_provenance": _jsonable(dict(result.failure_provenance or {})),
        "run_id": result.run_id,
        "run_state": result.run_state,
        "run_started_at": result.run_started_at,
        "run_finished_at": result.run_finished_at,
        "run_elapsed_ms": result.run_elapsed_ms,
        "final_state": result.run_state,
        "controlled_stop": str(result.run_state).lower() in {"timeout", "stopped", "cancelled"},
        "run_control": _jsonable(dict(result.run_control)),
        "control_events": _jsonable(list(result.control_events)),
        "subblueprint_cross_document_debug": _jsonable(cross_document),
        "subblueprint_cross_document_contract": cross_document.get("contract", ""),
        "subblueprint_cross_document_frame_count": int(cross_document.get("frame_count", 0) or 0),
        "subblueprint_cross_document_failure_count": int(cross_document.get("failure_count", 0) or 0),
        "subblueprint_cross_document_max_depth": int(cross_document.get("max_depth", 0) or 0),
        "subblueprint_cross_document_current_context": _jsonable(cross_document.get("current_context", {})),
        "subblueprint_cross_document_deepest_failure": _jsonable(cross_document.get("deepest_failure_target", {})),
        "runtime_worker": worker_meta,
        "runtime_worker_focus": surface.get("runtime_worker_focus", []),
        "last_runtime_worker_focus": surface.get("last_runtime_worker_focus", {}),
        "runtime_worker_thread": bool(worker_meta.get("runtime_worker_thread", False)),
        "runtime_worker_mode": worker_meta.get("runtime_worker_mode", ""),
        "runtime_worker_source_run_path": worker_meta.get("runtime_worker_source_run_path", ""),
        "runtime_worker_safe_ui_migration": bool(worker_meta.get("runtime_worker_safe_ui_migration", False)),
        "runtime_worker_fallback_reason": worker_meta.get("runtime_worker_fallback_reason", ""),
        "worker_run_lifecycle_trace": worker_meta.get("worker_run_lifecycle_trace", ""),
        "runtime_service_requirements": service_meta,
        "runtime_service_requirement_audit": service_meta.get("schema_version", ""),
        "worker_boundary_contract": service_meta.get("worker_boundary_contract", ""),
        "worker_eligible": service_meta.get("worker_eligible", False),
        "worker_eligibility_fallback_reason": service_meta.get("fallback_reason", ""),
        "worker_required_services": service_meta.get("required_services", []),
        "worker_blocking_nodes": service_meta.get("blocking_nodes", []),
        "worker_blocking_node_count": service_meta.get("blocking_node_count", 0),
        "capture_provider_audit": service_meta.get("capture_provider_audit", {}),
        "capture_provider_split_contract": service_meta.get("capture_provider_split_contract", ""),
        "headless_frame_schema": service_meta.get("headless_frame_schema", ""),
        "capture_current_worker_safe": service_meta.get("capture_current_worker_safe", True),
        "capture_provider_blocking_nodes": service_meta.get("capture_provider_blocking_nodes", []),
        "capture_provider_headless_candidate_nodes": service_meta.get("capture_provider_headless_candidate_nodes", []),
        "capture_provider_current_surfaces": service_meta.get("capture_provider_current_surfaces", []),
        "capture_provider_proposed_headless": service_meta.get("capture_provider_proposed_headless", []),
        "headless_template_probe_prototype": service_meta.get("headless_template_probe_prototype", ""),
        "headless_template_probe_candidate_nodes": service_meta.get("headless_template_probe_candidate_nodes", []),
        "headless_template_probe_candidate_count": service_meta.get("headless_template_probe_candidate_count", 0),
        "headless_template_node_adapter_schema": service_meta.get("headless_template_node_adapter_schema", ""),
        "headless_template_probe_request_schema": service_meta.get("headless_template_probe_request_schema", ""),
        "template_match_headless_node_adapter": service_meta.get("template_match_headless_node_adapter", ""),
        "headless_template_request_ready_nodes": service_meta.get("headless_template_request_ready_nodes", []),
        "headless_template_request_ready_count": service_meta.get("headless_template_request_ready_count", 0),
        "headless_template_blocked_nodes": service_meta.get("headless_template_blocked_nodes", []),
        "headless_template_blocked_count": service_meta.get("headless_template_blocked_count", 0),
        "headless_template_node_adapter": service_meta.get("headless_template_node_adapter", {}),
        "gated_headless_template_runtime_routing": service_meta.get("gated_headless_template_runtime_routing", {}),
        "gated_headless_template_runtime_routing_contract": service_meta.get("gated_headless_template_runtime_routing_contract", ""),
        "headless_template_runtime_route_enabled": bool(worker_meta.get("headless_template_runtime_route_enabled", service_meta.get("headless_template_runtime_route_enabled", False))),
        "worker_eligible_via_headless_template": bool(service_meta.get("worker_eligible_via_headless_template", False)),
        "headless_template_coordinate_guard": "headless_template_coordinate_parity_guard_v0_1" if headless_template_coordinates else "",
        "headless_template_coordinate_count": len(headless_template_coordinates),
        "headless_template_coordinate_focus": headless_template_coordinates,
        "last_headless_template_coordinate_focus": headless_template_coordinates[-1] if headless_template_coordinates else {},
        "headless_template_action_target_integration": "headless_template_action_target_dry_run_integration_v0_1" if headless_template_action_targets else "",
        "headless_template_action_target_count": len(headless_template_action_targets),
        "headless_template_action_target_focus": headless_template_action_targets,
        "last_headless_template_action_target_focus": headless_template_action_targets[-1] if headless_template_action_targets else {},
        "entry_node": result.run_budget.get("entry_node", result.visited[0] if result.visited else ""),
        "visited": list(result.visited),
        "visited_count": result.history_retention.get("visited", {}).get("total", len(result.visited)),
        "trace_count": result.history_retention.get("trace", {}).get("total", len(result.trace)),
        "log_count": result.history_retention.get("log_lines", {}).get("total", len(result.log_lines)),
        "history_retention": _jsonable(result.history_retention),
        "run_budget": dict(result.run_budget),
        "goal_feedback_counts": dict(result.goal_feedback_counts),
        "condition_handoff_counts": dict(result.condition_handoff_counts),
        "skill_dispatch_receipt_counts": result.skill_dispatch_receipt_counts,
        "episode_verification_summary": _jsonable(dict(getattr(result, "orchestrator_episode_summary", {}) or {})),
        "last_activity": next((_jsonable(event) for event in reversed(result.trace) if event.op != "run_control"), {}),
        "watcher_trigger_count": result.global_watcher_scheduler.get("trigger_count", 0),
        "recognition_count": len(result.recognition_results),
        "detection_event_count": result.event_bus.get("history_retention", {}).get("total", len(result.detection_events)),
        "event_bus": _jsonable({key: value for key, value in result.event_bus.items() if key != "events"}),
        "state_machine": _jsonable(dict(result.state_machine)),
        "monitor_scope": _jsonable(dict(result.monitor_scope)),
        "current_state": (result.state_machine or {}).get("current_state", "") if isinstance(result.state_machine, dict) else "",
        "active_scope": (result.monitor_scope or {}).get("active_scope", "") if isinstance(result.monitor_scope, dict) else "",
        "state_transition_count": (result.state_machine or {}).get("transition_count", 0) if isinstance(result.state_machine, dict) else 0,
        "state_transitions": _jsonable((result.state_machine or {}).get("transitions", []) if isinstance(result.state_machine, dict) else []),
        "state_transition_path": " -> ".join([str(t.get("to_state", "")) for t in ((result.state_machine or {}).get("transitions", []) if isinstance(result.state_machine, dict) else []) if isinstance(t, dict) and t.get("to_state")]),
        "state_assert_focus": surface.get("state_assert_focus", []),
        "last_state_assert_focus": surface.get("last_state_assert_focus", {}),
        "state_assert_count": int((surface.get("counts", {}) if isinstance(surface.get("counts"), dict) else {}).get("state_assert", 0) or 0),
        "recognition_matched_count": matched_count,
        "recognition_missed_count": missed_count,
        "action_target_count": len(result.action_targets),
        "input_result_count": len(result.input_results),
        "coordinate_transform_count": len(transforms),
        "controlled_real_input_dispatch_audit_contract": "controlled_real_input_dispatch_audit_abort_failure_contract_v0_1" if controlled_audits else "",
        "controlled_real_input_dispatch_audit_count": len(controlled_audits),
        "controlled_real_input_dispatch_audits": controlled_audits,
        "controlled_real_input_dispatch_outcome_counts": controlled_outcome_counts,
        "controlled_real_input_real_dispatch_success_count": controlled_outcome_counts.get("real_dispatch_succeeded", 0),
        "controlled_real_input_dispatch_failure_count": controlled_outcome_counts.get("dispatch_failed", 0) + controlled_outcome_counts.get("foreground_activation_failed", 0),
        "controlled_real_input_abort_count": controlled_outcome_counts.get("aborted_before_dispatch", 0),
        "controlled_real_input_rejection_count": controlled_outcome_counts.get("authorization_rejected", 0),
        "last_controlled_real_input_dispatch_audit": controlled_audits[-1] if controlled_audits else {},
        "highest_score": max(scores) if scores else None,
        "lowest_score": min(scores) if scores else None,
        "last_recognition_result": _last_value(result.recognition_results),
        "last_action_target": _last_value(result.action_targets),
        "last_coordinate_transform": transforms[-1] if transforms else {},
        "attention_event_count": len(attention),
        "attention_events": attention,
        "debug_surface_counts": surface.get("counts", {}),
        "condition_group_count": int((surface.get("counts", {}) if isinstance(surface.get("counts"), dict) else {}).get("condition_group", 0) or 0),
        "last_condition_group_focus": surface.get("last_condition_group_focus", {}),
        "condition_group_focus": surface.get("condition_group_focus", []),
        "wait_any_count": int((surface.get("counts", {}) if isinstance(surface.get("counts"), dict) else {}).get("wait_any", 0) or 0),
        "last_wait_any_focus": surface.get("last_wait_any_focus", {}),
        "wait_any_focus": surface.get("wait_any_focus", []),
        "last_recognition_focus": surface.get("last_recognition_focus", {}),
        "last_target_focus": surface.get("last_target_focus", {}),
        "last_input_focus": surface.get("last_input_focus", {}),
        "variable_store": _jsonable(dict(result.variable_store)),
        "timer_names": sorted(str(k) for k in result.timer_store.keys()),
    }


def _suggestions(result: RuntimeRunResult, summary: dict[str, Any]) -> list[str]:
    suggestions: list[str] = []
    if not result.ok:
        failure_phase = str((result.failure_provenance or {}).get("phase", "") or "")
        if failure_phase == "terminal_finalization":
            suggestions.append("运行节点均已完成；请检查 canonical product terminal finalizer 的结构化回执与服务诊断。")
        else:
            suggestions.append("检查失败节点的输入端口、上游 data/resource 绑定和 failure 边。")
        if any(getattr(event, "op", "") == "state_assert" and getattr(event, "outcome", "") == "failure" for event in result.trace):
            suggestions.append("state.assert 失败时请确认 failure 出口是否连接到恢复/日志节点；未连接会让整次运行失败。")
    if int(summary.get("recognition_missed_count") or 0) > 0:
        suggestions.extend(
            [
                "检查模板/颜色点是否适配当前分辨率与 UI 状态。",
                "检查 source_region / coordinate_space 是否和截图来源一致。",
                "必要时降低 threshold 或扩大识别区域后再测试。",
            ]
        )
    if int(summary.get("action_target_count") or 0) == 0 and int(summary.get("input_result_count") or 0) > 0:
        suggestions.append("输入动作存在但没有 ActionTarget；确认动作节点是否仍在使用显式坐标或缺少目标转换节点。")
    if int(summary.get("coordinate_transform_count") or 0) > 0:
        suggestions.append("如出现点歪，优先核对 coordinate_transforms.json / debug_timeline.json 中的 from_space、to_space 和 offset。")
    if int(summary.get("headless_template_action_target_count") or 0) > 0:
        suggestions.append("Headless TemplateMatch 已进入 ActionTarget dry-run 链路；请核对 headless_template_action_target_focus 中的 recognition/target/input 坐标是否一致。")
    if summary.get("runtime_worker_fallback_reason"):
        suggestions.append("本次主运行回退同步 UI 路径；可在 run_summary / debug_surface_summary 的 Runtime Worker focus 中查看 fallback reason。")
    if summary.get("worker_eligibility_fallback_reason"):
        suggestions.append("Worker eligibility 被服务需求阻止；请查看 runtime_service_requirements / Worker Eligibility focus 的 blocking nodes 与 required services。")
    if summary.get("capture_provider_blocking_nodes"):
        suggestions.append("当前截图路径仍依赖 Qt/QPixmap；请查看 Capture Provider / Headless Frame 合同里的 provider 和 proposed headless provider。")
    if int(summary.get("controlled_real_input_dispatch_failure_count", 0) or 0) > 0:
        last_audit = summary.get("last_controlled_real_input_dispatch_audit", {}) if isinstance(summary.get("last_controlled_real_input_dispatch_audit"), dict) else {}
        if last_audit.get("outcome") == "foreground_activation_failed":
            suggestions.append("受控真实点击在前台激活阶段停止；请确认绑定窗口未最小化、可被 SetForegroundWindow 激活，并查看 activation_result。")
        else:
            suggestions.append("受控真实点击派发失败；请查看 controlled_real_input_dispatch_audit 的 terminal_reason、error 与预算消耗记录。")
    if int(summary.get("controlled_real_input_abort_count", 0) or 0) > 0:
        suggestions.append("受控真实点击在派发前被停止/取消请求中止；未发送真实输入，可查看 RunControl 与 dispatch audit。")
    if summary.get("headless_template_probe_candidate_nodes"):
        suggestions.append("TemplateMatch 已被标记为 headless probe prototype candidate；下一步可用 headless-template-probe 自检验证纯 FrameSnapshot 匹配链路。")
    if summary.get("headless_template_request_ready_nodes"):
        suggestions.append("TemplateMatch 已生成 headless probe request；后续可在 gated routing 阶段把满足条件的节点接入 Worker。")
    if not suggestions:
        suggestions.append("本次运行未发现结构化失败；后续可继续核对业务层结果是否符合预期。")
    return suggestions


def build_failure_report(result: RuntimeRunResult, *, project_path: str = "", summary: dict[str, Any] | None = None) -> dict[str, Any]:
    summary = dict(summary or build_run_summary(result, project_path=project_path))
    cross_document = getattr(result, "subblueprint_cross_document_debug", {})
    if not isinstance(cross_document, dict):
        cross_document = {}
    attention = list(summary.get("attention_events", [])) if isinstance(summary.get("attention_events"), list) else []
    failure_node = ""
    failure_reason = ""
    failure_provenance = (
        dict(result.failure_provenance)
        if isinstance(result.failure_provenance, dict)
        else {}
    )
    if not result.ok:
        explicit_node = str(failure_provenance.get("node_id", "") or "")
        failure_phase = str(failure_provenance.get("phase", "") or "")
        if explicit_node:
            failure_node = explicit_node
        elif failure_phase == "terminal_finalization":
            failure_node = ""
        else:
            failure_node = result.visited[-1] if result.visited else ""
        failure_reason = result.error
    elif attention:
        first = attention[0]
        failure_node = str(first.get("node_id", ""))
        failure_reason = f"attention outcome={first.get('outcome')} detail={first.get('detail', '')}".strip()
    before_failure = list(result.visited[-5:]) if result.visited else []
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_kind": "failure_report",
        "project_path": project_path,
        "mode": result.mode,
        "ok": result.ok,
        "has_runtime_failure": not result.ok,
        "has_attention_events": bool(attention),
        "failure_node": failure_node,
        "failure_reason": failure_reason,
        "error": result.error,
        "failure_provenance": _jsonable(failure_provenance),
        "subblueprint_cross_document_debug": _jsonable(cross_document),
        "subblueprint_failure_trace": _jsonable(cross_document.get("failure_trace", [])),
        "subblueprint_deepest_failure_target": _jsonable(cross_document.get("deepest_failure_target", {})),
        "run_id": result.run_id,
        "run_state": result.run_state,
        "final_state": result.run_state,
        "controlled_stop": str(result.run_state).lower() in {"timeout", "stopped", "cancelled"},
        "run_control": _jsonable(dict(result.run_control)),
        "control_events": _jsonable(list(result.control_events)),
        "runtime_worker": summary.get("runtime_worker", {}),
        "runtime_worker_thread": summary.get("runtime_worker_thread", False),
        "runtime_worker_mode": summary.get("runtime_worker_mode", ""),
        "runtime_worker_fallback_reason": summary.get("runtime_worker_fallback_reason", ""),
        "runtime_service_requirements": summary.get("runtime_service_requirements", {}),
        "worker_boundary_contract": summary.get("worker_boundary_contract", ""),
        "worker_eligible": summary.get("worker_eligible", False),
        "worker_eligibility_fallback_reason": summary.get("worker_eligibility_fallback_reason", ""),
        "worker_required_services": summary.get("worker_required_services", []),
        "worker_blocking_nodes": summary.get("worker_blocking_nodes", []),
        "capture_provider_audit": summary.get("capture_provider_audit", {}),
        "capture_provider_split_contract": summary.get("capture_provider_split_contract", ""),
        "headless_frame_schema": summary.get("headless_frame_schema", ""),
        "capture_current_worker_safe": summary.get("capture_current_worker_safe", True),
        "capture_provider_blocking_nodes": summary.get("capture_provider_blocking_nodes", []),
        "capture_provider_headless_candidate_nodes": summary.get("capture_provider_headless_candidate_nodes", []),
        "template_match_headless_node_adapter": summary.get("template_match_headless_node_adapter", ""),
        "headless_template_probe_request_schema": summary.get("headless_template_probe_request_schema", ""),
        "headless_template_request_ready_nodes": summary.get("headless_template_request_ready_nodes", []),
        "headless_template_blocked_nodes": summary.get("headless_template_blocked_nodes", []),
        "visited_before_failure": before_failure,
        "attention_events": attention,
        "last_recognition_result": summary.get("last_recognition_result", {}),
        "last_action_target": summary.get("last_action_target", {}),
        "last_coordinate_transform": summary.get("last_coordinate_transform", {}),
        "detection_event_count": summary.get("detection_event_count", 0),
        "event_bus": summary.get("event_bus", {}),
        "state_machine": summary.get("state_machine", {}),
        "monitor_scope": summary.get("monitor_scope", {}),
        "current_state": summary.get("current_state", ""),
        "active_scope": summary.get("active_scope", ""),
        "state_assert_focus": summary.get("state_assert_focus", []),
        "last_state_assert_focus": summary.get("last_state_assert_focus", {}),
        "suggestions": _suggestions(result, summary),
    }


def render_run_summary_text(summary: dict[str, Any]) -> str:
    terminal_reason = str(summary.get("terminal_reason") or "")
    terminal_reason_label = str(summary.get("terminal_reason_label") or "")
    run_budget = summary.get("run_budget") if isinstance(summary.get("run_budget"), dict) else {}
    budget_mode = str(run_budget.get("mode") or "finite")
    budget_desc = (
        f"mode=continuous total_step_limit=unbounded max_steps_between_waits={run_budget.get('max_steps_between_waits', '-')}"
        if budget_mode == "continuous"
        else f"mode=finite total_step_limit={run_budget.get('total_step_limit', run_budget.get('max_steps', '-'))}"
    )
    lines = [
        "Automation Studio Run Summary v2",
        "=================================",
        f"Project: {summary.get('project_path', '')}",
        f"Mode: {summary.get('mode', '')}",
        f"OK: {summary.get('ok')}",
        f"Entry: {summary.get('entry_node', '')}",
        f"Visited: {summary.get('visited_count')} nodes",
        f"Recent path: {' -> '.join(str(x) for x in summary.get('visited', [])[-32:])}",
        f"Run budget: {budget_desc}",
        f"Effect: {summary.get('effect_state', '-')}  Input released: {summary.get('terminal_input_release_confirmed', '-')}",
        f"Terminal reason: {terminal_reason_label or terminal_reason or summary.get('error') or summary.get('run_state') or '-'}",
        f"Admitted condition handoffs: {summary.get('condition_handoff_counts') or 'UNKNOWN'}",
        f"Skill dispatch receipts by status: {summary.get('skill_dispatch_receipt_counts') or 'UNKNOWN'}",
        (
            "Local episodes: "
            f"total={(summary.get('episode_verification_summary') or {}).get('total_episodes', 0)} "
            f"verified={(summary.get('episode_verification_summary') or {}).get('verified_count', 0)} "
            f"rejected={(summary.get('episode_verification_summary') or {}).get('rejected_count', 0)} "
            f"unknown={(summary.get('episode_verification_summary') or {}).get('unknown_count', 0)} "
            f"learnable={(summary.get('episode_verification_summary') or {}).get('learnable_eligible_count', 0)} "
            f"committed={(summary.get('episode_verification_summary') or {}).get('committed_count', 0)} "
            f"commit_failed={(summary.get('episode_verification_summary') or {}).get('commit_failed_count', 0)}"
        ),
        f"Evidence: {summary.get('evidence_ref') or '-'}",
        "",
        "RunControl:",
        f"  run_id={summary.get('run_id', '')} state={summary.get('run_state', '')} final_state={summary.get('final_state', '')} elapsed_ms={summary.get('run_elapsed_ms', 0)}",
        f"  controlled_stop={summary.get('controlled_stop', False)} events={len(summary.get('control_events', []) if isinstance(summary.get('control_events'), list) else [])} timeout_ms={(summary.get('run_control', {}) if isinstance(summary.get('run_control'), dict) else {}).get('run_timeout_ms', 0)} ticks={(summary.get('run_control', {}) if isinstance(summary.get('run_control'), dict) else {}).get('tick_index', 0)}",
        "",
        "Runtime Worker:",
        f"  worker={summary.get('runtime_worker_thread')} mode={summary.get('runtime_worker_mode') or '-'} source={summary.get('runtime_worker_source_run_path') or '-'} safe_migration={summary.get('runtime_worker_safe_ui_migration')} fallback={summary.get('runtime_worker_fallback_reason') or '-'} lifecycle={summary.get('worker_run_lifecycle_trace') or '-'}",
        "",
        "Worker Eligibility:",
        f"  eligible={summary.get('worker_eligible')} boundary={summary.get('worker_boundary_contract') or '-'} fallback={summary.get('worker_eligibility_fallback_reason') or '-'}",
        f"  required_services={','.join(str(x) for x in summary.get('worker_required_services', []) or []) or '-'} blocking_nodes={','.join(str(x) for x in summary.get('worker_blocking_nodes', []) or []) or '-'}",
        "",
        "Capture Provider / Headless Frame:",
        f"  contract={summary.get('capture_provider_split_contract') or '-'} headless_frame={summary.get('headless_frame_schema') or '-'} current_worker_safe={summary.get('capture_current_worker_safe')}",
        f"  current_surfaces={','.join(str(x) for x in summary.get('capture_provider_current_surfaces', []) or []) or '-'} blocking_nodes={','.join(str(x) for x in summary.get('capture_provider_blocking_nodes', []) or []) or '-'}",
        f"  proposed_headless={','.join(str(x) for x in summary.get('capture_provider_proposed_headless', []) or []) or '-'} candidate_nodes={','.join(str(x) for x in summary.get('capture_provider_headless_candidate_nodes', []) or []) or '-'}",
        f"  headless_template_probe={summary.get('headless_template_probe_prototype') or '-'} candidate_nodes={','.join(str(x) for x in summary.get('headless_template_probe_candidate_nodes', []) or []) or '-'}",
        f"  headless_node_adapter={summary.get('template_match_headless_node_adapter') or '-'} request_schema={summary.get('headless_template_probe_request_schema') or '-'} ready={','.join(str(x) for x in summary.get('headless_template_request_ready_nodes', []) or []) or '-'} blocked={','.join(str(x) for x in summary.get('headless_template_blocked_nodes', []) or []) or '-'}",
        f"  gated_headless_runtime={summary.get('gated_headless_template_runtime_routing_contract') or '-'} enabled={summary.get('headless_template_runtime_route_enabled')} route_nodes={','.join(str(x) for x in ((summary.get('gated_headless_template_runtime_routing', {}) if isinstance(summary.get('gated_headless_template_runtime_routing'), dict) else {}).get('route_nodes', []) or [])) or '-'} fallback={(summary.get('gated_headless_template_runtime_routing', {}) if isinstance(summary.get('gated_headless_template_runtime_routing'), dict) else {}).get('fallback_reason', '') or '-'}",
        "",
        "SubBlueprint Cross-document Debug:",
        f"  contract={summary.get('subblueprint_cross_document_contract') or '-'} frames={summary.get('subblueprint_cross_document_frame_count', 0)} failures={summary.get('subblueprint_cross_document_failure_count', 0)} max_depth={summary.get('subblueprint_cross_document_max_depth', 0)}",
        f"  current={summary.get('subblueprint_cross_document_current_context', {})} deepest_failure={summary.get('subblueprint_cross_document_deepest_failure', {})}",
        "",
        "Headless Template Coordinate:",
        f"  guard={summary.get('headless_template_coordinate_guard') or '-'} count={summary.get('headless_template_coordinate_count', 0)}",
    ]
    for item in summary.get("headless_template_coordinate_focus", [])[:6]:
        if isinstance(item, dict):
            center = item.get("center") if isinstance(item.get("center"), dict) else {}
            offset = item.get("region_offset") if isinstance(item.get("region_offset"), dict) else {}
            frame_size = item.get("frame_size") if isinstance(item.get("frame_size"), dict) else {}
            template_size = item.get("template_size") if isinstance(item.get("template_size"), dict) else {}
            lines.append(
                f"  - node={item.get('node_id')} provider={item.get('provider') or '-'} center=({center.get('x')},{center.get('y')}) space={item.get('coordinate_space')} offset=({offset.get('x')},{offset.get('y')}) frame={frame_size.get('width','-')}x{frame_size.get('height','-')} template={template_size.get('width','-')}x{template_size.get('height','-')} contract={item.get('coordinate_contract') or '-'}"
            )
    lines.extend(["", "Headless Template ActionTarget:", f"  integration={summary.get('headless_template_action_target_integration') or '-'} count={summary.get('headless_template_action_target_count', 0)}"])
    for item in summary.get("headless_template_action_target_focus", [])[:6]:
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
    lines.extend([
        "",
        "Recognition:",
        f"  count={summary.get('recognition_count')} matched={summary.get('recognition_matched_count')} missed={summary.get('recognition_missed_count')}",
        f"  score_high={summary.get('highest_score')} score_low={summary.get('lowest_score')}",
        "",
        "Targets / Input:",
        f"  action_targets={summary.get('action_target_count')} input_results={summary.get('input_result_count')} transforms={summary.get('coordinate_transform_count')}",
        "",
        "Controlled Real-input Dispatch Audit:",
        f"  contract={summary.get('controlled_real_input_dispatch_audit_contract') or '-'} count={summary.get('controlled_real_input_dispatch_audit_count', 0)} outcomes={summary.get('controlled_real_input_dispatch_outcome_counts', {})}",
        f"  success={summary.get('controlled_real_input_real_dispatch_success_count', 0)} failures={summary.get('controlled_real_input_dispatch_failure_count', 0)} aborts={summary.get('controlled_real_input_abort_count', 0)} rejected={summary.get('controlled_real_input_rejection_count', 0)}",
        "",
        "Attention:",
        f"  attention_events={summary.get('attention_event_count')}",
        "",
        "EventBus:",
        f"  detection_events={summary.get('detection_event_count', 0)} active={(summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('active_event_count', 0)} expired={(summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('expired_event_count', 0)} matched={(summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('matched_event_count', 0)}",
        f"  consumer_candidates={((summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('consumer_guard', {}) if isinstance((summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('consumer_guard', {}), dict) else {}).get('candidate_count', 0)} rejected={((summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('consumer_guard', {}) if isinstance((summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('consumer_guard', {}), dict) else {}).get('rejected_count', 0)} latest={((summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('consumer_guard', {}) if isinstance((summary.get('event_bus', {}) if isinstance(summary.get('event_bus'), dict) else {}).get('consumer_guard', {}), dict) else {}).get('latest_candidate_event_id', '') or '-'}",
        "",
        "StateMachine / MonitorScope:",
        f"  current_state={summary.get('current_state', '') or '-'} active_scope={summary.get('active_scope', '') or '-'} transitions={summary.get('state_transition_count', 0)} asserts={summary.get('state_assert_count', 0)}",
        f"  scopes={((summary.get('monitor_scope', {}) if isinstance(summary.get('monitor_scope'), dict) else {}).get('scope_count', 0))} path={summary.get('state_transition_path') or '-'}",
        "",
        "Debug Surface Focus:",
        f"  counts={summary.get('debug_surface_counts', {})}",
    ])
    for audit in summary.get("controlled_real_input_dispatch_audits", [])[:6]:
        if isinstance(audit, dict):
            xy = audit.get("resolved_xy") if isinstance(audit.get("resolved_xy"), dict) else {}
            lines.append(
                f"  controlled_input node={audit.get('node_id') or '-'} route={audit.get('route_kind') or '-'} outcome={audit.get('outcome') or '-'} reason={audit.get('terminal_reason') or '-'} budget={audit.get('dispatch_count_before', 0)}->{audit.get('dispatch_count_after', 0)} real={audit.get('real_input_dispatched')} xy=({xy.get('x')},{xy.get('y')})"
            )
    last_group = summary.get("last_condition_group_focus", {}) if isinstance(summary.get("last_condition_group_focus"), dict) else {}
    if last_group:
        connected = ",".join(str(x) for x in last_group.get("connected_case_bool_ports", []) if x) or "-"
        lines.append(
            f"  last_condition_group={last_group.get('node_id')} route={last_group.get('route')} matched={last_group.get('matched')} case={last_group.get('matched_case')} checked={last_group.get('evaluated_case_count')} connected={connected} unbound_skipped={last_group.get('unbound_skipped_count')}"
        )
    for group in summary.get("condition_group_focus", [])[:4]:
        if not isinstance(group, dict):
            continue
        lines.append(
            f"  condition_group={group.get('node_id')} route={group.get('route')} checked={group.get('evaluated_case_count')} matched_case={group.get('matched_case')}"
        )
        for case in group.get("evaluated_conditions", [])[:5]:
            if isinstance(case, dict):
                lines.append(
                    f"    · {case.get('case')} matched={case.get('matched')} source={case.get('source')} ready={case.get('ready')} detail={case.get('detail', '')}"
                )
    last_wait = summary.get("last_wait_any_focus", {}) if isinstance(summary.get("last_wait_any_focus"), dict) else {}
    if last_wait:
        connected = ",".join(str(x) for x in last_wait.get("connected_condition_bool_ports", []) if x) or "-"
        lines.append(
            f"  last_wait_any={last_wait.get('node_id')} route={last_wait.get('route')} matched={last_wait.get('matched')} condition={last_wait.get('matched_condition')} attempts={last_wait.get('attempts')} checked={last_wait.get('evaluated_condition_count')} connected={connected} unbound_skipped={last_wait.get('unbound_skipped_count')}"
        )
    for wait in summary.get("wait_any_focus", [])[:4]:
        if not isinstance(wait, dict):
            continue
        lines.append(
            f"  wait_any={wait.get('node_id')} route={wait.get('route')} attempts={wait.get('attempts')} checked={wait.get('evaluated_condition_count')} matched_condition={wait.get('matched_condition')}"
        )
        for cond in wait.get("evaluated_conditions", [])[:5]:
            if isinstance(cond, dict):
                lines.append(
                    f"    · {cond.get('condition', cond.get('case'))} attempt={cond.get('attempt')} matched={cond.get('matched')} source={cond.get('source')} ready={cond.get('ready')} detail={cond.get('detail', '')}"
                )
    last_assert = summary.get("last_state_assert_focus", {}) if isinstance(summary.get("last_state_assert_focus"), dict) else {}
    if last_assert:
        lines.append(
            f"  last_state_assert={last_assert.get('node_id')} expected={last_assert.get('expected_state') or '<any>'} current={last_assert.get('current_state')} scope={last_assert.get('active_scope')} matched={last_assert.get('matched')} outcome={last_assert.get('outcome')}"
        )
    for transition in summary.get("state_transitions", [])[:8]:
        if isinstance(transition, dict):
            lines.append(f"  state_transition {transition.get('from_state')} -> {transition.get('to_state')} scope={transition.get('scope')} node={transition.get('node_id')}")
    last_rec = summary.get("last_recognition_focus", {}) if isinstance(summary.get("last_recognition_focus"), dict) else {}
    if last_rec:
        lines.append(f"  last_recognition={last_rec.get('node_id')} matched={last_rec.get('matched')} score={last_rec.get('score')} matched_template={last_rec.get('matched_template', '')} candidates={last_rec.get('candidate_count', 0)}")
    last_target = summary.get("last_target_focus", {}) if isinstance(summary.get("last_target_focus"), dict) else {}
    if last_target:
        final = last_target.get("final_target", {}) if isinstance(last_target.get("final_target"), dict) else {}
        lines.append(f"  last_target={last_target.get('node_id')} source={last_target.get('source_kind')} final=({final.get('x')},{final.get('y')}) space={last_target.get('coordinate_space')}")
    last_input = summary.get("last_input_focus", {}) if isinstance(summary.get("last_input_focus"), dict) else {}
    if last_input:
        lines.append(f"  last_input={last_input.get('node_id')} action={last_input.get('action')} target=({last_input.get('x')},{last_input.get('y')})")
    for event in summary.get("attention_events", [])[:8]:
        if isinstance(event, dict):
            lines.append(f"  - {event.get('node_id')} op={event.get('op')} outcome={event.get('outcome')} {event.get('detail', '')}")
    if summary.get("error"):
        lines.extend(["", f"Error: {summary.get('error')}"])
    return "\n".join(lines).rstrip() + "\n"


def render_failure_report_text(report: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Failure Report v2",
        "===================================",
        f"Project: {report.get('project_path', '')}",
        f"Mode: {report.get('mode', '')}",
        f"Runtime OK: {report.get('ok')}",
        f"Has runtime failure: {report.get('has_runtime_failure')}",
        f"Has attention events: {report.get('has_attention_events')}",
        f"Failure/attention node: {report.get('failure_node', '')}",
        f"Reason: {report.get('failure_reason', '')}",
        f"Recent path: {' -> '.join(str(x) for x in report.get('visited_before_failure', []))}",
        f"State: current={report.get('current_state', '') or '-'} active_scope={report.get('active_scope', '') or '-'}",
        "",
        "State assert:",
    ]
    last_assert = report.get("last_state_assert_focus", {}) if isinstance(report.get("last_state_assert_focus"), dict) else {}
    if last_assert:
        lines.append(f"  - node={last_assert.get('node_id')} expected={last_assert.get('expected_state') or '<any>'} current={last_assert.get('current_state')} scope={last_assert.get('active_scope')} matched={last_assert.get('matched')} outcome={last_assert.get('outcome')}")
    else:
        lines.append("  - none")
    lines.extend([
        "",
        "Suggestions:",
    ])
    for suggestion in report.get("suggestions", []):
        lines.append(f"  - {suggestion}")
    return "\n".join(lines).rstrip() + "\n"


def build_run_report_payloads(
    result: RuntimeRunResult,
    *,
    project_path: str = "",
    debug_surface_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    summary = build_run_summary(
        result,
        project_path=project_path,
        debug_surface_summary=debug_surface_summary,
    )
    failure = build_failure_report(result, project_path=project_path, summary=summary)
    timeline = build_debug_timeline(result, project_path=project_path)
    return {
        RUN_SUMMARY_JSON: summary,
        RUN_SUMMARY_TXT: render_run_summary_text(summary),
        FAILURE_REPORT_JSON: failure,
        FAILURE_REPORT_TXT: render_failure_report_text(failure),
        DEBUG_TIMELINE_JSON: timeline,
    }


def _share_detection_metadata(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if len(events) < 2:
        return events, []
    # Only detach the paths that the archival representation can remove.
    archived = []
    owners = []
    for event in events:
        entry = dict(event)
        payload = dict(entry["payload"])
        metadata = payload.get("metadata")
        if isinstance(metadata, dict):
            payload["metadata"] = metadata = dict(metadata)
        entry["payload"] = payload
        archived.append(entry)
        owners.append({"payload": payload, "metadata": metadata if isinstance(metadata, dict) else {}})

    table = []
    for scope, key in _DETECTION_FIELDS_TO_SHARE:
        equal_values = {}
        for index, owner in enumerate(owners):
            value = owner[scope].get(key)
            if isinstance(value, dict) and value:
                encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                group = equal_values.setdefault(encoded, {"scope": scope, "key": key, "value": value, "events": []})
                group["events"].append(index)
        for group in equal_values.values():
            if len(group["events"]) > 1:
                for index in group["events"]:
                    del owners[index][scope][key]
                table.append(group)
    return (archived, table) if table else (events, [])


def share_supervised_receipt_metadata(
    service_diagnostics: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Detach provably identical static/session-constant receipt dicts for compact lossless archival."""
    diagnostics = dict(service_diagnostics or {})
    supervised = diagnostics.get("supervised_desktop_io")
    if not isinstance(supervised, dict):
        return diagnostics, []
    receipts = supervised.get("receipts")
    if not isinstance(receipts, list) or len(receipts) < 2:
        return diagnostics, []

    archived_receipts: list[Any] = []
    owners: list[dict[str, dict[str, Any]]] = []
    for item in receipts:
        if not isinstance(item, dict) or not isinstance(item.get("input_result"), dict):
            archived_receipts.append(item)
            owners.append({})
            continue
        entry = dict(item)
        input_result = dict(entry["input_result"])
        metadata = input_result.get("metadata")
        if isinstance(metadata, dict):
            input_result["metadata"] = metadata = dict(metadata)
        entry["input_result"] = input_result
        archived_receipts.append(entry)
        owners.append({
            "input_result": input_result,
            "metadata": metadata if isinstance(metadata, dict) else {},
        })

    table: list[dict[str, Any]] = []
    for scope, key in _SUPERVISED_RECEIPT_FIELDS_TO_SHARE:
        equal_values: dict[str, dict[str, Any]] = {}
        for index, owner in enumerate(owners):
            scope_map = owner.get(scope)
            if not isinstance(scope_map, dict):
                continue
            value = scope_map.get(key)
            if isinstance(value, dict) and value:
                encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                group = equal_values.setdefault(
                    encoded,
                    {"scope": scope, "key": key, "value": value, "receipts": []},
                )
                group["receipts"].append(index)
        for group in equal_values.values():
            if len(group["receipts"]) > 1:
                for index in group["receipts"]:
                    del owners[index][scope][key]
                table.append(group)
    if not table:
        return diagnostics, []
    archived_supervised = dict(supervised)
    archived_supervised["receipts"] = archived_receipts
    diagnostics["supervised_desktop_io"] = archived_supervised
    return diagnostics, table


def expand_supervised_receipt_metadata(
    service_diagnostics: dict[str, Any] | None,
    shared_table: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Losslessly restore shared static/session-constant receipt dicts inline."""
    diagnostics = service_diagnostics if isinstance(service_diagnostics, dict) else {}
    if not shared_table:
        return diagnostics
    supervised = diagnostics.get("supervised_desktop_io")
    if not isinstance(supervised, dict):
        return diagnostics
    receipts = supervised.get("receipts")
    if not isinstance(receipts, list):
        return diagnostics
    for group in shared_table:
        scope = group["scope"]
        key = group["key"]
        value = group["value"]
        for index in group["receipts"]:
            input_result = receipts[index]["input_result"]
            owner = input_result if scope == "input_result" else input_result["metadata"]
            owner[key] = value
    return diagnostics


def share_inflight_terminal_history_metadata(
    inflight_task: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
    """Losslessly deduplicate identical cancellation task_result copies and static receipt dicts in inflight_task.terminal_history."""
    if not isinstance(inflight_task, dict):
        return inflight_task, [], False
    history = inflight_task.get("terminal_history")
    if not isinstance(history, list) or not history:
        return inflight_task, [], False

    archived_history: list[Any] = []
    owners: list[tuple[int, int, dict[str, dict[str, Any]]]] = []
    deduped_refs = False
    for entry_idx, item in enumerate(history):
        if not isinstance(item, dict):
            archived_history.append(item)
            continue
        entry = dict(item)
        task_result = entry.get("task_result")
        cancel_receipt = entry.get("cancellation_receipt")
        if (
            isinstance(cancel_receipt, dict)
            and isinstance(task_result, dict)
            and cancel_receipt.get("task_result") == task_result
        ):
            cancel_copy = dict(cancel_receipt)
            del cancel_copy["task_result"]
            cancel_copy["task_result_ref"] = f"#/result/inflight_task/terminal_history/{entry_idx}/task_result"
            entry["cancellation_receipt"] = cancel_copy
            deduped_refs = True
        if isinstance(task_result, dict):
            ctrl = task_result.get("controller_result")
            receipts = ctrl.get("input_receipts") if isinstance(ctrl, dict) else None
            if isinstance(receipts, list) and receipts:
                task_copy = dict(task_result)
                ctrl_copy = dict(ctrl)
                receipts_copy: list[Any] = []
                for rec_idx, rec in enumerate(receipts):
                    if not isinstance(rec, dict) or not isinstance(rec.get("input_result"), dict):
                        receipts_copy.append(rec)
                        continue
                    rec_copy = dict(rec)
                    ir_copy = dict(rec_copy["input_result"])
                    meta = ir_copy.get("metadata")
                    if isinstance(meta, dict):
                        ir_copy["metadata"] = meta = dict(meta)
                    rec_copy["input_result"] = ir_copy
                    receipts_copy.append(rec_copy)
                    owners.append(
                        (
                            entry_idx,
                            rec_idx,
                            {
                                "input_result": ir_copy,
                                "metadata": meta if isinstance(meta, dict) else {},
                            },
                        )
                    )
                ctrl_copy["input_receipts"] = receipts_copy
                task_copy["controller_result"] = ctrl_copy
                entry["task_result"] = task_copy
        archived_history.append(entry)

    table: list[dict[str, Any]] = []
    if len(owners) >= 2:
        for scope, key in _SUPERVISED_RECEIPT_FIELDS_TO_SHARE:
            equal_values: dict[str, dict[str, Any]] = {}
            for pos, (entry_idx, rec_idx, owner) in enumerate(owners):
                scope_map = owner.get(scope)
                if not isinstance(scope_map, dict):
                    continue
                value = scope_map.get(key)
                if isinstance(value, dict) and value:
                    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                    group = equal_values.setdefault(
                        encoded,
                        {"scope": scope, "key": key, "value": value, "locations": [], "_positions": []},
                    )
                    group["locations"].append([entry_idx, rec_idx])
                    group["_positions"].append(pos)
            for group in equal_values.values():
                positions = group.pop("_positions")
                if len(positions) > 1:
                    for pos in positions:
                        del owners[pos][2][scope][key]
                    table.append(group)

    if not table and not deduped_refs:
        return inflight_task, [], False
    archived_inflight = dict(inflight_task)
    archived_inflight["terminal_history"] = archived_history
    return archived_inflight, table, deduped_refs


def expand_inflight_terminal_history_metadata(
    inflight_task: dict[str, Any] | None,
    shared_table: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Losslessly restore shared static receipt dicts and deduplicated cancellation task_result copies."""
    if not isinstance(inflight_task, dict):
        return inflight_task
    history = inflight_task.get("terminal_history")
    if not isinstance(history, list):
        return inflight_task
    for group in shared_table or ():
        scope = group["scope"]
        key = group["key"]
        value = group["value"]
        for entry_idx, rec_idx in group["locations"]:
            input_result = history[entry_idx]["task_result"]["controller_result"]["input_receipts"][rec_idx]["input_result"]
            owner = input_result if scope == "input_result" else input_result["metadata"]
            owner[key] = value
    for entry_idx, item in enumerate(history):
        if not isinstance(item, dict):
            continue
        cancel_receipt = item.get("cancellation_receipt")
        expected_ref = f"#/result/inflight_task/terminal_history/{entry_idx}/task_result"
        if isinstance(cancel_receipt, dict) and cancel_receipt.get("task_result_ref") == expected_ref:
            del cancel_receipt["task_result_ref"]
            cancel_receipt["task_result"] = item["task_result"]
    return inflight_task


def _result_archive_projection(result: RuntimeRunResult | None) -> tuple[str, dict[str, Any] | None, list[dict[str, Any]]]:
    schema = "canonical_run_evidence_v0_1"
    if result is None:
        return schema, None, []
    # json encodes the detached projection directly. Deep-copying every
    # nested recognition and receipt via asdict used to precede encoding.
    payload = _evidence_dataclass_fields(result)
    if result.detection_events and result.event_bus.get("events") == result.detection_events:
        payload["event_bus"] = {key: value for key, value in result.event_bus.items() if key != "events"}
        payload["event_bus"]["events_ref"] = "#/result/detection_events"
        schema = "canonical_run_evidence_v0_2"
    payload["detection_events"], table = _share_detection_metadata(result.detection_events)
    return ("canonical_run_evidence_v0_3" if table else schema), payload, table


def _evidence_dataclass_fields(value: Any) -> dict[str, Any]:
    return {item.name: getattr(value, item.name) for item in fields(value)}


def resolve_canonical_run_evidence_path(run_dir_or_file: str | Path) -> Path:
    path = Path(run_dir_or_file)
    if path.is_dir():
        compressed = path / CANONICAL_RUN_EVIDENCE_JSON_GZ
        return compressed if compressed.is_file() else path / CANONICAL_RUN_EVIDENCE_JSON
    if path.suffix == ".json" and not path.exists():
        compressed = path.with_suffix(".json.gz")
        if compressed.is_file():
            return compressed
    return path


def read_canonical_run_evidence(
    path: str | Path, *, max_bytes: int | None = None, expand_shared: bool = True,
) -> dict[str, Any]:
    """Read legacy and compact archives as an expanded, read-only snapshot.

    Shared fields address zero-based positions in the retained detection or
    supervised receipt arrays. The original run sequence and all dynamic
    execution fields remain inline.
    """
    path = resolve_canonical_run_evidence_path(path)
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno()) if max_bytes is not None else None
        compressed = path.suffix == ".gz" or stream.peek(2).startswith(b"\x1f\x8b")
        if compressed:
            try:
                with gzip.GzipFile(fileobj=stream) as decoded:
                    raw = decoded.read(-1 if max_bytes is None else max_bytes + 1)
            except (EOFError, zlib.error) as exc:
                raise ValueError("CANONICAL_EVIDENCE_GZIP_INVALID") from exc
        else:
            raw = stream.read(-1 if max_bytes is None else max_bytes + 1)
    if before is not None:
        after = path.stat()
        if len(raw) > max_bytes:
            raise ValueError("CANONICAL_EVIDENCE_READ_BOUND")
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("CANONICAL_EVIDENCE_CHANGED_DURING_READ")
    archive = json.loads(raw.decode("utf-8"))
    if not isinstance(archive, dict):
        raise ValueError("CANONICAL_EVIDENCE_NOT_OBJECT")
    if not expand_shared:
        return archive
    if "shared_supervised_receipt_metadata" in archive:
        expand_supervised_receipt_metadata(
            archive.get("service_diagnostics"),
            archive.pop("shared_supervised_receipt_metadata"),
        )
    result = archive.get("result")
    if result is None:
        return archive
    if "shared_detection_metadata" in archive:
        for group in archive.pop("shared_detection_metadata"):
            for index in group["events"]:
                payload = result["detection_events"][index]["payload"]
                owner = payload if group["scope"] == "payload" else payload["metadata"]
                owner[group["key"]] = group["value"]
    expand_inflight_terminal_history_metadata(
        result.get("inflight_task"),
        archive.pop("shared_inflight_receipt_metadata", None),
    )
    bus = result["event_bus"]
    if bus.get("events_ref") == "#/result/detection_events":
        del bus["events_ref"]
        bus["events"] = result["detection_events"]
    return archive


def summarize_canonical_run_record(
    receipt: Mapping[str, Any], result: Mapping[str, Any], *, finished_at: str = "", lifecycle_state: str = "",
) -> dict[str, Any]:
    """Project terminal display facts from either the live owner or an archive."""
    settings = dict(receipt.get("execution_settings") or ())
    verification = dict(receipt.get("semantic_verification") or ())
    cleanup = dict(receipt.get("terminal_cleanup_receipt") or ())
    failure = dict(receipt.get("failure_provenance") or ())
    source = receipt.get("source_blueprint_path", "")
    return {
        "run_id": receipt["run_id"],
        "ok": receipt.get("ok"),
        "blueprint_key": sha256(os.path.normcase(source).encode()).hexdigest() if source else "",
        "project_name": receipt.get("project_name", ""),
        "source_blueprint_path": receipt.get("source_blueprint_path", ""),
        "source_blueprint_sha256": receipt.get("source_blueprint_sha256", ""),
        "resume_dependency_sha256": settings.get("resume_dependency_sha256", ""),
        "resumed_from_run_id": settings.get("resumed_from_run_id", ""),
        "verified_round_offset": settings.get("verified_round_offset", 0),
        "execution_scope": settings.get("execution_scope", ""),
        "run_state": receipt.get("run_state") or lifecycle_state,
        "effect_state": verification.get("state", "UNVERIFIED"),
        "task_progress": dict(receipt.get("task_progress") or ()),
        "visual_aim": dict(receipt.get("visual_aim") or ()),
        "real_input": settings.get("real_input") is True,
        "dry_run": settings.get("dry_run") is True,
        "cleanup_complete": cleanup.get("cleanup_complete"),
        "terminal_input_release_confirmed": cleanup.get("terminal_input_release_confirmed"),
        "finished_at": result.get("run_finished_at") or finished_at,
        "elapsed_ms": result.get("run_elapsed_ms"),
        "recognition_health": result.get("recognition_health") or {},
        "terminal_reason": bounded_failure_summary_text(receipt.get("terminal_reason")),
        "error": bounded_failure_summary_text(receipt.get("error")),
        "failure_provenance": {
            key: bounded_failure_summary_text(failure[key])
            for key in ("node_id", "node_op", "kind", "phase", "source_port", "reason", "node_error_code", "node_detail",
                        "cause_node_id", "cause_node_op", "cause_node_detail")
            if key in failure
        },
    }


def duration_group(row):
    return (row.get("blueprint_key"), row.get("source_blueprint_sha256"),
            (row.get("task_progress") or {}).get("target_rounds", 1))


def completed_run_durations(rows):
    groups = {}
    for row in rows:
        progress = row.get("task_progress") or {}
        if (row.get("blueprint_key") and row["real_input"] and not row["dry_run"]
                and row["run_state"].lower() == "completed" and row.get("ok") is True
                and row.get("effect_state") != "REJECTED"
                and row["finished_at"] and row["elapsed_ms"] is not None
                and row.get("cleanup_complete") is not False and row.get("terminal_input_release_confirmed") is not False
                and progress.get("completed_rounds", 1) == progress.get("target_rounds", 1)):
            groups.setdefault(duration_group(row), []).append(row["elapsed_ms"])
    return groups


def estimate_from_history(progress, times):
    if (progress.get("overall_verdict") == "running" and len(times) >= 2
            and progress.get("elapsed_ms") is not None):
        average = round(sum(times) / len(times))
        if average > progress["elapsed_ms"]:
            return dict(progress, estimated_remaining_ms=average - progress["elapsed_ms"])
    return progress


def _summary_fingerprint(path: Path) -> list:
    stat = path.stat()
    return [path.name, stat.st_size, stat.st_mtime_ns, stat.st_ino]


def _summary_checksum(payload):
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _write_summary_cache(path, evidence):
    from automation_studio.run_health_summary import public_task_progress, summarize_canonical_run
    from automation_studio.runtime_plan.recognition_flight_recorder import public_recognition_health

    receipt, result = evidence["receipt"], evidence["result"] or {}
    row = summarize_canonical_run_record(
        receipt, result, finished_at=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
    )
    row["source_blueprint_path"] = PureWindowsPath(row["source_blueprint_path"]).name
    row["project_name"] = bounded_failure_summary_text(row["project_name"])
    row["task_progress"] = public_task_progress(row["task_progress"])
    health = public_recognition_health(row["recognition_health"])
    for index, ref in evidence.get("recognition_snapshots", {}).items():
        health["anomalies"][int(index)]["snapshot"] = ref
    row["recognition_health"] = health
    visits = result.get("visited") or [event.node_id for event in result.get("trace", ())]
    row["node_visits"] = dict(Counter(map(bounded_failure_summary_text, visits)).most_common(12))
    row["health_summary"] = summarize_canonical_run(receipt, result)
    payload = {"version": 1, "archive": _summary_fingerprint(path), "summary": row}
    payload["checksum"] = _summary_checksum(payload)
    path.with_name(CANONICAL_RUN_SUMMARY_JSON).write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8",
    )


def cached_canonical_run_summary(path: Path) -> dict[str, Any] | None:
    """Display cache only. Revision checks, repair and resume use the archive."""
    try:
        with path.with_name(CANONICAL_RUN_SUMMARY_JSON).open("rb") as stream:
            payload = json.loads(stream.read(512 * 1024))
        if not isinstance(payload, dict) or payload.get("version") != 1:
            return None
        checksum = payload.pop("checksum", None)
        if payload.get("archive") != _summary_fingerprint(path) or checksum != _summary_checksum(payload):
            return None
        row = payload["summary"]
        if row["run_id"] == path.parent.name:
            return dict(row, evidence_dir=str(path.parent))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def read_canonical_run_summary(path: Path, *, max_bytes: int | None = None) -> dict[str, Any]:
    """Project the same terminal record for single-run lookup and the history list."""
    path = resolve_canonical_run_evidence_path(path)
    archive = read_canonical_run_evidence(path, expand_shared=False, max_bytes=max_bytes)
    receipt = archive.get("receipt")
    result = archive.get("result") or {}
    run_id = path.parent.name
    if (archive.get("schema") not in {f"canonical_run_evidence_v0_{version}" for version in range(1, 5)}
            or not isinstance(receipt, dict) or not isinstance(result, dict)
            or archive.get("run_id") != run_id or receipt.get("run_id") != run_id
            or (result and result.get("run_id") != run_id)):
        raise ValueError("CANONICAL_EVIDENCE_RUN_IDENTITY_INVALID")
    summary = summarize_canonical_run_record(
        receipt, result, finished_at=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
    )
    if snapshots := archive.get("recognition_snapshots"):
        health = summary["recognition_health"]
        summary["recognition_health"] = {
            **health, "anomalies": [
                dict(sample, snapshot=snapshots[str(index)]) if str(index) in snapshots else sample
                for index, sample in enumerate(health["anomalies"])
            ],
        }
    return dict(summary, evidence_dir=str(path.parent))


def remaining_verified_work(row):
    """Only complete causal rounds may cross the boundary between Runs."""
    progress = row.get("task_progress") or {}
    verified = progress.get("verified_rounds", 0)
    total = progress.get("target_rounds", 0)
    if (row.get("resume_dependency_sha256") and row.get("real_input") and not row.get("dry_run")
            and row.get("ok") is False and row.get("cleanup_complete") is True
            and row.get("terminal_input_release_confirmed") is True
            and progress.get("overall_verdict") in {"partial", "interrupted"}
            and verified == progress.get("completed_rounds") and 0 < verified < total):
        return total - verified
    return 0


def read_resume_plan(run_id):
    """Re-read the authoritative receipt, never the list cache or an old input lease."""
    from automation_studio.learned_capability_dependency_closure import (
        build_learned_capability_dependency_closure, dependency_closure_sha256,
    )
    from automation_studio.run_storage_settings import resolve_canonical_run_output_dir

    root = (resolve_canonical_run_output_dir() / "canonical_runs").resolve()
    directory = (root / run_id).resolve()
    if directory.parent != root or directory.name != run_id:
        raise ValueError("无效的续做记录")
    row = read_canonical_run_summary(directory)
    remaining = remaining_verified_work(row)
    if not remaining:
        raise ValueError("缺少已验证的完整轮次或终态清理证明，无法续做")
    path = Path(row["source_blueprint_path"]).resolve()
    closure = build_learned_capability_dependency_closure(path)
    if (row["source_blueprint_sha256"] != closure["root_blueprint_sha256"]
            or row["resume_dependency_sha256"] != dependency_closure_sha256(closure)):
        raise ValueError("源蓝图或依赖已变更，不能续做")
    progress = row["task_progress"]
    stage = next((s["label"] for s in reversed(progress["stages"])
                  if s["execution_state"] in {"failed", "interrupted"}), "")
    return {"run_id": run_id, "path": path, "closure": closure, "scope": row["execution_scope"],
            "verified": progress["verified_rounds"], "target": progress["target_rounds"],
            "offset": row["verified_round_offset"] + progress["verified_rounds"], "remaining": remaining,
            "stage": stage or row["failure_provenance"].get("node_id", ""),
            "reason": row["failure_provenance"].get("node_detail") or row["error"] or row["terminal_reason"]}


def read_recent_canonical_run_summaries(output_dir: Path, *, limit: int = 30) -> list[dict[str, Any]]:
    """Read recent official evidence files without expanding or changing any archived facts."""
    root = output_dir / "canonical_runs"
    directories = {path.parent for name in (CANONICAL_RUN_EVIDENCE_JSON, CANONICAL_RUN_EVIDENCE_JSON_GZ)
                   for path in root.glob(f"*/{name}")}
    paths = []
    for directory in directories:
        path = resolve_canonical_run_evidence_path(directory)
        try:
            paths.append((path.stat().st_mtime, path))
        except FileNotFoundError:
            continue
    rows = []
    for _, path in sorted(paths, reverse=True):
        if len(rows) >= limit:
            break
        try:
            rows.append(cached_canonical_run_summary(path) or read_canonical_run_summary(path))
        except (OSError, ValueError, TypeError):
            continue
    return rows


def read_run_battle_report(path: str | Path) -> dict[str, Any]:
    path = resolve_canonical_run_evidence_path(path)
    return project_run_battle_report(read_canonical_run_evidence(path), evidence_path=path)


def recognition_anomaly_line(sample: Mapping[str, Any]) -> str:
    label = {"near_miss": "近失", "miss": "未命中", "ambiguous": "多候选歧义"}[sample["kind"]]
    return (f"{sample['node_id']} · 第 {sample['step_index']} 步{label} · "
            f"得分 {sample['score']:.2f}（阈值 {sample['threshold']:.2f}）")


def recognition_health_lines(health: Mapping[str, Any]) -> list[str]:
    nodes = health.get("node_stats") or {}
    if not nodes:
        return []
    lines = ["识别健康与边缘告警"]
    for node_id, stats in nodes.items():
        alert = "⚠ " if stats["miss_count"] or stats["near_miss_count"] else ""
        lines.append(
            f"{alert}{node_id} · 命中 {stats['hit_count']} 次 · 未命中 {stats['miss_count']} 次 · "
            f"均值 {stats['avg_score']:.2f} · 最低 {stats['min_score']:.2f}"
            f"（第 {stats['worst_step_index']} 步，最近阈值 {stats['threshold']:.2f}） · 近失 {stats['near_miss_count']} 次"
        )
    return lines


def read_run_battle_detail(path: str | Path, run_id: str, reference: str) -> str:
    path = resolve_canonical_run_evidence_path(path)
    archive = read_canonical_run_evidence(path)
    if archive["run_id"] != run_id or archive["receipt"]["run_id"] != run_id:
        raise ValueError("选中的 Run 与证据文件不一致")
    value = archive
    for part in reference.removeprefix("#/").split("/"):
        value = value[int(part)] if isinstance(value, list) else value[part]
    if reference.startswith("#/battle_trace/entries/"):
        event = project_battle_event(value, reference, run_id)
        facts = {key: event[key] for key in (
            "node_id", "watcher_id", "frame_id", "before_frame_id", "after_frame_id", "action_id", "dispatch_id", "receipt_id",
            "effect_state", "release_confirmed",
        ) if event[key] not in (None, "")}
        value = {"关键事实": facts, "原始事件": value}
    rendered = json.dumps(value, ensure_ascii=False, indent=2)
    if len(rendered) > 24000:
        rendered = rendered[:24000] + "\n… 完整内容见原始证据"
    return f"Run {run_id}\n{path}{reference}\n\n{rendered}"


def _publish_gzip(path: Path, write, *, verify=None) -> None:
    with NamedTemporaryFile(dir=path.parent, suffix=".gz", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            with gzip.GzipFile(filename="", fileobj=stream, mode="wb", compresslevel=6) as archive:
                write(archive)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            if verify is not None:
                verify(temporary)
            os.replace(temporary, path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


def compress_existing_canonical_evidence(canonical_runs_dir: str | Path) -> dict[str, int]:
    """Transcode the selected directory's archives and verify before removing originals."""
    root = Path(canonical_runs_dir).resolve()
    stats = dict(converted_count=0, skipped_count=0, failed_count=0, bytes_before=0, bytes_after=0)
    for source in root.glob(f"*/{CANONICAL_RUN_EVIDENCE_JSON}"):
        target = source.with_suffix(".json.gz")
        if not source.is_file() or source.is_symlink() or source.parent.resolve() != source.parent or target.exists():
            stats["skipped_count"] += 1
            continue
        try:
            size = source.stat().st_size

            def write(archive):
                with source.open("rb") as original:
                    shutil.copyfileobj(original, archive)

            def verify(temporary):
                if read_canonical_run_evidence(temporary) != read_canonical_run_evidence(source):
                    raise ValueError("CANONICAL_EVIDENCE_COMPRESSION_MISMATCH")

            _publish_gzip(target, write, verify=verify)
            compressed_size = target.stat().st_size
            source.unlink()
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            stats["failed_count"] += 1
            continue
        stats["converted_count"] += 1
        stats["bytes_before"] += size
        stats["bytes_after"] += compressed_size
    return stats


def write_run_reports(
    result: RuntimeRunResult | None,
    *,
    project_path: str = "",
    output_dir: str | Path = DEFAULT_REPORT_DIR,
    canonical_outcome: CanonicalApplicationRunOutcome | None = None,
    debug_surface_summary: dict[str, Any] | None = None,
    include_project_mirror: bool = True,
    preloaded_into: dict[str, Any] | None = None,
    compress_evidence: bool = False,
) -> dict[str, Path]:
    """Write latest summaries and retain supplied original Canonical facts by Run ID."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    if canonical_outcome is not None:
        evidence_schema, archived_result, shared_metadata = _result_archive_projection(canonical_outcome.result)
        evidence_dir = output_dir / "canonical_runs" / canonical_outcome.run_id
        shared_inflight_metadata: list[dict[str, Any]] = []
        inflight_deduped = False
        if isinstance(archived_result, dict) and isinstance(archived_result.get("inflight_task"), dict):
            archived_inflight, shared_inflight_metadata, inflight_deduped = share_inflight_terminal_history_metadata(
                archived_result["inflight_task"]
            )
            if shared_inflight_metadata or inflight_deduped:
                archived_result = dict(archived_result)
                archived_result["inflight_task"] = archived_inflight
        archived_diagnostics, shared_receipt_metadata = share_supervised_receipt_metadata(
            dict(canonical_outcome.service_diagnostics)
        )
        if shared_receipt_metadata or shared_inflight_metadata or inflight_deduped:
            evidence_schema = "canonical_run_evidence_v0_4"
        evidence = {
            "schema": evidence_schema,
            "run_id": canonical_outcome.run_id,
            "receipt": canonical_outcome.receipt.to_dict(),
            "result": archived_result,
            "service_diagnostics": archived_diagnostics,
            "runtime_events": list(canonical_outcome.runtime_events),
            "battle_trace": battle_trace_for_archive(canonical_outcome.view_model.run_trace),
        }
        if shared_metadata:
            evidence["shared_detection_metadata"] = shared_metadata
        if shared_receipt_metadata:
            evidence["shared_supervised_receipt_metadata"] = shared_receipt_metadata
        if shared_inflight_metadata:
            evidence["shared_inflight_receipt_metadata"] = shared_inflight_metadata
        evidence_dir.mkdir(parents=True, exist_ok=True)
        if canonical_outcome.result is not None and any(canonical_outcome.result.recognition_snapshot_jpegs):
            snapshots = {}
            for index, jpeg in enumerate(canonical_outcome.result.recognition_snapshot_jpegs):
                if not jpeg:
                    continue
                ref = f"flight_recorder/{index:02d}.jpg"
                snapshot_path = evidence_dir / ref
                try:
                    snapshot_path.parent.mkdir(exist_ok=True)
                    snapshot_path.write_bytes(jpeg)
                except OSError:  # Optional image evidence must not prevent the canonical evidence write.
                    continue
                snapshots[str(index)] = ref
            if snapshots:
                evidence["recognition_snapshots"] = snapshots
        path = evidence_dir / (CANONICAL_RUN_EVIDENCE_JSON_GZ if compress_evidence else CANONICAL_RUN_EVIDENCE_JSON)
        # Large authoritative traces need no presentation indentation. Compact
        # encoding keeps every fact while avoiding Python's per-token pretty
        # encoder on the Workbench completion thread.
        encoded_evidence = json.dumps(evidence, ensure_ascii=False, default=_evidence_dataclass_fields) + "\n"
        if compress_evidence:
            _publish_gzip(path, lambda archive: archive.write(encoded_evidence.encode("utf-8")))
        else:
            path.write_text(encoded_evidence, encoding="utf-8")
        written[CANONICAL_RUN_EVIDENCE_JSON] = path
        try:
            _write_summary_cache(path, evidence)
        except OSError:
            pass  # The archive remains readable when there is no room for the optional cache.
        if preloaded_into is not None:
            preloaded_into[BATTLE_REPORT_VIEW] = project_run_battle_report(evidence, evidence_path=path)

    if result is not None:
        payloads = build_run_report_payloads(
            result,
            project_path=project_path,
            debug_surface_summary=debug_surface_summary,
        )
        if canonical_outcome is not None:
            from automation_studio.run_battle_report import (
                extract_budget_termination_detail,
                format_terminal_reason,
            )
            receipt = canonical_outcome.receipt
            summary = payloads[RUN_SUMMARY_JSON]
            budget_termination = extract_budget_termination_detail(
                {"variable_store": dict(result.variable_store)},
                receipt.terminal_reason,
            )
            summary.update({
                "terminal_reason": receipt.terminal_reason,
                "terminal_reason_label": format_terminal_reason(receipt.terminal_reason),
                "budget_termination": budget_termination,
                "terminal_input_release_confirmed": receipt.terminal_cleanup_receipt.get("terminal_input_release_confirmed"),
                "effect_state": receipt.semantic_verification.get("state"),
                "episode_verification_summary": dict(receipt.episode_verification_summary or {}),
                "evidence_ref": f"canonical_runs/{receipt.run_id}/{written[CANONICAL_RUN_EVIDENCE_JSON].name}",
            })
            payloads[RUN_SUMMARY_TXT] = render_run_summary_text(summary)
        if preloaded_into is not None:
            preloaded_into.update(payloads)
        encoded = {filename: (json.dumps(payload, ensure_ascii=False) + "\n"
            if filename.endswith(".json") else str(payload)) for filename, payload in payloads.items()}
        for filename, body in encoded.items():
            path = output_dir / filename
            path.write_text(body, encoding="utf-8")
            written[filename] = path

        if include_project_mirror:
            run_dir = output_dir / "run_reports" / _safe_project_stem(project_path, result.mode)
            run_dir.mkdir(parents=True, exist_ok=True)
            for filename, body in encoded.items():
                path = run_dir / filename
                path.write_text(body, encoding="utf-8")
                written[f"run_reports/{run_dir.name}/{filename}"] = path
    return written


def _load_json(path: Path, report: RunReportCheckReport) -> dict[str, Any] | None:
    if not path.exists():
        report.error("RUN_REPORT_FILE_MISSING", f"required report missing: {path.name}", path)
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        report.error("RUN_REPORT_JSON_INVALID", f"failed to parse JSON: {exc}", path)
        return None
    if not isinstance(value, dict):
        report.error("RUN_REPORT_SHAPE_INVALID", "report root must be an object", path)
        return None
    return value


def check_run_reports(root: str | Path = ".", report_dir: str | Path = DEFAULT_REPORT_DIR) -> RunReportCheckReport:
    root = Path(root)
    report_path = Path(report_dir)
    if not report_path.is_absolute():
        report_path = root / report_path
    report = RunReportCheckReport()

    for filename in REQUIRED_REPORT_FILES:
        path = report_path / filename
        if not path.exists():
            report.error("RUN_REPORT_FILE_MISSING", f"required report missing: {filename}", path)
        elif filename.endswith(".txt") and not path.read_text(encoding="utf-8").strip():
            report.error("RUN_REPORT_TEXT_EMPTY", f"text report is empty: {filename}", path)

    summary = _load_json(report_path / RUN_SUMMARY_JSON, report)
    failure = _load_json(report_path / FAILURE_REPORT_JSON, report)
    timeline = _load_json(report_path / DEBUG_TIMELINE_JSON, report)

    for filename, payload in ((RUN_SUMMARY_JSON, summary), (FAILURE_REPORT_JSON, failure), (DEBUG_TIMELINE_JSON, timeline)):
        if payload is None:
            continue
        if payload.get("schema_version") != REPORT_SCHEMA_VERSION:
            report.error("RUN_REPORT_SCHEMA_MISMATCH", f"expected schema_version={REPORT_SCHEMA_VERSION!r}", report_path / filename)
        if not payload.get("report_kind"):
            report.error("RUN_REPORT_KIND_MISSING", "report_kind is required", report_path / filename)

    if summary is not None:
        for key in ("ok", "visited", "visited_count", "trace_count", "recognition_count", "action_target_count", "attention_events", "debug_surface_counts", "condition_group_count", "last_condition_group_focus", "wait_any_count", "last_wait_any_focus", "last_recognition_focus", "last_target_focus", "run_id", "run_state", "run_control", "control_events", "runtime_worker", "runtime_worker_thread", "runtime_worker_mode", "worker_run_lifecycle_trace", "runtime_service_requirements", "worker_boundary_contract", "worker_eligible", "capture_provider_audit", "capture_provider_split_contract", "headless_frame_schema", "capture_current_worker_safe", "template_match_headless_node_adapter", "headless_template_probe_request_schema", "headless_template_coordinate_guard", "headless_template_coordinate_focus", "headless_template_action_target_focus", "state_machine", "monitor_scope", "current_state", "active_scope"):
            if key not in summary:
                report.error("RUN_SUMMARY_FIELD_MISSING", f"run_summary missing {key!r}", report_path / RUN_SUMMARY_JSON)
        if int(summary.get("visited_count", 0) or 0) <= 0:
            report.error("RUN_SUMMARY_VISITED_EMPTY", "run_summary must include at least one visited node", report_path / RUN_SUMMARY_JSON)

    if failure is not None:
        for key in ("has_runtime_failure", "has_attention_events", "failure_node", "suggestions", "visited_before_failure", "run_id", "run_state", "run_control"):
            if key not in failure:
                report.error("FAILURE_REPORT_FIELD_MISSING", f"failure_report missing {key!r}", report_path / FAILURE_REPORT_JSON)
        if not isinstance(failure.get("suggestions"), list) or not failure.get("suggestions"):
            report.error("FAILURE_REPORT_SUGGESTIONS_EMPTY", "failure_report must include at least one suggestion", report_path / FAILURE_REPORT_JSON)

    if timeline is not None:
        items = timeline.get("items")
        if not isinstance(items, list):
            report.error("DEBUG_TIMELINE_ITEMS_INVALID", "debug_timeline items must be a list", report_path / DEBUG_TIMELINE_JSON)
        elif not items:
            report.error("DEBUG_TIMELINE_EMPTY", "debug_timeline must contain at least one item", report_path / DEBUG_TIMELINE_JSON)
        else:
            for idx, item in enumerate(items):
                if not isinstance(item, dict):
                    report.error("DEBUG_TIMELINE_ITEM_INVALID", f"timeline item #{idx} is not an object", report_path / DEBUG_TIMELINE_JSON)
                    continue
                for key in ("sequence", "node_id", "op", "outcome", "has_recognition_result", "has_action_target", "data_output_keys"):
                    if key not in item:
                        report.error("DEBUG_TIMELINE_FIELD_MISSING", f"timeline item #{idx} missing {key!r}", report_path / DEBUG_TIMELINE_JSON)
    return report


def print_run_report(root: str | Path = ".", *, check: bool = False, report_dir: str | Path = DEFAULT_REPORT_DIR, print_text: bool = False) -> int:
    report_path = Path(report_dir)
    if not report_path.is_absolute():
        report_path = Path(root) / report_path
    print("Run Report / Failure Report v2")
    print("==============================")
    print(f"report_dir={report_path}")
    print("Required files:")
    for filename in REQUIRED_REPORT_FILES:
        print(f"  - {filename}")
    if print_text:
        for filename in (RUN_SUMMARY_TXT, FAILURE_REPORT_TXT):
            path = report_path / filename
            print()
            print(f"--- {filename} ---")
            if path.exists():
                print(path.read_text(encoding="utf-8"), end="")
            else:
                print(f"[MISSING] {path}")
    if not check:
        return 0

    check_report = check_run_reports(root=root, report_dir=report_dir)
    for issue in check_report.issues:
        print(issue.format())
    if check_report.ok:
        print(f"[OK] run report passed: {check_report.summary_line()}")
        return 0
    print(f"[ERROR] run report failed: {check_report.summary_line()}")
    return 1
