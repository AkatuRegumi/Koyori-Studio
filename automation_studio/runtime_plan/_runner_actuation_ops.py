"""Input, controller task and weighted action pool nodes."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Any, Callable, Mapping

from automation_studio.encounter_state import verified_terminal_fact_from_controller_result
from automation_studio.input_backend_registry import relative_mouse_params
from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
    DISPATCH_PHASE_COMPLETED,
    output_dispatch_lifecycle_snapshot,
)
from automation_studio.strategy_candidate_episode import (
    build_strategy_dispatch_evidence_for_controller,
)
from automation_studio.weighted_action_pool import (
    FACING_TAP_MS,
    apply_weighted_action_pool_strategy_overrides,
    limit_pool_engagement,
    normalize_engagement_overrides,
    revalidate_spatial_action,
    select_action,
)

from ._runner_state import (
    InputExecutor,
    RuntimeTraceEvent,
    _NodeOutcome,
    _RunnerContext,
    _StepResult,
    _Stop,
)
from ._runner_values import (
    _action_detail,
    _action_target_failure_fact,
    _apply_offset_and_random_to_xy,
    _resolve_action_target_for_node,
    _resolve_bound_value,
    _runner_failure_fact,
    _target_xy,
    _utc_timestamp_ms,
)
from .controller_task import RuntimeControllerTaskResult
from .models import RuntimeNode, RuntimePlan


def _split_keys(text: Any, *, allow_plus: bool = False) -> list[str]:
    raw = str(text or "").strip()
    if not raw:
        return []
    separators = ["+", ","] if allow_plus else [",", " "]
    normalized = raw
    for sep in separators:
        normalized = normalized.replace(sep, " ")
    return [part.strip() for part in normalized.split() if part.strip()]


def _build_input_result(
    *,
    action: str,
    target_mode: str = "explicit",
    coordinate_space: str = "screen",
    x: int | None = None,
    y: int | None = None,
    button: str = "",
    key: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    requested_xy = {"x": int(x), "y": int(y)} if x is not None and y is not None else None
    return {
        "schema_version": "input_result_v0",
        "ok": True,
        "action": action,
        "backend": "dry_run",
        "target_mode": target_mode,
        "coordinate_space": coordinate_space,
        "requested_xy": requested_xy,
        "resolved_xy": dict(requested_xy) if requested_xy is not None else None,
        "button": button,
        "key": key,
        "dry_run": True,
        "background": False,
        "cursor_seized": False,
        "requires_foreground": False,
        "foreground_activated": False,
        "real_input_enabled": False,
        "safety_confirmed": False,
        "risk_level": "safe",
        "output_backend_v1": True,
        "backend_capabilities": {
            "schema_version": "output_backend_spec_v1",
            "backend_id": "dry_run",
            "dry_run": True,
            "supports_mouse": True,
            "supports_keyboard": True,
            "supports_drag": True,
            "supports_scroll": True,
            "supports_text": True,
            "supports_hotkey": True,
            "requires_foreground": False,
            "supports_window_handle": True,
            "risk_level": "safe",
        },
        "timestamp": _utc_timestamp_ms(),
        "metadata": {**dict(metadata or {}), "output_backend_v1": True},
    }


def _input_execution_outcome(input_result: dict[str, Any], bridge_ok: bool) -> str:
    metadata = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    lifecycle = metadata.get("output_dispatch_lifecycle") if isinstance(metadata, dict) else {}
    phase = str(
        (lifecycle.get("phase") if isinstance(lifecycle, dict) else "")
        or (metadata.get("dispatch_phase") if isinstance(metadata, dict) else "")
        or ""
    )
    if phase == DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE:
        return "cancelled_before_issue"
    return "success" if bridge_ok and bool(input_result.get("ok", True)) else "failure"


def _terminal_input_dispatch_receipt_identity(
    input_result: dict[str, Any],
    *,
    bridge_ok: bool,
) -> str:
    """Return one stable identity for a completed canonical atomic dispatch.

    Bounded cycle accounting historically consumed GoalDispatchReceipt IDs from
    ``intent.active_goal_dispatch``.  Normal Blueprint atomic input nodes use
    the same canonical OutputDispatchLifecycle but return an InputResult action
    receipt instead.  Treat a successful terminal COMPLETED lifecycle as the
    equivalent dispatch receipt so generic dispatch budgets work across both
    canonical dispatch surfaces.  PREPARED/ISSUED/failed/cancelled results never
    advance the budget.
    """

    if not bridge_ok or not bool(input_result.get("ok", True)):
        return ""
    metadata = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    lifecycle = metadata.get("output_dispatch_lifecycle") if isinstance(metadata, dict) else {}
    phase = str(
        (lifecycle.get("phase") if isinstance(lifecycle, dict) else "")
        or (metadata.get("dispatch_phase") if isinstance(metadata, dict) else "")
        or ""
    )
    if phase != DISPATCH_PHASE_COMPLETED:
        return ""
    if isinstance(lifecycle, dict) and lifecycle.get("terminal") is False:
        return ""
    dispatch_id = str(
        (lifecycle.get("dispatch_id") if isinstance(lifecycle, dict) else "")
        or (metadata.get("input_dispatch_id") if isinstance(metadata, dict) else "")
        or (metadata.get("dispatch_id") if isinstance(metadata, dict) else "")
        or ""
    )
    return dispatch_id


def _execute_input_bridge_or_dry_run(
    *,
    input_executor: InputExecutor | None,
    plan: RuntimePlan,
    source_node: RuntimeNode,
    action: str,
    target_mode: str = "explicit",
    coordinate_space: str = "screen",
    x: int | None = None,
    y: int | None = None,
    button: str = "",
    key: str = "",
    metadata: dict[str, Any] | None = None,
    recognition_results: dict[str, dict[str, Any]] | None = None,
    final_admission: Callable[[float], dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], bool, str]:
    """Execute an OutputBackend bridge when supplied, otherwise build dry-run.

    This keeps the clean CLI runner deterministic while allowing the Qt shell to
    route target-derived actions (click_target, drag_target, hotkey, etc.)
    through InputService v2 / OutputBackend v1.
    """
    params = dict(source_node.params or {})
    params.update({
        "target_mode": target_mode,
        "coordinate_space": coordinate_space,
    })
    if target_mode == "current_pointer":
        # Explicitly erase authored/default X/Y so the product input executor
        # cannot silently turn current-pointer semantics into a (0, 0) click.
        params["x"] = None
        params["y"] = None
    else:
        if x is not None:
            params["x"] = int(x)
        if y is not None:
            params["y"] = int(y)
    if button:
        params["button"] = button
    if key:
        params["key"] = key
    if metadata:
        params["__output_metadata"] = dict(metadata)
    synthetic = RuntimeNode(
        id=source_node.id,
        op=action,
        task_type=source_node.task_type,
        params=params,
        source_node=source_node.source_node,
        spec=source_node.spec,
        enabled=source_node.enabled,
        input_bindings={},
    )
    if final_admission is not None:
        synthetic.dispatch_final_admission = final_admission
    if input_executor is not None:
        # Signature selection is a pre-dispatch operation. An executor's own
        # TypeError may follow irreversible IO, so it can NEVER trigger retry.
        from inspect import signature
        from automation_studio.services.input_service import InputResult

        called = False
        def failed_bridge(detail: str, error_type: str = ""):
            payload = InputResult(
                ok=False, action=action, backend="unknown", dry_run=False,
                target_mode=target_mode, coordinate_space=coordinate_space,
                key=key, button=button, error=detail, risk_level="fail_closed",
                metadata={**dict(metadata or {}), "bridge_error": detail,
                    "bridge_error_type": error_type, "input_executor_called": called,
                    "input_issue_state": "UNKNOWN" if called else "NOT_ISSUED",
                    "input_issued": None if called else False},
            ).to_dict()
            return payload, False, detail

        try:
            interface = signature(input_executor)
            args = (synthetic, plan, recognition_results or {})
            try:
                interface.bind(*args)
            except TypeError:
                args = (synthetic, plan)
                interface.bind(*args)
        except Exception as exc:
            return failed_bridge(f"input bridge interface invalid: {type(exc).__name__}: {exc}", type(exc).__name__)
        try:
            called = True
            bridge_result = input_executor(*args)
            raw = bridge_result.input_result
            if not isinstance(raw, dict) or not raw:
                return failed_bridge("input bridge returned no InputResult", "InvalidInputResult")
            payload = dict(raw)
            detail = str(bridge_result.detail or "")
            bridge_ok = bool(bridge_result.ok) and payload.get("ok") is True
            if _input_execution_outcome(payload, bridge_ok) == "cancelled_before_issue":
                bridge_ok = False
            payload["ok"] = bridge_ok
            if not bridge_ok:
                if not payload.get("error"):
                    payload["error"] = detail or "input bridge failed"
                payload["metadata"] = dict(payload.get("metadata") or {})
                from automation_studio.output_dispatch_lifecycle import output_dispatch_issued
                meta = payload["metadata"]
                phase = dict(meta.get("output_dispatch_lifecycle") or {}).get("phase")
                issue_state = ("NOT_ISSUED" if phase == DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE else
                    "ISSUED" if meta.get("input_issued") is True or output_dispatch_issued(meta) else "UNKNOWN")
                meta.setdefault("input_issue_state", issue_state)
            return payload, bridge_ok, detail
        except Exception as exc:
            return failed_bridge(f"input bridge failed: {type(exc).__name__}: {exc}", type(exc).__name__)
    if bool(dict(getattr(plan, "settings", {}) or {}).get("real_input", False)):
        from automation_studio.services.input_service import InputResult
        detail = "REAL_INPUT_EXECUTOR_REQUIRED: approved real-input run has no product input executor"
        payload = InputResult(ok=False, action=action, backend="unknown", dry_run=False,
            target_mode=target_mode, coordinate_space=coordinate_space, key=key, button=button,
            error=detail, risk_level="fail_closed", metadata={**dict(metadata or {}),
                "real_input_executor_required": True, "input_executor_called": False,
                "input_issue_state": "NOT_ISSUED", "input_issued": False}).to_dict()
        return payload, False, detail
    payload = _build_input_result(action=action, target_mode=target_mode, coordinate_space=coordinate_space, x=x, y=y, button=button, key=key, metadata=metadata)
    return payload, True, ""


def action_target_input(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    target_resolution: dict[str, Any] = {}
    target, error = _resolve_action_target_for_node(node, "target", ctx.data_outputs, ctx.recognition_results, ctx.input_results, target_resolution)
    if target is None:
        return _Stop(False, f"{node.op} {error} at {ctx.current}", failure_diagnostic=_action_target_failure_fact(node, target_resolution, dispatch="NOT_ISSUED"))
    x, y = _target_xy(target)
    action = "mouse_click" if node.op == "click_target" else "mouse_move"
    button = str(node.params.get("button", "left")) if node.op == "click_target" else ""
    metadata = {
        "action_target": dict(target),
        "duration": node.params.get("duration", 0.0),
        "hold_ms": int(node.params.get("hold_ms", 50) or 0),
        "source_op": node.op,
    }
    input_result, bridge_ok, bridge_detail = _execute_input_bridge_or_dry_run(
        input_executor=None if ctx.self_check else ctx.input_executor,
        plan=ctx.plan,
        source_node=node,
        action=action,
        target_mode="action_target_v1",
        coordinate_space=str(target.get("coordinate_space", "screen")),
        x=x,
        y=y,
        button=button,
        metadata=metadata,
        recognition_results=ctx.recognition_results,
    )
    input_result["canonical_action"] = ctx.canonical_action_provenance(input_result)
    ctx.record_input_result(ctx.current, input_result)
    ctx.data_outputs[ctx.current] = {"result": dict(input_result), "action_receipt": dict(input_result), "target": dict(target), "x": x, "y": y}
    detail = f"action={action} target=({x},{y}) space={target.get('coordinate_space', 'screen')} button={button} backend={input_result.get('backend', 'dry_run')} dry_run={input_result.get('dry_run', True)}"
    if bridge_detail:
        detail += f" {bridge_detail}"
    outcome = _input_execution_outcome(input_result, bridge_ok)
    if ctx.self_check:
        ctx.logs.append(f"[SELF_CHECK] action-target input dry-run node={ctx.current} op={node.op} {detail}".rstrip())
    else:
        ctx.logs.append(f"[INPUT] {ctx.current} {node.op} {detail}".rstrip())
    return _StepResult(outcome=outcome, detail=detail)


def complex_target_input(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    if node.op == "drag_target":
        from_target, from_error = _resolve_action_target_for_node(node, "from_target", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
        to_target, to_error = _resolve_action_target_for_node(node, "to_target", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
        if from_target is None:
            return _Stop(False, f"{node.op} {from_error} at {ctx.current}")
        if to_target is None:
            return _Stop(False, f"{node.op} {to_error} at {ctx.current}")
        x1, y1 = _target_xy(from_target)
        x2, y2 = _target_xy(to_target)
        button = str(node.params.get("button", "left"))
        action = "mouse_drag"
        metadata = {
            "from_target": dict(from_target),
            "to_target": dict(to_target),
            "to_xy": {"x": x2, "y": y2},
            "to_coordinate_space": str(to_target.get("coordinate_space", "screen")),
            "duration_ms": int(node.params.get("duration_ms", 0) or 0),
            "source_op": node.op,
        }
        input_result, bridge_ok, bridge_detail = _execute_input_bridge_or_dry_run(
            input_executor=None if ctx.self_check else ctx.input_executor,
            plan=ctx.plan,
            source_node=node,
            action=action,
            target_mode="action_target_v1",
            coordinate_space=str(from_target.get("coordinate_space", "screen")),
            x=x1,
            y=y1,
            button=button,
            metadata=metadata,
            recognition_results=ctx.recognition_results,
        )
        detail = f"action=mouse_drag from=({x1},{y1}) to=({x2},{y2}) button={button} duration_ms={node.params.get('duration_ms', 0)}"
        ctx.data_outputs[ctx.current] = {"result": dict(input_result), "action_receipt": dict(input_result), "from_target": dict(from_target), "to_target": dict(to_target), "x": x1, "y": y1, "to_x": x2, "to_y": y2}
    else:
        target_resolution: dict[str, Any] = {}
        target, error = _resolve_action_target_for_node(node, "target", ctx.data_outputs, ctx.recognition_results, ctx.input_results, target_resolution)
        if target is None:
            return _Stop(False, f"{node.op} {error} at {ctx.current}", failure_diagnostic=_action_target_failure_fact(node, target_resolution, dispatch="NOT_RECORDED"))
        x, y = _target_xy(target)
        button = str(node.params.get("button", "left"))
        if node.op == "click_target_adv":
            action = "mouse_click"
            hold_ms = int(node.params.get("duration_ms", 0) or 0)
            metadata = {
                "click_count": int(node.params.get("click_count", 1) or 1),
                "interval_ms": int(node.params.get("interval_ms", 0) or 0),
                "duration_ms": hold_ms,
                "hold_ms": hold_ms,
                "action_target": dict(target),
                "source_op": node.op,
            }
        elif node.op == "double_click_target":
            action = "mouse_double_click"
            metadata = {"click_count": 2, "interval_ms": int(node.params.get("interval_ms", 0) or 0), "action_target": dict(target), "source_op": node.op}
        elif node.op == "press_target":
            action = "mouse_press"
            metadata = {"hold_ms": int(node.params.get("hold_ms", 0) or 0), "action_target": dict(target), "source_op": node.op}
        else:
            action = "mouse_scroll"
            button = ""
            metadata = {"clicks": int(node.params.get("clicks", 0) or 0), "duration_ms": int(node.params.get("duration_ms", 0) or 0), "action_target": dict(target), "source_op": node.op}
        input_result, bridge_ok, bridge_detail = _execute_input_bridge_or_dry_run(
            input_executor=None if ctx.self_check else ctx.input_executor,
            plan=ctx.plan,
            source_node=node,
            action=action,
            target_mode="action_target_v1",
            coordinate_space=str(target.get("coordinate_space", "screen")),
            x=x,
            y=y,
            button=button,
            metadata=metadata,
            recognition_results=ctx.recognition_results,
        )
        detail = f"action={action} target=({x},{y}) space={target.get('coordinate_space', 'screen')} button={button}"
        ctx.data_outputs[ctx.current] = {"result": dict(input_result), "action_receipt": dict(input_result), "target": dict(target), "x": x, "y": y}
    input_result["canonical_action"] = ctx.canonical_action_provenance(input_result)
    ctx.record_input_result(ctx.current, input_result)
    ctx.data_outputs[ctx.current].update(result=dict(input_result), action_receipt=dict(input_result))
    if bridge_detail:
        detail += f" {bridge_detail}"
    outcome = _input_execution_outcome(input_result, bridge_ok)
    if ctx.self_check:
        ctx.logs.append(f"[SELF_CHECK] complex input dry-run node={ctx.current} op={node.op} {detail}".rstrip())
    else:
        ctx.logs.append(f"[INPUT] {ctx.current} {node.op} {detail}".rstrip())
    return _StepResult(outcome=outcome, detail=detail)


def complex_desktop_input(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    target_mode = "keyboard"
    if node.op == "hotkey":
        keys = _split_keys(node.params.get("keys", ""), allow_plus=True)
        if not keys:
            return _Stop(False, f"hotkey keys are empty at {ctx.current}")
        key_text = "+".join(keys)
        metadata = {"keys": keys, "hold_ms": node.params.get("hold_ms", 0)}
        action = "hotkey"
        detail = f"action=hotkey keys={key_text}"
    elif node.op == "key_sequence":
        keys = _split_keys(node.params.get("sequence", ""), allow_plus=False)
        if not keys:
            return _Stop(False, f"key_sequence is empty at {ctx.current}")
        key_text = ",".join(keys)
        metadata = {"keys": keys, "interval_ms": int(node.params.get("interval_ms", 0) or 0)}
        action = "key_sequence"
        detail = f"action=key_sequence keys={key_text} interval_ms={node.params.get('interval_ms', 0)}"
    elif node.op == "type_text":
        text = str(node.params.get("text", ""))
        key_text = ""
        metadata = {"text": text, "text_length": len(text), "interval_ms": int(node.params.get("interval_ms", 0) or 0)}
        action = "type_text"
        detail = f"action=type_text chars={len(text)} interval_ms={node.params.get('interval_ms', 0)}"
    else:
        action = node.op
        target_mode = "relative_motion"
        key_text = ""
        bound = {axis: _resolve_bound_value(node, axis, ctx.data_outputs, ctx.recognition_results, ctx.input_results)
                 for axis in ("dx", "dy") if axis in node.input_bindings}
        try:
            metadata = relative_mouse_params({**node.params, **bound})
        except ValueError as exc:
            return _Stop(False, f"{exc} at {ctx.current}",
                failure_diagnostic=_runner_failure_fact(
                    node, "PORT_INPUT_FAILURE", error_code=str(exc), dispatch_state="NOT_ISSUED",
                ),
            )

        detail = f"action={action} dx={metadata['dx']} dy={metadata['dy']} steps={metadata['steps']}"
    input_result, bridge_ok, bridge_detail = _execute_input_bridge_or_dry_run(
        input_executor=None if ctx.self_check else ctx.input_executor,
        plan=ctx.plan,
        source_node=node,
        action=action,
        target_mode=target_mode,
        key=key_text,
        metadata=metadata,
        recognition_results=ctx.recognition_results,
    )
    input_result["canonical_action"] = ctx.canonical_action_provenance(input_result)
    ctx.record_input_result(ctx.current, input_result)
    ctx.data_outputs[ctx.current] = {"result": dict(input_result), "action_receipt": dict(input_result)}
    detail = f"{detail} backend={input_result.get('backend', 'dry_run')} dry_run={input_result.get('dry_run', True)}" + (f" {bridge_detail}" if bridge_detail else "")
    outcome = _input_execution_outcome(input_result, bridge_ok)
    if ctx.self_check:
        ctx.logs.append(f"[SELF_CHECK] complex desktop input dry-run node={ctx.current} op={node.op} {detail}".rstrip())
    else:
        ctx.logs.append(f"[INPUT] {ctx.current} {node.op} {detail}".rstrip())
    return _StepResult(outcome=outcome, detail=detail)


def external_native_input(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    arguments = node.params.get("arguments", {})
    if not isinstance(arguments, dict):
        return _Stop(False, f"external_capability_invoke arguments must be object at {ctx.current}")
    action = "external_capability_invoke"
    metadata = {
        "external_native_action": True,
        "external_native_argument_keys": sorted(str(key) for key in arguments),
    }
    input_result, bridge_ok, bridge_detail = _execute_input_bridge_or_dry_run(
        input_executor=None if ctx.self_check else ctx.input_executor,
        plan=ctx.plan,
        source_node=node,
        action=action,
        target_mode="external_capability",
        coordinate_space="screen",
        metadata=metadata,
        recognition_results=ctx.recognition_results,
    )
    input_result["canonical_action"] = ctx.canonical_action_provenance(input_result)
    ctx.record_input_result(ctx.current, input_result)
    ctx.data_outputs[ctx.current] = {"result": dict(input_result), "action_receipt": dict(input_result)}
    detail = (
        f"action=external_capability_invoke args={len(arguments)} "
        f"backend={input_result.get('backend', 'dry_run')} "
        f"dry_run={input_result.get('dry_run', True)}"
        + (f" {bridge_detail}" if bridge_detail else "")
    )
    outcome = _input_execution_outcome(input_result, bridge_ok)
    if ctx.self_check:
        ctx.logs.append(f"[SELF_CHECK] external-native dry-run node={ctx.current} {detail}".rstrip())
    else:
        ctx.logs.append(f"[INPUT] {ctx.current} external_capability_invoke {detail}".rstrip())
    return _StepResult(outcome=outcome, detail=detail)


def controller_task(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    controller_kind = str(node.params.get("controller_kind", "") or "")
    if ctx.self_check:
        task_payload = RuntimeControllerTaskResult(
            ok=True,
            outcome="success",
            detail="structural self-check; ControllerTask executor not invoked",
            controller_result={
                "status": "SELF_CHECK",
                "ok": True,
                "outcome": "self_check",
                "input_clean": True,
                "real_input": False,
            },
            diagnostics={
                "runner_owned": True,
                "executor_invoked": False,
                "controller_kind": controller_kind,
            },
        )
    elif ctx.controller_task_executor is None:
        task_payload = RuntimeControllerTaskResult(
            ok=False,
            outcome="failure",
            detail="CONTROLLER_TASK_EXECUTOR_REQUIRED",
            diagnostics={
                "runner_owned": True,
                "executor_invoked": False,
                "controller_kind": controller_kind,
            },
        )
    else:
        ctx.emit_runtime_event(
            "controller_task_started",
            node_id=ctx.current,
            detail=f"controller_kind={controller_kind or '-'}",
            state=str(ctx.control.state),
            controller_kind=controller_kind,
            runner_owned=True,
        )

        def _controller_task_event(payload: dict[str, Any]) -> None:
            event_payload = dict(payload or {})
            ctx.emit_runtime_event(
                "controller_event",
                node_id=ctx.current,
                detail=str(event_payload.get("reason", event_payload.get("event_type", "controller event")) or "controller event"),
                state=str(ctx.control.state),
                controller_kind=controller_kind,
                controller_event=event_payload,
                runner_owned=True,
            )

        try:
            task_node = node
            bound_runtime_params: dict[str, Any] = {}
            if controller_kind == "continuous_move_to":
                if node.input_bindings.get("engagement") is not None:
                    bound_runtime_params["__bound_engagement"] = _resolve_bound_value(
                        node, "engagement", ctx.data_outputs, ctx.recognition_results, ctx.input_results,
                    )
                intent = None
                if node.input_bindings.get("active_intent") is not None:
                    intent = _resolve_bound_value(node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
                elif ("__bound_engagement" in bound_runtime_params and ctx.active_stage_cycle is not None
                      and ctx.active_stage_cycle.get("phase_identity") == (
                          ctx.state_machine.current_state, ctx.state_machine.active_scope, ctx.state_machine.transition_count,
                      )):
                    intent = ctx.active_stage_cycle.get("selected_active_intent")
                if isinstance(intent, Mapping):
                    intent = intent.get("active_intent", intent)
                    movement = (intent.get("payload") or {}).get("movement_params")
                    if movement is not None:
                        bound_runtime_params["__bound_movement_params"] = movement
            if node.input_bindings.get("action_target") is not None:
                bound_action_target = _resolve_bound_value(
                    node, "action_target", ctx.data_outputs, ctx.recognition_results, ctx.input_results
                )
                if isinstance(bound_action_target, dict):
                    bound_runtime_params["__bound_action_target"] = dict(bound_action_target)
            if node.input_bindings.get("semantic_action_request") is not None:
                bound_semantic_action_request = _resolve_bound_value(
                    node,
                    "semantic_action_request",
                    ctx.data_outputs,
                    ctx.recognition_results,
                    ctx.input_results,
                )
                if isinstance(bound_semantic_action_request, dict):
                    bound_runtime_params["__bound_semantic_action_request"] = dict(
                        bound_semantic_action_request
                    )
            if bound_runtime_params:
                task_node = RuntimeNode(
                    id=node.id,
                    op=node.op,
                    task_type=node.task_type,
                    params={**dict(node.params), **bound_runtime_params},
                    source_node=node.source_node,
                    spec=node.spec,
                    enabled=node.enabled,
                    input_bindings=dict(node.input_bindings),
                    provenance=dict(node.provenance),
                )
            task_payload = ctx.invoke_controller_task_executor(
                task_node=task_node,
                event_callback=_controller_task_event,
            )
        except Exception as exc:
            task_payload = RuntimeControllerTaskResult(
                ok=False,
                outcome="failure",
                detail=f"CONTROLLER_TASK_EXECUTOR_ERROR: {type(exc).__name__}: {exc}",
                diagnostics={
                    "runner_owned": True,
                    "executor_invoked": True,
                    "controller_kind": controller_kind,
                    "exception_type": type(exc).__name__,
                },
            )

    task_record = task_payload.to_dict()
    ctx.record_controller_task_result(ctx.current, task_record)
    controller_result_payload = dict(task_record.get("controller_result", {}) or {})
    if ctx.active_stage_cycle and controller_result_payload.get("velocity_calibration"):
        key = (ctx.active_stage_cycle.get("before_observation") or {}).get("minimap_route", {}).get("scope")
        if key in ctx.minimap_route_states:
            velocities = ctx.minimap_route_states[key].setdefault("velocities", {})
            for axis, calibration in controller_result_payload["velocity_calibration"]["axes"].items():
                samples = [row["velocity_px_per_s"] for row in calibration["samples"]]
                velocities[axis] = (velocities.get(axis, []) + samples)[-5:]

    # A directly-authored ControllerTask can legitimately contain one or
    # more atomic action dispatch receipts (for example the existing
    # bounded_verified_action controller).  The Runner-owned bounded
    # cycle gate must count those receipts just like top-level input or
    # ActiveGoal dispatch receipts; otherwise a normal Saved Blueprint
    # loop could silently exceed its declared dispatch budget simply
    # because the action happened inside an existing ControllerTask.
    # This is accounting only: it grants no execution or input authority.
    controller_atomic_dispatch_receipt_ids: list[str] = []
    controller_execution_ordinal = ctx.controller_execution_counts.get(ctx.current, 0) + 1
    ctx.controller_execution_counts[ctx.current] = controller_execution_ordinal
    for controller_attempt_ordinal, attempt in enumerate(
        list(controller_result_payload.get("attempts", []) or []), start=1
    ):
        if not isinstance(attempt, dict):
            continue
        receipt = attempt.get("receipt")
        if not isinstance(receipt, dict):
            continue
        receipt_id = str(receipt.get("receipt_id", "") or "").strip()
        if not receipt_id:
            continue
        bounded_identity = (
            f"controller_atomic_action:{ctx.current}:{controller_execution_ordinal}:"
            f"{controller_attempt_ordinal}:{receipt_id}"
        )
        if bounded_identity not in ctx.bounded_dispatch_receipt_ids:
            ctx.bounded_dispatch_receipt_ids.add(bounded_identity)
            controller_atomic_dispatch_receipt_ids.append(receipt_id)

    if controller_atomic_dispatch_receipt_ids:
        ctx.emit_runtime_event(
            "bounded_cycle_controller_dispatch_accounted",
            node_id=ctx.current,
            detail="Runner accounted direct ControllerTask atomic dispatch receipts for bounded-cycle budget",
            state=str(ctx.control.state),
            controller_kind=controller_kind,
            receipt_ids=list(controller_atomic_dispatch_receipt_ids),
            receipt_count=len(controller_atomic_dispatch_receipt_ids),
            bounded_dispatch_receipt_count=len(ctx.bounded_dispatch_receipt_ids),
            execution_authority=False,
            input_authority=False,
            runner_owned=True,
        )

    verified_terminal_fact = verified_terminal_fact_from_controller_result(
        controller_result_payload
    )
    controller_dispatch_evidence = build_strategy_dispatch_evidence_for_controller(
        controller_result_payload,
        node_id=str(ctx.current),
    )
    ctx.data_outputs[ctx.current] = {
        "result": dict(task_record),
        "controller_result": controller_result_payload,
        "verified_terminal_fact": dict(verified_terminal_fact),
        "strategy_dispatch_evidence": controller_dispatch_evidence,
        "ok": bool(task_record.get("ok", False)),
        "outcome": str(task_record.get("outcome", "failure") or "failure"),
        "bounded_cycle_atomic_dispatch_receipt_ids": list(controller_atomic_dispatch_receipt_ids),
        "bounded_cycle_dispatch_receipt_count": len(ctx.bounded_dispatch_receipt_ids),
    }
    raw_outcome = str(task_record.get("outcome", "failure") or "failure").lower()
    if bool(task_record.get("ok", False)):
        outcome = "success"
    elif (
        controller_kind == "continuous_move_to"
        and raw_outcome == "failure"
        and controller_result_payload.get("reason") in {
            "NAVIGATION_PLAYER_MISSING",
            "NAVIGATION_PLAYER_NOT_CURRENT_TRACK",
            "NAVIGATION_TARGET_MISSING",
            "NAVIGATION_TARGET_NOT_CURRENT_TRACK",
            "NAVIGATION_TARGET_OUTSIDE_DIRECTION",
        }
        and controller_result_payload.get("atomic_action_count") == 0
        and not controller_result_payload.get("facing_receipts")
        and controller_result_payload.get("input_clean") is True
        and ctx.plan.outgoing_exec_edges(ctx.current, "observation_lost_before_input")
    ):
        outcome = "observation_lost_before_input"
    elif (
        controller_kind == "continuous_move_to"
        and raw_outcome == "failure"
        and controller_result_payload.get("reason") == "NAVIGATION_REACQUISITION_IDENTITY_LOST"
        and controller_result_payload.get("input_clean") is True
        and ctx.plan.outgoing_exec_edges(ctx.current, "identity_lost_released")
    ):
        outcome = "identity_lost_released"
    elif (
        controller_kind == "continuous_move_to"
        and (
            (raw_outcome, controller_result_payload.get("reason")) in {
                ("timeout", "CONTINUOUS_MOVE_TO_REACQUISITION_TIMEOUT"),
                ("failure", "NAVIGATION_TARGET_MISSING"),
            }
            or (
                raw_outcome == "failure"
                and controller_result_payload.get("reason") == "NAVIGATION_REACQUISITION_IDENTITY_LOST"
                and any(record.get("target_disappeared") for record in controller_result_payload["reacquisition_records"])
            )
        )
        and controller_result_payload.get("input_clean") is True
        and ctx.plan.outgoing_exec_edges(ctx.current, "target_lost")
    ):
        outcome = "target_lost"
    elif (
        controller_kind == "continuous_move_to"
        and (raw_outcome, controller_result_payload.get("reason")) in {
            ("failure", "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS"),
            ("timeout", "CONTINUOUS_MOVE_TO_DEADLINE_EXCEEDED"),
        }
        and controller_result_payload.get("input_clean") is True
        and ctx.plan.outgoing_exec_edges(ctx.current, "movement_blocked_released")
    ):
        outcome = "movement_blocked_released"
    elif raw_outcome in {"cancelled", "timeout"}:
        outcome = raw_outcome
    else:
        outcome = "failure"
    detail = str(task_record.get("detail", "") or raw_outcome)
    ctx.logs.append(
        f"[CONTROLLER_TASK] {ctx.current} kind={controller_kind or '-'} "
        f"outcome={outcome} runner_owned=True {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "controller_task_finished",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        controller_kind=controller_kind,
        outcome=outcome,
        controller_result=dict(task_record.get("controller_result", {}) or {}),
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def reset_action_pool(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    scope = node.params["compiled_weighted_action_pool"]["scope"]
    with ctx.pool_cooldown_lock:
        ctx.pool_cooldown_store.pop(scope, None)
    ctx.variable_store.pop(f"__weighted_action_pool__:{scope}", None)
    detail = f"weighted_action_pool={scope} cooldown_reset"
    return _StepResult(detail=detail)


def select_action_pool(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    pool = node.params["compiled_weighted_action_pool"]
    scope = pool["scope"]
    with ctx.pool_cooldown_lock:
        ready_at = ctx.pool_cooldown_store.setdefault(scope, {})
        ctx.variable_store[f"__weighted_action_pool__:{scope}"] = ready_at
    pool_actions = pool["actions"]
    applied_pool_overrides: dict[str, Any] = {}
    pool_override_error = ""
    bound_pool_intent: Any = None
    if node.input_bindings.get("active_intent") is not None:
        bound_pool_intent = _resolve_bound_value(
            node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results
        )
    elif (
        ctx.active_stage_cycle is not None
        and ctx.active_stage_cycle.get("state") == "ACTIVE"
        and (
            not ctx.active_stage_cycle.get("phase_identity")
            or ctx.active_stage_cycle["phase_identity"][1] == ctx.state_machine.active_scope
        )
    ):
        bound_pool_intent = ctx.active_stage_cycle.get("selected_active_intent")
    if isinstance(bound_pool_intent, dict) and "active_intent" in bound_pool_intent:
        bound_pool_intent = bound_pool_intent.get("active_intent")
    if isinstance(bound_pool_intent, Mapping):
        intent_payload = bound_pool_intent.get("payload")
        action_pool_params = None
        movement_params = None
        if isinstance(intent_payload, Mapping):
            movement_params = intent_payload.get("movement_params")
            if "action_pool_params" in intent_payload:
                action_pool_params = intent_payload.get("action_pool_params")
            elif isinstance(intent_payload.get("capability_params"), Mapping):
                action_pool_params = intent_payload["capability_params"].get("action_pool_params")
        if action_pool_params is not None or movement_params is not None:
            try:
                pool_actions, applied_pool_overrides = apply_weighted_action_pool_strategy_overrides(
                    pool["actions"],
                    action_pool_params,
                )
                if movement_params is not None:
                    pool_actions = limit_pool_engagement(
                        pool_actions, normalize_engagement_overrides(movement_params),
                    )
            except ValueError as exc:
                pool_override_error = str(exc)
    if pool_override_error:
        pool_result = {
            "resource_id": scope,
            "available_weights": {},
            "remaining_cooldown_ms": {},
            "available_count": 0,
            "remaining_ms": None,
            "selected_action": None,
            "applied_strategy_overrides": {},
            "input_issue_state": "NOT_ISSUED",
            "effect": "EFFECT_UNKNOWN",
            "status": "strategy_override_rejected",
            "error": pool_override_error,
        }
        ctx.data_outputs[ctx.current] = {
            "pool_result": pool_result,
            "available_count": 0,
            "remaining_ms": None,
        }
        ctx.input_results.pop(ctx.current, None)
        outcome = "failure"
        detail = f"weighted_action_pool={scope} {pool_override_error}"
    else:
        spatial = {} if any(action.get("spatial_condition") for action in pool_actions) else None
        scene = (
            _resolve_bound_value(node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
            if spatial is not None else None
        )
        with ctx.pool_cooldown_lock:
            selected, weights, remaining = select_action(
                pool_actions, ready_at, ctx.observation_monotonic(), choose=ctx.action_pool_chooser, scene=scene, spatial=spatial,
            )
        pool_result = {
            "resource_id": scope,
            "available_weights": weights,
            "remaining_cooldown_ms": remaining,
            "available_count": len(weights),
            "remaining_ms": min(remaining.values(), default=None),
            "selected_action": selected,
            "applied_strategy_overrides": deepcopy(applied_pool_overrides),
            "input_issue_state": "NOT_ISSUED",
            "effect": "EFFECT_UNKNOWN",
            **({"spatial": spatial} if spatial is not None else {}),
        }
        output = {
            "pool_result": pool_result, "available_count": pool_result["available_count"],
            "remaining_ms": pool_result["remaining_ms"],
        }
        ctx.data_outputs[ctx.current] = output
        ctx.input_results.pop(ctx.current, None)
        if spatial and spatial["engagement_envelopes"]:
            output["engagement"] = spatial["engagement_envelopes"][0]
        def admit_spatial_use(issue_at):
            allowed = revalidate_spatial_action(selected, scene, int(issue_at * 1000))
            return {"ok": allowed, "admitted": allowed, "reason": "weighted_action_pool_spatial_ready" if allowed
                    else "WEIGHTED_ACTION_POOL_SCENE_NO_LONGER_ADMITS"}

        if selected and selected.get("spatial_target", {}).get("turn_direction"):
            direction = selected["spatial_target"]["turn_direction"]
            turn_node = replace(node, params={**node.params, "duration": FACING_TAP_MS / 1000})
            turn_result, turn_ok, _ = _execute_input_bridge_or_dry_run(
                input_executor=None if ctx.self_check else ctx.input_executor,
                plan=ctx.plan, source_node=turn_node, action="key_press", key=pool["facing_keys"][str(direction)],
                metadata={"source_op": "key_press", "duration": FACING_TAP_MS / 1000,
                          "strict_port_contract_v1": True, "weighted_action_pool": scope,
                          "weighted_action_id": selected["action_id"], "weighted_pool_turn": True},
                recognition_results=ctx.recognition_results,
                final_admission=admit_spatial_use,
            )
            pool_result["turn_receipt"] = turn_result
            turn_terminal = _terminal_input_dispatch_receipt_identity(turn_result, bridge_ok=turn_ok)
            if turn_terminal:
                ctx.bounded_dispatch_receipt_ids.add(f"atomic_input_dispatch:{turn_terminal}")
            if _input_execution_outcome(turn_result, turn_ok) != "success":
                ctx.record_input_result(ctx.current, turn_result)
                pool_result["status"] = "turn_rejected"
                selected = None
            else:
                fresh = ctx.scene_state_provider(phase="after_action", envelope={}) if ctx.scene_state_provider else {}
                fresh_scene = fresh.get("scene_state", fresh)
                if not revalidate_spatial_action(selected, fresh_scene, int(ctx.observation_monotonic() * 1000), after_turn=True):
                    pool_result["status"] = "turn_scene_no_longer_admits"
                    selected = None
                else:
                    scene = fresh_scene
        if selected is None:
            status = pool_result.get("status") or (spatial["status"] if spatial is not None else "no_available_action")
            outcome = ("reposition_required" if status == "reposition_required" else
                       "failure" if status == "turn_rejected" else "no_available_action")
            pool_result["status"] = status
            detail = f"weighted_action_pool={scope} {status} remaining_ms={pool_result['remaining_ms']}"
        else:
            action_id = selected["action_id"]
            duration = selected["hold_ms"] / 1000
            key_params = dict(node.params)
            key_params.pop("compiled_weighted_action_pool")
            key_params["duration"] = duration
            key_node = replace(node, params=key_params)
            input_result, bridge_ok, bridge_detail = _execute_input_bridge_or_dry_run(
                input_executor=None if ctx.self_check else ctx.input_executor,
                plan=ctx.plan, source_node=key_node, action="key_press", key=selected["key"],
                metadata={"source_op": "key_press", "duration": duration,
                          "strict_port_contract_v1": True, "weighted_action_pool": scope,
                          "weighted_action_id": action_id},
                recognition_results=ctx.recognition_results,
                final_admission=admit_spatial_use if selected.get("spatial_target") else None,
            )
            input_result["canonical_action"] = ctx.canonical_action_provenance(input_result)
            ctx.record_input_result(ctx.current, input_result)
            output.update({"result": input_result, "action_receipt": input_result})
            outcome = _input_execution_outcome(input_result, bridge_ok)
            metadata = input_result.get("metadata") or {}
            issued_at = output_dispatch_lifecycle_snapshot(metadata).get("issued_at_monotonic")
            if input_result.get("dry_run") and outcome == "success":
                status = "simulated"
            elif not input_result.get("dry_run") and issued_at is not None:
                with ctx.pool_cooldown_lock:
                    ready_at[action_id] = issued_at + selected["cooldown_ms"] / 1000
                pool_result["input_issue_state"] = "ISSUED"
                status = "issued" if outcome == "success" else "issued_failed"
                terminal_id = _terminal_input_dispatch_receipt_identity(input_result, bridge_ok=bridge_ok)
                if terminal_id:
                    ctx.bounded_dispatch_receipt_ids.add(f"atomic_input_dispatch:{terminal_id}")
            elif (outcome == "cancelled_before_issue" or metadata.get("input_issued") is False
                    or metadata.get("input_not_issued") is True
                    or metadata.get("input_issue_state") == "NOT_ISSUED"):
                status = "not_issued"
                outcome = "cancelled_before_issue" if outcome == "cancelled_before_issue" else "failure"
            else:
                status = "issue_unknown"
                pool_result["input_issue_state"] = "UNKNOWN"
                outcome = "failure"
            pool_result["status"] = status
            detail = (
                f"weighted_action_pool={scope} action={selected['name']} id={action_id} "
                f"dispatch={status} {bridge_detail}"
            ).rstrip()
            if status == "issued" and selected["wait_ms"] and not ctx.skip_wait:
                wait = selected["wait_ms"] / 1000
                ctx.emit_runtime_event("node_wait", node_id=ctx.current, detail=f"seconds={wait}", state=str(ctx.control.state))
                interrupt = ctx.control.sleep(wait, node_id=ctx.current, detail="weighted_action_pool")
                if interrupt:
                    detail = f"run_control {interrupt} during weighted action pool wait"
                    ctx.trace.append(RuntimeTraceEvent(ctx.current, "run_control", interrupt, detail))
                    return _Stop(False, detail)
    return _StepResult(outcome=outcome, detail=detail)


def input_action(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    action = node.op
    target_mode = str(node.params.get("target_mode", "explicit") or "explicit")
    current_pointer_mode = node.op == "mouse_click" and target_mode == "current_pointer"
    coordinate_space = (
        "screen"
        if current_pointer_mode
        else str(node.params.get("coordinate_space", "screen") or "screen")
    )
    x = (
        None
        if current_pointer_mode
        else (
            int(node.params.get("x", 0) or 0)
            if node.op in {"mouse_move", "mouse_click", "mouse_down", "mouse_up"}
            else None
        )
    )
    y = (
        None
        if current_pointer_mode
        else (
            int(node.params.get("y", 0) or 0)
            if node.op in {"mouse_move", "mouse_click", "mouse_down", "mouse_up"}
            else None
        )
    )
    button = str(node.params.get("button", "left") or "left") if node.op in {"mouse_click", "mouse_down", "mouse_up"} else ""
    key = str(node.params.get("key", "") or "") if node.op in {"key_press", "key_down", "key_up"} else ""
    metadata: dict[str, Any] = {
        "source_op": node.op,
        "duration": node.params.get("duration", 0.0),
        "strict_port_contract_v1": True,
    }
    if node.op == "mouse_click":
        # Per-action click hold is authored on the mouse_click node and
        # forwarded through the canonical Runner -> supervised executor
        # metadata path. InputService still owns the physical down/up
        # primitive and OutputTransport remains the fallback default.
        metadata["hold_ms"] = int(node.params.get("hold_ms", 50) or 0)
    if current_pointer_mode:
        metadata.update(
            {
                "current_pointer_mode": True,
                "current_pointer_requires_exact_bound_window": True,
                "current_pointer_no_move": True,
            }
        )
        detail = f"target=current_pointer button={button}"
    else:
        detail = _action_detail(node)
    connected_target: dict[str, Any] | None = None
    target_capable_ops = {"key_press", "key_down", "key_up", "mouse_move", "mouse_click", "mouse_down", "mouse_up"}
    mouse_target_ops = {"mouse_move", "mouse_click", "mouse_down", "mouse_up"}
    if node.op in target_capable_ops and node.input_bindings.get("target") is not None:
        target_resolution: dict[str, Any] = {}
        connected_target, target_error = _resolve_action_target_for_node(node, "target", ctx.data_outputs, ctx.recognition_results, ctx.input_results, target_resolution)
        if connected_target is None:
            return _Stop(False, f"{node.op} {target_error}; input target port requires data/action_target. Insert intent.dispatch_admission, target.from_recognition, or target.point before this node. at {ctx.current}", failure_diagnostic=_action_target_failure_fact(node, target_resolution, dispatch="NOT_ISSUED"))
        target_mode = "connected_action_target"
        current_pointer_mode = False
        coordinate_space = str(connected_target.get("coordinate_space", coordinate_space) or coordinate_space)
        metadata.pop("current_pointer_mode", None)
        metadata.pop("current_pointer_requires_exact_bound_window", None)
        metadata.pop("current_pointer_no_move", None)
        metadata.update({"action_target": dict(connected_target), "source_kind": "connected_action_target"})
        if node.op in mouse_target_ops:
            tx, ty = _target_xy(connected_target)
            ox = int(node.params.get("offset_x", 0) or 0)
            oy = int(node.params.get("offset_y", 0) or 0)
            radius = max(0, int(node.params.get("random_radius", 0) or 0))
            x, y, target_trace = _apply_offset_and_random_to_xy(int(tx or 0), int(ty or 0), offset_x=ox, offset_y=oy, random_radius=radius)
            metadata.update(target_trace)
            target_meta = connected_target.get("metadata") if isinstance(connected_target.get("metadata"), dict) else {}
            if target_meta.get("headless_template_action_target_dry_run_integration"):
                metadata.update({
                    "headless_template_action_target_dry_run_integration": "headless_template_action_target_dry_run_integration_v0_1",
                    "headless_template_source": True,
                    "headless_runtime_route": bool(target_meta.get("headless_runtime_route", False)),
                    "headless_target_source_node": str(connected_target.get("source_node", "")),
                    "headless_runtime_provider": target_meta.get("headless_runtime_provider", ""),
                    "coordinate_contract": target_meta.get("coordinate_contract", ""),
                    "headless_center": target_meta.get("headless_center", {}),
                    "final_target": {"x": int(x or 0), "y": int(y or 0), "coordinate_space": coordinate_space},
                })
            detail = f"x={x} y={y} button={button} source=connected_action_target space={coordinate_space}" if node.op in {"mouse_click", "mouse_down", "mouse_up"} else f"x={x} y={y} source=connected_action_target space={coordinate_space}"
        else:
            target_identity = str(connected_target.get("target_identity", connected_target.get("target_id", "")) or "")
            evidence_id = str(connected_target.get("evidence_id", "") or "")
            detail = f"key={key} source=connected_action_target target={target_identity or '-'} evidence={evidence_id or '-'}"
        ctx.action_targets[ctx.current] = dict(connected_target)
    elif node.op in mouse_target_ops and target_mode == "connected_action_target":
        return _Stop(False, f"{node.op} target_mode=connected_action_target but no data/action_target is connected at {ctx.current}", failure_diagnostic=_action_target_failure_fact(node, {}, dispatch="NOT_ISSUED"))
    input_result, bridge_ok, bridge_detail = _execute_input_bridge_or_dry_run(
        input_executor=None if ctx.self_check else ctx.input_executor,
        plan=ctx.plan,
        source_node=node,
        action=action,
        target_mode=target_mode,
        coordinate_space=coordinate_space,
        x=x,
        y=y,
        button=button,
        key=key,
        metadata=metadata,
        recognition_results=ctx.recognition_results,
    )
    input_result["canonical_action"] = ctx.canonical_action_provenance(input_result)
    ctx.record_input_result(ctx.current, input_result)
    output_payload: dict[str, Any] = {"result": dict(input_result), "action_receipt": dict(input_result)}
    if connected_target is not None:
        output_payload.update({"target": dict(connected_target), "x": x, "y": y})
    ctx.data_outputs[ctx.current] = output_payload
    detail = f"{detail} backend={input_result.get('backend', 'dry_run')} dry_run={input_result.get('dry_run', True)}" + (f" {bridge_detail}" if bridge_detail else "")
    outcome = _input_execution_outcome(input_result, bridge_ok)
    terminal_input_dispatch_id = _terminal_input_dispatch_receipt_identity(
        input_result,
        bridge_ok=bridge_ok,
    )
    if terminal_input_dispatch_id:
        ctx.bounded_dispatch_receipt_ids.add(
            f"atomic_input_dispatch:{terminal_input_dispatch_id}"
        )
    if outcome == "cancelled_before_issue":
        result_metadata = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
        final_admission = (
            result_metadata.get("output_dispatch_final_admission")
            if isinstance(result_metadata, dict)
            and isinstance(result_metadata.get("output_dispatch_final_admission"), dict)
            else {}
        )
        ctx.emit_runtime_event(
            "output_dispatch_cancelled_before_issue",
            node_id=ctx.current,
            detail=str(final_admission.get("reason", bridge_detail or "cancelled_before_issue") or "cancelled_before_issue"),
            state=str(ctx.control.state),
            action=node.op,
            target_identity=str(final_admission.get("target_identity", "") or ""),
            arbitration_revision=str(final_admission.get("arbitration_revision", "") or ""),
            source_frame_age_ms=final_admission.get("source_frame_age_ms"),
            max_source_frame_age_ms=final_admission.get("max_source_frame_age_ms"),
            deadline_at_monotonic_ms=final_admission.get("deadline_at_monotonic_ms"),
            input_issued=False,
            real_input=False,
        )
    if ctx.self_check:
        ctx.logs.append(f"[SELF_CHECK] input dry-run node={ctx.current} op={node.op} {detail}".rstrip())
    elif ctx.input_executor is not None:
        ctx.logs.append(f"[INPUT_SERVICE] {ctx.current} {node.op} outcome={outcome} {detail}".rstrip())
    else:
        ctx.logs.append(f"[INPUT] {ctx.current} {node.op} {detail}".rstrip())
    return _StepResult(outcome=outcome, detail=detail)
