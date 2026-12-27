from __future__ import annotations

"""A0.7 visual demand / pause policy.

This module separates *human presentation demand* from *Koyori perception
authority*.

Presentation demand (LIVE/FROZEN plus overlay LIVE/HOLD/HIDE) is consumer-side
and may stop shared-frame copies without affecting Koyori's existing capture or
perception work.

Resident perception pause is a distinct product-owned request. It may downshift
idle LOW_FREQUENCY Resident observation to ON_DEMAND, but it must fail closed
while a canonical active task owns perception. It never pauses or mutates a
canonical run.
"""

from dataclasses import dataclass
from typing import Any, Mapping


AUTHORITATIVE_VISUAL_DEMAND_SCHEMA = "authoritative_visual_demand_v0_1"
AUTHORITATIVE_VISUAL_DEMAND_CONTRACT = (
    "presentation_freeze_independent_from_product_perception_pause_"
    "idle_resident_low_frequency_to_on_demand_only_active_run_fail_closed_"
    "no_capture_no_runner_no_runtimeplan_no_input_no_scheduler_v0_1"
)

VIEW_LIVE = "LIVE"
VIEW_FROZEN = "FROZEN"
VIEW_STOPPED = "STOPPED"
VIEW_DEMAND_STATES = {VIEW_LIVE, VIEW_FROZEN, VIEW_STOPPED}

OVERLAY_LIVE = "LIVE"
OVERLAY_HOLD = "HOLD"
OVERLAY_HIDE = "HIDE"
OVERLAY_DEMAND_STATES = {OVERLAY_LIVE, OVERLAY_HOLD, OVERLAY_HIDE}

PERCEPTION_NORMAL = "NORMAL"
PERCEPTION_ON_DEMAND_PAUSED = "ON_DEMAND_PAUSED"

DEMAND_OK = "DEMAND_OK"
DEMAND_ALREADY_ON_DEMAND = "DEMAND_ALREADY_ON_DEMAND"
DEMAND_ALREADY_PAUSED = "DEMAND_ALREADY_PAUSED"
DEMAND_NOT_PAUSED = "DEMAND_NOT_PAUSED"
DEMAND_ACTIVE_RUN_REQUIRES_PERCEPTION = "DEMAND_ACTIVE_RUN_REQUIRES_PERCEPTION"
DEMAND_ACTIVE_TASK_REQUIRES_PERCEPTION = "DEMAND_ACTIVE_TASK_REQUIRES_PERCEPTION"
DEMAND_ENVIRONMENT_CLOSED = "DEMAND_ENVIRONMENT_CLOSED"
DEMAND_SOURCE_REQUIRED = "DEMAND_SOURCE_REQUIRED"
DEMAND_MODE_UNSUPPORTED = "DEMAND_MODE_UNSUPPORTED"

OBSERVATION_MODE_DISABLED = "DISABLED"
OBSERVATION_MODE_ON_DEMAND = "ON_DEMAND"
OBSERVATION_MODE_LOW_FREQUENCY = "LOW_FREQUENCY"
OBSERVATION_MODE_ACTIVE_TASK = "ACTIVE_TASK"


@dataclass(frozen=True, slots=True)
class PerceptionPauseDecision:
    accepted: bool
    reason: str
    requested_mode: str
    previous_configured_mode: str
    source_blueprint_path: str
    low_frequency_interval_ms: int
    mutation_required: bool
    restore_required: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_VISUAL_DEMAND_SCHEMA,
            "contract": AUTHORITATIVE_VISUAL_DEMAND_CONTRACT,
            "accepted": bool(self.accepted),
            "reason": self.reason,
            "requested_mode": self.requested_mode,
            "previous_configured_mode": self.previous_configured_mode,
            "source_blueprint_path": self.source_blueprint_path,
            "low_frequency_interval_ms": int(self.low_frequency_interval_ms),
            "mutation_required": bool(self.mutation_required),
            "restore_required": bool(self.restore_required),
            "canonical_run_mutated": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "scheduler_authority": False,
        }


