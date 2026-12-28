"""Active goal binding, supervised dispatch and feedback."""
from __future__ import annotations

import time
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any, Mapping

from automation_studio.action_effect_verification import evaluate_orchestrator_episode_verdict
from automation_studio.active_goal_dispatch import (
    ActiveGoalDispatchEnvelope,
    ActiveGoalDispatchResult,
    GoalDispatchReceipt,
    controller_task_node_from_dispatch_envelope,
    goal_dispatch_receipt_from_controller_task_result,
    goal_result_feedback_from_dispatch_receipt,
    normalize_goal_dispatch_receipt,
    resolve_active_goal_dispatch,
)
from automation_studio.decision_profile_stack import evaluate_contextual_decision_profile_stack
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.minimap_grid_navigation import plan_corridor_hold
from automation_studio.nodes.task_flow import (
    TASK_CAPABILITY_INVOCATION_SPEC_ID,
    TIMED_DIRECTIONAL_BINDING_PARAM,
    WEIGHTED_ACTION_POOL_BINDING_PARAM,
    resolve_timed_directional_controller_params,
)
from automation_studio.strategy_candidate_episode import build_strategy_dispatch_evidence
from automation_studio.weighted_action_pool import apply_weighted_action_pool_strategy_overrides

from ._runner_orchestrator import (
    _active_goal_from_intent,
    _build_orchestrator_stage_scene_state,
    _clear_or_settle_intent_cycle,
    _record_settled_orchestrator_episode,
)
from ._runner_state import (
    ControllerTaskEventCallback,
    _NodeOutcome,
    _RunnerContext,
    _StepResult,
    _Stop,
)
from ._runner_values import _resolve_bound_value, _resource_value_for_binding
from .controller_task import RuntimeControllerTaskResult, normalize_controller_task_result
from .inflight_task import (
    TaskSupervisionPolicy,
    ControllerTaskCancellationToken,
    InFlightTaskIdentity,
    normalize_task_supervision_policy,
)
from .models import RuntimeNode


@dataclass(slots=True)
class _DispatchAttempt:
    """Facts shared by the mutually exclusive controller and atomic paths of one step."""

    result: ActiveGoalDispatchResult
    route_outcome: str
    runner_managed_inflight: bool
    cancellation_timeout_ms: int
    dispatch_by_binding_kind: bool
    receipt: GoalDispatchReceipt | None = None
    bridged_task_record: dict[str, Any] | None = None
    cancellation_receipt_payload: dict[str, Any] | None = None
    cancelled_task_dispatch_receipt: dict[str, Any] | None = None
    cancelled_goal_result_feedback: dict[str, Any] | None = None
    replacement_dispatch_barrier_open: bool = False
    supervision_violation_payload: dict[str, Any] | None = None
    task_supervision_policy: TaskSupervisionPolicy | None = None


