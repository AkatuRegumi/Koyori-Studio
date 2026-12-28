"""Active condition evaluation, grouped cases and wait-any."""
from __future__ import annotations

import ast
import time
from typing import Any


from ._runner_probes import _mock_probe, _probe_data_outputs
from ._runner_state import (
    ProbeExecutor,
    RuntimeTraceEvent,
    _NodeOutcome,
    _RunnerContext,
    _StepResult,
    _Stop,
)
from ._runner_values import (
    _action_target_evidence_rejection,
    _as_bool,
    _as_float,
    _binding_list_for_port,
    _is_fatal_real_obs_error,
    _make_action_target,
    _recognition_anchor_xy,
    _recognition_evidence_rejection,
    _resolve_action_target_for_node,
    _resolve_bound_value,
)
from .models import (
    RuntimeInputBinding,
    RuntimeNode,
    RuntimePlan,
    explicit_float_value,
    explicit_int_value,
)


_CONDITION_ACTIVE_PROBE_OPS = {
    "template_match",
    "color_match",
    "multi_color_match",
    "multi_template_match",
    "wait_template_match",
    "wait_multi_template_match",
    "wait_color_match",
    "wait_multi_color_match",
}


def _iter_input_bindings(value: Any) -> list[RuntimeInputBinding]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, RuntimeInputBinding)]
    if isinstance(value, RuntimeInputBinding):
        return [value]
    return []


def _active_condition_store_probe_output(
    node: RuntimeNode,
    recognition: dict[str, Any],
    *,
    recognition_results: dict[str, dict[str, Any]],
    data_outputs: dict[str, dict[str, Any]],
) -> None:
    payload = dict(recognition)
    payload.setdefault("source_node", node.id)
    payload.setdefault("source_port", "result")
    payload.setdefault("op", node.op)
    payload.setdefault("active_condition_eval_v1", True)
    metadata = payload.setdefault("metadata", {})
    if isinstance(metadata, dict):
        metadata["active_condition_eval_v1"] = True
    recognition_results[node.id] = dict(payload)
    data_outputs[node.id] = _probe_data_outputs(payload)


def _active_condition_run_probe_node(
    node: RuntimeNode,
    plan: RuntimePlan,
    *,
    self_check: bool,
    real_observation: bool,
    probe_executor: ProbeExecutor | None,
    recognition_results: dict[str, dict[str, Any]],
    data_outputs: dict[str, dict[str, Any]],
    logs: list[str],
) -> tuple[bool, str]:
    if self_check:
        hit, detail, recognition = _mock_probe(node, plan)
        detail += " | forced_success_by_self_check"
        recognition["matched"] = True
        recognition["hit"] = True
        recognition["forced_success_by_self_check"] = True
        _active_condition_store_probe_output(node, recognition, recognition_results=recognition_results, data_outputs=data_outputs)
        logs.append(f"[COND_EVAL] {node.id} probe self_check {detail}")
        return True, detail

    if probe_executor is not None:
        try:
            probe_result = probe_executor(node, plan)
        except Exception as exc:
            detail = f"probe exception: {exc}"
            recognition = {
                "schema_version": "recognition_result_v0",
                "ok": False,
                "matched": False,
                "hit": False,
                "score": 0.0,
                "threshold": node.params.get("threshold", 0.85),
                "source_node": node.id,
                "source_port": "result",
                "op": node.op,
                "error": str(exc),
                "active_condition_eval_v1": True,
            }
            _active_condition_store_probe_output(node, recognition, recognition_results=recognition_results, data_outputs=data_outputs)
            logs.append(f"[COND_EVAL] {node.id} probe outcome=false {detail}")
            return False, detail
        recognition = dict(probe_result.recognition_result or {})
        if not recognition:
            recognition = {
                "schema_version": "recognition_result_v0",
                "ok": bool(probe_result.ok),
                "matched": bool(probe_result.matched),
                "hit": bool(probe_result.matched),
                "score": 1.0 if probe_result.matched else 0.0,
                "threshold": node.params.get("threshold", 0.85),
                "source_node": node.id,
                "source_port": "result",
                "op": node.op,
                "detail": probe_result.detail,
            }
        recognition.setdefault("ok", bool(probe_result.ok))
        recognition.setdefault("matched", bool(probe_result.matched))
        recognition.setdefault("hit", bool(probe_result.matched))
        recognition.setdefault("source_node", node.id)
        recognition.setdefault("source_port", "result")
        recognition.setdefault("op", node.op)
        hit = bool(probe_result.ok and probe_result.matched)
        detail = probe_result.detail or f"matched={probe_result.matched}"
        _active_condition_store_probe_output(node, recognition, recognition_results=recognition_results, data_outputs=data_outputs)
        logs.append(f"[COND_EVAL] {node.id} probe outcome={'true' if hit else 'false'} {detail}".rstrip())
        # For active condition evaluation, a clean non-match is a false case,
        # not a fatal Runtime failure.  The returned boolean says the dependency
        # was evaluated, not that it matched.
        return True, detail

    if real_observation:
        detail = f"CONDITION_REAL_PROBE_REQUIRED at {node.id}: {node.op}"
        logs.append(f"[COND_EVAL] {node.id} blocked={detail}")
        return False, detail

    hit, detail, recognition = _mock_probe(node, plan)
    _active_condition_store_probe_output(node, recognition, recognition_results=recognition_results, data_outputs=data_outputs)
    logs.append(f"[COND_EVAL] {node.id} probe outcome={'true' if hit else 'false'} {detail}")
    return True, detail


