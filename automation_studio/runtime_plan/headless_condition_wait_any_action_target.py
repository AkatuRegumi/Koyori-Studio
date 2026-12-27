from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .headless_color_action_target import HEADLESS_COLOR_POINT_COORDINATE_CONTRACT, _display_xy, _jsonable
from .headless_multi_color_action_target import HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT, _TARGET_POINTS
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
from .models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from .runner import RuntimeProbeResult, RuntimeRunResult, run_minimal_runtime_plan

HEADLESS_CONDITION_GROUP_ACTION_TARGET = "headless_condition_group_action_target_v0_1"
HEADLESS_CONDITION_GROUP_NONE_SAFETY = "headless_condition_group_none_safety_v0_1"
HEADLESS_WAIT_ANY_ACTION_TARGET = "headless_wait_any_action_target_polling_v0_1"
HEADLESS_WAIT_ANY_TIMEOUT_SAFETY = "headless_wait_any_timeout_safety_v0_1"
HEADLESS_CONDITION_GROUP_PRIORITY_DETERMINISM = "headless_condition_group_priority_determinism_v0_1"
HEADLESS_WAIT_ANY_PRIORITY_DETERMINISM = "headless_wait_any_priority_determinism_v0_1"

HEADLESS_CONDITION_GROUP_ACTION_TARGET_REPORT_SCHEMA = "headless_condition_group_action_target_report_v0_1"
HEADLESS_CONDITION_GROUP_NONE_REPORT_SCHEMA = "headless_condition_group_none_safety_report_v0_1"
HEADLESS_WAIT_ANY_ACTION_TARGET_REPORT_SCHEMA = "headless_wait_any_action_target_polling_report_v0_1"
HEADLESS_WAIT_ANY_TIMEOUT_REPORT_SCHEMA = "headless_wait_any_timeout_safety_report_v0_1"
HEADLESS_CONDITION_GROUP_PRIORITY_REPORT_SCHEMA = "headless_condition_group_priority_determinism_report_v0_1"
HEADLESS_WAIT_ANY_PRIORITY_REPORT_SCHEMA = "headless_wait_any_priority_determinism_report_v0_1"

HEADLESS_CONDITION_GROUP_ACTION_TARGET_JSON = "headless_condition_group_action_target.json"
HEADLESS_CONDITION_GROUP_ACTION_TARGET_TXT = "headless_condition_group_action_target.txt"
HEADLESS_CONDITION_GROUP_NONE_JSON = "headless_condition_group_none_safety.json"
HEADLESS_CONDITION_GROUP_NONE_TXT = "headless_condition_group_none_safety.txt"
HEADLESS_WAIT_ANY_ACTION_TARGET_JSON = "headless_wait_any_action_target_polling.json"
HEADLESS_WAIT_ANY_ACTION_TARGET_TXT = "headless_wait_any_action_target_polling.txt"
HEADLESS_WAIT_ANY_TIMEOUT_JSON = "headless_wait_any_timeout_safety.json"
HEADLESS_WAIT_ANY_TIMEOUT_TXT = "headless_wait_any_timeout_safety.txt"
HEADLESS_CONDITION_GROUP_PRIORITY_JSON = "headless_condition_group_priority_determinism.json"
HEADLESS_CONDITION_GROUP_PRIORITY_TXT = "headless_condition_group_priority_determinism.txt"
HEADLESS_WAIT_ANY_PRIORITY_JSON = "headless_wait_any_priority_determinism.json"
HEADLESS_WAIT_ANY_PRIORITY_TXT = "headless_wait_any_priority_determinism.txt"

_EXPECTED = {"x": 370, "y": 213, "color": "#F0AA5A", "template_center": {"x": 359, "y": 213}}


def _recognition(
    *,
    node_id: str,
    op: str,
    matched: bool,
    score: float,
    x: int,
    y: int,
    source_kind: str,
    contract: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema_version": "recognition_result_v0",
        "ok": True,
        "matched": bool(matched),
        "hit": bool(matched),
        "score": float(score),
        "threshold": 0.99,
        "center": {"x": int(x), "y": int(y)},
        "point": {"x": int(x), "y": int(y)},
        "box": {"x": int(x), "y": int(y), "width": 0, "height": 0, "center_x": int(x), "center_y": int(y)},
        "coordinate_space": "screen",
        "source_node": node_id,
        "source_port": "result",
        "op": op,
        "headless_runtime_provider": SCREEN_MSS_HEADLESS_PROVIDER_ID,
        "headless_runtime_route": True,
        "coordinate_contract": contract,
        "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        "metadata": {
            "headless_runtime_route": True,
            "headless_runtime_provider": SCREEN_MSS_HEADLESS_PROVIDER_ID,
            "coordinate_contract": contract,
            "source_kind": source_kind,
            "headless_condition_wait_any_parity_v0_1": True,
        },
    }
    if extra:
        rec.update(dict(extra))
        if isinstance(extra.get("metadata"), dict):
            rec["metadata"].update(dict(extra["metadata"]))
    return rec


