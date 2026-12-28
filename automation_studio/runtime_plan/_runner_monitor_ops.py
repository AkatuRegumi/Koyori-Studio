"""Watcher consumption and detection-bus monitor nodes."""
from __future__ import annotations

import time
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Callable


from ._runner_probes import _scope_gate_for_runtime_node
from ._runner_state import RuntimeTraceEvent, _NodeOutcome, _RunnerContext, _StepResult, _Stop
from ._runner_values import _as_bool, _binding_list_for_port, _resolve_bound_value, _utc_timestamp_ms
from .detection_bus_monitor_wait_event_ack import evaluate_wait_event_guarded_ack_eligibility
from .detection_bus_monitor_wait_event_dynamic_query import (
    DYNAMIC_WAIT_QUERY_CONTRACT,
    query_and_claim_wait_event_candidate,
    release_wait_event_claim,
)
from .detection_bus_monitor_wait_event_projection import (
    build_wait_event_result_projection,
    compare_wait_event_projection_to_legacy_watcher_result,
)
from .models import RuntimeInputBinding, RuntimeNode, RuntimePlan


def _watcher_name_from_recognition(recognition: dict[str, Any]) -> str:
    value = recognition.get("watcher_name")
    if value:
        return str(value)
    metadata = recognition.get("metadata")
    if isinstance(metadata, dict):
        for key in ("watcher_name", "source_watcher_name"):
            if metadata.get(key):
                return str(metadata.get(key))
        nested = metadata.get("recognition")
        if isinstance(nested, dict):
            return _watcher_name_from_recognition(nested)
    return ""


def _parse_event_timestamp_ms(value: Any) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        # Accept both epoch seconds and epoch milliseconds.
        return numeric if numeric > 10_000_000_000 else numeric * 1000.0
    text = str(value or "").strip()
    if not text:
        return None
    try:
        numeric = float(text)
        return numeric if numeric > 10_000_000_000 else numeric * 1000.0
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() * 1000.0
    except Exception:
        return None


def _event_freshness_gate(recognition: dict[str, Any], *, max_age_ms: int) -> dict[str, Any]:
    max_age = max(0, int(max_age_ms or 0))
    created_at = recognition.get("created_at", recognition.get("timestamp", recognition.get("timestamp_ms", "")))
    created_ms = _parse_event_timestamp_ms(created_at)
    now_ms = datetime.now(timezone.utc).timestamp() * 1000.0
    age_ms = None if created_ms is None else max(0, int(now_ms - created_ms))
    stale = bool(max_age > 0 and age_ms is not None and age_ms > max_age)
    return {
        "schema_version": "event_freshness_gate_v0_1",
        "created_at": str(created_at or ""),
        "age_ms": age_ms,
        "max_age_ms": max_age,
        "accepted": not stale,
        "is_stale": stale,
        "rejection_reason": "event_stale_or_expired" if stale else "",
    }


def _apply_event_freshness_gate_to_recognition(recognition: dict[str, Any], gate: dict[str, Any]) -> dict[str, Any]:
    recognition["event_freshness_gate"] = dict(gate)
    recognition["event_freshness_gate_accepted"] = bool(gate.get("accepted", True))
    recognition["event_freshness_gate_rejection_reason"] = str(gate.get("rejection_reason", "") or "")
    metadata = recognition.setdefault("metadata", {})
    if isinstance(metadata, dict):
        metadata["event_freshness_gate_v1"] = dict(gate)
    if not bool(gate.get("accepted", True)):
        recognition["matched"] = False
        recognition["hit"] = False
    return recognition


def _watcher_event_rejection_reason(recognition: dict[str, Any]) -> str:
    if bool(recognition.get("event_freshness_gate_accepted", True)) is False:
        return str(recognition.get("event_freshness_gate_rejection_reason", "") or "event_stale_or_expired")
    if bool(recognition.get("monitor_scope_gate_accepted", True)) is False:
        return str(recognition.get("monitor_scope_gate_rejection_reason", "") or "scope_mismatch")
    if bool(recognition.get("scope_gate_accepted", True)) is False:
        return str(recognition.get("scope_gate_rejection_reason", "") or "scope_mismatch")
    metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    for key in ("event_freshness_gate_v1", "monitor_scope_gate_v1", "scope_gate_v1"):
        gate = metadata.get(key) if isinstance(metadata, dict) else None
        if isinstance(gate, dict) and bool(gate.get("accepted", True)) is False:
            return str(gate.get("rejection_reason", "") or ("event_stale_or_expired" if key == "event_freshness_gate_v1" else "scope_mismatch"))
    return ""


def _watcher_event_found(recognition: dict[str, Any]) -> bool:
    if _watcher_event_rejection_reason(recognition):
        return False
    outcome = str(recognition.get("watcher_outcome", "") or "")
    if outcome:
        return outcome == "found" and _as_bool(recognition.get("matched", recognition.get("hit", False)))
    return _as_bool(recognition.get("matched", recognition.get("hit", recognition.get("ok", False))))


def _watcher_event_summary(recognition: dict[str, Any], *, source_node: str = "") -> dict[str, Any]:
    metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    watcher_name = _watcher_name_from_recognition(recognition)
    return {
        "schema_version": "consumed_watcher_event_v1",
        "watcher_name": watcher_name,
        "source_node": str(recognition.get("source_node", source_node) or source_node),
        "source_port": str(recognition.get("source_port", "result") or "result"),
        "event_found": _watcher_event_found(recognition),
        "matched": _as_bool(recognition.get("matched", recognition.get("hit", False))),
        "watcher_outcome": str(recognition.get("watcher_outcome", "") or ""),
        "watcher_attempts": recognition.get("watcher_attempts"),
        "watcher_elapsed_ms": recognition.get("watcher_elapsed_ms"),
        "stable_hits_required": recognition.get("stable_hits_required"),
        "stable_hits_current": recognition.get("stable_hits_current"),
        "cooldown_ms": recognition.get("cooldown_ms"),
        "cooldown_remaining_ms": recognition.get("cooldown_remaining_ms"),
        "rearm_on_disappear": recognition.get("rearm_on_disappear"),
        "suppressed_by_cooldown": recognition.get("suppressed_by_cooldown"),
        "suppressed_by_disarmed": recognition.get("suppressed_by_disarmed"),
        "rearmed_by_disappear": recognition.get("rearmed_by_disappear"),
        "score": recognition.get("score"),
        "threshold": recognition.get("threshold"),
        "monitor_name": metadata.get("monitor_name", "") if isinstance(metadata, dict) else "",
    }


def _monitor_consumption_summary(
    *,
    monitor_node: RuntimeNode,
    recognition: dict[str, Any],
    source_binding: RuntimeInputBinding | None,
    event_found: bool,
    freshness_gate: dict[str, Any],
    scope_gate: dict[str, Any],
) -> dict[str, Any]:
    metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    source_node = str(
        recognition.get("source_node", "")
        or (source_binding.source_node if source_binding is not None else "")
    )
    source_port = str(
        recognition.get("source_port", "")
        or (source_binding.source_port if source_binding is not None else "result")
        or "result"
    )
    freshness_accepted = bool(freshness_gate.get("accepted", True)) if freshness_gate else True
    scope_accepted = bool(scope_gate.get("accepted", True)) if scope_gate else True
    accepted = bool(event_found and freshness_accepted and scope_accepted)
    rejection_reason = ""
    if not freshness_accepted:
        rejection_reason = str(freshness_gate.get("rejection_reason", "") or "event_stale_or_expired")
    elif not scope_accepted:
        rejection_reason = str(scope_gate.get("rejection_reason", "") or "scope_mismatch")
    elif not event_found:
        rejection_reason = _watcher_event_rejection_reason(recognition) or "watcher_event_not_found"
    point = recognition.get("point") if isinstance(recognition.get("point"), dict) else recognition.get("center")
    return {
        "schema_version": "monitor_consumption_v0_1",
        "monitor_node": str(getattr(monitor_node, "id", "") or ""),
        "monitor_name": str((getattr(monitor_node, "params", {}) or {}).get("monitor_name", getattr(monitor_node, "id", "")) or ""),
        "monitor_op": str(getattr(monitor_node, "op", "") or ""),
        "accepted": accepted,
        "event_found": bool(event_found),
        "rejection_reason": rejection_reason,
        "source_node": source_node,
        "source_port": source_port,
        "source_op": str(recognition.get("op", recognition.get("result_type", "")) or ""),
        "source_result_type": str(recognition.get("result_type", "") or ""),
        "source_watcher_name": _watcher_name_from_recognition(recognition),
        "source_watcher_outcome": str(recognition.get("watcher_outcome", "") or ""),
        "source_matched": _as_bool(recognition.get("matched", recognition.get("hit", False))),
        "score": recognition.get("score"),
        "coordinate_space": str(recognition.get("coordinate_space", "") or ""),
        "point": dict(point) if isinstance(point, dict) else {},
        "created_at": str(recognition.get("created_at", "") or ""),
        "event_id": str(recognition.get("event_id", metadata.get("event_id", "")) or ""),
        "frame_id": str(recognition.get("frame_id", metadata.get("frame_id", "")) or ""),
        "freshness_gate": dict(freshness_gate) if freshness_gate else {},
        "freshness_gate_accepted": freshness_accepted,
        "freshness_gate_rejection_reason": str(freshness_gate.get("rejection_reason", "") or "") if freshness_gate else "",
        "scope_gate": dict(scope_gate) if scope_gate else {},
        "scope_gate_accepted": scope_accepted,
        "scope_gate_rejection_reason": str(scope_gate.get("rejection_reason", "") or "") if scope_gate else "",
    }


def _finalize_monitor_consumption(
    consumption: dict[str, Any],
    *,
    monitor_outcome: str,
    input_present: bool,
    timeout_ms: int = 0,
    interval_ms: int = 0,
    wait_attempted: bool = False,
    wait_elapsed_ms: int = 0,
) -> dict[str, Any]:
    """Add terminal poll/wait semantics without changing RuntimePlan schema."""

    item = dict(consumption or {})
    accepted = bool(item.get("accepted", False))
    rejection_reason = str(item.get("rejection_reason", "") or "")
    monitor_op = str(item.get("monitor_op", "") or "")
    if accepted:
        terminal_status = "accepted"
        terminal_reason = "event_consumed"
    else:
        terminal_status = "rejected"
        if rejection_reason in {"event_stale_or_expired", "scope_mismatch"}:
            terminal_reason = rejection_reason
        elif monitor_op == "monitor_wait_event" and str(monitor_outcome) == "timeout":
            terminal_reason = "monitor_wait_timeout"
        else:
            terminal_reason = rejection_reason or "watcher_event_not_found"
    item.update({
        "monitor_outcome": str(monitor_outcome or ""),
        "terminal_status": terminal_status,
        "terminal_reason": terminal_reason,
        "input_present": bool(input_present),
        "timeout_ms": max(0, int(timeout_ms or 0)),
        "interval_ms": max(0, int(interval_ms or 0)),
        "wait_attempted": bool(wait_attempted),
        "wait_elapsed_ms": max(0, int(wait_elapsed_ms or 0)),
    })
    return item


