"""Single RuntimePlan entry point, control loop and execution routing."""
from __future__ import annotations

from itertools import count
from typing import Any, Callable

from automation_studio.action_effect_verification import ACTION_EFFECT_VERIFICATION_OP
from automation_studio.active_goal_dispatch import ACTIVE_GOAL_DISPATCH_OP
from automation_studio.active_goal_lifecycle import ACTIVE_GOAL_LIFECYCLE_OP
from automation_studio.bounded_cycle_gate import BOUNDED_CYCLE_GATE_OP
from automation_studio.capability_recovery import RECOVERY_PORT
from automation_studio.decision_profile_stack import DECISION_PROFILE_STACK_OP
from automation_studio.declarative_candidate_evaluator import DECLARATIVE_CANDIDATE_EVALUATOR_OP
from automation_studio.encounter_state import ENCOUNTER_STATE_OP
from automation_studio.goal_candidate_context import GOAL_BIND_CANDIDATE_CONTEXT_OP
from automation_studio.intent_arbiter import INTENT_ARBITER_OP
from automation_studio.intent_dispatch_admission import INTENT_DISPATCH_ADMISSION_OP
from automation_studio.minimap_grid_navigation import MINIMAP_RESET_OP, MINIMAP_ROUTE_OP
from automation_studio.nodes.task_flow import (
    TASK_CAPABILITY_INVOCATION_SPEC_ID,
    TIMED_DIRECTIONAL_BINDING_PARAM,
    WEIGHTED_ACTION_POOL_BINDING_PARAM,
)
from automation_studio.route_profile import ROUTE_PROFILE_EVALUATOR_OP
from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics
from automation_studio.scene_condition_evaluator import SCENE_CONDITION_EVALUATOR_OP
from automation_studio.scene_state_source import SCENE_STATE_SOURCE_OP
from automation_studio.visual_aim import CAMERA_NAVIGATION_OP, VISUAL_AIM_STEP_OP
from automation_studio.weighted_action_pool import RESET_SPEC, SELECT_SPEC

import automation_studio.runtime_plan._runner_actuation_ops as actuation_ops
import automation_studio.runtime_plan._runner_conditions as conditions
import automation_studio.runtime_plan._runner_control_ops as control_ops
import automation_studio.runtime_plan._runner_decision_ops as decision_ops
import automation_studio.runtime_plan._runner_goal_dispatch as goal_dispatch
import automation_studio.runtime_plan._runner_monitor_ops as monitor_ops
import automation_studio.runtime_plan._runner_orchestrator as orchestrator
import automation_studio.runtime_plan._runner_target_ops as target_ops
import automation_studio.runtime_plan._runner_verification_ops as verification_ops
import automation_studio.runtime_plan._runner_vision_ops as vision_ops
# Keep the established result types and probe/admission helpers importable here.
from ._runner_actuation_ops import _input_execution_outcome as _input_execution_outcome
from ._runner_probes import (
    _mock_probe,
    _run_watcher_probe as _run_watcher_probe,
    _template_candidates_for_node as _template_candidates_for_node,
)
from ._runner_result import _make_result
from ._runner_state import (
    ACTION_TARGET_INPUT_OPS,
    COMPLEX_DESKTOP_INPUT_OPS,
    COMPLEX_TARGET_INPUT_OPS,
    ControlledSubBlueprintCallExecutor,
    ControlledWorkspaceExecutor,
    ControllerTaskEventCallback as ControllerTaskEventCallback,
    ControllerTaskExecutor,
    DesktopOperatorRecoveryResolver,
    DesktopOperatorResolver,
    DesktopRecoveryConfirmer,
    DesktopTargetAdmitter,
    DesktopTargetConsumer,
    EXTERNAL_NATIVE_INPUT_OPS,
    GoalDispatchExecutor,
    INPUT_OPS,
    InFlightTaskEmergencyRelease,
    InputExecutor,
    MONITOR_OPS,
    NaturalLanguageGoalAdapter,
    OCR_OPS,
    ObservationBarrierAwaiter,
    PROBE_OPS,
    ProbeExecutor,
    RuntimeEventCallback,
    RuntimeEventFilter,
    RuntimeInputResult as RuntimeInputResult,
    RuntimeProbeResult as RuntimeProbeResult,
    RuntimeRunResult,
    RuntimeTraceEvent,
    SceneStateProvider,
    StrategyCandidateEpisodeCommitter,
    StrategyCommitConfirmer,
    StrategyEpisodeCommitter,
    StrategySelector,
    StrategyUtilityProjector,
    WATCHER_OPS,
    YOLO_OPS,
    _Jump,
    _NodeOutcome,
    _RunnerContext,
    _Stop,
)
from ._runner_values import (
    _action_target_failure_fact as _action_target_failure_fact,
    _color_points_for_node as _color_points_for_node,
    _convert_xy_between_spaces as _convert_xy_between_spaces,
    _evidence_mock_or_stale_kind,
    _next_node_for_outcome,
    _recognition_anchor_xy as _recognition_anchor_xy,
    _recognition_frame_lineage as _recognition_frame_lineage,
    _recognition_target_final_admission_policy as _recognition_target_final_admission_policy,
    _resolve_action_target_for_node as _resolve_action_target_for_node,
    _resource_value_for_binding as _resource_value_for_binding,
    _runner_failure_fact,
    _sequence_next_nodes,
    _source_region_for_node as _source_region_for_node,
)
from ._runner_vision_ops import _run_global_watcher_scheduler_tick
from .controller_task import CONTROLLER_TASK_OP
from .models import RuntimeNode, RuntimePlan, RuntimeSubBlueprintCallPlan
from .ocr_runtime import OCRExecutor
from .run_control import RunControl
from .structured_data_runtime import STRUCTURED_DATA_OPS
from .yolo_runtime import YOLOExecutor


