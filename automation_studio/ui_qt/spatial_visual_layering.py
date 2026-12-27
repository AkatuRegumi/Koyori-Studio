from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping

SPATIAL_VISUAL_LAYERING_SCHEMA = "spatial_visual_layering_v0_1"
SPATIAL_VISUAL_LAYERING_CONTRACT = (
    "authoritative_source_separated_editing_taskflow_topology_trace_runtime_failure_layers_v0_1"
)


class SpatialVisualLayer(str, Enum):
    """Stable paint-order identities for the Unified Scene.

    These are presentation-only layers. They never become Blueprint nodes,
    RuntimePlan edges, Controller routing or execution priorities.
    """

    STRUCTURE = "STRUCTURE"
    EDITING_RELATION = "EDITING_RELATION"
    TASK_FLOW = "TASK_FLOW"
    READONLY_STATUS = "READONLY_STATUS"
    RUNTIME_TOPOLOGY = "RUNTIME_TOPOLOGY"
    RUN_TRACE = "RUN_TRACE"
    RUNTIME_CHANNEL = "RUNTIME_CHANNEL"
    FAILURE = "FAILURE"
    INTERACTION = "INTERACTION"


SPATIAL_VISUAL_LAYER_Z: Mapping[SpatialVisualLayer, float] = MappingProxyType(
    {
        SpatialVisualLayer.EDITING_RELATION: -12.0,
        SpatialVisualLayer.TASK_FLOW: -10.0,
        SpatialVisualLayer.RUNTIME_TOPOLOGY: -7.0,
        SpatialVisualLayer.RUN_TRACE: -5.0,
        SpatialVisualLayer.RUNTIME_CHANNEL: -3.0,
        SpatialVisualLayer.STRUCTURE: 0.0,
        SpatialVisualLayer.READONLY_STATUS: 4.0,
        SpatialVisualLayer.FAILURE: 8.0,
        SpatialVisualLayer.INTERACTION: 12.0,
    }
)


class RuntimeFactLayer(str, Enum):
    PRODUCT_VIEWMODEL = "PRODUCT_VIEWMODEL"
    RUNTIME_TOPOLOGY = "RUNTIME_TOPOLOGY"
    RUN_TRACE = "RUN_TRACE"
    FRESHNESS = "FRESHNESS"
    RUNTIME_CHANNEL = "RUNTIME_CHANNEL"


class RuntimeVisualState(str, Enum):
    IDLE = "IDLE"
    WAITING_FOR_INPUT = "WAITING_FOR_INPUT"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    SUCCEEDED = "SUCCEEDED"
    CANCELLED = "CANCELLED"
    PREEMPTED = "PREEMPTED"
    STALE = "STALE"
    REFUSED = "REFUSED"
    INVALID = "INVALID"
    FAULT_ORIGIN = "FAULT_ORIGIN"
    BLOCKED_DOWNSTREAM = "BLOCKED_DOWNSTREAM"


@dataclass(frozen=True, slots=True)
class EditingRelationVisualToken:
    relation_kind: str
    color_hex: str
    width: float
    opacity: float
    dash_pattern: tuple[float, ...]
    curvature: float
    terminal_marker: str

    def __post_init__(self) -> None:
        if len(self.color_hex) != 7 or not self.color_hex.startswith("#"):
            raise ValueError("editing relation token requires a #RRGGBB colour")
        if self.width <= 0.0:
            raise ValueError("editing relation width must be positive")
        if not 0.0 <= self.opacity <= 1.0:
            raise ValueError("editing relation opacity must be within 0..1")
        if not -1.0 <= self.curvature <= 1.0:
            raise ValueError("editing relation curvature must be within -1..1")


_EDITING_RELATION_TOKENS: Mapping[str, EditingRelationVisualToken] = MappingProxyType(
    {
        "MODULE_MEMBERSHIP": EditingRelationVisualToken(
            relation_kind="MODULE_MEMBERSHIP",
            color_hex="#697789",
            width=1.25,
            opacity=0.48,
            dash_pattern=(2.0, 5.0),
            curvature=0.12,
            terminal_marker="hollow_dot",
        ),
        "NAVIGATION_REFERENCE": EditingRelationVisualToken(
            relation_kind="NAVIGATION_REFERENCE",
            color_hex="#4FC3F7",
            width=1.55,
            opacity=0.68,
            dash_pattern=(8.0, 5.0),
            curvature=0.18,
            terminal_marker="chevron",
        ),
        "RESOURCE_REFERENCE": EditingRelationVisualToken(
            relation_kind="RESOURCE_REFERENCE",
            color_hex="#F3B562",
            width=1.55,
            opacity=0.70,
            dash_pattern=(9.0, 4.0, 2.0, 4.0),
            curvature=-0.16,
            terminal_marker="diamond",
        ),
        "DECLARED_PROJECT_REFERENCE": EditingRelationVisualToken(
            relation_kind="DECLARED_PROJECT_REFERENCE",
            color_hex="#B69CFF",
            width=1.55,
            opacity=0.68,
            dash_pattern=(6.0, 5.0),
            curvature=0.22,
            terminal_marker="chevron",
        ),
    }
)