class _ConditionExecutor:
    def __init__(self, *, mode: str) -> None:
        self.mode = mode
        self.calls: dict[str, int] = {}

    def __call__(self, node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        node_id = str(node.id)
        op = str(node.op)
        self.calls[node_id] = self.calls.get(node_id, 0) + 1
        call = self.calls[node_id]

        if op == "template_match":
            matched = self.mode == "condition_group_priority" or (self.mode == "wait_any_priority" and call >= 2)
            rec = _recognition(
                node_id=node_id,
                op=op,
                matched=matched,
                score=1.0 if matched else 0.22314564883708954,
                x=int(_EXPECTED["template_center"]["x"]) if matched else 371,
                y=int(_EXPECTED["template_center"]["y"]) if matched else 203,
                source_kind="headless_template_match",
                contract="screen_center_from_frame_region_offset_v0_1",
                extra={"matched_template": "missing_template", "matched_index": -1, "candidate_count": 1},
            )
            return RuntimeProbeResult(True, False, f"template miss call={call}", rec)

        if op == "color_match":
            matched = self.mode in {"condition_group_success", "condition_group_priority"}
            score = 1.0 if matched else 0.1843137254901961
            rec = _recognition(
                node_id=node_id,
                op=op,
                matched=matched,
                score=score,
                x=_EXPECTED["x"],
                y=_EXPECTED["y"],
                source_kind="headless_color_match",
                contract=HEADLESS_COLOR_POINT_COORDINATE_CONTRACT,
                extra={
                    "color": _EXPECTED["color"],
                    "observed_color": _EXPECTED["color"] if matched else "#203040",
                    "tolerance": 4,
                    "matched_count": 1 if matched else 0,
                    "failed_count": 0 if matched else 1,
                },
            )
            return RuntimeProbeResult(True, matched, f"color matched={matched} call={call}", rec)

        if op == "multi_color_match":
            matched = (self.mode == "wait_any_success" and call >= 3) or (self.mode == "wait_any_priority" and call >= 2)
            score = 1.0 if matched else 0.1843137254901961
            matched_count = 3 if matched else 2
            failed_count = 0 if matched else 1
            anchor = dict(_TARGET_POINTS[0])
            rec = _recognition(
                node_id=node_id,
                op=op,
                matched=matched,
                score=score,
                x=int(anchor["x"]),
                y=int(anchor["y"]),
                source_kind="headless_multi_color_match",
                contract=HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
                extra={
                    "anchor_point": {"x": int(anchor["x"]), "y": int(anchor["y"])},
                    "anchor_name": str(anchor.get("name", "anchor")),
                    "anchor_index": 0,
                    "points": [dict(p) for p in _TARGET_POINTS],
                    "matched_points": [dict(p) for p in _TARGET_POINTS[:matched_count]],
                    "failed_points": [] if matched else [dict(_TARGET_POINTS[-1])],
                    "point_count": 3,
                    "matched_count": matched_count,
                    "failed_count": failed_count,
                    "match_mode": "all",
                },
            )
            return RuntimeProbeResult(True, matched, f"multi_color matched={matched} call={call}", rec)

        return RuntimeProbeResult(False, False, f"unsupported condition/wait-any probe op={op}")


def _target_from_recognition_node(node_id: str, source_node: str, edge_id: str) -> RuntimeNode:
    return RuntimeNode(
        id=node_id,
        op="target_from_recognition",
        params={"anchor": "center", "coordinate_space": "source", "require_match": True, "offset_x": 0, "offset_y": 0},
        input_bindings={"recognition": RuntimeInputBinding(port="recognition", source_node=source_node, source_port="recognition_result", source_type="recognition_result", edge_id=edge_id)},
    )


def _click_node(source_node: str = "target_from_condition") -> RuntimeNode:
    return RuntimeNode(id="click_target", op="mouse_click", params={"target_mode": "connected_action_target", "button": "left"}, input_bindings={"target": RuntimeInputBinding(port="target", source_node=source_node, source_port="target", source_type="action_target", edge_id="e_target_data_click")})


def _predicate_nodes() -> list[RuntimeNode]:
    return [
        RuntimeNode(id="template_match", op="template_match", task_type="probe", params={"threshold": 0.99, "coordinate_space": "screen"}),
        RuntimeNode(id="template_predicate", op="condition_from_recognition", params={"min_score": 0.99, "require_match": True, "emit_action_target": True, "anchor": "center", "coordinate_space": "source"}, input_bindings={"recognition": RuntimeInputBinding(port="recognition", source_node="template_match", source_port="result", source_type="recognition_result", edge_id="e_template_result_predicate")}),
        RuntimeNode(id="color_match", op="color_match", task_type="probe", params={"threshold": 0.99, "mock_x": _EXPECTED["x"], "mock_y": _EXPECTED["y"], "color": _EXPECTED["color"], "tolerance": 4, "coordinate_space": "screen"}),
        RuntimeNode(id="color_predicate", op="condition_from_recognition", params={"min_score": 0.99, "require_match": True, "emit_action_target": True, "anchor": "center", "coordinate_space": "source"}, input_bindings={"recognition": RuntimeInputBinding(port="recognition", source_node="color_match", source_port="result", source_type="recognition_result", edge_id="e_color_result_predicate")}),
        RuntimeNode(id="multi_color_match", op="multi_color_match", task_type="probe", params={"threshold": 0.99, "tolerance": 4, "match_mode": "all", "coordinate_space": "screen"}),
        RuntimeNode(id="multi_color_predicate", op="condition_from_recognition", params={"min_score": 0.99, "require_match": True, "emit_action_target": True, "anchor": "center", "coordinate_space": "source"}, input_bindings={"recognition": RuntimeInputBinding(port="recognition", source_node="multi_color_match", source_port="result", source_type="recognition_result", edge_id="e_multi_color_result_predicate")}),
    ]


def _make_condition_group_plan(*, none: bool = False) -> RuntimePlan:
    edges = [
        RuntimeEdge("e_start_group", "exec", "start", "success", "condition_group", "in"),
        RuntimeEdge("e_group_case2_target", "exec", "condition_group", "case_2", "target_from_condition", "in"),
        RuntimeEdge("e_group_none_target", "exec", "condition_group", "none_matched", "target_from_condition", "in"),
        RuntimeEdge("e_target_click", "exec", "target_from_condition", "success", "click_target", "in"),
        RuntimeEdge("e_target_safe", "exec", "target_from_condition", "failure", "log_safe", "in"),
        RuntimeEdge("e_click_done", "exec", "click_target", "success", "log_done", "in"),
        RuntimeEdge("e_group_result_target", "data", "condition_group", "recognition_result", "target_from_condition", "recognition"),
    ]
    nodes = [
        RuntimeNode(id="start", op="noop"),
        *_predicate_nodes(),
        RuntimeNode(
            id="condition_group",
            op="condition_group",
            params={
                "evaluation_mode": "order",
                "case_1_enabled": True,
                "case_1_name": "template_miss",
                "case_1_type": "bool",
                "case_1_priority": 100,
                "case_2_enabled": True,
                "case_2_name": "color_hit" if not none else "color_miss",
                "case_2_type": "bool",
                "case_2_priority": 90,
                "case_3_enabled": False,
                "case_4_enabled": False,
                "case_5_enabled": False,
            },
            input_bindings={
                "case_1_bool": RuntimeInputBinding(port="case_1_bool", source_node="template_predicate", source_port="result", source_type="bool", edge_id="e_template_predicate_group"),
                "case_2_bool": RuntimeInputBinding(port="case_2_bool", source_node="color_predicate", source_port="result", source_type="bool", edge_id="e_color_predicate_group"),
            },
        ),
        _target_from_recognition_node("target_from_condition", "condition_group", "e_group_result_target"),
        _click_node("target_from_condition"),
        RuntimeNode(id="log_done", op="log", params={"message": "headless condition_group action target dry-run ok"}),
        RuntimeNode(id="log_safe", op="log", params={"message": "headless condition_group none safety: no input executed"}),
    ]
    return RuntimePlan(project_name="headless_condition_group_none" if none else "headless_condition_group_action_target", entry_node="start", settings={"input_backend_default": "dry_run"}, nodes=nodes, edges=edges)




def _make_condition_group_priority_plan() -> RuntimePlan:
    plan = _make_condition_group_plan(none=False)
    plan.project_name = "headless_condition_group_priority"
    node = plan.node_map()["condition_group"]
    node.params.update({
        "evaluation_mode": "priority",
        "case_1_name": "template_low_priority_hit",
        "case_1_priority": 10,
        "case_2_name": "color_high_priority_hit",
        "case_2_priority": 90,
    })
    # Ensure both possible case routes are wired. The check must prove case_2 is selected,
    # not just that some success-like branch was taken.
    if not any(e.src_node == "condition_group" and e.src_port == "case_1" for e in plan.edges):
        plan.edges.append(RuntimeEdge("e_group_case1_wrong_target", "exec", "condition_group", "case_1", "log_wrong_case1", "in"))
    plan.nodes.append(RuntimeNode(id="log_wrong_case1", op="log", params={"message": "UNSAFE: condition_group selected low-priority case_1"}))
    return plan


def _make_wait_any_plan(*, timeout: bool = False) -> RuntimePlan:
    edges = [
        RuntimeEdge("e_start_wait", "exec", "start", "success", "wait_any", "in"),
        RuntimeEdge("e_wait_success_target", "exec", "wait_any", "success", "target_from_wait_any", "in"),
        RuntimeEdge("e_wait_timeout_target", "exec", "wait_any", "timeout", "target_from_wait_any", "in"),
        RuntimeEdge("e_wait_result_target", "data", "wait_any", "recognition_result", "target_from_wait_any", "recognition"),
        RuntimeEdge("e_target_click", "exec", "target_from_wait_any", "success", "click_target", "in"),
        RuntimeEdge("e_target_safe", "exec", "target_from_wait_any", "failure", "log_safe", "in"),
        RuntimeEdge("e_click_done", "exec", "click_target", "success", "log_done", "in"),
    ]
    nodes = [
        RuntimeNode(id="start", op="noop"),
        *_predicate_nodes(),
        RuntimeNode(
            id="wait_any",
            op="wait_any",
            params={
                "evaluation_mode": "order",
                "timeout_ms": 200,
                "interval_ms": 1,
                "max_attempts": 3,
                "condition_1_enabled": True,
                "condition_1_name": "template_miss",
                "condition_1_type": "bool",
                "condition_2_enabled": True,
                "condition_2_name": "multi_color_hit" if not timeout else "multi_color_timeout",
                "condition_2_type": "bool",
                "condition_3_enabled": False,
                "condition_4_enabled": False,
                "condition_5_enabled": False,
            },
            input_bindings={
                "condition_1_bool": RuntimeInputBinding(port="condition_1_bool", source_node="template_predicate", source_port="result", source_type="bool", edge_id="e_template_predicate_wait"),
                "condition_2_bool": RuntimeInputBinding(port="condition_2_bool", source_node="multi_color_predicate", source_port="result", source_type="bool", edge_id="e_multi_color_predicate_wait"),
            },
        ),
        _target_from_recognition_node("target_from_wait_any", "wait_any", "e_wait_result_target"),
        _click_node("target_from_wait_any"),
        RuntimeNode(id="log_done", op="log", params={"message": "headless wait_any action target dry-run ok"}),
        RuntimeNode(id="log_safe", op="log", params={"message": "headless wait_any timeout safety: no input executed"}),
    ]
    return RuntimePlan(project_name="headless_wait_any_timeout" if timeout else "headless_wait_any_action_target", entry_node="start", settings={"input_backend_default": "dry_run"}, nodes=nodes, edges=edges)



def _make_wait_any_priority_plan() -> RuntimePlan:
    plan = _make_wait_any_plan(timeout=False)
    plan.project_name = "headless_wait_any_priority"
    node = plan.node_map()["wait_any"]
    node.params.update({
        "evaluation_mode": "priority",
        "max_attempts": 3,
        "condition_1_name": "template_low_priority_hit",
        "condition_1_priority": 10,
        "condition_2_name": "multi_color_high_priority_hit",
        "condition_2_priority": 90,
    })
    return plan


def _run(plan: RuntimePlan, *, mode: str) -> RuntimeRunResult:
    return run_minimal_runtime_plan(plan, probe_executor=_ConditionExecutor(mode=mode), input_executor=None, skip_wait=False)


def _focus(result: RuntimeRunResult, *, integration: str, gate_node: str, target_node: str) -> dict[str, Any]:
    recognition = dict(result.recognition_results.get(gate_node, {}))
    target = dict(result.action_targets.get(target_node, {}))
    input_result = dict(result.input_results.get("click_target", {}))
    input_xy_raw = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    input_xy = dict(input_xy_raw) if isinstance(input_xy_raw, dict) else {}
    target_xy = {"x": target.get("x"), "y": target.get("y")} if target else {}
    rec_meta = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    data = result.data_outputs.get(gate_node, {}) if isinstance(result.data_outputs.get(gate_node, {}), dict) else {}
    condition_result = data.get("condition_result") if isinstance(data.get("condition_result"), dict) else {}
    return _jsonable({
        "schema_version": "headless_condition_wait_any_focus_v0_1",
        "integration": integration,
        "gate_node": gate_node,
        "target_node": target_node,
        "input_node": "click_target",
        "matched": bool(condition_result.get("matched", False)),
        "matched_index": condition_result.get("matched_index", data.get("matched_index", 0)),
        "matched_name": condition_result.get("matched_name", data.get("matched_name", "")),
        "matched_case": condition_result.get("matched_case", ""),
        "matched_condition": condition_result.get("matched_condition", ""),
        "matched_score": condition_result.get("matched_score", data.get("matched_score", 0.0)),
        "matched_priority": condition_result.get("matched_priority", 0),
        "evaluation_mode": condition_result.get("evaluation_mode", ""),
        "attempts": condition_result.get("attempts", data.get("attempts", 1)),
        "timed_out": bool(data.get("timed_out", condition_result.get("route") == "timeout")),
        "route": condition_result.get("route", ""),
        "recognition_center": recognition.get("center", recognition.get("point", {})),
        "recognition_score": recognition.get("score"),
        "recognition_source_node": recognition.get("source_node", ""),
        "recognition_op": recognition.get("op", ""),
        "provider": recognition.get("headless_runtime_provider", rec_meta.get("headless_runtime_provider", "")),
        "coordinate_contract": recognition.get("coordinate_contract", rec_meta.get("coordinate_contract", "")),
        "headless_runtime_route": bool(recognition.get("headless_runtime_route", rec_meta.get("headless_runtime_route", False))),
        "target_xy": target_xy,
        "input_xy": input_xy,
        "target_exists": bool(target),
        "input_executed": bool(input_result),
        "target_coordinate_space": target.get("coordinate_space", ""),
        "input_backend": input_result.get("backend", ""),
        "input_dry_run": bool(input_result.get("dry_run", True)) if input_result else True,
        "real_input_enabled": bool(input_result.get("real_input_enabled", False)) if input_result else False,
        "evaluated": condition_result.get("evaluated_conditions", []),
    })


def _success_errors(result: RuntimeRunResult, focus: dict[str, Any], *, expected_name: str, expected_source_op: str) -> list[str]:
    errors: list[str] = []
    if not bool(result.ok):
        errors.append("runtime result not ok")
    if not bool(focus.get("matched")):
        errors.append("gate focus must be matched")
    if focus.get("matched_name") != expected_name:
        errors.append(f"matched_name mismatch expected={expected_name} got={focus.get('matched_name')}")
    if focus.get("recognition_op") != expected_source_op:
        errors.append(f"recognition_op mismatch expected={expected_source_op} got={focus.get('recognition_op')}")
    for label in ("recognition_center", "target_xy", "input_xy"):
        point = focus.get(label) if isinstance(focus.get(label), dict) else {}
        if int(point.get("x", -1) or -1) != _EXPECTED["x"] or int(point.get("y", -1) or -1) != _EXPECTED["y"]:
            errors.append(f"{label} mismatch expected=({_EXPECTED['x']},{_EXPECTED['y']}) got=({point.get('x')},{point.get('y')})")
    if not bool(focus.get("target_exists")) or not bool(focus.get("input_executed")):
        errors.append("success path must create ActionTarget and input dry-run")
    if not bool(focus.get("input_dry_run")) or bool(focus.get("real_input_enabled")):
        errors.append("input must stay dry_run and real_input_enabled=False")
    return errors


def _safe_errors(result: RuntimeRunResult, focus: dict[str, Any], *, target_node: str) -> list[str]:
    errors: list[str] = []
    if not bool(result.ok):
        errors.append("runtime result not ok")
    if bool(focus.get("matched")):
        errors.append("safe path must not be matched")
    if bool(focus.get("target_exists")):
        errors.append("safe path must not create ActionTarget")
    if bool(focus.get("input_executed")):
        errors.append("safe path must not execute input dry-run")
    if bool(result.input_results.get("click_target")):
        errors.append("click_target input result must be absent")
    if bool(result.action_targets.get(target_node)):
        errors.append(f"{target_node} ActionTarget must be absent")
    return errors


def build_headless_condition_group_action_target(*, output_dir: str | Path = "runs/latest", plan: RuntimePlan | None = None, project_root: str | Path = ".", project_path: str | Path | None = None, project_name: str = "") -> dict[str, Any]:
    runtime_plan = plan or _make_condition_group_plan(none=False)
    result = _run(runtime_plan, mode="condition_group_success")
    focus = _focus(result, integration=HEADLESS_CONDITION_GROUP_ACTION_TARGET, gate_node="condition_group", target_node="target_from_condition")
    errors = _success_errors(result, focus, expected_name="color_hit", expected_source_op="color_match")
    return _jsonable({
        "schema_version": HEADLESS_CONDITION_GROUP_ACTION_TARGET_REPORT_SCHEMA,
        "integration": HEADLESS_CONDITION_GROUP_ACTION_TARGET,
        "ok": bool(result.ok and not errors),
        "project_path": str(project_path or ""),
        "project_name": project_name or runtime_plan.project_name,
        "expected": dict(_EXPECTED),
        "focus": focus,
        "visited": list(result.visited),
        "recognition": dict(result.recognition_results.get("condition_group", {})),
        "action_target": dict(result.action_targets.get("target_from_condition", {})),
        "input_result": dict(result.input_results.get("click_target", {})),
        "errors": errors,
        "boundary": [
            "V4.24.0 validates ConditionGroup consuming external recognition predicates from upgraded probe nodes.",
            "Earlier miss cases stay diagnostic-only; only the selected matched case may create ActionTarget and input dry-run.",
            "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
            "Watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred.",
        ],
    })


def build_headless_condition_group_none_safety(*, output_dir: str | Path = "runs/latest", plan: RuntimePlan | None = None, project_root: str | Path = ".", project_path: str | Path | None = None, project_name: str = "") -> dict[str, Any]:
    runtime_plan = plan or _make_condition_group_plan(none=True)
    result = _run(runtime_plan, mode="condition_group_none")
    focus = _focus(result, integration=HEADLESS_CONDITION_GROUP_NONE_SAFETY, gate_node="condition_group", target_node="target_from_condition")
    errors = _safe_errors(result, focus, target_node="target_from_condition")
    return _jsonable({
        "schema_version": HEADLESS_CONDITION_GROUP_NONE_REPORT_SCHEMA,
        "integration": HEADLESS_CONDITION_GROUP_NONE_SAFETY,
        "ok": bool(result.ok and not errors),
        "project_path": str(project_path or ""),
        "project_name": project_name or runtime_plan.project_name,
        "expected": dict(_EXPECTED),
        "focus": focus,
        "safe_no_input": bool(not focus.get("target_exists") and not focus.get("input_executed")),
        "stale_target_reused": bool(focus.get("target_exists") or focus.get("input_executed")),
        "reason": "condition_group_none_matched_no_action_target",
        "visited": list(result.visited),
        "recognition": dict(result.recognition_results.get("condition_group", {})),
        "action_target": dict(result.action_targets.get("target_from_condition", {})),
        "input_result": dict(result.input_results.get("click_target", {})),
        "errors": errors,
        "boundary": [
            "V4.24.0 validates ConditionGroup none_matched safety after consuming upgraded recognition predicates.",
            "The none path must not create ActionTarget xy, must not execute input dry-run xy, and must not reuse stale coordinates.",
            "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
        ],
    })


def build_headless_wait_any_action_target(*, output_dir: str | Path = "runs/latest", plan: RuntimePlan | None = None, project_root: str | Path = ".", project_path: str | Path | None = None, project_name: str = "") -> dict[str, Any]:
    runtime_plan = plan or _make_wait_any_plan(timeout=False)
    result = _run(runtime_plan, mode="wait_any_success")
    focus = _focus(result, integration=HEADLESS_WAIT_ANY_ACTION_TARGET, gate_node="wait_any", target_node="target_from_wait_any")
    errors = _success_errors(result, focus, expected_name="multi_color_hit", expected_source_op="multi_color_match")
    if int(focus.get("attempts", 0) or 0) < 3:
        errors.append("wait_any success must require polling attempts")
    return _jsonable({
        "schema_version": HEADLESS_WAIT_ANY_ACTION_TARGET_REPORT_SCHEMA,
        "integration": HEADLESS_WAIT_ANY_ACTION_TARGET,
        "ok": bool(result.ok and not errors),
        "project_path": str(project_path or ""),
        "project_name": project_name or runtime_plan.project_name,
        "expected": dict(_EXPECTED),
        "focus": focus,
        "visited": list(result.visited),
        "recognition": dict(result.recognition_results.get("wait_any", {})),
        "action_target": dict(result.action_targets.get("target_from_wait_any", {})),
        "input_result": dict(result.input_results.get("click_target", {})),
        "errors": errors,
        "boundary": [
            "V4.24.0 validates WaitAny polling external recognition predicates from upgraded probe nodes.",
            "Early polling attempts may miss all conditions; only the matched selected condition may create ActionTarget and input dry-run.",
            "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
            "Watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred.",
        ],
    })


def build_headless_wait_any_timeout_safety(*, output_dir: str | Path = "runs/latest", plan: RuntimePlan | None = None, project_root: str | Path = ".", project_path: str | Path | None = None, project_name: str = "") -> dict[str, Any]:
    runtime_plan = plan or _make_wait_any_plan(timeout=True)
    result = _run(runtime_plan, mode="wait_any_timeout")
    focus = _focus(result, integration=HEADLESS_WAIT_ANY_TIMEOUT_SAFETY, gate_node="wait_any", target_node="target_from_wait_any")
    errors = _safe_errors(result, focus, target_node="target_from_wait_any")
    if not bool(focus.get("timed_out")):
        errors.append("wait_any timeout focus must be timed_out")
    return _jsonable({
        "schema_version": HEADLESS_WAIT_ANY_TIMEOUT_REPORT_SCHEMA,
        "integration": HEADLESS_WAIT_ANY_TIMEOUT_SAFETY,
        "ok": bool(result.ok and not errors),
        "project_path": str(project_path or ""),
        "project_name": project_name or runtime_plan.project_name,
        "expected": dict(_EXPECTED),
        "focus": focus,
        "safe_no_input": bool(not focus.get("target_exists") and not focus.get("input_executed")),
        "stale_target_reused": bool(focus.get("target_exists") or focus.get("input_executed")),
        "reason": "wait_any_timeout_no_action_target",
        "visited": list(result.visited),
        "recognition": dict(result.recognition_results.get("wait_any", {})),
        "action_target": dict(result.action_targets.get("target_from_wait_any", {})),
        "input_result": dict(result.input_results.get("click_target", {})),
        "errors": errors,
        "boundary": [
            "V4.24.0 validates WaitAny timeout safety after polling upgraded recognition predicates.",
            "The timeout path must not create ActionTarget xy, must not execute input dry-run xy, and must not reuse stale coordinates.",
            "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
        ],
    })



def build_headless_condition_group_priority_determinism(*, output_dir: str | Path = "runs/latest", plan: RuntimePlan | None = None, project_root: str | Path = ".", project_path: str | Path | None = None, project_name: str = "") -> dict[str, Any]:
    runtime_plan = plan or _make_condition_group_priority_plan()
    result = _run(runtime_plan, mode="condition_group_priority")
    focus = _focus(result, integration=HEADLESS_CONDITION_GROUP_PRIORITY_DETERMINISM, gate_node="condition_group", target_node="target_from_condition")
    errors = _success_errors(result, focus, expected_name="color_high_priority_hit", expected_source_op="color_match")
    if focus.get("route") != "case_2" or focus.get("matched_index") != 2:
        errors.append(f"condition_group priority must route case_2, got route={focus.get('route')} index={focus.get('matched_index')}")
    if int(focus.get("matched_priority", 0) or 0) != 90 or focus.get("evaluation_mode") != "priority":
        errors.append("condition_group priority metadata mismatch")
    return _jsonable({
        "schema_version": HEADLESS_CONDITION_GROUP_PRIORITY_REPORT_SCHEMA,
        "integration": HEADLESS_CONDITION_GROUP_PRIORITY_DETERMINISM,
        "ok": bool(result.ok and not errors),
        "project_path": str(project_path or ""),
        "project_name": project_name or runtime_plan.project_name,
        "expected": dict(_EXPECTED),
        "focus": focus,
        "visited": list(result.visited),
        "recognition": dict(result.recognition_results.get("condition_group", {})),
        "action_target": dict(result.action_targets.get("target_from_condition", {})),
        "input_result": dict(result.input_results.get("click_target", {})),
        "errors": errors,
        "boundary": [
            "V4.24.1 validates ConditionGroup priority determinism when multiple upgraded recognition predicates match simultaneously.",
            "The selected high-priority case must determine route, RecognitionResult, ActionTarget xy and dry-run input xy.",
            "Lower-priority matched cases remain diagnostic-only and must not leak coordinates into ActionTarget.",
            "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
        ],
    })


def build_headless_wait_any_priority_determinism(*, output_dir: str | Path = "runs/latest", plan: RuntimePlan | None = None, project_root: str | Path = ".", project_path: str | Path | None = None, project_name: str = "") -> dict[str, Any]:
    runtime_plan = plan or _make_wait_any_priority_plan()
    result = _run(runtime_plan, mode="wait_any_priority")
    focus = _focus(result, integration=HEADLESS_WAIT_ANY_PRIORITY_DETERMINISM, gate_node="wait_any", target_node="target_from_wait_any")
    errors = _success_errors(result, focus, expected_name="multi_color_high_priority_hit", expected_source_op="multi_color_match")
    if int(focus.get("attempts", 0) or 0) != 2:
        errors.append(f"wait_any priority must match on attempt 2, got attempts={focus.get('attempts')}")
    if int(focus.get("matched_priority", 0) or 0) != 90 or focus.get("evaluation_mode") != "priority":
        errors.append("wait_any priority metadata mismatch")
    return _jsonable({
        "schema_version": HEADLESS_WAIT_ANY_PRIORITY_REPORT_SCHEMA,
        "integration": HEADLESS_WAIT_ANY_PRIORITY_DETERMINISM,
        "ok": bool(result.ok and not errors),
        "project_path": str(project_path or ""),
        "project_name": project_name or runtime_plan.project_name,
        "expected": dict(_EXPECTED),
        "focus": focus,
        "visited": list(result.visited),
        "recognition": dict(result.recognition_results.get("wait_any", {})),
        "action_target": dict(result.action_targets.get("target_from_wait_any", {})),
        "input_result": dict(result.input_results.get("click_target", {})),
        "errors": errors,
        "boundary": [
            "V4.24.1 validates WaitAny priority determinism when multiple upgraded recognition predicates can match in the same polling attempt.",
            "The selected high-priority condition must determine RecognitionResult, ActionTarget xy and dry-run input xy.",
            "Lower-priority matched conditions must not leak stale coordinates into ActionTarget.",
            "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
        ],
    })


def _check_common(payload: dict[str, Any], *, schema: str, integration: str) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != schema:
        errors.append("schema_version mismatch")
    if payload.get("integration") != integration:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("integration") != integration:
        errors.append("focus integration marker missing")
    return errors


def check_headless_condition_group_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors = _check_common(payload, schema=HEADLESS_CONDITION_GROUP_ACTION_TARGET_REPORT_SCHEMA, integration=HEADLESS_CONDITION_GROUP_ACTION_TARGET)
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if not bool(focus.get("matched")) or focus.get("matched_name") != "color_hit":
        errors.append("condition_group success must select color_hit")
    if not bool(focus.get("target_exists")) or not bool(focus.get("input_executed")):
        errors.append("condition_group success must create ActionTarget/input dry-run")
    return errors


def check_headless_condition_group_none_payload(payload: dict[str, Any]) -> list[str]:
    errors = _check_common(payload, schema=HEADLESS_CONDITION_GROUP_NONE_REPORT_SCHEMA, integration=HEADLESS_CONDITION_GROUP_NONE_SAFETY)
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if bool(focus.get("matched")):
        errors.append("condition_group none path must not match")
    if not bool(payload.get("safe_no_input")) or bool(payload.get("stale_target_reused")):
        errors.append("condition_group none path must be safe_no_input with stale_target_reused=False")
    return errors


def check_headless_wait_any_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors = _check_common(payload, schema=HEADLESS_WAIT_ANY_ACTION_TARGET_REPORT_SCHEMA, integration=HEADLESS_WAIT_ANY_ACTION_TARGET)
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if not bool(focus.get("matched")) or focus.get("matched_name") != "multi_color_hit":
        errors.append("wait_any success must select multi_color_hit")
    if int(focus.get("attempts", 0) or 0) < 3:
        errors.append("wait_any success must poll for at least three attempts")
    if not bool(focus.get("target_exists")) or not bool(focus.get("input_executed")):
        errors.append("wait_any success must create ActionTarget/input dry-run")
    return errors


def check_headless_wait_any_timeout_payload(payload: dict[str, Any]) -> list[str]:
    errors = _check_common(payload, schema=HEADLESS_WAIT_ANY_TIMEOUT_REPORT_SCHEMA, integration=HEADLESS_WAIT_ANY_TIMEOUT_SAFETY)
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if bool(focus.get("matched")):
        errors.append("wait_any timeout path must not match")
    if not bool(focus.get("timed_out")):
        errors.append("wait_any timeout focus must be timed_out")
    if not bool(payload.get("safe_no_input")) or bool(payload.get("stale_target_reused")):
        errors.append("wait_any timeout path must be safe_no_input with stale_target_reused=False")
    return errors



def check_headless_condition_group_priority_payload(payload: dict[str, Any]) -> list[str]:
    errors = _check_common(payload, schema=HEADLESS_CONDITION_GROUP_PRIORITY_REPORT_SCHEMA, integration=HEADLESS_CONDITION_GROUP_PRIORITY_DETERMINISM)
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("matched_name") != "color_high_priority_hit" or focus.get("route") != "case_2":
        errors.append("condition_group priority must select case_2 color_high_priority_hit")
    if int(focus.get("matched_priority", 0) or 0) != 90 or focus.get("evaluation_mode") != "priority":
        errors.append("condition_group priority metadata missing")
    if focus.get("recognition_op") != "color_match":
        errors.append("condition_group priority must forward selected color_match recognition")
    return errors


def check_headless_wait_any_priority_payload(payload: dict[str, Any]) -> list[str]:
    errors = _check_common(payload, schema=HEADLESS_WAIT_ANY_PRIORITY_REPORT_SCHEMA, integration=HEADLESS_WAIT_ANY_PRIORITY_DETERMINISM)
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("matched_name") != "multi_color_high_priority_hit":
        errors.append("wait_any priority must select multi_color_high_priority_hit")
    if int(focus.get("matched_priority", 0) or 0) != 90 or focus.get("evaluation_mode") != "priority":
        errors.append("wait_any priority metadata missing")
    if int(focus.get("attempts", 0) or 0) != 2:
        errors.append("wait_any priority must match on attempt 2")
    if focus.get("recognition_op") != "multi_color_match":
        errors.append("wait_any priority must forward selected multi_color_match recognition")
    return errors


def render_headless_condition_group_action_target_text(payload: dict[str, Any]) -> str:
    return _render(payload, title="Automation Studio Headless ConditionGroup ActionTarget Dry-run v0.1", underline="========================================================================")


def render_headless_condition_group_none_text(payload: dict[str, Any]) -> str:
    return _render(payload, title="Automation Studio Headless ConditionGroup None Safety v0.1", underline="================================================================")


def render_headless_wait_any_action_target_text(payload: dict[str, Any]) -> str:
    return _render(payload, title="Automation Studio Headless WaitAny ActionTarget Polling v0.1", underline="===============================================================")


def render_headless_wait_any_timeout_text(payload: dict[str, Any]) -> str:
    return _render(payload, title="Automation Studio Headless WaitAny Timeout Safety v0.1", underline="============================================================")


def render_headless_condition_group_priority_text(payload: dict[str, Any]) -> str:
    return _render(payload, title="Automation Studio Headless ConditionGroup Priority Determinism v0.1", underline="=============================================================================")


def render_headless_wait_any_priority_text(payload: dict[str, Any]) -> str:
    return _render(payload, title="Automation Studio Headless WaitAny Priority Determinism v0.1", underline="====================================================================")


def _render(payload: dict[str, Any], *, title: str, underline: str) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    exp = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = [
        title,
        underline,
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path') or '-'}",
        f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}",
        f"Expected target: ({exp.get('x')},{exp.get('y')})",
        f"Matched: {focus.get('matched')} index={focus.get('matched_index')} name={focus.get('matched_name') or '-'} route={focus.get('route') or '-'} attempts={focus.get('attempts')} priority={focus.get('matched_priority')} mode={focus.get('evaluation_mode') or '-'}",
        f"Recognition source: {focus.get('recognition_source_node') or '-'} op={focus.get('recognition_op') or '-'} center={_display_xy(rec)} score={focus.get('recognition_score')}",
        f"ActionTarget xy: {_display_xy(tgt)} exists={focus.get('target_exists')} space={focus.get('target_coordinate_space') or '-'}",
        f"Input dry-run xy: {_display_xy(inp)} executed={focus.get('input_executed')} backend={focus.get('input_backend') or '-'} dry_run={focus.get('input_dry_run')} real_input={focus.get('real_input_enabled')}",
    ]
    if "safe_no_input" in payload:
        lines.append(f"safe_no_input={payload.get('safe_no_input')} stale_target_reused={payload.get('stale_target_reused')} reason={payload.get('reason') or '-'}")
    lines.extend([
        f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}",
        "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"),
        "",
        "Boundary:",
    ])
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def _write_report(payload: dict[str, Any], *, output_dir: str | Path, json_name: str, txt_name: str, text: str) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / json_name
    txt_path = out / txt_name
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(text, encoding="utf-8")
    return {json_name: json_path, txt_name: txt_path}