def _build_detection_bus_monitor_result_projection(
    *,
    monitor_node: RuntimeNode,
    candidate: dict[str, Any],
    claim: dict[str, Any],
    ack: dict[str, Any],
    bus_event_found: bool,
    ack_skip_reason: str,
) -> dict[str, Any]:
    """Project an independent, non-authoritative Monitor result from Bus lifecycle data."""

    payload = candidate.get("payload") if isinstance(candidate.get("payload"), dict) else {}
    point = payload.get("point") if isinstance(payload.get("point"), dict) else {}
    box = payload.get("box") if isinstance(payload.get("box"), dict) else {}
    claimed = bool(claim.get("ok", False))
    acked = bool(ack.get("ok", False))
    ack_status = str(ack.get("status", "") or "")
    consumption_accepted = bool(acked and ack_status == "legacy_monitor_consumed")
    result_type = str(payload.get("result_type", "") or "")
    is_multi_template = result_type == "watcher_multi_template_match"
    matched_index = int(
        payload.get("matched_index", -1)
        if payload.get("matched_index") is not None
        else -1
    )
    candidates = payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
    return {
        "schema_version": "detection_bus_monitor_result_projection_v0_1",
        "projection_contract": "detection_bus_monitor_result_projection_read_only_v0_1",
        "projection_variant": "multi_template" if is_multi_template else "standard",
        "read_only": True,
        "authoritative": False,
        "routing_enabled": False,
        "action_target_consumption_enabled": False,
        "source_of_truth": "detection_bus_envelope_claim_ack",
        "monitor_node": str(getattr(monitor_node, "id", "") or ""),
        "monitor_op": str(getattr(monitor_node, "op", "") or ""),
        "monitor_name": str((getattr(monitor_node, "params", {}) or {}).get("monitor_name", getattr(monitor_node, "id", "")) or ""),
        "event_found": bool(bus_event_found),
        "matched": bool(payload.get("matched", False)),
        "result_type": result_type,
        "matched_template": str(payload.get("matched_template", "") or ""),
        "matched_index": matched_index,
        "selection_mode": str(payload.get("selection_mode", "") or ""),
        "template_priority": int(payload.get("template_priority", 0) or 0),
        "candidate_count": int(payload.get("candidate_count", len(candidates)) or 0),
        "candidates": deepcopy(candidates),
        "score": payload.get("score"),
        "threshold": payload.get("threshold"),
        "point": deepcopy(point),
        "box": deepcopy(box),
        "coordinate_space": str(candidate.get("coordinate_space", "") or ""),
        "scope": str(candidate.get("scope", "") or ""),
        "state": str(candidate.get("state", "") or ""),
        "source": str(candidate.get("source", "") or ""),
        "source_node": str(candidate.get("source_node", "") or ""),
        "source_op": str(candidate.get("source_op", "") or ""),
        "source_port": str(candidate.get("source_port", "result") or "result"),
        "source_type": str(candidate.get("source_type", "") or ""),
        "watcher_outcome": str(payload.get("watcher_outcome", "") or ""),
        "run_id": str(candidate.get("run_id", "") or ""),
        "frame_id": str(candidate.get("frame_id", "") or ""),
        "event_id": str(candidate.get("event_id", "") or ""),
        "legacy_event_id": str(payload.get("legacy_event_id", "") or ""),
        "consumer_id": str(claim.get("consumer_id", "") or ""),
        "claim_id": str(claim.get("claim_id", "") or ""),
        "claimed": claimed,
        "ack_id": str(ack.get("ack_id", "") or ""),
        "acked": acked,
        "ack_status": ack_status,
        "ack_skip_reason": str(ack_skip_reason or ""),
        "consumption_accepted": consumption_accepted,
        "monitor_outcome": "event" if bool(bus_event_found) else "no_event",
        "terminal_status": "accepted" if consumption_accepted else "projected",
        "terminal_reason": "event_consumed" if consumption_accepted else str(ack_skip_reason or "awaiting_ack"),
    }


def _compare_detection_bus_projection_to_legacy_monitor(
    *,
    projection: dict[str, Any],
    legacy_recognition: dict[str, Any],
    legacy_consumption: dict[str, Any],
    active_scope: str,
) -> dict[str, Any]:
    """Compare projected Bus result with the authoritative legacy watcher_result."""

    legacy_point = legacy_recognition.get("point") if isinstance(legacy_recognition.get("point"), dict) else legacy_recognition.get("center")
    legacy_box = legacy_recognition.get("box") if isinstance(legacy_recognition.get("box"), dict) else {}
    legacy_scope = str(legacy_recognition.get("scope", legacy_recognition.get("effective_scope", "")) or active_scope or "")
    checks = {
        "event_found": bool(projection.get("event_found", False)) == bool(legacy_consumption.get("event_found", False)),
        "matched": bool(projection.get("matched", False)) == bool(legacy_consumption.get("source_matched", False)),
        "result_type": str(projection.get("result_type", "")) == str(legacy_consumption.get("source_result_type", "")),
        "score": projection.get("score") == legacy_recognition.get("score"),
        "threshold": projection.get("threshold") == legacy_recognition.get("threshold"),
        "point": projection.get("point") == (dict(legacy_point) if isinstance(legacy_point, dict) else {}),
        "box": projection.get("box") == dict(legacy_box),
        "coordinate_space": str(projection.get("coordinate_space", "")) == str(legacy_consumption.get("coordinate_space", "")),
        "scope": str(projection.get("scope", "")) == legacy_scope,
        "source_node": str(projection.get("source_node", "")) == str(legacy_consumption.get("source_node", "")),
        "source_op": str(projection.get("source_op", "")) == str(legacy_consumption.get("source_op", "")),
        "source_port": str(projection.get("source_port", "")) == str(legacy_consumption.get("source_port", "")),
        "watcher_outcome": str(projection.get("watcher_outcome", "")) == str(legacy_consumption.get("source_watcher_outcome", "")),
        "legacy_event_id": str(projection.get("legacy_event_id", "")) == str(legacy_consumption.get("event_id", "")),
        "consumption_accepted": bool(projection.get("consumption_accepted", False)) == bool(legacy_consumption.get("accepted", False)),
        "monitor_outcome": str(projection.get("monitor_outcome", "")) == str(legacy_consumption.get("monitor_outcome", "")),
        "terminal_status": str(projection.get("terminal_status", "")) == str(legacy_consumption.get("terminal_status", "")),
        "terminal_reason": str(projection.get("terminal_reason", "")) == str(legacy_consumption.get("terminal_reason", "")),
        "read_only": bool(projection.get("read_only", False)),
        "non_authoritative": not bool(projection.get("authoritative", True)),
        "routing_disabled": not bool(projection.get("routing_enabled", True)),
        "action_target_consumption_disabled": not bool(projection.get("action_target_consumption_enabled", True)),
    }
    is_multi_template = (
        str(projection.get("result_type", "") or "") == "watcher_multi_template_match"
        or str(legacy_consumption.get("source_result_type", "") or "") == "watcher_multi_template_match"
    )
    if is_multi_template:
        legacy_candidates = (
            deepcopy(legacy_recognition.get("candidates"))
            if isinstance(legacy_recognition.get("candidates"), list)
            else []
        )
        legacy_matched_index = int(
            legacy_recognition.get("matched_index", -1)
            if legacy_recognition.get("matched_index") is not None
            else -1
        )
        legacy_template_priority = int(legacy_recognition.get("template_priority", 0) or 0)
        if legacy_template_priority == 0 and 0 <= legacy_matched_index < len(legacy_candidates):
            selected_candidate = (
                legacy_candidates[legacy_matched_index]
                if isinstance(legacy_candidates[legacy_matched_index], dict)
                else {}
            )
            legacy_template_priority = int(selected_candidate.get("priority", 0) or 0)
        checks.update({
            "matched_template": str(projection.get("matched_template", ""))
            == str(legacy_recognition.get("matched_template", "")),
            "matched_index": int(projection.get("matched_index", -1) or -1)
            == legacy_matched_index,
            "selection_mode": str(projection.get("selection_mode", ""))
            == str(legacy_recognition.get("selection_mode", "")),
            "template_priority": int(projection.get("template_priority", 0) or 0)
            == legacy_template_priority,
            "candidate_count": int(projection.get("candidate_count", 0) or 0)
            == len(legacy_candidates),
            "candidates": projection.get("candidates") == legacy_candidates,
        })
    return {
        "schema_version": (
            "detection_bus_monitor_multi_template_result_projection_parity_v0_1"
            if is_multi_template
            else "detection_bus_monitor_result_projection_parity_v0_1"
        ),
        "contract": (
            "legacy_multi_template_watcher_result_detection_bus_projection_parity_v0_1"
            if is_multi_template
            else "legacy_watcher_result_detection_bus_projection_parity_v0_1"
        ),
        "matched": all(checks.values()),
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_fields": [key for key, value in checks.items() if not value],
    }


def _route_snapshot_for_monitor_outcome(
    *,
    plan: RuntimePlan,
    monitor_node: RuntimeNode,
    outcome: str,
    source_of_truth: str,
    authoritative: bool,
) -> dict[str, Any]:
    """Describe the first enabled exec route for a Monitor outcome without applying it."""

    edges = list(plan.outgoing_exec_edges(str(monitor_node.id), str(outcome)))
    selected = edges[0] if edges else None
    selected_edge = selected.to_dict() if selected is not None else {}
    return {
        "schema_version": "detection_bus_monitor_route_snapshot_v0_1",
        "source_of_truth": str(source_of_truth or ""),
        "monitor_node": str(monitor_node.id or ""),
        "monitor_op": str(monitor_node.op or ""),
        "outcome": str(outcome or ""),
        "route_available": selected is not None,
        "candidate_edge_count": len(edges),
        "candidate_edge_ids": [str(edge.id or "") for edge in edges],
        "ambiguous": len(edges) > 1,
        "selected_edge": deepcopy(selected_edge),
        "selected_edge_id": str(selected.id if selected is not None else ""),
        "selected_src_port": str(selected.src_port if selected is not None else ""),
        "selected_dst_node": str(selected.dst_node if selected is not None else ""),
        "selected_dst_port": str(selected.dst_port if selected is not None else ""),
        "authoritative": bool(authoritative),
    }


def _build_detection_bus_monitor_shadow_route_decision(
    *,
    plan: RuntimePlan,
    monitor_node: RuntimeNode,
    projection: dict[str, Any],
) -> dict[str, Any]:
    """Compute a read-only route decision from the DetectionBus Monitor projection."""

    projected_outcome = "event" if bool(projection.get("event_found", False)) else "no_event"
    snapshot = _route_snapshot_for_monitor_outcome(
        plan=plan,
        monitor_node=monitor_node,
        outcome=projected_outcome,
        source_of_truth="detection_bus_monitor_result_projection",
        authoritative=False,
    )
    snapshot.update({
        "schema_version": "detection_bus_monitor_shadow_route_decision_v0_1",
        "decision_contract": "detection_bus_monitor_shadow_route_decision_read_only_v0_1",
        "read_only": True,
        "route_applied": False,
        "routing_enabled": False,
        "action_target_consumption_enabled": False,
        "projection_schema_version": str(projection.get("schema_version", "") or ""),
        "projection_variant": str(projection.get("projection_variant", "") or "template"),
        "projection_matched_template": str(projection.get("matched_template", "") or ""),
        "projection_matched_index": int(projection.get("matched_index", -1) if projection.get("matched_index") is not None else -1),
        "projection_event_found": bool(projection.get("event_found", False)),
        "projection_consumption_accepted": bool(projection.get("consumption_accepted", False)),
        "decision_reason": "first_enabled_outgoing_exec_edge" if snapshot.get("route_available") else "no_enabled_outgoing_exec_edge",
    })
    return snapshot


def _build_detection_bus_monitor_wait_event_shadow_route_decision(
    *,
    plan: RuntimePlan,
    monitor_node: RuntimeNode,
    projection: dict[str, Any],
) -> dict[str, Any]:
    """Compute a read-only monitor.wait_event route candidate from an acked projection."""

    projected_outcome = "event" if bool(projection.get("event_found", False)) else "timeout"
    snapshot = _route_snapshot_for_monitor_outcome(
        plan=plan,
        monitor_node=monitor_node,
        outcome=projected_outcome,
        source_of_truth="detection_bus_monitor_wait_event_projection",
        authoritative=False,
    )
    snapshot.update({
        "schema_version": "detection_bus_monitor_wait_event_shadow_route_decision_v0_1",
        "decision_contract": "detection_bus_monitor_wait_event_shadow_route_decision_read_only_v0_1",
        "read_only": True,
        "route_applied": False,
        "routing_enabled": False,
        "action_target_consumption_enabled": False,
        "projection_schema_version": str(projection.get("schema_version", "") or ""),
        "projection_event_found": bool(projection.get("event_found", False)),
        "projection_acked": bool(projection.get("acked", False)),
        "projection_terminal_status": str(projection.get("terminal_status", "") or ""),
        "decision_reason": (
            "first_enabled_outgoing_exec_edge"
            if snapshot.get("route_available")
            else "no_enabled_outgoing_exec_edge"
        ),
    })
    return snapshot


def _compare_wait_event_shadow_route_to_legacy(
    *,
    shadow_decision: dict[str, Any],
    legacy_decision: dict[str, Any],
) -> dict[str, Any]:
    """Compare a read-only wait-event route candidate with finalized legacy routing."""

    base = _compare_detection_bus_shadow_route_to_legacy(
        shadow_decision=shadow_decision,
        legacy_decision=legacy_decision,
        projection_variant="template",
    )
    base.update({
        "schema_version": "detection_bus_monitor_wait_event_shadow_route_parity_v0_1",
        "contract": "legacy_wait_event_monitor_detection_bus_shadow_route_parity_v0_1",
    })
    return base


