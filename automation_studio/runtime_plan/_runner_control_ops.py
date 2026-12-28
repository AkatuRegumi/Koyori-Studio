"""Data, state, control flow, variable and timer nodes."""
from __future__ import annotations

import time
from typing import Any, Mapping

from automation_studio.nodes.task_flow import (
    TASK_GOAL_SPEC_ID,
    TASK_MODULE_REFERENCE_SPEC_ID,
    TIMED_DIRECTIONAL_BEHAVIOR,
    resolve_timed_directional_controller_params,
)

from ._runner_conditions import (
    _compare_scene_value,
    _compare_values,
    _make_condition_result,
    _recognition_match_and_score,
    _resolve_dotted_mapping_path,
    _safe_eval_expression,
)
from ._runner_orchestrator import _active_goal_from_intent
from ._runner_state import RuntimeTraceEvent, _NodeOutcome, _RunnerContext, _StepResult, _Stop
from ._runner_values import (
    _as_bool,
    _as_float,
    _coerce_typed_value,
    _make_action_target,
    _recognition_anchor_xy,
    _resolve_action_target_for_node,
    _resolve_bound_value,
    _sequence_next_nodes,
)
from .diagnostics import bounded_failure_summary_text
from .models import RuntimeNode
from .structured_data_runtime import (
    STRUCTURED_DATA_RUNTIME_CONTRACT,
    execute_structured_data_operation,
)


