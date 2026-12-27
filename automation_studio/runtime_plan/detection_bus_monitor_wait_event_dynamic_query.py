from __future__ import annotations

from copy import deepcopy
from typing import Any

DYNAMIC_WAIT_QUERY_CONTRACT = "detection_bus_monitor_wait_event_dynamic_query_claim_lease_release_v0_1"
DYNAMIC_WAIT_QUERY_RESULT_SCHEMA = "detection_bus_monitor_wait_event_dynamic_query_result_v0_1"


def query_and_claim_wait_event_candidate(
    detection_bus: Any,
    *,
    run_id: str,
    consumer_id: str,
    scope: str,
    state: str,
    source_node: str = "",
    source_op: str = "",
    lease_ms: int = 100,
) -> dict[str, Any]:
    """Perform one fail-closed shadow query/claim cycle for monitor.wait_event.

    The caller remains responsible for all routing.  This helper never projects a
    result, acknowledges an event, selects an execution edge, or dispatches input.
    """

    query: dict[str, Any]
    claim: dict[str, Any] = {}
    error = ""
    try:
        query = detection_bus.query(
            run_id=str(run_id or ""),
            scope=str(scope or "inline") or None,
            state=str(state or "default") or None,
            source_node=str(source_node or "") or None,
            source_op=str(source_op or "") or None,
            source_type="watcher",
            matched=True,
            require_point=True,
            active_only=True,
            unclaimed_only=True,
        )
        candidates = query.get("candidates") if isinstance(query.get("candidates"), list) else []
        candidate = dict(candidates[-1]) if candidates and isinstance(candidates[-1], dict) else {}
        if candidate:
            claim = detection_bus.claim(
                str(candidate.get("event_id", "")),
                consumer_id=str(consumer_id or ""),
                run_id=str(run_id or ""),
                scope=str(candidate.get("scope", scope) or scope or "inline"),
                lease_ms=max(1, int(lease_ms or 1)),
            )
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        query = {
            "ok": False,
            "operation": "query",
            "reason": "detection_bus_internal_exception",
            "candidate_count": 0,
            "candidates": [],
            "rejections": [],
            "error": error,
        }
        candidate = {}
        claim = {}
    return {
        "schema_version": DYNAMIC_WAIT_QUERY_RESULT_SCHEMA,
        "contract": DYNAMIC_WAIT_QUERY_CONTRACT,
        "ok": bool(query.get("ok", False)) and (not candidate or bool(claim.get("ok", False))),
        "query": deepcopy(query),
        "candidate": deepcopy(candidate),
        "claim": deepcopy(claim),
        "candidate_found": bool(candidate),
        "claim_succeeded": bool(claim.get("ok", False)),
        "error": error,
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
    }


def release_wait_event_claim(
    detection_bus: Any,
    *,
    claim: dict[str, Any],
    run_id: str,
    reason: str,
    abandon: bool = False,
) -> dict[str, Any]:
    """Release or abandon one shadow claim without acknowledging it."""

    if not isinstance(claim, dict) or not bool(claim.get("ok", False)):
        return {
            "ok": True,
            "operation": "abandon" if abandon else "release",
            "reason": "no_active_claim",
            "claim_released": False,
        }
    method_name = "abandon" if abandon else "release"
    method = getattr(detection_bus, method_name, None)
    if not callable(method):
        return {
            "ok": False,
            "operation": method_name,
            "reason": "claim_release_method_missing",
            "claim_released": False,
        }
    try:
        result = method(
            str(claim.get("event_id", "")),
            claim_id=str(claim.get("claim_id", "")),
            consumer_id=str(claim.get("consumer_id", "")),
            run_id=str(run_id or ""),
            reason=str(reason or "wait_event_shadow_release"),
        )
    except Exception as exc:
        result = {
            "ok": False,
            "operation": method_name,
            "reason": "detection_bus_internal_exception",
            "error": f"{type(exc).__name__}: {exc}",
        }
    result = dict(result)
    if not bool(result.get("ok", False)) and str(result.get("reason", "")) == "event_not_claimed":
        snapshot_method = getattr(detection_bus, "snapshot", None)
        snapshot = snapshot_method() if callable(snapshot_method) else {}
        releases = snapshot.get("claim_releases") if isinstance(snapshot, dict) else []
        matching_release = {}
        if isinstance(releases, list):
            for item in reversed(releases):
                if not isinstance(item, dict):
                    continue
                if (
                    str(item.get("claim_id", "")) == str(claim.get("claim_id", ""))
                    and str(item.get("event_id", "")) == str(claim.get("event_id", ""))
                    and str(item.get("consumer_id", "")) == str(claim.get("consumer_id", ""))
                    and str(item.get("run_id", "")) == str(run_id or "")
                ):
                    matching_release = deepcopy(item)
                    break
        if matching_release:
            result = {
                "ok": True,
                "operation": method_name,
                "reason": "claim_already_released",
                "claim_released": True,
                "already_released": True,
                "release": matching_release,
                "claim_id": str(claim.get("claim_id", "")),
                "event_id": str(claim.get("event_id", "")),
                "consumer_id": str(claim.get("consumer_id", "")),
                "run_id": str(run_id or ""),
                "disposition": str(matching_release.get("disposition", "")),
            }
    result["claim_released"] = bool(result.get("ok", False))
    result.setdefault("already_released", False)
    return result
