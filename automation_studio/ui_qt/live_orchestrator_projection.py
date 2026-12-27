from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from automation_studio.product_run_viewmodel import ProductRunViewModel

from .spatial_projection_truth import FactAvailability, FACT_AVAILABILITY_MATRIX
from .task_flow_spatial_preview import TaskFlowSpatialPreview

LIVE_ORCHESTRATOR_PROJECTION_SCHEMA = "live_orchestrator_projection_v0_1"
LIVE_ORCHESTRATOR_PROJECTION_CONTRACT = (
    "single_run_formal_goal_intent_controller_feedback_and_task_flow_highlight_v0_1"
)


class OrchestratorFactKind(str, Enum):
    ACTIVE_GOAL = "ACTIVE_GOAL"
    INTENT_DISPATCH = "INTENT_DISPATCH"
    CONTROLLER = "CONTROLLER"
    FEEDBACK = "FEEDBACK"
    LIFECYCLE = "LIFECYCLE"
    PRIORITY = "PRIORITY"
    CANDIDATE_COUNT = "CANDIDATE_COUNT"
    ARBITRATION = "ARBITRATION"


@dataclass(frozen=True, slots=True)
class OrchestratorFactProjection:
    kind: OrchestratorFactKind
    availability: FactAvailability
    label: str
    identity: str = ""
    detail: str = ""
    source_sequence: int | None = None


@dataclass(frozen=True, slots=True)
class LiveOrchestratorProjection:
    schema: str
    contract: str
    project_id: str
    run_id: str
    view_revision: int
    lifecycle_state: str
    facts: tuple[OrchestratorFactProjection, ...]
    highlighted_task_flow_node_ids: tuple[str, ...]

    def fact(self, kind: OrchestratorFactKind) -> OrchestratorFactProjection | None:
        return next((item for item in self.facts if item.kind is kind), None)


def _latest_explicit_identity(view: ProductRunViewModel, field: str):
    for entry in reversed(tuple(view.run_trace.entries or ())):
        value = str(getattr(entry, field, "") or "")
        if value:
            return value, int(entry.sequence), entry
    return "", None, None


def _result_label(view: ProductRunViewModel) -> tuple[str, str]:
    if view.terminal_reason:
        return view.lifecycle_state, view.terminal_reason
    terminal = view.run_trace.terminal_explanation
    if terminal.summary:
        return terminal.classification or view.lifecycle_state, terminal.summary
    return view.lifecycle_state, "等待正式 Result / Receipt"


def build_live_orchestrator_projection(
    *,
    project_id: str,
    view: ProductRunViewModel | None,
    task_flow_preview: TaskFlowSpatialPreview | None,
) -> LiveOrchestratorProjection | None:
    """Build a read-only nucleus projection from structured selected-run fields only."""

    if view is None or not view.run_id:
        return None
    goal_id, goal_seq, _ = _latest_explicit_identity(view, "goal_id")
    intent_id, intent_seq, intent_entry = _latest_explicit_identity(view, "intent_id")
    dispatch_id, dispatch_seq, dispatch_entry = _latest_explicit_identity(view, "dispatch_id")
    task_id, task_seq, task_entry = _latest_explicit_identity(view, "task_id")
    controller_kind, controller_seq, controller_entry = _latest_explicit_identity(
        view, "controller_kind"
    )
    result_label, result_detail = _result_label(view)

    intent_identity = dispatch_id or intent_id
    intent_source = dispatch_entry or intent_entry
    controller_identity = task_id or controller_kind
    controller_source = task_entry or controller_entry
    facts = (
        OrchestratorFactProjection(
            OrchestratorFactKind.ACTIVE_GOAL,
            FactAvailability.AVAILABLE if goal_id else FactAvailability.PARTIAL,
            "Active Goal" if goal_id else "Active Goal · NOT_AVAILABLE",
            goal_id,
            "来自 ProductRunTraceEntry.goal_id" if goal_id else "当前所选 run 没有显式 goal_id",
            goal_seq,
        ),
        OrchestratorFactProjection(
            OrchestratorFactKind.INTENT_DISPATCH,
            FactAvailability.AVAILABLE if intent_identity else FactAvailability.PARTIAL,
            "Intent / Dispatch" if intent_identity else "Intent / Dispatch · NOT_AVAILABLE",
            intent_identity,
            (
                str(getattr(intent_source, "event", "") or "")
                if intent_source is not None
                else "当前所选 run 没有显式 intent_id / dispatch_id"
            ),
            dispatch_seq if dispatch_id else intent_seq,
        ),
        OrchestratorFactProjection(
            OrchestratorFactKind.CONTROLLER,
            FactAvailability.AVAILABLE if controller_identity else FactAvailability.PARTIAL,
            "Controller" if controller_identity else "Controller · NOT_AVAILABLE",
            controller_identity,
            (
                str(getattr(controller_source, "state", "") or getattr(controller_source, "event", "") or "")
                if controller_source is not None
                else "当前所选 run 没有显式 task/controller identity"
            ),
            task_seq if task_id else controller_seq,
        ),
        OrchestratorFactProjection(
            OrchestratorFactKind.FEEDBACK,
            FactAvailability.AVAILABLE,
            result_label,
            view.run_id,
            result_detail,
            None,
        ),
        OrchestratorFactProjection(
            OrchestratorFactKind.LIFECYCLE,
            FactAvailability.AVAILABLE,
            view.lifecycle_state,
            view.run_id,
            "ProductRunViewModel.lifecycle_state",
            None,
        ),
        OrchestratorFactProjection(
            OrchestratorFactKind.PRIORITY,
            FACT_AVAILABILITY_MATRIX["goal_priority"].availability,
            "Priority · NOT_AVAILABLE",
            detail=FACT_AVAILABILITY_MATRIX["goal_priority"].rule,
        ),
        OrchestratorFactProjection(
            OrchestratorFactKind.CANDIDATE_COUNT,
            FACT_AVAILABILITY_MATRIX["candidate_count"].availability,
            "Candidates · NOT_AVAILABLE",
            detail=FACT_AVAILABILITY_MATRIX["candidate_count"].rule,
        ),
        OrchestratorFactProjection(
            OrchestratorFactKind.ARBITRATION,
            FACT_AVAILABILITY_MATRIX["arbitration_winner_reason"].availability,
            "Arbitration · NOT_AVAILABLE",
            detail=FACT_AVAILABILITY_MATRIX["arbitration_winner_reason"].rule,
        ),
    )
    preview_ids = {item.node_id for item in (task_flow_preview.nodes if task_flow_preview else ())}
    highlighted = tuple(
        dict.fromkeys(
            entry.node_id
            for entry in tuple(view.run_trace.entries or ())
            if entry.node_id and entry.node_id in preview_ids
        )
    )[-8:]
    return LiveOrchestratorProjection(
        schema=LIVE_ORCHESTRATOR_PROJECTION_SCHEMA,
        contract=LIVE_ORCHESTRATOR_PROJECTION_CONTRACT,
        project_id=str(project_id or ""),
        run_id=view.run_id,
        view_revision=int(view.revision),
        lifecycle_state=view.lifecycle_state,
        facts=facts,
        highlighted_task_flow_node_ids=highlighted,
    )


__all__ = [
    "LIVE_ORCHESTRATOR_PROJECTION_SCHEMA",
    "LIVE_ORCHESTRATOR_PROJECTION_CONTRACT",
    "OrchestratorFactKind",
    "OrchestratorFactProjection",
    "LiveOrchestratorProjection",
    "build_live_orchestrator_projection",
]
