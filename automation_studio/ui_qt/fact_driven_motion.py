from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .spatial_visual_layering import RuntimeVisualState

FACT_DRIVEN_MOTION_SCHEMA = "fact_driven_spatial_motion_v0_1"
FACT_DRIVEN_MOTION_CONTRACT = (
    "authoritative_runtime_state_bounded_motion_and_reduced_motion_fact_equivalence_v0_1"
)


class FactDrivenMotionKind(str, Enum):
    """Presentation-only motion derived from an explicit runtime visual state.

    The enum never enters Blueprint v2, RuntimePlan, navigation, Controller
    arbitration or input ownership.  It only decides whether an already-visible
    fact receives bounded visual motion.
    """

    NONE = "NONE"
    ACTIVE_FLOW = "ACTIVE_FLOW"
    COMPLETION_PULSE = "COMPLETION_PULSE"
    FAULT_ORIGIN_PULSE = "FAULT_ORIGIN_PULSE"


@dataclass(frozen=True, slots=True)
class FactDrivenMotionProjection:
    schema: str
    contract: str
    kind: FactDrivenMotionKind
    visual_state: RuntimeVisualState
    continuous: bool
    pulse_steps: int
    status_token: str

    def __post_init__(self) -> None:
        if self.schema != FACT_DRIVEN_MOTION_SCHEMA:
            raise ValueError("unexpected fact-driven motion schema")
        if self.contract != FACT_DRIVEN_MOTION_CONTRACT:
            raise ValueError("unexpected fact-driven motion contract")
        if self.pulse_steps < 0 or self.pulse_steps > 12:
            raise ValueError("fact-driven pulse_steps must remain bounded")
        if self.continuous and self.kind is not FactDrivenMotionKind.ACTIVE_FLOW:
            raise ValueError("only ACTIVE_FLOW may be continuous")

    @property
    def has_motion(self) -> bool:
        return self.continuous or self.pulse_steps > 0


def motion_projection_for_visual_state(
    visual_state: RuntimeVisualState | object,
) -> FactDrivenMotionProjection:
    """Map one explicit enum/value without reading labels, details or colours."""

    state = RuntimeVisualState(getattr(visual_state, "value", visual_state))
    if state is RuntimeVisualState.ACTIVE:
        kind = FactDrivenMotionKind.ACTIVE_FLOW
        continuous = True
        pulse_steps = 0
    elif state is RuntimeVisualState.SUCCEEDED:
        kind = FactDrivenMotionKind.COMPLETION_PULSE
        continuous = False
        pulse_steps = 6
    elif state in {RuntimeVisualState.FAULT_ORIGIN, RuntimeVisualState.INVALID}:
        kind = FactDrivenMotionKind.FAULT_ORIGIN_PULSE
        continuous = False
        pulse_steps = 6
    else:
        kind = FactDrivenMotionKind.NONE
        continuous = False
        pulse_steps = 0
    return FactDrivenMotionProjection(
        schema=FACT_DRIVEN_MOTION_SCHEMA,
        contract=FACT_DRIVEN_MOTION_CONTRACT,
        kind=kind,
        visual_state=state,
        continuous=continuous,
        pulse_steps=pulse_steps,
        status_token=state.value,
    )


def motion_allowed(
    projection: FactDrivenMotionProjection,
    *,
    reduced_motion: bool,
    selected_run_visible: bool,
) -> bool:
    """Return whether displacement/particle motion may run.

    Reduced Motion only removes movement.  The projection's status token and
    runtime visual state remain available for colour, line style, icon and text.
    """

    return bool(
        selected_run_visible
        and not reduced_motion
        and projection.has_motion
    )


__all__ = [
    "FACT_DRIVEN_MOTION_SCHEMA",
    "FACT_DRIVEN_MOTION_CONTRACT",
    "FactDrivenMotionKind",
    "FactDrivenMotionProjection",
    "motion_projection_for_visual_state",
    "motion_allowed",
]