def _active_condition_execute_node(
    node: RuntimeNode,
    plan: RuntimePlan,
    *,
    data_outputs: dict[str, dict[str, Any]],
    recognition_results: dict[str, dict[str, Any]],
    input_results: dict[str, dict[str, Any]],
    action_targets: dict[str, dict[str, Any]],
    variable_store: dict[str, Any],
    logs: list[str],
    self_check: bool,
    real_observation: bool,
    probe_executor: ProbeExecutor | None,
) -> tuple[bool, str]:
    if node.op in _CONDITION_ACTIVE_PROBE_OPS:
        return _active_condition_run_probe_node(
            node,
            plan,
            self_check=self_check,
            real_observation=real_observation,
            probe_executor=probe_executor,
            recognition_results=recognition_results,
            data_outputs=data_outputs,
            logs=logs,
        )

    if node.op == "condition_from_recognition":
        recognition = _resolve_bound_value(node, "recognition", data_outputs, recognition_results, input_results)
        target: dict[str, Any] | None = None
        if not isinstance(recognition, dict):
            detail = "missing recognition input"
            condition_result = _make_condition_result(node_id=node.id, predicate_type="recognition", matched=False, detail=detail)
            data_outputs[node.id] = {"result": False, "matched": False, "condition_result": condition_result, "score": 0.0}
            logs.append(f"[COND_EVAL] {node.id} from_recognition {detail}")
            return True, detail
        if real_observation:
            rejection = _recognition_evidence_rejection(recognition)
            if rejection:
                detail = f"{rejection} at {node.id}"
                logs.append(f"[COND_EVAL] {node.id} from_recognition rejected={detail}")
                return False, detail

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
                source_node = str(recognition.get("source_node", "") or (binding.source_node if binding else node.id))
                target = _make_action_target(
                    node_id=node.id,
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
                        "active_condition_eval_v1": True,
                    },
                )
                action_targets[node.id] = dict(target)
                target_detail = f" target=({target['x']},{target['y']}) space={target['coordinate_space']} anchor={anchor_source}"
            else:
                target_detail = f" target=missing_anchor:{anchor}"
        detail = f"matched={matched} recognition_matched={rec_matched} score={score:.3f} min_score={min_score:.3f}{target_detail}"
        condition_result = _make_condition_result(
            node_id=node.id,
            predicate_type="recognition",
            matched=matched,
            detail=detail,
            score=score,
            source_node=str(recognition.get("source_node", "") or ""),
            source_port=str(recognition.get("source_port", "result") or "result"),
            payload={"min_score": min_score, "require_match": require_match, "active_condition_eval_v1": True},
        )
        data_outputs[node.id] = {
            "result": bool(matched),
            "matched": bool(matched),
            "condition_result": condition_result,
            "recognition_result": dict(recognition),
            "score": score,
        }
        recognition_results[node.id] = dict(recognition)
        if target is not None:
            data_outputs[node.id]["action_target"] = dict(target)
        logs.append(f"[COND_EVAL] {node.id} from_recognition {detail}")
        return True, detail

    if node.op == "condition_score_check":
        recognition = _resolve_bound_value(node, "recognition", data_outputs, recognition_results, input_results)
        if not isinstance(recognition, dict):
            detail = "missing recognition input"
            condition_result = _make_condition_result(node_id=node.id, predicate_type="score_check", matched=False, detail=detail)
            data_outputs[node.id] = {"result": False, "matched": False, "condition_result": condition_result, "score": 0.0}
            logs.append(f"[COND_EVAL] {node.id} score_check {detail}")
            return True, detail
        if real_observation:
            rejection = _recognition_evidence_rejection(recognition)
            if rejection:
                detail = f"{rejection} at {node.id}"
                logs.append(f"[COND_EVAL] {node.id} score_check rejected={detail}")
                return False, detail
        rec_matched, score = _recognition_match_and_score(recognition)
        min_score = _as_float(node.params.get("min_score", 0.85), 0.85)
        require_match = _as_bool(node.params.get("require_match", True))
        matched = (rec_matched or not require_match) and score >= min_score
        detail = f"matched={matched} recognition_matched={rec_matched} score={score:.3f} min_score={min_score:.3f}"
        condition_result = _make_condition_result(
            node_id=node.id,
            predicate_type="score_check",
            matched=matched,
            detail=detail,
            score=score,
            source_node=str(recognition.get("source_node", "") or ""),
            source_port=str(recognition.get("source_port", "result") or "result"),
            payload={"min_score": min_score, "require_match": require_match, "active_condition_eval_v1": True},
        )
        data_outputs[node.id] = {"result": bool(matched), "matched": bool(matched), "condition_result": condition_result, "score": score}
        logs.append(f"[COND_EVAL] {node.id} score_check {detail}")
        return True, detail

    if node.op == "condition_action_target_exists":
        target, error = _resolve_action_target_for_node(node, "target", data_outputs, recognition_results, input_results)
        if real_observation and target is not None:
            rejection = _action_target_evidence_rejection(target)
            if rejection:
                detail = f"{rejection} at {node.id}"
                logs.append(f"[COND_EVAL] {node.id} action_target_exists rejected={detail}")
                return False, detail
        matched = target is not None
        detail = "action_target exists" if matched else error
        condition_result = _make_condition_result(
            node_id=node.id,
            predicate_type="action_target_exists",
            matched=matched,
            detail=detail,
            source_node=str(target.get("source_node", "") if isinstance(target, dict) else ""),
            source_port=str(target.get("source_port", "target") if isinstance(target, dict) else "target"),
            payload={"active_condition_eval_v1": True},
        )
        data_outputs[node.id] = {"result": bool(matched), "matched": bool(matched), "condition_result": condition_result}
        if target is not None:
            action_targets[node.id] = dict(target)
            data_outputs[node.id]["action_target"] = dict(target)
        logs.append(f"[COND_EVAL] {node.id} action_target_exists {detail}")
        return True, detail

    if node.op in {"logic_bool_and", "logic_bool_or", "logic_bool_not"}:
        if node.op == "logic_bool_not":
            value = _resolve_bound_value(node, "value", data_outputs, recognition_results, input_results)
            if value is None:
                value = node.params.get("default_value", False)
            result = not _as_bool(value)
            detail = f"not {bool(_as_bool(value))} -> {result}"
        else:
            a = _resolve_bound_value(node, "a", data_outputs, recognition_results, input_results)
            b = _resolve_bound_value(node, "b", data_outputs, recognition_results, input_results)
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
        data_outputs[node.id] = {"result": bool(result), "matched": bool(result)}
        logs.append(f"[COND_EVAL] {node.id} {node.op} {detail}")
        return True, detail

    if node.op == "target_point":
        target = _make_action_target(
            node_id=node.id,
            x=node.params.get("x", 0),
            y=node.params.get("y", 0),
            coordinate_space=str(node.params.get("coordinate_space", "screen")),
            source_kind="manual_point",
            source_node=node.id,
            metadata={"source_label": str(node.params.get("source_label", "manual_point")), "active_condition_eval_v1": True},
        )
        action_targets[node.id] = dict(target)
        data_outputs[node.id] = {"target": dict(target), "result": dict(target), "x": target["x"], "y": target["y"]}
        detail = f"target=({target['x']},{target['y']}) space={target['coordinate_space']}"
        logs.append(f"[COND_EVAL] {node.id} target_point {detail}")
        return True, detail

    detail = f"unsupported predicate dependency op={node.op}"
    logs.append(f"[COND_EVAL] {node.id} {detail}")
    return False, detail


def _active_condition_prepare_node(
    source_node_id: str,
    plan: RuntimePlan,
    *,
    data_outputs: dict[str, dict[str, Any]],
    recognition_results: dict[str, dict[str, Any]],
    input_results: dict[str, dict[str, Any]],
    action_targets: dict[str, dict[str, Any]],
    variable_store: dict[str, Any],
    logs: list[str],
    self_check: bool,
    real_observation: bool = False,
    probe_executor: ProbeExecutor | None,
    stack: list[str] | None = None,
) -> tuple[bool, str]:
    nodes = plan.node_map()
    if source_node_id in data_outputs or source_node_id in recognition_results or source_node_id in action_targets:
        return True, "already_ready"
    node = nodes.get(source_node_id)
    if node is None:
        return False, f"source node not found: {source_node_id}"
    if not node.enabled:
        return False, f"source node disabled: {source_node_id}"
    stack = list(stack or [])
    if source_node_id in stack:
        return False, "cycle in condition predicate graph: " + " -> ".join(stack + [source_node_id])
    stack.append(source_node_id)

    for raw_binding in list(node.input_bindings.values()):
        for binding in _iter_input_bindings(raw_binding):
            if binding.source_node in nodes:
                ok, detail = _active_condition_prepare_node(
                    binding.source_node,
                    plan,
                    data_outputs=data_outputs,
                    recognition_results=recognition_results,
                    input_results=input_results,
                    action_targets=action_targets,
                    variable_store=variable_store,
                    logs=logs,
                    self_check=self_check,
                    real_observation=real_observation,
                    probe_executor=probe_executor,
                    stack=stack,
                )
                # Probe non-hit is stored as a normal false value.  Only graph/config
                # preparation errors or fatal real-observation contract violations stop
                # this dependency.
                if not ok:
                    logs.append(f"[COND_EVAL] {source_node_id} upstream {binding.source_node} not ready: {detail}")
                    if _is_fatal_real_obs_error(detail):
                        return False, detail

    return _active_condition_execute_node(
        node,
        plan,
        data_outputs=data_outputs,
        recognition_results=recognition_results,
        input_results=input_results,
        action_targets=action_targets,
        variable_store=variable_store,
        logs=logs,
        self_check=self_check,
        real_observation=real_observation,
        probe_executor=probe_executor,
    )