def _dispatch_node(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    """Keep op/spec precedence here. Handlers never advance the plan."""
    if node.op in {"workspace_guarded_replace", "workspace_run_registered_task"}:
        return control_ops.controlled_workspace(ctx, node)
    if node.op == "noop":
        return control_ops.noop(ctx, node)
    if node.op == "log":
        return control_ops.log(ctx, node)
    if node.op == "terminal_fail":
        return control_ops.terminal_fail(ctx, node)
    if node.op == "data_literal":
        return control_ops.data_literal(ctx, node)
    if node.op in STRUCTURED_DATA_OPS:
        return control_ops.structured_data(ctx, node)
    if node.op == "goal_adapt_natural_language":
        return decision_ops.goal_adapt_natural_language(ctx, node)
    if node.op == "goal_admit_adapted":
        return decision_ops.goal_admit_adapted(ctx, node)
    if node.op == GOAL_BIND_CANDIDATE_CONTEXT_OP:
        return decision_ops.goal_bind_candidate_context(ctx, node)
    if node.op == "strategy_select_approved":
        return decision_ops.strategy_select_approved(ctx, node)
    if node.op == "strategy_commit_verified_episode":
        return decision_ops.strategy_commit_verified_episode(ctx, node)
    if node.op == "strategy_commit_candidate_dispatch_episode":
        return decision_ops.strategy_commit_candidate_dispatch_episode(ctx, node)
    if node.op == "strategy_confirm_memory_commit":
        return decision_ops.strategy_confirm_memory_commit(ctx, node)
    if node.op == "desktop_resolve_target":
        return target_ops.desktop_resolve_target(ctx, node)
    if node.op == "desktop_admit_target_binding":
        return target_ops.desktop_admit_target_binding(ctx, node)
    if node.op == "desktop_consume_target_binding":
        return target_ops.desktop_consume_target_binding(ctx, node)
    if node.op == "desktop_recover_target":
        return target_ops.desktop_recover_target(ctx, node)
    if node.op == "desktop_confirm_recovery":
        return target_ops.desktop_confirm_recovery(ctx, node)
    if node.op == "state_set":
        return control_ops.state_set(ctx, node)
    if node.op == "state_assert":
        return control_ops.state_assert(ctx, node)
    if node.op == "state_transition":
        return control_ops.state_transition(ctx, node)
    if node.op == "monitor_scope_status":
        return control_ops.monitor_scope_status(ctx, node)
    if node.op == "await_fresh_observation":
        return verification_ops.await_fresh_observation(ctx, node)
    if node.op == ACTION_EFFECT_VERIFICATION_OP:
        return verification_ops.action_effect_verification(ctx, node)
    if node.op == "wait":
        return control_ops.wait(ctx, node)
    if node.op == "compare":
        return control_ops.compare(ctx, node)
    if node.op == "scene_state_path_condition":
        return control_ops.scene_state_path_condition(ctx, node)
    if node.op == "branch":
        return control_ops.branch(ctx, node)
    if node.op == "wait_until":
        return control_ops.wait_until(ctx, node)
    if node.op == "selector":
        return control_ops.selector(ctx, node)
    if node.op == "condition_from_recognition":
        return control_ops.condition_from_recognition(ctx, node)
    if node.op == "condition_score_check":
        return control_ops.condition_score_check(ctx, node)
    if node.op == "condition_action_target_exists":
        return control_ops.condition_action_target_exists(ctx, node)
    if node.op == "condition_action_effect_verified":
        return control_ops.condition_action_effect_verified(ctx, node)
    if node.op in {"logic_bool_and", "logic_bool_or", "logic_bool_not"}:
        return control_ops.logic_bool(ctx, node)
    if node.op == "condition_debug_log":
        return control_ops.condition_debug_log(ctx, node)
    if node.op == "wait_any":
        return conditions.wait_any(ctx, node)
    if node.op == "condition_group":
        return conditions.condition_group(ctx, node)
    if node.op == "flow_sequence":
        return control_ops.flow_sequence(ctx, node)
    if node.op == "variable_set":
        return control_ops.variable_set(ctx, node)
    if node.op == "variable_get":
        return control_ops.variable_get(ctx, node)
    if node.op == "variable_add":
        return control_ops.variable_add(ctx, node)
    if node.op == "timer_start":
        return control_ops.timer_start(ctx, node)
    if node.op == "timer_read":
        return control_ops.timer_read(ctx, node)
    if node.op == "timer_check":
        return control_ops.timer_check(ctx, node)
    if node.op == "expression":
        return control_ops.expression(ctx, node)
    if node.op == "target_from_scene_state":
        return target_ops.target_from_scene_state(ctx, node)
    if node.op == "target_tactical_group_from_scene_state":
        return target_ops.target_tactical_group_from_scene_state(ctx, node)
    if node.op == "target_hazard_evasion_from_scene_state":
        return target_ops.target_hazard_evasion_from_scene_state(ctx, node)
    if node.op == "target_point":
        return target_ops.target_point(ctx, node)
    if node.op == "target_from_resource_point":
        return target_ops.target_from_resource_point(ctx, node)
    if node.op == "target_from_structured_geometry":
        return target_ops.target_from_structured_geometry(ctx, node)
    if node.op == "target_from_watcher_event":
        return target_ops.target_from_watcher_event(ctx, node)
    if node.op == "target_from_event_bus":
        return target_ops.target_from_event_bus(ctx, node)
    if node.op == CAMERA_NAVIGATION_OP:
        return target_ops.camera_navigation(ctx, node)
    if node.op == VISUAL_AIM_STEP_OP:
        return target_ops.visual_aim_step(ctx, node)
    if node.op == "target_from_recognition":
        return target_ops.target_from_recognition(ctx, node)
    if node.op == "target_offset":
        return target_ops.target_offset(ctx, node)
    if node.op == "target_convert_space":
        return target_ops.target_convert_space(ctx, node)
    if node.op == "target_debug_log":
        return target_ops.target_debug_log(ctx, node)
    if node.op in ACTION_TARGET_INPUT_OPS:
        return actuation_ops.action_target_input(ctx, node)
    if node.op in COMPLEX_TARGET_INPUT_OPS:
        return actuation_ops.complex_target_input(ctx, node)
    if node.op in COMPLEX_DESKTOP_INPUT_OPS:
        return actuation_ops.complex_desktop_input(ctx, node)
    if node.op in EXTERNAL_NATIVE_INPUT_OPS:
        return actuation_ops.external_native_input(ctx, node)
    if node.op == SCENE_STATE_SOURCE_OP:
        return decision_ops.scene_state_source(ctx, node)
    if node.op == ENCOUNTER_STATE_OP:
        return decision_ops.encounter_state(ctx, node)
    if node.op == BOUNDED_CYCLE_GATE_OP:
        return decision_ops.bounded_cycle_gate(ctx, node)
    if node.op == DECLARATIVE_CANDIDATE_EVALUATOR_OP:
        return decision_ops.declarative_candidate_evaluator(ctx, node)
    if node.op == SCENE_CONDITION_EVALUATOR_OP:
        return decision_ops.scene_condition_evaluator(ctx, node)
    if node.op == INTENT_ARBITER_OP:
        return decision_ops.intent_arbiter(ctx, node)
    if node.op == INTENT_DISPATCH_ADMISSION_OP:
        return decision_ops.intent_dispatch_admission(ctx, node)
    if node.op == DECISION_PROFILE_STACK_OP:
        return decision_ops.decision_profile_stack(ctx, node)
    if node.op == ROUTE_PROFILE_EVALUATOR_OP:
        return decision_ops.route_profile_evaluator(ctx, node)
    if node.op == ACTIVE_GOAL_LIFECYCLE_OP:
        return decision_ops.active_goal_lifecycle(ctx, node)
    if node.op == ACTIVE_GOAL_DISPATCH_OP:
        return goal_dispatch.active_goal_dispatch(ctx, node)
    if node.op == "default_behavior_handoff":
        return orchestrator.default_behavior_handoff(ctx, node)
    if node.op == "default_behavior_return":
        return orchestrator.default_behavior_return(ctx, node)
    if node.op == CONTROLLER_TASK_OP:
        return actuation_ops.controller_task(ctx, node)
    if node.op in MONITOR_OPS:
        return monitor_ops.monitor(ctx, node)
    if node.op in WATCHER_OPS:
        return vision_ops.watcher(ctx, node)
    if node.op in YOLO_OPS:
        return vision_ops.yolo(ctx, node)
    if node.op in OCR_OPS:
        return vision_ops.ocr(ctx, node)
    if node.op == MINIMAP_RESET_OP:
        return target_ops.minimap_reset(ctx, node)
    if node.op == MINIMAP_ROUTE_OP:
        return target_ops.minimap_route(ctx, node)
    if node.op in PROBE_OPS:
        return vision_ops.probe(ctx, node)
    if node.spec == RESET_SPEC:
        return actuation_ops.reset_action_pool(ctx, node)
    if node.spec == SELECT_SPEC:
        return actuation_ops.select_action_pool(ctx, node)
    if node.op in INPUT_OPS:
        return actuation_ops.input_action(ctx, node)
    return _Stop(False, f"unsupported op in minimal runner: {node.op}",
                 failure_diagnostic=_runner_failure_fact(node, "NODE_FAILURE", dispatch_state="NOT_RECORDED"))


def _call_subblueprint(ctx: _RunnerContext, call_plan: RuntimeSubBlueprintCallPlan) -> _Jump | _Stop:
    ctx.visited.append(ctx.current)
    call_depth = len(ctx.subblueprint_call_stack)
    ctx.subblueprint_call_stack.append(ctx.current)
    ctx.subblueprint_call_stack_events.append({
        "index": ctx.subblueprint_call_stack_events.total + 1,
        "event": "push",
        "call_id": ctx.current,
        "depth": call_depth,
        "stack_size": len(ctx.subblueprint_call_stack),
        "runner_owned": True,
    })
    ctx.subblueprint_control_diagnostics.append({
        "index": len(ctx.subblueprint_control_diagnostics) + 1,
        "phase": "call_enter",
        "call_id": ctx.current,
        "depth": call_depth,
        "parent_project": str(getattr(call_plan, "parent_project", "") or ""),
        "child_project": str(getattr(call_plan, "resolved_path", "") or ""),
        "run_state": str(ctx.control.state),
        "stack": list(ctx.subblueprint_call_stack),
        "interrupt": "",
    })
    ctx.emit_runtime_event(
        "subblueprint_call_push",
        node_id=ctx.current,
        detail=f"depth={call_depth}",
        state=str(ctx.control.state),
        call_id=ctx.current,
        depth=call_depth,
        parent_project=str(getattr(call_plan, "parent_project", "") or ""),
        child_project=str(getattr(call_plan, "resolved_path", "") or ""),
    )

    payload: dict[str, Any]
    try:
        payload = dict(ctx.subblueprint_call_executor(
            call_plan=call_plan,
            parent_store=dict(ctx.variable_store),
            run_control=ctx.control,
        ) or {})
    except Exception as exc:
        payload = {
            "ok": False,
            "error": f"SUBBLUEPRINT_CONTROLLED_RUNNER_EXECUTOR_ERROR: {type(exc).__name__}: {exc}",
        }

    payload_interrupt = str(payload.get("interrupt", "") or "")
    if not payload_interrupt:
        payload_interrupt = ctx.control.checkpoint(
            node_id=ctx.current,
            detail="after_controlled_subblueprint_call",
        )
    call_ok = bool(payload.get("ok", False)) and not bool(payload_interrupt)
    call_error = str(payload.get("error", "") or "")
    if payload_interrupt and not call_error:
        call_error = (
            "SUBBLUEPRINT_CONTROLLED_RUNNER_INTERRUPTED: "
            f"state={payload_interrupt} call={ctx.current}"
        )

    parent_after = payload.get("parent_store_after", ctx.variable_store)
    if isinstance(parent_after, dict):
        ctx.variable_store.clear()
        ctx.variable_store.update(parent_after)

    nested_events = payload.get("stack_events", [])
    if isinstance(nested_events, list):
        for item in nested_events:
            if isinstance(item, dict):
                nested_event = {**item, "runner_owned": False}
                ctx.subblueprint_call_stack_events.append(nested_event)
                ctx.emit_runtime_event(
                    "subblueprint_nested_stack_event",
                    node_id=str(item.get("call_id", "") or ""),
                    detail=str(item.get("detail", "") or item.get("event", "") or ""),
                    state=str(ctx.control.state),
                    call_id=str(item.get("call_id", "") or ""),
                    frame_id=str(item.get("frame_id", "") or ""),
                    stack_event=str(item.get("event", "") or ""),
                    depth=int(item.get("depth", 0) or 0),
                    parent_project=str(item.get("parent_project", "") or ""),
                    child_project=str(item.get("child_project", "") or ""),
                )

    nested_diagnostics = payload.get("control_diagnostics", [])
    if isinstance(nested_diagnostics, list):
        for item in nested_diagnostics:
            if isinstance(item, dict):
                ctx.subblueprint_control_diagnostics.append({
                    "index": len(ctx.subblueprint_control_diagnostics) + 1,
                    "phase": str(item.get("phase", "nested_checkpoint") or "nested_checkpoint"),
                    "call_id": str(item.get("call_id", "") or ctx.current),
                    "depth": int(item.get("depth", call_depth + 1) or 0),
                    "parent_project": str(item.get("project", "") or getattr(call_plan, "parent_project", "") or ""),
                    "child_project": str(item.get("child_project", "") or getattr(call_plan, "resolved_path", "") or ""),
                    "run_state": str(item.get("state_after", ctx.control.state) or ctx.control.state),
                    "stack": list(ctx.subblueprint_call_stack),
                    "interrupt": str(item.get("interrupt", "") or ""),
                    "node_id": str(item.get("node_id", "") or ""),
                    "interruption_point": str(payload.get("interruption_point", "") or ""),
                })

    record = {
        "call_id": ctx.current,
        "ok": call_ok,
        "error": call_error,
        "interrupt": payload_interrupt,
        "control_state": str(ctx.control.state),
        "parent_project": str(getattr(call_plan, "parent_project", "") or ""),
        "child_project": str(getattr(call_plan, "resolved_path", "") or ""),
        "stack_depth": call_depth,
        "parent_store_after": dict(ctx.variable_store),
        "child_visited": list(payload.get("child_visited", []) or []),
        "frames": list(payload.get("frames", []) or []),
        "interruption_point": str(payload.get("interruption_point", "") or ""),
        "watcher_monitor_events": list(payload.get("watcher_monitor_events", []) or []),
        "watcher_monitor_scope_summaries": list(payload.get("watcher_monitor_scope_summaries", []) or []),
        "temporary_monitor_state_empty": bool(payload.get("temporary_monitor_state_empty", True)),
        "controlled_input_records": list(payload.get("controlled_input_records", []) or []),
        "controlled_input_dispatch_count": int(payload.get("controlled_input_dispatch_count", 0) or 0),
        "temporary_input_state_empty": bool(payload.get("temporary_input_state_empty", True)),
    }
    ctx.subblueprint_call_results.append(record)
    outcome = "success" if call_ok else "failure"
    detail = str(payload.get("detail", "") or call_error or f"controlled call {outcome}")
    ctx.logs.append(f"[SUBBLUEPRINT_CALL] {ctx.current} outcome={outcome} {detail}".rstrip())
    ctx.trace.append(RuntimeTraceEvent(ctx.current, "subblueprint_call", payload_interrupt or outcome, detail))
    ctx.data_outputs[ctx.current] = {
        "result": record,
        "ok": call_ok,
        "error": call_error,
        "interrupt": payload_interrupt,
    }

    stack_event = "control_interrupt" if payload_interrupt else ("return" if call_ok else "unwind")
    ctx.subblueprint_call_stack_events.append({
        "index": ctx.subblueprint_call_stack_events.total + 1,
        "event": stack_event,
        "call_id": ctx.current,
        "depth": len(ctx.subblueprint_call_stack) - 1,
        "stack_size": len(ctx.subblueprint_call_stack),
        "runner_owned": True,
        "detail": call_error,
        "interrupt": payload_interrupt,
    })
    ctx.subblueprint_control_diagnostics.append({
        "index": len(ctx.subblueprint_control_diagnostics) + 1,
        "phase": "call_interrupt" if payload_interrupt else ("call_return" if call_ok else "call_unwind"),
        "call_id": ctx.current,
        "depth": call_depth,
        "parent_project": str(getattr(call_plan, "parent_project", "") or ""),
        "child_project": str(getattr(call_plan, "resolved_path", "") or ""),
        "run_state": str(ctx.control.state),
        "stack": list(ctx.subblueprint_call_stack),
        "interrupt": payload_interrupt,
        "error": call_error,
        "interruption_point": str(payload.get("interruption_point", "") or ""),
    })
    ctx.emit_runtime_event(
        "subblueprint_call_interrupt"
        if payload_interrupt
        else ("subblueprint_call_return" if call_ok else "subblueprint_call_unwind"),
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        call_id=ctx.current,
        depth=call_depth,
        outcome=outcome,
        parent_project=str(getattr(call_plan, "parent_project", "") or ""),
        child_project=str(getattr(call_plan, "resolved_path", "") or ""),
        error=call_error,
        interrupt=payload_interrupt,
    )

    if ctx.subblueprint_call_stack and ctx.subblueprint_call_stack[-1] == ctx.current:
        ctx.subblueprint_call_stack.pop()
    elif ctx.current in ctx.subblueprint_call_stack:
        ctx.subblueprint_call_stack.remove(ctx.current)
    ctx.subblueprint_call_stack_events.append({
        "index": ctx.subblueprint_call_stack_events.total + 1,
        "event": "pop",
        "call_id": ctx.current,
        "depth": len(ctx.subblueprint_call_stack),
        "stack_size": len(ctx.subblueprint_call_stack),
        "runner_owned": True,
    })
    ctx.emit_runtime_event(
        "subblueprint_call_pop",
        node_id=ctx.current,
        detail=f"depth={len(ctx.subblueprint_call_stack)}",
        state=str(ctx.control.state),
        call_id=ctx.current,
        depth=len(ctx.subblueprint_call_stack),
        parent_project=str(getattr(call_plan, "parent_project", "") or ""),
        child_project=str(getattr(call_plan, "resolved_path", "") or ""),
    )
    ctx.subblueprint_control_diagnostics.append({
        "index": len(ctx.subblueprint_control_diagnostics) + 1,
        "phase": "call_stack_cleared",
        "call_id": ctx.current,
        "depth": len(ctx.subblueprint_call_stack),
        "parent_project": str(getattr(call_plan, "parent_project", "") or ""),
        "child_project": str(getattr(call_plan, "resolved_path", "") or ""),
        "run_state": str(ctx.control.state),
        "stack": list(ctx.subblueprint_call_stack),
        "interrupt": payload_interrupt,
    })

    if payload_interrupt:
        interrupt_detail = (
            f"run_control {payload_interrupt} during subblueprint call {ctx.current}; "
            "temporary call stack cleared"
        )
        ctx.logs.append(f"[RUN_CONTROL] {interrupt_detail} run_id={ctx.control.run_id}")
        ctx.trace.append(RuntimeTraceEvent(ctx.current, "run_control", payload_interrupt, interrupt_detail))
        return _Stop(False, interrupt_detail, terminal_outcome=payload_interrupt)

    next_node = _next_node_for_outcome(ctx.plan, ctx.current, outcome)
    if next_node is None:
        if not call_ok:
            return _Stop(False, call_error or f"subblueprint call failed: {ctx.current}", terminal_outcome=outcome)
        if ctx.pending_nodes:
            return _Jump(ctx.pending_nodes.pop())
        return _Stop(True)
    return _Jump(next_node)


@interaction_diagnostics.trace_runner
def run_minimal_runtime_plan(
    plan: RuntimePlan,
    max_steps: int = 100,
    *,
    self_check: bool = False,
    skip_wait: bool = False,
    probe_executor: ProbeExecutor | None = None,
    watcher_probe_executor: ProbeExecutor | None = None,
    input_executor: InputExecutor | None = None,
    action_pool_chooser: Callable[..., Any] | None = None,
    controller_task_executor: ControllerTaskExecutor | None = None,
    controller_task_real_input: bool = False,
    goal_dispatch_executor: GoalDispatchExecutor | None = None,
    goal_dispatch_executor_real_input: bool = False,
    scene_state_provider: SceneStateProvider | None = None,
    observation_barrier_awaiter: ObservationBarrierAwaiter | None = None,
    desktop_operator_resolver: DesktopOperatorResolver | None = None,
    desktop_target_admitter: DesktopTargetAdmitter | None = None,
    desktop_target_consumer: DesktopTargetConsumer | None = None,
    desktop_operator_recovery_resolver: DesktopOperatorRecoveryResolver | None = None,
    desktop_recovery_confirmer: DesktopRecoveryConfirmer | None = None,
    strategy_selector: StrategySelector | None = None,
    strategy_utility_projector: StrategyUtilityProjector | None = None,
    strategy_episode_committer: StrategyEpisodeCommitter | None = None,
    strategy_candidate_episode_committer: StrategyCandidateEpisodeCommitter | None = None,
    strategy_episode_checkpoint_committer: Callable[..., Any] | None = None,
    strategy_commit_confirmer: StrategyCommitConfirmer | None = None,
    natural_language_goal_adapter: NaturalLanguageGoalAdapter | None = None,
    inflight_task_emergency_release: InFlightTaskEmergencyRelease | None = None,
    conditional_handoff_release: Callable[[str], bool] | None = None,
    default_reentry_block_reason: Callable[[str], str] | None = None,
    recovery_admission_check: Callable[[], str] | None = None,
    controlled_workspace_executor: ControlledWorkspaceExecutor | None = None,
    telemetry_clock_ns: Callable[[], int] | None = None,
    decision_clock_ms: Callable[[], int | float] | None = None,
    replay_monotonic_fn: Callable[[], float] | None = None,
    run_control: RunControl | None = None,
    run_timeout_ms: int | None = None,
    runtime_event_callback: RuntimeEventCallback | None = None,
    runtime_audit_event_callback: RuntimeEventCallback | None = None,
    runtime_audit_event_filter: RuntimeEventFilter | None = None,
    execution_evidence_sink: Callable[[dict[str, Any]], None] | None = None,
    detection_bus_v2: Any | None = None,
    detection_bus_v2_monitor_query_claim: bool = False,
    detection_bus_v2_monitor_ack_on_legacy_accept: bool = False,
    detection_bus_v2_monitor_result_projection: bool = False,
    detection_bus_v2_monitor_shadow_route_decision: bool = False,
    detection_bus_v2_monitor_controlled_route_feature_flag: bool = False,
    detection_bus_v2_monitor_controlled_route_readiness_passed: bool = False,
    detection_bus_v2_monitor_controlled_route_test_mode: bool = False,
    detection_bus_v2_monitor_controlled_route_fault_injection: str = "",
    detection_bus_v2_monitor_wait_event_dynamic_query_claim: bool = False,
    detection_bus_v2_monitor_wait_event_result_projection: bool = False,
    detection_bus_v2_monitor_wait_event_guarded_ack: bool = False,
    detection_bus_v2_monitor_wait_event_shadow_route_decision: bool = False,
    detection_bus_v2_monitor_wait_event_controlled_route_feature_flag: bool = False,
    detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed: bool = False,
    detection_bus_v2_monitor_wait_event_controlled_route_test_mode: bool = False,
    detection_bus_v2_monitor_wait_event_controlled_route_budget: int = 1,
    detection_bus_v2_monitor_wait_event_controlled_route_fault_injection: str = "",
    detection_bus_v2_monitor_wait_event_guarded_ack_fault_injection: str = "",
    detection_bus_v2_monitor_wait_event_claim_lease_ms: int = 100,
    initial_variable_store: dict[str, Any] | None = None,
    initial_recognition_results: dict[str, dict[str, Any]] | None = None,
    initial_data_outputs: dict[str, dict[str, Any]] | None = None,
    controlled_subblueprint_call_stack: bool = False,
    subblueprint_call_executor: ControlledSubBlueprintCallExecutor | None = None,
    limited_subblueprint_runtime_candidate: bool = False,
    limited_subblueprint_allowed_ops: set[str] | frozenset[str] | None = None,
    subblueprint_runtime_execution_foundation: bool = False,
    subblueprint_runtime_foundation_allowed_ops: set[str] | frozenset[str] | None = None,
    global_watcher_scheduler_enabled: bool = False,
    global_watcher_allow_jump: bool = True,
    global_watcher_scheduler_max_watchers: int = 64,
    global_watcher_scheduler_max_jump_requests: int = 32,
    ocr_runtime_enabled: bool = False,
    ocr_watcher_monitor_limited_enabled: bool = False,
    ocr_executor: OCRExecutor | None = None,
    ocr_detection_bus_ttl_ms: int = 1000,
    yolo_runtime_enabled: bool = False,
    yolo_watcher_monitor_limited_enabled: bool = False,
    yolo_executor: YOLOExecutor | None = None,
    yolo_detection_bus_ttl_ms: int = 1000,
) -> RuntimeRunResult:
    """Execute one compiled plan with one run-local context and control loop.

    The loop owns budgets, interrupts, lifecycle events, routing and terminal
    settlement. Domain handlers return a node outcome, an explicit jump or a
    stop request. Services and real-input authority come from the caller.
    Structural self-checks and controlled calls retain their admission rules.
    """

    subblueprint_calls = list(getattr(plan, "subblueprint_calls", []) or [])
    if limited_subblueprint_runtime_candidate and subblueprint_runtime_execution_foundation:
        error = "SUBBLUEPRINT_RUNTIME_GATE_CONFLICT"
        return RuntimeRunResult(ok=False, error=error, mode="subblueprint_runtime_foundation_rejected", run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
    if subblueprint_runtime_execution_foundation and not controlled_subblueprint_call_stack:
        error = "SUBBLUEPRINT_RUNTIME_FOUNDATION_REQUIRES_CONTROLLED_CALL_STACK"
        return RuntimeRunResult(ok=False, error=error, mode="subblueprint_runtime_foundation_rejected", run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
    if subblueprint_calls and not controlled_subblueprint_call_stack:
        call_ids = [str(getattr(item, "id", "") or "") for item in subblueprint_calls]
        error = (
            "SUBBLUEPRINT_CALL_RUNTIME_DISABLED: non-executable RuntimePlan call contract contains "
            + ", ".join(item for item in call_ids if item)
        )
        return RuntimeRunResult(
            ok=False,
            error=error,
            mode="subblueprint_call_plan_only",
            run_state="failed",
            log_lines=[f"[RUN_BLOCKED] {error}"],
        )
    if limited_subblueprint_runtime_candidate and not controlled_subblueprint_call_stack:
        error = "SUBBLUEPRINT_LIMITED_RUNTIME_REQUIRES_CONTROLLED_CALL_STACK"
        return RuntimeRunResult(ok=False, error=error, mode="subblueprint_limited_runtime_rejected", run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
    if subblueprint_calls and controlled_subblueprint_call_stack:
        formal_runtime_gate = bool(subblueprint_runtime_execution_foundation)
        limited_runtime_gate = bool(limited_subblueprint_runtime_candidate)
        if formal_runtime_gate or limited_runtime_gate:
            error_prefix = (
                "SUBBLUEPRINT_RUNTIME_FOUNDATION"
                if formal_runtime_gate
                else "SUBBLUEPRINT_LIMITED_RUNTIME"
            )
            reject_mode = (
                "subblueprint_runtime_foundation_rejected"
                if formal_runtime_gate
                else "subblueprint_limited_runtime_rejected"
            )
            if self_check:
                error = f"{error_prefix}_REQUIRES_NORMAL_MODE"
                return RuntimeRunResult(ok=False, error=error, mode=reject_mode, run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
            configured_allowed_ops = (
                subblueprint_runtime_foundation_allowed_ops
                if formal_runtime_gate
                else limited_subblueprint_allowed_ops
            )
            allowed_ops = frozenset(str(item) for item in (configured_allowed_ops or set()))
            if not allowed_ops:
                error = f"{error_prefix}_ALLOWLIST_REQUIRED"
                return RuntimeRunResult(ok=False, error=error, mode=reject_mode, run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
            unsafe_ops = sorted({str(item.op) for item in plan.nodes if item.enabled and str(item.op) not in allowed_ops})
            if unsafe_ops:
                error = f"{error_prefix}_UNSAFE_PARENT_OP: " + ", ".join(unsafe_ops)
                return RuntimeRunResult(ok=False, error=error, mode=reject_mode, run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
            if any(bool(getattr(item, "enabled", True)) for item in plan.watchers):
                error = f"{error_prefix}_WATCHER_FORBIDDEN"
                return RuntimeRunResult(ok=False, error=error, mode=reject_mode, run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
        elif not self_check:
            error = "SUBBLUEPRINT_CONTROLLED_RUNNER_REQUIRES_SELF_CHECK"
            return RuntimeRunResult(ok=False, error=error, mode="subblueprint_controlled_rejected", run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
        if subblueprint_call_executor is None:
            error = (
                "SUBBLUEPRINT_RUNTIME_FOUNDATION_EXECUTOR_REQUIRED"
                if formal_runtime_gate
                else "SUBBLUEPRINT_CONTROLLED_RUNNER_EXECUTOR_REQUIRED"
            )
            reject_mode = (
                "subblueprint_runtime_foundation_rejected"
                if formal_runtime_gate
                else "subblueprint_controlled_rejected"
            )
            return RuntimeRunResult(ok=False, error=error, mode=reject_mode, run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])
        if probe_executor is not None or watcher_probe_executor is not None or input_executor is not None:
            error = (
                "SUBBLUEPRINT_RUNTIME_FOUNDATION_REAL_EXECUTOR_FORBIDDEN"
                if formal_runtime_gate
                else (
                    "SUBBLUEPRINT_LIMITED_RUNTIME_REAL_EXECUTOR_FORBIDDEN"
                    if limited_runtime_gate
                    else "SUBBLUEPRINT_CONTROLLED_RUNNER_REAL_EXECUTOR_FORBIDDEN"
                )
            )
            reject_mode = (
                "subblueprint_runtime_foundation_rejected"
                if formal_runtime_gate
                else (
                    "subblueprint_limited_runtime_rejected"
                    if limited_runtime_gate
                    else "subblueprint_controlled_rejected"
                )
            )
            return RuntimeRunResult(ok=False, error=error, mode=reject_mode, run_state="failed", log_lines=[f"[RUN_BLOCKED] {error}"])

    ctx = _RunnerContext(
        mock_probe=_mock_probe,
        plan=plan,
        max_steps=max_steps,
        self_check=self_check,
        skip_wait=skip_wait,
        probe_executor=probe_executor,
        watcher_probe_executor=watcher_probe_executor,
        input_executor=input_executor,
        action_pool_chooser=action_pool_chooser,
        controller_task_executor=controller_task_executor,
        controller_task_real_input=controller_task_real_input,
        goal_dispatch_executor=goal_dispatch_executor,
        goal_dispatch_executor_real_input=goal_dispatch_executor_real_input,
        scene_state_provider=scene_state_provider,
        observation_barrier_awaiter=observation_barrier_awaiter,
        desktop_operator_resolver=desktop_operator_resolver,
        desktop_target_admitter=desktop_target_admitter,
        desktop_target_consumer=desktop_target_consumer,
        desktop_operator_recovery_resolver=desktop_operator_recovery_resolver,
        desktop_recovery_confirmer=desktop_recovery_confirmer,
        strategy_selector=strategy_selector,
        strategy_utility_projector=strategy_utility_projector,
        strategy_episode_committer=strategy_episode_committer,
        strategy_candidate_episode_committer=strategy_candidate_episode_committer,
        strategy_episode_checkpoint_committer=strategy_episode_checkpoint_committer,
        strategy_commit_confirmer=strategy_commit_confirmer,
        natural_language_goal_adapter=natural_language_goal_adapter,
        inflight_task_emergency_release=inflight_task_emergency_release,
        conditional_handoff_release=conditional_handoff_release,
        default_reentry_block_reason=default_reentry_block_reason,
        recovery_admission_check=recovery_admission_check,
        controlled_workspace_executor=controlled_workspace_executor,
        telemetry_clock_ns=telemetry_clock_ns,
        decision_clock_ms=decision_clock_ms,
        replay_monotonic_fn=replay_monotonic_fn,
        run_control=run_control,
        run_timeout_ms=run_timeout_ms,
        runtime_event_callback=runtime_event_callback,
        runtime_audit_event_callback=runtime_audit_event_callback,
        runtime_audit_event_filter=runtime_audit_event_filter,
        execution_evidence_sink=execution_evidence_sink,
        detection_bus_v2=detection_bus_v2,
        detection_bus_v2_monitor_query_claim=detection_bus_v2_monitor_query_claim,
        detection_bus_v2_monitor_ack_on_legacy_accept=detection_bus_v2_monitor_ack_on_legacy_accept,
        detection_bus_v2_monitor_result_projection=detection_bus_v2_monitor_result_projection,
        detection_bus_v2_monitor_shadow_route_decision=detection_bus_v2_monitor_shadow_route_decision,
        detection_bus_v2_monitor_controlled_route_feature_flag=detection_bus_v2_monitor_controlled_route_feature_flag,
        detection_bus_v2_monitor_controlled_route_readiness_passed=detection_bus_v2_monitor_controlled_route_readiness_passed,
        detection_bus_v2_monitor_controlled_route_test_mode=detection_bus_v2_monitor_controlled_route_test_mode,
        detection_bus_v2_monitor_controlled_route_fault_injection=detection_bus_v2_monitor_controlled_route_fault_injection,
        detection_bus_v2_monitor_wait_event_dynamic_query_claim=detection_bus_v2_monitor_wait_event_dynamic_query_claim,
        detection_bus_v2_monitor_wait_event_result_projection=detection_bus_v2_monitor_wait_event_result_projection,
        detection_bus_v2_monitor_wait_event_guarded_ack=detection_bus_v2_monitor_wait_event_guarded_ack,
        detection_bus_v2_monitor_wait_event_shadow_route_decision=detection_bus_v2_monitor_wait_event_shadow_route_decision,
        detection_bus_v2_monitor_wait_event_controlled_route_feature_flag=detection_bus_v2_monitor_wait_event_controlled_route_feature_flag,
        detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed=detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed,
        detection_bus_v2_monitor_wait_event_controlled_route_test_mode=detection_bus_v2_monitor_wait_event_controlled_route_test_mode,
        detection_bus_v2_monitor_wait_event_controlled_route_budget=detection_bus_v2_monitor_wait_event_controlled_route_budget,
        detection_bus_v2_monitor_wait_event_controlled_route_fault_injection=detection_bus_v2_monitor_wait_event_controlled_route_fault_injection,
        detection_bus_v2_monitor_wait_event_guarded_ack_fault_injection=detection_bus_v2_monitor_wait_event_guarded_ack_fault_injection,
        detection_bus_v2_monitor_wait_event_claim_lease_ms=detection_bus_v2_monitor_wait_event_claim_lease_ms,
        initial_variable_store=initial_variable_store,
        initial_recognition_results=initial_recognition_results,
        initial_data_outputs=initial_data_outputs,
        controlled_subblueprint_call_stack=controlled_subblueprint_call_stack,
        subblueprint_call_executor=subblueprint_call_executor,
        limited_subblueprint_runtime_candidate=limited_subblueprint_runtime_candidate,
        subblueprint_runtime_execution_foundation=subblueprint_runtime_execution_foundation,
        global_watcher_scheduler_enabled=global_watcher_scheduler_enabled,
        global_watcher_allow_jump=global_watcher_allow_jump,
        global_watcher_scheduler_max_watchers=global_watcher_scheduler_max_watchers,
        global_watcher_scheduler_max_jump_requests=global_watcher_scheduler_max_jump_requests,
        ocr_runtime_enabled=ocr_runtime_enabled,
        ocr_watcher_monitor_limited_enabled=ocr_watcher_monitor_limited_enabled,
        ocr_executor=ocr_executor,
        ocr_detection_bus_ttl_ms=ocr_detection_bus_ttl_ms,
        yolo_runtime_enabled=yolo_runtime_enabled,
        yolo_watcher_monitor_limited_enabled=yolo_watcher_monitor_limited_enabled,
        yolo_executor=yolo_executor,
        yolo_detection_bus_ttl_ms=yolo_detection_bus_ttl_ms,
    )
    ctx.emit_runtime_event("run_started", state=str(ctx.control.state), detail=f"timeout_ms={ctx.control.run_timeout_ms}")

    if ctx.runtime_event_callback is not None and getattr(ctx.control, "sleep_pump", None) is None:
        def _runtime_sleep_pump() -> None:
            ctx.emit_runtime_event("sleep_tick", state=str(ctx.control.state), detail="cooperative_sleep")
        ctx.control.sleep_pump = _runtime_sleep_pump
    ctx.global_watcher_scheduler.start()
    if ctx.global_watcher_scheduler_error:
        ctx.logs.append(f"[RUN_BLOCKED] {ctx.global_watcher_scheduler_error}")
        return _make_result(ctx, _Stop(False, ctx.global_watcher_scheduler_error))
    if ctx.default_handoff_nodes and (ctx.conditional_handoff_release is None or ctx.default_reentry_block_reason is None):
        return _make_result(ctx, _Stop(False, "DEFAULT_HANDOFF_INPUT_OWNER_REQUIRED"))
    if ctx.ocr_runtime_error:
        ctx.logs.append(f"[RUN_BLOCKED] {ctx.ocr_runtime_error}")
        return _make_result(ctx, _Stop(False, ctx.ocr_runtime_error))
    if ctx.yolo_runtime_error:
        ctx.logs.append(f"[RUN_BLOCKED] {ctx.yolo_runtime_error}")
        return _make_result(ctx, _Stop(False, ctx.yolo_runtime_error))

    previous_sleep_pump = getattr(ctx.control, "sleep_pump", None)
    if ctx.global_watcher_scheduler.active:
        def _global_watcher_sleep_pump() -> None:
            if previous_sleep_pump is not None:
                previous_sleep_pump()
            _run_global_watcher_scheduler_tick(ctx, "cooperative_sleep")
        ctx.control.sleep_pump = _global_watcher_sleep_pump

    budget_error = f"max_steps exceeded: {ctx.max_steps}"
    for _ in count() if ctx.continuous else range(ctx.max_steps):
        if ctx.continuous and ctx.control.tick_index - ctx.control.last_cooperative_wait_tick >= ctx.max_steps:
            interrupted = ctx.control_interrupt_result(ctx.current, "before_node")
            if interrupted is not None:
                return _make_result(ctx, interrupted)
            budget_error = f"continuous steps without a cooperative wait exceeded: {ctx.max_steps}"
            break
        if ctx.global_watcher_scheduler.active:
            _run_global_watcher_scheduler_tick(ctx, "before_node")
            if ctx.pending_global_watcher_jump:
                target = ctx.pending_global_watcher_jump
                ctx.pending_global_watcher_jump = ""
                if target != ctx.current:
                    ctx.logs.append(f"[GLOBAL_WATCHER] jump current={ctx.current} target={target}")
                    ctx.trace.append(RuntimeTraceEvent(ctx.current, "global_watcher_jump", "success", f"target={target}"))
                    ctx.current = target
        interrupt_result = ctx.control_interrupt_result(ctx.current, "before_node")
        if interrupt_result is not None:
            return _make_result(ctx, interrupt_result)
        if ctx.recovering_instance and (recovery_block := ctx.recovery_admission_check()):
            return _make_result(ctx, _Stop(False, recovery_block))
        ctx.control.tick(node_id=ctx.current, detail="node_enter")
        ctx.emit_runtime_event("node_enter", node_id=ctx.current, detail="node_enter", state=str(ctx.control.state))
        interrupt_result = ctx.control_interrupt_result(ctx.current, "after_node_enter")
        if interrupt_result is not None:
            return _make_result(ctx, interrupt_result)

        call_plan = ctx.subblueprint_call_map.get(ctx.current)
        if call_plan is not None:
            result = _call_subblueprint(ctx, call_plan)
            if isinstance(result, _Stop):
                return _make_result(ctx, result)
            ctx.current = result.next_node
            continue

        node = ctx.nodes.get(ctx.current)
        if node is None:
            return _make_result(ctx, _Stop(False, f"entry/current node not found: {ctx.current}"))
        if not node.enabled:
            if ctx.self_check:
                ctx.logs.append(f"[SELF_CHECK] skip disabled node={ctx.current}")
                ctx.trace.append(RuntimeTraceEvent(ctx.current, node.op, "skipped", "disabled node skipped in self-check"))
                next_node = _next_node_for_outcome(ctx.plan, ctx.current, "success")
                if next_node is None:
                    return _make_result(ctx, _Stop(True))
                ctx.current = next_node
                continue
            failure = _runner_failure_fact(node, "NODE_FAILURE", dispatch_state="NOT_RECORDED")
            return _make_result(ctx, _Stop(False, f"node disabled: {ctx.current}", failure_diagnostic=failure))

        capability_event, capability_error = ctx.capability_invocation_lifecycle.before_node(
            node,
            data_outputs=ctx.data_outputs,
        )
        if capability_error:
            ctx.logs.append(f"[CAPABILITY] {capability_error}")
            ctx.trace.append(
                RuntimeTraceEvent(
                    ctx.current,
                    "capability_invocation",
                    "failure",
                    capability_error,
                    provenance=dict(node.provenance or {}),
                )
            )
            return _make_result(ctx, _Stop(False, capability_error))

        if capability_event is not None:
            if capability_event.instance_path == ctx.recovering_instance:
                for child_node in ctx.plan.nodes:
                    path = child_node.provenance.get("instance_path", "")
                    if path == ctx.recovering_instance or path.startswith(ctx.recovering_instance + "/"):
                        for outputs in (ctx.data_outputs, ctx.recognition_results, ctx.input_results, ctx.action_targets):
                            outputs.pop(child_node.id, None)
            if ctx.track_task_progress:
                ctx.task_progress.begin_stage(capability_event.instance_path, ctx.data_outputs)
            if ctx.active_handoff_episode is not None and capability_event.invocation_id:
                ctx.active_handoff_episode["child_invocations"].append(
                    {
                        "invocation_id": str(capability_event.invocation_id),
                        "import_id": str(capability_event.import_id),
                        "instance_path": str(capability_event.instance_path),
                    }
                )
            ctx.logs.append(
                f"[CAPABILITY] start invocation={capability_event.invocation_id} "
                f"import={capability_event.import_id} {capability_event.detail}"
            )
            ctx.emit_runtime_event(
                capability_event.event,
                node_id=ctx.current,
                detail=capability_event.detail,
                state=str(ctx.control.state),
                invocation_id=capability_event.invocation_id,
                import_id=capability_event.import_id,
                instance_path=capability_event.instance_path,
                runner_owned=True,
            )
        capability_deadline_error = ctx.capability_invocation_lifecycle.deadline_error_for_node(node)
        if capability_deadline_error:
            ctx.logs.append(f"[CAPABILITY] {capability_deadline_error}")
            return _make_result(ctx, _Stop(False, capability_deadline_error, terminal_outcome="timeout"))

        ctx.node_variable_store = ctx.capability_invocation_lifecycle.local_variable_store_for(
            node, ctx.variable_store
        )
        ctx.node_timer_store = ctx.capability_invocation_lifecycle.local_timer_store_for(
            node, ctx.timer_store
        )

        ctx.visited.append(ctx.current)
        step = _dispatch_node(ctx, node)
        if isinstance(step, _Stop):
            return _make_result(ctx, step)
        if isinstance(step, _Jump):
            ctx.current = step.next_node
            continue
        outcome, detail = step.outcome, step.detail
        evaluated_recognition_miss = step.evaluated_recognition_miss
        target_from_miss = step.target_from_miss
        controlled_route_next_node_override = step.controlled_route_next_node_override
        explicit_terminal_failure_reason = step.explicit_terminal_failure_reason

        # Only an evaluated negative on a real frame qualifies. A generic failure
        # (including an unavailable observer) is not evidence of target absence.
        ctx.recognition_misses.discard(ctx.current)
        recognition = ctx.recognition_results.get(ctx.current, {})
        negative_frame = (
            evaluated_recognition_miss and recognition.get("matched") is False
            and recognition.get("evidence_origin") != "synthetic"
            and not _evidence_mock_or_stale_kind(recognition)
        )
        if outcome == "failure" and (negative_frame or target_from_miss):
            ctx.recognition_misses.add(ctx.current)
        if outcome == "failure" and evaluated_recognition_miss and ctx.plan.outgoing_exec_edges(ctx.current, RECOVERY_PORT):
            interrupt_result = ctx.control_interrupt_result(ctx.current, "before_recognition_recovery")
            if interrupt_result is not None:
                return _make_result(ctx, interrupt_result)
            recovery_block = (ctx.recovery_admission_check() if ctx.recovery_admission_check is not None
                              else "COMPOSED_RECOVERY_ADMISSION_REQUIRED")
            if recovery_block:
                return _make_result(ctx, _Stop(False, recovery_block))
            if not ctx.conditional_handoff_release("recognition_recovery"):
                return _make_result(ctx, _Stop(False, "COMPOSED_RECOVERY_INPUT_RELEASE_UNCONFIRMED"))
            outcome = RECOVERY_PORT
            ctx.recovering_instance = node.provenance["instance_path"].partition("/")[0]

        capability_terminal_event, capability_terminal_error = (
            ctx.capability_invocation_lifecycle.after_node(
                node,
                outcome=outcome,
                data_outputs=ctx.data_outputs,
            )
        )
        if capability_terminal_event is not None:
            if (capability_terminal_event.instance_path == ctx.recovering_instance
                    and outcome != RECOVERY_PORT):
                ctx.recovering_instance = ""
            if ctx.track_task_progress:
                ctx.task_progress.end_stage(capability_terminal_event.terminal_result)
            if ctx.active_handoff_episode is not None and (
                capability_terminal_error
                or "status=FAILED" in str(capability_terminal_event.detail or "")
                or "status=TIMED_OUT" in str(capability_terminal_event.detail or "")
                or "status=CANCELLED" in str(capability_terminal_event.detail or "")
            ):
                ctx.active_handoff_episode["child_execution_error"] = str(
                    capability_terminal_error or capability_terminal_event.detail or "CAPABILITY_INVOCATION_FAILED"
                )
            ctx.logs.append(
                f"[CAPABILITY] terminal invocation={capability_terminal_event.invocation_id} "
                f"import={capability_terminal_event.import_id} "
                f"{capability_terminal_event.detail}"
            )
            ctx.emit_runtime_event(
                capability_terminal_event.event,
                node_id=ctx.current,
                detail=capability_terminal_event.detail,
                state=str(ctx.control.state),
                invocation_id=capability_terminal_event.invocation_id,
                import_id=capability_terminal_event.import_id,
                instance_path=capability_terminal_event.instance_path,
                runner_owned=True,
                **({"capability_terminal_evidence": capability_terminal_event.terminal_evidence} if ctx.continuous else {}),
            )
        if capability_terminal_error:
            ctx.trace.append(
                RuntimeTraceEvent(
                    ctx.current,
                    "capability_invocation",
                    "timeout",
                    capability_terminal_error,
                    provenance=dict(node.provenance or {}),
                )
            )
            return _make_result(ctx, _Stop(False, capability_terminal_error))

        if node.op in (SCENE_STATE_SOURCE_OP, "await_fresh_observation"):
            ctx.observation_trace_positions[ctx.current] = ctx.trace.total
        ctx.trace.append(RuntimeTraceEvent(ctx.current, node.op, outcome, detail))
        if outcome == "failure" and ctx.current in ctx.recognition_misses:
            ctx.pending_miss_cause = ctx.trace[-1]
        elif node.op not in ("log", "wait") or outcome != "success":
            ctx.pending_miss_cause = None
        interaction_diagnostics.record("node_result", op=node.op, outcome=outcome)
        ctx.emit_runtime_event("node_exit", node_id=ctx.current, detail=f"{node.op} {outcome} {detail}".strip(), state=str(ctx.control.state),
            node_op=node.op, outcome=outcome)
        interrupt_result = ctx.control_interrupt_result(ctx.current, "after_node")
        if interrupt_result is not None:
            return _make_result(ctx, interrupt_result)
        if explicit_terminal_failure_reason:
            ctx.emit_runtime_event(
                "explicit_terminal_failure",
                node_id=ctx.current,
                detail=explicit_terminal_failure_reason,
                state=str(ctx.control.state),
                outcome="failure",
                runner_owned=True,
            )
            return _make_result(ctx, _Stop(False, explicit_terminal_failure_reason,
                **({"failure_provenance": {**dict(node.provenance or {}), "terminal_node_id": ctx.current,
                                          **ctx.data_outputs[ctx.current],
                                          **({"evaluated_recognition_miss": True, "runner_owned": True,
                                              "reason": explicit_terminal_failure_reason}
                                             if ctx.data_outputs[ctx.current]["cause_node_id"] in ctx.recognition_misses else {})}}
                   if isinstance(ctx.data_outputs.get(ctx.current), dict) and ctx.data_outputs[ctx.current].get("cause_node_id") else {}),
            ))

        if node.op == "flow_sequence" and outcome == "success":
            branch_nodes = _sequence_next_nodes(ctx.plan, ctx.current)
            if branch_nodes:
                if ctx.continuous and len(ctx.pending_nodes) + len(branch_nodes) - 1 > ctx.max_steps:
                    budget_error = f"continuous pending sequence branches exceeded: {ctx.max_steps}"
                    break
                ctx.pending_nodes.extend(reversed(branch_nodes[1:]))
                ctx.current = branch_nodes[0]
                continue

        next_node = (
            controlled_route_next_node_override
            if controlled_route_next_node_override is not None
            else _next_node_for_outcome(ctx.plan, ctx.current, outcome)
        )
        interaction_diagnostics.runner_event("branch_selected", ctx.control.run_id, ctx.current,
            str(ctx.control.state), outcome=outcome, next_node=next_node or "")
        if next_node is None:
            if outcome in {"failure", "timeout", "cancelled_before_issue"} or (
                outcome == "rejected"
                and node.spec == TASK_CAPABILITY_INVOCATION_SPEC_ID
                and (
                    node.params.get(TIMED_DIRECTIONAL_BINDING_PARAM)
                    or node.params.get(WEIGHTED_ACTION_POOL_BINDING_PARAM)
                )
            ):
                if node.op == "state_assert" and outcome == "failure":
                    ctx.logs.append(f"[STATE_WARN] {ctx.current} assert failed but no failure edge exists")
                failure = _runner_failure_fact(node, "ROUTE_TERMINATED", source_port=outcome, dispatch_state="NOT_RECORDED")
                if ctx.current in ctx.recognition_misses:
                    failure["evaluated_recognition_miss"] = True
                return _make_result(ctx, _Stop(
                    False, f"node outcome {outcome} at {ctx.current} and no {outcome} edge exists",
                    failure_diagnostic=failure, terminal_outcome=outcome,
                ))
            if ctx.pending_nodes:
                ctx.current = ctx.pending_nodes.pop()
                continue
            return _make_result(ctx, _Stop(True))
        ctx.current = next_node

    return _make_result(ctx, _Stop(False, budget_error))
