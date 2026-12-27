from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from copy import deepcopy
from typing import Any, Callable
import time

OUTPUT_DISPATCH_LIFECYCLE_SCHEMA = "output_dispatch_lifecycle_v0_1"
OUTPUT_DISPATCH_LIFECYCLE_CONTRACT = (
    "transport_neutral_selected_admitted_issued_terminal_dispatch_lifecycle_v0_1"
)

DISPATCH_PHASE_SELECTED = "SELECTED"
DISPATCH_PHASE_ADMITTED = "ADMITTED"
DISPATCH_PHASE_ISSUED = "ISSUED"
DISPATCH_PHASE_COMPLETED = "COMPLETED"
DISPATCH_PHASE_FAILED = "FAILED"
DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE = "CANCELLED_BEFORE_ISSUE"

DISPATCH_PHASES = frozenset(
    {
        DISPATCH_PHASE_SELECTED,
        DISPATCH_PHASE_ADMITTED,
        DISPATCH_PHASE_ISSUED,
        DISPATCH_PHASE_COMPLETED,
        DISPATCH_PHASE_FAILED,
        DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
    }
)
TERMINAL_DISPATCH_PHASES = frozenset(
    {
        DISPATCH_PHASE_COMPLETED,
        DISPATCH_PHASE_FAILED,
        DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
    }
)

_TIMESTAMP_FIELD_BY_PHASE = {
    DISPATCH_PHASE_SELECTED: "selected_at_monotonic",
    DISPATCH_PHASE_ADMITTED: "admitted_at_monotonic",
    DISPATCH_PHASE_ISSUED: "issued_at_monotonic",
    DISPATCH_PHASE_COMPLETED: "completed_at_monotonic",
    DISPATCH_PHASE_FAILED: "failed_at_monotonic",
    DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE: "cancelled_at_monotonic",
}