def _condition_group_case_bound_context(
    node: RuntimeNode,
    port: str,
    *,
    data_outputs: dict[str, dict[str, Any]],
    recognition_results: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
    bindings = _binding_list_for_port(node, port)
    if not bindings:
        return None, None, ""
    binding = bindings[0]
    source_payload = data_outputs.get(binding.source_node, {})
    recognition = None
    target = None
    if isinstance(source_payload, dict):
        if isinstance(source_payload.get("recognition_result"), dict):
            recognition = dict(source_payload.get("recognition_result"))
        elif binding.source_node in recognition_results:
            recognition = dict(recognition_results[binding.source_node])
        if isinstance(source_payload.get("action_target"), dict):
            target = dict(source_payload.get("action_target"))
        elif isinstance(source_payload.get("target"), dict) and source_payload.get("target", {}).get("schema_version") == "action_target_v1":
            target = dict(source_payload.get("target"))
    elif binding.source_node in recognition_results:
        recognition = dict(recognition_results[binding.source_node])
    return recognition, target, f"{binding.source_node}.{binding.source_port}"


_ALLOWED_EXPR_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.BinOp,
    ast.UnaryOp,
    ast.Compare,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.And,
    ast.Or,
    ast.Not,
    ast.USub,
    ast.UAdd,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
    ast.Eq,
    ast.NotEq,
    ast.Gt,
    ast.GtE,
    ast.Lt,
    ast.LtE,
)


