from __future__ import annotations

from copy import deepcopy
from typing import Any

WAIT_EVENT_ACK_ELIGIBILITY_SCHEMA = "detection_bus_monitor_wait_event_guarded_ack_eligibility_v0_1"
WAIT_EVENT_ACK_ELIGIBILITY_CONTRACT = "detection_bus_monitor_wait_event_guarded_ack_eligibility_gate_v0_1"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _first_failure_reason(failed: list[str]) -> str:
    reasons = {
        "ack_enabled": "ack_disabled",
        "claim_succeeded": "claim_not_succeeded",
        "claim_active": "claim_not_active",
        "claim_identity_matches": "claim_identity_mismatch",
        "run_id_matches": "run_id_mismatch",
        "scope_matches": "scope_mismatch",
        "state_matches": "state_mismatch",
        "event_active": "event_expired",
        "projection_present": "projection_missing",
        "projection_read_only": "projection_not_read_only",
        "projection_non_authoritative": "projection_became_authoritative",
        "projection_parity_complete": "projection_parity_mismatch",
        "legacy_consumption_accepted": "legacy_consumption_not_accepted",
        "legacy_monitor_event": "legacy_monitor_outcome_not_event",
        "terminal_status_accepted": "terminal_status_not_accepted",
        "source_identity_matches": "source_identity_mismatch",
    }
    return reasons.get(failed[0], failed[0]) if failed else "eligible"


def evaluate_wait_event_guarded_ack_eligibility(
    *,
    enabled: bool,
    candidate: dict[str, Any],
    claim: dict[str, Any],
    projection: dict[str, Any],
    projection_parity: dict[str, Any],
    legacy_consumption: dict[str, Any],
    detection_bus_snapshot: dict[str, Any],
    run_id: str,
    effective_scope: str,
    active_state: str,
    fault_injection: str = "",
) -> dict[str, Any]:
    """Evaluate the wait-event guarded-ack gate without choosing a route.

    This helper is deliberately pure.  It only interprets the active claim,
    DetectionBus envelope, detached projection and finalized legacy Monitor
    consumption.  The runner owns the eventual ack/release operation.
    """

    candidate = deepcopy(_dict(candidate))
    claim = deepcopy(_dict(claim))
    projection = deepcopy(_dict(projection))
    parity = deepcopy(_dict(projection_parity))
    consumption = deepcopy(_dict(legacy_consumption))
    snapshot = _dict(detection_bus_snapshot)
    claims = [dict(item) for item in snapshot.get("claims", []) if isinstance(item, dict)]
    events = [dict(item) for item in snapshot.get("events", []) if isinstance(item, dict)]

    fault = str(fault_injection or "").strip()
    expected_run_id = str(run_id or "")
    expected_scope = str(effective_scope or "")
    expected_state = str(active_state or "")
    if fault == "scope_mismatch":
        expected_scope = f"{expected_scope}__fault"
    elif fault == "state_mismatch":
        expected_state = f"{expected_state}__fault"

    event_id = str(claim.get("event_id", "") or candidate.get("event_id", "") or "")
    claim_id = str(claim.get("claim_id", "") or "")
    consumer_id = str(claim.get("consumer_id", "") or "")
    eligibility_claim_id = claim_id
    eligibility_consumer_id = consumer_id
    if fault == "claim_identity_mismatch":
        eligibility_claim_id = f"{claim_id}__fault"

    active_claim = next(
        (
            item
            for item in claims
            if str(item.get("event_id", "")) == event_id
            and str(item.get("claim_id", "")) == eligibility_claim_id
            and str(item.get("consumer_id", "")) == eligibility_consumer_id
        ),
        {},
    )
    active_event = next(
        (item for item in events if str(item.get("event_id", "")) == event_id),
        {},
    )

    if fault == "projection_parity_mismatch":
        parity_checks = dict(parity.get("checks", {}))
        parity_checks["score"] = False
        parity.update(
            {
                "matched": False,
                "checks": parity_checks,
                "passed": sum(1 for value in parity_checks.values() if value),
                "total": len(parity_checks),
                "failed_fields": [key for key, value in parity_checks.items() if not value],
                "fault_injection": fault,
            }
        )

    criteria = {
        "ack_enabled": bool(enabled),
        "claim_succeeded": bool(claim.get("ok", False)),
        "claim_active": bool(active_claim),
        "claim_identity_matches": bool(
            active_claim
            and str(active_claim.get("claim_id", "")) == claim_id
            and str(active_claim.get("consumer_id", "")) == consumer_id
            and str(active_claim.get("event_id", "")) == event_id
        ),
        "run_id_matches": bool(
            expected_run_id
            and str(candidate.get("run_id", "")) == expected_run_id
            and str(claim.get("run_id", "")) == expected_run_id
            and (not active_event or str(active_event.get("run_id", "")) == expected_run_id)
        ),
        "scope_matches": bool(
            str(candidate.get("scope", "")) == expected_scope
            and str(claim.get("scope", "")) == expected_scope
        ),
        "state_matches": str(candidate.get("state", "")) == expected_state,
        "event_active": bool(active_event) and not bool(active_event.get("expired", True)),
        "projection_present": bool(projection),
        "projection_read_only": bool(projection.get("read_only", False)),
        "projection_non_authoritative": not bool(projection.get("authoritative", True)),
        "projection_parity_complete": bool(parity.get("matched", False))
        and int(parity.get("passed", 0) or 0) == int(parity.get("total", 0) or 0)
        and int(parity.get("total", 0) or 0) > 0,
        "legacy_consumption_accepted": bool(consumption.get("accepted", False)),
        "legacy_monitor_event": str(consumption.get("monitor_outcome", "")) == "event",
        "terminal_status_accepted": str(consumption.get("terminal_status", "")) == "accepted",
        "source_identity_matches": bool(
            str(projection.get("event_id", "")) == str(candidate.get("event_id", ""))
            and str(projection.get("source_node", "")) == str(candidate.get("source_node", ""))
            and str(projection.get("source_op", "")) == str(candidate.get("source_op", ""))
        ),
    }
    failed = [name for name, passed in criteria.items() if not passed]
    eligible = not failed
    return {
        "schema_version": WAIT_EVENT_ACK_ELIGIBILITY_SCHEMA,
        "contract": WAIT_EVENT_ACK_ELIGIBILITY_CONTRACT,
        "gate_stage": "after_legacy_wait_event_consumption_finalized",
        "eligible": eligible,
        "criteria": criteria,
        "passed": sum(1 for value in criteria.values() if value),
        "total": len(criteria),
        "failed_criteria": failed,
        "skip_reason": "" if eligible else _first_failure_reason(failed),
        "fault_injection": fault,
        "event_id": event_id,
        "claim_id": claim_id,
        "consumer_id": consumer_id,
        "run_id": expected_run_id,
        "effective_scope": str(effective_scope or ""),
        "active_state": str(active_state or ""),
        "active_claim": deepcopy(active_claim),
        "active_event": deepcopy(active_event),
        "projection_parity": parity,
        "legacy_consumption": consumption,
        "routing_enabled": False,
        "legacy_writeback_enabled": False,
        "action_target_consumption_enabled": False,
    }