def active_goal_dispatch(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    current_phase_identity = (
        ctx.state_machine.current_state, ctx.state_machine.active_scope, ctx.state_machine.transition_count
    )
    if any(
        gate in ctx.data_outputs
        and not ctx.data_outputs[gate].get("reentry_admitted")
        and not (
            ctx.data_outputs[gate].get("returned")
            and (ctx.data_outputs[gate].get("handoff") or {}).get("phase_identity") != current_phase_identity
        )
        for gate in ctx.default_handoff_nodes.get(ctx.current, ())
    ):
        return _Stop(False, "DEFAULT_BEHAVIOR_REENTRY_NOT_ADMITTED")
    raw_active_goal = _resolve_bound_value(
        node, "active_goal", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_active_goal is None:
        raw_active_goal = node.params.get("active_goal")
    if isinstance(raw_active_goal, dict) and "current_active_goal" in raw_active_goal:
        raw_active_goal = raw_active_goal.get("current_active_goal")
    elif isinstance(raw_active_goal, dict) and "active_goal" in raw_active_goal:
        raw_active_goal = raw_active_goal.get("active_goal")

    raw_bindings = _resolve_bound_value(
        node, "executor_bindings", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    bound_reference = raw_bindings
    if raw_bindings is None:
        raw_bindings = node.params.get("executor_bindings", node.params.get("bindings", []))
    if isinstance(raw_bindings, dict) and "executor_bindings" in raw_bindings:
        raw_bindings = raw_bindings.get("executor_bindings")

    raw_dispatch_allowed = _resolve_bound_value(
        node, "dispatch_allowed", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_dispatch_allowed is None:
        raw_dispatch_allowed = node.params.get("dispatch_allowed", True)
    dispatch_allowed = bool(raw_dispatch_allowed)

    decision_now_ms, decision_clock_source = ctx.runner_owned_now_ms(node)
    selected_stage_intent: dict[str, Any] | None = None
    stage_optimization_policy: dict[str, Any] | None = None
    strategy_selection_failed = False
    strategy_selection_detail = ""
    applied_timed_params: dict[str, Any] = {}
    corridor_hold: dict[str, Any] | None = None
    corridor_watch: dict[str, Any] | None = None
    applied_pool_params: dict[str, Any] = {}
    resuming_open_stage_cycle = bool(
        node.spec == TASK_CAPABILITY_INVOCATION_SPEC_ID
        and ctx.active_stage_cycle is not None
        and ctx.active_stage_cycle.get("capability_node_id") == ctx.current
        and ctx.active_stage_cycle.get("phase_identity") == current_phase_identity
    )
    if resuming_open_stage_cycle:
        if isinstance(ctx.active_stage_cycle.get("selected_active_intent"), Mapping):
            selected_stage_intent = deepcopy(dict(ctx.active_stage_cycle["selected_active_intent"]))
        if isinstance(ctx.active_stage_cycle.get("optimization_policy"), Mapping):
            stage_optimization_policy = deepcopy(dict(ctx.active_stage_cycle["optimization_policy"]))
        if isinstance(ctx.active_stage_cycle.get("applied_controller_params"), Mapping):
            applied_timed_params = deepcopy(dict(ctx.active_stage_cycle["applied_controller_params"]))
        if isinstance(ctx.active_stage_cycle.get("applied_action_pool_params"), Mapping):
            applied_pool_params = deepcopy(dict(ctx.active_stage_cycle["applied_action_pool_params"]))
        if isinstance(ctx.active_stage_cycle.get("active_goal"), Mapping):
            raw_active_goal = deepcopy(dict(ctx.active_stage_cycle["active_goal"]))
            min_exp = int(decision_now_ms) + max(1000, int(node.params.get("ttl_ms", 1000) or 1000))
            if int(raw_active_goal.get("expires_at_ms", 0) or 0) < min_exp:
                raw_active_goal["expires_at_ms"] = min_exp
    else:
        if node.input_bindings.get("optimization_policy") is not None:
            pol_val, _ = _resource_value_for_binding(ctx.plan, node, "optimization_policy")
            if isinstance(pol_val, Mapping):
                stage_optimization_policy = deepcopy(dict(pol_val))
        elif isinstance(node.params.get("compiled_strategy_optimization_policy"), Mapping):
            stage_optimization_policy = deepcopy(
                dict(node.params["compiled_strategy_optimization_policy"])
            )
        if node.input_bindings.get("active_intent") is not None:
            bound_intent = _resolve_bound_value(
                node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results
            )
            if isinstance(bound_intent, dict) and "active_intent" in bound_intent:
                bound_intent = bound_intent.get("active_intent")
            if isinstance(bound_intent, Mapping):
                selected_stage_intent = deepcopy(dict(bound_intent))
        elif isinstance(node.params.get("compiled_strategy_decision_stack"), Mapping):
            compiled_stage_stack = dict(node.params["compiled_strategy_decision_stack"])
            stage_require_real = bool(
                compiled_stage_stack.get(
                    "require_real_observation",
                    compiled_stage_stack.get("selection_mode") == "all_matching_star",
                )
            )
            if node.input_bindings.get("scene_state") is not None:
                bound_scene = _resolve_bound_value(
                    node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
                )
            elif stage_require_real:
                bound_scene = {}
            else:
                bound_scene = _build_orchestrator_stage_scene_state(ctx, decision_now_ms)
            stack_eval = evaluate_contextual_decision_profile_stack(
                bound_scene,
                compiled_stage_stack,
                now_ms=decision_now_ms,
                strategy_utility_projector=ctx.strategy_utility_projector,
                require_strategy_projection=True,
                channel_state=ctx.decision_channel_state,
                require_real_observation=stage_require_real,
            )
            if not stack_eval.get("ok") or not stack_eval.get("candidates"):
                strategy_selection_failed = True
                strategy_selection_detail = (
                    f"STAGE_STRATEGY_SELECTION_FAILED:"
                    f"{stack_eval.get('detail') or stack_eval.get('outcome') or 'no_candidate'}"
                )
            else:
                arb_res = arbitrate_intent_candidates(
                    stack_eval.get("candidates", []),
                    now_ms=decision_now_ms,
                    scene_fresh=bool(stack_eval.get("scene_fresh", False)),
                    current_scene_state=bound_scene,
                )
                if not arb_res.ok or arb_res.active_intent is None:
                    strategy_selection_failed = True
                    strategy_selection_detail = (
                        f"STAGE_STRATEGY_ARBITRATION_FAILED:"
                        f"{arb_res.detail or arb_res.outcome or 'no_candidate'}"
                    )
                else:
                    selected_stage_intent = arb_res.active_intent.to_dict()
                    stage_sel_bid = str(
                        dict(selected_stage_intent.get("payload", {}) or {}).get(
                            "decision_profile_binding_id", ""
                        )
                        or ""
                    ).strip()
                    if stage_sel_bid:
                        prev_ch = ctx.decision_channel_state.get(stage_sel_bid, {})
                        ctx.decision_channel_state[stage_sel_bid] = {
                            "last_selected_ms": int(decision_now_ms),
                            "selection_count": int(prev_ch.get("selection_count", 0) or 0) + 1,
                        }
                    ctx.emit_runtime_event(
                        "orchestrator_stage_strategy_selected",
                        node_id=ctx.current,
                        detail=str(
                            selected_stage_intent.get("strategy_id")
                            or selected_stage_intent.get("candidate_id")
                            or ""
                        ),
                        state=str(ctx.control.state),
                        outcome="selected",
                        stage_id=str(ctx.state_machine.current_state or ""),
                        strategy_id=str(selected_stage_intent.get("strategy_id", "") or ""),
                        memory_scope_id=str(
                            selected_stage_intent.get("memory_scope_id", "") or ""
                        ),
                        candidate_id=str(selected_stage_intent.get("candidate_id", "") or ""),
                        base_utility=selected_stage_intent.get("base_utility"),
                        memory_utility_delta=selected_stage_intent.get("memory_utility_delta"),
                        calibration_deficit=selected_stage_intent.get(
                            "calibration_deficit", 0
                        ),
                        partition_complete=selected_stage_intent.get(
                            "partition_complete", True
                        ),
                        effective_utility=selected_stage_intent.get(
                            "effective_utility", selected_stage_intent.get("utility")
                        ),
                        strategy_snapshot_revision=selected_stage_intent.get(
                            "strategy_snapshot_revision"
                        ),
                        **({"corridor_projection": deepcopy(selected_stage_intent["utility_provenance"]["corridor"])}
                           if "corridor" in selected_stage_intent.get("utility_provenance", {}) else {}),
                        controller_params=(
                            deepcopy(selected_stage_intent["payload"].get("controller_params"))
                            if isinstance(selected_stage_intent.get("payload"), Mapping)
                            else None
                        ),
                        action_pool_params=(
                            deepcopy(selected_stage_intent["payload"].get("action_pool_params"))
                            if isinstance(selected_stage_intent.get("payload"), Mapping)
                            else None
                        ),
                        **({"movement_params": deepcopy(selected_stage_intent["payload"]["movement_params"])}
                           if "movement_params" in selected_stage_intent.get("payload", {}) else {}),
                        runner_owned=True,
                    )
        if selected_stage_intent is not None and not strategy_selection_failed:
            materialized_goal = _active_goal_from_intent(ctx,
                selected_stage_intent,
                raw_active_goal,
                decision_now_ms=decision_now_ms,
                ttl_ms=int(node.params.get("ttl_ms", 1000) or 1000),
            )
            if materialized_goal is not None:
                raw_active_goal = materialized_goal
            else:
                strategy_selection_failed = True
                strategy_selection_detail = "STAGE_STRATEGY_GOAL_MATERIALIZATION_FAILED"

    if strategy_selection_failed:
        dispatch_result = ActiveGoalDispatchResult(
            ok=False,
            outcome="failure",
            detail=strategy_selection_detail,
            diagnostics={"runner_owned": True, "strategy_selection_failed": True},
        )
    else:
        dispatch_result = resolve_active_goal_dispatch(
            raw_active_goal,
            bindings=raw_bindings,
            now_ms=decision_now_ms,
            ttl_ms=int(node.params.get("ttl_ms", 1000) or 1000),
        )
    execute = bool(node.params.get("execute", False))
    dispatch_via_controller_task = bool(node.params.get("dispatch_via_controller_task", False))
    dispatch_by_binding_kind = bool(node.params.get("dispatch_by_binding_kind", False))
    runner_managed_inflight = bool(node.params.get("runner_managed_inflight", False))
    cancellation_timeout_ms = max(1, int(node.params.get("cancellation_timeout_ms", 500) or 500))
    allow_real_input = bool(node.params.get("allow_real_input", False))
    timed_binding = node.params.get(TIMED_DIRECTIONAL_BINDING_PARAM) if node.spec == TASK_CAPABILITY_INVOCATION_SPEC_ID else None
    pool_binding = node.params.get(WEIGHTED_ACTION_POOL_BINDING_PARAM) if node.spec == TASK_CAPABILITY_INVOCATION_SPEC_ID else None
    managed_binding = timed_binding or pool_binding
    controller_real_input_requested = bool(
        ctx.controller_task_real_input or (managed_binding and ctx.plan.settings.get("real_input", False))
    )
    atomic_real_input_requested = bool(ctx.goal_dispatch_executor_real_input)
    real_input_authorized = False
    ctx.inflight_task_supervisor.hotpath_snapshot()
    attempt = _DispatchAttempt(
        result=dispatch_result,
        route_outcome=str(dispatch_result.outcome or "failure"),
        runner_managed_inflight=runner_managed_inflight,
        cancellation_timeout_ms=cancellation_timeout_ms,
        dispatch_by_binding_kind=dispatch_by_binding_kind,
    )
    if not attempt.result.ok:
        attempt.route_outcome = "failure"
    elif attempt.route_outcome == "bound" and execute:
        envelope = attempt.result.dispatch_envelope
        real_input_authorized = bool(
            allow_real_input
            and bool(ctx.plan.settings.get("real_input", False))
            and envelope is not None
            and not envelope.dry_run_only
        )
        attempt.task_supervision_policy = normalize_task_supervision_policy({})
        if envelope is not None and attempt.dispatch_by_binding_kind:
            dispatch_via_controller_task = bool(
                envelope.task_type == "controller"
                and envelope.executor_kind == "stateful_controller"
            )
        timed_params_rejected = False
        if timed_binding and envelope and envelope.binding_id == timed_binding["binding_id"]:
            dispatch_via_controller_task = True
            timed_defaults = timed_binding["payload_defaults"]
            if timed_binding.get("direction_input") and bound_reference is not None:
                directions = bound_reference["executor_bindings"][0]["payload_defaults"]["directions"]
                timed_defaults = {**timed_defaults, "directions": directions}
            merged_timed_payload = {**envelope.payload, **timed_defaults}
            try:
                effective_timed, applied_timed_params = resolve_timed_directional_controller_params(
                    timed_defaults,
                    merged_timed_payload.get("controller_params"),
                )
                if timed_defaults["directions"] != timed_binding["payload_defaults"]["directions"]:
                    applied_timed_params.setdefault("directions", list(effective_timed["directions"]))
                    merged_timed_payload["controller_params"] = applied_timed_params
                if real_input_authorized and selected_stage_intent and not resuming_open_stage_cycle:
                    utility = selected_stage_intent.get("utility_provenance", {})
                    corridor = utility.get("corridor", {})
                    baseline_binding = node.input_bindings.get("stage_baseline")
                    if corridor and baseline_binding:
                        baseline = _resolve_bound_value(
                            node, "stage_baseline", ctx.data_outputs, ctx.recognition_results, ctx.input_results
                        )
                        route = (baseline or {}).get("minimap_route", {})
                        if route.get("status") == "route_ready":
                            corridor_watch = {
                                "profile": ctx.nodes[baseline_binding.source_node].params["compiled_minimap_grid_profile"]["profile"],
                                "origin": route["current_cell"], "layout_id": route["layout_id"], "near_only": False,
                            }
                        velocities = ctx.minimap_route_states.get(route.get("scope"), {}).get("velocities", {})
                        corridor_hold = plan_corridor_hold(
                            route, corridor, utility["resolved_partition"], velocities,
                            effective_timed["directions"], timed_binding["payload_defaults"]["hold_ms"],
                        )
                        if corridor_hold is not None:
                            controller_params = {
                                **applied_timed_params, "action_mode": "hold", "hold_ms": corridor_hold["hold_ms"],
                            }
                            _, applied_timed_params = resolve_timed_directional_controller_params(
                                timed_defaults, controller_params,
                            )
                            merged_timed_payload["controller_params"] = controller_params
                            corridor_watch = {
                                **corridor_watch, **corridor_hold, "near_only": True,
                            }
            except ValueError as exc:
                attempt.result = ActiveGoalDispatchResult(
                    ok=False,
                    outcome="failure",
                    dispatch_envelope=envelope,
                    detail=str(exc),
                    diagnostics={
                        "runner_owned": True,
                        "executor_invoked": False,
                        "controller_started": False,
                        "controller_params_rejected": True,
                    },
                )
                attempt.route_outcome = "failure"
                timed_params_rejected = True
            else:
                envelope = replace(envelope, payload=merged_timed_payload)
                attempt.result.dispatch_envelope = envelope
        elif pool_binding and envelope and envelope.binding_id == pool_binding["binding_id"]:
            dispatch_via_controller_task = True
            merged_pool_payload = {**envelope.payload, **pool_binding["payload_defaults"]}
            raw_pool_params = merged_pool_payload.get("action_pool_params")
            if raw_pool_params is None and isinstance(merged_pool_payload.get("capability_params"), Mapping):
                raw_pool_params = merged_pool_payload["capability_params"].get("action_pool_params")
                if raw_pool_params is not None:
                    merged_pool_payload["action_pool_params"] = deepcopy(raw_pool_params)
            compiled_pool_info = node.params.get("compiled_weighted_action_pool") or {}
            try:
                _, applied_pool_params = apply_weighted_action_pool_strategy_overrides(
                    list(compiled_pool_info.get("actions") or []),
                    raw_pool_params,
                )
            except ValueError as exc:
                attempt.result = ActiveGoalDispatchResult(
                    ok=False,
                    outcome="failure",
                    dispatch_envelope=envelope,
                    detail=str(exc),
                    diagnostics={
                        "runner_owned": True,
                        "executor_invoked": False,
                        "controller_started": False,
                        "action_pool_params_rejected": True,
                    },
                )
                attempt.route_outcome = "failure"
                timed_params_rejected = True
            else:
                if (
                    not resuming_open_stage_cycle
                    and bool(pool_binding.get("payload_defaults", {}).get("reset_pool_on_stage_cycle", False))
                    and compiled_pool_info.get("scope")
                ):
                    pool_scope_to_reset = str(compiled_pool_info["scope"])
                    with ctx.pool_cooldown_lock:
                        ctx.pool_cooldown_store.pop(pool_scope_to_reset, None)
                    ctx.variable_store.pop(f"__weighted_action_pool__:{pool_scope_to_reset}", None)
                envelope = replace(envelope, payload=merged_pool_payload)
                attempt.result.dispatch_envelope = envelope
        if timed_params_rejected:
            pass
        elif envelope is None:
            attempt.result = ActiveGoalDispatchResult(
                ok=False, outcome="failure", detail="dispatch envelope missing after successful binding"
            )
            attempt.route_outcome = "failure"
        elif attempt.dispatch_by_binding_kind and not (
            (envelope.task_type == "controller" and envelope.executor_kind == "stateful_controller")
            or (envelope.task_type == "action" and envelope.executor_kind == "atomic_executor")
        ):
            attempt.result = ActiveGoalDispatchResult(
                ok=False,
                outcome="failure",
                dispatch_envelope=envelope,
                detail="UNSUPPORTED_EXECUTOR_BINDING_KIND_FOR_RUNNER_DISPATCH",
                diagnostics={
                    "task_type": envelope.task_type,
                    "executor_kind": envelope.executor_kind,
                    "dispatch_by_binding_kind": True,
                },
            )
            attempt.route_outcome = "failure"
        elif not dispatch_allowed:
            attempt.result = ActiveGoalDispatchResult(
                ok=True,
                outcome="budget_exhausted",
                dispatch_envelope=envelope,
                detail="BOUNDED_DISPATCH_BUDGET_EXHAUSTED",
                diagnostics={
                    "runner_owned": True,
                    "executor_invoked": False,
                    "controller_started": False,
                    "dispatch_allowed": False,
                    "bounded_dispatch_receipt_count": len(ctx.bounded_dispatch_receipt_ids),
                },
            )
            attempt.route_outcome = "budget_exhausted"
        elif ctx.self_check:
            attempt.receipt = GoalDispatchReceipt(
                receipt_id=f"receipt:{envelope.dispatch_id}:self_check",
                dispatch_id=envelope.dispatch_id,
                goal_id=envelope.goal_id,
                intent_id=envelope.intent_id,
                binding_id=envelope.binding_id,
                executor_ref=envelope.executor_ref,
                status="SUCCEEDED",
                detail="structural self-check; goal dispatch executor not invoked",
                started_at_ms=envelope.created_at_ms,
                finished_at_ms=envelope.created_at_ms,
                real_input=False,
                controller_started=False,
                payload={"self_check": True},
            )
        elif (interrupted := ctx.control_interrupt_result(ctx.current, "before_goal_dispatch")) is not None:
            return interrupted
        elif dispatch_via_controller_task:
            if controller_real_input_requested and not real_input_authorized:
                attempt.result = ActiveGoalDispatchResult(
                    ok=False,
                    outcome="failure",
                    dispatch_envelope=envelope,
                    detail="REAL_INPUT_NOT_AUTHORIZED_PRE_DISPATCH",
                    diagnostics={
                        "runner_owned": True,
                        "executor_invoked": False,
                        "controller_started": False,
                        "controller_task_real_input": True,
                        "plan_real_input": bool(ctx.plan.settings.get("real_input", False)),
                        "node_allow_real_input": allow_real_input,
                        "binding_dry_run_only": bool(envelope.dry_run_only),
                        "pre_dispatch_authorization": True,
                    },
                )
                attempt.route_outcome = "failure"
                ctx.emit_runtime_event(
                    "active_goal_dispatch_preflight_rejected",
                    node_id=ctx.current,
                    detail="REAL_INPUT_NOT_AUTHORIZED_PRE_DISPATCH",
                    state=str(ctx.control.state),
                    outcome="failure",
                    dispatch_envelope=envelope.to_dict(),
                    runner_owned=True,
                    controller_task_real_input=True,
                    executor_invoked=False,
                )
            elif envelope.task_type != "controller" or envelope.executor_kind != "stateful_controller":
                attempt.result = ActiveGoalDispatchResult(
                    ok=False,
                    outcome="failure",
                    dispatch_envelope=envelope,
                    detail="CONTROLLER_TASK_BRIDGE_REQUIRES_STATEFUL_CONTROLLER_BINDING",
                    diagnostics={
                        "task_type": envelope.task_type,
                        "executor_kind": envelope.executor_kind,
                        "executor_ref": envelope.executor_ref,
                    },
                )
                attempt.route_outcome = "failure"
            elif ctx.controller_task_executor is None:
                attempt.result = ActiveGoalDispatchResult(
                    ok=False,
                    outcome="failure",
                    dispatch_envelope=envelope,
                    detail="CONTROLLER_TASK_EXECUTOR_REQUIRED_FOR_GOAL_DISPATCH",
                    diagnostics={"executor_ref": envelope.executor_ref},
                )
                attempt.route_outcome = "failure"
            else:
                _dispatch_controller(
                    ctx, node, attempt, envelope,
                    managed_binding=bool(managed_binding), timed_binding=bool(timed_binding),
                )
        elif (not dispatch_via_controller_task) and atomic_real_input_requested and not real_input_authorized:
            attempt.result = ActiveGoalDispatchResult(
                ok=False,
                outcome="failure",
                dispatch_envelope=envelope,
                detail="REAL_INPUT_NOT_AUTHORIZED_PRE_DISPATCH",
                diagnostics={
                    "runner_owned": True,
                    "executor_invoked": False,
                    "controller_started": False,
                    "goal_dispatch_executor_real_input": True,
                    "plan_real_input": bool(ctx.plan.settings.get("real_input", False)),
                    "node_allow_real_input": allow_real_input,
                    "binding_dry_run_only": bool(envelope.dry_run_only),
                    "pre_dispatch_authorization": True,
                },
            )
            attempt.route_outcome = "failure"
            ctx.emit_runtime_event(
                "active_goal_dispatch_preflight_rejected",
                node_id=ctx.current,
                detail="REAL_INPUT_NOT_AUTHORIZED_PRE_DISPATCH",
                state=str(ctx.control.state),
                outcome="failure",
                dispatch_envelope=envelope.to_dict(),
                runner_owned=True,
                goal_dispatch_executor_real_input=True,
                executor_invoked=False,
            )
        elif ctx.goal_dispatch_executor is None:
            attempt.result = ActiveGoalDispatchResult(
                ok=False,
                outcome="failure",
                dispatch_envelope=envelope,
                detail="GOAL_DISPATCH_EXECUTOR_REQUIRED",
                diagnostics={"executor_ref": envelope.executor_ref},
            )
            attempt.route_outcome = "failure"
        else:
            _dispatch_atomic(ctx, node, attempt, envelope)
        if attempt.receipt is not None:
            _settle_dispatch_receipt(
                ctx, node, attempt, envelope,
                dispatch_via_controller_task=dispatch_via_controller_task, real_input_authorized=real_input_authorized,
            )

    dispatch_payload = attempt.result.to_dict()
    envelope_payload = dispatch_payload.get("dispatch_envelope")
    receipt_payload = dispatch_payload.get("dispatch_receipt")
    if isinstance(receipt_payload, dict):
        receipt_identity = str(receipt_payload.get("receipt_id", "") or "")
        if receipt_identity and receipt_identity not in ctx.bounded_dispatch_receipt_ids:
            ctx.bounded_dispatch_receipt_ids.add(receipt_identity)
            executor_ref = receipt_payload["executor_ref"]
            status = receipt_payload["status"]
            counts = ctx.skill_dispatch_receipt_counts.setdefault(executor_ref, {})
            counts[status] = counts.get(status, 0) + 1
    feedback_payload = dispatch_payload.get("goal_result_feedback")
    if isinstance(feedback_payload, dict) and (status := feedback_payload.get("status")):
        ctx.goal_feedback_counts[status] = ctx.goal_feedback_counts.get(status, 0) + 1
    strategy_dispatch_evidence = build_strategy_dispatch_evidence(dispatch_payload)
    ctx.data_outputs[ctx.current] = {
        "result": dict(dispatch_payload),
        "dispatch_result": dict(dispatch_payload),
        "strategy_dispatch_evidence": dict(strategy_dispatch_evidence),
        "dispatch_envelope": dict(envelope_payload) if isinstance(envelope_payload, dict) else None,
        "dispatch_receipt": dict(receipt_payload) if isinstance(receipt_payload, dict) else None,
        "goal_result_feedback": dict(feedback_payload) if isinstance(feedback_payload, dict) else None,
        "outcome": attempt.route_outcome,
        "real_input": bool(dispatch_payload.get("real_input", False)),
        "controller_started": bool(dispatch_payload.get("controller_started", False)),
        "dispatch_allowed": bool(dispatch_allowed),
        "inflight_task_state": dict(ctx.inflight_task_supervisor.hotpath_snapshot()),
        "cancellation_receipt": dict(attempt.cancellation_receipt_payload or {}),
        "cancelled_task_dispatch_receipt": dict(attempt.cancelled_task_dispatch_receipt or {}),
        "cancelled_goal_result_feedback": dict(attempt.cancelled_goal_result_feedback or {}),
        "replacement_dispatch_barrier_open": bool(attempt.replacement_dispatch_barrier_open),
        "supervision_violation": dict(attempt.supervision_violation_payload or {}),
        "selected_active_intent": (
            deepcopy(selected_stage_intent) if isinstance(selected_stage_intent, Mapping) else None
        ),
    }
    if node.spec == TASK_CAPABILITY_INVOCATION_SPEC_ID and attempt.receipt is not None and attempt.receipt.status == "DISPATCHED":
        ctx.data_outputs[ctx.current]["inflight_task"] = attempt.receipt.payload.get("task_identity")
    if node.spec == TASK_CAPABILITY_INVOCATION_SPEC_ID and attempt.receipt is not None and attempt.receipt.status in {"DISPATCHED", "SUCCEEDED"}:
        now_stage = time.monotonic()
        phase_now = (ctx.state_machine.current_state, ctx.state_machine.active_scope, ctx.state_machine.transition_count)
        # An in-flight controller can be cancelled before its first input.
        # Credit these cycles from controller receipts when the segment is reaped.
        credit_on_launch = not (
            attempt.receipt.status == "DISPATCHED" and (pool_binding is not None or timed_binding is not None)
        )
        if (
            ctx.active_stage_cycle is not None
            and ctx.active_stage_cycle.get("phase_identity") == phase_now
            and ctx.active_stage_cycle.get("capability_node_id") == ctx.current
        ):
            ctx.active_stage_cycle["segment_dispatch_count"] += 1
            if credit_on_launch:
                ctx.active_stage_cycle["issued_input_count"] += 1
                ctx.active_stage_cycle["last_action_completed_monotonic"] = now_stage
            ctx.active_stage_cycle["real_input"] = bool(
                ctx.active_stage_cycle["real_input"] or dispatch_payload.get("real_input", False)
            )
        else:
            if ctx.active_stage_cycle is not None:
                prev_s = ctx.active_stage_cycle
                ctx.active_stage_cycle = None
                prev_eval = evaluate_orchestrator_episode_verdict(
                    run_id=str(ctx.control.run_id or ""),
                    action_id=str(prev_s["primary_dispatch_id"]),
                    postcondition=None,
                    before_observation=prev_s.get("before_observation"),
                    after_observation=None,
                    action_started_monotonic=float(prev_s["first_action_monotonic"]),
                    action_completed_monotonic=float(prev_s["last_action_completed_monotonic"]),
                    now_monotonic=now_stage,
                    issued_action_count=int(prev_s["issued_input_count"]),
                    input_clean=True,
                )
                _record_settled_orchestrator_episode(ctx, {
                    "schema": "orchestrator_episode_receipt_v0_1",
                    "episode_id": prev_s["episode_id"],
                    "episode_kind": "stage_cycle",
                    "run_id": str(ctx.control.run_id or ""),
                    "node_id": prev_s["capability_node_id"],
                    "stage_id": prev_s["stage_id"],
                    "phase_identity": list(prev_s["phase_identity"]),
                    "watcher_id": "",
                    "dispatch_id": prev_s["primary_dispatch_id"],
                    "goal_id": prev_s["goal_id"],
                    "intent_id": prev_s["intent_id"],
                    "strategy_id": str(prev_s.get("strategy_id", "") or ""),
                    "candidate_id": str(prev_s.get("candidate_id", "") or ""),
                    "strategy_snapshot_revision": prev_s.get("strategy_snapshot_revision"),
                    "applied_controller_params": deepcopy(prev_s.get("applied_controller_params", {})),
                    "applied_action_pool_params": deepcopy(prev_s.get("applied_action_pool_params", {})),
                    "segment_dispatch_count": int(prev_s["segment_dispatch_count"]),
                    "continuous_reentry_count": int(prev_s["continuous_reentry_count"]),
                    "suspended_handoff_count": len(prev_s["suspended_by_handoffs"]),
                    "started_at_ms": prev_s["started_at_ms"],
                    "finished_at_ms": int(now_stage * 1000),
                    "duration_ms": max(0, int((now_stage - float(prev_s["started_monotonic"])) * 1000)),
                    "net_duration_ms": max(
                        0,
                        int((now_stage - float(prev_s["started_monotonic"])) * 1000)
                        - int(prev_s["suspended_duration_ms"]),
                    ),
                    "issued_action_count": int(prev_s["issued_input_count"]),
                    "real_input": bool(prev_s["real_input"]),
                    "input_clean": True,
                    "verdict": "UNKNOWN",
                    "reason": "STAGE_CHANGED_BEFORE_CYCLE_SETTLEMENT",
                    "business_category": "unknown",
                    "causal_verification": prev_eval["causal_verification"],
                    "learnable_eligible": False,
                    "aborted_inflight": False,
                    "strategy_attribution_status": "UNSETTLED_PHASE_CHANGE",
                })
            _clear_or_settle_intent_cycle(ctx, now_stage)
            ctx.stage_cycle_seq += 1
            stage_baseline = (
                _resolve_bound_value(node, "stage_baseline", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
                if node.input_bindings.get("stage_baseline") is not None else ctx.latest_fresh_observation
            )
            ctx.active_stage_cycle = {
                "episode_id": f"{ctx.control.run_id}:stage_cycle:{ctx.stage_cycle_seq}:{ctx.current}:{attempt.receipt.dispatch_id}",
                "stage_cycle_seq": ctx.stage_cycle_seq,
                "capability_node_id": ctx.current,
                "stage_id": str(ctx.state_machine.current_state or ""),
                "phase_identity": phase_now,
                "primary_dispatch_id": str(attempt.receipt.dispatch_id or f"{ctx.current}:cycle:{ctx.stage_cycle_seq}"),
                "goal_id": str(attempt.receipt.goal_id or ""),
                "intent_id": str(attempt.receipt.intent_id or ""),
                "binding_id": str(attempt.receipt.binding_id or ""),
                "executor_ref": str(attempt.receipt.executor_ref or ""),
                "active_goal": deepcopy(raw_active_goal) if isinstance(raw_active_goal, Mapping) else None,
                "selected_active_intent": (
                    deepcopy(selected_stage_intent) if isinstance(selected_stage_intent, Mapping) else None
                ),
                "optimization_policy": (
                    deepcopy(stage_optimization_policy) if isinstance(stage_optimization_policy, Mapping) else None
                ),
                "strategy_id": str((selected_stage_intent or {}).get("strategy_id", "") or ""),
                "candidate_id": str((selected_stage_intent or {}).get("candidate_id", "") or ""),
                "strategy_snapshot_revision": (selected_stage_intent or {}).get(
                    "strategy_snapshot_revision"
                ),
                "applied_controller_params": deepcopy(applied_timed_params),
                "corridor_hold": corridor_hold,
                "corridor_watch": corridor_watch,
                "applied_action_pool_params": deepcopy(applied_pool_params),
                "started_monotonic": now_stage,
                "started_at_ms": int(now_stage * 1000),
                "first_action_monotonic": now_stage if credit_on_launch else 0.0,
                "last_action_completed_monotonic": now_stage if credit_on_launch else 0.0,
                "issued_input_count": 1 if credit_on_launch else 0,
                "segment_dispatch_count": 1,
                "continuous_reentry_count": 0,
                "real_input": bool(dispatch_payload.get("real_input", False)),
                "before_observation": deepcopy(stage_baseline) if isinstance(stage_baseline, dict) else None,
                "before_observations_by_watcher": {},
                "latest_observations_by_watcher": {},
                "suspended_by_handoffs": [],
                "suspended_duration_ms": 0,
                "suspend_started_monotonic": 0.0,
                "state": "ACTIVE",
            }
    ctx.goal_dispatch_results[ctx.current] = dict(dispatch_payload)
    outcome = attempt.route_outcome
    detail = str(attempt.result.detail or attempt.route_outcome)
    ctx.logs.append(
        f"[ACTIVE_GOAL_DISPATCH] {ctx.current} outcome={attempt.route_outcome} "
        f"executor={(envelope_payload or {}).get('executor_ref', '-') if isinstance(envelope_payload, dict) else '-'} "
        f"real_input={bool(dispatch_payload.get('real_input', False))} {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "active_goal_dispatch_resolved",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=attempt.route_outcome,
        dispatch_envelope=dict(envelope_payload) if isinstance(envelope_payload, dict) else None,
        dispatch_receipt=dict(receipt_payload) if isinstance(receipt_payload, dict) else None,
        goal_result_feedback=dict(feedback_payload) if isinstance(feedback_payload, dict) else None,
        runner_owned=True,
        real_input=bool(dispatch_payload.get("real_input", False)),
        controller_started=bool(dispatch_payload.get("controller_started", False)),
        runner_managed_inflight=bool(attempt.runner_managed_inflight),
        inflight_task_state=dict(ctx.inflight_task_supervisor.hotpath_snapshot()),
        cancellation_receipt=dict(attempt.cancellation_receipt_payload or {}),
        cancelled_task_dispatch_receipt=dict(attempt.cancelled_task_dispatch_receipt or {}),
        cancelled_goal_result_feedback=dict(attempt.cancelled_goal_result_feedback or {}),
        replacement_dispatch_barrier_open=bool(attempt.replacement_dispatch_barrier_open),
        supervision_violation=dict(attempt.supervision_violation_payload or {}),
    )
    return _StepResult(outcome=outcome, detail=detail)


def _dispatch_controller(
    ctx: _RunnerContext, node: RuntimeNode, attempt: _DispatchAttempt,
    envelope: ActiveGoalDispatchEnvelope, *, managed_binding: bool, timed_binding: bool,
) -> None:
    task_node_id = f"{ctx.current}__controller_task"
    if attempt.runner_managed_inflight:
        task_node_id = f"{ctx.current}__controller_task__{envelope.dispatch_id}"
    task_node = controller_task_node_from_dispatch_envelope(
        envelope, node_id=task_node_id, source_node=ctx.current if managed_binding else "",
    )
    controller_kind = str(task_node.params.get("controller_kind", "") or "")
    attempt.task_supervision_policy = normalize_task_supervision_policy(
        task_node.params.get("task_supervision_policy", {})
    )
    task_identity = InFlightTaskIdentity(
        task_id=task_node.id,
        dispatch_id=envelope.dispatch_id,
        goal_id=envelope.goal_id,
        intent_id=envelope.intent_id,
        binding_id=envelope.binding_id,
        executor_ref=envelope.executor_ref,
        priority=int(envelope.priority),
        phase_identity=(
            ctx.state_machine.current_state, ctx.state_machine.active_scope, ctx.state_machine.transition_count
        ) if managed_binding and attempt.runner_managed_inflight else None,
    )

    def _bridged_controller_task_event(
        payload: dict[str, Any],
        _task_identity: InFlightTaskIdentity = task_identity,
        _task_node: RuntimeNode = task_node,
        _controller_kind: str = controller_kind,
        _dispatch_id: str = envelope.dispatch_id,
        _parent_node_id: str = ctx.current,
    ) -> None:
        event_payload = dict(payload or {})
        signal_payload = event_payload.get("task_signal")
        if isinstance(signal_payload, dict):
            signal_result = ctx.inflight_task_supervisor.publish_signal(
                _task_identity,
                dict(signal_payload),
            )
            ctx.emit_runtime_event(
                (
                    "controller_task_signal_accepted"
                    if signal_result.get("accepted") is True
                    else "controller_task_signal_rejected"
                ),
                node_id=_task_node.id,
                parent_node_id=_parent_node_id,
                detail=str(signal_result.get("status", "TASK_SIGNAL")),
                state=str(ctx.control.state),
                outcome=(
                    "accepted"
                    if signal_result.get("accepted") is True
                    else "ignored"
                    if signal_result.get("ok") is True
                    else "rejected"
                ),
                controller_kind=_controller_kind,
                dispatch_id=_dispatch_id,
                task_identity=_task_identity.to_dict(),
                signal_result=dict(signal_result),
                runner_owned=True,
                bridged_from_active_goal=True,
            )
            return
        event_type = str(event_payload.get("event_type", "") or "")
        if event_type == "paused":
            pause_result = ctx.inflight_task_supervisor.set_paused(
                _task_identity, True
            )
            ctx.emit_runtime_event(
                "controller_task_supervision_paused",
                node_id=_task_node.id,
                parent_node_id=_parent_node_id,
                detail=str(pause_result.get("status", "TASK_SUPERVISION_PAUSED")),
                state=str(ctx.control.state),
                outcome="paused",
                task_identity=_task_identity.to_dict(),
                supervision_clock=dict(pause_result),
                runner_owned=True,
            )
        elif event_type == "resumed":
            resume_result = ctx.inflight_task_supervisor.set_paused(
                _task_identity, False
            )
            ctx.emit_runtime_event(
                "controller_task_supervision_resumed",
                node_id=_task_node.id,
                parent_node_id=_parent_node_id,
                detail=str(resume_result.get("status", "TASK_SUPERVISION_RUNNING")),
                state=str(ctx.control.state),
                outcome="running",
                task_identity=_task_identity.to_dict(),
                supervision_clock=dict(resume_result),
                runner_owned=True,
            )
        ctx.emit_runtime_event(
            "controller_event",
            node_id=_task_node.id,
            parent_node_id=_parent_node_id,
            detail=str(
                event_payload.get(
                    "reason", event_payload.get("event_type", "controller event")
                )
                or "controller event"
            ),
            state=str(ctx.control.state),
            controller_kind=_controller_kind,
            controller_event=event_payload,
            dispatch_id=_dispatch_id,
            task_identity=_task_identity.to_dict(),
            runner_owned=True,
            bridged_from_active_goal=True,
        )

    def _emit_controller_task_started(*, inflight: bool) -> None:
        ctx.emit_runtime_event(
            "active_goal_dispatch_started",
            node_id=ctx.current,
            detail=(
                f"executor_ref={envelope.executor_ref} "
                f"via_controller_task=True inflight={inflight}"
            ),
            state=str(ctx.control.state),
            dispatch_envelope=envelope.to_dict(),
            task_identity=task_identity.to_dict(),
            runner_owned=True,
            via_controller_task=True,
            runner_managed_inflight=inflight,
        )
        ctx.emit_runtime_event(
            "controller_task_started",
            node_id=task_node.id,
            parent_node_id=ctx.current,
            detail=f"controller_kind={controller_kind or '-'}",
            state=str(ctx.control.state),
            controller_kind=controller_kind,
            dispatch_id=envelope.dispatch_id,
            task_identity=task_identity.to_dict(),
            runner_owned=True,
            bridged_from_active_goal=True,
            runner_managed_inflight=inflight,
        )

    def _inflight_dispatched_receipt(
        detail_text: str,
        *,
        cancellation_receipt: dict[str, Any] | None = None,
    ) -> GoalDispatchReceipt:
        payload = {
            "runner_managed_inflight": True,
            "task_in_flight": True,
            "task_identity": task_identity.to_dict(),
            "input_clean": None,
            "replacement_dispatch_barrier_open": bool(attempt.replacement_dispatch_barrier_open),
        }
        if cancellation_receipt:
            payload["cancellation_receipt"] = dict(cancellation_receipt)
        return GoalDispatchReceipt(
            receipt_id=f"receipt:{envelope.dispatch_id}:inflight_started",
            dispatch_id=envelope.dispatch_id,
            goal_id=envelope.goal_id,
            intent_id=envelope.intent_id,
            binding_id=envelope.binding_id,
            executor_ref=envelope.executor_ref,
            status="DISPATCHED",
            detail=detail_text,
            started_at_ms=envelope.created_at_ms,
            finished_at_ms=envelope.created_at_ms,
            real_input=False,
            controller_started=True,
            payload=payload,
        )

    def _run_inflight_controller(
        task_cancellation: ControllerTaskCancellationToken,
        _task_node: RuntimeNode = task_node,
        _event_callback: ControllerTaskEventCallback = _bridged_controller_task_event,
    ) -> RuntimeControllerTaskResult:
        return ctx.invoke_controller_task_executor(
            task_node=_task_node,
            event_callback=_event_callback,
            task_cancellation=task_cancellation,
        )

    try:
        if not attempt.runner_managed_inflight:
            _emit_controller_task_started(inflight=False)
            task_payload = ctx.invoke_controller_task_executor(
                task_node=task_node,
                event_callback=_bridged_controller_task_event,
            )
            attempt.bridged_task_record = task_payload.to_dict()
            ctx.record_controller_task_result(task_node.id, attempt.bridged_task_record)
            ctx.emit_runtime_event(
                "controller_task_finished",
                node_id=task_node.id,
                parent_node_id=ctx.current,
                detail=str(task_payload.detail or task_payload.outcome),
                state=str(ctx.control.state),
                outcome=str(task_payload.outcome),
                controller_kind=controller_kind,
                controller_task_result=dict(attempt.bridged_task_record),
                dispatch_id=envelope.dispatch_id,
                task_identity=task_identity.to_dict(),
                runner_owned=True,
                bridged_from_active_goal=True,
                runner_managed_inflight=False,
            )
            attempt.receipt = goal_dispatch_receipt_from_controller_task_result(
                envelope,
                task_payload,
                finished_at_ms=ctx.runner_owned_now_ms(node)[0] if timed_binding else int(
                    node.params.get("finished_at_ms", envelope.created_at_ms)
                    or envelope.created_at_ms
                ),
            )
        else:
            active_identity = ctx.inflight_task_supervisor.active_identity()
            if (
                active_identity is not None
                and not active_identity.matches(task_identity)
                and active_identity.goal_id == task_identity.goal_id
                and active_identity.binding_id == task_identity.binding_id
                and active_identity.executor_ref == task_identity.executor_ref
            ):
                # ActiveGoal lifecycle intentionally preserves goal_id across per-frame
                # intent provenance refreshes. Keep the Runner-owned task identity stable
                # so supervision/polling cannot be bypassed by regenerated dispatch IDs.
                task_identity = active_identity
            if active_identity is None:
                _emit_controller_task_started(inflight=True)
                started, start_detail = ctx.inflight_task_supervisor.start(
                    task_identity,
                    _run_inflight_controller,
                    supervision_policy=attempt.task_supervision_policy,
                )
                if not started:
                    attempt.result = ActiveGoalDispatchResult(
                        ok=False,
                        outcome="failure",
                        dispatch_envelope=envelope,
                        detail=start_detail,
                        diagnostics={
                            "runner_owned": True,
                            "runner_managed_inflight": True,
                            "task_identity": task_identity.to_dict(),
                            "inflight_task": ctx.inflight_task_supervisor.hotpath_snapshot(),
                        },
                    )
                    attempt.route_outcome = "failure"
                else:
                    attempt.receipt = _inflight_dispatched_receipt(start_detail)
                    ctx.emit_runtime_event(
                        "inflight_task_started",
                        node_id=task_node.id,
                        parent_node_id=ctx.current,
                        detail=start_detail,
                        state=str(ctx.control.state),
                        outcome="dispatched",
                        task_identity=task_identity.to_dict(),
                        replacement_dispatch_barrier_open=False,
                        runner_owned=True,
                    )
            elif active_identity.matches(task_identity):
                supervision_violation = ctx.inflight_task_supervisor.evaluate_supervision(
                    task_identity
                )
                if supervision_violation is not None:
                    attempt.supervision_violation_payload = supervision_violation.to_dict()
                    ctx.emit_runtime_event(
                        "controller_task_supervision_violation",
                        node_id=task_node.id,
                        parent_node_id=ctx.current,
                        detail=supervision_violation.reason,
                        state=str(ctx.control.state),
                        outcome="violation",
                        task_identity=task_identity.to_dict(),
                        supervision_violation=dict(attempt.supervision_violation_payload),
                        supervision_policy=attempt.task_supervision_policy.to_dict(),
                        runner_owned=True,
                    )
                    supervision_cancel = ctx.inflight_task_supervisor.cancel_for_supervision_violation(
                        expected=task_identity,
                        violation=supervision_violation,
                        timeout_ms=attempt.cancellation_timeout_ms,
                    )
                    attempt.cancellation_receipt_payload = supervision_cancel.to_dict()
                    supervision_task_result = dict(supervision_cancel.task_result or {})
                    terminal_won = bool(
                        supervision_cancel.terminal_observed
                        and supervision_cancel.terminal_outcome not in {"", "cancelled"}
                        and supervision_task_result
                    )
                    if terminal_won:
                        task_payload = normalize_controller_task_result(supervision_task_result)
                        attempt.bridged_task_record = task_payload.to_dict()
                        ctx.record_controller_task_result(task_node.id, attempt.bridged_task_record)
                        attempt.receipt = goal_dispatch_receipt_from_controller_task_result(
                            envelope,
                            task_payload,
                            finished_at_ms=int(
                                node.params.get("finished_at_ms", envelope.created_at_ms)
                                or envelope.created_at_ms
                            ),
                        )
                        ctx.emit_runtime_event(
                            "controller_task_supervision_terminal_race_resolved",
                            node_id=task_node.id,
                            parent_node_id=ctx.current,
                            detail="terminal_commit_preceded_supervision_cancellation",
                            state=str(ctx.control.state),
                            outcome=str(task_payload.outcome),
                            task_identity=task_identity.to_dict(),
                            supervision_violation=dict(attempt.supervision_violation_payload),
                            cancellation_receipt=dict(attempt.cancellation_receipt_payload),
                            controller_task_result=dict(attempt.bridged_task_record),
                            terminal_winner="controller_terminal",
                            runner_owned=True,
                        )
                    else:
                        if supervision_task_result:
                            attempt.bridged_task_record = dict(supervision_task_result)
                            ctx.record_controller_task_result(task_node.id, attempt.bridged_task_record)
                        effective_input_clean = bool(
                            supervision_cancel.input_clean
                            or supervision_cancel.emergency_release_input_clean
                        )
                        attempt.receipt = GoalDispatchReceipt(
                            receipt_id=f"receipt:{envelope.dispatch_id}:supervision",
                            dispatch_id=envelope.dispatch_id,
                            goal_id=envelope.goal_id,
                            intent_id=envelope.intent_id,
                            binding_id=envelope.binding_id,
                            executor_ref=envelope.executor_ref,
                            status="TIMEOUT",
                            detail=supervision_violation.reason,
                            started_at_ms=envelope.created_at_ms,
                            finished_at_ms=max(
                                int(envelope.created_at_ms),
                                int(supervision_violation.observed_at_ms),
                            ),
                            real_input=bool(
                                supervision_task_result.get("controller_result", {}).get(
                                    "real_input", False
                                )
                            ),
                            controller_started=True,
                            payload={
                                "input_clean": effective_input_clean,
                                "runner_managed_inflight": True,
                                "task_supervision": True,
                                "supervision_violation": dict(
                                    attempt.supervision_violation_payload
                                ),
                                "cancellation_receipt": dict(
                                    attempt.cancellation_receipt_payload
                                ),
                                "controller_task_result": dict(
                                    supervision_task_result
                                ),
                                "replacement_dispatch_barrier_open": False,
                            },
                        )
                        ctx.emit_runtime_event(
                            "controller_task_supervision_cancelled",
                            node_id=task_node.id,
                            parent_node_id=ctx.current,
                            detail=supervision_violation.reason,
                            state=str(ctx.control.state),
                            outcome=supervision_cancel.status.lower(),
                            task_identity=task_identity.to_dict(),
                            supervision_violation=dict(attempt.supervision_violation_payload),
                            cancellation_receipt=dict(attempt.cancellation_receipt_payload),
                            input_clean=effective_input_clean,
                            replacement_dispatch_barrier_open=False,
                            global_run_control_unchanged=True,
                            runner_owned=True,
                        )
                        if supervision_cancel.emergency_release_attempted:
                            ctx.emit_runtime_event(
                                "inflight_task_emergency_release",
                                node_id=task_node.id,
                                parent_node_id=ctx.current,
                                detail=supervision_cancel.emergency_release_detail,
                                state=str(ctx.control.state),
                                outcome=(
                                    "released"
                                    if supervision_cancel.emergency_release_input_clean
                                    else "failed"
                                ),
                                phase="task_supervision",
                                task_identity=task_identity.to_dict(),
                                supervision_violation=dict(
                                    attempt.supervision_violation_payload
                                ),
                                cancellation_receipt=dict(
                                    attempt.cancellation_receipt_payload
                                ),
                                replacement_dispatch_barrier_open=False,
                                runner_owned=True,
                            )
                else:
                    task_payload, consume_detail = ctx.inflight_task_supervisor.consume_terminal(
                        task_identity
                    )
                    if task_payload is None:
                        attempt.receipt = _inflight_dispatched_receipt(consume_detail)
                        ctx.emit_runtime_event(
                            "inflight_task_polled",
                            node_id=task_node.id,
                            parent_node_id=ctx.current,
                            detail=consume_detail,
                            state=str(ctx.control.state),
                            outcome="running",
                            task_identity=task_identity.to_dict(),
                            supervision_policy=attempt.task_supervision_policy.to_dict(),
                            supervision_state=ctx.inflight_task_supervisor.hotpath_snapshot(),
                            runner_owned=True,
                        )
                    else:
                        attempt.bridged_task_record = task_payload.to_dict()
                        ctx.record_controller_task_result(task_node.id, attempt.bridged_task_record)
                        attempt.receipt = goal_dispatch_receipt_from_controller_task_result(
                            envelope,
                            task_payload,
                            finished_at_ms=int(
                                node.params.get("finished_at_ms", envelope.created_at_ms)
                                or envelope.created_at_ms
                            ),
                        )
                        ctx.emit_runtime_event(
                            "controller_task_finished",
                            node_id=task_node.id,
                            parent_node_id=ctx.current,
                            detail=str(task_payload.detail or task_payload.outcome),
                            state=str(ctx.control.state),
                            outcome=str(task_payload.outcome),
                            controller_kind=controller_kind,
                            controller_task_result=dict(attempt.bridged_task_record),
                            dispatch_id=envelope.dispatch_id,
                            task_identity=task_identity.to_dict(),
                            runner_owned=True,
                            bridged_from_active_goal=True,
                            runner_managed_inflight=True,
                        )
                        ctx.emit_runtime_event(
                            "inflight_task_terminal_collected",
                            node_id=task_node.id,
                            parent_node_id=ctx.current,
                            detail=consume_detail,
                            state=str(ctx.control.state),
                            outcome=str(task_payload.outcome),
                            task_identity=task_identity.to_dict(),
                            controller_task_result=dict(attempt.bridged_task_record),
                            runner_owned=True,
                        )
            else:
                ctx.emit_runtime_event(
                    "inflight_task_cancellation_requested",
                    node_id=active_identity.task_id,
                    parent_node_id=ctx.current,
                    detail="higher_priority_goal_replacement",
                    state=str(ctx.control.state),
                    outcome="requested",
                    expected_task_identity=active_identity.to_dict(),
                    replacement_task_identity=task_identity.to_dict(),
                    cancellation_timeout_ms=attempt.cancellation_timeout_ms,
                    global_run_control_unchanged=True,
                    runner_owned=True,
                )
                cancellation_receipt = ctx.inflight_task_supervisor.cancel_for_replacement(
                    expected=active_identity,
                    replacement_goal_id=envelope.goal_id,
                    replacement_intent_id=envelope.intent_id,
                    replacement_priority=int(envelope.priority),
                    timeout_ms=attempt.cancellation_timeout_ms,
                )
                attempt.cancellation_receipt_payload = cancellation_receipt.to_dict()
                attempt.replacement_dispatch_barrier_open = bool(
                    cancellation_receipt.barrier_open
                )
                old_task_result = dict(cancellation_receipt.task_result or {})
                if old_task_result:
                    ctx.record_controller_task_result(
                        active_identity.task_id,
                        old_task_result,
                    )
                    old_status = (
                        "SUCCEEDED"
                        if cancellation_receipt.status == "SUCCEEDED_BEFORE_CANCEL"
                        else "CANCELLED"
                        if cancellation_receipt.status == "CANCELLED"
                        else "FAILED"
                    )
                    old_dispatch_receipt = GoalDispatchReceipt(
                        receipt_id=f"receipt:{active_identity.dispatch_id}:inflight_terminal",
                        dispatch_id=active_identity.dispatch_id,
                        goal_id=active_identity.goal_id,
                        intent_id=active_identity.intent_id,
                        binding_id=active_identity.binding_id,
                        executor_ref=active_identity.executor_ref,
                        status=old_status,
                        detail=cancellation_receipt.detail,
                        real_input=bool(
                            old_task_result.get("controller_result", {}).get(
                                "real_input", False
                            )
                        ),
                        controller_started=True,
                        payload={
                            "input_clean": bool(cancellation_receipt.input_clean),
                            "runner_managed_inflight": True,
                            "cancellation_receipt": dict(
                                attempt.cancellation_receipt_payload
                            ),
                        },
                    )
                    attempt.cancelled_task_dispatch_receipt = old_dispatch_receipt.to_dict()
                    attempt.cancelled_goal_result_feedback = (
                        goal_result_feedback_from_dispatch_receipt(
                            old_dispatch_receipt
                        )
                    )
                event_name = (
                    "inflight_task_cancellation_accepted"
                    if cancellation_receipt.accepted
                    else "inflight_task_cancellation_rejected"
                )
                if cancellation_receipt.status == "TIMEOUT":
                    event_name = "inflight_task_cancellation_timeout"
                ctx.emit_runtime_event(
                    event_name,
                    node_id=active_identity.task_id,
                    parent_node_id=ctx.current,
                    detail=cancellation_receipt.detail,
                    state=str(ctx.control.state),
                    outcome=cancellation_receipt.status.lower(),
                    cancellation_receipt=dict(attempt.cancellation_receipt_payload),
                    cancelled_task_dispatch_receipt=dict(
                        attempt.cancelled_task_dispatch_receipt or {}
                    ),
                    cancelled_goal_result_feedback=dict(
                        attempt.cancelled_goal_result_feedback or {}
                    ),
                    global_run_control_unchanged=True,
                    runner_owned=True,
                )
                if cancellation_receipt.input_clean:
                    ctx.emit_runtime_event(
                        "inflight_task_input_ownership_released",
                        node_id=active_identity.task_id,
                        parent_node_id=ctx.current,
                        detail="input ownership clean acknowledged",
                        state=str(ctx.control.state),
                        outcome="released",
                        task_identity=active_identity.to_dict(),
                        cancellation_receipt=dict(
                            attempt.cancellation_receipt_payload
                        ),
                        runner_owned=True,
                    )
                if not attempt.replacement_dispatch_barrier_open:
                    attempt.result = ActiveGoalDispatchResult(
                        ok=False,
                        outcome="rejected",
                        dispatch_envelope=envelope,
                        detail=cancellation_receipt.detail,
                        diagnostics={
                            "runner_owned": True,
                            "runner_managed_inflight": True,
                            "replacement_dispatch_barrier_open": False,
                            "cancellation_receipt": dict(
                                attempt.cancellation_receipt_payload
                            ),
                            "cancelled_task_dispatch_receipt": dict(
                                attempt.cancelled_task_dispatch_receipt or {}
                            ),
                            "cancelled_goal_result_feedback": dict(
                                attempt.cancelled_goal_result_feedback or {}
                            ),
                        },
                    )
                    attempt.route_outcome = "rejected"
                else:
                    ctx.emit_runtime_event(
                        "replacement_dispatch_barrier_opened",
                        node_id=ctx.current,
                        detail="old task terminal receipt and input release acknowledged",
                        state=str(ctx.control.state),
                        outcome="open",
                        cancelled_task_identity=active_identity.to_dict(),
                        replacement_task_identity=task_identity.to_dict(),
                        cancellation_receipt=dict(
                            attempt.cancellation_receipt_payload
                        ),
                        runner_owned=True,
                    )
                    _emit_controller_task_started(inflight=True)
                    started, start_detail = ctx.inflight_task_supervisor.start(
                        task_identity,
                        _run_inflight_controller,
                    )
                    if not started:
                        attempt.result = ActiveGoalDispatchResult(
                            ok=False,
                            outcome="failure",
                            dispatch_envelope=envelope,
                            detail=start_detail,
                            diagnostics={
                                "runner_owned": True,
                                "runner_managed_inflight": True,
                                "replacement_dispatch_barrier_open": True,
                                "cancellation_receipt": dict(
                                    attempt.cancellation_receipt_payload
                                ),
                            },
                        )
                        attempt.route_outcome = "failure"
                    else:
                        attempt.receipt = _inflight_dispatched_receipt(
                            start_detail,
                            cancellation_receipt=attempt.cancellation_receipt_payload,
                        )
                        ctx.emit_runtime_event(
                            "inflight_task_started",
                            node_id=task_node.id,
                            parent_node_id=ctx.current,
                            detail=start_detail,
                            state=str(ctx.control.state),
                            outcome="dispatched",
                            task_identity=task_identity.to_dict(),
                            replacement_dispatch_barrier_open=True,
                            cancellation_receipt=dict(
                                attempt.cancellation_receipt_payload
                            ),
                            runner_owned=True,
                        )
            ctx.inflight_task_supervisor.hotpath_snapshot()
    except Exception as exc:
        attempt.result = ActiveGoalDispatchResult(
            ok=False,
            outcome="failure",
            dispatch_envelope=envelope,
            detail=f"CONTROLLER_TASK_BRIDGE_ERROR: {type(exc).__name__}: {exc}",
            diagnostics={
                "exception_type": type(exc).__name__,
                "executor_ref": envelope.executor_ref,
                "runner_managed_inflight": attempt.runner_managed_inflight,
                "inflight_task": ctx.inflight_task_supervisor.hotpath_snapshot(),
            },
        )
        attempt.route_outcome = "failure"


def _dispatch_atomic(
    ctx: _RunnerContext, node: RuntimeNode, attempt: _DispatchAttempt, envelope: ActiveGoalDispatchEnvelope,
) -> None:
    atomic_barrier_allows_dispatch = True
    blocked_barrier = (
        dict(ctx.blocked_replacement_barrier)
        if attempt.runner_managed_inflight and ctx.blocked_replacement_barrier is not None
        else None
    )
    active_identity = (
        ctx.inflight_task_supervisor.active_identity()
        if attempt.runner_managed_inflight and blocked_barrier is None
        else None
    )
    if blocked_barrier is not None:
        atomic_barrier_allows_dispatch = False
        attempt.result = ActiveGoalDispatchResult(
            ok=False,
            outcome="rejected",
            dispatch_envelope=envelope,
            detail="REPLACEMENT_DISPATCH_BARRIER_REMAINS_CLOSED",
            diagnostics={
                "runner_owned": True,
                "runner_managed_inflight": True,
                "dispatch_by_binding_kind": attempt.dispatch_by_binding_kind,
                "replacement_dispatch_barrier_open": False,
                "blocked_dispatch_id": envelope.dispatch_id,
                "cancellation_receipt": dict(blocked_barrier),
            },
        )
        attempt.route_outcome = "rejected"
        ctx.emit_runtime_event(
            "replacement_dispatch_barrier_remains_closed",
            node_id=ctx.current,
            detail="previous cancellation terminated without acknowledged clean input release",
            state=str(ctx.control.state),
            outcome="rejected",
            replacement_dispatch_identity={
                "dispatch_id": envelope.dispatch_id,
                "goal_id": envelope.goal_id,
                "intent_id": envelope.intent_id,
                "binding_id": envelope.binding_id,
                "executor_ref": envelope.executor_ref,
                "priority": int(envelope.priority),
                "task_type": envelope.task_type,
                "executor_kind": envelope.executor_kind,
            },
            cancellation_receipt=dict(blocked_barrier),
            global_run_control_unchanged=True,
            runner_owned=True,
        )
    elif active_identity is not None:
        replacement_identity = {
            "dispatch_id": envelope.dispatch_id,
            "goal_id": envelope.goal_id,
            "intent_id": envelope.intent_id,
            "binding_id": envelope.binding_id,
            "executor_ref": envelope.executor_ref,
            "priority": int(envelope.priority),
            "task_type": envelope.task_type,
            "executor_kind": envelope.executor_kind,
        }
        ctx.emit_runtime_event(
            "inflight_task_cancellation_requested",
            node_id=active_identity.task_id,
            parent_node_id=ctx.current,
            detail="higher_priority_goal_replacement",
            state=str(ctx.control.state),
            outcome="requested",
            expected_task_identity=active_identity.to_dict(),
            replacement_dispatch_identity=dict(replacement_identity),
            cancellation_timeout_ms=attempt.cancellation_timeout_ms,
            global_run_control_unchanged=True,
            runner_owned=True,
        )
        cancellation_receipt = ctx.inflight_task_supervisor.cancel_for_replacement(
            expected=active_identity,
            replacement_goal_id=envelope.goal_id,
            replacement_intent_id=envelope.intent_id,
            replacement_priority=int(envelope.priority),
            timeout_ms=attempt.cancellation_timeout_ms,
        )
        attempt.cancellation_receipt_payload = cancellation_receipt.to_dict()
        attempt.replacement_dispatch_barrier_open = bool(cancellation_receipt.barrier_open)
        old_task_result = dict(cancellation_receipt.task_result or {})
        if old_task_result:
            ctx.record_controller_task_result(active_identity.task_id, old_task_result)
            old_status = (
                "SUCCEEDED"
                if cancellation_receipt.status == "SUCCEEDED_BEFORE_CANCEL"
                else "CANCELLED"
                if cancellation_receipt.status == "CANCELLED"
                else "FAILED"
            )
            old_dispatch_receipt = GoalDispatchReceipt(
                receipt_id=f"receipt:{active_identity.dispatch_id}:inflight_terminal",
                dispatch_id=active_identity.dispatch_id,
                goal_id=active_identity.goal_id,
                intent_id=active_identity.intent_id,
                binding_id=active_identity.binding_id,
                executor_ref=active_identity.executor_ref,
                status=old_status,
                detail=cancellation_receipt.detail,
                real_input=bool(
                    old_task_result.get("controller_result", {}).get("real_input", False)
                ),
                controller_started=True,
                payload={
                    "input_clean": bool(cancellation_receipt.input_clean),
                    "runner_managed_inflight": True,
                    "cancellation_receipt": dict(attempt.cancellation_receipt_payload),
                },
            )
            attempt.cancelled_task_dispatch_receipt = old_dispatch_receipt.to_dict()
            attempt.cancelled_goal_result_feedback = goal_result_feedback_from_dispatch_receipt(
                old_dispatch_receipt
            )
        event_name = (
            "inflight_task_cancellation_accepted"
            if cancellation_receipt.accepted
            else "inflight_task_cancellation_rejected"
        )
        if cancellation_receipt.status == "TIMEOUT":
            event_name = "inflight_task_cancellation_timeout"
        ctx.emit_runtime_event(
            event_name,
            node_id=active_identity.task_id,
            parent_node_id=ctx.current,
            detail=cancellation_receipt.detail,
            state=str(ctx.control.state),
            outcome=cancellation_receipt.status.lower(),
            cancellation_receipt=dict(attempt.cancellation_receipt_payload),
            cancelled_task_dispatch_receipt=dict(attempt.cancelled_task_dispatch_receipt or {}),
            cancelled_goal_result_feedback=dict(attempt.cancelled_goal_result_feedback or {}),
            replacement_dispatch_identity=dict(replacement_identity),
            global_run_control_unchanged=True,
            runner_owned=True,
        )
        if cancellation_receipt.emergency_release_attempted:
            ctx.emit_runtime_event(
                "inflight_task_emergency_release",
                node_id=active_identity.task_id,
                parent_node_id=ctx.current,
                detail=cancellation_receipt.emergency_release_detail,
                state=str(ctx.control.state),
                outcome=(
                    "released"
                    if cancellation_receipt.emergency_release_input_clean
                    else "failed"
                ),
                phase="replacement_cancellation",
                task_identity=active_identity.to_dict(),
                cancellation_receipt=dict(attempt.cancellation_receipt_payload),
                replacement_dispatch_identity=dict(replacement_identity),
                replacement_dispatch_barrier_open=False,
                runner_owned=True,
            )
        if cancellation_receipt.input_clean:
            ctx.emit_runtime_event(
                "inflight_task_input_ownership_released",
                node_id=active_identity.task_id,
                parent_node_id=ctx.current,
                detail="input ownership clean acknowledged",
                state=str(ctx.control.state),
                outcome="released",
                task_identity=active_identity.to_dict(),
                cancellation_receipt=dict(attempt.cancellation_receipt_payload),
                runner_owned=True,
            )
        if not attempt.replacement_dispatch_barrier_open:
            atomic_barrier_allows_dispatch = False
            ctx.blocked_replacement_barrier = {
                **dict(attempt.cancellation_receipt_payload),
                "blocked_dispatch_id": envelope.dispatch_id,
                "blocked_goal_id": envelope.goal_id,
                "blocked_intent_id": envelope.intent_id,
            }
            attempt.result = ActiveGoalDispatchResult(
                ok=False,
                outcome="rejected",
                dispatch_envelope=envelope,
                detail=cancellation_receipt.detail,
                diagnostics={
                    "runner_owned": True,
                    "runner_managed_inflight": True,
                    "dispatch_by_binding_kind": attempt.dispatch_by_binding_kind,
                    "replacement_dispatch_barrier_open": False,
                    "cancellation_receipt": dict(attempt.cancellation_receipt_payload),
                    "cancelled_task_dispatch_receipt": dict(
                        attempt.cancelled_task_dispatch_receipt or {}
                    ),
                    "cancelled_goal_result_feedback": dict(
                        attempt.cancelled_goal_result_feedback or {}
                    ),
                },
            )
            attempt.route_outcome = "rejected"
        else:
            ctx.emit_runtime_event(
                "replacement_dispatch_barrier_opened",
                node_id=ctx.current,
                detail=(
                    "old task terminal receipt and input release acknowledged "
                    "before atomic replacement"
                ),
                state=str(ctx.control.state),
                outcome="open",
                cancelled_task_identity=active_identity.to_dict(),
                replacement_dispatch_identity=dict(replacement_identity),
                cancellation_receipt=dict(attempt.cancellation_receipt_payload),
                runner_owned=True,
            )
    if atomic_barrier_allows_dispatch:
        ctx.emit_runtime_event(
            "active_goal_dispatch_started",
            node_id=ctx.current,
            detail=f"executor_ref={envelope.executor_ref}",
            state=str(ctx.control.state),
            dispatch_envelope=envelope.to_dict(),
            replacement_dispatch_barrier_open=bool(
                attempt.replacement_dispatch_barrier_open
            ),
            runner_owned=True,
        )
        try:
            raw_receipt = ctx.goal_dispatch_executor(
                envelope=envelope.to_dict(),
                node=node,
                plan=ctx.plan,
                run_control=ctx.control,
            )
            attempt.receipt = normalize_goal_dispatch_receipt(raw_receipt)
        except Exception as exc:
            attempt.result = ActiveGoalDispatchResult(
                ok=False,
                outcome="failure",
                dispatch_envelope=envelope,
                detail=f"GOAL_DISPATCH_EXECUTOR_ERROR: {type(exc).__name__}: {exc}",
                diagnostics={
                    "executor_invoked": True,
                    "exception_type": type(exc).__name__,
                    "executor_ref": envelope.executor_ref,
                    "dispatch_by_binding_kind": attempt.dispatch_by_binding_kind,
                },
            )
            attempt.route_outcome = "failure"


def _settle_dispatch_receipt(
    ctx: _RunnerContext, node: RuntimeNode, attempt: _DispatchAttempt,
    envelope: ActiveGoalDispatchEnvelope, *, dispatch_via_controller_task: bool, real_input_authorized: bool,
) -> None:
    receipt = attempt.receipt
    identity_matches = bool(
        receipt.dispatch_id == envelope.dispatch_id
        and receipt.goal_id == envelope.goal_id
        and receipt.intent_id == envelope.intent_id
        and receipt.binding_id == envelope.binding_id
        and receipt.executor_ref == envelope.executor_ref
    )
    input_clean = (receipt.payload or {}).get("input_clean")
    if not identity_matches:
        attempt.result = ActiveGoalDispatchResult(
            ok=False,
            outcome="failure",
            dispatch_envelope=envelope,
            dispatch_receipt=receipt,
            detail="dispatch receipt does not match envelope",
        )
        attempt.route_outcome = "failure"
    elif receipt.controller_started and not dispatch_via_controller_task:
        attempt.result = ActiveGoalDispatchResult(
            ok=False,
            outcome="failure",
            dispatch_envelope=envelope,
            dispatch_receipt=receipt,
            detail="Controller start is only allowed through the explicit ControllerTask bridge",
        )
        attempt.route_outcome = "failure"
    elif receipt.real_input and not real_input_authorized:
        attempt.result = ActiveGoalDispatchResult(
            ok=False,
            outcome="failure",
            dispatch_envelope=envelope,
            dispatch_receipt=receipt,
            detail="real input receipt is not authorized by plan, binding and dispatch node",
        )
        attempt.route_outcome = "failure"
    elif dispatch_via_controller_task and input_clean is False:
        attempt.result = ActiveGoalDispatchResult(
            ok=False,
            outcome="failure",
            dispatch_envelope=envelope,
            dispatch_receipt=receipt,
            detail="ControllerTask returned with uncleared input ownership",
        )
        attempt.route_outcome = "failure"
    else:
        feedback = goal_result_feedback_from_dispatch_receipt(receipt)
        status_route = {
            "DISPATCHED": "dispatched",
            "SUCCEEDED": "dispatched",
            "FAILED": "rejected",
            "CANCELLED": "rejected",
            "TIMEOUT": "rejected",
            "REJECTED": "rejected",
        }
        attempt.route_outcome = status_route.get(receipt.status, "failure")
        if (receipt.status == "SUCCEEDED" and node.spec == TASK_CAPABILITY_INVOCATION_SPEC_ID
                and ctx.plan.outgoing_exec_edges(ctx.current, "succeeded")):
            attempt.route_outcome = "succeeded"
        attempt.result = ActiveGoalDispatchResult(
            ok=True,
            outcome=attempt.route_outcome,
            dispatch_envelope=envelope,
            dispatch_receipt=receipt,
            goal_result_feedback=feedback,
            detail=receipt.detail or receipt.status.lower(),
            diagnostics={
                "executor_invoked": not ctx.self_check,
                "runner_owned": True,
                "dispatch_via_controller_task": dispatch_via_controller_task,
                "dispatch_by_binding_kind": attempt.dispatch_by_binding_kind,
                "controller_task_result": dict(attempt.bridged_task_record or {}),
                "runner_managed_inflight": attempt.runner_managed_inflight,
                "inflight_task": ctx.inflight_task_supervisor.hotpath_snapshot(),
                "cancellation_receipt": dict(attempt.cancellation_receipt_payload or {}),
                "cancelled_task_dispatch_receipt": dict(attempt.cancelled_task_dispatch_receipt or {}),
                "cancelled_goal_result_feedback": dict(attempt.cancelled_goal_result_feedback or {}),
                "replacement_dispatch_barrier_open": bool(attempt.replacement_dispatch_barrier_open),
                "supervision_violation": dict(attempt.supervision_violation_payload or {}),
                "task_supervision_policy": attempt.task_supervision_policy.to_dict(),
            },
        )