def _make_condition_result(
    *,
    node_id: str,
    predicate_type: str,
    matched: bool,
    detail: str = "",
    score: float | None = None,
    source_node: str = "",
    source_port: str = "",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = {
        "schema_version": "condition_result_v1",
        "ok": True,
        "matched": bool(matched),
        "predicate_type": predicate_type,
        "node_id": node_id,
        "source_node": source_node,
        "source_port": source_port,
        "detail": detail,
        "strict_port_contract_v1": True,
        "condition_predicate_adapter_v1": True,
    }
    if score is not None:
        result["score"] = float(score)
    if isinstance(payload, dict) and payload:
        result["payload"] = dict(payload)
    return result


def _recognition_match_and_score(recognition: dict[str, Any]) -> tuple[bool, float]:
    matched = _as_bool(recognition.get("matched", recognition.get("hit", recognition.get("ok", False))))
    score = _as_float(recognition.get("score", 0.0), 0.0)
    return matched, score

def _safe_eval_expression(expression: str, variables: dict[str, Any]) -> Any:
    tree = ast.parse(expression, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_EXPR_NODES):
            raise ValueError(f"unsupported expression syntax: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError("dunder names are not allowed")
    safe_globals = {"__builtins__": {}}
    safe_locals = dict(variables)
    return eval(compile(tree, "<logic.expression>", "eval"), safe_globals, safe_locals)


def _coerce_compare_value(value: Any, value_type: str) -> Any:
    if value_type == "number":
        try:
            return float(value)
        except Exception:
            return 0.0
    if value_type == "bool":
        return _as_bool(value)
    return str(value)


def _compare_values(left: Any, op: str, right: Any, value_type: str) -> bool:
    left_value = _coerce_compare_value(left, value_type)
    right_value = _coerce_compare_value(right, value_type)
    if op == "==":
        return left_value == right_value
    if op == "!=":
        return left_value != right_value
    if op == ">":
        return left_value > right_value
    if op == ">=":
        return left_value >= right_value
    if op == "<":
        return left_value < right_value
    if op == "<=":
        return left_value <= right_value
    if op == "contains":
        return str(right_value) in str(left_value)
    return False


def _resolve_dotted_mapping_path(value: Any, path: str) -> tuple[bool, Any]:
    current = value
    for part in [item for item in str(path or "").split(".") if item]:
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _compare_scene_value(actual: Any, operator: str, expected: Any) -> bool:
    if operator == "within_radius_2d":
        from automation_studio.learned_capability_semantic_contract import euclidean_within_radius_2d
        return euclidean_within_radius_2d(actual, expected)
    if isinstance(expected, bool):
        return _compare_values(actual, operator, expected, "bool")
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return _compare_values(actual, operator, expected, "number")
    return _compare_values(actual, operator, expected, "string")


def _condition_group_case_order(node: RuntimeNode) -> list[int]:
    cases = list(range(1, 6))
    mode = str(node.params.get("evaluation_mode", "priority") or "priority")
    if mode == "order":
        return cases
    return sorted(cases, key=lambda i: (-explicit_int_value(node.params.get(f"case_{i}_priority"), 0), i))


def _condition_group_has_external_case_bool(node: RuntimeNode) -> bool:
    """Return True when any Case N bool input is wired from a predicate graph.

    V4.15.9.5 safety rule: once a ConditionGroup consumes explicit case_N_bool
    inputs, unbound bool/expression cases must not silently fall back to their
    saved params.  This prevents old/new projects whose Case 1 still contains
    expression=True from short-circuiting the external predicate chain.
    """
    return any(_binding_list_for_port(node, f"case_{i}_bool") for i in range(1, 6))


def _condition_group_external_case_ports(node: RuntimeNode) -> list[str]:
    return [f"case_{i}_bool" for i in range(1, 6) if _binding_list_for_port(node, f"case_{i}_bool")]


def _condition_group_binding_summary(node: RuntimeNode, plan: RuntimePlan | None = None) -> list[dict[str, Any]]:
    """Return a UI/report friendly snapshot of ConditionGroup case_N_bool wiring.

    This is intentionally read-only diagnostics.  It does not affect routing; it
    lets the RuntimePlan preview, Run Summary, and Debug Surface explain whether
    a case was driven by an external predicate graph or by local params.
    """
    rows: list[dict[str, Any]] = []
    for case_index in range(1, 6):
        prefix = f"case_{case_index}"
        port = f"{prefix}_bool"
        bindings = _binding_list_for_port(node, port)
        source_refs: list[str] = []
        binding_items: list[dict[str, Any]] = []
        for binding in bindings:
            ref = f"{binding.source_node}.{binding.source_port}" if binding.source_port else binding.source_node
            source_refs.append(ref)
            binding_items.append({
                "source_node": binding.source_node,
                "source_port": binding.source_port,
                "source_type": binding.source_type,
                "resource_id": binding.resource_id,
                "edge_id": binding.edge_id,
                "source_ref": ref,
            })
        exec_connected = False
        none_connected = False
        if plan is not None:
            exec_connected = bool(plan.outgoing_exec_edges(node.id, prefix))
            none_connected = bool(plan.outgoing_exec_edges(node.id, "none_matched"))
        rows.append({
            "case": prefix,
            "index": case_index,
            "name": str(node.params.get(f"{prefix}_name", prefix) or prefix),
            "type": str(node.params.get(f"{prefix}_type", "bool") or "bool"),
            "enabled": _as_bool(node.params.get(f"{prefix}_enabled", False)),
            "priority": int(float(node.params.get(f"{prefix}_priority", 0) or 0)),
            "port": port,
            "connected": bool(bindings),
            "source_refs": source_refs,
            "bindings": binding_items,
            "exec_port_connected": exec_connected,
            "none_matched_connected": none_connected,
            "diagnostic_source": "runtime_plan.input_bindings",
        })
    return rows


def _condition_group_inline_probe(node: RuntimeNode, case_index: int, op: str, plan: RuntimePlan | None) -> tuple[bool, str, dict[str, Any]]:
    prefix = f"case_{case_index}"
    params = {
        "threshold": explicit_float_value(node.params.get(f"{prefix}_min_score"), 0.85),
        "mock_hit": _as_bool(node.params.get(f"{prefix}_mock_hit", False)),
        "mock_score": explicit_float_value(node.params.get(f"{prefix}_mock_score"), 0.0),
        "mock_x": int(node.params.get(f"{prefix}_mock_x", 0) or 0),
        "mock_y": int(node.params.get(f"{prefix}_mock_y", 0) or 0),
        "mock_width": int(node.params.get(f"{prefix}_mock_width", 0) or 0),
        "mock_height": int(node.params.get(f"{prefix}_mock_height", 0) or 0),
        "coordinate_space": str(node.params.get(f"{prefix}_coordinate_space", "screen") or "screen"),
    }
    synthetic = RuntimeNode(
        id=f"{node.id}.{prefix}",
        op=op,
        task_type="probe",
        params=params,
        source_node=node.source_node,
        spec=node.spec,
        enabled=True,
        input_bindings={},
    )
    hit, detail, recognition = _mock_probe(synthetic, plan)
    recognition["source_node"] = node.id
    recognition["source_port"] = "recognition_result"
    recognition["condition_group_case"] = prefix
    metadata = recognition.setdefault("metadata", {})
    if isinstance(metadata, dict):
        metadata.update({
            "condition_group_v2": True,
            "condition_group_node": node.id,
            "condition_group_case": prefix,
            "inline_condition_op": op,
        })
    return hit, detail, recognition


def _wait_any_condition_has_bool_binding(node: RuntimeNode, condition_index: int) -> bool:
    return bool(_binding_list_for_port(node, f"condition_{condition_index}_bool"))


def _wait_any_condition_is_active(node: RuntimeNode, condition_index: int) -> bool:
    # A connected external predicate graph is an explicit user intent.
    # Do not require the separate *_enabled checkbox for data-bound conditions,
    # otherwise freshly added WaitAny nodes silently skip connected conditions.
    return _as_bool(node.params.get(f"condition_{condition_index}_enabled", False)) or _wait_any_condition_has_bool_binding(node, condition_index)


def _bound_context_real_observation_rejection(
    recognition: dict[str, Any] | None,
    target: dict[str, Any] | None,
) -> str:
    if isinstance(recognition, dict):
        rec_rejection = _recognition_evidence_rejection(recognition)
        if rec_rejection:
            return rec_rejection
    if isinstance(target, dict):
        target_rejection = _action_target_evidence_rejection(target)
        if target_rejection:
            return target_rejection
    return ""


def _wait_any_condition_order(node: RuntimeNode) -> list[int]:
    indices = [i for i in range(1, 6) if _wait_any_condition_is_active(node, i)]
    mode = str(node.params.get("evaluation_mode", "priority") or "priority")
    if mode == "priority":
        indices.sort(key=lambda i: (-explicit_int_value(node.params.get(f"condition_{i}_priority"), 0), i))
    return indices


def _wait_any_has_external_condition_bool(node: RuntimeNode) -> bool:
    for i in range(1, 6):
        if _binding_list_for_port(node, f"condition_{i}_bool"):
            return True
    return False


def _wait_any_external_condition_ports(node: RuntimeNode) -> list[str]:
    return [f"condition_{i}_bool" for i in range(1, 6) if _binding_list_for_port(node, f"condition_{i}_bool")]


def _wait_any_binding_summary(node: RuntimeNode, plan: RuntimePlan | None = None) -> list[dict[str, Any]]:
    summary: list[dict[str, Any]] = []
    for i in range(1, 6):
        port = f"condition_{i}_bool"
        bindings = _binding_list_for_port(node, port)
        configured_enabled = _as_bool(node.params.get(f"condition_{i}_enabled", False))
        active_by_binding = bool(bindings) and not configured_enabled
        if not bindings:
            summary.append({
                "schema_version": "wait_any_condition_binding_v1",
                "port": port,
                "index": i,
                "enabled": configured_enabled,
                "configured_enabled": configured_enabled,
                "active": configured_enabled,
                "active_by_binding": False,
                "name": str(node.params.get(f"condition_{i}_name", f"condition_{i}") or f"condition_{i}"),
                "connected": False,
            })
            continue
        binding = bindings[0]
        row: dict[str, Any] = {
            "schema_version": "wait_any_condition_binding_v1",
            "port": port,
            "index": i,
            "enabled": True,
            "configured_enabled": configured_enabled,
            "active": True,
            "active_by_binding": active_by_binding,
            "name": str(node.params.get(f"condition_{i}_name", f"condition_{i}") or f"condition_{i}"),
            "connected": True,
            "source_node": binding.source_node,
            "source_port": binding.source_port,
            "source_type": binding.source_type,
            "edge_id": binding.edge_id,
        }
        if plan is not None and binding.source_node in plan.node_map():
            src = plan.node_map()[binding.source_node]
            row["source_op"] = src.op
            row["source_spec"] = src.spec
        summary.append(row)
    return summary


def _collect_condition_dependency_nodes(source_node_id: str, plan: RuntimePlan, *, stack: list[str] | None = None) -> set[str]:
    nodes = plan.node_map()
    if source_node_id not in nodes:
        return set()
    stack = list(stack or [])
    if source_node_id in stack:
        return {source_node_id}
    stack.append(source_node_id)
    out = {source_node_id}
    node = nodes[source_node_id]
    for raw_binding in list(node.input_bindings.values()):
        for binding in _iter_input_bindings(raw_binding):
            if binding.source_node in nodes:
                out.update(_collect_condition_dependency_nodes(binding.source_node, plan, stack=stack))
    return out


def _wait_any_dependency_nodes(node: RuntimeNode, plan: RuntimePlan) -> set[str]:
    deps: set[str] = set()
    for port in _wait_any_external_condition_ports(node):
        for binding in _binding_list_for_port(node, port):
            deps.update(_collect_condition_dependency_nodes(binding.source_node, plan))
    return deps


def _clear_wait_any_dependency_outputs(
    node_ids: set[str],
    *,
    data_outputs: dict[str, dict[str, Any]],
    recognition_results: dict[str, dict[str, Any]],
    action_targets: dict[str, dict[str, Any]],
) -> None:
    for node_id in node_ids:
        data_outputs.pop(node_id, None)
        recognition_results.pop(node_id, None)
        action_targets.pop(node_id, None)


def _evaluate_wait_any_condition(
    node: RuntimeNode,
    condition_index: int,
    *,
    plan: RuntimePlan,
    data_outputs: dict[str, dict[str, Any]],
    recognition_results: dict[str, dict[str, Any]],
    input_results: dict[str, dict[str, Any]],
    action_targets: dict[str, dict[str, Any]],
    variable_store: dict[str, Any],
    logs: list[str],
    self_check: bool,
    real_observation: bool = False,
    probe_executor: ProbeExecutor | None,
    attempt: int = 1,
) -> dict[str, Any]:
    prefix = f"condition_{condition_index}"
    port = f"{prefix}_bool"
    name = str(node.params.get(f"{prefix}_name", prefix) or prefix)
    kind = str(node.params.get(f"{prefix}_type", "bool") or "bool")
    priority = explicit_int_value(node.params.get(f"{prefix}_priority"), 0)
    configured_enabled = _as_bool(node.params.get(f"{prefix}_enabled", False))
    bool_bindings = _binding_list_for_port(node, port)
    enabled = configured_enabled or bool(bool_bindings)
    active_by_binding = bool(bool_bindings) and not configured_enabled
    detail = "disabled"
    matched = False
    score: float | None = None
    recognition: dict[str, Any] | None = None
    target: dict[str, Any] | None = None
    error = ""
    source = "params"
    ready = True

    if not enabled:
        return {"condition": prefix, "case": prefix, "index": condition_index, "name": name, "type": kind, "priority": priority, "enabled": False, "configured_enabled": configured_enabled, "active_by_binding": False, "matched": False, "detail": detail, "source": "disabled", "ready": False, "attempt": attempt}

    strict_external_condition_bool = _wait_any_has_external_condition_bool(node)
    if bool_bindings:
        binding = bool_bindings[0]
        source = "predicate_graph"
        ready, prep_detail = _active_condition_prepare_node(
            binding.source_node,
            plan,
            data_outputs=data_outputs,
            recognition_results=recognition_results,
            input_results=input_results,
            action_targets=action_targets,
            variable_store=variable_store,
            logs=logs,
            self_check=self_check,
            real_observation=real_observation,
            probe_executor=probe_executor,
        )
        if not ready and _is_fatal_real_obs_error(prep_detail):
            error = prep_detail
            detail = prep_detail
            return {
                "condition": prefix,
                "case": prefix,
                "index": condition_index,
                "name": name,
                "type": kind,
                "priority": priority,
                "enabled": True,
                "configured_enabled": configured_enabled,
                "active_by_binding": active_by_binding,
                "matched": False,
                "score": score,
                "detail": detail,
                "error": error,
                "recognition": None,
                "target": None,
                "source": source,
                "source_ref": binding.source_node,
                "ready": False,
                "attempt": attempt,
                "active_wait_any_eval_v1": True,
                "strict_external_condition_bool_v1": True,
            }
        value = _resolve_bound_value(node, port, data_outputs, recognition_results, input_results)
        recognition, target, source_ref = _condition_group_case_bound_context(node, port, data_outputs=data_outputs, recognition_results=recognition_results)
        if real_observation:
            bound_rejection = _bound_context_real_observation_rejection(recognition, target)
            if bound_rejection:
                error = f"{bound_rejection} at {node.id}.{prefix}"
                return {
                    "condition": prefix,
                    "case": prefix,
                    "index": condition_index,
                    "name": name,
                    "type": kind,
                    "priority": priority,
                    "enabled": True,
                    "configured_enabled": configured_enabled,
                    "active_by_binding": active_by_binding,
                    "matched": False,
                    "score": score,
                    "detail": error,
                    "error": error,
                    "recognition": recognition,
                    "target": target,
                    "source": source,
                    "source_ref": source_ref or binding.source_node,
                    "ready": False,
                    "attempt": attempt,
                    "active_wait_any_eval_v1": True,
                    "strict_external_condition_bool_v1": True,
                }
        if value is None:
            matched = False
            ready = False
            detail = f"external_bool_input_not_ready source={source_ref or binding.source_node} prep={prep_detail}"
            if active_by_binding:
                detail += " active_by_binding=True"
            logs.append(f"[WAIT_ANY_WARN] {node.id} {prefix} external bool input not ready; no params fallback source={source_ref or binding.source_node}")
        else:
            matched = _as_bool(value)
            detail = f"external_bool={matched} source={source_ref or binding.source_node} prep={prep_detail}"
            if active_by_binding:
                detail += " active_by_binding=True"
        if isinstance(value, dict) and value.get("schema_version") == "condition_result_v1":
            matched = _as_bool(value.get("matched", False))
            score = _as_float(value.get("score", value.get("matched_score", 1.0)), 1.0)
            detail = f"external_condition_result matched={matched} source={source_ref or binding.source_node} prep={prep_detail}"
            if active_by_binding:
                detail += " active_by_binding=True"
        return {
            "condition": prefix,
            "case": prefix,
            "index": condition_index,
            "name": name,
            "type": kind,
            "priority": priority,
            "enabled": True,
            "configured_enabled": configured_enabled,
            "active_by_binding": active_by_binding,
            "matched": bool(matched),
            "score": score,
            "detail": detail,
            "error": error if ready else "WAIT_ANY_INPUT_NOT_READY",
            "recognition": recognition,
            "target": target,
            "source": source,
            "source_ref": source_ref or binding.source_node,
            "ready": bool(ready and value is not None),
            "attempt": attempt,
            "active_wait_any_eval_v1": True,
            "strict_external_condition_bool_v1": True,
        }

    if strict_external_condition_bool and kind in {"bool", "expression"}:
        source = "unbound_external_bool"
        connected_ports = ",".join(_wait_any_external_condition_ports(node)) or "-"
        detail = f"{port} unbound; skipped because wait_any has external condition bool bindings ({connected_ports}); no params fallback"
        logs.append(f"[WAIT_ANY_WARN] {node.id} {prefix} bool input unbound under external predicate mode; skipped params fallback")
        return {
            "condition": prefix,
            "case": prefix,
            "index": condition_index,
            "name": name,
            "type": kind,
            "priority": priority,
            "enabled": True,
            "matched": False,
            "score": score,
            "detail": detail,
            "error": "WAIT_ANY_BOOL_UNBOUND_STRICT",
            "recognition": recognition,
            "target": target,
            "source": source,
            "source_ref": "",
            "ready": False,
            "attempt": attempt,
            "active_wait_any_eval_v1": True,
            "strict_external_condition_bool_v1": True,
        }

    try:
        if kind == "bool":
            value = _resolve_bound_value(node, port, data_outputs, recognition_results, input_results)
            if value is None:
                value = node.params.get(f"{prefix}_bool", False)
            matched = _as_bool(value)
            detail = f"bool={matched}"
        elif kind == "expression":
            expression = str(node.params.get(f"{prefix}_expression", "False") or "False")
            value = _safe_eval_expression(expression, variable_store)
            matched = _as_bool(value)
            detail = f"expression={expression!r} value={value!r}"
        elif kind == "recognition_result":
            value = _resolve_bound_value(node, "recognition", data_outputs, recognition_results, input_results)
            if isinstance(value, dict):
                recognition = dict(value)
                rejection = _recognition_evidence_rejection(recognition) if real_observation else ""
                if rejection:
                    error = f"{rejection} at {node.id}.{prefix}"
                    detail = error
                    matched = False
                    ready = False
                else:
                    rec_matched, score = _recognition_match_and_score(recognition)
                    min_score = _as_float(node.params.get(f"{prefix}_min_score", 0.85), 0.85)
                    matched = rec_matched and score >= min_score
                    detail = f"recognition matched={rec_matched} score={score:.3f} min_score={min_score:.3f}"
            else:
                detail = "missing recognition input"
        elif kind == "action_target_exists":
            target, target_error = _resolve_action_target_for_node(node, "target", data_outputs, recognition_results, input_results)
            if real_observation and target is not None:
                rejection = _action_target_evidence_rejection(target)
                if rejection:
                    error = f"{rejection} at {node.id}.{prefix}"
                    detail = error
                    matched = False
                    ready = False
                    target = None
                else:
                    matched = True
                    detail = "action_target exists"
            else:
                matched = target is not None
                detail = "action_target exists" if matched else target_error
        else:
            error = f"unsupported wait_any condition type: {kind}"
            detail = error
    except Exception as exc:
        error = str(exc)
        detail = f"error={exc}"
        matched = False

    return {
        "condition": prefix,
        "case": prefix,
        "index": condition_index,
        "name": name,
        "type": kind,
        "priority": priority,
        "enabled": True,
        "matched": bool(matched),
        "score": score,
        "detail": detail,
        "error": error,
        "recognition": recognition,
        "target": target,
        "source": source,
        "ready": ready,
        "attempt": attempt,
        "active_wait_any_eval_v1": True,
    }

def _evaluate_condition_group_case(
    node: RuntimeNode,
    case_index: int,
    *,
    plan: RuntimePlan,
    data_outputs: dict[str, dict[str, Any]],
    recognition_results: dict[str, dict[str, Any]],
    input_results: dict[str, dict[str, Any]],
    action_targets: dict[str, dict[str, Any]],
    variable_store: dict[str, Any],
    logs: list[str],
    self_check: bool,
    real_observation: bool = False,
    probe_executor: ProbeExecutor | None,
) -> dict[str, Any]:
    prefix = f"case_{case_index}"
    name = str(node.params.get(f"{prefix}_name", prefix) or prefix)
    kind = str(node.params.get(f"{prefix}_type", "bool") or "bool")
    priority = explicit_int_value(node.params.get(f"{prefix}_priority"), 0)
    enabled = _as_bool(node.params.get(f"{prefix}_enabled", False))
    detail = "disabled"
    matched = False
    score: float | None = None
    recognition: dict[str, Any] | None = None
    target: dict[str, Any] | None = None
    error = ""
    source = "params"
    ready = True

    if not enabled:
        return {"case": prefix, "index": case_index, "name": name, "type": kind, "priority": priority, "enabled": False, "matched": False, "detail": detail, "source": "disabled", "ready": False}

    bool_bindings = _binding_list_for_port(node, f"{prefix}_bool")
    strict_external_case_bool = _condition_group_has_external_case_bool(node)
    if bool_bindings:
        binding = bool_bindings[0]
        source = "predicate_graph"
        ready, prep_detail = _active_condition_prepare_node(
            binding.source_node,
            plan,
            data_outputs=data_outputs,
            recognition_results=recognition_results,
            input_results=input_results,
            action_targets=action_targets,
            variable_store=variable_store,
            logs=logs,
            self_check=self_check,
            real_observation=real_observation,
            probe_executor=probe_executor,
        )
        if not ready and _is_fatal_real_obs_error(prep_detail):
            error = prep_detail
            detail = prep_detail
            return {
                "case": prefix,
                "index": case_index,
                "name": name,
                "type": kind,
                "priority": priority,
                "enabled": True,
                "matched": False,
                "score": score,
                "detail": detail,
                "error": error,
                "recognition": None,
                "target": None,
                "source": source,
                "source_ref": binding.source_node,
                "ready": False,
                "active_condition_group_eval_v1": True,
                "strict_external_case_bool_v1": True,
            }
        value = _resolve_bound_value(node, f"{prefix}_bool", data_outputs, recognition_results, input_results)
        recognition, target, source_ref = _condition_group_case_bound_context(node, f"{prefix}_bool", data_outputs=data_outputs, recognition_results=recognition_results)
        if real_observation:
            bound_rejection = _bound_context_real_observation_rejection(recognition, target)
            if bound_rejection:
                error = f"{bound_rejection} at {node.id}.{prefix}"
                return {
                    "case": prefix,
                    "index": case_index,
                    "name": name,
                    "type": kind,
                    "priority": priority,
                    "enabled": True,
                    "matched": False,
                    "score": score,
                    "detail": error,
                    "error": error,
                    "recognition": recognition,
                    "target": target,
                    "source": source,
                    "source_ref": source_ref or binding.source_node,
                    "ready": False,
                    "active_condition_group_eval_v1": True,
                    "strict_external_case_bool_v1": True,
                }
        if value is None:
            matched = False
            ready = False
            detail = f"external_bool_input_not_ready source={source_ref or binding.source_node} prep={prep_detail}"
            logs.append(f"[COND_WARN] {node.id} {prefix} external bool input not ready; no params fallback source={source_ref or binding.source_node}")
        else:
            matched = _as_bool(value)
            detail = f"external_bool={matched} source={source_ref or binding.source_node} prep={prep_detail}"
        if isinstance(value, dict) and value.get("schema_version") == "condition_result_v1":
            matched = _as_bool(value.get("matched", False))
            score = _as_float(value.get("score", value.get("matched_score", 1.0)), 1.0)
            detail = f"external_condition_result matched={matched} source={source_ref or binding.source_node} prep={prep_detail}"
        return {
            "case": prefix,
            "index": case_index,
            "name": name,
            "type": kind,
            "priority": priority,
            "enabled": True,
            "matched": bool(matched),
            "score": score,
            "detail": detail,
            "error": error if ready else "CASE_INPUT_NOT_READY",
            "recognition": recognition,
            "target": target,
            "source": source,
            "source_ref": source_ref or binding.source_node,
            "ready": bool(ready and value is not None),
            "active_condition_group_eval_v1": True,
            "strict_external_case_bool_v1": True,
        }

    if strict_external_case_bool and kind in {"bool", "expression"}:
        source = "unbound_external_bool"
        connected_ports = ",".join(_condition_group_external_case_ports(node)) or "-"
        detail = f"{prefix}_bool unbound; skipped because condition_group has external case bool bindings ({connected_ports}); no params fallback"
        logs.append(f"[COND_WARN] {node.id} {prefix} bool input unbound under external predicate mode; skipped params fallback")
        return {
            "case": prefix,
            "index": case_index,
            "name": name,
            "type": kind,
            "priority": priority,
            "enabled": True,
            "matched": False,
            "score": score,
            "detail": detail,
            "error": "CASE_BOOL_UNBOUND_STRICT",
            "recognition": recognition,
            "target": target,
            "source": source,
            "source_ref": "",
            "ready": False,
            "active_condition_group_eval_v1": True,
            "strict_external_case_bool_v1": True,
        }

    try:
        if kind == "bool":
            value = _resolve_bound_value(node, f"{prefix}_bool", data_outputs, recognition_results, input_results)
            if value is None:
                value = node.params.get(f"{prefix}_bool", False)
            matched = _as_bool(value)
            detail = f"bool={matched}"

        elif kind == "expression":
            expression = str(node.params.get(f"{prefix}_expression", "False") or "False")
            value = _safe_eval_expression(expression, variable_store)
            matched = _as_bool(value)
            detail = f"expression={expression!r} value={value!r}"

        elif kind == "recognition_result":
            value = _resolve_bound_value(node, "recognition", data_outputs, recognition_results, input_results)
            if isinstance(value, dict):
                recognition = dict(value)
                rejection = _recognition_evidence_rejection(recognition) if real_observation else ""
                if rejection:
                    error = f"{rejection} at {node.id}.{prefix}"
                    detail = error
                    matched = False
                    ready = False
                else:
                    rec_matched = _as_bool(recognition.get("matched", recognition.get("hit", recognition.get("ok", False))))
                    score = _as_float(recognition.get("score", 0.0))
                    min_score = _as_float(node.params.get(f"{prefix}_min_score", 0.85), 0.85)
                    matched = rec_matched and score >= min_score
                    detail = f"recognition matched={rec_matched} score={score:.3f} min_score={min_score:.3f}"
            else:
                detail = "missing recognition input"

        elif kind in {"template_match", "color_match"}:
            if real_observation:
                error = f"CONDITION_GROUP_INLINE_MOCK_FORBIDDEN_IN_REAL_OBSERVATION: {prefix} type={kind}"
                detail = error
                matched = False
                ready = False
            else:
                probe_op = "template_match" if kind == "template_match" else "color_match"
                hit, probe_detail, recognition = _condition_group_inline_probe(node, case_index, probe_op, plan)
                score = _as_float(recognition.get("score", 0.0)) if isinstance(recognition, dict) else 0.0
                min_score = _as_float(node.params.get(f"{prefix}_min_score", 0.85), 0.85)
                matched = bool(hit and score >= min_score)
                detail = f"inline_{probe_op} {probe_detail} min_score={min_score:.3f}"

        elif kind == "action_target_exists":
            target, target_error = _resolve_action_target_for_node(node, "target", data_outputs, recognition_results, input_results)
            if real_observation and target is not None:
                rejection = _action_target_evidence_rejection(target)
                if rejection:
                    error = f"{rejection} at {node.id}.{prefix}"
                    detail = error
                    matched = False
                    ready = False
                    target = None
                else:
                    matched = True
                    detail = "action_target exists"
            else:
                matched = target is not None
                detail = "action_target exists" if matched else target_error

        else:
            error = f"unsupported case type: {kind}"
            detail = error
    except Exception as exc:
        error = str(exc)
        detail = f"error={exc}"
        matched = False

    return {
        "case": prefix,
        "index": case_index,
        "name": name,
        "type": kind,
        "priority": priority,
        "enabled": True,
        "matched": bool(matched),
        "score": score,
        "detail": detail,
        "error": error,
        "recognition": recognition,
        "target": target,
        "source": source,
        "ready": ready,
        "active_condition_group_eval_v1": True,
    }


def wait_any(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    condition_bindings = _wait_any_binding_summary(node, ctx.plan)
    condition_order = _wait_any_condition_order(node)
    dependency_nodes = _wait_any_dependency_nodes(node, ctx.plan)
    timeout_ms = max(0, int(float(node.params.get("timeout_ms", 0) or 0)))
    interval_ms = max(0, int(float(node.params.get("interval_ms", 0) or 0)))
    configured_max_attempts = max(0, int(float(node.params.get("max_attempts", 0) or 0)))
    if configured_max_attempts > 0:
        max_attempts_local = configured_max_attempts
    elif timeout_ms > 0 and interval_ms > 0 and not (ctx.self_check or ctx.skip_wait):
        max_attempts_local = min(1000, max(1, int(timeout_ms / max(interval_ms, 1)) + 1))
    else:
        max_attempts_local = 1

    attempts = 0
    evaluated: list[dict[str, Any]] = []
    selected: dict[str, Any] | None = None
    started = time.monotonic()
    deadline = started + (timeout_ms / 1000.0)

    while True:
        interrupt_result = ctx.control_interrupt_result(ctx.current, "wait_any_before_attempt")
        if interrupt_result is not None:
            return interrupt_result
        attempts += 1
        ctx.control.tick(node_id=ctx.current, detail=f"wait_any_attempt_{attempts}")
        if dependency_nodes:
            _clear_wait_any_dependency_outputs(
                dependency_nodes,
                data_outputs=ctx.data_outputs,
                recognition_results=ctx.recognition_results,
                action_targets=ctx.action_targets,
            )
        round_items: list[dict[str, Any]] = []
        for condition_index in condition_order:
            item = _evaluate_wait_any_condition(
                node,
                condition_index,
                plan=ctx.plan,
                data_outputs=ctx.data_outputs,
                recognition_results=ctx.recognition_results,
                input_results=ctx.input_results,
                action_targets=ctx.action_targets,
                variable_store=ctx.variable_store,
                logs=ctx.logs,
                self_check=ctx.self_check,
                real_observation=ctx.real_observation,
                probe_executor=ctx.probe_with_health if ctx.probe_executor is not None else None,
                attempt=attempts,
            )
            if _is_fatal_real_obs_error(item.get("error", "")):
                return _Stop(False, str(item["error"]),
                )

            public_item = {k: v for k, v in item.items() if k not in {"recognition", "target"}}
            evaluated.append(public_item)
            round_items.append(public_item)
            ctx.logs.append(
                f"[WAIT_ANY_EVAL] {ctx.current} attempt={attempts} {item.get('condition')} "
                f"matched={item.get('matched')} source={item.get('source')} ready={item.get('ready')} detail={item.get('detail', '')}"
            )
            if item.get("matched") and selected is None:
                selected = item
                break
        if selected is not None:
            break
        if attempts >= max_attempts_local:
            break
        if ctx.self_check or ctx.skip_wait or timeout_ms <= 0 or interval_ms <= 0:
            break
        now = time.monotonic()
        if now >= deadline:
            break
        sleep_for = min(interval_ms / 1000.0, max(0.0, deadline - now))
        if sleep_for <= 0.0:
            break
        interrupt = ctx.control.sleep(sleep_for, node_id=ctx.current, detail="wait_any_poll")
        if interrupt:
            detail = f"run_control {interrupt} during wait_any polling"
            ctx.logs.append(f"[RUN_CONTROL] {ctx.current} {detail} run_id={ctx.control.run_id}")
            ctx.trace.append(RuntimeTraceEvent(ctx.current, "run_control", interrupt, detail))
            return _Stop(False, detail)

    elapsed_ms = int(round((time.monotonic() - started) * 1000))
    connected_ports = ",".join(row.get("port", "") for row in condition_bindings if row.get("connected")) or "-"
    if selected is None:
        outcome = "timeout"
        matched_index = 0
        matched_name = ""
        matched_score = 0.0
        condition_result = {
            "schema_version": "condition_result_v1",
            "ok": True,
            "matched": False,
            "matched_index": 0,
            "matched_condition": "",
            "matched_name": "",
            "matched_score": 0.0,
            "evaluated_conditions": evaluated,
            "condition_bindings": condition_bindings,
            "route": "timeout",
            "attempts": attempts,
            "elapsed_ms": elapsed_ms,
            "timeout_ms": timeout_ms,
            "interval_ms": interval_ms,
            "strict_port_contract_v1": True,
            "wait_any_debug_surface_v1": True,
        }
        ctx.data_outputs[ctx.current] = {
            "condition_result": condition_result,
            "result": condition_result,
            "matched": False,
            "matched_index": 0,
            "matched_name": "",
            "matched_score": 0.0,
            "attempts": attempts,
            "elapsed_ms": elapsed_ms,
            "timed_out": True,
            "evaluated_conditions": evaluated,
            "condition_bindings": condition_bindings,
        }
        detail = f"attempts={attempts} checked={len(evaluated)} matched=False route=timeout timeout_ms={timeout_ms} interval_ms={interval_ms} condition_bool_bindings={connected_ports}"
        ctx.logs.append(f"[WAIT_ANY] {ctx.current} {detail}")
        if not ctx.plan.outgoing_exec_edges(ctx.current, "timeout"):
            ctx.logs.append(f"[ROUTE_WARN] {ctx.current} wait_any timeout but no outgoing timeout edge")
    else:
        outcome = "success"
        matched_index = int(selected.get("index", 0) or 0)
        matched_name = str(selected.get("name", "") or "")
        matched_score = _as_float(selected.get("score", 1.0), 1.0) if selected.get("score") is not None else 1.0
        recognition = selected.get("recognition") if isinstance(selected.get("recognition"), dict) else None
        target = selected.get("target") if isinstance(selected.get("target"), dict) else None
        matched_condition = str(selected.get("condition", f"condition_{matched_index}") or f"condition_{matched_index}")
        condition_result = {
            "schema_version": "condition_result_v1",
            "ok": True,
            "matched": True,
            "matched_index": matched_index,
            "matched_condition": matched_condition,
            "matched_name": matched_name,
            "matched_type": str(selected.get("type", "") or ""),
            "matched_score": matched_score,
            "matched_priority": int(selected.get("priority", 0) or 0),
            "evaluation_mode": str(node.params.get("evaluation_mode", "priority") or "priority"),
            "evaluated_conditions": evaluated,
            "condition_bindings": condition_bindings,
            "route": "success",
            "attempts": attempts,
            "elapsed_ms": elapsed_ms,
            "timeout_ms": timeout_ms,
            "interval_ms": interval_ms,
            "strict_port_contract_v1": True,
            "wait_any_debug_surface_v1": True,
        }
        output_payload: dict[str, Any] = {
            "condition_result": condition_result,
            "result": condition_result,
            "matched": True,
            "matched_index": matched_index,
            "matched_name": matched_name,
            "matched_score": matched_score,
            "attempts": attempts,
            "elapsed_ms": elapsed_ms,
            "timed_out": False,
            "evaluated_conditions": evaluated,
            "condition_bindings": condition_bindings,
        }
        if recognition is not None:
            ctx.recognition_results[ctx.current] = dict(recognition)
            output_payload["recognition_result"] = dict(recognition)
        if target is not None:
            ctx.action_targets[ctx.current] = dict(target)
            output_payload["action_target"] = dict(target)
        ctx.data_outputs[ctx.current] = output_payload
        detail = (
            f"attempts={attempts} checked={len(evaluated)} matched={matched_condition} "
            f"name={matched_name or '-'} type={selected.get('type')} score={matched_score:.3f} "
            f"route=success timeout_ms={timeout_ms} interval_ms={interval_ms} condition_bool_bindings={connected_ports}"
        )
        ctx.logs.append(f"[WAIT_ANY] {ctx.current} {detail}")
        if not ctx.plan.outgoing_exec_edges(ctx.current, "success"):
            ctx.logs.append(f"[ROUTE_WARN] {ctx.current} wait_any matched {matched_condition} but no outgoing success edge")
    return _StepResult(outcome=outcome, detail=detail)


def condition_group(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    case_bindings = _condition_group_binding_summary(node, ctx.plan)
    evaluated: list[dict[str, Any]] = []
    selected: dict[str, Any] | None = None
    for case_index in _condition_group_case_order(node):
        item = _evaluate_condition_group_case(
            node,
            case_index,
            plan=ctx.plan,
            data_outputs=ctx.data_outputs,
            recognition_results=ctx.recognition_results,
            input_results=ctx.input_results,
            action_targets=ctx.action_targets,
            variable_store=ctx.variable_store,
            logs=ctx.logs,
            self_check=ctx.self_check,
            real_observation=ctx.real_observation,
            probe_executor=ctx.probe_with_health if ctx.probe_executor is not None else None,
        )
        if _is_fatal_real_obs_error(item.get("error", "")):
            return _Stop(False, str(item["error"]),
            )

        evaluated.append({k: v for k, v in item.items() if k not in {"recognition", "target"}})
        if item.get("matched") and selected is None:
            selected = item
            break

    if selected is None:
        outcome = "none_matched"
        matched_index = 0
        matched_name = ""
        matched_score = 0.0
        condition_result = {
            "schema_version": "condition_result_v1",
            "ok": True,
            "matched": False,
            "matched_index": 0,
            "matched_case": "none_matched",
            "matched_name": "",
            "matched_score": 0.0,
            "matched_priority": 0,
            "evaluation_mode": str(node.params.get("evaluation_mode", "priority") or "priority"),
            "evaluated_conditions": evaluated,
            "case_bindings": case_bindings,
            "route": "none_matched",
            "strict_port_contract_v1": True,
            "condition_group_debug_surface_v1": True,
        }
        ctx.data_outputs[ctx.current] = {
            "condition_result": condition_result,
            "result": condition_result,
            "matched_index": 0,
            "matched_name": "",
            "matched_score": 0.0,
            "matched": False,
            "evaluated_conditions": evaluated,
            "case_bindings": case_bindings,
        }
        connected_ports = ",".join(row.get("port", "") for row in case_bindings if row.get("connected")) or "-"
        detail = f"checked={len(evaluated)} matched=False route=none_matched case_bool_bindings={connected_ports}"
        ctx.logs.append(f"[COND] {ctx.current} condition_group {detail}")
        if not ctx.plan.outgoing_exec_edges(ctx.current, "none_matched"):
            ctx.logs.append(f"[ROUTE_WARN] {ctx.current} condition_group none_matched but no outgoing none_matched edge")
    else:
        outcome = str(selected.get("case", "none_matched"))
        matched_index = int(selected.get("index", 0) or 0)
        matched_name = str(selected.get("name", "") or "")
        matched_score = _as_float(selected.get("score", 1.0), 1.0) if selected.get("score") is not None else 1.0
        recognition = selected.get("recognition") if isinstance(selected.get("recognition"), dict) else None
        target = selected.get("target") if isinstance(selected.get("target"), dict) else None
        condition_result = {
            "schema_version": "condition_result_v1",
            "ok": True,
            "matched": True,
            "matched_index": matched_index,
            "matched_case": outcome,
            "matched_name": matched_name,
            "matched_type": str(selected.get("type", "") or ""),
            "matched_score": matched_score,
            "matched_priority": int(selected.get("priority", 0) or 0),
            "evaluation_mode": str(node.params.get("evaluation_mode", "priority") or "priority"),
            "evaluated_conditions": evaluated,
            "case_bindings": case_bindings,
            "route": outcome,
            "strict_port_contract_v1": True,
            "condition_group_debug_surface_v1": True,
        }
        output_payload: dict[str, Any] = {
            "condition_result": condition_result,
            "result": condition_result,
            "matched_index": matched_index,
            "matched_name": matched_name,
            "matched_score": matched_score,
            "matched": True,
            "evaluated_conditions": evaluated,
            "case_bindings": case_bindings,
        }
        if recognition is not None:
            ctx.recognition_results[ctx.current] = dict(recognition)
            output_payload["recognition_result"] = dict(recognition)
        if target is not None:
            ctx.action_targets[ctx.current] = dict(target)
            output_payload["action_target"] = dict(target)
        ctx.data_outputs[ctx.current] = output_payload
        connected_ports = ",".join(row.get("port", "") for row in case_bindings if row.get("connected")) or "-"
        detail = (
            f"checked={len(evaluated)} matched={outcome} "
            f"name={matched_name or '-'} type={selected.get('type')} score={matched_score:.3f} "
            f"case_bool_bindings={connected_ports}"
        )
        ctx.logs.append(f"[COND] {ctx.current} condition_group {detail}")
        if not ctx.plan.outgoing_exec_edges(ctx.current, outcome):
            ctx.logs.append(f"[ROUTE_WARN] {ctx.current} condition_group matched {outcome} but no outgoing {outcome} edge")
    return _StepResult(outcome=outcome, detail=detail)