EDITING_RELATION_VISUAL_TOKENS: Mapping[str, EditingRelationVisualToken] = (
    _EDITING_RELATION_TOKENS
)


def editing_relation_visual_token(relation_kind: object) -> EditingRelationVisualToken:
    value = getattr(relation_kind, "value", relation_kind)
    key = str(value or "MODULE_MEMBERSHIP")
    return EDITING_RELATION_VISUAL_TOKENS.get(
        key,
        EDITING_RELATION_VISUAL_TOKENS["MODULE_MEMBERSHIP"],
    )


def runtime_fact_layer_for_source(source_kind: str) -> RuntimeFactLayer:
    """Compatibility mapper using exact source identifiers only.

    New projections should carry RuntimeFactLayer directly.  This function remains
    for historical callers, but deliberately performs no substring or prose parsing.
    """

    key = str(source_kind or "").strip().lower()
    exact = {
        "product_run_viewmodel": RuntimeFactLayer.PRODUCT_VIEWMODEL,
        "canonical_product_run_viewmodel": RuntimeFactLayer.PRODUCT_VIEWMODEL,
        "runtime_topology_node": RuntimeFactLayer.RUNTIME_TOPOLOGY,
        "runtime_topology_projection": RuntimeFactLayer.RUNTIME_TOPOLOGY,
        "runtime_topology_freshness": RuntimeFactLayer.FRESHNESS,
        "run_trace_entry": RuntimeFactLayer.RUN_TRACE,
        "run_trace_revision": RuntimeFactLayer.RUN_TRACE,
        "runtime_channel": RuntimeFactLayer.RUNTIME_CHANNEL,
    }
    return exact.get(key, RuntimeFactLayer.RUNTIME_CHANNEL)


def visual_layer_for_runtime_fact(layer: RuntimeFactLayer) -> SpatialVisualLayer:
    if layer is RuntimeFactLayer.RUNTIME_TOPOLOGY or layer is RuntimeFactLayer.FRESHNESS:
        return SpatialVisualLayer.RUNTIME_TOPOLOGY
    if layer is RuntimeFactLayer.RUN_TRACE:
        return SpatialVisualLayer.RUN_TRACE
    return SpatialVisualLayer.RUNTIME_CHANNEL


def runtime_visual_state_for_fact(
    state: object,
    *,
    source_kind: str = "",
    label: str = "",
    detail: str = "",
    blocked_downstream: bool = False,
) -> RuntimeVisualState:
    """Map an explicit state enum/value without interpreting presentation text."""

    del source_kind, label, detail
    if blocked_downstream:
        return RuntimeVisualState.BLOCKED_DOWNSTREAM
    raw_state = str(getattr(state, "value", state) or "").upper()
    exact = {
        "IDLE": RuntimeVisualState.IDLE,
        "WAITING": RuntimeVisualState.WAITING_FOR_INPUT,
        "WAITING_FOR_INPUT": RuntimeVisualState.WAITING_FOR_INPUT,
        "ACTIVE": RuntimeVisualState.ACTIVE,
        "RUNNING": RuntimeVisualState.ACTIVE,
        "PAUSED": RuntimeVisualState.PAUSED,
        "SUCCEEDED": RuntimeVisualState.SUCCEEDED,
        "COMPLETED": RuntimeVisualState.SUCCEEDED,
        "CANCELLED": RuntimeVisualState.CANCELLED,
        "STOPPED": RuntimeVisualState.CANCELLED,
        "PREEMPTED": RuntimeVisualState.PREEMPTED,
        "STALE": RuntimeVisualState.STALE,
        "REFUSED": RuntimeVisualState.REFUSED,
        "INVALID": RuntimeVisualState.INVALID,
        "UNAVAILABLE": RuntimeVisualState.INVALID,
        "FAILED": RuntimeVisualState.FAULT_ORIGIN,
        "FAULT_ORIGIN": RuntimeVisualState.FAULT_ORIGIN,
        "BLOCKED_DOWNSTREAM": RuntimeVisualState.BLOCKED_DOWNSTREAM,
    }
    return exact.get(raw_state, RuntimeVisualState.IDLE)


__all__ = [
    "SPATIAL_VISUAL_LAYERING_SCHEMA",
    "SPATIAL_VISUAL_LAYERING_CONTRACT",
    "SpatialVisualLayer",
    "SPATIAL_VISUAL_LAYER_Z",
    "RuntimeFactLayer",
    "RuntimeVisualState",
    "EditingRelationVisualToken",
    "EDITING_RELATION_VISUAL_TOKENS",
    "editing_relation_visual_token",
    "runtime_fact_layer_for_source",
    "visual_layer_for_runtime_fact",
    "runtime_visual_state_for_fact",
]