def evaluate_resident_perception_pause(
    environment_snapshot: Mapping[str, Any],
    *,
    active_run_id: str = "",
    already_paused: bool = False,
) -> PerceptionPauseDecision:
    snapshot = dict(environment_snapshot or {})
    configured = str(snapshot.get("configured_mode", "") or "").upper()
    effective = str(snapshot.get("effective_mode", "") or "").upper()
    source = str(snapshot.get("source_blueprint_path", "") or "")
    interval = int(snapshot.get("low_frequency_interval_ms", 0) or 0)

    if bool(snapshot.get("closed", False)):
        return PerceptionPauseDecision(
            False, DEMAND_ENVIRONMENT_CLOSED, configured, configured,
            source, interval, False, False,
        )
    if str(active_run_id or "").strip():
        return PerceptionPauseDecision(
            False, DEMAND_ACTIVE_RUN_REQUIRES_PERCEPTION, configured, configured,
            source, interval, False, False,
        )
    if effective == OBSERVATION_MODE_ACTIVE_TASK:
        return PerceptionPauseDecision(
            False, DEMAND_ACTIVE_TASK_REQUIRES_PERCEPTION, configured, configured,
            source, interval, False, False,
        )
    if already_paused:
        return PerceptionPauseDecision(
            True, DEMAND_ALREADY_PAUSED, OBSERVATION_MODE_ON_DEMAND, configured,
            source, interval, False, configured == OBSERVATION_MODE_LOW_FREQUENCY,
        )
    if configured == OBSERVATION_MODE_ON_DEMAND:
        return PerceptionPauseDecision(
            True, DEMAND_ALREADY_ON_DEMAND, OBSERVATION_MODE_ON_DEMAND, configured,
            source, interval, False, False,
        )
    if configured == OBSERVATION_MODE_LOW_FREQUENCY:
        if not source:
            return PerceptionPauseDecision(
                False, DEMAND_SOURCE_REQUIRED, configured, configured,
                source, interval, False, False,
            )
        return PerceptionPauseDecision(
            True, DEMAND_OK, OBSERVATION_MODE_ON_DEMAND, configured,
            source, interval, True, True,
        )
    if configured == OBSERVATION_MODE_DISABLED:
        return PerceptionPauseDecision(
            True, DEMAND_ALREADY_ON_DEMAND, configured, configured,
            source, interval, False, False,
        )
    return PerceptionPauseDecision(
        False, DEMAND_MODE_UNSUPPORTED, configured, configured,
        source, interval, False, False,
    )


def authoritative_visual_demand_authority_facts() -> dict[str, Any]:
    return {
        "schema": AUTHORITATIVE_VISUAL_DEMAND_SCHEMA,
        "contract": AUTHORITATIVE_VISUAL_DEMAND_CONTRACT,
        "presentation_freeze_stops_pixel_demand_only": True,
        "overlay_hold_is_presentation_only": True,
        "overlay_hide_is_presentation_only": True,
        "resident_perception_pause_target": OBSERVATION_MODE_ON_DEMAND,
        "active_run_perception_pause_admitted": False,
        "canonical_run_mutation_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


__all__ = [
    "AUTHORITATIVE_VISUAL_DEMAND_SCHEMA",
    "AUTHORITATIVE_VISUAL_DEMAND_CONTRACT",
    "VIEW_LIVE",
    "VIEW_FROZEN",
    "VIEW_STOPPED",
    "VIEW_DEMAND_STATES",
    "OVERLAY_LIVE",
    "OVERLAY_HOLD",
    "OVERLAY_HIDE",
    "OVERLAY_DEMAND_STATES",
    "PERCEPTION_NORMAL",
    "PERCEPTION_ON_DEMAND_PAUSED",
    "DEMAND_OK",
    "DEMAND_ALREADY_ON_DEMAND",
    "DEMAND_ALREADY_PAUSED",
    "DEMAND_NOT_PAUSED",
    "DEMAND_ACTIVE_RUN_REQUIRES_PERCEPTION",
    "DEMAND_ACTIVE_TASK_REQUIRES_PERCEPTION",
    "DEMAND_ENVIRONMENT_CLOSED",
    "DEMAND_SOURCE_REQUIRED",
    "DEMAND_MODE_UNSUPPORTED",
    "PerceptionPauseDecision",
    "evaluate_resident_perception_pause",
    "authoritative_visual_demand_authority_facts",
]
