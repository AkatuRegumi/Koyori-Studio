from __future__ import annotations

from copy import deepcopy
from typing import Any

WAIT_EVENT_PROJECTION_SCHEMA = "detection_bus_monitor_wait_event_result_projection_v0_1"
WAIT_EVENT_PROJECTION_CONTRACT = "detection_bus_monitor_wait_event_result_projection_read_only_v0_1"
WAIT_EVENT_PROJECTION_PARITY_SCHEMA = "detection_bus_monitor_wait_event_result_projection_parity_v0_1"
WAIT_EVENT_PROJECTION_PARITY_CONTRACT = "legacy_watcher_result_detection_bus_wait_event_projection_parity_v0_1"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def build_wait_event_result_projection(
    *,
    monitor_node: Any,
    candidate: dict[str, Any],
    claim: dict[str, Any],
) -> dict[str, Any]:
    """Build a detached, non-authoritative wait-event candidate projection.

    The projection is diagnostic only. It never acknowledges the event, writes
    legacy watcher_result, chooses a route, creates an ActionTarget, or performs
    input.
    """

    payload = _dict(candidate.get("payload"))
    point = _dict(payload.get("point"))
    box = _dict(payload.get("box"))
    candidates = payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
    return {
        "schema_version": WAIT_EVENT_PROJECTION_SCHEMA,
        "projection_contract": WAIT_EVENT_PROJECTION_CONTRACT,
        "read_only": True,
        "authoritative": False,
        "routing_enabled": False,
        "legacy_writeback_enabled": False,
        "action_target_consumption_enabled": False,
        "source_of_truth": "detection_bus_envelope_claim",
        "monitor_node": str(getattr(monitor_node, "id", "") or ""),
        "monitor_op": str(getattr(monitor_node, "op", "") or ""),
        "monitor_name": str((getattr(monitor_node, "params", {}) or {}).get("monitor_name", getattr(monitor_node, "id", "")) or ""),
        "event_found": bool(candidate),
        "matched": bool(payload.get("matched", False)),
        "result_type": str(payload.get("result_type", "") or ""),
        "matched_template": str(payload.get("matched_template", "") or ""),
        "matched_index": int(payload.get("matched_index", -1) if payload.get("matched_index") is not None else -1),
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
        "claimed": bool(claim.get("ok", False)),
        "acked": False,
        "ack_attempted": False,
        "projection_status": "claimed_candidate" if bool(claim.get("ok", False)) else "unclaimed_candidate",
        "terminal_status": "projected",
        "terminal_reason": "read_only_wait_event_candidate",
    }


def compare_wait_event_projection_to_legacy_watcher_result(
    *,
    projection: dict[str, Any],
    legacy_result: dict[str, Any],
    active_scope: str,
) -> dict[str, Any]:
    """Compare projection fields with the real source watcher's legacy result."""

    metadata = _dict(legacy_result.get("metadata"))
    legacy_point = _dict(legacy_result.get("point")) or _dict(legacy_result.get("center"))
    legacy_box = _dict(legacy_result.get("box"))
    legacy_scope = str(
        legacy_result.get("effective_scope", "")
        or legacy_result.get("scope", "")
        or active_scope
        or "inline"
    )
    legacy_event_id = str(metadata.get("detection_event_id", "") or legacy_result.get("event_id", "") or "")
    checks = {
        "event_found": bool(projection.get("event_found", False)),
        "matched": bool(projection.get("matched", False)) == bool(legacy_result.get("matched", False)),
        "result_type": str(projection.get("result_type", "")) == str(legacy_result.get("result_type", "")),
        "score": projection.get("score") == legacy_result.get("score"),
        "threshold": projection.get("threshold") == legacy_result.get("threshold"),
        "point": _dict(projection.get("point")) == legacy_point,
        "box": _dict(projection.get("box")) == legacy_box,
        "coordinate_space": str(projection.get("coordinate_space", "")) == str(legacy_result.get("coordinate_space", "")),
        "scope": str(projection.get("scope", "")) == legacy_scope,
        "source_node": str(projection.get("source_node", "")) == str(legacy_result.get("source_node", "")),
        "source_op": str(projection.get("source_op", "")) == str(legacy_result.get("op", "")),
        "source_port": str(projection.get("source_port", "")) == str(legacy_result.get("source_port", "result") or "result"),
        "watcher_outcome": str(projection.get("watcher_outcome", "")) == str(legacy_result.get("watcher_outcome", "")),
        "legacy_event_id": bool(legacy_event_id) and str(projection.get("legacy_event_id", "")) == legacy_event_id,
        "read_only": bool(projection.get("read_only", False)),
        "non_authoritative": not bool(projection.get("authoritative", True)),
        "routing_disabled": not bool(projection.get("routing_enabled", True)),
        "legacy_writeback_disabled": not bool(projection.get("legacy_writeback_enabled", True)),
        "action_target_consumption_disabled": not bool(projection.get("action_target_consumption_enabled", True)),
        "claimed_without_ack": bool(projection.get("claimed", False)) and not bool(projection.get("acked", True)),
    }
    return {
        "schema_version": WAIT_EVENT_PROJECTION_PARITY_SCHEMA,
        "contract": WAIT_EVENT_PROJECTION_PARITY_CONTRACT,
        "matched": all(checks.values()),
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_fields": [key for key, value in checks.items() if not value],
    }