def write_headless_condition_group_action_target_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_CONDITION_GROUP_ACTION_TARGET_JSON, txt_name=HEADLESS_CONDITION_GROUP_ACTION_TARGET_TXT, text=render_headless_condition_group_action_target_text(payload))


def write_headless_condition_group_none_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_CONDITION_GROUP_NONE_JSON, txt_name=HEADLESS_CONDITION_GROUP_NONE_TXT, text=render_headless_condition_group_none_text(payload))


def write_headless_wait_any_action_target_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_ANY_ACTION_TARGET_JSON, txt_name=HEADLESS_WAIT_ANY_ACTION_TARGET_TXT, text=render_headless_wait_any_action_target_text(payload))


def write_headless_wait_any_timeout_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_ANY_TIMEOUT_JSON, txt_name=HEADLESS_WAIT_ANY_TIMEOUT_TXT, text=render_headless_wait_any_timeout_text(payload))


def write_headless_condition_group_priority_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_CONDITION_GROUP_PRIORITY_JSON, txt_name=HEADLESS_CONDITION_GROUP_PRIORITY_TXT, text=render_headless_condition_group_priority_text(payload))


def write_headless_wait_any_priority_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_ANY_PRIORITY_JSON, txt_name=HEADLESS_WAIT_ANY_PRIORITY_TXT, text=render_headless_wait_any_priority_text(payload))