def _now(clock: Callable[[], float] | None = None) -> float:
    return float((clock or time.monotonic)())


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def ensure_output_dispatch_lifecycle(
    metadata: MutableMapping[str, Any],
    *,
    dispatch_id: str = "",
    transport_id: str = "",
    action: str = "",
    atomic_after_issue: bool = True,
    clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Return the transport-neutral dispatch lifecycle stored in metadata.

    The lifecycle is intentionally metadata-level so existing InputResult and
    ActionReceipt schemas remain backward compatible.  It is a factual phase
    record only; it does not choose an Intent, cancel a Controller or verify an
    action effect.
    """

    lifecycle = _mapping(metadata.get("output_dispatch_lifecycle"))
    if not lifecycle:
        selected_at = _now(clock)
        lifecycle = {
            "schema_version": OUTPUT_DISPATCH_LIFECYCLE_SCHEMA,
            "contract": OUTPUT_DISPATCH_LIFECYCLE_CONTRACT,
            "dispatch_id": str(dispatch_id or ""),
            "transport_id": str(transport_id or ""),
            "action": str(action or ""),
            "phase": DISPATCH_PHASE_SELECTED,
            "selected_at_monotonic": selected_at,
            "admitted_at_monotonic": None,
            "issued_at_monotonic": None,
            "completed_at_monotonic": None,
            "failed_at_monotonic": None,
            "cancelled_at_monotonic": None,
            "atomic_after_issue": bool(atomic_after_issue),
            "issue_boundary_available": False,
            "terminal": False,
            "detail": "",
        }
    else:
        lifecycle.setdefault("schema_version", OUTPUT_DISPATCH_LIFECYCLE_SCHEMA)
        lifecycle.setdefault("contract", OUTPUT_DISPATCH_LIFECYCLE_CONTRACT)
        lifecycle.setdefault("dispatch_id", str(dispatch_id or ""))
        lifecycle.setdefault("transport_id", str(transport_id or ""))
        lifecycle.setdefault("action", str(action or ""))
        lifecycle.setdefault("phase", DISPATCH_PHASE_SELECTED)
        lifecycle.setdefault("selected_at_monotonic", _now(clock))
        lifecycle.setdefault("admitted_at_monotonic", None)
        lifecycle.setdefault("issued_at_monotonic", None)
        lifecycle.setdefault("completed_at_monotonic", None)
        lifecycle.setdefault("failed_at_monotonic", None)
        lifecycle.setdefault("cancelled_at_monotonic", None)
        lifecycle.setdefault("atomic_after_issue", bool(atomic_after_issue))
        lifecycle.setdefault("issue_boundary_available", bool(lifecycle.get("issued_at_monotonic") is not None))
        lifecycle.setdefault("terminal", str(lifecycle.get("phase", "")) in TERMINAL_DISPATCH_PHASES)
        lifecycle.setdefault("detail", "")
        if dispatch_id and not str(lifecycle.get("dispatch_id", "") or ""):
            lifecycle["dispatch_id"] = str(dispatch_id)
        if transport_id and not str(lifecycle.get("transport_id", "") or ""):
            lifecycle["transport_id"] = str(transport_id)
        if action and not str(lifecycle.get("action", "") or ""):
            lifecycle["action"] = str(action)

    metadata["output_dispatch_lifecycle"] = lifecycle
    _publish_compatibility_fields(metadata, lifecycle)
    return lifecycle


def transition_output_dispatch_lifecycle(
    metadata: MutableMapping[str, Any],
    phase: str,
    *,
    dispatch_id: str = "",
    transport_id: str = "",
    action: str = "",
    detail: str = "",
    atomic_after_issue: bool | None = None,
    timestamp_monotonic: float | None = None,
    clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    normalized = str(phase or "").strip().upper()
    if normalized not in DISPATCH_PHASES:
        raise ValueError(f"unsupported output dispatch phase: {phase!r}")

    lifecycle = ensure_output_dispatch_lifecycle(
        metadata,
        dispatch_id=dispatch_id,
        transport_id=transport_id,
        action=action,
        atomic_after_issue=True if atomic_after_issue is None else bool(atomic_after_issue),
        clock=clock,
    )
    moment = float(timestamp_monotonic if timestamp_monotonic is not None else _now(clock))

    # An already issued atomic action may complete/fail, but must never be
    # rewritten as cancelled-before-issue.  This preserves the exact boundary
    # needed by Intent preemption and terminal cleanup.
    if normalized == DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE and lifecycle.get("issued_at_monotonic") is not None:
        raise ValueError("issued output dispatch cannot transition to CANCELLED_BEFORE_ISSUE")

    lifecycle["phase"] = normalized
    timestamp_field = _TIMESTAMP_FIELD_BY_PHASE[normalized]
    if lifecycle.get(timestamp_field) is None:
        lifecycle[timestamp_field] = moment
    if atomic_after_issue is not None:
        lifecycle["atomic_after_issue"] = bool(atomic_after_issue)
    if normalized == DISPATCH_PHASE_ISSUED:
        lifecycle["issue_boundary_available"] = True
    lifecycle["terminal"] = normalized in TERMINAL_DISPATCH_PHASES
    if detail:
        lifecycle["detail"] = str(detail)

    metadata["output_dispatch_lifecycle"] = lifecycle
    _publish_compatibility_fields(metadata, lifecycle)
    return lifecycle


def _publish_compatibility_fields(metadata: MutableMapping[str, Any], lifecycle: Mapping[str, Any]) -> None:
    metadata["dispatch_phase"] = str(lifecycle.get("phase", "") or "")
    metadata["dispatch_lifecycle_contract"] = str(lifecycle.get("contract", "") or "")
    issued = lifecycle.get("issued_at_monotonic")
    if issued is not None:
        issued_value = float(issued)
        metadata["dispatch_issued_at_monotonic"] = issued_value
        # Existing Fresh Observation Barrier compatibility.  The generic field
        # is authoritative; the legacy input-prefixed field remains available.
        metadata["input_dispatch_issued_at_monotonic"] = issued_value
        metadata.setdefault(
            "input_dispatch_issue_anchor_contract",
            "output_backend_input_dispatch_issued_monotonic_v0_1",
        )
    completed = lifecycle.get("completed_at_monotonic")
    if completed is not None:
        metadata["dispatch_completed_at_monotonic"] = float(completed)


def output_dispatch_lifecycle_snapshot(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    lifecycle = _mapping((metadata or {}).get("output_dispatch_lifecycle"))
    return deepcopy(lifecycle)


def output_dispatch_issued(metadata: Mapping[str, Any] | None) -> bool:
    lifecycle = output_dispatch_lifecycle_snapshot(metadata)
    return bool(lifecycle.get("issued_at_monotonic") is not None)


__all__ = [
    "DISPATCH_PHASE_ADMITTED",
    "DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE",
    "DISPATCH_PHASE_COMPLETED",
    "DISPATCH_PHASE_FAILED",
    "DISPATCH_PHASE_ISSUED",
    "DISPATCH_PHASE_SELECTED",
    "DISPATCH_PHASES",
    "OUTPUT_DISPATCH_LIFECYCLE_CONTRACT",
    "OUTPUT_DISPATCH_LIFECYCLE_SCHEMA",
    "TERMINAL_DISPATCH_PHASES",
    "ensure_output_dispatch_lifecycle",
    "output_dispatch_issued",
    "output_dispatch_lifecycle_snapshot",
    "transition_output_dispatch_lifecycle",
]