def controlled_workspace(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    detail = ""
    if ctx.controlled_workspace_executor is None:
        outcome = "failure"
        detail = "CONTROLLED_WORKSPACE_EXECUTOR_REQUIRED"
        ctx.data_outputs[ctx.current] = {
            "schema": "controlled_workspace_runtime_receipt_v0_1",
            "handled": False,
            "ok": False,
            "status": "EXECUTOR_UNAVAILABLE",
            "error_code": detail,
        }
    else:
        try:
            raw_receipt = ctx.controlled_workspace_executor(
                node=node,
                plan=ctx.plan,
                run_control=ctx.control,
            )
            if not isinstance(raw_receipt, Mapping):
                raise TypeError("CONTROLLED_WORKSPACE_EXECUTOR_RESULT_MAPPING_REQUIRED")
            receipt = dict(raw_receipt)
            if str(receipt.get("schema", "")) != "controlled_workspace_runtime_receipt_v0_1":
                raise ValueError("CONTROLLED_WORKSPACE_EXECUTOR_RESULT_SCHEMA_INVALID")
            handled = bool(receipt.get("handled", False))
            transport_ok = bool(receipt.get("ok", False))
            if not handled:
                raise ValueError("CONTROLLED_WORKSPACE_EXECUTOR_NOT_HANDLED")
            ctx.data_outputs[ctx.current] = receipt
            outcome = "success" if transport_ok else "failure"
            detail = (
                f"status={str(receipt.get('status', ''))} "
                f"effect_known={bool(receipt.get('effect_known', False))}"
            )
            ctx.logs.append(f"[CONTROLLED_WORKSPACE] {ctx.current} {node.op} {detail}")
            ctx.emit_runtime_event(
                "controlled_workspace_operation",
                node_id=ctx.current,
                detail=detail,
                state=str(ctx.control.state),
                operation=node.op,
                status=str(receipt.get("status", "")),
                effect_known=bool(receipt.get("effect_known", False)),
                product_owned=True,
                runner_owned=True,
            )
        except Exception as exc:
            outcome = "failure"
            detail = f"CONTROLLED_WORKSPACE_EXECUTOR_EXCEPTION:{type(exc).__name__}:{exc}"
            ctx.data_outputs[ctx.current] = {
                "schema": "controlled_workspace_runtime_receipt_v0_1",
                "handled": False,
                "ok": False,
                "status": "EXECUTOR_EXCEPTION",
                "error_code": detail[:1000],
            }
            ctx.logs.append(f"[CONTROLLED_WORKSPACE] {ctx.current} {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def noop(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    detail = ""
    if ctx.self_check:
        detail = "self_check noop"
    return _StepResult(detail=detail)


def log(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    msg = str(node.params.get("message", ""))
    ctx.logs.append(msg)
    detail = msg
    return _StepResult(detail=detail)


def terminal_fail(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    explicit_terminal_failure_reason = str(
        node.params.get("reason", "EXPLICIT_TERMINAL_FAILURE")
        or "EXPLICIT_TERMINAL_FAILURE"
    )
    # Only passive log/wait edges can carry a miss to a shared fail sink.
    cause = ctx.pending_miss_cause or (ctx.trace[-1] if ctx.trace else None)
    if cause is not None and cause.outcome in {"failure", "timeout", "cancelled_before_issue", "false"}:
        task = ctx.controller_task_results.get(cause.node_id, {})
        controller = dict(task.get("controller_result", {}) or {})
        receipt = ctx.input_results.get(cause.node_id, {})
        cause_reason = str(controller.get("reason") or receipt.get("error") or
                           task.get("detail") or cause.detail or
                           ("RECOGNITION_MISS" if cause.node_id in ctx.recognition_misses else ""))
        if cause_reason:
            cause_detail = bounded_failure_summary_text(ctx.data_outputs.get(cause.node_id, {}).get("detail"))
            ctx.data_outputs[ctx.current] = {"authored_reason": explicit_terminal_failure_reason,
                "cause_node_id": cause.node_id, "cause_node_op": cause.op, "cause_outcome": cause.outcome,
                "cause_reason": cause_reason, **({"cause_node_detail": cause_detail} if cause_detail else {})}
            explicit_terminal_failure_reason += f"; cause[{cause.node_id}/{cause.outcome}]: {cause_reason}"
    outcome = "failure"
    detail = explicit_terminal_failure_reason
    ctx.logs.append(f"[TERMINAL_FAIL] {ctx.current} {explicit_terminal_failure_reason}")
    return _StepResult(outcome=outcome, detail=detail, explicit_terminal_failure_reason=explicit_terminal_failure_reason)


def data_literal(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    value = node.params.get("value")
    if node.spec == TASK_GOAL_SPEC_ID and node.input_bindings.get("active_intent") is not None:
        bound_goal_intent = _resolve_bound_value(
            node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results
        )
        if isinstance(bound_goal_intent, dict) and "active_intent" in bound_goal_intent:
            bound_goal_intent = bound_goal_intent.get("active_intent")
        if isinstance(bound_goal_intent, Mapping):
            goal_now_ms, _ = ctx.runner_owned_now_ms(node)
            materialized_goal = _active_goal_from_intent(ctx,
                bound_goal_intent,
                value,
                decision_now_ms=goal_now_ms,
            )
            if materialized_goal is not None:
                value = materialized_goal
    detail = f"value_type={type(value).__name__} real_input=False"
    if node.spec == TASK_MODULE_REFERENCE_SPEC_ID and node.params.get("behavior") == TIMED_DIRECTIONAL_BEHAVIOR:
        direction = _resolve_bound_value(
            node, "direction", ctx.data_outputs, ctx.recognition_results, ctx.input_results
        )
        if direction is not None and not (isinstance(direction, str) and not direction.strip()):
            binding = value["executor_bindings"][0]
            defaults = binding["payload_defaults"]
            try:
                _, applied_direction = resolve_timed_directional_controller_params(
                    defaults, {"direction": direction},
                )
            except ValueError as exc:
                value, outcome, detail = None, "failure", str(exc)
            else:
                resolved_binding = {
                    **binding, "payload_defaults": {**defaults, "directions": applied_direction["directions"]},
                }
                value = {**value, "executor_bindings": [resolved_binding], "bindings": [resolved_binding]}
    ctx.data_outputs[ctx.current] = {"value": value, "result": value, "real_input": False}
    if node.spec == TASK_GOAL_SPEC_ID:
        ctx.data_outputs[ctx.current]["active_goal"] = value
    elif node.spec == TASK_MODULE_REFERENCE_SPEC_ID:
        ctx.data_outputs[ctx.current]["module_reference"] = value
    ctx.logs.append(f"[DATA_LITERAL] {ctx.current} {detail}")
    ctx.emit_runtime_event(
        "data_literal_emitted",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        value_type=type(value).__name__,
        real_input=False,
    )
    return _StepResult(outcome=outcome, detail=detail)


def structured_data(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    input_port = "anchors" if node.op == "data_collection_associate_nearest" else ("object" if node.op == "data_object_set" else ("value" if node.op in {"data_object_get", "data_parse_scalar"} else "collection"))
    structured_value = _resolve_bound_value(
        node,
        input_port,
        ctx.data_outputs,
        ctx.recognition_results,
        ctx.input_results,
    )
    object_is_bound = (
        node.op == "data_object_set"
        and node.input_bindings.get("object") is not None
    )
    field_value_is_bound = (
        node.op == "data_object_set"
        and node.input_bindings.get("value") is not None
    )
    field_value = (
        _resolve_bound_value(
            node,
            "value",
            ctx.data_outputs,
            ctx.recognition_results,
            ctx.input_results,
        )
        if field_value_is_bound
        else None
    )
    secondary_is_bound = (
        node.op == "data_collection_associate_nearest"
        and node.input_bindings.get("candidates") is not None
    )
    secondary_value = (
        _resolve_bound_value(
            node,
            "candidates",
            ctx.data_outputs,
            ctx.recognition_results,
            ctx.input_results,
        )
        if secondary_is_bound
        else None
    )
    index_bound = node.input_bindings.get("index") is not None
    expected_bound = node.input_bindings.get("expected") is not None
    index_value = (
        _resolve_bound_value(
            node,
            "index",
            ctx.data_outputs,
            ctx.recognition_results,
            ctx.input_results,
        )
        if index_bound
        else None
    )
    expected_value = (
        _resolve_bound_value(
            node,
            "expected",
            ctx.data_outputs,
            ctx.recognition_results,
            ctx.input_results,
        )
        if expected_bound
        else None
    )
    structured_result = execute_structured_data_operation(
        node.op,
        value=structured_value,
        params=node.params,
        index_value=index_value,
        expected_value=expected_value,
        expected_is_bound=expected_bound,
        object_is_bound=object_is_bound,
        field_value=field_value,
        field_value_is_bound=field_value_is_bound,
        secondary_value=secondary_value,
        secondary_is_bound=secondary_is_bound,
    )
    ctx.data_outputs[ctx.current] = {
        **dict(structured_result.outputs),
        "structured_data_contract": STRUCTURED_DATA_RUNTIME_CONTRACT,
        "real_input": False,
    }
    outcome = "success" if structured_result.ok else "failure"
    detail = (
        f"op={node.op} ok={structured_result.ok} "
        f"error_code={structured_result.error_code or '-'} "
        f"{structured_result.detail or ''}"
    ).rstrip()
    ctx.logs.append(f"[STRUCTURED_DATA] {ctx.current} {detail}")
    ctx.emit_runtime_event(
        "structured_data_operation",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        operation=node.op,
        ok=bool(structured_result.ok),
        error_code=str(structured_result.error_code or ""),
        bounded=True,
        real_input=False,
        runtime_contract=STRUCTURED_DATA_RUNTIME_CONTRACT,
    )
    return _StepResult(outcome=outcome, detail=detail)


def state_set(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    state_id = str(node.params.get("state_id", "") or node.params.get("state", "") or "default")
    scope = str(node.params.get("scope", "") or "")
    record = ctx.state_machine.set_state(state_id, scope=scope, node_id=ctx.current, reason="state_set")
    snapshot = ctx.state_machine.snapshot()
    ctx.data_outputs[ctx.current] = {"result": True, "state": snapshot.get("current_state"), "scope": snapshot.get("active_scope"), "transition": record.to_dict(), "state_machine": snapshot}
    detail = f"state={snapshot.get('current_state')} scope={snapshot.get('active_scope')} from={record.from_state}"
    ctx.logs.append(f"[STATE] {ctx.current} set {detail}")
    ctx.emit_runtime_event("state_transition", node_id=ctx.current, detail=detail, state=str(ctx.control.state),
                        state_transition=record.to_dict())
    return _StepResult(detail=detail)


def state_assert(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    expected = str(node.params.get("expected_state", "") or "")
    ok_state = ctx.state_machine.assert_state(expected)
    outcome = "success" if ok_state else "failure"
    snapshot = ctx.state_machine.snapshot()
    assert_record = {
        "schema_version": "state_assert_focus_v0_1",
        "node_id": ctx.current,
        "expected_state": expected,
        "current_state": snapshot.get("current_state"),
        "active_scope": snapshot.get("active_scope"),
        "matched": ok_state,
        "outcome": outcome,
    }
    ctx.data_outputs[ctx.current] = {"result": ok_state, "expected_state": expected, "current_state": snapshot.get("current_state"), "active_scope": snapshot.get("active_scope"), "state_assert": assert_record, "state_machine": snapshot}
    detail = f"expected={expected or '<any>'} current={snapshot.get('current_state')} scope={snapshot.get('active_scope')} matched={ok_state}"
    ctx.logs.append(f"[STATE] {ctx.current} assert {detail}")
    ctx.emit_runtime_event("state_assert", node_id=ctx.current, detail=detail, state=str(ctx.control.state))
    return _StepResult(outcome=outcome, detail=detail)


def state_transition(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    expected = str(node.params.get("from_state", "") or "")
    target = str(node.params.get("to_state", "") or "default")
    scope = str(node.params.get("scope", "") or "")
    if expected and not ctx.state_machine.assert_state(expected):
        outcome = "failure"
        snapshot = ctx.state_machine.snapshot()
        ctx.data_outputs[ctx.current] = {"result": False, "from_state": expected, "to_state": target, "current_state": snapshot.get("current_state"), "active_scope": snapshot.get("active_scope"), "state_machine": snapshot}
        detail = f"from_state_mismatch expected={expected} current={snapshot.get('current_state')} to={target}"
        ctx.logs.append(f"[STATE] {ctx.current} transition {detail}")
    else:
        record = ctx.state_machine.set_state(target, scope=scope, node_id=ctx.current, reason=f"transition from {expected or '<any>'}")
        snapshot = ctx.state_machine.snapshot()
        ctx.data_outputs[ctx.current] = {"result": True, "from_state": record.from_state, "to_state": record.to_state, "current_state": snapshot.get("current_state"), "active_scope": snapshot.get("active_scope"), "transition": record.to_dict(), "state_machine": snapshot}
        detail = f"from={record.from_state} to={record.to_state} scope={record.scope}"
        ctx.logs.append(f"[STATE] {ctx.current} transition {detail}")
        ctx.emit_runtime_event("state_transition", node_id=ctx.current, detail=detail, state=str(ctx.control.state),
                            state_transition=record.to_dict())
    return _StepResult(outcome=outcome, detail=detail)


def monitor_scope_status(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    snapshot = ctx.state_machine.monitor_scope_snapshot()
    ctx.data_outputs[ctx.current] = {"result": True, "current_state": snapshot.get("current_state"), "active_scope": snapshot.get("active_scope"), "monitor_scope": snapshot}
    detail = f"current_state={snapshot.get('current_state')} active_scope={snapshot.get('active_scope')} scopes={snapshot.get('scope_count')}"
    ctx.logs.append(f"[SCOPE] {ctx.current} {detail}")
    return _StepResult(detail=detail)


def wait(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    seconds = float(node.params.get("seconds", 0.0))
    if seconds < 0:
        return _Stop(False, f"negative wait seconds at {ctx.current}")
    if ctx.self_check or ctx.skip_wait:
        detail = f"seconds={seconds} skipped_by_self_check"
        ctx.logs.append(f"[SELF_CHECK] wait skipped node={ctx.current} seconds={seconds}")
    else:
        ctx.emit_runtime_event("node_wait", node_id=ctx.current, detail=f"seconds={seconds}", state=str(ctx.control.state))
        wait_check = ctx.recovery_admission_check if ctx.recovering_instance else None
        if ctx.control.watch_during_wait and seconds > 0:
            # The run's existing provider publishes through its active visual handoff.
            # Never borrow the suspended Resident capture session during a Run.
            def wait_check():
                if ctx.recovering_instance and (reason := ctx.recovery_admission_check()):
                    return reason
                return ctx.control.observe_watch(ctx.scene_state_provider)

        interrupt = ctx.control.sleep(
            seconds, node_id=ctx.current, detail="wait",
            admission_check=wait_check,
        )
        if interrupt:
            detail = f"run_control {interrupt} during wait"
            ctx.logs.append(f"[RUN_CONTROL] {ctx.current} {detail} run_id={ctx.control.run_id}")
            ctx.trace.append(RuntimeTraceEvent(ctx.current, "run_control", interrupt, detail))
            return _Stop(False, detail)
        detail = f"seconds={seconds}"
    return _StepResult(detail=detail)


def compare(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    left = _resolve_bound_value(node, "left_value", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    right = _resolve_bound_value(node, "right_value", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if left is None:
        left = node.params.get("left", "")
    if right is None:
        right = node.params.get("right", "")
    operator = str(node.params.get("operator", "=="))
    value_type = str(node.params.get("value_type", "number"))
    result = _compare_values(left, operator, right, value_type)
    ctx.data_outputs[ctx.current] = {"result": result, "left": left, "right": right}
    detail = f"{left!r} {operator} {right!r} type={value_type} -> {result}"
    ctx.logs.append(f"[LOGIC] {ctx.current} compare {detail}")
    return _StepResult(detail=detail)


def scene_state_path_condition(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    scene_state = _resolve_bound_value(node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if not isinstance(scene_state, dict):
        outcome = "failure"
        ctx.data_outputs[ctx.current] = {"result": False, "actual": None, "path_found": False}
        detail = "connected SceneState is required"
        ctx.logs.append(f"[LOGIC] {ctx.current} scene_state_path_condition {detail}")
    elif bool(node.params.get("require_fresh", True)) and scene_state.get("fresh") is not True:
        outcome = "failure"
        ctx.data_outputs[ctx.current] = {"result": False, "actual": None, "path_found": False, "fresh": False}
        detail = "fresh SceneState is required"
        ctx.logs.append(f"[LOGIC] {ctx.current} scene_state_path_condition {detail}")
    else:
        path = str(node.params.get("path", "") or "")
        found, actual = _resolve_dotted_mapping_path(scene_state, path)
        expected = node.params.get("expected")
        operator = str(node.params.get("operator", "==") or "==")
        result = bool(found and _compare_scene_value(actual, operator, expected))
        outcome = "true" if result else "false"
        ctx.data_outputs[ctx.current] = {
            "result": result,
            "actual": actual,
            "expected": expected,
            "path": path,
            "path_found": found,
            "fresh": bool(scene_state.get("fresh", False)),
        }
        detail = f"path={path!r} found={found} actual={actual!r} {operator} expected={expected!r} -> {result}"
        ctx.logs.append(f"[LOGIC] {ctx.current} scene_state_path_condition {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def branch(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    value = _resolve_bound_value(node, "condition", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if value is None:
        value = node.params.get("default_condition", False)
    condition = _as_bool(value)
    ctx.data_outputs[ctx.current] = {"condition": condition, "result": condition}
    outcome = "true" if condition else "false"
    detail = f"condition={condition} -> {outcome}"
    ctx.logs.append(f"[LOGIC] {ctx.current} branch {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def wait_until(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    value = _resolve_bound_value(node, "condition", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    recognition_value = _resolve_bound_value(node, "recognition", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if recognition_value is not None:
        value = recognition_value
    if value is None:
        value = node.params.get("mock_condition", True)
    condition = _as_bool(value)
    timeout_ms = max(0, int(node.params.get("timeout_ms", 0)))
    interval_ms = max(0, int(node.params.get("interval_ms", 0)))
    if condition:
        outcome = "success"
        detail = f"condition=True timeout_ms={timeout_ms}"
    else:
        if not (ctx.self_check or ctx.skip_wait) and timeout_ms > 0:
            deadline = time.monotonic() + timeout_ms / 1000.0
            while time.monotonic() < deadline:
                if interval_ms > 0:
                    interrupt = ctx.control.sleep(min(interval_ms / 1000.0, max(0.0, deadline - time.monotonic())), node_id=ctx.current, detail="wait_until")
                    if interrupt:
                        detail = f"run_control {interrupt} during wait_until"
                        ctx.logs.append(f"[RUN_CONTROL] {ctx.current} {detail} run_id={ctx.control.run_id}")
                        ctx.trace.append(RuntimeTraceEvent(ctx.current, "run_control", interrupt, detail))
                        return _Stop(False, detail)
                else:
                    break
        outcome = "timeout"
        detail = f"condition=False timeout_ms={timeout_ms}"
    ctx.data_outputs[ctx.current] = {"condition": condition, "result": condition, "timed_out": outcome == "timeout"}
    ctx.logs.append(f"[LOGIC] {ctx.current} wait_until {detail} outcome={outcome}")
    return _StepResult(outcome=outcome, detail=detail)


def selector(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    selected = "fallback"
    evaluated: list[str] = []
    for key, default_name in (("case_a", "default_a"), ("case_b", "default_b"), ("case_c", "default_c")):
        value = _resolve_bound_value(node, key, ctx.data_outputs, ctx.recognition_results, ctx.input_results)
        if value is None:
            value = node.params.get(default_name, False)
        is_true = _as_bool(value)
        evaluated.append(f"{key}={is_true}")
        if is_true:
            selected = key
            break
    outcome = selected
    ctx.data_outputs[ctx.current] = {"selected": selected, "result": selected}
    detail = ", ".join(evaluated) + f" -> {selected}"
    ctx.logs.append(f"[LOGIC] {ctx.current} selector {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def condition_from_recognition(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    recognition = _resolve_bound_value(node, "recognition", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    matched = False
    score = 0.0
    target: dict[str, Any] | None = None
    if not isinstance(recognition, dict):
        detail = "missing recognition input"
        condition_result = _make_condition_result(node_id=ctx.current, predicate_type="recognition", matched=False, detail=detail)
        ctx.data_outputs[ctx.current] = {"result": False, "matched": False, "condition_result": condition_result, "score": 0.0}
        ctx.logs.append(f"[COND] {ctx.current} from_recognition {detail}")
    else:
        rec_matched, score = _recognition_match_and_score(recognition)
        min_score = _as_float(node.params.get("min_score", 0.85), 0.85)
        require_match = _as_bool(node.params.get("require_match", True))
        matched = (rec_matched or not require_match) and score >= min_score
        target_detail = ""
        if matched and _as_bool(node.params.get("emit_action_target", True)):
            anchor = str(node.params.get("anchor", "center") or "center")
            x, y, anchor_source = _recognition_anchor_xy(recognition, anchor)
            if x is not None and y is not None:
                coordinate_space = str(node.params.get("coordinate_space", "source") or "source")
                if coordinate_space == "source":
                    coordinate_space = str(recognition.get("coordinate_space", "screen") or "screen")
                ox = int(node.params.get("offset_x", 0) or 0)
                oy = int(node.params.get("offset_y", 0) or 0)
                binding = node.input_bindings.get("recognition")
                source_node = str(recognition.get("source_node", "") or (binding.source_node if binding else ctx.current))
                target = _make_action_target(
                    node_id=ctx.current,
                    x=int(float(x or 0)) + ox,
                    y=int(float(y or 0)) + oy,
                    coordinate_space=coordinate_space,
                    source_kind="condition_from_recognition",
                    source_node=source_node,
                    source_port="result",
                    metadata={
                        "recognition": dict(recognition),
                        "matched": rec_matched,
                        "score": score,
                        "min_score": min_score,
                        "anchor": anchor,
                        "anchor_source": anchor_source,
                        "offset_x": ox,
                        "offset_y": oy,
                        "capture_source": dict(recognition.get("capture_source", {})) if isinstance(recognition.get("capture_source"), dict) else {},
                        "source_region": dict(recognition.get("source_region", {})) if isinstance(recognition.get("source_region"), dict) else {},
                        "condition_predicate_adapter_v1": True,
                    },
                )
                ctx.action_targets[ctx.current] = dict(target)
                target_detail = f" target=({target['x']},{target['y']}) space={target['coordinate_space']} anchor={anchor_source}"
            else:
                target_detail = f" target=missing_anchor:{anchor}"
        detail = f"matched={matched} recognition_matched={rec_matched} score={score:.3f} min_score={min_score:.3f}{target_detail}"
        condition_result = _make_condition_result(
            node_id=ctx.current,
            predicate_type="recognition",
            matched=matched,
            detail=detail,
            score=score,
            source_node=str(recognition.get("source_node", "") or ""),
            source_port=str(recognition.get("source_port", "result") or "result"),
            payload={"min_score": min_score, "require_match": require_match},
        )
        ctx.data_outputs[ctx.current] = {
            "result": bool(matched),
            "matched": bool(matched),
            "condition_result": condition_result,
            "recognition_result": dict(recognition),
            "score": score,
        }
        ctx.recognition_results[ctx.current] = dict(recognition)
        if target is not None:
            ctx.data_outputs[ctx.current]["action_target"] = dict(target)
        ctx.logs.append(f"[COND] {ctx.current} from_recognition {detail}")
    return _StepResult(detail=detail)


def condition_score_check(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    recognition = _resolve_bound_value(node, "recognition", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if not isinstance(recognition, dict):
        detail = "missing recognition input"
        condition_result = _make_condition_result(node_id=ctx.current, predicate_type="score_check", matched=False, detail=detail)
        ctx.data_outputs[ctx.current] = {"result": False, "matched": False, "condition_result": condition_result, "score": 0.0}
        ctx.logs.append(f"[COND] {ctx.current} score_check {detail}")
    else:
        rec_matched, score = _recognition_match_and_score(recognition)
        min_score = _as_float(node.params.get("min_score", 0.85), 0.85)
        require_match = _as_bool(node.params.get("require_match", True))
        matched = (rec_matched or not require_match) and score >= min_score
        detail = f"matched={matched} recognition_matched={rec_matched} score={score:.3f} min_score={min_score:.3f}"
        condition_result = _make_condition_result(
            node_id=ctx.current,
            predicate_type="score_check",
            matched=matched,
            detail=detail,
            score=score,
            source_node=str(recognition.get("source_node", "") or ""),
            source_port=str(recognition.get("source_port", "result") or "result"),
            payload={"min_score": min_score, "require_match": require_match},
        )
        ctx.data_outputs[ctx.current] = {"result": bool(matched), "matched": bool(matched), "condition_result": condition_result, "score": score}
        ctx.logs.append(f"[COND] {ctx.current} score_check {detail}")
    return _StepResult(detail=detail)


def condition_action_target_exists(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    target, error = _resolve_action_target_for_node(node, "target", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    matched = target is not None
    detail = "action_target exists" if matched else error
    condition_result = _make_condition_result(
        node_id=ctx.current,
        predicate_type="action_target_exists",
        matched=matched,
        detail=detail,
        source_node=str(target.get("source_node", "") if isinstance(target, dict) else ""),
        source_port=str(target.get("source_port", "target") if isinstance(target, dict) else "target"),
    )
    ctx.data_outputs[ctx.current] = {"result": bool(matched), "matched": bool(matched), "condition_result": condition_result}
    if target is not None:
        ctx.action_targets[ctx.current] = dict(target)
        ctx.data_outputs[ctx.current]["action_target"] = dict(target)
    ctx.logs.append(f"[COND] {ctx.current} action_target_exists {detail}")
    return _StepResult(detail=detail)


def condition_action_effect_verified(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    verification = _resolve_bound_value(
        node, "verification_result", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    matched = bool(isinstance(verification, dict) and _as_bool(verification.get("verified", False)))
    if isinstance(verification, dict):
        reason = str(verification.get("reason", verification.get("status", "")) or "")
        detail = f"verified={matched} reason={reason or '-'}"
        source_node = str(verification.get("node_id", "") or "")
    else:
        detail = "missing action_effect_verification_result input"
        source_node = ""
    condition_result = _make_condition_result(
        node_id=ctx.current,
        predicate_type="action_effect_verified",
        matched=matched,
        detail=detail,
        source_node=source_node,
        source_port="verification_result",
        payload={"verification_result": dict(verification) if isinstance(verification, dict) else {}},
    )
    ctx.data_outputs[ctx.current] = {
        "result": matched,
        "matched": matched,
        "condition_result": condition_result,
        "verification_result": dict(verification) if isinstance(verification, dict) else {},
    }
    ctx.logs.append(f"[COND] {ctx.current} action_effect_verified {detail}")
    return _StepResult(detail=detail)


def logic_bool(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    if node.op == "logic_bool_not":
        value = _resolve_bound_value(node, "value", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
        if value is None:
            value = node.params.get("default_value", False)
        result = not _as_bool(value)
        detail = f"not {bool(_as_bool(value))} -> {result}"
    else:
        a = _resolve_bound_value(node, "a", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
        b = _resolve_bound_value(node, "b", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
        if a is None:
            a = node.params.get("default_a", False)
        if b is None:
            b = node.params.get("default_b", False)
        aa = _as_bool(a)
        bb = _as_bool(b)
        if node.op == "logic_bool_and":
            result = aa and bb
            detail = f"{aa} and {bb} -> {result}"
        else:
            result = aa or bb
            detail = f"{aa} or {bb} -> {result}"
    ctx.data_outputs[ctx.current] = {"result": bool(result), "matched": bool(result)}
    ctx.logs.append(f"[LOGIC] {ctx.current} {node.op} {detail}")
    return _StepResult(detail=detail)


def condition_debug_log(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    condition = _resolve_bound_value(node, "condition_result", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if not isinstance(condition, dict):
        outcome = "failure"
        detail = "missing condition_result input"
        ctx.logs.append(f"[COND_DEBUG] {ctx.current} {detail}")
    else:
        prefix = str(node.params.get("prefix", "[COND_DEBUG]") or "[COND_DEBUG]")
        detail = (
            f"matched={condition.get('matched')} type={condition.get('predicate_type', condition.get('matched_type', ''))} "
            f"score={condition.get('score', condition.get('matched_score', '-'))} detail={condition.get('detail', condition.get('route', ''))}"
        )
        ctx.logs.append(f"{prefix} {ctx.current} {detail}")
        ctx.data_outputs[ctx.current] = {"condition_result": dict(condition), "result": dict(condition), "matched": _as_bool(condition.get("matched", False))}
    return _StepResult(outcome=outcome, detail=detail)


def flow_sequence(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    branch_nodes = _sequence_next_nodes(ctx.plan, ctx.current)
    ctx.data_outputs[ctx.current] = {"branch_count": len(branch_nodes), "result": len(branch_nodes)}
    detail = f"branches={len(branch_nodes)}"
    ctx.logs.append(f"[FLOW] {ctx.current} sequence {detail}")
    return _StepResult(detail=detail)


def variable_set(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    name = str(node.params.get("name", "")).strip()
    if not name:
        return _Stop(False, f"variable_set missing name at {ctx.current}")
    value = _resolve_bound_value(node, "value", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if value is None:
        value = node.params.get("value", "")
    value_type = str(node.params.get("value_type", "string"))
    typed_value = _coerce_typed_value(value, value_type)
    ctx.node_variable_store[name] = typed_value
    ctx.data_outputs[ctx.current] = {"value": typed_value, "result": typed_value}
    detail = f"{name}={typed_value!r} type={value_type}"
    ctx.logs.append(f"[VAR] {ctx.current} set {detail}")
    return _StepResult(detail=detail)


def variable_get(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    name = str(node.params.get("name", "")).strip()
    if not name:
        return _Stop(False, f"variable_get missing name at {ctx.current}")
    exists = name in ctx.node_variable_store
    value = ctx.node_variable_store.get(name, _coerce_typed_value(node.params.get("default", ""), str(node.params.get("value_type", "string"))))
    ctx.data_outputs[ctx.current] = {"value": value, "result": value, "exists": exists}
    detail = f"{name}={value!r} exists={exists}"
    ctx.logs.append(f"[VAR] {ctx.current} get {detail}")
    return _StepResult(detail=detail)


def variable_add(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    name = str(node.params.get("name", "")).strip()
    if not name:
        return _Stop(False, f"variable_add missing name at {ctx.current}")
    delta_value = _resolve_bound_value(node, "delta_value", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if delta_value is None:
        delta_value = node.params.get("delta", 1.0)
    current_value = ctx.node_variable_store.get(name, node.params.get("initial", 0.0))
    new_value = _as_float(current_value) + _as_float(delta_value)
    if float(new_value).is_integer():
        new_value = int(new_value)
    ctx.node_variable_store[name] = new_value
    ctx.data_outputs[ctx.current] = {"value": new_value, "result": new_value, "delta": delta_value}
    detail = f"{name}: {current_value!r} + {delta_value!r} -> {new_value!r}"
    ctx.logs.append(f"[VAR] {ctx.current} add {detail}")
    return _StepResult(detail=detail)


def timer_start(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    name = str(node.params.get("name", "")).strip()
    if not name:
        return _Stop(False, f"timer_start missing name at {ctx.current}")
    ctx.node_timer_store[name] = time.monotonic()
    ctx.data_outputs[ctx.current] = {"timer": name, "result": name}
    detail = f"timer={name} started"
    ctx.logs.append(f"[TIMER] {ctx.current} start {detail}")
    return _StepResult(detail=detail)


def timer_read(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    name = str(node.params.get("name", "")).strip()
    exists = name in ctx.node_timer_store
    elapsed_ms = (time.monotonic() - ctx.node_timer_store[name]) * 1000.0 if exists else 0.0
    ctx.data_outputs[ctx.current] = {"elapsed_ms": elapsed_ms, "result": elapsed_ms, "exists": exists}
    detail = f"timer={name} elapsed_ms={elapsed_ms:.3f} exists={exists}"
    ctx.logs.append(f"[TIMER] {ctx.current} read {detail}")
    return _StepResult(detail=detail)


def timer_check(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    name = str(node.params.get("name", "")).strip()
    elapsed_value = _resolve_bound_value(node, "elapsed_ms", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if elapsed_value is None:
        elapsed_value = (time.monotonic() - ctx.node_timer_store[name]) * 1000.0 if name in ctx.node_timer_store else 0.0
    elapsed_ms = _as_float(elapsed_value)
    operator = str(node.params.get("operator", ">="))
    threshold = _as_float(node.params.get("threshold_ms", 0.0))
    result = _compare_values(elapsed_ms, operator, threshold, "number")
    outcome = "true" if result else "false"
    ctx.data_outputs[ctx.current] = {"elapsed_ms": elapsed_ms, "result": result}
    detail = f"elapsed_ms={elapsed_ms:.3f} {operator} {threshold:.3f} -> {result}"
    ctx.logs.append(f"[TIMER] {ctx.current} check {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def expression(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    expression = str(node.params.get("expression", ""))
    try:
        value = _safe_eval_expression(expression, ctx.node_variable_store)
    except Exception as exc:
        return _Stop(False, f"expression failed at {ctx.current}: {exc}")
    result = _as_bool(value)
    outcome = "true" if result else "false"
    ctx.data_outputs[ctx.current] = {"value": value, "result": result}
    detail = f"{expression!r} -> {value!r} ({result})"
    ctx.logs.append(f"[EXPR] {ctx.current} expression {detail}")
    return _StepResult(outcome=outcome, detail=detail)