def _compare_detection_bus_shadow_route_to_legacy(
    *,
    shadow_decision: dict[str, Any],
    legacy_decision: dict[str, Any],
    projection_variant: str = "template",
) -> dict[str, Any]:
    """Compare the non-authoritative shadow route with the legacy Monitor route."""

    checks = {
        "outcome": str(shadow_decision.get("outcome", "")) == str(legacy_decision.get("outcome", "")),
        "route_available": bool(shadow_decision.get("route_available", False)) == bool(legacy_decision.get("route_available", False)),
        "candidate_edge_count": int(shadow_decision.get("candidate_edge_count", 0) or 0) == int(legacy_decision.get("candidate_edge_count", 0) or 0),
        "candidate_edge_ids": list(shadow_decision.get("candidate_edge_ids", [])) == list(legacy_decision.get("candidate_edge_ids", [])),
        "ambiguous": bool(shadow_decision.get("ambiguous", False)) == bool(legacy_decision.get("ambiguous", False)),
        "selected_edge_id": str(shadow_decision.get("selected_edge_id", "")) == str(legacy_decision.get("selected_edge_id", "")),
        "selected_src_port": str(shadow_decision.get("selected_src_port", "")) == str(legacy_decision.get("selected_src_port", "")),
        "selected_dst_node": str(shadow_decision.get("selected_dst_node", "")) == str(legacy_decision.get("selected_dst_node", "")),
        "selected_dst_port": str(shadow_decision.get("selected_dst_port", "")) == str(legacy_decision.get("selected_dst_port", "")),
        "read_only": bool(shadow_decision.get("read_only", False)),
        "non_authoritative": not bool(shadow_decision.get("authoritative", True)),
        "route_not_applied": not bool(shadow_decision.get("route_applied", True)),
        "action_target_consumption_disabled": not bool(shadow_decision.get("action_target_consumption_enabled", True)),
    }
    is_multi_template = str(projection_variant or "") == "multi_template"
    return {
        "schema_version": (
            "detection_bus_monitor_multi_template_shadow_route_parity_v0_1"
            if is_multi_template
            else "detection_bus_monitor_shadow_route_parity_v0_1"
        ),
        "contract": (
            "legacy_multi_template_monitor_detection_bus_shadow_route_parity_v0_1"
            if is_multi_template
            else "legacy_monitor_detection_bus_shadow_route_parity_v0_1"
        ),
        "matched": all(checks.values()),
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_fields": [key for key, value in checks.items() if not value],
    }


def _build_detection_bus_monitor_controlled_route_selection(
    *,
    shadow_decision: dict[str, Any],
    projection_parity: dict[str, Any],
    shadow_route_parity: dict[str, Any],
    ack_succeeded: bool,
    feature_flag_enabled: bool,
    readiness_gate_passed: bool,
    test_mode: bool,
    dry_run_only: bool,
) -> dict[str, Any]:
    """Apply a default-off, readiness-gated test-only route selection decision.

    The selected destination may override only the Monitor's next exec node.
    The authoritative watcher_result data object remains unchanged and downstream
    ActionTarget nodes continue to consume the legacy Monitor output.
    """

    route_available = bool(shadow_decision.get("route_available", False))
    ambiguous = bool(shadow_decision.get("ambiguous", False))
    selected_dst_node = str(shadow_decision.get("selected_dst_node", "") or "")
    projection_consumption_accepted = bool(
        shadow_decision.get("projection_consumption_accepted", False)
    )
    criteria = {
        "feature_flag_enabled": bool(feature_flag_enabled),
        "readiness_gate_passed": bool(readiness_gate_passed),
        "test_mode": bool(test_mode),
        "dry_run_only": bool(dry_run_only),
        "ack_succeeded": bool(ack_succeeded),
        "projection_parity_matched": bool(projection_parity.get("matched", False)),
        "shadow_route_parity_matched": bool(shadow_route_parity.get("matched", False)),
        "projection_consumption_accepted": projection_consumption_accepted,
        "route_available": route_available,
        "route_unambiguous": not ambiguous,
        "destination_present": bool(selected_dst_node),
    }
    applied = all(criteria.values())
    if applied:
        fallback_reason = ""
    elif not feature_flag_enabled:
        fallback_reason = "feature_flag_disabled"
    elif not readiness_gate_passed:
        fallback_reason = "readiness_gate_not_passed"
    elif not test_mode:
        fallback_reason = "test_mode_required"
    elif not dry_run_only:
        fallback_reason = "dry_run_only_required"
    elif not ack_succeeded:
        fallback_reason = "ack_not_succeeded"
    elif not bool(projection_parity.get("matched", False)):
        fallback_reason = "projection_parity_mismatch"
    elif not bool(shadow_route_parity.get("matched", False)):
        fallback_reason = "shadow_route_parity_mismatch"
    elif not projection_consumption_accepted:
        fallback_reason = "projection_consumption_not_accepted"
    elif not route_available:
        fallback_reason = "shadow_route_unavailable"
    elif ambiguous:
        fallback_reason = "shadow_route_ambiguous"
    elif not selected_dst_node:
        fallback_reason = "shadow_destination_missing"
    else:
        fallback_reason = "controlled_route_not_eligible"
    return {
        "schema_version": "detection_bus_monitor_controlled_route_selection_v0_1",
        "contract": "detection_bus_monitor_default_off_test_route_feature_flag_v0_1",
        "feature_flag_default": False,
        "feature_flag_enabled": bool(feature_flag_enabled),
        "readiness_gate_passed": bool(readiness_gate_passed),
        "test_mode": bool(test_mode),
        "dry_run_only": bool(dry_run_only),
        "criteria": criteria,
        "eligible": applied,
        "route_applied": applied,
        "route_source": "detection_bus_shadow_route" if applied else "legacy_monitor",
        "candidate_edge_id": str(shadow_decision.get("selected_edge_id", "") or ""),
        "candidate_src_port": str(shadow_decision.get("selected_src_port", "") or ""),
        "candidate_dst_node": selected_dst_node,
        "candidate_dst_port": str(shadow_decision.get("selected_dst_port", "") or ""),
        "selected_edge_id": str(shadow_decision.get("selected_edge_id", "") or "") if applied else "",
        "selected_src_port": str(shadow_decision.get("selected_src_port", "") or "") if applied else "",
        "selected_dst_node": selected_dst_node if applied else "",
        "selected_dst_port": str(shadow_decision.get("selected_dst_port", "") or "") if applied else "",
        "fallback_to_legacy": not applied,
        "fallback_reason": fallback_reason,
        "rollback_supported": True,
        "rollback_action": "disable_detection_bus_controlled_route_feature_flag",
        "legacy_monitor_data_authoritative": True,
        "action_target_consumes_detection_bus": False,
        "authoritative_cutover": False,
    }

def _build_detection_bus_monitor_wait_event_controlled_route_selection(
    *,
    shadow_decision: dict[str, Any],
    projection: dict[str, Any],
    projection_parity: dict[str, Any],
    shadow_route_parity: dict[str, Any],
    legacy_consumption: dict[str, Any],
    ack_succeeded: bool,
    feature_flag_enabled: bool,
    readiness_gate_passed: bool,
    test_mode: bool,
    dry_run_only: bool,
    route_budget_limit: int,
    route_budget_remaining: int,
) -> dict[str, Any]:
    """Select one wait-event exec destination behind a default-off test-only gate.

    Only the next exec node may be selected.  The authoritative legacy
    watcher_result payload is not replaced and downstream data consumers stay
    on the legacy Monitor output.  A run-wide route budget prevents repeated
    controlled selections.
    """

    route_available = bool(shadow_decision.get("route_available", False))
    ambiguous = bool(shadow_decision.get("ambiguous", False))
    selected_dst_node = str(shadow_decision.get("selected_dst_node", "") or "")
    legacy_outcome = str(legacy_consumption.get("monitor_outcome", "") or "")
    projection_acked = bool(projection.get("acked", False))
    projection_terminal_acked = str(projection.get("terminal_status", "") or "") == "acked"
    budget_before = max(0, int(route_budget_remaining or 0))
    budget_limit = max(0, int(route_budget_limit or 0))
    criteria = {
        "feature_flag_enabled": bool(feature_flag_enabled),
        "readiness_gate_passed": bool(readiness_gate_passed),
        "test_mode": bool(test_mode),
        "dry_run_only": bool(dry_run_only),
        "legacy_consumption_accepted": bool(legacy_consumption.get("accepted", False)),
        "legacy_event_outcome": legacy_outcome == "event",
        "ack_succeeded": bool(ack_succeeded),
        "projection_acked": projection_acked,
        "projection_terminal_acked": projection_terminal_acked,
        "projection_parity_matched": bool(projection_parity.get("matched", False)),
        "shadow_route_parity_matched": bool(shadow_route_parity.get("matched", False)),
        "route_available": route_available,
        "route_unambiguous": not ambiguous,
        "destination_present": bool(selected_dst_node),
        "route_budget_available": budget_before > 0,
    }
    applied = all(criteria.values())
    if applied:
        fallback_reason = ""
    elif not feature_flag_enabled:
        fallback_reason = "feature_flag_disabled"
    elif not readiness_gate_passed:
        fallback_reason = "readiness_gate_not_passed"
    elif not test_mode:
        fallback_reason = "test_mode_required"
    elif not dry_run_only:
        fallback_reason = "dry_run_only_required"
    elif not bool(legacy_consumption.get("accepted", False)):
        fallback_reason = "legacy_consumption_not_accepted"
    elif legacy_outcome != "event":
        fallback_reason = "legacy_event_route_not_accepted"
    elif not ack_succeeded:
        fallback_reason = "ack_not_succeeded"
    elif not projection_acked or not projection_terminal_acked:
        fallback_reason = "projection_not_acked"
    elif not bool(projection_parity.get("matched", False)):
        fallback_reason = "projection_parity_mismatch"
    elif not bool(shadow_route_parity.get("matched", False)):
        fallback_reason = "shadow_route_parity_mismatch"
    elif not route_available:
        fallback_reason = "shadow_route_unavailable"
    elif ambiguous:
        fallback_reason = "shadow_route_ambiguous"
    elif not selected_dst_node:
        fallback_reason = "shadow_destination_missing"
    elif budget_before <= 0:
        fallback_reason = "route_budget_exhausted"
    else:
        fallback_reason = "controlled_route_not_eligible"
    budget_consumed = 1 if applied else 0
    return {
        "schema_version": "detection_bus_monitor_wait_event_controlled_route_selection_v0_1",
        "contract": "detection_bus_monitor_wait_event_default_off_controlled_route_feature_flag_v0_1",
        "feature_flag_default": False,
        "feature_flag_enabled": bool(feature_flag_enabled),
        "readiness_gate_passed": bool(readiness_gate_passed),
        "test_mode": bool(test_mode),
        "dry_run_only": bool(dry_run_only),
        "criteria": criteria,
        "eligible": applied,
        "route_applied": applied,
        "route_source": "detection_bus_wait_event_shadow_route" if applied else "legacy_monitor",
        "candidate_edge_id": str(shadow_decision.get("selected_edge_id", "") or ""),
        "candidate_src_port": str(shadow_decision.get("selected_src_port", "") or ""),
        "candidate_dst_node": selected_dst_node,
        "candidate_dst_port": str(shadow_decision.get("selected_dst_port", "") or ""),
        "selected_edge_id": str(shadow_decision.get("selected_edge_id", "") or "") if applied else "",
        "selected_src_port": str(shadow_decision.get("selected_src_port", "") or "") if applied else "",
        "selected_dst_node": selected_dst_node if applied else "",
        "selected_dst_port": str(shadow_decision.get("selected_dst_port", "") or "") if applied else "",
        "fallback_to_legacy": not applied,
        "fallback_reason": fallback_reason,
        "route_budget_limit": budget_limit,
        "route_budget_remaining_before": budget_before,
        "route_budget_consumed": budget_consumed,
        "route_budget_remaining_after": max(0, budget_before - budget_consumed),
        "single_route_budget_enforced": True,
        "rollback_supported": True,
        "rollback_action": "disable_detection_bus_wait_event_controlled_route_feature_flag",
        "legacy_monitor_data_authoritative": True,
        "legacy_monitor_fallback_available": True,
        "monitor_route_selected_from_detection_bus": applied,
        "action_target_consumes_detection_bus": False,
        "authoritative_cutover": False,
    }


