from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any

BOUNDED_CYCLE_GATE_OP = "bounded_cycle_gate"
BOUNDED_CYCLE_STATE_SCHEMA = "bounded_reactive_cycle_state_v0_1"
BOUNDED_CYCLE_GATE_CONTRACT = "runner_bounded_reactive_cycle_gate_v0_1"
MAX_BOUNDED_CYCLE_ELAPSED_MS = 86_400_000
BOUNDED_CYCLE_ELAPSED_COMPLETED = "bounded_elapsed_budget_completed"
BOUNDED_CYCLE_COUNT_COMPLETED = "bounded_cycle_budget_completed"
BOUNDED_CYCLE_DISPATCH_COMPLETED = "bounded_dispatch_budget_completed"
BOUNDED_CYCLE_BUDGET_COMPLETION_DETAILS = frozenset(
    {
        BOUNDED_CYCLE_ELAPSED_COMPLETED,
        BOUNDED_CYCLE_COUNT_COMPLETED,
        BOUNDED_CYCLE_DISPATCH_COMPLETED,
    }
)


@dataclass(frozen=True)
class BoundedCycleState:
    gate_id: str
    started_cycles: int
    current_cycle: int
    max_cycles: int
    dispatch_count: int
    max_dispatches: int
    dispatch_allowed: bool
    remaining_dispatches: int
    outcome: str
    detail: str
    started_at_monotonic: float = 0.0
    elapsed_ms: int = 0
    max_elapsed_ms: int = 0
    remaining_elapsed_ms: int = 0
    schema_version: str = BOUNDED_CYCLE_STATE_SCHEMA
    contract: str = BOUNDED_CYCLE_GATE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_bounded_cycle_state(value: Any, *, gate_id: str = "") -> BoundedCycleState | None:
    if value is None or value == {}:
        return None
    if isinstance(value, BoundedCycleState):
        return value
    if not isinstance(value, dict):
        raise TypeError(f"bounded cycle state must be dict or BoundedCycleState, got {type(value).__name__}")
    return BoundedCycleState(
        gate_id=str(value.get("gate_id", gate_id) or gate_id),
        started_cycles=max(0, int(value.get("started_cycles", 0) or 0)),
        current_cycle=max(0, int(value.get("current_cycle", 0) or 0)),
        max_cycles=max(0, int(value.get("max_cycles", 0) or 0)),
        dispatch_count=max(0, int(value.get("dispatch_count", 0) or 0)),
        max_dispatches=max(0, int(value.get("max_dispatches", 0) or 0)),
        dispatch_allowed=bool(value.get("dispatch_allowed", False)),
        remaining_dispatches=max(0, int(value.get("remaining_dispatches", 0) or 0)),
        outcome=str(value.get("outcome", "") or ""),
        detail=str(value.get("detail", "") or ""),
        started_at_monotonic=max(0.0, float(value.get("started_at_monotonic", 0.0) or 0.0)),
        elapsed_ms=max(0, int(value.get("elapsed_ms", 0) or 0)),
        max_elapsed_ms=max(0, int(value.get("max_elapsed_ms", 0) or 0)),
        remaining_elapsed_ms=max(0, int(value.get("remaining_elapsed_ms", 0) or 0)),
        schema_version=str(value.get("schema_version", BOUNDED_CYCLE_STATE_SCHEMA) or BOUNDED_CYCLE_STATE_SCHEMA),
        contract=str(value.get("contract", BOUNDED_CYCLE_GATE_CONTRACT) or BOUNDED_CYCLE_GATE_CONTRACT),
    )


def advance_bounded_cycle_gate(
    *,
    gate_id: str,
    previous_state: Any = None,
    max_cycles: int,
    dispatch_count: int,
    max_dispatches: int,
    max_elapsed_ms: int = 0,
    complete_on_dispatch_budget: bool = False,
    now_monotonic: float | None = None,
) -> BoundedCycleState:
    max_cycles = int(max_cycles)
    max_dispatches = int(max_dispatches)
    max_elapsed_ms = int(max_elapsed_ms)
    dispatch_count = max(0, int(dispatch_count))
    remaining_dispatches = max(0, max_dispatches - dispatch_count)
    dispatch_allowed = bool(remaining_dispatches > 0)
    previous = normalize_bounded_cycle_state(previous_state, gate_id=gate_id)
    started = int(previous.started_cycles if previous is not None else 0)
    now = time.monotonic() if now_monotonic is None else float(now_monotonic)
    started_at = (
        float(previous.started_at_monotonic)
        if previous is not None and float(previous.started_at_monotonic) > 0.0
        else now
    )
    elapsed = max(0, int(round((now - started_at) * 1000.0)))
    remaining_elapsed = max(0, max_elapsed_ms - elapsed) if max_elapsed_ms > 0 else 0

    common = {
        "gate_id": gate_id,
        "started_cycles": started,
        "max_cycles": max_cycles,
        "dispatch_count": dispatch_count,
        "max_dispatches": max_dispatches,
        "dispatch_allowed": dispatch_allowed,
        "remaining_dispatches": remaining_dispatches,
        "started_at_monotonic": started_at,
        "elapsed_ms": elapsed,
        "max_elapsed_ms": max_elapsed_ms,
        "remaining_elapsed_ms": remaining_elapsed,
    }

    if max_cycles <= 0:
        return BoundedCycleState(
            **common,
            current_cycle=0,
            outcome="failure",
            detail="BOUNDED_CYCLE_MAX_CYCLES_INVALID",
        )
    if max_dispatches < 0:
        return BoundedCycleState(
            **common,
            current_cycle=0,
            outcome="failure",
            detail="BOUNDED_CYCLE_MAX_DISPATCHES_INVALID",
        )
    if max_elapsed_ms < 0:
        return BoundedCycleState(
            **common,
            current_cycle=0,
            outcome="failure",
            detail="BOUNDED_CYCLE_MAX_ELAPSED_INVALID",
        )
    if dispatch_count > max_dispatches:
        return BoundedCycleState(
            **common,
            current_cycle=0,
            outcome="failure",
            detail="BOUNDED_CYCLE_DISPATCH_BUDGET_EXCEEDED",
        )
    if bool(complete_on_dispatch_budget) and max_dispatches > 0 and dispatch_count == max_dispatches:
        return BoundedCycleState(
            **{**common, "dispatch_allowed": False, "remaining_dispatches": 0},
            current_cycle=started,
            outcome="completed",
            detail="bounded_dispatch_budget_completed",
        )
    if max_elapsed_ms > 0 and elapsed >= max_elapsed_ms:
        return BoundedCycleState(
            **{**common, "dispatch_allowed": False, "remaining_elapsed_ms": 0},
            current_cycle=started,
            outcome="completed",
            detail="bounded_elapsed_budget_completed",
        )
    if started >= max_cycles:
        return BoundedCycleState(
            **{**common, "dispatch_allowed": False},
            current_cycle=started,
            outcome="completed",
            detail="bounded_cycle_budget_completed",
        )

    cycle = started + 1
    return BoundedCycleState(
        **{**common, "started_cycles": cycle},
        current_cycle=cycle,
        outcome="continue",
        detail=(
            f"bounded_cycle_started:{cycle}/{max_cycles} "
            f"elapsed_ms={elapsed}/{max_elapsed_ms if max_elapsed_ms > 0 else 'disabled'}"
        ),
    )