def monitor(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    controlled_route_next_node_override = None
    value = _resolve_bound_value(node, "watcher_result", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    recognition: dict[str, Any] = dict(value) if isinstance(value, dict) else {}
    input_present = bool(recognition)
    source_bindings = _binding_list_for_port(node, "watcher_result")
    source_binding = source_bindings[0] if source_bindings else None
    if recognition:
        event_found = _as_bool(recognition)
    else:
        event_found = _as_bool(node.params.get("mock_event", False))
        if event_found:
            recognition = {
                "schema_version": "recognition_result_v1",
                "result_type": "monitor_mock_event",
                "ok": True,
                "matched": True,
                "hit": True,
                "score": 1.0,
                "point": {"x": 0, "y": 0},
                "center": {"x": 0, "y": 0},
                "coordinate_space": "screen",
                "source_node": ctx.current,
                "source_port": "result",
                "op": node.op,
                "created_at": _utc_timestamp_ms(),
                "metadata": {"monitor_v2": True, "mock": True, "monitor_name": str(node.params.get("monitor_name", ctx.current))},
            }
            input_present = True
    max_age_ms = int(node.params.get("max_age_ms", ctx.plan.settings.get("event_max_age_ms", ctx.event_max_age_ms) or 0) or 0)
    freshness_gate = _event_freshness_gate(recognition, max_age_ms=max_age_ms) if recognition else {}
    if recognition and max_age_ms > 0:
        recognition = _apply_event_freshness_gate_to_recognition(recognition, freshness_gate)
        event_found = bool(event_found and freshness_gate.get("accepted", True))
    incoming_scope = str(recognition.get("scope", recognition.get("effective_scope", "")) or "") if recognition else ""
    gate = _scope_gate_for_runtime_node(
        node,
        active_scope=str(ctx.state_machine.active_scope or ctx.state_machine.scope_for_state() or "inline"),
        incoming_scope=incoming_scope,
    )
    if recognition:
        recognition.setdefault("schema_version", "recognition_result_v1")
        recognition.setdefault("source_node", recognition.get("source_node", ctx.current))
        recognition.setdefault("metadata", {})
        if isinstance(recognition.get("metadata"), dict):
            recognition["metadata"].setdefault("monitor_v2_consumed", True)
            recognition["metadata"].setdefault("monitor_name", str(node.params.get("monitor_name", ctx.current)))
            recognition["metadata"]["monitor_scope_gate_v1"] = dict(gate)
        recognition["monitor_scope_gate"] = dict(gate)
        recognition["monitor_scope_gate_accepted"] = bool(gate.get("accepted", True))
        recognition["monitor_scope_gate_rejection_reason"] = str(gate.get("rejection_reason", "") or "")
    if not bool(gate.get("accepted", True)):
        event_found = False

    source_node_filter = str(source_binding.source_node if source_binding is not None else "")
    source_runtime_node = ctx.nodes.get(source_node_filter) if source_node_filter else None
    source_op_filter = str(getattr(source_runtime_node, "op", "") or "")
    effective_scope = str(
        gate.get("effective_scope", "")
        or incoming_scope
        or ctx.state_machine.active_scope
        or "inline"
    )

    # V4.33.1 opt-in monitor.wait_event shadow dynamic query/claim prototype.
    # It observes and temporarily owns a DetectionBus event during the
    # cooperative wait, but legacy watcher_result remains the sole source
    # of routing truth. Claims are released/abandoned on non-ack paths;
    # guarded ack remains opt-in.  V4.33.7 may select one parity-matched
    # next exec node only behind an explicit default-off dry-run gate.
    wait_controlled_route_requested = bool(
        ctx.detection_bus_v2_monitor_wait_event_controlled_route_feature_flag
        or ctx.detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed
        or ctx.detection_bus_v2_monitor_wait_event_controlled_route_test_mode
    )
    wait_guarded_ack_enabled = bool(
        ctx.detection_bus_v2_monitor_wait_event_guarded_ack
        or ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
        or wait_controlled_route_requested
    )
    wait_dynamic_enabled = bool(
        ctx.detection_bus_v2 is not None
        and (
            ctx.detection_bus_v2_monitor_wait_event_dynamic_query_claim
            or ctx.detection_bus_v2_monitor_wait_event_result_projection
            or wait_guarded_ack_enabled
            or ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
            or wait_controlled_route_requested
        )
        and node.op == "monitor_wait_event"
    )
    wait_dynamic_record: dict[str, Any] = {}
    wait_dynamic_claim: dict[str, Any] = {}
    wait_dynamic_attempts: list[dict[str, Any]] = []
    wait_dynamic_claim_lease_safety_margin_ms = 1000
    wait_dynamic_effective_claim_lease_ms = max(
        1,
        int(ctx.detection_bus_v2_monitor_wait_event_claim_lease_ms or 1),
    )
    if wait_dynamic_enabled:
        wait_dynamic_record = {
            "schema_version": "detection_bus_monitor_wait_event_dynamic_query_claim_result_v0_1",
            "contract": DYNAMIC_WAIT_QUERY_CONTRACT,
            "monitor_node": str(ctx.current),
            "monitor_op": str(node.op),
            "consumer_id": f"monitor_wait:{ctx.current}",
            "feature_flag_enabled": True,
            "feature_flag_default": False,
            "query_attempt_count": 0,
            "query_attempts": wait_dynamic_attempts,
            "candidate": {},
            "claim": {},
            "claim_succeeded": False,
            "claim_lease_ms": wait_dynamic_effective_claim_lease_ms,
            "claim_lease_safety_margin_ms": wait_dynamic_claim_lease_safety_margin_ms,
            "release_attempted": False,
            "release_succeeded": False,
            "release": {},
            "terminal_reason": "pending",
            "legacy_monitor_authoritative": True,
            "monitor_routes_from_detection_bus": False,
            "action_target_consumes_detection_bus": False,
            "ack_attempted": False,
            "ack_eligibility_enabled": bool(wait_guarded_ack_enabled),
            "shadow_route_decision_enabled": bool(
                ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
                or wait_controlled_route_requested
            ),
            "shadow_route_decision": {},
            "legacy_route_decision": {},
            "shadow_route_parity": {},
            "ack_eligibility": {},
            "ack_allowed": False,
            "ack": {},
            "ack_succeeded": False,
            "ack_skip_reason": "ack_disabled",
            "projection_enabled": bool(
                ctx.detection_bus_v2_monitor_wait_event_result_projection
                or wait_guarded_ack_enabled
                or ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
                or wait_controlled_route_requested
            ),
            "projected_monitor_result": {},
            "projection_parity": {},
            "projection_source_result_found": False,
            "projection_source_node": "",
            "controlled_route_enabled": bool(wait_controlled_route_requested),
            "controlled_route_feature_flag_enabled": bool(
                ctx.detection_bus_v2_monitor_wait_event_controlled_route_feature_flag
            ),
            "controlled_route_readiness_passed": bool(
                ctx.detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed
            ),
            "controlled_route_test_mode": bool(
                ctx.detection_bus_v2_monitor_wait_event_controlled_route_test_mode
            ),
            "controlled_route_budget_limit": ctx.wait_event_controlled_route_budget_limit,
            "controlled_route_selection": {},
            "real_input": False,
        }

    def _poll_wait_dynamic_shadow() -> None:
        nonlocal wait_dynamic_claim
        if not wait_dynamic_enabled or wait_dynamic_claim:
            return
        attempt = query_and_claim_wait_event_candidate(
            ctx.detection_bus_v2,
            run_id=str(ctx.control.run_id or ""),
            consumer_id=f"monitor_wait:{ctx.current}",
            scope=effective_scope,
            state=str(ctx.state_machine.current_state or "default"),
            source_node=source_node_filter,
            source_op=source_op_filter,
            lease_ms=wait_dynamic_effective_claim_lease_ms,
        )
        wait_dynamic_attempts.append(deepcopy(attempt))
        wait_dynamic_record["query_attempt_count"] = len(wait_dynamic_attempts)
        if bool(attempt.get("claim_succeeded", False)):
            wait_dynamic_claim = dict(attempt.get("claim", {}))
            wait_dynamic_record["candidate"] = deepcopy(attempt.get("candidate", {}))
            wait_dynamic_record["claim"] = deepcopy(wait_dynamic_claim)
            wait_dynamic_record["claim_succeeded"] = True
            if bool(
                ctx.detection_bus_v2_monitor_wait_event_result_projection
                or wait_guarded_ack_enabled
                or ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
            ):
                candidate = attempt.get("candidate") if isinstance(attempt.get("candidate"), dict) else {}
                projection = build_wait_event_result_projection(
                    monitor_node=node,
                    candidate=candidate,
                    claim=wait_dynamic_claim,
                )
                source_node = str(candidate.get("source_node", "") or "")
                legacy_source_result = (
                    ctx.recognition_results.get(source_node)
                    if isinstance(ctx.recognition_results.get(source_node), dict)
                    else {}
                )
                projection_parity = compare_wait_event_projection_to_legacy_watcher_result(
                    projection=projection,
                    legacy_result=legacy_source_result,
                    active_scope=str(ctx.state_machine.active_scope or "inline"),
                )
                wait_dynamic_record["projected_monitor_result"] = deepcopy(projection)
                wait_dynamic_record["projection_parity"] = deepcopy(projection_parity)
                wait_dynamic_record["projection_source_result_found"] = bool(legacy_source_result)
                wait_dynamic_record["projection_source_node"] = source_node
                ctx.emit_runtime_event(
                    "detection_bus_v2_monitor_wait_event_result_projection",
                    node_id=ctx.current,
                    detail=(
                        f"event={projection.get('event_id', '') or '-'} "
                        f"parity={projection_parity.get('passed')}/{projection_parity.get('total')} "
                        "authoritative=False routing_enabled=False acked=False"
                    ),
                    state=str(ctx.control.state),
                )
            ctx.emit_runtime_event(
                "detection_bus_v2_monitor_wait_event_dynamic_claim",
                node_id=ctx.current,
                detail=(
                    f"event={wait_dynamic_claim.get('event_id', '') or '-'} "
                    f"lease_ms={wait_dynamic_claim.get('lease_ms', 0)} authoritative=False"
                ),
                state=str(ctx.control.state),
            )

    def _release_wait_dynamic_shadow(reason: str, *, abandon: bool = False) -> None:
        nonlocal wait_dynamic_claim
        if not wait_dynamic_enabled or not wait_dynamic_claim:
            return
        wait_dynamic_record["release_attempted"] = True
        release_result = release_wait_event_claim(
            ctx.detection_bus_v2,
            claim=wait_dynamic_claim,
            run_id=str(ctx.control.run_id or ""),
            reason=reason,
            abandon=abandon,
        )
        wait_dynamic_record["release"] = deepcopy(release_result)
        wait_dynamic_record["release_succeeded"] = bool(release_result.get("ok", False))
        ctx.emit_runtime_event(
            "detection_bus_v2_monitor_wait_event_claim_release",
            node_id=ctx.current,
            detail=(
                f"event={wait_dynamic_claim.get('event_id', '') or '-'} "
                f"ok={bool(release_result.get('ok', False))} "
                f"reason={release_result.get('reason', '') or '-'}"
            ),
            state=str(ctx.control.state),
        )
        wait_dynamic_claim = {}

    # V4.30.2-V4.30.5 opt-in Monitor lifecycle / shadow-route prototype.  The legacy
    # watcher_result remains authoritative for monitor routing and every
    # downstream ActionTarget.  DetectionBus is queried only for parity
    # and ownership inspection.  V4.30.3 may acknowledge the same claim
    # later, but only after the finalized legacy consumption is accepted
    # and legacy-event provenance matches.

    detection_bus_monitor_record = _claim_poll_event(
        ctx, node, recognition, event_found, source_node_filter, source_op_filter, effective_scope,
    )
    consumption = _monitor_consumption_summary(
        monitor_node=node,
        recognition=recognition,
        source_binding=source_binding,
        event_found=event_found,
        freshness_gate=freshness_gate,
        scope_gate=gate,
    )
    scope_detail = (
        f"scope={gate.get('effective_scope', '') or '-'} active_scope={gate.get('active_scope', '') or '-'} "
        f"scope_policy={gate.get('scope_policy', '')} scope_gate_accepted={bool(gate.get('accepted', True))}"
    )
    if not bool(gate.get("accepted", True)):
        scope_detail += f" reason={gate.get('rejection_reason', '') or 'scope_mismatch'}"

    timeout_ms = 0
    interval_ms = 0
    wait_attempted = False
    wait_elapsed_ms = 0
    if node.op == "monitor_poll_once":
        outcome = "event" if event_found else "no_event"
    else:
        timeout_ms = max(0, int(node.params.get("timeout_ms", 0) or 0))
        interval_ms = max(0, int(node.params.get("interval_ms", 0) or 0))
        wait_dynamic_effective_claim_lease_ms = max(
            wait_dynamic_effective_claim_lease_ms,
            timeout_ms
            + max(
                wait_dynamic_claim_lease_safety_margin_ms,
                interval_ms * 8,
            ),
        )
        if wait_dynamic_record:
            wait_dynamic_record["claim_lease_ms"] = wait_dynamic_effective_claim_lease_ms
        freshness_accepted = bool(freshness_gate.get("accepted", True)) if freshness_gate else True
        if wait_dynamic_record and wait_guarded_ack_enabled:
            # Guarded ack may inspect a DetectionBus twin for an already
            # accepted legacy wait-event result.  The legacy result still
            # owns the event branch; this one-shot shadow poll does not
            # influence event_found or route selection.
            _poll_wait_dynamic_shadow()
        wait_eligible = (not event_found) and freshness_accepted and bool(gate.get("accepted", True))
        if wait_eligible and not (ctx.self_check or ctx.skip_wait) and timeout_ms > 0:
            wait_started = time.monotonic()
            wait_attempted = True
            deadline = wait_started + timeout_ms / 1000.0
            _poll_wait_dynamic_shadow()
            while time.monotonic() < deadline:
                remaining = max(0.0, deadline - time.monotonic())
                if interval_ms > 0:
                    interrupt = ctx.control.sleep(min(interval_ms / 1000.0, remaining), node_id=ctx.current, detail="monitor_wait_event")
                    if interrupt:
                        _release_wait_dynamic_shadow(
                            f"run_control_{interrupt}",
                            abandon=True,
                        )
                        if wait_dynamic_record:
                            wait_dynamic_record["terminal_reason"] = f"run_control_{interrupt}"
                            wait_dynamic_record["legacy_monitor_outcome"] = "interrupted"
                            ctx.detection_bus_v2_monitor_results.append(deepcopy(wait_dynamic_record))
                        detail = f"run_control {interrupt} during monitor_wait_event"
                        ctx.logs.append(f"[RUN_CONTROL] {ctx.current} {detail} run_id={ctx.control.run_id}")
                        ctx.trace.append(RuntimeTraceEvent(ctx.current, "run_control", interrupt, detail))
                        return _Stop(False, detail)
                else:
                    interrupt = ctx.control.sleep(remaining, node_id=ctx.current, detail="monitor_wait_event")
                    if interrupt:
                        _release_wait_dynamic_shadow(
                            f"run_control_{interrupt}",
                            abandon=True,
                        )
                        if wait_dynamic_record:
                            wait_dynamic_record["terminal_reason"] = f"run_control_{interrupt}"
                            wait_dynamic_record["legacy_monitor_outcome"] = "interrupted"
                            ctx.detection_bus_v2_monitor_results.append(deepcopy(wait_dynamic_record))
                        detail = f"run_control {interrupt} during monitor_wait_event"
                        ctx.logs.append(f"[RUN_CONTROL] {ctx.current} {detail} run_id={ctx.control.run_id}")
                        ctx.trace.append(RuntimeTraceEvent(ctx.current, "run_control", interrupt, detail))
                        return _Stop(False, detail)
                _poll_wait_dynamic_shadow()
            wait_elapsed_ms = max(0, int((time.monotonic() - wait_started) * 1000.0))
        outcome = "event" if event_found else "timeout"
        if wait_dynamic_record:
            if not wait_guarded_ack_enabled:
                _release_wait_dynamic_shadow(
                    "legacy_monitor_event" if outcome == "event" else "legacy_monitor_timeout",
                    abandon=False,
                )
            wait_dynamic_record["terminal_reason"] = (
                "legacy_monitor_event" if outcome == "event" else "legacy_monitor_timeout"
            )
            wait_dynamic_record["legacy_monitor_outcome"] = outcome
            wait_dynamic_record["wait_attempted"] = wait_attempted
            wait_dynamic_record["wait_elapsed_ms"] = wait_elapsed_ms
            wait_dynamic_record["shadow_candidate_found"] = bool(wait_dynamic_record.get("candidate"))
            wait_dynamic_record["shadow_claim_released"] = bool(
                wait_dynamic_record.get("release_succeeded", False)
            ) if bool(wait_dynamic_record.get("claim_succeeded", False)) else True

    consumption = _finalize_monitor_consumption(
        consumption,
        monitor_outcome=outcome,
        input_present=input_present,
        timeout_ms=timeout_ms,
        interval_ms=interval_ms,
        wait_attempted=wait_attempted,
        wait_elapsed_ms=wait_elapsed_ms,
    )
    if wait_dynamic_record:
        controlled_route_next_node_override = _settle_wait_event(
            ctx, node, consumption, outcome, effective_scope, wait_dynamic_record,
            wait_guarded_ack_enabled, wait_controlled_route_requested, _release_wait_dynamic_shadow,
        )
    if detection_bus_monitor_record:
        controlled_route_next_node_override = _settle_polled_event(
            ctx, node, consumption, outcome, gate, recognition, detection_bus_monitor_record,
        )
    if wait_dynamic_record:
        ctx.detection_bus_v2_monitor_results.append(deepcopy(wait_dynamic_record))
    if recognition:
        metadata = recognition.setdefault("metadata", {})
        if isinstance(metadata, dict):
            metadata["monitor_consumption_v0_1"] = dict(consumption)
        recognition["monitor_consumption"] = dict(consumption)
        recognition["monitor_consumption_accepted"] = bool(consumption.get("accepted", False))
        recognition["monitor_consumption_rejection_reason"] = str(consumption.get("rejection_reason", "") or "")
        recognition["monitor_terminal_reason"] = str(consumption.get("terminal_reason", "") or "")
        ctx.recognition_results[ctx.current] = dict(recognition)
        if bool(
            ctx.detection_bus_v2_monitor_query_claim
            or ctx.detection_bus_v2_monitor_ack_on_legacy_accept
            or ctx.detection_bus_v2_monitor_result_projection
            or ctx.detection_bus_v2_monitor_shadow_route_decision
            or ctx.detection_bus_v2_monitor_controlled_route_feature_flag
            or ctx.detection_bus_v2_monitor_controlled_route_readiness_passed
            or ctx.detection_bus_v2_monitor_controlled_route_test_mode
            or ctx.detection_bus_v2_monitor_wait_event_dynamic_query_claim
            or ctx.detection_bus_v2_monitor_wait_event_result_projection
            or ctx.detection_bus_v2_monitor_wait_event_guarded_ack
            or ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
            or ctx.detection_bus_v2_monitor_wait_event_controlled_route_feature_flag
            or ctx.detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed
            or ctx.detection_bus_v2_monitor_wait_event_controlled_route_test_mode
        ):
            # A monitor forwards an already-published watcher result; it
            # is not a second detection producer in this prototype.
            ctx.published_recognition_nodes.add(str(ctx.current))
    ctx.data_outputs[ctx.current] = {
        "event_found": event_found,
        "matched": event_found,
        "result": dict(recognition) if recognition else {},
        "monitor_name": str(node.params.get("monitor_name", ctx.current)),
        "scope": gate.get("effective_scope", ""),
        "declared_scope": gate.get("declared_scope", ""),
        "incoming_scope": gate.get("incoming_scope", ""),
        "effective_scope": gate.get("effective_scope", ""),
        "active_scope": gate.get("active_scope", ""),
        "scope_policy": gate.get("scope_policy", "explicit_or_any"),
        "scope_gate": dict(gate),
        "scope_gate_accepted": bool(gate.get("accepted", True)),
        "scope_gate_rejection_reason": str(gate.get("rejection_reason", "") or ""),
        "event_freshness_gate": dict(freshness_gate) if freshness_gate else {},
        "event_freshness_gate_accepted": bool(freshness_gate.get("accepted", True)) if freshness_gate else True,
        "event_freshness_gate_rejection_reason": str(freshness_gate.get("rejection_reason", "") or "") if freshness_gate else "",
        "consumption": dict(consumption),
        "consumption_accepted": bool(consumption.get("accepted", False)),
        "consumption_rejection_reason": str(consumption.get("rejection_reason", "") or ""),
        "monitor_outcome": str(consumption.get("monitor_outcome", outcome) or outcome),
        "terminal_status": str(consumption.get("terminal_status", "") or ""),
        "terminal_reason": str(consumption.get("terminal_reason", "") or ""),
        "input_present": bool(consumption.get("input_present", False)),
        "timeout_ms": int(consumption.get("timeout_ms", 0) or 0),
        "interval_ms": int(consumption.get("interval_ms", 0) or 0),
        "wait_attempted": bool(consumption.get("wait_attempted", False)),
        "wait_elapsed_ms": int(consumption.get("wait_elapsed_ms", 0) or 0),
        "consumed_source_node": str(consumption.get("source_node", "") or ""),
        "consumed_source_port": str(consumption.get("source_port", "") or ""),
        "consumed_source_op": str(consumption.get("source_op", "") or ""),
        "consumed_result_type": str(consumption.get("source_result_type", "") or ""),
        "consumed_watcher_name": str(consumption.get("source_watcher_name", "") or ""),
        "consumed_watcher_outcome": str(consumption.get("source_watcher_outcome", "") or ""),
        "detection_bus_v2_monitor": deepcopy(detection_bus_monitor_record),
        "detection_bus_v2_query_claim_enabled": bool(detection_bus_monitor_record),
        "detection_bus_v2_monitor_projection": deepcopy(
            detection_bus_monitor_record.get("projected_monitor_result", {})
            if isinstance(detection_bus_monitor_record.get("projected_monitor_result"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_projection_parity": deepcopy(
            detection_bus_monitor_record.get("projection_parity", {})
            if isinstance(detection_bus_monitor_record.get("projection_parity"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_projection_enabled": bool(
            ctx.detection_bus_v2_monitor_result_projection or ctx.detection_bus_v2_monitor_shadow_route_decision
        ),
        "detection_bus_v2_monitor_shadow_route_decision": deepcopy(
            detection_bus_monitor_record.get("shadow_route_decision", {})
            if isinstance(detection_bus_monitor_record.get("shadow_route_decision"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_legacy_route_decision": deepcopy(
            detection_bus_monitor_record.get("legacy_route_decision", {})
            if isinstance(detection_bus_monitor_record.get("legacy_route_decision"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_shadow_route_parity": deepcopy(
            detection_bus_monitor_record.get("shadow_route_parity", {})
            if isinstance(detection_bus_monitor_record.get("shadow_route_parity"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_shadow_route_enabled": bool(
            ctx.detection_bus_v2_monitor_shadow_route_decision
            or ctx.detection_bus_v2_monitor_controlled_route_feature_flag
            or ctx.detection_bus_v2_monitor_controlled_route_readiness_passed
            or ctx.detection_bus_v2_monitor_controlled_route_test_mode
        ),
        "detection_bus_v2_monitor_controlled_route_selection": deepcopy(
            detection_bus_monitor_record.get("controlled_route_selection", {})
            if isinstance(detection_bus_monitor_record.get("controlled_route_selection"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_controlled_route_feature_flag": bool(
            ctx.detection_bus_v2_monitor_controlled_route_feature_flag
        ),
        "detection_bus_v2_monitor_wait_event_projection": deepcopy(
            wait_dynamic_record.get("projected_monitor_result", {})
            if isinstance(wait_dynamic_record.get("projected_monitor_result"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_wait_event_projection_parity": deepcopy(
            wait_dynamic_record.get("projection_parity", {})
            if isinstance(wait_dynamic_record.get("projection_parity"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_wait_event_projection_enabled": bool(
            ctx.detection_bus_v2_monitor_wait_event_result_projection
            or ctx.detection_bus_v2_monitor_wait_event_guarded_ack
        ),
        "detection_bus_v2_monitor_wait_event_ack_eligibility": deepcopy(
            wait_dynamic_record.get("ack_eligibility", {})
            if isinstance(wait_dynamic_record.get("ack_eligibility"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_wait_event_ack": deepcopy(
            wait_dynamic_record.get("ack", {})
            if isinstance(wait_dynamic_record.get("ack"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_wait_event_guarded_ack_enabled": bool(
            wait_guarded_ack_enabled
        ),
        "detection_bus_v2_monitor_wait_event_shadow_route_decision": deepcopy(
            wait_dynamic_record.get("shadow_route_decision", {})
            if isinstance(wait_dynamic_record.get("shadow_route_decision"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_wait_event_legacy_route_decision": deepcopy(
            wait_dynamic_record.get("legacy_route_decision", {})
            if isinstance(wait_dynamic_record.get("legacy_route_decision"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_wait_event_shadow_route_parity": deepcopy(
            wait_dynamic_record.get("shadow_route_parity", {})
            if isinstance(wait_dynamic_record.get("shadow_route_parity"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_wait_event_shadow_route_enabled": bool(
            ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
            or wait_controlled_route_requested
        ),
        "detection_bus_v2_monitor_wait_event_controlled_route_selection": deepcopy(
            wait_dynamic_record.get("controlled_route_selection", {})
            if isinstance(wait_dynamic_record.get("controlled_route_selection"), dict)
            else {}
        ),
        "detection_bus_v2_monitor_wait_event_controlled_route_feature_flag": bool(
            ctx.detection_bus_v2_monitor_wait_event_controlled_route_feature_flag
        ),
        "detection_bus_v2_monitor_wait_event_controlled_route_budget_remaining": int(
            ctx.wait_event_controlled_route_budget_remaining
        ),
        "detection_bus_v2_monitor_wait_event_controlled_route_fault_injection": str(
            ctx.wait_event_controlled_route_fault_injection
        ),
    }
    if detection_bus_monitor_record:
        ctx.logs.append(
            f"[DETECTION_BUS] {ctx.current} monitor_query_claim "
            f"candidate={(detection_bus_monitor_record.get('candidate') or {}).get('event_id', '-') or '-'} "
            f"claim_ok={bool((detection_bus_monitor_record.get('claim') or {}).get('ok', False))} "
            f"event_found_parity={detection_bus_monitor_record.get('event_found_parity')} "
            f"legacy_authoritative=True ack_enabled={detection_bus_monitor_record.get('ack_enabled')} "
            f"ack_ok={detection_bus_monitor_record.get('ack_succeeded')} "
            f"ack_skip={detection_bus_monitor_record.get('ack_skip_reason') or '-'} "
            f"projection_enabled={detection_bus_monitor_record.get('result_projection_enabled')} "
            f"projection_parity={(detection_bus_monitor_record.get('projection_parity') or {}).get('matched', '-')} "
            f"shadow_route_enabled={detection_bus_monitor_record.get('shadow_route_decision_enabled')} "
            f"shadow_route_parity={(detection_bus_monitor_record.get('shadow_route_parity') or {}).get('matched', '-')} "
            f"controlled_route_applied={(detection_bus_monitor_record.get('controlled_route_selection') or {}).get('route_applied', False)} "
            f"controlled_fallback={(detection_bus_monitor_record.get('controlled_route_selection') or {}).get('fallback_reason', '-') or '-'}"
        )
    consumption_detail = (
        f"source={consumption.get('source_node') or '-'}:{consumption.get('source_op') or '-'} "
        f"watcher={consumption.get('source_watcher_name') or '-'} "
        f"freshness_gate_accepted={consumption.get('freshness_gate_accepted')} "
        f"consumption_accepted={consumption.get('accepted')} "
        f"consumption_reason={consumption.get('rejection_reason') or '-'} "
        f"terminal_reason={consumption.get('terminal_reason') or '-'} "
        f"wait_attempted={consumption.get('wait_attempted')} wait_elapsed_ms={consumption.get('wait_elapsed_ms')}"
    )
    if node.op == "monitor_poll_once":
        detail = f"event_found={event_found} monitor={node.params.get('monitor_name', ctx.current)} {scope_detail} {consumption_detail}"
        ctx.logs.append(f"[MONITOR] {ctx.current} poll_once {detail}")
    else:
        detail = f"event_found={event_found} timeout_ms={timeout_ms} interval_ms={interval_ms} monitor={node.params.get('monitor_name', ctx.current)} {scope_detail} {consumption_detail}"
        ctx.logs.append(f"[MONITOR] {ctx.current} wait_event {detail} outcome={outcome}")
    return _StepResult(outcome=outcome, detail=detail, controlled_route_next_node_override=controlled_route_next_node_override)


def _claim_poll_event(
    ctx: _RunnerContext, node: RuntimeNode, recognition: dict[str, Any], event_found: bool,
    source_node_filter: str, source_op_filter: str, effective_scope: str,
) -> dict[str, Any]:
    detection_bus_monitor_record: dict[str, Any] = {}
    if (
        ctx.detection_bus_v2 is not None
        and bool(
            ctx.detection_bus_v2_monitor_query_claim
            or ctx.detection_bus_v2_monitor_ack_on_legacy_accept
            or ctx.detection_bus_v2_monitor_result_projection
            or ctx.detection_bus_v2_monitor_shadow_route_decision
            or ctx.detection_bus_v2_monitor_controlled_route_feature_flag
            or ctx.detection_bus_v2_monitor_controlled_route_readiness_passed
            or ctx.detection_bus_v2_monitor_controlled_route_test_mode
        )
        and node.op == "monitor_poll_once"
    ):
        query_exception = ""
        try:
            if ctx.controlled_route_fault_injection == "bus_internal_exception":
                raise RuntimeError("fault_injected_detection_bus_query_exception")
            query_result = ctx.detection_bus_v2.query(
                run_id=str(ctx.control.run_id or ""),
                scope=effective_scope or None,
                state=str(ctx.state_machine.current_state or "default"),
                source_node=source_node_filter or None,
                source_op=source_op_filter or None,
                source_type="watcher",
                matched=True,
                require_point=True,
                active_only=True,
                unclaimed_only=True,
            )
        except Exception as exc:  # controlled fail-closed boundary
            query_exception = f"{type(exc).__name__}: {exc}"
            query_result = {
                "ok": False,
                "operation": "query",
                "run_id": str(ctx.control.run_id or ""),
                "candidate_count": 0,
                "rejected_count": 0,
                "latest_candidate_event_id": "",
                "candidates": [],
                "rejections": [],
                "reason": "detection_bus_internal_exception",
                "error": query_exception,
            }
        candidates = query_result.get("candidates") if isinstance(query_result.get("candidates"), list) else []
        candidate = dict(candidates[-1]) if candidates and isinstance(candidates[-1], dict) else {}
        claim_result: dict[str, Any] = {}
        claim_exception = ""
        if candidate:
            claim_scope = str(candidate.get("scope", effective_scope) or effective_scope)
            if ctx.controlled_route_fault_injection == "scope_changed_before_claim":
                claim_scope = f"{claim_scope}__fault_scope_changed"
            try:
                claim_result = ctx.detection_bus_v2.claim(
                    str(candidate.get("event_id", "")),
                    consumer_id=f"monitor:{ctx.current}",
                    run_id=str(ctx.control.run_id or ""),
                    scope=claim_scope,
                )
            except Exception as exc:  # controlled fail-closed boundary
                claim_exception = f"{type(exc).__name__}: {exc}"
                claim_result = {
                    "ok": False,
                    "operation": "claim",
                    "reason": "detection_bus_internal_exception",
                    "event_id": str(candidate.get("event_id", "")),
                    "consumer_id": f"monitor:{ctx.current}",
                    "error": claim_exception,
                }
        bus_event_found = bool(candidate) and bool(claim_result.get("ok", False))
        candidate_payload = candidate.get("payload") if isinstance(candidate.get("payload"), dict) else {}
        legacy_metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        legacy_event_id = str(
            recognition.get("event_id", "")
            or recognition.get("detection_event_id", "")
            or legacy_metadata.get("detection_event_id", "")
            or legacy_metadata.get("event_id", "")
            or ""
        )
        candidate_legacy_event_id = str(candidate_payload.get("legacy_event_id", "") or "")
        legacy_provenance_matches = bool(legacy_event_id) and candidate_legacy_event_id == legacy_event_id

        # V4.31.2: multi-template claims require selected-template identity parity
        # before a guarded ack may be issued.  The check is inert for every
        # other watcher source so the V4.30.x single-template contract remains
        # byte-for-byte compatible at the ack-criteria surface.
        multi_template_identity_required = source_op_filter == "watcher_multi_template_match"
        legacy_candidates = recognition.get("candidates") if isinstance(recognition.get("candidates"), list) else []
        legacy_matched_index = int(
            recognition.get("matched_index", -1)
            if recognition.get("matched_index") is not None
            else -1
        )
        legacy_template_priority = int(recognition.get("template_priority", 0) or 0)
        if legacy_template_priority == 0 and 0 <= legacy_matched_index < len(legacy_candidates):
            selected_candidate = (
                legacy_candidates[legacy_matched_index]
                if isinstance(legacy_candidates[legacy_matched_index], dict)
                else {}
            )
            legacy_template_priority = int(selected_candidate.get("priority", 0) or 0)
        candidate_matched_index = int(
            candidate_payload.get("matched_index", -1)
            if candidate_payload.get("matched_index") is not None
            else -1
        )
        selected_template_identity_checks = {
            "matched_template": bool(str(recognition.get("matched_template", "") or ""))
            and str(recognition.get("matched_template", "") or "")
            == str(candidate_payload.get("matched_template", "") or ""),
            "matched_index": legacy_matched_index == candidate_matched_index,
            "selection_mode": str(recognition.get("selection_mode", "") or "")
            == str(candidate_payload.get("selection_mode", "") or ""),
            "template_priority": legacy_template_priority
            == int(candidate_payload.get("template_priority", 0) or 0),
            "candidate_count": len(legacy_candidates)
            == int(candidate_payload.get("candidate_count", 0) or 0),
        }
        selected_template_identity_matches = (
            all(selected_template_identity_checks.values())
            if multi_template_identity_required
            else True
        )
        detection_bus_monitor_record = {
            "schema_version": (
                "detection_bus_monitor_query_claim_result_v0_6"
                if bool(ctx.controlled_route_fault_injection)
                else "detection_bus_monitor_query_claim_result_v0_5"
                if bool(
                    ctx.detection_bus_v2_monitor_controlled_route_feature_flag
                    or ctx.detection_bus_v2_monitor_controlled_route_readiness_passed
                    or ctx.detection_bus_v2_monitor_controlled_route_test_mode
                )
                else "detection_bus_monitor_query_claim_result_v0_4"
                if bool(ctx.detection_bus_v2_monitor_shadow_route_decision)
                else "detection_bus_monitor_query_claim_result_v0_3"
                if bool(ctx.detection_bus_v2_monitor_result_projection)
                else "detection_bus_monitor_query_claim_result_v0_2"
                if bool(ctx.detection_bus_v2_monitor_ack_on_legacy_accept)
                else "detection_bus_monitor_query_claim_result_v0_1"
            ),
            "monitor_node": str(ctx.current),
            "monitor_op": str(node.op),
            "consumer_id": f"monitor:{ctx.current}",
            "query": dict(query_result),
            "candidate": candidate,
            "claim": dict(claim_result),
            "detection_bus_event_found": bus_event_found,
            "legacy_event_found": bool(event_found),
            "event_found_parity": bool(bus_event_found) == bool(event_found),
            "legacy_event_id": legacy_event_id,
            "candidate_legacy_event_id": candidate_legacy_event_id,
            "legacy_provenance_matches": legacy_provenance_matches,
            "selected_template_identity_required": multi_template_identity_required,
            "selected_template_identity_checks": dict(selected_template_identity_checks),
            "selected_template_identity_matches": selected_template_identity_matches,
            "legacy_monitor_authoritative": True,
            "monitor_routes_from_detection_bus": False,
            "action_target_consumes_detection_bus": False,
            "ack_policy": "legacy_accept" if bool(ctx.detection_bus_v2_monitor_ack_on_legacy_accept) else "disabled",
            "ack_enabled": bool(ctx.detection_bus_v2_monitor_ack_on_legacy_accept),
            "ack_attempted": False,
            "ack_succeeded": False,
            "ack_skip_reason": "pending_legacy_consumption"
            if bool(ctx.detection_bus_v2_monitor_ack_on_legacy_accept)
            else "ack_disabled",
            "ack": {},
            "result_projection_enabled": bool(
                ctx.detection_bus_v2_monitor_result_projection or ctx.detection_bus_v2_monitor_shadow_route_decision
            ),
            "projected_monitor_result": {},
            "projection_parity": {},
            "shadow_route_decision_enabled": bool(ctx.detection_bus_v2_monitor_shadow_route_decision),
            "shadow_route_decision": {},
            "legacy_route_decision": {},
            "shadow_route_parity": {},
            "controlled_route_feature_flag_enabled": bool(ctx.detection_bus_v2_monitor_controlled_route_feature_flag),
            "controlled_route_readiness_passed": bool(ctx.detection_bus_v2_monitor_controlled_route_readiness_passed),
            "controlled_route_test_mode": bool(ctx.detection_bus_v2_monitor_controlled_route_test_mode),
            "controlled_route_fault_injection": ctx.controlled_route_fault_injection,
            "detection_bus_query_exception": query_exception,
            "detection_bus_claim_exception": claim_exception,
            "controlled_route_selection": {},
        }
        ctx.emit_runtime_event(
            "detection_bus_v2_monitor_query_claim",
            node_id=ctx.current,
            detail=(
                f"candidate={candidate.get('event_id', '') or '-'} "
                f"claim_ok={bool(claim_result.get('ok', False))} "
                f"legacy_event_found={bool(event_found)} parity={detection_bus_monitor_record['event_found_parity']}"
            ),
            state=str(ctx.control.state),
        )
    return detection_bus_monitor_record


def _settle_wait_event(
    ctx: _RunnerContext, node: RuntimeNode, consumption: dict[str, Any], outcome: str,
    effective_scope: str, wait_dynamic_record: dict[str, Any],
    wait_guarded_ack_enabled: bool, wait_controlled_route_requested: bool,
    _release_wait_dynamic_shadow: Callable[..., None],
) -> str | None:
    controlled_route_next_node_override = None
    if wait_dynamic_record and wait_guarded_ack_enabled:
        wait_candidate = (
            wait_dynamic_record.get("candidate")
            if isinstance(wait_dynamic_record.get("candidate"), dict)
            else {}
        )
        wait_claim_record = (
            wait_dynamic_record.get("claim")
            if isinstance(wait_dynamic_record.get("claim"), dict)
            else {}
        )
        wait_projection = (
            wait_dynamic_record.get("projected_monitor_result")
            if isinstance(wait_dynamic_record.get("projected_monitor_result"), dict)
            else {}
        )
        wait_projection_parity = (
            wait_dynamic_record.get("projection_parity")
            if isinstance(wait_dynamic_record.get("projection_parity"), dict)
            else {}
        )
        ack_fault = str(
            ctx.detection_bus_v2_monitor_wait_event_guarded_ack_fault_injection or ""
        ).strip()
        eligibility_snapshot_now = None
        if ack_fault == "event_expired_before_ack" and wait_candidate:
            eligibility_snapshot_now = float(
                wait_candidate.get("expires_at_monotonic", 0.0) or 0.0
            ) + 0.001
        wait_snapshot = ctx.detection_bus_v2.snapshot(
            now_monotonic=eligibility_snapshot_now
        ) if eligibility_snapshot_now is not None else ctx.detection_bus_v2.snapshot()
        wait_ack_eligibility = evaluate_wait_event_guarded_ack_eligibility(
            enabled=True,
            candidate=wait_candidate,
            claim=wait_claim_record,
            projection=wait_projection,
            projection_parity=wait_projection_parity,
            legacy_consumption=consumption,
            detection_bus_snapshot=wait_snapshot,
            run_id=str(ctx.control.run_id or ""),
            effective_scope=effective_scope,
            active_state=str(ctx.state_machine.current_state or "default"),
            fault_injection=ack_fault,
        )
        wait_ack_allowed = bool(wait_ack_eligibility.get("eligible", False))
        wait_ack_result: dict[str, Any] = {}
        wait_ack_skip_reason = str(
            wait_ack_eligibility.get("skip_reason", "") or ""
        )
        if wait_ack_allowed:
            wait_dynamic_record["ack_attempted"] = True
            try:
                if ack_fault == "ack_internal_exception":
                    raise RuntimeError("fault_injected_wait_event_ack_exception")
                wait_ack_result = ctx.detection_bus_v2.ack(
                    str(wait_claim_record.get("event_id", "")),
                    claim_id=str(wait_claim_record.get("claim_id", "")),
                    consumer_id=str(wait_claim_record.get("consumer_id", "")),
                    run_id=str(ctx.control.run_id or ""),
                    status="wait_event_projection_guarded_consumed",
                )
            except Exception as exc:  # controlled fail-closed boundary
                wait_ack_result = {
                    "ok": False,
                    "operation": "ack",
                    "reason": "detection_bus_internal_exception",
                    "event_id": str(wait_claim_record.get("event_id", "")),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            wait_ack_skip_reason = (
                ""
                if bool(wait_ack_result.get("ok", False))
                else str(wait_ack_result.get("reason", "ack_failed") or "ack_failed")
            )
        wait_ack_succeeded = bool(wait_ack_result.get("ok", False))
        wait_dynamic_record.update(
            {
                "ack_eligibility": deepcopy(wait_ack_eligibility),
                "ack_allowed": wait_ack_allowed,
                "ack": deepcopy(wait_ack_result),
                "ack_succeeded": wait_ack_succeeded,
                "ack_skip_reason": wait_ack_skip_reason,
            }
        )
        if wait_projection:
            wait_projection["ack_attempted"] = bool(
                wait_dynamic_record.get("ack_attempted", False)
            )
            wait_projection["acked"] = wait_ack_succeeded
            wait_projection["terminal_status"] = (
                "acked" if wait_ack_succeeded else "projected"
            )
            wait_projection["terminal_reason"] = (
                "wait_event_guarded_ack_succeeded"
                if wait_ack_succeeded
                else wait_ack_skip_reason or "wait_event_guarded_ack_not_allowed"
            )
            wait_dynamic_record["projected_monitor_result"] = deepcopy(wait_projection)
        # An accepted ack owns the terminal claim. Keep its bus record for
        # duplicate-consumption diagnostics, as in the poll_once path.
        if not wait_ack_succeeded:
            _release_wait_dynamic_shadow(
                wait_ack_skip_reason or "wait_event_guarded_ack_not_allowed",
                abandon=False,
            )
        ctx.emit_runtime_event(
            "detection_bus_v2_monitor_wait_event_guarded_ack",
            node_id=ctx.current,
            detail=(
                f"eligible={wait_ack_allowed} "
                f"ack_ok={wait_ack_succeeded} "
                f"legacy_outcome={consumption.get('monitor_outcome', '') or '-'} "
                f"skip={wait_ack_skip_reason or '-'} "
                "authoritative=False routing_enabled=False"
            ),
            state=str(ctx.control.state),
        )

    if wait_dynamic_record and bool(
        ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
        or wait_controlled_route_requested
    ):
        wait_projection = (
            wait_dynamic_record.get("projected_monitor_result")
            if isinstance(wait_dynamic_record.get("projected_monitor_result"), dict)
            else {}
        )
        wait_ack_succeeded = bool(wait_dynamic_record.get("ack_succeeded", False))
        wait_shadow_decision: dict[str, Any] = {}
        wait_legacy_decision = _route_snapshot_for_monitor_outcome(
            plan=ctx.plan,
            monitor_node=node,
            outcome=str(consumption.get("monitor_outcome", outcome) or outcome),
            source_of_truth="legacy_monitor_wait_event_consumption",
            authoritative=True,
        )
        wait_shadow_parity: dict[str, Any] = {}
        wait_shadow_skip_reason = ""
        if not wait_ack_succeeded:
            wait_shadow_skip_reason = "guarded_ack_not_succeeded"
        elif not wait_projection:
            wait_shadow_skip_reason = "projection_unavailable"
        elif not bool(wait_projection.get("read_only", False)):
            wait_shadow_skip_reason = "projection_not_read_only"
        elif bool(wait_projection.get("authoritative", True)):
            wait_shadow_skip_reason = "projection_authoritative"
        else:
            wait_shadow_decision = _build_detection_bus_monitor_wait_event_shadow_route_decision(
                plan=ctx.plan,
                monitor_node=node,
                projection=wait_projection,
            )
            wait_shadow_parity = _compare_wait_event_shadow_route_to_legacy(
                shadow_decision=wait_shadow_decision,
                legacy_decision=wait_legacy_decision,
            )
        wait_dynamic_record.update({
            "shadow_route_decision": deepcopy(wait_shadow_decision),
            "legacy_route_decision": deepcopy(wait_legacy_decision),
            "shadow_route_parity": deepcopy(wait_shadow_parity),
            "shadow_route_available": bool(wait_shadow_decision.get("route_available", False)),
            "shadow_route_skip_reason": wait_shadow_skip_reason,
            "shadow_route_applied": False,
            "monitor_routes_from_shadow_decision": False,
            "action_target_consumes_shadow_decision": False,
        })
        ctx.emit_runtime_event(
            "detection_bus_v2_monitor_wait_event_shadow_route_decision",
            node_id=ctx.current,
            detail=(
                f"available={bool(wait_shadow_decision.get('route_available', False))} "
                f"parity={wait_shadow_parity.get('matched', False)} "
                f"legacy_outcome={consumption.get('monitor_outcome', '') or '-'} "
                f"skip={wait_shadow_skip_reason or '-'} "
                "read_only=True authoritative=False route_applied=False"
            ),
            state=str(ctx.control.state),
        )

    if wait_dynamic_record and wait_controlled_route_requested:
        wait_projection = (
            wait_dynamic_record.get("projected_monitor_result")
            if isinstance(wait_dynamic_record.get("projected_monitor_result"), dict)
            else {}
        )
        wait_shadow_decision = (
            wait_dynamic_record.get("shadow_route_decision")
            if isinstance(wait_dynamic_record.get("shadow_route_decision"), dict)
            else {}
        )
        wait_projection_parity = (
            wait_dynamic_record.get("projection_parity")
            if isinstance(wait_dynamic_record.get("projection_parity"), dict)
            else {}
        )
        wait_shadow_parity = (
            wait_dynamic_record.get("shadow_route_parity")
            if isinstance(wait_dynamic_record.get("shadow_route_parity"), dict)
            else {}
        )
        selection_projection = deepcopy(wait_projection)
        selection_projection_parity = deepcopy(wait_projection_parity)
        selection_shadow_decision = deepcopy(wait_shadow_decision)
        selection_shadow_parity = deepcopy(wait_shadow_parity)
        selection_ack_succeeded = bool(wait_dynamic_record.get("ack_succeeded", False))
        if ctx.wait_event_controlled_route_fault_injection == "projection_last_moment_drift":
            selection_projection["terminal_status"] = "projected"
            selection_projection["acked"] = False
        elif ctx.wait_event_controlled_route_fault_injection == "ack_last_moment_drift":
            selection_ack_succeeded = False

        wait_controlled_selection = _build_detection_bus_monitor_wait_event_controlled_route_selection(
            shadow_decision=selection_shadow_decision,
            projection=selection_projection,
            projection_parity=selection_projection_parity,
            shadow_route_parity=selection_shadow_parity,
            legacy_consumption=consumption,
            ack_succeeded=selection_ack_succeeded,
            feature_flag_enabled=bool(
                ctx.detection_bus_v2_monitor_wait_event_controlled_route_feature_flag
            ),
            readiness_gate_passed=bool(
                ctx.detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed
            ),
            test_mode=bool(
                ctx.detection_bus_v2_monitor_wait_event_controlled_route_test_mode
            ),
            dry_run_only=ctx.input_executor is None,
            route_budget_limit=ctx.wait_event_controlled_route_budget_limit,
            route_budget_remaining=ctx.wait_event_controlled_route_budget_remaining,
        )
        wait_controlled_selection.update({
            "fault_injection": ctx.wait_event_controlled_route_fault_injection,
            "fault_injection_test_only": bool(ctx.wait_event_controlled_route_fault_injection),
            "commit_attempted": False,
            "commit_succeeded": False,
            "rollback_performed": False,
            "rollback_reason": "",
            "rollback_stage": "",
            "rollback_to_legacy": False,
            "route_budget_refunded": 0,
        })
        if bool(wait_controlled_selection.get("route_applied", False)):
            wait_controlled_selection["commit_attempted"] = True
            rollback_reason = ""
            rollback_stage = ""
            selected_edge_id = str(wait_controlled_selection.get("selected_edge_id", "") or "")
            selected_dst = str(wait_controlled_selection.get("selected_dst_node", "") or "")
            if ctx.wait_event_controlled_route_fault_injection == "route_identity_tampered":
                wait_controlled_selection["selected_edge_id"] = "fault_tampered_edge"
                selected_edge_id = "fault_tampered_edge"
            elif ctx.wait_event_controlled_route_fault_injection == "controlled_selection_corrupted":
                wait_controlled_selection["selected_dst_node"] = "fault_corrupted_destination"
                selected_dst = "fault_corrupted_destination"

            try:
                if ctx.wait_event_controlled_route_fault_injection == "detection_bus_internal_exception":
                    raise RuntimeError("fault injected controlled-route internal exception")
                if ctx.wait_event_controlled_route_fault_injection == "pre_commit_exception":
                    rollback_reason = "controlled_route_pre_commit_exception"
                    rollback_stage = "pre_commit"
                elif ctx.wait_event_controlled_route_fault_injection == "selected_destination_invalidated":
                    rollback_reason = "selected_destination_invalidated"
                    rollback_stage = "destination_validation"
                elif ctx.wait_event_controlled_route_fault_injection == "controlled_selection_corrupted":
                    rollback_reason = "controlled_selection_corrupted"
                    rollback_stage = "identity_validation"
                elif selected_dst not in ctx.nodes:
                    rollback_reason = "selected_destination_missing"
                    rollback_stage = "destination_validation"
                elif (
                    selected_edge_id != str(wait_shadow_decision.get("selected_edge_id", "") or "")
                    or selected_dst != str(wait_shadow_decision.get("selected_dst_node", "") or "")
                    or selected_edge_id != str(wait_legacy_decision.get("selected_edge_id", "") or "")
                    or selected_dst != str(wait_legacy_decision.get("selected_dst_node", "") or "")
                ):
                    rollback_reason = (
                        "controlled_selection_corrupted"
                        if ctx.wait_event_controlled_route_fault_injection == "controlled_selection_corrupted"
                        else "route_identity_mismatch"
                    )
                    rollback_stage = "identity_validation"
                elif ctx.wait_event_controlled_route_fault_injection == "route_budget_debit_exception":
                    rollback_reason = "route_budget_debit_exception"
                    rollback_stage = "budget_debit"
                else:
                    controlled_route_next_node_override = selected_dst or None
                    if ctx.wait_event_controlled_route_fault_injection == "post_selection_commit_exception":
                        controlled_route_next_node_override = None
                        rollback_reason = "post_selection_commit_exception"
                        rollback_stage = "post_selection_commit"
                    else:
                        ctx.wait_event_controlled_route_budget_remaining = max(
                            0,
                            ctx.wait_event_controlled_route_budget_remaining
                            - int(wait_controlled_selection.get("route_budget_consumed", 0) or 0),
                        )
                        wait_controlled_selection["commit_succeeded"] = True
            except Exception as exc:  # controlled route fail-closed boundary
                controlled_route_next_node_override = None
                rollback_reason = "detection_bus_internal_exception"
                rollback_stage = "controlled_route_commit"
                wait_controlled_selection["commit_exception"] = f"{type(exc).__name__}: {exc}"

            if rollback_reason:
                consumed = int(wait_controlled_selection.get("route_budget_consumed", 0) or 0)
                controlled_route_next_node_override = None
                wait_controlled_selection.update({
                    "eligible": False,
                    "route_applied": False,
                    "route_source": "legacy_monitor",
                    "selected_edge_id": "",
                    "selected_src_port": "",
                    "selected_dst_node": "",
                    "selected_dst_port": "",
                    "fallback_to_legacy": True,
                    "fallback_reason": rollback_reason,
                    "route_budget_consumed": 0,
                    "route_budget_remaining_after": int(ctx.wait_event_controlled_route_budget_remaining),
                    "commit_succeeded": False,
                    "rollback_performed": True,
                    "rollback_reason": rollback_reason,
                    "rollback_stage": rollback_stage,
                    "rollback_to_legacy": True,
                    "route_budget_refunded": consumed,
                    "monitor_route_selected_from_detection_bus": False,
                })
                ctx.emit_runtime_event(
                    "detection_bus_v2_monitor_wait_event_controlled_route_rollback",
                    node_id=ctx.current,
                    detail=(
                        f"fault={ctx.wait_event_controlled_route_fault_injection or '-'} "
                        f"stage={rollback_stage or '-'} reason={rollback_reason} "
                        "fallback=legacy_monitor budget_preserved=True"
                    ),
                    state=str(ctx.control.state),
                )
        wait_dynamic_record["controlled_route_fault_injection"] = ctx.wait_event_controlled_route_fault_injection
        wait_dynamic_record["controlled_route_selection"] = deepcopy(
            wait_controlled_selection
        )
        ctx.emit_runtime_event(
            "detection_bus_v2_monitor_wait_event_controlled_route_selection",
            node_id=ctx.current,
            detail=(
                f"feature_flag={wait_controlled_selection.get('feature_flag_enabled')} "
                f"readiness={wait_controlled_selection.get('readiness_gate_passed')} "
                f"test_mode={wait_controlled_selection.get('test_mode')} "
                f"budget={wait_controlled_selection.get('route_budget_remaining_before')} "
                f"applied={wait_controlled_selection.get('route_applied')} "
                f"route_source={wait_controlled_selection.get('route_source')} "
                f"fallback={wait_controlled_selection.get('fallback_reason') or '-'}"
            ),
            state=str(ctx.control.state),
        )
    return controlled_route_next_node_override


def _settle_polled_event(
    ctx: _RunnerContext, node: RuntimeNode, consumption: dict[str, Any], outcome: str,
    gate: dict[str, Any], recognition: dict[str, Any], detection_bus_monitor_record: dict[str, Any],
) -> str | None:
    controlled_route_next_node_override = None
    legacy_consumption_accepted = bool(consumption.get("accepted", False))
    claim_record = detection_bus_monitor_record.get("claim") if isinstance(detection_bus_monitor_record.get("claim"), dict) else {}
    claim_succeeded = bool(claim_record.get("ok", False))
    provenance_matches = bool(detection_bus_monitor_record.get("legacy_provenance_matches", False))
    event_found_parity = bool(detection_bus_monitor_record.get("event_found_parity", False))
    ack_criteria = {
        "ack_enabled": bool(ctx.detection_bus_v2_monitor_ack_on_legacy_accept),
        "claim_succeeded": claim_succeeded,
        "legacy_consumption_accepted": legacy_consumption_accepted,
        "legacy_provenance_matches": provenance_matches,
        "event_found_parity": event_found_parity,
    }
    if bool(detection_bus_monitor_record.get("selected_template_identity_required", False)):
        ack_criteria["selected_template_identity_matches"] = bool(
            detection_bus_monitor_record.get("selected_template_identity_matches", False)
        )
    ack_allowed = all(ack_criteria.values())
    ack_result: dict[str, Any] = {}
    ack_skip_reason = ""
    if ack_allowed:
        detection_bus_monitor_record["ack_attempted"] = True
        try:
            if ctx.controlled_route_fault_injection == "ack_lost":
                ack_result = {
                    "ok": False,
                    "operation": "ack",
                    "reason": "fault_injected_ack_lost",
                    "event_id": str(claim_record.get("event_id", "")),
                }
            else:
                ack_now = None
                if ctx.controlled_route_fault_injection == "event_expired_before_ack":
                    candidate_record = (
                        detection_bus_monitor_record.get("candidate")
                        if isinstance(detection_bus_monitor_record.get("candidate"), dict)
                        else {}
                    )
                    ack_now = float(candidate_record.get("expires_at_monotonic", 0.0) or 0.0) + 0.001
                ack_result = ctx.detection_bus_v2.ack(
                    str(claim_record.get("event_id", "")),
                    claim_id=str(claim_record.get("claim_id", "")),
                    consumer_id=str(claim_record.get("consumer_id", f"monitor:{ctx.current}")),
                    run_id=str(ctx.control.run_id or ""),
                    now_monotonic=ack_now,
                    status="legacy_monitor_consumed",
                )
        except Exception as exc:  # controlled fail-closed boundary
            ack_result = {
                "ok": False,
                "operation": "ack",
                "reason": "detection_bus_internal_exception",
                "event_id": str(claim_record.get("event_id", "")),
                "error": f"{type(exc).__name__}: {exc}",
            }
        ack_skip_reason = "" if bool(ack_result.get("ok", False)) else str(ack_result.get("reason", "ack_failed") or "ack_failed")
    elif not bool(ctx.detection_bus_v2_monitor_ack_on_legacy_accept):
        ack_skip_reason = "ack_disabled"
    elif not claim_succeeded:
        ack_skip_reason = "claim_not_succeeded"
    elif not legacy_consumption_accepted:
        ack_skip_reason = "legacy_consumption_not_accepted"
    elif not provenance_matches:
        ack_skip_reason = "legacy_provenance_mismatch"
    elif not event_found_parity:
        ack_skip_reason = "event_found_parity_mismatch"
    elif bool(detection_bus_monitor_record.get("selected_template_identity_required", False)) and not bool(
        detection_bus_monitor_record.get("selected_template_identity_matches", False)
    ):
        ack_skip_reason = "selected_template_identity_mismatch"
    else:
        ack_skip_reason = "ack_not_allowed"
    detection_bus_monitor_record.update({
        "legacy_consumption": dict(consumption),
        "legacy_consumption_accepted": legacy_consumption_accepted,
        "ack_gate_stage": "after_legacy_consumption_finalized",
        "ack_criteria": ack_criteria,
        "ack_allowed": ack_allowed,
        "ack": dict(ack_result),
        "ack_succeeded": bool(ack_result.get("ok", False)),
        "ack_skip_reason": ack_skip_reason,
    })
    if bool(ctx.detection_bus_v2_monitor_ack_on_legacy_accept):
        ctx.emit_runtime_event(
            "detection_bus_v2_monitor_ack_on_legacy_accept",
            node_id=ctx.current,
            detail=(
                f"ack_allowed={ack_allowed} ack_ok={bool(ack_result.get('ok', False))} "
                f"legacy_consumption_accepted={legacy_consumption_accepted} "
                f"provenance_matches={provenance_matches} skip={ack_skip_reason or '-'}"
            ),
            state=str(ctx.control.state),
        )
    if bool(
        ctx.detection_bus_v2_monitor_result_projection
        or ctx.detection_bus_v2_monitor_shadow_route_decision
        or ctx.detection_bus_v2_monitor_controlled_route_feature_flag
        or ctx.detection_bus_v2_monitor_controlled_route_readiness_passed
        or ctx.detection_bus_v2_monitor_controlled_route_test_mode
    ):
        projection = _build_detection_bus_monitor_result_projection(
            monitor_node=node,
            candidate=detection_bus_monitor_record.get("candidate")
            if isinstance(detection_bus_monitor_record.get("candidate"), dict)
            else {},
            claim=claim_record,
            ack=ack_result,
            bus_event_found=bool(detection_bus_monitor_record.get("detection_bus_event_found", False)),
            ack_skip_reason=ack_skip_reason,
        )
        projection_parity = _compare_detection_bus_projection_to_legacy_monitor(
            projection=projection,
            legacy_recognition=recognition,
            legacy_consumption=consumption,
            active_scope=str(gate.get("active_scope", "") or ctx.state_machine.active_scope or "inline"),
        )
        if ctx.controlled_route_fault_injection == "projection_parity_mismatch":
            projection_checks = dict(projection_parity.get("checks", {}))
            projection_checks["score"] = False
            projection_parity.update({
                "matched": False,
                "checks": projection_checks,
                "passed": sum(1 for value in projection_checks.values() if value),
                "total": len(projection_checks),
                "failed_fields": [key for key, value in projection_checks.items() if not value],
                "fault_injection": ctx.controlled_route_fault_injection,
            })
        detection_bus_monitor_record["projected_monitor_result"] = deepcopy(projection)
        detection_bus_monitor_record["projection_parity"] = deepcopy(projection_parity)
        ctx.emit_runtime_event(
            "detection_bus_v2_monitor_result_projection",
            node_id=ctx.current,
            detail=(
                f"matched={projection_parity.get('matched')} "
                f"parity={projection_parity.get('passed')}/{projection_parity.get('total')} "
                "authoritative=False routing_enabled=False"
            ),
            state=str(ctx.control.state),
        )
    if bool(
        ctx.detection_bus_v2_monitor_shadow_route_decision
        or ctx.detection_bus_v2_monitor_controlled_route_feature_flag
        or ctx.detection_bus_v2_monitor_controlled_route_readiness_passed
        or ctx.detection_bus_v2_monitor_controlled_route_test_mode
    ):
        projection_for_route = (
            detection_bus_monitor_record.get("projected_monitor_result")
            if isinstance(detection_bus_monitor_record.get("projected_monitor_result"), dict)
            else {}
        )
        shadow_route = _build_detection_bus_monitor_shadow_route_decision(
            plan=ctx.plan,
            monitor_node=node,
            projection=projection_for_route,
        )
        legacy_route = _route_snapshot_for_monitor_outcome(
            plan=ctx.plan,
            monitor_node=node,
            outcome=str(outcome or ""),
            source_of_truth="legacy_monitor_outcome",
            authoritative=True,
        )
        shadow_route_parity = _compare_detection_bus_shadow_route_to_legacy(
            shadow_decision=shadow_route,
            legacy_decision=legacy_route,
            projection_variant=str(projection_for_route.get("projection_variant", "") or "template"),
        )
        if ctx.controlled_route_fault_injection == "shadow_route_parity_mismatch":
            shadow_checks = dict(shadow_route_parity.get("checks", {}))
            shadow_checks["selected_dst_node"] = False
            shadow_route_parity.update({
                "matched": False,
                "checks": shadow_checks,
                "passed": sum(1 for value in shadow_checks.values() if value),
                "total": len(shadow_checks),
                "failed_fields": [key for key, value in shadow_checks.items() if not value],
                "fault_injection": ctx.controlled_route_fault_injection,
            })
        detection_bus_monitor_record["shadow_route_decision"] = deepcopy(shadow_route)
        detection_bus_monitor_record["legacy_route_decision"] = deepcopy(legacy_route)
        detection_bus_monitor_record["shadow_route_parity"] = deepcopy(shadow_route_parity)
        ctx.emit_runtime_event(
            "detection_bus_v2_monitor_shadow_route_decision",
            node_id=ctx.current,
            detail=(
                f"shadow={shadow_route.get('outcome')}->{shadow_route.get('selected_dst_node') or '-'} "
                f"legacy={legacy_route.get('outcome')}->{legacy_route.get('selected_dst_node') or '-'} "
                f"matched={shadow_route_parity.get('matched')} "
                f"parity={shadow_route_parity.get('passed')}/{shadow_route_parity.get('total')} "
                "authoritative=False route_applied=False"
            ),
            state=str(ctx.control.state),
        )
        controlled_requested = bool(
            ctx.detection_bus_v2_monitor_controlled_route_feature_flag
            or ctx.detection_bus_v2_monitor_controlled_route_readiness_passed
            or ctx.detection_bus_v2_monitor_controlled_route_test_mode
        )
        if controlled_requested:
            controlled_selection = _build_detection_bus_monitor_controlled_route_selection(
                shadow_decision=shadow_route,
                projection_parity=projection_parity,
                shadow_route_parity=shadow_route_parity,
                ack_succeeded=bool(detection_bus_monitor_record.get("ack_succeeded", False)),
                feature_flag_enabled=bool(ctx.detection_bus_v2_monitor_controlled_route_feature_flag),
                readiness_gate_passed=bool(ctx.detection_bus_v2_monitor_controlled_route_readiness_passed),
                test_mode=bool(ctx.detection_bus_v2_monitor_controlled_route_test_mode),
                dry_run_only=ctx.input_executor is None,
            )
            detection_bus_monitor_record["controlled_route_selection"] = deepcopy(controlled_selection)
            if bool(controlled_selection.get("route_applied", False)):
                controlled_route_next_node_override = str(
                    controlled_selection.get("selected_dst_node", "") or ""
                ) or None
            ctx.emit_runtime_event(
                "detection_bus_v2_monitor_controlled_route_selection",
                node_id=ctx.current,
                detail=(
                    f"feature_flag={controlled_selection.get('feature_flag_enabled')} "
                    f"readiness={controlled_selection.get('readiness_gate_passed')} "
                    f"test_mode={controlled_selection.get('test_mode')} "
                    f"applied={controlled_selection.get('route_applied')} "
                    f"route_source={controlled_selection.get('route_source')} "
                    f"fallback={controlled_selection.get('fallback_reason') or '-'}"
                ),
                state=str(ctx.control.state),
            )
    ctx.detection_bus_v2_monitor_results.append(deepcopy(detection_bus_monitor_record))
    return controlled_route_next_node_override
